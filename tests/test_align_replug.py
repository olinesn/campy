"""
campy-align (campy/replug.py) for a camera that was unplugged and plugged back in (cameraReconnect) while the trigger ran,
paused, or both: every later frame on the same trigger as the other cameras' frame of that pulse, the other cameras where
they were, and never "passed" when that can't be told.

Made-up recordings whose true pulse for every frame is known. The replugged camera's frame numbers and timestamps are
campy's own (unicam.PulseClock, unicam.Resume), its files frametimes.FrameTimes', the trigger's records their real writers'
(test_triggercheck.py). Each clock (every camera's, the computer's, the board's) runs at a rate of its own. Nothing
waits, but in the last test, a real recording of emulated cameras.
"""

import csv, subprocess

import numpy as np
import pytest

import test_triggercheck as made
from campy import align, frametimes, match, segments
from campy.cameras import unicam
from test_align import HOST0, aligned, ratcam, write_meta
from test_watch_acquire import Finish, Session, Start, service # noqa: F401 (service: a fixture)

US = 16666e-6 # campy's boards at 60 fps: whole us
PC_PPM = 30.0 # the computer's clock against the trigger's
RECORDS = ["external", "arduino", "box", "pico", "ratcam"]


def replugged(root, name, pulses, gone, ppm=-15.0, seed=1, lag_s=0.006, fps=60, others=True, say=True, late=(), pc_ppm=PC_PPM,
		had=None):
	"""
	A camera's folder. gone: [(the last frame before it was unplugged, its first back)], as places in pulses (from 1), which
	are the other cameras' frame numbers. others: whether one was recording to number it by, or that one's number for a place.
	had: the places it took a frame of while it was plugged in (every one). say: metadata.csv's
	cameraReconnects, which a recording that was killed doesn't have. late: [(place, s)] frames that reached the computer late.
	Returns the place in pulses of each of its frames.
	"""
	rng = np.random.default_rng(seed)
	at = np.asarray(pulses, float)
	keep = np.ones(len(at), bool)
	for last, back in gone:
		keep[last:back - 1] = False
	keep &= True if had is None else had
	places = np.flatnonzero(keep) + 1
	theirs = others if callable(others) else lambda place: place if others else None
	host = (HOST0 + at * (1 + pc_ppm * 1e-6) * 1e9 + lag_s * 1e9 + rng.exponential(2e5, len(at))).astype(np.int64)
	for place, s in late:
		host[place - 1] += int(s * 1e9)
	clock = at * (1 + ppm * 1e-6) + rng.uniform(-2e-6, 2e-6, len(at)) + 40.0
	pulse_ns = lambda place: int(HOST0 + at[place - 1] * (1 + pc_ppm * 1e-6) * 1e9 + 5.8e6)
	folder = root / name
	folder.mkdir()
	rows, pulse = [], unicam.PulseClock()
	backs = {places[places >= back][0]: last for last, back in gone if (places >= back).any() and (places <= last).any()}
	number, zero, offset, stamp, newest, resumed = 0, 0.0, 0.0, None, 0, []
	for place in places.tolist():
		h, own = int(host[place - 1]), float(clock[place - 1])
		number += 1
		if place in backs: # as unicam.GrabFrames
			zero = own - rng.uniform(0.5, 3.0) # it powered up a little before
			resume = unicam.Resume(number - 1, newest, stamp, 1.0 / fps, 0.0)
			known = theirs(place)
			number, matched = resume.Number(h, None if known is None else lambda: [(known, pulse_ns(place))])
			assert matched == (known is not None) and (not matched or late or number == max(known, resume.lastFrame + 1))
			offset = resume.Offset(number, own - zero)
			away = at[place - 1] - at[backs[place] - 1]
			resumed.append([resume.lastFrame, number, round(float(away) - 0.4, 3), round(float(offset), 9)])
			pulse.Restart()
		stamp = own - zero + offset
		newest = pulse.Add(h, stamp)
		rows.append((number, stamp, h))
	times = frametimes.FrameTimes(str(folder), fps)
	for row in rows:
		times.Add(*row)
	times.Close()
	assert times.error is None
	write_meta(folder, cameraName=name, cameraMake="flir", frameRate=fps, cameraTrigger="Line0", **(dict(
		cameraReconnects=resumed, framesWhileGone=0, secondsGone=1.0) if say and resumed else {}))
	return places


def record(root, kind, bouts, names):
	"""The trigger's pulses (s from the first) in bouts [(pulses, start s)], and what its maker wrote of them."""
	step = US if kind != "pico" else 1 / made.FPS
	pulses = np.concatenate([s + np.arange(n) * step for n, s in bouts]) - bouts[0][1]
	if kind == "pico":
		made.pico_record(root, bouts)
	elif kind == "box":
		made.box_record(root, pulses, names, pc_ppm=PC_PPM)
	elif kind == "arduino":
		made.arduino_record(root, pulses, names)
	elif kind == "ratcam":
		ratcam(root, "Eye", 1, len(pulses), duration_s=float(pulses[-1]) - 1, pulse_times=list(pulses * (1 + PC_PPM * 1e-6)))
	return pulses


def recording(root, kind, bouts, gone, good=("CamA", "CamC"), fps=60, **more):
	"""A recording in which CamB was unplugged: its summary's cameras, and each camera's {place in the pulses: trigger}."""
	names = (*good, "CamB")
	pulses = record(root, kind, bouts, names)
	places = {n: np.arange(1, len(pulses) + 1) for n in good}
	for i, n in enumerate(good):
		made.camera(root, n, pulses, ppm=20.0 - 15 * i, seed=i, fps=fps, pc_ppm=PC_PPM)
	places["CamB"] = replugged(root, "CamB", pulses, gone, fps=fps, **more)
	summary = align.Run(str(root), log=lambda *_: None)
	return summary, {n: triggers(root, n, p) for n, p in places.items() if summary["cameras"][n]["aligned"]}, pulses


def triggers(root, name, places):
	return dict(zip(places.tolist(), (int(r["trigger"]) for r in aligned(root, name))))


def timeline(pulses):
	"""Each pulse's trigger, by its place: counting on through the pauses, in whole periods."""
	step = float(np.median(np.diff(pulses)))
	return {i: int(k) for i, k in enumerate(np.cumsum(np.concatenate([[1], np.rint(np.diff(pulses) / step)])), 1)}


def all_right(summary, got, pulses):
	"""Every camera passed, unsaid, with every frame on its pulse."""
	true = timeline(pulses)
	cams = {n: summary["cameras"][n] for n in ("CamA", "CamB", "CamC") if n in summary["cameras"]}
	assert {n: c["trigger_check"] for n, c in cams.items()} == dict.fromkeys(cams, "passed"), cams
	for n in cams:
		off = {g - true[p] for p, g in got[n].items()}
		assert off == {0}, "{} is {} triggers off".format(n, sorted(off))
		assert cams[n]["start_unsure"] is False and cams[n]["missed_by_camera"] == 0, cams[n]
	assert match.Doubt(cams["CamB"]) is None, cams["CamB"] # campy-match takes it


# ------------------------------------------------------------------ the Pico's plan: a bout every 5 min, 30 fps

def plan(hours):
	return [(7200 if i % 6 == 0 else 300, 5.0 + 300.0 * i) for i in range(int(hours * 12))]


def first_of(bouts, i):
	return 1 + sum(n for n, _ in bouts[:i]) # the frame number a bout begins with


PLAN = {
	"inside the 240 s bout, 15 s": lambda f: [(f(6) + 2999, f(6) + 3450)],
	"inside a 10 s bout, 3 s": lambda f: [(f(3) + 99, f(3) + 190)],
	"out in a 10 s bout, back at the next bout": lambda f: [(f(3) + 149, f(4))],
	"out in a 10 s bout, back in the next": lambda f: [(f(3) + 149, f(4) + 150)],
	"out and back within a gap": lambda f: [(f(4) - 1, f(4))],
	"out in the first bout, back three bouts on": lambda f: [(f(0) + 3000, f(3) + 20)],
	"two replugs": lambda f: [(f(3) + 149, f(4)), (f(7) + 200, f(9) + 40)],
	"two replugs in one bout": lambda f: [(f(6) + 1000, f(6) + 1400), (f(6) + 3000, f(6) + 3500)],
	}


@pytest.mark.parametrize("good,hours", [(("CamA", "CamC"), 1), (("CamA",), 1), (("CamA",), 6)], ids=["three cameras, 1 h",
	"two cameras, 1 h", "two cameras, 6 h"])
@pytest.mark.parametrize("where", PLAN)
def test_the_picos_plan(tmp_path, monkeypatch, where, good, hours):
	monkeypatch.setattr(made, "FPS", 30)
	bouts = plan(hours)
	gone = PLAN[where](lambda i: first_of(bouts, i))
	summary, got, pulses = recording(tmp_path, "pico", bouts, gone, good=good, fps=30)
	all_right(summary, got, pulses)
	assert len(summary["trigger_pauses"]) == len(bouts) - 1
	assert [u["first_frame"] for u in summary["cameras"]["CamB"]["unplugged"]] == [back for _, back in gone]


# ------------------------------------------------------------------ every kind of trigger record

ONE = [(36000, 5.0)] # 10 min
BOUTS = [(3600, 5.0), (3600, 305.0), (3600, 605.0)] # 60 s every 5 min
SHORT = [(900, 5.0), (900, 5.0 + 15 + 20)] # 30 s of frames, and a pause of 20 s
CASES = {
	"15 s, no pause": (ONE, [(6000, 6900)]),
	"5 min, no pause": (ONE, [(6000, 24000)]),
	"twice, no pause": (ONE, [(6000, 6900), (20000, 26000)]),
	"within a pause": (BOUTS, [(3600, 3601)]),
	"15 s of frames and a pause": (BOUTS, [(3000, 3901)]),
	"across both pauses": (BOUTS, [(3000, 7301)]),
	"twice, each across a pause": (BOUTS, [(3000, 3901), (7000, 7500)]),
	"30 s of frames, across the pause": (SHORT, [(800, 1000)]),
	"30 s of frames, within the pause": (SHORT, [(900, 901)]),
	"30 s of frames, no pause": ([(1800, 5.0)], [(600, 1000)]),
	}


def pauses_of(bouts, kind):
	# Whole periods apart (an uneven pause has no one number: below)
	step = US if kind != "pico" else 1 / 60
	out = [bouts[0]]
	for n, s in bouts[1:]:
		out.append((n, bouts[0][1] + round((s - bouts[0][1]) / step) * step))
	return out


@pytest.mark.parametrize("good", [("CamA", "CamC"), ("CamA",)], ids=["three cameras", "two cameras"])
@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("kind", RECORDS)
def test_with_every_kind_of_trigger_record(tmp_path, kind, case, good):
	bouts, gone = CASES[case]
	if kind == "box" and len(bouts) > 1:
		pytest.skip("the box's board makes no bouts")
	summary, got, pulses = recording(tmp_path, kind, pauses_of(bouts, kind), gone, good=good)
	all_right(summary, got, pulses)
	assert len(summary["trigger_pauses"]) == len(bouts) - 1


@pytest.mark.parametrize("pause_s", [1.0, 5.004, 61.0083, 240.1])
@pytest.mark.parametrize("seconds", [30, 60, 120, 300, 900])
@pytest.mark.parametrize("away_s", [3, 12])
def test_a_pause_of_any_length_and_no_record(tmp_path, seconds, pause_s, away_s):
	# 26 of 150 such recordings were wrong and "passed" (28 December 2026). A pause of half a period more can be rounded
	# either way: one way for every camera
	half = seconds * 30
	bouts = [(half, 5.0), (half, 5.0 + half * US + pause_s)]
	summary, got, pulses = recording(tmp_path, "external", bouts, [(half - away_s * 30, half + away_s * 30 + 1)])
	assert {c["trigger_check"] for c in summary["cameras"].values()} == {"passed"}, summary["cameras"]
	assert got["CamA"] == got["CamC"] and got["CamA"][1] == 1
	assert {got["CamB"][p] - got["CamA"][p] for p in got["CamB"]} == {0}


def test_the_good_cameras_are_where_they_are_without_the_replug(tmp_path):
	for kind in ("external", "arduino", "ratcam", "pico"):
		both = []
		for gone in ([(3000, 3901)], []):
			root = tmp_path / "{}{}".format(kind, len(gone))
			root.mkdir()
			summary, got, _ = recording(root, kind, pauses_of(BOUTS, kind), gone)
			both.append((got["CamA"], got["CamC"], [summary["cameras"][n]["warnings"] for n in ("CamA", "CamC")]))
		assert both[0] == both[1], kind


# ------------------------------------------------------------------ what can't be told is said

def test_a_hub_unplugged_with_two_cameras_and_one_left(tmp_path):
	pulses = record(tmp_path, "arduino", pauses_of(BOUTS, "arduino"), ("CamA", "CamB", "CamC"))
	made.camera(tmp_path, "CamA", pulses, pc_ppm=PC_PPM)
	places = {"CamA": np.arange(1, len(pulses) + 1)}
	for i, (n, gone) in enumerate({"CamB": [(3000, 3901)], "CamC": [(3000, 3950)]}.items()):
		places[n] = replugged(tmp_path, n, pulses, gone, seed=i + 3)
	summary = align.Run(str(tmp_path), log=lambda *_: None)
	all_right(summary, {n: triggers(tmp_path, n, p) for n, p in places.items()}, pulses)


def test_every_camera_gone_at_once_over_an_uneven_pause_is_said(tmp_path):
	# Nobody saw the pause of 14,400.5 periods, so it can be either
	bouts = [(3600, 5.0), (3600, 5.0 + (3600 + 14400 + 0.5) * US)]
	pulses = record(tmp_path, "external", bouts, ())
	for i, n in enumerate(("CamA", "CamB")):
		replugged(tmp_path, n, pulses, [(3000, 3901 + 40 * i)], seed=i, others=False)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert {c["trigger_check"] for c in cams.values()} == {"unconfirmed"} and "unplugged" in cams["CamA"]["trigger_check_why"]


@pytest.mark.parametrize("pause", [0, 1200])
def test_the_only_camera_goes_by_its_own_clock(tmp_path, pause):
	bouts = [(3600, 5.0), (3600, 5.0 + (3600 + pause) * US)]
	pulses = record(tmp_path, "external", bouts, ())
	places = replugged(tmp_path, "CamB", pulses, [(3000, 3901)], others=False)
	summary = align.Run(str(tmp_path), log=lambda *_: None)
	all_right(summary, {"CamB": triggers(tmp_path, "CamB", places)}, pulses)


@pytest.mark.parametrize("kind", ["external", "arduino", "pico"])
@pytest.mark.parametrize("good", [("CamA", "CamC"), ("CamA",)], ids=["three cameras", "two cameras"])
def test_without_arrival_times_it_is_said_and_the_good_cameras_pass(tmp_path, kind, good):
	bouts = pauses_of(BOUTS, kind)
	pulses = record(tmp_path, kind, bouts, (*good, "CamB"))
	for i, n in enumerate(good):
		made.camera(tmp_path, n, pulses, seed=i)
	replugged(tmp_path, "CamB", pulses, [(3000, 3901)])
	(tmp_path / "CamB" / "hosttimes.npy").unlink()
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert cams["CamB"]["trigger_check"] == "unconfirmed" and "unplugged" in cams["CamB"]["trigger_check_why"]
	true = timeline(pulses)
	for n in good:
		assert cams[n]["trigger_check"] == "passed", cams[n]
		assert triggers(tmp_path, n, np.arange(1, len(pulses) + 1)) == true


def test_back_for_a_few_frames_at_the_end_is_said(tmp_path):
	# Ten frames, all held up as they came: a period late, and nothing to see it by
	bouts = pauses_of(BOUTS[:2], "external")
	n = sum(k for k, _ in bouts)
	summary, got, _ = recording(tmp_path, "external", bouts, [(3000, n - 9)], late=[(p, US) for p in range(n - 9, n + 1)])
	assert summary["cameras"]["CamB"]["trigger_check"] == "unconfirmed"
	assert [summary["cameras"][c]["trigger_check"] for c in ("CamA", "CamC")] == ["passed", "passed"]


# ------------------------------------------------------------------ a recording that was killed: no cameraReconnects

@pytest.mark.parametrize("good", [("CamA", "CamC"), ("CamA",)], ids=["three cameras", "two cameras"])
@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("kind", ["external", "arduino", "pico", "ratcam"])
def test_a_recording_that_was_killed_is_right_too(tmp_path, kind, case, good):
	# campy's own step in its times says where the camera was gone
	bouts, gone = CASES[case]
	summary, got, pulses = recording(tmp_path, kind, pauses_of(bouts, kind), gone, good=good, say=False)
	all_right(summary, got, pulses)
	assert len(summary["cameras"]["CamB"]["unplugged"]) == len(gone)


@pytest.mark.parametrize("missed", [0, 40])
@pytest.mark.parametrize("seconds", [0.15, 0.7, 5.0, 1e9])
def test_frames_that_came_late_are_not_taken_for_a_replug(tmp_path, seconds, missed):
	# Held up for a while, or for good, just as it missed pulses: its frame numbers can then be another camera's of the same
	# time, by chance. In a recording that was killed, and still a good camera
	pulses = record(tmp_path, "external", ONE, ())
	kept = np.delete(np.arange(36000), np.arange(19960, 19960 + missed))
	for i, (n, k) in enumerate({"CamA": slice(None), "CamC": slice(None), "CamB": kept}.items()):
		made.camera(tmp_path, n, pulses[k], seed=i, pc_ppm=PC_PPM)
	path = tmp_path / "CamB" / "hosttimes.npy"
	host = np.load(path)
	at = 19960
	late = 0.7e9 if seconds == 1e9 else seconds * 1e9
	np.save(path, np.where((np.arange(len(host)) >= at) & (host < host[at] + (1e18 if seconds == 1e9 else late)), host + int(late)
		if seconds == 1e9 else host[at] + int(late), host))
	summary = align.Run(str(tmp_path), log=lambda *_: None)
	assert "unplugged" not in summary["cameras"]["CamB"]
	true = timeline(pulses)
	assert triggers(tmp_path, "CamB", kept + 1) == {p: true[p] for p in (kept + 1).tolist()}


# ------------------------------------------------------------------ the two reports (red team, before campy#828)

@pytest.mark.parametrize("paused", [0, 600])
def test_gone_for_5_and_a_half_minutes_in_a_recording_of_six(tmp_path, paused):
	t = 1 / 60 * (1 + 150e-6) # an external trigger, a little off frameRate
	pulses = np.array([(n - 1 + (paused if n > 5000 else 0)) * t for n in range(1, 21201)])
	made.camera(tmp_path, "CamA", pulses, pc_ppm=PC_PPM)
	places = replugged(tmp_path, "CamB", pulses, [(600, 20600)])
	summary = align.Run(str(tmp_path), log=lambda *_: None)
	all_right(summary, {"CamA": triggers(tmp_path, "CamA", np.arange(1, 21201)), "CamB": triggers(tmp_path, "CamB", places)},
		pulses)


def test_what_is_written_of_the_replug(tmp_path):
	summary, got, _ = recording(tmp_path, "external", pauses_of(BOUTS, "external"), [(3000, 3901)])
	(was,) = summary["cameras"]["CamB"]["unplugged"]
	assert was["last_frame"] == 3000 and was["first_frame"] == 3901 and was["placed_by"] == "the other cameras"
	assert was["triggers_between"] == got["CamA"][3901] - got["CamA"][3000] - 1
	assert was["seconds"] == pytest.approx(255, abs=0.1)
	with open(tmp_path / "CamB" / "aligned.csv", newline="") as f:
		assert list(next(csv.reader(f))) == ["frame", "trigger", "t_s"]


@pytest.mark.parametrize("missed", [1, 2])
def test_a_pulse_the_only_other_camera_missed_meanwhile_is_no_pause(tmp_path, missed):
	# CamB is numbered by CamA's frames, which were short of the pulses by then
	pulses = np.arange(3600) * US
	kept = np.delete(np.arange(3600), [1500 + i for i in range(missed)])
	made.camera(tmp_path, "CamA", pulses[kept], pc_ppm=PC_PPM)
	places = replugged(tmp_path, "CamB", pulses[kept], [(1200, 2000)])
	summary = align.Run(str(tmp_path), log=lambda *_: None)
	true = {i: int(k) + 1 for i, k in enumerate(kept, 1)}
	for n, p in (("CamA", np.arange(1, len(kept) + 1)), ("CamB", places)):
		assert summary["cameras"][n]["trigger_check"] == "passed"
		assert {g - true[i] for i, g in triggers(tmp_path, n, p).items()} == {0}
	assert summary["trigger_pauses"] == [] and summary["cameras"]["CamA"]["missed_by_camera"] == missed


WIDE, HIGH, BITS = 160, 32, 10 # a picture that says its number, in black and white squares


def numbered_clip(path, count):
	"""A clip whose picture n says n, counted from 0."""
	bits = np.arange(count)[:, None] >> np.arange(BITS) & 1
	pictures = np.repeat(np.repeat(np.where(bits, 235, 20).astype(np.uint8), WIDE // BITS, axis=1)[:, None], HIGH, axis=1)
	path.parent.mkdir(exist_ok=True)
	subprocess.run([segments.FfmpegExe(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "{}x{}".format(WIDE, HIGH),
		"-r", "30", "-i", "-", "-c:v", "libx264", "-qp", "10", "-pix_fmt", "yuv420p", str(path)], input=pictures.tobytes(),
		check=True)


def shown(path):
	"""The number each of a video's pictures says."""
	out = subprocess.run([segments.FfmpegExe(), "-v", "error", "-i", str(path), "-fps_mode", "passthrough", "-f", "rawvideo",
		"-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
	squares = np.frombuffer(out, np.uint8).reshape(-1, HIGH, BITS, WIDE // BITS).mean(axis=(1, 3))
	return ((squares > 128) << np.arange(BITS)).sum(axis=1)


@pytest.mark.parametrize("held", [False, True], ids=["on time", "back as the computer is held up for 2.5 s"])
def test_a_real_recording_of_emulated_cameras(tmp_path, service, held):
	# Camera1 unplugged at 2 s and plugged back in 5 s later; the trigger pauses from 3 to 6 s, seen by the other two only.
	# Which pulse each frame is of is read from its picture, never from campy's frame numbers: when the computer is held up
	# as Camera1 comes back, its first frames reach campy all at once, and held up for this long campy numbers them too high
	# (docs/alerts.md). Going by that number, this test failed on a busy computer, where campy-align was right (29 December
	# 2026; held up for 0.15 s, which campy numbers right since: test_watch_acquire.py)
	names = ("Camera0", "Camera1", "Camera2")
	for n in names:
		numbered_clip(tmp_path / n / "clip.mp4", 450) # 15 s, longer than the recording and its pause: no picture twice
	code, out = Finish(Start(tmp_path, service, names=names, rec=10, faults="1:lost@60+5;0:stall@90+3;2:stall@90+3" +
		(";1:held@60+2.5" if held else ""), cameraTrigger='"Line0"'))
	assert code == 0 and "Camera1: back, plugged in again" in out, out
	session = Session(tmp_path)
	summary = align.Run(str(session), log=lambda *_: None)
	cams = summary["cameras"]
	assert [cams[n]["trigger_check"] for n in names] == ["passed"] * 3, cams
	got = {n: np.array([int(r["trigger"]) for r in aligned(session, n)]) for n in names}
	pictures = {n: shown(session / n / "emuclip.mp4") for n in names}
	# Picture n is pulse n + 1's. The two whose trigger paused go on after it with the picture they had come to; Camera1, back
	# from being unplugged, with the picture of the pulse it is
	true = {n: p + 1 + (90 * (p >= 90) if n != "Camera1" else 0) for n, p in pictures.items()}
	assert {n: len(got[n]) == len(true[n]) and set((got[n] - true[n]).tolist()) for n in names} == dict.fromkeys(names, {0})
	(pause,), (was,) = summary["trigger_pauses"], cams["Camera1"]["unplugged"]
	assert pause["first_trigger"] == 91 and pause["triggers"] == 90 and was["placed_by"] == "the other cameras"
	assert len(got["Camera1"]) > 120 and was["last_frame"] == 60 and was["triggers_between"] == true["Camera1"][60] - 61
	if held: # campy's number for its first frame back is too high, against the other cameras' frame of that pulse, and it says so
		assert was["first_frame"] > true["Camera1"][60] - 90 and "maybe too high" in out, out


def test_the_only_camera_across_a_gap_between_bouts_is_not_sure_by_a_clock_nobody_measured(tmp_path):
	# Two bouts of 2 s, 290 s apart, and one camera, gone from the first to the second: the computer's clock and the Pico's
	# part by half a pulse in that gap. It passed, one pulse off (a random search, 28 December 2026)
	pulses = record(tmp_path, "pico", [(120, 5.0), (120, 297.0)], ())
	places = replugged(tmp_path, "CamB", pulses, [(61, 121)], ppm=0.0, lag_s=0.0078, others=False)
	cam = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]["CamB"]
	true, got = timeline(pulses), triggers(tmp_path, "CamB", places)
	assert cam["trigger_check"] == "unconfirmed" or {got[p] - true[p] for p in got} == {0}


def test_uneven_pauses_while_it_was_gone_are_counted_as_the_other_camera_counted_them(tmp_path):
	# Pauses of 3.62 and 3.87 periods: 7.49 in all, so the other camera counts 4 and 3, and by its own clock CamB had 4 for the
	# second. The good camera was unconfirmed (a random search, 28 December 2026)
	steps = np.ones(1200)
	steps[[160, 200]] = 3.62, 3.87
	pulses = np.concatenate([[0], np.cumsum(steps)]) * US
	made.camera(tmp_path, "CamA", pulses, pc_ppm=PC_PPM)
	places = replugged(tmp_path, "CamB", pulses, [(170, 400)])
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert {c["trigger_check"] for c in cams.values()} == {"passed"}, cams
	mine, its = triggers(tmp_path, "CamA", np.arange(1, len(pulses) + 1)), triggers(tmp_path, "CamB", places)
	assert {its[p] - mine[p] for p in its} == {0}


def test_an_uneven_pause_that_a_good_camera_missed_pulses_around_is_still_one_length(tmp_path):
	# 3.5 periods, minutes after the replug: CamA lost 30 pulses across it and took 33.4999 for 33, where CamB had 4 for the
	# pause itself. CamB, with fewer frames for having been gone, lost its turn to settle it (CI's fixed random recordings, 28
	# December 2026)
	steps = np.ones(1100)
	steps[550] = 3.4999
	pulses = np.concatenate([[0], np.cumsum(steps)]) * US
	kept = np.delete(np.arange(1, 1102), np.arange(545, 575))
	made.camera(tmp_path, "CamA", pulses[kept - 1], pc_ppm=PC_PPM, jitter_s=1e-7)
	places = replugged(tmp_path, "CamB", pulses, [(33, 180)])
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert {c["trigger_check"] for c in cams.values()} == {"passed"}, cams
	mine, its = triggers(tmp_path, "CamA", kept), triggers(tmp_path, "CamB", places)
	assert {its[p] - mine[p] for p in its if p in mine} == {0}


@pytest.mark.parametrize("at", [141, 170, 201])
def test_a_replug_just_before_an_uneven_pause_makes_no_other_camera_doubtful(tmp_path, at):
	# The recording Hypothesis found on 30 December 2026: Back's second frame is the last before a pause of 3.5 periods, and
	# Cam2 lacks 200 pulses across it
	steps = np.ones(600)
	steps[60], steps[340] = 3.0, 3.5
	pulses = np.concatenate([[0], np.cumsum(steps)]) * US
	kept = [np.arange(601) < 401, (np.arange(601) > 0) & (np.arange(601) < 401), ~np.isin(np.arange(601), np.arange(at, at + 200))]
	kept[0][[100, 150, 220]] = False
	for i, keep in enumerate(kept):
		made.camera(tmp_path, "Cam{}".format(i), pulses[keep], ppm=0.0, jitter_s=1e-6, lag_s=1 / 128, seed=i)
	places = replugged(tmp_path, "Back", pulses, [(62, 340)], ppm=0.0, lag_s=1 / 128, pc_ppm=0.0, others=lambda place: next((int(
		k[:place].sum()) for k in kept if k[place - 1]), None))
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert {c["trigger_check"] for c in cams.values()} == {"passed"}, cams
	got = [triggers(tmp_path, "Cam{}".format(i), np.flatnonzero(k) + 1) for i, k in enumerate(kept)] + [triggers(tmp_path, "Back",
		places)]
	assert all(len({g[p] for g in got if p in g}) == 1 for p in range(1, 602) if any(p in g for g in got))


def test_gone_for_minutes_between_short_stretches_is_no_uneven_step(tmp_path):
	# 160 s away between two stretches of 15 s, too short to measure its clock on: 45 ppm between the two clocks is 0.4 of a period
	# by then. The other cameras say how many pulses that was, and it passed, but the step counted as one off the trigger's beat,
	# for which campy-match refuses a camera
	summary, got, pulses = recording(tmp_path, "external", [(11400, 0.0)], [(900, 10500)])
	assert summary["trigger_pauses"] == []
	all_right(summary, got, pulses)
