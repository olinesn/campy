"""campy/segments.py: a camera's video in several files after an ffmpeg restart, and which frames each file holds."""

import io

import numpy as np
import pytest

from campy import segments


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
