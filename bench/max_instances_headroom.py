"""
Does --max-instances above the number of animals help live 3D tracking?

campy-live's fixed crops keep, per camera frame, the --max-instances most
confident centroid peaks. With --max-instances = the number of animals, a mouse
found twice with high scores can push out another mouse found once with a low
score; with headroom, campy/pose3d.py's Tracker sees every detection and matches
them by geometry, leaving the extra ones over. This replays the 3D step on a
recording's predictions made with headroom (K_file >= animals + 2), cut back to
the top K by centroid score per camera frame for each K asked, which is what
campy-live with --max-instances K keeps: the same peaks, in the same order (by
position when there were no more than K, by confidence when there were more).
The keypoints are those of the K_file run: in fp16, a different number of
crops can move a few keypoints a little (docs/live-tracking.md), which this
leaves out.

Per K, and per way of starting new identities (the Tracker's own births, and
"best-first": its pairs taken best first and none started within --near-mm of
an existing identity, --birth-near-mm), it reports:

  steady      one Tracker over the whole recording:
                all found   sets with every animal in 3D
                every once  sets whose animals in 3D are all apart (no two
                            centres within --near-mm), and as many as the animals
                close pair  sets with two animals in 3D within --near-mm
                            (two identities on one mouse, or two mice piled)
                jumps/1k    an animal's 3D centre moving over 50 mm from one
                            set to the next, per 1,000 (a swap or a ghost)
  restarts    a fresh Tracker every --every s, run for --window s (identities
              start only at the start: they never end), scored over the second
              half of each window:
                ghost       starts where two identities sat within --near-mm of
                            each other in at least half of the sets where both
                            were in 3D (one mouse holding two identities, so
                            another mouse has none)
                every once  as above
  cut         from the steady run at the largest K: of the camera frames with
              more than K detections, the share where a detection cut at K was
              one the 3D step gave to an animal, and the share where, in the
              same frame, a detection kept at K was one it gave to none (the
              case of a mouse found twice pushing out another)

  python bench/max_instances_headroom.py --session <folder with calibration.toml and Camera*/> \\
      --pred '<folder>/live_{camera}.slp' --animals 3 --out <cache folder> [--ks 3,4,5]

It needs sleap-io (to read the predictions, once; cached in --out), numpy and scipy.
"""

import os
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
	os.environ.setdefault(_v, "1")

import argparse, glob, json, sys, time
from concurrent.futures import ProcessPoolExecutor
import numpy as np
from scipy.optimize import linear_sum_assignment

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from campy import pose3d


# ---------------------------------------------------------------- predictions

def Load(session, pattern, cache):
	"""Every camera's predictions: names, keypoints (F, C, I, N, 2), instance scores (F, C, I), NaN for none."""
	names = sorted(os.path.basename(p) for p in glob.glob(os.path.join(session, "Camera*")) if os.path.isdir(p))
	path = os.path.join(cache, os.path.basename(os.path.normpath(session)) + ".npz")
	if os.path.exists(path):
		z = np.load(path)
		return list(z["names"]), z["xy"].astype(float), z["score"].astype(float)
	import sleap_io as sio
	per = []
	for name in names:
		labels = sio.load_slp(pattern.format(camera=name), open_videos=False)
		F = max(int(lf.frame_idx) for lf in labels) + 1
		I = max(len(lf.instances) for lf in labels)
		N = len(labels.skeletons[0].nodes)
		xy = np.full((F, I, N, 2), np.nan, np.float32)
		score = np.full((F, I), np.nan, np.float32)
		for lf in labels:
			for i, inst in enumerate(lf.instances):
				xy[lf.frame_idx, i] = inst.numpy()
				score[lf.frame_idx, i] = getattr(inst, "score", np.nan)
		per.append((xy, score))
	F = min(p[0].shape[0] for p in per)
	I = max(p[0].shape[1] for p in per)
	N = per[0][0].shape[2]
	XY = np.full((F, len(names), I, N, 2), np.nan, np.float32)
	S = np.full((F, len(names), I), np.nan, np.float32)
	for c, (xy, score) in enumerate(per):
		XY[:, c, :xy.shape[1]], S[:, c, :xy.shape[1]] = xy[:F], score[:F]
	os.makedirs(cache, exist_ok=True)
	np.savez_compressed(path, names=np.array(names), xy=XY, score=S)
	return names, XY.astype(float), S.astype(float)


def Cut(xy, score, K):
	"""What --max-instances K keeps of each camera frame: (keypoints (F, C, K, N, 2), the slot each came
	from (F, C, K), -1 none). Its K most confident, in the file's order when there were no more than K,
	by confidence when there were more (sleap-nn's order, and FixedCrops')."""
	F, C, I = score.shape
	have = np.isfinite(score)
	count = have.sum(-1)                                                  # (F, C)
	by_score = np.argsort(np.where(have, -score, np.inf), axis=-1, kind="stable")
	in_file = np.argsort(~have, axis=-1, kind="stable")                   # present slots first, file order
	order = np.where((count > K)[..., None], by_score, in_file)[..., :K]
	slot = np.where(np.take_along_axis(have, order, -1), order, -1)
	if slot.shape[-1] < K:
		slot = np.concatenate([slot, np.full((F, C, K - slot.shape[-1]), -1)], -1)
	out = np.full((F, C, K) + xy.shape[3:], np.nan)
	ok = slot >= 0
	f, c, k = np.nonzero(ok)
	out[f, c, k] = xy[f, c, slot[f, c, k]]
	return out, slot


# ---------------------------------------------------------------- the Tracker, two ways of starting identities

class BestFirst(pose3d.Tracker):
	"""The Tracker with its births taken best pair first, and none started within near_mm of an
	identity there already (or one just started): a mouse found twice in two cameras then can't
	hold two identities."""

	near_mm = 30.0

	def _Births(self, leftovers, xy, w, f):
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
		for k in np.argsort(cost[rows, cols], kind="stable"):
			i, j = rows[k], cols[k]
			if self.n_targets >= self.n_animals:
				break
			if not np.isfinite(cost[i, j]) or (self.birth_threshold > 0 and not cost[i, j] <= self.birth_threshold):
				continue
			t = self.n_targets
			pair = np.full(self.det_xy.shape[1:], np.nan)
			pair[a], pair[b] = xy[a, La[i]], xy[b, Lb[j]]
			X = pose3d.TriangulateChecked(pair, self.cameras, None, self.match_reproj, self.frame_of_cameras)[0]
			centre = pose3d.AnimalCentres(X)
			if self.cage is not None and self.cage.Outside(centre):
				continue
			if t:
				others = pose3d.AnimalCentres(self.X[:t])
				with np.errstate(invalid="ignore"):
					if (np.linalg.norm(others - centre, axis=-1) < self.near_mm).any():
						continue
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


def Run(cams, kp, animals, births, start, stop, birth_near_mm):
	"""One Tracker over sets start..stop-1: centres (S, A, 3), NaN where not in 3D; members (S, A, C)."""
	cls = BestFirst if births == "best-first" else pose3d.Tracker
	tracker = cls(cams, animals, fast=False)
	tracker.near_mm = birth_near_mm
	S = stop - start
	centres = np.full((S, animals, 3), np.nan)
	members = np.full((S, animals, len(cams)), -1)
	for s in range(S):
		p = tracker.Update(kp[start + s], frame=start + s)
		have = p.n_views >= 2
		centres[s] = np.where(have[:, None], pose3d.AnimalCentres(p.points3d), np.nan)
		members[s] = p.members
	return centres, members


# ---------------------------------------------------------------- scores

def PairNear(centres, near_mm):
	"""(S, A, A): both in 3D and within near_mm."""
	d = np.linalg.norm(centres[:, :, None] - centres[:, None], axis=-1)
	A = centres.shape[1]
	with np.errstate(invalid="ignore"):
		return (d < near_mm) & ~np.eye(A, dtype=bool)[None]


def Steady(centres, animals, near_mm):
	found = np.isfinite(centres).all(-1)                                  # (S, A)
	near = PairNear(centres, near_mm)
	close = near.any(axis=(1, 2))
	every_once = (found.sum(1) == animals) & ~close
	d = np.linalg.norm(centres[1:] - centres[:-1], axis=-1)
	ok = np.isfinite(d)
	return {"sets": int(len(centres)), "all_found": float(np.mean(found.sum(1) == animals)),
		"every_once": float(np.mean(every_once)), "close_pair": float(np.mean(close)),
		"jumps_per_1000": float(1000 * (d[ok] > 50).sum() / max(ok.sum(), 1))}


def Restart(centres, animals, near_mm):
	# Scored over the second half of the window
	half = centres[len(centres) // 2:]
	near = PairNear(half, near_mm)
	both = np.isfinite(half).all(-1)
	both = both[:, :, None] & both[:, None]
	with np.errstate(invalid="ignore", divide="ignore"):
		share = near.sum(0) / both.sum(0)                                 # (A, A)
	ghost = bool((np.nan_to_num(share) >= 0.5).any())
	found = np.isfinite(half).all(-1)
	every_once = (found.sum(1) == animals) & ~near.any(axis=(1, 2))
	return ghost, float(np.mean(every_once))


def CutScore(members, slot_big, score, K):
	"""Of camera frames with more than K detections: the share where a detection cut at K was given to an
	animal by the 3D step (run with every detection, slot_big), and the share where also a kept one wasn't."""
	S, A, C = members.shape
	have = np.isfinite(score[:S])
	count = have.sum(-1)
	rank = np.argsort(np.argsort(np.where(have, -score[:S], np.inf), axis=-1, kind="stable"), axis=-1)   # 0 = best
	over = count > K
	cut_used = np.zeros((S, C), bool)
	kept_unused = np.zeros((S, C), bool)
	for c in range(C):
		used = np.zeros((S, score.shape[2]), bool)
		for a in range(A):
			k = members[:, a, c]
			f = np.nonzero(k >= 0)[0]
			used[f, slot_big[f, c, k[f]]] = True
		cut = have[:, c] & (rank[:, c] >= K)
		kept = have[:, c] & (rank[:, c] < K)
		cut_used[:, c] = (cut & used).any(-1)
		kept_unused[:, c] = (kept & ~used).any(-1)
	n = int(over.sum())
	return {"camera_frames": int(S * C), "over_K": n, "over_K_share": n / (S * C),
		"cut_given_to_animal": float((cut_used & over).sum() / max(n, 1)),
		"cut_given_and_kept_spare": float((cut_used & kept_unused & over).sum() / max(n, 1)),
		"per_1000_camera_frames": float(1000 * (cut_used & kept_unused & over).sum() / (S * C))}


# ---------------------------------------------------------------- one condition

def Condition(job):
	calibration, names, kp, animals, K, births, fps, every_s, window_s, near_mm, birth_near_mm = job
	cams = pose3d.LoadCalibration(calibration, names)
	F = kp.shape[0]
	t0 = time.perf_counter()
	centres, members = Run(cams, kp, animals, births, 0, F, birth_near_mm)
	steady = Steady(centres, animals, near_mm)
	every, window = int(round(every_s * fps)), int(round(window_s * fps))
	ghosts, once = [], []
	for start in range(0, F - window + 1, every):
		c, _ = Run(cams, kp, animals, births, start, start + window, birth_near_mm)
		g, e = Restart(c, animals, near_mm)
		ghosts.append(g)
		once.append(e)
	return {"K": K, "births": births, "steady": steady,
		"restarts": {"starts": len(ghosts), "ghost": int(sum(ghosts)), "ghost_share": float(np.mean(ghosts)) if ghosts else None,
			"every_once": float(np.mean(once)) if once else None},
		"seconds": round(time.perf_counter() - t0, 1)}, members


def main():
	p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	p.add_argument("--session", required=True, help="folder with calibration.toml and one Camera* folder per camera")
	p.add_argument("--pred", required=True, help="each camera's predictions, {camera} for its name")
	p.add_argument("--animals", type=int, required=True)
	p.add_argument("--ks", default="", help="the --max-instances to compare (default animals, +1, +2)")
	p.add_argument("--fps", type=float, default=30.0)
	p.add_argument("--every", type=float, default=10.0, help="s between restarts")
	p.add_argument("--window", type=float, default=30.0, help="s each restart runs")
	p.add_argument("--near-mm", type=float, default=20.0, help="two identities closer than this (centres) are one mouse twice")
	p.add_argument("--birth-near-mm", type=float, default=30.0, help="best-first births: none this close to an identity there already")
	p.add_argument("--births", default="tracker,best-first")
	p.add_argument("--out", required=True, help="cache folder; results go to <out>/<session>.headroom.json")
	p.add_argument("--workers", type=int, default=os.cpu_count())
	p.add_argument("--sets", type=int, default=0, help="only the first this many sets (0: all)")
	args = p.parse_args()
	n = args.animals
	ks = [int(k) for k in args.ks.split(",")] if args.ks else [n, n + 1, n + 2]
	names, xy, score = Load(args.session, args.pred, args.out)
	if args.sets:
		xy, score = xy[:args.sets], score[:args.sets]
	I = score.shape[2]
	if max(ks) > I:
		raise SystemExit("the predictions have at most {} detections per camera frame; --ks up to {} asked".format(I, max(ks)))
	full = int(np.isfinite(score).sum(-1).max())
	print("{}: {} sets, cameras {}, up to {} detections per camera frame (file: {} slots)".format(
		args.session, xy.shape[0], ", ".join(names), full, I), flush=True)
	calibration = os.path.join(args.session, "calibration.toml")
	cut = {K: Cut(xy, score, K) for K in ks}
	jobs = [(calibration, names, cut[K][0], n, K, b, args.fps, args.every, args.window, args.near_mm, args.birth_near_mm)
		for K in ks for b in args.births.split(",")]
	results = []
	with ProcessPoolExecutor(max_workers=min(args.workers, len(jobs))) as pool:
		for job, (r, members) in zip(jobs, pool.map(Condition, jobs)):
			if r["K"] == max(ks) and r["births"] == "tracker":
				r_cut = {K: CutScore(members, cut[max(ks)][1], score, K) for K in ks if K < max(ks)}
			results.append(r)
			print(json.dumps(r), flush=True)
	out = {"session": os.path.basename(os.path.normpath(args.session)), "animals": n, "cameras": names,
		"sets": int(xy.shape[0]), "max_detections": full, "near_mm": args.near_mm, "birth_near_mm": args.birth_near_mm, "every_s": args.every,
		"window_s": args.window, "results": results, "cut": {str(k): v for k, v in r_cut.items()}}
	path = os.path.join(args.out, out["session"] + ".headroom.json")
	with open(path, "w") as f:
		json.dump(out, f, indent=1)
	print(json.dumps(out["cut"]))
	print("wrote", path)


if __name__ == "__main__":
	main()
