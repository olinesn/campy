"""
campy-aim: aim and focus a rig's cameras, and set their lenses' aperture and
their gain, without recording.

    campy-aim <config> [campy-acquire's options]       a window: every camera, live
    campy-aim <config> --text                          no window: a line per camera each second
    campy-aim <config> --text --seconds 10             ... for 10 s

It reads the config as campy-acquire does (profiles, extends:, the options
after it), names the cameras as campy-acquire does (cameraSerials, or the
names they had at the last recording here: campy/cameranames.py, which it
reads and never changes), and opens each through its make's module
(campy/cameras/; FLIR through Spinnaker or Aravis, as flirBackend says), with
the config's frame size, pixel format, exposure and gain. Every camera runs
free at a low frame rate (--rate, 10 fps), whatever cameraTrigger says, so
no trigger board is needed, and nothing is recorded: no session folder, no
video, no metadata.

For each camera it measures every frame:
  focus      the variance of the image's Laplacian, over the middle of the
             frame (--focus-region centre: the middle half across and down,
             a quarter of the frame) or all of it: higher is sharper. The
             average of the last 3 frames, against its highest since the
             last reset (the peak, held): turning the focus ring past best
             focus, it falls below the peak. A gain change starts the peak
             again, as gain changes the score.
  brightness the mean (0-255), the histogram, and the share of pixels
             clipped at 255 (any channel; a colour camera's raw Bayer
             pixels) and at 0. FLIR cameras on a rig share one exposure
             (cameraExposureTimeInUs) and are balanced with each one's
             gain (cameraGain): open the aperture until the brightest part
             of the arena is just below clipping, then even the cameras out
             with gain.

The window (campy/aimqt.py, PyQt5) shows every camera in a grid, with lines
through its centre and a cross for aiming, the focus region, clipped pixels
in red, its histogram and its numbers; a 1:1 view of one camera's centre for
fine focus; keys to change each camera's gain, and "save gains", which
writes cameraGain into the config file it is set in (campy/configedit.py:
its comments and layout stay). --text prints the same numbers instead, about
once a second, for a computer reached over SSH and for tests.

Run it under the rig's lock where one is used: it opens the cameras, as a
recording does, so it can't run beside one.
"""

import argparse, copy, gc, math, os, sys, threading, time
from collections import deque

import numpy as np

from campy import configurator, cameranames, startup
from campy.cameras import unicam
from campy.utils.utils import Say, ErrorText

DEFAULT_RATE = 10.0 # fps: enough to see the focus ring turn, little for the USB links and the computer
SMOOTH_FRAMES = 3 # the focus score: the average of this many frames, so a noisy frame doesn't set the peak
REGIONS = ("centre", "whole")
CLIPPED = 255
AIM_BUFFERS = 3 # buffers per camera for campy-aim, newest frame only
SLOW_LOAD_S = 2.0 # loading OpenCV took longer: say so, as the cameras open only after it
STOP_EVERY_MS = 200 # --stop-file is looked for this often


# ------------------------------------------------------------------ measuring a frame

def Region(shape, region):
	# The (top, bottom, left, right) the focus score is measured over
	h, w = shape[:2]
	if region == "whole":
		return 0, h, 0, w
	return h // 4, h - h // 4, w // 4, w - w // 4


def Focus(gray, region="centre"):
	"""The variance of the Laplacian over the region: higher is sharper."""
	import cv2
	top, bottom, left, right = Region(gray.shape, region)
	part = gray[top:bottom, left:right]
	if part.size == 0:
		return 0.0
	return float(cv2.Laplacian(part, cv2.CV_32F).var())


def Measure(image, pixelFormat, region="centre"):
	"""
	One frame's numbers: {focus, mean, clipped (%), dark (%), histogram (256
	counts), gray (the frame as Brightness gives it)}. Clipped and dark are counted on the
	frame as the camera sent it (every channel, a Bayer frame's raw pixels).
	"""
	raw = np.asarray(image)
	gray = Brightness(raw, pixelFormat)
	n = max(raw.size, 1)
	return {
		"focus": Focus(gray, region),
		"mean": float(gray.mean()) if gray.size else 0.0,
		"clipped": 100.0 * np.count_nonzero(raw >= CLIPPED) / n,
		"dark": 100.0 * np.count_nonzero(raw == 0) / n,
		"histogram": np.bincount(gray.ravel(), minlength=256)[:256],
		"gray": gray,
		}


def Brightness(image, pixelFormat):
	"""
	A frame as one channel of brightness (uint8): a raw Bayer mosaic
	demosaiced by its pattern first (pixelFormatInput, as campy-acquire's
	camera window does), RGB or BGR as gray, gray as it is.
	"""
	import cv2
	from campy import cameraview
	image = np.asarray(image)
	if image.ndim == 3 and image.shape[2] == 1:
		image = image[:, :, 0]
	code = cameraview.BAYER_CODES.get(str(pixelFormat))
	if code is not None and image.ndim == 2:
		image = cv2.cvtColor(np.ascontiguousarray(image), getattr(cv2, code)) # BGR
		return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
	if image.ndim == 3:
		return cv2.cvtColor(np.ascontiguousarray(image[:, :, :3]),
			cv2.COLOR_BGR2GRAY if str(pixelFormat) == "bgr24" else cv2.COLOR_RGB2GRAY)
	return image


def LoadMeasuring(say=Say, clock=time.monotonic):
	"""
	Load what measuring a frame needs (OpenCV, and the camera window's Bayer
	table, campy/cameraview.py) here, before any camera opens, and say so if
	it is slow. Left to the first frame, it was loaded in a camera's thread,
	and with an OpenCV that takes long to load every camera showed no frame
	for that long: MSYS2's OpenCV (Qt 6, GStreamer, TBB), which campy on
	Aravis runs with on Windows, has taken from 1.5 s to 10 s. Returns the
	seconds it took.
	"""
	start = clock()
	import cv2 # noqa: F401
	from campy import cameraview # noqa: F401
	took = clock() - start
	if took >= SLOW_LOAD_S:
		say("Loading OpenCV took {:.0f} s.".format(took))
	return took


class FocusPeak:
	"""The focus score, averaged over SMOOTH_FRAMES frames, and its highest since the last Reset (the peak)."""

	def __init__(self):
		self.recent = deque(maxlen=SMOOTH_FRAMES)
		self.score = None
		self.peak = None

	def Add(self, focus):
		self.recent.append(focus)
		self.score = sum(self.recent) / len(self.recent)
		if self.peak is None or self.score > self.peak:
			self.peak = self.score
		return self.score

	def Reset(self):
		self.recent.clear()
		self.score = self.peak = None

	def Share(self):
		# The score as a share of the peak (1.0 at the peak), or None
		if self.score is None or not self.peak:
			return None
		return self.score / self.peak


# ------------------------------------------------------------------ one camera

class Camera:
	"""
	One open camera, grabbing in a thread of its own: the newest frame and its
	numbers, its frame rate, and its gain. A gain change asked from another
	thread (Gain) is made by this one, between frames, so the camera's
	library is only ever used from one thread.
	"""

	def __init__(self, cam, camera, cam_params, region="centre"):
		self.cam, self.camera, self.cam_params = cam, camera, cam_params
		self.name = cam_params["cameraName"]
		self.make = cam_params["cameraMake"]
		self.pixelFormat = cam_params.get("pixelFormatInput", "gray")
		self.region = region
		self.lock = threading.Lock()
		self.frame = None # the newest frame, as the camera sent it
		self.numbers = None # its Measure, without the gray frame
		self.gray = None
		self.frames = 0
		self.times = deque(maxlen=30) # when the last frames came (time.monotonic)
		self.started = None # when its grab thread started (time.monotonic)
		self.firstAt = None # when its first frame came (time.monotonic)
		self.focus = FocusPeak()
		self.wanted = None # a gain asked for (dB), made by the grab thread
		self.gainSaid = None # what the last gain change said (a refused one: why)
		self.lost = None # why the camera stopped sending frames, when it did
		self.errors = 0 # grabs with no frame: mostly timeouts, about one a frame at 10 fps (FLIR's waits 50 ms), and incomplete frames
		self.stop = threading.Event()
		self.thread = None
		try:
			self.gain = cam.GainNow(camera) if hasattr(cam, "GainNow") else None
		except Exception as e:
			self.gain = None
			self.gainSaid = "gain unreadable: {}".format(ErrorText(e))
		# (gain, lowest, highest) in dB, or None: its gain can't be read or changed here
		self.gainConfig = cam_params.get("cameraGain")

	# -- the grab thread

	def Start(self):
		self.started = time.monotonic()
		self.thread = threading.Thread(target=self.Run, name="campy-aim " + self.name, daemon=True)
		self.thread.start()
		return self

	def Run(self):
		n = 0
		while not self.stop.is_set():
			if self.wanted is not None:
				self.MakeGain()
			try:
				grab = self.cam.GrabFrame(self.camera, n)
			except unicam.CameraLost as e:
				self.lost = str(e) or "the camera is gone"
				Say("{}: {}. No more frames from it.".format(self.name, self.lost))
				return
			except Exception:
				# A timeout (no frame yet) or an incomplete frame: try again. A camera that sends nothing shows its
				# frame rate falling to 0.
				self.errors += 1
				time.sleep(0.005)
				continue
			try:
				image = np.array(self.cam.GetImageArray(grab), copy=True)
			finally:
				try:
					self.cam.ReleaseFrame(grab)
				except Exception:
					pass
			n += 1
			self.Took(image)

	def Took(self, image):
		# A new frame: measured here, in the camera's thread (OpenCV lets go of Python's lock as it works)
		numbers = Measure(image, self.pixelFormat, self.region)
		gray = numbers.pop("gray")
		with self.lock:
			numbers["score"] = self.focus.Add(numbers["focus"])
			numbers["peak"] = self.focus.peak
			numbers["share"] = self.focus.Share()
			self.frame, self.gray, self.numbers = image, gray, numbers
			self.frames += 1
			now = time.monotonic()
			if self.firstAt is None:
				self.firstAt = now
			self.times.append(now)

	def MakeGain(self):
		wanted, self.wanted = self.wanted, None
		try:
			got = self.cam.SetGain(self.camera, wanted)
		except Exception as e:
			self.gainSaid = "gain {:.1f} dB refused: {}".format(wanted, ErrorText(e))
			return
		if got is None:
			self.gainSaid = "no gain in dB on this camera"
			return
		with self.lock:
			low, high = self.gain[1:] if self.gain else (None, None)
			self.gain = (float(got), low, high)
			self.focus.Reset() # the score scales with the gain: a peak at another gain says nothing
		self.gainSaid = None

	# -- from other threads

	def CanGain(self):
		return self.gain is not None and hasattr(self.cam, "SetGain")

	def Gain(self, db):
		"""Asks for this gain (dB), within the camera's range; the grab thread makes it."""
		if not self.CanGain():
			self.gainSaid = "its gain can't be changed from campy-aim ({})".format(self.make)
			return None
		low, high = self.gain[1], self.gain[2]
		db = round(float(db), 2)
		if low is not None:
			db = max(db, low)
		if high is not None:
			db = min(db, high)
		self.wanted = db
		return db

	def Step(self, step):
		"""The gain up (or down) by step dB, from the one asked for last."""
		now = self.wanted if self.wanted is not None else (self.gain[0] if self.gain else None)
		if now is None:
			return self.Gain(0) if self.CanGain() else None
		return self.Gain(now + step)

	def SetRegion(self, region):
		with self.lock:
			self.region = region
			self.focus.Reset()

	def ResetPeak(self):
		with self.lock:
			self.focus.Reset()

	def Fps(self):
		with self.lock:
			times = list(self.times)
		if len(times) < 2:
			return 0.0
		if time.monotonic() - times[-1] > 2.0:
			return 0.0 # nothing for 2 s
		return (len(times) - 1) / max(times[-1] - times[0], 1e-6)

	def Snapshot(self):
		"""(frame, gray, numbers) of the newest frame, or Nones before the first."""
		with self.lock:
			return self.frame, self.gray, dict(self.numbers) if self.numbers else None

	def GainDb(self):
		with self.lock:
			return self.gain[0] if self.gain else None

	def Line(self):
		"""Its numbers on one line, as --text prints them."""
		_, _, m = self.Snapshot()
		gain = self.GainDb()
		gainText = "gain {:.1f} dB".format(gain) if gain is not None else "gain ?"
		if self.lost:
			return "{}: lost ({})".format(self.name, self.lost)
		if m is None:
			waited = " {:.0f} s after it started".format(time.monotonic() - self.started) if self.started else ""
			return "{}: no frame yet{}, {}".format(self.name, waited, gainText)
		share = m.get("share")
		return "{}: focus {:.1f} ({} of peak {:.1f}), mean {:.0f}, clipped {:.2f}%, dark {:.2f}%, {}, {:.1f} fps".format(
			self.name, m["score"], "{:.0f}%".format(100 * share) if share is not None else "-", m["peak"] or 0.0,
			m["mean"], m["clipped"], m["dark"], gainText, self.Fps())

	def Close(self):
		self.stop.set()
		if self.thread is not None:
			self.thread.join(timeout=5)
		try:
			self.cam.CloseCamera(self.cam_params, self.camera)
		except Exception as e:
			Say("{}: did not close: {}".format(self.name, ErrorText(e)))


# ------------------------------------------------------------------ the rig

class AimError(Exception):
	"""campy-aim can't start: the config, or a camera, says why."""


class SystemsLeftOpen(AimError):
	"""campy-aim can't start, and a camera system did not close as it stopped: it ends at once (Main)."""


def AimParams(params, rate):
	"""
	The config's params for campy-aim: every camera free-running at rate,
	whatever cameraTrigger says (no trigger board), and nothing recorded.
	"""
	params = copy.deepcopy(params)
	params["cameraTrigger"] = "None"
	params["frameRate"] = float(rate)
	params["liveFeed"] = False
	params["displayFrameRate"] = 0
	# Few buffers, the newest frame only: the picture and the focus score keep up with a turning ring even if measuring
	# falls behind (a recording's 100 buffers, oldest first, let them trail it by 6.4 s at 10 fps, measured at 0.3 s
	# a frame)
	params["bufferSize"] = AIM_BUFFERS
	params["bufferMode"] = "NewestOnly"
	# Frames skipped are by design here (the newest only, nothing recorded): no "frame ID skipped" line per camera
	# as it closes, which read as a fault (the counts are still kept in cam_params)
	params["framesLostSaid"] = False
	return params


class Rig:
	"""
	Every camera of a config, open and grabbing, and the config's file to save
	their gains to.
	"""

	def __init__(self, config, argv=(), rate=DEFAULT_RATE, region="centre"):
		self.config = config
		try:
			self.resolved = configurator.Resolve(config, list(argv))
		except configurator.ConfigError as e:
			raise AimError(str(e))
		for note in self.resolved.notes:
			Say(note)
		self.params = AimParams(self.resolved.params, rate)
		self.rate = float(rate)
		self.region = region
		self.systems = None
		self.cameras = []
		self.started = time.monotonic() # campy-aim's start, as near as it can tell: the config read

	def Open(self):
		# When campy-aim can't start, the cameras close here, once OpenCameras has returned: Spinnaker's system is let
		# go of only once nothing holds a camera of it, and OpenCameras' variables held the last camera's, one that
		# had failed its setup (a mono camera asked for rgb24: "Can't clear a camera because something still holds a
		# reference to the camera", a traceback, and exit code 134 as Spinnaker then aborted Python, EVO-X2, 8 December
		# 2026)
		why = self.OpenCameras()
		if why is not None:
			try:
				self.Close()
			except Exception as e:
				raise SystemsLeftOpen("{}\nCould not close the camera systems: {}".format(why, ErrorText(e)))
			raise AimError(why)
		return self

	def OpenCameras(self):
		"""Opens every camera that will and starts it grabbing: None, or why campy-aim can't start."""
		LoadMeasuring()
		params = self.params
		try:
			self.systems = unicam.LoadSystems(params)
		except unicam.LibraryMissing as e: # PySpin or pypylon not installed: one line, not a traceback
			raise AimError(str(e))
		self.systems = unicam.GetDeviceList(self.systems, params)
		try:
			params = unicam.SelectBySerial(self.systems, params)
			# Each name to the camera it had at the last recording here; read, never written (Remember)
			params, naming = cameranames.Name(self.systems, params, self.resolved.sources)
			params["cameraNamedBy"] = naming.how # as campy-acquire's: a camera not found is said as its launch check says it
			if naming.Text():
				Say(naming.Text())
		except unicam.CameraMissing as e:
			return str(e)
		self.params = params
		failed = []
		for n in range(params["numCams"]):
			# A camera not found (not plugged in, or cameraSelection past those found) is said as the launch check
			# says it; it used to stop campy-aim with an IndexError
			one = configurator.CameraParams(params, n)
			missing = unicam.NotFound(one, self.systems)
			if missing:
				failed.append("{} ({})".format(one["cameraName"], missing))
				continue
			cam_params = configurator.ConfigureCamParams(self.systems, copy.copy(params), n)
			name = cam_params["cameraName"]
			cam = unicam.ImportCam(cam_params["cameraMake"], cam_params)
			startup.Begin(cam_params)
			try:
				camera, cam_params = cam.OpenCamera(cam_params)
			except Exception as e:
				startup.Failed(cam_params, ErrorText(e))
				failed.append("{} ({})".format(name, ErrorText(e)))
				continue
			if not cam.StartGrabbing(camera):
				startup.Failed(cam_params, "did not start grabbing")
				failed.append("{} (did not start grabbing)".format(name))
				try:
					cam.CloseCamera(cam_params, camera)
				except Exception:
					pass
				continue
			startup.Ready(cam_params, what="open for aiming", video=False)
			self.cameras.append(Camera(cam, camera, cam_params, self.region).Start())
		if failed:
			Say("Not opened: {}.".format("; ".join(failed)))
		if not self.cameras:
			return "No camera opened."
		Say("{} camera{} free-running at {:g} fps (campy-aim records nothing).".format(len(self.cameras),
			"" if len(self.cameras) == 1 else "s", self.rate))
		return None

	def SetRegion(self, region):
		self.region = region
		for camera in self.cameras:
			camera.SetRegion(region)

	def ResetPeaks(self):
		for camera in self.cameras:
			camera.ResetPeak()

	# -- saving the gains

	def GainSource(self):
		"""The config file cameraGain is set in (the one given when no file sets it), and its line or None."""
		source = self.resolved.sources.get("cameraGain")
		if source is not None and source.kind == configurator.Source.FILE and source.path:
			return source.path, source.line
		return self.resolved.chain[0] if self.resolved.chain else self.config, None

	def Gains(self):
		"""
		cameraGain as it would be saved: one value per camera, in camera order,
		each camera's gain now, the config's for a camera not open or whose gain
		campy-aim can't read; one value for all when they are all the same and
		the config had one. Items past numCams in the config's list are kept.
		"""
		numCams = self.params["numCams"]
		was = self.resolved.params.get("cameraGain")
		wasList = list(was) if isinstance(was, list) else None
		def Configured(n):
			if wasList is None:
				return was
			return wasList[n] if n < len(wasList) else wasList[0] if len(wasList) == 1 else wasList[-1]
		gains = [Configured(n) for n in range(numCams)]
		byName = {camera.name: camera for camera in self.cameras}
		names = self.params["cameraNames"]
		for n in range(numCams):
			camera = byName.get(names[n])
			if camera is not None and camera.CanGain() and camera.GainDb() is not None:
				gains[n] = round(camera.GainDb(), 2)
		if wasList is None and len(set(float(g) for g in gains)) == 1:
			return gains[0]
		if wasList is not None and len(wasList) > numCams:
			gains += wasList[numCams:]
		return gains

	def SaveGains(self):
		"""
		Writes each camera's gain as cameraGain into the config file it is set
		in, keeping every other line of it. Returns what it did, as a line.
		"""
		from campy import configedit
		path, _ = self.GainSource()
		gains = self.Gains()
		text = Yaml(gains)
		try:
			line = configedit.SetValue(path, "cameraGain", text)
		except (configedit.EditError, OSError) as e:
			raise AimError("cameraGain not saved to {}: {}".format(configurator.Shown(path), ErrorText(e)))
		if self.resolved.chain and os.path.abspath(path) != os.path.abspath(self.resolved.chain[0]):
			where = " (the file {} extends: its other configs get these gains too)".format(
				configurator.Shown(self.resolved.chain[0]))
		else:
			where = ""
		return "Saved cameraGain: {} to {}:{}{}.".format(text, configurator.Shown(path), line, where)

	def Close(self):
		for camera in self.cameras:
			camera.Close()
		# Spinnaker's system can be let go of only once nothing holds a camera of it ("Can't clear a camera because
		# something still holds a reference to the camera", and Spinnaker then aborts Python as it ends): not these,
		# nor startup's ready line, which keeps the last camera's params (with its camera) until End
		for camera in self.cameras:
			camera.camera = camera.cam_params = camera.cam = None
		self.cameras = []
		startup.End()
		gc.collect()
		if self.systems is not None:
			systems, self.systems = self.systems, None
			unicam.CloseSystems(systems, self.params)


def Yaml(value):
	# cameraGain as the config writes it: 3, or [3, 4.5, 0]
	if isinstance(value, list):
		return "[" + ", ".join(Yaml(v) for v in value) + "]"
	try:
		return "{:g}".format(float(value))
	except (TypeError, ValueError):
		return str(value)


# ------------------------------------------------------------------ --text

def FirstFrameLine(rig, camera):
	"""How long a camera took to send its first frame, from its start and from campy-aim's, said once by --text."""
	return "{}: first frame {:.1f} s after it started, {:.1f} s after campy-aim did".format(camera.name,
		camera.firstAt - camera.started, camera.firstAt - rig.started)


def RunText(rig, seconds=None, every=1.0, out=Say, stop=None):
	"""Each camera's numbers, a line each, every `every` seconds, for `seconds` (None: until Ctrl-C, or until the
	file stop is there)."""
	start = time.monotonic()
	next_at = start + every
	told = set() # the cameras whose first frame has been said
	try:
		while seconds is None or time.monotonic() - start < seconds:
			if stop and os.path.exists(stop):
				out("Stopped (the stop file {}).".format(stop))
				break
			now = time.monotonic()
			if now < next_at:
				time.sleep(min(0.05, next_at - now))
				continue
			next_at += every
			out("[{:.0f} s]".format(now - start))
			for camera in rig.cameras:
				out("  " + camera.Line())
			for camera in rig.cameras:
				if camera.firstAt is not None and camera not in told:
					told.add(camera)
					out("  " + FirstFrameLine(rig, camera))
	except KeyboardInterrupt:
		out("Stopped (Ctrl-C).")
	return 0 if all(camera.frames for camera in rig.cameras) else 1


# ------------------------------------------------------------------ command line

def Parser():
	p = argparse.ArgumentParser(prog="campy-aim", description="Aim and focus a rig's cameras, and set their "
		"aperture and gain, without recording. Every option campy-acquire takes after the config (--cameraGain, "
		"--cameraExposureTimeInUs, ...) is taken too.")
	p.add_argument("config", help="The campy config (a rig profile, or a config that extends one)")
	p.add_argument("--text", action="store_true", help="No window: each camera's focus, brightness and clipping "
		"printed about once a second (over SSH)")
	p.add_argument("--seconds", type=float, default=None, help="End after this many seconds (default: when the "
		"window is closed, or at Ctrl-C)")
	p.add_argument("--rate", type=float, default=DEFAULT_RATE, help="Every camera free-runs at this frame rate "
		"(fps), whatever cameraTrigger says")
	p.add_argument("--focus-region", choices=REGIONS, default="centre", help="The focus score over the middle of "
		"the frame (half its width and height) or all of it")
	p.add_argument("--every", type=float, default=1.0, help="--text: seconds between lines")
	p.add_argument("--gain-step", type=float, default=1.0, help="The window's gain keys change the gain by this "
		"(dB); with Shift by a tenth of it")
	p.add_argument("--png", default=None, help="The window: save it as a PNG at the end (for checks)")
	p.add_argument("--stop-file", default=None, help="End, closing the cameras, once this file is there (the "
		"panel's Close campy-aim writes it)")
	return p


def Main(argv=None):
	args, rest = Parser().parse_known_args(argv)
	if not (args.rate > 0):
		Say("--rate is frames per second, above 0.")
		return 2
	try:
		rig = Rig(args.config, rest, rate=args.rate, region=args.focus_region)
	except AimError as e:
		Say(str(e))
		return 1
	window = not args.text
	if window:
		try:
			from campy import aimqt
		except ImportError as e:
			Say("No window here ({}): campy-aim --text prints the numbers instead.".format(e))
			return 1
	try:
		rig.Open()
	except AimError as e:
		Say(str(e))
		if isinstance(e, SystemsLeftOpen):
			# Ends at once, as below: Spinnaker's own clean-up of a system that did not close aborts Python (134)
			sys.stdout.flush()
			sys.stderr.flush()
			os._exit(1)
		return 1
	code = 1
	try:
		if window:
			code = aimqt.Run(rig, args)
		else:
			code = RunText(rig, args.seconds, args.every, stop=args.stop_file)
	finally:
		try:
			rig.Close()
		except Exception as e:
			# A camera system that did not close: ends at once, as campy-acquire does (campy.EndNow)
			Say("Could not close the camera systems: {}".format(ErrorText(e)))
			sys.stdout.flush()
			os._exit(code or 1)
	return code


if __name__ == "__main__":
	sys.exit(Main())
