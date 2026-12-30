"""
campy-acquire's settings: the config file, the command line and their checks.
Every setting is described once, in configschema.py: its default, the values
it takes and its help.
"""

import os, sys, copy, math, yaml, time, logging
from argparse import ArgumentParser, ArgumentDefaultsHelpFormatter, ArgumentTypeError
from campy import configschema
from campy.cameras import unicam
from campy.utils.utils import Say


def DefaultParams():
	"""
	Default parameters for campy config.
	Omitted parameters will revert to these default values.
	"""
	return configschema.Defaults()


def FillCameraLists(params):
	# Name and select cameras the config does not list. Runs after command-line
	# overrides, so --numCams changes how many cameras get a name.
	if "cameraNames" not in params.keys():
		params["cameraNames"] = ["Camera%s" % n for n in range(params["numCams"])]
	if "cameraSelection" not in params.keys():
		params["cameraSelection"] = [n for n in range(params["numCams"])]
	return params


class ConfigError(ValueError):
	"""Everything wrong with a config, found before any camera opens: one line each."""
	def __init__(self, problems):
		self.problems = list(problems)
		if len(self.problems) == 1:
			text = self.problems[0]
		else:
			text = "The config has {} problems:\n".format(len(self.problems)) + \
				"\n".join("  " + p for p in self.problems)
		super().__init__(text)


def ConfigureParams(resolved=False):
	"""
	campy-acquire's settings, from its command line: the config (and the files
	it extends), then the options. resolved=True also returns the Resolved, for
	what each value is and where it came from (a recording's manifest).
	"""
	parser = ArgumentParser(description="Campy CLI",
						formatter_class=ArgumentDefaultsHelpFormatter,)
	clargs = ParseClargs(parser)
	result = ResolveClargs(clargs)
	for note in result.notes:
		Say(note)
	params = result.params

	# Optionally, user can manually set path to find ffmpeg binary.
	if params["ffmpegPath"] != "None":
		os.environ["IMAGEIO_FFMPEG_EXE"] = params["ffmpegPath"]

	return (params, result) if resolved else params


def Resolve(config, argv=()):
	"""
	The settings campy-acquire config argv... would record with, and where each
	came from, without opening anything: a Resolved, or a ConfigError listing
	every problem. argv is campy-acquire's options, e.g. ["--frameRate", "60"].
	"""
	clargs = ParseClargs(ArgumentParser(prog="campy-acquire"), [config] + list(argv))
	return ResolveClargs(clargs)


def ResolveParams(clargs):
	# Resolve's params, for parsed options, with its notes said
	result = ResolveClargs(clargs)
	for note in result.notes:
		Say(note)
	return result.params


def ProfileFolder():
	# Where this computer's rig profiles are: extends: <name> is <folder>/<name>.yaml
	return os.path.expanduser(os.environ.get("CAMPY_CONFIG_DIR") or os.path.join("~", ".campy", "configs"))


def Shown(path):
	# A path as campy's messages show it, with ~ for the home folder
	home = os.path.expanduser("~")
	if os.path.isabs(path) and path.startswith(home + os.sep):
		return "~" + path[len(home):]
	return path


class Source:
	"""Where one setting's value came from: campy's default, a line of a config file, or the command line."""
	DEFAULT, FILE, COMMAND_LINE = "default", "file", "command line"

	def __init__(self, kind, path=None, line=None, note=None):
		self.kind, self.path, self.line, self.note = kind, path, line, note

	def Where(self):
		if self.kind != Source.FILE:
			return self.kind
		return "{}:{}".format(Shown(self.path), self.line) if self.line else Shown(self.path)

	def __str__(self):
		return self.Where() + (" ({})".format(self.note) if self.note else "")

	def Structured(self):
		# For programs: {"kind", "file" (absolute, or None), "line", "note"}
		return {"kind": self.kind, "file": os.path.abspath(self.path) if self.path else None,
			"line": self.line, "note": self.note}


class Resolved:
	"""
	A config as campy-acquire records with it:
	  params: every setting (what ConfigureParams returns)
	  sources: {key: Source}, where each value came from
	  chain: the config files, the one given first, then each file it extends
	  notes: what campy says about it as it starts (renamed keys, shortened lists)
	  sections: the sections other programs read ({"live": {...}, ...}), and
	  section_sources: {"live": {key: Source}}
	"""
	def __init__(self, params, sources, chain, notes, sections=None, section_sources=None):
		self.params, self.sources, self.chain, self.notes = params, sources, chain, notes
		self.sections, self.section_sources = sections or {}, section_sources or {}

	def Effective(self):
		# {key: {"value": ..., "source": {"kind", "file", "line", "note"}}}, ready for JSON. A
		# section's keys are "<section>.<key>" (live.models).
		effective = {key: {"value": copy.deepcopy(value), "source": self.sources[key].Structured()}
			for key, value in self.params.items()}
		for name, values in self.sections.items():
			for key, value in values.items():
				effective["{}.{}".format(name, key)] = {"value": copy.deepcopy(value),
					"source": self.section_sources[name][key].Structured()}
		return effective

	def Cameras(self):
		# Each camera's settings, as its process gets them
		return [CameraParams(self.params, n) for n in range(self.params["numCams"])]

	def ToYaml(self):
		# One config with every setting and no extends:, each line saying where
		# its value came from. campy-acquire records with it as with the original.
		made = " -> ".join(Shown(path) for path in self.chain)
		if any(source.kind == Source.COMMAND_LINE for source in self.sources.values()):
			made += ", and the command line"
		lines = ["# Every campy setting, as campy-acquire records with it.",
			"# From: {}. Each comment says where the value came from.".format(made), ""]
		for key, value in self.params.items():
			# The value as YAML on one line: a one-item flow list, without its brackets
			text = yaml.safe_dump([value], default_flow_style=True, width=float("inf")).strip()[1:-1]
			lines.append("{}: {}  # {}".format(key, text, self.sources[key]))
		for name, values in self.sections.items():
			lines.append("{}:".format(name))
			for key, value in values.items():
				text = yaml.safe_dump([value], default_flow_style=True, width=float("inf")).strip()[1:-1]
				lines.append("  {}: {}  # {}".format(key, text, self.section_sources[name][key]))
		return "\n".join(lines) + "\n"


def ParentPath(name, child):
	# The file extends: name means, in the config child. A bare name is a rig
	# profile; anything with a folder or an extension is a path from child's folder.
	if os.path.basename(name) == name and "\\" not in name and not os.path.splitext(name)[1] \
			and not name.startswith("~"):
		return os.path.join(ProfileFolder(), name + ".yaml")
	path = os.path.expanduser(name)
	return path if os.path.isabs(path) else os.path.join(os.path.dirname(os.path.abspath(child)), path)


MAX_EXTENDS = 20


def ReadChain(config_path):
	"""
	The config and the files it extends, the one given first: [(path, values,
	lines)], without their extends:. A missing file, an extends: that loops
	and an extends: that is not one name are refused.
	"""
	chain, seen, path = [], [], config_path
	while True:
		real = os.path.realpath(path)
		if real in seen:
			raise ConfigError(["extends: loops: {}".format(" -> ".join(
				[Shown(p) for p, _, _ in chain] + [Shown(path)]))])
		seen.append(real)
		values, lines = ReadConfig(path)
		parent = values.pop("extends", None)
		line = lines.pop("extends", None)
		chain.append((path, values, lines))
		if parent is None:
			return chain
		where = "{}:{}".format(Shown(path), line)
		if not isinstance(parent, str) or not parent.strip():
			raise ConfigError(["{}: extends: names one config file or rig profile, not {!r}".format(where, parent)])
		next_path = ParentPath(parent.strip(), path)
		if not os.path.isfile(next_path):
			hint = " (the rig profile folder; CAMPY_CONFIG_DIR sets another, and campy-config where lists " \
				"its profiles)" if os.path.dirname(next_path) == ProfileFolder() else ""
			raise ConfigError(["{}: extends: {}, but there is no {}{}".format(where, parent, Shown(next_path), hint)])
		if len(chain) >= MAX_EXTENDS:
			raise ConfigError(["{}: more than {} files extend each other".format(where, MAX_EXTENDS)])
		path = next_path


def MergeChain(chain, notes, problems, sections=None, section_sources=None):
	# The chain's values, the root profile first and each file over the one it
	# extends, key by key (a list is replaced whole), with the Source of each.
	# Each file's values are checked, and its renamed keys read as the new ones.
	# Sections (live:, post: ...) go into sections instead, combined one level
	# deep: a file's live: models replaces the profile's, its other keys stay.
	# A file's live: null drops the live: of the files it extends.
	params, sources = {}, {}
	sections = {} if sections is None else sections
	section_sources = {} if section_sources is None else section_sources
	for path, values, lines in reversed(chain):
		def where(key, path=path, lines=lines):
			return "{}:{}".format(Shown(path), lines[key]) if key in lines else Shown(path)
		values, more = CheckValues(values, where)
		problems += more
		for name in [k for k in values if configschema.BY_NAME[k].kind is configschema.SECTION]:
			section = values.pop(name)
			if section is None:
				sections.pop(name, None)
				section_sources.pop(name, None)
				continue
			for key, value in section.items():
				sections.setdefault(name, {})[key] = value
				section_sources.setdefault(name, {})[key] = Source(Source.FILE, path, lines.get(name))
		layer = {key: Source(Source.FILE, path, lines.get(key)) for key in values}
		values, renamed = Rename(values, Shown(path), notes, problems)
		for old, (new, value) in renamed.items():
			layer.pop(old, None)
			layer[new] = Source(Source.FILE, path, lines.get(old), "written as {}: {}".format(old, value))
		params.update(values)
		sources.update(layer)
	return params, sources


def Rename(values, where, notes, problems):
	# values with each renamed key (RENAMED) read as the key that replaced it,
	# and {old key: (new key, the old value)}
	renamed = {}
	for old, (new, read) in RENAMED.items():
		if old in values:
			value = values[old]
			try:
				values = read(values, where, notes)
				renamed[old] = (new, value)
			except ValueError as e:
				problems.append(str(e))
				values.pop(old, None)
	return values, renamed


def ResolveClargs(clargs):
	# Resolve, for parsed options
	notes, problems = [], []
	chain = ReadChain(clargs.config)
	sections, section_sources = {}, {}
	params, sources = MergeChain(chain, notes, problems, sections, section_sources)
	# Options are read by argparse (ConfigValue); here they get the same range
	# and word checks as the config's own values
	overrides = {key: value for key, value in clargs.__dict__.items() if value is not None and key != "config"}
	overrides, more = CheckValues(overrides, lambda key: "--" + key)
	problems += more
	overrides, renamed = Rename(overrides, "The command line", notes, problems)
	if problems:
		raise ConfigError(problems)
	for key in overrides:
		sources[key] = Source(Source.COMMAND_LINE)
	for old, (new, value) in renamed.items():
		sources[new] = Source(Source.COMMAND_LINE, note="written as {}: {}".format(old, value))
	params.update(overrides)
	for key, value in DefaultParams().items():
		if key not in params:
			params[key] = value
			sources[key] = Source(Source.DEFAULT)
	for key in ("cameraNames", "cameraSelection"):
		if key not in params:
			sources[key] = Source(Source.DEFAULT, note="one per camera, from numCams")
	params = FillCameraLists(params)
	problems += EveryCamera(params, sources)

	for check in (lambda p: ValidateCameraLists(p, sources, notes), lambda p: ValidateSerials(p, sources),
			ValidateColorRange, ValidateGamma, ValidateExperiment, ValidateSync,
			lambda p: ValidateTriggerBoard(p, sources, chain, sections, section_sources)):
		try:
			check(params)
		except ValueError as e:
			problems.append(str(e))
	# These look at each camera's values, which needs lists that fit numCams
	checks = [ValidateQuality] + ([TriggerFrameRate] if DrivesTrigger(params) else [])
	for check in checks if not problems else []:
		try:
			check(params) # TriggerFrameRate fails here, with the reason, if the rates disagree
		except ValueError as e:
			problems.append(str(e))
	if problems:
		raise ConfigError(problems)
	global _last
	_last = Resolved(params, sources, [os.path.abspath(path) for path, _, _ in chain], notes, sections, section_sources)
	_last.config = clargs.config # as given
	return _last


def ConfigureCamParams(systems, params, n_cam):
	# Insert camera-specific metadata from parameters into cam_params dictionary
	cam_params = params
	cam_params["n_cam"] = n_cam
	cam_params["baseFolder"] = os.getcwd()

	cam_params = OptParams(cam_params)
	cam_params["cameraName"] = cam_params["cameraNames"] # this camera's, as CameraParams has it
	cam_make = cam_params["cameraMake"]
	cam_idx = cam_params["cameraSelection"]

	cam_params["device"] = systems[cam_make]["deviceList"][cam_idx]
	cam_params["system"] = systems[cam_make]["system"] # to find the camera again after a replug (cameraReconnect)
	cam_params = unicam.LoadDevice(systems, params, cam_params)

	cam_params["cameraSerialNo"] = systems[cam_make]["serials"][cam_idx]

	return cam_params


# Lists that are not one value per camera
NON_CAMERA_LISTS = ("digitalPins", "ratcamPorts", "animalIds", "syncGapMs")
# Lists that need a value for every camera: one name or index cannot be shared
EVERY_CAMERA_LISTS = ("cameraNames", "cameraSelection", "cameraSerials")


def OptParams(cam_params):
	# A single value applies to every camera. A list holds one value per camera,
	# in camera order; a one-item list applies to every camera, and a list longer
	# than numCams uses its first numCams items, so a config written for more
	# cameras also runs with fewer (ValidateCameraLists checks this at startup).
	for key in cam_params:
		if type(cam_params[key]) is list and key not in NON_CAMERA_LISTS:
			values = cam_params[key]
			if len(values) == 1 and key not in EVERY_CAMERA_LISTS:
				cam_params[key] = values[0]
			else:
				cam_params[key] = values[cam_params["n_cam"]]
	return cam_params


def SetWhere(key, sources):
	# " (key is from c.yaml:2, numCams from rig.yaml:1)", for a message about key and numCams
	if not sources or key not in sources or "numCams" not in sources:
		return ""
	return " ({} is from {}, numCams from {})".format(key, sources[key].Where(), sources["numCams"].Where())


def EveryCamera(params, sources=None):
	# cameraNames and cameraSelection as lists, for every reader: one value
	# alone is a list of one for one camera, and refused for more, since two
	# cameras can't share a name or a device. The problems, as messages.
	# (A name alone used to be read letter by letter: cameraNames: Top
	# recorded into T/, and cameraSelection: 1 opened device 1 for each camera.)
	num_cams, problems = params["numCams"], []
	for key in EVERY_CAMERA_LISTS:
		if key not in params or params[key] in (None, "None") or isinstance(params[key], list):
			continue
		if num_cams == 1:
			params[key] = [params[key]]
			continue
		example = ["Camera{}".format(n) if key == "cameraNames" else str(n) for n in range(num_cams)]
		if num_cams > 4:
			example = example[:2] + ["..."] + example[-1:]
		problems.append("{}: {!r} is one value for {} cameras. It takes one per camera, e.g. {}: [{}].{}".format(
			key, params[key], num_cams, key, ", ".join(example), SetWhere(key, sources)))
	return problems


def ValidateCameraLists(params, sources=None, notes=None):
	# Per-camera lists must cover every camera, so changing numCams fails here
	# with the key's name rather than in a camera process. With sources, the
	# messages say where a list and numCams were set; notes collects what
	# would otherwise be said.
	num_cams = params["numCams"]
	longer = []
	for key, value in params.items():
		if type(value) is not list or key in NON_CAMERA_LISTS:
			continue
		if key in EVERY_CAMERA_LISTS and len(value) < num_cams:
			raise ValueError("{} has {} values for {} cameras. It needs one per camera.{}"\
				.format(key, len(value), num_cams, SetWhere(key, sources)))
		if 1 < len(value) < num_cams:
			raise ValueError("{} has {} values for {} cameras. Give one value per camera, "
				"or a single value for all of them.{}".format(key, len(value), num_cams, SetWhere(key, sources)))
		if len(value) > num_cams:
			longer.append(key)
	if longer:
		note = "{} list{} more values than numCams: using the first {}.".format(
			", ".join(longer), "s" if len(longer) == 1 else "", num_cams)
		if sources and "numCams" in sources:
			# A list from the file a config extends, and numCams from the config
			# itself: say so, since the rig's list was written for its own cameras
			numcams_file = sources["numCams"].path
			elsewhere = sorted(set(Shown(sources[key].path) for key in longer
				if key in sources and sources[key].kind == Source.FILE and sources[key].path != numcams_file))
			if elsewhere:
				note += " {} from {}, numCams {} from {}: campy-config show --cameras lists each camera's " \
					"values.".format("The list is" if len(longer) == 1 else "The lists are", ", ".join(elsewhere),
					num_cams, sources["numCams"].Where())
		if notes is None:
			Say(note)
		else:
			notes.append(note)


def ValidateSerials(params, sources=None):
	# cameraSerials picks each camera by its serial number (unicam.SelectBySerial, once the cameras are found): no
	# serial twice, and not with a cameraSelection the config gives too, since only one of them can pick the cameras.
	# A cameraSelection of 0, 1, 2, ... is the default's, which campy-session (its campy-acquire.yaml) and campy-config
	# write into the configs they save: that one picks nothing, as cameraSerials replaces it.
	serials = params.get("cameraSerials")
	if serials in (None, "None"):
		return
	given = [str(s).strip() for s in serials[:params["numCams"]]]
	twice = sorted(set(s for s in given if given.count(s) > 1))
	if twice:
		raise ValueError("cameraSerials lists {} twice: each camera has a serial of its own.{}".format(
			" and ".join(twice), SetWhere("cameraSerials", sources)))
	selection = params.get("cameraSelection")
	default = isinstance(selection, list) and [s for s in selection[:params["numCams"]]] == list(range(params["numCams"]))
	if sources is not None and "cameraSelection" in sources and sources["cameraSelection"].kind != Source.DEFAULT and \
			not default:
		raise ValueError("cameraSerials and cameraSelection both pick the cameras: give one of them (cameraSerials "
			"is from {}, cameraSelection from {}).".format(sources["cameraSerials"].Where() if "cameraSerials" in
			sources else "the config", sources["cameraSelection"].Where()))


def ValidateColorRange(params):
	# One value, or one per camera
	values = params["colorRange"] if isinstance(params["colorRange"], list) else [params["colorRange"]]
	for value in values:
		if str(value).lower() not in ("limited", "full"):
			raise ValueError('colorRange is "limited" or "full", not "{}".'.format(value))


# cameraGamma's word for the camera's gamma turned off (GammaEnable False)
GAMMA_OFF = "Off"


def GammaSetting(value):
	# One camera's cameraGamma as campy uses it: a number above 0, or "Off".
	# YAML reads off, Off and no as False, which means "Off" here too.
	if value is False or (isinstance(value, str) and value.strip().lower() == "off"):
		return GAMMA_OFF
	if not isinstance(value, bool):
		try:
			number = float(value)
		except (TypeError, ValueError):
			number = None
		if number is not None and 0 < number < float("inf"):
			return value if isinstance(value, (int, float)) else number
	raise ValueError('cameraGamma is a number above 0 (e.g. 0.6) or "Off", not {!r}.'.format(value))


def ValidateGamma(params):
	# One value, or one per camera
	value = params["cameraGamma"]
	params["cameraGamma"] = [GammaSetting(v) for v in value] if isinstance(value, list) else GammaSetting(value)


def GammaFromDisableGamma(values, where, notes=None):
	# disableGamma, the key cameraGamma replaced, read as cameraGamma: True is
	# "Off" (linear, as it was), False the default. A config with both is
	# refused, since they can disagree.
	if "disableGamma" not in values:
		return values
	old = values.pop("disableGamma")
	if "cameraGamma" in values:
		raise ValueError("{} gives both cameraGamma and disableGamma. cameraGamma replaced disableGamma: "
			"remove disableGamma.".format(where))
	default = DefaultParams()["cameraGamma"]
	new = [GAMMA_OFF if v else default for v in old] if isinstance(old, list) else (GAMMA_OFF if old else default)
	values["cameraGamma"] = new
	note = "{} says disableGamma: {}, read as cameraGamma: {}. cameraGamma replaced disableGamma; write it " \
		"instead.".format(where, old, new)
	if notes is None:
		Say(note)
	else:
		notes.append(note)
	return values


def DrivesTrigger(params):
	# campy starts the trigger itself (startArduino), with its Arduino: triggerController "None" or "none" means
	# none, whatever its case, and the Pico and an operant box's board are never campy-acquire's (refused with
	# startArduino True: ValidateTriggerBoard)
	return bool(params.get("startArduino")) and str(params.get("triggerController", "arduino")).lower() not in (
		"none", "pico", "box")


def TriggerFrameRate(params):
	# The rate the trigger controller pulses at: the frame rate of the cameras it
	# triggers (cameraTrigger set), or of every camera if none is set. With one
	# frame rate per camera (a RatCam free-runs at its own), those must agree.
	cams = [CameraParams(params, n) for n in range(params["numCams"])]
	triggered = [cam for cam in cams if str(cam["cameraTrigger"]) != "None"] or cams
	rates = sorted(set(float(cam["frameRate"]) for cam in triggered))
	if len(rates) > 1:
		raise ValueError("The trigger controller pulses at one rate, but the triggered cameras have "
			"frame rates {}. Give them one frameRate, or set cameraTrigger \"None\" on the cameras "
			"it does not trigger.".format(", ".join("{:g}".format(r) for r in rates)))
	return int(rates[0]) if rates[0].is_integer() else rates[0]


def BlinkSettings(params):
	# The test LED's (pin, Hz) for the trigger controller; (-1, 0) when there is none
	pin, hz = params.get("blinkPin", "None"), params.get("blinkHz", "None")
	if str(pin) == "None" or str(hz) == "None" or float(hz) <= 0:
		return -1, 0
	hz = float(hz)
	return int(pin), (int(hz) if hz.is_integer() else hz)


def SyncSettings(params, seed=None):
	"""
	The trigger's sync output for this recording, as trigger.ino takes it and
	sync.json keeps it (campy/syncmatch.py reads it); None when syncPin is
	None. seed: the one to use when syncSeed is None (default: a new random one).
	"""
	pin = params.get("syncPin", "None")
	if str(pin) == "None":
		return None
	gaps = params.get("syncGapMs", [200, 1000])
	gaps = list(gaps) if isinstance(gaps, (list, tuple)) else [gaps]
	if len(gaps) != 2 or int(gaps[0]) > int(gaps[1]):
		raise ValueError("syncGapMs: give the shortest and longest gap, e.g. [200, 1000], not {}".format(gaps))
	width_us = int(round(float(params.get("syncPulseMs", 10)) * 1000))
	if width_us + 3000 > int(gaps[0]) * 1000:
		raise ValueError("syncPulseMs {:g} leaves too little of the shortest gap ({} ms): the pulse must end at least "
			"3 ms before the next one".format(width_us / 1000, gaps[0]))
	if str(params.get("syncSeed", "None")) != "None":
		seed = int(params["syncSeed"])
	elif seed is None:
		import secrets
		seed = secrets.randbelow(2 ** 31)
	return dict(pin=int(pin), seed=int(seed), width_us=width_us, min_gap_ms=int(gaps[0]), max_gap_ms=int(gaps[1]))


def ValidateSync(params):
	# The sync output's pin is its own: not a camera's trigger pin, nor the test LED's
	if str(params.get("syncPin", "None")) == "None":
		return
	SyncSettings(params, seed=0)
	pin = int(params["syncPin"])
	pins = params.get("digitalPins", [])
	pins = list(pins) if isinstance(pins, (list, tuple)) else [pins]
	if pin in [int(p) for p in pins]:
		raise ValueError("syncPin {} is one of digitalPins {}, which trigger the cameras: give the sync output a pin "
			"of its own.".format(pin, pins))
	if str(params.get("blinkPin", "None")) != "None" and int(params["blinkPin"]) == pin:
		raise ValueError("syncPin {} is also blinkPin, the test LED's: give each its own pin.".format(pin))


def CameraParams(params, n_cam):
	# One camera's parameters, without opening its device: what OptParams gives
	# the camera's process. For checks that run before any camera starts.
	cam_params = copy.deepcopy(params)
	cam_params["n_cam"] = n_cam
	cam_params = OptParams(cam_params)
	cam_params["cameraName"] = cam_params["cameraNames"]
	return cam_params



def ValidateQuality(params):
	# quality is H.264's and H.265's quantizer or CRF, 0-51, and AV1's quantizer index, 0-255
	for n in range(params["numCams"]):
		cam = CameraParams(params, n)
		limit = 255 if str(cam["codec"]) == "av1" else 51
		if isinstance(cam["quality"], int) and cam["quality"] > limit:
			raise ValueError("quality is 0 to {} for codec {}, not {}{}.".format(limit, cam["codec"], cam["quality"],
				"" if params["numCams"] == 1 else " (camera {})".format(n)))


# Keys campy used to have: {old key: (the key that replaced it, a function)}.
# Each function takes one layer's values (a config file, or the command line),
# where they come from and a list for its note, and returns them with the old
# key read as the new one.
RENAMED = {"disableGamma": ("cameraGamma", GammaFromDisableGamma)}


def LoadConfig(config_path):
	try:
		with open(config_path, "rb") as f:
			config = yaml.safe_load(f)
	except Exception as e:
		logging.error('Caught this error at configurator.py LoadConfig: {}. Check your config path!'.format(e))
		raise
	return config


def NotReadable(path, error):
	# Why a config file can't be opened, in one line a new user can act on, instead of a traceback. The
	# commonest: a config named without its folder, by a terminal in another folder than the config's
	if os.path.isdir(path):
		# Windows opens a folder with a PermissionError, not IsADirectoryError
		return "{}: this is a folder. Give the config file in it, the one whose name ends in .yaml.".format(
			Shown(os.path.abspath(path)))
	if isinstance(error, FileNotFoundError):
		if os.path.isabs(path):
			return "{}: there is no such file. Check its name and folder.".format(Shown(path))
		return ("{}: there is no such file in {}, the folder campy was started in. Check the name, go to the "
			"config's folder (cd), or give its full path.").format(path, Shown(os.getcwd()))
	return "{}: campy can't open it ({}).".format(Shown(path), error.strerror or error)


def ReadConfig(config_path):
	"""
	A config file's values and the line each key is on. A key given twice is
	refused (YAML would keep the last one without a word), as is a file that is
	not a list of key: value lines.
	"""
	try:
		with open(config_path, "rb") as f:
			text = f.read()
	except OSError as e:
		raise ConfigError([NotReadable(config_path, e)])
	name = config_path
	try:
		values = yaml.safe_load(text)
		node = yaml.compose(text, Loader=yaml.SafeLoader)
	except yaml.YAMLError as e:
		mark = getattr(e, "problem_mark", None)
		where = "{}:{}".format(name, mark.line + 1) if mark is not None else name
		raise ConfigError(["{}: campy can't read this YAML ({})".format(where, getattr(e, "problem", e))])
	if values is None:
		return {}, {}
	if not isinstance(values, dict):
		raise ConfigError(["{}: a campy config is a list of key: value lines, not a {}".format(
			name, type(values).__name__)])
	lines, problems = {}, []
	for key_node, _ in node.value:
		key, line = key_node.value, key_node.start_mark.line + 1
		if key in lines:
			problems.append("{}:{}: {} is already set on line {}. Give each key once.".format(name, line, key, lines[key]))
		lines[key] = line
	if problems:
		raise ConfigError(problems)
	return values, lines


def Distance(a, b):
	# Edits (insert, delete, change a letter) that turn a into b
	row = list(range(len(b) + 1))
	for i, ca in enumerate(a, 1):
		prev, row[0] = row[0], i
		for j, cb in enumerate(b, 1):
			prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
	return row[-1]


def Suggest(word, names):
	# The name word was probably meant to be, or None: the same name in another
	# case, then the nearest within a few edits, then the only one containing it
	lower = str(word).lower()
	same = [n for n in names if n.lower() == lower]
	if same:
		return same[0]
	scored = sorted((Distance(lower, n.lower()), n) for n in names)
	if scored and scored[0][0] <= (3 if len(lower) > 12 else 2) and \
			(len(scored) == 1 or scored[1][0] > scored[0][0]):
		return scored[0][1]
	inside = [n for n in names if len(lower) >= 4 and lower in n.lower()]
	if len(inside) == 1:
		return inside[0]
	return None


def UnknownKey(key):
	suggestion = Suggest(key, configschema.BY_NAME)
	if suggestion:
		return 'unknown key "{}". Did you mean "{}"?'.format(key, suggestion)
	return 'unknown key "{}". docs/config-reference.md (or campy-config reference) lists every key.'.format(key)


def NullHint(takes_none):
	# Why an empty value is refused, and what to write: None only for a setting that takes it
	return " (YAML reads null, ~ and an empty value as no value: {})".format(
		"write None" if takes_none else "give a value, or leave it out")


def TakesNone(setting):
	# Whether the text "None" means something to setting: one of its words or
	# choices, or the default of a setting that takes any text (cameraTrigger)
	return "None" in setting.words or "None" in (setting.choices or ()) or \
		(setting.kind in (str, configschema.TEXT) and not setting.choices and setting.default == "None")


def ItemError(item, kind, words=(), lists=True, takes_none=None):
	# What is wrong with one value of a kind (configschema), or None. Floats
	# take whole numbers too. Returns the value as campy uses it: PyYAML reads
	# 1e3 as text, which is a number here. takes_none: whether an empty
	# value's message says to write None (default: when it is one of words).
	if isinstance(item, str) and item in words:
		return item, None
	if kind is float and isinstance(item, str):
		try:
			return float(item), None
		except ValueError:
			pass
	if isinstance(item, bool):
		fits = kind is bool
	else:
		fits = kind is not bool and isinstance(item, (int, float) if kind is float else kind)
	if fits:
		return item, None
	expected = " or ".join([KIND_NAMES[kind]] + ['"{}"'.format(w) for w in words])
	if lists:
		expected += ", or a list of them"
	if item is None:
		hint = NullHint("None" in words if takes_none is None else takes_none)
	elif isinstance(item, bool):
		hint = " (YAML reads yes, no, on, off, true and false as True or False: quote text, e.g. \"'off'\")"
	else:
		hint = ""
	return item, "{!r} is not {}{}".format(item, expected, hint)


def SettingError(setting, item):
	# One value of a setting: (the value as campy uses it, what is wrong or None)
	if setting.kind is configschema.GAMMA:
		try:
			return GammaSetting(item), None
		except ValueError as e:
			return item, str(e)
	if setting.kind is configschema.ID:
		if setting.default == "None" and (item is None or item == "None"):
			return "None", None # none given (cameraSerials), as campy writes it into the configs it saves
		if isinstance(item, bool) or not isinstance(item, (str, int, float)):
			return item, "{!r} is not an ID (text or a number)".format(item)
		return str(item), None
	if setting.kind is configschema.MAPPING:
		if not isinstance(item, dict):
			return item, "{!r} is not a mapping, e.g. {{cage: B3, condition: saline}}".format(item)
		return item, None
	if setting.kind is configschema.TEXT:
		if setting.name == "preflight" and item is False:
			return item, None # preflight: off, unquoted: YAML's False, which preflight reads as off
		if not isinstance(item, str):
			return item, "{!r} is not text{}".format(item, NullHint(TakesNone(setting)) if item is None else "")
	else:
		item, error = ItemError(item, setting.kind, setting.words, setting.per_camera != configschema.ONE,
			TakesNone(setting))
		if error:
			return item, error
		if isinstance(item, float) and not math.isfinite(item):
			# .inf and .nan (or "inf", "1e999") passed every range check: NaN compares False to every limit
			return item, "{!r} is not a finite number (it takes {})".format(item, setting.Takes())
	if isinstance(item, str) and item in setting.words:
		return item, None
	if setting.choices:
		folded = item.lower() if setting.fold_case else item
		if folded not in setting.choices:
			near = Suggest(item, setting.choices)
			return item, "{!r} is not {}{}".format(item, setting.Takes(),
				'. Did you mean "{}"?'.format(near) if near else "")
	if isinstance(item, (int, float)) and not isinstance(item, bool):
		if (setting.above is not None and not item > setting.above) or \
				(setting.low is not None and item < setting.low) or \
				(setting.high is not None and item > setting.high):
			return item, "{!r} is not {}".format(item, setting.Takes())
	return item, None


def CheckValues(values, where):
	"""
	One layer's values (a config file, or the command line) as campy uses them,
	and what is wrong with each: unknown keys (with the key that was probably
	meant), values of the wrong kind, out of range or not one of the words a
	setting takes, and a list where the rig takes one value. where(key) says
	where the key was set, for the messages.
	"""
	checked, problems = {}, []
	for key, value in values.items():
		setting = configschema.BY_NAME.get(key)
		if setting is None:
			problems.append("{}: {}".format(where(key), UnknownKey(key)))
			continue
		if setting.kind is configschema.SECTION:
			if key == "view" and isinstance(value, bool):
				value = {"show": value} # view: true or false, campy-session's shorthand for view: {show: ...}
			if value is None:
				checked[key] = None # live: null (or live: alone) drops the live: of the files it extends
			elif not isinstance(value, dict):
				problems.append("{}: {} is a section of key: value lines (indented under it), or null to drop the "
					"one a file it extends gives, not {!r}".format(where(key), key, value))
			else:
				checked[key] = value
			continue
		if isinstance(value, list):
			if setting.per_camera == configschema.ONE:
				problems.append("{}: {} takes one value for the whole rig, not a list ({!r})".format(
					where(key), key, value))
				continue
			if not value and setting.per_camera != configschema.LIST: # a list of IDs may be empty
				problems.append("{}: {} is an empty list".format(where(key), key))
				continue
			items = [SettingError(setting, item) for item in value]
			errors = [e for _, e in items if e]
			value = [v for v, _ in items]
		else:
			value, error = SettingError(setting, value)
			errors = [error] if error else []
		if errors:
			problems.append("{}: {}: {}".format(where(key), key, errors[0]))
		checked[key] = value
	return checked, problems


def ReadCheckedConfig(config_path):
	# A config's values, with the files it extends, checked (CheckValues) and
	# with renamed keys read as their new ones, for tools that take a config
	# but not campy-acquire's options (campy-encode-sweep, campy-encode-quality)
	notes, problems = [], []
	values, _ = MergeChain(ReadChain(config_path), notes, problems)
	if problems:
		raise ConfigError(problems)
	for note in notes:
		Say(note)
	return values


# The last config resolved in this process (ResolveClargs), for Sources and ConfigPath
FROM_DEFAULT, FROM_FILE, FROM_COMMAND_LINE = Source.DEFAULT, Source.FILE, Source.COMMAND_LINE
_last = None


def Sources():
	"""
	{key: "default", "file" or "command line"}: where each of the last
	config's values came from, for session.json. A disableGamma read as
	cameraGamma counts as cameraGamma's; cameraNames and cameraSelection made
	from numCams are defaults. Resolved.sources has the file and line too.
	"""
	return {key: source.kind for key, source in _last.sources.items()} if _last else {}


def DefaultWarnings(params, sources):
	"""
	The changed defaults a campy-acquire run of params relies on
	(campy/defaults.py), as lines; sources: Sources(). Said at its start and
	kept in session.json.
	"""
	from campy import cameranames, defaults
	cams = [CameraParams(params, n) for n in range(params["numCams"])]
	# cameraSerials, or a cameraSelection of the config's own, names the cameras: rememberCameraNames has no say
	named = cameranames.Given(params.get("cameraSerials")) or cameranames.SelectionGiven(params, sources)
	return defaults.Warnings(params, sources, {"cameras": cams, "camerasNamed": named},
		known=params.get("defaultsVersion"),
		enabled=params.get("defaultWarnings", True))


def Sections():
	"""The last config's sections, which other programs read ({"post": {...}, ...}: Resolved.sections)."""
	return _last.sections if _last else {}


def ConfigPath():
	# The last config file read, as given (Resolved.chain has the files it extends)
	return _last.config if _last else None


# What each kind of override value is called in an error
KIND_NAMES = {int: "a whole number", float: "a number", bool: "True or False", str: "text"}


def ConfigValue(kind, words=(), lists=True):
	"""
	An argparse type that reads an override the way LoadConfig reads the config
	(yaml.safe_load), so --key value means what key: value means there: Line3 is
	text, False is False, [24, 26] is one value per camera, and None is the text
	"None" that campy compares against. Each value must be of kind (float takes
	whole numbers too) or one of words, so a typo fails here, naming the option.
	lists=False is for options read once for the whole rig (numCams, the
	trigger's, recTimeInSec in the launch check), which a list would break.
	"""
	def Check(item):
		item, error = ItemError(item, kind, words, lists)
		if error:
			raise ArgumentTypeError(error)
		return item

	def Parse(text):
		try:
			value = yaml.safe_load(text)
		except yaml.YAMLError as e:
			raise ArgumentTypeError("{!r} is not a value campy can read ({})".format(text, getattr(e, "problem", e)))
		if lists and isinstance(value, list):
			return [Check(item) for item in value]
		return Check(value)

	return Parse


def GammaValue(text):
	# --cameraGamma: a number above 0 or "Off" (GammaSetting), or a list of them
	try:
		value = yaml.safe_load(text)
	except yaml.YAMLError:
		value = text
	try:
		return [GammaSetting(v) for v in value] if isinstance(value, list) else GammaSetting(value)
	except ValueError as e:
		raise ArgumentTypeError(str(e))


def YamlValue(text):
	# A value as YAML reads it, of any kind: CheckValues checks it
	try:
		return yaml.safe_load(text)
	except yaml.YAMLError as e:
		raise ArgumentTypeError("{!r} is not a value campy can read ({})".format(text, getattr(e, "problem", e)))


def Board(value):
	# triggerController as a board: "arduino", "pico", "box", or None (no trigger), whatever its case
	board = str(value).lower()
	return None if board == "none" else board


def ValidateTriggerBoard(params, sources, chain, sections=None, section_sources=None):
	"""
	One board makes a rig's camera pulses. The rig profile (the file the
	config's extends: chain ends with) names it with triggerController; a
	config that extends it may say None (no trigger), but not the other board,
	and can't start the Arduino (startArduino) or run the Pico (a pico:
	section) when the profile names the other one. Two boards on the cameras'
	trigger line would each pulse them; one missing (the Arduino unplugged
	since the Pico took over) stops every recording 2 s in.
	"""
	sections = sections or {}
	section_sources = section_sources or {}
	board = Board(params.get("triggerController", "arduino"))
	where = lambda key: sources[key].Where() if key in sources else "campy's default"
	# The rig profile: the file the extends: chain ends with (a config that extends nothing is its own)
	path, values, lines = chain[-1] if chain else (None, {}, {})
	rig = Board(values["triggerController"]) if "triggerController" in values else None
	if rig is not None and board is not None and board != rig:
		raise ValueError("triggerController: {} ({}), but this rig's profile {} says {}: one board makes a rig's "
			"camera pulses. Leave triggerController out of this config (or say None for no trigger), or change the "
			"profile if the rig's board changed.".format(params["triggerController"], where("triggerController"),
			Shown(path), values["triggerController"]))
	pico = "pico" in sections
	pico_where = None
	if pico:
		first = next(iter(section_sources.get("pico", {}).values()), None)
		pico_where = first.Where() if first is not None else "this config"
	if board == "pico" and params.get("startArduino"):
		raise ValueError("triggerController: pico ({}): the Pico makes this rig's camera pulses, and campy starts no "
			"Arduino, but startArduino is True ({}). Set startArduino: False.".format(where("triggerController"),
			where("startArduino")))
	if board == "box" and params.get("startArduino"):
		raise ValueError("triggerController: box ({}): the operant box's board makes this rig's camera pulses (campy-box "
			"runs it), and campy starts no Arduino, but startArduino is True ({}). Set startArduino: False.".format(
			where("triggerController"), where("startArduino")))
	if pico and board == "box":
		raise ValueError("A pico: section ({}) on a rig whose operant box's board makes the camera pulses "
			"(triggerController: box, {}): the Pico and the box's board would both pulse the cameras. Leave the pico: "
			"section out.".format(pico_where, where("triggerController")))
	if pico and DrivesTrigger(params):
		raise ValueError("A pico: section ({}) and startArduino: True ({}): the Pico and the Arduino would both pulse "
			"the cameras. One board makes a rig's camera pulses: set startArduino: False (and triggerController: pico "
			"in the rig profile).".format(pico_where, where("startArduino")))
	# Only a profile's own word counts here: campy-session gives campy-acquire the config as one file with every
	# setting written out, campy's default triggerController (arduino) too, so a file that extends nothing says nothing
	if pico and rig == "arduino" and len(chain) > 1:
		raise ValueError("A pico: section ({}), but this rig's profile {} says triggerController: {}: its camera pulses "
			"come from its Arduino. One board makes a rig's camera pulses: leave the pico: section out, or make the "
			"profile say triggerController: pico.".format(pico_where, Shown(path), values["triggerController"]))


def ValidateExperiment(params):
	# animalIds as session.json keeps it, a list of text (one ID alone is a
	# list of one), and defaultsVersion a version
	ids = params.get("animalIds", [])
	params["animalIds"] = [str(i) for i in (ids if isinstance(ids, list) else [ids])]
	from campy import defaults
	version = str(params.get("defaultsVersion", "None"))
	if version != "None" and defaults.VersionKey(version) is None:
		raise ValueError('defaultsVersion is a campy version, e.g. "2.1.0", not {!r}.'.format(version))
	params["defaultsVersion"] = version


def TextValue(text):
	# Paths, and words YAML would change (preflight's off is not False), are taken
	# as typed, so C:\ffmpeg\bin\ffmpeg.exe keeps its backslashes. One pair of
	# quotes around the whole value is dropped, as in the old "'./configs/rgb24.pfs'".
	if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
		return text[1:-1]
	return text


def TextValues(text):
	# A per-camera path or text option: as TextValue, or a list in [...], one
	# per camera, read as the config file reads one: --cameraSettings
	# "[top.pfs, side.pfs]". YAML keeps the backslashes of C:\x\top.pfs in it,
	# and of 'C:\my files\top.pfs' in single quotes (double quotes read \ as
	# an escape, as in the file).
	stripped = text.strip()
	if not (stripped.startswith("[") and stripped.endswith("]")):
		return TextValue(text)
	try:
		value = yaml.safe_load(stripped)
	except yaml.YAMLError as e:
		raise ArgumentTypeError("{!r} is not a list campy can read ({}). Quote a path with backslashes in single "
			"quotes: \"['C:\\x\\a.pfs']\"".format(text, getattr(e, "problem", e)))
	return value if isinstance(value, list) else TextValue(text)



def OptionType(setting):
	# The argparse type that reads a setting's --key value
	if setting.kind is configschema.TEXT:
		# One value for the rig (notes, sessionPath) is taken as typed, brackets and all
		return TextValues if setting.per_camera == configschema.PER_CAMERA else TextValue
	if setting.kind is configschema.GAMMA:
		return GammaValue
	if setting.kind in (configschema.ID, configschema.MAPPING):
		return YamlValue # checked as the config's values are (CheckValues)
	return ConfigValue(setting.kind, setting.words, lists=setting.per_camera != configschema.ONE)


def ParseClargs(parser, argv=None):
	parser.epilog = "Each --key value means what key: value means in the config file, which is YAML: \
		Line3 and h265 are text, True and False are booleans, and None is the text None. YAML also reads \
		yes, no, on and off as booleans, which the True/False options take; text options refuse them, \
		so quote such text: \"'off'\". Options that take one value per camera also take a list, e.g. \
		--quality \"[24, 26]\" (quoted for the shell), and paths too: --cameraSettings \"[top.pfs, side.pfs]\". \
		Paths, and --preflight, are otherwise taken as typed, backslashes and all. \
		docs/config-reference.md describes every setting."
	# --qual is not --quality: an option is its whole name
	parser.allow_abbrev = False
	parser.add_argument(
		"config", metavar="config", help="Campy configuration .yaml file.",
	)
	groups = {section: parser.add_argument_group(section) for section in configschema.SECTIONS}
	for setting in configschema.SETTINGS:
		if setting.kind is configschema.SECTION:
			continue # in the config file only
		groups[setting.section].add_argument(
			"--" + setting.name,
			dest=setting.name,
			type=OptionType(setting),
			help=setting.help,
		)

	# An option campy doesn't have stops here, with the one probably meant
	for word in (argv if argv is not None else sys.argv[1:]):
		if word.startswith("--") and len(word) > 2:
			name = word[2:].split("=", 1)[0]
			if (name not in configschema.BY_NAME or configschema.BY_NAME[name].kind is configschema.SECTION) \
					and name != "help":
				suggestion = Suggest(name, configschema.BY_NAME)
				parser.error("unknown option {}{}".format("--" + name,
					". Did you mean --{}?".format(suggestion) if suggestion else ""))

	return parser.parse_args(argv)
