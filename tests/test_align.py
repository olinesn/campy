"""campy-align, on made-up recordings whose true trigger for every frame is known."""

import csv
import json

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
		host=True, frame_rate=60, seed=0):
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
	write_meta(folder, cameraName=name, cameraMake="flir", frameRate=frame_rate, cameraTrigger="Line0")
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


# ------------------------------------------------------------------ a camera slower than the trigger

def own_rate_camera(root, name, fps, seconds=10.0, jitter_s=0.0, frame_rate=60, seed=5):
	# A camera with cameraTrigger set whose frames come at a rate of its own; or, with jitter_s, on the trigger's beat
	# with timestamps that far off it at random
	rng = np.random.default_rng(seed)
	folder = root / name
	folder.mkdir()
	true = np.arange(int(seconds * fps)) / fps
	t = np.sort(true + rng.uniform(-jitter_s, jitter_s, len(true)))
	np.save(folder / "frametimes.npy", np.array([np.arange(1, len(t) + 1), t - t[0]]))
	np.save(folder / "hosttimes.npy", (HOST0 + true * 1e9 + 6e6).astype(np.int64))
	write_meta(folder, cameraName=name, cameraMake="flir", frameRate=frame_rate, cameraTrigger="Line0")


@pytest.mark.parametrize("fps", [40.6, 54.0, 59.0])
def test_a_camera_at_a_rate_of_its_own_is_not_aligned(tmp_path, fps):
	# At 54 of 60 fps its steps are regular, of a period of its own: no warning at all, and each frame on a pulse
	# further from its own
	triggered_camera(tmp_path, "CamA", 1, 600)
	own_rate_camera(tmp_path, "CamB", fps)
	triggered_camera(tmp_path, "CamC", 1, 600, seed=3)
	summary, text = run(tmp_path)
	b = summary["cameras"]["CamB"]
	assert b["aligned"] is False and b["frames_per_s"] == pytest.approx(fps, abs=0.01)
	assert b["warnings"][-1].startswith("ran at {:.2f} frames/s, and the trigger at 59.99: ".format(fps))
	assert not (tmp_path / "CamB" / "aligned.csv").exists() and "CamB  flir    not aligned" in text
	assert summary["cameras"]["CamA"]["aligned"] and summary["cameras"]["CamC"]["aligned"]
	assert summary["trigger_period_s"] == pytest.approx(T_TRUE, rel=1e-4)


def test_the_slow_one_of_two_cameras_is_the_one_not_aligned(tmp_path):
	own_rate_camera(tmp_path, "CamA", 50)
	triggered_camera(tmp_path, "CamB", 1, 600)
	summary, _ = run(tmp_path)
	assert [summary["cameras"][n]["aligned"] for n in ("CamA", "CamB")] == [False, True]
	assert summary["trigger_period_s"] == pytest.approx(T_TRUE, rel=1e-4) # not the two cameras' average


def test_a_slow_camera_beside_a_ratcam_that_has_the_pulses(tmp_path):
	own_rate_camera(tmp_path, "CamA", 50)
	ratcam(tmp_path, "Eye", 1, 600)
	summary, _ = run(tmp_path)
	assert [summary["cameras"][n]["aligned"] for n in ("CamA", "Eye")] == [False, True]


def test_a_camera_that_takes_every_other_pulse_is_on_the_trigger(tmp_path):
	# Slower, but each of its frames is of a pulse: aligned, and the pulses it missed counted
	triggered_camera(tmp_path, "CamA", 1, 600)
	half = triggered_camera(tmp_path, "CamB", 1, 600, missed=set(range(2, 601, 2)))
	summary, _ = run(tmp_path)
	b = summary["cameras"]["CamB"]
	assert b["aligned"] and b["missed_by_camera"] == 299 and b["warnings"] == []
	assert {int(r["frame"]): int(r["trigger"]) for r in aligned(tmp_path, "CamB")} == half


def test_unsteady_timestamps_on_the_trigger_are_still_aligned(tmp_path):
	# Steps far from whole periods, but a frame for each pulse: its rate is the trigger's
	triggered_camera(tmp_path, "CamA", 1, 600)
	own_rate_camera(tmp_path, "CamB", 1 / T_TRUE, jitter_s=0.35 * T_TRUE)
	summary, _ = run(tmp_path)
	b = summary["cameras"]["CamB"]
	assert b["aligned"] and any("not a whole number of trigger periods" in w for w in b["warnings"])


def test_an_earlier_aligned_csv_of_a_slow_camera_goes(tmp_path):
	# campy-align run before it told such a camera apart: what reads the triggers goes by this file
	triggered_camera(tmp_path, "CamA", 1, 600)
	own_rate_camera(tmp_path, "CamB", 40.6)
	(tmp_path / "CamB" / "aligned.csv").write_text("frame,trigger,t_s\n1,1,0.0\n")
	summary, text = run(tmp_path)
	assert not (tmp_path / "CamB" / "aligned.csv").exists()
	assert summary["cameras"]["CamB"]["warnings"][-1] == "the aligned.csv an earlier campy-align wrote for it is removed"
	assert "the aligned.csv an earlier campy-align wrote for it is removed" in text


# Found missing by mutation testing (27 December 2026)

def test_a_camera_faster_than_the_trigger_is_not_aligned(tmp_path):
	# Its trigger mode didn't take, say, and it free-runs
	triggered_camera(tmp_path, "CamA", 1, 600)
	own_rate_camera(tmp_path, "CamB", 66)
	triggered_camera(tmp_path, "CamC", 1, 600, seed=3)
	summary, _ = run(tmp_path)
	b = summary["cameras"]["CamB"]
	assert b["aligned"] is False and b["frames_per_s"] == pytest.approx(66, abs=0.01)
	assert not (tmp_path / "CamB" / "aligned.csv").exists()
	assert summary["cameras"]["CamA"]["aligned"] and summary["cameras"]["CamC"]["aligned"]


def test_a_ratcam_with_a_poor_clock_stays_on_the_timeline(tmp_path):
	# 1.5 % off: its pulses and its frames are on the same clock, so it doesn't matter to either
	triggered_camera(tmp_path, "CamA", 1, 600)
	triggered_camera(tmp_path, "CamB", 1, 600, seed=3)
	eye = ratcam(tmp_path, "Eye", 1, 600, ppm=15000.0)
	summary, _ = run(tmp_path)
	assert all(c["aligned"] for c in summary["cameras"].values())
	rows = aligned(tmp_path, "Eye")
	assert max(abs(float(r["trigger"]) - eye[int(r["frame"])]) for r in rows) < 1e-3


def test_a_slow_cameras_rate_leaves_out_the_triggers_pause(tmp_path):
	# 3 s without a trigger in 10: at 40.6 frames a second while it ran, not 28.4 over it all
	triggered_camera(tmp_path, "CamA", 1, 600, missed=set(range(200, 380)))
	triggered_camera(tmp_path, "CamC", 1, 600, missed=set(range(200, 380)), seed=3)
	own_rate_camera(tmp_path, "CamB", 40.6)
	path = tmp_path / "CamB" / "frametimes.npy"
	t = np.load(path)[1]
	t = t[(t < 3.3) | (t > 6.3)]
	np.save(path, np.array([np.arange(1, len(t) + 1), t]))
	np.save(tmp_path / "CamB" / "hosttimes.npy", (HOST0 + t * 1e9 + 6e6).astype(np.int64))
	summary, _ = run(tmp_path)
	b = summary["cameras"]["CamB"]
	assert b["aligned"] is False and b["frames_per_s"] == pytest.approx(40.6, abs=0.01)
	assert [p["triggers"] for p in summary["trigger_pauses"]] == [180]


def spell_camera(root, name, spells, seconds=300.0, fps=40.0, jitter_s=5e-6):
	# A camera on the trigger that ran at a rate of its own for a while: spells [(from s, to s, frames a second)]
	rng = np.random.default_rng(7)
	folder = root / name
	folder.mkdir()
	t, out = 0.0, []
	while t < seconds:
		out.append(t)
		own = next((1 / rate for a, b, rate in spells if a <= t < b), 0.0)
		t = max(t + own, (np.floor(t * fps + 1e-6) + 1) / fps) # the next pulse, or when it is done
	t = np.array(out)
	np.save(folder / "frametimes.npy", np.array([np.arange(1, len(t) + 1), t + rng.uniform(-jitter_s, jitter_s, len(t))]))
	np.save(folder / "hosttimes.npy", (HOST0 + t * 1e9 + 6e6).astype(np.int64))
	write_meta(folder, cameraName=name, cameraMake="flir", frameRate=fps, cameraTrigger="Line0")
	return len(t)


@pytest.mark.parametrize("rate,lost,seconds", [(27.1, 64, 5), (26.6667, 66, 5), (27.1, 258, 20), (26.6667, 1333, 100)])
def test_a_camera_slow_for_a_while_is_not_aligned(tmp_path, rate, lost, seconds):
	# 5 s of 5 minutes: under 1 % of its pulses, but every frame after is some 65 pulses from its own
	frames = spell_camera(tmp_path, "CamA", [])
	assert abs(frames - spell_camera(tmp_path, "CamB", [(100, 100 + seconds, rate)]) - lost) <= 2
	spell_camera(tmp_path, "CamC", [])
	summary, text = run(tmp_path)
	b = summary["cameras"]["CamB"]
	assert b["aligned"] is False and b["frames_per_s"] == pytest.approx(rate, abs=0.05)
	n = int(b["warnings"][-1].split(" frames/s for about ")[1].split(" of its ")[0])
	assert n == pytest.approx(rate * seconds, rel=0.02, abs=16)
	assert int(b["warnings"][-1].split(" from frame ")[1].split(" on,")[0]) == pytest.approx(4000, abs=8)
	assert "and the trigger at 40.00: " in b["warnings"][-1]
	assert summary["cameras"]["CamA"]["aligned"] and summary["cameras"]["CamC"]["aligned"]


@pytest.mark.parametrize("seconds", [5, 30])
def test_a_trigger_that_changed_its_rate_takes_no_camera_off(tmp_path, seconds):
	# Every camera has the same steps that are no whole periods: the trigger's own, not a camera's
	for name in ("CamA", "CamB"):
		spell_camera(tmp_path, name, [(100, 100 + seconds, 27.1)])
	summary, _ = run(tmp_path)
	assert [c["aligned"] for c in summary["cameras"].values()] == [True, True]


def test_slow_cameras_that_agree_do_not_outvote_a_good_one(tmp_path):
	# Two on one USB hub at 40.6 frames a second, and one on the 60 Hz trigger that campy set
	own_rate_camera(tmp_path, "CamA", 40.6)
	own_rate_camera(tmp_path, "CamB", 40.6, seed=6)
	triggered_camera(tmp_path, "CamC", 1, 600)
	summary, _ = run(tmp_path)
	assert [summary["cameras"][n]["aligned"] for n in ("CamA", "CamB", "CamC")] == [False, False, True]


def test_slow_cameras_whose_counts_come_near_the_triggers_rate_do_not_outvote_a_good_one(tmp_path):
	# Steps of 1.9 and 1.94 pulses are counted as 2: 63 and 62 pulses a second, near enough to each other to agree
	own_rate_camera(tmp_path, "CamA", 60 / 1.9)
	own_rate_camera(tmp_path, "CamB", 60 / 1.94, seed=6)
	triggered_camera(tmp_path, "CamC", 1, 600)
	summary, _ = run(tmp_path)
	assert [summary["cameras"][n]["aligned"] for n in ("CamA", "CamB", "CamC")] == [False, False, True]
	assert summary["trigger_period_s"] == pytest.approx(T_TRUE, rel=1e-4)


@pytest.mark.parametrize("step", [1.97, 2.05])
def test_a_camera_near_every_other_pulse_is_not_aligned(tmp_path, step):
	# It counts 60.9 or 58.5 pulses a second, a rate that the good camera almost keeps to as well
	triggered_camera(tmp_path, "CamA", 1, 600)
	own_rate_camera(tmp_path, "CamB", 60 / step)
	summary, _ = run(tmp_path)
	assert [summary["cameras"][n]["aligned"] for n in ("CamA", "CamB")] == [True, False]


def test_cameras_on_a_trigger_a_little_off_its_rate_outvote_a_slow_one(tmp_path):
	# The trigger board runs 1 % slow (a resonator): the slow camera's count, 60.0, is the nearer to frameRate
	own_rate_camera(tmp_path, "CamA", 59.4)
	own_rate_camera(tmp_path, "CamB", 59.4, seed=6)
	own_rate_camera(tmp_path, "CamC", 30.0)
	summary, _ = run(tmp_path)
	assert [summary["cameras"][n]["aligned"] for n in ("CamA", "CamB", "CamC")] == [True, True, False]


def test_a_frame_rate_set_wrong_takes_no_camera_off(tmp_path):
	# The trigger runs at 40, and frameRate says 60: no camera keeps to a beat of 60, and nothing says which is off
	for seed, name in enumerate(("CamA", "CamB", "CamC")):
		own_rate_camera(tmp_path, name, 40, jitter_s=5e-6, seed=seed)
	summary, _ = run(tmp_path)
	assert [c["aligned"] for c in summary["cameras"].values()] == [True, True, True]
	assert all("frames_per_s" not in c for c in summary["cameras"].values())


def test_two_slow_cameras_that_agree_on_half_the_trigger_do_not_outvote_a_good_one(tmp_path):
	# Both at steps of 1.945 pulses, which look like every other pulse of a trigger at 61.7
	own_rate_camera(tmp_path, "CamA", 60 / 1.945)
	own_rate_camera(tmp_path, "CamB", 60 / 1.945, seed=6)
	triggered_camera(tmp_path, "CamC", 1, 600)
	summary, _ = run(tmp_path)
	assert [summary["cameras"][n]["aligned"] for n in ("CamA", "CamB", "CamC")] == [False, False, True]


def test_pauses_that_are_no_whole_periods_do_not_take_a_good_camera_off(tmp_path):
	# Seven pauses of 40.55 pulses in the first 8 s of frames, each counted as 41, and seven of 40.45 in the next, each
	# counted as 40: CamA and CamB recorded the first half, and CamC the second
	half = np.arange(480) / 60 + np.searchsorted(np.arange(60, 480, 60), np.arange(480), side="right") * 40.55 / 60
	rest = np.arange(480) / 60 + np.searchsorted(np.arange(60, 480, 60), np.arange(480), side="right") * 40.45 / 60
	for name, t in (("CamA", half), ("CamB", half), ("CamC", half[-1] + 1 / 60 + rest)):
		folder = tmp_path / name
		folder.mkdir()
		np.save(folder / "frametimes.npy", np.array([np.arange(1, len(t) + 1), t - t[0]]))
		np.save(folder / "hosttimes.npy", (HOST0 + t * 1e9 + 6e6).astype(np.int64))
		write_meta(folder, cameraName=name, cameraMake="flir", frameRate=60, cameraTrigger="Line0")
	summary, _ = run(tmp_path)
	assert [c["aligned"] for c in summary["cameras"].values()] == [True, True, True]


def test_of_two_cameras_near_the_rate_set_the_nearer_is_on_the_trigger(tmp_path):
	# One free-runs at 61, and one is on the 60 Hz trigger that campy set
	own_rate_camera(tmp_path, "CamA", 61)
	triggered_camera(tmp_path, "CamB", 1, 600)
	summary, _ = run(tmp_path)
	assert [summary["cameras"][n]["aligned"] for n in ("CamA", "CamB")] == [False, True]


def off_trigger(tmp_path, *cameras, frame_rate=60):
	# Which of these cameras are not aligned: (rate, how unsteady) each
	for i, (fps, jitter) in enumerate(cameras):
		own_rate_camera(tmp_path, "Cam{}".format(i), fps, seconds=30, jitter_s=jitter / fps, frame_rate=frame_rate, seed=i)
	return [i for i, c in enumerate(run(tmp_path)[0]["cameras"].values()) if not c["aligned"]]


def test_a_trigger_a_little_fast_beside_a_slow_camera(tmp_path):
	# Two cameras at 60.6 say so; the third, at 59.9, is nearer to the rate set
	assert off_trigger(tmp_path, (60.6, 0), (60.6, 0), (59.9, 0)) == [2]


def test_two_cameras_that_free_run_alike_do_not_take_the_one_on_the_trigger_off(tmp_path):
	assert off_trigger(tmp_path, (66, 0), (66, 0), (60, 0)) == [0, 1]


def test_a_slow_camera_beside_one_with_unsteady_timestamps(tmp_path):
	# Its timestamps are a quarter of a period off, but they keep to a beat of about 60, and nothing keeps to 40.6
	assert off_trigger(tmp_path, (40.6, 0), (60, 0.25)) == [0]


def test_cameras_at_one_and_a_half_pulses_a_step_do_not_say_what_the_trigger_is(tmp_path):
	# Two at 40 of 60, whose steps are rounded to one pulse or two at random: with these seeds both count 60.6 a second, and
	# would seem to agree on a trigger a little faster than there is
	triggered_camera(tmp_path, "CamA", 1, 3600)
	for name, seed in (("CamB", 129), ("CamC", 183)):
		own_rate_camera(tmp_path, name, 40, seconds=60, jitter_s=5e-6, seed=seed)
		assert align.OwnRate(align.LoadCamera(str(tmp_path / name))["t"], 1 / 60) == pytest.approx(60.63, abs=0.02)
	summary, _ = run(tmp_path)
	assert [summary["cameras"][n]["aligned"] for n in ("CamA", "CamB", "CamC")] == [True, False, False]


def test_a_trigger_that_changed_its_rate_with_a_camera_that_started_late(tmp_path):
	# CamB's first frame comes 20 s after CamA's: the change is at the same moment, by when the frames reached the computer
	for name in ("CamA", "CamB"):
		spell_camera(tmp_path, name, [(100, 105, 27.1)])
	for name in ("frametimes.npy", "hosttimes.npy"):
		a = np.load(tmp_path / "CamB" / name)
		np.save(tmp_path / "CamB" / name, a[..., 800:] if a.ndim == 1 else np.array([np.arange(1, a.shape[1] - 799),
			a[1, 800:] - a[1, 800]]))
	assert [c["aligned"] for c in run(tmp_path)[0]["cameras"].values()] == [True, True]


def test_two_pauses_with_one_frame_between_them(tmp_path):
	# Neither lasts a whole number of periods (100.45 and 60.43): together they put the count almost a pulse off, once
	t = np.arange(400) / 60 + np.where(np.arange(400) > 177, 100.45 / 60, 0) + np.where(np.arange(400) > 178, 60.43 / 60, 0)
	folder = tmp_path / "CamA"
	folder.mkdir()
	np.save(folder / "frametimes.npy", np.array([np.arange(1, 401), t]))
	np.save(folder / "hosttimes.npy", (HOST0 + t * 1e9 + 6e6).astype(np.int64))
	write_meta(folder, cameraName="CamA", cameraMake="flir", frameRate=60, cameraTrigger="Line0")
	own_rate_camera(tmp_path, "CamB", 50)
	summary, _ = run(tmp_path)
	assert [summary["cameras"][n]["aligned"] for n in ("CamA", "CamB")] == [True, False]
