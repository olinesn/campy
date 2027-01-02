"""
One pulse of the trigger, or one frame, that came late is no pause (align.OnBeat): the next one is on the beat again, so
nothing is carried to the next pause. Found by the red team on 2 January 2027, when the shared timeline took a step of 1.6
periods for a pause: each such pulse took up to half a trigger from every later frame of cameras that passed.
"""

import numpy as np
import pytest

from campy import align
from test_align import aligned, ratcam
from test_triggercheck import PERIOD, camera

N = 3600 # a minute


def recording(root, late_pulses=(), late_frames=(), late=0.6, cameras=("CamA", "CamB", "CamC")):
	"""Every camera has a frame of every pulse. These pulses came late, or these frames of CamA alone did."""
	pulses = np.arange(N) * PERIOD
	pulses[list(late_pulses)] += late * PERIOD if len(late_pulses) else 0
	for i, name in enumerate(cameras):
		t = pulses.copy()
		if name == "CamA":
			t[list(late_frames)] += late * PERIOD if len(late_frames) else 0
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


@pytest.mark.parametrize("apart", [1, 2, 3, 4, 5, 6, 12])
def test_two_late_pulses_are_one_trigger_each_however_far_apart(tmp_path, apart):
	# Four apart, one half of each was taken for one of many uneven steps close together, and the other half for a pause
	recording(tmp_path, late_pulses=(600, 600 + apart), late=np.array([0.3, 0.7]))
	assert [off(tmp_path, name, (600, 600 + apart)) for name in ("CamA", "CamB", "CamC")] == [0, 0, 0]


@pytest.mark.parametrize("apart", [1, 2, 3, 4, 5, 6, 12])
def test_one_cameras_two_late_frames_make_no_camera_doubtful(tmp_path, apart):
	cams = recording(tmp_path, late_frames=(600, 600 + apart), late=np.array([0.3, 0.7]))["cameras"]
	assert {c["trigger_check"] for c in cams.values()} == {"passed"}


def test_a_late_pulse_is_no_pause_for_a_camera_on_every_third_pulse(tmp_path):
	# Its steps are 3.4 and 2.6 there: taken for two pauses, which the other cameras had frames all through
	step = np.ones(N - 1)
	step[[500, 1100, 1700, 2300, 2900]] = 20.5
	pulses = np.concatenate([[0], np.cumsum(step)]) * PERIOD
	late = np.arange(150, 3500, 210)
	pulses[late] += 0.4 * PERIOD
	kept = {"CamA": np.arange(N), "CamB": np.delete(np.arange(N), slice(1050, 1750)), "CamC": np.arange(0, N, 3)}
	for i, (name, keep) in enumerate(kept.items()):
		camera(tmp_path, name, pulses[keep], ppm=10.0 * i, seed=i)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert {c["trigger_check"] for c in cams.values()} == {"passed"}
	number = {name: dict(zip(keep.tolist(), (int(r["trigger"]) for r in aligned(tmp_path, name)))) for name, keep in kept.items()}
	for name in ("CamB", "CamC"):
		assert {number["CamA"][pulse] - got for pulse, got in number[name].items() if pulse not in late} == {0}, name


@pytest.mark.parametrize("how_many", [6, 36])
def test_late_pulses_that_a_ratcam_recorded_make_no_camera_doubtful(tmp_path, how_many):
	# Its pulses and the cameras' frames are counted alike, on two clocks: 12 such pulses once had every camera refused
	late = np.arange(1, how_many + 1) * (3500 // (how_many + 1))
	pulses = np.arange(N, dtype=float)
	pulses[late] += np.random.default_rng(how_many).uniform(0.05, 0.95, how_many)
	for i, name in enumerate(("CamA", "CamB")):
		camera(tmp_path, name, pulses * PERIOD, ppm=10.0 * i, seed=i)
	ratcam(tmp_path, "Eye", 1, N, duration_s=55.0, pulse_times=list(pulses * PERIOD))
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert {c["trigger_check"] for c in cams.values()} == {"passed"}, {n: c["warnings"] for n, c in cams.items()}
	assert [off(tmp_path, name, late) for name in ("CamA", "CamB")] == [0, 0]
