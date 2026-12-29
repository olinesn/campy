"""
FLIR (Teledyne) USB3 Vision cameras through Aravis, the open-source GenICam
library (LGPL), in place of Spinnaker and PySpin: campy loads this module for
cameraMake "flir" when the config says flirBackend: "aravis"
(unicam.ImportCam), so every FLIR rule in campy (the launch check, the
defaults, the end summary, cameraReconnect) applies as with Spinnaker.

The cameras themselves are driven by the aravis-cameras library
(github.com/olinesn/aravis-cameras): listing them (with the Windows listing
race handled), their serial numbers, opening, the settings, frames, and a lost
camera. This module is campy's side of it: it reads campy's settings from the
config, says what it set as campy says it for Spinnaker, and turns the
library's exceptions into campy's. Its functions are the ones campy calls on
cameras/flir.py.

Not here yet: bufferMode NewestFirst and OldestFirstOverwrite (oldest first is
used, and said), white balance, GigE cameras, and the note flir.RecoverFrameRate leaves
for a run that was killed. The Aravis specifics found on FLIR cameras are in
the library's README.
"""
import logging
import multiprocessing as mp
import os
import time

from campy.cameras import unicam

PACKAGE = "aravis-cameras @ git+https://github.com/olinesn/aravis-cameras@v0.1.4"
try:
	from aravis_cameras import camera as arvcam
	from aravis_cameras import devices, library
except ImportError as e: # an environment updated with git pull, not reinstalled
	raise unicam.LibraryMissing("flirBackend \"aravis\" needs the aravis-cameras package: pip install \"{}\" ({})"
		.format(PACKAGE, e)) from e

from campy.utils.utils import Say, ErrorText
from campy import startup

FRAME_SIZE_STEP = 16
BAYER = {"bayer_rggb8": "BayerRG8", "bayer_bggr8": "BayerBG8", "bayer_gbrg8": "BayerGB8", "bayer_grbg8": "BayerGR8"}
WHY = " (flirBackend: \"aravis\")" # what campy setting asked for Aravis, in the Windows driver advice
GRAB_TIMEOUT_US = 50000 # 50 ms, as flir.GrabFrame
DRAIN_WAIT_US = 10000 # bufferMode NewestOnly: a frame the camera held comes within this of the one before (1.3 MB at 380 MB/s: 3.5 ms)
DRAIN_MOST_S = 0.1 # ... and the newest is looked for this long at most, so a fast camera can't keep it looking
# The cameras the main process listed, handed to the camera processes it starts (they inherit its environment):
# {device ID: [vendor, model, USB serial, protocol]}
DEVICES_ENV = "CAMPY_ARAVIS_DEVICES"


class ImageNotCompleteException(Exception):
	def __init__(self, expression, message):
		self.expression = expression
		self.message = message


class System:
	"""
	What campy keeps as the FLIR system: Aravis has none, only its version,
	and the serial numbers of the FLIR cameras the config asks for.
	"""

	def __init__(self, wanted=()):
		self.library = "aravis"
		self.version = library.version()
		self.wanted = list(wanted)


def WantedSerials(params):
	"""The serial numbers cameraSerials gives the config's FLIR cameras, as text; [] when it gives none."""
	serials = params.get("cameraSerials")
	if serials is None:
		return []
	serials = serials if isinstance(serials, (list, tuple)) else [serials]
	makes = params.get("cameraMake")
	if isinstance(makes, (list, tuple)) and len(makes) == len(serials):
		serials = [s for s, make in zip(serials, makes) if str(make).strip().lower() == "flir"]
	return [str(s).strip() for s in serials if s is not None and str(s).strip()]


def HasAll(found, wanted):
	"""Whether a listing ({device ID: Device}) has every serial number in wanted (and wanted names any)."""
	listed = set()
	for d in found.values():
		listed.update(str(n).strip() for n in (d.serial, d.usb_serial) if n is not None)
	return bool(wanted) and all(s in listed for s in wanted)


# ------------------------------------------------------------------ system

def LoadSystem(params):
	try:
		library.aravis()
	except library.AravisMissing as e:
		raise unicam.LibraryMissing("flirBackend \"aravis\": {} See docs/flir.md, \"Aravis instead of Spinnaker\"."
			.format(e)) from e
	return System(WantedSerials(params))


def GetDeviceList(system):
	"""
	The cameras, listed by the main process before any camera is opened. A
	camera process takes the main process's list (DEVICES_ENV) instead of
	listing again: on Windows a camera another process has open is missing
	from every listing while it stays open (WinUSB: one process at a time),
	so a camera process that listed a moment after the others had opened
	theirs never found them, and stopped as its cameras "missing" (1 of 8
	cameras in 1 of 2 recordings on the Dell Pro Tower Plus, 4 December
	2026). Each camera process then opens only its own camera (retried while
	another process has it, devices.open_device).

	One listing does when it has every camera cameraSerials asks for: the
	main process lists before it opens any camera, and each listing through
	WinUSB takes about 1 s, so listing until two in a row add nothing
	(devices.list_devices, at least three) held campy-aim's and
	campy-acquire's start by 3.7 s (Dell Pro Tower Plus, 6 December 2026).
	A camera missing from it, or a config without cameraSerials, is listed
	for that way still.
	"""
	inherited = os.environ.get(DEVICES_ENV)
	if inherited and mp.current_process().name != "MainProcess":
		return list(devices.adopt(inherited))
	found = devices.list_once()
	if not HasAll(found, getattr(system, "wanted", [])):
		found = devices.list_devices()
	os.environ[DEVICES_ENV] = devices.as_text(found)
	return list(found)


def GetSerialNumber(device_id):
	found = devices.device(device_id)
	return found.serial if found else None


def DeviceType(device_id):
	found = devices.device(device_id)
	return {"USB3Vision": "USB3Vision", "GigEVision": "GigEVision"}.get(found.protocol if found else None)


def GigeDiscovery(system):
	return None # no Spinnaker GigE broadcast to switch off (preflight then skips its check)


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
	pass # Aravis.shutdown() would end Aravis for the whole process


# ------------------------------------------------------------------ open and settings

class NotSetUp(Exception):
	"""The camera opened, but campy's settings could not all be made on it (LoadSettings said which)."""


def OpenCamera(cam_params):
	"""
	The camera, opened and set up; NotSetUp (it is closed again) when a
	setting could not be made, so unicam.OpenCamera stops the recording and
	says why. Recording on would have grabbed without a stream (made last,
	ConfigureBuffer), so the camera process waited for frames forever: found
	by Aravis's fake camera, which has no gain in dB, in CI (5 December 2026).
	"""
	camera = arvcam.Camera(cam_params["camera"])
	cam_params = Opened(camera, cam_params)
	if not cam_params["settingsConfig"]:
		camera.let_go()
		raise NotSetUp("{}: could not be set up through Aravis (above); nothing was recorded from it".format(
			cam_params["cameraName"]))
	return camera, cam_params


def Opened(camera, cam_params):
	# A camera just opened (or opened again): what it is, and campy's settings made
	cam_params["cameraModel"] = camera.model
	cam_params["cameraFirmware"] = camera.firmware
	cam_params["cameraBackend"] = "aravis"
	startup.Step("Aravis: {} {} (device {})".format(cam_params["cameraModel"], cam_params["cameraFirmware"],
		camera.device_id))
	return LoadSettings(camera, cam_params)


def LoadSettings(camera, cam_params):
	try:
		camera.prepare() # stopped, trigger off: most settings are locked while triggered
		ConfigurePixelFormat(camera, cam_params)
		ConfigureFrameSize(camera, cam_params)
		ConfigureExposure(camera, cam_params)
		ConfigureGain(camera, cam_params)
		ConfigureGamma(camera, cam_params)
		camera.set_chunks("FrameID,Timestamp")
		ConfigureLinkLimit(camera, cam_params)
		ConfigureFrameRate(camera, cam_params)
		ConfigureTrigger(camera, cam_params) # last: TriggerMode On locks the rest
		ConfigureBuffer(camera, cam_params)
		cam_params["settingsConfig"] = True
	except Exception as e:
		logging.error("Caught error at cameras/flir_aravis.py LoadSettings: {}".format(e))
		Say("{}: could not set it up through Aravis: {}".format(cam_params["cameraName"], ErrorText(e)))
		cam_params["settingsConfig"] = False
	return cam_params


def ConfigurePixelFormat(camera, cam_params):
	fmt = cam_params["pixelFormatInput"]
	name = BAYER.get(fmt) or ("RGB8Packed" if fmt == "rgb24" else "Mono8")
	isp_on = camera.set_pixel_format(name)
	if name == "Mono8" and isp_on:
		Say("{}: Mono8 on a colour camera turns its ISP on: at most {:.1f} fps.".format(
			cam_params["cameraName"], camera.resulting_frame_rate()))
	startup.Setting("pixels", camera.read("PixelFormat"))


def ConfigureFrameSize(camera, cam_params):
	width, height = camera.set_frame_size(cam_params["frameWidth"], cam_params["frameHeight"])
	if (width, height) != (int(cam_params["frameWidth"]), int(cam_params["frameHeight"])):
		Say("{}: its frames are {}x{}, not frameWidth x frameHeight {}x{}, so its video will be scrambled.".format(
			cam_params["cameraName"], width, height, cam_params["frameWidth"], cam_params["frameHeight"]))


def ConfigureExposure(camera, cam_params):
	us = camera.set_exposure(cam_params["cameraExposureTimeInUs"])
	startup.Setting("exposure", "exposure {:.0f} us".format(us))
	cam_params["exposureTimeInUs"] = us # as flir.py: into metadata.csv, where campy-align reads it


def ConfigureGain(camera, cam_params):
	gain = cam_params["cameraGain"]
	if isinstance(gain, (list, tuple)):
		gain = gain[0]
	got = camera.set_gain(gain)
	if got is None: # no gain in dB (GainRaw only, as Aravis's fake camera)
		if float(gain):
			Say("{}: cameraGain {:g} dB left out: this camera has no gain in dB.".format(cam_params["cameraName"],
				float(gain)))
		startup.Setting("gain", "gain left as it was (no gain in dB)")
		return
	startup.Setting("gain", "gain {:.1f} dB".format(got))


def ConfigureGamma(camera, cam_params):
	setting = cam_params.get("cameraGamma", 0.6)
	got = camera.set_gamma(None if str(setting).lower() == "off" else setting)
	if got is not None:
		cam_params["gamma"] = got


def ConfigureLinkLimit(camera, cam_params):
	"""cameraLinkLimitMBps as flir.ConfigureLinkLimit reads it."""
	got = camera.set_link_limit(cam_params.get("cameraLinkLimitMBps", "auto"), cam_params["frameRate"])
	if got is None:
		return
	if not got["changed"]:
		startup.Setting("usb", "USB limit {:.0f} MB/s (frameRate needs {:.0f})".format(got["limit"] / 1e6,
			got["needed"] / 1e6))
		return
	Say("{}: USB throughput limit set to {:.0f} MB/s (it was {:.0f}).".format(
		cam_params["cameraName"], got["limit"] / 1e6, got["was"] / 1e6))
	startup.Setting("usb", "USB limit {:.0f} MB/s".format(got["limit"] / 1e6))


def FreeRuns(cam_params):
	return str(cam_params.get("cameraTrigger", "None")).lower() == "none"


def ConfigureFrameRate(camera, cam_params):
	"""A free-running camera capped at frameRate, as flir.ConfigureFrameRate; a triggered one uncapped."""
	if not FreeRuns(cam_params):
		camera.set_frame_rate(None)
		return
	rate = float(cam_params["frameRate"])
	got = camera.set_frame_rate(rate)
	if got is None:
		return
	if rate > got["most"]:
		Say("{}: frameRate {:g} is more than it can reach ({:.1f} fps).".format(cam_params["cameraName"], rate,
			got["most"]))
	startup.Setting("rate", "{:.3f} fps (free-running)".format(got["rate"])) # as flir.ConfigureFrameRate says it


def ConfigureTrigger(camera, cam_params):
	trig = str(cam_params.get("cameraTrigger", "None"))
	camera.set_trigger(trig)
	startup.Setting("trigger", "free-running" if trig.lower() == "none" else "trigger {}".format(trig))


def ConfigureBuffer(camera, cam_params):
	mode = cam_params.get("bufferMode", "OldestFirst")
	camera.campy_newest_only = mode == "NewestOnly" # GrabFrame hands over the newest frame waiting (Newest)
	if mode not in ("OldestFirst", "NewestOnly"):
		Say("{}: bufferMode {} is not there through Aravis yet; oldest first.".format(cam_params["cameraName"], mode))
	camera.allocate_buffers(int(cam_params.get("bufferSize", 100)))
	startup.Setting("buffers", "{} buffers ({})".format(cam_params.get("bufferSize", 100),
		"newest only" if camera.campy_newest_only else "oldest first"))


def FrameRateLimits(device_id, cam_params):
	"""What limits the camera's frame rate, for preflight (as flir.FrameRateLimits)."""
	camera = arvcam.Camera(device_id)
	try:
		with_settings = LoadSettings(camera, dict(cam_params))
		limits = camera.limits(free_running=FreeRuns(cam_params))
		# the size the writer will expect: frameWidth x frameHeight rounded up as FixedParams does
		limits["wantedFrameSize"] = (FrameSide(with_settings["frameWidth"]), FrameSide(with_settings["frameHeight"]))
		limits["frameSizeLocked"] = False
		return limits
	finally:
		try:
			camera.restore_frame_rate()
			camera.restore_link_limit()
		except Exception:
			pass
		camera.let_go()


def GainNow(camera):
	"""
	campy-aim (campy/aim.py): (gain, lowest, highest) in dB, or None on a
	camera without a gain in dB (Aravis's fake camera).
	"""
	name = camera.name("gain")
	if name is None:
		return None
	low, high = camera.dev.get_float_feature_bounds(name)
	return camera.dev.get_float_feature_value(name), low, high


def SetGain(camera, db):
	"""campy-aim: the gain changed while the camera runs, within its range: the gain set (dB), or None (no gain in dB)."""
	return camera.set_gain(db)


# ------------------------------------------------------------------ grabbing

def StartGrabbing(camera):
	try:
		camera.start()
	except Exception as e:
		startup.Warn("Error: {}".format(e))
		return False
	return True


def GrabFrame(camera, frameNumber):
	# NoFrame (no frame in 50 ms) is a TimeoutError, as campy expects
	try:
		frame = camera.grab(GRAB_TIMEOUT_US)
		if getattr(camera, "campy_newest_only", False):
			frame = Newest(camera, frame)
		return frame
	except arvcam.CameraLost as e:
		raise unicam.CameraLost(str(e)) from e
	except arvcam.FrameIncomplete as e:
		raise ImageNotCompleteException("Image not complete", e.status) from e


def Newest(camera, frame):
	"""
	bufferMode NewestOnly: the newest of the frames waiting, the older ones
	given back. A camera holds the frames it can't send while every buffer
	is taken, and sends them as soon as one is free, so few buffers alone
	don't keep the frames taken up to date: on a Blackfly S at 10 fps, taken
	at 3 fps through 3 buffers, they fell 6.4 s behind. Frames waiting come
	within DRAIN_WAIT_US of each other; it looks for DRAIN_MOST_S at most.
	"""
	end = time.monotonic() + DRAIN_MOST_S
	while time.monotonic() < end:
		try:
			newer = camera.grab(DRAIN_WAIT_US)
		except arvcam.NoFrame: # none waiting: this is the newest
			break
		except arvcam.FrameIncomplete: # given back to the stream already; look on
			continue
		camera.release(frame)
		frame = newer
	return frame


def GetImageArray(grab):
	return grab.image() # a copy (get_data() copies the payload, as PySpin's GetNDArray does)


def GetTimeStamp(grab):
	return grab.timestamp # = ChunkTimestamp


def GetFrameID(grab):
	return grab.frame_id # = ChunkFrameID


def ReleaseFrame(grab):
	grab.camera.release(grab)


def SaveFramesLost(cam_params, camera):
	if camera.counted:
		cam_params["flirFramesLost"] = camera.lost
	cam_params["flirFramesIncomplete"] = camera.incomplete
	stats = camera.statistics()
	if stats is not None:
		cam_params["aravisCompleted"], cam_params["aravisFailures"], cam_params["aravisUnderruns"] = stats
	if (camera.lost or camera.incomplete) and cam_params.get("framesLostSaid", True): # campy-aim: off (AimParams)
		Say("{}: {} frames lost before they reached campy (FrameID gaps), {} incomplete.".format(
			cam_params["cameraName"], camera.lost, camera.incomplete))


def CloseCamera(cam_params, camera):
	name = cam_params["cameraName"]
	Say("Closing {}... Please wait.".format(name))
	if camera is None or camera.arv is None:
		return
	try:
		SaveFramesLost(cam_params, camera)
	except Exception as e:
		Say("{}: SaveFramesLost failed as it closed: {}".format(name, e))
	for step, e in camera.close(): # stops it and puts its frame-rate cap back, not when it is gone
		Say("{}: {} failed as it closed: {}".format(name, step, e))


def Find(serial):
	# The device ID of the camera with this serial number in one listing, or None (cameraReconnect asks again)
	return devices.find(serial)


def Reopen(cam_params, camera):
	"""cameraReconnect: the camera again once Aravis lists its serial number
	again, set up as at the start; None while it does not. What it had lost
	is carried on."""
	serial = str(cam_params.get("cameraSerialNo", "")).strip()
	back = arvcam.reopen(serial, camera)
	if back is None:
		return None
	cam_params["camera"] = cam_params["device"] = back.device_id
	Opened(back, cam_params)
	Say("{}: found again (serial {}), and set up as at the start.".format(cam_params["cameraName"], serial))
	return back
