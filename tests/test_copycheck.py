"""A recording's copy checked byte for byte, and the recording deleted here only once every file of it is the same in
the copy (campy/copycheck.py; post.StepCopy and FinishCopy; the panel's copies, campy/copyqueue.py)."""

import errno
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from campy import copycheck, copyqueue, panel, post, session

REAL_SAME_DISK = copycheck.SameDisk


@pytest.fixture(autouse=True)
def status_dir(tmp_path, monkeypatch):
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "status"))


@pytest.fixture(autouse=True)
def copies_on_another_disk(monkeypatch):
	# Each test's recording and its copy are both in tmp_path, one disk, where a recording is never deleted
	# (copycheck.SameDisk): taken here for two disks, a share's as it is on the rig, so that deleting is tested. The
	# tests of a copy on the recording's own disk put the real SameDisk back
	monkeypatch.setattr(copycheck, "SameDisk", lambda folder, copy: False)


def recording(tmp_path, name, size=300000, exit_code=0):
	# A recording's folder as the rig makes them: cameras, SpikeGLX's and the Pico's folders, logs; stopped cleanly
	# (campy-session's launcher.json, each camera's totals in its metadata.csv) unless exit_code says otherwise
	folder = tmp_path / "rec" / name
	for sub in ("Camera0", "Camera1", "spikeglx", "pico", "logs"):
		(folder / sub).mkdir(parents=True)
	(folder / "Camera0" / "0.mp4").write_bytes(os.urandom(size))
	(folder / "Camera1" / "1.mp4").write_bytes(os.urandom(size // 3))
	for cam in ("Camera0", "Camera1"):
		(folder / cam / "metadata.csv").write_text("framesWritten,120\n" if exit_code == 0 else "")
	(folder / "launcher.json").write_text(json.dumps({"parts": {"acquire": {"state": "ended", "exit_code": exit_code}}}))
	(folder / "spikeglx" / "run_g0_t0.imec0.ap.bin").write_bytes(os.urandom(size // 2))
	(folder / "pico" / "bouts.csv").write_text("bout,start\n1,0\n")
	(folder / "logs" / "campy-acquire.log").write_text("its log\n")
	(folder / "session.json").write_text("{}")
	return str(folder)


def contents(folder):
	# Every file's bytes, by its path in the folder (post's own logs aside: they say what happened)
	return {rel: open(os.path.join(folder, rel), "rb").read() for rel in copycheck.Files(folder, post.POST_OWN)}


def queue_with(sent, busy=None):
	return copyqueue.CopyQueue(say=lambda text: None, out=open(os.devnull, "w"), busy=busy,
		alert=lambda key, text, severity: sent.append((key, text, severity)))


def finished(queue, timeout=60):
	t0 = time.monotonic()
	while queue.Pending():
		assert time.monotonic() - t0 < timeout, queue.Status()
		time.sleep(0.05)
	return queue.Status()["jobs"][0]


def spoil_after_copy(monkeypatch, spoil):
	# The copy made as usual (robocopy, rsync), then spoiled before it is checked: what a bad share or a cut-off
	# copy would leave
	real = post.RunCopier

	def run(command, *args, **kwargs):
		out = real(command, *args, **kwargs)
		spoil(command[2].rstrip("/") if command[0] == "robocopy" else command[-1].rstrip("/"))
		return out
	monkeypatch.setattr(post, "RunCopier", run)


def flip_a_bit(dest, rel="Camera0/0.mp4", at=123457):
	path = os.path.join(dest, *rel.split("/"))
	with open(path, "r+b") as f:
		f.seek(at)
		byte = f.read(1)
		f.seek(at)
		f.write(bytes([byte[0] ^ 0x10]))


# ------------------------------------------------------------------ the check

def test_a_clean_copy_is_checked_then_deleted_here(tmp_path):
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-10_09-00-00")
	before = contents(folder)
	sent = []
	queue = queue_with(sent)
	queue.Add(folder, str(share), delete=True)
	job = finished(queue)
	assert job["state"] == "done", job
	assert job["verified"] == len(before) and job["mismatched"] == 0
	assert "deleted from this computer" in job["message"]
	assert not os.path.exists(folder) and not os.path.exists(folder + copycheck.DELETING)
	dest = str(share / "2026-11-10_09-00-00")
	assert contents(dest) == before # every byte there
	step = post.Load(dest)["steps"]["copy"] # the copy's own post.json says it all, the deletion too
	assert step["state"] == "done" and step["verified"] == len(before) and step["mismatched"] == 0
	assert "deleted from this computer" in step["local"]
	for f in step["files"]:
		assert f["result"] == "verified" and f["sha256"] == hashlib.sha256(before[f["file"]]).hexdigest()
	assert sorted(f["file"] for f in step["files"]) == sorted(before) # SpikeGLX's and the Pico's files included
	log = open(os.path.join(dest, "logs", "post.log"), encoding="utf-8").read()
	assert "verified  spikeglx/run_g0_t0.imec0.ap.bin" in log and "deleted from this computer" in log
	assert sent == []


def test_a_recording_that_didnt_stop_cleanly_is_copied_and_checked_but_kept_here(tmp_path):
	# campy-acquire failed two seconds in: its folder is copied and checked as any, but stays here, box ticked or not,
	# with an alert (the disk isn't freed), as well as the page saying why
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-10_13-01-57", exit_code=1)
	before = contents(folder)
	sent = []
	queue = queue_with(sent)
	queue.Add(folder, str(share), delete=True)
	job = finished(queue)
	assert job["state"] == "done" and job["verified"] == len(before) and job["mismatched"] == 0, job
	assert "didn't stop cleanly: campy-acquire ended with exit code 1" in job["message"]
	assert contents(folder) == before # all of it still here
	dest = str(share / "2026-11-10_13-01-57")
	assert contents(dest) == before
	assert "didn't stop cleanly" in post.Load(folder)["steps"]["copy"]["local"]
	assert "didn't stop cleanly" in post.Load(dest)["steps"]["copy"]["local"] # the copy's logs say it too
	assert len(sent) == 1 and sent[0][0] == "copy/2026-11-10_13-01-57" and sent[0][2] == "warning", sent
	assert "didn't stop cleanly" in sent[0][1] and "campy-acquire ended with exit code 1" in sent[0][1]
	assert "kept on this computer" in sent[0][1] and sent[0][1].count("delete it by hand") == 1


def test_a_recording_with_a_camera_that_saved_no_frames_is_copied_and_checked_but_kept_here(tmp_path):
	# One camera's trigger cable was out for the whole recording. It stopped cleanly, but it is to be looked at on the rig
	# (the owner's choice, 1 January 2027): by the page's copy and by hand
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2027-01-01_13-01-57")
	with open(os.path.join(folder, "Camera1", "metadata.csv"), "w") as f:
		f.write("totalFrames,0\nframesWritten,0\n")
	before = contents(folder)
	assert post.CleanStop(folder) == (True, "") and post.NoFrames(folder) == ["Camera1"]
	sent = []
	queue = queue_with(sent)
	queue.Add(folder, str(share), delete=True)
	job = finished(queue)
	assert job["state"] == "done" and job["verified"] == len(before) and job["mismatched"] == 0, job
	assert "kept here: no frames in the whole recording from Camera1" in job["message"]
	assert contents(folder) == before == contents(str(share / "2027-01-01_13-01-57"))
	assert len(sent) == 1 and "no frames in the whole recording from Camera1" in sent[0][1] and "trigger cable" in sent[0][1], sent
	assert "didn't stop cleanly" not in sent[0][1]
	code = post.Main([folder, "--only", "copy", "--to", str(share), "--delete-after-verify", "--force"])
	assert code == 1 and contents(folder) == before


def test_post_by_hand_never_deletes_a_recording_that_didnt_stop_cleanly(tmp_path):
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-10_13-05-00", exit_code=1)
	code = post.Main([folder, "--only", "copy", "--to", str(share), "--delete-after-verify", "--force"])
	assert code == 1 and os.path.isdir(folder) # asked to delete, kept: not a success
	assert "didn't stop cleanly" in post.Load(folder)["steps"]["copy"]["local"]
	assert post.Load(folder)["steps"]["copy"]["state"] == "done"


def test_an_unclean_recording_whose_logs_dont_copy_still_says_why_it_is_kept(tmp_path, monkeypatch):
	# The second copy of post's logs failing doesn't hide the reason: still kept for the unclean stop, the alert says so
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-10_13-10-00", exit_code=1)
	real = copycheck.CopyFiles
	monkeypatch.setattr(copycheck, "CopyFiles", lambda folder, dest, names: (False, "the share went away", {})
		if any(n.endswith("post.log") for n in names) else real(folder, dest, names))
	sent = []
	queue = queue_with(sent)
	queue.Add(folder, str(share), delete=True)
	job = finished(queue)
	assert job["state"] == "done" and os.path.isdir(folder), job
	assert "didn't stop cleanly" in job["message"] and "the share went away" in job["message"]
	assert "didn't stop cleanly" in post.Load(folder)["steps"]["copy"]["local"]
	assert len(sent) == 1 and "didn't stop cleanly" in sent[0][1] and "the share went away" in sent[0][1]


def test_a_flipped_bit_is_caught_and_nothing_is_deleted(tmp_path, monkeypatch):
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-10_09-10-00")
	before = contents(folder)
	spoil_after_copy(monkeypatch, flip_a_bit)
	sent = []
	queue = queue_with(sent)
	queue.Add(folder, str(share), delete=True)
	job = finished(queue)
	assert job["state"] == "failed" and job["mismatched"] == 1, job
	assert "Camera0/0.mp4 differs from byte 123,457" in job["message"]
	assert contents(folder) == before # all of it still here
	step = post.Load(folder)["steps"]["copy"]
	assert step["state"] == "failed"
	bad = [f for f in step["files"] if f["result"] != "verified"]
	assert [(f["file"], f["result"]) for f in bad] == [("Camera0/0.mp4", "mismatch")]
	assert len(sent) == 1 and sent[0][0] == "copy/2026-11-10_09-10-00" and "kept on this computer" in sent[0][1]


def test_a_truncated_file_is_caught_and_nothing_is_deleted(tmp_path, monkeypatch):
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-10_09-20-00")
	before = contents(folder)

	def truncate(dest):
		with open(os.path.join(dest, "spikeglx", "run_g0_t0.imec0.ap.bin"), "r+b") as f:
			f.truncate(1000)
	spoil_after_copy(monkeypatch, truncate)
	sent = []
	queue = queue_with(sent)
	queue.Add(folder, str(share), delete=True)
	job = finished(queue)
	assert job["state"] == "failed", job
	assert "spikeglx/run_g0_t0.imec0.ap.bin 150,000 bytes here, 1,000 in the copy" in job["message"]
	assert contents(folder) == before
	assert len(sent) == 1


def test_a_file_missing_from_the_copy_is_caught(tmp_path, monkeypatch):
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-10_09-25-00")
	spoil_after_copy(monkeypatch, lambda dest: os.remove(os.path.join(dest, "pico", "bouts.csv")))
	results = post.Run(folder, {"copy": {"to": str(share)}}, only=["copy"], force=True, out=open(os.devnull, "w"),
		delete=True)
	assert results["copy"][0] == "failed" and "pico/bouts.csv not in the copy" in results["copy"][1]
	assert "local" not in results and os.path.isfile(os.path.join(folder, "pico", "bouts.csv"))


def with_backslash_names(folder):
	# Files whose names have a backslash in them, legal on Linux and macOS (a zip made on Windows unzipped here, a script
	# written for Windows): "Camera0\0.mp4" beside the Camera0 folder, a second video, and a lone "Camera0\notes.txt"
	odd = {"Camera0\\0.mp4": os.urandom(150000), "Camera0\\notes.txt": b"mouse 42, left ear marked\n"}
	for name, data in odd.items():
		with open(os.path.join(folder, name), "wb") as f:
			f.write(data)
	return odd


def every_file(folder):
	# Every file's bytes, by its name as the system has it (not as copycheck.Files spells it), post's own logs aside
	found = {}
	for root, dirs, files in os.walk(folder):
		for name in files:
			rel = os.path.relpath(os.path.join(root, name), folder).replace(os.sep, "/")
			if rel not in post.POST_OWN:
				found[rel] = open(os.path.join(root, name), "rb").read()
	return found


@pytest.mark.skipif(sys.platform == "win32", reason="a backslash is a separator on Windows")
def test_a_file_with_a_backslash_in_its_name_is_checked_as_itself(tmp_path):
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-10_09-27-00")
	odd = with_backslash_names(folder)
	before = every_file(folder)
	assert set(odd) <= set(before) and "Camera0/0.mp4" in before
	results = post.Run(folder, {"copy": {"to": str(share)}}, only=["copy"], out=open(os.devnull, "w"), delete=True)
	assert results["copy"][0] == "done", results
	step = post.Load(str(share / "2026-11-10_09-27-00"))["steps"]["copy"]
	assert sorted(f["file"] for f in step["files"]) == sorted(before) # every file, each by its own name
	for f in step["files"]:
		assert f["result"] == "verified" and f["sha256"] == hashlib.sha256(before[f["file"]]).hexdigest()
	assert not os.path.exists(folder)


@pytest.mark.skipif(sys.platform == "win32", reason="a backslash is a separator on Windows")
def test_a_file_with_a_backslash_in_its_name_that_differs_in_the_copy_keeps_the_folder(tmp_path, monkeypatch):
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-10_09-28-00")
	with open(os.path.join(folder, "Camera0\\0.mp4"), "wb") as f: # beside Camera0/0.mp4, alone: the rest is the same
		f.write(os.urandom(150000))
	real = copycheck.Check

	def spoiled(folder, dest, *args, **kwargs): # the copy spoiled before it is checked, whichever program made it
		flip_a_bit(dest, rel="Camera0\\0.mp4", at=1234)
		return real(folder, dest, *args, **kwargs)
	monkeypatch.setattr(copycheck, "Check", spoiled)
	results = post.Run(folder, {"copy": {"to": str(share)}}, only=["copy"], force=True, out=open(os.devnull, "w"),
		delete=True)
	assert results["copy"][0] == "failed" and "Camera0\\0.mp4 differs from byte 1,234" in results["copy"][1], results
	assert "local" not in results and os.path.isfile(os.path.join(folder, "Camera0\\0.mp4"))


def test_a_file_open_in_another_program_is_not_deleted(tmp_path):
	# As SpikeGLX, still writing its run into the recording's folder
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-10_09-30-00")
	held = os.path.join(folder, "spikeglx", "run_g0_t0.imec0.ap.bin")
	holder = subprocess.Popen([sys.executable, "-c", "import sys, time\nf = open(sys.argv[1], 'rb')\nprint('open', "
		"flush=True)\ntime.sleep(120)", held], stdout=subprocess.PIPE, text=True)
	try:
		assert holder.stdout.readline().strip() == "open"
		sent = []
		queue = queue_with(sent)
		queue.Add(folder, str(share), delete=True)
		job = finished(queue)
	finally:
		holder.kill()
		holder.wait()
	assert job["state"] == "done" and job["verified"] and not job["mismatched"], job
	assert "kept here" in job["message"] and "run_g0_t0.imec0.ap.bin" in job["message"], job
	assert os.path.isfile(held) and os.path.isfile(os.path.join(folder, "Camera0", "0.mp4"))
	assert "kept here" in post.Load(folder)["steps"]["copy"]["local"]
	assert len(sent) == 1 and "not deleted from this computer" in sent[0][1]


def test_a_folder_the_panel_still_wants_is_not_deleted(tmp_path):
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-10_09-40-00")
	queue = queue_with([], busy=lambda f: "a recording is being made into it" if f == folder else "")
	queue.Add(folder, str(share), delete=True)
	job = finished(queue)
	assert job["state"] == "done" and "kept here: a recording is being made into it" in job["message"]
	assert os.path.isdir(folder)


def test_a_file_changed_after_the_check_keeps_the_folder(tmp_path):
	folder = recording(tmp_path, "2026-11-10_09-50-00")
	snapshot = copycheck.Snapshot(folder)
	with open(os.path.join(folder, "pico", "bouts.csv"), "a") as f: # written to after the check
		f.write("2,600\n")
	os.utime(os.path.join(folder, "pico", "bouts.csv"), ns=(1, 1))
	deleted, why = copycheck.Delete(folder, snapshot, str(tmp_path / "share"))
	assert not deleted and "written to since the check: pico/bouts.csv" in why
	(tmp_path / "rec" / "2026-11-10_09-50-00" / "new.txt").write_text("x")
	deleted, why = copycheck.Delete(folder, copycheck.Snapshot(folder, skip=("new.txt",)), str(tmp_path / "share"))
	assert not deleted and "new since the check: new.txt" in why
	assert os.path.isdir(folder)
	deleted, why = copycheck.Delete(folder, copycheck.Snapshot(folder), str(tmp_path / "share"))
	assert deleted and not os.path.exists(folder)


def test_without_the_box_ticked_the_copy_is_checked_and_kept_here(tmp_path):
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-10_10-00-00")
	queue = queue_with([])
	queue.Add(folder, str(share))
	job = finished(queue)
	assert job["state"] == "done" and job["verified"] == 9 and job["mismatched"] == 0 # 6 files + 2 metadata.csv + launcher.json
	assert "every file checked byte for byte (9 files" in job["message"] and os.path.isdir(folder)
	dest = os.path.join(str(share), "2026-11-10_10-00-00")
	# Post's logs, written after the check, copied again: the copy's are the same as here, the result in them
	for name in ("post.json", "post.log"):
		assert open(os.path.join(dest, "logs", name), "rb").read() == open(os.path.join(folder, "logs", name), "rb").read()
	assert post.Load(dest)["steps"]["copy"]["verified"] == 9


def test_post_by_hand_deletes_after_the_check(tmp_path):
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-10_10-10-00")
	before = contents(folder)
	(tmp_path / "rec" / "2026-11-10_10-10-00" / "logs" / "launcher.json").write_text(json.dumps(
		{"parts": {"acquire": {"exit_code": 0}}}))
	before["logs/launcher.json"] = open(os.path.join(folder, "logs", "launcher.json"), "rb").read()
	code = post.Main([folder, "--only", "copy", "--to", str(share), "--delete-after-verify", "--force"])
	assert code == 0 and not os.path.exists(folder)
	dest = os.path.join(str(share), "2026-11-10_10-10-00")
	assert contents(dest) == before
	assert "deleted from this computer" in post.Load(dest)["steps"]["copy"]["local"]


def test_a_recording_given_through_a_link_is_itself_deleted_not_only_the_link(tmp_path):
	# A recording moved to a bigger disk with a link left in its place (or a "latest" link to the newest one): what is
	# said deleted is the recording, not only the link renamed, with every file of it there in the copy
	share = tmp_path / "share"
	share.mkdir()
	real = recording(tmp_path / "bigdisk", "2026-11-10_10-15-00")
	link = str(tmp_path / "rec" / "2026-11-10_10-15-00")
	os.makedirs(os.path.dirname(link))
	try:
		os.symlink(real, link, target_is_directory=True)
	except (OSError, NotImplementedError):
		pytest.skip("this system can't make a link here")
	before = contents(real)
	code = post.Main([link, "--only", "copy", "--to", str(share), "--delete-after-verify"])
	dest = os.path.join(str(share), "2026-11-10_10-15-00")
	assert "deleted from this computer" in post.Load(dest)["steps"]["copy"]["local"]
	assert code == 0 and not os.path.exists(real) and not os.path.exists(real + copycheck.DELETING)
	assert not os.path.lexists(link + copycheck.DELETING) and contents(dest) == before
	# rmtree's refusal of a link is raised, not taken for done, and leaves what the link leads to as it was
	real = recording(tmp_path / "bigdisk", "2026-11-10_10-16-00")
	os.symlink(real, link + "-2", target_is_directory=True)
	mode = os.stat(real).st_mode
	with pytest.raises(OSError):
		if sys.version_info >= (3, 12):
			shutil.rmtree(link + "-2", onexc=lambda func, path, e: copycheck._Writable(func, path, (None, e)))
		else:
			shutil.rmtree(link + "-2", onerror=copycheck._Writable)
	assert os.stat(real).st_mode == mode and os.path.isfile(os.path.join(real, "Camera0", "0.mp4"))


def test_the_check_reads_the_copy_past_this_computers_cache_where_it_can(tmp_path):
	path = tmp_path / "f.bin"
	path.write_bytes(os.urandom(copycheck.CHUNK + 5000)) # not a whole number of sectors: the last read is short
	f, how = copycheck.ReadBack(str(path))
	try:
		assert copycheck.ReadAll(f, copycheck.CHUNK) + copycheck.ReadAll(f, copycheck.CHUNK) == path.read_bytes()
		assert copycheck.ReadAll(f, copycheck.CHUNK) == b""
	finally:
		f.close()
	assert how == {"win32": "uncached", "linux": "cache dropped"}.get(sys.platform, "maybe cached")


# ------------------------------------------------------------------ the page's box

def test_the_box_is_remembered_for_each_config_and_starts_from_the_configs(tmp_path):
	path = copyqueue.RememberFile()
	assert copyqueue.RememberedDelete(path, str(tmp_path / "a.yaml")) is None
	copyqueue.Remember(path, str(tmp_path / "a.yaml"), r"\\server\share\me", delete=True)
	copyqueue.Remember(path, str(tmp_path / "b.yaml"), r"\\server\share\me", delete=False)
	assert copyqueue.RememberedDelete(path, str(tmp_path / "a.yaml")) is True
	assert copyqueue.RememberedDelete(path, str(tmp_path / "b.yaml")) is False
	p = object.__new__(panel.Panel)
	p.config = type("C", (), {"path": str(tmp_path / "c.yaml"), "post": {"copy": {"to": "x", "delete_after_verify": True}}})()
	assert p.CopyDelete() is True # never set on a page: the config's
	p.config.post = {"copy": {}}
	assert p.CopyDelete() is False # off by default
	p.config.path = str(tmp_path / "a.yaml")
	assert p.CopyDelete() is True # as the page left it


def test_the_config_takes_delete_after_verify(tmp_path):
	import yaml
	path = tmp_path / "c.yaml"
	path.write_text(yaml.safe_dump({"numCams": 1, "post": {"copy": {"to": "x", "delete_after_verify": True}}}))
	assert session.Config(str(path)).post["copy"] == {"to": "x", "delete_after_verify": True}
	path.write_text(yaml.safe_dump({"numCams": 1, "post": {"copy": {"to": "x", "delete_after_verify": "yes"}}}))
	with pytest.raises(session.SessionError, match="delete_after_verify: 'yes' is not true or false"):
		session.Config(str(path))


# ------------------------------------------------------------------ out of tracking's way

def test_the_check_reads_no_faster_than_its_limit(tmp_path):
	# However fast the copy's side answers (here: the same disk), the check keeps to its rate: 6 MB at 3 MB/s
	for side in ("here", "there"):
		(tmp_path / side).mkdir()
	data = os.urandom(6 * 1000 * 1000)
	(tmp_path / "here" / "0.mp4").write_bytes(data)
	(tmp_path / "there" / "0.mp4").write_bytes(data)
	t0 = time.monotonic()
	files, _, total = copycheck.Check(str(tmp_path / "here"), str(tmp_path / "there"), rate=3e6)
	assert files[0]["result"] == "verified" and total == len(data)
	assert time.monotonic() - t0 >= 1.8
	assert copycheck.MAX_BYTES_PER_S == 100e6 # the default


def test_the_check_reads_and_compares_only_in_its_own_lowest_priority_threads(tmp_path, monkeypatch):
	import threading
	lowered, read_in = set(), set()
	real_background, real_read = copycheck.Background, copycheck.ReadAll

	def background():
		lowered.add(threading.get_ident())
		return real_background()

	def read(f, n):
		read_in.add(threading.get_ident())
		return real_read(f, n)
	monkeypatch.setattr(copycheck, "Background", background)
	monkeypatch.setattr(copycheck, "ReadAll", read)
	folder = recording(tmp_path, "2026-11-10_11-00-00")
	share = tmp_path / "share"
	(share / "2026-11-10_11-00-00").mkdir(parents=True)
	import shutil
	shutil.copytree(folder, str(share / "2026-11-10_11-00-00"), dirs_exist_ok=True)
	files, _, _ = copycheck.Check(folder, str(share / "2026-11-10_11-00-00"))
	assert all(f["result"] == "verified" for f in files)
	assert read_in and read_in <= lowered and threading.get_ident() not in read_in


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS: nothing is lowered")
def test_a_check_thread_is_lowered_as_far_as_the_system_lets_it(tmp_path):
	import threading
	got = {}

	def lower():
		got["lowered"] = copycheck.Background()
		if sys.platform.startswith("linux"):
			got["nice"] = os.getpriority(os.PRIO_PROCESS, threading.get_native_id())
		elif sys.platform == "win32":
			import ctypes
			k32 = ctypes.WinDLL("kernel32")
			k32.GetCurrentThread.restype = ctypes.c_void_p
			k32.GetThreadPriority.argtypes = [ctypes.c_void_p]
			got["priority"] = k32.GetThreadPriority(k32.GetCurrentThread())
	t = threading.Thread(target=lower)
	t.start()
	t.join()
	assert got["lowered"]
	if "nice" in got:
		assert got["nice"] == 19
	if "priority" in got:
		assert got["priority"] < 0 # below normal: idle (-15), or background mode's own


# ------------------------------------------------------------------ review fixes (10 November)

def test_a_copy_onto_the_recording_itself_is_refused_and_nothing_deleted(tmp_path):
	# A recording D:\data\rec1 copied --to D:\data: the copy's folder is the recording itself, and every file would be
	# compared with itself and pass. Refused, before anything is copied or deleted
	folder = recording(tmp_path, "2026-11-10_14-00-00")
	before = contents(folder)
	parent = os.path.dirname(folder)
	code = post.Main([folder, "--only", "copy", "--to", parent, "--delete-after-verify"])
	assert code == 1 and contents(folder) == before
	step = post.Load(folder)["steps"]["copy"]
	assert step["state"] == "failed" and "is the recording's own folder" in step["message"], step
	assert "nothing was copied, and nothing deleted" in step["message"] and "files" not in step
	# Into the recording itself (a copy inside it): refused too, nothing made in it
	code = post.Main([folder, "--only", "copy", "--to", folder, "--delete-after-verify", "--force"])
	assert code == 1 and contents(folder) == before
	assert not os.path.exists(os.path.join(folder, "2026-11-10_14-00-00"))
	assert "is the recording's own folder, or inside it" in post.Load(folder)["steps"]["copy"]["message"]


def test_a_copy_onto_the_recording_through_another_path_is_refused(tmp_path, monkeypatch):
	# The same folder by another name: a link (realpath sees through it), or a network share of this disk (it can't:
	# os.path.samefile compares the folders themselves)
	folder = recording(tmp_path, "2026-11-10_14-10-00")
	alias = tmp_path / "alias"
	try:
		os.symlink(os.path.dirname(folder), str(alias), target_is_directory=True)
	except (OSError, NotImplementedError):
		pytest.skip("this system can't make a link here")
	assert post.SelfCopy(folder, str(alias / "2026-11-10_14-10-00"))
	monkeypatch.setattr(post.os.path, "realpath", lambda p: os.path.abspath(p)) # as a share would look
	assert post.Within(str(alias / "2026-11-10_14-10-00"), folder)
	assert post.Within(str(alias / "2026-11-10_14-10-00" / "logs" / "deeper"), folder) # inside it, not made yet
	assert "holds the recording's own folder" in post.SelfCopy(folder, str(tmp_path / "rec"))
	assert post.SelfCopy(folder, str(tmp_path / "share" / "2026-11-10_14-10-00")) is None
	assert not post.Within(str(tmp_path / "rec2"), str(tmp_path / "rec")) # a name that only starts the same
	# On Linux and macOS a share (CIFS, NFS, FUSE) has a device number of its own, which samefile compares too: found
	# all the same, by the folder's own files, and nothing left in it
	names = sorted(os.listdir(folder))
	with monkeypatch.context() as m:
		m.setattr(post.os.path, "samefile", lambda a, b: False)
		assert "is the recording's own folder" in post.SelfCopy(folder, str(alias / "2026-11-10_14-10-00"))
		assert post.Within(str(alias / "2026-11-10_14-10-00" / "logs" / "deeper"), folder)
		assert "holds the recording's own folder" in post.SelfCopy(folder, str(alias))
		assert post.SelfCopy(folder, str(tmp_path / "share" / "2026-11-10_14-10-00")) is None
	assert sorted(os.listdir(folder)) == names and sorted(os.listdir(str(tmp_path / "rec"))) == ["2026-11-10_14-10-00"]
	sent = []
	queue = queue_with(sent)
	queue.Add(folder, str(alias), delete=True) # the panel's copies get it too
	job = finished(queue)
	assert job["state"] == "failed" and "recording's own folder" in job["message"], job
	assert os.path.isdir(folder) and len(sent) == 1 and "Its folder is kept" in sent[0][1]


@pytest.fixture
def share_of_this_disk(tmp_path):
	# tmp_path/rec, where the recordings are made, mounted again at tmp_path/share as a network share of this disk shows
	# it: the same files, and the same inode numbers, on a device of its own (as CIFS with serverino and NFS show it).
	# An overlay mount whose upper layer is rec itself: every read and write through it reaches rec's files. Needs root
	if not hasattr(os, "geteuid") or os.geteuid() != 0 or not sys.platform.startswith("linux"):
		pytest.skip("needs root on Linux to mount the share")
	for d in ("rec", "lower", "work", "share"):
		(tmp_path / d).mkdir()
	share = tmp_path / "share"
	out = subprocess.run(["mount", "-t", "overlay", "overlay", "-o", "lowerdir={},upperdir={},workdir={}".format(
		tmp_path / "lower", tmp_path / "rec", tmp_path / "work"), str(share)], capture_output=True, text=True)
	if out.returncode != 0:
		pytest.skip("can't mount here: {}".format(out.stderr.strip()))
	try:
		yield share
	finally:
		subprocess.run(["umount", "-l", str(share)])


def test_a_copy_onto_the_recording_through_a_share_of_this_disk_is_refused_and_destroys_nothing(tmp_path,
		share_of_this_disk):
	# copy.to the share of the recordings' own folder (D:\data shared as \\rig\data, mounted at /mnt/rig), picked by
	# mistake. samefile never matched it (its device number is the share's), so the copy opened each file for writing
	# through the share, emptying it, then found every (empty) file the same as itself: "checked byte for byte". Refused
	# now, before anything is copied: nothing lost, even without --delete-after-verify
	share = share_of_this_disk
	folder = recording(tmp_path, "2026-11-29_10-00-00")
	before = contents(folder)
	through = os.path.join(str(share), "2026-11-29_10-00-00")
	assert open(os.path.join(through, "Camera0", "0.mp4"), "rb").read() == before["Camera0/0.mp4"]
	assert os.stat(through).st_dev != os.stat(folder).st_dev and not os.path.samefile(through, folder)
	results = post.Run(folder, {"copy": {"to": str(share)}}, only=["copy"], out=open(os.devnull, "w"))
	assert contents(folder) == before
	assert results["copy"][0] == "failed" and "is the recording's own folder" in results["copy"][1], results["copy"]
	assert "nothing was copied, and nothing deleted" in results["copy"][1]
	# The panel refuses it too, as the folder the recordings are made in
	assert "is where the recordings are made" in copyqueue.Problem(str(share), str(tmp_path / "rec"))
	assert sorted(os.listdir(str(tmp_path / "rec"))) == ["2026-11-29_10-00-00"] # nothing left behind


def test_the_panel_refuses_the_folder_the_chosen_length_records_into(tmp_path):
	# A Pico length's own videoFolder (the panel's RecordsInto), followed through a link too
	into = tmp_path / "chronic"
	into.mkdir()
	assert "where the recordings are made" in copyqueue.Problem(str(into), str(into))
	try:
		os.symlink(str(into), str(tmp_path / "link"), target_is_directory=True)
	except (OSError, NotImplementedError):
		return
	assert "where the recordings are made" in copyqueue.Problem(str(tmp_path / "link"), str(into))


def fake_rsync(monkeypatch):
	# An rsync address: rsync "runs" and succeeds; nothing reads the copy back
	import subprocess
	monkeypatch.setattr(post.shutil, "which", lambda name: "/usr/bin/rsync" if name == "rsync" else None)
	monkeypatch.setattr(post, "RunCopier", lambda command, started=None: subprocess.CompletedProcess(command, 0, "", ""))


def test_an_rsync_copy_with_the_box_ticked_says_it_wasnt_checked(tmp_path, monkeypatch):
	fake_rsync(monkeypatch)
	folder = recording(tmp_path, "2026-11-10_14-20-00")
	before = contents(folder)
	sent = []
	queue = queue_with(sent)
	queue.Add(folder, "me@server:/data", delete=True)
	job = finished(queue)
	assert job["state"] == "done" and contents(folder) == before, job
	assert "the copy wasn't checked (an rsync address isn't read back), so nothing was deleted" in job["local"]
	assert len(sent) == 1, sent
	assert "wasn't checked" in sent[0][1] and "kept on this computer" in sent[0][1]
	assert "and checked" not in sent[0][1] and "by hand" not in sent[0][1]


def test_post_by_hand_to_an_rsync_address_says_the_copy_wasnt_checked(tmp_path, monkeypatch, capsys):
	fake_rsync(monkeypatch)
	folder = recording(tmp_path, "2026-11-10_14-30-00")
	post.Main([folder, "--only", "copy", "--to", "me@server:/data", "--delete-after-verify"])
	err = capsys.readouterr().err
	assert os.path.isdir(folder)
	assert "nothing deleted: the copy wasn't checked (an rsync address isn't read back)" in err
	assert "done already" not in err


def test_an_rsync_address_without_a_user_is_one_too_and_nothing_is_deleted(tmp_path, monkeypatch, capsys):
	# rsync's address is [user@]host:path: nas:/data (the user from ~/.ssh/config) is one, not a folder nas: made
	# where campy-session post was typed, copied into, "checked" and the recording deleted, its only copy that stray
	shell = tmp_path / "home"
	shell.mkdir()
	monkeypatch.chdir(shell)
	monkeypatch.setattr(post.shutil, "which", lambda name: None) # no rsync: post's plain copy can't reach it
	folder = recording(tmp_path, "2026-11-10_14-35-00")
	before = contents(folder)
	assert post.Main([folder, "--only", "copy", "--to", "nas:/data", "--delete-after-verify"]) == 1
	assert contents(folder) == before and os.listdir(str(shell)) == []
	step = post.Load(folder)["steps"]["copy"]
	assert step["state"] == "failed" and "needs rsync" in step["message"], step
	sent = []
	fake_rsync(monkeypatch) # with rsync: it copies to the server, and the step says that copy isn't checked
	commands = []
	monkeypatch.setattr(post, "RunCopier", lambda command, started=None: commands.append(command) or
		subprocess.CompletedProcess(command, 0, "", ""))
	post.Main([folder, "--only", "copy", "--to", "nas:/data", "--delete-after-verify", "--force"])
	assert commands[-1][-1] == "nas:/data/2026-11-10_14-35-00/" and os.listdir(str(shell)) == []
	assert contents(folder) == before
	assert "nothing deleted: the copy wasn't checked (an rsync address isn't read back)" in capsys.readouterr().err
	queue = queue_with(sent)
	queue.Add(folder, "nas:/data", delete=True) # the panel's copies too
	job = finished(queue)
	assert job["state"] == "done" and "the copy wasn't checked" in job["local"] and contents(folder) == before, job
	# The page takes it for one too: no folder to make, no drive to measure; on Windows it refuses one (give a folder)
	problem = copyqueue.Problem("nas:/data")
	assert "is an rsync address" in problem if sys.platform == "win32" else problem is None
	assert not copyqueue.Creatable("nas:/data") and panel.Remote("nas:/data")
	# A folder with a colon in its name is written as rsync has it: a slash before the colon
	for local in ("./nas:/data", str(tmp_path / "a:b")):
		assert not post.CopyDest(folder, local)[1] and not panel.Remote(local)
	monkeypatch.setattr(post.sys, "platform", "win32") # on Windows a drive's letter isn't a host's name
	assert not post.CopyDest(folder, "D:\\data")[1] and not post.CopyDest(folder, "D:/data")[1]
	assert not panel.Remote("D:\\data") and not panel.Remote("C:/data")
	assert post.CopyDest(folder, "nas:/data")[1] and "is an rsync address" in copyqueue.Problem("nas:/data")


def test_closing_while_a_checked_copy_deletes_lets_it_end(tmp_path, monkeypatch):
	# The panel closes (Close now, Ctrl-C) while a copy already checked deletes its folder: not marked left (that
	# made the deleted folder again, with a post.json saying it wasn't copied, and kept its alert from going out)
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-10_14-40-00")
	entered, release = threading.Event(), threading.Event()
	real = post.FinishCopy

	def slow(*args, **kwargs):
		entered.set()
		release.wait(20)
		return real(*args, **kwargs)
	monkeypatch.setattr(post, "FinishCopy", slow)
	sent = []
	queue = queue_with(sent)
	queue.Add(folder, str(share), delete=True)
	assert entered.wait(30)
	assert queue.Leave() == [] and len(queue.Pending()) == 1
	from test_copyqueue import bare_panel
	p = bare_panel(queue)
	assert p.Close(leave=True) is None and p.close_when_copied and not p.closing # closes once it has ended
	release.set()
	job = finished(queue)
	assert job["state"] == "done" and "deleted from this computer" in job["message"], job
	assert not os.path.exists(folder) # not made again
	assert contents(str(share / "2026-11-10_14-40-00"))
	assert sent == []


def test_a_result_is_never_written_into_a_folder_that_is_gone(tmp_path):
	gone = tmp_path / "rec" / "2026-11-10_14-50-00"
	job = copyqueue.Job(str(gone), str(tmp_path / "share"))
	copyqueue.CopyQueue.Record(job, "skipped", "the panel closed")
	assert not gone.exists()


# ------------------------------------------------------------------ a copy on the recording's own disk

def test_a_copy_on_the_recordings_own_disk_is_checked_but_the_recording_kept(tmp_path, monkeypatch):
	# copy.to a share's mount point when the share isn't mounted: the copy lands in the empty folder on this computer's
	# own disk, checks out byte for byte, and deleting the recording would leave its only copy here. Kept, said why;
	# the copy and its check still run. tmp_path's share and rec are on one filesystem: the real SameDisk says so
	monkeypatch.setattr(copycheck, "SameDisk", REAL_SAME_DISK)
	share = tmp_path / "share" # the mount point, nothing mounted on it
	share.mkdir()
	folder = recording(tmp_path, "2026-11-29_11-00-00")
	before = contents(folder)
	results = post.Run(folder, {"copy": {"to": str(share)}}, only=["copy"], out=open(os.devnull, "w"), delete=True)
	assert results["copy"][0] == "done" and "every file checked byte for byte" in results["copy"][1], results
	local, text = results["local"]
	assert local == "kept" and "on this computer's own disk" in text and "isn't mounted" in text, text
	assert contents(folder) == before and not os.path.exists(folder + copycheck.DELETING)
	assert contents(str(share / "2026-11-29_11-00-00")) == before # the copy made and checked all the same
	assert "on this computer's own disk" in post.Load(folder)["steps"]["copy"]["local"]
	assert post.Main([folder, "--only", "copy", "--delete-after-verify", "--force", "--to", str(share)]) == 1 # by hand
	assert contents(folder) == before


def test_the_panels_copy_on_the_recordings_own_disk_keeps_it_and_says_why(tmp_path, monkeypatch):
	monkeypatch.setattr(copycheck, "SameDisk", REAL_SAME_DISK)
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-29_11-10-00")
	before = contents(folder)
	sent = []
	queue = queue_with(sent)
	queue.Add(folder, str(share), delete=True)
	job = finished(queue)
	assert job["state"] == "done" and job["verified"] == len(before) and job["mismatched"] == 0, job
	assert "on this computer's own disk" in job["local"] and "deleted from this computer" not in job["message"], job
	assert contents(folder) == before
	assert len(sent) == 1 and "not deleted from this computer" in sent[0][1] and "own disk" in sent[0][1], sent


def test_a_start_while_a_copy_waits_never_touches_that_recording(tmp_path, monkeypatch):
	# Reported from the Dell Pro Tower Plus on 2026-12-17: "if I start a session before the old one has been
	# transferred, it deletes the old videos". A new start through the panel (its real Record and Session.MakeFolder),
	# in the same second as the recording still being copied, so its folder's name is taken: it records into a folder of
	# its own (_2), and the earlier recording is neither written to nor deleted until its own copy is checked. Its
	# delete then happens as the ticked box asks, and its copy holds every byte of it
	import functools
	from campy import newfiles
	for name in ("HOME", "USERPROFILE"): # ~/.campy of the test's own (the panel's lock, its status)
		monkeypatch.setenv(name, str(tmp_path / "home"))
	(tmp_path / "home").mkdir()
	monkeypatch.delenv("CAMPY_LIVE_PYTHON", raising=False)
	from test_session import write_config
	share = tmp_path / "share"
	share.mkdir()
	data = tmp_path / "rec"
	first = recording(tmp_path, "2026-12-17_16-16-19")
	before = contents(first)
	release, real = threading.Event(), post.StepCopy

	def held(folder, *args, **kwargs): # the earlier recording's copy waits until the new one has started
		if folder == first:
			release.wait(30)
		return real(folder, *args, **kwargs)
	monkeypatch.setattr(post, "StepCopy", held)
	config = write_config(tmp_path / "c.yaml", {"numCams": 1, "frameRate": 60, "videoFolder": str(data),
		"recTimeInSec": 60})
	p = panel.Panel(str(config), browser=False)
	monkeypatch.setattr(panel, "Say", lambda text: None)
	monkeypatch.setattr(p, "Checks", lambda: {})
	sent = []
	p.copies = queue_with(sent, busy=p.CopyBusy)
	p.copies.Add(first, str(share), delete=True) # as Record queues a recording that has ended
	t0 = time.monotonic()
	while p.copies.Status()["jobs"][0]["state"] != "copying":
		assert time.monotonic() - t0 < 10, p.copies.Status()
		time.sleep(0.02)
	stamp = time.mktime(time.strptime("2026-12-17_16-16-19", "%Y-%m-%d_%H-%M-%S"))
	monkeypatch.setattr(newfiles, "MakeSessionFolder", functools.partial(newfiles.MakeSessionFolder, now=stamp))
	made = {}

	def run(self):
		self.MakeFolder() # campy-session's own: the date and time's folder, made only if it isn't there
		(Path(self.folder) / "Camera0").mkdir()
		(Path(self.folder) / "Camera0" / "0.mp4").write_bytes(b"the new recording")
		made["folder"] = self.folder
		return 0
	monkeypatch.setattr(session.Session, "Run", run)
	p.wanted = {"experiment": "x", "copy_to": str(share), "copy_delete": True}
	p.Record()
	second = made["folder"]
	assert os.path.basename(second) == "2026-12-17_16-16-19_2", second
	assert contents(first) == before # still waiting for its copy: every file as it was
	release.set()
	t0 = time.monotonic()
	while p.copies.Pending():
		assert time.monotonic() - t0 < 60, p.copies.Status()
		time.sleep(0.05)
	jobs = {j["name"]: j for j in p.copies.Status()["jobs"]}
	assert jobs["2026-12-17_16-16-19"]["state"] == "done" and jobs["2026-12-17_16-16-19"]["mismatched"] == 0, jobs
	assert not os.path.exists(first) # deleted only now, its copy checked
	copied = str(share / "2026-12-17_16-16-19")
	assert {rel: data_ for rel, data_ in contents(copied).items() if rel in before} == before
	assert (Path(second) / "Camera0" / "0.mp4").read_bytes() == b"the new recording" # the new one: its own, untouched


def test_a_copy_on_another_disk_of_this_computer_still_deletes(tmp_path, monkeypatch):
	# A second local disk (another filesystem): its copy is elsewhere, so the recording is deleted as before
	monkeypatch.setattr(copycheck, "SameDisk", REAL_SAME_DISK)
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-29_11-20-00")
	monkeypatch.setattr(copycheck, "Device", lambda path: 2 if os.path.realpath(path).startswith(
		os.path.realpath(str(share))) else 1)
	results = post.Run(folder, {"copy": {"to": str(share)}}, only=["copy"], out=open(os.devnull, "w"), delete=True)
	assert results["local"][0] == "deleted" and not os.path.exists(folder), results


def test_same_disk_compares_the_folders_filesystems_through_links(tmp_path):
	(tmp_path / "a").mkdir()
	(tmp_path / "b").mkdir()
	assert REAL_SAME_DISK(str(tmp_path / "a"), str(tmp_path / "b"))
	try:
		os.symlink(str(tmp_path / "b"), str(tmp_path / "link"), target_is_directory=True)
	except (OSError, NotImplementedError):
		pass
	else:
		assert REAL_SAME_DISK(str(tmp_path / "a"), str(tmp_path / "link"))
	with pytest.raises(OSError):
		REAL_SAME_DISK(str(tmp_path / "a"), str(tmp_path / "not there"))
	# Another filesystem, where this system has one at hand (/dev/shm on Linux; the checkout's or home's disk)
	here = os.stat(str(tmp_path)).st_dev
	other = [d for d in ("/dev/shm", os.path.dirname(os.path.abspath(__file__)), os.path.expanduser("~"))
		if os.path.isdir(d) and os.stat(d).st_dev != here]
	if not other:
		pytest.skip("no second filesystem at hand to compare with")
	assert not REAL_SAME_DISK(str(tmp_path / "a"), other[0])


# ------------------------------------------------------------------ another recording's copy of the same name

def copy_and_delete(folder, share):
	return post.Main([folder, "--only", "copy", "--to", share, "--delete-after-verify"])


@pytest.mark.parametrize("how", ["sessionFolder false: the same folder recorded into again",
	"two rigs: recordings started in the same second", "a copy made by hand, its recording since deleted"])
def test_a_copy_never_goes_into_another_recordings_copy_of_the_same_name(tmp_path, how):
	# sessionFolder false records into videoFolder itself (D:\data\cage3), so once a recording there is copied and
	# deleted, the next one gets the same name; recordings are named by their start, to the second, so two rigs
	# copying into one share can make the same name. Copied over, the first recording's only copy would be replaced
	# by the second's, and the second deleted too
	share = str(tmp_path / "share")
	os.makedirs(share)
	name = "cage3" if how.startswith("sessionFolder") else "2026-11-10_09-00-00"
	first = recording(tmp_path / ("rigA" if how.startswith("two rigs") else "data"), name)
	day1 = contents(first)
	dest = os.path.join(share, name)
	if how.startswith("a copy made by hand"):
		shutil.copytree(first, dest)
		shutil.rmtree(first)
	else:
		assert copy_and_delete(first, share) == 0 and not os.path.exists(first) # copied, checked, deleted here
	assert contents(dest) == day1 # its only copy now
	theirs = os.path.join(dest, "logs", "post.json")
	theirs = open(theirs, "rb").read() if os.path.isfile(theirs) else None
	second = recording(tmp_path / ("rigB" if how.startswith("two rigs") else "data"), name)
	day2 = contents(second)
	code = copy_and_delete(second, share)
	assert contents(dest) == day1 # the first recording's copy as it was
	assert code == 1 and contents(second) == day2 # the second refused, and still here, all of it
	if theirs is not None: # and the first's post.json there as it was: the second's result never goes into it
		assert open(os.path.join(dest, "logs", "post.json"), "rb").read() == theirs
	step = post.Load(second)["steps"]["copy"]
	assert step["state"] == "failed" and "already holds another recording's files" in step["message"], step
	assert "nothing was copied, and nothing deleted" in step["message"] and "files" not in step


def cut_short(monkeypatch, folder):
	# The copy program stops partway (the share went away, the panel closed): part of a video in the copy, no more
	def part(dest):
		os.makedirs(os.path.join(dest, "Camera0"), exist_ok=True)
		with open(os.path.join(folder, "Camera0", "0.mp4"), "rb") as f:
			half = f.read(1000)
		with open(os.path.join(dest, "Camera0", "0.mp4"), "wb") as f:
			f.write(half)

	def copier(command, started=None):
		part((command[2] if command[0] == "robocopy" else command[-1]).rstrip("/\\"))
		return subprocess.CompletedProcess(command, 16, "", "cut short")

	def copytree(src, dst, **kwargs):
		part(dst)
		raise OSError("cut short")
	monkeypatch.setattr(post, "RunCopier", copier)
	monkeypatch.setattr(post.shutil, "copytree", copytree)


def test_a_copy_cut_short_or_made_again_goes_into_its_own_copy(tmp_path, monkeypatch):
	# Its own copy's folder, from before, holds the recording's id from the start: copied into again, not refused
	share = str(tmp_path / "share")
	os.makedirs(share)
	folder = recording(tmp_path, "2026-11-10_15-00-00")
	before = contents(folder)
	dest = os.path.join(share, "2026-11-10_15-00-00")
	with monkeypatch.context() as m:
		cut_short(m, folder)
		assert post.Main([folder, "--only", "copy", "--to", share]) == 1
	assert os.path.isfile(os.path.join(dest, "Camera0", "0.mp4")) and not os.path.isfile(os.path.join(dest,
		"session.json")) # cut short, before the rest was copied (rsync copies logs/ after the cameras)
	assert post.Main([folder, "--only", "copy", "--to", share]) == 0 # made again, by hand
	assert contents(dest) == before
	with open(os.path.join(folder, "session.json"), "w") as f: # a note added since
		f.write('{"notes": ["a note"]}')
	assert post.Main([folder, "--only", "copy", "--to", share, "--delete-after-verify", "--force"]) == 0
	assert not os.path.exists(folder) and contents(dest) == dict(before, **{"session.json": b'{"notes": ["a note"]}'})


# ------------------------------------------------------------------ the copy's own post.json says how its step ended

def copys_step(dest):
	# The copy step as the copy's folder says it (its logs/post.json): what anyone reading the share later sees
	return post.Load(dest)["steps"].get("copy", {})


def by_hand(folder, share):
	return post.Main([folder, "--only", "copy", "--to", share])


def by_the_panel(folder, share):
	queue = queue_with([])
	queue.Add(folder, share)
	return 0 if finished(queue)["state"] == "done" else 1


@pytest.mark.parametrize("run", [by_hand, by_the_panel], ids=["post", "the panel"])
@pytest.mark.parametrize("ending", ["a file not the same", "the copy program failed", "done"])
def test_the_copys_post_json_says_how_its_copy_step_ended(tmp_path, monkeypatch, run, ending):
	# The recording's post.json goes into the copy's folder before anything is copied (Claim), saying the copy step is
	# running: once the step has ended, the copy's says so too, failed or done, never still running
	share = str(tmp_path / "share")
	os.makedirs(share)
	folder = recording(tmp_path, "2026-11-10_16-00-00")
	dest = os.path.join(share, "2026-11-10_16-00-00")
	if ending == "a file not the same":
		spoil_after_copy(monkeypatch, flip_a_bit)
	elif ending == "the copy program failed":
		cut_short(monkeypatch, folder)
	assert run(folder, share) == (0 if ending == "done" else 1)
	here, there = post.Load(folder)["steps"]["copy"], copys_step(dest)
	assert here["state"] == ("done" if ending == "done" else "failed"), here
	assert there["state"] == here["state"] and there["message"] == here["message"], there
	if run is by_hand: # the copy's post.log says it too
		assert here["message"] in open(os.path.join(dest, "logs", "post.log"), encoding="utf-8").read()


@pytest.mark.parametrize("run", [by_hand, by_the_panel], ids=["post", "the panel"])
def test_a_copy_cut_short_never_says_it_is_done(tmp_path, monkeypatch, run):
	# Copied before (done), then copied again, and killed as the copy program ends (the computer switched off, the
	# panel's window closed): nothing more can be written into the copy, so what it holds by then must not say done
	share = str(tmp_path / "share")
	os.makedirs(share)
	folder = recording(tmp_path, "2026-11-10_16-10-00")
	dest = os.path.join(share, "2026-11-10_16-10-00")
	assert run(folder, share) == 0 and copys_step(dest)["state"] == "done"
	with open(os.path.join(folder, "session.json"), "w") as f: # a note added since: copied again
		f.write('{"notes": ["a note"]}')
	real, seen = post.RunCopier, []

	def copier(command, *args, **kwargs):
		out = real(command, *args, **kwargs)
		seen.append(copys_step(dest)) # what the copy says if it is killed now
		return out
	monkeypatch.setattr(post, "RunCopier", copier)
	assert (post.Main([folder, "--only", "copy", "--to", share, "--force"]) if run is by_hand else
		run(folder, share)) == 0
	assert seen and seen[0].get("state") != "done", seen
	assert copys_step(dest)["state"] == "done" # and once it has ended, done again


def test_a_copy_stopped_by_ctrl_c_says_so_in_the_copy(tmp_path, monkeypatch):
	# campy-session post by hand, Ctrl-C while the copy program runs: the step stops, and the copy says so
	share = str(tmp_path / "share")
	os.makedirs(share)
	folder = recording(tmp_path, "2026-11-10_16-20-00")
	dest = os.path.join(share, "2026-11-10_16-20-00")

	def copier(command, started=None):
		raise KeyboardInterrupt
	monkeypatch.setattr(post, "RunCopier", copier)
	with pytest.raises(KeyboardInterrupt):
		by_hand(folder, share)
	for side in (folder, dest):
		step = post.Load(side)["steps"]["copy"]
		assert step["state"] == "failed" and "stopped (Ctrl-C)" in step["message"], (side, step)


def test_a_copy_the_panel_left_says_so_in_the_copy(tmp_path, monkeypatch):
	# Close now, without the copies, while one copies: the copy's folder says it was left, not that it still runs
	share = str(tmp_path / "share")
	os.makedirs(share)
	folder = recording(tmp_path, "2026-11-10_16-30-00")
	dest = os.path.join(share, "2026-11-10_16-30-00")
	entered, release, ended = threading.Event(), threading.Event(), threading.Event()
	real, step_copy = post.RunCopier, post.StepCopy

	def copier(command, *args, **kwargs):
		entered.set()
		release.wait(20)
		return real(command, *args, **kwargs)

	def stepped(*args, **kwargs):
		try:
			return step_copy(*args, **kwargs)
		finally:
			ended.set()
	monkeypatch.setattr(post, "RunCopier", copier)
	monkeypatch.setattr(post, "StepCopy", stepped)
	queue = queue_with([])
	queue.Add(folder, share)
	assert entered.wait(30)
	try:
		assert len(queue.Leave()) == 1
		step = copys_step(dest)
		assert step["state"] == "skipped" and "the panel closed while it copied" in step["message"], step
	finally:
		release.set()
		assert ended.wait(30) # the copy it left ends before the test does


# ------------------------------------------------------------------ post.log says how the copy step ended

def result_lines(side):
	# post.log's lines of the copy step's result, as campy-session post writes them ("copy: done, ..."), stamps aside
	try:
		with open(os.path.join(side, "logs", post.POST_LOG), encoding="utf-8") as f:
			lines = [line.rstrip("\n").split(" ", 1)[-1] for line in f]
	except OSError:
		return []
	return [line for line in lines if line.startswith(("copy: done, ", "copy: failed, ", "copy: skipped, "))]


def result_line(step):
	# The copy step's result line as campy-session post writes it into post.log (post.Steps)
	return "copy: {}, {}.".format(step["state"], step["message"])


def by_hand_deleting(folder, share):
	return post.Main([folder, "--only", "copy", "--to", share, "--delete-after-verify"])


def by_the_panel_deleting(folder, share):
	queue = queue_with([])
	queue.Add(folder, share, delete=True)
	return 0 if finished(queue)["state"] == "done" else 1


@pytest.mark.parametrize("ending", ["done", "verified and deleted", "a file not the same", "the copy program failed",
	"stopped part way"])
@pytest.mark.parametrize("run", ["post", "the panel"])
def test_post_log_says_how_the_copy_step_ended(tmp_path, monkeypatch, run, ending):
	# The recording's post.log, and the copy's, end the copy step with its result line, the panel's copy as post's by
	# hand: what a person reads to know how it ended (and, failed, to copy it again)
	share = str(tmp_path / "share")
	os.makedirs(share)
	folder = recording(tmp_path, "2026-11-10_16-40-00")
	dest = os.path.join(share, "2026-11-10_16-40-00")
	if ending == "a file not the same":
		spoil_after_copy(monkeypatch, flip_a_bit)
	elif ending == "the copy program failed":
		cut_short(monkeypatch, folder)
	elif ending == "stopped part way":
		def gone(*args, **kwargs):
			raise OSError("the share went away")
		monkeypatch.setattr(copycheck, "Check", gone)
	deleting = ending == "verified and deleted"
	copy = {("post", False): by_hand, ("post", True): by_hand_deleting, ("the panel", False): by_the_panel,
		("the panel", True): by_the_panel_deleting}[run, deleting]
	assert copy(folder, share) == (0 if ending in ("done", "verified and deleted") else 1)
	step = copys_step(dest) if deleting else post.Load(folder)["steps"]["copy"]
	line = result_line(step)
	assert step["state"] == ("done" if ending in ("done", "verified and deleted") else "failed"), step
	if deleting:
		assert not os.path.exists(folder)
	else:
		assert result_lines(folder) == [line], (line, result_lines(folder))
	assert result_lines(dest) == [line], (line, result_lines(dest))


@pytest.mark.parametrize("copying", [True, False], ids=["while it copied", "before its copy"])
def test_post_log_says_a_copy_the_panel_left(tmp_path, monkeypatch, copying):
	# Close now, without the copies: the recording's post.log says it was left, with the command that copies it by
	# hand; the copy's too, once its folder was claimed
	share = str(tmp_path / "share")
	os.makedirs(share)
	first, second = recording(tmp_path, "2026-11-10_16-50-00"), recording(tmp_path, "2026-11-10_16-55-00")
	folder = first if copying else second
	dest = os.path.join(share, os.path.basename(folder))
	entered, release, ended = threading.Event(), threading.Event(), threading.Event()
	real, step_copy = post.RunCopier, post.StepCopy

	def copier(command, *args, **kwargs):
		entered.set()
		release.wait(20)
		return real(command, *args, **kwargs)

	def stepped(*args, **kwargs):
		try:
			return step_copy(*args, **kwargs)
		finally:
			ended.set()
	monkeypatch.setattr(post, "RunCopier", copier)
	monkeypatch.setattr(post, "StepCopy", stepped)
	queue = queue_with([])
	queue.Add(first, share)
	queue.Add(second, share) # waits behind the first
	assert entered.wait(30)
	try:
		assert len(queue.Leave()) == 2
		step = post.Load(folder)["steps"]["copy"]
		line = result_line(step)
		assert step["state"] == "skipped" and '--only copy --to "{}"'.format(share) in line, step
		assert result_lines(folder) == [line], (line, result_lines(folder))
		if copying:
			assert result_lines(dest) == [line], (line, result_lines(dest))
		else:
			assert not os.path.exists(dest)
	finally:
		release.set()
		assert ended.wait(30) # the copy it left ends before the test does


def test_a_copy_that_ended_is_not_left_after_it(tmp_path, monkeypatch):
	# The panel closes just after a copy failed, its result in post.json and post.log: not marked left after it (that
	# said, in both, that a copy that had ended was left, and replaced its result)
	share = str(tmp_path / "share")
	os.makedirs(share)
	folder = recording(tmp_path, "2026-11-10_17-00-00")
	cut_short(monkeypatch, folder)
	entered, release = threading.Event(), threading.Event()
	real = post.CopyResult

	def slow(*args, **kwargs):
		entered.set()
		release.wait(20)
		return real(*args, **kwargs)
	monkeypatch.setattr(post, "CopyResult", slow)
	queue = queue_with([])
	queue.Add(folder, share)
	assert entered.wait(30)
	try:
		assert queue.Leave() == [] and len(queue.Pending()) == 1
	finally:
		release.set()
	job = finished(queue)
	step = post.Load(folder)["steps"]["copy"]
	assert job["state"] == step["state"] == "failed", (job, step)
	assert result_lines(folder) == [result_line(step)]
def full_disk(src, dst):
	# The disk fills as the file is written (or the share drops): its first bytes there, then ENOSPC
	with open(src, "rb") as f, open(dst, "wb") as g:
		g.write(f.read(10))
		raise OSError(errno.ENOSPC, "No space left on device")


def test_a_full_disk_as_the_copy_starts_leaves_its_post_json_whole(tmp_path, monkeypatch):
	# Copied into again after a copy cut short: the copy's logs/post.json (its id) is put there first (Claim). A disk
	# that fills as it is written leaves the one from before whole, so once there is room the copy goes on in its own
	# folder, not refused as another recording's
	share = str(tmp_path / "share")
	os.makedirs(share)
	folder = recording(tmp_path, "2026-11-10_16-00-00")
	before = contents(folder)
	dest = os.path.join(share, "2026-11-10_16-00-00")
	with monkeypatch.context() as m:
		cut_short(m, folder)
		assert post.Main([folder, "--only", "copy", "--to", share]) == 1
	saved = open(os.path.join(dest, "logs", post.POST_JSON), "rb").read()
	with monkeypatch.context() as m:
		m.setattr(post.shutil, "copyfile", full_disk)
		with pytest.raises(OSError):
			post.Claim(folder, dest)
	assert open(os.path.join(dest, "logs", post.POST_JSON), "rb").read() == saved
	assert not os.path.exists(os.path.join(dest, "logs", post.POST_JSON + ".tmp"))
	assert post.OtherCopy(folder, dest) is None
	assert post.Main([folder, "--only", "copy", "--to", share, "--force"]) == 0
	assert contents(dest) == before


def test_a_full_disk_as_posts_logs_are_copied_again_leaves_the_copys_whole(tmp_path, monkeypatch):
	# Post's logs copied again into the copy after the check (CopyFiles): a write cut short there leaves the copy's
	# post.json and post.log as they were, never a part of the new ones
	here, there = two_sides(tmp_path)
	for side, text in ((here, '{"id": "abc", "steps": {"copy": {"state": "done"}}}'), (there, '{"id": "abc"}')):
		(side / "logs").mkdir()
		(side / "logs" / "post.json").write_text(text)
		(side / "logs" / "post.log").write_text("a line\n" * (2 if side == here else 1))
	monkeypatch.setattr(copycheck.shutil, "copyfile", full_disk)
	for name in ("logs/post.json", "logs/post.log"):
		ok, why, _ = copycheck.CopyFiles(str(here), str(there), [name])
		assert not ok and "No space left" in why
	assert (there / "logs" / "post.json").read_text() == '{"id": "abc"}'
	assert (there / "logs" / "post.log").read_text() == "a line\n"
	assert sorted(os.listdir(there / "logs")) == ["post.json", "post.log"]


def test_a_full_disk_as_post_json_is_saved_leaves_it_whole(tmp_path, monkeypatch):
	# Each step's result saved (Save): written beside it and moved into place, so a write that fails part way leaves
	# the one from before, its id and every step's result
	folder = recording(tmp_path, "2026-11-10_17-00-00")
	post.Save(folder, {"schema": 1, "steps": {"copy": {"state": "done", "message": "copied"}}})
	saved = post.Load(folder)

	def dump(state, f, **kwargs):
		f.write('{"schema": 1, "st')
		raise OSError(errno.ENOSPC, "No space left on device")
	monkeypatch.setattr(post.strictjson, "dump", dump)
	with pytest.raises(OSError):
		post.Save(folder, dict(saved, steps={}))
	assert post.Load(folder) == saved and saved["id"]


# ------------------------------------------------------------------ gaps found by mutation testing

def two_sides(tmp_path, data=b"x" * (3 * 4096 + 100)):
	here, there = tmp_path / "here", tmp_path / "there"
	for side in (here, there):
		(side / "Camera0").mkdir(parents=True)
		(side / "Camera0" / "0.mp4").write_bytes(data)
		(side / "notes.txt").write_bytes(b"a note\n")
	return here, there


class ShortReads:
	"""A file that gives at most 1000 bytes a read, as a network share's can."""

	def __init__(self, data):
		self.data, self.at = data, 0

	def read(self, n):
		got = self.data[self.at:self.at + min(n, 1000)]
		self.at += len(got)
		return got


def test_read_all_goes_on_after_a_short_read():
	assert copycheck.ReadAll(ShortReads(b"y" * 5000), 4500) == b"y" * 4500
	assert copycheck.ReadAll(ShortReads(b"y" * 5000), 8000) == b"y" * 5000


def test_pace_counts_every_byte_of_the_check():
	pace = copycheck.Pace(rate=10e6)
	t0 = time.monotonic()
	for _ in range(4):
		pace.Wait(1_000_000)
	assert time.monotonic() - t0 >= 0.35 # 4 MB at 10 MB/s


def test_a_file_written_to_while_it_is_checked_is_not_verified(tmp_path, monkeypatch):
	# A recording still being written: the file grows on both sides after its first piece is read. (Pieces of
	# 4096 bytes: a multiple of a sector, as Windows' unbuffered reads need.)
	monkeypatch.setattr(copycheck, "CHUNK", 4096)
	here, there = two_sides(tmp_path)
	grown = []

	def done(n):
		if not grown:
			for side in (here, there):
				with open(side / "Camera0" / "0.mp4", "ab") as f:
					f.write(b"z" * 3000)
			grown.append(1)
	r = copycheck.CompareFile(str(here / "Camera0" / "0.mp4"), str(there / "Camera0" / "0.mp4"), done)
	assert r["result"] == "mismatch" and "the file changed?" in r["why"]


def test_a_stop_ends_the_check_part_way_through_a_file(tmp_path, monkeypatch):
	monkeypatch.setattr(copycheck, "CHUNK", 4096)
	here, there = two_sides(tmp_path)
	asked = []
	stop = lambda: asked.append(1) or len(asked) > 2
	r = copycheck.CompareFile(str(here / "Camera0" / "0.mp4"), str(there / "Camera0" / "0.mp4"), stop=stop)
	assert (r["result"], r["why"], r["sha256"]) == ("stopped", "the check was stopped part way through it", None)


def test_a_stopped_check_reads_no_more_files(tmp_path, monkeypatch):
	here, there = two_sides(tmp_path)
	monkeypatch.setattr(copycheck, "ReadBack", lambda path: pytest.fail("read a file after the stop"))
	files, _, _ = copycheck.Check(str(here), str(there), stop=lambda: True, rate=0)
	assert [(f["result"], f["why"]) for f in files] == [("stopped", "the check was stopped before it")] * 2


def stop_at(monkeypatch, name, pieces):
	# A stop asked (Ctrl-C at campy-session's console: session.Post's stop) once the check is this many pieces into
	# the file of this name (None: just after it was compared)
	real, at = copycheck.CompareFile, {"in": False, "after": False, "asked": 0}

	def compare(src, *args, **kwargs):
		if os.path.basename(src) != name:
			return real(src, *args, **kwargs)
		at["in"] = True
		r = real(src, *args, **kwargs)
		at["after"] = True
		return r
	monkeypatch.setattr(copycheck, "CompareFile", compare)

	def stop():
		if pieces is None:
			return at["after"]
		if at["in"]:
			at["asked"] += 1 # CompareFile asks once before each piece
		return at["asked"] > pieces
	return stop


def test_a_check_stopped_part_way_is_said_stopped_not_files_not_the_same(tmp_path, monkeypatch):
	# Ctrl-C while the copy is checked: the check ends part way through a video. Said as a check not finished, never
	# as files not the same in the copy, nor as verified, and nothing deleted though the delete was asked for
	monkeypatch.setattr(copycheck, "CHUNK", 4096)
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-10_14-00-00")
	before = contents(folder)
	stop = stop_at(monkeypatch, "0.mp4", 3)
	results = post.Run(folder, {"copy": {"to": str(share)}}, only=["copy"], stop=stop, out=open(os.devnull, "w"),
		delete=True)
	state, message = results["copy"]
	assert state == "failed" and "not the same" not in message, message
	assert "stopped" in message and "not finished" in message, message
	assert "local" not in results and contents(folder) == before # all of it still here
	step = post.Load(folder)["steps"]["copy"]
	assert step["mismatched"] == 0, step
	results_of = {f["file"]: f["result"] for f in step["files"]}
	assert results_of["Camera0/0.mp4"] == "stopped" and results_of["spikeglx/run_g0_t0.imec0.ap.bin"] == "stopped"
	assert step["verified"] == list(results_of.values()).count("verified") < len(results_of)
	log = open(os.path.join(folder, "logs", "post.log"), encoding="utf-8").read()
	assert "not the same" not in log


def test_a_mismatch_found_before_a_stop_is_still_said(tmp_path, monkeypatch):
	# A byte that differs, found before the stop: said as not the same, and the check as not finished
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-10_14-05-00")
	spoil_after_copy(monkeypatch, lambda dest: flip_a_bit(dest))
	stop = stop_at(monkeypatch, "0.mp4", None)
	results = post.Run(folder, {"copy": {"to": str(share)}}, only=["copy"], stop=stop, out=open(os.devnull, "w"),
		delete=True)
	state, message = results["copy"]
	assert state == "failed" and "1 of " in message and "not the same" in message, message
	assert "Camera0/0.mp4 differs from byte 123,457" in message and "not finished" in message, message
	assert os.path.isdir(folder) and "local" not in results
	step = post.Load(folder)["steps"]["copy"]
	assert step["mismatched"] == 1, step
	assert {f["file"]: f["result"] for f in step["files"]}["spikeglx/run_g0_t0.imec0.ap.bin"] == "stopped"


def test_the_checks_progress_ends_at_its_total(tmp_path):
	here, there = two_sides(tmp_path)
	said = []
	files, _, total = copycheck.Check(str(here), str(there), progress=lambda done, all_: said.append((done, all_)),
		rate=0)
	assert all(f["result"] == "verified" for f in files)
	assert said[-1] == (total, total) and total == 3 * 4096 + 100 + len(b"a note\n")


def test_a_log_that_copies_wrong_or_is_written_to_meanwhile_is_not_taken(tmp_path, monkeypatch):
	here, there = two_sides(tmp_path)
	real = shutil.copyfile

	def bad_copy(src, dst):
		real(src, dst)
		with open(dst, "r+b") as f:
			f.write(b"!")
	monkeypatch.setattr(copycheck.shutil, "copyfile", bad_copy)
	ok, why, _ = copycheck.CopyFiles(str(here), str(there), ["notes.txt"])
	assert not ok and "mismatch" in why

	def written_meanwhile(src, dst):
		real(src, dst)
		st = os.stat(src)
		os.utime(src, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000)) # the same size, written to
	monkeypatch.setattr(copycheck.shutil, "copyfile", written_meanwhile)
	ok, why, _ = copycheck.CopyFiles(str(here), str(there), ["notes.txt"])
	assert not ok and "written to while it was copied" in why


def test_changed_says_files_gone_or_written_to_since_the_check(tmp_path):
	here, _ = two_sides(tmp_path)
	snapshot = copycheck.Snapshot(str(here))
	os.remove(here / "notes.txt")
	assert "gone since the check: notes.txt" in copycheck.Changed(str(here), snapshot)
	snapshot = copycheck.Snapshot(str(here))
	st = os.stat(here / "Camera0" / "0.mp4")
	os.utime(here / "Camera0" / "0.mp4", ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
	assert "written to since the check: Camera0/0.mp4" in copycheck.Changed(str(here), snapshot)


def test_a_folder_whose_open_files_cant_be_told_is_kept(tmp_path, monkeypatch):
	here, there = two_sides(tmp_path)
	snapshot = copycheck.Snapshot(str(here))

	def cant_tell(folder):
		raise OSError("can't tell which files are open on this system")
	monkeypatch.setattr(copycheck, "OpenFiles", cant_tell)
	deleted, said = copycheck.Delete(str(here), snapshot, str(there))
	assert not deleted and "can't tell" in said and (here / "Camera0" / "0.mp4").exists()


def test_a_file_written_as_the_folder_is_moved_aside_keeps_it_under_its_name(tmp_path, monkeypatch):
	# Something writes into the folder between the last look and the rename: it is compared again once moved
	# aside, kept, and given its name back
	here, there = two_sides(tmp_path)
	snapshot = copycheck.Snapshot(str(here))
	monkeypatch.setattr(copycheck, "OpenFiles", lambda folder: [])
	real = os.rename

	def rename_then_written(a, b):
		real(a, b)
		if b.endswith(copycheck.DELETING):
			(tmp_path / ("here" + copycheck.DELETING) / "late.txt").write_text("late\n")
	monkeypatch.setattr(copycheck.os, "rename", rename_then_written)
	deleted, said = copycheck.Delete(str(here), snapshot, str(there))
	assert not deleted and "new since the check: late.txt" in said
	assert (here / "late.txt").exists() and not (tmp_path / ("here" + copycheck.DELETING)).exists()


def test_a_folder_left_from_an_earlier_deletion_is_not_replaced(tmp_path, monkeypatch):
	here, there = two_sides(tmp_path)
	snapshot = copycheck.Snapshot(str(here))
	monkeypatch.setattr(copycheck, "OpenFiles", lambda folder: [])
	(tmp_path / ("here" + copycheck.DELETING)).mkdir() # empty: a rename onto it would succeed on Linux
	deleted, said = copycheck.Delete(str(here), snapshot, str(there))
	assert not deleted and "is there already" in said and (here / "Camera0" / "0.mp4").exists()


def test_a_link_the_removal_refused_is_not_taken_for_done(tmp_path):
	target = tmp_path / "elsewhere.txt"
	target.write_text("not the recording's\n")
	link = tmp_path / "link"
	try:
		os.symlink(target, link)
	except (OSError, NotImplementedError):
		pytest.skip("can't make a symbolic link here")
	refused = PermissionError("refused")
	with pytest.raises(PermissionError):
		copycheck._Writable(os.unlink, str(link), (None, refused))
	assert link.is_symlink() and target.read_text() == "not the recording's\n"


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="Linux's /proc")
def test_a_program_whose_working_folder_is_the_recording_keeps_it(tmp_path):
	here, _ = two_sides(tmp_path)
	shell = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], cwd=str(here))
	try:
		time.sleep(0.2)
		busy = copycheck.OpenFiles(str(here))
		assert any("process {}".format(shell.pid) in b for b in busy)
	finally:
		shell.kill()
		shell.wait()


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="Linux's /proc")
def test_a_file_open_in_a_folder_whose_name_starts_the_same_is_not_in_it(tmp_path):
	here, _ = two_sides(tmp_path)
	(tmp_path / "here-2").mkdir()
	with open(tmp_path / "here-2" / "other.bin", "wb"):
		assert copycheck.OpenFiles(str(here)) == []


# ------------------------------------------------------------------ two copies of one recording at once

@pytest.mark.parametrize("first", ["panel", "hand"])
def test_two_copies_of_one_recording_at_once_wait_for_each_other_and_one_deletes(tmp_path, monkeypatch, first):
	# The panel's copy and one by hand (campy-session post --only copy), both deleting after the check: the second
	# waits for the first's copy, check and delete, says once what it waits for, then says the recording was copied
	# and deleted by the other, not that its files are missing; exactly one deletes it
	import io
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-29_10-00-00")
	before = contents(folder)
	holder = "campy panel copies" if first == "panel" else "copy by hand"
	in_check, release = threading.Event(), threading.Event()
	real_check, real_delete = copycheck.Check, copycheck.Delete
	deleted = []

	def check(*args, **kwargs): # the first copy held in its check, while the other starts
		if threading.current_thread().name == holder:
			in_check.set()
			release.wait(30)
		return real_check(*args, **kwargs)

	def delete(*args, **kwargs):
		got = real_delete(*args, **kwargs)
		deleted.append((threading.current_thread().name, got))
		return got
	monkeypatch.setattr(copycheck, "Check", check)
	monkeypatch.setattr(copycheck, "Delete", delete)
	said, sent, out, by_hand = [], [], io.StringIO(), {}
	queue = copyqueue.CopyQueue(say=said.append, out=open(os.devnull, "w"),
		alert=lambda key, text, severity: sent.append((key, text)))
	hand = threading.Thread(name="copy by hand", target=lambda: by_hand.update(post.Run(folder,
		{"copy": {"to": str(share)}}, only=["copy"], out=out, delete=True)))
	waiting = "Another copy of this recording is running"
	if first == "panel":
		queue.Add(folder, str(share), delete=True)
		assert in_check.wait(30)
		hand.start()
		t0 = time.monotonic()
		while waiting not in out.getvalue() and hand.is_alive() and time.monotonic() - t0 < 10:
			time.sleep(0.05)
	else:
		hand.start()
		assert in_check.wait(30)
		queue.Add(folder, str(share), delete=True)
		t0 = time.monotonic()
		while not any(waiting in s for s in said) and queue.Pending() and time.monotonic() - t0 < 10:
			time.sleep(0.05)
	release.set()
	job = finished(queue)
	hand.join(60)
	assert not hand.is_alive()
	assert [got for _, got in deleted if got[0]] and len([got for _, got in deleted if got[0]]) == 1, deleted
	assert not os.path.exists(folder)
	assert contents(str(share / "2026-11-29_10-00-00")) == before
	assert sent == [], sent
	assert job["state"] == "done", job
	assert by_hand["copy"][0] == "done" and by_hand["local"][0] == "deleted", by_hand
	if first == "panel":
		assert "deleted from this computer" in job["message"]
		assert out.getvalue().count(waiting) == 1, out.getvalue()
		assert "process {}".format(os.getpid()) in out.getvalue() and "the panel's copy" in out.getvalue()
		assert "by another copy of it" in by_hand["copy"][1], by_hand
	else:
		assert sum(waiting in s for s in said) == 1, said
		assert any("campy-session post" in s for s in said if waiting in s), said
		assert "by another copy of it" in job["message"] and "by another copy of it" in job["local"], job
		assert "deleted from this computer" in by_hand["local"][1]


def test_a_copys_lock_ends_with_the_process_that_held_it(tmp_path):
	# A copy killed (or a power cut) part way never leaves the recording locked; while it lives, the next copy waits,
	# saying for what; the lock is never one of the recording's files, nor an open file in it
	folder = recording(tmp_path, "2026-11-29_11-00-00")
	files = copycheck.Files(folder)
	root = os.path.dirname(os.path.dirname(os.path.abspath(post.__file__)))
	env = dict(os.environ, PYTHONPATH=root + os.pathsep + os.environ.get("PYTHONPATH", ""))
	child = subprocess.Popen([sys.executable, "-c", "import sys, time; from campy import post; "
		"post.CopyLock(sys.argv[1]).Take('a test copy'); print('held', flush=True); time.sleep(60)", folder],
		stdout=subprocess.PIPE, text=True, env=env)
	try:
		assert child.stdout.readline().strip() == "held"
		said, t0 = [], time.monotonic()
		lock = post.CopyLock(folder)
		assert not lock.Take("this test", say=said.append, stop=lambda: time.monotonic() - t0 > 1.5)
		assert len(said) == 1 and "a test copy, process {}".format(child.pid) in said[0], said
		assert copycheck.Files(folder) == files # nothing of the lock's in the recording
		if sys.platform != "darwin":
			assert copycheck.OpenFiles(folder) == []
	finally:
		child.kill()
		child.wait()
	t0 = time.monotonic()
	assert lock.Take("this test", stop=lambda: time.monotonic() - t0 > 20)
	assert copycheck.OpenFiles(folder) == [] if sys.platform != "darwin" else True
	lock.Release()
	assert not os.path.exists(lock.path)


# ------------------------------------------------------------------ a copy on this computer's own share

def mounted_from(monkeypatch, share, server, fstype):
	# The copy's folder on a network share (SMB or NFS) from server: on Linux and macOS in the mount table
	# (copycheck.Mounts), on Windows its drive mapped to \\server\share (copycheck.WinRemote). A share has a device
	# number of its own: SameDisk says elsewhere (the autouse fixture), as the real one would
	point = os.path.realpath(str(share))
	source = "{}:/export".format(server) if fstype.startswith("nfs") else "//{}/share".format(server)
	monkeypatch.setattr(copycheck, "Mounts", lambda: [("/", "ext4", "/dev/nvme0n1p2", "rw"),
		(point, fstype, source, "rw")], raising=False)
	monkeypatch.setattr(copycheck, "WinRemote", lambda drive: "\\\\{}\\share".format(server.strip("[]")),
		raising=False)


OWN_SERVERS = [("localhost", "cifs"), ("127.0.0.1", "nfs4"), ("[::1]", "nfs"), ("this computer's name", "smb3")]


@pytest.mark.parametrize("server,fstype", OWN_SERVERS)
def test_a_copy_on_this_computers_own_share_keeps_the_recording(tmp_path, monkeypatch, server, fstype):
	# This computer's own disk mounted back as a share (//localhost/share, 127.0.0.1:/export, its own name; on
	# Windows \\localhost\share): its device number is the share's, not the disk's, yet the copy is on this computer.
	# Deleting the recording would leave its only copy here: kept, said why
	server = socket.gethostname() if server == "this computer's name" else server
	share = tmp_path / "share"
	share.mkdir()
	mounted_from(monkeypatch, share, server, fstype)
	folder = recording(tmp_path, "2026-11-29_12-00-00")
	before = contents(folder)
	results = post.Run(folder, {"copy": {"to": str(share)}}, only=["copy"], out=open(os.devnull, "w"), delete=True)
	assert results["copy"][0] == "done", results
	local, text = results["local"]
	assert local == "kept" and "this computer's own share" in text, text
	assert contents(folder) == before and not os.path.exists(folder + copycheck.DELETING)
	assert contents(str(share / "2026-11-29_12-00-00")) == before


def test_the_panels_copy_on_this_computers_own_share_keeps_it(tmp_path, monkeypatch):
	share = tmp_path / "share"
	share.mkdir()
	mounted_from(monkeypatch, share, "localhost", "cifs")
	folder = recording(tmp_path, "2026-11-29_12-10-00")
	before = contents(folder)
	sent = []
	queue = queue_with(sent)
	queue.Add(folder, str(share), delete=True)
	job = finished(queue)
	assert job["state"] == "done" and "this computer's own share" in job["local"], job
	assert contents(folder) == before
	assert len(sent) == 1 and "not deleted from this computer" in sent[0][1], sent


@pytest.mark.parametrize("fstype", ["cifs", "nfs4"])
def test_a_copy_on_another_servers_share_still_deletes(tmp_path, monkeypatch, fstype):
	share = tmp_path / "share"
	share.mkdir()
	mounted_from(monkeypatch, share, "192.0.2.10", fstype) # a documentation address: no computer's own
	folder = recording(tmp_path, "2026-11-29_12-20-00")
	results = post.Run(folder, {"copy": {"to": str(share)}}, only=["copy"], out=open(os.devnull, "w"), delete=True)
	assert results["local"][0] == "deleted" and not os.path.exists(folder), results


def test_an_unreadable_mount_table_deletes_as_before(tmp_path, monkeypatch):
	# Can't tell where the share is from: the device numbers alone decide, as before
	share = tmp_path / "share"
	share.mkdir()
	monkeypatch.setattr(copycheck, "Mounts", lambda: None)
	monkeypatch.setattr(copycheck, "WinRemote", lambda drive: None)
	folder = recording(tmp_path, "2026-11-29_12-30-00")
	results = post.Run(folder, {"copy": {"to": str(share)}}, only=["copy"], out=open(os.devnull, "w"), delete=True)
	assert results["local"][0] == "deleted", results


def test_the_mount_tables_are_read_as_each_system_writes_them():
	mountinfo = (
		"22 1 259:2 / / rw,relatime shared:1 - ext4 /dev/nvme0n1p2 rw\n"
		"90 22 0:51 / /mnt/back\\040up rw,relatime shared:60 - cifs //localhost/rec rw,vers=3.1.1,addr=127.0.0.1\n"
		"91 22 0:52 / /mnt/nfs rw,relatime - nfs4 [::1]:/export rw,vers=4.2,clientaddr=::1,addr=::1\n")
	assert copycheck.ParseMountinfo(mountinfo) == [("/", "ext4", "/dev/nvme0n1p2", "rw"),
		("/mnt/back up", "cifs", "//localhost/rec", "rw,vers=3.1.1,addr=127.0.0.1"),
		("/mnt/nfs", "nfs4", "[::1]:/export", "rw,vers=4.2,clientaddr=::1,addr=::1")]
	mount = ("/dev/disk3s1s1 on / (apfs, sealed, local, read-only, journaled)\n"
		"//me@localhost/rec on /Volumes/rec (smbfs, nodev, nosuid, mounted by me)\n"
		"files:/export on /Volumes/my files (nfs, asynchronous)\n")
	assert copycheck.ParseMountOutput(mount) == [("/", "apfs", "/dev/disk3s1s1", "sealed, local, read-only, journaled"),
		("/Volumes/rec", "smbfs", "//me@localhost/rec", "nodev, nosuid, mounted by me"),
		("/Volumes/my files", "nfs", "files:/export", "asynchronous")]
	mounts = copycheck.ParseMountinfo(mountinfo)
	assert copycheck.MountOf("/mnt/back up/rec1", mounts)[1] == "cifs"
	assert copycheck.MountOf("/mnt/back upper", mounts)[1] == "ext4"
	assert copycheck.Server("cifs", "//me@localhost/rec", "addr=127.0.0.1") == ("localhost", ["127.0.0.1"])
	assert copycheck.Server("nfs4", "[::1]:/export", "clientaddr=::2,addr=::1") == ("::1", ["::1"])
	assert copycheck.Server("smbfs", "//dom;me@files:445/rec", "") == ("files", [])
	assert copycheck.Server("ext4", "/dev/sda1", "") is None
	assert copycheck.UncServer("\\\\localhost\\rec\\2026") == "localhost"
	assert copycheck.UncServer("\\\\?\\UNC\\127.0.0.1\\rec\\2026") == "127.0.0.1"
	assert copycheck.UncServer("//files/rec") == "files"
	assert copycheck.UncServer("C:\\data") is None and copycheck.UncServer("\\\\?\\C:\\data") is None


def test_this_computer_is_told_apart_from_other_servers(monkeypatch):
	monkeypatch.setattr(copycheck, "OwnAddresses", lambda: {"10.1.2.3", "fe80::1"})
	monkeypatch.setattr(copycheck, "Resolve", lambda host: {"rig.example.org": ["10.1.2.3"],
		"files.example.org": ["10.9.9.9"]}.get(host, []))
	for own in ("localhost", "LOCALHOST.", "127.0.0.1", "127.0.1.1", "::1", "[::1]", "::ffff:127.0.0.1",
			socket.gethostname(), "10.1.2.3", "fe80::1%eth0", "rig.example.org"):
		assert copycheck.ThisComputer(own), own
	for other in ("files.example.org", "192.0.2.10", "unknown.example.org", ""):
		assert not copycheck.ThisComputer(other), other
	assert copycheck.ThisComputer("files.example.org", ["127.0.0.1"]) # the mount's own address says so


def hold_lock(folder, wrap=()):
	# Another process holding folder's copy lock (post.CopyLock), reached by the path folder; wrap: what it runs in
	# (unshare, for a mount of its own). It says "held" once it holds it, and makes no progress unless asked to
	root = os.path.dirname(os.path.dirname(os.path.abspath(post.__file__)))
	env = dict(os.environ, PYTHONPATH=root + os.pathsep + os.environ.get("PYTHONPATH", ""))
	code = "import sys, time; from campy import post; lock = post.CopyLock(sys.argv[1]); lock.Take('a test copy'); " \
		"print('held', flush=True); time.sleep(60)"
	child = subprocess.Popen(list(wrap) + [sys.executable, "-c", code, folder], stdout=subprocess.PIPE, text=True,
		env=env)
	held = child.stdout.readline().strip() == "held"
	return child, held


def another_path(tmp_path, folder, how):
	"""
	(a second path to folder, how the holder process runs to see it there, a cleanup): a symlink (a junction on
	Windows) to its parent, or the parent reached another way that resolving links doesn't undo: a bind mount (Linux,
	in a mount namespace of the holder's own), a drive letter (subst, Windows), another case (macOS's
	case-insensitive disks)
	"""
	parent, name = os.path.split(folder)
	if how == "link":
		link = str(tmp_path / "link")
		if sys.platform == "win32":
			import _winapi
			_winapi.CreateJunction(parent, link)
		else:
			os.symlink(parent, link)
		return os.path.join(link, name), (), lambda: None
	if sys.platform.startswith("linux"):
		if not shutil.which("unshare"):
			pytest.skip("no unshare, for a bind mount")
		mount = str(tmp_path / "mnt")
		os.mkdir(mount)
		wrap = ["unshare", "-rm", "sh", "-c", 'mount --bind "$0" "$1" && shift && exec "$@"', parent, mount]
		if subprocess.run(wrap + ["true"], capture_output=True).returncode != 0:
			pytest.skip("no mount namespace of its own here (unprivileged user namespaces off)")
		return os.path.join(mount, name), wrap, lambda: None
	if sys.platform == "win32":
		import string
		used = {d[0].upper() for d in os.listdrives()} if hasattr(os, "listdrives") else set()
		for letter in reversed(string.ascii_uppercase[3:]):
			if letter not in used and not os.path.exists(letter + ":\\") and \
					subprocess.run(["subst", letter + ":", parent], capture_output=True).returncode == 0:
				return letter + ":\\" + name, (), lambda: subprocess.run(["subst", letter + ":", "/D"],
					capture_output=True)
		pytest.skip("no drive letter free for subst")
	other = folder.swapcase()
	if other == folder or not os.path.isdir(other) or not os.path.samefile(other, folder):
		pytest.skip("a case-sensitive disk")
	return other, (), lambda: None


@pytest.mark.parametrize("how", ["link", "mount"])
def test_two_paths_to_one_recording_wait_for_each_other(tmp_path, how):
	# The panel copies the recording by its own path while a copy by hand reaches it another way (a link, a bind
	# mount, a drive letter): one recording, so one copy at a time; the other waits, saying for what
	folder = recording(tmp_path, "2026-11-29_12-00-00")
	other, wrap, cleanup = another_path(tmp_path, folder, how)
	try:
		child, held = hold_lock(other, wrap)
		try:
			assert held
			said, t0 = [], time.monotonic()
			lock = post.CopyLock(folder)
			assert not lock.Take("this test", say=said.append, stop=lambda: time.monotonic() - t0 > 1.5), \
				"took the lock another process holds through another path to the same recording"
			assert len(said) == 1 and "a test copy, process" in said[0], said
		finally:
			child.kill()
			child.wait()
		t0 = time.monotonic()
		assert lock.Take("this test", stop=lambda: time.monotonic() - t0 > 20)
		lock.Release()
	finally:
		cleanup()


def test_a_copy_waiting_behind_a_stalled_one_says_so(tmp_path):
	# The copy it waits for holds the lock but makes no progress (a hung share, a copy program stuck): the waiting
	# copy says, besides what it waits for, that the other seems stalled, since when, who holds it and how to end it;
	# it still waits (a copy may take two days), and Ctrl-C (stop) still stops it
	folder = recording(tmp_path, "2026-11-29_13-00-00")
	child, held = hold_lock(folder)
	try:
		assert held
		said, t0 = [], time.monotonic()
		lock = post.CopyLock(folder)
		lock.STALL_S = 1.0 # 15 minutes on the rig (post.COPY_WAIT_STALL_S)
		assert not lock.Take("this test", say=said.append, stop=lambda: time.monotonic() - t0 > 3.0)
		stalled = [s for s in said if "seems stalled" in s]
		assert len(stalled) == 1, said
		assert "process {}".format(child.pid) in stalled[0] and "a test copy" in stalled[0], stalled
		assert "since" in stalled[0] and ("taskkill" if sys.platform == "win32" else "kill") in stalled[0], stalled
		assert child.poll() is None # never stolen from it, nor ended
	finally:
		child.kill()
		child.wait()


def test_a_copy_moving_slowly_is_never_called_stalled(tmp_path):
	# The copy it waits for makes progress, however slowly: nothing said of a stall; once it stops making any, said once
	folder = recording(tmp_path, "2026-11-29_14-00-00")
	holder = post.CopyLock(folder)
	holder.WRITE_S = 0.1
	assert holder.Take("a slow copy")
	moving = threading.Event()
	moving.set()

	def run():
		n = 0
		while moving.is_set():
			n += 1000
			holder.Moved(n, "copying")
			time.sleep(0.2)
	thread = threading.Thread(target=run, daemon=True)
	thread.start()
	try:
		said, t0 = [], time.monotonic()
		lock = post.CopyLock(folder)
		lock.STALL_S = 1.0
		assert not lock.Take("this test", say=said.append, stop=lambda: time.monotonic() - t0 > 2.5)
		assert len(said) == 1 and not any("stalled" in s for s in said), said
		moving.clear()
		thread.join(5)
		said, t0 = [], time.monotonic()
		assert not lock.Take("this test", say=said.append, stop=lambda: time.monotonic() - t0 > 2.5)
		stalled = [s for s in said if "seems stalled" in s]
		assert len(stalled) == 1 and "while copying" in stalled[0] and "a slow copy" in stalled[0], said
	finally:
		moving.clear()
		holder.Release()


def test_a_hand_copy_waiting_behind_a_stalled_copy_says_so_and_stops_on_ctrl_c(tmp_path, monkeypatch):
	import io
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-29_15-00-00")
	monkeypatch.setattr(post.CopyLock, "STALL_S", 1.0)
	child, held = hold_lock(folder)
	try:
		assert held
		out, t0 = io.StringIO(), time.monotonic()
		results = post.Run(folder, {"copy": {"to": str(share)}}, only=["copy"], out=out, delete=True,
			stop=lambda: time.monotonic() - t0 > 3.0)
		assert results["copy"] == ("skipped", "stopped (Ctrl-C) while another copy of it ran"), results
		assert out.getvalue().count("seems stalled") == 1, out.getvalue()
		assert "process {}".format(child.pid) in out.getvalue()
		assert os.path.isdir(folder) and not os.path.exists(share / "2026-11-29_15-00-00")
	finally:
		child.kill()
		child.wait()


def test_the_panels_copy_waiting_behind_a_stalled_copy_sends_one_alert(tmp_path, monkeypatch):
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-29_16-00-00")
	monkeypatch.setattr(post.CopyLock, "STALL_S", 1.0)
	child, held = hold_lock(folder)
	try:
		assert held
		said, sent = [], []
		queue = copyqueue.CopyQueue(say=said.append, out=open(os.devnull, "w"),
			alert=lambda key, text, severity: sent.append((key, text)))
		queue.Add(folder, str(share), delete=True)
		t0 = time.monotonic()
		while not sent and time.monotonic() - t0 < 20:
			time.sleep(0.05)
		time.sleep(1.5) # still stalled: no second alert for the same stall
		assert len(sent) == 1, sent
		key, text = sent[0]
		assert key == "copy/2026-11-29_16-00-00/waiting" and "seems stalled" in text, sent
		assert "process {}".format(child.pid) in text and folder in text, text
		assert queue.Pending() # still waiting, never taken over
	finally:
		child.kill()
		child.wait()
	job = finished(queue)
	assert job["state"] == "done" and not os.path.exists(folder), job
	assert len(sent) == 1, sent


@pytest.mark.parametrize("who", ["panel", "hand"])
def test_a_copy_holding_the_lock_says_how_far_it_has_got(tmp_path, monkeypatch, who):
	# What a copy waiting for it reads: this copy's process, its count of bytes so far, and what it is doing
	share = tmp_path / "share"
	share.mkdir()
	folder = recording(tmp_path, "2026-11-29_17-00-00")
	monkeypatch.setattr(post.CopyLock, "LOOK_S", 0.1)
	monkeypatch.setattr(post.CopyLock, "WRITE_S", 0.0)
	in_check, release = threading.Event(), threading.Event()
	real_check = copycheck.Check

	def check(*args, **kwargs): # held in its check, once the copy program has copied everything
		in_check.set()
		release.wait(30)
		return real_check(*args, **kwargs)
	monkeypatch.setattr(copycheck, "Check", check)
	if who == "panel":
		queue = copyqueue.CopyQueue(say=lambda text: None, out=open(os.devnull, "w"), alert=lambda *a: None)
		queue.Add(folder, str(share))
	else:
		hand = threading.Thread(target=lambda: post.Run(folder, {"copy": {"to": str(share)}}, only=["copy"],
			out=open(os.devnull, "w")), daemon=True)
		hand.start()
	try:
		assert in_check.wait(30)
		t0, progress = time.monotonic(), {}
		while (progress.get("count") or 0) < 300000 and time.monotonic() - t0 < 10: # an early look finds a part of it
			time.sleep(0.1)
			progress = post.CopyLock(folder).Read()[1]
		assert progress.get("pid") == os.getpid() and progress["count"] >= 300000, progress
		assert progress["doing"] == "copying" and time.time() - progress["moved"] < 10, progress
	finally:
		release.set()
	if who == "panel":
		assert finished(queue)["state"] == "done"
	else:
		hand.join(60)


@pytest.mark.parametrize("limit", [1 << 20, 0])
def test_a_share_refusing_large_unbuffered_reads_is_read_in_smaller_pieces_or_as_any_file(tmp_path, limit):
	# Windows' unbuffered read of the copy's side (copycheck._WinUnbuffered), its ReadFile made up here: a share that
	# refuses reads over limit with ERROR_INVALID_PARAMETER (87; \\localhost\C$ on GitHub's Windows runner refused the
	# 8 MB pieces) is read in smaller ones, still unbuffered; one that refuses every size (limit 0) is read as any file
	# is from where it got to, said as "maybe cached". Every byte comes back, in order
	data = os.urandom(3 * copycheck.CHUNK + 12345)
	path = tmp_path / "copy.bin"
	path.write_bytes(data)
	f = copycheck._WinUnbuffered.__new__(copycheck._WinUnbuffered)
	f.path, f.pos, f.most, f.plain, f.how, f.handle = str(path), 0, copycheck.CHUNK, None, "uncached", None
	asked = []

	def read(n):
		asked.append(n)
		assert n % 4096 == 0 and n <= copycheck.CHUNK
		if n > limit:
			return False, b"", 87
		return True, data[f.pos:f.pos + n], 0
	f._Read = read
	got = copycheck.ReadAll(f, len(data) + copycheck.CHUNK)
	f.close()
	assert got == data
	if limit:
		# 8, 4 and 2 MB refused once each, then 1 MB pieces only
		assert asked[:3] == [copycheck.CHUNK, copycheck.CHUNK // 2, copycheck.CHUNK // 4], asked
		assert set(asked[3:]) == {limit} and f.how == "uncached" and f.plain is None, asked
	else:
		assert f.how == "maybe cached" and min(asked) == copycheck._WinUnbuffered.SMALLEST
