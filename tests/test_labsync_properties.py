"""
Property tests (Hypothesis) for campy/labsync.py (campy-labsync): no stream of a recording is ever put on the wrong lab
time silently. The rules come from its docstrings and docs/lab-time.md: how a stream is graded, over its whole length and
in its worst stretch; which clock file and which camera's start it trusts; which streams it takes; and that labclock.json
never stands beside a file it contradicts, wherever a run is stopped (a state machine). Recordings are simulated
(labclock_sim), with campy's own writers for the files. Run with HYPOTHESIS_PROFILE=explore for many more random inputs
(docs/development.md).

Left out, as docs/lab-time.md says they don't show: a step or lost samples between a stream's first two or last two
pulses, and a fault that puts times off by no more than 1.2 times the target.
"""

import contextlib, csv, errno, functools, json, os, pathlib, shutil, string, tempfile

import numpy as np
from hypothesis import assume, given
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from campy import align, labsync, strictjson, syncmatch
from campy.iobox import clockfile
from labclock_sim import LAB0_NS, Board, RealSyncJson
from test_align import triggered_camera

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


def box(board, seconds, jitter_ns, seed, off=None):
	"""The box's clock from the Pi's stamps, scattered by jitter_ns, and off(board us) ns off."""
	stamps, up = board.PiStamps(sync(), seconds, delay_ns=DELAY_NS, jitter_ns=jitter_ns, seed=seed)
	if off is not None:
		stamps = stamps + np.rint(off(up)).astype(np.int64)
	return read(clockfile.FitEdges(up, stamps + 37 * 10**9 - DELAY_NS, "a"))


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
	"ab"]), named=st.booleans())
def test_a_clock_file_is_used_only_when_its_time_0_and_its_seed_are_the_recordings(t0, seed, here, plan, routes, named):
	clock = dict(fits={r: {} for r in routes}, recording=dict(t0_board_us=t0, sync_seed=seed, folder="x") if named else None)
	plan_sync = dict(seed=plan) if here is None else dict(seed=plan, t0_board_us=here)
	why = labsync.NotThisRecordings(clock, plan_sync)
	assert all(isinstance(w, str) and w for w in why)
	its_own = named and t0 is not None and t0 == here and seed == plan
	assert (why == []) == its_own


# ------------------------------------------------------------------ how sure a camera's first trigger is

@functools.lru_cache(None)
def aligned():
	"""
	campy-align's own files for three cameras: CamA grabbing before the trigger, CamB later and placed without doubt, CamC
	placed one way or the other. (alignment.json's text, {camera: its aligned.csv's rows}, the folder's files)
	"""
	folder = pathlib.Path(tempfile.mkdtemp())
	try:
		triggered_camera(folder, "CamA", 1, 600)
		triggered_camera(folder, "CamB", 31, 600, seed=5)
		triggered_camera(folder, "CamC", 31, 600, lag_ms=15, seed=6)
		(folder / "trigger.json").write_text(json.dumps({"ready": ["CamA"]}))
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
		number = lambda x: type(x) in (int, float)
		same = type(cam["frames"]) is int and cam["frames"] == len(rows) and all(number(x) and abs(x - float(r["trigger"]))
			<= 0.0011 for x, r in zip(ends, (rows[0], rows[-1])))
		ready = data.get("ready_before_trigger")
		against = isinstance(ready, list) and isinstance(data.get("starts_from"), str) and data["starts_from"] in ready
		return same and cam["start_unsure"] is False and (cam["start_from"] == "ready before the trigger" or
			cam["start_from"] == "arrival times" and against)
	except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError):
		return False


@st.composite
def alignments(draw):
	"""alignment.json as campy-align wrote it, changed in up to two places or cut short, and a camera's rows of it or fewer."""
	text, rows = aligned()
	name = draw(st.sampled_from(["CamA", "CamB", "CamC"]))
	data, rows = json.loads(text), rows[name]
	for _ in range(draw(st.integers(0, 2))):
		where, key = draw(st.sampled_from([(c, k) for c in ("top",) for k in ("ready_before_trigger", "starts_from", "cameras")]
			+ [("cam", k) for k in ("start_from", "start_unsure", "frames", "first_trigger", "last_trigger")] + [("cameras", name)]))
		at = data if where == "top" else data.get("cameras")
		at = at.get(name) if where == "cam" and isinstance(at, dict) else at
		if not isinstance(at, dict):
			continue
		if draw(st.booleans()):
			at.pop(key, None)
		else:
			at[key] = draw(st.one_of(JSON_VALUES, st.sampled_from([[], ["CamB"], "arrival times", "assumed", True, 1.0, 31.0,
				600.0, 570])))
	text = strictjson.dumps(data)
	if draw(st.integers(0, 9)) == 0:
		text = text[:draw(st.integers(0, len(text) - 1))]
	cut = draw(st.sampled_from([(0, 0), (0, 0), (0, 0), (1, 0), (0, 1), (1, 1)]))
	return text, name, rows[cut[0]:len(rows) - cut[1]]


@given(alignments())
def test_a_camera_whose_start_alignment_json_does_not_vouch_for_is_always_doubted(made):
	text, name, rows = made
	with tempfile.TemporaryDirectory() as folder:
		os.mkdir(os.path.join(folder, name))
		with open(os.path.join(folder, "alignment.json"), "w", encoding="utf-8") as f:
			f.write(text)
		doubt = labsync.StartDoubt(folder, os.path.join(folder, name), rows, 16_666.0)
	if doubt is None:
		assert vouches(text, name, rows)
	else:
		assert isinstance(doubt, str) and ("off" in doubt)
		assert not (text == strictjson.dumps(json.loads(aligned()[0])) and vouches(text, name, rows))


# ------------------------------------------------------------------ a stream's worst stretch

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
			start_unsure=False))), f)
	return labsync.CameraStream(folder, "CamA", os.path.join(folder, "CamA"), cf, rule_)


def recorder(folder, kind, cf, board, seconds, ppm, start_s=0.0, lost=None, late=None, missing=()):
	"""
	A recorder's stream by campy-labsync, its edges at the first sample after each, its clock ppm fast, started start_s in:
	it loses lost = (board s, samples), one pulse comes late = (pulse, us) late, and the missing pulses never came.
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


def well_formed(worst, cf):
	"""What must hold of every worst_stretch, whatever the stream."""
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
		rec, off, _ = recorder(folder, kind, cf, board, seconds, ppm, start * seconds)
	for s in (cam, rec):
		well_formed(s["worst_stretch"], cf)
		assert s["verdict"] == "meets" and s["worst_stretch"]["over"] == 0 and s["not_verified"] == []
	true = board.Lab(np.array([r["board_us"] for r in frames]))
	assert np.abs(np.array([r["lab_ns"] for r in frames]) - true).max() <= 20_000
	assert np.abs(off).max() <= labsync.TARGETS_US[kind]


@given(board=BOARDS, seconds=st.integers(120, 900), jitter=JITTER, seed=SEEDS, at=st.floats(0, 1), back=st.none() |
	st.floats(3, 35), size=st.one_of(st.integers(25, 200), st.integers(200, 20_000)), sign=st.sampled_from([-1, 1]))
def test_a_box_clock_that_steps_never_lets_a_camera_meet_with_frames_off(board, seconds, jitter, seed, at, back, size, sign):
	up = board.SyncRises(sync(), seconds)
	start = (up[1] + 1 + at * (up[-2] - up[1])) # not between the first two pulses, nor the last two
	end = np.inf if back is None else start + back * 1e6
	moved = lambda t: (t > start) & (t <= end)
	cf = box(board, seconds, jitter, seed, lambda t: sign * size * 1000 * moved(t))
	with tempfile.TemporaryDirectory() as folder:
		cam, rows = camera(folder, cf, seconds)
	b = np.array([r["board_us"] for r in rows])
	off = np.abs(np.array([r["lab_ns"] for r in rows]) - board.Lab(b)) / 1e3
	worst = cam["worst_stretch"]
	well_formed(worst, cf)
	# Every piece of the box's fit with a frame in it is a stretch, the worst of them named, and each over the target counted
	pieces = clockfile.PiecesOff(cf.fit) / 1000
	assert worst["of"] == len(pieces) and abs(worst["total"] - pieces.max()) <= 0.01 and worst["recorder_to_board"] == 0
	assert worst["over"] == (pieces > 20).sum()
	named = np.flatnonzero((cf.lo <= worst["from_board_us"] + 2) & (cf.hi >= worst["to_board_us"] - 2))
	assert abs(pieces[named].max() - pieces.max()) <= 0.01
	if off.max() > 1.2 * 20:
		assert cam["verdict"] != "meets"


@given(board=BOARDS, seconds=st.integers(120, 1200), jitter=JITTER, seed=SEEDS, kind=st.sampled_from(sorted(RATES)),
	ppm=st.floats(-80, 80), at=st.floats(0, 1), samples=st.integers(1, 1000), data=st.data())
def test_samples_a_recorder_lost_never_leave_it_meeting_with_rows_off(board, seconds, jitter, seed, kind, ppm, at, samples,
		data):
	cf = box(board, seconds, jitter, seed)
	up = board.SyncRises(sync(), seconds) / 1e6
	k = 1 + int(at * (len(up) - 4)) # lost after pulse k: not between the first two pulses, nor the last two
	at_s = data.draw(st.floats(0.05, 0.95)) * (up[k + 1] - up[k] - 0.03) + up[k] + 0.02
	with tempfile.TemporaryDirectory() as folder:
		rec, off, board_s = recorder(folder, kind, cf, board, seconds, ppm, lost=(at_s, samples))
	assume(off is not None)
	well_formed(rec["worst_stretch"], cf)
	target = labsync.TARGETS_US[kind]
	if np.abs(off).max() > 1.2 * target:
		assert rec["verdict"] != "meets"
		worst = rec["worst_stretch"]
		if rec["recorder_to_board"]["mode"] == "segments" and samples / RATES[kind] * 1e6 > 5 * target:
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
	with tempfile.TemporaryDirectory() as folder:
		rec, off, board_s = recorder(folder, kind, cf, board, seconds, 40.0, late=(int(at * (n - 1)), late), missing=missing)
	assume(off is not None)
	well_formed(rec["worst_stretch"], cf)
	if np.abs(off).max() > 1.2 * labsync.TARGETS_US[kind]:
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
		for name, f in real.items():
			setattr(os, name, self.Wrap(f))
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
