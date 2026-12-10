"""
campy-acquire's camera window (campy/cameraview.py): every camera's newest
frame in a grid, with its name, frame number and health, from the cameras'
rings; Bayer, gray, RGB and 16-bit frames as BGR; closed once every feed has
ended; and a real campy-acquire that opens it at displayFrameRate.
"""

import os, re, subprocess, sys, time

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from campy import acquireview, cameraview, livefeed, manifest
from test_emu import write_clip

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def name():
	return "cv{}x{}".format(os.getpid() % 100000, time.monotonic_ns() % 100000)


def rings(prefix, n, shape=(48, 64, 1)):
	return [livefeed.RingWriter(livefeed.RingName(prefix, c), shape, np.uint8, 4, 30.0, c, "Camera{}".format(c))
		for c in range(n)]


def test_frames_become_bgr_whatever_their_format():
	gray = np.full((4, 6), 100, np.uint8)
	assert cameraview.ToBGR(cv2, gray, "gray").shape == (4, 6, 3)
	assert cameraview.ToBGR(cv2, gray[:, :, None], "").shape == (4, 6, 3)
	rgb = np.zeros((4, 6, 3), np.uint8)
	rgb[..., 0] = 200 # red
	assert tuple(cameraview.ToBGR(cv2, rgb, "rgb24")[0, 0]) == (0, 0, 200)
	assert tuple(cameraview.ToBGR(cv2, rgb, "bgr24")[0, 0]) == (200, 0, 0)
	deep = np.full((4, 6), 0x8000, np.uint16)
	assert cameraview.ToBGR(cv2, deep, "gray")[0, 0, 0] == 0x80
	mosaic = np.zeros((4, 6), np.uint8)
	mosaic[0::2, 0::2] = 255 # red at the top left of every 2 x 2: RGGB
	red = cameraview.ToBGR(cv2, mosaic, "bayer_rggb8")
	assert red[1, 1, 2] > 200 and red[1, 1, 0] < 50


def test_every_cameras_newest_frame_in_a_grid_with_its_name(monkeypatch):
	prefix = name()
	writers = rings(prefix, 3)
	try:
		said = []
		view = cameraview.CameraView([livefeed.RingName(prefix, c) for c in range(3)], frameRate=30, say=said.append)
		for n in range(1, 6):
			for c, w in enumerate(writers):
				w.Write(np.full((48, 64, 1), 40 * (c + 1), np.uint8), n, time.perf_counter_ns(), float(n))
		picture = view.Compose()
		# 3 cameras: 2 x 2 tiles of TILE_W wide, each as tall as its frame's shape keeps it
		h = round(48 * cameraview.TILE_W / 64)
		assert picture.shape == (2 * h, 2 * cameraview.TILE_W, 3)
		assert view.shown == [5, 5, 5] and view.names == ["Camera0", "Camera1", "Camera2"]
		assert said == ["Live feed: Camera0 64x48, Camera1 64x48, Camera2 64x48"]
		# Each tile shows its own camera's frame (away from the label)
		assert picture[h // 2, 100, 0] == 40 and picture[h // 2, cameraview.TILE_W + 100, 0] == 80
		assert picture[h + h // 2, 100, 0] == 120
		assert not view.Done()
		for w in writers:
			w.Close()
		assert view.Done()
		view.Close()
	finally:
		for w in writers:
			w.Close()


def test_before_the_rings_it_waits_and_says_so_when_none_come(capsys):
	assert cameraview.Main(["--name", name(), "--cameras", "2", "--fps", "20", "--wait", "0.3", "--gui", "none"]) == 0
	said = capsys.readouterr().out
	assert "No camera feed after 0.3 s" in said and "Camera window closed after 0 pictures" in said


def test_campy_acquire_opens_its_camera_window_on_its_cameras_feeds(tmp_path):
	# A real recording: 2 emulated cameras, liveFeed left False, displayFrameRate 5. campy-acquire turns the feed on,
	# opens campy.cameraview (with no window here: --gui none), which reads both cameras' rings and closes when they end
	names = ["Camera0", "Camera1"]
	for camera in names:
		(tmp_path / camera).mkdir()
		write_clip(str(tmp_path / camera / "clip.mp4"), frames=7)
	feed = name()
	config = tmp_path / "config.yaml"
	config.write_text("\n".join([
		"numCams: 2", 'cameraMake: "emu"', 'videoFolder: "{}"'.format(tmp_path.as_posix()), 'videoFilename: "emuclip.mp4"',
		"frameRate: 20", "recTimeInSec: 3", "chunkLengthInSec: 1", "displayFrameRate: 5",
		'pixelFormatInput: "gray"', 'pixelFormatOutput: "yuv420p"', "gpuID: -1", 'codec: "h264"',
		'preflight: "off"', 'liveFeedName: "{}"'.format(feed), ""]))
	env = dict(os.environ, PYTHONPATH=REPO, PYTHONUNBUFFERED="1")
	for key in (manifest.LAUNCHER_ENV, livefeed.FEED_ENV, "IMAGEIO_FFMPEG_EXE"):
		env.pop(key, None)
	code = ("import sys; sys.argv = ['campy-acquire', sys.argv[1]]\n"
		"from campy import acquireview\n"
		"args = acquireview.Args\n"
		"acquireview.Args = lambda p: args(p) + ['--gui', 'none']\n"
		"from campy.campy import Main; Main()")
	proc = subprocess.run([sys.executable, "-c", code, str(config)], cwd=str(tmp_path), env=env,
		capture_output=True, text=True, timeout=120)
	out = proc.stdout
	assert proc.returncode == 0, out + proc.stderr
	session, = [d for d in tmp_path.iterdir() if re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d", d.name)]
	assert "All 2 cameras in one camera window, at 5 fps" in out, out
	log = (session / acquireview.LOG).read_text()
	assert re.search(r"Showing {}-0, {}-1 at 5 fps \(no window\)\.".format(feed, feed), log), log
	assert "Live feed: Camera0 64x48, Camera1 64x48" in log, log
	assert "The camera window stopped" not in out
	pictures = int(re.search(r"Camera window closed after (\d+) pictures", log).group(1))
	assert pictures >= 3, log
