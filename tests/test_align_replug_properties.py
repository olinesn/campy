"""
Property tests (Hypothesis) for a camera unplugged and plugged back in (campy/replug.py), through campy-align on made-up
recordings with every kind of trigger record: any time gone, across any pauses, once or twice, beside none to three cameras
that miss pulses too. The replugged camera is never refused, never passes with a frame off its pulse, and is only
unconfirmed when nothing was there to count the pulses it missed; the other cameras are as they would be without it. Run with
HYPOTHESIS_PROFILE=explore for many more (docs/development.md).

Then what the first search lacked, and a red team found faults in (1 January 2027): the computer held up beside the replug, a camera
unplugged before its first frame, and, in a recording that was killed, frames that only came late, at frame rates of which
a camera's own steps can be campy's exactly.
"""

import pathlib, shutil, tempfile

import numpy as np
import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from test_align import HOST0
from test_align_replug import replugged, triggers
from test_align_replug_breaks import closed, stall
from test_triggercheck import camera
from test_triggercheck_properties import PPM, RECORDS, blind, good, pulses_of, run, said_blind, worst, write_record


def without(root):
	# The same recording without the replugged camera's folder
	if (root / "Back").exists():
		shutil.rmtree(root / "Back")
	return run(root)


def late_or_missed(places, pulses, bouts, last):
	"""
	Whether a camera went in one of the Pico's bouts of which it lacks the first pulse, 80 minutes or more after its last frame before that.
	It missed the pulse, or those frames came a period late: another camera's frames look the same beside both, and by then its
	own clock can be half a period off.
	"""
	begins = max((int(b) for b in np.cumsum([1] + [n for n, _ in bouts or ()]) if b <= last), default=1)
	before = places[places < begins]
	return begins not in places and len(before) > 0 and pulses[begins - 1] - pulses[before[-1] - 1] > 4800


@pytest.mark.parametrize("record", RECORDS)
@given(data=st.data(), n=st.integers(0, 3), twice=st.booleans(), say=st.sampled_from([True, True, True, False]))
def test_a_replugged_camera_is_on_its_pulses_or_said(data, record, n, twice, say):
	pulses, bouts = data.draw(pulses_of(record))
	cams = [data.draw(good(pulses, record)) for _ in range(n)]
	keep, ppm, _, lag = data.draw(good(pulses, record))
	pc = data.draw(PPM)
	ends = sorted(data.draw(st.lists(st.integers(1, len(pulses) - 1), min_size=4 if twice else 2, max_size=4 if twice else 2,
		unique=True)))
	gone = [(a, b + 1) for a, b in zip(ends[::2], ends[1::2])]
	frames = [int(keep[0][a:b].sum()) for a, b in zip([0] + [b - 1 for _, b in gone], [a for a, _ in gone] + [None])]
	assume(min(frames) > 0 and sum(frames) >= 60)
	assume(all(pulses[b - 1] - pulses[a - 1] > 2 for a, b in gone)) # campy looks for it once a second, and it takes some to start

	def number(place): # the first other camera's that had this pulse
		return next((int(k[0][:place].sum()) for k, _, _, _ in cams if k[0][place - 1]), None)
	with tempfile.TemporaryDirectory() as folder:
		root = pathlib.Path(folder)
		names = ["Cam{}".format(i) for i in range(n)]
		for i, (k, its_ppm, jitter, its_lag) in enumerate(cams):
			camera(root, names[i], pulses[k[0]], ppm=its_ppm, jitter_s=jitter, lag_s=its_lag, seed=i, pc_ppm=pc)
		places = replugged(root, "Back", pulses, gone, ppm=ppm, lag_s=lag, others=number, say=say, pc_ppm=pc, had=keep[0])
		write_record(root, record, pulses, bouts, names + ["Back"], pc)
		said = run(root)
		mine = np.zeros(len(pulses), bool)
		mine[places - 1] = True
		kept = [k for k, _, _, _ in cams] + [(mine,)]
		back = said["Back"]
		assert back["trigger_check"] != "refused", back
		if back["trigger_check"] == "passed":
			assert worst(root, "Back", pulses[places - 1], pulses) < 0.5, back
		else:
			# Another camera was there to count them: with a frame of its last pulse before, and of its first after
			ends = [(places[places <= a][-1], places[places >= b][0]) for a, b in gone]
			spells = np.split(pulses[places - 1], np.searchsorted(places, [b for _, b in gone]))
			parts = [p for x, y in zip(spells, spells[1:]) for p in (x[x > x[-1] - 5], y[y < y[0] + 5])] # within 5 s of each time gone
			# One in doubt itself (with a Pico, when no camera has any bout whole) says nothing of another
			beside = all(any(k[0][a - 1] and k[0][b - 1] and said[name]["trigger_check"] == "passed" for name, (k, _, _, _) in zip(names, cams))
				for a, b in ends) and not any(late_or_missed(places, pulses, bouts, a) for a, _ in ends)
			assert not beside or min(p[-1] - p[0] for p in parts) < 1.2 or "unplugged" not in back["trigger_check_why"], back
		for i, name in enumerate(names):
			c = said[name]
			assert c["trigger_check"] == "passed" or blind(bouts, kept, i) and said_blind(c) or without(root)[name][
				"trigger_check"] == c["trigger_check"], (name, c["trigger_check_why"], c)
			assert c["trigger_check"] != "passed" or worst(root, name, pulses[cams[i][0][0]], pulses) < 0.5, (name, c)


def on_time(root, name, times, pc):
	"""Whether a camera has a second of frames that reached the computer without delay. (An ordinary camera without: another fault.)"""
	h = (np.load(root / name / "hosttimes.npy") - HOST0) / 1e9 - times * (1 + pc * 1e-6)
	return np.ptp(times[h < 0.012]) > 1.2 if (h < 0.012).any() else False


def together(root, said, places, pulses):
	"""Each camera that passed has the trigger of the others that did, for a frame of the same pulse: [(camera, camera, off by)]."""
	got = {n: triggers(root, n, p) for n, p in places.items() if said[n]["trigger_check"] == "passed" and not said[n]["start_unsure"]}
	out = []
	for a in got:
		for b in got:
			off = {got[a][p] - got[b][p] for p in got[a].keys() & got[b].keys()} if a < b else {0}
			out += [(a, b, sorted(off))] if off - {0} else []
	return out


@pytest.mark.parametrize("record", RECORDS)
@settings(suppress_health_check=[HealthCheck.filter_too_much])
@given(data=st.data(), n=st.integers(0, 3), twice=st.booleans(), say=st.booleans(), early=st.booleans())
def test_a_replug_beside_a_hold_up_of_the_computer(data, record, n, twice, say, early):
	pulses, bouts = data.draw(pulses_of(record))
	cams, early = [data.draw(good(pulses, record)) for _ in range(n)], early and n > 0
	pc = data.draw(PPM)
	# Near a bout's (or the recording's) ends, as often as anywhere: its frames beside the replug are few then
	edges = np.concatenate([[1], np.flatnonzero(np.diff(pulses) > 1) + 1, [len(pulses)]])
	place = st.integers(1, len(pulses) - 1) | st.builds(lambda e, d: int(np.clip(e + d, 1, len(pulses) - 1)), st.sampled_from(
		edges.tolist()), st.integers(-200, 200))
	ends = sorted(data.draw(st.lists(place, min_size=4 if twice else 2, max_size=4 if twice else 2, unique=True)))
	gone = [(a, b + 1) for a, b in zip(ends[::2], ends[1::2])]
	assume(all(pulses[b - 1] - pulses[a - 1] > 2 for a, b in gone))
	frames = [b - a for a, b in zip([0] + [b - 1 for _, b in gone], [a for a, _ in gone] + [len(pulses)])]
	assume(min(frames) > 0 and sum(frames[early:]) >= 60)

	def number(place): # the middle one of those of the other cameras that had this pulse (unicam.FrameNumberBack)
		known = sorted(int(k[0][:place].sum()) for k, _, _, _ in cams if k[0][place - 1])
		return known[len(known) // 2] if known else None
	first = number(gone[0][1]) if early else None
	assume(not early or first is not None and first > 1)
	with tempfile.TemporaryDirectory() as folder:
		root = pathlib.Path(folder)
		names = ["Cam{}".format(i) for i in range(n)]
		for i, (k, ppm, jitter, lag) in enumerate(cams): # (frames that take far longer than another's: a start off by one)
			camera(root, names[i], pulses[k[0]], ppm=ppm, jitter_s=jitter, lag_s=0.005 + lag / 4, seed=i, pc_ppm=pc)
		had = np.ones(len(pulses), bool)
		if early:
			had[:gone[0][1] - 1] = False
		places = replugged(root, "Back", pulses, gone, ppm=data.draw(PPM), lag_s=data.draw(st.floats(0.005, 0.008)), others=number,
			say=say, pc_ppm=pc, had=had)
		if early: # numbered as the others' of then, and carried on from there
			f = np.load(root / "Back" / "frametimes.npy")
			f[0] += first - 1
			np.save(root / "Back" / "frametimes.npy", f)
			if say:
				meta = (root / "Back" / "metadata.csv").read_text().splitlines()
				was = [eval(r.split(",", 1)[1].strip('"')) for r in meta if "cameraReconnects" in r]
				rows = [[0, first, 9.0, 0.0]] + [[a + first - 1, b + first - 1, s, o] for a, b, s, o in (was[0] if was else [])]
				(root / "Back" / "metadata.csv").write_text("\n".join([r for r in meta if "cameraReconnects" not in r] + [
					'"cameraReconnects","{}"'.format(rows)]) + "\n")
		write_record(root, record, pulses, bouts, names + ["Back"], pc)
		if say:
			closed(root, *names, "Back")
		for edge, back in gone: # held up just as it went, or as it came back
			for at in (edge, back):
				held = data.draw(st.sampled_from([0, 0, 0.3, 2.0, 4.0]) | st.floats(0.05, 20))
				before = data.draw(st.sampled_from([0.3, 2.5]) | st.floats(0, 5))
				for name in names + ["Back"] if held else ():
					stall(root, name, pulses[at - 1] - before, held)
		host = np.load(root / "Back" / "hosttimes.npy") # or its own frames were all read equally late for a while, until it went
		late = (host - HOST0) / 1e9 - pulses[places - 1] * (1 + pc * 1e-6)
		for edge, back in gone:
			behind, since = data.draw(st.sampled_from([0, 0, 2.0]) | st.floats(0.1, 3)), data.draw(st.floats(0.6, 60))
			start = max([b for _, b in gone if b <= edge] + [0])
			mine = np.flatnonzero((places <= edge) & (pulses[places - 1] > pulses[edge - 1] - since))
			before = places[(places >= start) & (places < (places[mine[0]] if len(mine) else 0)) & (late < 0.012)]
			# Nothing in the files tells when it never had frames on time since it was plugged in, or (by a period or two) long before
			if behind and len(before) and np.ptp(pulses[before - 1]) > 1.5:
				host[mine] += int(behind * 1e9)
		np.save(root / "Back" / "hosttimes.npy", np.maximum.accumulate(host))
		host = np.load(root / "Back" / "hosttimes.npy") # campy reads the last frame, sees the camera gone and opens it again, in turn
		assume(all(host[i] - host[i - 1] > 1.2e9 for i in np.flatnonzero(np.isin(places, [b for _, b in gone])) if i))
		said = run(root)
		back = said["Back"]
		if back["trigger_check"] == "passed":
			assert worst(root, "Back", pulses[places - 1], pulses) < 0.5, (gone, back)
		theirs = {name: np.flatnonzero(k[0]) + 1 for name, (k, _, _, _) in zip(names, cams) if k[0][0] and
			on_time(root, name, pulses[k[0]], pc)}
		assert not [x for x in together(root, said, dict(theirs, Back=places), pulses) if "Back" in x], (gone, said)
		alone = without(root) if n else {}
		for name in names:
			assert said[name]["trigger_check"] == "passed" or alone[name]["trigger_check"] != "passed" or bouts and said_blind(said[name]), (
				name, gone, said[name], back)


@given(data=st.data(), fps=st.sampled_from([30, 50, 60, 100, 200]), n=st.integers(0, 2), whole=st.booleans(), pauses=st.integers(0, 2))
def test_frames_that_came_late_in_a_recording_that_was_killed(data, fps, n, whole, pauses):
	# No camera was unplugged. From one frame on, one camera's (or every camera's) come later, for a while or for good
	steps = np.ones(data.draw(st.integers(10, 60)) * fps - 1)
	for i in data.draw(st.lists(st.integers(1, len(steps) - 2), min_size=pauses, max_size=pauses, unique=True)):
		steps[i] = data.draw(st.integers(2, 60 * fps))
	pulses = np.concatenate([[0], np.cumsum(steps)]) / fps
	late, lasts = data.draw(st.sampled_from([0.2, 1.5]) | st.floats(0.01, 20)), data.draw(st.sampled_from([1e9, 1e9, 1.0, 10.0]))
	everyone, near = data.draw(st.booleans()), data.draw(st.integers(1, len(pulses) - 1))
	dropped = data.draw(st.sampled_from([0, 0, 1, 2 * fps]))
	names = ["Late"] + ["Cam{}".format(i) for i in range(n)]
	places = {}
	with tempfile.TemporaryDirectory() as folder:
		root = pathlib.Path(folder)
		for i, name in enumerate(names):
			camera(root, name, pulses, ppm=data.draw(st.sampled_from([0.0, 8.0, -20.0])), jitter_s=1e-6, seed=i, fps=fps, pc_ppm=30.0)
			t, h = np.load(root / name / "frametimes.npy"), np.load(root / name / "hosttimes.npy")
			if whole:
				t[1] = np.round(t[1], 6)
			exact = np.flatnonzero(np.abs(np.diff(t[1]) * fps - 1) < 1e-6) + 1
			if name == "Late":
				row = int(exact[np.argmin(np.abs(exact - near))]) if len(exact) else near # where it looks most like campy's own step
			if name == "Late" or everyone:
				since = HOST0 + int(pulses[row] * 1e9)
				h = np.where((h >= since) & (h < since + int(lasts * 1e9)), h + int(late * 1e9), h)
				h = np.maximum.accumulate(h)
			keep = np.ones(len(pulses), bool)
			if name == "Late":
				keep[max(1, row - dropped):row] = False
			places[name] = np.flatnonzero(keep) + 1
			np.save(root / name / "frametimes.npy", t[:, keep])
			np.save(root / name / "hosttimes.npy", h[keep])
		said = run(root)
		for name, p in places.items():
			if said[name]["trigger_check"] == "passed":
				assert worst(root, name, pulses[p - 1], pulses) < 0.5, (name, row, late, said[name])
		assert not together(root, said, places, pulses), (row, late, said)
