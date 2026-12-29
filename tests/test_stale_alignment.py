"""
Another recording's alignment.json, aligned.csv and logs/post.json in the same folder (sessionFolder: false): the cases a red
team found (29 December 2026) that campy-session post took for this recording's, two of them copying it over the other's copy;
and damaged files, which campy-session post and campy-labsync never end in a traceback on.
"""

import io, json, os, shutil

import pytest

from campy import align, copyqueue, labsync, post
from labclock_sim import Board
from test_align import triggered_camera
from test_copyqueue import finished
from test_labsync import SECONDS, cameras, clock, run, slow_recording, start
from test_post import CAMERAS, frame_times, recording, triggered, write_metadata


@pytest.fixture(autouse=True)
def status_dir(tmp_path_factory, monkeypatch):
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path_factory.mktemp("status")))


@pytest.fixture
def rec(tmp_path):
	return tmp_path / "2026-12-20_12-00-00"


def copied(tmp_path):
	"""A recording, copied by the command docs/live-tracking.md gives. (its folder, the share, its copy, its files there)."""
	folder, nas = recording(tmp_path), tmp_path / "nas"
	triggered(folder)
	assert post.Main([str(folder), "--only", "copy", "--to", str(nas)]) == 0
	copy = nas / folder.name
	return folder, nas, copy, {n: (copy / n / "frametimes.npy").read_bytes() for n in CAMERAS}


def second(folder):
	"""Another recording into the same folder, the first one's own files moved away: logs/post.json stays."""
	triggered(folder, missed=[21])
	for path in folder.glob("*/*"): # made an hour later: rsync takes a file of the same size and time for the same file
		if path.parent.name != "logs":
			os.utime(path, (path.stat().st_mtime + 3600,) * 2)


def there(copy):
	return {n: (copy / n / "frametimes.npy").read_bytes() for n in CAMERAS}


# ------------------------------------------------------------------ --only copy goes back to the post.json on disk

def test_only_copy_does_not_take_the_other_recordings_copy_for_this_ones(tmp_path, capsys):
	folder, nas, copy, first = copied(tmp_path)
	second(folder)
	capsys.readouterr()
	code = post.Main([str(folder), "--only", "copy", "--to", str(nas)])
	said = capsys.readouterr().out
	assert "another recording's" in said # it knows
	assert "done already" not in said and code == 1, "the other recording's copy taken for this one's:\n" + said


def test_only_copy_with_force_never_writes_over_the_other_recordings_copy(tmp_path):
	folder, nas, copy, first = copied(tmp_path)
	second(folder)
	post.Main([str(folder), "--only", "copy", "--to", str(nas), "--force"])
	assert there(copy) == first, "this recording was copied over the other's copy"


def test_only_copy_after_a_first_copy_that_failed_never_writes_over_it(tmp_path):
	# No --force: the first recording's copy ended "failed" (a check stopped with Ctrl-C, one file held), its files there
	folder, nas, copy, first = copied(tmp_path)
	state = post.Load(str(folder))
	state["steps"]["copy"]["state"] = "failed"
	post.Save(str(folder), state)
	second(folder)
	post.Main([str(folder), "--only", "copy", "--to", str(nas)])
	assert there(copy) == first, "this recording was copied over the other's copy"


def test_delete_after_verify_does_not_replace_the_other_recordings_copy_and_delete_this_one(tmp_path, monkeypatch):
	# The command of the docs, with --force as campy itself says to add ("add --force to copy and check it again, then delete")
	folder, nas, copy, first = copied(tmp_path)
	second(folder)
	monkeypatch.setattr(post.copycheck, "SameDisk", lambda folder, copy: False) # the share is another disk
	post.Main([str(folder), "--only", "copy", "--to", str(nas), "--force", "--delete-after-verify"])
	assert there(copy) == first, "the other recording's copy replaced; this one's folder here still: {}".format(folder.exists())


def test_a_recording_without_video_is_never_copied_over_the_one_before_it(tmp_path):
	# campy-session's own steps with the panel's Video switch off are copy and run only, so copy is the first step
	folder, nas = recording(tmp_path), tmp_path / "nas"
	triggered(folder)
	settings = {"copy": {"to": str(nas)}}
	assert post.Run(str(folder), settings, only=["align", "copy"])["copy"][0] == "done"
	for name in CAMERAS:
		shutil.rmtree(folder / name)
	(folder / "session.json").write_text(json.dumps({"schema": "campy-session/1", "status": "complete"}))
	(folder / "launcher.json").write_text(json.dumps({"video": False, "no_video_end": {"clean": True}}))
	(folder / "spikeglx").mkdir()
	(folder / "spikeglx" / "g0.bin").write_bytes(b"this one's")
	result = post.Run(str(folder), settings, only=list(post.NO_VIDEO_STEPS))["copy"]
	assert not result[1].startswith("done already"), "{}".format(result)


def test_steps_stopped_before_the_first_leave_no_other_recordings_id_for_the_panels_copy(tmp_path):
	# Ctrl-C (or the page's Stop) before the first step: nothing is saved, and the panel then copies the recording
	folder, nas, copy, first = copied(tmp_path)
	second(folder)
	post.Run(str(folder), {"copy": {}}, stop=lambda: True)
	queue = copyqueue.CopyQueue(say=lambda text: None, out=open(os.devnull, "w"))
	queue.Add(str(folder), str(nas))
	result = finished(queue)["jobs"][0]["state"]
	assert there(copy) == first, "copied over the other's: {}".format(result)


# ------------------------------------------------------------------ the same recording, no camera folder of the same name

def done_once(folder):
	settings = {"run": ["exit 0"]}
	assert post.Run(str(folder), settings, only=["run"])["run"][0] == "done"
	return settings, post.Load(str(folder))["id"]


def same_still(folder, settings, id_):
	again = post.Run(str(folder), settings, only=["run"])["run"]
	assert again[1].startswith("done already") and post.Load(str(folder))["id"] == id_, \
		"the same recording's steps and id forgotten: {}\n{}".format(again, (folder / "logs" / "post.log").read_text())


def test_a_recording_emptied_of_its_cameras_is_refused_its_own_copy_and_nothing_there_is_replaced(tmp_path):
	# It can't be told from a recording without video made in the folder since: refused, said why, rather than copied over
	folder, nas, copy, first = copied(tmp_path)
	for name in CAMERAS:
		shutil.rmtree(folder / name)
	(folder / "notes.txt").write_text("a note")
	result = post.Run(str(folder), {"copy": {"to": str(nas)}}, only=["align", "copy"], force=True)["copy"]
	assert result[0] == "failed" and "already holds another recording's files" in result[1] and there(copy) == first
	assert not (copy / "notes.txt").exists()


def test_a_one_camera_recording_whose_camera_folder_is_renamed_stays_the_same_recording(tmp_path):
	folder = recording(tmp_path)
	triggered(folder)
	shutil.rmtree(folder / "Camera1")
	made = done_once(folder)
	(folder / "Camera0").rename(folder / "top")
	same_still(folder, *made)


def test_camera_folders_that_cannot_be_opened_for_a_moment_leave_the_steps_as_they_are(tmp_path, monkeypatch):
	monkeypatch.setattr(post, "REPLACE_WAIT_S", 0)
	folder = recording(tmp_path)
	triggered(folder)
	made = done_once(folder)
	for name in CAMERAS:
		(folder / name).chmod(0)
	try:
		if os.access(folder / "Camera0", os.X_OK):
			pytest.skip("root")
		post.Run(str(folder), made[0], only=["run"])
	finally:
		for name in CAMERAS:
			(folder / name).chmod(0o755)
	assert post.Load(str(folder))["id"] == made[1], "the same recording's id forgotten"
	assert post.Load(str(folder))["steps"]["run"]["state"] == "done"


# ------------------------------------------------------------------ new cameras, the earlier ones' folders left

def test_new_cameras_beside_the_earlier_recordings_folders_are_another_recording(tmp_path):
	# newfiles allows "a camera folder from a config with other cameraNames": the new recording's files are in Camera2 only
	folder, nas, copy, first = copied(tmp_path)
	(folder / "Camera2").mkdir()
	shutil.copy(folder / "Camera0" / "0.mp4", folder / "Camera2" / "0.mp4")
	write_metadata(folder / "Camera2" / "metadata.csv", framesWritten=40, cameraTrigger="Line3", cameraMake="flir")
	frame_times(folder / "Camera2", frames=40, missed=[21])
	result = post.Run(str(folder), {"copy": {"to": str(nas)}}, only=["align", "copy"])["copy"]
	assert not result[1].startswith("done already"), "{} but Camera2 in the copy: {}".format(result, (copy / "Camera2").exists())


# ------------------------------------------------------------------ frame times that can't be read

def test_frame_times_that_cannot_be_read_never_let_it_copy_over_the_other(tmp_path, monkeypatch):
	folder, nas, copy, first = copied(tmp_path)
	video = (copy / "Camera1" / "metadata.csv").read_bytes()
	second(folder)
	write_metadata(folder / "Camera1" / "metadata.csv", framesWritten=40, cameraTrigger="Line3", cameraMake="flir", note="the second")
	monkeypatch.setattr(post, "REPLACE_WAIT_S", 0)
	bad = folder / "Camera0" / "frametimes.npy"
	bad.chmod(0)
	try:
		if os.access(bad, os.R_OK):
			pytest.skip("root")
		result = post.Run(str(folder), {"copy": {"to": str(nas)}}, only=["align", "copy"], force=True)["copy"]
	finally:
		bad.chmod(0o644)
	assert (copy / "Camera1" / "metadata.csv").read_bytes() == video and there(copy) == first, \
		"it can't tell whose post.json it is, and copied over the other's copy: {}".format(result)


def test_frame_times_that_cannot_be_read_do_not_say_the_other_recordings_copy_is_this_ones(tmp_path, monkeypatch):
	folder, nas, copy, first = copied(tmp_path)
	second(folder)
	monkeypatch.setattr(post, "REPLACE_WAIT_S", 0)
	bad = folder / "Camera0" / "frametimes.npy"
	bad.chmod(0)
	try:
		if os.access(bad, os.R_OK):
			pytest.skip("root")
		result = post.Run(str(folder), {"copy": {"to": str(nas)}}, only=["align", "copy"])["copy"]
	finally:
		bad.chmod(0o644)
	assert result[0] != "done", "{}".format(result)


def test_frame_times_held_leave_the_align_step_done(tmp_path, monkeypatch):
	# The same recording, its frametimes.npy held by another program: what is done stays done (promise 4)
	folder = recording(tmp_path)
	triggered(folder)
	assert post.Run(str(folder), {}, only=["align"])["align"][0] == "done"
	monkeypatch.setattr(post, "REPLACE_WAIT_S", 0)
	held = folder / "Camera0" / "frametimes.npy"
	held.chmod(0)
	try:
		if os.access(held, os.R_OK):
			pytest.skip("root")
		result = post.Run(str(folder), {}, only=["align"])["align"]
	finally:
		held.chmod(0o644)
	assert post.Load(str(folder))["steps"]["align"]["state"] == "done", "align was done, and is now {}".format(result)


# ------------------------------------------------------------------ damaged files, post

@pytest.mark.parametrize("damage", ["deep", "half", "list", "no cameras", "binary", "metadata set", "metadata nul", "metadata long",
	"metadata folder", "metadata half"])
def test_a_damaged_file_never_ends_post_in_a_traceback(tmp_path, damage):
	folder = recording(tmp_path)
	triggered(folder)
	assert post.Run(str(folder), {}, only=["align"])["align"][0] == "done"
	path, meta = folder / "alignment.json", folder / "Camera0" / "metadata.csv"
	text = path.read_text()
	if damage == "metadata folder":
		meta.unlink()
		meta.mkdir()
	elif damage.startswith("metadata"):
		meta.write_bytes({"metadata set": meta.read_bytes() + b'"note","{[]}"\r\n', "metadata nul": meta.read_bytes() + b"\0" * 512,
			"metadata long": meta.read_bytes() + b'"x' + b"y" * 200_000, "metadata half": meta.read_bytes()[:30]}[damage])
	else:
		path.write_bytes({"deep": b"[" * 100_000, "half": text[:len(text) // 2].encode(), "list": b"[]", "no cameras": b"{}",
			"binary": b"\xff\xfe\0\0" * 99}[damage])
	(folder / "launcher.json").write_text(json.dumps({"parts": {"acquire": {"state": "ended", "exit_code": 0}}}))
	post.Run(str(folder), {}, only=["align"], force=False)


# ------------------------------------------------------------------ an earlier campy's post.json

def test_an_older_campys_post_json_is_not_taken_for_this_ones_without_a_word(tmp_path):
	# The first recording's steps by campy 2.14.0 (no frame_times_sha256), campy updated, then the second one
	folder, nas, copy, first = copied(tmp_path)
	state = post.Load(str(folder))
	del state["frame_times_sha256"]
	post.Save(str(folder), state)
	second(folder)
	out = io.StringIO()
	result = post.Run(str(folder), {"copy": {"to": str(nas)}}, only=["align", "copy"], out=out)["copy"]
	assert not result[1].startswith("done already") or "frame times" in out.getvalue() or "can't be told" in out.getvalue(), \
		"{}, and nothing says that it can't be told:\n{}".format(result, out.getvalue())


def test_alignment_json_of_other_frame_times_tells_an_older_post_json_too(tmp_path):
	# post by 2.14.0, then campy-align of this branch on the first recording: alignment.json says that post.json is another's
	folder, nas, copy, first = copied(tmp_path)
	align.Run(str(folder), log=lambda *_: None)
	state = post.Load(str(folder))
	del state["frame_times_sha256"]
	post.Save(str(folder), state)
	second(folder)
	assert align.OtherTimes(str(folder), json.loads((folder / "alignment.json").read_text())) == CAMERAS
	result = post.Run(str(folder), {"copy": {"to": str(nas)}}, only=["copy"])["copy"]
	assert not result[1].startswith("done already"), "{}".format(result)


# ------------------------------------------------------------------ campy-labsync

def test_an_earlier_refusal_is_not_this_ones_when_no_other_camera_tells(rec):
	# The earlier CamA was aligned and CamB refused (40.6 a second). This recording has CamB alone, on every trigger
	slow_recording(rec, {"CamB": 40.6}, ("CamA",))
	align.Run(str(rec), log=lambda *_: None)
	assert json.loads((rec / "alignment.json").read_text())["cameras"]["CamB"]["trigger_check"] == "refused"
	for name in ("CamA", "CamB"):
		shutil.rmtree(rec / name)
	triggered_camera(rec, "CamB", 1, SECONDS * 60 - 1, seed=9)
	b = run(rec)[2]["CamB"]
	assert b["verdict"] != "meets"
	assert "run campy-align" in b["recorder_to_board"]["problem"].lower(), "the reason is another recording's: " + \
		b["recorder_to_board"]["problem"]


@pytest.mark.parametrize("damage", ["deep", "half", "cameras of numbers", "binary", "metadata nul", "metadata long", "metadata folder",
	"metadata half", "metadata set", "metadata gone", "times folder", "times empty", "times half", "times gone"])
def test_damaged_files_never_meet_nor_crash_labsync(rec, damage):
	sync = start(rec)
	clock(rec, sync, Board())
	cameras(rec)
	path, meta, times = rec / "alignment.json", rec / "CamA" / "metadata.csv", rec / "CamA" / "frametimes.npy"
	what, how = damage.split(" ")[0], damage.split(" ")[-1]
	target = {"metadata": meta, "times": times}.get(what, path)
	held = target.read_bytes()
	target.unlink()
	if how == "folder":
		target.mkdir()
	elif how != "gone":
		target.write_bytes({"deep": b"[" * 100_000, "half": held[:len(held) // 2], "numbers": b'{"cameras": {"CamA": 5}}',
			"binary": b"\xff\xfe\0\0" * 99, "nul": held + b"\0" * 512, "long": held + b'"x' + b"y" * 200_000, "empty": b"",
			"set": held + b'"note","{[]}"\r\n'}[how])
	s = run(rec)[2]
	if what != "metadata":
		assert s["CamA"]["verdict"] in ("not verified", "no match")
		assert not (rec / "CamA_labtime.csv").exists() or "fit" not in (rec / "CamA_labtime.csv").read_text()


def test_a_camera_folder_moved_aside_in_the_same_folder(rec):
	# CamA renamed CamA_old within the recording's folder, instead of moved away
	sync = start(rec)
	clock(rec, sync, Board(), seconds=SECONDS + 1)
	cameras(rec)
	kept = (rec / "CamA" / "aligned.csv").read_bytes()
	(rec / "CamA").rename(rec / "CamA_old")
	triggered_camera(rec, "CamA", 1, SECONDS * 60, missed=[21], seed=9)
	(rec / "CamA" / "aligned.csv").write_bytes(kept)
	assert {c["verdict"] for c in run(rec)[2].values()} == {"not verified"}
