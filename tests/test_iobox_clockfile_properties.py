"""Property tests (Hypothesis) for campy/iobox/clockfile.py, iobox-clock.json: route b's fit of a board's PPS stamps
(FitRouteB, FitEdges) read back through ClockFile.Lab, the file written and read again (Write, Read), the refusal
when the kernel's TAI offset isn't 37 s and valid, and a clock file and a refused note never side by side whatever
order the box writes and campy saves them in (a state machine). The rules come from the module's docstring: run with
HYPOTHESIS_PROFILE=explore for many more random inputs (docs/development.md)."""

import json
import os
import shutil
import tempfile

import numpy as np
import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from campy import strictjson
from campy.iobox import clockfile as cf

S = 1_000_000_000 # ns in a second
TOL_NS = 2_000 # the board stamps on a 1 us timer: each stamp up to 1 us early, and the fit's line through them

# Lab seconds as PTP counts them now (TAI, 2026 to 2040): 19 digits of ns, past what a double holds exactly
LAB_SECONDS = st.integers(1_766_000_000, 2_210_000_000)
# A crystal's rate error: under 100 ppm (labsync.OFF_RATE_PPM's note); the board's counter is us
PPM = st.floats(-100, 100, allow_nan=False)
# Where the PPS source puts its pulse off the whole second (usually 0)
PPS_OFFSET = st.one_of(st.just(0), st.integers(-200_000_000, 200_000_000))
# How far off the Pi's own time is when it names a stamp's second: anything under half a second (it names the
# second, nothing more)
NAMING_ERROR = st.integers(-499_999_999, 499_999_999)


@st.composite
def pps_runs(draw, min_n=5, max_n=150, steps=st.sampled_from([1, 1, 1, 1, 2, 3])):
	"""
	A board's PPS stamps, with what campy should make of them: (pps_board_us on the board's own counter, the Pi's
	names for them, t0_board_us, pps_offset_ns, each stamp's recording board us, each one's true lab ns). The seconds
	come one after another, with now and then one or two missing (not enough for a gap: route b's is 3.5 s).
	"""
	n = draw(st.integers(min_n, max_n))
	step = draw(st.lists(steps, min_size=n - 1, max_size=n - 1))
	seconds = draw(LAB_SECONDS) + np.r_[0, np.cumsum(step)].astype(np.int64)
	offset = draw(PPS_OFFSET)
	lab = seconds * S + offset
	rate_ns_per_us = 1000 * (1 + draw(PPM) * 1e-6)
	first_us = draw(st.integers(-3_000_000, 3_000_000)) # recording board us of the first stamp: may be before time 0
	t0 = draw(st.integers(0, 10**10)) # the board's own counter at the recording's time 0
	exact = first_us + (lab - lab[0]) / rate_ns_per_us
	board = np.floor(exact).astype(np.int64) # the board's 1 us timer stamps each rise
	named = lab + np.array(draw(st.lists(NAMING_ERROR, min_size=n, max_size=n)), np.int64)
	return board + t0, named, t0, offset, board, lab


def clock(fit):
	# A ClockFile through route b's fit, as campy-labsync reads one
	return cf.ClockFile({"route": "b", "fits": {"b": fit}})


@given(run=pps_runs())
def test_route_b_names_each_pps_second_and_puts_its_stamp_back_on_lab_time(run):
	# Each stamp is named the lab second the Pi is within half a second of, so the fit through them puts every stamp
	# back on its second (to the board's 1 us), on a line ("fit"), with nothing rejected and no gap
	pps_board_us, named, t0, offset, board, lab = run
	fit = cf.FitRouteB(pps_board_us, named, t0_board_us=t0, pps_offset_ns=offset)
	assert fit["problem"] is None
	assert fit["inputs"]["misnamed"] == 0
	assert fit["rejected"]["count"] == 0
	assert fit["gaps"] == []
	got, status = clock(fit).Lab(board)
	assert list(status) == ["fit"] * len(board)
	assert np.abs(got - lab).max() <= TOL_NS


@st.composite
def misnamed_runs(draw):
	"""
	A run of PPS stamps (each a second after the last) where the Pi was late by half a second or more naming some:
	each of those names the next second, which the next stamp names too. (run as pps_runs gives it, the misnamed
	stamps' indexes)
	"""
	run = draw(pps_runs(min_n=12, max_n=80, steps=st.just(1)))
	pps_board_us, named, t0, offset, board, lab = run
	n = len(board)
	picks = sorted(draw(st.sets(st.integers(1, n - 3), min_size=1, max_size=4)))
	late = [i for j, i in enumerate(picks) if j == 0 or i - picks[j - 1] >= 3]
	named = named.copy()
	for i in late:
		named[i] = lab[i] + draw(st.integers(500_000_000, 999_999_999))
	return (pps_board_us, named, t0, offset, board, lab), late


@given(misnamed=misnamed_runs(), data=st.data())
def test_two_stamps_named_the_same_second_are_both_set_aside_whatever_order_they_come_in(misnamed, data):
	# A stamp named the same lab second as another: neither can be trusted, so both are set aside and counted as
	# misnamed, and the fit through the rest still puts every stamp, theirs too, on lab time. The stamps' order in
	# the box's list changes nothing
	(pps_board_us, named, t0, offset, board, lab), late = misnamed
	fit = cf.FitRouteB(pps_board_us, named, t0_board_us=t0, pps_offset_ns=offset)
	assert fit["inputs"]["misnamed"] == 2 * len(late)
	aside = sorted(r["board_us"] for r in fit["rejected"]["edges"] if r["why"].startswith("named the same lab second"))
	assert aside == sorted(int(board[j]) for i in late for j in (i, i + 1))
	assert sum(s["n"] for s in fit["segments"]) == len(board) - 2 * len(late)
	got, status = clock(fit).Lab(board)
	assert list(status) == ["fit"] * len(board)
	assert np.abs(got - lab).max() <= TOL_NS
	order = np.array(data.draw(st.permutations(range(len(board)))))
	assert cf.FitRouteB(pps_board_us[order], named[order], t0_board_us=t0, pps_offset_ns=offset) == fit


@given(run=pps_runs(min_n=30, max_n=80, steps=st.just(1)), at=st.integers(8, 20), length=st.integers(1, 2),
	state=st.sampled_from(["holdover", "freerun"]))
def test_a_holdover_window_cuts_the_fit_and_its_edges_are_left_out(run, at, length, state):
	# Stamps while the time source was in holdover (a window of TAI ns) are left out of the fit, and the window cuts
	# the stretch there, even when it is too short for a gap of its own: the gap names the window's state, and the
	# stamps left out are still put on lab time, but bridged ("gap": not verified), never on a stretch's line ("fit")
	pps_board_us, named, t0, offset, board, lab = run
	window = {"from_tai_ns": int(lab[at]) - S // 10, "to_tai_ns": int(lab[at + length - 1]) + S // 10, "state": state,
		"source": "ptp4l"}
	fit = cf.FitRouteB(pps_board_us, named, holdover=[window], t0_board_us=t0, pps_offset_ns=offset)
	assert fit["problem"] is None and fit["rejected"]["count"] == 0
	assert sum(s["n"] for s in fit["segments"]) == len(board) - length
	assert [(g["from_board_us"], g["to_board_us"], g["from_tai_ns"], g["to_tai_ns"]) for g in fit["gaps"]] == \
		[(int(board[at - 1]), int(board[at + length]), int(lab[at - 1]), int(lab[at + length]))]
	assert fit["gaps"][0]["why"].startswith("the time source in {} from ".format(state))
	got, status = clock(fit).Lab(board)
	assert list(status) == ["gap" if at <= i < at + length else "fit" for i in range(len(board))]
	assert np.abs(got - lab).max() <= TOL_NS


@given(a=pps_runs(max_n=40), b=pps_runs(max_n=40), missing_s=st.integers(5, 600))
def test_a_gap_between_two_stretches_is_named_bridged_and_never_reached_into(a, b, missing_s):
	# Two stretches of one board's PPS, with missing_s seconds of stamps missing between them (more than route b's
	# 3.5 s gap): the gap is named between them, and a board time anywhere inside it, 1 us from a stretch too, is
	# bridged ("gap") between their ends' lab times, never "fit". A board time within REACH_S before the first stretch
	# or after the last is on that one's line ("fit"), and one far outside both has no lab time ("none", NONE_NS). The
	# board's clock ran on through the gap, so its two sides are never taken for a step
	_, named_a, t0, offset, board_a, lab_a = a
	rate = (lab_a[-1] - lab_a[0]) / max(1, board_a[-1] - board_a[0]) if len(lab_a) > 1 else 1000.0
	_, named_b_err, _, _, board_b, _ = b
	# The second stretch on the same clock: its seconds after the first's last, plus missing_s
	first_b = (lab_a[-1] - offset) // S + missing_s + 1
	seconds_b = first_b + (np.arange(len(board_b)) + np.r_[0, np.cumsum(np.diff(board_b) // 900_000 - 1)].clip(0))
	lab_b = seconds_b * S + offset
	board_b = np.floor(board_a[-1] + (lab_b - lab_a[-1]) / rate).astype(np.int64)
	named_b = lab_b + (named_b_err - (named_b_err // S) * S - S // 2).clip(-S // 2 + 1, S // 2 - 1)
	board = np.r_[board_a, board_b]
	fit = cf.FitRouteB(board + t0, np.r_[named_a, named_b], t0_board_us=t0, pps_offset_ns=offset)
	assert fit["problem"] is None
	assert [(g["from_board_us"], g["to_board_us"], g["from_tai_ns"], g["to_tai_ns"]) for g in fit["gaps"]] == \
		[(int(board_a[-1]), int(board_b[0]), int(lab_a[-1]), int(lab_b[0]))]
	assert fit["gaps"][0]["why"].startswith("no edges for ") and fit["gaps"][0]["verified"] is False
	c = clock(fit)
	assert c.steps == []
	reach = int(cf.REACH_S * 1e6)
	first, end_a, start_b, last = (int(x) for x in (board_a[0], board_a[-1], board_b[0], board_b[-1]))
	inside = np.array([end_a + 1, end_a + reach // 2, (end_a + start_b) // 2, start_b - reach // 2, start_b - 1], np.int64)
	got, status = c.Lab(inside)
	assert list(status) == ["gap"] * len(inside)
	assert np.abs(got - (lab_a[-1] + (inside - end_a) * rate)).max() <= TOL_NS
	got, status = c.Lab(np.array([first - reach // 2, end_a, start_b, last + reach // 2], np.int64))
	assert list(status) == ["fit"] * 4
	assert np.abs(got - np.array([lab_a[0] - reach // 2 * rate, lab_a[-1], lab_b[0], lab_b[-1] + reach // 2 * rate])).max() \
		<= TOL_NS
	got, status = c.Lab(np.array([first - 3 * reach, last + 3 * reach], np.int64))
	assert list(status) == ["none"] * 2 and list(got) == [cf.NONE_NS] * 2


# Names a person gives a box or a recording's folder: brackets, spaces, accents, other scripts, a backslash, quotes,
# and words a JSON reader could take for something else. A plain name first: Hypothesis shrinks toward it
NAMES = st.one_of(st.sampled_from(["box1", "DoublePoke box", "M12 [ChR2]", "day 1 (pilot)", "Ratón_03", "日本語",
	"a\\b", 'say "hi"', "", "null", "true", "0", "NaN", "Infinity", "-Infinity", "x" * 300]),
	st.text(max_size=20))
# fuzz-1: free text that is exactly "NaN", "Infinity" or "-Infinity" reads back as a number (Read loads with
# strictjson, which turns that text into the float); test_free_text_that_spells_a_number_reads_back_as_text pins it.
# Left out of the other tests' free text until it is fixed
TEXT_NOT_A_NUMBER = NAMES.filter(lambda s: s not in strictjson.TEXT)
JSON_VALUES = st.recursive(st.one_of(st.none(), st.booleans(), st.integers(-2**63, 2**63 - 1), st.floats(),
	TEXT_NOT_A_NUMBER), lambda inner: st.one_of(st.lists(inner, max_size=3), st.dictionaries(st.text(max_size=6), inner,
	max_size=3)), max_leaves=8)


@st.composite
def holdovers(draw, lab0):
	out = []
	for _ in range(draw(st.integers(0, 3))):
		start = lab0 + draw(st.integers(-10**12, 10**12))
		out.append({"from_tai_ns": start, "to_tai_ns": start + draw(st.integers(0, 10**11)),
			"state": draw(st.sampled_from(["holdover", "freerun", "not locked"])),
			"source": draw(st.one_of(st.none(), st.sampled_from(["ptp4l", "phc2sys", "ESP32-P4"])))})
	return out


# Which recording a clock file is for: time 0 on the board's own counter, and its sync line's seed (route a's fit was
# matched to that line). For the tests that are about something else: a file that doesn't say is refused from #827 on
RECORDING = {"sync_seed": 7, "t0_board_us": 5_000_000}

_FIT = None


def a_fit():
	# One real fit for the file tests (they test the file, not the fit): made once
	global _FIT
	if _FIT is None:
		seconds = 1_766_000_000 + np.arange(80, dtype=np.int64)
		lab = seconds * S
		board = np.floor((lab - lab[0]) / 1000.02).astype(np.int64)
		_FIT = cf.FitRouteB(board, lab + 123_456, t0_board_us=0)
	return _FIT


@given(box=TEXT_NOT_A_NUMBER, folder=TEXT_NOT_A_NUMBER, seed=st.one_of(st.none(), st.integers(0, 2**63 - 1)),
	t0=st.integers(-2**62, 2**62), written=st.one_of(st.none(), st.integers(0, 2**63 - 1)),
	extra=st.dictionaries(st.text(min_size=1, max_size=8).filter(lambda k: k != "kind"), JSON_VALUES, max_size=4),
	kind=st.sampled_from(cf.SOURCES), data=st.data())
@example(box="null", folder="0", seed=None, t0=0, written=None, extra={"grandmaster": "true"}, kind="ptp", data=None)
@example(box="box1", folder="x", seed=None, t0=0, written=None, extra={"offset_ns": float("nan"),
	"drift": float("inf"), "x": [float("-inf"), 1.5]}, kind="ptp", data=None)
def test_a_clock_file_reads_back_as_written(box, folder, seed, t0, written, extra, kind, data):
	# Write's record is what Read gives back, every whole number of it exact (lab ns past 2^53), every name and free
	# text as written, every number that isn't finite as null (strict JSON: no NaN or infinity, as a number or as
	# text); and the board times go on lab time the same from the file as from the record
	fit = a_fit()
	holdover = data.draw(holdovers(fit["segments"][0]["lab0_ns"])) if data is not None else []
	time_source = dict(extra, kind=kind)
	with tempfile.TemporaryDirectory() as tmp:
		record = cf.Write(tmp, box, {"b": fit}, "b", 37, True, time_source,
			recording={"sync_seed": seed, "t0_board_us": t0, "folder": folder}, holdover=holdover,
			written_tai_ns=written)
		read = cf.Read(tmp)
		assert read.data == record
		with open(os.path.join(tmp, cf.FILE), encoding="utf-8") as f:
			plain = json.load(f, parse_constant=lambda c: pytest.fail("{} in the file".format(c)))
		assert not [v for v in leaves(plain) if isinstance(v, float) and not np.isfinite(v) or
			isinstance(v, str) and v in strictjson.TEXT]
		assert read.data["box"] == str(box)
		assert read.data["recording"]["folder"] == folder
		board = np.array([-5_000_000, 0, 1, 40_000_000, 79_000_000, 90_000_000], np.int64)
		for a, b in zip(read.Lab(board), cf.ClockFile(record).Lab(board)):
			assert list(a) == list(b)


def leaves(x):
	if isinstance(x, dict):
		return [v for k in x for v in leaves(x[k])]
	if isinstance(x, list):
		return [v for i in x for v in leaves(i)]
	return [x]


@given(use=st.sampled_from(cf.ROUTES), shift_ns=st.integers(1, 10**9))
def test_a_clock_file_with_both_routes_reads_through_the_one_asked_for(use, shift_ns):
	# A file with both routes' fits puts board times on lab time through the route it names, or through the one
	# Read is asked for (route=)
	fit_b = a_fit()
	seg = fit_b["segments"][0]
	board = np.arange(0, 80_000_000, 1_000_000, dtype=np.int64)
	lab = seg["lab0_ns"] + np.rint(seg["ns_per_us"] * (board - seg["board0_us"])).astype(np.int64) + shift_ns
	fits = {"a": cf.FitEdges(board, lab, "a"), "b": fit_b}
	probe = np.array([0, 1, 12_345_678, 79_000_000], np.int64)
	with tempfile.TemporaryDirectory() as tmp:
		cf.Write(tmp, "box", fits, use, 37, True, {"kind": "ptp"}, recording=RECORDING)
		for route in (None,) + cf.ROUTES:
			c = cf.Read(tmp, route=route)
			want = cf.ClockFile({"route": route or use, "fits": {route or use: fits[route or use]}}).Lab(probe)
			assert c.route == (route or use)
			assert [list(x) for x in c.Lab(probe)] == [list(x) for x in want]


@given(route=st.sampled_from(cf.ROUTES), kind=st.sampled_from(cf.SOURCES), windows=st.lists(st.tuples(st.integers(-10, 90),
	st.integers(0, 40)), max_size=3))
def test_nothing_a_file_says_was_off_lab_time_reads_fit(route, kind, windows):
	# A file's own time source and its holdover windows are gone by, also where its fit wasn't cut at them. The windows are
	# route a's, the Pi's own lock: route b's fit has its own
	board = np.arange(0, 80_000_000, 1_000_000, dtype=np.int64)
	lab = 1_797_786_000_000_000_000 + board * 1000
	held = [dict(from_tai_ns=int(lab[0]) + a * 10**9, to_tai_ns=int(lab[0]) + (a + n) * 10**9) for a, n in windows]
	with tempfile.TemporaryDirectory() as tmp:
		cf.Write(tmp, "box", {route: cf.FitEdges(board, lab, route)}, route, 37, True, {"kind": kind}, recording=RECORDING,
			holdover=held)
		got, status = cf.Read(tmp).Lab(board)
	inside = np.array([any(w["from_tai_ns"] <= t <= w["to_tai_ns"] for w in held) for t in got])
	sound = kind == "ptp" or (route == "b" and kind == "ntp")
	assert np.array_equal(status == "fit", ~inside if sound and route == "a" else np.full(len(board), sound))
	assert set(status) <= {"fit", "gap"} and np.abs(got - lab).max() <= 2 # with its lab time all the same


@given(version=st.sampled_from(["iobox-clock/0", "iobox-clock/2", "iobox-clock/10", "iobox-clock/1.0", "iobox-clock/1.1",
	"iobox-clock/11"]))
def test_a_clock_file_of_another_version_is_refused_not_misread(version):
	# "format iobox-clock/1": a file of any other version is refused (ClockFileError: update campy), never read as one
	with tempfile.TemporaryDirectory() as tmp:
		record = cf.Write(tmp, "box", {"b": a_fit()}, "b", 37, True, {"kind": "ptp"}, recording=RECORDING)
		with open(os.path.join(tmp, cf.FILE), "w", encoding="utf-8") as f:
			f.write(cf.Text(dict(record, format=version)))
		with pytest.raises(cf.ClockFileError) as e:
			cf.Read(tmp)
		assert version in str(e.value)


def _text_back(box="NaN", folder="Infinity", note="-Infinity"):
	# Whether a clock file with this free text reads back as written
	with tempfile.TemporaryDirectory() as tmp:
		record = cf.Write(tmp, box, {"b": a_fit()}, "b", 37, True, {"kind": "ptp", "note": note},
			recording=dict(RECORDING, folder=folder))
		return cf.Read(tmp).data == record


# Expected to fail while fuzz-1 is there: the mark goes when the fix comes, in whichever order the pull requests merge
@pytest.mark.xfail(not _text_back(), strict=True, reason="fuzz-1: Read turns free text that spells NaN or infinity "
	"into a number")
def test_free_text_that_spells_a_number_reads_back_as_text():
	# A box named "NaN", a recording folder named "Infinity", a time source's note "-Infinity": written as that text,
	# so read back as that text
	assert _text_back()


@given(offsets=st.lists(st.sampled_from([37, 36, 38, 0, -37, 10]), min_size=1, max_size=4),
	valid=st.sampled_from([True, False, None, 1, "true", "yes"]))
def test_a_clock_file_is_written_only_with_the_kernels_tai_offset_37_s_and_valid(offsets, valid):
	# Write refuses (ClockFileError, and writes nothing) unless every TAI offset is 37 s and marked valid (True, not
	# merely truthy): a box whose offset is unset would stamp UTC and call it lab time
	ok = all(o == 37 for o in offsets) and valid is True
	with tempfile.TemporaryDirectory() as tmp:
		try:
			cf.Write(tmp, "box", {"b": a_fit()}, "b", offsets if len(offsets) > 1 else offsets[0], valid,
				{"kind": "ptp"}, recording=RECORDING)
		except cf.ClockFileError:
			assert not ok
			assert os.listdir(tmp) == []
		else:
			assert ok
			assert os.listdir(tmp) == [cf.FILE]


class TheBoxAndCampyWriteInAnyOrder(RuleBasedStateMachine):
	"""
	The box writes a clock file (Write) or a refused note (WriteRefused) for a recording, as often as it likes, and
	campy saves what the box sends (Save). Whatever the order: a clock file and a refused note never stand side by
	side, Read gives the last one written (a ClockFile, or ClockFileError carrying the note as .refused), and a text
	that is neither is refused with nothing saved.
	"""

	@initialize()
	def start(self):
		self.folder = tempfile.mkdtemp()
		self.last = None # the model: ("clock" or "refused", box name) of the last one written or saved

	@rule(box=TEXT_NOT_A_NUMBER, by_file=st.booleans())
	def box_writes_a_clock_file(self, box, by_file):
		# Write's path: the recording's folder, or the file itself (there already or not)
		path = os.path.join(self.folder, cf.FILE) if by_file else self.folder
		cf.Write(path, box, {"b": a_fit()}, "b", 37, True, {"kind": "ptp"}, recording=RECORDING)
		self.last = ("clock", box)

	@rule(box=TEXT_NOT_A_NUMBER, reason=st.text(max_size=30),
		raw=st.one_of(st.none(), NAMES))
	def box_writes_a_refused_note(self, box, reason, raw):
		cf.WriteRefused(self.folder, box, reason, 0, False, 1_766_000_000 * S, raw)
		self.last = ("refused", box)

	@rule(box=TEXT_NOT_A_NUMBER, refused=st.booleans())
	def campy_saves_what_the_box_sent(self, box, refused):
		if refused:
			text = cf.Text(cf.Refusal(box, "the kernel's TAI offset is 0 s", 0, False, 1_766_000_000 * S, None))
		else:
			text = cf.Text(cf.Record(box, {"b": a_fit()}, "b", 37, True, {"kind": "ntp"}, recording=RECORDING))
		path = cf.Save(self.folder, text)
		assert os.path.basename(path) == (cf.REFUSED_FILE if refused else cf.FILE)
		self.last = ("refused" if refused else "clock", box)

	@rule(text=st.one_of(st.text(max_size=40), st.sampled_from(["{}", "[]", '{"format": "iobox-clock/2"}',
		'{"format": "iobox-clock/1"}', "null", '{"format": "iobox-clock/1", "route": "c", "fits": {}, '
		'"tai_offset": {}, "time_source": {}}'])))
	def campy_is_sent_something_else(self, text):
		before = sorted(os.listdir(self.folder))
		with pytest.raises(cf.ClockFileError):
			cf.Save(self.folder, text)
		assert sorted(os.listdir(self.folder)) == before

	@invariant()
	def one_file_at_most_and_read_gives_the_last(self):
		names = set(os.listdir(self.folder))
		assert not {cf.FILE, cf.REFUSED_FILE} <= names
		assert not any(n.endswith(".partial") for n in names)
		if self.last is None:
			assert not names & {cf.FILE, cf.REFUSED_FILE}
			with pytest.raises(cf.ClockFileError):
				cf.Read(self.folder)
			return
		kind, box = self.last
		if kind == "clock":
			assert cf.Read(self.folder).data["box"] == box
		else:
			with pytest.raises(cf.ClockFileError) as e:
				cf.Read(self.folder)
			assert e.value.refused["box"] == box

	def teardown(self):
		shutil.rmtree(self.folder, ignore_errors=True)


TestTheBoxAndCampyWriteInAnyOrder = TheBoxAndCampyWriteInAnyOrder.TestCase
