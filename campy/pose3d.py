"""
Live 3D poses from one synchronized set of 2D predictions, camera by camera.

Given what a top-down SLEAP model found in each camera of one frame set, this
decides which detection in each camera is the same animal, triangulates each
animal's nodes to 3D, and keeps each animal's identity from one set to the
next. It is meant to run inside the live inference process (campy-live),
once per set, on one CPU core: numpy and scipy only.

The association is LUC3D's cross-view tracker (pose/cross-view-tracker.js in
LUC3D, itself a port of sleap-3d's CrossViewTracker) with LUC3D's Track All
settings, so the live identities and 3D are what LUC3D would make offline:

- Each animal is a target with a 3D pose and, per camera, the detection it
  last matched there. Each set, camera by camera, a Hungarian assignment
  matches the targets to that camera's detections. The score of a pair adds,
  per node, a 3D term (how close the target's 3D point is to the ray of the
  detection's node; weight corr3d, normalized by distance_threshold mm) and a
  2D term (how close the target's 3D projects to the detection; weight
  corr2d). Every camera is scored against the targets as they stood at the
  start of the set; each target's 3D is solved again once, at the end.
- A camera's detection older than `stale` frames is dropped from its target
  before the set is matched, so a target is never held in place by a view it
  has not had for a while (LUC3D's stale-anchor fix). A setting changed from
  LUC3D's: 60 frames instead of 20. With 3 cameras an animal is often
  seen by one camera only for a while, and its target, left with that view,
  keeps its old 3D; on recorded sessions (bench/pose3d_validate.py) 60 gave
  fewer identity switches against LUC3D's own 8-camera tracking on 3 of 12
  camera triples and more on none.
- Detections left over in two cameras start new targets, paired by epipolar
  distance (the median over nodes), until there are n_animals targets. The
  best pairs start first, and none starts with its 3D within birth_apart
  (30 mm) of a target there already: a mouse found twice in two cameras
  (with --max-instances above the number of animals, or a doubled peak)
  doesn't take a second identity while another mouse has none. LUC3D takes
  its pairs in the order of the detections and doesn't look.
  Targets never end, so identities are the numbers 0 .. n_animals-1 for the
  whole recording: an animal that is lost (unseen) keeps its number and is
  matched again when it comes back.
- Three changes from LUC3D, for a 2D model that sometimes puts a node in the
  wrong place (one trained on another rig, say). A misplaced node
  triangulates to a 3D point far from its animal, often metres away, and
  LUC3D's per-node 3D term has no floor, so that one node outweighed all the
  others and a detection went to whichever target its bad node was least
  far from. Here:
  - a node's 3D term is never below -max_penalty x corr3d (4), so a node
    more than 5 x distance_threshold (125 mm, about a mouse's length) from
    the detection's ray counts the same however far it is. A floor of 1 did
    as well on ChronicRecord, but fighting mice, whose nodes are often 50 to
    125 mm apart, swapped more with it;
  - each target's own 3D, which the next set is matched against, keeps only
    the nodes whose views agree within match_reproj px (20): a node over it
    loses its worst view (down to 2), then is dropped;
  - new targets are paired by the median epipolar distance of their nodes,
    where LUC3D takes the mean.
  On the Dell Pro Max Slim FCS1250 (3 cameras, 3 white mice, a model trained on
  another rig) LUC3D's way grouped 56% of the mice right across the cameras
  and this one 97% (of the mice whose views can be grouped cleanly: every
  camera within 15 px; bench/pose3d_live_log.py). On 22 proofread sessions
  of another rig, 3 of its cameras at a time, it also more than halved the
  lasting identity switches (bench/pose3d_proofread.py).

Then each animal seen in at least 2 cameras this set is triangulated from this
set's detections only (DLT on undistorted points, in LUC3D's camera-centred
frame, optionally weighted by node score). A node whose reprojection error is
over reproj_threshold (50 px) loses the view that disagrees (down to 2) or, with
2 views, is dropped, so one camera's misplaced node does not pull the animal's
3D off (LUC3D keeps every view: reproj_threshold=0).

The cage (cage=, a Cage: optional). When one camera's detection is grouped
with another animal's in the other cameras, their rays can still meet, far
from both: with every camera on one side of the cage, often metres away,
past it. On 6 recordings of 3 and 5 mice with 4 cameras (2026-10-26), 0.2 to
1.1% of the animals triangulated more than 25 cm from the cage's middle. A
Cage is the cage's floor and height in the calibration's world (made in
campy-live-view, from its floor's corners clicked in 2 or more cameras), and
with one:
- an animal whose 3D middle (the median of its nodes) lands outside it is not
  found that set: no 3D (NaN), no detections grouped (members -1, n_views
  0), and poses.outside True. A node outside it, of an animal inside, is
  dropped (NaN);
- no new identity is started from a pair of detections whose 3D lands
  outside it (no identity is taken by a wrong pair);
- a target whose own 3D (what the next set is matched against) lands outside
  it keeps the 3D it had.
Outside means more than its margin (30 mm) past a wall, the floor or the top.

Interface
---------
    from campy import pose3d
    cameras = pose3d.LoadCalibration("calibration.toml",
        names=["Camera0_mid", "Camera1_topB", "Camera2_topC"])
    tracker = pose3d.Tracker(cameras, n_animals=5)
    for each set:
        poses = tracker.Update(keypoints, scores, frame=n)

keypoints  (cameras, instances, nodes, 2) pixels in the camera's own
           (distorted) image, as the model gives them; NaN for a missing node,
           and an instance with no node at all is no detection (so padding
           rows of NaN are fine). Cameras in the order given to Tracker.
scores     (cameras, instances, nodes) node confidences, or None
frame      the set's frame number (default: the previous one + 1). Staleness
           is counted in frames, so pass it when sets can be skipped.

poses.points3d  (n_animals, nodes, 3) world units of the calibration (mm),
                row = identity; NaN where not triangulated this set
poses.members   (n_animals, cameras) the instance used in each camera, -1 none
poses.n_views   (n_animals,) cameras that saw the animal this set
poses.reproj_px (n_animals, nodes) mean reprojection error, undistorted pixels
poses.outside   (n_animals,) True: its 3D landed outside the cage, so it is not found
poses.frame     the set's frame number

An animal seen in fewer than 2 cameras this set has no 3D (its row is NaN),
but keeps its identity. The Tracker holds per-camera state from set to set,
so give it every set in order (skipping some is fine; say so with frame=).

With the cage: pose3d.Tracker(cameras, n_animals=5, cage=pose3d.Cage.Load(path)),
or tracker.cage = ... between sets (None: no cage).

Poses sooner: tracker.Update(keypoints, scores, frame=n, later=True) returns the
same poses, and leaves what only the next set needs (each animal's own 3D,
which the next set is matched against: match_reproj's dropping of views) to
tracker.Finish(), to call once the poses are used; the next Update does it
first if it wasn't called. campy-live's 3D thread logs and publishes each
set's poses, then calls Finish while it waits for the next set.

Dropping views (reproj_threshold, match_reproj): a node whose views disagree
loses them one at a time, each time the one without which its other views fit
best. Which view that is doesn't depend on the threshold, so the views are
dropped once: at 50 px for this set's 3D, then on from there at 20 px for the
animals' own 3D (_Views). With 8 cameras a node whose views never agree is
solved again 6 times over; done once for both thresholds, and only without the
views it still has, the 3D step's slowest sets took about half as long
(December 2026).

Lower level: Camera (Normalize: pixels -> undistorted normalized coordinates,
Project: 3D -> pixels), Triangulate (DLT over views), ReprojectionErrors.

Faster with numba (optional: pip install numba, or campy[fast3d]): a Tracker starts
loading campy/pose3d_numba.py's compiled loops in a thread of its own (StartFast, which
campy-live calls as it starts, while its models load) and uses them for the lens
undistortion and the scoring once they are ready, numpy until then. They give the
same numbers to the last bit, so switching changes nothing but the time. CAMPY_NUMBA=0
in the environment, or Tracker(fast=False), keeps it to numpy.
"""

import ast
import json
import math
import os
import re
import threading
import time
import warnings

import numpy as np
from scipy.optimize import linear_sum_assignment


# ---------------------------------------------------------------- numba (optional)

_FAST = {"state": "idle", "module": None, "seconds": None, "error": None, "thread": None}
_FAST_LOCK = threading.Lock()


def StartFast():
	"""Starts loading numba's compiled loops (campy/pose3d_numba.py) in a thread of its own, once,
	and returns at once: compiling them takes seconds the first time (numba keeps them after),
	so campy-live starts it before it needs them. CAMPY_NUMBA=0 in the environment: not at all."""
	with _FAST_LOCK:
		if _FAST["state"] != "idle":
			return
		if os.environ.get("CAMPY_NUMBA", "").strip() == "0":
			_FAST["state"] = "off"
			return
		_FAST["state"] = "loading"
		_FAST["thread"] = threading.Thread(target=_LoadFast, daemon=True, name="campy pose3d numba")
		_FAST["thread"].start()


def _LoadFast():
	t0 = time.perf_counter()
	try:
		import importlib
		pose3d_numba = importlib.import_module("campy.pose3d_numba")
		pose3d_numba.WarmUp()
	except ImportError as e:
		_FAST.update(state="missing", error=str(e))
		return
	except Exception as e:                       # numba's compiler: fall back to numpy
		_FAST.update(state="failed", error="{}: {}".format(type(e).__name__, e))
		return
	_FAST.update(module=pose3d_numba, seconds=time.perf_counter() - t0, state="ready")


def Fast(wait=False):
	"""numba's compiled loops (the campy.pose3d_numba module) once loaded, else None. wait: start
	loading them if not yet, and wait until they are loaded or have failed."""
	if wait:
		StartFast()
		thread = _FAST["thread"]
		if thread is not None:
			thread.join()
	return _FAST["module"] if _FAST["state"] == "ready" else None


def FastStatus():
	"""How the compiled loops stand: {"state": idle, off (CAMPY_NUMBA=0), loading, ready, missing (no
	numba) or failed, "numba": its version once ready, "seconds": how long loading them took,
	"error": why missing or failed}."""
	m = _FAST["module"]
	return {"state": _FAST["state"], "numba": m.VERSION if m is not None else None,
		"seconds": _FAST["seconds"], "error": _FAST["error"]}


# ---------------------------------------------------------------- cameras

def Rodrigues(r):
	# Rotation matrix from a rotation vector (or a 3x3 matrix, returned as is)
	r = np.asarray(r, float)
	if r.shape == (3, 3):
		return r
	theta = np.linalg.norm(r)
	if theta < 1e-12:
		return np.eye(3)
	k = r / theta
	K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
	return np.eye(3) + math.sin(theta) * K + (1 - math.cos(theta)) * (K @ K)


class Camera:
	"""One calibrated camera: OpenCV pinhole + distortion (k1, k2, p1, p2, k3), world -> camera [R|t]."""

	def __init__(self, name, matrix, dist, rotation, translation, size=None):
		self.name = name
		self.K = np.asarray(matrix, float)
		d = np.zeros(5)
		dist = np.ravel(np.asarray(dist, float))[:5]
		d[:len(dist)] = dist
		self.dist = d
		self.R = Rodrigues(rotation)
		self.t = np.ravel(np.asarray(translation, float))
		self.size = size
		self.Rt = np.hstack([self.R, self.t[:, None]])   # projects to normalized coordinates
		self.center = -self.R.T @ self.t
		self.f = np.array([self.K[0, 0], self.K[1, 1]])
		self.c = np.array([self.K[0, 2], self.K[1, 2]])

	def Normalize(self, xy, iterations=10):
		"""Image pixels (..., 2) -> undistorted normalized coordinates (..., 2), as cv2.undistortPoints.

		The same fixed-point iteration as OpenCV and LUC3D (Camera.undistortPoint)."""
		return _Normalize(np.asarray(xy, float), self.f, self.c, self.dist, iterations)

	def Distort(self, n):
		"""Undistorted normalized coordinates (..., 2) -> image pixels (..., 2)."""
		n = np.asarray(n, float)
		x, y = n[..., 0], n[..., 1]
		k1, k2, p1, p2, k3 = self.dist
		r2 = x * x + y * y
		radial = 1 + r2 * (k1 + r2 * (k2 + r2 * k3))
		xd = x * radial + 2 * p1 * x * y + p2 * (r2 + 2 * x * x)
		yd = y * radial + p1 * (r2 + 2 * y * y) + 2 * p2 * x * y
		return np.stack([xd * self.f[0] + self.c[0], yd * self.f[1] + self.c[1]], -1)

	def ProjectNormalized(self, X):
		"""World points (..., 3) -> normalized coordinates (..., 2)."""
		p = np.asarray(X, float) @ self.R.T + self.t
		return p[..., :2] / p[..., 2:3]

	def Project(self, X):
		"""World points (..., 3) -> image pixels (..., 2), with the lens distortion."""
		return self.Distort(self.ProjectNormalized(X))


def _Normalize(xy, f, c, dist, iterations=10, check_px=0.0):
	# Pixels -> undistorted normalized coordinates. f, c (..., 2) and dist (..., 5)
	# broadcast against xy[..., 0], so one call can do every camera of a set.
	# check_px > 0: points that do not distort back to within check_px of where they
	# were are NaN. With a strong barrel distortion (k1 around -0.35) the lens model
	# folds back near the image corners, where a pixel has no undistorted point.
	xy = np.asarray(xy, float)
	f, c, dist = np.asarray(f, float), np.asarray(c, float), np.asarray(dist, float)
	shape = np.broadcast_shapes(xy.shape[:-1], f.shape[:-1], c.shape[:-1], dist.shape[:-1])
	return _Undistorter(f, c, dist, shape, iterations, check_px)(np.broadcast_to(xy, shape + (2,)))


class _Undistorter:
	# _Normalize for points of one shape: its constants are spread to that shape and
	# flattened once, so a Tracker, whose sets all have the same shape, makes them once.
	# numpy takes about three times as long over a strided or broadcast array as over a
	# flat one, and a little longer with a Python number than with an array; a set's
	# arrays (cameras x animals x nodes) are small enough that numpy's time per operation
	# is most of the work. Each point's arithmetic is the same, in the same order, so its
	# result is too.

	def __init__(self, f, c, dist, shape, iterations=10, check_px=0.0):
		def flat(a):
			return np.array(np.broadcast_to(a, shape), float).ravel()

		self.shape, self.iterations, self.check_px = tuple(shape), int(iterations), float(check_px)
		self.fx, self.fy, self.cx, self.cy = (flat(a) for a in (f[..., 0], f[..., 1], c[..., 0], c[..., 1]))
		self.distorted = bool(np.any(dist))
		self.k1, self.k2, self.p1, self.p2, self.k3 = (flat(dist[..., i]) for i in range(5))
		self.p1x2, self.p2x2 = 2 * self.p1, 2 * self.p2
		self.one, self.two = np.ones(self.fx.size), np.full(self.fx.size, 2.0)

	def __call__(self, xy, fast=None):
		# fast: campy.pose3d_numba (Fast()), to do it in its compiled loop
		if fast is not None:
			out = np.empty((self.fx.size, 2))
			fast.Undistort(np.ascontiguousarray(xy[..., 0], dtype=float).ravel(),
				np.ascontiguousarray(xy[..., 1], dtype=float).ravel(), self.cx, self.cy, self.fx, self.fy,
				self.k1, self.k2, self.p1, self.p2, self.k3, self.p1x2, self.p2x2, self.iterations, self.check_px,
				self.distorted, out)
			return out.reshape(self.shape + (2,))
		x0 = (xy[..., 0].ravel() - self.cx) / self.fx
		y0 = (xy[..., 1].ravel() - self.cy) / self.fy
		x, y = x0, y0
		if self.distorted:
			k1, k2, p1, p2, k3, p1x2, p2x2 = self.k1, self.k2, self.p1, self.p2, self.k3, self.p1x2, self.p2x2
			one, two = self.one, self.two
			for _ in range(self.iterations):
				r2 = x * x + y * y
				radial = one + r2 * (k1 + r2 * (k2 + r2 * k3))
				x, y = ((x0 - p1x2 * x * y - p2 * (r2 + two * x * x)) / radial,
					(y0 - p1 * (r2 + two * y * y) - p2x2 * x * y) / radial)
			if self.check_px > 0:
				r2 = x * x + y * y
				radial = one + r2 * (k1 + r2 * (k2 + r2 * k3))
				ex = (x * radial + p1x2 * x * y + p2 * (r2 + two * x * x) - x0) * self.fx
				ey = (y * radial + p1 * (r2 + two * y * y) + p2x2 * x * y - y0) * self.fy
				with np.errstate(invalid="ignore"):
					off = ex * ex + ey * ey > self.check_px * self.check_px
				x = np.where(off, np.nan, x)
				y = np.where(off, np.nan, y)
		return np.stack([x, y], -1).reshape(self.shape + (2,))


def _ReadToml(path):
	# calibration.toml as written by anipose / sleap-anipose. tomllib is Python 3.11+;
	# before that, a reader for that file's subset of TOML: [sections] and key = value
	# lines whose values are numbers, strings, booleans and (nested) arrays.
	try:
		import tomllib
		with open(path, "rb") as f:
			return tomllib.load(f)
	except ImportError:
		pass
	out, section = {}, None
	with open(path, encoding="utf-8") as f:
		for line in f:
			line = line.strip()
			if not line or line.startswith("#"):
				continue
			m = re.fullmatch(r"\[([^\]]+)\]", line)
			if m:
				section = out.setdefault(m.group(1).strip(), {})
				continue
			key, _, value = line.partition("=")
			value = re.sub(r"\btrue\b", "True", re.sub(r"\bfalse\b", "False", value.strip()))
			(section if section is not None else out)[key.strip().strip('"')] = ast.literal_eval(value)
	return out


def LoadCalibration(path, names=None):
	"""Cameras of an anipose calibration.toml, in file order or in the order of `names`."""
	toml = _ReadToml(path)
	cams = {}
	for key in sorted((k for k in toml if k.startswith("cam_")), key=lambda k: int(k[4:]) if k[4:].isdigit() else k):
		c = toml[key]
		cams[c.get("name", key)] = Camera(c.get("name", key), c["matrix"], c.get("distortions", [0] * 5),
			c["rotation"], c["translation"], c.get("size"))
	if names is None:
		return list(cams.values())
	missing = [n for n in names if n not in cams]
	if missing:
		raise KeyError("not in {}: {} (it has {})".format(path, ", ".join(missing), ", ".join(cams)))
	return [cams[n] for n in names]


# ---------------------------------------------------------------- triangulation

class _Frame:
	# LUC3D's DLT frame (triangulation-core.js dltNormalizingFrame): centred on the
	# cameras' centroid, scaled by their mean distance from it. Solving there keeps
	# the algebraic DLT well conditioned and independent of where the world origin is.
	def __init__(self, cameras):
		centres = np.array([c.center for c in cameras])
		self.c = centres.mean(0)
		s = np.linalg.norm(centres - self.c, axis=1).mean()
		self.s = s if np.isfinite(s) and s > 1e-9 else 1.0
		# P' = P diag(s, s, s, 1) with the translation folded in: P'[X'; 1] = P[sX' + c; 1]
		self.P = np.array([np.hstack([c.Rt[:, :3] * self.s, (c.Rt[:, :3] @ self.c + c.Rt[:, 3])[:, None]])
			for c in cameras])
		self.cameras = list(cameras)
		self._stacked = None

	def Stacked(self):
		# The cameras' R^T (V, 3, 3), t (V, 3) and focal lengths (V, 2), each stacked once
		if self._stacked is None:
			# R^T as a transposed view of R, as Camera.ProjectNormalized's R.T: the same
			# layout, so numpy (BLAS) multiplies by it the same way, to the last bit
			self._stacked = (np.array([c.R for c in self.cameras]).transpose(0, 2, 1), np.array([c.t for c in self.cameras]),
				np.array([c.f for c in self.cameras]))
		return self._stacked


def Triangulate(xy, cameras, weights=None, frame=None):
	"""DLT of each point from its views.

	xy       (views, ..., 2) undistorted normalized coordinates (Camera.Normalize), NaN = not seen
	cameras  the views' Cameras
	weights  (views, ...) or None: each view's rows are scaled by its weight (0 = not used)
	Returns (..., 3) world points, NaN where fewer than 2 views."""
	xy = np.asarray(xy, float)
	V = xy.shape[0]
	shape = xy.shape[1:-1]
	xy = xy.reshape(V, -1, 2)
	w = np.ones(xy.shape[:2]) if weights is None else np.asarray(weights, float).reshape(V, -1).copy()
	ok = np.isfinite(xy).all(-1) & (w > 0)
	w[~ok] = 0.0
	x = np.where(ok, xy[..., 0], 0.0)
	y = np.where(ok, xy[..., 1], 0.0)
	fr = frame if frame is not None else _Frame(cameras)
	P = fr.P                                                       # (V, 3, 4)
	# Rows a = x P2 - P0 and b = y P2 - P1, per view and point: (V, M, 4)
	a = (x[..., None] * P[:, None, 2] - P[:, None, 0]) * w[..., None]
	b = (y[..., None] * P[:, None, 2] - P[:, None, 1]) * w[..., None]
	M = np.einsum("vmi,vmj->mij", a, a) + np.einsum("vmi,vmj->mij", b, b)
	_, vec = np.linalg.eigh(M)
	h = vec[..., 0]                                                # smallest eigenvalue's vector
	with np.errstate(divide="ignore", invalid="ignore"):
		X = h[:, :3] / h[:, 3:4] * fr.s + fr.c
	bad = (ok.sum(0) < 2) | (np.abs(h[:, 3]) < 1e-10)
	X[bad] = np.nan
	return X.reshape(shape + (3,))


def ReprojectionErrors(X, xy, cameras, frame=None):
	"""Per view, distance (undistorted pixels) between X (..., 3) projected and xy (views, ..., 2) normalized.

	frame: the cameras' _Frame, if made already. Every view is done at once when X and xy[v]
	have as many axes (numpy's time per operation is most of the work at a set's sizes); each
	number is the same as one view at a time would give."""
	X, xy = np.asarray(X, float), np.asarray(xy, float)
	V = len(cameras)
	if X.ndim < 2 or X.ndim - 1 != xy.ndim - 2:
		out = np.empty(xy.shape[:-1])
		for v, cam in enumerate(cameras):
			d = (cam.ProjectNormalized(X) - xy[v]) * cam.f
			out[v] = np.sqrt((d * d).sum(-1))
		return out
	RT, t, f = (frame if frame is not None else _Frame(cameras)).Stacked()
	lead = (V,) + (1,) * (X.ndim - 2)
	p = np.matmul(X[None], RT[(slice(None),) + (None,) * (X.ndim - 2)]) + t.reshape(lead + (1, 3))   # (V, ..., 3): X @ R.T + t
	d = (p[..., :2] / p[..., 2:3] - xy) * f.reshape(lead + (1, 2))
	return np.broadcast_to(np.sqrt((d * d).sum(-1)), xy.shape[:-1]).copy()


def TriangulateChecked(xy, cameras, weights=None, reproj_threshold=None, frame=None, X=None):
	"""Triangulate, then drop views whose reprojection error is over reproj_threshold px.

	While a node is over the threshold and has more than 2 views, it loses the view
	without which its other views fit best; a 2-view node still over it is dropped (NaN). X: Triangulate's result,
	if already known.
	Returns (X (..., 3), reprojection errors (views, ...; NaN = view not used), views used (...))."""
	return TriangulateCheckedAt(xy, cameras, [reproj_threshold], weights, frame, X)[0]


def TriangulateCheckedAt(xy, cameras, thresholds, weights=None, frame=None, X=None, columns=None):
	"""
	TriangulateChecked at several thresholds at once: [(X, err, used) for each threshold], each as
	TriangulateChecked(xy, cameras, weights, threshold, frame, X) gives it. columns: for each
	threshold, how many of xy's first axis after the views (xy[:, :n]) it is wanted for (None:
	all); its result has only those. The views are dropped once, from the highest threshold down
	(_Views).
	"""
	views = _Views(xy, cameras, weights, frame, X)
	columns = [None] * len(thresholds) if columns is None else list(columns)
	out = [None] * len(thresholds)
	for i, t in enumerate(thresholds):
		if not t:
			out[i] = views.Result(0, columns[i])                         # before any view is dropped
	for i in sorted((i for i, t in enumerate(thresholds) if t), key=lambda i: -float(thresholds[i])):
		views.Drop(thresholds[i], columns[i])
		out[i] = views.Result(thresholds[i], columns[i])
	return out


class _Views:
	"""
	TriangulateChecked's dropping of views, threshold by threshold. A node over a threshold loses
	views one at a time, each time the one without which its other views fit best, and which view
	that is doesn't depend on the threshold: a lower threshold only goes on longer. So after Drop at
	one threshold, Drop at a lower one goes on from there, and gives what dropping at the lower one
	from the start gives. The 3D step drops at 50 px for this set's poses, then at 20 px for what
	the next set is matched against: once, where it was twice from the start (with 8 cameras a node
	whose views never agree is solved again 6 times over), and the 20 px part after the poses are
	out (Tracker.Finish). Each time only the views a node still has are left out in turn: leaving
	out one it doesn't have solves what it had already.

	xy (views, ..., 2) normalized; the first axis after the views is the one columns count.
	"""

	def __init__(self, xy, cameras, weights=None, frame=None, X=None):
		xy = np.asarray(xy, float)
		self.V = xy.shape[0]
		self.shape = xy.shape[1:-1]
		self.cameras = cameras
		self.flat = xy.reshape(self.V, -1, 2)
		M = self.flat.shape[1]
		self.w = np.ones((self.V, M)) if weights is None else \
			np.array(np.broadcast_to(weights, xy.shape[:-1]), float).reshape(self.V, M)
		self.w[~np.isfinite(self.flat).all(-1)] = 0.0
		self.frame = frame if frame is not None else _Frame(cameras)
		self.X = Triangulate(self.flat, cameras, self.w, self.frame) if X is None else np.array(X, float).reshape(M, 3)
		self.err = ReprojectionErrors(self.X, self.flat, cameras, self.frame)
		self.err[self.w <= 0] = np.nan
		self.per = int(np.prod(self.shape[1:], dtype=int)) if len(self.shape) else 1   # flat entries per column
		self.lowest = np.inf                                                    # the lowest threshold dropped at

	def Columns(self, n):
		# The flat entries of the first n columns (None: all)
		if n is None or not len(self.shape):
			return slice(None)
		return slice(0, min(int(n), self.shape[0]) * self.per)

	def Drop(self, threshold, n=None):
		"""Drop views of the nodes of the first n columns until each is within threshold px or down to 2 views."""
		threshold = float(threshold)
		if threshold > self.lowest:
			raise ValueError("views were dropped at {:g} px already: a higher threshold can't come after".format(self.lowest))
		self.lowest = threshold
		cols = self.Columns(n)
		w, err, X, flat, V, frame = self.w, self.err, self.X, self.flat, self.V, self.frame
		mask = np.zeros(X.shape[0], bool)
		mask[cols] = True
		for _ in range(V - 2):                     # a node has at most V - 2 views to lose
			over = (np.where(np.isfinite(err), err, -1.0).max(0) > threshold) & ((w > 0).sum(0) > 2) & mask
			if not over.any():
				return
			# Leave one view out at a time and keep the solve that fits its other views
			# best: the DLT spreads one bad view's error over the others, so the view
			# with the largest error is not always the bad one.
			idx = np.nonzero(over)[0]
			wx, xx = w[:, idx], flat[:, idx]                                     # (V, k), (V, k, 2)
			left, node = np.nonzero(wx > 0)                                      # the trials: a view it has, left out
			trial = wx[:, node]                                                  # (V, P)
			trial[left, np.arange(len(left))] = 0.0
			xt = xx[:, node]                                                     # (V, P, 2)
			Xt = Triangulate(xt, self.cameras, trial, frame)                     # (P, 3)
			et_all = ReprojectionErrors(Xt, xt, self.cameras, frame)             # (V, P)
			et = np.full(wx.shape, np.inf)                                       # only views it has
			et[left, node] = np.where(trial > 0, et_all, -1.0).max(0)
			best = et.argmin(0)
			at = np.empty(wx.shape, int)
			at[left, node] = np.arange(len(left))
			pick = at[best, np.arange(len(idx))]
			w[best, idx] = 0.0
			X[idx] = Xt[pick]
			e = et_all[:, pick]
			e[w[:, idx] <= 0] = np.nan
			err[:, idx] = e

	def Result(self, threshold, n=None):
		"""(X, err, used) of the first n columns as they stand, nodes still over threshold dropped (0: none)."""
		cols = self.Columns(n)
		X, err, w = self.X[cols].copy(), self.err[:, cols].copy(), self.w[:, cols].copy()
		if threshold:
			bad = np.where(np.isfinite(err), err, -1.0).max(0) > float(threshold)
			X[bad] = np.nan
			err[:, bad] = np.nan
			w[:, bad] = 0.0
		sub = self.shape if n is None or not len(self.shape) else (min(int(n), self.shape[0]),) + self.shape[1:]
		return X.reshape(sub + (3,)), err.reshape((self.V,) + sub), (w > 0).sum(0).reshape(sub)


# ---------------------------------------------------------------- the cage

CAGE_KIND, CAGE_VERSION = "campy cage", 2   # version 2: points, planes and cameras (docs/cage-file.md)
CAGE_HEIGHT = 200.0     # mm above the floor, unless said
CAGE_MARGIN = 30.0      # mm: how far past the walls, floor and top a point still counts as in
CAGE_CHECK_PX = 10.0    # a cage whose corners land this much further from its clicks than when it was drawn is refused
CAGE_REBASE_MM, CAGE_REBASE_DEG = 1.0, 0.1   # how close cameras must stay to the cage's to move it with them
CAGE_ROLES = ("floor", "wall", "lid", "other")   # a plane's role in the cage file


def CagePath(calibration):
	"""Where a calibration's cage is kept: beside it, calibration4.toml -> calibration4.cage.json."""
	return os.path.splitext(calibration)[0] + ".cage.json"


def CageMade(made, grid="made from the box's grid"):
	"""How a cage file was made, in words, from its "made": campy-cage's "grid", LUC3D's "luc3d", else by hand."""
	return grid if made == "grid" else "made in LUC3D" if made == "luc3d" else "drawn by hand"


def RotationVector(R):
	"""A rotation matrix's rotation vector (Rodrigues), as anipose stores a camera's: Rodrigues' inverse."""
	R = np.asarray(R, float)
	theta = math.acos(min(1.0, max(-1.0, (np.trace(R) - 1) / 2)))
	if theta < 1e-12:
		return np.zeros(3)
	if math.pi - theta < 1e-4:
		# Near half a turn the antisymmetric part vanishes: the axis from (R + I) / 2 = k kᵀ
		M = (R + np.eye(3)) / 2
		i = int(np.argmax(np.diag(M)))
		k = M[:, i] / math.sqrt(max(M[i, i], 1e-300))
		return k / np.linalg.norm(k) * theta
	w = np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]]) / (2 * math.sin(theta))
	return w * theta


def CameraPoses(cameras):
	"""Cameras' poses as the cage file keeps them: [{name, rotation (Rodrigues), translation}], world -> camera."""
	return [{"name": cam.name, "rotation": [round(float(v), 9) for v in RotationVector(cam.R)],
		"translation": [round(float(v), 6) for v in cam.t]} for cam in cameras]


def RigidMove(stored, now):
	"""
	How the world moved between the cameras a cage was measured against and
	the same cameras now (LUC3D's Set as New Calibration moves them all
	together): stored [{name, rotation, translation}] (world -> camera), now
	{name: (R, t)}. Returns (R, t), with X_now = R X_then + t, from the first
	camera both have, once every camera both have agrees: its centre within
	CAGE_REBASE_MM of where the move puts it and its rotation within
	CAGE_REBASE_DEG. Otherwise the reason (a str): fewer than 2 cameras in
	both, or one that doesn't agree (a calibration made again, a camera
	moved, a change of units). campy-label-pack's CageNow and LUC3D's
	cageFromProvenance follow the same rule.
	"""
	both = [c for c in stored if c.get("name") in now]
	if len(both) < 2:
		return "fewer than 2 of its cameras are in this calibration"
	was = [(Rodrigues(c["rotation"]), np.asarray(c["translation"], float).reshape(3)) for c in both]
	are = [(Rodrigues(now[c["name"]][0]), np.asarray(now[c["name"]][1], float).reshape(3)) for c in both]
	(R0, t0), (R1, t1) = was[0], are[0]
	R, t = R1.T @ R0, R1.T @ (t0 - t1)
	for c, (Rc, tc), (Rn, tn) in zip(both, was, are):
		off = float(np.linalg.norm(R @ (-Rc.T @ tc) + t - (-Rn.T @ tn)))
		if off > CAGE_REBASE_MM:
			return "{} is {:.1f} mm from where its cameras put it".format(c["name"], off)
		turn = math.degrees(math.acos(min(1.0, max(-1.0, (np.trace((Rc @ R.T).T @ Rn) - 1) / 2))))
		if turn > CAGE_REBASE_DEG:
			return "{} is turned {:.2f}° from where its cameras put it".format(c["name"], turn)
	return R, t


def _Hull(uv):
	# The convex hull's vertices of 2D points (n, 2), in order around it (counter-clockwise): Andrew's monotone chain
	order = sorted(range(len(uv)), key=lambda k: (uv[k][0], uv[k][1]))
	def half(seq):
		h = []
		for k in seq:
			while len(h) >= 2:
				a, b = uv[h[-1]] - uv[h[-2]], uv[k] - uv[h[-2]]
				if a[0] * b[1] - a[1] * b[0] > 1e-9:
					break
				h.pop()
			h.append(k)
		return h
	return half(order)[:-1] + half(order[::-1])[:-1]


def _FloorPlane(planes):
	# The cage's floor among planes: the one whose role is "floor", else the one named floor or ground
	for test in (lambda p: p.get("role") == "floor", lambda p: str(p.get("name", "")).strip().lower() in ("floor", "ground")):
		found = [p for p in planes if test(p)]
		if found:
			return found[0]
	raise ValueError("no floor: no plane has the role \"floor\" or is named floor or ground")


def _Xyz(X):
	return [round(float(v), 3) for v in X]


class Cage:
	"""
	The cage, in the calibration's world: a floor polygon (its corners, in
	order around it), the up direction, and how high it goes. A point is in
	it when it is over the polygon, between the floor and the top, each
	widened by margin (mm). Outside(X) says which points are not.

	Made in campy-live-view from the floor's corners clicked in 2 or more
	cameras (FromClicks), by campy-cage from the box's grid, or from named
	points and planes (FromArena: LUC3D's Define Planes); kept as JSON beside
	the calibration (Save, Load), the file campy and LUC3D both read and write
	(docs/cage-file.md). Beside the box it keeps the same cage as named points
	and planes (points, planes: Arena), and the cameras it was measured
	against (cameras), so a reader whose cameras were moved rigidly moves the
	cage with them (Rebased).
	"""

	def __init__(self, corners, up, height=CAGE_HEIGHT, margin=CAGE_MARGIN, clicks=None, reproj_px=None,
			points=None, planes=None, cameras=None):
		corners = np.asarray(corners, float)
		if corners.ndim != 2 or corners.shape[1] != 3 or len(corners) < 3 or not np.isfinite(corners).all():
			raise ValueError("a cage needs 3 or more corners, each x, y, z")
		self.up = np.asarray(up, float) / np.linalg.norm(up)
		self.height, self.margin = float(height), float(margin)
		self.clicks = clicks or {}  # {camera name: [[x, y] or None per corner]}, pixels as clicked
		self.reproj_px = reproj_px  # the corners' worst reprojection error when they were clicked
		self.points = points or None   # [{id, name, xyz, clicks}]: the cage as named points (None: made from the corners)
		self.planes = planes or None   # [{id, name, role, points: [ids]}]: its floor and walls by those points
		self.cameras = cameras or None # [{name, rotation, translation}]: the cameras it was measured against
		self.origin = corners.mean(0)
		self.origin = self.origin - ((corners - self.origin) @ self.up).mean() * self.up   # on the floor's plane
		# The floor's own directions, e1 along its first side
		side = corners[1] - corners[0]
		e1 = side - (side @ self.up) * self.up
		e1 /= np.linalg.norm(e1)
		self.basis = np.stack([e1, np.cross(self.up, e1)])                                  # (2, 3)
		self.corners = corners - np.outer((corners - self.origin) @ self.up, self.up)       # flat on the floor
		self.polygon = (self.corners - self.origin) @ self.basis.T                          # (K, 2)
		a = self.polygon
		b = np.roll(a, -1, 0)
		self._a, self._ab = a, b - a
		self._ab2 = np.maximum((self._ab ** 2).sum(-1), 1e-12)
		self._frame = np.vstack([self.basis, self.up])                                      # world -> (e1, e2, up)
		# A convex floor (a box's, as cages are): in it within margin where no side's outward distance is over
		# margin (at a corner, a square's corner rather than a round one), one product for every point
		turn = self._ab[:, 0] * np.roll(self._ab, -1, 0)[:, 1] - self._ab[:, 1] * np.roll(self._ab, -1, 0)[:, 0]
		self.convex = bool((turn > 0).all() or (turn < 0).all())
		if self.convex:
			normal = np.stack([self._ab[:, 1], -self._ab[:, 0]], -1) * (1 if turn[0] > 0 else -1)
			normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
			self._sides = np.hstack([normal, np.zeros((len(a), 1))])                          # (K, 3) in _frame's axes
			self._offsets = (normal * a).sum(-1)

	@classmethod
	def FromClicks(cls, clicks, cameras, height=CAGE_HEIGHT, margin=CAGE_MARGIN):
		"""
		The cage whose floor corners were clicked in each camera: clicks
		{camera index: [(x, y) pixels, or None where it does not see that
		corner], ...}, the same corners in the same order in each. Each
		corner needs 2 cameras. Up: the side of the floor the cameras are on.
		Returns (cage, each corner's worst reprojection error, px).
		"""
		n = max((len(v) for v in clicks.values()), default=0)
		xy = np.full((len(cameras), n, 2), np.nan)
		for c, points in clicks.items():
			for k, p in enumerate(points):
				if p is not None:
					xy[c, k] = p
		views = np.isfinite(xy).all(-1).sum(0)
		if n < 3 or (views < 2).any():
			raise ValueError("each of 3 or more corners needs 2 cameras: corners {} have fewer".format(
				", ".join(str(k + 1) for k in np.nonzero(views < 2)[0])) if n >= 3 else "click 3 or more corners")
		norm = np.stack([cam.Normalize(xy[c]) for c, cam in enumerate(cameras)])
		X = Triangulate(norm, cameras)
		err = np.nanmax(ReprojectionErrors(X, norm, cameras), 0)
		centres = np.array([cam.center for cam in cameras])
		_, _, vt = np.linalg.svd(X - X.mean(0))
		up = vt[2] * (1 if (centres.mean(0) - X.mean(0)) @ vt[2] >= 0 else -1)
		named = {cameras[c].name: [None if p is None else [float(p[0]), float(p[1])] for p in points]
			for c, points in clicks.items() if any(p is not None for p in points)}
		return cls(X, up, height, margin, named, float(err.max()), cameras=CameraPoses(cameras)), err

	@classmethod
	def FromArena(cls, points, planes, cameras=None, height=None, margin=CAGE_MARGIN):
		"""
		The cage from named points and planes (a cage file's "points" and
		"planes", or LUC3D's Define Planes nodes and planes): points [{id,
		name, xyz, clicks: {camera: [x, y]}}], planes [{id, name, role,
		points: [ids]}], cameras [{name, rotation, translation}] (the world
		the points are in). docs/cage-file.md, "From points and planes":
		- the floor: the plane whose role is "floor", else the one named
		  floor or ground;
		- the corners: its points on its outline, in order around it (a
		  point inside it, such as LUC3D's "origin", is left out);
		- up: the side of the floor the cameras are on, else the side the
		  walls' other points are on;
		- the height: the median of how far above the floor the other
		  points of the walls (the planes with 2 or more of its corners)
		  are, else height, else CAGE_HEIGHT;
		- the clicks: the corners'.
		The points and planes are kept as they are.
		"""
		byid = {p["id"]: p for p in points if p.get("xyz") is not None}
		floor = _FloorPlane(planes)
		ids = [i for i in floor["points"] if i in byid]
		if len(ids) < 3:
			raise ValueError("the floor ({}) needs 3 or more points with a 3D position".format(floor.get("name")))
		P = np.array([byid[i]["xyz"] for i in ids], float)
		c = P.mean(0)
		_, _, vt = np.linalg.svd(P - c)
		normal = vt[2]
		ring = _Hull(np.stack([(P - c) @ vt[0], (P - c) @ vt[1]], 1))
		if len(ring) < 3:
			raise ValueError("the floor ({})'s points are in a line".format(floor.get("name")))
		corners = [ids[k] for k in ring]
		walls = [p for p in planes if p is not floor and len(set(p.get("points") or ()) & set(corners)) >= 2]
		others = np.array([byid[i]["xyz"] for p in walls for i in p["points"] if i in byid and i not in floor["points"]],
			float).reshape(-1, 3)
		if cameras:
			side = (np.mean([-Rodrigues(cam["rotation"]).T @ np.asarray(cam["translation"], float) for cam in cameras],
				0) - c) @ normal
		elif len(others):
			side = float(np.median((others - c) @ normal))
		else:
			raise ValueError("which way is up: the cage has neither cameras nor walls")
		up = normal if side >= 0 else -normal
		above = (others - c) @ up
		above = above[above > 1.0]
		h = float(np.median(above)) if len(above) else float(height or CAGE_HEIGHT)
		cams = sorted({cam for i in corners for cam in (byid[i].get("clicks") or {})})
		clicks = {cam: [[float(v) for v in byid[i]["clicks"][cam][:2]] if cam in (byid[i].get("clicks") or {}) else None
			for i in corners] for cam in cams}
		return cls(P[ring], up, h, margin, clicks, None, list(points), list(planes), cameras)

	def Arena(self):
		"""
		The cage as named points and planes (the cage file's "points" and
		"planes"): as kept, or made from the box: "floor k" at corner k (with
		its clicks) and "top k" above it, the floor and a wall per floor edge.
		"""
		if self.points and self.planes:
			return self.points, self.planes
		k = len(self.corners)
		top = self.corners + self.height * self.up
		points = []
		for i in range(k):
			p = {"id": i + 1, "name": "floor {}".format(i + 1), "xyz": _Xyz(self.corners[i])}
			seen = {cam: [float(v) for v in xy[i]] for cam, xy in self.clicks.items() if i < len(xy) and xy[i] is not None}
			if seen:
				p["clicks"] = seen
			points.append(p)
		points += [{"id": k + i + 1, "name": "top {}".format(i + 1), "xyz": _Xyz(top[i])} for i in range(k)]
		planes = [{"id": 1, "name": "floor", "role": "floor", "points": list(range(1, k + 1))}]
		planes += [{"id": i + 2, "name": "wall {}".format(i + 1), "role": "wall",
			"points": [i + 1, (i + 1) % k + 1, k + (i + 1) % k + 1, k + i + 1]} for i in range(k)]
		return points, planes

	def Moved(self, R, t):
		"""The same cage with the world moved, X -> R X + t (its clicks, pixels, unchanged)."""
		R, t = np.asarray(R, float), np.asarray(t, float)
		move = lambda X: np.asarray(X, float) @ R.T + t
		points = [dict(p, xyz=_Xyz(move(p["xyz"]))) if p.get("xyz") is not None else dict(p) for p in self.points] \
			if self.points else None
		cameras = None
		if self.cameras:
			cameras = []
			for c in self.cameras:
				Rc, tc = Rodrigues(c["rotation"]), np.asarray(c["translation"], float)
				# The camera unmoved in the moved world: R_c' = R_c Rᵀ, t_c' = t_c - R_c' t
				Rn = Rc @ R.T
				cameras.append(dict(c, rotation=[round(float(v), 9) for v in RotationVector(Rn)],
					translation=[round(float(v), 6) for v in tc - Rn @ t]))
		return Cage(move(self.corners), R @ self.up, self.height, self.margin, self.clicks, self.reproj_px, points,
			self.planes, cameras)

	def Rebased(self, cameras):
		"""
		The cage in the world of these cameras (Camera objects): when it was
		measured against cameras (self.cameras) and these are the same ones
		moved rigidly (RigidMove), the cage moved with them; else itself, as
		it is (its clicks say whether it fits: Check). Returns (cage, moved:
		True when it was moved).
		"""
		if not self.cameras:
			return self, False
		move = RigidMove(self.cameras, {cam.name: (cam.R, cam.t) for cam in cameras})
		if isinstance(move, str):
			return self, False
		R, t = move
		# Not moved, to within the poses' rounding in the file (rotations to 1e-9, translations to 1e-6 mm)
		if np.linalg.norm(RotationVector(R)) < 1e-6 and np.linalg.norm(t) < 1e-3:
			return self, False
		return self.Moved(R, t), True

	def For(self, cameras):
		"""
		This cage for these cameras, as campy-live, campy-live-view,
		campy-label-pack and campy-session use it: moved with them when they
		are its own cameras moved rigidly (Rebased), then checked by its
		clicks (Check). Returns (cage, None, moved) or (None, why not, False).
		"""
		cage, moved = self.Rebased(cameras)
		refused = cage.Check(cameras)
		return (None, refused, False) if refused else (cage, None, moved)

	@classmethod
	def LoadFor(cls, path, cameras):
		"""Load(path).For(cameras), with a file that can't be read refused (its reason) as one drawn elsewhere is."""
		try:
			return cls.Load(path).For(cameras)
		except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
			return None, str(e), False

	def Renamed(self, names):
		"""The same cage with its cameras renamed, names {old: new} (others kept): its clicks, points' and cameras'."""
		re = lambda d: {names.get(k, k): v for k, v in d.items()}
		points = [dict(p, clicks=re(p["clicks"])) if p.get("clicks") else dict(p) for p in self.points] \
			if self.points else None
		cameras = [dict(c, name=names.get(c["name"], c["name"])) for c in self.cameras] if self.cameras else None
		return Cage(self.corners, self.up, self.height, self.margin, re(self.clicks), self.reproj_px, points,
			self.planes, cameras)

	def Outside(self, X):
		"""Which of the points X (..., 3) are outside (False where a point is NaN: not judged)."""
		X = np.asarray(X, float)
		q = (X - self.origin) @ self._frame.T                                # (..., 3): along the floor, up
		h = q[..., 2]
		if self.convex:
			with np.errstate(invalid="ignore"):
				inside = ((q @ self._sides.T - self._offsets).max(-1) <= self.margin) & \
					(h >= -self.margin) & (h <= self.height + self.margin)
			return ~inside & np.isfinite(X).all(-1)
		p = q[..., :2]
		# Over the polygon (crossings), or within margin of one of its sides
		a, ab = self._a, self._ab
		px, py = p[..., None, 0], p[..., None, 1]
		with np.errstate(invalid="ignore"):
			crosses = ((a[:, 1] > py) != (a[:, 1] + ab[:, 1] > py)) & \
				(px < a[:, 0] + (py - a[:, 1]) * ab[:, 0] / np.where(ab[:, 1] == 0, 1e-12, ab[:, 1]))
			over = crosses.sum(-1) % 2 == 1
			t = np.clip(((px - a[:, 0]) * ab[:, 0] + (py - a[:, 1]) * ab[:, 1]) / self._ab2, 0, 1)
			near = (np.hypot(px - a[:, 0] - t * ab[:, 0], py - a[:, 1] - t * ab[:, 1]) <= self.margin).any(-1)
			inside = (over | near) & (h >= -self.margin) & (h <= self.height + self.margin)
		return ~inside & np.isfinite(X).all(-1)

	def Edges(self):
		"""The cage's edges, (E, 2, 3): the floor's, the top's and the uprights."""
		top = self.corners + self.height * self.up
		k = len(self.corners)
		ring = [(i, (i + 1) % k) for i in range(k)]
		return np.array([(self.corners[i], self.corners[j]) for i, j in ring] +
			[(top[i], top[j]) for i, j in ring] + [(self.corners[i], top[i]) for i in range(k)])

	def ClickError(self, cameras):
		"""How far (px) its corners, projected into these cameras, land from their clicks there, at worst (0: none)."""
		worst = 0.0
		for cam in cameras:
			points = self.clicks.get(cam.name)
			if not points:
				continue
			for k, p in enumerate(points[:len(self.corners)]):
				if p is not None:
					worst = max(worst, float(np.linalg.norm(cam.Project(self.corners[k]) - p)))
		return worst

	def Check(self, cameras):
		"""
		None if the cage fits these cameras, else why not: its corners,
		projected into each camera it was clicked in, land where they were
		clicked (within CAGE_CHECK_PX of how well they did then). A cage
		drawn on another calibration does not.
		"""
		worst = self.ClickError(cameras)
		if worst > (self.reproj_px or 0.0) + CAGE_CHECK_PX:
			return "its corners land {:.0f} px from where they were clicked: drawn on another calibration".format(worst)
		return None

	def ToJson(self, **more):
		"""The cage file's content (docs/cage-file.md): the box, the same cage as points and planes, its cameras."""
		points, planes = self.Arena()
		d = dict(kind=CAGE_KIND, version=CAGE_VERSION, units="the calibration's (mm)",
			corners=np.round(self.corners, 3).tolist(), up=np.round(self.up, 6).tolist(), height=self.height,
			margin=self.margin, clicks=self.clicks, reproj_px=self.reproj_px, points=points, planes=planes)
		if self.cameras:
			d["cameras"] = self.cameras
		d.update(more)
		return d

	def Save(self, path, **more):
		# Written whole, then put in place: campy-live never reads half of it
		from campy import strictjson
		text = strictjson.dumps(self.ToJson(**more), indent=1)
		temporary = "{}.{}.tmp".format(path, os.getpid())
		with open(temporary, "w", encoding="utf-8") as f:
			f.write(text + "\n")
		os.replace(temporary, path)
		return text

	@classmethod
	def Load(cls, path):
		with open(path, encoding="utf-8") as f:
			d = json.load(f)
		return cls.FromJson(d, path)

	@classmethod
	def FromJson(cls, d, where="it"):
		"""
		The cage of a cage file's content, version 1 or 2 (docs/cage-file.md):
		its box (corners, up, height) when it has one, else made from its
		points and planes (FromArena). Keys it doesn't know are left alone.
		"""
		if not isinstance(d, dict) or d.get("kind") != CAGE_KIND:
			raise ValueError("{} is not a campy cage".format(where))
		points, planes, cameras = d.get("points") or None, d.get("planes") or None, d.get("cameras") or None
		if d.get("corners") is None:
			if not (points and planes):
				raise ValueError("{} has neither corners nor points and planes".format(where))
			return cls.FromArena(points, planes, cameras, d.get("height"), d.get("margin", CAGE_MARGIN))
		return cls(d["corners"], d["up"], d.get("height", CAGE_HEIGHT), d.get("margin", CAGE_MARGIN),
			d.get("clicks"), d.get("reproj_px"), points, planes, cameras)

	def __repr__(self):
		return "Cage({} corners, {:g} mm high, margin {:g} mm)".format(len(self.corners), self.height, self.margin)


def AnimalCentres(points3d):
	# Each animal's middle, (..., 3): the median of its nodes, each axis (NaN without any). As
	# np.nanmedian, in a tenth of its time: NaN sorts last
	P = np.asarray(points3d, float)
	s = np.sort(P, axis=-2)
	n = np.isfinite(P).sum(-2, keepdims=True)                          # (..., 1, 3)
	lo = np.take_along_axis(s, np.maximum(n - 1, 0) // 2, -2)
	hi = np.take_along_axis(s, n // 2, -2) if P.shape[-2] else lo
	return np.where(n > 0, (lo + np.where(n % 2, lo, hi)) / 2, np.nan)[..., 0, :]


# ---------------------------------------------------------------- tracking

class Poses:
	"""One set's result: see the module docstring."""

	def __init__(self, frame, points3d, members, n_views, reproj_px, outside=None):
		self.frame = frame
		self.points3d = points3d
		self.members = members
		self.n_views = n_views
		self.reproj_px = reproj_px
		self.outside = np.zeros(len(n_views), bool) if outside is None else outside

	def __repr__(self):
		return "Poses(frame={}, animals with 3D: {})".format(self.frame, int((self.n_views >= 2).sum()))


class Tracker:
	"""LUC3D's cross-view tracker, one synchronized set at a time (see the module docstring).

	cameras             Cameras (LoadCalibration), in the order of the keypoints' first axis
	n_animals           how many animals: targets are never more, and identities are 0 .. n_animals-1
	corr2d, corr3d      weights of the 2D and 3D terms of the matching score (LUC3D: 1, 6)
	velocity_threshold  normalizer of the 2D term, normalized image units (LUC3D: 10)
	distance_threshold  normalizer of the 3D term, world units (mm) (LUC3D: 25)
	time_penalty        2D term decay per frame since the target was seen (LUC3D: 0.1)
	stale               frames after which a camera's detection is dropped from its target (LUC3D: 20;
	                    60 here: see the module docstring)
	node_weights        per node weight in the matching score, or None (all 1); 0 leaves a node out
	min_nodes           a detection needs this many nodes to be matched (LUC3D: 0, any)
	min_score           nodes scored below this are treated as missing (0: none)
	weighted            weight each view's DLT rows by its node score (scores needed)
	reproj_threshold    px: in this set's 3D, a node over it loses its worst view (down to 2), then is dropped
	                    (0: off, as LUC3D; 50 here)
	birth_threshold     px: new targets only from detection pairs within this median epipolar distance (0: any, as LUC3D)
	birth_apart         mm: no new target whose 3D centre is within this of a target there already (0: off, and the
	                    pairs taken in the detections' order, as LUC3D; 30 here: see the module docstring)
	max_penalty         a node's 3D term is never below -max_penalty x corr3d (None: no floor, as LUC3D; 4 here:
	                    see the module docstring)
	match_reproj        px: each target's own 3D, which the next set is matched against, keeps only nodes whose
	                    views agree within it; a node over it loses its worst view (down to 2), then is dropped
	                    (0: off, as LUC3D; 20 here: see the module docstring)
	cage                a Cage, or None: an animal whose 3D lands outside it is not found (see the module docstring)
	fast                use numba's compiled loops once they are loaded (StartFast; the same numbers), or False:
	                    numpy only
	"""

	def __init__(self, cameras, n_animals, corr2d=1.0, corr3d=6.0, velocity_threshold=10.0,
			distance_threshold=25.0, time_penalty=0.1, stale=60, node_weights=None, min_nodes=0,
			min_score=0.0, weighted=False, reproj_threshold=50.0, birth_threshold=0.0, birth_apart=30.0,
			max_penalty=4.0, match_reproj=20.0, cage=None, fast=True):
		self.cameras = list(cameras)
		self.n_animals = int(n_animals)
		self.corr2d, self.corr3d = float(corr2d), float(corr3d)
		self.vel, self.dist_thr = float(velocity_threshold), float(distance_threshold)
		self.time_penalty, self.stale = float(time_penalty), int(stale)
		self.node_weights = None if node_weights is None else np.asarray(node_weights, float)
		self.min_nodes, self.min_score = int(min_nodes), float(min_score)
		self.weighted = bool(weighted)
		self.reproj_threshold = float(reproj_threshold)
		self.birth_threshold = float(birth_threshold)
		self.birth_apart = float(birth_apart)
		self.max_penalty = None if max_penalty is None else float(max_penalty)
		self.match_reproj = float(match_reproj)
		self.cage = cage
		self.frame_of_cameras = _Frame(self.cameras)
		self._f = np.array([c.f for c in self.cameras])[:, None, None]       # (C, 1, 1, 2)
		self._c = np.array([c.c for c in self.cameras])[:, None, None]
		self._dist = np.array([c.dist for c in self.cameras])[:, None, None]
		self._undistort = None                                              # _Undistorter for the sets' shape
		self.fast = bool(fast)
		if self.fast:
			StartFast()
		# Essential matrices between camera pairs, for births: E[a][b] maps a's point to b's line
		self.E = {}
		for a, ca in enumerate(self.cameras):
			for b, cb in enumerate(self.cameras):
				if a != b:
					Rr = cb.R @ ca.R.T
					tr = cb.t - Rr @ ca.t
					tx = np.array([[0, -tr[2], tr[1]], [tr[2], 0, -tr[0]], [-tr[1], tr[0], 0]])
					self.E[a, b] = tx @ Rr
		self.Reset()

	def Reset(self):
		"""Forget every target, as at the start of a recording."""
		A, C = self.n_animals, len(self.cameras)
		self.n_targets = 0
		self.nodes = None
		self.det_xy = None                          # (A, C, nodes, 2) normalized, each target's detection per camera
		self.det_w = None                           # (A, C, nodes) its DLT weights
		self.det_frame = np.full((A, C), np.nan)    # when it was matched
		self.det_slot = np.full((A, C), -1)
		self.X = None                               # (A, nodes, 3) each target's 3D, as matched against
		self.last_frame = None
		self.rest = None                            # what Finish has still to do of the last set

	# -- one set

	def Update(self, keypoints, scores=None, frame=None, later=False):
		"""
		One set's poses (see the module docstring). later: leave what only the next set needs
		(each target's own 3D, which the next set is matched against) to Finish, to call once
		the poses are used: the poses come sooner, and are the same. The next Update does it
		first if Finish wasn't called.
		"""
		self.Finish()
		keypoints = np.asarray(keypoints, float)
		C, I, N = keypoints.shape[:3]
		if C != len(self.cameras):
			raise ValueError("keypoints are for {} cameras, the tracker has {}".format(C, len(self.cameras)))
		if self.nodes is None:
			self.nodes = N
			A = self.n_animals
			self.det_xy = np.full((A, C, N, 2), np.nan)
			self.det_w = np.zeros((A, C, N))
			self.X = np.full((A, N, 3), np.nan)
		elif N != self.nodes:
			raise ValueError("keypoints have {} nodes, earlier sets had {}".format(N, self.nodes))
		f = (self.last_frame + 1 if self.last_frame is not None else 0) if frame is None else frame
		self.last_frame = f

		# Every detection, undistorted and normalized
		if self._undistort is None or self._undistort.shape != (C, I, N):
			self._undistort = _Undistorter(self._f, self._c, self._dist, (C, I, N), check_px=1.0)
		fast = Fast() if self.fast else None
		xy = self._undistort(keypoints, fast)
		w = np.ones((C, I, N)) if scores is None or not self.weighted else np.nan_to_num(np.asarray(scores, float))
		if scores is not None and self.min_score > 0:
			xy[np.asarray(scores) < self.min_score] = np.nan
		seen = np.isfinite(xy).all(-1)
		w = np.where(seen, w, 0.0)
		present = seen.sum(-1) >= max(1, self.min_nodes)                 # (C, I)

		# Start of the set: drop stale views; note each target's mean frame and its 3D,
		# which every camera of this set is scored against
		T = self.n_targets
		if self.stale > 0 and T:
			old = self.det_frame[:T] < f - self.stale
			self.det_frame[:T][old] = np.nan
			self.det_slot[:T][old] = -1
			self.det_xy[:T][old] = np.nan
			self.det_w[:T][old] = 0.0
		with np.errstate(invalid="ignore"):
			has = np.isfinite(self.det_frame[:T])
			mean_frame = np.where(has.any(1), np.nansum(self.det_frame[:T], 1) / np.maximum(has.sum(1), 1), 0.0)
		X0 = self.X[:T].copy()
		touched = np.zeros(self.n_animals, bool)
		leftovers = {}

		# With every animal's target made, none is born this set: X0 is what every camera is
		# matched against, so all of them are scored at once. Each camera's detection slots
		# are scored, then its present ones taken.
		every = self._ScoreCameras(range(C), X0, mean_frame, f, xy, fast) if T and T >= self.n_animals else None
		for c in range(C):
			dets = np.nonzero(present[c])[0]
			taken = np.zeros(len(dets), bool)
			if T and len(dets):
				score = every[c][:, dets] if every is not None else self._Score(c, X0, mean_frame, f, xy[c, dets])
				rows, cols = linear_sum_assignment(score, maximize=True)
				for t, j in zip(rows, cols):
					self._Take(t, c, dets[j], xy[c, dets[j]], w[c, dets[j]], f)
					touched[t] = True
					taken[j] = True
			leftovers[c] = list(dets[~taken])
			born = self._Births(leftovers, xy, w, f)
			if born:
				# New targets are matched against by the cameras after this one, this same set
				X0 = np.concatenate([X0, self.X[T:T + born]])
				mean_frame = np.concatenate([mean_frame, np.full(born, float(f))])
				T += born

		# End of the set. This set's 3D comes from this set's detections only; each
		# matched target's own 3D (what the next set is matched against) from every view
		# it holds, as LUC3D. Mostly they are the same views, solved once.
		A = self.n_animals
		fresh = self.det_frame == f                                      # (A, C)
		held = np.isfinite(self.det_frame)
		members = np.where(fresh, self.det_slot, -1)
		n_views = fresh.sum(1)
		out = np.nonzero(n_views >= 2)[0]
		same = (n_views >= 2) & (fresh == held).all(1) & (not self.weighted)
		# A target holding a single view keeps the 3D it had (LUC3D's _retriangulate)
		extra = np.nonzero(touched & ~same & (held.sum(1) >= 2))[0]
		vxy = np.concatenate([np.where(fresh[out][..., None, None], self.det_xy[out], np.nan),
			self.det_xy[extra]]).transpose(1, 0, 2, 3)                   # (C, k, N, 2)
		vw = None
		if self.weighted:
			vw = np.concatenate([np.where(fresh[out][..., None], self.det_w[out], 0.0),
				held[extra][..., None] * np.ones(N)]).transpose(1, 0, 2)
		points3d = np.full((A, N, 3), np.nan)
		reproj = np.full((A, N), np.nan)
		outside = np.zeros(A, bool) # with the cage: the animals not found for it, and the nodes dropped
		node = np.zeros((A, N), bool)
		if vxy.shape[1]:
			Xall = Triangulate(vxy, self.cameras, vw, self.frame_of_cameras)
			k = len(out)
			# This set's 3D (the first k) with reproj_threshold; the targets' own 3D with match_reproj,
			# only nodes whose views agree. The views are dropped once (_Views): at the higher
			# threshold first, then on from there at the lower one, which is the same as from the
			# start. match_reproj, the lower, is done by Finish, after the poses.
			views = _Views(vxy, self.cameras, vw, self.frame_of_cameras, Xall)
			Xm = None
			if not self.match_reproj:
				Xm = Xall
			elif self.reproj_threshold and self.match_reproj > self.reproj_threshold:
				views.Drop(self.match_reproj)
				Xm = views.Result(self.match_reproj)[0]
			if k:
				if self.reproj_threshold:
					views.Drop(self.reproj_threshold, k)
				Xo, err, _ = views.Result(self.reproj_threshold, k)
				points3d[out] = Xo
				with np.errstate(invalid="ignore"), warnings.catch_warnings():
					warnings.simplefilter("ignore", RuntimeWarning)
					reproj[out] = np.nanmean(err, 0)
				if self.cage is not None:
					# One test of this set's animals' middles and nodes: an animal whose middle is
					# outside is not found (nor its detections grouped); a node that is, of an animal
					# that is not, is dropped
					away = self.cage.Outside(np.concatenate([AnimalCentres(Xo), Xo.reshape(-1, 3)]))
					outside[out] = away[:k]
					node[out] = away[k:].reshape(k, N)
			self.rest = (views, Xm, out, extra, k, touched[out] & same[out], self.cage)
		if not later:
			self.Finish()
		if outside.any():
			points3d[outside] = np.nan
			reproj[outside] = np.nan
			members[outside] = -1
			n_views = np.where(outside, 0, n_views)
		if node.any():
			points3d[node] = np.nan
			reproj[node] = np.nan
		return Poses(f, points3d, members, n_views, reproj, outside)

	def Finish(self):
		"""
		What Update(later=True) left of its set: each matched target's own 3D, which the next set is
		matched against (match_reproj's dropping of views, the cage's test of it). Nothing if done.
		"""
		rest, self.rest = self.rest, None
		if rest is None:
			return
		views, Xm, out, extra, k, reuse, cage = rest
		if Xm is None:
			views.Drop(self.match_reproj)
			Xm = views.Result(self.match_reproj)[0]
		keep = np.ones(len(Xm), bool)
		if cage is not None:
			# A target whose own 3D is outside keeps the 3D it had: a wrong match is not what the
			# next set is matched against
			keep = ~cage.Outside(AnimalCentres(Xm))
		self.X[out[reuse & keep[:k]]] = Xm[:k][reuse & keep[:k]]
		self.X[extra[keep[k:]]] = Xm[k:][keep[k:]]

	# -- pieces

	def _Take(self, t, c, slot, xy, w, f):
		self.det_xy[t, c] = xy
		self.det_w[t, c] = w
		self.det_frame[t, c] = f
		self.det_slot[t, c] = slot

	def _Score(self, c, X, mean_frame, f, dxy):
		# LUC3D's adjacency (higher = better match): targets (T) x detections (D) of camera c
		return self._ScoreCameras([c], X, mean_frame, f, dxy[None], Fast() if self.fast else None)[0]

	def _ScoreCameras(self, cams, X, mean_frame, f, dxy, fast=None):
		# _Score of several cameras at once, (len(cams), T, D): dxy (len(cams), D, N, 2). One
		# call does what one per camera would, each number by the same arithmetic; numpy's
		# time per operation, not the arithmetic, is most of the cost at these sizes.
		# fast: campy.pose3d_numba, to do what follows the matrix products in its compiled loop
		nw = np.ones(dxy.shape[-2]) if self.node_weights is None else self.node_weights
		if fast is not None:
			return self._ScoreCamerasFast(fast, list(cams), X, mean_frame, f, dxy, nw)
		with np.errstate(invalid="ignore", divide="ignore"):
			# 2D: the target's 3D projected into this camera vs the detection, normalized units
			cams = list(cams)
			RT, t, _ = self.frame_of_cameras.Stacked()
			R = RT.transpose(0, 2, 1)[cams]          # R as Camera.R is laid out; R.T as Camera.R.T (a view)
			p = np.matmul(X[None], R.transpose(0, 2, 1)[:, None]) + t[cams][:, None, None]   # (K, T, N, 3): X @ R.T + t
			proj = p[..., :2] / p[..., 2:3]                                          # (K, T, N, 2)
			d2 = np.sqrt(((proj[:, :, None] - dxy[:, None]) ** 2).sum(-1))           # (K, T, D, N)
			dt = (f - mean_frame)[:, None, None]
			s2 = self.corr2d * (1 - d2 / (self.vel * (1 + dt))) * np.exp(-self.time_penalty * dt)
			# 3D: distance from the target's 3D to the detection's rays (from the camera centre)
			h = np.concatenate([dxy, np.ones(dxy.shape[:-1] + (1,))], -1)
			rays = np.matmul(h, R[:, None])                                           # R^T [x y 1]: (K, D, N, 3)
			centre = np.array([self.cameras[c].center for c in cams])
			rays /= np.linalg.norm(rays, axis=-1, keepdims=True)
			v = (X[None] - centre[:, None, None])[:, :, None]                         # (K, T, 1, N, 3)
			r = rays[:, None]                                                         # (K, 1, D, N, 3)
			cx = v[..., 1] * r[..., 2] - v[..., 2] * r[..., 1]                        # |v x r|: (K, T, D, N)
			cy = v[..., 2] * r[..., 0] - v[..., 0] * r[..., 2]
			cz = v[..., 0] * r[..., 1] - v[..., 1] * r[..., 0]
			d3 = np.sqrt(cx * cx + cy * cy + cz * cz)
			s3 = 1 - d3 / self.dist_thr
			if self.max_penalty is not None:
				s3 = np.maximum(s3, -self.max_penalty)
			s3 = self.corr3d * s3
		s = np.where(np.isfinite(s2), s2, 0.0) + np.where(np.isfinite(s3), s3, 0.0)
		return (s * nw).sum(-1)

	def _ScoreCamerasFast(self, fast, cams, X, mean_frame, f, dxy, nw):
		# _ScoreCameras with pose3d_numba.Score: numpy makes the same intermediate arrays as there
		# (its matrix products, exp and norms), the compiled loop the rest, in the same order
		with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
			RT, t, _ = self.frame_of_cameras.Stacked()
			R = RT.transpose(0, 2, 1)[cams]
			p = np.matmul(X[None], R.transpose(0, 2, 1)[:, None]) + t[cams][:, None, None]
			proj = p[..., :2] / p[..., 2:3]
			dt = f - mean_frame
			vf = self.vel * (1 + dt)
			E = np.exp(-self.time_penalty * dt)
			h = np.concatenate([dxy, np.ones(dxy.shape[:-1] + (1,))], -1)
			rays = np.matmul(h, R[:, None])
			rays /= np.linalg.norm(rays, axis=-1, keepdims=True)
			centre = np.array([self.cameras[c].center for c in cams])
			v = X[None] - centre[:, None, None]
		out = np.empty((len(cams), X.shape[0], dxy.shape[1]))
		c64 = np.ascontiguousarray
		fast.Score(c64(proj), c64(dxy, dtype=float), c64(vf, dtype=float), c64(E, dtype=float), c64(v), c64(rays),
			c64(nw, dtype=float), self.corr2d, self.corr3d, self.dist_thr,
			0.0 if self.max_penalty is None else self.max_penalty, self.max_penalty is not None, out)
		return out

	def _Births(self, leftovers, xy, w, f):
		# LUC3D's births: the last two cameras (so far this set) with leftover detections,
		# paired by mean epipolar distance (Hungarian); each pair is a new target. With
		# birth_apart, the best pairs first, and none on top of a target there already (or
		# one just started): a mouse found twice can't start two.
		if self.n_targets >= self.n_animals:
			return 0
		views = [c for c in leftovers if leftovers[c]]
		if len(views) < 2:
			return 0
		a, b = views[-2], views[-1]
		La, Lb = leftovers[a], leftovers[b]
		cost = self._Epipolar(a, b, xy[a, La], xy[b, Lb])
		rows, cols = linear_sum_assignment(np.where(np.isfinite(cost), cost, 1e15))
		born, usedA, usedB = 0, set(), set()
		if self.birth_apart > 0:
			order = np.argsort(cost[rows, cols], kind="stable")
			rows, cols = rows[order], cols[order]
		for i, j in zip(rows, cols):
			if self.n_targets >= self.n_animals:
				break
			if self.birth_threshold > 0 and not cost[i, j] <= self.birth_threshold:
				continue
			t = self.n_targets
			pair = np.full(self.det_xy.shape[1:], np.nan)
			pair[a], pair[b] = xy[a, La[i]], xy[b, Lb[j]]
			X = TriangulateChecked(pair, self.cameras, None, self.match_reproj, self.frame_of_cameras)[0]
			centre = AnimalCentres(X)
			if self.cage is not None and self.cage.Outside(centre):
				continue # two animals' detections, or one's and something else's: no identity for it
			if self.birth_apart > 0 and t:
				with np.errstate(invalid="ignore"):
					if (np.linalg.norm(AnimalCentres(self.X[:t]) - centre, axis=-1) < self.birth_apart).any():
						continue # the same animal again: it keeps the one identity
			self._Take(t, a, La[i], xy[a, La[i]], w[a, La[i]], f)
			self._Take(t, b, Lb[j], xy[b, Lb[j]], w[b, Lb[j]], f)
			self.X[t] = X
			self.n_targets += 1
			born += 1
			usedA.add(i)
			usedB.add(j)
		leftovers[a] = [d for i, d in enumerate(La) if i not in usedA]
		leftovers[b] = [d for j, d in enumerate(Lb) if j not in usedB]
		return born

	def _Epipolar(self, a, b, pa, pb):
		# Median distance (px in camera b) of b's nodes to the epipolar lines of a's: (len(pa), len(pb)).
		# LUC3D takes the mean, which one misplaced node can make larger for the right pair than
		# for a wrong one.
		E = self.E[a, b]
		ha = np.concatenate([pa, np.ones(pa.shape[:-1] + (1,))], -1)        # (Da, N, 3)
		lines = ha @ E.T                                                      # (Da, N, 3)
		hb = np.concatenate([pb, np.ones(pb.shape[:-1] + (1,))], -1)        # (Db, N, 3)
		with np.errstate(invalid="ignore", divide="ignore"), warnings.catch_warnings():
			warnings.simplefilter("ignore", RuntimeWarning)                  # all-NaN rows
			num = np.abs((lines[:, None] * hb[None]).sum(-1))                # (Da, Db, N)
			d = num / np.linalg.norm(lines[..., :2], axis=-1)[:, None] * self.cameras[b].f.mean()
			m = np.nanmedian(d, -1)
		return np.where(np.isfinite(m), m, np.inf)
