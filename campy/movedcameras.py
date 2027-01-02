"""
Which cameras moved since they were calibrated. A calibration's own error
never shows it, so there are two checks, both without a board:

Compared(new, old)       two calibrations of the same cameras, one after the
                         other: campy-calibrate asks it of each new one. The
                         new one is right about a camera that moved; what was
                         recorded between the two may not be.
Checked(log, calibration)  a recording that campy-live tracked in 3D, against
                         the calibration it was tracked with, by the animals
                         themselves (the post step "moved"). When a camera
                         moved, that calibration is wrong from then on.

What they promise
-----------------
- A camera is called moved only when the others agree with each other
  without it: more than half of the cameras, and for Checked at least 3.
  Where that leaves more than one answer it says that a camera moved, and not
  which (one_of); with too little to go by, only that, and why.
- Two bad cameras at once don't put the blame on good ones: the worst is left
  out and the rest judged again, until they agree; then each one left out is
  judged once more, by those that do, and it is seen whether as many others
  agree as well (two neighbours that moved, with one that didn't).
- "In place" is said of a camera that was judged, never of one that couldn't
  be. One that found next to none of the animals that should be in its
  picture is named (blind): knocked right away, or something is in front.
- An animal that a camera can't see, behind a wall or a house, isn't taken for
  another one that it can, also when no other camera sees that one. Where it
  leaves too little to judge the camera by, it isn't judged.
- Everything is compared where the camera sees it, in its own picture's
  pixels, lens centre and bend included (pose3d.Camera.Project). Leaving the
  lens centre out gave wrong shifts.

What they can't tell
--------------------
- Every camera moved together, as when the whole frame is carried elsewhere:
  the cameras still agree with each other, and so does their 3D.
- Checked goes by the middle (median) of what the animals show of a camera. A
  camera turned about its own axis, or zoomed, moves the middle of its
  picture least (with made-up cameras a turn of 5 degrees read 4 px); one
  bumped late in a recording shows only in the next one.
- Compared, with 3 cameras: a move of 1 to 2 px, which the overlay can share
  out between the three.
- An animal in a house that only one camera looks into, when it goes along
  with the one outside, or the house nearly always hides two others from that
  camera: Checked can say that it moved (6 of 400 made-up recordings, most
  with such a house; 129 when a find there was taken for the nearest animal).
- A camera that moved, when a house hides the animals from it most of the
  time: in a short recording too few are left to judge it by, and it isn't.
- Checked calls a camera moved too when the calibration was wrong about it
  from the start: its 3D is wrong either way, and a new calibration mends it.
- That a limit fits another rig: CALIBRATIONS_PX and ANIMALS_PX say what each
  was measured on.

What Checked found is kept in the recording's folder (FILE), and beside the
calibration (Path: calibration.moved.json, by Keep), so that the next start
knows it (Known, which calibrate.DoubtOf says everywhere). Each camera has an
entry of its own there, the latest recording's that said something of it, by
when that was made: that it moved, that it is one of several of which one or
more did, or that it is in place. One that finds it in place clears it, one
that couldn't tell clears nothing, and an old recording checked again by hand
changes nothing that a newer one found.

By hand, on a recording's folder, writing nothing: CheckRecording(folder,
keep=False).

A check needs campy/pose3d.py, so scipy; reading what was kept (Known) needs
numpy alone, as campy-live's environment and the camera window's do it too.
"""

import datetime, itertools, math, os, tempfile, warnings

import numpy as np

from campy import manifest, strictjson

# Compared: a camera this many pixels off has moved. Measured on 30 December 2026 with this code, on 8 pairs of past
# calibrations of one 8-camera rig: cameras in place were up to 0.6 px off, those that had moved 1.6 px and more
CALIBRATIONS_PX = 1.0
# Checked: likewise. Measured the same day with this code, on 6 recordings of that rig (mice, 1280 x 1024 pictures), each against
# several of its calibrations, 24 pairings: cameras in place read up to 1.9 px (a body point seen from one side isn't quite the one
# seen from another), one up to 3.4 px against calibrations it had moved 1.6 px from; those that had moved read 7.2 px and
# more. One rig, one kind of animal, and nothing in between to try it on: it separated what there was, and isn't a tested limit
ANIMALS_PX = 5.0

DROP_PX = 15.0 # Checked: a view this far from the others' 3D point is left out of it (pose3d.TriangulateChecked)
LOOKED, VIEWS = 3000, 600 # Checked: how many sets are looked through for animals, and how many animals in them are used
# Of the animals in one place (cubes with an edge of 5% of the cameras' distance), at most so many: hours asleep in a corner
# would otherwise judge a camera by how it sees that corner
PLACE, PER_PLACE = 0.05, 20
MIN_VIEWS = 100 # a camera with fewer animals to judge it by can't be told; with PER_PLACE, they were in 5 places at least
BLIND = 0.05 # Checked: a camera that found an animal in fewer than this share of the pictures that should show one is blind
# Checked: what a camera finds far from where the animal should be is that animal, seen by a camera that moved, when it goes along
# with it by this share or more (Going), on a straight line to within FITS of how far it goes. Made-up animals on random paths, 1,000
# recordings: a moved camera's finds keep to the line to within 0.25 or better nearly always, whichever way round it is; another
# animal's hardly ever do. Asked where MIN_LONE views or more can tell
FOLLOWS, FITS, MIN_LONE = 0.5, 0.3, 10
MIN_POINTS = 20 # Compared: likewise, of the 125 points where the cameras look

FILE = "moved_cameras.json" # Checked's result, in the recording's folder


def Path(calibration):
	"""Where what is known of a calibration's cameras is kept: beside it, calibration.toml -> calibration.moved.json."""
	return os.path.splitext(str(calibration))[0] + ".moved.json"


def Cameras(calibration, names=None):
	# A calibration.toml's cameras; cameras as they are
	from campy import pose3d
	return pose3d.LoadCalibration(calibration, names) if isinstance(calibration, (str, os.PathLike)) else list(calibration)


def Size(camera):
	# Its picture's (width, height): the calibration's, else twice its lens centre
	try:
		size = np.asarray(camera.size, float).ravel()
	except (TypeError, ValueError):
		size = np.empty(0)
	return size if size.size == 2 and (size > 0).all() else 2 * np.asarray(camera.c, float)


def Seen(camera, X):
	"""
	(pixels, whether that is in its picture) of world points X (..., 3). A point far outside a bent lens's view can land inside
	the picture by its formula, which folds back out there: only one that comes back from its pixel to where it was counts.
	"""
	with np.errstate(all="ignore"):
		depth = (np.asarray(X, float) @ camera.R.T + camera.t)[..., 2]
		n = camera.ProjectNormalized(X)
		p = camera.Distort(n)
		back = np.abs(camera.Normalize(p) - n) * camera.f
		return p, (depth > 0) & ((p >= 0) & (p < Size(camera)) & (back < 0.5)).all(-1)


def Untold(names, limit):
	# The result, with nothing in it yet
	return {"schema": 1, "limit_px": limit, "told": False, "why": None, "moved": [], "one_of": [],
		"cameras": {name: {"moved": None, "px": None, "x": None, "y": None} for name in names}}


def Listed(names, last="and"):
	names = list(names)
	return names[0] if len(names) == 1 else "{} {} {}".format(", ".join(names[:-1]), last, names[-1])


# ------------------------------------------------------------------ two calibrations

def Compared(new, old):
	"""
	Which cameras moved between two calibrations of the same cameras (calibration.toml files, or lists of pose3d.Camera): the
	two worlds are laid over each other by the cameras that agree, then each camera's shift is where it now sees the places it
	looks at, against where it saw them. {told, why (it couldn't be), moved: [names], one_of: [names] (one or more of these
	moved, and it can't be said which), cameras: {name: {moved: true, false or null (not judged), px, x, y}}, scale (of new's
	world to old's), limit_px}, and, where no more than half agree with each other, apart: [how many do, of how many].
	"""
	new, old = ({c.name: c for c in Cameras(which)} for which in (new, old))
	names = [name for name in old if name in new]
	out = dict(Untold(names, CALIBRATIONS_PX), scale=None)
	if len(names) < 3:
		return dict(out, why="it takes 3 cameras that both calibrations have, and they have {}".format(len(names) or "none"))
	over = _Overlay({n: new[n] for n in names}, {n: old[n] for n in names})
	names = list(over.X) # those that can be judged
	if len(names) < 3:
		return dict(out, why="only {} of the cameras see{} the place where most of them look, at the same picture size as "
			"before".format(len(names) or "none", "s" if len(names) == 1 else ""))
	groups = {} # the cameras that agree with each other: (how closely, the overlay)
	for pair in itertools.combinations(names, 2):
		use, place = set(pair), over.Start(*pair)
		for _ in range(10):
			place = over.Fit(sorted(use), place)
			agree = {n for n in names if over.Px(place, n) < CALIBRATIONS_PX}
			if len(agree) < 2 or agree == use:
				break
			use = agree
		if len(agree) >= 2:
			found = (sum(over.Px(place, n) for n in agree), place.tolist())
			groups[frozenset(agree)] = min(found, groups.get(frozenset(agree), found))
		if len(agree) == len(names):
			break
	most = max(map(len, groups), default=0)
	if 2 * most <= len(names):
		return dict(out, apart=[max(most, 1), len(names)], why="no more than {} of the {} cameras agree with each other: either "
			"several moved, or one of the two calibrations is wrong".format(max(most, 1), len(names)))
	best = [group for group in groups if len(group) == most]
	place = np.array(min(groups[group] for group in best)[1])
	sure = frozenset.intersection(*best)
	for n in names:
		x, y = np.median(over.Shifts(place, n), axis=0)
		out["cameras"][n].update(px=round(over.Px(place, n), 2), x=round(float(x), 2), y=round(float(y), 2),
			moved=False if n in sure else True if len(best) == 1 else None)
	rest = [n for n in names if n not in sure]
	return dict(out, told=True, scale=round(math.exp(place[6]), 6), **({"moved": rest} if len(best) == 1 else {"one_of": rest}))


def Where(cameras, n=5):
	"""
	n^3 points where the cameras look: around the place their axes cross, to a fifth of the cameras' distance from it each way.
	Axes that hardly cross (cameras side by side) leave open how far along them that is: a weak pull then puts it twice as far
	ahead as the cameras are from their middle.
	"""
	C, axes = np.array([c.center for c in cameras]), np.array([c.R[2] for c in cameras])
	middle, ahead = C.mean(0), axes.mean(0)
	pull = 1e-3 * len(cameras)
	M = pull * np.eye(3)
	b = pull * (middle + 2 * np.linalg.norm(C - middle, axis=1).mean() * ahead / max(np.linalg.norm(ahead), 1e-9))
	for c, d in zip(C, axes):
		P = np.eye(3) - np.outer(d, d)
		M, b = M + P, b + P @ c
	centre = np.linalg.solve(M, b)
	g = np.linspace(-0.2, 0.2, n) * np.median(np.linalg.norm(C - centre, axis=1))
	return centre + np.array(list(itertools.product(g, g, g)))


class _Overlay:
	"""old's world laid over new's. A place is [turn (3), move (3), log of the scale]: x -> scale R (x - middle) + move."""

	def __init__(self, new, old):
		X = Where(list(old.values()))
		self.new, self.old, self.middle = new, old, X.mean(0)
		self.X, self.P = {}, {} # by camera that can be judged: the points in its picture, and where old has them there
		for name, camera in old.items():
			p, seen = Seen(camera, X)
			sized = camera.size is not None and new[name].size is not None
			if seen.sum() >= MIN_POINTS and (not sized or np.allclose(Size(camera), Size(new[name]))):
				self.X[name], self.P[name] = X[seen], p[seen]
		self.size = float(np.linalg.norm(X - self.middle, axis=1).max())

	def Shifts(self, place, name):
		# How far each point is, in the camera's picture, from where it was: at most the picture's diagonal
		from campy import pose3d
		x = math.exp(place[6]) * (self.X[name] - self.middle) @ pose3d.Rodrigues(place[:3]).T + place[3:6]
		camera, far = self.new[name], float(np.linalg.norm(Size(self.new[name])))
		with np.errstate(all="ignore"):
			d = camera.Project(x) - self.P[name]
			gone = (x @ camera.R.T + camera.t)[:, 2] <= 0 # it looks the other way now
		d[gone | ~np.isfinite(d).all(1)] = far
		return d * np.minimum(1, far / np.maximum(np.linalg.norm(d, axis=1), 1e-9))[:, None]

	def Px(self, place, name):
		return float(np.median(np.linalg.norm(self.Shifts(place, name), axis=1)))

	def Start(self, i, j):
		# As if neither i nor j had moved: turned as i was, i in its place, and as large as puts j at its distance
		from campy import pose3d
		R = self.new[i].R.T @ self.old[i].R
		was, now = (float(np.linalg.norm(c[i].center - c[j].center)) for c in (self.old, self.new))
		s = now / was if was > 1e-9 and now > 1e-9 else 1.0
		return np.r_[pose3d.RotationVector(R), s * R @ (self.middle - self.old[i].center) + self.new[i].center, math.log(s)]

	def Fit(self, use, place):
		# place, moved until the cameras in use agree as closely as they can (least squares, by Gauss-Newton)
		off = lambda p: np.concatenate([self.Shifts(p, n).ravel() for n in use])
		small = 1e-6 * np.r_[1, 1, 1, np.full(3, self.size), 1]
		r = off(place)
		for _ in range(20):
			J = np.stack([off(place + d) - r for d in np.diag(small)], 1)
			step = np.linalg.lstsq(J, -r, rcond=None)[0] * small
			for _ in range(10): # never to where they agree less
				if (off(place + step) ** 2).sum() <= (r ** 2).sum():
					break
				step /= 2
			else:
				break
			before, place = (r ** 2).sum(), place + step
			r = off(place)
			if before - (r ** 2).sum() <= 1e-9 * (1 + before):
				break
		return place


# ------------------------------------------------------------------ a recording, by its animals

def Checked(log, calibration, names=None, leave_out=()):
	"""
	Which cameras aren't where the calibration (calibration.toml, or pose3d.Cameras) has them, by a recording that campy-live
	tracked in 3D with it. log: its campy-live.npy, or that file's rows; names: the calibration's names of the log's cameras,
	in its order (None: as campy-live says beside the log; for a list of cameras: as they come); leave_out: cameras not to
	judge, nor to judge by.

	Each camera is hidden in turn. The others put the animals' body points in 3D, and where those are in the hidden camera's
	picture is compared with the nearest animal it found there, whether or not live tracking had counted it as the same: a
	camera that moved is often left out. The middle of those offsets, x and y each with its sign, is near 0 for a camera in
	its place, whatever the noise. Compared's result, with views: how many animals each camera was judged by, and blind: [names],
	the cameras that found next to none of the animals that were in their picture by the calibration.
	"""
	if isinstance(calibration, (str, os.PathLike)) and names is None:
		names = Names(log)
	cams = Cameras(calibration, names)
	rows = np.load(log, mmap_mode="r") if isinstance(log, (str, os.PathLike)) else log
	names = [c.name for c in cams]
	out = dict(Untold(names, ANIMALS_PX), blind=[])
	for camera in out["cameras"].values():
		camera["views"] = 0
	if "members" not in (rows.dtype.names or ()):
		return dict(out, why="campy-live tracked in 2D only")
	if rows.dtype["members"].shape[-1] != len(cams):
		raise ValueError("the log has {} cameras, and {} were given".format(rows.dtype["members"].shape[-1], len(cams)))
	use = [v for v, name in enumerate(names) if name not in leave_out]
	if len(use) < 3:
		return dict(out, why="it takes 3 cameras, and there {} {}".format("is" if len(use) == 1 else "are", len(use) or "none"))
	with warnings.catch_warnings():
		warnings.simplefilter("ignore", RuntimeWarning) # numpy's, of an animal with no body point
		animals = _Animals(rows, cams)
		first = off = {v: animals.Offset(use, v) for v in use}
		told = [v for v in use if first[v]["views"] >= MIN_VIEWS]
		for v in use:
			out["cameras"][names[v]]["views"] = first[v]["views"]
		out["blind"] = [names[v] for v in use if v not in told and animals.Blind(use, v)]
		if len(told) < 3:
			# Of 3 cameras, one far off is left out of the tracking, and the other two alone can say so. Which of the 3 it is they can't
			seeing = [v for v in use if v in told or (animals.members[:, v] >= 0).sum() >= MIN_VIEWS]
			if len(seeing) >= 3 and any(first[v]["px"] > ANIMALS_PX for v in told):
				for v in told:
					out["cameras"][names[v]].update(first[v])
				return dict(out, told=True, one_of=[names[v] for v in seeing])
			return dict(out, why="too few animals that 3 cameras saw at once, in different places: {} camera{} could be judged, and "
				"it takes 3{}".format(len(told) or "no", "" if len(told) == 1 else "s", ". " + BlindText(out) if out["blind"] else ""))
		bad = lambda off: [v for v in told if v in off and off[v]["views"] >= MIN_VIEWS and off[v]["px"] > ANIMALS_PX]
		left = []
		while bad(off) and sum(v in off for v in told) > 3:
			left.append(max(bad(off), key=lambda v: off[v]["px"]))
			use = [v for v in use if v not in left]
			off = {v: animals.Offset(use, v) for v in use}
		if not bad(off): # the rest agree. One left out before a worse one was may agree with them too
			for v in sorted(left, key=lambda v: first[v]["px"]):
				again = {u: animals.Offset(use + [v], u) for u in use + [v]}
				if again[v]["views"] >= MIN_VIEWS and not bad(again):
					use, off = use + [v], again
			left = [v for v in left if v not in use]
			off = {**off, **{v: animals.Offset(use + [v], v) for v in left}} # by those that agree, not by each other
		agree = [v for v in told if v in use and off[v]["views"] >= MIN_VIEWS and off[v]["px"] <= ANIMALS_PX]
		if len(agree) < 3 or 2 * len(agree) <= len(told) or bad({v: off[v] for v in use}):
			for v in told:
				out["cameras"][names[v]].update(first[v])
			return dict(out, told=True, one_of=[names[v] for v in told])
		others = [set(group) for group in animals.Groups(agree, [v for v in told if v in left])]
	if others:
		sure = set(agree).intersection(*others)
		for v in told:
			out["cameras"][names[v]].update(off[v], moved=False if v in sure else None)
		return dict(out, told=True, one_of=[names[v] for v in told if v not in sure])
	moved = [v for v in told if v in left and v in bad(off)]
	for v in told:
		out["cameras"][names[v]].update(off[v], moved=False if v in agree else True if v in moved else None)
	# (left out, and yet not off by those that agree: with none that is, one of these it must be)
	return dict(out, told=True, moved=[names[v] for v in moved], one_of=[] if moved else [names[v] for v in told if v in left])


class _Animals:
	"""The animals of a log that a camera can be judged by: a few hundred, from sets spread over all of it."""

	def __init__(self, rows, cams):
		self.cams = cams
		at = np.unique(np.linspace(0, len(rows) - 1, min(len(rows), LOOKED)).astype(int)) if len(rows) else np.empty(0, int)
		members = np.asarray(rows["members"][at])
		s, a = np.nonzero((members >= 0).sum(-1) >= 2)
		where = np.nanmedian(np.asarray(rows["points3d"][at], float)[s, a], axis=1) if len(s) else np.empty((0, 3))
		keep = np.isfinite(where).all(1)
		s, a, where = s[keep], a[keep], where[keep]
		if len(s):
			far = np.median(np.linalg.norm(np.array([c.center for c in cams]) - np.median(where, axis=0), axis=1))
			keep = Spread(np.floor(where / (PLACE * far)).astype(np.int64), PER_PLACE)
			keep = keep[np.unique(np.linspace(0, len(keep) - 1, min(len(keep), VIEWS)).astype(int))]
			s, a = s[keep], a[keep]
		self.members = members[s, a] # (animals, cameras): which of the camera's animals it is, -1 none
		self.found = np.asarray(rows["keypoints"][at[s]], float) # (animals, cameras, the camera's animals, body points, 2)
		n = np.arange(len(s))
		self.rays = []
		for v, camera in enumerate(cams):
			xy = self.found[n, v, np.maximum(self.members[:, v], 0)]
			self.rays.append(camera.Normalize(np.where((self.members[:, v] >= 0)[:, None, None], xy, np.nan)))
		self.rays = np.stack(self.rays)
		# Whose each found animal is, going by where live tracking has all of the set's animals: the nearest one's, whoever it
		# counted it as. One that the camera can't see, behind a wall, is then not compared with the one on this side of it
		self.own = np.ones(self.found.shape[:3], bool) # (animals, cameras, the camera's animals)
		# What is left once each find in the place of an animal of the set is taken out, and that animal: which finds, and how
		# many of the set's animals, if this one is among them (else 0). When it is the only one left, whether a find is this one can
		# be asked (Going); with more, the nearest find is often another one's
		self.free = np.zeros(self.found.shape[:3], bool) # (animals, cameras, the camera's animals)
		self.left = np.zeros(self.found.shape[:2], int) # (animals, cameras)
		if len(s):
			points = np.asarray(rows["points3d"][at[s]], float) # (animals, the set's animals, body points, 3)
			there = (members[s] >= 0).sum(-1) >= 2
			points[~there] = np.nan # (what isn't an animal of this set)
			for v, camera in enumerate(cams):
				p, seen = Seen(camera, points)
				p[~seen] = np.nan
				away = np.nanmedian(np.linalg.norm(self.found[:, v, :, None] - p[:, None], axis=-1), axis=-1)
				away = np.where(np.isfinite(away), away, np.inf) # (animals, the camera's animals, the set's animals)
				if members.shape[1] > 1:
					self.own[:, v] = away[n, :, a] <= away.min(-1)
				near = away <= DROP_PX
				self.free[:, v] = np.isfinite(self.found[:, v]).any((-1, -2)) & ~near.any(2)
				left = there & ~near.any(1)
				self.left[:, v] = np.where(left[n, a], left.sum(1), 0)

	def Offset(self, use, v):
		"""
		Camera v against the others in use: {views, px, x, y}. An animal counts when 3 others saw it, or 2 where live tracking
		had v see it too, or where there are only 2 others.
		"""
		rest = [u for u in use if u != v]
		n = (self.members[:, rest] >= 0).sum(1)
		s = np.nonzero((n >= 3) | (n == 2) & ((self.members[:, v] >= 0) | (len(rest) == 2)))[0]
		nothing = {"views": 0, "px": None, "x": None, "y": None}
		if not len(s):
			return nothing
		should = self.Projected(rest, v, s)
		d = self.found[s, v] - should[:, None] # (animals, the camera's animals, body points, 2)
		away = np.nanmedian(np.linalg.norm(d, axis=-1), axis=-1)
		away[~self.own[s, v]] = np.nan
		there = np.isfinite(away).any(1)
		if not there.any():
			return nothing
		each, nearest = np.arange(len(s)), np.where(np.isfinite(away), away, np.inf).argmin(1)
		d, away = d[each, nearest], away[each, nearest]
		x, y = np.nanmedian(d[there].reshape(-1, 2), axis=0)
		if math.hypot(x, y) > ANIMALS_PX:
			# It moved, or what it finds there is another animal, in a house that only it looks into: with one camera to see it,
			# that one has no place in 3D for own to go by. Then no find of that kind, far from the others' animals, says anything
			# of v. Asked of one find by itself, and of several: a camera that moved can see the house's animal beside its own
			far, free, left = there & (away > DROP_PX), self.free[s, v], self.left[s, v]
			far &= left >= 1
			for these in (far & (free.sum(1) == 1), far & (free.sum(1) > 1)):
				lone = these & (left == 1)
				if lone.sum() >= MIN_LONE and Going(np.where(free[lone][..., None, None], self.found[s[lone], v], np.nan), should[lone]) < FOLLOWS:
					there &= ~these
			if not there.any():
				return nothing
			x, y = np.nanmedian(d[there].reshape(-1, 2), axis=0)
		return {"views": int(there.sum()), "px": round(math.hypot(x, y), 2), "x": round(float(x), 2), "y": round(float(y), 2)}

	def Projected(self, rest, v, s):
		# Where the cameras in rest have the body points of animals s in camera v's picture; nan where they aren't in it
		from campy import pose3d
		X, _, used = pose3d.TriangulateChecked(self.rays[rest][:, s], [self.cams[u] for u in rest], reproj_threshold=DROP_PX)
		p, seen = Seen(self.cams[v], X)
		p[~seen | (used < 2)] = np.nan
		return p

	def Blind(self, use, v):
		"""Whether camera v found no animal at all in nearly all of the pictures that should show one, by 2 others or more."""
		rest = [u for u in use if u != v]
		s = np.nonzero((self.members[:, rest] >= 0).sum(1) >= 2)[0]
		if not len(s):
			return False
		s = s[np.isfinite(self.Projected(rest, v, s)).all(-1).mean(-1) >= 0.5] # most of the animal is in its picture
		return len(s) >= MIN_VIEWS and np.isfinite(self.found[s, v]).any((1, 2, 3)).mean() < BLIND

	def Groups(self, agree, left):
		"""
		Other groups of cameras, as many as agree, that agree with each other as well: some of those left out with some of agree.
		(Every combination is tried: 1.4 s in all with 8 cameras of which 3 moved, 20 s with 12 and 5, 6 minutes with 16 and 7.)
		Two neighbours that moved can agree with one that didn't, and then nothing says which of the two groups moved. Only groups
		where at least a third of the cameras that judge one left out were left out too: with fewer, the rest show that it moved.
		"""
		for n in range(1, len(left) + 1):
			if 3 * n < len(agree) + 2:
				continue
			for moved in itertools.combinations(left, n):
				for rest in itertools.combinations(agree, len(agree) - n):
					group = list(moved + rest)
					off = (self.Offset(group, v) for v in group) # (those left out first: they show soonest that it doesn't)
					if all(o["views"] >= MIN_VIEWS and o["px"] <= ANIMALS_PX for o in off):
						yield group


def Going(found, should):
	"""
	How far what a camera found (found: places, its finds, body points, 2) goes for each pixel that the animal goes (should: places,
	body points, 2), over all the places: about 1 for the same animal, whichever way round the camera is now and wherever it looks
	from; little for another one, in a house. 0 where the finds don't keep to one straight line from the animal's places (FITS), and
	for a mirror image: a wall's reflection of the animal. Where there are several finds, by those that do keep to one.
	"""
	at, should = np.nanmedian(found, axis=2), np.nanmedian(should, axis=1)
	each, one = np.arange(len(at)), np.ones(len(at))
	away = lambda places: np.where(np.isfinite(at).all(2), np.linalg.norm(at - places[:, None], axis=2), np.inf)
	nearest = at[each, away(should).argmin(1)]
	best = 0.0
	for places in (should, should + np.median(nearest - should, axis=0)): # from where it should be, and as if all were moved alike
		for _ in range(6):
			pick = at[each, away(places).argmin(1)]
			for _ in range(3): # less what is far off: a few finds of something else would pull the line to them
				off = np.linalg.norm(pick - places, axis=1)
				use = off <= 3 * np.median(off) + 1e-9
				middle = should[use].mean(0)
				line = np.linalg.lstsq(np.c_[should[use] - middle, one[use]], pick[use], rcond=None)[0]
				places = np.c_[should - middle, one] @ line
			off = np.linalg.norm(pick - places, axis=1)
		went = should[use] - should[use].mean(0)
		spread = went.T @ went
		mirrored = np.linalg.det(line[:2]) * math.sqrt(max(np.linalg.det(spread), 0)) < -0.2 * np.trace(spread) / 2
		along = math.sqrt(((went @ line[:2]) ** 2).sum() / max(len(went), 1)) # how far they go, by that line
		if not mirrored and np.median(off) <= FITS * along:
			best = max(best, along / math.sqrt(max(np.trace(spread) / max(len(went), 1), 1e-9)))
	return best


def Spread(places, most):
	# The rows of places (n, 3) to keep, in order: at most that many of each place, evenly over its own
	_, place, count = np.unique(places, axis=0, return_inverse=True, return_counts=True)
	place = place.ravel()
	order = np.argsort(place, kind="stable")
	rank = np.arange(len(place)) - np.repeat(np.cumsum(count) - count, count)
	n = np.repeat(np.maximum(count, most), count)
	return np.sort(order[(rank * most) // n != ((rank - 1) * most) // n])


# ------------------------------------------------------------------ a recording's folder

def Names(log):
	"""The calibration's names of a log's cameras, in its order, as campy-live's summary or session file beside it has them."""
	log = str(log)
	for path, find in ((os.path.splitext(log)[0] + ".json", lambda d: d.get("calibration_names")),
			(os.path.join(os.path.dirname(log), manifest.LIVE_FILE), lambda d: d["calibration"]["cameraNames"])):
		try:
			with open(path, encoding="utf-8") as f:
				names = find(strictjson.load(f))
			if names:
				return [str(name) for name in names]
		except (OSError, ValueError, KeyError, TypeError, AttributeError):
			pass
	raise ValueError("nothing beside {} says which cameras it is of, in its order: give their names".format(log))


def Tracked(folder):
	"""
	What campy-live says of the calibration it tracked folder's recording with: {path (None: 2D only), sha256, text (the file's
	own; None from an older campy), names, recorded (when, ISO)}, or None when campy-live didn't run.
	"""
	from campy import endsummary, post
	logs = post.LivePartLogs(folder)
	if not logs:
		return None
	for path in endsummary.LiveFiles(folder):
		try:
			with open(path, encoding="utf-8") as f:
				data = strictjson.load(f)
			record = data["calibration"]
			return {"path": record["path"], "sha256": record.get("sha256"), "text": record.get("text"),
				"names": record["cameraNames"], "recorded": data["written"]["start"]}
		except (OSError, ValueError, KeyError, TypeError):
			pass # tracked in 2D, or it ended before it had written it: the next one's, else the log's own summary
	used = post.UsedCalibration(folder)
	return {"path": used["calibration"], "sha256": used["sha256"], "text": None, "names": None, "recorded":
		datetime.datetime.fromtimestamp(os.path.getmtime(logs[0])).astimezone().isoformat(timespec="seconds")}


def CheckRecording(folder, keep=True):
	"""
	Checked, of the recording in folder: its longest log, against the calibration it was tracked with. The result, with
	recording (the folder's name), recorded, calibration, sha256 and unkept (why it isn't kept beside the calibration, or
	None), or None when there is no 3D to check. keep: into the folder (FILE), and beside the calibration (Keep), when that is
	still the one it was tracked with. Raises OSError when the folder can't be written.
	"""
	from campy import calibrate, post
	folder = os.path.abspath(str(folder))
	used = Tracked(folder)
	if used is None or not used["path"]:
		return None
	log = max(post.LivePartLogs(folder), key=os.path.getsize)
	path, now = used["path"], manifest.Sha256(used["path"])
	names, wrong = used["names"], set()
	for other in post.LivePartLogs(folder): # one that crashed has no summary; the one started again has the same cameras
		try:
			with open(os.path.splitext(other)[0] + ".json", encoding="utf-8") as f:
				wrong |= {c["camera"] for c in strictjson.load(f).get("calibration_size_mismatch") or []}
		except (OSError, ValueError, KeyError, TypeError, AttributeError):
			pass
	try:
		names = names or Names(log)
		if used["text"]:
			with tempfile.TemporaryDirectory(prefix="campy-moved-") as place:
				with open(os.path.join(place, "calibration.toml"), "w", encoding="utf-8") as f:
					f.write(used["text"])
				cameras = Cameras(os.path.join(place, "calibration.toml"), names)
		elif now is None or used["sha256"] not in (None, now):
			raise ValueError("the calibration it was tracked with {} ({})".format("isn't there any more" if now is None else
				"was replaced since", path))
		else:
			cameras = Cameras(path, names)
		result = Checked(log, cameras, leave_out=wrong)
	except (OSError, EOFError, ValueError, KeyError, TypeError, IndexError) as e: # (EOFError: a log of no bytes)
		result = dict(Untold(names or [], ANIMALS_PX), blind=[], why=str(e) if type(e) is ValueError else "{}: {}".format(type(e).__name__, e))
	result.update(recording=os.path.basename(folder), recorded=used["recorded"], calibration=path, sha256=used["sha256"], unkept=None)
	if not keep:
		return result
	if result["told"]:
		try:
			result["unkept"] = Keep(path, result)
		except OSError as e:
			result["unkept"] = "{} can't be written ({})".format(Path(path), e.strerror or e)
	calibrate.WriteJson(os.path.join(folder, FILE), result)
	return result


def BlindText(result):
	names = result["blind"]
	return "{} found next to none of the animals that should be in {}: look at {}. Knocked out of place, or with something in its " \
		"way, a camera looks like that".format(Listed(names), "its picture" if len(names) == 1 else "their pictures",
		"its video" if len(names) == 1 else "their videos")


def Says(result):
	"""A told result of CheckRecording, in a sentence without its full stop."""
	cameras = result["cameras"]
	px = lambda name: "{:.0f} px".format(cameras[name]["px"])
	blind = result.get("blind") or []
	unjudged = [name for name in cameras if cameras[name]["moved"] is None and name not in result["one_of"] and name not in blind]
	untold = "; not judged, for too few animals or another picture size: {}".format(Listed(unjudged)) if unjudged else ""
	untold += ". " + BlindText(result) if blind else ""
	if result["moved"]:
		text = "{} ha{} moved since the calibration this recording was tracked with ({})".format(Listed(result["moved"]), "s" if
			len(result["moved"]) == 1 else "ve", ", ".join(px(n) if len(result["moved"]) == 1 else "{} {}".format(n, px(n)) for n in
			result["moved"]))
	elif result["one_of"]:
		text = "one or more of {} moved since the calibration this recording was tracked with (up to {}), and it can't be said " \
			"which".format(Listed(result["one_of"]), px(max(result["one_of"], key=lambda n: cameras[n]["px"] or 0)))
	else:
		judged = [name for name in cameras if cameras[name]["moved"] is False]
		return "{} of {} cameras are where the calibration has them (at most {} off){}".format(len(judged), len(cameras),
			px(max(judged, key=lambda n: cameras[n]["px"])), untold)
	return "{}: this recording's videos are fine, but its 3D may be wrong. First tell the person in charge of the rig, who checks and " \
		"tightens {}; then record the calibration again, before the next recording{}".format(text, "the camera's mount" if
		len(result["moved"]) == 1 else "each of these cameras' mounts", untold)


# ------------------------------------------------------------------ what is kept beside a calibration

def Keep(calibration, result):
	"""
	What CheckRecording found, into the file beside the calibration (Path), which keeps for each camera the latest recording's
	that said something of it: {moved: true, false, or null (one or more of the cameras with null did), px, recording,
	recorded}. px null: what was kept of the camera was lost when the file was damaged. Why it wasn't kept, or None. Raises
	OSError when it can't be written: what was there then stays.
	"""
	from campy import calibrate, post
	now = manifest.Sha256(calibration)
	if now is None:
		return "the calibration isn't there any more ({})".format(calibration)
	if result["sha256"] is None:
		return "campy-live didn't say which calibration.toml it read ({} may be another one by now)".format(calibration)
	if now != result["sha256"]:
		return "the calibration was replaced since ({})".format(calibration)
	path, said = Path(calibration), {"recording": result["recording"], "recorded": result["recorded"]}
	try:
		note = post.ReadHeld(lambda _: Read(calibration), path) # (Windows: a scanner may hold it for a moment)
		lost = False
	except OSError as e: # what it says is there still: nothing is written over it
		return "{} can't be read just now ({})".format(path, e.strerror or e)
	except ValueError:
		note, lost = None, True
	if not note or note["sha256"] != now:
		# Of a damaged one, nothing is known of any camera until a recording says it anew
		note = {"schema": 1, "sha256": now, "cameras": {name: dict(said, moved=None, px=None) for name in result["cameras"]} if lost
			else {}}
	unsaid = []
	for name, camera in result["cameras"].items():
		if camera["moved"] is None and name not in result["one_of"]:
			continue # it couldn't be judged
		before = note["cameras"].get(name)
		if before is None or calibrate.Time(before["recorded"]) <= calibrate.Time(said["recorded"]):
			note["cameras"][name] = dict(said, moved=camera["moved"], px=camera["px"] or 0.0)
		elif camera["moved"] is not False and before["moved"] is False:
			unsaid.append((name, before))
	try:
		calibrate.WriteJson(path, note)
	except OSError:
		try:
			os.remove(path + ".tmp")
		except OSError:
			pass
		raise
	return "a recording that is later by its time, {} ({}), found {} in place".format(unsaid[0][1]["recording"], calibrate.When(
		unsaid[0][1]["recorded"]), Listed(name for name, _ in unsaid)) if unsaid else None


def Read(calibration):
	"""The file beside a calibration, checked, whatever calibration.toml it is about; None without one. ValueError: it is damaged;
	OSError: it can't be opened (now)."""
	from campy import calibrate
	try:
		with open(Path(calibration), encoding="utf-8") as f:
			note = strictjson.load(f)
		for entry in note["cameras"].values():
			if calibrate.Time(entry["recorded"]) is None or not (entry["moved"] is None or isinstance(entry["moved"], bool)) or \
					not isinstance(entry["px"], (int, float)) and (entry["moved"] is not None or entry["px"] is not None):
				raise ValueError("not as campy writes it")
			entry["recording"]
		if not isinstance(note["sha256"], str):
			raise ValueError("not as campy writes it")
		return note
	except FileNotFoundError:
		return None
	except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as e:
		raise ValueError("{} can't be read ({})".format(os.path.basename(Path(calibration)), e)) from None


def Known(calibration):
	"""
	What recordings tracked with this calibration showed of its cameras since: {moved: {name: {px, recording, recorded}},
	one_of: {cameras, px, recording, recorded} or None (one or more of these moved; px the most, recorded the latest), unread:
	why it can't be told of some or all, or None}. None when none is known to have moved: every camera that was judged was in
	place, none was yet, or the file beside it is about another calibration.toml, there before.
	"""
	from campy import calibrate
	try:
		note = Read(calibration)
	except ValueError as e:
		return {"moved": {}, "one_of": None, "unread": str(e)}
	except OSError as e:
		return {"moved": {}, "one_of": None, "unread": "{} can't be read ({})".format(os.path.basename(Path(calibration)), e.strerror or e)}
	if note is None or note["sha256"] != manifest.Sha256(calibration):
		return None
	cameras = note["cameras"]
	moved = {name: entry for name, entry in cameras.items() if entry["moved"]}
	some = {name: entry for name, entry in cameras.items() if entry["moved"] is None and entry["px"] is not None}
	lost = [name for name, entry in cameras.items() if entry["moved"] is None and entry["px"] is None]
	one_of = dict(max(some.values(), key=lambda entry: calibrate.Time(entry["recorded"])), cameras=list(some), px=max(entry["px"] for
		entry in some.values())) if some else None
	unread = "what {} said of {} was lost when it was damaged, and no recording since could judge {}".format(os.path.basename(Path(
		calibration)), Listed(lost), "it" if len(lost) == 1 else "them") if lost else None
	return {"moved": moved, "one_of": one_of, "unread": unread} if moved or one_of or unread else None
