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

Once it records, its window is minimized (avisoft.window: minimized, the
default), to the taskbar, out of the way of the panel and the view; its
dialogs are left as they are. It is started shown as usual, never minimized.
On a Dell Pro Tower Plus with a 416H and RECORDER USGH 4.4.2.36 (18 December
2026, campytwomics.ini): started minimized (STARTUPINFO's SW_SHOWMINNOACTIVE),
it never began monitoring (no channel folders, no log) in 2 of 2 starts, and
closed when asked. Started as usual, it began monitoring in 9 of 9 and
recorded in 7, 1.3-1.4 s in; the other two had the 416H's trouble below (a
"USB Interface Error" dialog then an access violation, and a hang after it
began monitoring). Minimized once recording, it recorded on in 4 of 4, with
no dropouts, and closed when asked.
avisoft.window: normal leaves its window as RECORDER opens it.

A configuration whose name has an underscore is refused. On a Dell Pro
Tower Plus with a 416H and RECORDER USGH 4.4.2.36 (10 December 2026),
campy_cam416.ini failed 3 of 3 starts (a "USB Interface Error" dialog, a
hang, an access violation) and cam_416.ini 1 of 1 (an access violation).
The same file named cam416.ini, campy416.ini or campycam416.ini recorded
at every start, in between those failures, with no replug. campy's own
copy is named with letters and digits only. A good name makes these rare,
not gone: campytwomics.ini had them in 2 of 9 starts on 18 December 2026. Nor is an underscore always
fatal: on 21 December 2026 campy_twomics.ini, a copy of twomics.ini, recorded at 5 of 6 starts
(twomics.ini 6 of 7). Whether RECORDER then read it or the configuration it had used just before (the
same settings) can't be told, so the refusal stays. A stuck 416H gives the same
"USB Interface Error" (e0000b00) whatever the name: pnputil
/restart-device on the 416H (USB\\VID_0547&PID_0712), or a replug, clears it.

The cameras start only once RECORDER writes a .wav file there that grows
(avisoft.start_timeout_s): so the audio holds the trigger's first pulses. A
dialog RECORDER shows meanwhile (no UltraSoundGate, say) is read out and
RECORDER closed; the recording then doesn't start (avisoft.required, the
default), or starts without audio (required: false), said either way. A
dialog Windows keeps hidden doesn't end the start, but is said if RECORDER
then closes or writes nothing: on 18 December 2026 its "USB Interface
Error" stayed hidden until RECORDER crashed, and campy said no dialog.

From its start (Devices.WatchAudio, from campy-session's waits for
campy-live and campy-box, then its loop while the cameras record): RECORDER
closing by itself is said at once, its end written down and its exit code
and any dialog it had shown with it (read at every look, 0.1-0.2 s apart,
hidden ones too: Listed); and a RECORDER that still runs but has written
nothing for avisoft.still_s (Written: its ring buffer's write pointer with
avisoft.ring, else its .wav files' sizes) is said as hung, until it writes
again, as is one whose audio folder campy can't read for that long (its disk
or share dropped out). The panel's Audio step turns red, and the devices' watch sends an
alert (campy/devicewatch.py).

After campy ends (Devices.After): RECORDER is asked to close (WM_CLOSE to
its window, as its close button), so it finishes its files; killed only if
it hasn't closed within avisoft.stop_timeout_s. After a start that failed
(no growing .wav file, or a dialog), it is killed if it hasn't closed within
FAILED_START_CLOSE_S: it recorded nothing, so has no file to finish. On 18
December 2026 such a RECORDER didn't close when asked, and campy waited the
30 s of stop_timeout_s before it said the start had failed. A RECORDER still
there KILLED_WAIT_S after its kill (stuck in its USB driver, say), or one
Windows refuses to kill, is said too, and campy goes on.

RECORDER lets no other program read a .wav file while it writes it. With
avisoft.ring, campy turns on RECORDER's ring buffer in its copy of the
configuration ([Ring] flags=1, RingConfig): RECORDER then also writes the
audio as it comes into <recording>/audio/ring.wav, a fixed-size ring (its
[Ring] buffersize: 1,048,576 samples, about 4 s of two channels at 250 kHz)
with its write pointer in a RING chunk, which other programs may read while
it records. That is what campy-live-view's audio section (u) reads
(campy/liveaudio.py). On a Dell Pro Tower Plus with a 416H and RECORDER USGH
4.4.2.36 (14 December 2026, 8 cameras and live 3D), RECORDER moved the
pointer every 8,192 samples (33 ms), a program polling it every 10 ms had
each sync pulse 43 ms after it happened (median; 73 ms for 99 of 100), and
a 20-minute recording had no dropout and every sync pulse matched. ring.wav
and ring.ini are removed once RECORDER has closed: the channels' own files
hold all of it.

RECORDER writes a .wav file's header, its first 44 bytes, only as it closes
the file. Killed (as campy does above, or from Task Manager) or crashed, it
leaves 44 zeros there and the samples after them, and no program opens the
file: so in 3 of 3 recordings with RECORDER USGH 4.4.2.36 on a Dell Pro Tower
Plus (26 December 2026). Once RECORDER has gone, campy puts the header back
(MendWavs), as its end is written (Avisoft.Ended) and again in campy-session
post's audio step, when something beside the file says its sample rate
(Formats): another file of its channel that RECORDER did close, its ring
buffer, or the configuration it ran.

<recording>/audio/avisoft.json keeps what ran: the program, its arguments,
the configuration (and a copy of it), sync_channel, whether the ring buffer
was on, and when it started and stopped. A write campy can't make (a full
disk, or a reader holding the file for more than 2 s on Windows: Write) is
said, never a reason to stop. campy-session post's audio step (campy/post.py) reads it: with the
trigger's sync line (syncPin) wired to the UltraSoundGate's DIN of
sync_channel, campy-syncmatch puts every camera frame on the audio's clock.
"""

import glob, json, os, re, shutil, struct, subprocess, sys, time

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
	"start_timeout_s": ((int, float), 20, "how long RECORDER may take to write a growing .wav file: above 0"),
	"stop_timeout_s": ((int, float), 30, "how long RECORDER may take to close, finishing its files (after a start "
		"that recorded nothing, 5 s at most): above 0. -1 isn't \"no limit\" and is refused: give a large number, such as "
		"3600 (an hour)"),
	"ring": ((bool,), False, "RECORDER's ring buffer on (campy's copy of the configuration, [Ring] flags=1): it then "
		"also writes the audio as it comes into <recording>/audio/ring.wav, which campy-live-view's audio section (u) "
		"reads as it records, about 30-80 ms behind (RECORDER lets no program read its .wav files while it writes them); "
		"removed once RECORDER closes"),
	"still_s": ((int, float), 10, "while the recording runs, how long RECORDER may write nothing (its ring buffer's "
		"pointer with ring: true, else its .wav files) before it counts as hung: the panel's Audio step turns red and "
		"an alert goes out, until it writes again. 0: not watched; below 0 is refused"),
	"window": ((str,), "minimized", "RECORDER's window: minimized (once RECORDER records, to the taskbar, out of the "
		"way of the panel and the view; the window in front keeps the keyboard) or normal (as RECORDER opens it). Either "
		"way campy starts and closes RECORDER: leave it open while the recording runs"),
	}

WINDOW = ("minimized", "normal") # avisoft.window's choices
# The most start_timeout_s and stop_timeout_s take, 49 days: Python gives Windows a wait's milliseconds in 32 bits, so
# a longer stop_timeout_s would be cut short, to 0 for some numbers: RECORDER killed as soon as it is asked to close
LONGEST_WAIT_S = 4294967

FOLDER = "audio" # in the recording's folder
RECORD = "avisoft.json" # in it
RING_WAV, RING_INI = "ring.wav", "ring.ini" # RECORDER's ring buffer, in its base directory (/DIR: the audio folder)
RING_FLAGS = 1 # [Ring] flags: the ring buffer on (RECORDER USGH 4.4.2.36: 1 made ring.wav; 2, as saved, didn't)
WM_CLOSE = 0x0010
SW_SHOWMINNOACTIVE = 7 # ShowWindow: minimized, and the window in front stays in front, with the keyboard
HIDDEN = " (hidden)" # the end of a dialog's text (Dialogs) when Windows hasn't put it on screen
# How long a RECORDER whose start failed may take to close before it is killed (at most stop_timeout_s): it recorded
# nothing, so has no file to finish. A RECORDER that recorded closed 0.4-0.6 s after it was asked to (Dell Pro Tower
# Plus, 18 December 2026)
FAILED_START_CLOSE_S = 5
# How long a RECORDER that was killed may take to end before campy goes on without waiting: Windows ends a program only
# once its call into a driver (the UltraSoundGate's USB driver) returns
KILLED_WAIT_S = 10


class AvisoftError(Exception):
	pass


def ConfigFolder():
	"""RECORDER USGH's configurations folder (where /CFG= names are looked up)."""
	return os.path.join(os.path.expanduser("~"), "Documents", "Avisoft Bioacoustics", "Configurations", "RECORDER_USGH")


def Wavs(folder):
	"""{path: bytes} of the .wav files under folder (RECORDER writes one folder per channel: ch1, ch2...), its ring
	buffer's ring.wav left out (the same audio again, its last seconds, removed once RECORDER closes)."""
	found = {}
	for path in glob.glob(os.path.join(glob.escape(folder), "**", "*.wav"), recursive=True):
		if os.path.basename(path).lower() == RING_WAV:
			continue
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


def RingWritten(path):
	"""
	How far RECORDER has written its ring buffer (ring.wav at path): the
	bytes of samples written, every lap (its RING chunk's loop x size +
	last: campy/liveaudio.py's RingTail reads the samples). From the chunks'
	headers alone, without numpy (campy-session doesn't load it). None when
	the file isn't there, can't be read, or has no RING chunk yet.
	"""
	try:
		with open(path, "rb") as f:
			head = f.read(12)
			if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
				return None
			length = f.seek(0, os.SEEK_END)
			at = 12
			while at + 8 <= length:
				f.seek(at)
				chunk = f.read(8)
				if len(chunk) < 8:
					return None
				size = struct.unpack("<I", chunk[4:])[0]
				if chunk[:4] == b"RING":
					raw, fields = f.read(min(size, 256)), {}
					for tag in (b"last", b"loop", b"size"):
						i = raw.find(tag)
						if i < 0 or i + 12 > len(raw) or struct.unpack("<I", raw[i + 4:i + 8])[0] != 4:
							return None
						fields[tag] = struct.unpack("<I", raw[i + 8:i + 12])[0]
					return fields[b"loop"] * fields[b"size"] + fields[b"last"]
				at += 8 + size + (size & 1)
	except OSError:
		return None
	return None


# ------------------------------------------------------------------ the .wav files RECORDER didn't finish

HEADER = "<4sI4s4sIHHIIHH4sI" # a .wav file's first bytes, as RECORDER writes them: RIFF, WAVE, a 16-byte fmt chunk, data
HEADER_BYTES = struct.calcsize(HEADER) # 44: zeros until RECORDER closes the file
RAW = "Its sound is in it: import it as raw data (in Audacity: File > Import > Raw Data, 16-bit, little-endian, 1 channel, " \
	"an offset of 44 bytes, and the sample rate RECORDER recorded at)"


def WavFormat(head):
	"""(sample rate, channels, bits) of a .wav file's first 44 bytes, a header as RECORDER writes one; else None."""
	if len(head) < HEADER_BYTES:
		return None
	riff, _, kind, fmt, size, pcm, channels, rate, per_s, block, bits, data, _ = struct.unpack(HEADER, head[:HEADER_BYTES])
	if (riff, kind, fmt, size, pcm, data) != (b"RIFF", b"WAVE", b"fmt ", 16, 1, b"data") or not rate or not channels or \
			bits not in (8, 16, 24, 32) or block != channels * bits // 8 or per_s != rate * block:
		return None
	return rate, channels, bits


def FormatText(fmt):
	return "{:g} kHz, {} channel{}, {}-bit".format(fmt[0] / 1000, fmt[1], "" if fmt[1] == 1 else "s", fmt[2])


def OpenAlone(path):
	"""
	path open to read and write, while no other program has it open; OSError when one does. On Windows, where RECORDER
	runs, the system sees to that (a file opened to be shared with nobody). Elsewhere only a program that locks the file
	(flock) is seen, another campy say; a RECORDER that writes it over a share is refused by Windows there too.
	"""
	if sys.platform == "win32":
		import ctypes, msvcrt
		from ctypes import wintypes
		kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
		kernel32.CreateFileW.restype = wintypes.HANDLE
		kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
			wintypes.DWORD, wintypes.HANDLE]
		# GENERIC_READ | GENERIC_WRITE, shared with nobody (0), OPEN_EXISTING
		handle = kernel32.CreateFileW(path, 0xC0000000, 0, None, 3, 0, None)
		if handle is None or handle == wintypes.HANDLE(-1).value:
			raise ctypes.WinError(ctypes.get_last_error())
		return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY), "r+b", buffering=0)
	import fcntl
	f = open(path, "r+b", buffering=0)
	try:
		fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
	except BlockingIOError:
		f.close()
		raise
	except OSError:
		pass # a disk without locks
	return f


def SamplesEnd(f, length):
	"""Where the samples of the open .wav file end: its end, or RECORDER's own chunks (TIME, bext: 958 bytes on 26 December
	2026's files), which it adds as it closes a file. Killed between them and the header, it leaves both."""
	start = max(HEADER_BYTES, length - 4096)
	f.seek(start)
	tail = f.read(length - start)
	first = at = tail.find(b"TIME")
	while 0 <= at <= len(tail) - 8:
		size = struct.unpack("<I", tail[at + 4:at + 8])[0]
		at += 8 + size + (size & 1)
	return start + first if first >= 0 and at == len(tail) else length


def PutHeader(path, fmt):
	"""
	The header RECORDER would have written, put over the 44 zeros path begins with, for samples of the format fmt
	(WavFormat's). Nothing else of the file changes, its modified time included. True when done, False when it doesn't
	begin with zeros (it has its header by now), or why it was left as it was. OSError when another program has it open.
	"""
	rate, channels, bits = fmt
	block = channels * bits // 8
	with OpenAlone(path) as f:
		was = os.fstat(f.fileno())
		length = was.st_size
		if f.read(HEADER_BYTES) != bytes(HEADER_BYTES):
			return False
		if not any(f.read(1 << 16)):
			# A microphone's input is never that quiet: a copy that was cut short, say, whose file has only its length yet
			return "its first samples are zeros too, so it may not be a recording (a copy that was cut short, say)"
		size = SamplesEnd(f, length) - HEADER_BYTES
		if size <= 0 or size % block or length - 8 > 0xFFFFFFFF:
			return "its {:,} bytes aren't a whole number of samples that a .wav file can hold. {}".format(length, RAW)
		f.seek(0)
		f.write(struct.pack(HEADER, b"RIFF", length - 8, b"WAVE", b"fmt ", 16, 1, channels, rate, rate * block, block, bits,
			b"data", size))
	try:
		os.utime(path, ns=(was.st_atime_ns, was.st_mtime_ns)) # closed first: Windows sets it as a written file closes
	except OSError:
		pass # a share can refuse it, to one who doesn't own the file: its header is there all the same
	return True


def ConfigFormat(path, channel):
	"""
	(sample rate, 1, 16): the format of channel's .wav files (its folder's name: ch1) as the RECORDER configuration at
	path states it. RECORDER USGH 4.4.2 saves an active channel's name (name<n>) and UltraSoundGate (deviceid<n>), and
	each UltraSoundGate's rate (fAbtast<n>) and format<n>, 1 in the one whose files are 16-bit. None when it states no
	rate or another format, when its active channels don't all have the same, or when it has RECORDER decimate.
	"""
	try:
		with open(path, encoding="latin-1") as f:
			lines = f.read().splitlines()
	except OSError:
		return None
	section, values = "", {}
	for line in lines:
		line = line.strip().lower()
		if line.startswith("[") and line.endswith("]"):
			section = line[1:-1].strip()
		elif "=" in line:
			key, value = line.split("=", 1)
			values.setdefault((section, key.strip()), value.strip())
	names, found = set(), set()
	for (section, key), value in values.items():
		n = re.fullmatch(r"name(\d+)", key)
		if section == "configuration" and n and values.get((section, "active" + n.group(1))) == "1":
			device = values.get((section, "deviceid" + n.group(1)), "")
			names.add(value)
			found.add((values.get((section, "fabtast" + device), ""), values.get((section, "format" + device))))
	if channel.lower() not in names or len(found) != 1 or values.get(("enabledecimation", "channels"), "0") != "0":
		return None
	rate, bits = found.pop()
	return (int(rate), 1, 16) if re.fullmatch(r"[1-9][0-9]{3,6}", rate) and bits == "1" else None


def Formats(folder, path, closed, record):
	"""
	[(what says so, its format)], the surest first, for path, a .wav file in folder that RECORDER didn't finish: the
	files of its channel's folder that RECORDER closed (closed: {path: format}; it splits a long recording), its ring
	buffer, and the configuration it ran (record: avisoft.json's). RECORDER gives each channel a folder of its own, one
	channel a file; for a file outside one, the ring buffer says the format only when it has one channel.
	"""
	own = os.path.dirname(path)
	found = [(os.path.relpath(p, folder), fmt) for p, fmt in sorted(closed.items()) if os.path.dirname(p) == own]
	apart = os.path.normpath(own) != os.path.normpath(folder)
	try:
		with open(os.path.join(folder, RING_WAV), "rb") as f:
			ring = WavFormat(f.read(HEADER_BYTES))
	except OSError:
		ring = None
	if ring is not None and (apart or ring[1] == 1):
		found.append((RING_WAV, (ring[0], 1, ring[2])))
	config = os.path.basename(str(record.get("config") or ""))
	stated = ConfigFormat(os.path.join(folder, config), os.path.basename(own)) if config and apart else None
	if stated is not None:
		found.append((config, stated))
	return found


def MendWavs(folder, record=None, tries=20, pause_s=0.1):
	"""
	The .wav files under folder that RECORDER left without their header (their first 44 bytes zeros: it writes them only
	as it closes a file) given it back: ([{file, rate, channels, bits, from}], [{file, why}]), the files mended and
	those left as they were, why to be read after the file's name. Only once RECORDER has gone. A file with a header
	isn't touched, nor one that another program has open, tried again for up to 2 s (Windows' indexer may hold a file
	just closed). record: avisoft.json's.
	"""
	wavs, mended, left = sorted(Wavs(folder)), [], []
	unfinished = "can't be opened as it is: RECORDER hadn't finished it, so it has no header, and "

	def Leave(path, why):
		left.append({"file": os.path.relpath(path, folder), "why": why})

	def Each(do, paths):
		done, waiting = {}, list(paths)
		for k in range(tries):
			refused = {}
			for path in waiting:
				try:
					done[path] = do(path)
				except FileNotFoundError:
					pass # removed since it was listed
				except OSError as e:
					refused[path] = e
			waiting = list(refused)
			if not waiting:
				break
			if k < tries - 1:
				time.sleep(pause_s)
		for path in waiting:
			Leave(path, "may not open as it is: campy couldn't open it ({}) to put back the header it may lack. Another program "
				"may have it open: once none has, campy-session post <the recording's folder> puts it back".format(
				refused[path].strerror or refused[path]))
		return done

	def Head(path):
		with open(path, "rb") as f:
			return f.read(HEADER_BYTES), os.fstat(f.fileno()).st_size
	heads = Each(Head, wavs)
	closed = {path: WavFormat(head) for path, (head, _) in heads.items() if WavFormat(head)} # those with their header
	todo = {} # {path: (what says its format, the format)}
	for path, (head, length) in heads.items():
		if head[:4] in (b"RIFF", b"RF64", b"BW64"):
			continue # it has its header
		if any(head):
			Leave(path, "can't be opened: it begins with neither a .wav file's header nor the zeros RECORDER leaves there")
		elif length <= HEADER_BYTES:
			Leave(path, "can't be opened: RECORDER hadn't finished it, and it holds no sound")
		else:
			said = Formats(folder, path, closed, record or {})
			if len({fmt for _, fmt in said}) == 1:
				todo[path] = said[0]
			elif said:
				Leave(path, "{}what is beside it doesn't agree on its format ({}). {}".format(unfinished, "; ".join("{}: {}".format(
					what, FormatText(fmt)) for what, fmt in said), RAW))
			else:
				Leave(path, "{}nothing beside it says its sample rate. {}".format(unfinished, RAW))
	for path, done in Each(lambda path: PutHeader(path, todo[path][1]), todo).items():
		what, (rate, channels, bits) = todo[path]
		if done is True:
			mended.append({"file": os.path.relpath(path, folder), "rate": rate, "channels": channels, "bits": bits,
				"from": what})
		elif done:
			Leave(path, unfinished + done)
	return mended, left


def Mended(folder, record):
	"""MendWavs in folder, what it did written into record (avisoft.json's): (what to say, "" when every file has its
	header; the files left as they were, as in it)."""
	mended, left = MendWavs(folder, record)
	if mended:
		record["mended"] = record.get("mended", []) + mended
	record.pop("not_mended", None)
	if left:
		record["not_mended"] = left
	said = []
	if mended:
		said.append("RECORDER hadn't finished {}: no program could open {}, so campy put back the header {} lacked. The last "
			"moments of the sound may be missing".format(" and ".join("{} ({:g} kHz, as {} says)".format(m["file"], m["rate"] /
			1000, m["from"]) for m in mended), "it" if len(mended) == 1 else "them", "it" if len(mended) == 1 else "each"))
	said += ["{} {}".format(m["file"], m["why"]) for m in left]
	return "; ".join(said), [m["file"] for m in left]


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
	user32.IsIconic.argtypes = [wintypes.HWND]
	user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
	return ctypes, wintypes, user32, proc


def Windows(pid):
	"""[(hwnd, class, title, [child texts])]: pid's visible top-level windows. [] elsewhere than Windows."""
	return [(h, c, title, kids) for h, c, title, kids, _ in Listed(pid)]


def Listed(pid, hidden_dialogs=False):
	"""
	[(hwnd, class, title, [child texts], shown)]: pid's visible top-level
	windows, and with hidden_dialogs its dialogs (#32770) that Windows hasn't
	put on screen too (shown False). [] elsewhere than Windows.

	Nothing here sends pid's windows a message: EnumWindows, the class,
	IsWindowVisible, and GetWindowTextW, which for another program's window
	returns the text Windows keeps for it rather than asking the program
	(WM_GETTEXT; Microsoft's notes on GetWindowText). So a hung RECORDER
	can't hold campy up, and campy-session reads RECORDER's dialogs at every
	look (Devices.WatchAudio). tests/test_avisoft.py reads the dialog of a
	program that answers no message, and times a listing on CI's Windows
	runner.
	"""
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
		if owner.value == pid:
			shown = bool(user32.IsWindowVisible(h))
			if shown or hidden_dialogs and cls(h) == "#32770":
				tops.append((h, shown))
		return True
	user32.EnumWindows(proc(each), 0)
	out = []
	for h, shown in tops:
		kids = []

		def kid(c, _):
			t = text(c)
			if t:
				kids.append(t.replace("\r", " ").replace("\n", " "))
			return True
		user32.EnumChildWindows(h, proc(kid), 0)
		out.append((h, cls(h), text(h), kids, shown))
	return out


def Dialogs(pid, hidden=False):
	"""
	The text of each dialog pid shows (a message box's class is #32770), one
	string each. hidden: also each dialog Windows hasn't put on screen, its
	text ending HIDDEN. On a Dell Pro Tower Plus (18 December 2026, RECORDER
	USGH 4.4.2.36), RECORDER's "USB Interface Error" dialog was there but
	hidden 1.5 s into a start, and RECORDER crashed at most about 1.5 s later.
	"""
	return [" ".join(t for t in [title] + kids if t) + ("" if shown else HIDDEN) for _, cls, title, kids, shown in
		Listed(pid, hidden) if cls == "#32770"]


def AskToClose(pid):
	"""WM_CLOSE to each of pid's visible windows, as their close buttons: how many were asked."""
	windows = Windows(pid)
	if windows:
		_, _, user32, _ = _User32()
		for h, _, _, _ in windows:
			user32.PostMessageW(h, WM_CLOSE, 0, 0)
	return len(windows)


def Minimize(pid):
	"""Each of pid's visible top-level windows that is neither a dialog (#32770: those stay where campy and the user
	can read them) nor minimized already, minimized, the window in front keeping the keyboard (SW_SHOWMINNOACTIVE):
	how many. 0 elsewhere than Windows."""
	windows = [h for h, cls, _, _ in Windows(pid) if cls != "#32770"]
	if not windows:
		return 0
	_, _, user32, _ = _User32()
	done = 0
	for h in windows:
		if not user32.IsIconic(h):
			user32.ShowWindow(h, SW_SHOWMINNOACTIVE)
			done += 1
	return done


def RingConfig(text):
	"""
	(text, flags before): a RECORDER configuration's text with its ring buffer
	on, its [Ring] section's flags set to RING_FLAGS and nothing else changed
	(line endings kept). AvisoftError when it has no [Ring] flags line: a
	configuration RECORDER USGH 4.4.2 saved has one (flags=2, the ring off).
	"""
	lines = text.splitlines(keepends=True)
	section, at = None, []
	for k, line in enumerate(lines):
		stripped = line.strip()
		if stripped.startswith("[") and stripped.endswith("]"):
			section = stripped[1:-1].strip().lower()
		elif section == "ring" and re.match(r"(?i)flags\s*=", stripped):
			at.append(k)
	if len(at) != 1:
		raise AvisoftError("avisoft.ring: the configuration has {} [Ring] flags lines, not one, so campy can't turn its ring "
			"buffer on. Save it again in RECORDER USGH (4.4.2 or later: its Monitoring menu has Ring buffer...).".format(
			len(at)))
	line = lines[at[0]]
	was = line.split("=", 1)[1].strip()
	end = line[len(line.rstrip("\r\n")):]
	lines[at[0]] = "{}={}{}".format(line.split("=", 1)[0], RING_FLAGS, end)
	return "".join(lines), was


class Avisoft:
	"""
	RECORDER USGH for one recording at a time: Check, Start(folder), Stop(). The parts that touch Windows are
	arguments, so that tests run a stand-in RECORDER anywhere: popen starts it, dialogs(pid, hidden=) reads its dialogs
	(Dialogs: hidden, also those Windows keeps hidden, their text ending HIDDEN), close(proc)
	asks it to close (on Windows, WM_CLOSE to its windows; elsewhere, SIGTERM). With avisoft.window: minimized,
	minimize(pid) minimizes its windows once it records (Minimize); it is never started minimized, since RECORDER then
	doesn't record (the module's notes).
	"""

	def __init__(self, section, say=print, popen=subprocess.Popen, dialogs=None, close=None, running=None,
			config_folder=None, minimize=None):
		self.section, self.say = section, say
		self.popen = popen
		self.dialogs = dialogs or Dialogs
		self.close = close or self.Close
		self.minimize = minimize or Minimize
		self.running = running or ProgramRunning
		self.config_folder = config_folder or ConfigFolder()
		self.proc, self.folder, self.record = None, None, None
		self.killed = None # Stop: how RECORDER didn't close, when it was killed
		self.ending = None # Stop: the RECORDER whose end is written (StillThere)
		if not section.get("config"):
			raise AvisoftError("avisoft.config: give RECORDER's configuration, the name of one in {} or the path to an "
				".ini.".format(self.config_folder))
		if not section.get("sync_channel") or section["sync_channel"] < 1:
			raise AvisoftError("avisoft.sync_channel: {!r} is not a channel (1, 2, ...).".format(section.get("sync_channel")))
		if self.Window() not in WINDOW:
			raise AvisoftError("avisoft.window: {!r} is not one of {}.".format(self.Window(), ", ".join(WINDOW)))
		# "not (within the limits)" refuses .nan too, which is neither above nor below any number
		for key in ("start_timeout_s", "stop_timeout_s"):
			if not 0 < section[key] <= LONGEST_WAIT_S:
				raise AvisoftError("avisoft.{}: {!r} is not a number of seconds above 0 (at most {}, 49 days). There is no "
					"\"no limit\" here: for a long wait, give a large number, such as 3600 (an hour).".format(key, section[key],
					LONGEST_WAIT_S))
		if not 0 <= section["still_s"] < float("inf"):
			raise AvisoftError("avisoft.still_s: {!r} is not 0 or a number of seconds above it. To turn the watch for a hang "
				"off, give 0.".format(section["still_s"]))
		self.ringWas = None # with avisoft.ring: the configuration's [Ring] flags before campy turned the ring on

	def Window(self):
		return self.section.get("window", "minimized")

	@staticmethod
	def Close(proc):
		if sys.platform == "win32":
			return AskToClose(proc.pid) > 0
		proc.terminate()
		return True

	def ConfigName(self):
		"""(the /CFG= name, the .ini's path): a path is copied into RECORDER's folder as campy<name>.ini first, its
		name in letters and digits only (RECORDER fails to record with a configuration whose name has an underscore).
		With avisoft.ring, a name is copied so too, and the copy has its ring buffer on (RingConfig). AvisoftError when
		the .ini can't be read, or its copy can't be written."""
		given = self.section["config"]
		ring = bool(self.section.get("ring"))
		if os.path.dirname(given):
			if not os.path.isfile(given):
				raise AvisoftError("avisoft.config: {} isn't there.".format(given))
			return self.Copy(given, ring)
		if "_" in given and not ring:
			raise AvisoftError("avisoft.config: {} has an underscore in its name, and RECORDER USGH fails to record with "
				"such a configuration (a USB Interface Error dialog, a hang or a crash). Rename it, or give its path: campy "
				"then records with a copy named in letters and digits only.".format(given))
		path = os.path.join(self.config_folder, given)
		if not os.path.isfile(path):
			raise AvisoftError("avisoft.config: no {} in RECORDER's configurations folder, {}.".format(given,
				self.config_folder))
		if ring:
			return self.Copy(path, ring)
		self.Read(path) # one that can't be read is said by the panel's check, not only at the start, which copies it
		return given, path

	@staticmethod
	def Read(path):
		"""A configuration's bytes. AvisoftError when it can't be read."""
		try:
			with open(path, "rb") as f:
				return f.read()
		except OSError as e:
			raise AvisoftError("avisoft.config: campy can't read {} ({}). Check that it opens in Notepad. If it is in "
				"OneDrive or on a network drive, check that this is connected.".format(path, e.strerror or e))

	def Copy(self, path, ring):
		"""path copied into RECORDER's folder as campy<name>.ini (letters and digits only), with its ring buffer on when
		ring: (its name, its path). AvisoftError when that folder refuses it: it is in Documents, which Windows'
		Controlled folder access guards against programs it doesn't know (python.exe), and which may be kept in OneDrive."""
		name = "campy" + re.sub(r"[^A-Za-z0-9]", "", os.path.splitext(os.path.basename(path))[0]) + ".ini"
		out = os.path.join(self.config_folder, name)
		data = self.Read(path)
		if ring:
			text, self.ringWas = RingConfig(data.decode("latin-1"))
			data = text.encode("latin-1")
		try:
			os.makedirs(self.config_folder, exist_ok=True)
			with open(out + ".tmp", "wb") as f:
				f.write(data)
			os.replace(out + ".tmp", out)
		except OSError as e:
			try:
				os.remove(out + ".tmp")
			except OSError:
				pass # it wasn't made, or can't be removed either
			# The program Windows blocks: a computer has several python.exe, and a venv's only starts another
			python = getattr(sys, "_base_executable", None) or sys.executable
			raise AvisoftError("avisoft.config: campy can't write its copy of the configuration for RECORDER, {} ({}). If "
				"Windows' Controlled folder access is on, allow {} through it (Windows Security > Virus & threat "
				"protection > Manage ransomware protection), then close the panel and open it again. If Documents is in "
				"OneDrive or on a network drive, check that this is connected.".format(out, e.strerror or e, python))
		return name, out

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
		try:
			os.makedirs(folder, exist_ok=True)
			shutil.copyfile(ini, os.path.join(folder, os.path.basename(ini))) # the configuration it ran, with the audio
		except OSError as e:
			raise AvisoftError("campy can't write to the recording's audio folder, {} ({}). Check that its disk is connected, "
				"has free space and lets you write to it.".format(folder, e.strerror or e))
		exe = self.section["exe"]
		args = [exe, "/CFG={}".format(name), "/DIR={}".format(folder), "/AUT"]
		self.folder, self.ending = folder, None
		ring = bool(self.section.get("ring"))
		self.record = {"program": exe, "args": args[1:], "config": name, "sync_channel": self.section["sync_channel"],
			"ring": ring, "started": None, "stopped": None, "files": {}}
		if ring:
			self.record["ring_flags_before"] = self.ringWas
		minimized = self.Window() == "minimized"
		self.record["window"] = {"asked": self.Window()}
		self.Write()
		t0 = time.monotonic()
		try:
			self.proc = self.popen(args, cwd=os.path.dirname(exe) or None, stdin=subprocess.DEVNULL)
		except OSError as e:
			raise AvisoftError("RECORDER USGH didn't start: {}".format(e))
		self.record["pid"] = self.proc.pid
		sizes, seen = {}, ""
		while True:
			time.sleep(0.25)
			if self.proc.poll() is not None:
				code, self.proc = self.proc.returncode, None
				self.Ended("closed by itself before it recorded (exit code {}){}".format(code, seen))
				raise AvisoftError("RECORDER USGH closed {:.0f} s after it started (exit code {}), writing no audio{}."
					.format(time.monotonic() - t0, code, seen))
			# A dialog on screen ends the start. One Windows keeps hidden doesn't (a RECORDER that records may have
			# one, for all campy knows), but is said if RECORDER then closes or writes nothing: on 18 December 2026
			# RECORDER's "USB Interface Error" was hidden until it crashed (Dialogs)
			said = self.dialogs(self.proc.pid, hidden=True)
			if said:
				seen = "; it had shown a dialog: {}".format(" / ".join(said))
			shown = [text for text in said if not text.endswith(HIDDEN)]
			if shown:
				killed = self.FailedStartStop("it showed a dialog")
				raise AvisoftError("RECORDER USGH showed a dialog instead of recording: {}{}".format(" / ".join(shown),
					killed))
			now = Wavs(folder)
			if any(path in sizes and size > sizes[path] for path, size in now.items()):
				break
			sizes = now
			if time.monotonic() - t0 > self.section["start_timeout_s"]:
				killed = self.FailedStartStop("it wrote no audio")
				raise AvisoftError("RECORDER USGH wrote no growing .wav file in {} within {:g} s (avisoft.start_timeout_s)"
					"{}{}. Is the UltraSoundGate plugged in, and does {} record (it is started with /AUT)?".format(folder,
					self.section["start_timeout_s"], seen, killed, name))
		self.record["started"] = time.time()
		said = "recording into {} ({}), {:.1f} s after it started".format(folder, name, time.monotonic() - t0)
		if ring:
			said += "; its ring buffer on (avisoft.ring), so campy-live-view can read the audio as it records"
		if minimized:
			# Only now: started minimized, RECORDER doesn't record. A failure is written down, never a reason to stop
			try:
				self.record["window"]["windows_minimized"] = self.minimize(self.proc.pid)
			except OSError as e:
				self.record["window"]["minimize_failed"] = str(e)
			said += "; its window minimized (avisoft.window), in the taskbar: leave it open"
		self.Write()
		return said

	def FailedStartStop(self, why):
		"""Stop after a start that failed (why), RECORDER killed if it hasn't closed within FAILED_START_CLOSE_S: what
		to add to the start's failure ("" if it closed when asked)."""
		self.Stop(why=why, recorded=False)
		return "; it {}".format(self.killed) if self.killed else ""

	def Stop(self, why=None, recorded=True):
		"""RECORDER asked to close, so it finishes its files (killed only after stop_timeout_s; when it recorded
		nothing, after FAILED_START_CLOSE_S at most): the text to say. A RECORDER that outlives its kill, or that can't be
		killed, is said and never raised: before, it ended campy-session in the middle of the recording's end."""
		proc, self.proc = self.proc, None
		self.killed = None # how it didn't close and what the kill did, when it recorded nothing and was killed
		self.stuck = False # still there when campy went on, whatever the kill did
		if proc is None:
			return "not running"
		self.ending = proc
		if proc.poll() is not None:
			text = "it had closed by itself during the recording (exit code {})".format(proc.returncode)
			return self.Ended(text)
		t0 = time.monotonic()
		asked = False
		try:
			asked = self.close(proc)
		except OSError:
			pass
		wait_s = self.section["stop_timeout_s"] if asked else 2
		if not recorded:
			wait_s = min(wait_s, FAILED_START_CLOSE_S)
		try:
			proc.wait(wait_s)
			text = "closed{} {:.1f} s after it was asked to".format(" ({})".format(why) if why else "",
				time.monotonic() - t0)
		except subprocess.TimeoutExpired:
			killed, there = "killed", ""
			try:
				proc.kill()
			except OSError as e: # Windows can refuse it (access denied) while RECORDER is still there
				killed = "couldn't be killed ({})".format(e.strerror or e)
			try:
				proc.wait(KILLED_WAIT_S)
			except subprocess.TimeoutExpired:
				self.stuck = True
				there = ("; it still hadn't ended {:g} s later, when campy went on, and may hold the UltraSoundGate and its "
					"files: until it has gone, the next start can be refused (RECORDER USGH is open already)".format(
					KILLED_WAIT_S))
			if recorded:
				text = ("{}: it {} within {:g} s (avisoft.stop_timeout_s), so its last .wav file may lack its end{}".format(
					killed, "didn't close" if asked else "had no window to close", self.section["stop_timeout_s"], there))
			else:
				didnt = "didn't close within {:g} s of being asked".format(wait_s) if asked else "had no window to close"
				self.killed = "{}, {}{}".format(didnt, "so campy killed it" if killed == "killed" else "and " + killed, there)
				text = "{}{}: it {}, and had recorded nothing to finish{}".format(killed, " ({})".format(why) if why else "",
					didnt, there)
		return self.Ended(text)

	unfinished = "" # what the last end said of the .wav files RECORDER didn't finish (Mended)

	def StillThere(self):
		"""Whether the RECORDER whose end is written still runs, as one that outlived its kill does. campy-session asks the
		process it started, not Windows' list by its id: that can say running for up to 8 ms after a program has ended
		(measured on Windows 11), and campy comes here right after its kill. RECORDER's keeper, which didn't start it, asks
		psutil, as it did while it waited for the end (recorderkeep.Recorder)."""
		proc = self.proc or self.ending
		return proc is not None and proc.poll() is None

	def Ended(self, text):
		"""RECORDER ended (text: how): the .wav files it didn't finish given their header (Mended), its ring buffer's files
		removed, avisoft.json written. The text to say."""
		self.unfinished = ""
		if self.folder is not None:
			if self.record is not None and not self.StillThere(): # one that outlived its kill holds its files
				self.unfinished, _ = Mended(self.folder, self.record) # first: the ring buffer's header says the sample rate
			text += self.RemoveRing()
			text += "; " + self.unfinished if self.unfinished else ""
		if self.record is not None:
			self.record.update(stopped=time.time(), end=text, files={os.path.relpath(p, self.folder): n for p, n in
				sorted(Wavs(self.folder).items())})
			self.Write()
		return text

	def RemoveRing(self, tries=20, pause_s=0.1):
		"""ring.wav and ring.ini removed from the audio folder, once RECORDER has closed: the channels' files hold all
		of it. A reader (campy-live-view) may have one open for a moment, so each is tried again for up to 2 s. The
		text to add to what is said: "" when there were none."""
		gone, kept = [], []
		for name in (RING_WAV, RING_INI):
			path = os.path.join(self.folder, name)
			if not os.path.exists(path):
				continue
			why = None
			for k in range(tries):
				try:
					os.remove(path)
					why = None
					break
				except FileNotFoundError:
					why = None
					break
				except OSError as e:
					why = e.strerror or str(e)
					time.sleep(pause_s)
			(kept.append("{} ({})".format(name, why)) if why else gone.append(name))
		if self.record is not None and (gone or kept):
			self.record["ring_removed"], self.record["ring_kept"] = gone, kept
		if kept:
			return "; its ring buffer's {} not removed".format(", ".join(kept))
		return "; its ring buffer's {} removed".format(" and ".join(gone)) if gone else ""

	def Running(self):
		return self.proc is not None and self.proc.poll() is None

	def ExitCode(self):
		"""RECORDER's exit code once it has ended by itself; None while it runs, or when it isn't started."""
		return None if self.proc is None else self.proc.poll()

	def Written(self):
		"""
		How far RECORDER has written, to tell whether it still writes:
		("ring", bytes) with avisoft.ring, its ring buffer's write pointer
		(RingWritten: it moved every 33 ms on a Dell Pro Tower Plus); else, or
		while ring.wav has no pointer, ("wav", bytes) of its channels' .wav
		files (Wavs: the sizes Start waits on to grow). None when there is no
		such file: before RECORDER has made one, or when the folder can't be
		read (its disk or share dropped out).
		"""
		if self.folder is None:
			return None
		if self.section.get("ring"):
			written = RingWritten(os.path.join(self.folder, RING_WAV))
			if written is not None:
				return "ring", written
		files = Wavs(self.folder)
		return ("wav", sum(files.values())) if files else None

	def Write(self, tries=20, pause_s=0.1):
		"""avisoft.json written whole: a temporary file renamed over it. A reader (campy-live-view reads it every second)
		may have it open for a moment, and Windows refuses to replace a file another program has open, so the rename is
		tried again for up to 2 s. One that still fails, or a full disk, is said, never raised: before, it left
		campy-session's loop or its end, or a start with RECORDER recording and nothing to close it."""
		if self.folder is None:
			return
		path = os.path.join(self.folder, RECORD)
		try:
			with open(path + ".tmp", "w") as f:
				strictjson.dump(self.record, f, indent=1)
			for k in range(tries):
				try:
					os.replace(path + ".tmp", path)
					return
				except PermissionError:
					if k == tries - 1:
						raise
					time.sleep(pause_s)
		except OSError as e:
			self.say("RECORDER USGH: campy couldn't write {} ({}), and goes on without it.".format(path, e.strerror or e))


def Recorded(folder):
	"""<recording>/audio/avisoft.json, or None."""
	try:
		with open(os.path.join(folder, FOLDER, RECORD)) as f:
			return json.load(f)
	except (OSError, ValueError):
		return None
