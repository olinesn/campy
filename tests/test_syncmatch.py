"""campy-syncmatch: a recorder's sync rises matched to the trigger board's plan, at the board's rate whatever it is."""

import csv, json, os, shutil, subprocess

import numpy as np
import pytest

from campy import syncmatch

SYNC = dict(seed=987654321, width_us=10000, min_gap_ms=200, max_gap_ms=1000, frame_period_us=10000)


def recorder(sync, hours=1.0, rate=1.0, offset_s=7.5, wobble_ppm=0.0, sample_rate=30000, drop=0.0, extra=0, skip=0,
		seed=0):
	"""
	The sync line as a recorder with its own clock sees it: rise and fall times (s). rate: recorder s per board s;
	wobble_ppm: the rate wandering by that much over an hour (a temperature change); sample_rate: its sampling.
	drop: a fraction of pulses lost; extra: stray pulses added; skip: pulses before the recorder started.
	"""
	rng = np.random.default_rng(seed)
	up, down = syncmatch.SyncEdges(sync, hours * 3600e6)
	b_up, b_down = up / 1e6, down / 1e6

	def clock(b):
		return offset_s + rate * b + wobble_ppm * 1e-6 * 3600 / (2 * np.pi) * (1 - np.cos(2 * np.pi * b / 3600))

	r, f = clock(b_up), clock(b_down)
	keep = rng.random(len(r)) >= drop
	keep[:skip] = False
	r, f = r[keep], f[keep]
	if extra:
		stray = rng.uniform(r[0], r[-1], extra)
		r, f = np.r_[r, stray], np.r_[f, stray + 0.002] # 2 ms: not the sync pulse's width
	order = np.argsort(r)
	q = lambda t: np.round(t * sample_rate) / sample_rate
	return q(r[order]), q(f[order]), int(keep.sum())


def test_its_numbers_are_the_sketchs():
	# SplitMix64's first numbers from seed 0 (the reference implementation's), and the gaps from them
	assert [int(x) for x in syncmatch.SplitMix64(0, [1, 2, 3])] == [0xE220A8397B1DCDAF, 0x6E789E6AA1B965F4,
		0x06C45D188009454F]
	gaps = syncmatch.Gaps(1, 200, 1000, 1000)
	assert gaps.min() >= 200 and gaps.max() <= 1000 and len(set(gaps)) > 500
	assert np.array_equal(syncmatch.PlannedRises(1, 200, 1000, 10e6), np.cumsum(gaps)[np.cumsum(gaps) <= 10000] * 1000)


def test_the_hold_rule():
	# Camera edges at 0 and 5000 in each 10 ms period: an edge due within 50 us before one, or on it, waits until 10 us
	# after it; one just after a camera edge, or 51 us before, stays
	period = 10000
	t = np.array([5000, 4950, 4949, 5001, 10000, 9990, 20000, 123456])
	assert list(syncmatch.Hold(t, period)) == [10, 60, 0, 0, 10, 20, 10, 0]
	assert syncmatch.TriggerPeriodUs(100) == 10000 and syncmatch.TriggerPeriodUs(29.97) == 34482
	assert syncmatch.TriggerPeriodUs(0) is None


@pytest.mark.parametrize("rate, what", [
	(1 + 3e-6, "a crystal (3 ppm)"),
	(1 - 4e-5, "a crystal at its worst (40 ppm)"),
	(1.005, "a ceramic resonator (0.5%)"),
	(0.99, "an internal oscillator (1%)"),
	(1.025, "an internal oscillator (2.5%)"),
])
def test_matches_at_any_rate_within_the_search(rate, what):
	r, f, n = recorder(SYNC, rate=rate, drop=0.01, extra=5, skip=37)
	result = syncmatch.Match(r, SYNC, f)
	matched = result["pulse"] >= 0
	assert matched.sum() == n, what
	assert (~matched).sum() == 5 and not result["good"][~matched].any() # the strays: their width is wrong
	assert result["mode"] == "line"
	assert abs(result["rate"] - rate) < 1e-7 and abs(result["offset_s"] - 7.5) < 20e-6
	assert np.nanmax(np.abs(result["residual_us"])) < 20 # half a sample at 30 kHz, plus the board's few us
	# The pulses it lost: each one in the plan, inside the recording, that isn't there
	planned = result["planned_us"]
	lo = planned[result["pulse"][matched].min()]
	hi = planned[result["pulse"][matched].max()]
	inside = np.flatnonzero((planned >= lo) & (planned <= hi))
	assert len(result["missing"]) == len(inside) - n


def test_a_rate_beyond_the_search_is_not_matched():
	r, f, _ = recorder(SYNC, hours=0.2, rate=1.05)
	with pytest.raises(SystemExit, match="Too few sync pulses"):
		syncmatch.Match(r, SYNC, f)
	result = syncmatch.Match(r, SYNC, f, max_rate_error=0.06)
	assert abs(result["rate"] - 1.05) < 1e-7


def test_a_wandering_rate_gets_a_line_per_half_minute():
	# A resonator's rate moves with temperature: 100 ppm over an hour leaves one line tens of ms out
	r, f, n = recorder(SYNC, hours=2, rate=1.004, wobble_ppm=100)
	line = syncmatch.Match(r, SYNC, f, segment_s=0)
	assert np.nanmax(np.abs(line["residual_us"])) > 10000
	result = syncmatch.Match(r, SYNC, f)
	assert result["mode"] == "segments" and result["segment_s"] == 30
	assert (result["pulse"] >= 0).sum() == n and len(result["missing"]) == 0
	assert np.nanmax(np.abs(result["residual_us"])) < 35 # 17 us from the 30 kHz samples, the rest the curve
	# Board time to recorder time, between the pulses too
	b = np.linspace(100, 7000, 50)
	want = 7.5 + 1.004 * b + 100e-6 * 3600 / (2 * np.pi) * (1 - np.cos(2 * np.pi * b / 3600))
	assert np.abs(result["map"].ToRecorder(b) - want).max() < 60e-6
	assert np.abs(result["map"].ToBoard(want) - b).max() < 60e-6


def test_the_chronicrecord_picos_sync_file():
	# The Pico's sync_*.json has no frame period: no holds, edges on whole ms
	sync = dict(seed=5, width_us=10000, min_gap_ms=200, max_gap_ms=1000)
	r, f, n = recorder(sync, hours=0.5, rate=1 + 3.2e-6)
	result = syncmatch.Match(r, sync, f)
	assert (result["pulse"] >= 0).sum() == n


def test_the_command_reads_csv_and_npy_and_writes_frame_times(tmp_path, capsys):
	r, f, n = recorder(SYNC, hours=0.3, rate=1.006, sample_rate=25000, drop=0.02)
	(tmp_path / "sync.json").write_text(json.dumps(dict(SYNC, pin=7)))
	# Sample numbers, rise and fall, with a header line, as a DAQ might export them
	with open(tmp_path / "edges.csv", "w") as out:
		out.write("rise_sample,fall_sample\n")
		for a, b in zip(r, f):
			out.write("{},{}\n".format(int(round(a * 25000)), int(round(b * 25000))))
	summary, rows = syncmatch.Run([str(tmp_path / "edges.csv"), "--sync", str(tmp_path / "sync.json"),
		"--sample-rate", "25000", "--frames", "1000"])
	said = capsys.readouterr().out
	assert summary["matched"] == n and summary["extra"] == 0 and summary["fit"] == "line"
	assert abs(summary["drift_ppm"] - 6000) < 0.5
	assert "more than a crystal's error" in said
	with open(tmp_path / "edges_frames.csv") as f_:
		frames = list(csv.DictReader(f_))
	assert len(frames) == 1000
	# Frame k's trigger rises at k x 10 ms + 5 ms of board time
	assert abs(float(frames[10]["recorder_s"]) - (7.5 + 1.006 * 0.105)) < 50e-6
	written = list(csv.DictReader(open(tmp_path / "edges_syncmatch.csv")))
	assert sum(1 for row in written if row["note"].startswith("missing")) == summary["missing"] > 0
	assert json.loads((tmp_path / "edges_syncmatch.json").read_text())["matched"] == n
	# Sample numbers someone exported are taken as given: campy can't tell first samples from times already corrected
	assert summary["edge_rounding_us"] == 0 and summary["edge_rounding_from"].startswith("none")
	assert summary["sample_rate_hz"] is None and "Taken off" not in said
	# The rises alone, in seconds, as an array
	np.save(tmp_path / "rises.npy", r)
	summary, _ = syncmatch.Run([str(tmp_path / "rises.npy"), "--sync", str(tmp_path / "sync.json")])
	assert summary["matched"] == n


@pytest.mark.skipif(shutil.which("c++") is None and shutil.which("g++") is None and shutil.which("clang++") is None,
	reason="needs a C++ compiler")
def test_from_the_sketch_to_frame_times(sim):
	# trigger.ino's own sync edges (the simulated board), seen by a recorder whose clock runs 0.4% fast and started
	# 3.2 s after the board's time 0: campy-syncmatch puts each camera frame's trigger on the recorder's clock
	fps = 100
	command = "2,2,3,{},-1,0,7,{},10000,200,1000".format(fps, SYNC["seed"])
	out = subprocess.run([sim, str(int(60e6)), command], capture_output=True, text=True, check=True, timeout=60).stdout
	edges = {}
	for line in out.splitlines():
		if not line.startswith("serial "):
			t, pin, level = map(int, line.split())
			edges.setdefault(pin, []).append((t, level))
	camera = np.array([t for t, level in edges[2] if level == 1], float)
	t0 = camera[0] - 5000 # half a period before the first rise
	up = np.array([t for t, level in edges[7] if level == 1], float)
	down = np.array([t for t, level in edges[7][1:] if level == 0], float)
	n = min(len(up), len(down))
	rec = lambda board_us: np.round((-3.2 + 1.004 * board_us / 1e6) * 30000) / 30000
	result = syncmatch.Match(rec(up[:n] - t0), SYNC, rec(down[:n] - t0))
	assert (result["pulse"] >= 0).sum() == n
	_, frame_rec = syncmatch.FrameTimes(result, SYNC["frame_period_us"], len(camera))
	assert np.abs(frame_rec - (-3.2 + 1.004 * (camera - t0) / 1e6)).max() < 30e-6


# ------------------------------------------------------------------ gaps found by mutation testing

def test_two_rises_on_one_pulse_the_nearer_is_it():
	# A stray of the sync pulse's own width 5 ms after one pulse, and another 5 ms before a later one: each real
	# rise keeps its pulse, whichever of the two comes first, and the strays are extra
	r, f, n = recorder(SYNC, hours=0.2)
	after, before = r[50] + 0.005, r[100] - 0.005
	rises, falls = np.r_[r, after, before], np.r_[f, after + 0.01, before + 0.01]
	order = np.argsort(rises)
	rises, falls = rises[order], falls[order]
	result = syncmatch.Match(rises, SYNC, falls)
	pulse = result["pulse"]
	assert (pulse >= 0).sum() == n
	for t in (after, before):
		assert pulse[np.flatnonzero(rises == t)[0]] == -1
	for t in (r[50], r[100]):
		assert pulse[np.flatnonzero(rises == t)[0]] >= 0
	assert len(result["missing"]) == 0


def test_a_stray_far_from_a_lost_pulse_does_not_stand_in_for_it():
	# The recorder lost pulse 60, and has a stray of the right width 80 ms after where it was: the pulse is missing,
	# the stray extra (a pulse is one within a quarter of the shortest gap of its planned time)
	r, f, n = recorder(SYNC, hours=0.2)
	lost = r[60]
	stray = lost + 0.08
	rises = np.r_[np.delete(r, 60), stray]
	falls = np.r_[np.delete(f, 60), stray + 0.01]
	order = np.argsort(rises)
	rises, falls = rises[order], falls[order]
	result = syncmatch.Match(rises, SYNC, falls)
	assert result["pulse"][np.flatnonzero(rises == stray)[0]] == -1
	assert len(result["missing"]) == 1
	assert abs(result["map"].ToRecorder(result["planned_us"][result["missing"][0]] / 1e6) - lost) < 50e-6


def test_a_pulse_too_wide_is_not_the_sync_pulse():
	# A 30 ms pulse (three times the sync pulse's width) between two pulses is set aside, as a 2 ms one is
	r, f, n = recorder(SYNC, hours=0.2)
	wide = (r[40] + r[41]) / 2
	rises, falls = np.r_[r, wide], np.r_[f, wide + 0.03]
	order = np.argsort(rises)
	rises, falls = rises[order], falls[order]
	result = syncmatch.Match(rises, SYNC, falls)
	i = np.flatnonzero(rises == wide)[0]
	assert not result["good"][i] and result["pulse"][i] == -1
	assert result["good"].sum() == n


@pytest.mark.parametrize("ends_us", [int(7.2 * 3600e6), None])
def test_a_recorder_started_hours_into_a_long_session_is_placed(ends_us):
	# A ChronicRecord session: the Pico's sync file says when its train ended (ends_us), and a recorder started 7 hours in
	# is placed in the train. campy's own sync.json is written at the start and has no end: without one, the train was
	# planned for 6 hours and the recorder's length, and the recorder's pulses matched nothing
	sync = dict(seed=11, width_us=10000, min_gap_ms=200, max_gap_ms=1000)
	up, _ = syncmatch.SyncEdges(sync, 7.2 * 3600e6)
	skip = int((up < 7 * 3600e6).sum())
	r, f, n = recorder(sync, hours=7.2, offset_s=-25200.0, skip=skip)
	result = syncmatch.Match(r, dict(sync, ends_us=ends_us) if ends_us else sync, f)
	assert (result["pulse"] >= 0).sum() == n
	assert result["pulse"][0] == skip


@pytest.mark.parametrize("start_h", [0.1, 5.5, 6.4, 6.6, 31, 300])
def test_a_recorder_started_any_time_in_two_weeks_has_every_pulse_matched(start_h):
	# An hour of a crystal 40 ppm fast, from before and after the 6 hours first planned, and across their end
	up, down = syncmatch.SyncEdges(SYNC, (start_h + 1) * 3600e6)
	own = up > start_h * 3600e6
	rec = lambda t: (t[own] / 1e6 - start_h * 3600) * (1 + 40e-6)
	result = syncmatch.Match(rec(up), SYNC, rec(down))
	assert np.array_equal(result["pulse"], np.flatnonzero(own)) and np.nanmax(np.abs(result["residual_us"])) < 1
	assert not len(result["missing"])


@pytest.mark.parametrize("gaps,run", [((200, 1000), 4), ((200, 5000), 4), ((200, 400), 6), ((200, 300), 6), ((500, 600), 6),
	((100, 300), 6), ((200, 350), 6), ((100, 200), 6), ((40, 60), 9), ((500, 520), 9), ((200, 210), 12), ((500, 510), 12)])
def test_a_late_file_is_placed_whatever_the_gaps(gaps, run):
	# syncGapMs is the user's to set. Four gaps of a narrow range turn up in hours of plan by chance: half an hour from 8 hours
	# in was placed in the first 6.5 hours, every pulse wrong, and campy-session post's audio step said "done"
	assert syncmatch.Window(*gaps) == run
	for seed in range(2):
		sync = dict(SYNC, seed=1000 + seed, min_gap_ms=gaps[0], max_gap_ms=gaps[1])
		up, down = syncmatch.SyncEdges(sync, 8.5 * 3600e6)
		own = up > 8 * 3600e6
		rec = lambda t: np.ceil((t[own] / 1e6 - 8 * 3600) * (1 + 40e-6) * 25000) / 25000 # 25 kHz, 40 ppm fast
		result = syncmatch.Match(rec(up), sync, rec(down))
		assert np.array_equal(result["pulse"], np.flatnonzero(own)), (seed, result["pulse"][:3], np.flatnonzero(own)[:3])
		other = syncmatch.SyncEdges(dict(sync, seed=99), 900e6)
		with pytest.raises(SystemExit, match="Too few sync pulses"):
			syncmatch.Match(other[0] / 1e6, sync, other[1] / 1e6)


@pytest.mark.parametrize("gaps", [(200, 1000), (200, 300)])
@pytest.mark.parametrize("hz", [1000, 2000, 10_000])
@pytest.mark.parametrize("start_h", [0, 8])
def test_a_slow_recorders_pulses_are_all_matched(hz, gaps, start_h):
	# A DAQ or a photometry system can sample the line a thousand times a second: each edge is up to 1 ms late, so few stretches
	# of gaps read as whole ms, and those nearest the file's ends can be a minute in
	sync = dict(SYNC, min_gap_ms=gaps[0], max_gap_ms=gaps[1])
	up, down = syncmatch.SyncEdges(sync, (start_h + 0.5) * 3600e6)
	own = up > start_h * 3600e6
	rec = lambda t: np.ceil((t[own] / 1e6 - start_h * 3600) * (1 + 40e-6) * hz) / hz
	result = syncmatch.Match(rec(up), sync, rec(down), rounding_s=0.5 / hz)
	assert np.array_equal(result["pulse"], np.flatnonzero(own)) and np.nanmax(np.abs(result["residual_us"])) < 1.1e6 / hz


def test_a_run_of_pulses_outside_the_placed_stretch_counts_when_it_is_off_by_one_amount():
	# Ends: the placed stretch is rises 3 to 5. What goes straight on from it counts as before; a run after a pause by its own
	# agreement, however far off it is; and one or two rises by the run before them
	t = np.array([-9.0, -8.5, -8.0, 0.0, 0.5, 1.0, 1.5, 9.0, 9.5, 10.0, 20.0, 30.0, 30.5, 31.0, 31.5])
	off = np.array([20_000, -7_000, 33_000, 0, 10, 0, 40_000, 5_000, 5_100, 5_050, 5_200, 900, -20_000, 31_000, 1_000], float)
	ok = syncmatch.Ends(np.ones(15, bool), off, t, 3, 5, 1.0)
	assert list(np.flatnonzero(ok)) == [3, 4, 5, 6, 7, 8, 9, 10]
	off[10] = 6_000 # one on its own, nearly 1 ms from where the run before it was: more than a clock wanders in the 10 s between
	assert list(np.flatnonzero(syncmatch.Ends(np.ones(15, bool), off, t, 3, 5, 1.0))) == [3, 4, 5, 6, 7, 8, 9]
	t[10:] += 15 # in 25 s, it can
	assert syncmatch.Ends(np.ones(15, bool), off, t, 3, 5, 1.0)[10]
	t[10:] -= 15
	off[3:6] = (0, 2_000, -2_000) # a slow recorder's own scatter: twice that is close enough
	assert syncmatch.Ends(np.ones(15, bool), off, t, 3, 5, 1.0)[10]


@pytest.mark.parametrize("seed", range(50, 58))
@pytest.mark.parametrize("hz,gaps", [(610.3516, (200, 400)), (400, (200, 1000))])
def test_a_slow_recorder_loses_no_pulse_where_few_gaps_read_as_whole_ms(hz, gaps, seed):
	# Few stretches of gaps are placed, and a line through one alone was carried on for minutes: a pulse was taken for another
	sync = dict(SYNC, seed=seed, min_gap_ms=gaps[0], max_gap_ms=gaps[1])
	up, down = syncmatch.SyncEdges(sync, 1800e6)
	rec = lambda t: np.ceil(t / 1e6 * (1 + 40e-6) * hz) / hz
	result = syncmatch.Match(rec(up), sync, rec(down))
	assert np.array_equal(result["pulse"], np.arange(len(up)))


@pytest.mark.parametrize("clock", [lambda s: 7.5 + s - 0.3 * (s > 1800), lambda s: 7.5 + s - 2.0 * (s > 1800),
	lambda s: 7.5 + s + 200e-6 * 3600 / (2 * np.pi) * (1 - np.cos(2 * np.pi * s / 3600))],
	ids=["0.3 s of samples lost once", "2 s of samples lost once", "a resonator's clock, 200 ppm with the temperature"])
def test_a_longer_next_recording_in_the_file_costs_this_one_none_of_its_pulses(clock):
	# A recorder left running: two thirds of the file's pulses are another recording's. They once made this one's look few, so
	# that one straight line went through all of it: 1,142 of 5,985 pulses were right where samples had been lost
	own = np.stack(syncmatch.SyncEdges(SYNC, 3600e6)) / 1e6
	later = np.stack(syncmatch.SyncEdges(dict(SYNC, seed=5), 7200e6)) / 1e6 + own[0, -1] + 60
	n = own.shape[1]

	def right(edges):
		rises, falls = np.ceil(clock(edges) * 30000) / 30000
		pulse = syncmatch.Match(rises, SYNC, falls)["pulse"]
		assert (pulse[n:] < 0).sum() >= len(pulse[n:]) - 2
		return int((pulse[:n] == np.arange(n)).sum())
	alone = right(own)
	assert alone > 0.98 * n and right(np.concatenate([own, later], axis=1)) >= alone - 5


def test_between_the_few_placed_stretches_the_clock_is_followed():
	# Between: three stretches of seven pulses, each edge up to 1.6 ms off, over ten minutes of a clock 40 ppm fast that gains
	# 5 ms more by the middle: everywhere within a few ms, where a line through one stretch would be 100s of ms off
	rng = np.random.default_rng(4)
	true = lambda us: us / 1e6 * (1 + 40e-6) + 5e-3 * np.sin(np.pi * us / 600e6)
	placed = np.concatenate([at + np.arange(7) * 300_000 for at in (60_000_000, 290_000_000, 520_000_000)])
	us = np.arange(0, 600e6, 250_000)
	found = syncmatch.Between(placed, true(placed) + rng.uniform(0, 1.6e-3, len(placed)), true(us))
	assert np.abs(found - us).max() < 7000


@pytest.mark.parametrize("there", [lambda s: (s < 100) | (s > 237), lambda s: (s < 3) | (s > 140), lambda s: (s < 60) | (s % 15 < 1.5),
	lambda s: (s < 60) | (s > 239.2)], ids=["back for the last seconds", "out after the first seconds", "comes and goes", "one pulse"])
def test_the_pulses_beyond_a_hole_are_this_recordings(there):
	# A few pulses on their own, minutes from the stretch that gaps place, were called ones the board didn't plan, and none of
	# those that the cable missed was reported
	up, down = syncmatch.SyncEdges(SYNC, 240e6)
	there = there(up / 1e6)
	result = syncmatch.Match(up[there] / 1e6, SYNC, down[there] / 1e6)
	out = np.flatnonzero(~there[:np.flatnonzero(there)[-1]]) # up to its last pulse: what the recorder saw after that, its edges don't say
	assert np.array_equal(result["pulse"], np.flatnonzero(there)) and np.array_equal(result["missing"], out)


@pytest.mark.parametrize("start_h,own_s,next_s", [(0, 80, 90), (0, 90, 80), (10, 80, 90), (10, 90, 80), (0, 600, 20), (10, 20, 600)])
def test_a_short_file_with_two_recordings_of_one_seed_is_refused(start_h, own_s, next_s):
	# Both are in one stretch of rises that is searched together: only the one with more pulses was placed, and the other's were
	# "extra", whichever of them was this recording
	up, down = (e / 1e6 - start_h * 3600 for e in syncmatch.SyncEdges(SYNC, (start_h * 3600 + max(own_s, next_s)) * 1e6))
	own = (up > 0) & (up < own_s)
	first = tuple(e / 1e6 for e in syncmatch.SyncEdges(SYNC, next_s * 1e6))
	with pytest.raises(SystemExit, match="starts over in it"):
		syncmatch.Match(np.r_[up[own], first[0] + own_s + 30], SYNC, np.r_[down[own], first[1] + own_s + 30])


def test_one_pulse_after_a_long_hole_is_matched_though_the_clock_wandered():
	# Two contacts of a pulse or two, minutes after the last, on a clock that gained 3 ms on its own line meanwhile
	up, down = syncmatch.SyncEdges(SYNC, 900e6)
	s = up / 1e6
	there = (s < 300) | (s > 640) & (s < 641) | (s > 898.8)
	rec = lambda us: us / 1e6 + 3e-3 * np.clip((us / 1e6 - 300) / 340, 0, 1)
	result = syncmatch.Match(rec(up[there]), SYNC, rec(down[there]))
	assert np.array_equal(result["pulse"], np.flatnonzero(there))


@pytest.mark.parametrize("until_s", [None, 8 * 3600])
def test_a_late_file_that_runs_on_into_the_next_recording_of_its_seed_is_refused(until_s):
	# A config that fixes syncSeed: the next recording's train is this one's from its start, which the first 6 hours of plan
	# hold, and this one's own pulses, from 8 hours in, they don't. They were "extra", and the file was put 8 hours off
	up, down = (e / 1e6 for e in syncmatch.SyncEdges(SYNC, 8 * 3600e6))
	own, following = up > 8 * 3600 - 600, up < (300 if until_s is None else 20)
	rises, falls = (np.r_[e[own] - 8 * 3600 + 600, e[following] + 660] for e in (up, down))
	with pytest.raises(SystemExit, match="starts over in it"):
		syncmatch.Match(rises, SYNC, falls, until_s=until_s)


def test_a_recorder_of_another_recordings_train_is_placed_nowhere_in_two_weeks():
	up, down = syncmatch.SyncEdges(dict(SYNC, seed=SYNC["seed"] + 1), 2 * 3600e6)
	with pytest.raises(SystemExit, match="Too few sync pulses"):
		syncmatch.Match(up / 1e6, SYNC, down / 1e6)


def test_an_end_given_by_hand_is_the_plans_end():
	# --until-s: no pulse past it is planned, however far the recorder goes
	up, down = syncmatch.SyncEdges(SYNC, 1200e6)
	result = syncmatch.Match(up / 1e6, SYNC, down / 1e6, until_s=600)
	assert result["planned_us"][-1] <= 600e6 and (result["pulse"] >= 0).sum() == (up <= 600e6).sum()


def test_reading_edges_files(tmp_path):
	# A line that isn't numbers after the first stops it, rather than being skipped
	bad = tmp_path / "bad.csv"
	bad.write_text("rise,fall\n1.0,1.01\n2.0,2.01\noops,3.01\n4.0,4.01\n")
	with pytest.raises(SystemExit, match="isn't numbers"):
		syncmatch.ReadEdges(str(bad))
	# Rows of two widths: the rises of all of them, and no falls
	mixed = tmp_path / "mixed.csv"
	mixed.write_text("1.0,1.01\n2.0\n3.0,3.01\n")
	rises, falls = syncmatch.ReadEdges(str(mixed))
	assert list(rises) == [1.0, 2.0, 3.0] and falls is None
	# Rows out of order: sorted by rise, each fall staying with its rise
	shuffled = tmp_path / "shuffled.csv"
	shuffled.write_text("3.0,3.01\n1.0,1.02\n2.0,2.03\n")
	rises, falls = syncmatch.ReadEdges(str(shuffled))
	assert list(rises) == [1.0, 2.0, 3.0] and np.allclose(falls - rises, [0.02, 0.03, 0.01])


def test_the_command_reads_a_trigger_json_style_record(tmp_path):
	# A file holding the settings under "sync" (as trigger.json does) is read as sync.json
	r, f, n = recorder(SYNC, hours=0.1)
	np.save(tmp_path / "edges.npy", np.c_[r, f])
	(tmp_path / "trigger.json").write_text(json.dumps(dict(port="COM3", sync=SYNC)))
	summary, _ = syncmatch.Run([str(tmp_path / "edges.npy"), "--sync", str(tmp_path / "trigger.json")])
	assert summary["matched"] == n and summary["seed"] == SYNC["seed"]


def plan(sync=SYNC, until_us=3600e6):
	planned, _ = syncmatch.SyncEdges(sync, until_us)
	return planned, syncmatch.Gaps(sync["seed"], sync["min_gap_ms"], sync["max_gap_ms"], len(planned))


def test_a_gap_beyond_the_longest_is_not_read_as_another_place_in_the_plan():
	# Four gaps read as whole ms make a key, one digit per gap: a gap one past the longest (1001 ms here) must not
	# carry into the next digit and read as another window of the plan
	planned, gaps = plan()
	keys, order = syncmatch.Keys(gaps, SYNC["min_gap_ms"], SYNC["max_gap_ms"])
	k = int(np.flatnonzero(gaps[2:] > SYNC["min_gap_ms"])[0]) + 1 # pulse k's second gap can lose 1 ms
	g = gaps[k + 1:k + 1 + syncmatch.RUN].copy()
	g[0] += SYNC["max_gap_ms"] - SYNC["min_gap_ms"] + 1
	g[1] -= 1
	rises = np.r_[0, np.cumsum(g)] / 1000.0
	ri, wi, pk = syncmatch.SearchChunk(rises, keys, order, SYNC["min_gap_ms"], SYNC["max_gap_ms"], np.array([1.0]))
	assert len(pk) == 0
	# The same window with the true gaps is placed at pulse k
	rises = np.r_[0, np.cumsum(gaps[k + 1:k + 1 + syncmatch.RUN])] / 1000.0
	ri, wi, pk = syncmatch.SearchChunk(rises, keys, order, SYNC["min_gap_ms"], SYNC["max_gap_ms"], np.array([1.0]))
	assert list(pk) == [k]


def test_a_window_found_in_two_places_in_the_plan_places_nothing():
	planned, gaps = plan()
	keys, order = syncmatch.Keys(gaps, SYNC["min_gap_ms"], SYNC["max_gap_ms"])
	rises = np.r_[0, np.cumsum(gaps[11:11 + syncmatch.RUN])] / 1000.0
	twice = np.searchsorted(keys, keys[np.flatnonzero(order == 10)[0]])
	keys2, order2 = np.insert(keys, twice, keys[twice]), np.insert(order, twice, 999)
	ri, wi, pk = syncmatch.SearchChunk(rises, keys2, order2, SYNC["min_gap_ms"], SYNC["max_gap_ms"], np.array([1.0]))
	assert len(pk) == 0


def test_one_window_alone_does_not_place_rises():
	# Four gaps that match the plan once, among rises that match nothing, may be chance: no anchor
	planned, gaps = plan()
	rng = np.random.default_rng(3)
	noise = np.cumsum(rng.uniform(0.2, 1.0, 40) + 0.0005) # never whole ms
	window = noise[-1] + 0.3337 + (planned[500:500 + syncmatch.RUN + 1] - planned[500]) / 1e6
	rises = np.r_[noise, window]
	pairs, _ = syncmatch.Anchors(rises, planned, gaps, SYNC, 0.03)
	assert pairs == []


def test_one_window_found_at_several_rates_counts_once():
	# Two windows by chance, far apart in the plan, at one rate: each is found at the rates beside it too. Where three have to
	# agree (agree), that made three of one. Another recording's pulses were placed 6 days on that way, 1 in 1,200 files
	planned, gaps = plan()
	rng = np.random.default_rng(3)
	rises = np.cumsum(rng.uniform(0.2, 1.0, 40) + 0.0005)
	for k in (500, 3000):
		window = rises[-1] + 0.3337 + (planned[k:k + syncmatch.RUN + 1] - planned[k]) / 1e6
		rises = np.r_[rises, window, window[-1] + 0.2 + np.cumsum(rng.uniform(0.2, 1.0, 10) + 0.0005)]
	assert len(syncmatch.Anchors(rises, planned, gaps, SYNC, 0.03)[0]) >= syncmatch.RUN + 1
	assert syncmatch.Anchors(rises, planned, gaps, SYNC, 0.03, agree=2)[0] == []
	true = (planned[100:140] - planned[100]) / 1e6
	assert syncmatch.Anchors(true, planned, gaps, SYNC, 0.03, agree=3)[0]


def test_a_window_that_disagrees_with_the_rest_is_dropped():
	# 40 pulses in a row, then five whose gaps are a window far on in the plan (as if spliced in): the stretch is
	# placed, the spliced window isn't
	planned, gaps = plan()
	run = (planned[100:140] - planned[100]) / 1e6
	spliced = run[-1] + 0.4123 + (planned[3000:3000 + syncmatch.RUN + 1] - planned[3000]) / 1e6
	rises = 2.0 + np.r_[run, spliced]
	pairs, _ = syncmatch.Anchors(rises, planned, gaps, SYNC, 0.03)
	assert pairs and all(k < 140 for _, k in pairs)
	assert {i for i, _ in pairs} == set(range(40))


def test_nearest_and_the_plans_end():
	# One planned pulse: how far each time is from it
	k, d = syncmatch.Nearest(np.array([5000.0]), np.array([4000.0, 7000.0]))
	assert list(k) == [0, 0] and list(d) == [-1000.0, 2000.0]
	# A rise planned exactly at until_us is in the plan
	gaps = syncmatch.Gaps(1, 200, 1000, 10)
	end = int(np.cumsum(gaps)[5]) * 1000
	assert len(syncmatch.PlannedRises(1, 200, 1000, end)) == 6


def test_a_segment_with_too_few_pulses_is_covered_by_the_line_before():
	# 10 pulses in 0-30 s, 2 in 30-60 s, 10 in 60-90 s: two lines, the first from the start, the second from 60 s
	board = np.r_[np.linspace(1, 28, 10), [35, 50], np.linspace(61, 88, 10)]
	rec = 3 + 1.001 * board + np.where(board >= 60, 0.002, 0) + np.where((board > 30) & (board < 60), 0.0005, 0)
	cmap = syncmatch.ClockMap.Fit(board, rec, 30)
	assert len(cmap.lines) == 2 and np.isinf(cmap.bounds[0]) and cmap.bounds[1] == 60
	assert np.allclose(cmap.ToRecorder([0.0, 10.0]), 3 + 1.001 * np.array([0.0, 10.0]))


# ------------------------------------------------------------------ a .wav file with the sync line in one bit

def wav_with_sync(path, sync, channel_bits, sample_rate=25000, seconds=45.0, offset_s=2.0, rate=1.0001, seed=3):
	"""
	A 16-bit PCM .wav file as an Avisoft UltraSoundGate writes one: noise in every channel, and bit 0 of the samples
	carrying each channel's digital input. channel_bits: per channel, "sync" (the sync line, as a recorder whose clock
	runs `rate` s per board s and whose board time 0 is offset_s into the file), "high" (an unwired input) or "noise".
	It also starts in a pulse that isn't the sync line's and ends in another: neither is whole. Returns the sync
	pulses whole in the file. Each edge shows at the first sample on its new level, after the edge, as a sampled
	digital input shows it.
	"""
	import wave
	rng = np.random.default_rng(seed)
	n = int(seconds * sample_rate)
	up, down = syncmatch.SyncEdges(sync, seconds * 1e6)
	r = np.ceil((offset_s + rate * up / 1e6) * sample_rate).astype(np.int64)
	f = np.ceil((offset_s + rate * down / 1e6) * sample_rate).astype(np.int64)
	whole = (r > 200) & (f < n - 200)
	line = np.zeros(n, np.int16)
	for a, b in zip(r[whole], f[whole]):
		line[a:b] = 1
	line[:100] = 1 # in a pulse at the start
	line[n - 50:] = 1 # and at the end
	data = (rng.integers(-3000, 3000, size=(n, len(channel_bits))) & ~1).astype(np.int16)
	for c, what in enumerate(channel_bits):
		data[:, c] |= {"sync": line, "high": np.ones(n, np.int16), "noise": rng.integers(0, 2, n).astype(np.int16)}[what]
	with wave.open(str(path), "wb") as w:
		w.setnchannels(len(channel_bits))
		w.setsampwidth(2)
		w.setframerate(sample_rate)
		w.writeframes(data.astype("<i2").tobytes())
	return int(whole.sum())


def test_a_wav_files_bit_0_is_the_sync_line_and_the_command_exits_0(tmp_path, capsys):
	# An UltraSoundGate keeps channel N's digital input in bit 0 of its samples: the sync line on channel 2's, an
	# unwired input (1 throughout) on channel 1's. The command reads the file itself, at the file's own rate, and
	# exits 0: the console script exits with what Main returns, and before this change it returned its results,
	# which Python printed as an error with status 1
	n = wav_with_sync(tmp_path / "audio.wav", SYNC, ["high", "sync"])
	(tmp_path / "sync.json").write_text(json.dumps(dict(SYNC, pin=7)))
	assert syncmatch.Main([str(tmp_path / "audio.wav"), "--sync", str(tmp_path / "sync.json"), "--wav-channel", "2",
		"--frames", "100"]) == 0
	summary = json.loads((tmp_path / "audio_syncmatch.json").read_text())
	assert summary["matched"] == summary["rises"] == n and summary["extra"] == 0 and summary["missing"] == 0
	assert abs(summary["drift_ppm"] - 100) < 1
	assert summary["residual_us_max"] <= 1e6 / 25000 # within one sample
	assert abs(summary["recorder_s_at_board_0"] - 2.0) < 1 / 25000
	with open(tmp_path / "audio_frames.csv") as f:
		frames = list(csv.DictReader(f))
	assert abs(float(frames[10]["recorder_s"]) - (2.0 + 1.0001 * 0.105)) < 1 / 25000
	assert "matched to the board's plan" in capsys.readouterr().out


def test_reading_a_wav_a_piece_at_a_time_finds_the_same_edges(tmp_path, monkeypatch):
	wav_with_sync(tmp_path / "audio.wav", SYNC, ["sync"], seconds=20)
	whole = syncmatch.ReadWavBit(str(tmp_path / "audio.wav"))
	monkeypatch.setattr(syncmatch, "WAV_CHUNK_FRAMES", 997) # pieces that end inside pulses and on edges
	pieces = syncmatch.ReadWavBit(str(tmp_path / "audio.wav"))
	assert whole[2] == pieces[2] == 25000
	assert np.array_equal(whole[0], pieces[0]) and np.array_equal(whole[1], pieces[1])
	# The pulse the file starts in (fall at sample 100) and the one it ends in (no fall) are not among them
	assert whole[0][0] > 100 and len(whole[0]) == len(whole[1]) and (whole[1] > whole[0]).all()


def test_a_wav_without_the_sync_line_says_why(tmp_path):
	wav_with_sync(tmp_path / "audio.wav", SYNC, ["high", "sync"])
	(tmp_path / "sync.json").write_text(json.dumps(SYNC))
	args = [str(tmp_path / "audio.wav"), "--sync", str(tmp_path / "sync.json")]
	with pytest.raises(SystemExit, match="channel 1 has no whole pulse .it is 1 throughout.*unwired"):
		syncmatch.Run(args) # channel 1: its digital input not wired
	with pytest.raises(SystemExit, match="no channel 3: it has 2"):
		syncmatch.Run(args + ["--wav-channel", "3"])
	with pytest.raises(SystemExit, match="25000 a second, not --sample-rate 30000"):
		syncmatch.Run(args + ["--wav-channel", "2", "--sample-rate", "30000"])


def test_a_sampled_recorders_half_sample_is_taken_off_the_frame_times_and_never_off_the_pulses(tmp_path, capsys):
	# An ideal sampled input shows each sync edge at the first sample on its new level, on average half a sample after
	# the edge. Fitted at those samples, every frame time in _frames.csv came out half a sample late: 20 us at 25 kHz.
	# The fit takes the half sample off; what the recorder recorded stays as it is
	offset_s, rate, hz = 2.0, 1.0001, 25000
	wav_with_sync(tmp_path / "audio.wav", SYNC, ["sync"], sample_rate=hz, seconds=120.0, offset_s=offset_s, rate=rate)
	(tmp_path / "sync.json").write_text(json.dumps(dict(SYNC, pin=7)))
	summary, rows = syncmatch.Run([str(tmp_path / "audio.wav"), "--sync", str(tmp_path / "sync.json"),
		"--frames", "11000"])
	with open(tmp_path / "audio_frames.csv") as f:
		frames = list(csv.DictReader(f))
	k = np.array([int(r["frame"]) for r in frames])
	got_s = np.array([float(r["recorder_s"]) for r in frames])
	true_s = offset_s + rate * syncmatch.FrameRule.Floor(SYNC["frame_period_us"]).RiseUs(k) / 1e6
	err_us = (got_s - true_s) * 1e6
	assert abs(err_us.mean()) < 4 # a tenth of a sample; half a sample (+20 us) before
	assert np.abs(err_us).max() < 10
	assert summary["edge_rounding_us"] == 20.0 and "read once per sample" in summary["edge_rounding_from"]
	assert summary["sample_rate_hz"] == hz and "Taken off the fit and the frame times: 20.0 us" in capsys.readouterr().out
	# Every pulse's row is the sample the recorder saw it at, which rounding gives back exactly...
	with open(tmp_path / "audio_syncmatch.csv") as f:
		seen = [r for r in csv.DictReader(f) if not r["note"].startswith("missing")]
	first_samples, _, _ = syncmatch.ReadWavBit(str(tmp_path / "audio.wav"), 1, 0)
	assert [round(float(r["recorder_s"]) * hz) for r in seen] == [int(s) for s in first_samples]
	assert all(abs(float(r["recorder_s"]) * hz - round(float(r["recorder_s"]) * hz)) < 0.01 for r in seen)
	# ...and less the rounding the .json states, it lands on the .json's fit, its residual away
	a, b = summary["lines"][0]["a"], summary["lines"][0]["b"]
	assert summary["fit"] == "line" and len(seen) > 150
	for r in seen:
		off_us = (float(r["recorder_s"]) - summary["edge_rounding_us"] / 1e6 - (a + b * float(r["board_s"]))) * 1e6
		assert off_us == pytest.approx(float(r["residual_us"]), abs=1.0)


@pytest.mark.parametrize("given", ["a .wav file", "edges in seconds"])
def test_the_datas_own_delay_is_said_to_be_unmeasured_and_never_0(tmp_path, capsys, given):
	# How late the sound sits in the file against the sync input is known for no recorder. A 0 would read as measured, and
	# taking the edges' rounding for it would hide it
	(tmp_path / "sync.json").write_text(json.dumps(dict(SYNC, pin=7)))
	path = tmp_path / ("audio.wav" if given == "a .wav file" else "edges.npy")
	if given == "a .wav file":
		wav_with_sync(path, SYNC, ["sync"])
	else:
		np.save(path, recorder(SYNC, hours=0.02)[0])
	syncmatch.Run([str(path), "--sync", str(tmp_path / "sync.json")])
	text = (tmp_path / (path.stem + "_syncmatch.json")).read_text()
	assert '"data_delay_us": null' in text and "not measured" in json.loads(text)["data_delay"]
	assert "Not in these times: how late the recorder's own data" in capsys.readouterr().out


def test_a_missing_pulses_row_is_where_the_recorder_would_have_shown_it(tmp_path):
	# Beside the recorded pulses, so on their terms: the fit's time plus the edges' rounding
	r, f, _ = recorder(SYNC, hours=0.05)
	result = syncmatch.Match(np.delete(r, 40), SYNC, np.delete(f, 40), rounding_s=0.0)
	late = syncmatch.Match(np.delete(r, 40) + 1e-3, SYNC, np.delete(f, 40) + 1e-3, rounding_s=1e-3)
	assert late["offset_s"] == pytest.approx(result["offset_s"], abs=1e-9) # the rounding is off the fit
	missing = [row for row in syncmatch.Rows(np.delete(r, 40) + 1e-3, np.delete(f, 40) + 1e-3, late) if "missing" in
		row.get("note", "")]
	assert min(abs(row["recorder_s"] - (r[40] + 1e-3)) for row in missing) < 50e-6
