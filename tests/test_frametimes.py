"""frametimes.npy and hosttimes.npy, written while the recording runs (campy/frametimes.py)."""

import csv
import os
import subprocess
import sys
import textwrap
import threading
import time
import types
from collections import deque

import numpy as np
import pytest
from scipy import io as sio

from campy import configurator, frametimes
from campy.cameras import unicam


def camera_times(n, drop=()):
	# What a camera gives: frame numbers with gaps where frames were dropped,
	# timestamps in seconds on its own clock, arrival times in ns
	numbers = [k for k in range(1, n + 1) if k not in drop]
	stamps = [1726543.210987654 + k * 0.0125 + 1e-7 * np.sin(k) for k in numbers]
	hosts = [123456789012345 + k * 12_500_000 + k % 7 for k in numbers]
	return numbers, stamps, hosts


def old_arrays(numbers, stamps, hosts):
	# How SaveMetadata made them before
	return np.array([numbers, [t - stamps[0] for t in stamps]]), np.array(hosts, dtype=np.int64)


def test_growing_npy_is_a_valid_file_after_every_append(tmp_path):
	one = frametimes.GrowingNpy(tmp_path / "one.npy", np.int64)
	two = frametimes.GrowingNpy(tmp_path / "two.npy", np.float64, rows=2)
	assert np.load(tmp_path / "one.npy").shape == (0,) and np.load(tmp_path / "two.npy").shape == (2, 0)
	expect_one, expect_two = [], []
	for batch in range(1, 5):
		values = list(range(10 * batch, 10 * batch + batch))
		one.Append(values)
		two.Append([(v, v / 3) for v in values])
		expect_one += values
		expect_two += [(v, v / 3) for v in values]
		assert np.array_equal(np.load(tmp_path / "one.npy"), expect_one)
		assert np.array_equal(np.load(tmp_path / "two.npy"), np.array(expect_two).T)
		# The header never changes size: the frames always start at byte 128
		assert os.path.getsize(tmp_path / "two.npy") == 128 + 16 * len(expect_two)
	one.Close()
	two.Close()


def test_same_arrays_as_before(tmp_path):
	numbers, stamps, hosts = camera_times(1000, drop=(17, 18, 400))
	times = frametimes.FrameTimes(str(tmp_path), 80)
	for n, t, h in zip(numbers, stamps, hosts):
		times.Add(n, t, h)
	times.Close()
	old_frames, old_hosts = old_arrays(numbers, stamps, hosts)
	frames, hosts_now = np.load(tmp_path / "frametimes.npy"), np.load(tmp_path / "hosttimes.npy")
	# The same values, bit for bit, in the same shape and type
	assert frames.shape == old_frames.shape and frames.dtype == old_frames.dtype
	assert np.array_equal(frames, old_frames) and np.array_equal(hosts_now, old_hosts) and hosts_now.dtype == np.int64
	assert times.count == len(numbers) and times.last == old_frames[1][-1]


def test_memory_holds_only_the_batch_not_yet_written(tmp_path):
	times = frametimes.FrameTimes(str(tmp_path), 80)
	numbers, stamps, hosts = camera_times(1000)
	for n, t, h in zip(numbers, stamps, hosts):
		times.Add(n, t, h)
		assert len(times.hosts) < 80 and len(times.frames) < 80
	times.Wait()
	assert np.load(tmp_path / "frametimes.npy").shape == (2, 960) # 12 batches of 80
	times.Close()


def test_a_process_that_dies_keeps_the_frames_it_wrote(tmp_path):
	# No Close, no Python cleanup: os._exit, as a crash would end it, once the
	# writer has written the batches handed to it
	script = textwrap.dedent("""
		import os, sys
		from campy import frametimes
		times = frametimes.FrameTimes(sys.argv[1], 10)
		for k in range(1, 36):
			times.Add(k, 100.0 + k / 80, 1000 + k)
		times.Wait()
		os._exit(3)
		""")
	done = subprocess.run([sys.executable, "-c", script, str(tmp_path)], capture_output=True, text=True, timeout=60)
	assert done.returncode == 3, done.stderr
	frames, hosts = np.load(tmp_path / "frametimes.npy"), np.load(tmp_path / "hosttimes.npy")
	assert frames.shape == (2, 30) and list(frames[0]) == list(range(1, 31)) # 3 batches of 10; 5 not yet written
	assert list(hosts) == list(range(1001, 1031))


def test_a_process_that_ends_without_closing_is_not_held_open(tmp_path):
	# The writer thread is a daemon: waiting for batches, it does not keep the
	# process from ending
	script = textwrap.dedent("""
		import sys
		from campy import frametimes
		times = frametimes.FrameTimes(sys.argv[1], 10)
		for k in range(1, 36):
			times.Add(k, 100.0 + k / 80, 1000 + k)
		times.Wait()
		""")
	done = subprocess.run([sys.executable, "-c", script, str(tmp_path)], capture_output=True, text=True, timeout=60)
	assert done.returncode == 0, done.stderr
	assert np.load(tmp_path / "frametimes.npy").shape == (2, 30)


class SlowDisk:
	"""
	GrowingNpy.Append held until go is set: a write the disk makes wait (ext4's
	journal, while ffmpeg writes the videos).
	"""
	def __init__(self, monkeypatch):
		self.go, self.waiting = threading.Event(), threading.Event()
		append = frametimes.GrowingNpy.Append
		def Append(npy, values):
			self.waiting.set()
			assert self.go.wait(30)
			append(npy, values)
		monkeypatch.setattr(frametimes.GrowingNpy, "Append", Append)


def test_a_slow_write_does_not_hold_up_add(tmp_path, monkeypatch):
	disk = SlowDisk(monkeypatch)
	numbers, stamps, hosts = camera_times(400)
	times = frametimes.FrameTimes(str(tmp_path), 80)
	start = time.monotonic()
	for n, t, h in zip(numbers, stamps, hosts):
		times.Add(n, t, h)
	assert disk.waiting.wait(30)
	# Five batches handed to the writer, which is stuck on the first: Add went on
	assert time.monotonic() - start < 5 and times.count == 400
	assert np.load(tmp_path / "frametimes.npy").shape == (2, 0)
	disk.go.set()
	times.Close()
	old_frames, old_hosts = old_arrays(numbers, stamps, hosts)
	assert np.array_equal(np.load(tmp_path / "frametimes.npy"), old_frames)
	assert np.array_equal(np.load(tmp_path / "hosttimes.npy"), old_hosts)


def test_close_waits_for_the_batches_still_queued_before_it_cuts(tmp_path, monkeypatch):
	disk = SlowDisk(monkeypatch)
	times = frametimes.FrameTimes(str(tmp_path), 10)
	for k in range(1, 36):
		times.Add(k, 100.0 + k / 80, 1000 + k)
	assert disk.waiting.wait(30)
	threading.Timer(0.3, disk.go.set).start()
	times.Close(keep=23)
	frames, hosts = np.load(tmp_path / "frametimes.npy"), np.load(tmp_path / "hosttimes.npy")
	assert list(frames[0]) == list(range(1, 24)) and list(hosts) == list(range(1001, 1024))


def test_two_threads_with_the_first_write_at_once_start_one_writer_thread(monkeypatch):
	# campy-rules and campy-box write the board's log from the thread that sends its commands and the one that
	# hears its answers. Two writer threads: Close stops one, and the other stays, or Close waits for it forever
	both = threading.Barrier(2)
	made = []

	class Thread(threading.Thread):
		# A writer thread is held as it is made until the other caller makes one too. With one made, as it should
		# be, nobody else comes, and it goes on after the wait: the test's result doesn't depend on its length
		def __init__(self, *args, **kwargs):
			super().__init__(*args, **kwargs)
			made.append(self)
			try:
				both.wait(1.0)
			except threading.BrokenBarrierError:
				pass

	writer = frametimes.Writer("test writer", "the test's log")
	written = []
	callers = [threading.Thread(target=writer.Do, args=(written.append, k), daemon=True) for k in range(2)]
	closer = threading.Thread(target=writer.Close, daemon=True)
	with monkeypatch.context() as m:
		m.setattr(frametimes.threading, "Thread", Thread)
		for caller in callers:
			caller.start()
		for caller in callers:
			caller.join(30)
	assert not any(caller.is_alive() for caller in callers)
	closer.start()
	closer.join(5)
	left = [thread for thread in made if thread.is_alive()]
	hung = closer.is_alive()
	for _ in left:
		writer.writes.put(None) # so that a failed test leaves no thread behind
	assert sorted(written) == [0, 1]
	assert (len(made), len(left), hung) == (1, 0, False) # writer threads started, left after Close; Close hung


class FlakyDisk:
	"""
	GrowingNpy.Append raising OSError for the writes `fails` says: fails(file
	name, the write's number for that file, from 1) is True for one that fails.
	"""
	def __init__(self, monkeypatch, fails, error=OSError(5, "Input/output error")):
		self.tries = {}
		append = frametimes.GrowingNpy.Append
		def Append(npy, values):
			name = os.path.basename(npy.path)
			self.tries[name] = self.tries.get(name, 0) + 1
			if fails(name, self.tries[name]):
				raise error
			append(npy, values)
		monkeypatch.setattr(frametimes.GrowingNpy, "Append", Append)
		monkeypatch.setattr(frametimes, "CLOSE_WAIT_S", 0.01)


def add(times, numbers, stamps, hosts):
	for n, t, h in zip(numbers, stamps, hosts):
		times.Add(n, t, h) # never raises: the camera goes on


def test_a_failed_write_goes_in_with_the_next(tmp_path, monkeypatch, capsys):
	# The 2nd batch's writes fail (a disk that dropped out for a moment, a
	# file an antivirus held): its frames wait, and the 3rd batch's write puts
	# them in first. The files come out whole, as if nothing had failed.
	FlakyDisk(monkeypatch, lambda name, n: n == 2)
	numbers, stamps, hosts = camera_times(400, drop=(17, 300))
	times = frametimes.FrameTimes(str(tmp_path), 80, name="Camera0")
	add(times, numbers, stamps, hosts)
	times.Close()
	old_frames, old_hosts = old_arrays(numbers, stamps, hosts)
	assert np.array_equal(np.load(tmp_path / "frametimes.npy"), old_frames)
	assert np.array_equal(np.load(tmp_path / "hosttimes.npy"), old_hosts)
	assert times.error is None and times.failedWrites == 1 and times.saved == (len(numbers),) * 2
	out = capsys.readouterr().out
	assert out.count("Camera0: could not write frametimes.npy ({}): [Errno 5] Input/output error. Its frame times wait "
		"in memory, and go in with the next write that works.\n".format(tmp_path)) == 1
	assert "Camera0: frame times written again, after 1 failed write: frametimes.npy and hosttimes.npy have every " \
		"frame so far.\n" in out


def test_a_failed_last_write_is_tried_again_as_it_closes(tmp_path, monkeypatch):
	# The last batch, and the first try again as it closes, fail; the second try works
	FlakyDisk(monkeypatch, lambda name, n: n in (5, 6))
	numbers, stamps, hosts = camera_times(330)
	times = frametimes.FrameTimes(str(tmp_path), 80)
	add(times, numbers, stamps, hosts) # 4 batches of 80; Close writes the last 10
	times.Close()
	old_frames, old_hosts = old_arrays(numbers, stamps, hosts)
	assert np.array_equal(np.load(tmp_path / "frametimes.npy"), old_frames)
	assert np.array_equal(np.load(tmp_path / "hosttimes.npy"), old_hosts)
	assert times.error is None and times.failedWrites == 2


def test_writes_that_keep_failing_are_the_error_close_gives(tmp_path, monkeypatch, capsys):
	# From the 3rd batch on, nothing goes in. Close tries again CLOSE_TRIES
	# times, then says what the files lack; they keep the frames they have,
	# the video's first, one for one. Said once while it records, not at
	# every batch.
	disk = FlakyDisk(monkeypatch, lambda name, n: n >= 3, OSError(28, "No space left on device"))
	numbers, stamps, hosts = camera_times(500)
	times = frametimes.FrameTimes(str(tmp_path), 80, name="Camera0")
	add(times, numbers, stamps, hosts)
	times.Close() # never raises
	frames, hosts_now = np.load(tmp_path / "frametimes.npy"), np.load(tmp_path / "hosttimes.npy")
	old_frames, old_hosts = old_arrays(numbers, stamps, hosts)
	assert np.array_equal(frames, old_frames[:, :160]) and np.array_equal(hosts_now, old_hosts[:160])
	assert times.saved == (160, 160) and times.count == 500
	failed = 5 + frametimes.CLOSE_TRIES # batches 3 to 7 (the 7th, of 20 frames, as it closed), then the tries again
	assert disk.tries == {"frametimes.npy": 2 + failed, "hosttimes.npy": 2 + failed}
	assert times.error == "could not write all its frame times: frametimes.npy and hosttimes.npy have 160 of the " \
		"video's 500 frames (frametimes.npy: [Errno 28] No space left on device, {} failed writes)".format(failed)
	assert capsys.readouterr().out.count("could not write") == 1


def test_a_file_that_keeps_failing_alone(tmp_path, monkeypatch):
	# Each file on its own: hosttimes.npy's writes go on while frametimes.npy's fail
	FlakyDisk(monkeypatch, lambda name, n: name == "frametimes.npy" and n >= 2)
	numbers, stamps, hosts = camera_times(200)
	times = frametimes.FrameTimes(str(tmp_path), 80)
	add(times, numbers, stamps, hosts)
	times.Close()
	assert times.saved == (80, 200) and len(np.load(tmp_path / "hosttimes.npy")) == 200
	assert times.error.startswith("could not write all its frame times: frametimes.npy has 80 of the video's 200 "
		"frames (frametimes.npy: [Errno 5] Input/output error")


def test_files_short_of_frames_are_cut_as_the_video_is(tmp_path, monkeypatch):
	# Frame times that never went in are the last ones: the frames the video
	# lacks besides (keep, drop: its ffmpeg stopped) are left out of what the
	# files have, as of whole files, so that their rows are still the
	# video's first frames, one for one
	FlakyDisk(monkeypatch, lambda name, n: n >= 3)
	times = frametimes.FrameTimes(str(tmp_path), 10)
	for k in range(1, 36):
		times.Add(k, k / 80, 1000 + k)
	times.Close(keep=30, drop=[4, 25, 25, 31]) # frames 5 and 26 lost in a stopped ffmpeg; 31-35 never in a video
	video = [k for k in range(1, 31) if k not in (5, 26)]
	assert times.count == len(video) == 28 and times.saved == (19, 19)
	assert list(np.load(tmp_path / "frametimes.npy")[0]) == video[:19]
	assert list(np.load(tmp_path / "hosttimes.npy")) == [1000 + k for k in video[:19]]
	assert "have 19 of the video's 28 frames" in times.error


def test_a_frame_lost_just_past_a_short_file_leaves_the_file_alone(tmp_path, monkeypatch):
	# The files have the first 20 frames (later writes failed), and the video lost frame 21: the first frame the
	# files don't have. There is nothing of it to leave out, so the files keep their 20 rows, less frame 5
	FlakyDisk(monkeypatch, lambda name, n: n >= 3)
	times = frametimes.FrameTimes(str(tmp_path), 10)
	for k in range(1, 36):
		times.Add(k, k / 80, 1000 + k)
	times.Close(keep=30, drop=[4, 20])
	video = [k for k in range(1, 31) if k not in (5, 21)]
	assert times.saved == (19, 19)
	assert list(np.load(tmp_path / "frametimes.npy")[0]) == video[:19]
	assert list(np.load(tmp_path / "hosttimes.npy")) == [1000 + k for k in video[:19]]


def test_truncate_never_claims_values_a_file_does_not_have(tmp_path):
	# Asked to keep more than it holds, a file keeps what it has: it isn't grown with zeros its header then counts
	npy = frametimes.GrowingNpy(tmp_path / "times.npy", np.int64)
	npy.Append([7, 8, 9])
	npy.Truncate(10)
	npy.Close()
	assert npy.count == 3 and list(np.load(tmp_path / "times.npy")) == [7, 8, 9]
	assert os.path.getsize(tmp_path / "times.npy") == 128 + 3 * 8


# A camera process killed (SIGKILL, a power cut) while FrameTimes.Close cuts
# its files to the video's frames: 1000 frames, numbered 0-999, each arriving
# at 1000 * n + 7 ns. The child kills itself at one file call, so the moment
# is exact. LOST: frames given to an ffmpeg that stopped, not in its file
LOST = list(range(300, 320))

KILLED_CLOSE = textwrap.dedent(r"""
	import os, signal, sys
	from campy import frametimes
	folder, which, at, keep, drop = sys.argv[1], int(sys.argv[2]), sys.argv[3], eval(sys.argv[4]), eval(sys.argv[5])
	times = frametimes.FrameTimes(folder, every=100, name="Camera0")
	for n in range(1000):
		times.Add(n, 0.01 * n, 1000 * n + 7)
	times.Wait()

	def Kill():
		os.kill(os.getpid(), signal.SIGKILL)

	class KillAt:
		# The file's own calls; the kill right after the call named (a "write": the header's), or at the first seek
		def __init__(self, real):
			self.real = real
		def __getattr__(self, name):
			call = getattr(self.real, name)
			def Called(*a):
				if (name, at) in (("seek", "seek"), ("truncate", "cut")):
					Kill()
				out = call(*a)
				if name == at:
					self.real.flush()
					Kill()
				return out
			return Called if name in ("seek", "write", "truncate") else call

	# "cut": as the file is cut, in place or moved into place; "after replace": once it is
	replace = os.replace
	def Replace(a, b):
		if at == "cut":
			Kill()
		replace(a, b)
		if at == "after replace":
			Kill()
	frametimes.os.replace = Replace
	times.files[which].file = KillAt(times.files[which].file)
	times.Close(keep=keep, drop=drop)
	""")


def close_killed(folder, which, at, keep=None, drop=()):
	done = subprocess.run([sys.executable, "-c", KILLED_CLOSE, str(folder), str(which), at, repr(keep), repr(list(drop))],
		capture_output=True, text=True, timeout=60)
	assert done.returncode == -9, done.stderr # signal.SIGKILL, which Windows lacks


@pytest.mark.skipif(sys.platform == "win32", reason="kills the child with SIGKILL, which Windows lacks")
@pytest.mark.parametrize("at", ["write", "truncate"])
def test_a_kill_as_close_cuts_frametimes_back_leaves_it_valid(tmp_path, at):
	# Its ffmpeg stopped, so the video has the first 600 frames. Killed after the
	# smaller header is written, or after the cut, frametimes.npy is a valid
	# .npy of the first 600 frames: the header goes first, and a file then
	# longer than its header says is read as the header says
	folder = tmp_path / "Camera0"
	close_killed(folder, 0, at, keep=600)
	assert list(np.load(folder / "frametimes.npy")[0]) == list(range(600))
	assert list(np.load(folder / "frametimes.npy", mmap_mode="r")[0]) == list(range(600))


def restarted(folder):
	# What a restarted camera cut short has beside its frame times: its settings, and segments.csv naming the lost
	from campy import segments
	with open(os.path.join(folder, "metadata.csv"), "w", newline="") as f:
		csv.writer(f, quoting=csv.QUOTE_ALL).writerows([("cameraName", "Camera0"), ("cameraMake", "emu"),
			("frameRate", 100), ("cameraTrigger", "None")])
	segments.Write(str(folder), [
		dict(file="0.mp4", first_frame=0, last_frame=499, frames=480, lost=20, lost_frames=segments.Ranges(LOST),
			ended="ffmpeg stopped"),
		dict(file="0.part2.mp4", first_frame=500, last_frame=None, frames=None, lost=None, lost_frames="", ended="")])


@pytest.mark.skipif(sys.platform == "win32", reason="kills the child with SIGKILL, which Windows lacks")
@pytest.mark.parametrize("keep", [None, 900])
@pytest.mark.parametrize("which, at", [(0, "cut"), (0, "after replace"), (1, "seek")])
def test_a_kill_as_close_leaves_out_lost_frames_keeps_one_row_per_frame_and_its_arrival_time(tmp_path, which, at,
		keep):
	# restartFfmpeg: the lost frames' rows are taken out as the recording
	# closes. Killed as frametimes.npy is cut, after (the two files then out
	# of step), or as hosttimes.npy's cut starts: frametimes.npy is
	# never left with rows twice (rewritten in place, it was), and campy-align
	# still gives every frame its own arrival time (it gave 680 of 980
	# another frame's)
	from campy import align, segments
	folder = tmp_path / "Camera0"
	close_killed(folder, which, at, keep=keep, drop=[n for n in LOST if keep is None or n < keep])
	restarted(folder)
	frames = np.load(folder / "frametimes.npy")[0].astype(int)
	frames = frames[segments.KeepRows(frames, segments.LostFrames(str(folder)))].tolist()
	# The video's frames, or (killed before frametimes.npy was cut) every frame the camera gave, as a recording cut
	# short has them: the readers then keep the frames its video holds (segments.HeldRows)
	video = [n for n in range(1000 if keep is None else keep) if n not in LOST]
	assert frames in (video, [n for n in range(1000) if n not in LOST])
	cam = align.LoadCamera(str(folder))
	assert cam["frame"].tolist() == frames
	assert cam["host_ns"].tolist() == [1000 * n + 7 for n in frames]


def test_frames_left_out_as_close_cuts_leave_no_file_beside(tmp_path):
	times = frametimes.FrameTimes(str(tmp_path), 10)
	for n in range(100):
		times.Add(n, n / 80, 1000 + n)
	times.Close(keep=90, drop=[5, 6, 50])
	assert sorted(os.listdir(tmp_path)) == ["frametimes.npy", "hosttimes.npy"]
	video = [n for n in range(90) if n not in (5, 6, 50)]
	assert list(np.load(tmp_path / "frametimes.npy")[0]) == video
	assert list(np.load(tmp_path / "hosttimes.npy")) == [1000 + n for n in video]


def test_arrival_times_are_matched_to_frames_whatever_was_cut_first():
	# segments.HostRows: hosttimes.npy longer than frametimes.npy, as a write of frametimes.npy that failed leaves
	# it mid-recording (lost frames' rows in both), or a kill between the two files' cut (in hosttimes.npy only)
	from campy import segments
	host = np.arange(100) * 10
	every = np.arange(100)
	assert segments.HostRows(every[:90], host, {5, 6}).tolist() == list(host[:90])
	cut = np.array([n for n in range(90) if n not in (5, 6)])
	assert segments.HostRows(cut, host, {5, 6, 95}).tolist() == [10 * n for n in cut]


def test_a_file_that_could_not_be_made_is_made_with_the_next_batch(tmp_path, monkeypatch):
	made = frametimes.GrowingNpy.__init__
	calls = []
	def Init(npy, path, *a, **k):
		calls.append(path)
		if len(calls) == 1:
			raise PermissionError(13, "Permission denied")
		made(npy, path, *a, **k)
	monkeypatch.setattr(frametimes.GrowingNpy, "__init__", Init)
	numbers, stamps, hosts = camera_times(100)
	times = frametimes.FrameTimes(str(tmp_path), 40)
	add(times, numbers, stamps, hosts)
	times.Close()
	old_frames, old_hosts = old_arrays(numbers, stamps, hosts)
	assert np.array_equal(np.load(tmp_path / "frametimes.npy"), old_frames)
	assert np.array_equal(np.load(tmp_path / "hosttimes.npy"), old_hosts)
	assert times.error is None and times.failedWrites == 1


class CutFile:
	"""
	A GrowingNpy's file, whose next write puts in only its first `part` bytes
	and raises (a disk that dropped out part-way), or whose next flush raises
	with the bytes still held in the file object's buffer.
	"""
	def __init__(self, file, part=None, flush=False):
		self.file, self.part, self.flush_fails = file, part, flush

	def write(self, data):
		if self.part is not None:
			self.file.write(data[:self.part])
			self.file.flush()
			self.part = None
			raise OSError(5, "Input/output error")
		return self.file.write(data)

	def flush(self):
		if self.flush_fails:
			self.flush_fails = False
			raise OSError(5, "Input/output error")
		self.file.flush()

	def __getattr__(self, name):
		return getattr(self.file, name)


@pytest.mark.parametrize("cut", [dict(part=13), dict(part=200), dict(flush=True)])
def test_a_write_cut_part_way_is_mended_before_the_next(tmp_path, cut):
	# What the failed write left in the file, or in its file object, is left
	# out: the same values written again come out once, after the ones before
	two = frametimes.GrowingNpy(str(tmp_path / "two.npy"), np.float64, rows=2)
	two.Append([(1, 0.1), (2, 0.2)])
	two.file = CutFile(two.file, **cut)
	with pytest.raises(OSError):
		two.Append([(3, 0.3), (4, 0.4), (5, 0.5), (6, 0.6), (7, 0.7), (8, 0.8), (9, 0.9), (10, 1.0)])
	assert two.count == 2 and two.broken
	two.Append([(3, 0.3), (4, 0.4), (5, 0.5), (6, 0.6), (7, 0.7), (8, 0.8), (9, 0.9), (10, 1.0)])
	two.Append([(11, 1.1)])
	two.Close()
	frames = np.load(tmp_path / "two.npy")
	assert list(frames[0]) == list(range(1, 12)) and np.allclose(frames[1], np.arange(1, 12) / 10)
	assert os.path.getsize(tmp_path / "two.npy") == frametimes.HEADER_BYTES + 11 * 16


# ------------------------------------------------------------------ a disk that comes back without its last writes

def dropped_out(folder, back=None, last=70):
	"""
	FrameTimes' files in folder for frames 1 to last, in batches of 10. With back, their disk drops out after frame 50 (the
	open files take no more writes) and is there again before the next write, each file on it as back(its name, its bytes
	after frame 30, its bytes after frame 50) gives them: what the disk had taken, and what was only cached. Found by a
	red-team pass of 27 December 2026: the rows it had lost came out as zeros, as "every frame so far". Returns the FrameTimes.
	"""
	folder.mkdir(exist_ok=True)
	paths = [folder / name for name in ("frametimes.npy", "hosttimes.npy")]
	times = frametimes.FrameTimes(str(folder), 10, name="Camera0")

	def Frames(first, last):
		for n in range(first, last + 1):
			times.Add(n, 7.5 + n / 10, 10 ** 9 + n)
		times.Wait()

	Frames(1, 30)
	at30 = [p.read_bytes() for p in paths]
	Frames(31, 50)
	at50 = [p.read_bytes() for p in paths]
	if back is not None:
		for f in times.files:
			dead = os.open(os.devnull, os.O_RDONLY)
			os.dup2(dead, f.file.fileno())
			os.close(dead)
		for p, a, b in zip(paths, at30, at50):
			p.write_bytes(back(p.name, a, b))
	Frames(51, last)
	times.Close()
	return times


def zeros_from(data, row, name):
	# As long as it was, what the disk never got being zeros: from the row numbered row on (1 = the first)
	at = frametimes.HEADER_BYTES + (row - 1) * (16 if name == "frametimes.npy" else 8)
	return data[:at] + bytes(len(data) - at)


WRITTEN_AGAIN = "Camera0: frame times written again, after 1 failed write: frametimes.npy and hosttimes.npy have every " \
	"frame so far{}.\n"


@pytest.mark.parametrize("back, restored", [
	(lambda name, at30, at50: at30, 20),
	(lambda name, at30, at50: at50[:-3], 1),
	(lambda name, at30, at50: zeros_from(at50, 31, name), 20),
	(lambda name, at30, at50: b"", 50),
	(lambda name, at30, at50: at50 if name == "hosttimes.npy" else at30, 20),
	(lambda name, at30, at50: at50, 0)],
	ids=["shorter", "cut in a row", "zeros for the last", "empty", "one file of the two", "whole"])
def test_a_disk_back_without_its_last_writes_gets_them_again(tmp_path, monkeypatch, capsys, back, restored):
	# Byte for byte the files of a recording whose disk never went, so nothing that reads them can tell the two apart
	monkeypatch.setattr(frametimes, "CLOSE_WAIT_S", 0)
	dropped_out(tmp_path / "never")
	assert capsys.readouterr().out == ""
	times = dropped_out(tmp_path / "back", back)
	assert times.error is None and times.saved == (70, 70) and times.failedWrites == 1
	for name in ("frametimes.npy", "hosttimes.npy"):
		assert (tmp_path / "back" / name).read_bytes() == (tmp_path / "never" / name).read_bytes(), name
	assert capsys.readouterr().out.endswith(WRITTEN_AGAIN.format(
		" (the disk came back without the last {}: put back from memory)".format(restored) if restored else ""))


@pytest.mark.parametrize("back", [lambda name, at30, at50: at30, lambda name, at30, at50: zeros_from(at50, 31, name)],
	ids=["shorter", "zeros for the last"])
@pytest.mark.parametrize("one", [False, True], ids=["both files", "frametimes.npy"])
def test_rows_lost_from_before_those_in_memory_end_the_file_and_fail_the_recording(tmp_path, monkeypatch, capsys, back, one):
	# Rows 31 to 50 went, and only the last 10 were kept: the file has the video's first 30 frames, one for one, and not the
	# later ones in the lost ones' place
	monkeypatch.setattr(frametimes, "CLOSE_WAIT_S", 0)
	monkeypatch.setattr(frametimes, "KEEP_ROWS", 10)
	times = dropped_out(tmp_path / "rec", lambda name, at30, at50: at50 if one and name == "hosttimes.npy" else
		back(name, at30, at50))
	frames, hosts = np.load(tmp_path / "rec" / "frametimes.npy"), np.load(tmp_path / "rec" / "hosttimes.npy")
	assert list(frames[0]) == list(range(1, 31)) and np.allclose(frames[1], np.arange(30) / 10)
	assert list(hosts) == [10 ** 9 + n for n in range(1, 71 if one else 31)]
	why = "its disk came back without rows 31 to 50, and only the last 10 were still in memory"
	assert times.error == "could not write all its frame times: {} 30 of the video's 70 frames (frametimes.npy: {}, 1 " \
		"failed write)".format("frametimes.npy has" if one else "frametimes.npy and hosttimes.npy have", why)
	out = capsys.readouterr().out
	assert "Camera0: frametimes.npy ({}) lost frame times: {}. It keeps the first 30 frames' rows, and takes no more.\n" \
		.format(tmp_path / "rec", why) in out
	assert out.count("lost frame times") == (1 if one else 2) # said once, not at every batch
	assert ("hosttimes.npy has every frame so far.\n" in out) == one and "frametimes.npy has every frame so far" not in out


def test_a_disk_that_goes_again_as_the_lost_rows_are_put_back_gets_them_the_next_time(tmp_path, monkeypatch):
	two = frametimes.GrowingNpy(str(tmp_path / "two.npy"), np.float64, rows=2, keep=100)
	two.Append([(n, n / 10) for n in range(1, 11)])
	two.Append([(n, n / 10) for n in range(11, 21)])
	two.file.close()
	two.broken = True
	with open(tmp_path / "two.npy", "r+b") as f:
		f.truncate(frametimes.HEADER_BYTES + 12 * 16)
	opened = []
	def Open(path, mode):
		opened.append(open(path, mode))
		return CutFile(opened[-1], part=40) if len(opened) == 1 else opened[-1]
	monkeypatch.setattr(frametimes, "open", Open, raising=False)
	with pytest.raises(OSError):
		two.Append([(21, 2.1)])
	assert two.count == 20 and two.broken and two.restored == 0
	two.Append([(21, 2.1)])
	two.Close()
	assert two.restored == 6 # the first try had put 2.5 of the 8 back
	frames = np.load(tmp_path / "two.npy")
	assert list(frames[0]) == list(range(1, 22)) and np.allclose(frames[1], np.arange(1, 22) / 10)


def test_a_file_that_keeps_nothing_in_memory_is_never_lengthened_with_zeros(tmp_path):
	# campy-live's and campy-rules' logs: no value in them that campy didn't write
	one = frametimes.GrowingNpy(str(tmp_path / "one.npy"), np.int64)
	one.Append([7, 8, 9])
	one.file.close()
	one.broken = True
	os.truncate(tmp_path / "one.npy", frametimes.HEADER_BYTES + 8)
	for _ in range(2):
		with pytest.raises(frametimes.RowsLost, match="without rows 2 to 3"):
			one.Append([10])
	one.Close()
	assert list(np.load(tmp_path / "one.npy")) == [7]


def test_the_rows_kept_in_memory_do_not_grow_with_the_recording(tmp_path, monkeypatch):
	monkeypatch.setattr(frametimes, "KEEP_ROWS", 100)
	times = frametimes.FrameTimes(str(tmp_path), 30)
	for n in range(1, 2001):
		times.Add(n, n / 10, 10 ** 9 + n)
	times.Wait()
	for f in times.files:
		kept = np.concatenate(f.kept)
		assert f.keptCount == len(kept) and 100 <= len(kept) < 130
	assert list(np.concatenate(times.files[1].kept)) == [10 ** 9 + n for n in range(1980 - len(kept) + 1, 1981)]
	times.Close()


class Hold:
	"""
	Holds the camera thread as it grabs frame `at` + 1, until go is set: what
	is on disk then is what a recording killed there (kill -9, a crash)
	leaves. (An exception no longer stands in for that: GrabFrames closes the
	camera and saves metadata whatever it raises.)
	"""
	def __init__(self, at):
		self.at, self.reached, self.go = at, threading.Event(), threading.Event()


def written(path, count):
	# The file, once it holds count frames (the writer thread writes them while
	# the camera goes on; until its first batch, the file is there but empty)
	deadline = time.monotonic() + 30
	while time.monotonic() < deadline:
		try:
			if np.load(path).shape[-1] >= count:
				break
		except (OSError, EOFError, ValueError):
			pass
		time.sleep(0.01)
	return np.load(path)


def fake_camera_module(hold=None):
	def OpenCamera(cam_params):
		cam_params["cameraModel"] = "fake"
		cam_params["cameraSerialNo"] = "0"
		return object(), cam_params

	def GrabFrame(camera, n):
		if hold is not None and n == hold.at:
			hold.reached.set()
			hold.go.wait(30)
		return n

	return types.SimpleNamespace(
		OpenCamera=OpenCamera,
		StartGrabbing=lambda camera: True,
		GrabFrame=GrabFrame,
		GetImageArray=lambda grab: np.full((4, 4), grab % 256, dtype=np.uint8),
		GetTimeStamp=lambda grab: 5000.0 + grab * 0.01,
		ReleaseFrame=lambda grab: None,
		CloseCamera=lambda cam_params, camera: None,
		)


def record(tmp_path, monkeypatch, hold=None):
	monkeypatch.setattr(unicam, "ImportCam", lambda make, params=None: fake_camera_module(hold))
	p = configurator.DefaultParams()
	p.update(cameraMake="fake", cameraName="Camera0", videoFolder=str(tmp_path), frameRate=100,
		recTimeInSec=3, chunkLengthInSec=1, displayFrameRate=0, writeQueueMaxSec="None")
	unicam.GrabFrames(p, deque(), deque([], 1), deque([], 1))
	folder = tmp_path / "Camera0"
	with open(folder / "metadata.csv") as f:
		meta = dict(csv.reader(f))
	return folder, meta


def test_a_recording_cut_short_keeps_its_settings_and_frames(tmp_path, monkeypatch):
	hold = Hold(250)
	thread = threading.Thread(target=record, args=(tmp_path, monkeypatch, hold), daemon=True)
	thread.start()
	try:
		assert hold.reached.wait(30)
		folder = tmp_path / "Camera0"
		with open(folder / "metadata.csv") as f:
			meta = dict(csv.reader(f))
		# The settings, from when the camera started grabbing; no totals, which only a closed recording has
		assert meta["cameraName"] == "Camera0" and meta["cameraModel"] == "fake" and meta["frameRate"] == "100"
		assert "totalFrames" not in meta
		# Every frame up to the last batch (one a second at 100 fps): 200 of the 250,
		# once the writer thread has written the second batch
		frames = written(folder / "frametimes.npy", 200)
		assert list(frames[0]) == list(range(1, 201))
		assert np.allclose(frames[1], np.arange(200) * 0.01)
		# hosttimes.npy too, waited for: the writer thread writes it just after frametimes.npy, and a busy CI runner
		# (Python 3.9, 4 workers) now and then read it between the two, with only the first batch's 100
		assert len(written(folder / "hosttimes.npy", 200)) == 200
		assert not (folder / "frametimes.mat").exists() # written when the recording closes
	finally:
		hold.go.set()
		thread.join(30)


def test_a_closed_recording_has_every_file(tmp_path, monkeypatch):
	folder, meta = record(tmp_path, monkeypatch)
	frames = np.load(folder / "frametimes.npy")
	assert list(frames[0]) == list(range(1, 301))
	assert meta["totalFrames"] == "300" and meta["framesWritten"] == "300" and meta["framesDropped"] == "0"
	assert float(meta["totalTime"]) == frames[1][-1]
	mat = sio.loadmat(folder / "frametimes.mat")
	assert np.issubdtype(mat["frameNumber"].dtype, np.integer) # integers, as before
	assert mat["frameNumber"].shape == mat["timeStamp"].shape == (1, 300)
	assert np.array_equal(mat["frameNumber"][0], frames[0]) and np.array_equal(mat["timeStamp"][0], frames[1])


def test_trigger_gaps_counts_pulses_without_a_frame():
	gaps = frametimes.TriggerGaps()
	period = 1 / 30 * (1 + 50e-6) # the camera's clock, a little off the trigger's
	t = [k * period for k in range(1, 401) if k not in (5, 200, 201, 202) and not 300 <= k < 368]
	new, frames = [], []
	for n, x in enumerate(t, start=1):
		new.append(gaps.Add(x, n))
		frames.append(gaps.frame)
	# A gap before the period was known (pulse 5) is counted once it is, with the frame just after it: frame 5
	assert gaps.period == pytest.approx(period)
	assert new[30] == 1 and frames[30] == 5 and sum(new[:30]) == 0
	assert sum(new) == gaps.missed == 1 + 3 + 68
	assert new[t.index(203 * period)] == 3 and new[t.index(368 * period)] == 68
	assert frames[-1] == t.index(368 * period) + 1


def test_trigger_gaps_learns_a_trigger_at_another_rate():
	# frameRate 60 in the config, the trigger at 30: the camera's own period, so no gap at every step
	gaps = frametimes.TriggerGaps()
	for k in range(100):
		assert gaps.Add(k / 30, k + 1) == 0
	assert gaps.Add(102 / 30, 101) == 2 and gaps.missed == 2 and gaps.frame == 101


def test_trigger_gaps_learns_the_period_past_a_stray_short_step():
	# One glitch on the trigger line while the period is learned gives a step of a fraction of a period: the period
	# is the steps' median, not their shortest, so the frames after it are no gaps
	gaps = frametimes.TriggerGaps()
	t = [k / 30 for k in range(1, 11)] + [10.3 / 30] + [k / 30 for k in range(11, 101)]
	assert [gaps.Add(s, n) for n, s in enumerate(t, 1)] == [0] * len(t)
	assert gaps.period == pytest.approx(1 / 30) and gaps.missed == 0


def test_trigger_gaps_counts_every_pulse_of_a_long_gap_before_the_period_is_known():
	# Pulses 6, 7 and 8 without a frame, while the period is still being learned: all 3 are counted once it is
	gaps = frametimes.TriggerGaps()
	t = [k / 30 for k in range(1, 61) if k not in (6, 7, 8)]
	new = [gaps.Add(s, n) for n, s in enumerate(t, 1)]
	assert sum(new) == gaps.missed == 3 and gaps.frame == 6


def test_trigger_gaps_waits_for_timestamps_that_move():
	# A camera whose timestamps don't advance (all 0: a camera with its timestamps off) gives no period to learn,
	# and no gaps: it never divides by a period of 0
	gaps = frametimes.TriggerGaps()
	assert [gaps.Add(0.0, n) for n in range(1, 101)] == [0] * 100
	assert gaps.period is None and gaps.missed == 0


def test_the_step_over_a_camera_unplugged_is_no_missed_pulses():
	# cameraReconnect: the camera's timestamps step over the time it was gone; that step is not counted as trigger
	# pulses without a frame (the recording watch says the time it was gone apart), and counting goes on after it
	gaps = frametimes.TriggerGaps()
	t = [n / 30 for n in range(1, 61)]
	for n, s in enumerate(t, 1):
		gaps.Add(s, n)
	gaps.Restart()
	assert gaps.Add(130 / 30, 130) == 0 # back at frame 130: 69 numbers skipped, not counted
	assert gaps.Add(131 / 30, 131) == 0
	assert gaps.Add(134 / 30, 134) == 2 and gaps.missed == 2 # and pulses missed after it still are


def test_frames_that_came_on_time_count_only_in_a_row():
	# A camera that is back: its process reads its frames as they come once BACK_AGREE in a row came as soon as the soonest. Two
	# read at once in each of several hold-ups are as late as each other, not on time
	period = 1 / 60
	resume, n = unicam.Resume(60, None, None, period, 0.0), unicam.BACK_AGREE
	late = lambda *frames: [int(x * period * 1e9) for x in frames]
	assert resume.Agree(late(5, 4, 3, *[0] * n)) and not resume.Agree(late(*[0, 2] * (n + 1)))
	assert resume.Agree([]) and resume.Agree(late(0)) # nothing says, or no more came


def test_a_camera_back_is_numbered_as_the_other_cameras():
	# unicam.FrameNumberBack: by the other cameras' newest frames within a second (the median), else its own last
	period = 1 / 30
	ns = lambda s: int(s * 1e9)
	at = 10.0 # its first frame back came then
	# The others' newest frames: their frame 300 at 10.0 s (the same pulse), and one a frame behind (299 at 9.967 s)
	assert unicam.FrameNumberBack(ns(at + 0.002), period, [(300, ns(at)), (299, ns(at - period)), (300, ns(at))],
		60, ns(2.0)) == (300, True)
	# The others' frame of this pulse not in yet: theirs before it, a period earlier
	assert unicam.FrameNumberBack(ns(at), period, [(299, ns(at - period - 0.001))], 60, ns(2.0)) == (300, True)
	# No other camera within a second (one camera, or all paused): by its own last frame (frame 60 at 2.0 s)
	assert unicam.FrameNumberBack(ns(at), period, [(100, ns(5.0))], 60, ns(2.0)) == (300, False)
	assert unicam.FrameNumberBack(ns(at), period, [], 60, ns(2.0)) == (300, False)
	# Never at or below its last frame
	assert unicam.FrameNumberBack(ns(at), period, [(10, ns(at))], 60, ns(2.0)) == (61, True)
	# The offset carries its timestamps on from its last frame's: its clock started again at 0
	resume = unicam.Resume(60, ns(2.0), 2.0, period, 0.0)
	assert abs(resume.Offset(300, 0.25) - (2.0 + 240 * period - 0.25)) < 1e-12


def test_a_camera_back_asks_the_others_again_when_their_counters_were_changing(monkeypatch):
	# status.Camera.Others leaves out a camera whose counters changed between its two reads; on a busy computer that
	# can be every other camera at once (seen on GitHub's runner, 2026-11-12: numbered by its own last frame instead).
	# Resume.Number asks again, rather than taking an empty answer for no other camera
	period = 1 / 30
	answers = iter([[], [], [(300, int(10.0 * 1e9))]])
	resume = unicam.Resume(60, int(2.0 * 1e9), 2.0, period, 0.0)
	assert resume.Number(int(10.001 * 1e9), lambda: next(answers)) == (300, True)
	# None grabbing at all: given up after MATCH_WAIT_S, by its own last frame
	monkeypatch.setattr(unicam, "MATCH_WAIT_S", 0.02)
	assert resume.Number(int(10.0 * 1e9), lambda: []) == (300, False)


def test_a_camera_back_numbered_by_its_own_time_says_why(monkeypatch):
	# Numbered by its own last frame's time for one of two reasons, and its message says which: no other camera could
	# be read, or their newest frames were too far from its own. (Both said "as no other camera had a frame then", so
	# a CI failure's log could not tell which, 14 December 2026)
	monkeypatch.setattr(unicam, "MATCH_WAIT_S", 0.02)
	resume = unicam.Resume(60, int(2.0 * 1e9), 2.0, 1 / 30, 0.0)
	assert resume.Number(int(10.001 * 1e9), lambda: [(300, int(10.0 * 1e9))]) == (300, True)
	assert resume.why is None
	assert resume.Number(int(10.0 * 1e9), lambda: []) == (300, False)
	assert resume.why == ("as no other camera's newest frame could be read then (none grabbing, or each storing a "
		"frame every time)")
	assert resume.Number(int(10.0 * 1e9), lambda: [(300, int(7.5 * 1e9)), (290, int(12.6 * 1e9))]) == (300, False)
	assert resume.why == "as the other cameras' newest frames were 2.5 s from its own (more than 1 s)"


def test_a_frames_pulse_time_leaves_out_the_delays_that_come_and_go():
	# unicam.PulseClock: a frame's host time less the delay it had over the earliest arrival of the last window or
	# two, by the camera's timestamps. Frames 2 ms after their pulse, then a stretch backed up by 1.5 periods (a busy
	# writer): each still gets its own pulse's time, 2 ms after it, never a time after it reached campy
	period = 1 / 30
	clock = unicam.PulseClock(window_s=5.0)
	t0 = 10**15 # the pulses' host clock (ns); the camera's own clock starts at 1000 s
	pulse = lambda k: t0 + int(round(k * period * 1e9))
	for k in range(200):
		late = 0.050 if k >= 150 else 0.0
		host = pulse(k) + 2_000_000 + int(late * 1e9)
		got = clock.Add(host, 1000.0 + k * period)
		assert got <= host
		assert abs(got - (pulse(k) + 2_000_000)) < 2000, (k, got - pulse(k))
	# A camera whose clock started again (Restart): its old timestamps' delay is not kept
	clock.Restart()
	assert clock.Add(pulse(300) + 2_000_000, 0.5) == pulse(300) + 2_000_000
	# The earliest of the last one to two windows only: after a stop of a window or more, the old delay is gone
	clock = unicam.PulseClock(window_s=1.0)
	clock.Add(pulse(0), 1000.0)
	assert clock.Add(pulse(90) + 7_000_000, 1000.0 + 90 * period) == pulse(90) + 7_000_000


def test_a_camera_back_is_numbered_as_the_others_whose_frames_are_backed_up():
	# The other cameras' frames reach campy 1.5 periods late (frames backed up before them), while the camera plugged
	# back in has none: by their newest frames' host times, its first frame was numbered 2 pulses early, and a real
	# camera's frames stay that far off for the rest of the recording. By their pulses' times (PulseClock, what
	# status.Camera.Others reads), it is the same pulse's number
	from campy import status
	period = 1 / 30
	t0 = 10**15
	pulse = lambda k: t0 + int(round(k * period * 1e9))
	rows = [0] * (2 * status.WIDTH)
	other, back = status.Camera(rows, 0), status.Camera(rows, 1)
	other.State(status.GRABBING)
	clock = unicam.PulseClock()
	newest = 300 # camera 0's frame number k + 1 is pulse k's; 300 is the newest in when camera 1's of pulse 301 comes
	for k in range(newest):
		late = 0.050 if k >= 250 else 0.0
		other.Frame(k + 1, 0, clock.Add(pulse(k) + 2_000_000 + int(late * 1e9), 5000.0 + k * period))
	found = back.Others()
	assert [n for n, _ in found] == [newest]
	assert unicam.FrameNumberBack(pulse(301) + 2_000_000, period, found, 100, pulse(99)) == (302, True)


def test_a_camera_back_is_numbered_as_the_others_when_its_process_is_held_up(monkeypatch):
	# A loaded computer holds the camera process up whenever it gives up the CPU, for longer than a frame period: the
	# other camera's next frame comes in meanwhile, every time. status.Camera.Others read each camera twice, 1 ms
	# apart, and left it out where the reads differed: here every time, so for all of MATCH_WAIT_S, and the camera
	# back was numbered by its own last frame's time, off by the trigger's pause before it was unplugged (GitHub's
	# Windows runner, 14 December 2026, by its time: right there, as the trigger had not paused). Its frameSeq now
	# says whether a read is of one frame, whatever the process does between reads
	from campy import status
	period = 1 / 30
	t0 = 10**15
	pulse = lambda k: t0 + int(round(k * period * 1e9))
	rows = [0] * (2 * status.WIDTH)
	other, back = status.Camera(rows, 0), status.Camera(rows, 1)
	other.State(status.GRABBING)
	clock = unicam.PulseClock()
	k = 0
	def Frame():
		nonlocal k
		other.Frame(k + 1, 0, clock.Add(pulse(k) + 2_000_000, 5000.0 + k * period))
		k += 1
	for _ in range(300):
		Frame()
	sleep = time.sleep
	def HeldUp(seconds):
		Frame() # a frame comes while this process waits for the CPU
		sleep(seconds)
	monkeypatch.setattr(time, "sleep", HeldUp)
	monkeypatch.setattr(unicam, "MATCH_WAIT_S", 0.05)
	# Its last frame before the unplug was frame 100, but the trigger then paused for 50 pulses: by its own time, 352
	resume = unicam.Resume(100, pulse(49), 3.0, period, 0.0)
	assert resume.Number(pulse(301) + 2_000_000, back.Others) == (302, True)


class HeldUpRig:
	"""
	Another camera recording and one that is back, on a time of its own (nothing waits): the one that is back has its first frame
	for pulse `first`, and its process is held up for held_s just as that frame comes, and for again_s once it has read two.
	Every frame of either is there 2 ms after its pulse. The other camera's number of a pulse is the pulse's + 1.
	"""

	def __init__(self, monkeypatch, fps, held_s, again_s=0.0, first=301):
		from campy import status
		self.period, self.first, self.read, self.again_s, self.t0 = 1 / fps, first, 0, again_s, 10**15
		rows = [0] * (2 * status.WIDTH)
		self.other, self.mine = status.Camera(rows, 0), status.Camera(rows, 1)
		self.other.State(status.GRABBING)
		self.clock, self.others, self.now = unicam.PulseClock(), 0, 0.0
		self.Go(first * self.period + 0.002 + held_s)
		monkeypatch.setattr(unicam, "time", types.SimpleNamespace(monotonic=lambda: self.now, sleep=lambda s: self.Go(self.now + s)))
		monkeypatch.setattr(unicam.clock, "HostNs", lambda: self.Host(self.now))

	def Host(self, s):
		return self.t0 + int(round(s * 1e9))

	def Go(self, until):
		while self.others * self.period + 0.002 <= until: # the other camera's process isn't held up
			k = self.others
			self.other.Frame(k + 1, 0, self.clock.Add(self.Host(k * self.period + 0.002), 5000.0 + k * self.period))
			self.others += 1
		self.now = max(self.now, until)

	def GrabFrame(self, camera=None, frameNumber=None):
		if self.read == 2:
			self.Go(self.now + self.again_s)
		k = self.first + self.read
		self.Go(max(self.now + 1e-4, k * self.period + 0.002)) # there already, or waited for
		self.read += 1
		return k

	def GetTimeStamp(self, k):
		return (k - self.first) * self.period + 3.0 # its clock started again

	def Back(self, buffers=100):
		resume = unicam.Resume(100, self.Host(99 * self.period), 3.0, self.period, 0.0, buffers)
		grab = self.GrabFrame()
		held = resume.Hold(self, None, 100, grab, unicam.clock.HostNs())
		assert [g for g, _ in held] == list(range(self.first, self.first + len(held))) # every frame, in order
		number, matched = resume.Number(resume.FirstPulse(self, held), self.mine.Others, resume.Ahead(self, held))
		return resume, held, number, matched


@pytest.mark.parametrize("fps, held_s", [(30, 0.0), (30, 0.05), (30, 0.165), (30, 0.5), (30, 1.5), (60, 0.03), (60, 0.165),
	(60, 0.78), (200, 0.0), (200, 0.03), (200, 0.23)])
def test_a_camera_back_as_the_computer_is_held_up_has_the_others_number(monkeypatch, fps, held_s):
	# Its first frames all come at once, each late. By the first 4 of them it was numbered too high for the rest of the
	# recording: by 2 when held up for 0.165 s at 30 fps (a test on a busy computer, 29 December 2026)
	rig = HeldUpRig(monkeypatch, fps, held_s)
	resume, held, number, matched = rig.Back()
	assert (number, matched, resume.allLate) == (302, True, False), (number, matched, len(held))
	assert len(held) <= max(unicam.BACK_FRAMES, held_s * fps + 4) # no longer than it takes


@pytest.mark.parametrize("fps", [30, 60, 200])
def test_a_camera_back_held_up_twice_has_the_others_number(monkeypatch, fps):
	# Two of its frames, of either hold-up, can be as late as each other: that isn't having caught up (at 60 fps, held up for
	# 0.1 s and again for 0.12 s, it was numbered 5 too high)
	for first in np.arange(0.0, 6.0, 0.5): # in frame periods
		for again in np.arange(0.0, 12.0, 0.23):
			with monkeypatch.context() as m:
				resume, held, number, matched = HeldUpRig(m, fps, first / fps, again_s=again / fps).Back()
			assert (number, matched, resume.allLate) == (302, True, False), (first, again, number, len(held))


@pytest.mark.parametrize("buffers, most", [(100, 50), (20, 10), (4, 4), (None, 4)])
def test_a_camera_back_never_holds_more_than_half_its_buffers(monkeypatch, buffers, most):
	# Held frames keep the camera's buffers, and a FLIR camera with none left stops sending: held up for longer than that,
	# the number can be too high, and it says so
	rig = HeldUpRig(monkeypatch, 60, 1.6)
	resume, held, number, matched = rig.Back(buffers)
	assert len(held) == most and resume.allLate and matched and number > 302


@pytest.mark.parametrize("frames, held_s", [(1, 0.0), (2, 0.0), (3, 0.0), (2, 0.1), (3, 0.1)])
def test_a_camera_back_whose_trigger_stops_again_is_not_waited_for(monkeypatch, frames, held_s):
	# A few frames, and no more: numbered by them, a few frame periods later. That they were late is said only when they were
	# (on time, two of them were said to be: architect review)
	rig = HeldUpRig(monkeypatch, 30, held_s)
	first, grab = rig.GrabFrame(), rig.GrabFrame
	def Few(camera, frameNumber):
		if rig.read == frames:
			raise RuntimeError("no frame")
		return grab()
	rig.GrabFrame = Few
	resume = unicam.Resume(100, rig.Host(99 / 30), 3.0, 1 / 30, 0.0, 100)
	start = rig.now
	held = resume.Hold(rig, None, 100, first, unicam.clock.HostNs())
	assert len(held) == frames and rig.now - start < 0.4 and resume.allLate == (held_s > 0)
	if not held_s:
		assert resume.Number(resume.FirstPulse(rig, held), rig.mine.Others, resume.Ahead(rig, held)) == (302, True)


def test_the_other_cameras_counters_are_read_as_one_frames():
	# status.Camera.Others pairs a camera's frame number with that frame's own pulse time: never one frame's number
	# with the next one's time, while the camera thread is storing it, or when the next frame is stored as they are read
	from campy import status
	period = 1 / 30
	t0 = 10**15
	pulse = lambda k: t0 + int(round(k * period * 1e9))

	class Rows(list):
		# During: called once as the pulse time of camera 0 is next read (its next frame stored as it is read)
		during = None
		def __getitem__(self, i):
			if i == status.PULSE_NS and self.during is not None:
				during, self.during = self.during, None
				during()
			return list.__getitem__(self, i)

	rows = Rows([0] * (2 * status.WIDTH))
	other, back = status.Camera(rows, 0), status.Camera(rows, 1)
	other.State(status.GRABBING)
	for k in range(10):
		other.Frame(k + 1, 0, pulse(k))
	assert back.Others() == [(10, pulse(9))]
	# Mid-store (its thread held up after the pulse time, before the number): left out, not frame 10 at pulse 10's
	rows[status.FRAME_SEQ] += 1
	rows[status.PULSE_NS] = pulse(10)
	assert back.Others() == []
	rows[status.GRABBED] = 11
	rows[status.FRAME_SEQ] += 1
	assert back.Others() == [(11, pulse(10))]
	# Frame 12 stored between the reads of frame 11's number and its pulse time: read again, frame 12's both
	rows.during = lambda: other.Frame(12, 0, pulse(11))
	assert back.Others() == [(12, pulse(11))]
	# Outside campy-acquire, or with no other camera grabbing: none
	assert status.Camera().Others() == []
	other.State(status.LOST)
	assert back.Others() == []


class Trigger:
	"""
	Two fake cameras on one trigger, for GrabFrames (one thread each): pulse k at
	t0 + k periods on the host clock, each frame reaching campy `lat(k)` s
	after its pulse (2 ms; more while frames are backed up), stamped with the
	pulse's time on the camera's clock. Camera 1 is unplugged as its frame of
	pulse `lostAt` comes, and is back at pulse `backAt`, its clock from 0.
	"""
	period = 1 / 30

	def __init__(self, lat0, lat1, lostAt=30, backAt=60):
		self.t0 = unicam.clock.HostNs() + 200_000_000
		self.lat = (lat0, lat1)
		self.lostAt, self.backAt = lostAt, backAt
		self.pulses = [] # camera 1's frames' pulses, in the order it sent them
		self.firstBack = None # the index in pulses of its first frame back

	def Due(self, k):
		return self.t0 + int(round(k * self.period * 1e9))

	def Module(self, c):
		state = {"k": 0, "gone": False, "back": None, "first": None}

		def OpenCamera(cam_params):
			cam_params["cameraModel"], cam_params["cameraSerialNo"] = "fake", str(c)
			return object(), cam_params

		def GrabFrame(camera, n):
			if state["gone"]:
				raise unicam.CameraLost("fake: unplugged")
			k = state["k"]
			if c == 1 and k == self.lostAt and state["back"] is None:
				state["gone"] = True
				raise unicam.CameraLost("fake: unplugged")
			at = self.Due(k) + int(self.lat[c](k, state["first"]) * 1e9)
			while unicam.clock.HostNs() < at:
				time.sleep(0.0005)
			state["k"] = k + 1
			if c == 1:
				self.pulses.append(k)
			zero = self.t0 if state["back"] is None else state["back"]
			return (k, (self.Due(k) - zero) / 1e9 + (1000.0 if c == 0 else 0.0))

		def Reopen(cam_params, camera):
			if unicam.clock.HostNs() < self.Due(self.backAt) - 20_000_000:
				return None
			# Plugged back in: its clock from 0, its next frame the next pulse's
			state["gone"], state["back"] = False, unicam.clock.HostNs()
			state["k"] = int(np.ceil((state["back"] - self.t0) / 1e9 / self.period))
			state["first"] = state["k"]
			self.firstBack = len(self.pulses)
			return camera

		return types.SimpleNamespace(
			OpenCamera=OpenCamera, StartGrabbing=lambda camera: True, GrabFrame=GrabFrame, Reopen=Reopen,
			GetImageArray=lambda grab: np.full((4, 4), grab[0] % 256, dtype=np.uint8),
			GetTimeStamp=lambda grab: grab[1], ReleaseFrame=lambda grab: None,
			CloseCamera=lambda cam_params, camera: None)


@pytest.mark.parametrize("case", ["others backed up", "first frame back read late"])
def test_a_camera_back_is_numbered_on_its_pulse_whatever_the_delays(tmp_path, monkeypatch, case):
	# Two cameras' GrabFrames on one trigger (Trigger), camera 1 unplugged at its frame 30 and plugged back in a second
	# later. Every frame of camera 1 after it must have the number camera 0 gives the same pulse (pulse k: k + 1).
	# "others backed up": camera 0's frames reach campy 1.65 periods late from before camera 1 is back on (camera 1's
	# first frame was numbered 2 early, by their newest frame's host time). "first frame back read late": camera 1's
	# first frame back is read 1.65 periods late, as when its process is held up as it comes (2 late, by its own
	# host time); its next frames come on time
	from campy import status
	late = 0.055
	if case == "others backed up":
		trigger = Trigger(lambda k, first: late if k >= 45 else 0.002, lambda k, first: 0.002)
	else:
		trigger = Trigger(lambda k, first: 0.002, lambda k, first: late if k == first else 0.002)
	rows = [0] * (2 * status.WIDTH)
	cams = {"Camera0": status.Camera(rows, 0), "Camera1": status.Camera(rows, 1)}
	monkeypatch.setattr(status, "This", lambda: cams.get(threading.current_thread().name, status.Camera()))
	monkeypatch.setattr(unicam, "ImportCam", lambda make, params=None: trigger.Module(int(make[-1])))
	monkeypatch.setattr(unicam, "RECONNECT_EVERY_S", 0.01)
	threads = []
	for c, name in enumerate(cams):
		p = configurator.DefaultParams()
		p.update(cameraMake="fake{}".format(c), cameraName=name, videoFolder=str(tmp_path), frameRate=30,
			recTimeInSec=4, chunkLengthInSec=1, displayFrameRate=0, writeQueueMaxSec="None")
		threads.append(threading.Thread(target=unicam.GrabFrames, name=name,
			args=(p, deque(), deque([], 1), deque([], 1))))
	for t in threads:
		t.start()
	for t in threads:
		t.join(30)
	assert not any(t.is_alive() for t in threads)
	number = np.load(str(tmp_path / "Camera1" / "frametimes.npy"))[0].astype(int)
	j = int(np.nonzero(np.diff(number) > 1)[0][0]) + 1 # its first frame back
	assert number[j - 1] == trigger.lostAt and j == trigger.firstBack
	pulses = np.array(trigger.pulses[j:j + len(number) - j])
	assert len(number) - j > 30 and np.array_equal(number[j:], pulses + 1), (number[j:j + 4], pulses[:4] + 1)


def test_trigger_gaps_learns_the_period_again_of_a_camera_slow_at_first():
	# 27 frames a second for its first second and a half, and then at every pulse of a 40 Hz trigger: from 30 such steps
	# in a row on, its pulses are counted in the trigger's period
	gaps = frametimes.TriggerGaps()
	t = [k / 27 for k in range(40)] + [1.475 + k / 40 for k in range(40)]
	assert [gaps.Add(s, n) for n, s in enumerate(t, 1)] == [0] * 80 and gaps.period == pytest.approx(1 / 40)
	assert gaps.Add(t[-1] + 5, 81) == 199


def test_trigger_gaps_keeps_the_period_through_short_steps_now_and_then():
	# A stray edge on the trigger line every second pulse: 50 short steps, never 30 in a row
	gaps = frametimes.TriggerGaps()
	t = [k / 40 for k in range(40)]
	for k in range(40, 140, 2):
		t += [k / 40, (k + 0.3) / 40, (k + 1) / 40]
	for n, s in enumerate(t, 1):
		gaps.Add(s, n)
	assert gaps.period == pytest.approx(1 / 40) and gaps.missed == 0
