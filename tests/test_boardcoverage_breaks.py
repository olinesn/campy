"""
What a red team broke in the board's coverage (campy/boardcoverage.py and what shows it) on 29 December 2026, before it was
merged: 18 promises in two rounds, each with the test that showed it broken, all fixed since. Frames go in through the real feed writer
(livefeed.RingWriter), numbered and stamped as unicam.GrabFrames does: a camera that misses a trigger pulse numbers its
next frame on from its last; its stamps are its own clock's; a frame that comes late keeps its own stamp. Times are
simulated, but in the one test that runs campy-acquire.
"""

import itertools, json, os, re, subprocess, sys, types
from unittest import mock

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")
if not hasattr(cv2, "aruco") or not hasattr(cv2.aruco, "CharucoDetector"):
	pytest.skip("this OpenCV has no ChArUco detector", allow_module_level=True)

import board_scene as scene
from campy import boardcoverage, livefeed
from test_boardcoverage import NONE, Args, Fed, Feeds, Joined, Over, Pulses, detector, picture, tour # noqa: F401 (fixtures)
from test_livefeed import name, rings # noqa: F401 (rings: a fixture)


def Said(judged):
	return " ".join([judged["says"]] + judged["missing"] + judged["notes"] + [n for c in judged["cameras"] for n in c["needs"]])


# RT1. docs/calibration.md: "If a camera loses a frame, record the calibration again. The window then says so in red, even
# if it had said "enough" before". A camera that goes on losing frames (it became slower than the trigger) is a frame
# further behind at nearly every look, so no count holds for three looks in a row: it is never named, and the person at
# the rig keeps the green "enough" for a recording whose camera is hundreds of frames short
@pytest.mark.parametrize("rate, looks, without", [
	(10.0, 2, range(300, 600, 3)), # every third pulse, from 30 s on
	(40.0, 8, [p for p in range(1200, 2400) if p * 13 % 40 < 13]), # 27 of 40 frames a second, from 30 s on
	], ids=["every third pulse", "27 of 40 a second"])
def test_a_camera_that_keeps_losing_frames_is_named(rings, tour, tmp_path, rate, looks, without): # noqa: F811
	judged, enough = Fed(rings, tour, tmp_path, lambda c: Pulses(int(60 * rate), without if c == 1 else ()), looks=looks,
		rate=rate)
	assert enough[100] # it was enough before the first loss
	assert judged["again"] and "Camera1" in judged["says"], "Camera1 lost {} frames, and it says: {}".format(len(without),
		judged["says"])


# RT2. The same promise, with one lost frame. The computer (or its USB controller) is held up for a moment, both cameras'
# frames wait in their drivers, and one driver has to drop one. The frames then come all at once, so for one look the two
# cameras' frames of the same number arrive together, though by the cameras' own clocks they are a pulse apart. Slips.Set
# goes by the arrival, takes the camera as in step again a frame late, and never sees the loss: green "enough" stays
def test_a_frame_lost_while_the_computer_was_held_up_is_seen(rings, tour, tmp_path): # noqa: F811
	late = {p: 30.95 - p / 10 + (p - 304) / 1e4 for p in range(304, 310)} # pulses 304 to 309 come at 30.95 s
	judged, enough = Fed(rings, tour, tmp_path, lambda c: Pulses(600, [305] if c == 1 else (), late))
	assert enough[100]
	assert judged["again"] and "Camera1" in judged["says"], "Camera1 lost a frame 30 s before the end, and it says: " + \
		judged["says"]


# RT3. boardcoverage.Judge: cameras "running free" are asked about the trigger; docs/calibration.md: "calibrat3 places each
# camera from another one that saw the board at the same moment". A camera left on its own clock, 0.8 % off the trigger, is
# near enough for the first seconds, in which it is "enough", and ends 5 frames off. Nothing is ever said of it, though
# most of its looks were out of step. (The fix withdraws the "enough" too: calibrat3 would pair those frames)
@pytest.mark.parametrize("since", [0, 300]) # from the start, and from 30 s on, as when its trigger wire comes loose
def test_a_camera_that_drifts_off_the_trigger_after_enough_is_told(rings, tour, tmp_path, since): # noqa: F811
	judged, enough = Fed(rings, tour, tmp_path, lambda c: [(n, n + max(0, n - since) * (0.008 if c == 1 else 0), 0.0) for n in
		range(1, 601)])
	assert any(enough) == bool(since) # now it is told before "enough", when it drifts from the start
	assert "Camera1" in Said(judged), "Camera1 is 5 frames off the others by the end, and it says: " + judged["says"]
	assert not judged["enough"] and judged["again"] and "trigger" in judged["missing"][0] and judged["lost"] == []


# RT4. docs/calibration.md: "Lean, each camera | 15 degrees | Tilt the board"; Pose: "no lens needed". A lens with ordinary
# barrel distortion (this repo's tests/cage_files cameras: 820 px, k1 -0.33) squeezes the picture's edge along the radius,
# which Pose reads as the board leaning. A board held flat to the camera the whole time gives "tilt to 30 degrees" or
# more, and a green "enough", for just the recording the lean limit is there to refuse
def test_a_board_that_never_leans_is_not_enough_through_a_real_lens(picture, detector): # noqa: F811
	h, w = scene.SIZE
	K, bend = np.array([[820.0, 0, 639.5], [0, 820.0, 511.5], [0, 0, 1]]), np.array([-0.33, 0, 0, 0, 0])
	pixels = np.stack(np.meshgrid(np.arange(w), np.arange(h)), -1).astype(np.float32).reshape(-1, 1, 2)
	straight = cv2.undistortPoints(pixels, K, bend, P=scene.K).reshape(h, w, 2).astype(np.float32) # in Film's picture
	sets, looks = [], []
	for at, turn in scene.Tour(60):
		image = scene.Film(picture, at, (0, 0, turn[2])) # turned in its own plane only: it never leans
		looks.append(detector.Find(image))
		sets.append(detector.Find(cv2.remap(image, straight[..., 0], straight[..., 1], cv2.INTER_LINEAR, borderValue=40)))
	assert Over(["Camera0", "Camera1"], [[f, f] for f in looks]).Judge()["cameras"][0]["tilt_deg"] < 5 # without the lens
	judged = Over(["Camera0", "Camera1"], [[f, f] for f in sets]).Judge()
	assert not judged["enough"], "the board never leaned, and it says: {} ({})".format(judged["says"],
		judged["cameras"][0]["has"])


# RT5. docs/calibration.md: "The recording panel says the same". The first viewer saw enough and was closed; a frame was
# lost; a viewer opened again finds the cameras out of step and says to record again if they share a trigger. The file
# keeps the first one's "enough" (Watcher.Write returns), so the panel is green while the viewer says "Not enough"
def test_the_panel_agrees_with_a_viewer_opened_again(rings, tour, tmp_path): # noqa: F811
	Fed(rings, tour, tmp_path, lambda c: Pulses(300))
	assert boardcoverage.ReadReport(tmp_path)["enough"]
	judged, _ = Fed(rings, tour, tmp_path, lambda c: [(n + 300, p + 300, late) for n, p, late in Pulses(300, [1] if c else
		())])
	assert not judged["enough"] and "record this calibration again" in judged["missing"][0]
	report = boardcoverage.ReadReport(tmp_path)
	assert not report["enough"], "the viewer says: {}; the panel says: {}".format(judged["missing"][0], report["says"])


# RT6. docs/calibration.md: a viewer that counted only a part of a recording says so, and the page then doesn't say that the
# recording fell short. "partial" is written only as the watcher ends by itself. A viewer that is killed (a crash, Task
# Manager, the computer's out-of-memory killer) leaves its last report with partial null, as one that saw the whole
# recording: the page then says "Record another before using its calibration" of a recording nobody watched to its end
def test_a_viewer_that_was_killed_counted_only_a_part(rings, tour, tmp_path): # noqa: F811
	from test_panel import page_functions, run_node
	prefix = name()
	writers = Feeds(rings, prefix)
	watcher = boardcoverage.Watcher([w.name for w in writers], scene.BOARD, str(tmp_path)).Open()
	watcher.detector.Find = lambda image: tour[watcher.coverage.looked % len(tour)]
	try:
		for n in range(1, 6): # half a second of the recording, then it is killed: nothing after this line runs in it
			for w in writers:
				w.Write(scene.Empty(), n, n * 100_000_000, n / 10)
			watcher.Look()
			watcher.Write()
	finally:
		watcher.Close()
	report = boardcoverage.ReadReport(tmp_path)
	_, fns = page_functions("esc", "tag", "renderCoverage")
	text = run_node("const els = {}; const $ = id => els[id] = els[id] || {};" + fns + "renderCoverage(" + json.dumps(report) +
		', "done"); console.log(JSON.stringify($("coversays").innerHTML));')
	assert "Record another" not in text, "it saw 0.5 s of the recording, and the page says: " + text


# RT7. docs/calibration.md: "If a camera loses a frame ... The window then says so in red, even if it had said "enough"
# before". Once the detector has failed nothing looks for lost frames any more. Before "enough" the window says so ("it
# counts no more"); after it, Viewer.CoverageText leaves only the green line, for the rest of the recording
def test_a_coverage_that_stopped_after_enough_says_that_it_stopped(rings, tour, tmp_path): # noqa: F811
	from campy import liveview
	prefix, at, found = name(), [0], [0]
	writers = Feeds(rings, prefix)

	def Next(seconds): # the watcher rests: the next pulse's frames come
		at[0] += 1
		for w in writers:
			w.Write(scene.Empty(), at[0], at[0] * 100_000_000, at[0] / 10)

	def Find(image):
		found[0] += 1
		if found[0] > 2 * len(tour):
			raise cv2.error("OpenCV: out of memory")
		return tour[(found[0] - 1) // 2]
	watcher = boardcoverage.Watcher([w.name for w in writers], scene.BOARD, str(tmp_path), say=lambda text: None,
		clock=lambda: 0.0, sleep=Next)
	watcher.detector.Find = Find
	watcher.Run()
	assert watcher.failed and watcher.Snapshot()[0]["enough"]
	viewer = liveview.Viewer(Args(prefix))
	try:
		viewer.board = watcher
		said = " ".join(text for text, _ in viewer.CoverageText())
		assert "stopped" in said, "it looks for lost frames no more, and the window says only: " + said
	finally:
		viewer.Close()


# RT8. A camera that lost nothing isn't blamed: Slips, "one that is only late ... isn't". At 60 frames a second a camera
# exposed for 10 ms longer than the others delivers each frame 10 ms after theirs, over half a frame. It is on the
# trigger, and its frames are the others' pulses, but no view of it is ever shared, and the window says to check the trigger
# and record again: every recording with those settings is refused, however well the board was shown
def test_a_camera_with_a_longer_exposure_is_not_told_to_record_again(rings, tour, tmp_path): # noqa: F811
	judged, _ = Fed(rings, tour, tmp_path, lambda c: [(n, n, 0.010 if c == 1 else 0.0) for n in range(1, 1801)], looks=12,
		rate=60.0)
	assert "lost a frame" not in Said(judged), judged["missing"]


# RT9. What is missing is named, for the right camera (Judge: "said already: it never saw the board"). With two cameras,
# when the first is the one that never saw the board, the second, which saw it all over its picture, is said to fall
# short too, and its tile never says "covered". The other way round only the blind one is named
def test_only_the_camera_that_never_saw_the_board_is_named_whichever_it_is(tour): # noqa: F811
	assert Over(["Camera0", "Camera1"], [[f, NONE] for f in tour]).Judge()["missing"] == ["Camera1 has not seen the board at all."]
	judged = Over(["Camera0", "Camera1"], [[NONE, f] for f in tour]).Judge()
	assert judged["missing"] == ["Camera0 has not seen the board at all."] and not judged["cameras"][1]["needs"]


# RT10. "enough for calibrat3", of a recording that calibrat3 is never given: campy-calibrate refuses one with fewer than 2
# cameras ("at least 2 cameras are needed"). A calibration recorded with one camera is green all the same
def test_one_camera_is_never_enough_for_calibrat3(tour): # noqa: F811
	judged = Over(["Camera0"], [[f] for f in tour]).Judge()
	assert not judged["enough"], judged["says"]


# RT11. boardcoverage.py: "It only gives feedback", and nothing in it stops the recording. A post: calibrate: board: that isn't
# a mapping raises TypeError in calibrate.WriteBoard, and campy-acquire catches only OSError: it ends with a traceback and
# records nothing. Before board.toml was written at the start, that setting cost only the calibrate step, afterwards
def test_a_wrong_board_setting_does_not_stop_the_recording(tmp_path):
	import imageio_ffmpeg
	from campy import manifest
	for camera in ("Camera0", "Camera1"):
		(tmp_path / camera).mkdir()
		w = imageio_ffmpeg.write_frames(str(tmp_path / camera / "calibration.mp4"), (320, 256), pix_fmt_in="gray", fps=10,
			macro_block_size=16, ffmpeg_log_level="error")
		w.send(None)
		for _ in range(20):
			w.send(np.full((256, 320), 90, np.uint8))
		w.close()
	env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), PYTHONUNBUFFERED="1")
	for key in (manifest.LAUNCHER_ENV, livefeed.FEED_ENV, "IMAGEIO_FFMPEG_EXE"):
		env.pop(key, None)
	config = tmp_path / "config.yaml"
	ran = {}
	for board in ("{board_x: 14, board_y: 9}", "14 x 9"):
		config.write_text("\n".join(["numCams: 2", 'cameraMake: "emu"', 'videoFolder: "{}"'.format(tmp_path.as_posix()),
			'videoFilename: "emucalibration.mp4"', "frameRate: 10", "recTimeInSec: 2", "chunkLengthInSec: 1",
			"displayFrameRate: 0", 'pixelFormatInput: "gray"', 'pixelFormatOutput: "yuv420p"', "gpuID: -1", 'codec: "h264"',
			'preflight: "off"', "post:", "  calibrate: {{calibrat3: '/not/here', board: {}}}".format(board), ""]))
		before = set(tmp_path.iterdir())
		proc = subprocess.run([sys.executable, "-c", "from campy.campy import Main; Main()", str(config)], cwd=str(tmp_path),
			env=env, capture_output=True, text=True, timeout=120)
		new = [d for d in set(tmp_path.iterdir()) - before if d.is_dir()]
		ran[board] = proc.returncode, sum(1 for d in new for v in d.rglob("*.mp4") if v.stat().st_size > 1000), \
			(proc.stdout + proc.stderr)[-1500:]
	assert ran["{board_x: 14, board_y: 9}"][:2] == (0, 2), ran # the same recording with a right board
	assert ran["14 x 9"][:2] == (0, 2), ran["14 x 9"][2]


# -- the second round, the same day, on the first round's fixes: 7 more

def Played(rings, tour, cameras, rate=10.0, gone=None): # noqa: F811
	# What the watcher says of cameras' frames, each (number, when it came s, its camera's stamp s), looked at every 0.2 s.
	# gone: (camera, from, to): its ring says LOST then, as campy's does while it waits for an unplugged camera
	writers = Feeds(rings, name(), len(cameras), rate=rate)
	watcher = boardcoverage.Watcher([w.name for w in writers], scene.BOARD).Open()
	watcher.detector.Find = lambda image: tour[watcher.coverage.looked % len(tour)]
	enough, at = [], 0.2
	try:
		for came, c, number, stamp in sorted((h, c, n, s) for c, frames in enumerate(cameras) for n, h, s in frames):
			while came > at + 0.01:
				if gone and gone[1] < at < gone[2] and not writers[gone[0]].lost:
					writers[gone[0]].Lost()
				if watcher.Look():
					enough.append(watcher.Snapshot()[0]["enough"])
				at += 0.2
			writers[c].Write(scene.Empty(), number, int(came * 1e9), stamp)
		watcher.Look()
		return watcher.Snapshot()[0], enough
	finally:
		watcher.Close()


# R2-1. docs/calibration.md: "If a camera loses a frame ... The window then says so in red, even if it had said "enough"
# before". Camera1 is exposed for longer, so its frames come 0.6 of a period after Camera0's (10 ms at 60 a second: what
# TOGETHER allows for). Camera0 then loses a frame: its frames now come 0.4 of a period after Camera1's, which has become
# the first. Slips.Look believes a camera's clock only when its frames moved by over 0.5, so the loss, plain by the
# clocks, is dropped at every look; and at 0.4 the two still share views. Green "enough" to the end
@pytest.mark.parametrize("cameras", [2, 3])
def test_a_loss_beside_a_camera_exposed_for_longer_is_named(rings, tour, tmp_path, cameras): # noqa: F811
	judged, enough = Fed(rings, tour, tmp_path, lambda c: [(n, p, 0.010 if c else 0.0) for n, p, _ in Pulses(2400, [1200] if
		c == 0 else ())], cameras, looks=12, rate=60.0)
	assert enough[90] # before the loss, at 20 s
	assert judged["again"] and "Camera0" in judged["says"], "Camera0 lost a frame 20 s before the end, and it says: " + \
		judged["says"]


# R2-2. The same promise. How late a camera's frames usually come is taken from its first 5 looks and never again. When they
# come a frame late in that first second (the computer is busiest as a recording starts), a frame lost later brings them
# back to just what is taken as usual: "moved" stays 0, and the loss is never said
def test_a_loss_after_a_late_first_second_is_named(rings, tour, tmp_path): # noqa: F811
	judged, enough = Fed(rings, tour, tmp_path, lambda c: Pulses(2400, [1200] if c == 1 else (), {p: 1 / 60 for p in range(1,
		72)} if c == 1 else None), looks=12, rate=60.0)
	assert enough[90]
	assert judged["again"] and "Camera1" in judged["says"], "Camera1 lost a frame 20 s before the end, and it says: " + \
		judged["says"]


# R2-2, its other face. Slips.Look's comment: "so that two clocks' own difference doesn't add up". After such a first
# second a good camera never counts as in step again (moved stays over 0.3), so its clock's difference does add up. At 100
# parts in a million, two ordinary crystals, a camera that lost nothing and is on the trigger is told to have run out of
# step after 76 s, and the recording is refused. The same recording without the late first second is enough (asserted)
def test_a_good_camera_is_not_blamed_after_a_late_first_second(rings, tour): # noqa: F811
	def cameras(late):
		return [[(n, n / 60 + 0.001 * c + (late if c == 1 and n < 72 else 0.0), 1000.0 * c + n / 60 * (1 + 1e-4 * c)) for n in
			range(1, 60 * 100)] for c in range(2)]
	assert Played(rings, tour, cameras(0.0), rate=60.0)[0]["enough"]
	judged, _ = Played(rings, tour, cameras(0.010), rate=60.0)
	assert not judged["again"], judged["says"]


# R2-3. docs/calibration.md: "It says to record again too when a camera isn't on the others' trigger". Only when its rate
# differs enough to be seen drifting. A camera left on its own clock at the trigger's rate (both 10 a second by a crystal)
# takes every picture half a period, 50 ms, after the others' of the same number, while the board moves. Its views
# are counted as shared ones (up to 0.75 of a period apart), it is "enough", and nothing is ever said, nor is it listed
# under "What it can't see". (A camera exposed for longer looks just the same, so the fix notes it, and says what to check,
# without withdrawing the "enough")
def test_a_camera_on_its_own_clock_at_the_triggers_rate_is_told(rings, tour, tmp_path): # noqa: F811
	judged, _ = Fed(rings, tour, tmp_path, lambda c: [(n, n + (0.5 if c == 1 else 0), 0.0) for n in range(1, 601)])
	assert "Camera1" in Said(judged), "Camera1's pictures are all 50 ms off the others', and it says: " + judged["says"]
	assert "50 ms after the others'" in judged["notes"][0] and "trigger" in judged["notes"][0]


# R2-4. What is missing is named, for the right camera. Cameras are unplugged and come back, and the trigger pauses meanwhile
# (or runs at a rate a little off frameRate). campy carries their stamps on by whole frame periods (unicam.Resume.Offset),
# without the pause, so their clocks no longer agree with the others'. When they are half of the cameras or more, theirs
# is the "middle", and the camera that recorded on without a fault is said to be off the trigger
@pytest.mark.parametrize("cameras", [2, 3])
def test_a_camera_that_was_never_unplugged_is_not_blamed_for_the_ones_that_were(rings, tour, cameras): # noqa: F811
	def When(n):
		return n * 0.1 + (2.35 if n >= 80 else 0.0) # the trigger pauses for 2.35 s before pulse 80
	played = []
	for c in range(cameras):
		played.append([(n, When(n) + 0.002 * c, 1000.0 * c + (When(n) if c == 0 or n < 100 else When(59) + (n - 59) * 0.1)) for n
			in range(1, 300) if c == 0 or not 60 <= n < 100])
	judged, _ = Played(rings, tour, played, gone=(1, 6.1, When(100) - 0.05))
	assert {k["camera"] for k in judged["lost"]} == {"Camera{}".format(c) for c in range(1, cameras)} # these did
	assert judged["adrift"] == [], judged["says"]


# R2-5. docs/calibration.md: "A lens draws a flat board in at the picture's edges as if it leaned; that is worked out from how
# the board's rows bend, and left out". Poses takes the bend about the picture's middle. A wide lens whose centre is 40 px
# of 1280 off it (an ordinary mounting) leaves enough of it in for a board that never leaned to pass 15 degrees. The
# same lens with its centre in the middle is refused (asserted)
def test_a_flat_board_is_not_enough_through_a_lens_a_little_off_centre(picture, detector): # noqa: F811
	h, w = scene.SIZE
	bend = np.array([-0.4, 0.15, 0, 0, 0])
	pixels = np.stack(np.meshgrid(np.arange(w), np.arange(h)), -1).astype(np.float32).reshape(-1, 1, 2)
	judged = {}
	for off in (0, 40):
		K = np.array([[820.0, 0, 639.5 + 0.8 * off], [0, 820.0, 511.5 - 0.6 * off], [0, 0, 1]])
		straight = cv2.undistortPoints(pixels, K, bend, P=scene.K).reshape(h, w, 2).astype(np.float32) # in Film's picture
		sets = [detector.Find(cv2.remap(scene.Film(picture, at, (0, 0, turn[2])), straight[..., 0], straight[..., 1],
			cv2.INTER_LINEAR, borderValue=40)) for at, turn in scene.Tour(60)]
		judged[off] = Over(["Camera0", "Camera1"], [[f, f] for f in sets]).Judge()
	assert not judged[0]["enough"] and "tilt" in judged[0]["cameras"][0]["needs"]
	assert not judged[40]["enough"], "the board never leaned, and it says: {} ({})".format(judged[40]["says"],
		judged[40]["cameras"][0]["has"])


# R2-6. Watcher.Write: "an earlier viewer saw enough of this recording: what this one missed doesn't undo it". It does since
# report["apart"] lets a late viewer write. "apart" is over half of the looks, so at the first look one late frame is all
# of them: the earlier "enough" is replaced at once, and every later write goes on, though both cameras are in step
def test_one_late_frame_does_not_undo_what_an_earlier_viewer_saw(rings, tour, tmp_path): # noqa: F811
	Fed(rings, tour, tmp_path, lambda c: Pulses(300))
	assert boardcoverage.ReadReport(tmp_path)["enough"]
	writers, now = Feeds(rings, name()), [30.0]
	pulse = [300]

	def Next(seconds): # the watcher rests: the next pulse's frames come. The first one's are 80 ms late on Camera1
		pulse[0] += 1
		now[0] = pulse[0] / 10
		if pulse[0] > 310:
			watcher.stopping.set() # the viewer is closed after 1 s, too soon for an "enough" of its own
			return
		for c, w in enumerate(writers):
			w.Write(scene.Empty(), pulse[0], int((now[0] + (0.08 if c == 1 and pulse[0] == 301 else 0.0)) * 1e9), 1000.0 * c + now[0])
	for w in writers:
		w.written = 300 # it recorded those before this viewer was opened
	watcher = boardcoverage.Watcher([w.name for w in writers], scene.BOARD, str(tmp_path), clock=lambda: now[0], sleep=Next)
	watcher.detector.Find = lambda image: tour[watcher.coverage.looked % len(tour)]
	watcher.Run()
	assert watcher.failed is None and watcher.coverage.looked == 10 and watcher.coverage.apart == [0, 1]
	report = boardcoverage.ReadReport(tmp_path)
	assert report["enough"], "the earlier viewer saw enough, and the panel says: {} {}".format(report["says"], report["missing"])


# R2-7. docs/calibration.md, "What it can't see": a frame lost "after its watch stopped", which the window says beside "enough"
# (CoverageText). As the recording ends, Viewer.StopBoard lets go of the watcher, and that line with it: the result that
# stays on the window is a plain green "enough"
def test_a_watch_that_stopped_is_still_said_once_the_recording_has_ended(rings, tour, tmp_path): # noqa: F811
	from campy import liveview
	prefix, at, found = name(), [0], [0]
	writers = Feeds(rings, prefix)

	def Next(seconds):
		at[0] += 1
		for w in writers:
			w.Write(scene.Empty(), at[0], at[0] * 100_000_000, at[0] / 10)

	def Find(image):
		found[0] += 1
		if found[0] > 2 * len(tour):
			raise cv2.error("OpenCV: out of memory")
		return tour[(found[0] - 1) // 2]
	watcher = boardcoverage.Watcher([w.name for w in writers], scene.BOARD, str(tmp_path), say=lambda text: None,
		clock=lambda: 0.0, sleep=Next)
	watcher.detector.Find = Find
	watcher.Run()
	viewer = liveview.Viewer(Args(prefix))
	try:
		viewer.board = watcher
		assert "stopped" in " ".join(text for text, _ in viewer.CoverageText()) # while it records
		viewer.StopBoard() # as Viewer.Check does when the recording has ended
		said = " ".join(text for text, _ in viewer.CoverageText())
		assert "stopped" in said, "once the recording has ended the window says only: " + said
	finally:
		viewer.Close()


# -- random recordings through the rule for lost frames (boardcoverage.Slips), which three of the breaks went round

def Looks(seed, kind):
	# A recording of 2 to 8 cameras, 10 to 100 frames a second, each camera's clock its own (up to 60 ppm off); often one is
	# held up for a while and its frames then come all at once, or the trigger pauses. kind: what goes wrong in the last
	# camera besides. Returns what Slips says of it, looked at 2 to 5 times a second, and the last camera
	import random
	r, noise = random.Random("{} {}".format(kind, seed)), np.random.default_rng(seed)
	n, fps = r.choice([2, 2, 3, 4, 8]), r.choice([10, 10, 30, 60, 100])
	period, N = 1 / fps, fps * 20
	pulses = np.arange(N + 4 * fps) * period
	if r.random() < 0.3 and kind != "runs free": # (one that runs on while the others wait has no frame of theirs to go by)
		pulses[r.randrange(N // 4, N // 2):] += r.uniform(0.5, 20)
	held, seconds, all_held = r.randrange(N // 4, 3 * N // 4), r.uniform(0.3, 2), "all held" in kind
	cameras = []
	for c in range(n):
		last, own = c == n - 1, pulses.copy()
		if kind == "runs free" and last:
			own = np.arange(len(pulses)) * period * (1 + r.choice([-1, 1]) * r.uniform(0.003, 0.03))
		host = own + 0.004 + np.abs(noise.normal(0, r.choice([0.0002, 0.001]), len(own)))
		if "exposed for longer" in kind and last:
			host += r.choice([0.4, 0.55, 0.7]) * period
		if "late start" in kind and last: # its frames of the first second or so
			host[pulses < 1.2] += r.choice([0.6, 1.0, 1.4]) * period
			host = np.maximum.accumulate(host)
		if all_held or r.random() < 0.5:
			at = held if all_held else r.randrange(N // 4, 3 * N // 4)
			waits = (host >= own[at]) & (host < own[at] + seconds)
			host[waits] = own[at] + seconds + np.arange(waits.sum()) * 4e-4
			host = np.maximum.accumulate(host)
		kept = np.ones(len(own), bool)
		if c == (0 if "the other loses" in kind else n - 1) and "loses" in kind:
			at = held + max(1, int(seconds * fps / 2)) if all_held else r.randrange(N // 4, 3 * N // 4)
			if "on and on" in kind:
				kept[at:] = noise.random(len(own) - at) > r.choice([0.05, 0.2, 0.33, 0.5])
			else:
				kept[at:at + (r.randint(9, 60) if "many" in kind else 1)] = False
		cameras.append((host[kept], own[kept] * (1 + r.uniform(-6e-5, 6e-5)) + r.uniform(0, 1e4)))
	slips, looked, now, gap = boardcoverage.Slips(n, fps, 8), 0, 0.0, r.choice([0.2, 0.45])
	while now < pulses[N + 3 * fps]:
		had = {c: int(np.searchsorted(cameras[c][0], now, "right")) for c in range(n)}
		had = {c: k for c, k in had.items() if k}
		number = min((k for k in had.values() if k > max(had.values()) - 7), default=0)
		if number <= looked:
			now += 0.02
			continue
		looked, now = number, now + gap
		frames = {c: livefeed.Frame(None, number, int(cameras[c][0][number - 1] * 1e9), cameras[c][1][number - 1], 0) for c, k in
			had.items() if k - 8 < number <= k}
		slips.Look(frames, {c: (np.arange(max(0, k - 8), k) + 1, (cameras[c][0][max(0, k - 8):k] * 1e9).astype(np.int64),
			cameras[c][1][max(0, k - 8):k]) for c, k in had.items()})
	return slips, 0 if "the other loses" in kind else n - 1


@pytest.mark.parametrize("kind", ["nothing", "all held", "exposed for longer", "late start", "loses one", "loses many",
	"loses on and on", "all held, loses one", "late start, loses one", "exposed for longer, the other loses one", "runs free"])
def test_random_recordings(kind):
	for seed in range(12):
		slips, last = Looks(seed, kind)
		if "loses" in kind:
			assert set(slips.lost) == {last} and not slips.adrift, (seed, slips.lost, slips.adrift)
			assert "one" not in kind or slips.lost[last][0] == 1, (seed, slips.lost)
		elif kind == "runs free": # (which of two runs free can't be told)
			assert slips.adrift or slips.lost, seed
		else:
			assert not slips.lost and not slips.adrift, (seed, slips.lost, slips.adrift)


# The rule of two joining pairs (30 December 2026, campy#880): a red team found no false "enough" in 39,263 rigs, and these
# five faults in what is said and what it costs

def Blamed(judged):
	return [c["name"] for c in judged["cameras"] if "the others' trigger" in c["needs"]]


# R3-1. docs/calibration.md: "Tell them which camera it names". One camera's trigger cable is loose, and the board hasn't been
# between the other two yet: those two were named, and they weren't asked for the board
def test_a_camera_on_the_trigger_is_not_blamed_for_the_one_that_is_off_it(tour): # noqa: F811
	coverage = Over("abc", [])
	for k, found in enumerate(tour):
		coverage.Add([found, found if k % 2 else NONE, NONE if k % 2 else found], apart=[0])
	judged = coverage.Judge()
	assert Blamed(judged) == ["a"] and len(judged["missing"]) == 2
	assert "where b and c both see it (0 of 10 views)" in judged["missing"][0] and judged["missing"][1].startswith("a doesn't take its")


# R3-2. "Judge runs about once a second": each view drawn asks three times, and looking for the thin joins took 4 ms with 16 cameras
def test_the_thin_joins_are_looked_for_again_only_when_a_pair_joins():
	names = [chr(97 + c) for c in range(16)]
	coverage = Joined(names, list(itertools.combinations(range(16), 2)))
	first, groups, calls = coverage.Judge(), coverage.Groups, []
	with mock.patch.object(coverage, "Groups", lambda *a: calls.append(1) or groups(*a)):
		for _ in range(30):
			coverage.pairs[0, 1] = coverage.pairs[1, 0] = coverage.pairs[0, 1] + 1
			assert coverage.Judge()["enough"] == first["enough"]
		assert len(calls) == 30 # once each, for the groups; it was 121
		thin = coverage.Thin(10)
		coverage.pairs[0, 1] = coverage.pairs[1, 0] = 900
		assert coverage.Thin(10) is thin # kept, not worked out again
		coverage.pairs[0, 2:] = coverage.pairs[2:, 0] = 0
		assert not coverage.Judge()["enough"] # and what changed is seen


# R3-3. "c shares too few views with the others", of a camera that shares hundreds: it is a that hangs on one pair
def test_the_line_about_the_trigger_is_true_of_the_counts():
	coverage = Joined("abcd", {(0, 1): 20, (1, 2): 500, (1, 3): 500, (2, 3): 500})
	coverage.apart[2] = coverage.apart[3] = 50
	judged = coverage.Judge()
	assert len(judged["missing"]) == 1 and judged["missing"][0].startswith("c and d don't take their pictures") and Blamed(judged) == ["c", "d"]


# R3-4. One request for the trigger came as two lines, and a camera "needs" it twice
def test_one_request_for_the_trigger_is_one_line():
	coverage = Joined("abcd", {(0, 1): 20, (1, 2): 20, (1, 3): 20, (2, 3): 9})
	coverage.apart[2] = coverage.apart[3] = 50
	judged = coverage.Judge()
	assert len(judged["missing"]) == 1 and [c["needs"].count("the others' trigger") for c in judged["cameras"]] == [0, 0, 1, 1]


# R3-5. Nor is one for the board two lines before the cameras are joined, and every camera is asked for in some line
def test_one_request_for_the_board_is_one_line_before_the_cameras_are_joined_too():
	lines = Joined("abc", {(1, 2): 7}).Judge()["missing"]
	asked = [frozenset(re.search(r"where (\w) and (\w) both see it", line).groups()) for line in lines]
	assert asked[0] == {"b", "c"} and len(asked) == len(set(asked)) == 2 and set.union(*map(set, asked)) == set("abc")
	# Two pairs that could join two groups are as far along: both groups ask for the same one
	assert len(Joined("abcd", {(0, 1): 20, (2, 3): 20, (0, 3): 5, (1, 2): 5}).Judge()["missing"]) == 1


# The rule of two and three pairs (1 January 2027, campy#880): a second red team found no false "enough" in 54,126 rigs, and two
# faults in what is said when a camera's frames mostly come late (Slips.Late: apart, but neither lost nor adrift)

PERIOD = 0.1 # s, 10 frames a second


def Recorded(names, tour, sees): # noqa: F811
	# Two tours of the board, looked at by Slips as by the Watcher. sees(k): the cameras that see it then. The first camera's
	# frames come 0.9 of a period late, and in every fourth look 0.3
	coverage, slips, n = Over(names, []), boardcoverage.Slips(len(names), 1 / PERIOD), len(names)
	for k, view in enumerate(tour + tour):
		numbers = np.arange(2 * k + 2, 2 * k + 10)
		late = [(0.3 if k % 4 == 0 else 0.9) * PERIOD] + [0.0] * (n - 1)
		frames = {c: (numbers, ((numbers * PERIOD + late[c]) * 1e9).astype(np.int64), numbers * PERIOD) for c in range(n)}
		apart = slips.Look({c: types.SimpleNamespace(hostTime=int(frames[c][1][-1])) for c in range(n)}, frames)
		assert apart == ([0] if k % 4 else [])
		coverage.Add([view if c in sees(k) else NONE for c in range(n)], apart)
	assert not slips.lost and not slips.adrift # so it never says to record again
	return coverage


# R4-1. "left shares no view with any other camera", of one that shares 8 with the camera that is late: 0 was the count of the pair asked for
def test_cameras_that_share_views_with_a_late_one_are_not_said_to_share_none(tour): # noqa: F811
	judged = Recorded(["top", "left", "right"], tour, lambda k: {0, 1} if k < 32 else {1} if k % 2 else {2}).Judge()
	assert judged["pairs"][1] == [8, 0, 0] and judged["apart"] == ["top"] # as set up
	assert "left shares too few views with any other camera: move the board where left and right both see it (0 of 10 views)." in judged["missing"]
	judged = Recorded("abcd", tour, lambda k: {0, 2, 3} if k < 32 else {0, 1} if k < 100 else {2, 3}).Judge()
	assert judged["pairs"][0][2:] == [8, 8] and judged["apart"] == ["a"]
	assert [line for line in judged["missing"] if line.startswith("c and d share too few views with the others")]


# R4-2. d's picture asked for views with a, the one camera that is late, where the line beside it asks for c and b
def test_no_picture_asks_for_views_with_the_camera_that_is_off_the_trigger(tour): # noqa: F811
	judged = Recorded("abcd", tour, lambda k: {0, 1} if k < 80 else {2, 3}).Judge()
	assert judged["apart"] == ["a"] and ["where c and b both see it" in line for line in judged["missing"]] == [True]
	assert [c["needs"] for c in judged["cameras"]] == [[], [], ["views shared with b"], ["views shared with b"]]
