"""
replugs.csv (campy/replugnotes.py): each time a camera was unplugged, on the disk before the frame times of any frame after it.

The promise, held against every content that a power cut or a kill could leave at every step (Promise): a file with its sign
says of every replug that has a frame after it in frametimes.npy.
"""

import csv
import errno
import os
import stat
import threading
import types

import numpy as np
import pytest
from hypothesis import given, settings, strategies as st

from campy import configurator, frametimes, newfiles, replugnotes, status
from campy.cameras import unicam
from powercut import PowerCut
from test_frametimes import Trigger, record

FAULTS = ("fails", "part", "late")
SIGN = (replugnotes.SIGN + "\n").encode()


def said(folder, content):
	"""Read of a folder whose replugs.csv holds content."""
	os.makedirs(folder, exist_ok=True)
	with open(os.path.join(folder, newfiles.REPLUGS_FILE), "wb") as f:
		f.write(content)
	return replugnotes.Read(folder)


# ------------------------------------------------------------------ what a file says

@pytest.mark.parametrize("content, replugs, damaged", [
	(b"", None, None), (b"campy repl", None, None), (SIGN[:-1], None, None), # no sign, or not all of it
	(SIGN, [], False),
	(SIGN + b"gone,1200\n", [(1200, None, None, None)], False),
	(SIGN + b"gone,1200\nback,1200,1382,6.067,45.25\n", [(1200, 1382, 6.067, 45.25)], False),
	(SIGN + b"gone,0\nback,0,31,1.5,0.0\ngone,40\nback,40,90,2.0,-3.5\ngone,90\n", [(0, 31, 1.5, 0.0), (40, 90, 2.0, -3.5), (90, None, None,
		None)], False),
	(SIGN + b"gone,10\nback,10,20,3.0,0.5\ngone,19\n", [(10, 20, 3.0, 0.5), (19, None, None, None)], False), # gone again before frame 20 was counted
	(SIGN + b"gone,1200\nback,1200,1382,6.067,4", [(1200, None, None, None)], False), # cut short, though it reads as whole
	(SIGN + b"gone,12", [], False), (SIGN + b"\0\0\0\0", [], False), # never finished
	(SIGN.replace(b"\n", b"\r\n") + b"gone,7\r\n", [(7, None, None, None)], False), # saved again by another program
	(b"campy replugs,2\n", [], True), (b"\0" * 20 + b"\n" + SIGN, [], True),
	(SIGN + b"back,1200,1382,6.067,45.25\n", [], True), (SIGN + b"gone,1200\nback,1100,1382,6.067,45.25\n", [], True),
	(SIGN + b"gone,1200\nback,1200,1200,6.067,45.25\n", [], True), (SIGN + b"gone,5\ngone,9\n", [], True),
	(SIGN + b"gone,12\nback,12,20,1.0,0.0\ngone,3\n", [(12, 20, 1.0, 0.0)], True), (SIGN + b"gone\n", [], True), (SIGN + b"\n", [], True),
])
def test_what_is_read(tmp_path, content, replugs, damaged):
	got = said(tmp_path / "Camera0", content)
	assert got is None if replugs is None else (got.replugs, got.damaged is not None) == (replugs, damaged), got


def test_no_file_is_no_sign(tmp_path):
	assert replugnotes.Read(tmp_path) is None


# ------------------------------------------------------------------ the promise, whatever the disk does

class Broken(BaseException):
	"""The promise doesn't hold. No Exception: it is raised within campy's own writes, which take any of those for a disk that failed."""


class Recording:
	"""A camera's frame times and notes, made in order on this thread: what each step leaves is held against the promise."""

	def __init__(self, folder, monkeypatch, faults, tell=True):
		self.folder = str(folder)
		os.makedirs(self.folder, exist_ok=True)
		self.disk = PowerCut(monkeypatch, replugnotes, os.path.join(self.folder, newfiles.REPLUGS_FILE), faults)
		monkeypatch.setattr(replugnotes, "Say", lambda text: self.lines.append(text))
		monkeypatch.setattr(frametimes, "Say", lambda text: self.lines.append(text))
		monkeypatch.setattr(frametimes, "CLOSE_WAIT_S", 0)
		self.lines, self.replugs, self.number, self.told, self.canTell = [], [], 0, None, tell
		self.checked = 0
		self.disk.every = self.Promise
		append = frametimes.GrowingNpy.Append
		def Append(npy, values):
			append(npy, values)
			self.Promise()
		monkeypatch.setattr(frametimes.GrowingNpy, "Append", Append)
		self.times = frametimes.FrameTimes(self.folder, 10, name="Camera0")
		self.times.writer.Do = lambda write, *args: write(*args)
		self.times.Begin()

	def Promise(self):
		path = os.path.join(self.folder, "frametimes.npy")
		last = np.load(path)[0][-1] if os.path.exists(path) else 0
		need = [a for a, b in self.replugs if b is not None and b <= last]
		if self.told is not None and need == self.told[:len(need)]:
			return # metadata.csv says so
		for content in self.disk.left():
			got = said(self.folder + "-left", content)
			if got is not None:
				if got.damaged or [r[0] for r in got.replugs][:len(need)] != need or any(r[1] not in (None, b) for r, (_, b) in
						zip(got.replugs, self.replugs)):
					raise Broken(content, self.replugs, last, self.disk.log)
			self.checked += 1

	def Frames(self, count):
		for _ in range(count):
			self.number += 1
			self.times.Add(self.number, self.number / 100, self.number * 10 ** 7)

	def Gone(self):
		self.replugs.append([self.number, None])
		self.times.Gone(self.number)

	def Back(self, missed):
		last = self.number
		self.number += missed
		self.replugs[-1][1] = self.number + 1
		self.times.Back(last, self.number + 1, 1.5, 0.25)

	def Close(self):
		def Tell():
			self.told = [a for a, _ in self.replugs] if self.canTell else None
			return self.canTell
		self.times.Close(tell=Tell)


@settings(max_examples=int(os.environ.get("REPLUG_EXAMPLES", 300)), deadline=None)
@given(data=st.data())
def test_a_file_with_its_sign_never_lacks_a_replug(tmp_path_factory, data):
	# Whatever fails, and however often: and the recording loses no frame time by it
	faults = data.draw(st.lists(st.sampled_from((None, None) + FAULTS), max_size=40))
	with pytest.MonkeyPatch.context() as patch:
		r = Recording(tmp_path_factory.mktemp("notes") / "Camera0", patch, faults)
		for before, tries, missed in data.draw(st.lists(st.tuples(st.integers(0, 25), st.integers(0, 3), st.integers(0, 40)), max_size=4)):
			r.Frames(before)
			r.Gone()
			for _ in range(tries):
				r.times.Away()
			r.Back(missed)
			r.Frames(1)
		r.Frames(data.draw(st.integers(0, 35)))
		r.Close()
		assert r.times.error is None and r.times.saved == (r.times.count, r.times.count)
		got = replugnotes.Read(r.folder)
		if not any(faults):
			assert got == ([(a, b, 1.5, 0.25) for a, b in r.replugs], None)


def test_with_a_disk_that_works_each_note_is_flushed_before_a_frame_after_it(tmp_path, monkeypatch):
	r = Recording(tmp_path / "Camera0", monkeypatch, ())
	r.Frames(25)
	assert r.disk.flushed == SIGN
	r.Gone()
	assert r.disk.flushed == SIGN + b"gone,25\n" # at once, not with the next batch
	assert np.load(tmp_path / "Camera0" / "frametimes.npy").shape == (2, 25) # and the frames before it
	r.Back(74)
	assert r.disk.flushed == SIGN + b"gone,25\nback,25,100,1.5,0.25\n"
	r.Frames(12)
	r.Close()
	assert r.lines == [] and r.disk.log == [("open", None), ("flush", None)] + [("write", None), ("flush", None)] * 3


def test_back_that_cannot_be_written_holds_up_no_frame_times(tmp_path, monkeypatch):
	# "gone" says where it was: the sign stays, and "back" goes in once the disk takes it
	r = Recording(tmp_path / "Camera0", monkeypatch, [None] * 6 + ["fails"] * 4)
	r.Frames(5)
	r.Gone()
	r.Back(10)
	r.Frames(10)
	assert np.load(tmp_path / "Camera0" / "frametimes.npy").shape == (2, 15)
	assert replugnotes.Read(r.folder) == ([(5, None, None, None)], None)
	r.Frames(30)
	r.Close()
	assert replugnotes.Read(r.folder) == ([(5, 16, 1.5, 0.25)], None)
	assert len(r.lines) == 2 and "could not write into replugs.csv" in r.lines[0] and "written again" in r.lines[1], r.lines


def test_gone_is_tried_again_while_the_camera_is_away(tmp_path, monkeypatch):
	r = Recording(tmp_path / "Camera0", monkeypatch, [None] * 4 + ["part", "fails", "fails"])
	r.Frames(5)
	r.Gone()
	r.times.Away()
	assert r.disk.flushed == SIGN
	r.times.Away()
	r.times.Away()
	assert r.disk.flushed == SIGN + b"gone,5\n"


def test_a_note_that_cannot_be_written_takes_the_sign_with_it(tmp_path, monkeypatch):
	# Neither "gone" nor "back": emptied, before the first frame after it is in frametimes.npy. Its older note goes too
	# (each try: the cut of what the last one left, twice, with the file opened again between; then the cut to nothing)
	again = ["fails", None, "fails"]
	full = [None] * 8 + ["fails"] + again + again
	r = Recording(tmp_path / "Camera0", monkeypatch, full)
	r.Frames(5)
	r.Gone()
	r.Back(3)
	r.Frames(5)
	r.Gone()
	r.Back(3)
	r.Frames(10)
	assert r.disk.flushed == b"" and replugnotes.Read(r.folder) is None
	assert np.load(tmp_path / "Camera0" / "frametimes.npy").shape == (2, 20)
	# For good: the disk takes writes again by the next one, and a sign beside that one alone would say that this one never was
	r.Gone()
	r.Back(3)
	r.Frames(10)
	r.Close()
	assert sum("left empty" in line for line in r.lines) == 1 and r.disk.flushed == r.disk.Now() == b""


def test_notes_are_whole_again_after_the_sign_could_only_half_be_taken_back(tmp_path, monkeypatch):
	# The file was emptied, and that could not be flushed: what it holds is not known, so the next try writes all of it again
	again = ["fails", None, "fails"]
	r = Recording(tmp_path / "Camera0", monkeypatch, [None] * 4 + ["fails"] + again + again + [None, "fails"])
	r.Frames(5)
	r.Gone()
	r.Back(10)
	r.Frames(10)
	assert r.disk.Now() == b"" and np.load(tmp_path / "Camera0" / "frametimes.npy").shape == (2, 5)
	r.Frames(10)
	assert r.disk.flushed == SIGN + b"gone,5\nback,5,16,1.5,0.25\n"
	assert np.load(tmp_path / "Camera0" / "frametimes.npy").shape == (2, 25)


@pytest.mark.parametrize("tell", [True, False])
def test_frame_times_wait_while_the_sign_can_neither_be_kept_nor_taken_back(tmp_path, monkeypatch, tell):
	r = Recording(tmp_path / "Camera0", monkeypatch, [None] * 4 + ["fails"] * 1000, tell)
	r.Frames(5)
	r.Gone()
	r.Back(10)
	r.Frames(30)
	assert np.load(tmp_path / "Camera0" / "frametimes.npy").shape == (2, 5)
	assert any("frame times wait in memory" in line for line in r.lines)
	r.Close()
	# As it ends, metadata.csv says it first, and then they go in; if it can't, they are missing, and it says so
	assert r.times.saved == ((35, 35) if tell else (5, 5))
	assert (r.times.error is None) == tell and (tell or "replugs.csv" in r.times.error)


def test_a_sign_that_cannot_be_written_stops_nothing(tmp_path, monkeypatch):
	r = Recording(tmp_path / "Camera0", monkeypatch, ["fails"] * 1000)
	r.Frames(30)
	assert np.load(tmp_path / "Camera0" / "frametimes.npy").shape == (2, 30)
	r.Gone()
	r.Back(10)
	r.Frames(30)
	r.Close()
	assert r.times.error is None and r.times.saved == (60, 60) and replugnotes.Read(r.folder) is None


@pytest.mark.parametrize("refused", ["always", "after the start", "folders"])
def test_a_disk_that_flushes_nothing_costs_no_frame_times(tmp_path, monkeypatch, refused):
	# os.fsync answers "invalid argument", as some shares do, and every write works. Asked at the start, the file gets no sign, and
	# nothing waits for it; later on, or when replugs.csv takes nothing and only folders can't be flushed, metadata.csv has it
	fsync, now = os.fsync, {"refused": refused == "always"}
	def Fsync(fd):
		if now["refused"] and (refused != "folders" or stat.S_ISDIR(os.fstat(fd).st_mode)):
			raise OSError(errno.EINVAL, "Invalid argument")
		return fsync(fd)
	monkeypatch.setattr(os, "fsync", Fsync)
	monkeypatch.setattr(frametimes, "CLOSE_WAIT_S", 0)
	path = tmp_path / "Camera0" / "replugs.csv"
	if refused == "folders":
		PowerCut(monkeypatch, replugnotes, path, iter(lambda: "fails" if now["refused"] else None, 0))
	p = dict(configurator.DefaultParams(), cameraName="Camera0", cameraMake="emu", videoFolder=str(tmp_path), frameRate=10)
	(tmp_path / "Camera0").mkdir()
	grabdata = unicam.GrabData(p)
	times = grabdata["frameTimes"]
	unicam.WriteMetadata(p)
	times.Begin()
	assert (replugnotes.Read(path.parent) is None) == (refused == "always")
	for n in range(1, 11):
		times.Add(n, n / 10, n * 10 ** 8)
	times.Wait()
	now["refused"] = True
	times.Gone(10)
	grabdata["reconnects"].append([10, 31, 2.0, 0.25])
	times.Back(*grabdata["reconnects"][-1])
	for n in range(31, 61):
		times.Add(n, n / 10, n * 10 ** 8)
	times.Wait()
	assert np.load(path.parent / "frametimes.npy").shape[1] == (40 if refused == "always" else 10) # a killed one has them too
	grabdata["framesGrabbed"] = 40
	recording = unicam.Recording()
	unicam.SaveMetadata(p, grabdata, recording)
	assert recording.frameTimesError is None and np.load(path.parent / "frametimes.npy").shape[1] == 40
	with open(path.parent / "metadata.csv", newline="") as f:
		assert dict(csv.reader(f))["cameraReconnects"] == "[[10, 31, 2.0, 0.25]]"


def test_frame_times_are_held_back_when_no_file_can_say_that_it_was_unplugged(tmp_path, monkeypatch):
	# replugs.csv can be neither written nor emptied, and metadata.csv can't be written as the recording ends: the frame times from
	# after the replug are missing then, and said to be, not there beside a sign that says it never was
	now = {"away": False}
	path = tmp_path / "Camera0" / "replugs.csv"
	PowerCut(monkeypatch, replugnotes, path, iter(lambda: "fails" if now["away"] else None, 0))
	monkeypatch.setattr(frametimes, "CLOSE_WAIT_S", 0)
	p = dict(configurator.DefaultParams(), cameraName="Camera0", cameraMake="emu", videoFolder=str(tmp_path), frameRate=10)
	path.parent.mkdir()
	grabdata = unicam.GrabData(p)
	times = grabdata["frameTimes"]
	unicam.WriteMetadata(p)
	times.Begin()
	for n in range(1, 11):
		times.Add(n, n / 10, n * 10 ** 8)
	times.Wait()
	now["away"] = True
	times.Gone(10)
	grabdata["reconnects"].append([10, 31, 2.0, 0.25])
	times.Back(*grabdata["reconnects"][-1])
	for n in range(31, 61):
		times.Add(n, n / 10, n * 10 ** 8)
	def Refused(cam_params):
		raise OSError(28, "No space left on device")
	monkeypatch.setattr(unicam, "WriteMetadata", Refused)
	grabdata["framesGrabbed"] = 40
	recording = unicam.Recording()
	unicam.SaveMetadata(p, grabdata, recording)
	assert replugnotes.Read(path.parent) == ([], None) and np.load(path.parent / "frametimes.npy").shape[1] == 10
	assert "10 of the video's 40 frames" in recording.frameTimesError


def test_a_file_is_on_the_disk_once_its_name_is(tmp_path, monkeypatch):
	# Moved into place, a file is the one before it again after a power cut, until its folder is flushed too (Windows flushes none)
	path, flushed, fsync = tmp_path / "metadata.csv", [], os.fsync
	path.write_bytes(b"cameraReconnects")
	def Fsync(fd):
		flushed.append(os.fstat(fd).st_ino)
		fsync(fd)
	monkeypatch.setattr(os, "fsync", Fsync)
	newfiles.OnDisk(str(path))
	assert flushed == [os.stat(at).st_ino for at in ((path,) if os.name == "nt" else (path, tmp_path))]


def test_a_camera_gone_again_before_it_sent_a_frame_is_gone_once(tmp_path, monkeypatch):
	r = Recording(tmp_path / "Camera0", monkeypatch, ())
	r.Frames(5)
	r.Gone()
	r.times.Gone(5)
	r.Back(10)
	assert r.disk.flushed == SIGN + b"gone,5\nback,5,16,1.5,0.25\n"


# ------------------------------------------------------------------ in a recording

def test_the_sign_is_on_the_disk_before_the_camera_is_ready(tmp_path, monkeypatch):
	disk = PowerCut(monkeypatch, replugnotes, tmp_path / "Camera0" / "replugs.csv")
	ready = []
	monkeypatch.setattr(unicam, "SignalReady", lambda cam_params, ok=True, error="": ready.append((ok, disk.flushed)))
	record(tmp_path, monkeypatch)
	assert ready == [(True, SIGN)] and disk.flushed == SIGN


def test_a_note_is_tried_again_at_each_look_for_the_camera(monkeypatch):
	# WaitForCamera looks for it every second: with each look, FrameTimes.Away
	away = []
	back = iter([None, None, None, "camera"])
	cam = types.SimpleNamespace(Reopen=lambda cam_params, camera: next(back), StartGrabbing=lambda camera: True)
	grabdata = {"frameTimes": types.SimpleNamespace(Away=lambda: away.append(1))}
	monkeypatch.setattr(unicam, "RECONNECT_EVERY_S", 0)
	monkeypatch.setattr(status, "This", lambda: types.SimpleNamespace(OthersGoOn=lambda: True))
	assert unicam.WaitForCamera(cam, {"cameraName": "Camera0", "recTimeInSec": 10}, None, grabdata, []) == "camera"
	assert len(away) == 3


def test_a_camera_that_does_not_start_has_no_sign(tmp_path, monkeypatch):
	p = dict(configurator.DefaultParams(), cameraName="Camera0", videoFolder=str(tmp_path))
	times = frametimes.FrameTimes(str(tmp_path / "Camera0"), 100)
	assert not unicam.StartGrabbing(None, p, types.SimpleNamespace(StartGrabbing=lambda camera: False), times)
	assert not (tmp_path / "Camera0").exists()


@pytest.mark.parametrize("first", [30, 0], ids=["after 30 frames", "before its first frame"])
def test_what_a_recording_killed_after_a_replug_has(tmp_path, monkeypatch, first):
	# GrabFrames itself, two cameras on one trigger: Camera1 is unplugged and plugged back in. What is on the disk at each batch
	# of its frame times (each a moment at which it could be killed) says so; and at the end, metadata.csv says the same
	trigger = Trigger(lambda k, f: 0.002, lambda k, f: 0.002, lostAt=first, backAt=first + 30)
	rows = [0] * (2 * status.WIDTH)
	cams = {"Camera0": status.Camera(rows, 0), "Camera1": status.Camera(rows, 1)}
	monkeypatch.setattr(status, "This", lambda: cams.get(threading.current_thread().name, status.Camera()))
	monkeypatch.setattr(unicam, "ImportCam", lambda make, params=None: trigger.Module(int(make[-1])))
	monkeypatch.setattr(unicam, "RECONNECT_EVERY_S", 0.01)
	disk = PowerCut(monkeypatch, replugnotes, tmp_path / "Camera1" / "replugs.csv")
	left, append = [], frametimes.GrowingNpy.Append
	def Append(npy, values):
		append(npy, values)
		if os.path.normpath(npy.path) == os.path.normpath(str(tmp_path / "Camera1" / "frametimes.npy")):
			left.append((int(values[-1][0]), disk.flushed))
	monkeypatch.setattr(frametimes.GrowingNpy, "Append", Append)
	threads = []
	for c, name in enumerate(cams):
		p = configurator.DefaultParams()
		p.update(cameraMake="fake{}".format(c), cameraName=name, videoFolder=str(tmp_path), frameRate=30, recTimeInSec=4, chunkLengthInSec=1,
			displayFrameRate=0, writeQueueMaxSec="None")
		threads.append(threading.Thread(target=unicam.GrabFrames, name=name, args=(p, [], [], [])))
	for t in threads:
		t.start()
	for t in threads:
		t.join(30)
	assert not any(t.is_alive() for t in threads)
	with open(tmp_path / "Camera1" / "metadata.csv", newline="") as f:
		told = eval(dict(csv.reader(f))["cameraReconnects"])
	assert len(told) == 1 and told[0][0] == first
	after = [content for last, content in left if last > first]
	assert len(after) >= 2
	for content in after:
		assert said(tmp_path / "left", content) == ([tuple(told[0])], None)
	assert [content for last, content in left if last <= first] == [SIGN] * (1 if first else 0) # its frames before, in by then
	assert replugnotes.Read(tmp_path / "Camera0") == ([], None)


def test_a_recordings_files_have_the_notes_and_an_empty_one_goes(tmp_path):
	params = configurator.FillCameraLists(dict(configurator.DefaultParams(), numCams=1, videoFolder=str(tmp_path)))
	files = newfiles.Claim(params)
	path = tmp_path / "Camera0" / "replugs.csv"
	assert path.exists() and replugnotes.Read(tmp_path / "Camera0") is None
	newfiles.Release(files)
	assert not path.exists()
	path.parent.mkdir(exist_ok=True)
	path.write_bytes(SIGN)
	with pytest.raises(newfiles.WouldOverwrite, match="replugs.csv"):
		newfiles.Check(params)
