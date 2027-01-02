"""
How well a calibration recording has covered its cameras with the board (campy/boardcoverage.py): what it counts, what it
says is missing, and that the cameras never wait for it. The board is drawn (board_scene.py).
"""

import itertools, json, re, threading, time
from unittest import mock

import numpy as np
import pytest
from hypothesis import given, settings, strategies as st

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
	straight = int(np.flatnonzero(boardcoverage.BENDS == 0)[0]) # the drawn camera's lens bends nothing
	near, far = ([k[straight] for k in boardcoverage.Poses(*detector.Find(scene.Film(picture, (0, 0, away), (lean, 0, 25))),
		scene.BOARD, scene.SIZE)[1:]] for away in (450.0, 600.0))
	assert near[0] == pytest.approx(lean, abs=4 if lean else 8) # facing the camera, a fraction of a pixel is degrees
	assert near[1] / far[1] == pytest.approx(600 / 450, rel=0.04)
	assert near[1] == pytest.approx(960 / 450, rel=0.05) # px per mm: the focal length over the distance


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


def test_cameras_joined_only_through_a_third_are_not_enough_and_a_pair_apart_is_named(tour):
	# a-b and b-c share views, a-c none: one pair is all that joins a to the others, and one all that joins c, until the
	# board is held where a and c both see it. d-e share only with each other
	joined = [[f, f, NONE] for f in tour] + [[NONE, f, f] for f in tour]
	coverage = Over("abc", joined)
	judged = coverage.Judge()
	assert not judged["enough"] and judged["missing"] == judged["short"]["links"] == [ # asked for once, though it mends both
		"a shares enough views with b only: move the board where a and c both see it too (0 of 10 views)."]
	assert [c["needs"] for c in judged["cameras"]] == [["views shared with c too"], [], ["views shared with a too"]]
	for found in tour[:LIMITS["shared"]]:
		assert not coverage.Judge()["enough"]
		coverage.Add([found, NONE, found])
	assert coverage.Judge()["enough"]
	apart = [[f, f, f, NONE, NONE] for f in tour] + [[NONE] * 3 + [f, f] for f in tour]
	judged = Over("abcde", apart).Judge()
	assert not judged["enough"] and len(judged["missing"]) == 1
	assert judged["missing"][0].startswith("d and e share no view with the others")


def Joined(names, pairs, views=20):
	# Cameras that each saw the board well, and share that many views: pairs, as (camera, camera), or {(camera, camera): views}
	coverage = Over(names, [])
	coverage.looked, coverage.seen[:], coverage.views[:] = 60, [60] * len(names), [30] * len(names)
	coverage.cells[:] = 9
	coverage.Lean = lambda c: (35.0, 1.8)
	for a, b in pairs:
		coverage.pairs[a, b] = coverage.pairs[b, a] = pairs[a, b] if isinstance(pairs, dict) else views
	return coverage


HALVES = [p for half in ((0, 1, 2, 3), (4, 5, 6, 7)) for p in itertools.combinations(half, 2)]


@pytest.mark.parametrize("names, pairs, missing", [
	("ab", [(0, 1)], []), # two cameras are one pair, and can't be two
	("abc", [(0, 1), (1, 2), (0, 2)], []),
	# Two halves of 4, each well joined within: by one pair, however many views it shares, by two, and by three
	("abcdefgh", HALVES + [(3, 4)], ["e and f and g and h are joined to the others only by e with d: move the board where f and a both "
		"see it too (0 of 10 views)."]),
	("abcdefgh", HALVES + [(3, 4), (0, 5)], ["e and f and g and h are joined to the others only by f with a and by e with d: move the board "
		"where g and b both see it too (0 of 10 views)."]),
	("abcdefgh", HALVES + [(3, 4), (3, 5)], ["e and f and g and h are joined to the others only by e with d and by f with d: move the board "
		"where g and a both see it too (0 of 10 views)."]), # one view that d, e and f share gives these two
	("abcdefgh", HALVES + [(3, 4), (0, 5), (1, 6)], []),
	("abcdefgh", HALVES + [(3, 4), (2, 4), (3, 5)], []), # two such views, c with d and e, and d with e and f
	# A group of two cameras, the smallest there is; and four in a ring, each with its two neighbours: one pair of those that
	# face each other has to see it together
	("abcdef", HALVES[:6] + [(4, 5), (0, 4), (1, 5)], ["e and f are joined to the others only by e with a and by f with b: move the board "
		"where e and c both see it too (0 of 10 views)."]),
	("abcdef", HALVES[:6] + [(4, 5), (0, 4), (1, 5), (2, 4)], []),
	("abcd", [(0, 1), (1, 2), (2, 3), (0, 3)], ["b and c are joined to the others only by b with a and by c with d: move the board where c "
		"and a both see it too (0 of 10 views)."]),
	("abcd", [(0, 1), (1, 2), (2, 3), (0, 3), (0, 2)], []),
	# One camera with one other, among cameras that are well joined
	("abcde", HALVES[:6] + [(1, 4)], ["e shares enough views with b only: move the board where e and a both see it too (0 of 10 views)."]),
	("abcde", HALVES[:6] + [(1, 4), (2, 4)], []), # two pairs are enough for one camera
])
def test_one_camera_needs_two_pairs_with_the_others_and_a_group_three(names, pairs, missing):
	for views in (LIMITS["shared"], 500):
		judged = Joined(names, pairs, views).Judge()
		assert judged["missing"] == judged["short"]["links"] == missing and judged["enough"] == (not missing)


def test_the_pair_to_show_it_to_next_is_the_one_that_is_furthest():
	pairs = dict.fromkeys(HALVES + [(3, 4)], 20) | {(1, 6): 7, (0, 5): 4}
	[line] = Joined("abcdefgh", pairs).Judge()["missing"]
	assert line.endswith("move the board where g and b both see it too (7 of 10 views).")


def test_a_camera_that_has_not_seen_the_board_is_named_and_the_thin_join_of_the_others():
	coverage = Joined("abcd", [(0, 1), (1, 2)])
	coverage.seen[3] = coverage.views[3] = 0
	missing = coverage.Judge()["missing"]
	assert missing == ["d has not seen the board at all.", # and it isn't asked for in the other line
		"a shares enough views with b only: move the board where a and c both see it too (0 of 10 views)."]


def test_a_thin_join_of_a_camera_off_the_trigger_asks_for_the_trigger():
	coverage = Joined("abc", [(0, 1), (1, 2)])
	coverage.apart[2] = 50
	judged = coverage.Judge()
	assert judged["missing"] == ["c doesn't take its pictures at the same moments as the others. Are all the cameras on one trigger? If they "
		"are, one lost a frame before this view was opened: record this calibration again."]
	assert [c["needs"] for c in judged["cameras"]] == [[], [], ["the others' trigger"]]
	# Of the pairs that could be the second one, one of cameras on the trigger is asked for, though another is further
	coverage = Joined("abcd", {(0, 1): 20, (1, 2): 20, (0, 2): 20, (1, 3): 20, (2, 3): 9})
	coverage.apart[2] = 50
	assert coverage.Judge()["missing"] == ["d shares enough views with b only: move the board where d and a both see it too (0 of 10 views)."]


def Splits(n):
	for m in range(1, 2 ** (n - 1)):
		yield [c for c in range(n) if m >> c & 1], [c for c in range(n) if not m >> c & 1]


@st.composite
def shared(draw):
	n = draw(st.integers(2, 6))
	return n, {p: draw(st.sampled_from([0, 3, 9, 10, 40])) for p in itertools.combinations(range(n), 2)}


@settings(max_examples=300, deadline=None)
@given(shared(), st.integers(1, 3), st.integers(1, 3))
def test_it_is_enough_when_every_way_to_part_the_cameras_is_joined_by_that_many_pairs(cameras, one, group):
	# Counted here over every split, one by one; and doing what the lines say ends in enough
	n, pairs = cameras
	coverage = Joined("abcdef"[:n], pairs)

	def Counted():
		return all((coverage.pairs[np.ix_(A, B)] >= LIMITS["shared"]).sum() >= min(one if min(len(A), len(B)) == 1 else group,
			len(A) * len(B)) for A, B in Splits(n))
	with mock.patch.dict(LIMITS, joins=one, group_joins=group):
		for _ in range(n * n):
			judged = coverage.Judge()
			assert judged["enough"] == Counted() == (not judged["missing"])
			if judged["enough"]:
				break
			a, b = ("abcdef".index(k) for k in re.search(r"where (\w) and (\w) both see it", judged["missing"][0]).groups())
			assert coverage.pairs[a, b] < LIMITS["shared"] # it asks for one that isn't there yet
			coverage.pairs[a, b] = coverage.pairs[b, a] = LIMITS["shared"]
		assert judged["enough"]


def test_eighteen_cameras_are_judged_as_a_count_over_every_way_to_part_them():
	n, rng = 18, np.random.default_rng(880)
	parts = (np.arange(1, 2 ** (n - 1))[:, None] >> np.arange(n) & 1).astype(bool)
	small = np.minimum(parts.sum(1), n - parts.sum(1))
	found = []
	for _ in range(24): # two to four groups, each well joined within, and a few pairs between them
		group = rng.integers(0, rng.integers(2, 5), n)
		pairs = [(a, b) for a, b in itertools.combinations(range(n), 2) if rng.random() < (0.9 if group[a] == group[b] else 0.06)]
		across = sum((parts[:, a] != parts[:, b]).astype(int) for a, b in pairs)
		found.append(bool((across >= np.where(small == 1, LIMITS["joins"], LIMITS["group_joins"])).all()))
		assert Joined([chr(97 + c) for c in range(n)], pairs).Judge()["enough"] == found[-1]
	assert 6 <= sum(found) <= 18 # both verdicts came up


def test_no_limit_asks_for_more_pairs_than_thin_can_miss():
	# Thin finds the parts that one or two pairs hold. Asked for 4, a part held by 3 would be "enough" without a word
	assert 1 <= min(LIMITS["joins"], LIMITS["group_joins"]) and max(LIMITS["joins"], LIMITS["group_joins"]) <= 3


def test_groups_that_overlap_are_not_each_asked_for():
	# Eight cameras in a ring, each with its two neighbours: every two beside each other hang on two pairs. Four lines, not eight
	judged = Joined("abcdefgh", [(c, (c + 1) % 8) for c in range(7)] + [(0, 7)]).Judge()
	named = [re.match(r"(\w) and (\w) are joined to the others only by", line).groups() for line in judged["missing"]]
	assert len(named) == 4 and set.union(*map(set, named)) == set("abcdefgh")


def test_how_far_the_board_moved_goes_by_the_pictures_width():
	# A picture 1280 wide and 1024 high: 2% of its width is 25.6 px, of its height 20.5
	coverage = boardcoverage.Coverage(["Camera0"], [(1024, 1280)], None)
	corners = np.array([[x, y] for x in (100, 200, 300) for y in (100, 200, 300)], float)
	at = lambda px: boardcoverage.View(range(9), corners + [px, 0], (1024, 1280))
	assert not coverage.Moved(at(0), at(23), 0) and coverage.Moved(at(0), at(26), 0)


def test_a_frame_that_comes_between_the_two_readings_of_a_look_is_not_a_lost_one():
	# The feed's count is read before its newest frame's number: a frame in between makes that look, and no other, one short
	slips = boardcoverage.Slips(2, rate=30, slots=8)
	for k, between in enumerate((0, 0, 1, 0, 1, 1, 0, 0)):
		slips.Written(0, 10 * k + 1, 10 * k + 1 + between)
	assert slips.lost == {}
	for k in range(8, 8 + boardcoverage.SLIPPED_SETS): # short in every look: lost
		slips.Written(0, 10 * k, 10 * k + 2)
	assert slips.lost[0][0] == 2


@pytest.mark.parametrize("ended", [True, False])
def test_a_window_closed_before_the_recordings_end_says_that_it_counted_a_part(monkeypatch, ended):
	watcher, partial = boardcoverage.Watcher.__new__(boardcoverage.Watcher), [] # no feed, and no board to look for
	watcher.stopping, watcher.readers, watcher.clock = threading.Event(), [], time.monotonic
	watcher.sleep, watcher.say = (lambda seconds: watcher.stopping.set()), print
	monkeypatch.setattr(watcher, "Open", lambda: None)
	monkeypatch.setattr(watcher, "Look", lambda: False)
	monkeypatch.setattr(watcher, "Over", lambda: ended and watcher.stopping.is_set())
	monkeypatch.setattr(watcher, "Write", lambda last=False: partial.append(watcher.partial) if last else None)
	watcher.Run() # looks once; then Stop is asked for, as the recording ends or while it goes on
	assert partial == [None if ended else "it stopped before the recording ended"] and not getattr(watcher, "failed", None)


def test_a_board_held_still_is_one_view_however_long(tour):
	judged = Over(["Camera0", "Camera1"], [[tour[0], tour[0]]] * 200).Judge()
	camera = judged["cameras"][0]
	assert camera["seen"] == 200 and camera["views"] == 1 and judged["pairs"][0][1] == 1 and not judged["enough"]


def test_a_board_only_in_the_middle_is_not_enough(picture, detector):
	sets = []
	for i in range(80):
		at, turn = (25 * np.sin(i), 20 * np.cos(1.3 * i), 760.0 + 2 * i), (38 * np.sin(1.7 * i), 38 * np.cos(2.3 * i), 0)
		sets.append([detector.Find(scene.Film(picture, at, turn))] * 2)
	judged = Over(["Camera0", "Camera1"], sets).Judge()
	assert not judged["enough"]
	assert judged["cameras"][0]["views"] >= LIMITS["views"] and judged["cameras"][0]["area"] < LIMITS["area"]
	assert "of its picture" in judged["missing"][0] and "of the picture" in judged["cameras"][0]["needs"][0]


def test_a_board_that_never_leans_is_not_enough(picture, detector):
	sets = [[detector.Find(scene.Film(picture, at, (0, 0, turn[2])))] * 2 for at, turn in scene.Tour(40)]
	judged = Over(["Camera0", "Camera1"], sets).Judge()
	assert not judged["enough"] and "tilt" in judged["cameras"][0]["needs"] and "leaned at most" in judged["missing"][0]


def test_frames_of_another_moment_share_no_view(tour):
	judged = Over(["Camera0", "Camera1"], [[f, f] for f in tour], apart=[1]).Judge()
	assert judged["pairs"][0][1] == 0 and judged["cameras"][1]["views"] > 20 and not judged["enough"]
	# and moving the board can't help: it asks about the trigger, not for the board
	assert len(judged["missing"]) == 1 and "one trigger" in judged["missing"][0] and "move the board" not in \
		judged["missing"][0]


# -- the board's description

def test_calibrat3_and_the_view_read_the_same_board_file(tmp_path):
	path = calibrate.WriteBoard(str(tmp_path), "calibration.mp4", {"calibrate": {"calibrat3": "/somewhere", "board": {
		"board_x": 12, "square_length": 30}}})
	board = boardcoverage.ReadBoard(path)
	assert (board["board_x"], board["board_y"], board["square_length"], board["dict_size"]) == (12, 9, 30.0, 1000)
	assert calibrate.UsedBoard(str(tmp_path), {"board_x": 5})["board_x"] == 12 # the file, not the settings
	before = (tmp_path / "board.toml").read_text()
	calibrate.WriteBoard(str(tmp_path), "calibration.mp4", {"calibrate": {"calibrat3": "/somewhere"}})
	assert (tmp_path / "board.toml").read_text() == before # one already there is kept


@pytest.mark.parametrize("video, post", [
	("video.mp4", {"calibrate": {"calibrat3": "/somewhere"}}), # not a calibration
	("calibration.mp4", None), ("calibration.mp4", {"calibrate": {}})]) # calibrated by hand, with whatever board
def test_no_board_file_where_calibrat3_will_not_calibrate(tmp_path, video, post):
	assert calibrate.WriteBoard(str(tmp_path), video, post) is None and not list(tmp_path.iterdir())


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
		assert json.loads((tmp_path / boardcoverage.FILE).read_text()) == dict(json.loads(json.dumps(judged)), partial=None, open=False)
		assert [p.name for p in tmp_path.iterdir()] == [boardcoverage.FILE] # no half-written file left
	finally:
		watcher.Close()


def test_the_last_report_is_written_though_the_panel_was_reading_it(rings, tmp_path, monkeypatch): # noqa: F811
	# Windows refuses to replace a file another program has open: no later write comes to make up for the last one
	prefix = name()
	Feeds(rings, prefix)
	watcher = boardcoverage.Watcher([livefeed.RingName(prefix, c) for c in range(2)], scene.BOARD, str(tmp_path)).Open()
	replace, refused = boardcoverage.os.replace, []

	def Refuse(a, b):
		if len(refused) < 3:
			refused.append(b)
			raise PermissionError("in use")
		replace(a, b)
	monkeypatch.setattr(boardcoverage.os, "replace", Refuse)
	try:
		watcher.coverage.Add([NONE, NONE])
		watcher.Write(last=True)
		assert len(refused) == 3 and boardcoverage.ReadReport(tmp_path)["enough"] is False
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


def Fed(rings, tour, folder, frames, cameras=2, looks=2, rate=10.0, first=None): # noqa: F811
	# What the watcher says of a recording in which every camera sees the board all over its picture (tour: found once, for
	# the time). frames(c): camera c's frames, as (number, pulse, how late it came, s). Each frame goes into the feed when
	# it comes, and the watcher looks once every looks-th pulse, from the first-th on. The cameras' clocks each start at
	# their own time. Frames numbered from over 1: the ones before were written too
	prefix = name()
	writers = Feeds(rings, prefix, cameras, rate=rate)
	watcher = boardcoverage.Watcher([livefeed.RingName(prefix, c) for c in range(cameras)], scene.BOARD, str(folder)).Open()
	watcher.detector.Find = lambda image: tour[watcher.coverage.looked % len(tour)]
	enough = []
	try:
		coming = sorted((pulse / rate + late, c, number, pulse) for c in range(cameras) for number, pulse, late in frames(c))
		for c, w in enumerate(writers):
			w.written = frames(c)[0][0] - 1
		at = (first or looks) / rate
		for time_s, c, number, pulse in coming:
			while time_s > at + 0.01:
				if watcher.Look():
					enough.append(watcher.Snapshot()[0]["enough"])
				at += looks / rate
			writers[c].Write(scene.Empty(), number, int(time_s * 1e9), 1000.0 * c + pulse / rate)
		watcher.Look()
		watcher.Write(last=True)
		return watcher.Snapshot()[0], enough
	finally:
		watcher.Close()


def Pulses(n, without=(), late=None):
	# A camera's frames of n trigger pulses: none of those in without, numbered on from the last; late: {pulse: s}
	return [(i, p, (late or {}).get(p, 0.0)) for i, p in enumerate([p for p in range(1, n + 1) if p not in without], 1)]


@pytest.mark.parametrize("cameras", [2, 3])
@pytest.mark.parametrize("without, count", [([90], "a frame"), ([90, 91, 92], "3 frames"), (range(90, 110), "about 20 frames")])
def test_a_camera_that_loses_a_frame_is_named_and_it_is_never_enough_again(rings, tour, tmp_path, cameras, without, count): # noqa: F811
	# It was enough by then. calibrat3 would pair the rest of that camera's video with the wrong frames of the others, so
	# the recording is to be made again, and nothing asks for more of the board
	judged, enough = Fed(rings, tour, tmp_path, lambda c: Pulses(200, without if c == 1 else ()), cameras)
	assert enough[40] and not any(enough[-30:])
	assert judged["again"] and not judged["enough"] and judged["says"] == "Record this calibration again: Camera1 lost frames."
	line, = judged["missing"]
	assert line.startswith("Camera1 lost {}, ".format(count)) and "move the board" not in line
	assert judged["lost"][0]["camera"] == "Camera1" and 8 <= judged["lost"][0]["at_s"] <= 9
	assert judged["cameras"][1]["needs"][0] == "a new recording: it lost " + count
	report = boardcoverage.ReadReport(tmp_path)
	assert report["again"] and report["lost"] == judged["lost"]


def test_a_camera_that_loses_a_frame_early_is_not_asked_for_the_board(rings, tour, tmp_path): # noqa: F811
	# It can share no more views, however long the board is held where both see it
	judged, enough = Fed(rings, tour, tmp_path, lambda c: Pulses(60, [8] if c == 0 else ()))
	assert not any(enough) and judged["pairs"][0][1] < LIMITS["shared"]
	assert judged["again"] and len(judged["missing"]) == 1 and judged["missing"][0].startswith("Camera0 lost a frame")


def test_when_every_other_camera_loses_a_frame_they_are_the_ones_named(rings, tour, tmp_path): # noqa: F811
	judged, _ = Fed(rings, tour, tmp_path, lambda c: Pulses(100, [50] if c else ()), 3)
	assert [k["camera"] for k in judged["lost"]] == ["Camera1", "Camera2"]
	assert judged["says"] == "Record this calibration again: Camera1 and Camera2 lost frames."


@pytest.mark.parametrize("what", ["late", "held", "paused"])
def test_a_frame_that_is_only_late_is_not_a_lost_one(rings, tour, tmp_path, what): # noqa: F811
	# One camera's frames a whole frame late for 3 s, or held by its driver for 2 s and then all at once; or the trigger
	# pauses for every camera. By the cameras' own clocks none is missing: nothing is said, and it is enough
	late = {p: 0.1 for p in range(60, 90)} if what == "late" else {p: 1.95 - (p - 60) / 10 + p / 1e4 for p in range(60, 80)}
	def frames(c):
		if what == "paused":
			return [(n, n if n < 60 else n + 50, 0.0) for n in range(1, 151)]
		return Pulses(150, late=late if c == 1 else None)
	judged, _ = Fed(rings, tour, tmp_path, frames)
	assert judged["enough"] and not judged["again"] and judged["lost"] == [], judged["missing"]


def test_a_camera_that_runs_free_did_not_lose_a_frame(rings, tour, tmp_path): # noqa: F811
	# 3 % slower than the trigger: recording again as it is wouldn't help, so it says to put the cameras on one trigger first
	judged, _ = Fed(rings, tour, tmp_path, lambda c: [(n, n * (1.03 if c == 1 else 1), 0.0) for n in range(1, 201)])
	assert not judged["enough"] and judged["lost"] == [] and judged["adrift"][0]["camera"] == "Camera1", judged
	assert judged["says"] == "Record this calibration again: Camera1 ran out of step with the others."
	assert "Put every camera on one trigger, then record again" in judged["missing"][0]
	assert boardcoverage.ReadReport(tmp_path)["adrift"] == judged["adrift"]


@pytest.mark.parametrize("rate, looks, at", [(10.0, 2, 6), (60.0, 12, 1)])
def test_a_camera_unplugged_for_a_while_lost_those_frames(rings, tour, tmp_path, rate, looks, at): # noqa: F811
	# campy numbers its frames as the others' once it is back (unicam.FrameNumberBack), but its video doesn't have them.
	# At 60 frames a second the hole in its numbers has left the ring before the next look
	judged, _ = Fed(rings, tour, tmp_path, lambda c: [(n, n, 0.0) for n in range(1, 241) if c == 0 or not 60 <= n < 90],
		looks=looks, rate=rate)
	assert judged["again"] and judged["missing"][0].startswith("Camera1 lost about 30 frames, {} s into".format(at)), \
		judged["missing"]


def test_frames_lost_before_the_viewer_was_opened(rings, tour, tmp_path): # noqa: F811
	# Unplugged and back by then: its numbers and times are the others' again, but it wrote fewer frames than they say
	judged, _ = Fed(rings, tour, tmp_path, lambda c: [(n, n, 0.0) for n in range(1, 241) if c == 0 or not 60 <= n < 90],
		first=120)
	assert judged["again"] and judged["lost"] == [{"camera": "Camera1", "frames": 30, "at_s": None}]
	assert judged["missing"][0].startswith("Camera1 lost about 30 frames before this view was opened. ")
	assert boardcoverage.ReadReport(tmp_path)["lost"] == judged["lost"]


def test_a_frame_never_sent_before_the_first_look_is_told_beside_the_trigger(rings, tour, tmp_path): # noqa: F811
	# Out of step from the start, as a camera on another trigger is: it can't tell which, so it says what to do in each case
	judged, _ = Fed(rings, tour, tmp_path, lambda c: Pulses(120, [1] if c else ()))
	line, = judged["missing"]
	assert not judged["enough"] and not judged["again"] and "Are all the cameras on one trigger?" in line
	assert "record this calibration again" in line and "move the board" not in line


def test_a_viewer_opened_after_a_frame_was_lost_still_says_so(rings, tour, tmp_path): # noqa: F811
	# From the first viewer's file; and a late viewer that sees a frame lost says so over an earlier one's "enough"
	Fed(rings, tour, tmp_path, lambda c: Pulses(100, [50] if c else ()))
	judged, _ = Fed(rings, tour, tmp_path, lambda c: Pulses(60))
	assert judged["again"] and judged["lost"] == boardcoverage.ReadReport(tmp_path)["lost"]
	(tmp_path / boardcoverage.FILE).write_text(json.dumps({"enough": True, "says": "a", "missing": []}))
	Fed(rings, tour, tmp_path, lambda c: [(n + 300, p + 300, late) for n, p, late in Pulses(100, [50] if c else ())])
	assert boardcoverage.ReadReport(tmp_path)["again"]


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


def test_a_detector_that_fails_ends_only_the_feedback_and_says_it_counted_a_part(rings, tmp_path): # noqa: F811
	prefix, said = name(), []
	writers = Feeds(rings, prefix)
	watcher = boardcoverage.Watcher([livefeed.RingName(prefix, c) for c in range(2)], scene.BOARD, str(tmp_path),
		say=said.append)

	class Breaks:
		found = 0

		def Find(self, gray):
			self.found += 1
			if self.found > 2: # the second set
				raise cv2.error("no")
			return NONE
	watcher.detector = Breaks()
	for w in writers:
		w.Write(scene.Empty(), 1, 1)
	watcher.Start()
	deadline = time.monotonic() + 30
	while not (watcher.coverage and watcher.coverage.looked) and time.monotonic() < deadline:
		time.sleep(0.005)
	for w in writers:
		w.Write(scene.Empty(), 2, 100_000_001)
	watcher.thread.join(30)
	assert not watcher.thread.is_alive() and "coverage stopped" in said[0] and "recording" in said[0]
	report = boardcoverage.ReadReport(tmp_path)
	assert not report["enough"] and report["partial"] == "it stopped before the recording ended"


def test_a_viewer_opened_late_says_so_and_does_not_undo_what_an_earlier_one_saw(rings, tmp_path): # noqa: F811
	prefix = name()
	writers = Feeds(rings, prefix) # 10 frames a second
	names = [livefeed.RingName(prefix, c) for c in range(2)]
	for w in writers:
		w.Write(scene.Empty(), 300, 1)
	for earlier, kept in ((None, False), ({"enough": False, "says": "a", "missing": ["b"]}, False),
			({"enough": True, "says": "a", "missing": []}, True)):
		if earlier is not None:
			(tmp_path / boardcoverage.FILE).write_text(json.dumps(earlier))
		watcher = boardcoverage.Watcher(names, scene.BOARD, str(tmp_path)).Open()
		try:
			assert watcher.Look()
			watcher.Write()
			report = boardcoverage.ReadReport(tmp_path)
			assert report["enough"] == kept and (report["partial"] is None if kept else
				report["partial"] == "it was opened 30 s into the recording")
		finally:
			watcher.Close()


def test_a_board_no_camera_finds_is_said_once_and_then_doubted():
	coverage = Over(["Camera0", "Camera1"], [[NONE, NONE]])
	assert coverage.Judge()["missing"] == ["No camera has seen the board yet."]
	for _ in range(boardcoverage.DOUBT_AFTER):
		coverage.Add([NONE, NONE])
	missing, = coverage.Judge()["missing"]
	assert "14 x 9 squares of 20 mm" in missing and "DICT_5X5_1000" in missing


# -- in campy-live-view

def Calibrating(rings, recording, prefix, n=2, toml=scene.TOML): # noqa: F811
	# A calibration recording's feeds, as campy-acquire's cameras make them, its board.toml in its folder
	recording.mkdir(exist_ok=True)
	if toml is not None:
		(recording / "board.toml").write_text(toml)
	return [rings(livefeed.RingName(prefix, c), scene.SIZE, np.uint8, slots=8, frameRate=10.0, camera=c,
		cameraName="Camera{}".format(c), description=json.dumps({"kind": livefeed.CAMERA_KIND,
		"folder": str(recording / "Camera{}".format(c))})) for c in range(n)]


def Args(prefix, *extra):
	from campy import liveview
	return liveview.ParseArgs(["--name", prefix, "--cameras", "2", "--no-window", "--priority", "normal"] + list(extra))


def Shown(viewer, writers, images, start=1):
	# Each image set through the feed, the view's own watcher looking at every one; the last view drawn
	for n, frames in enumerate(images, start):
		for c, w in enumerate(writers):
			w.Write(frames[c], n, n * 100_000_000)
		deadline = time.monotonic() + 30
		while (viewer.board.coverage is None or viewer.board.coverage.looked < n) and time.monotonic() < deadline:
			time.sleep(0.002)
	viewer.lastRow = viewer.lastRaw = 0.0
	viewer.lastRow = time.monotonic() - 1
	return viewer.Step()[0]


def Green(image, cell, tile):
	# How much greener than red the tile's picture is, there
	y, x, h, w = tile[1:]
	part = image[y + int(h * cell[0]):y + int(h * cell[0]) + 6, x + int(w * cell[1]):x + int(w * cell[1]) + 6].astype(int)
	return (part[..., 1] - part[..., 2]).mean()


def test_the_view_shows_a_calibrations_coverage_and_keeps_it_after_the_end(rings, tmp_path, picture, monkeypatch): # noqa: F811
	from campy import liveview
	monkeypatch.setattr(boardcoverage, "SETS_PER_S", 1e6) # every set: the test paces it
	monkeypatch.setattr(boardcoverage, "BUSY", 1.0)
	prefix = name()
	writers = Calibrating(rings, tmp_path / "rec", prefix)
	viewer = liveview.Viewer(Args(prefix))
	try:
		viewer.Check()
		assert viewer.board is not None
		left = scene.Film(picture, (-110, 0, 520.0), (10, 0, 0))
		image = Shown(viewer, writers, [[left, scene.Empty()]])
		tiles = viewer.cells
		assert Green(image, (0.5, 0.2), tiles[0]) > 30 and abs(Green(image, (0.5, 0.95), tiles[0])) < 5
		assert abs(Green(image, (0.5, 0.2), tiles[1])) < 5 # the other camera saw none
		said = [text for text, _ in viewer.PanelText(None)]
		assert "Not enough" in said[0] and any("Camera1 has not seen the board" in s for s in said)
		tour = [[scene.Film(picture, at, turn)] * 2 for at, turn in scene.Tour(60)]
		image = Shown(viewer, writers, tour, start=2)
		text, colour = viewer.PanelText(None)[0]
		assert "enough for calibrat3" in text and colour == liveview.COVERED, viewer.PanelText(None)[:4]
		assert viewer.Strips(300).shape[1] == 300 # the pairs' table
		for w in writers:
			w.Close()
		viewer.Check()
		assert viewer.board is None and viewer.readers is None
		assert "enough for calibrat3" in viewer.PanelText(None)[0][0] # what the recording came to stays
		assert boardcoverage.ReadReport(tmp_path / "rec") == {"enough": True, "says": text, "missing": [],
			"partial": None, "again": False, "lost": [], "adrift": [], "short": {"cameras": [], "links": []}, "open": False,
			"notes": []} # it saw the recording to its end
	finally:
		viewer.Close()


@pytest.mark.parametrize("toml, extra, started", [(None, [], False), (scene.TOML, ["--no-coverage"], False),
	("nonsense", [], False), (scene.TOML, [], True)])
def test_only_a_calibration_recording_is_searched_for_a_board(rings, tmp_path, toml, extra, started): # noqa: F811
	from campy import liveview
	prefix = name()
	writers = Calibrating(rings, tmp_path / "rec", prefix, toml=toml)
	viewer = liveview.Viewer(Args(prefix, *extra))
	try:
		viewer.Check()
		assert (viewer.board is not None) == started and viewer.readers is not None
		for w in writers:
			w.Write(scene.Empty(), 1, 1)
		viewer.lastRow = time.monotonic() - 1
		assert viewer.Step() is not None # the view goes on either way
	finally:
		viewer.Close()


def test_a_zoomed_tile_tints_the_same_part_of_the_picture():
	# The tint goes with the picture, whatever the tile's zoom: cell (row 2, column 5) of 8
	from campy import liveview
	coverage = boardcoverage.Coverage(["Camera0"], [scene.SIZE], scene.BOARD)
	coverage.cells[0, 2, 5] = 1
	covered = (coverage.Judge(), coverage.cells, [None])
	h, w = scene.SIZE
	for scale, origin in ((0.25, (0.0, 0.0)), (1.0, (700.0, 200.0))):
		tile = np.zeros((256, 320, 3), np.uint8)
		liveview.DrawCoverage(tile, covered, 0, scene.SIZE, np.array([scale, scale]), np.array(origin))
		ys, xs = np.nonzero(tile[:200, :, 1] == 70) # above the text at its foot
		left, top = (5 * w / 8 - origin[0]) * scale, (2 * h / 8 - origin[1]) * scale
		assert abs(xs.min() - left) <= 1 and abs(ys.min() - top) <= 1
		assert abs(xs.max() + 1 - min(320, left + w / 8 * scale)) <= 1


# -- a whole recording, by campy-acquire

def test_a_whole_calibration_recording_with_the_coverage_on_and_off(tmp_path, picture):
	# Two emulated cameras play a board shown around; the second never sees it. campy-acquire writes board.toml, its own
	# campy-live-view finds the board in the live feed and writes what it covered, naming the second camera. The same
	# recording with the coverage off has the same frames. (An emulated camera waits for whoever reads it late, so equal
	# counts don't show that a real one would lose none: test_a_detector_that_falls_behind_costs_the_cameras_nothing
	# has what that rests on)
	import imageio, os, subprocess, sys
	from campy import manifest
	import imageio_ffmpeg
	for camera, sees in (("Camera0", True), ("Camera1", False)):
		(tmp_path / camera).mkdir()
		w = imageio_ffmpeg.write_frames(str(tmp_path / camera / "calibration.mp4"), scene.SIZE[::-1], pix_fmt_in="gray",
			fps=20, macro_block_size=16, ffmpeg_log_level="error", output_params=["-crf", "15"])
		w.send(None)
		for at, turn in scene.Tour(60):
			w.send(np.ascontiguousarray(scene.Film(picture, at, turn) if sees else scene.Empty()))
		w.close()
	env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), PYTHONUNBUFFERED="1")
	for key in (manifest.LAUNCHER_ENV, livefeed.FEED_ENV, "IMAGEIO_FFMPEG_EXE"):
		env.pop(key, None)
	counts = {}
	for coverage in ("--coverage", "--no-coverage"):
		config = tmp_path / "config.yaml"
		config.write_text("\n".join(["numCams: 2", 'cameraMake: "emu"', 'videoFolder: "{}"'.format(tmp_path.as_posix()),
			'videoFilename: "emucalibration.mp4"', "frameRate: 20", "recTimeInSec: 6", "chunkLengthInSec: 1",
			"displayFrameRate: 5", 'pixelFormatInput: "gray"', 'pixelFormatOutput: "yuv420p"', "gpuID: -1",
			'codec: "h264"', 'preflight: "off"', 'liveFeedName: "{}"'.format(name()),
			"post:", "  calibrate: {calibrat3: '/not/here'}", ""]))
		code = ("import sys; option = sys.argv.pop()\n"
			"from campy import acquireview\n"
			"args = acquireview.Args\n"
			"acquireview.Args = lambda p: args(p) + ['--no-window', '--priority', 'normal', option]\n"
			"from campy.campy import Main; Main()")
		before = set(tmp_path.iterdir())
		proc = subprocess.run([sys.executable, "-c", code, str(config), coverage], cwd=str(tmp_path), env=env,
			capture_output=True, text=True, timeout=120)
		assert proc.returncode == 0, proc.stdout + proc.stderr
		folder, = [d for d in set(tmp_path.iterdir()) - before if d.is_dir()]
		assert boardcoverage.ReadBoard(folder / "board.toml")["board_x"] == 14
		counts[coverage] = []
		for camera in ("Camera0", "Camera1"):
			video = imageio.get_reader(str(folder / camera / "calibration_images" / "emucalibration.mp4"))
			try:
				counts[coverage].append(video.count_frames())
			finally:
				video.close()
		log = (folder / "campy-live-view.log").read_text()
		if coverage == "--no-coverage":
			assert not (folder / boardcoverage.FILE).exists()
			continue
		report = json.loads((folder / boardcoverage.FILE).read_text())
		assert report["cameras"][0]["views"] >= 5 and report["cameras"][0]["area"] > 0.4, log
		assert not report["enough"] and "Camera1 has not seen the board at all." in report["missing"], log
		assert not report["again"], log # no camera lost a frame
	assert counts["--coverage"] == counts["--no-coverage"] == [120, 120]


def test_a_recording_in_which_a_camera_misses_a_trigger_pulse_is_to_be_made_again(tmp_path):
	# campy-acquire with two emulated cameras, the second missing a pulse (CAMPY_EMU_FAULTS): its own viewer sees it in
	# the live feed, by the numbers, times and clocks campy gives real cameras' frames
	import os, subprocess, sys
	from campy import manifest
	import imageio_ffmpeg
	for camera in ("Camera0", "Camera1"):
		(tmp_path / camera).mkdir()
		w = imageio_ffmpeg.write_frames(str(tmp_path / camera / "calibration.mp4"), (320, 256), pix_fmt_in="gray", fps=10,
			macro_block_size=16, ffmpeg_log_level="error")
		w.send(None)
		for _ in range(20):
			w.send(np.full((256, 320), 90, np.uint8))
		w.close()
	env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), PYTHONUNBUFFERED="1",
		CAMPY_EMU_FAULTS="1:miss@40")
	for key in (manifest.LAUNCHER_ENV, livefeed.FEED_ENV, "IMAGEIO_FFMPEG_EXE"):
		env.pop(key, None)
	config = tmp_path / "config.yaml"
	config.write_text("\n".join(["numCams: 2", 'cameraMake: "emu"', 'videoFolder: "{}"'.format(tmp_path.as_posix()),
		'videoFilename: "emucalibration.mp4"', "frameRate: 10", "recTimeInSec: 9", "chunkLengthInSec: 1",
		"displayFrameRate: 5", 'pixelFormatInput: "gray"', 'pixelFormatOutput: "yuv420p"', "gpuID: -1", 'codec: "h264"',
		'preflight: "off"', 'liveFeedName: "{}"'.format(name()), "post:", "  calibrate: {calibrat3: '/not/here'}", ""]))
	code = ("from campy import acquireview\n"
		"args = acquireview.Args\n"
		"acquireview.Args = lambda p: args(p) + ['--no-window', '--priority', 'normal']\n"
		"from campy.campy import Main; Main()")
	before = set(tmp_path.iterdir())
	proc = subprocess.run([sys.executable, "-c", code, str(config)], cwd=str(tmp_path), env=env, capture_output=True,
		text=True, timeout=120)
	assert proc.returncode == 0, proc.stdout + proc.stderr
	folder, = [d for d in set(tmp_path.iterdir()) - before if d.is_dir()]
	report = boardcoverage.ReadReport(folder)
	assert report["again"] and [k["camera"] for k in report["lost"]] == ["Camera1"], (report,
		(folder / "campy-live-view.log").read_text())
	assert report["lost"][0]["frames"] == 1 and 2.5 < report["lost"][0]["at_s"] < 4.5
