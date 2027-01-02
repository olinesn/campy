"""
Each run of campy-acquire records into a new folder inside videoFolder,
named by the date and time (sessionFolder). And a recording never replaces
one: with sessionFolder False, campy-acquire stops before recording when any
file it would write is already there, whatever preflight is set to, and a
camera process refuses on its own. The old files stay byte for byte.
"""

import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

import numpy as np
import pytest
import imageio_ffmpeg

from campy import configurator, newfiles, writer
from campy.cameras import unicam
from test_failures import FakeCamera, CameraProcess, fake_write_frames, params as camera_params
from test_devicewatch import Rig as DevicesRig
from test_emu import write_clip

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CAMERA_FILES = ("0.mp4", "frametimes.npy", "hosttimes.npy", "frametimes.mat", "metadata.csv",
	"ratcam_frames.csv", "ratcam_sync.csv")


def config(tmp_path, folder, preflight="off", recTimeInSec=1, name="config.yaml", session=False, video="0.mp4"):
	# Two simulated RatCams: every file a recording writes, a RatCam's logs too.
	# Into folder itself (sessionFolder False), unless session. Paths in single
	# quotes: YAML reads a Windows path's backslashes in double quotes as escapes.
	path = tmp_path / name
	path.write_text("\n".join([
		"videoFolder: '{}'".format(folder), 'videoFilename: "{}"'.format(video), "recTimeInSec: {}".format(recTimeInSec),
		"numCams: 2", 'cameraNames: ["EyeA", "EyeB"]', 'cameraMake: "ratcam"', 'ratcamPorts: ["sim", "sim"]',
		"frameRate: 30", "frameWidth: 160", "frameHeight: 120", "cameraExposureTimeInUs: 3000", "gpuID: -1",
		'pixelFormatOutput: "yuv420p"', "displayFrameRate: 0", 'preflight: "{}"'.format(preflight),
		'ffmpegLogLevel: "warning"', "capacityFile: '{}'".format(tmp_path / "none.json"),
		"sessionFolder: {}".format(session), ""]))
	return path


def start(tmp_path, config_path, env=None, args=()):
	code = "import sys; sys.argv = ['campy-acquire'] + sys.argv[1:]; from campy.campy import Main; Main()"
	env = dict(dict(os.environ, PYTHONPATH=REPO, PYTHONUNBUFFERED="1"), **(env or {}))
	return subprocess.Popen([sys.executable, "-c", code, str(config_path)] + list(args), cwd=str(tmp_path), env=env,
		stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def acquire(tmp_path, config_path, env=None, timeout=120, args=()):
	campy = start(tmp_path, config_path, env, args)
	try:
		out, _ = campy.communicate(timeout=timeout)
	finally:
		if campy.poll() is None:
			campy.kill()
	return campy.returncode, out


def snapshot(folder):
	# Every file under folder: its path relative to folder, and its contents' hash
	found = {}
	for root, _, files in os.walk(folder):
		for name in files:
			path = os.path.join(root, name)
			with open(path, "rb") as f:
				found[os.path.relpath(path, folder)] = hashlib.sha256(f.read()).hexdigest()
	return found


def recorded(folder, names=("EyeA", "EyeB"), video="", filename="0.mp4"):
	# A whole recording: every camera's files, none empty, and its video's
	# frames. video: the folder its video (filename) is in, in the camera's
	for name in names:
		for file in CAMERA_FILES:
			if file == "0.mp4":
				file = os.path.join(video, filename)
			path = os.path.join(folder, name, file)
			assert os.path.getsize(path) > 0, (name, file)
		with open(os.path.join(folder, name, "metadata.csv")) as f:
			meta = dict(csv.reader(f))
		assert int(meta["framesWritten"]) > 0
		assert imageio_ffmpeg.count_frames_and_secs(os.path.join(folder, name, video, filename))[0] == \
			int(meta["framesWritten"]) == np.load(os.path.join(folder, name, "frametimes.npy")).shape[1]
	assert os.path.getsize(os.path.join(folder, "trigger.json")) > 0


@pytest.fixture
def ratcams():
	pytest.importorskip("nireyecam")


# ------------------------------------------------------------------ a new folder for each run

SESSION = r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(_\d+)?"


def sessions(folder):
	return sorted(d for d in os.listdir(folder) if re.fullmatch(SESSION, d))


def test_each_run_records_into_a_new_folder(tmp_path, first_recording):
	# The same config, run twice, into a videoFolder that already holds a
	# recording of its own (campy 2.1.0rc4's layout): two new folders, each a
	# whole recording, and the old one as it was
	import shutil
	folder = tmp_path / "rec"
	shutil.copytree(first_recording, folder)
	before = snapshot(folder)
	outs = []
	for run in range(2):
		code, out = acquire(tmp_path, config(tmp_path, folder, session=True))
		assert code == 0, out
		outs.append(out)
	made = sessions(folder)
	assert len(made) == 2, made
	for session, out in zip(made, outs):
		assert "Recording into {}\n".format(folder / session) in out
		recorded(str(folder / session))
	after = snapshot(folder)
	assert {k: after[k] for k in before} == before


def test_the_session_folder_is_on_by_default(tmp_path):
	p = configurator.DefaultParams()
	assert p["sessionFolder"] is True and newfiles.SessionFolders(p)


def test_runs_started_in_the_same_second_get_folders_of_their_own(tmp_path):
	p = dict(configurator.DefaultParams(), videoFolder=str(tmp_path / "rec"))
	now = time.mktime((2026, 10, 18, 17, 30, 5, 0, 0, -1))
	made = [newfiles.MakeSessionFolder(p, now) for _ in range(3)]
	assert [os.path.basename(m) for m in made] == ["2026-10-18_17-30-05", "2026-10-18_17-30-05_2",
		"2026-10-18_17-30-05_3"]
	assert all(os.path.isdir(m) and os.path.isabs(m) for m in made)


def test_use_session_keeps_the_configured_folder(tmp_path):
	p = newfiles.UseSession({"videoFolder": "./test"}, "/data/test/2026-10-18_17-30-05")
	assert p == {"videoFolder": "/data/test/2026-10-18_17-30-05", "videoFolderRoot": "./test"}


def test_a_session_run_still_stops_on_two_cameras_with_one_name(tmp_path):
	path = config(tmp_path, tmp_path / "rec", session=True)
	path.write_text(path.read_text().replace('cameraNames: ["EyeA", "EyeB"]', 'cameraNames: ["Eye", "Eye"]'))
	code, out = acquire(tmp_path, path)
	assert code == 1, out
	assert "Eye and Eye would both write" in out
	assert not (tmp_path / "rec").exists()


# ------------------------------------------------------------------ calibration videos

@pytest.mark.parametrize("name, calibration", [
	("0-calibration.mp4", True), ("Calibration.mp4", True), ("0_CALIBRATION_board.mkv", True),
	("0.mp4", False), ("calib.mp4", False)])
def test_a_calibration_video_has_calibration_in_its_name(name, calibration):
	assert newfiles.Calibration({"videoFilename": name}) == calibration


def test_a_calibration_video_goes_into_calibration_images():
	p = dict(configurator.DefaultParams(), videoFolder=os.path.join("data", "test"), cameraName="Camera0",
		videoFilename="0-calibration.mp4")
	assert newfiles.VideoPath(p) == os.path.join("data", "test", "Camera0", "calibration_images", "0-calibration.mp4")
	assert newfiles.CameraFiles(p)[1:] == [os.path.join("data", "test", "Camera0", name)
		for name in ("frametimes.npy", "hosttimes.npy", "frametimes.mat", "metadata.csv")]
	# A folder named calibration does not make one
	p.update(videoFolder=os.path.join("data", "calibration"), videoFilename="0.mp4")
	assert newfiles.VideoPath(p) == os.path.join("data", "calibration", "Camera0", "0.mp4")


def test_calibration_cameras_with_one_video_name_per_camera():
	p = configurator.FillCameraLists(dict(configurator.DefaultParams(), numCams=3,
		videoFilename=["0.mp4", "1-calibration.mp4", "2-Calibration.mp4"]))
	assert newfiles.CalibrationCameras(p) == ["Camera1", "Camera2"]
	assert newfiles.CalibrationCameras(dict(p, videoFilename="0.mp4")) == []


@pytest.mark.parametrize("session", [True, False], ids=["session", "folder itself"])
def test_calibration_videos_are_recorded_as_luc3d_and_sleap_anipose_expect(tmp_path, ratcams, session):
	# <camera>/calibration_images/<video>, the camera's other files beside it
	from campy import calibrate, post
	folder = tmp_path / "rec"
	code, out = acquire(tmp_path, config(tmp_path, folder, session=session, video="0-calibration.mp4"))
	assert code == 0, out
	assert "Calibration video (\"calibration\" in videoFilename) for EyeA, EyeB: each goes into " \
		"<camera>{0}calibration_images{0}.\n".format(os.sep) in out
	# Its own folder is marked as a calibration's: <date_time>_calibration, and session.json says so too
	run = folder / calibrations(folder)[0] if session else folder
	assert not session or sessions(folder) == []
	recorded(str(run), video="calibration_images", filename="0-calibration.mp4")
	for name in ("EyeA", "EyeB"):
		assert os.listdir(run / name / "calibration_images") == ["0-calibration.mp4"]
		assert not (run / name / "0-calibration.mp4").exists()
	import json
	assert json.loads((run / "session.json").read_text())["calibrationRecording"] is True
	assert "labelCalibrationFolder not set: since " in out # a changed default (campy/defaults.py)
	# What reads it next finds it as campy-acquire left it: calibrat3's step (campy-calibrate) its videos, and the copy
	# step keeps its name
	assert sorted(calibrate.CalibrationVideos(str(run))) == ["EyeA", "EyeB"]
	assert os.path.basename(post.CopyDest(str(run), str(tmp_path / "share"))[0]) == run.name


CALIBRATION = r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d_calibration(_\d+)?"


def calibrations(folder):
	return sorted(d for d in os.listdir(folder) if re.fullmatch(CALIBRATION, d))


def test_a_calibration_recordings_folder_is_marked_as_one(tmp_path):
	# Any camera's videoFilename with "calibration" in it: <date_time>_calibration, which still sorts by its date and
	# time beside the recordings and older calibrations; two in one second get _2
	p = dict(configurator.DefaultParams(), videoFolder=str(tmp_path / "rec"), videoFilename="calibration.mp4")
	now = time.mktime((2026, 12, 18, 14, 30, 5, 0, 0, -1))
	made = [newfiles.MakeSessionFolder(p, now) for _ in range(2)]
	assert [os.path.basename(m) for m in made] == ["2026-12-18_14-30-05_calibration", "2026-12-18_14-30-05_calibration_2"]
	one = dict(p, videoFolder=str(tmp_path / "one"), videoFilename=["0.mp4", "1-Calibration.mp4"])
	assert os.path.basename(newfiles.MakeSessionFolder(one, now)) == "2026-12-18_14-30-05_calibration"
	# A recording's is as before, and labelCalibrationFolder False leaves the mark off
	for other in (dict(p, videoFilename="0.mp4"), dict(p, labelCalibrationFolder=False)):
		other["videoFolder"] = str(tmp_path / "other{}".format(len(os.listdir(tmp_path))))
		name = os.path.basename(newfiles.MakeSessionFolder(other, now))
		assert name == "2026-12-18_14-30-05"
	assert configurator.DefaultParams()["labelCalibrationFolder"] is True
	# A videoFolder named calibration doesn't make its recordings calibrations: their own videos do
	assert not newfiles.CalibrationRecording({"videoFolder": os.path.join("data", "calibration"), "videoFilename": "0.mp4"})
	assert newfiles.CalibrationNames(["0.mp4", "1-Calibration.mp4"]) and not newfiles.CalibrationNames("0.mp4")


def test_the_changed_default_is_said_only_for_a_calibration_recording():
	from campy import defaults
	cam = lambda video: {"cameras": [{"videoFilename": video, "cameraMake": "emu"}]}
	said = lambda video: [c.key for c in defaults.Relied({}, {}, cam(video)) if c.key == "labelCalibrationFolder"]
	assert said("calibration.mp4") == ["labelCalibrationFolder"] and said("D:\\calibration\\0.mp4") == []
	assert said("0.mp4") == [] and said("2-Calibration.mp4") == ["labelCalibrationFolder"]
	assert [c.key for c in defaults.Relied({}, {"labelCalibrationFolder": "config"}, cam("calibration.mp4"))
		if c.key == "labelCalibrationFolder"] == []


def test_a_calibration_video_never_replaces_one(tmp_path):
	folder = tmp_path / "rec"
	video = folder / "EyeA" / "calibration_images" / "0-calibration.mp4"
	video.parent.mkdir(parents=True)
	video.write_bytes(b"an earlier calibration")
	code, out = acquire(tmp_path, config(tmp_path, folder, video="0-calibration.mp4"))
	assert code == 1, out
	assert "These files are there:\n  {}\n".format(os.path.join("EyeA", "calibration_images", "0-calibration.mp4")) in out
	assert snapshot(folder) == {os.path.join("EyeA", "calibration_images", "0-calibration.mp4"):
		hashlib.sha256(b"an earlier calibration").hexdigest()}


# ------------------------------------------------------------------ a new folder records as before

@pytest.mark.parametrize("made", [False, True], ids=["missing", "empty"])
def test_a_new_or_empty_folder_records_as_before(tmp_path, ratcams, made):
	folder = tmp_path / "rec"
	if made:
		folder.mkdir()
	code, out = acquire(tmp_path, config(tmp_path, folder))
	assert code == 0, out
	assert "already holds a recording" not in out
	recorded(str(folder))
	# Nothing else, and nothing left empty
	expected = {os.path.join(name, file) for name in ("EyeA", "EyeB") for file in CAMERA_FILES} | {"trigger.json",
		"session.json", "alerts.log"}
	assert set(snapshot(folder)) == expected


# ------------------------------------------------------------------ a second recording into the same folder

@pytest.fixture(scope="module")
def first_recording(tmp_path_factory):
	# One recording, kept: each test copies it
	pytest.importorskip("nireyecam")
	tmp_path = tmp_path_factory.mktemp("first")
	code, out = acquire(tmp_path, config(tmp_path, tmp_path / "rec"))
	assert code == 0, out
	return tmp_path / "rec"


@pytest.mark.parametrize("preflight", ["error", "warn", "off"])
def test_a_second_recording_into_the_same_folder_stops_before_recording(tmp_path, first_recording, preflight):
	# The Dell Pro Max Slim FCS1250, 2026-10-18: the second replaced the first's video,
	# frametimes.npy, hosttimes.npy and metadata.csv, without a word
	import shutil
	folder = tmp_path / "rec"
	shutil.copytree(first_recording, folder)
	before = snapshot(folder)
	code, out = acquire(tmp_path, config(tmp_path, folder, preflight=preflight))
	assert code == 1, out
	assert snapshot(folder) == before
	assert "Stopped before recording: {} already holds a recording, and campy never replaces one. These files are " \
		"there:\n".format(folder) in out
	assert "  trigger.json, session.json, alerts.log\n" in out
	for name in ("EyeA", "EyeB"):
		assert "  {}{}{}\n".format(name, os.sep, ", ".join(CAMERA_FILES)) in out
	assert "Record into a new folder (--videoFolder, or videoFolder in the config), or move this one away first.\n" in out
	# Before anything opened: no launch check, no camera
	assert "Launch check" not in out and "Opened" not in out


@pytest.mark.parametrize("existing", [os.path.join("EyeB", file) for file in CAMERA_FILES] +
	["trigger.json", "session.json", "alerts.log", os.path.join("EyeB", "segments.csv"),
	os.path.join("EyeB", "0.part2.mp4")])
@pytest.mark.parametrize("preflight", ["error", "warn", "off"])
def test_any_one_file_already_there_stops_the_recording(tmp_path, existing, preflight):
	# Only that one file there, of an earlier recording; campy stops before
	# it looks for a camera, so no RatCam is needed
	folder = tmp_path / "rec"
	path = folder / existing
	path.parent.mkdir(parents=True)
	path.write_bytes(b"an earlier recording's " + existing.encode())
	code, out = acquire(tmp_path, config(tmp_path, folder, preflight=preflight))
	assert code == 1, out
	assert snapshot(folder) == {existing: hashlib.sha256(b"an earlier recording's " + existing.encode()).hexdigest()}
	assert "These files are there:\n  {}\n".format(existing) in out
	assert "Launch check" not in out


def test_a_new_videoFolder_on_the_command_line_records(tmp_path, first_recording):
	# What the message says to do: the config's folder holds a recording, the
	# one given on the command line is new
	before = snapshot(first_recording)
	code, out = acquire(tmp_path, config(tmp_path, first_recording), args=["--videoFolder", str(tmp_path / "rec2")])
	assert code == 0, out
	recorded(str(tmp_path / "rec2"))
	assert snapshot(first_recording) == before


# ------------------------------------------------------------------ campy-session's folder, its devices' alerts in it

def emu_config(tmp_path):
	# One emulated camera for 1 s, its clip in <tmp_path>/Camera0: the configured videoFolder, where it is read from
	# (videoFolderRoot) when the recording goes into a folder it was given (sessionPath), as campy-session gives one
	(tmp_path / "Camera0").mkdir()
	write_clip(str(tmp_path / "Camera0" / "clip.mp4"), frames=10)
	path = tmp_path / "emu.yaml"
	path.write_text("\n".join([
		"videoFolder: '{}'".format(tmp_path), 'videoFilename: "emuclip.mp4"', "recTimeInSec: 1", "numCams: 1",
		'cameraNames: ["Camera0"]', 'cameraMake: "emu"', "frameRate: 30", "chunkLengthInSec: 100", "gpuID: -1",
		'pixelFormatInput: "gray"', 'pixelFormatOutput: "yuv420p"', 'codec: "h264"', "displayFrameRate: 0",
		'preflight: "off"', 'ffmpegLogLevel: "warning"', "alertDiskFreeGB: 1",
		"capacityFile: '{}'".format(tmp_path / "none.json"), ""]))
	return path


def emu_recorded(folder):
	# The emulated camera's whole recording in folder
	with open(folder / "Camera0" / "metadata.csv") as f:
		meta = dict(csv.reader(f))
	assert int(meta["framesWritten"]) > 0
	assert imageio_ffmpeg.count_frames_and_secs(str(folder / "Camera0" / "emuclip.mp4"))[0] == int(meta["framesWritten"])
	assert os.path.getsize(folder / "trigger.json") > 0


def devices_watch(tmp_path):
	# campy-session's devices' watch (campy/devicewatch.py: tests/test_devicewatch.py's made-up Pico and SpikeGLX, on
	# an injected clock), on the folder campy-session made for the recording: it starts it as it starts campy-acquire
	# (Session.Record), and gives campy-acquire that folder (--sessionPath)
	rig = DevicesRig(tmp_path, video=True)
	rig.watch.Start()
	rig.devices.Start()
	return rig


def device_alert(rig):
	# The Pico's program gone: the watch's critical alert, written into the folder where the watch writes it
	rig.devices.Pico(alive=False)
	rig.Run(2)
	assert rig.channel.texts[-1].startswith(":red_circle: *Test rig*: The Pico's program (chronic_control.py) stopped")


def alert_keys(path):
	# The alerts raised (not the lines that say one went out: they have no text of their own)
	return [e["key"] for e in map(json.loads, path.read_text().splitlines()) if e["event"] == "problem" and e["text"]]


def test_a_device_alert_before_campy_acquire_checks_its_folder_is_no_earlier_recording(tmp_path):
	# An alert of the devices' watch can come before campy-acquire has checked its folder: the watch starts as
	# campy-acquire does. It went into alerts.log, one of campy-acquire's own files, until December 2026, so
	# campy-acquire stopped: "Stopped before recording: ... already holds a recording, and campy never replaces one"
	# (seen while speeding up the tests, pull request 680). The watch has a log of its own now, and the recording goes on
	rig = devices_watch(tmp_path)
	device_alert(rig)
	code, out = acquire(tmp_path, emu_config(tmp_path), args=["--sessionPath", str(rig.folder)])
	assert code == 0, out
	assert "already holds a recording" not in out
	emu_recorded(rig.folder)
	# Each watch's alerts in its own log: the devices' as they were; the recording watch's alerts.log, its own
	assert alert_keys(rig.folder / "alerts-devices.log") == ["pico/ended"]
	assert os.path.getsize(rig.folder / "alerts.log") > 0 and "pico/ended" not in alert_keys(rig.folder / "alerts.log")


def test_an_earlier_recordings_alerts_log_still_stops_the_recording(tmp_path):
	# What stays: campy-acquire's own alerts.log, left by an earlier recording into the folder with its other files
	# moved away, still stops a new one. The devices' watch's log beside it is no file of the recording's, so the
	# message lists only alerts.log
	rig = devices_watch(tmp_path)
	config_path = emu_config(tmp_path)
	code, out = acquire(tmp_path, config_path, args=["--sessionPath", str(rig.folder)])
	assert code == 0, out
	(tmp_path / "moved").mkdir()
	for name in os.listdir(rig.folder):
		if name != "alerts.log":
			shutil.move(str(rig.folder / name), str(tmp_path / "moved" / name))
	device_alert(rig)
	before = snapshot(rig.folder)
	code, out = acquire(tmp_path, config_path, args=["--sessionPath", str(rig.folder)])
	assert code == 1, out
	assert "Stopped before recording: {} already holds a recording, and campy never replaces one. These files are " \
		"there:\n  alerts.log\n".format(rig.folder) in out
	assert snapshot(rig.folder) == before


# ------------------------------------------------------------------ two campys at once

def test_a_second_campy_while_the_first_records(tmp_path, ratcams):
	folder = tmp_path / "rec"
	first = start(tmp_path, config(tmp_path, folder, recTimeInSec=6))
	try:
		# Once the first is recording
		deadline = time.monotonic() + 60
		while not (folder / "EyeB" / "ratcam_frames.csv").exists() or \
				not os.path.getsize(folder / "EyeB" / "ratcam_frames.csv"):
			assert first.poll() is None and time.monotonic() < deadline, first.communicate()[0]
			time.sleep(0.1)
		code, out = acquire(tmp_path, config(tmp_path, folder, name="second.yaml"))
		assert code == 1, out
		assert "already holds a recording, and campy never replaces one" in out
		first_out, _ = first.communicate(timeout=60)
	finally:
		if first.poll() is None:
			first.kill()
	assert first.returncode == 0, first_out
	recorded(str(folder))
	with open(folder / "EyeA" / "metadata.csv") as f:
		assert dict(csv.reader(f))["framesWritten"] == "180" # all 6 s


def test_of_two_campys_claiming_one_folder_only_one_gets_it(tmp_path):
	# Both found the folder new (Check), and then claim it: the second stops,
	# and leaves the first's files as they are
	p = configurator.FillCameraLists(dict(configurator.DefaultParams(), videoFolder=str(tmp_path / "rec"),
		numCams=2, cameraMake="ratcam"))
	newfiles.Check(p)
	newfiles.Check(p)
	claimed = newfiles.Claim(p)
	assert sorted(path for path, n in claimed) == sorted(path for path, n in newfiles.RecordingFiles(p))
	(tmp_path / "rec" / "Camera1" / "metadata.csv").write_text("the first campy's")
	before = snapshot(tmp_path / "rec")
	with pytest.raises(newfiles.WouldOverwrite, match="already holds a recording"):
		newfiles.Claim(p)
	assert snapshot(tmp_path / "rec") == before


def test_a_claim_that_fails_removes_only_what_it_made(tmp_path):
	p = configurator.FillCameraLists(dict(configurator.DefaultParams(), videoFolder=str(tmp_path / "rec"),
		numCams=2, cameraMake="ratcam"))
	last = newfiles.RecordingFiles(p)[-1][0] # Camera1's ratcam_sync.csv: made after all the others
	os.makedirs(os.path.dirname(last))
	with open(last, "wb") as f: # bytes: in text mode Windows writes \r\n
		f.write(b"pulse,t_us,host_ns\n")
	with pytest.raises(newfiles.WouldOverwrite) as e:
		newfiles.Claim(p)
	assert snapshot(tmp_path / "rec") == {os.path.join("Camera1", "ratcam_sync.csv"):
		hashlib.sha256(b"pulse,t_us,host_ns\n").hexdigest()}
	assert "These files are there:\n  Camera1{}ratcam_sync.csv\n".format(os.sep) in str(e.value)


@pytest.mark.parametrize("left", ["segments.csv", "0.part2.mp4", "0.part12.mp4"])
def test_an_earlier_recordings_segments_or_later_part_stops_the_recording(tmp_path, left):
	# segments.csv and the later parts (0.part2.mp4, ...) a recording writes
	# only after an ffmpeg restart, so they are not claimed up front; one
	# left from an earlier recording (its other files moved away) stops the
	# new one all the same: else a recording without a restart would have the
	# old segments.csv, whose lost frames come out of its own rows, and one
	# with a restart would find its part taken
	p = configurator.FillCameraLists(dict(configurator.DefaultParams(), videoFolder=str(tmp_path), numCams=1,
		cameraNames=["Camera0"], videoFilename="0.mp4", sessionFolder=False))
	(tmp_path / "Camera0").mkdir()
	(tmp_path / "Camera0" / left).write_bytes(b"an earlier recording's " + left.encode())
	before = snapshot(tmp_path)
	listed = "These files are there:\n  Camera0{}{}\n".format(os.sep, left)
	with pytest.raises(newfiles.WouldOverwrite) as e:
		newfiles.Check(p)
	assert listed in str(e.value)
	with pytest.raises(newfiles.WouldOverwrite) as e:
		newfiles.Claim(p)
	assert listed in str(e.value)
	assert snapshot(tmp_path) == before # Claim made nothing, or removed what it made
	with pytest.raises(newfiles.WouldOverwrite, match=re.escape(left)):
		newfiles.CheckCamera(configurator.CameraParams(p, 0))


@pytest.mark.parametrize("left", ["alignment.json", os.path.join("Camera0", "aligned.csv")])
def test_an_earlier_recordings_alignment_stops_the_recording_and_is_named(tmp_path, left):
	# campy-align's files, left once the recording's own were moved away: the new recording's frames are numbered 1, 2, 3,
	# ... too, so what reads aligned.csv (scripts included) would take it for the new one's. post.json is named with them
	p = configurator.FillCameraLists(dict(configurator.DefaultParams(), videoFolder=str(tmp_path), numCams=1,
		cameraNames=["Camera0"], videoFilename="0.mp4", sessionFolder=False))
	(tmp_path / "Camera0").mkdir()
	(tmp_path / "logs").mkdir()
	(tmp_path / left).write_text("an earlier recording's")
	(tmp_path / "logs" / "post.json").write_text("{}")
	before = snapshot(tmp_path)
	for refuses in (newfiles.Check, newfiles.Claim):
		with pytest.raises(newfiles.WouldOverwrite) as e:
			refuses(p)
		assert os.path.basename(left) in str(e.value) and "  logs{}post.json".format(os.sep) in str(e.value)
	assert snapshot(tmp_path) == before


def test_post_json_alone_does_not_stop_a_recording(tmp_path):
	# A start that recorded nothing leaves one (its steps skipped), and the next goes into the same folder. It is set aside:
	# its id would let the new recording be copied over the earlier one's copy
	p = configurator.FillCameraLists(dict(configurator.DefaultParams(), videoFolder=str(tmp_path), numCams=1,
		cameraNames=["Camera0"], videoFilename="0.mp4", sessionFolder=False))
	(tmp_path / "logs").mkdir()
	(tmp_path / "logs" / "post.json").write_text("{}")
	newfiles.Check(p)
	assert (tmp_path / "logs" / "post.json").exists() # Check changes nothing
	newfiles.Release(newfiles.Claim(p))
	assert os.listdir(tmp_path / "logs") == ["post.earlier.json"]


def test_a_post_json_that_cannot_be_set_aside_stops_the_recording(tmp_path, monkeypatch):
	(tmp_path / "logs").mkdir()
	(tmp_path / "logs" / "post.json").write_text("{}")

	def held(src, dst):
		raise PermissionError(13, "in use")
	monkeypatch.setattr(newfiles.os, "replace", held)
	with pytest.raises(newfiles.WouldOverwrite, match="couldn't be renamed"):
		newfiles.SetPostAside(str(tmp_path))


def test_an_earlier_calibrations_coverage_is_not_the_new_recordings(tmp_path, monkeypatch):
	# Without a folder for each recording: the new one's viewer and the panel would say "record again" of it from the start.
	# Its board.toml stays: it is the board calibrat3 will look for
	from campy import boardcoverage
	p = configurator.FillCameraLists(dict(configurator.DefaultParams(), videoFolder=str(tmp_path), numCams=1,
		cameraNames=["Camera0"], videoFilename="calibration.mp4", sessionFolder=False))
	report = {"enough": False, "says": "Record this calibration again: Camera0 lost frames.", "missing": [], "again": True,
		"lost": [{"camera": "Camera0", "frames": 1, "at_s": 3.0}]}
	(tmp_path / boardcoverage.FILE).write_text(json.dumps(report))
	(tmp_path / "board.toml").write_text("board_x = 14\n")
	assert boardcoverage.ReadReport(tmp_path)["again"]
	newfiles.Release(newfiles.Claim(p))
	assert boardcoverage.ReadReport(tmp_path) is None and (tmp_path / "board.toml").exists()
	assert json.loads((tmp_path / "calibration_coverage.earlier.json").read_text()) == report
	# One that can't be renamed stops no recording
	(tmp_path / boardcoverage.FILE).write_text(json.dumps(report))
	real, waits = newfiles.os.replace, []

	def held(src, dst):
		if str(src).endswith(boardcoverage.FILE):
			raise PermissionError(13, "in use")
		real(src, dst)
	monkeypatch.setattr(newfiles.os, "replace", held)
	monkeypatch.setattr(newfiles.time, "sleep", waits.append)
	newfiles.Release(newfiles.Claim(p))
	assert len(waits) == 10


def test_other_videos_parts_do_not_stop_the_recording(tmp_path):
	# Only the camera's own video's parts: another video's (1.part2.mp4) is
	# some other file
	p = configurator.FillCameraLists(dict(configurator.DefaultParams(), videoFolder=str(tmp_path), numCams=1,
		cameraNames=["Camera0"], videoFilename="0.mp4", sessionFolder=False))
	(tmp_path / "Camera0").mkdir()
	for name in ("1.part2.mp4", "0.part2.avi", "0.joined.mp4"):
		(tmp_path / "Camera0" / name).write_bytes(b"other")
	newfiles.Check(p)
	newfiles.CheckCamera(configurator.CameraParams(p, 0))
	newfiles.Release(newfiles.Claim(p))


def test_release_removes_only_empty_files(tmp_path):
	empty, full = tmp_path / "empty", tmp_path / "full"
	empty.write_bytes(b"")
	full.write_bytes(b"frames")
	newfiles.Release([(str(empty), 0), (str(full), 0), (str(tmp_path / "gone"), None)])
	assert not empty.exists() and full.read_bytes() == b"frames"


def test_two_cameras_with_one_name_would_write_the_same_files(tmp_path):
	p = configurator.FillCameraLists(dict(configurator.DefaultParams(), videoFolder=str(tmp_path),
		numCams=2, cameraNames=["Eye", "Eye"]))
	with pytest.raises(newfiles.WouldOverwrite, match="Eye and Eye would both write .*0.mp4. Give each camera "
			"its own name"):
		newfiles.Check(p)


# ------------------------------------------------------------------ the camera process refuses on its own

# Imported by every Python process the test starts: campy-acquire's own
# check and claim skipped, as if the files had come after them
SKIP_HOOK = """
import multiprocessing
if multiprocessing.current_process().name == "MainProcess":
	from campy import newfiles
	newfiles.Check = lambda params: None
	newfiles.Claim = lambda params: []
"""


def test_a_camera_process_refuses_files_already_there(tmp_path, ratcams):
	hook = tmp_path / "hook"
	hook.mkdir()
	(hook / "sitecustomize.py").write_text(SKIP_HOOK)
	folder = tmp_path / "rec"
	(folder / "EyeA").mkdir(parents=True)
	(folder / "EyeA" / "metadata.csv").write_text("an earlier recording's")
	(folder / "EyeB").mkdir()
	(folder / "EyeB" / "0.mp4").write_bytes(b"an earlier recording's video")
	before = snapshot(folder)
	code, out = acquire(tmp_path, config(tmp_path, folder), env=dict(PYTHONPATH=os.pathsep.join([str(hook), REPO])))
	assert code == 1, out
	# The old files as they were; only trigger.json, saying neither camera was ready, and
	# session.json and alerts.log are new
	after = snapshot(folder)
	assert set(after) == set(before) | {"trigger.json", "session.json", "alerts.log"} and {k: after[k] for k in before} == before
	for name, file in (("EyeA", "metadata.csv"), ("EyeB", "0.mp4")):
		assert "{}: not recording: {} already holds a recording, and campy never replaces one:\n  {}{}{}\n".format(
			name, folder, name, os.sep, file) in out
	# Neither opened its camera, nor started an ffmpeg
	assert "Opened" not in out
	assert "0 of 2 cameras are ready. Not ready: " in out # in the order they said so
	assert "EyeA (its files are already there)" in out and "EyeB (its files are already there)" in out
	assert "2 of 2 cameras did not record to the end:\n" in out


def test_check_camera(tmp_path):
	p = camera_params(tmp_path, cameraMake="ratcam")
	newfiles.CheckCamera(p) # nothing there
	os.makedirs(tmp_path / "Camera0")
	(tmp_path / "Camera0" / "ratcam_sync.csv").write_bytes(b"")
	newfiles.CheckCamera(p) # campy's own, empty (Claim)
	(tmp_path / "Camera0" / "ratcam_sync.csv").write_bytes(b"pulse")
	with pytest.raises(newfiles.WouldOverwrite, match="ratcam_sync.csv"):
		newfiles.CheckCamera(p)


@pytest.mark.parametrize("existing", ["0.mp4", "frametimes.npy", "hosttimes.npy", "frametimes.mat", "metadata.csv"])
def test_a_camera_writes_over_no_file(tmp_path, monkeypatch, existing):
	# The camera's own writers, without campy-acquire's checks before them:
	# each refuses a file that holds something
	folder = tmp_path / "Camera0"
	folder.mkdir()
	(folder / existing).write_bytes(b"an earlier recording's")
	started = []
	monkeypatch.setattr(writer, "write_frames", lambda *a, **k: started.append(1) or fake_write_frames()(*a, **k))
	run = CameraProcess(monkeypatch, camera_params(tmp_path), FakeCamera())
	run.Run()
	assert (folder / existing).read_bytes() == b"an earlier recording's"
	if existing == "0.mp4":
		assert not started # no ffmpeg
		assert run.recording.videoError.startswith("not recording: ")


def test_a_file_this_process_wrote_it_may_write_again(tmp_path):
	path = str(tmp_path / "metadata.csv")
	with newfiles.Open(path, "w") as f:
		f.write("as the camera starts")
	with newfiles.Open(path, "w") as f:
		f.write("with the totals")
	assert open(path).read() == "with the totals"
	other = tmp_path / "other.csv"
	other.write_text("someone else's")
	with pytest.raises(newfiles.WouldOverwrite):
		newfiles.Open(str(other), "w")
	assert other.read_text() == "someone else's"


def test_a_file_written_whole_is_moved_into_place_or_left_as_it_was(tmp_path):
	# Replace: written beside it and moved in once closed. A write that fails
	# leaves the file this process wrote before, whole, and nothing beside it
	path = str(tmp_path / "metadata.csv")
	with newfiles.Replace(path, "w") as f:
		f.write("as the camera starts")
	with pytest.raises(OSError):
		with newfiles.Replace(path, "w") as f:
			f.write("with the to")
			raise OSError(28, "No space left on device")
	assert open(path).read() == "as the camera starts"
	assert os.listdir(str(tmp_path)) == ["metadata.csv"]
	with newfiles.Replace(path, "w") as f:
		f.write("with the totals")
	assert open(path).read() == "with the totals"
	# Like Open: an empty one (Claim's) it takes; one holding anything it did not write, it refuses and leaves
	empty = tmp_path / "frametimes.mat"
	empty.write_bytes(b"")
	with newfiles.Replace(str(empty), "wb") as f:
		f.write(b"whole")
	assert empty.read_bytes() == b"whole"
	other = tmp_path / "Camera1.csv"
	other.write_text("an earlier recording's")
	with pytest.raises(newfiles.WouldOverwrite):
		with newfiles.Replace(str(other), "w") as f:
			f.write("this one's")
	assert other.read_text() == "an earlier recording's"
	assert sorted(os.listdir(str(tmp_path))) == ["Camera1.csv", "frametimes.mat", "metadata.csv"]


def test_the_encode_tools_open_writers_as_before(tmp_path):
	# campy-encode-sweep and campy-encode-quality write into folders of their
	# own (mkdtemp), through OpenWriter without new: it claims nothing
	p = camera_params(tmp_path)
	os.makedirs(tmp_path / "Camera0")
	(tmp_path / "Camera0" / "0.mp4").write_bytes(b"a sweep's earlier stream")
	ffmpeg, _, _ = writer.OpenWriter(p, [])
	ffmpeg.close()
	(tmp_path / "Camera0" / "1.mp4").write_bytes(b"an earlier recording's video")
	with pytest.raises(newfiles.WouldOverwrite, match="1.mp4 is already there"):
		writer.OpenWriter(dict(p, videoFilename="1.mp4"), [], new=True)
	assert (tmp_path / "Camera0" / "1.mp4").read_bytes() == b"an earlier recording's video"


def test_an_earlier_recordings_lab_times_are_found_in_a_folder_with_brackets_in_its_name(tmp_path):
	# [ ] in a path are a pattern's to glob: the files weren't found, and the new recording would have gone beside them
	folder = tmp_path / "mouse[3]"
	folder.mkdir()
	(folder / "Camera0_labtime.csv").write_text("frame,lab_s\n")
	params = {"videoFolder": str(folder), "numCams": 1, "cameraNames": ["Camera0"], "videoFilename": "0.mp4"}
	assert newfiles.MadeFiles(params) == [str(folder / "Camera0_labtime.csv")]
