"""
campy-align's check of which cameras kept to the trigger (campy/triggercheck.py): the table of cases of its design (each
kind of record x which cameras were slow x when), then the faults it was designed against, each found by a red team or by
fuzzing in December 2026. Made-up recordings whose true trigger for every frame is known; nothing waits.

The trigger's records come from their real writers where campy has one: trigger.json and sync.json from campy-acquire's,
box/campy-box.cameras.json and .events.jsonl as test_box.py's end-to-end run writes them, the Pico's log from
chronic_control.py's own Session.
"""

import contextlib, csv, io, json, os, sys

import numpy as np
import pytest

from campy import align, configurator, triggercheck
from campy.trigger import arduino, trigger
from test_align import HOST0, aligned, ratcam, write_meta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "chronicrecord"))
import chronic_control # noqa: E402 (from its own folder, as test_chronic_control.py)

FPS = 60
BOARD = 1e6 / 16666 / 60 # campy's boards make 60 fps of whole us: 60.0024


def frames_of(pulses, slow=(), fps=FPS):
	"""
	When a camera on these pulses (s) takes its frames. slow: [(from s, to s, frames a second)]: then its next frame comes
	when it is done with the last, not at a pulse. Else at the next pulse.
	"""
	pulses = np.asarray(pulses, float)
	if not slow:
		return pulses
	out, t, i = [], pulses[0], 0
	while True:
		out.append(t)
		own = next((1 / rate for a, b, rate in slow if a <= t < b), 0.0)
		i = int(np.searchsorted(pulses, t + 1e-6, side="right"))
		if own:
			t += own
			if i >= len(pulses) or t > pulses[-1]:
				break
			if t > pulses[i - 1] + 1.0 and pulses[i] - pulses[i - 1] > 1.0: # the trigger paused meanwhile
				t = pulses[i]
		elif i < len(pulses):
			t = pulses[i]
		else:
			break
	return np.array(out)


def camera(root, name, times, ppm=20.0, lag_s=0.006, host=True, jitter_s=2e-6, fps=FPS, first=1, seed=0, pc_ppm=0.0):
	"""
	A triggered camera's folder, from when it took each frame (s from the first pulse). first: its first frame's number.
	ppm, pc_ppm: how far its clock, and the computer's, are off the trigger board's.
	"""
	rng = np.random.default_rng(seed)
	folder = root / name
	folder.mkdir()
	t = np.asarray(times, float)
	own = t * (1 + ppm * 1e-6) + rng.uniform(-jitter_s, jitter_s, len(t))
	np.save(folder / "frametimes.npy", np.array([np.arange(first, first + len(t)), own - own[0]]))
	if host:
		np.save(folder / "hosttimes.npy", (HOST0 + t * (1 + pc_ppm * 1e-6) * 1e9 + lag_s * 1e9 + rng.exponential(2e5,
			len(t))).astype(np.int64))
	write_meta(folder, cameraName=name, cameraMake="flir", frameRate=fps, cameraTrigger="Line0")
	return t


def pulses_apart(root, name, times, pulses):
	"""How far the worst frame of a camera's aligned.csv is from its own pulse (the one it is at, or after)."""
	true = np.searchsorted(pulses, np.asarray(times) + 1e-6, side="right")
	grid = np.rint((np.asarray(pulses) - pulses[0]) * FPS * BOARD).astype(int) + 1 # the timeline goes on through pauses
	got = np.array([int(r["trigger"]) for r in aligned(root, name)])
	return int(np.abs(got - grid[true - 1]).max())


# ------------------------------------------------------------------ the trigger's records, from their writers

def arduino_record(root, pulses, names):
	params = dict(videoFolder=str(root), startArduino=True, triggerController="arduino", syncPin=7, syncSeed=1)
	trigger.SaveStart(params, ready=list(names), missing={}, startedNs=HOST0 - 2_000_000,
		sync=arduino.SyncRecord(configurator.SyncSettings(params), FPS))


def box_record(root, pulses, names, end=True, pc_ppm=0.0, trip_ns=400_000, said_off_ns=0, log=True):
	"""
	campy-box's files. Its log (.board.txt) has the board's time asked once a second, as outputs.Board writes it: trip_ns, how
	long the quickest answers take. said_off_ns: how wrong its own t0_host_ns is, from the few answers it had by then.
	"""
	(root / "box").mkdir(exist_ok=True)
	t0 = HOST0 - int(16666e3 / 2)
	(root / "box" / "campy-box.cameras.json").write_text(json.dumps(dict(board="campy_outputs", fps=FPS, period_us=16666,
		frames=0, pins=[12], t0_board_us=5_000_000, t0_host_ns=t0 + said_off_ns, ready_before_pulses=sorted(names), not_ready={})))
	events = [dict(kind="cameras_start", frames=0), dict(kind="state", state="wait")]
	if end:
		n = len(pulses)
		events.append(dict(kind="cameras_end", frames=n, board_us=5_000_000 + n * 16666, host_ns=t0 + int(n * 16_666_000 *
			(1 + pc_ppm * 1e-6)), heard_ns=0))
	if log:
		rng, lines = np.random.default_rng(1), ["{} ready campy_outputs 5".format(t0 - 5_000_000_000)]
		for s in np.concatenate([np.linspace(-3, -2.9, 5), np.arange(-1, len(pulses) * 0.016666 + 1)]):
			trip = int(trip_ns * (1 + rng.exponential(1.0)))
			early = int(trip * rng.uniform(0.3, 0.7)) # when in between the board looked at its clock
			at = t0 + int(s * 1e9 * (1 + pc_ppm * 1e-6))
			lines += ["{} > time".format(at - early), "{} ok time {} 0".format(at - early + trip, 5_000_000 + int(s * 1e6)),
				"{} > hb".format(at + trip)]
		(root / "box" / "campy-box.board.txt").write_text("\n".join(lines) + "\n")
	(root / "box" / "campy-box.events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))


def pico_record(root, bouts, lost=(), done=True, seconds=None):
	"""timestamps.txt from chronic_control.py's Session, told what the board says of each bout [(pulses, start s)]."""
	s = chronic_control.Settings(["CAMERA_FPS={}".format(FPS), "INTERVAL=300", "TOTAL_DURATION={}".format(300 * len(bouts))])
	session = chronic_control.Session(s, None, str(root / "state"), str(root / "pico"))
	with contextlib.redirect_stdout(io.StringIO()): # it prints its log too
		session.Log("=== NEW SESSION (chronic_control.py, timing by the board) ===")
		for i, (n, start) in enumerate(bouts):
			session.bouts[i]["pulses"] = n
			first, last = int(start * 1e6), int(start * 1e6 + (n - 1) * 1e6 / FPS + 3000)
			if i not in lost:
				session.OnReport("camon {} {}".format(i, first))
				session.OnReport("cam {} {} {} {}".format(i, n, first, last))
		if done:
			session.OnReport("done {} pulses={} late_max=0 lost=0 stalls=0 rises={}".format(last, sum(n for n, _ in bouts),
				sum(n for n, _ in bouts)))
	for f in vars(session).values():
		if hasattr(f, "close") and hasattr(f, "write"):
			f.close()


def bout_pulses(bouts):
	return np.concatenate([start + np.arange(n) / FPS for n, start in bouts]) - bouts[0][1]


BOUTS = [(2400, 5.0), (600, 65.0), (1200, 95.0)]
STEADY = np.arange(3600) * 16666e-6 # a minute


def recording(root, record, slow, names=("CamA", "CamB", "CamC")):
	"""One recording: record's trigger, and each camera with its slow spells. Returns its summary and what is true."""
	pulses = bout_pulses(BOUTS) if record == "pico" else STEADY
	times = {n: camera(root, n, frames_of(pulses, slow.get(n, ())), ppm=p, seed=i) for i, (n, p) in enumerate(zip(names,
		(20.0, -15.0, 5.0)))}
	if record == "pico":
		pico_record(root, BOUTS)
	elif record == "box":
		box_record(root, pulses, names)
	elif record == "arduino":
		arduino_record(root, pulses, names)
	elif record == "ratcam":
		ratcam(root, "Eye", 1, 3600, duration_s=59.0, pulse_times=list(pulses))
	summary = align.Run(str(root), log=lambda *_: None)
	return summary, {n: summary["cameras"][n]["trigger_check"] for n in names}, times, pulses


# ------------------------------------------------------------------ the table

COUNTS = ("box", "pico", "ratcam")
WHOLE = {"40.6 of 60": 40.6, "26 of 60": 26.0, "40 of 60": 40.0, "4 % slow": 57.6, "1.5 % slow": 59.1, "too fast": 75.0}


def expected(record, who, when):
	"""What the design's table says of the cameras that were slow, and of the others."""
	if record in COUNTS:
		return "refused", "passed"
	far = when in ("40.6 of 60", "26 of 60", "40 of 60", "too fast")
	if when == "5 s":
		return "unconfirmed", "passed"
	if who == "one":
		return "refused" if far or when == "4 % slow" else "unconfirmed", "passed"
	if record == "arduino": # the rate set: refused beyond what the board can be off
		return "refused" if far else "unconfirmed", None
	return "passed" if when in ("1.5 % slow", "too fast") else "unconfirmed", None # frameRate is only a claim


@pytest.mark.parametrize("when", [*WHOLE, "5 s"])
@pytest.mark.parametrize("who", ["one", "all", "the only one"])
@pytest.mark.parametrize("record", ["box", "pico", "ratcam", "arduino", "external"])
def test_the_table(tmp_path, record, who, when):
	names = ("CamA",) if who == "the only one" else ("CamA", "CamB", "CamC")
	spells = [(10.0, 15.0, 40.6)] if when == "5 s" else [(0.0, 1e9, WHOLE[when])]
	slow = {n: spells for n in (names if who != "one" else ("CamB",))}
	summary, said, times, pulses = recording(tmp_path, record, slow, names)
	bad, good = expected(record, who, when)
	assert {said[n] for n in slow} == {bad}, summary["cameras"]
	assert {said[n] for n in names if n not in slow} <= {good}
	for n in names:
		c = summary["cameras"][n]
		assert c["aligned"] == (said[n] != "refused") == (tmp_path / n / "aligned.csv").exists()
		assert (said[n] == "passed") == (not c["warnings"]) or "not a whole number" in c["warnings"][0]
		if said[n] == "passed" and good is not None:
			assert pulses_apart(tmp_path, n, times[n], pulses) == 0
	assert summary["trigger_record"]["evidence"] == ("count" if record in COUNTS else "rate" if record == "arduino" else "none")
	if said[names[0]] != "refused": # a camera that kept to it says how long a period is
		assert summary["trigger_period_s"] == pytest.approx(1 / FPS / BOARD if who == "one" else summary["trigger_period_s"],
			rel=1e-3 if record == "pico" else 1e-4)


@pytest.mark.parametrize("record", ["box", "pico", "ratcam", "arduino", "external"])
@pytest.mark.parametrize("what", ["nothing", "missed pulses", "starts late", "ends early", "arrivals held up", "unplugged"])
def test_a_good_camera_passes_whatever_happened_to_it(tmp_path, record, what):
	pulses = bout_pulses(BOUTS) if record == "pico" else STEADY
	t = pulses
	if what == "missed pulses":
		t = np.delete(pulses, np.random.default_rng(3).choice(np.arange(5, len(pulses) - 5), 300, replace=False))
	elif what == "starts late":
		t = pulses[7:]
	elif what == "ends early":
		t = pulses[:-450]
	elif what == "unplugged":
		t = np.concatenate([pulses[:900], pulses[1700:]])
	camera(tmp_path, "CamA", pulses)
	camera(tmp_path, "CamB", t, ppm=-30.0, seed=2)
	if what == "arrivals held up": # for 3 s, in order, and none lost
		path = tmp_path / "CamB" / "hosttimes.npy"
		h = np.load(path)
		np.save(path, np.where((h > h[1000]) & (h < h[1000] + 3e9), h[1000] + int(3e9), h))
	{"pico": lambda: pico_record(tmp_path, BOUTS), "box": lambda: box_record(tmp_path, pulses, ["CamA"]), "arduino": lambda:
		arduino_record(tmp_path, pulses, ["CamA"]), "ratcam": lambda: ratcam(tmp_path, "Eye", 1, 3600, duration_s=59.0,
		pulse_times=list(pulses)), "external": lambda: None}[record]()
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert [cams[n]["trigger_check"] for n in ("CamA", "CamB")] == ["passed", "passed"], cams
	assert pulses_apart(tmp_path, "CamB", t, pulses) == 0


@pytest.mark.parametrize("log", [True, False])
@pytest.mark.parametrize("seconds", [4, 30, 600])
def test_a_box_on_a_busy_computer_gets_no_good_camera_refused(tmp_path, seconds, log):
	# campy-box's own time of the first pulse was 60 ms off (GitHub's Python 3.13 job, 28 December 2026: a good camera of
	# 240 frames was refused): its log's quickest answers say it to 5 ms, and without a log it is allowed for
	pulses = np.arange(seconds * 60) * 16666e-6
	camera(tmp_path, "CamA", pulses)
	camera(tmp_path, "CamB", pulses[60:], seed=1)
	box_record(tmp_path, pulses, ["CamA"], trip_ns=10_000_000, said_off_ns=60_000_000, log=log)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert [c["trigger_check"] for c in cams.values()] == ["passed", "passed"], cams
	assert [c["first_trigger"] for c in cams.values()] == [1, 61]


def test_a_box_says_a_slow_camera_on_a_busy_computer_too(tmp_path):
	pulses = np.arange(36000) * 16666e-6
	for i, n in enumerate(("CamA", "CamB")):
		camera(tmp_path, n, frames_of(pulses, [(0, 1e9, 59.7)]), seed=i)
	box_record(tmp_path, pulses, ["CamA", "CamB"], trip_ns=10_000_000, said_off_ns=60_000_000)
	assert {c["trigger_check"] for c in align.Run(str(tmp_path), log=lambda *_: None)["cameras"].values()} == {"refused"}


# ------------------------------------------------------------------ records that are not whole

def test_a_box_without_its_end_goes_by_the_rate_set(tmp_path):
	camera(tmp_path, "CamA", STEADY)
	box_record(tmp_path, STEADY, ["CamA"], end=False)
	s = align.Run(str(tmp_path), log=lambda *_: None)
	assert s["trigger_record"]["evidence"] == "rate" and "didn't write how many" in s["trigger_record"]["note"]
	assert s["cameras"]["CamA"]["trigger_check"] == "passed"


@pytest.mark.parametrize("cut", ["a bout's line lost", "no end"])
def test_a_pico_log_that_is_not_whole_goes_by_its_rate(tmp_path, cut):
	camera(tmp_path, "CamA", bout_pulses(BOUTS))
	pico_record(tmp_path, BOUTS, lost=(1,) if cut == "a bout's line lost" else (), done=cut != "no end")
	s = align.Run(str(tmp_path), log=lambda *_: None)
	assert s["trigger_record"]["evidence"] == "rate" and "isn't whole" in s["trigger_record"]["note"]
	assert s["cameras"]["CamA"]["trigger_check"] == "passed"


def test_a_camera_with_frames_while_the_pico_made_no_pulses_is_refused(tmp_path):
	# It free-runs at the very rate: inside each bout its count is right
	camera(tmp_path, "CamA", bout_pulses(BOUTS))
	camera(tmp_path, "CamB", np.arange(int(110 * FPS)) / FPS, seed=2)
	pico_record(tmp_path, BOUTS)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert (cams["CamA"]["trigger_check"], cams["CamB"]["trigger_check"]) == ("passed", "refused")
	assert "made no pulses" in cams["CamB"]["trigger_check_why"]


def test_a_pico_log_of_another_session_vouches_for_no_camera(tmp_path):
	camera(tmp_path, "CamA", STEADY)
	camera(tmp_path, "CamB", STEADY, seed=2)
	pico_record(tmp_path, [(300, 5.0), (300, 200.0)])
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert {c["trigger_check"] for c in cams.values()} == {"unconfirmed"} and all(c["aligned"] for c in cams.values())


def test_a_board_without_a_crystal_gets_no_good_camera_refused(tmp_path):
	# 2.9 % slow, every camera with it: said, and aligned
	for i, n in enumerate(("CamA", "CamB")):
		camera(tmp_path, n, STEADY * 1.029, seed=i)
	arduino_record(tmp_path, STEADY, ["CamA", "CamB"])
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert {c["trigger_check"] for c in cams.values()} == {"unconfirmed"} and all(c["aligned"] for c in cams.values())
	assert "2.90 % longer" in cams["CamA"]["trigger_check_why"]


# ------------------------------------------------------------------ faults found before (red team and fuzzing, December 2026)

def never_wrong_unsaid(root, summary, times, pulses):
	"""No camera passes with a frame 2 pulses or more from its own."""
	for n, t in times.items():
		if summary["cameras"][n]["trigger_check"] == "passed":
			assert pulses_apart(root, n, t, pulses) < 2, (n, summary["cameras"][n])


def three(root, slow, seconds=60.0, fps=FPS):
	pulses = np.arange(int(seconds * fps)) / fps
	times = {n: camera(root, n, frames_of(pulses, slow.get(n, ())), fps=fps, seed=i) for i, n in enumerate(("CamA", "CamB",
		"CamC"))}
	return align.Run(str(root), log=lambda *_: None), times, pulses


def test_two_slow_cameras_that_agree_get_no_good_one_refused(tmp_path):
	# contract-1: 58.6 and 58.6 outvoted 60
	summary, times, pulses = three(tmp_path, {"CamA": [(0, 99, 58.6)], "CamB": [(0, 99, 58.6)]})
	checks = {n: c["trigger_check"] for n, c in summary["cameras"].items()}
	assert checks["CamA"] == checks["CamB"] == "unconfirmed" and checks["CamC"] != "refused"
	assert summary["trigger_rate_hz"] == pytest.approx(60, rel=1e-4) or checks["CamC"] == "unconfirmed"


@pytest.mark.parametrize("rate,seconds", [(38.0, 20), (37.0, 10)])
def test_a_camera_a_little_slow_for_a_while_is_said(tmp_path, rate, seconds):
	# inputs-1: 20 min at 40 frames a second, and a stretch at 38: every later frame 40 pulses off, unsaid
	summary, times, pulses = three(tmp_path, {"CamB": [(100, 100 + seconds, rate)]}, seconds=1200, fps=40)
	cams = summary["cameras"]
	assert [cams[n]["trigger_check"] for n in ("CamA", "CamB", "CamC")] == ["passed", "unconfirmed", "passed"]
	assert cams["CamB"]["trigger_check_from_frame"] == pytest.approx(4000, abs=80)


def test_cameras_slow_at_different_times_are_each_said(tmp_path):
	# inputs-2: every camera slow once, so each slow spell was taken for the trigger's own
	summary, _, _ = three(tmp_path, {n: [(at, at + 5, 27.1)] for n, at in (("CamA", 50), ("CamB", 150), ("CamC", 250))},
		seconds=300, fps=40)
	assert {c["trigger_check"] for c in summary["cameras"].values()} == {"unconfirmed"}


@pytest.mark.parametrize("record", ["external", "box"])
@pytest.mark.parametrize("share", [0.08, 0.12, 0.35])
def test_a_good_camera_with_unsteady_timestamps_is_not_refused(tmp_path, record, share):
	# inputs-3 and -4, lifecycle-3
	camera(tmp_path, "CamA", STEADY)
	camera(tmp_path, "CamB", STEADY, jitter_s=share / FPS, seed=5)
	if record == "box":
		box_record(tmp_path, STEADY, ["CamA", "CamB"])
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert all(c["aligned"] for c in cams.values()), cams
	if share < 0.3:
		assert {c["trigger_check"] for c in cams.values()} == {"passed"}


def test_a_camera_busy_for_a_few_frames_now_and_then_loses_no_pulse(tmp_path):
	# r2-inputs-1: 7 pulses go by in three frames, and its count said 6, ten times
	t, i = [], 0
	busy = {int(60 * (5 * k + 3)) for k in range(10)}
	pulses = np.arange(3600) / FPS
	while i < len(pulses):
		t.append(pulses[i])
		if i in busy:
			t += [pulses[i] + 7 / 3 / FPS, pulses[i] + 14 / 3 / FPS]
			i += 7
		else:
			i += 1
	for n, x in (("CamA", pulses), ("CamB", np.array(t)), ("CamC", pulses)):
		camera(tmp_path, n, x)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert cams["CamA"]["trigger_check"] == cams["CamC"]["trigger_check"] == "passed"
	at = np.interp(t, pulses, np.arange(len(pulses))) + 1 # where between the pulses each frame fell
	off = np.abs(np.array([int(r["trigger"]) for r in aligned(tmp_path, "CamB")]) - at)
	assert cams["CamB"]["trigger_check"] != "passed" or off.max() <= 1


@pytest.mark.parametrize("faster", [1.0016, 1.0018])
def test_a_camera_just_faster_than_the_trigger_gets_no_good_one_refused(tmp_path, faster):
	# r2-inputs-2
	summary, _, _ = three(tmp_path, {"CamB": [(0, 99, FPS * faster)]})
	assert [c["trigger_check"] for c in summary["cameras"].values()] == ["passed", "unconfirmed", "passed"]


@pytest.mark.parametrize("fps", [59.8, 59.0, 58.6])
def test_a_slightly_slow_camera_beside_an_unsteady_one_is_said(tmp_path, fps):
	# r2-inputs-3: it was aligned without a word, 83 triggers off after a minute
	camera(tmp_path, "CamA", STEADY, jitter_s=0.2 / FPS)
	camera(tmp_path, "CamB", frames_of(STEADY, [(0, 99, fps)]), seed=6)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert cams["CamA"]["aligned"] and cams["CamB"]["trigger_check"] == "unconfirmed"


@pytest.mark.parametrize("hours", [0.1, 3])
def test_clocks_that_drift_apart_part_no_good_cameras(tmp_path, hours):
	# r2-environment-3: 100 ppm between two clocks, 1 s after 3 h
	pulses = np.arange(int(hours * 3600 * 30)) / 30
	for name, ppm in (("CamA", -50), ("CamB", 0), ("CamC", 50)):
		camera(tmp_path, name, pulses, ppm=ppm, fps=30)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert {c["trigger_check"] for c in cams.values()} == {"passed"} and {c["last_trigger"] for c in cams.values()} == {len(pulses)}


@pytest.mark.parametrize("record", ["external", "arduino", "pico"])
def test_frames_after_a_long_pause_are_on_their_triggers(tmp_path, record):
	# fuzz 2/13: the middle step of whole us, 20 ppm too long, over a pause of 20 min
	bouts = [(300, 5.0), (300, 1205.0)]
	pulses = bout_pulses(bouts)
	for i, name in enumerate(("CamA", "CamB")):
		folder = camera(tmp_path, name, pulses, ppm=0.0, jitter_s=0.0, seed=i) is not None and tmp_path / name
		ft = np.load(folder / "frametimes.npy")
		np.save(folder / "frametimes.npy", np.array([ft[0], np.floor(ft[1] * 1e6 + 1e-3) / 1e6]))
	if record == "pico":
		pico_record(tmp_path, bouts)
	elif record == "arduino":
		(tmp_path / "trigger.json").write_text(json.dumps({"triggerStarted": True, "readyBeforeTrigger": ["CamA", "CamB"]}))
	summary = align.Run(str(tmp_path), log=lambda *_: None)
	assert int(aligned(tmp_path, "CamA")[300]["trigger"]) == 72001
	assert [(p["first_trigger"], p["triggers"]) for p in summary["trigger_pauses"]] == [(301, 71700)]


def test_a_ratcam_stays_on_the_trigger_after_a_long_pause(tmp_path):
	# fuzz 3/14: its clock 20 ppm fast, 290 s between two bouts at 100 fps
	pulses = np.array([*range(100), *range(29100, 29200)]) / 100
	camera(tmp_path, "CamA", pulses, fps=100, ppm=0.0)
	folder = tmp_path / "Eye"
	folder.mkdir()
	us = np.rint(pulses * 1e6 * (1 + 20e-6)).astype(int)
	with open(folder / "ratcam_sync.csv", "w", newline="") as f:
		csv.writer(f).writerows([("pulse", "t_us", "host_ns"), *((i, t, HOST0 + int(p * 1e9)) for i, (t, p) in enumerate(zip(us,
			pulses), 1))])
	with open(folder / "ratcam_frames.csv", "w", newline="") as f:
		csv.writer(f).writerows([("frame", "t_us"), *enumerate(us, 1)])
	np.save(folder / "frametimes.npy", np.array([np.arange(1, 201), us / 1e6]))
	write_meta(folder, cameraName="Eye", cameraMake="ratcam", frameRate=100)
	align.Run(str(tmp_path), log=lambda *_: None)
	assert int(aligned(tmp_path, "CamA")[-1]["trigger"]) == 29200
	assert float(aligned(tmp_path, "Eye")[-1]["trigger"]) == pytest.approx(29200, abs=0.1)


def test_a_ready_camera_whose_first_frames_were_lost_keeps_its_triggers(tmp_path):
	# fuzz 2/7: the first ffmpeg stopped with frames 1 to 30 in it, so they have no rows
	camera(tmp_path, "CamA", STEADY[30:], first=31)
	camera(tmp_path, "CamB", STEADY)
	(tmp_path / "trigger.json").write_text(json.dumps({"triggerStarted": True, "readyBeforeTrigger": ["CamA", "CamB"]}))
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert (cams["CamA"]["first_trigger"], cams["CamB"]["first_trigger"]) == (31, 1) and not cams["CamA"]["start_unsure"]


def test_a_ready_camera_that_seems_to_have_missed_its_first_triggers_is_unsure(tmp_path):
	# fuzz 2/14: it missed two, and its frames take 0.4 of a period longer to arrive
	camera(tmp_path, "CamA", STEADY)
	camera(tmp_path, "CamB", STEADY[2:], lag_s=0.006 + 0.0067)
	(tmp_path / "trigger.json").write_text(json.dumps({"triggerStarted": True, "readyBeforeTrigger": ["CamA", "CamB"]}))
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert cams["CamB"]["start_unsure"] and "may have missed its first 2" in cams["CamB"]["warnings"][-1]
	assert not cams["CamA"]["start_unsure"]


def test_a_camera_whose_frames_take_most_of_a_period_beside_a_ratcam_is_unsure(tmp_path):
	# fuzz 1/15: it was put a trigger late, and called sure
	camera(tmp_path, "CamA", STEADY, lag_s=0.85 / FPS)
	ratcam(tmp_path, "Eye", 1, 3600, duration_s=59.0, pulse_times=list(STEADY))
	assert align.Run(str(tmp_path), log=lambda *_: None)["cameras"]["CamA"]["start_unsure"]


@pytest.mark.parametrize("which", ["ended", "began"])
def test_a_pause_while_one_camera_is_not_recording_is_the_triggers(tmp_path, which):
	# fuzz 1/2 and 3/1: every other camera was said to have missed those pulses
	pulses = np.delete(STEADY, np.arange(200, 250))
	camera(tmp_path, "CamA", pulses)
	camera(tmp_path, "CamB", pulses, seed=2)
	camera(tmp_path, "CamC", STEADY[:100] if which == "ended" else STEADY[400:], seed=3)
	summary = align.Run(str(tmp_path), log=lambda *_: None)
	assert [(p["first_trigger"], p["triggers"]) for p in summary["trigger_pauses"]] == [(201, 50)]
	assert [c["missed_by_camera"] for c in summary["cameras"].values()] == [0, 0, 0]
	assert {c["trigger_check"] for c in summary["cameras"].values()} == {"passed"}


def test_pauses_of_no_whole_number_of_periods_part_no_cameras(tmp_path):
	# An external trigger stopped and started again 20 times, 40.5 periods each: 40 by one clock, 41 by the other
	gaps = np.where(np.arange(1, 2000) % 95 == 0, 40.5, 1.0)
	pulses = np.concatenate([[0], np.cumsum(gaps)]) / FPS
	for i, (n, ppm) in enumerate((("CamA", 40.0), ("CamB", -40.0), ("CamC", 0.0))):
		camera(tmp_path, n, pulses, ppm=ppm, jitter_s=5e-6, seed=i)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert {c["trigger_check"] for c in cams.values()} == {"passed"}, cams
	assert len({c["last_trigger"] for c in cams.values()}) == 1


# ------------------------------------------------------------------ the limits themselves (found missing by planting bugs)

def slip(pulses, at, frames, periods):
	"""A camera held up at a pulse: its next frames each need so many periods, then it is on the pulses again."""
	t, i = list(pulses[:at + 1]), at
	for n in range(frames):
		t.append(pulses[at] + (n + 1) * periods * PERIOD)
	i = int(np.searchsorted(pulses, t[-1] + 1e-6, side="right"))
	return np.concatenate([t, pulses[i:]])


PERIOD = 16666e-6


@pytest.mark.parametrize("frames,said", [(1, "passed"), (3, "passed"), (4, "unconfirmed"), (9, "refused")])
def test_how_far_a_count_may_be_from_the_boxes(tmp_path, frames, said):
	# Each frame of 1.34 periods is counted as one: 9 of them are 3 pulses too few, and 4 are one. 3 took four pulses, and are
	# counted as that (align.OnBeat), and one is a late frame
	camera(tmp_path, "CamA", slip(STEADY, 1000, frames, 1.34))
	box_record(tmp_path, STEADY, ["CamA"])
	c = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]["CamA"]
	assert c["trigger_check"] == said, c
	if said != "passed":
		assert c["trigger_check_from_frame"] == pytest.approx(1002, abs=75)


@pytest.mark.parametrize("share", [0.998, 0.9995])
def test_a_count_tells_a_camera_a_little_slow(tmp_path, share):
	camera(tmp_path, "CamA", frames_of(np.arange(36000) * PERIOD, [(0, 1e9, share / PERIOD)]))
	box_record(tmp_path, np.arange(36000), ["CamA"])
	assert align.Run(str(tmp_path), log=lambda *_: None)["cameras"]["CamA"]["trigger_check"] == "refused"


def test_a_camera_whose_frames_all_come_later_from_some_moment_on_is_not_refused(tmp_path):
	# A queue that never empties again: 0.1 s behind to the end. By its own clock it kept every pulse
	camera(tmp_path, "CamA", np.arange(12000) * PERIOD)
	path = tmp_path / "CamA" / "hosttimes.npy"
	h = np.load(path)
	h[6000:] += 100_000_000
	np.save(path, h)
	box_record(tmp_path, np.arange(12000), ["CamA"])
	assert align.Run(str(tmp_path), log=lambda *_: None)["cameras"]["CamA"]["aligned"]


@pytest.mark.parametrize("off,most", [(0.0, triggercheck.CAMERA_OFF), (0.015, triggercheck.EYE_OFF)])
def test_a_hold_up_of_a_third_of_a_short_recording_moves_no_clock(off, most):
	t = np.arange(480) / 60
	h = HOST0 + t * (1 + off) * 1e9 + 5e6
	late = (h > h[150]) & (h < h[150] + 2.6e9)
	at = triggercheck.Drift(t, np.where(late, h[150] + 2.6e9, h).astype(np.int64), most)
	assert np.abs(at - h / 1e9).max() < (0.004 if not off else 0.5 * 8 * triggercheck.EYE_OFF)


def test_an_unsteady_camera_that_misses_pulses_is_not_refused(tmp_path):
	# 10 % fewer frames, and steps that don't say how many pulses they are
	camera(tmp_path, "CamA", np.delete(STEADY, np.arange(5, 3595, 10)), jitter_s=0.35 / FPS)
	box_record(tmp_path, STEADY, ["CamA"])
	assert align.Run(str(tmp_path), log=lambda *_: None)["cameras"]["CamA"]["aligned"]


def test_a_refused_camera_stays_refused(tmp_path):
	# It free-runs through the Pico's pauses, 0.2 % slow: inside a bout, that alone is a doubt
	camera(tmp_path, "CamA", bout_pulses(BOUTS))
	camera(tmp_path, "CamB", np.arange(int(110 * FPS)) / (FPS * 0.998), seed=2)
	pico_record(tmp_path, BOUTS)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert cams["CamB"]["trigger_check"] == "refused" and "made no pulses" in cams["CamB"]["trigger_check_why"]


def test_a_pico_log_that_also_holds_an_earlier_session(tmp_path):
	camera(tmp_path, "CamA", bout_pulses(BOUTS))
	pico_record(tmp_path, BOUTS)
	log, = (tmp_path / "pico").glob("*/timestamps.txt")
	text = log.read_text()
	log.write_text(text.replace("2400 pulses", "2399 pulses").replace("pulses=4200", "pulses=4199") + text)
	s = align.Run(str(tmp_path), log=lambda *_: None)
	assert (s["trigger_record"]["evidence"], s["trigger_record"]["pulses"]) == ("count", 4200)


def test_more_slow_cameras_than_good_ones_without_a_record_are_none_of_them_refused(tmp_path):
	for i, n in enumerate(("CamA", "CamB", "CamC")):
		camera(tmp_path, n, frames_of(STEADY, [(0, 99, 40.6)]), seed=i)
	camera(tmp_path, "CamD", STEADY, seed=9)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert {c["trigger_check"] for c in cams.values()} == {"unconfirmed"}


def test_one_good_camera_and_one_a_little_slow_are_both_said(tmp_path):
	camera(tmp_path, "CamA", STEADY)
	camera(tmp_path, "CamB", frames_of(STEADY, [(0, 99, 59.4)]), seed=1)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert {c["trigger_check"] for c in cams.values()} == {"unconfirmed"}


def test_a_slow_camera_that_looks_like_every_other_pulse_is_not_taken_for_the_trigger(tmp_path):
	# Two cameras on a trigger 1 % slow, and one at 30.0, whose steps are two pulses of the 60 set
	for i, (n, fps) in enumerate((("CamA", 59.4), ("CamB", 59.4), ("CamC", 30.0))):
		camera(tmp_path, n, np.arange(int(60 * fps)) / fps, seed=i)
	s = align.Run(str(tmp_path), log=lambda *_: None)
	assert s["trigger_rate_hz"] == pytest.approx(59.4, rel=1e-3) and s["cameras"]["CamC"]["trigger_check"] != "passed"
	assert s["cameras"]["CamA"]["aligned"] and s["cameras"]["CamB"]["aligned"]


def test_pulses_the_last_camera_recording_missed_are_no_pause(tmp_path):
	camera(tmp_path, "CamA", STEADY[:100])
	camera(tmp_path, "CamB", np.delete(STEADY, np.arange(200, 250)), seed=2)
	s = align.Run(str(tmp_path), log=lambda *_: None)
	assert s["trigger_pauses"] == [] and s["cameras"]["CamB"]["missed_by_camera"] == 50


def test_a_pause_is_placed_by_the_cameras_that_kept_to_the_trigger(tmp_path):
	pulses = np.delete(STEADY, np.arange(3000, 3050))
	for i, n in enumerate(("CamA", "CamB")):
		camera(tmp_path, n, pulses, seed=i)
	camera(tmp_path, "CamC", frames_of(pulses, [(0, 99, 59.4)]), seed=2) # 30 pulses behind by then
	s = align.Run(str(tmp_path), log=lambda *_: None)
	assert s["cameras"]["CamC"]["trigger_check"] == "unconfirmed"
	assert [(p["first_trigger"], p["triggers"]) for p in s["trigger_pauses"]] == [(3001, 50)]


def test_a_box_whose_first_pulses_no_camera_was_there_for(tmp_path):
	# Nothing says they were waiting, and the first frame of all is the 6th pulse's: trigger 1 is still the first pulse
	for i, n in enumerate(("CamA", "CamB")):
		camera(tmp_path, n, STEADY[5:], seed=i)
	for n in ("CamA", "CamB"): # camera() takes its first time for the first pulse's
		h = np.load(tmp_path / n / "hosttimes.npy")
		assert h[0] > HOST0 + 5 * 16e6
	box_record(tmp_path, STEADY, ["CamA"])
	path = tmp_path / "box" / "campy-box.cameras.json"
	record = json.loads(path.read_text())
	record["ready_before_pulses"] = None
	path.write_text(json.dumps(record))
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert [(c["first_trigger"], c["trigger_check"]) for c in cams.values()] == [(6, "passed")] * 2


def test_one_stray_frame_before_the_boxes_first_pulse_is_said(tmp_path):
	camera(tmp_path, "CamA", np.concatenate([[-2.0], STEADY]))
	box_record(tmp_path, STEADY, ["CamA"])
	c = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]["CamA"]
	assert c["trigger_check"] == "unconfirmed" and "before the operant box's board made its first pulse" in c["trigger_check_why"]


def test_a_camera_that_ran_before_the_pulses_is_refused_for_it(tmp_path):
	# 5 s of 10 minutes: under 1 % of its frames, but they came one after another
	pulses = np.arange(36000) * PERIOD
	camera(tmp_path, "CamA", np.concatenate([np.arange(-300, 0) * PERIOD + 0.004, pulses]))
	box_record(tmp_path, pulses, ["CamA"])
	c = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]["CamA"]
	assert c["trigger_check"] == "refused" and "has 270 frames from while" in c["trigger_check_why"].replace("271", "270").replace(
		"269", "270")


@pytest.mark.parametrize("slow", [False, True])
def test_a_camera_alone_after_its_ratcam_stopped_is_said(tmp_path, slow):
	camera(tmp_path, "CamA", frames_of(STEADY, [(30, 1e9, 40.6)] if slow else ()))
	ratcam(tmp_path, "Eye", 1, 1200, duration_s=19.0, pulse_times=list(STEADY[:1200]))
	c = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]["CamA"]
	assert c["trigger_check"] == "unconfirmed" and (slow or "saw only part" in c["trigger_check_why"])


def test_a_camera_put_on_another_trigger_than_the_ratcam_saw_is_said(tmp_path):
	# trigger.json says it was waiting, so it starts at trigger 1; the RatCam saw 5 pulses before its first frame
	camera(tmp_path, "CamA", STEADY[5:])
	ratcam(tmp_path, "Eye", 1, 3600, duration_s=59.0, pulse_times=list(STEADY))
	(tmp_path / "trigger.json").write_text(json.dumps({"triggerStarted": True, "readyBeforeTrigger": ["CamA"]}))
	c = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]["CamA"]
	assert c["trigger_check"] == "unconfirmed" and "5 pulses later" in c["trigger_check_why"]


def test_a_camera_without_one_whole_bout_goes_by_anothers(tmp_path):
	# An hour between the bouts, the two clocks 40 ppm apart (9 pulses): CamB lacks a frame in every bout
	bouts = [(600, 5.0), (600, 3605.0), (600, 7205.0)]
	pulses = bout_pulses(bouts)
	camera(tmp_path, "CamA", pulses, pc_ppm=40.0)
	missed = [300, 600, 1500]
	camera(tmp_path, "CamB", np.delete(pulses, missed), seed=2, pc_ppm=40.0)
	pico_record(tmp_path, bouts)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	true = np.rint(pulses * FPS).astype(int) + 1
	assert [c["trigger_check"] for c in cams.values()] == ["passed", "passed"]
	assert [int(r["trigger"]) for r in aligned(tmp_path, "CamA")] == true.tolist()
	assert [int(r["trigger"]) for r in aligned(tmp_path, "CamB")] == np.delete(true, missed).tolist()


def test_a_camera_whose_frames_take_half_a_period_longer_than_the_whole_ones(tmp_path):
	# Which of two pulses its first frame is, nothing says; but every bout goes by the same answer
	bouts = [(300, 5.0 + 20 * i) for i in range(12)]
	pulses = bout_pulses(bouts)
	camera(tmp_path, "CamA", pulses)
	missed = np.array([300 * i + 150 for i in range(12)])
	camera(tmp_path, "CamB", np.delete(pulses, np.concatenate([[0], missed])), lag_s=0.006 + 0.5 / FPS, jitter_s=4e-5, seed=2)
	pico_record(tmp_path, bouts)
	c = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]["CamB"]
	got = np.array([int(r["trigger"]) for r in aligned(tmp_path, "CamB")])
	off = got - np.delete(np.rint(pulses * FPS).astype(int) + 1, np.concatenate([[0], missed]))
	assert len(set(off.tolist())) == 1 and abs(off[0]) <= 1 and c["start_unsure"], (set(off.tolist()), c)


@pytest.mark.parametrize("at", [0.75, 0.8])
def test_late_arrivals_at_the_end_of_a_bout_move_no_clock(tmp_path, at):
	# The bout ends just into a minute of its own, and those few frames all came 1.5 s late: a good camera was 67 pulses "off"
	bouts = [(120, 5.0), (482, 297.0), (122, 595.033333)]
	camera(tmp_path, "CamA", bout_pulses(bouts))
	path = tmp_path / "CamA" / "hosttimes.npy"
	h = np.load(path)
	i = int(at * (len(h) - 1))
	np.save(path, np.where((h >= h[i]) & (h < h[i] + 1.5e9), h[i] + int(1.5e9), h))
	pico_record(tmp_path, bouts)
	assert align.Run(str(tmp_path), log=lambda *_: None)["cameras"]["CamA"]["trigger_check"] == "passed"


def test_a_few_frames_an_hour_later_still_tell_the_clock(tmp_path):
	# CamB ends 49 frames into the second bout, and some of its frames in the first came late
	bouts = [(141, 5.0), (143, 3607.35)]
	pulses = bout_pulses(bouts)
	camera(tmp_path, "CamA", pulses)
	camera(tmp_path, "CamB", pulses[:190], jitter_s=2e-5, seed=1)
	path = tmp_path / "CamB" / "hosttimes.npy"
	h = np.load(path)
	np.save(path, np.where((h >= h[118]) & (h < h[118] + 1e9), h[118] + int(1e9), h))
	pico_record(tmp_path, bouts)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert [c["trigger_check"] for c in cams.values()] == ["passed", "passed"]
	assert [int(r["trigger"]) for r in aligned(tmp_path, "CamB")] == (np.rint(pulses[:190] * FPS).astype(int) + 1).tolist()


def test_a_camera_at_two_and_a_half_pulses_a_frame_never_passes_two_off(tmp_path):
	# For a second: each step is counted as 2 or as 3, and the count can go two pulses off and come back
	bouts = [(656, 5.0)]
	pulses = bout_pulses(bouts)
	t, off = frames_of(pulses, [(0.0, 1.0, 24.0)]), {}
	for seed in range(12):
		root = tmp_path / str(seed)
		root.mkdir()
		camera(root, "CamA", t, seed=seed)
		pico_record(root, bouts)
		said = align.Run(str(root), log=lambda *_: None)["cameras"]["CamA"]["trigger_check"]
		got = np.array([int(r["trigger"]) for r in aligned(root, "CamA")])
		off.setdefault(said, []).append(float(np.abs(got - 1 - np.interp(t, pulses, np.arange(len(pulses)))).max()))
	assert max(off["passed"]) < 1.6 and max(off["unconfirmed"]) > 1.9, off


def test_a_bout_far_from_any_whole_one_is_said(tmp_path):
	# Two hours apart, bouts of 2 s: how fast the clocks run can't be told so well from 2 s of frames
	bouts = [(120, 5.0), (120, 7207.0)]
	pulses = bout_pulses(bouts)
	camera(tmp_path, "CamA", np.delete(pulses, [50, 170]), jitter_s=5e-5)
	camera(tmp_path, "CamB", pulses[:239], jitter_s=5e-5, seed=1)
	pico_record(tmp_path, bouts)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert {c["trigger_check"] for c in cams.values()} == {"unconfirmed"}
	assert "120 min from the nearest one" in cams["CamA"]["trigger_check_why"]


def test_a_camera_a_little_slow_without_a_whole_bout_does_not_say_how_the_clocks_run(tmp_path):
	# Alone, at every other pulse but 0.015 % slow: 3 pulses in the 5 minutes between two bouts
	bouts = [(120, 5.0), (120, 297.0)]
	pulses = bout_pulses(bouts)
	t = np.concatenate([pulses[a] + np.arange(60) * 2 / FPS / 0.99985 for a in (0, 120)])
	t[60:] += 292 * 1.5e-4
	camera(tmp_path, "CamA", t)
	pico_record(tmp_path, bouts)
	assert align.Run(str(tmp_path), log=lambda *_: None)["cameras"]["CamA"]["trigger_check"] != "passed"


def test_a_slow_camera_settles_no_pause_for_the_good_ones(tmp_path):
	# Its last frame before the pause was off the beat, so its pause wasn't of whole periods; theirs was 63
	gaps = np.ones(600)
	gaps[90] = 63.0
	pulses = np.concatenate([[0], np.cumsum(gaps)]) * PERIOD
	for i in range(3):
		camera(tmp_path, "Good{}".format(i), pulses, ppm=10.0 * i, seed=i)
	for i, fps in enumerate((30.7, 61.4, 58.8, 44.1)):
		camera(tmp_path, "Slow{}".format(i), frames_of(pulses, [(0.0, 3.0, fps)]), seed=10 + i)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert [cams["Good{}".format(i)]["last_trigger"] for i in range(3)] == [663] * 3 # (four slow ones: none can be sure)


def test_a_steady_and_an_unsteady_camera_agree_how_long_the_pauses_were(tmp_path):
	# 3.56 and 3.87 periods: 7 pulses in all, though each alone is nearer to 4
	gaps = np.ones(600)
	gaps[60], gaps[70] = 3.56, 3.87
	pulses = np.concatenate([[0], np.cumsum(gaps)]) * PERIOD
	camera(tmp_path, "CamA", pulses, jitter_s=5e-4)
	camera(tmp_path, "CamB", pulses, seed=1)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert [(c["trigger_check"], c["last_trigger"]) for c in cams.values()] == [("passed", 606.0)] * 2


@pytest.mark.parametrize("at", [255, 264, 273, 291, 300])
def test_pauses_of_quarter_periods_part_no_cameras(tmp_path, at):
	gaps = np.ones(600)
	gaps[60], gaps[282], gaps[300] = 3.0, 3.25, 3.25
	pulses = np.concatenate([[0], np.cumsum(gaps)]) * PERIOD
	camera(tmp_path, "CamA", pulses)
	camera(tmp_path, "CamB", np.delete(pulses, np.arange(at, at + 30)), seed=1)
	s = align.Run(str(tmp_path), log=lambda *_: None)
	assert [c["trigger_check"] for c in s["cameras"].values()] == ["passed", "passed"]
	assert [c["period_ms_own_clock"] for c in s["cameras"].values()] == [pytest.approx(PERIOD * 1e3 * (1 + 20e-6), rel=2e-6)] * 2


def test_the_picos_record_says_how_long_a_pause_was(tmp_path):
	# 3 hours, in which the camera's clock went 1 ppm faster than before and after: 0.65 of a pulse
	bouts = [(600, 5.0), (600, 5.0 + 3 * 3600)]
	pulses = bout_pulses(bouts)
	camera(tmp_path, "CamA", pulses)
	path = tmp_path / "CamA" / "frametimes.npy"
	ft = np.load(path)
	ft[1, 600:] += 3 * 3600 * 1e-6
	np.save(path, ft)
	pico_record(tmp_path, bouts)
	s = align.Run(str(tmp_path), log=lambda *_: None)
	assert int(aligned(tmp_path, "CamA")[600]["trigger"]) == 3 * 3600 * FPS + 1 and s["cameras"]["CamA"]["trigger_check"] == "passed"


def test_a_pause_of_hours_that_nothing_counted_is_said(tmp_path):
	pulses = np.concatenate([STEADY[:600], 3 * 3600 + STEADY[:600]])
	for i, n in enumerate(("CamA", "CamB")):
		camera(tmp_path, n, pulses, seed=i)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert {c["trigger_check"] for c in cams.values()} == {"unconfirmed"} and "3.0 hours" in cams["CamA"]["trigger_check_why"]


def test_a_free_running_camera_nearer_to_the_rate_set_is_not_taken_for_the_trigger(tmp_path):
	# June 2026: the trigger ran at 39.959 for a set 40, and a camera on its own clock at 40.000
	pulses = np.arange(4800) / 39.959
	for i, (n, t) in enumerate((("CamA", pulses), ("CamB", np.arange(4800) / 40.0), ("CamC", pulses))):
		camera(tmp_path, n, t, fps=40, ppm=0.0, seed=i)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert [c["trigger_check"] for c in cams.values()] == ["passed", "unconfirmed", "passed"]


def test_of_two_cameras_the_one_at_every_pulse_says_the_rate(tmp_path):
	# 59.4 (a board 1 % slow) and 30.0, whose steps are two pulses of exactly the 60 set
	camera(tmp_path, "CamA", np.arange(3564) / 59.4)
	camera(tmp_path, "CamB", np.arange(1800) / 30.0, seed=2)
	assert align.Run(str(tmp_path), log=lambda *_: None)["trigger_rate_hz"] == pytest.approx(59.4, rel=2e-3)


def test_two_pauses_of_half_periods_are_as_long_for_a_camera_that_saw_neither_end(tmp_path):
	gaps = np.ones(600)
	gaps[311] = gaps[313] = 3.5
	pulses = np.concatenate([[0], np.cumsum(gaps)]) / FPS
	camera(tmp_path, "CamA", pulses)
	camera(tmp_path, "CamB", np.delete(pulses, np.arange(300, 330)), seed=2)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert [(c["trigger_check"], c["last_trigger"]) for c in cams.values()] == [("passed", 606.0)] * 2


def numbers_apart(root, kept):
	"""How far apart the cameras' trigger numbers of one pulse are at most. kept: {camera: which pulses it has a frame for}."""
	got = {}
	for name, keep in kept.items():
		for pulse, row in zip(np.flatnonzero(keep).tolist(), aligned(root, name)):
			got.setdefault(pulse, set()).add(int(row["trigger"]))
	return max((max(x) - min(x) for x in got.values()), default=0)


def paused_cameras(root, pauses, missed, n=601, **how):
	"""Cameras on a trigger paused for so many periods after a pulse ({place from 0: periods}), each lacking these pulses."""
	gaps = np.ones(n - 1)
	for at, periods in pauses.items():
		gaps[at] = periods
	pulses = np.concatenate([[0], np.cumsum(gaps)]) * PERIOD
	kept = {}
	for i, (name, lost) in enumerate(missed.items()):
		kept[name] = np.ones(n, bool)
		kept[name][np.r_[lost].astype(int)] = False
		camera(root, name, pulses[kept[name]], ppm=0.0, lag_s=0.0078 if i % 2 else 0.006, seed=i, **how)
	return pulses, kept


def all_as_one(root, kept):
	s = align.Run(str(root), log=lambda *_: None)
	assert {c["trigger_check"] for c in s["cameras"].values()} == {"passed"}, {n: c.get("trigger_check_why") for n, c in
		s["cameras"].items()}
	assert numbers_apart(root, kept) == 0


@pytest.mark.parametrize("at", [147, 171, 195, 210, 300])
def test_a_camera_that_missed_a_stretch_across_an_uneven_pause_is_as_good_as_the_others(tmp_path, at):
	# 3.5 periods, which one clock takes for 3 and the next for 4. CamC, with the most frames, lacks 200 pulses around it (from
	# at on), and had counted the pause for all of them: where the others didn't find theirs in that gap, CamC was unconfirmed
	# (found by a property test, 30 December 2026)
	_, kept = paused_cameras(tmp_path, {60: 3.0, 340: 3.5}, {"CamA": [100, 150, 220, *range(401, 601)], "CamB": [0, *range(401, 601)],
		"CamC": range(at, at + 200)})
	all_as_one(tmp_path, kept)


def test_a_pause_all_but_whole_after_an_uneven_one_is_one_length(tmp_path):
	# A camera counts on with what the pause before was off: 207.97 periods were 207 for one and 208 for the next
	_, kept = paused_cameras(tmp_path, {90: 37.52, 280: 207.97, 400: 15.53, 530: 8.5}, {"CamA": range(401, 515), "CamB": range(88, 265),
		"CamC": [*range(82, 92), *range(182, 286)], "CamD": range(531, 560)})
	all_as_one(tmp_path, kept)


@pytest.mark.parametrize("at", [235, 250])
def test_two_pauses_in_one_cameras_gap_are_counted_as_the_other_cameras_counted_them(tmp_path, at):
	# CamA lacks the first two pauses in one gap, CamB saw only the second of them and CamC only the first. At 235, all three
	# had passed with their numbers 1 apart
	_, kept = paused_cameras(tmp_path, {300: 40.5, 380: 27.5, 500: 33.5}, {"CamA": range(290, 390), "CamB": range(at, at + 70),
		"CamC": range(370, 520)})
	all_as_one(tmp_path, kept)


def test_a_camera_on_a_clock_of_its_own_fills_no_pause(tmp_path):
	# As fast as the trigger to 0.3 %, and with frames all through its pauses: the other cameras still count those alike
	pulses, kept = paused_cameras(tmp_path, {150: 40.5, 300: 33.5, 450: 21.5}, {"CamA": range(140, 180), "CamB": range(430, 452),
		"CamC": []})
	camera(tmp_path, "Free", np.arange(0.004, pulses[-1], PERIOD * 1.003), seed=9)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert [cams[n]["trigger_check"] for n in kept] == ["passed"] * 3 and cams["Free"]["trigger_check"] != "passed", cams
	assert numbers_apart(tmp_path, kept) == 0


def test_two_uneven_pauses_are_together_as_long_as_they_were(tmp_path):
	# 67.5 and 77.94: 145.44 periods, 145 pulses. Each rounded for itself, they were 144: CamA's frame before the first, and
	# CamB's after it, are no one camera's step
	pulses, kept = paused_cameras(tmp_path, {110: 67.5, 900: 77.94}, {"CamA": range(111, 120), "CamB": range(2, 111)}, n=1350)
	all_as_one(tmp_path, kept)
	assert int(aligned(tmp_path, "CamA")[-1]["trigger"]) == 1 + round(pulses[-1] / PERIOD)


@pytest.mark.parametrize("bout", [1, 2, 5])
@pytest.mark.parametrize("periods", [0.3, 0.7, 0.85, 1, 1.3, 2, 20, 20.5])
@pytest.mark.parametrize("pause", [18000.5, 216000.3])
def test_a_stretch_of_late_frames_moves_no_camera(tmp_path, pause, periods, bout):
	# 10 s of pulses every 5 minutes, or every hour, and CamB's frames of one of them all reached the computer late: by them its
	# pause before is that much longer than CamA's, which its own clock denies. (Where such frames put its first one is another
	# matter.)
	paused_cameras(tmp_path, {600 * i - 1: pause for i in range(1, 6)}, {"CamA": [], "CamB": []}, n=3600)
	late = np.load(tmp_path / "CamB" / "hosttimes.npy")
	late[600 * bout:600 * bout + 600] += int(periods * PERIOD * 1e9)
	np.save(tmp_path / "CamB" / "hosttimes.npy", late)
	align.Run(str(tmp_path), log=lambda *_: None)
	a, b = ([int(r["trigger"]) for r in aligned(tmp_path, name)] for name in ("CamA", "CamB"))
	assert len({x - y for x, y in zip(a, b)}) == 1


def test_a_pause_is_the_uneven_step_and_not_the_longer_gap_beside_it(tmp_path):
	# CamA lacks nine pulses right before the pause of 3.5, and CamB right after it: CamC has frames in both gaps
	_, kept = paused_cameras(tmp_path, {300: 3.5, 600: 4.5}, {"CamA": [*range(291, 300), *range(592, 600)], "CamB": [*range(302, 311),
		*range(602, 610)], "CamC": []}, n=900)
	all_as_one(tmp_path, kept)


@pytest.mark.parametrize("between", [1, 2])
def test_two_pauses_with_a_frame_or_two_between_them_are_two(tmp_path, between):
	# 24.5 and 70.5 are 95 together: that is no frame that came late. CamB has all the frames between them, CamA the last ones
	_, kept = paused_cameras(tmp_path, {300: 24.5, 320: 60.5}, {"CamA": range(290, 321 - between), "CamB": [*range(322, 332)],
		"CamC": []})
	all_as_one(tmp_path, kept)


def test_a_pause_shorter_than_two_periods_is_as_long_for_a_camera_that_missed_a_pulse_beside_it(tmp_path):
	# 1.6 periods, twice: 2 and 1. CamB lacks the pulse after each, and sees 2.6: once 3, then 2
	_, kept = paused_cameras(tmp_path, {300: 1.6, 500: 1.6}, {"CamA": [], "CamB": [301, 501]})
	all_as_one(tmp_path, kept)


# ------------------------------------------------------------------ the files

def test_an_earlier_aligned_csv_of_a_refused_camera_is_set_aside(tmp_path):
	camera(tmp_path, "CamA", STEADY)
	camera(tmp_path, "CamB", frames_of(STEADY, [(0, 99, 40.6)]), seed=2)
	(tmp_path / "CamB" / "aligned.csv").write_text("frame,trigger,t_s\n1,1,0.0\n")
	out = []
	summary = align.Run(str(tmp_path), log=out.append)
	assert not (tmp_path / "CamB" / "aligned.csv").exists()
	assert (tmp_path / "CamB" / "aligned.old.csv").read_text().startswith("frame,trigger,t_s\n1,1,")
	b = summary["cameras"]["CamB"]
	assert b["frames_per_s"] == pytest.approx(40.6, abs=0.01) and "aligned.old.csv: don't use it" in b["warnings"][-1]
	assert "ran at 40.60 frames/s, and the trigger at 60.00" in "\n".join(out)
	assert json.loads((tmp_path / "alignment.json").read_text())["cameras"]["CamB"]["trigger_check"] == "refused"


@pytest.mark.parametrize("held", ["CamA/aligned.csv", "alignment.json"])
def test_an_align_stopped_midway_vouches_for_no_refused_camera(tmp_path, monkeypatch, held):
	# environment-3: an earlier run's files, and one of them can't be written
	camera(tmp_path, "CamA", STEADY)
	camera(tmp_path, "CamB", frames_of(STEADY, [(0, 99, 40.6)]), seed=2)
	(tmp_path / "CamB" / "aligned.csv").write_text("frame,trigger,t_s\n1,1,0.0\n")
	(tmp_path / "alignment.json").write_text("{}")
	real = open

	def Open(path, mode="r", *a, **k):
		if "w" in mode and str(path).replace(os.sep, "/").endswith(held):
			raise PermissionError(13, "held", str(path))
		return real(path, mode, *a, **k)
	monkeypatch.setattr("builtins.open", Open)
	with pytest.raises(PermissionError):
		align.Run(str(tmp_path), log=lambda *_: None)
	assert not (tmp_path / "CamB" / "aligned.csv").exists() and not (tmp_path / "alignment.json").exists()


def test_what_triggercheck_reads_without_a_record(tmp_path):
	assert triggercheck.Read(str(tmp_path)).evidence == "none"
	(tmp_path / "trigger.json").write_text("[1]")
	(tmp_path / "box").mkdir()
	(tmp_path / "box" / "campy-box.cameras.json").write_text("{cut sh")
	(tmp_path / "pico" / "2026-12-28").mkdir(parents=True)
	(tmp_path / "pico" / "2026-12-28" / "timestamps.txt").write_text("nothing of a session\n")
	assert triggercheck.Read(str(tmp_path), 60).evidence == "none"
