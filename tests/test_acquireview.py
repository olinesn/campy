"""
campy-acquire's one window (campy/acquireview.py): every camera in one
campy-live-view, at displayFrameRate, fed by the live feed it turns on for
every camera; none with displayFrameRate 0, nor under campy-session, which
opens its own.
"""

import json, os, re, subprocess, sys, types

import pytest

from campy import acquireview, configurator, livefeed, manifest
from test_emu import write_clip
from test_livefeed import name

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
	# Neither switch from the computer running the tests, nor left behind by one
	monkeypatch.delenv(manifest.LAUNCHER_ENV, raising=False)
	monkeypatch.delenv(livefeed.FEED_ENV, raising=False)


def params(**values):
	p = configurator.DefaultParams()
	p.update(numCams=3, liveFeedName="rigfeed", displayFrameRate=10)
	p.update(values)
	return p


class FakeProcess:
	def __init__(self, code=None):
		self.code, self.closed = code, False

	def poll(self):
		return self.code

	def Close(self):
		self.closed = True


class Popen:
	# Stands in for children.Child: what was started, and how
	def __init__(self, code=None):
		self.calls, self.code = [], code

	def __call__(self, command, **kwargs):
		self.calls.append((command, kwargs))
		self.process = FakeProcess(self.code)
		return self.process


def test_one_view_for_every_camera_at_display_frame_rate(tmp_path, monkeypatch):
	monkeypatch.setattr(acquireview, "Python", lambda: ("py", None))
	said, popen = [], Popen()
	p = params(alertTriggerPauseSec=60, alertNoFramesSec=900)
	view = acquireview.View(p, str(tmp_path), say=said.append).Prepare()
	# The camera processes, spawned, read the config again: the feed is on in their environment
	assert os.environ[livefeed.FEED_ENV] == "1" and p["liveFeed"] is True
	view.Start(popen=popen)
	[(command, kwargs)] = popen.calls
	assert command == ["py", "-P", "-m", "campy.liveview", "--cameras", "3", "--name", "rigfeed", "--fps", "10",
		"--pause-sec", "60.0", "--stop-sec", "900.0"]
	assert livefeed.FEED_ENV not in kwargs["env"] # the view's own feed is campy-acquire's, not one it would make
	assert kwargs.get("start_new_session") or kwargs.get("creationflags") # out of the console's Ctrl-C
	assert said == ["All 3 cameras in one campy-live-view window, at 10 fps (displayFrameRate; 0 for none). Its "
		"output: {}".format(tmp_path / "campy-live-view.log")]
	view.Stop()
	assert popen.process.closed and livefeed.FEED_ENV not in os.environ


@pytest.mark.parametrize("why", ["displayFrameRate 0", "campy-session"])
def test_no_view_at_rate_0_or_under_campy_session(tmp_path, monkeypatch, why):
	if why == "campy-session":
		monkeypatch.setenv(manifest.LAUNCHER_ENV, "campy-launcher/1")
		p = params()
	else:
		p = params(displayFrameRate=0)
	monkeypatch.setattr(acquireview, "Python", lambda: ("py", None))
	said, popen = [], Popen()
	view = acquireview.View(p, str(tmp_path), say=said.append).Prepare().Start(popen=popen)
	view.Stop()
	assert popen.calls == [] and said == [] and not view.on
	assert livefeed.FEED_ENV not in os.environ and p["liveFeed"] is False


def test_a_view_that_cannot_start_is_said_once_and_the_recording_goes_on(tmp_path, monkeypatch):
	monkeypatch.setattr(acquireview, "Python", lambda: (None, "this environment has no OpenCV"))
	said = []
	view = acquireview.View(params(), str(tmp_path), say=said.append).Prepare().Start(popen=Popen())
	view.Check()
	view.Stop()
	assert said == ["No campy-live-view window: this environment has no OpenCV. Recording without it."]


def test_a_view_that_stops_early_is_said_once(tmp_path, monkeypatch):
	monkeypatch.setattr(acquireview, "Python", lambda: ("py", None))
	(tmp_path / "campy-live-view.log").write_text("Cannot open a window (no desktop).\n")
	said, popen = [], Popen(code=1)
	view = acquireview.View(params(), str(tmp_path), say=said.append).Prepare()
	view.Start(popen=popen)
	view.Check()
	view.Check()
	view.Stop()
	assert said[1:] == ["campy-live-view stopped (exit code 1): Cannot open a window (no desktop).. Recording goes "
		"on without it; see {}.".format(tmp_path / "campy-live-view.log")]


def test_the_view_closed_by_hand_or_at_the_end_is_not_a_problem(tmp_path, monkeypatch):
	monkeypatch.setattr(acquireview, "Python", lambda: ("py", None))
	said, popen = [], Popen(code=0)
	view = acquireview.View(params(), str(tmp_path), say=said.append).Prepare()
	view.Start(popen=popen)
	view.Check()
	assert len(said) == 1 # its start only
	popen.code = 1
	view.Stop()
	view.Check()
	assert len(said) == 1


def test_the_environment_switch_turns_the_feed_on(monkeypatch):
	cam = {"liveFeed": False, "cameraName": "Camera0", "n_cam": 0, "liveFeedName": name(), "pixelFormatInput": "gray",
		"frameHeight": 4, "frameWidth": 6}
	assert not livefeed.Feed(cam).on
	monkeypatch.setenv(livefeed.FEED_ENV, "1")
	feed = livefeed.Feed(cam, say=lambda text: None)
	try:
		assert feed.on
		feed.Prepare(cam)
		assert feed.writer.ring.shape == (4, 6, 1)
	finally:
		feed.Close()


def test_its_python_has_opencv(monkeypatch):
	# This environment's, with OpenCV; else campy-live's registered one; else none, and why
	from campy import session
	monkeypatch.setattr(acquireview.importlib.util, "find_spec", lambda m: object())
	assert acquireview.Python()[0]
	monkeypatch.setattr(acquireview.importlib.util, "find_spec", lambda m: None)
	monkeypatch.setattr(session, "LivePython", lambda live: (sys.executable, "registered"))
	assert acquireview.Python() == (sys.executable, None)
	def Unknown(live):
		raise session.SessionError("not registered")
	monkeypatch.setattr(session, "LivePython", Unknown)
	python, why = acquireview.Python()
	assert python is None and "no OpenCV" in why


def test_campy_acquire_opens_one_view_that_reads_every_cameras_feed(tmp_path):
	# A real recording: 2 emulated cameras, liveFeed left False, displayFrameRate 5. Its campy-live-view, in Qt's
	# window (on Qt's offscreen platform here) drawn with this environment's OpenCV (headless in the tests), reads
	# both cameras' feeds, which the camera processes made from the environment. Its 4 s start once the view shows
	# them (WATCHED): on a Mac, 29 December 2026, they were over before the window was up
	pytest.importorskip("cv2")
	pytest.importorskip("PyQt5")
	from test_liveviewqt import OFFSCREEN, QtStarts
	if not QtStarts():
		pytest.skip("Qt's offscreen platform does not start here")
	names = ["Camera0", "Camera1"]
	for camera in names:
		(tmp_path / camera).mkdir()
		write_clip(str(tmp_path / camera / "clip.mp4"), frames=7)
	feed = "cv{}".format(os.getpid() % 100000)
	config = tmp_path / "config.yaml"
	config.write_text("\n".join([
		"numCams: 2", 'cameraMake: "emu"', 'videoFolder: "{}"'.format(tmp_path.as_posix()), 'videoFilename: "emuclip.mp4"',
		"frameRate: 20", "recTimeInSec: 4", "chunkLengthInSec: 1", "displayFrameRate: 5",
		'pixelFormatInput: "gray"', 'pixelFormatOutput: "yuv420p"', "gpuID: -1", 'codec: "h264"',
		'preflight: "off"', 'liveFeedName: "{}"'.format(feed), ""]))
	env = dict(OFFSCREEN, PYTHONPATH=REPO, PYTHONUNBUFFERED="1")
	for key in (manifest.LAUNCHER_ENV, livefeed.FEED_ENV, "IMAGEIO_FFMPEG_EXE"):
		env.pop(key, None)
	proc = subprocess.run([sys.executable, "-c", WATCHED, str(config)], cwd=str(tmp_path), env=env,
		capture_output=True, text=True, timeout=120)
	out = proc.stdout
	assert proc.returncode == 0, out + proc.stderr
	session, = [d for d in tmp_path.iterdir() if re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d", d.name)]
	assert "All 2 cameras in one campy-live-view window, at 5 fps" in out, out
	for camera in names:
		assert re.search(r"{}: live feed in shared memory {}-\d".format(camera, feed), out), out
	log = (session / "campy-live-view.log").read_text()
	assert re.search(r"Live feed: Camera0 64x48, Camera1 64x48", log), log
	assert "No Qt here" not in log and "Cannot open a window" not in log, log
	assert "campy-live-view stopped" not in out


# campy-live-view as campy-acquire starts it, but closing its window 25 drawn views after it said that a camera is lost
# (or, with "back" in the environment's CLOSES_AFTER, that it is back), and then ending the recording (stopFile: "stop"
# beside this script)
CLOSES_ITSELF = """
import os
from campy import liveview, liveviewqt, stopfile
step, drawn, lost = liveviewqt.Window.Step, [], []
def Step(self):
	step(self)
	if self.viewer.lost:
		lost.append(True)
	if lost and bool(self.viewer.lost) == (os.environ["CLOSES_AFTER"] == "loss"):
		drawn.append(self.viewer.raw)
		if drawn[-1] >= drawn[0] + 25:
			self.close()
liveviewqt.Window.Step = Step
try:
	liveview.Main()
finally:
	stopfile.Write(os.path.join(os.path.dirname(os.path.abspath(__file__)), "stop"))
"""

# campy-acquire with that view, its emulated cameras' first frame held back until the view shows the live feed: a camera
# unplugged so many seconds into the recording is unplugged in front of the view, however long its window took to open. (It
# took 7 s in a full suite on a Mac, 29 December 2026: the 7 s recording was over, and the camera long back.) Without that
# view's script and its --summary file, campy-live-view as campy-acquire starts it
WATCHED = """
import os, sys, time
view, summary = sys.argv[2:] or (None, None)
sys.argv = ['campy-acquire', sys.argv[1]]
from campy import acquireview, children
from campy.cameras import emu
args, start, go, views = acquireview.Args, acquireview.View.Start, emu.StartClock, []
acquireview.Args = lambda p: args(p) + ['--gui', 'qt', '--priority', 'normal'] + (['--summary', summary] if view else [])
def Popen(command, **options):
	assert command[1:4] == ['-P', '-m', 'campy.liveview'], command
	return children.Child([command[0], view] + command[4:], **options)
def Start(self):
	views.append(self)
	return start(self, popen=Popen) if view else start(self)
acquireview.View.Start = Start
def StartClock(value):
	until = time.monotonic() + 60
	while 'Live feed: ' not in open(views[0].log).read():
		assert time.monotonic() < until, 'the view did not show the live feed within 60 s'
		time.sleep(0.05)
	go(value)
emu.StartClock = StartClock
from campy.campy import Main
Main()
"""


def test_a_camera_unplugged_mid_recording_leaves_the_others_in_the_view(tmp_path):
	# A real recording of 3 emulated cameras, camera 1 unplugged at its 60th frame (3 s in: CAMPY_EMU_FAULTS lost).
	# campy records on with cameras 0 and 2, and so does the view: it says camera 1 is lost, and goes on drawing
	# the others' frames (it used to call one camera's feed ending the recording's end, and drew nothing more).
	# The view closes itself once it has drawn 25 views more after saying so (CLOSES_ITSELF), writes its
	# --summary, and ends the recording: about 8 s in, of 30, so a slow start or slow drawing on a busy computer has 22 s
	# to spare. (It used to close 5 s after it opened: on 27 December 2026, before the first frame had come.) A view that
	# draws no more after the loss never gets there: campy ends it with the recording, and there is no summary
	pytest.importorskip("cv2")
	pytest.importorskip("PyQt5")
	from test_liveviewqt import OFFSCREEN, QtStarts
	if not QtStarts():
		pytest.skip("Qt's offscreen platform does not start here")
	names = ["Camera0", "Camera1", "Camera2"]
	for camera in names:
		(tmp_path / camera).mkdir()
		write_clip(str(tmp_path / camera / "clip.mp4"), frames=7)
	feed = "cu{}".format(os.getpid() % 100000)
	config = tmp_path / "config.yaml"
	config.write_text("\n".join([
		"numCams: 3", 'cameraMake: "emu"', 'videoFolder: "{}"'.format(tmp_path.as_posix()), 'videoFilename: "emuclip.mp4"',
		"frameRate: 20", "recTimeInSec: 30", "chunkLengthInSec: 1", "displayFrameRate: 10",
		'pixelFormatInput: "gray"', 'pixelFormatOutput: "yuv420p"', "gpuID: -1", 'codec: "h264"',
		'preflight: "off"', 'liveFeedName: "{}"'.format(feed), "cameraReconnect: False",
		'stopFile: "{}"'.format((tmp_path / "stop").as_posix()), ""]))
	# (cameraReconnect False: its feed ends, as a camera campy can't open again does; the test below has it back)
	summary = tmp_path / "view_summary.json"
	env = dict(OFFSCREEN, PYTHONPATH=REPO, PYTHONUNBUFFERED="1", CAMPY_EMU_FAULTS="1:lost@60", CLOSES_AFTER="loss")
	for key in (manifest.LAUNCHER_ENV, livefeed.FEED_ENV, "IMAGEIO_FFMPEG_EXE"):
		env.pop(key, None)
	view = tmp_path / "view.py"
	view.write_text(CLOSES_ITSELF)
	proc = subprocess.run([sys.executable, "-c", WATCHED, str(config), str(view), str(summary)], cwd=str(tmp_path), env=env,
		capture_output=True, text=True, timeout=120)
	out = proc.stdout + proc.stderr
	session, = [d for d in tmp_path.iterdir() if re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d", d.name)]
	assert re.search(r"Camera1: the camera is gone, after frame \d+", out), out
	log = (session / "campy-live-view.log").read_text()
	lost = re.search(r"Camera1's feed ended at its frame \d+ while the other cameras record on", log)
	assert lost, log
	assert "The recording ended." not in log, log # not taken for the recording's end
	assert summary.exists(), log # it drew its 25 views after the loss, and closed itself
	assert json.loads(summary.read_text())["frames_alone"] >= 25, log


def test_a_camera_plugged_back_in_comes_back_into_the_view(tmp_path):
	# 3 emulated cameras, camera 1 unplugged at its 20th frame (1 s in) and plugged back in 2 s later
	# (cameraReconnect, the default): the view says it is lost while campy waits for it, then shows it again. The recording
	# begins once the view is up (WATCHED), and the view ends it, about 5 s in, of 30, 25 views after it has the camera back
	pytest.importorskip("cv2")
	pytest.importorskip("PyQt5")
	from test_liveviewqt import OFFSCREEN, QtStarts
	if not QtStarts():
		pytest.skip("Qt's offscreen platform does not start here")
	names = ["Camera0", "Camera1", "Camera2"]
	for camera in names:
		(tmp_path / camera).mkdir()
		write_clip(str(tmp_path / camera / "clip.mp4"), frames=7)
	feed = "cr{}".format(os.getpid() % 100000)
	config = tmp_path / "config.yaml"
	config.write_text("\n".join([
		"numCams: 3", 'cameraMake: "emu"', 'videoFolder: "{}"'.format(tmp_path.as_posix()), 'videoFilename: "emuclip.mp4"',
		"frameRate: 20", "recTimeInSec: 30", "chunkLengthInSec: 1", "displayFrameRate: 10",
		'pixelFormatInput: "gray"', 'pixelFormatOutput: "yuv420p"', "gpuID: -1", 'codec: "h264"',
		'preflight: "off"', 'liveFeedName: "{}"'.format(feed),
		'stopFile: "{}"'.format((tmp_path / "stop").as_posix()), ""]))
	summary = tmp_path / "view_summary.json"
	env = dict(OFFSCREEN, PYTHONPATH=REPO, PYTHONUNBUFFERED="1", CAMPY_EMU_FAULTS="1:lost@20+2", CLOSES_AFTER="back")
	for key in (manifest.LAUNCHER_ENV, livefeed.FEED_ENV, "IMAGEIO_FFMPEG_EXE"):
		env.pop(key, None)
	view = tmp_path / "view.py"
	view.write_text(CLOSES_ITSELF)
	proc = subprocess.run([sys.executable, "-c", WATCHED, str(config), str(view), str(summary)], cwd=str(tmp_path), env=env,
		capture_output=True, text=True, timeout=120)
	out = proc.stdout + proc.stderr
	assert proc.returncode == 0, out
	assert re.search(r"Camera1: back, plugged in again after \d+\.\d s", out), out
	session, = [d for d in tmp_path.iterdir() if re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d", d.name)]
	log = (session / "campy-live-view.log").read_text()
	lost = re.search(r"Camera1's feed stopped at its frame \d+ while the other cameras record on \(unplugged: campy "
		r"waits for it to be plugged back in\)", log)
	back = re.search(r"Camera1 is back: its frames are shown again, from frame \d+", log)
	assert lost and back and lost.start() < back.start(), log
	assert "The recording ended." not in log, log # its 25 views since it had the camera back were drawn, and it closed itself
	assert summary.exists(), log
