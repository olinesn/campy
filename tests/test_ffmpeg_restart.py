"""
restartFfmpeg: a camera's ffmpeg that stops mid-recording is restarted, the
camera never stopping, and its video goes on in a new file (0.part2.mp4).
Every frame is accounted for: each file's frames are the ones segments.csv
says, frame for frame (each fake frame's gray level is its number), and
frametimes.npy has one row per video frame, the files read one after the
other. And when it must not restart: three times an hour already, the disk,
a calibration video.
"""

import csv
import os
import re
import shutil
import stat
import subprocess
import sys
import threading

import imageio_ffmpeg
import numpy as np
import pytest

from campy import newfiles, segments, writer
from campy.cameras import unicam
from test_failures import CameraProcess, FakeCamera, fake_write_frames, params
from test_videoread import Frame, Index


def Killer(at):
	# A FakeCamera on_frame that kills a camera's ffmpeg at each of these frames. Each kill is for an ffmpeg that is
	# running and has written something: one due while the next is still starting (it can take more than a second on a
	# busy machine, and frames go on) waits for it, rather than going to the one already stopped. An ffmpeg that wrote
	# nothing is not a stop these tests are about: it is started again on the same file (writer.FirstFrames).
	found, paths, killed = [], [], []
	due = []
	real = writer.FfmpegProcess

	def ffmpeg_process(w):
		paths.append(w.gi_frame.f_locals["path"])
		found.append(real(w))
		return found[-1]

	def on_frame(n):
		if n in at:
			due.append(n)
		if due and found and found[-1] not in killed and newfiles.Size(paths[len(found) - 1]):
			due.pop()
			killed.append(found[-1])
			found[-1].kill()
	return ffmpeg_process, on_frame, found


def Levels(path):
	# Each frame's gray level, decoded
	reader = imageio_ffmpeg.read_frames(path)
	meta = reader.__next__()
	w, h = meta["size"]
	return [int(round(np.frombuffer(f, np.uint8).reshape(h, w, -1).mean())) for f in reader]


def Near(level, number):
	# A decoded frame's gray level is its frame number's (mod 256), to within the encoder's rounding
	d = abs(level - number % 256)
	return min(d, 256 - d) <= 3


def ReadSegments(folder):
	with open(os.path.join(folder, "segments.csv"), newline="") as f:
		return list(csv.DictReader(f))


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("decimals", [2, 4])
def test_frame_times_are_the_videos_at_a_rate_of_more_than_two_decimals(tmp_path, monkeypatch, decimals, restart):
	# A trigger every 30 ms, and an ffmpeg that stops partway. imageio-ffmpeg 0.6.0 gives ffmpeg the rate to two decimals:
	# the file couldn't be counted then, and frametimes.npy kept a row for each of the frames lost in that ffmpeg (449 rows
	# for 407 frames), so with restartFfmpeg every row after them was of another frame than the video's. Both of its ways
	# are tried here, whichever version is installed
	write = writer.write_frames
	monkeypatch.setattr(writer, "write_frames", lambda *a, fps, **k: write(*a, fps=round(fps, decimals), **k))
	ffmpeg_process, on_frame, found = Killer({450})
	monkeypatch.setattr(writer, "FfmpegProcess", ffmpeg_process)

	class Camera(FakeCamera):
		def GetImageArray(self, grab): # over the 8 KB Python buffers for ffmpeg's pipe, as every real frame is
			return np.full((128, 128), grab % 256, dtype=np.uint8)
	# The frames come faster than frameRate only to keep the test short: the video's times go by its frameRate
	run = CameraProcess(monkeypatch, params(tmp_path, frameRate=33.3333, recTimeInSec=18, restartFfmpeg=restart,
		keyframeInterval=0.5, frameWidth=128, frameHeight=128), Camera(frameRate=150, on_frame=on_frame))
	run.Run(timeout=60)
	files = [r["file"] for r in ReadSegments(run.Folder())] if restart else ["0.mp4"]
	assert len(files) == len(found) == (2 if restart else 1)
	levels = [level for f in files for level in Levels(os.path.join(run.Folder(), f))]
	rows = [int(n) for n in run.FrameTimes()[0]]
	assert len(rows) == len(levels) == int(run.Metadata()["framesWritten"])
	assert [n for n, level in zip(rows, levels) if not Near(level, n)] == []


@pytest.mark.parametrize("keyframes", ["None", 0.5]) # None: libx264's B-frames, fragments cut between keyframes
def test_a_killed_ffmpeg_is_restarted_and_every_frame_accounted_for(tmp_path, monkeypatch, capsys, keyframes):
	ffmpeg_process, on_frame, found = Killer({250})
	monkeypatch.setattr(writer, "FfmpegProcess", ffmpeg_process)
	camera = FakeCamera(on_frame=on_frame)
	run = CameraProcess(monkeypatch, params(tmp_path, recTimeInSec=6, restartFfmpeg=True, keyframeInterval=keyframes),
		camera)
	run.Run(timeout=40)
	out = capsys.readouterr().out
	folder = run.Folder()
	assert len(found) == 2 and found[1].returncode == 0 # the second ffmpeg ended as the recording did

	# The camera never stopped, and nothing failed
	assert run.recording.Failures() == [] and run.recording.restarts == 1
	meta = run.Metadata()
	assert meta["totalFrames"] == "600" and "videoError" not in meta
	assert meta["ffmpegRestarts"] == "1" and meta["videoFiles"] == "['0.mp4', '0.part2.mp4']"
	assert "Camera0: ffmpeg restarted (restart 1 of 3 allowed in an hour). The camera never stopped; its video goes " \
		"on in 0.part2.mp4, from frame " in out

	# segments.csv: which frames each file holds
	rows = ReadSegments(folder)
	assert [r["file"] for r in rows] == ["0.mp4", "0.part2.mp4"]
	first, second = rows
	assert first["first_frame"] == "1" and first["ended"].startswith("ffmpeg stopped after taking ")
	assert int(second["first_frame"]) == int(first["last_frame"]) + 1 and second["last_frame"] == "600"
	assert second["ended"] == "the recording ended" and second["lost"] == "0"
	lost = segments.ParseRanges(first["lost_frames"])
	assert int(first["lost"]) == len(lost) > 0
	assert int(first["frames"]) + len(lost) == int(first["last_frame"]) # every frame given to it: in it, or lost
	assert meta["framesLostInEncoder"] == str(len(lost))

	# Each file holds the frames segments.csv says, in order, frame for frame
	frames = run.FrameTimes()
	numbers = [int(n) for n in frames[0]]
	expected = [n for n in range(1, 601) if n not in set(lost)]
	assert numbers == expected # one row per video frame: the lost ones left out, and only those
	assert len(np.load(os.path.join(folder, "hosttimes.npy"))) == len(expected)
	assert meta["framesWritten"] == str(len(expected))
	# The end line: what the camera grabbed, and what the two files hold
	assert "Camera0 grabbed 600 frames at 100 fps; its 2 video files hold {} ({} lost in a stopped ffmpeg).\n".format(
		len(expected), len(lost)) in out
	levels = Levels(os.path.join(folder, "0.mp4")) + Levels(os.path.join(folder, "0.part2.mp4"))
	assert len(levels) == len(expected)
	assert [n for n, level in zip(expected, levels) if not Near(level, n)] == []
	assert len(levels[:int(first["frames"])]) == int(first["frames"])


@pytest.mark.parametrize("slow_start", [False, True]) # True: a new ffmpeg takes longer to start than the kills are apart
def test_at_most_three_restarts_an_hour(tmp_path, monkeypatch, capsys, slow_start):
	ffmpeg_process, on_frame, found = Killer({100, 200, 300, 400})
	monkeypatch.setattr(writer, "FfmpegProcess", ffmpeg_process)
	if slow_start:
		real, opened = writer.OpenWriter, []

		def open_writer(*args, **kwargs):
			opened.append(1)
			if len(opened) == 3:
				threading.Event().wait(1.5) # CameraProcess's time.sleep skips waits this long
			return real(*args, **kwargs)
		monkeypatch.setattr(writer, "OpenWriter", open_writer)
	camera = FakeCamera(on_frame=on_frame)
	# Long enough for the kills on any machine: the fourth ends the recording, well before this
	run = CameraProcess(monkeypatch, params(tmp_path, recTimeInSec=30, restartFfmpeg=True), camera)
	run.Run(timeout=60)
	out = capsys.readouterr().out
	assert len(found) == 4 and run.recording.restarts == 3, out
	# The fourth stop ends the camera's recording, as without restartFfmpeg
	assert len(run.recording.Failures()) == 1, out
	(failure,) = run.recording.Failures()
	assert failure.startswith("ffmpeg stopped after taking ") and " frames into 0.part4.mp4, with exit code" in failure
	assert failure.endswith(". It was not restarted: it was restarted 3 times in the last hour, the most allowed")
	assert re.search(r"Camera0 grabbed \d+ frames at \d+ fps; its 4 video files hold \d+ \(([^)]*, )?\d+ lost in "
		r"stopped ffmpegs(, \d+ after its ffmpeg stopped)?\)\.\n", out), out
	assert "Stopping Camera0." in out and camera.closed
	meta = run.Metadata()
	assert int(meta["totalFrames"]) < 3000 and meta["videoError"] == failure
	rows = ReadSegments(run.Folder())
	assert [r["file"] for r in rows] == ["0.mp4", "0.part2.mp4", "0.part3.mp4", "0.part4.mp4"]
	assert all(r["ended"].startswith("ffmpeg stopped after taking ") for r in rows)
	# Every file counted; frametimes.npy holds their frames, in order
	held = [int(r["frames"]) for r in rows]
	expected = []
	for r in rows:
		lost = set(segments.ParseRanges(r["lost_frames"]))
		expected += [n for n in range(int(r["first_frame"]), int(r["last_frame"]) + 1) if n not in lost]
	assert [int(n) for n in run.FrameTimes()[0]] == expected and len(expected) == sum(held)
	for r in rows:
		# A file killed within a second holds no fragment yet: nothing in it can be read, and it says 0
		if int(r["frames"]):
			assert len(Levels(os.path.join(run.Folder(), r["file"]))) == int(r["frames"])


def test_not_restarted_when_the_disk_is_nearly_full(tmp_path, monkeypatch, capsys):
	ffmpeg_process, on_frame, found = Killer({150})
	monkeypatch.setattr(writer, "FfmpegProcess", ffmpeg_process)
	monkeypatch.setattr(writer.shutil, "disk_usage", lambda path: type("Usage", (), {"free": 1.5e9})())
	run = CameraProcess(monkeypatch, params(tmp_path, recTimeInSec=6, restartFfmpeg=True), FakeCamera(on_frame=on_frame))
	run.Run(timeout=40)
	(failure,) = run.recording.Failures()
	assert failure.endswith(". It was not restarted: the disk is nearly full (1.50 GB free)"), failure
	assert len(found) == 1 and not os.path.exists(os.path.join(run.Folder(), "segments.csv"))


def test_not_restarted_when_ffmpeg_says_the_disk_is_full(tmp_path, monkeypatch, capsys):
	def write_frames(path, size, **kwargs):
		count = 0
		while True:
			frame = yield
			if frame is not None:
				count += 1
				if count > 30:
					raise IOError("[Errno 32] Broken pipe\n\nFFMPEG STDERR OUTPUT:\nav_interleaved_write_frame(): "
						"No space left on device")
	monkeypatch.setattr(writer, "write_frames", write_frames)
	monkeypatch.setattr(writer.segments, "CountFrames", lambda path, rate, given, **k: bytearray([1] * 30 + [0]))
	run = CameraProcess(monkeypatch, params(tmp_path, recTimeInSec=6, restartFfmpeg=True), FakeCamera())
	run.Run(timeout=40)
	(failure,) = run.recording.Failures()
	assert failure.endswith(". It was not restarted: the disk is the cause (\"no space left\")"), failure
	assert run.Metadata()["framesWritten"] == "30"


def SmallDiskFfmpeg(tmp_path, limit):
	# The real ffmpeg on a disk that refuses its writes while it still has free space (a FAT32 or exFAT disk at its
	# file-size limit, a disk quota): a file-size limit (RLIMIT_FSIZE, SIGXFSZ ignored), so its writes fail with
	# EFBIG, "File too large". POSIX only.
	real = imageio_ffmpeg.get_ffmpeg_exe()
	wrapper = tmp_path / "ffmpeg-on-a-small-disk"
	wrapper.write_text("#!{}\nimport os, resource, signal, sys\nsignal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
		"resource.setrlimit(resource.RLIMIT_FSIZE, ({limit}, {limit}))\nos.execv({real!r}, [{real!r}] + sys.argv[1:])\n"
		.format(sys.executable, limit=limit, real=real))
	wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
	return str(wrapper)


@pytest.mark.skipif(sys.platform == "win32", reason="limits ffmpeg's file size with RLIMIT_FSIZE (POSIX only)")
def test_not_restarted_when_the_real_ffmpeg_says_the_disk_refused_its_write(tmp_path, monkeypatch, capfd):
	# imageio-ffmpeg leaves ffmpeg's stderr to the console: its words are not in the error the writer gets, and
	# the stand-in above put them there. The real ffmpeg's "File too large" must stop the restart all the same.
	monkeypatch.setenv("IMAGEIO_FFMPEG_EXE", SmallDiskFfmpeg(tmp_path, 4096))
	run = CameraProcess(monkeypatch, params(tmp_path / "rec", recTimeInSec=6, restartFfmpeg=True,
		ffmpegLogLevel="error"), FakeCamera())
	run.Run(timeout=60)
	err = capfd.readouterr().err
	assert "File too large" in err, "ffmpeg did not hit the file-size limit: " + err[-2000:]
	assert run.recording.restarts == 0, (run.recording.restarts, run.recording.videoFiles)
	(failure,) = run.recording.Failures()
	assert failure.endswith(". It was not restarted: the disk is the cause (\"file too large\")"), failure


def test_a_calibration_video_is_not_restarted(tmp_path, monkeypatch):
	ffmpeg_process, on_frame, found = Killer({150})
	monkeypatch.setattr(writer, "FfmpegProcess", ffmpeg_process)
	run = CameraProcess(monkeypatch, params(tmp_path, recTimeInSec=6, restartFfmpeg=True,
		videoFilename="0-calibration.mp4"), FakeCamera(on_frame=on_frame))
	run.Run(timeout=40)
	(failure,) = run.recording.Failures()
	assert failure.endswith(". It was not restarted: a calibration video is not restarted"), failure
	assert len(found) == 1


def test_a_new_ffmpeg_that_does_not_start_is_tried_again(tmp_path, monkeypatch, capsys):
	# The first restart's ffmpeg does not start; the next one does, into the same file name
	starts = []
	fake = fake_write_frames(fail_at=None)

	def write_frames(path, size, **kwargs):
		starts.append(os.path.basename(path))
		if len(starts) == 2:
			raise FileNotFoundError("no ffmpeg this time")
		if len(starts) == 1:
			return fake_write_frames(fail_at=40)(path, size, **kwargs)
		return fake(path, size, **kwargs)
	monkeypatch.setattr(writer, "write_frames", write_frames)
	monkeypatch.setattr(writer.segments, "CountFrames", lambda path, rate, given, **k: bytearray([1] * (given - 1) + [0]))
	run = CameraProcess(monkeypatch, params(tmp_path, recTimeInSec=2, restartFfmpeg=True), FakeCamera())
	run.Run(timeout=40)
	out = capsys.readouterr().out
	assert starts == ["0.mp4", "0.part2.mp4", "0.part2.mp4"]
	assert "Camera0: ffmpeg did not start again: no ffmpeg this time" in out
	assert run.recording.restarts == 1 and run.recording.Failures() == [] # restarts that started
	assert "ffmpeg restarted (restart 2 of 3 allowed in an hour)" in out # but each try counts
	assert [r["file"] for r in ReadSegments(run.Folder())] == ["0.mp4", "0.part2.mp4"]
	assert run.Metadata()["framesWritten"] == "199" # 200 grabbed, the one the first ffmpeg failed on lost


# ------------------------------------------------------------------ segments.py

def test_part_names():
	assert segments.PartName("0.mp4", 1) == "0.mp4"
	assert segments.PartName("0.mp4", 2) == "0.part2.mp4"
	assert segments.PartName("Camera1.mov", 12) == "Camera1.part12.mov"
	assert segments.JoinedName("0.mp4") == "0.joined.mp4"
	assert segments.Part("0.part3.mp4") == 3 and segments.Part("0.mp4") is None


def test_ranges():
	assert segments.Ranges([7, 1, 2, 3, 9, 10]) == "1-3;7;9-10"
	assert segments.Ranges([]) == ""
	assert segments.ParseRanges("1-3;7;9-10") == [1, 2, 3, 7, 9, 10]
	assert segments.ParseRanges("") == []


def test_frame_runs():
	runs = segments.FrameRuns()
	for n in [5, 6, 7, 10, 11, 20]:
		runs.Add(n)
	assert [runs.Number(i) for i in range(6)] == [5, 6, 7, 10, 11, 20]
	assert runs.first == 5 and runs.last == 20 and runs.count == 6 and len(runs.starts) == 3


def test_keep_rows():
	assert list(segments.KeepRows([1, 2, 3, 4], {2, 3, 99})) == [True, False, False, True]
	assert list(segments.KeepRows([1, 2], set())) == [True, True]


def test_video_for(tmp_path):
	assert segments.VideoFor(str(tmp_path), "0.mp4") == "0.mp4" # no segments.csv: the one file
	segments.Write(str(tmp_path), [{"file": "0.mp4"}, {"file": "0.part2.mp4"}])
	with pytest.raises(segments.NeedsJoin, match=r"its video is in 2 files \(0\.mp4, 0\.part2\.mp4\).*--only join --force"):
		segments.VideoFor(str(tmp_path), "0.mp4") # no metadata.csv totals: it did not close, so post needs --force
	(tmp_path / "metadata.csv").write_text('"framesWritten","10"\n')
	with pytest.raises(segments.NeedsJoin, match=r"--only join$"):
		segments.VideoFor(str(tmp_path), "0.mp4")
	(tmp_path / "0.joined.mp4").write_bytes(b"x")
	assert segments.VideoFor(str(tmp_path), "0.mp4") == "0.joined.mp4"
	assert segments.LostFrames(str(tmp_path)) == set()


def test_the_watch_says_the_same_limit():
	from campy import watch
	assert watch.RESTARTS_PER_HOUR == writer.RESTARTS_PER_HOUR


# ------------------------------------------------------------------ after the recording: the tools

@pytest.mark.parametrize("codec", ["h264", "h265"]) # H.265 tagged hvc1, its codec header in the file's header only
def test_the_tools_after_a_restart(tmp_path, monkeypatch, capsys, codec):
	from campy import align, liveexport, post, videoread
	ffmpeg_process, on_frame, found = Killer({250})
	monkeypatch.setattr(writer, "FfmpegProcess", ffmpeg_process)
	run = CameraProcess(monkeypatch, params(tmp_path, recTimeInSec=6, restartFfmpeg=True, keyframeInterval=0.5,
		codec=codec), FakeCamera(on_frame=on_frame))
	run.Run(timeout=40)
	folder = run.Folder()
	lost = segments.LostFrames(folder)
	expected = [n for n in range(1, 601) if n not in lost]

	# Before the join: the tools that need one video say how to make it, campy-infer's folder scan too (each part on
	# its own would number its frames from 0); a part named by itself is run as it is
	with pytest.raises(liveexport.ExportError, match="campy-session post .* --only join$"):
		liveexport.Camera(str(tmp_path), "Camera0")
	with pytest.raises(SystemExit, match="campy-session post .* --only join"):
		videoread.FindVideos([str(tmp_path)])
	part2 = os.path.join(folder, "0.part2.mp4")
	assert videoread.FindVideos([part2]) == [part2]

	# The join: one video, the files' packets, as many as frametimes.npy has rows
	class Log:
		said = []
		def Say(self, text):
			self.said.append(text)
	state, message = post.StepJoin(str(tmp_path), {}, Log(), stop=None)
	assert (state, message) == ("done", "1 camera's video files joined into one, checked packet by packet"), Log.said
	assert Log.said[0].startswith("Camera0: 2 files joined into 0.joined.mp4, {} frames, the same packets".format(
		len(expected)))
	levels = Levels(os.path.join(folder, "0.joined.mp4"))
	assert len(levels) == len(expected) and [n for n, lv in zip(expected, levels) if not Near(lv, n)] == []
	assert not post.Fragmented(os.path.join(folder, "0.joined.mp4"))
	assert post.StepJoin(str(tmp_path), {}, Log(), stop=None)[0] == "done" # again: joined already
	assert post.StepJoin(str(tmp_path), {"join": False}, Log())[0] == "skipped"

	# campy-live-export's camera (so campy-label-pack's and campy-model-fit's): the joined video, frame for frame
	camera = liveexport.Camera(str(tmp_path), "Camera0")
	assert camera.video == "0.joined.mp4"
	assert list(camera.Index(expected)) == list(range(len(expected)))
	assert list(camera.Index(sorted(lost))) == [-1] * len(lost)
	assert [os.path.basename(v) for v in videoread.FindVideos([str(tmp_path)])] == ["0.joined.mp4"]
	assert align.LoadCamera(folder)["warnings"] == []

	# A recording cut short before campy took the lost frames' rows out: the readers leave them out
	everything = np.arange(1, 601)
	np.save(os.path.join(folder, "frametimes.npy"), np.vstack([everything, everything / 100.0]))
	np.save(os.path.join(folder, "hosttimes.npy"), everything * 1000)
	camera = liveexport.Camera(str(tmp_path), "Camera0")
	assert list(camera.frames) == expected and list(camera.host) == [n * 1000 for n in expected]
	cam = align.LoadCamera(folder)
	assert list(cam["frame"]) == expected and len(cam["host_ns"]) == len(expected)
	assert cam["warnings"] == ["{} frames lost in a stopped ffmpeg still had rows (the recording stopped without "
		"closing?), and are left out".format(len(lost))]


def test_a_join_that_does_not_match_frametimes_is_not_kept(tmp_path, monkeypatch):
	from campy import post
	ffmpeg_process, on_frame, found = Killer({250})
	monkeypatch.setattr(writer, "FfmpegProcess", ffmpeg_process)
	run = CameraProcess(monkeypatch, params(tmp_path, recTimeInSec=4, restartFfmpeg=True),
		FakeCamera(on_frame=on_frame))
	run.Run(timeout=40)
	folder = run.Folder()
	frames = np.load(os.path.join(folder, "frametimes.npy"))
	np.save(os.path.join(folder, "frametimes.npy"), frames[:, :-5]) # 5 rows short
	with pytest.raises(post.PostError, match=r"its video files hold \d+ frames, and frametimes\.npy has \d+ rows"):
		post.Join(folder, post.Ffmpeg())
	assert sorted(f for f in os.listdir(folder) if f.endswith(".mp4")) == ["0.mp4", "0.part2.mp4"]


def Packets(path):
	# How many frames a player that counts packets finds: the cut one too, if it is there
	out = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "quiet", "-i", path, "-map", "0:v:0", "-c", "copy", "-f",
		"framecrc", "-"], capture_output=True, check=True).stdout
	return sum(line.startswith(b"0,") for line in out.splitlines())


def CutAFrame(path, given):
	# The file as a killed ffmpeg leaves it when it was writing its last fragment (32 KB at a time): cut in the middle of
	# a frame of it
	count, size = segments.CountFrames, os.path.getsize(path)
	for end in range(size - 5, size // 4, -5):
		os.truncate(path, end)
		cut = []
		try:
			count(path, 100, given, beyond=[], corrupt=cut)
		except segments.Uncounted:
			continue
		if cut:
			return
	raise AssertionError("no cut frame made")


class Said(list):
	def Say(self, text):
		self.append(text)


def JoinedRight(root):
	# Joins Camera0's files, and holds every frame of the joined video against its row in campy-live-export's reader. A
	# recording cut short can have frames past its last row, whose frame times were never written
	from campy import liveexport, post
	log = Said()
	state, _ = post.StepJoin(str(root), {}, log)
	assert state == "done", log
	camera = liveexport.Camera(str(root), "Camera0")
	path = os.path.join(str(root), "Camera0", "0.joined.mp4")
	levels = Levels(path)
	beyond = camera.held.beyond if camera.held else 0
	# (Levels reads the video by time: a gap in it would be filled with a frame more)
	assert camera.video == "0.joined.mp4" and len(levels) == len(camera.frames) + beyond == Packets(path)
	numbers = camera.frames.tolist() + [camera.frames[-1] + 1 + i for i in range(beyond)]
	assert len(numbers) > 100 and [(n, lv) for n, lv in zip(numbers, levels) if not Near(lv, n)] == []
	return camera, log


@pytest.mark.parametrize("cut_last", [False, True]) # True: the kill also cut the last file in the middle of a frame
@pytest.mark.parametrize("first_file", ["holds frames", "holds none"])
def test_a_restarted_camera_cut_short_is_joined_right(tmp_path, monkeypatch, first_file, cut_last):
	# A restart, and then campy is killed (or the power fails) before segments.csv has the new file's first frame: it was
	# written as the new ffmpeg started, and again only once the stopped file was counted, which is sooner than the new
	# ffmpeg takes a frame when that file is short. Every row was then taken for the last file's. With frames in the first
	# file the join was refused for good; with none (ffmpeg stopped in its first second), each frame of the joined video
	# got another frame's number and time, and the join said "done"
	ffmpeg_process, kill, found = Killer({330}) # (not 250: 257 frames off is 1 gray level off, as levels repeat after 256)
	monkeypatch.setattr(writer, "FfmpegProcess", ffmpeg_process)
	rec, left = tmp_path / "rec", tmp_path / "left"

	def on_frame(n):
		kill(n)
		if n == 599: # what a kill here leaves
			shutil.copytree(rec, left)
	run = CameraProcess(monkeypatch, params(rec, recTimeInSec=6, restartFfmpeg=True), FakeCamera(on_frame=on_frame))
	run.Run(timeout=60)
	folder = str(left / "Camera0")
	assert run.recording.restarts == 1 and not segments.Closed(folder)
	rows = segments.Read(folder)
	assert [r["file"] for r in rows] == ["0.mp4", "0.part2.mp4"] and rows[0]["frames"] > 0
	if first_file == "holds none": # as campy has it for an ffmpeg killed before it wrote a fragment
		os.truncate(os.path.join(folder, "0.mp4"), 0)
		rows[0].update(frames=0, lost=rows[0]["last_frame"], lost_frames="1-{}".format(rows[0]["last_frame"]))
	rows[1].update(first_frame=None) # as Parts.Add wrote it: the count can also end just after the next one's first frame
	segments.Write(folder, rows)
	if cut_last:
		CutAFrame(os.path.join(folder, "0.part2.mp4"), 600)
	camera, log = JoinedRight(left)
	assert ("Without 1 frame, cut in the middle" in log[0]) == cut_last
	assert camera.frames[-1] > rows[0]["last_frame"] and not set(camera.frames.tolist()) & segments.LostFrames(folder)


def test_a_file_cut_in_a_frame_is_joined_without_that_frame(tmp_path, monkeypatch):
	# The stopped ffmpeg was killed as it wrote a fragment: campy counts the cut frame as lost, and the join counted its
	# packet, so it refused the recording for good ("hold 433 frames, and frametimes.npy has 432 rows")
	ffmpeg_process, on_frame, found = Killer({250})
	monkeypatch.setattr(writer, "FfmpegProcess", ffmpeg_process)
	real, cut = segments.CountFrames, []

	def count(path, rate, given, **k): # its ffmpeg has ended, and nothing has read the file yet
		if not cut:
			cut.append(path)
			monkeypatch.setattr(segments, "CountFrames", real)
			CutAFrame(path, given)
		return real(path, rate, given, **k)
	monkeypatch.setattr(segments, "CountFrames", count)
	run = CameraProcess(monkeypatch, params(tmp_path, recTimeInSec=5, restartFfmpeg=True), FakeCamera(on_frame=on_frame))
	run.Run(timeout=60)
	assert run.recording.restarts == 1 and run.recording.Failures() == [] and segments.Closed(run.Folder())
	files = [os.path.join(run.Folder(), name) for name in segments.Files(run.Folder())]
	rows = run.FrameTimes()[0]
	assert sum(map(Packets, files)) == len(rows) + 1 # the cut one is in its file, and has no row
	camera, log = JoinedRight(tmp_path)
	assert log[0].endswith(". Without 1 frame, cut in the middle as its ffmpeg was killed")
	assert camera.frames.tolist() == [int(n) for n in rows]


def test_a_plain_mp4_cut_off_holds_nothing(tmp_path, monkeypatch, capsys):
	# fragmentedVideo False: a killed ffmpeg's MP4 has no index, so none of it can be read. Every frame given to it
	# is lost, the camera goes on into the next file, and the join leaves the empty one out
	from campy import post
	ffmpeg_process, on_frame, found = Killer({150})
	monkeypatch.setattr(writer, "FfmpegProcess", ffmpeg_process)
	run = CameraProcess(monkeypatch, params(tmp_path, recTimeInSec=4, restartFfmpeg=True, fragmentedVideo=False),
		FakeCamera(on_frame=on_frame))
	run.Run(timeout=40)
	first, second = ReadSegments(run.Folder())
	assert first["frames"] == "0" and first["lost_frames"] == "1-{}".format(first["last_frame"])
	assert second["last_frame"] == "400" and second["lost"] == "0"
	assert [int(n) for n in run.FrameTimes()[0]] == list(range(int(second["first_frame"]), 401))
	assert "Camera0: 0.mp4 holds 0 of the {} frames given to its ffmpeg.".format(first["last_frame"]) in \
		capsys.readouterr().out
	assert post.StepJoin(str(tmp_path), {}, type("Log", (), {"Say": lambda self, t: None})())[0] == "done"
	assert len(Levels(os.path.join(run.Folder(), "0.joined.mp4"))) == 400 - int(first["last_frame"])


def test_a_frame_cut_in_half_is_not_counted_as_held(tmp_path):
	# A killed ffmpeg's file cut in the middle of a frame (it writes a fragment 32 KB at a time): the packet ffmpeg
	# flags corrupt is a frame no decoder gives, so it is lost, not held. Counted as held, its row was kept in
	# frametimes.npy, and every row after it was one frame off the joined video
	n = 120
	whole = str(tmp_path / "whole.mp4")
	frames = np.stack([Frame(i) for i in range(n)])
	h, w = frames.shape[1:]
	ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
	subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "{}x{}".format(w, h),
		"-r", "30", "-i", "-", "-c:v", "libx264", "-bf", "3", "-g", "10", "-crf", "12", "-pix_fmt", "yuv420p",
		"-movflags", "+frag_keyframe+empty_moov+delay_moov+default_base_moof", "-frag_duration", "300000", whole],
		input=frames.tobytes(), check=True)
	with open(whole, "rb") as f:
		data = f.read()
	cam_params = {"cameraName": "Camera0", "frameRate": 30, "videoFolder": str(tmp_path), "videoFilename": "0.mp4"}
	wrong, counted = [], 0
	for k in range(30, 96, 3):
		path = str(tmp_path / "cut{}.mp4".format(k))
		with open(path, "wb") as f:
			f.write(data[:len(data) * k // 100])
		parts = writer.Parts(cam_params, unicam.Recording())
		part = parts.Add(1, os.path.basename(path), path)
		for i in range(1, n + 1):
			part.frames.Add(i)
		part.sent, part.ended = n, "ffmpeg stopped"
		parts.Count(part, wait=True) # as WriteFrames does for the ffmpeg that stopped
		if part.held is None:
			continue # not readable at this cut: taken as uncounted
		counted += 1
		lost = set(part.Lost())
		kept = [i for i in range(n) if i not in lost]
		out = subprocess.run([ffmpeg, "-v", "quiet", "-i", path, "-fps_mode", "passthrough", "-f", "rawvideo",
			"-pix_fmt", "gray", "-"], capture_output=True).stdout
		got = sorted(Index(f) for f in np.frombuffer(out, np.uint8).reshape(-1, h, w))
		if kept != got:
			wrong.append((k, len(kept), len(got), sorted(set(kept) - set(got))))
	assert counted
	assert not wrong, "frames counted as held that no decoder gives (cut %, counted, decoded, which): {}".format(wrong)
