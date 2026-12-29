"""
"""
from campy.cameras import framecount, unicam
try:
	import pypylon.pylon as pylon
	import pypylon.genicam as geni
except ImportError as e: # one line, not a traceback, from campy-acquire and campy-aim
	raise unicam.MissingLibrary("Basler", "pypylon", e,
		absent="pypylon is the Python part of Basler's pylon: install it with pip install pypylon "
			"(docs/install.md, step 3).",
		broken="Install it again into this environment (docs/install.md, step 3).") from e
from campy.utils.utils import Say, ErrorText
from campy import startup
import os, io, contextlib


def LoadSystem(params):

	return pylon.TlFactory.GetInstance()


def GetDeviceList(system):

	return system.EnumerateDevices()


def LoadDevice(systems, params, cam_params):
	# system = params["systems"]["basler"]["system"]
	system = systems["basler"]["system"]
	cam_params["camera"] = system.CreateDevice(cam_params["device"])
	return cam_params


def GetSerialNumber(device):

	return device.GetSerialNumber()


def GetModelName(camera):

	return camera.GetDeviceInfo().GetModelName()


def GetFirmwareVersion(camera):
	# The camera's firmware (DeviceInfo's DeviceVersion), for metadata.csv and session.json
	try:
		return str(camera.GetDeviceInfo().GetDeviceVersion()) or "None"
	except Exception:
		return "None"


def OpenCamera(cam_params):
	# Open the camera
	camera = pylon.InstantCamera(cam_params["camera"])
	camera.Open()
	_frameCounts[id(camera)] = (camera, FrameCount(cam_params["cameraName"]))

	# Load default camera settings
	cam_params['cameraModel'] = GetModelName(camera)
	cam_params['cameraFirmware'] = GetFirmwareVersion(camera)
	cam_params = LoadSettings(cam_params, camera)
	ReadTickFrequency(camera, cam_params) # after the settings: a GigE camera's changes with PTP
	# What the ready line says (campy/startup.py)
	startup.Setting("settings", "settings from {}".format(os.path.basename(str(cam_params["cameraSettings"]))))
	startup.Setting("buffers", "{} buffers".format(cam_params["bufferSize"]))

	return camera, cam_params


def LoadSettings(cam_params, camera):
	# Load settings from Pylon features file
	pylon.FeaturePersistence.Load(cam_params['cameraSettings'], camera.GetNodeMap(), False) #Validation is false
	camera.MaxNumBuffer = cam_params["bufferSize"] # default bufferSize is ~500 frames

	# Manual override settings
	if cam_params["cameraTrigger"] == "Software" or cam_params["cameraTrigger"] == "software":
		camera.TriggerMode.SetValue('Off')
		camera.AcquisitionFrameRateEnable.SetValue(True)
		camera.AcquisitionFrameRate.SetValue(cam_params["frameRate"])
	
	# The frame size cameraSettings gave the camera, for the writer and metadata.
	# Known only once the camera is open: the writer waits for it.
	return unicam.SetFrameSize(cam_params, camera.Width.GetValue(), camera.Height.GetValue(),
		"the camera's frame size with its cameraSettings")


# A feature's names, newest first: pylon's nodes are named after the camera's
# generation (Basler's product documentation: ace 2, boost and dart M/R; ace U,
# ace L, dart and pulse over USB; ace over GigE)
RESULTING_FRAME_RATE = ("BslResultingAcquisitionFrameRate", "ResultingFrameRate", "ResultingFrameRateAbs")
FRAME_RATE = ("AcquisitionFrameRate", "AcquisitionFrameRateAbs")
EXPOSURE = ("ExposureTime", "ExposureTimeAbs") # in us


def ReadFeature(nodemap, *names):
	# The value of the first of these features the camera has and can read now, or None
	for name in names:
		try:
			value = nodemap.GetNode(name).GetValue()
		except Exception: # pypylon raises for a feature the camera does not have
			continue
		if value is not None:
			return value
	return None


def FrameRateLimits(device, cam_params):
	"""
	For the launch check (campy/preflight.py), as flir.FrameRateLimits: opens
	the camera, loads its cameraSettings as a recording does, reads what limits
	its frame rate, and closes it. A trigger that comes sooner than the camera
	is ready for the next exposure is ignored, and leaves no frame and no block
	ID.
	  fps: the highest frame rate it can run at with those settings: the
	       camera's own estimate (RESULTING_FRAME_RATE: exposure, readout and
	       link all count), and never more than its exposure allows. None when
	       it gives no estimate and its exposure alone would fit
	  exposureUs, exposureSetting: the exposure, and what sets it, in words
	  exposureUnsure: why the exposure can be longer than that, or None
	  frameBytes, throughputLimit, frameRateCap: as flir.FrameRateLimits
	  linkAdvice: how to raise throughputLimit, in words
	  tooSlow: what a triggered camera does when that is too slow, in words
	A camera campy lets run free (cameraTrigger "Software") is read without
	the cap campy gives it (AcquisitionFrameRate at frameRate).
	"""
	rate = float(cam_params["frameRate"])
	camera = pylon.InstantCamera(LoadSystem(cam_params).CreateDevice(device))
	camera.Open()
	try:
		with contextlib.redirect_stdout(io.StringIO()): # its frame size, said again as the recording opens it
			LoadSettings(dict(cam_params), camera)
		nodemap = camera.GetNodeMap()
		free = FreeRuns(cam_params)
		if free:
			camera.AcquisitionFrameRateEnable.SetValue(False)
		try:
			settings = os.path.basename(str(cam_params["cameraSettings"]))
			exposure, unsure = ReadExposure(nodemap, rate)
			fps = ReadFeature(nodemap, *RESULTING_FRAME_RATE)
			if exposure and 1e6 / exposure < (rate if fps is None else fps):
				fps = 1e6 / exposure
			# A model without AcquisitionFrameRateEnable always has the cap (dart, pulse)
			capped = not free and ReadFeature(nodemap, "AcquisitionFrameRateEnable") is not False
			limited = ReadFeature(nodemap, "DeviceLinkThroughputLimitMode") != "Off"
			return {
				"fps": fps,
				"frameBytes": ReadFeature(nodemap, "PayloadSize"),
				"throughputLimit": ReadFeature(nodemap, "DeviceLinkThroughputLimit") if limited else None,
				"linkAdvice": "Raise it in {}".format(settings),
				"exposureUs": exposure,
				"exposureSetting": "ExposureTime in {}".format(settings),
				"exposureUnsure": unsure,
				"frameRateCap": ReadFeature(nodemap, *FRAME_RATE) if capped else None,
				"tooSlow": None if free else " It ignores a trigger that comes before it is ready for the next frame.",
				}
		finally:
			if free:
				camera.AcquisitionFrameRateEnable.SetValue(True)
	finally:
		camera.Close()


def FreeRuns(cam_params):
	# LoadSettings turns the trigger off for it, and caps its rate at frameRate
	return cam_params["cameraTrigger"] in ("Software", "software")


def ReadExposure(nodemap, rate):
	"""
	(exposure in us, or None; why it can be longer than a frame at rate all the
	same, or None). An exposure the camera sets itself (ExposureAuto) goes up to
	AutoExposureTimeUpperLimit, and one the trigger's pulse sets (ExposureMode
	TriggerWidth) lasts as long as the pulse: ExposureTime says neither.
	"""
	mode = ReadFeature(nodemap, "ExposureMode")
	if mode not in (None, "Timed"):
		return None, "its exposure is as long as the trigger's pulse makes it (ExposureMode {}), which campy can't "\
			"check: it must be ready for its next frame before the next pulse".format(mode)
	exposure = ReadFeature(nodemap, *EXPOSURE)
	auto = ReadFeature(nodemap, "ExposureAuto")
	if auto not in (None, "Off"):
		most = ReadFeature(nodemap, "AutoExposureTimeUpperLimit")
		if most is None or most > 1e6 / rate:
			return exposure, "its exposure is automatic (ExposureAuto {}) and can grow {}, and a frame at {:g} fps is "\
				"{:.0f} us: longer than that, the camera ignores triggers".format(auto, "to a limit campy can't read"
				if most is None else "to {:.0f} us (AutoExposureTimeUpperLimit)".format(most), rate, 1e6 / rate)
	return exposure, None


def StartGrabbing(camera):
	try:
		camera.StartGrabbing(pylon.GrabStrategy_OneByOne)
	except Exception:
		return False
	Counts(camera).Start()
	return True


# How long a grab waits for the next frame, in ms (flir.GrabFrame waits 50 too).
# It returns as soon as a frame comes: a timeout of 0 had the grab thread ask
# about a thousand times a second, an exception each time, and took a frame
# up to the loop's 1 ms sleep after it came.
GRAB_TIMEOUT_MS = 50


class GrabFailed(Exception):
	"""A grab pylon says failed (GrabSucceeded False): its frame is left out."""


def GrabFrame(camera, frameNumber):
	try:
		grabResult = camera.RetrieveResult(GRAB_TIMEOUT_MS, pylon.TimeoutHandling_ThrowException)
	except Exception as e:
		# No frame yet, unless pylon says the camera is gone (unplugged)
		if Removed(camera):
			raise unicam.CameraLost("pylon says the camera was removed: {}".format(e))
		raise

	# A failed grab has a buffer all the same, with part of a frame, an older
	# one or nothing in it, and .Array reads it without an error. It is released
	# here and counted, and said at most every few seconds (flir.GrabFrame).
	counts = Counts(camera)
	error = None
	try:
		if not grabResult.GrabSucceeded(): # raises when there is no result (pylon is no longer grabbing)
			error = GrabError(grabResult)
	except Exception:
		grabResult.Release()
		raise
	if error is not None:
		grabResult.Release()
		counts.Incomplete(error, frameNumber)
		if Removed(camera):
			raise unicam.CameraLost("pylon says the camera was removed: {}".format(error))
		raise GrabFailed(error)

	counts.Frame(grabResult)
	return grabResult


def GrabError(grabResult):
	# Why a grab failed, in pylon's words: its error code and description
	try:
		return "pylon error 0x{:08X}: {}".format(grabResult.GetErrorCode() & 0xFFFFFFFF,
			str(grabResult.GetErrorDescription()).strip().rstrip(".") or "no description")
	except Exception as e:
		return "pylon can't say why: {}".format(ErrorText(e))


def Removed(camera):
	try:
		return bool(camera.IsCameraDeviceRemoved())
	except Exception:
		return False


# Each open camera and its FrameCount, by id(camera), as flir._frameCounts
_frameCounts = {}


def Counts(camera):
	# The camera's FrameCount; made here for a camera OpenCamera did not open
	entry = _frameCounts.get(id(camera))
	if entry is None:
		entry = _frameCounts[id(camera)] = (camera, FrameCount("The Basler camera"))
	return entry[1]


# Block IDs, as pypylon documents GetBlockID: a USB camera's start at 0 and use
# 64 bits; a GigE camera's start at 1 and wrap at 65535 (unless its Extended ID
# mode is on: 64 bits), and 0 means it has none; UINT64_MAX is an invalid one
BLOCK_ID_WRAPS_AT = 65535
BLOCK_ID_INVALID = 2**64 - 1


class FrameCount(framecount.FrameCount):
	"""
	What a camera loses before its frames reach campy: the frames its block ID
	skipped, and the failed grabs GrabFrame left out. A trigger the camera
	ignored makes no frame and takes no block ID, so it isn't counted here:
	frametimes.TriggerGaps sees it, in the frames' timestamps.
	"""

	def Start(self):
		# Grabbing starts, and the block IDs start over
		self.frameID = None

	def Frame(self, grabResult):
		try:
			blockID = int(grabResult.GetBlockID())
		except Exception:
			blockID = None
		if blockID == BLOCK_ID_INVALID or (blockID == 0 and self.frameID):
			blockID = None # 0 only counts as a USB camera's first
		self.Step(blockID, wrapsAt=BLOCK_ID_WRAPS_AT)


def SaveFramesLost(cam_params, camera):
	"""
	The frames the camera lost before they reached campy, into cam_params
	for metadata.csv, and a line when it lost any, as flir.SaveFramesLost:
	  baslerFramesLost        the frames its block ID skipped, the failed grabs
	                          between two good ones among them; left out when the
	                          camera has no block ID
	  baslerFramesIncomplete  the failed grabs GrabFrame left out
	"""
	entry = _frameCounts.pop(id(camera), None)
	counts = entry[1] if entry is not None else FrameCount(cam_params["cameraName"])
	if counts.counted:
		cam_params["baslerFramesLost"] = counts.lost
	cam_params["baslerFramesIncomplete"] = counts.incomplete
	text = FramesLostText(cam_params["cameraName"], counts)
	if text and cam_params.get("framesLostSaid", True): # campy-aim: off (aim.AimParams)
		Say(text)


def FramesLostText(name, counts):
	# One line on the frames a camera lost before they reached campy; None when it lost none
	incomplete = "{} arrived incomplete and were left out (errors on its USB or network link?).".format(counts.incomplete)
	if counts.lost:
		return "{}: the camera's block ID skipped {} frames: they were lost before reaching campy{}".format(name,
			counts.lost, ". " + incomplete if counts.incomplete else
			" (its USB or network link too slow for this frame size and rate?).")
	if counts.incomplete:
		return "{}: frames were lost before reaching campy. {}".format(name, incomplete)
	return None


def GetImageArray(grabResult):

	return grabResult.Array


# A timestamp counts the camera's clock ticks (pypylon: "the camera specific tick
# count"): 1 GHz, so ns, on USB cameras and ace 2 GigE cameras (a2A), but 125 MHz
# (8 ns) on first-generation ace GigE cameras (acA) without PTP. A GigE camera
# says which in this feature
# (Basler's product documentation, Timestamp)
TICK_FREQUENCY = "GevTimestampTickFrequency"
TICK_FREQUENCY_DEFAULT = 1_000_000_000


def ReadTickFrequency(camera, cam_params):
	"""
	The camera's timestamp ticks per second, into metadata.csv
	(timestampTickFrequency), and into its context, which pylon attaches to
	each of its grab results: GetTimeStamp is given only the grab result. A
	camera that doesn't say keeps the context 0, for TICK_FREQUENCY_DEFAULT.
	"""
	frequency = int(ReadFeature(camera.GetNodeMap(), TICK_FREQUENCY) or 0)
	if frequency > 0:
		camera.SetCameraContext(frequency)
		cam_params["timestampTickFrequency"] = frequency


def GetTimeStamp(grabResult):
	# In seconds, by the camera's clock (ReadTickFrequency)
	return grabResult.TimeStamp * (1 / (grabResult.GetCameraContext() or TICK_FREQUENCY_DEFAULT))


def ReleaseFrame(grabResult):

	grabResult.Release()


def CloseCamera(cam_params, camera):
	Say('Closing {}... Please wait.'.format(cam_params["cameraName"]))
	# Close Basler camera after acquisition stops. Each step whatever the one
	# before did, and what fails is said, not raised (flir.CloseCamera).
	for step, close in (("SaveFramesLost", lambda: SaveFramesLost(cam_params, camera)),
			("StopGrabbing", camera.StopGrabbing), ("Close", camera.Close)):
		try:
			close()
		except Exception as e:
			Say("{}: {} failed as it closed: {}".format(cam_params["cameraName"], step, e))


def CloseSystem(system, device_list):
	del system
	del device_list


