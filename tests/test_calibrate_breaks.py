"""
What a red team found on 29 December 2026 in the first version of the calibration refusal (olinesn/campy#873), each fault's own
reproducer: a promise of campy/calibrate.py (C1 to C8: docs/calibration.md, "When a camera lost a frame, and when a calibration
is refused") that could be made false. The test_held ones passed then too. calibrat3 is test_calibrate_refused's stand-in.
"""

import json, os, shutil

import numpy as np
import pytest

from campy import align, calibrate, match, panel, session
from test_calibrate_refused import Made, Recorded, Refused, Step, VIDEO, WHY, calibrat3, refused # noqa: F401 (calibrat3, refused: fixtures)
from test_match import FPS, All


def Later(folder):
	"""Another recording in the same folder: other arrival times, aligned again."""
	for name in os.listdir(folder):
		path = os.path.join(folder, name, "hosttimes.npy")
		if os.path.isfile(path):
			np.save(path, np.load(path) + 3600 * 10 ** 9)
	align.Run(folder, log=lambda *a: None)


def Names(folder, cameras):
	# session.json, as campy writes the cameras that were to record
	with open(os.path.join(folder, "session.json"), "w") as f:
		json.dump({"cameras": [{"name": c, "folder": c, "calibrationVideo": True} for c in cameras]}, f)


def InStep(opened):
	n = min(len(v) for v in opened.values())
	return len({tuple(v[:n]) for v in opened.values()}) == 1


# ---------------------------------------------------------------- faults

def test_C3_a_camera_that_recorded_nothing_is_missing_from_a_calibration_called_whole(tmp_path, calibrat3):
	root = tmp_path / "calibrations"
	folder = Recorded(root / "2026-12-29_09-00-00_calibration", {"Camera0": All(40), "Camera1": All(40)})
	Names(folder, ["Camera0", "Camera1", "Camera2"]) # Camera2 never opened: no folder
	state, text, _ = Step(folder, calibrat3)
	path = os.path.join(folder, "calibration.toml")
	assert "Camera2" not in open(path).read() if os.path.exists(path) else True
	assert not calibrate.ReadSummary(folder)["ok"] and not os.path.exists(path), \
		"a calibration that lacks Camera2 is ok: {} | {}".format(state, text)


def test_C3_C4_a_failed_calibration_leaves_the_earlier_recordings_toml_in_use_when_the_config_names_the_file(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "calibration", {"Camera0": All(20), "Camera1": All(20)})
	named = os.path.join(folder, "calibration.toml") # live: calibration: <the fixed folder>/calibration.toml
	assert Step(folder, calibrat3)[0] == "done" and session.LiveCalibration(named) == named
	Later(folder)
	calibrat3.fails = "the board was found in no frame of Camera1"
	assert Step(folder, calibrat3)[0] == "failed" and not calibrate.ReadSummary(folder)["ok"]
	check = panel.CalibrationCheck(named)
	assert check[0] == "block", check
	with pytest.raises(session.SessionError):
		session.LiveCalibration(named)


def test_C3_the_same_when_the_earlier_calibration_is_an_older_campys(tmp_path, calibrat3):
	root = tmp_path / "calibrations"
	folder = Recorded(root / "fixed", {"Camera0": All(20), "Camera1": All(20)})
	assert Step(folder, calibrat3)[0] == "done"
	path = os.path.join(folder, calibrate.SUMMARY)
	summary = {k: v for k, v in json.load(open(path)).items() if k not in ("id", "file", "refused", "frame_times_sha256")}
	json.dump(summary, open(path, "w"))
	Later(folder)
	calibrat3.fails = "the board was found in no frame of Camera1"
	assert Step(folder, calibrat3)[0] == "failed"
	check = panel.CalibrationCheck(str(root))
	assert check[0] == "block", check


def test_C5_a_choice_of_the_older_one_outlives_the_next_calibration_of_that_recording(refused, tmp_path, calibrat3):
	shutil.rmtree(refused / "2026-12-29_09-00-00_calibration")
	folder = Recorded(refused / "2026-12-29_09-00-00_calibration", {"Camera0": All(20), "Camera1": All(20)})
	calibrat3.px = {"Camera0": 0.1, "Camera1": 9.0}
	assert Step(folder, calibrat3)[0] == "failed"
	assert calibrate.Main([folder, "--set-aside"]) == 0
	calibrat3.px = {"Camera0": 5.0, "Camera1": 30.0} # campy-session post <folder> --only calibrate, as docs/calibration.md says
	assert Step(folder, calibrat3)[0] == "failed"
	with pytest.raises(calibrate.Refused): # "holds only until the next calibration is made (refused or not)"
		calibrate.Newest(str(refused))


def test_C5_when_the_chosen_older_one_is_gone_a_still_older_one_nobody_chose_is_used(refused):
	assert calibrate.Main([str(refused / "2026-12-29_09-00-00_calibration"), "--set-aside"]) == 0
	assert "2026-12-28" in calibrate.Newest(str(refused))[0]
	shutil.rmtree(refused / "2026-12-28_09-00-00_calibration") # an old recording cleaned up, or moved to a share
	try:
		path, _ = calibrate.Newest(str(refused))
	except calibrate.Refused:
		path = None
	assert path is None, "used by itself: {} | {}".format(path, panel.CalibrationCheck(str(refused)))


@pytest.mark.parametrize("prefix", ["bad_", "refused ", "x"])
def test_C8_a_refused_recordings_folder_renamed_blocks_every_good_calibration_after_it(refused, prefix):
	bad = refused / "2026-12-29_09-00-00_calibration"
	bad.rename(refused / (prefix + bad.name))
	Made(refused, "2026-12-30_09-00-00_calibration", "2026-12-30T09:01:00-05:00") # recorded again, as it said to, and good
	check = panel.CalibrationCheck(str(refused))
	assert check[0] != "block", check


@pytest.mark.parametrize("third", ["never opened", "start unsure", "unconfirmed"])
def test_C1_a_recording_known_to_be_out_of_step_is_calibrated_from_the_recorded_videos(tmp_path, calibrat3, third):
	cameras = {"Camera0": All(60), "Camera1": list(range(4, 61))} # Camera1 began 3 triggers late: campy-align is sure of it
	if third != "never opened":
		cameras["Camera2"] = All(60)
	folder = Recorded(tmp_path / "rec", cameras, aligned=False)
	if third == "never opened":
		Names(folder, ["Camera0", "Camera1", "Camera2"])
	elif third == "start unsure": # its frames arrive half a period later
		path = os.path.join(folder, "Camera2", "hosttimes.npy")
		np.save(path, np.load(path) + int(0.5e9 / FPS))
	else:
		os.remove(os.path.join(folder, "Camera2", "hosttimes.npy"))
	align.Run(folder, log=lambda *a: None)
	said = json.load(open(os.path.join(folder, "alignment.json")))["cameras"]
	assert (said["Camera0"]["first_trigger"], said["Camera1"]["first_trigger"]) == (1, 4)
	if third != "unconfirmed":
		assert not said["Camera0"]["start_unsure"] and not said["Camera1"]["start_unsure"]
	calibrat3.px = dict.fromkeys(cameras, 0.5)
	state, text, _ = Step(folder, calibrat3)
	assert all(InStep(o) for o in calibrat3.opened), "calibrat3 was given videos known to be out of step: {} | {}".format(state, text)


def test_C2_a_refused_calibrations_line_leaves_out_that_a_lost_frame_couldnt_be_told(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(20), "Camera1": All(20)}, aligned=False)
	calibrat3.px = {"Camera0": 0.1, "Camera1": 6.74}
	state, text, _ = Step(folder, calibrat3)
	assert state == "failed" and calibrate.ReadSummary(folder)["frames_untold"]
	assert "couldn't be told" in text or "can't be told" in text, text


def test_C6_a_calibration_toml_a_person_made_is_overwritten_by_a_good_one(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(20), "Camera1": All(20)})
	calibrat3.px = {"Camera0": 0.1, "Camera1": 6.74}
	assert Step(folder, calibrat3)[0] == "failed"
	mine = "# made by hand on calibrat3's page\n[cam_0]\nname = \"Camera0\"\n"
	with open(os.path.join(folder, "calibration.toml"), "w") as f:
		f.write(mine)
	calibrat3.px = None
	assert Step(folder, calibrat3)[0] == "done"
	kept = [n for n in os.listdir(folder) if n.endswith(".toml") and open(os.path.join(folder, n)).read() == mine]
	assert kept, "the person's calibration.toml is in no file of {}".format(sorted(os.listdir(folder)))


@pytest.mark.parametrize("before", ["a good calibration of it", "none"])
def test_C4_a_refusal_whose_summary_cant_be_written_lets_an_older_calibration_in(refused, calibrat3, monkeypatch, before):
	shutil.rmtree(refused / "2026-12-29_09-00-00_calibration")
	folder = Recorded(refused / "2026-12-29_09-00-00_calibration", {"Camera0": All(20), "Camera1": All(20)})
	if before != "none":
		assert Step(folder, calibrat3)[0] == "done"
	calibrat3.px = {"Camera0": 0.1, "Camera1": 9.0}
	real = os.replace

	def Held(src, dst): # as Windows does while another program has the file open, or a disk that has just filled
		if os.path.basename(str(dst)) == calibrate.SUMMARY:
			raise PermissionError(13, "The process cannot access the file because it is being used by another process", str(dst))
		return real(src, dst)
	with monkeypatch.context() as m:
		m.setattr(os, "replace", Held)
		m.setattr("campy.post.REPLACE_WAIT_S", 0)
		try:
			Step(folder, calibrat3)
		except OSError:
			pass # said by the step, as every error of a step is
	try:
		path, _ = calibrate.Newest(str(refused))
	except calibrate.Refused:
		path = None
	assert path is None, "used by itself: {} | {}".format(path, panel.CalibrationCheck(str(refused)))


def test_C4_the_failed_steps_line_is_false_when_the_calibration_made_before_stands(tmp_path, calibrat3):
	root = tmp_path / "calibrations"
	folder = Recorded(root / "2026-12-29_09-00-00_calibration", {"Camera0": All(20), "Camera1": All(20)})
	assert Step(folder, calibrat3)[0] == "done"
	calibrat3.fails = "could not start chrome for calibrat3"
	state, text, _ = Step(folder, calibrat3)
	starts = calibrate.Newest(str(root))[0] is not None
	assert not (starts and "Live tracking won't start with this recording's calibration" in text), text


def test_C1_calibrat3_is_given_another_video_than_the_one_campy_align_judged(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(40), "Camera1": All(40)})
	other = Recorded(tmp_path / "other", {"Camera1": All(40, *range(1, 9))}, aligned=False)
	# A copy a person cut in the video's folder (Windows' name for a copy); metadata.csv names calibration.mp4
	shutil.copy(os.path.join(other, "Camera1", VIDEO), os.path.join(folder, "Camera1", "calibration_images", "calibration - Copy.mp4"))
	calibrat3.px = dict.fromkeys(("Camera0", "Camera1"), 0.5)
	state, text, _ = Step(folder, calibrat3)
	assert all(InStep(o) for o in calibrat3.opened), "frames_in_step {}: {} | {}".format(
		calibrate.ReadSummary(folder)["frames_in_step"], state, text)


def test_C4_a_calibration_stopped_before_it_began_lets_an_older_one_in(refused, calibrat3):
	shutil.rmtree(refused / "2026-12-29_09-00-00_calibration")
	folder = Recorded(refused / "2026-12-29_09-00-00_calibration", {"Camera0": All(20), "Camera1": All(20)})
	state, text, _ = Step(folder, calibrat3, stop=lambda: True) # Ctrl-C or the page's Stop in a step before this one
	assert state == "failed"
	try:
		path, _ = calibrate.Newest(str(refused))
	except calibrate.Refused:
		path = None
	assert path is None, "{} | used by itself: {}".format(text, path)


# ---------------------------------------------------------------- what held

@pytest.mark.parametrize("pause", [3, 3.5, 40.5])
@pytest.mark.parametrize("lost", [(), (7,), (30,)])
def test_held_a_trigger_that_paused_is_no_lost_frame(tmp_path, calibrat3, pause, lost):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(60), "Camera1": All(60, *lost), "Camera2": All(60)}, aligned=False)
	for i in range(3):
		numbers = np.array(All(60, *lost) if i == 1 else All(60))
		wait = (numbers > 20) * (pause + (i - 1) * 0.02) / FPS # each clock rounds a half period its own way
		for name in ("frametimes.npy", "hosttimes.npy"):
			path = os.path.join(folder, "Camera{}".format(i), name)
			times = np.load(path)
			if name == "frametimes.npy":
				times[1] += wait
			else:
				times = times + (wait * 1e9).astype(np.int64)
			np.save(path, times)
	align.Run(folder, log=lambda *a: None)
	state, text, _ = Step(folder, calibrat3)
	assert state == "done" and "couldn't be told" not in text, text
	assert InStep(calibrat3.opened[-1]) and calibrate.ReadSummary(folder)["videos"] == ("matched" if lost else "recorded"), text


def test_held_a_camera_folder_named_otherwise_than_its_camera(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(40), "Camera1": All(40, 5)}, aligned=False)
	os.rename(os.path.join(folder, "Camera1"), os.path.join(folder, "Top view"))
	align.Run(folder, log=lambda *a: None)
	assert Step(folder, calibrat3)[0] == "done" and InStep(calibrat3.opened[-1]) and "Top view" in calibrat3.opened[-1]


def test_held_copies_of_another_recording_in_matched_are_not_used(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(40), "Camera1": All(40, 5)})
	assert Step(folder, calibrat3)[0] == "done"
	other = Recorded(tmp_path / "other", {"Camera0": All(40), "Camera1": All(40, 9)})
	shutil.move(os.path.join(folder, "matched"), os.path.join(other, "matched"))
	assert Step(other, calibrat3)[0] == "done"
	assert calibrat3.opened[-1] == {c: All(40, 9) for c in ("Camera0", "Camera1")}


def test_held_a_project_saved_in_matched_is_kept(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "rec", {"Camera0": All(40), "Camera1": All(40, 5)})
	match.Run(folder, crf=20, log=lambda *a: None)
	project = os.path.join(folder, "matched", "labels.slp")
	open(project, "w").write("mine")
	state, text, _ = Step(folder, calibrat3)
	assert state == "failed" and open(project).read() == "mine", text
	# That says nothing of the recording: "refused: can't be mended, record it again" was the wrong advice, and moved a good
	# calibration made of it before out of use
	assert "labels.slp" in text and "can't be mended" not in text and not os.path.exists(os.path.join(folder, "calibration.toml"))


def test_held_cameras_that_stopped_and_started_apart_and_one_untriggered(tmp_path, calibrat3):
	folder = Recorded(tmp_path / "stops", {"Camera0": All(40), "Camera1": All(31), "Camera2": All(36)})
	assert Step(folder, calibrat3)[0] == "done" and calibrate.ReadSummary(folder)["videos"] == "recorded"
	folder = Recorded(tmp_path / "late", {"Camera0": list(range(3, 41)), "Camera1": list(range(3, 36))})
	assert Step(folder, calibrat3)[0] == "done" and calibrate.ReadSummary(folder)["frames_in_step"] is True
	folder = Recorded(tmp_path / "free", {"Camera0": All(40), "Camera1": All(40), "Camera2": All(40)}, aligned=False)
	path = os.path.join(folder, "Camera2", "metadata.csv")
	text = open(path).read().replace('"Line0"', '"None"')
	open(path, "w").write(text)
	align.Run(folder, log=lambda *a: None)
	state, text, _ = Step(folder, calibrat3)
	assert state == "done" and "couldn't be told: Camera2 isn't on the cameras' trigger" in text


@pytest.mark.parametrize("how", ["relative", "slash", "link"])
def test_held_the_folder_named_in_other_ways(refused, monkeypatch, tmp_path, how):
	where = {"relative": "calibrations", "slash": str(refused) + os.sep, "link": str(tmp_path / "link")}[how]
	os.symlink(refused, tmp_path / "link")
	monkeypatch.chdir(tmp_path)
	with pytest.raises(session.SessionError):
		session.LiveCalibration(where)
	assert panel.CalibrationCheck(where)[0] == "block"
	os.symlink(refused / "2026-12-29_09-00-00_calibration", tmp_path / "current")
	with pytest.raises(session.SessionError):
		session.LiveCalibration(str(tmp_path / "current" / "calibration.toml"))


def test_held_a_summary_with_nan_and_null(tmp_path):
	root = tmp_path / "calibrations"
	folder = Made(root, "2026-11-09_09-00-00", "2026-11-09T09:01:00-05:00", px=(None, float("nan")))
	summary = json.loads((folder / calibrate.SUMMARY).read_text())
	for key in ("file", "refused"):
		summary.pop(key)
	(folder / calibrate.SUMMARY).write_text(json.dumps(summary))
	assert panel.CalibrationCheck(str(root))[0] == "warn"
	assert calibrate.Newest(str(root))[0]
	assert calibrate.Describe(summary) and WHY
