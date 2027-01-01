"""
CamPy: Python-based multi-camera recording software.
Integrates machine vision camera APIs with ffmpeg real-time compression.
Outputs one MP4 video file and metadata files for each camera

"campy" is the main console. 
User inputs are loaded from config yaml file using a command line interface (CLI) 
configurator parses the config arguments (and default params) into "params" dictionary.
configurator assigns params to each camera stream in the "cam_params" dictionary.
	* Camera index is set by "cameraSelection".
	* If param is string, it is applied to all cameras.
	* If param is list of strings, it is assigned to each camera, ordered by camera index.
Camera streams are acquired and encoded in parallel using multiprocessing.

Usage: 
campy-acquire ./configs/campy_config.yaml
"""

import os, time, sys, copy, logging, threading, queue, traceback
from collections import deque
import multiprocessing as mp
from campy import writer, configurator, preflight, newfiles, keepawake, stopfile, defaults, manifest, status, watch, statusline, \
	acquireview, updater
from campy.trigger import trigger
from campy.cameras import unicam, emu
from campy import calibrate, cameranames
from campy.utils.utils import HandleKeyboardInterrupt, Say, ErrorText, StartPrinter, StopPrinter

# What session.json is made from, in the main process (OpenSystems): the
# params as the config made them, where each came from, the defaults that
# changed which this run relies on, and the computer's details, read meanwhile
configured = sources = None
defaultWarnings = []
probe = None


def OpenSystems():
	global configured, sources, defaultWarnings, probe
	# Configure parameters: a config campy can't use stops here, with every
	# problem in it, before anything opens
	try:
		params = configurator.ConfigureParams()
	except configurator.ConfigError as e:
		print(e, flush=True)
		sys.exit(1)
	if mp.current_process().name == "MainProcess":
		updating = updater.Updating() # campy-update moves campy's own files: no recording starts meanwhile
		if updating:
			print(updating, flush=True)
			sys.exit(1)
		if updater.NotInUse():
			print(updater.NotInUse(), flush=True)
		probe = manifest.Probe()
		# where each value came from: "default", "file" (the config, or a file it extends) or
		# "command line" (configurator.Resolved.sources has the file and line)
		configured, sources = copy.deepcopy(params), configurator.Sources()
		defaultWarnings = configurator.DefaultWarnings(params, sources)
		if defaultWarnings:
			print(defaults.Message(defaultWarnings), flush=True)

	# A recording never replaces one: stop now, before anything opens, if any
	# file it would write is already there, whatever preflight is set to. Each
	# run records into a new folder of its own (sessionFolder), made in Main;
	# the camera processes are told which. A folder given by another program
	# (sessionPath, campy-session) instead of a new one may already hold
	# that program's own files, but none of the recording's. A stop file
	# already there would stop the recording as it starts (stopFile).
	if mp.current_process().name == "MainProcess":
		try:
			given = newfiles.GivenSession(params)
			if given:
				newfiles.UseSession(params, given)
				newfiles.Check(params)
			elif newfiles.SessionFolders(params):
				newfiles.CheckNames(params)
			else:
				newfiles.Check(params)
			stopfile.Check(params)
		except (newfiles.WouldOverwrite, stopfile.AlreadyThere) as e:
			print(e, flush=True)
			sys.exit(1)
	elif os.environ.get(newfiles.SESSION_ENV):
		params = newfiles.UseSession(params, os.environ[newfiles.SESSION_ENV])

	# Load Camera Systems and Devices. A camera library not installed (PySpin, pypylon) stops here, in one line
	try:
		systems = unicam.LoadSystems(params)
	except unicam.LibraryMissing as e:
		print(e, flush=True)
		sys.exit(1)
	systems = unicam.GetDeviceList(systems, params)
	try:
		params = unicam.SelectBySerial(systems, params) # cameraSerials: each name to its own camera
		# Without cameraSerials, each name to the serial it had at the last recording here (campy/cameranames.py);
		# each camera process opens the serial the main process chose
		if mp.current_process().name == "MainProcess":
			params, naming = cameranames.Name(systems, params, sources)
			cameranames.Hand(naming)
			params["cameraNamedBy"] = naming.how
			if naming.Text():
				print(naming.Text(), flush=True)
		else:
			params = cameranames.Follow(systems, params)
	except unicam.CameraMissing as e:
		if mp.current_process().name == "MainProcess":
			print(e, flush=True)
		unicam.CloseSystems(systems, params)
		sys.exit(1)

	# Check that this configuration fits this computer, before anything starts.
	# Every camera process re-imports this module, so only the parent checks.
	if mp.current_process().name == "MainProcess":
		try:
			preflight.Run(systems, params)
		except preflight.PreflightError as e:
			print(e, flush=True)
			unicam.CloseSystems(systems, params)
			sys.exit(1)
		# The names this recording goes by, for the next one: not when cameraSerials or cameraSelection picked them, so
		# that a profile that pins some cameras (a one-camera config) never moves another profile's names; nor with
		# rememberCameraNames: False, which leaves the memory as it was (cameranames.Remembering)
		if naming.how in ("remembered", "listing order") and cameranames.Remembering(params):
			problem = cameranames.Remember(params, naming.serials, systems=systems)
			if problem:
				print(problem, flush=True)

	# The trigger starts in Main, in this process only, once every camera is
	# grabbing. (Each camera process re-imports this module, so anything here
	# runs once per camera too.)
	return systems, params


def CloseSystems(systems, params):
	# Each step whatever the one before did: the trigger stops even when a
	# camera system does not close, and the other way round
	try:
		trigger.StopTriggers(systems, params)
	except Exception as e:
		Say("Could not stop the trigger: {}".format(ErrorText(e)))
	global systemsLeftOpen
	try:
		unicam.CloseSystems(systems, params)
	except Exception as e:
		systemsLeftOpen = True
		Say("Could not close the camera systems: {}".format(ErrorText(e)))


# A camera system that did not close (CloseSystems): its driver's objects are left as they are, and campy-acquire
# ends without Python's own clean-up of them (EndNow). Spinnaker's, after its system did not close (-1004, "Can't
# clear a camera because something still holds a reference to the camera"), threw in C++ as Python ended and
# aborted campy with exit code 134, after the recording was saved (a camera whose USB link stuck as it was plugged
# back in, EVO-X2, 30 November 2026)
systemsLeftOpen = False


def ExitCode(code):
	# A SystemExit's code as the process's exit code, as Python gives it
	if code is None:
		return 0
	if isinstance(code, int):
		return code
	print(code, file=sys.stderr, flush=True)
	return 1


def EndNow(code):
	# Ends campy-acquire with this exit code, without the camera drivers' own clean-up, as the camera processes end
	# (RunCamera). Everything is saved and said by then: Main's own ends have run.
	Say("campy-acquire ends now with exit code {}, without the camera drivers' own clean-up: a camera system did not "
		"close, and that clean-up could crash it.".format(code))
	try:
		logging.shutdown()
		sys.stdout.flush()
		sys.stderr.flush()
	finally:
		os._exit(code)


def AcquireOneCamera(n_cam):
	# Initialize param dictionary for this camera stream
	cam_params = configurator.ConfigureCamParams(systems, params, n_cam)

	# Initialize queues for the video writer and stop messages, and for
	# whether the camera opened; and what the camera thread and the writer tell
	# each other, and what went wrong (unicam.Recording)
	recording = unicam.Recording()

	# Its files are campy's own, empty (Main made them, newfiles.Claim): if
	# any holds something, this camera records nothing, and opens nothing
	try:
		newfiles.CheckCamera(cam_params)
	except newfiles.WouldOverwrite as e:
		recording.cameraError = str(e)
		Say("{}: {}".format(cam_params["cameraName"], e))
		unicam.SignalReady(cam_params, False, newfiles.FILES_TAKEN)
		return recording

	writeQueue = deque()
	stopReadQueue = deque([],1)
	stopWriteQueue = deque([],1)
	openQueue = deque([],1)

	# The cameras are shown in one campy-live-view window, from the live feed (Main, campy/acquireview.py),
	# never in a window per camera

	# Start grabbing frames ("producer" thread)
	grab = threading.Thread(
		target = unicam.GrabFrames,
		daemon = True,
		args = (cam_params, writeQueue, stopReadQueue, stopWriteQueue, openQueue, recording,),
		)
	grab.start()

	# Start video file writer (main "consumer" process), once the camera is
	# open: opening it can change the frame size
	writer.WriteFrames(cam_params, writeQueue, stopReadQueue, stopWriteQueue, openQueue, recording=recording)

	# The camera thread saves metadata once the writer is done, with the frames
	# ffmpeg took: the process waits for it
	grab.join()
	return recording


def SessionFolder(params):
	# This run's folder: its videoFolder, which is the session's own with sessionFolder (newfiles.UseSession)
	folder = params.get("videoFolder")
	return folder if isinstance(folder, str) else None


def InitCameraProcess(readyQueue):
	# Each camera process reports here when its camera is grabbing
	unicam.SetReadyQueue(readyQueue)


def RunCamera(n_cam, readyQueue, done, start=None, stop=None, counters=None):
	# One camera process: records its camera, then tells Main what went wrong,
	# if anything (done: unicam.TellMain). One that ends without saying died,
	# and Main says so. start: when an emulated camera's frame 0 is due, which
	# Main sets once every camera is ready (cameras/emu.py StartClock). stop:
	# set by Main when a stop file asks for a stop (stopFile), or its watch
	# (the disk is nearly full), which then stops the camera as Ctrl-C does
	# (unicam.StopRequested). counters: every camera's, which Main's recording
	# watch reads (status.py).
	# What it says is written by a thread of its own, so that a slow console
	# or log file never holds up its camera; all of it, before it ends
	StartPrinter()
	# With the main process's status line on the console, each line clears it first (statusline.py)
	statusline.Child()
	try:
		InitCameraProcess(readyQueue)
		unicam.SetMainConnection(done)
		unicam.SetStopRequest(stop)
		emu.SetStartClock(start)
		status.Set(counters, n_cam)
		# Not throttled should standby start anyway (Windows); released as it ends
		keepawake.KeepAwake(params.get("keepAwake", True), whole=False).Start()
		recording = AcquireOneCamera(n_cam)
		readyQueue.close()
		readyQueue.join_thread()
		unicam.TellMain(("done", recording.Failures()))
		done.close()
	finally:
		StopPrinter()
	# Then it ends at once, as campy's pool workers did (they were terminated):
	# without running the camera drivers' own cleanup at exit, which campy has
	# never run, and which could otherwise crash or hang after a good recording
	os._exit(0)


def Main():
	"""
	campy-acquire. Ends as Python ends a program, unless a camera system did
	not close: then at once with the same exit code (EndNow).
	"""
	try:
		Record()
	except SystemExit as e:
		if systemsLeftOpen:
			EndNow(ExitCode(e.code))
		raise
	except BaseException as e:
		if systemsLeftOpen:
			traceback.print_exc()
			EndNow(130 if isinstance(e, KeyboardInterrupt) else 1)
		raise
	SayNewer()
	if systemsLeftOpen:
		EndNow(0)


def SayNewer():
	# Last, after a recording that ended well, in a terminal (campy-session's panel says it on its page): a newer campy
	# is out, when this computer already knows so. campy-acquire asks nothing of the internet
	try:
		if sys.stdout.isatty():
			from campy import update # here, not in each camera's process
			line = update.Known()
			if line:
				Say(line)
	except Exception: # never the recording's trouble
		pass


class NotStarted(Exception):
	# requireAllCameras: a camera was not ready, so Record goes straight to its end
	pass


def NotStartedText(params, missing):
	# Why the recording did not start, for the console, session.json, the alert and campy-session. About pulses only when
	# they are campy's own to send
	return "The recording did not start: {} of {} cameras {} not ready, and requireAllCameras is on. {}.{}".format(
		len(missing), params["numCams"], "was" if len(missing) == 1 else "were",
		"; ".join("{}: {}".format(name, str(why).rstrip(".")) for name, why in missing.items()),
		" No trigger pulse was sent." if trigger.DrivesTrigger(params) else "")


def EndNotStarted(notStarted, folder, guard):
	# The last of a recording that did not start: its folder says so to whoever opens it, and an alert goes out
	try:
		frames = (manifest.NotStarted(folder) or {}).get("frames") or 0
		manifest.MarkNotStarted(folder, notStarted, frames)
		if frames:
			Say("{} frames came while campy waited, from cameras that its own trigger does not drive: kept in {}.".format(
				frames, folder))
	except Exception as e:
		Say("Could not write {}: {}".format(newfiles.NOT_A_RECORDING, ErrorText(e)))
	if guard is not None:
		try:
			guard.NotStarted(notStarted["why"])
		except Exception as e:
			Say("Could not send the alert: {}".format(ErrorText(e)))
	Say("{} is not a recording ({} in it says why). To record without a camera that is not ready, set "
		"requireAllCameras: False.".format(folder, newfiles.NOT_A_RECORDING))


def Record():
	global systems
	# Ctrl-C stops every camera, each closing its video, and Main waits for
	# them; a second Ctrl-C stops the ones that hang as they close
	with HandleKeyboardInterrupt() as interrupts:
		# A stop file (stopFile) stops campy as Ctrl-C does, from the start:
		# its first request is the first press, "now" the second. The camera
		# processes, which no Ctrl-C reached, see it in stop (unicam.StopRequested).
		ctx = mp.get_context("spawn")
		stop = ctx.Value("i", 0, lock=False)
		def StopRequested(level, why=None):
			# why: another stop than the stop file's (the recording watch's, stopAtFreeGB)
			interrupts.Request(level, why or "stopFile {}".format(stopfile.Path(params)))
			stop.value = max(stop.value, level)
		stopWatch = stopfile.Watch(stopfile.Path(params), StopRequested).Start()

		# The trigger Arduino answers, or nothing starts: a dead one used to
		# leave the cameras waiting for frames that never came. Ctrl-C stops
		# the check, and campy, at once.
		try:
			systems = trigger.OpenTriggers(systems, params, interrupted=lambda: interrupts.count > 0)
		except trigger.TriggerError as e:
			print(e, flush=True)
			stopWatch.Stop()
			CloseSystems(systems, params)
			sys.exit(1)

		# This run's own folder, inside videoFolder, named by the date and time
		# (sessionFolder): the camera processes, which read the config again,
		# find it in their environment
		# Or the folder another program chose (sessionPath), into which
		# OpenSystems already set it to record
		folder = newfiles.GivenSession(params)
		if folder:
			os.makedirs(folder, exist_ok=True)
		elif newfiles.SessionFolders(params):
			folder = newfiles.MakeSessionFolder(params)
			newfiles.UseSession(params, folder)
		if folder:
			os.environ[newfiles.SESSION_ENV] = folder
			Say("Recording into {}".format(folder))
		calibration = newfiles.CalibrationCameras(params)
		if calibration:
			Say("Calibration video (\"{}\" in videoFilename) for {}: each goes into <camera>{}{}{}.".format(
				newfiles.CALIBRATION_WORD, ", ".join(calibration), os.sep, newfiles.CALIBRATION_FOLDER, os.sep))
			if folder:
				# The board calibrat3 will look for, which campy-live-view looks for too as it records
				try:
					calibrate.WriteBoard(folder, params.get("videoFilename", ""), configurator.Sections().get("post"))
				except Exception as e: # whatever is wrong with it, the recording goes on
					Say("board.toml couldn't be written into {} ({}): campy-live-view won't show the board's coverage."
						.format(folder, ErrorText(e)))

		# Every file of the recording, made empty now, each only if it is not
		# there: of two campys started into one folder, only one records
		try:
			claimed = newfiles.Claim(params)
		except newfiles.WouldOverwrite as e:
			print(e, flush=True)
			stopWatch.Stop()
			CloseSystems(systems, params)
			sys.exit(1)

		# session.json: how this recording is made (campy/manifest.py)
		session = manifest.Session(params, sources or {}, configurator.ConfigPath(), systems, defaultWarnings,
			probe, say=Say)
		session.Start(configured)
		failures, error = None, None
		notStarted = None # requireAllCameras: {"why", "missing"}, when a camera was not ready (manifest.NotStarted)

		# The computer stays awake until the cameras have finished: a PC with
		# Modern Standby would otherwise go into standby when its screen times
		# out, mid-recording (keepAwake)
		awake = keepawake.KeepAwake(params.get("keepAwake", True)).Start()
		if awake.how:
			Say("Keeping this computer awake while recording (keepAwake): {}.".format(awake.how))
		elif awake.problem:
			Say("Could not keep this computer awake while recording: {}. Set its screen and sleep \
timeouts to Never, or it may go into standby mid-recording.".format(awake.problem))

		# One process per camera, started the same way on Windows and Linux
		# (spawn), and watched: one that dies is said at once, and the others
		# go on recording
		readyQueue = ctx.Queue()
		# Emulated cameras (cameraMake "emu") time their frames from one start,
		# set below once every camera is ready, as a hardware trigger starts them
		start = ctx.Value("d", 0.0, lock=False)
		# Each camera's counters, which the recording watch reads (status.py, watch.py)
		counters = status.Make(ctx, params["numCams"])
		# One status line on the console, rewritten in place, instead of each camera's progress lines
		# (statusLine): decided before the camera processes start, which read it from their environment
		lineMode = statusline.Prepare(params)
		# Every camera in one campy-live-view window (displayFrameRate), unless campy-session shows them: the live
		# feed on for that, which the camera processes too read from their environment (campy/acquireview.py)
		view = acquireview.View(params, SessionFolder(params)).Prepare()
		cameras = unicam.CameraProcesses(ctx, RunCamera, params, readyQueue, start=start, stop=stop,
			counters=counters)

		def RecordingWatch():
			return watch.Watch(params, systems, cameras, counters, folder=SessionFolder(params),
				cams=preflight.CameraList(systems, params), stopping=lambda: interrupts.count > 0,
				request_stop=lambda why: StopRequested(1, why))

		# The trigger stops and the systems close whatever happens here
		guard = line = refused = None
		try:
			view.Start() # it waits for the feed; whatever happens to it, the recording goes on
			# Start the trigger only once every camera is grabbing, so that every
			# camera's first frame is the trigger's first pulse, and once the
			# Arduino is done with the check's command (a few seconds after it)
			ready, missing = unicam.WaitForCameras(readyQueue, params, cameras,
				interrupted=lambda: interrupts.count > 0)
			go = ready and not (missing and params["requireAllCameras"]) and \
				trigger.WaitToStart(systems, params, interrupted=lambda: interrupts.count > 0)
			if params["requireAllCameras"] and not interrupts.count: # Ctrl-C is a stop, as ever, not a refusal
				# Looked at again: a camera can go while the Arduino gets ready to start (WaitToStart)
				ready, missing = unicam.StillReady(ready, missing, cameras, counters)
				if missing:
					notStarted = {"why": NotStartedText(params, missing), "missing": missing}
			if go and notStarted is None and not cameras.ready() and not interrupts.count:
				# (not if the cameras are stopping: Ctrl-C)
				systems = trigger.StartTriggers(systems, params)
				emu.StartClock(start)
			trigger.SaveStart(params, ready, missing, systems.get("triggerStartedNs"), systems.get("triggerStartError"),
				systems.get("triggerSync"))
			# Stopping (Ctrl-C, or the camera processes ended): no trigger, nor one from outside (campy-box's pulses)
			# Nor for a recording that does not start (requireAllCameras)
			session.Recording(ready, missing, stopping=bool(interrupts.count) or cameras.ready() or notStarted is not None)
			if notStarted is not None:
				Say(notStarted["why"])
				try:
					refused = RecordingWatch() # for its alert, once all is closed; made while the camera systems are open
				except Exception as e:
					Say("No alert about it: {}.".format(ErrorText(e)))
				stop.value = max(stop.value, 1) # each camera closes, as at Ctrl-C
				cameras.Close(interrupts)
				raise NotStarted
			# The recording watch: alerts (Slack, the console) while it records, and a clean stop before the
			# disk is full (watch.py). Whatever goes wrong in it, the recording goes on.
			try:
				guard = RecordingWatch().Start()
			except Exception as e:
				Say("The recording watch did not start: {}. Recording without it.".format(ErrorText(e)))
			if lineMode is not None:
				try:
					line = statusline.StatusLine(lineMode, counters, cameras.names, params.get("frameRate")).Start()
				except Exception as e:
					Say("The status line did not start: {}.".format(ErrorText(e)))
			failures = cameras.Wait(interrupts)
			if guard is not None and guard.stopped:
				for name in cameras.names:
					failures.setdefault(name, []).append("stopped early: {}".format(guard.stopped))
		except NotStarted:
			pass # said; what follows closes everything, and the exit code is below
		except BaseException as e:
			error = ErrorText(e)
			raise
		finally:
			if line is not None:
				line.Stop() # before the end is said
			view.Stop()
			stopWatch.Stop()
			if guard is not None:
				guard.Halt() # its checks end before the trigger's port closes (no "the trigger is gone")
			try:
				CloseSystems(systems, params)
				session.End(failures, interrupted=interrupts.count > 0, error=error, not_started=notStarted)
				# The files still empty go: a camera that saved no frames leaves
				# what it always left. Not a stopped camera's, whose ffmpeg may still
				# be finishing its video.
				newfiles.Release([(path, n) for path, n in claimed if n is None or n in cameras.done])
				if notStarted is not None:
					rows = status.Reader(counters, params["numCams"])
					newfiles.Discard(newfiles.Frameless(claimed, cameras.names, lambda n: rows.Get(n, status.GRABBED),
						cameras.ffmpeg, notStarted["missing"]))
					EndNotStarted(notStarted, SessionFolder(params), refused)
			except BaseException as e:
				error = error or ErrorText(e)
				raise
			finally:
				# How the recording ended, said last: a slow network holds up neither the trigger's stop nor
				# session.json. An error that ended it makes the summary critical. The computer stays awake
				# until it has gone (or its wait is over)
				try:
					if guard is not None:
						guard.Stop(failures, error=error)
				finally:
					awake.Stop()

	if notStarted is not None:
		sys.exit(manifest.NOT_STARTED_CODE)

	# A camera that did not record to the end makes campy's exit code 1
	if failures:
		Say("{} of {} cameras did not record to the end:".format(len(failures), params["numCams"]))
		for name, reasons in failures.items():
			Say("  {}: {}".format(name, "; ".join(reasons)))
		sys.exit(1)

# Open systems, creates global 'systems' and 'params' variables
systems, params = OpenSystems()