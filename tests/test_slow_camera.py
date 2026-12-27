"""
A triggered camera slower than the trigger, end to end on simulated time: each camera's frames through campy's own
grab loop (unicam.GrabFrames: its frametimes.npy, hosttimes.npy, metadata.csv and counters), those counters through the
recording watch (watch.Watch: its alerts and alerts.log), and the folder they leave through the After the recording card
(endsummary), campy-align, the post step and campy-labsync. Made-up timestamps, at the rates of one real case: 27.09
frames a second beside a 39.96 Hz trigger. tests/test_watch.py has the watch's rules one by one.
"""

import csv
import ctypes
import json
import re
import types
from collections import deque

import numpy as np
import pytest

from campy import align, clock, configurator, endsummary, notify, post, status, watch
from campy.cameras import unicam

from test_watch import Capture

TRIGGER_HZ, SLOW_HZ = 39.96, 27.09
ARRIVES_S = 0.006 # each frame reaches campy this long after its time
START_S = 5000.0 # the simulated clock at the first pulse


class FromStamps:
	"""A camera module for unicam.GrabFrames: a frame at each of these times (s), the simulated clock moving to each."""

	def __init__(self, stamps, sim, stop, tick):
		self.stamps, self.sim, self.stop, self.tick = stamps, sim, stop, tick

	def OpenCamera(self, cam_params):
		cam_params.update(cameraModel="fake", cameraSerialNo="0")
		return object(), cam_params

	def StartGrabbing(self, camera):
		return True

	def GrabFrame(self, camera, n):
		if n >= len(self.stamps):
			self.stop.append("STOP") # the recording ends, as at Ctrl-C
			raise TimeoutError("no more frames")
		self.tick(self.stamps[n] + ARRIVES_S)
		self.sim.now = START_S + self.stamps[n] + ARRIVES_S
		return n

	def GetImageArray(self, n):
		return np.zeros((4, 4), np.uint8)

	def GetTimeStamp(self, n):
		return 1234.5 + self.stamps[n]

	def ReleaseFrame(self, n):
		pass

	def CloseCamera(self, cam_params, camera):
		pass


def record(tmp_path, monkeypatch, cameras, seconds, frame_rate=40):
	"""
	A recording of these cameras ({name: its frames' times, s}): each one through GrabFrames, one after another, its
	counters kept as they were every EVERY_S; then the watch over them all, check by check. Returns (the folder, the
	watch, the messages it sent).
	"""
	folder = tmp_path / "2026-12-27_10-00-00"
	folder.mkdir()
	sim = types.SimpleNamespace(now=START_S)
	monkeypatch.setattr(clock, "HostNs", lambda: int(round(sim.now * 1e9)))
	monkeypatch.setattr(status, "_camera", status.Camera())
	counters = (ctypes.c_longlong * (len(cameras) * status.WIDTH))()
	checks = np.arange(watch.EVERY_S, seconds + watch.EVERY_S, watch.EVERY_S)
	rows = np.zeros((len(checks), len(counters)), np.int64)
	params = configurator.DefaultParams()
	params.update(cameraMake="fake", cameraTrigger="Line3", videoFolder=str(folder), frameRate=frame_rate,
		recTimeInSec=100 * seconds, chunkLengthInSec=10, displayFrameRate=0, writeQueueMaxSec="None", serialPort="COM3")
	for c, (name, stamps) in enumerate(cameras.items()):
		status.Set(counters, c)
		at = slice(c * status.WIDTH, (c + 1) * status.WIDTH)
		done = [0]

		def Tick(t, at=at, done=done):
			while done[0] < len(checks) and checks[done[0]] < t:
				rows[done[0], at] = counters[at]
				done[0] += 1
		stop = deque([], 1)
		monkeypatch.setattr(unicam, "ImportCam", lambda make, params=None, cam=FromStamps(stamps, sim, stop, Tick): cam)
		unicam.GrabFrames(dict(params, cameraName=name, n_cam=c), deque([], 1), stop, deque([], 1))
		Tick(np.inf)

	channel = Capture()
	sim.now = START_S
	w = watch.Watch(params, {"serial": types.SimpleNamespace(in_waiting=0)}, types.SimpleNamespace(names=list(cameras),
		failures={}), counters, folder=str(folder), notifier=notify.Notifier("Test rig", channels=[channel],
		clock=lambda: sim.now, background=False, say=lambda t: None), clock=lambda: sim.now,
		disk_usage=lambda path: types.SimpleNamespace(free=500e9), sysfs_root=str(tmp_path / "nosys"),
		say=lambda t: None, port_gone=lambda port: None)
	w.started, w.startedAt = sim.now, watch.Wall()
	w.Begun()
	for t, row in zip(checks, rows):
		sim.now = START_S + t
		counters[:] = [int(x) for x in row]
		w.Check()
	w.Stop()
	return folder, w, [t.split("*Test rig*: ", 1)[1] for t in channel.texts]


def pulses(seconds, hz=TRIGGER_HZ, pause=(0, 0)):
	# The times of frames at hz over so many seconds, with none over the pause (its start and end, s) but each on its beat
	t = np.arange(int(seconds * hz)) / hz
	return t[(t <= pause[0]) | (t >= pause[1])]


def slow(seconds, pause=(0, 0)):
	# A camera that starts a frame as soon as it is done with the last, once the trigger runs
	before = np.arange(int(pause[0] * SLOW_HZ) + 1) / SLOW_HZ
	return np.concatenate([before, np.arange(pause[1], seconds, 1 / SLOW_HZ)]) if pause[1] else \
		np.arange(int(seconds * SLOW_HZ)) / SLOW_HZ


def test_a_slow_camera_from_its_frames_to_the_card(tmp_path, monkeypatch):
	folder, w, sent = record(tmp_path, monkeypatch, {"Camera0": pulses(60), "Camera1": slow(60), "Camera2": pulses(60),
		"Camera3": pulses(60)}, 60)
	# The watch: one alert, in the first 10 s, naming the camera and both rates; and the end says it
	assert len(sent) == 3 and re.match(r"Camera1: 27\.\d frames/s for the last 6 s, while the triggered cameras that keep "
		r"up made (39\.[89]|40\.[01])\. ", sent[1]), sent
	assert sent[2].split("\n")[0].endswith(", with a camera slower than the trigger:")
	assert "\n- Camera1: 1625 frames, slower than the trigger for 56 s: 27.1 frames/s, not 40.0\n" in sent[2]
	# The card, from the files alone
	s = endsummary.Summary(str(folder))
	assert s["level"] == "warn" and [x["text"] for x in s["lines"]] == [
		"All 4 cameras: every frame that came was saved (1,625 to 2,397 frames)",
		"1 of 4 cameras slower than the trigger: Camera1 27.1 of 40.0 frames/s"]
	# campy-align, as the post step runs it: the three on the trigger's timeline, and not Camera1
	state, text = post.Run(str(folder), {}, only=["align"])["align"]
	assert (state, text) == ("done", "3 of 4 cameras on the trigger's timeline (alignment.json, aligned.csv); not on it, "
		"at a rate of its own: Camera1 (27.1 frames/s, the trigger 40.0)")
	cameras = json.loads((folder / "alignment.json").read_text())["cameras"]
	assert [cameras["Camera{}".format(c)]["aligned"] for c in range(4)] == [True, False, True, True]
	assert cameras["Camera1"]["warnings"] == ["1624 steps between frames are not a whole number of trigger periods",
		"ran at 27.09 frames/s, and the trigger at 39.96: its frames are not of the trigger's pulses, so it is not "
		"aligned (no aligned.csv)"]
	assert cameras["Camera1"]["frames_per_s"] == 27.09 and cameras["Camera1"]["frames"] == 1625
	assert not (folder / "Camera1" / "aligned.csv").exists() and (folder / "Camera0" / "aligned.csv").exists()


def test_a_pause_after_the_first_frame_blames_no_camera(tmp_path, monkeypatch):
	# The trigger's first pulse, 1.2 s without one, and then the recording: 47 pulses of the trigger's, 32 of Camera1's
	pause = (0.001, 1.2)
	folder, w, sent = record(tmp_path, monkeypatch, {"Camera0": pulses(40, pause=pause), "Camera1": slow(40, pause),
		"Camera2": pulses(40, pause=pause), "Camera3": pulses(40, pause=pause)}, 40)
	assert sent[1].startswith("The trigger paused: all 4 cameras got no frame for the same 47 pulses ("), sent[1]
	assert sent[2].startswith("Camera1: 2") and "slower than the trigger" in sent[2] and len(sent) == 4
	assert "that the other cameras got" not in "\n".join(sent) and "the other cameras got" not in sent[3]
	# campy-align goes by the cameras that keep up, too
	summary = align.Run(str(folder), log=lambda t: None)
	assert [(p["first_trigger"], p["triggers"]) for p in summary["trigger_pauses"]] == [(2, 47)]
	assert [summary["cameras"][n].get("missed_by_camera") for n in ("Camera0", "Camera1", "Camera2")] == [0, None, 0]


def test_pulses_missed_early_are_still_on_the_card(tmp_path, monkeypatch):
	# 3 frames lost 15 s in: the alert is over after 2 minutes, and the card said "every frame saved"
	t = pulses(180, 20)
	folder, w, sent = record(tmp_path, monkeypatch, {"Camera0": t, "Camera1": np.delete(t, [300, 301, 302]), "Camera2": t},
		180, frame_rate=20)
	assert [("missed" in x, "resolved" in x) for x in sent[1:3]] == [(False, False), (True, True)] and len(sent) == 4
	s = endsummary.Summary(str(folder))
	assert s["level"] == "warn" and [x["text"] for x in s["lines"]] == [
		"All 3 cameras: every frame that came was saved (3,597 to 3,600 frames)",
		"1 of 3 cameras missed trigger pulses that the others got: Camera1 3"]


def test_cameras_that_keep_up_say_nothing(tmp_path, monkeypatch):
	t = pulses(60)
	folder, w, sent = record(tmp_path, monkeypatch, {"Camera0": t, "Camera1": t * (1 + 80e-6), "Camera2": t}, 60)
	assert len(sent) == 2 and sent[1].split("\n")[0].endswith("ended after 1 min:")
	assert endsummary.Summary(str(folder)) == {"level": "ok", "cameras": 3, "lines": [{"level": "ok",
		"text": "All 3 cameras: every frame saved (2,397 frames each)"}]}
	assert all(c["aligned"] for c in align.Run(str(folder), log=lambda t: None)["cameras"].values())


@pytest.mark.parametrize("hz", [40.0, 36.0])
def test_the_grab_loop_says_each_cameras_frame_period(tmp_path, monkeypatch, hz):
	# What the watch tells a slow camera's own count of a pause by (status.Camera.Period), from its first 31 frames on
	folder, w, sent = record(tmp_path, monkeypatch, {"Camera0": np.arange(40) / hz}, 2)
	assert w.counters.Row(0)["periodNs"] == pytest.approx(1e9 / hz, abs=2)
	with open(folder / "Camera0" / "metadata.csv", newline="") as f:
		assert dict(csv.reader(f))["totalFrames"] == "40"
