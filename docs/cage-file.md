# The cage file

One file holds a cage for both campy and LUC3D: `<calibration>.cage.json`, kept beside the calibration it was made on (`calibration.toml` → `calibration.cage.json`). campy's tools draw it, fit it, use it and copy it. LUC3D reads it too, and its Define Planes can edit the same cage as nodes and planes. This page is the file's definition. Both sides follow it, so a cage made in either opens in the other.

## Who makes it, who reads it

| | makes it | reads it |
|---|---|---|
| `campy-live-view` (`k`) | from the floor's corners clicked in 2 or more cameras ([Watching it live](live-view.md)) | draws it on every camera and in 3D |
| `campy-cage` | from a box's printed 1-inch grid, with no clicking ([3D poses](pose3d.md#the-cage-from-the-enclosures-grid-campy-cage)); or with `--from-luc3d`, from a LUC3D project ([below](#from-a-luc3d-project-campy-cage---from-luc3d)) | |
| `campy-live` | | sets aside any 3D outside it ([Live tracking](live-tracking.md#the-cage-3d-outside-it-is-not-found---cage)) |
| `campy-session` | runs `campy-cage` after a recording (`post: cage:`) | says on the panel how the cage was made |
| `campy-live-export` | copies it beside the `calibration.toml` it writes in the recording's folder, and into `campy-live.slp`'s provenance (`campy-cage`, as `campy-label-pack` writes it), which LUC3D's File ▸ Load SLP reads; and into its session as LUC3D's Define Planes nodes and planes, which LUC3D draws in its 3D view ([below](#into-a-slp-for-luc3ds-3d-view)) | |
| `campy-label-pack` | copies it beside the package's `calibration.toml`, into the package's provenance, and into its session as Define Planes nodes and planes ([Models](models.md)) | |
| LUC3D | Define Planes, as nodes and planes ([below](#in-luc3d-define-planes)) | stands its 3D view on the floor, uses the walls as mirrors for the animal outlines |

## What's in it

The file holds the same cage three ways, so each reader takes what it needs.

**The box** (version 1's keys, unchanged). This is what `campy-live` sets 3D outside of, and what LUC3D's `parseCampyCage` reads.

| key | what |
|---|---|
| `kind` | `"campy cage"` |
| `version` | `2` (version 1 files have no `points`, `planes` or `cameras`, and still read) |
| `units` | the calibration's: `"the calibration's (mm)"` |
| `corners` | the floor's corners, `[[x, y, z], …]`, in order around it, flat on it; 3 or more |
| `up` | a unit vector out of the floor, towards the cameras |
| `height` | how far the cage goes up from the floor (mm) |
| `margin` | how far past the walls, the floor and the top a point still counts as in (mm; 30 by default) |
| `clicks` | each camera's 2D of each corner: `{camera: [[x, y] or null, …]}`, one per corner, in that camera's own (distorted) pixels |
| `reproj_px` | how far the corners landed from their clicks when the cage was made (px) |

**The same cage as named points and planes** (version 2). This is what LUC3D's Define Planes edits: a point is a node, a plane is a plane.

| key | what |
|---|---|
| `points` | `[{id, name, xyz, clicks}, …]`: each point's 3D, and its 2D in each camera that it was clicked in, `{camera: [x, y]}`. `id`s are integers, unique in the file. |
| `planes` | `[{id, name, role, points: [ids]}, …]`: the floor and the walls, each by its points in order around it. `role` is `"floor"`, `"wall"`, `"lid"` or `"other"`. |

A cage made in campy has `floor 1` … `floor K` at its corners (with their clicks) and `top 1` … `top K` above them, `height` up. Its planes are the floor, and a wall for each floor edge: corners k and k+1, then the two tops above them. A cage made in LUC3D keeps LUC3D's names, nodes and planes, including any point that isn't a corner. Points and planes may also carry `color` (`"#rrggbb"`) and a point `pin` (LUC3D's `"plane-locked"` or `"locked"`). campy ignores both and keeps them.

**What it was measured against** (version 2).

| key | what |
|---|---|
| `cameras` | `[{name, rotation, translation}, …]`: the cameras' poses the 3D is in, world to camera, as anipose keeps them. `rotation` is a Rodrigues vector, `translation` is in mm: a world point p is at R(rotation)·p + translation in the camera. |

campy also writes how the file was made: `made` (`"grid"` from `campy-cage`, `"luc3d"` from `--from-luc3d`, a date from `campy-live-view`), `by`, `calibration` (the calibration's path), and, from `campy-cage`, `grid`, `fit` and `identity` (the grid it was fitted to). A reader leaves alone any key it doesn't know.

The camera names in `clicks`, `points` and `cameras` are the names of the calibration beside the file. In an exported recording's folder and in a labelling package, that calibration names the cameras as campy does (`Camera0`, …), so the copy there is renamed to match ([Live tracking](live-tracking.md), [Models](models.md)).

## Rules for a writer and a reader

- **Write all three.** A writer that changes the points or the planes writes the box again from them (below), and one that changes the box writes the points and planes again. `campy-live-view` replaces a cage it redraws with its own box's points and planes.
- **The box from points and planes.** A file may hold only `points`, `planes` and `cameras`. Its box is then:
  - the floor is the plane whose `role` is `"floor"`, else the one named floor or ground;
  - the corners are its points on its outline, in order around it. A point inside it, such as LUC3D's `origin` node, is not a corner;
  - up is the side of the floor the cameras are on, else the side the walls' other points are on;
  - the height is the median of how far above the floor the walls' other points are. The walls are the planes with 2 or more of the floor's corners. With no such point, the file's `height`, else 200 mm;
  - the clicks are the corners' clicks.

  `pose3d.Cage.FromArena` does this, and LUC3D does the same.
- **Moved cameras move the cage.** A calibration can be moved without anything in front of the cameras moving. LUC3D's Set as New Calibration does this: every camera and every 3D point is moved by p' = R·p + t. To follow it, a reader compares `cameras` with its own cameras, by name, and works out R and t from the first camera in both: R = R_c'ᵀ·R_c, t = R_c'ᵀ·(t_c − t_c'). Every camera in both must then agree: its centre within 1 mm of where the move puts it, and its rotation within 0.1°. With 2 or more cameras in both agreeing, the corners, `up` and the points move by R and t. The clicks don't move: they are pixels. `pose3d.RigidMove` is the rule, and campy-label-pack's `CageNow` and LUC3D's `cageFromProvenance` follow it too.
- **A cage that doesn't fit is refused.** After that, campy checks the cage by its clicks. Its corners, projected into each camera they were clicked in, must land within `reproj_px` + 10 px of their clicks. A cage made on another calibration doesn't, and `campy-live` refuses it ("drawn on another calibration"). So does `campy-live-view`, and `campy-label-pack` leaves it out. After calibrating again, make the cage again.
- **LUC3D's reader takes 4 corners.** Its cage-mirror and view code expects a floor of 4 corners. campy takes 3 or more. `campy-cage --from-luc3d` says so when a floor has more.

## Shared test files

`tests/cage_files/` holds cage files that campy and LUC3D both test against, with what a reader should find in each (`expected.json`). The files cover version 1, a clicked cage, LUC3D-style points and planes, a re-based cage, and one drawn on another calibration ([README](../tests/cage_files/README.md)). campy's `test_cage_files_read_as_expected` checks campy against them, and LUC3D's tests load the same files.

## In LUC3D's Define Planes

LUC3D keeps its Define Planes state in each session's `metadata.lucid` in the project `.slp`. The cage file's version 2 is the same shape:

| cage file | LUC3D |
|---|---|
| `points[i]`: `id`, `name`, `xyz`, `color`, `pin` | `planeNodes[i]`: `id`, `name`, `xyz`, `color`, `pin` |
| `points[i].clicks[camera]` | in `planePlacements` (the view named `camera`), the point whose `n` is the node's `id`: its `xy`. A point that is `derived` (reprojected, never clicked) or `off` in that view is not a click. |
| `planes[i]`: `id`, `name`, `points`, `color` | `planes[i]`: `id`, `name`, `nodeIds`, `color` |
| `planes[i].role` | from the name: floor or ground is the floor, a name with "wall" a wall, lid, top, ceiling or roof the lid |
| `cameras` | the session's calibration (its cameras' `rotation` and `translation`) |

Opening a cage file there means making a node per point and a plane per plane, with a mesh object, "cage", that groups them. Saving one means writing them back, with the box made again from the floor. LUC3D's side of this is its own change: today LUC3D reads the box only. campy writes the other way already, into a `.slp` (below).

### Into a `.slp`, for LUC3D's 3D view

`campy-live-export` and `campy-label-pack` write the cage into their `.slp`'s session as Define Planes state, so LUC3D draws it in its 3D view. LUC3D has read that state since before its cage reader, so luc3d.sleap.ai 1.0.6 draws it as well (`cagefile.WriteLuc3dPlanes`):

- `planeNodes`: a node per point, with its `xyz`, name, id and colour (yellow when the point has none).
- `planes`: a plane per plane, by its nodes, with `edges` once around its outline. A node inside a plane, such as LUC3D's `origin` node, stays on the plane but out of its outline. The floor is `filled` (blue); the walls (orange) are open, so the animals show through them.
- `planeOrigin`: the floor's middle, with the cage's up as its z axis. LUC3D stands its 3D view on it, as Set Origin does, so the animals stand on the floor.
- No `planePlacements`: the clicks are left out, since Define Planes would solve the nodes again from them, and the cage's own `xyz` are what `campy-live` used.

Whatever else the session's `metadata.lucid` holds is kept. `campy-cage --from-luc3d` reads the same cage back from such a `.slp`.

## From a LUC3D project: `campy-cage --from-luc3d`

A cage drawn in LUC3D's Define Planes, from the project `.slp` LUC3D saved, as the calibration's cage file:

```
campy-cage calibration.toml --from-luc3d project.slp
```

- **What to draw in LUC3D.** A plane named floor (or Ground) whose nodes are on the floor's corners, placed in 2 or more views and triangulated. Then a plane for each wall with the floor's two corners and the two above them, which say how high the cage goes. Without walls the cage is 200 mm high.
- **Its world.** It reads the project's nodes in the world of the project's own calibration, which LUC3D keeps in the `.slp`. When that calibration is this one moved (Set as New Calibration), it moves the cage into this one's world. Its corners must then land on their clicks in this calibration's cameras, or it isn't saved: the project was drawn on another calibration.
- **What it writes.** The file is saved beside the calibration, and an earlier one is kept as `.old`. The file has `made: "luc3d"` and LUC3D's nodes and planes as its points and planes. `campy-live` uses it within a second, and `campy-live-view` draws it.
- **Options.** `--session N` reads another session of the project (default 0). `--out` saves the file elsewhere, and `--margin` sets the margin.

On a real LUC3D project of an 8-camera mouse box (a floor and four walls from 9 nodes, clicked in 2 views), the project's own calibration was a rigid move of both calibrations in its folder: the one it was solved from, and the one LUC3D wrote after Set as New Calibration. `--from-luc3d` moved the cage into each. Its 4 corners landed 0.0 px from their clicks in each, 201 mm high. LUC3D's own `parseCampyCage` read both files as they were.

## Example

A cage clicked in two of three cameras, shortened:

```
{
 "kind": "campy cage", "version": 2, "units": "the calibration's (mm)",
 "corners": [[-250.0, -200.0, 0.0], [250.0, -200.0, 0.0], [250.0, 200.0, 0.0], [-250.0, 200.0, 0.0]],
 "up": [0.0, 0.0, 1.0], "height": 200.0, "margin": 30.0,
 "clicks": {"top": [[412.3, 650.1], [868.0, 651.9], [866.2, 372.4], [414.0, 370.8]], "left": [...]},
 "reproj_px": 0.4,
 "points": [
  {"id": 1, "name": "floor 1", "xyz": [-250.0, -200.0, 0.0], "clicks": {"top": [412.3, 650.1], "left": [...]}},
  ...,
  {"id": 5, "name": "top 1", "xyz": [-250.0, -200.0, 200.0]},
  ...
 ],
 "planes": [
  {"id": 1, "name": "floor", "role": "floor", "points": [1, 2, 3, 4]},
  {"id": 2, "name": "wall 1", "role": "wall", "points": [1, 2, 6, 5]},
  ...
 ],
 "cameras": [{"name": "top", "rotation": [3.1, 0.0, 0.0], "translation": [0.0, 30.0, 700.0]}, ...],
 "made": "2026-12-10 10:00:00", "by": "campy-live-view", "calibration": "C:\\campy_data\\calibrations\\calibration.toml"
}
```
