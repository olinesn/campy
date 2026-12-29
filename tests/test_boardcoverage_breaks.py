"""
What a red team broke in the board's coverage (campy/boardcoverage.py and what shows it) on 29 December 2026, before it was
merged: 11 promises, each with the test that showed it broken, all fixed since. Frames go in through the real feed writer
(livefeed.RingWriter), numbered and stamped as unicam.GrabFrames does: a camera that misses a trigger pulse numbers its
next frame on from its last; its stamps are its own clock's; a frame that comes late keeps its own stamp. Times are
simulated, but in the one test that runs campy-acquire.
"""

import json, os, subprocess, sys

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")
if not hasattr(cv2, "aruco") or not hasattr(cv2.aruco, "CharucoDetector"):
	pytest.skip("this OpenCV has no ChArUco detector", allow_module_level=True)

import board_scene as scene
from campy import boardcoverage, livefeed
from test_boardcoverage import NONE, Args, Fed, Feeds, Over, Pulses, detector, picture, tour # noqa: F401 (fixtures)
from test_livefeed import name, rings # noqa: F401 (rings: a fixture)


def Said(judged):
	return " ".join([judged["says"]] + judged["missing"] + [n for c in judged["cameras"] for n in c["needs"]])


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
def test_a_camera_that_drifts_off_the_trigger_after_enough_is_told(rings, tour, tmp_path): # noqa: F811
	judged, enough = Fed(rings, tour, tmp_path, lambda c: [(n, n * (1.008 if c == 1 else 1), 0.0) for n in range(1, 601)])
	assert any(enough[:40])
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
		if kind == "exposed for longer" and last:
			host += 0.6 * period
		if all_held or r.random() < 0.5:
			at = held if all_held else r.randrange(N // 4, 3 * N // 4)
			waits = (host >= own[at]) & (host < own[at] + seconds)
			host[waits] = own[at] + seconds + np.arange(waits.sum()) * 4e-4
			host = np.maximum.accumulate(host)
		kept = np.ones(len(own), bool)
		if last and "loses" in kind:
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
	return slips, n - 1


@pytest.mark.parametrize("kind", ["nothing", "all held", "exposed for longer", "loses one", "loses many", "loses on and on",
	"all held, loses one", "runs free"])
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
