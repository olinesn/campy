"""
FLIR (Teledyne) USB3 Vision cameras through Aravis, the open-source GenICam
library (LGPL), in place of Spinnaker and PySpin: campy loads this module for
cameraMake "flir" when the config says flirBackend: "aravis"
(unicam.ImportCam), so every FLIR rule in campy (the launch check, the
defaults, the end summary, cameraReconnect) applies as with Spinnaker.

It has the functions campy calls on cameras/flir.py and makes the same
settings the same way: trigger (Line0-3 or Software, rising edge, overlapped
readout), frame size (steps of 16, centred), pixel format (IspEnable off for
Bayer), exposure, gain, gamma, buffers (oldest first), chunk FrameID and
Timestamp, the USB link limit (cameraLinkLimitMBps) and the free-running
frame-rate cap, put back as it closes. Not here yet: bufferMode NewestOnly
and NewestFirst (oldest first is used, and said), white balance, GigE
cameras, and the note flir.RecoverFrameRate leaves for a run that was killed.

Aravis specifics (found on Blackfly S BFS-U3-13Y3M and BFS-U3-28S5C cameras,
Aravis 0.8.30-0.8.36):
- arv_camera_uv_set_bandwidth() fails on FLIR (it writes the missing
  DeviceLinkThroughputLimitMode): the limit is written directly.
- with chunks on, the image is the first Width x Height bytes of the payload.
- the USB3 Vision leader's timestamp is the chunk Timestamp, and its block ID
  counts frames (ChunkFrameID = block ID + 1).
- Aravis's USB serial is FLIR's DeviceSerialNumber in hex (0171ED31 =
  24243505). Cameras on firmware 1808 say their vendor is "FLIR", older ones
  (1608) "Point Grey Research".
- after a USB port reset, Aravis hands back "missing-packets" buffers without
  end and never times out, so only incomplete buffers for BROKEN_STREAM_S
  count as the camera lost.
- on Windows a camera must be on Microsoft's WinUSB driver for Aravis to open
  it, and Spinnaker then no longer sees it (tools/windows/flir_winusb.ps1
  switches one camera; the launch check's driver line says which).
- on Windows WinUSB lets one process at a time open a camera, and Aravis opens
  every camera to read its serial number as it lists them. campy's camera
  processes start together and each lists the cameras again, so one listing can
  miss a camera another process has open for that moment, and opening one can
  fail with "USB device with GUID ... not found": ListDevices lists until it
  finds nothing new, and OpenDevice tries again for OPEN_RETRY_S. (Before, 1 to
  3 of 8 cameras were left out of each of three recordings on the Dell Pro Tower
  Plus, on 2 December 2026.)
"""
import gc
import logging
import time

import numpy as np

from campy.cameras import unicam
from campy.utils.utils import Say, ErrorText
from campy import startup

INSTALL_HELP = ("flirBackend \"aravis\" needs Aravis 0.8 and its Python bindings (PyGObject): on Ubuntu, "
	"sudo apt install gir1.2-aravis-0.8 python3-gi, in a Python that sees them; on Windows, MSYS2's "
	"mingw-w64-ucrt-x86_64-aravis and -python-gobject. See docs/flir.md, \"Aravis instead of Spinnaker\"")


def ImportAravis():
	"""Aravis's GObject module, or an ImportError that says how to install it."""
	try:
		import gi
		gi.require_version("Aravis", "0.8")
		from gi.repository import Aravis as module
	except (ImportError, ValueError) as e:
		raise ImportError("{} ({}).".format(INSTALL_HELP, e)) from e
	return module


Aravis = ImportAravis()

FRAME_SIZE_STEP = 16
LINK_LIMIT_HEADROOM = 1.1
BAYER = {"bayer_rggb8": "BayerRG8", "bayer_bggr8": "BayerBG8", "bayer_gbrg8": "BayerGB8", "bayer_grbg8": "BayerGR8"}
PROBE_EVERY_S = 1.0  # with no frame, how often to ask the camera whether it is still there
# Only incomplete buffers for this long: the stream is broken (seen after a USB
# port reset: Aravis hands back "missing-packets" buffers without end, never a
# timeout), so the camera counts as lost and campy reopens it (cameraReconnect).
# A triggered camera waiting for pulses gets timeouts, never incomplete buffers.
BROKEN_STREAM_S = 2.0
# Listing the cameras (ListDevices): again every LIST_GAP_S until LIST_QUIET passes in a row find no camera
# not seen yet, for at most LIST_FOR_S; and how long opening one is tried again (OpenDevice)
LIST_GAP_S = 0.25
LIST_QUIET = 2
LIST_FOR_S = 3.0
OPEN_RETRY_S = 5.0


class ImageNotCompleteException(Exception):
	def __init__(self, expression, message):
		self.expression = expression
		self.message = message


class System:
	"""What campy keeps as the FLIR system: Aravis has none, only its version."""

	def __init__(self):
		self.library = "aravis"
		self.version = AravisVersion()


def AravisVersion():
	# "0.8.36"; None where the bindings don't say (MSYS2's PyGObject has neither name)
	for names in (("get_major_version", "get_minor_version", "get_micro_version"),
			("MAJOR_VERSION", "MINOR_VERSION", "MICRO_VERSION")):
		try:
			parts = [getattr(Aravis, n) for n in names]
			return ".".join(str(p() if callable(p) else p) for p in parts)
		except AttributeError:
			pass
	return None


class Camera:
	"""An open camera: its Aravis objects, stream and what it lost."""

	def __init__(self, device_id, cam_params):
		self.device_id = device_id
		self.arv = OpenDevice(device_id)
		self.dev = self.arv.get_device()
		self.stream = None
		self.width = self.height = None
		self.found_rate = None
		self.found_limit = None
		self.last_id = None
		self.lost = 0
		self.incomplete = 0
		self.counted = 0
		self.gone = False
		self.last_probe = 0.0
		self.last_good = time.monotonic()
		self.incomplete_since = None
		self.streak = 0  # incomplete buffers in a row
		self.dev.connect("control-lost", self._on_lost)

	def _on_lost(self, device):
		self.gone = True

	def release(self):
		self.stream = None
		self.dev = None
		self.arv = None
		gc.collect()  # let go of the USB interfaces now, before the next open


def _node(dev, name):
	node = dev.get_feature(name)
	if node is None:
		return None
	try:
		return node if node.is_available() else None
	except Exception:
		return node


def _read(dev, name):
	node = _node(dev, name)
	if node is None:
		return None
	try:
		return node.get_value_as_string()
	except Exception:
		return None


# ------------------------------------------------------------------ system

# Every camera listed in this process: device ID -> (FLIR's serial number, protocol). ListDevices keeps a camera
# it saw once, though a later listing misses it (another process had it open)
seen = {}


def SerialOf(i):
	"""FLIR's DeviceSerialNumber (decimal), as Spinnaker gives it, of the i-th
	device listed: Aravis's USB serial is the same number in hex."""
	serial = Aravis.get_device_serial_nbr(i)
	vendor = (Aravis.get_device_vendor(i) or "").lower()
	# firmware 1608 and older still says Point Grey; FLIR's serial is the decimal one in hex either way
	if Aravis.get_device_protocol(i) == "USB3Vision" and ("flir" in vendor or "point grey" in vendor):
		try:
			return str(int(serial, 16))
		except (TypeError, ValueError):
			pass
	return serial


def ListOnce():
	# One listing: {device ID: (serial, protocol)}, also kept in seen
	Aravis.update_device_list()
	found = {Aravis.get_device_id(i): (SerialOf(i), Aravis.get_device_protocol(i))
		for i in range(Aravis.get_n_devices())}
	seen.update(found)
	return found


def ListDevices():
	"""
	Every camera Aravis finds, {device ID: (serial, protocol)}: listed again
	until LIST_QUIET listings in a row add none, for at most LIST_FOR_S,
	since a listing can miss a camera another process has open (module notes).
	"""
	found = ListOnce()
	quiet, deadline = 0, time.monotonic() + LIST_FOR_S
	while quiet < LIST_QUIET and time.monotonic() < deadline:
		time.sleep(LIST_GAP_S)
		more = {k: v for k, v in ListOnce().items() if k not in found}
		found.update(more)
		quiet = 0 if more else quiet + 1
	return found


def OpenDevice(device_id):
	"""Aravis's camera for a device ID, tried again for OPEN_RETRY_S while it
	can't be opened (another process listing the cameras has it open)."""
	deadline = time.monotonic() + OPEN_RETRY_S
	while True:
		try:
			return Aravis.Camera.new(device_id)
		except Exception:
			if time.monotonic() >= deadline:
				raise
			time.sleep(LIST_GAP_S)


def LoadSystem(params):
	return System()


def GetDeviceList(system):
	return list(ListDevices())


def GetSerialNumber(device_id):
	if device_id not in seen:
		ListOnce()
	return seen.get(device_id, (None, None))[0]


def DeviceType(device_id):
	protocol = seen.get(device_id, (None, None))[1]
	return {"USB3Vision": "USB3Vision", "GigEVision": "GigEVision"}.get(protocol)


def GigeDiscovery(system):
	return None  # no Spinnaker GigE broadcast to switch off (preflight then skips its check)


def LoadDevice(systems, params, cam_params):
	cam_params["camera"] = cam_params["device"]
	return FixedParams(cam_params)


def FrameSide(value):
	value = int(value)
	return value + -value % FRAME_SIZE_STEP


def FixedParams(cam_params):
	for key in ("frameWidth", "frameHeight"):
		rounded = FrameSide(cam_params[key])
		if rounded != cam_params[key]:
			Say("{}: {} {} rounded up to {}: campy sets FLIR frame sizes in steps of 16.".format(
				cam_params["cameraName"], key, cam_params[key], rounded))
			cam_params[key] = rounded
	return cam_params


def CloseSystem(system, device_list):
	pass  # Aravis.shutdown() would end Aravis for the whole process


# ------------------------------------------------------------------ open and settings

def OpenCamera(cam_params):
	camera = Camera(cam_params["camera"], cam_params)
	cam_params["cameraModel"] = camera.arv.get_model_name()
	cam_params["cameraFirmware"] = _read(camera.dev, "DeviceFirmwareVersion")
	cam_params["cameraBackend"] = "aravis"
	startup.Step("Aravis: {} {} (device {})".format(cam_params["cameraModel"], cam_params["cameraFirmware"],
		camera.device_id))
	cam_params = LoadSettings(camera, cam_params)
	return camera, cam_params


def LoadSettings(camera, cam_params):
	dev = camera.dev
	try:
		camera.arv.stop_acquisition()  # left acquiring by a run that did not close it
	except Exception:
		pass
	try:
		dev.set_string_feature_value("TriggerMode", "Off")  # most settings are locked while triggered
		dev.set_string_feature_value("AcquisitionMode", "Continuous")
		ConfigurePixelFormat(camera, cam_params)
		ConfigureFrameSize(camera, cam_params)
		ConfigureExposure(camera, cam_params)
		ConfigureGain(camera, cam_params)
		ConfigureGamma(camera, cam_params)
		ConfigureChunkData(camera, cam_params)
		ConfigureLinkLimit(camera, cam_params)
		ConfigureFrameRate(camera, cam_params)
		ConfigureTrigger(camera, cam_params)  # last: TriggerMode On locks the rest
		ConfigureBuffer(camera, cam_params)
		cam_params["settingsConfig"] = True
	except Exception as e:
		logging.error("Caught error at cameras/flir_aravis.py LoadSettings: {}".format(e))
		Say("{}: could not set it up through Aravis: {}".format(cam_params["cameraName"], ErrorText(e)))
		cam_params["settingsConfig"] = False
	return cam_params


def ConfigurePixelFormat(camera, cam_params):
	fmt = cam_params["pixelFormatInput"]
	dev = camera.dev
	if fmt in BAYER:
		dev.set_string_feature_value("PixelFormat", BAYER[fmt])
		if _node(dev, "IspEnable") is not None:
			dev.set_boolean_feature_value("IspEnable", False)
	elif fmt == "rgb24":
		dev.set_string_feature_value("PixelFormat", "RGB8Packed")
	else:
		dev.set_string_feature_value("PixelFormat", "Mono8")
		if _node(dev, "IspEnable") is not None and dev.get_boolean_feature_value("IspEnable"):
			Say("{}: Mono8 on a colour camera turns its ISP on: at most {:.1f} fps.".format(
				cam_params["cameraName"], dev.get_float_feature_value("AcquisitionResultingFrameRate")))
	startup.Setting("pixels", _read(dev, "PixelFormat"))


def ConfigureFrameSize(camera, cam_params):
	dev = camera.dev
	wmax, hmax = dev.get_integer_feature_value("WidthMax"), dev.get_integer_feature_value("HeightMax")
	w, h = min(int(cam_params["frameWidth"]), wmax), min(int(cam_params["frameHeight"]), hmax)
	dev.set_integer_feature_value("OffsetX", 0)
	dev.set_integer_feature_value("OffsetY", 0)
	dev.set_integer_feature_value("Width", w)
	dev.set_integer_feature_value("Height", h)
	# centred, rounded up to a multiple of 4 (as flir.ConfigureFrameWidth/Height)
	for name, size, most in (("OffsetX", w, wmax), ("OffsetY", h, hmax)):
		offset = (most - size) // 2
		offset += -offset % 4
		if offset + size > most:
			offset -= 4
		dev.set_integer_feature_value(name, max(offset, 0))
	camera.width = dev.get_integer_feature_value("Width")
	camera.height = dev.get_integer_feature_value("Height")
	if (camera.width, camera.height) != (int(cam_params["frameWidth"]), int(cam_params["frameHeight"])):
		Say("{}: its frames are {}x{}, not frameWidth x frameHeight {}x{}, so its video will be scrambled.".format(
			cam_params["cameraName"], camera.width, camera.height, cam_params["frameWidth"], cam_params["frameHeight"]))


def ConfigureExposure(camera, cam_params):
	dev = camera.dev
	dev.set_string_feature_value("ExposureAuto", "Off")
	lo, hi = dev.get_float_feature_bounds("ExposureTime")
	dev.set_float_feature_value("ExposureTime", min(max(float(cam_params["cameraExposureTimeInUs"]), lo), hi))
	startup.Setting("exposure", "exposure {:.0f} us".format(dev.get_float_feature_value("ExposureTime")))


def ConfigureGain(camera, cam_params):
	dev = camera.dev
	gain = cam_params["cameraGain"]
	if isinstance(gain, (list, tuple)):
		gain = gain[0]
	dev.set_string_feature_value("GainAuto", "Off")
	lo, hi = dev.get_float_feature_bounds("Gain")
	dev.set_float_feature_value("Gain", min(max(float(gain), lo), hi))
	startup.Setting("gain", "gain {:.1f} dB".format(dev.get_float_feature_value("Gain")))


def ConfigureGamma(camera, cam_params):
	dev = camera.dev
	setting = cam_params.get("cameraGamma", 0.6)
	if _node(dev, "GammaEnable") is None:
		return
	if str(setting).lower() == "off":
		dev.set_boolean_feature_value("GammaEnable", False)
		cam_params["gamma"] = "Off"
		return
	dev.set_boolean_feature_value("GammaEnable", True)
	lo, hi = dev.get_float_feature_bounds("Gamma")
	dev.set_float_feature_value("Gamma", min(max(float(setting), lo), hi))
	cam_params["gamma"] = round(dev.get_float_feature_value("Gamma"), 4)


def ConfigureChunkData(camera, cam_params):
	camera.arv.set_chunks("FrameID,Timestamp")  # sets ChunkModeActive too


def ConfigureLinkLimit(camera, cam_params):
	"""cameraLinkLimitMBps as flir.ConfigureLinkLimit reads it."""
	setting = str(cam_params.get("cameraLinkLimitMBps", "auto")).lower()
	dev = camera.dev
	if setting == "none" or _node(dev, "DeviceLinkThroughputLimit") is None:
		return
	lo, hi = dev.get_integer_feature_bounds("DeviceLinkThroughputLimit")
	found = dev.get_integer_feature_value("DeviceLinkThroughputLimit")
	camera.found_limit = found
	if setting == "auto":
		needed = dev.get_integer_feature_value("PayloadSize") * float(cam_params["frameRate"])
		if found >= needed * LINK_LIMIT_HEADROOM:
			startup.Setting("usb", "USB limit {:.0f} MB/s (frameRate needs {:.0f})".format(found / 1e6, needed / 1e6))
			return
		want = hi
	else:
		want = min(max(int(float(setting) * 1e6), lo), hi)
	dev.set_integer_feature_value("DeviceLinkThroughputLimit", want)
	Say("{}: USB throughput limit set to {:.0f} MB/s (it was {:.0f}).".format(
		cam_params["cameraName"], want / 1e6, found / 1e6))
	startup.Setting("usb", "USB limit {:.0f} MB/s".format(want / 1e6))


def RestoreLinkLimit(camera):
	if camera.found_limit is not None:
		camera.dev.set_integer_feature_value("DeviceLinkThroughputLimit", camera.found_limit)


def FreeRuns(cam_params):
	return str(cam_params.get("cameraTrigger", "None")).lower() == "none"


def ConfigureFrameRate(camera, cam_params):
	"""A free-running camera capped at frameRate, as flir.ConfigureFrameRate;
	a triggered one uncapped. The cap found is put back on close."""
	dev = camera.dev
	if _node(dev, "AcquisitionFrameRateEnable") is None:
		return
	enabled = dev.get_boolean_feature_value("AcquisitionFrameRateEnable")
	camera.found_rate = (enabled, dev.get_float_feature_value("AcquisitionFrameRate") if enabled else None)
	if FreeRuns(cam_params):
		dev.set_boolean_feature_value("AcquisitionFrameRateEnable", True)
		lo, hi = dev.get_float_feature_bounds("AcquisitionFrameRate")
		rate = float(cam_params["frameRate"])
		if rate > hi:
			Say("{}: frameRate {:g} is more than it can reach ({:.1f} fps).".format(cam_params["cameraName"], rate, hi))
		dev.set_float_feature_value("AcquisitionFrameRate", min(rate, hi))
		startup.Setting("rate", "free-running at {:.3f} fps".format(dev.get_float_feature_value("AcquisitionFrameRate")))
	else:
		dev.set_boolean_feature_value("AcquisitionFrameRateEnable", False)


def RestoreFrameRate(camera):
	if camera.found_rate is None:
		return
	enabled, rate = camera.found_rate
	camera.dev.set_boolean_feature_value("AcquisitionFrameRateEnable", enabled)
	if enabled and rate:
		camera.dev.set_float_feature_value("AcquisitionFrameRate", rate)


def ConfigureTrigger(camera, cam_params):
	dev = camera.dev
	trig = str(cam_params.get("cameraTrigger", "None"))
	dev.set_string_feature_value("TriggerMode", "Off")
	if trig.lower() == "none":
		startup.Setting("trigger", "free-running")
		return
	dev.set_string_feature_value("TriggerSelector", "FrameStart")
	if _node(dev, "TriggerOverlap") is not None:
		dev.set_string_feature_value("TriggerOverlap", "ReadOut")
	if trig.lower() == "software":
		dev.set_string_feature_value("TriggerSource", "Software")
	else:
		dev.set_string_feature_value("TriggerSource", trig)  # "Line0" .. "Line3"
		dev.set_string_feature_value("TriggerActivation", "RisingEdge")
	dev.set_string_feature_value("TriggerMode", "On")
	startup.Setting("trigger", "trigger {}".format(trig))


def ConfigureBuffer(camera, cam_params):
	if cam_params.get("bufferMode", "OldestFirst") != "OldestFirst":
		Say("{}: bufferMode {} is not there through Aravis yet; oldest first.".format(
			cam_params["cameraName"], cam_params["bufferMode"]))
	camera.stream = camera.arv.create_stream(None, None)
	payload = camera.arv.get_payload()
	for _ in range(int(cam_params.get("bufferSize", 100))):
		camera.stream.push_buffer(Aravis.Buffer.new_allocate(payload))
	startup.Setting("buffers", "{} buffers (oldest first)".format(cam_params.get("bufferSize", 100)))


def FrameRateLimits(device_id, cam_params):
	"""What limits the camera's frame rate, for preflight (as flir.FrameRateLimits)."""
	camera = Camera(device_id, cam_params)
	try:
		params = dict(cam_params)
		with_settings = LoadSettings(camera, params)
		dev = camera.dev
		dev.set_string_feature_value("TriggerMode", "Off")
		if FreeRuns(cam_params):
			dev.set_boolean_feature_value("AcquisitionFrameRateEnable", False)
		enabled = dev.get_boolean_feature_value("AcquisitionFrameRateEnable")
		size = (dev.get_integer_feature_value("Width"), dev.get_integer_feature_value("Height"))
		return {
			"fps": dev.get_float_feature_value("AcquisitionResultingFrameRate"),
			"frameBytes": dev.get_integer_feature_value("PayloadSize"),
			"throughputLimit": dev.get_integer_feature_value("DeviceLinkThroughputLimit"),
			"exposureUs": dev.get_float_feature_value("ExposureTime"),
			"frameRateCap": dev.get_float_feature_value("AcquisitionFrameRate") if enabled else None,
			"frameSize": size,
			# the size the writer will expect: frameWidth x frameHeight rounded up as FixedParams does
			"wantedFrameSize": (FrameSide(with_settings["frameWidth"]), FrameSide(with_settings["frameHeight"])),
			"maxFrameSize": (dev.get_integer_feature_value("WidthMax"), dev.get_integer_feature_value("HeightMax")),
			"frameSizeLocked": False,
		}
	finally:
		try:
			RestoreFrameRate(camera)
			RestoreLinkLimit(camera)
		except Exception:
			pass
		camera.release()


# ------------------------------------------------------------------ grabbing

def StartGrabbing(camera):
	try:
		camera.arv.start_acquisition()
	except Exception as e:
		startup.Warn("Error: {}".format(e))
		return False
	return True


def _still_there(camera):
	"""A register read: fails once the camera is unplugged."""
	try:
		camera.dev.get_integer_feature_value("DeviceUptime")
		return True
	except Exception:
		return False


def GrabFrame(camera, frameNumber):
	buf = camera.stream.timeout_pop_buffer(50000)  # 50 ms, as flir.GrabFrame
	now = time.monotonic()
	if camera.gone:
		if buf is not None:
			camera.stream.push_buffer(buf)
		raise unicam.CameraLost("Aravis lost control of the camera (control-lost)")
	if buf is None:
		if now - camera.last_probe >= PROBE_EVERY_S and now - camera.last_good >= PROBE_EVERY_S:
			camera.last_probe = now
			if not _still_there(camera):
				camera.gone = True
				raise unicam.CameraLost("the camera does not answer (unplugged?)")
		raise TimeoutError("no frame in 50 ms")
	if buf.get_status() != Aravis.BufferStatus.SUCCESS:
		status = buf.get_status().value_nick
		camera.stream.push_buffer(buf)
		camera.incomplete += 1
		camera.streak += 1
		if camera.incomplete_since is None:
			camera.incomplete_since = now
		elif now - camera.incomplete_since >= BROKEN_STREAM_S:
			camera.gone = True
			camera.incomplete -= camera.streak  # a broken stream's buffers, not frames the camera sent
			camera.streak = 0
			answers = _still_there(camera)
			raise unicam.CameraLost("only incomplete frames ({}) for {:.0f} s; the camera {}".format(
				status, now - camera.incomplete_since, "still answers: its stream is broken" if answers
				else "does not answer (unplugged?)"))
		raise ImageNotCompleteException("Image not complete", status)
	camera.last_good = camera.last_probe = now
	camera.incomplete_since = None
	camera.streak = 0
	fid = buf.get_frame_id()
	if camera.last_id is not None and fid > camera.last_id + 1:
		camera.lost += fid - camera.last_id - 1
	camera.last_id = fid
	camera.counted += 1
	return (camera, buf)


def GetImageArray(grab):
	camera, buf = grab
	# get_data() copies the payload (PySpin's GetNDArray copies too); the image is its start
	return np.frombuffer(buf.get_data(), np.uint8, count=camera.width * camera.height).reshape(
		camera.height, camera.width)


def GetTimeStamp(grab):
	return grab[1].get_timestamp() * 1e-9  # = ChunkTimestamp


def GetFrameID(grab):
	return grab[1].get_frame_id() + 1  # = ChunkFrameID


def ReleaseFrame(grab):
	camera, buf = grab
	if camera.stream is not None:
		camera.stream.push_buffer(buf)


def SaveFramesLost(cam_params, camera):
	if camera.counted:
		cam_params["flirFramesLost"] = camera.lost
	cam_params["flirFramesIncomplete"] = camera.incomplete
	if camera.stream is not None:
		completed, failures, underruns = camera.stream.get_statistics()
		cam_params["aravisCompleted"] = completed
		cam_params["aravisFailures"] = failures
		cam_params["aravisUnderruns"] = underruns
	if camera.lost or camera.incomplete:
		Say("{}: {} frames lost before they reached campy (FrameID gaps), {} incomplete.".format(
			cam_params["cameraName"], camera.lost, camera.incomplete))


def CloseCamera(cam_params, camera):
	name = cam_params["cameraName"]
	Say("Closing {}... Please wait.".format(name))
	if camera is None or camera.arv is None:
		return
	for step, close in (("SaveFramesLost", lambda: SaveFramesLost(cam_params, camera)),
			("stop_acquisition", camera.arv.stop_acquisition),
			("RestoreFrameRate", lambda: RestoreFrameRate(camera))):
		if camera.gone and step != "SaveFramesLost":
			continue
		try:
			close()
		except Exception as e:
			Say("{}: {} failed as it closed: {}".format(name, step, e))
	camera.release()


def Find(serial):
	# The device ID of the camera with this serial number in one listing, or None (cameraReconnect asks again)
	for device_id, (found, _) in ListOnce().items():
		if str(found).strip() == serial:
			return device_id
	return None


def Reopen(cam_params, camera):
	"""cameraReconnect: the camera again once Aravis lists its serial number
	again, set up as at the start; None while it does not. What it had lost
	is carried on."""
	serial = str(cam_params.get("cameraSerialNo", "")).strip()
	device_id = Find(serial)
	if device_id is None:
		return None
	lost, incomplete, counted = camera.lost, camera.incomplete, camera.counted
	if camera.arv is not None:
		try:
			camera.arv.stop_acquisition()
		except Exception:
			pass
		camera.release()
	cam_params["camera"] = cam_params["device"] = device_id
	try:
		back, cam_params = OpenCamera(cam_params)
	except Exception:
		gc.collect()
		raise
	back.lost, back.incomplete, back.counted = lost, incomplete, counted
	Say("{}: found again (serial {}), and set up as at the start.".format(cam_params["cameraName"], serial))
	return back
