"""
Cameras that moved since they were calibrated (campy/movedcameras.py), and what campy says of it: a new calibration against the
one before (campy-calibrate), a live recording against the calibration it was tracked with (the post step "moved"), and the
yellow box, which then has up to three reasons: a camera that moved, too little of the board, and an old calibration.

Why: on past recordings of an 8-camera box the cameras that had moved were 10 to 77 px off, and the panel had only a small
yellow line, on the calibration's age (29 December 2026). The cameras here are made up, so how far each moved is known; the
animals are tracked by campy's own Tracker, with the calibration that is wrong by then.
"""

import datetime, functools, json, os, types

import numpy as np
import pytest

from campy import calibrate, endsummary, live, manifest, movedcameras, panel, pose3d, post, session
from test_cagegrid import write_calibration
from test_calibrate_refused import All, Log, Recorded, calibrat3 # noqa: F401 (calibrat3: a fixture)
from test_calibration_doubt import NOON, SHORT, TITLE, rig # noqa: F401 (rig: a fixture)
from test_panel import home, page_functions, run_node # noqa: F401 (home: a fixture)
from test_pose3d import animal, look_at, observe

NAMES = ["Camera{}".format(i) for i in range(8)]


def Rig(n=8):
	"""n cameras around a box of 40 cm, 60 to 80 cm away, no two alike: their lens centres are off the pictures' middle."""
	rng = np.random.default_rng(5)
	cams = []
	for i in range(n):
		a, up = 2 * np.pi * i / n + 0.2, [35, 60, 30, 75][i % 4]
		at = rng.uniform(620, 780) * np.array([np.cos(a) * np.cos(np.radians(up)), np.sin(a) * np.cos(np.radians(up)), np.sin(np.radians(up))])
		c = look_at(NAMES[i], at, target=rng.uniform(-25, 25, 3), dist=[rng.uniform(-0.35, -0.2), 0.05, 0.001, -0.001, 0.0])
		K = c.K.copy()
		K[0, 0] = K[1, 1] = rng.uniform(780, 860)
		K[:2, 2] += rng.uniform(-12, 12, 2)
		cams.append(With(c, K=K))
	return cams


def With(c, K=None, R=None, center=None, size=None):
	R, center = c.R if R is None else R, c.center if center is None else np.asarray(center, float)
	return pose3d.Camera(c.name, c.K if K is None else K, c.dist, R, -R @ center, c.size if size is None else size)


def Turned(c, degrees, axis=(0, 1, 0)): # about an axis of its own (y: to the side; z: about where it looks)
	return With(c, R=pose3d.Rodrigues(np.radians(degrees) * np.asarray(axis, float)) @ c.R)


def Pushed(c, mm): # to its own right
	return With(c, center=c.center + mm * c.R[0])


def Recentred(c, px): # the sensor shifted behind the lens, or another part of it read out
	K = c.K.copy()
	K[0, 2] += px
	return With(c, K=K)


def Elsewhere(cams, turn=(0.3, -0.2, 1.1), move=(210.0, -80.0, 45.0), scale=1.0):
	"""The same cameras in another world: every new calibration has its own, wherever its board first lay."""
	R = pose3d.Rodrigues(np.array(turn))
	return [With(c, R=c.R @ R.T, center=scale * R @ c.center + move) for c in cams]


def Remade(cams, seed=1):
	"""The same cameras calibrated again: a little off from before, each in its own way, as two calibrations of a rig are."""
	rng = np.random.default_rng(seed)
	out = []
	for c in cams:
		K = c.K.copy()
		K[0, 0] = K[1, 1] = K[0, 0] * (1 + rng.normal(0, 5e-4))
		out.append(With(c, K=K, R=pose3d.Rodrigues(rng.normal(0, 1e-4, 3)) @ c.R, center=c.center + rng.normal(0, 0.1, 3)))
	return out


def Changed(cams, changes):
	return [changes[i](c) if i in changes else c for i, c in enumerate(cams)]


# ------------------------------------------------------------------ two calibrations

@pytest.mark.parametrize("n", [3, 4, 8])
@pytest.mark.parametrize("changes, px", [
	({}, None),
	({2: lambda c: Turned(c, 0.1)}, (1.0, 2.0)), # f 820 px: 1.4
	({2: lambda c: Turned(c, 1)}, (11, 18)),
	({2: lambda c: Pushed(c, 5)}, (4, 8)),
	({2: lambda c: Recentred(c, 20)}, (19, 21)),
	({2: lambda c: Turned(c, 180)}, (1000, 1700)), # it looks the other way: at most the picture's diagonal
], ids=["none", "0.1 degree", "1 degree", "5 mm", "lens centre", "turned round"])
@pytest.mark.parametrize("scale", [1.0, 1.013])
def test_the_camera_that_moved_between_two_calibrations_is_named(n, changes, px, scale):
	was = Rig(n)
	now = Elsewhere(Remade(Changed(was, changes)), scale=scale)
	found = movedcameras.Compared(now, was)
	if n == 3 and px == (1.0, 2.0): # so small a move, the three can share out between them; it is never put on another camera
		assert found["told"] and found["moved"] in ([], ["Camera2"]), found
		return
	assert found["told"] and found["moved"] == [NAMES[i] for i in changes] and found["one_of"] == [], found
	assert abs(found["scale"] / scale - 1) < 0.002
	for name, camera in found["cameras"].items():
		if name in found["moved"]:
			assert px[0] < camera["px"] < px[1], (name, camera)
			assert abs(np.hypot(camera["x"], camera["y"]) - camera["px"]) < 0.1 * camera["px"]
		else:
			assert camera["moved"] is False and camera["px"] < 0.7, (name, camera)


def test_two_that_moved_at_once_are_both_named_and_no_other():
	was = Rig()
	now = Elsewhere(Remade(Changed(was, {1: lambda c: Turned(c, 1.5), 6: lambda c: Pushed(c, -60)})))
	found = movedcameras.Compared(now, was)
	assert found["moved"] == ["Camera1", "Camera6"] and found["cameras"]["Camera6"]["px"] > 50, found
	assert max(c["px"] for n, c in found["cameras"].items() if n not in found["moved"]) < 0.7


def test_the_whole_rig_moved_together_is_no_camera_that_moved():
	was = Rig()
	assert movedcameras.Compared(Elsewhere(was, turn=(2.0, 1.0, -0.5), move=(1e4, 3e3, -2e3)), was)["moved"] == []


def test_the_order_of_the_cameras_and_one_more_change_nothing():
	was = Rig()
	now = Elsewhere(Changed(was, {3: lambda c: Turned(c, 1)}))
	found = movedcameras.Compared(now[::-1], was[:7])
	assert found["moved"] == ["Camera3"] and set(found["cameras"]) == set(NAMES[:7])


def test_what_two_calibrations_cant_tell_is_said():
	was = Rig()
	two = movedcameras.Compared(was[:2], was[:2])
	assert not two["told"] and two["moved"] == [] and "3 cameras" in two["why"] and "have 2" in two["why"]
	assert "have none" in movedcameras.Compared([look_at("other", (0, 0, 700), up=(0, 1, 0))], was)["why"]
	# Half of them moved, each its own way: nothing says which half
	half = movedcameras.Compared(Changed(was[:4], {0: lambda c: Turned(c, 2), 1: lambda c: Turned(c, -3, (1, 0, 0))}), was[:4])
	assert not half["told"] and half["moved"] == [] and half["one_of"] == [] and "no more than 2 of the 4" in half["why"]
	# Another picture size: its pixels aren't those of before. The others can still be judged
	other = movedcameras.Compared(Changed(was[:5], {4: lambda c: With(c, size=(640, 512))}), was[:5])
	assert other["told"] and other["moved"] == [] and other["cameras"]["Camera4"]["moved"] is None
	assert not movedcameras.Compared(Changed(was[:3], {2: lambda c: With(c, size=(640, 512))}), was[:3])["told"]


def test_with_3_cameras_a_move_that_fits_two_of_them_equally_isnt_pinned_on_one():
	# Camera2 slid straight towards Camera0: Camera0 and Camera2 agree in a smaller world, in which Camera1 is off
	was = Rig(3)
	found = movedcameras.Compared(Changed(was, {2: lambda c: With(c, center=c.center + 0.05 * (was[0].center - c.center))}), was)
	assert found["told"] and found["moved"] == [] and set(found["one_of"]) == {"Camera1", "Camera2"}, found
	assert found["cameras"]["Camera0"]["moved"] is False and found["cameras"]["Camera2"]["moved"] is None


def test_cameras_side_by_side_whose_axes_never_cross():
	was = [look_at(NAMES[i], (150 * i, 0, 800), target=(150 * i, 0, 0), up=(0, 1, 0)) for i in range(4)]
	assert movedcameras.Compared(Elsewhere(was), was)["moved"] == []
	assert movedcameras.Compared(Elsewhere(Changed(was, {1: lambda c: Turned(c, 1)})), was)["moved"] == ["Camera1"]


# ------------------------------------------------------------------ a recording, by its animals

def Walks(sets, animals, seed=3):
	"""Animals' body points (sets, animals, 15, 3), each walking its own loop through all of a 40 cm box."""
	rng = np.random.default_rng(seed)
	t = np.linspace(0, 1, sets)[:, None] + np.arange(animals) / animals
	a, r = 2 * np.pi * t * 3, 150 * np.sqrt(np.abs(np.sin(2 * np.pi * t * 1.3))) + 25
	out = np.empty((sets, animals, 15, 3))
	for s in range(sets):
		for i in range(animals):
			out[s, i] = animal(np.array([r[s, i] * np.cos(a[s, i]), r[s, i] * np.sin(a[s, i]), rng.uniform(0, 5)]), a[s, i] + 1.6)
	return out


def Rows(there, X, noise=3.0, change=None, log=None):
	"""
	campy-live's rows of a recording: the body points X seen by the cameras as they are there (noise px, some points missing),
	tracked by campy's Tracker with calibration's: Rig()'s, wherever the cameras are by now. change(set, keypoints): what the
	model found, changed. log: a live.Log that writes them.
	"""
	sets, animals = X.shape[:2]
	rng, used = np.random.default_rng(1), Rig(len(there))
	tracker = pose3d.Tracker(used, n_animals=animals)
	kind = live.RowType(len(there), animals + 1, 15, animals)
	rows = np.zeros(sets, kind)
	for s in range(sets):
		found, scores, _ = observe(there, X[s], rng, noise=noise, drop_animal=0.05, instances=animals + 1)
		if change is not None:
			change(s, found)
		poses = tracker.Update(found, scores, frame=s + 1)
		if log is None:
			row = rows[s]
			row["frame"], row["keypoints"], row["peak_vals"] = s + 1, found, scores
			row["points3d"], row["members"], row["n_views"] = poses.points3d, poses.members, poses.n_views
		else: # campy-live's own way into the file
			frames = [types.SimpleNamespace(hostTime=s + 1, frameNumber=s + 1, written=0, timeStamp=0.0) for _ in there]
			result = {"keypoints": found, "peak_vals": scores, "centroids": np.nanmedian(found, axis=2)}
			log.Add(log.Row(frames, 0, s + 2, s + 3, result), frames, poses, s + 4)
	return rows


@functools.lru_cache(maxsize=None)
def Tracked(n=8, moves=(), sets=400, animals=2):
	"""Rows with n cameras, of which some moved since: moves ((camera, what, how far), ...)."""
	kinds = {"turned": Turned, "pushed": Pushed, "recentred": Recentred, "rolled": lambda c, by: Turned(c, by, (0, 0, 1))}
	return Rows(Changed(Rig(n), {c: functools.partial(lambda how, by, cam: kinds[how](cam, by), how, by) for c, how, by in moves}),
		Walks(sets, animals))


@pytest.mark.parametrize("n", [4, 8])
@pytest.mark.parametrize("moves, px", [
	((), None),
	(((2, "turned", 1.0),), (10, 19)),
	(((2, "turned", 0.1),), None), # 1.4 px: below what the animals can show, and never said to be a move
	(((2, "pushed", 8.0),), (6, 13)),
	(((2, "recentred", 20.0),), (18, 22)),
	(((2, "turned", 5.0),), (60, 90)),
], ids=["none", "1 degree", "0.1 degree", "8 mm", "lens centre", "5 degrees"])
def test_the_animals_show_which_camera_moved(n, moves, px):
	found = movedcameras.Checked(Tracked(n, moves), Rig(n))
	assert found["told"] and found["one_of"] == []
	assert found["moved"] == (["Camera2"] if px else []), found
	for name, camera in found["cameras"].items():
		assert camera["views"] >= movedcameras.MIN_VIEWS
		if name in found["moved"]:
			assert px[0] < camera["px"] < px[1] and camera["moved"] is True, camera
		else:
			assert camera["moved"] is False and camera["px"] <= 2.5, (name, camera)


@pytest.mark.parametrize("n, moves", [(8, ((1, "turned", 0.9), (3, "pushed", -9.0))), (8, ((1, "turned", 0.9), (3, "turned", 6.0))),
	(8, ((0, "turned", 0.8), (4, "turned", 0.8), (6, "turned", -0.8))), (5, ((1, "turned", 1.2), (3, "turned", -1.0))),
	(6, ((0, "turned", 1.0), (1, "turned", 1.0)))])
def test_several_bad_cameras_dont_blame_the_good_ones(n, moves):
	found = movedcameras.Checked(Tracked(n, moves), Rig(n))
	assert found["moved"] == sorted(NAMES[c] for c, _, _ in moves), found
	assert all(found["cameras"][name]["px"] < 3 for name in found["cameras"] if name not in found["moved"]), found


def test_two_neighbours_that_moved_and_agree_with_one_that_didnt_dont_blame_the_others():
	# One of 600 random rigs: Camera3 and Camera4, 18 and 16 px off, agreed within 4 px with Camera0, which hadn't moved, and
	# Camera1 and Camera2, which hadn't either, were said to have
	there = Changed(Rig(5), {3: lambda c: With(Turned(c, 1, (-0.907, -0.402, -0.128)), center=c.center + (4.42, -2.68, -1.51)),
		4: lambda c: With(Turned(c, -1, (0.57, 0.711, 0.411)), center=c.center + (4.78, 1.0, -4.29))})
	found = movedcameras.Checked(Rows(there, Walks(250, 1, seed=491)), Rig(5))
	assert found["told"] and found["moved"] in ([], ["Camera3", "Camera4"]), found
	assert found["moved"] or set(found["one_of"]) >= {"Camera3", "Camera4"} and found["cameras"]["Camera3"]["moved"] is None, found


def test_with_3_cameras_one_moved_and_not_which():
	assert movedcameras.Checked(Tracked(3), Rig(3))["moved"] == [] and movedcameras.Checked(Tracked(3), Rig(3))["told"]
	for by in (1.5, 6.0): # so far off, too, that live tracking left it out and went on with the other two
		found = movedcameras.Checked(Tracked(3, ((2, "turned", by),)), Rig(3))
		assert found["told"] and found["moved"] == [] and found["one_of"] == NAMES[:3], found
		assert all(c["moved"] is None for c in found["cameras"].values())


def test_half_of_the_cameras_moved_and_not_which():
	found = movedcameras.Checked(Tracked(6, ((0, "turned", 2.0), (2, "turned", -2.0), (4, "pushed", 25.0))), Rig(6))
	assert found["told"] and found["moved"] == [] and len(found["one_of"]) == 6, found


def Biased(s, found): # what the model finds in one camera is always a little to the side: a mouse seen from the front
	found[1, ..., 0] += 2


def Blind(s, found):
	found[3] = np.nan


def Seldom(s, found): # below MIN_VIEWS, though it sees each animal well
	if s % 8:
		found[3] = np.nan


@pytest.mark.parametrize("change, untold", [(Biased, []), (Blind, ["Camera3"]), (Seldom, ["Camera3"])])
def test_what_isnt_a_move(change, untold):
	found = movedcameras.Checked(Rows(Rig(6), Walks(300, 2), change=change), Rig(6))
	assert found["told"] and found["moved"] == [] and found["one_of"] == [], found
	assert [name for name, c in found["cameras"].items() if c["moved"] is None] == untold
	# ... nor does it hide one
	moved = movedcameras.Checked(Rows(Changed(Rig(6), {5: lambda c: Turned(c, 1)}), Walks(300, 2), change=change), Rig(6))
	assert moved["moved"] == ["Camera5"], moved


def test_two_animals_swapped_in_one_camera():
	rows = Tracked(6).copy()
	rows["members"][:, [0, 1], 2] = rows["members"][:, [1, 0], 2]
	found = movedcameras.Checked(rows, Rig(6))
	assert found["told"] and found["moved"] == [] and max(c["px"] for c in found["cameras"].values()) < 2.5, found


def test_an_animal_asleep_for_most_of_it_doesnt_decide():
	# In its corner Camera1 sees its body points 9 px from where the others do: half behind the nest. It walks about for a tenth
	# of the recording
	X = Walks(1000, 1)
	X[100:] = X[99]
	def Behind(s, found):
		if s >= 99:
			found[1, ..., 0] += 9
	found = movedcameras.Checked(Rows(Rig(5), X, change=Behind), Rig(5))
	assert found["told"] and found["moved"] == [], found
	asleep = movedcameras.Checked(Rows(Rig(5), X[100:500], change=Behind), Rig(5))
	assert not asleep["told"] and asleep["moved"] == [] and "in different places" in asleep["why"], asleep


def test_too_little_to_go_by_is_said_and_nothing_else():
	few = movedcameras.Checked(Tracked(8)[:30], Rig())
	assert not few["told"] and few["moved"] == [] and few["why"].startswith("too few animals")
	assert not movedcameras.Checked(Tracked(8)[:0], Rig())["told"]
	empty = Tracked(8).copy()
	empty["keypoints"], empty["points3d"], empty["members"] = np.nan, np.nan, -1
	assert not movedcameras.Checked(empty, Rig())["told"]
	assert "3 cameras" in movedcameras.Checked(Tracked(2, sets=20), Rig(2))["why"]
	assert "2D only" in movedcameras.Checked(np.zeros(5, live.RowType(4, 2, 15)), Rig(4))["why"]
	with pytest.raises(ValueError, match="the log has 8 cameras, and 3 were given"):
		movedcameras.Checked(Tracked(8), Rig(3))


def test_a_long_log_is_only_sampled():
	animals = movedcameras._Animals(np.concatenate([Tracked(8)] * 20), Rig())
	assert len(animals.members) == movedcameras.VIEWS and animals.found.shape[0] == movedcameras.VIEWS


def test_at_most_so_many_of_one_place_spread_over_its_own():
	places = np.array([[0, 0, 0]] * 100 + [[1, 0, 0]] * 5 + [[0, 0, 0]] * 100)
	kept = movedcameras.Spread(places, 20)
	assert (kept[:-10] < 100).sum() == 10 and ((kept >= 100) & (kept < 105)).sum() == 5 and len(kept) == 25
	assert movedcameras.Spread(places[:3], 20).tolist() == [0, 1, 2]


# ------------------------------------------------------------------ a new calibration

def Calibrations(root, *made):
	"""Calibration recordings' folders as campy-calibrate leaves them: made [(name, cameras or None, more of its summary)]."""
	for name, cams, more in made:
		folder = root / name
		folder.mkdir(parents=True)
		if cams is not None:
			write_calibration(str(folder / "calibration.toml"), cams)
		when = datetime.datetime.strptime(name[:19], "%Y-%m-%d_%H-%M-%S").strftime("%Y-%m-%dT%H:%M:%S-05:00")
		(folder / calibrate.SUMMARY).write_text(json.dumps(dict({"id": name[:10], "made": when, "ok": True, "file": "calibration.toml",
			"cameras": {c.name: {"median_px": 0.1} for c in cams or []}}, **more)))
	return root


def test_a_new_calibration_is_compared_with_the_newest_usable_one_before_it(tmp_path):
	was, turned = Rig(4), lambda by: Elsewhere(Changed(Rig(4), {1: lambda c: Turned(c, by)}))
	Calibrations(tmp_path, ("2026-11-09_17-00-00", was, {}), ("2026-11-24_17-07-20", turned(0.5), {}),
		("2026-11-25_09-00-00", was, {"ok": False, "refused": True, "file": calibrate.REFUSED}), # refused
		("2026-11-26_09-00-00", was, {"cameras": {"Camera0": {"median_px": 7.0}}}), # over 1 px, from before those were refused
		("2026-11-27_09-00-00", was[:3], {}), ("2026-11-28_09-00-00", None, {}), # other cameras; its file gone
		("2026-12-03_09-00-00", turned(1.0), {}), ("2026-12-04_09-00-00", turned(3.0), {}))
	since = calibrate.MovedSince(str(tmp_path / "2026-12-03_09-00-00"))
	assert since["moved"] == ["Camera1"] and since["calibration"] == str(tmp_path / "2026-11-24_17-07-20" / "calibration.toml")
	px = since["cameras"]["Camera1"]["px"]
	assert 5 < px < 10
	assert calibrate.MovedText(since) == "Camera1 has moved since the calibration of 24 Nov 5:07 PM ({:.1f} px). This calibration has " \
		"it right, but recordings tracked with that one since may be affected. Tell the person in charge of the rig: the camera's mount " \
		"may be loose. If you tighten or move it now, record the calibration again".format(px)
	assert calibrate.MovedSince(str(tmp_path / "2026-11-09_17-00-00")) is None # the first one
	same = calibrate.MovedSince(str(tmp_path / "2026-11-24_17-07-20"))
	assert same["told"] and same["moved"] == ["Camera1"] and calibrate.MovedText(None) == ""


def test_a_doubtful_calibration_isnt_taken_for_proof(tmp_path):
	Calibrations(tmp_path, ("2026-11-09_17-00-00", Rig(4), {"coverage": SHORT}), ("2026-11-10_17-00-00", Changed(Rig(4), {
		1: lambda c: Turned(c, 1), }), {}))
	text = calibrate.MovedText(calibrate.MovedSince(str(tmp_path / "2026-11-10_17-00-00")))
	assert "Camera1 has moved" in text and "unless that is an error of the calibrations: the earlier one may have seen too little" in text


def Toml(cams):
	import tempfile
	with tempfile.TemporaryDirectory() as folder:
		write_calibration(os.path.join(folder, "c.toml"), cams)
		with open(os.path.join(folder, "c.toml")) as f:
			return f.read()


def test_the_calibrate_step_keeps_and_says_which_camera_moved(tmp_path, calibrat3): # noqa: F811
	root = Calibrations(tmp_path / "calibrations", ("2026-11-24_17-07-20", Rig(3), {}))
	folder = Recorded(root / "2026-12-03_09-00-00_calibration", {name: All(20) for name in NAMES[:3]})
	options = {"calibrate": {"calibrat3": calibrat3.folder}}
	calibrat3.toml = Toml(Elsewhere(Changed(Rig(3), {1: lambda c: Turned(c, 1, (1, 0, 0))})))
	details = {}
	state, text = post.StepCalibrate(folder, options, Log(), details=details)
	assert state == "done" and "Camera1 has moved since the calibration of 24 Nov 5:07 PM (" in text and details == {"level": "warn"}, text
	summary = calibrate.ReadSummary(folder)
	assert summary["ok"] and summary["moved_since"]["moved"] == ["Camera1"]
	doubt = calibrate.DoubtOf(os.path.join(folder, "calibration.toml"), datetime.datetime(2026, 12, 3, 20).astimezone()) # that evening
	assert doubt is None # the new one is right about it
	calibrat3.toml, details = Toml(Elsewhere(Rig(3))), {}
	assert "moved" not in post.StepCalibrate(folder, options, Log(), details=details)[1] and details == {}
	# A calibration it can't read, or can't compare, is as good as any other
	calibrat3.toml = None
	log = Log()
	state, text = post.StepCalibrate(folder, options, log)
	assert state == "done" and "moved" not in text and calibrate.ReadSummary(folder)["ok"]
	assert any("whether a camera moved since the calibration before it can't be told: KeyError" in line for line in log.said)


@pytest.mark.parametrize("n, moved", [(4, (1, 2)), (5, (0, 1, 3)), (8, (0, 2, 4, 6))], ids=["2 of 4", "3 of 5", "4 of 8"])
def test_the_calibrate_step_isnt_green_when_half_of_the_cameras_moved(tmp_path, calibrat3, n, moved): # noqa: F811
	# It can't be told which, and only logs/post.log said so: with one camera that moved the line was yellow, with four green
	how = [lambda c: Turned(c, 2), lambda c: Pushed(c, 30), lambda c: Turned(c, -3, (1, 0, 0)), lambda c: Turned(c, 1.5, (1, 1, 0))]
	root = Calibrations(tmp_path / "calibrations", ("2026-11-24_17-07-20", Rig(n), {"coverage": SHORT}))
	folder = Recorded(root / "2026-12-03_09-00-00_calibration", {name: All(20) for name in NAMES[:n]})
	calibrat3.toml, details = Toml(Elsewhere(Remade(Changed(Rig(n), {c: how[i] for i, c in enumerate(moved)})))), {}
	state, text = post.StepCalibrate(folder, {"calibrate": {"calibrat3": calibrat3.folder}}, Log(), details=details)
	assert state == "done" and details == {"level": "warn"} and "several cameras have moved, or one of the two calibrations is wrong" in text
	assert "no more than {} of the {} cameras agree".format(n - len(moved), n) in text and "the earlier one may have seen too little" in text


def test_the_first_calibration_says_nothing_of_the_one_before_it(tmp_path, calibrat3): # noqa: F811
	# There is none: one that can't be read (KeyError here) isn't "can't be told whether a camera moved" since it
	folder = Recorded(tmp_path / "data" / "2026-12-03_09-00-00_calibration", {name: All(20) for name in NAMES[:3]})
	calibrat3.toml, log = None, Log()
	assert post.StepCalibrate(folder, {"calibrate": {"calibrat3": calibrat3.folder}}, log)[0] == "done"
	assert not any("camera moved since" in line for line in log.said) and calibrate.ReadSummary(folder)["moved_since"] is None


# ------------------------------------------------------------------ a recording's folder

def Recording(tmp_path, calibration, moves=(), n=4, name="2026-12-10_17-29-15", began="2026-12-10T17:29:20-05:00", sets=300,
		text=True):
	"""
	A recording tracked with calibration (Rig(n)'s), as campy-live leaves it: its log by its own Log, campy-live-session.json by
	its own SessionFile, and its summary's names.
	"""
	folder = tmp_path / name
	folder.mkdir()
	(folder / "session.json").write_text("{}")
	out = str(folder / "campy-live")
	log = live.Log(out + ".npy", n, 3, 15, 30, animals3d=2)
	kinds = {"turned": Turned, "pushed": Pushed}
	Rows(Changed(Rig(n), {c: functools.partial(lambda how, by, cam: kinds[how](cam, by), how, by) for c, how, by in moves}),
		Walks(sets, 2), log=log)
	log.Close()
	args = live.Parser().parse_args(["--cameras", str(n), "--calibration", str(calibration)])
	writer = live.SessionFile.__new__(live.SessionFile)
	writer.recording, writer.extra = str(folder), {}
	facts = types.SimpleNamespace(Get=lambda: {"models": {}, "campy": {}, "host": {}})
	writer.Run(args, facts, out, [], NAMES[:n])
	path = folder / manifest.LIVE_FILE
	record = json.loads(path.read_text())
	assert record["calibration"]["text"] == open(str(calibration)).read()
	record["written"]["start"] = began # (it was now)
	if not text: # an older campy's
		del record["calibration"]["text"]
	path.write_text(json.dumps(record))
	(folder / "campy-live.json").write_text(json.dumps({"calibration": str(calibration), "calibration_names": NAMES[:n]}))
	return folder


@pytest.fixture
def calibration(tmp_path):
	Calibrations(tmp_path / "calibrations", ("2026-12-09_09-00-00_calibration", Rig(4), {}))
	return tmp_path / "calibrations" / "2026-12-09_09-00-00_calibration" / "calibration.toml"


SAME_DAY = datetime.datetime.fromisoformat("2026-12-09T20:00:00-05:00")
Later = dict(name="2026-12-11_10-00-00", began="2026-12-11T10:00:05-05:00")


def test_the_step_says_it_keeps_it_and_a_later_recording_takes_it_back(tmp_path, calibration):
	folder = Recording(tmp_path, calibration, ((2, "turned", 2.0),))
	details = {}
	state, text = post.StepMoved(str(folder), {}, Log(), details=details)
	assert state == "done" and text.startswith("Camera2 has moved since the calibration this recording was tracked with ("), text
	assert "this recording's videos are fine, but its 3D may be wrong. First tell the person in charge of the rig, who checks and " \
		"tightens the camera's mount; then record the calibration again" in text and details == {"level": "warn"}
	kept = json.loads((folder / movedcameras.FILE).read_text())
	assert kept["moved"] == ["Camera2"] and kept["cameras"]["Camera2"]["views"] >= 100 and kept["unkept"] is None
	lines = [line for line in endsummary.Summary(str(folder))["lines"] if "Camera2 has moved" in line["text"]]
	assert len(lines) == 1 and lines[0]["level"] == "warn"
	px = round(kept["cameras"]["Camera2"]["px"])
	doubt = calibrate.DoubtOf(calibration, SAME_DAY)
	assert doubt["title"] == "3D may be wrong: Camera2 has moved since this calibration" and doubt["kind"] == "moved"
	assert doubt["items"] == ["Camera2: {} px off in the recording of 10 Dec 5:29 PM.".format(px)]
	assert doubt["says"] == doubt["title"] + ". " + doubt["items"][0] + " The videos of that recording are fine, but its 3D may be wrong."
	assert doubt["todo"] == "First tell the person in charge of the rig, who checks and tightens that camera's mount; only then record " \
		"the calibration again."
	assert doubt["id"] == "2026-12-09+moved:Camera2" and doubt["about"] == "made 9 Dec 9:00 AM"
	# The mount is put back as it was; the next recording finds every camera in place
	again, details = Recording(tmp_path, calibration, **Later), {}
	state, text = post.StepMoved(str(again), {}, Log(), details=details)
	assert details == {} and state == "done" and text.startswith("4 of 4 cameras are where the calibration has them (at most "), text
	assert calibrate.DoubtOf(calibration, SAME_DAY) is None
	# The first one's check done again by hand, later: it is still the older recording
	assert post.StepMoved(str(folder), {}, Log())[0] == "done"
	assert calibrate.DoubtOf(calibration, SAME_DAY) is None


def test_a_recording_that_couldnt_tell_takes_nothing_back(tmp_path, calibration):
	assert movedcameras.CheckRecording(Recording(tmp_path, calibration, ((2, "turned", 2.0),)))["moved"] == ["Camera2"]
	before = open(movedcameras.Path(calibration)).read()
	state, text = post.StepMoved(str(Recording(tmp_path, calibration, sets=20, **Later)), {}, Log())
	assert state == "skipped" and text.startswith("whether a camera moved can't be told: too few animals"), text
	assert open(movedcameras.Path(calibration)).read() == before
	assert calibrate.DoubtOf(calibration, SAME_DAY)["kind"] == "moved"


def test_the_calibrations_text_stays_out_of_the_tracking_file(tmp_path, calibration):
	# (it has the cameras themselves, and what it says of the recording has a size limit)
	from campy import liveexport
	folder = Recording(tmp_path, calibration, sets=5)
	kept = liveexport.Provenance(str(folder), str(folder / "campy-live.npy"))["campy-live-session"]["calibration"]
	assert "text" not in kept and kept["sha256"] == manifest.Sha256(str(calibration)) and kept["cameraNames"] == NAMES[:4]


def test_a_check_by_hand_writes_nothing(tmp_path, calibration):
	folder = Recording(tmp_path, calibration, ((2, "turned", 2.0),))
	before = sorted(os.listdir(folder)), sorted(os.listdir(calibration.parent))
	assert movedcameras.CheckRecording(folder, keep=False)["moved"] == ["Camera2"]
	assert before == (sorted(os.listdir(folder)), sorted(os.listdir(calibration.parent)))
	assert movedcameras.Checked(str(folder / "campy-live.npy"), str(calibration))["moved"] == ["Camera2"] # its names found beside it


def test_a_calibration_replaced_meanwhile_gets_nothing_said_of_it(tmp_path, calibration):
	folder = Recording(tmp_path, calibration, ((2, "turned", 2.0),))
	write_calibration(str(calibration), Elsewhere(Rig(4))) # made again in the same folder
	state, text = post.StepMoved(str(folder), {}, Log())
	assert state == "done" and "Camera2 has moved" in text and "The next start won't know it: the calibration was replaced since" in text
	assert not os.path.exists(movedcameras.Path(calibration)) and calibrate.DoubtOf(calibration, SAME_DAY) is None
	# Kept first, replaced then: what is beside it was about the other one
	assert movedcameras.CheckRecording(Recording(tmp_path, calibration, ((2, "turned", 2.0),), **Later))["unkept"] is None
	assert calibrate.DoubtOf(calibration, SAME_DAY)["kind"] == "moved"
	write_calibration(str(calibration), Rig(4))
	assert calibrate.DoubtOf(calibration, SAME_DAY) is None


def test_a_calibration_that_is_gone_or_cant_be_written_costs_only_that_part(tmp_path, calibration, monkeypatch):
	folder = Recording(tmp_path, calibration, ((2, "turned", 2.0),))
	older = Recording(tmp_path, calibration, ((2, "turned", 2.0),), text=False, **Later)
	replace = calibrate.WriteJson
	def Refused(path, content):
		if str(path).startswith(str(calibration.parent)):
			raise PermissionError(13, "Permission denied")
		replace(path, content)
	monkeypatch.setattr(calibrate, "WriteJson", Refused)
	state, text = post.StepMoved(str(folder), {}, Log())
	assert state == "done" and "Camera2 has moved" in text and "calibration.moved.json can't be written (Permission denied)" in text
	assert json.loads((folder / movedcameras.FILE).read_text())["moved"] == ["Camera2"]
	os.remove(calibration)
	state, text = post.StepMoved(str(folder), {}, Log())
	assert state == "done" and "Camera2 has moved" in text and "isn't there any more" in text
	# An older campy kept only the file's path: without the file there is nothing to check it against
	state, text = post.StepMoved(str(older), {}, Log())
	assert state == "skipped" and "the calibration it was tracked with isn't there any more" in text


def test_a_write_that_fails_leaves_what_was_there(tmp_path, calibration, monkeypatch):
	assert movedcameras.CheckRecording(Recording(tmp_path, calibration, ((2, "turned", 2.0),)))["unkept"] is None
	before = open(movedcameras.Path(calibration)).read()
	def Full(src, dst):
		raise OSError(28, "No space left on device")
	with monkeypatch.context() as m:
		m.setattr(post, "ReplaceRetry", Full)
		result = movedcameras.Untold(NAMES[:4], 5.0)
		result.update(told=True, recording="later", recorded="2026-12-12T09:00:00-05:00", sha256=manifest.Sha256(str(calibration)))
		with pytest.raises(OSError):
			movedcameras.Keep(str(calibration), result)
	assert open(movedcameras.Path(calibration)).read() == before
	assert not os.path.exists(movedcameras.Path(calibration) + ".tmp")


@pytest.mark.parametrize("damage", [b"", b"\0" * 300, b"{\"schema\": 1, ", b"[]", b'{"sha256": "x", "one_of": null, "cameras": {"Camera1": 3}}',
	b'{"sha256": "x", "one_of": null, "cameras": {"Camera1": {"moved": true, "px": null, "recorded": "x"}}}'])
def test_a_damaged_file_beside_the_calibration_isnt_silence(tmp_path, calibration, damage):
	with open(movedcameras.Path(calibration), "wb") as f:
		f.write(damage)
	doubt = calibrate.DoubtOf(calibration, SAME_DAY)
	assert doubt["title"] == "3D may be wrong: whether a camera has moved since this calibration can't be told"
	assert "calibration.moved.json can't be read" in doubt["why"]
	assert movedcameras.CheckRecording(Recording(tmp_path, calibration))["unkept"] is None # the next recording says it anew
	assert calibrate.DoubtOf(calibration, SAME_DAY) is None


def test_the_step_is_skipped_where_there_is_nothing_to_check(tmp_path, calibration):
	folder = tmp_path / "rec"
	folder.mkdir()
	assert post.StepMoved(str(folder), {}, Log()) == ("skipped", "campy-live did not run (no campy-live.npy)")
	assert post.StepMoved(str(folder), {"moved": False}, Log()) == ("skipped", "moved is off")
	np.save(folder / "campy-live.npy", np.zeros(3, live.RowType(4, 2, 15)))
	(folder / "campy-live.json").write_text(json.dumps({"calibration": None}))
	assert post.StepMoved(str(folder), {}, Log()) == ("skipped", "campy-live tracked in 2D only (no calibration)")
	(folder / "campy-live.json").write_text(json.dumps({"calibration": str(calibration), "calibration_names": NAMES[:4]}))
	(folder / "campy-live.npy").write_bytes(b"\x93NUMPY")
	state, text = post.StepMoved(str(folder), {}, Log())
	assert state == "skipped" and "can't be told" in text # cut off: said, and nothing fails
	assert session.POST["moved"][1] is True and post.STEPS.index("moved") > post.STEPS.index("align")


def test_a_camera_recorded_at_another_picture_size_is_left_out(tmp_path, calibration):
	folder = Recording(tmp_path, calibration, ((2, "turned", 2.0),))
	summary = json.loads((folder / "campy-live.json").read_text())
	(folder / "campy-live.json").write_text(json.dumps(dict(summary, calibration_size_mismatch=[{"camera": "Camera2"}])))
	result = movedcameras.CheckRecording(folder)
	assert result["told"] and result["moved"] == [] and result["cameras"]["Camera2"]["moved"] is None
	assert "another picture size: Camera2" in movedcameras.Says(result)


# ------------------------------------------------------------------ every reason, wherever it is said

def Note(calibration, moved=(), one_of=(), recorded="2026-12-29T10:30:00-05:00", px=12.0, names=("Camera0", "Camera1")):
	"""What a recording showed, kept beside the calibration as the step keeps it."""
	result = movedcameras.Untold(names, 5.0)
	for name in names:
		result["cameras"][name].update(px=px if name in moved or one_of else 1.0, moved=None if one_of else name in moved)
	result.update(told=True, moved=list(moved), one_of=list(one_of), recording="a recording", recorded=recorded,
		sha256=manifest.Sha256(str(calibration)))
	assert movedcameras.Keep(str(calibration), result) is None


def test_the_age_is_a_doubt_after_a_day_and_not_said_to_be_wrong(tmp_path, calibration):
	at = lambda text: datetime.datetime.fromisoformat(text + "-05:00")
	assert calibrate.DoubtOf(calibration, at("2026-12-10T08:59:00")) is None
	old = calibrate.DoubtOf(calibration, at("2026-12-10T15:00:00"))
	assert old["title"] == "This calibration is 30 hours old" and old["why"] == "A camera may have moved since."
	assert "wrong" not in old["says"] and old["id"] == "2026-12-09+age" and old["kind"] == "age"
	assert calibrate.DoubtOf(calibration, at("2026-12-24T09:00:00"))["says"] == "This calibration is 15 days old. A camera may have " \
		"moved since."
	assert calibrate.DoubtOf(calibration, at("2026-11-01T09:00:00")) is None # the computer's clock was wrong once


def test_an_older_campys_calibration_and_one_named_by_its_file_can_be_old_too(tmp_path, calibration):
	alone = tmp_path / "by hand.toml"
	write_calibration(str(alone), Rig(4))
	os.utime(alone, (1.79e9, 1.79e9)) # 21 September 2026
	now = datetime.datetime.fromtimestamp(1.79e9 + 15 * 86400).astimezone()
	doubt = calibrate.DoubtOf(alone, now)
	assert doubt["title"] == "This calibration is 15 days old" and doubt["about"].startswith("in ")
	write_calibration(str(alone), Rig(3))
	os.utime(alone, (1.79e9, 1.79e9))
	assert calibrate.DoubtOf(alone, now)["id"] != doubt["id"] # another file there: another yes
	# Put beside a calibration that campy made, whose summary is about the other file
	beside = calibration.parent / "calibration4.toml"
	write_calibration(str(beside), Rig(4))
	os.utime(beside, (1.79e9, 1.79e9))
	assert calibrate.DoubtOf(beside, now)["title"] == "This calibration is 15 days old"
	# An earlier campy's summary has no id
	(calibration.parent / calibrate.SUMMARY).write_text(json.dumps({"made": "2026-12-09T09:00:00-05:00", "ok": True}))
	assert calibrate.DoubtOf(calibration, SAME_DAY + datetime.timedelta(days=9))["id"] == "2026-12-09T09:00:00-05:00+age"


def test_every_reason_is_said_and_each_set_of_them_needs_its_own_yes(rig): # noqa: F811
	_, root = rig
	path = root / "2026-12-29_09-00-00_calibration" / "calibration.toml"
	later = NOON + datetime.timedelta(days=3)
	ids = [calibrate.DoubtOf(path)["id"], calibrate.DoubtOf(path, later)["id"]]
	Note(path, moved=["Camera1"])
	doubt = calibrate.DoubtOf(path, later)
	assert [r["title"] for r in doubt["reasons"]] == ["3D may be wrong: Camera1 has moved since this calibration", TITLE,
		"This calibration is 3 days old"]
	assert all(r["title"] in doubt["says"] for r in doubt["reasons"]) and doubt["says"].count("Camera1: 12 of 20 views.") == 1
	assert doubt["title"] == doubt["reasons"][0]["title"]
	ids += [calibrate.DoubtOf(path)["id"], doubt["id"]]
	Note(path, moved=["Camera0"], recorded="2026-12-29T11:00:00-05:00")
	ids += [calibrate.DoubtOf(path)["id"]]
	Note(path, moved=["Camera0", "Camera1"], recorded="2026-12-29T11:10:00-05:00")
	both = calibrate.DoubtOf(path)
	assert both["title"] == "3D may be wrong: Camera0 and Camera1 have moved since this calibration" and len(both["items"]) == 2
	ids += [both["id"]]
	Note(path, recorded="2026-12-29T11:20:00-05:00")
	Note(path, one_of=["Camera0", "Camera1"], recorded="2026-12-29T11:30:00-05:00")
	one = calibrate.DoubtOf(path)
	assert one["title"] == "3D may be wrong: a camera has moved since this calibration"
	assert one["items"] == ["One or more of Camera0 and Camera1: 12 px off in the recording of 29 Dec 11:30 AM. It can't be said which."]
	ids += [one["id"]]
	assert len(set(ids)) == len(ids) and ids[0] == "thin", ids
	Note(path, recorded="2026-12-29T11:40:00-05:00")
	assert calibrate.DoubtOf(path)["id"] == "thin"


def test_the_panel_asks_about_a_camera_that_moved_and_about_the_age(rig, monkeypatch): # noqa: F811
	p, root = rig
	good = root / "2026-12-29_10-00-00_calibration"
	Calibrations(root, (good.name, Rig(3)[:2], {"id": "good2"}))
	p.checks = p.Checks()
	assert p.Start({}) is None and p.wanted.pop("calibration_ok", None) is None
	p.wanted = None
	Note(good / "calibration.toml", moved=["Camera1"])
	said = p.Start({})
	assert said.startswith("Not started. 3D may be wrong: Camera1 has moved since this calibration. Camera1: 12 px off"), said
	assert p.Status()["calibration_doubt"]["asks"] and [c[0] for c in p.checks if c[1].startswith("3D calibration")] == ["warn"]
	yes = p.Status()["calibration_doubt"]["id"]
	# The page was left open for three days: it is old by now too, and the yes to the one isn't a yes to both
	monkeypatch.setattr(calibrate, "Now", lambda: NOON + datetime.timedelta(days=3))
	said = p.Start({"calibration_ok": yes})
	assert "Camera1 has moved" in said and "This calibration is 3 days old. A camera may have moved since." in said and p.wanted is None
	[check] = [c for c in p.checks if c[1].startswith("3D calibration")]
	assert check[0] == "warn" and check[1].count("days old") == 1 and "Camera1 has moved since this calibration" in check[1]
	assert p.Start({"calibration_ok": p.Status()["calibration_doubt"]["id"]}) is None and p.wanted is not None


def test_one_that_turns_a_day_old_between_the_yes_and_the_recording_stops_nothing(rig, monkeypatch): # noqa: F811
	p, root = rig
	Calibrations(root, ("2026-12-29_10-00-00_calibration", Rig(3)[:2], {"id": "good2"}))
	monkeypatch.setattr(calibrate, "Now", lambda: datetime.datetime.fromisoformat("2026-12-30T09:59:59-05:00"))
	assert p.Start({}) is None
	monkeypatch.setattr(calibrate, "Now", lambda: datetime.datetime.fromisoformat("2026-12-30T10:00:20-05:00"))
	monkeypatch.setattr(session, "LivePython", lambda live: ("python", "here"))
	got = []
	def Folder(self): # as far as this test goes
		got.append(self.calibration_doubt)
		raise session.SessionError("far enough")
	monkeypatch.setattr(session.Session, "MakeFolder", Folder)
	p.Record()
	assert got == [None] and p.error == "far enough", p.error


def test_campy_session_run_warns_of_each(rig, capsys, monkeypatch): # noqa: F811
	_, root = rig
	path = root / "2026-12-28_09-00-00_calibration" / "calibration.toml"
	Note(path, moved=["Camera0"])
	monkeypatch.setattr(calibrate, "Now", lambda: NOON + datetime.timedelta(days=1))
	session.LiveCalibration(str(path))
	said = capsys.readouterr().out
	assert "WARNING: 3D may be wrong: Camera0 has moved since this calibration." in said and "This calibration is 39 hours old." in said


def test_the_recordings_record_and_how_it_went_say_each(tmp_path, calibration, monkeypatch):
	Note(calibration, moved=["Camera1"], names=NAMES[:4])
	monkeypatch.setattr(calibrate, "Now", lambda: datetime.datetime.fromisoformat("2026-12-24T09:00:00-05:00"))
	folder = Recording(tmp_path, calibration, sets=5)
	kept = json.loads((folder / manifest.LIVE_FILE).read_text())["calibration"]["doubt"]
	assert [r["kind"] for r in kept["reasons"]] == ["moved", "age"]
	[line] = [line["text"] for line in endsummary.Summary(str(folder))["lines"] if "Tracked with" in line["text"]]
	assert "Camera1 has moved since this calibration" in line and "This calibration is 15 days old" in line


def test_both_camera_windows_say_every_reason(rig): # noqa: F811
	from campy import liveview
	_, root = rig
	path = root / "2026-12-29_09-00-00_calibration" / "calibration.toml"
	Note(path, moved=["Camera1"])
	viewer = liveview.Viewer.__new__(liveview.Viewer)
	viewer.ended, viewer.doubt = False, calibrate.DoubtOf(path, NOON + datetime.timedelta(days=3))
	said = viewer.DoubtText() # (Qt's window shows this too: test_calibration_doubt_breaks)
	assert said[:3] == ["3D may be wrong: Camera1 has moved since this calibration", "Also: {}.".format(TITLE),
		"Also: This calibration is 3 days old."]
	assert said[3].startswith("- Camera1: 12 px off") and said[-1] == "A camera may have moved since."
	canvas = np.zeros((700, 420, 3), np.uint8)
	assert 100 < viewer.DoubtBox(canvas) <= 350
	viewer.doubt = {"title": TITLE, "items": ["Camera1: 12 of 20 views."]} # as #878 first had it
	assert viewer.DoubtText() == [TITLE, "- Camera1: 12 of 20 views."]


def test_a_camera_window_opened_a_day_later_says_what_the_recording_began_with(rig, monkeypatch): # noqa: F811
	from campy import liveview
	_, root = rig
	Calibrations(root, ("2026-12-29_10-00-00_calibration", Rig(3), {"id": "good2"}))
	path = str(root / "2026-12-29_10-00-00_calibration" / "calibration.toml")
	monkeypatch.setattr(calibrate, "Now", lambda: NOON + datetime.timedelta(days=2))
	viewer = liveview.Viewer(liveview.ParseArgs(["--no-window", "--cameras", "3", "--name", "campy-test-moved"]))
	try:
		viewer.Describe({"calibration": path, "started": "2026-12-29T12:00:00-05:00"})
		assert viewer.doubt is None
		viewer.Describe({"calibration": path}) # an older campy-live doesn't say when
		assert viewer.doubt["title"] == "This calibration is 2 days old" or viewer.doubt["title"] == "This calibration is 50 hours old"
	finally:
		viewer.Close()


def Entry(px=76.0, recorded="2026-12-10T17:29:20-05:00"):
	return {"moved": True, "px": px, "recording": "a <recording>", "recorded": recorded}


def Page(doubts, st="ready"):
	"""What the page makes of each doubt: [{title, box, no (the first button), banner, refused (the line after that button), ok}]."""
	from campy import panelpage
	page = panelpage.PAGE
	how = next(line for line in page.splitlines() if line.startswith("const DOUBT_HOW = "))
	no = page[page.index('$("doubtno").onclick'):page.index('$("doubtyes").onclick')]
	_, fns = page_functions("esc", "doubtBody", "doubtMoved", "doubtFile", "askDoubt", "doubtBanner", "renderDoubt")
	return run_node("""
const els = {}; let focused = null; const $ = id => els[id] = els[id] || {id, hidden: true, focus(){ focused = id; }};
let doubtStart = null, doubtAsked = null, doubtShown = null;
""" + how + "\n" + fns + "\n" + no + "\nconst Ds = " + json.dumps(doubts) + ", st = " + json.dumps(st) + """;
console.log(JSON.stringify(Ds.map(D => { askDoubt({}, D); renderDoubt(D, st);
  const out = {title: $("doubttitle").textContent, box: $("doubttext").innerHTML, no: $("doubtno").textContent, focused, banner: $("doubt").innerHTML, ok: doubtStart.calibration_ok};
  $("doubtno").onclick(); return Object.assign(out, {refused: $("starterr").innerHTML}); })));
""")


SUMMARY = {"id": "x", "made": "2026-12-03T09:01:00-05:00"}


def test_the_page_shows_every_reason_in_the_box_and_the_banner():
	known = {"moved": {"Camera1": Entry()}, "one_of": None, "unread": None}
	every = calibrate.Doubt(dict(SUMMARY, coverage=dict(SHORT, short=["Camera0: <12> of 20 views."])), "c.toml", known, 15 * 24)
	[out] = Page([every])
	assert out["title"] == every["title"] and "<h2>" + every["title"] in out["banner"] and out["ok"] == every["id"]
	for html in (out["box"], out["banner"]):
		assert "<li>Camera1: 76 px off in the recording of 10 Dec 5:29 PM.</li></ul><p>The videos of that recording are fine, but its 3D " \
			"may be wrong.</p>" in html
		assert "<h3>" + TITLE + "</h3><p>When you record it again, show these cameras more of the board" in html and "&lt;12&gt;" in html
		assert "<h3>This calibration is 15 days old</h3><p>A camera may have moved since.</p>" in html


def test_the_age_alone_is_said_as_that():
	[out] = Page([calibrate.Doubt(SUMMARY, "c.toml", None, 15 * 24)])
	assert out["title"] == "This calibration is 15 days old" and "may be wrong" not in out["box"] + out["banner"]
	assert "If a camera has moved since, the 3D is wrong" in out["box"] and "more of the board" not in out["box"]
	assert "can look small" not in out["box"] # its error has nothing to do with its age
	assert "<b>Best: record the calibration again first</b>" in out["box"] and "mount" not in out["box"] + out["banner"] + out["refused"]
	assert out["no"] == "Don't start: record the calibration again" and out["focused"] == "doubtno"


@pytest.mark.parametrize("known, mount", [
	({"moved": {"Camera1": Entry()}, "one_of": None}, "the camera's mount"),
	({"moved": {"Camera1": Entry(), "Camera3": Entry()}, "one_of": None}, "each of these cameras' mounts"),
	({"moved": {}, "one_of": dict(Entry(), cameras=["Camera0", "Camera1", "Camera2"])}, "each of these cameras' mounts")])
def test_a_mount_is_tightened_before_the_calibration_is_recorded_again(known, mount):
	# Tightened after it, it has moved the camera once more, and the new calibration is wrong as well
	doubt = calibrate.Doubt(SUMMARY, "c.toml", dict(known, unread=None))
	[out] = Page([doubt])
	first = out["box"].index("first tell the person in charge of the rig")
	assert first < out["box"].index(mount) < out["box"].index("Only then record the calibration again") < out["box"].index("pick <b>Calibration recording</b>")
	assert out["box"].count("record the calibration again") == 1 and "name is on its picture in the camera window" in out["box"]
	assert "leave the focus and the zoom as they are" in out["box"] and "more of the board" not in out["box"]
	assert out["no"] == "Don't start: tell the person in charge of the rig" and out["focused"] == "doubtno"
	assert out["refused"].index("First tell the person in charge") < out["refused"].index("record the calibration again")
	assert out["banner"].index("First tell the person in charge") < out["banner"].index("record it again")
	assert doubt["todo"].index("First tell") < doubt["todo"].index("tightens") < doubt["todo"].index("record the calibration again")


def test_a_file_that_cant_be_read_sends_nobody_to_a_mount():
	doubt = calibrate.Doubt(SUMMARY, "c.toml", {"moved": {}, "one_of": None, "unread": "calibration.moved.json can't be read"})
	[out] = Page([doubt])
	assert "mount" not in out["box"] + out["banner"] + doubt["todo"] and "calibration.moved.json can't be read." in out["box"]


@pytest.mark.parametrize("known, age", [(None, 48.5), ({"moved": {"Camera1": Entry()}, "one_of": None, "unread": None}, None)])
def test_a_calibration_named_by_its_file_isnt_replaced_by_a_new_one_and_the_page_says_so(known, age):
	by_file, by_folder = (calibrate.Doubt(SUMMARY, "D:/rigs/calibration<4>.toml", known, age, by_file=by) for by in (True, False))
	assert by_file["id"] == by_folder["id"] # the same yes
	file, folder = Page([by_file, by_folder])
	for html in (file["box"], file["banner"]):
		assert "A new calibration alone won't end this message." in html and "always uses this one calibration file (D:/rigs/calibration&lt;4&gt;.toml)" in html
		assert "only once the person in charge of the rig has put it in the experiment's settings file" in html
		assert "If they name the folder of calibrations there instead, campy uses the newest one by itself" in html
	assert "has to put the new calibration in this experiment's settings file" in file["refused"] and calibrate.BY_FILE in by_file["todo"]
	assert not any("settings file" in text for text in folder.values()) and calibrate.BY_FILE not in by_folder["todo"]
	assert "alone won't end this message" not in Page([by_file], "recording")[0]["banner"] # (nothing to do about it just then)


def test_whether_the_config_names_a_file_or_a_folder_reaches_the_box_from_it(rig, tmp_path, capsys, monkeypatch): # noqa: F811
	from test_session import write_config
	p, root = rig
	path = root / "2026-12-29_09-00-00_calibration" / "calibration.toml"
	def Panel(where):
		config = write_config(tmp_path / "other.yaml", {"numCams": 2, "frameRate": 60, "videoFolder": str(tmp_path / "data"),
			"recTimeInSec": 60}, live={"model": "none", "python": "python", "calibration": str(where)})
		return panel.Panel(str(config), browser=False)
	monkeypatch.setattr(session, "LivePython", lambda live: ("python", "here"))
	for where, by_file in ((path, True), (root, False)):
		p = Panel(where)
		doubt = p.Status()["calibration_doubt"]
		assert doubt["id"] == "thin" and doubt["by_file"] is by_file
		assert (calibrate.BY_FILE in p.Start({})) is by_file
		[check] = [c for c in p.checks if c[1].startswith("3D calibration")]
		assert check[0] == "warn" and (calibrate.BY_FILE in check[1]) is by_file
		capsys.readouterr()
		session.LiveCalibration(str(where))
		assert (calibrate.BY_FILE in capsys.readouterr().out) is by_file
		got = []
		def Folder(self): # as far as this test goes
			got.append(self.calibration_doubt["by_file"])
			raise session.SessionError("far enough")
		monkeypatch.setattr(session.Session, "MakeFolder", Folder)
		assert p.Start({"calibration_ok": "thin"}) is None
		p.Record()
		assert got == [by_file], p.error # the banner while it records
	# A file whose age alone is the matter comes back at every start, a new calibration or not
	monkeypatch.setattr(calibrate, "Now", lambda: NOON + datetime.timedelta(days=30))
	p = Panel(root / "2026-12-28_09-00-00_calibration" / "calibration.toml")
	Calibrations(root, ("2027-01-28_09-00-00_calibration", Rig(3)[:2], {"id": "new"}))
	said = p.Start({})
	assert "This calibration is 31 days old. A camera may have moved since. Record the calibration again before relying on the 3D. A new " \
		"calibration doesn't take this one's place by itself" in said and Panel(root).Start({}) is None


def test_a_step_that_found_a_move_has_a_yellow_tag_wherever_its_result_is_read(tmp_path, calibration):
	from test_post import write_metadata
	folder = Recording(tmp_path, calibration, ((2, "turned", 2.0),))
	for name in NAMES[:4]:
		(folder / name).mkdir()
		write_metadata(folder / name / "metadata.csv", framesWritten=300)
	with open(os.devnull, "w") as out:
		levels, again = {}, {}
		results = post.Run(str(folder), {}, only=["align", "moved"], out=out, levels=levels, keep_awake=False)
		assert results["moved"][0] == "done" and "Camera2 has moved" in results["moved"][1] and levels == {"moved": "warn"}, results
		kept = post.Load(str(folder))["steps"]
		assert kept["moved"]["level"] == "warn" and "level" not in kept["align"]
		assert post.Run(str(folder), {}, only=["moved"], out=out, levels=again, keep_awake=False)["moved"][1].startswith("done already")
		assert again == {"moved": "warn"}
	s = session.Session.__new__(session.Session)
	s.folder, s.post_plan, s.post_results, s.post_levels = str(folder), None, results, levels
	seen = []
	for s.state in ("post", "done"): # while the steps run, from post.json; then from their results
		seen.append(s.PostStatus())
		assert seen[-1]["moved"]["level"] == "warn" and "level" not in seen[-1]["align"]
	_, fns = page_functions("esc", "tag", "stepTag")
	tags = run_node(fns + "\nconsole.log(JSON.stringify([" + ", ".join("stepTag({}, false)".format(json.dumps(step)) for step in (
		seen[0]["moved"], seen[1]["moved"], {"state": "done"}, {"state": "copying"}, {"state": "failed", "level": "warn"},
		{"state": "skipped"})) + ", stepTag({state: 'skipped'}, true)]))")
	assert tags == ['<span class="tag {}">{}</span>'.format(*t) for t in (("warn", "done, but read this"), ("warn", "done, but read this"),
		("ok", "done"), ("ok", "copying"), ("bad", "failed"), ("warn", "skipped"), ("", "skipped"))]


def test_the_pages_steps_have_this_one():
	from campy import panelpage
	order = next(line for line in panelpage.PAGE.splitlines() if line.startswith("const STEP_ORDER"))
	assert json.loads(order[order.index("["):order.index("]") + 1]) == list(post.STEPS) and 'moved: "Cameras that moved"' in panelpage.PAGE
