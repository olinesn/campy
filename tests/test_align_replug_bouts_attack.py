"""
What a red team broke in campy-align's placing of a camera that was unplugged during one of the Pico's bouts and plugged back in during
another (triggercheck._Borne), on 2 January 2027: each fault kept as the test that proved it. The first two passed a camera a
trigger off before _Borne as well.
"""

import shutil

import numpy as np
import pytest

from test_align_replug import triggers
from test_align_replug_bouts import recorded
from test_align_replug_breaks import checks, run
from test_triggercheck import FPS, bout_pulses

ALL = np.arange(1, 2401)


@pytest.mark.parametrize("gone", [(400, 900), (400, 601)], ids=["back in the next bout", "back in the pause"])
@pytest.mark.parametrize("later", [0.55, 0.6, 0.7, 0.8]) # periods. About a whole one can't be seen (docs/sync.md)
def test_frames_that_take_longer_since_the_replug_do_not_make_an_earlier_place_look_right(tmp_path, gone, later):
	# It missed the first pulse, and its later, whole bouts set the clock: by that it was put on the first, which then seemed to bear itself out
	cams, off = recorded(tmp_path, [(600, 5.0 + 300 * i) for i in range(4)], [gone], good=[ALL, ALL], had=ALL > 1, lag_s=0.007, after=(1e9, later / 60))
	assert off["Cam0"] == off["Cam1"] == [0], checks(cams)
	assert cams["Back"]["trigger_check"] == "unconfirmed" or off["Back"] == [0], (off, cams["Back"]["unplugged"])


@pytest.mark.parametrize("every, later", [(7200, 0.0), (7200, 0.6), (7200, 0.7), (7200, 0.8), (300, 0.6), (300, 0.8)])
def test_a_good_camera_without_a_whole_bout_is_as_it_would_be_without_the_replugged_one(tmp_path, every, later):
	# It goes by the clock of the camera that has whole bouts: the two halves of one whose frames take longer since it was back don't belong together
	bouts = [(600, 5.0 + every * i) for i in range(4)]
	good = np.setdiff1d(ALL, [300, 900, 1500, 2100])
	cams, off = recorded(tmp_path, bouts, [(800, 1000)], good=[good], lag_s=0.007, after=(1e9, later / 60))
	beside = cams["Cam0"]["trigger_check"], off["Cam0"]
	shutil.rmtree(tmp_path / "Back")
	true = np.rint(bout_pulses(bouts) * FPS).astype(int) + 1
	alone = run(tmp_path)["Cam0"]["trigger_check"], sorted({g - int(true[p - 1]) for p, g in triggers(tmp_path, "Cam0", good).items()})
	assert beside == alone == ("passed", [0]), (beside, alone, checks(cams))


@pytest.mark.parametrize("gone", [(900, 1100), (900, 1300)], ids=["back in the same bout", "back in the next bout"])
def test_a_missed_first_pulse_an_hour_after_its_bout_before_is_no_doubt(tmp_path, gone):
	good = np.arange(1, 1801)
	cams, off = recorded(tmp_path, [(600, 5.0), (600, 3605.0), (600, 7205.0)], [gone], good=[good, good], had=good != 601)
	assert off == {"Cam0": [0], "Cam1": [0], "Back": [0]} and cams["Back"]["trigger_check"] == "passed", checks(cams)


@pytest.mark.parametrize("last_start, pc_ppm", [(3705.0, 47.0), (7205.0, 30.0)])
def test_neither_step_beside_a_stretch_that_nothing_places_is_said_to_be_counted(tmp_path, last_start, pc_ppm):
	# Gone half a second into the second bout, back in it, and gone again until the third. placed_by named the Pico's log for the second
	# time, and triggers_between was 14 too few
	bouts, gone = [(600, 5.0), (900, 3605.0), (600, last_start)], [(628, 900), (1400, 1700)]
	cams, _ = recorded(tmp_path, bouts, gone, good=[np.arange(1, 2101)] * 2, ppm=-19.0, pc_ppm=pc_ppm)
	pulses = np.rint(bout_pulses(bouts) * FPS)
	for (last, back), said in zip(gone, cams["Back"]["unplugged"]):
		assert said["placed_by"] is None or said["triggers_between"] == pulses[back - 1] - pulses[last - 1] - 1, cams["Back"]["unplugged"]


@pytest.mark.parametrize("lag_s", [0.0125, 0.0135]) # the other camera's: 0.007
def test_frames_that_always_took_longer_are_no_doubt(tmp_path, lag_s):
	# It missed the first pulse, and the cameras stopped before the bout's end
	places = np.arange(1, 1201)
	cams, off = recorded(tmp_path, [(1200, 5.0)], [(400, 700)], good=[places[:1170]], had=(places > 1) & (places <= 1170), lag_s=lag_s)
	assert len(off["Back"]) == 1 and off["Cam0"] == [0] and cams["Back"]["trigger_check"] == "passed", checks(cams)
