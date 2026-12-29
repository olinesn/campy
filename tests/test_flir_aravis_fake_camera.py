"""
flirBackend "aravis" through the real Aravis, against Aravis's own fake camera (Aravis.enable_interface("Fake")):
campy's side (campy/cameras/flir_aravis.py) listing it, opening it, making campy's settings, and a whole
campy-acquire recording from it. tests/test_flir_aravis.py tests the same module against a stand-in for Aravis's
Python bindings; these tests run the real bindings, so a call the stand-in answers but Aravis doesn't (a wrong name,
a wrong argument) fails here.

Skipped where Aravis or its Python bindings aren't installed. CI's "Aravis fake camera" job installs Ubuntu's
(gir1.2-aravis-0.8, python3-gi) and sets CAMPY_TEST_ARAVIS=1, which makes a missing Aravis fail, not skip.
"""

import os
import re
import subprocess
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Every process of a recording sees the fake camera: campy's camera processes are spawned (campy/campy.py), so
# each imports this, through PYTHONPATH, before anything else
SITECUSTOMIZE = """\
import gi
gi.require_version("Aravis", "0.8")
from gi.repository import Aravis
Aravis.enable_interface("Fake")
"""


@pytest.fixture
def fake(monkeypatch):
	"""Aravis with its fake camera listed, and campy's FLIR-through-Aravis module; the fake camera's device ID."""
	from aravis_cameras import devices, library
	library.use(None)
	devices.seen.clear()
	try:
		arv = library.aravis()
	except library.AravisMissing as e:
		if os.environ.get("CAMPY_TEST_ARAVIS"):
			pytest.fail(str(e))
		pytest.skip(str(e))
	arv.enable_interface("Fake")
	monkeypatch.delenv("CAMPY_ARAVIS_DEVICES", raising=False)
	from campy.cameras import flir_aravis
	found = [d for d in flir_aravis.GetDeviceList(flir_aravis.LoadSystem({})) if "Fake" in d]
	assert found, "Aravis's fake camera isn't listed"
	yield flir_aravis, found[0]
	devices.seen.clear()


def cam_params(device_id, **values):
	params = {"cameraName": "Camera0", "cameraMake": "flir", "flirBackend": "aravis", "device": device_id,
		"frameWidth": 320, "frameHeight": 240, "pixelFormatInput": "gray", "cameraExposureTimeInUs": 2000,
		"cameraGain": 0, "frameRate": 25, "cameraTrigger": "None", "bufferSize": 20}
	params.update(values)
	return params


def test_the_fake_camera_is_listed_with_a_serial_number(fake):
	flir_aravis, device_id = fake
	serial = flir_aravis.GetSerialNumber(device_id)
	assert serial and serial in device_id # "1" in "Fake_1"


def test_campy_opens_it_and_makes_its_settings(fake, capsys):
	flir_aravis, device_id = fake
	params = flir_aravis.LoadDevice({}, {}, cam_params(device_id))
	camera, params = flir_aravis.OpenCamera(params)
	try:
		said = capsys.readouterr().out
		assert params["settingsConfig"] is True, said
		assert params["cameraBackend"] == "aravis" and params["cameraModel"]
		assert (camera.width, camera.height) == (320, 240)
		assert camera.read("PixelFormat") == "Mono8"
		assert camera.read("TriggerMode") == "Off"
	finally:
		flir_aravis.CloseCamera(params, camera)


def test_frames_their_ids_and_images(fake):
	flir_aravis, device_id = fake
	camera, params = flir_aravis.OpenCamera(flir_aravis.LoadDevice({}, {}, cam_params(device_id)))
	try:
		assert flir_aravis.StartGrabbing(camera)
		frames = []
		for _ in range(200): # 50 ms each: 10 s at most
			if len(frames) == 5:
				break
			try:
				grab = flir_aravis.GrabFrame(camera, len(frames))
			except (TimeoutError, flir_aravis.ImageNotCompleteException):
				continue
			frames.append((flir_aravis.GetFrameID(grab), flir_aravis.GetTimeStamp(grab),
				flir_aravis.GetImageArray(grab).shape))
			flir_aravis.ReleaseFrame(grab)
		assert len(frames) == 5, "{} complete, {} incomplete".format(camera.counted, camera.incomplete)
		ids = [f[0] for f in frames]
		times = [f[1] for f in frames]
		assert all(b > a for a, b in zip(ids, ids[1:])), ids
		assert all(b > a for a, b in zip(times, times[1:])), times
		assert all(f[2] == (240, 320) for f in frames)
	finally:
		flir_aravis.CloseCamera(params, camera)
	assert params["flirFramesIncomplete"] == camera.incomplete


def acquire(fake, tmp_path, *lines, timeout=180):
	"""campy-acquire with flirBackend "aravis" on the fake camera, 3 s at 25 fps (and these config lines)."""
	flir_aravis, device_id = fake
	serial = flir_aravis.GetSerialNumber(device_id)
	(tmp_path / "site").mkdir()
	(tmp_path / "site" / "sitecustomize.py").write_text(SITECUSTOMIZE)
	config = tmp_path / "config.yaml"
	config.write_text("\n".join([
		"numCams: 1", 'cameraMake: "flir"', 'flirBackend: "aravis"', 'cameraSerials: ["{}"]'.format(serial),
		'videoFolder: "{}"'.format(tmp_path.as_posix()), "frameRate: 25", "recTimeInSec: 3", "displayFrameRate: 0",
		"frameWidth: 320", "frameHeight: 240", 'pixelFormatInput: "gray"', 'pixelFormatOutput: "yuv420p"',
		"gpuID: -1", 'codec: "h264"', 'triggerController: "None"', 'preflight: "warn"'] + list(lines) + [""]))
	env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(tmp_path / "site"), REPO]), PYTHONUNBUFFERED="1")
	env.pop("IMAGEIO_FFMPEG_EXE", None)
	env.pop("CAMPY_ARAVIS_DEVICES", None)
	code = "import sys; sys.argv = ['campy-acquire', sys.argv[1]]; from campy.campy import Main; Main()"
	done = subprocess.run([sys.executable, "-c", code, str(config)], cwd=str(tmp_path), env=env,
		capture_output=True, text=True, timeout=timeout)
	return done, done.stdout + done.stderr


def test_a_campy_acquire_recording_from_it(fake, tmp_path):
	# campy-acquire itself: the main process lists the fake camera and hands its list to the camera process
	# (CAMPY_ARAVIS_DEVICES), which opens it, records 3 s and writes every frame to the video
	done, said = acquire(fake, tmp_path, 'cameraTrigger: "None"', "cameraGain: 0", "cameraExposureTimeInUs: 2000")
	assert done.returncode == 0, said
	assert "Camera0 ready to trigger: flir Fake serial 1, 320x240 at 25 fps, Mono8" in said, said
	assert "gain left as it was (no gain in dB)" in said, said
	session_dir, = [d for d in tmp_path.iterdir() if re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d", d.name)]
	videos = list(session_dir.rglob("*.mp4"))
	assert len(videos) == 1, (videos, said)
	import imageio
	video = imageio.get_reader(str(videos[0]))
	try:
		assert tuple(video.get_meta_data()["size"]) == (320, 240)
		assert video.count_frames() == 75, said # 3 s at 25 fps, every frame
	finally:
		video.close()
	# What the camera was set to is in the recording, where campy-align reads it
	from campy import align
	metadata, = session_dir.rglob("metadata.csv")
	meta = align.ReadMetadata(str(metadata))
	assert float(meta["exposureTimeInUs"]) == align.ExposureUs(meta) == 2000


def test_a_camera_it_cant_set_up_stops_the_recording_and_says_why(fake, tmp_path):
	# The fake camera has no Line3 to trigger on: campy-acquire says so and stops, within seconds. Before, the
	# camera process grabbed from a camera never given its stream, and campy-acquire waited for frames forever
	done, said = acquire(fake, tmp_path, 'cameraTrigger: "Line3"', timeout=90)
	assert "Camera0: could not set it up through Aravis: " in said, said
	assert "could not be set up through Aravis (above); nothing was recorded from it" in said, said


def test_campy_aim_runs_it_free_though_the_config_triggers_it(fake, tmp_path):
	# campy-aim (campy/aim.py) through Aravis: the config's Line3, which the fake camera can't take (the test above),
	# is not used: the camera free-runs at --rate, and its numbers come once a second. The fake camera has no gain
	# in dB, so its gain is "?", and can't be changed or saved.
	flir_aravis, device_id = fake
	serial = flir_aravis.GetSerialNumber(device_id)
	(tmp_path / "site").mkdir()
	(tmp_path / "site" / "sitecustomize.py").write_text(SITECUSTOMIZE)
	config = tmp_path / "config.yaml"
	config.write_text("\n".join([
		"numCams: 1", 'cameraMake: "flir"', 'flirBackend: "aravis"', 'cameraSerials: ["{}"]'.format(serial),
		'videoFolder: "{}"'.format(tmp_path.as_posix()), "frameRate: 25", "frameWidth: 320", "frameHeight: 240",
		'pixelFormatInput: "gray"', 'cameraTrigger: "Line3"', ""]))
	env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(tmp_path / "site"), REPO]), PYTHONUNBUFFERED="1")
	env.pop("CAMPY_ARAVIS_DEVICES", None)
	done = subprocess.run([sys.executable, "-m", "campy.aim", str(config), "--text", "--seconds", "3.5"],
		cwd=str(tmp_path), env=env, capture_output=True, text=True, timeout=90)
	said = done.stdout + done.stderr
	assert done.returncode == 0, said
	assert "Camera0 open for aiming: flir Fake serial 1, 320x240 at 10 fps" in said, said
	lines = [l for l in said.splitlines() if l.strip().startswith("Camera0: focus")]
	assert len(lines) >= 2, said
	# The fake camera has no frame-rate cap of its own: it runs at its own 25 fps
	fps = float(re.search(r"([\d.]+) fps$", lines[-1]).group(1))
	assert fps >= 5, lines[-1]
	assert "gain ?" in lines[-1]
	assert sorted(p.name for p in tmp_path.iterdir()) == ["config.yaml", "site"] # nothing recorded
