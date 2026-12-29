"""
Property tests (Hypothesis) for how campy/iobox/clockfile.py tells a clock that stepped from an honest one, and how far
off each piece of a fit may be: Steps, LocalOffset, PiecesOff, and what a ClockFile gives on a fit that steps. The rules
come from their docstrings and docs/lab-time.md ("What the step check finds"); the clocks are labclock_sim's, on
simulated time. Run with HYPOTHESIS_PROFILE=explore for many more random inputs (docs/development.md).

Left out, as docs/lab-time.md says the step check doesn't find them: a clock that steps and comes back, a step in the
fit's first or last piece away from its join, one below its limit, and a crystal that swings there and back within minutes.
"""

import functools, json, tempfile

import numpy as np
import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from campy.iobox import clockfile
from labclock_sim import LAB0_NS, Board, RealSyncJson

DELAY_NS = 2500
SEEDS = st.integers(0, 2**32 - 1) # of the stamps' scatter
FINITE = st.floats(-1e7, 1e7, allow_nan=False).map(lambda x: round(x, 1)) # residuals, ns, to the file's 0.1


@functools.lru_cache(None)
def sync(seed=123456789):
	with tempfile.TemporaryDirectory() as folder: # campy-acquire's own sync.json
		return RealSyncJson(folder, seed=seed)


def read(fit, said=None):
	"""The fit as campy-labsync reads it: from the text of the box's file. said: what that file claims of its steps."""
	record = clockfile.Record("rig-box", {fit["route"]: fit}, fit["route"], 37, True, {"kind": "ptp"},
		recording={"t0_board_us": 7_204_113_902, "sync_seed": sync()["seed"]})
	data = json.loads(clockfile.Text(record))
	if said is not None:
		data["fits"][fit["route"]]["steps"] = said
	return clockfile.ClockFile(data)


def stamped(board, seconds, jitter_ns, seed, late=0, off=None, drop=None):
	"""Route a's fit of the Pi's stamps: scattered by jitter_ns, late of them up to 0.4 ms late, off(board us) ns off."""
	rng = np.random.default_rng(seed)
	n = len(board.SyncRises(sync(), seconds))
	outliers = {int(i): int(min(400_000, rng.exponential(60_000))) for i in rng.integers(0, n, late)}
	stamps, up = board.PiStamps(sync(), seconds, delay_ns=DELAY_NS, jitter_ns=jitter_ns, outliers=outliers, seed=seed)
	if off is not None:
		stamps = stamps + np.rint(off(up)).astype(np.int64)
	if drop is not None:
		keep = (up < drop[0]) | (up > drop[1])
		stamps, up = stamps[keep], up[keep]
	return clockfile.FitEdges(up, stamps + 37 * 10**9 - DELAY_NS, "a"), up


# ------------------------------------------------------------------ LocalOffset

@given(st.lists(FINITE, max_size=60))
def test_the_local_offset_is_the_median_of_the_five_edges_around_each_or_of_the_three_at_an_end(r):
	got = clockfile.LocalOffset(r)
	n = len(r)
	want = [sorted(r)[n // 2] if n in (1, 3) else sum(sorted(r)) / 2 for _ in r] if n <= 3 else \
		[sorted(r[:3])[1] if i < 2 else sorted(r[-3:])[1] if i >= n - 2 else sorted(r[i - 2:i + 3])[2] for i in range(n)]
	assert np.allclose(got, want, rtol=0, atol=1e-6) and len(got) == n


@given(n=st.integers(4, 80), at=st.integers(0, 79), late=st.floats(1e3, 1e8), scatter=st.floats(0, 5e3), seed=SEEDS)
def test_one_late_edge_on_its_own_does_not_move_the_local_offset_beyond_the_others_scatter(n, at, late, scatter, seed):
	r = np.random.default_rng(seed).uniform(-scatter, scatter, n)
	r[at % n] = late + scatter
	assert np.abs(clockfile.LocalOffset(r)).max() <= scatter


@given(n=st.integers(6, 80), start=st.integers(0, 79), length=st.integers(2, 80), jump=st.floats(1e4, 1e8),
	scatter=st.floats(0, 5e3), sign=st.sampled_from([-1, 1]), seed=SEEDS)
def test_edges_off_together_show_whole_in_the_local_offset(n, start, length, jump, scatter, sign, seed):
	# Three in a row anywhere, or the first or last two: the clock on another time there, not a late edge
	start %= n
	end = min(n, start + length)
	if end - start < (2 if start == 0 or end == n else 3):
		return
	r = np.random.default_rng(seed).uniform(-scatter, scatter, n)
	r[start:end] += sign * jump
	assert np.abs(clockfile.LocalOffset(r)).max() >= jump - scatter


# ------------------------------------------------------------------ PiecesOff

@st.composite
def pieces(draw):
	"""
	A fit's segments as the file has them, each line apart_ns off the last one's where they meet, with gaps between some:
	(fit, what each piece is off its own edges, each piece's own offset from one straight clock).
	"""
	n = draw(st.integers(1, 7))
	own = draw(st.lists(st.floats(0, 5e4).map(lambda x: round(x, 1)), min_size=n, max_size=n))
	shift = draw(st.lists(st.integers(-300_000, 300_000), min_size=n, max_size=n))
	gap = draw(st.lists(st.sampled_from([0, 0, 0, 7_000_000, 60_000_000]), min_size=n, max_size=n))
	rate = 1000 * (1 + draw(st.floats(-100, 100)) * 1e-6)
	at, segs = draw(st.integers(0, 10**9)), []
	for o, s, g in zip(own, shift, gap):
		length = draw(st.integers(20_000_000, 40_000_000))
		mid = at + length // 2
		segs.append(dict(from_board_us=at, to_board_us=at + length, board0_us=mid, lab0_ns=LAB0_NS + s + int(round(
			rate * mid)), ns_per_us=rate, n=50, rejected=0, residual_rms_ns=800.0, residual_max_ns=round(o + 100, 1),
			residual_local_ns=o))
		at += length + g
	return dict(segments=segs), np.array(own), np.array(shift, np.float64)


@given(pieces())
def test_a_piece_is_never_off_by_less_than_its_own_edges_say_and_each_disagreement_is_put_on_one_of_the_two(made):
	fit, own, shift = made
	segs, off = fit["segments"], clockfile.PiecesOff(fit)
	assert len(off) == len(segs) and (off >= own).all()
	meets = [a["to_board_us"] == b["from_board_us"] for a, b in zip(segs, segs[1:])]
	most = own.copy() # and never by more than its own edges or its neighbours explain
	for i, touching in enumerate(meets):
		apart = abs(shift[i + 1] - shift[i])
		if touching:
			less_clean = i if own[i] >= own[i + 1] else i + 1
			assert off[less_clean] >= apart - 5
			most[less_clean] = max(most[less_clean], apart)
			if i + 1 < len(meets) and meets[i + 1]:
				around = abs(shift[i + 2] - shift[i])
				assert off[i + 1] >= around - 5
				most[i + 1] = max(most[i + 1], around)
	assert (off <= most + 5).all() # 5 ns: the lines' own rounding


@given(pieces())
def test_a_file_from_before_residual_local_ns_is_never_graded_better_for_it(made):
	fit, _, _ = made
	old = dict(segments=[{k: v for k, v in s.items() if k != "residual_local_ns"} for s in fit["segments"]])
	assert (clockfile.PiecesOff(old) >= [s["residual_max_ns"] for s in fit["segments"]]).all()


# ------------------------------------------------------------------ Steps, and a ClockFile on a fit that steps

@st.composite
def honest(draw):
	"""
	A clock that never steps: stamps scattered by up to 15 us and up to 1% of them late, on a crystal that wanders slowly
	and changes its rate once by up to 3 ppm, over a minute or more, with or without a minute's gap.
	"""
	seconds = draw(st.integers(20, 1500))
	board = Board(ppm=draw(st.floats(-60, 60)), wander_ns=draw(st.floats(0, 6000)), wander_s=draw(st.floats(600, 3000)))
	change, tau, at = draw(st.floats(-3, 3)), draw(st.floats(60, 900)), draw(st.floats(0, 1)) * seconds

	def off(up):
		t = np.clip(up / 1e6 - at, 0, None)
		return change * 1e3 * (t - tau * (1 - np.exp(-t / tau)))
	gap = draw(st.none() | st.tuples(st.floats(0.1, 0.9), st.floats(6, 60)))
	drop = None if gap is None else (gap[0] * seconds * 1e6, (gap[0] * seconds + gap[1]) * 1e6)
	fit, up = stamped(board, seconds, draw(st.sampled_from([0, 800, 3000, 5000, 15_000])), draw(SEEDS),
		late=draw(st.integers(0, seconds // 170)), off=off, drop=drop)
	return fit, up


@given(honest())
def test_an_honest_clock_has_no_steps_and_its_edges_are_fit(made):
	fit, up = made
	assert fit["steps"] == []
	cf = read(fit)
	assert cf.steps == [] and all("steps" not in g["why"] for g in cf.gaps)
	_, status = cf.Lab(up)
	inside = np.zeros(len(up), bool)
	for s in fit["segments"]:
		inside |= (up >= s["from_board_us"]) & (up <= s["to_board_us"])
	assert (status[inside] == "fit").all()


@st.composite
def stepped(draw):
	"""
	A clock that steps once and stays, by an amount and at a place docs/lab-time.md says is always found: 100 us or more
	with stamps scattered by up to 5 us, 500 us or more by up to 15; where two pieces meet or inside one, except the first
	and last away from their joins. (fit, the stamps' board us, where, how much)
	"""
	jitter = draw(st.sampled_from([0, 800, 5000, 15_000]))
	size = draw(st.one_of(st.integers(100_000 if jitter < 15_000 else 500_000, 3_000_000), st.integers(3_000_000, 10**10)))
	step = size * draw(st.sampled_from([-1, 1]))
	seconds = draw(st.integers(4, 20)) * 30 + 29
	at = draw(st.one_of(st.floats(31, seconds - 61), st.integers(1, seconds // 30 - 1).flatmap(lambda j: st.floats(30 * j -
		1, 30 * j + 1)))) * 1e6
	board = Board(ppm=draw(st.floats(-60, 60)), wander_ns=draw(st.floats(0, 6000)), wander_s=draw(st.floats(600, 3000)))
	fit, up = stamped(board, seconds, jitter, draw(SEEDS), off=lambda up: step * (up > at))
	return fit, up, at, step


@given(made=stepped(), said=st.sampled_from([None, [], "gone"]))
def test_a_step_it_says_it_finds_is_found_where_it_is_and_leaves_nothing_fit(made, said):
	fit, up, at, step = made
	assert fit["steps"]
	cf = read(fit, said) # found again on reading, whatever the file says of it
	assert cf.steps and any(abs(s["at_board_us"] - at) <= 46e6 for s in cf.steps)
	for s in cf.steps:
		assert s["step_ns"] is None or abs(s["step_ns"]) > s["limit_ns"] > 0
	sizes = [s["step_ns"] for s in cf.steps if s["step_ns"] is not None]
	assert not sizes or any(abs(x - step) <= 0.1 * abs(step) + 20_000 for x in sizes)
	far = np.r_[up, up[0] - 1_000_000, up[-1] + 1_000_000, up[0] - 10_000_000, up[-1] + 10_000_000]
	lab, status = cf.Lab(far)
	assert "fit" not in status
	assert (status[-2:] == "none").all() and (lab[-2:] == clockfile.NONE_NS).all() and (status[:-2] == "gap").all()
	# Its lab times are still the lines', and one gap over all of it says why
	i = np.clip(np.searchsorted(cf.lo, up, "right") - 1, 0, len(cf.lo) - 1)
	assert np.array_equal(lab[:len(up)], cf._On(i, up))
	last = cf.fit["gaps"][-1]
	assert "its clock steps" in last["why"] and last["verified"] is False
	assert last["from_board_us"] <= far[:-2].min() and last["to_board_us"] >= far[:-2].max()


@given(n=st.integers(3, 10), where=st.integers(0, 7), size=st.integers(60_000, 2_000_000), sign=st.sampled_from([-1, 1]),
	scatter=st.integers(800, 5000), more=st.floats(1, 2.9), ppm=st.floats(-60, 60))
def test_a_step_that_only_bends_its_piece_is_found_from_the_pieces_on_either_side(n, where, size, sign, scatter, more, ppm):
	# Its line runs from the clock before the step to the clock after it, so it meets both neighbours, and scatters too little
	# more than the others to be called bent: only the pieces on either side of it disagree
	step, k, length, rate = sign * size, 1 + where % (n - 2), 30_000_000, 1000 * (1 + ppm * 1e-6)
	segs = [dict(from_board_us=i * length, to_board_us=(i + 1) * length, board0_us=i * length + length // 2, lab0_ns=LAB0_NS +
		int(round(rate * (i + 0.5) * length)) + (0 if i < k else step // 2 if i == k else step), ns_per_us=rate + (step / length
		if i == k else 0), n=50, rejected=0, residual_rms_ns=scatter * (more if i == k else 1.0)) for i in range(n)]
	found = clockfile.Steps(dict(segments=segs))
	assert found and all(abs(abs(s["step_ns"]) - size) <= 10 for s in found)
	assert any(s["at_board_us"] // length == k for s in found)
	cf = clockfile.ClockFile(dict(route="a", fits=dict(a=dict(segments=segs))))
	assert "fit" not in cf.Lab(np.arange(0, n * length, 1_000_000))[1]


@given(more=st.just(0) | st.integers(0, 60) | st.integers(0, 400), at=st.floats(0, 1), apart=st.floats(12, 75), size=st.integers(100_000, 2_000_000),
	jitter=st.sampled_from([0, 800, 5000]), sign=st.sampled_from([-1, 1]), seed=SEEDS)
def test_two_steps_close_together_do_not_hide_each_other(more, at, apart, size, jitter, sign, seed):
	# 100 us each, the same way, 12 to 75 s apart (campy pull request 824's table): each piece they bend swells the scatter
	# the other is judged by, most of all in a recording so short that these are most of its pieces. Neither step is in the
	# fit's first or last piece
	seconds = 93 + int(np.ceil(apart)) + more
	first = 31 + at * (seconds - 92 - apart)
	fit, up = stamped(Board(), seconds, jitter, seed, off=lambda up: sign * size * ((up > first * 1e6) + 1.0 * (up > (first +
		apart) * 1e6)))
	assert fit["steps"] and "fit" not in read(fit).Lab(up)[1]


@given(made=st.one_of(stepped().map(lambda m: m[0]), honest().map(lambda m: m[0])), board_us=st.integers(0, 10**9),
	lab_ns=st.integers(-10**15, 10**15))
def test_what_it_calls_a_step_does_not_depend_on_when_the_recording_was(made, board_us, lab_ns):
	moved = dict(segments=[dict(s, from_board_us=s["from_board_us"] + board_us, to_board_us=s["to_board_us"] + board_us,
		board0_us=s["board0_us"] + board_us, lab0_ns=s["lab0_ns"] + lab_ns) for s in made["segments"]])
	assert clockfile.Steps(moved) == [dict(s, at_board_us=s["at_board_us"] + board_us) for s in made["steps"]]


@given(made=stepped(), gap_s=st.floats(6, 60), before=st.booleans())
def test_a_step_hidden_in_a_gap_of_up_to_a_minute_is_found(made, gap_s, before):
	# 500 us and more (docs/lab-time.md): the board's crystal ran on through the gap
	_, up, at, step = made
	step = int(np.sign(step)) * max(abs(step), 500_000)
	drop = (at - gap_s * 1e6, at) if before else (at, at + gap_s * 1e6)
	keep = (up < drop[0]) | (up > drop[1])
	if (up[keep] < at).sum() < 12 or (up[keep] > at).sum() < 12:
		return
	board = Board()
	fit = clockfile.FitEdges(up[keep], board.Lab(up[keep]) + step * (up[keep] > at), "a")
	cf = read(fit)
	assert cf.steps and "fit" not in cf.Lab(up)[1]


@pytest.mark.parametrize("first,by", [(True, -1), (True, -2), (False, 1), (False, 2)], ids=["a pulse before the first join",
	"two before the first join", "a pulse past the last join", "two past the last join"])
def test_a_step_a_pulse_or_two_from_an_end_pieces_join_is_measured_whole(first, by):
	# Too few of the end piece's own pulses are on its far side for StepInside: it measures the step from the piece beside
	at = Board().SyncRises(sync(), 125)
	lab = Board().Lab(at)
	edge = int(np.searchsorted(at, clockfile.FitEdges(at, lab, "a")["segments"][1 if first else -1]["from_board_us"])) + by
	segs = clockfile.FitEdges(at, lab + np.where(np.arange(len(at)) >= edge, 30_000, 0), "a")["segments"]
	assert abs(segs[0 if first else -1]["residual_step_ns"] - 30_000) < 1_000


@given(board=st.builds(Board, ppm=st.floats(-60, 60), wander_ns=st.floats(0, 4000), wander_s=st.floats(600, 3000)),
	seconds=st.integers(75, 330), jitter=st.sampled_from([0, 800]), seed=st.integers(0, 2**32 - 1), first=st.booleans(),
	by=st.integers(-4, 4), size=st.floats(32, 36) | st.floats(32, 200), sign=st.sampled_from([-1, 1]))
def test_a_step_beside_the_join_of_an_end_piece_is_over_the_cameras_target(board, seconds, jitter, seed, first, by, size, sign):
	# by: how many edges past the join, which can leave one or two of a piece's edges on the far side of the step
	at = board.SyncRises(sync(), seconds)
	stamps = board.Lab(at) + np.rint(np.random.default_rng(seed).normal(0, jitter, len(at))).astype(np.int64)
	segs = clockfile.FitEdges(at, stamps, "a")["segments"]
	assume(len(segs) > 1)
	edge = int(np.searchsorted(at, segs[1 if first else -1]["from_board_us"])) + by
	fit = clockfile.FitEdges(at, stamps + np.where(np.arange(len(at)) >= edge, int(sign * size * 1000), 0), "a")
	assert clockfile.PiecesOff(fit).max() > 20_000
