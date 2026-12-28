"""Property tests (Hypothesis) for a camera slower than the trigger: what slower means and which rate is the trigger's
(livehealth.Slower, TriggerRate), which cameras campy-align takes off the trigger's timeline (align.OffTrigger), and whom
campy-acquire's recording watch blames (watch.Watch, with frametimes.TriggerGaps counting each camera's pulses as it does
in a recording). Cameras and trigger are made up here, on simulated time, so whose fault it was is known: run with
HYPOTHESIS_PROFILE=explore for many more random recordings (docs/development.md)."""

import bisect
import pathlib
import tempfile
from fractions import Fraction

import numpy as np
import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from campy import align, endsummary, frametimes, livehealth, watch

from test_watch import Rig

FRAME_RATES = st.sampled_from([20.0, 25.0, 30.0, 40.0, 60.0])
# A camera's share of the trigger's rate. The round ones are real pairs of rates (40 of 60 frames a second, 24 of 60, 20 of 50)
SLOW = st.sampled_from([2 / 3, 0.4, 0.5, 0.45, 0.677, 0.75, 0.9]) | st.floats(0.3, 0.9)


# ------------------------------------------------------------------ what is slower, and than what

@given(than=st.floats(0.2, 500), by=st.sampled_from(["share", "frames"]), off=st.floats(1e-6, 1) | st.floats(-1, -1e-6))
def test_slower_is_by_3_percent_and_half_a_frame_a_second(than, by, off):
	# Rates near each of the two limits, against exact arithmetic
	fps = than * 0.97 * (1 + off / 100) if by == "share" else than - 0.5 + off / 10
	a, b = Fraction(fps), Fraction(than)
	assert livehealth.Slower(fps, than) == (100 * a < 97 * b and b - a > Fraction(1, 2))


@given(data=st.data(), trigger=st.floats(10, 200), n=st.integers(1, 6))
def test_the_triggers_rate_is_found_beside_slow_dead_and_too_fast_cameras(data, trigger, n):
	on = [trigger * (1 + data.draw(st.floats(-2e-4, 2e-4))) for _ in range(n)]
	slow = data.draw(st.lists(st.floats(0.1, 0.9).map(lambda f: f * (trigger - 1)), max_size=4))
	# frameRate is the trigger's, or, with two cameras on the trigger to say so, set lower than it runs
	rate = trigger if n == 1 else trigger * data.draw(st.floats(0.3, 1))
	fast = data.draw(st.lists(st.floats(1.1, 4).map(lambda f: f * (trigger + 1)), max_size=1)) # one that free-runs, alone
	dead = data.draw(st.lists(st.sampled_from([0, 0.0, None]), max_size=2))
	rates = data.draw(st.permutations(on + slow + fast + dead))
	assert livehealth.TriggerRate(rates, rate) == max(on)


# ------------------------------------------------------------------ made-up recordings

def Pulses(rate, seconds, pauses):
	# The trigger's pulses (s). pauses: {seconds of running before it: (pulses that don't come, share of a period more)}
	period, t, ran, out, left = 1 / rate, 0.5, 0.0, [], sorted(pauses.items())
	while ran < seconds:
		out.append(t)
		step = 1.0
		if left and ran >= left[0][0]:
			m, more = left.pop(0)[1]
			step += m + more
		t += step * period
		ran += period
	return out


def Frames(pulses, own):
	# A triggered camera that needs own(t) seconds from one frame to the next: each frame is of the first pulse it is
	# ready for, or, when one came while it wasn't, as soon as it is (a camera held by its USB limit does this)
	out, i = [pulses[0]], 0
	while True:
		i = bisect.bisect_right(pulses, out[-1] + 1e-9)
		if i == len(pulses):
			return out
		out.append(max(pulses[i], out[-1] + own(out[-1])))


def Stamps(data, times, jitters=(0.0, 1e-6, 1e-5)):
	# The camera's own timestamps: its clock a little off the others', and unsteady by about 10 us, as a FLIR camera's are
	jitter = data.draw(st.sampled_from(jitters))
	rng = np.random.default_rng(data.draw(st.integers(0, 2 ** 16)))
	t = np.asarray(times) * (1 + data.draw(st.floats(-1e-4, 1e-4))) + rng.uniform(-jitter, jitter, len(times))
	return t - t[0]


# ------------------------------------------------------------------ campy-align

@given(data=st.data(), rate=FRAME_RATES, seconds=st.floats(8, 60), n=st.integers(1, 4))
def test_campy_align_takes_off_just_the_cameras_at_a_rate_of_their_own(data, rate, seconds, n):
	pauses = {data.draw(st.floats(1, seconds)): (data.draw(st.integers(1, 200)), data.draw(st.floats(0, 0.99)))
		for _ in range(data.draw(st.integers(0, 4)))}
	pulses = Pulses(rate, seconds, pauses)
	cams, off = [], []

	def Camera(name, times):
		frame = np.arange(1, len(times) + 1)
		keep = np.ones(len(times), bool)
		for _ in range(data.draw(st.integers(0, 2))): # frames campy dropped: their numbers are missing
			keep[data.draw(st.integers(1, len(times) - 1))] = False
		cams.append(dict(name=name, ratcam=False, triggered=True, warnings=[], meta={"frameRate": rate}, frame=frame[keep],
			t=Stamps(data, times, (0.0, 1e-6, 1e-5, 0.02 / rate))[keep]))

	for i in range(n): # on the trigger, some of its pulses missed, and started up to 50 pulses late
		mine = pulses[data.draw(st.integers(0, 50)):]
		for _ in range(data.draw(st.integers(0, 3))):
			at = data.draw(st.integers(1, len(mine) - 2))
			del mine[at:min(at + data.draw(st.integers(1, 10)), len(mine) - 1)]
		Camera("on{}".format(i), mine)
	for i in range(data.draw(st.integers(0, 2))):
		share = data.draw(SLOW)
		assume(all(abs(k * share - 1) > 0.03 for k in (2, 3))) # every 2nd or 3rd pulse: on the trigger, as it says
		Camera("slow{}".format(i), Frames(pulses, lambda t: 1 / (share * rate)))
		off.append(cams[-1]["name"])
	if data.draw(st.booleans()): # one that free-runs, faster than the trigger
		share = data.draw(st.sampled_from([4 / 3, 1.5, 1.25, 2, 2.5]) | st.floats(1.05, 3))
		Camera("fast", np.arange(pulses[0], pulses[-1], 1 / (share * rate)))
		off.append("fast")
	for c in cams:
		c["usable"] = align.CountTriggers(c, 1 / rate)
	if data.draw(st.booleans()): # a RatCam on the same trigger, up to a tenth of its pulses electrical noise
		noise = data.draw(st.lists(st.floats(pulses[0], pulses[-1]), max_size=len(pulses) // 10))
		p = np.sort(np.concatenate([pulses, noise]))
		cams.append(dict(name="eye", ratcam=True, triggered=False, warnings=[], pulse=np.arange(len(p)), pulse_t=p))
		cams[-1]["usable"] = align.CountPulses(cams[-1], 1 / rate)
	align.OffTrigger([c for c in cams if c["usable"]], 1 / rate)
	assert sorted(c["name"] for c in cams if "frames_per_s" in c) == sorted(off)
	assert not any(c["usable"] for c in cams if c["name"] in off)


@given(data=st.data(), rate=FRAME_RATES, seconds=st.floats(60, 300), n=st.integers(1, 3), m=st.integers(1, 3))
def test_campy_align_takes_off_just_the_cameras_slow_for_a_while(data, rate, seconds, n, m):
	# However mild and however short beside the recording, one camera or several, at once or not: off when its count puts a
	# frame a pulse or more from where it was, and only then (at some rates the count stays right). And the cameras on the
	# trigger stay, with timestamps up to 35 % of a period off
	pauses = {data.draw(st.floats(1, seconds)): (data.draw(st.integers(1, 200)), data.draw(st.floats(0, 0.99)))
		for _ in range(data.draw(st.integers(0, 4)))}
	pulses, cams, slow = Pulses(rate, seconds, pauses), [], []

	def Camera(name, times, jitters):
		cams.append(dict(name=name, ratcam=False, triggered=True, warnings=[], meta={"frameRate": rate}, frame=np.arange(1,
			len(times) + 1), t=np.sort(Stamps(data, times, [j / rate for j in jitters]))))

	for i in range(n):
		Camera("on{}".format(i), pulses[data.draw(st.integers(0, 50)):], (0.0, 6e-4, 0.05, 0.1) if i == 0 else
			(0.0, 6e-4, 0.05, 0.1, 0.2, 0.35))
	for i in range(m):
		share = data.draw(st.sampled_from([0.95, 0.975, 2 / 3, 0.677, 0.9]) | st.floats(0.52, 0.985))
		length = max(data.draw(st.floats(0.5, 30)), 3 / (rate * (1 - share))) # three pulses lost, or more
		start = data.draw(st.floats(1, max(1, seconds - length - 3)))
		slow.append(Frames(pulses, lambda t: 1 / (share * rate) if start <= t < start + length else 0.0))
		Camera("slow{}".format(i), slow[-1], (0.0, 6e-4, 0.02))
	for c in cams:
		c["usable"] = align.CountTriggers(c, 1 / rate)
	align.OffTrigger(cams, 1 / rate)
	assert all(c["usable"] for c in cams[:n])
	count = np.concatenate([[0], np.cumsum(np.rint(np.diff(pulses) * rate))]) # each pulse's number, through the pauses
	for times, c in zip(slow, cams[n:]):
		wrong = np.abs(c["k"] - np.interp(times, pulses, count)).max()
		assert not (c["usable"] and wrong > 1.2) and (c["usable"] or wrong > 0.4), (wrong, c["warnings"])


# ------------------------------------------------------------------ the recording watch

class Recording:
	"""
	A recording of made-up cameras, watched: cameras is [(own(t): seconds from frame to frame, or None: as fast as the
	trigger; {seconds of running: pulses it misses then})], untriggered [frames a second] beside them.
	"""

	def __init__(self, data, rate, seconds, pauses, cameras, untriggered=()):
		n, period = len(cameras), 1 / rate
		names = ["Camera{}".format(c) for c in range(n + len(untriggered))]
		cams = [dict(cameraName=name, cameraMake="flir", cameraTrigger="Line3" if c < n else "None") for c, name in
			enumerate(names)]
		pulses = Pulses(rate, seconds, pauses)
		self.missed = [0] * n # each camera's missed pulses, pauses aside
		events = []
		for c, (own, misses) in enumerate(cameras):
			mine = list(pulses)
			for at, k in sorted(misses.items(), reverse=True):
				i = min(int(at * rate), len(mine) - 2 - k)
				if i > 0 and mine[i + k] - mine[i - 1] < (k + 1.5) * period: # not across a pause
					del mine[i:i + k]
					self.missed[c] += k
			times = Frames(mine, own) if own else mine
			late = data.draw(st.floats(0.001, 0.02))
			events += [(t + late, c, s) for t, s in zip(times, Stamps(data, times))]
		for c, fps in enumerate(untriggered, n):
			events += [(t, c, None) for t in np.arange(0.5, pulses[-1], 1 / fps)]
		events.sort(key=lambda e: e[:2])
		gaps = [frametimes.TriggerGaps() for _ in names]
		check = data.draw(st.floats(0.1, 2))
		with tempfile.TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
			rig = Rig(patch, pathlib.Path(folder), names=names, cams=cams, cameraTrigger="Line3", frameRate=rate).Start()
			start = rig.clock.now
			for t, c, stamp in events:
				while t > check:
					rig.clock.now = start + check
					rig.watch.Check()
					check += watch.EVERY_S
				rig.clock.now = start + t
				rig.Frame(c)
				if stamp is not None: # as unicam.GrabFrames
					new = gaps[c].Add(float(stamp), rig.grabbed[c])
					rig.rows[c].Period(gaps[c].period)
					if new:
						rig.rows[c].Missed(gaps[c].missed, gaps[c].frame)
			rig.watch.Stop()
			self.end = rig.Sent()[-1]
			alerts, self.totals = endsummary.Alerts(rig.watch.folder)
			lines = endsummary.AlertLines(rig.watch.folder)
			self.card = "ok" if not lines else lines[0][0]
			with open(pathlib.Path(rig.watch.folder) / "alerts.log", encoding="utf-8") as f:
				log = f.read()
		self.watch, self.gaps = rig.watch, gaps
		self.slow = {name for name in names if '"{}/slow"'.format(name) in log or name in self.totals.get("slow", "")}
		self.alone = {name for name in names if '"{}/missed"'.format(name) in log}


def Pauses(data, seconds, every=1):
	# Pauses of the trigger at some of the recording's slots, 6 s of running apart: 2 pulses to 20 s. A pause that ends
	# near half a period is left out: two cameras can then count it one pulse apart, as before this rule existed
	return {6 * i + data.draw(st.floats(0, 1)): (data.draw(st.integers(2, 60) | st.integers(60, 600)),
		data.draw(st.floats(0, 0.3))) for i in range(1, int(seconds // 6), every) if data.draw(st.booleans())}


@given(data=st.data(), rate=FRAME_RATES, seconds=st.floats(4, 45), n=st.integers(2, 3), share=st.none() | SLOW)
def test_the_watch_blames_only_the_camera_at_fault(data, rate, seconds, n, share):
	# Cameras on the trigger, each missing pulses now and then, maybe one slow from the start, maybe one free-running
	pauses = Pauses(data, seconds, every=2)
	cameras = [(None, {6 * i + data.draw(st.floats(0, 1)): data.draw(st.integers(1, 5))}
		if data.draw(st.booleans()) and seconds > 6 * i + 3 else {}) for i in (2, 4, 6)[:n]]
	at = data.draw(st.integers(0, n))
	if share:
		cameras.insert(at, (lambda t: 1 / (share * rate), {}))
	r = Recording(data, rate, seconds, pauses, cameras, data.draw(st.lists(st.floats(5, 90), max_size=1)))
	slow = {"Camera{}".format(at)} if share and r.watch.counters.Row(at)["periodNs"] else set()
	assert r.slow == slow # one too short to know the camera's own period is in no alert
	missed = {"Camera{}".format(c): k for c, k in enumerate(r.missed) if k}
	assert r.alone == set(missed) and {name: k for name, k in ((r.watch.names[c], k) for c, k in
		r.watch.missedAlone.items()) if k} == missed
	assert sum(k for k, _ in r.watch.pauses) == sum(m for m, _ in pauses.values())
	assert ("missed" in r.totals) == bool(missed) and (r.card != "ok") == bool(missed or slow or pauses and
		"trigger/paused" in r.watch.problems)
	assert (r.end.startswith(":information_source:")) == (not (missed or slow or pauses))
	if slow:
		said, of = r.watch.SlowAtTheEnd([r.watch.counters.Row(c) for c in range(len(r.watch.names))])[at][:2]
		assert said / of == pytest.approx(share, rel=0.08) and of == pytest.approx(rate, rel=0.05)


@given(data=st.data(), rate=FRAME_RATES, seconds=st.floats(10, 40), n=st.integers(2, 4))
def test_every_pulse_without_a_frame_is_counted_once(data, rate, seconds, n):
	# Missed pulses and pauses at any time, together or not: a camera's are the pauses' and its own, none twice, none lost
	when = st.floats(0.1, seconds)
	pauses = data.draw(st.dictionaries(when, st.tuples(st.integers(1, 100), st.floats(0, 0.3)), max_size=4))
	cameras = [(None, data.draw(st.dictionaries(when, st.integers(1, 10), max_size=5))) for _ in range(n)]
	r = Recording(data, rate, seconds, pauses, cameras)
	assert not r.slow
	for c in range(n):
		assert sum(k for k, _ in r.watch.pauses) + r.watch.missedAlone[c] == r.gaps[c].missed


@given(data=st.data(), rate=FRAME_RATES, share=SLOW, start=st.floats(8, 20), how=st.sampled_from(["short", "long", "twice"]))
def test_a_camera_slow_for_a_while_is_named_and_a_short_stall_is_not(data, rate, share, start, how):
	length = data.draw(st.floats(0.5, 8) if how == "short" else st.floats(34, 45))
	spells = [(start, start + length)] + ([(start + length + 20, start + 2 * length + 20)] if how == "twice" else [])
	own = lambda t: 1 / (share * rate) if any(a <= t < b for a, b in spells) else 0.0
	at = data.draw(st.integers(0, 2))
	cameras = [(None, {}), (None, {})]
	cameras.insert(at, (own, {}))
	r = Recording(data, rate, spells[-1][1] + data.draw(st.floats(8, 20)), {}, cameras)
	assert r.slow == ({"Camera{}".format(at)} if how != "short" else set())
	assert not r.alone - {"Camera{}".format(at)}
	if how != "short":
		seconds = r.watch.slow[at][0] # how long, over every time it was slow
		assert seconds == pytest.approx(length * len(spells), abs=8 * len(spells))


@given(data=st.data(), rate=FRAME_RATES, share=SLOW, start=st.floats(8, 20), n=st.integers(2, 3))
def test_pauses_beside_a_camera_that_turns_slow_blame_no_other(data, rate, share, start, n):
	# Slow from some seconds in to the end: it misses pulses all the time, before and after each pause (or, near the
	# trigger's rate, none), and the cameras that keep up are not to blame for any of it
	pauses = {6 * i + data.draw(st.floats(0, 1)): (data.draw(st.integers(2, int(5 * rate))), data.draw(st.floats(0, 0.3)))
		for i in range(1, 11) if data.draw(st.integers(0, 3)) == 0}
	at = data.draw(st.integers(0, n))
	cameras = [(None, {}) for _ in range(n)]
	cameras.insert(at, (lambda t: 1 / (share * rate) if t >= start else 0.0, {}))
	r = Recording(data, rate, 66, pauses, cameras)
	assert r.slow == {"Camera{}".format(at)}
	assert not r.alone - r.slow and not [c for c, k in r.watch.missedAlone.items() if k and c != at]
	assert sum(k for k, _ in r.watch.pauses) == sum(m for m, _ in pauses.values())


# ------------------------------------------------------------------ what the properties found

class Drawn:
	# data, for a Recording whose cameras' clocks are true and steady, checked every 2 s from 0.5 s on
	def draw(self, strategy):
		return {"late": 0.015, "check": 0.5}.get(self.kind(repr(strategy)), 0.0 if "floats" in repr(strategy) else 0)

	def kind(self, name):
		return "late" if "0.02)" in name else "check" if "0.1" in name else None


@pytest.mark.parametrize("rate, fps", [(60, 40), (60, 24), (50, 20), (60, 120)])
def test_fuzz_1_a_camera_half_way_between_two_pulses_is_not_aligned(rate, fps):
	# 10 us, the steps of a FLIR camera's timestamps, is enough: each step of 1.5 pulses is rounded to 1 or to 2 at random,
	# and the count comes out right
	pulses = np.arange(0, 60, 1 / rate)
	own = np.arange(0, 60, 1 / fps) + np.random.default_rng(0).uniform(-5e-6, 5e-6, 60 * fps)
	cams = [dict(name=name, ratcam=False, triggered=True, usable=True, warnings=[], frame=np.arange(1, len(t) + 1), t=t - t[0])
		for name, t in (("on", pulses), ("own", own))]
	for c in cams:
		align.CountTriggers(c, 1 / rate)
	align.OffTrigger(cams, 1 / rate)
	assert [c["usable"] for c in cams] == [True, False]


def test_fuzz_2_a_short_pause_is_not_in_the_rates_said_of_a_slow_camera():
	# The trigger ran at 20, paused for 1 s: said as "12.9 frames/s, not 18.8"
	r = Recording(Drawn(), 20.0, 30.0, {6.0: (20, 0.0)}, [(lambda t: 0.075, {}), (None, {}), (None, {})])
	seconds, frames, trigger = r.watch.slow[0]
	assert trigger / seconds == pytest.approx(20, rel=0.03) and frames / seconds == pytest.approx(13.3, rel=0.03)


@pytest.mark.parametrize("pulses, at", [(2, 20.0), (40, 20.0), (120, 20.0), (40, 10.6), (120, 10.6)])
def test_fuzz_3_a_pause_just_after_a_camera_turns_slow_blames_no_other(pulses, at):
	# Slow from 10 s in (27 of 40 frames a second: steps of under 1.5 pulses, so none counts as missed), the trigger paused
	# at 20 s, before the camera is said to be slow: it counts one pulse less, said as missed by each of the others
	# (or at 10.6 s, before any check has seen it slow)
	r = Recording(Drawn(), 40.0, 66, {at: (pulses, 0.1)}, [(lambda t: 1 / 27.1 if t >= 10 else 0.0, {}), (None, {}), (None, {})])
	assert r.slow == {"Camera0"} and not r.alone - r.slow and [k for k, _ in r.watch.pauses] == [pulses]


def test_pulses_three_cameras_missed_together_while_a_fourth_got_them_are_no_pause():
	# Camera0 missed some a moment before, so it looks slow just then; but it had frames while the others had none
	r = Recording(Drawn(), 30.0, 20, {}, [(None, {6.0: 7}), (None, {8.4: 7}), (None, {8.4: 7}), (None, {8.4: 7})])
	assert r.watch.pauses == [] and r.watch.missedAlone == {0: 7, 1: 7, 2: 7, 3: 7}
	assert r.alone == {"Camera0", "Camera1", "Camera2", "Camera3"} and not r.slow


def test_a_pause_while_another_camera_has_just_missed_pulses_is_the_triggers():
	# One camera missed 10 pulses, said at the check at 20 s of running, just as the two others are missing 4, not counted
	# yet; then the trigger pauses for 9: a pause of 9, and each camera's own
	r = Recording(Drawn(), 30.0, 32, {20.5: (9, 0.0)}, [(None, {19.87: 4}), (None, {17.2: 10}), (None, {19.87: 4})])
	assert [k for k, _ in r.watch.pauses] == [9] and r.watch.missedAlone == {0: 4, 1: 10, 2: 4} and not r.slow
