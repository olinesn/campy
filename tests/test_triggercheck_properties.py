"""
Property tests (Hypothesis) for which cameras kept to the trigger (campy/triggercheck.py), through campy-align on made-up
recordings whose true pulse for every frame is known, with the camera's, the computer's and the trigger's clocks each off
the others by as much as crystals are: a good camera is never refused, nor doubted, whatever happened to
it; and a camera whose count can be held against the trigger's own never passes with a frame two pulses from its own. Run
with HYPOTHESIS_PROFILE=explore for many more (docs/development.md).
"""

import csv, itertools, pathlib, tempfile

import numpy as np
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from campy import align
from test_align import HOST0
from test_triggercheck import FPS, aligned, arduino_record, bout_pulses, box_record, camera, frames_of, pico_record, ratcam

RECORDS = ("box", "pico", "ratcam", "arduino", "external")
PERIOD = 16666e-6


class Pulses(tuple):
	def __repr__(self): # what a failure prints
		steps = np.diff(self[0]) / PERIOD
		return "{} pulses, pauses {}, bouts {}".format(len(self[0]), [(int(i), round(float(steps[i]), 2)) for i in
			np.flatnonzero(steps > 1.5)], self[1])


@st.composite
def pulses_of(draw, record):
	"""The trigger's pulses (s from the first), and a Pico's bouts."""
	if record == "pico":
		at, bouts = 5.0, []
		for _ in range(draw(st.integers(1, 4))):
			n = draw(st.integers(120, 1500))
			bouts.append((n, at))
			at = round(at + n / FPS + draw(st.floats(3, 200) | st.sampled_from([290.0, 3600.0, 7200.0])), 6)
		return Pulses((bout_pulses(bouts), bouts))
	steps = np.ones(draw(st.integers(600, 3000)))
	if record in ("external", "ratcam"): # it can stop and start again, not on the beat
		for i in draw(st.lists(st.integers(6, len(steps) // 10 - 6), max_size=5, unique=True)):
			# ten pulses apart at least (docs/sync.md: What it can't see); of half periods, which two clocks round apart, on purpose
			steps[10 * i] = draw(st.floats(3, 900) | st.integers(3, 60).map(lambda whole: whole + 0.5))
	return Pulses((np.concatenate([[0], np.cumsum(steps)]) * PERIOD, None))


class Kept(tuple):
	def __new__(cls, keep):
		return super().__new__(cls, [np.asarray(keep)])

	def __repr__(self):
		at = np.flatnonzero(self[0])
		return "{} of {} pulses, {} to {}, longest gap {}".format(len(at), len(self[0]), at[0], at[-1], np.diff(at).max())


@st.composite
def good(draw, pulses, record):
	uneven = bool(np.any(np.abs(np.diff(pulses) / PERIOD - np.rint(np.diff(pulses) / PERIOD)) > 0.01))
	"""(which pulses it has a frame for, its clock's ppm, how unsteady its timestamps, how long its frames take to arrive)"""
	n = len(pulses)
	keep = np.ones(n, bool)
	first = draw(st.sampled_from([0, 0, 0, 1, 5, 40]))
	last = n - draw(st.sampled_from([0, 0, 0, 1, 30, n // 3]))
	keep[:first] = keep[last:] = False
	rng = np.random.default_rng(draw(st.integers(0, 99)))
	keep &= rng.random(n) > draw(st.sampled_from([0, 0, 0.01, 0.1]))
	hole = draw(st.sampled_from([0, 0, 30, 200]))
	if hole and last - first > 2 * hole + 100:
		at = draw(st.integers(first + 50, last - hole - 50))
		keep[at:at + hole] = False
	keep[first] = keep[last - 1] = True
	# 44 us at most on six real recordings. Ten times that is beyond placing a bout of 2 s two hours after the last by
	return Kept(keep), draw(st.floats(-50, 50)), draw(st.sampled_from([1e-6, 2e-5, 5e-5] + (
		[5e-4] if record != "pico" and not uneven else []))), draw(st.floats(0.001, 0.012))


def held_up(root, name, at, seconds):
	# Frames that reached the computer late, in order, and none lost
	path = root / name / "hosttimes.npy"
	h = np.load(path)
	i = int(at * (len(h) - 1))
	np.save(path, np.where((h >= h[i]) & (h < h[i] + seconds * 1e9), h[i] + int(seconds * 1e9), h))


PPM = st.sampled_from([0.0, 30.0, -30.0]) | st.floats(-60, 60) # the computer's clock against the trigger's


def write_record(root, record, pulses, bouts, names, pc_ppm):
	if record == "pico":
		pico_record(root, bouts)
	elif record == "box":
		box_record(root, pulses, names, pc_ppm=pc_ppm)
	elif record == "arduino":
		arduino_record(root, pulses, names)
	elif record == "ratcam":
		ratcam(root, "Eye", 1, len(pulses), duration_s=10.0, pulse_times=list(pulses))
		slew(root / "Eye", pc_ppm)


def slew(folder, pc_ppm):
	# A RatCam's pulses as they reached a computer whose clock is off
	path = folder / "ratcam_sync.csv"
	with open(path, newline="") as f:
		rows = list(csv.reader(f))
	with open(path, "w", newline="") as f:
		csv.writer(f).writerows([rows[0]] + [[k, t, HOST0 + int((int(h) - HOST0) * (1 + pc_ppm * 1e-6))] for k, t, h in rows[1:]])


def run(root):
	return align.Run(str(root), log=lambda *_: None)["cameras"]


def worst(root, name, times, pulses):
	"""
	How far (pulses) a camera's worst number is from where its frame fell between the pulses, on a timeline that counts on
	through the pauses, from its first frame.
	"""
	ratio = np.diff(pulses) / np.median(np.diff(pulses))
	steps = np.maximum(1, np.rint(ratio))
	at = np.interp(times, pulses, np.concatenate([[0], np.cumsum(steps)]))
	got = np.array([int(r["trigger"]) for r in aligned(root, name)])
	uneven = np.abs(ratio - steps) > 0.1 # a pause like this can be rounded either way
	return float(np.abs((got - got[0]) - (at - at[0])).max()) - int(uneven.sum())


def blind(bouts, kept, cam):
	"""
	Whether nothing can tell to the pulse where one of a camera's bouts begins, which is then said: a Pico's, that it lacks a
	frame of, far from any that it has whole itself, or (when it has none) that the one other camera has that it goes by.
	"""
	if bouts is None:
		return False
	first = np.cumsum([0] + [n for n, _ in bouts])
	whole = [[bool(keep[0][a:a + n].all()) for a, (n, _) in zip(first, bouts)] for keep in kept]
	by = [whole[cam]] if any(whole[cam]) else [w for w in whole if any(w)] or [whole[cam]]
	return any(min([abs(start - s) for (_, s), w in zip(bouts, one) if w], default=1e9) > 60 for one in by for i, (_, start) in
		enumerate(bouts) if not whole[cam][i])


def said_blind(cam):
	return cam["trigger_check"] == "unconfirmed" and "nothing says to the pulse where" in cam["trigger_check_why"]


@pytest.mark.parametrize("record", RECORDS)
@given(data=st.data(), n=st.integers(1, 4))
def test_a_good_camera_is_never_refused_nor_doubted(data, record, n):
	pulses, bouts = data.draw(pulses_of(record))
	cams = [data.draw(good(pulses, record)) for _ in range(n)]
	pc = data.draw(PPM)
	late = data.draw(st.none() | st.tuples(st.integers(0, n - 1), st.floats(0.2, 0.8), st.floats(0.05, 1.5)))
	with tempfile.TemporaryDirectory() as folder:
		root = pathlib.Path(folder)
		names = ["Cam{}".format(i) for i in range(n)]
		for i, (keep, ppm, jitter, lag) in enumerate(cams):
			camera(root, names[i], pulses[keep[0]], ppm=ppm, jitter_s=jitter, lag_s=lag, seed=i, pc_ppm=pc)
		if late is not None:
			held_up(root, names[late[0]], late[1], late[2])
		write_record(root, record, pulses, bouts, names, pc)
		said = run(root)
		for i, name in enumerate(names):
			if blind(bouts, [keep for keep, _, _, _ in cams], i) and said_blind(said[name]):
				continue
			assert said[name]["trigger_check"] == "passed", (name, said[name])
			assert worst(root, name, pulses[cams[i][0][0]], pulses) < 0.5
		# As many pulses between two of them in every camera. (Which one the first frame is on goes by when it reached the
		# computer: with cameras as far apart as here, one late starter can be a pulse off, and that isn't this rule's.)
		number = [dict(zip(np.arange(len(pulses))[cams[i][0][0]].tolist(), (int(r["trigger"]) for r in aligned(root, name)))) for
			i, name in enumerate(names) if said[name]["trigger_check"] == "passed"]
		for a, b in itertools.combinations(number, 2):
			assert len({a[pulse] - b[pulse] for pulse in a.keys() & b.keys()}) <= 1


# Left out: half a period late to within 6 %, which can be counted either way, and then the cameras can be said to be doubtful
# (the examples have two that are right), and several late within a few frames of each other or of a pause, which can still be
# miscounted
LATE = st.floats(0.05, 0.44) | st.floats(0.56, 0.95)


@given(late=st.dictionaries(st.integers(2, 898), LATE, max_size=12), n=st.integers(2, 4),
	lost=st.sampled_from([0, 0.01, 0.05]), pause=st.none() | st.integers(3, 60).map(lambda whole: whole + 0.5), eye=st.booleans())
@example(late={300: 0.3, 304: 0.7}, n=2, lost=0, pause=None, eye=False)
@example(late={300: 0.5, 600: 0.5}, n=3, lost=0.01, pause=None, eye=False)
@example(late={300: 0.5, 600: 0.5}, n=3, lost=0.01, pause=20.5, eye=False)
@example(late={70 * i: 0.9 for i in range(1, 13)}, n=2, lost=0, pause=None, eye=True)
def test_a_pulse_that_came_late_is_one_pulse(late, n, lost, pause, eye):
	# A trigger timed by a program: now and then a pulse comes late, and the next one is on the beat again
	late = {at: by for at, by in late.items() if abs(at - 450) > 8 and not any(0 < at - other < 4 for other in late)}
	pulses = np.arange(900) * PERIOD
	if pause:
		pulses[450:] += (pause - 1) * PERIOD
	for at, by in late.items():
		pulses[at] += by * PERIOD
	with tempfile.TemporaryDirectory() as folder:
		root, number = pathlib.Path(folder), []
		for i in range(n):
			keep = np.flatnonzero(np.random.default_rng(i).random(900) >= lost)
			camera(root, "Cam{}".format(i), pulses[keep], ppm=10.0 * i, seed=i)
			number.append(keep)
		if eye:
			ratcam(root, "Eye", 1, 900, duration_s=pulses[-1] + 1, pulse_times=list(pulses))
		said = run(root)
		assert {c["trigger_check"] for c in said.values()} == {"passed"}, said
		on_time = ~np.isin(np.arange(900), list(late))
		for name, keep in zip(said, number):
			off = np.array([int(r["trigger"]) for r in aligned(root, name)]) - keep
			for part in (keep < 450, keep >= 450): # a pause of half periods can be rounded either way
				assert len(set(off[part & on_time[keep]])) == 1, (name, off)


SLOW = st.floats(0.35, 0.985) | st.sampled_from([2 / 3, 0.4, 0.677, 0.75, 0.9]) | st.floats(1.02, 1.6)


@pytest.mark.parametrize("record", RECORDS)
@given(data=st.data(), n_good=st.integers(0, 3), n_slow=st.integers(1, 3))
def test_a_slow_camera_never_passes_with_wrong_numbers(data, record, n_good, n_slow):
	pulses, bouts = data.draw(pulses_of(record))
	spells, pc = [], data.draw(PPM)
	for _ in range(n_slow):
		rate, whole = FPS * data.draw(SLOW), data.draw(st.booleans())
		a = 0.0 if whole else data.draw(st.floats(0, 0.7)) * pulses[-1]
		spells.append([(a, 1e9 if whole else a + data.draw(st.floats(1, 20)), rate)])
	with tempfile.TemporaryDirectory() as folder:
		root = pathlib.Path(folder)
		times, kept = {}, []
		for i in range(n_good):
			keep, ppm, jitter, lag = data.draw(good(pulses, record))
			times["Good{}".format(i)] = pulses[keep[0]]
			kept.append(keep)
			camera(root, "Good{}".format(i), pulses[keep[0]], ppm=ppm, jitter_s=jitter, lag_s=lag, seed=i, pc_ppm=pc)
		for i, s in enumerate(spells):
			times["Slow{}".format(i)] = t = frames_of(pulses, s)
			camera(root, "Slow{}".format(i), t, ppm=10.0 * i, seed=10 + i, pc_ppm=pc)
		write_record(root, record, pulses, bouts, list(times), pc)
		said = run(root)
		count = record in ("box", "pico", "ratcam")
		for name, t in times.items():
			c = said[name]
			if name.startswith("Good"):
				assert c["trigger_check"] != "refused", (name, c)
				assert not count or c["trigger_check"] == "passed" or blind(bouts, kept, int(name[4:])) and said_blind(c), (name, c)
			# Without a count, more cameras have to have kept to the trigger than not
			if c["trigger_check"] == "passed" and (count or n_good > n_slow) and len(t) > 2:
				assert worst(root, name, t, pulses) < 2, (name, c)
