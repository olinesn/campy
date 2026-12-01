"""
The cage (campy/pose3d.py's Cage): an animal whose 3D lands outside it is not
found, in campy-live's 3D step and in what campy-live-view draws; and the cage
drawn in campy-live-view from its floor's corners clicked in the cameras.
"""

import json, os, time, types

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from luc3d_live_pose import live
from campy import defaults, pose3d

import test_pose3d as scene3d


BOX = [(-250, -200, 0), (250, -200, 0), (250, 200, 0), (-250, 200, 0)] # the test rig's cage, mm (world z up)


def box(height=100.0, margin=pose3d.CAGE_MARGIN):
	return pose3d.Cage(BOX, (0, 0, 1), height, margin)


def write_calibration(path, cams):
	# anipose's calibration.toml (as test_liveflag's)
	with open(path, "w") as f:
		for i, cam in enumerate(cams):
			f.write("[cam_{}]\nname = \"{}\"\nsize = [ 1280, 1024,]\n".format(i, cam.name))
			f.write("matrix = {}\ndistortions = {}\n".format(cam.K.tolist(), cam.dist.tolist()))
			f.write("rotation = {}\ntranslation = {}\n\n".format(Rotation.from_matrix(cam.R).as_rotvec().tolist(),
				cam.t.tolist()))


def clicks_of(cams, corners, skip=()):
	# Each corner as each camera sees it, in pixels; skip: (camera, corner) pairs not seen
	return {c: [None if (c, k) in skip else tuple(cam.Project(np.asarray(X, float))) for k, X in enumerate(corners)]
		for c, cam in enumerate(cams)}


# ---------------------------------------------------------------- the cage

def test_a_point_is_in_the_cage_over_its_floor_between_floor_and_top():
	cage = box(height=80, margin=10)
	assert cage.convex
	points = {(0, 0, 40): False, (255, 0, 40): False, (265, 0, 40): True, (0, -205, 40): False, (0, -215, 40): True,
		(0, 0, -5): False, (0, 0, -15): True, (0, 0, 89): False, (0, 0, 95): True, (0, 0, 2000): True,
		(-900, 300, 0): True}
	X = np.array(list(points), float)
	assert cage.Outside(X).tolist() == list(points.values())
	assert cage.Outside(np.full((2, 3), np.nan)).tolist() == [False, False] # not judged
	assert cage.Outside(X.reshape(1, -1, 3)).shape == (1, len(X))


def test_a_cage_whose_floor_is_not_convex():
	# An L: the notch is outside, however near the corners around it
	L = [(0, 0, 0), (200, 0, 0), (200, 100, 0), (100, 100, 0), (100, 200, 0), (0, 200, 0)]
	cage = pose3d.Cage(L, (0, 0, 1), 50, margin=5)
	assert not cage.convex
	X = np.array([(50, 50, 10), (150, 50, 10), (50, 150, 10), (150, 150, 10), (103, 150, 10), (110, 150, 10)], float)
	assert cage.Outside(X).tolist() == [False, False, False, True, False, True]


def test_the_convex_cages_quick_test_is_the_polygons_but_at_its_corners():
	cage = box(margin=20)
	X = np.random.default_rng(0).uniform(-400, 400, (20000, 3)) * [1, 1, 0.3]
	quick = cage.Outside(X)
	cage.convex = False
	exact = cage.Outside(X)
	differ = quick != exact
	assert differ.sum() < 0.005 * len(X)
	# only within the margin of a corner, where the quick one's corner is square, not round
	q = X[differ, :2]
	corners = np.array(BOX)[:, :2]
	assert (np.linalg.norm(q[:, None] - corners[None], axis=-1).min(1) < 20 * np.sqrt(2) + 1e-6).all()
	assert not (quick & ~exact).any() # the quick one keeps more, never less


def test_corners_clicked_in_two_or_more_cameras_make_the_cage():
	cams = scene3d.rig()
	# camera 2 does not see corner 3: two cameras are enough for it
	cage, err = pose3d.Cage.FromClicks(clicks_of(cams, BOX, skip={(2, 2)}), cams, height=120)
	assert np.allclose(cage.corners, BOX, atol=0.1) and err.max() < 0.1
	assert np.allclose(cage.up, [0, 0, 1], atol=1e-6) # the cameras' side of the floor
	assert cage.height == 120 and cage.margin == pose3d.CAGE_MARGIN
	assert cage.clicks["right"][2] is None and np.allclose(cage.clicks["top"][0], cams[0].Project(np.array(BOX[0], float)))
	# Not seen by 2 cameras, or too few corners
	with pytest.raises(ValueError, match="corners 3"):
		pose3d.Cage.FromClicks(clicks_of(cams, BOX, skip={(1, 2), (2, 2)}), cams)
	with pytest.raises(ValueError):
		pose3d.Cage.FromClicks(clicks_of(cams, BOX[:2]), cams)
	# One camera's corners clicked in another order: its rays miss the others'
	wrong = clicks_of(cams, BOX)
	wrong[1] = wrong[1][::-1]
	_, err = pose3d.Cage.FromClicks(wrong, cams)
	assert err.max() > 50


def test_a_cage_is_saved_whole_and_read_back(tmp_path):
	cams = scene3d.rig()
	cage, _ = pose3d.Cage.FromClicks(clicks_of(cams, BOX), cams, height=150)
	path = str(tmp_path / "calibration.cage.json")
	assert pose3d.CagePath(str(tmp_path / "calibration.toml")) == path
	cage.Save(path, by="test")
	assert os.listdir(tmp_path) == ["calibration.cage.json"] # no temporary file left
	d = json.load(open(path))
	assert d["kind"] == "campy cage" and d["by"] == "test" and d["height"] == 150
	back = pose3d.Cage.Load(path)
	assert np.allclose(back.corners, cage.corners, atol=1e-3) and np.allclose(back.up, cage.up)
	assert (back.height, back.margin) == (cage.height, cage.margin) and back.clicks == cage.clicks
	assert back.Check(cams) is None
	# Another calibration: its corners no longer land where they were clicked
	moved = [scene3d.look_at(c.name, eye) for c, eye in zip(cams, [(40, 30, 700), (-560, -280, 450), (530, -300, 470)])]
	assert "another calibration" in back.Check(moved)
	(tmp_path / "other.json").write_text(json.dumps({"kind": "something else"}))
	with pytest.raises(ValueError):
		pose3d.Cage.Load(str(tmp_path / "other.json"))


# ---------------------------------------------------------------- the tracker

def ghost_of(cams, X, s=0.55):
	# What camera 0 sees of X, moved along its rays toward it (s of the way from it): camera 0 cannot tell them
	# apart, and with camera 1's view of it, the two triangulate there, over the cage
	return cams[0].center + s * (X - cams[0].center)


def views(cams, animals):
	# Each camera's detections of animals ([camera][k] = (nodes, 3), or None), as the tracker takes them
	n = max(len(a) for a in animals)
	N = len(scene3d.SKELETON)
	kp = np.full((len(cams), n, N, 2), np.nan)
	for c, cam in enumerate(cams):
		for k, X in enumerate(animals[c]):
			if X is not None:
				kp[c, k] = cam.Project(X)
	return kp, np.ones(kp.shape[:3])


def test_a_wrong_match_outside_the_cage_is_not_found_and_takes_nothing():
	cams = scene3d.rig()
	mouse = scene3d.animal(np.array([20.0, 10, 0]), 0.3)
	ghost = ghost_of(cams, mouse)
	results = {}
	for name, cage in (("none", None), ("cage", box())):
		tracker = pose3d.Tracker(cams, n_animals=1, cage=cage)
		for f in range(5):
			p = tracker.Update(*views(cams, [[mouse]] * 3), frame=f)
			assert np.allclose(p.points3d[0], mouse, atol=1e-3) and not p.outside.any()
		before = tracker.X.copy()
		# Camera 1 sees something else, on its line of sight through the place over the cage that camera 0's
		# rays to the mouse also go through; camera 2 sees nothing
		p = tracker.Update(*views(cams, [[mouse], [ghost], [None]]), frame=5)
		results[name] = p
		if cage is None:
			assert np.allclose(p.points3d[0], ghost, atol=1e-3) and box().Outside(ghost.mean(0)) # over the cage
		else:
			assert np.isnan(p.points3d).all() and np.isnan(p.reproj_px).all()
			assert p.outside.tolist() == [True] and p.n_views.tolist() == [0] and (p.members == -1).all()
			assert np.allclose(tracker.X, before, equal_nan=True) # what the next set is matched against: kept
		p = tracker.Update(*views(cams, [[mouse]] * 3), frame=6)
		assert np.allclose(p.points3d[0], mouse, atol=1e-3) and p.members[0].tolist() == [0, 0, 0]


def test_a_pair_of_detections_outside_the_cage_starts_no_identity():
	cams = scene3d.rig()
	mouse = scene3d.animal(np.array([20.0, 10, 0]), 0.3)
	ghost = ghost_of(cams, mouse)
	for cage in (None, box()):
		tracker = pose3d.Tracker(cams, n_animals=1, cage=cage)
		p = tracker.Update(*views(cams, [[mouse], [ghost], [None]]), frame=0)
		if cage is None:
			assert tracker.n_targets == 1 and np.allclose(p.points3d[0], ghost, atol=1e-3) # identity 0 is the ghost
		else:
			assert tracker.n_targets == 0 and np.isnan(p.points3d).all() and not p.outside.any()
			p = tracker.Update(*views(cams, [[mouse]] * 3), frame=1)
			assert tracker.n_targets == 1 and np.allclose(p.points3d[0], mouse, atol=1e-3) # once there is one


def test_animals_in_the_cage_are_tracked_as_without_it():
	# 5 animals walking, all in the cage: the same identities and 3D with it as without it
	cams = scene3d.rig()
	X = scene3d.scene(120)
	rng = np.random.default_rng(3)
	sets = [scene3d.observe(cams, X[f], rng)[:2] for f in range(len(X))]
	cage = pose3d.Cage([(-400, -400, -60), (400, -400, -60), (400, 400, -60), (-400, 400, -60)], (0, 0, 1), 200)
	a, b = pose3d.Tracker(cams, n_animals=5), pose3d.Tracker(cams, n_animals=5, cage=cage)
	for f, (kp, sc) in enumerate(sets):
		p, q = a.Update(kp, sc, frame=f), b.Update(kp, sc, frame=f)
		assert np.array_equal(p.members, q.members) and np.allclose(p.points3d, q.points3d, equal_nan=True)
		assert not q.outside.any()


def test_a_camera_left_out_of_the_sets_keeps_the_identities_3d_and_cage():
	# campy-live leaves out a camera whose feed ended or stalled: its keypoints NaN in every set from then on.
	# The two cameras left keep each animal's identity and 3D, in the cage, and that camera's members are -1
	cams = scene3d.rig()
	X = scene3d.scene(120)
	rng = np.random.default_rng(5)
	cage = pose3d.Cage([(-400, -400, -60), (400, -400, -60), (400, 400, -60), (-400, 400, -60)], (0, 0, 1), 200)
	tracker = pose3d.Tracker(cams, n_animals=5, cage=cage)
	which = None
	for f in range(len(X)):
		kp, sc = scene3d.observe(cams, X[f], rng)[:2]
		if f >= 40:
			kp[2], sc[2] = np.nan, 0 # camera 2 left out
		p = tracker.Update(kp, sc, frame=f)
		centres = np.nanmedian(p.points3d, axis=1) # identity: (3,)
		truth = np.nanmedian(X[f], axis=1)
		nearest = np.argmin(np.linalg.norm(centres[:, None] - truth[None], axis=-1), axis=1)
		if f == 39:
			which = nearest # each identity's animal, with every camera
		if f >= 40:
			assert np.array_equal(nearest, which), f # the same animal under each identity
			assert np.all(p.members[:, 2] == -1) and np.all(p.n_views == 2) and not p.outside.any()
			error = np.linalg.norm(p.points3d - X[f][which], axis=-1)
			assert np.nanmedian(error) < 3, f # mm

def test_a_node_outside_the_cage_is_dropped_its_animal_kept():
	cams = scene3d.rig()
	mouse = scene3d.animal(np.array([20.0, 10, 0]), 0.3)
	cage = pose3d.Cage(BOX, (0, 0, 1), height=100, margin=0)
	lower = mouse - [0, 0, 7] # its lowest nodes just under the floor, the rest in
	p = pose3d.Tracker(cams, n_animals=1, cage=cage).Update(*views(cams, [[lower]] * 3), frame=0)
	under = lower[:, 2] < 0
	assert under.any() and not under.all()
	assert np.isnan(p.points3d[0][under]).all() and np.allclose(p.points3d[0][~under], lower[~under], atol=1e-3)
	assert not p.outside[0] and p.n_views[0] == 3


def test_the_tracker_with_a_cage_is_fast_enough():
	cams = scene3d.rig()
	X = scene3d.scene(200)
	rng = np.random.default_rng(9)
	sets = [scene3d.observe(cams, X[f], rng)[:2] for f in range(len(X))]
	tracker = pose3d.Tracker(cams, n_animals=5, cage=box())
	times = []
	for f, (kp, sc) in enumerate(sets):
		t0 = time.perf_counter()
		tracker.Update(kp, sc, frame=f)
		times.append(time.perf_counter() - t0)
	assert np.median(times[20:]) < 0.02


def test_animal_centres_are_nanmedians():
	rng = np.random.default_rng(1)
	for _ in range(100):
		P = rng.normal(0, 100, (rng.integers(1, 7), rng.integers(1, 16), 3))
		P[rng.random(P.shape[:2]) < 0.4] = np.nan
		with np.errstate(all="ignore"), pytest.warns(RuntimeWarning) if np.isnan(P).all(-1).all(-1).any() else \
				_nothing():
			want = np.nanmedian(P, -2)
		assert np.allclose(pose3d.AnimalCentres(P), want, equal_nan=True)


class _nothing:
	def __enter__(self):
		return self

	def __exit__(self, *a):
		return False


# ---------------------------------------------------------------- campy-live

def Last(said):
	"""
	What campy-live said last, leaving out its one line about the 3D step's loops ("3D: in numba ..."): it comes once
	numba's compiled loops have loaded in their thread, which can be during any set, after the line a test is reading
	(5.2 s on GitHub's Windows runner, 13 Nov 2026)
	"""
	return [s for s in said if not s.startswith("3D: in ")][-1]


def live_args(calibration, *extra):
	return live.Parser().parse_args(["--model", "none", "--calibration", calibration, "--animals", "1"] + list(extra))


def test_campy_live_uses_the_cage_beside_the_calibration_from_when_it_is_drawn(tmp_path, monkeypatch):
	monkeypatch.setattr(live, "CAGE_EVERY_S", 0.0)
	said = []
	monkeypatch.setattr(live, "Say", said.append)
	cams = scene3d.rig()
	calibration = str(tmp_path / "calibration.toml")
	write_calibration(calibration, cams)
	names = [c.name for c in cams]
	mouse = scene3d.animal(np.array([20.0, 10, 0]), 0.3)
	ghost = ghost_of(cams, mouse)
	tracker = live.Pose3D(live_args(calibration), names)
	path = pose3d.CagePath(calibration)
	assert tracker.cagePath == path and tracker.tracker.cage is None and "No cage yet" in Last(said)
	for f in range(3):
		tracker.Update(*views(cams, [[mouse]] * 3), f)
	assert not tracker.Update(*views(cams, [[mouse], [ghost], [None]]), 3).outside.any() # no cage: kept
	# Drawn while it runs: used from the next set
	pose3d.Cage.FromClicks(clicks_of(cams, BOX), cams)[0].Save(path)
	p = tracker.Update(*views(cams, [[mouse], [ghost], [None]]), 4)
	assert p.outside.tolist() == [True] and tracker.tracker.cage is not None and "from frame 4" in Last(said)
	# One drawn on another calibration: not used
	moved = [scene3d.look_at(c.name, eye) for c, eye in zip(cams, [(40, 30, 700), (-560, -280, 450), (530, -300, 470)])]
	time.sleep(0.01)
	pose3d.Cage.FromClicks(clicks_of(moved, BOX), moved)[0].Save(path)
	assert not tracker.Update(*views(cams, [[mouse], [ghost], [None]]), 5).outside.any()
	assert tracker.tracker.cage is None and "another calibration" in Last(said)
	# Removed
	pose3d.Cage.FromClicks(clicks_of(cams, BOX), cams)[0].Save(path)
	tracker.Update(*views(cams, [[mouse]] * 3), 6)
	os.remove(path)
	tracker.Update(*views(cams, [[mouse]] * 3), 7)
	assert tracker.tracker.cage is None and "removed" in Last(said)
	assert [c["from_frame"] for c in tracker.cages] == [None, 4, 5, 6, 7]
	assert [c["cage"] is not None for c in tracker.cages] == [False, True, False, True, False]
	assert tracker.cages[2]["refused"] and tracker.cages[1]["cage"]["kind"] == "campy cage"
	# off: never looked at; or a file of its own
	pose3d.Cage.FromClicks(clicks_of(cams, BOX), cams)[0].Save(path)
	off = live.Pose3D(live_args(calibration, "--cage", "off"), names)
	assert off.cagePath is None and off.tracker.cage is None and off.cages == []
	other = str(tmp_path / "elsewhere.cage.json")
	os.replace(path, other)
	assert live.Pose3D(live_args(calibration, "--cage", other), names).tracker.cage is not None


def test_campy_live_warns_when_a_cameras_frames_are_not_its_calibrations_size(tmp_path, monkeypatch):
	# A camera recording at another ROI or binning than when it was calibrated: its 3D is wrong, silently
	said = []
	monkeypatch.setattr(live, "Say", said.append)
	cams = scene3d.rig()
	calibration = str(tmp_path / "calibration.toml")
	write_calibration(calibration, cams) # each 1280 x 1024
	names = [c.name for c in cams]
	tracker = live.Pose3D(live_args(calibration, "--cage", "off"), names)
	tracker.CheckSizes([(1024, 1280, 1)] * len(cams))
	assert tracker.sizes == [] and not any("Warning" in s for s in said)
	tracker.CheckSizes([(1024, 1280, 1), (512, 640, 1)] + [(1024, 1280, 1)] * (len(cams) - 2)) # binned 2 x 2
	assert tracker.sizes == [{"camera": names[1], "calibration": [1280, 1024], "feed": [640, 512]}]
	assert "Warning: {}'s frames are 640x512, its calibration's 1280x1024".format(names[1]) in Last(said)
	for cam in tracker.cameras:
		cam.size = None # a calibration without sizes: nothing to compare
	tracker.sizes = []
	tracker.CheckSizes([(512, 640, 1)] * len(cams))
	assert tracker.sizes == []


def test_the_log_says_which_animals_were_outside_the_cage(tmp_path):
	log = live.Log(str(tmp_path / "campy-live.npy"), 3, 2, 4, 30, animals3d=2)
	assert "outside_cage" in log.rows_type.names
	frames = [types.SimpleNamespace(hostTime=10, frameNumber=1, written=0, timeStamp=0.0) for _ in range(3)]
	for outside in ([True, False], [True, True]):
		row = np.zeros((), log.rows_type)
		row["frame"], row["read_ns"], row["done_ns"] = 1, 20, 30
		poses = pose3d.Poses(1, np.full((2, 4, 3), np.nan), np.full((2, 3), -1), np.zeros(2, int), np.full((2, 4), np.nan),
			np.array(outside))
		log.Add(row, frames, poses, 40)
		assert row["outside_cage"].tolist() == [int(o) for o in outside]
	assert log.Summary()["outside_cage"] == 3
	log.Close()


def test_a_cage_beside_the_calibration_is_a_changed_default_said_at_startup():
	changed = lambda context: [c.key for c in defaults.Relied({}, {}, context, program="campy-live")]
	assert "--cage" in changed({"cage": True}) and "--cage" not in changed({"cage": False})
	assert "--cage" not in [c.key for c in defaults.Relied({}, {"--cage": "command line"}, {"cage": True},
		program="campy-live")]


# ---------------------------------------------------------------- campy-live-view
