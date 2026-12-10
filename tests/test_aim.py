"""
campy-aim (campy/aim.py, campy/aimqt.py) and the config edit it saves gains
with (campy/configedit.py): the focus and brightness numbers, emulated
cameras end to end (free-running whatever the trigger, nothing recorded), a
gain change and "save gains", and the window on Qt's offscreen platform.
"""

import os, re, subprocess, sys, threading, time, traceback, types

import numpy as np
import pytest
import yaml

cv2 = pytest.importorskip("cv2")

from campy import aim, configedit, configurator

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OFFSCREEN = dict(os.environ, QT_QPA_PLATFORM="offscreen")


# ------------------------------------------------------------------ the config edit

def edit(tmp_path, text, key="cameraGain", value="[3, 4.5]", newline="\n"):
	path = tmp_path / "rig.yaml"
	path.write_bytes(text.replace("\n", newline).encode())
	line = configedit.SetValue(str(path), key, value)
	return path.read_bytes().decode(), line


def test_a_value_on_its_line_is_replaced_and_its_comment_kept(tmp_path):
	text = "# the rig\nnumCams: 2\ncameraGain: 0   # dB, set with campy-aim\n\n# trigger\ncameraTrigger: Line3\n"
	after, line = edit(tmp_path, text)
	assert after == text.replace("cameraGain: 0   #", "cameraGain: [3, 4.5]   #")
	assert line == 3


def test_windows_line_endings_stay(tmp_path):
	after, _ = edit(tmp_path, "numCams: 2\ncameraGain: 0\nframeRate: 80\n", newline="\r\n")
	assert after == "numCams: 2\r\ncameraGain: [3, 4.5]\r\nframeRate: 80\r\n"


def test_a_block_list_becomes_one_line_and_what_follows_stays(tmp_path):
	text = "numCams: 2\ncameraGain:   # per camera\n  - 0\n  # the side camera\n  - 1\n\n# next\nframeRate: 80\n"
	after, line = edit(tmp_path, text)
	assert after == "numCams: 2\ncameraGain:   [3, 4.5] # per camera\n\n# next\nframeRate: 80\n"
	assert line == 2


def test_a_flow_list_over_several_lines_is_replaced_whole(tmp_path):
	text = "cameraGain: [0,\n  1]\nframeRate: 80\n"
	after, _ = edit(tmp_path, text)
	assert after == "cameraGain: [3, 4.5]\nframeRate: 80\n"


def test_a_key_the_file_lacks_is_added_at_its_end(tmp_path):
	after, line = edit(tmp_path, "extends: rig\nnumCams: 2")
	assert after == "extends: rig\nnumCams: 2\ncameraGain: [3, 4.5]\n"
	assert line == 3


def test_a_nested_key_of_that_name_is_not_taken_for_it(tmp_path):
	text = "live:\n  cameraGain: 7\nnumCams: 2\n"
	after, _ = edit(tmp_path, text)
	assert yaml.safe_load(after) == {"live": {"cameraGain": 7}, "numCams": 2, "cameraGain": [3, 4.5]}
	assert after.startswith(text)


def test_an_edit_that_would_read_wrong_changes_nothing(tmp_path):
	path = tmp_path / "rig.yaml"
	path.write_text("cameraGain: 0\nnumCams: 2\n")
	with pytest.raises(configedit.EditError):
		configedit.SetValue(str(path), "cameraGain", "[3, 4.5") # not YAML
	assert path.read_text() == "cameraGain: 0\nnumCams: 2\n"
	assert not [p for p in tmp_path.iterdir() if p.name != "rig.yaml"] # no temporary file left


# ------------------------------------------------------------------ the numbers

def scene(size=(160, 128), blur=0, level=1.0):
	# A checkerboard with a disc: sharp edges, a known brightness, blurred by `blur` (a Gaussian's sigma)
	w, h = size
	y, x = np.mgrid[0:h, 0:w]
	img = (((x // 10) + (y // 10)) % 2 * 160 + 40).astype(np.float32)
	img[(x - w / 2) ** 2 + (y - h / 2) ** 2 < (h / 5) ** 2] = 230
	if blur:
		img = cv2.GaussianBlur(img, (0, 0), blur)
	return np.clip(img * level, 0, 255).astype(np.uint8)


def test_a_sharper_frame_scores_higher():
	scores = [aim.Measure(scene(blur=b), "gray")["focus"] for b in (0, 1, 2, 4)]
	assert scores == sorted(scores, reverse=True) and scores[0] > 5 * scores[-1]


def test_the_centre_region_is_the_middle_half():
	assert aim.Region((120, 160), "centre") == (30, 90, 40, 120)
	assert aim.Region((120, 160), "whole") == (0, 120, 0, 160)
	img = np.zeros((120, 160), np.uint8)
	img[:, :20] = np.tile([0, 255], (120, 10)) # detail only at the left edge
	assert aim.Focus(img, "centre") == 0
	assert aim.Focus(img, "whole") > 0


def test_brightness_and_clipping():
	img = np.full((100, 100), 100, np.uint8)
	img[:10, :10] = 255 # 1% clipped
	img[-5:, -4:] = 0 # 0.2% dark
	m = aim.Measure(img, "gray")
	assert m["clipped"] == pytest.approx(1.0)
	assert m["dark"] == pytest.approx(0.2)
	assert m["mean"] == pytest.approx((100 * 9880 + 255 * 100) / 10000)
	assert m["histogram"].sum() == 10000 and m["histogram"][255] == 100


def test_a_bayer_frame_is_clipped_by_its_raw_pixels_and_demosaiced_for_focus():
	raw = np.full((64, 64), 80, np.uint8)
	raw[0::2, 0::2] = 255 # every red pixel of an RGGB mosaic clipped: a quarter of the raw pixels
	m = aim.Measure(raw, "bayer_rggb8")
	assert m["clipped"] == pytest.approx(25.0)
	# Demosaiced, a flat red-tinted field has no edges: the mosaic's own pattern isn't taken for detail
	assert m["focus"] < 1.0
	assert aim.Measure(raw, "gray")["focus"] > 1000


def test_rgb_frames_are_measured_in_gray():
	img = np.zeros((20, 20, 3), np.uint8)
	img[..., 1] = 200
	m = aim.Measure(img, "rgb24")
	assert m["mean"] == pytest.approx(0.587 * 200, abs=1)
	assert m["clipped"] == 0


def test_the_focus_peak_is_held_until_reset():
	peak = aim.FocusPeak()
	for focus in (10, 20, 30, 30, 30):
		peak.Add(focus)
	assert peak.peak == 30 and peak.Share() == 1.0
	for focus in (20, 20, 20): # past best focus: below the peak
		peak.Add(focus)
	assert peak.score == 20 and peak.peak == 30 and peak.Share() == pytest.approx(2 / 3)
	peak.Reset()
	assert peak.Share() is None
	peak.Add(5)
	assert peak.peak == 5


# ------------------------------------------------------------------ emulated cameras

def write_clip(path, frames=12, blur=0, level=1.0, size=(160, 128)):
	import imageio_ffmpeg
	w = imageio_ffmpeg.write_frames(path, size, fps=20, pix_fmt_in="gray", macro_block_size=16,
		ffmpeg_log_level="error")
	w.send(None)
	for _ in range(frames):
		w.send(scene(size, blur, level))
	w.close()


def rig_config(tmp_path, *lines, profile_lines=None):
	"""Two emulated cameras, Top (a sharp, dim clip) and Side (a blurred one), triggered at 100 fps by Line3."""
	for name, blur, level in (("Top", 0, 0.5), ("Side", 3, 1.0)):
		(tmp_path / name).mkdir(exist_ok=True)
		write_clip(str(tmp_path / name / "clip.mp4"), blur=blur, level=level)
	body = ["numCams: 2", 'cameraMake: "emu"', "cameraNames: [Top, Side]",
		'videoFolder: "{}"'.format(tmp_path.as_posix()), 'videoFilename: "emuclip.mp4"', 'pixelFormatInput: "gray"',
		'cameraTrigger: "Line3"', "frameRate: 100", "rememberCameraNames: False"]
	config = tmp_path / "config.yaml"
	if profile_lines is not None:
		(tmp_path / "rig.yaml").write_text("\n".join(body + list(profile_lines)) + "\n")
		config.write_text("extends: rig.yaml\n" + "\n".join(lines) + "\n")
	else:
		config.write_text("# the rig\n" + "\n".join(body + list(lines)) + "\n")
	return config


def run_aim(tmp_path, config, *args, env=None, timeout=90):
	env = dict(env or os.environ, PYTHONPATH=REPO, PYTHONUNBUFFERED="1")
	env.pop("IMAGEIO_FFMPEG_EXE", None)
	done = subprocess.run([sys.executable, "-m", "campy.aim", str(config)] + list(args), cwd=str(tmp_path), env=env,
		capture_output=True, text=True, timeout=timeout)
	return done, done.stdout + done.stderr


def last(said, name):
	# The last --text line for a camera, as numbers
	lines = [l for l in said.splitlines() if l.strip().startswith(name + ":")]
	assert lines, said
	m = re.search(r"focus ([\d.]+) \((\d+%|-) of peak ([\d.]+)\), mean (\d+), clipped ([\d.]+)%, dark ([\d.]+)%, "
		r"gain ([\d.?]+) dB, ([\d.]+) fps", lines[-1])
	assert m, lines[-1]
	return {"focus": float(m.group(1)), "mean": float(m.group(4)), "clipped": float(m.group(5)),
		"gain": float(m.group(7)), "fps": float(m.group(8))}


def test_text_mode_prints_each_camera_free_running_and_records_nothing(tmp_path):
	config = rig_config(tmp_path, "cameraGain: 0")
	before = sorted(p.name for p in tmp_path.iterdir())
	done, said = run_aim(tmp_path, config, "--text", "--seconds", "3.5", "--rate", "10")
	assert done.returncode == 0, said
	# Opened as campy-acquire opens them, free-running at --rate though the config triggers them at 100 fps
	assert "Top open for aiming: emu Emulated_Camera serial emu0, 160x128 at 10 fps, no trigger (free-running)" in \
		said, said
	assert "2 cameras free-running at 10 fps (campy-aim records nothing)." in said
	assert said.count("[") >= 3 # a block of lines about once a second
	top, side = last(said, "Top"), last(said, "Side")
	assert 7 <= top["fps"] <= 12 and 7 <= side["fps"] <= 12, said
	assert top["focus"] > 3 * side["focus"] # the sharp clip scores higher, though dimmer
	assert top["mean"] < side["mean"]
	# Each camera's time to its first frame, said once
	for name in ("Top", "Side"):
		firsts = re.findall(r"{}: first frame ([\d.]+) s after it started, ([\d.]+) s after campy-aim did".format(name),
			said)
		assert len(firsts) == 1, said
		own, aim_s = map(float, firsts[0])
		assert own < 2 and own <= aim_s < 30, said
	# Nothing recorded: no session folder, no video, no metadata; the clips' folders as they were
	assert sorted(p.name for p in tmp_path.iterdir()) == before
	assert not list(tmp_path.rglob("*.csv")) and len(list(tmp_path.rglob("*.mp4"))) == 2


def test_campy_acquire_options_after_the_config_are_taken(tmp_path):
	config = rig_config(tmp_path, "cameraGain: 0")
	done, said = run_aim(tmp_path, config, "--text", "--seconds", "2.5", "--cameraGain", "[0, 6]")
	assert done.returncode == 0, said
	# The emulated camera shows a gain above the config's as a brighter picture
	assert last(said, "Side")["gain"] == 6


def test_a_config_campy_cant_read_stops_it(tmp_path):
	config = tmp_path / "config.yaml"
	config.write_text("numCams: 2\ncameraGian: 3\n")
	done, said = run_aim(tmp_path, config, "--text", "--seconds", "1")
	assert done.returncode == 1
	assert "cameraGian" in said and "cameraGain" in said # the key probably meant


@pytest.fixture
def rig(tmp_path):
	# A Rig of the two emulated cameras, open, in this process
	opened = []
	def Open(*lines, profile_lines=None, rate=20, region="centre"):
		config = rig_config(tmp_path, *lines, profile_lines=profile_lines)
		r = aim.Rig(str(config), rate=rate, region=region).Open()
		opened.append(r)
		return r
	yield Open
	for r in opened:
		r.Close()


def test_opencv_is_loaded_before_any_camera_opens(tmp_path, monkeypatch):
	# Left to the first frame, a slow OpenCV (about 10 s with MSYS2's, on Windows) held every camera at "no frame yet"
	config = rig_config(tmp_path)
	order = []
	real = aim.LoadMeasuring
	monkeypatch.setattr(aim, "LoadMeasuring", lambda: (order.append("OpenCV"), real())[1])
	from campy.cameras import emu
	opened = emu.OpenCamera
	monkeypatch.setattr(emu, "OpenCamera", lambda *a, **k: (order.append("camera"), opened(*a, **k))[1])
	r = aim.Rig(str(config), rate=20).Open()
	try:
		assert order == ["OpenCV", "camera", "camera"]
	finally:
		r.Close()


def test_cameras_hold_few_frames_newest_first_so_the_picture_keeps_up():
	# A recording's 100 buffers, oldest first, would let the picture trail a turning focus ring by up to 10 s at 10 fps
	config = {"cameraTrigger": "Line3", "frameRate": 100, "bufferSize": 100, "bufferMode": "OldestFirst"}
	for backend in ("spinnaker", "aravis"):
		params = aim.AimParams(dict(config, flirBackend=backend), 10)
		assert (params["bufferSize"], params["bufferMode"]) == (aim.AIM_BUFFERS, "NewestOnly")
		assert params["framesLostSaid"] is False # the frames it skips by design aren't said as lost when it closes
	assert aim.AIM_BUFFERS <= 3
	assert config["bufferSize"] == 100 # the config's own params are left as they were


class FakeTextCamera:
	def __init__(self, name, started, firstAt=None):
		self.name, self.started, self.firstAt = name, started, firstAt
		self.frames = 1 if firstAt is not None else 0

	def Line(self):
		return "{}: numbers".format(self.name)


def test_text_says_each_cameras_first_frame_once_and_how_long_one_without_waits(monkeypatch):
	# Through Aravis on Windows the first frame once came about 10 s late; --text now says how late
	rig = types.SimpleNamespace(started=100.0, cameras=[FakeTextCamera("Top", 112.0, 112.4), FakeTextCamera("Side", 112.1)])
	said = []
	assert aim.RunText(rig, seconds=0.35, every=0.1, out=said.append) == 1 # Side sent nothing
	assert said.count("  Top: first frame 0.4 s after it started, 12.4 s after campy-aim did") == 1, said
	assert not any(l.startswith("  Side: first frame") for l in said), said
	# A camera with no frame says how long it has waited
	camera = aim.Camera.__new__(aim.Camera)
	camera.name, camera.lost, camera.started = "Side", None, time.monotonic() - 7.2
	monkeypatch.setattr(camera, "Snapshot", lambda: (None, None, None), raising=False)
	monkeypatch.setattr(camera, "GainDb", lambda: 3.0, raising=False)
	assert camera.Line() == "Side: no frame yet 7 s after it started, gain 3.0 dB"


def test_a_slow_opencv_load_is_said():
	said = []
	ticks = iter([0.0, 9.6])
	assert aim.LoadMeasuring(said.append, lambda: next(ticks)) == pytest.approx(9.6)
	assert said == ["Loading OpenCV took 10 s."]
	said.clear()
	ticks = iter([0.0, 0.3])
	aim.LoadMeasuring(said.append, lambda: next(ticks))
	assert said == []


def wait_for(check, timeout=10):
	deadline = time.monotonic() + timeout
	while time.monotonic() < deadline:
		if check():
			return True
		time.sleep(0.05)
	return False


def mean(camera):
	_, _, m = camera.Snapshot()
	return m["mean"] if m else None


def test_a_gain_change_brightens_the_camera_and_starts_its_peak_again(rig):
	r = rig("cameraGain: [0, 0]")
	top = r.cameras[0]
	assert wait_for(lambda: top.frames >= 5)
	dim = mean(top)
	assert top.GainDb() == 0
	assert top.Gain(6) == 6
	assert wait_for(lambda: top.GainDb() == 6)
	frames = top.frames
	assert wait_for(lambda: top.frames >= frames + 3)
	assert mean(top) == pytest.approx(dim * 10 ** (6 / 20), rel=0.05)
	# Up and down in steps, within the camera's range
	assert top.Step(-1.5) == 4.5
	assert top.Gain(99) == 48
	assert top.Gain(-3) == 0


def test_save_gains_writes_each_cameras_gain_into_the_config_and_keeps_its_comments(rig, tmp_path):
	r = rig("cameraGain: 0   # dB, the same for both until aimed")
	top, side = r.cameras
	top.Gain(3)
	side.Gain(7.25)
	assert wait_for(lambda: (top.GainDb(), side.GainDb()) == (3, 7.25))
	said = r.SaveGains()
	config = tmp_path / "config.yaml"
	assert said == "Saved cameraGain: [3, 7.25] to {}:11.".format(configurator.Shown(str(config)))
	text = config.read_text()
	assert text.startswith("# the rig\n") and "cameraGain: [3, 7.25]   # dB, the same for both until aimed\n" in text
	# campy-acquire reads them as saved
	assert configurator.Resolve(str(config)).params["cameraGain"] == [3, 7.25]


def test_gains_are_saved_where_cameraGain_is_set(rig, tmp_path):
	# Set in the rig profile the config extends: saved there, and said
	r = rig("frameRate: 100", profile_lines=["cameraGain: [1, 2, 9]"])
	r.cameras[1].Gain(5)
	assert wait_for(lambda: r.cameras[1].GainDb() == 5)
	said = r.SaveGains()
	assert "to {}:".format(configurator.Shown(str(tmp_path / "rig.yaml"))) in said
	assert "its other configs get these gains too" in said
	# The third item, for a camera this config doesn't open, is kept
	assert "cameraGain: [1, 5, 9]\n" in (tmp_path / "rig.yaml").read_text()
	assert "cameraGain" not in (tmp_path / "config.yaml").read_text()


def test_one_gain_for_all_stays_one_value(rig, tmp_path):
	r = rig() # cameraGain at its default
	for camera in r.cameras:
		camera.Gain(2)
	assert wait_for(lambda: all(c.GainDb() == 2 for c in r.cameras))
	r.SaveGains()
	assert (tmp_path / "config.yaml").read_text().endswith("cameraGain: 2\n")


def test_the_focus_region_can_be_the_whole_frame(rig):
	r = rig(region="whole")
	top = r.cameras[0]
	assert wait_for(lambda: top.frames >= 3)
	r.SetRegion("centre")
	assert top.region == "centre"
	assert top.Snapshot()[2] is not None


# ------------------------------------------------------------------ the window, on Qt's offscreen platform

def QtStarts():
	try:
		done = subprocess.run([sys.executable, "-c", "from PyQt5.QtWidgets import QApplication; QApplication([])"],
			env=OFFSCREEN, capture_output=True, timeout=60)
	except (subprocess.TimeoutExpired, OSError):
		return False
	return done.returncode == 0


qt_only = pytest.mark.skipif(not QtStarts(), reason="Qt's offscreen platform does not start here")


@pytest.fixture(scope="module")
def qt():
	pytest.importorskip("PyQt5")
	before = os.environ.get("QT_QPA_PLATFORM")
	os.environ["QT_QPA_PLATFORM"] = "offscreen"
	from PyQt5 import QtCore, QtTest, QtWidgets
	from campy import aimqt
	app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
	yield types.SimpleNamespace(app=app, QtCore=QtCore, QtTest=QtTest, aimqt=aimqt, Qt=QtCore.Qt)
	if before is None:
		os.environ.pop("QT_QPA_PLATFORM", None)
	else:
		os.environ["QT_QPA_PLATFORM"] = before


def pump(qt, seconds):
	deadline = time.monotonic() + seconds
	while time.monotonic() < deadline:
		qt.app.processEvents()
		time.sleep(0.02)


def picture(window):
	image = window.picture.grab().toImage().convertToFormat(4) # QImage.Format_RGB32
	bits = image.constBits()
	bits.setsize(image.sizeInBytes() if hasattr(image, "sizeInBytes") else image.byteCount())
	# B, G, R, x in memory: BGR
	return np.frombuffer(bits, np.uint8).reshape(image.height(), image.width(), 4)[:, :, :3].copy()


@qt_only
def test_the_window_shows_every_camera_and_its_keys_work(qt, rig, tmp_path):
	r = rig("cameraGain: [0, 0]")
	window = qt.aimqt.Window(r, gainStep=1.0)
	window.resize(1000, 500)
	window.show()
	assert wait_for(lambda: all(c.frames >= 3 for c in r.cameras))
	pump(qt, 0.4)
	assert window.failed is None
	assert len(window.picture.tiles) == 2 # side by side
	shown = picture(window)
	assert shown.std() > 10 # the frames, not a blank window
	# Lines through the middle of each tile, in yellow
	yellow = (shown[:, :, 2] > 200) & (shown[:, :, 1] > 180) & (shown[:, :, 0] < 80)
	assert yellow.sum() > 200
	text = window.table.text()
	assert "Top" in text and "Side" in text
	# Up: the picked camera's gain; Tab: the next camera; Shift+Up: a tenth of the step
	qt.QtTest.QTest.keyClick(window, qt.Qt.Key_Up)
	assert wait_for(lambda: r.cameras[0].GainDb() == 1)
	qt.QtTest.QTest.keyClick(window, qt.Qt.Key_Tab)
	assert window.selected == 1
	qt.QtTest.QTest.keyClick(window, qt.Qt.Key_Up, qt.Qt.ShiftModifier)
	assert wait_for(lambda: r.cameras[1].GainDb() == 0.1)
	# z: its centre at 1:1
	qt.QtTest.QTest.keyClick(window, qt.Qt.Key_Z)
	assert window.zoom and window.buttons["z"].isChecked()
	pump(qt, 0.3)
	assert window.failed is None and picture(window).std() > 10
	qt.QtTest.QTest.keyClick(window, qt.Qt.Key_Escape) # out of 1:1, not out of the window
	assert not window.zoom and window.isVisible()
	# s: save the gains
	qt.QtTest.QTest.keyClick(window, qt.Qt.Key_S)
	assert window.message.startswith("Saved cameraGain: [1, 0.1] to ")
	assert "cameraGain: [1, 0.1]\n" in (tmp_path / "config.yaml").read_text()
	# A click picks a camera
	pump(qt, 0.3)
	k, rect = window.picture.tiles[0]
	qt.QtTest.QTest.mouseClick(window.picture, qt.Qt.LeftButton, pos=rect.center())
	assert window.selected == 0
	# q, or Esc out of 1:1, asks first ("Keep it open": still open); then closes once answered "Close campy-aim"
	asked = []
	window.Confirm = lambda: asked.append(window.unsaved) or False
	qt.QtTest.QTest.keyClick(window, qt.Qt.Key_Q)
	qt.QtTest.QTest.keyClick(window, qt.Qt.Key_Escape)
	assert asked == [False, False] and window.isVisible() # the gains were saved (s) above
	qt.QtTest.QTest.keyClick(window, qt.Qt.Key_Up)
	assert wait_for(lambda: r.cameras[0].GainDb() == 2)
	window.Confirm = lambda: asked.append(window.unsaved) or True
	qt.QtTest.QTest.keyClick(window, qt.Qt.Key_Q)
	assert asked[-1] is True and not window.isVisible() # a gain changed since the save: the question says so


@qt_only
def test_clipped_pixels_are_red(qt, rig):
	r = rig("cameraGain: [0, 0]")
	side = r.cameras[1]
	side.Gain(12) # the bright clip's disc goes past 255
	assert wait_for(lambda: (side.Snapshot()[2] or {}).get("clipped", 0) > 1)
	window = qt.aimqt.Window(r)
	window.resize(1000, 500)
	window.show()
	window.Select(0) # the selected tile's blue border away from it
	pump(qt, 0.4)
	k, rect = window.picture.tiles[1]
	shown = picture(window)[rect.top():rect.bottom(), rect.left():rect.right()]
	red = (shown[:, :, 2] > 200) & (shown[:, :, 1] < 60) & (shown[:, :, 0] < 60)
	assert red.sum() > 500
	window.Key("x") # off
	pump(qt, 0.3)
	shown = picture(window)[rect.top():rect.bottom(), rect.left():rect.right()]
	assert ((shown[:, :, 2] > 200) & (shown[:, :, 1] < 60) & (shown[:, :, 0] < 60)).sum() < red.sum() / 10
	window.close()


@qt_only
def test_on_windows_the_offscreen_window_is_given_windows_fonts():
	# Without them Qt's offscreen platform on Windows draws no text (seen on the Dell Pro Tower Plus, 5 December 2026)
	from campy import aimqt
	env = {"QT_QPA_PLATFORM": "offscreen", "WINDIR": "D:\\Win"}
	aimqt.OffscreenFonts(env, windows=True)
	assert env["QT_QPA_FONTDIR"] == os.path.join("D:\\Win", "Fonts")
	env = {"QT_QPA_PLATFORM": "offscreen", "QT_QPA_FONTDIR": "E:\\fonts"}
	aimqt.OffscreenFonts(env, windows=True)
	assert env["QT_QPA_FONTDIR"] == "E:\\fonts"  # a folder named already is kept
	for env, windows in (({"QT_QPA_PLATFORM": "offscreen"}, False), ({}, True), ({"QT_QPA_PLATFORM": "windows"}, True)):
		aimqt.OffscreenFonts(env, windows=windows)
		assert "QT_QPA_FONTDIR" not in env  # another system, or a real screen


def test_campy_aim_opens_its_window_and_saves_a_png(tmp_path):
	config = rig_config(tmp_path, "cameraGain: 0")
	png = tmp_path / "aim.png"
	done, said = run_aim(tmp_path, config, "--seconds", "3", "--png", str(png), env=OFFSCREEN)
	assert done.returncode == 0, said
	assert png.stat().st_size > 1000, said


@qt_only
@pytest.mark.parametrize("answer, closes", [("enter", False), ("esc", False), ("space", False), ("close", True)])
def test_the_close_question_keeps_the_window_unless_close_is_pressed(qt, answer, closes):
	# campy/qtask.py, for campy-aim's window and campy-live-view's: "Keep it open" is the default, so Enter, Space or
	# Esc (a key pressed twice by mistake) keeps it
	from PyQt5 import QtWidgets
	from campy import qtask
	parent = QtWidgets.QWidget()
	seen = {}

	def Answer():
		box = qt.app.activeModalWidget()
		if box is None: # not shown yet
			qt.QtCore.QTimer.singleShot(50, Answer)
			return
		try: # an error in a Qt slot ends the process (PyQt5): say it, close the box, and let the test fail instead
			# Never hang: a box still open after 5 s is closed, and the test fails (the timer goes with the box)
			guard = qt.QtCore.QTimer(box)
			guard.setSingleShot(True)
			guard.timeout.connect(lambda: (seen.update(stuck=True), box.done(0)))
			guard.start(5000)
			seen["text"], seen["detail"] = [box.findChild(QtWidgets.QLabel, name).text() for name in (qtask.TEXT,
				qtask.DETAIL)]
			focused = box.focusWidget()
			seen["focus"] = focused.objectName() if focused is not None else None # the button a key goes to
			seen["default"] = [b.objectName() for b in box.findChildren(QtWidgets.QPushButton) if b.isDefault()]
			if answer == "close":
				box.findChild(QtWidgets.QPushButton, qtask.CLOSE).click()
			else:
				qt.QtTest.QTest.keyClick(focused or box, {"enter": qt.Qt.Key_Return, "esc": qt.Qt.Key_Escape,
					"space": qt.Qt.Key_Space}[answer])
		except Exception:
			seen["error"] = traceback.format_exc()
			box.done(0)

	# Asked inside the app's own loop, as campy-aim and campy-live-view ask it. Outside it, a window an earlier test
	# closed (closeEvent: app.quit()) leaves Qt 5 quitting every loop at once, the question's too, until app.exec_()
	got = []

	def Ask():
		qt.QtCore.QTimer.singleShot(50, Answer)
		got.append(qtask.CloseAsked(parent, "campy-aim", "The cameras are let go of."))
		qt.app.quit()

	qt.QtCore.QTimer.singleShot(0, Ask)
	qt.app.exec_()
	assert "error" not in seen, seen.get("error")
	assert got == [closes]
	assert seen == {"text": "Close campy-aim?", "detail": "The cameras are let go of.", "focus": qtask.KEEP,
		"default": [qtask.KEEP]}
	parent.deleteLater()


def test_text_mode_ends_when_the_stop_file_is_there(tmp_path):
	# --stop-file (the panel's Close campy-aim): --text ends at its next look, and says so
	stop = tmp_path / "aim.stop"
	rig = types.SimpleNamespace(cameras=[], started=time.monotonic())
	said = []
	threading.Timer(0.3, lambda: stop.write_text("stop\n")).start()
	t0 = time.monotonic()
	assert aim.RunText(rig, seconds=30, every=0.1, out=said.append, stop=str(stop)) == 0
	assert time.monotonic() - t0 < 5 and said[-1] == "Stopped (the stop file {}).".format(stop)


@qt_only
def test_the_window_closes_without_asking_when_the_stop_file_is_there(tmp_path):
	# The panel's Close campy-aim: the window closes as from its close button, its cameras closed, exit code 0
	config = rig_config(tmp_path, "cameraGain: 0")
	stop = tmp_path / "aim.stop"
	env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=REPO, PYTHONUNBUFFERED="1")
	env.pop("IMAGEIO_FFMPEG_EXE", None)
	process = subprocess.Popen([sys.executable, "-m", "campy.aim", str(config), "--seconds", "120", "--stop-file",
		str(stop)], cwd=str(tmp_path), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
	lines = []
	reader = threading.Thread(target=lambda: lines.extend(process.stdout), daemon=True)
	reader.start()
	try:
		assert wait_for(lambda: any("free-running at 10 fps" in line for line in lines), timeout=60), "".join(lines)
		stop.write_text("stop\n")
		t0 = time.monotonic()
		assert process.wait(timeout=60) == 0, "".join(lines)
		assert time.monotonic() - t0 < 30
	finally:
		if process.poll() is None:
			process.kill()
	reader.join(5)
	assert "Closed from the panel's page (its stop file)." in "".join(lines)
