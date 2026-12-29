"""
What a Basler camera loses before its frames reach campy (failed grabs, frames its block ID skipped), the launch check
of its exposure against the trigger period, and its frames' times, against a stand-in for pypylon. The stand-in does
what pypylon's own documentation and pylon's emulated camera say; tests/test_basler_emulator.py runs the same module
on that camera.
"""

import csv
import importlib
import os
import sys
import time
import types
from collections import deque

import numpy as np
import pytest

from campy import configurator, endsummary, frametimes, preflight
from campy.cameras import unicam

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INVALID = 2**64 - 1 # UINT64_MAX
OK, WARN, FAIL = preflight.OK, preflight.WARN, preflight.FAIL


class Missing(Exception):
	pass


class Grab:
	"""
	A grab result. ok False: as pylon's emulated camera gives a failed one, with a buffer that .Array reads without an
	error. pulse: the trigger pulse it came on (default: its block ID), its timestamp at 40 fps.
	"""
	def __init__(self, block_id, ok=True, pulse=None, code=0xE1000014, why="The buffer was incompletely grabbed."):
		self.block_id, self.ok, self.code, self.why = block_id, ok, code, why
		pulse = block_id if pulse is None else pulse
		self.Array = np.full((4, 4), pulse % 251 if ok else 255, dtype=np.uint8)
		self.TimeStamp = 1_000_000_000 + pulse * 25_000_000 # ns
		self.released = 0
		self.context = 0 # the camera's, attached as pylon hands the result over

	def GetCameraContext(self):
		return self.context

	def GrabSucceeded(self):
		return self.ok

	def GetErrorCode(self):
		return self.code

	def GetErrorDescription(self):
		return self.why

	def GetBlockID(self):
		if self.block_id is None:
			raise Missing("no block ID")
		return self.block_id

	def Release(self):
		self.released += 1


def good(*block_ids):
	return [Grab(i) for i in block_ids]


class Feature:
	def __init__(self, camera, name):
		self.camera, self.name = camera, name

	def GetValue(self):
		if self.name not in self.camera.features:
			raise Missing("Cannot get value of '{}'. The parameter is not available.".format(self.name))
		return self.camera.features[self.name]

	def SetValue(self, value):
		self.camera.features[self.name] = value
		self.camera.set.append((self.name, value))


class Basler:
	"""An ace U over USB: it gives the grab results in grabs, then times out. features: what its nodes read."""
	def __init__(self, grabs=(), removed=False, **features):
		self.grabs, self.removed, self.calls, self.set = list(grabs), removed, [], []
		self.context = 0
		self.features = {"Width": 1152, "Height": 1024, "TriggerMode": "On", "ExposureAuto": "Off", "ExposureMode": "Timed",
			"ExposureTime": 2000.0, "ResultingFrameRate": 170.0, "AcquisitionFrameRateEnable": True,
			"AcquisitionFrameRate": 1000000.0, "PayloadSize": 1152 * 1024, "DeviceLinkThroughputLimitMode": "On",
			"DeviceLinkThroughputLimit": 419000000}
		self.features.update(features)
		self.features = {k: v for k, v in self.features.items() if v is not None}

	def __getattr__(self, name):
		if name[0].isupper() and name in ("Width", "Height", "TriggerMode", "AcquisitionFrameRateEnable",
				"AcquisitionFrameRate"):
			return Feature(self, name)
		raise AttributeError(name)

	def GetNode(self, name):
		return Feature(self, name)

	def SetCameraContext(self, context):
		self.context = context

	def Open(self):
		self.calls.append("Open")

	def GetNodeMap(self):
		return self

	def GetDeviceInfo(self):
		return self

	def GetModelName(self):
		return "acA1300-200um"

	def StartGrabbing(self, strategy):
		self.calls.append("StartGrabbing")

	def RetrieveResult(self, timeout, handling):
		if not self.grabs:
			raise RuntimeError("Grab timed out")
		grab = self.grabs.pop(0)
		grab.context = self.context
		return grab

	def IsCameraDeviceRemoved(self):
		return self.removed

	def StopGrabbing(self):
		self.calls.append("StopGrabbing")

	def Close(self):
		self.calls.append("Close")


@pytest.fixture
def basler(monkeypatch):
	pylon = types.ModuleType("pypylon.pylon")
	pylon.InstantCamera = lambda device: device
	pylon.TlFactory = types.SimpleNamespace(GetInstance=lambda: types.SimpleNamespace(CreateDevice=lambda info: info))
	pylon.FeaturePersistence = types.SimpleNamespace(Load=lambda path, nodemap, validate: nodemap.calls.append(
		"Load " + os.path.basename(path)))
	pylon.GrabStrategy_OneByOne, pylon.TimeoutHandling_ThrowException = "OneByOne", "ThrowException"
	genicam, package = types.ModuleType("pypylon.genicam"), types.ModuleType("pypylon")
	package.pylon, package.genicam = pylon, genicam
	for name, module in {"pypylon": package, "pypylon.pylon": pylon, "pypylon.genicam": genicam}.items():
		monkeypatch.setitem(sys.modules, name, module)
	monkeypatch.delitem(sys.modules, "campy.cameras.basler", raising=False)
	yield importlib.import_module("campy.cameras.basler")
	sys.modules.pop("campy.cameras.basler", None)


def params(tmp_path, **values):
	p = configurator.DefaultParams()
	p.update(cameraMake="basler", cameraName="Camera0", cameraSerialNo="21900001", videoFolder=str(tmp_path), frameRate=40,
		cameraTrigger="Line3", cameraSettings=os.path.join(REPO, "configs", "mono8.pfs"), chunkLengthInSec=1,
		pixelFormatInput="gray", statusLine=False)
	p.update(values)
	return p


def record(tmp_path, camera, frames):
	"""
	unicam.GrabFrames, a camera process's camera thread, until it has this many frames: the images it queued for the
	video, frametimes.npy, and metadata.csv.
	"""
	(tmp_path / "Camera0").mkdir()
	queue = deque()
	unicam.GrabFrames(params(tmp_path, camera=camera, recTimeInSec=frames / 40), queue, deque([], 1), deque([], 1))
	with open(tmp_path / "Camera0" / "metadata.csv", newline="") as f:
		meta = {row[0]: row[1] for row in csv.reader(f) if row}
	return [int(image[0, 0]) for image in queue], np.load(tmp_path / "Camera0" / "frametimes.npy"), meta


def grab_all(basler, camera, start=True):
	"""Every grab of the camera's, as the camera thread takes them; the camera's counts, as it closes."""
	if start:
		basler.StartGrabbing(camera)
	n = 0
	while camera.grabs:
		try:
			basler.ReleaseFrame(basler.GrabFrame(camera, n))
			n += 1
		except basler.GrabFailed:
			pass
	return basler.Counts(camera)


# ------------------------------------------------------------------ failed grabs

def test_a_failed_grab_is_left_out_counted_and_named(basler, tmp_path, capsys):
	# Before, the failed grab's buffer (255 here) was saved as the video's 6th frame, without a word
	failed = Grab(5, ok=False)
	grabs = good(*range(5)) + [failed] + good(*range(6, 11))
	images, times, meta = record(tmp_path, Basler(grabs), 10)
	assert images == [0, 1, 2, 3, 4, 6, 7, 8, 9, 10] # every good frame, and only those
	# frametimes.npy has the video's frames, one row each, with each frame's own timestamp
	assert times[0].tolist() == list(range(1, 11))
	assert np.rint(times[1] / 0.025).astype(int).tolist() == images
	assert failed.released == 1
	assert (meta["baslerFramesIncomplete"], meta["baslerFramesLost"]) == ("1", "1") # as flirFramesLost: it is among them
	assert (meta["framesWritten"], meta["totalFrames"]) == ("10", "10")
	out = capsys.readouterr().out
	assert "Camera0: a frame arrived incomplete (pylon error 0xE1000014: The buffer was incompletely grabbed). Left out " \
		"1 incomplete frames so far (latest: after frame 5).\n" in out
	assert "Camera0: the camera's block ID skipped 1 frames: they were lost before reaching campy. 1 arrived incomplete " \
		"and were left out (errors on its USB or network link?).\n" in out


def test_failed_grabs_are_in_the_panels_summary(basler, tmp_path):
	# From the metadata.csv the recording wrote
	record(tmp_path, Basler(good(0, 1) + [Grab(2, ok=False), Grab(3, ok=False)] + good(4, 7)), 4)
	said = [line["text"] for line in endsummary.Summary(str(tmp_path))["lines"]]
	assert "1 of 1 camera lost frames before they reached campy (baslerFramesLost): Camera0 4" in said
	assert "1 of 1 camera had frames that arrived incomplete, left out: Camera0 2" in said


def test_failed_grabs_are_said_at_most_every_5_s(basler, monkeypatch, capsys):
	clock = [100.0, 101.0, 104.9, 105.0]
	monkeypatch.setattr(time, "perf_counter", lambda: clock.pop(0))
	counts = grab_all(basler, Basler([Grab(i, ok=False) for i in range(4)]))
	assert counts.incomplete == 4 and not counts.counted
	out = capsys.readouterr().out.splitlines()
	assert len(out) == 2 and "Left out 1 incomplete" in out[0] and "Left out 4 incomplete" in out[1]


def test_a_failed_grab_of_a_removed_camera_ends_its_recording(basler):
	failed = Grab(0, ok=False, why="Device has been removed")
	with pytest.raises(unicam.CameraLost, match="pylon says the camera was removed: .*Device has been removed"):
		basler.GrabFrame(Basler([failed], removed=True), 0)
	assert failed.released == 1


def test_no_grab_result_is_no_frame(basler):
	# pylon that is no longer grabbing gives an empty result at once, whose GrabSucceeded raises: not a failed grab
	empty = Grab(0)
	empty.GrabSucceeded = lambda: (_ for _ in ()).throw(RuntimeError("No grab result data is referenced."))
	camera = Basler([empty])
	with pytest.raises(RuntimeError, match="No grab result data"):
		basler.GrabFrame(camera, 0)
	assert empty.released == 1 and basler.Counts(camera).incomplete == 0


# ------------------------------------------------------------------ block IDs

@pytest.mark.parametrize("block_ids, lost", [
	((0, 1, 2, 3), 0), # USB: from 0
	((1, 2, 3, 4), 0), # GigE: from 1
	((0, 1, 5, 6), 3),
	((1, 2, 4, 5, 8), 3),
	((65533, 65534, 65535, 1, 2), 0), # GigE, 16 bits: 1 comes after 65535
	((65533, 65534, 3, 4), 3), # 65535, 1 and 2 lost across the wrap
	((65534, 65535, 65536, 65538), 1), # 64 bits: no wrap there
	((65534, 65535, 0, 1, 3), 1), # a 0 after it: nothing is counted across it
	((500, 501, 0, 1, 3), 1), # started over, away from the wrap: not 65,034 lost
	((40000, 40001, 1, 2), 0),
	((1, 2, INVALID, 9, 10, 12), 1), # an invalid one breaks the count
	((1, 2, None, 9, 10), 0),
])
def test_frames_the_block_id_skipped(basler, block_ids, lost):
	counts = grab_all(basler, Basler([Grab(i, pulse=n) for n, i in enumerate(block_ids)]))
	assert (counts.lost, counts.counted) == (lost, True)


@pytest.mark.parametrize("block_id", [0, INVALID, None])
def test_a_camera_without_block_ids_has_no_count(basler, tmp_path, capsys, block_id):
	images, _, meta = record(tmp_path, Basler([Grab(block_id, pulse=n) for n in range(5)]), 5)
	assert images == [0, 1, 2, 3, 4]
	assert "baslerFramesLost" not in meta and meta["baslerFramesIncomplete"] == "0"
	assert "lost before reaching campy" not in capsys.readouterr().out


def test_a_new_start_of_grabbing_loses_nothing(basler):
	camera = Basler(good(1, 2, 3))
	grab_all(basler, camera)
	camera.grabs = good(7, 8, 10) # a model that counts on across it
	assert grab_all(basler, camera).lost == 1 # 9


def test_a_gap_is_said_and_the_frames_that_came_are_kept(basler, tmp_path, capsys):
	images, times, meta = record(tmp_path, Basler(good(1, 2, 3, 6, 7)), 5)
	assert images == [1, 2, 3, 6, 7] and times.shape == (2, 5)
	assert meta["baslerFramesLost"] == "2"
	assert "Camera0: the camera's block ID skipped 2 frames: they were lost before reaching campy (its USB or network " \
		"link too slow for this frame size and rate?).\n" in capsys.readouterr().out


def test_an_ignored_trigger_leaves_no_gap_but_a_step_in_time(basler, tmp_path):
	# Pulse 35 made no frame: the block IDs go on without it, and only the timestamps tell
	pulses = [n for n in range(41) if n != 35]
	images, times, meta = record(tmp_path, Basler([Grab(i, pulse=n) for i, n in enumerate(pulses)]), 40)
	assert images == pulses and meta["baslerFramesLost"] == "0"
	gaps = frametimes.TriggerGaps()
	for number, stamp in times.T:
		gaps.Add(stamp, int(number))
	assert (gaps.missed, gaps.frame) == (1, 36)


# ------------------------------------------------------------------ exposure against the trigger period

def check(tmp_path, camera, **values):
	"""preflight's camera check, on this Basler as the launch check opens it: its (status, text)."""
	p = params(tmp_path, **values)
	report = preflight.Report()
	systems = {"basler": {"deviceList": [camera], "serials": ["21900001"]}}
	preflight.CheckFrameRate([dict(p, cameraSelection=0)], report, lambda cam: preflight.CameraLimits(systems, cam))
	[(status, _, text)] = report.lines
	assert camera.calls == ["Open", "Load mono8.pfs", "Close"]
	return status, text


def test_a_short_exposure_fits(basler, tmp_path):
	assert check(tmp_path, Basler()) == (OK, "Camera0 (21900001): up to 170.0 fps with campy's settings; frameRate 40")


@pytest.mark.parametrize("resulting", ["BslResultingAcquisitionFrameRate", "ResultingFrameRate", "ResultingFrameRateAbs",
	None])
def test_an_exposure_longer_than_the_trigger_period_stops_the_recording(basler, tmp_path, resulting):
	# Whatever the model calls its frame rate estimate, and with none
	features = {"ResultingFrameRate": None}
	if resulting:
		features[resulting] = 33.0
	status, text = check(tmp_path, Basler(ExposureTime=30000.0, **features))
	assert status == FAIL
	assert text == "Camera0 (21900001) can run at only {} fps with campy's settings, below frameRate 40: its exposure, " \
		"30000 us (ExposureTime in mono8.pfs), is longer than a frame at 40 fps (25000 us). It ignores a trigger that " \
		"comes before it is ready for the next frame.".format("33.0" if resulting else "33.3")


def test_an_exposure_that_fits_only_without_its_readout(basler, tmp_path):
	status, text = check(tmp_path, Basler(ExposureTime=None, ExposureTimeAbs=20000.0, ResultingFrameRate=35.0))
	assert status == FAIL
	assert "below frameRate 40: its exposure, 20000 us (ExposureTime in mono8.pfs), and the readout and sending of a " \
		"1152x1024 frame take longer than a frame at 40 fps (25000 us)." in text


def test_an_estimate_that_leaves_the_exposure_out(basler, tmp_path):
	# As pylon's emulated camera's does: 100 fps at any exposure
	assert check(tmp_path, Basler(ExposureTime=50000.0, ResultingFrameRate=100.0))[1].startswith(
		"Camera0 (21900001) can run at only 20.0 fps")


def test_a_camera_that_gives_no_estimate(basler, tmp_path):
	assert check(tmp_path, Basler(ResultingFrameRate=None)) == (WARN,
		"Camera0 (21900001): could not read the highest frame rate it can run at")


def test_the_link_and_the_frame_rate_cap_are_named(basler, tmp_path):
	status, text = check(tmp_path, Basler(ResultingFrameRate=16.9, DeviceLinkThroughputLimit=20000000))
	assert status == FAIL and "DeviceLinkThroughputLimit" in text and "Raise it in mono8.pfs." in text
	assert "cameraLinkLimitMBps" not in text # FLIR's setting
	status, text = check(tmp_path, Basler(ResultingFrameRate=30.0, AcquisitionFrameRate=30.0))
	assert status == FAIL and "AcquisitionFrameRate caps it at 30.0 fps" in text


@pytest.mark.parametrize("most, status, said", [(20000.0, OK, ""), (100000.0, WARN, "to 100000 us"),
	(None, WARN, "to a limit campy can't read")])
def test_an_automatic_exposure_that_can_outgrow_the_trigger(basler, tmp_path, most, status, said):
	found, text = check(tmp_path, Basler(ExposureAuto="Continuous", AutoExposureTimeUpperLimit=most))
	assert found == status and said in text and ("ExposureAuto Continuous" in text) == (status == WARN)


def test_an_exposure_set_by_the_pulse_is_not_judged_by_exposuretime(basler, tmp_path):
	status, text = check(tmp_path, Basler(ExposureMode="TriggerWidth", ExposureTime=50000.0))
	assert status == WARN and "ExposureMode TriggerWidth" in text


def test_a_free_running_camera_is_read_without_campys_cap(basler, tmp_path):
	# Its estimate at campy's cap can read 39.999, below frameRate 40
	class Capped(Basler):
		def GetNode(self, name):
			if name == "ResultingFrameRate" and self.features["AcquisitionFrameRateEnable"]:
				self.features[name] = 39.999
			return super().GetNode(name)
	camera = Capped()
	assert check(tmp_path, camera, cameraTrigger="Software")[0] == OK
	assert camera.features["AcquisitionFrameRateEnable"] is True # as campy left it


# ------------------------------------------------------------------ frame times

def ticks(frequency, *pulses):
	"""Grabs whose timestamps count this many ticks per second, one per pulse at 40 fps."""
	grabs = [Grab(n + 1, pulse=n) for n in pulses]
	for grab, n in zip(grabs, pulses):
		grab.TimeStamp = frequency + n * frequency // 40
	return grabs


@pytest.mark.parametrize("frequency", [125_000_000, 1_000_000_000])
def test_a_gige_cameras_frame_times_are_in_seconds(basler, tmp_path, capsys, frequency):
	# A first-generation ace GigE camera's clock ticks every 8 ns, and every 1 ns with PTP. Read as ns, 8 ns ticks gave
	# frames 3.1 ms apart at 40 fps, and an end line that said 320 fps
	camera = Basler(ticks(frequency, *range(12)), GevTimestampTickFrequency=frequency)
	_, times, meta = record(tmp_path, camera, 12)
	assert np.allclose(times[1], np.arange(12) / 40, rtol=0, atol=1e-9)
	assert float(meta["totalTime"]) == pytest.approx(11 / 40) and meta["timestampTickFrequency"] == str(frequency)
	assert "Camera0 saved 12 frames at 40 fps." in capsys.readouterr().out


@pytest.mark.parametrize("says", [None, 0])
def test_a_camera_that_does_not_give_its_tick_counts_ns(basler, tmp_path, says):
	# A USB camera has no such feature: its times are what they were, to the last bit
	grabs = ticks(1_000_000_000, *range(12))
	stamps = np.array([grab.TimeStamp * 1e-9 for grab in grabs])
	_, times, meta = record(tmp_path, Basler(grabs, GevTimestampTickFrequency=says), 12)
	assert np.array_equal(times[1], stamps - stamps[0]) and "timestampTickFrequency" not in meta


def test_two_open_cameras_keep_their_own_ticks(basler, tmp_path):
	# campy-aim opens every camera in one process
	stamps = []
	for frequency in (125_000_000, 1_000_000_000):
		camera = Basler(ticks(frequency, 4), GevTimestampTickFrequency=frequency)
		opened, _ = basler.OpenCamera(params(tmp_path, camera=camera))
		stamps.append(opened)
	assert [basler.GetTimeStamp(basler.GrabFrame(camera, 0)) for camera in stamps] == pytest.approx([1.1, 1.1])
