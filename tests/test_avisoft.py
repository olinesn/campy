"""
Avisoft RECORDER USGH around a recording (campy/avisoft.py, the avisoft: section), with a stand-in RECORDER
(tests/fake_recorder/rec_usgh.py): started into <recording>/audio before the cameras, the cameras waiting for its .wav
file to grow, closed after them; what happens when it doesn't start, shows a dialog, dies or won't close; and
campy-session post's audio step (campy/post.py), which puts every frame on the audio's clock with campy-syncmatch.
"""

import csv, datetime, errno, json, os, re, signal, stat, statistics, subprocess, sys, threading, time, types, wave

import numpy as np
import psutil

import pytest

from campy import avisoft, devices, post, session, spikeglx, syncmatch
from test_session import BOX_TASK, emu_session, start, the_folder, write_config, home # noqa: F401 (home: a fixture)
from test_syncmatch import SYNC, wav_with_sync
from campy import panel, recorderkeep
from test_session import wait_for

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE = os.path.join(REPO, "tests", "fake_recorder", "rec_usgh.py")
WINDOWS = sys.platform == "win32"
POSIX = pytest.mark.skipif(WINDOWS, reason="the stand-in RECORDER runs as a program of its own on Linux and macOS")


def popen_fake(args, **kwargs):
	# The stand-in, given RECORDER's arguments; in a process group of its own on Windows, so Ctrl-Break reaches it alone
	if WINDOWS:
		kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
	return subprocess.Popen([sys.executable, FAKE] + list(args[1:]), **kwargs)


def close_fake(proc):
	# As WM_CLOSE to RECORDER's window: the stand-in finishes its file and exits
	proc.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGTERM)
	return True


# A configuration as RECORDER USGH 4.4.2 saves one: its ring buffer off (flags=2), Windows' line endings
INI = "[Configuration]\r\ntypech0=11\r\n[Ring]\r\nflags=2\r\nbuffersize=1048576\r\n[Trigger]\r\nflags=1\r\n"


def recorder(tmp_path, name="lab416.ini", dialogs=None, **given):
	ini = tmp_path / name
	ini.write_bytes(INI.encode())
	section = session.Section("avisoft", dict({"config": str(ini), "exe": FAKE, "start_timeout_s": 10}, **given),
		avisoft.KEYS)
	return avisoft.Avisoft(section, say=lambda text: None, popen=popen_fake, dialogs=dialogs or (lambda pid, hidden=False: []),
		close=close_fake, running=lambda exe: False, config_folder=str(tmp_path / "configurations"))


def frames_in(path):
	with wave.open(str(path)) as w:
		return w.getnframes()


# ------------------------------------------------------------------ RECORDER itself

def test_recorder_records_into_the_recordings_audio_folder_and_is_closed(tmp_path):
	a = recorder(tmp_path)
	rec = tmp_path / "2026-12-10_14-37-34"
	said = a.Start(str(rec))
	audio = rec / "audio"
	assert said.startswith("recording into {} (campylab416.ini)".format(audio)) and a.Running()
	# Its configuration copied into RECORDER's folder (so /CFG= finds it) and beside the audio; what ran, written down
	assert (tmp_path / "configurations" / "campylab416.ini").exists() and (audio / "campylab416.ini").exists()
	record = json.loads((audio / "avisoft.json").read_text())
	assert record["args"] == ["/CFG=campylab416.ini", "/DIR={}".format(audio), "/AUT"]
	assert record["started"] and record["stopped"] is None and record["sync_channel"] == 1
	time.sleep(0.5)
	said = a.Stop()
	assert said.startswith("closed ") and not a.Running()
	record = json.loads((audio / "avisoft.json").read_text())
	assert record["stopped"] >= record["started"] and list(record["files"]) == [os.path.join("ch1", "campylab416_00001.wav")]
	if not WINDOWS: # Ctrl-Break may end it before it finishes the header there
		assert frames_in(audio / "ch1" / "campylab416_00001.wav") >= 2500 * 5 # at least the 0.5 s, plus its start
	assert a.Stop() == "not running"


def test_recorder_that_writes_nothing_is_closed_and_the_reason_said(tmp_path):
	a = recorder(tmp_path, name="silent.ini", start_timeout_s=1.5)
	with pytest.raises(avisoft.AvisoftError, match=r"wrote no growing \.wav file .* within 1\.5 s .*UltraSoundGate plugged in"):
		a.Start(str(tmp_path / "rec"))
	assert a.proc is None # closed, not left holding the UltraSoundGate
	assert "it wrote no audio" in json.loads((tmp_path / "rec" / "audio" / "avisoft.json").read_text())["end"]


def test_recorder_that_closes_at_once_says_its_exit_code(tmp_path):
	# Seen soon, not at once: the fake RECORDER is a Python process, looked at every 0.25 s, and on a busy Windows
	# runner it took over half a second to start and end ("closed 1 s after it started", 14 December 2026)
	with pytest.raises(avisoft.AvisoftError, match=r"closed [0-2] s after it started \(exit code 3\), writing no audio"):
		recorder(tmp_path, name="quits.ini").Start(str(tmp_path / "rec"))


def test_recorder_showing_a_dialog_is_closed_and_the_dialog_read_out(tmp_path):
	a = recorder(tmp_path, dialogs=lambda pid, hidden=False: ["Avisoft-RECORDER USGH No UltraSoundGate device found!"])
	with pytest.raises(avisoft.AvisoftError, match=r"showed a dialog instead of recording: .*No UltraSoundGate device"):
		a.Start(str(tmp_path / "rec"))
	assert a.proc is None


# RECORDER's "USB Interface Error", as a dialog Windows keeps hidden: what avisoft.Dialogs(pid, hidden=True) gives
HIDDEN_ERROR = "Avisoft-RECORDER USGH USB Interface Error (hidden)"


def test_recorder_closing_at_its_start_names_the_dialog_it_kept_hidden(tmp_path):
	# On a Dell Pro Tower Plus (18 December 2026, RECORDER USGH 4.4.2.36), RECORDER's "USB Interface Error" dialog was
	# there 1.5 s into a start but hidden (IsWindowVisible false), and RECORDER crashed (0xc0000005) at most about
	# 1.5 s later. campy read only the dialogs on screen: it said that RECORDER had closed, and no dialog. Here the stand-in
	# keeps its dialog hidden and closes once campy has read it
	rec = tmp_path / "rec"

	def dialogs(pid, hidden=False):
		if not hidden:
			return [] # none on screen
		(rec / "audio" / "crash").write_text("")
		return [HIDDEN_ERROR]
	a = recorder(tmp_path, name="silentcrashes.ini", dialogs=dialogs, start_timeout_s=5)
	with pytest.raises(avisoft.AvisoftError) as e:
		a.Start(str(rec))
	assert re.fullmatch(r"RECORDER USGH closed [0-5] s after it started \(exit code 4\), writing no audio; it had shown a "
		r"dialog: Avisoft-RECORDER USGH USB Interface Error \(hidden\)\.", str(e.value)), str(e.value)
	assert json.loads((rec / "audio" / "avisoft.json").read_text())["end"] == ("closed by itself before it recorded (exit "
		"code 4); it had shown a dialog: {}".format(HIDDEN_ERROR))


def test_recorder_writing_nothing_at_its_start_names_the_dialog_it_kept_hidden(tmp_path):
	# The other start that failed that evening: RECORDER began monitoring, wrote nothing, and didn't close when asked,
	# none on screen. That fits a dialog kept hidden, not proven; one is named now
	a = recorder(tmp_path, name="silent.ini", dialogs=lambda pid, hidden=False: [HIDDEN_ERROR] if hidden else [],
		start_timeout_s=1.5)
	with pytest.raises(avisoft.AvisoftError, match=r"wrote no growing \.wav file .* within 1\.5 s \(avisoft\.start_timeout_s\); "
		r"it had shown a dialog: Avisoft-RECORDER USGH USB Interface Error \(hidden\)\. Is the UltraSoundGate plugged in"):
		a.Start(str(tmp_path / "rec"))
	assert a.proc is None


def test_a_dialog_recorder_keeps_hidden_doesnt_end_a_start_that_records(tmp_path):
	# Only a dialog on screen ends RECORDER's start: whether a RECORDER that records ever keeps one hidden isn't known
	# (in 7 good starts that evening, none at 0.5 and 1.5 s), and a start refused for one would leave every recording
	# without audio
	a = recorder(tmp_path, dialogs=lambda pid, hidden=False: [HIDDEN_ERROR] if hidden else [])
	said = a.Start(str(tmp_path / "rec"))
	assert said.startswith("recording into ") and a.Running()
	assert a.Stop().startswith("closed ")


# A program with a dialog Windows keeps hidden, titled and worded as RECORDER's "USB Interface Error", that answers no
# message: it runs no message loop, so a program that sent its windows one (SendMessage, WM_GETTEXT) would wait for
# ever, as on a hung RECORDER. Given a number, it makes that many hidden top-level windows instead, none a dialog: a
# busy desktop's other programs' windows, which a listing goes through too
NO_ANSWER = r"""
import ctypes, os, sys, time
from ctypes import wintypes
user32, kernel32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.GetModuleHandleW.restype, kernel32.GetModuleHandleW.argtypes = wintypes.HMODULE, [wintypes.LPCWSTR]
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
	ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
here = kernel32.GetModuleHandleW(None)
POPUP, CAPTION, CHILD, VISIBLE = 0x80000000, 0x00C00000, 0x40000000, 0x10000000


def window(cls, text, style, parent=None):
	return user32.CreateWindowExW(0, cls, text, style, 0, 0, 300, 120, parent, None, here, None)


others = int(sys.argv[1])
if others:
	print("others", sum(1 for _ in range(others) if window("Static", "other", POPUP)), os.getpid(), flush=True)
else:
	# The dialog class by its name, or by its atom (MAKEINTATOM(32770))
	dialog = window("#32770", "Avisoft-RECORDER USGH", POPUP | CAPTION) or window(ctypes.cast(32770,
		wintypes.LPCWSTR), "Avisoft-RECORDER USGH", POPUP | CAPTION)
	text = dialog and window("Static", "USB Interface Error", CHILD | VISIBLE, dialog)
	print("dialog" if text else "failed {}".format(ctypes.get_last_error()), os.getpid(), flush=True)
time.sleep(300)
"""


def top_level_windows():
	ctypes, wintypes, user32, proc = avisoft._User32()
	n = []
	user32.EnumWindows(proc(lambda h, _: n.append(h) or True), 0)
	return len(n)


@pytest.mark.skipif(not WINDOWS, reason="reads real windows: Windows only")
def test_recorders_hidden_dialog_is_read_from_a_program_that_answers_no_message(record_property):
	# Windows' own listing: the dialog read, hidden, with its text; nothing waits on its program; and what one listing
	# takes, said at the end of the run (conftest's "measured"), so CI's log keeps it: campy-session reads RECORDER's
	# dialogs at every look, 0.1-0.2 s apart
	started = []

	def start(n):
		p = subprocess.Popen([sys.executable, "-c", NO_ANSWER, str(n)], stdout=subprocess.PIPE, text=True)
		started.append(p)
		said = p.stdout.readline().split()
		if said[-1:] and said[-1].isdigit():
			started.append(int(said[-1])) # the program itself: from a venv, python.exe starts another
		return said

	def listed(times):
		got, took = [], []

		def read():
			for _ in range(times):
				t0 = time.perf_counter()
				got.append(avisoft.Dialogs(pid, hidden=True))
				took.append(time.perf_counter() - t0)
		reader = threading.Thread(target=read, daemon=True)
		reader.start()
		reader.join(60)
		assert not reader.is_alive(), "the listing waits on a program that answers no message"
		return got, took
	try:
		said = start(0)
		assert said[:1] == ["dialog"], said
		pid = int(said[1])
		assert avisoft.Dialogs(pid) == [] and avisoft.Windows(pid) == [] # not on screen
		got, took = listed(50)
		assert got == [[HIDDEN_ERROR]] * 50
		alone = top_level_windows()
		said = start(500)
		assert said[:1] == ["others"], said
		busy, took_busy = top_level_windows(), listed(50)[1]
		line = ("RECORDER's dialogs read (avisoft.Dialogs, hidden ones too) from a program that answers no message: "
			"{} top-level windows, {:.2f} ms a listing (median of 50; most {:.2f}); {} of them, {:.2f} ms (most {:.2f})"
			.format(alone, 1000 * statistics.median(took), 1000 * max(took), busy, 1000 * statistics.median(took_busy),
			1000 * max(took_busy)))
		record_property("measured", line)
	finally:
		for p in started:
			try:
				if isinstance(p, int):
					os.kill(p, signal.SIGTERM) # TerminateProcess on Windows
				else:
					p.kill()
					p.wait(10)
			except (OSError, subprocess.TimeoutExpired):
				pass


@pytest.mark.parametrize("how", ["writes nothing", "shows a dialog", "has no window"])
def test_a_recorder_that_wont_close_after_a_failed_start_is_killed_soon_not_after_stop_timeout_s(tmp_path, how):
	# On a Dell Pro Tower Plus (18 December 2026, RECORDER USGH 4.4.2.36), a start wrote no audio, and RECORDER didn't
	# close when asked: campy waited avisoft.stop_timeout_s (30 s) before it killed RECORDER, then said only that it had
	# written no audio. That wait is for RECORDER to finish its files; a start that recorded nothing has none to finish.
	# Here the stand-in writes nothing and ignores the request to close, with stop_timeout_s at its default. "has no
	# window": none on screen to ask (avisoft.AskToClose), as with one Windows keeps hidden
	a = recorder(tmp_path, name="silentstubborn.ini", start_timeout_s=1.5,
		dialogs=(lambda pid, hidden=False: ["Avisoft-RECORDER USGH No UltraSoundGate device found!"]) if how ==
		"shows a dialog" else None)
	if how == "has no window":
		a.close = lambda proc: False
	assert a.section["stop_timeout_s"] == 30
	waits = []
	popen = a.popen

	def spied(args, **kwargs):
		proc = popen(args, **kwargs)
		wait = proc.wait

		def waited(timeout=None):
			waits.append(timeout) # how long campy gave RECORDER, not how long it took: no clock in the test
			return wait(timeout)
		proc.wait = waited
		return proc
	a.popen = spied
	with pytest.raises(avisoft.AvisoftError) as e:
		a.Start(str(tmp_path / "rec"))
	# avisoft.FAILED_START_CLOSE_S; with no window to ask, 2 s as before
	assert waits[0] == (2 if how == "has no window" else 5) and a.proc is None, waits
	end = json.loads((tmp_path / "rec" / "audio" / "avisoft.json").read_text())["end"]
	why = "it showed a dialog" if how == "shows a dialog" else "it wrote no audio"
	didnt = "had no window to close" if how == "has no window" else "didn't close within 5 s of being asked"
	assert end == "killed ({}): it {}, and had recorded nothing to finish".format(why, didnt), end
	# Said with the start's failure, so a RECORDER that hangs isn't taken for one that closed
	assert "; it {}, so campy killed it".format(didnt) in str(e.value), str(e.value)


def test_recorder_that_died_during_the_recording_is_said(tmp_path):
	# It closes when the test says, once campy has seen its audio. Before, it closed 1 s after it started: a campy (or a
	# stand-in) held up for that second saw no .wav file grow before then, so the start failed (CI's Windows Python 3.12,
	# 29 December 2026)
	a = recorder(tmp_path, name="crashes.ini")
	a.Start(str(tmp_path / "rec"))
	assert a.Running()
	(tmp_path / "rec" / "audio" / "crash").write_text("")
	assert a.proc.wait(10) == 4
	assert not a.Running()
	assert a.Stop() == "it had closed by itself during the recording (exit code 4)"


# ------------------------------------------------------------------ the .wav files RECORDER didn't finish

# The configuration with its channels and their rate, as RECORDER USGH 4.4.2.36 saves them (two microphones on a 416H,
# 26 December 2026; an UltraSoundGate that isn't there keeps its own rate)
RATED = INI.replace("typech0=11\r\n", "active0=1\r\nname0=ch1\r\ndeviceid0=0\r\nchannel0=0\r\nactive1=1\r\nname1=ch2\r\n"
	"deviceid1=0\r\nchannel1=1\r\nactive2=0\r\nfAbtast0=25000\r\nformat0=1\r\noutfAbtast0=-22050\r\nfAbtast1=250000\r\n"
	"format1=1\r\n") + "[enabledecimation]\r\nchannels=0\r\n"


def killed(tmp_path, name, config=INI, **given):
	# A recording whose RECORDER ignores the request to close, so campy kills it: (its audio folder, what Stop said)
	a = recorder(tmp_path, name=name, stop_timeout_s=0.5, **given)
	(tmp_path / name).write_bytes(config.encode())
	a.Start(str(tmp_path / "rec"))
	audio = tmp_path / "rec" / "audio"
	deadline = time.monotonic() + 10
	while "splits" in name and not any(p.stat().st_size > 44 for p in audio.glob("ch1/*_00002.wav")) and \
			time.monotonic() < deadline:
		time.sleep(0.05)
	closed = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in audio.glob("ch*/*.wav") if p.read_bytes()[:4] == b"RIFF"}
	said = a.Stop()
	assert said.startswith("killed: ") and not a.Running()
	assert {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in closed} == closed # a file RECORDER closed isn't touched
	return audio, said


def opens(path, rate=25000):
	# The file opens at its rate, and holds every sample RECORDER wrote (the stand-in's are all 1)
	with wave.open(str(path)) as w:
		assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (rate, 1, 2)
		assert w.readframes(w.getnframes()) == b"\x01\x00" * ((os.path.getsize(path) - 44) // 2) != b""


@pytest.mark.parametrize("ring, config, source", [(True, INI, "ring.wav"), (False, RATED, "campytwomicsstubborn.ini")],
	ids=["the ring buffer", "the configuration"])
def test_a_killed_recorders_wav_files_get_the_header_they_lack(tmp_path, ring, config, source):
	# RECORDER writes a file's header only as it closes it. On a Dell Pro Tower Plus (26 December 2026, RECORDER USGH
	# 4.4.2.36), each RECORDER that campy or Task Manager killed left 44 zeros there, in both channels' files, 3 of 3
	# recordings: no program opened them, and campy said only that the last file may lack its end
	audio, said = killed(tmp_path, "twomicsstubborn.ini", config, ring=ring)
	names = [os.path.join(ch, "campytwomicsstubborn_00001.wav") for ch in ("ch1", "ch2")]
	for name in names:
		opens(audio / name)
	assert said.endswith("; RECORDER hadn't finished {0} (25 kHz, as {2} says) and {1} (25 kHz, as {2} says): no program could "
		"open them, so campy put back the header each lacked. The last moments of the sound may be missing".format(*names,
		source)), said
	record = avisoft.Recorded(str(tmp_path / "rec"))
	assert record["end"] == said and "not_mended" not in record and list(record["files"]) == names
	assert record["mended"] == [{"file": name, "rate": 25000, "channels": 1, "bits": 16, "from": source} for name in names]
	assert not (audio / "ring.wav").exists() # removed only once its header had been read


@pytest.mark.parametrize("crashed", [False, True], ids=["killed by campy", "crashed"])
def test_a_recorder_that_has_ended_but_is_still_listed_gets_its_header(tmp_path, monkeypatch, crashed):
	# Windows can list a program as running for some ms after it has ended (below). campy took it for one that outlived its
	# kill: its file kept no header, and nothing was said of it (seen once, in CI on Windows, on 27 December 2026)
	class Listed:
		def __init__(self, pid):
			self.pid = pid

		def status(self):
			return psutil.STATUS_RUNNING
	monkeypatch.setattr(psutil, "Process", Listed)
	a = recorder(tmp_path, name="stubborn.ini", stop_timeout_s=0.5)
	(tmp_path / "stubborn.ini").write_bytes(RATED.encode())
	a.Start(str(tmp_path / "rec"))
	if crashed:
		a.proc.kill()
		a.proc.wait(10)
	said = a.Stop()
	name = os.path.join("ch1", "campystubborn_00001.wav")
	assert "RECORDER hadn't finished {} (25 kHz, as campystubborn.ini says)".format(name) in said, said
	opens(tmp_path / "rec" / "audio" / name)
	assert [m["file"] for m in avisoft.Recorded(str(tmp_path / "rec"))["mended"]] == [name]


@pytest.mark.skipif(not WINDOWS, reason="only Windows lists a program that has ended")
def test_a_recorder_that_has_just_ended_gets_its_header_on_windows(tmp_path):
	# As it happens, with nothing made up. campy and RECORDER share one processor, and campy comes first on it, so it goes
	# on the moment Windows says RECORDER has ended: Windows still listed the ended program 614 times of 614, for 5 ms
	a, me = recorder(tmp_path), psutil.Process()
	(tmp_path / "lab416.ini").write_bytes(RATED.encode())
	a.Start(str(tmp_path / "rec"))
	processors, priority = me.cpu_affinity(), me.nice()
	try:
		psutil.Process(a.proc.pid).cpu_affinity(processors[:1])
		me.cpu_affinity(processors[:1])
		me.nice(psutil.HIGH_PRIORITY_CLASS)
		a.proc.kill()
		a.proc.wait(10)
		said = a.Stop()
	finally:
		me.nice(priority)
		me.cpu_affinity(processors)
	name = os.path.join("ch1", "campylab416_00001.wav")
	assert "RECORDER hadn't finished {} (25 kHz, as campylab416.ini says)".format(name) in said, said
	opens(tmp_path / "rec" / "audio" / name)


def test_a_killed_recorders_last_file_gets_the_header_of_the_one_before_it(tmp_path):
	# RECORDER splits a long recording: the files before the last are closed, and say the format when nothing else does
	audio, said = killed(tmp_path, "splitsstubborn.ini")
	first, last = (os.path.join("ch1", "campysplitsstubborn_0000{}.wav".format(n)) for n in (1, 2))
	opens(audio / last)
	assert "RECORDER hadn't finished {} (25 kHz, as {} says): no program could open it".format(last, first) in said, said
	assert [m["file"] for m in avisoft.Recorded(str(tmp_path / "rec"))["mended"]] == [last]


def test_a_killed_recorders_file_with_nothing_to_say_its_rate_is_left_and_said(tmp_path):
	# Never a guess: at a wrong rate the file would open, with every time and pitch in it wrong
	audio, said = killed(tmp_path, "stubborn.ini")
	name = os.path.join("ch1", "campystubborn_00001.wav")
	raw = (audio / name).read_bytes()
	assert raw[:44] == bytes(44) and raw[44:] == b"\x01\x00" * (len(raw) // 2 - 22)
	assert ("; {} can't be opened as it is: RECORDER hadn't finished it, so it has no header, and nothing beside it says its "
		"sample rate. Its sound is in it: import it as raw data".format(name)) in said, said
	record = avisoft.Recorded(str(tmp_path / "rec"))
	assert "mended" not in record and [m["file"] for m in record["not_mended"]] == [name] and record["end"] == said


def test_a_recorder_still_there_is_never_touched(tmp_path):
	# It may outlive its kill (stuck in its USB driver), and then its end is written while it runs. Its files are its own
	# as long as it does, whatever asks: nothing waited for, nothing said, and nothing written over what it writes
	a = recorder(tmp_path, name="stubborn.ini", stop_timeout_s=0.5)
	(tmp_path / "stubborn.ini").write_bytes(RATED.encode())
	a.Start(str(tmp_path / "rec"))
	audio = tmp_path / "rec" / "audio"
	wav = audio / "ch1" / "campystubborn_00001.wav"
	try:
		assert a.Ended("it still hasn't ended") == "it still hasn't ended" and a.unfinished == ""
		# Asked for all the same, as campy-session post does, which has no RECORDER to ask after: the file is held
		mended, left = avisoft.MendWavs(str(audio), {"config": "campystubborn.ini"}, tries=2, pause_s=0)
		assert mended == [] and [m["file"] for m in left] == [os.path.join("ch1", wav.name)]
		assert left[0]["why"].startswith("may not open as it is: campy couldn't open it (") and a.Running()
		assert wav.read_bytes()[:44] == bytes(44)
	finally:
		a.Stop()
	opens(wav) # once it has gone


def unfinished(path, samples=b"\x02\x00" * 5000, after=b""):
	# A .wav file as a killed RECORDER leaves it, from this morning
	path.parent.mkdir(parents=True, exist_ok=True)
	path.write_bytes(bytes(44) + samples + after)
	os.utime(path, (1.7e9, 1.7e9))
	return path


def hold(path):
	# The file open in another program: on Windows any program that reads it; elsewhere one that locks it (avisoft.OpenAlone)
	f = open(path, "rb")
	if not WINDOWS:
		import fcntl
		fcntl.flock(f, fcntl.LOCK_SH)
	return f


def test_a_file_another_program_holds_is_left_until_it_is_let_go(tmp_path, monkeypatch):
	wav = unfinished(tmp_path / "ch1" / "a.wav")
	(tmp_path / "lab.ini").write_bytes(RATED.encode())
	was, name = wav.read_bytes(), os.path.join("ch1", "a.wav")
	with hold(wav):
		slept = []
		monkeypatch.setattr(avisoft.time, "sleep", slept.append)
		mended, left = avisoft.MendWavs(str(tmp_path), {"config": "lab.ini"})
		assert mended == [] and [m["file"] for m in left] == [name] and wav.read_bytes() == was
		assert re.fullmatch(r"may not open as it is: campy couldn't open it \(.+\) to put back the header it may lack\. Another "
			r"program may have it open: once none has, campy-session post <the recording's folder> puts it back", left[0]["why"])
		assert sum(slept) == pytest.approx(1.9) # tried again for as long as the ring buffer's files are
	# One held for a moment (Windows' indexer, a virus scanner) is tried again
	held = [hold(wav)]
	monkeypatch.setattr(avisoft.time, "sleep", lambda s: held.pop().close())
	mended, left = avisoft.MendWavs(str(tmp_path), {"config": "lab.ini"})
	assert [m["file"] for m in mended] == [name] and left == [] and held == []
	opened = wav.read_bytes()
	assert opened[:4] == b"RIFF" and opened[44:] == was[44:] and wav.stat().st_mtime == 1.7e9 # when it was recorded


def test_a_file_recorder_lets_nobody_read_is_left(tmp_path, monkeypatch):
	# RECORDER refuses its open file to every program, readers too (a sharing violation, on Windows)
	wav = unfinished(tmp_path / "ch1" / "a.wav")
	(tmp_path / "lab.ini").write_bytes(RATED.encode())

	def refused(path, *args, **kwargs):
		if str(path).endswith(".wav"):
			raise PermissionError(13, "The process cannot access the file")
		return open(path, *args, **kwargs)
	with monkeypatch.context() as m:
		m.setattr(avisoft, "open", refused, raising=False)
		m.setattr(avisoft, "OpenAlone", None) # never asked for
		mended, left = avisoft.MendWavs(str(tmp_path), {"config": "lab.ini"}, tries=2, pause_s=0)
	assert mended == [] and len(left) == 1 and "(The process cannot access the file)" in left[0]["why"]
	assert wav.read_bytes()[:44] == bytes(44)


def test_a_file_that_gets_its_header_meanwhile_keeps_it(tmp_path, monkeypatch):
	# Between campy's look at a file and its opening of it, another campy (campy-session post by hand, say) mends it: the
	# header that is there by then isn't written over, nor said as this one's doing
	wav, formats = unfinished(tmp_path / "ch1" / "a.wav"), avisoft.Formats
	(tmp_path / "lab.ini").write_bytes(RATED.encode())
	theirs = []

	def meanwhile(*args):
		assert avisoft.PutHeader(str(wav), (50000, 1, 16)) is True # another rate, to tell whose it is
		theirs.append(wav.read_bytes())
		return formats(*args)
	monkeypatch.setattr(avisoft, "Formats", meanwhile)
	assert avisoft.MendWavs(str(tmp_path), {"config": "lab.ini"}) == ([], [])
	assert [wav.read_bytes()] == theirs


def test_a_mended_file_is_the_one_recorder_would_have_closed(tmp_path):
	# The stand-in's own file, whole: untouched; its header taken out, as if RECORDER had been killed between its closing
	# chunks (TIME, bext: not sound) and the header: put back, byte for byte
	a = recorder(tmp_path)
	(tmp_path / "lab416.ini").write_bytes(RATED.encode())
	a.Start(str(tmp_path / "rec"))
	said = a.Stop()
	wav = tmp_path / "rec" / "audio" / "ch1" / "campylab416_00001.wav"
	whole, record = wav.read_bytes(), avisoft.Recorded(str(tmp_path / "rec"))
	assert "header" not in said and a.unfinished == "" and "mended" not in record and whole[-866:-862] == b"bext"
	os.utime(wav, (1.7e9, 1.7e9))
	assert avisoft.MendWavs(str(wav.parent.parent), record) == ([], [])
	assert wav.read_bytes() == whole and wav.stat().st_mtime == 1.7e9
	unfinished(wav, whole[44:])
	assert [m["from"] for m in avisoft.MendWavs(str(wav.parent.parent), record)[0]] == ["campylab416.ini"]
	assert wav.read_bytes() == whole and wav.stat().st_mtime == 1.7e9


@pytest.mark.parametrize("content, why", [
	(bytes(44) + b"\x02\x00" * 50 + b"\x02", "its 145 bytes aren't a whole number of samples"),
	(bytes(44 + 32768), "its first samples are zeros too, so it may not be a recording"),
	(bytes(44), "RECORDER hadn't finished it, and it holds no sound"),
	(b"", "RECORDER hadn't finished it, and it holds no sound"),
	(bytes(20) + b"\x02\x00" * 5000, "it begins with neither a .wav file's header nor the zeros RECORDER leaves there"),
], ids=["half a sample", "all zeros", "no samples", "empty", "something else"])
def test_an_unusual_file_is_left_as_it_is_and_said(tmp_path, content, why):
	wav = tmp_path / "ch1" / "a.wav"
	wav.parent.mkdir()
	wav.write_bytes(content)
	(tmp_path / "lab.ini").write_bytes(RATED.encode())
	mended, left = avisoft.MendWavs(str(tmp_path), {"config": "lab.ini"})
	assert mended == [] and len(left) == 1 and why in left[0]["why"], left
	assert wav.read_bytes() == content


def test_the_rate_is_never_guessed(tmp_path):
	def said(config, channel="ch1"):
		(tmp_path / "lab.ini").write_bytes(config.encode())
		return avisoft.ConfigFormat(str(tmp_path / "lab.ini"), channel)
	assert said(RATED) == said(RATED, "ch2") == (25000, 1, 16)
	assert said(INI) is None and said(RATED, "ch3") is None # no rate, no such channel (ch3 isn't active)
	assert said(RATED.replace("format0=1", "format0=0")) is None # a format not seen in a file of RECORDER's
	assert said(RATED.replace("fAbtast0=25000", "fAbtast0=-25000")) is None
	assert said(RATED.replace("deviceid1=0", "deviceid1=1")) is None # two UltraSoundGates, two rates
	assert said(RATED.replace("[enabledecimation]\r\nchannels=0", "[enabledecimation]\r\nchannels=1")) is None
	assert avisoft.ConfigFormat(str(tmp_path / "none.ini"), "ch1") is None
	# What stands beside the file disagrees (an earlier run's file at another rate, say): neither is taken
	wav = unfinished(tmp_path / "ch1" / "b.wav")
	was = wav.read_bytes()
	with wave.open(str(tmp_path / "ch1" / "a.wav"), "wb") as w:
		w.setnchannels(1)
		w.setsampwidth(2)
		w.setframerate(250000)
		w.writeframes(b"\x02\x00" * 100)
	(tmp_path / "lab.ini").write_bytes(RATED.encode())
	mended, left = avisoft.MendWavs(str(tmp_path), {"config": "lab.ini"})
	assert mended == [] and wav.read_bytes() == was
	assert "doesn't agree on its format ({}: 250 kHz, 1 channel, 16-bit; lab.ini: 25 kHz, 1 channel, 16-bit)".format(
		os.path.join("ch1", "a.wav")) in left[0]["why"]
	# A file in no channel's folder, beside a ring buffer of two channels: it may hold one of them or both
	from fake_recorder.ringwav import RingWriter
	wav = unfinished(tmp_path / "other" / "a.wav")
	RingWriter(str(tmp_path / "other" / "ring.wav"), 25000, 2, 100)
	assert avisoft.MendWavs(str(tmp_path / "other"))[0] == [] and wav.read_bytes()[:44] == bytes(44)


def test_recorder_that_wont_close_is_killed_and_said(tmp_path):
	a = recorder(tmp_path, name="stubborn.ini", stop_timeout_s=1)
	a.Start(str(tmp_path / "rec"))
	assert a.Stop().startswith("killed: it didn't close within 1 s (avisoft.stop_timeout_s)")
	assert not a.Running()


@pytest.fixture
def lingering():
	"""
	popen for a RECORDER that outlives its kill, as one stuck in a call into its USB driver would: the stand-in, whose
	kill() leaves it running (with popen.refused, raises as Popen's does on Windows when access is denied and RECORDER is
	still there), and whose wait() gives up at once, the time it was given kept in popen.waits: no clock in the test.
	"""
	started = []

	def popen(args, **kwargs):
		proc = popen_fake(args, **kwargs)
		started.append((proc, proc.kill, proc.wait))

		def kill():
			if popen.refused:
				raise PermissionError(13, "Access is denied")

		def wait(timeout=None):
			popen.waits.append(timeout)
			raise subprocess.TimeoutExpired("rec_usgh.exe", timeout)
		proc.kill, proc.wait = kill, wait
		return proc
	popen.waits, popen.refused = [], False
	yield popen
	for _, kill, wait in started:
		kill()
		wait(10)


STILL_THERE = ("; it still hadn't ended 10 s later, when campy went on, and may hold the UltraSoundGate and its files: until "
	"it has gone, the next start can be refused (RECORDER USGH is open already)")


@pytest.mark.parametrize("refused", [False, True], ids=["outlives its kill", "can't be killed"])
def test_a_recorder_still_there_after_its_kill_is_said_and_the_recordings_end_goes_on(tmp_path, home, monkeypatch,
		lingering, refused):
	# Before, subprocess.TimeoutExpired (or the kill's PermissionError) came out of Avisoft.Stop and Devices.After, so
	# campy-session ended there: no End step, no end in avisoft.json, no alert of the end, no steps after the recording
	d, s, problems = the_devices(tmp_path, name="stubborn.ini", start_timeout_s=10, ring=True)
	d.avisoft.popen, lingering.refused = lingering, refused
	d.Before(s)
	assert d.audio == "recording" and d.avisoft.section["stop_timeout_s"] == 30
	remove, slept = os.remove, []

	def held(path):
		# RECORDER still has its ring buffer open: Windows refuses to remove it
		if os.path.basename(path) == "ring.wav":
			raise PermissionError(13, "The process cannot access the file")
		remove(path)
	with monkeypatch.context() as m:
		m.setattr(avisoft.os, "remove", held)
		m.setattr(time, "sleep", slept.append)
		d.After(s, 0)
	steps = {step["name"]: step for step in d.steps}
	said = ("{}: it didn't close within 30 s (avisoft.stop_timeout_s), so its last .wav file may lack its end{}; its ring "
		"buffer's ring.wav (The process cannot access the file) not removed".format("couldn't be killed (Access is denied)"
		if refused else "killed", STILL_THERE))
	# A red step and a problem: RECORDER may hold the UltraSoundGate, and the next start be refused
	assert (steps["Audio"]["state"], steps["Audio"]["text"]) == ("failed", "RECORDER USGH " + said)
	assert problems == ["RECORDER USGH " + said + "."]
	assert (steps["End"]["state"], steps["End"]["text"]) == ("done", "everything stopped")
	record = avisoft.Recorded(s.folder) # as campy wrote it
	assert record["end"] == said and record["stopped"] >= record["started"] and record["ring_kept"]
	assert record["files"][os.path.join("ch1", "campystubborn_00001.wav")] > 0
	# campy waits no longer than this: for RECORDER to close, for its kill, then 2 s for its ring buffer's file (and 1 s
	# before it all, for the trigger's last pulse)
	assert lingering.waits == [30, avisoft.KILLED_WAIT_S] and sum(slept) == pytest.approx(3)
	assert d.avisoft.Stop() == "not running"


@pytest.mark.parametrize("refused", [False, True], ids=["outlives its kill", "can't be killed"])
def test_a_recorder_still_there_after_a_failed_starts_kill_is_said_with_the_failure(tmp_path, lingering, refused):
	# Before, subprocess.TimeoutExpired came out of Avisoft.Start in the failure's place: campy-session catches an
	# AvisoftError there, so it ended without saying that the start had failed, or why, and left SpikeGLX's run going
	a = recorder(tmp_path, name="silentstubborn.ini", dialogs=lambda pid, hidden=False: ["No UltraSoundGate device found!"])
	a.popen, lingering.refused = lingering, refused
	with pytest.raises(avisoft.AvisoftError) as e:
		a.Start(str(tmp_path / "rec"))
	assert str(e.value) == ("RECORDER USGH showed a dialog instead of recording: No UltraSoundGate device found!; it didn't "
		"close within 5 s of being asked, {}{}".format("and couldn't be killed (Access is denied)" if refused else
		"so campy killed it", STILL_THERE))
	assert avisoft.Recorded(str(tmp_path / "rec"))["end"] == ("{} (it showed a dialog): it didn't close within 5 s of being "
		"asked, and had recorded nothing to finish{}".format("couldn't be killed (Access is denied)" if refused else
		"killed", STILL_THERE))
	assert lingering.waits == [avisoft.FAILED_START_CLOSE_S, avisoft.KILLED_WAIT_S] and a.proc is None


def test_the_section_is_checked(tmp_path):
	with pytest.raises(avisoft.AvisoftError, match=r"avisoft\.config: give RECORDER's configuration"):
		avisoft.Avisoft(session.Section("avisoft", {}, avisoft.KEYS))
	a = avisoft.Avisoft(session.Section("avisoft", {"config": "lab.ini", "exe": FAKE}, avisoft.KEYS),
		config_folder=str(tmp_path), running=lambda exe: False)
	with pytest.raises(avisoft.AvisoftError, match=r"no lab\.ini in RECORDER's configurations folder"):
		a.Check()
	(tmp_path / "lab.ini").write_text("")
	a.Check() # a name in RECORDER's folder is used as it is
	assert a.ConfigName() == ("lab.ini", str(tmp_path / "lab.ini"))
	# RECORDER USGH fails to record with a configuration whose name has an underscore (the camera PC, 10 December):
	# such a name is refused, and a path's copy is named in letters and digits only
	(tmp_path / "lab_416.ini").write_text("")
	a.section = dict(a.section, config="lab_416.ini")
	with pytest.raises(avisoft.AvisoftError, match=r"lab_416\.ini has an underscore in its name"):
		a.Check()
	a.section = dict(a.section, config=str(tmp_path / "lab_416 v2.ini"))
	(tmp_path / "lab_416 v2.ini").write_text("")
	assert a.ConfigName()[0] == "campylab416v2.ini"
	a.section = dict(a.section, config="lab.ini")
	a.running = lambda exe: True
	with pytest.raises(avisoft.AvisoftError, match=r"open already: close it"):
		a.Check()
	a.section = dict(a.section, exe=str(tmp_path / "rec_usgh.exe"))
	with pytest.raises(avisoft.AvisoftError, match=r"isn't at .*rec_usgh\.exe \(avisoft\.exe\)"):
		a.Check()


def config_saying(tmp_path, line=None):
	# A config file as someone types it, its avisoft: section with line in it: YAML reads .nan, true and the rest
	ini = tmp_path / "lab416.ini"
	ini.write_bytes(INI.encode())
	path = tmp_path / "c.yaml"
	path.write_text("numCams: 1\nvideoFolder: {}\navisoft:\n  config: {}\n  exe: {}\n{}".format(
		json.dumps(str(tmp_path / "videos")), json.dumps(str(ini)), json.dumps(FAKE), "  {}\n".format(line) if line else ""))
	return str(path)


# 4294968 s is more milliseconds than the 32 bits Windows waits by, where some such numbers are a wait of 0
@pytest.mark.parametrize("key, given", [(key, given) for key in ("start_timeout_s", "stop_timeout_s") for given in
	("-1", "0", ".nan", ".inf", "-.inf", "4294968", "true")] + [("still_s", given) for given in
	("-1", ".nan", ".inf", "-.inf", "true")])
def test_a_time_campy_cant_wait_by_is_refused_before_anything_starts(tmp_path, home, capsys, key, given):
	# stop_timeout_s: -1, meant as "no limit", killed RECORDER at every stop, which can cut the end of the audio, and
	# still_s: .nan turned the watch for a RECORDER that hangs off without a word (the red-team pass of 21 December 2026)
	import yaml
	from campy import panel
	config = config_saying(tmp_path, "{}: {}".format(key, given))
	says = "avisoft.{}: {!r} is not {}".format(key, yaml.safe_load(given), "a whole number or a number." if given == "true"
		else "0 or a number of seconds above it. To turn the watch for a hang off, give 0." if key == "still_s" else
		"a number of seconds above 0 (at most 4294967, 49 days). There is no \"no limit\" here: for a long wait, give a "
		"large number, such as 3600 (an hour).")
	with pytest.raises(session.SessionError) as refused:
		panel.Panel(config, browser=False)
	assert str(refused.value) == says
	assert session.RunMain([config]) == 1
	assert capsys.readouterr().err == "campy-session: {}\n".format(says)
	assert not (tmp_path / "videos").exists() # nothing started: no recording's folder


@pytest.mark.parametrize("line", [None, "start_timeout_s: 90", "start_timeout_s: 0.5", "stop_timeout_s: 3600",
	"stop_timeout_s: 0.5", "stop_timeout_s: 4294967", "still_s: 0", "still_s: 2.5", "still_s: 60"])
def test_an_ordinary_time_is_taken_as_given(tmp_path, home, line):
	import yaml
	d = devices.Devices(session.Config(config_saying(tmp_path, line)), say=lambda text: None)
	times = {key: d.avisoft.section[key] for key in ("start_timeout_s", "stop_timeout_s", "still_s")}
	assert times == dict({"start_timeout_s": 20, "stop_timeout_s": 30, "still_s": 10}, **yaml.safe_load(line or "{}"))


# ------------------------------------------------------------------ RECORDER's window (avisoft.window)

def started_with(tmp_path, minimize, **given):
	# RECORDER started with what popen was given kept, and minimize(pid) the test's
	seen = {}

	def popen(args, **kwargs):
		seen.update(kwargs)
		return popen_fake(args, **kwargs)
	a = recorder(tmp_path, **given)
	a.popen, a.minimize = popen, minimize
	return a, seen


def window_record(rec):
	return json.loads((rec / "audio" / "avisoft.json").read_text())["window"]


def test_recorder_is_minimized_once_it_records_and_never_started_minimized(tmp_path):
	rec = tmp_path / "rec"
	asked = []
	# minimize(pid) is asked once, with RECORDER's .wav files already growing
	a, seen = started_with(tmp_path, lambda pid: asked.append((pid, sum(avisoft.Wavs(str(rec / "audio")).values()))) or 1)
	said = a.Start(str(rec))
	try:
		assert [pid for pid, _ in asked] == [a.proc.pid] and asked[0][1] > 0
		# Started shown as usual: started minimized (STARTUPINFO), RECORDER USGH 4.4.2.36 never began monitoring, 2 of 2
		# starts on the Dell Pro Tower Plus (18 December 2026); started as usual, 9 of 9 did
		assert set(seen) == {"cwd", "stdin"} # no startupinfo, nothing that sets how its window opens
		assert said.endswith("; its window minimized (avisoft.window), in the taskbar: leave it open")
		assert window_record(rec) == {"asked": "minimized", "windows_minimized": 1}
	finally:
		a.Stop()


def test_recorder_records_on_when_its_window_cant_be_minimized(tmp_path):
	def refused(pid):
		raise OSError("access denied")
	a, seen = started_with(tmp_path, refused)
	rec = tmp_path / "rec"
	a.Start(str(rec))
	try:
		assert a.Running() and window_record(rec) == {"asked": "minimized", "minimize_failed": "access denied"}
	finally:
		a.Stop()


def test_recorder_with_window_normal_opens_as_it_will(tmp_path):
	asked = []
	a, seen = started_with(tmp_path, asked.append, window="normal")
	rec = tmp_path / "rec"
	said = a.Start(str(rec))
	a.Stop()
	assert "startupinfo" not in seen and asked == [] and "minimized" not in said
	assert window_record(rec) == {"asked": "normal"}


def test_the_window_setting_is_checked(tmp_path):
	with pytest.raises(avisoft.AvisoftError, match=r"avisoft\.window: 'hidden' is not one of minimized, normal\."):
		recorder(tmp_path, window="hidden")
	assert recorder(tmp_path).Window() == "minimized" # the default
	if not WINDOWS:
		assert avisoft.Minimize(os.getpid()) == 0


# ------------------------------------------------------------------ RECORDER's ring buffer (avisoft.ring)

def test_the_ring_buffer_is_turned_on_in_campys_copy_of_the_configuration(tmp_path):
	# RECORDER lets no program read the .wav files it writes, but does its ring buffer (ring.wav), which campy-live-view
	# reads: on in campy's copy ([Ring] flags=1, which made ring.wav on the Dell Pro Tower Plus, 14 December 2026;
	# RECORDER saved it as flags=2, which didn't), nothing else changed, the given file untouched
	a = recorder(tmp_path, ring=True)
	rec = tmp_path / "2026-12-14_18-57-29"
	said = a.Start(str(rec))
	audio = rec / "audio"
	try:
		assert "its ring buffer on (avisoft.ring)" in said
		copy = (tmp_path / "configurations" / "campylab416.ini").read_bytes()
		assert copy == INI.replace("[Ring]\r\nflags=2", "[Ring]\r\nflags=1").encode()
		assert (audio / "campylab416.ini").read_bytes() == copy and (tmp_path / "lab416.ini").read_bytes() == INI.encode()
		record = json.loads((audio / "avisoft.json").read_text())
		assert record["ring"] is True and record["ring_flags_before"] == "2"
		# The stand-in RECORDER, as RECORDER, writes its ring as it records
		deadline = time.monotonic() + 5
		while time.monotonic() < deadline and not (audio / "ring.wav").exists():
			time.sleep(0.05)
		assert (audio / "ring.wav").exists()
	finally:
		said = a.Stop()
	# Once RECORDER has closed: removed (the channels' files hold all of it), and never listed with them
	assert said.endswith("; its ring buffer's ring.wav removed") and not (audio / "ring.wav").exists()
	record = json.loads((audio / "avisoft.json").read_text())
	assert record["ring_removed"] == ["ring.wav"] and list(record["files"]) == [os.path.join("ch1", "campylab416_00001.wav")]
	# Off (the default): RECORDER's configuration as it is, and no ring
	(tmp_path / "off").mkdir()
	b = recorder(tmp_path / "off")
	assert b.section["ring"] is False and b.ConfigName()[0] == "campylab416.ini"
	assert (tmp_path / "off" / "configurations" / "campylab416.ini").read_bytes() == INI.encode()


def test_a_configuration_named_in_recorders_folder_is_copied_with_the_ring_on(tmp_path):
	# A name, not a path: used as it is with the ring off; copied as campy<name>.ini with it on, so that RECORDER's own
	# configuration is never changed (and a name with an underscore is fine then: the copy has none)
	folder = tmp_path / "configurations"
	folder.mkdir()
	(folder / "two_mics.ini").write_bytes(INI.encode())
	section = session.Section("avisoft", {"config": "two_mics.ini", "exe": FAKE, "ring": True}, avisoft.KEYS)
	a = avisoft.Avisoft(section, config_folder=str(folder), running=lambda exe: False)
	a.Check()
	assert a.ConfigName() == ("campytwomics.ini", str(folder / "campytwomics.ini"))
	assert b"[Ring]\r\nflags=1\r\n" in (folder / "campytwomics.ini").read_bytes()
	assert (folder / "two_mics.ini").read_bytes() == INI.encode()


def test_a_configuration_with_no_ring_section_is_refused_with_the_ring_on():
	text, was = avisoft.RingConfig("[Ring]\nFlags = 0\nbuffersize=5\n[Other]\nflags=2\n") # another section's flags left
	assert text == "[Ring]\nFlags =1\nbuffersize=5\n[Other]\nflags=2\n" and was == "0"
	for bad in ("[Configuration]\ntypech0=11\n", "[Other]\nflags=2\n", "[Ring]\nflags=1\nflags=2\n"):
		with pytest.raises(avisoft.AvisoftError, match=r"avisoft\.ring: the configuration has [02] \[Ring\] flags lines"):
			avisoft.RingConfig(bad)


def refuse(monkeypatch, folder, modes):
	# campy/avisoft.py's open() refused for the files in folder, in these modes, as Windows' Controlled folder access
	# refuses python.exe a write in Documents: chmod refuses nothing on Windows, nor to root
	def opened(path, mode="r", *args, **kwargs):
		if os.path.dirname(path) == str(folder) and mode in modes:
			raise PermissionError(13, "Permission denied", path)
		return open(path, mode, *args, **kwargs)
	monkeypatch.setattr(avisoft, "open", opened, raising=False)


@pytest.mark.parametrize("how", ["refused", "no folder", "not replaced"])
def test_a_configuration_that_cant_be_copied_says_which_file_why_and_what_to_do(tmp_path, monkeypatch, how):
	# Before, Copy let the OSError out, which nothing around RECORDER's check and start catches
	a = recorder(tmp_path)
	folder = tmp_path / "configurations" # RECORDER's
	out = folder / "campylab416.ini"
	if how == "refused":
		refuse(monkeypatch, folder, ("wb",))
	elif how == "no folder":
		folder.write_text("") # a file has its name, so it can't be made
	else:
		out.mkdir(parents=True) # a folder has the copy's name: campy writes its .tmp file, and can't rename it
	with pytest.raises(avisoft.AvisoftError) as e:
		a.Check()
	said = re.fullmatch(r"avisoft\.config: campy can't write its copy of the configuration for RECORDER, (.+?) \((.+?)\)\. "
		r"If Windows' Controlled folder access is on, allow (.+) through it \(.+ OneDrive .+", str(e.value))
	assert said and said.group(1) == str(out), str(e.value)
	assert how != "refused" or said.group(2) == "Permission denied"
	# The python.exe to allow: the program that was refused, by its full path
	assert os.path.isfile(said.group(3)) and (not WINDOWS or os.path.samefile(said.group(3), psutil.Process().exe()))
	assert list(tmp_path.glob("**/*.tmp")) == []


@pytest.mark.parametrize("given", ["a path", "a name", "a name, with the ring on"])
def test_a_configuration_that_cant_be_read_is_said_by_the_check(tmp_path, monkeypatch, given):
	# A file kept in OneDrive is listed, but can't be opened while OneDrive is offline. A name used as it is wasn't read
	# by the check: only the start, which copies it beside the audio, would have found out
	a = recorder(tmp_path, ring="ring" in given)
	ini = tmp_path / "lab416.ini"
	if given != "a path":
		a.config_folder = str(tmp_path)
		a.section["config"] = "lab416.ini"
	refuse(monkeypatch, tmp_path, ("rb",))
	with pytest.raises(avisoft.AvisoftError) as e:
		a.Check()
	assert str(e.value).startswith("avisoft.config: campy can't read {} (Permission denied). ".format(ini)), str(e.value)


def with_spikeglx(d, tmp_path, monkeypatch):
	# The stand-in SpikeGLX (tests/fake_sglx) beside RECORDER: what it says of itself (its state file), as a function
	path = tmp_path / "sglx.json"
	path.write_text(json.dumps({"preroll_s": 3.5})) # its first samples there at once, so its start waits for none
	monkeypatch.setenv("FAKE_SGLX_STATE", str(path))
	d.sglx = spikeglx.SpikeGLX(session.Section("spikeglx", {"sdk": os.path.join(REPO, "tests", "fake_sglx"),
		"start_timeout_s": 20}, session.SECTIONS["spikeglx"]), say=lambda text: None)
	return lambda: json.loads(path.read_text())


NOT_ROOT = pytest.mark.skipif(WINDOWS or hasattr(os, "geteuid") and os.geteuid() == 0,
	reason="chmod makes a folder read-only on Linux and macOS, and not to root")


@pytest.mark.parametrize("required", [True, False])
@pytest.mark.parametrize("by", ["campy's open", pytest.param("the system", marks=NOT_ROOT)])
def test_recorders_folder_refusing_the_configuration_blocks_or_records_without_audio(tmp_path, home, monkeypatch, by,
		required):
	# Before, a PermissionError came out of the panel's checks (it couldn't open this config at all) and of the start:
	# with required: false nothing was recorded, and with required: true SpikeGLX's run, started just before, ran on
	d, s, problems = the_devices(tmp_path, required=required)
	sglx = with_spikeglx(d, tmp_path, monkeypatch)
	folder = home / "Documents" / "Avisoft Bioacoustics" / "Configurations" / "RECORDER_USGH"
	folder.mkdir(parents=True)
	assert d.avisoft.config_folder == str(folder)
	if by == "campy's open":
		refuse(monkeypatch, folder, ("wb",))
	else:
		folder.chmod(stat.S_IRUSR | stat.S_IXUSR)
	try:
		[(level, text)] = [(level, text) for level, text, _ in d.Checks() if "avisoft" in text or "RECORDER" in text]
		assert level == ("block" if required else "warn")
		assert "{} (Permission denied)".format(folder / "campylab416.ini") in text
		if required:
			with pytest.raises(session.SessionError) as e:
				d.Before(s)
			assert str(e.value) == "RECORDER USGH didn't start: " + text
			assert "startRun" in " ".join(sglx()["calls"]) and not sglx()["running"] # its run started, then stopped
			assert audio_step(d)["state"] == "failed" and audio_step(d)["text"] == text
		else:
			d.Before(s) # the cameras and SpikeGLX record without audio
			assert d.audio == "none" and problems == ["No audio: " + text] and sglx()["running"]
			assert {step["name"]: step["state"] for step in d.steps} == {"SpikeGLX": "done", "Audio": "failed",
				"Cameras": "running"}
			d.After(s, 0)
			assert not sglx()["running"]
	finally:
		folder.chmod(stat.S_IRWXU)
	assert list(folder.iterdir()) == []


@pytest.mark.parametrize("required", [True, False])
@pytest.mark.parametrize("how", ["not made", "not written to"])
def test_an_audio_folder_that_cant_be_written_fails_the_start_or_records_without_audio(tmp_path, home, how, required):
	d, s, problems = the_devices(tmp_path, required=required)
	audio = tmp_path / "rec" / "audio"
	if how == "not made":
		audio.parent.mkdir()
		audio.write_text("") # a file has its name
	else:
		(audio / "campylab416.ini").mkdir(parents=True) # a folder has the name of the configuration's copy
	started = []
	d.avisoft.popen = lambda args, **kwargs: started.append(args)
	said = "campy can't write to the recording's audio folder, {} (".format(audio)
	if required:
		with pytest.raises(session.SessionError) as e:
			d.Before(s)
		assert str(e.value).startswith("RECORDER USGH didn't start: " + said), str(e.value)
	else:
		d.Before(s)
		assert d.audio == "none" and len(problems) == 1 and problems[0].startswith("No audio: " + said), problems
		d.After(s, 0)
	assert started == [] and audio_step(d)["state"] == "failed" and audio_step(d)["text"].startswith(said)


def test_a_ring_buffer_a_reader_holds_is_tried_again_then_kept_and_said(tmp_path, monkeypatch):
	# campy-live-view may have ring.wav open for a moment as RECORDER closes: removing it is tried again for up to 2 s;
	# still held, it is kept and said (it is the same audio again, its last seconds)
	a = recorder(tmp_path, ring=True)
	a.folder = str(tmp_path / "audio")
	os.makedirs(a.folder)
	for name in ("ring.wav", "ring.ini"):
		(tmp_path / "audio" / name).write_bytes(b"x")
	tries = []
	real = os.remove

	def held(path):
		if os.path.basename(path) == "ring.wav" and len(tries) < 3:
			tries.append(path)
			raise PermissionError(13, "The process cannot access the file")
		real(path)
	monkeypatch.setattr(avisoft.os, "remove", held)
	assert a.RemoveRing(pause_s=0) == "; its ring buffer's ring.wav and ring.ini removed" and len(tries) == 3
	for name in ("ring.wav", "ring.ini"):
		(tmp_path / "audio" / name).write_bytes(b"x")
	tries.clear()
	assert a.RemoveRing(tries=3, pause_s=0) == "; its ring buffer's ring.wav (The process cannot access the file) " \
		"not removed"
	assert (tmp_path / "audio" / "ring.wav").exists() and not (tmp_path / "audio" / "ring.ini").exists()


def test_avisoft_json_a_reader_holds_is_tried_again_and_one_that_cant_be_written_is_said_not_raised(tmp_path,
		monkeypatch):
	# campy-live-view reads avisoft.json every second (campy/liveaudio.py), and a virus scanner may open it too. Windows
	# refuses to replace a file another program has open ([WinError 5] Access is denied), and before, that error left
	# Write, and with it campy-session's loop or its end (Devices.WatchAudio, Devices.After), or a start with RECORDER
	# recording. Here a real reader has avisoft.json open until campy's first try: on Windows that try is refused and
	# the next one writes it; elsewhere the first one does
	said = []
	a = recorder(tmp_path)
	a.say = said.append
	a.folder = str(tmp_path / "audio")
	os.makedirs(a.folder)
	a.record = {"started": 1.0, "stopped": None}
	a.Write()
	path = tmp_path / "audio" / "avisoft.json"
	reader = open(path) # as campy-live-view's Recorded opens it
	real, refused = os.replace, []

	def replace(src, dst):
		try:
			real(src, dst)
		except PermissionError as e:
			refused.append(e)
			reader.close() # the reader is done with it
			raise
	monkeypatch.setattr(avisoft.os, "replace", replace)
	a.record["stopped"] = 2.0
	try:
		a.Write(pause_s=0)
	finally:
		reader.close()
	assert len(refused) == (1 if WINDOWS else 0), refused
	assert json.loads(path.read_text()) == {"started": 1.0, "stopped": 2.0} and said == []
	# Held for all its tries, or a full disk (not tried again: that doesn't clear in 2 s): said, never raised, and the
	# avisoft.json written before left whole
	for error, tries in ((PermissionError(errno.EACCES, "Access is denied"), 3),
			(OSError(errno.ENOSPC, "No space left on device"), 1)):
		tried = []

		def refuse(src, dst, error=error):
			tried.append(dst)
			raise error
		monkeypatch.setattr(avisoft.os, "replace", refuse)
		a.record["stopped"] = 3.0
		a.Write(tries=3, pause_s=0)
		assert len(tried) == tries and json.loads(path.read_text())["stopped"] == 2.0, tried
		assert said[-1] == "RECORDER USGH: campy couldn't write {} ({}), and goes on without it.".format(path,
			error.strerror), said


def test_the_audio_step_never_matches_the_ring_buffer(tmp_path):
	# A ring.wav left in the audio folder (not removed: held, or RECORDER killed) is not a channel's file: campy-syncmatch
	# would find the sync line's last seconds in it, out of place
	folder, wav, n = a_recording(tmp_path, own_folder=False)
	(folder / "audio" / "ring.wav").write_bytes(wav.read_bytes())
	assert list(avisoft.Wavs(str(folder / "audio"))) == [str(wav)]
	state, text = post.StepAudio(str(folder), {}, Log())
	assert state == "done" and "ring.wav" not in text and text.count("pulses matched") == 1, text


def test_one_dropout_in_two_channels_is_said_once_and_two_in_one_channel_twice(tmp_path):
	# RECORDER's channels stamp one dropout up to a few milliseconds apart (Dell Pro Tower Plus, 11 December: ch1 at
	# 00:25:48.965, ch2 at .966, said as two dropouts before this); two in one channel, however close, stay two
	for c, lines in (("ch1", ["00:25:48.965", "00:33:03.749", "00:33:03.799"]), ("ch2", ["00:25:48.966", "00:33:03.749",
			"00:33:05.394"])):
		(tmp_path / c).mkdir()
		(tmp_path / c / (c + ".log")).write_text("12/11/26\t00:18:52.000\tMonitoring_started\n" + "".join(
			"12/11/26\t{}\tdropout\n".format(x) for x in lines))
	found = avisoft.Dropouts(str(tmp_path))
	assert [(when, labels) for when, labels, _ in found] == [("12/11/26 00:25:48.965", ["ch1", "ch2"]),
		("12/11/26 00:33:03.749", ["ch1", "ch2"]), ("12/11/26 00:33:03.799", ["ch1"]), ("12/11/26 00:33:05.394", ["ch2"])]
	assert found[0][2] == pytest.approx(416.965)


def test_the_audio_step_says_the_dropouts_recorder_logged(tmp_path):
	# RECORDER writes each dropout (the UltraSoundGate's stream broken, the audio's clock jumping there) in its ch<n>.log;
	# the step says each, once for the channels that logged it at the same time, and where it falls: during the frames
	# (their times near it are off), or before the first or after the last, touching none. Found on the Dell Pro Tower
	# Plus (10 December): one at 129.6 s, 94 samples, residuals up to 185 us near it; two others 3 and 6 s after
	# RECORDER started, before the trigger's first pulse
	folder, wav, n = a_recording(tmp_path)
	audio = folder / "audio"
	state, text = post.StepAudio(str(folder), {}, Log())
	assert state == "done" and "dropout" not in text # none logged
	with open(str(wav)[:-4] + "_syncmatch.csv") as f:
		matched = [float(r["recorder_s"]) for r in csv.DictReader(f) if r["pulse"] not in ("", "-1")]
	first, last = min(matched), max(matched)
	assert first > 2 # the recording's pulses start a while after the audio's start, as on a rig

	def at(seconds): # RECORDER's log's time, seconds after its Monitoring_started (12/10/26 20:02:31.253)
		t = datetime.datetime(2026, 12, 10, 20, 2, 31, 253000) + datetime.timedelta(seconds=seconds)
		return "12/10/26\t{}".format(t.strftime("%H:%M:%S.%f")[:-3])

	(audio / "ch1" / "ch1.log").write_text("\n{}\\\n12/10/26\t20:02:31.253\tMonitoring_started\n{}\taudio_00001.wav\t0.7 s\n"
		"{}\tdropout\n{}\tMonitoring_stopped\n".format(audio, at(0.6), at((first + last) / 2), at(last + 5)))
	(audio / "ch2").mkdir()
	(audio / "ch2" / "ch2.log").write_text("12/10/26\t20:02:31.254\tMonitoring_started\n{}\tdropout\n{}\tdropout\n"
		"".format(at((first + last) / 2 + 0.001), at(first - 1.5))) # ch2 stamps the same dropout 1 ms later, as on the rig
	state, text = post.StepAudio(str(folder), {}, Log())
	assert state == "done", text
	early, middle = at(first - 1.5).replace("\t", " "), at((first + last) / 2).replace("\t", " ")
	assert text.endswith("; RECORDER logged 2 dropouts, where the audio's clock jumps, so the frames' times near them are "
		"off: {} (ch2; before the first frame), {} (ch1, ch2; during the frames)".format(early, middle)), text
	found = avisoft.Dropouts(str(audio))
	assert [(when, labels) for when, labels, _ in found] == [(early, ["ch2"]), (middle, ["ch1", "ch2"])]
	assert found[1][2] == pytest.approx((first + last) / 2, abs=0.002)
	# Only before the first frame or after the last: no frame's time is affected
	(audio / "ch1" / "ch1.log").write_text("12/10/26\t20:02:31.253\tMonitoring_started\n{}\tdropout\n{}\tdropout\n"
		"".format(at(first - 1.5), at(last + 5)))
	os.remove(audio / "ch2" / "ch2.log")
	state, text = post.StepAudio(str(folder), {}, Log())
	assert text.endswith("; RECORDER logged 2 dropouts, outside the frames, so no frame's time is affected: {} (ch1; "
		"before the first frame), {} (ch1; after the last frame)".format(at(first - 1.5).replace("\t", " "),
		at(last + 5).replace("\t", " "))), text
	# Not placed (no Monitoring_started): said as touching the frames, without a place
	(audio / "ch1" / "ch1.log").write_text("{}\tdropout\n".format(at(first - 1.5)))
	state, text = post.StepAudio(str(folder), {}, Log())
	assert text.endswith("RECORDER logged 1 dropout, where the audio's clock jumps, so the frames' times near it are off: "
		"{} (ch1)".format(at(first - 1.5).replace("\t", " "))), text


# ------------------------------------------------------------------ with the other devices (campy/devices.py)

def the_devices(tmp_path, name="lab416.ini", **given):
	ini = tmp_path / name
	ini.write_bytes(INI.encode())
	config = session.Config(str(write_config(tmp_path / "c.yaml", {"numCams": 1, "videoFolder": str(tmp_path)},
		avisoft=dict({"config": str(ini), "exe": FAKE, "start_timeout_s": 1.5}, **given))), [])
	d = devices.Devices(config, say=lambda text: None)
	d.avisoft.popen, d.avisoft.close, d.avisoft.dialogs = popen_fake, close_fake, lambda pid, hidden=False: []
	problems = []
	s = types.SimpleNamespace(folder=str(tmp_path / "rec"), Problem=problems.append)
	return d, s, problems


def test_devices_start_recorder_before_the_cameras_and_close_it_after(tmp_path, home):
	d, s, problems = the_devices(tmp_path)
	assert d.Enabled()
	assert any(level == "ok" and text.startswith("RECORDER USGH is there and not open") for level, text, _ in d.Checks())
	d.Before(s)
	assert d.audio == "recording" and d.avisoft.Running()
	d.After(s, 0)
	steps = {step["name"]: step for step in d.steps}
	assert steps["Audio"]["state"] == "done" and steps["Audio"]["text"].startswith("RECORDER USGH closed")
	# No Pico here: the cameras wait for the trigger's pulses (it said the Pico's, on a rig with none)
	assert steps["Cameras"]["text"] == "campy is starting them: each one waits for the trigger's pulses once it's ready"
	assert not d.avisoft.Running() and problems == []


def test_no_recording_without_audio_unless_it_isnt_required(tmp_path, home):
	d, s, problems = the_devices(tmp_path, name="silent.ini")
	with pytest.raises(session.SessionError, match=r"RECORDER USGH didn't start: .*wrote no growing"):
		d.Before(s)
	d, s, problems = the_devices(tmp_path, name="silent.ini", required=False)
	d.Before(s) # the cameras record without audio
	assert d.audio == "none" and problems and problems[0].startswith("No audio: RECORDER USGH wrote no growing")
	assert {step["name"]: step["state"] for step in d.steps}["Audio"] == "failed"
	d.After(s, 0)


def watch_until(d, s, seconds, done):
	# campy-session's loop while the cameras record: Devices.Watch every 0.2 s, until done() or seconds
	t0 = time.monotonic()
	while not done() and time.monotonic() - t0 < seconds:
		d.Watch(s)
		time.sleep(0.2)
	return done()


def audio_step(d):
	return {step["name"]: step for step in d.steps}["Audio"]


CLOCK = r"\w{3} \d{1,2}:\d\d [AP]M" # devices.Clock: "Tue 8:01 AM"


def test_recorder_closing_by_itself_is_said_at_once_not_at_the_end(tmp_path, home):
	# Before, a RECORDER that closed during the recording was said only once the cameras had stopped (Devices.After):
	# a 2-hour session that lost RECORDER 10 minutes in lost the rest of its audio, and nobody heard of it until the end.
	# The stand-in closes when the test says (crashes.ini), after campy has looked at it running: campy reads a dialog
	# only while RECORDER runs, and a stand-in that closed by itself 1 s after it started had closed before
	# campy's first look when a busy runner held that look up (CI's Windows Python 3.12, 18 December 2026: "0:01 into
	# the recording", no dialog)
	shown = []
	d, s, problems = the_devices(tmp_path, name="crashes.ini")
	d.avisoft.dialogs = lambda pid, hidden=False: list(shown)
	d.Before(s)
	shown.append("RECORDER USGH USB Interface Error")
	d.Watch(s) # campy-session's loop, while RECORDER runs and shows its dialog
	assert d.avisoft.Running() and d.audio == "recording" and audio_step(d)["state"] == "done" and problems == []
	(tmp_path / "rec" / "audio" / "crash").write_text("")
	assert d.avisoft.proc.wait(10) == 4
	d.Watch(s) # the next look says it
	assert audio_step(d)["state"] == "failed", d.steps
	text = audio_step(d)["text"]
	assert re.fullmatch(r"RECORDER USGH closed by itself 0:0\d into the recording, at {} \(exit code 4\); it had shown a "
		r"dialog: RECORDER USGH USB Interface Error: no audio from then on\. The cameras record on\.".format(CLOCK),
		text), text
	assert d.audio == "ended" and problems == [text]
	# Its end written down at once, for the audio step after the recording
	record = avisoft.Recorded(s.folder)
	assert record["stopped"] and record["end"] == "it had closed by itself during the recording (exit code 4)"
	assert d.Status()["audio"] == {"state": "ended", "ended": text, "still": None, "still_over": None}
	d.After(s, 0) # and not said again
	assert audio_step(d)["text"] == text and problems == [text]


@pytest.mark.parametrize("how", ["held for a moment", "disk full"])
@pytest.mark.parametrize("when", ["the start", "closing by itself", "the end"])
def test_avisoft_json_that_cant_be_written_stops_neither_the_recording_nor_recorder(tmp_path, home, monkeypatch, when,
		how):
	# Before, Write's OSError left Devices.StartAudio with RECORDER recording (no AvisoftError: nothing closed it, so it
	# held the UltraSoundGate and the next start was refused), Devices.WatchAudio (campy-session's loop) and
	# Devices.After (its end: campy-live, the view and the steps after the recording were never ended or run). "held
	# for a moment": a reader such as campy-live-view has avisoft.json open at that write, which Windows then refuses,
	# and lets go; "disk full": that write and every one after it fail. At the start, the write once RECORDER records
	d, s, problems = the_devices(tmp_path, name="crashes.ini")
	said, started = [], []
	d.avisoft.say = said.append
	popen = d.avisoft.popen

	def spied(args, **kwargs):
		started.append(popen(args, **kwargs))
		return started[-1]
	d.avisoft.popen = spied
	real, writes = os.replace, []

	def fail_writes(skip=0):
		def replace(src, dst):
			if os.path.basename(dst) == avisoft.RECORD:
				writes.append(dst)
				if len(writes) > skip and (how == "disk full" or len(writes) == skip + 1):
					raise PermissionError(errno.EACCES, "Access is denied", dst) if how == "held for a moment" else \
						OSError(errno.ENOSPC, "No space left on device", dst)
			return real(src, dst)
		monkeypatch.setattr(avisoft.os, "replace", replace)
	try:
		if when == "the start":
			fail_writes(skip=1)
		d.Before(s)
		assert d.audio == "recording" and audio_step(d)["state"] == "done" and d.avisoft.Running()
		d.Watch(s)
		if when == "closing by itself":
			fail_writes()
			(tmp_path / "rec" / "audio" / "crash").write_text("")
			assert started[0].wait(10) == 4
			d.Watch(s) # the next look of campy-session's loop says it, and the recording goes on
			assert audio_step(d)["state"] == "failed" and d.audio == "ended", d.steps
			assert len(problems) == 1 and problems[0].startswith("RECORDER USGH closed by itself "), problems
		elif when == "the end":
			fail_writes()
		d.After(s, 0)
		steps = {step["name"]: step for step in d.steps}
		assert steps["End"]["state"] == "done", d.steps
		if when != "closing by itself":
			assert steps["Audio"]["state"] == "done" and steps["Audio"]["text"].startswith("RECORDER USGH closed "), d.steps
			assert problems == []
		assert len(started) == 1 and started[0].poll() is not None and not d.avisoft.Running()
		record = avisoft.Recorded(s.folder) # as Write wrote it
		if how == "held for a moment": # tried again: what ran, to its end
			assert said == [] and record["started"] and record["pid"] == started[0].pid and record["stopped"], record
			assert record["end"] == ("it had closed by itself during the recording (exit code 4)" if when ==
				"closing by itself" else steps["Audio"]["text"][len("RECORDER USGH "):]), record
		else: # said at each write that failed; the avisoft.json written before is left whole
			assert said and all(text == "RECORDER USGH: campy couldn't write {} (No space left on device), and goes on "
				"without it.".format(os.path.join(s.folder, "audio", "avisoft.json")) for text in said), said
			assert record["stopped"] is None, record
			assert (record["started"] is None) == (when == "the start"), record # there, written before RECORDER started
	finally:
		for proc in started: # a RECORDER left running (before) is the test's to stop
			if proc.poll() is None:
				proc.kill()
				proc.wait(10)


def test_a_dialog_recorder_shows_just_before_it_closes_is_named(tmp_path, home):
	# Before, the watch read RECORDER's dialogs every 2 s (AUDIO_DIALOGS_S), and only those on screen: a dialog that came
	# up less than 2 s before RECORDER closed was lost, as was one Windows kept hidden, as RECORDER's "USB Interface
	# Error" was before it crashed (18 December 2026, at a start). Each look reads them now, hidden ones too. On campy's
	# clock (WatchAudio's now): looks 0.2 s apart, as campy-session's loop makes them
	shown = []
	d, s, problems = the_devices(tmp_path, name="crashes.ini")
	d.avisoft.dialogs = lambda pid, hidden=False: list(shown) if hidden else []
	d.Before(s)
	d.WatchAudio(s, now=100.0) # no dialog yet
	shown.append(HIDDEN_ERROR)
	d.WatchAudio(s, now=100.2) # RECORDER shows its dialog, hidden, then closes
	(tmp_path / "rec" / "audio" / "crash").write_text("")
	assert d.avisoft.proc.wait(10) == 4
	d.WatchAudio(s, now=100.4)
	text = audio_step(d)["text"]
	assert re.fullmatch(r"RECORDER USGH closed by itself 0:0\d into the recording, at {} \(exit code 4\); it had shown a "
		r"dialog: Avisoft-RECORDER USGH USB Interface Error \(hidden\): no audio from then on\. The cameras record on\."
		.format(CLOCK), text), text
	assert problems == [text]
	d.After(s, 0)


def test_recorder_closing_while_campy_live_starts_is_said_at_once_and_the_pages_asks_wait(tmp_path, home):
	# After RECORDER has started (Devices.Before), campy-session waits up to live.ready_timeout_s (120 s) for campy-live
	# and box.ready_timeout_s (30 s) for campy-box, before campy-acquire starts. Before, nothing watched RECORDER then: a
	# RECORDER that closed was said only once campy-acquire ran, and a dialog it showed was never read (only while it
	# runs). Devices.WatchStarting watches it then. The page's asks wait for campy-acquire's loop: a Stop taken now would
	# find no campy-acquire to stop (Session.RequestStop), and be lost
	shown = []
	d, s, problems = the_devices(tmp_path, name="crashes.ini")
	d.avisoft.dialogs = lambda pid, hidden=False: list(shown)
	d.Before(s)
	d.Ask("stop", "now")
	shown.append("RECORDER USGH USB Interface Error")
	d.WatchStarting(s) # campy-session's wait for campy-live, while RECORDER runs and shows its dialog
	assert d.avisoft.Running() and audio_step(d)["state"] == "done" and problems == []
	(tmp_path / "rec" / "audio" / "crash").write_text("")
	assert d.avisoft.proc.wait(10) == 4
	d.WatchStarting(s) # the next look says it
	assert audio_step(d)["state"] == "failed", d.steps
	text = audio_step(d)["text"]
	assert re.fullmatch(r"RECORDER USGH closed by itself before the cameras started, at {} \(exit code 4\); it had shown "
		r"a dialog: RECORDER USGH USB Interface Error: no audio from then on\. The cameras start all the same\.".format(
		CLOCK), text), text
	assert d.audio == "ended" and problems == [text] and d.Status()["audio"]["ended"] == text
	assert d.wanted == [("stop", "now")] # for campy-acquire's loop (Devices.Watch)
	record = avisoft.Recorded(s.folder)
	assert record["stopped"] and record["end"] == "it had closed by itself during the recording (exit code 4)"
	d.After(s, 1) # and not said again
	assert audio_step(d)["text"] == text and problems == [text]


def test_recorder_writing_nothing_while_campy_live_starts_is_said(tmp_path, home):
	# RECORDER's writing, read on campy's clock (WatchAudio's now): standing still for still_s while campy-session waits
	# for campy-live is said then too, and so is its writing again
	d, s, problems = the_devices(tmp_path, still_s=3)
	d.Before(s)
	written = [("wav", 1000)]
	d.avisoft.Written = lambda: written[0]
	d.WatchStarting(s, now=100.0)
	d.WatchStarting(s, now=102.0) # its looks are AUDIO_LOOK_S (1 s) apart
	assert audio_step(d)["state"] == "done" and problems == []
	d.WatchStarting(s, now=103.0)
	text = audio_step(d)["text"]
	assert re.fullmatch(r"RECORDER USGH has written no audio since {} \(its \.wav files don't grow\), though it still runs: "
		r"it may hang\. The cameras start all the same\.".format(CLOCK), text), text
	assert audio_step(d)["state"] == "failed" and problems == [text] and d.Status()["audio"]["still"] == text
	written[0] = ("wav", 2000)
	d.WatchStarting(s, now=104.0)
	assert audio_step(d)["state"] == "done" and d.Status()["audio"]["still"] is None
	d.After(s, 1)


@pytest.mark.skipif(WINDOWS, reason="moves a folder that holds a file another program has open")
@pytest.mark.parametrize("hangs", [True, False], ids=["hangs", "records on"])
@pytest.mark.parametrize("ring", [False, True], ids=["wav files", "ring buffer"])
def test_a_recorder_whose_disk_went_is_said_to_write_nothing(tmp_path, home, ring, hangs):
	# The recording's disk or share drops out while RECORDER runs: its files can't be found, which was taken as nothing to
	# tell by yet, so the step stayed green and no alert went out (found by a red-team pass of 27 December 2026). The files
	# are a real stand-in's; the looks are on campy's clock (WatchAudio's now)
	d, s, problems = the_devices(tmp_path, ring=ring, still_s=10)
	d.Before(s)
	pid = d.avisoft.proc.pid
	try:
		d.WatchAudio(s, now=100.0)
		assert d.audio_written[0] is not None and d.audio_written[1] == 100.0
		if hangs:
			os.kill(pid, signal.SIGSTOP) # in its write to the disk that went
			d.WatchAudio(s, now=101.0) # the last it wrote
		os.rename(tmp_path / "rec", tmp_path / "gone")
		for now in range(102, 110):
			d.WatchAudio(s, now=float(now))
		assert audio_step(d)["state"] == "done" and problems == [], "said before still_s"
		d.WatchAudio(s, now=111.5)
		text = audio_step(d)["text"]
		assert audio_step(d)["state"] == "failed" and problems == [text] and d.Status()["audio"]["still"] == text
		assert re.fullmatch(r"RECORDER USGH has written no audio that campy can see since {} \(campy can't read its files in "
			r"{}: check that its disk or share is still connected\), though it still runs: it may hang\. The cameras record "
			r"on\.".format(CLOCK, re.escape(str(tmp_path / "rec" / "audio"))), text), text
		# The disk is back. A RECORDER that hangs is still said; one that wrote on has new audio at the next look
		os.rename(tmp_path / "gone", tmp_path / "rec")
		if not hangs:
			time.sleep(0.5) # the stand-in writes every 0.1 s
		d.WatchAudio(s, now=113.0)
		if hangs:
			assert audio_step(d)["text"] == text and d.Status()["audio"]["still"] == text
		else:
			assert audio_step(d)["state"] == "done" and d.Status()["audio"]["still"] is None
			assert re.fullmatch(r"RECORDER USGH writes audio again, after 13 s in which campy saw none \(from {}\)".format(
				CLOCK), audio_step(d)["text"]), audio_step(d)["text"]
	finally:
		if (tmp_path / "gone").exists():
			os.rename(tmp_path / "gone", tmp_path / "rec")
		os.kill(pid, signal.SIGCONT)
		d.After(s, 0)
	assert "; campy saw it write no audio for " in audio_step(d)["text"] and problems == [text]


def looks(d, s, written, first=100):
	# WatchAudio once a second from now = first on, Written giving each of these in turn: the Audio step's state after each
	states = []
	for k, value in enumerate(written):
		d.avisoft.Written = lambda value=value: value
		d.WatchAudio(s, now=float(first + k))
		states.append(audio_step(d)["state"])
	return states


@pytest.mark.parametrize("written", [
	[("wav", 1000), None, None, None, ("wav", 5000), ("wav", 6000)], # away for 3 s, and RECORDER wrote on
	[None, None, None, ("wav", 1000), ("wav", 2000), ("wav", 3000)], # only just started: no file to be found yet
	[("wav", 1000), None, None, ("wav", 900), ("wav", 1900), None, None, None, ("wav", 2900)], # back, and away again
	], ids=["away for a moment", "no file yet", "away twice"])
def test_a_folder_away_for_less_than_still_s_is_not_said(tmp_path, home, written):
	d, s, problems = the_devices(tmp_path, still_s=4)
	d.Before(s)
	assert set(looks(d, s, written)) == {"done"} and problems == [] and d.audio_stills == []
	d.After(s, 0)
	assert audio_step(d)["state"] == "done" and "no audio" not in audio_step(d)["text"]


def test_a_disk_back_without_recorders_last_writes_is_no_new_audio(tmp_path, home):
	# The file is shorter than it was, and RECORDER still hangs: that was "writes audio again"
	d, s, problems = the_devices(tmp_path, still_s=3)
	d.Before(s)
	assert looks(d, s, [("wav", 5000), None, None, None, ("wav", 3000), ("wav", 3000), ("wav", 4000)]) == \
		["done"] * 3 + ["failed"] * 3 + ["done"] # and what it adds to the shorter file is new
	assert len(problems) == 1 and [(seconds, seen) for _, seconds, seen in d.audio_stills] == [(6.0, False)]
	d.After(s, 0)


@pytest.mark.parametrize("ring", [True, False])
def test_a_recorder_that_writes_nothing_while_it_runs_is_said(tmp_path, home, ring):
	# Running, but writing nothing for avisoft.still_s: with the ring buffer on, its pointer stands still; without
	# it, the .wav files don't grow. Said until it writes again (ring on, here), or to the end (ring off)
	# still_s 3 s: the stand-in writes every 0.1 s, so only the hang file holds it up that long, even on a busy CI runner
	d, s, problems = the_devices(tmp_path, name="hangs.ini", ring=ring, still_s=3)
	d.Before(s)
	# Not by its first look alone: while the ring buffer fills for the first time (1 s, here), each write covers the old
	# pointer with samples before the new one is written, and a look in between goes by the .wav files
	source = "ring" if ring else "wav"
	assert watch_until(d, s, 10, lambda: d.audio_written is not None and d.audio_written[0][0] == source), (d.audio_written,
		d.steps)
	hang = tmp_path / "rec" / "audio" / "hang"
	hang.write_text("") # the stand-in writes nothing while it is there
	assert watch_until(d, s, 10, lambda: audio_step(d)["state"] == "failed"), d.steps
	text = audio_step(d)["text"]
	assert re.fullmatch(r"RECORDER USGH has written no audio since {} \({}\), though it still runs: it may hang\. The "
		r"cameras record on\.".format(CLOCK, "its ring buffer's pointer stands still" if ring else
		r"its \.wav files don't grow"), text), text
	assert d.avisoft.Running() and problems == [text] and d.Status()["audio"]["still"] == text
	if ring:
		hang.unlink()
		assert watch_until(d, s, 10, lambda: audio_step(d)["state"] == "done"), d.steps
		again = audio_step(d)["text"]
		assert re.fullmatch(r"RECORDER USGH writes audio again, after \d+ s with none \(from {}\)".format(CLOCK), again), \
			again
		assert d.Status()["audio"]["still"] is None and d.Status()["audio"]["still_over"] == again
	d.After(s, 0)
	step = audio_step(d)
	# Closed by campy as ever; the step keeps what happened: done once it wrote again, red when it never did
	assert step["state"] == ("done" if ring else "failed")
	assert re.fullmatch(r"RECORDER USGH closed [0-9.]+ s after it was asked to{}; it wrote no audio for \d+ s during the "
		r"recording, from {}".format("; its ring buffer's ring.wav removed" if ring else "", CLOCK),
		step["text"]), step["text"]
	assert problems == [text]


@pytest.mark.parametrize("config", [RATED, INI], ids=["mended", "nothing says its rate"])
def test_a_recorder_that_crashes_leaves_files_that_open_or_says_what_to_do(tmp_path, home, config):
	# Ended from Task Manager, or crashed, in the middle of the recording: its .wav file has no header. The page says so
	# with RECORDER's end, whichever way it went; before, it said nothing of the file
	d, s, problems = the_devices(tmp_path)
	(tmp_path / "lab416.ini").write_bytes(config.encode())
	d.Before(s)
	d.avisoft.proc.kill()
	d.avisoft.proc.wait(10)
	d.Watch(s)
	assert d.audio == "ended" and len(problems) == 2 and problems[0] == audio_step(d)["text"], problems
	name = os.path.join("ch1", "campylab416_00001.wav")
	if config == RATED:
		opens(tmp_path / "rec" / "audio" / name)
		assert problems[1] == ("RECORDER USGH's audio: RECORDER hadn't finished {} (25 kHz, as campylab416.ini says): no program "
			"could open it, so campy put back the header it lacked. The last moments of the sound may be missing.".format(name))
	else:
		assert problems[1].startswith("RECORDER USGH's audio: {} can't be opened as it is: ".format(name))
		assert problems[1].endswith("and the sample rate RECORDER recorded at).")
	d.After(s, 0)
	assert len(problems) == 2


def test_the_still_watch_can_be_turned_off(tmp_path, home):
	d, s, problems = the_devices(tmp_path, name="hangs.ini", still_s=0)
	d.Before(s)
	(tmp_path / "rec" / "audio" / "hang").write_text("")
	watch_until(d, s, 3, lambda: False)
	assert audio_step(d)["state"] == "done" and d.audio_written is None and problems == []
	d.After(s, 0)


def test_the_ring_buffers_pointer_is_read_without_numpy(tmp_path):
	from fake_recorder.ringwav import RingWriter
	path = tmp_path / "ring.wav"
	assert avisoft.RingWritten(str(path)) is None # not there
	ring = RingWriter(str(path), 25000, 2, 100) # 400 bytes round
	assert avisoft.RingWritten(str(path)) == 0
	ring.Write(b"\x01\x00" * 2 * 60)
	assert avisoft.RingWritten(str(path)) == 240
	ring.Write(b"\x01\x00" * 2 * 60) # round once: every lap counted
	assert avisoft.RingWritten(str(path)) == 480
	path.write_bytes(path.read_bytes().replace(b"RING", b"JUNK"))
	assert avisoft.RingWritten(str(path)) is None


def test_the_panels_checks_block_or_warn(tmp_path, home):
	d, _, _ = the_devices(tmp_path, exe=str(tmp_path / "nowhere.exe"))
	assert [level for level, text, _ in d.Checks() if "RECORDER" in text] == ["block"]
	d, _, _ = the_devices(tmp_path, exe=str(tmp_path / "nowhere.exe"), required=False)
	assert [level for level, text, _ in d.Checks() if "RECORDER" in text] == ["warn"]


def test_a_required_part_that_fails_ends_what_the_devices_started(tmp_path, home, monkeypatch):
	# campy-live required and not starting stopped the session without ending what Devices.Before started (SpikeGLX's
	# run, and now RECORDER): Devices.After is called, as for a Ctrl-C before the recording
	config, clips = emu_session(tmp_path, home, 2, live={"model": "none", "required": True})
	calls = []
	fake = types.SimpleNamespace(Before=lambda s: calls.append("before"), After=lambda s, code: calls.append(("after", code)),
		Status=lambda: None)
	monkeypatch.setattr(session, "CheckLiveEnv", lambda python, env=None: {})
	monkeypatch.setattr(session, "LiveEnvProblem", lambda python, found, model: None)
	monkeypatch.setattr(session.Session, "StartLive", lambda self, part, wait=False: False)
	s = session.Session(session.Config(str(config), []), lock=False, devices=fake)
	assert s.Steps() == 1
	assert calls == ["before", ("after", 1)]
	assert "No recording: campy-live did not start" in " ".join(text for _, text in s.problems)


def start_with_a_gone_view(tmp_path, home, monkeypatch, waits_for):
	"""
	The panel's start (Panel.Record, in this process) with the stand-in SpikeGLX and RECORDER, then a stand-in campy-live
	or campy-box, then a view whose python is gone: (the panel, that python, the start itself as a function).
	"""
	from test_stop_while_starting import a_panel # here, not at the top: it imports this module
	p, go = a_panel(tmp_path, monkeypatch, waits_for, devices=True)
	gone = str(tmp_path / "gone-env" / "bin" / "python")
	view = "view: true\n"
	if waits_for == "live":
		view = "view: {{python: {}}}\n".format(json.dumps(gone))
	else: # campy-live's environment, registered once and removed since: it draws the view (Session.ViewPython)
		(home / ".campy").mkdir(exist_ok=True)
		(home / ".campy" / "envs.json").write_text(json.dumps({"live": {"python": gone}}))
	config = (tmp_path / "c.yaml").read_text()
	assert config.count("view: false\n") == 1
	(tmp_path / "c.yaml").write_text(config.replace("view: false\n", view))
	go.write_text("") # campy-live or campy-box gets ready at once

	def Start():
		p.wanted = {}
		try:
			p.Record()
		finally:
			if getattr(p, "ephys", None) is not None:
				p.ephys.Shutdown()
			if p.devices.avisoft.Running(): # before the fix
				p.devices.avisoft.Stop()
	return p, gone, Start


@pytest.mark.parametrize("waits_for", ["live", "box"])
def test_a_view_whose_python_is_gone_is_a_failed_start_that_ends_what_it_had_started(tmp_path, home, monkeypatch,
		waits_for):
	# An error no step of the start expects, after SpikeGLX's run and RECORDER have started. Before, it came out of
	# Session.Run: RECORDER and SpikeGLX's run went on with nothing to stop them, and so did campy-live or campy-box, and
	# the panel, which catches only SessionError, ended with a traceback. Found by the red team's lifecycle pass
	p, gone, Start = start_with_a_gone_view(tmp_path, home, monkeypatch, waits_for)
	Start() # and the panel lives on
	last = p.last
	assert last["state"] == "failed" and "acquire" not in last["parts"]
	[said] = [problem["text"] for problem in last["problems"]]
	log = os.path.join(last["folder"], "logs", session.ERROR_LOG)
	assert said.startswith("No recording: the start failed (FileNotFoundError: ") and said.endswith("starting "
		"campy-live-view with {}). What it had started is stopped. The whole error, for whoever looks into it: {}".format(
		gone, log)), said
	assert {step["name"]: step for step in p.devices.steps}["Start"].items() >= {"state": "failed", "text": said}.items()
	with open(log, encoding="utf-8") as f:
		kept = f.read()
	assert "Traceback (most recent call last)" in kept and "in StartView" in kept, kept
	part = last["live"][0] if waits_for == "live" else last["parts"]["box"]
	assert part["state"] == "ended" and part["exit_code"] == 0 # at its stop file
	assert json.loads((tmp_path / "sglx.json").read_text())["running"] is False
	assert not p.devices.avisoft.Running() and p.devices.audio == "stopped"
	assert audio_step(p.devices)["state"] == "done" and audio_step(p.devices)["text"].startswith("RECORDER USGH closed ")
	assert avisoft.Recorded(last["folder"])["end"].startswith("closed ")
	assert [a for a in alerts_in(last["folder"]) if a.get("event") == "problem"] == [] # campy ended them
	assert p.session is None and p.Stop(1) == "Nothing is recording."


def test_a_part_that_wont_end_after_a_failed_start_leaves_none_of_the_others_running(tmp_path, home, monkeypatch):
	# campy-live's stop file can't be written (a full disk, say), then SpikeGLX's SDK fails as its run is stopped, which
	# Devices.After doesn't expect either, and RECORDER comes after it there
	p, gone, Start = start_with_a_gone_view(tmp_path, home, monkeypatch, "live")

	def refused(*args, **kwargs):
		raise OSError(28, "No space left on device")

	def broken():
		raise ValueError("the SDK's answer makes no sense")
	monkeypatch.setattr(session.stopfile, "Write", refused)
	monkeypatch.setattr(p.devices.sglx, "Stop", broken)
	Start()
	last = p.last
	assert last["state"] == "failed" and last["live"][0]["state"] == "ended", last["live"]
	assert not p.devices.avisoft.Running() and avisoft.Recorded(last["folder"])["end"].startswith("closed ")
	said = last["problems"][0]["text"] # the first: the panel's page shows no other after a start that recorded nothing
	assert said.startswith("No recording: the start failed (FileNotFoundError: ") and gone in said
	# campy-live, whose stop file failed, was ended all the same: only what may still be running is named
	assert "). Not all that it had started is stopped. This may still be running: SpikeGLX (its run didn't stop: ValueError: " \
		"the SDK's answer makes no sense). Check it before the next start. The whole error" in said, said
	with open(os.path.join(last["folder"], "logs", session.ERROR_LOG), encoding="utf-8") as f:
		kept = f.read()
	assert "No space left on device" in kept and "the SDK's answer makes no sense" in kept


# A campy-acquire that records until its stop file is there
UNTIL_STOPPED = """
import os, sys, time
stop, t0 = sys.argv[sys.argv.index('--stopFile') + 1], time.monotonic()
while not os.path.exists(stop) and time.monotonic() - t0 < 60:
	time.sleep(0.05)
os._exit(0)
"""


def a_session_with_devices(tmp_path, monkeypatch, video=True, name="lab416.ini"):
	"""
	campy-session with the stand-in SpikeGLX and RECORDER (name: what it does), in this process, and UNTIL_STOPPED as
	campy-acquire. Video off: with a Pico that answers nothing here (Running: the test's), and no campy-acquire.
	(the session, its devices, what SpikeGLX says of itself, as a function).
	"""
	ini, state = tmp_path / name, tmp_path / "sglx.json"
	ini.write_bytes(INI.encode())
	state.write_text(json.dumps({"preroll_s": 3.5})) # its first samples there at once: its start waits for none
	monkeypatch.setenv("FAKE_SGLX_STATE", str(state))
	config = session.Config(str(write_config(tmp_path / "c.yaml", {"numCams": 1, "cameraMake": "emu",
		"videoFolder": str(tmp_path / "rec"), "frameRate": 20, "recTimeInSec": 60, "preflight": "off",
		"liveFeedName": "x"}, view=False, post={"remux": False, "export": False}, avisoft={"config": str(ini),
		"exe": FAKE, "start_timeout_s": 10}, spikeglx={"sdk": os.path.join(REPO, "tests", "fake_sglx"),
		"start_timeout_s": 20})), [])
	monkeypatch.setattr(session, "ACQUIRE", UNTIL_STOPPED)
	monkeypatch.setattr(session, "Alert", lambda *a, **k: None)
	d = devices.Devices(config, say=lambda text: None)
	d.avisoft.popen, d.avisoft.close, d.avisoft.dialogs = popen_fake, close_fake, lambda pid, hidden=False: []
	if not video:
		config.video = False
		d.pico = types.SimpleNamespace(section={"gate_check": False, "port": "", "last_gate_s": 1}, Status=lambda: None,
			Running=lambda: None, CopyLog=lambda folder: True)
	return session.Session(config, lock=False, devices=d), d, lambda: json.loads(state.read_text())


@pytest.mark.parametrize("video, when", [(True, "RECORDER starts"), (False, "RECORDER starts"),
	(False, "the Pico waits")])
def test_an_error_before_the_recording_runs_stops_spikeglx_and_recorder(tmp_path, home, monkeypatch, video, when):
	# RECORDER starts: it runs, and campy hasn't seen it record yet (Devices.audio says nothing), so Devices.StopAudio
	# passed it over. The Pico waits: video off, SpikeGLX and RECORDER ready, and the Pico not started from the page yet
	s, d, sglx = a_session_with_devices(tmp_path, monkeypatch, video)

	def broken(*args, **kwargs):
		raise ValueError("no such window")
	if when == "RECORDER starts":
		d.avisoft.dialogs = broken
	else:
		d.Watch = broken
	try:
		assert s.Run() == 1
		assert not d.avisoft.Running() and "startRun" in sglx()["calls"] and sglx()["running"] is False
	finally:
		if d.avisoft.Running(): # before the fix
			d.avisoft.Stop()
	assert s.state == "failed" and s.acquire is None and s.device_watch is None
	[said] = [text for _, text in s.problems]
	assert said.startswith("No recording: the start failed (ValueError: no such window). What it had started is stopped.")
	assert avisoft.Recorded(s.folder)["end"].startswith("closed ")
	assert {step["name"]: step["state"] for step in d.steps}["Audio"] == "done"
	with open(os.path.join(s.folder, "launcher.json")) as f:
		assert json.load(f)["state"] == "failed"
	if not video: # session.json is campy-session's own, and so is how the recording ended
		assert s.no_video_end == {"clean": False, "why": said} and post.CleanStop(s.folder) == (False, said)
		with open(os.path.join(s.folder, "session.json")) as f:
			record = json.load(f)
		assert record["status"] == "failed" and record["end"]["error"] == said and record["end"]["exitCode"] == 1
	if when == "the Pico waits": # its start was sent, so its end is: critical, not a recording that ended well
		note = alerts_in(s.folder)[-1]
		assert note["severity"] == "critical" and "the start failed (ValueError: no such window). What it had started is " \
			"stopped." in note["text"], note


@pytest.mark.parametrize("video", [True, False])
@pytest.mark.parametrize("what", ["SpikeGLX's run doesn't stop", "SpikeGLX's start breaks off", "the gate check breaks off",
	"RECORDER doesn't close"])
def test_a_failed_start_says_what_may_still_be_running_in_the_one_problem_the_page_shows(tmp_path, home, monkeypatch,
		what, video):
	# Before, it said that all was stopped before that was known, and a SpikeGLXError as its run is stopped (SpikeGLX not
	# answering, here) only turned its step red (Devices.StopSpikeGLX). The panel's page shows only the first problem
	s, d, sglx = a_session_with_devices(tmp_path, monkeypatch, video)
	started = []

	def broken(*args, **kwargs):
		if d.avisoft.proc is not None:
			started.append(d.avisoft.proc)
		if what == "SpikeGLX's run doesn't stop":
			(tmp_path / "sglx.json").write_text(json.dumps(dict(sglx(), open=False)))
		raise ValueError("no such window")

	def Start(*args):
		start(*args)
		broken()
	start = d.sglx.Start
	if what == "SpikeGLX's start breaks off":
		d.sglx.Start = Start
		left = r"SpikeGLX \(its run was just being started\)"
	elif what == "the gate check breaks off":
		pico = {"section": {"gate_check": True, "port": "", "last_gate_s": 1}, "Blink": broken}
		d.pico = types.SimpleNamespace(Status=lambda: None, Running=lambda: None, CopyLog=lambda folder: True, **pico)
		left = r"the Pico \(its gate check was running\)"
	else:
		d.avisoft.dialogs = broken
		left = r"SpikeGLX \(its run didn't stop: SpikeGLX doesn't answer on .+ \(connection refused\)\. Is it open, .+\?\)"
	if what == "RECORDER doesn't close":
		left = r"RECORDER \(it hasn't closed\)"

		def Stop(*args, **kwargs): # as when it outlives its kill: Avisoft.Stop lets go of it either way
			d.avisoft.proc = None
			return "killed"
		monkeypatch.setattr(d.avisoft, "Stop", Stop)
	try:
		assert s.Run() == 1 and s.state == "failed"
		with open(os.path.join(s.folder, "launcher.json")) as f:
			said = json.load(f)["problems"][0]["text"]
		assert re.fullmatch(r"No recording: the start failed \(ValueError: no such window\)\. Not all that it had started is "
			r"stopped\. This may still be running: {}\. Check it before the next start\. The whole error, for whoever looks into "
			r"it: .+\.log".format(left), said), said
		if not video:
			assert s.no_video_end == {"clean": False, "why": said}
			with open(os.path.join(s.folder, "session.json")) as f:
				assert json.load(f)["end"]["error"] == said
	finally:
		for proc in started:
			if proc.poll() is None:
				proc.kill()
				proc.wait(10)


def test_a_recorder_that_closed_as_its_start_broke_off_has_its_end_said_and_written(tmp_path, home, monkeypatch):
	# RECORDER crashes as campy looks at it, and the look fails: nothing left to close, but its end is known
	s, d, sglx = a_session_with_devices(tmp_path, monkeypatch, name="crashes.ini")

	def broken(*args, **kwargs):
		with open(os.path.join(s.folder, "audio", "crash"), "w"):
			pass
		assert d.avisoft.proc.wait(10) == 4
		raise ValueError("no such window")
	d.avisoft.dialogs = broken
	assert s.Run() == 1 and s.state == "failed" and sglx()["running"] is False
	first, second = [text for _, text in s.problems]
	assert first.startswith("No recording: the start failed (ValueError: no such window). ")
	assert second.startswith("RECORDER USGH it had closed by itself during the recording (exit code 4)")
	assert audio_step(d)["state"] == "failed" and d.avisoft.proc is None
	assert avisoft.Recorded(s.folder)["end"] == "it had closed by itself during the recording (exit code 4)"


@pytest.mark.parametrize("when", ["campy-acquire runs", "campy-acquire has just started", "the Pico runs",
	"the Pico's start gives no answer"])
def test_an_error_once_the_recording_runs_leaves_it_running(tmp_path, home, monkeypatch, when):
	# campy-acquire (with video off, the Pico's session) runs: an error in campy-session comes out as it did, and stops
	# nothing: the cameras (the animal's LEDs) go on, and SpikeGLX and RECORDER record beside them
	s, d, sglx = a_session_with_devices(tmp_path, monkeypatch, when.startswith("campy-acquire"))

	def broken(*args, **kwargs):
		raise ValueError("a mistake in campy-session")
	real, acquire = session.Part.Start, []

	def Start(part):
		acquire.append(real(part))
		if when == "campy-acquire has just started": # and campy-session doesn't have it in its parts yet
			broken()
		return part
	monkeypatch.setattr(session.Part, "Start", Start)
	if when == "campy-acquire runs":
		monkeypatch.setattr(s, "Watch", broken)
	elif not when.startswith("campy-acquire"):

		def Watch(session_):
			if when == "the Pico runs":
				d.pico_started = time.time()
			d.pico.Running = lambda: {"alive": True}
			broken()
		d.Watch = Watch
	try:
		with pytest.raises(ValueError, match="a mistake in campy-session"):
			s.Run()
		assert d.avisoft.Running() and sglx()["running"] is True and s.problems == []
		assert len(acquire) == when.startswith("campy-acquire")
		assert all(part.Running() for part in acquire) and not os.path.exists(s.stopFile)
	finally:
		d.avisoft.Stop()
		open(s.stopFile, "w").close()
		for part in acquire:
			assert part.process.wait(30) == 0


# ------------------------------------------------------------------ whole recordings (campy-session run)

def a_program(tmp_path):
	# The stand-in as a program of its own, as RECORDER's rec_usgh.exe is
	exe = tmp_path / "rec_usgh"
	exe.write_text("#!{}\nimport runpy, sys\nsys.argv[0] = {!r}\nrunpy.run_path({!r}, run_name='__main__')\n".format(
		sys.executable, FAKE, FAKE))
	exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
	return str(exe)


@POSIX
def test_a_recording_with_audio(tmp_path, home):
	config, clips = emu_session(tmp_path, home, 3)
	(tmp_path / "lab416.ini").write_text("")
	with open(config, "a") as f:
		f.write("avisoft: {{config: {}, exe: {}}}\n".format(json.dumps(str(tmp_path / "lab416.ini")),
			json.dumps(a_program(tmp_path))))
	proc, lines = start(tmp_path, home, config)
	proc.wait(timeout=120)
	out = "".join(lines)
	assert proc.returncode == 0, out
	folder = the_folder(clips)
	assert (folder / "Camera0" / "emuclip.mp4").exists()
	wav = folder / "audio" / "ch1" / "campylab416_00001.wav"
	assert frames_in(wav) >= 3 * 25000 # from before the cameras' first frame to after their last
	record = json.loads((folder / "audio" / "avisoft.json").read_text())
	assert record["started"] < record["stopped"] and record["end"].startswith("closed ")
	assert "Audio: recording into {}".format(folder / "audio") in out and "Audio: RECORDER USGH closed" in out
	# No trigger with a sync line here (emulated cameras): the audio step says so
	steps = json.loads((folder / "logs" / "post.json").read_text())["steps"]
	assert steps["audio"]["state"] == "skipped" and "no sync.json" in steps["audio"]["message"]


@POSIX
def test_a_recording_whose_recorder_closes_says_it_at_once_and_records_on(tmp_path, home):
	# RECORDER closing just after its start: said while the cameras record (before, only after their last frame), and
	# sent as an alert by the devices' watch (alerts-devices.log in the recording); the cameras record to the end
	config, clips = emu_session(tmp_path, home, 4)
	(tmp_path / "crashes.ini").write_text("")
	with open(config, "a") as f:
		f.write("avisoft: {{config: {}, exe: {}}}\n".format(json.dumps(str(tmp_path / "crashes.ini")),
			json.dumps(a_program(tmp_path))))
	proc, lines = start(tmp_path, home, config)
	# Not before campy has seen its audio, or the start fails; the cameras start only after this line
	assert wait_for(lines, "Audio: recording into"), "".join(lines)
	(the_folder(clips) / "audio" / "crash").write_text("")
	proc.wait(timeout=120)
	out = "".join(lines)
	assert proc.returncode == 0, out
	said = out.index("Audio: RECORDER USGH closed by itself")
	assert said < out.index("campy-acquire ended: every camera recorded to the end."), out
	assert "(exit code 4): no audio from then on. The cameras record on." in out[said:]
	folder = the_folder(clips)
	alerts = [json.loads(line) for line in (folder / "alerts-devices.log").read_text().splitlines()]
	ended = [a for a in alerts if a.get("key") == "avisoft/ended" and a.get("text")]
	assert [a["severity"] for a in ended] == ["critical"], alerts
	assert ended[0]["text"].startswith("RECORDER USGH closed by itself")
	record = json.loads((folder / "audio" / "avisoft.json").read_text())
	assert record["end"] == "it had closed by itself during the recording (exit code 4)"


def keeper_said(folder):
	# Waits until RECORDER's keeper has written RECORDER's end. Its log says so: on Windows, an avisoft.json being read
	# can't be replaced
	log, t0 = os.path.join(folder, "logs", recorderkeep.LOG), time.monotonic()
	said = ""
	while "RECORDER USGH: " not in said:
		assert time.monotonic() - t0 < 30, said or "the keeper said nothing"
		time.sleep(0.05)
		if os.path.exists(log):
			with open(log, encoding="utf-8") as f:
				said = f.read()


@POSIX
@pytest.mark.parametrize("cameras_end", ["by themselves", "from a panel opened again"])
def test_campy_session_killed_as_it_records_recorder_is_closed_after_the_cameras_not_before(tmp_path, home, monkeypatch,
		cameras_end):
	# Before, campy-acquire (apart from campy-session) recorded to its end, and nothing closed RECORDER: it recorded on
	# into the finished recording and held the UltraSoundGate, and avisoft.json never got an end. RECORDER's keeper closes
	# it now (campy/recorderkeep.py; tests/test_recorderkeep.py), also when the page of a panel opened again stops the
	# recording left running (panel.StopOrphan)
	import psutil
	config, clips = emu_session(tmp_path, home, 4 if cameras_end == "by themselves" else 60)
	(tmp_path / "lab416.ini").write_text("")
	with open(config, "a") as f:
		f.write("avisoft: {{config: {}, exe: {}, stop_timeout_s: 3}}\n".format(json.dumps(str(tmp_path / "lab416.ini")),
			json.dumps(a_program(tmp_path))))
	proc, lines = start(tmp_path, home, config)
	left = []
	try:
		assert wait_for(lines, r"Audio: recording into"), "".join(lines)
		folder = the_folder(clips)
		left.append(psutil.Process(json.loads((folder / "audio" / "avisoft.json").read_text())["pid"]))
		t0 = time.monotonic()
		while not (list(folder.glob("*/hosttimes.npy")) and session.AnyFrames(str(folder))): # the cameras record
			assert proc.poll() is None and time.monotonic() - t0 < 60, "".join(lines)
			time.sleep(0.05)
		left.append(psutil.Process(json.loads((folder / "launcher.json").read_text())["parts"]["acquire"]["pid"]))
		recorder, acquire = left
		proc.kill()
		proc.wait(30)
		if cameras_end != "by themselves":
			monkeypatch.setattr(panel, "Say", lambda text: None)
			assert panel.Panel.StopOrphan(None) is None
		looks = 0
		while recorderkeep.Runs(acquire):
			# The cameras first in each look: RECORDER is closed a second after they have ended
			assert recorderkeep.Runs(recorder) or not recorderkeep.Runs(acquire), "RECORDER closed while the cameras record"
			assert time.monotonic() - t0 < 90, "campy-acquire didn't end"
			looks += 1
			time.sleep(0.1)
		assert looks > 5 or cameras_end != "by themselves" # killed well before the cameras' end
		t0 = time.monotonic()
		while recorderkeep.Runs(recorder):
			assert time.monotonic() - t0 < 15, "RECORDER still records into {}, {:.0f} s after the cameras ended".format(
				folder / "audio", time.monotonic() - t0)
			time.sleep(0.1)
		keeper_said(folder)
		record = avisoft.Recorded(str(folder))
		assert re.fullmatch(r"closed [0-9.]+ s after it was asked to; asked by RECORDER's keeper, as campy-session was gone",
			record["end"]), record["end"]
		assert (folder / "Camera0" / "emuclip.mp4").exists()
		if cameras_end == "by themselves": # past the cameras' last frame
			assert frames_in(folder / "audio" / "ch1" / "campylab416_00001.wav") >= 4 * 25000
	finally:
		for p in left:
			try:
				p.kill()
			except psutil.Error:
				pass
		if proc.poll() is None:
			proc.kill()


@POSIX
def test_no_recording_when_recorder_doesnt_start(tmp_path, home):
	config, clips = emu_session(tmp_path, home, 2)
	(tmp_path / "silent.ini").write_text("")
	with open(config, "a") as f:
		f.write("avisoft: {{config: {}, exe: {}, start_timeout_s: 1.5}}\n".format(json.dumps(str(tmp_path / "silent.ini")),
			json.dumps(a_program(tmp_path))))
	proc, lines = start(tmp_path, home, config)
	proc.wait(timeout=120)
	out = "".join(lines)
	assert proc.returncode == 1, out
	assert "RECORDER USGH didn't start: RECORDER USGH wrote no growing .wav file" in out
	folder = the_folder(clips)
	assert not (folder / "Camera0").exists()
	# The folder as campy-session left it (its launcher.json, logs and RECORDER's settings): said to hold nothing
	# recorded, why included, so the panel neither copies it nor says it "didn't end cleanly" (2026-12-17)
	why = post.NothingRecorded(str(folder))
	assert why.startswith("nothing was recorded: campy-acquire never started (RECORDER USGH didn't start: "), why
	assert post.CleanStop(str(folder)) == (False, why)


# A stand-in for campy-live and campy-box, the programs campy-session waits for after RECORDER has started and before
# campy-acquire (Session.StartLive, StartBox), run in the recording's folder. mode "after RECORDER": ready (its
# --ready-file) only once campy-session has said RECORDER's end, in avisoft.json and as the devices' watch's alert, so
# both came while campy-session waited for it; exit code 9 if they don't within 30 s. "ready": ready at once. "fails":
# exit code 9 at once. Then it ends at its --stop-file
STAND_IN = """
import json, os, sys, time
args = sys.argv[1:]
ready, stop = args[args.index('--ready-file') + 1], args[args.index('--stop-file') + 1]
mode, t0 = {mode!r}, time.monotonic()

def said():
	try:
		with open(os.path.join('audio', 'avisoft.json')) as f:
			end = json.load(f).get('end') or ''
		with open('alerts-devices.log') as f:
			keys = [json.loads(line).get('key') for line in f if line.strip()]
	except (OSError, ValueError):
		return False
	return 'closed by itself' in end and 'avisoft/ended' in keys

while mode == 'fails' or mode == 'after RECORDER' and not said():
	if mode == 'fails' or time.monotonic() - t0 > 30:
		sys.exit(9)
	time.sleep(0.05)
open(ready, 'w').close()
while not os.path.exists(stop) and time.monotonic() - t0 < 120:
	time.sleep(0.05)
"""


def a_session_with_recorder(tmp_path, monkeypatch, name, waits_for, mode, view=False):
	"""
	campy-session's own start (Session.Run), in this process: the stand-in RECORDER (name: what it does), then the
	stand-in campy-live or campy-box (waits_for, in STAND_IN's mode), then a campy-acquire that ends at once, exit code 0.
	"""
	ini = tmp_path / name
	ini.write_bytes(INI.encode())
	sections = {"view": view, "post": {"remux": False, "export": False},
		"avisoft": {"config": str(ini), "exe": FAKE, "start_timeout_s": 10}}
	if waits_for == "live":
		sections["live"] = {"model": "none", "python": sys.executable, "required": True, "watch": False}
		monkeypatch.setattr(session, "CheckLiveEnv", lambda python, env=None: {})
		monkeypatch.setattr(session, "LiveEnvProblem", lambda python, found, model: None)
	else:
		task = tmp_path / "task.yaml"
		task.write_text(BOX_TASK.replace("TRIALS", "2"))
		sections["box"] = {"task": str(task)}
	config = session.Config(str(write_config(tmp_path / "c.yaml", {"numCams": 1, "cameraMake": "emu",
		"videoFolder": str(tmp_path / "rec"), "frameRate": 20, "recTimeInSec": 60, "preflight": "off",
		"liveFeedName": "x"}, **sections)), [])
	real = session.Part.__init__

	def Part(part, name, command, *args, **kwargs):
		if name == waits_for: # [python, "-m", "campy.live" or "campy.box", its options...]
			command = [sys.executable, "-c", STAND_IN.format(mode=mode)] + list(command[command.index("-m") + 2:])
		real(part, name, command, *args, **kwargs)
	monkeypatch.setattr(session.Part, "__init__", Part)
	monkeypatch.setattr(session, "ACQUIRE", "import os; os._exit(0)")
	monkeypatch.setattr(session, "Alert", lambda *a, **k: None)
	d = devices.Devices(config, say=lambda text: None)
	d.avisoft.popen, d.avisoft.close, d.avisoft.dialogs = popen_fake, close_fake, lambda pid, hidden=False: []
	return session.Session(config, lock=False, devices=d), d


def alerts_in(folder):
	path = os.path.join(folder, "alerts-devices.log")
	if not os.path.exists(path):
		return []
	with open(path, encoding="utf-8") as f:
		return [json.loads(line) for line in f if line.strip()]


@pytest.mark.parametrize("waits_for", ["live", "box"])
def test_recorder_closing_while_campy_session_waits_for_campy_live_or_campy_box_is_said_at_once(tmp_path, home,
		monkeypatch, waits_for):
	# campy-session's real start path: RECORDER shows a dialog, then closes by itself (crashes.ini, once campy has read
	# the dialog), while campy-session waits for a campy-live (or campy-box) that is slow to get ready. The stand-in
	# gets ready only once campy-session has said it, the Audio step and the devices' watch's alert, so both come while
	# it waits, dialog included. Before, campy-session looked at RECORDER only once campy-acquire ran: the stand-in
	# never got ready (exit code 9), and with live.required (box.required) nothing recorded
	s, d = a_session_with_recorder(tmp_path, monkeypatch, "crashes.ini", waits_for, "after RECORDER")
	shown = "RECORDER USGH USB Interface Error"

	def dialogs(pid, hidden=False):
		# Once RECORDER records (a dialog as it starts is a start that failed: Avisoft.Start), it shows its dialog, and
		# closes once campy has read it: campy reads dialogs only while RECORDER runs
		if d.audio != "recording":
			return []
		with open(os.path.join(s.folder, "audio", "crash"), "w"):
			pass
		return [shown]
	d.avisoft.dialogs = dialogs
	assert s.Run() == 0, s.problems
	waited = s.parts[waits_for]
	assert waited.code == 0 # ready, then ended at its stop file
	text = audio_step(d)["text"]
	assert re.fullmatch(r"RECORDER USGH closed by itself before the cameras started, at {} \(exit code 4\); it had shown "
		r"a dialog: {}: no audio from then on\. The cameras start all the same\.".format(CLOCK, shown), text), text
	assert audio_step(d)["state"] == "failed" and text in [t for _, t in s.problems]
	ended = [a for a in alerts_in(s.folder) if a.get("key") == "avisoft/ended" and a.get("text")]
	assert [a["severity"] for a in ended] == ["critical"], alerts_in(s.folder)
	assert ended[0]["text"].startswith("RECORDER USGH closed by itself before the cameras started") and shown in \
		ended[0]["text"]
	assert not d.avisoft.Running() and s.device_watch is None


# A campy-acquire that records until its stop file is there (exit code 0), or the test's hub file (3: cameras lost)
UNTIL_IT_ENDS = """
import os, sys, time
args, t0 = sys.argv, time.monotonic()
stop, hub = args[args.index('--stopFile') + 1], os.path.join(args[args.index('--sessionPath') + 1], 'hub')
while time.monotonic() - t0 < 60:
	if os.path.exists(hub):
		os._exit(3)
	if os.path.exists(stop):
		os._exit(0)
	time.sleep(0.02)
os._exit(9)
"""


def a_recording_with_a_pico(tmp_path, monkeypatch, name):
	"""
	campy-session's run (Session.Run), in this process, with UNTIL_IT_ENDS as campy-acquire, the stand-in SpikeGLX and
	RECORDER (name: what it does), and a Pico whose session runs: (the session, its devices, the Pico's status.json, as a
	dict the test changes).
	"""
	ini = tmp_path / name
	ini.write_bytes(INI.encode())
	(tmp_path / "sglx.json").write_text(json.dumps({"preroll_s": 3.5})) # its first samples there at once
	monkeypatch.setenv("FAKE_SGLX_STATE", str(tmp_path / "sglx.json"))
	config = session.Config(str(write_config(tmp_path / "c.yaml", {"numCams": 1, "cameraMake": "emu",
		"videoFolder": str(tmp_path / "rec"), "frameRate": 20, "recTimeInSec": 60, "preflight": "off",
		"liveFeedName": "x"}, view=False, post={"remux": False, "export": False}, avisoft={"config": str(ini),
		"exe": FAKE, "start_timeout_s": 10}, spikeglx={"sdk": os.path.join(REPO, "tests", "fake_sglx"),
		"start_timeout_s": 20})), [])
	monkeypatch.setattr(session, "ACQUIRE", UNTIL_IT_ENDS)
	monkeypatch.setattr(session, "Alert", lambda *a, **k: None)
	d = devices.Devices(config, say=lambda text: None)
	d.avisoft.popen, d.avisoft.close, d.avisoft.dialogs = popen_fake, close_fake, lambda pid, hidden=False: []
	status = {"state": "running", "alive": True, "mode": "bouts", "session_s": 5, "bouts": 2, "started": time.time()}

	def Stop(now):
		status.update(state="done", alive=False, end_requested=True)
		return True, "stopped"
	d.pico = types.SimpleNamespace(section={"gate_check": False, "port": "", "last_gate_s": 1}, Stop=Stop,
		Status=lambda: dict(status), Running=lambda: status if status["alive"] else None, CopyLog=lambda folder: True)
	return session.Session(config, lock=False, devices=d), d, status


def problems_sent(folder):
	return sorted((a["key"], a["severity"]) for a in alerts_in(folder) if a.get("event") == "problem")


@pytest.mark.parametrize("last_look", ["after RECORDER closed", "before"])
def test_recorder_closing_as_the_cameras_end_is_sent_as_an_alert(tmp_path, home, monkeypatch, last_look):
	# A USB hub shared by the UltraSoundGate, the Pico and the cameras resets: all three end within campy-session's last
	# moments. The devices' watch looks every 2 s, and campy-session halted it as soon as campy-acquire had ended: a
	# RECORDER found closed since its last look was said on the page, and sent no alert (last_look: after RECORDER
	# closed). One that closed after campy-session's own last look (every 0.2 s) was found only as it was stopped, and
	# sent none either (before). On a clock that stands still, so that the watch never comes to its next look. Found by
	# the red team's lifecycle pass
	s, d, pico = a_recording_with_a_pico(tmp_path, monkeypatch, "crashes.ini")
	real, looks = s.Watch, []

	def Watch():
		looks.append(1)
		if len(looks) > 1:
			return # campy-acquire has ended: campy-session finds it as it next checks
		d.pico_started = pico["started"]
		s.device_watch.clock = lambda: 100.0
		real() # they all run
		assert d.audio == "recording" and problems_sent(s.folder) == []
		with open(os.path.join(s.folder, "audio", "crash"), "w"):
			pass
		assert d.avisoft.proc.wait(10) == 4
		pico.update(state="failed", alive=False, error="the board's USB port is gone")
		if last_look == "after RECORDER closed":
			real()
			assert d.audio == "ended" and problems_sent(s.folder) == []
		with open(os.path.join(s.folder, "hub"), "w"):
			pass
		assert s.parts["acquire"].process.wait(30) == 3
	monkeypatch.setattr(s, "Watch", Watch)
	assert s.Run() == 3
	assert problems_sent(s.folder) == [("avisoft/ended", "critical"), ("pico/ended", "critical")], alerts_in(s.folder)
	[text] = [a["text"] for a in alerts_in(s.folder) if a.get("event") == "problem" and a["key"] == "avisoft/ended"]
	assert re.fullmatch(r"RECORDER USGH closed by itself 0:\d\d into the recording, at {} \(exit code 4\): no audio from "
		r"then on\. {}".format(CLOCK, r"The cameras record on\." if last_look == "after RECORDER closed" else
		r"The cameras ended at the same moment\."), text), text
	assert audio_step(d)["state"] == "failed" and audio_step(d)["text"] == text
	assert len([t for _, t in s.problems if "RECORDER" in t]) == 1 # said once


@pytest.mark.parametrize("how", ["the plan's end", "the page's Stop"])
def test_devices_that_end_with_the_recording_are_no_alert(tmp_path, home, monkeypatch, how):
	# The devices' watch looks once more as campy-acquire has ended, before campy stops SpikeGLX's run and RECORDER
	s, d, pico = a_recording_with_a_pico(tmp_path, monkeypatch, "lab416.ini")
	real, looks = s.Watch, []

	def Watch():
		looks.append(1)
		if len(looks) == 1:
			d.pico_started = pico["started"]
			real()
			if how == "the page's Stop":
				d.Ask("stop", "now")
			else:
				pico.update(state="done", alive=False)
				s.RequestStop(1) # campy-acquire's own end
		real()
	monkeypatch.setattr(s, "Watch", Watch)
	last = []
	from campy import devicewatch
	check = devicewatch.DeviceWatch.Check

	def Check(watch, now=None, force=False):
		if force:
			last.append((d.avisoft.Running(), d.sglx.Status()["running"], pico["state"]))
		check(watch, now, force)
	monkeypatch.setattr(devicewatch.DeviceWatch, "Check", Check)
	assert s.Run() == 0
	assert last == [(True, True, "done")] and s.problems == []
	assert problems_sent(s.folder) == [], alerts_in(s.folder)
	assert not d.avisoft.Running() and json.loads((tmp_path / "sglx.json").read_text())["running"] is False
	assert {step["name"]: step["state"] for step in d.steps}["Audio"] == "done"


@pytest.mark.parametrize("answers", [True, False])
def test_the_last_look_at_the_devices_waits_for_no_spikeglx_that_doesnt_answer(tmp_path, home, monkeypatch, answers):
	# One that doesn't answer can take seconds to say so, and was asked less than 2 s ago: the recording's end goes on
	s, d, pico = a_recording_with_a_pico(tmp_path, monkeypatch, "lab416.ini")
	real, look, asked, during = d.sglx.Status, s.LastDeviceCheck, [], []

	def Status():
		asked.append(1)
		return real()
	d.sglx.Status = Status

	def Look():
		before = len(asked)
		look()
		during.append(len(asked) - before)
	monkeypatch.setattr(s, "LastDeviceCheck", Look)

	def Watch():
		s.RequestStop(1)
		assert s.parts["acquire"].process.wait(30) == 0
		if not answers:
			state = json.loads((tmp_path / "sglx.json").read_text())
			(tmp_path / "sglx.json").write_text(json.dumps(dict(state, open=False)))
		d.cached_at = 0.0
		assert d.Status()["spikeglx"]["answers"] is answers
	monkeypatch.setattr(s, "Watch", Watch)
	# On a busy computer too, what was just read is recent. Not longer than a CI runner has been up: cached_at 0, read
	# again, would count as recent there
	monkeypatch.setattr(devices, "STATUS_EVERY_S", 60.0)
	assert s.Run() == 0
	assert during == [int(answers)] and problems_sent(s.folder) == []


def test_a_last_look_at_the_devices_that_fails_leaves_the_recordings_end_as_it_is(tmp_path, home, monkeypatch, capsys):
	s, d, pico = a_recording_with_a_pico(tmp_path, monkeypatch, "crashes.ini")

	def Watch():
		with open(os.path.join(s.folder, "audio", "crash"), "w"):
			pass
		assert d.avisoft.proc.wait(10) == 4 # so that the last look finds it closed
		s.RequestStop(1)
		assert s.parts["acquire"].process.wait(30) == 0
	monkeypatch.setattr(s, "Watch", Watch)

	def full(*args, **kwargs):
		raise OSError(28, "No space left on device")
	monkeypatch.setattr(d, "WatchAudio", full)
	assert s.Run() == 0 and s.state == "done"
	assert "The devices' last check failed ([Errno 28] No space left on device)" in capsys.readouterr().out
	assert json.loads((tmp_path / "sglx.json").read_text())["running"] is False and s.device_watch is None
	assert audio_step(d)["state"] == "failed" and "the audio ends before the cameras" in audio_step(d)["text"]


@pytest.mark.parametrize("how", ["campy-live fails", "campy-box fails", "Ctrl-C"])
def test_the_devices_watch_from_before_campy_live_ends_with_a_start_that_stops(tmp_path, home, monkeypatch, how):
	# The devices' watch starts once the devices have (Devices.Before), so that it watches them while campy-session
	# waits for campy-live and campy-box. A start that stops there (a required campy-live or campy-box that doesn't
	# start, a Ctrl-C) halts it before the devices are stopped (Devices.After: campy closing RECORDER is no alert), then
	# ends it
	waits_for = "box" if how == "campy-box fails" else "live"
	s, d = a_session_with_recorder(tmp_path, monkeypatch, "lab416.ini", waits_for, "ready" if how == "Ctrl-C" else
		"fails", view=how == "Ctrl-C")
	monkeypatch.setattr(s, "StartView", lambda: s.Press(signal.SIGINT, None)) # the press as the view starts
	halted, after = [], d.After

	def After(session_, code):
		halted.append(session_.device_watch is not None and session_.device_watch.halted)
		after(session_, code)
	d.After = After
	assert s.Run() == 1
	assert halted == [True] and s.device_watch is None
	assert not d.avisoft.Running() and audio_step(d)["state"] == "done"
	assert [a for a in alerts_in(s.folder) if a.get("event") == "problem"] == []
	said = " ".join(text for _, text in s.problems)
	assert ("No recording" if how != "Ctrl-C" else "Stopped (Ctrl-C) before the recording started") in said, said


def a_recording_that_waits(tmp_path, monkeypatch):
	# As above, with a campy-acquire that records until a file named end is there
	s, d = a_session_with_recorder(tmp_path, monkeypatch, "windowed.ini", "live", "ready")
	monkeypatch.setattr(session, "ACQUIRE", "import os, time\nt0 = time.monotonic()\nwhile not os.path.exists({!r}) and "
		"time.monotonic() - t0 < 120:\n\ttime.sleep(0.05)\n".format(str(tmp_path / "end")))
	return s, d


@pytest.mark.parametrize("error", [session.SessionError, RuntimeError])
def test_an_error_in_the_recordings_own_code_leaves_recorder_to_its_keeper(tmp_path, home, monkeypatch, error):
	# campy-session's loop ends with an error while campy-acquire records on. A SessionError leaves the panel open, so
	# its process doesn't end; Session.Run lets go of the keeper either way
	s, d = a_recording_that_waits(tmp_path, monkeypatch)
	told, tell = [], recorderkeep.Keeper.Tell

	def Watch():
		raise error("in the recording's loop")
	monkeypatch.setattr(s, "Watch", Watch)
	monkeypatch.setattr(recorderkeep.Keeper, "Tell", lambda self, **line: told.append(line) or tell(self, **line))
	try:
		with pytest.raises(error, match="in the recording's loop"):
			s.Run()
		acquire = s.parts["acquire"].process
		assert told[-2:] == [{"recorder": d.avisoft.proc.pid}, {"until": acquire.pid}] # and never that it was done
		time.sleep(2 * recorderkeep.PULSE_S) # longer than the keeper takes once the cameras have ended
		assert acquire.poll() is None and d.avisoft.Running() and avisoft.Recorded(s.folder)["stopped"] is None
		(tmp_path / "end").touch()
		assert acquire.wait(30) == 0 and d.avisoft.proc.wait(30) == 0
		keeper_said(s.folder)
		assert "; asked by RECORDER's keeper, as campy-session was gone" in avisoft.Recorded(s.folder)["end"]
	finally:
		for part in s.parts.values(): # the stand-in campy-live, which campy-session would have stopped, too
			if part.process is not None:
				part.process.kill()
				part.process.wait(30)
		if d.avisoft.Running():
			d.avisoft.proc.kill()


def test_a_recording_whose_keeper_is_killed_ends_normally(tmp_path, home, monkeypatch):
	s, d = a_recording_that_waits(tmp_path, monkeypatch)
	watch, killed = s.Watch, []

	def Watch():
		if not killed:
			killed.append(d.keeper.process)
			killed[0].kill()
			killed[0].wait(30)
			(tmp_path / "end").touch()
		watch()
	monkeypatch.setattr(s, "Watch", Watch)
	assert s.Run() == 0, s.problems
	said = [text for _, text in s.problems]
	assert len(said) == 1 and said[0].startswith("RECORDER's keeper has ended (") and killed, said
	assert audio_step(d)["state"] == "done" and not d.avisoft.Running() and d.keeper.process is None
	end = avisoft.Recorded(s.folder)["end"]
	assert end.startswith("closed ") and "keeper" not in end


# ------------------------------------------------------------------ campy-session post's audio step

class Log:
	def __init__(self):
		self.lines = []

	def Say(self, text):
		self.lines.append(text)


def a_recording(tmp_path, channels=("sync",), sync_channel=1, own_folder=True):
	folder = tmp_path / "2026-12-10_14-37-34"
	audio = folder / "audio"
	(audio / "ch{}".format(sync_channel) if own_folder else audio).mkdir(parents=True)
	wav = (audio / "ch{}".format(sync_channel) if own_folder else audio) / "audio_00001.wav"
	n = wav_with_sync(wav, SYNC, list(channels))
	(audio / "avisoft.json").write_text(json.dumps({"sync_channel": sync_channel}))
	(folder / "sync.json").write_text(json.dumps(dict(SYNC, pin=7)))
	(folder / "alignment.json").write_text(json.dumps({"cameras": {"Camera0": {"last_trigger": 100.0},
		"Camera1": {"last_trigger": 99.0}}}))
	return folder, wav, n


def test_the_audio_step_puts_every_frame_on_the_audios_clock(tmp_path):
	folder, wav, n = a_recording(tmp_path)
	log = Log()
	state, text = post.StepAudio(str(folder), {}, log)
	assert state == "done", text
	matched = json.loads(open(str(wav)[:-4] + "_syncmatch.json").read())
	assert abs(matched["drift_ppm"] - 100) < 1 # the made-up recorder's clock runs 100 ppm fast
	assert text == ("{}: {} of {} pulses matched, {:+.1f} ppm, residuals {:.1f} us at most (100 frames on the audio's "
		"clock in each _frames.csv)".format(os.path.join("audio", "ch1", "audio_00001.wav"), n, n, matched["drift_ppm"],
		matched["residual_us_max"]))
	with open(str(wav)[:-4] + "_frames.csv") as f:
		rows = list(csv.DictReader(f))
	assert len(rows) == 100 # alignment.json's last trigger
	assert abs(float(rows[10]["recorder_s"]) - (2.0 + 1.0001 * 0.105)) < 1 / 25000 # frame 10: trigger 11, at 105 ms
	assert any("matched to the board's plan" in line for line in log.lines)


def test_the_audio_step_matches_a_file_from_7_hours_into_a_recording(tmp_path):
	# RECORDER splits a long recording into files. The ones that start over 6 hours in were matched for their first minutes
	# only, or not at all: the sync line was planned no further
	folder, first, _ = a_recording(tmp_path)
	late = first.with_name("audio_00008.wav")
	up, down = (e / 1e6 - 7 * 3600 for e in syncmatch.SyncEdges(SYNC, (7 * 3600 + 600) * 1e6))
	level = np.zeros(600 * 2000, "<i2")
	for a, b in zip(np.ceil(up[up > 0] * 2000).astype(int), np.ceil(down[up > 0] * 2000).astype(int)):
		level[a:b] = 1
	with wave.open(str(late), "wb") as w:
		w.setparams((1, 2, 2000, 0, "NONE", None))
		w.writeframes(level.tobytes())
	state, text = post.StepAudio(str(folder), {}, Log())
	n = int((up > 0).sum())
	assert state == "done" and "audio_00008.wav: {0} of {0} pulses matched".format(n) in text, text
	with open(str(late)[:-4] + "_syncmatch.csv") as f:
		pulses = [int(r["pulse"]) for r in csv.DictReader(f)]
	assert pulses == list(range(int((up <= 0).sum()), len(up)))


def killed_recording(tmp_path):
	# a_recording as a killed RECORDER left it, in two channels: no header on either file, the configuration beside them
	folder, wav, n = a_recording(tmp_path)
	audio = folder / "audio"
	for path in (wav, audio / "ch2" / "audio_00001.wav"):
		unfinished(path, wav.read_bytes()[44:])
	(audio / "campylab416.ini").write_bytes(RATED.encode())
	(audio / "avisoft.json").write_text(json.dumps({"sync_channel": 1, "config": "campylab416.ini", "stopped": 1.7e9}))
	return folder, wav, n


def test_the_audio_step_matches_a_mended_file_as_it_does_a_whole_one(tmp_path):
	folder, wav, n = a_recording(tmp_path / "whole")
	state, whole = post.StepAudio(str(folder), {}, Log())
	results = {end: open(str(wav)[:-4] + end).read() for end in ("_frames.csv", "_syncmatch.csv")}
	assert state == "done" and "{0} of {0} pulses matched".format(n) in whole
	# Before, campy-syncmatch refused it: not a WAV file this can read (file does not start with RIFF id)
	folder, killed_wav, _ = killed_recording(tmp_path / "killed")
	state, text = post.StepAudio(str(folder), {}, Log())
	names = [os.path.join(ch, "audio_00001.wav") for ch in ("ch1", "ch2")]
	assert (state, text) == ("done", "{}; RECORDER hadn't finished {} (25 kHz, as campylab416.ini says) and {} (25 kHz, as "
		"campylab416.ini says): no program could open them, so campy put back the header each lacked. The last moments of the "
		"sound may be missing".format(whole, *names))
	assert {end: open(str(killed_wav)[:-4] + end).read() for end in results} == results
	assert killed_wav.read_bytes() == wav.read_bytes() and killed_wav.stat().st_mtime == 1.7e9
	record = avisoft.Recorded(str(folder))
	assert [m["file"] for m in record["mended"]] == names and record["stopped"] == 1.7e9
	assert post.StepAudio(str(folder), {}, Log()) == ("done", whole) # a second time: nothing to mend, nothing said of it
	assert avisoft.Recorded(str(folder)) == record


def test_the_audio_step_mends_without_a_sync_line_and_fails_on_a_file_it_cant(tmp_path):
	folder, wav, _ = killed_recording(tmp_path / "a")
	os.remove(folder / "sync.json")
	state, text = post.StepAudio(str(folder), {}, Log())
	assert state == "skipped" and text.startswith("no sync.json: ") and "; RECORDER hadn't finished " in text
	assert wav.read_bytes()[:4] == b"RIFF"
	# Nothing says the rate: said once, not again as campy-syncmatch's refusal of the same file
	folder, wav, _ = killed_recording(tmp_path / "b")
	os.remove(folder / "audio" / "campylab416.ini")
	state, text = post.StepAudio(str(folder), {}, Log())
	assert state == "failed" and text.count("nothing beside it says its sample rate") == 2 and "WAV file" not in text, text
	assert text.startswith(os.path.join("ch1", "audio_00001.wav") + " can't be opened as it is: ")
	assert wav.read_bytes()[:44] == bytes(44) and len(avisoft.Recorded(str(folder))["not_mended"]) == 2
	os.remove(folder / "sync.json")
	assert post.StepAudio(str(folder), {}, Log())[0] == "failed" # no pulses to match, but files nobody can open


def test_the_audio_step_reads_a_file_with_every_channel(tmp_path):
	# One .wav file with two channels, the sync line on channel 2's digital input (avisoft.sync_channel: 2)
	folder, _, n = a_recording(tmp_path, channels=("high", "sync"), sync_channel=2, own_folder=False)
	state, text = post.StepAudio(str(folder), {}, Log())
	assert state == "done" and "{} of {} pulses matched".format(n, n) in text, text


def test_the_audio_step_skips_or_fails_with_its_reason(tmp_path):
	assert post.StepAudio(str(tmp_path), {}, Log()) == ("skipped", "no audio in this recording")
	folder, _, _ = a_recording(tmp_path / "a")
	assert post.StepAudio(str(folder), {"audio": False}, Log()) == ("skipped", "audio is off")
	os.remove(folder / "sync.json")
	state, text = post.StepAudio(str(folder), {}, Log())
	assert state == "skipped" and text.startswith("no sync.json: the trigger had no sync line (syncPin)")
	# The sync line not wired to the UltraSoundGate's digital input: bit 0 reads 1 throughout
	folder, _, _ = a_recording(tmp_path / "b", channels=("high",))
	state, text = post.StepAudio(str(folder), {}, Log())
	assert state == "failed" and "has no whole pulse (it is 1 throughout)" in text and "unwired" in text
	assert "audio" in post.STEPS and post.STEPS.index("audio") > post.STEPS.index("align") # it reads alignment.json


def test_a_device_that_refuses_ends_the_session_cleanly_when_run_as_a_module(tmp_path, home):
	# python -m campy.session ran it as __main__ while campy/devices.py imported campy.session: two copies of the module,
	# so a device's SessionError (RECORDER's refusal on the camera PC, 10 December) wasn't caught by Steps and campy-session
	# crashed with a traceback instead of saying "no recording"
	ini = tmp_path / "lab416.ini"
	ini.write_text("")
	config = write_config(tmp_path / "c.yaml", {"numCams": 1, "cameraMake": "emu", "videoFolder": str(tmp_path / "v")},
		avisoft={"config": str(ini), "exe": str(tmp_path / "no-recorder.exe")}, view=False)
	env = dict(os.environ, PYTHONPATH=REPO, HOME=str(home), USERPROFILE=str(home))
	out = subprocess.run([sys.executable, "-m", "campy.session", "run", str(config)], capture_output=True, text=True,
		env=env, cwd=str(tmp_path), timeout=120)
	said = out.stdout + out.stderr
	assert out.returncode == 1, said
	assert "Traceback" not in said and "RECORDER USGH didn't start: RECORDER USGH isn't at" in said
