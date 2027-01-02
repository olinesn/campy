"""
Emulated cameras (cameraMake "emu", campy/cameras/emu.py), as stand-ins for
real ones in live tests: gray frames with one channel, one start shared by
every camera of a run, and a clip that loops without a pause.
"""

import functools
import multiprocessing as mp
import os
import re
import subprocess
import sys
import tempfile
import time
import types
from collections import deque

import numpy as np
import pytest

from campy import livefeed
from campy.cameras import emu

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def write_clip(path, frames=10, size=(64, 48)):
	# Frame i: red 10 * i, green and blue 0 (in gray, its luma), so each frame
	# says which it is
	with open(path, "wb") as f:
		f.write(clip_bytes(frames, tuple(size), os.path.splitext(path)[1]))


@functools.lru_cache(maxsize=None)
def clip_bytes(frames, size, ext):
	# Made once for each length and size: hundreds of tests want the same few clips, and each used to start an ffmpeg for its own
	import imageio_ffmpeg
	with tempfile.TemporaryDirectory() as folder:
		path = os.path.join(folder, "clip" + ext)
		w = imageio_ffmpeg.write_frames(path, size, fps=20, pix_fmt_in="rgb24", macro_block_size=16,
			ffmpeg_log_level="error")
		w.send(None)
		for i in range(frames):
			img = np.zeros((size[1], size[0], 3), np.uint8)
			img[:, :, 0] = 20 * i
			w.send(img)
		w.close()
		with open(path, "rb") as f:
			return f.read()


@pytest.fixture
def clip(tmp_path):
	path = str(tmp_path / "clip.mp4")
	write_clip(path)
	return path


def which(img, frames=10):
	# The frame's number in write_clip's clip, from its red
	red = img[:, :, 0] if img.ndim == 3 else None
	if red is None:
		raise ValueError("a gray frame")
	return int(round(float(red.mean()) / 20)) % frames


# ------------------------------------------------------------------ gray

def test_a_gray_emu_frame_has_one_channel(clip):
	# As a Mono8 FLIR camera's: height x width, so the writer (pixelFormatInput
	# gray) and the live feed (a height x width x 1 ring) take it. imageio's
	# reader gave 3 channels whatever the config said.
	gray = emu.Clip(clip, gray=True)
	rgb = emu.Clip(clip)
	try:
		for i in range(3):
			g, c = gray.get_data(i), rgb.get_data(i)
			assert g.shape == (48, 64) and g.dtype == np.uint8 and g.flags.c_contiguous and g.flags.writeable
			assert c.shape == (48, 64, 3) and c.flags.writeable
			# ffmpeg's gray is the frame's luma: about 0.3 of its red
			assert abs(float(g.mean()) - 0.299 * float(c[:, :, 0].mean())) < 3
	finally:
		gray.close()
		rgb.close()


def test_a_gray_emu_camera_opens_at_its_clips_size_and_fills_the_live_feed(tmp_path):
	(tmp_path / "Camera0").mkdir()
	write_clip(str(tmp_path / "Camera0" / "clip.mp4"))
	cam_params = {"videoFilename": "emuclip.mp4", "videoFolder": str(tmp_path), "cameraName": "Camera0",
		"frameRate": 100, "pixelFormatInput": "gray", "frameWidth": 1280, "frameHeight": 1024, "n_cam": 0,
		"liveFeed": True, "liveFeedName": "campy-test-emu-{}".format(os.getpid())}
	camera, cam_params = emu.OpenCamera(cam_params)
	feed = livefeed.Feed(cam_params, say=lambda text: None)
	try:
		assert (cam_params["frameWidth"], cam_params["frameHeight"]) == (64, 48)
		assert cam_params["clipFrames"] == 10 # metadata.csv says where each loop starts again
		feed.Prepare(cam_params) # the ring of a gray camera: 48 x 64 x 1
		ring = feed.writer.ring
		assert ring.shape == (48, 64, 1)
		for n in range(3):
			img = emu.GetImageArray(emu.GrabFrame(camera, n))
			assert img.shape == (48, 64)
			feed.Write(img, n + 1, time.monotonic_ns(), time.perf_counter())
			# The same ring: a frame of 3 channels made a new one, of 48 x 64 x 3,
			# which campy-live rejects
			assert feed.writer is not None and feed.writer.ring is ring
		assert ring.Get("written") == 3 and ring.Get("notWritten") == 0
	finally:
		feed.Close()
		emu.CloseCamera(cam_params, camera)


# ------------------------------------------------------------------ the loop

def test_the_clip_loops_without_starting_ffmpeg_again(clip, monkeypatch):
	# Frame 10 is the clip's frame 0 again, from the same ffmpeg (-stream_loop):
	# imageio's reader went back to frame 0 by starting a new one, and the frame
	# after the clip's last came 110-150 ms late
	opened = []
	read_frames = emu.imageio_ffmpeg.read_frames
	monkeypatch.setattr(emu.imageio_ffmpeg, "read_frames", lambda *a, **k: opened.append(a) or read_frames(*a, **k))
	c = emu.Clip(clip)
	try:
		seen = [which(c.get_data(i)) for i in range(35)]
		assert seen == [i % 10 for i in range(35)]
		assert len(opened) == 1
		# The same frame again (a grab that did not count) is the same frame
		assert which(c.get_data(34)) == 4
		# Back to an earlier frame (nothing in campy asks for one): the clip again, from its start
		assert which(c.get_data(3)) == 3 and len(opened) == 2
	finally:
		c.close()


def test_a_clip_that_cannot_be_read_fails_as_its_camera_opens(tmp_path):
	with pytest.raises(Exception):
		emu.Clip(str(tmp_path / "no such clip.mp4"))


# ------------------------------------------------------------------ the shared start

class Value:
	# multiprocessing's Value, in this process
	value = 0.0


def slow_clip(clip, clock):
	# The clip's own frames, each taking 7 ms of clock (a FakeClock) to read
	frames = emu.Clip(clip)
	read = frames.get_data

	def get_data(n):
		clock.sleep(0.007)
		return read(n)
	frames.get_data = get_data
	return frames


def test_an_emu_camera_waits_for_the_shared_start(clip, monkeypatch):
	# On a clock of the test's own, as the test below: on the real one, a computer that holds the test up by 30 ms after
	# frame 3 (40 ms in the one below) fails it
	clock = FakeClock()
	monkeypatch.setattr(emu, "time", clock)
	start = Value()
	camera = emu.EmulatedCamera(slow_clip(clip, clock), 20, start)
	try:
		# Until campy's main process says go: no frame, as a triggered camera waits for its trigger
		asked = clock.t
		with pytest.raises(emu.NotStarted):
			emu.GrabFrame(camera, 0)
		assert clock.t - asked == pytest.approx(emu.WAIT_FOR_START_SEC, abs=0.0011) # it looks every 1 ms
		emu.StartClock(start, lead=0.1)
		assert start.value == pytest.approx(clock.t + 0.1)
		for n in range(4):
			emu.GrabFrame(camera, n)
			# Frame n at the start plus n frame periods, not before, and no later for the time it takes to read
			assert clock.t == pytest.approx(start.value + n / 20.0)
	finally:
		camera.close()


def test_without_a_shared_start_an_emu_camera_starts_its_own_clock(clip, monkeypatch):
	# Outside campy-acquire (and as before): frame 0 at once, then on time
	clock = FakeClock()
	monkeypatch.setattr(emu, "time", clock)
	camera = emu.EmulatedCamera(slow_clip(clip, clock), 20)
	try:
		asked = clock.t
		emu.GrabFrame(camera, 0)
		assert camera.startTime == asked and clock.t == pytest.approx(asked + 0.007) # as soon as it is read
		emu.GrabFrame(camera, 2)
		assert clock.t == pytest.approx(asked + 0.1)
	finally:
		camera.close()


def grab(clip, start, ready, times, delay):
	# One camera process: it opens later than the others (delay), and says when each frame came
	time.sleep(delay)
	camera = emu.EmulatedCamera(emu.Clip(clip), 50, start)
	ready.put(True)
	got = []
	n = 0
	while n < 10:
		try:
			emu.GrabFrame(camera, n)
		except emu.NotStarted:
			continue
		got.append(time.perf_counter())
		n += 1
	camera.close()
	times.put((delay, got))


def test_the_same_frame_comes_at_the_same_time_from_every_camera(clip):
	# Three camera processes that open 0, 0.3 and 0.6 s apart. Each timed its
	# frames from its own first one, so frame n came up to 0.6 s apart, and
	# campy-live took every set as misaligned. With the start that campy's
	# main process sets once all are ready, it comes at the same moment.
	ctx = mp.get_context("spawn")
	start = ctx.Value("d", 0.0, lock=False)
	ready, times = ctx.Queue(), ctx.Queue()
	processes = [ctx.Process(target=grab, args=(clip, start, ready, times, d), daemon=True) for d in (0, 0.3, 0.6)]
	for p in processes:
		p.start()
	try:
		for p in processes:
			ready.get(timeout=60)
		emu.StartClock(start)
		results = dict(times.get(timeout=60) for p in processes)
	finally:
		for p in processes:
			p.join(10)
	got = np.array([results[d] for d in (0, 0.3, 0.6)]) # camera x frame
	assert got.shape == (3, 10)
	spread = got.max(axis=0) - got.min(axis=0)
	# 0.6-2.4 ms and at most 4 ms, on a Mac. The time is when each process got its frame, so a process the computer
	# held up records that frame late: on a busy Windows CI runner (2 cores, 4 test workers) one frame of the 10 was
	# 40 ms apart, the rest within 3 ms. The bug this test was written for put every frame 0.3-0.6 s apart: the
	# median (10 ms) catches any steady offset, and no single frame may be half the smallest stagger (0.3 s) apart
	assert np.median(spread) < 0.01 and spread.max() < 0.15, spread
	# On the shared schedule: frame n at the start plus n / 50 s, never before. Each camera's earliest frame within
	# 10 ms of it: a busy computer makes frames late (on the Windows CI runner the median was 10.8 ms, once), not all
	# of them, while a camera off the schedule (its own clock, a frame or more behind) has every frame late
	late = got - (start.value + np.arange(10) / 50.0)
	assert late.min() >= 0 and late.min(axis=1).max() < 0.01, late


# ------------------------------------------------------------------ campy-acquire

# Loaded first by every Python that campy-acquire starts: camera n opens 0.3 s
# after camera n - 1, as camera processes started one after another on
# Windows did (here they open within a few ms of each other)
STAGGER = """
import importlib.abc, importlib.util, sys, time

class Stagger(importlib.abc.MetaPathFinder):
	def find_spec(self, name, path, target=None):
		if name != "campy.cameras.emu":
			return None
		sys.meta_path.remove(self)
		spec = importlib.util.find_spec(name)
		run = spec.loader.exec_module
		def exec_module(module):
			run(module)
			open_camera = module.OpenCamera
			def OpenCamera(cam_params):
				time.sleep(0.3 * cam_params["n_cam"])
				return open_camera(cam_params)
			module.OpenCamera = OpenCamera
		spec.loader.exec_module = exec_module
		return spec

sys.meta_path.insert(0, Stagger())
"""


def test_campy_acquire_with_emulated_cameras_for_a_live_test(tmp_path):
	# What a live test without hardware runs: 3 emulated gray cameras with the
	# live feed on. Every camera's frame n reaches the computer at the same
	# time (hosttimes.npy), and each camera's live feed is the one ring of
	# 48 x 64 x 1 it made as it started, as a Mono8 camera's. The cameras
	# open 0.3 s apart (STAGGER): each used to time its frames from its own
	# first one, so frame n came 0.3 and 0.6 s later on the second and third.
	names = ["Camera0", "Camera1", "Camera2"]
	for name in names:
		(tmp_path / name).mkdir()
		write_clip(str(tmp_path / name / "clip.mp4"), frames=7) # loops 8 times in 3 s
	config = tmp_path / "config.yaml"
	config.write_text("\n".join([
		"numCams: 3", 'cameraMake: "emu"', 'videoFolder: "{}"'.format(tmp_path.as_posix()), 'videoFilename: "emuclip.mp4"',
		"frameRate: 20", "recTimeInSec: 3", "chunkLengthInSec: 1", "displayFrameRate: 0",
		'pixelFormatInput: "gray"', 'pixelFormatOutput: "yuv420p"', "gpuID: -1", 'codec: "h264"',
		'preflight: "off"', "liveFeed: True", 'liveFeedName: "campy-test-emu-acquire-{}"'.format(os.getpid()), ""]))
	(tmp_path / "site").mkdir()
	(tmp_path / "site" / "sitecustomize.py").write_text(STAGGER)
	env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(tmp_path / "site"), REPO]), PYTHONUNBUFFERED="1")
	env.pop("IMAGEIO_FFMPEG_EXE", None)
	code = "import sys; sys.argv = ['campy-acquire', sys.argv[1]]; from campy.campy import Main; Main()"
	proc = subprocess.run([sys.executable, "-c", code, str(config)], cwd=str(tmp_path), env=env,
		capture_output=True, text=True, timeout=120)
	out = proc.stdout
	assert proc.returncode == 0, out + proc.stderr

	session, = [d for d in tmp_path.iterdir() if re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d", d.name)]
	for name in names:
		rings = re.findall(r"{}: live feed in shared memory \S+ \(\d+ slots of (\S+) uint8\)".format(name), out)
		assert rings == ["48x64x1"], out
	host = np.array([np.load(str(session / name / "hosttimes.npy")) for name in names]) / 1e9
	assert host.shape == (3, 60) # 3 s at 20 fps, every frame
	spread = host.max(axis=0) - host.min(axis=0)
	# 1.5-1.8 ms and at most 5 ms, on a Mac; 0.63 s before the fix. hosttimes.npy is when each camera's process took
	# its frame, so a process the computer held up stamps that frame late: on the Windows CI runner one frame of the
	# 60 was 54 ms apart, the rest within 1 ms. As in the test above, the median (10 ms) catches any steady offset, and
	# no single frame may be a quarter of the bug's 0.63 s apart
	assert np.median(spread) < 0.01 and spread.max() < 0.15, spread
	import imageio
	for name in names:
		video = imageio.get_reader(str(session / name / "emuclip.mp4"))
		try:
			assert video.count_frames() == 60
		finally:
			video.close()


def test_the_clips_frames_are_counted_without_decoding(tmp_path):
	# A campy recording's video too (B-frames, an edit list), and an unreadable file: none
	import imageio_ffmpeg, subprocess
	path = str(tmp_path / "long.mp4")
	w = imageio_ffmpeg.write_frames(path, (64, 48), fps=20, macro_block_size=16, ffmpeg_log_level="error")
	w.send(None)
	for i in range(137):
		w.send(np.full((48, 64, 3), i % 250, np.uint8))
	w.close()
	assert emu.ClipFrames(path) == 137
	b = str(tmp_path / "bframes.mp4")
	subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", path, "-c:v", "libx264", "-bf", "3",
		"-g", "30", b], check=True)
	assert emu.ClipFrames(b) == 137
	bad = tmp_path / "bad.mp4"
	bad.write_bytes(b"not a video")
	assert emu.ClipFrames(str(bad)) is None


@pytest.mark.parametrize("held_up_s", [0, 0.1])
def test_an_emulated_camera_unplugged_and_plugged_back_in(monkeypatch, held_up_s):
	# CAMPY_EMU_FAULTS "1:lost@3+0.2": CameraLost from frame 3 on, until Reopen finds it back 0.2 s later; its clock
	# starts again at 0, and its next frame is the next pulse's. On a clock of the test's own: on the real one, a busy
	# computer that held the test up by 0.1 s before that frame (held_up_s) made it a later pulse's, and the test failed
	# (GitHub's ARM runner, 27 December 2026)
	from campy.cameras import unicam
	clock = FakeClock()
	monkeypatch.setattr(emu, "time", clock)
	assert emu.Faults(1, "1:lost@3+0.2") == [("lost", 3, 0.2)]

	def read(n): # a clip whose every frame takes 7 ms to read
		clock.sleep(0.007)
		return n
	camera = emu.EmulatedCamera(types.SimpleNamespace(get_data=read), 100.0, None, emu.Faults(1, "1:lost@3+0.2"))
	started = clock.t
	assert [camera.get_data(n) for n in range(3)] == [0, 1, 2]
	assert camera.startTime == started
	with pytest.raises(unicam.CameraLost):
		camera.get_data(3)
	unplugged = clock.t
	params = {"cameraName": "Camera1"}
	assert emu.Reopen(params, camera) is None # not yet
	clock.t = unplugged + 0.199
	assert emu.Reopen(params, camera) is None # nor just before its 0.2 s
	clock.t = started + 0.275 # half-way from pulse 27 to pulse 28
	assert emu.Reopen(params, camera) is camera
	clock.sleep(held_up_s)
	grab = emu.GrabFrame(camera, 3)
	n = emu.GetImageArray(grab) # the next pulse's frame, not frame 3's: the next once the clip is read on to it, past pulse 28
	assert n == (39 if held_up_s else 29)
	# Its clock from 0 as it was plugged back in, and the frame stamped on its pulse, though it was read 6 ms after it
	assert clock.t == pytest.approx(started + n / 100.0 + 0.006)
	assert emu.GetTimeStamp(grab) == pytest.approx(held_up_s + 0.015)


@pytest.mark.parametrize("decode_ms", [0.05, 1.5, 4])
def test_the_first_frames_after_a_replug_are_not_late_however_long_the_clip_takes_to_catch_up(monkeypatch, decode_ms):
	# Gone for 5 s at 30 fps, the clip has 150 frames to read on: 8 ms on a quiet computer, 0.2 to 0.6 s on a busy one. Read
	# after the pulse was chosen, they made the first frames back late, all four that campy tells their pulse by, and campy
	# numbered them too high (test_align_replug.py's real recording, twice on 29 December 2026). On a clock of the test's own
	from campy.cameras import unicam
	clock = FakeClock()
	monkeypatch.setattr(emu, "time", clock)

	class Clip: # as emu.Clip: to give a frame, it reads every one before it
		pos = 0

		def get_data(self, n):
			assert n >= self.pos # going back would start its ffmpeg again
			clock.sleep((n - self.pos) * decode_ms / 1e3)
			self.pos = n
			return n
	camera = emu.EmulatedCamera(Clip(), 30.0, None, emu.Faults(1, "1:lost@60+5"))
	for n in range(60):
		camera.get_data(n)
	with pytest.raises(unicam.CameraLost):
		camera.get_data(60)
	clock.sleep(5.001)
	assert emu.Reopen({"cameraName": "Camera1"}, camera) is camera
	back, held = clock.t, []
	for _ in range(unicam.BACK_FRAMES):
		grab = emu.GrabFrame(camera, 60)
		n = emu.GetImageArray(grab)
		due = camera.startTime + n / 30.0
		assert due - 1e-9 <= clock.t <= due + decode_ms / 1e3 + 1e-9 # on its pulse, but for reading the frame itself
		assert emu.GetTimeStamp(grab) == pytest.approx(due - back)
		held.append((grab, int(round(clock.t * 1e9))))
	first = emu.GetImageArray(held[0][0])
	assert [emu.GetImageArray(g) for g, _ in held] == list(range(first, first + len(held)))
	# So campy's own reading of the first one's pulse is that pulse
	pulse = unicam.Resume(60, None, None, 1 / 30.0, 0.0).FirstPulse(emu, held)
	assert round((pulse / 1e9 - camera.startTime) * 30.0) == first


def test_after_a_replug_the_emulated_camera_keeps_to_its_own_pulses_whatever_number_campy_gives():
	# A real camera plugged back in sends a frame on each pulse from then on, whatever number campy gave its first
	# frame back, so a number off stays off. The emulated camera does too: its frames after the first one back are the
	# next pulses', and its timestamps step one period a frame. (It followed campy's number, and moved its clock with
	# it, so the end-to-end test could not see a first frame back numbered off: until unicam numbered that frame by the
	# pulses' times, PulseClock)
	from campy.cameras import unicam
	for off in (-3, 2): # campy numbered the first frame back 3 pulses early, or 2 late
		camera = emu.EmulatedCamera(types.SimpleNamespace(get_data=lambda n: n), 50.0, None,
			emu.Faults(1, "1:lost@3+0.1"))
		for n in range(3):
			emu.GrabFrame(camera, n)
		with pytest.raises(unicam.CameraLost):
			emu.GrabFrame(camera, 3)
		time.sleep(0.15)
		assert emu.Reopen({"cameraName": "Camera1"}, camera) is camera
		first = emu.GrabFrame(camera, 3)
		m = emu.GetImageArray(first) # the pulse it came back on
		assert m > 3
		number = m + off # and campy asks for the frames after it by that number
		grabs = [emu.GrabFrame(camera, n) for n in range(number, number + 3)]
		assert [emu.GetImageArray(g) for g in grabs] == [m + 1, m + 2, m + 3]
		stamps = [emu.GetTimeStamp(g) for g in [first] + grabs]
		assert np.allclose(np.diff(stamps), 0.02, rtol=0, atol=1e-9), np.diff(stamps)


def test_an_emulated_frame_read_late_has_its_pulses_time():
	# Each frame's timestamp is when it was due, as a triggered camera's is its pulse's: a frame campy reads late (a
	# busy computer) does not have a later timestamp. It had the time it was read, so on GitHub's Windows runner the
	# steps between a recording's frames were 1.8% longer than its period, and campy-align counted a camera's 63
	# pulses unplugged as 62 (29 November 2026)
	camera = emu.EmulatedCamera(types.SimpleNamespace(get_data=lambda n: n), 20.0)
	stamps = []
	for n in range(6):
		if n in (2, 4):
			time.sleep(0.13) # read 2.6 periods late
		grab = emu.GrabFrame(camera, n)
		assert emu.GetImageArray(grab) == n
		stamps.append(emu.GetTimeStamp(grab))
	assert np.allclose(np.diff(stamps), 0.05, rtol=0, atol=1e-9), np.diff(stamps)
	assert abs(stamps[0] - camera.startTime) < 1e-9


def test_a_stalls_gap_in_the_timestamps_is_exact():
	# A stall's frames go on its length later, on the pulses' times, however late each is read
	camera = emu.EmulatedCamera(types.SimpleNamespace(get_data=lambda n: n), 50.0, None, emu.Faults(0, "0:stall@2+0.2"))
	stamps = [emu.GetTimeStamp(emu.GrabFrame(camera, n)) for n in range(2)]
	while True:
		try:
			stamps.append(emu.GetTimeStamp(emu.GrabFrame(camera, 2)))
			break
		except emu.NoFrame:
			pass
	time.sleep(0.05) # frame 3 read 2.5 periods late
	stamps += [emu.GetTimeStamp(emu.GrabFrame(camera, n)) for n in (3, 4)]
	assert np.allclose(np.diff(stamps), [0.02, 0.22, 0.02, 0.02], rtol=0, atol=1e-9), np.diff(stamps)


class FakeClock:
	# time for campy.cameras.emu on a clock of its own: perf_counter is the clock, sleep moves it on. So a test of when
	# grabs are refused, and when frames come, is exact whatever a busy computer does
	def __init__(self, t=100.0):
		self.t = t

	def perf_counter(self):
		return self.t

	def sleep(self, seconds):
		self.t += max(0.0, seconds)


def stalled_grabs(camera, clock, n, poll=0.005):
	# Asks for frame n as campy does, every poll seconds while there is none: (when each refused grab was asked, when
	# the one that came was asked, when it came)
	refused = []
	while True:
		asked = clock.t
		try:
			camera.get_data(n)
			return refused, asked, clock.t
		except emu.NoFrame:
			refused.append(asked)
			clock.sleep(poll)


def test_a_stall_refuses_grabs_until_just_before_its_frame_on_the_pulses_time(monkeypatch):
	# "*:stall@3+0.3" at 20 fps, on a clock of the test's own: frame 3 is due 0.3 s after its pulse (0.15 s), and
	# every grab is refused until STALL_WAKE_SEC before that, then the next waits for it. Timed from the pulse, not
	# from when the camera asked
	clock = FakeClock()
	monkeypatch.setattr(emu, "time", clock)
	period, pause = 1 / 20.0, 0.3
	start = types.SimpleNamespace(value=clock.t)
	camera = emu.EmulatedCamera(types.SimpleNamespace(get_data=lambda n: n), 20.0, start,
		emu.Faults(0, "0:stall@3+{};0:stall@6+{}".format(pause, pause)))
	for n in range(3):
		camera.get_data(n)
	assert clock.t == pytest.approx(start.value + 2 * period) # frame 2 came on its pulse; frame 3 asked at once
	due = start.value + 3 * period + pause
	refused, asked, came = stalled_grabs(camera, clock, 3)
	assert refused and refused[0] == pytest.approx(start.value + 2 * period)
	assert max(refused) < due - emu.STALL_WAKE_SEC <= asked
	assert asked - max(refused) <= 0.005 + 1e-9 # refused up to the last poll before then, not a poll earlier
	assert came == pytest.approx(due) and camera.Stamp() == pytest.approx(due)
	# Frames on after it, a pulse apart, from its frame on (none of them refused)
	for n in (4, 5):
		camera.get_data(n)
		assert clock.t == pytest.approx(due + (n - 3) * period)
	# A second stall is its own: timed from its own pulse, on the times the first moved later
	due6 = due + 3 * period + pause
	refused, asked, came = stalled_grabs(camera, clock, 6)
	assert refused and max(refused) < due6 - emu.STALL_WAKE_SEC <= asked and came == pytest.approx(due6)


def test_a_stall_is_on_its_frame_only(monkeypatch):
	# A camera that never asks for the stall's frame (campy numbered its frames on past it, as after it was plugged
	# back in) has no stall: the trigger's pause came while it wasn't there
	clock = FakeClock()
	monkeypatch.setattr(emu, "time", clock)
	start = types.SimpleNamespace(value=clock.t)
	camera = emu.EmulatedCamera(types.SimpleNamespace(get_data=lambda n: n), 20.0, start, emu.Faults(0, "0:stall@3+0.3"))
	for n in (0, 1, 2, 4, 5):
		assert camera.get_data(n) == n
		assert clock.t == pytest.approx(start.value + n / 20.0)


def test_a_stall_ends_on_the_same_pulse_for_every_camera(monkeypatch):
	# CAMPY_EMU_FAULTS "*:stall@3+0.3": every camera's frame 3 comes 0.3 s after it was due, on the shared start's
	# time. It was timed from when each camera asked for it and ended at its first poll after that, so a camera a busy
	# computer polled slowly came back later than the others: a pulse apart at 10 fps on GitHub's Windows runner
	# (29 November 2026), said as that camera's own missed pulse, or as a longer pause. Each camera is on a clock of its
	# own here: on the real one, a computer that holds the test up by 30 ms fails it
	period = 1 / 20.0
	start = types.SimpleNamespace(value=100.1) # 0.1 s from now on every camera's clock (a FakeClock starts at 100)
	due = start.value + 3 * period + 0.3
	# late: seconds before it first asks for frame 3; busy: seconds between its grabs then
	for name, late, busy in (("prompt", 0.0, 0.0), ("slow", 0.0, 0.06), ("held up", 0.0, 0.3), ("asks late", 0.3, 0.0)):
		clock = FakeClock()
		monkeypatch.setattr(emu, "time", clock)
		camera = emu.EmulatedCamera(types.SimpleNamespace(get_data=lambda n: n), 20.0, start, emu.Faults(0, "*:stall@3+0.3"))
		for n in range(3):
			assert camera.get_data(n) == n
		# Each meets the stall (a grab or more with no frame), but for the one that asks once it is nearly over, and each
		# one's frame comes on the same pulse
		clock.sleep(late)
		refused, _, came = stalled_grabs(camera, clock, 3, poll=busy)
		assert bool(refused) == (not late), name
		assert came == pytest.approx(due) and camera.Stamp() == pytest.approx(due), name
		assert camera.get_data(4) == 4 and clock.t == pytest.approx(due + period), name # on time after it
