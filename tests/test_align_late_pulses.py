"""
One pulse of the trigger, or one frame, that came late is no pause (align.OnBeat): the next one is on the beat again, so
nothing is carried to the next pause. Found by the red team on 2 January 2027, when the shared timeline took a step of 1.6
periods for a pause: each such pulse took up to half a trigger from every later frame of cameras that passed.
"""

import numpy as np
import pytest

from campy import align
from test_align import aligned
from test_triggercheck import PERIOD, camera

N = 3600 # a minute


def recording(root, late_pulses=(), late_frames=(), late=0.6, cameras=("CamA", "CamB", "CamC")):
	"""Every camera has a frame of every pulse. These pulses came late, or these frames of CamA alone did."""
	pulses = np.arange(N) * PERIOD
	pulses[list(late_pulses)] += late * PERIOD
	for i, name in enumerate(cameras):
		t = pulses.copy()
		if name == "CamA":
			t[list(late_frames)] += late * PERIOD
		camera(root, name, t, ppm=(20.0, -15.0, 5.0)[i], seed=i)
	return align.Run(str(root), log=lambda *_: None)


def off(root, name, late):
	"""How far a camera's trigger numbers are from its frames' pulses, the late ones themselves aside (1.6 is 1 or 2)."""
	got = np.array([int(r["trigger"]) for r in aligned(root, name)])
	return int(np.abs(np.delete(got - np.arange(1, N + 1), list(late))).max())


@pytest.mark.parametrize("how_many", [2, 10, 40])
def test_pulses_that_came_late_are_each_one_trigger_for_cameras_that_passed(tmp_path, how_many):
	late = np.linspace(300, 3300, how_many).astype(int)
	cams = recording(tmp_path, late_pulses=late)["cameras"]
	wrong = {n: off(tmp_path, n, late) for n, c in cams.items() if c["trigger_check"] == "passed"}
	assert not any(wrong.values()), "C3, C4: passed, with every later frame this many triggers off: {}".format(wrong)


@pytest.mark.parametrize("cameras", [("CamA", "CamB"), ("CamA", "CamB", "CamC")])
def test_a_camera_with_two_late_frames_is_still_good_and_so_are_the_others(tmp_path, cameras):
	cams = recording(tmp_path, late_frames=(300, 3300), cameras=cameras)["cameras"]
	said = {n: c["trigger_check"] for n, c in cams.items()}
	assert set(said.values()) == {"passed"}, "C2, C5: a camera held up twice, on its own, made pauses: {}".format(said)
