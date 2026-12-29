"""
FLIR cameras through Aravis (flirBackend "aravis"): campy's side, campy/cameras/flir_aravis.py, over the
aravis-cameras library, against a stand-in for Aravis's Python bindings (gi.repository.Aravis) and its cameras.
The library's own tests (github.com/olinesn/aravis-cameras) cover its parts in detail, and the real Aravis
against its fake camera; the real cameras were tested by hand (docs/flir.md, "Aravis instead of Spinnaker").
"""

import importlib
import os
import sys
import types

import numpy as np
import pytest

from aravis_cameras import camera as arv_camera
from aravis_cameras import devices as arv_devices
from aravis_cameras import library as arv_library

from campy import manifest
from campy.cameras import unicam

SUCCESS, MISSING_PACKETS = "success", "missing-packets"


class Status:
	def __init__(self, nick):
		self.value_nick = nick

	def __eq__(self, other):
		return isinstance(other, Status) and other.value_nick == self.value_nick

	def __hash__(self):
		return hash(self.value_nick)


class Node:
	def __init__(self, device, name):
		self.device, self.name = device, name

	def is_available(self):
		return True

	def get_value_as_string(self):
		return str(self.device.features[self.name])


class Device:
	"""A camera's features, as names and values; bounds for the numbers. answers: whether register reads work."""

	def __init__(self, **features):
		self.features = dict(features)
		self.bounds = {"ExposureTime": (10.0, 30e6), "Gain": (0.0, 47.0), "Gamma": (0.25, 4.0),
			"AcquisitionFrameRate": (1.0, 170.0), "DeviceLinkThroughputLimit": (2_000_000, 500_000_000)}
		self.written = [] # (name, value), in order
		self.answers = True
		self.lost = None

	def get_feature(self, name):
		return Node(self, name) if name in self.features else None

	def connect(self, signal, callback):
		assert signal == "control-lost"
		self.lost = callback

	def _set(self, name, value):
		self.written.append((name, value))
		self.features[name] = value

	set_string_feature_value = set_integer_feature_value = set_float_feature_value = _set
	set_boolean_feature_value = _set

	def _get(self, name):
		if not self.answers:
			raise RuntimeError("timeout")
		return self.features[name]

	get_string_feature_value = get_integer_feature_value = get_float_feature_value = _get
	get_boolean_feature_value = _get

	def get_float_feature_bounds(self, name):
		return self.bounds[name]

	get_integer_feature_bounds = get_float_feature_bounds


class Buffer:
	def __init__(self, frame_id=0, status=SUCCESS, timestamp=0, data=b""):
		self.frame_id, self.status, self.timestamp, self.data = frame_id, Status(status), timestamp, data

	@staticmethod
	def new_allocate(size):
		return Buffer(data=bytes(size))

	def get_status(self):
		return self.status

	def get_frame_id(self):
		return self.frame_id

	def get_timestamp(self):
		return self.timestamp

	def get_data(self):
		return self.data


class Stream:
	def __init__(self):
		self.queue, self.pushed = [], []

	def push_buffer(self, buffer):
		self.pushed.append(buffer)

	def timeout_pop_buffer(self, us):
		return self.queue.pop(0) if self.queue else None

	def get_statistics(self):
		return (len(self.pushed), 0, 0)


class Camera:
	def __init__(self, device):
		self.device, self.stream = device, None
		self.chunks, self.acquiring = None, False

	def get_device(self):
		return self.device

	def get_model_name(self):
		return "Blackfly S BFS-U3-13Y3M"

	def set_chunks(self, chunks):
		self.chunks = chunks

	def create_stream(self, callback, data):
		self.stream = Stream()
		return self.stream

	def get_payload(self):
		return self.device.features["PayloadSize"]

	def start_acquisition(self):
		self.acquiring = True

	def stop_acquisition(self):
		self.acquiring = False


def blackfly(**changes):
	# A Blackfly S BFS-U3-13Y3M as it powers on
	features = dict(WidthMax=1280, HeightMax=1024, Width=1280, Height=1024, OffsetX=0, OffsetY=0,
		PixelFormat="Mono8", ExposureAuto="Continuous", ExposureTime=5000.0, GainAuto="Continuous", Gain=0.0,
		GammaEnable=False, Gamma=1.0, TriggerMode="Off", TriggerSelector="FrameStart", TriggerSource="Line0",
		TriggerActivation="RisingEdge", TriggerOverlap="Off", AcquisitionMode="Continuous",
		AcquisitionFrameRateEnable=False, AcquisitionFrameRate=60.0, AcquisitionResultingFrameRate=170.2,
		DeviceLinkThroughputLimit=380_000_000, PayloadSize=1280 * 1024 + 52, DeviceUptime=100,
		DeviceFirmwareVersion="1808.0.120.0", ChunkModeActive=False)
	features.update(changes)
	return Device(**features)


class FakeAravis(types.ModuleType):
	"""gi.repository.Aravis: devices is a list of (id, vendor, USB serial, Device)."""

	BufferStatus = types.SimpleNamespace(SUCCESS=Status(SUCCESS))
	Buffer = Buffer

	def __init__(self, devices):
		super().__init__("Aravis")
		self.devices = devices
		self.updates = 0
		self.hidden = {} # device ID -> listings it is missing from (another process has it open, on Windows)
		self.fail_opens = 0 # opens that fail first ("USB device with GUID ... not found")
		self.opens = 0
		this = self

		class CameraClass:
			@staticmethod
			def new(device_id):
				this.opens += 1
				if this.fail_opens > 0:
					this.fail_opens -= 1
					raise RuntimeError("arv-device-error-quark: USB device with GUID {} not found (6)".format(device_id))
				for d in this.devices:
					if d[0] == device_id:
						return Camera(d[3])
				raise RuntimeError("no device " + device_id)
		self.Camera = CameraClass

	@property
	def listed(self):
		return [d for d in self.devices if self.hidden.get(d[0], 0) <= 0]

	def update_device_list(self):
		self.updates += 1
		for device_id in list(self.hidden):
			self.hidden[device_id] -= 1

	def get_n_devices(self):
		return len(self.listed)

	def get_device_id(self, i):
		return self.listed[i][0]

	def get_device_vendor(self, i):
		return self.listed[i][1]

	def get_device_serial_nbr(self, i):
		return self.listed[i][2]

	def get_device_protocol(self, i):
		return "USB3Vision"

	def get_major_version(self):
		return 0

	def get_minor_version(self):
		return 8

	def get_micro_version(self):
		return 36


# Two cameras as Aravis lists them: firmware 1808 says FLIR, firmware 1608 still says Point Grey
TOPB = ("FLIR-1E1001296512-01296512", "FLIR", "01296512") # 19490066
TOPC = ("Point Grey Research-1E100122D84A-0122D84A", "Point Grey Research", "0122D84A") # 19060810


@pytest.fixture
def aravis(monkeypatch):
	fake = FakeAravis([TOPB + (blackfly(),), TOPC + (blackfly(DeviceFirmwareVersion="1608.0.47.0"),)])
	arv_library.use(fake) # aravis-cameras uses the stand-in as Aravis
	arv_devices.seen.clear()
	monkeypatch.setattr(arv_devices, "LIST_GAP_S", 0.0)
	monkeypatch.delenv("CAMPY_ARAVIS_DEVICES", raising=False)
	from campy.cameras import flir_aravis as module
	yield module, fake
	arv_library.use(None)
	arv_devices.seen.clear()
	os.environ.pop("CAMPY_ARAVIS_DEVICES", None) # set by GetDeviceList in the main process


def params(**values):
	p = {"cameraName": "Camera0", "cameraMake": "flir", "flirBackend": "aravis", "frameWidth": 1280,
		"frameHeight": 1024, "frameRate": 60, "pixelFormatInput": "gray", "cameraExposureTimeInUs": 2000,
		"cameraGain": 5, "cameraTrigger": "Line3", "bufferSize": 10, "cameraLinkLimitMBps": "auto"}
	p.update(values)
	return p


# ------------------------------------------------------------------ which library

def test_flir_backend_is_spinnaker_unless_the_config_says_aravis():
	assert unicam.FlirBackend(None) == "spinnaker"
	assert unicam.FlirBackend({}) == "spinnaker"
	assert unicam.FlirBackend({"flirBackend": "spinnaker"}) == "spinnaker"
	assert unicam.FlirBackend({"flirBackend": "Aravis "}) == "aravis"
	assert unicam.FlirBackend({"flirBackend": "something else"}) == "spinnaker"


def test_import_cam_gives_the_aravis_module_for_flir_with_flir_backend_aravis(aravis):
	module, _ = aravis
	assert unicam.ImportCam("flir", {"flirBackend": "aravis"}) is module
	from campy.cameras import emu
	assert unicam.ImportCam("emu", {"flirBackend": "aravis"}) is emu


def test_without_aravis_installed_the_error_says_how_to_install_it(monkeypatch):
	from campy.cameras import flir_aravis
	arv_library.use(None)
	monkeypatch.setitem(sys.modules, "gi", None) # import gi fails
	with pytest.raises(ImportError, match="flirBackend .aravis.: .*gir1.2-aravis-0.8"):
		flir_aravis.LoadSystem({})


def test_without_the_aravis_cameras_package_the_error_says_how_to_install_it(monkeypatch):
	monkeypatch.setitem(sys.modules, "aravis_cameras", None) # not installed
	monkeypatch.delitem(sys.modules, "campy.cameras.flir_aravis", raising=False)
	with pytest.raises(ImportError, match="needs the aravis-cameras package: pip install"):
		importlib.import_module("campy.cameras.flir_aravis")
	sys.modules.pop("campy.cameras.flir_aravis", None)


# ------------------------------------------------------------------ finding cameras

def test_serial_numbers_are_flirs_decimal_ones_on_both_firmwares(aravis):
	module, fake = aravis
	devices = module.GetDeviceList(module.LoadSystem({}))
	assert devices == [TOPB[0], TOPC[0]]
	# Aravis gives the USB serial (hex); campy and Spinnaker use the decimal number. Firmware 1608 says Point Grey.
	assert [module.GetSerialNumber(d) for d in devices] == ["19490066", "19060810"]
	assert module.Find("19060810") == TOPC[0]
	assert module.Find("12345") is None


def test_a_camera_missing_from_one_listing_is_still_found(aravis):
	# On Windows a camera another process has open that moment is missing from a listing (WinUSB): campy's camera
	# processes list the cameras together as they start, and one left out of its own process's list exited
	module, fake = aravis
	fake.hidden[TOPC[0]] = 2 # missing from the first two listings
	assert module.GetDeviceList(module.LoadSystem({})) == [TOPB[0], TOPC[0]]
	assert module.GetSerialNumber(TOPC[0]) == "19060810"
	assert fake.updates >= 3 + arv_devices.LIST_QUIET - 1 # listed until nothing new came twice in a row


def test_one_listing_does_when_it_has_every_camera_the_config_asks_for(aravis):
	# Each listing through WinUSB takes about 1 s; listing until two in a row added nothing held the start by 3.7 s
	module, fake = aravis
	system = module.LoadSystem({"cameraSerials": [19490066, "19060810"], "cameraMake": "flir"})
	assert module.GetDeviceList(system) == [TOPB[0], TOPC[0]]
	assert fake.updates == 1
	# A FLIR camera named by the USB serial Aravis gives (hex) is found as well
	fake.updates = 0
	assert module.GetDeviceList(module.LoadSystem({"cameraSerials": "0122D84A"})) == [TOPB[0], TOPC[0]]
	assert fake.updates == 1


def test_a_camera_the_config_asks_for_missing_from_the_first_listing_is_listed_for_again(aravis):
	module, fake = aravis
	fake.hidden[TOPC[0]] = 2 # another process had it open at the first listing (each listing counts it down first)
	system = module.LoadSystem({"cameraSerials": [19490066, 19060810]})
	assert module.GetDeviceList(system) == [TOPB[0], TOPC[0]]
	assert fake.updates >= 1 + arv_devices.LIST_QUIET
	# A camera that isn't there at all: listed for as before, and the cameras that are there are given
	fake.updates = 0
	assert module.GetDeviceList(module.LoadSystem({"cameraSerials": [19490066, 12345]})) == [TOPB[0], TOPC[0]]
	assert fake.updates >= 1 + arv_devices.LIST_QUIET


def test_only_the_flir_cameras_serials_count_and_without_any_it_lists_as_before(aravis):
	module, fake = aravis
	system = module.LoadSystem({"cameraSerials": [19490066, "emu1"], "cameraMake": ["flir", "emu"]})
	assert system.wanted == ["19490066"]
	assert module.GetDeviceList(system) == [TOPB[0], TOPC[0]]
	assert fake.updates == 1
	fake.updates = 0
	assert module.WantedSerials({"cameraSerials": None}) == []
	assert module.GetDeviceList(module.LoadSystem({"numCams": 2})) == [TOPB[0], TOPC[0]]
	assert fake.updates >= 1 + arv_devices.LIST_QUIET


def test_camera_processes_take_the_main_processs_list(aravis, monkeypatch):
	# On Windows a camera another process has open is missing from every listing while it stays open: a camera
	# process that listed after the others had opened theirs never found them (and stopped, "missing")
	module, fake = aravis
	monkeypatch.delenv(module.DEVICES_ENV, raising=False)
	assert module.GetDeviceList(module.LoadSystem({})) == [TOPB[0], TOPC[0]] # the main process lists
	listed = fake.updates
	# A camera process, after the other cameras were opened: none would be listed now
	monkeypatch.setattr(module.mp, "current_process", lambda: type("P", (), {"name": "Process-2"})())
	arv_devices.seen.clear()
	fake.hidden = {TOPB[0]: 99, TOPC[0]: 99}
	assert module.GetDeviceList(module.LoadSystem({})) == [TOPB[0], TOPC[0]]
	assert fake.updates == listed # it didn't list again
	assert [module.GetSerialNumber(d) for d in (TOPB[0], TOPC[0])] == ["19490066", "19060810"]
	fake.hidden = {}
	camera, cam = open_camera(module) # and opens its own camera by its ID
	assert cam["settingsConfig"] is True


def test_opening_is_tried_again_while_another_process_has_it(aravis):
	module, fake = aravis
	fake.fail_opens = 3
	camera, cam = open_camera(module)
	assert cam["settingsConfig"] is True and fake.opens == 4


def test_another_makers_serial_is_left_as_it_is(aravis):
	module, fake = aravis
	fake.devices.append(("Basler-40012345", "Basler", "40012345", blackfly()))
	assert module.GetSerialNumber("Basler-40012345") == "40012345"


def test_the_system_says_its_aravis_version_for_the_recordings_metadata(aravis):
	module, _ = aravis
	system = module.LoadSystem({})
	assert (system.library, system.version) == ("aravis", "0.8.36")
	assert manifest.SdkVersions({"flir": {"system": system}}) == {"aravis": "0.8.36"}


# ------------------------------------------------------------------ settings

def open_camera(module, **values):
	return module.OpenCamera(params(camera=TOPB[0], **values))


def test_it_opens_and_makes_campys_settings(aravis):
	module, fake = aravis
	camera, cam = open_camera(module, frameWidth=1024, frameHeight=800)
	f = camera.dev.features
	assert cam["settingsConfig"] is True
	assert (cam["cameraModel"], cam["cameraFirmware"], cam["cameraBackend"]) == (
		"Blackfly S BFS-U3-13Y3M", "1808.0.120.0", "aravis")
	# Frame size: centred, offsets on multiples of 4
	assert (f["Width"], f["Height"], f["OffsetX"], f["OffsetY"]) == (1024, 800, 128, 112)
	assert (f["ExposureAuto"], f["ExposureTime"], f["GainAuto"], f["Gain"]) == ("Off", 2000.0, "Off", 5.0)
	assert cam["exposureTimeInUs"] == 2000.0 # into metadata.csv, for campy-align
	assert f["PixelFormat"] == "Mono8"
	assert camera.arv.chunks == "FrameID,Timestamp"
	# Triggered: no frame-rate cap, and the trigger set last (TriggerMode On locks the rest)
	assert f["AcquisitionFrameRateEnable"] is False
	assert (f["TriggerSource"], f["TriggerActivation"], f["TriggerOverlap"], f["TriggerMode"]) == (
		"Line3", "RisingEdge", "ReadOut", "On")
	assert camera.dev.written[-1] == ("TriggerMode", "On")
	assert len(camera.stream.pushed) == 10 # bufferSize buffers


def test_a_free_running_camera_is_capped_at_frame_rate(aravis):
	module, _ = aravis
	camera, _ = open_camera(module, cameraTrigger="None", frameRate=100)
	f = camera.dev.features
	assert (f["TriggerMode"], f["AcquisitionFrameRateEnable"], f["AcquisitionFrameRate"]) == ("Off", True, 100.0)
	# Put back as it closes
	device = camera.dev
	module.CloseCamera(params(), camera)
	assert device.features["AcquisitionFrameRateEnable"] is False


def test_a_link_left_at_usb_2s_limit_is_raised(aravis):
	module, fake = aravis
	fake.devices[0][3].features["DeviceLinkThroughputLimit"] = 43_000_000 # after a restart (docs/flir.md)
	camera, _ = open_camera(module, frameRate=150)
	assert camera.dev.features["DeviceLinkThroughputLimit"] == 500_000_000
	camera.restore_link_limit()
	assert camera.dev.features["DeviceLinkThroughputLimit"] == 43_000_000


def test_a_camera_it_cant_set_up_is_not_recorded_from(aravis, capsys):
	# A setting that fails is said, and the camera not opened (NotSetUp: unicam.OpenCamera then stops the recording
	# and says why). Before, it was recorded from without a stream, and its process waited for frames forever
	module, fake = aravis
	del fake.devices[0][3].features["PayloadSize"] # read for cameraLinkLimitMBps "auto"
	with pytest.raises(module.NotSetUp, match="Camera0: could not be set up through Aravis"):
		open_camera(module)
	assert "Camera0: could not set it up through Aravis: " in capsys.readouterr().out


def test_a_camera_without_a_gain_in_db_keeps_its_own(aravis, capsys):
	# As Aravis's fake camera (GainRaw only): its gain left as it is, and a cameraGain other than 0 said
	module, fake = aravis
	features = fake.devices[0][3].features
	del features["Gain"]
	features["GainRaw"] = 3
	camera, cam = open_camera(module, cameraGain=6)
	assert cam["settingsConfig"] is True and features["GainRaw"] == 3
	assert "Camera0: cameraGain 6 dB left out: this camera has no gain in dB." in capsys.readouterr().out


def test_frame_rate_limits_for_the_launch_check(aravis):
	module, _ = aravis
	limits = module.FrameRateLimits(TOPB[0], params())
	assert limits["fps"] == 170.2
	assert limits["throughputLimit"] == 380_000_000
	assert limits["frameSize"] == (1280, 1024) and limits["wantedFrameSize"] == (1280, 1024)


# ------------------------------------------------------------------ frames

def test_frames_their_ids_times_and_images(aravis, capsys):
	module, _ = aravis
	camera, _ = open_camera(module)
	payload = bytes(range(256)) * (1280 * 1024 // 256) + b"chunk data at the end"
	camera.stream.queue = [Buffer(0, timestamp=1_000_000_000, data=payload), Buffer(1, timestamp=1_016_666_667,
		data=payload), Buffer(4, timestamp=1_066_666_667, data=payload)]
	grabs = [module.GrabFrame(camera, n) for n in range(3)]
	assert [module.GetFrameID(g) for g in grabs] == [1, 2, 5] # = ChunkFrameID: the block ID + 1
	assert module.GetTimeStamp(grabs[1]) == pytest.approx(1.016666667)
	image = module.GetImageArray(grabs[0])
	assert image.shape == (1024, 1280) and image.dtype == np.uint8
	assert image[0, :4].tolist() == [0, 1, 2, 3] # the image is the payload's start; its chunk data is left out
	for g in grabs:
		module.ReleaseFrame(g)
	assert camera.lost == 2 # IDs 2 and 3 never came
	cam = params()
	module.SaveFramesLost(cam, camera)
	assert (cam["flirFramesLost"], cam["flirFramesIncomplete"]) == (2, 0)
	assert "2 frames lost before they reached campy" in capsys.readouterr().out
	# campy-aim (framesLostSaid False): counted, not said, as it skips frames by design
	cam = params(framesLostSaid=False)
	module.SaveFramesLost(cam, camera)
	assert cam["flirFramesLost"] == 2 and "lost" not in capsys.readouterr().out


def test_newest_only_hands_over_the_newest_frame_waiting_and_gives_the_older_back(aravis, capsys):
	# A camera holds the frames it can't send while every buffer is taken: they all wait at once
	module, _ = aravis
	camera, cam = open_camera(module, bufferMode="NewestOnly", bufferSize=3)
	assert "not there through Aravis" not in capsys.readouterr().out
	payload = bytes(1280 * 1024)
	camera.stream.queue = [Buffer(n, data=payload) for n in range(4)]
	pushed = len(camera.stream.pushed)
	grab = module.GrabFrame(camera, 0)
	assert module.GetFrameID(grab) == 4 # the newest of the four
	assert [b.frame_id for b in camera.stream.pushed[pushed:]] == [0, 1, 2] # the older ones back to the stream
	assert camera.lost == 0 # frames handed back aren't frames the camera lost
	module.ReleaseFrame(grab)
	# An incomplete frame among those waiting is passed over
	camera.stream.queue = [Buffer(4, data=payload), Buffer(5, status=MISSING_PACKETS), Buffer(6, data=payload)]
	grab = module.GrabFrame(camera, 0)
	assert module.GetFrameID(grab) == 7 and camera.incomplete == 1
	module.ReleaseFrame(grab)
	with pytest.raises(TimeoutError): # nothing waiting: no frame yet, as before
		module.GrabFrame(camera, 0)


def test_oldest_first_hands_over_every_frame_in_turn(aravis, capsys):
	module, _ = aravis
	camera, _ = open_camera(module, bufferMode="OldestFirst")
	camera.stream.queue = [Buffer(n, data=bytes(1280 * 1024)) for n in range(3)]
	assert [module.GetFrameID(module.GrabFrame(camera, 0)) for _ in range(3)] == [1, 2, 3]
	open_camera(module, bufferMode="NewestFirst")
	assert "bufferMode NewestFirst is not there through Aravis yet; oldest first." in capsys.readouterr().out


def test_no_frame_yet_is_a_timeout_and_a_camera_that_no_longer_answers_is_lost(aravis, monkeypatch):
	module, _ = aravis
	camera, _ = open_camera(module)
	clock = [1000.0]
	monkeypatch.setattr(arv_camera.time, "monotonic", lambda: clock[0])
	camera.last_good = camera.last_probe = clock[0]
	with pytest.raises(TimeoutError):
		module.GrabFrame(camera, 0)
	clock[0] += 1.5 # a second without frames: it is asked whether it is there; it answers
	with pytest.raises(TimeoutError):
		module.GrabFrame(camera, 0)
	camera.dev.answers = False
	clock[0] += 1.5
	with pytest.raises(unicam.CameraLost, match="does not answer"):
		module.GrabFrame(camera, 0)


def test_control_lost_is_a_lost_camera(aravis):
	module, _ = aravis
	camera, _ = open_camera(module)
	camera.dev.lost(camera.dev) # Aravis's control-lost signal: unplugged
	camera.stream.queue = [Buffer(0)]
	with pytest.raises(unicam.CameraLost, match="control-lost"):
		module.GrabFrame(camera, 0)
	assert camera.stream.pushed[-1].frame_id == 0 # the frame went back to the stream


def test_only_incomplete_frames_for_two_seconds_is_a_broken_stream(aravis, monkeypatch):
	# After a USB port reset Aravis hands back missing-packets buffers without end, never a timeout
	module, _ = aravis
	camera, _ = open_camera(module)
	clock = [50.0]
	monkeypatch.setattr(arv_camera.time, "monotonic", lambda: clock[0])
	camera.stream.queue = [Buffer(n, status=MISSING_PACKETS) for n in range(40)]
	for _ in range(20):
		with pytest.raises(module.ImageNotCompleteException):
			module.GrabFrame(camera, 0)
		clock[0] += 0.05
	clock[0] = 52.5 # 2.5 s of nothing but incomplete frames
	with pytest.raises(unicam.CameraLost, match="only incomplete frames .* still answers"):
		module.GrabFrame(camera, 0)
	# The broken stream's buffers aren't frames the camera sent
	assert camera.incomplete == 0


def test_one_incomplete_frame_is_counted_and_the_next_good_one_ends_the_streak(aravis):
	module, _ = aravis
	camera, _ = open_camera(module)
	camera.stream.queue = [Buffer(0, status=MISSING_PACKETS), Buffer(1, data=bytes(1280 * 1024))]
	with pytest.raises(module.ImageNotCompleteException):
		module.GrabFrame(camera, 0)
	module.GrabFrame(camera, 0)
	assert (camera.incomplete, camera.incomplete_since, camera.streak) == (1, None, 0)


def test_reopen_finds_the_camera_again_by_serial_and_carries_on_its_counts(aravis):
	module, fake = aravis
	cam = params(camera=TOPC[0], cameraSerialNo="19060810")
	camera, cam = module.OpenCamera(cam)
	camera.lost, camera.incomplete, camera.counted = 3, 1, 900
	saved = fake.devices
	fake.devices = [d for d in saved if d[0] != TOPC[0]] # unplugged
	assert module.Reopen(cam, camera) is None
	fake.devices = saved # plugged back in
	back = module.Reopen(cam, camera)
	assert back is not None and back.device_id == TOPC[0]
	assert (back.lost, back.incomplete, back.counted) == (3, 1, 900)
	assert unicam.Reconnects({"cameraReconnect": True}, module)
