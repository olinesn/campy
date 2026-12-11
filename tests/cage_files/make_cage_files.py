"""
Makes the shared cage files (tests/cage_files/, README.md) and what campy
reads from each (expected.json), from campy's own code. campy's
test_cage_files_read_as_expected checks expected.json against campy;
LUC3D's tests load the same files and must find the same.

	python tests/cage_files/make_cage_files.py   (from the repository's folder)
"""

import json, os, sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from campy import pose3d, strictjson  # noqa: E402
import test_pose3d as scene3d  # noqa: E402
from scipy.spatial.transform import Rotation  # noqa: E402

BOX = [(-250.0, -200.0, 0.0), (250.0, -200.0, 0.0), (250.0, 200.0, 0.0), (-250.0, 200.0, 0.0)]
TURN = Rotation.from_euler("xyz", [170, -20, 35], degrees=True).as_matrix()
SHIFT = np.array([120.0, -40.0, 900.0])
TOPS = (180.0, 200.0, 220.0, 210.0)


def write_calibration(path, cams):
	with open(path, "w") as f:
		for i, cam in enumerate(cams):
			f.write("[cam_{}]\nname = \"{}\"\nsize = [ 1280, 1024,]\n".format(i, cam.name))
			f.write("matrix = {}\ndistortions = {}\n".format(cam.K.tolist(), cam.dist.tolist()))
			f.write("rotation = {}\ntranslation = {}\n\n".format(pose3d.RotationVector(cam.R).tolist(), cam.t.tolist()))


def clicks(cams, skip=()):
	return {c: [None if (c, k) in skip else cam.Project(np.array(X, float)).tolist() for k, X in enumerate(BOX)]
		for c, cam in enumerate(cams)}


def moved(cams):
	return [pose3d.Camera(c.name, c.K, c.dist, c.R @ TURN.T, c.t - (c.R @ TURN.T) @ SHIFT, c.size) for c in cams]


def save(name, d):
	with open(os.path.join(HERE, name), "w", encoding="utf-8") as f:
		f.write(strictjson.dumps(d, indent=1) + "\n")


def r(x, n=3):
	return np.round(np.asarray(x, float), n).tolist()


def main():
	cams = scene3d.rig()
	write_calibration(os.path.join(HERE, "calibration.toml"), cams)
	files = {}
	# 1. version 1: the box only
	c = pose3d.Cage.FromClicks(clicks(cams), cams, 120.0)[0]
	d = c.ToJson()
	files["v1-box.cage.json"] = {k: d[k] for k in ("kind", "units", "corners", "up", "height", "margin", "clicks",
		"reproj_px")}
	files["v1-box.cage.json"]["version"] = 1
	# 2. version 2 from campy-live-view: corner 3 not seen by the right camera
	files["v2-clicked.cage.json"] = pose3d.Cage.FromClicks(clicks(cams, {(2, 2)}), cams, 150.0)[0].ToJson(
		made="2026-12-10 10:00:00", by="campy-live-view")
	# 3. version 2 as LUC3D draws it: points and planes only, an interior node, walls of uneven height
	points = [{"id": k + 1, "name": "ABCD"[k], "xyz": list(BOX[k]),
		"clicks": {c.name: c.Project(np.array(BOX[k], float)).tolist() for c in cams[:2]}, "color": "#ff5252"}
		for k in range(4)]
	points.append({"id": 5, "name": "origin", "xyz": [0.0, 0.0, 0.0]})
	points += [{"id": 6 + k, "name": "EFGH"[k], "xyz": (np.array(BOX[k]) + [0, 0, TOPS[k]]).tolist(),
		**({"pin": "plane-locked"} if k % 2 else {})} for k in range(4)]
	planes = [{"id": 1, "name": "Ground", "role": "floor", "points": [4, 3, 2, 1, 5], "color": "#4dd0e1"}]
	planes += [{"id": 2 + k, "name": "wall " + "ABCD"[k], "role": "wall",
		"points": [1 + k, 1 + (k + 1) % 4, 6 + (k + 1) % 4, 6 + k]} for k in range(4)]
	files["v2-planes-only.cage.json"] = {"kind": "campy cage", "version": 2, "units": "the calibration's (mm)",
		"margin": 30.0, "points": points, "planes": planes, "cameras": pose3d.CameraPoses(cams), "made": "luc3d"}
	# 4. version 2 measured on the same cameras in a moved world (LUC3D's Set as New Calibration)
	files["v2-rebased.cage.json"] = pose3d.Cage.FromClicks(clicks(cams), moved(cams), 200.0)[0].ToJson()
	# 5. version 2 drawn on another calibration: refused
	other = [scene3d.look_at(c.name, eye) for c, eye in zip(cams, [(40, 30, 700), (-560, -280, 450), (530, -300, 470)])]
	files["v2-other-calibration.cage.json"] = pose3d.Cage.FromClicks(clicks(other), other)[0].ToJson()

	expected = {"calibration": "calibration.toml", "files": {}}
	for name, d in files.items():
		save(name, d)
		cage = pose3d.Cage.Load(os.path.join(HERE, name))
		fitted, refused, is_moved = cage.For(cams)
		points, planes = cage.Arena()
		e = {"box": {"corners": r(cage.corners), "up": r(cage.up, 6), "height": round(cage.height, 3),
			"margin": cage.margin}, "clicked_in": sorted(cage.clicks),
			"points": [p["name"] for p in points], "planes": [[q["name"], q["role"], q["points"]] for q in planes],
			"refused": refused is not None, "moved": is_moved}
		if fitted is not None:
			e["in_calibration"] = {"corners": r(fitted.corners), "up": r(fitted.up, 6)}
		expected["files"][name] = e
	save("expected.json", expected)
	print("wrote", ", ".join(sorted(files)), "and expected.json in", HERE)


if __name__ == "__main__":
	main()
