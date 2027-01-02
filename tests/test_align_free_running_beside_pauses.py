"""
A camera whose trigger mode didn't take runs on its own clock, 0.1 to 0.3 % off the trigger's rate, all through the trigger's
pauses. It is left out of the cameras' shared timeline (align.RanThrough). Found by the red team on 2 January 2027: its frames
can fall near enough to the beat at both ends of a pause, which then was no pause, and the good cameras were doubted.
"""

import numpy as np
import pytest

from campy import align
from test_align import aligned
from test_triggercheck import PERIOD, camera

N = 3600
PAUSES = [ # {after which pulse (from 0): how many periods}
	(1.003, {600: 57.35, 1240: 49.22}),
	(1.001, {600: 23.24, 1178: 116.37}),
	(1.001, {600: 334.39, 1364: 337.3}),
	(0.998, {600: 359.79, 1412: 50.69}),
	]


def recording(root, pauses, free):
	steps = np.ones(N - 1)
	for at, periods in pauses.items():
		steps[at] = periods
	pulses = np.concatenate([[0], np.cumsum(steps)]) * PERIOD
	kept = {"CamA": np.arange(N), "CamB": np.arange(N), "CamC": np.arange(900, N)} # CamC began between the two pauses
	for i, (name, pulse) in enumerate(kept.items()):
		camera(root, name, pulses[pulse], ppm=(20.0, -15.0, 5.0)[i], seed=i)
	if free:
		camera(root, "Free", np.arange(0.004, pulses[-1], PERIOD * free), seed=9)
	return kept, align.Run(str(root), log=lambda *_: None)["cameras"]


def check(root, kept, cams):
	said = {n: c["trigger_check"] for n, c in cams.items()}
	assert [said[n] for n in kept] == ["passed"] * 3, "C2, C8: good cameras doubted for one on a clock of its own: {}".format(
		{n: (said[n], cams[n].get("trigger_check_why")) for n in kept})
	number = [dict(zip(pulse.tolist(), (int(r["trigger"]) for r in aligned(root, n)))) for n, pulse in kept.items()]
	assert all(len({a[p] - b[p] for p in a.keys() & b.keys()}) == 1 for a in number for b in number), "C1: a pause has two lengths"


@pytest.mark.parametrize("free,pauses", PAUSES)
def test_a_free_running_camera_makes_no_good_one_doubtful(tmp_path, free, pauses):
	kept, cams = recording(tmp_path, pauses, free)
	assert cams["Free"]["trigger_check"] != "passed"
	check(tmp_path, kept, cams)


@pytest.mark.parametrize("free,pauses", PAUSES)
def test_the_same_recordings_without_it_are_good(tmp_path, free, pauses): # passes: it is the free-running camera that does it
	check(tmp_path, *recording(tmp_path, pauses, None))
