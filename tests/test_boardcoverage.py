"""
How well a calibration recording has covered its cameras with the board (campy/boardcoverage.py): what it counts, what it
says is missing, and that it never slows the cameras. The board is drawn (board_scene.py).
"""

import json, threading, time

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")
if not hasattr(cv2, "aruco") or not hasattr(cv2.aruco, "CharucoDetector"):
	pytest.skip("this OpenCV has no ChArUco detector", allow_module_level=True)

import board_scene as scene
from campy import boardcoverage, calibrate, livefeed
from test_livefeed import name, rings # noqa: F401 (rings: a fixture)

LIMITS = boardcoverage.LIMITS
NONE = (np.zeros(0, int), np.zeros((0, 2)))


@pytest.fixture(scope="module")
def picture():
	return scene.Picture()


@pytest.fixture(scope="module")
def detector(tmp_path_factory):
	path = tmp_path_factory.mktemp("board") / "board.toml"
	path.write_text(scene.TOML)
	return boardcoverage.Detector(boardcoverage.ReadBoard(path))


@pytest.fixture(scope="module")
def tour(picture, detector):
	# What one camera finds of a board shown all over its picture
	return [detector.Find(scene.Film(picture, at, turn)) for at, turn in scene.Tour(60)]


def Over(names, sets, apart=()):
	coverage = boardcoverage.Coverage(names, [scene.SIZE] * len(names), scene.BOARD)
	for found in sets:
		coverage.Add(found, apart)
	return coverage


def test_the_corners_are_found_where_the_board_was_drawn(picture, detector):
	at, turn = (30.0, -20.0, 500.0), (20.0, -15.0, 10.0)
	ids, corners = detector.Find(scene.Film(picture, at, turn))
	assert len(ids) > 80 # of 104
	T = scene.Turn(*turn)
	x, y = (ids % 13 + 1) * 20.0 - 140, (ids // 13 + 1) * 20.0 - 90
	world = np.array(at) + np.outer(x, T[:, 0]) + np.outer(y, T[:, 1])
	pixels = world @ scene.K.T
	pixels = pixels[:, :2] / pixels[:, 2:]
	assert np.abs(corners - pixels).max() < 1.0


def test_only_the_boards_own_markers_are_searched_and_nothing_found_changes(picture, detector):
	# The dictionary is cut to the board's 63 markers, for the time: the same corners as with all 1000, which is how
	# calibrat3 searches
	d = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_5X5_1000)
	p = cv2.aruco.DetectorParameters()
	p.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
	whole = cv2.aruco.CharucoDetector(cv2.aruco.CharucoBoard((14, 9), 20.0, 15.0, d), cv2.aruco.CharucoParameters(), p)
	assert detector.detector.getBoard().getDictionary().bytesList.shape[0] == 63
	for at, turn in scene.Tour(12):
		image = scene.Film(picture, at, turn)
		corners, ids = whole.detectBoard(image)[:2]
		mine = detector.Find(image)
		assert (ids is None and not len(mine[0])) or (np.array_equal(ids.ravel(), mine[0]) and
			np.array_equal(corners.reshape(-1, 2), mine[1]))


@pytest.mark.parametrize("lean", [0, 15, 35, 50])
def test_the_boards_lean_and_size_are_read_without_a_calibration(picture, detector, lean):
	near = boardcoverage.Pose(*detector.Find(scene.Film(picture, (0, 0, 450.0), (lean, 0, 25))), scene.BOARD)
	far = boardcoverage.Pose(*detector.Find(scene.Film(picture, (0, 0, 600.0), (lean, 0, 25))), scene.BOARD)
	assert near[0] == pytest.approx(lean, abs=4 if lean else 8) # facing the camera, a fraction of a pixel is degrees
	assert near[1] / far[1] == pytest.approx(600 / 450, rel=0.04)
	assert near[1] == pytest.approx(480 / 450, rel=0.05) # px per mm: the focal length over the distance


def test_coverage_grows_as_the_board_is_shown_around_until_it_is_enough(tour):
	coverage = Over(["Camera0", "Camera1"], [])
	areas, enough = [], []
	for found in tour:
		coverage.Add([found, found])
		judged = coverage.Judge()
		areas.append(judged["cameras"][0]["area"])
		enough.append(judged["enough"])
	assert areas == sorted(areas) and areas[0] < 0.4 < 0.7 < areas[-1]
	assert not enough[0] and enough[-1] and enough == sorted(enough) # once enough, it stays
	assert judged["missing"] == [] and all(not c["needs"] for c in judged["cameras"])


def test_a_camera_that_never_sees_the_board_is_named(tour):
	judged = Over(["top", "left", "right"], [[f, NONE, f] for f in tour]).Judge()
	assert not judged["enough"]
	assert judged["missing"] == ["left has not seen the board at all."] # and nothing about the others, or its pairs
	assert [bool(c["needs"]) for c in judged["cameras"]] == [False, True, False]


def test_two_cameras_that_share_no_views_are_named(tour):
	# Each sees it well, never at once: calibrat3 could place neither from the other
	sets = [[f, NONE] for f in tour] + [[NONE, f] for f in tour]
	judged = Over(["left", "right"], sets).Judge()
	assert not judged["enough"] and len(judged["missing"]) == 1
	assert "right shares no view with any other camera" in judged["missing"][0]
	assert "where right and left both see it" in judged["missing"][0]


def test_cameras_joined_through_a_third_are_enough_and_a_pair_apart_is_named(tour):
	# a-b and b-c share views, a-c none: the chain joins all three. d-e share only with each other
	joined = [[f, f, NONE] for f in tour] + [[NONE, f, f] for f in tour]
	assert Over("abc", joined).Judge()["enough"]
	apart = [[f, f, f, NONE, NONE] for f in tour] + [[NONE] * 3 + [f, f] for f in tour]
	judged = Over("abcde", apart).Judge()
	assert not judged["enough"] and len(judged["missing"]) == 1
	assert judged["missing"][0].startswith("d and e share no view with the others")


def test_a_board_held_still_is_one_view_however_long(tour):
	judged = Over(["Camera0", "Camera1"], [[tour[0], tour[0]]] * 200).Judge()
	camera = judged["cameras"][0]
	assert camera["seen"] == 200 and camera["views"] == 1 and judged["pairs"][0][1] == 1 and not judged["enough"]


def test_a_board_only_in_the_middle_is_not_enough(picture, detector):
	sets = []
	for i in range(80):
		at, turn = (25 * np.sin(i), 20 * np.cos(1.3 * i), 900.0 + 5 * i), (38 * np.sin(1.7 * i), 38 * np.cos(2.3 * i), 0)
		sets.append([detector.Find(scene.Film(picture, at, turn))] * 2)
	judged = Over(["Camera0", "Camera1"], sets).Judge()
	assert not judged["enough"]
	assert judged["cameras"][0]["views"] >= LIMITS["views"] and judged["cameras"][0]["area"] < LIMITS["area"]
	assert "of its picture" in judged["missing"][0] and "of the picture" in judged["cameras"][0]["needs"][0]


def test_frames_of_another_moment_share_no_view(tour):
	judged = Over(["Camera0", "Camera1"], [[f, f] for f in tour], apart=[1]).Judge()
	assert judged["pairs"][0][1] == 0 and judged["cameras"][1]["views"] > 20 and not judged["enough"]


# -- the board's description

def test_calibrat3_and_the_view_read_the_same_board_file(tmp_path):
	params = {"videoFilename": "calibration.mp4", "post": {"calibrate": {"calibrat3": "/somewhere", "board": {
		"board_x": 12, "square_length": 30}}}}
	path = calibrate.WriteBoard(str(tmp_path), params)
	board = boardcoverage.ReadBoard(path)
	assert (board["board_x"], board["board_y"], board["square_length"], board["dict_size"]) == (12, 9, 30.0, 1000)
	assert calibrate.UsedBoard(str(tmp_path), {"board_x": 5})["board_x"] == 12 # the file, not the settings
	before = (tmp_path / "board.toml").read_text()
	calibrate.WriteBoard(str(tmp_path), dict(params, post={"calibrate": {"calibrat3": "/somewhere"}}))
	assert (tmp_path / "board.toml").read_text() == before # one already there is kept


@pytest.mark.parametrize("params", [
	{"videoFilename": "video.mp4", "post": {"calibrate": {"calibrat3": "/somewhere"}}}, # not a calibration
	{"videoFilename": "calibration.mp4"}, {"videoFilename": "calibration.mp4", "post": None},
	{"videoFilename": "calibration.mp4", "post": {"calibrate": {}}}]) # calibrated by hand, with whatever board
def test_no_board_file_where_calibrat3_will_not_calibrate(tmp_path, params):
	assert calibrate.WriteBoard(str(tmp_path), params) is None and not list(tmp_path.iterdir())


@pytest.mark.parametrize("text", ["", "board_x = 14\n", scene.TOML.replace("14", "'wide'"), "not toml ["])
def test_a_board_file_that_says_no_board_is_refused_in_words(tmp_path, text):
	path = tmp_path / "board.toml"
	path.write_text(text)
	with pytest.raises(boardcoverage.BoardError):
		boardcoverage.ReadBoard(path)
	with pytest.raises(boardcoverage.BoardError):
		boardcoverage.ReadBoard(tmp_path / "none.toml")


@pytest.mark.parametrize("change", [{"dict_size": 77}, {"marker_length": 25.0}, {"dict_size": 50}]) # 50: too few markers
def test_a_board_opencv_can_not_look_for_is_refused_in_words(change):
	with pytest.raises(boardcoverage.BoardError):
		boardcoverage.Detector(dict(scene.BOARD, **change))


# -- from the live feed, written by campy's own writer

def Feeds(rings, prefix, n=2, slots=8, rate=10.0): # noqa: F811
	return [rings(livefeed.RingName(prefix, c), scene.SIZE, np.uint8, slots=slots, frameRate=rate, camera=c,
		cameraName="Camera{}".format(c)) for c in range(n)]


def test_the_watcher_follows_the_live_feed_and_writes_its_file(rings, tmp_path, picture): # noqa: F811
	prefix = name()
	writers = Feeds(rings, prefix)
	watcher = boardcoverage.Watcher([livefeed.RingName(prefix, c) for c in range(2)], scene.BOARD, str(tmp_path),
		clock=lambda: 0.0).Open()
	try:
		assert not watcher.Look() # no frame yet
		for n, (at, turn) in enumerate(scene.Tour(60), 1):
			image = scene.Film(picture, at, turn)
			writers[0].Write(image, n, n * 100_000_000)
			writers[1].Write(image if n > 5 else scene.Empty(), n, n * 100_000_000 + 2_000_000)
			assert watcher.Look() and not watcher.Look() # each set once
		judged, cells, corners = watcher.Snapshot()
		assert judged["looked"] == 60 and judged["enough"], judged["missing"]
		assert cells.shape == (2, boardcoverage.GRID, boardcoverage.GRID) and len(corners[0]) >= 6
		watcher.Write(last=True)
		assert json.loads((tmp_path / boardcoverage.FILE).read_text()) == json.loads(json.dumps(judged))
		assert [p.name for p in tmp_path.iterdir()] == [boardcoverage.FILE] # no half-written file left
	finally:
		watcher.Close()


def test_a_camera_a_frame_behind_shares_no_views(rings, picture): # noqa: F811
	prefix = name()
	writers = Feeds(rings, prefix, 3)
	watcher = boardcoverage.Watcher([livefeed.RingName(prefix, c) for c in range(3)], scene.BOARD).Open()
	try:
		for n, (at, turn) in enumerate(scene.Tour(8), 1):
			for c, w in enumerate(writers): # camera 2 lost a frame: its frame n is the next pulse's
				w.Write(scene.Film(picture, at, turn), n, (n + (c == 2)) * 100_000_000)
			watcher.Look()
		pairs = watcher.Snapshot()[0]["pairs"]
		assert pairs[0][1] > 0 and pairs[0][2] == pairs[1][2] == 0
	finally:
		watcher.Close()


def test_a_camera_that_stopped_does_not_stop_the_others_coverage(rings, picture): # noqa: F811
	prefix = name()
	writers = Feeds(rings, prefix, 3, slots=4)
	watcher = boardcoverage.Watcher([livefeed.RingName(prefix, c) for c in range(3)], scene.BOARD).Open()
	try:
		for n, (at, turn) in enumerate(scene.Tour(20), 1):
			for c, w in enumerate(writers):
				if c < 2 or n <= 3:
					w.Write(scene.Film(picture, at, turn), n, n * 100_000_000)
			watcher.Look()
		seen = [c["seen"] for c in watcher.Snapshot()[0]["cameras"]]
		assert seen[2] <= 3 and seen[0] == seen[1] and seen[0] >= 14
	finally:
		watcher.Close()


def test_a_detector_that_falls_behind_costs_the_cameras_nothing(rings, picture): # noqa: F811
	# A detector stuck on one set, as on a computer too slow for it: every frame is still written at once, and it then
	# goes on with the newest, the ones between passed over
	prefix = name()
	writers = Feeds(rings, prefix)
	watcher = boardcoverage.Watcher([livefeed.RingName(prefix, c) for c in range(2)], scene.BOARD, sleep=lambda s: None)
	inside, go = threading.Event(), threading.Event()

	class Stuck:
		def Find(self, gray):
			inside.set()
			assert go.wait(30)
			return NONE
	watcher.detector = Stuck()
	image = scene.Film(picture, (0, 0, 500.0))
	for w in writers:
		w.Write(image, 1, 100_000_000)
	watcher.Start()
	try:
		assert inside.wait(30)
		for n in range(2, 101):
			for w in writers:
				assert w.Write(image, n, n * 100_000_000) is not False
		assert all(livefeed_latest(w) == 100 for w in writers) # written while it was stuck
		go.set()
		deadline = time.monotonic() + 30
		while watcher.last < 100 and time.monotonic() < deadline:
			time.sleep(0.01)
		assert watcher.last == 100 and watcher.coverage.looked < 10 and watcher.failed is None
	finally:
		go.set()
		watcher.Stop()


def livefeed_latest(writer):
	reader = livefeed.RingReader(writer.name)
	try:
		return reader.Latest()
	finally:
		reader.Close()


def test_it_rests_as_long_as_it_works():
	# At most BUSY of a core, whatever a set takes: the clock moves only by what the detector and the rests take
	now, rests = [0.0], []

	class Slow(boardcoverage.Watcher):
		def __init__(self):
			self.stopping, self.clock = threading.Event(), lambda: now[0]
			self.readers, self.sleep = [], self.Rest

		def Open(self):
			pass

		def Over(self):
			return len(rests) >= 5

		def Look(self):
			now[0] += 0.9 # one set of 8 cameras, on a slow computer
			return True

		def Write(self, last=False):
			pass

		def Rest(self, seconds):
			rests.append(seconds)
			now[0] += seconds
	Slow().Run()
	assert rests == pytest.approx([0.9] * 5)


def test_a_detector_that_fails_ends_only_the_feedback(rings): # noqa: F811
	prefix, said = name(), []
	writers = Feeds(rings, prefix)
	watcher = boardcoverage.Watcher([livefeed.RingName(prefix, c) for c in range(2)], scene.BOARD, say=said.append)

	class Broken:
		def Find(self, gray):
			raise cv2.error("no")
	watcher.detector = Broken()
	for w in writers:
		w.Write(scene.Empty(), 1, 1)
	watcher.Start()
	watcher.thread.join(30)
	assert not watcher.thread.is_alive() and "coverage stopped" in said[0] and "recording" in said[0]
