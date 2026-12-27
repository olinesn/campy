"""
RECORDER's keeper (campy/recorderkeep.py): campy-session gone while it records, however it went, RECORDER is closed once
the cameras have ended, its end written, and an alert sent (two when RECORDER didn't close as asked). The keeper is a real process here, as are the stand-in
RECORDER (tests/fake_recorder) and the stand-in cameras (CAMERAS, which end when a test says): what is tested is which
process outlives which. In most tests this one is campy-session, and letting go of the keeper's pipe is its end; in the
last ones a program of its own is, and is killed. Whole recordings: tests/test_avisoft.py.
"""

import json, os, re, subprocess, sys, threading, time, types

import psutil
import pytest

from campy import avisoft, devices, recorderkeep, session
from test_avisoft import FAKE, INI, WINDOWS, close_fake, popen_fake, recorder, the_devices
from test_devices import chronic_config, rig, sglx_state # noqa: F401 (rig, sglx_state: fixtures)
from test_notify import Service
from test_session import POSIX, REPO, home, wait_for, write_config # noqa: F401 (home: a fixture)

HANG_S = 40 # nothing here takes this long: a wait that does has failed

# The cameras (campy-acquire), or the Pico's session: runs until the file it is given first is there
CAMERAS = "import os, sys, time\nt0 = time.monotonic()\n" \
	"while not os.path.exists(sys.argv[1]) and time.monotonic() - t0 < 120:\n\ttime.sleep(0.05)\n"


# The alert as campy-session goes, and the time in the second one
GONE = ":red_circle: campy-session is gone in the middle of the recording 2026-12-26_20-15-00: it was killed or closed, or it " \
	"ended with an error. The cameras record on to their end, and so does the audio. Once they have ended, RECORDER is " \
	"closed. If it closes before that, or has to be killed, another alert says so; if it hangs, none does."
AT = r"\w{3} \d{1,2}:\d\d [AP]M"


def until(done, seconds=HANG_S):
	t0 = time.monotonic()
	while not done():
		if time.monotonic() - t0 > seconds:
			return False
		time.sleep(0.05)
	return True


def ended(pid):
	return not any(recorderkeep.Runs(p) for p in recorderkeep.Opened(pid))


@pytest.fixture
def started(monkeypatch):
	"""Each process a test starts (Popen, or its id), the keepers too: ended with the test, whatever failed."""
	found, start = [], recorderkeep.Keeper.Start

	def Start(self, *args, **kwargs):
		start(self, *args, **kwargs)
		if self.process is not None:
			found.append(self.process)
	monkeypatch.setattr(recorderkeep.Keeper, "Start", Start)
	yield found
	for p in found:
		try:
			psutil.Process(p if isinstance(p, int) else p.pid).kill()
		except psutil.Error:
			pass
		if not isinstance(p, int):
			p.wait(10)


@pytest.fixture
def alerts(tmp_path, monkeypatch):
	"""The alerts sent, to a stand-in for Slack on this computer: the keeper inherits the file that names it."""
	service = Service()
	path = tmp_path / "alerts.yaml"
	path.write_text(json.dumps({"slack": {"token": "xoxb-test", "user": "U1", "api": service.url + "/api/"}}))
	path.chmod(0o600)
	monkeypatch.setenv("CAMPY_ALERTS_FILE", str(path))
	yield service
	service.server.shutdown()


class Recording:
	"""campy-session's part, played by the test: the real Avisoft with the stand-in RECORDER, the keeper told as
	campy/devices.py tells it, and stand-in cameras."""

	def __init__(self, tmp_path, started, name="windowed.ini", video=True, alerts=True, **given):
		self.folder, self.started, self.said = tmp_path / "2026-12-26_20-15-00", started, []
		(self.folder / "logs").mkdir(parents=True)
		self.end = tmp_path / "end" # there: the cameras end
		self.a = recorder(tmp_path, name=name, **given)
		self.keeper = recorderkeep.Keeper()
		self.told = dict(recording=str(self.folder), section=self.a.section, alerts=alerts, video=video,
			recorder_args=["/DIR={}".format(self.folder / "audio")], until_args=["--sessionPath", str(self.folder)])

	def Start(self, named=True, cameras=True):
		self.keeper.Start(sys.executable, self.said.append, **self.told)
		self.keeper_process = self.keeper.process
		self.a.Start(str(self.folder))
		self.recorder = self.a.proc
		self.started.append(self.recorder)
		if named:
			self.keeper.Tell(recorder=self.recorder.pid)
		self.cameras = self.Cameras() if cameras else None
		if named and cameras:
			self.keeper.Tell(until=self.cameras.pid)
		return self

	def Cameras(self):
		p = subprocess.Popen([sys.executable, "-c", CAMERAS, str(self.end), "--sessionPath", str(self.folder)])
		self.started.append(p)
		return p

	def Gone(self):
		self.keeper.LetGo() # as the system closes campy-session's end of the pipe

	def Log(self):
		path = self.folder / "logs" / recorderkeep.LOG
		return path.read_text(encoding="utf-8") if path.exists() else ""

	def Record(self):
		return avisoft.Recorded(str(self.folder))


# ------------------------------------------------------------------ what the keeper does once campy-session is gone

def test_recorder_records_on_while_the_cameras_do_and_is_closed_after_them(tmp_path, started, alerts):
	r = Recording(tmp_path, started, ring=True).Start()
	if not WINDOWS: # a session of its own: no Ctrl-C or hang-up of campy-session's terminal reaches it
		assert os.getsid(r.keeper_process.pid) == r.keeper_process.pid
	r.Gone()
	assert until(lambda: alerts.Texts()), r.Log() # sent as campy-session goes, not as the cameras end
	size = sum(avisoft.Wavs(str(r.folder / "audio")).values())
	time.sleep(2 * recorderkeep.PULSE_S) # longer than the keeper takes to close RECORDER once the cameras have ended
	assert r.recorder.poll() is None and r.cameras.poll() is None and r.Record()["stopped"] is None
	assert sum(avisoft.Wavs(str(r.folder / "audio")).values()) > size # and it still records
	r.end.touch()
	assert r.cameras.wait(HANG_S) == 0
	at = time.time()
	assert r.recorder.wait(HANG_S) == 0 # it was asked to close, and finished its files
	assert r.keeper_process.wait(HANG_S) == 0
	record = r.Record()
	assert re.fullmatch(r"closed [0-9.]+ s after it was asked to; asked by RECORDER's keeper, as campy-session was gone; its "
		r"ring buffer's ring\.wav removed", record["end"]), record["end"]
	assert record["started"] and list(record["files"]) and not (r.folder / "audio" / "ring.wav").exists()
	assert record["stopped"] - at > 0.8 * recorderkeep.PULSE_S # the trigger's last sync pulse is in the audio
	assert alerts.Texts() == [GONE] # RECORDER closed as asked: no second one
	assert "RECORDER USGH: closed " in r.Log() and r.said == []


def test_a_recording_that_ends_normally_leaves_the_keeper_nothing_to_do(tmp_path, started, alerts):
	r = Recording(tmp_path, started).Start()
	r.a.Stop()
	r.keeper.Done()
	assert r.keeper_process.wait(HANG_S) == 0
	assert r.Log() == "" and alerts.requests == [] and "keeper" not in r.Record()["end"] and r.said == []
	assert r.cameras.poll() is None


@pytest.mark.parametrize("cameras", [True, False], ids=["the cameras killed too", "before the cameras"])
def test_with_no_cameras_recording_recorder_is_closed_at_once_and_the_alert_comes_after(tmp_path, started, alerts, cameras):
	r = Recording(tmp_path, started).Start(cameras=cameras)
	if cameras:
		r.cameras.kill()
		r.cameras.wait(HANG_S)
	r.Gone()
	assert r.recorder.wait(HANG_S) == 0 and r.keeper_process.wait(HANG_S) == 0
	record = r.Record()
	assert record["end"].endswith("; asked by RECORDER's keeper, as campy-session was gone"), record["end"]
	text, = alerts.Texts()
	assert text.endswith("Nothing else was recording. RECORDER USGH: {}.".format(record["end"])), text
	assert alerts.times[0] >= record["stopped"] # RECORDER first: the alert never holds up its closing


def test_programs_campy_session_was_starting_as_it_was_killed_are_found_by_their_command_lines(tmp_path, started, alerts):
	# Killed after it started RECORDER, or campy-acquire, and before it could tell the keeper which process it is. The
	# second camera process starts from the first, as the Pico's session does from chronic_control.py's start
	r = Recording(tmp_path, started).Start(named=False)
	r.Gone()
	assert until(lambda: "Alert: " in r.Log()), r.Log()
	r.end = tmp_path / "end of the second"
	second = r.Cameras()
	(tmp_path / "end").touch()
	assert r.cameras.wait(HANG_S) == 0
	time.sleep(2 * recorderkeep.PULSE_S)
	assert r.recorder.poll() is None and second.poll() is None
	r.end.touch()
	assert second.wait(HANG_S) == 0 and r.recorder.wait(HANG_S) == 0
	assert r.keeper_process.wait(HANG_S) == 0 and "asked by RECORDER's keeper" in r.Record()["end"]
	assert len(alerts.Texts()) == 1


def test_campy_session_killed_while_it_closes_recorder(tmp_path, started, alerts):
	# RECORDER, asked by campy-session, hadn't closed yet: asked again, waited for, killed after stop_timeout_s, as ever
	r = Recording(tmp_path, started, name="stubbornwindowed.ini", stop_timeout_s=1).Start(cameras=False)
	r.a.close(r.recorder) if not WINDOWS else avisoft.AskToClose(r.recorder.pid)
	r.Gone()
	r.recorder.wait(HANG_S)
	assert r.keeper_process.wait(HANG_S) == 0
	end = r.Record()["end"]
	assert end.startswith(KILLED), end
	text, = alerts.Texts() # the one alert says how it ended: no second one
	assert text.endswith("Nothing else was recording. RECORDER USGH: {}.".format(end)), text


# How its end begins: what campy could do about its .wav files may follow (avisoft.Avisoft.Ended)
KILLED = "killed: it didn't close within 1 s (avisoft.stop_timeout_s), so its last .wav file may lack its end; asked by " \
	"RECORDER's keeper, as campy-session was gone"


def test_recorder_that_has_to_be_killed_after_the_cameras_brings_a_second_alert(tmp_path, started, alerts):
	r = Recording(tmp_path, started, name="stubbornwindowed.ini", stop_timeout_s=1).Start()
	r.Gone()
	assert until(lambda: alerts.Texts()), r.Log()
	r.end.touch()
	r.recorder.wait(HANG_S)
	assert r.keeper_process.wait(HANG_S) == 0
	end = r.Record()["end"]
	assert end.startswith(KILLED), end
	first, second = alerts.Texts()
	assert first == GONE
	assert re.fullmatch(r":red_circle: RECORDER USGH had to be killed at {} in the recording 2026-12-26_20-15-00, after "
		r"campy-session had gone: {}\. The cameras had ended\.".format(AT, re.escape(end)), second), second
	assert alerts.times[1] >= r.Record()["stopped"] # RECORDER first: the alert never holds up its closing


def test_campy_session_killed_just_after_it_closed_recorder_changes_nothing(tmp_path, started, alerts):
	r = Recording(tmp_path, started).Start()
	r.a.Stop()
	record = r.Record()
	r.Gone()
	assert r.keeper_process.wait(HANG_S) == 0
	assert r.Record() == record and r.Log() == "" and alerts.requests == []


def test_recorder_closing_by_itself_after_campy_session_is_gone_is_written_down_and_alerted(tmp_path, started, alerts):
	r = Recording(tmp_path, started, name="crashes.ini").Start()
	r.Gone()
	assert until(lambda: "Alert: " in r.Log()), r.Log() # at once: the first may still be on its way as the second comes
	(r.folder / "audio" / "crash").touch()
	assert r.recorder.wait(HANG_S) == 4 and r.keeper_process.wait(HANG_S) == 0
	assert r.cameras.poll() is None # both written and alerted at once, not after the cameras
	end = "it had closed by itself during the recording (exit code unknown); noted by RECORDER's keeper, as campy-session " \
		"was gone"
	assert r.Record()["end"] == end
	first, second = alerts.Texts()
	assert first == GONE
	assert re.fullmatch(r":red_circle: RECORDER USGH closed by itself at {} in the recording 2026-12-26_20-15-00, after "
		r"campy-session had gone: {}\. The cameras record on, without audio\.".format(AT, re.escape(end)), second), second


def test_no_alert_goes_out_with_alerts_false(tmp_path, started, alerts):
	r = Recording(tmp_path, started, alerts=False).Start(cameras=False)
	r.Gone()
	assert r.recorder.wait(HANG_S) == 0 and r.keeper_process.wait(HANG_S) == 0
	assert "Alert: campy-session is gone" in r.Log() and alerts.requests == []


def test_nor_does_the_second_with_alerts_false(tmp_path, started, alerts):
	r = Recording(tmp_path, started, name="crashes.ini", alerts=False).Start()
	r.Gone()
	assert until(lambda: "Alert: campy-session is gone" in r.Log()), r.Log()
	(r.folder / "audio" / "crash").touch()
	assert r.recorder.wait(HANG_S) == 4 and r.keeper_process.wait(HANG_S) == 0
	assert "Alert: RECORDER USGH closed by itself at " in r.Log() and alerts.requests == []


@pytest.mark.parametrize("refused", [False, True], ids=["outlives its kill", "can't be killed"])
def test_a_recorder_still_there_after_its_kill_is_written_down(tmp_path, monkeypatch, refused):
	# In this process, on a clock of its own: 30 s for RECORDER to close, then 10 s for its kill, pass at once
	now = [0.0]
	monkeypatch.setattr(recorderkeep, "time", types.SimpleNamespace(monotonic=lambda: now[0],
		sleep=lambda s: now.__setitem__(0, now[0] + s)))

	def kill():
		if refused:
			raise psutil.AccessDenied()
	stuck = types.SimpleNamespace(pid=2 ** 30, is_running=lambda: True, status=lambda: "running", kill=kill,
		terminate=lambda: None)
	r = Recording(tmp_path, [], alerts=False)
	(r.folder / "audio").mkdir()
	recorderkeep.Keep(dict(r.told, recorder=[stuck], until=[]))
	record = r.Record()
	assert record["stopped"] and re.search(r"still ha(sn't|dn't) ended .*may hold the UltraSoundGate and its files until|may "
		r"hold the UltraSoundGate and its files: until", record["end"]), record["end"]
	assert record["end"] in r.Log() and "keeper failed" not in r.Log()


# ------------------------------------------------------------------ the keeper never harms the recording

def test_a_keeper_that_cant_start_is_said_and_recorder_records(tmp_path):
	said = []
	k = recorderkeep.Keeper()
	k.Start(str(tmp_path / "no-python"), said.append, recording=str(tmp_path))
	assert len(said) == 1 and re.match(r"RECORDER's keeper didn't start \(.*The recording goes on\.$", said[0]), said
	k.Tell(recorder=1)
	k.Done()
	assert len(said) == 1


def test_a_keeper_that_is_killed_is_said_once(tmp_path, started, alerts):
	r = Recording(tmp_path, started).Start()
	r.keeper_process.kill()
	r.keeper_process.wait(HANG_S)
	for _ in range(3): # Windows may take one more line before it says so
		r.keeper.Tell(until=r.cameras.pid)
	r.a.Stop()
	r.keeper.Done()
	assert len(r.said) == 1 and r.said[0].startswith("RECORDER's keeper has ended ("), r.said
	assert r.Record()["end"].startswith("closed ") and "keeper" not in r.Record()["end"] and alerts.requests == []


# ------------------------------------------------------------------ what campy-session tells it (campy/devices.py)

def test_a_start_of_recorder_that_fails_leaves_no_keeper(tmp_path, home, started, alerts):
	d, s, problems = the_devices(tmp_path, name="silent.ini")
	with pytest.raises(session.SessionError, match="wrote no growing"):
		d.Before(s)
	keeper, = started
	assert keeper.wait(HANG_S) == 0 and d.keeper.process is None and problems == [] and alerts.requests == []
	assert d.avisoft.popen is popen_fake # as it was, for the next start


def test_recorder_closing_by_itself_while_campy_session_lives_ends_its_keeper(tmp_path, home, started, alerts):
	# campy-session says it and writes its end (Devices.WatchAudio): nothing is left for the keeper, whatever comes after
	d, s, problems = the_devices(tmp_path, name="crashes.ini")
	d.Before(s)
	(tmp_path / "rec" / "audio" / "crash").touch()
	assert d.avisoft.proc.wait(HANG_S) == 4
	d.WatchAudio(s)
	keeper, = started
	assert d.audio == "ended" and keeper.wait(HANG_S) == 0 and len(problems) == 1 and alerts.requests == []
	assert avisoft.Recorded(s.folder)["end"] == "it had closed by itself during the recording (exit code 4)"


@POSIX
def test_with_video_off_recorder_is_kept_open_for_the_picos_session(tmp_path, home, started, alerts, rig):
	# The real chronic_control.py, on the stand-in Pico: its session program is what the keeper is told to wait for, and
	# what it finds by its command line if campy-session is killed while it starts the Pico's session
	config, _ = chronic_config(tmp_path, home, rig, gate_check=False)
	(tmp_path / "lab416.ini").write_bytes(INI.encode())
	with open(config, "a") as f:
		f.write("avisoft: {{config: {}, exe: {}}}\n".format(json.dumps(str(tmp_path / "lab416.ini")), json.dumps(FAKE)))
	d = devices.Devices(session.Config(str(config), [], switches={"video": False}), say=lambda text: None)
	d.avisoft.popen, d.avisoft.close, d.avisoft.dialogs = popen_fake, close_fake, lambda pid, hidden=False: []
	problems = []
	s = types.SimpleNamespace(folder=str(tmp_path / "rec"), Problem=problems.append, state="recording")
	(tmp_path / "rec" / "logs").mkdir(parents=True)
	d.Plan(12)
	d.folder = s.folder
	told, tell = [], d.keeper.Tell
	d.keeper.Tell = lambda **line: told.append(line) or tell(**line)
	try:
		d.StartAudio(s)
		recorder, keeper = d.avisoft.proc, started[0]
		started.append(recorder)
		d.StartPico(s)
		pid = d.pico.Running()["pid"]
		assert told[-1] == {"until": pid}
		assert [p.pid for p in recorderkeep.Look(["--log-dir", d.PicoFolder()], 0)] == [pid]
		d.keeper.LetGo() # campy-session is killed
		assert until(lambda: alerts.Texts())
		time.sleep(2 * recorderkeep.PULSE_S)
		assert recorder.poll() is None and d.pico.Running() and problems == []
	finally:
		d.pico.Stop(now=True)
	assert recorder.wait(HANG_S) == 0 and keeper.wait(HANG_S) == 0 and not d.pico.Running()
	assert "asked by RECORDER's keeper" in avisoft.Recorded(s.folder)["end"]
	assert "The Pico's session goes on to its end, and so does the audio" in alerts.Texts()[0] and len(alerts.Texts()) == 1


# ------------------------------------------------------------------ campy-session killed: a program of its own

# campy-session as the panel runs it (Session.Run, with campy-acquire apart from its console), with the stand-in RECORDER
# and cameras. On Windows the stand-in RECORDER has no console, as RECORDER has none: closing campy-session's leaves it
PROGRAM = """
import json, subprocess, sys
from campy import devices, session
given = json.loads(sys.argv[1])

def popen(args, **kwargs):
	if sys.platform == "win32":
		kwargs["creationflags"] = subprocess.DETACHED_PROCESS
	p = subprocess.Popen([given["python"], given["fake"]] + args[1:], **kwargs)
	print("recorder", p.pid, flush=True)
	return p

if sys.platform == "win32":
	import ctypes
	from ctypes import wintypes
	window = ctypes.WinDLL("kernel32").GetConsoleWindow
	window.restype = wintypes.HWND
	print("console", window() or 0, flush=True)
session.ACQUIRE = given["cameras"]
config = session.Config(given["config"], [])
d = devices.Devices(config)
d.avisoft.popen, d.avisoft.running = popen, lambda exe: False
sys.exit(session.Session(config, lock=False, detached=True, devices=d).Run())
"""


class Program:
	def __init__(self, tmp_path, started, name, **given):
		(tmp_path / name).write_bytes(INI.encode())
		self.end, self.videos = tmp_path / "end", tmp_path / "videos"
		config = write_config(tmp_path / "c.yaml", {"numCams": 1, "cameraMake": "emu", "videoFolder": str(self.videos),
			"frameRate": 20, "recTimeInSec": 60, "preflight": "off", "displayFrameRate": 0, "keepAwake": False},
			view=False, avisoft=dict({"config": str(tmp_path / name), "exe": FAKE}, **given))
		# From a venv on Windows, python.exe starts another: the stand-in's own process is wanted, whose window is asked
		python = getattr(sys, "_base_executable", None) or sys.executable
		kwargs = {}
		if WINDOWS: # a console of its own, not shown
			kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
			kwargs["startupinfo"] = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW,
				wShowWindow=subprocess.SW_HIDE)
		self.process = subprocess.Popen([sys.executable, "-c", PROGRAM, json.dumps({"config": str(config), "fake": FAKE,
			"python": python if WINDOWS else sys.executable, "cameras": CAMERAS.replace("sys.argv[1]", repr(str(self.end)))})],
			stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, cwd=str(tmp_path),
			env=dict(os.environ, PYTHONPATH=REPO, PYTHONUNBUFFERED="1"), **kwargs)
		started.append(self.process)
		self.started, self.lines = started, []
		threading.Thread(target=lambda: self.lines.extend(self.process.stdout), daemon=True).start()
		self.recorder = self.Said("recorder")
		started.append(self.recorder)

	def Said(self, name):
		assert wait_for(self.lines, r"^{} \d+".format(name), HANG_S), "".join(self.lines)
		return next(int(line.split()[1]) for line in self.lines if re.match(r"{} \d+".format(name), line))

	def Folder(self):
		folder, = self.videos.iterdir()
		return folder

	def Cameras(self):
		"""campy-acquire's process id, once campy-session has started it."""
		def pid():
			try:
				with open(self.Folder() / "launcher.json", encoding="utf-8") as f:
					return json.load(f)["parts"]["acquire"]["pid"]
			except (OSError, ValueError, KeyError):
				return None
		assert until(pid), "".join(self.lines)
		self.started.append(pid())
		return pid()

	def CloseConsole(self):
		# As its close button: Windows then ends every program in the console
		_, _, user32, _ = avisoft._User32()
		assert user32.PostMessageW(self.Said("console"), avisoft.WM_CLOSE, 0, 0)


@pytest.mark.parametrize("how", ["killed", pytest.param("its console closed", marks=pytest.mark.skipif(not WINDOWS,
	reason="Windows' consoles; elsewhere a terminal's hang-up reaches neither the keeper nor campy-acquire, each in a "
	"session of its own"))])
def test_campy_session_gone_while_the_cameras_record_recorder_is_closed_after_them(tmp_path, home, started, alerts, how):
	# On Windows: TerminateProcess, or campy-session's console closed; RECORDER has a real window, which must stay until the
	# cameras have ended, and then gets WM_CLOSE. campy-acquire started after the keeper, so it would hold the keeper's pipe
	# open had it inherited it: the alert, sent while it still runs, says that it hasn't
	p = Program(tmp_path, started, "windowed.ini")
	cameras = p.Cameras()
	p.process.kill() if how == "killed" else p.CloseConsole()
	p.process.wait(HANG_S)
	log = p.Folder() / "logs" / recorderkeep.LOG

	def said():
		return log.read_text(encoding="utf-8") if log.exists() else "the keeper said nothing"
	assert until(lambda: alerts.Texts()), said()
	time.sleep(2 * recorderkeep.PULSE_S)
	assert not ended(cameras) and not ended(p.recorder)
	if WINDOWS:
		assert [w[1] for w in avisoft.Windows(p.recorder)] == ["Static"] # its window, not asked to close yet
	assert avisoft.Recorded(str(p.Folder()))["stopped"] is None
	p.end.touch()
	assert until(lambda: ended(p.recorder)), said()
	# Its log, not avisoft.json, is what is looked at meanwhile: on Windows a file being read can't be replaced
	assert until(lambda: "RECORDER USGH: " in said()) and ended(cameras), said()
	end = avisoft.Recorded(str(p.Folder()))["end"]
	assert re.fullmatch(r"closed [0-9.]+ s after it was asked to; asked by RECORDER's keeper, as campy-session was gone",
		end), end
	text, = alerts.Texts()
	assert "The cameras record on to their end, and so does the audio" in text


def test_campy_session_killed_while_recorder_starts_leaves_no_recorder(tmp_path, home, started, alerts):
	# RECORDER writes nothing yet, and campy-session waits for its first audio (start_timeout_s, 60 s here): killed as
	# soon as there is a RECORDER, whether or not it had told its keeper which process that is
	p = Program(tmp_path, started, "silentwindowed.ini", start_timeout_s=60)
	p.process.kill()
	p.process.wait(HANG_S)
	assert until(lambda: ended(p.recorder)), "".join(p.lines)
	assert until(lambda: alerts.Texts())
	record = avisoft.Recorded(str(p.Folder()))
	assert record["started"] is None and record["end"].endswith("; asked by RECORDER's keeper, as campy-session was gone")
	text, = alerts.Texts()
	assert text.endswith("Nothing else was recording. RECORDER USGH: {}.".format(record["end"])), text
