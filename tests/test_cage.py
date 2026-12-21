"""
The cage (campy/pose3d.py's Cage): an animal whose 3D lands outside it is not
found, in campy-live's 3D step and in what campy-live-view draws; and the cage
drawn in campy-live-view from its floor's corners clicked in the cameras.
"""

import json, os, time, types

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from campy import defaults, live, pose3d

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

def drawn_view(tmp_path):
	from test_liveview import mice, row_for, three_cameras, cv2 # noqa: F401 (cv2: skips without OpenCV)
	cams, truth, keypoints, scores, order = mice()
	row = row_for(5, cams, truth, keypoints, scores, order)
	viewer, frames = three_cameras(cams, row)
	viewer.cagePath, viewer.cageUsed = str(tmp_path / "calibration.cage.json"), True
	viewer.Compose(frames, row) # the tiles' places, for the clicks
	return viewer, frames, row, cams


def click(viewer, c, X, button="left", release=True):
	# A click on camera c's tile where it shows the world point X (release False: the button held)
	from campy import liveview
	cell = [cell for cell in viewer.cells if cell[0] == c][0]
	scale, origin = viewer.Window(c)
	x, y = liveview.Place(viewer.calibration[c].Project(np.asarray(X, float)), scale, origin)
	key = viewer.Press(int(round(cell[2] + x)), int(round(cell[1] + y)), button)
	if release:
		viewer.Release()
	return key


def test_the_cage_is_made_from_its_floors_corners_clicked_in_the_cameras(tmp_path):
	viewer, frames, row, cams = drawn_view(tmp_path)
	from campy import liveview
	from test_liveview import like
	assert viewer.Key(ord("k")) and viewer.drawing == {}
	assert viewer.CageText()[0][0].startswith("Drawing the cage")
	assert viewer.Key(ord("]")) and viewer.cageHeight == 210
	for c in range(3):
		for k, X in enumerate(BOX):
			if (c, k) == (2, 2):
				click(viewer, c, X, "right") # camera 2 does not see corner 3
			else:
				click(viewer, c, X)
	assert len(viewer.draft[0]) == 4 and viewer.draft[2] is not None and viewer.scene.cageDraft is not None
	assert "cage: click corner 5" in viewer.Header(0, frames[0], row, ["a", "b", "c"], ["a", "b", "c"],
		viewer.ZoomOf(0))
	image = viewer.Compose(frames, row)
	c, y, x, h, w = viewer.cells[0]
	assert like(image[y:y + h, x:x + w], liveview.CAGE_DRAFT).sum() > 500
	assert viewer.Key(13) and viewer.drawing is None # Enter: saved
	cage = pose3d.Cage.Load(viewer.cagePath)
	assert np.allclose(cage.corners, BOX, atol=8) and cage.height == 210 # clicked to the tile's pixel
	assert viewer.cage is not None and viewer.scene.cage is not None
	image = viewer.Compose(frames, row)
	for c, y, x, h, w in viewer.cells: # on each camera's tile
		assert like(image[y:y + h, x:x + w], liveview.CAGE).sum() > 500
	y, x, h, w = viewer.sceneCell # and in 3D
	assert like(image[y:y + h, x:x + w], liveview.CAGE).sum() > 200
	assert viewer.CageText()[0][0].startswith("Cage: Cage(4 corners")


def test_corners_clicked_out_of_order_are_not_saved_and_esc_only_stops_drawing(tmp_path):
	viewer, frames, row, cams = drawn_view(tmp_path)
	viewer.Key(ord("k"))
	for c in range(3):
		for X in (BOX if c != 1 else BOX[::-1]):
			click(viewer, c, X)
	assert viewer.Key(13) and viewer.drawing is not None and not os.path.exists(viewer.cagePath)
	assert viewer.Key(8) and len(viewer.drawing[2]) == 3 # Backspace: the last camera clicked's last corner
	assert viewer.Key(27) and viewer.drawing is None # Esc stops drawing; the view goes on
	assert not viewer.Key(27) # and again: quits


@pytest.mark.parametrize("how", ["esc", "k", "recording ends", "view closes"])
def test_a_ready_cage_is_saved_when_drawing_stops_without_enter(tmp_path, how):
	# Drawn once for its calibration: stopping, the recording's end or the view closing keep a cage that is ready
	viewer, frames, row, cams = drawn_view(tmp_path)
	viewer.Key(ord("k"))
	for c in range(3):
		for X in BOX:
			click(viewer, c, X)
	assert viewer.CageStatus()[0][0].startswith("Ready: Enter saves the cage")
	if how == "esc":
		assert viewer.Key(27)
	elif how == "k":
		assert viewer.Key(ord("k"))
	elif how == "recording ends":
		viewer.FinishCage("the recording ended")
	else:
		viewer.Close()
	assert viewer.drawing is None and os.path.exists(viewer.cagePath)
	assert np.allclose(pose3d.Cage.Load(viewer.cagePath).corners, BOX, atol=8)


def test_a_cage_not_ready_is_not_saved_when_drawing_stops(tmp_path):
	viewer, frames, row, cams = drawn_view(tmp_path)
	viewer.Key(ord("k"))
	click(viewer, 0, BOX[0])
	viewer.FinishCage("the recording ended")
	assert viewer.drawing is None and not os.path.exists(viewer.cagePath)
	viewer.Key(ord("k"))
	viewer.Key(ord("k")) # nothing clicked: nothing to save
	assert viewer.drawing is None and not os.path.exists(viewer.cagePath)


def test_x_removes_the_cage(tmp_path):
	viewer, frames, row, cams = drawn_view(tmp_path)
	pose3d.Cage.FromClicks(clicks_of(cams, BOX), cams)[0].Save(viewer.cagePath)
	viewer.cageAt = None
	viewer.WatchCage()
	assert viewer.cage is not None
	viewer.Key(ord("k"))
	assert viewer.cageHeight == viewer.cage.height
	viewer.Key(ord("x"))
	assert viewer.drawing is None and viewer.cage is None and viewer.scene.cage is None
	assert not os.path.exists(viewer.cagePath) and os.path.exists(viewer.cagePath + ".old")


def tilted(degrees=12.0, turn=25.0, lift=40.0):
	# BOX tilted degrees about x (against the floor the mice walk on, z = 0), turned turn degrees about z (its sides
	# across the cameras' side) and lifted lift mm: (its corners, its up)
	R = Rotation.from_euler("zx", [turn, degrees], degrees=True).as_matrix()
	return np.asarray(BOX, float) @ R.T + [0, 0, lift], R @ [0, 0, 1]


def test_the_3d_view_stands_on_the_cages_floor_ahead_of_the_animals():
	# Owner, 10 December 2026: "the 3d grid doesn't automatically rotate its orientation to match the cage floor".
	# With a cage, up is its floor's normal (towards its top), the grid is on its floor, along its sides, and the view
	# is on it; mice going about on another plane don't move it. --up keeps up. Without the cage, the mice level it
	from test_liveview import TILE, posed, cv2 # noqa: F401 (cv2: skips without OpenCV)
	from campy import liveview
	cams = scene3d.rig()
	corners, up = tilted()
	cage = pose3d.Cage(corners, up, 150)
	truth = scene3d.scene(900, n=3) # on the floor z = 0, not the cage's
	scene = liveview.Scene(cams)
	for points in truth[:300]:
		scene.Learn(posed(points))
	assert np.degrees(np.arccos(scene.up @ [0, 0, 1])) < 1 # levelled with the mice
	mice = scene.up.copy()
	def on_the_cage(scene, up):
		assert scene.up == pytest.approx(up)
		assert np.cross(scene.e1, scene.e2) @ scene.up == pytest.approx(1) # right-handed
		assert scene.Ground() == pytest.approx(cage.origin) # the grid's middle: the cage floor's
		e = np.stack([scene.e1, scene.e2])
		assert np.abs((cage.corners - cage.origin) @ scene.up).max() < 1e-6 or up is not cage.up # on its floor
		sides = np.diff(np.vstack([cage.corners, cage.corners[:1]]), axis=0)
		sides = sides - np.outer(sides @ scene.up, scene.up)
		assert np.abs(liveview.Unit(sides[0]) @ e.T).max() == pytest.approx(1) # the grid along its sides
		side = scene.side - (scene.side @ scene.up) * scene.up # e1: the side nearest the cameras' side
		assert scene.e1 @ liveview.Unit(side) >= np.cos(np.radians(45)) - 1e-9
		assert scene.occupancy.basis[0] == pytest.approx(scene.target + scene.floor * scene.up)
		assert scene.occupancy.basis[1] == pytest.approx(scene.e1)
		px = scene.Project(cage.corners, TILE) # the view on it
		assert np.isfinite(px).all() and (px >= 0).all() and (px < TILE[::-1]).all()
	scene.SetCage(cage)
	assert scene.cage == pytest.approx(cage.Edges()) # drawn
	on_the_cage(scene, cage.up)
	assert np.degrees(np.arccos(scene.up @ mice)) > 11 # the cage's tilt, not the mice's floor
	for points in truth[300:600]:
		scene.Learn(posed(points))
	on_the_cage(scene, cage.up) # the mice don't move it
	assert len(scene.trails) == 3 and scene.occupancy.total.sum() > 0 # though their trails and occupancy are kept
	# Told up: it stays; the floor and grid are still the cage's
	told = liveview.Scene(cams, up=(0, 0.2, 1))
	told.SetCage(cage)
	on_the_cage(told, liveview.Unit((0, 0.2, 1)))
	# Without the cage, the mice level it again
	scene.SetCage(None)
	assert scene.cage is None
	for points in truth[600:]:
		scene.Learn(posed(points))
	assert np.degrees(np.arccos(scene.up @ [0, 0, 1])) < 1 and 0 <= scene.Ground()[2] <= 10


def test_a_cage_file_levels_the_views_floor_and_x_gives_it_back_to_the_mice(tmp_path):
	# The cage as the view reads it (drawn with k, or campy-cage's from the box's grid): its floor is the 3D view's
	viewer, frames, row, cams = drawn_view(tmp_path)
	corners, _ = tilted()
	pose3d.Cage.FromClicks(clicks_of(cams, corners), cams, 150)[0].Save(viewer.cagePath)
	viewer.cageAt = None
	viewer.WatchCage()
	cage = viewer.cage
	assert cage is not None and np.degrees(np.arccos(cage.up @ [0, 0, 1])) == pytest.approx(12, abs=0.5)
	assert viewer.scene.up == pytest.approx(cage.up) and viewer.scene.Ground() == pytest.approx(cage.origin)
	viewer.Compose(frames, row) # drawn on it
	viewer.Key(ord("k"))
	viewer.Key(ord("x")) # removed: the floor is the mice's again (what it was, until they level it)
	assert viewer.scene.cage is None and viewer.scene.cageFloor is None


def test_the_view_finds_the_cage_where_campy_live_says(tmp_path):
	from test_liveview import view_args, name, cv2 # noqa: F401
	from campy import liveview
	cams = scene3d.rig()
	calibration = str(tmp_path / "calibration.toml")
	write_calibration(calibration, cams)
	viewer = liveview.Viewer(view_args(name()))
	d = {"rings": viewer.ringNames, "cameras": ["a", "b", "c"], "calibration": calibration,
		"calibration_names": [c.name for c in cams], "animals": 3}
	viewer.Describe(dict(d))
	assert viewer.cagePath == pose3d.CagePath(calibration) and viewer.cageUsed is None # an older campy-live
	viewer.Describe(dict(d, cage=str(tmp_path / "mine.cage.json")))
	assert viewer.cagePath == str(tmp_path / "mine.cage.json") and viewer.cageUsed
	viewer.Describe(dict(d, cage=None)) # its --cage off: drawn beside the calibration, not used
	assert viewer.cagePath == pose3d.CagePath(calibration) and viewer.cageUsed is False


def test_a_corner_clicked_can_be_dragged_where_it_should_be(tmp_path):
	pytest.importorskip("cv2") # before campy.liveview, which needs it
	from campy import liveview
	viewer, frames, row, cams = drawn_view(tmp_path)
	viewer.Key(ord("k"))
	off = np.array(BOX[1], float) + [40, 30, 0] # corner 2 clicked off, in camera 0
	for c in range(3):
		for k, X in enumerate(BOX):
			click(viewer, c, off if (c, k) == (0, 1) else X)
	assert viewer.draft[1][1] > 20 # its cameras disagree
	# Pressed on it, it is picked up (no new corner), and moves with the mouse
	assert click(viewer, 0, off, release=False) is None and viewer.drag[:2] == ("corner", 0)
	assert len(viewer.drawing[0]) == 4
	cell = [cell for cell in viewer.cells if cell[0] == 0][0]
	scale, origin = viewer.Window(0)
	x, y = liveview.Place(cams[0].Project(np.array(BOX[1], float)), scale, origin)
	viewer.Move(int(round(cell[2] + x)), int(round(cell[1] + y)))
	viewer.Release()
	assert viewer.drag is None and len(viewer.drawing[0]) == 4 and viewer.draft[1][1] < 5
	# Or by its number, beside it: it keeps where it was from the mouse
	before = viewer.drawing[0][1]
	p = liveview.Place(np.asarray(before, float), scale, origin) + [cell[2], cell[1]]
	(tw, th), _ = liveview.cv2.getTextSize("2", liveview.FONT, 0.5, 1)
	label = np.round(p + [7 + tw / 2, -7 - th / 2]).astype(int)
	assert viewer.Press(*label) is None and viewer.drag[:3] == ("corner", 0, 1)
	viewer.Move(*(label + [20, 10]))
	viewer.Release()
	assert np.allclose(viewer.drawing[0][1], np.asarray(before) + np.array([20, 10]) / scale, atol=2 / scale.min())
	assert len(viewer.drawing[0]) == 4
	# A press away from any corner still adds one
	click(viewer, 0, (0, 0, 0))
	assert len(viewer.drawing[0]) == 5


def test_zoomed_a_drag_while_drawing_moves_the_picture_and_drops_no_corner(tmp_path):
	viewer, frames, row, cams = drawn_view(tmp_path)
	viewer.Key(ord("k"))
	c, y0, x0, h, w = viewer.cells[0]
	viewer.ZoomCamera(0, 3.0)
	before = viewer.ZoomOf(0).centre.copy()
	viewer.Press(x0 + w // 2, y0 + h // 2)
	viewer.Move(x0 + w // 2 + 2, y0 + h // 2 + 1) # a hand's tremble: still a click
	assert viewer.drag[0] == "press"
	viewer.Move(x0 + w // 2 + 60, y0 + h // 2 + 40)
	viewer.Release()
	assert viewer.drawing == {} and not np.allclose(viewer.ZoomOf(0).centre, before) # moved, no corner
	viewer.Press(x0 + w // 2, y0 + h // 2)
	viewer.Move(x0 + w // 2 + 2, y0 + h // 2 + 1)
	viewer.Release()
	assert len(viewer.drawing[0]) == 1 # released where pressed: a corner


def test_a_corners_cross_dragged_in_a_camera_is_that_corner_there(tmp_path):
	pytest.importorskip("cv2") # before campy.liveview, which needs it
	from campy import liveview
	viewer, frames, row, cams = drawn_view(tmp_path)
	viewer.Key(ord("k"))
	for c in (0, 1):
		for X in BOX:
			click(viewer, c, X)
	# Camera 2 has no corner: its crosses are where cameras 0 and 1 put them. Corner 3's, dragged a little
	c, y0, x0, h, w = viewer.cells[2]
	scale, origin = viewer.Window(2)
	x, y = np.round(liveview.Place(cams[2].Project(np.array(BOX[2], float)), scale, origin) + [x0, y0]).astype(int)
	viewer.Press(x, y)
	assert viewer.drag[:3] == ("corner", 2, 2) and 2 not in viewer.drawing # nothing yet
	viewer.Move(x + 6, y)
	viewer.Release()
	assert viewer.drawing[2][:2] == [None, None] and len(viewer.drawing[2]) == 3
	assert np.allclose(viewer.drawing[2][2], cams[2].Project(np.array(BOX[2], float)) + [6 / scale[0], 0], atol=2 / scale.min())
	# Clicked on a cross: that corner, where it was clicked
	x, y = np.round(liveview.Place(cams[2].Project(np.array(BOX[3], float)), scale, origin) + [x0, y0]).astype(int)
	viewer.Press(x, y)
	viewer.Release()
	assert len(viewer.drawing[2]) == 4
	assert np.allclose(viewer.drawing[2][3], cams[2].Project(np.array(BOX[3], float)), atol=2 / scale.min())


def test_while_drawing_the_view_says_what_is_missing_and_marks_the_camera_that_is_off(tmp_path):
	pytest.importorskip("cv2") # before campy.liveview, which needs it
	from campy import liveview
	from test_liveview import like
	viewer, frames, row, cams = drawn_view(tmp_path)
	viewer.Key(ord("k"))
	status = lambda: viewer.CageStatus()[0]
	assert status()[1] == liveview.WARN and "a cage needs 3" in status()[0]
	for c in range(3):
		for k, X in enumerate(BOX):
			click(viewer, c, np.array(X, float) + ([60, 0, 0] if (c, k) == (2, 0) else 0)) # camera 2's corner 1 off
	assert status()[1] == liveview.WARN and "Corner 1: Camera2 is" in status()[0] and "where the others put it" in status()[0]
	camera, X, px = viewer.draft[3][0]
	assert camera == 2 and np.allclose(X, BOX[0], atol=3) and px > 20
	lines = viewer.CageStatus()
	assert [color for _, color in lines[1:5]] == [liveview.WARN, liveview.FINE, liveview.FINE, liveview.FINE]
	# On camera 2's tile, its corner 1 in red, with a line to where the others put it
	image = viewer.Compose(frames, row)
	c, y, x, h, w = viewer.cells[2]
	assert like(image[y:y + h, x:x + w], liveview.WARN).sum() > 30
	c, y, x, h, w = viewer.cells[1]
	assert like(image[y:y + h, x:x + w], liveview.WARN).sum() > 30 # red in every camera
	# Enter: not saved, and why, in red, until the next change
	assert viewer.Key(13) and not os.path.exists(viewer.cagePath)
	assert viewer.CageStatus()[-1][1] == liveview.WARN and viewer.CageStatus()[-1][0].startswith("Not saved: corner 1")
	viewer.Key(8) # camera 2's last corner (4) taken back: the message goes
	assert not any(text.startswith("Not saved") for text, _ in viewer.CageStatus())
	viewer.drawing[2] = viewer.drawing[2][:0] # camera 2's clicks all gone: the others agree
	viewer.Draft()
	assert status() == ("Ready: Enter saves the cage (4 corners, 200 mm high); stopping (k, Esc), the recording's end "
		"or closing the view saves it too", liveview.FINE)


# ---------------------------------------------------------------- the cage file, version 2 (docs/cage-file.md)

def moved_rig(cams, R, t):
	# The same cameras with the world moved, X' = R X + t, as LUC3D's Set as New Calibration moves them:
	# R_c' = R_c Rᵀ, t_c' = t_c - R_c' t
	return [pose3d.Camera(c.name, c.K, c.dist, c.R @ R.T, c.t - (c.R @ R.T) @ t, c.size) for c in cams]


TURN = Rotation.from_euler("xyz", [170, -20, 35], degrees=True).as_matrix()
SHIFT = np.array([120.0, -40.0, 900.0])


def test_the_cage_file_keeps_the_box_its_points_and_planes_and_its_cameras(tmp_path):
	cams = scene3d.rig()
	cage = pose3d.Cage.FromClicks(clicks_of(cams, BOX, skip={(2, 2)}), cams, 150.0)[0] # right doesn't see corner 3
	path = str(tmp_path / "calibration.cage.json")
	cage.Save(path, made="test")
	d = json.load(open(path))
	# The box, as version 1 had it (what campy-live and LUC3D's parseCampyCage read), and what the writer adds
	assert d["kind"] == "campy cage" and d["version"] == 2 and d["made"] == "test"
	assert np.allclose(d["corners"], BOX, atol=1e-3) and d["height"] == 150.0 and np.allclose(d["up"], [0, 0, 1])
	# The same cage as named points and planes: each corner with its clicks, the top above it, the floor and walls
	points = {p["name"]: p for p in d["points"]}
	assert [p["name"] for p in d["points"]] == ["floor 1", "floor 2", "floor 3", "floor 4", "top 1", "top 2", "top 3",
		"top 4"]
	assert np.allclose(points["top 3"]["xyz"], np.array(BOX[2]) + [0, 0, 150], atol=1e-2)
	assert set(points["floor 1"]["clicks"]) == {"top", "left", "right"} and set(points["floor 3"]["clicks"]) == {"top", "left"}
	assert np.allclose(points["floor 2"]["clicks"]["left"], cams[1].Project(np.array(BOX[1], float)))
	assert "clicks" not in points["top 1"]
	assert [(p["name"], p["role"], p["points"]) for p in d["planes"]] == [("floor", "floor", [1, 2, 3, 4]),
		("wall 1", "wall", [1, 2, 6, 5]), ("wall 2", "wall", [2, 3, 7, 6]), ("wall 3", "wall", [3, 4, 8, 7]),
		("wall 4", "wall", [4, 1, 5, 8])]
	# The cameras it was measured against: the calibration's, world to camera, as anipose keeps them
	assert [c["name"] for c in d["cameras"]] == [c.name for c in cams]
	for c, cam in zip(d["cameras"], cams):
		assert np.allclose(pose3d.Rodrigues(c["rotation"]), cam.R, atol=1e-8)
		assert np.allclose(c["translation"], cam.t, atol=1e-5)
	got = pose3d.Cage.Load(path)
	assert np.allclose(got.corners, cage.corners, atol=1e-3) and got.points == d["points"] and got.planes == d["planes"]
	assert got.cameras == d["cameras"] and got.For(cams) == (got, None, False)


def test_rotation_vectors_are_rodrigues_inverse():
	rng = np.random.default_rng(1)
	for r in list(rng.normal(size=(50, 3))) + [np.zeros(3), [np.pi, 0, 0], [0, np.pi - 1e-6, 0], [1e-9, 0, 0],
			[0, 0, -np.pi + 1e-3]]:
		R = pose3d.Rodrigues(np.asarray(r, float))
		assert np.allclose(pose3d.Rodrigues(pose3d.RotationVector(R)), R, atol=1e-9)


def test_a_version_1_cage_file_reads_as_it_did(tmp_path):
	cams = scene3d.rig()
	clicks = {c.name: [c.Project(np.array(X, float)).tolist() for X in BOX] for c in cams}
	path = tmp_path / "old.cage.json"
	path.write_text(json.dumps(dict(kind="campy cage", version=1, units="the calibration's (mm)", corners=BOX,
		up=[0, 0, 1], height=120.0, margin=30.0, clicks=clicks, reproj_px=0.0)))
	cage, refused, moved = pose3d.Cage.LoadFor(str(path), cams)
	assert refused is None and not moved and cage.cameras is None and cage.height == 120.0
	points, planes = cage.Arena() # made from the box
	assert len(points) == 8 and [p["role"] for p in planes] == ["floor"] + ["wall"] * 4
	again = cage.ToJson()
	assert again["version"] == 2 and np.allclose(again["corners"], BOX) and "cameras" not in again
	# One drawn on another calibration is still refused by its clicks
	other = [scene3d.look_at(c.name, eye) for c, eye in zip(cams, [(40, 30, 700), (-560, -280, 450), (530, -300, 470)])]
	assert pose3d.Cage.LoadFor(str(path), other)[0] is None
	assert "can't be read" not in pose3d.Cage.LoadFor(str(tmp_path / "none.cage.json"), cams)[1]


def luc3d_points_and_planes(cams, tops=(180.0, 200.0, 220.0, 210.0), world=lambda X: np.asarray(X, float)):
	# A cage as LUC3D's Define Planes draws it: nodes A-D on the floor's corners, clicked in the first two cameras,
	# an "origin" node inside the floor, wall tops E-H at uneven heights; the floor plane named Ground, its nodes in
	# the other order with origin among them; world: where LUC3D's world is (the calibration's, or moved)
	points = [{"id": k + 1, "name": "ABCD"[k], "xyz": world(BOX[k]).tolist(),
		"clicks": {c.name: c.Project(np.array(BOX[k], float)).tolist() for c in cams[:2]}} for k in range(4)]
	points.append({"id": 5, "name": "origin", "xyz": world([0.0, 0.0, 0.0]).tolist()})
	points += [{"id": 6 + k, "name": "EFGH"[k], "xyz": world(np.array(BOX[k]) + [0, 0, tops[k]]).tolist()}
		for k in range(4)]
	planes = [{"id": 1, "name": "Ground", "points": [4, 3, 2, 1, 5]}] + [{"id": 2 + k, "name": "wall " + "ABCD"[k],
		"role": "wall", "points": [1 + k, 1 + (k + 1) % 4, 6 + (k + 1) % 4, 6 + k]} for k in range(4)]
	return points, planes


def test_the_box_from_points_and_planes_as_luc3d_draws_them(tmp_path):
	cams = scene3d.rig()
	points, planes = luc3d_points_and_planes(cams)
	for cameras in (pose3d.CameraPoses(cams), None): # up from the cameras' side, or from the walls'
		cage = pose3d.Cage.FromArena(points, planes, cameras)
		assert len(cage.corners) == 4 and cage.convex # origin, inside the floor, is not a corner
		assert sorted(map(tuple, np.round(cage.corners).tolist())) == sorted(map(tuple, np.array(BOX, float).tolist()))
		assert np.allclose(cage.up, [0, 0, 1]) and cage.height == 205.0 # the median of the walls' tops
		assert set(cage.clicks) == {"top", "left"} and cage.Check(cams) is None
		assert cage.points == points and cage.planes == planes # kept as drawn: LUC3D edits them
		assert not cage.Outside([0, 0, 100]) and cage.Outside([0, 0, 260])
	# A file with points and planes but no box: the box made from them, as campy-live reads it
	path = tmp_path / "planes.cage.json"
	path.write_text(json.dumps({"kind": "campy cage", "version": 2, "points": points, "planes": planes,
		"cameras": pose3d.CameraPoses(cams)}))
	cage, refused, _ = pose3d.Cage.LoadFor(str(path), cams)
	assert refused is None and cage.height == 205.0 and cage.margin == pose3d.CAGE_MARGIN
	# No floor, or no way to tell up
	with pytest.raises(ValueError, match="no floor"):
		pose3d.Cage.FromArena(points, planes[1:])
	with pytest.raises(ValueError, match="which way is up"):
		pose3d.Cage.FromArena(points, planes[:1])


def test_a_cage_moves_with_its_cameras_moved_rigidly_and_is_refused_on_others(tmp_path):
	cams = scene3d.rig()
	path = str(tmp_path / "calibration.cage.json")
	pose3d.Cage.FromClicks(clicks_of(cams, BOX), cams)[0].Save(path)
	was = pose3d.Cage.Load(path)
	moved = moved_rig(cams, TURN, SHIFT) # LUC3D's Set as New Calibration
	cage, refused, is_moved = pose3d.Cage.LoadFor(path, moved)
	assert refused is None and is_moved
	assert np.allclose(cage.corners, was.corners @ TURN.T + SHIFT, atol=1e-6) and np.allclose(cage.up, TURN @ was.up)
	assert np.allclose(cage.points[2]["xyz"], TURN @ was.points[2]["xyz"] + SHIFT, atol=1e-2)
	for c, cam in zip(cage.cameras, moved): # now measured against the cameras as they are
		assert np.allclose(pose3d.Rodrigues(c["rotation"]), cam.R, atol=1e-6) and np.allclose(c["translation"], cam.t, atol=1e-4)
	assert not cage.Outside(TURN @ [0, 0, 50] + SHIFT) and cage.Outside(TURN @ [0, 0, 500] + SHIFT)
	assert cage.clicks == was.clicks and cage.ClickError(moved) < 1e-3 # the pixels don't move
	# Without its cameras (version 1) it can't be moved: refused by its clicks, as before
	d = json.load(open(path))
	del d["cameras"]
	old = str(tmp_path / "old.cage.json")
	json.dump(d, open(old, "w"))
	assert "another calibration" in pose3d.Cage.LoadFor(old, moved)[1]
	# One camera moved on its own, or another calibration: not moved, and its clicks refuse it
	off = moved_rig(cams, TURN, SHIFT)
	off[1] = pose3d.Camera(off[1].name, off[1].K, off[1].dist, off[1].R, off[1].t + [5.0, 0, 0], off[1].size)
	assert pose3d.RigidMove(was.cameras, {c.name: (c.R, c.t) for c in off}) == "left is 5.0 mm from where its cameras put it"
	cage, refused, is_moved = pose3d.Cage.LoadFor(path, off)
	assert cage is None and "another calibration" in refused and not is_moved
	assert isinstance(pose3d.RigidMove(was.cameras[:1], {c.name: (c.R, c.t) for c in moved}), str) # 1 camera: not judged


def test_renamed_cameras_rename_its_clicks_points_and_cameras():
	cams = scene3d.rig()
	d = pose3d.Cage.FromClicks(clicks_of(cams, BOX), cams)[0].Renamed({"top": "Camera0", "left": "Camera1"}).ToJson()
	assert set(d["clicks"]) == {"Camera0", "Camera1", "right"}
	assert set(d["points"][0]["clicks"]) == {"Camera0", "Camera1", "right"}
	assert [c["name"] for c in d["cameras"]] == ["Camera0", "Camera1", "right"]


def test_campy_live_uses_a_cage_measured_in_a_moved_world(tmp_path, monkeypatch):
	# Drawn in LUC3D after its Set as New Calibration: the same cameras, the world moved; campy-live moves it back
	monkeypatch.setattr(live, "CAGE_EVERY_S", 0.0)
	said = []
	monkeypatch.setattr(live, "Say", said.append)
	cams = scene3d.rig()
	calibration = str(tmp_path / "calibration.toml")
	write_calibration(calibration, cams)
	moved = moved_rig(cams, TURN, SHIFT)
	pose3d.Cage.FromClicks(clicks_of(cams, BOX), moved)[0].Save(pose3d.CagePath(calibration))
	tracker = live.Pose3D(live_args(calibration), [c.name for c in cams])
	assert tracker.tracker.cage is not None and np.allclose(tracker.tracker.cage.corners, BOX, atol=1e-3)
	assert "moved with its cameras" in Last(said) and tracker.cages[-1]["moved"]
	mouse = scene3d.animal(np.array([20.0, 10, 0]), 0.3)
	ghost = ghost_of(cams, mouse)
	for f in range(3):
		tracker.Update(*views(cams, [[mouse]] * 3), f)
	assert tracker.Update(*views(cams, [[mouse], [ghost], [None]]), 3).outside.tolist() == [True]


def write_luc3d_project(path, cams, world_cams, points, planes, derived=("right",)):
	# A LUC3D project .slp as far as campy-cage --from-luc3d reads it: its session's calibration (world_cams: the
	# cameras in the world LUC3D drew in) and its Define Planes in sessions_json[0].metadata.lucid: nodes, planes and
	# where each was placed in each view (derived: views LUC3D only reprojected into, never clicked)
	h5py = pytest.importorskip("h5py")
	placements = {}
	for p in points:
		for view, xy in (p.get("clicks") or {}).items():
			placements.setdefault(view, []).append({"n": p["id"], "xy": xy})
	for view in derived:
		cam = [c for c in cams if c.name == view][0]
		placements[view] = [{"n": p["id"], "xy": cam.Project(np.array(BOX[0], float) + 40).tolist(), "derived": True}
			for p in points[:4]]
	session = {"calibration": {"cam_{}".format(k): {"name": c.name, "rotation": pose3d.RotationVector(c.R).tolist(),
		"translation": c.t.tolist(), "matrix": c.K.tolist(), "distortions": c.dist.tolist(), "size": [1280, 1024]}
		for k, c in enumerate(world_cams)}, "metadata": {"lucid": {"sessionName": "test",
		"planeNodes": [{"id": p["id"], "name": p["name"], "color": "#ff5252", "xyz": p["xyz"], "error": 0} for p in points],
		"planes": [{"id": q["id"], "name": q["name"], "color": "#4dd0e1", "nodeIds": q["points"], "filled": True}
			for q in planes],
		"planePlacements": [{"view": v, "planes": [q["id"] for q in planes], "points": pts}
			for v, pts in placements.items()]}}}
	with h5py.File(path, "w") as f:
		f.create_dataset("sessions_json", data=[json.dumps(session)], dtype=h5py.string_dtype())
	return path


def test_campy_cage_takes_the_cage_drawn_in_a_luc3d_project(tmp_path, capsys):
	pytest.importorskip("cv2")
	from campy import cagegrid
	cams = scene3d.rig()
	calibration = str(tmp_path / "calibration.toml")
	write_calibration(calibration, cams)
	# The project was re-based in LUC3D (Set as New Calibration): its cameras and nodes are in a moved world
	moved = moved_rig(cams, TURN, SHIFT)
	points, planes = luc3d_points_and_planes(cams, world=lambda X: TURN @ np.asarray(X, float) + SHIFT)
	slp = write_luc3d_project(str(tmp_path / "project.slp"), cams, moved, points, planes)
	assert cagegrid.Main([calibration, "--from-luc3d", slp]) == 0
	assert "moved with its cameras" in capsys.readouterr().out
	path = pose3d.CagePath(calibration)
	d = json.load(open(path))
	assert d["made"] == "luc3d" and d["source"]["file"] == "project.slp"
	cage, refused, is_moved = pose3d.Cage.LoadFor(path, cams) # as campy-live takes it: in the calibration's world now
	assert refused is None and not is_moved
	assert sorted(map(tuple, np.round(cage.corners).tolist())) == sorted(map(tuple, np.array(BOX, float).tolist()))
	assert np.allclose(cage.up, [0, 0, 1]) and abs(cage.height - 205.0) < 1e-6
	assert set(cage.clicks) == {"top", "left"} # not right's: LUC3D only reprojected into it
	names = {p["name"]: p for p in d["points"]} # LUC3D's nodes and planes, kept to be edited again
	assert set(names) == set("ABCDEFGH") | {"origin"} and np.allclose(names["A"]["xyz"], BOX[0], atol=1e-2)
	assert names["A"]["color"] == "#ff5252"
	assert [(q["name"], q["role"]) for q in d["planes"]] == [("Ground", "floor")] + [("wall " + k, "wall") for k in "ABCD"]
	# Again: the one before kept as .old. A project on other cameras: not saved
	other = [scene3d.look_at(c.name, eye) for c, eye in zip(cams, [(40, 30, 700), (-560, -280, 450), (530, -300, 470)])]
	slp2 = write_luc3d_project(str(tmp_path / "other.slp"), other, other,
		*luc3d_points_and_planes(other))
	out = str(tmp_path / "other.cage.json")
	assert cagegrid.Main([calibration, "--from-luc3d", slp2, "--out", out]) == 2 and not os.path.exists(out)
	assert "Not saved" in capsys.readouterr().out
	assert cagegrid.Main([calibration, "--from-luc3d", slp]) == 0 and os.path.exists(path + ".old")
	with pytest.raises(SystemExit):
		cagegrid.Main([calibration, str(tmp_path), "--from-luc3d", slp])


CAGE_FILES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cage_files")


def same_ring(a, b, atol=1e-2):
	# Two floors' corners in order around them, from any corner, either way
	a, b = np.asarray(a, float), np.asarray(b, float)
	if a.shape != b.shape:
		return False
	return any(np.allclose(np.roll(r, k, 0), b, atol=atol) for r in (a, a[::-1]) for k in range(len(a)))


def test_cage_files_read_as_expected():
	# The files campy and LUC3D both test against (tests/cage_files/README.md): campy finds what expected.json says
	expected = json.load(open(os.path.join(CAGE_FILES, "expected.json")))
	cams = pose3d.LoadCalibration(os.path.join(CAGE_FILES, expected["calibration"]))
	assert len(expected["files"]) == 5
	for name, e in expected["files"].items():
		cage = pose3d.Cage.Load(os.path.join(CAGE_FILES, name))
		assert same_ring(cage.corners, e["box"]["corners"]), name
		assert np.allclose(cage.up, e["box"]["up"], atol=1e-5) and abs(cage.height - e["box"]["height"]) < 1e-3, name
		assert cage.margin == e["box"]["margin"] and sorted(cage.clicks) == e["clicked_in"], name
		points, planes = cage.Arena()
		assert [p["name"] for p in points] == e["points"], name
		assert [[q["name"], q["role"], q["points"]] for q in planes] == e["planes"], name
		fitted, refused, moved = cage.For(cams)
		assert (refused is not None, moved) == (e["refused"], e["moved"]), name
		if fitted is not None:
			assert same_ring(fitted.corners, e["in_calibration"]["corners"]), name
			assert np.allclose(fitted.up, e["in_calibration"]["up"], atol=1e-5), name


def test_a_cage_goes_into_a_slp_as_luc3d_draws_it_and_comes_back_the_same(tmp_path):
	# campy-live-export and campy-label-pack put the cage in their .slp as LUC3D's Define Planes state
	# (cagefile.WriteLuc3dPlanes), which LUC3D draws in 3D. campy-cage --from-luc3d's reader, made for LUC3D's own
	# projects, finds the same cage there again, for each of the shared cage files
	h5py = pytest.importorskip("h5py")
	from campy import cagefile
	expected = json.load(open(os.path.join(CAGE_FILES, "expected.json")))
	for name in expected["files"]:
		cage = pose3d.Cage.Load(os.path.join(CAGE_FILES, name))
		slp = str(tmp_path / (name + ".slp"))
		with h5py.File(slp, "w") as f: # a session as sleap-io writes it, with something of LUC3D's own already there
			f.create_dataset("sessions_json", data=[np.bytes_(json.dumps({"calibration": {},
				"metadata": {"lucid": {"visibility": {"kept": True}}}}))], maxshape=(None,))
			cagefile.WriteLuc3dPlanes(f, cage)
		back = cagefile.FromLuc3d(slp)
		assert same_ring(back.corners, cage.corners), name
		assert np.allclose(back.up, cage.up, atol=1e-6) and abs(back.height - cage.height) < 1e-3, name
		lucid = cagefile.ReadLuc3dSession(slp)["metadata"]["lucid"]
		assert lucid["visibility"] == {"kept": True}, name
		points, planes = cage.Arena()
		assert [(n["id"], n["name"]) for n in lucid["planeNodes"]] == [(p["id"], p["name"]) for p in points], name
		assert [(q["id"], q["name"], q["nodeIds"]) for q in lucid["planes"]] == \
			[(q["id"], q["name"], q["points"]) for q in planes], name
		# The floor filled, its middle the view's origin and up its up; the walls open, so the animals show
		filled = [q["name"] for q in lucid["planes"] if q.get("filled")]
		assert filled == [q["name"] for q in planes if q["role"] == "floor"], name
		assert lucid["planeOrigin"]["sourcePlane"] == filled[0], name
		assert np.allclose(lucid["planeOrigin"]["origin"], np.mean(cage.corners, 0), atol=1e-6), name
		assert np.allclose(lucid["planeOrigin"]["zAxis"], cage.up), name
		# Each plane's edges go once around its outline
		for q in lucid["planes"]:
			ring = [a for a, _ in q["edges"]]
			assert [b for _, b in q["edges"]] == ring[1:] + ring[:1] and len(set(ring)) == len(ring), (name, q["name"])
	# A floor drawn in LUC3D with its origin node inside: the node stays on the plane, out of its outline
	lucid = cagefile.ReadLuc3dSession(str(tmp_path / "v2-planes-only.cage.json.slp"))["metadata"]["lucid"]
	origin = [n["id"] for n in lucid["planeNodes"] if n["name"] == "origin"][0]
	ground = [q for q in lucid["planes"] if q["name"] == "Ground"][0]
	assert origin in ground["nodeIds"] and all(origin not in e for e in ground["edges"]) and len(ground["edges"]) == 4


def test_a_planes_outline_leaves_out_points_inside_it():
	from campy import cagefile
	square = [[0, 0, 5], [10, 0, 5], [10, 10, 5], [0, 10, 5]]
	for order in ([0, 1, 2, 3], [2, 0, 3, 1]):
		pts = [square[i] for i in order] + [[5, 5, 5], [5, 0, 5]] # one inside, one on an edge
		ring = [order[i] for i in cagefile.Outline(pts) if i < 4]
		assert len(cagefile.Outline(pts)) == 4 and sorted(ring) == [0, 1, 2, 3]
		assert any(ring == list(np.roll([0, 1, 2, 3], k)) or ring == list(np.roll([3, 2, 1, 0], k)) for k in range(4))
