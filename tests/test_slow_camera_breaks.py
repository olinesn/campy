"""
What a red team broke in campy's handling of a camera slower than the trigger (27 December 2026), each by the test that
showed it: the recording watch blaming cameras that keep up, or saying nothing of one that doesn't; and the end card saying
that all was well.
Made-up cameras, on simulated time.
"""

import builtins
import csv
import json
import os
import re

import numpy as np
import pytest

from campy import endsummary, frametimes, notify, status, watch
from campy.cameras import unicam

from test_endsummary import alert, closed, recording, texts
from test_watch import Rig, alerts, paced, slow_rig

# ------------------------------------------------------------------ the recording watch


def record(rig, stamps, arrive=None, ends=False, after=0.0, first=watch.EVERY_S):
	# Each camera's frames at these times, counted as its camera process does (unicam.GrabFrames: PulseClock, TriggerGaps,
	# then Period, then Missed), with the watch checking every EVERY_S of simulated time, from `first` on. arrive: when each
	# frame reaches campy, if not at once. ends: each camera has ENDED after its last frame. after: the checks go on for
	# this many seconds after the last frame. An error in a check fails the test: the watch itself only says it, and goes on
	def Failed(name, e):
		raise e
	rig.watch.Failed = Failed
	gaps, pulses = [frametimes.TriggerGaps() for _ in stamps], [unicam.PulseClock() for _ in stamps]
	arrive = stamps if arrive is None else arrive
	events = [(at, 0, c, t) for c in range(len(stamps)) for at, t in zip(arrive[c], stamps[c])]
	last = max(at for at, _, _, _ in events)
	if ends:
		events += [(arrive[c][-1], 1, c, 0.0) for c in range(len(stamps))]
	events += [(at, 2, 0, 0.0) for at in np.arange(first, last + after, watch.EVERY_S)]
	start = rig.clock.now
	for at, what, c, t in sorted(events):
		rig.clock.now = start + at
		if what == 0:
			rig.Frame(c)
			came = pulses[c].Add(status.Now(), t)
			new = gaps[c].Add(t, rig.grabbed[c])
			rig.rows[c].Period(gaps[c].period)
			if new:
				rig.rows[c].Missed(gaps[c].missed, gaps[c].frame, came)
		elif what == 1:
			rig.rows[c].State(status.ENDED)
		else:
			rig.watch.Check()
	return gaps


def forty(monkeypatch, tmp_path, n=4, **values):
	# n cameras on a 40 Hz trigger, recording
	return Rig(monkeypatch, tmp_path, names=["Camera{}".format(c) for c in range(n)],
		**dict({"cameraTrigger": "Line3", "frameRate": 40}, **values)).Start()


def turned(good, at, fps, until):
	# A camera with the good one's frames up to `at` (s), then fps a second of its own to `until`
	kept = good[good < at]
	return np.concatenate([kept, np.arange(kept[-1] + 1 / fps, until, 1 / fps)])


@pytest.mark.parametrize("own_fps", [39.5, 39.7])
def test_a_shared_pause_beside_a_camera_a_little_slow_blames_no_good_camera(monkeypatch, tmp_path, own_fps):
	# A 40 Hz trigger that runs 60 s, pauses 20 s (799 pulses don't come), and runs 60 s more. Cameras 0 to 2 take a
	# frame at every pulse; Camera3 is about 1 % slower (too little for the slow-camera alert, which is known)
	names = ["Camera{}".format(c) for c in range(4)]
	rig = Rig(monkeypatch, tmp_path, names=names, cameraTrigger="Line3", frameRate=40).Start()
	bout = np.arange(0, 60, 1 / 40)
	good = np.concatenate([bout, bout + bout[-1] + 20.0]) + 0.1
	own = np.arange(0, 60, 1 / own_fps)
	slow = np.concatenate([own[own <= bout[-1]], own[own <= bout[-1]] + bout[-1] + 20.0]) + 0.1
	pulses = 20 * 40 - 1
	record(rig, [good, good, good, slow])
	rig.watch.Stop()
	blamed = [(key, text) for key, _, text in alerts(rig) if re.fullmatch(r"Camera[012]/missed|cameras/missed", key)]
	assert blamed == [], "cameras that keep up are said to have missed pulses only the slow one's count lacks"
	assert [n for n, _ in rig.watch.pauses] == [pulses], "the pause, with the right number of pulses"


@pytest.mark.parametrize("seed", [1, 2])
def test_a_long_pause_between_bouts_of_cameras_that_all_keep_up_blames_none(monkeypatch, tmp_path, seed):
	# A 60 Hz trigger that runs in bouts 10 min apart (the pause planned: alertTriggerPauseSec). Every camera takes a frame at every
	# pulse, and stamps it to 10 us, as a FLIR camera does: its period, the median of its first 30 steps, is then a few
	# us off, and a pause of 36,000 pulses counted in it is some pulses off
	names = ["Camera{}".format(c) for c in range(3)]
	rig = Rig(monkeypatch, tmp_path, names=names, cameraTrigger="Line3", frameRate=60, alertTriggerPauseSec=30).Start()
	rng = np.random.default_rng(seed)
	bout = np.arange(0, 1200) / 60 + 0.1
	times = np.concatenate([bout, bout + bout[-1] + 600])
	record(rig, [times + rng.uniform(-1e-5, 1e-5, len(times)) for _ in names])
	rig.watch.Stop()
	blamed = [(key, text) for key, _, text in alerts(rig) if key.endswith("/missed")]
	assert blamed == [], "cameras that all keep up are said to have missed pulses in the trigger's own pause"


FPS, PAUSE_S = 40, 6


def pause(rig, away):
	# The trigger pauses for PAUSE_S; every camera but the one away has its next frame at the first pulse after it, and
	# counts the pulses between (frametimes.TriggerGaps)
	paced(rig, PAUSE_S, 0, 0, 0, 0)
	for c in range(4):
		if c != away:
			rig.Pause(c, PAUSE_S * FPS)


def killed(rig):
	# Its process is killed (out of memory, say): its row stays as it was, GRABBING, and campy's main process says so
	rig.cameras.failures["Camera3"] = ["its process ended (exit code -9)"]
	paced(rig, 20, 40, 40, 40, 0)
	pause(rig, away=3)
	paced(rig, 10, 40, 40, 40, 0)


def replugged(rig):
	# Unplugged, and plugged back in while the trigger is paused (cameraReconnect): its first frame back is the first
	# pulse after the pause. Its counters as unicam.GrabFrames stores them: TriggerGaps.Restart leaves the step across the
	# time it was gone uncounted
	rig.rows[3].State(status.LOST)
	paced(rig, 20, 40, 40, 40, 0)
	pause(rig, away=3)
	gone = 20 * FPS
	rig.grabbed[3] += gone
	rig.rows[3].Reconnected(1, gone)
	rig.rows[3].State(status.GRABBING)
	rig.Frame(3)
	paced(rig, 10, 40, 40, 40, 40)


@pytest.mark.parametrize("away", [None, killed, replugged], ids=["none away", "killed", "replugged"])
def test_a_shared_pause_with_a_camera_away_is_one_pause(monkeypatch, tmp_path, away):
	rig = slow_rig(monkeypatch, tmp_path, frameRate=FPS)
	for c in range(4):
		rig.rows[c].Period(1 / FPS)
	paced(rig, 30, 40, 40, 40, 40)
	if away is None: # the same pause with every camera there: what the watch says then
		pause(rig, away=None)
		paced(rig, 10, 40, 40, 40, 40)
	else:
		away(rig)
	rig.watch.Stop(dict(rig.cameras.failures))
	sent = "\n".join(rig.Sent())
	assert "that the other cameras got" not in sent, "no camera got those pulses: the trigger paused\n" + sent
	assert "The trigger paused" in sent, "a pause that every camera shared is said as one pause\n" + sent
	assert [n for n, _ in rig.watch.pauses] == [PAUSE_S * FPS]
	with open(os.path.join(rig.watch.folder, "alerts.log"), encoding="utf-8") as f:
		totals = [e["text"] for e in map(json.loads, f) if e["event"] == "total"]
	assert totals == [], "totals for the card blame good cameras"
	assert not any("missed trigger pulses" in line["text"] for line in endsummary.Summary(rig.watch.folder)["lines"])


RATE = 40.0


def frames(slow_s, stop):
	# When a triggered camera takes its frames (s): at each pulse, but one each 1/27 s for its first slow_s seconds (its
	# auto exposure settling, say), and none for the pulses between stop's two times (its USB link stalled)
	out, t = [], 0.0
	while t < 120:
		if not stop[0] <= t < stop[1]:
			out.append(t)
		t = max(t + (1 / 27 if t < slow_s else 0.0), (np.floor(t * RATE + 1e-6) + 1) / RATE)
	return out


@pytest.mark.parametrize("slow_s", [0.0, 1.5])
def test_pulses_missed_by_a_camera_whose_first_second_was_slow_are_counted(monkeypatch, tmp_path, slow_s):
	names = ["Camera0", "Camera1", "Camera2"]
	rig = Rig(monkeypatch, tmp_path, names=names, cameraTrigger="Line3", frameRate=RATE).Start()
	start, gaps = rig.clock.now, [frametimes.TriggerGaps() for _ in names]
	events = sorted((t, c) for c in range(3) for t in frames(*((slow_s, (60, 65)) if c == 1 else (0.0, (0, 0)))))
	check = watch.EVERY_S
	for t, c in events:
		while t > check:
			rig.clock.now = start + check
			rig.watch.Check()
			check += watch.EVERY_S
		rig.clock.now = start + t
		rig.Frame(c)
		new = gaps[c].Add(t, rig.grabbed[c]) # as unicam.GrabFrames
		rig.rows[c].Period(gaps[c].period)
		if new:
			rig.rows[c].Missed(gaps[c].missed, gaps[c].frame)
	assert gaps[1].missed > 100 # the camera's own count, which the watch reads: 5 s without a frame
	rig.watch.Stop()
	with open(os.path.join(rig.watch.folder, "alerts.log"), encoding="utf-8") as f:
		log = [json.loads(line) for line in f]
	print([e["text"] for e in log])
	said = [e["text"] for e in log if e["key"] == "Camera1/missed" and e["event"] == "problem"]
	assert said, "every pulse without a frame is counted once, but nothing was said of 5 s of pulses that Camera1 missed"
	_, totals = endsummary.Alerts(rig.watch.folder)
	assert "Camera1" in totals.get("missed", ""), "Camera1's missed pulses aren't in alerts.log's totals"


def test_a_camera_that_became_slow_in_a_short_recording_is_named_at_the_end(monkeypatch, tmp_path):
	# 22 s on a 40 Hz trigger. Camera1 keeps up for its first 3 s, then takes 27.1 frames a second to the end (its exposure
	# was made longer, or another device took its USB bandwidth): it takes some 250 frames fewer than the others' 880. No step
	# is long enough to count as a missed pulse, and the recording ends before the 18 s hold is over
	names = ["Camera{}".format(c) for c in range(4)]
	rig = Rig(monkeypatch, tmp_path, names=names, cameraTrigger="Line3", frameRate=40).Start()
	good = np.arange(0, 22, 1 / 40) + 0.1
	slow = np.concatenate([good[good < 3], np.arange(good[good < 3][-1] + 1 / 27.1, 22, 1 / 27.1)])
	record(rig, [good, slow, good, good])
	assert [key for key, _, _ in alerts(rig)] == [] # too short to say it meanwhile
	rig.watch.Stop()
	end = rig.Sent()[-1]
	assert "Camera1: {} frames, slower than the trigger".format(len(slow)) in end, "not named in the end message:\n" + end
	assert not end.startswith(":information_source:"), "its severity is at least a warning"
	assert alerts(rig, "cameras/slow"), "alerts.log gets the totals the card reads"


@pytest.mark.parametrize("slow", [(27.1,), (27.1, 27.1), (27.1, 30.0)], ids=["one slow", "two alike", "two rates"])
def test_a_slow_camera_does_not_keep_up_once_the_good_ones_end(monkeypatch, tmp_path, slow):
	fps = (40.0,) * (4 - len(slow)) + slow
	good = 4 - len(slow)
	seconds = 600
	rig = slow_rig(monkeypatch, tmp_path, recTimeInSec=seconds)
	for c, rate in enumerate(fps):
		rig.rows[c].Period(1 / rate)
	paced(rig, seconds, *fps)
	open_slow = {k for k in rig.watch.Open() if k.endswith("/slow")}
	assert open_slow == {"Camera{}/slow".format(c) for c in range(good, 4)}
	# The cameras that keep up have their frames, and end; the slow ones, at the rates they had all along, go on for theirs
	for c in range(good):
		rig.rows[c].State(status.ENDED)
	paced(rig, min(200, seconds * 40 / max(slow) - seconds), *((0,) * good + slow))
	resolved = [t for key, event, t in alerts(rig) if event == "resolved" and "/slow" in key]
	assert not resolved, "said to be over, though no camera got faster: {}".format(resolved)
	assert {k for k in rig.watch.Open() if k.endswith("/slow")} == open_slow


def named(rig, name, frames):
	# The end message names this camera as slow, with its rates, as a warning, and alerts.log has the total for the card
	end = rig.Sent()[-1]
	assert "{}: {} frames, slower than the trigger".format(name, frames) in end, "not named in the end message:\n" + end
	assert not end.startswith(":information_source:"), "its severity is at least a warning"
	assert any(name in text for _, event, text in alerts(rig, "cameras/slow") if event == "total"), "alerts.log gets the totals the card reads"


@pytest.mark.parametrize("after", [0.0, 2.5, 30.0])
def test_a_slow_camera_that_ends_last_is_named_whenever_the_last_check_falls(monkeypatch, tmp_path, after):
	# Every camera stops at its 880th frame, so the slow one ends last, and the watch checks on while its video is finished
	rig = forty(monkeypatch, tmp_path, 3)
	good = np.arange(880) / 40 + 0.1
	slow = np.concatenate([good[:120], good[119] + np.arange(1, 761) / 27.1])
	record(rig, [good, slow, good], ends=True, after=after)
	rig.watch.Stop()
	named(rig, "Camera1", 880)


@pytest.mark.parametrize("closing_s", [0.2, 5.0, 60.0])
def test_a_camera_slow_as_it_ended_is_named_however_long_campy_takes_to_close(monkeypatch, tmp_path, closing_s):
	rig = forty(monkeypatch, tmp_path)
	good = np.arange(0, 15, 1 / 40) + 0.1
	slow = turned(good, 5, 27.1, 15)
	record(rig, [good, slow, good, good])
	rig.stopping = True # Ctrl-C
	for row in rig.rows:
		row.State(status.ENDED, only_from=(status.GRABBING,))
	for _ in range(int(closing_s / watch.EVERY_S)):
		rig.clock.now += watch.EVERY_S
		rig.watch.Check()
	rig.clock.now += closing_s % watch.EVERY_S
	rig.watch.Stop()
	named(rig, "Camera1", len(slow))


@pytest.mark.parametrize("jitter", [0.0, 0.03])
@pytest.mark.parametrize("fps", [38.0, 30.0, 27.1, 26.6, 26.0, 24.0, 20.0, 10.0])
def test_a_camera_that_became_slow_is_named_however_slow(monkeypatch, tmp_path, fps, jitter):
	# Under two thirds of the trigger's rate, each of its steps counts as a missed pulse: more of them than frames it is short
	rig = forty(monkeypatch, tmp_path, 3)
	good = np.arange(0, 22, 1 / 40) + 0.1
	slow = turned(good, 3, fps, 22)
	slow[1:] += np.random.default_rng(1).uniform(-jitter / 40, jitter / 40, len(slow) - 1)
	record(rig, [good, slow, good])
	rig.watch.Stop()
	named(rig, "Camera1", len(slow))


@pytest.mark.parametrize("first", [0.3, 0.9, 1.4, 2.0])
@pytest.mark.parametrize("stop_s", [0.5, 1.9, 4.0, 9.0])
@pytest.mark.parametrize("left_s", [0.0, 1.0, 5.0, 9.0])
def test_one_stop_near_the_end_is_missed_pulses_not_a_slow_camera(monkeypatch, tmp_path, stop_s, left_s, first):
	# left_s: how long the recording goes on after it. Its frames go on as before, so it isn't slow
	rig = forty(monkeypatch, tmp_path)
	good = np.arange(0, 40, 1 / 40) + 0.1
	stopped = good[(good < 40 - left_s - stop_s) | (good >= 40.05 - left_s)]
	record(rig, [good, stopped, good, good], first=first)
	rig.watch.Stop()
	assert "slower than the trigger" not in rig.Sent()[-1]
	assert not alerts(rig, "cameras/slow") and not [k for k, _, _ in alerts(rig) if k.endswith("/slow")]


@pytest.mark.parametrize("fps", [36.0, 27.1, 24.0])
@pytest.mark.parametrize("pause_s", [0.7, 3, 12])
def test_a_camera_slow_as_it_ended_is_named_with_a_pause_in_that_time(monkeypatch, tmp_path, fps, pause_s):
	# The pause's pulses are the trigger's: taken for the camera's own, they were as many as it was short of
	rig = forty(monkeypatch, tmp_path, 3)
	good = np.arange(0, 24, 1 / 40) + 0.1
	slow = turned(good, 6, fps, 24)
	record(rig, [np.where(t >= 15, t + pause_s, t) for t in (good, slow, good)])
	rig.watch.Stop()
	named(rig, "Camera1", len(slow))


@pytest.mark.parametrize("first", [0.3, 1.1, 1.7])
def test_a_few_missed_pulses_and_pauses_near_the_end_are_not_a_slow_camera(monkeypatch, tmp_path, first):
	# Camera1 misses 8 and 10 pulses some seconds apart, and the trigger pauses twice: pulses missed, not a slow camera
	rig = forty(monkeypatch, tmp_path, 3, frameRate=20)
	good = np.arange(0, 24, 1 / 20) + 0.1
	its = np.delete(good, np.r_[240:248, 330:340, 425:432])
	record(rig, [np.where(t >= 21, t + 5.7, np.where(t >= 19.6, t + 2, t)) for t in (good, its, good)], first=first)
	rig.watch.Stop()
	assert "slower than the trigger" not in rig.Sent()[-1] and rig.watch.missedAlone[1] == 25


def test_stops_with_good_time_between_are_not_a_slow_camera(monkeypatch, tmp_path):
	# Three stops of 0.7 s, 4 s apart, to the end: as many pulses missed, and its frames go on as before in between
	rig = forty(monkeypatch, tmp_path, 3)
	good = np.arange(0, 40, 1 / 40) + 0.1
	stopped = good[~(((good > 28.3) & (good < 29)) | ((good > 32.3) & (good < 33)) | ((good > 36.3) & (good < 37)))]
	record(rig, [good, stopped, good], first=2)
	rig.watch.Stop()
	assert "slower than the trigger" not in rig.Sent()[-1] and rig.watch.missedAlone[1] == len(good) - len(stopped)


def test_one_stop_and_a_trigger_that_pauses_often_are_not_a_slow_camera(monkeypatch, tmp_path):
	# A second's pause in every 2 s to the end, after one stop of 3 s: the pauses' pulses aren't the camera's own
	rig = forty(monkeypatch, tmp_path, 3)
	good = np.arange(0, 28, 1 / 40) + 0.1
	stopped = good[(good < 22) | (good > 25)] # (in the last 6 s that the trigger ran)
	wait = lambda t: t + np.floor(np.maximum(0, t - 25)) * 1.0
	record(rig, [wait(good), wait(stopped), wait(good)], first=1.1)
	rig.watch.Stop()
	assert "slower than the trigger" not in rig.Sent()[-1]


def test_the_trigger_slowing_in_its_first_seconds_hides_no_slow_camera(monkeypatch, tmp_path):
	# An outside trigger at 40 for 1.5 s and 30 from then on: the cameras' first frames give a rate that is over
	rig = forty(monkeypatch, tmp_path)
	good = np.concatenate([np.arange(0, 1.5, 1 / 40), np.arange(1.5, 70, 1 / 30)]) + 0.1
	record(rig, [good, good, good, turned(good, 20, 20, 70)])
	assert [key for key, event, _ in alerts(rig) if event == "problem" and "slow" in key] == ["Camera3/slow"]


def test_slow_cameras_left_alone_are_held_to_the_rate_the_trigger_last_had(monkeypatch, tmp_path):
	# Not to that of their first frames: this trigger ran at 40 for 1.5 s, and at 30 from then on. As the good ones end, the
	# slow ones begin to keep up with it: their alerts are over 2 min later
	rig = forty(monkeypatch, tmp_path)
	good = np.concatenate([np.arange(0, 1.5, 1 / 40), np.arange(1.5, 40, 1 / 30)]) + 0.1
	slow = np.concatenate([good[good < 1.6], np.arange(1.65, 40, 1 / 22), np.arange(40.1, 200, 1 / 30)])
	record(rig, [good, good, slow, slow], ends=True)
	assert [event for key, event, _ in alerts(rig) if "slow" in key and event in ("problem", "resolved")] == ["problem",
		"resolved"] # both in one alert
	assert not [key for key in rig.watch.Open() if key.endswith("/slow")]


def test_the_total_has_no_pulses_a_slow_camera_missed_once_alone(monkeypatch, tmp_path):
	# No other camera could tell those from the trigger's pauses
	rig = forty(monkeypatch, tmp_path, 3)
	good = np.arange(0, 60, 1 / 40) + 0.1
	record(rig, [good, good, turned(good, 20, 20, 160)], ends=True)
	rig.watch.Stop()
	assert 0 < rig.watch.missedGot[2] <= 40 * 20 < rig.watch.missedAlone[2] # 20 a second for the 40 s with the others


def test_two_slow_cameras_in_a_short_recording_are_named_though_the_good_ones_end_first(monkeypatch, tmp_path):
	# 280 frames each. The slow two are left alone before there was enough to compare: next to each other they keep up
	rig = forty(monkeypatch, tmp_path, recTimeInSec=7)
	record(rig, [np.arange(280) / fps + 0.1 for fps in (40, 40, 27.1, 27.1)], ends=True, after=2.5)
	rig.watch.Stop()
	named(rig, "Camera2", 280)
	named(rig, "Camera3", 280)


@pytest.mark.parametrize("late_fps", [27.1, 20.0])
def test_a_slow_alert_stays_open_when_only_slow_cameras_are_left(monkeypatch, tmp_path, late_fps):
	# Camera2 is slow all along, and said so. Camera3 becomes slow 10 s before the good two have their frames
	rig = forty(monkeypatch, tmp_path, recTimeInSec=120)
	good = np.arange(4800) / 40 + 0.1
	record(rig, [good, good, np.arange(0, 170, 1 / 27.1) + 0.1, turned(good, 110, late_fps, 170)], ends=True)
	assert [t for key, event, t in alerts(rig) if event == "resolved" and "slow" in key] == []
	assert "Camera2/slow" in rig.watch.Open()
	rig.watch.Stop()
	for name in ("Camera2", "Camera3"):
		assert re.search(r"- {}: \d+ frames, slower than the trigger".format(name), rig.Sent()[-1]), rig.Sent()[-1]


def test_a_slow_camera_that_keeps_up_again_after_the_good_ones_ended_is_over(monkeypatch, tmp_path):
	# The other way round: left with a slower one, it makes the rate the trigger last had, and that is enough to tell
	rig = forty(monkeypatch, tmp_path, recTimeInSec=60)
	good = np.arange(2400) / 40 + 0.1
	slow = np.arange(0, 60, 1 / 27.1) + 0.1
	record(rig, [good, good, np.concatenate([slow, np.arange(slow[-1] + 1 / 40, 260, 1 / 40)]),
		np.arange(0, 260, 1 / 27.1) + 0.1], ends=True)
	assert [k for k in rig.watch.Open() if k.endswith("/slow")] == ["Camera3/slow"] # (said together, so not yet "resolved")


def test_the_triggers_own_rate_can_fall_after_a_camera_was_lost(monkeypatch, tmp_path):
	# An outside trigger that goes from 40 to 30 a second once Camera3 is gone: the two that keep to it aren't slow, and
	# one that then isn't up to 30 is still said
	rig = forty(monkeypatch, tmp_path)
	fast, then = np.arange(0, 60, 1 / 40) + 0.1, np.arange(1, 1800) / 30
	good = np.concatenate([fast, fast[-1] + then])
	record(rig, [good, good, np.concatenate([good[good < 80], np.arange(80, 120, 1 / 20)]), fast[fast < 50]], ends=True)
	assert [key for key, event, _ in alerts(rig) if event == "problem" and "slow" in key] == ["Camera2/slow"]


@pytest.mark.parametrize("alone", ["never", "after the other ended", "before the other started"])
def test_pulses_the_others_got_stay_on_the_card_beside_one_missed_alone(monkeypatch, tmp_path, alone):
	# Camera1 misses 200 pulses that Camera0 gets, and one while it records alone, which can as well be the trigger's
	frames = 6000
	pulses = np.arange(frames + 1000) / 40 + 0.1
	got = np.ones(len(pulses), bool)
	got[2000:2200] = False
	late = 160 if alone == "before the other started" else 0 # Camera0's first pulse, 4 s in
	if alone != "never":
		got[frames + 100 if alone == "after the other ended" else 60] = False
	rig = forty(monkeypatch, tmp_path, 2)
	record(rig, [pulses[late:late + frames], pulses[got][:frames]], ends=True)
	rig.watch.Stop()
	more = "" if alone == "never" else ", and for 1 more while no other camera could tell"
	assert "- Camera1: 6000 frames, no frame for 200 trigger pulses the other cameras got" + more in rig.Sent()[-1].split("\n")
	assert [text for _, _, text in alerts(rig, "cameras/missed")] == [
		"1 of 2 cameras missed trigger pulses that the others got: Camera1 200"]
	for name in rig.names:
		closed(rig.watch.folder, name, frames)
	card = endsummary.Summary(rig.watch.folder)
	assert card["level"] != "ok" and "every frame saved" not in "\n".join(texts(card))


@pytest.mark.parametrize("first", [0.3, 0.9, 1.4, 2.0])
@pytest.mark.parametrize("pause_s, held_s", [(2, 0), (2, 0.5), (2, 1), (2, 1.5), (2, 2.5), (2, 3), (2, 9), (0.5, 3), (0.5, 1.2),
	(0.1, 1.3), (0.1, 2.5), (0.025, 1.6), (1, 1.8), (20, 1.5), (20, 4), (600, 2.2)])
def test_a_camera_whose_frames_come_late_as_the_trigger_resumes_shares_the_pause(monkeypatch, tmp_path, pause_s, held_s,
		first):
	# Its process is held up (a busy computer or disk): all of its frames come, with their right timestamps
	rig = forty(monkeypatch, tmp_path)
	bout = np.arange(0, 30, 1 / 40) + 0.1
	resumes = bout[-1] + 1 / 40 + pause_s
	good = np.concatenate([bout, bout - bout[0] + resumes])
	late = np.where((good >= resumes - 0.01) & (good < resumes + held_s), resumes + held_s, good)
	gaps = record(rig, [good] * 4, arrive=[good, good, good, late], first=first)
	assert {g.missed for g in gaps} == {int(round(pause_s * 40))}
	rig.watch.Stop()
	assert [(k, t) for k, _, t in alerts(rig) if k.endswith("/missed")] == [], "no camera missed what the others got"
	assert [n for n, _ in rig.watch.pauses] == [int(round(pause_s * 40))], "one pause, counted once"


def test_a_pause_in_the_first_second_is_shared_by_a_camera_whose_frames_come_late(monkeypatch, tmp_path):
	# After 20 frames, too few to know its period by: it counts the pause's pulses only 10 frames after it is back
	rig = forty(monkeypatch, tmp_path)
	good = np.concatenate([np.arange(20) / 40 + 0.1, np.arange(1200) / 40 + 3])
	record(rig, [good] * 4, arrive=[good] * 3 + [np.concatenate([good[:20], np.maximum(good[20:], 6.95 + np.arange(1200) / 100)])],
		first=1.99)
	rig.watch.Stop()
	assert [(k, t) for k, _, t in alerts(rig) if k.endswith("/missed")] == [] and len(rig.watch.pauses) == 1


@pytest.mark.parametrize("own", [0, 60])
def test_pulses_of_its_own_are_said_of_a_camera_whose_frames_came_late(monkeypatch, tmp_path, own):
	# The same, but the camera also misses 60 pulses just after the pause: those are its own
	rig = forty(monkeypatch, tmp_path)
	bout = np.arange(0, 30, 1 / 40) + 0.1
	good = np.concatenate([bout, bout - bout[0] + 32.1])
	its = good[(good < 32) | (good > 32.09 + own / 40)]
	record(rig, [good] * 3 + [its], arrive=[good] * 3 + [np.maximum(its, np.where(its > 32, 36.0, 0))])
	rig.watch.Stop()
	assert [n for n, _ in rig.watch.pauses] == [int(round((32.1 - bout[-1]) * 40)) - 1]
	assert [t.rpartition(": ")[2] for _, _, t in alerts(rig, "cameras/missed")] == (["Camera3 60"] if own else [])


@pytest.mark.parametrize("own, said", [(63, []), (20, ["Camera2 20"])])
def test_a_late_camera_shares_a_pause_that_only_one_other_could_tell(monkeypatch, tmp_path, own, said):
	# Camera0 is slow and misses pulses all the time, so Camera1's gap can be the trigger's pause or its own, and is said as
	# either. Camera2's frames come late: with as many pulses missing, that was the pause; with fewer, it missed its own
	rig = forty(monkeypatch, tmp_path, 3)
	good = np.arange(0, 90, 1 / 40) + 0.1
	paused = np.where(good >= 60, good + 63 / 40, good)
	its = paused if own == 63 else np.delete(np.arange(0, 91.5, 1 / 40) + 0.1, slice(2400, 2400 + own))
	slow = turned(good, 20, 24, 90)
	record(rig, [np.where(slow >= 60, slow + 63 / 40, slow), paused, its], arrive=[np.where(slow >= 60, slow + 63 / 40, slow),
		paused, np.maximum(its, np.where(its > 60, 67.0, 0))])
	rig.watch.Stop()
	assert any("Camera1: no frame for 63 trigger pulses" in t and "the trigger paused, or the camera missed them" in t
		for _, _, t in alerts(rig))
	totals = [t for _, event, t in alerts(rig, "cameras/missed") if event == "total"]
	assert [x for t in totals for x in t.split(": ")[1].split(", ") if not x.startswith("Camera0")] == said


@pytest.mark.parametrize("starts", [0.1, 0.5, 1.9])
@pytest.mark.parametrize("missed", [(1, 1), (6, 8)])
def test_pulses_that_two_cameras_miss_in_the_first_second_are_no_pause(monkeypatch, tmp_path, missed, starts):
	# The other two got them. Not yet started at the check before, they were left out, and "the trigger paused"
	rig = forty(monkeypatch, tmp_path)
	good = np.arange(0, 30, 1 / 40) + starts
	record(rig, [np.delete(good, slice(8, 8 + missed[0])), good, good, np.delete(good, slice(14, 14 + missed[1]))], first=0.05)
	rig.watch.Stop()
	assert rig.watch.pauses == [] and {c: k for c, k in rig.watch.missedGot.items() if k} == {0: missed[0], 3: missed[1]}


def test_the_rates_said_leave_out_a_pause_that_ends_as_the_watch_checks(monkeypatch, tmp_path):
	# One camera's next frame is there at the check and the other's isn't yet: the pause was counted by neither check
	rig = forty(monkeypatch, tmp_path, 3, frameRate=30)
	good, own = np.arange(0, 20, 1 / 30) + 0.1, np.arange(0, 20, 1 / 20) + 0.1
	good, slow = (np.where(t > 6.69, t + 2 / 3, t) for t in (good, own))
	record(rig, [good, slow, good], arrive=[good, slow, good + 0.02], first=1.3767)
	rig.watch.Stop()
	fps, of = re.search(r"slower than the trigger for [^:]*: ([\d.]+) frames/s, not ([\d.]+)", rig.Sent()[-1]).groups()
	assert float(of) == pytest.approx(30, rel=0.02) and float(fps) == pytest.approx(20, rel=0.03)


@pytest.mark.parametrize("first", [0.3, 0.7, 1.1, 1.5, 1.9])
def test_the_rates_said_leave_out_a_pause_that_began_just_before_a_check(monkeypatch, tmp_path, first):
	# Up to half a second of it was counted as time that the trigger ran: 23.3 frames a second were said of a 25 Hz trigger
	rig = forty(monkeypatch, tmp_path, 3, frameRate=25)
	pulses = np.arange(0, 14, 1 / 25) + 0.1
	own = np.arange(0, 14, 1 / 10) + 0.1
	good, slow = np.where(pulses > 6.7, pulses + 11.6, pulses), np.where(own > 6.7, own + 11.6, own)
	record(rig, [good, slow, good], first=first)
	rig.watch.Stop()
	fps, of = re.search(r"slower than the trigger for [^:]*: ([\d.]+) frames/s, not ([\d.]+)", rig.Sent()[-1]).groups()
	assert float(of) == pytest.approx(25, rel=0.02) and float(fps) == pytest.approx(10, rel=0.03)


def test_a_pause_waits_for_a_camera_that_can_not_count_it_yet(monkeypatch, tmp_path):
	# 20 frames a second: the pulses among a camera's first 30 frames are counted at its 31st. Camera3 missed 8 of its own
	# first, and gets there last: the pause was said without it, and its count of it then as its own
	rig = forty(monkeypatch, tmp_path, frameRate=20)
	good = np.arange(0, 30, 1 / 20)
	good = np.where(good >= 1.4, good + 1.25, good) + 0.1 # paused for 25 pulses
	record(rig, [good, good, good, np.delete(good, slice(5, 13))], first=0.85)
	rig.watch.Stop()
	assert [n for n, _ in rig.watch.pauses] == [25] and {c: k for c, k in rig.watch.missedAlone.items() if k} == {3: 8}


def test_a_slow_camera_that_had_frames_meanwhile_says_that_the_trigger_ran(monkeypatch, tmp_path):
	# Camera2, slower since 20 s, stops for half a second, and a second later the other two do, for as long. It had frames
	# then, so the trigger didn't pause
	rig = forty(monkeypatch, tmp_path, 3)
	good = np.arange(0, 60, 1 / 40) + 0.1
	slow = turned(good, 20, 36, 60)
	its = good[(good < 29.5) | (good >= 30)]
	record(rig, [its, its, slow[(slow < 28) | (slow >= 28.5)]], first=0.6)
	rig.watch.Stop()
	assert rig.watch.pauses == []


def test_a_camera_that_starts_later_is_not_asked_of_a_pause_in_the_first_second(monkeypatch, tmp_path):
	# As below, but the pause comes before any camera knows its period: only how many pulses each has had can tell
	rig = forty(monkeypatch, tmp_path)
	good = np.concatenate([np.arange(20) / 40, np.arange(1.5, 30, 1 / 40)]) + 0.1
	record(rig, [good, good, good, good[good > 1.7]], first=1.65)
	rig.watch.Stop()
	assert len(rig.watch.pauses) == 1 and not any(rig.watch.missedAlone.values())


def test_pauses_and_misses_in_the_first_seconds_are_each_counted_once(monkeypatch, tmp_path):
	# 20 frames a second. Two cameras miss 13 pulses of their own at first, so they know their period only after the
	# second pause, and the other two before it: the first was said without them, and then again as theirs
	rig = forty(monkeypatch, tmp_path, frameRate=20)
	good = np.arange(0, 30, 1 / 20)
	good = good + np.where(good >= 1.0, 1.25, 0) + np.where(good >= 1.65, 3.2, 0) + 0.1
	its = np.delete(good, np.r_[7:15, 26:31])
	gaps = record(rig, [its, its, good, good], arrive=[its + 0.01, its + 0.01, good + 0.02, good + 0.03], first=1.64)
	rig.watch.Stop()
	for c in range(4):
		assert sum(n for n, _ in rig.watch.pauses) + rig.watch.missedAlone[c] == gaps[c].missed
	assert {c: k for c, k in rig.watch.missedGot.items() if k} == {0: 13, 1: 13}


def test_cameras_that_missed_pulses_just_before_a_pause_are_told_apart_from_it(monkeypatch, tmp_path):
	# The trigger pauses one frame after two cameras' own misses. The third one's last frame came 10 ms before theirs, which
	# isn't "no frame since"
	rig = forty(monkeypatch, tmp_path, 3)
	good = np.arange(0, 40, 1 / 40) + 0.1
	good = np.where(good > good[800], good + 5, good)
	its = np.delete(good, slice(790, 800))
	record(rig, [its, its, good], arrive=[its + 0.012, its + 0.012, good + 0.002], first=1.3)
	rig.watch.Stop()
	assert [n for n, _ in rig.watch.pauses] == [200]
	assert {c: k for c, k in rig.watch.missedGot.items() if k} == {0: 10, 1: 10}


@pytest.mark.parametrize("gaps, first", [(((10, 2.5), (11.9, 2.1)), 0.5), (((10, 0.5), (11.4, 0.5)), 0.6)], ids=["others",
	"at other times"])
def test_two_cameras_that_miss_pulses_near_each_other_are_no_pause(monkeypatch, tmp_path, gaps, first):
	# Not as many, or not at the same time: each camera's own
	rig = forty(monkeypatch, tmp_path, 2)
	good = np.arange(0, 40, 1 / 40) + 0.1
	stamps = [good[(good < a) | (good >= a + s)] for a, s in gaps]
	record(rig, stamps, first=first)
	rig.watch.Stop()
	assert rig.watch.pauses == []


def test_a_camera_that_starts_later_is_not_asked_of_a_pause_before(monkeypatch, tmp_path):
	# Camera3 starts 3 s after the others, just after the trigger has paused for 2 s: they shared the pause, all three
	rig = forty(monkeypatch, tmp_path)
	good = np.concatenate([np.arange(0, 1, 1 / 40), np.arange(3, 30, 1 / 40)]) + 0.1
	record(rig, [good, good, good, good[good > 3.2]], first=0.9)
	rig.watch.Stop()
	assert [n for n, _ in rig.watch.pauses] == [80] and not any(rig.watch.missedAlone.values())


def test_two_cameras_with_the_same_gap_at_the_same_time_do_not_blame_each_other(monkeypatch, tmp_path):
	# Camera0 misses pulses all the time, so it can't tell a pause. Camera2's frames come late as the trigger resumes: for a
	# moment it looks slow, and was said to have missed the 5 pulses of the pause "that the other cameras got", Camera1's too
	rig = forty(monkeypatch, tmp_path, 3)
	good = np.arange(0, 80, 1 / 40) + 0.1
	slow = turned(good, 16.6, 18.4, 80)
	good, slow = np.where(good >= 62.1, good + 0.125, good), np.where(slow >= 62.1, slow + 0.125, slow)
	record(rig, [slow, good, good], arrive=[slow, good, np.where((good > 62.1) & (good < 64.4), 64.4, good)], first=0.5)
	rig.watch.Stop()
	said = [t for key, event, t in alerts(rig) if event == "problem" and key in ("Camera1/missed", "Camera2/missed")]
	assert not [t for t in said if "that the other cameras got" in t]
	assert not [t for _, event, t in alerts(rig, "cameras/missed") if event == "total" and re.search("Camera[12]", t)]


def test_a_camera_that_shared_a_pause_late_owes_nothing_after_it(monkeypatch, tmp_path):
	# 40 pulses of the pause are said already. The 60 it misses 20 s later are its own, all of them
	rig = forty(monkeypatch, tmp_path)
	good = np.arange(0, 60, 1 / 40) + 0.1
	good = np.where(good >= 20, good + 1, good)
	its = good[(good < 45) | (good >= 46.5)]
	record(rig, [good] * 3 + [its], arrive=[good] * 3 + [np.where((its > 20.9) & (its < 24.5), 24.5, its)])
	rig.watch.Stop()
	assert [n for n, _ in rig.watch.pauses] == [40] and {c: k for c, k in rig.watch.missedGot.items() if k} == {3: 60}


def test_a_late_camera_whose_clock_is_a_little_off_shares_a_long_pause(monkeypatch, tmp_path):
	# 24,000 pulses by the others' count, and 2 more by its own: its first second, which gave its period, was 0.1 ms short
	rig = forty(monkeypatch, tmp_path)
	good = np.arange(0, 60, 1 / 40) + 0.1
	good = np.where(good >= 30, good + 600, good)
	record(rig, [good] * 3 + [good - 1e-4 * np.minimum(good, 1)], arrive=[good] * 3 + [np.where((good > 629) & (good < 634), 634, good)])
	rig.watch.Stop()
	assert [n for n, _ in rig.watch.pauses] == [24000] and not any(rig.watch.missedAlone.values())


@pytest.mark.parametrize("late", [1, 0], ids=["a good one late", "the slow one late"])
def test_a_long_pause_beside_a_slow_camera_and_a_late_one_blames_no_good_camera(monkeypatch, tmp_path, late):
	# Camera0 misses pulses all the time, some not yet said as the trigger pauses for 20 s. One camera's frames come 4 s late
	rig = forty(monkeypatch, tmp_path, 3)
	good = np.arange(0, 60, 1 / 40) + 0.1
	stamps = [np.where(t >= 30, t + 20, t) for t in (turned(good, 21.7, 24, 60), good, good)]
	arrive = [np.where((t >= 49.9) & (t < 54), 54, t) if c == late else t for c, t in enumerate(stamps)]
	record(rig, stamps, arrive=arrive)
	rig.watch.Stop()
	assert not [t for _, event, t in alerts(rig) if event in ("problem", "total") and re.search("Camera[12]", t.split(":")[0] +
		(t if event == "total" else "")) and "got" in t]


def test_a_pause_is_not_shortened_by_pulses_a_slow_camera_missed_before_it(monkeypatch, tmp_path):
	# Camera0 misses pulses all the time, and those since 30 s are said just as the trigger has paused: the other two are
	# silent then for the pause, not for those
	rig = forty(monkeypatch, tmp_path, 3)
	good = np.arange(0, 80, 1 / 40) + 0.1
	at = good[np.searchsorted(good, 27.75)]
	later = [np.where(t >= at, t + 27, t) for t in (turned(good, 14.2, 26.6, 80), good)]
	record(rig, [later[0], later[1], later[1]], arrive=[later[0], np.where((later[1] > at + 26) & (later[1] < at + 35.8),
		at + 35.8, later[1]), later[1]], first=0.89)
	rig.watch.Stop()
	assert [n for n, _ in rig.watch.pauses] == [27 * 40]


def test_the_only_good_camera_late_after_a_pause_beside_one_slow_from_its_first_frame(monkeypatch, tmp_path):
	# Their gaps overlap, and the slow one's is in its own count: the check failed with an error (KeyError)
	rig = forty(monkeypatch, tmp_path, 2)
	good, own = (np.where(t >= 20, t + 2.5, t) for t in (np.arange(0, 60, 1 / 40) + 0.1, np.arange(0, 60, 1 / 27) + 0.1))
	record(rig, [good, own], arrive=[np.where((good > 22) & (good < 24), 24, good), own])
	rig.watch.Stop()
	assert [n for n, _ in rig.watch.pauses] == [100] and rig.watch.missedAlone[0] == 0


def missed(rig, name, pulses):
	# In the end message as pulses that another camera got, and in the total and the card
	rig.watch.Stop()
	for c, n in enumerate(rig.names):
		closed(rig.watch.folder, n, rig.grabbed[c])
	assert "- {}: {} frames, no frame for {} trigger pulses the other cameras got".format(name, rig.grabbed[
		rig.names.index(name)], pulses) in rig.Sent()[-1].split("\n")
	assert [t.rpartition(": ")[2] for _, event, t in alerts(rig, "cameras/missed") if event == "total"] == ["{} {}".format(name,
		pulses)]
	card = endsummary.Summary(rig.watch.folder)
	assert card["level"] != "ok" and "every frame saved" not in "\n".join(texts(card))


@pytest.mark.parametrize("held_s", [0, 1.5])
def test_pulses_missed_by_a_camera_just_held_up_are_ones_the_other_got(monkeypatch, tmp_path, held_s):
	# Camera1 is held up for 1.5 s, and 0.6 s into that it starts to miss pulses, 120 of them. Its late frames and those
	# pulses are more than Camera0 has had since, so that one looks slow just then. It is never late, and got them all
	rig = forty(monkeypatch, tmp_path, 2)
	good = np.arange(0, 240, 1 / 40) + 0.1
	its = np.delete(good, slice(1147, 1267)) # 28.8 to 31.8 s
	record(rig, [good, its], arrive=[good, np.where((its > 28.17) & (its < 28.18 + held_s), 28.18 + held_s, its)], first=0.8)
	missed(rig, "Camera1", 120)


def test_pulses_missed_soon_after_the_other_camera_stopped_are_ones_it_got(monkeypatch, tmp_path):
	# Camera1 stops for 3 s, and has every frame again from 43 s on, but is slow over the last 6 s. Camera0 misses 5 at 46 s
	rig = forty(monkeypatch, tmp_path, 2)
	good = np.arange(0, 240, 1 / 40) + 0.1
	record(rig, [np.delete(good, slice(1840, 1845)), np.delete(good, slice(1600, 1720))])
	rig.watch.Stop()
	assert {c: k for c, k in rig.watch.missedGot.items() if k} == {0: 5, 1: 120}


@pytest.mark.parametrize("fps", [22, 30, 36])
@pytest.mark.parametrize("pulses, late_s", [(1, 0), (3, 0), (20, 0), (100, 0), (100, 3), (100, 6), (800, 4)])
def test_the_only_good_camera_is_not_blamed_for_a_pause_by_a_slow_one(monkeypatch, tmp_path, fps, pulses, late_s):
	# Camera1 has been slow since 20 s, and said so. The trigger pauses at 60 s, and Camera0's frames come late after it: the
	# slow camera's part of the pause has been said by then. Those pulses came to no camera
	rig = forty(monkeypatch, tmp_path, 2)
	good = np.arange(0, 120, 1 / 40) + 0.1
	good, slow = (np.where(t >= 60.09, t + pulses / 40, t) for t in (good, turned(good, 20, fps, 120)))
	back = good[good >= 60.09][0]
	record(rig, [good, slow], arrive=[np.where((good >= back) & (good < back + late_s), back + late_s, good), slow])
	rig.watch.Stop()
	assert rig.watch.missedGot[0] == 0


def test_a_slow_camera_that_missed_some_after_the_pause_still_shares_it(monkeypatch, tmp_path):
	# As above, but it misses 10 more 3 s after the pause, said on their own before the good camera's late frames come
	rig = forty(monkeypatch, tmp_path, 2)
	good = np.arange(0, 120, 1 / 40) + 0.1
	good, slow = (np.where(t >= 60.09, t + 2.5, t) for t in (good, turned(good, 20, 30, 120)))
	record(rig, [good, slow[(slow < 65.5) | (slow > 65.75)]], arrive=[np.where((good > 62.59) & (good < 71), 71, good),
		slow[(slow < 65.5) | (slow > 65.75)]])
	rig.watch.Stop()
	assert rig.watch.missedAlone[0] == 100 and rig.watch.missedGot[0] == 0


@pytest.mark.parametrize("at", range(2400, 2404))
def test_a_pause_too_short_for_a_slow_camera_to_tell_is_not_the_good_ones_miss(monkeypatch, tmp_path, at):
	# One pulse doesn't come. The slow camera takes each frame as soon as it is ready, a pulse having come meanwhile: at some
	# moments the pause hides in its own longer time between frames
	rig = forty(monkeypatch, tmp_path, 2)
	good = np.delete(np.arange(0, 120, 1 / 40) + 0.1, at)
	slow = list(good[:800])
	while slow[-1] + 1 / 30 < good[-1]:
		slow.append(max(slow[-1] + 1 / 30, good[np.searchsorted(good, slow[-1] + 1e-9, side="right")]))
	record(rig, [good, np.array(slow)])
	rig.watch.Stop()
	assert rig.watch.missedGot[0] == 0


def test_a_long_stop_of_the_only_good_camera_is_not_the_triggers_planned_pause(monkeypatch, tmp_path):
	# Pauses of 12 s and more are planned. The good camera stops for 15 s, and the slow one records on
	rig = forty(monkeypatch, tmp_path, 2, alertTriggerPauseSec=12)
	good = np.arange(0, 120, 1 / 40) + 0.1
	record(rig, [np.delete(good, slice(2400, 3000)), turned(good, 20, 36, 120)])
	rig.watch.Stop()
	assert not rig.watch.planned and rig.watch.missedGot[0] == 600


def test_a_slow_camera_without_a_frame_since_says_nothing_of_a_pause_at_the_end(monkeypatch, tmp_path):
	# The recording ends just as the trigger resumes: the good camera has its next frame, and the slow one not yet
	rig = forty(monkeypatch, tmp_path, 2)
	good = np.arange(0, 60, 1 / 40) + 0.1
	record(rig, [np.append(good, good[-1] + 21 / 40), turned(good, 20, 30, 60)])
	rig.watch.Stop()
	assert rig.watch.missedAlone[0] == 20 and rig.watch.missedGot[0] == 0


@pytest.mark.parametrize("later", [50, 150])
def test_a_camera_back_from_a_pause_it_was_unplugged_in_owes_nothing(monkeypatch, tmp_path, later):
	# Its frames stop, the trigger pauses, and only then is it found gone; back, it counts nothing for that time
	# (TriggerGaps.Restart). Pulses it misses later are its own, all of them
	rig = forty(monkeypatch, tmp_path)
	for row in rig.rows:
		row.Period(1 / 40)
	paced(rig, 30, 40, 40, 40, 40)
	paced(rig, 2, 40, 40, 40, 0)
	paced(rig, 3, 0, 0, 0, 0)
	for c in range(3):
		rig.Pause(c, 120)
	paced(rig, 4, 40, 40, 40, 0)
	assert [n for n, _ in rig.watch.pauses] == [120]
	rig.rows[3].State(status.LOST)
	paced(rig, 4, 40, 40, 40, 0)
	rig.rows[3].State(status.GRABBING)
	paced(rig, 10, 40, 40, 40, 40)
	rig.Pause(3, later)
	paced(rig, 10, 40, 40, 40, 40)
	rig.watch.Stop()
	assert [t.rpartition(": ")[2] for _, _, t in alerts(rig, "cameras/missed")] == ["Camera3 {}".format(later)]


def test_an_alert_after_a_line_cut_short_can_be_read(tmp_path):
	# A disk full for a moment takes the first part of a line. The next one was written on right after it
	log = notify.Notifier("Test rig", channels=[], background=False, say=lambda t: None)
	log.log = str(tmp_path / "alerts.log")
	assert log.Log("info", None, "note", "logged only", "before")
	with open(tmp_path / "alerts.log", "a", encoding="utf-8") as f:
		f.write('{"time": "2026-12-27T20:00:00", "key": "cameras/sl')
	assert log.Log("warning", "cameras/slow", "total", "logged only", "1 of 4 cameras slower than the trigger: Camera1")
	assert log.Log("info", None, "note", "logged only", "after")
	lines = (tmp_path / "alerts.log").read_text(encoding="utf-8").split("\n")
	assert [json.loads(x)["text"] for x in lines[:1] + lines[2:4]] == ["before",
		"1 of 4 cameras slower than the trigger: Camera1", "after"] and lines[4:] == [""]
	assert endsummary.Alerts(str(tmp_path))[1] == {"slow": "1 of 4 cameras slower than the trigger: Camera1"}


def test_an_alerts_log_that_may_only_be_written_still_gets_its_lines(tmp_path, monkeypatch):
	log = notify.Notifier("Test rig", channels=[], background=False, say=lambda t: None)
	log.log, real = str(tmp_path / "alerts.log"), builtins.open

	def WriteOnly(path, mode="r", *a, **k):
		if str(path) == log.log and "r" in mode:
			raise PermissionError(13, "Permission denied", path)
		return real(path, mode, *a, **k)
	with monkeypatch.context() as m:
		m.setattr(builtins, "open", WriteOnly)
		assert log.Log("info", None, "note", "logged only", "one") and log.Log("info", None, "note", "logged only", "two")
	assert [json.loads(x)["text"] for x in (tmp_path / "alerts.log").read_text(encoding="utf-8").splitlines()] == ["one", "two"]


@pytest.mark.skipif(os.name == "nt", reason="needs a file-size limit (RLIMIT_FSIZE), which cuts a write as a full disk does")
def test_the_slow_cameras_total_is_read_after_a_full_disk_cut_it_short(monkeypatch, tmp_path):
	import resource
	rig = slow_rig(monkeypatch, tmp_path)
	fps = (40, 27, 40, 40)
	for c, f in enumerate(fps):
		rig.rows[c].Period(1 / f)
	paced(rig, 5, *fps) # too short to say it meanwhile, so the total is all that the card has
	path = os.path.join(rig.watch.folder, "alerts.log")
	usual, waits = resource.getrlimit(resource.RLIMIT_FSIZE), []

	def Sleep(seconds): # meanwhile there is room again
		waits.append(seconds)
		resource.setrlimit(resource.RLIMIT_FSIZE, usual)
	with monkeypatch.context() as m:
		m.setattr(watch.time, "sleep", Sleep)
		resource.setrlimit(resource.RLIMIT_FSIZE, (os.path.getsize(path) + 60, usual[1]))
		try:
			rig.watch.Stop()
		finally:
			resource.setrlimit(resource.RLIMIT_FSIZE, usual)
	assert waits, "the first write was not cut short: the test's own fault"
	for c, name in enumerate(rig.names):
		closed(rig.watch.folder, name, rig.grabbed[c])
	s = endsummary.Summary(rig.watch.folder)
	assert s["level"] != "ok" and "every frame saved" not in "\n".join(texts(s))


# ------------------------------------------------------------------ a camera with none to compare it with


def card(rig):
	# The After the recording card, and its lines on what couldn't be checked
	for c, name in enumerate(rig.names):
		if rig.grabbed[c]:
			closed(rig.watch.folder, name, rig.grabbed[c])
	s = endsummary.Summary(rig.watch.folder)
	return s, texts(s, "note")


ALONE = "no other camera on the trigger was recording to compare it with"


@pytest.mark.parametrize("fps", [40, 27.1], ids=["keeps up", "slow once alone"])
def test_the_card_says_that_a_camera_left_alone_was_not_checked(monkeypatch, tmp_path, fps):
	# One of two cameras is unplugged. Nothing can tell whether the other keeps up from there on, and the card says that, in
	# the same words whether it does or not
	rig = forty(monkeypatch, tmp_path, 2)
	for row in rig.rows:
		row.Period(1 / 40)
	paced(rig, 30, 40, 40)
	rig.rows[0].State(status.LOST)
	paced(rig, 120, 0, fps)
	rig.watch.Stop()
	s, notes = card(rig)
	assert notes == ["Camera1's rate couldn't be checked for 2 min: " + ALONE]
	assert s["level"] != "ok"


def test_the_card_says_that_the_only_triggered_camera_was_not_checked(monkeypatch, tmp_path):
	rig = forty(monkeypatch, tmp_path, 1)
	paced(rig, 3, 40) # a short recording too
	rig.watch.Stop()
	s, notes = card(rig)
	assert notes == ["Camera0's rate couldn't be checked: there was no other camera on the trigger to compare it with"]
	assert s["level"] == "note" and texts(s, "ok") == ["Camera0: every frame saved (120 frames)"] and len(s["lines"]) == 2


def test_the_only_triggered_camera_beside_a_free_running_one_was_not_checked(monkeypatch, tmp_path):
	rig = forty(monkeypatch, tmp_path, 2, cams=[{"cameraTrigger": "Line3"}, {"cameraTrigger": "None"}])
	paced(rig, 30, 40, 40)
	rig.watch.Stop()
	assert card(rig)[1] == ["Camera0's rate couldn't be checked: there was no other camera on the trigger to compare it with"]


def test_the_card_says_that_a_camera_left_with_slow_ones_was_not_checked(monkeypatch, tmp_path):
	# Camera3 turns slow 3 s before the good two have their frames, too late to say so. The other one left is slow all along
	rig = forty(monkeypatch, tmp_path, recTimeInSec=40)
	good = np.arange(1600) / 40 + 0.1
	record(rig, [good, good, np.arange(0, 80, 1 / 27.1) + 0.1, turned(good, 37, 27.1, 80)], ends=True)
	rig.watch.Stop()
	notes = card(rig)[1]
	assert len(notes) == 1 and re.fullmatch(r"Camera3's rate couldn't be checked for \d\d s: only cameras slower than the "
		r"trigger were left to compare it with", notes[0]), notes


@pytest.mark.parametrize("gone_s, said", [(2, None), (20, "22 s")])
def test_the_time_that_a_camera_was_not_checked_is_what_no_comparison_covers(monkeypatch, tmp_path, gone_s, said):
	# The other one is unplugged, and back (counted by the watch's checks, 2 s apart). A few seconds are too few to say
	rig = forty(monkeypatch, tmp_path, 2)
	for row in rig.rows:
		row.Period(1 / 40)
	paced(rig, 30, 40, 40)
	rig.rows[0].State(status.LOST)
	paced(rig, gone_s, 0, 40)
	rig.rows[0].State(status.GRABBING)
	paced(rig, 30, 40, 40)
	rig.watch.Stop()
	assert card(rig)[1] == (["Camera1's rate couldn't be checked for {}: {}".format(said, ALONE)] if said else [])


@pytest.mark.parametrize("fps", [(40, 40), (40, 27.1), (40, 40, 40)])
def test_cameras_that_were_compared_get_no_such_line(monkeypatch, tmp_path, fps):
	# Through a pause of 10 minutes, too, and with the cameras' ends some seconds apart
	rig = forty(monkeypatch, tmp_path, len(fps))
	bout = [np.arange(0, 30, 1 / f) + 0.1 for f in fps]
	record(rig, [np.concatenate([b, b + 630]) for b in bout], ends=True, after=30)
	rig.watch.Stop()
	s, notes = card(rig)
	assert notes == [] and (s["level"] == "ok") == (27.1 not in fps and not rig.watch.pauses)


def test_free_running_cameras_have_no_trigger_to_be_checked_against(monkeypatch, tmp_path):
	rig = forty(monkeypatch, tmp_path, 1, cameraTrigger="None")
	paced(rig, 60, 40)
	rig.watch.Stop()
	s, notes = card(rig)
	assert notes == [] and s["level"] == "ok"


@pytest.mark.parametrize("stops_at", [4, 30])
def test_a_camera_that_stopped_is_none_to_compare_with(monkeypatch, tmp_path, stops_at):
	# Camera0's frames stop. Camera1, slow from its first frames, was then compared with no one but itself, and "kept up"
	rig = forty(monkeypatch, tmp_path, 2)
	record(rig, [np.arange(0, stops_at, 1 / 40) + 0.1, np.arange(0, stops_at + 9, 1 / 27.1) + 0.1])
	assert 1 not in rig.watch.keptUp
	rig.watch.Stop()
	assert "Camera1: {} frames, slower than the trigger".format(rig.grabbed[1]) in rig.Sent()[-1]


# ------------------------------------------------------------------ the After the recording card


SLOW = alert("cameras/slow", "warning", "total", None, "1 of 8 cameras slower than the trigger: Camera1_topC 27.1 of 60.0 "
	"frames/s")


@pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0, reason="needs a file mode that denies "
	"reading: not Windows, not root")
def test_the_card_is_not_ok_when_alerts_log_may_not_be_read(tmp_path):
	folder = recording(tmp_path, dropped={}, alerts=SLOW)
	path = os.path.join(folder, "alerts.log")
	os.chmod(path, 0)
	try:
		s = endsummary.Cache().Get(folder)
	finally:
		os.chmod(path, 0o644)
	assert s["level"] != "ok" and "every frame saved" not in "\n".join(texts(s)), \
		"alerts.log (which says a camera was slow) can't be opened, and the card says {}".format(texts(s))


def test_the_card_does_not_stay_ok_after_alerts_log_was_held_for_a_moment(tmp_path, monkeypatch):
	# Another program (an antivirus, a backup) holds the file as the card is first made, and lets go of it: the page asks
	# again every second, and the file has the same size and time
	folder = recording(tmp_path, dropped={}, alerts=SLOW)
	cache, real = endsummary.Cache(), builtins.open

	def Held(path, *a, **k):
		if os.path.basename(str(path)) == "alerts.log":
			raise PermissionError(13, "The process cannot access the file because it is being used by another process", path)
		return real(path, *a, **k)
	with monkeypatch.context() as m:
		m.setattr(builtins, "open", Held)
		held = cache.Get(folder)
	assert [t.split(" (")[0] for t in texts(held)] == ["All 8 cameras: every frame that came was saved",
		"alerts.log can't be read just now"], "it can't say that no camera missed any"
	later = [cache.Get(folder) for _ in range(3)][-1] # nothing holds it any more
	assert later == endsummary.Summary(folder) and later["level"] == "warn" # what the folder says
	assert later["level"] != "ok" and "every frame saved" not in "\n".join(texts(later)), \
		"alerts.log can be read again and says a camera was slow, and the card still says {}".format(texts(later))


def test_the_slow_cameras_total_is_not_lost_to_one_failed_write(monkeypatch, tmp_path):
	# Too short to say it meanwhile , so the total is all that the card has
	rig = slow_rig(monkeypatch, tmp_path)
	fps = (40, 27, 40, 40)
	for c, f in enumerate(fps):
		rig.rows[c].Period(1 / f)
	paced(rig, 5, *fps)
	real, held = builtins.open, []

	def HeldOnce(path, *a, **k):
		# An antivirus has alerts.log for a moment, or the share drops one request
		if os.path.basename(str(path)) == "alerts.log" and not held:
			held.append(path)
			raise PermissionError(13, "The process cannot access the file because it is being used by another process", path)
		return real(path, *a, **k)
	with monkeypatch.context() as m:
		m.setattr(builtins, "open", HeldOnce)
		rig.watch.Stop()
	assert held and "Camera1: 135 frames, slower than the trigger: 27.0 frames/s, not 40.0" in rig.Sent()[-1]
	for c, name in enumerate(rig.names):
		closed(rig.watch.folder, name, rig.grabbed[c])
	s = endsummary.Summary(rig.watch.folder)
	with open(os.path.join(rig.watch.folder, "alerts.log"), encoding="utf-8") as f:
		log = f.read()
	assert s["level"] != "ok" and "every frame saved" not in "\n".join(texts(s)), \
		"the total is lost, nothing says so ({}), and the card says {}. alerts.log:\n{}".format(rig.said, texts(s), log)


def test_one_cameras_card_after_a_short_trigger_pause_is_as_it_was(monkeypatch, tmp_path):
	# One triggered camera, and the trigger paused 1 s: the watch can't tell a pause from a miss, says so, and it is over
	# 2 min later. No other camera got those pulses: there is none
	rig = Rig(monkeypatch, tmp_path, names=["Camera0"], cameraTrigger="Line3").Start()
	rig.rows[0].Period(1 / 30)
	rig.Run(20)
	rig.clock.now += 1
	rig.Pause(0, 30)
	rig.Run(200)
	rig.watch.Stop()
	folder = rig.watch.folder
	with open(os.path.join(folder, "alerts.log"), encoding="utf-8") as f:
		events = [json.loads(line) for line in f]
	assert [(e["key"], e["event"]) for e in events if e["key"]] == [("Camera0/missed", "problem"), ("Camera0/missed", "resolved"),
		("cameras/unchecked", "total")]
	assert not any("other cameras got" in (e["text"] or "") or "others got" in (e["text"] or "") for e in events)
	os.makedirs(os.path.join(folder, "Camera0"))
	n = rig.grabbed[0]
	with open(os.path.join(folder, "Camera0", "metadata.csv"), "w", newline="") as f:
		csv.writer(f).writerows(dict(cameraName="Camera0", frameRate=30, writeQueueMaxSec=10.0, totalFrames=n,
			framesWritten=n, framesDropped=0).items())
	card = endsummary.Summary(folder)
	assert card == {"level": "note", "cameras": 1, "lines": [{"level": "ok", "text":
		"Camera0: every frame saved ({:,} frames)".format(n)}, {"level": "note", "text": "Camera0's rate couldn't be checked: "
		"there was no other camera on the trigger to compare it with"}]}, "no warning of the pause"
