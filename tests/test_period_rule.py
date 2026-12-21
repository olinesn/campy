"""
The frame-period rule (syncmatch.FrameRule): the floor rule every recording so far was made by reads exactly as
before; the exact rule (rigs steered to lab time) plans frame k at floor(k x 1e9 / fps) ns and never drifts.
"""

import csv, json, math, os, re

import numpy as np
import pytest

from campy import align, box, configurator, strictjson, syncmatch
from campy.trigger import arduino, trigger

SYNC = dict(seed=987654321, width_us=10000, min_gap_ms=200, max_gap_ms=1000)


def real_sync_json(folder, fps):
	# sync.json as campy-acquire writes it for trigger.ino (trigger.SaveStart with arduino.SyncRecord)
	params = dict(videoFolder=str(folder), startArduino=True, triggerController="arduino", syncPin=7, syncSeed=5)
	trigger.SaveStart(params, ready=[], missing={}, startedNs=1, sync=arduino.SyncRecord(
		configurator.SyncSettings(params), fps))
	with open(os.path.join(str(folder), "sync.json")) as f:
		return json.load(f)


# ------------------------------------------------------------------ the floor rule: as before

def test_a_recording_from_before_the_rule_reads_as_it_always_did(tmp_path):
	sync = real_sync_json(tmp_path, 60)
	assert "period_rule" not in sync and sync["frame_period_us"] == 16666
	rule = syncmatch.FrameRule.Read(sync)
	assert rule.rule == "floor" and rule.period_us == 16666 and rule.Record() == {"frame_period_us": 16666}
	k = np.arange(200_000, dtype=np.int64)
	assert np.array_equal(rule.RiseUs(k), k * 16666 + 8333)
	assert np.array_equal(rule.PlanNs(k), (k * 16666 + 8333) * 1000)
	t = np.arange(0, 3_000_000, 7, dtype=np.int64)
	assert np.array_equal(rule.Hold(t), syncmatch.Hold(t, 16666)) # the hold the sketch has always made
	up, down = syncmatch.SyncEdges(sync, 600e6)
	planned = syncmatch.PlannedRises(sync["seed"], sync["min_gap_ms"], sync["max_gap_ms"], 600e6)
	assert np.array_equal(up, planned + syncmatch.Hold(planned, 16666))
	# FrameTimes' old call, with the period, gives whole us as it did
	result = {"map": syncmatch.ClockMap([(0.0, 1.0)], [-np.inf])}
	board, _ = syncmatch.FrameTimes(result, 16666, 5)
	assert board.dtype == np.int64 and list(board) == [8333, 24999, 41665, 58331, 74997]


def test_campy_box_writes_the_same_records_as_before():
	cams = box.Cameras(60, 0, [12, 13], sync_pin=7, sync_seed=5)
	record = cams.SyncRecord(4_000_000, 123)
	assert list(record) == ["pin", "seed", "width_us", "min_gap_ms", "max_gap_ms", "frame_period_us", "hold_guard_us",
		"hold_after_us", "board", "t0_board_us", "t0_host_ns"]
	assert record["frame_period_us"] == 16666 and "period_rule" not in record
	assert cams.rule.Describe() == "frame k (from 0) at t0 + k * period_us + period_us // 2"


def test_a_sync_file_with_no_frame_period_has_no_holds():
	# The ChronicRecord Pico's sync_*.json: no frame period, so no rule and no holds, as before
	assert syncmatch.FrameRule.Read(SYNC) is None
	assert syncmatch.FrameRule.Read(dict(SYNC, period_us=16666)) is None # only cameras.json's period is period_us


# ------------------------------------------------------------------ the exact rule

def exact(fps="60", **more):
	num, den = syncmatch.Ratio(fps)
	return dict(SYNC, period_rule="exact", fps_num=num, fps_den=den, **more)


@pytest.mark.parametrize("fps", ["60", "100", "30000/1001", "90"])
def test_the_exact_rule_is_floor_k_x_1e9_over_fps_and_never_drifts(fps):
	rule = syncmatch.FrameRule.Read(exact(fps))
	num, den = syncmatch.Ratio(fps)
	# Python's own big whole numbers, for k past where k x 1e9 x den overflows 64 bits (3 days at 60 fps and more)
	ks = [0, 1, 2, 3, 59, 60, 61, 1000, 15_552_000, 10**10 // den]
	assert [int(x) for x in rule.PlanNs(ks)] == [k * 10**9 * den // num for k in ks]
	k = np.arange(0, 2_000_000, dtype=np.int64)
	rise = rule.RiseUs(k)
	assert np.all(rise == np.floor(rise)) # on the board's 1 us tick
	# Within a tick of the plan, in whole ns, after 2 million frames as at the first
	off = rise.astype(np.int64) * 1000 - rule.PlanNs(k)
	assert off.min() > -1000 and off.max() <= 0
	periods = set(np.diff(rise[:600]).astype(int))
	whole = 10**6 * den // num
	assert periods <= {whole, whole + 1}


def test_60_fps_alternates_16666_and_16667_us_and_sits_on_the_lab_second():
	rule = syncmatch.FrameRule.Read(exact("60"))
	rise = rule.RiseUs(np.arange(61))
	assert sorted(set(np.diff(rise).astype(int))) == [16666, 16667]
	assert rise[60] == 1_000_000 # frame 60 is one second after frame 0, exactly
	floor = syncmatch.FrameRule.Floor(16666)
	assert floor.RiseUs(np.array([60]))[0] - floor.RiseUs(np.array([0]))[0] == 999_960 # campy's rule: 40 us a second


def test_an_exact_record_has_no_floor_period_so_older_readers_refuse_it():
	rule = syncmatch.FrameRule(syncmatch.EXACT, fps_num=60000, fps_den=1001, frame0_ns=500, tick_ns=1000)
	record = rule.Record()
	assert record == {"period_rule": "exact", "fps_num": 60000, "fps_den": 1001, "frame0_ns": 500, "tick_ns": 1000}
	assert "frame_period_us" not in record
	assert syncmatch.FrameRule.Read(dict(SYNC, **record)).PlanNs([1])[0] == 500 + 1001 * 10**9 // 60000
	assert syncmatch.FrameRule.Read({"period_rule": "exact", "fps": "60000/1001"}).den == 1001
	with pytest.raises(ValueError, match="update campy"):
		syncmatch.FrameRule.Read(dict(SYNC, period_rule="nearest"))
	with pytest.raises(ValueError, match="fps_num"):
		syncmatch.FrameRule.Read({"period_rule": "exact"})
	with pytest.raises(ValueError, match="whole number or num/den"):
		syncmatch.Ratio(59.94)


def real_exact_record(**change):
	# An exact sync.json's keys as campy writes them (FrameRule.Record, through strictjson), with what a hand edit or
	# another tool's writer could change, read back as campy reads it (strictjson: its "Infinity" is the number)
	rule = syncmatch.FrameRule(syncmatch.EXACT, fps_num=60, frame0_ns=500)
	record = strictjson.loads(strictjson.dumps(dict(SYNC, **rule.Record())))
	record.update(change)
	return strictjson.loads(strictjson.dumps(record))


@pytest.mark.parametrize("key,value", [("fps_num", 59.94), ("fps_num", True), ("fps_num", math.inf),
	("fps_num", math.nan), ("fps_den", 1001.5), ("tick_ns", 999.9), ("frame0_ns", None), ("frame0_ns", 16_666_666.5)])
def test_an_exact_records_numbers_that_are_not_whole_are_refused_never_cut(key, value):
	# "fps = num / den (a whole number, or a ratio as 60000/1001)": fps_num 59.94 read as 59 fps would put frame 3600
	# at 61.017 s, not 60.060 s, and null or "Infinity" failed with a TypeError or OverflowError that campy-align and
	# campy-labsync don't catch. Each is a ValueError naming the key and the value, which they report
	record = real_exact_record(**{key: value})
	with pytest.raises(ValueError, match="{} as a whole number, not {}".format(key, re.escape(repr(record[key])))):
		syncmatch.FrameRule.Read(record)


@pytest.mark.parametrize("key,value,whole", [("fps_num", 60.0, 60), ("fps_num", "60", 60), ("fps_den", 1001.0, 1001),
	("tick_ns", 1000.0, 1000), ("frame0_ns", 1.5e9, 1_500_000_000), ("frame0_ns", "500", 500)])
def test_an_exact_records_whole_floats_and_whole_texts_read_as_those_numbers(key, value, whole):
	# A whole number written as a float (JavaScript's, or 1.5e9) or as a text reads as that number, as before
	rule = syncmatch.FrameRule.Read(real_exact_record(**{key: value}))
	assert rule.Record()[key] == whole and type(rule.Record()[key]) is int
	k = np.arange(3601, dtype=np.int64)
	assert np.array_equal(rule.PlanNs(k), rule.frame0_ns + k * 10**9 * rule.den // rule.num)


def test_the_exact_rules_hold_waits_off_its_own_camera_edges():
	rule = syncmatch.FrameRule.Read(exact("60"))
	rise = rule.RiseUs(np.arange(4)).astype(np.int64) # 0, 16666, 33333, 50000
	fall = (rise[:-1] + rise[1:]) // 2 # 8333, 24999, 41666
	t = np.array([rise[1] - 50, rise[1] - 51, rise[1], fall[1] - 10, fall[2] + 1, rise[3] - 20])
	assert list(rule.Hold(t)) == [60, 0, 10, 20, 0, 30]
	assert list(rule.Hold(t, guard_us=0, after_us=0)) == [0] * len(t) # campy_outputs' records: no holds


def test_syncmatch_puts_exact_frames_on_the_recorders_clock(tmp_path):
	# A sync.json by the exact rule (60000/1001 fps) and a recorder 3 s late at +50 ppm: --frames writes each frame's
	# planned rise on the board, and on the recorder's clock through the fit
	sync = exact("60000/1001", hold_guard_us=0, hold_after_us=0)
	up, down = syncmatch.SyncEdges(sync, 120e6)
	rec = lambda b_us: 3.0 + (1 + 50e-6) * b_us / 1e6
	np.save(tmp_path / "edges.npy", np.c_[rec(up), rec(down)])
	(tmp_path / "sync.json").write_text(json.dumps(sync))
	syncmatch.Run([str(tmp_path / "edges.npy"), "--sync", str(tmp_path / "sync.json"), "--frames", "7000"])
	with open(tmp_path / "edges_frames.csv") as f:
		rows = list(csv.DictReader(f))
	rule = syncmatch.FrameRule.Read(sync)
	board = rule.RiseUs(np.arange(7000)) / 1e6
	assert np.abs(np.array([float(r["board_s"]) for r in rows]) - board).max() < 1e-6
	assert np.abs(np.array([float(r["recorder_s"]) for r in rows]) - rec(board * 1e6)).max() < 2e-6


# ------------------------------------------------------------------ campy-align

def camera(root, name, rises_s, ppm=20.0):
	folder = root / name
	folder.mkdir()
	t = np.asarray(rises_s) * (1 + ppm * 1e-6)
	np.save(folder / "frametimes.npy", np.array([np.arange(1, len(t) + 1), t - t[0]]))
	with open(folder / "metadata.csv", "w", newline="") as f:
		w = csv.writer(f, quoting=csv.QUOTE_ALL)
		for row in dict(cameraName=name, cameraMake="flir", frameRate=60, cameraTrigger="Line0").items():
			w.writerow(row)


def box_cameras(root, rule):
	(root / "box").mkdir()
	record = dict(board="campy_outputs", fps=60.0, frames=0, pins=[12], t0_board_us=4_000_000, t0_host_ns=1,
		ready_before_pulses=["CamA", "CamB"], **rule)
	(root / "box" / "campy-box.cameras.json").write_text(json.dumps(record))


def test_align_puts_exact_frames_at_their_planned_offsets(tmp_path):
	rule = syncmatch.FrameRule.Read(exact("60"))
	rises = rule.RiseUs(np.arange(3000)) / 1e6
	camera(tmp_path, "CamA", rises)
	camera(tmp_path, "CamB", rises, ppm=-30)
	box_cameras(tmp_path, rule.Record())
	out = []
	summary = align.Run(str(tmp_path), log=out.append)
	assert summary["trigger_period_rule"]["period_rule"] == "exact"
	assert summary["trigger_period_rule"]["from_file"] == "box/campy-box.cameras.json"
	assert any("exact rule" in line for line in out)
	with open(tmp_path / "CamA" / "aligned.csv") as f:
		rows = list(csv.DictReader(f))
	t = np.array([float(r["t_s"]) for r in rows])
	k = np.array([int(r["trigger"]) for r in rows]) - 1
	period = summary["trigger_period_s"]
	# Evenly spaced plus the plan's sub-us offset: what the plan says, scaled to the cameras' period
	want = k * period + (rule.RiseUs(k) - k * rule.MeanPeriodUs()) / 1e6
	assert np.abs(t - want).max() < 1e-6
	assert not np.allclose(t, k * period, atol=1e-7, rtol=0) # the offsets are there


def test_align_by_the_floor_rule_is_unchanged(tmp_path):
	rule = syncmatch.FrameRule.Floor(16666)
	rises = rule.RiseUs(np.arange(3000)) / 1e6
	camera(tmp_path, "CamA", rises)
	camera(tmp_path, "CamB", rises, ppm=-30)
	box_cameras(tmp_path, {"period_us": 16666})
	summary = align.Run(str(tmp_path), log=lambda *_: None)
	assert "trigger_period_rule" not in summary
	with open(tmp_path / "CamA" / "aligned.csv") as f:
		rows = list(csv.DictReader(f))
	for r in rows:
		assert float(r["t_s"]) == float("{:.6f}".format((int(r["trigger"]) - 1) * summary["trigger_period_s"]))


def test_align_refuses_a_rule_it_does_not_know(tmp_path):
	camera(tmp_path, "CamA", np.arange(100) / 60)
	box_cameras(tmp_path, {"period_rule": "nearest", "period_us": 16666})
	with pytest.raises(align.AlignError, match="nearest"):
		align.Run(str(tmp_path), log=lambda *_: None)


@pytest.mark.parametrize("key,value", [("frame0_ns", None), ("fps_num", 59.94)])
def test_align_reports_an_exact_record_whose_numbers_are_not_whole(tmp_path, key, value):
	# campy-align (and campy-labsync through it) reports the record's problem, never a traceback (null) or 59 fps
	camera(tmp_path, "CamA", np.arange(100) / 60)
	box_cameras(tmp_path, dict(syncmatch.FrameRule(syncmatch.EXACT, fps_num=60).Record(), **{key: value}))
	with pytest.raises(align.AlignError, match="cameras.json: the exact rule takes {} as a whole number, not {}".format(
			key, value)):
		align.Run(str(tmp_path), log=lambda *_: None)
