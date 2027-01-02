"""
A camera unplugged in one of the Pico's bouts and plugged back in during another, whose last frames before it went were all read
late by about the same. Between two bouts far apart, such frames and a computer's clock that runs a little fast look the same:
campy-align took them for the clock, put the frames that came back on other pulses, and passed the camera. The first three are what
the random search found on 2 January 2027 (test_align_replug_properties.py, explore), written out; the others are the same
fault in other shapes, up to 30 triggers off.

Now what the clock says of a camera that came back has to be borne out (triggercheck._Borne): by its last frame on a bout's last
pulse, by a bout that began while it was plugged in, or by another camera's frames of then. Else it is unconfirmed.
"""

import numpy as np
import pytest

from test_align_replug import replugged, triggers
from test_align_replug_breaks import checks, run, stall
from test_align_replug_breaks import closed as totals
from test_triggercheck import FPS, bout_pulses, camera, pico_record


def recorded(root, bouts, gone, late=None, good=(), ppm=0.0, pc_ppm=0.0, begins=1, had=None, lag_s=0.0078, after=None, closed=False, good_lag_s=0.007, wander=0.0, stalls=(), slow=None):
	"""
	A recording with a Pico in which Back was unplugged: gone [(its last frame before, its first back)], places in the pulses.
	late: (which of those times, for how long before it its frames came late (s), by how much (s)). good: each other camera's places.
	had: whether Back took a frame of each pulse while plugged in. Returns (the cameras' checks, {camera: how far off each frame's trigger is}).
	"""
	pulses = bout_pulses(bouts)
	places = {"Cam{}".format(i): np.asarray(p) for i, p in enumerate(good)}
	for i, (name, p) in enumerate(places.items()):
		camera(root, name, pulses[p - 1], ppm=0.0, jitter_s=1e-6, lag_s=good_lag_s if np.isscalar(good_lag_s) else good_lag_s[i], seed=i, pc_ppm=pc_ppm)
	had = np.ones(len(pulses), bool) if had is None else had
	had[:begins - 1] = False
	number = lambda place: int(np.searchsorted(places["Cam0"], place, side="right")) if places else None
	places["Back"] = mine = replugged(root, "Back", pulses, gone, ppm=ppm, lag_s=lag_s, others=number, say=closed, pc_ppm=pc_ppm, had=had)
	if begins > 1: # numbered as the others' of then
		frames = np.load(root / "Back" / "frametimes.npy")
		frames[0] += number(begins) - 1
		np.save(root / "Back" / "frametimes.npy", frames)
	if wander: # (periods) Back's own clock ran so much differently between the first bout and the second
		frames = np.load(root / "Back" / "frametimes.npy")
		frames[1, mine > bouts[0][0]] += wander / FPS
		np.save(root / "Back" / "frametimes.npy", frames)
	if late is not None:
		which, since, by = late
		host, edge = np.load(root / "Back" / "hosttimes.npy"), gone[which][0]
		host[(mine <= edge) & (pulses[mine - 1] > pulses[edge - 1] - since)] += int(by * 1e9)
		np.save(root / "Back" / "hosttimes.npy", np.maximum.accumulate(host))
	if slow is not None: # (its first and last place, by how much (s)) its frames took longer to arrive
		host = np.load(root / "Back" / "hosttimes.npy")
		host[(mine >= slow[0]) & (mine <= slow[1])] += int(slow[2] * 1e9)
		np.save(root / "Back" / "hosttimes.npy", host)
	if after is not None: # (for how long after it was back (s), by how much (s)) its frames came late
		host, back = np.load(root / "Back" / "hosttimes.npy"), gone[0][1]
		host[(mine >= back) & (pulses[mine - 1] < pulses[back - 1] + after[0])] += int(after[1] * 1e9)
		np.save(root / "Back" / "hosttimes.npy", host)
	for at, seconds in stalls: # the computer was held up: every camera's frames meanwhile were read as it went on
		for c in places:
			stall(root, c, at, seconds)
	pico_record(root, bouts)
	if closed: # else it was killed, and metadata.csv doesn't say when it was unplugged
		totals(root, *places)
	cams = run(root)
	true = np.rint(pulses * FPS).astype(int) + 1
	return cams, {c: sorted({g - int(true[p - 1]) for p, g in triggers(root, c, p).items()}) for c, p in places.items() if cams[c]["aligned"]}


def right_or_said(cams, off):
	# From its first frame: which trigger that one is of is said apart (start_unsure)
	assert cams["Back"]["trigger_check"] == "unconfirmed" or len(off["Back"]) == 1, (off, checks(cams), cams["Back"].get("unplugged"))


FIRST = [(120, 5.0), (120, 7207.0), (120, 7212.0), (120, 7217.0)] # (pulses, start): one bout, and two hours later the others


def test_back_at_the_second_pulse_of_the_last_bout(tmp_path):
	right_or_said(*recorded(tmp_path, FIRST, [(152, 362)], (0, 1.0, 0.5)))


def test_back_at_the_second_pulse_of_the_next_bout(tmp_path):
	right_or_said(*recorded(tmp_path, FIRST[:3], [(152, 242)], (0, 1.0, 0.5)))


@pytest.mark.parametrize("missed", [(12, 151, 197, 270, 404), (21, 167, 187, 321, 473), (6, 15, 196, 219, 351)])
def test_beside_a_camera_that_has_no_bout_whole(tmp_path, missed):
	right_or_said(*recorded(tmp_path, [(120, 5.0), (120, 10.0), (120, 3612.0), (120, 3617.0)], [(1, 121), (272, 362)], (1, 1.0, 0.25),
		good=[np.setdiff1d(np.arange(1, 481), missed)], ppm=30.0, begins=121))


# ------------------------------------------------------------------ the same fault in other shapes

@pytest.mark.parametrize("bouts, gone, late", [
	(FIRST[:3], [(152, 271)], (0, 1.0, 0.5)), # as late as the pulses it missed of its bout: placed on the first, 30 off
	([(120, 5.0), (240, 7207.0)], [(180, 275)], (0, 2.0, 0.5)), # gone and back in one bout
	(FIRST, [(272, 391)], (0, 20.0, 0.5)), # a whole bout came late too
	([(600, 5.0 + 300 * i) for i in range(4)], [(660, 1830)], (0, 2.0, 0.03)), # a bout every 5 minutes, and two periods late
], ids=["as late as the pulses missed", "in one bout", "a whole bout late", "every 5 minutes"])
def test_what_else_it_passed(tmp_path, bouts, gone, late):
	right_or_said(*recorded(tmp_path, bouts, gone, late))


# ------------------------------------------------------------------ and what is still told

@pytest.mark.parametrize("pc_ppm", [-50.0, 0.0, 69.4])
@pytest.mark.parametrize("bouts, gone", [(FIRST, [(152, 362)]), (FIRST[:3], [(152, 271)]), ([(600, 5.0 + 300 * i) for i in range(4)], [(660, 1830)]),
	(FIRST, [(152, 240)])], ids=["the second pulse", "half a second in", "every 5 minutes", "a bout's last pulse, and on"])
def test_without_late_frames_the_only_camera_passes(tmp_path, bouts, gone, pc_ppm):
	cams, off = recorded(tmp_path, bouts, gone, pc_ppm=pc_ppm)
	assert cams["Back"]["trigger_check"] == "passed" and off["Back"] == [0], (off, checks(cams))


@pytest.mark.parametrize("bouts, gone, good, had", [
	([(267, 5.0), (131, 12.45)], [(73, 194)], [np.arange(1, 399)] * 3, np.arange(1, 399) <= 266),
	([(268, 5.0)], [(74, 195)], [np.arange(6, 269)], np.arange(1, 269) > 1),
	([(269, 5.0)], [(75, 196)], [np.arange(1, 270)], np.isin(np.arange(1, 270), [1, 269], invert=True)),
	([(120, 5.0), (120, 10.0), (279, 15.0)], [(326, 447)], [np.arange(1, 520)], np.isin(np.arange(1, 520), np.r_[1, 50:251], invert=True)),
	([(120, 5.0), (120, 10.0)], [(75, 122)], [np.arange(1, 241)], np.isin(np.arange(1, 241), [1, 240], invert=True)),
	([(120, 5.0), (120, 10.0)], [(78, 122)], [np.setdiff1d(np.arange(6, 241), [50, 150])], np.arange(1, 241) > 5),
	([(266, 5.0)], [(73, 194)], [np.setdiff1d(np.arange(1, 267), [50, 150])], np.ones(266, bool)),
	([(267, 5.0)], [(73, 194)], [np.arange(1, 268)], np.arange(1, 268) < 267)],
	ids=["it stopped before the last pulse", "no camera has every pulse", "it lacks the first and the last pulse", "it lacks 200 more", "into the next bout",
	"all began at the sixth pulse", "the other one has no bout whole", "it lacks only the last pulse"])
@pytest.mark.parametrize("lag_s, good_lag_s", [(0.0137, 0.007), (0.0118, 0.002)])
def test_another_camera_that_counted_all_through_is_enough(tmp_path, bouts, gone, good, had, lag_s, good_lag_s):
	# What the random search found doubted for nothing: its frames take half a period longer, and it lacks the pulse that would say where it is
	cams, off = recorded(tmp_path, bouts, gone, good=good, had=had, lag_s=lag_s, good_lag_s=good_lag_s)
	assert {c["trigger_check"] for c in cams.values()} == {"passed"} and len(off["Back"]) == 1, (off, checks(cams))


@pytest.mark.parametrize("by", [0.013, 0.02, 0.5])
def test_late_before_it_went_in_one_bout_that_another_camera_counted_through(tmp_path, by):
	# As late as the pulses that are then missing from its count: by the other camera's frames, both before and after look right
	right_or_said(*recorded(tmp_path, [(120, 5.0), (240, 7207.0)], [(180, 275)], (0, 2.0, by), good=[np.arange(1, 361)]))


def test_put_past_the_last_pulse_of_its_bout_it_is_not_borne_out(tmp_path):
	# Once it was back its frames took 20 ms longer for a while, more than a period: one pulse too far, and the last of them past the bout's end
	bouts = [(300, 5.0), (600, 310.0), (300, 7520.0)]
	cams, off = recorded(tmp_path, bouts, [(128, 365)], good=[np.arange(1, 1201)], after=(20.0, 0.02))
	assert cams["Back"]["trigger_check"] == "unconfirmed", (off, checks(cams))


def test_a_delay_of_most_of_a_period_that_stays_the_same_is_no_doubt(tmp_path):
	# Of the other two cameras' frames, its own come 0.6 and 0.2 of a period later, before the replug and after it
	cams, off = recorded(tmp_path, [(267, 5.0)], [(73, 194)], good=[np.arange(1, 268)] * 3, had=np.arange(1, 268) < 267, lag_s=0.0117,
		good_lag_s=(0.00195, 0.0078, 0.0078))
	assert {c["trigger_check"] for c in cams.values()} == {"passed"} and len(off["Back"]) == 1, (off, checks(cams))


def test_frames_that_took_longer_only_long_before_the_replug_are_no_doubt(tmp_path):
	# In the first bout by half a period, in the third as ever, where it was unplugged
	bouts, places = [(600, 5.0 + 300 * i) for i in range(4)], np.arange(1, 2401)
	cams, off = recorded(tmp_path, bouts, [(1500, 1900)], good=[places, places], slow=(1, 600, 0.5 / FPS))
	assert cams["Back"]["trigger_check"] == "passed" and off["Back"] == [0], (off, checks(cams))


def test_a_delay_of_half_a_period_is_no_misfit(tmp_path):
	# It has no whole bout, so it goes by the others' clock, and its frames come half a period after theirs
	places = np.arange(1, 1801)
	cams, off = recorded(tmp_path, [(600, 5.0), (600, 7205.0), (600, 7505.0)], [(800, 1300)], good=[places, places], lag_s=0.0137,
		had=np.isin(places, [300, 1600], invert=True), good_lag_s=0.0055)
	assert cams["Back"]["trigger_check"] == "passed" and len(off["Back"]) == 1, (off, checks(cams))


@pytest.mark.parametrize("gone, lag_s, good_lag_s", [((314, 435), 0.00195, 0.0117), ((194, 242), 0.0117, 0.00195)], ids=["sooner", "later"])
def test_all_its_frames_put_one_pulse_aside_is_no_misfit(tmp_path, gone, lag_s, good_lag_s):
	# It has no whole bout, and its frames come 0.6 of a period sooner than the other camera's, or later: they were put a pulse aside, then back
	bouts = [(120, 5.0), (120, 10.0), (268, 7212.0)] if gone[0] > 300 else [(120, 5.0), (120, 7207.0), (120, 7212.0)]
	places = np.arange(1, sum(n for n, _ in bouts) + 1)
	cams, off = recorded(tmp_path, bouts, [gone], good=[places], had=np.isin(places, [50, 170] if gone[0] > 300 else [1], invert=True), lag_s=lag_s,
		good_lag_s=good_lag_s)
	assert cams["Back"]["trigger_check"] == "passed" and len(off["Back"]) == 1, (off, checks(cams))


def test_cameras_in_doubt_themselves_vouch_for_no_other(tmp_path):
	# None has a whole bout, so nothing says where the second one begins; and Back stopped before the first one's end
	bouts, places = [(420, 5.0), (182, 302.0)], np.arange(1, 603)
	cams, _ = recorded(tmp_path, bouts, [(73, 194)], good=[np.setdiff1d(places, [50, 500])] * 3, had=places < 403, pc_ppm=17.0)
	assert {c["trigger_check"] for c in cams.values()} == {"unconfirmed"}, checks(cams)


def test_another_cameras_frames_half_a_second_apart_from_its_own_bear_nothing_out(tmp_path):
	# Its last two bouts before the replug all came 15 pulses late, and by the clock that made it is 15 pulses too early since: by
	# the other cameras' frames the same 15 both times
	bouts = [(120, 5.0), (120, 7207.0), (120, 7212.0), (300, 7217.0)]
	right_or_said(*recorded(tmp_path, bouts, [(272, 520)], (0, 20.0, 0.25), good=[np.arange(1, 661)] * 3, had=np.arange(1, 661) < 650))


def test_its_own_clock_bears_nothing_out_after_five_hours(tmp_path):
	# All it has of the bout in which it went came a period late, and its own clock had gained a period since the bout before
	bouts = [(600, 5.0), (600, 18005.0)]
	right_or_said(*recorded(tmp_path, bouts, [(660, 800)], (0, 2.0, 1 / 60), good=[np.arange(1, 1201)], wander=1.0))


@pytest.mark.parametrize("last", [1389, 1380])
def test_a_whole_bout_read_late_before_the_replug_moves_no_other_camera(tmp_path, last):
	# The only whole bouts are Back's, and the last one before it went came 1.25 s late: by the clock that made, the others' last bout was 2.5 s
	# off, and they were refused. The random search found it in an earlier version of this
	bouts = [(1029, 5.0), (120, 7222.15), (120, 7227.15), (120, 14429.15)]
	good = [np.setdiff1d(np.arange(1, last + 1), [500, 1100, 1200, 1300])] * 2
	cams, off = recorded(tmp_path, bouts, [(1149, 1151)], (0, 2.0, 1.25), good=good)
	assert all(cams[c]["trigger_check"] == "passed" and off[c] == [0] for c in ("Cam0", "Cam1")), (off, checks(cams))
	right_or_said(cams, off)


def test_a_clock_read_over_a_replug_without_a_time_moves_no_other_camera(tmp_path):
	# Back's half a second before the replug is too short to say when it went, and its only whole bout is two hours later. The clock by it
	# was 2 millionths off and seemed sure: Cam0 passed with its first bout a trigger off, past that bout's end
	places = np.arange(1, 274)
	cams, off = recorded(tmp_path, [(153, 5.0), (120, 7207.55)], [(32, 153)], good=[np.setdiff1d(places, [20, 90, 180, 200])], ppm=2.0, closed=True)
	assert cams["Cam0"]["trigger_check"] == "unconfirmed" or len(off["Cam0"]) == 1, (off, checks(cams))
	right_or_said(cams, off)


def test_a_first_pulse_that_puts_the_last_one_past_the_bouts_end_is_not_known(tmp_path):
	# Neither camera has a whole bout, and nearly all of the first one was read late. Cam0's frames were put a pulse too far in every bout, and its start was "known" all the same: two cameras
	# that passed gave one pulse two triggers
	bouts = [(660, 5.0), (191, 65.0), (120, 71.183333), (256, 91.183333)]
	good = np.setdiff1d(np.arange(1, 1228), [50, 200, 300, 400, 500, 620, 640, 650, 700, 860, 1000, 1100, 1200])
	cams, off = recorded(tmp_path, bouts, [(114, 552), (692, 973)], good=[good], ppm=30.0, begins=552,
		stalls=[(-0.12, 9.0), (8.88, 2.0)])
	known = [c for c in cams if cams[c]["trigger_check"] == "passed" and not cams[c]["start_unsure"]]
	assert len({tuple(off[c]) for c in known}) < 2, (off, checks(cams))


def test_gone_twice_and_back_for_part_of_a_bout_beside_another_camera(tmp_path):
	# Its stretch in the third bout has neither end of it: the other camera's frames of then say where it is
	bouts = [(600, 5.0 + 300 * i) for i in range(5)]
	gone = [(700, 1400), (1700, 2500)]
	(tmp_path / "two").mkdir()
	cams, off = recorded(tmp_path / "two", bouts, gone, good=[np.arange(1, 3001)])
	assert {c["trigger_check"] for c in cams.values()} == {"passed"} and off == {"Cam0": [0], "Back": [0]}, (off, checks(cams))
	(tmp_path / "alone").mkdir()
	cams, off = recorded(tmp_path / "alone", bouts, gone)
	said = cams["Back"]
	assert said["trigger_check"] == "unconfirmed", checks(cams)
	assert [u["placed_by"] for u in said["unplugged"]] == [None, None], said["unplugged"]


def test_a_good_camera_is_not_placed_by_how_fast_the_clock_runs_over_a_replug(tmp_path):
	# While Back was unplugged its times are the computer's: over that, the computer's clock seemed to run as Back's does, 23 millionths
	# off, and said so more surely than Cam0. Cam0 passed with its first bout, an hour before its first whole one, a trigger off
	bouts = [(725, 5.0), (121, 3617.083333), (403, 3622.1), (120, 3631.816667)]
	cams, off = recorded(tmp_path, bouts, [(1, 122), (756, 1250)], good=[np.arange(2, 1340)], ppm=7.0, pc_ppm=30.0, closed=True)
	assert cams["Cam0"]["trigger_check"] == "passed" and len(off["Cam0"]) == 1, (off, checks(cams))
	right_or_said(cams, off)


# ------------------------------------------------------------------ what planted bugs showed to be untested

@pytest.mark.parametrize("sooner", [-0.4, 0.4])
def test_which_pulse_came_first_is_not_known_by_another_cameras_clock_when_the_frames_take_much_longer_or_less(tmp_path, sooner):
	# Cam1 has no whole bout, and its frames come 0.4 of a period sooner than Cam0's, or later: that can be rounded either way
	bouts, places = [(600, 5.0 + 300 * i) for i in range(3)], np.arange(1, 1801)
	pulses = bout_pulses(bouts)
	camera(tmp_path, "Cam0", pulses, ppm=0.0, jitter_s=1e-6, lag_s=0.0085, seed=0)
	camera(tmp_path, "Cam1", pulses[np.setdiff1d(places, [1, 300, 900, 1500]) - 1], ppm=0.0, jitter_s=1e-6, lag_s=0.0085 - sooner / FPS, seed=1)
	pico_record(tmp_path, bouts)
	cams = run(tmp_path)
	assert cams["Cam1"]["trigger_check"] == "passed" and cams["Cam1"]["start_unsure"], cams["Cam1"]


def test_two_cameras_that_were_unplugged_together_do_not_vouch_for_each_other(tmp_path):
	# One hub: both gone and both back with the same pulses of the last bout, before the end of which the recording stopped
	bouts, places = [(600, 5.0), (600, 305.0)], np.arange(1, 1201)
	pulses, mine = bout_pulses(bouts), {}
	for i, name in enumerate(("CamA", "CamB")):
		mine[name] = replugged(tmp_path, name, pulses, [(700, 900)], ppm=10.0 * i, seed=i, lag_s=0.007, others=False, pc_ppm=0.0, had=places < 1100)
	pico_record(tmp_path, bouts)
	totals(tmp_path, *mine)
	cams = run(tmp_path)
	assert {c["trigger_check"] for c in cams.values()} == {"unconfirmed"}, checks(cams)


def test_a_camera_that_first_comes_in_the_middle_of_a_bout_is_not_placed_by_the_clock_alone(tmp_path):
	# It may have been unplugged before its first frame, it stopped before the bout's end, and the other camera had stopped before the bout
	cams, _ = recorded(tmp_path, [(600, 5.0), (600, 20.0)], [(1, 900)], good=[np.arange(1, 601)], begins=900, had=np.arange(1, 1201) < 1100)
	assert cams["Back"]["trigger_check"] == "unconfirmed", checks(cams)
