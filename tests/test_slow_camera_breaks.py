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

from campy import endsummary, frametimes, status, watch

from test_endsummary import alert, closed, recording, texts
from test_watch import Rig, alerts, paced, slow_rig

# ------------------------------------------------------------------ the recording watch


def record(rig, stamps):
	# Each camera's frames at these times, counted as its camera process does (unicam.GrabFrames: TriggerGaps, then
	# Period, then Missed), with the watch checking every EVERY_S of simulated time
	gaps = [frametimes.TriggerGaps() for _ in stamps]
	events = sorted((t, c) for c, times in enumerate(stamps) for t in times)
	start = rig.clock.now
	check = watch.EVERY_S
	for t, c in events:
		while t > check:
			rig.clock.now = start + check
			rig.watch.Check()
			check += watch.EVERY_S
		rig.clock.now = start + t
		rig.Frame(c)
		new = gaps[c].Add(t, rig.grabbed[c])
		rig.rows[c].Period(gaps[c].period)
		if new:
			rig.rows[c].Missed(gaps[c].missed, gaps[c].frame)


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
		cache.Get(folder)
	later = [cache.Get(folder) for _ in range(3)][-1] # nothing holds it any more
	assert endsummary.Summary(folder)["level"] == "warn" # what the folder says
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
	assert [(e["key"], e["event"]) for e in events if e["key"]] == [("Camera0/missed", "problem"), ("Camera0/missed", "resolved")]
	assert not any("other cameras got" in (e["text"] or "") or "others got" in (e["text"] or "") for e in events)
	os.makedirs(os.path.join(folder, "Camera0"))
	n = rig.grabbed[0]
	with open(os.path.join(folder, "Camera0", "metadata.csv"), "w", newline="") as f:
		csv.writer(f).writerows(dict(cameraName="Camera0", frameRate=30, writeQueueMaxSec=10.0, totalFrames=n,
			framesWritten=n, framesDropped=0).items())
	card = endsummary.Summary(folder)
	assert card == {"level": "ok", "cameras": 1, "lines": [{"level": "ok", "text":
		"Camera0: every frame saved ({:,} frames)".format(n)}]}, "every other recording's card is as it was"
