"""
What a red team broke in campy-align's placing of a camera that was unplugged and plugged back in (campy/replug.py), on 28
December 2026, before its pull request (olinesn/campy#855) was ready: each break kept as the test that proved it, beside
the cases it tried that held. Not here: a camera whose frames take about a period longer to arrive once it is back (another
USB port), which nothing in the files tells from a pulse more (docs/sync.md).
"""

import csv

import numpy as np
import pytest

import test_triggercheck as made
from campy import align
from test_align import HOST0
from test_align_replug import US, PC_PPM, replugged, record, timeline, triggers


def closed(root, *names):
	# metadata.csv of a recording that closed has the camera's totals
	for n in names:
		frames = np.load(root / n / "frametimes.npy").shape[1]
		with open(root / n / "metadata.csv", "a", newline="") as f:
			csv.writer(f, quoting=csv.QUOTE_ALL).writerow(["totalFrames", frames])


def stall(root, name, at, seconds, each=2e-4):
	"""The computer held up from at (s from the first pulse) for some seconds: the frames meanwhile are read as it goes on."""
	path = root / name / "hosttimes.npy"
	h = np.load(path)
	free = HOST0 + int((at + seconds) * 1e9)
	inside = np.flatnonzero((h >= HOST0 + int(at * 1e9)) & (h < free))
	h[inside] = free + (np.arange(len(inside)) * each * 1e9).astype(np.int64)
	np.save(path, np.maximum.accumulate(h))


def run(root):
	return align.Run(str(root), log=lambda *_: None)["cameras"]


def checks(cams):
	return {n: (c["trigger_check"], c.get("trigger_check_why")) for n, c in cams.items() if "trigger_check" in c}


def off(root, name, places, true):
	return sorted({g - true[p] for p, g in triggers(root, name, places).items()})


# ------------------------------------------------------------------ the simulator itself

def test_right_cases_pass(tmp_path):
	pulses = record(tmp_path, "external", [(18000, 0.0)], ())
	places = {n: np.arange(1, 18001) for n in ("CamA", "CamC")}
	for i, n in enumerate(places):
		made.camera(tmp_path, n, pulses, ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM)
	places["CamB"] = replugged(tmp_path, "CamB", pulses, [(6000, 6900)])
	closed(tmp_path, *places)
	for n in places:
		stall(tmp_path, n, 200.0, 3.0)
	cams = run(tmp_path)
	assert {c[0] for c in checks(cams).values()} == {"passed"}, checks(cams)
	assert {n: off(tmp_path, n, p, timeline(pulses)) for n, p in places.items()} == {n: [0] for n in places}


# ------------------------------------------------------------------ a wrong or unfounded "passed"

@pytest.mark.parametrize("kind", ["external", "arduino"])
@pytest.mark.parametrize("wander", [2.0, -2.0])
def test_counted_by_a_camera_that_is_itself_unconfirmed(tmp_path, kind, wander):
	# Two sessions 3 h apart; CamB unplugged in the first, back in the second. CamA's clock ran `wander` millionths
	# different over the pause (triggercheck.LONG_PAUSE_S: a millionth or two)
	step = US
	start = round(3 * 3600 / step) * step
	pulses = record(tmp_path, kind, [(18000, 0.0), (18000, start)], ("CamA", "CamB"))
	made.camera(tmp_path, "CamA", pulses, pc_ppm=PC_PPM)
	path = tmp_path / "CamA" / "frametimes.npy"
	f = np.load(path)
	f[1, 18000:] += (pulses[18000] - pulses[17999]) * wander * 1e-6
	np.save(path, f)
	places = replugged(tmp_path, "CamB", pulses, [(15000, 20000)])
	closed(tmp_path, "CamA", "CamB")
	cams = run(tmp_path)
	wrong = off(tmp_path, "CamB", places, timeline(pulses))
	assert cams["CamA"]["trigger_check"] == "unconfirmed"
	assert cams["CamB"]["trigger_check"] == "unconfirmed", (wrong, checks(cams), cams["CamB"].get("unplugged"))


@pytest.mark.parametrize("kind", ["external", "arduino", "pico", "box", "ratcam"])
@pytest.mark.parametrize("back_s", [1.5, 2.5])
@pytest.mark.parametrize("held", [2.0, 3.0, 4.0])
def test_back_near_the_end_while_the_computer_is_held_up(tmp_path, kind, back_s, held):
	pulses = record(tmp_path, kind, [(18000, 5.0 if kind == "pico" else 0.0)], ("CamA", "CamB", "CamC"))
	places = {n: np.arange(1, 18001) for n in ("CamA", "CamC")}
	for i, n in enumerate(places):
		made.camera(tmp_path, n, pulses, ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM)
	back = 18000 - int(back_s * 60)
	places["CamB"] = replugged(tmp_path, "CamB", pulses, [(back - 900, back)])
	closed(tmp_path, *places)
	for n in places:
		stall(tmp_path, n, pulses[back - 1] - 0.3, held)
	cams = run(tmp_path)
	got = {n: off(tmp_path, n, p, timeline(pulses)) for n, p in places.items() if cams[n]["aligned"]}
	assert all(cams[n]["trigger_check"] == "passed" for n in ("CamA", "CamC")), checks(cams)
	assert cams["CamB"]["trigger_check"] != "refused", checks(cams)
	assert cams["CamB"]["trigger_check"] == "unconfirmed" or got["CamB"] == [0], (got["CamB"], checks(cams), cams["CamB"].get("unplugged"))


def test_a_loose_cable_and_a_held_up_computer(tmp_path):
	# Back for 2 s in the middle of the recording, all of it while the computer was held up, and gone again
	pulses = record(tmp_path, "external", [(18000, 0.0)], ())
	places = {"CamA": np.arange(1, 18001)}
	made.camera(tmp_path, "CamA", pulses, pc_ppm=PC_PPM)
	places["CamB"] = replugged(tmp_path, "CamB", pulses, [(6000, 6600), (6719, 7400)])
	closed(tmp_path, *places)
	for n in places:
		stall(tmp_path, n, pulses[6599] - 0.3, 2.6)
	cams = run(tmp_path)
	got = {n: off(tmp_path, n, p, timeline(pulses)) for n, p in places.items()}
	assert cams["CamB"]["trigger_check"] == "unconfirmed" or got["CamB"] == [0], (got, checks(cams), cams["CamB"].get("unplugged"))


@pytest.mark.parametrize("cams", [1, 2])
@pytest.mark.parametrize("pc_ppm", [50.0, -50.0])
@pytest.mark.parametrize("bouts", [[(600, 5.0), (600, 305.0)], [(600, 5.0), (600, 605.0)], [(433, 5.0), (1259, 521.3)]])
def test_every_camera_unplugged_from_one_of_the_picos_bouts_to_the_next(tmp_path, monkeypatch, cams, pc_ppm, bouts):
	# A hub (or the only camera) unplugged after a first bout of 10 to 15 s, back a little into the second
	pulses = record(tmp_path, "pico", bouts, ())
	places = {}
	for i in range(cams):
		c = "Cam{}".format(i)
		places[c] = replugged(tmp_path, c, pulses, [(bouts[0][0] - 2, bouts[0][0] + 120 + 20 * i)], ppm=-10.0 - 5 * i, seed=i, others=False,
			pc_ppm=pc_ppm)
	closed(tmp_path, *places)
	said = run(tmp_path)
	true = {i: int(k) + 1 for i, k in enumerate(np.rint(pulses * made.FPS), 1)}
	got = {c: off(tmp_path, c, p, true) for c, p in places.items() if said[c]["aligned"]}
	assert all(said[c]["trigger_check"] == "unconfirmed" or got[c] == [0] for c in places), (got, checks(said), said["Cam0"].get("unplugged"))


@pytest.mark.parametrize("pc_ppm", [50.0, -50.0])
@pytest.mark.parametrize("bouts", [[(600, 5.0), (600, 305.0)], [(600, 5.0), (600, 605.0)], [(433, 5.0), (1259, 521.3)]])
def test_the_same_frames_of_a_camera_that_was_never_unplugged(tmp_path, pc_ppm, bouts):
	# The test above's control: the same frames missed, its clock its own all along
	pulses = record(tmp_path, "pico", bouts, ())
	at = np.r_[0:bouts[0][0] - 2, bouts[0][0] + 119:len(pulses)]
	made.camera(tmp_path, "Cam0", pulses[at], ppm=-10.0, pc_ppm=pc_ppm)
	closed(tmp_path, "Cam0")
	said = run(tmp_path)
	true = {i: int(k) + 1 for i, k in enumerate(np.rint(pulses * made.FPS), 1)}
	got = off(tmp_path, "Cam0", at + 1, true)
	assert said["Cam0"]["trigger_check"] == "unconfirmed" or got == [0], (got, checks(said))


def test_two_uneven_pauses_one_of_them_while_a_camera_was_gone(tmp_path):
	# CamA rounds two pauses of 600.45 and 900.15 periods together (600 and 901), CamB, there for the first, its own way
	half = [0.0]
	for n, gap in ((3000, 600.45), (3000, 900.15)):
		half.append(half[-1] + (n - 1 + gap) * US)
	bouts = [(3000, s) for s in half]
	for name, gone in (("without", []), ("with", [(5500, 6500)])):
		root = tmp_path / name
		root.mkdir()
		pulses = record(root, "external", bouts, ())
		made.camera(root, "CamA", pulses, pc_ppm=PC_PPM)
		replugged(root, "CamB", pulses, gone)
		closed(root, "CamA", "CamB")
		cams = run(root)
		assert cams["CamA"]["trigger_check"] == "passed", (name, checks(cams), cams["CamB"].get("unplugged"))


@pytest.mark.parametrize("kind", ["external", "arduino", "box"])
@pytest.mark.parametrize("minutes", [2, 5, 10])
@pytest.mark.parametrize("pc_ppm", [30.0, -30.0])
def test_unplugged_before_its_first_frame(tmp_path, kind, minutes, pc_ppm):
	# campy is grabbing, the trigger isn't running yet; CamB is unplugged, the trigger starts, CamB is back minutes later:
	# campy numbers its first frame as the others' (Resume with no frame before)
	n = 15 * 3600
	first = minutes * 3600
	pulses = np.arange(n) * US
	names = ("CamA", "CamB", "CamC")
	ready = names if kind != "external" else ()
	if kind == "arduino":
		made.arduino_record(tmp_path, pulses, ready)
	elif kind == "box":
		made.box_record(tmp_path, pulses, ready, pc_ppm=pc_ppm)
	places = {c: np.arange(1, n + 1) for c in ("CamA", "CamC")}
	for i, c in enumerate(places):
		made.camera(tmp_path, c, pulses, ppm=-pc_ppm + 5 * i, seed=i, pc_ppm=pc_ppm)
	made.camera(tmp_path, "CamB", pulses[first - 1:], ppm=-pc_ppm, seed=5, pc_ppm=pc_ppm, first=first)
	places["CamB"] = np.arange(first, n + 1)
	with open(tmp_path / "CamB" / "metadata.csv", "a", newline="") as f:
		csv.writer(f, quoting=csv.QUOTE_ALL).writerow(["cameraReconnects", [[0, first, minutes * 60.0, 0.0]]])
	closed(tmp_path, *places)
	cams = run(tmp_path)
	got = {c: off(tmp_path, c, p, timeline(pulses)) for c, p in places.items() if cams[c]["aligned"]}
	assert cams["CamB"]["trigger_check"] == "unconfirmed" or got.get("CamB") == [0], (got, checks(cams), cams["CamB"])


# ------------------------------------------------------------------ good cameras

@pytest.mark.parametrize("kind", ["external", "arduino", "box", "pico"])
@pytest.mark.parametrize("held", [0.5, 1.2, 3.0])
def test_a_killed_recording_whose_computer_was_held_up_once(tmp_path, kind, held):
	# No camera was unplugged. The computer stood still for a moment, minutes before; then the recording was killed
	pulses = record(tmp_path, kind, [(18000, 5.0 if kind == "pico" else 0.0)], ("CamA", "CamB", "CamC"))
	for i, n in enumerate(("CamA", "CamB", "CamC")):
		made.camera(tmp_path, n, pulses, ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM)
		stall(tmp_path, n, 150.003, held)
	cams = run(tmp_path)
	got = {n: off(tmp_path, n, np.arange(1, 18001), timeline(pulses)) for n in cams if n != "Eye" and cams[n]["aligned"]}
	assert {c[0] for c in checks(cams).values()} == {"passed"}, (got, checks(cams), [c.get("unplugged") for c in cams.values()])


@pytest.mark.parametrize("kind", ["external", "arduino"])
def test_a_killed_recording_whose_computer_was_held_up_as_it_ended(tmp_path, kind):
	pulses = record(tmp_path, kind, [(18000, 0.0)], ("CamA", "CamB", "CamC"))
	for i, n in enumerate(("CamA", "CamB", "CamC")):
		made.camera(tmp_path, n, pulses, ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM)
		stall(tmp_path, n, pulses[-1] - 2.0, 3.0)
	cams = run(tmp_path)
	got = {n: off(tmp_path, n, np.arange(1, 18001), timeline(pulses)) for n in cams if cams[n]["aligned"]}
	assert set(map(tuple, got.values())) == {(0,)}, (got, checks(cams))


@pytest.mark.parametrize("kind", ["external", "arduino"])
@pytest.mark.parametrize("fps", [60, 200])
def test_a_killed_recording_whose_camera_lost_frames_as_the_computer_was_busy(tmp_path, monkeypatch, kind, fps):
	# CamB's frames were dropped for 1.5 s (its encoder stood still), and those just before were read 0.5 s late in all
	monkeypatch.setattr(made, "FPS", fps)
	n = 300 * fps
	pulses = np.arange(n) * round(1e6 / fps) * 1e-6
	if kind == "arduino":
		made.arduino_record(tmp_path, pulses, ("CamA", "CamB", "CamC"))
	for i, c in enumerate(("CamA", "CamB", "CamC")):
		made.camera(tmp_path, c, pulses, ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM, fps=fps)
		stall(tmp_path, c, 150.0, 1.7)
	keep = np.ones(n, bool)
	a = 150 * fps + int(0.1 * fps)
	keep[a:a + int(1.5 * fps)] = False
	for f in ("frametimes.npy", "hosttimes.npy"):
		x = np.load(tmp_path / "CamB" / f)
		np.save(tmp_path / "CamB" / f, x[..., keep])
	cams = run(tmp_path)
	assert cams["CamB"]["trigger_check"] == "passed" and "unplugged" not in cams["CamB"], checks(cams)


@pytest.mark.parametrize("kind", ["external", "arduino"])
@pytest.mark.parametrize("minutes", [2, 5, 10, 30])
@pytest.mark.parametrize("good", [("CamA",), ("CamA", "CamC")], ids=["two", "three"])
def test_a_killed_recording_with_a_replug_and_no_pause(tmp_path, kind, minutes, good):
	# No camera ever missed a pulse. campy's boards make 60.0024 fps for 60, so campy's step falls short
	n = 40 * 3600
	pulses = record(tmp_path, kind, [(n, 0.0)], (*good, "CamB"))
	places = {c: np.arange(1, n + 1) for c in good}
	for i, c in enumerate(places):
		made.camera(tmp_path, c, pulses, ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM)
	places["CamB"] = replugged(tmp_path, "CamB", pulses, [(7200, 7200 + minutes * 3600)], say=False)
	cams = run(tmp_path)
	got = {c: off(tmp_path, c, p, timeline(pulses)) for c, p in places.items() if cams[c]["aligned"]}
	assert all(cams[c]["trigger_check"] == "passed" for c in good), (got, checks(cams))
	assert cams["CamB"]["trigger_check"] == "unconfirmed" or got.get("CamB") == [0], (got, checks(cams))


@pytest.mark.parametrize("dropped", ["before", "after", "both"])
@pytest.mark.parametrize("kind", ["external", "arduino", "pico"])
def test_a_killed_recording_whose_camera_lost_frames_beside_the_replug(tmp_path, kind, dropped):
	# campy dropped the last frames before the camera was gone, or the first after: its step isn't campy's exact one. Across a
	# pause of the trigger, 30 s of frames in all (an architect's review of the same pull request)
	step = US if kind != "pico" else 1 / 60
	pulses = record(tmp_path, kind, [(900, 5.0), (900, 5.0 + 2100 * step)], ("CamA", "CamB", "CamC"))
	places = {n: np.arange(1, 1801) for n in ("CamA", "CamC")}
	for i, n in enumerate(places):
		made.camera(tmp_path, n, pulses, ppm=20 - 15 * i, seed=i, pc_ppm=PC_PPM)
	at = replugged(tmp_path, "CamB", pulses, [(800, 1000)], say=False)
	keep = np.ones(len(at), bool)
	if dropped != "after":
		keep[795:800] = False
	if dropped != "before":
		keep[800:804] = False
	for f in ("frametimes.npy", "hosttimes.npy"):
		np.save(tmp_path / "CamB" / f, np.load(tmp_path / "CamB" / f)[..., keep])
	places["CamB"] = at[keep]
	cams = run(tmp_path)
	got = {n: off(tmp_path, n, p, timeline(pulses)) for n, p in places.items() if cams[n]["aligned"]}
	assert cams["CamB"]["trigger_check"] == "unconfirmed" or got["CamB"] == [0], (got, checks(cams))
	assert all(cams[n]["trigger_check"] == "passed" and got[n] == [0] for n in ("CamA", "CamC")), (got, checks(cams))
