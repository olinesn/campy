"""
RECORDER's keeper (campy/recorderkeep.py): campy-session gone while it records, however it went, RECORDER is closed once
the cameras have ended, its end written, and one alert sent. The keeper is a real process here, as are the stand-in
RECORDER (tests/fake_recorder) and the stand-in cameras (CAMERAS, which end when a test says): what is tested is which
process outlives which. In most tests this one is campy-session, and letting go of the keeper's pipe is its end; in the
last ones a program of its own is, and is killed. Whole recordings: tests/test_avisoft.py.
"""

import json, os, re, subprocess, sys, time, types

import psutil
import pytest

from campy import avisoft, recorderkeep, session
from test_avisoft import FAKE, INI, WINDOWS, close_fake, popen_fake, recorder, the_devices
from test_notify import Service
from test_session import REPO, home, write_config # noqa: F401 (home: a fixture)

HANG_S = 40 # nothing here takes this long: a wait that does has failed

# The cameras (campy-acquire), or the Pico's session: runs until the file it is given first is there
CAMERAS = "import os, sys, time\nt0 = time.monotonic()\n" \
	"while not os.path.exists(sys.argv[1]) and time.monotonic() - t0 < 120:\n\ttime.sleep(0.05)\n"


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
	assert record["started"] < at < record["stopped"] and list(record["files"]) and not (r.folder / "audio" / "ring.wav").exists()
	assert alerts.Texts() == [":red_circle: campy-session is gone in the middle of the recording 2026-12-26_20-15-00: it was "
		"killed or closed, or it ended with an error. The cameras record on to their end, and so does the audio, but nothing "
		"checks RECORDER any more: if it closes or hangs, no alert comes. Once they have ended, RECORDER is closed."]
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
	assert r.Record()["end"] == ("killed: it didn't close within 1 s (avisoft.stop_timeout_s), so its last .wav file may lack "
		"its end; asked by RECORDER's keeper, as campy-session was gone")


def test_campy_session_killed_just_after_it_closed_recorder_changes_nothing(tmp_path, started, alerts):
	r = Recording(tmp_path, started).Start()
	r.a.Stop()
	record = r.Record()
	r.Gone()
	assert r.keeper_process.wait(HANG_S) == 0
	assert r.Record() == record and r.Log() == "" and alerts.requests == []


def test_recorder_closing_by_itself_after_campy_session_is_gone_has_its_end_written(tmp_path, started, alerts):
	r = Recording(tmp_path, started, name="crashes.ini").Start()
	r.Gone()
	assert until(lambda: "Alert: " in r.Log()), r.Log()
	(r.folder / "audio" / "crash").touch()
	assert r.recorder.wait(HANG_S) == 4 and r.keeper_process.wait(HANG_S) == 0
	assert r.cameras.poll() is None # at once, not after the cameras
	assert r.Record()["end"] == ("it had closed by itself during the recording (exit code unknown); noted by RECORDER's "
		"keeper, as campy-session was gone")
	assert len(alerts.Texts()) == 1


def test_no_alert_goes_out_with_alerts_false(tmp_path, started, alerts):
	r = Recording(tmp_path, started, alerts=False).Start(cameras=False)
	r.Gone()
	assert r.recorder.wait(HANG_S) == 0 and r.keeper_process.wait(HANG_S) == 0
	assert "Alert: campy-session is gone" in r.Log() and alerts.requests == []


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
