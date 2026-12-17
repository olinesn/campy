# Shared cage files

Cage files ([docs/cage-file.md](../../docs/cage-file.md)) that campy and LUC3D both test against, with what each should read from them. If either side changes how it reads the file, a test here or in LUC3D fails.

- `calibration.toml`: the 3 cameras (`top`, `left`, `right`) of campy's test rig (`tests/test_pose3d.py`), which every file is read against.
- `v1-box.cage.json`: version 1, the box only (a reader makes its points and planes from it).
- `v2-clicked.cage.json`: from `campy-live-view`, corner 3 not seen by `right`.
- `v2-planes-only.cage.json`: as LUC3D's Define Planes draws it. It has points and planes, but no box: the floor is "Ground", with an `origin` node inside it and its points in the other order, and the walls are 180–220 mm high. Its box: 4 corners, 205 mm high.
- `v2-rebased.cage.json`: measured on the same cameras in a moved world (LUC3D's Set as New Calibration). It is moved back into the calibration's world.
- `v2-other-calibration.cage.json`: drawn on other cameras, so refused by its clicks.

`expected.json` holds, for each file:
- `box`: the box as read (`corners`, `up`, `height`, `margin`);
- `clicked_in`: which cameras clicked it;
- `points` and `planes`: names, and for the planes their role and point ids, as kept or made from the box;
- `refused` and `moved`, against `calibration.toml`;
- `in_calibration`: the box then, when it isn't refused.

A floor's corners go "in order around it", and readers may start the ring at another corner or go the other way, so compare corners as a ring. Numbers are rounded to 0.001.

`python tests/cage_files/make_cage_files.py` makes them all again from campy's code. `test_cage_files_read_as_expected` (`tests/test_cage.py`) checks campy against `expected.json`.
