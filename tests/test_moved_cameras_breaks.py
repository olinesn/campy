"""
What a red team broke in campy/movedcameras.py and calibrate.Doubt on 30 December 2026, before they were merged: each test
failed then. The gravest: two mice with a wall between them, and good cameras were said to have moved.
"""

import builtins, datetime, json, os

import numpy as np
import pytest

from campy import calibrate, endsummary, live, manifest, movedcameras, pose3d, post, session
from test_cagegrid import write_calibration
from test_calibrate_refused import All, Log, Recorded, calibrat3 # noqa: F401 (calibrat3: a fixture)
from test_calibration_doubt import SHORT, rig # noqa: F401 (rig: a fixture)
from test_moved_cameras import NAMES, SAME_DAY, Blind, Calibrations, Changed, Later, Note, Recording, Rig, Rows, Toml, Turned, Walks
from test_moved_cameras import calibration # noqa: F401 (a fixture)
from test_panel import home # noqa: F401 (home: a fixture)
from test_pose3d import animal


def Found(path, day, place=(), moved=(), one_of=(), n=4, hour=10):
	"""A recording's result, kept as the step keeps it: these in place, moved or one of; of the rest it couldn't tell."""
	result = movedcameras.Untold(NAMES[:n], movedcameras.ANIMALS_PX)
	for name in NAMES[:n]:
		if name in list(place) + list(moved) + list(one_of):
			result["cameras"][name].update(px=1.0 if name in place else 12.0, moved=None if name in one_of else name in moved)
	result.update(told=True, moved=list(moved), one_of=list(one_of), recording="recording {}".format(day),
		recorded="2026-12-{:02d}T{:02d}:00:00-05:00".format(day, hour), sha256=manifest.Sha256(str(path)))
	return movedcameras.Keep(str(path), result)


def Moved(path):
	doubt = calibrate.DoubtOf(path, SAME_DAY)
	return doubt["says"] if doubt else None


# ------------------------------------------------------------------ what is kept beside a calibration

def test_an_older_recording_checked_again_doesnt_bring_back_one_of(tmp_path):
	Calibrations(tmp_path / "calibrations", ("2026-12-09_09-00-00_calibration", Rig(3), {}))
	path = tmp_path / "calibrations" / "2026-12-09_09-00-00_calibration" / "calibration.toml"
	older = Recording(tmp_path, path, ((2, "turned", 2.0),), n=3)
	assert movedcameras.CheckRecording(older)["one_of"] == NAMES[:3] and Moved(path)
	newer = movedcameras.CheckRecording(Recording(tmp_path, path, n=3, **Later)) # the mount was put back
	assert newer["told"] and not newer["one_of"] and Moved(path) is None
	movedcameras.CheckRecording(older) # campy-session post <the older one> --only moved --force
	assert Moved(path) is None, "the older recording, checked again, overruled the newer one: " + Moved(path)


def test_which_recording_is_the_later_one_goes_by_the_time_not_by_its_text(calibration): # noqa: F811
	# The night the clocks went back: 2:10 by winter time is after 2:50 by summer time
	def kept(recorded, moved):
		result = movedcameras.Untold(NAMES[:3], movedcameras.ANIMALS_PX)
		for name in NAMES[:3]:
			result["cameras"][name].update(px=12.0 if name in moved else 1.0, moved=name in moved)
		result.update(told=True, moved=moved, one_of=[], recording=recorded, recorded=recorded, sha256=manifest.Sha256(str(calibration)))
		movedcameras.Keep(str(calibration), result)
		with open(movedcameras.Path(calibration)) as f:
			return json.load(f)["cameras"]["Camera1"]["moved"]
	assert kept("2026-10-25T02:50:00+02:00", ["Camera1"]) is True
	assert kept("2026-10-25T02:10:00+01:00", []) is False # the later one found it in place
	assert kept("2026-10-25T02:55:00+02:00", ["Camera1"]) is False # an older one, checked again, changes nothing


def test_of_a_tracking_that_was_restarted_the_longest_log_is_checked(tmp_path, calibration, monkeypatch): # noqa: F811
	folder, checked = Recording(tmp_path, calibration), []
	rows = np.load(folder / "campy-live.npy")
	np.save(folder / "campy-live.part2.npy", rows[:5]) # started again just before the end
	real = movedcameras.Checked
	monkeypatch.setattr(movedcameras, "Checked", lambda log, *a, **k: checked.append(os.path.basename(str(log))) or real(log, *a, **k))
	assert movedcameras.CheckRecording(folder, keep=False)["told"] and checked == ["campy-live.npy"]


@pytest.mark.parametrize("a, b", [(1, 3), (0, 4)])
def test_two_that_moved_are_each_measured_by_the_cameras_that_didnt(a, b):
	# Each moved less than what leaves a view out of the 3D (DROP_PX): judged by each other too, each pulls the other's 3D along
	was, there = Rig(5), lambda c: Turned(c, 0.8)
	now, x = Changed(was, {a: there, b: there}), Roams(400, 1)
	found = movedcameras.Checked(Rows(now, x, noise=1.0), was)
	assert found["moved"] == [NAMES[a], NAMES[b]], found
	for c in (a, b):
		true = np.hypot(*np.median((now[c].Project(x[::10].reshape(-1, 3)) - was[c].Project(x[::10].reshape(-1, 3))), axis=0))
		assert abs(found["cameras"][NAMES[c]]["px"] - true) < 0.5, (NAMES[c], found["cameras"][NAMES[c]], true)


def test_a_camera_among_one_of_stays_until_something_finds_it_in_place(calibration): # noqa: F811
	Found(calibration, 10, one_of=NAMES[:6], n=6)
	Found(calibration, 11, one_of=NAMES[:5], n=6) # Camera5 had too few animals
	Found(calibration, 12, place=NAMES[:5], n=6) # and again
	assert Moved(calibration), "Camera5 was one of those that moved, no recording since could judge it, and nothing says so"


def test_one_of_is_cleared_camera_by_camera(calibration): # noqa: F811
	Found(calibration, 10, one_of=NAMES[:4])
	Found(calibration, 11, place=NAMES[:3]) # Camera3 had too few animals
	Found(calibration, 12, place=NAMES[1:4]) # Camera0 had
	assert Moved(calibration) is None, "every camera was found in place since, and still: " + Moved(calibration)


def test_a_file_that_cant_be_read_for_a_moment_loses_nothing(calibration, monkeypatch): # noqa: F811
	# On Windows, a virus scanner or a backup that has it open: PermissionError. (Replacing it is tried again: ReplaceRetry)
	Found(calibration, 10, place=NAMES[:3], moved=[NAMES[3]])
	real, refused = builtins.open, []
	def Held(file, *args, **kwargs):
		if str(file) == movedcameras.Path(calibration) and not refused:
			refused.append(file)
			raise PermissionError(13, "Permission denied", str(file))
		return real(file, *args, **kwargs)
	with monkeypatch.context() as m:
		m.setattr(builtins, "open", Held)
		unkept = Found(calibration, 11, place=NAMES[:3]) # it couldn't judge Camera3
	assert refused
	assert unkept or Moved(calibration), "Camera3 had moved, the newer recording couldn't judge it, and the warning is gone"


def test_a_file_that_cant_be_read_at_all_is_never_written_over(calibration, monkeypatch): # noqa: F811
	Found(calibration, 10, place=NAMES[:3], moved=[NAMES[3]])
	before, real = open(movedcameras.Path(calibration)).read(), builtins.open
	def Held(file, *args, **kwargs):
		if str(file) == movedcameras.Path(calibration):
			raise PermissionError(13, "Permission denied", str(file))
		return real(file, *args, **kwargs)
	with monkeypatch.context() as m:
		m.setattr(builtins, "open", Held)
		m.setattr(post, "REPLACE_WAIT_S", 0)
		assert "can't be read just now (Permission denied)" in Found(calibration, 11, place=NAMES[:4])
		assert "can't be told" in Moved(calibration)
	assert open(movedcameras.Path(calibration)).read() == before


def test_after_a_damaged_file_each_camera_that_no_recording_judged_is_said(calibration): # noqa: F811
	Found(calibration, 10, place=NAMES[:3], moved=[NAMES[3]])
	with open(movedcameras.Path(calibration), "wb") as f:
		f.write(b"\0" * 300) # a power cut
	assert "can't be told" in Moved(calibration)
	Found(calibration, 11, place=NAMES[:3])
	assert "calibration.moved.json said of Camera3 was lost when it was damaged" in Moved(calibration)
	Found(calibration, 12, place=NAMES[:2], moved=[NAMES[2]])
	assert "Camera2: 12 px off" in Moved(calibration) and "Of others it can't be told: what" in Moved(calibration)
	Found(calibration, 13, place=NAMES[:4])
	assert Moved(calibration) is None


def test_a_move_that_isnt_kept_because_the_clock_was_ahead_is_said(calibration): # noqa: F811
	# A computer that also boots into Linux: Windows takes the clock's UTC for local time, five hours ahead, until it asks the network
	assert Found(calibration, 10, place=NAMES[:4], hour=18) is None # it was 1 PM
	unkept = Found(calibration, 10, place=NAMES[:3], moved=[NAMES[3]], hour=14) # an hour later, the clock set right
	assert unkept or Moved(calibration), "the newest recording found that Camera3 moved, and neither it nor the next start says so"


# ------------------------------------------------------------------ the yes at Start

def test_a_check_that_clears_a_reason_doesnt_stop_the_start_it_was_said_yes_to(rig, monkeypatch): # noqa: F811
	p, root = rig
	path = root / "2026-12-29_09-00-00_calibration" / "calibration.toml"
	Note(path, moved=["Camera1"])
	p.checks = p.Checks()
	yes = p.Status()["calibration_doubt"]
	assert [r["kind"] for r in yes["reasons"]] == ["moved", "board"]
	assert p.Start({"calibration_ok": yes["id"]}) is None
	Note(path, recorded="2026-12-29T11:00:00-05:00") # a check that ends now: every camera is in place
	monkeypatch.setattr(session, "LivePython", lambda live: ("python", "here"))
	def Folder(self): # as far as this test goes
		raise session.SessionError("far enough")
	monkeypatch.setattr(session.Session, "MakeFolder", Folder)
	p.Record()
	assert p.error == "far enough", "the only doubt left was said yes to, and the recording was stopped: " + p.error


def test_a_yes_covers_the_reasons_it_was_given_for_and_no_other():
	def Doubt(moved=(), one_of=(), unread=None, short=False, age=None, id="2026-12-09T09:00:00+01:00"): # (an older campy's: a +)
		entry = {"px": 12.0, "recorded": "2026-12-10T17:29:15-05:00"}
		known = {"moved": dict.fromkeys(moved, entry), "one_of": dict(entry, cameras=list(one_of)) if one_of else None, "unread": unread}
		return calibrate.Doubt({"id": id, "coverage": SHORT if short else None}, "c.toml", known if moved or one_of or unread else None, age)
	board, both = Doubt(short=True), Doubt(["A", "B+age"], short=True)
	yes = lambda a, b: calibrate.SaidYes(a["id"], b)
	assert yes(both, both) and yes(both, board) and yes(both, Doubt(["A"])) and yes(both, Doubt(["B+age"], short=True))
	assert not yes(both, Doubt(["A"], age=30)) and not yes(Doubt(["B+age"]), Doubt(age=30)), "a camera's name taken for a reason"
	assert not yes(board, both) and not yes(Doubt(["A"]), Doubt(["A", "B+age"])) and not yes(Doubt(age=30), board)
	assert not yes(Doubt(one_of=["A", "C"]), Doubt(["A"])) and yes(Doubt(one_of=["A", "C"]), Doubt(one_of=["C"]))
	assert not yes(Doubt(["A"]), Doubt(["A"], unread="lost")) and yes(Doubt(["A"], unread="lost"), Doubt(["A"]))
	assert not yes(both, Doubt(["A"], id="another")) and not any(calibrate.SaidYes(no, board) for no in (None, "", True, 3, "2026-12-09T09"))


# ------------------------------------------------------------------ the calibration's age

def test_an_old_recording_calibrated_again_today_is_as_old_as_its_recording(tmp_path, calibrat3): # noqa: F811
	# After calibrat3 was mended or installed, or by hand with --force: the cameras are as they were when the board was filmed
	folder = Recorded(tmp_path / "2026-12-03_09-00-00_calibration", {name: All(20) for name in NAMES[:3]})
	calibrat3.toml = Toml(Rig(3))
	assert post.StepCalibrate(folder, {"calibrate": {"calibrat3": calibrat3.folder}}, Log())[0] == "done"
	path = os.path.join(folder, "calibration.toml")
	made = calibrate.Time(calibrate.ReadSummary(folder)["made"])
	doubt = calibrate.DoubtOf(path, max(made, datetime.datetime.fromisoformat("2026-12-30T12:00:00-05:00")) + datetime.timedelta(minutes=5))
	assert doubt and doubt["kind"] == "age", "the cameras were filmed 27 days ago, and the start isn't asked about it"


def test_a_calibration_put_there_by_hand_doesnt_go_by_the_summary_of_the_one_before(calibration): # noqa: F811
	summary = json.loads((calibration.parent / calibrate.SUMMARY).read_text())
	(calibration.parent / calibrate.SUMMARY).write_text(json.dumps(dict(summary, toml_sha256=manifest.Sha256(str(calibration)))))
	later = SAME_DAY + datetime.timedelta(days=15)
	before = calibrate.DoubtOf(calibration, later)
	write_calibration(str(calibration), Rig(4)[::-1]) # exported from calibrat3's page into the same folder, an hour ago
	os.utime(calibration, ((later - datetime.timedelta(hours=1)).timestamp(),) * 2)
	doubt = calibrate.DoubtOf(calibration, later)
	assert doubt is None or doubt["id"] != before["id"], "a yes to the calibration before is taken for this one, an hour old: " + doubt["says"]


# ------------------------------------------------------------------ damaged files

def test_an_empty_log_doesnt_fail_the_step(tmp_path, calibration): # noqa: F811
	folder = tmp_path / "rec"
	folder.mkdir()
	(folder / "campy-live.npy").write_bytes(b"") # a power cut before the disk had any of it: a file of no bytes is what's left
	(folder / "campy-live-session.json").write_text(json.dumps({"written": {"start": "2026-12-10T17:29:20-05:00"}, "calibration":
		dict(manifest.FileRecord(str(calibration), text=True), cameraNames=NAMES[:4])}))
	try:
		state, text = post.StepMoved(str(folder), {}, Log())
	except Exception as e: # (post.Run says "failed" of it)
		state, text = "failed", "{}: {}".format(type(e).__name__, e)
	assert state == "skipped" and "can't be told" in text, "" + text


def Edited(path, change):
	note = json.loads(open(movedcameras.Path(path)).read())
	change(note["cameras"])
	with open(movedcameras.Path(path), "w") as f:
		json.dump(note, f)


def Emptied(cameras):
	cameras.clear()


def OneLeft(cameras): # a person took out those whose mounts they had checked
	cameras.pop("Camera0")


def AWord(cameras):
	cameras["Camera0"]["moved"] = "no"


def NoSize(cameras):
	cameras["Camera0"].update(moved=True, px=None)


@pytest.mark.parametrize("change, says", [(Emptied, None), (OneLeft, "Camera1 may have moved: 12 px off in the recording of 29 Dec "
	"10:30 AM."), (AWord, "can't be told"), (NoSize, "can't be told")])
def test_a_file_edited_by_hand_breaks_nothing(rig, tmp_path, change, says): # noqa: F811
	p, root = rig
	path = root / "2026-12-29_09-00-00_calibration" / "calibration.toml"
	Note(path, one_of=["Camera0", "Camera1"])
	Edited(path, change)
	p.checks = p.Checks()
	doubt = p.Status()["calibration_doubt"]
	assert [r["kind"] for r in doubt["reasons"]] == ([] if says is None else ["moved" if change is OneLeft else "unread"]) + ["board"]
	assert says is None or says in doubt["says"], doubt["says"]


@pytest.mark.parametrize("change", [Emptied, OneLeft, AWord, NoSize])
def test_nor_does_it_cost_the_recording_its_record(tmp_path, calibration, change): # noqa: F811
	Found(calibration, 10, one_of=NAMES[:4])
	Edited(calibration, change)
	assert Recording(tmp_path, calibration, sets=5) # (it reads campy-live-session.json)


# ------------------------------------------------------------------ what each camera could see

def Filmed(there, X, sees, noise=3.0, bias=None):
	"""
	campy-live's rows of the body points X (sets, animals, 15, 3), as test_moved_cameras' Rows, where sees(camera, an animal's
	points) says whether anything stands between them, and bias {camera: px to the side}: tracked by campy's own Tracker.
	"""
	sets, n = X.shape[:2]
	rng, tracker = np.random.default_rng(1), pose3d.Tracker(Rig(len(there)), n_animals=n)
	rows = np.zeros(sets, live.RowType(len(there), n + 1, 15, n))
	for s in range(sets):
		found = np.full((len(there), n + 1, 15, 2), np.nan)
		for c, camera in enumerate(there):
			shown = [i for i in rng.permutation(n) if rng.random() >= 0.05 and sees(c, X[s, i])]
			for slot, i in enumerate(shown):
				found[c, slot] = camera.Project(X[s, i]) + rng.normal(0, noise, (15, 2)) + [(bias or {}).get(c, 0), 0]
				found[c, slot][rng.random(15) < 0.1] = np.nan
		scores = np.where(np.isfinite(found[..., 0]), 0.8, np.nan)
		poses = tracker.Update(found, scores, frame=s + 1)
		row = rows[s]
		row["frame"], row["keypoints"], row["peak_vals"] = s + 1, found, scores
		row["points3d"], row["members"], row["n_views"] = poses.points3d, poses.members, poses.n_views
	return rows


def Blocked(cameras, low, high):
	"""sees, for Filmed: whether at least 8 of an animal's 15 points aren't behind an opaque box (its corners low, high)."""
	def sees(c, x):
		start = cameras[c].center
		with np.errstate(all="ignore"):
			t = np.stack([(np.array(corner) - start) / (x - start) for corner in (low, high)])
		enter, leave = t.min(0).max(1), t.max(0).min(1)
		return ((enter > leave) | (enter >= 1)).sum() >= 8
	return sees



def test_every_camera_in_place_and_not_kept_is_said(tmp_path, calibration, monkeypatch): # noqa: F811
	# docs/calibration.md: "all is well. If the camera has been put back where it was, the yellow box goes away"
	movedcameras.CheckRecording(Recording(tmp_path, calibration, ((2, "turned", 2.0),)))
	write = calibrate.WriteJson
	def Write(path, content): # the calibrations' folder can be read only (a share, another user's), or it is away for a moment
		if path == movedcameras.Path(calibration):
			raise PermissionError(13, "Permission denied", path)
		write(path, content)
	monkeypatch.setattr(calibrate, "WriteJson", Write)
	state, text = post.StepMoved(str(Recording(tmp_path, calibration, **Later)), {}, Log())
	assert Moved(calibration) and state == "done" and text.startswith("4 of 4 cameras are where"), text
	assert "written" in text or "next start" in text, "the box stays, and nothing says why: " + text


def test_a_calibration_that_saw_too_little_isnt_said_to_have_it_right(tmp_path):
	Calibrations(tmp_path, ("2026-11-09_17-00-00", Rig(4), {}), ("2026-11-10_17-00-00", Changed(Rig(4), {1: lambda c: Turned(c, 1)}),
		{"coverage": SHORT}))
	text = calibrate.MovedText(calibrate.MovedSince(str(tmp_path / "2026-11-10_17-00-00")))
	assert "this one may have seen too little of the board" in text
	assert "This calibration has it right" not in text, "it may be this calibration's own error, and it is said to be right: " + text


def test_a_camera_knocked_away_from_the_box_is_yellow(tmp_path, calibration): # noqa: F811
	folder = Recording(tmp_path, calibration)
	os.remove(folder / "campy-live.npy")
	log = live.Log(str(folder / "campy-live.npy"), 4, 3, 15, 30, animals3d=2)
	Rows(Rig(4), Walks(300, 2), change=Blind, log=log) # it looks at the wall: no animal, in any of the hundreds it should see
	log.Close()
	details = {}
	state, text = post.StepMoved(str(folder), {}, Log(), details=details)
	assert state == "done" and details == {"level": "warn"} and text.startswith("3 of 4 cameras are where the calibration has them"), text
	assert "Camera3 found next to none of the animals that should be in its picture: look at its video." in text, text
	assert "not judged" not in text and any("Camera3 found next to none" in line["text"] for line in
		endsummary.Summary(str(folder))["lines"])
	assert Moved(calibration) is None # it can't be said that it moved


def test_another_picture_size_is_known_after_campy_live_crashed_too(tmp_path, calibration): # noqa: F811
	# As test_a_camera_recorded_at_another_picture_size_is_left_out, but the longest log is of a campy-live that crashed before its
	# summary; the one started again says in its own that Camera2's pictures are of another size
	folder = Recording(tmp_path, calibration, ((2, "turned", 2.0),))
	summary = json.loads((folder / "campy-live.json").read_text())
	os.remove(folder / "campy-live.json")
	(folder / "campy-live.part2.json").write_text(json.dumps(dict(summary, calibration_size_mismatch=[{"camera": "Camera2"}])))
	np.save(folder / "campy-live.part2.npy", np.load(folder / "campy-live.npy")[:50])
	result = movedcameras.CheckRecording(folder)
	assert not result["moved"], "Camera2 was recorded at another picture size, and it is said to have moved: {}".format(result["moved"])


def Walled(n, high, moves=None, seed=3):
	"""Two mice, a side of the box each, with what each camera sees worked out: all of an animal that isn't behind the wall."""
	cameras, X = Changed(Rig(n), moves or {}), Walks(300, 2, seed=seed) * [0.45, 1, 1]
	X[:, 0, :, 0] += 100
	X[:, 1, :, 0] -= 100
	return movedcameras.Checked(Filmed(cameras, X, Blocked(cameras, (-3, -250, 0), (3, 250, high))), Rig(n))


@pytest.mark.parametrize("n, high", [(4, 100), (4, 200), (4, 300), (6, 200), (6, 300), (8, 200), (8, 300)])
def test_a_wall_between_two_mice_moves_no_camera(n, high):
	# A mouse that the wall hides from a camera was compared with the one on its other side
	found = Walled(n, high)
	assert not found["moved"] and not found["one_of"] and not found["blind"], (found["moved"], found["one_of"], {name: camera["px"]
		for name, camera in found["cameras"].items()})
	assert all(camera["px"] < 3 for camera in found["cameras"].values() if camera["px"] is not None), found


@pytest.mark.parametrize("n, high", [(6, 200), (8, 200), (8, 300)])
def test_nor_does_it_hide_one_that_moved(n, high):
	found = Walled(n, high, {2: lambda c: Turned(c, 1.0)})
	assert found["moved"] == ["Camera2"], found


def Roams(sets, seed, low=(-180, -180), high=(180, 180)):
	"""An animal's body points (sets, 1, 15, 3), walking from one random place between low and high (mm) to the next."""
	rng, out = np.random.default_rng(seed), np.empty((sets, 1, 15, 3))
	at, to = rng.uniform(low, high), rng.uniform(low, high)
	for s in range(sets):
		if np.linalg.norm(to - at) < 8:
			to = rng.uniform(low, high)
		step = to - at
		at = at + step * min(1, rng.uniform(2, 14) / max(np.linalg.norm(step), 1e-9))
		out[s, 0] = animal(np.array([*at, rng.uniform(0, 5)]), np.arctan2(step[1], step[0]))
	return out


def Housed(n, v, wide, high, moves=None, roaming=1, sets=500, inside=1, seed=0):
	"""An opaque house in the corner nearest to camera v, its open side to it: animals in it that v alone sees, the others round it."""
	cameras, half = Changed(Rig(n), moves or {}), wide / 2
	mid = np.sign(Rig(n)[v].center[:2]) * (200 - half)
	X = np.concatenate([Roams(sets, seed + i) for i in range(roaming)] + [Roams(sets, seed + 9 + i, mid - half + 25, mid + half - 25) for i in
		range(inside)], 1)
	X = X[~(np.abs(X[:, :roaming, :, :2].mean(2) - mid) < half + 20).all(2).any(1)]
	behind = Blocked(cameras, (*(mid - half), 0), (*(mid + half), high))
	sees = lambda c, x: c == v if (np.abs(x[:, :2].mean(0) - mid) < half).all() else behind(c, x)
	return movedcameras.Checked(Filmed(cameras, X, sees), Rig(n))


@pytest.mark.parametrize("n, v, wide, high, roaming", [(4, 2, 200, 130, 1), (4, 0, 200, 200, 1), (6, 2, 200, 200, 1), (8, 5, 200, 200, 1),
	(8, 6, 200, 130, 1), (6, 4, 250, 200, 1), (8, 2, 200, 200, 2)])
def test_an_animal_in_a_house_isnt_taken_for_the_one_that_the_house_hides(n, v, wide, high, roaming):
	# Camera v sees the one in the house, which has no place in 3D (no other camera does), where it can't see the other: it was
	# said to have moved, by 6 to 127 px. Too seldom in sight of the other, and it isn't judged
	found = Housed(n, v, wide, high, roaming=roaming)
	assert found["told"] and not found["moved"] and not found["one_of"], (found["moved"], found["one_of"], found["cameras"][NAMES[v]])
	assert found["cameras"][NAMES[v]]["moved"] is False or found["cameras"][NAMES[v]]["views"] < movedcameras.MIN_VIEWS


@pytest.mark.parametrize("n, v, wide, seed", [(4, 2, 200, 0), (6, 2, 160, 1), (8, 5, 200, 2), (5, 0, 250, 3)])
def test_nor_is_one_of_two_in_the_house(n, v, wide, seed):
	# With two finds the nearer one seemed to go along with the animal outside
	found = Housed(n, v, wide, 200, inside=2, sets=700, seed=100 * seed)
	assert found["told"] and not found["moved"] and not found["one_of"], (found["moved"], found["one_of"], found["cameras"][NAMES[v]])


def Placed(c, at): # camera c with its own lens, on the mount of camera at
	return pose3d.Camera(c.name, c.K, c.dist, at.R, at.t, c.size)


def Round(c, degrees): # carried round the box's middle, looking at it as before
	turn = pose3d.Rodrigues(np.radians(degrees) * np.array([0, 0, 1.0]))
	return pose3d.Camera(c.name, c.K, c.dist, c.R @ turn.T, c.t, c.size)


@pytest.mark.parametrize("there", [lambda c: Turned(Turned(c, 90, (0, 0, 1)), 5), lambda c: Turned(Turned(c, 180, (0, 0, 1)), 5),
	lambda c: Round(c, 90), lambda c: Round(c, 180)], ids=["a quarter turn round on its mount", "upside down", "carried a quarter round",
	"on the other side"])
def test_a_camera_put_back_another_way_round_has_moved(there):
	# What it finds goes another way in its picture than the animal should: that was taken for another animal
	assert movedcameras.Checked(Rows(Changed(Rig(4), {2: there}), Roams(500, 1)), Rig(4))["moved"] == ["Camera2"]


def test_two_animals_arent_mixed_up_in_a_camera_that_moved_a_little():
	# Moved by about as much as a find may be off its animal's place (DROP_PX): of two animals, one is often taken to be in its place
	# and the other not. The one in its place was then held against the other's find, and nearly half of the views were thrown away
	# (319 left of these 577). Of 1,000 random rigs, two lost a camera that had moved so
	x = np.concatenate([Roams(300, 1), Roams(300, 2)], 1)
	found = movedcameras.Checked(Rows(Changed(Rig(6), {1: lambda c: Turned(c, 1.3)}), x), Rig(6))
	assert found["moved"] == ["Camera1"] and found["cameras"]["Camera1"]["views"] > 500, found["cameras"]["Camera1"]


@pytest.mark.parametrize("round", [False, True], ids=["turned by a degree", "upside down too"])
def test_a_few_finds_far_off_dont_hide_a_camera_that_moved(round):
	# What a few false finds, or the lens's formula far outside the picture, put thousands of pixels away pulled the line to them
	there = lambda c: Turned(Turned(c, 180, (0, 0, 1)) if round else c, 1.5)
	rows = Rows(Changed(Rig(4), {2: there}), Roams(500, 1))
	rows["keypoints"][::40, 2] *= 50
	assert movedcameras.Checked(rows, Rig(4))["moved"] == ["Camera2"]


@pytest.mark.parametrize("n, a, b", [(5, 0, 2), (6, 3, 0), (8, 4, 0)])
def test_two_cameras_that_changed_places_have_moved(n, a, b):
	was = Rig(n)
	found = movedcameras.Checked(Rows(Changed(was, {a: lambda c: Placed(c, was[b]), b: lambda c: Placed(c, was[a])}), Roams(500, 1)), was)
	assert {NAMES[a], NAMES[b]} <= set(found["moved"]) | set(found["one_of"]), found


@pytest.mark.parametrize("n, v", [(4, 2), (6, 4), (8, 5)])
@pytest.mark.parametrize("degrees", [1, 5])
def test_nor_does_the_house_hide_a_camera_that_moved(n, v, degrees):
	# (on paths on which it sees the other animal often enough to be judged: in MIN_VIEWS places)
	found = Housed(n, v, 200, 130, {v: lambda c: Turned(c, degrees)}, sets=1000, seed=50)
	assert found["moved"] == [NAMES[v]] and found["cameras"][NAMES[v]]["views"] >= movedcameras.MIN_VIEWS


@pytest.mark.parametrize("known, by_file", [(True, True), (True, False), (False, True)])
def test_the_yellow_step_and_the_file(tmp_path, calibration, known, by_file): # noqa: F811
	# The level is the newest run's, also when it is done again; a yes is the same, by its file or by its folder
	folder = Recording(tmp_path, calibration, ((2, "turned", 2.0),) if known else ())
	(folder / "logs").mkdir(exist_ok=True)
	levels = {}
	post.Run(str(folder), {}, only=["moved"], force=True, levels=levels, keep_awake=False)
	assert levels == ({"moved": "warn"} if known else {}) and post.Load(str(folder))["steps"]["moved"].get("level") == levels.get("moved")
	again = {}
	post.Run(str(folder), {}, only=["moved"], force=False, levels=again, keep_awake=False)
	late = SAME_DAY + datetime.timedelta(days=9)
	a, b = calibrate.DoubtOf(calibration, late, by_file=by_file), calibrate.DoubtOf(calibration, late)
	assert a["id"] == b["id"] and (calibrate.BY_FILE in a["todo"]) == by_file and ("tightens" in a["todo"]) == known
