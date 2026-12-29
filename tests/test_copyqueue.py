"""The panel's copies (campy/copyqueue.py): each finished recording copied into the page's folder, in the background,
one at a time; the result in the recording's post.json; the folder remembered per config; Close waits for them."""

import json
import os
import shutil
import threading
import time
import types

import pytest

from campy import copyqueue, keepawake, panel, post
from test_post import FakeAwake, held_in


@pytest.fixture(autouse=True)
def status_dir(tmp_path, monkeypatch):
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "status"))


def recording(tmp_path, name, size=1000):
	folder = tmp_path / "rec" / name
	(folder / "Camera0").mkdir(parents=True)
	(folder / "Camera0" / "0.mp4").write_bytes(os.urandom(size))
	(folder / "session.json").write_text("{}")
	return str(folder)


def finished(queue, timeout=30):
	t0 = time.monotonic()
	while queue.Pending():
		assert time.monotonic() - t0 < timeout, queue.Status()
		time.sleep(0.05)
	return queue.Status()


def quiet():
	return copyqueue.CopyQueue(say=lambda text: None, out=open(os.devnull, "w"))


def test_recordings_are_copied_one_after_another(tmp_path):
	to = tmp_path / "share"
	to.mkdir()
	queue = quiet()
	first, second = recording(tmp_path, "2026-11-09_10-27-20", 5000), recording(tmp_path, "2026-11-09_10-39-49")
	queue.Add(first, str(to))
	queue.Add(second, str(to))
	status = finished(queue)
	assert status["pending"] == 0
	assert [j["state"] for j in status["jobs"]] == ["done", "done"]
	for folder in (first, second):
		name = os.path.basename(folder)
		copied = to / name / "Camera0" / "0.mp4"
		assert copied.read_bytes() == open(os.path.join(folder, "Camera0", "0.mp4"), "rb").read()
		step = post.Load(folder)["steps"]["copy"]
		assert step["state"] == "done" and step["to"] == str(to), step
	job = [j for j in status["jobs"] if j["name"] == "2026-11-09_10-27-20"][0]
	assert job["bytes"] == job["done_bytes"] >= 5000


def test_a_copy_is_in_post_json_before_it_counts_as_done(tmp_path, monkeypatch):
	# Whatever waits for the copies (the panel closing) finds each result in post.json, even when writing it is slow
	real = post.Save

	def slow(folder, state):
		time.sleep(0.3)
		real(folder, state)
	monkeypatch.setattr(post, "Save", slow)
	to = tmp_path / "share"
	to.mkdir()
	queue = quiet()
	folder = recording(tmp_path, "2026-11-09_10-50-00")
	queue.Add(folder, str(to))
	assert finished(queue)["jobs"][0]["state"] == "done"
	assert post.Load(folder)["steps"]["copy"]["state"] == "done"


def test_a_copy_that_fails_says_so_in_post_json(tmp_path):
	not_a_folder = tmp_path / "a file"
	not_a_folder.write_text("x")
	queue = quiet()
	folder = recording(tmp_path, "2026-11-09_11-00-00")
	queue.Add(folder, str(not_a_folder))
	status = finished(queue)
	assert status["jobs"][0]["state"] == "failed"
	assert post.Load(folder)["steps"]["copy"]["state"] == "failed"


@pytest.mark.parametrize("delete", [False, True])
def test_a_recording_moved_away_while_its_copy_waits_is_not_made_again_nor_said_copied(tmp_path, monkeypatch, delete):
	# Moved by hand (onto a USB drive) while it waits behind a slow copy: its folder isn't made again here, and its copy
	# fails, said so, instead of "done ... every file checked byte for byte (0 files)"
	to = tmp_path / "share"
	to.mkdir()
	first, second = recording(tmp_path, "2026-11-10_09-00-00"), recording(tmp_path, "2026-11-10_10-00-00")
	release, real = threading.Event(), post.StepCopy

	def slow(folder, *args, **kwargs):
		if folder == first:
			release.wait(10)
		return real(folder, *args, **kwargs)
	monkeypatch.setattr(post, "StepCopy", slow)
	sent = []
	queue = copyqueue.CopyQueue(say=lambda text: None, out=open(os.devnull, "w"),
		alert=lambda key, text, severity: sent.append((key, text)))
	queue.Add(first, str(to), delete=delete)
	queue.Add(second, str(to), delete=delete) # waits behind it
	(tmp_path / "usb").mkdir()
	shutil.move(second, str(tmp_path / "usb" / "2026-11-10_10-00-00"))
	release.set()
	jobs = {j["name"]: j for j in finished(queue)["jobs"]}
	job = jobs["2026-11-10_10-00-00"]
	assert job["state"] == "failed" and "isn't there any more" in job["message"], job
	assert not os.path.exists(second) # not made again
	assert not (to / "2026-11-10_10-00-00").exists() # nothing copied
	assert jobs["2026-11-10_09-00-00"]["state"] == "done"
	said = [text for key, text in sent if key == "copy/2026-11-10_10-00-00"]
	assert len(said) == 1 and "isn't there any more" in said[0] and "kept on this computer" not in said[0], said


def test_closing_leaves_the_copies_not_done_and_says_how_to_make_them(tmp_path, monkeypatch):
	release = threading.Event()

	def slow(folder, settings, log, stop=None, **kwargs):
		release.wait(10)
		return "done", "copied"
	monkeypatch.setattr(post, "StepCopy", slow)
	queue = quiet()
	to = tmp_path / "share"
	to.mkdir()
	a, b = recording(tmp_path, "2026-11-09_12-00-00"), recording(tmp_path, "2026-11-09_12-20-00")
	queue.Add(a, str(to))
	queue.Add(b, str(to))
	t0 = time.monotonic()
	while [j["state"] for j in queue.Status()["jobs"]] != ["waiting", "copying"]: # newest first: b waits while a copies
		assert time.monotonic() - t0 < 10, queue.Status()
		time.sleep(0.02)
	left = queue.Leave()
	assert [j.name for j in left] == ["2026-11-09_12-00-00", "2026-11-09_12-20-00"]
	release.set()
	time.sleep(0.3)
	assert queue.Pending() == [] and [j["state"] for j in queue.Status()["jobs"]] == ["left", "left"]
	for folder in (a, b):
		step = post.Load(folder)["steps"]["copy"]
		assert step["state"] == "skipped"
		assert 'campy-session post "{}" --only copy --to "{}"'.format(folder, to) in step["message"]
	assert "may still finish" in post.Load(a)["steps"]["copy"]["message"] # it was copying


def test_the_folder_is_checked_before_a_start(tmp_path):
	videos = tmp_path / "videos"
	videos.mkdir()
	assert copyqueue.Problem("", str(videos)) is None
	assert copyqueue.Problem(str(tmp_path), str(videos)) is None
	assert copyqueue.Problem(str(tmp_path / "no" / "where"), str(videos)).startswith("Can't reach ")
	assert "where the recordings are made" in copyqueue.Problem(str(videos), str(videos))
	(videos / "inside").mkdir()
	assert "where the recordings are made" in copyqueue.Problem(str(videos / "inside"), str(videos))


def test_a_copy_folder_not_there_yet_can_be_made_one_level_only(tmp_path):
	# The page's Create this folder: only the last folder, in one that is there (a mistyped share or parent makes nothing)
	videos = tmp_path / "videos"
	videos.mkdir()
	new = tmp_path / "share" / "luc3d-live"
	(tmp_path / "share").mkdir()
	assert copyqueue.Creatable(str(new)) and copyqueue.Creatable(str(new) + os.sep)
	assert "doesn't exist yet. Press Create this folder" in copyqueue.Problem(str(new), str(videos))
	assert not copyqueue.Creatable(str(tmp_path / "nowhere" / "luc3d-live")) # its parent isn't there either
	assert copyqueue.Problem(str(tmp_path / "nowhere" / "x"), str(videos)).startswith("Can't reach ")
	assert not copyqueue.Creatable("") and not copyqueue.Creatable("me@host:/data/x")
	assert copyqueue.Create(str(new), str(videos)) is None and new.is_dir()
	assert not copyqueue.Creatable(str(new)) and copyqueue.Problem(str(new), str(videos)) is None
	assert copyqueue.Create(str(new), str(videos)) is None # there already: nothing to do
	assert copyqueue.Create(str(tmp_path / "nowhere" / "x"), str(videos)).startswith("Can't reach ")
	assert not (tmp_path / "nowhere").exists()
	# Inside the recordings' folder: made, but still refused as a copy folder
	assert "where the recordings are made" in copyqueue.Create(str(videos / "copies"), str(videos))


def test_the_folder_is_remembered_for_each_config(tmp_path):
	path = copyqueue.RememberFile()
	assert copyqueue.Remembered(path, str(tmp_path / "a.yaml")) is None
	copyqueue.Remember(path, str(tmp_path / "a.yaml"), r"\\server\share\me")
	copyqueue.Remember(path, str(tmp_path / "b.yaml"), "")
	assert copyqueue.Remembered(path, str(tmp_path / "a.yaml")) == r"\\server\share\me"
	assert copyqueue.Remembered(path, str(tmp_path / "b.yaml")) == "" # emptied on purpose: no copy, not the config's


def bare_panel(queue):
	p = object.__new__(panel.Panel)
	p.copies, p.close_when_copied, p.closing = queue, False, False
	p.session = p.wanted = None
	return p


def test_the_page_lists_the_newest_first_even_within_one_clock_tick(tmp_path, monkeypatch):
	# Windows' time.time() moves in steps of about 16 ms: recordings queued within one step keep their order
	release = threading.Event()
	monkeypatch.setattr(post, "StepCopy", lambda folder, settings, log, stop=None, **kwargs: (release.wait(10), ("done", "ok"))[1])
	# One clock tick for all four: a time of today's, not one near 1970, which Windows' time functions refuse (post.Stamp's
	# astimezone: "OSError: [Errno 22] Invalid argument", every copy failed on GitHub's Windows runner)
	monkeypatch.setattr(copyqueue.time, "time", lambda: 1_797_600_000.0) # 18 December 2026
	queue = quiet()
	names = ["2026-11-09_15-00-0{}".format(n) for n in range(4)]
	for name in names:
		queue.Add(recording(tmp_path, name), str(tmp_path))
	assert [j["name"] for j in queue.Status()["jobs"]] == names[::-1]
	release.set()
	# All four copied before the test ends: the three still waiting were copied during the next tests of the worker,
	# through their stand-ins (tests/conftest.py, copies_end_with_their_test)
	jobs = finished(queue)["jobs"]
	assert [j["state"] for j in jobs] == ["done"] * 4, [(j["name"], j["state"], j.get("message")) for j in jobs]


def test_close_waits_for_the_copies_or_leaves_them(tmp_path, monkeypatch):
	release = threading.Event()
	monkeypatch.setattr(post, "StepCopy", lambda folder, settings, log, stop=None, **kwargs: (release.wait(10), ("done", "ok"))[1])
	queue = quiet()
	queue.Add(recording(tmp_path, "2026-11-09_13-00-00"), str(tmp_path))
	p = bare_panel(queue)
	assert p.Close() is None and p.close_when_copied and not p.closing # closes by itself once they're done
	assert p.Close(leave=True) is None and p.closing # now, leaving them
	assert queue.Status()["jobs"][0]["state"] == "left"
	release.set()
	q2 = quiet()
	p = bare_panel(q2)
	assert p.Close() is None and p.closing # nothing to copy: closes at once


def test_the_box_starts_from_the_remembered_folder_or_the_configs(tmp_path):
	p = bare_panel(quiet())
	p.config = types.SimpleNamespace(path=str(tmp_path / "daily.yaml"), post={"copy": {"to": r"\\server\from-config"}})
	assert p.CopyTo() == r"\\server\from-config"
	copyqueue.Remember(copyqueue.RememberFile(), p.config.path, r"\\server\from-page")
	assert p.CopyTo() == r"\\server\from-page"
	p.config.post = {"copy": {}}
	p.config.path = str(tmp_path / "other.yaml")
	assert p.CopyTo() == ""


def test_post_by_hand_copies_into_the_folder_given(tmp_path):
	to = tmp_path / "share"
	to.mkdir()
	folder = recording(tmp_path, "2026-11-09_14-00-00")
	(tmp_path / "rec" / "2026-11-09_14-00-00" / "logs").mkdir(exist_ok=True)
	# A clean stop, as campy-session's launcher.json says it
	(tmp_path / "rec" / "2026-11-09_14-00-00" / "logs" / "launcher.json").write_text(json.dumps(
		{"parts": {"acquire": {"exit_code": 0}}}))
	code = post.Main([folder, "--only", "copy", "--to", str(to), "--force"])
	assert code == 0
	assert (to / "2026-11-09_14-00-00" / "Camera0" / "0.mp4").exists()


# ------------------------------------------------------------------ how far a copy has got

BIG = 100_000


def old(folder, seconds=3600):
	# The recording's files, written an hour before their copy
	t = time.time() - seconds
	for root, _, files in os.walk(folder):
		for name in files:
			os.utime(os.path.join(root, name), (t, t))


def presize(src, dst):
	# As robocopy (Windows' CopyFileEx) does as it starts on a file: the copy is made its full size at once, its bytes
	# and its time come later
	os.makedirs(os.path.dirname(dst), exist_ok=True)
	with open(dst, "wb") as f:
		f.truncate(os.path.getsize(src))


def copying(queue, monkeypatch, name, pid=None):
	"""A StepCopy that pre-sizes the big file of recording name and waits: (began, release)."""
	began, release = threading.Event(), threading.Event()

	def step(folder, settings, log, stop=None, started=None, **kwargs):
		if os.path.basename(folder) != name: # an earlier test's queue, still copying: not this test's
			return "done", "copied"
		if pid is not None and started is not None:
			started(types.SimpleNamespace(pid=pid))
		dest = os.path.join(settings["copy"]["to"], os.path.basename(folder))
		presize(os.path.join(folder, "Camera0", "0.mp4"), os.path.join(dest, "Camera0", "0.mp4"))
		began.set()
		release.wait(10)
		return "done", "copied"
	monkeypatch.setattr(post, "StepCopy", step)
	monkeypatch.setattr(copyqueue, "LOOK_S", -1) # looked at on every Status
	return began, release


def done_bytes(queue):
	return queue.Status()["jobs"][0]["done_bytes"]


def test_a_big_file_sized_in_full_as_it_starts_counts_only_once_copied(tmp_path, monkeypatch):
	# Where the copy program's count isn't known (macOS): the copy's folder is looked at. Seen 2026-11-10 on Windows:
	# a 5.9 GB SpikeGLX file counted as copied as soon as robocopy started on it, and the page sat at 6.4 of 7.6 GB
	# ("under a minute left") for minutes
	queue = quiet()
	began, release = copying(queue, monkeypatch, "2026-11-10_11-40-00")
	folder = recording(tmp_path, "2026-11-10_11-40-00", BIG)
	old(folder)
	to = tmp_path / "share"
	to.mkdir()
	queue.Add(folder, str(to))
	assert began.wait(10)
	src = os.path.join(folder, "Camera0", "0.mp4")
	dst = to / "2026-11-10_11-40-00" / "Camera0" / "0.mp4"
	assert dst.stat().st_size == BIG
	assert done_bytes(queue) == 0 # its full size, but not copied yet
	# Half its bytes written: still its full size, its time now's
	with open(dst, "r+b") as f:
		f.write(open(src, "rb").read(BIG // 2))
	assert done_bytes(queue) == 0
	# Done with it: its bytes and its original's time
	dst.write_bytes(open(src, "rb").read())
	os.utime(dst, (os.path.getatime(src), os.path.getmtime(src)))
	assert done_bytes(queue) == BIG
	release.set()
	job = finished(queue)["jobs"][0]
	assert job["state"] == "done" and job["done_bytes"] == job["bytes"]


class FakeIo:
	# Stands in for psutil.Process, for the copy program's pid only. It replaces psutil.Process in the whole test
	# process, psutil's own process_iter included, so anything else there that looks at a process meanwhile (another
	# thread, an earlier test's) gets the real one. It used to get this stand-in, which then said the copy program was
	# that process (pids 7832 and 8348, GitHub's Windows runner, 29 November 2026)
	def __init__(self, counts, pid=4321):
		self.counts = counts # the write count, read each time it is looked at
		self.copier, self.pid, self.real = pid, None, copyqueue.psutil.Process

	def __call__(self, pid=None):
		if pid != self.copier:
			return self.real(pid) if pid is not None else self.real()
		self.pid = pid
		return self

	def children(self, recursive=False):
		return []

	def io_counters(self):
		return types.SimpleNamespace(write_bytes=self.counts[0]) # Windows': no write_chars


def test_the_copy_programs_write_count_drives_the_progress(tmp_path, monkeypatch):
	counts = [0]
	fake = FakeIo(counts)
	monkeypatch.setattr(copyqueue.psutil, "Process", fake)
	queue = quiet()
	began, release = copying(queue, monkeypatch, "2026-11-10_11-41-00", pid=4321)
	folder = recording(tmp_path, "2026-11-10_11-41-00", BIG)
	old(folder)
	to = tmp_path / "share"
	to.mkdir()
	queue.Add(folder, str(to))
	assert began.wait(10)
	total = queue.Status()["jobs"][0]["bytes"]
	# Another process looked at meanwhile, as another thread might: the real psutil.Process, and the copy program's
	# pid kept
	assert copyqueue.psutil.Process(os.getpid()).pid == os.getpid() and copyqueue.psutil.Process().pid == os.getpid()
	assert fake.pid == 4321
	assert done_bytes(queue) == 0 # the big file there in full size: not counted
	counts[0] = 30_000
	assert done_bytes(queue) == 30_000
	counts[0] = 90_000
	assert done_bytes(queue) == 90_000
	counts[0] = 50_000 # never back
	assert done_bytes(queue) == 90_000
	counts[0] = 10 * total # its own output to the log too: never more than the recording
	assert done_bytes(queue) == total
	release.set()
	assert finished(queue)["jobs"][0]["done_bytes"] == total


def test_the_copy_programs_count_is_the_most_any_of_its_processes_wrote(monkeypatch):
	# rsync: a sender writes what its receiver writes again (on Linux, write_chars: every write, a pipe's too)
	def proc(chars, children=()):
		return types.SimpleNamespace(io_counters=lambda: types.SimpleNamespace(write_bytes=0, write_chars=chars),
			children=lambda recursive=False: list(children))
	assert copyqueue.Written(proc(700, [proc(1000), proc(20)])) == 1000
	assert copyqueue.Written(None) is None

	def gone(recursive=False):
		raise copyqueue.psutil.NoSuchProcess(4321)
	assert copyqueue.Written(types.SimpleNamespace(children=gone)) is None # ended: the copy's folder is looked at

	def mac():
		raise AttributeError("io_counters") # psutil keeps no count on macOS
	assert copyqueue.Written(types.SimpleNamespace(io_counters=mac, children=lambda recursive=False: [])) is None


def test_the_copys_folder_counts_what_is_really_there(tmp_path):
	src, dst = tmp_path / "rec", tmp_path / "copy"
	(src / "a").mkdir(parents=True)
	(dst / "a").mkdir(parents=True)
	(src / "a" / "big.bin").write_bytes(b"x" * 1000)
	(src / "small.txt").write_bytes(b"y" * 10)
	old(str(src))
	# rsync's temporary file, which grows as it writes, by its size; a file smaller than its original by its size
	(dst / "a" / ".big.bin.Xy12Ab").write_bytes(b"x" * 400)
	(dst / "small.txt").write_bytes(b"y" * 4)
	assert copyqueue.Copied(str(src), str(dst)) == 404
	# Its full size but not its original's time (robocopy, still writing): not counted
	(dst / "a" / ".big.bin.Xy12Ab").unlink()
	presize(str(src / "a" / "big.bin"), str(dst / "a" / "big.bin"))
	assert copyqueue.Copied(str(src), str(dst)) == 4
	# Both done: their original's time
	(dst / "small.txt").write_bytes(b"y" * 10)
	for name in ("a/big.bin", "small.txt"):
		s = os.stat(src / name)
		os.utime(dst / name, (s.st_atime, s.st_mtime))
	assert copyqueue.Copied(str(src), str(dst)) == 1010


def test_a_copys_time_left_is_estimated_from_its_rate_and_counted_down_from_its_measurement():
	# eta_s: the page's big time left. From the phase's average rate when its count was last measured (every 3 s for
	# the copy), counted down from that moment: it doesn't creep up between two measurements
	job = copyqueue.Job("/rec/2026-11-10_17-52-06", "/share")
	job.state, job.bytes = "copying", 7_500_000_000
	assert job.Dict(1000.0)["eta_s"] is None # no phase yet (still sizing it)
	job.Phase("copying", now=1000.0)
	assert job.Eta(1001.0) is None # nothing measured yet: the page says estimating…
	job.done_bytes, job.measured_at = 100_000_000, 1003.0
	assert job.Eta(1003.0) is None # under ETA_AFTER_S into the copy: no rate to go by yet
	job.done_bytes, job.measured_at = 3_400_000_000, 1183.0 # 3.4 GB in 183 s
	left = (7.5e9 - 3.4e9) / (3.4e9 / 183)
	assert job.Eta(1183.0) == round(left, 1)
	assert job.Eta(1185.0) == round(left - 2, 1) # two seconds on, no new measurement: two seconds less
	assert job.Dict(1185.0)["eta_s"] == round(left - 2, 1)
	assert job.Eta(1183.0 + left + 50) == 0.0 # never below none
	# The byte-for-byte check: its own rate, from its own start
	job.Phase("checking", now=1400.0)
	assert job.Eta(1400.0) is None
	job.checked_bytes, job.check_bytes, job.measured_at = 1_000_000_000, 7_500_000_000, 1410.0
	assert job.Eta(1410.0) == round(6.5e9 / (1e9 / 10), 1)
	# Logs copied again, the folder deleted here: no time left to say
	job.Phase("deleting")
	assert job.Eta(time.time()) is None
	job.state = "done"
	assert job.Dict(time.time())["eta_s"] is None


def test_a_copys_speed_is_its_recent_rate_and_a_stall_says_so():
	# speed: bytes a second over the last RATE_S or so (the counts the status looks at every LOOK_S), not the average
	# since the start, so a slowdown shows; the time left goes by it too. Nothing copied for STALL_S: stalled_s, and no
	# speed or time left (never a stale one)
	job = copyqueue.Job("/rec/2026-11-17_15-08-09", "/share")
	job.state, job.bytes = "copying", 7_700_000_000
	job.Phase("copying", now=0.0)
	d = job.Dict(0.0)
	assert d["speed"] is None and d["stalled_s"] is None # just begun
	t, done = 0.0, 0
	for _ in range(20): # 60 s at 110 MB/s
		t += 3.0
		done += 330_000_000
		job.done_bytes, job.measured_at = done, t
		job.Sample(t)
	assert job.Dict(t)["speed"] == pytest.approx(110e6, rel=1e-6)
	assert job.Eta(t) == pytest.approx((7.7e9 - done) / 110e6, abs=0.1)
	assert job.samples[-1][0] - job.samples[0][0] <= copyqueue.RATE_S + copyqueue.LOOK_S # only the last 20 s or so
	# It slows to 30 MB/s: the speed follows within RATE_S (the average since the start would still say over 90)
	for _ in range(8):
		t += 3.0
		done += 90_000_000
		job.done_bytes, job.measured_at = done, t
		job.Sample(t)
	assert job.Dict(t)["speed"] == pytest.approx(30e6, rel=1e-6)
	assert done / t > 80e6
	assert job.Eta(t) == pytest.approx((7.7e9 - done) / 30e6, abs=0.1)
	# Then nothing more: no speed nor time left once it has stood still for STALL_S, but how long it has
	moved = t
	for _ in range(4): # 12 s: not a stall yet; the recent rate falls, the time left holds by the average meanwhile
		t += 3.0
		job.measured_at = t
		job.Sample(t)
	d = job.Dict(t)
	assert d["stalled_s"] is None and d["speed"] < 30e6 and d["eta_s"] is not None
	t += 3.0
	job.measured_at = t
	job.Sample(t)
	d = job.Dict(t)
	assert d["stalled_s"] == round(t - moved) == 15 and d["speed"] is None and d["eta_s"] is None
	# It goes on: no longer stalled, a speed again
	for _ in range(3):
		t += 3.0
		done += 100_000_000
		job.done_bytes, job.measured_at = done, t
		job.Sample(t)
	d = job.Dict(t)
	assert d["stalled_s"] is None and d["speed"] > 0 and d["eta_s"] is not None
	# No one looking (the page closed): nothing said from old counts, neither a speed nor a stall
	d = job.Dict(t + 60)
	assert d["speed"] is None and d["stalled_s"] is None
	# All of it copied, the copy program ending: no speed, never a stall
	job.done_bytes = job.bytes
	for _ in range(8):
		t += 3.0
		job.Sample(t)
	d = job.Dict(t)
	assert d["speed"] is None and d["stalled_s"] is None


def test_the_speed_plot_keeps_the_whole_phase_in_a_few_points():
	# speeds: the page's small plot, [seconds into the phase, bytes/s], the exact mean between two of its points (every
	# look at first: a pause of a few seconds drops to 0, where the 20 s speed only dips); never more than PLOT_POINTS
	# however long the copy, still from its start and evenly spread; a new one for the check
	job = copyqueue.Job("/rec/2026-11-17_15-08-09", "/share")
	job.state, job.bytes = "copying", 10**15
	job.Phase("copying", now=0.0)
	assert job.Dict(0.0)["speeds"] == []
	t, done = 0.0, 0
	for i in range(1, 11):
		t += 3.0
		done += 0 if i in (5, 6) else 300_000_000 # a 6 s pause
		job.done_bytes = done
		job.Sample(t)
	speeds = job.Dict(t)["speeds"]
	assert [p[0] for p in speeds] == [3.0 * i for i in range(1, 11)]
	assert [p[1] for p in speeds] == [100_000_000] * 4 + [0, 0] + [100_000_000] * 4
	for _ in range(2000): # hours more
		t += 3.0
		done += 300_000_000
		job.done_bytes = done
		job.Sample(t)
	speeds = job.Dict(t)["speeds"]
	assert len(speeds) <= copyqueue.PLOT_POINTS and speeds[-1][0] == t
	assert all(a[0] < b[0] for a, b in zip(speeds, speeds[1:])) # in order, the whole phase
	gaps = [b[0] - a[0] for a, b in zip(speeds, speeds[1:])]
	assert speeds[0][0] <= 2 * max(gaps) and max(gaps[:-1]) <= 2 * min(gaps[:-1]) # from its start, evenly spread
	assert len(speeds) > copyqueue.PLOT_POINTS / 2 - 2 and all(p[1] == pytest.approx(1e8, rel=0.1) for p in speeds)
	job.Phase("checking", now=t)
	assert job.Dict(t)["speeds"] == []
	job.state = "done"
	assert job.Dict(t)["speeds"] == []


def test_the_checks_read_speed_has_its_own_count():
	# The byte-for-byte check: its read-back speed from its own count, from none at its start; finishing has none
	job = copyqueue.Job("/rec/2026-11-17_15-08-09", "/share")
	job.state, job.bytes, job.done_bytes = "copying", 7_700_000_000, 7_700_000_000
	job.Phase("checking", now=100.0)
	job.check_bytes = 7_700_000_000
	for i in range(1, 6):
		job.checked_bytes, job.measured_at = i * 600_000_000, 100.0 + 3 * i
		job.Sample(100.0 + 3 * i)
	assert job.Dict(115.0)["speed"] == pytest.approx(200e6, rel=1e-6)
	job.Phase("finishing", now=120.0)
	job.Sample(123.0)
	d = job.Dict(123.0)
	assert d["speed"] is None and d["stalled_s"] is None and d["eta_s"] is None


def test_the_status_measures_the_copy_and_gives_its_time_left(tmp_path, monkeypatch):
	counts = [0]
	monkeypatch.setattr(copyqueue.psutil, "Process", FakeIo(counts))
	queue = quiet()
	began, release = copying(queue, monkeypatch, "2026-11-10_18-01-00", pid=4321)
	folder = recording(tmp_path, "2026-11-10_18-01-00", BIG)
	old(folder)
	to = tmp_path / "share"
	to.mkdir()
	queue.Add(folder, str(to))
	assert began.wait(10)
	assert queue.Status()["jobs"][0]["eta_s"] is None # just begun
	job = queue.jobs[0]
	job.phase_at -= 20 # as if it had copied for 20 s
	job.looked = 0
	counts[0] = 40_000
	status = queue.Status()["jobs"][0]
	assert status["done_bytes"] == 40_000 and job.measured_at is not None
	ran = job.measured_at - job.phase_at
	assert status["eta_s"] == pytest.approx((status["bytes"] - 40_000) / (40_000 / ran), abs=0.2)
	assert status["speed"] is None # one look: no recent rate yet (the time left went by the average)
	# Looked at again, every LOOK_S: the speed from the copy program's count
	job.samples[0] = (job.samples[0][0] - 10, 0) # its start, further back (as the phase's)
	job.looked = 0
	counts[0] = 90_000
	status = queue.Status()["jobs"][0]
	span = job.samples[-1][0] - job.samples[0][0]
	assert status["speed"] == pytest.approx(90_000 / span, rel=0.01) and status["stalled_s"] is None
	release.set()
	assert finished(queue)["jobs"][0]["eta_s"] is None


# ------------------------------------------------------------------ keepAwake while a copy runs

@pytest.fixture
def awake_requests(monkeypatch):
	# Every keepAwake request the copies make, in order, none held for real (test_post's stand-in)
	made = []
	monkeypatch.setattr(keepawake, "KeepAwake", lambda *a, **k: FakeAwake(made, *a, **k))
	return made


def test_the_computer_is_kept_awake_while_each_copy_runs(tmp_path, monkeypatch, awake_requests):
	# A multi-day session's copy takes hours: a PC whose sleep timeout isn't Never slept through campy-session's steps
	# after a recording (pull request 718), and would through the panel's copy of it too
	during, real = [], post.StepCopy

	def copy(folder, *args, **kwargs):
		during.append(held_in(awake_requests))
		return real(folder, *args, **kwargs)
	monkeypatch.setattr(post, "StepCopy", copy)
	said = []
	queue = copyqueue.CopyQueue(say=said.append, out=open(os.devnull, "w"))
	to = tmp_path / "share"
	to.mkdir()
	names = ["2026-12-14_10-00-00", "2026-12-14_11-00-00"]
	folders = [recording(tmp_path, name) for name in names]
	for folder in folders:
		queue.Add(folder, str(to))
	assert [j["state"] for j in finished(queue)["jobs"]] == ["done", "done"]
	# Each copy's own request, held while it copies; the first's let go before the second's
	assert during == [[True], [False, True]]
	# Pending() empties once the second copy's result is in; its thread lets its request go moments later (Copy, after
	# the recording's lock), as test_a_copys_request_is_let_go_however_it_ends waits for too
	t0 = time.monotonic()
	while awake_requests[-1].stops == 0 and time.monotonic() - t0 < 10:
		time.sleep(0.02)
	assert held_in(awake_requests) == [False, False] and [a.stops for a in awake_requests] == [1, 1]
	# The recording's request, screen included, under a name of its own
	assert all(a.enabled and a.whole and a.reason == copyqueue.AWAKE_REASON for a in awake_requests)
	text = "Keeping this computer awake while the panel copies it (keepAwake): a stand-in request."
	for name, folder in zip(names, folders):
		assert said.count("{}: {}".format(name, text)) == 1
		assert text in open(os.path.join(folder, "logs", post.POST_LOG), encoding="utf-8").read()


def broken_copy(folder, settings, log, stop=None, **kwargs):
	raise RuntimeError("the share went away")


@pytest.mark.parametrize("how", ["fails", "the panel closes", "off", "moved away"])
def test_a_copys_request_is_let_go_however_it_ends(tmp_path, monkeypatch, awake_requests, how):
	release, during = threading.Event(), []

	def copy(folder, settings, log, stop=None, **kwargs):
		during.append(held_in(awake_requests))
		if how == "fails":
			return broken_copy(folder, settings, log)
		release.wait(10)
		return "done", "copied"
	monkeypatch.setattr(post, "StepCopy", copy)
	said = []
	queue = copyqueue.CopyQueue(say=said.append, out=open(os.devnull, "w"))
	to = tmp_path / "share"
	to.mkdir()
	folder = recording(tmp_path, "2026-12-14_12-00-00")
	if how == "moved away": # by hand, before its copy began: nothing to copy, nor to keep awake for
		shutil.move(folder, str(tmp_path / "usb"))
	queue.Add(folder, str(to), keep_awake=how != "off")
	if how == "the panel closes":
		t0 = time.monotonic()
		while not during:
			assert time.monotonic() - t0 < 10, queue.Status()
			time.sleep(0.02)
		assert [j.name for j in queue.Leave()] == ["2026-12-14_12-00-00"]
		assert held_in(awake_requests) == [True] # the copy program may still be copying: held until it has ended
	release.set()
	state = finished(queue)["jobs"][0]["state"]
	assert state == {"fails": "failed", "the panel closes": "left", "off": "done", "moved away": "failed"}[how]
	(awake,) = awake_requests
	# A copy the panel left counts as ended at once (Pending() empties), while its thread still finishes it: the request
	# is let go once the copy has ended, moments later
	t0 = time.monotonic()
	while awake.stops == 0 and time.monotonic() - t0 < 10:
		time.sleep(0.02)
	assert not awake.held and awake.stops == 1
	if how in ("fails", "the panel closes"):
		assert during == [[True]] and awake.enabled
	else: # off, or nothing there to copy: nothing held, nothing said
		assert not awake.enabled and not any("keepAwake" in text for text in said)
