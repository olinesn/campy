"""
What a second red team broke in campy-align's placing of a camera that was unplugged and plugged back in (campy/replug.py,
olinesn/campy#855), on 1 January 2027: each fault kept as the test that proved it. In all of them a camera passed on frames that had reached the computer
late, or on campy's own frame numbers. Now a frame is placed only by frames near it that came on time (triggercheck.OnTime),
and in a recording that was killed, the other cameras have to say that one was gone.
"""

import csv

import numpy as np
import pytest

import test_triggercheck as made
from campy import triggercheck
from test_align import HOST0, ratcam, write_meta
from test_align_replug import PC_PPM, US, first_of, plan, record, replugged, timeline, triggers
from test_align_replug_breaks import checks, closed, off, run, stall


def right_or_said(root, cams, places, true, back="CamB"):
	"""The other cameras passed with every frame on its pulse; this one too, or it is unconfirmed."""
	got = {c: off(root, c, p, true) for c, p in places.items() if cams[c]["aligned"]}
	assert all(cams[c]["trigger_check"] == "passed" and got[c] == [0] for c in places if c != back), (got, checks(cams))
	assert cams[back]["trigger_check"] == "unconfirmed" or got.get(back) == [0], (got, checks(cams), cams[back].get("unplugged"))


@pytest.mark.parametrize("good", [("CamA",), ("CamA", "CamC")], ids=["two cameras", "three cameras"])
@pytest.mark.parametrize("when", ["unplugged 2 s into a bout", "back 2 s before a bout's end"])
def test_a_bout_of_the_picos_whose_frames_beside_the_replug_were_all_read_late(tmp_path, monkeypatch, when, good):
	# The computer held up for 3 s: on-time frames of the next bout placed the replug, but late ones this bout, 20 triggers off
	monkeypatch.setattr(made, "FPS", 30)
	bouts = plan(1)
	pulses = record(tmp_path, "pico", bouts, (*good, "CamB"))
	places = {c: np.arange(1, len(pulses) + 1) for c in good}
	for i, c in enumerate(good):
		made.camera(tmp_path, c, pulses, ppm=20 - 15 * i, seed=i, fps=30, pc_ppm=PC_PPM)
	f = lambda i: first_of(bouts, i)
	if when.startswith("unplugged"):
		gone, held = (f(3) + 59, f(4) + 90), pulses[f(3) - 1] - 0.3 # its last 60 frames, from the bout's first
	else:
		gone, held = (f(3) + 90, f(5) - 60), pulses[f(5) - 61] - 0.3 # its first 60 frames back, to the bout's last
	places["CamB"] = replugged(tmp_path, "CamB", pulses, [gone], fps=30)
	closed(tmp_path, *places)
	for c in places:
		stall(tmp_path, c, held, 3.0)
	right_or_said(tmp_path, run(tmp_path), places, {i: int(k) + 1 for i, k in enumerate(np.rint(pulses * 30), 1)})


@pytest.mark.parametrize("kind", ["ratcam", "external", "arduino"])
@pytest.mark.parametrize("left_s", [1.5, 2.0])
def test_how_fast_its_clock_runs_is_not_taken_from_late_frames(tmp_path, kind, left_s):
	# 10 s of pulses every 5 minutes, unplugged 1.5 or 2 s into one, those frames all read late. Its clock's rate came out
	# 0.1 % off, and the time it was gone 0.7 s short, "sure": 42 triggers
	pulses = record(tmp_path, kind, [(600, 5.0 + i * 18000 * US) for i in range(8)], ("CamA", "CamB", "CamC"))
	places = {c: np.arange(1, len(pulses) + 1) for c in ("CamA", "CamC")}
	for i, c in enumerate(places):
		made.camera(tmp_path, c, pulses, ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM)
	gone = 1800 + int(left_s * 60), 3180
	places["CamB"] = replugged(tmp_path, "CamB", pulses, [gone])
	closed(tmp_path, *places)
	for c in places:
		stall(tmp_path, c, pulses[1800] - 0.3, left_s + 1)
	cams, true = run(tmp_path), timeline(pulses)
	right_or_said(tmp_path, cams, places, true)
	(was,) = cams["CamB"]["unplugged"]
	assert was["placed_by"] is None or was["triggers_between"] == true[gone[1]] - true[gone[0]] - 1, was


@pytest.mark.parametrize("fps", [50, 80, 100, 200])
@pytest.mark.parametrize("late_s", [0.2, 1.5])
@pytest.mark.parametrize("good", [(), ("CamA",), ("CamA", "CamC")], ids=["alone", "two cameras", "three cameras"])
def test_late_frames_are_not_taken_for_a_replug_when_a_cameras_own_steps_are_campys(tmp_path, fps, late_s, good):
	# A recording that was killed, in which no camera was unplugged, with timestamps in whole us: at these rates, four in ten of a good
	# camera's own steps are 1/frameRate exactly, campy's sign of a replug. From one frame on, CamB's come later: 20 triggers off
	pulses = np.arange(100 * fps) / fps
	everyone = np.arange(1, len(pulses) + 1)
	for i, c in enumerate((*good, "CamB")):
		made.camera(tmp_path, c, pulses, ppm=8 - 6 * i, seed=i, fps=fps, pc_ppm=PC_PPM, jitter_s=1e-6)
		t = np.load(tmp_path / c / "frametimes.npy")
		t[1] = np.round(t[1], 6)
		np.save(tmp_path / c / "frametimes.npy", t)
	row = int(np.flatnonzero(np.abs(np.diff(t[1]) * fps - 1) < 1e-6)[3000 * fps // 200]) + 1 # a step that is campy's
	path = tmp_path / "CamB" / "hosttimes.npy"
	h = np.load(path)
	h[row:] += int(late_s * 1e9)
	np.save(path, h)
	cams = run(tmp_path)
	if good or late_s < 1: # alone, nothing tells a second and more of it from a replug
		assert "unplugged" not in cams["CamB"], (row, checks(cams), cams["CamB"]["unplugged"])
	assert cams["CamB"]["trigger_check"] == "unconfirmed" or off(tmp_path, "CamB", everyone, timeline(pulses)) == [0], checks(cams)
	assert all(cams[c]["trigger_check"] == "unconfirmed" or off(tmp_path, c, everyone, timeline(pulses)) == [0] for c in good), checks(cams)


@pytest.mark.parametrize("kind", ["external", "arduino"])
@pytest.mark.parametrize("minutes", [5, 10])
@pytest.mark.parametrize("pc_ppm", [30.0, -30.0])
@pytest.mark.parametrize("held", [0, 4.0])
def test_unplugged_before_its_first_frame_in_a_recording_that_was_killed(tmp_path, kind, minutes, pc_ppm, held):
	# No cameraReconnects to say so, and its frame number times the period put it 1 or 2 triggers off: placed by the others' frames
	n, first = 15 * 3600, minutes * 3600
	pulses = np.arange(n) * US
	if kind == "arduino":
		made.arduino_record(tmp_path, pulses, ("CamA", "CamB", "CamC"))
	places = {c: np.arange(1, n + 1) for c in ("CamA", "CamC")}
	for i, c in enumerate(places):
		made.camera(tmp_path, c, pulses, ppm=-pc_ppm + 5 * i, seed=i, pc_ppm=pc_ppm)
	made.camera(tmp_path, "CamB", pulses[first - 1:], ppm=-pc_ppm, seed=5, pc_ppm=pc_ppm, first=first) # numbered as the others' of then
	places["CamB"] = np.arange(first, n + 1)
	for c in places if held else ():
		stall(tmp_path, c, pulses[first - 1] - 0.3, held)
	cams = run(tmp_path)
	right_or_said(tmp_path, cams, places, timeline(pulses))
	assert cams["CamB"]["trigger_check"] == "passed", checks(cams)


def test_first_frames_that_campy_dropped_in_every_camera_leave_them_where_they_were(tmp_path):
	# The same file names as above, and no replug: each camera's first saved frame has a number of its own
	pulses = np.arange(18000) * US
	made.arduino_record(tmp_path, pulses, ("CamA", "CamB", "CamC"))
	places = {c: np.arange(first, 18001) for c, first in (("CamA", 31), ("CamB", 55), ("CamC", 31))}
	for i, (c, p) in enumerate(places.items()):
		made.camera(tmp_path, c, pulses[p - 1], ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM, first=int(p[0]))
	cams = run(tmp_path)
	assert {c[0] for c in checks(cams).values()} == {"passed"} and not any(c["start_unsure"] for c in cams.values()), checks(cams)
	assert {c: off(tmp_path, c, p, timeline(pulses)) for c, p in places.items()} == dict.fromkeys(places, [0])


# ------------------------------------------------------------------ a good camera doubted for nothing

@pytest.mark.parametrize("away_s,rate,n", [(15, 59.94, 18000), (8, 59.88, 18000), (480, 60.0, 54000)],
	ids=["0.1 % slow", "0.2 % slow", "free-running at 60 beside a board's 60.0024"])
def test_a_camera_its_own_clock_rules_out_has_no_vote(tmp_path, away_s, rate, n):
	# CamC runs at a rate of its own, and its count is one short by the time CamB is back: one against one
	pulses = record(tmp_path, "external", [(n, 0.0)], ())
	made.camera(tmp_path, "CamA", pulses, seed=1, pc_ppm=PC_PPM)
	made.camera(tmp_path, "CamC", np.arange(0.003, pulses[-1], 1 / rate), seed=2, pc_ppm=PC_PPM)
	places = replugged(tmp_path, "CamB", pulses, [(6000, 6000 + away_s * 60)])
	closed(tmp_path, "CamA", "CamB", "CamC")
	cams = run(tmp_path)
	assert cams["CamA"]["trigger_check"] == cams["CamB"]["trigger_check"] == "passed", checks(cams)
	assert off(tmp_path, "CamB", places, timeline(pulses)) == [0]


@pytest.mark.parametrize("fps", [1, 2, 5])
def test_a_camera_back_after_a_minute_at_a_few_frames_a_second(tmp_path, fps):
	# No half second has two frames then
	pulses = np.arange(600 * fps) / fps
	places = {c: np.arange(1, len(pulses) + 1) for c in ("CamA", "CamC")}
	for i, c in enumerate(places):
		made.camera(tmp_path, c, pulses, ppm=20 - 15 * i, seed=i, fps=fps, pc_ppm=PC_PPM)
	places["CamB"] = replugged(tmp_path, "CamB", pulses, [(240 * fps, 300 * fps)], fps=fps)
	closed(tmp_path, *places)
	cams = run(tmp_path)
	right_or_said(tmp_path, cams, places, timeline(pulses))
	assert cams["CamB"]["trigger_check"] == "passed", (checks(cams), cams["CamB"]["unplugged"])


# ------------------------------------------------------------------ a backlog that lasts

# A camera thread slower than its camera for a minute: Spinnaker's buffers fill (bufferSize, 100), and from then on every frame is
# read about as late as the last, the rest lost on the camera (campy/cameras/flir.py, above CAMERA_COUNTERS). Then the camera is
# unplugged, and is back half a minute before the recording ends. Two half seconds of equally late frames are taken for frames
# on time, so campy-align puts every frame after the replug some 120 triggers early.

GONE, BACK, END = 18000, 18900, 20700 # places in the pulses: 5 min in, 15 s, 30 s


def backlog(root, name, places, since_s, service_s, buffers):
	"""From since_s until it is unplugged, campy takes service_s for each frame: read late, and lost when no buffer is free. Its places left."""
	rng = np.random.default_rng(3)
	f, h = np.load(root / name / "frametimes.npy"), np.load(root / name / "hosttimes.npy")
	keep, waiting, free, back = np.zeros(len(h), bool), [], 0, int(np.searchsorted(places, BACK))
	for i, came in enumerate(h.tolist()):
		waiting = [read for read in waiting if read > came]
		if len(waiting) >= buffers:
			continue
		h[i], keep[i] = max(came, free), True
		busy = since_s <= (came - HOST0) / 1e9 and i < back
		free = int(h[i] + (service_s + rng.exponential(5e-4) if busy else 2e-4) * 1e9)
		waiting.append(int(h[i]))
	# campy numbers the frames it reads, and the first one back as the other cameras' of then; its step there is the numbers apart
	last = int(np.flatnonzero(keep[:back])[-1])
	f[0, :back] = np.cumsum(keep[:back])
	f[1, back:] += f[1, last] + (f[0, back] - f[0, last]) / 60 - f[1, back]
	assert h[back] - h[last] > 1.2e9 # campy read its last frame, saw that it was gone, and opened it again
	meta = [row for row in (root / name / "metadata.csv").read_text().splitlines() if "cameraReconnects" not in row]
	meta.append('"cameraReconnects","[[{}, {}, 12.5, 0.0]]"'.format(int(f[0, last]), int(f[0, back])))
	(root / name / "metadata.csv").write_text("\n".join(meta) + "\n")
	np.save(root / name / "frametimes.npy", f[:, keep])
	np.save(root / name / "hosttimes.npy", h[keep])
	return places[keep]


@pytest.mark.parametrize("kind", ["external", "arduino", "box", "ratcam"])
def test_a_steady_backlog_before_the_replug_is_not_taken_for_frames_on_time(tmp_path, kind):
	wrong = {}
	for buffers in range(100, 142, 6): # Spinnaker's, and up to 41 in the camera: how late, to a part of a period
		root = tmp_path / str(buffers)
		root.mkdir()
		pulses = record(root, kind, [(END, 0.0)], ("CamA", "CamB", "CamC"))
		for i, c in enumerate(("CamA", "CamC")):
			made.camera(root, c, pulses, ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM)
		places = backlog(root, "CamB", replugged(root, "CamB", pulses, [(GONE, BACK)]), 240.0, 1.2 / 60, buffers)
		closed(root, "CamA", "CamB", "CamC")
		cams = run(root)
		got = off(root, "CamB", places, timeline(pulses)) if cams["CamB"]["aligned"] else None
		if cams["CamB"]["trigger_check"] == "passed" and got != [0]:
			wrong[buffers] = (got, cams["CamB"]["unplugged"][0]["placed_by"], checks(cams))
	assert not wrong, "CamB passed with frames on other triggers than their own (C1, C3): {}".format(wrong)


# ------------------------------------------------------------------ back in the last second before a power cut

# A power cut within a second of a camera's return: hosttimes.npy lacks its last batch (docs/sync.md: "frames in frametimes.npy
# without arrival times in hosttimes.npy"), and the first frame back is in it. campy's exact step is there in frametimes.npy, but
# it is only looked for among the frames with arrival times, so the camera passes, its frames since 30 s of triggers early.

@pytest.mark.parametrize("good", [(), ("CamA",), ("CamA", "CamC")], ids=["alone", "two cameras", "three cameras"])
@pytest.mark.parametrize("kind", ["external", "arduino", "ratcam"])
def test_back_in_the_last_second_before_a_power_cut(tmp_path, kind, good):
	# The trigger pauses for 30 s; CamB is unplugged 3 s before the pause, and back 5 s after it, 51 frames before the power cut
	pulses = record(tmp_path, kind, [(9000, 0.0), (351, (8999 + 1801) * US)], (*good, "CamB"))
	places = {c: np.arange(1, 9352) for c in good}
	for i, c in enumerate(good):
		made.camera(tmp_path, c, pulses, ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM)
	places["CamB"] = replugged(tmp_path, "CamB", pulses, [(8820, 9301)], say=False)
	for c in places: # the last batch, about a second, is in frametimes.npy only
		path = tmp_path / c / "hosttimes.npy"
		np.save(path, np.load(path)[:-60])
	cams = run(tmp_path)
	got = {c: off(tmp_path, c, p, timeline(pulses)) for c, p in places.items() if cams[c]["aligned"]}
	assert cams["CamB"]["trigger_check"] == "unconfirmed" or got.get("CamB") == [0], (
		"CamB passed with frames on other triggers than their own, and no word of a replug (C1, C5)", got, checks(cams), cams["CamB"].get("unplugged"))


# ------------------------------------------------------------------ a camera that begins late in a long bout of the Pico's

# A camera that begins some pulses into a long bout of the Pico's, and records to its end, beside one that has the whole bout: it
# passes with every frame one trigger early. triggercheck._Within holds its frames' time, on the computer's clock, to the bout's
# on the Pico's without the two clocks' rates: 30 millionths of 10 minutes at 60 fps are a pulse, and it is moved "into" the bout.

@pytest.mark.parametrize("first", [6, 41, 3001])
@pytest.mark.parametrize("how", ["first frames dropped", "unplugged before its first frame", "killed"])
def test_a_camera_that_begins_late_in_a_long_bout(tmp_path, first, how):
	n = 36000 + first # so that it has 10 minutes of the bout itself
	pulses = record(tmp_path, "pico", [(n, 5.0)], ())
	places = {"CamA": np.arange(1, n + 1), "CamB": np.arange(first, n + 1)}
	for i, (c, p) in enumerate(places.items()):
		made.camera(tmp_path, c, pulses[p - 1], ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM, first=int(p[0]))
	if how.startswith("unplugged"):
		with open(tmp_path / "CamB" / "metadata.csv", "a", newline="") as f:
			csv.writer(f, quoting=csv.QUOTE_ALL).writerow(["cameraReconnects", [[0, first, 9.0, 0.0]]])
	if how != "killed":
		closed(tmp_path, *places)
	cams = run(tmp_path)
	got = {c: off(tmp_path, c, p, timeline(pulses)) for c, p in places.items() if cams[c]["aligned"]}
	assert cams["CamB"]["trigger_check"] == "unconfirmed" or cams["CamB"]["start_unsure"] or got.get("CamB") == [0], (
		"CamB passed, its start sure, with every frame on another trigger than its own (C1, C7, C8)", got, checks(cams))


# ------------------------------------------------------------------ a replug that the others counted, in a recording that was killed

# A replug in a recording that was killed, no pause of the trigger, a camera whose times are in whole us at 50, 100 or 200 fps: its
# step is campy's exactly and seconds long, its frames come no later from there on, and two other cameras counted every pulse. docs/sync.md
# asks the others to agree only "when the camera's frames also come later from there on". It is unconfirmed all the same, and
# the reason given ("its frames came later from there on") isn't so.

@pytest.mark.parametrize("good", [("CamA",), ("CamA", "CamC")], ids=["two cameras", "three cameras"])
@pytest.mark.parametrize("fps", [50, 100, 200])
def test_a_replug_that_the_others_counted_is_settled_at_every_frame_rate(tmp_path, fps, good):
	pulses = np.arange(300 * fps) / fps
	places = {c: np.arange(1, len(pulses) + 1) for c in good}
	for i, c in enumerate(good):
		made.camera(tmp_path, c, pulses, ppm=20 - 15 * i, seed=i, fps=fps, pc_ppm=PC_PPM)
	places["CamB"] = replugged(tmp_path, "CamB", pulses, [(100 * fps, 120 * fps)], ppm=-8.0, fps=fps, say=False)
	for c in places: # a camera's clock in whole us
		path = tmp_path / c / "frametimes.npy"
		f = np.load(path)
		f[1] = np.round(f[1], 6)
		np.save(path, f)
	cams = run(tmp_path)
	assert {c: off(tmp_path, c, p, timeline(pulses)) for c, p in places.items()} == dict.fromkeys(places, [0])
	assert cams["CamB"]["trigger_check"] == "passed", ("a good camera doubted for nothing (C2, C6)", checks(cams), cams["CamB"]["unplugged"])


# ------------------------------------------------------------------ first frames dropped, beside a camera that places nobody

# A recording that was killed, no camera unplugged, whose cameras' first saved frame is number 31 (campy dropped the first ones, or
# they were lost in an ffmpeg that stopped), beside one more "camera" that has a frame 1 but can't place anybody: not triggered, a
# RatCam without the trigger on its SYNC input, or one that stopped after two frames. Every good camera is then taken to have
# been unplugged before its first frame, none is left to place them by, and all are unconfirmed.

@pytest.mark.parametrize("kind", ["external", "arduino"])
@pytest.mark.parametrize("other", ["none", "not triggered", "a RatCam without the trigger line", "stopped after two frames"])
def test_first_frames_dropped_beside_a_camera_that_places_nobody(tmp_path, kind, other):
	names = ("CamA", "CamB", "CamC")
	pulses = record(tmp_path, kind, [(18000, 0.0)], names)
	places = dict.fromkeys(names, np.arange(31, 18001))
	for i, (c, p) in enumerate(places.items()):
		made.camera(tmp_path, c, pulses[p - 1], ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM, first=31)
	if other == "not triggered":
		made.camera(tmp_path, "Room", np.arange(0, 299, 1 / 30), seed=7, pc_ppm=PC_PPM)
		write_meta(tmp_path / "Room", cameraName="Room", cameraMake="flir", frameRate=30, cameraTrigger="None")
	elif other.startswith("a RatCam"):
		ratcam(tmp_path, "Eye", 1, 0, duration_s=299, pulse_times=[])
	elif other.startswith("stopped"):
		made.camera(tmp_path, "CamD", pulses[:2], seed=8, pc_ppm=PC_PPM)
	cams = run(tmp_path)
	assert {c: cams[c]["trigger_check"] for c in names} == dict.fromkeys(names, "passed"), ("good cameras doubted for nothing (C2, C7)", checks(cams))
	assert {c: off(tmp_path, c, p, timeline(pulses)) for c, p in places.items()} == dict.fromkeys(names, [0])


# ------------------------------------------------------------------ found by the random search, after the attack

def test_a_bout_read_late_an_hour_after_a_whole_one_is_not_put_down_to_the_clocks(tmp_path):
	# 0.25 s late in an hour is 69 millionths, as far as two clocks can be apart; the camera's own clock says 15 triggers
	bouts = [(120, 5.0), (120, 3607.0), (120, 3612.0)]
	pulses = record(tmp_path, "pico", bouts, ())
	places = replugged(tmp_path, "CamB", pulses, [(152, 241)], others=False, pc_ppm=0.0, ppm=0.0)
	path = tmp_path / "CamB" / "hosttimes.npy"
	h = np.load(path)
	h[120:152] += 250_000_000
	np.save(path, h)
	closed(tmp_path, "CamB")
	cams = run(tmp_path)
	got = off(tmp_path, "CamB", places, {i: int(k) + 1 for i, k in enumerate(np.rint(pulses * made.FPS), 1)})
	assert cams["CamB"]["trigger_check"] == "unconfirmed" or got == [0], (got, checks(cams), cams["CamB"]["unplugged"])


def test_a_camera_that_may_have_been_gone_itself_does_not_say_that_another_was(tmp_path):
	# Killed, and the whole computer 1.5 s late for good from CamB's frame 58 on, whose step is campy's by chance. CamC lacks the frames
	# before it, and has that number there. CamB passed, 45 triggers off
	pulses = np.arange(300) / 30
	places = {"CamA": np.arange(1, 301), "CamB": np.arange(1, 301), "CamC": np.r_[1, 58:301]}
	for i, (c, p) in enumerate(places.items()):
		made.camera(tmp_path, c, pulses, ppm=0.0, jitter_s=1e-6, seed=i, fps=30, pc_ppm=PC_PPM)
		t, h = np.load(tmp_path / c / "frametimes.npy"), np.load(tmp_path / c / "hosttimes.npy")
		h[57:] += 1_500_000_000
		if c == "CamB":
			t[1, 57:] += t[1, 56] + 1 / 30 - t[1, 57]
		np.save(tmp_path / c / "frametimes.npy", t[:, p - 1])
		np.save(tmp_path / c / "hosttimes.npy", h[p - 1])
	cams, true = run(tmp_path), timeline(pulses)
	wrong = {c: off(tmp_path, c, p, true) for c, p in places.items() if cams[c]["trigger_check"] == "passed"}
	assert set(map(tuple, wrong.values())) <= {(0,)}, (wrong, checks(cams), cams["CamB"].get("unplugged"))


# ------------------------------------------------------------------ frames that take longer to arrive for good, from before the replug

# Frames that take about a period longer to reach the computer from some time on, for good: well before CamB is unplugged, and just as long
# after it is back, so nothing about its frames changes at the replug. (Not docs/sync.md's known limit, frames that take longer once the
# camera is back.) triggercheck.OnTime holds the frames beside the replug to ones that came sooner minutes away, so the last frame
# before it is placed by the quick frames of back then, and the first one back, whose stretch has no quick frames, by itself.


def later(root, name, places, pulses, since_s, late_s):
	"""From since_s on, each of a camera's frames reaches the computer late_s later than it did."""
	path = root / name / "hosttimes.npy"
	h = np.load(path)
	h[pulses[places - 1] >= since_s] += int(late_s * 1e9)
	np.save(path, np.maximum.accumulate(h))


def recording(root, monkeypatch, kind, fps, periods, who, before_s, good):
	"""Five minutes; CamB unplugged at 150 s, back at 170 s; who's frames come later from before_s before that, to the end."""
	monkeypatch.setattr(made, "FPS", fps)
	if fps == 60:
		pulses = record(root, kind, [(18000, 0.0)], (*good, "CamB"))
	else:
		pulses = np.arange(300 * fps) * 1 / fps
		if kind == "arduino":
			made.arduino_record(root, pulses, (*good, "CamB"))
	places = {c: np.arange(1, len(pulses) + 1) for c in good}
	for i, c in enumerate(good):
		made.camera(root, c, pulses, ppm=20 - 15 * i, seed=i, fps=fps, pc_ppm=PC_PPM)
	places["CamB"] = replugged(root, "CamB", pulses, [(150 * fps, 170 * fps)], fps=fps)
	closed(root, *places)
	for c in places if who == "every camera" else [who]:
		later(root, c, places[c], pulses, 150 - before_s, periods / fps)
	cams = run(root)
	return cams, {c: off(root, c, p, timeline(pulses)) for c, p in places.items() if cams[c]["aligned"]}


@pytest.mark.parametrize("kind,fps", [("external", 200), ("arduino", 200), ("external", 60), ("arduino", 60), ("box", 60), ("ratcam", 60)])
@pytest.mark.parametrize("who", ["CamB", "every camera"])
def test_no_camera_passes_on_other_triggers(tmp_path, monkeypatch, kind, fps, who):
	wrong = {}
	for periods in (0.72, 0.85, 1.0, 1.15) if fps == 60 else (0.85, 1.0):
		for before_s in (20, 60):
			root = tmp_path / "{} {}".format(periods, before_s)
			root.mkdir()
			cams, got = recording(root, monkeypatch, kind, fps, periods, who, before_s, ("CamA", "CamC"))
			for c, o in got.items():
				if cams[c]["trigger_check"] == "passed" and o != [0]:
					wrong[periods, before_s, c] = o, cams[c].get("unplugged")
	assert not wrong, "passed with frames on other triggers than their own (C1): {}".format(wrong)


# ------------------------------------------------------------------ over a second of frames lost, and later from there on, in a recording that was killed

# A recording that was killed, no camera unplugged, at 50, 100 or 200 frames a second with timestamps in whole us. CamB lacks a good second of
# frames (campy dropped them, or an ffmpeg that stopped lost them), over a step that is a whole number of 1/frameRate, as four in ten of its
# steps are, and from there on its frames come one or two periods later. Two other cameras had a frame of every pulse. That is taken
# for a replug that the others settled, and CamB passes one or two triggers late.


@pytest.mark.parametrize("good", [("CamA",), ("CamA", "CamC")], ids=["two cameras", "three cameras"])
@pytest.mark.parametrize("fps", [50, 100, 200])
@pytest.mark.parametrize("periods", [1.0, 2.0])
def test_a_camera_that_was_never_gone_is_not_moved(tmp_path, fps, good, periods):
	n = 300 * fps
	pulses = np.arange(n) / fps
	places = {c: np.arange(1, n + 1) for c in (*good, "CamB")}
	for i, c in enumerate(places):
		made.camera(tmp_path, c, pulses, ppm=3 - 2 * i, seed=i, fps=fps, pc_ppm=PC_PPM, jitter_s=1e-6)
		path = tmp_path / c / "frametimes.npy"
		f = np.load(path)
		f[1] = np.round(f[1], 6)
		np.save(path, f)
	t = f[1] # CamB's
	last, lost = next((i, d) for i in range(120 * fps, 130 * fps) for d in range(int(1.1 * fps), 2 * fps) if abs((t[i + d] - t[i]) * fps - d) < 1e-6)
	keep = np.ones(n, bool)
	keep[last + 1:last + lost] = False
	h = np.load(tmp_path / "CamB" / "hosttimes.npy")
	h[last + 1:] += int(periods / fps * 1e9)
	np.save(tmp_path / "CamB" / "frametimes.npy", f[:, keep])
	np.save(tmp_path / "CamB" / "hosttimes.npy", h[keep])
	places["CamB"] = places["CamB"][keep]
	cams = run(tmp_path)
	got = {c: off(tmp_path, c, p, timeline(pulses)) for c, p in places.items() if cams[c]["aligned"]}
	assert cams["CamB"]["trigger_check"] != "passed" or got["CamB"] == [0], (
		"a camera that was never unplugged passed on other triggers than its own (C1, C6)", got, checks(cams), cams["CamB"].get("unplugged"))


# ------------------------------------------------------------------ back in the last second, and campy dropped the frame beside it

# Back in the last second before a power cut (that batch has no arrival times), and campy dropped the first frame back, or the last one before.
# The step to the next one is not campy's exactly, so replug.Signs, which has only that to go by there, sees no replug, and the camera passes
# with its last frames on triggers from before the trigger's pause. docs/sync.md: when campy also dropped such a frame, "it is marked unconfirmed".


@pytest.mark.parametrize("good", [(), ("CamA", "CamC")], ids=["alone", "three cameras"])
@pytest.mark.parametrize("kind", ["external", "arduino", "ratcam"])
@pytest.mark.parametrize("dropped", ["its first frame back", "its last frame before"])
def test_it_is_said(tmp_path, kind, good, dropped):
	# The trigger pauses for 30 s; CamB is unplugged 3 s before the pause, and back 5 s after it, 51 frames before the power cut
	pulses = record(tmp_path, kind, [(9000, 0.0), (351, (8999 + 1801) * US)], (*good, "CamB"))
	places = {c: np.arange(1, 9352) for c in good}
	for i, c in enumerate(good):
		made.camera(tmp_path, c, pulses, ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM)
	places["CamB"] = replugged(tmp_path, "CamB", pulses, [(8820, 9301)], say=False)
	keep = places["CamB"] != (9301 if dropped.startswith("its first") else 8820)
	for name in ("frametimes.npy", "hosttimes.npy"):
		path = tmp_path / "CamB" / name
		np.save(path, np.load(path)[..., keep])
	places["CamB"] = places["CamB"][keep]
	for c in places: # the last batch, about a second, is in frametimes.npy only
		path = tmp_path / c / "hosttimes.npy"
		np.save(path, np.load(path)[:-60])
	cams = run(tmp_path)
	got = {c: off(tmp_path, c, p, timeline(pulses)) for c, p in places.items() if cams[c]["aligned"]}
	assert cams["CamB"]["trigger_check"] != "passed" or got["CamB"] == [0], (
		"CamB passed with frames on other triggers than their own, and no word of a replug (C1, C5)", got, checks(cams))


# ------------------------------------------------------------------ what planted bugs showed no test would notice (2 January 2027)

def bouts_of(root, monkeypatch, bouts, fps=30):
	"""The Pico's bouts: each pulse's time from the first, and its trigger."""
	monkeypatch.setattr(made, "FPS", fps)
	pulses = record(root, "pico", bouts, ())
	return pulses, {i: int(k) + 1 for i, k in enumerate(np.rint(pulses * fps), 1)}


@pytest.mark.parametrize("end", [0, -1])
def test_one_late_frame_at_an_end_does_not_change_how_fast_a_clock_runs(end):
	t = np.arange(18000) / 30
	host = HOST0 + (t * (1 + 30e-6) * 1e9).astype(np.int64)
	host[end] += 20_000_000
	rate, off = triggercheck.Pace(t, host, 1 / 30)
	assert abs(rate - (1 + 30e-6)) <= off


def test_the_first_frame_back_is_the_first_without_an_arrival_time(tmp_path):
	# A power cut just as the batch before it was written: campy's step is between the last frame that has one and the next
	pulses = record(tmp_path, "external", [(9000, 0.0), (351, (8999 + 1801) * US)], ())
	places = {"CamA": np.arange(1, 9352)}
	made.camera(tmp_path, "CamA", pulses, pc_ppm=PC_PPM)
	places["CamB"] = replugged(tmp_path, "CamB", pulses, [(8820, 9301)], say=False)
	path = tmp_path / "CamB" / "hosttimes.npy"
	np.save(path, np.load(path)[:8820])
	right_or_said(tmp_path, run(tmp_path), places, timeline(pulses))


@pytest.mark.parametrize("late_ms", [696, 700, 704, 708]) # some of them near a whole number of periods
def test_a_ratcams_late_pulses_move_no_cameras_count_of_a_pause(tmp_path, late_ms):
	# All of the pulses of its second bout reached the computer 0.7 s late: by those, the pause before it was 42 triggers shorter
	pulses = record(tmp_path, "ratcam", [(600, 5.0 + i * 18000 * US) for i in range(3)], ())
	made.camera(tmp_path, "CamA", pulses, pc_ppm=PC_PPM)
	closed(tmp_path, "CamA")
	path = tmp_path / "Eye" / "ratcam_sync.csv"
	rows = [r.split(",") for r in path.read_text().splitlines()]
	at = rows[0].index("host_ns")
	for r in rows[601:1201]:
		r[at] = str(int(r[at]) + late_ms * 1_000_000)
	path.write_text("\n".join(",".join(r) for r in rows) + "\n")
	run(tmp_path)
	got = off(tmp_path, "CamA", np.arange(1, 1801), timeline(pulses))
	assert len(got) == 1, got # every frame as far from the others as its pulse was


@pytest.mark.parametrize("pc_ppm", [50.0, -50.0])
def test_bouts_a_quarter_of_an_hour_apart_that_no_camera_has_whole_are_doubted_whichever_clock_is_fast(tmp_path, monkeypatch, pc_ppm):
	pulses, _ = bouts_of(tmp_path, monkeypatch, [(300, 5.0 + 900 * i) for i in range(3)])
	keep = np.delete(np.arange(900), [100, 400, 700])
	made.camera(tmp_path, "CamA", pulses[keep], fps=30, pc_ppm=pc_ppm)
	closed(tmp_path, "CamA")
	cams = run(tmp_path)
	assert cams["CamA"]["trigger_check"] == "unconfirmed" and "nothing says to the pulse" in cams["CamA"]["trigger_check_why"], checks(cams)


def test_a_bout_hours_from_a_whole_one_is_not_placed_by_the_cameras_own_clock(tmp_path, monkeypatch):
	# CamB has the first bout whole and half of one five hours later; its clock ran 1.85 millionths differently meanwhile: a whole period
	pulses, true = bouts_of(tmp_path, monkeypatch, [(300, 5.0), (300, 18005.0)])
	places = {"CamA": np.arange(1, 601), "CamB": np.r_[1:301, 451:601]}
	for i, (c, p) in enumerate(places.items()):
		made.camera(tmp_path, c, pulses[p - 1], ppm=0.0, seed=i, fps=30, pc_ppm=0.0)
	path = tmp_path / "CamB" / "frametimes.npy"
	t = np.load(path)
	t[1, 300:] += 18000 * 1.85e-6
	np.save(path, t)
	closed(tmp_path, *places)
	right_or_said(tmp_path, run(tmp_path), places, true)


def test_a_whole_bout_that_was_read_late_does_not_place_another_cameras(tmp_path, monkeypatch):
	# All of CamA's frames of the fourth bout came 50 ms late. CamB has no bout whole, so it goes by CamA's; its own frames came on time
	pulses, true = bouts_of(tmp_path, monkeypatch, [(300, 5.0 + 540 * i) for i in range(7)])
	places = {"CamA": np.arange(1, 2101), "CamB": np.delete(np.arange(1, 2101), np.r_[[300 * i + 50 for i in range(7)], 900:920])}
	for i, (c, p) in enumerate(places.items()):
		made.camera(tmp_path, c, pulses[p - 1], ppm=0.0, seed=i, fps=30, pc_ppm=0.0)
	path = tmp_path / "CamA" / "hosttimes.npy"
	h = np.load(path)
	h[900:1200] += 50_000_000
	np.save(path, h)
	closed(tmp_path, *places)
	cams = run(tmp_path)
	got = {c: off(tmp_path, c, p, true) for c, p in places.items()}
	assert got == {"CamA": [0], "CamB": [0]} and {c[0] for c in checks(cams).values()} == {"passed"}, (got, checks(cams))


# ------------------------------------------------------------------ what a second batch of planted bugs showed (2 January 2027)

@pytest.mark.parametrize("late", ["first", "last"])
def test_a_minute_of_late_frames_at_an_end_moves_no_start(tmp_path, monkeypatch, late):
	# Every frame of CamB's first minute, or of its last, came 60 ms late: nearly two periods. The minutes beside it say so
	monkeypatch.setattr(made, "FPS", 30)
	pulses = np.arange(5400) / 30
	places = {c: np.arange(1, 5401) for c in ("CamA", "CamB")}
	for i, c in enumerate(places):
		made.camera(tmp_path, c, pulses, ppm=20 - 15 * i, seed=i, fps=30, pc_ppm=PC_PPM)
	path = tmp_path / "CamB" / "hosttimes.npy"
	h = np.load(path)
	h[slice(0, 1800) if late == "first" else slice(3600, None)] += 60_000_000
	np.save(path, np.maximum.accumulate(h))
	closed(tmp_path, *places)
	cams = run(tmp_path)
	assert {c: off(tmp_path, c, p, timeline(pulses)) for c, p in places.items()} == dict.fromkeys(places, [0]), checks(cams)


def test_bouts_whose_last_frame_would_be_past_the_last_pulse_are_moved_back(tmp_path, monkeypatch):
	# CamB has the first and the last pulse of every bout and lacks one between, and its frames take 1.1 periods longer than CamA's
	pulses, true = bouts_of(tmp_path, monkeypatch, [(300, 5.0 + 60 * i) for i in range(4)])
	places = {"CamA": np.arange(1, 1201), "CamB": np.delete(np.arange(1, 1201), [300 * i + 150 for i in range(4)])}
	for i, (c, p) in enumerate(places.items()):
		made.camera(tmp_path, c, pulses[p - 1], ppm=20 - 15 * i, seed=i, fps=30, lag_s=0.006 + i * 1.1 / 30, pc_ppm=PC_PPM)
	closed(tmp_path, *places)
	cams = run(tmp_path)
	assert {c: off(tmp_path, c, p, true) for c, p in places.items()} == dict.fromkeys(places, [0]), checks(cams)


def test_a_camera_that_is_slow_since_its_replug_is_refused_though_nothing_settled_that(tmp_path):
	# Its 3 s before the replug were all read late, so nothing says for how long it was gone. Since then it ran at 59 frames a second, not at
	# the trigger's pulses: 230 too few by the end, by its own clock as well
	pulses = record(tmp_path, "box", [(18000, 0.0)], ("CamA", "CamB", "CamC"))
	for i, c in enumerate(("CamA", "CamC")):
		made.camera(tmp_path, c, pulses, ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM)
	its = np.concatenate([pulses[:780], np.arange(pulses[780], pulses[-1], 1 / 59)])
	replugged(tmp_path, "CamB", its, [(180, 781)])
	stall(tmp_path, "CamB", -0.3, 4.0)
	closed(tmp_path, "CamA", "CamB", "CamC")
	cams = run(tmp_path)
	assert cams["CamB"]["unplugged"][0]["placed_by"] is None, cams["CamB"]["unplugged"]
	assert {c: v[0] for c, v in checks(cams).items()} == {"CamA": "passed", "CamB": "refused", "CamC": "passed"}, checks(cams)


@pytest.mark.parametrize("good", [(), ("CamA", "CamC")], ids=["alone", "three cameras"])
def test_a_short_hold_up_before_a_replug_does_not_hide_it(tmp_path, good):
	# Killed; gone for 2 s, 0.3 s of them a pause of the trigger's, and campy dropped the first frame back. Five seconds before, the
	# computer was held up for a quarter of a second
	pulses = record(tmp_path, "external", [(9000, 0.0), (9000, (8999 + 19) * US)], ())
	places = {c: np.arange(1, 18001) for c in good}
	for i, c in enumerate(good):
		made.camera(tmp_path, c, pulses, ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM)
	places["CamB"] = replugged(tmp_path, "CamB", pulses, [(8940, 9060)], say=False)
	keep = places["CamB"] != 9060
	for name in ("frametimes.npy", "hosttimes.npy"):
		path = tmp_path / "CamB" / name
		np.save(path, np.load(path)[..., keep])
	places["CamB"] = places["CamB"][keep]
	stall(tmp_path, "CamB", pulses[8939] - 5, 0.25)
	cams = run(tmp_path)
	right_or_said(tmp_path, cams, places, timeline(pulses))
	assert "unplugged" in cams["CamB"], checks(cams)


def test_most_of_the_other_cameras_say_how_many_pulses_went_by(tmp_path):
	# A pause of 60.55 periods, and one of 60.8 while CamB was gone: together 1.35 over, so CamA and CamC, which saw both, counted one pulse more
	# in the first and none in the second. CamB's own clock says one in the second, and so does CamD, which ran on through both
	pulses = record(tmp_path, "external", [(3000, 0.0), (3000, (2999 + 60.55) * US), (6300, (5998 + 60.55 + 60.8) * US)], ())
	places = {c: np.arange(1, 12301) for c in ("CamA", "CamC")}
	for i, c in enumerate(places):
		made.camera(tmp_path, c, pulses, ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM)
	made.camera(tmp_path, "CamD", np.arange(0, pulses[-1], US), seed=7, pc_ppm=PC_PPM)
	places["CamB"] = replugged(tmp_path, "CamB", pulses, [(5900, 6400)])
	closed(tmp_path, *places, "CamD")
	cams, theirs = run(tmp_path), triggers(tmp_path, "CamA", places["CamA"]) # the same pulse, the same trigger
	got = {c: off(tmp_path, c, p, theirs) for c, p in places.items()}
	assert got == dict.fromkeys(places, [0]) and checks(cams)["CamB"][0] == "passed", (got, checks(cams), cams["CamB"]["unplugged"])


@pytest.mark.parametrize("more", [0, 2], ids=["the last bout", "two more bouts"])
def test_a_whole_bout_that_begins_with_the_first_frame_back_stays_whole(tmp_path, monkeypatch, more):
	# Unplugged in the pause before it. All of that bout's frames came 0.2 s late: six pulses, by its clock across the replug
	pulses, true = bouts_of(tmp_path, monkeypatch, [(300, 5.0 + 60 * i) for i in range(2 + more)])
	places = {"CamA": np.arange(1, len(pulses) + 1)}
	made.camera(tmp_path, "CamA", pulses, fps=30, pc_ppm=PC_PPM)
	places["CamB"] = replugged(tmp_path, "CamB", pulses, [(300, 301)], fps=30)
	path = tmp_path / "CamB" / "hosttimes.npy"
	h = np.load(path)
	h[300:600] += 200_000_000
	np.save(path, h)
	closed(tmp_path, *places)
	cams = run(tmp_path)
	got = {c: off(tmp_path, c, p, true) for c, p in places.items()}
	assert got == dict.fromkeys(places, [0]), (got, checks(cams), cams["CamB"]["unplugged"])
	# With later bouts on time, its first frames back are seen to be late, and that is said
	assert checks(cams)["CamB"][0] == ("unconfirmed" if more else "passed"), checks(cams)


def test_a_camera_whose_own_beginning_is_in_doubt_places_no_other(tmp_path):
	# Two cameras unplugged before their first frame. CamB's first 10 s came 50 ms late; CamC is back 20 s after it, its frames on time
	pulses = record(tmp_path, "external", [(18000, 0.0)], ())
	places = {"CamA": np.arange(1, 18001), "CamB": np.arange(3600, 18001), "CamC": np.arange(4800, 18001)}
	for i, (c, p) in enumerate(places.items()):
		made.camera(tmp_path, c, pulses[p - 1], ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM, first=int(p[0]))
		if p[0] > 1:
			with open(tmp_path / c / "metadata.csv", "a", newline="") as f:
				csv.writer(f, quoting=csv.QUOTE_ALL).writerow(["cameraReconnects", [[0, int(p[0]), 9.0, 0.0]]])
	path = tmp_path / "CamB" / "hosttimes.npy"
	h = np.load(path)
	h[:600] += 50_000_000
	np.save(path, np.maximum.accumulate(h))
	closed(tmp_path, *places)
	cams = run(tmp_path)
	assert {c: v[0] for c, v in checks(cams).items()} == {"CamA": "passed", "CamB": "unconfirmed", "CamC": "passed"}, checks(cams)
	assert off(tmp_path, "CamC", places["CamC"], timeline(pulses)) == [0]


@pytest.mark.parametrize("gone, pause", [([(1, 320), (376, 552)], 3.5), ([(1, 320), (376, 552)], 20.5), ([(100, 320), (370, 700)], 3.5)])
def test_a_camera_that_cannot_be_placed_hides_no_pause_from_the_others(tmp_path, gone, pause):
	# Back for a second while the computer was held up, all its frames of then are put where those arrived, 2 s too late: inside
	# a pause that the good cameras saw. They then counted it each by its own clock, 3 and 4, and one was doubted
	steps = np.ones(2680)
	steps[480] = pause
	pulses = np.concatenate([[0], np.cumsum(steps)]) * US
	for i in range(4):
		made.camera(tmp_path, "Cam{}".format(i), pulses, ppm=0.0, jitter_s=1e-6, lag_s=0.006, seed=i)
	replugged(tmp_path, "Back", pulses, gone, ppm=0.0, lag_s=0.006, pc_ppm=0.0, others=True, say=False)
	for name in ("Cam0", "Cam1", "Cam2", "Cam3", "Back"):
		stall(tmp_path, name, pulses[gone[0][1] - 1] - 0.3, 3.0)
	said = run(tmp_path)
	assert {name: c["trigger_check"] for name, c in said.items() if name != "Back"} == dict.fromkeys(("Cam0", "Cam1", "Cam2", "Cam3"), "passed")
	assert len({tuple(triggers(tmp_path, "Cam{}".format(i), np.arange(1, 2682)).values()) for i in range(4)}) == 1
