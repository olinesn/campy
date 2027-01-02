"""
campy-align on a recording that was killed, whose cameras' replugs.csv says each time one was unplugged (campy/replugnotes.py):
it goes by that, and guesses nothing. One from before campy wrote that file is judged as it was (test_align_replug*.py).
"""

import csv
import json
import os
import time

import numpy as np
import psutil
import pytest

import test_triggercheck as made
from campy import align, newfiles, replugnotes
from test_align import aligned
from test_align_replug import (CASES, PC_PPM, RECORDS, US, all_right, numbered_clip, pauses_of, record, replugged, shown, timeline,
	triggers)
from test_align_replug_breaks import checks, closed, off, stall
from test_watch_acquire import Session, Start, service # noqa: F401 (a fixture)


def note(root, name, *replugs):
	"""A camera's replugs.csv, by campy's own writer: its sign, and (last frame before, first after or None for not back) each."""
	notes = replugnotes.Notes(str(root / name), name)
	notes.Begin()
	for last, first in replugs:
		notes.Gone(last)
		if first is not None:
			notes.Back(last, first, (first - last) / 60, 0.25)
	notes.Close()
	assert notes.error is None


def run(root):
	return align.Run(str(root), log=lambda *_: None)["cameras"]


def passed(root, cams, places, pulses):
	"""Every camera passed, with every frame on its pulse."""
	assert {c: cams[c]["trigger_check"] for c in places} == dict.fromkeys(places, "passed"), checks(cams)
	assert {c: off(root, c, p, timeline(pulses)) for c, p in places.items()} == dict.fromkeys(places, [0])


# ------------------------------------------------------------------ as in a recording that closed

@pytest.mark.parametrize("good", [("CamA", "CamC"), ("CamA",)], ids=["three cameras", "two cameras"])
@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("kind", RECORDS)
def test_a_killed_recording_with_its_notes_is_as_one_that_closed(tmp_path, kind, case, good):
	bouts, gone = CASES[case]
	if kind == "box" and len(bouts) > 1:
		pytest.skip("the box's board makes no bouts")
	said = []
	for how in ("closed", "killed"):
		root = tmp_path / how
		root.mkdir()
		pulses = record(root, kind, pauses_of(bouts, kind), (*good, "CamB"))
		for i, n in enumerate(good):
			made.camera(root, n, pulses, ppm=20.0 - 15 * i, seed=i, pc_ppm=PC_PPM)
			note(root, n)
		places = replugged(root, "CamB", pulses, gone, say=how == "closed", notes=True)
		if how == "closed":
			closed(root, *good, "CamB")
		summary = align.Run(str(root), log=lambda *_: None)
		all_right(summary, {n: triggers(root, n, p) for n, p in dict({g: np.arange(1, len(pulses) + 1) for g in good}, CamB=places).items()},
			pulses)
		assert len(summary["cameras"]["CamB"]["unplugged"]) == len(gone)
		assert not any("replugs.csv" in w for c in summary["cameras"].values() for w in c["warnings"])
		said.append({n: (c["unplugged"] if "unplugged" in c else None, c["start_from"], c["warnings"]) for n, c in summary["cameras"].items()})
	assert said[0] == said[1]


# ------------------------------------------------------------------ no note: never unplugged

@pytest.mark.parametrize("kind", ["external", "arduino"])
@pytest.mark.parametrize("names", [("CamA", "CamC"), ("CamA", "CamB", "CamC")], ids=["two good cameras", "three good cameras"])
@pytest.mark.parametrize("other", ["none", "stopped after 3 frames", "stopped after 50 frames", "40 frames a second, refused", "without arrival times"])
def test_first_frames_that_campy_dropped_are_no_replug(tmp_path, kind, names, other):
	# Every good camera's first saved frame is number 31, beside one that has a frame 1 and can place nobody: without the notes,
	# each good one may have been unplugged before its first frame, and is unconfirmed (a red team, 2 January 2027)
	pulses = record(tmp_path, kind, [(18000, 0.0)], names)
	places = dict.fromkeys(names, np.arange(31, 18001))
	for i, (c, p) in enumerate(places.items()):
		made.camera(tmp_path, c, pulses[p - 1], ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM, first=31)
		note(tmp_path, c)
	if other.startswith("stopped"):
		made.camera(tmp_path, "CamD", pulses[:int(other.split()[2])], seed=8, pc_ppm=PC_PPM)
	elif other.startswith("40"):
		made.camera(tmp_path, "CamD", np.arange(0, pulses[-1], 1 / 40), seed=8, pc_ppm=PC_PPM)
	elif other.startswith("without"):
		made.camera(tmp_path, "CamD", pulses, seed=8, pc_ppm=PC_PPM, host=False)
	if other != "none":
		note(tmp_path, "CamD")
	passed(tmp_path, run(tmp_path), places, pulses)


@pytest.mark.parametrize("signed", [True, False])
def test_an_only_camera_whose_frames_came_late_was_never_unplugged(tmp_path, signed):
	# At 200 frames a second, a camera's own steps can be campy's exactly; here one is, over 1.5 s that nothing was read, and its
	# frames come 0.15 s later from there on. By its frame times alone that is a replug as well as not
	n, step = 12000, 1 / 200
	made.camera(tmp_path, "CamA", np.delete(np.arange(n), np.arange(5000, 5300)) * step, ppm=0.0, jitter_s=0.0, fps=200)
	frames = np.load(tmp_path / "CamA" / "frametimes.npy")
	frames[0][5000:] += 300 # campy dropped them
	np.save(tmp_path / "CamA" / "frametimes.npy", frames)
	h = np.load(tmp_path / "CamA" / "hosttimes.npy")
	h[5000:] += 150_000_000
	np.save(tmp_path / "CamA" / "hosttimes.npy", h)
	if signed:
		note(tmp_path, "CamA")
	cam = run(tmp_path)["CamA"]
	assert ("unplugged" in cam) == (not signed), cam
	if signed:
		assert [int(r["trigger"]) for r in aligned(tmp_path, "CamA")] == frames[0].astype(int).tolist()


# ------------------------------------------------------------------ cameras lost together

@pytest.mark.parametrize("before", [6000, 0], ids=["as they recorded", "before their first frame"])
@pytest.mark.parametrize("left", [True, False], ids=["one camera stays", "none stays"])
@pytest.mark.parametrize("pause_s", [0.0, 7.0083])
def test_two_cameras_lost_through_one_hub(tmp_path, before, left, pause_s):
	# Back at the same moment, 5 min later, numbered by CamA's frames, or with none left, by their own last frame's time (wrong
	# across the pause). They agree with each other whether they are right or wrong: only the camera that stayed can say
	n, back = 36000, before + 18000
	bouts = [(before + 9000, 0.0), (n - before - 9000, (before + 9000) * US + pause_s)]
	pulses = record(tmp_path, "external", bouts, ())
	places = {}
	if left:
		made.camera(tmp_path, "CamA", pulses, seed=1, pc_ppm=PC_PPM)
		note(tmp_path, "CamA")
		places["CamA"] = np.arange(1, n + 1)
	for i, c in enumerate(("CamB", "CamC")):
		if before:
			places[c] = replugged(tmp_path, c, pulses, [(before, back)], ppm=-15.0 + 20 * i, seed=i, others=left, say=False, notes=True)
		else:
			number = back if left else int(round(pulses[back - 1] / US)) + 1 - (0 if pause_s == 0 else 420)
			made.camera(tmp_path, c, pulses[back - 1:], ppm=-15.0 + 20 * i, seed=i, pc_ppm=PC_PPM, first=number)
			note(tmp_path, c, (0, number))
			places[c] = np.arange(back, n + 1)
	cams = run(tmp_path)
	if left:
		passed(tmp_path, cams, {c: places[c] for c in ("CamB", "CamC")}, pulses)
		assert cams["CamA"]["trigger_check"] == "passed"
		return
	for c in ("CamB", "CamC"):
		assert cams[c]["trigger_check"] == "unconfirmed" or before and pause_s == 0 and off(tmp_path, c, places[c], timeline(pulses)) == [0], \
			checks(cams)


# ------------------------------------------------------------------ notes that are not whole

def killed_with(tmp_path, **more):
	pulses = record(tmp_path, "external", [(18000, 5.0)], ())
	for i, c in enumerate(("CamA", "CamC")):
		made.camera(tmp_path, c, pulses, seed=i, pc_ppm=PC_PPM)
		note(tmp_path, c)
	at = replugged(tmp_path, "CamB", pulses, [(6000, 6900)], say=False, **more)
	return pulses, {"CamA": np.arange(1, 18001), "CamC": np.arange(1, 18001), "CamB": at}


def tail(root, name, cut=None, add=b""):
	# The last line of a camera's replugs.csv cut to some of its bytes, or something after it
	path = root / name / newfiles.REPLUGS_FILE
	lines = path.read_bytes().splitlines(keepends=True)
	path.write_bytes(b"".join(lines[:-1]) + lines[-1][:cut] + add)


@pytest.mark.parametrize("cut", [0, 4, -1])
def test_gone_without_back_is_where_its_next_frame_is(tmp_path, cut):
	# The disk took "gone" and never the whole of "back", and its frames went on
	pulses, places = killed_with(tmp_path, notes=True)
	tail(tmp_path, "CamB", cut)
	cams = run(tmp_path)
	passed(tmp_path, cams, places, pulses)
	assert [(u["last_frame"], u["first_frame"], u["placed_by"]) for u in cams["CamB"]["unplugged"]] == [(6000, 6900, "the other cameras")]


def test_gone_and_not_back_as_the_recording_was_killed(tmp_path):
	pulses = record(tmp_path, "external", [(18000, 5.0)], ())
	for i, (c, n) in enumerate((("CamA", 18000), ("CamC", 18000), ("CamB", 6000))):
		made.camera(tmp_path, c, pulses[:n], seed=i, pc_ppm=PC_PPM)
		note(tmp_path, c, *([(6000, None)] if c == "CamB" else []))
	cams = run(tmp_path)
	passed(tmp_path, cams, {"CamA": np.arange(1, 18001), "CamC": np.arange(1, 18001), "CamB": np.arange(1, 6001)}, pulses)
	assert "unplugged" not in cams["CamB"] and any("had not come back" in w for w in cams["CamB"]["warnings"])


def test_back_whose_frames_never_reached_the_file(tmp_path):
	# Its note is on the disk before they are
	pulses = record(tmp_path, "external", [(18000, 5.0)], ())
	for i, c in enumerate(("CamA", "CamB")):
		made.camera(tmp_path, c, pulses[:6000 if c == "CamB" else None], seed=i, pc_ppm=PC_PPM)
		note(tmp_path, c, *([(6000, 6900)] if c == "CamB" else []))
	cams = run(tmp_path)
	passed(tmp_path, cams, {"CamA": np.arange(1, 18001), "CamB": np.arange(1, 6001)}, pulses)
	assert "unplugged" not in cams["CamB"]


@pytest.mark.parametrize("what", ["damaged", "unreadable"])
def test_notes_that_cannot_be_read_doubt_their_camera_alone(tmp_path, monkeypatch, what):
	pulses, places = killed_with(tmp_path, notes=True)
	if what == "damaged":
		tail(tmp_path, "CamB", add=b"\0\0\0\n")
	else:
		read = replugnotes.Read
		def Read(folder):
			if os.path.basename(folder) == "CamB":
				raise PermissionError(13, "Permission denied")
			return read(folder)
		monkeypatch.setattr(replugnotes, "Read", Read)
	cams = run(tmp_path)
	assert cams["CamB"]["trigger_check"] == "unconfirmed" and "replugs.csv" in cams["CamB"]["trigger_check_why"], checks(cams)
	passed(tmp_path, cams, {c: places[c] for c in ("CamA", "CamC")}, pulses)


def test_a_camera_with_damaged_notes_says_nothing_of_another_ones_replug(tmp_path):
	# It may have been gone itself: the pulses that CamB missed are counted by its own clock then
	pulses = record(tmp_path, "external", [(18000, 5.0)], ())
	made.camera(tmp_path, "CamA", pulses, seed=1, pc_ppm=PC_PPM)
	note(tmp_path, "CamA")
	places = replugged(tmp_path, "CamB", pulses, [(6000, 6900)], say=False, notes=True)
	assert [u["placed_by"] for u in run(tmp_path)["CamB"]["unplugged"]] == ["the other cameras"]
	tail(tmp_path, "CamA", add=b"?\n")
	cams = run(tmp_path)
	assert [u["placed_by"] for u in cams["CamB"]["unplugged"]] == ["its own clock"], cams["CamB"]
	assert cams["CamA"]["trigger_check"] == "unconfirmed" and off(tmp_path, "CamB", places, timeline(pulses)) == [0]


def test_a_good_camera_is_not_held_against_one_with_damaged_notes(tmp_path):
	# CamB was gone while the trigger paused, and the line that said so can't be read: its count is off by the whole pause, and with
	# only two cameras, nothing else would say which of them is right
	pulses = record(tmp_path, "external", [(9000, 5.0), (9000, 5.0 + 9000 * US + 20.0)], ())
	made.camera(tmp_path, "CamA", pulses, seed=1, pc_ppm=PC_PPM)
	note(tmp_path, "CamA")
	replugged(tmp_path, "CamB", pulses, [(8700, 9300)], say=False, notes=True)
	(tmp_path / "CamB" / newfiles.REPLUGS_FILE).write_bytes((replugnotes.SIGN + "\n?\n").encode())
	cams = run(tmp_path)
	assert cams["CamB"]["trigger_check"] == "unconfirmed" and "replugs.csv" in cams["CamB"]["trigger_check_why"], checks(cams)
	passed(tmp_path, cams, {"CamA": np.arange(1, 18001)}, pulses)


@pytest.mark.parametrize("left", [b"", b"campy replu"], ids=["emptied", "no whole sign"])
def test_without_the_sign_a_recording_is_judged_as_before(tmp_path, left):
	# A file that campy emptied because the disk would take no note, or never finished: as with no file at all
	said = []
	for i, content in enumerate((None, left)):
		root = tmp_path / str(i)
		root.mkdir()
		killed_with(root)
		for c in ("CamA", "CamB", "CamC"):
			(root / c / newfiles.REPLUGS_FILE).unlink(missing_ok=True)
			if content is not None:
				(root / c / newfiles.REPLUGS_FILE).write_bytes(content)
		said.append((json.dumps(run(root), sort_keys=True), [aligned(root, c) for c in ("CamA", "CamB", "CamC")]))
	assert said[0] == said[1] and '"placed_by": "the other cameras"' in said[0][0]


# ------------------------------------------------------------------ a recording that closed: metadata.csv says

@pytest.mark.parametrize("notes, doubt, warns", [
	([(6000, 6900)], False, False),
	([], False, True), ([(6000, None)], False, True), # the disk would not take it
	([(6000, 6900), (9000, None)], False, False), # and gone again, as it ended
	([(6000, 6900), (9000, 9500)], True, False), ([(6000, 6800)], True, False),
])
def test_notes_beside_a_metadata_csv_with_its_totals(tmp_path, notes, doubt, warns):
	pulses = record(tmp_path, "external", [(18000, 5.0)], ())
	made.camera(tmp_path, "CamA", pulses, seed=1, pc_ppm=PC_PPM)
	note(tmp_path, "CamA")
	at = replugged(tmp_path, "CamB", pulses, [(6000, 6900)])
	note(tmp_path, "CamB", *notes)
	if notes[1:] == [(9000, None)]: # its frames end there
		for f in ("frametimes.npy", "hosttimes.npy"):
			np.save(tmp_path / "CamB" / f, np.load(tmp_path / "CamB" / f)[..., at <= 9000])
		at = at[at <= 9000]
	closed(tmp_path, "CamA", "CamB")
	cams = run(tmp_path)
	assert cams["CamB"]["trigger_check"] == ("unconfirmed" if doubt else "passed"), checks(cams)
	assert cams["CamA"]["trigger_check"] == "passed" and off(tmp_path, "CamB", at, timeline(pulses)) == [0]
	assert any("replugs.csv" in w and "unconfirmed" not in w for w in cams["CamB"]["warnings"]) == warns, cams["CamB"]["warnings"]


# ------------------------------------------------------------------ the program itself, killed

def test_a_real_recording_killed_after_replugs(tmp_path, service): # noqa: F811 (the fixture)
	# Emulated cameras: Camera1 and Camera2 unplugged at once and back, Camera3 unplugged and not back, Camera4 unplugged before its
	# first frame; then every process killed. Which pulse a frame is of is read from its picture
	names = ["Camera{}".format(c) for c in range(5)]
	for n in names:
		numbered_clip(tmp_path / n / "clip.mp4", 900) # 30 s: no picture twice
	proc = Start(tmp_path, service, names=names, rec=60, faults="1:lost@60+2;2:lost@60+2;3:lost@90;4:lost@0+2", cameraTrigger='"Line0"')
	try:
		deadline, ready = time.monotonic() + 60, False
		while not ready and time.monotonic() < deadline and proc.poll() is None:
			time.sleep(0.2)
			try:
				session = Session(tmp_path)
				ready = all(replugnotes.Read(session / n).replugs[0][1] is not None and np.load(session / n / "frametimes.npy").shape[1] >= rows
					for n, rows in (("Camera1", 150), ("Camera2", 150), ("Camera4", 90))) and replugnotes.Read(session / "Camera3").replugs
			except (ValueError, OSError, EOFError, AttributeError, IndexError):
				pass
	finally:
		family = [proc] + psutil.Process(proc.pid).children(recursive=True) if proc.poll() is None else []
		for p in family:
			try:
				p.kill()
			except psutil.NoSuchProcess:
				pass
		out = proc.communicate(timeout=30)[0]
	assert ready, out
	for n in names:
		with open(session / n / "metadata.csv", newline="") as f:
			assert not {"totalFrames", "cameraReconnects"} & set(dict(csv.reader(f)))
	cams = run(session)
	assert {n: cams[n]["trigger_check"] for n in names} == dict.fromkeys(names, "passed"), (checks(cams), out)
	assert [len(cams[n].get("unplugged", ())) for n in names] == [0, 1, 1, 0, 0]
	for n in names:
		got = np.array([int(r["trigger"]) for r in aligned(session, n)])
		pictures = shown(session / n / "emuclip.mp4")
		both = min(len(got), len(pictures)) # the last frame times and the video's last fragment are not of the same moment
		assert both >= 25 and set((got[:both] - pictures[:both]).tolist()) == {1}, (n, got[:3], pictures[:3])


def test_stalls_and_notes_together(tmp_path):
	# The computer held up for 4 s as the camera came back: the notes say that it was gone, the frames on time say for how long
	pulses, places = killed_with(tmp_path, notes=True)
	for c in places:
		stall(tmp_path, c, pulses[6899] - pulses[0] - 0.3, 4.0)
	passed(tmp_path, run(tmp_path), places, pulses)
