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

<recording>/audio/avisoft.json keeps what ran: the program, its arguments,
the configuration (and a copy of it), sync_channel, and when it started and
stopped. campy-session post's audio step (campy/post.py) reads it: with the
trigger's sync line (syncPin) wired to the UltraSoundGate's DIN of
sync_channel, campy-syncmatch puts every camera frame on the audio's clock.
"""

import glob, json, os, re, shutil, subprocess, sys, time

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
	}

FOLDER = "audio" # in the recording's folder
RECORD = "avisoft.json" # in it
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


# ------------------------------------------------------------------ RECORDER around a recording

class Avisoft:
	"""
	RECORDER USGH for one recording at a time: Check, Start(folder), Stop(). The parts that touch Windows are
	arguments, so that tests run a stand-in RECORDER anywhere: popen starts it, dialogs(pid) reads its dialogs, close(proc)
	asks it to close (on Windows, WM_CLOSE to its windows; elsewhere, SIGTERM).
	"""

	def __init__(self, section, say=print, popen=subprocess.Popen, dialogs=None, close=None, running=None,
			config_folder=None):
		self.section, self.say = section, say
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
		self.record = {"program": exe, "args": args[1:], "config": name, "sync_channel": self.section["sync_channel"],
			"started": None, "stopped": None, "files": {}}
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
		self.Write()
		return "recording into {} ({}), {:.1f} s after it started".format(folder, name, time.monotonic() - t0)

	def Stop(self, why=None):
		"""RECORDER asked to close, so it finishes its files (killed only after stop_timeout_s): the text to say."""
		proc, self.proc = self.proc, None
		if proc is None:
			return "not running"
		if proc.poll() is not None:
			text = "it had closed by itself during the recording (exit code {})".format(proc.returncode)
			self.Ended(text)
			return text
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
		return text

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
