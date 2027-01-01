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
  leans     how far the board leaned from facing the camera, degrees
  nearness  how large it looked, px per mm: far to near
Lean and size come from the board's homography, with the lens's own bend taken
out as the board's rows show it (Poses), so they need no calibration of the
lens, which is what is being made.

Between cameras: the views each pair shares (MIN_COMMON corners in both, as
calibrat3 asks), whether a chain of pairs with enough of them joins every
camera (calibrat3 places each camera from its neighbour in that chain), and
whether enough pairs hold it together: however the cameras are parted in two,
at least two pairs must join one camera to the rest, and three two groups
(Thin). Where fewer do, what is known of one part's place beside the other
rests on those few cameras, more views of them hardly help, and calibrat3's own
error doesn't show it (docs/calibration.md, "How many pairs must link the
cameras, and why"). One view that three cameras share counts for each pair of them.

A camera that loses a frame, or isn't on the others' trigger (Slips), can
spoil the recording, whatever the board does: calibrat3 pairs the videos by
frame number, so from there on it pairs that camera's pictures with the wrong
ones of the others. The coverage then says which camera, and to record again.
(Always for a frame lost at the start, hardly ever for one lost in the second
half: docs/calibration.md has the numbers.)

Judge says what is missing, and "enough" when nothing is. Its limits are
in LIMITS, with where they come from.
"""

import collections, itertools, math, os, threading, time

import numpy as np

from campy import livefeed, newfiles, strictjson

FILE = newfiles.COVERAGE # in the recording's folder: the panel reads it, and it stays with the videos
GRID = 8 # cells a side, as calibrat3's coverageFraction
MIN_CORNERS = 6 # in a camera's view, for it to be usable (calibrat3's --min-corners)
MIN_COMMON = 10 # the same corners in both cameras, for a shared view (calibrat3's --min-covisible)
MOVED = 0.02 # of the picture's width: the board moved this far (its corners, on average) since the last view counted
# Sets of frames looked at a second, at most: calibrat3 samples 300 of a 60 s recording. 8 cameras on a slow computer: 1 to 2
SETS_PER_S = 5.0
BUSY = 0.5 # of one CPU core at most: after a set that took t seconds, it rests for at least t (1 / BUSY - 1)
WRITE_EVERY_S = 1.0 # FILE, while it changes
LATE_S = 5.0 # the first frame looked at is later than this in the recording: the viewer was opened after its start
SLIPPED_SETS = 3 # looks in a row a camera is short of frames, or on its own clock, before it is said (Slips)
CLOCK_OFF = 0.1 # of a frame period: a camera whose clock is further than this from a whole number of them isn't on the
# trigger (99.9 % of real cameras' are within 0.16, a pause of the trigger included), and two cameras' clocks can go apart
CLOCKS_APART = 2e-4 # by this much of the time that passed
ANCHORED = 500 # periods, over which a camera's drift against the others is looked for
OFTEN_LATE = 0.3 # of a frame period: a camera whose frames mostly come this much after the others' is noted
FEW_LOOKS = 10 # in fewer, a few late frames would be most of them
TOGETHER = 0.75 # of a frame period: frames of one number that came within this are of the same moment (Slips.Late)
DOUBT_AFTER = 50 # sets looked at (10 s or more) with the board in none: perhaps it is another board
# Enough, for calibrat3: from past calibration recordings of 3 to 8 cameras, each calibrated again from parts of its
# detections and scored on all of them (docs/calibration.md gives the numbers). views and shared are what told the good
# from the bad; area and tilt are floors under every good recording (the least were 0.31 and 37 degrees). A board that never
# leaned reads up to 10 degrees through real lenses, and 17 through a wide one with its centre 40 px off the picture's
# joins, group_joins: how many pairs with shared views must join one camera to the rest, and two groups of cameras (or all there
# can be, when that is fewer). From 4,496 calibrations of 13 recordings of 3 to 18 cameras, cut down so that few pairs joined two
# parts of them: 230 had a camera 1 px or more off. With 2 pairs asked for everywhere, 41 of them were "enough", with 2 and 3
# 8, with 3 everywhere none. Whole recordings have these at the same moment. 3 everywhere would ask every two cameras of a
# rig of 4 to see the board together. Neither can be over 3: Thin looks for parts that one or two pairs hold, no more
LIMITS = {"views": 20, "area": 0.2, "tilt": 20.0, "shared": 10, "joins": 2, "group_joins": 3}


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


# How much a lens bends the picture: at r from the middle (1: a corner), what is there belongs at r / (1 + BENDS * r * r).
# 0: not at all; below 0 it is drawn in at the edges, as by most lenses. Real cameras were from -0.10 to -0.60
BENDS = np.arange(2, -17, -1) * 0.05


def Poses(ids, corners, board, size):
	"""
	For each of BENDS, a view of the board with that bend taken out: (how badly the board's flat grid then fits the
	corners, px squared, summed; how far it leans from facing the camera, degrees; how large it looks, px per mm), at the
	middle of the corners seen. None when they don't span the board both ways. No calibration of the lens is needed:

	- The lean, from the homography: near a point it stretches the board by s1 one way and s2 the other, and a flat thing
	  leaning by t looks cos(t) as long that way, so t = acos(s2 / s1).
	- The bend: a lens that draws the picture in at its edges does that to a flat board too, which looked like a lean of
	  up to 35 degrees. But it also bends the board's rows, which no lean does: Coverage takes the bend with which all
	  of a camera's views fit best.
	"""
	across = board["board_x"] - 1
	grid = np.stack([ids % across, ids // across], 1)
	if len(ids) < MIN_CORNERS or (np.ptp(grid, axis=0) < 1).any():
		return None
	points = (grid + 1) * float(board["square_length"])
	spread = points.std()
	P = np.c_[(points - points.mean(axis=0)) / spread, np.ones(len(points))]
	middle = (np.array(size[1::-1], float) - 1) / 2
	corner = math.hypot(*size[:2]) / 2
	d = (np.asarray(corners, float) - middle) / corner
	grow = 1 / (1 + BENDS[:, None] * (d ** 2).sum(axis=1)) # (bends, corners)
	flat = d * grow[..., None]
	centre, scale = flat.mean(axis=1, keepdims=True), flat.std(axis=(1, 2), keepdims=True)
	q = (flat - centre) / scale
	# The homography from P to q, by least squares (DLT), for every bend at once
	A = np.zeros((len(BENDS), 2, len(P), 9))
	for k in (0, 1):
		A[:, k, :, 3 * k:3 * k + 3] = P
		A[:, k, :, 6:] = -q[..., k:k + 1] * P
	A = A.reshape(len(BENDS), -1, 9)
	H = np.linalg.eigh(A.transpose(0, 2, 1) @ A)[1][..., 0].reshape(-1, 3, 3)
	at = P @ H.transpose(0, 2, 1)
	with np.errstate(divide="ignore", invalid="ignore"):
		off = (at[..., :2] / at[..., 2:] - q) * scale * corner / grow[..., None] # in the picture's own pixels
		u = H[:, :2, 2] / H[:, 2:, 2]
		J = (H[:, :2, :2] - u[..., None] * H[:, 2:, :2]) / H[:, 2:, 2:]
	if not (np.isfinite(off).all() and np.isfinite(J).all()):
		return None
	stretch = np.linalg.svd(J, compute_uv=False)
	if not (stretch[:, 0] > 0).all():
		return None
	return (off ** 2).sum(axis=(1, 2)), np.degrees(np.arccos(np.minimum(1.0, stretch[:, 1] / stretch[:, 0]))), \
		stretch[:, 0] * scale[:, 0, 0] * corner / spread


# ------------------------------------------------------------------ what the views add up to

class View:
	"""One camera's view of the board: its corners (ids, pixels), and the parts of the picture they are in."""

	def __init__(self, ids, corners, size):
		self.ids, self.corners = np.asarray(ids, int), np.asarray(corners, float).reshape(-1, 2)
		self.usable = len(self.ids) >= MIN_CORNERS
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
		self.unfit = np.zeros((n, len(BENDS))) # how badly each camera's counted views fit with each bend of its lens (Poses)
		# With each bend, the most any counted view leaned (degrees), and the largest and smallest it looked (px per mm)
		self.poses = [None] * n
		self.apart = [0] * n # sets in which its frame wasn't of the others' moment
		self.pairs = np.zeros((n, n), int) # moved views each pair shares
		self.last = [None] * n # each camera's last counted view
		self.lastPair = {} # each pair's, in its first camera
		self.thin = None, [] # Thin's last answer, and what it was of
		self.now = [None] * n # each camera's view in the last set, for the drawing
		self.lost = {} # cameras that lost frames (Slips): {camera: (how many, s into the recording, None: before the view)}
		self.late = [collections.deque(maxlen=50) for _ in range(n)] # how long after the others' its last frames came, s
		self.period = None # s from a frame to the next, once known
		self.adrift = {} # and those not on the others' trigger: {camera: s into the recording, or None}

	def Moved(self, before, view, c):
		# The board's corners moved, on average, by MOVED of camera c's width since before (or it shows others)
		if before is None:
			return True
		common, a, b = np.intersect1d(before.ids, view.ids, return_indices=True)
		if len(common) < 4:
			return True
		return float(np.linalg.norm(before.corners[a] - view.corners[b], axis=1).mean()) >= MOVED * self.sizes[c][1]

	def Add(self, found, apart=(), late=None):
		"""
		One set of frames: found, each camera's (ids, corners), or None for a camera not looked at. apart: the cameras
		whose frame isn't of the same moment as the others': they share no view in this set. late: {camera: how long after
		the others' its frame came, s}.
		"""
		self.looked += 1
		for c, k in (late or {}).items():
			self.late[c].append(k)
		for c in apart:
			self.apart[c] += 1
		views = [None if f is None else View(f[0], f[1], self.sizes[c]) for c, f in enumerate(found)]
		self.now = views
		for c, view in enumerate(views):
			if view is None or not view.usable:
				continue
			self.seen[c] += 1
			self.cells[c] += view.cells
			if self.Moved(self.last[c], view, c):
				self.last[c] = view
				self.views[c] += 1
				pose = Poses(view.ids, view.corners, self.board, self.sizes[c])
				if pose is not None:
					unfit, lean, size = pose
					most, large, small = self.poses[c] or (lean, size, size)
					self.unfit[c] += unfit
					self.poses[c] = np.maximum(most, lean), np.maximum(large, size), np.minimum(small, size)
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

	def Lean(self, c):
		"""
		(how far the board leaned at most in camera c's counted views, degrees, how many times nearer its nearest looked than
		its farthest), with the bend of the lens that fits them all best. (None, None) without any.
		"""
		if self.poses[c] is None:
			return None, None
		bend = int(np.argmin(self.unfit[c]))
		most, large, small = (float(k[bend]) for k in self.poses[c])
		return most, large / small

	def Apart(self, c):
		# Whether most of camera c's frames weren't of the others' moment
		return self.looked >= FEW_LOOKS and 2 * self.apart[c] > self.looked

	def Notes(self):
		"""What isn't known to be wrong, but may be: a camera whose pictures come after the others' each time."""
		notes = []
		for c, name in enumerate(self.names):
			late = float(np.median(self.late[c])) if len(self.late[c]) >= FEW_LOOKS else 0.0
			if self.period and OFTEN_LATE * self.period < late <= TOGETHER * self.period:
				notes.append("{}'s pictures come {:.0f} ms after the others'. That is right if it is exposed for that much "
					"longer. If it isn't, it is not on their trigger: check that, and record again.".format(name, 1e3 * late))
		return notes

	def Groups(self, least, without=()):
		"""
		The cameras in groups joined by pairs sharing at least least views (camera indices), the largest first. without:
		pairs (a, b), a before b, that are not to count.
		"""
		left, groups = set(range(len(self.names))), []
		while left:
			group, edge = set(), [min(left)]
			while edge:
				a = edge.pop()
				if a in group:
					continue
				group.add(a)
				edge += [b for b in left - group if self.pairs[a, b] >= least and (min(a, b), max(a, b)) not in without]
			left -= group
			groups.append(sorted(group))
		return sorted(groups, key=lambda g: (-len(g), g))

	def Thin(self, least):
		"""
		Where cameras that are all joined (Groups) are held together by too few pairs (LIMITS: joins for one camera and the
		rest, group_joins for two groups): [(those pairs, the smaller of the two parts they join)], the fewest pairs first. Of
		parts that overlap one is named, the thinnest, then the smallest: what mends it may mend the other too. Two parts can be
		joined by no more pairs than there are of a camera in each: of 2 cameras one is enough.
		"""
		seen = [c for c in range(len(self.names)) if self.seen[c]]
		joined = [(a, b) for a, b in itertools.combinations(seen, 2) if self.pairs[a, b] >= least]
		if self.thin[0] == (seen, joined): # the views drawn ask many times a second, and it seldom changes
			return self.thin[1]
		# A tree of pairs that joins them all. Taking a pair out of it parts the cameras in two, side and the rest: across are the
		# pairs outside the tree that still join those. Every way to part them that one or two pairs hold together is one of
		# these with at most one across, or lies between two with the same across: no need to try each way (131,071 of 18 cameras)
		order, up = seen[:1], dict.fromkeys(seen[:1])
		for a in order: # it grows meanwhile
			for b in seen:
				if b not in up and self.pairs[a, b] >= least:
					up[b] = a
					order.append(b)
		side = {c: {c} for c in order}
		for c in order[:0:-1]:
			side[up[c]] |= side[c]
		tree = {(min(c, up[c]), max(c, up[c])): side[c] for c in order[1:]}
		across = {pair: {p for p in joined if p not in tree and (p[0] in part) != (p[1] in part)} for pair, part in tree.items()}
		cuts = [((pair, *across[pair]), part) for pair, part in tree.items() if len(across[pair]) < 2]
		cuts += [((p, q), tree[p] ^ tree[q]) for p, q in itertools.combinations(tree, 2) if across[p] and across[p] == across[q]]
		smaller = lambda part: max(sorted(part), sorted(set(seen) - part), key=lambda g: (-len(g), g))
		thin = []
		for pairs, part in sorted(((tuple(sorted(pairs)), smaller(part)) for pairs, part in cuts), key=lambda c: (len(c[0]), len(c[1]), c)):
			need = LIMITS["joins" if len(part) == 1 else "group_joins"]
			if len(pairs) < min(need, len(part) * (len(seen) - len(part))) and not any(set(part) & set(other) for _, other in thin):
				thin.append((pairs, part))
		self.thin = (seen, joined), thin
		return thin

	def Judge(self):
		"""
		What there is, and what is missing, as FILE holds it: enough (bool), says (the verdict in a line), missing
		(texts), each camera's {name, views, seen, area, tilt_deg, nearness, needs, has}, pairs, limits, lost (the
		cameras that lost frames), adrift (those not on the others' trigger), apart (those whose frames mostly weren't of the
		others' moment), notes (Notes) and again (bool: record it again, no more of the board helps). Every count only grows
		while the recording does, so enough stays enough, unless a camera loses a frame or runs out of step. (The lean is
		worked out again at each view, with the lens's bend: near its limit it can waver.)
		"""
		cameras, missing = [], []
		for c, name in enumerate(self.names):
			needs = []
			views, area = self.views[c], self.Area(c)
			tilt, near = self.Lean(c)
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
		own = len(missing) # of missing, what each camera saw too little of; after it, the views they share
		# (a camera that never saw the board is named already)
		groups = [g for g in self.Groups(LIMITS["shared"]) if any(self.seen[c] for c in g)]
		if len(groups) > 1: # not all joined yet: each group, the largest last, as what joins the others to it is said first
			parts = [((), g) for g in groups[1:] + groups[:1]]
		else:
			parts = self.Thin(LIMITS["shared"])
		seen, asked, offTrigger = sorted(c for g in groups for c in g), set(), False
		for pairs, part in parts:
			who, held = " and ".join(self.names[c] for c in part), {c for pair in pairs for c in pair}
			# The pair to show it to next: the furthest along of those on one trigger, and rather of cameras not in one yet. Of
			# equals the first two cameras, so that two parts that could ask for the same pair do
			a, b = max(((a, b) for a in part for b in seen if b not in part and self.pairs[a, b] < LIMITS["shared"]),
				key=lambda p: (not (self.Apart(p[0]) or self.Apart(p[1])), self.pairs[p], len({*p} - held), -min(p), -max(p)))
			if self.Apart(a) or self.Apart(b): # nothing to do with the board: a camera running free, or one that lost a frame
				offTrigger = True
				continue
			new = frozenset((a, b)) not in asked # one request is one line, though it mends two joins
			asked.add(frozenset((a, b)))
			if pairs:
				cameras[a]["needs"].append("views shared with {} too".format(self.names[b]))
			elif part is not groups[0]:
				for c in part: # the one the line names: on the trigger, as far as there is one
					if not self.Apart(c):
						cameras[c]["needs"].append("views shared with " + self.names[b])
			elif new:
				cameras[a]["needs"].append("views shared with " + self.names[b])
			if not new:
				continue
			k = int(self.pairs[a, b])
			if not pairs:
				none = not any(self.pairs[c, d] for c in part for d in seen if d not in part) # k is of the pair asked for alone
				line = "{} share{} {} with {}: move the board where {} and {} both see it ({} of {} views)."
				missing.append(line.format(who, "s" if len(part) == 1 else "", "no view" if none else "too few views",
					"any other camera" if len(part) == 1 else "the others", self.names[a], self.names[b], k, LIMITS["shared"]))
				continue
			others = " and ".join(self.names[c] for c in sorted(held - set(part)))
			by = " and by ".join("{} with {}".format(*(self.names[c] for c in sorted(pair, key=lambda c: c not in part))) for pair in
				pairs)
			missing.append("{}: move the board where {} and {} both see it too ({} of {} views).".format(
				"{} shares enough views with {} only".format(who, others) if len(part) == 1 else
				"{} are joined to the others only by {}".format(who, by), self.names[a], self.names[b], k, LIMITS["shared"]))
		if offTrigger:
			off = [c for c in seen if self.Apart(c)]
			missing.append("{} {} pictures at the same moments as the others. Are all the cameras on one trigger? If they are, one "
				"lost a frame before this view was opened: record this calibration again.".format(" and ".join(self.names[c] for c in
				off), "doesn't take its" if len(off) == 1 else "don't take their"))
			for c in off:
				cameras[c]["needs"].append("the others' trigger")
		if not any(self.seen):
			missing = ["No camera has seen the board yet." + (" Is it the one looked for: {}?".format(DescribeBoard(
				self.board)) if self.looked >= DOUBT_AFTER else "")]
			own = 1
		says = "Not enough of the board yet: keep moving it." if missing else \
			"The board has covered every camera: enough for calibrat3."
		if len(self.names) < 2:
			says = "calibrat3 can't calibrate one camera by itself: it needs at least 2 that see the board together."
			missing.append("This recording has only {}.".format(self.names[0]))
		enough, short = not missing, {"cameras": missing[:own], "links": missing[own:]}
		if self.lost or self.adrift: # nothing else matters: what is missing of the board would only have them go on
			enough, missing = False, []
			for c, (frames, at) in sorted(self.lost.items()):
				count = "a frame" if frames == 1 else "{}{} frames".format("about " if frames > 6 else "", frames)
				cameras[c]["needs"].insert(0, "a new recording: it lost " + count)
				missing.append("{} lost {}{}. From there on, calibrat3 would pair its pictures with the wrong ones of the "
					"other cameras. Showing more of the board doesn't mend that.".format(self.names[c], count,
					" before this view was opened" if at is None else ", {:.0f} s into the recording".format(at)))
			for c, at in sorted(self.adrift.items()):
				cameras[c]["needs"].insert(0, "the others' trigger, and a new recording")
				missing.append("{} doesn't take its pictures together with the other cameras{}, and calibrat3 would pair them "
					"as if it did. Put every camera on one trigger, then record again: showing more of the board doesn't "
					"mend that.".format(self.names[c], "" if at is None else
					" (seen from {:.0f} s into the recording)".format(at)))
			why = [" and ".join(self.names[c] for c in sorted(which)) + what for which, what in ((self.lost, " lost frames"),
				(self.adrift, " ran out of step with the others")) if which]
			says = "Record this calibration again: {}.".format(", and ".join(why))
		return {"schema": 1, "enough": enough, "says": says, "missing": missing, "looked": self.looked,
			"short": short, "cameras": cameras, "pairs": self.pairs.tolist(), "limits": dict(LIMITS), "board": self.board,
			"again": bool(self.lost or self.adrift), "lost": [{"camera": self.names[c], "frames": frames, "at_s": at if at
			is None else round(at, 1)} for c, (frames, at) in sorted(self.lost.items())], "adrift": [{"camera":
			self.names[c], "at_s": at if at is None else round(at, 1)} for c, at in sorted(self.adrift.items())],
			"apart": [name for c, name in enumerate(self.names) if self.Apart(c)], "notes": self.Notes()}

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
	(why it counted only a part of the recording, or None), again (record it again: a camera lost frames or ran out of
	step), lost and adrift (which, as Judge says it), short (what was too little of the board, a lost frame or not: of each camera,
	and of the views they share; None from an older viewer), notes (what may be wrong), open (the viewer hasn't said its last
	word: it is counting, or was ended before it could)}. None when there is none (another recording, no viewer open), or
	it is being replaced.
	"""
	try:
		with open(os.path.join(str(folder), FILE), encoding="utf-8") as f:
			report = strictjson.load(f)
		return {"enough": bool(report["enough"]), "says": str(report["says"]), "missing": [str(m) for m in
			report["missing"]], "partial": str(report["partial"]) if report.get("partial") else None,
			"again": bool(report.get("again")), "lost": [{"camera": str(k["camera"]), "frames": int(k["frames"]),
			"at_s": None if k["at_s"] is None else float(k["at_s"])} for k in report.get("lost") or []],
			"adrift": [{"camera": str(k["camera"]), "at_s": None if k["at_s"] is None else float(k["at_s"])} for k in
			report.get("adrift") or []], "short": {k: [str(m) for m in report["short"][k]] for k in ("cameras", "links")} if
			report.get("short") else None, "open": bool(report.get("open")), "notes": [str(k) for k in report.get("notes") or []]}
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


def Off(passed):
	# How far from a whole number of pulses a camera on the trigger can be, in periods, after passed of them
	return min(0.45, CLOCK_OFF + CLOCKS_APART * passed)


class Slips:
	"""
	Which cameras lost frames while the recording went on, and which aren't on the others' trigger, from the live feed.
	campy puts nothing in a lost frame's place, so the camera's video is short from there on, while calibrat3 pairs the
	videos by frame number.

	- By the cameras' own clocks (Look). From one look to another, every camera on one trigger has as many frames more as
	  trigger pulses came. A camera whose clock says that a pulse more went by than it has frames, and than the others
	  have, lost one (flirFramesLost, or a pulse it missed). When the frames reached the computer doesn't matter for that:
	  they come late, or all at once, when a driver or the computer is held up. One that is a part of a pulse off, or
	  drifts there, runs on its own clock. Seen SLIPPED_SETS looks.
	- By how many frames each has written (Written): a camera that was unplugged for a while, or a frame whose timestamp
	  couldn't be read. Its numbers go on as the others' then.

	lost: {camera: (how many, the last frame number it was in step at, None: before the first look)}. adrift: {camera: that
	number}, those on their own clock.

	Not seen here: a camera on its own clock at the trigger's very rate (within CLOCKS_APART), which is only ever late by
	the same time (Coverage.Notes says that); a frame that campy dropped itself (the encoder too far behind), which
	campy-acquire says; one lost in the last SLIPPED_SETS looks; and one never sent before the first look, whose camera is
	only ever out of step (Judge asks about the trigger then, and says this too). A camera without timestamps goes by when
	its frames came, and is never called adrift.
	"""

	def __init__(self, cameras, rate=0.0, slots=8):
		self.rate, self.slots = float(rate or 0.0), slots
		self.lost, self.adrift = {}, {}
		# Each camera's last look in step: {every camera: (its newest number, clock, host), ns}. One that was short of
		# frames by then has as many added to its number, so that it stays short
		self.base = [None] * cameras
		self.odd = {} # {camera: looks since then at which it was a part of a pulse off}
		self.anchor = [None] * cameras # and one further back, up to ANCHORED periods, in which a slow drift shows
		self.runs = {} # {camera: (how many frames it seems short of, looks in a row)}
		self.periods = collections.deque(maxlen=20) # ns from a frame to the next, at each look
		self.newest = {} # {camera: its newest number at the last look}
		self.skips = {} # {camera: numbers it has skipped, as of the last look}
		self.skipped = {} # {camera: the last looks' (its newest number less the frames written, its newest number)}

	def Period(self):
		# ns: as the frames come (a trigger can run at another rate than frameRate), or frameRate's; None: not known yet
		if self.periods:
			return float(np.median(self.periods))
		return 1e9 / self.rate if self.rate > 0 else None

	def Lose(self, c, frames, number):
		# The first time, from which its video is short; how many is as last counted
		self.lost[c] = frames, self.lost[c][1] if c in self.lost else number

	def Late(self, host):
		"""
		{camera: how long after the others its frame of one number came, in periods}, from {camera: that time}: after the
		first of the most cameras that came together. Of two such groups the earlier: a lost frame only ever makes a
		camera's later ones late. Together: within TOGETHER of a period, as one exposed for longer comes later each time.
		"""
		near = TOGETHER * self.Period()
		start = max(host.values(), key=lambda t: (sum(t <= h <= t + near for h in host.values()), -t))
		return {c: (h - start) / self.Period() for c, h in host.items()}

	def More(self, base, c, now, clock):
		"""
		From base, a look at every camera, to now: (how many more trigger pulses than frames camera c had, beside the others;
		the periods that passed; {camera: the pulses it had more than frames, a pause of the trigger's included}).
		"""
		pulses = {o: (now[o][clock] - then[clock]) / self.Period() - (now[o][0] - then[0]) for o, then in base.items() if
			o in now}
		middle = sorted(pulses.values())[(len(pulses) - 1) // 2] # of two, the one with fewer: losing only adds
		return pulses[c] - middle, (now[c][clock] - base[c][clock]) / self.Period(), pulses

	def Look(self, frames, rings):
		"""
		One look: {camera: its frame of the set's number} and {camera: its ring's frame numbers, host times and stamps (s),
		oldest first}, of every camera that sends any. Returns the cameras whose frame isn't of the others' moment: they
		share no view in this set.
		"""
		now = {c: (int(n[-1]), float(s[-1]) * 1e9, float(h[-1])) for c, (n, h, s) in rings.items() if len(n)}
		steps = np.concatenate([np.diff(s) * 1e9 for _, _, s in rings.values()] or [[]])
		if not len(steps) or not np.isfinite(steps).all():
			steps = np.concatenate([np.diff(h).astype(float) for _, h, _ in rings.values()] or [[]])
		if len(steps):
			self.periods.append(np.median(steps))
		before, self.newest = self.newest, {c: k[0] for c, k in now.items()}
		if self.Period() is None or len(now) < 2:
			return []
		clock = 1 if all(np.isfinite(k[1]) for k in now.values()) else 2
		# A camera with no new frame since the last look says nothing of the pulses meanwhile: it stays as it was. Nor does
		# one that was unplugged: campy carries its clock on by whole frames, not by the trigger's pulses
		fresh = {c: k for c, k in now.items() if k[0] > before.get(c, 0) and not self.skips.get(c)}
		short = {c: k for c, (k, _) in self.runs.items() if c not in fresh}
		for c in fresh if len(fresh) > 1 else ():
			if self.base[c] is None:
				self.base[c] = self.anchor[c] = dict(fresh)
				continue
			more, passed, pulses = self.More(self.base[c], c, fresh, clock)
			k = int(round(more))
			drift, since, _ = self.More(self.anchor[c], c, fresh, clock)
			if clock == 1 and (abs(more - k) > Off(passed) or abs(drift - round(drift)) > Off(since)):
				self.odd[c] = self.odd.get(c, 0) + 1
				if self.odd[c] >= SLIPPED_SETS and c not in self.lost:
					self.adrift.setdefault(c, int(self.base[c][c][0]))
			elif abs(more - k) > 0.25:
				pass # without a clock: its frames came late
			elif k > 0:
				short[c] = k
			elif k < 0 and c not in self.adrift: # the others lost some, all of them
				short.update({o: -k for o, m in pulses.items() if o != c and abs(m - pulses[c] + k) < 0.25})
			elif k == 0:
				# In step: from here on, so that two clocks' own difference doesn't add up. A camera with no new frame is
				# taken along, as if it had gone on in step
				on = [a - b for a, b in zip(fresh[c], self.base[c][c])]
				self.base[c] = {**fresh, **{o: (fresh[o][0] + int(round(pulses[o] - pulses[c])),) + fresh[o][1:] if o in
					pulses else tuple(a + b for a, b in zip(then, on)) for o, then in self.base[c].items()}}
				self.odd[c] = 0
				if since > ANCHORED:
					self.anchor[c] = self.base[c]
		runs = {}
		for c, frames_short in short.items():
			runs[c] = frames_short, self.runs.get(c, (0, 0))[1] + (c in fresh)
			if runs[c][1] >= (1 if clock == 1 else 2) * SLIPPED_SETS and c not in self.adrift:
				self.Lose(c, frames_short, int(self.base[c][c][0]))
		self.runs = runs
		# A camera a ring's length behind has no frame of the set's number any more
		top = max(self.newest.values())
		far = {c for c, n in self.newest.items() if top - n >= self.slots - 1 and n > before.get(c, n)}
		late = self.Late({c: f.hostTime for c, f in frames.items()}) if frames else {}
		return sorted({c for c, k in late.items() if not 0 <= k <= TOGETHER} | far)

	def Written(self, c, written, newest):
		"""
		At each look, how many frames camera c's feed has written, and its newest frame's number, read in that order: a
		frame that comes between the two makes it one more for that look only. Frames count from 1, so this also tells
		what it lost before the first look.
		"""
		self.skips[c] = newest - written
		looks = self.skipped.setdefault(c, collections.deque(maxlen=SLIPPED_SETS + 1))
		looks.append((newest - written, newest))
		lost = min(k for k, _ in list(looks)[-SLIPPED_SETS:])
		if len(looks) >= SLIPPED_SETS and lost > 0:
			self.Lose(c, lost, None if looks[0][0] >= lost else looks[0][1])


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
		self.shown = False # an earlier viewer of this recording saw enough of the board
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
		# An earlier viewer of this recording saw a camera lose frames, or run out of step: that stays so
		earlier = (ReadReport(self.folder) if self.folder is not None else None) or {"lost": [], "adrift": []}
		self.shown = bool(earlier.get("enough")) or earlier.get("short") == {"cameras": [], "links": []}
		for k in earlier["lost"] + earlier["adrift"]:
			if k["camera"] in self.coverage.names:
				c = self.coverage.names.index(k["camera"])
				if "frames" in k:
					self.coverage.lost[c] = k["frames"], k["at_s"]
				else:
					self.coverage.adrift[c] = k["at_s"]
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
		apart = self.slips.Look(frames, {c: self.readers[c].Slots()[:3] for c in latest})
		if not frames:
			return False
		period = self.slips.Period()
		late = {} if period is None else {c: k * period / 1e9 for c, k in self.slips.Late({c: f.hostTime for c, f in
			frames.items()}).items()}
		found = [None] * len(self.readers)
		for c, frame in frames.items():
			found[c] = self.detector.Find(Gray(frame.image, self.pixelFormats[c]))
			if self.stopping.is_set():
				return False
		with self.lock:
			self.coverage.Add(found, apart, late)
			self.coverage.period = None if period is None else period / 1e9
			def At(number):
				return None if number is None else max(0, number - 1) * self.slips.Period() / 1e9
			for c, (count, number) in self.slips.lost.items():
				self.coverage.lost[c] = count, self.coverage.lost[c][1] if c in self.coverage.lost else At(number)
			for c, number in self.slips.adrift.items():
				self.coverage.adrift.setdefault(c, At(number))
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
		if self.shown and report["again"]: # what this viewer missed doesn't undo it
			report["short"] = {"cameras": [], "links": []}
		report["open"] = not last # still so when the viewer was ended before its last word: the panel then says so
		if report == self.written:
			return
		path = os.path.join(self.folder, FILE)
		if self.late and not report["enough"] and not report["again"] and not report["apart"] and self.written is None:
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
