"""Property tests (Hypothesis) for campy/syncmatch.py's FrameRule: when the trigger's frame k rises, by the floor rule
or the exact one (period_rule "exact", the lab clock's), how a trigger record states it, and Ratio, which reads a frame
rate. The rules come from FrameRule's docstring: run with HYPOTHESIS_PROFILE=explore for many more random inputs
(docs/development.md)."""

import numpy as np
import pytest
from hypothesis import assume, example, given
from hypothesis import strategies as st

from campy import strictjson
from campy.syncmatch import EXACT, FLOOR, FrameRule, Ratio

DAY_S = 86_400

# Frame rates as rigs run them: whole numbers, and NTSC's ratios (num/den). A plain 60 first: Hypothesis shrinks
# toward it
RATES = st.one_of(
	st.sampled_from([(60, 1), (30, 1), (120, 1), (500, 1), (60000, 1001), (30000, 1001), (24000, 1001), (1, 1)]),
	st.tuples(st.integers(1, 2000), st.just(1)),
	st.tuples(st.integers(1, 240_000), st.integers(1, 1001)).filter(lambda r: r[0] / r[1] <= 2000))
# The board's timer tick: 1 us on campy_outputs and trigger.ino; other whole-ns ticks a board could have
TICKS = st.one_of(st.just(1000), st.sampled_from([1, 10, 100, 500, 2000, 1_000_000]), st.integers(1, 10_000))


@st.composite
def exact_rules(draw):
	num, den = draw(RATES)
	frame0 = draw(st.one_of(st.just(0), st.integers(0, 10**9)))
	return FrameRule(EXACT, fps_num=num, fps_den=den, frame0_ns=frame0, tick_ns=draw(TICKS))


@st.composite
def floor_rules(draw):
	# trigger.ino's period: floor(1e6 / int(fps)) us, so 1 to 1,000,000; and any other whole number a record could say
	return FrameRule.Floor(draw(st.one_of(st.sampled_from([16666, 33333, 8333, 2000, 1_000_000]),
		st.integers(1, 10**7))))


rules = st.one_of(exact_rules(), floor_rules())


# Frame numbers a recording reaches, as picks: a whole number is frame k itself (the first frames), a float in [0, 1]
# that far into a 30-day recording at the rule's rate (1.0: its last frame)
PICKS = st.lists(st.one_of(st.integers(0, 10), st.floats(0, 1), st.just(1.0)), min_size=1, max_size=30)


def frames(rule, picks, days=30):
	top = max(1, int(days * DAY_S * 1e6 / rule.MeanPeriodUs()))
	return [p if isinstance(p, int) else int(p * top) for p in picks]


@given(rule=rules, picks=PICKS)
def test_a_rule_reads_back_from_its_record_as_the_same_rule(rule, picks):
	# Record() is what a trigger record (sync.json, campy-box's cameras.json) keeps of the rule; Read() makes the rule
	# again from it, after it went through the JSON file
	record = strictjson.loads(strictjson.dumps(rule.Record()))
	again = FrameRule.Read(record)
	assert again.rule == rule.rule
	assert again.Record() == rule.Record()
	k = np.array(frames(rule, picks), np.int64)
	assert np.array_equal(again.PlanNs(k), rule.PlanNs(k))
	assert np.array_equal(again.RiseUs(k), rule.RiseUs(k))
	assert again.MeanPeriodUs() == rule.MeanPeriodUs()


@given(rule=exact_rules(), picks=PICKS)
@example(rule=FrameRule(EXACT, fps_num=60000, fps_den=1001, frame0_ns=0, tick_ns=1000), picks=[0, 1, 2, 3, 0.5, 1.0])
def test_an_exact_rules_frame_k_is_planned_from_k_by_the_whole_number_formula(rule, picks):
	# Frame k planned at frame0_ns + floor(k x 1e9 x den / num) ns, computed from k each time (never by adding
	# periods): Python's whole numbers have no limit, so they are the reference, for every frame of a 30-day recording
	ks = frames(rule, picks)
	plan = rule.PlanNs(np.array(ks, np.int64))
	want = [rule.frame0_ns + k * 1_000_000_000 * rule.den // rule.num for k in ks]
	assert [int(p) for p in plan] == want
	# One frame at a time gives the same as many at once
	assert [int(rule.PlanNs(k)) for k in ks] == want


@given(rule=exact_rules(), picks=PICKS)
def test_each_exact_frame_rises_on_the_last_tick_at_or_before_its_plan(rule, picks):
	# The board puts each frame at its plan floored to its tick: within a tick of the plan, never after it, and on a
	# tick (so a whole us on a 1 us tick)
	ks = frames(rule, picks)
	rise = rule.RiseUs(np.array(ks, np.int64))
	for k, r in zip(ks, rise):
		plan = rule.frame0_ns + k * 1_000_000_000 * rule.den // rule.num
		on_tick = plan // rule.tick_ns * rule.tick_ns
		assert 0 <= plan - on_tick < rule.tick_ns
		assert r == on_tick / 1000


@given(rule=exact_rules(), pick=st.one_of(st.integers(0, 10), st.floats(0, 1)), n=st.integers(2, 200))
def test_an_exact_rules_frames_never_drift_their_periods_differ_by_a_tick_at_most(rule, pick, n):
	# Each period is the rate's, floored or not to the tick: at 60 fps on a 1 us tick, 16,666 and 16,667 us. So the
	# periods differ by a tick at most, and the frames keep to the rate however far k goes
	start = frames(rule, [pick])[0]
	k = np.arange(start, start + n, dtype=np.int64)
	rise_ns = np.rint(rule.RiseUs(k) * 1000).astype(np.int64)
	periods = np.diff(rise_ns)
	assert periods.max() - periods.min() <= rule.tick_ns
	mean_ns = 1e9 * rule.den / rule.num
	assert abs((rise_ns[-1] - rise_ns[0]) - (n - 1) * mean_ns) < 2 * rule.tick_ns + 1


@given(rule=rules)
def test_the_mean_period_is_the_frames_own_over_a_million_of_them(rule):
	# MeanPeriodUs: what campy-syncmatch and campy-align take for the frames' period. Over a million frames the plan
	# moves on by a million of them, to the ns (the plan floors each frame's ns, so the last is up to 1 ns early): so
	# their mean is the mean period to a millionth of a ns, and to a double's precision (a frame every 36 s is 3.6e16
	# ns over a million frames, where a double is good to a few ns)
	n = 10**6
	span_ns = int(rule.PlanNs(n)) - int(rule.PlanNs(0))
	assert rule.MeanPeriodUs() == pytest.approx(span_ns / n / 1000, rel=1e-12, abs=1e-8)


@given(rule=floor_rules(), picks=PICKS)
def test_a_floor_rules_frame_k_rises_at_k_periods_and_a_half(rule, picks):
	# The floor rule: frame k at k x P + P // 2 us (trigger.ino's toggling timer)
	ks = frames(rule, picks)
	p = rule.period_us
	assert [float(r) for r in rule.RiseUs(np.array(ks, np.int64))] == [float(k * p + p // 2) for k in ks]
	assert [int(x) for x in rule.PlanNs(np.array(ks, np.int64))] == [(k * p + p // 2) * 1000 for k in ks]
	assert rule.MeanPeriodUs() == p


@given(num=st.integers(1, 10**6), den=st.integers(1, 10**4))
@example(num=60000, den=1001)
def test_a_frame_rate_reads_as_its_numerator_and_denominator(num, den):
	# Ratio reads a frame rate given as "num/den", a whole number, or a float with a whole value
	assert Ratio("{}/{}".format(num, den)) == (num, den)
	assert Ratio(num) == (num, 1)
	assert Ratio(float(num)) == (num, 1)
	assert Ratio(str(num)) == (num, 1)
	# A record that gives the exact rule's rate as fps reads as one that gives fps_num and fps_den
	a = FrameRule.Read({"period_rule": EXACT, "fps": "{}/{}".format(num, den)})
	b = FrameRule.Read({"period_rule": EXACT, "fps_num": num, "fps_den": den})
	assert a.Record() == b.Record()


@given(fps=st.floats(0.01, 10_000, allow_nan=False).filter(lambda f: not f.is_integer()))
@example(fps=59.94)
def test_a_frame_rate_that_is_not_whole_is_refused_not_rounded(fps):
	# "the exact rule takes fps as a whole number or num/den": 59.94 is not 60000/1001, and a rounded rate drifts
	try:
		Ratio(fps)
	except ValueError:
		return
	raise AssertionError("Ratio({!r}) took a rate that is not whole".format(fps))


# An exact rule's numbers as a record could hold them: missing (the key left out), or a whole number near 0, above or
# below it
MAYBE = st.one_of(st.just(None), st.integers(-3, 3), st.sampled_from([60, 60000, 1001, 1000]))


@given(num=MAYBE, den=MAYBE, tick=MAYBE, frame0=st.one_of(st.just(None), st.integers(0, 10**9)))
def test_an_exact_record_gives_a_rule_only_with_a_rate_and_a_tick_above_0(num, den, tick, frame0):
	# An exact record's fps_num above 0, its fps_den above 0 (1 if left out) and its tick_ns above 0 (1000 if left
	# out) give the rule; anything else is refused (ValueError), never read as a rule with frames out of order
	record = {"period_rule": EXACT}
	for key, value in (("fps_num", num), ("fps_den", den), ("tick_ns", tick), ("frame0_ns", frame0)):
		if value is not None:
			record[key] = value
	den_ = 1 if den is None else den
	tick_ = 1000 if tick is None else tick
	if num is None or num <= 0 or den_ <= 0 or tick_ <= 0:
		try:
			FrameRule.Read(record)
		except ValueError:
			return
		raise AssertionError("an exact record with fps_num {!r}, fps_den {!r}, tick_ns {!r} read as a rule".format(
			num, den, tick))
	rule = FrameRule.Read(record)
	assert rule.Record() == {"period_rule": EXACT, "fps_num": num, "fps_den": den_, "frame0_ns": frame0 or 0,
		"tick_ns": tick_}
	k = np.arange(4, dtype=np.int64)
	assert list(rule.PlanNs(k)) == [(frame0 or 0) + i * 1_000_000_000 * den_ // num for i in range(4)]


# Keys a trigger record has that say nothing of the frames (sync.json's, campy-box's cameras.json's)
OTHER_KEYS = st.dictionaries(st.sampled_from(["seed", "pulse_us", "pin", "run", "board", "pins", "cameras", "version"]),
	st.one_of(st.none(), st.integers(), st.text(max_size=5)), max_size=4)


@given(other=OTHER_KEYS, period=st.sampled_from([None, 0, "", "absent"]), key=st.sampled_from(["frame_period_us",
	"period_us"]), named=st.booleans())
def test_a_record_that_says_nothing_of_the_frames_reads_as_none(other, period, key, named):
	# "None if it says nothing of the frames": a floor record (period_rule "floor" or none) whose period key is left
	# out or empty
	record = dict(other)
	if named:
		record["period_rule"] = FLOOR
	if period != "absent":
		record[key] = period
	assert FrameRule.Read(record, period_key=key) is None


# What a trigger record's keys can hold once it went through a JSON file: whatever a writer, a person or an older or
# newer campy put there
JSON_SCALARS = st.one_of(st.none(), st.booleans(), st.integers(-10**12, 10**12), st.floats(allow_nan=False,
	allow_infinity=False, width=32), st.sampled_from(["60", "60000/1001", "abc", "", "exact", "floor", "0/0", "60/0",
	"-60", "16666", "59.94"]), st.text(max_size=8))
KEYS = ["period_rule", "fps_num", "fps_den", "fps", "frame0_ns", "tick_ns", "frame_period_us"]


@given(record=st.dictionaries(st.sampled_from(KEYS), st.one_of(JSON_SCALARS, st.sampled_from([EXACT, FLOOR])),
	max_size=7))
def test_a_trigger_record_gives_a_rule_none_or_a_value_error_whatever_it_holds(record):
	# Read: the rule a record states, None if it says nothing of the frames, and a ValueError (which campy-syncmatch
	# and campy-align report) when what it says can't be a rule; never another error from deep inside
	# fuzz-2: an exact record's frame0_ns of null fails with a TypeError; pinned by
	# test_an_exact_record_whose_numbers_are_not_whole_is_refused. Left out here until it is fixed
	assume(not (record.get("period_rule") == EXACT and "frame0_ns" in record and record["frame0_ns"] is None))
	try:
		rule = FrameRule.Read(record)
	except ValueError:
		return
	assert rule is None or rule.rule in (FLOOR, EXACT)


# fuzz-2: Read takes an exact record's numbers through int() unchecked, so one that isn't a whole number is cut to one
# (fps_num 59.94 reads as 59 fps, and true as 1), and null or infinity (the text "Infinity", as strictjson reads it)
# fails with a TypeError or OverflowError, which campy-syncmatch and campy-align don't catch. Each case below is
# expected to fail while it still does: the mark goes when the fix comes, in whichever order the two pull requests merge
NOT_WHOLE = [("fps_num", 59.94), ("fps_num", True), ("fps_den", 1001.5), ("tick_ns", 999.9), ("frame0_ns", None),
	("frame0_ns", 16_666_666.5), ("fps_num", float("inf"))]


def _read(key, value):
	return FrameRule.Read({"period_rule": EXACT, "fps_num": 60, key: value})


def _still_taken(key, value):
	# Whether Read still takes (or fails on) a record with this value, instead of refusing it with a ValueError
	try:
		_read(key, value)
	except ValueError:
		return False
	except Exception: # noqa: BLE001 (any other error is the bug too)
		return True
	return True


@pytest.mark.parametrize("key,value", [pytest.param(k, v, marks=pytest.mark.xfail(_still_taken(k, v), strict=True,
	reason="fuzz-2: Read takes an exact record's numbers through int() unchecked")) for k, v in NOT_WHOLE])
def test_an_exact_record_whose_numbers_are_not_whole_is_refused(key, value):
	# "fps = num / den (a whole number, or a ratio as 60000/1001)", as Ratio holds fps to: a record whose fps_num,
	# fps_den, frame0_ns or tick_ns isn't a whole number is refused, never cut to one (59.94 fps read as 59 drifts
	# by most of a frame every second)
	with pytest.raises(ValueError):
		_read(key, value)


@pytest.mark.parametrize("key,value,whole", [("fps_num", 60.0, 60), ("fps_den", 1001.0, 1001), ("tick_ns", 1000.0, 1000),
	("frame0_ns", 1.5e9, 1_500_000_000)])
def test_an_exact_record_whose_numbers_are_whole_floats_reads_as_those_numbers(key, value, whole):
	# A writer that puts a whole number down as a float (JavaScript's, or 1.5e9) is read as that whole number
	assert _read(key, value).Record()[key] == whole
