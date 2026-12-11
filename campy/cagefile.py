"""
The cage file both campy and LUC3D read and write (<calibration>.cage.json,
docs/cage-file.md), and campy-cage --from-luc3d: a cage made in LUC3D's
Define Planes, read from its project .slp, as that file.

    campy-cage calibration.toml --from-luc3d project.slp

The cage file (pose3d.Cage keeps it: ToJson, FromJson) holds the same cage
three ways, so each reader takes what it needs:
- the box campy-live sets aside any 3D outside of: corners (the floor's, in
  order around it), up, height, margin, and the corners' clicks in each
  camera (pixels), version 1's keys;
- since version 2, the same cage as named points (each corner's 3D and its
  clicks) and planes (the floor, the walls) by those points, which LUC3D's
  Define Planes edits as its nodes and planes;
- since version 2, the cameras it was measured against ({name, rotation,
  translation}, world to camera), so a reader whose cameras were moved
  rigidly (LUC3D's Set as New Calibration) moves the cage with them
  (pose3d.RigidMove), and one whose cameras are others refuses it.

From a LUC3D project (FromLuc3d): LUC3D keeps its Define Planes state in
each session's metadata in the .slp (sessions_json[i].metadata.lucid):
planeNodes [{id, name, color, pin, xyz, error}], planes [{id, name, color,
nodeIds, ...}] and planePlacements [{view, planes, points: [{n, xy, off,
derived}]}], with the session's calibration beside it (sessions_json[i].
calibration: cam_0, cam_1, ... {name, rotation, translation, ...}), the
world the nodes' xyz are in. Each node with a 3D position is a point, its
clicks the 2D it was placed at in each view (a point LUC3D reprojected,
derived, or turned off in a view, is not a click). Each plane is a plane,
its role from its name (floor or ground: the floor; a name with "wall": a
wall; lid, top, ceiling or roof: the lid; else other). The box is then made
from them (pose3d.Cage.FromArena), in the session's world, and moved into
the given calibration's when its cameras are the session's moved rigidly; a
cage whose clicks don't land on its corners in the calibration's cameras
isn't saved.
"""

import json, os

from campy import manifest, pose3d


def Role(name):
	"""A plane's role in the cage file, from its name (the module's doc)."""
	n = str(name or "").strip().lower()
	if n in ("floor", "ground", "base", "bottom"):
		return "floor"
	if "wall" in n:
		return "wall"
	if n in ("lid", "top", "ceiling", "roof"):
		return "lid"
	return "other"


def ReadLuc3dSession(slp, session=0):
	"""A LUC3D project's session (its .slp's sessions_json[session]), as a dict."""
	import h5py
	with h5py.File(slp, "r") as f:
		if "sessions_json" not in f:
			raise ValueError("{} has no sessions (not a LUC3D project with a calibration?)".format(slp))
		sessions = f["sessions_json"]
		if not 0 <= session < len(sessions):
			raise ValueError("{} has {} session(s): no session {}".format(slp, len(sessions), session))
		raw = sessions[session]
	return json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)


def ArenaFromLuc3d(session):
	"""
	The cage file's points, planes and cameras from a LUC3D session dict (the
	module's doc): (points, planes, cameras).
	"""
	lucid = ((session.get("metadata") or {}).get("lucid")) or {}
	nodes, planes = lucid.get("planeNodes") or [], lucid.get("planes") or []
	if not planes:
		raise ValueError("no planes: draw the cage in LUC3D's Define Planes first (a floor, and its walls)")
	clicks = {}
	for placed in lucid.get("planePlacements") or []:
		for pt in placed.get("points") or []:
			xy = pt.get("xy")
			if xy is not None and not pt.get("derived") and not pt.get("off") and len(xy) >= 2:
				clicks.setdefault(pt["n"], {})[placed["view"]] = [float(xy[0]), float(xy[1])]
	points = []
	for n in nodes:
		if n.get("xyz") is None:
			continue
		p = {"id": n["id"], "name": n.get("name") or "node {}".format(n["id"]), "xyz": [float(v) for v in n["xyz"]]}
		if n["id"] in clicks:
			p["clicks"] = clicks[n["id"]]
		for key in ("color", "pin"):
			if n.get(key):
				p[key] = n[key]
		points.append(p)
	arena = []
	for pl in planes:
		q = {"id": pl["id"], "name": pl.get("name") or "plane {}".format(pl["id"]), "role": Role(pl.get("name")),
			"points": list(pl.get("nodeIds") or [])}
		if pl.get("color"):
			q["color"] = pl["color"]
		arena.append(q)
	calibration = session.get("calibration") or {}
	cameras = [{"name": c.get("name", key), "rotation": [float(v) for v in c["rotation"]],
		"translation": [float(v) for v in c["translation"]]}
		for key, c in sorted(calibration.items(), key=lambda kv: (len(kv[0]), kv[0]))
		if key.startswith("cam_") and isinstance(c, dict) and "rotation" in c and "translation" in c]
	return points, arena, cameras


def FromLuc3d(slp, session=0, margin=pose3d.CAGE_MARGIN):
	"""The cage drawn in a LUC3D project's Define Planes (the module's doc), in its session's world: a pose3d.Cage."""
	points, planes, cameras = ArenaFromLuc3d(ReadLuc3dSession(slp, session))
	return pose3d.Cage.FromArena(points, planes, cameras or None, margin=margin)


def Import(calibration, slp, out=None, session=0, margin=pose3d.CAGE_MARGIN, say=print):
	"""
	campy-cage --from-luc3d: the cage of a LUC3D project, saved as the
	calibration's cage file (out: default beside it), for campy-live and
	campy-live-view to use; an earlier one is kept as .old. Returns 0, or 2
	when it doesn't fit the calibration (not saved).
	"""
	cameras = pose3d.LoadCalibration(calibration)
	cage = FromLuc3d(slp, session, margin)
	floor = [p for p in cage.planes if p.get("role") == "floor"][0]
	fitted, refused, moved = cage.For(cameras)
	if refused:
		say("Not saved: the cage from {} doesn't fit {}: {}. Was the project drawn on another calibration?".format(
			slp, calibration, refused))
		return 2
	fitted.reproj_px = round(fitted.ClickError(cameras), 2)
	path = out or pose3d.CagePath(calibration)
	kept = os.path.exists(path)
	if kept:
		os.replace(path, path + ".old")
	fitted.Save(path, made="luc3d", by="campy-cage --from-luc3d",
		source={"file": os.path.basename(slp), "sha256": manifest.Sha256(slp), "session": session})
	seen = sorted(fitted.clicks)
	say("The cage from {}'s \"{}\": {} corners, {:.0f} mm high, its corners clicked in {} ({}){}; its corners land "
		"within {:.1f} px of their clicks. Saved {}{}.".format(os.path.basename(slp), floor.get("name"),
		len(fitted.corners), fitted.height, ", ".join(seen) or "no camera", len(seen),
		", moved with its cameras into this calibration's world" if moved else "", fitted.reproj_px, path,
		" (the one before kept as .old)" if kept else ""))
	if len(fitted.corners) != 4:
		say("Note: LUC3D's cage reader takes a floor of 4 corners; this one has {}.".format(len(fitted.corners)))
	return 0
