"""
A calibration recording in which a camera lost a frame, and a calibration that isn't good enough (campy/calibrate.py): the
first is calibrated from campy-match's copies, in which frame i is the same trigger in every camera; what can't be mended, or
is over 1 px off by calibrat3's own error, is refused, and live tracking then uses neither it nor, by itself, an older one.

The recordings are aligned and matched by campy-align and campy-match themselves, on videos whose pictures say their own
trigger (tests/test_match.py). calibrat3 needs Chrome, so a stand-in for its page takes its place (Page), which campy drives as
it drives the real one: it reads the videos of the folder it is given as calibrat3 does, frame i with frame i, and its error
is large when those are different triggers.
"""

import datetime, json, os, subprocess, sys, types

import numpy as np
import pytest

from campy import align, calibrate, match, newfiles, panel, post, session
from test_match import All, Camera, Numbers

VIDEO = os.path.join("calibration_images", "calibration.mp4")


class Log:
	def __init__(self):
		self.said = []

	def Say(self, text):
		self.said.append(text)

	def Progress(self, text, fraction):
		self.said.append(text)


def Recorded(root, cameras, aligned=True):
	"""A calibration recording as campy leaves it, its videos in calibration_images/: {camera: the triggers it has a frame for}."""
	for i, (name, triggers) in enumerate(cameras.items()):
		(root / name / "calibration_images").mkdir(parents=True)
		folder = Camera(root / "made", name, triggers, video="calibration.mp4", seed=i)
		os.replace(folder / "calibration.mp4", root / name / VIDEO)
		for path in list(folder.iterdir()):
			os.replace(path, root / name / path.name)
		folder.rmdir()
	(root / "made").rmdir()
	if aligned:
		align.Run(str(root), log=lambda *a: None)
	return str(root)


class Page:
	"""calibrat3's page, as far as campy/calibrate.py drives it (through Playwright)."""

	def __init__(self, stand):
		self.stand, self.names = stand, []

	def on(self, *a):
		pass

	goto = fill = dispatch_event = click = wait_for_selector = lambda self, *a, **k: None

	def set_input_files(self, selector, root):
		if self.stand.fails:
			raise calibrate.CalibrateError(self.stand.fails)
		seen = calibrate.CalibrationVideos(root) # as calibrat3 finds them (loading/folder-loader.js)
		assert os.path.isfile(os.path.join(root, calibrate.BOARD))
		numbers = {name: Numbers(path) for name, path in seen.items()}
		self.stand.opened.append(numbers)
		self.names = names = sorted(seen)
		self.n = min(len(v) for v in numbers.values())
		wrong = {c: any(numbers[c][i] != sorted(numbers[k][i] for k in names)[len(names) // 2] for i in range(self.n)) for c in
			names}
		self.px = self.stand.px or {c: 14.02 if wrong[c] else 0.08 for c in names}

	def evaluate(self, js):
		names = self.names
		if "errorMsg" in js or "__campyBefore = " in js:
			return None
		if "s.totalFrames, fps" in js:
			return {"views": names, "frames": self.n, "fps": 20, "board": {}}
		if "detections.summary(" in js:
			return {"perView": [self.n] * len(names)}
		if "rmsError" in js:
			return [{"rms": 0.5, "used": self.n}] * len(names)
		if "extrinsics.map" in js:
			return [None] * len(names)
		if js.endswith("overall.median"):
			return 0.26
		if js.endswith("reproj.summary"):
			return {"perView": [{"median": self.px[c], "p95": 0.3} for c in names], "overall": {"median": 0.08, "p95": 0.3}}
		if "buildToml" in js:
			return "".join('[cam_{}]\nname = "{}"\n'.format(i, c) for i, c in enumerate(names)) if self.stand.toml is None else \
				self.stand.toml
		if "#logBody" in js:
			return ["done"]
		return True # each of the page's conditions campy waits for


@pytest.fixture
def calibrat3(tmp_path, monkeypatch):
	"""
	A checkout, and its page's stand-in: .opened, the triggers of each run's videos; .px, each camera's error instead of the
	videos'; .toml, the calibration it exports; .fails, what goes wrong as it opens the videos.
	"""
	checkout = tmp_path / "calibrat3"
	checkout.mkdir()
	(checkout / "index.html").write_text("<html></html>")
	(checkout / "server.py").write_text("from http.server import SimpleHTTPRequestHandler as Handler\n")
	stand = types.SimpleNamespace(folder=str(checkout), opened=[], px=None, toml=None, fails=None)

	class Playwright:
		def __enter__(self):
			browser = types.SimpleNamespace(new_page=lambda **k: Page(stand), close=lambda: None)
			return types.SimpleNamespace(chromium=types.SimpleNamespace(launch=lambda **k: browser))

		def __exit__(self, *a):
			return False

	api = types.ModuleType("playwright.sync_api")
	api.sync_playwright = Playwright
	monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
	monkeypatch.setitem(sys.modules, "playwright.sync_api", api)
	return stand


def Step(folder, calibrat3, **options):
	log = Log()
	return (*post.StepCalibrate(folder, {"calibrate": dict(calibrat3=calibrat3.folder)}, log, **options), log.said)


# ------------------------------------------------------------------ a lost frame, mended

def test_after_a_lost_frame_calibrat3_gets_videos_whose_frames_match(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(40), "Camera1": All(40, 5), "Camera2": All(40)})
	state, text, said = Step(folder, calibrat3)
	assert state == "done", text
	assert calibrat3.opened == [{name: All(40, 5) for name in ("Camera0", "Camera1", "Camera2")}]
	assert "from matched copies of the videos, as Camera1 lost 1 frame" in text and any("matched copies" in s for s in said)
	summary = calibrate.ReadSummary(folder)
	assert summary["ok"] and summary["videos"] == "matched" and summary["lost_frames"] == {"Camera1": 1}
	assert os.path.isfile(os.path.join(folder, "calibration.toml"))
	assert calibrate.Describe(summary).endswith("from the matched copies (Camera1 lost 1 frame)")


def test_frames_campy_dropped_and_cameras_that_began_apart_are_mended_too(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "dropped", {"Camera0": All(40), "Camera1": All(40, 7, 8)}, aligned=False)
	times = np.load(os.path.join(folder, "Camera1", "frametimes.npy"))
	times[0] = All(40, 7, 8) # campy numbered the two it dropped
	np.save(os.path.join(folder, "Camera1", "frametimes.npy"), times)
	align.Run(folder, log=lambda *a: None)
	assert Step(folder, calibrat3)[0] == "done" and calibrate.ReadSummary(folder)["lost_frames"] == {"Camera1": 2}
	# No frame is missing in either, by alignment.json's counts, and still frame i is another trigger in Camera1
	folder = Recorded(tmp_path / "apart", {"Camera0": All(40), "Camera1": list(range(4, 41))})
	assert not any(c["missed_by_camera"] or c["dropped_by_campy"] for c in json.load(open(os.path.join(folder,
		"alignment.json")))["cameras"].values())
	state, text, _ = Step(folder, calibrat3)
	assert state == "done" and calibrat3.opened[-1] == {name: list(range(4, 41)) for name in ("Camera0", "Camera1")}


def test_a_whole_recording_is_calibrated_from_its_own_videos(tmp_path, calibrat3):
	# One camera that only stopped earlier too: its frames are the others' first ones
	folder = Recorded(tmp_path / "rec", {"Camera0": All(40), "Camera1": All(37)})
	state, text, _ = Step(folder, calibrat3)
	assert state == "done" and "matched" not in text and not os.path.exists(os.path.join(folder, "matched"))
	assert calibrat3.opened == [{"Camera0": All(40), "Camera1": All(37)}]
	assert calibrate.ReadSummary(folder)["videos"] == "recorded" and calibrate.ReadSummary(folder)["frames_in_step"]


def test_calibrat3_gets_the_video_campy_align_looked_at(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(20), "Camera1": All(20)})
	other = Recorded(tmp_path / "other", {"Camera0": All(20), "Camera1": All(20, 3)})
	os.replace(os.path.join(other, "Camera1", VIDEO), os.path.join(folder, "Camera1", "calibration_images",
		"a-calibration.mp4")) # put beside it by hand: calibrat3 takes the first by name
	assert Step(folder, calibrat3)[0] == "done" and calibrat3.opened == [{"Camera0": All(20), "Camera1": All(20)}]


def test_copies_made_before_are_used_or_made_again(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(40), "Camera1": All(40, 5), "Camera2": All(40)})
	match.Run(folder, leave_out=["Camera2"], log=lambda *a: None) # by hand, without a camera the calibration needs
	assert Step(folder, calibrat3)[0] == "done" and sorted(calibrat3.opened[-1]) == ["Camera0", "Camera1", "Camera2"]
	made = os.path.getmtime(os.path.join(folder, "matched", "matched.json"))
	assert Step(folder, calibrat3)[0] == "done" and os.path.getmtime(os.path.join(folder, "matched", "matched.json")) == made


# ------------------------------------------------------------------ what can't be mended

@pytest.mark.parametrize("why, said", [("stopped", "stopped (Ctrl-C)"), ("stopped, and ffmpeg first", "stopped (Ctrl-C)"),
	("a full disk", "not enough free space"), ("a table of an earlier campy's", "frames.csv")])
def test_copies_that_cannot_be_made_just_now_are_nothing_against_the_recording(tmp_path, calibrat3, monkeypatch, why, said):
	# Each was written down as "refused: can't be mended", and the good calibration.toml made before moved out of use (red team,
	# 1 January 2027)
	folder = Recorded(tmp_path, {"Camera0": All(40), "Camera1": All(40, 11)})
	assert Step(folder, calibrat3)[0] == "done"
	with open(os.path.join(folder, "calibration.toml"), "rb") as f:
		good = f.read()
	options, writing = {}, os.path.join(folder, match.WRITING)
	match.Run(folder, crf=20, force=True, log=lambda *a: None) # others are there since: made again, with force
	if why.startswith("stopped"):
		options["stop"] = lambda: os.path.isdir(writing)
	if why.endswith("ffmpeg first"): # in a terminal Ctrl-C reaches it too
		def ended(*a):
			raise match.MatchError("ffmpeg could not read it")
		monkeypatch.setattr(match, "MakeCopy", ended)
		monkeypatch.setattr(match, "LOOK_EVERY_S", 1e9)
		asked = []
		options["stop"] = lambda: os.path.isdir(writing) and (asked.append(1) or len(asked) > 1)
	if why == "a full disk":
		monkeypatch.setattr(match.shutil, "disk_usage", lambda p: match.shutil._ntuple_diskusage(1, 1, 1e9))
	if why.startswith("a table"): # whether somebody wrote into it isn't known
		path = os.path.join(folder, "matched", "matched.json")
		with open(path) as f:
			made = json.load(f)
		del made["frames_csv_sha256"]
		with open(path, "w") as f:
			json.dump(made, f)
	state, text, _ = Step(folder, calibrat3, **options)
	assert state == "failed" and said in text and "can't be mended" not in text, text
	assert calibrate.Stands(folder)
	with open(os.path.join(folder, "calibration.toml"), "rb") as f:
		assert f.read() == good


def Refused(folder):
	summary = calibrate.ReadSummary(folder)
	assert not summary["ok"] and summary["refused"] and not os.path.exists(os.path.join(folder, "calibration.toml"))
	return summary


def test_more_lost_than_campy_match_takes_out_is_refused(tmp_path, calibrat3, monkeypatch):
	monkeypatch.setattr(match, "MAX_LOST_S", 0.2) # as over 5 s of a longer recording
	folder = Recorded(tmp_path / "rec", {"Camera0": All(40), "Camera1": All(40, *range(5, 15))})
	state, text, _ = Step(folder, calibrat3)
	assert state == "failed" and calibrat3.opened == [] # calibrat3 isn't given frames that don't belong together
	assert text.startswith("refused: Camera1 lost 10 frames, and that can't be mended: no matched copies of the videos could be "
		"made (matching would take 10 of 40 triggers")
	assert "record the calibration again" in text
	Refused(folder)


def test_a_camera_that_stopped_after_its_first_frames_is_refused(tmp_path, calibrat3, monkeypatch):
	# Its few frames are in step, and calibrat3's own error can be small (0.04 to 0.40 px, measured 29 December 2026)
	monkeypatch.setattr(match, "MAX_LOST_S", 0.2)
	folder = Recorded(tmp_path / "rec", {"Camera0": All(40), "Camera1": All(6), "Camera2": All(40)})
	state, text, _ = Step(folder, calibrat3)
	assert state == "failed" and calibrat3.opened == [] and text.startswith("refused: Camera1 lost 34 frames, and that can't be")
	Refused(folder)


def test_a_lost_frame_where_campy_align_isnt_sure_is_refused(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(40), "Camera1": All(40, 5)})
	path = os.path.join(folder, "alignment.json")
	alignment = json.load(open(path))
	alignment["cameras"]["Camera1"]["start_unsure"] = True
	json.dump(alignment, open(path, "w"))
	state, text, _ = Step(folder, calibrat3)
	assert state == "failed" and "Camera1 lost 1 frame" in text and "its first trigger could be off by one" in text
	Refused(folder)


def test_a_camera_that_ran_at_a_rate_of_its_own_is_refused_whatever_its_error(tmp_path, calibrat3):
	# campy-align's own word on it: its frames are other moments, though it lost none that anyone can count
	folder = Recorded(tmp_path / "rec", {name: All(60) for name in ("Camera0", "Camera1", "Camera2")}, aligned=False)
	for name in ("frametimes.npy", "hosttimes.npy"):
		path = os.path.join(folder, "Camera1", name)
		times = np.load(path)
		if name == "frametimes.npy":
			times[1] *= 1.3
		else:
			times = times[0] + ((times - times[0]) * 1.3).astype(np.int64)
		np.save(path, times)
	align.Run(folder, log=lambda *a: None)
	calibrat3.px = {"Camera0": 0.1, "Camera1": 0.1, "Camera2": 0.1}
	state, text, _ = Step(folder, calibrat3)
	assert state == "failed" and calibrat3.opened == [] and "did not keep to the trigger" in text, text
	Refused(folder)


@pytest.mark.parametrize("what", ["no alignment.json", "another recording's"])
def test_when_nobody_can_tell_whether_a_frame_was_lost_the_error_judges_and_it_is_said(tmp_path, calibrat3, what):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(40), "Camera1": All(40)})
	if what == "no alignment.json":
		os.remove(os.path.join(folder, "alignment.json"))
	else:
		times = np.load(os.path.join(folder, "Camera1", "hosttimes.npy"))
		np.save(os.path.join(folder, "Camera1", "hosttimes.npy"), times + 1)
	state, text, _ = Step(folder, calibrat3)
	assert state == "done" and "whether a camera lost a frame couldn't be told" in text
	calibrat3.px = {"Camera0": 0.1, "Camera1": 6.74}
	assert Step(folder, calibrat3)[0] == "failed"
	Refused(folder)


# ------------------------------------------------------------------ the 1 px rule

@pytest.mark.parametrize("px, ok", [(0.3, True), (1.0, True), (1.01, False), (6.74, False), (float("nan"), False)])
def test_a_calibration_over_1_px_is_refused_by_its_worst_camera(tmp_path, calibrat3, px, ok):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(20), "Camera1": All(20), "Camera2": All(20)})
	calibrat3.px = {"Camera0": 0.08, "Camera1": px, "Camera2": 0.09}
	state, text, _ = Step(folder, calibrat3)
	assert state == ("done" if ok else "failed"), text
	assert os.path.isfile(os.path.join(folder, "calibration.toml")) == ok
	assert os.path.isfile(os.path.join(folder, "calibration.refused.toml")) == (not ok) # kept, under a name nothing reads
	if not ok:
		assert "its worst camera, Camera1, is" in Refused(folder)["why"] and text.startswith("refused: its worst camera, Camera1")


def test_a_camera_calibrat3_gives_no_error_for_is_never_taken_for_a_good_one(tmp_path, calibrat3):
	# Seen on real recordings after 30 lost frames: no error for the wrong camera, at most 0.09 px for the others
	folder = Recorded(tmp_path / "rec", {"Camera0": All(20), "Camera1": All(20)})
	calibrat3.px = {"Camera0": 0.09, "Camera1": None}
	state, text, _ = Step(folder, calibrat3)
	assert state == "failed" and text.startswith("incomplete: not calibrated: Camera1") and not calibrate.ReadSummary(folder)["ok"]
	assert not os.path.exists(os.path.join(folder, "calibration.toml"))


def test_a_camera_missing_from_calibrat3s_file_is_noticed_whatever_its_error_says(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(20), "Camera1": All(20)})
	calibrat3.toml = '[cam_0]\nname = "Camera0"\n'
	state, text, _ = Step(folder, calibrat3)
	assert state == "failed" and text.startswith("incomplete: not calibrated: Camera1")
	assert not os.path.exists(os.path.join(folder, "calibration.toml"))


def test_a_camera_that_recorded_nothing_is_not_left_out_without_a_word(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(20), "Camera1": All(20)})
	cameras = [{"name": n, "folder": n, "calibrationVideo": n != "Eye"} for n in ("Camera0", "Camera1", "Camera2", "Eye")]
	with open(os.path.join(folder, "session.json"), "w") as f:
		json.dump({"cameras": cameras}, f)
	state, text, _ = Step(folder, calibrat3)
	assert state == "failed" and "no calibration video of Camera2, which session.json names" in text
	assert not calibrate.ReadSummary(folder)["ok"] and calibrat3.opened == []


def test_a_recording_calibrated_again_and_refused_leaves_no_calibration_toml_to_use(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(20), "Camera1": All(20)})
	assert Step(folder, calibrat3)[0] == "done"
	good = open(os.path.join(folder, "calibration.toml")).read()
	calibrat3.px = {"Camera0": 0.08, "Camera1": 9.0}
	assert Step(folder, calibrat3)[0] == "failed"
	Refused(folder)
	assert open(os.path.join(folder, "calibration.earlier.toml")).read() == good # not deleted
	calibrat3.px = None
	assert Step(folder, calibrat3)[0] == "done" and not os.path.exists(os.path.join(folder, "calibration.refused.toml"))


def test_a_calibration_edited_by_hand_is_set_aside_not_written_over(tmp_path, calibrat3):
	# An earlier run was fine and this one is too, but what is there isn't the earlier run's any more
	folder = Recorded(tmp_path / "rec", {"Camera0": All(20), "Camera1": All(20)})
	path, aside = os.path.join(folder, "calibration.toml"), os.path.join(folder, "calibration.earlier.toml")
	assert Step(folder, calibrat3)[0] == "done" and Step(folder, calibrat3)[0] == "done"
	assert not os.path.exists(aside) # the run's own is replaced
	with open(path, "a") as f:
		f.write("# the scale put right by hand\n")
	edited = open(path).read()
	assert Step(folder, calibrat3)[0] == "done"
	assert open(aside).read() == edited and open(path).read() != edited


def test_a_run_that_fails_leaves_the_calibration_made_of_the_same_recording(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(20), "Camera1": All(20)})
	calibrat3.fails = "could not start chrome for calibrat3"
	state, text, _ = Step(folder, calibrat3)
	assert state == "failed" and "could not start chrome" in text
	assert calibrate.ReadSummary(folder)["why"] == calibrat3.fails and not calibrate.ReadSummary(folder)["refused"]
	calibrat3.fails = None
	assert Step(folder, calibrat3)[0] == "done"
	calibrat3.fails = "could not start chrome for calibrat3"
	assert Step(folder, calibrat3)[0] == "failed" and calibrate.ReadSummary(folder)["ok"]
	times = np.load(os.path.join(folder, "Camera1", "hosttimes.npy")) # another recording in the same folder: not its calibration
	np.save(os.path.join(folder, "Camera1", "hosttimes.npy"), times + 1)
	assert Step(folder, calibrat3)[0] == "failed" and not calibrate.ReadSummary(folder)["ok"]


def test_an_older_campys_calibration_of_the_same_recording_stands_when_a_new_run_fails(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(20), "Camera1": All(20)})
	assert Step(folder, calibrat3)[0] == "done"
	path = os.path.join(folder, calibrate.SUMMARY)
	summary = {k: v for k, v in json.load(open(path)).items() if k not in ("id", "file", "refused", "frame_times_sha256")}
	summary["made"] = "2026-11-09T09:01:00-05:00"
	json.dump(summary, open(path, "w"))
	made = datetime.datetime.fromisoformat(summary["made"]).timestamp()
	for name in ("Camera0", "Camera1"): # recorded a minute before it was calibrated
		for part in (VIDEO, "frametimes.npy", "hosttimes.npy"):
			os.utime(os.path.join(folder, name, part), (made - 60, made - 60))
	calibrat3.fails = "could not start chrome for calibrat3"
	state, text, _ = Step(folder, calibrat3)
	assert state == "failed" and text.endswith("The calibration made of this recording before is still there, and is used")
	assert calibrate.ReadSummary(folder)["ok"] and os.path.isfile(os.path.join(folder, "calibration.toml"))
	os.utime(os.path.join(folder, "Camera1", "hosttimes.npy"), (made + 60, made + 60)) # another recording's, in the same folder
	assert "no calibration: could not start chrome" in Step(folder, calibrat3)[1] and not calibrate.ReadSummary(folder)["ok"]


def test_a_choice_is_of_one_result_though_the_next_is_made_in_the_same_second(tmp_path, calibrat3, monkeypatch):
	root = tmp_path / "calibrations"
	Made(root, "2026-12-28_09-00-00_calibration", "2026-12-28T09:01:00-05:00")
	folder = Recorded(root / "2026-12-29_09-00-00_calibration", {"Camera0": All(20), "Camera1": All(20)})
	monkeypatch.setattr(calibrate, "Stamp", lambda: "2026-12-29T09:01:00-05:00")
	calibrat3.px = {"Camera0": 0.1, "Camera1": 9.0}
	assert Step(folder, calibrat3)[0] == "failed" and calibrate.Main([folder, "--set-aside"]) == 0
	assert "2026-12-28" in calibrate.Newest(str(root))[0]
	assert Step(folder, calibrat3)[0] == "failed"
	with pytest.raises(calibrate.Refused):
		calibrate.Newest(str(root))


# ------------------------------------------------------------------ it fails loudly: live tracking, and the panel

def Made(root, name, made, px=(0.07, 0.09), why=None, **summary):
	"""A calibration recording's folder with the result Calibrate leaves in it."""
	folder = root / name
	for camera in ("Camera0", "Camera1"):
		(folder / camera / "calibration_images").mkdir(parents=True)
		(folder / camera / VIDEO).write_bytes(b"")
	ok = why is None
	record = dict({"schema": 1, "made": made, "ok": ok, "refused": not ok, "file": calibrate.CALIBRATION if ok else
		"calibration.refused.toml", "cameras": {"Camera{}".format(i): {"median_px": e} for i, e in enumerate(px)}}, **summary)
	if why:
		record["why"] = why
	(folder / record["file"]).write_text("[cam_0]\n")
	(folder / calibrate.SUMMARY).write_text(json.dumps(record))
	return folder


WHY = "its worst camera, Camera1, is 14.0 px off by calibrat3's own error, and over 1 px it isn't used"


@pytest.fixture
def refused(tmp_path):
	root = tmp_path / "calibrations"
	Made(root, "2026-12-27_09-00-00_calibration", "2026-12-27T09:01:00-05:00")
	Made(root, "2026-12-28_09-00-00_calibration", "2026-12-28T09:01:00-05:00")
	Made(root, "2026-12-29_09-00-00_calibration", "2026-12-29T09:01:00-05:00", px=(0.1, 14.0), why=WHY)
	return root


def test_live_tracking_starts_with_neither_a_refused_calibration_nor_an_older_one(refused):
	with pytest.raises(session.SessionError) as e:
		session.LiveCalibration(str(refused))
	text = str(e.value)
	assert "2026-12-29_09-00-00_calibration, 29 Dec 9:01 AM) was refused: its worst camera, Camera1, is 14.0 px off" in text
	assert "nor with an older one by itself. Record the calibration again, or choose the older one" in text
	assert os.path.join("2026-12-28_09-00-00_calibration", "calibration.toml") in text and "--set-aside" in text


def test_a_refused_calibration_named_by_its_file_is_refused_too(refused):
	folder = refused / "2026-12-29_09-00-00_calibration"
	for name in ("calibration.toml", "calibration.refused.toml"): # as the config names it (not there), and the refused file
		with pytest.raises(session.SessionError, match="was refused: its worst camera, Camera1, is 14.0 px off"):
			session.LiveCalibration(str(folder / name))
	(folder / "calibration.toml").write_text("[cam_0]\n") # made by hand, from calibrat3's page, and named by a person
	assert session.LiveCalibration(str(folder / "calibration.toml")) == str(folder / "calibration.toml")
	assert calibrate.Newest(str(folder / "calibration.toml"))[1] is None # the summary there isn't about it


def test_campy_session_stops_before_it_makes_or_starts_anything(tmp_path, refused, monkeypatch):
	config = tmp_path / "live.yaml"
	config.write_text(json.dumps({"numCams": 2, "cameraMake": "emu", "videoFolder": str(tmp_path / "videos"), "live": {
		"model": "random", "calibration": str(refused)}}))
	monkeypatch.setattr(session, "CheckLiveEnv", lambda *a, **k: {})
	monkeypatch.setattr(session, "LiveEnvProblem", lambda *a, **k: None)
	s = session.Session(session.Config(str(config)), live_python="python")
	with pytest.raises(session.SessionError, match="was refused"):
		s.Steps()
	assert not (tmp_path / "videos").exists() and s.folder is None


def test_the_panel_stops_the_start_and_offers_the_older_one(refused):
	now = datetime.datetime.fromisoformat("2026-12-29T10:00:00-05:00")
	level, text, action = panel.CalibrationCheck(str(refused), now=now)
	assert level == "block" and action == "older-calibration:2026-12-29_09-00-00_calibration"
	assert "2026-12-29_09-00-00_calibration, 29 Dec 9:01 AM) was refused: its worst camera, Camera1, is 14.0 px off" in text
	assert "Record the calibration again (the Calibration experiment), or use the older one: 2026-12-28_09-00-00_calibration " \
		"(made 28 Dec 9:01 AM" in text


def test_with_no_older_calibration_there_is_nothing_to_choose(tmp_path):
	root = tmp_path / "calibrations"
	Made(root, "2026-12-29_09-00-00_calibration", "2026-12-29T09:01:00-05:00", px=(0.1, 14.0), why=WHY)
	check = panel.CalibrationCheck(str(root))
	assert check[0] == "block" and len(check) == 2 and check[1].endswith("There is no older one to use instead.")
	with pytest.raises(calibrate.CalibrateError, match="there is no older calibration"):
		try:
			calibrate.Newest(str(root))
		except calibrate.Refused as e:
			calibrate.SetAside(e)


def test_a_person_chooses_the_older_one_until_a_new_one_is_made(refused):
	Made(refused, "2026-12-29_10-00-00_calibration", "2026-12-29T10:01:00-05:00", why="not calibrated: Camera1", refused=False)
	older = str(refused / "2026-12-28_09-00-00_calibration" / "calibration.toml")
	with pytest.raises(calibrate.Refused) as e:
		calibrate.Newest(str(refused))
	assert len(e.value.folders) == 2 and "10-00-00_calibration, 29 Dec 10:01 AM) failed: not calibrated: Camera1" in str(e.value)
	assert calibrate.Main([e.value.folders[1], "--set-aside"]) == 1 # not the newest: nothing chosen
	with pytest.raises(calibrate.Refused):
		calibrate.Newest(str(refused))
	assert calibrate.Main([e.value.folders[0], "--set-aside"]) == 0 # both bad ones, in one go
	assert calibrate.Newest(str(refused))[0] == older and session.LiveCalibration(str(refused)) == older
	level, text = panel.CalibrationCheck(str(refused), now=datetime.datetime.fromisoformat("2026-12-28T20:00:00-05:00"))
	assert level == "warn" and "2026-12-29_10-00-00_calibration is newer and can't be used, and this older one was chosen by " \
		"hand" in text
	Made(refused, "2026-12-29_11-00-00_calibration", "2026-12-29T11:01:00-05:00", px=(0.1, 9.0), why=WHY)
	with pytest.raises(calibrate.Refused): # the choice was for those two, not for the next one refused
		calibrate.Newest(str(refused))
	Made(refused, "2026-12-29_12-00-00_calibration", "2026-12-29T12:01:00-05:00")
	assert "2026-12-29_12-00-00" in calibrate.Newest(str(refused))[0]


@pytest.mark.parametrize("what", ["never calibrated", "its calibration.toml gone"])
def test_a_newer_recording_without_a_calibration_stops_the_start_too(tmp_path, what):
	# As when it didn't stop cleanly, so that no step ran after it: the older one was used without a word
	root = tmp_path / "calibrations"
	Made(root, "2026-12-28_09-00-00_calibration", "2026-12-28T09:01:00-05:00")
	newer = Made(root, "2026-12-29_09-00-00_calibration", "2026-12-29T09:01:00-05:00")
	(newer / "calibration.toml").unlink()
	if what == "never calibrated":
		(newer / calibrate.SUMMARY).unlink()
	check = panel.CalibrationCheck(str(root))
	assert check[0] == "block" and check[2:] == ("older-calibration:2026-12-29_09-00-00_calibration",)
	assert "recording (2026-12-29_09-00-00_calibration) has no calibration: " in check[1]
	with pytest.raises(session.SessionError, match="has no calibration"):
		session.LiveCalibration(str(root))
	assert calibrate.Main([str(newer), "--set-aside"]) == 0
	assert "2026-12-28" in calibrate.Newest(str(root))[0]


def test_a_recording_that_never_started_or_has_no_videos_doesnt_stop_live_tracking(tmp_path):
	root = tmp_path / "calibrations"
	older = Made(root, "2026-12-28_09-00-00_calibration", "2026-12-28T09:01:00-05:00")
	(root / "2026-12-29_08-00-00_calibration" / "logs").mkdir(parents=True) # a start that failed before the cameras opened
	refused = Made(root, "2026-12-29_09-00-00_calibration", "2026-12-29T09:01:00-05:00")
	(refused / "calibration.toml").unlink()
	(refused / calibrate.SUMMARY).unlink()
	(refused / "session.json").write_text(json.dumps({"status": "not_started", "end": {"notStarted": {"why": "a camera"}}}))
	assert calibrate.Newest(str(root))[0] == str(older / "calibration.toml")


def test_a_calibration_from_before_the_rule_is_used_and_said_when_over_it(tmp_path):
	root = tmp_path / "calibrations"
	Made(root, "2026-11-09_09-00-00", "2026-11-09T09:01:00-05:00", px=(0.1, 7.2))
	level, text = panel.CalibrationCheck(str(root), now=datetime.datetime.fromisoformat("2026-11-09T16:00:00-05:00"))
	assert level == "warn" and "its worst camera, Camera1, is 7.2 px off, and a new calibration over 1 px would be refused" in text


def test_the_pages_button_chooses_only_the_older_one_it_showed(refused, monkeypatch):
	p = panel.Panel.__new__(panel.Panel)
	p.session = p.wanted = None
	monkeypatch.setattr(panel.Panel, "Live", lambda self: {"calibration": str(refused)})
	monkeypatch.setattr(panel.Panel, "Checks", lambda self: [panel.CalibrationCheck(str(refused))])
	assert "another calibration was refused" in p.OlderCalibration("2026-12-20_09-00-00_calibration")
	assert p.checks[0][0] == "block"
	assert p.OlderCalibration("2026-12-29_09-00-00_calibration") is None and p.checks[0][0] == "warn"
	p.session = object()
	assert "A recording is running" in p.OlderCalibration("2026-12-29_09-00-00_calibration")


@pytest.mark.skipif(not __import__("shutil").which("node"), reason="needs node")
def test_the_page_draws_the_button_and_asks_before_it_chooses(tmp_path):
	from campy import panelpage
	page = panelpage.PAGE
	draw = page[page.index('$("checks").innerHTML = s.checks.map'):]
	draw = draw[:draw.index('.join("");') + len('.join("");')]
	choose = page[page.index("async function olderCalibration"):page.index("async function pauseUpdates")]
	esc = next(line for line in page.splitlines() if line.startswith("function esc("))
	script = tmp_path / "page.mjs"
	script.write_text(esc + """
const box = {}; const $ = () => box, tag = (t, c) => "[" + t + "]", sent = []; let yes = false;
const confirm = () => yes, alert = () => {}, tick = () => {}, post = async (path, body) => { sent.push([path, body]); return null; };
""" + choose + """
const s = {checks: [{level: "block", text: "refused", action: 'older-calibration:a"b'}, {level: "ok", text: "fine", action: null}]};
""" + draw + """
const b = {dataset: {refused: "x"}}; await olderCalibration(b); const before = sent.length; yes = true; await olderCalibration(b);
console.log(JSON.stringify([box.innerHTML, before, sent]));""")
	html, before, sent = json.loads(subprocess.run(["node", str(script)], capture_output=True, text=True, check=True).stdout)
	assert 'data-refused="a&quot;b"' in html and html.count("Use the older one") == 1 and "[stops the start] refused" in html
	assert before == 0 and sent == [["/older-calibration", {"refused": "x"}]]
