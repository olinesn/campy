"""
campy-session: a tracked recording in one command.

  campy-session run <config>.yaml [--key value ...]
  campy-session register-live          (once, in campy-live's environment)

A tracked recording is three programs in two Python environments:
campy-acquire records (the recording environment, with the camera drivers),
campy-live tracks the animals in the live feed (an environment with torch and
sleap-nn), and campy-live-view shows it. campy-session starts them in the
right order, in the right environments, from one config, and ends them
together:

1. It reads the config. Besides campy-acquire's keys, it may hold a live:
   section (campy-live's models, calibration, animals...) and a view:
   section (campy-live-view). It checks them, then writes into the
   recording's folder a copy of the config as given, and the config
   campy-acquire runs: the same without those sections, with liveFeed on.
2. It makes the recording's folder (<videoFolder>/<date_time>/, as
   campy-acquire would) and hands it to campy-acquire (sessionPath), so that
   every log, campy-live's results and the bookmarks go into it from the
   start. Each program's output goes to <folder>/logs/<program>.log, and is
   shown here too, each line marked with the program's name.
3. It starts campy-live, and waits for it to be ready (--ready-file): its
   models loaded and warmed up, 5 to 40 s. If it fails, the recording goes
   on without tracking (live.required false, the default), or does not
   start (true).
4. It starts campy-live-view (view.show), then campy-acquire. Without a
   view: section, the view shows when campy-live tracks, or when
   displayFrameRate is above 0 (the cameras alone, at that rate). The
   campy-acquire it starts opens no window of its own (CAMPY_LAUNCHER in its
   environment: campy/acquireview.py).
5. The recording ends at recTimeInSec, at Ctrl-C, or with campy-acquire's
   stop file (stopFile), which campy-session writes at Ctrl-C too. With
   requireAllCameras, it does not start unless every camera is ready:
   campy-session then ends what it had started, says which camera and why,
   and ends with campy-acquire's exit code (4).
   campy-live then ends by itself, once the feed has, with every frame
   tracked; the view is closed (unless view.keep_open).

The recording comes first:

- campy-acquire is never killed. It runs as it does when started by hand:
  in this console, so Ctrl-C reaches it and its camera processes directly,
  with its own recTimeInSec. Its output goes into its log file, not through
  campy-session (a pipe breaks when campy-session dies). It is not tied to
  campy-session either: if campy-session crashes or is killed, the recording
  goes on to its end, and Ctrl-C still stops it. If campy-acquire ends with
  an error and its watch never said how the recording ended (killed,
  crashed: recording.json not ended or failed), campy-session sends a
  critical alert itself (AcquireEnded); one for campy-watch stopping with an
  error, a warning.
- campy-live is not tied to campy-session, and it is started apart from the
  console's Ctrl-C (it would stop before the recording's last frames): if
  campy-session dies, it tracks on to the end of the recording. It waits for
  the feed for at most live.wait_s, and stops waiting if campy-session
  ends before the recording began (--launcher-pid). If it dies while the
  cameras record, it is started again (live.restart, on by default: after
  10 s, 1 min, then 5 min, at most 5 times an hour), into a log of its own
  (campy-live.part2, ...). It is stopped with its own stop file, never killed, unless it does
  not stop within a minute after the recording ended.
- campy-live-view is only a display: it is tied to campy-session
  (campy/children.py) and dies with it.
- Avisoft RECORDER (an avisoft: section) records on while the cameras do,
  whatever happens to campy-session. If campy-session is killed, RECORDER's
  keeper (campy/recorderkeep.py), a small program started with RECORDER,
  sends an alert and closes RECORDER once the cameras have ended.

An operant box (a box: section, docs/operant-boxes.md): campy-box runs its task on the outputs board. It is started
before the view and the cameras, once campy-live is ready, and waits until it has set the board up (box.ready_timeout_s;
without it, no recording when box.required). Its task starts with the first camera frame, so its frame 1 is the
recording's. It is apart from the console's Ctrl-C, not tied to campy-session, and ends with the recording: its stop
file when campy-acquire has ended, or by itself when the recording's watch says it ended. If its task ends first
(its trials or minutes), the recording stops too with box.end_recording, else goes on; if it fails, an alert. Its logs
go to <folder>/box/, its live status (state, trial, counts) into launcher.json and the panel.

Finding campy-live's environment (its python): live.python in the config,
else the CAMPY_LIVE_PYTHON environment variable, else the one registered
with `campy-session register-live` run in that environment (written to
~/.campy/envs.json). It is run as <python> -m campy.live, so no PATH or
activation is needed, on Windows or Linux. Both environments must run the
same campy live feed code (campy/livefeed.py, compared by its contents), or
campy-session stops before anything starts.

Status: <folder>/launcher.json (and ~/.campy/status/launcher.json, the state
of this computer's latest session) says how each program started and ended,
rewritten every 2 s. Only one campy-session runs at a time on a computer
(~/.campy/status/launcher.lock).
"""

import argparse, collections, difflib, hashlib, json, os, signal, subprocess, sys, tempfile, threading, time
from datetime import datetime

import yaml

from campy import children, defaults, keepawake, manifest, newfiles, stopfile, strictjson
from campy.utils.utils import ExitCodeText

SCHEMA = 1 # launcher.json's: bumped when a field changes meaning
VERSION = "campy-launcher/{}".format(SCHEMA)
LAUNCHER_ENV = "CAMPY_LAUNCHER" # set in campy-acquire's environment: who started it
ERROR_LOG = "campy-session-error.log" # in <folder>/logs: the traceback of an error that ended a start (StartFailed)

# The config's sections campy-session reads, and campy-acquire never sees.
# Each key: (the kinds it takes, its default, what it is)
LIVE = {
	"python": ((str,), "", "campy-live's environment's python (default: CAMPY_LIVE_PYTHON, or register-live's)"),
	"model": ((str,), "sleap", "campy-live --model: sleap (trained models), random or none"),
	"centroid": ((str,), "", "the trained centroid model's folder (--centroid)"),
	"instance": ((str,), "", "the trained centered-instance model's folder (--instance)"),
	"animals": ((int,), 0, "how many animals (--animals, and --max-instances unless args give it: one more with "
		"calibration); 0: campy-live's default (5); "
		"campy-session panel's page can set it for each recording (Animals to track)"),
	"calibration": ((str,), "", "calibration.toml, for 3D (--calibration); or a folder of calibration recordings: "
		"the newest one's calibration.toml, made by campy-calibrate; when that one was refused, failed or never made, live tracking "
		"doesn't start until a new one is recorded, or a person chooses the older one (campy/calibrate.py's Newest)"),
	"frame_shape": ((str,), "", "--frame-shape, if not the cameras' frameHeight x frameWidth"),
	"args": ((list,), [], "more campy-live options, as a list: [\"--engine\", \"off\"]"),
	"env": ((dict,), {}, "environment variables for campy-live: {CUDA_VISIBLE_DEVICES: \"0\"}"),
	"required": ((bool,), False, "true: no recording if campy-live can't start; false: record without tracking"),
	"ready_timeout_s": ((int, float), 120, "how long to wait for campy-live's models (a first engine build: ~40 s)"),
	"wait_s": ((int, float), 600, "how long campy-live waits for the feed, at most (--wait-sec)"),
	"restart": ((bool,), True, "start campy-live again if it dies, or hangs, while the cameras record"),
	"watch": ((bool,), True, "start campy-watch beside campy-live: alerts about the live tracking (docs/alerts.md)"),
	}
# The panel's switches (campy/panel.py): parts of an experiment the page can turn off for a recording, each shown when
# the config has it. {name: what the page calls it}
SWITCHES = {"video": "Video", "live": "Live tracking", "photometry": "Photometry", "probe": "Probe"}

# What each switch, off, leaves out (session-config.yaml's first line)
SWITCH_TEXT = {"video": "Video (no cameras: campy-acquire, campy-live and the view didn't run; the Pico sent no "
	"camera pulse: pico.set CAMERA=0 below)", "live": "Live tracking (the config's live: section, left out below)",
	"photometry": "Photometry (the Pico's bouts without the LEDs: pico.set LEDS=0 below)",
	"probe": "Probe (SpikeGLX records the OneBox alone: spikeglx.devices below)"}


LIVE_ANIMALS = 5 # campy-live's own --animals and --max-instances, when live.animals is 0
# With 3D (live.calibration), campy-live is given this many more detections per camera frame than animals
# (--max-instances): --fixed-crops keeps a frame's most confident centroids, so with exactly as many as
# animals a mouse found twice pushes out another mouse's weaker detection; the 3D step matches by where
# the detections are and leaves a spare one over. Over four 10-minute recordings of 3 and 5 mice, one more
# gave a sixth to a third fewer identity jumps and lost nothing (bench/max_instances_headroom.py, docs/live-tracking.md).
MAX_INSTANCES_HEADROOM = 1
MOST_ANIMALS = 20 # the panel's animal count goes up to this (a typo guard: --fixed-crops crops this many in every frame)


def MaxInstancesFor(animals, calibration):
	"""campy-live's --max-instances for this many animals: one more with 3D (a calibration), as many without."""
	return int(animals) + (MAX_INSTANCES_HEADROOM if calibration else 0)


def LiveDefaultWarnings(config):
	"""The changed defaults (campy/defaults.py) campy-session's live command relies on, as lines; [] when
	silenced (defaultWarnings: False) or the config's defaultsVersion knows them."""
	live = config.live or {}
	pinned = any(str(a) == "--max-instances" or str(a).startswith("--max-instances=") for a in live.get("args", []))
	sources = {"--max-instances": "live.args" if pinned else "default"}
	context = {"animals": live.get("animals"), "calibration": live.get("calibration")}
	try:
		return defaults.Warnings({}, sources, context, program="campy-session", known=config.Value("defaultsVersion"),
			enabled=config.Value("defaultWarnings", True))
	except ValueError: # a defaultsVersion that is not a version: campy-acquire says so
		return []


def LiveMaxInstances(args):
	"""The --max-instances live.args gives (--max-instances 3 or --max-instances=3), or None."""
	args = [str(a) for a in args]
	for k, a in enumerate(args):
		value = args[k + 1] if a == "--max-instances" and k + 1 < len(args) else \
			a.split("=", 1)[1] if a.startswith("--max-instances=") else None
		if value is not None:
			try:
				return int(value)
			except ValueError:
				return None
	return None


VIEW = {
	"show": ((bool,), True, "start campy-live-view (view: true or false says it alone; without a view: section, "
		"when campy-live tracks or displayFrameRate is above 0)"),
	"args": ((list,), [], "more campy-live-view options, as a list"),
	"keep_open": ((bool,), False, "leave the view open once the recording has ended"),
	}
POST = {
	"remux": ((bool, str), True, "fragmented MP4s to plain ones, checked packet by packet: true, keep (the fragmented "
		"one stays beside it) or false"),
	"join": ((bool,), True, "a camera's video files after an ffmpeg restart (restartFfmpeg) joined into one, "
		"without re-encoding, checked packet by packet"),
	"align": ((bool,), True, "campy-align: every camera on the trigger's timeline (aligned.csv, alignment.json), and "
		"where the trigger paused"),
	"moved": ((bool,), True, "when campy-live tracked the recording in 3D: whether a camera moved since the calibration it used, by "
		"the animals themselves (campy/movedcameras.py; moved_cameras.json). The next start then asks about that calibration"),
	"audio": ((bool,), True, "with RECORDER's audio (avisoft:) and the trigger's sync line (syncPin): campy-syncmatch "
		"puts every camera frame on the audio's clock (audio/ch1/<wav>_frames.csv)"),
	"export": ((bool,), True, "campy-live-export, when campy-live ran"),
	"calibrate": ((dict,), {}, "for a calibration recording: calibrat3 (headless, in this computer's Chrome) makes its "
		"calibration.toml: {calibrat3: <its checkout>, board: {board_x: 14, board_y: 9, square_length: 20, "
		"marker_length: 15, marker_bits: 5, dict_size: 1000}, target: 300 (frames sampled), browser: chrome} "
		"(campy/calibrate.py); {} (the default): off"),
	"store_calibrations": ((str, dict), "", "a shared folder (on network storage) that every calibration made here is stored "
		"in too, for everyone who can open it: <the folder>/<rig>_<date>_<time>/ with calibration.toml, board.toml, its "
		"summary, and the recording to calibrate again from (campy/calibrationstore.py); or {to: <the folder>, rig: <the name to store them under; default: "
		"the computer's>}. One that isn't good enough isn't stored, only said there; while the folder can't be reached they wait, and nothing "
		"waits for them. \"\" (the default): off"),
	"cage": ((dict, bool), {}, "for a box with a 1-inch grid: when campy-live tracked the recording in 3D with a "
		"calibration that has no cage yet, campy-cage makes it from the recording's videos (campy/cagegrid.py), so the "
		"first recording after each new calibration makes the cage for every later one: {size: [W, D] (the floor, "
		"inches), height: (mm; default: as high as the walls' grid goes), percentile: 50}, or true; a cage there "
		"already, clicked or made from the grid, is never replaced; {} (the default): off"),
	"match": ((bool,), False, "campy-match: copies of the videos in matched/, all equally long, frame i the same trigger in "
		"every camera (a trigger some camera missed is in none), for tools that pair videos by frame number; the "
		"recording's own videos stay as they are. After a missed trigger most cameras are re-encoded (about 11 min per camera "
		"and hour), and the panel's next recording waits for it"),
	"copy": ((dict, str), {}, "copy the recording to copy.to/<its folder's name> (robocopy or rsync), then every file "
		"checked byte for byte; copy.delete_after_verify: true ticks the panel's 'Delete each recording from this "
		"computer once its copy is checked' box by default, and makes campy-session post delete it (default: false; "
		"campy-session run never deletes)"),
	"run": ((list,), [], "your own commands, {folder} replaced by the recording's folder"),
	"ffmpeg": ((str,), "", "the ffmpeg to remux with (default: imageio-ffmpeg's)"),
	}
PANEL = {
	"rig_lock": ((str,), "", "an external lock program installed on the rig, such as a lab's rig.py: the panel runs "
		"under it and holds the rig's lock while it is open, and Ctrl-C in its window does nothing (the page's Close "
		"ends it); \"auto\": rig.py in the lock's folder (RIG_ROOT, else C:\\campy_data\\live or ~/sleap-bench)"),
	"owner": ((str,), "panel", "who holds the rig lock, as rig.py status shows it"),
	"title": ((str,), "", "the experiment's name on a panel opened with a folder of configs (its Experiment list; "
		"default: the file's name); before any star on that page, the configs with a title are its favourites. Only "
		"the file that says it: a config that extends it isn't given its title"),
	"models": ((list, str), [], "folders the panel's model picker looks through for trained models, for live: model: "
		"sleap (campy/livemodels.py); a rig profile's place, as it turns on nothing"),
	"model_sets": ((dict,), {}, "named model pairs for the panel's model picker: {name: {centroid: folder, instance: "
		"folder}}"),
	"led_power": ((list,), [], "the LEDs whose power the page asks for at each Start, e.g. [\"Blue LED (465 nm)\", "
		"\"Yellow LED (560 nm)\"]: each one's driver current (mA) and the power measured at the fiber tip (µW), before "
		"the animal is connected; kept in the recording's session.json (sessionFields.ledPower). Empty: not asked"),
	"video_mb_s": ((int, float), 0.6, "each camera's video while it takes frames, in MB/s, for the panel's disk check "
		"before a Pico's session: an estimate on the high side (0.6: 60 fps H.265 of mice in a lit cage; a still, "
		"empty cage writes far less)"),
	}
BOX = {
	"task": ((str,), "", "campy-box's task file (campy/box.py, docs/operant-boxes.md); a relative path is from the "
		"folder of the config that names it"),
	"port": ((str,), "", "the outputs board's port (default: the task file's board: port:)"),
	"required": ((bool,), True, "true: no recording if campy-box can't set the board up; false: record without the task"),
	"ready_timeout_s": ((int, float), 30, "how long to wait for campy-box to set the board up"),
	"end_recording": ((bool,), False, "when the task ends by itself (its end: trials or minutes, or an end: true "
		"state), stop the recording too; false: the recording goes on to its own end"),
	"all_cameras": ((bool,), False, "the older name, with triggerController: box, of campy's setting for any trigger, "
		"requireAllCameras. true: no recording unless every camera is ready (it ends at once, SpikeGLX's run and the audio "
		"too); false: once campy-acquire stops waiting for the cameras (readyTimeoutSec), the board's camera pulses start "
		"with those that are ready, the others named in a critical alert. Where the config says requireAllCameras (True or "
		"False), that decides, and this is not read"),
	"args": ((list,), [], "more campy-box options, as a list"),
	}
BY_BOX = "by the config's box.all_cameras: true" # where requireAllCameras came from (Config.Resolve)
VIEW["python"] = ((str,), "", "the python that runs campy-live-view (default: campy-live's, when the config has a "
	"live: section or campy-live's environment is registered; else this one)")
POST_DEFAULTS = {key: default for key, (kinds, default, _) in POST.items()}


def DeviceSections():
	# The devices around a recording (campy/devices.py): the Pico, SpikeGLX, Windows' settings
	from campy import avisoft, pico, spikeglx, winsetup
	return {"pico": pico.KEYS, "spikeglx": spikeglx.KEYS, "avisoft": avisoft.KEYS, "windows": winsetup.KEYS}


SECTIONS = dict({"live": LIVE, "view": VIEW, "post": POST, "panel": PANEL}, **DeviceSections())

def TestSeconds(name, default):
	# A wait that a test can shorten through the environment (CAMPY_TEST_*: tests/test_session.py), so that
	# it needn't record for minutes; nothing else sets these
	value = os.environ.get(name)
	return tuple(float(v) for v in value.split(",")) if value and isinstance(default, tuple) else \
		float(value) if value else default


RESTART_AFTER_S = TestSeconds("CAMPY_TEST_LIVE_RESTART_S", (10, 60, 300)) # campy-live started again after these,
# then every 300 s
RESTARTS_PER_HOUR = 5
BOX_END_S = TestSeconds("CAMPY_TEST_BOX_END_S", 15) # once campy-box's stop file is written, it has this long to end
LIVE_END_S = 60 # once the recording has ended, campy-live has this long to finish, then its stop file
AWAKE_REASON = "campy is running a recording session" # campy-session's own keepAwake request, as Windows lists it
WATCH_END_S = 5 # and campy-watch this long (it sees the feed end within a second), then its stop file
LIVE_STOP_S = TestSeconds("CAMPY_TEST_LIVE_STOP_S", 30) # ... and this long after it, then it is ended
LIVE_STALL_S = TestSeconds("CAMPY_TEST_LIVE_STALL_S", 30) # campy-watch's (livewatch.STALL_S): no result this long
# while the cameras record, and campy-live hangs
STATUS_EVERY_S = 2.0


# pixelFormatInput: the formats whose frames have one channel in the live feed (livefeed.CHANNELS); the others, 3
ONE_CHANNEL = ("gray", "mono8", "bayer_rggb8", "bayer_bggr8", "bayer_gbrg8", "bayer_grbg8")


def FrameShapes(config):
	"""
	Each camera's frames, (height, width, channels), from the config's
	frameHeight, frameWidth and pixelFormatInput (each one value, or one
	per camera); None when they can't be read.
	"""
	def Values(key, default=None):
		v = config.Value(key, default)
		return list(v) if isinstance(v, (list, tuple)) else [v]
	try:
		n = max(1, int(config.Value("numCams", 1) or 1))
		hs, ws, fs = Values("frameHeight"), Values("frameWidth"), Values("pixelFormatInput", "")
		pick = lambda values, k: values[k] if len(values) > 1 else values[0]
		return [(int(pick(hs, k)), int(pick(ws, k)), 1 if str(pick(fs, k)) in ONE_CHANNEL else 3) for k in range(n)]
	except (TypeError, ValueError, IndexError):
		return None


def FrameShapeText(shapes):
	# campy-live's --frame-shape: "1024x1280x1", or one per camera when they differ ("1024x1280x1,1200x1920x1");
	# "" for none
	if not shapes:
		return ""
	text = ["x".join(str(v) for v in s) for s in shapes]
	return text[0] if len(set(text)) == 1 else ",".join(text)


class SessionError(Exception):
	pass


def Say(text):
	sys.stdout.write("[session] {}\n".format(text))
	sys.stdout.flush()


# ------------------------------------------------------------------ the config

def Suggest(word, words):
	close = difflib.get_close_matches(word, list(words), n=1, cutoff=0.6)
	return " Did you mean \"{}\"?".format(close[0]) if close else ""


def Section(name, given, keys):
	# The section's values, every key filled in, after checking each
	if given is None:
		given = {}
	if not isinstance(given, dict):
		raise SessionError("{}: in the config is not a section of keys (it is {!r}).".format(name, given))
	values = {}
	for key, value in given.items():
		if not isinstance(key, str):
			raise SessionError("{}: the key {!r} is not text (YAML reads yes, no, on and off as True or False: "
				"quote it, or see the keys below). It takes: {}.".format(name, key, ", ".join(keys)))
		if key not in keys:
			raise SessionError("{}.{}: campy-session has no such key.{} It takes: {}.".format(name, key,
				Suggest(key, keys), ", ".join(keys)))
		kinds = keys[key][0]
		if isinstance(value, bool) and bool not in kinds or not isinstance(value, kinds):
			raise SessionError("{}.{}: {!r} is not {}.".format(name, key, value, " or ".join(
				{str: "text", int: "a whole number", float: "a number", bool: "True or False", list: "a list",
				dict: "a section of keys"}[k] for k in kinds)))
		values[key] = value
	for key, (kinds, default, _) in keys.items():
		values.setdefault(key, default.copy() if isinstance(default, (list, dict)) else default)
	return values


def Overrides(args):
	# campy-acquire's --key value options, as values: each read as the config reads it (YAML)
	values, i = {}, 0
	while i < len(args):
		key = args[i]
		if not key.startswith("--") or i + 1 >= len(args):
			raise SessionError("{}: campy-session passes campy-acquire's options on as --key value.".format(key))
		try:
			values[key[2:]] = yaml.safe_load(args[i + 1])
		except yaml.YAMLError:
			values[key[2:]] = args[i + 1]
		i += 2
	return values


class Config:
	"""
	One config, read as campy-acquire reads it (campy's configurator: its
	checks, and profiles, extends:), with the command line's --key value on
	top: every campy-acquire setting (acquire), and campy-session's sections,
	checked (live, view, post; live None when there is none).
	"""

	def __init__(self, path, overrides=(), live=None, pico_set=None, switches=None):
		from campy import configurator
		self.path = os.path.abspath(path)
		# The panel's switches for this recording ({name: False} turns that part off; SWITCHES), and what they took out
		self.switches = {k: bool(v) for k, v in (switches or {}).items()}
		unknown = set(self.switches) - set(SWITCHES)
		if unknown:
			raise SessionError("No switch called {}.".format(", ".join(sorted(unknown))))
		self.switched_off = []
		# Video switched off: no cameras, so no campy-acquire, campy-live or view (Session.Steps' NoVideo)
		self.video = self.switches.get("video") is not False
		# live: keys the panel set for this recording, over the config's: the model picker's {centroid, instance}, and
		# the page's animal count {animals}
		self.picked = dict(live or {})
		# pico.set's settings the panel's page set for this recording ({setting: value}), over the config's
		self.pico_page = dict(pico_set or {})
		try:
			with open(self.path, encoding="utf-8", errors="replace") as f:
				self.text = f.read()
		except OSError as e:
			raise SessionError("Could not read the config {}: {}".format(self.path, e))
		self.args = list(overrides)
		self.overrides = Overrides(self.args)
		for key in ("sessionPath", "stopFile"):
			if key in self.overrides:
				raise SessionError("{}: campy-session sets it itself; leave it out.".format(key))
		self.resolved = self.Resolve()
		self.acquire = self.resolved.params
		self.replaced = []
		for key in ("sessionPath", "stopFile"):
			if str(self.acquire.get(key, "None")) not in ("None", ""):
				source = self.resolved.sources.get(key)
				if key == "stopFile" and getattr(source, "path", None) and os.path.abspath(source.path) != self.path:
					# A profile's, for its own launchers: campy-session's stop file replaces it, as on the command line
					self.replaced.append("stopFile {} (from {}): campy-session uses its own".format(self.acquire[key],
						source.path))
					continue
				raise SessionError("{}: campy-session sets it itself; leave it out of the config.".format(key))
		sections = self.resolved.sections
		self.live = Section("live", sections["live"], LIVE) if "live" in sections else None
		self.view = Section("view", sections.get("view"), VIEW)
		if "view" not in sections:
			# Without tracking, the view shows the cameras alone, as campy-acquire's own window does (displayFrameRate);
			# with tracking switched off on the panel's page, the view it would have had, showing the cameras
			self.view["show"] = self.live is not None or "live" in self.switched_off or self.DisplayRate() > 0
		if not self.video:
			self.view["show"] = False
		self.post = Section("post", sections.get("post"), POST)
		self.panel = Section("panel", sections.get("panel"), PANEL)
		self.box = Section("box", sections["box"], BOX) if "box" in sections else None
		if self.box is not None:
			if not self.box["task"]:
				raise SessionError("box: needs task: (campy-box's task file).")
			# From the folder of the file that names it (a rig profile's, for a profile's), as panel.models
			source = self.resolved.section_sources.get("box", {}).get("task")
			here = os.path.dirname(source.path) if getattr(source, "path", None) else os.path.dirname(self.path)
			task = os.path.expanduser(self.box["task"])
			if not os.path.isabs(task):
				task = os.path.join(here, task)
			if not os.path.isfile(task):
				raise SessionError("box.task: {} is not a file.".format(task))
			self.box["task"] = os.path.abspath(task)
		if configurator.Board(self.acquire.get("triggerController", "arduino")) == "box":
			# The box's board makes the camera pulses: no recording without it
			if self.box is None:
				raise SessionError("triggerController: box: the operant box's board makes this rig's camera pulses, and "
					"campy-box runs it, but this config has no box: section: the cameras would wait for pulses nobody "
					"makes. Add one (box: {task: <the task file>}).")
			if not self.box["required"]:
				raise SessionError("box.required: false, but the box's board makes this rig's camera pulses "
					"(triggerController: box): there is no recording without it. Leave box.required out (true).")
		if self.post["remux"] not in (True, False, "keep"):
			raise SessionError("post.remux: {!r} is not true, false or keep.".format(self.post["remux"]))
		if isinstance(self.post["copy"], str):
			self.post["copy"] = {"to": self.post["copy"]}
		if set(self.post["copy"]) - {"to", "delete_after_verify"}:
			raise SessionError("post.copy: it takes to: (the folder the recording is copied into) and "
				"delete_after_verify: (true or false) only.")
		if not isinstance(self.post["copy"].get("delete_after_verify", False), bool):
			raise SessionError("post.copy.delete_after_verify: {!r} is not true or false.".format(
				self.post["copy"]["delete_after_verify"]))
		from campy import post
		try:
			post.CageOptions(self.post["cage"])
		except ValueError as e:
			raise SessionError("post.cage: {}.".format(e))
		from campy import calibrationstore
		try:
			calibrationstore.Options(self.post["store_calibrations"], live=(self.live or {}).get("calibration"))
		except ValueError as e:
			raise SessionError("post.store_calibrations: {}.".format(e))
		for name, keys in DeviceSections().items():
			setattr(self, name, Section(name, sections[name], keys) if name in sections else None)
		self.CheckPicker()
		if self.live is not None and self.live["model"] == "sleap" and not (self.live["centroid"] and self.live["instance"]) \
				and not (self.panel["models"] or self.panel["model_sets"]):
			raise SessionError("live: give the trained models' folders, centroid: and instance: (or model: random, "
				"or none).")

	def CheckPicker(self):
		# The model picker's (campy/livemodels.py), in panel: rather than live:, so that a rig profile can name them without
		# turning on live tracking for every experiment: panel.models, one folder or a list of them, from the folder of
		# the config that says it; panel.model_sets, {name: {centroid, instance}}
		panel = self.panel
		source = self.resolved.section_sources.get("panel", {}).get("models")
		here = os.path.dirname(source.path) if getattr(source, "path", None) else os.path.dirname(self.path)
		if isinstance(panel["models"], str):
			panel["models"] = [panel["models"]] if panel["models"] else []
		for folder in panel["models"]:
			if not isinstance(folder, str):
				raise SessionError("panel.models: {!r} is not a folder.".format(folder))
		panel["models"] = [os.path.join(here, os.path.expanduser(f)) for f in panel["models"]]
		for name, pair in panel["model_sets"].items():
			if not isinstance(pair, dict) or set(pair) != {"centroid", "instance"} or not all(isinstance(v, str) and v
					for v in pair.values()):
				raise SessionError("panel.model_sets.{}: give it centroid: and instance:, each a model's folder.".format(name))

	def Resolve(self, more=()):
		# campy's configurator's reading (configurator.Resolve): every setting, and where it came from
		from campy import configurator
		try:
			resolved = configurator.Resolve(self.path, self.args + list(more))
		except configurator.ConfigError as e:
			raise SessionError(str(e))
		except SystemExit:
			# argparse refused an option, and said which
			raise SessionError("campy-acquire does not take these options: {}".format(" ".join(self.args)))
		if not self.video and "live" in resolved.sections:
			# No cameras, nothing to track
			resolved.sections.pop("live")
			resolved.section_sources.pop("live", None)
		if self.switches.get("live") is False and "live" in resolved.sections:
			# The panel's Live tracking switch off: this recording runs as if the config had no live: section
			resolved.sections.pop("live")
			resolved.section_sources.pop("live", None)
			if "live" not in self.switched_off:
				self.switched_off.append("live")
		if self.picked and isinstance(resolved.sections.get("live"), dict):
			# The panel's pick, as if the config said it, each line saying where it came from (session-config.yaml,
			# campy-acquire.yaml and so session.json)
			for key, value in self.picked.items():
				resolved.sections["live"][key] = value
				resolved.section_sources.setdefault("live", {})[key] = configurator.Source("panel",
					note="entered on campy-session panel's page" if key == "animals" else "picked on campy-session panel's page")
		if self.pico_page and isinstance(resolved.sections.get("pico"), dict):
			# The page's bout settings, in pico.set over the config's, the line saying which came from the page
			given = resolved.sections["pico"].get("set")
			resolved.sections["pico"]["set"] = dict(given if isinstance(given, dict) else {}, **self.pico_page)
			resolved.section_sources.setdefault("pico", {})["set"] = configurator.Source("panel",
				note="bout settings set on campy-session panel's page: {}".format(", ".join(sorted(self.pico_page))))
		sglx = resolved.sections.get("spikeglx")
		if self.switches.get("probe") is False and isinstance(sglx, dict):
			# The panel's Probe switch off: SpikeGLX records the OneBoxes alone
			from campy import spikeglx
			alone = spikeglx.OneBoxOnly(str(sglx.get("devices") or ""))
			if alone is not None:
				sglx["devices"] = alone
				sglx["write_mb_s"] = sglx.get("onebox_mb_s", spikeglx.KEYS["onebox_mb_s"][1])
				for key in ("devices", "write_mb_s"):
					resolved.section_sources.setdefault("spikeglx", {})[key] = configurator.Source("panel",
						note="probe switched off on campy-session panel's page")
				if "probe" not in self.switched_off:
					self.switched_off.append("probe")
		# The panel's Photometry and Video switches off: the Pico's bouts without the LEDs (chronic_control.py's LEDS=0),
		# without the camera pulses (CAMERA=0)
		sets = [(name, key, what) for name, key, what in (("video", "CAMERA", "video"), ("photometry", "LEDS", "photometry"))
			if self.switches.get(name) is False]
		if sets and isinstance(resolved.sections.get("pico"), dict):
			given = resolved.sections["pico"].get("set")
			resolved.sections["pico"]["set"] = dict(given if isinstance(given, dict) else {}, **{key: 0 for _, key, _ in sets})
			source = resolved.section_sources.setdefault("pico", {}).get("set")
			resolved.section_sources["pico"]["set"] = configurator.Source("panel", note="{}{}".format(
				source.note + "; " if getattr(source, "kind", None) == "panel" and source.note else "", "; ".join(
				"{}=0: {} switched off on campy-session panel's page".format(key, what) for _, key, what in sets)))
			for name, _, _ in sets:
				if name not in self.switched_off:
					self.switched_off.append(name)
		box = resolved.sections.get("box")
		if isinstance(box, dict) and box.get("all_cameras") is True and \
				resolved.sources["requireAllCameras"].kind == configurator.Source.DEFAULT and \
				configurator.Board(resolved.params["triggerController"]) == "box":
			# The older setting, for a box's board alone: requireAllCameras, where nothing else says that one. So campy-acquire,
			# campy-box, the page and the saved configs all have one answer
			by = resolved.section_sources.get("box", {}).get("all_cameras")
			resolved.params["requireAllCameras"] = True
			resolved.sources["requireAllCameras"] = configurator.Source(getattr(by, "kind", configurator.Source.FILE),
				getattr(by, "path", None), getattr(by, "line", None), note=BY_BOX)
		return resolved

	def Value(self, key, default=None):
		# What campy-acquire will use: the command line's, the config's (or its profile's), or campy's default
		return self.acquire.get(key, default)

	def AllCameras(self):
		"""
		Whether there is a recording only with every camera ready. One answer
		from two settings (Resolve): requireAllCameras where the config, its
		profile or the command line says it, True or False; else box.all_cameras,
		the older one, for a box's board alone. So the two can't contradict each other.
		"""
		return bool(self.Value("requireAllCameras"))

	def DisplayRate(self):
		# displayFrameRate: the view's frames per second without tracking; 0, no view unless view: says so
		try:
			return float(self.Value("displayFrameRate", 0) or 0)
		except (TypeError, ValueError):
			return 0.0

	def Feed(self):
		# The live feed is on whenever something reads it
		return self.live is not None or self.view["show"] or bool(self.Value("liveFeed"))

	def AcquireYaml(self):
		"""
		The config campy-acquire runs, as one file: every setting, no extends:,
		each line saying where its value came from (configurator's ToYaml),
		with the command line's options in it, and the live feed on when
		something reads it.
		"""
		resolved = self.resolved
		if self.Feed() and not self.Value("liveFeed"):
			resolved = self.Resolve(["--liveFeed", "True"])
		return resolved.ToYaml()

	def Cameras(self):
		n = int(self.Value("numCams", 1))
		names = self.Value("cameraNames")
		if not isinstance(names, list):
			names = ["Camera{}".format(c) for c in range(n)]
		return n, names[:n]


# ------------------------------------------------------------------ campy-live's environment

def LiveCalibration(where, shared=None):
	"""
	live: calibration: as campy-live takes it: a calibration.toml as it is; a folder of calibration recordings, the
	newest one campy-calibrate made whole (campy/calibrate.py). SessionError when that folder has none, and when the newest
	was refused, failed or never made: an older one isn't used by itself. shared: post: store_calibrations:.
	"""
	from campy import calibrate
	try:
		path, summary = calibrate.Newest(where)
	except calibrate.Refused as e:
		raise SessionError("live: calibration: {}".format(e))
	doubt = calibrate.DoubtOf(path, by_file=not os.path.isdir(str(where))) if path else None
	if doubt:
		Say("WARNING: {} {} (The calibration {}: {})".format(doubt["says"], doubt["todo"], doubt["about"], path))
	if not os.path.isdir(str(where)):
		return str(where)
	for text in calibrate.PassedOver(where, path) if path else []:
		Say("live: calibration: using {}: {}.".format(path, text))
	if path is None:
		raise SessionError("live: calibration: {} holds no calibration campy-calibrate made whole (a recording folder "
			"with calibration.toml and calibration_summary.json saying ok). Record one (videoFilename with "
			"\"calibration\" in it, post: calibrate: on), or name a calibration.toml.".format(where))
	from campy import calibrationstore
	why = calibrationstore.NotLive(where, path, shared)
	if why:
		raise SessionError("live: calibration: {}.".format(why))
	return path


def CampyFolder():
	return os.path.expanduser(os.path.join("~", ".campy"))


def EnvsFile():
	return os.path.join(CampyFolder(), "envs.json")


def FeedCode():
	# What the two environments must share: the live feed's and results' layout
	here = os.path.dirname(os.path.abspath(__file__)) # not campy.__file__: see AcquireOptions
	digest = hashlib.sha1()
	for name in ("livefeed.py", "liveresults.py"):
		with open(os.path.join(here, name), "rb") as f:
			digest.update(f.read().replace(b"\r\n", b"\n"))
	return here, digest.hexdigest()


PROBE = """
import importlib.metadata, importlib.util, json, sys
from campy import session
here, code = session.FeedCode()
try:
	version = importlib.metadata.version("sleap-nn")
except importlib.metadata.PackageNotFoundError:
	version = None
print(json.dumps({"python": sys.executable, "campy": here, "feed": code,
	"torch": importlib.util.find_spec("torch") is not None, "sleap_nn": importlib.util.find_spec("sleap_nn") is not None,
	"sleap_nn_version": version}))
"""

# The oldest sleap-nn campy-live runs a SLEAP model with (campy/live.py:
# SLEAP_NN, which campy-live itself checks by the fixes it needs)
LIVE_SLEAP_NN = "0.3.5"


def LiveEnvProblem(python, found, model):
	"""Why campy-live's environment (CheckLiveEnv's found) can't run model, or None."""
	if model != "sleap":
		return None
	if not (found["torch"] and found["sleap_nn"]):
		return "campy-live's environment ({}) has no torch or sleap-nn.".format(python)
	version = found.get("sleap_nn_version")
	if version is not None and Release(version) < Release(LIVE_SLEAP_NN):
		return "campy-live's environment ({}) has sleap-nn {}; campy-live needs {} or later. In that environment: " \
			"pip install -U 'sleap-nn>={}' (docs/live-tracking.md).".format(python, version, LIVE_SLEAP_NN, LIVE_SLEAP_NN)
	return None


def Release(version):
	# "0.3.5", "0.3.6.dev1+g123", "0.4.0a1" -> (0, 3, 5), (0, 3, 6), (0, 4, 0)
	parts = []
	for part in version.split(".")[:3]:
		digits = ""
		for ch in part:
			if not ch.isdigit():
				break
			digits += ch
		parts.append(int(digits or 0))
	return tuple(parts + [0] * (3 - len(parts)))


def Probe(python, env=None, timeout=120):
	# What campy the environment of python runs, and whether it has torch and sleap-nn
	try:
		# From the temp folder: python -c imports from its folder first, and a campy checkout there would win. -P: nor from
		# the temp folder, which on Linux everyone on the computer can write to
		out = subprocess.run([python, "-P", "-c", PROBE], capture_output=True, text=True, timeout=timeout, env=env,
			cwd=tempfile.gettempdir())
	except (OSError, subprocess.TimeoutExpired) as e:
		raise SessionError("Could not run campy-live's python {}: {}".format(python, e))
	if out.returncode != 0:
		raise SessionError("campy-live's python {} could not import campy (pip install --no-deps -e <campy folder> "
			"in that environment):\n{}".format(python, (out.stderr or out.stdout).strip()[-1500:]))
	return json.loads(out.stdout.strip().splitlines()[-1])


def LivePython(live):
	"""campy-live's python, and where campy-session found it."""
	if live.get("python"):
		return live["python"], "live.python in the config"
	if os.environ.get("CAMPY_LIVE_PYTHON"):
		return os.environ["CAMPY_LIVE_PYTHON"], "CAMPY_LIVE_PYTHON"
	try:
		with open(EnvsFile()) as f:
			registered = strictjson.load(f)["live"]["python"]
		return registered, "registered in {}".format(EnvsFile())
	except (OSError, ValueError, KeyError, TypeError):
		pass
	raise SessionError("campy-session does not know campy-live's environment. Once, in that environment, run:\n"
		"  campy-session register-live\n(or python -m campy.session register-live), or give its python as live.python "
		"in the config.")


def CheckLiveEnv(python, env=None):
	found = Probe(python, env)
	here, code = FeedCode()
	if found["feed"] != code:
		raise SessionError("campy-live's environment ({}) runs another campy than this one ({} against {}): its live "
			"feed code differs. Install the same campy in both (pip install --no-deps -e <campy folder>).".format(
			python, found["campy"], here))
	return found


def OtherCampy(python, found):
	"""A line when campy-live's environment (CheckLiveEnv's found) runs the campy of another folder than this one; else None."""
	from campy import updater
	here, there = os.path.dirname(FeedCode()[0]), os.path.dirname(found.get("campy") or "")
	if not there or updater.Same(here, there):
		return None
	mine, its = [(updater.About(folder) or {}).get("version") or "?" for folder in (here, there)]
	return "Live tracking runs campy {} ({}), and recording campy {} ({}): its environment was made from another folder, or left as " \
		"it was when the version was switched. To have it run this one too:  \"{}\" -m pip install --no-deps -e \"{}\"".format(its, there, mine,
		here, python, here)


def Register(argv=None):
	p = argparse.ArgumentParser(prog="campy-session register-live", description="Run in campy-live's environment: "
		"campy-session then starts campy-live, campy-live-view and campy-live-export with this python.")
	p.parse_args(argv)
	here, code = FeedCode()
	import importlib.util
	missing = [m for m in ("torch", "sleap_nn") if importlib.util.find_spec(m) is None]
	os.makedirs(CampyFolder(), exist_ok=True)
	try:
		with open(EnvsFile()) as f:
			envs = strictjson.load(f)
	except (OSError, ValueError):
		envs = {}
	envs["live"] = {"python": sys.executable, "campy": here,
		"registered": datetime.now().astimezone().isoformat(timespec="seconds")}
	WriteJson(EnvsFile(), envs)
	print("campy-live's environment: {} (campy in {}), written to {}.".format(sys.executable, here, EnvsFile()))
	if missing:
		print("This environment has no {}: campy-live can run only --model none here.".format(" or ".join(missing)))
	return 0


# ------------------------------------------------------------------ files

def WriteJson(path, value, private=False):
	# In one step: written beside it, then moved into place (retried a moment on Windows, where a reader has it open).
	# private: readable by its owner only (on Linux and macOS; on Windows the user's own folder already is)
	tmp = "{}.{}.tmp".format(path, os.getpid())
	if private:
		f = os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w")
	else:
		f = open(tmp, "w")
	with f:
		strictjson.dump(value, f, indent=1)
	for attempt in range(20):
		try:
			os.replace(tmp, path)
			return
		except PermissionError:
			time.sleep(0.05)
	os.remove(tmp)


def Alive(pid):
	try:
		import psutil
		return psutil.pid_exists(pid)
	except ImportError:
		if sys.platform == "win32":
			return True
		try:
			os.kill(pid, 0)
			return True
		except OSError:
			return False


def SessionProcess(pid):
	# False when pid is not a campy-session (campy-session run or panel, the lock's only holders: python -m
	# campy.session, or the campy-session command): a lock's pid that another program has after a crash or a power
	# cut. Not just "campy" in its command line: every python of a campy environment (campy_v...) has that. True when
	# it is one, or when that can't be told (then the lock is respected, as before)
	try:
		import psutil
	except ImportError:
		return True
	try:
		line = " ".join(psutil.Process(pid).cmdline()).lower()
		return "campy.session" in line or "campy-session" in line
	except psutil.NoSuchProcess:
		return False
	except Exception: # AccessDenied (another user's process), ZombieProcess, ...
		return True


class Lock:
	# One campy-session per computer: a file made only if it is not there, with its pid
	def __init__(self):
		self.path = os.path.join(CampyFolder(), "status", "launcher.lock")
		self.held = False

	def Take(self):
		from campy import updater
		if updater.Updating():
			raise SessionError(updater.Updating())
		os.makedirs(os.path.dirname(self.path), exist_ok=True)
		for attempt in range(2):
			try:
				fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
			except FileExistsError:
				try:
					with open(self.path) as f:
						pid = int(f.read().split()[0])
				except (OSError, ValueError, IndexError):
					pid = None
				if pid is not None and pid != os.getpid() and Alive(pid) and SessionProcess(pid):
					raise SessionError("Another campy-session is running on this computer (pid {}). Stop it first; "
						"{} is its lock.".format(pid, self.path))
				try:
					os.remove(self.path) # left by one that ended without removing it (its pid gone, or another program's)
				except OSError:
					pass
				continue
			with os.fdopen(fd, "w") as f:
				f.write("{} {}\n".format(os.getpid(), datetime.now().astimezone().isoformat(timespec="seconds")))
			self.held = True
			return self
		raise SessionError("Could not take campy-session's lock {}.".format(self.path))

	def Release(self):
		if self.held:
			try:
				os.remove(self.path)
			except OSError:
				pass
			self.held = False


# ------------------------------------------------------------------ the programs

class Tail:
	"""Shows a log file's new lines here as they are written, each marked with its program's name."""

	def __init__(self, path, name, out=None):
		self.path, self.name = path, name
		self.out = out or sys.stdout
		self.offset = 0
		self.partial = b""
		self.lines = collections.deque(maxlen=200) # the last ones, for the status

	def Read(self):
		try:
			with open(self.path, "rb") as f:
				f.seek(self.offset)
				data = f.read()
		except OSError:
			return
		if not data:
			return
		self.offset += len(data)
		data = self.partial + data
		*lines, self.partial = data.split(b"\n")
		for line in lines:
			text = line.decode("utf-8", "replace").rstrip("\r")
			self.lines.append(text)
			try:
				self.out.write("[{}] {}\n".format(self.name, text))
			except Exception:
				pass
		try:
			self.out.flush()
		except Exception:
			pass


class Part:
	"""
	One program of the session: its command, log file and process, and how
	it ended. tied: dies with campy-session (children.Child); apart: started
	apart from this console's Ctrl-C (its own process group); "console":
	apart from this console altogether (Windows: a hidden console of its
	own; Linux: a session of its own), so that closing campy-session's window
	or terminal does not end it either (the panel's recordings).
	"""

	def __init__(self, name, command, log, env=None, cwd=None, tied=False, apart=False):
		self.name, self.command, self.log = name, list(command), log
		self.env, self.cwd, self.tied, self.apart = env, cwd, tied, apart
		self.process = None
		self.started = self.ended = None
		self.code = None
		self.tail = Tail(log, name)

	def Start(self):
		os.makedirs(os.path.dirname(self.log), exist_ok=True)
		out = open(self.log, "ab")
		kwargs = dict(stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=self.env, cwd=self.cwd)
		try:
			if self.tied:
				self.process = children.Child(self.command, **kwargs)
			else:
				if self.apart:
					if sys.platform == "win32":
						kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP # no Ctrl-C from the console
						if self.apart == "console":
							kwargs["creationflags"] |= subprocess.CREATE_NO_WINDOW # a console of its own, hidden
					else:
						kwargs["start_new_session"] = True # nor the terminal's hang-up when it closes
				self.process = subprocess.Popen(self.command, **kwargs)
		except OSError as e:
			# Which program it was: Windows' error names no file (StartFailed says it)
			e.add_note("starting {} with {}".format(self.Program(), self.command[0]))
			raise
		finally:
			out.close() # the child has its own handle
		self.started = time.time()
		return self

	def Program(self):
		return os.path.splitext(os.path.basename(self.log))[0] # "campy-live-view"

	def Running(self):
		return self.process is not None and self.process.poll() is None

	def Check(self):
		# True once, when it has just ended
		self.tail.Read()
		if self.process is None or self.ended is not None:
			return False
		code = self.process.poll()
		if code is None:
			return False
		self.code, self.ended = code, time.time()
		self.tail.Read()
		return True

	def End(self, timeout=5):
		# Only for the parts that may be ended: the view, and campy-live once its stop file failed
		if self.Running():
			if isinstance(self.process, children.Child):
				self.process.Close(timeout)
			else:
				self.process.terminate()
				try:
					self.process.wait(timeout)
				except subprocess.TimeoutExpired:
					self.process.kill()
					self.process.wait()
		self.Check()

	def Status(self):
		return {"command": self.command, "log": self.log, "pid": self.process.pid if self.process else None,
			"started": Stamp(self.started), "ended": Stamp(self.ended), "exit_code": self.code,
			"state": "not started" if self.process is None else "running" if self.ended is None else "ended"}


def LastAlert(path, key):
	"""The latest event of key in an alerts log (JSON lines, campy/notify.py), its time in seconds, or None."""
	try:
		with open(path, encoding="utf-8", errors="replace") as f:
			lines = collections.deque(f, maxlen=500)
	except OSError:
		return None
	for line in reversed(lines):
		try:
			event = strictjson.loads(line)
		except ValueError:
			continue
		if event.get("key") == key:
			try:
				event["time"] = datetime.fromisoformat(event["time"]).timestamp()
			except (KeyError, TypeError, ValueError):
				event["time"] = None
			return event
	return None


def Alert(key, text, severity="critical"):
	# To the alerts' channels (campy/notify.py, ~/.campy/alerts.yaml), when there are any; it never stops campy-session
	try:
		from campy import notify
		notifier = notify.Notifier(say=Say)
		notifier.Problem(key, text, severity, remind=False)
		notifier.Finish(30, "campy-session's alert")
	except Exception as e:
		Say("Could not send the alert: {}".format(e))


def StatusDir():
	# Where campy-acquire's watch writes recording.json (campy/watch.py's StatusPath)
	return os.environ.get("CAMPY_STATUS_DIR") or os.path.join(CampyFolder(), "status")


def WatchState(folder, since=None):
	"""
	The state campy-acquire's watch last wrote for the recording in folder
	(recording.json: recording, stopping, ended or failed), or None when it
	wrote none for it (since: not before that time). Its own end is ended or
	failed: written as it said how the recording ended.
	"""
	path = os.path.join(StatusDir(), "recording.json")
	try:
		if since and os.path.getmtime(path) < since - 2:
			return None # an earlier recording's
		with open(path, encoding="utf-8") as f:
			status = strictjson.load(f)
	except (OSError, ValueError):
		return None
	where = (status.get("session") or {}).get("folder") if isinstance(status, dict) else None
	if not where or not folder or os.path.normcase(os.path.abspath(where)) != os.path.normcase(os.path.abspath(folder)):
		return None
	return status.get("state")


def AnyFrames(folder):
	"""
	Whether any camera of the recording in folder recorded a frame: a
	hosttimes.npy (campy/frametimes.py's GrowingNpy: a frame's row goes in
	after its header) longer than its header. Without numpy, which
	campy-session doesn't load. True when that can't be told.
	"""
	import glob
	for path in glob.glob(os.path.join(glob.escape(folder), "*", "hosttimes.npy")):
		try:
			with open(path, "rb") as f:
				head = f.read(12)
			if len(head) < 12 or head[:6] != b"\x93NUMPY":
				return True
			end = 10 + int.from_bytes(head[8:10], "little") if head[6] == 1 else 12 + int.from_bytes(head[8:12], "little")
			if os.path.getsize(path) > end:
				return True
		except OSError:
			return True
	return False


def Stamp(t):
	return datetime.fromtimestamp(t).astimezone().isoformat(timespec="milliseconds") if t else None


def Python():
	# This environment's python, as a program to start (not pythonw: campy-acquire needs its console)
	exe = sys.executable
	if sys.platform == "win32" and os.path.basename(exe).lower() == "pythonw.exe":
		exe = os.path.join(os.path.dirname(exe), "python.exe")
	return exe


def AcquireOptions():
	"""
	Python's options for campy-acquire, started in this program's folder (a config's relative paths are from there).
	python -c imports from that folder first. In the one that holds campy's clone (git clone makes a folder named campy), that
	folder, which has no __init__.py, was taken for the package campy, and campy.campy for the package inside it: "cannot
	import name 'Main' from 'campy.campy'". -P leaves the folder out. Not where this campy itself is: one that isn't installed
	is found only there, and its campy-acquire must not be another, installed campy's.
	(python -m campy.session does start there: an editable install finds campy's modules, but campy.__file__ is None.)
	"""
	here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
	return [] if os.path.samefile(os.getcwd(), here) else ["-P"]


ACQUIRE = "import sys; sys.argv = ['campy-acquire'] + sys.argv[1:]; from campy.campy import Main; Main()"


class Session:
	"""One run of campy-session: run() starts the programs, waits, ends them, and returns campy-acquire's exit code."""

	def __init__(self, config, live_python=None, lock=True, detached=False, devices=None):
		self.config = config
		# The Pico, SpikeGLX, Windows' settings (campy/devices.py): the panel's, or None
		self.devices = devices
		self.live_python = live_python
		self.live_calibration = None # LiveCalibration's, found once: a campy-live started again takes the same
		self.calibration_doubt = None # calibrate.DoubtOf that calibration
		# The calibration a person said yes to in the panel's box, by its id ("": none was asked about). None: no page to ask
		# on (campy-session run). calibration_at: when that was, so that one that turns a day old meanwhile stops nothing
		self.calibration_ok = self.calibration_at = None
		self.take_lock = lock # False: the panel holds campy-session's lock (campy/panel.py)
		# True (the panel): campy-acquire and campy-live apart from this console altogether, so that closing the
		# panel's window never ends a recording; its Stop, and Ctrl-C here, reach campy-acquire through its stop file
		self.detached = detached
		self.view_wanted = False # the panel's "Open the viewer again", for the main thread (Watch)
		self.hung, self.hung_at, self.hung_looked = None, 0.0, 0.0 # campy-live stopped because it hung (CheckHung)
		self.folder = None
		self.state = "checking"
		self.parts = {}
		self.acquire = None # campy-acquire, from before it is started: whether it runs (Recording)
		self.refused = None # requireAllCameras: why campy-acquire did not start the recording (manifest.NotStarted)
		self.record = None # video off: session.json's writer (NoVideo)
		self.live_parts = [] # campy-live, and each time it was started again
		self.restarts = collections.deque() # when campy-live was started again
		self.restart_due = None
		self.problems = [] # what went wrong, in order: (time, text)
		self.presses = 0
		self.last_press = None
		self.status_at = 0
		self.stop_written = 0 # what campy-session asked of campy-acquire's stop file: 1 stop, 2 now
		# The page's Stop while campy-session starts, before campy-acquire runs (StopStarting): 1, or 2 (its Stop now). The
		# start then ends with nothing recorded, as at Ctrl-C (presses). stop_lock keeps it apart from campy-acquire's start
		self.stop_asked = 0
		self.stop_lock = threading.Lock()
		self.post_results, self.post_levels = {}, {} # (post_levels: "warn" for a step that is done, and says what is to be read)
		self.post_plan = None # the steps after the recording, in order, once they have started
		self.recording_span = [None, None] # video off: when the recording started and ended (NoVideo)
		self.no_video_end = None # video off: {clean, why, text}, once it has ended (post.CleanStop)
		self.device_watch = None # the Pico's, SpikeGLX's and RECORDER's alerts while it records (campy/devicewatch.py)

	# ---------------------------------------------------------- setup

	def Problem(self, text):
		self.problems.append((Stamp(time.time()), text))
		Say(text)

	def MakeFolder(self):
		base = os.path.abspath(str(self.config.Value("videoFolder", "./test")))
		if self.config.Value("sessionFolder", True):
			# A calibration recording's folder ends in _calibration (newfiles.MakeSessionFolder): campy-acquire records
			# into this one (sessionPath), so it is named here
			folder = newfiles.MakeSessionFolder({"videoFolder": base, "videoFilename": self.config.Value("videoFilename",
				"") if self.config.video else "", "labelCalibrationFolder": self.config.Value("labelCalibrationFolder",
				True)})
		else:
			folder = base
			# videoFolder itself (sessionFolder false), which may hold a recording already: refused here by campy-acquire's
			# own rule (newfiles.Check, as it runs it on the folder this gives it, sessionPath), before anything goes in.
			# Before, this session's logs and launcher.json went into it, and the devices started into it (SpikeGLX's run,
			# the Pico, RECORDER's avisoft.json), before campy-acquire refused it
			try:
				newfiles.Check(newfiles.UseSession(dict(self.config.acquire), folder))
				newfiles.SetPostAside(folder) # with video off too, when no campy-acquire does it
			except newfiles.WouldOverwrite as e:
				raise SessionError(str(e))
			os.makedirs(folder, exist_ok=True)
		self.folder = folder
		self.logs = os.path.join(folder, "logs")
		os.makedirs(self.logs, exist_ok=True)
		self.stopFile = os.path.join(self.logs, "campy-acquire.stop")
		# The config as given (its profiles, extends:, stay where they are), and the same in one file, profiles and
		# command-line options combined, which campy-session post reads again
		with open(os.path.join(self.logs, "session-config.original.yaml"), "w", encoding="utf-8") as f:
			f.write("# {} as campy-session read it, {}; command-line options: {}\n".format(self.config.path,
				Stamp(time.time()), " ".join(self.config.args) or "none"))
			f.write(self.config.text)
		with open(os.path.join(self.logs, "session-config.yaml"), "w", encoding="utf-8") as f:
			if self.config.switched_off:
				f.write("# Switched off on campy-session panel's page, for this recording: {}.\n".format(", ".join(
					SWITCH_TEXT[k] for k in self.config.switched_off)))
			f.write(self.config.resolved.ToYaml())
		self.acquireConfig = os.path.join(self.logs, "campy-acquire.yaml")
		if not self.config.video:
			return folder # no campy-acquire
		from campy import calibrate
		try:
			calibrate.WriteBoard(folder, self.config.Value("videoFilename", ""), self.config.post)
		except Exception as e: # whatever is wrong with it, the recording goes on
			self.Problem("board.toml couldn't be written into {} ({}): campy-live-view won't show the board's coverage."
				.format(folder, e))
		with open(self.acquireConfig, "w", encoding="utf-8") as f:
			f.write("# What campy-acquire ran{}.\n".format(" (liveFeed on: campy-session reads it)" if self.config.Feed()
				and not self.config.Value("liveFeed") else ""))
			f.write(self.config.AcquireYaml())
		return folder

	def LiveCommand(self, part):
		live, n = self.config.live, self.config.Cameras()[0]
		out = os.path.join(self.folder, "campy-live" if part == 1 else "campy-live.part{}".format(part))
		self.liveReady = os.path.join(self.logs, "campy-live{}.ready".format("" if part == 1 else ".part{}".format(part)))
		self.liveStop = os.path.join(self.logs, "campy-live.stop")
		command = [self.live_python, "-m", "campy.live", "--cameras", str(n),
			"--name", str(self.config.Value("liveFeedName", "campy-live")), "--model", live["model"],
			"--out", out, "--ready-file", self.liveReady, "--stop-file", self.liveStop, "--wait-sec", str(live["wait_s"]),
			"--launcher-pid", str(os.getpid())]
		if live["centroid"]:
			command += ["--centroid", live["centroid"]]
		if live["instance"]:
			command += ["--instance", live["instance"]]
		if live["animals"]:
			command += ["--animals", str(live["animals"])]
			if not any(str(a) == "--max-instances" or str(a).startswith("--max-instances=") for a in live["args"]):
				command += ["--max-instances", str(MaxInstancesFor(live["animals"], live["calibration"]))]
		if live["calibration"]:
			self.live_calibration = self.live_calibration or LiveCalibration(live["calibration"], (self.config.post or {}).get(
				"store_calibrations"))
			command += ["--calibration", self.live_calibration]
		shape = live["frame_shape"] or self.FrameShape()
		if shape and "--frame-shape" not in live["args"]:
			command += ["--frame-shape", shape]
		return command + [str(a) for a in live["args"]]

	def FrameShape(self):
		# --frame-shape: the cameras' frames, one shape, or one per camera when they differ
		return FrameShapeText(FrameShapes(self.config))

	def LiveEnv(self):
		env = dict(os.environ)
		env.pop(newfiles.SESSION_ENV, None)
		env.update({str(k): str(v) for k, v in self.config.live["env"].items()})
		env["PYTHONUNBUFFERED"] = "1"
		return env

	# ---------------------------------------------------------- the run

	def Run(self):
		self.lock = Lock().Take() if self.take_lock else None
		previous = signal.signal(signal.SIGINT, self.Press)
		# The computer kept awake (keepAwake) from before the recording to the end of the steps after it. campy-acquire's
		# own request ends with its cameras and post's starts with its steps: between them this waits for the Pico's last
		# gate, SpikeGLX's last file and campy-live's end (up to LIVE_END_S + LIVE_STOP_S), with nothing else held. With
		# video off there is no campy-acquire at all: this is the only request while the Pico records
		awake = keepawake.KeepAwake(bool(self.config.Value("keepAwake", True)), reason=AWAKE_REASON)
		try:
			awake.Start()
			if awake.how:
				Say("Keeping this computer awake until the steps after the recording end (keepAwake): {}.".format(
					awake.how))
			elif awake.problem:
				Say("Could not keep this computer awake for this session: {}. Set its sleep timeout to Never.".format(
					awake.problem))
			return self.Steps()
		except Exception as e:
			if self.folder is None or self.Recording():
				raise # nothing has started yet; or the recording runs, and goes on without campy-session
			return self.StartFailed(e)
		finally:
			keeper = getattr(self.devices, "keeper", None)
			if keeper is not None:
				keeper.LetGo() # an error in the recording's own code: RECORDER, if it still runs, is its keeper's to close
			try:
				signal.signal(signal.SIGINT, previous)
				if self.lock is not None:
					self.lock.Release()
			finally:
				awake.Stop()

	def Steps(self):
		config = self.config
		if not config.video:
			return self.NoVideo()
		if config.live is not None:
			if config.live["model"] == "sleap" and not (config.live["centroid"] and config.live["instance"]):
				raise SessionError("live: no centroid: and instance: in the config. panel.models and panel.model_sets are "
					"the panel's (campy-session panel picks the models); campy-session run needs the two folders.")
			self.live_python = self.live_python or LivePython(config.live)[0]
			found = CheckLiveEnv(self.live_python, self.LiveEnv())
			problem = LiveEnvProblem(self.live_python, found, config.live["model"])
			if problem:
				raise SessionError(problem)
			other = OtherCampy(self.live_python, found)
			if other:
				Say(other)
			if config.live["calibration"]: # a refused one stops the start here, with nothing started yet
				from campy import calibrate
				self.live_calibration = LiveCalibration(config.live["calibration"], (config.post or {}).get(
					"store_calibrations"))
				self.calibration_doubt = doubt = calibrate.DoubtOf(self.live_calibration, self.calibration_at,
					by_file=not os.path.isdir(str(config.live["calibration"])))
				if doubt and self.calibration_ok is not None and not calibrate.SaidYes(self.calibration_ok, doubt):
					raise SessionError("Not started: another calibration was put there since you pressed Start, or something new is "
						"known of it ({}). {} Press Start again: the page then asks about it.".format(self.live_calibration, doubt["says"]))
		self.MakeFolder()
		Say("Recording into {}".format(self.folder))
		Say("Logs: {}".format(self.logs))
		for text in config.replaced:
			Say(text)
		self.Status()
		if self.devices is not None:
			self.state = "preparing"
			self.Status()
			try:
				self.devices.Before(self)
			except SessionError as e:
				self.state = "failed"
				self.Problem(str(e))
				self.Status()
				return 1
			if self.StopAsked():
				return self.StoppedBeforeRecording()
			# From here, as SpikeGLX's run and RECORDER have started: while campy-live and campy-box start
			# (WatchStarting), then while campy-acquire records (Watch)
			self.StartDeviceWatch(video=True)

		if config.live is not None and not self.StartLive(1, wait=True):
			if config.live["required"]:
				self.state = "failed"
				self.Problem("No recording: campy-live did not start, and live.required is true.")
				self.StopDevices(1)
				self.Status()
				return 1
		if config.live is not None and config.live["watch"] and not self.StopAsked():
			self.StartWatch()
		if self.StopAsked():
			return self.StoppedBeforeRecording()
		if config.box is not None and not self.StartBox():
			if config.box["required"]:
				self.state = "failed"
				self.Problem("No recording: campy-box did not set the board up, and box.required is true.")
				self.EndLive()
				self.EndWatch()
				self.StopDevices(1)
				self.Status()
				return 1
		if self.StopAsked():
			return self.StoppedBeforeRecording()

		if config.view["show"]:
			self.StartView()
		if self.StopAsked(): # while the view started
			return self.StoppedBeforeRecording()

		env = dict(os.environ, PYTHONUNBUFFERED="1")
		env[LAUNCHER_ENV] = VERSION
		env.pop(newfiles.SESSION_ENV, None)
		acquire = self.acquire = Part("acquire", [Python()] + AcquireOptions() + ["-c", ACQUIRE, self.acquireConfig,
			"--sessionPath", self.folder, "--stopFile", self.stopFile], os.path.join(self.logs, "campy-acquire.log"), env=env,
			cwd=os.getcwd(), apart="console" if self.detached else False)
		acquire.Start()
		keeper = getattr(self.devices, "keeper", None)
		if keeper is not None:
			keeper.Tell(until=acquire.process.pid) # RECORDER's keeper: what RECORDER is kept open for
		with self.stop_lock: # from here, the page's Stop is campy-acquire's (RequestStop), not the start's (StopStarting)
			self.parts["acquire"] = acquire
		if self.StopAsked():
			# A Ctrl-C, or the page's Stop, as campy-acquire started: Press, or StopStarting, found no campy-acquire to
			# stop, and the press may have come before campy-acquire was there to get it too. Its stop file says it
			# (campy-acquire refuses to start with one there, or stops as it sees it); a press that did find it wrote the
			# file already, and this writes nothing
			self.RequestStop(1)
			if self.stop_asked and self.devices is not None:
				self.devices.Ask("stop", "now") # the page's Stop as campy-acquire's loop takes it: the Pico never starts
		self.state = "recording"
		self.Status()

		while not acquire.Check():
			self.Watch()
			time.sleep(0.2)
		if self.device_watch is not None:
			self.LastDeviceCheck()
			self.device_watch.Halt() # before the devices stop: their end is no problem
		self.state = "stopping"
		code = acquire.code
		if code == 0:
			Say("campy-acquire ended: every camera recorded to the end.")
		elif code == manifest.NOT_STARTED_CODE and self.Refused():
			self.NotStarted(acquire)
		else:
			self.Problem("campy-acquire ended with exit code {}: see {}.".format(code, acquire.log))
			self.AcquireEnded(acquire)
		self.Status()
		self.EndBox()
		if self.devices is not None:
			self.devices.After(self, code)
			self.Status()
		self.EndDeviceWatch()
		self.EndLive()
		self.EndWatch()
		view = self.parts.get("view")
		if view is not None:
			if config.view["keep_open"] and view.Running() and not self.refused:
				Say("The view stays open (view.keep_open): close it when you are done.")
			else:
				view.End()
		if not self.refused:
			self.Post()
		self.state = "done" if code == 0 else "failed"
		self.Status()
		return code

	def NoVideo(self):
		"""
		Video switched off on the panel's page: the Pico's bouts (no camera
		pulse: CAMERA=0) and SpikeGLX's run, with no cameras, so no
		campy-acquire, campy-live or view. As with cameras: SpikeGLX's run and
		the gate check first (Devices.Before), then the Pico waits for the
		page's Start the Pico (or its start time); Stop on the page works as
		ever. The recording ends with the Pico's session: its last gate, then
		SpikeGLX's run stopped (Devices.After). session.json is campy's own
		(manifest.Session, as campy-acquire writes it), with no cameras.
		"""
		devices = self.devices
		if devices is None or devices.pico is None or devices.sglx is None:
			raise SessionError("Video off needs a Pico and SpikeGLX in the config: with no cameras, they are the recording.")
		self.MakeFolder()
		Say("Recording into {} (video off: the Pico's bouts and SpikeGLX, no cameras)".format(self.folder))
		Say("Logs: {}".format(self.logs))
		params = dict(self.config.acquire, numCams=0, videoFolder=self.folder)
		record = self.record = manifest.Session(params, self.config.resolved.sources, self.config.path,
			probe=manifest.Probe(ffmpeg=False), say=Say)
		record.Start(params)
		self.state = "preparing"
		self.Status()
		try:
			devices.Before(self)
		except SessionError as e:
			self.state = "failed"
			self.Problem(str(e))
			self.no_video_end = {"clean": False, "why": str(e)}
			record.End(error=str(e), exit_code=1)
			self.Status()
			return 1
		if self.presses or self.stop_written:
			self.no_video_end = {"clean": False, "why": "stopped before the Pico started"}
			code = self.StoppedBeforeRecording()
			record.End(interrupted=True, exit_code=code)
			return code
		self.state = "recording"
		self.recording_span = [time.time(), None]
		self.Status()
		watch = self.StartDeviceWatch(video=False)
		while True:
			self.Watch()
			if devices.pico_started and not devices.pico.Running():
				break # the Pico's session has ended, by itself or stopped from the page
			if not devices.pico_started and self.stop_written:
				break # Stop before the Pico started
			time.sleep(0.2)
		self.recording_span[1] = time.time()
		if watch is not None:
			# Once more, as the Pico's session has ended (how it ended: the status read now, not 2 s ago), then no more
			devices.cached_at = 0.0
			watch.Check(force=True)
			watch.Halt()
		self.state = "stopping"
		self.Status()
		devices.After(self, 0)
		pico = (devices.pico.Status() or {}) if devices.pico_started else {}
		failed = [step["name"] for step in devices.steps if step["state"] == "failed"]
		if not devices.pico_started:
			why = "the Pico never started: no bout was recorded"
		elif pico.get("error") or pico.get("state") != "done":
			why = "the Pico's session ended {}".format("with an error: {}".format(pico["error"]) if pico.get("error")
				else "as {}".format(pico.get("state")))
		elif failed:
			why = "{} failed".format(", ".join(failed))
		else:
			why = None
		stopped = watch.stopped if watch is not None else None
		if stopped:
			why = "campy stopped it: {}".format(stopped) # the disk was nearly full (devicewatch.CheckDisk)
		# The bouts run: the plan's, for a session that ran to its end; else as far as the Pico got
		bouts = (devices.plan or {}).get("bouts") if why is None and not devices.stop_mode else pico.get("bout") or 0
		self.no_video_end = {"clean": why is None, "why": why, "text": "Video off: {} bout{} of the Pico{}, SpikeGLX's run "
			"in spikeglx{}".format(bouts, "" if bouts == 1 else "s", ", stopped {}".format("after its bout" if
			devices.stop_mode == "bout" else "early") if devices.stop_mode else "", os.sep)}
		interrupted = bool(devices.stop_mode) and not stopped
		record.End(interrupted=interrupted, error=why if why and not interrupted else None,
			exit_code=0 if why is None or interrupted else 1)
		self.Status()
		self.EndDeviceWatch(why=None if interrupted else why, took=self.recording_span[1] - self.recording_span[0])
		self.Post()
		self.state = "done" if why is None else "failed"
		self.Status()
		return 0 if why is None else 1

	def StartDeviceWatch(self, video):
		# The Pico's, SpikeGLX's and RECORDER's alerts (campy/devicewatch.py), once they have started (Devices.Before):
		# with video, from before campy-live and campy-box start (WatchStarting); video off, the disk's too, and how it
		# ended. Never stops a recording from starting
		devices = self.devices
		if devices is None or all(getattr(devices, name, None) is None for name in ("pico", "sglx", "avisoft")):
			return None
		try:
			from campy import devicewatch
			self.device_watch = devicewatch.DeviceWatch(self, devices, video=video, say=Say).Start()
		except Exception as e:
			self.Problem("The devices' alerts didn't start ({}): the recording goes on without them.".format(e))
			self.device_watch = None
		return self.device_watch

	def LastDeviceCheck(self):
		"""
		The devices' watch once more as campy-acquire has ended, before campy
		stops the devices: it looks every 2 s, so an end in the last 2 s (a USB
		hub that takes RECORDER and the cameras with it) was said on the page
		but sent no alert, as NoVideo's last check does. RECORDER is looked at
		again first (WatchAudio looks every 0.2 s), and the Pico's and
		SpikeGLX's status is read now, not up to 2 s ago (not from a SpikeGLX
		that doesn't answer: waiting for it would hold up the end). An error
		here is said: the recording's end goes on.
		"""
		devices = self.devices
		try:
			if devices.avisoft is not None and not devices.avisoft.Running():
				devices.WatchAudio(self, ended=True)
			if (devices.cached.get("spikeglx") or {}).get("answers", True):
				devices.cached_at = 0.0
			self.device_watch.Check(force=True)
		except Exception as e:
			Say("The devices' last check failed ({}): one that ended just before the cameras may have sent no alert.".format(e))

	def StopDevices(self, code):
		# A start that stops before campy-acquire: what Devices.Before started (SpikeGLX's run, RECORDER) is stopped,
		# the devices' watch halted first (their end is no problem), and ended after
		if self.device_watch is not None:
			self.device_watch.Halt()
		if self.devices is not None:
			self.devices.After(self, code)
		self.EndDeviceWatch()

	def EndDeviceWatch(self, why=None, took=None):
		watch, self.device_watch = self.device_watch, None
		if watch is None:
			return
		watch.Halt()
		try:
			watch.Ended(why, took)
		except Exception as e:
			Say("The devices' alerts didn't end well: {}".format(e))

	def Refused(self):
		# Why campy-acquire did not start the recording, kept in self.refused; None when session.json doesn't say so
		from campy import post
		try:
			self.refused = post.Refused(self.folder)
		except OSError as e:
			Say("Could not read the recording's session.json: {}".format(e))
		return self.refused

	def NotStarted(self, acquire):
		"""
		campy-acquire did not start the recording (requireAllCameras): said
		with the cameras and why, on the page's Steps too. What campy-session had
		started (campy-box, SpikeGLX's run, RECORDER, campy-live, the view) then
		ends as after any recording, but campy-live isn't waited for, the view
		doesn't stay open, and no steps run: there is no recording.
		campy-acquire has sent the alert; it is sent here if it could not.
		"""
		self.Problem(self.refused["why"])
		if self.config.resolved.sources["requireAllCameras"].note == BY_BOX:
			Say("(requireAllCameras is on here {}.)".format(BY_BOX))
		if self.devices is not None:
			self.devices.Step("Cameras", "failed", "; ".join("{}: {}".format(name, why) for name, why in
				self.refused["missing"].items()) or self.refused["why"])
		if WatchState(self.folder, acquire.started) is None:
			Alert("session/campy-acquire", self.refused["why"])

	def AcquireEnded(self, acquire):
		"""
		campy-acquire ended with an error: its watch says how the recording
		ended (the end summary, and recording.json ended or failed), unless
		it never got to (killed: SIGKILL, out of memory, Task Manager; a
		crash; or an error before its watch started). Then nothing reached the
		alerts: it is sent from here, critical.
		"""
		state = WatchState(self.folder, acquire.started)
		if state in ("ended", "failed"):
			return False
		how = ExitCodeText(acquire.code)
		if state is None:
			text = "campy-acquire ended with {} before its recording watch started, so the recording may not have " \
				"started at all: {}. See {}.".format(how, self.folder, acquire.log)
		else:
			text = "campy-acquire ended with {} while it recorded {}, without saying how the recording ended: it was " \
				"killed, or crashed. See {}.".format(how, self.folder, acquire.log)
		Alert("session/campy-acquire", text)
		return True

	def Post(self):
		# After a clean stop (post.CleanStop reads launcher.json, just written): post.py; a Ctrl-C from here on stops
		# them between steps (ffmpeg, stopped mid-remux, leaves the original as it was). The computer is kept awake
		# while they run, as campy-acquire kept it while it recorded (keepAwake)
		from campy import post
		self.state = "post"
		self.Status()
		pressed = self.presses
		self.post_results = post.Run(self.folder, self.config.post, live_python=self.live_python,
			stop=lambda: self.presses > pressed, only=None if self.config.video else post.NO_VIDEO_STEPS,
			keep_awake=bool(self.config.Value("keepAwake", True)), levels=self.post_levels)

	def StartView(self):
		# In the temporary folder (children.Child); -P: no module is taken from there
		view = Part("view", [self.ViewPython(), "-P", "-m", "campy.liveview", "--cameras", str(self.config.Cameras()[0]),
			"--name", str(self.config.Value("liveFeedName", "campy-live"))] + self.RateArgs() + self.PauseArgs() +
			self.AudioArgs() + [str(a) for a in self.config.view["args"]],
			os.path.join(self.logs, "campy-live-view.log"), env=self.ViewEnv(), tied=True)
		self.parts["view"] = view.Start()
		return view

	def RateArgs(self):
		# Without tracking, the cameras alone at displayFrameRate (with it, the view keeps up with campy-live's results)
		rate = self.config.DisplayRate()
		return ["--fps", "{:g}".format(rate)] if self.config.live is None and rate > 0 else []

	def AudioArgs(self):
		# With RECORDER's audio and its ring buffer (avisoft: with ring: true), the view opens with its audio section
		# shown (the owner's wish, 18 December 2026). Only with the ring: without it RECORDER lets no program read what
		# it writes, and the section could only say so all recording (the owner chose this, 19 December). Before the
		# config's view: args, so that a --no-audio there starts it hidden
		avisoft = getattr(self.config, "avisoft", None)
		return ["--audio"] if avisoft is not None and avisoft.get("ring") else []

	def PauseArgs(self):
		# The viewer tells planned trigger pauses (all cameras at once) from a camera stopping, as the watch does
		out = []
		for key, option in (("alertTriggerPauseSec", "--pause-sec"), ("alertNoFramesSec", "--stop-sec")):
			value = self.config.Value(key, None)
			try:
				if value not in (None, "None", "") and float(value) > 0:
					out += [option, str(float(value))]
			except (TypeError, ValueError):
				pass
		return out

	def ReopenView(self):
		# The panel's "Open viewer": a view again, while the cameras record, if the last one has closed
		view = self.parts.get("view")
		if self.state != "recording" or (view is not None and view.Running()):
			return False
		Say("Opening campy-live-view again.")
		self.StartView()
		return True

	def ViewPython(self):
		if self.config.view["python"]:
			return self.config.view["python"]
		if self.live_python:
			return self.live_python
		try:
			return LivePython({})[0] # campy-live's registered environment draws the view best (OpenCV, Qt)
		except SessionError:
			return Python()

	def ViewEnv(self):
		return self.LiveEnv() if self.config.live is not None else dict(os.environ, PYTHONUNBUFFERED="1")

	def StartLive(self, part, wait=False):
		if part == 1:
			lines = LiveDefaultWarnings(self.config)
			if lines:
				Say(defaults.Message(lines, "campy-session"))
		live = Part("live" if part == 1 else "live.part{}".format(part), self.LiveCommand(part),
			os.path.join(self.logs, "campy-live.log" if part == 1 else "campy-live.part{}.log".format(part)),
			env=self.LiveEnv(), cwd=self.folder, apart="console" if self.detached else True)
		for path in (self.liveReady, self.liveStop):
			if os.path.exists(path):
				os.remove(path)
		self.live_parts.append(live.Start())
		self.parts["live"] = live
		if not wait:
			return True
		self.state = "starting live"
		Say("Starting campy-live (its models load and warm up: 5-40 s)...")
		t0 = time.monotonic()
		while not os.path.exists(self.liveReady):
			if live.Check():
				self.Problem("campy-live stopped as it started (exit code {}): see {}.{}".format(live.code, live.log,
					"" if self.config.live["required"] else " Recording without tracking."))
				return False
			if self.StopAsked():
				# StoppedBeforeRecording ends it, as StartBox's. Before December 2026 this said False, so with live.required
				# a Ctrl-C here ended the start as campy-live failing ("No recording: campy-live did not start"), and left
				# campy-live running
				return True
			if time.monotonic() - t0 > self.config.live["ready_timeout_s"]:
				self.Problem("campy-live was not ready after {:g} s (live.ready_timeout_s): see {}.{}".format(
					self.config.live["ready_timeout_s"], live.log, "" if self.config.live["required"] else
					" Recording without tracking."))
				self.EndLive()
				return False
			self.WatchStarting()
			time.sleep(0.1)
		live.tail.Read()
		Say("campy-live is ready, after {:.1f} s.".format(time.monotonic() - t0))
		return True

	def WatchStarting(self):
		"""
		While campy-session waits for campy-live (up to live.ready_timeout_s,
		120 s) and campy-box (box.ready_timeout_s, 30 s) to start, after
		Devices.Before and before campy-acquire: the devices that have started,
		as Watch watches them once campy-acquire runs. RECORDER closing by
		itself or writing nothing (Devices.WatchStarting: said at once, with
		any dialog it showed), and the devices' alerts (SpikeGLX's run
		stopping, RECORDER's end). Before December 2026 nothing watched them
		then. The page's asks (Devices.Watch) wait for Watch, but its Stop is
		taken now (StopStarting), and these waits end on it.
		"""
		if self.devices is not None:
			self.devices.WatchStarting(self)
		if self.device_watch is not None:
			self.device_watch.Check()

	def Watch(self):
		# While the cameras record: the logs shown, campy-live started again if it died, the status written
		for name, part in list(self.parts.items()):
			if name == "acquire":
				continue
			if part.Check():
				if name.startswith("live"):
					self.LiveDied(part)
				elif name == "view":
					Say("campy-live-view closed (exit code {}).".format(part.code))
				elif name == "box":
					self.BoxEnded(part)
				elif name == "watch" and part.code not in (0, None):
					text = "campy-watch stopped ({}): see {}. The recording goes on, without its alerts about the " \
						"live tracking, and without telling when campy-live hangs.".format(
						ExitCodeText(part.code), part.log)
					self.Problem(text)
					Alert("session/campy-watch", text, "warning")
		self.CheckHung()
		if self.devices is not None:
			self.devices.Watch(self)
		if self.device_watch is not None:
			self.device_watch.Check()
		if self.view_wanted:
			self.view_wanted = False
			self.ReopenView()
		if self.restart_due is not None and time.monotonic() >= self.restart_due:
			self.restart_due = None
			n = len(self.live_parts) + 1
			Say("Starting campy-live again (campy-live.part{}).".format(n))
			self.restarts.append(time.monotonic())
			self.StartLive(n)
		if time.monotonic() - self.status_at >= STATUS_EVERY_S:
			self.Status()

	def BoxPaths(self):
		return dict(out=os.path.join(self.folder, newfiles.BOX_LOGS), ready=os.path.join(self.logs, "campy-box.ready"),
			stop=os.path.join(self.logs, "campy-box.stop"), status=os.path.join(self.logs, "campy-box.status.json"))

	def StartBox(self):
		"""
		campy-box (campy/box.py), before the cameras: it sets the board up and starts the task at the first camera
		frame, so its frame 1 is the recording's. Apart from this console's Ctrl-C and not tied to campy-session: it
		ends with the recording (its stop file, or the recording's end, which it watches itself). True once it says
		the board is set up.
		"""
		box, paths = self.config.box, self.BoxPaths()
		command = [Python(), "-m", "campy.box", box["task"], "--out", paths["out"], "--ready-file", paths["ready"],
			"--stop-file", paths["stop"], "--status-file", paths["status"], "--start-with-frames",
			"--recording-folder", self.folder, "--launcher-pid", str(os.getpid()),
			"--live-name", str(self.config.Value("liveFeedName", "campy-live"))] # for a task's poses
		if box["port"]:
			command += ["--port", box["port"]]
		command += self.CameraArgs()
		command += [str(a) for a in box["args"]]
		env = dict(os.environ, PYTHONUNBUFFERED="1")
		env.pop(newfiles.SESSION_ENV, None)
		part = Part("box", command, os.path.join(self.logs, "campy-box.log"), env=env, cwd=self.folder,
			apart="console" if self.detached else True)
		self.parts["box"] = part.Start()
		Say("Starting campy-box ({}): the board is set up, and the task starts with the first camera frame.".format(
			os.path.basename(box["task"])))
		deadline = time.monotonic() + box["ready_timeout_s"]
		while time.monotonic() < deadline and not self.StopAsked():
			if os.path.exists(paths["ready"]):
				Say("campy-box is ready.")
				return True
			if part.Check():
				self.Problem("campy-box ended before the board was set up (exit code {}): see {}.".format(part.code,
					part.log))
				return False
			self.WatchStarting()
			time.sleep(0.1)
		if self.StopAsked():
			return True # StoppedBeforeRecording ends it
		self.Problem("campy-box did not set the board up within {:g} s (box.ready_timeout_s): see {}.".format(
			box["ready_timeout_s"], part.log))
		self.EndBox()
		return False

	def CameraArgs(self):
		"""
		campy-box's options when its board makes the camera pulses (triggerController: box): the settings
		campy-acquire would give its Arduino. As many pulses as campy-acquire takes frames (recTimeInSec x frameRate,
		rounded as campy/cameras/unicam.py does), started once campy-acquire has stopped waiting for the cameras: with
		those that are ready, as it starts its own trigger, or only with every one (Config.AllCameras).
		"""
		from campy import configurator
		v = self.config.Value
		if configurator.Board(v("triggerController", "arduino")) != "box":
			return []
		pins = v("digitalPins", [])
		pins = pins if isinstance(pins, (list, tuple)) else [pins]
		args = ["--camera-fps", str(float(v("frameRate"))), "--camera-frames",
			str(int(round(float(v("recTimeInSec")) * float(v("frameRate"))))),
			"--camera-pins", ",".join(str(p) for p in pins), "--cameras-when-ready"]
		if self.config.AllCameras():
			args.append("--all-cameras")
		if str(v("syncPin", "None")) != "None":
			gaps = v("syncGapMs", [200, 1000])
			gaps = gaps if isinstance(gaps, (list, tuple)) else [gaps]
			args += ["--sync-pin", str(v("syncPin")), "--sync-pulse-ms", str(v("syncPulseMs", 10)),
				"--sync-gap-ms", ",".join(str(g) for g in gaps)]
			if str(v("syncSeed", "None")) != "None":
				args += ["--sync-seed", str(v("syncSeed"))]
		return args

	def BoxSummary(self):
		try:
			with open(self.BoxPaths()["out"] + ".json", encoding="utf-8") as f:
				return strictjson.load(f)
		except (OSError, ValueError):
			return {}

	def BoxEnded(self, part):
		# campy-box ended while the cameras record: the task ended by itself, or it failed (the board makes the box safe
		# by itself either way)
		summary = self.BoxSummary()
		if part.code == 0 and summary.get("task_ended"):
			ended = str(summary.get("ended"))
			text = "campy-box: the task ended {}.".format("after its " + ended if ended.endswith(" trials") else
				"in its end " + ended if ended.startswith("state ") else "(its time was up), after {} trials".format(
				summary.get("trials")))
			if self.config.box["end_recording"]:
				Say(text + " Stopping the recording (box.end_recording).")
				self.RequestStop(1)
			else:
				Say(text + " The recording goes on to its own end.")
			return
		self.BoxFailed(part, summary, "during the recording", "; the recording goes on without the task")

	def BoxFailed(self, part, summary, when, then=""):
		# Says that campy-box failed, on the console, the page and as an alert, unless it ended as it should: the task's
		# own end, or the recording's
		if part.code == 0 and (summary.get("task_ended") or summary.get("ended") in ("stop file", "the recording ended")):
			return
		text = "campy-box stopped {} ({}{}): see {}. The board made the box safe{}.".format(when,
			ExitCodeText(part.code), ", " + summary["ended"] if summary.get("ended") else "", part.log, then)
		self.Problem(text)
		Alert("session/campy-box", text)

	def EndBox(self):
		# campy-box's stop file; it ends the task and makes the box safe (alloff), then it is ended. One that failed after
		# Watch's last look, or as it ended, is said to have failed here (until 29 December 2026 nothing said it)
		box = self.parts.get("box")
		if box is None:
			return
		stuck = False
		if box.Running():
			try:
				stopfile.Write(self.BoxPaths()["stop"])
			except OSError as e:
				Say("Could not write campy-box's stop file: {}".format(e))
			deadline = time.monotonic() + BOX_END_S
			while not box.Check() and time.monotonic() < deadline:
				box.tail.Read()
				time.sleep(0.1)
			stuck = box.Running()
			box.Check() # one that ended just now: its exit code
			if stuck:
				self.Problem("campy-box did not end within {:g} s of its stop file: ended. Its board makes the box safe "
					"once it hears nothing (its watchdog).".format(BOX_END_S))
				box.End()
		elif not box.Check():
			return # its end was seen before (BoxEnded, StartBox), and said
		summary = self.BoxSummary()
		if summary:
			Say("campy-box: {} trials; ended: {}.".format(summary.get("trials"), summary.get("ended")))
		if self.parts.get("acquire") is not None and not stuck: # there was a recording (else the start's end is said)
			self.BoxFailed(box, summary, "as the recording ended")

	def BoxStatus(self):
		if self.config.box is None or self.folder is None:
			return None
		try:
			with open(self.BoxPaths()["status"], encoding="utf-8") as f:
				status = strictjson.load(f)
		except (OSError, ValueError):
			status = {}
		status["task"] = os.path.basename(self.config.box["task"])
		return status

	def StartWatch(self):
		# campy-watch (campy/livewatch.py), beside campy-live: what campy-live-view shows in red, sent as alerts once
		# it lasts, into alerts-live.log in the recording's folder. Not tied to campy-session: it watches the recording
		# to its end, as campy-live tracks it
		self.watchStop = os.path.join(self.logs, "campy-watch.stop")
		watch = Part("watch", [self.live_python or Python(), "-m", "campy.livewatch",
			"--name", str(self.config.Value("liveFeedName", "campy-live")), "--cameras", str(self.config.Cameras()[0]),
			"--stop-file", self.watchStop, "--launcher-pid", str(os.getpid())],
			os.path.join(self.logs, "campy-watch.log"), env=self.LiveEnv(), cwd=self.folder,
			apart="console" if self.detached else True)
		self.parts["watch"] = watch.Start()
		return watch

	def CheckHung(self, now=None):
		"""
		campy-live that hangs (it runs, and makes no result while the cameras
		record): campy-watch says so in alerts-live.log, key live/campy-live,
		after LIVE_STALL_S (30 s). It is then stopped (its stop file; ended LIVE_STOP_S later
		if it does not stop) and started again as one that died (LiveDied).
		"""
		live = self.parts.get("live")
		if live is None or not live.Running() or not self.config.live or not self.config.live["restart"]:
			return
		now = time.time() if now is None else now
		if self.hung is live:
			if now - self.hung_at > LIVE_STOP_S:
				self.Problem("campy-live did not stop within {:g} s of its stop file: ended.".format(LIVE_STOP_S))
				live.End() # which sees it end (Check), so Watch will not: started again from here
				self.LiveDied(live)
			return
		if now - self.hung_looked < STATUS_EVERY_S:
			return
		self.hung_looked = now
		event = LastAlert(os.path.join(self.folder, "alerts-live.log"), "live/campy-live")
		if event is None or event.get("state") != "open" or (event.get("time") or 0) <= (live.started or now):
			return
		self.Problem("campy-watch: campy-live made no result for {:g} s while the cameras record: it is stopped, to "
			"be started again.".format(LIVE_STALL_S))
		self.hung, self.hung_at = live, now
		try:
			stopfile.Write(self.liveStop)
		except OSError as e:
			Say("Could not write campy-live's stop file: {}".format(e))

	def LiveDied(self, part):
		# campy-live ends by itself, exit code 0, once the feed has: as the cameras close, often before campy-acquire ends
		# (one that ends after it: EndLive)
		hung, self.hung = self.hung is part, None
		if part.code == 0 and not hung:
			Say("campy-live finished: the feed ended.")
			return
		if not hung:
			self.Problem("campy-live stopped while the cameras record (exit code {}): see {}. The recording goes on."
				.format(part.code, part.log))
		if not self.config.live["restart"]:
			Say("It is not started again (live.restart is false).")
			return
		now = time.monotonic()
		while self.restarts and now - self.restarts[0] > 3600:
			self.restarts.popleft()
		if len(self.restarts) >= RESTARTS_PER_HOUR:
			text = "campy-live stopped {} times within the hour: not started again. The recording goes on " \
				"untracked.".format(len(self.restarts) + 1)
			self.Problem(text)
			Alert("live/campy-live/restarts", text)
			return
		after = RESTART_AFTER_S[min(len(self.restarts), len(RESTART_AFTER_S) - 1)]
		self.restart_due = now + after
		Say("Starting it again in {:g} s.".format(after))

	def Recorded(self, part, attached):
		# Whether campy-live or campy-watch (part) may have anything to finish once campy-acquire has ended: not when
		# campy-acquire never started, nor when it recorded no frame (a Ctrl-C as it started, a crash as it opened the
		# cameras) and part's log doesn't say it found the feed (attached). It then waits for a feed that never comes
		# (it doesn't take one that has ended), until campy-session ends; campy-session gave it LIVE_END_S (60 s)
		if not self.parts.get("acquire") or self.refused:
			return False
		if AnyFrames(self.folder):
			return True
		try:
			with open(part.log, encoding="utf-8", errors="replace") as f:
				return attached in f.read()
		except (OSError, TypeError):
			return True

	def StoppedBeforeRecording(self):
		# Ctrl-C, or the page's Stop (StopStarting), before campy-acquire started: nothing recorded. What did start is
		# ended: campy-box, campy-live, campy-watch, the view, and the devices' runs (SpikeGLX's, RECORDER; before, a
		# Ctrl-C while campy-live started left it running)
		self.state = "stopped"
		page = self.stop_asked and not self.presses
		self.Problem("Stopped ({}) before the recording started: nothing was recorded.".format("the page's Stop" if page
			else "Ctrl-C"))
		if page and self.devices is not None:
			self.devices.stop_mode = "now" # Devices.After says the Stop is done
			self.devices.Step("Stop", "running", "before the recording started: nothing is recorded")
		self.EndBox()
		self.EndLive()
		self.EndWatch()
		view = self.parts.get("view")
		if view is not None:
			view.End()
		self.StopDevices(1)
		self.Status()
		return 1

	def Recording(self):
		# Whether the recording itself has started, which an error in campy-session must never stop: campy-acquire (its
		# process, there before parts has it), or with video off the Pico's session, also one whose start's answer was lost
		if self.config.video:
			return self.acquire is not None and self.acquire.process is not None
		pico = self.devices.pico
		return bool(self.devices.pico_started or self.state == "recording" and pico is not None and pico.Running())

	def StartFailed(self, e):
		"""
		A start that ends on an error none of its steps expects (e), such as a
		view whose python is gone, once the recording has its folder and before
		it runs (Recording): what had started is ended, as
		StoppedBeforeRecording ends it, each part on its own, so that one that
		fails to end leaves none of the others running. Then it is said as a
		failed start, with what may still be running (LeftRunning), exit code 1,
		its traceback kept (KeepError). One problem, the first: the panel's page
		shows no other after a start that recorded nothing. Before December 2026
		SpikeGLX's run and RECORDER went on with nothing to stop them, and the
		panel ended with a traceback.
		"""
		self.state = "failed"
		at, devices, errors = Stamp(time.time()), self.devices, {}
		why = str(e) if isinstance(e, SessionError) else "; ".join(["{}: {}".format(type(e).__name__, e)] +
			getattr(e, "__notes__", []))
		kept = self.KeepError()
		recorder = devices.avisoft.proc if devices is not None and devices.avisoft is not None else None

		def Try(what, call):
			try:
				call()
			except Exception as again:
				errors[what] = "{}: {}".format(type(again).__name__, again)
				self.KeepError()

		def Tell(state, text): # on the console, and on the page as one of the devices' steps
			Say(text) if devices is None else devices.Step("Start", state, text)
		Try("console", lambda: Tell("running", "the start failed ({}): what it had started is being stopped".format(why)))
		for end in [self.EndBox, self.EndLive, self.EndWatch] + [part.End for part in self.parts.values()]:
			Try("parts", end) # the parts' own ends: the view's, and that of one of the three that hasn't ended
		if devices is not None:
			if self.device_watch is not None:
				self.device_watch.Halt() # their end is no problem
			Try("devices", lambda: devices.After(self, 1))
			Try("RECORDER", lambda: devices.StopAudio(self)) # when After failed before it came to it
		left = self.LeftRunning(recorder, errors.get("devices"))
		ended = "Not all that it had started is stopped. This may still be running: {}. Check it before the next " \
			"start.".format("; ".join(left)) if left else "What it had started is stopped."
		text = "No recording: the start failed ({}). {}{}".format(why, ended,
			" The whole error, for whoever looks into it: {}".format(kept) if kept else "")
		self.problems.insert(0, (at, text))
		Try("console", lambda: Tell("failed", text))
		Try("alerts", lambda: self.EndDeviceWatch(why="the start failed ({}). {}".format(why, ended[:-1])))
		if self.record is not None:
			self.no_video_end = {"clean": False, "why": text}
			Try("session.json", lambda: self.record.End(error=text, exit_code=1))
		Try("launcher.json", self.Status)
		return 1

	def LeftRunning(self, recorder, error):
		# What a failed start may have left running, by name, and why. recorder: RECORDER's process, when it had started;
		# error: the one that Devices.After ended on, which is no SpikeGLXError (that one is in SpikeGLX's step)
		left = [part.Program() for part in self.parts.values() if part.Running()]
		if self.devices is not None:
			steps = {step["name"]: step for step in self.devices.steps}
			sglx, gate = steps.get("SpikeGLX", {}), steps.get("Gate check", {})
			if self.devices.sglx_started:
				left.append("SpikeGLX ({})".format(sglx.get("text") if sglx.get("state") == "failed" else
					"its run didn't stop: {}".format(error)))
			elif sglx.get("state") == "running":
				left.append("SpikeGLX (its run was just being started)")
			if gate.get("state") == "running":
				left.append("the Pico (its gate check was running)")
		if recorder is not None and recorder.poll() is None:
			left.append("RECORDER (it hasn't closed)")
		return left

	def KeepError(self):
		# The traceback of the error being handled, added to ERROR_LOG: its path; on the console when it can't be written
		import traceback
		path = os.path.join(self.logs, ERROR_LOG)
		try:
			with open(path, "a", encoding="utf-8", errors="backslashreplace") as f:
				f.write("{}\n{}\n".format(Stamp(time.time()), traceback.format_exc()))
			return path
		except OSError:
			traceback.print_exc()
			return None

	def EndLive(self):
		# campy-live ends once the feed has; else its stop file, then it is ended. How it ended is said here unless Watch,
		# which looks only while campy-acquire runs, saw it end and said so (LiveDied). Before December 2026 nothing said
		# it for a campy-live that ended well after campy-acquire, nor for one that failed between Watch's last look and
		# this one (as the devices stop)
		self.restart_due = None
		live = self.parts.get("live")
		if live is None:
			return
		asked = self.hung is live # CheckHung wrote its stop file
		if live.Running():
			asked = self.WaitForLive(live) or asked
		elif not live.Check():
			return # its end was seen before, and said
		if live.code == 0:
			Say("campy-live finished: {}.".format("its stop file asked it to" if asked else "the feed ended"))
		elif live.code is not None and self.refused: # told to stop before it had any feed, it ends with 1: no second problem
			Say("campy-live ended with exit code {}, with no recording to track: see {}.".format(live.code, live.log))
		elif live.code is not None:
			self.Problem("campy-live ended with exit code {}: see {}.".format(live.code, live.log))

	def WaitForLive(self, live):
		# EndLive's wait for a campy-live that still runs: whether its stop file was needed
		Say("Waiting for campy-live to finish (it ends once the feed has)...")
		deadline = time.monotonic() + (LIVE_END_S if self.Recorded(live, "] Live feed: ") else 0)
		asked = False
		while not live.Check():
			for part in self.parts.values():
				part.tail.Read()
			now = time.monotonic()
			if not asked and now >= deadline:
				stopfile.Write(self.liveStop)
				asked, deadline = True, now + LIVE_STOP_S
				Say("campy-live asked to stop (its stop file).")
			elif asked and now >= deadline:
				self.Problem("campy-live did not stop within {:g} s of its stop file: ended.".format(LIVE_STOP_S))
				live.End()
				break
			time.sleep(0.2)
		return asked

	def EndWatch(self):
		# campy-watch ends once the feed has (or, before any recording, at once); else its stop file, then it is ended.
		# Once campy-acquire has ended, WATCH_END_S: a campy-watch watching the feed sees it end within a second, and
		# one that never found it (a recording stopped as it started, before campy-watch looked) never will, as it
		# doesn't take a feed that has ended; it waited for campy-session to end, which waited LIVE_END_S (60 s) for it.
		# One that failed after Watch's last look, or as it ended, is said to have failed here, as Watch says it during the
		# recording (until 29 December 2026 nothing said it)
		watch = self.parts.get("watch")
		if watch is None:
			return
		if watch.Running():
			deadline = time.monotonic() + (WATCH_END_S if self.Recorded(watch, "campy-watch: watching ") else 0)
			asked = False
			while not watch.Check():
				watch.tail.Read()
				now = time.monotonic()
				if not asked and now >= deadline:
					stopfile.Write(self.watchStop)
					asked, deadline = True, now + LIVE_STOP_S
				elif asked and now >= deadline:
					self.Problem("campy-watch did not stop within {:g} s of its stop file: ended.".format(LIVE_STOP_S))
					watch.End()
					return
				time.sleep(0.2)
		elif not watch.Check():
			return # its end was seen before (Watch), and said
		if self.parts.get("acquire") is not None and watch.code not in (0, None):
			text = "campy-watch stopped as the recording ended ({}): see {}. Its last alerts about the live tracking may " \
				"not have been sent.".format(ExitCodeText(watch.code), watch.log)
			self.Problem(text)
			Alert("session/campy-watch", text, "warning")

	def Press(self, sig, frame):
		# Ctrl-C reached campy-acquire and its cameras too (this console); the stop file says it again, for a
		# campy-acquire that a Ctrl-C did not reach. A press within a second of the last is the same press.
		now = time.monotonic()
		if self.last_press is not None and now - self.last_press < 1.0:
			return
		self.last_press = now
		self.presses += 1
		acquire = self.parts.get("acquire")
		if acquire is None and not (not self.config.video and self.state == "recording"):
			Say("Ctrl-C: stopping before the recording starts.")
			return
		if self.state == "post":
			Say("Ctrl-C: the steps after the recording stop after this one (campy-session post <folder> runs the rest).")
			return
		level = min(self.presses, 2)
		if self.devices is not None and (level == 1 or not self.config.video):
			# The Pico first (its session stopped now), then campy: in the main thread, from Watch
			self.devices.Ask("stop", "now")
			Say("Ctrl-C: stopping the Pico, then campy-acquire.")
			return
		self.RequestStop(level)
		Say("Ctrl-C: campy-acquire stops its cameras{}.".format(" now, without closing the ones that hang" if level == 2
			else ", each closing its video: please wait"))

	def RequestStop(self, level=1):
		"""
		campy-acquire's stop file: 1 stops the recording as Ctrl-C does, 2
		is the second Ctrl-C (a camera that hangs as it closes). For Ctrl-C
		here, and the panel's Stop. True when it was written.
		"""
		acquire = self.parts.get("acquire")
		if not self.config.video:
			# No campy-acquire: NoVideo's loop ends on it, once the Pico has stopped
			if level <= self.stop_written:
				return False
			self.stop_written = level
			return True
		if acquire is None or not acquire.Running() or level <= self.stop_written:
			return False
		try:
			stopfile.Write(self.stopFile, now=level == 2)
		except OSError as e:
			Say("Could not write campy-acquire's stop file: {}".format(e))
			return False
		self.stop_written = level
		return True

	def StopStarting(self, level=1):
		"""
		The panel's Stop while campy-session starts, before campy-acquire
		runs: as SpikeGLX's run and RECORDER start (Devices.Before), campy-live
		loads its models (up to live.ready_timeout_s, 120 s), campy-box sets
		its board up (box.ready_timeout_s, 30 s), or the view opens. Taken as
		Ctrl-C is (Press): the start's waits end, and StoppedBeforeRecording
		ends what started, with nothing recorded. True when it was taken.
		False once campy-acquire has started (RequestStop's, then), and with
		video off (NoVideo's loop takes the page's Stop: Devices.Watch).
		Before December 2026 the page's Stop found no campy-acquire to stop
		here ("campy-acquire isn't running."), or, with a Pico, SpikeGLX or
		RECORDER, waited for campy-acquire: either way the recording started.
		"""
		if not self.config.video:
			return False
		with self.stop_lock:
			if self.parts.get("acquire") is not None:
				return False
			self.stop_asked = max(self.stop_asked, level)
			return True

	def StopAsked(self):
		# A stop before campy-acquire started: Ctrl-C here (Press), or the page's Stop (StopStarting)
		return bool(self.presses or self.stop_asked)

	# ---------------------------------------------------------- status

	def PostStatus(self):
		# The steps after the recording: while they run, as post.Run writes them (logs/post.json: the running step, its
		# latest line and progress), so the panel follows them; after, their results
		if self.state == "post" and self.folder:
			from campy import post
			state = post.Load(self.folder)
			steps = state.get("steps") or {}
			self.post_plan = state.get("plan") or self.post_plan
			return {step: {k: v for k, v in entry.items() if k in ("state", "message", "fraction", "time", "seconds", "level")}
				for step, entry in steps.items()}
		return {step: dict({"state": state, "message": message}, **({"level": self.post_levels[step]} if step in self.post_levels else
			{})) for step, (state, message) in self.post_results.items()}

	def Calibration(self):
		# Whether this is a calibration recording (newfiles.CalibrationRecording): its videos are calibration videos
		return bool(self.config.video) and newfiles.CalibrationNames(self.config.Value("videoFilename", ""))

	def StatusDict(self):
		acquire = self.parts.get("acquire")
		started = acquire.started if acquire is not None else None
		ended = acquire.ended if acquire is not None else None
		try:
			planned = float(self.config.Value("recTimeInSec", 0))
		except (TypeError, ValueError):
			planned = None
		if not self.config.video:
			# Video off: from the recording's start (SpikeGLX running, the Pico waiting) to the Pico's end
			started, ended = self.recording_span
			plan = self.devices.plan if self.devices is not None else None
			planned = (plan or {}).get("ends_s")
		return {"schema": SCHEMA, "launcher": VERSION, "updated_at": Stamp(time.time()), "state": self.state,
			"folder": self.folder, "config": self.config.path, "pid": os.getpid(),
			# A calibration recording (videoFilename with "calibration" in it): the panel says so beside its folder
			"calibrationRecording": self.Calibration(),
			"manifests": ["session.json", "campy-live-session.json"],
			"parts": {name: part.Status() for name, part in self.parts.items() if not name.startswith("live")},
			"live": [part.Status() for part in self.live_parts],
			"live_restarts": len(self.live_parts) - 1 if self.live_parts else 0,
			"live_models": {"centroid": self.config.live["centroid"], "instance": self.config.live["instance"],
				"picked": bool({"centroid", "instance"} & set(self.config.picked)), "animals": self.config.live["animals"]}
				if self.config.live is not None else None,
			"problems": [{"time": t, "text": text} for t, text in self.problems],
			"post": self.PostStatus(),
			"post_plan": self.post_plan,
			"devices": self.devices.Status() if self.devices is not None else None,
			"video": self.config.video,
			"no_video_end": self.no_video_end,
			"box": self.BoxStatus(),
			"recording": {"started": Stamp(started), "elapsed_s": round((ended or time.time()) - started, 1) if started else
				None, "planned_s": planned, "stop_asked": self.stop_written or self.stop_asked}}

	def Status(self):
		self.status_at = time.monotonic()
		if self.folder is None:
			return
		status = self.StatusDict()
		for path in (os.path.join(self.folder, "launcher.json"), os.path.join(CampyFolder(), "status", "launcher.json")):
			try:
				os.makedirs(os.path.dirname(path), exist_ok=True)
				WriteJson(path, status)
			except OSError:
				pass


# ------------------------------------------------------------------ the command

def RunMain(argv):
	p = argparse.ArgumentParser(prog="campy-session run", description="Record with live tracking from one config: "
		"campy-live, campy-live-view and campy-acquire, started and ended together (python -m pydoc campy.session).",
		epilog="Any other --key value is campy-acquire's, for this run (as campy-acquire <config> --key value).")
	p.add_argument("config", help="the config: campy-acquire's keys, and optional live: and view: sections")
	args, rest = p.parse_known_args(argv)
	try:
		config = Config(args.config, rest)
		if config.pico is not None:
			raise SessionError("This config drives a Pico (pico:): record it from the panel, campy-session panel {}, "
				"which asks before starting and stopping the Pico.".format(args.config))
		devices = None
		if config.avisoft is not None:
			# RECORDER's audio (campy/avisoft.py), started and stopped with the cameras as from the panel
			from campy import devices as devicesmod
			devices = devicesmod.Devices(config)
		session = Session(config, devices=devices)
		return session.Run()
	except SessionError as e:
		print("campy-session: {}".format(e), file=sys.stderr)
		return 1


def Main(argv=None):
	argv = sys.argv[1:] if argv is None else list(argv)
	from campy import post
	from campy import copyrigcheck, manifest, panel, shortcut
	commands = {"run": RunMain, "register-live": Register, "post": post.Main, "panel": panel.Main,
		"shortcut": shortcut.Main, "note": manifest.NoteMain, "copycheck": copyrigcheck.Main}
	if not argv or argv[0] not in commands:
		print("usage: campy-session run <config>.yaml [--key value ...]\n"
			"       campy-session post <recording folder> [--only remux,export] [--force]\n"
			"       campy-session note <recording folder> \"text\"   (a dated note in its session.json)\n"
			"       campy-session panel <config>.yaml|<folder of configs> [--port 8765] [--no-browser]\n"
			"       campy-session shortcut <config>.yaml|<folder of configs> [--name ...]   (a desktop shortcut that "
			"opens the panel)\n"
			"       campy-session copycheck --to <server folder> [--here <folder on the data disk>]   (the copy step "
			"checked on this rig, on fake sessions of its own)\n"
			"       campy-session register-live   (once, in campy-live's environment)", file=sys.stderr)
		sys.exit(2)
	sys.exit(commands[argv[0]](argv[1:]))


if __name__ == "__main__":
	from campy import updater
	if updater.Elsewhere(): # started in a campy folder that isn't the version in use: an icon, say
		sys.exit(updater.Instead("campy.session", sys.argv[1:]))
	# As campy.session, not __main__: campy/devices.py imports campy.session, and a second copy of this module would have
	# a SessionError of its own, which Steps' except clauses don't catch (a device's refusal then crashed with a traceback)
	from campy import session as _session
	_session.Main()
