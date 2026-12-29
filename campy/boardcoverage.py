"""
How well a calibration recording has covered its cameras with the ChArUco
board, while it records: campy-live-view shows it, so that a poor calibration
is noticed before the recording stops (docs/calibration.md).

It only gives feedback. calibrat3 (campy/calibrate.py) makes the calibration
afterwards, from the videos, and nothing here is read by it.

- The board is the recording's own board.toml, which campy-acquire writes at
  the start from the settings the calibrate step uses (calibrate.WriteBoard),
  and which calibrat3 then reads: one file, so the two can't disagree. A
  recording without one gets no coverage (or campy-live-view --board).
- The frames are the live feed's (campy/livefeed.py), read by a thread of
  campy-live-view's, a program of its own at a low priority. It takes the
  newest frame number every camera has, looks at no more than SETS_PER_S of
  them a second, and skips whatever came meanwhile: the camera processes never
  wait for it.
- The corners are found by OpenCV's ChArUco detector, set as calibrat3 sets
  its own (Detector).

Per camera (Coverage):
  views     frames with the board usable (MIN_CORNERS corners, as calibrat3),
            and moved since the last one counted: a board held still is one
  area      the share of the picture's GRID x GRID cells a corner has been in
            (calibrat3's coverageFraction, over every usable view)
  tilts     how far the board leaned from facing the camera, degrees
  nearness  how large it looked, px per mm: far to near
Tilt and size come from the board's homography alone (Pose), so they need no
calibration of the lens, which is what is being made.

Between cameras: the views each pair shares (MIN_COMMON corners in both, as
calibrat3 asks), and whether a chain of pairs with enough of them joins every
camera: calibrat3 places each camera from its neighbour in that chain.

A camera that loses a frame (Slips) spoils the recording, whatever the board
does: its video is a frame shorter, and calibrat3 pairs the videos by frame
number, so from there on it pairs that camera's pictures with the wrong ones
of the others. The coverage then says which camera, and to record again.

Judge says what is missing, and "enough" when nothing is. Its limits are
in LIMITS, with where they come from.
"""

import collections, math, os, threading, time

import numpy as np

from campy import livefeed, strictjson

FILE = "calibration_coverage.json" # in the recording's folder: the panel reads it, and it stays with the videos
GRID = 8 # cells a side, as calibrat3's coverageFraction
MIN_CORNERS = 6 # in a camera's view, for it to be usable (calibrat3's --min-corners)
MIN_COMMON = 10 # the same corners in both cameras, for a shared view (calibrat3's --min-covisible)
MOVED = 0.02 # of the picture's width: the board moved this far (its corners, on average) since the last view counted
SETS_PER_S = 5.0 # sets of frames looked at a second, at most: calibrat3 samples 300 of a 60 s recording
BUSY = 0.5 # of one CPU core at most: after a set that took t seconds, it rests for at least t (1 / BUSY - 1)
WRITE_EVERY_S = 1.0 # FILE, while it changes
LATE_S = 5.0 # the first frame looked at is later than this in the recording: the viewer was opened after its start
SLIPPED_SETS = 3 # sets in a row a camera is the same whole number of frames late, before it is said to have lost them
DOUBT_AFTER = 50 # sets looked at (10 s or more) with the board in none: perhaps it is another board
# Enough, for calibrat3: from past calibration recordings of 3 to 8 cameras, each calibrated again from parts of its
# detections and scored on all of them (docs/calibration.md gives the numbers). views and shared are what told the good
# from the bad; area and tilt are floors under every good recording (the least were 0.31 and 37 degrees)
LIMITS = {"views": 20, "area": 0.2, "tilt": 15.0, "shared": 10}


class BoardError(Exception):
	pass


# ------------------------------------------------------------------ the board, and finding it

def ReadBoard(path):
	"""
	The board of a board.toml (calibrat3's and sleap-anipose's keys): {board_x, board_y, square_length,
	marker_length, marker_bits, dict_size}. BoardError when it doesn't say one this can look for.
	"""
	import tomllib
	try:
		with open(path, "rb") as f:
			data = tomllib.load(f)
	except (OSError, ValueError) as e:
		raise BoardError("{} can't be read: {}".format(path, e))
	try:
		board = {k: int(data[k]) for k in ("board_x", "board_y", "marker_bits", "dict_size")}
		board.update({k: float(data[k]) for k in ("square_length", "marker_length")})
	except (KeyError, TypeError, ValueError) as e:
		raise BoardError("{} doesn't describe the board ({})".format(path, "no {}".format(e) if isinstance(e, KeyError)
			else e))
	board["legacy_pattern"] = data.get("legacy_pattern") is True
	return board


def DescribeBoard(board):
	return "{board_x} x {board_y} squares of {square_length:g} mm, {marker_length:g} mm markers, " \
		"DICT_{marker_bits}X{marker_bits}_{dict_size}".format(**board)


class Detector:
	"""
	OpenCV's ChArUco detector for board (ReadBoard's), set as calibrat3 sets its own (its detection-options.js:
	OpenCV's defaults, with subpixel marker corners). Only the dictionary is cut, to the board's own markers (63 of
	DICT_5X5_1000's codes for a 14 x 9 board): each marker seen is compared with every code, which took most of the
	time, and the same corners are found.
	"""

	def __init__(self, board):
		import cv2
		if not hasattr(cv2, "aruco") or not hasattr(cv2.aruco, "CharucoDetector"):
			raise BoardError("this OpenCV ({}) has no ChArUco detector: 4.7 or newer has".format(cv2.__version__))
		name = "DICT_{0}X{0}_{1}".format(board["marker_bits"], board["dict_size"])
		if not hasattr(cv2.aruco, name):
			raise BoardError("no ArUco dictionary {}".format(name))
		markers = board["board_x"] * board["board_y"] // 2
		if not 0 < board["marker_length"] < board["square_length"] or min(board["board_x"], board["board_y"]) < 3 or \
				markers > board["dict_size"]:
			raise BoardError("no such board: {}".format(DescribeBoard(board)))
		try:
			whole = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, name))
			own = cv2.aruco.Dictionary(whole.bytesList[:markers].copy(), whole.markerSize, whole.maxCorrectionBits)
			self.board = cv2.aruco.CharucoBoard((board["board_x"], board["board_y"]), board["square_length"],
				board["marker_length"], own)
			if board.get("legacy_pattern"):
				self.board.setLegacyPattern(True)
			parameters = cv2.aruco.DetectorParameters()
			parameters.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
			self.detector = cv2.aruco.CharucoDetector(self.board, cv2.aruco.CharucoParameters(), parameters)
		except cv2.error as e:
			raise BoardError("OpenCV refuses the board ({}): {}".format(DescribeBoard(board), str(e).strip()))

	def Find(self, gray):
		"""The board's inner corners in an 8-bit gray image: (their ids (n,), their pixels (n, 2)), n 0 for none."""
		corners, ids = self.detector.detectBoard(gray)[:2]
		if ids is None or not len(ids):
			return np.zeros(0, int), np.zeros((0, 2))
		return np.asarray(ids).reshape(-1).astype(int), np.asarray(corners, float).reshape(-1, 2)


def Pose(ids, corners, board):
	"""
	(tilt, size) of a view of the board: how far it leans from facing the camera (degrees) and how large it looks (px
	per mm), at the middle of the corners seen. None when they don't span the board both ways. From the homography
	alone, no lens needed: near a point it stretches the board by s1 one way and s2 the other, and a flat thing
	leaning by t looks cos(t) as long that way, so t = acos(s2 / s1).
	"""
	import cv2
	across = board["board_x"] - 1
	grid = np.stack([ids % across, ids // across], 1)
	if len(ids) < MIN_CORNERS or (np.ptp(grid, axis=0) < 1).any():
		return None
	points = (grid + 1) * float(board["square_length"])
	H, _ = cv2.findHomography(points.astype(np.float64), np.asarray(corners, np.float64), 0)
	if H is None or not np.isfinite(H).all():
		return None
	x, y = points.mean(axis=0)
	u, v, w = H @ (x, y, 1.0)
	if abs(w) < 1e-12:
		return None
	u, v = u / w, v / w
	J = (H[:2, :2] - np.outer((u, v), H[2, :2])) / w
	s = np.linalg.svd(J, compute_uv=False)
	if not s[0] > 0:
		return None
	return math.degrees(math.acos(min(1.0, s[1] / s[0]))), float(s[0])


# ------------------------------------------------------------------ what the views add up to

class View:
	"""One camera's view of the board: its corners (ids, pixels), and what they say of it (Pose)."""

	def __init__(self, ids, corners, board, size):
		self.ids, self.corners = np.asarray(ids, int), np.asarray(corners, float).reshape(-1, 2)
		self.usable = len(self.ids) >= MIN_CORNERS
		self.pose = Pose(self.ids, self.corners, board) if self.usable else None
		h, w = size
		self.cells = np.zeros((GRID, GRID), bool)
		if self.usable:
			x = np.clip((self.corners[:, 0] * GRID / w).astype(int), 0, GRID - 1)
			y = np.clip((self.corners[:, 1] * GRID / h).astype(int), 0, GRID - 1)
			self.cells[y, x] = True


class Coverage:
	"""The views so far (the module's doc). sizes: each camera's (height, width). Add, then Judge."""

	def __init__(self, names, sizes, board):
		self.names, self.sizes, self.board = list(names), [tuple(s[:2]) for s in sizes], board
		n = len(self.names)
		self.looked = 0 # sets of frames looked at
		self.seen = [0] * n # of them, with the board usable, moved or not
		self.views = [0] * n # of those, moved since the last counted
		self.cells = np.zeros((n, GRID, GRID), int) # usable views with a corner in each cell
		self.tilts = [[] for _ in range(n)] # each counted view's, degrees
		self.nearness = [[] for _ in range(n)] # and px per mm
		self.apart = [0] * n # sets in which its frame wasn't of the others' moment
		self.pairs = np.zeros((n, n), int) # moved views each pair shares
		self.last = [None] * n # each camera's last counted view
		self.lastPair = {} # each pair's, in its first camera
		self.now = [None] * n # each camera's view in the last set, for the drawing
		self.lost = {} # cameras that lost frames (Slips): {camera: (how many, s into the recording, None: before the view)}

	def Moved(self, before, view, c):
		# The board's corners moved, on average, by MOVED of camera c's width since before (or it shows others)
		if before is None:
			return True
		common, a, b = np.intersect1d(before.ids, view.ids, return_indices=True)
		if len(common) < 4:
			return True
		return float(np.linalg.norm(before.corners[a] - view.corners[b], axis=1).mean()) >= MOVED * self.sizes[c][1]

	def Add(self, found, apart=()):
		"""
		One set of frames: found, each camera's (ids, corners), or None for a camera not looked at. apart: the cameras
		whose frame isn't of the same moment as the others': they share no view in this set.
		"""
		self.looked += 1
		for c in apart:
			self.apart[c] += 1
		views = [None if f is None else View(f[0], f[1], self.board, self.sizes[c]) for c, f in enumerate(found)]
		self.now = views
		for c, view in enumerate(views):
			if view is None or not view.usable:
				continue
			self.seen[c] += 1
			self.cells[c] += view.cells
			if self.Moved(self.last[c], view, c):
				self.last[c] = view
				self.views[c] += 1
				if view.pose is not None:
					self.tilts[c].append(view.pose[0])
					self.nearness[c].append(view.pose[1])
		for a in range(len(views)):
			for b in range(a + 1, len(views)):
				if a in apart or b in apart or views[a] is None or views[b] is None:
					continue
				if len(np.intersect1d(views[a].ids, views[b].ids)) >= MIN_COMMON and self.Moved(self.lastPair.get((a, b)),
						views[a], a):
					self.lastPair[a, b] = views[a]
					self.pairs[a, b] += 1
					self.pairs[b, a] += 1

	def Area(self, c):
		return float((self.cells[c] > 0).mean())

	def Groups(self, least):
		"""The cameras in groups joined by pairs sharing at least least views (camera indices), the largest first."""
		left, groups = set(range(len(self.names))), []
		while left:
			group, edge = set(), [min(left)]
			while edge:
				a = edge.pop()
				if a in group:
					continue
				group.add(a)
				edge += [b for b in left - group if self.pairs[a, b] >= least]
			left -= group
			groups.append(sorted(group))
		return sorted(groups, key=lambda g: (-len(g), g))

	def Judge(self):
		"""
		What there is, and what is missing, as FILE holds it: enough (bool), says (the verdict in a line), missing
		(texts), each camera's {name, views, seen, area, tilt_deg, nearness, needs, has}, pairs, limits, lost (the
		cameras that lost frames) and again (bool: record it again, no more of the board helps). Every count only grows
		while the recording does, so enough stays enough, unless a camera loses a frame.
		"""
		cameras, missing = [], []
		for c, name in enumerate(self.names):
			needs = []
			views, area = self.views[c], self.Area(c)
			tilt = max(self.tilts[c], default=None)
			near = max(self.nearness[c]) / min(self.nearness[c]) if self.nearness[c] else None
			if not self.seen[c]:
				needs.append("the board: not seen yet")
				missing.append("{} has not seen the board at all.".format(name))
			else:
				short = []
				if views < LIMITS["views"]:
					needs.append("{} more views".format(LIMITS["views"] - views))
					short.append("{} of {} views".format(views, LIMITS["views"]))
				if area < LIMITS["area"]:
					needs.append("more of the picture ({})".format(self.Bare(c)))
					short.append("the board has been in {:.0f}% of its picture (needs {:.0f}%; not yet {})".format(
						100 * area, 100 * LIMITS["area"], self.Bare(c)))
				if (tilt or 0) < LIMITS["tilt"]:
					needs.append("tilt")
					short.append("the board has leaned at most {:.0f} degrees (needs {:.0f})".format(tilt or 0,
						LIMITS["tilt"]))
				if short:
					missing.append("{}: {}.".format(name, "; ".join(short)))
			cameras.append({"name": name, "views": views, "seen": self.seen[c], "area": round(area, 3),
				"tilt_deg": None if tilt is None else round(tilt, 1), "nearness": None if near is None else round(near, 2),
				"needs": needs, "has": "{} views, {:.0f}% of the picture{}{}".format(views, 100 * area,
				"" if tilt is None else ", tilt to {:.0f}°".format(tilt),
				"" if near is None else ", near/far x{:.1f}".format(near))})
		groups = self.Groups(LIMITS["shared"])
		if len(groups) > 1:
			home = groups[0]
			for group in groups[1:]:
				if not any(self.seen[c] for c in group):
					continue # said already: it never saw the board
				others = [c for c in range(len(self.names)) if c not in group]
				a, b = max(((a, b) for a in group for b in others), key=lambda p: self.pairs[p])
				k = int(self.pairs[a, b])
				who = " and ".join(self.names[c] for c in group)
				if any(2 * self.apart[c] > self.looked for c in (a, b)):
					# Nothing to do with the board: cameras running free, or one that lost a frame
					missing.append("{} share{} too few views with the others: the cameras' pictures aren't taken at the "
						"same moments. Are they all on one trigger? If they are, one lost a frame before this view was opened: "
						"record this calibration again.".format(who, "s" if len(group) == 1 else ""))
					for c in group:
						cameras[c]["needs"].append("the others' trigger")
					continue
				missing.append("{} share{} {} with {}: hold the board where {} and {} both see it ({} of {} views)."
					.format(who, "s" if len(group) == 1 else "", "no view" if not k else "too few views",
					"any other camera" if len(group) == 1 else "the others", self.names[a], self.names[b], k,
					LIMITS["shared"]))
				for c in group:
					if self.seen[c]:
						cameras[c]["needs"].append("views shared with " + self.names[b if c == a else home[0]])
		if not any(self.seen):
			missing = ["No camera has seen the board yet." + (" Is it the one looked for: {}?".format(DescribeBoard(
				self.board)) if self.looked >= DOUBT_AFTER else "")]
		enough = not missing
		says = "The board has covered every camera: enough for calibrat3." if enough else \
			"Not enough of the board yet: keep moving it."
		if self.lost: # nothing else matters: what is missing of the board would only have them go on
			enough, missing = False, []
			for c, (frames, at) in sorted(self.lost.items()):
				count = "a frame" if frames == 1 else "{}{} frames".format("about " if frames > 6 else "", frames)
				cameras[c]["needs"].insert(0, "a new recording: it lost " + count)
				missing.append("{} lost {}{}. From there on, calibrat3 would pair its pictures with the wrong ones of the "
					"other cameras. Showing more of the board doesn't mend that.".format(self.names[c], count,
					" before this view was opened" if at is None else ", {:.0f} s into the recording".format(at)))
			says = "Record this calibration again: {} lost frames.".format(" and ".join(self.names[c] for c in
				sorted(self.lost)))
		return {"schema": 1, "enough": enough, "says": says, "missing": missing, "looked": self.looked,
			"cameras": cameras, "pairs": self.pairs.tolist(), "limits": dict(LIMITS), "board": self.board,
			"again": bool(self.lost), "lost": [{"camera": self.names[c], "frames": frames, "at_s": at if at is None else
			round(at, 1)} for c, (frames, at) in sorted(self.lost.items())]}

	def Bare(self, c):
		# The part of camera c's picture with the most cells no corner has been in: "top left"
		bare = self.cells[c] == 0
		third = np.array_split(np.arange(GRID), 3)
		rows, cols = ("top", "", "bottom"), ("left", "", "right")
		shares = {(rows[i] + " " + cols[j]).strip() or "middle": bare[np.ix_(third[i], third[j])].mean()
			for i in range(3) for j in range(3)}
		return max(shares, key=shares.get)


def ReadReport(folder):
	"""
	What campy-live-view last wrote of the recording's coverage (FILE), for the panel: {enough, says, missing, partial
	(why it counted only a part of the recording, or None), again (a camera lost frames: record it again), lost (which,
	as Judge says it)}. None when there is none (another recording, no viewer open), or it is being replaced.
	"""
	try:
		with open(os.path.join(str(folder), FILE), encoding="utf-8") as f:
			report = strictjson.load(f)
		return {"enough": bool(report["enough"]), "says": str(report["says"]), "missing": [str(m) for m in
			report["missing"]], "partial": str(report["partial"]) if report.get("partial") else None,
			"again": bool(report.get("again")), "lost": [{"camera": str(k["camera"]), "frames": int(k["frames"]),
			"at_s": None if k["at_s"] is None else float(k["at_s"])} for k in report.get("lost") or []]}
	except (OSError, ValueError, KeyError, TypeError):
		return None


# ------------------------------------------------------------------ from the live feed

def Gray(image, pixelFormat=""):
	"""A frame as an 8-bit gray image, as calibrat3 sees it (the video's luma). A raw Bayer frame is demosaiced."""
	import cv2
	from campy import liveview
	image, bgr = liveview.Colours(image, pixelFormat)
	if image.ndim == 3 and image.shape[2] == 3:
		image = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY if bgr else cv2.COLOR_RGB2GRAY)
	image = image.reshape(image.shape[:2])
	if image.dtype != np.uint8:
		image = (image >> 8).astype(np.uint8) if image.dtype == np.uint16 else image.astype(np.uint8)
	return image


class Slips:
	"""
	Which cameras lost frames while the recording went on, from the live feed: self.lost, {camera: (how many, the last
	frame number it was in step at, None: before the first look)}. campy puts nothing in a lost frame's place, so the
	camera's video is short from there on, while calibrat3 pairs the videos by frame number.

	- A frame the camera never sent: its later frames are numbered one lower than the others' (flirFramesLost), so its
	  frame n comes a whole frame after theirs (Set). By its own clock it is a frame later too, since it was last in
	  step: one that is only late (its driver held it, the computer was busy) isn't, and one that runs free drifts there
	  instead of jumping. SLIPPED_SETS sets in a row, as campy-live waits (live.MISALIGNED_SETS).
	- More of them at once than its ring holds: it goes on, and stays that far behind (Rings).
	- A frame without a number of its own in the feed: the camera was unplugged for a while, or its timestamp couldn't
	  be read. Its numbers go on as the others', so it has written fewer frames than their number says (Written).

	Not seen here: a frame that campy dropped itself (the encoder too far behind), which campy-acquire says; one lost in
	the last SLIPPED_SETS sets; and one never sent before the first look, whose camera is only ever out of step (Judge asks
	about the trigger then, and says this too).
	"""

	def __init__(self, cameras, rate=0.0, slots=8):
		self.rate, self.slots = float(rate or 0.0), slots
		self.lost = {}
		self.step = [None] * cameras # the last set each camera was in step: (number, {camera: (host ns, stamp ns)})
		self.runs = {} # {camera: (frames late, sets in a row)}
		self.before = None # the last set: (number, its times)
		self.periods = collections.deque(maxlen=100) # ns from a frame to the next, by the host times
		self.newest, self.trailing = {}, {} # {camera: its newest number}, {camera: (how far behind, looks in a row)}
		self.skipped = {} # {camera: the last looks' (its newest number less the frames written, its newest number)}

	def Period(self):
		# ns: as the frames come (a trigger can run at another rate than frameRate), or frameRate's; None: not known yet
		if len(self.periods) >= 10:
			return float(np.median(self.periods))
		return 1e9 / self.rate if self.rate > 0 else None

	def Lose(self, c, frames, number):
		# The first time, from which its video is short; how many is as last counted (a pause just then upsets it)
		self.lost[c] = frames, self.lost[c][1] if c in self.lost else number

	def Gained(self, c, others, times):
		# How many frames later than the others camera c's frame of the same number is than when it was last in step; by
		# the cameras' own clocks, or by when the frames came for a camera without one. None: it hasn't been in step
		if self.step[c] is None:
			return None
		then = self.step[c][1]
		late = []
		for o in others:
			if o in then:
				own = [times[c][1] - then[c][1], times[o][1] - then[o][1]]
				if not np.isfinite(own).all():
					own = [times[c][0] - then[c][0], times[o][0] - then[o][0]]
				late.append((own[0] - own[1]) / self.Period())
		return float(np.median(late)) if late else None

	def Set(self, number, frames):
		"""One set, {camera: its frame of this number}. Returns the cameras whose frame isn't of the others' moment."""
		times = {c: (f.hostTime, f.timeStamp * 1e9) for c, f in frames.items()}
		if self.before is not None and number > self.before[0]:
			self.periods.extend((times[c][0] - h) / (number - self.before[0]) for c, (h, _) in self.before[1].items()
				if c in times)
		self.before = number, times
		period = self.Period()
		if period is None or len(times) < 2:
			return []
		# The most cameras whose frames came within half a frame; of two such groups, the earlier: a lost frame only
		# ever makes a camera's later ones late
		host = {c: t[0] for c, t in times.items()}
		start = max(host.values(), key=lambda t: (sum(t <= h <= t + period / 2 for h in host.values()), -t))
		together = [c for c, h in host.items() if start <= h <= start + period / 2]
		apart = [c for c in host if c not in together]
		late = {}
		for c in apart:
			gained = self.Gained(c, together, times)
			if gained is None:
				continue
			k = int(round(gained))
			if abs(gained - k) > 0.25:
				# Between two frames: it drifts, not on the others' trigger. Past that, the trigger paused just then
				if abs(gained) < 1:
					self.step[c] = None
			elif k > 0:
				late[c] = k
			elif k < 0: # the others lost some, all of them
				late.update({o: -k for o in together})
		if len(together) > 1:
			for c in together:
				if c not in late:
					self.step[c] = number, times
		self.runs = {c: (k, self.runs[c][1] + 1 if self.runs.get(c, (0, 0))[0] == k else 1) for c, k in late.items()}
		for c, (k, sets) in self.runs.items():
			if sets >= SLIPPED_SETS:
				self.Lose(c, k, self.step[c][0] if self.step[c] is not None else number)
		return apart

	def Written(self, c, written, newest):
		"""
		At each look, how many frames camera c's feed has written, and its newest frame's number, read in that order: a
		frame that comes between the two makes it one more for that look only. Frames count from 1, so this also tells
		what it lost before the first look.
		"""
		looks = self.skipped.setdefault(c, collections.deque(maxlen=SLIPPED_SETS + 1))
		looks.append((newest - written, newest))
		lost = min(k for k, _ in list(looks)[-SLIPPED_SETS:])
		if len(looks) >= SLIPPED_SETS and lost > 0:
			self.Lose(c, lost, None if looks[0][0] >= lost else looks[0][1])

	def Rings(self, slots):
		"""
		At each set, {camera: its ring's frame numbers, host times and stamps (s), oldest first}. A camera further behind
		the first than its ring holds, that goes on just as far behind, lost those frames, unless its own clock says that
		they are only late. One that doesn't go on has only stopped, and one ever further behind runs free. Returns the
		cameras that go on that far behind.
		"""
		slots = {c: s for c, s in slots.items() if len(s[0])}
		if not slots:
			return []
		far = []
		first = max(slots, key=lambda c: slots[c][0][-1])
		for c, (numbers, _, _) in slots.items():
			n, behind = int(numbers[-1]), int(slots[first][0][-1] - numbers[-1])
			before = self.newest.get(c, n)
			self.newest[c] = n
			if behind < self.slots - 1:
				self.trailing[c] = None
			elif n > before:
				far.append(c)
				# As far behind as it was, give or take the frame that one of the two has had since: twice as long as in
				# Set, as one that drifts by a quarter of a frame a set would pass there
				was, sets = self.trailing.get(c) or (behind, 0)
				self.trailing[c] = (was, sets + 1) if abs(behind - was) <= 1 else (behind, 1)
				if self.trailing[c][1] >= 2 * SLIPPED_SETS and self.step[c] is not None and self.step[first] is not None:
					ahead = [self.Pulses(o, slots[o]) for o in (c, first)]
					lost = behind if None in ahead else int(round(ahead[0] - ahead[1]))
					if lost > 0:
						self.Lose(c, lost, self.step[c][0])
		return far

	def Pulses(self, c, slots):
		# How many more frame periods than frames passed by camera c's own clock since it was in step; None: it has none
		number, times = self.step[c]
		passed = (slots[2][-1] * 1e9 - times[c][1]) / self.Period() - (slots[0][-1] - number)
		return float(passed) if np.isfinite(passed) else None


class Watcher:
	"""
	Finds the board in the live feed's newest frames, in a thread of its own, and adds up what the cameras have seen
	(self.coverage). It opens the rings itself, so nothing it does touches the viewer's readers, and it only reads
	them: the cameras never wait for it. Start, then Snapshot for the view; Stop.
	"""

	def __init__(self, ringNames, board, folder=None, say=print, clock=time.monotonic, sleep=None):
		self.ringNames, self.board, self.folder, self.say = list(ringNames), board, folder, say
		self.clock = clock
		self.stopping = threading.Event()
		self.sleep = sleep or self.stopping.wait
		self.lock = threading.Lock() # coverage, while it is added to or read
		self.detector = Detector(board)
		self.readers = []
		self.coverage = None
		self.last = 0 # the newest frame number looked at
		self.ms = [] # each set's time, all cameras
		self.wroteAt, self.written = None, None
		self.failed = None
		self.late = None # why it saw only the recording's later part, or None
		self.partial = None # why it saw only a part of the recording: what it misses, the cameras may have seen
		self.thread = None

	def Open(self):
		self.readers = []
		try:
			for name in self.ringNames:
				self.readers.append(livefeed.RingReader(name))
		except (OSError, ValueError):
			self.Close()
			raise
		self.pixelFormats = [livefeed.PixelFormat(r) for r in self.readers]
		self.buffers = [np.empty(r.shape, r.dtype) for r in self.readers]
		self.coverage = Coverage([r.cameraName or r.name for r in self.readers], [r.shape for r in self.readers],
			self.board)
		self.slips = Slips(len(self.readers), self.readers[0].Info("frameRate"), min(r.slots for r in self.readers))
		# An earlier viewer of this recording saw a camera lose frames: that stays so
		for k in (ReadReport(self.folder) or {}).get("lost", []) if self.folder is not None else []:
			if k["camera"] in self.coverage.names:
				self.coverage.lost[self.coverage.names.index(k["camera"])] = k["frames"], k["at_s"]
		return self

	def Close(self):
		for r in self.readers:
			r.Close()
		self.readers = []

	def Start(self):
		self.thread = threading.Thread(target=self.Run, name="board coverage", daemon=True)
		self.thread.start()
		return self

	def Stop(self, timeout=5.0):
		self.stopping.set()
		if self.thread is not None:
			self.thread.join(timeout)

	def Run(self):
		try:
			self.Open()
			self.partial = "it stopped before the recording ended" # until the recording's end is seen
			try:
				while not self.stopping.is_set() and not self.Over():
					start = self.clock()
					looked = self.Look()
					took = self.clock() - start
					self.Write()
					self.sleep(max(1.0 / SETS_PER_S - took, took * (1 / BUSY - 1)) if looked else 0.02)
				if self.Over():
					self.partial = None
			finally:
				self.Write(last=True)
				self.Close()
		except Exception as e:
			# Only the feedback is lost: the view and the recording go on
			self.failed = "{}: {}".format(type(e).__name__, e)
			self.say("The board's coverage stopped: {}. The recording and the view go on.".format(self.failed))

	def Over(self):
		return all(r.Ended() for r in self.readers) or any(r.Replaced() for r in self.readers)

	def Look(self):
		"""The newest set of frames every camera has, looked at. False when there is none newer than the last."""
		live = [c for c, r in enumerate(self.readers) if not r.Ended() and not r.Lost() and r.Latest() > 0]
		if not live:
			return False
		# A camera a ring's length behind the others has stopped, or lost that many frames: the others go on without it
		written = {c: self.readers[c].Info("written") for c in live} # before their newest frame: Slips.Written
		latest = {c: self.readers[c].Latest() for c in live}
		top = max(latest.values())
		live = [c for c in live if latest[c] > top - self.readers[c].slots + 1]
		n = min(latest[c] for c in live)
		if n <= self.last:
			return False
		start = time.perf_counter()
		rate = float(self.readers[0].Info("frameRate") or 0)
		frames = {}
		for c in live: # copied first, all of them, before any is searched: the rings move on
			frame = self.readers[c].Read(n, self.buffers[c])
			if frame is not None:
				frames[c] = frame
		if not self.last and rate > 0 and n > LATE_S * rate:
			self.late = "it was opened {:.0f} s into the recording".format(n / rate)
		self.last = n
		for c, k in written.items():
			self.slips.Written(c, k, latest[c])
		far = self.slips.Rings({c: self.readers[c].Slots()[:3] for c in latest})
		# The frames of one trigger pulse reach the computer together; a camera that lost a frame is one behind
		apart = sorted(set(self.slips.Set(n, frames) + far))
		if not frames:
			return False
		found = [None] * len(self.readers)
		for c, frame in frames.items():
			found[c] = self.detector.Find(Gray(frame.image, self.pixelFormats[c]))
			if self.stopping.is_set():
				return False
		with self.lock:
			self.coverage.Add(found, apart)
			for c, (count, number) in self.slips.lost.items():
				had, period = self.coverage.lost.get(c), self.slips.Period()
				self.coverage.lost[c] = count, had[1] if had else None if period is None or number is None else \
					max(0, number - 1) * period / 1e9
		self.ms.append((time.perf_counter() - start) * 1e3)
		del self.ms[:-1000]
		return True

	def Snapshot(self):
		"""(Judge's dict, each camera's cells (GRID, GRID) counts, each camera's corners now or None), or None yet."""
		if self.coverage is None:
			return None
		with self.lock:
			c = self.coverage
			return c.Judge(), c.cells.copy(), [None if v is None or not len(v.ids) else v.corners for v in c.now]

	def Write(self, last=False):
		# FILE, at most once in WRITE_EVERY_S and when there is something new; whole or not at all (os.replace)
		if self.folder is None or self.coverage is None or not self.coverage.looked:
			return
		now = self.clock()
		if not last and self.wroteAt is not None and now - self.wroteAt < WRITE_EVERY_S:
			return
		self.wroteAt = now
		with self.lock:
			report = self.coverage.Judge()
		# While it goes on, only a late start is worth saying
		report["partial"] = self.late or (self.partial if last else None)
		if report == self.written:
			return
		path = os.path.join(self.folder, FILE)
		if self.late and not report["enough"] and not report["again"] and self.written is None:
			earlier = ReadReport(self.folder)
			if earlier is not None and earlier["enough"]:
				return # an earlier viewer saw enough of this recording: what this one missed doesn't undo it
		# The panel may be reading it just as it is replaced (Windows refuses that): the next time does it, and the last
		# time is tried again a few times, since none comes after it
		for tries in range(10 if last else 1):
			try:
				with open(path + ".tmp", "w", encoding="utf-8") as f:
					strictjson.dump(report, f, indent=1)
				os.replace(path + ".tmp", path)
				self.written = report
				return
			except OSError as e:
				problem = e
				if last:
					time.sleep(0.05)
		if last:
			self.say("{} couldn't be written: {}".format(path, problem))
