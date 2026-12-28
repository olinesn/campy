"""
Property tests (Hypothesis) for campy/labsync.py (campy-labsync): no stream of a recording is ever put on the wrong lab
time silently. The rules come from its docstrings and docs/lab-time.md: how a stream is graded, over its whole length and
in its worst stretch; which clock file and which camera's start it trusts; which streams it takes; and that labclock.json
never stands beside a file it contradicts, wherever a run is stopped (a state machine). Recordings are simulated
(labclock_sim), with campy's own writers for the files. Run with HYPOTHESIS_PROFILE=explore for many more random inputs
(docs/development.md).

Left out, as docs/lab-time.md says they don't show: a step or lost samples between a stream's first two or last two
pulses, and a fault that puts times off by no more than 1.2 times the target. Also a step of the box's clock under 40 us
with only two pulses on one side of it, which one late pulse would look like, and one under 30 us anywhere: the grading finds
nearly all of those, not every one.
"""

import contextlib, copy, csv, errno, functools, json, math, os, pathlib, shutil, string, tempfile, unicodedata

import numpy as np
import pytest
from hypothesis import assume, example, given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from campy import align, labsync, strictjson, syncmatch
from campy.iobox import clockfile
from campy.trigger import trigger
from labclock_sim import LAB0_NS, Board, RealSyncJson
from test_align import HOST0, triggered_camera
from test_triggercheck import STEADY, box_record
from test_triggercheck import camera as camera_on

T0 = 7_204_113_902
DELAY_NS = 2500
SEEDS = st.integers(0, 2**32 - 1)
KINDS = st.sampled_from(labsync.KINDS)
GRADED = st.sampled_from([k for k in labsync.KINDS if k != "other"])
RATES = {"audio": 25_000, "openephys": 30_000, "ni": 32_000, "onebox": 30_300, "imec": 30_000}
JSON_VALUES = st.recursive(st.none() | st.booleans() | st.integers(-5, 5) | st.floats() | st.integers(-10**400, 10**400) |
	st.text(max_size=5) | st.sampled_from(["CamA", "NaN", "ready before the trigger", "arrival times"]),
	lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=5), inner, max_size=3), max_leaves=5)


@functools.lru_cache(None)
def sync():
	with tempfile.TemporaryDirectory() as folder: # campy-acquire's own sync.json, with the board's counter as campy-box adds
		return dict(RealSyncJson(folder), t0_board_us=T0)


def read(fit):
	"""The box's fit as campy-labsync reads it: from the text of the box's file."""
	return clockfile.ClockFile(json.loads(clockfile.Text(clockfile.Record("rig-box", {fit["route"]: fit}, fit["route"], 37,
		True, {"kind": "ptp"}, recording={"t0_board_us": T0, "sync_seed": sync()["seed"]}))))


def box(board, seconds, jitter_ns, seed, off=None, from_s=0.0):
	"""The box's clock from the Pi's stamps from from_s on, scattered by jitter_ns, and off(board us) ns off."""
	stamps, up = board.PiStamps(sync(), seconds, delay_ns=DELAY_NS, jitter_ns=jitter_ns, seed=seed)
	if off is not None:
		stamps = stamps + np.rint(off(up)).astype(np.int64)
	came = up >= from_s * 1e6
	return read(clockfile.FitEdges(up[came], stamps[came] + 37 * 10**9 - DELAY_NS, "a"))


def camera(folder, cf, seconds, fps=2):
	"""A camera's frames, fps a second for seconds, by campy-labsync: (its record, its rows)."""
	rule_ = syncmatch.FrameRule.Floor(16_666)
	trig = np.arange(1, seconds * 60 - 1, 60 // fps)
	os.makedirs(os.path.join(folder, "CamA"), exist_ok=True)
	with open(os.path.join(folder, "CamA", "aligned.csv"), "w", newline="") as f:
		w = csv.writer(f)
		w.writerow(["frame", "trigger"])
		w.writerows(zip(range(len(trig)), trig))
	with open(os.path.join(folder, "alignment.json"), "w") as f:
		json.dump(dict(ready_before_trigger=["CamA"], starts_from="CamA", cameras=dict(CamA=dict(frames=len(trig),
			first_trigger=float(trig[0]), last_trigger=float(trig[-1]), start_from="ready before the trigger",
			start_unsure=False, trigger_check="passed"))), f)
	return labsync.CameraStream(folder, "CamA", os.path.join(folder, "CamA"), cf, rule_, *labsync.Alignment(folder))


def frames_off_us(rows, board):
	"""How far a camera's rows are from true lab time, us, at their worst."""
	return np.abs(np.array([r["lab_ns"] for r in rows]) - board.Lab(np.array([r["board_us"] for r in rows]))).max() / 1e3


def recorder(folder, kind, cf, board, seconds, ppm, start_s=0.0, lost=None, late=None, missing=()):
	"""
	A recorder's stream by campy-labsync, its edges at the first sample after each, its clock ppm fast, started start_s in:
	it loses lost = (board s, samples), or has that many twice when they are below 0, one pulse comes late = (pulse, us) late, and the missing pulses never came.
	(the record, how far each row is from its sample's true lab time, us, the rows' board s)
	"""
	rate = RATES[kind]
	pulses = np.stack(syncmatch.SyncEdges(sync(), seconds * 1e6), 1) / 1e6
	pulses = pulses[pulses[:, 0] > start_s]
	if late:
		pulses[late[0]] += late[1] / 1e6
	pulses = np.delete(pulses, [m for m in missing if m < len(pulses)], axis=0)
	n = np.ceil((pulses - start_s) * (1 + ppm * 1e-6) * rate)
	true = n / rate / (1 + ppm * 1e-6) + start_s # each edge's sample, in true board s
	if lost:
		n -= lost[1] * (pulses[:, :1] > lost[0])
	path = os.path.join(folder, "edges.npy")
	np.save(path, n / rate)
	record, rows = labsync.RecorderStream(folder, kind, "mic", path, sync(), cf, 0.03)
	if rows is None:
		return record, None, None
	at = {"{:.7f}".format(r): t for r, t in zip(n[:, 0] / rate, true[:, 0])}
	board_s = np.array([at[r["recorder_s"]] for r in rows])
	have = np.array([r["status"] != "none" for r in rows])
	lab = np.array([int(r["lab_ns"] or 0) for r in rows], np.int64)
	off = (lab - board.Lab(np.rint(board_s * 1e6).astype(np.int64)))[have] / 1e3
	return record, off, board_s[have]


# ------------------------------------------------------------------ faults found by these properties, while they are open
#
# Each has a pinned test below, expected to fail while the fault is there (these functions ask the code once, when this
# file loads) and an ordinary test once it is fixed, so its fix can merge before this file or after it. Until then the
# property that found it leaves out only that fault's own inputs.

def fuzz_3():
	"""A step of up to about 45 us in the box's fit's first or last piece still counts as half of it (PiecesOff)."""
	at = np.arange(0, 120_000_000, 500_000)
	return clockfile.PiecesOff(clockfile.FitEdges(at, LAB0_NS + at * 1000 + 30_000 * (at > 24e6), "a")).max() < 24_000


def one_camera(change=(), ready=("CamA",)):
	"""StartDoubt of a one-frame camera placed by arrival times, its alignment.json as campy-align writes it but for change."""
	cam = dict(dict(frames=1, first_trigger=1.0, last_trigger=1.0, start_from="arrival times", start_unsure=False), **dict(change))
	with tempfile.TemporaryDirectory() as folder:
		with open(os.path.join(folder, "alignment.json"), "w") as f:
			json.dump(dict(ready_before_trigger=ready, starts_from="CamA", cameras=dict(CamB=cam)), f)
		return labsync.StartDoubt(os.path.join(folder, "CamB"), *labsync.Alignment(folder), [dict(trigger="1")], 16_666.0)


def fuzz_4():
	"""An alignment.json with a value campy-align never writes can vouch for a start, or end the run in a traceback."""
	return one_camera(dict(start_unsure=None)) is None


def fuzz_5():
	"""A route b clock file with no sync seed is taken for a recording that has one."""
	return not labsync.NotThisRecordings(dict(fits=dict(b={}), recording=dict(t0_board_us=T0, sync_seed=None)), dict(seed=1,
		t0_board_us=T0))


ACCENTS = [unicodedata.normalize(form, "Rat\u00f3n") for form in ("NFC", "NFD")]


def fuzz_6():
	"""Two names whose accents are only encoded differently are one file on a Mac, and aren't refused."""
	try:
		labsync.CheckNames(ACCENTS)
	except labsync.LabSyncError:
		return False
	return True


def short_piece(late_us=-600, pulses=4, which=3, join_s=150):
	"""A recorder's stream that ends pulses into the 30 s piece of its fit from join_s, one of them late, us."""
	up = syncmatch.SyncEdges(sync(), (join_s + 30) * 1e6)[0] / 1e6
	first = int(np.searchsorted(up, join_s))
	seconds = (up[first + pulses - 1] + up[first + pulses]) / 2
	with tempfile.TemporaryDirectory() as folder:
		return recorder(folder, "audio", box(Board(), seconds, 800, 1), Board(), seconds, 40.0, late=(first + which, late_us))


def fuzz_7():
	"""One late pulse of the few in a short last piece of a recorder's fit moves its last rows unseen."""
	return short_piece()[0]["verdict"] == "meets"


OPEN = {f.__name__ for f in (fuzz_3, fuzz_4, fuzz_5, fuzz_6, fuzz_7) if f()}


def known(name):
	return pytest.mark.xfail(name in OPEN, strict=True, reason="{}: {}".format(name.replace("_", "-"), globals()[name].__doc__))


@known("fuzz_3")
@pytest.mark.parametrize("at_s,step_us", [(24.5, 37), (20.5, 30), (576, 30)])
def test_fuzz_3_a_small_step_in_the_first_or_last_piece_never_reads_meets(at_s, step_us):
	board, seconds = Board(), 600
	cf = box(board, seconds, 800, 1, lambda up: step_us * 1000 * (up > at_s * 1e6))
	with tempfile.TemporaryDirectory() as folder:
		cam, rows = camera(folder, cf, seconds)
	assert frames_off_us(rows, board) > 24 and cam["verdict"] != "meets"


@known("fuzz_4")
@pytest.mark.parametrize("change,ready", [(dict(start_unsure=None), ["CamA"]), ({}, 5), ({}, "CamAB"), ({}, {"CamA": 1}),
	(dict(first_trigger=math.nan, last_trigger=math.nan), ["CamA"]), (dict(first_trigger=10**400), ["CamA"])])
def test_fuzz_4_an_alignment_json_with_an_odd_value_vouches_for_nothing(change, ready):
	assert one_camera() is None
	assert isinstance(one_camera(change, ready), str)


@known("fuzz_5")
def test_fuzz_5_a_clock_file_of_a_recording_with_no_sync_line_is_not_used_for_one_that_has():
	assert not fuzz_5()


@known("fuzz_6")
def test_fuzz_6_two_names_that_are_one_file_here_are_refused(tmp_path):
	for name in ACCENTS:
		(tmp_path / name).write_text("")
	if len(list(tmp_path.iterdir())) == 2:
		pytest.skip("this disk keeps them as two files (Linux, Windows)")
	assert not fuzz_6()


@known("fuzz_7")
@pytest.mark.parametrize("late_us,pulses,which,join_s", [(-600, 4, 3, 150), (600, 5, 3, 210), (-600, 5, 3, 240), (300, 5, 4, 270)])
def test_fuzz_7_one_late_pulse_in_a_short_last_piece_never_reads_meets(late_us, pulses, which, join_s):
	record, off, _ = short_piece(late_us, pulses, which, join_s)
	assert np.abs(off).max() > 1.2 * 100 + 40 and record["verdict"] != "meets"


# ------------------------------------------------------------------ Grade, Combine

US = st.floats(0, 1e6) | st.sampled_from([19.99, 20.0, 20.01, 49.99, 50.0, 50.01, 75.0, 75.01, 100.0, 100.01])
WINDOWS = st.sampled_from([[], [], [{"why": "a gap"}]])
WORST = st.none() | st.integers(0, 3).map(lambda over: dict(over=over, of=3))
PROBLEMS = st.sampled_from([None, None, None, "no match", "no lab time"])
BAD = {"meets": 0, "not verified": 1, "fails": 2, "no match": 3, "no lab time": 3}


@given(GRADED, US, WINDOWS, PROBLEMS, WORST)
def test_a_stream_meets_only_with_its_error_in_the_target_nothing_unverified_no_problem_and_no_bad_stretch(kind, us,
		windows, problem, worst):
	verdict, target = labsync.Grade(kind, us, windows, problem, worst)
	assert target == labsync.TARGETS_US[kind]
	over = us > target or bool(worst and worst["over"])
	assert verdict == (problem or ("fails" if over else "not verified" if windows else "meets"))


@given(GRADED, US, US, WINDOWS, PROBLEMS, WORST)
def test_a_grade_never_gets_better_as_the_error_grows(kind, a, b, windows, problem, worst):
	small, large = (BAD[labsync.Grade(kind, x, windows, problem, worst)[0]] for x in sorted((a, b)))
	assert small <= large


@given(US, WINDOWS, PROBLEMS, WORST)
def test_a_kind_with_no_target_is_reported_and_never_said_to_meet_one(us, windows, problem, worst):
	assert labsync.Grade("other", us, windows, problem, worst) == (problem or "reported", None)


@given(st.lists(st.none() | st.just(0.0) | st.floats(1e-3, 1e9), max_size=4))
def test_errors_combined_are_never_below_the_largest_nor_above_their_sum(us):
	got, known = labsync.Combine(*us), [u for u in us if u is not None]
	if not known:
		assert got is None
	else:
		assert max(known) * (1 - 1e-9) <= got <= sum(known) * (1 + 1e-9)
		assert np.isclose(got**2, sum(u * u for u in known), rtol=1e-9, atol=1e-200)


# ------------------------------------------------------------------ the streams' names

NAME_CHARS = st.sampled_from(string.ascii_letters + string.digits + "-_") | st.sampled_from("éÉóñßſıİΣσς日가 .:/\\*\"\n")
NAMES = st.text(NAME_CHARS, min_size=1, max_size=8)


@given(st.one_of(st.text(max_size=20), st.tuples(KINDS | st.sampled_from(["", "Audio", "ephys"]), st.text(NAME_CHARS,
	max_size=6), st.text(max_size=12)).map(lambda t: "{}:{}={}".format(*t)), st.tuples(NAMES, st.text(max_size=12)).map(
	"=".join)))
def test_a_stream_given_by_hand_is_read_as_given_or_refused_with_what_was_wrong(text):
	try:
		kind, name, path = labsync.ParseStream(text)
	except labsync.LabSyncError as e:
		assert "--stream" in str(e) and repr(text) in str(e)
		head = text.split("=", 1)[0]
		plain = head.split(":", 1)[-1]
		# Refused only for a reason: no "=", a kind it doesn't know, or a name that isn't letters, digits, - and _
		assert "=" not in text or (":" in head and head.split(":", 1)[0] not in labsync.KINDS) or not all(
			c.isalnum() or c in "-_" for c in plain) or not any(c.isalnum() for c in plain)
		return
	assert kind in labsync.KINDS and any(c.isalnum() for c in name) and all(c.isalnum() or c in "-_" for c in name)
	assert text == "{}:{}={}".format(kind, name, path) or (kind == "other" and text == "{}={}".format(name, path))


@given(st.lists(st.text(st.sampled_from("aAbB1_-éÉßσΣς"), min_size=1, max_size=3), max_size=5))
@example(["audio", "Audio"])
@example(["CamA", "probeA", "cama", "mic", "MIC"])
@example(["audio", "audio_1", "Probe"])
def test_streams_are_refused_exactly_when_two_names_differ_at_most_in_case(names):
	alike = len({n.casefold() for n in names}) < len(names)
	try:
		labsync.CheckNames(names)
	except labsync.LabSyncError as e:
		assert alike and "nothing was written" in str(e)
		assert all(n in str(e) for n in names if [m.casefold() for m in names].count(n.casefold()) > 1)
	else:
		assert not alike


# ------------------------------------------------------------------ whose clock file it is

COUNTS = st.sampled_from([None, 0, 1, T0, T0 + 1, 987654321])


@given(t0=COUNTS, seed=COUNTS, here=COUNTS, plan=st.sampled_from([0, 1, 987654321]), routes=st.sampled_from(["a", "b",
	"ab"]), named=st.sampled_from([True, True, True, False]), same=st.sampled_from(["both", "time 0", "time 0, no seed",
	"seed", "neither"]))
def test_a_clock_file_is_used_only_when_its_time_0_and_its_seed_are_the_recordings(t0, seed, here, plan, routes, named,
		same):
	t0, seed = here if same in ("both", "time 0", "time 0, no seed") else t0, plan if same in ("both", "seed") else seed
	seed = None if same == "time 0, no seed" else seed
	clock = dict(fits={r: {} for r in routes}, recording=dict(t0_board_us=t0, sync_seed=seed, folder="x") if named else None)
	plan_sync = dict(seed=plan) if here is None else dict(seed=plan, t0_board_us=here)
	why = labsync.NotThisRecordings(clock, plan_sync)
	assert all(isinstance(w, str) and w for w in why)
	its_own = named and t0 is not None and t0 == here and seed == plan
	if "fuzz_5" in OPEN and named and t0 is not None and t0 == here and seed is None and routes == "b":
		return
	assert (why == []) == its_own


# ------------------------------------------------------------------ how sure a camera's first trigger is

@functools.lru_cache(None)
def aligned(by="arrival times"):
	"""
	campy-align's own files for three cameras: CamA grabbing before the trigger, CamB and CamC later. By arrival times
	(campy's Arduino, which counts no pulses), CamB is placed without doubt and CamC one way or the other. By the trigger's
	count (the box's), so are they, their frames taking too long after CamA's for arrival times to say.
	(alignment.json's text, {camera: its aligned.csv's rows})
	"""
	folder = pathlib.Path(tempfile.mkdtemp())
	try:
		if by == "the trigger's count":
			for name, first, lag_s, seed in (("CamA", 0, 0.003, 1), ("CamB", 30, 0.0095, 5), ("CamC", 30, 0.013, 6)):
				camera_on(folder, name, STEADY[first:600], lag_s=lag_s, seed=seed)
			box_record(folder, STEADY[:600], ["CamA"])
		else:
			triggered_camera(folder, "CamA", 1, 600)
			triggered_camera(folder, "CamB", 31, 600, seed=5)
			triggered_camera(folder, "CamC", 31, 600, lag_ms=15, seed=6)
			trigger.SaveStart(dict(videoFolder=str(folder), startArduino=True, triggerController="arduino"), ready=["CamA"],
				missing={}, startedNs=HOST0 - 2_000_000, sync=None)
		align.Run(str(folder), log=lambda *_: None)
		rows = {}
		for name in ("CamA", "CamB", "CamC"):
			with open(folder / name / "aligned.csv", newline="") as f:
				rows[name] = list(csv.DictReader(f))
		return (folder / "alignment.json").read_text(), rows
	finally:
		shutil.rmtree(folder)


def vouches(text, name, rows):
	"""Whether alignment.json (its text) says that this aligned.csv's first trigger is certain, read as strictly as can be."""
	try:
		data = json.loads(text)
		cam = data["cameras"][name]
		ends = [cam["first_trigger"], cam["last_trigger"]]
		same = cam["frames"] == len(rows) and all(abs(float(x) - float(r["trigger"])) <= 0.0011 for x, r in zip(ends,
			(rows[0], rows[-1]))) # NaN is not
		ready = data.get("ready_before_trigger")
		against = isinstance(ready, list) and data.get("starts_from") is not None and data["starts_from"] in ready
		return same and cam["start_unsure"] is False and (cam["start_from"] in ("ready before the trigger",
			"the trigger's count") or cam["start_from"] == "arrival times" and against)
	except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError):
		return False


# What each key of alignment.json might hold instead: values campy-align writes in other recordings, and odd ones
NUMBERS = [None, "1.0", "NaN", float("nan"), float("inf"), 0, 1.0, 2.0, 31.0, 32.0, 600.0, 599.0, True, 10**400, [1.0]]
ODD = dict(ready_before_trigger=[None, [], ["CamB"], ["CamA", "CamB"], [None], "CamA", "CamAB", {"CamA": 1}, 5, True],
	starts_from=[None, "CamB", "Cam", "", ["CamA"], 1], start_from=["ready before the trigger", "arrival times",
	"the trigger's count", "assumed", None, 1], trigger_check=["passed", "unconfirmed", "refused", None, "", "Passed", True, 1,
	["passed"]], start_unsure=[True, True, None, 0, 1, "", "false", []],
	frames=[570, 600, 599, 0, None, "600", 600.0], first_trigger=NUMBERS, last_trigger=NUMBERS, cameras=[None, [], {}, 5])


STARTS = st.sampled_from(["arrival times", "the trigger's count"])


@st.composite
def alignments(draw):
	"""alignment.json as campy-align wrote it, changed in up to two places or cut short, and a camera's rows of it or fewer."""
	text, rows = aligned(draw(STARTS))
	name = draw(st.sampled_from(["CamA", "CamB", "CamC"]))
	data, rows = json.loads(text), rows[name]
	for _ in range(draw(st.integers(0, 2))):
		where, key = draw(st.sampled_from([(c, k) for c in ("top",) for k in ("ready_before_trigger", "starts_from", "cameras")]
			+ [("cam", k) for k in ("start_from", "start_unsure", "trigger_check", "frames", "first_trigger", "last_trigger")]
			+ [("cameras", name)]))
		at = data if where == "top" else data.get("cameras")
		at = at.get(name) if where == "cam" and isinstance(at, dict) else at
		if not isinstance(at, dict):
			continue
		if draw(st.booleans()):
			at.pop(key, None)
		else:
			value = draw(st.one_of(st.sampled_from(ODD[key]), JSON_VALUES) if key in ODD else JSON_VALUES)
			at[key] = copy.deepcopy(value) # the next change may write into it
	text = strictjson.dumps(data)
	if draw(st.integers(0, 9)) == 0:
		text = text[:draw(st.integers(0, len(text) - 1))]
	cut = draw(st.sampled_from([(0, 0), (0, 0), (0, 0), (1, 0), (0, 1), (1, 1)]))
	rows = rows[cut[0]:len(rows) - cut[1]]
	by = draw(st.sampled_from([0, 0, 0, -30, -1, 1, 5])) # as many frames, but on other triggers: another run's
	return text, name, [dict(r, trigger=str(float(r["trigger"]) + by)) for r in rows] if by else rows


def odd(text, name):
	"""Whether an alignment.json holds a value of the kinds fuzz-4 is about."""
	try:
		data = strictjson.loads(text)
		cam = data["cameras"][name]
		ready, ends = data.get("ready_before_trigger"), [cam["first_trigger"], cam["last_trigger"]]
	except (ValueError, KeyError, TypeError, AttributeError):
		return False
	number = lambda x: isinstance(x, (int, float)) and not abs(x) < 1e9
	return "start_unsure" in cam and not isinstance(cam["start_unsure"], bool) or ready is not None and (not isinstance(ready,
		list) or None in ready) or any(number(x) for x in ends)


def doubted_unless_vouched_for(text, name, rows):
	with tempfile.TemporaryDirectory() as folder:
		os.mkdir(os.path.join(folder, name))
		with open(os.path.join(folder, "alignment.json"), "w", encoding="utf-8") as f:
			f.write(text)
		alignment, unread = labsync.Alignment(folder)
		doubt = labsync.StartDoubt(os.path.join(folder, name), alignment, unread, rows, 16_666.0)
		slow = labsync.TriggerDoubt(os.path.join(folder, name), alignment, 16_666.0)
	if doubt is None:
		assert vouches(text, name, rows)
		# And only campy-align's own "passed" says that the camera kept to the trigger
		assert (slow is None) == (json.loads(text)["cameras"][name].get("trigger_check") == "passed")
	else:
		assert isinstance(doubt, str) and ("off" in doubt)
		assert not (text in [strictjson.dumps(json.loads(aligned(by)[0])) for by in ("arrival times", "the trigger's count")]
			and vouches(text, name, rows))
	assert slow is None or isinstance(slow, str) and "off" in slow


@given(alignments())
def test_a_camera_whose_start_alignment_json_does_not_vouch_for_is_always_doubted(made):
	text, name, rows = made
	assume(not ("fuzz_4" in OPEN and odd(text, name)))
	doubted_unless_vouched_for(text, name, rows)


def test_the_two_alignments_hold_a_camera_placed_in_each_way():
	# What the properties around this start from: were one of these gone, they would test less without saying so
	ways = {by: {n: (c["start_from"], c["start_unsure"], c["trigger_check"]) for n, c in json.loads(aligned(by)[0])[
		"cameras"].items()} for by in ("arrival times", "the trigger's count")}
	assert ways == {by: dict(CamA=("ready before the trigger", False, "passed"), CamB=(by, False, "passed"), CamC=(by, True,
		"passed")) for by in ways}


@pytest.mark.parametrize("by", ["arrival times", "the trigger's count"])
@pytest.mark.parametrize("name", ["CamA", "CamB", "CamC"])
def test_no_single_change_to_alignment_json_or_aligned_csv_vouches_for_a_camera(name, by):
	# Each key gone, and each value it might hold instead, one at a time; and another run's aligned.csv
	text, rows = aligned(by)
	rows, texts = rows[name], []
	for key, values in ODD.items():
		for value in ["gone", *values]:
			data = json.loads(text)
			at = data if key in data else data["cameras"][name]
			if value == "gone":
				del at[key]
			else:
				at[key] = value
			texts.append(strictjson.dumps(data))
	for changed in texts:
		if not ("fuzz_4" in OPEN and odd(changed, name)):
			doubted_unless_vouched_for(changed, name, rows)
	text = strictjson.dumps(json.loads(text))
	doubted_unless_vouched_for(text, name, rows)
	for by in (-5, -1, 1, 5):
		for part in (rows[:1], rows[-1:], rows): # its first trigger, its last, or all of them
			doubted_unless_vouched_for(text, name, [dict(r, trigger=str(float(r["trigger"]) + (by if r in part else 0)))
				for r in (rows[0], *rows[1:-1], rows[-1])])


# ------------------------------------------------------------------ a stream's worst stretch

def well_formed(worst, cf, board_us):
	"""What must hold of every worst_stretch, whatever the stream, whose rows with lab time are at board_us."""
	pieces, on = clockfile.PiecesOff(cf.fit) / 1000, np.clip(np.searchsorted(cf.lo, board_us, "right") - 1, 0, None)
	assert worst["total"] >= pieces[np.unique(on)].max() - 0.01 # no row's piece of the box's fit is worse than the worst
	assert 0 <= worst["over"] <= worst["of"] and worst["of"] >= 1
	assert worst["from_board_us"] <= worst["to_board_us"] and worst["from_lab_ns"] <= worst["to_lab_ns"]
	assert abs(worst["total"] - np.hypot(worst["recorder_to_board"], worst["board_to_lab"])) <= 0.02
	lab, _ = cf.Lab([worst["from_board_us"], worst["to_board_us"]])
	assert list(lab) == [worst["from_lab_ns"], worst["to_lab_ns"]]


BOARDS = st.builds(Board, ppm=st.floats(-60, 60), wander_ns=st.floats(0, 5000), wander_s=st.floats(600, 3000))
JITTER = st.sampled_from([0, 800, 3000])


@given(board=BOARDS, seconds=st.integers(40, 900), jitter=JITTER, seed=SEEDS, kind=st.sampled_from(sorted(RATES)),
	ppm=st.floats(-80, 80), start=st.floats(0, 0.4))
def test_a_clean_recording_has_no_stretch_over_its_target_and_every_time_is_right(board, seconds, jitter, seed, kind, ppm,
		start):
	cf = box(board, seconds, jitter, seed)
	with tempfile.TemporaryDirectory() as folder:
		cam, frames = camera(folder, cf, seconds)
		rec, off, at_s = recorder(folder, kind, cf, board, seconds, ppm, start * seconds)
	for s, at in ((cam, np.array([r["board_us"] for r in frames])), (rec, at_s * 1e6)):
		well_formed(s["worst_stretch"], cf, at)
		assert s["verdict"] == "meets" and s["worst_stretch"]["over"] == 0 and s["not_verified"] == []
	assert frames_off_us(frames, board) <= 20
	assert np.abs(off).max() <= labsync.TARGETS_US[kind]


@given(board=BOARDS, seconds=st.integers(120, 900), jitter=JITTER, seed=SEEDS, at=st.floats(0, 1), back=st.none() |
	st.floats(3, 35), size=st.one_of(st.integers(25, 200), st.integers(200, 20_000)), sign=st.sampled_from([-1, 1]),
	late=st.floats(0, 45))
def test_a_box_clock_that_steps_never_lets_a_camera_meet_with_frames_off(board, seconds, jitter, seed, at, back, size, sign,
		late):
	up = board.SyncRises(sync(), seconds)
	start = (up[1] + 1 + at * (up[-2] - up[1])) # not between the first two pulses, nor the last two
	end = np.inf if back is None else start + back * 1e6
	moved = lambda t: (t > start) & (t <= end)
	cf = box(board, seconds, jitter, seed, lambda t: sign * size * 1000 * moved(t))
	with tempfile.TemporaryDirectory() as folder:
		cam, rows = camera(folder, cf, seconds)
		rec, _, at_s = recorder(folder, "openephys", cf, board, seconds, 40.0, late) # its stretches aren't the box's pieces
	well_formed(rec["worst_stretch"], cf, at_s * 1e6)
	assert rec["worst_stretch"]["over"] == 0 or rec["verdict"] == "fails"
	worst = cam["worst_stretch"]
	well_formed(worst, cf, np.array([r["board_us"] for r in rows]))
	# Every piece of the box's fit with a frame in it is a stretch, the worst of them named, and each over the target counted
	pieces = clockfile.PiecesOff(cf.fit) / 1000
	assert worst["of"] == len(pieces) and abs(worst["total"] - pieces.max()) <= 0.01 and worst["recorder_to_board"] == 0
	assert worst["over"] == (pieces > 20).sum()
	named = np.flatnonzero((cf.lo <= worst["from_board_us"] + 2) & (cf.hi >= worst["to_board_us"] - 2))
	assert abs(pieces[named].max() - pieces.max()) <= 0.01
	in_an_end = any(t < cf.hi[0] or t > cf.lo[-1] for t in (start, end) if np.isfinite(t))
	two = size < 40 and ((up <= start).sum() == 2 or (up > start).sum() == 2)
	if frames_off_us(rows, board) > 1.2 * 20 and not two and size >= (60 if "fuzz_3" in OPEN and in_an_end else 30):
		assert cam["verdict"] != "meets"


@given(board=BOARDS, seconds=st.integers(120, 1200), jitter=JITTER, seed=SEEDS, kind=st.sampled_from(sorted(RATES)),
	ppm=st.floats(-80, 80), at=st.floats(0, 1), samples=st.integers(3, 30) | st.integers(1, 1000), sign=st.sampled_from([1, 1, -1]),
	where=st.sampled_from(["anywhere", "a join", "a dark start"]), before=st.integers(0, 3), between=st.floats(0.05, 0.95))
@example(Board(), 600, 800, 1, "audio", 40.0, 0.45, 60, 1, "a dark start", 0, 0.5) # the first rows have no lab time
@example(Board(), 300, 800, 1, "openephys", 40.0, 0.8, 20, 1, "a dark start", 0, 0.5)
@example(Board(), 300, 800, 1, "imec", 40.0, 0.45, 200, 1, "a dark start", 0, 0.5)
@example(Board(), 600, 800, 1, "audio", 40.0, 0.5, 10, 1, "a join", 0, 0.5) # a few samples lost beside a join,
@example(Board(), 600, 800, 1, "audio", 40.0, 0.5, 10, 1, "a join", 2, 0.5) # on either side of it,
@example(Board(), 600, 800, 1, "audio", 40.0, 0.5, 10, -1, "a join", 0, 0.5) # and had twice
@example(Board(), 600, 800, 1, "audio", 40.0, 0.5, 10, -1, "a join", 2, 0.5)
def test_samples_a_recorder_lost_or_has_twice_never_leave_it_meeting_with_rows_off(board, seconds, jitter, seed, kind, ppm,
		at, samples, sign, where, before, between):
	up = board.SyncRises(sync(), seconds) / 1e6
	k = 1 + int(at * (len(up) - 4)) # lost after pulse k: not between the first two pulses, nor the last two
	if where == "a join": # within a second or two of where two 30 s pieces of the recorder's fit meet
		join = 30 * (1 + int(at * (seconds // 30 - 2)))
		k = int(np.clip(np.searchsorted(up, join) - before, 1, len(up) - 3))
	# The box's stamps may only begin a while in: the rows before have no lab time, and what comes after is graded all the same
	cf = box(board, seconds, jitter, seed, from_s=max(0.0, up[k] - 40) if where == "a dark start" else 0.0)
	samples *= sign
	at_s = between * (up[k + 1] - up[k] - 0.03) + up[k] + 0.02
	with tempfile.TemporaryDirectory() as folder:
		rec, off, board_s = recorder(folder, kind, cf, board, seconds, ppm, lost=(at_s, samples))
	assume(off is not None)
	well_formed(rec["worst_stretch"], cf, board_s * 1e6)
	target = labsync.TARGETS_US[kind]
	if np.abs(off).max() > 1.2 * target + 1e6 / RATES[kind]: # a row on its own is a sample off at most
		assert rec["verdict"] != "meets"
		worst = rec["worst_stretch"]
		if rec["recorder_to_board"]["mode"] == "segments" and abs(samples) / RATES[kind] * 1e6 > 5 * target:
			# It names the stretch the samples were lost in, or the one beside it when they were lost where the two meet
			assert worst["over"] >= 1 and worst["from_board_us"] / 1e6 - 2 <= at_s <= worst["to_board_us"] / 1e6 + 2
			assert worst["recorder_to_board"] > worst["board_to_lab"]


@given(board=BOARDS, seconds=st.integers(120, 900), jitter=JITTER, seed=SEEDS, kind=st.sampled_from(sorted(RATES)),
	at=st.floats(0, 1), late=st.integers(-4000, 4000), holes=st.lists(st.tuples(st.floats(0, 1), st.integers(1, 12)),
	max_size=2))
def test_a_late_pulse_or_missing_ones_never_leave_a_recorder_meeting_with_rows_off(board, seconds, jitter, seed, kind, at,
		late, holes):
	cf = box(board, seconds, jitter, seed)
	n = len(board.SyncRises(sync(), seconds))
	missing = {int(a * (n - 4)) + 2 + i for a, count in holes for i in range(count)}
	pulse = int(at * (n - 1))
	with tempfile.TemporaryDirectory() as folder:
		rec, off, board_s = recorder(folder, kind, cf, board, seconds, 40.0, late=(pulse, late), missing=missing)
	assume(off is not None)
	well_formed(rec["worst_stretch"], cf, board_s * 1e6)
	in_piece = np.floor(board_s / 30) == np.floor(board.SyncRises(sync(), seconds)[pulse] / 30e6)
	if "fuzz_7" in OPEN and in_piece.sum() < 12:
		return
	if np.abs(off).max() > 1.2 * labsync.TARGETS_US[kind] + 1e6 / RATES[kind]:
		assert rec["verdict"] != "meets"
	if (np.diff(board_s) >= labsync.HOLE_S + 0.01).any(): # what falls between is not verified
		assert rec["verdict"] != "meets" and rec["not_verified"]


# ------------------------------------------------------------------ the files a run leaves

class Killed(BaseException):
	"""The process ends here: nothing after it runs, no clean-up either."""


class Disk:
	"""campy-labsync's file operations, stopped at the at-th: by an error (a full disk, a file held open), or killed there."""

	def __init__(self, at, how):
		self.left, self.how, self.dead = at, how, False

	def Step(self):
		self.left -= 1
		if self.dead or (self.left == 0 and self.how == "killed"):
			self.dead = True
			raise Killed()
		if self.left == 0:
			raise OSError(errno.ENOSPC, "No space left on device")

	def Wrap(self, f):
		def step(*args, **kwargs):
			self.Step()
			return f(*args, **kwargs)
		return step

	def Open(self, path, mode="r", *args, **kwargs):
		if "w" not in mode:
			return open(path, mode, *args, **kwargs)
		self.Step()
		f = open(path, mode, *args, **kwargs)
		disk = self

		class File:
			def write(self, text):
				try:
					disk.Step()
				except (OSError, Killed):
					f.write(text[:len(text) // 2]) # what fitted
					f.flush()
					raise
				return f.write(text)

			def __getattr__(self, name):
				return getattr(f, name)

			def __enter__(self):
				return self

			def __exit__(self, *exc):
				f.close()
		return File()

	@contextlib.contextmanager
	def Used(self):
		real = {name: getattr(os, name) for name in ("replace", "remove", "fsync")}
		labsync.open = self.Open
		for name, f in real.items(): # nothing here outlives the test: no need to wait for the disk
			setattr(os, name, self.Wrap((lambda fd: None) if name == "fsync" else f))
		try:
			yield
		finally:
			for name, f in real.items():
				setattr(os, name, f)
			del labsync.open


class RunsMachine(RuleBasedStateMachine):
	"""campy-labsync run again and again on one recording, each time with other streams, now and then stopped partway."""

	@initialize()
	def start(self):
		self.folder, self.run, self.rows = tempfile.mkdtemp(), 0, {}

	@rule(streams=st.dictionaries(st.sampled_from(["CamA", "CamB", "audio", "probeA"]), st.booleans(), max_size=4),
		at=st.none() | st.integers(1, 40), how=st.sampled_from(["error", "killed"]))
	def labsync(self, streams, at, how):
		self.run += 1
		files, records = {}, []
		for name, has_lab_time in streams.items():
			records.append(dict(name=name))
			if has_lab_time:
				records[-1]["file"] = name + labsync.SUFFIX
				files[name + labsync.SUFFIX] = [dict(frame=i, lab_ns=self.run * 1000 + i) for i in range(3)]
		self.rows[self.run] = {n: [{k: str(v) for k, v in r.items()} for r in rows] for n, rows in files.items()}
		stale, others = labsync.Earlier(self.folder, records)
		there = {n for n in os.listdir(self.folder) if n.endswith(labsync.SUFFIX)}
		assert set(stale) == {n for n in there if n[:-len(labsync.SUFFIX)] in streams and n not in files}
		assert set(others) == {n for n in there if n[:-len(labsync.SUFFIX)] not in streams}
		before, left = self.Files(), set(os.listdir(self.folder)) # left: also what a killed run left half written
		disk = Disk(at or 10**9, how)
		try:
			with disk.Used():
				labsync.WriteAll(self.folder, files, dict(run=self.run, streams=records), stale)
		except (OSError, Killed):
			assert disk.left <= 0
			if labsync.OUT in self.Files(): # not yet at the earlier run's files, or done but for a clean-up
				assert self.Files() == before or self.LabClock()["run"] == self.run
			if how == "error":
				assert not [n for n in set(os.listdir(self.folder)) - left if n.endswith(".partial")]
		else:
			assert self.LabClock()["run"] == self.run and set(self.Files()) == {labsync.OUT, *files, *others}

	def Files(self):
		return {n: pathlib.Path(self.folder, n).read_bytes() for n in os.listdir(self.folder) if not n.endswith(".partial")}

	def LabClock(self):
		return json.loads(pathlib.Path(self.folder, labsync.OUT).read_text(encoding="utf-8"))

	@invariant()
	def labclock_json_never_stands_beside_a_file_it_contradicts(self):
		if labsync.OUT not in os.listdir(self.folder):
			return
		out = self.LabClock()
		for s in out["streams"]:
			path = os.path.join(self.folder, s["name"] + labsync.SUFFIX)
			assert os.path.exists(path) == ("file" in s)
			if "file" in s:
				with open(path, newline="") as f:
					assert list(csv.DictReader(f)) == self.rows[out["run"]][s["file"]]

	def teardown(self):
		shutil.rmtree(self.folder, ignore_errors=True)


TestRuns = RunsMachine.TestCase
TestRuns.settings = settings(TestRuns.settings, stateful_step_count=12) # a fault needs two or three runs to show
