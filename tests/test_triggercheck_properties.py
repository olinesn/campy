"""
Property tests (Hypothesis) for which cameras kept to the trigger (campy/triggercheck.py), through campy-align on made-up
recordings whose true pulse for every frame is known: a good camera is never refused, nor doubted, whatever happened to
it; and a camera whose count can be held against the trigger's own never passes with a frame two pulses from its own. Run
with HYPOTHESIS_PROFILE=explore for many more (docs/development.md).
"""

import pathlib, tempfile

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from campy import align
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
			at = round(at + n / FPS + draw(st.floats(3, 200)), 6)
		return Pulses((bout_pulses(bouts), bouts))
	steps = np.ones(draw(st.integers(600, 3000)))
	if record in ("external", "ratcam"): # it can stop and start again, not on the beat
		for i in draw(st.lists(st.integers(60, len(steps) - 60), max_size=5, unique=True)):
			steps[i] = draw(st.floats(3, 900))
	return Pulses((np.concatenate([[0], np.cumsum(steps)]) * PERIOD, None))


class Kept(tuple):
	def __new__(cls, keep):
		return super().__new__(cls, [np.asarray(keep)])

	def __repr__(self):
		at = np.flatnonzero(self[0])
		return "{} of {} pulses, {} to {}, longest gap {}".format(len(at), len(self[0]), at[0], at[-1], np.diff(at).max())


@st.composite
def good(draw, pulses):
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
	return Kept(keep), draw(st.floats(-50, 50)), draw(st.sampled_from([1e-6, 2e-5, 5e-4])), draw(st.floats(0.001, 0.012))


def held_up(root, name, at, seconds):
	# Frames that reached the computer late, in order, and none lost
	path = root / name / "hosttimes.npy"
	h = np.load(path)
	i = int(at * (len(h) - 1))
	np.save(path, np.where((h >= h[i]) & (h < h[i] + seconds * 1e9), h[i] + int(seconds * 1e9), h))


def write_record(root, record, pulses, bouts, names):
	if record == "pico":
		pico_record(root, bouts)
	elif record == "box":
		box_record(root, pulses, names)
	elif record == "arduino":
		arduino_record(root, pulses, names)
	elif record == "ratcam":
		ratcam(root, "Eye", 1, len(pulses), duration_s=10.0, pulse_times=list(pulses))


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


@pytest.mark.parametrize("record", RECORDS)
@given(data=st.data(), n=st.integers(1, 4))
def test_a_good_camera_is_never_refused_nor_doubted(data, record, n):
	pulses, bouts = data.draw(pulses_of(record))
	cams = [data.draw(good(pulses)) for _ in range(n)]
	late = data.draw(st.none() | st.tuples(st.integers(0, n - 1), st.floats(0.2, 0.8), st.floats(0.05, 1.5)))
	with tempfile.TemporaryDirectory() as folder:
		root = pathlib.Path(folder)
		names = ["Cam{}".format(i) for i in range(n)]
		for i, (keep, ppm, jitter, lag) in enumerate(cams):
			camera(root, names[i], pulses[keep[0]], ppm=ppm, jitter_s=jitter, lag_s=lag, seed=i)
		if late is not None:
			held_up(root, names[late[0]], late[1], late[2])
		write_record(root, record, pulses, bouts, names)
		said = run(root)
		for i, name in enumerate(names):
			assert said[name]["trigger_check"] == "passed", (name, said[name])
			assert worst(root, name, pulses[cams[i][0][0]], pulses) < 0.5


SLOW = st.floats(0.35, 0.985) | st.sampled_from([2 / 3, 0.4, 0.677, 0.75, 0.9]) | st.floats(1.02, 1.6)


@pytest.mark.parametrize("record", RECORDS)
@given(data=st.data(), n_good=st.integers(0, 3), n_slow=st.integers(1, 3))
def test_a_slow_camera_never_passes_with_wrong_numbers(data, record, n_good, n_slow):
	pulses, bouts = data.draw(pulses_of(record))
	spells = []
	for _ in range(n_slow):
		rate, whole = FPS * data.draw(SLOW), data.draw(st.booleans())
		a = 0.0 if whole else data.draw(st.floats(0, 0.7)) * pulses[-1]
		spells.append([(a, 1e9 if whole else a + data.draw(st.floats(1, 20)), rate)])
	with tempfile.TemporaryDirectory() as folder:
		root = pathlib.Path(folder)
		times = {}
		for i in range(n_good):
			keep, ppm, jitter, lag = data.draw(good(pulses))
			times["Good{}".format(i)] = pulses[keep[0]]
			camera(root, "Good{}".format(i), pulses[keep[0]], ppm=ppm, jitter_s=jitter, lag_s=lag, seed=i)
		for i, s in enumerate(spells):
			times["Slow{}".format(i)] = t = frames_of(pulses, s)
			camera(root, "Slow{}".format(i), t, ppm=10.0 * i, seed=10 + i)
		write_record(root, record, pulses, bouts, list(times))
		said = run(root)
		count = record in ("box", "pico", "ratcam")
		for name, t in times.items():
			c = said[name]
			if name.startswith("Good"):
				assert c["trigger_check"] != "refused", (name, c)
				assert not count or c["trigger_check"] == "passed", (name, c)
			# Without a count, more cameras have to have kept to the trigger than not
			if c["trigger_check"] == "passed" and (count or n_good > n_slow) and len(t) > 2:
				assert worst(root, name, t, pulses) < 2, (name, c)
