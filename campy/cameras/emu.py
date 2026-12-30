"""
Emulated cameras (cameraMake: "emu"): each plays a recorded clip as if it were
a camera, at the configured frame rate, looping back to the clip's start when
it runs out. They stand in for real cameras in tests that need no hardware,
campy-live's included:
	* With pixelFormatInput "gray", each frame has one channel (height x width),
	  as a Mono8 FLIR camera's does (imageio's reader gave every clip 3).
	* In campy-acquire, every emulated camera times its frames from one start,
	  which campy's main process sets once every camera is ready (StartClock),
	  as a hardware trigger starts them all: frame n reaches the computer at
	  the same moment on every camera.
	* The loop back to the clip's start does not pause: ffmpeg loops the clip.
	* Each frame's timestamp (GetTimeStamp) is when it was due, its pulse's
	  time on the camera's clock, as a triggered camera stamps a frame at its
	  exposure, not when campy reads it: a frame a busy computer reads late
	  still has its own pulse's time.

Faults, for tests of campy's recording watch (campy/watch.py): the
environment variable CAMPY_EMU_FAULTS makes emulated cameras fail as real
ones do. Faults separated by ";", each <camera>:<kind>@<frame>[+<seconds>],
camera a camera index or * (every camera), from its frame-th frame on:
	stall   no frame for <seconds> (as when the trigger pauses), then frames
	        again, on time (the frames meanwhile were never taken): the
	        frame comes <seconds> after it was due, on the shared start's
	        time, so every camera's pause is the same length
	stop    no frame ever again (a trigger that stopped)
	miss    no frame for one trigger pulse (as when a camera is still busy
	        with the last), or for as many as follow the "+": its next
	        frame is the pulse after's, so from there on its frames are
	        behind the other cameras' of the same number
	lost    the camera is gone (unplugged): unicam.CameraLost; with
	        <seconds>, plugged back in that long after (Reopen opens it
	        again, cameraReconnect), its clock started again at 0 as a
	        FLIR camera's is, its next frame on the next pulse, and its
	        own pulses from there, whatever numbers campy gives its frames
	held    the camera's process is held up for <seconds> just as the
	        frame comes, as by a busy computer: campy reads it, and the
	        frames due meanwhile, late and all at once, each with its own
	        pulse's timestamp. At the frame a "lost" camera went at, it is
	        its first frame back
	late    the camera takes <seconds> more to open, so it is ready late (its frame: 0, not used). One that fails to
	        open needs no fault: leave its clip out. It says so once its process takes a Ctrl-C (LATE)
	free    the camera runs free: its frames come from when it is ready,
	        not from campy's start (its frame: 0, not used)
"*:stall@60+5" pauses every camera after 60 frames for 5 s; "1:lost@20+5"
unplugs camera 1 at its frame 20, and plugs it back in 5 s later;
"1:miss@20" makes camera 1 miss the pulse of its frame 20.
"""

from campy.cameras import unicam
from campy.utils.utils import Say
from campy import startup
import os
import signal
import time
import logging
import sys
import numpy as np
from collections import deque
import csv
import imageio_ffmpeg


# How long GrabFrame waits for the shared start before it gives up, as a
# triggered camera's does for its next frame (FrameWatch says nothing about it)
WAIT_FOR_START_SEC = 0.05

# A stall's last no-frame grab is this long before its frame is due: the grab after it waits for the frame, as a
# triggered camera's waits for its pulse, so a poll a busy computer holds up does not make that frame late
STALL_WAKE_SEC = 0.25

# Plugged back in: how often its clip is read on to the present before its next pulse is chosen (each time there is less left)
CATCH_UPS = 10

# Frame 0 comes this long after campy's main process says go (StartClock), so
# that every camera process has read the start before it is due
START_LEAD_SEC = 0.1

# What a camera with the fault "late" says as it begins to open
LATE = "emulated: it takes longer to open"

# Set in each camera process (campy.RunCamera): the start its frames are timed
# from, shared with campy's main process (a multiprocessing Value of
# time.perf_counter(), 0 until the main process sets it). None outside
# campy-acquire: each camera then starts its own clock at its first frame.
_start = None


def SetStartClock(start):
	global _start
	_start = start


def StartClock(start, lead=START_LEAD_SEC):
	"""
	In campy's main process, once every camera is ready (where it starts the
	trigger): every emulated camera's frame 0 comes lead seconds from now, and
	frame n n frame periods after it. time.perf_counter() is the same clock in
	every process, on Windows, Linux and macOS.
	"""
	if start is not None:
		start.value = time.perf_counter() + lead


class NotStarted(Exception):
	# campy's main process has not said go yet (StartClock)
	pass


class Clip:
	"""
	A clip's frames, one after another, from its start again once they run
	out, from one ffmpeg that loops the clip itself (-stream_loop -1). gray:
	one channel per frame, ffmpeg's gray (the clip's luma), else RGB. Going
	back to frame 0 with imageio's reader started ffmpeg again, which held up
	the frame after the clip's last for 110-150 ms.
	"""

	def __init__(self, path, gray=False):
		self.path = path
		self.channels = 1 if gray else 3
		self.frames = None
		self.Open()
		# The first frame now: a clip that cannot be read fails here, as its camera opens
		self.last = self.Read()
		self.pos = 0 # the number of the frame read last, counting on through the loops

	def Open(self):
		self.frames = imageio_ffmpeg.read_frames(self.path, pix_fmt="gray" if self.channels == 1 else "rgb24",
			bits_per_pixel=8 * self.channels, input_params=["-stream_loop", "-1"])
		meta = next(self.frames)
		self.width, self.height = meta["size"]
		self.fps = meta.get("fps")

	def Read(self):
		try:
			data = next(self.frames)
		except StopIteration:
			raise IOError("{}: no frames".format(self.path))
		shape = (self.height, self.width) if self.channels == 1 else (self.height, self.width, 3)
		return np.frombuffer(data, np.uint8).reshape(shape).copy() # writable, as imageio's were

	def get_data(self, index):
		# Frame index, counting on through the loops: unicam.GrabFrames asks for
		# 0, 1, 2, ..., or the same one again
		if index < self.pos:
			self.frames.close()
			self.Open()
			self.last, self.pos = self.Read(), 0
		while self.pos < index:
			self.last = self.Read()
			self.pos += 1
		return self.last

	def close(self):
		self.frames.close()


FAULTS_ENV = "CAMPY_EMU_FAULTS"


class NoFrame(Exception):
	# No frame (a fault: stall, stop), as a triggered camera's grab that times out
	pass


def Faults(n_cam, text=None):
	"""This camera's faults from CAMPY_EMU_FAULTS: [(kind, frame, seconds)]."""
	text = os.environ.get(FAULTS_ENV, "") if text is None else text
	out = []
	for item in filter(None, (t.strip() for t in text.split(";"))):
		camera, rest = item.split(":", 1)
		kind, rest = rest.split("@", 1)
		frame, _, seconds = rest.partition("+")
		if camera.strip() in ("*", str(n_cam)):
			out.append((kind.strip(), int(frame), float(seconds or 0)))
	return out


class EmulatedCamera:
	# A clip served as a camera's frames, at the configured frame rate
	def __init__(self, clip, frameRate, start=None, faults=()):
		self.clip = clip
		self.framePeriod = 1.0 / frameRate if frameRate > 0 else 0.0
		self.start = start # shared with campy's main process (SetStartClock), or None
		self.startTime = None
		self.faults = list(faults) # (kind, frame, seconds): see Faults
		self.stalled = None # when the stall now going began
		self.goneAt = None # lost: when it was unplugged (time.perf_counter)
		self.resume = False # plugged back in: its next frame is the next pulse's
		self.due = None # when the frame get_data returned last was due (time.perf_counter): its timestamp
		self.pulse = None # plugged back in: its next frame's pulse, its own count from then on
		self.clockStart = 0.0 # its clock's 0 (time.perf_counter): when it was plugged back in (Reopen)
		self.baseGain = self.gain = 0.0 # dB: the config's cameraGain, and the gain now (SetGain)

	def Fault(self, frameNumber):
		# Raises what this frame's fault makes the camera do, if it has one
		for kind, frame, seconds in self.faults:
			if frameNumber < frame:
				continue
			if kind == "lost":
				if self.goneAt is None:
					# When campy asked for the frame and was told the camera is gone, as unicam times its looks for
					# it from (WaitForCamera, every RECONNECT_EVERY_S): its look at <seconds> finds it back
					self.goneAt = time.perf_counter()
				raise unicam.CameraLost("emulated: the camera is gone")
			if kind == "miss":
				if frameNumber == frame:
					self.faults.remove((kind, frame, seconds))
					self.pulse = (frameNumber if self.pulse is None else self.pulse) + max(1, int(seconds))
					return self.Fault(frameNumber) # another of this frame's, if it has one
				continue
			if kind == "stop":
				time.sleep(0.02)
				raise NoFrame("emulated: no frame (stopped)")
			if kind == "stall" and frameNumber == frame:
				# The trigger's pause, on the trigger's own time: this frame comes seconds after it was due, the same
				# for every camera, which share one start. (It was timed from when each camera asked for the frame,
				# and ended at the first of its 20 ms polls after that: on a busy computer cameras came back up to
				# a pulse apart, and later than the pause, 29 November 2026.)
				now = time.perf_counter()
				if self.stalled is None:
					self.stalled = self.startTime + frame * self.framePeriod + seconds if self.framePeriod > 0 else \
						now + seconds # no frame rate: no pulses to time it by
				left = self.stalled - now - (STALL_WAKE_SEC if self.framePeriod > 0 else 0.0)
				if left > 0:
					time.sleep(min(0.02, left))
					raise NoFrame("emulated: no frame (stalled)")
				# Frames again, on time: the frames due meanwhile were never taken. Its grab now waits for the
				# frame as every other frame's does (get_data), so the frame is no later than they are
				self.startTime += seconds
				self.stalled = None
				self.faults.remove((kind, frame, seconds))
				return

	def Start(self, wait=WAIT_FOR_START_SEC):
		# When frame 0 is due: the shared start, once campy's main process has
		# set it (raises NotStarted after waiting wait seconds for it), or now
		if self.startTime is None:
			if self.start is None:
				self.startTime = time.perf_counter()
			else:
				deadline = time.perf_counter() + wait
				while not self.start.value:
					if time.perf_counter() >= deadline:
						raise NotStarted("waiting for campy to start the emulated cameras")
					time.sleep(0.001)
				self.startTime = self.start.value
		return self.startTime

	def Back(self):
		# Reopen: plugged back in, once its lost fault's seconds have passed since it was unplugged
		for fault in self.faults:
			kind, frame, seconds = fault
			if kind == "lost" and self.goneAt is not None:
				if seconds <= 0 or time.perf_counter() - self.goneAt < seconds:
					return False
				self.faults.remove(fault)
				self.goneAt, self.resume = None, True
				return True
		return False

	def NextPulse(self, frameNumber, start):
		# The next pulse, once the clip has been read on to it: the frames of the time it was gone, 150 for 5 s at 30 fps.
		# (They were read after the pulse was chosen, so on a busy computer, where that took 0.2 to 0.5 s and not 10 ms,
		# the first frames back were all late, as no camera's are, and campy numbered them up to 16 too high, 29 December 2026)
		read = frameNumber
		for _ in range(CATCH_UPS):
			pulse = max(frameNumber, int(np.ceil((time.perf_counter() - start) / self.framePeriod)))
			if pulse <= read:
				break
			self.clip.get_data(pulse - 1)
			read = pulse
		return pulse

	def get_data(self, frameNumber):
		asked = frameNumber
		start = self.Start()
		if self.faults:
			self.Fault(frameNumber)
			start = self.startTime
		if self.resume and self.framePeriod > 0:
			# Back after it was unplugged: the trigger went on meanwhile, so its next frame is the next pulse's
			self.resume = False
			self.pulse = self.NextPulse(frameNumber, start)
		if self.pulse is not None:
			# Since then, one pulse a frame, its own, whatever number campy asks for: a real camera keeps to its
			# pulses, so a first frame back that campy numbered off stays that far off the other cameras' frames of
			# the same number for the rest of the recording, as it would with real cameras. (It followed campy's
			# number, and moved its clock with it, until campy numbered that frame by the pulses' times, unicam.
			# PulseClock: so the end-to-end test could not see a number off)
			frameNumber, self.pulse = self.pulse, self.pulse + 1
		# The frame first, then the wait until its time (relative to frame 0):
		# reading it does not make it late
		img = self.clip.get_data(frameNumber)
		due = start + frameNumber * self.framePeriod
		delay = due - time.perf_counter()
		if delay > 0:
			time.sleep(delay)
		for fault in [f for f in self.faults if f[0] == "held" and asked >= f[1]]:
			self.faults.remove(fault)
			time.sleep(fault[2])
		# Its timestamp: when it was due, as a triggered camera's is its pulse's, however late it is read. (It was the
		# time campy read it: on a busy computer every frame read a little late stretched a recording's timestamps,
		# and campy-align found a period 1.8% long and a camera's 63-pulse gap 62 pulses, on GitHub's Windows
		# runner, 29 November 2026.) No frame rate: no pulses, the time it is read
		self.due = due if self.framePeriod > 0 else time.perf_counter()
		return img

	def Stamp(self):
		# The timestamp of the frame get_data returned last, on this camera's clock (from 0 when plugged back in)
		return self.due - self.clockStart

	def close(self):
		self.clip.close()


def LoadSystem(params):
	# One emulated device per camera, named emu0, emu1, ...: cameraSelection
	# indexes into this list. (It was the string "emu", so cameras past the
	# third indexed past its last character.)
	selection = params.get("cameraSelection", [])
	if not isinstance(selection, list):
		selection = [selection]
	count = max([params["numCams"]] + [s + 1 for s in selection if isinstance(s, int)])
	# CAMPY_EMU_SERIALS: the emulated driver lists its cameras in this order ("emu1,emu0"), as a real one's order
	# changes when cables move to other USB ports (tests of campy/cameranames.py)
	order = [s.strip() for s in os.environ.get("CAMPY_EMU_SERIALS", "").split(",") if s.strip()]
	if order:
		return order
	return ["emu{}".format(n) for n in range(count)]


def GetDeviceList(system):

	return system


def LoadDevice(systems, params, cam_params):

	return cam_params


def GetSerialNumber(device):

	return device


def GetModelName(camera):

	return "Emulated_Camera"


def ClipPath(cam_params):
	# <videoFolder>/<cameraName>/<videoFilename without its first 3 characters>:
	# videoFilename "emuclip.mp4" plays clip.mp4. The clip is in the configured
	# videoFolder, not in this run's session folder.
	videoFileName = cam_params["videoFilename"][3:len(cam_params["videoFilename"])]
	folder = cam_params.get("videoFolderRoot", cam_params["videoFolder"])
	return os.path.join(folder, cam_params["cameraName"], videoFileName)


def ClipSize(path):
	"""
	(width, height) of the clip's frames, as Clip reads them (the size its
	camera sends), from ffmpeg's header without decoding a frame. For the
	launch check, before any camera opens. Raises OSError when the clip cannot
	be read.
	"""
	frames = imageio_ffmpeg.read_frames(path, pix_fmt="gray", bits_per_pixel=8)
	try:
		return tuple(int(v) for v in next(frames)["size"])
	finally:
		frames.close()


def ClipFrames(path, timeout=30):
	"""
	How many frames the clip has, so that a recording of it says where each
	loop starts again (metadata.csv's clipFrames: campy frame n is the clip's
	frame (n - 1) % clipFrames). campy-label-pack splits a replay's test sets
	on the clip's own minutes with it. From the packets' timestamps, nothing
	decoded (segments.CountFrames): seconds for an hour. None when they
	can't be counted.
	"""
	from campy import segments
	places = []
	try:
		segments.CountFrames(path, None, 0, beyond=places, timeout=timeout)
	except segments.Uncounted:
		return None
	return len(set(places)) or None


def OpenCamera(cam_params):
	faults = Faults(cam_params.get("n_cam", 0))
	late = sum(seconds for kind, _, seconds in faults if kind == "late")
	if late > 0:
		# Said once a Ctrl-C stops this camera cleanly (writer.WriteFrames sets that up as the camera opens): before, it ends
		# the process where it is, and a test that pressed it then failed on a busy computer (CI, 29 December 2026)
		until = time.monotonic() + late
		while signal.getsignal(signal.SIGINT) is signal.default_int_handler and time.monotonic() < until:
			time.sleep(0.01)
		Say("{}: {} ({:g} s).".format(cam_params["cameraName"], LATE, late))
		time.sleep(max(0.0, until - time.monotonic()))

	# Open video reader for emulation
	full_file_name = ClipPath(cam_params)
	# pixelFormatInput "gray": one channel, as a Mono8 camera's frames (imageio read them as RGB)
	clip = Clip(full_file_name, gray=str(cam_params.get("pixelFormatInput")) == "gray")
	camera = EmulatedCamera(clip, cam_params["frameRate"],
		None if any(kind == "free" for kind, _, _ in faults) else _start, faults)
	try:
		camera.baseGain = camera.gain = float(cam_params.get("cameraGain", 0) or 0)
	except (TypeError, ValueError):
		pass

	# The clip's frame size, for the writer (which waits for it) and metadata
	cam_params = unicam.SetFrameSize(cam_params, clip.width, clip.height, "the clip's frame size")
	cam_params['cameraModel'] = GetModelName(camera)
	frames = ClipFrames(full_file_name)
	if frames:
		cam_params['clipFrames'] = frames

	startup.Step("Opened {} emulation.".format(cam_params["cameraName"]))
	startup.Setting("clip", "playing {}".format(os.path.basename(full_file_name)))
	return camera, cam_params


def LoadSettings(cam_params, camera):

	return cam_params


def StartGrabbing(camera):

	return True


class Grab:
	# A grabbed frame: its image, and its timestamp (s) on the camera's clock, the time its pulse came (Stamp)
	__slots__ = ("image", "stamp")

	def __init__(self, image, stamp):
		self.image, self.stamp = image, stamp


def GrabFrame(camera, frameNumber):

	image = camera.get_data(frameNumber)
	if camera.gain != camera.baseGain:
		image = Brighter(image, camera.gain - camera.baseGain)
	return Grab(image, camera.Stamp())


# campy-aim's gain (campy/aim.py), for tests: the clip is the picture at the config's cameraGain, and a gain changed
# from there scales its brightness as a camera's gain would (dB of amplitude), clipped at 255
GAIN_RANGE = (0.0, 48.0)


def Brighter(image, db):
	return np.clip(image.astype(np.float32) * 10 ** (db / 20.0), 0, 255).astype(np.uint8)


def GainNow(camera):
	# (gain, lowest, highest) in dB
	return (camera.gain,) + GAIN_RANGE


def SetGain(camera, db):
	# The gain while it runs, within GAIN_RANGE; the gain set
	camera.gain = min(max(float(db), GAIN_RANGE[0]), GAIN_RANGE[1])
	return camera.gain


def GetImageArray(grabResult):

	return grabResult.image


# Its clock: time.perf_counter() from 0, started again at 0 when it is plugged back in (Reopen), as a FLIR camera's
# is when it powers up; each frame's timestamp the time it was due on it (EmulatedCamera.Stamp)
def GetTimeStamp(grabResult):

	return grabResult.stamp


def Reopen(cam_params, camera):
	"""
	cameraReconnect (unicam.WaitForCamera): the emulated camera again, once
	its lost fault's seconds have passed (CAMPY_EMU_FAULTS "1:lost@20+5"),
	its clock from 0; None while it is still gone.
	"""
	if not camera.Back():
		return None
	camera.clockStart = time.perf_counter()
	Say("{}: the emulated camera is plugged back in.".format(cam_params["cameraName"]))
	return camera


def ReleaseFrame(grabResult):

	del grabResult


def CloseCamera(cam_params, camera):
	Say('Closing {}... Please wait.'.format(cam_params["cameraName"]))
	# Close camera after acquisition stops; what fails is said, not raised
	try:
		camera.close()
	except Exception as e:
		Say("{}: the clip did not close: {}".format(cam_params["cameraName"], e))


def CloseSystem(system, device_list):
	del system
	del device_list
