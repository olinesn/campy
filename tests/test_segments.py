"""campy/segments.py: a camera's video in several files after an ffmpeg restart, and which frames each file holds."""

import io
import os
import subprocess
import time

import numpy as np
import pytest

from campy import configurator, segments, writer


def test_part_names():
	assert segments.PartName("0.mp4", 1) == "0.mp4"
	assert segments.PartName("0.mp4", 2) == "0.part2.mp4"
	assert segments.Part("0.part2.mp4") == 2 and segments.Part("0.mp4") is None


def test_frame_ranges_round_trip():
	numbers = [1, 2, 3, 7, 9, 10, 12, 13]
	assert segments.Ranges(numbers) == "1-3;7;9-10;12-13"
	assert segments.ParseRanges(segments.Ranges(numbers)) == numbers


def test_written_rows_read_back_with_zeros(tmp_path):
	# A file that holds no frame, or lost none: 0, not "not counted"
	rows = [dict(file="0.mp4", first_frame=1, last_frame=10, frames=0, lost=0, lost_frames="", ended="ffmpeg stopped"),
		dict(file="0.part2.mp4", first_frame=11, last_frame=None, frames=None, lost=None, lost_frames="", ended="")]
	segments.Write(str(tmp_path), rows)
	back = segments.Read(str(tmp_path))
	assert back[0]["frames"] == 0 and back[0]["lost"] == 0
	assert back[1]["frames"] is None and back[1]["last_frame"] is None


def test_keep_rows_leaves_out_the_lost_frames():
	keep = segments.KeepRows(np.arange(1, 11), {3, 4, 9})
	assert list(np.flatnonzero(~keep) + 1) == [3, 4, 9]
	assert segments.KeepRows(np.arange(1, 11), set()).all()


def test_one_file_listed_needs_no_join(tmp_path):
	segments.Write(str(tmp_path), [dict(file="0.mp4", first_frame=1, last_frame=10, frames=10, lost=0)])
	assert segments.VideoFor(str(tmp_path), "0.mp4") == "0.mp4"


def test_a_metadata_csv_csv_cannot_read_is_not_closed(tmp_path):
	# A field longer than csv's limit (a metadata.csv cut and rewritten badly): not closed, rather than an error
	(tmp_path / "metadata.csv").write_text("videoFilename,0.mp4\nnote," + "x" * 200000 + "\n")
	assert segments.Closed(str(tmp_path)) is False


def two_files(folder, last_frames=None):
	# A restart after frame 10: 0.mp4 counted (frames 1-10), 0.part2.mp4 from frame 11, open or counted
	segments.Write(str(folder), [
		dict(file="0.mp4", first_frame=1, last_frame=10, frames=10, lost=0, lost_frames="", ended="ffmpeg stopped"),
		dict(file="0.part2.mp4", first_frame=11, last_frame=20 if last_frames else None, frames=last_frames, lost=0,
			lost_frames="", ended="recording ended" if last_frames else "")])
	for name in ("0.mp4", "0.part2.mp4"):
		(folder / name).write_bytes(b"video")


def test_held_rows_keep_each_files_first_and_last_frame(tmp_path, monkeypatch):
	two_files(tmp_path)
	monkeypatch.setattr(segments, "CountFrames", lambda path, rate, given, **k: bytearray(b"\x01" * given))
	held = segments.HeldRows(str(tmp_path), np.arange(1, 21))
	assert held.keep.all() and held.files == [("0.mp4", 10), ("0.part2.mp4", 10)]


def test_the_last_file_s_frames_when_segments_csv_was_written_before_it_had_one(tmp_path, monkeypatch):
	# campy killed after a restart, before it wrote segments.csv again: the last file's first_frame is empty. Its frames are
	# those after the last one given to the files before it, not all of them. 0.part2.mp4's ffmpeg was given no frame
	segments.Write(str(tmp_path), [
		dict(file="0.mp4", first_frame=1, last_frame=10, frames=7, lost=3, lost_frames="8-10", ended="ffmpeg stopped"),
		dict(file="0.part2.mp4", frames=0, lost=0, lost_frames="", ended="ffmpeg stopped"),
		dict(file="0.part3.mp4")])
	for name in ("0.mp4", "0.part2.mp4", "0.part3.mp4"):
		(tmp_path / name).write_bytes(b"video")
	given = []

	def count(path, rate, n, **k): # the last file holds all but the last 2 frames given to it
		given.append((os.path.basename(path), n))
		return bytearray(b"\x01" * (n - 2) + b"\x00" * 2)
	monkeypatch.setattr(segments, "CountFrames", count)
	held = segments.HeldRows(str(tmp_path), np.arange(1, 21))
	assert given == [("0.part3.mp4", 10)]
	assert list(np.flatnonzero(held.keep) + 1) == [1, 2, 3, 4, 5, 6, 7] + list(range(11, 19))
	assert held.files == [("0.mp4", 7), ("0.part2.mp4", 0), ("0.part3.mp4", 8)]


def test_the_last_file_is_read_even_when_segments_csv_counted_it(tmp_path, monkeypatch):
	# segments.csv's last row was filled in, but the recording wasn't closed: what its file holds is read from it
	two_files(tmp_path, last_frames=10)
	read = []

	def count(path, rate, given, **kwargs):
		read.append(path)
		return bytearray(b"\x01" * 5 + b"\x00" * (given - 5))
	monkeypatch.setattr(segments, "CountFrames", count)
	held = segments.HeldRows(str(tmp_path), np.arange(1, 21))
	assert [p.endswith("0.part2.mp4") for p in read] == [True]
	assert list(np.flatnonzero(held.keep) + 1) == list(range(1, 16)) and held.left_out == 5


class Listing:
	"""A stand-in for ffmpeg -f framecrc's run: its stdout lines, exit code 0."""

	def __init__(self, lines):
		self.stdout = io.BytesIO(b"".join(line + b"\n" for line in lines))

	def __call__(self, *args, **kwargs):
		return self

	def wait(self, timeout=None):
		return 0

	def poll(self):
		return 0


class Silent:
	"""A stand-in for an ffmpeg that hangs without a line, and that a kill doesn't end (stuck in Windows' file I/O)."""

	def __init__(self):
		self.read_end, self.write_end = os.pipe()
		self.stdout = os.fdopen(self.read_end, "rb")
		self.killed = 0

	def __call__(self, *args, **kwargs):
		return self

	def kill(self):
		self.killed += 1

	def poll(self):
		return None

	def wait(self, timeout=None):
		raise subprocess.TimeoutExpired("ffmpeg", timeout)


def test_count_frames_gives_up_on_an_ffmpeg_that_says_nothing(monkeypatch):
	# Its timeout holds with no line from ffmpeg: read in place, an ffmpeg that hung silent kept CountFrames (an
	# emulated camera opening) waiting for good, and a kill that doesn't end it isn't waited for either
	silent = Silent()
	monkeypatch.setattr(segments.subprocess, "Popen", silent)
	t0 = time.monotonic()
	try:
		with pytest.raises(segments.Uncounted, match="took over 0.5 s"):
			segments.CountFrames("0.mp4", 30, 4, ffmpeg="ffmpeg", timeout=0.5)
		assert 0.4 < time.monotonic() - t0 < 5 and silent.killed >= 1
	finally:
		os.close(silent.write_end) # its reader thread sees the end
		silent.stdout.close()


def packets(*pts):
	# 30 fps in a 1/15360 time base: frame k at pts 512 k
	return [b"#tb 0: 1/15360"] + [b"0,          0,  %8d,      512,     1000, 0x12345678, F=0x0" % p for p in pts]


def test_count_frames_from_packet_times(monkeypatch):
	monkeypatch.setattr(segments.subprocess, "Popen", Listing(packets(0, 1024, 512, 2048)))
	held = segments.CountFrames("0.mp4", 30, 6, ffmpeg="ffmpeg")
	assert list(held) == [1, 1, 1, 0, 1, 0] and segments.Missing(held) == [3, 5]


@pytest.mark.parametrize("pts, why", [
	((0, 512, 1024 + 200), "not a whole frame"), # 0.39 of a frame off
	((0, 512, 512), "two packets for frame 1"),
	((0, 512, 512 * 4), "outside the 4 frames given"),
])
def test_count_frames_refuses_packets_that_are_not_one_frame_each(monkeypatch, pts, why):
	monkeypatch.setattr(segments.subprocess, "Popen", Listing(packets(*pts)))
	with pytest.raises(segments.Uncounted, match=why):
		segments.CountFrames("0.mp4", 30, 4, ffmpeg="ffmpeg")


def test_count_frames_takes_a_millisecond_time_base(monkeypatch):
	# Matroska keeps times in whole ms: at 60 fps frame 1 is at 17 ms, 1.02 frames
	lines = [b"#tb 0: 1/1000"] + [b"0,          0,  %8d,       17,     1000, 0x12345678, F=0x0" % p
		for p in (0, 17, 33, 50, 67, 83)]
	monkeypatch.setattr(segments.subprocess, "Popen", Listing(lines))
	assert list(segments.CountFrames("0.mkv", 60, 6, ffmpeg="ffmpeg")) == [1] * 6
	# A packet more than a tick off a whole frame is still refused
	monkeypatch.setattr(segments.subprocess, "Popen", Listing(lines[:2] + [lines[2].replace(b"17,", b"25,", 1)]))
	with pytest.raises(segments.Uncounted, match="not a whole frame"):
		segments.CountFrames("0.mkv", 60, 6, ffmpeg="ffmpeg")


def test_count_frames_says_packets_without_timestamps_cannot_be_counted(monkeypatch):
	# AVI: framecrc gives each packet its place in the file, and no pts (AV_NOPTS_VALUE)
	lines = [b"#tb 0: 1/60"] + [b"0,  %8d, -9223372036854775808,        1,     1000, 0x12345678" % d for d in range(3)]
	monkeypatch.setattr(segments.subprocess, "Popen", Listing(lines))
	with pytest.raises(segments.Uncounted, match="no timestamps"):
		segments.CountFrames("0.avi", 60, 3, ffmpeg="ffmpeg")


def written(tmp_path, name, rate, frames):
	# A video written by campy's own OpenWriter, closed normally
	p = configurator.DefaultParams()
	p.update(cameraMake="fake", cameraName="Camera0", n_cam=0, videoFolder=str(tmp_path), videoFilename=name,
		frameRate=rate, recTimeInSec=1, frameWidth=16, frameHeight=16, pixelFormatInput="gray",
		pixelFormatOutput="yuv420p", gpuID=-1, ffmpegLogLevel="quiet")
	w, _, _ = writer.OpenWriter(p, None, new=True)
	for i in range(frames):
		w.send(np.full((16, 16), (i * 4) % 256, np.uint8))
	w.close()
	return os.path.join(str(tmp_path), "Camera0", name)


@pytest.mark.parametrize("name,rate", [("0.mkv", 60), ("0.mkv", 80), ("0.mkv", 100), ("0.mp4", 60), ("0.mp4", 100)])
def test_the_frames_of_a_whole_video_are_counted(tmp_path, name, rate):
	path = written(tmp_path, name, rate, 60)
	assert list(segments.CountFrames(path, rate, 60)) == [1] * 60


@pytest.mark.parametrize("name", ["0.mp4", "0.mkv"])
@pytest.mark.parametrize("rate,given_to_ffmpeg", [(33.3333, "33.33"), (33.3333, "33.3333"), (16.6667, "16.67"), (66.6667, "66.6667"),
	(59.94, "59.94"), (1000 / 30, "33.33")])
def test_every_frame_is_counted_at_a_rate_of_more_than_two_decimals(tmp_path, name, rate, given_to_ffmpeg):
	# imageio-ffmpeg 0.6.0 gives ffmpeg the config's frameRate to two decimals, 0.8.2 all of it. A whole file of the first
	# kind was refused from about its 100th frame on ("not a whole frame"), and its frames could not be counted
	path = str(tmp_path / name)
	subprocess.run([segments.FfmpegExe(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "16x16", "-r", given_to_ffmpeg,
		"-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", path], input=bytes(16 * 16 * 1200), check=True)
	assert segments.CountFrames(path, rate, 1200) == bytearray(b"\x01" * 1200)
	beyond = []
	assert segments.CountFrames(path, rate, 1000, beyond=beyond) == bytearray(b"\x01" * 1000) and sorted(beyond) == list(range(1000,
		1200))


def test_a_video_at_another_rate_is_still_refused(tmp_path):
	# Only the config's rate to two decimals is taken for it: a file 0.03% off it isn't this recording's as it was written
	path = written(tmp_path, "0.mp4", 33.32, 600)
	with pytest.raises(segments.Uncounted, match="is not a whole frame"):
		segments.CountFrames(path, 33.3333, 600)


def test_a_whole_avi_video_is_uncounted_and_says_why(tmp_path):
	path = written(tmp_path, "0.avi", 60, 60)
	with pytest.raises(segments.Uncounted, match="no timestamps") as e:
		segments.CountFrames(path, 60, 60)
	assert "-9223372036854775808" not in str(e.value)


def test_frame_runs():
	runs = segments.FrameRuns()
	for n in [5, 6, 7, 10, 11, 14]: # frames 8, 9, 12 and 13 dropped
		runs.Add(n)
	assert [runs.Number(p) for p in range(6)] == [5, 6, 7, 10, 11, 14] and runs.first == 5
	# An hour of frames with none dropped is one run
	hour = segments.FrameRuns()
	for n in range(1, 30 * 3600 + 1):
		hour.Add(n)
	assert len(hour.starts) == 1 and hour.Number(30 * 3600 - 1) == 30 * 3600
