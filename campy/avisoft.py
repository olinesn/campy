"""
Avisoft RECORDER USGH, for campy-session (the config's avisoft: section): a
recording's audio, from an Avisoft UltraSoundGate (such as the 416H),
started and stopped with the cameras, into <recording>/audio.

Before campy starts (campy/devices.py, Devices.Before, after SpikeGLX and the
gate check): RECORDER must not be running already (it would hold the
UltraSoundGate). Its configuration (avisoft.config: a name in RECORDER's own
Configurations\\RECORDER_USGH folder, or a path to an .ini, copied there as
campy<name>.ini) is loaded, and it starts recording at once into the
recording's audio folder:

  rec_usgh.exe /CFG=<config> /DIR=<recording>\\audio /AUT

A configuration whose name has an underscore is refused. On a Dell Pro
Tower Plus with a 416H and RECORDER USGH 4.4.2.36 (10 December 2026),
campy_cam416.ini failed 3 of 3 starts (a "USB Interface Error" dialog, a
hang, an access violation) and cam_416.ini 1 of 1 (an access violation).
The same file named cam416.ini, campy416.ini or campycam416.ini recorded
at every start, in between those failures, with no replug. campy's own
copy is named with letters and digits only. A stuck 416H gives the same
"USB Interface Error" (e0000b00) whatever the name: pnputil
/restart-device on the 416H (USB\\VID_0547&PID_0712), or a replug, clears it.

The cameras start only once RECORDER writes a .wav file there that grows
(avisoft.start_timeout_s): so the audio holds the trigger's first pulses. A
dialog RECORDER shows meanwhile (no UltraSoundGate, say) is read out and
RECORDER closed; the recording then doesn't start (avisoft.required, the
default), or starts without audio (required: false), said either way.

After campy ends (Devices.After): RECORDER is asked to close (WM_CLOSE to
its window, as its close button), so it finishes its files; killed only if
it hasn't closed within avisoft.stop_timeout_s. A RECORDER that ended during
the recording is said.

With avisoft.split_s (0.25, say), campy sends RECORDER its DDE command
"split" that often while it records (Split): RECORDER closes each channel's
.wav file and starts the next at once, with no sample lost or added (Dell
Pro Tower Plus, 416H, 10 December 2026: 425 splits every 0.25 s, every sync
pulse in place within 2.5 us). RECORDER lets no other program read a file
while it writes it, so this is how campy-live-view's audio section (u) sees
the audio as it is recorded: each piece as it closes, 30-75 ms after the
split. Pieces end on RECORDER's blocks (8192 samples, 33 ms at 250 kHz).
campy-session post's audio step joins them back into one file per channel
(Join) before it matches the sync pulses.

<recording>/audio/avisoft.json keeps what ran: the program, its arguments,
the configuration (and a copy of it), sync_channel, split_s and how many
splits were sent, and when it started and stopped. campy-session post's audio step (campy/post.py) reads it: with the
trigger's sync line (syncPin) wired to the UltraSoundGate's DIN of
sync_channel, campy-syncmatch puts every camera frame on the audio's clock.
"""

import glob, hashlib, json, os, re, shutil, struct, subprocess, sys, threading, time

from campy import strictjson

KEYS = {
	"config": ((str,), "", "RECORDER's configuration: a name in Documents\\Avisoft Bioacoustics\\Configurations\\"
		"RECORDER_USGH (with no underscore: RECORDER fails to record with one), or the path to an .ini (copied there as "
		"campy<name>.ini, letters and digits only)"),
	"exe": ((str,), "C:\\Program Files (x86)\\Avisoft Bioacoustics\\RECORDER USGH\\rec_usgh.exe",
		"RECORDER USGH's program"),
	"required": ((bool,), True, "no recording when RECORDER doesn't start (false: the cameras record without audio, "
		"said)"),
	"sync_channel": ((int,), 1, "the UltraSoundGate channel whose digital input (DIN) has the trigger's sync line "
		"(syncPin): campy-session post's audio step matches it (campy-syncmatch)"),
	"start_timeout_s": ((int, float), 20, "how long RECORDER may take to write a growing .wav file"),
	"stop_timeout_s": ((int, float), 30, "how long RECORDER may take to close, finishing its files"),
	"split_s": ((int, float), 0, "every this many seconds, RECORDER closes its .wav files and starts the next (its DDE "
		"command split), so that campy-live-view's audio section (u) reads the audio as it is recorded, about this far "
		"behind (RECORDER lets no other program read a file it is writing); campy-session post's audio step joins the "
		"pieces back into one file per channel. 0.25 or more (more often, RECORDER drops out far more); 0: off"),
	}
SPLIT_MIN_S = 0.25 # RECORDER splits on its blocks (8192 samples: 33 ms at 250 kHz), but split every 0.1 s it dropped out
# about four times as often a minute as every 0.25 s, in bursts that broke the sync (Dell Pro Tower Plus, 11 December)

FOLDER = "audio" # in the recording's folder
RECORD = "avisoft.json" # in it
JOINED = "joined.json" # in it: the pieces Join joined, so that an interrupted join is finished, never done twice
MAX_JOINED = 2**31 - 2**20 # bytes of samples in one joined file: under 2 GB, as RECORDER's own files are
WM_CLOSE = 0x0010


class AvisoftError(Exception):
	pass


def ConfigFolder():
	"""RECORDER USGH's configurations folder (where /CFG= names are looked up)."""
	return os.path.join(os.path.expanduser("~"), "Documents", "Avisoft Bioacoustics", "Configurations", "RECORDER_USGH")


def Wavs(folder):
	"""{path: bytes} of the .wav files under folder (RECORDER writes one folder per channel: ch1, ch2...)."""
	found = {}
	for path in glob.glob(os.path.join(glob.escape(folder), "**", "*.wav"), recursive=True):
		try:
			found[path] = os.path.getsize(path)
		except OSError:
			pass
	return found


def Dropouts(folder):
	"""
	[(when, [channels], seconds)]: the dropouts RECORDER logged in folder's
	ch<n>.log files (its own log, beside each channel's .wav files: a line
	"<date> <time> dropout" each time the UltraSoundGate's stream broke, and
	the audio's clock jumps there), with how long after its Monitoring_started
	(the audio's start, within a second: None when not logged). Once for the
	channels that logged it together: within SAME_DROPOUT_S of each other
	(RECORDER's channels can stamp one dropout a millisecond apart), each
	channel once. In time order. [] when none.
	"""
	logged = []
	for path in sorted(glob.glob(os.path.join(glob.escape(folder), "**", "*.log"), recursive=True)):
		try:
			with open(path, encoding="utf-8", errors="replace") as f:
				lines = f.read().splitlines()
		except OSError:
			continue
		label = os.path.splitext(os.path.basename(path))[0]
		started = None
		for line in lines:
			fields = [x.strip() for x in line.split("\t")]
			if len(fields) < 3:
				continue
			if fields[2] == "Monitoring_started" and started is None:
				started = When(fields[0], fields[1])
			elif fields[2].lower() == "dropout":
				at = When(fields[0], fields[1])
				seconds = (at - started).total_seconds() if at is not None and started is not None else None
				logged.append(("{} {}".format(fields[0], fields[1]), at, label, seconds))
	found = [] # [when, at, [labels], seconds]
	for when, at, label, seconds in sorted(logged, key=lambda d: Sortable(d[0])):
		same = next((d for d in found if label not in d[2] and (d[0] == when or (at is not None and d[1] is not None
			and abs((at - d[1]).total_seconds()) <= SAME_DROPOUT_S))), None)
		if same is None:
			found.append([when, at, [label], seconds])
		else:
			same[2].append(label)
	return [(when, labels, seconds) for when, _, labels, seconds in found]


SAME_DROPOUT_S = 0.1


def When(day, clock):
	# RECORDER's log's "mm/dd/yy" and "HH:MM:SS.fff": a datetime, or None
	import datetime
	try:
		return datetime.datetime.strptime("{} {}".format(day, clock), "%m/%d/%y %H:%M:%S.%f")
	except ValueError:
		return None


def Sortable(when):
	# RECORDER's "mm/dd/yy HH:MM:SS.fff", sortable (the year first); else as it is
	day = re.match(r"(\d+)/(\d+)/(\d+) (.*)$", when)
	return "{}/{:0>2}/{:0>2} {}".format(day.group(3), day.group(1), day.group(2), day.group(4)) if day else when


def ProgramRunning(exe):
	"""True when RECORDER (exe's name) is running on this computer; False elsewhere than Windows or when unknown."""
	if sys.platform != "win32":
		return False
	name = os.path.basename(exe)
	try:
		out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq {}".format(name), "/FO", "CSV", "/NH"],
			capture_output=True, text=True, timeout=30)
	except (OSError, subprocess.TimeoutExpired):
		return False
	return name.lower() in out.stdout.lower()


# ------------------------------------------------------------------ RECORDER's windows (Windows only)

def _User32():
	import ctypes
	from ctypes import wintypes
	user32 = ctypes.WinDLL("user32", use_last_error=True)
	proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
	user32.EnumWindows.argtypes = [proc, wintypes.LPARAM]
	user32.EnumChildWindows.argtypes = [wintypes.HWND, proc, wintypes.LPARAM]
	user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
	user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
	user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
	user32.IsWindowVisible.argtypes = [wintypes.HWND]
	user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
	return ctypes, wintypes, user32, proc


def Windows(pid):
	"""[(hwnd, class, title, [child texts])]: pid's visible top-level windows. [] elsewhere than Windows."""
	if sys.platform != "win32":
		return []
	ctypes, wintypes, user32, proc = _User32()

	def text(h):
		buf = ctypes.create_unicode_buffer(1024)
		user32.GetWindowTextW(h, buf, 1024)
		return buf.value

	def cls(h):
		buf = ctypes.create_unicode_buffer(256)
		user32.GetClassNameW(h, buf, 256)
		return buf.value

	tops = []

	def each(h, _):
		owner = wintypes.DWORD()
		user32.GetWindowThreadProcessId(h, ctypes.byref(owner))
		if owner.value == pid and user32.IsWindowVisible(h):
			tops.append(h)
		return True
	user32.EnumWindows(proc(each), 0)
	out = []
	for h in tops:
		kids = []

		def kid(c, _):
			t = text(c)
			if t:
				kids.append(t.replace("\r", " ").replace("\n", " "))
			return True
		user32.EnumChildWindows(h, proc(kid), 0)
		out.append((h, cls(h), text(h), kids))
	return out


def Dialogs(pid):
	"""The text of each dialog pid shows (a message box's class is #32770), one string each."""
	return [" ".join(t for t in [title] + kids if t) for _, cls, title, kids in Windows(pid) if cls == "#32770"]


def AskToClose(pid):
	"""WM_CLOSE to each of pid's visible windows, as their close buttons: how many were asked."""
	windows = Windows(pid)
	if windows:
		_, _, user32, _ = _User32()
		for h, _, _, _ in windows:
			user32.PostMessageW(h, WM_CLOSE, 0, 0)
	return len(windows)


class Dde:
	"""
	RECORDER's DDE commands (application RECORDER, topic main): Execute("split") closes its .wav files and starts the
	next. Windows only; made, used and closed in one thread (a DDE instance is the thread's that made it).
	"""

	XTYP_EXECUTE, APPCMD_CLIENTONLY, CP_WINUNICODE = 0x4050, 0x10, 1200

	def __init__(self, app="RECORDER", topic="main", timeout_ms=2000):
		import ctypes
		from ctypes import wintypes as W
		self.ctypes, self.timeout = ctypes, timeout_ms
		u = self.user32 = ctypes.WinDLL("user32")
		self.callback = ctypes.WINFUNCTYPE(ctypes.c_void_p, W.UINT, W.UINT, ctypes.c_void_p, ctypes.c_void_p,
			ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t)(lambda *a: None)
		u.DdeInitializeW.argtypes = [ctypes.POINTER(W.DWORD), type(self.callback), W.DWORD, W.DWORD]
		u.DdeCreateStringHandleW.restype = ctypes.c_void_p
		u.DdeCreateStringHandleW.argtypes = [W.DWORD, W.LPCWSTR, ctypes.c_int]
		u.DdeConnect.restype = ctypes.c_void_p
		u.DdeConnect.argtypes = [W.DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
		u.DdeClientTransaction.restype = ctypes.c_void_p
		u.DdeClientTransaction.argtypes = [ctypes.c_void_p, W.DWORD, ctypes.c_void_p, ctypes.c_void_p, W.UINT, W.UINT,
			W.DWORD, ctypes.POINTER(W.DWORD)]
		u.DdeGetLastError.argtypes = [W.DWORD]
		u.DdeDisconnect.argtypes = [ctypes.c_void_p]
		u.DdeFreeStringHandle.argtypes = [W.DWORD, ctypes.c_void_p]
		u.DdeUninitialize.argtypes = [W.DWORD]
		self.inst = W.DWORD(0)
		code = u.DdeInitializeW(ctypes.byref(self.inst), self.callback, self.APPCMD_CLIENTONLY, 0)
		if code:
			raise OSError("DdeInitialize failed: {:#x}".format(code))
		self.app = u.DdeCreateStringHandleW(self.inst, app, self.CP_WINUNICODE)
		self.topic = u.DdeCreateStringHandleW(self.inst, topic, self.CP_WINUNICODE)

	def Execute(self, command):
		"""None when RECORDER took the command; else why not."""
		ctypes, u = self.ctypes, self.user32
		conv = u.DdeConnect(self.inst, self.app, self.topic, None)
		if not conv:
			return "RECORDER answers no DDE conversation (error {:#x})".format(u.DdeGetLastError(self.inst))
		try:
			data = ctypes.create_unicode_buffer(command)
			result = ctypes.c_ulong(0)
			done = u.DdeClientTransaction(ctypes.cast(data, ctypes.c_void_p), ctypes.sizeof(data), conv, None, 0,
				self.XTYP_EXECUTE, self.timeout, ctypes.byref(result))
			return None if done else "RECORDER didn't take {!r} (DDE error {:#x})".format(command,
				u.DdeGetLastError(self.inst))
		finally:
			u.DdeDisconnect(conv)

	def Close(self):
		u = self.user32
		for h in (self.app, self.topic):
			if h:
				u.DdeFreeStringHandle(self.inst, h)
		u.DdeUninitialize(self.inst)


class NoDde:
	"""Elsewhere than Windows: there is no RECORDER to split."""

	def Execute(self, command):
		return "DDE is Windows only"

	def Close(self):
		pass


# ------------------------------------------------------------------ RECORDER around a recording

class Avisoft:
	"""
	RECORDER USGH for one recording at a time: Check, Start(folder), Stop(). The parts that touch Windows are
	arguments, so that tests run a stand-in RECORDER anywhere: popen starts it, dialogs(pid) reads its dialogs, close(proc)
	asks it to close (on Windows, WM_CLOSE to its windows; elsewhere, SIGTERM).
	"""

	def __init__(self, section, say=print, popen=subprocess.Popen, dialogs=None, close=None, running=None,
			config_folder=None, dde=None):
		self.section, self.say = section, say
		self.dde = dde or (Dde if sys.platform == "win32" else NoDde) # made in the thread that splits
		self.splitter, self.splitStop, self.splits = None, threading.Event(), None
		self.popen = popen
		self.dialogs = dialogs or Dialogs
		self.close = close or self.Close
		self.running = running or ProgramRunning
		self.config_folder = config_folder or ConfigFolder()
		self.proc, self.folder, self.record = None, None, None
		if not section.get("config"):
			raise AvisoftError("avisoft.config: give RECORDER's configuration, the name of one in {} or the path to an "
				".ini.".format(self.config_folder))
		if not section.get("sync_channel") or section["sync_channel"] < 1:
			raise AvisoftError("avisoft.sync_channel: {!r} is not a channel (1, 2, ...).".format(section.get("sync_channel")))
		split = section.get("split_s") or 0
		if split < 0 or 0 < split < SPLIT_MIN_S:
			raise AvisoftError("avisoft.split_s: {!r} is not 0 (off) or {:g} s or more: split more often, RECORDER drops "
				"out far more, in bursts that break the audio's sync (docs/sync.md, Dropouts).".format(split, SPLIT_MIN_S))

	@staticmethod
	def Close(proc):
		if sys.platform == "win32":
			return AskToClose(proc.pid) > 0
		proc.terminate()
		return True

	def ConfigName(self):
		"""(the /CFG= name, the .ini's path): a path is copied into RECORDER's folder as campy<name>.ini first, its
		name in letters and digits only (RECORDER fails to record with a configuration whose name has an underscore)."""
		given = self.section["config"]
		if os.path.dirname(given):
			if not os.path.isfile(given):
				raise AvisoftError("avisoft.config: {} isn't there.".format(given))
			name = "campy" + re.sub(r"[^A-Za-z0-9]", "", os.path.splitext(os.path.basename(given))[0]) + ".ini"
			os.makedirs(self.config_folder, exist_ok=True)
			shutil.copyfile(given, os.path.join(self.config_folder, name))
			return name, os.path.join(self.config_folder, name)
		if "_" in given:
			raise AvisoftError("avisoft.config: {} has an underscore in its name, and RECORDER USGH fails to record with "
				"such a configuration (a USB Interface Error dialog, a hang or a crash). Rename it, or give its path: campy "
				"then records with a copy named in letters and digits only.".format(given))
		path = os.path.join(self.config_folder, given)
		if not os.path.isfile(path):
			raise AvisoftError("avisoft.config: no {} in RECORDER's configurations folder, {}.".format(given,
				self.config_folder))
		return given, path

	def Check(self):
		"""Before Start: the program is there and isn't running. AvisoftError says what's wrong."""
		exe = self.section["exe"]
		if not os.path.isfile(exe):
			raise AvisoftError("RECORDER USGH isn't at {} (avisoft.exe).".format(exe))
		if self.running(exe):
			raise AvisoftError("RECORDER USGH is open already: close it, so that campy can start it with the "
				"recording's folder (an open RECORDER holds the UltraSoundGate).")
		self.ConfigName()

	def Start(self, recording):
		"""RECORDER recording into <recording>/audio, once a .wav file there grows: the text to say. AvisoftError."""
		self.Check()
		name, ini = self.ConfigName()
		folder = os.path.join(recording, FOLDER)
		os.makedirs(folder, exist_ok=True)
		shutil.copyfile(ini, os.path.join(folder, os.path.basename(ini))) # the configuration it ran, with the audio
		exe = self.section["exe"]
		args = [exe, "/CFG={}".format(name), "/DIR={}".format(folder), "/AUT"]
		self.folder = folder
		split = self.section.get("split_s") or 0
		self.record = {"program": exe, "args": args[1:], "config": name, "sync_channel": self.section["sync_channel"],
			"split_s": split, "started": None, "stopped": None, "files": {}}
		self.Write()
		t0 = time.monotonic()
		try:
			self.proc = self.popen(args, cwd=os.path.dirname(exe) or None, stdin=subprocess.DEVNULL)
		except OSError as e:
			raise AvisoftError("RECORDER USGH didn't start: {}".format(e))
		self.record["pid"] = self.proc.pid
		sizes = {}
		while True:
			time.sleep(0.25)
			if self.proc.poll() is not None:
				code, self.proc = self.proc.returncode, None
				self.Ended("closed by itself before it recorded (exit code {})".format(code))
				raise AvisoftError("RECORDER USGH closed {:.0f} s after it started (exit code {}), writing no audio."
					.format(time.monotonic() - t0, code))
			said = self.dialogs(self.proc.pid)
			if said:
				self.Stop(why="it showed a dialog")
				raise AvisoftError("RECORDER USGH showed a dialog instead of recording: {}".format(" / ".join(said)))
			now = Wavs(folder)
			if any(path in sizes and size > sizes[path] for path, size in now.items()):
				break
			sizes = now
			if time.monotonic() - t0 > self.section["start_timeout_s"]:
				self.Stop(why="it wrote no audio")
				raise AvisoftError("RECORDER USGH wrote no growing .wav file in {} within {:g} s (avisoft.start_timeout_s)."
					" Is the UltraSoundGate plugged in, and does {} record (it is started with /AUT)?".format(folder,
					self.section["start_timeout_s"], name))
		self.record["started"] = time.time()
		said = "recording into {} ({}), {:.1f} s after it started".format(folder, name, time.monotonic() - t0)
		if split:
			self.splits = self.record["splits"] = {"sent": 0, "failed": 0, "why": None}
			self.splitStop.clear()
			self.splitter = threading.Thread(target=self.Split, args=(split,), name="campy avisoft split", daemon=True)
			self.splitter.start()
			said += "; its files closed every {:g} s (avisoft.split_s), so campy-live-view can read them".format(split)
		self.Write()
		return said

	def Split(self, every):
		"""The splitting thread: RECORDER's DDE split every `every` s, until StopSplitting; counted in avisoft.json."""
		splits = self.splits
		try:
			dde = self.dde()
		except Exception as e: # no DDE at all: said once, and the recording goes on unsplit
			splits["failed"] += 1
			splits["why"] = "no DDE: {}".format(e)
			return
		try:
			due = time.monotonic() + every
			while not self.splitStop.wait(max(0.0, due - time.monotonic())):
				why = dde.Execute("split")
				if why is None:
					splits["sent"] += 1
				else:
					splits["failed"] += 1
					splits["why"] = splits["why"] or why
				due += every
				if due < time.monotonic(): # held up (a slow answer): the next one on time, not a burst to catch up
					due = time.monotonic() + every
		finally:
			dde.Close()

	def StopSplitting(self):
		if self.splitter is not None:
			self.splitStop.set()
			self.splitter.join(10)
			self.splitter = None

	def SplitText(self):
		s = self.splits
		if not s:
			return ""
		text = "; {} splits".format(s["sent"])
		if s["failed"]:
			text += ", {} failed ({})".format(s["failed"], s["why"])
		return text

	def Stop(self, why=None):
		"""RECORDER asked to close, so it finishes its files (killed only after stop_timeout_s): the text to say."""
		self.StopSplitting() # before RECORDER closes: never a split to a RECORDER that is finishing its files
		proc, self.proc = self.proc, None
		if proc is None:
			return "not running"
		if proc.poll() is not None:
			text = "it had closed by itself during the recording (exit code {})".format(proc.returncode)
			self.Ended(text)
			return text + self.SplitText()
		t0 = time.monotonic()
		asked = False
		try:
			asked = self.close(proc)
		except OSError:
			pass
		try:
			proc.wait(self.section["stop_timeout_s"] if asked else 2)
			text = "closed{} {:.1f} s after it was asked to".format(" ({})".format(why) if why else "",
				time.monotonic() - t0)
		except subprocess.TimeoutExpired:
			proc.kill()
			proc.wait(10)
			text = ("killed: it {} within {:g} s (avisoft.stop_timeout_s), so its last .wav file may lack its end"
				.format("didn't close" if asked else "had no window to close", self.section["stop_timeout_s"]))
		self.Ended(text)
		return text + self.SplitText()

	def Ended(self, text):
		if self.record is not None:
			self.record.update(stopped=time.time(), end=text, files={os.path.relpath(p, self.folder): n for p, n in
				sorted(Wavs(self.folder).items())})
			self.Write()

	def Running(self):
		return self.proc is not None and self.proc.poll() is None

	def Write(self):
		if self.folder is None:
			return
		path = os.path.join(self.folder, RECORD)
		with open(path + ".tmp", "w") as f:
			strictjson.dump(self.record, f, indent=1)
		os.replace(path + ".tmp", path)


def Recorded(folder):
	"""<recording>/audio/avisoft.json, or None."""
	try:
		with open(os.path.join(folder, FOLDER, RECORD)) as f:
			return json.load(f)
	except (OSError, ValueError):
		return None


# ------------------------------------------------------------------ a split recording's pieces, joined (post's audio step)

def Piece(path):
	"""
	(format, data offset, data bytes, file bytes) of a closed .wav file, or (None, why): closed when its header's RIFF
	size says its whole length, as RECORDER writes it on closing the file. A piece still being written (a RECORDER
	killed: its header all zeros) is not one.
	"""
	from campy.liveaudio import HEADER_BYTES, Header, WavError
	try:
		with open(path, "rb") as f:
			head = f.read(HEADER_BYTES)
			length = os.fstat(f.fileno()).st_size
	except OSError as e:
		return None, "cannot read it: {}".format(e.strerror or e)
	try:
		fmt = Header(head)
	except WavError as e:
		return None, str(e)
	if fmt is None:
		return None, "its header isn't all there"
	if struct.unpack("<I", head[4:8])[0] != length - 8 or fmt["offset"] + fmt["size"] > length:
		return None, "not closed: its header doesn't say its length (RECORDER didn't finish it)"
	return (fmt, fmt["offset"], fmt["size"], length), None


def Join(folder, say=print, max_bytes=MAX_JOINED):
	"""
	A split recording's audio (avisoft.split_s; folder: <recording>/audio) joined back into one .wav file per channel,
	as RECORDER writes one unsplit: each channel's pieces, in RECORDER's order (their names' file numbers), into the
	first one's name, with its header and its closing chunk (RECORDER's own) and every piece's samples, up to
	max_bytes of samples a file (then another file). Each joined file is read back and checked against the pieces'
	samples (SHA-256) before the pieces are deleted; one that doesn't match, or can't be written, leaves its pieces as
	they were. A piece that isn't a closed .wav file ends what is joined before it and is kept. joined.json says what
	was joined, so that a join cut short (a power cut) is finished when the step runs again, and never done twice.
	Returns what it did, in words.
	"""
	record_path = os.path.join(folder, JOINED)
	try:
		with open(record_path) as f:
			record = json.load(f)
	except (OSError, ValueError):
		record = {"files": []}
	done = [Finish(folder, entry, say) for entry in record["files"] if entry.get("state") != "done"]
	if done:
		WriteJoined(record_path, record)
	outputs = {os.path.normcase(os.path.join(folder, e["folder"], e["file"])) for e in record["files"]}
	joined, kept, failed = [], [], []
	for where in sorted(set(os.path.dirname(p) for p in Wavs(folder))):
		names = sorted(n for n in os.listdir(where) if n.lower().endswith(".wav"))
		group, total, key = [], 0, None

		def flush():
			if len(group) > 1:
				entry = JoinGroup(folder, where, group, total, say)
				if entry is None:
					failed.append(os.path.relpath(os.path.join(where, group[0][0]), folder))
				else:
					record["files"].append(entry)
					WriteJoined(record_path, record)
					Finish(folder, entry, say)
					WriteJoined(record_path, record)
					joined.append((os.path.relpath(os.path.join(where, entry["file"]), folder), len(entry["pieces"])))
			group.clear()
		for name in names:
			path = os.path.join(where, name)
			if os.path.normcase(path) in outputs:
				flush()
				total, key = 0, None
				continue
			piece, why = Piece(path)
			if piece is None:
				flush()
				total, key = 0, None
				kept.append("{}: {}".format(os.path.relpath(path, folder), why))
				continue
			fmt = piece[0]
			k = (fmt["rate"], fmt["channels"], fmt["bits"], fmt["kind"], fmt["block"])
			if group and (k != key or total + piece[2] > max_bytes):
				flush()
				total = 0
			group.append((name, piece))
			total, key = total + piece[2], k
		flush()
	parts = []
	if joined:
		parts.append("joined {} pieces into {} file{} ({})".format(sum(n for _, n in joined), len(joined),
			"" if len(joined) == 1 else "s", ", ".join("{}: {}".format(f, n) for f, n in joined)))
	if failed:
		parts.append("not joined, pieces kept: {}".format(", ".join(failed)))
	if kept:
		parts.append("kept as it is: {}".format("; ".join(kept)))
	return "; ".join(parts) or "nothing to join"


def WriteJoined(path, record):
	with open(path + ".tmp", "w") as f:
		strictjson.dump(record, f, indent=1)
		f.flush()
		os.fsync(f.fileno())
	os.replace(path + ".tmp", path)


def JoinGroup(folder, where, group, total, say):
	"""One joined file from group's pieces, written beside them as <first>.joining and checked: its entry for
	joined.json (state "checked"), or None when it can't be (said; the pieces untouched)."""
	first, (fmt, offset, size, length) = group[0]
	out = os.path.join(where, first + ".joining")
	pad = total & 1
	try:
		free = shutil.disk_usage(where).free
		if free < total + (64 << 20):
			say("not joining {} ({} pieces): {:.1f} GB free, {:.1f} GB needed".format(first, len(group), free / 1e9,
				total / 1e9))
			return None
		with open(os.path.join(where, first), "rb") as f:
			header = bytearray(f.read(offset))
			f.seek(offset + size + (size & 1))
			closing = f.read() # RECORDER's own chunk after the samples, the first piece's
		struct.pack_into("<I", header, 4, offset - 8 + total + pad + len(closing))
		struct.pack_into("<I", header, fmt["size_at"], total)
		digest = hashlib.sha256()
		with open(out, "wb") as o:
			o.write(header)
			for name, (_, off, n, _) in group:
				with open(os.path.join(where, name), "rb") as f:
					f.seek(off)
					left = n
					while left:
						chunk = f.read(min(left, 8 << 20))
						if not chunk:
							raise OSError("{} ended early".format(name))
						digest.update(chunk)
						o.write(chunk)
						left -= len(chunk)
			o.write(b"\0" * pad + closing)
			o.flush()
			os.fsync(o.fileno())
		# Read back: its header's sizes, and its samples, as the pieces' were
		piece, why = Piece(out)
		if piece is None or piece[1] != offset or piece[2] != total:
			raise OSError("its header reads wrong ({})".format(why or "sizes"))
		check = hashlib.sha256()
		with open(out, "rb") as f:
			f.seek(offset)
			left = total
			while left:
				chunk = f.read(min(left, 8 << 20))
				if not chunk:
					raise OSError("it ended early")
				check.update(chunk)
				left -= len(chunk)
		if check.hexdigest() != digest.hexdigest():
			raise OSError("its samples read back differ from the pieces'")
	except OSError as e:
		say("not joining {} ({} pieces): {}".format(first, len(group), e))
		try:
			os.remove(out)
		except OSError:
			pass
		return None
	return {"folder": os.path.relpath(where, folder), "file": first, "pieces": [name for name, _ in group],
		"bytes": total, "sha256": digest.hexdigest(), "state": "checked"}


def Finish(folder, entry, say):
	"""A checked join made final: the joined file takes the first piece's name, and the other pieces are deleted.
	Done again from joined.json after a join cut short, from wherever it stopped."""
	where = os.path.join(folder, entry["folder"])
	first = os.path.join(where, entry["file"])
	out = first + ".joining"
	try:
		if os.path.exists(out):
			os.replace(out, first)
		piece, why = Piece(first)
		if piece is None or piece[2] != entry["bytes"]:
			say("{}: not the joined file joined.json says ({}); its pieces are kept".format(entry["file"],
				why or "{} bytes of samples, not {}".format(piece[2], entry["bytes"])))
			return False
		for name in entry["pieces"][1:]:
			path = os.path.join(where, name)
			if os.path.exists(path):
				os.remove(path)
	except OSError as e:
		say("{}: the join isn't finished: {}".format(entry["file"], e))
		return False
	entry["state"] = "done"
	return True
