"""campy-align, on made-up recordings whose true trigger for every frame is known."""

import csv
import json
import pathlib

import numpy as np
import pytest

from campy import align


T_TRUE = 1 / 60 * (1 + 150e-6) # the trigger's real period: a trigger controller is a little off
HOST0 = 5_000_000_000_000      # the computer's clock (ns) at the first trigger


def trigger_s(k):
	# Seconds from trigger 1 to trigger k
	return (k - 1) * T_TRUE


def write_meta(folder, **meta):
	with open(folder / "metadata.csv", "w", newline="") as f:
		w = csv.writer(f, delimiter=",", quoting=csv.QUOTE_ALL)
		for row in meta.items():
			w.writerow(row)


def write_csv(path, header, rows):
	with open(path, "w", newline="") as f:
		w = csv.writer(f)
		w.writerow(header)
		w.writerows(rows)


def triggered_camera(root, name, first, last, missed=(), dropped=(), ppm=20.0, lag_ms=6.0,
		host=True, frame_rate=60, seed=0, **meta):
	"""
	A camera that made a frame for each of triggers first..last, except the
	missed ones. campy grabbed the dropped ones but did not write them. Returns
	{campy frame number: true trigger}.
	"""
	rng = np.random.default_rng(seed)
	folder = root / name
	folder.mkdir()
	grabbed = [k for k in range(first, last + 1) if k not in missed]
	written = [(n, k) for n, k in enumerate(grabbed, start=1) if k not in dropped]
	t = np.array([trigger_s(k) * (1 + ppm * 1e-6) for _, k in written])
	np.save(folder / "frametimes.npy", np.array([[n for n, _ in written], t - t[0]]))
	if host:
		arrive = [HOST0 + trigger_s(k) * 1e9 + lag_ms * 1e6 + rng.exponential(1.5e6) for _, k in written]
		np.save(folder / "hosttimes.npy", np.array(arrive, dtype=np.int64))
	write_meta(folder, **dict(dict(cameraName=name, cameraMake="flir", frameRate=frame_rate, cameraTrigger="Line0"), **meta))
	return dict(written)


def ratcam(root, name, first_pulse, last_pulse, fps=20.0, start_s=0.01, duration_s=9.9, ppm=-30.0,
		pulse_times=None, seed=1):
	"""
	A RatCam with the trigger on its SYNC input. Its clock runs ppm off and
	from its own zero; pulses can wait behind a frame on USB. Returns
	{campy frame number: true fractional trigger of the frame's start}.
	"""
	rng = np.random.default_rng(seed)
	folder = root / name
	folder.mkdir()

	def dev_us(s): # the camera's clock, for seconds from trigger 1
		return int(round((123.4 + s * (1 + ppm * 1e-6)) * 1e6))

	if pulse_times is None:
		pulse_times = [trigger_s(k) for k in range(first_pulse, last_pulse + 1)]
	pulses = []
	for n, s in enumerate(pulse_times):
		queued = rng.uniform(0, 100e6) if rng.random() < 0.7 else 0 # behind a frame on a full-speed link
		pulses.append([1000 + n, dev_us(s), int(HOST0 + s * 1e9 + 0.3e6 + queued)])
	write_csv(folder / "ratcam_sync.csv", ["pulse", "t_us", "host_ns"], pulses)

	starts = start_s + np.arange(int(duration_s * fps)) / fps
	frames = [[n, 500 + n, dev_us(s), int(HOST0 + (s + 1 / fps + 0.05) * 1e9)] for n, s in enumerate(starts, start=1)]
	write_csv(folder / "ratcam_frames.csv", ["frame", "camera_frame", "t_us", "host_ns"], frames)
	t_us = np.array([f[2] for f in frames])
	np.save(folder / "frametimes.npy", np.array([[f[0] for f in frames], (t_us - t_us[0]) / 1e6]))
	np.save(folder / "hosttimes.npy", np.array([f[3] for f in frames], dtype=np.int64))
	write_meta(folder, cameraName=name, cameraMake="ratcam", frameRate=fps, cameraTrigger="None")
	return {n: 1 + s / T_TRUE for n, s in enumerate(starts, start=1)}


def aligned(root, name):
	with open(root / name / "aligned.csv") as f:
		return list(csv.DictReader(f))


def run(root):
	out = []
	summary = align.Run(str(root), log=out.append)
	return summary, "\n".join(out)


def no_frames(root, name, **settings):
	"""A camera that opened and never got a frame (its trigger cable out): its folder as campy itself leaves it."""
	from campy import configurator
	from campy.cameras import unicam
	params = configurator.DefaultParams()
	params.update(dict(dict(cameraMake="flir", cameraName=name, n_cam=0, videoFolder=str(root), videoFilename="0.mp4",
		frameRate=60, recTimeInSec=5, cameraTrigger="Line0"), **settings))
	unicam.WriteMetadata(params) # as it starts grabbing
	unicam.SaveMetadata(params, dict(unicam.GrabData(params), framesGrabbed=0), unicam.Recording()) # as it ends (GrabFrames)
	assert align.ReadMetadata(str(root / name / "metadata.csv"))["framesWritten"] == 0
	assert not (root / name / "frametimes.npy").exists()


def test_a_camera_that_recorded_no_frame_is_named(tmp_path):
	# It was left out of the list and of alignment.json without a word, and the post step said "2 of 2 cameras"
	from campy import labsync, match, post
	for name, first in (("CamA", 1), ("CamC", 3)):
		triggered_camera(tmp_path, name, first, 300, missed=(50,) if name == "CamA" else ())
	alone, _ = run(tmp_path)
	rows = {name: aligned(tmp_path, name) for name in ("CamA", "CamC")}

	no_frames(tmp_path, "CamB")
	(tmp_path / "CamB" / "aligned.csv").write_text("frame,trigger,t_s\n1,1,0.000000\n") # an earlier recording's
	summary, text = run(tmp_path)
	with open(tmp_path / "alignment.json") as f:
		assert json.load(f) == summary
	camera = summary["cameras"].pop("CamB")
	assert (camera["frames"], camera["aligned"]) == (0, False)
	assert camera["warnings"][0] == "it recorded no frame (it has no frametimes.npy)"
	assert "  CamB  flir    no frames: not aligned\n" in text
	assert not (tmp_path / "CamB" / "aligned.csv").exists() # set aside, as for any camera that isn't aligned
	# The others are placed as they were without it
	assert summary == alone
	assert {name: aligned(tmp_path, name) for name in rows} == rows

	class Log:
		def Say(self, text):
			pass
	state, said = post.StepAlign(str(tmp_path), {}, Log())
	assert state == "done" and said.startswith("2 of 3 cameras on the trigger's timeline")
	assert said.endswith("; recorded no frame: CamB") and "no trigger pulse without a frame" not in said
	# What else reads alignment.json
	with pytest.raises(match.MatchError, match="CamB: it has no frame times .*: it took no frame"):
		match.ReadCameras(str(tmp_path))
	alignment, why = labsync.Alignment(str(tmp_path))
	assert why is None
	assert labsync.Unplaced(str(tmp_path), alignment)["CamB"].startswith("campy-align could not align it: it recorded no frame")


def test_the_align_step_doesnt_say_that_all_is_well_beside_a_camera_without_frames(monkeypatch):
	# No pause, and no pulse that the others missed: "no trigger pulse without a frame" is then true of them alone
	from campy import post
	cams = {"CamA": {"aligned": True, "frames": 300}, "CamB": {"aligned": False, "frames": 0}}
	monkeypatch.setattr(align, "Run", lambda folder, log: {"cameras": cams})
	state, said = post.StepAlign("", {}, None)
	assert state == "done" and said.endswith("; recorded no frame: CamB") and "without a frame" not in said
	cams["CamB"] = {"aligned": True, "frames": 300}
	assert post.StepAlign("", {}, None)[1].endswith("; no trigger pulse without a frame")


def test_a_camera_without_frames_hides_none_of_the_same_name(tmp_path):
	# An older folder of the camera, renamed by hand, or a metadata.csv nobody can read: the others are aligned as before
	triggered_camera(tmp_path, "CamA", 1, 300)
	no_frames(tmp_path, "CamA_old")
	write_meta(tmp_path / "CamA_old", cameraName="CamA", cameraMake="flir")
	(tmp_path / "CamX").mkdir()
	(tmp_path / "CamX" / "metadata.csv").write_text("note," + "x" * 200000 + "\n") # past csv's limit for a field
	summary, text = run(tmp_path)
	assert summary["cameras"]["CamA"]["aligned"] and summary["cameras"]["CamA"]["frames"] == 300
	assert summary["cameras"]["CamX"]["aligned"] is False and "CamX" in text


def test_only_cameras_without_frames_is_still_an_error(tmp_path):
	no_frames(tmp_path, "CamA")
	with pytest.raises(align.AlignError, match="no camera folders"):
		align.Run(str(tmp_path), log=lambda text: None)


def test_every_camera_from_the_first_trigger(tmp_path):
	a = triggered_camera(tmp_path, "CamA", 1, 600, missed={100}, dropped={200, 201})
	b = triggered_camera(tmp_path, "CamB", 1, 600, ppm=-40, lag_ms=7, seed=2)
	eye = ratcam(tmp_path, "Eye", 1, 600)
	summary, text = run(tmp_path)

	assert abs(summary["trigger_period_s"] / T_TRUE - 1) < 1e-4
	for name, truth in (("CamA", a), ("CamB", b)):
		rows = aligned(tmp_path, name)
		assert {int(r["frame"]): int(r["trigger"]) for r in rows} == truth
		assert float(rows[-1]["t_s"]) == pytest.approx(599 * summary["trigger_period_s"])
	s = summary["cameras"]["CamA"]
	assert (s["triggers_without_frame"], s["dropped_by_campy"], s["missed_by_camera"]) == (3, 2, 1)
	assert (s["start_trigger"], s["start_from"], s["start_unsure"]) == (1, "arrival times", False)
	assert 5 < s["frame_lag_after_pulse_ms"] < 7 # what the made-up camera's frames took to arrive

	rows = aligned(tmp_path, "Eye")
	got = np.array([float(r["trigger"]) for r in rows])
	want = np.array([eye[int(r["frame"])] for r in rows])
	assert np.max(np.abs(got - want)) < 1e-3 # a thousandth of a frame period
	assert all(r["between_pulses"] == "1" for r in rows)
	assert "CamA" in text and "1 missed by the camera" in text


def test_a_ratcam_log_cut_short_aligns_the_frames_it_has(tmp_path):
	# A recording that stopped without closing: frametimes.npy holds frames
	# that ratcam_frames.csv had not written yet (each writes about every second)
	triggered_camera(tmp_path, "CamA", 1, 600)
	eye = ratcam(tmp_path, "Eye", 1, 600)
	path = tmp_path / "Eye" / "ratcam_frames.csv"
	with open(path, newline="") as f:
		rows = list(csv.reader(f))
	assert len(rows) == 1 + 198
	write_csv(path, rows[0], rows[1:151])
	summary, text = run(tmp_path)

	rows = aligned(tmp_path, "Eye")
	assert [int(r["frame"]) for r in rows] == list(range(1, 151))
	got = np.array([float(r["trigger"]) for r in rows])
	want = np.array([eye[int(r["frame"])] for r in rows])
	assert np.max(np.abs(got - want)) < 1e-3
	assert summary["cameras"]["Eye"]["frames"] == 150
	assert "its last 48 frames in frametimes.npy are not in ratcam_frames.csv" in text
	assert summary["cameras"]["CamA"]["warnings"] == []


@pytest.mark.parametrize("log", ["header only", "empty", "no frametimes"])
def test_a_ratcam_with_no_frames_logged_yet(tmp_path, log):
	# Cut off before ratcam_frames.csv got its first batch of rows (empty: its
	# header was still in campy's buffer), or before frametimes.npy did (it is
	# made, empty, with the first batch), while ratcam_sync.csv had pulses
	a = triggered_camera(tmp_path, "CamA", 5, 600)
	ratcam(tmp_path, "Eye", 1, 600)
	path = tmp_path / "Eye" / "ratcam_frames.csv"
	if log == "no frametimes":
		np.save(tmp_path / "Eye" / "frametimes.npy", np.zeros((2, 0)))
		np.save(tmp_path / "Eye" / "hosttimes.npy", np.zeros(0, np.int64))
	else:
		path.write_text(path.read_text().splitlines()[0] + "\n" if log == "header only" else "")
	summary, text = run(tmp_path)

	s = summary["cameras"]["Eye"]
	assert (s["aligned"], s["frames"], s["first_trigger"], s["pulses"]) == (True, 0, None, 600)
	assert "Eye   ratcam  no frames; 600 pulses" in text
	assert s["warnings"] == ["{} (the recording stopped without closing?): no frames to align".format(
		"frametimes.npy has no frames" if log == "no frametimes" else
		"none of its 198 frames in frametimes.npy are in ratcam_frames.csv")]
	# Its pulses still place the other camera
	assert summary["starts_from"] == "Eye"
	assert {int(r["frame"]): int(r["trigger"]) for r in aligned(tmp_path, "CamA")} == a
	assert aligned(tmp_path, "Eye") == []


@pytest.mark.parametrize("hosttimes", ["a batch short", "longer"])
def test_arrival_times_that_do_not_match_the_frames(tmp_path, hosttimes):
	# frametimes.FrameTimes writes frametimes.npy, then hosttimes.npy: killed
	# between the two, hosttimes.npy is a batch (about a second of frames)
	# short. Killed as Close(keep) cuts the two to what the video took, longer
	triggered_camera(tmp_path, "CamA", 1, 600)
	b = triggered_camera(tmp_path, "CamB", 31, 600, seed=2)
	path = tmp_path / "CamB" / "hosttimes.npy"
	host = np.load(path)
	np.save(path, host[:-60] if hosttimes == "a batch short" else np.concatenate([host, host[-5:] + 10**9]))
	summary, text = run(tmp_path)

	s = summary["cameras"]["CamB"]
	assert (s["start_trigger"], s["start_from"], s["start_unsure"]) == (31, "arrival times", False)
	assert {int(r["frame"]): int(r["trigger"]) for r in aligned(tmp_path, "CamB")} == b # every frame
	if hosttimes == "a batch short":
		assert s["warnings"] == ["hosttimes.npy has arrival times for 510 of its 570 frames (the recording "
			"stopped without closing?): its start is worked out from those"]
	else:
		assert s["warnings"] == ["hosttimes.npy has 5 more arrival times than frametimes.npy has frames, "
			"and they are left out"]
	assert "assumed" not in text


def test_no_arrival_times_yet(tmp_path):
	# Killed after frametimes.npy got its first batch, before hosttimes.npy did
	triggered_camera(tmp_path, "CamA", 1, 600)
	triggered_camera(tmp_path, "CamB", 31, 600, seed=2)
	np.save(tmp_path / "CamB" / "hosttimes.npy", np.zeros(0, np.int64))
	summary, text = run(tmp_path)
	s = summary["cameras"]["CamB"]
	assert (s["start_from"], s["warnings"]) == ("assumed", ["hosttimes.npy has arrival times for 0 of its 570 "
		"frames (the recording stopped without closing?)"])
	assert "CamB  flir    570 frames, triggers 1-570; started at trigger 1 (assumed: no arrival times)" in text


def test_sync_pulses_out_of_order(tmp_path):
	# ratcam_sync.csv is put in order of time only when the recording closes.
	# Out of order, each step back counted as triggers without a pulse, and the
	# first row as the RatCam's first pulse
	a = triggered_camera(tmp_path, "CamA", 1, 600)
	eye = ratcam(tmp_path, "Eye", 1, 600)
	path = tmp_path / "Eye" / "ratcam_sync.csv"
	with open(path, newline="") as f:
		header, *rows = list(csv.reader(f))
	rows[0], rows[1] = rows[1], rows[0]
	for i in range(30, len(rows) - 4, 60): # one pulse in 60 written three later
		rows.insert(i + 3, rows.pop(i))
	write_csv(path, header, rows)
	summary, text = run(tmp_path)

	s = summary["cameras"]["Eye"]
	assert (s["start_trigger"], s["triggers_without_pulse"], s["frames_outside_pulses"], s["warnings"]) == \
		(1, 0, 0, [])
	rows = aligned(tmp_path, "Eye")
	got = np.array([float(r["trigger"]) for r in rows])
	want = np.array([eye[int(r["frame"])] for r in rows])
	assert np.max(np.abs(got - want)) < 1e-3
	assert {int(r["frame"]): int(r["trigger"]) for r in aligned(tmp_path, "CamA")} == a


def test_cameras_that_started_after_the_trigger(tmp_path):
	# The trigger was running before anyone listened: CamA saw trigger 5 first,
	# the RatCam trigger 31, CamB trigger 417. Trigger 1 becomes CamA's first.
	a = triggered_camera(tmp_path, "CamA", 5, 900)
	# Two thirds of a period from trigger to arrival: rounding would put it a trigger late
	b = triggered_camera(tmp_path, "CamB", 417, 900, lag_ms=11, seed=3)
	eye = ratcam(tmp_path, "Eye", 31, 900, duration_s=14.5)
	summary, _ = run(tmp_path)

	starts = {name: s["start_trigger"] for name, s in summary["cameras"].items()}
	assert starts == {"CamA": 1, "CamB": 413, "Eye": 27}
	for name, truth in (("CamA", a), ("CamB", b)):
		assert {int(r["frame"]): int(r["trigger"]) for r in aligned(tmp_path, name)} == \
			{n: k - 4 for n, k in truth.items()}

	rows = aligned(tmp_path, "Eye")
	got = np.array([float(r["trigger"]) for r in rows])
	want = np.array([eye[int(r["frame"])] - 4 for r in rows])
	assert np.max(np.abs(got - want)) < 1e-3
	# Frames before the RatCam heard its first pulse still get a place, flagged
	early = [r for r in rows if r["between_pulses"] == "0"]
	assert early and all(float(r["trigger"]) < 27 for r in early)


def test_a_short_last_window_does_not_tilt_the_clock():
	# 1151 pulses: the last window of WINDOW arrivals has one, and it waited
	# 95 ms behind a frame on USB
	dev = 123.4 + np.arange(1151) * T_TRUE
	host = HOST0 + (dev - 123.4) * 1e9 + 0.3e6
	host[-1] += 95e6
	assert align.ClockMap(dev, host)(dev[0]) == pytest.approx(HOST0 + 0.3e6, abs=1e3) # within 1 us


def test_without_arrival_times_starts_are_assumed(tmp_path):
	# Recordings from before campy saved hosttimes.npy
	triggered_camera(tmp_path, "CamA", 1, 300, host=False)
	triggered_camera(tmp_path, "CamB", 1, 300, missed={50}, host=False)
	summary, text = run(tmp_path)
	assert summary["starts_from"] is None
	assert summary["cameras"]["CamB"]["start_from"] == "assumed"
	assert summary["cameras"]["CamB"]["missed_by_camera"] == 1
	assert "assumed: no arrival times" in text


def test_a_random_sync_train_is_not_a_trigger(tmp_path):
	rng = np.random.default_rng(4)
	times = np.cumsum(rng.uniform(0.4, 1.0, 20))
	ratcam(tmp_path, "Eye", 0, 0, pulse_times=list(times))
	summary, text = run(tmp_path)
	assert summary["cameras"]["Eye"]["aligned"] is False
	assert "not periodic" in text and "No camera could be put on a trigger timeline" in text
	assert "Trigger period" not in text
	assert not (tmp_path / "Eye" / "aligned.csv").exists()
	assert align.Main([str(tmp_path)]) == 1 # nothing aligned


def test_triggered_cameras_must_share_a_rate(tmp_path):
	triggered_camera(tmp_path, "CamA", 1, 100)
	triggered_camera(tmp_path, "CamB", 1, 100, frame_rate=30)
	with pytest.raises(align.AlignError, match="different frame rates"):
		run(tmp_path)


def test_command_line(tmp_path, capsys):
	triggered_camera(tmp_path, "CamA", 1, 100)
	assert align.Main([str(tmp_path)]) == 0
	assert json.loads((tmp_path / "alignment.json").read_text())["cameras"]["CamA"]["aligned"]
	assert "CamA" in capsys.readouterr().out
	assert align.Main([str(tmp_path / "CamA")]) == 1 # not a recording folder
	assert "no camera folders" in capsys.readouterr().err


# ------------------------------------------------------------------ trigger.json, campy-box's cameras.json

def trigger_record(root, ready, started=True):
	# What campy writes when it starts the trigger itself (trigger.SaveStart)
	(root / "trigger.json").write_text(json.dumps({"triggerStarted": started, "startedBy": "campy",
		"readyBeforeTrigger": sorted(ready) if started else [], "notReady": {}, "startedHostNs": HOST0 - 2_000_000}))


BOX_CAMERAS = "box/campy-box.cameras.json"


def box_record(root, ready, said=True):
	"""
	What a recording with triggerController: box holds: campy-acquire started no trigger (trigger.json external),
	and campy-box started the operant box's board's camera pulses once every camera was waiting, and said which
	(box.Runner.StartCameras). ready None: campy-box did not wait for the cameras. said False: a campy-box from before
	it said which.
	"""
	(root / "trigger.json").write_text(json.dumps({"triggerStarted": False, "startedBy": "external",
		"readyBeforeTrigger": [], "notReady": {}, "startedHostNs": None}))
	(root / "box").mkdir(exist_ok=True)
	record = {"board": "campy_outputs", "fps": 60.0, "period_us": 16666, "frames": 0, "pins": [12, 13],
		"t0_board_us": 4_000_000, "t0_host_ns": HOST0 - 8_333_000,
		"rises": "frame k (from 0) at t0 + k * period_us + period_us // 2", "sync": None}
	if said:
		record["ready_before_pulses"] = sorted(ready) if ready is not None else None
	(root / BOX_CAMERAS).write_text(json.dumps(record))


@pytest.fixture(params=["trigger.json", "campy-box"])
def start_record(request):
	# Which cameras were grabbing before the trigger's first pulse: as campy says it when it starts the trigger itself,
	# and as campy-box does when the operant box's board makes the camera pulses
	return trigger_record if request.param == "trigger.json" else box_record


def test_ready_cameras_start_at_one_where_arrival_times_would_round_wrong(tmp_path, start_record):
	# Both cameras saw trigger 1, but CamB's frames take 9 ms (0.54 periods) longer to arrive
	a = triggered_camera(tmp_path, "CamA", 1, 300, lag_ms=6)
	b = triggered_camera(tmp_path, "CamB", 1, 300, lag_ms=15, seed=5)
	eye = ratcam(tmp_path, "Eye", 1, 300, duration_s=4.9)

	# Arrival times alone put CamB a trigger late, and are sure of it: against the RatCam's
	# pulses, 0.9 periods from pulse to arrival looks like a frame of the next trigger
	summary, _ = run(tmp_path)
	assert summary["cameras"]["CamB"]["start_trigger"] == 2

	start_record(tmp_path, {"CamA", "CamB", "Eye"})
	summary, text = run(tmp_path)
	assert summary["ready_before_trigger"] == ["CamA", "CamB", "Eye"]
	assert summary["ready_before_trigger_from"] == ("trigger.json" if start_record is trigger_record else BOX_CAMERAS)
	for name in ("CamA", "CamB", "Eye"):
		s = summary["cameras"][name]
		assert (s["start_trigger"], s["start_from"], s["start_unsure"]) == (1, "ready before the trigger", False)
	for name, truth in (("CamA", a), ("CamB", b)):
		assert {int(r["frame"]): int(r["trigger"]) for r in aligned(tmp_path, name)} == truth
	rows = aligned(tmp_path, "Eye")
	assert max(abs(float(r["trigger"]) - eye[int(r["frame"])]) for r in rows) < 1e-3
	assert "Trigger 1 is the trigger's first pulse: {} started it".format("campy" if start_record is trigger_record
		else "campy-box (the operant box's board)") in text
	assert "grabbing before the trigger started" in text and "off by one" not in text


def test_a_ready_camera_that_clearly_missed_its_first_triggers(tmp_path, start_record):
	triggered_camera(tmp_path, "CamA", 1, 300)
	b = triggered_camera(tmp_path, "CamB", 3, 300, seed=6) # its first frame is trigger 3
	start_record(tmp_path, {"CamA", "CamB"})
	summary, text = run(tmp_path)
	s = summary["cameras"]["CamB"]
	assert (s["start_trigger"], s["start_from"]) == (3, "arrival times")
	assert {int(r["frame"]): int(r["trigger"]) for r in aligned(tmp_path, "CamB")} == b
	assert "it missed its first 2" in text


def test_a_camera_that_was_not_ready_is_placed_by_arrival_times(tmp_path, start_record):
	triggered_camera(tmp_path, "CamA", 1, 300)
	triggered_camera(tmp_path, "CamB", 40, 300, seed=7) # opened late: campy started without it
	start_record(tmp_path, {"CamA"})
	summary, _ = run(tmp_path)
	assert summary["cameras"]["CamA"]["start_from"] == "ready before the trigger"
	assert (summary["cameras"]["CamB"]["start_trigger"], summary["cameras"]["CamB"]["start_from"]) == \
		(40, "arrival times")


def test_ready_cameras_without_arrival_times(tmp_path, start_record):
	triggered_camera(tmp_path, "CamA", 1, 300, host=False)
	triggered_camera(tmp_path, "CamB", 1, 300, host=False)
	start_record(tmp_path, {"CamA", "CamB"})
	summary, text = run(tmp_path)
	assert summary["cameras"]["CamB"]["start_from"] == "ready before the trigger"
	assert "assumed" not in text


def test_a_trigger_campy_did_not_start_changes_nothing(tmp_path):
	triggered_camera(tmp_path, "CamA", 1, 300)
	triggered_camera(tmp_path, "CamB", 1, 300, seed=8)
	trigger_record(tmp_path, {"CamA", "CamB"}, started=False) # an external trigger
	summary, _ = run(tmp_path)
	assert summary["ready_before_trigger"] is None and summary["ready_before_trigger_from"] is None
	assert summary["cameras"]["CamB"]["start_from"] == "arrival times"


@pytest.mark.parametrize("record", ["none", "no file", "did not wait", "did not say", "unreadable"])
def test_a_box_recording_without_campy_box_s_list_is_placed_by_arrival_times(tmp_path, record):
	# triggerController: box, but nothing says which cameras were waiting for the board's pulses: no trigger.json
	# either; trigger.json external and no box/campy-box.cameras.json (campy-box ended before it started them);
	# campy-box started them without waiting for the cameras (no --cameras-when-ready); a cameras.json from a
	# campy-box that did not say which were waiting; a cameras.json cut short. As before: from arrival times
	triggered_camera(tmp_path, "CamA", 1, 300)
	b = triggered_camera(tmp_path, "CamB", 3, 300, seed=6) # its first frame is trigger 3
	if record == "no file":
		box_record(tmp_path, {"CamA", "CamB"})
		(tmp_path / BOX_CAMERAS).unlink()
	elif record == "did not wait":
		box_record(tmp_path, None)
	elif record == "did not say":
		box_record(tmp_path, {"CamA", "CamB"}, said=False)
	elif record == "unreadable":
		box_record(tmp_path, {"CamA", "CamB"})
		(tmp_path / BOX_CAMERAS).write_text('{"board": "campy_outputs", "ready_before_pul')
	assert align.ReadStart(str(tmp_path)) == (None, None)
	summary, text = run(tmp_path)
	assert summary["ready_before_trigger"] is None and summary["ready_before_trigger_from"] is None
	s = summary["cameras"]["CamB"]
	assert (s["start_trigger"], s["start_from"]) == (3, "arrival times")
	assert {int(r["frame"]): int(r["trigger"]) for r in aligned(tmp_path, "CamB")} == b
	assert "Trigger 1 is the first trigger any camera recorded, by arrival times" in text


def test_campy_box_s_list_where_arrival_times_would_round_wrong(tmp_path):
	# A box recording (triggerController: box) of two FLIR cameras and a RatCam, all waiting before the board's first
	# pulse: CamB's frames take 0.54 of a period longer to arrive, and arrival times alone put it a trigger late.
	# campy-box's list starts all three at trigger 1, where they were
	a = triggered_camera(tmp_path, "CamA", 1, 300, lag_ms=6)
	b = triggered_camera(tmp_path, "CamB", 1, 300, lag_ms=15, seed=5)
	ratcam(tmp_path, "Eye", 1, 300, duration_s=4.9)
	box_record(tmp_path, {"CamA", "CamB", "Eye"}, said=False) # a campy-box from before it said
	summary, _ = run(tmp_path)
	assert summary["cameras"]["CamB"]["start_trigger"] == 2
	box_record(tmp_path, {"CamA", "CamB", "Eye"})
	assert align.ReadStart(str(tmp_path)) == ({"CamA", "CamB", "Eye"}, BOX_CAMERAS)
	summary, text = run(tmp_path)
	assert [s["start_trigger"] for s in summary["cameras"].values()] == [1, 1, 1]
	for name, truth in (("CamA", a), ("CamB", b)):
		assert {int(r["frame"]): int(r["trigger"]) for r in aligned(tmp_path, name)} == truth
	with open(tmp_path / "alignment.json") as f:
		written = json.load(f)
	assert (written["ready_before_trigger"], written["ready_before_trigger_from"]) == (["CamA", "CamB", "Eye"],
		BOX_CAMERAS)


def test_campy_started_trigger_comes_before_a_box_list(tmp_path):
	# Both files (a config the checks refuse: campy starts no trigger with triggerController: box): trigger.json's
	# own start is the one campy-align takes
	triggered_camera(tmp_path, "CamA", 1, 300)
	triggered_camera(tmp_path, "CamB", 1, 300, seed=8)
	box_record(tmp_path, {"CamB"})
	trigger_record(tmp_path, {"CamA", "CamB"})
	assert align.ReadStart(str(tmp_path)) == ({"CamA", "CamB"}, "trigger.json")


@pytest.mark.parametrize("lag_ms, unsure", [(3, False), (9, False), (13, True)])
def test_a_ratcam_that_was_not_ready_against_ready_triggered_cameras(tmp_path, start_record, lag_ms, unsure):
	# The triggered cameras' frames arrive lag_ms after their trigger (0.18, 0.54
	# and 0.78 of a period at 60 Hz), its pulses 0.3 ms after. Rounded to
	# nearest, the RatCam came out a trigger early from 0.5 of a period on, and
	# from 0.7 on was sure of it
	a = triggered_camera(tmp_path, "CamA", 1, 1200, lag_ms=lag_ms)
	triggered_camera(tmp_path, "CamB", 1, 1200, lag_ms=lag_ms, seed=3)
	eye = ratcam(tmp_path, "Eye", 50, 1199, start_s=trigger_s(50) + 0.003, duration_s=15)
	start_record(tmp_path, {"CamA", "CamB"})
	summary, text = run(tmp_path)

	s = summary["cameras"]["Eye"]
	assert (s["start_trigger"], s["start_from"], s["start_unsure"]) == (50, "arrival times", unsure)
	rows = aligned(tmp_path, "Eye")
	assert max(abs(float(r["trigger"]) - eye[int(r["frame"])]) for r in rows) < 1e-3
	assert {int(r["frame"]): int(r["trigger"]) for r in aligned(tmp_path, "CamA")} == a
	# What placed it: the reference's frames, this long after the RatCam's pulses
	ref = summary["cameras"][summary["starts_from"]]
	assert ref["frame_lag_after_pulse_ms"] == pytest.approx(lag_ms - 0.3, abs=0.2)
	assert ("off by one" in text) == unsure


def test_placements_the_rounding_already_got_right(tmp_path, start_record):
	# A ready RatCam places the triggered cameras that were not, rounding down
	# (CamC's frames take 0.78 of a period: could be off by one); between
	# triggered cameras, to nearest. Both as before
	with_ratcam, triggered = tmp_path / "with_ratcam", tmp_path / "triggered"
	with_ratcam.mkdir()
	triggered.mkdir()
	triggered_camera(with_ratcam, "CamA", 20, 900, lag_ms=3)
	b = triggered_camera(with_ratcam, "CamB", 300, 900, lag_ms=9, seed=9)
	c = triggered_camera(with_ratcam, "CamC", 41, 900, lag_ms=13, seed=10)
	ratcam(with_ratcam, "Eye", 1, 900, duration_s=14.5)
	start_record(with_ratcam, {"Eye"})
	summary, _ = run(with_ratcam)
	got = {name: (s["start_trigger"], s["start_unsure"]) for name, s in summary["cameras"].items()}
	assert got == {"CamA": (20, False), "CamB": (300, False), "CamC": (41, True), "Eye": (1, False)}
	for name, truth in (("CamB", b), ("CamC", c)):
		assert {int(r["frame"]): int(r["trigger"]) for r in aligned(with_ratcam, name)} == truth

	triggered_camera(triggered, "CamA", 1, 900, lag_ms=9, seed=11)
	b = triggered_camera(triggered, "CamB", 300, 900, lag_ms=9, seed=9)
	start_record(triggered, {"CamA"})
	summary, _ = run(triggered)
	s = summary["cameras"]["CamB"]
	assert (s["start_trigger"], s["start_from"], s["start_unsure"]) == (300, "arrival times", False)
	assert {int(r["frame"]): int(r["trigger"]) for r in aligned(triggered, "CamB")} == b


def test_a_trigger_pause_is_told_apart_from_a_camera_missing_pulses(tmp_path):
	pause = set(range(300, 368)) # 68 pulses no camera got a frame for
	a = triggered_camera(tmp_path, "CamA", 1, 900, missed=pause | {500}, dropped={600, 601})
	b = triggered_camera(tmp_path, "CamB", 1, 900, missed=pause, ppm=-40, lag_ms=7, seed=2)
	c = triggered_camera(tmp_path, "CamC", 1, 900, missed=pause | {350, 700}, seed=3) # 350: inside the pause anyway
	summary, text = run(tmp_path)
	for name, truth in (("CamA", a), ("CamB", b), ("CamC", c)):
		assert {int(r["frame"]): int(r["trigger"]) for r in aligned(tmp_path, name)} == truth
	(p,) = summary["trigger_pauses"]
	assert (p["first_trigger"], p["triggers"]) == (300, 68)
	assert p["seconds"] == pytest.approx(68 * summary["trigger_period_s"])
	assert p["at_s"] == pytest.approx(299 * summary["trigger_period_s"])
	got = {n: (s["triggers_without_frame"], s["dropped_by_campy"], s["in_trigger_pauses"], s["missed_by_camera"])
		for n, s in summary["cameras"].items()}
	assert got == {"CamA": (71, 2, 68, 1), "CamB": (68, 0, 68, 0), "CamC": (69, 0, 68, 1)}
	assert "The trigger paused 1 time, 68 triggers (1.13 s) in all, with no frame in any camera: 68 triggers " \
		"(1.13 s) from trigger 300 (4.98 s in)." in text
	assert "71 triggers without a frame (2 dropped by campy, 68 while the trigger paused, 1 missed by the camera)" in text


def test_frames_campy_dropped_in_every_camera_are_no_pause(tmp_path):
	# The encoders fell behind together: the cameras sent those frames, so the trigger did not pause
	for n, name in enumerate(("CamA", "CamB")):
		triggered_camera(tmp_path, name, 1, 600, dropped=set(range(200, 230)), seed=n)
	summary, text = run(tmp_path)
	assert summary["trigger_pauses"] == [] and "paused" not in text
	assert all(s["dropped_by_campy"] == 30 and s["missed_by_camera"] == 0 for s in summary["cameras"].values())


def test_one_camera_can_not_tell_a_pause(tmp_path):
	triggered_camera(tmp_path, "CamA", 1, 600, missed=set(range(300, 368)))
	summary, text = run(tmp_path)
	assert summary["trigger_pauses"] == []
	assert summary["cameras"]["CamA"]["missed_by_camera"] == 68 and "paused" not in text


# ------------------------------------------------------------------ gaps found by mutation testing

def test_a_camera_that_missed_the_trigger_after_its_first_frame(tmp_path):
	# CamA has no frame for trigger 2: its second frame is trigger 3, not 2
	a = triggered_camera(tmp_path, "CamA", 1, 300, missed={2})
	b = triggered_camera(tmp_path, "CamB", 1, 300, seed=2)
	summary, _ = run(tmp_path)
	for name, truth in (("CamA", a), ("CamB", b)):
		assert {int(r["frame"]): int(r["trigger"]) for r in aligned(tmp_path, name)} == truth
	assert summary["cameras"]["CamA"]["missed_by_camera"] == 1


def test_a_ready_camera_one_trigger_late(tmp_path, start_record):
	triggered_camera(tmp_path, "CamA", 1, 300)
	b = triggered_camera(tmp_path, "CamB", 2, 300, seed=6) # its first frame is trigger 2
	start_record(tmp_path, {"CamA", "CamB"})
	summary, text = run(tmp_path)
	assert summary["cameras"]["CamB"]["start_trigger"] == 2
	assert {int(r["frame"]): int(r["trigger"]) for r in aligned(tmp_path, "CamB")} == b
	assert "it missed its first 1" in text


def real_twins(root, which):
	"""
	Two real cameras of a kind, at 60 Hz on a Dell Pro Tower Plus (28 December 2026), 200 frames each: "same", both exposing for
	2 ms, and "long", CamA for 20 ms, so that it can take only every other pulse. Their first frames came 0.0 ms apart, then
	17.9: the 18 ms more of exposure, where a pulse missed would have made it 34.7.
	"""
	data = np.load(pathlib.Path(__file__).parent / "align_long_exposure.npz")
	for name, camera, us in (("CamA", "Camera6_sideR", 20000 if which == "long" else 2000), ("CamB", "Camera7_sideL", 2000)):
		(root / name).mkdir()
		t = data["{}_{}_t".format(which, camera)]
		np.save(root / name / "frametimes.npy", np.array([np.arange(1, len(t) + 1), t]))
		np.save(root / name / "hosttimes.npy", data["{}_{}_host_ns".format(which, camera)])
		write_meta(root / name, cameraName=name, cameraMake="flir", frameRate=60, cameraTrigger="Line3", exposureTimeInUs=us)


@pytest.mark.parametrize("which, steps", [("same", 1), ("long", 2)])
def test_a_real_camera_with_a_long_exposure_starts_at_the_pulse_it_took(tmp_path, start_record, which, steps):
	real_twins(tmp_path, which)
	start_record(tmp_path, {"CamA", "CamB"})
	summary, text = run(tmp_path)
	for name, step in (("CamA", steps), ("CamB", 1)):
		s = summary["cameras"][name]
		assert (s["start_trigger"], s["start_from"], s["start_unsure"]) == (1, "ready before the trigger", False), (name, s)
		assert [int(r["trigger"]) for r in aligned(tmp_path, name)] == list(range(1, 1 + 200 * step, step))
	assert "it missed its first" not in text
	assert summary["cameras"]["CamA"].get("exposure_over_shortest_ms") == (18.0 if which == "long" else None)


@pytest.mark.parametrize("first, ready", [(1, True), (2, True), (3, True), (1, False), (2, False), (40, False)])
def test_a_long_exposure_hides_no_missed_pulse_and_makes_none(tmp_path, start_record, first, ready):
	# 14 ms more than the others', within a frame at 60 Hz, so it keeps up: its frames come 0.84 periods later. Whether campy saw
	# it ready, or it is placed by arrival times alone, it starts at the pulse it took
	triggered_camera(tmp_path, "CamA", 1, 600, exposureTimeInUs=2000)
	triggered_camera(tmp_path, "CamC", 1, 600, seed=3, exposureTimeInUs=2000)
	b = triggered_camera(tmp_path, "CamB", first, 600, lag_ms=20, seed=6, exposureTimeInUs=16000)
	start_record(tmp_path, {"CamA", "CamB", "CamC"} if ready else {"CamA", "CamC"})
	summary, _ = run(tmp_path)
	s = summary["cameras"]["CamB"]
	assert (s["start_trigger"], s["start_unsure"]) == (first, False)
	assert {int(r["frame"]): int(r["trigger"]) for r in aligned(tmp_path, "CamB")} == b


@pytest.mark.parametrize("backend, start", [("aravis", 1), ("spinnaker", 2)])
def test_an_older_aravis_recording_goes_by_the_exposure_in_the_config(tmp_path, start_record, backend, start):
	# campy 2.14.0 and older wrote no exposureTimeInUs through Aravis, only what the config asked for. Spinnaker always
	# wrote its own: without it, nothing says the exposure was set
	triggered_camera(tmp_path, "CamA", 1, 600, cameraBackend=backend, cameraExposureTimeInUs=2000)
	triggered_camera(tmp_path, "CamB", 1, 600, lag_ms=20, seed=6, cameraBackend=backend, cameraExposureTimeInUs=16000)
	start_record(tmp_path, {"CamA", "CamB"})
	summary, _ = run(tmp_path)
	assert summary["cameras"]["CamB"]["start_trigger"] == start


def test_a_long_exposure_beside_a_ratcam(tmp_path):
	# No camera known to have been ready: the RatCam's pulses place them. What is reported of how long its frames take after
	# their pulse is still all of it, the exposure with it
	a = triggered_camera(tmp_path, "CamA", 1, 600, lag_ms=6, exposureTimeInUs=2000)
	b = triggered_camera(tmp_path, "CamB", 1, 600, lag_ms=20, seed=6, exposureTimeInUs=16000)
	ratcam(tmp_path, "Eye", 1, 600)
	summary, _ = run(tmp_path)
	for name, truth, lag_ms in (("CamA", a, 6), ("CamB", b, 20)):
		s = summary["cameras"][name]
		assert (s["start_trigger"], s["start_unsure"]) == (1, False), (name, s)
		assert {int(r["frame"]): int(r["trigger"]) for r in aligned(tmp_path, name)} == truth
		assert s["frame_lag_after_pulse_ms"] == pytest.approx(lag_ms - 0.3, abs=0.3)


@pytest.mark.parametrize("exposures", [(2000, 2000), (20000, 20000), (None, 20000), ("nan", 20000), ("-5", 20000), ("1e999", 20000),
	("auto", 20000)])
def test_arrival_times_stay_as_they_are_without_two_exposures_that_differ(tmp_path, exposures):
	for name, us in zip(("CamA", "CamB"), exposures):
		triggered_camera(tmp_path, name, 1, 100, **({} if us is None else {"exposureTimeInUs": us}))
	for c in align.LoadRecording(str(tmp_path)):
		assert "over_ns" not in c
		assert (c["host_ns"] == np.load(tmp_path / c["name"] / "hosttimes.npy")).all()


@pytest.mark.parametrize("other", [dict(cameraMake="emu"), dict(cameraTrigger="None")])
def test_only_a_triggered_flir_camera_s_exposure_counts(tmp_path, other):
	# An emulated camera exposes nothing, whatever its config says, and a free-running one has no pulse to come after
	triggered_camera(tmp_path, "CamA", 1, 100, exposureTimeInUs=20000)
	triggered_camera(tmp_path, "CamB", 1, 100, exposureTimeInUs=2000, **other)
	assert not any("over_ns" in c for c in align.LoadRecording(str(tmp_path)))


def test_ratcam_frames_after_its_last_pulse(tmp_path):
	# The trigger stopped (or the SYNC wire came loose) before the RatCam's last frames: they are placed on past the
	# last pulse at its own period, flagged
	triggered_camera(tmp_path, "CamA", 1, 600)
	eye = ratcam(tmp_path, "Eye", 1, 450)
	run(tmp_path)
	rows = aligned(tmp_path, "Eye")
	late = [r for r in rows if r["between_pulses"] == "0" and float(r["trigger"]) > 400]
	assert len(late) > 20
	got = np.array([float(r["trigger"]) for r in late])
	want = np.array([eye[int(r["frame"])] for r in late])
	assert np.max(np.abs(got - want)) < 1e-2 and np.all(np.diff(got) > 0)


def test_gaps_that_share_one_trigger_are_a_pause(tmp_path):
	# CamA has no frames for 100-105, CamB none for 105-110: neither has trigger 105, so the trigger paused there
	triggered_camera(tmp_path, "CamA", 1, 600, missed=set(range(100, 106)))
	triggered_camera(tmp_path, "CamB", 1, 600, missed=set(range(105, 111)), seed=2)
	summary, _ = run(tmp_path)
	assert [(p["first_trigger"], p["triggers"]) for p in summary["trigger_pauses"]] == [(105, 1)]
	assert summary["cameras"]["CamA"]["missed_by_camera"] == 5 and summary["cameras"]["CamB"]["missed_by_camera"] == 5


def test_a_ratcam_with_one_late_pulse_still_aligns(tmp_path):
	# One SYNC pulse timestamped 40% of a period late (two irregular steps of 449): still the trigger
	triggered_camera(tmp_path, "CamA", 1, 600)
	times = [trigger_s(k) for k in range(1, 451)]
	times[200] += 0.4 * T_TRUE
	ratcam(tmp_path, "Eye", 1, 450, pulse_times=times)
	summary, _ = run(tmp_path)
	assert summary["cameras"]["Eye"]["aligned"]


def test_two_frames_with_one_timestamp_are_irregular(tmp_path):
	triggered_camera(tmp_path, "CamA", 1, 300)
	ft = np.load(tmp_path / "CamA" / "frametimes.npy")
	ft[1, 50] = ft[1, 49]
	np.save(tmp_path / "CamA" / "frametimes.npy", ft)
	summary, _ = run(tmp_path)
	assert "1 steps between frames are not a whole number of trigger periods" in summary["cameras"]["CamA"]["warnings"]


def test_frames_lost_in_a_stopped_ffmpeg_take_their_arrival_times_with_them(tmp_path):
	# A recording cut short after an ffmpeg restart: frametimes.npy and hosttimes.npy still have rows for frames
	# 100-160, which segments.csv names as lost. Both lose those rows, so every later frame keeps its own arrival.
	from campy import segments
	a = triggered_camera(tmp_path, "CamA", 1, 600)
	b = triggered_camera(tmp_path, "CamB", 4, 600, seed=2)
	segments.Write(str(tmp_path / "CamB"), [
		dict(file="0.mp4", first_frame=1, last_frame=160, frames=99, lost=61, lost_frames="100-160", ended="ffmpeg stopped"),
		dict(file="0.part2.mp4", first_frame=161, last_frame=None, frames=None, lost=None, lost_frames="", ended="")])
	summary, _ = run(tmp_path)
	s = summary["cameras"]["CamB"]
	assert not any("more arrival times" in w for w in s["warnings"])
	assert (s["start_trigger"], s["start_unsure"]) == (4, False)
	truth = {n: k for n, k in b.items() if not 100 <= n <= 160}
	assert {int(r["frame"]): int(r["trigger"]) for r in aligned(tmp_path, "CamB")} == truth
	assert len(aligned(tmp_path, "CamA")) == len(a)


@pytest.mark.parametrize("short", [60, 120])
def test_lost_frames_in_a_recording_killed_before_its_last_arrival_times(tmp_path, short):
	# Killed after an ffmpeg restart, between writing a batch to frametimes.npy and to hosttimes.npy: both still
	# have rows for the lost frames 100-160, and hosttimes.npy is a batch short. The rows it has still lose the lost
	# frames', so every later frame keeps its own arrival time.
	from campy import segments
	a = triggered_camera(tmp_path, "CamA", 1, 600)
	b = triggered_camera(tmp_path, "CamB", 4, 600, seed=2)
	host = np.load(tmp_path / "CamB" / "hosttimes.npy")
	np.save(tmp_path / "CamB" / "hosttimes.npy", host[:-short])
	segments.Write(str(tmp_path / "CamB"), [
		dict(file="0.mp4", first_frame=1, last_frame=160, frames=99, lost=61, lost_frames="100-160", ended="ffmpeg stopped"),
		dict(file="0.part2.mp4", first_frame=161, last_frame=None, frames=None, lost=None, lost_frames="", ended="")])
	kept = [n for n in sorted(b) if not 100 <= n <= 160]
	summary, _ = run(tmp_path)
	s = summary["cameras"]["CamB"]
	assert not any("more arrival times" in w for w in s["warnings"])
	assert any("arrival times for {} of its {} frames".format(len(b) - short - 61, len(kept)) in w
		for w in s["warnings"])
	assert (s["start_trigger"], s["start_unsure"]) == (4, False)
	assert {int(r["frame"]): int(r["trigger"]) for r in aligned(tmp_path, "CamB")} == {n: b[n] for n in kept}
	assert len(aligned(tmp_path, "CamA")) == len(a)
	# Each frame LoadCamera keeps has its own row of hosttimes.npy
	cam = align.LoadCamera(str(tmp_path / "CamB"))
	assert cam["frame"].tolist() == kept
	rows = [i for i, n in enumerate(sorted(b)) if not 100 <= n <= 160]
	assert np.array_equal(cam["host_ns"], host[rows[:len(cam["host_ns"])]])


def test_an_exposure_of_up_to_a_minute_is_a_cameras_own():
	# A long one most of all: unknown, its frames aren't taken to come that much later, and it is put one trigger late
	said = lambda us, **more: align.ExposureUs(dict({"cameraMake": "flir", "exposureTimeInUs": us}, **more))
	assert said("80000") == 80000.0 and said("2000") == 2000.0
	assert said("0") is None and said("nan") is None and said("60000000") is None and said("80000", cameraMake="basler") is None
