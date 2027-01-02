"""
requireAllCameras: no recording unless every camera is ready. Off (the default), campy records with the cameras that
are, as it always did. The waits on simulated time; then real campy-acquire, campy-session and panel runs with emulated
cameras: one whose clip is not there (it fails to open) and one that is ready too late (CAMPY_EMU_FAULTS "1:late@0+16").
"""

import contextlib, json, multiprocessing, os, queue, re, signal, subprocess, sys, time, types

import numpy as np
import psutil
import pytest
import yaml

from campy import box, configurator, endsummary, manifest, newfiles, panel, post, session, status
from campy.cameras import emu, unicam
from simboard import SimBoard
from test_emu import write_clip
from test_endsummary import texts
from test_late_camera_and_held_files import Held, Refused, saved, slept # noqa: F401 (slept: a fixture)
from test_manifest import record
from test_panel import call, page_functions, run_node, start_panel, wait
from test_session import BOX_TASK, NAMES, emu_session, frames, home, start, the_folder, write_config # noqa: F401 (home: a fixture)
from test_watch import Rig

POSIX = pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal, or a process group to stop the panel")
ON = "requireAllCameras: True"
NOT_OPENED = "Camera1: failed to open"


# ------------------------------------------------------------------ the wait, on simulated time

class Reports:
	"""The queue campy's cameras report into, on a clock of its own: reports: [(when, camera, ok, error)]."""

	def __init__(self, *reports):
		self.reports, self.t = sorted(reports), 0.0

	def now(self):
		return self.t

	def get(self, timeout):
		if self.reports and self.reports[0][0] <= self.t + timeout:
			when, n, ok, error = self.reports.pop(0)
			self.t = max(self.t, when)
			return n, "Camera{}".format(n), ok, error
		self.t += timeout
		raise queue.Empty


def waited(reports, required, cams=3, interrupted=None):
	p = configurator.DefaultParams()
	p.update(numCams=cams, readyTimeoutSec=30, requireAllCameras=required)
	return unicam.WaitForCameras(reports, configurator.FillCameraLists(p), log=lambda text: None, interrupted=interrupted,
		now=reports.now)


def test_a_failed_camera_ends_the_wait_and_the_others_get_a_moment_to_report():
	r = Reports((1.0, 0, True, ""), (2.0, 1, False, "failed to open: gone"))
	ready, missing = waited(r, True)
	assert ready == ["Camera0"] and missing["Camera1"] == "failed to open: gone"
	assert missing["Camera2"] == "still opening when campy stopped waiting, as another camera had failed"
	assert 2.0 + unicam.OTHERS_REPORT_S <= r.t < 2.0 + unicam.OTHERS_REPORT_S + 1 # not readyTimeoutSec's 30
	# Without the setting, it is waited for as before
	r = Reports((1.0, 0, True, ""), (2.0, 1, False, "failed to open: gone"))
	assert waited(r, False)[1]["Camera2"] == "not ready after 30 s (readyTimeoutSec)" and 30 <= r.t < 31


def test_two_failed_cameras_are_both_named_and_nothing_is_waited_for_once_all_have_reported():
	r = Reports((1.0, 0, True, ""), (2.0, 1, False, "failed to open: gone"), (4.0, 2, False, "failed to open: in use"))
	assert waited(r, True) == (["Camera0"], {"Camera1": "failed to open: gone", "Camera2": "failed to open: in use"})
	assert r.t == 4.0


def test_the_moment_after_a_failure_never_outlasts_ready_timeout():
	r = Reports((1.0, 0, True, ""), (28.0, 1, False, "failed to open: gone"))
	waited(r, True)
	assert 30 <= r.t < 31


def test_a_camera_ready_too_late_is_waited_for_until_ready_timeout():
	r = Reports((1.0, 0, True, ""), (2.0, 1, True, ""), (45.0, 2, True, ""))
	assert waited(r, True) == (["Camera0", "Camera1"], {"Camera2": "not ready after 30 s (readyTimeoutSec)"})
	assert 30 <= r.t < 31


class Processes:
	"""unicam.CameraProcesses as StillReady reads it: ended: {camera: what it said as it ended, None: nothing}."""

	def __init__(self, ended):
		self.names, self.ended, self.done = ["Camera0", "Camera1", "Camera2"], ended, {}

	def Ended(self, n):
		return n in self.ended

	def Read(self, n):
		if self.ended[n] is not None:
			self.done[n] = self.ended[n]


@pytest.mark.parametrize("ended, state, why", [
	({1: None}, status.GRABBING, "its camera process stopped after it was ready"),
	({1: ["the camera is gone"]}, status.ENDED, "the camera is gone"),
	({}, status.LOST, "it was ready, then it stopped (unplugged?)"),
	({1: []}, status.ENDED, None), # it recorded to its end: a camera campy's trigger doesn't drive
	({}, status.GRABBING, None)])
def test_a_camera_that_goes_after_it_was_ready_is_not_ready(ended, state, why):
	counters = status.Make(multiprocessing.get_context("spawn"), 3)
	status.Camera(counters, 1).State(state)
	ready, missing = unicam.StillReady(["Camera0", "Camera1"], {"Camera2": "late"}, Processes(ended), counters)
	assert missing == dict({"Camera2": "late"}, **({"Camera1": why} if why else {}))
	assert ready == (["Camera0"] if why else ["Camera0", "Camera1"])


def test_a_camera_that_does_not_close_is_stopped_in_the_end(monkeypatch):
	# One still opening, or stuck in its driver, when the recording is refused: no camera may stay open
	class Stuck:
		alive, sentinel, exitcode = True, object(), -15

		def is_alive(self):
			return self.alive

		def terminate(self):
			self.alive = False

		def join(self, timeout=None):
			pass

	cameras, clock, said, stuck = object.__new__(unicam.CameraProcesses), [0.0], [], Stuck()
	cameras.__dict__.update(names=["Camera0"], processes=[stuck], connections=[None], failures={}, ended=set(), done={},
		ffmpeg={}, stopped=set(), interrupted=False, grace=0.0, log=said.append)
	monkeypatch.setattr(cameras, "Read", lambda n: None, raising=False)
	monkeypatch.setattr(unicam.multiprocessing.connection, "wait", lambda alive, timeout: clock.__setitem__(0, clock[0] + timeout))
	failures = cameras.Close(within=15.0, now=lambda: clock[0])
	assert not stuck.alive and 15 <= clock[0] < 16
	assert failures == {"Camera0": ["stopped as it had not closed after 15 s, before it had closed"]}
	assert said[0] == "Not closed in time: stopping Camera0 now, without closing it."


# ------------------------------------------------------------------ campy-acquire

def Json(path):
	return json.loads(path.read_text(encoding="utf-8"))


def refused(folder, *named):
	"""A folder whose recording did not start: every record says so, nothing in it is a recording's. Its session.json."""
	data = Json(folder / "session.json")
	assert data["status"] == "not_started" and data["end"]["exitCode"] == manifest.NOT_STARTED_CODE == 4
	assert data["recording"]["stopping"] is True # campy-box then starts no pulses
	why = data["end"]["notStarted"]["why"]
	assert list(data["end"]["notStarted"]["missing"]) == list(named)
	trigger = Json(folder / "trigger.json")
	assert trigger["triggerStarted"] is False and trigger["startedHostNs"] is None and trigger["readyBeforeTrigger"] == []
	assert list(trigger["notReady"]) == list(named)
	note = (folder / newfiles.NOT_A_RECORDING).read_text(encoding="utf-8")
	assert note.startswith("This is not a recording. " + why)
	# No camera's folder: each video is opened before the trigger starts, so one was there with no frame in it
	assert not [p for p in folder.iterdir() if p.name in NAMES] and not list(folder.glob("**/*.mp4"))
	# What campy's own programs read from it
	nothing = post.NothingRecorded(str(folder))
	assert nothing.startswith("nothing was recorded: requireAllCameras is on") and all(name in nothing for name in named)
	assert post.CleanStop(str(folder)) == (False, nothing)
	assert endsummary.Summary(str(folder))["lines"] == [{"level": "bad", "text": why}]
	return data


def test_a_camera_that_fails_to_open_refuses_the_recording(tmp_path):
	# readyTimeoutSec 300: ended at once, or record's own limit (120 s) ends it
	proc, out, folder = record(tmp_path, clips=["Camera0"], extra=[ON], argv=["--readyTimeoutSec", "300"])
	assert proc.returncode == manifest.NOT_STARTED_CODE, out
	data = refused(folder, "Camera1")
	why = data["end"]["notStarted"]["why"]
	assert why.startswith("The recording did not start: 1 of 2 cameras was not ready, and requireAllCameras is on. " +
		NOT_OPENED) and out.count(why) == 1
	assert "is not a recording (NOT_A_RECORDING.txt in it says why)" in out and "Closing Camera0" in out
	# The alert, and the state that whatever waits for this recording's end reads (campy-box)
	alerts = [json.loads(line) for line in (folder / "alerts.log").read_text().splitlines()]
	assert [a["severity"] for a in alerts] == ["critical"] and "did not start" in alerts[0]["text"]
	assert session.WatchState(str(folder)) == "failed"


def test_a_camera_ready_too_late_refuses_the_recording(tmp_path):
	proc, out, folder = record(tmp_path, extra=[ON], environ={"CAMPY_EMU_FAULTS": "1:late@0+16"})
	assert proc.returncode == manifest.NOT_STARTED_CODE, out
	data = refused(folder, "Camera1")
	assert data["end"]["notStarted"]["missing"] == {"Camera1": "not ready after 10 s (readyTimeoutSec)"}


def test_a_free_running_cameras_frames_are_kept_in_a_folder_that_is_no_recording(tmp_path):
	# Camera0 sends frames from the moment it is ready, whatever campy's trigger does; Camera1 is ready too late
	proc, out, folder = record(tmp_path, seconds=60, extra=[ON], environ={"CAMPY_EMU_FAULTS": "0:free@0;1:late@0+16"})
	assert proc.returncode == manifest.NOT_STARTED_CODE, out
	data = Json(folder / "session.json")
	n = len(np.load(str(folder / "Camera0" / "hosttimes.npy")))
	assert data["status"] == "not_started" and data["end"]["cameras"][0]["framesWritten"] == n > 20
	assert frames(folder, "Camera0") == n and not (folder / "Camera1").exists() # its video whole and closed
	assert "hold only the {} frames".format(n) in (folder / newfiles.NOT_A_RECORDING).read_text(encoding="utf-8")
	assert "{} frames came while campy waited".format(n) in out
	assert post.CleanStop(str(folder)) == (False, post.NothingRecorded(str(folder)))
	assert post.NothingRecorded(str(folder)).startswith("no recording was made: ")


def test_with_every_camera_ready_it_records_as_ever(tmp_path):
	proc, out, folder = record(tmp_path, extra=[ON])
	assert proc.returncode == 0, out
	assert Json(folder / "session.json")["status"] == "complete" and not (folder / newfiles.NOT_A_RECORDING).exists()
	assert [len(np.load(str(folder / name / "hosttimes.npy"))) for name in NAMES] == [40, 40]
	assert manifest.NotStarted(str(folder)) is None and post.NothingRecorded(str(folder)) == ""


def test_a_recording_cut_short_is_not_said_to_be_no_recording(tmp_path):
	# A power cut, or Task Manager's "End task", as it records: the folder keeps its videos, and no NOT_A_RECORDING.txt
	# (made with the recording's files before every start, until 2.15.0), which says that it can be deleted
	for name in NAMES:
		(tmp_path / name).mkdir()
		write_clip(str(tmp_path / name / "clip.mp4"))
	config = tmp_path / "config.yaml"
	config.write_text(yaml.safe_dump({"numCams": 2, "cameraMake": "emu", "cameraNames": NAMES, "videoFolder": tmp_path.as_posix(),
		"videoFilename": "emuclip.mp4", "frameRate": 20, "recTimeInSec": 600, "displayFrameRate": 0, "pixelFormatInput": "gray",
		"pixelFormatOutput": "yuv420p", "gpuID": -1, "codec": "h264", "preflight": "off", "alerts": False}))
	env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), PYTHONUNBUFFERED="1")
	with open(tmp_path / "said.txt", "w") as said:
		acquire = subprocess.Popen([sys.executable, "-c", "import sys; sys.argv = ['campy-acquire', sys.argv[1]]; from campy.campy "
			"import Main; Main()", str(config)], cwd=str(tmp_path), env=env, stdout=said, stderr=subprocess.STDOUT)
		try:
			t0 = time.monotonic()
			while sum(path.stat().st_size > 0 for name in ("frametimes.npy", "emuclip.mp4") for path in tmp_path.glob("2*/*/" + name)) < 4:
				assert acquire.poll() is None and time.monotonic() - t0 < 90, (tmp_path / "said.txt").read_text()
				time.sleep(0.05)
		finally: # all of it at once, with no chance to close anything
			tree = [psutil.Process(acquire.pid)] + psutil.Process(acquire.pid).children(recursive=True) if acquire.poll() is None else []
			for process in tree:
				with contextlib.suppress(psutil.Error):
					process.kill()
			psutil.wait_procs(tree, 20)
			acquire.wait()
	folder, = tmp_path.glob("2*")
	assert all(len(np.load(str(folder / name / "frametimes.npy"))[0]) for name in NAMES)
	assert not (folder / newfiles.NOT_A_RECORDING).exists(), sorted(os.listdir(folder))


def test_an_earlier_refused_starts_note_stops_the_next_recording_into_that_folder(tmp_path):
	# Beside a recording it would say that the recording can be deleted. Left empty by an unfinished write, too
	params = {"videoFolder": str(tmp_path), "numCams": 1, "cameraNames": ["Camera0"], "videoFilename": "0.mp4"}
	for text in ("This is not a recording.", ""):
		(tmp_path / newfiles.NOT_A_RECORDING).write_text(text)
		with pytest.raises(newfiles.WouldOverwrite, match=newfiles.NOT_A_RECORDING):
			newfiles.Claim(dict(params))
		assert os.listdir(tmp_path) == [newfiles.NOT_A_RECORDING] and (tmp_path / newfiles.NOT_A_RECORDING).read_text() == text


def test_without_the_setting_the_others_record_without_a_camera_that_fails(tmp_path):
	proc, out, folder = record(tmp_path, clips=["Camera0"])
	assert proc.returncode == 1, out
	data = Json(folder / "session.json")
	assert data["status"] == "failed" and list(data["end"]["failures"]) == ["Camera1"]
	assert data["recording"]["stopping"] is False and Json(folder / "trigger.json")["notReady"].keys() == {"Camera1"}
	assert len(np.load(str(folder / "Camera0" / "hosttimes.npy"))) == 40
	assert not list(folder.glob("NOT_A*"))


def test_without_the_setting_a_late_camera_joins_late(tmp_path):
	proc, out, folder = record(tmp_path, environ={"CAMPY_EMU_FAULTS": "1:late@0+16"})
	assert proc.returncode == 0, out
	data = Json(folder / "session.json")
	assert data["status"] == "complete" and [c["ready"] for c in data["recording"]["cameras"]] == [True, False]
	assert Json(folder / "trigger.json")["notReady"] == {"Camera1": "not ready after 10 s (readyTimeoutSec)"}
	assert [len(np.load(str(folder / name / "hosttimes.npy"))) for name in NAMES] == [40, 40]


@POSIX
def test_ctrl_c_while_waiting_is_a_stop_not_a_refusal(tmp_path):
	# record's interrupt waits for frames, which never come here: pressed once Camera0 says it is ready, and Camera1 that it
	# is opening (a process still starting has nothing yet to stop at a Ctrl-C with: it dies of it, and campy ends with 1)
	from test_emu import write_clip
	for name in NAMES:
		(tmp_path / name).mkdir()
		write_clip(str(tmp_path / name / "clip.mp4"), frames=7)
	(tmp_path / "config.yaml").write_text(yaml.safe_dump(dict(numCams=2, cameraMake="emu", videoFolder=tmp_path.as_posix(),
		videoFilename="emuclip.mp4", frameRate=20, recTimeInSec=2, displayFrameRate=0, pixelFormatInput="gray",
		pixelFormatOutput="yuv420p", gpuID=-1, codec="h264", preflight="off", requireAllCameras=True, readyTimeoutSec=300)))
	code = "import sys; sys.argv = ['campy-acquire', sys.argv[1]]; from campy.campy import Main; Main()"
	log = tmp_path / "out.txt"
	with open(str(log), "w") as f:
		proc = subprocess.Popen([sys.executable, "-c", code, str(tmp_path / "config.yaml")], cwd=str(tmp_path), stdout=f,
			stderr=subprocess.STDOUT, start_new_session=True, env=dict(os.environ, PYTHONUNBUFFERED="1",
			PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), CAMPY_EMU_FAULTS="1:late@0+20"))
	try:
		t0 = time.monotonic()
		signs = ("Camera0 ready to trigger", "Camera1: " + emu.LATE)
		while not all(sign in log.read_text() for sign in signs) and time.monotonic() - t0 < 60:
			time.sleep(0.1)
		assert all(sign in log.read_text() for sign in signs), log.read_text()
		os.killpg(proc.pid, signal.SIGINT)
		code = proc.wait(timeout=90)
	finally:
		if proc.poll() is None:
			os.killpg(proc.pid, signal.SIGKILL)
	out = log.read_text()
	folder, = tmp_path.glob("2*-*-*_*")
	data = Json(folder / "session.json")
	assert code == 0 and data["status"] == "interrupted" and "notStarted" not in data["end"], out
	assert data["recording"]["cameras"][1]["notReady"] == "not ready when campy was stopped (Ctrl-C)"
	assert "did not start" not in out and not (folder / newfiles.NOT_A_RECORDING).exists()


@POSIX
@pytest.mark.parametrize("required", [True, False])
def test_the_arduino_gets_no_start_command_when_a_camera_is_not_ready(tmp_path, sim, required):
	# trigger.ino itself on a pseudo-terminal: what it received, and its pins
	from test_trigger_start import run_campy, sessions, write_clip
	log = tmp_path / "sim.log"
	with SimBoard(sim, log, "Set baudrate to ") as board:
		(tmp_path / "Camera0").mkdir()
		write_clip(str(tmp_path / "Camera0" / "clip.mp4"))
		proc = run_campy(tmp_path, board.port, rec=2, more=["requireAllCameras: {}".format(required)])
		time.sleep(0.2)
	lines = [line.split(" ", 2) for line in log.read_text().splitlines()]
	started = [rest for kind, _, rest in lines if kind == "rx" and rest.startswith("!2,2,3,20")]
	pulses = [kind for kind, pin, level in lines if kind.isdigit() and pin == "2" and level == "1"]
	if required:
		assert proc.returncode == manifest.NOT_STARTED_CODE, proc.stdout + proc.stderr
		assert not started and not pulses
		folder, = sessions(tmp_path)
		assert "No trigger pulse was sent." in refused(folder, "Camera1")["end"]["notStarted"]["why"]
	else:
		assert proc.returncode == 1 and len(started) == 1 and pulses # as ever


def test_only_the_frameless_files_of_this_run_are_removed(tmp_path):
	params = dict(configurator.FillCameraLists(dict(configurator.DefaultParams(), numCams=2, videoFolder=str(tmp_path),
		videoFilename="0-calibration.mp4")))
	(tmp_path / "Camera0").mkdir()
	(tmp_path / "Camera0" / "mine.txt").write_text("somebody's own")
	claimed = newfiles.Claim(params)
	for path, n in claimed:
		with open(path, "w") as f:
			f.write("header")
	names = params["cameraNames"]
	# None of a camera's whose ffmpeg still runs, nor of one whose files another program wrote into
	assert newfiles.Frameless(claimed, names, lambda n: 0, {0: 1234}, {"Camera1": newfiles.FILES_TAKEN}) == []
	newfiles.Discard(newfiles.Frameless(claimed, names, lambda n: [0, 7][n], {0: None}, {"Camera0": "failed to open"}))
	assert [p.name for p in (tmp_path / "Camera0").iterdir()] == ["mine.txt"] # the folder stays while it holds anything
	assert (tmp_path / "Camera1" / "calibration_images" / "0-calibration.mp4").read_text() == "header" # it saved frames
	newfiles.Discard(newfiles.Frameless(claimed, names, lambda n: 0, {}, {}))
	assert not (tmp_path / "Camera1").exists() and (tmp_path / "session.json").exists()


def test_frames_from_a_trigger_that_is_not_campys_are_kept_but_not_a_recording(tmp_path):
	# A camera that campy's trigger doesn't drive takes frames before the others are ready: its video stays, and the
	# folder is no recording all the same, though every camera that recorded closed cleanly
	params = dict(videoFolder=str(tmp_path), numCams=1)
	(tmp_path / "Camera0").mkdir()
	(tmp_path / "Camera0" / "metadata.csv").write_text('"framesWritten","600"\n"totalFrames","600"\n')
	assert post.CleanStop(str(tmp_path))[0]
	s = manifest.Session(dict(configurator.FillCameraLists(dict(configurator.DefaultParams(), **params))), {}, "c.yaml")
	s.data = {"written": {}, "cameras": [{"video": "Camera0/0.mp4"}]}
	why = {"why": "The recording did not start: x.", "missing": {"Camera1": "not ready after 30 s (readyTimeoutSec)"}}
	assert s.End(interrupted=True, not_started=why) == "not_started"
	assert manifest.NotStarted(str(tmp_path)) == dict(why, frames=600)
	nothing = post.NothingRecorded(str(tmp_path))
	assert nothing == "no recording was made: requireAllCameras is on, and not every camera was ready (Camera1: not ready " \
		"after 30 s (readyTimeoutSec)), though 600 frames came while campy waited"
	assert post.CleanStop(str(tmp_path)) == (False, nothing)
	manifest.MarkNotStarted(str(tmp_path), why, 600)
	assert "The videos hold only the 600 frames" in (tmp_path / newfiles.NOT_A_RECORDING).read_text()


# ------------------------------------------------------------------ a file that another program holds as it ends (#854)

WHY = {"why": "The recording did not start: x.", "missing": {"Camera1": "failed to open"}}


@pytest.fixture
def frames_came(tmp_path):
	# A refused start whose free-running camera closed its video cleanly: only session.json says it is no recording
	folder = tmp_path / "refused"
	folder.mkdir()
	saved(str(folder), "Camera0")
	(folder / "session.json").write_text(json.dumps({"status": "not_started", "end": {"notStarted": WHY,
		"cameras": [{"framesWritten": 3285}]}}))
	return str(folder)


def test_a_refused_start_is_no_recording_though_its_session_file_was_held(frames_came, monkeypatch, slept): # noqa: F811
	nothing = post.NothingRecorded(frames_came)
	assert nothing.startswith("no recording was made: ")
	held = Held(monkeypatch, os.path.join(frames_came, "session.json"), times=20)
	assert post.CleanStop(frames_came) == (False, nothing) and held.tried == 20
	held.tried = 0
	assert post.NothingRecorded(frames_came) == nothing # else the panel copied the folder to the share
	held.tried = 0
	ended = types.SimpleNamespace(folder=frames_came, refused=None)
	assert session.Session.Refused(ended) == ended.refused == dict(WHY, frames=3285)


def test_a_session_file_held_for_good_is_not_taken_for_a_clean_recording(frames_came, monkeypatch, slept): # noqa: F811
	Held(monkeypatch, os.path.join(frames_came, "session.json"))
	clean, why = post.CleanStop(frames_came)
	assert not clean and why.startswith("its session.json cannot be read") # so nothing of it is deleted
	assert sum(slept) <= post.REPLACE_TRIES * post.REPLACE_WAIT_S
	assert session.Session.Refused(types.SimpleNamespace(folder=frames_came, refused=None)) is None


def test_a_good_recordings_held_session_file_is_waited_for(tmp_path, monkeypatch, slept): # noqa: F811
	saved(str(tmp_path), "Camera0")
	assert post.CleanStop(str(tmp_path)) == (True, "") and slept == [] # without one (an older campy's): no wait
	(tmp_path / "session.json").write_text(json.dumps({"status": "complete"}))
	Held(monkeypatch, str(tmp_path / "session.json"), times=20)
	assert post.CleanStop(str(tmp_path)) == (True, "")


def test_the_card_reads_a_refused_starts_held_session_file_again(frames_came, monkeypatch):
	cache = endsummary.Cache()
	held = Held(monkeypatch, os.path.join(frames_came, "session.json"))
	for _ in range(2):
		card = cache.Get(frames_came)
		assert card["level"] == "warn" and "session.json can't be read just now" in texts(card)[-1]
	held.LetGo()
	assert cache.Get(frames_came)["lines"] == [{"level": "bad", "text": WHY["why"]}]


def test_a_refused_starts_last_state_is_written_though_the_file_was_held(monkeypatch, tmp_path, slept): # noqa: F811
	# Left at an older recording's state, campy-session sent a second alert, and campy-box waited on
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "status"))
	rig = Rig(monkeypatch, tmp_path)
	Refused(monkeypatch, 14)
	rig.watch.NotStarted(WHY["why"])
	assert session.WatchState(rig.watch.folder) == "failed" and not [t for t in rig.said if "could not write" in t]


def test_a_refused_starts_status_says_why_and_its_alert_is_waited_for(monkeypatch, tmp_path):
	# campy-acquire ends right after it: an alert that is still being sent would go with it
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "status"))
	rig, did = Rig(monkeypatch, tmp_path), []
	monkeypatch.setattr(rig.notifier, "Finish", lambda timeout, program: did.append((timeout, program)))
	rig.watch.NotStarted(WHY["why"], timeout=7)
	data = Json(tmp_path / "status" / "recording.json")
	assert data["state"] == "failed" and data["last_error"]["text"] == WHY["why"]
	assert did == [(7, "campy-acquire")] and "did not start. " + WHY["why"] in rig.Sent()[-1]


# ------------------------------------------------------------------ campy-session

def one_camera_gone(clips):
	(clips / "Camera1" / "clip.mp4").unlink()


def set_on(config, **more):
	with open(str(config), "a") as f:
		f.write(yaml.safe_dump(dict({"requireAllCameras": True}, **more)))


def test_campy_session_ends_what_it_started_and_says_which_camera(tmp_path, home): # noqa: F811
	config, clips = emu_session(tmp_path, home, 60, live={"model": "none"}, post={"remux": True, "export": False})
	one_camera_gone(clips)
	set_on(config, readyTimeoutSec=300)
	proc, lines = start(tmp_path, home, config)
	try:
		proc.wait(timeout=120)
	finally:
		proc.kill()
	proc.reader.join(30)
	out = "".join(lines)
	assert proc.returncode == manifest.NOT_STARTED_CODE, out
	folder = the_folder(clips)
	why = refused(folder, "Camera1")["end"]["notStarted"]["why"]
	launcher = Json(folder / "launcher.json")
	assert launcher["state"] == "failed" and [p["text"] for p in launcher["problems"]] == [why]
	assert launcher["parts"]["acquire"]["exit_code"] == 4
	assert launcher["live"][0]["state"] == "ended" and launcher["parts"]["watch"]["state"] == "ended"
	assert len(re.findall("^.*campy-live (?:finished: |ended with exit code )", out, re.M)) == 1, out # said once, and no problem
	assert launcher["post"] == {} and not (folder / "logs" / "post.json").exists() # nothing to remux


def test_campy_session_without_the_setting_records_with_the_other_camera(tmp_path, home): # noqa: F811
	config, clips = emu_session(tmp_path, home, 2)
	one_camera_gone(clips)
	proc, lines = start(tmp_path, home, config)
	try:
		proc.wait(timeout=120)
	finally:
		proc.kill()
	assert proc.returncode == 1, "".join(lines)
	folder = the_folder(clips)
	assert frames(folder, "Camera0") == 40 and Json(folder / "session.json")["status"] == "failed"
	assert "campy-acquire ended with exit code 1" in Json(folder / "launcher.json")["problems"][0]["text"]


@pytest.mark.parametrize("general, old, wanted", [
	(None, None, False), (None, True, True), (None, False, False), # box.all_cameras alone: the same setting
	(True, None, True), (True, False, True), (False, True, False), (False, None, False)]) # else requireAllCameras decides
def test_the_two_settings_give_one_answer(tmp_path, general, old, wanted):
	(tmp_path / "t.yaml").write_text("x: 1\n")
	rig = {"numCams": 2, "frameRate": 60, "recTimeInSec": 10, "triggerController": "box", "startArduino": False,
		"digitalPins": [12, 13]}
	section = dict({"task": "t.yaml"}, **({} if old is None else {"all_cameras": old}))
	def config(**more):
		return session.Config(str(write_config(tmp_path / "c.yaml", dict(rig, **more), box=section)))
	c = config(**({} if general is None else {"requireAllCameras": general}))
	assert c.AllCameras() is wanted and ("--all-cameras" in session.Session(c).CameraArgs()) is wanted
	# What campy-acquire gets: without it, box.all_cameras left a recording without pulses running until it was stopped
	assert yaml.safe_load(c.AcquireYaml())["requireAllCameras"] is wanted
	line, = [text for text in c.AcquireYaml().splitlines() if text.startswith("requireAllCameras:")]
	assert ("c.yaml:" in line and session.BY_BOX in line) is (general is None and wanted), line # and where it came from
	if general is not None: # the command line says it just as well (the panel's box)
		c = session.Config(str(write_config(tmp_path / "c.yaml", rig, box=section)), ["--requireAllCameras", str(general)])
		assert c.AllCameras() is wanted and yaml.safe_load(c.AcquireYaml())["requireAllCameras"] is wanted
	# With another trigger, box.all_cameras has never had a say
	c = config(triggerController="None", **({} if general is None else {"requireAllCameras": general}))
	assert c.AllCameras() is bool(general) and yaml.safe_load(c.AcquireYaml())["requireAllCameras"] is bool(general)


@POSIX
@pytest.mark.parametrize("by_box", [False, True], ids=["requireAllCameras", "box.all_cameras"])
def test_a_boxs_board_sends_no_camera_pulse_and_the_session_ends(tmp_path, home, outputs_sim, by_box): # noqa: F811
	# triggerController: box: campy-acquire refuses, campy-box reads that in its session.json and never starts the pulses.
	# The same by the older box.all_cameras alone, where the recording ran on without a frame until someone stopped it
	log = tmp_path / "sim.log"
	with SimBoard(outputs_sim, log, "ready campy_outputs") as board:
		(tmp_path / "task.yaml").write_text(BOX_TASK.replace("TRIALS", "1000"))
		config, clips = emu_session(tmp_path, home, 60)
		one_camera_gone(clips)
		rig = dict(triggerController="box", startArduino=False, digitalPins=[12, 13], readyTimeoutSec=300,
			box=dict({"task": str(tmp_path / "task.yaml"), "port": board.port}, **({"all_cameras": True} if by_box else {})))
		if by_box:
			with open(str(config), "a") as f:
				f.write(yaml.safe_dump(rig))
		else:
			set_on(config, **rig)
		proc, lines = start(tmp_path, home, config)
		proc.wait(timeout=150)
		proc.reader.join(30)
	out = "".join(lines)
	assert proc.returncode == manifest.NOT_STARTED_CODE, out
	assert ("requireAllCameras is on here by the config's box.all_cameras: true" in out) is by_box
	assert "Stop, and start again" not in out # campy-box's alert about a recording left without pulses
	folder = the_folder(clips)
	refused(folder, "Camera1")
	assert not [w for w in map(str.split, log.read_text().splitlines()) if len(w) == 3 and w[1] in ("12", "13") and
		w[0].isdigit() and w[2] == "1"]
	assert Json(folder / "launcher.json")["parts"]["box"]["state"] == "ended"
	assert not os.path.exists(str(folder / newfiles.BOX_LOGS) + ".cameras.json")


def test_campy_box_by_hand_ends_when_the_recording_is_refused(tmp_path):
	# campy-box --recording-folder without campy-session: it holds the pulses, and says nothing of its own about it
	(tmp_path / "session.json").write_text(json.dumps({"recording": {"stopping": True, "cameras": [
		{"name": "Camera0", "ready": True}, {"name": "Camera1", "ready": False, "notReady": "failed to open"}]}}))
	class Args:
		recording_folder = str(tmp_path)
	runner = object.__new__(box.Runner)
	runner.args, runner.box = Args(), type("Box", (), {"cameras": type("C", (), {"when_ready": True, "all_cameras": True})()})()
	runner.cams_held = False
	assert runner.CamerasReady() == (False, None, {}) and runner.cams_held is False


# ------------------------------------------------------------------ the panel

@pytest.mark.parametrize("written, page, args", [
	({}, False, []), ({}, True, ["--requireAllCameras", "True"]), ({}, None, []), # as the config has it: nothing passed
	({"requireAllCameras": True}, True, []), ({"requireAllCameras": True}, False, ["--requireAllCameras", "False"])])
def test_the_pages_box_starts_from_the_config_and_holds_for_one_recording(tmp_path, home, written, page, args): # noqa: F811
	config = write_config(tmp_path / "c.yaml", dict({"numCams": 1, "videoFolder": str(tmp_path / "data")}, **written))
	p = panel.Panel(str(config), browser=False)
	assert p.Status()["fields"]["all_cameras"] is bool(written)
	assert p.Args({"all_cameras": page}) == args
	assert p.Status()["fields"]["all_cameras"] is bool(written) # not remembered


def test_box_all_cameras_ticks_the_pages_box_and_unticking_it_decides(tmp_path, home): # noqa: F811
	(tmp_path / "t.yaml").write_text("x: 1\n")
	config = write_config(tmp_path / "c.yaml", {"numCams": 1, "videoFolder": str(tmp_path / "data"), "triggerController": "box",
		"startArduino": False, "digitalPins": [12]}, box={"task": "t.yaml", "all_cameras": True})
	p = panel.Panel(str(config), browser=False)
	assert p.Status()["fields"]["all_cameras"] is True
	assert p.Args({"all_cameras": True}) == [] and p.Args({"all_cameras": False}) == ["--requireAllCameras", "False"]
	assert session.Config(str(config), ["--requireAllCameras", "False"]).AllCameras() is False


def test_the_pages_note_and_banner_fit_the_rig():
	_, fns = page_functions("allCamsNote", "failedStart", "when")
	failed = {"folder": "f", "state": "failed", "clean": {"clean": False, "nothing": "nothing was recorded: requireAllCameras "
		"is on, and not every camera was ready (Camera1: x)"}}
	out = run_node(fns + """
const L = %s, P = Object.assign({devices: {pico: {}}}, L);
console.log(JSON.stringify({plain: allCamsNote(false), pico: allCamsNote(true),
  banner: failedStart("ready", L).text, picoBanner: failedStart("ready", P).text}));
""" % json.dumps(failed))
	assert "Not ticked: the cameras that are ready record" in out["plain"]
	assert "the Pico starts only once every camera is ready" in out["pico"] and "without the others" not in out["pico"]
	assert "untick" in out["banner"] and "untick" not in out["picoBanner"] # with a Pico, unticking wouldn't help


@POSIX
def test_the_panel_shows_the_refusal_and_can_record_without_the_camera(tmp_path, home): # noqa: F811
	config, clips = emu_session(tmp_path, home, 2, feed="campy-test-panel-all")
	one_camera_gone(clips)
	share = tmp_path / "share"
	share.mkdir()
	proc, lines, url = start_panel(tmp_path, home, config)
	try:
		assert wait(url, lambda s: s["state"] == "ready")["fields"]["all_cameras"] is False
		assert call(url, "/start", {"all_cameras": True, "copy_to": str(share)}) == (200, {"ok": True})
		s = wait(url, lambda s: s["state"] == "ready" and s["launcher"], timeout=120)
		folder = s["launcher"]["folder"]
		assert s["launcher"]["state"] == "failed" and NOT_OPENED in s["launcher"]["clean"]["nothing"]
		assert s["summary"]["level"] == "bad" and NOT_OPENED in s["summary"]["lines"][0]["text"]
		assert not s["copies"]["jobs"] and not list(share.iterdir()) # not copied as a recording
		# The page's red banner, from that very status
		_, fns = page_functions("failedStart", "when")
		banner = run_node(fns + "\nconsole.log(JSON.stringify(failedStart('ready', {})));".format(json.dumps(s["launcher"])))
		assert banner["title"] == "NOT RECORDING: the last start failed" and NOT_OPENED in banner["text"]
		assert 'To record without it, untick "Start only if every camera is ready" first.' in banner["text"]
		# Again without it: the other camera records
		assert call(url, "/start", {"all_cameras": False}) == (200, {"ok": True})
		s = wait(url, lambda s: s["state"] == "ready" and s["launcher"] and s["launcher"]["folder"] != folder, timeout=120)
		assert "nothing" not in s["launcher"]["clean"]
		assert len(np.load(os.path.join(s["launcher"]["folder"], "Camera0", "hosttimes.npy"))) == 40
	finally:
		if proc.poll() is None:
			os.killpg(proc.pid, signal.SIGINT)
		try:
			proc.wait(timeout=30)
		except subprocess.TimeoutExpired:
			os.killpg(proc.pid, signal.SIGKILL)
