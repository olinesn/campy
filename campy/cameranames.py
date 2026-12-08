"""
Each camera name (Camera0, Camera1, ... or cameraNames) stays with the same
physical camera, by its serial number, from one recording to the next.

The camera driver lists the cameras in an order that follows the USB ports:
on the GMKtec EVO-X2 on 30 November 2026, two cables swapped between ports
4-1 and 4-2 swapped Camera0 and Camera1, with no word, since its profile
gave no cameraSerials. A calibration, a cage or a camera's own settings go
by name, so they then went with the wrong camera.

How campy-acquire names the cameras, first that applies:
  1. cameraSerials in the config: each name goes to its serial
     (unicam.SelectBySerial). The surest way.
  2. cameraSelection given in the config (not the default 0, 1, 2, ...):
     as it says, by the driver's list.
  3. rememberCameraNames (default True): each name goes to the serial it
     had at the last recording on this computer (Path(), a file per user
     and computer). A camera not seen before takes a name that is free, in
     the driver's order. Said at startup, louder when the driver's order
     changed since the last recording (a cable moved to another USB port).
  4. The driver's list order, as campy did before 2.10.0, said loudly.
In every case campy says the cameraSerials line that pins the names.

After a recording starts (cameras found, preflight passed) the names it used
are remembered (Remember), unless cameraSerials or cameraSelection picked
them: a profile that pins some cameras never moves another profile's names.
With rememberCameraNames: False the memory is neither read nor written
(Remembering): the names go in the driver's order (4), and what other
profiles on this computer remembered stays as it was.

Every camera process lists the cameras again (campy.OpenSystems): the main
process hands it the serials it chose (ENV), so that each opens the same
camera, whatever order its own list is in (Follow).
"""

import datetime
import os

from campy import strictjson
from campy.cameras import unicam

# Makes whose serial numbers name one camera for good. A ratcam's "serial"
# is its port.
MAKES = ("flir", "basler")


def Makes_():
	"""
	The makes remembered in this run: MAKES, and emulated cameras (emu0,
	emu1, ..., standing in for real ones) only with a memory file of their
	own (CAMPY_CAMERA_NAMES_FILE, as every test has), so that an emulated
	rig check or demo never writes this computer's camera-names.json.
	CAMPY_EMU_SERIALS lists them in another order, as a USB port swap does.
	"""
	return MAKES + (("emu",) if os.environ.get("CAMPY_CAMERA_NAMES_FILE") else ())

# The serials the main process chose, one per camera (null: not by serial),
# as JSON, for the camera processes
ENV = "CAMPY_CAMERA_SERIALS"


def Path():
	return os.environ.get("CAMPY_CAMERA_NAMES_FILE") or os.path.join(os.path.expanduser("~"), ".campy",
		"camera-names.json")


def Load(path=None):
	"""
	{make: {name: serial}}, as remembered; empty when there is none yet, or
	when the file can't be read (then also the reason, else None).
	"""
	path = path or Path()
	if not os.path.exists(path):
		return {}, None
	try:
		with open(path) as f:
			data = strictjson.load(f)
		cameras = data.get("cameras", {})
		return {str(make): {str(n): str(s) for n, s in names.items()} for make, names in cameras.items()}, None
	except Exception as e:
		return {}, "{} could not be read ({}), so no camera names are remembered".format(path, e)


def LastListed(path=None):
	"""
	{make: [serial, ...]}: the order the camera driver listed each make's
	cameras in at the last recording ("listed", since a recording saved it);
	{} when not known.
	"""
	path = path or Path()
	try:
		with open(path) as f:
			listed = strictjson.load(f).get("listed", {})
		return {str(make): [str(s) for s in serials] for make, serials in listed.items()}
	except Exception:
		return {}


def Save(memory, path=None, listed=None):
	# listed: {make: [serial, ...]}, the driver's order at this recording (LastListed)
	path = path or Path()
	os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
	data = {"about": "Each camera name's serial number at the last recording on this computer (campy-acquire, "
		"rememberCameraNames), and the order the camera driver listed the cameras in then (listed). cameraSerials "
		"in the rig profile pins the names for good.",
		"updated": datetime.datetime.now().isoformat(timespec="seconds"), "cameras": memory,
		"listed": listed or {}}
	tmp = path + ".new"
	with open(tmp, "w") as f:
		strictjson.dump(data, f, indent=1, sort_keys=True)
		f.write("\n")
	os.replace(tmp, path)


def Makes(params):
	makes = params["cameraMake"]
	return [str(makes[n] if isinstance(makes, list) else makes) for n in range(params["numCams"])]


def Given(value):
	return value not in (None, "None")


def SelectionGiven(params, sources):
	"""
	Whether the config picks the cameras by cameraSelection: given in a file
	or on the command line, and not the default 0, 1, 2, ..., which
	campy-session writes out in the configs it saves (as in
	configurator.ValidateSerials).
	"""
	kind = (sources or {}).get("cameraSelection", "default")
	kind = getattr(kind, "kind", kind)
	if kind == "default":
		return False
	selection = params.get("cameraSelection")
	return not (isinstance(selection, list) and list(selection[:params["numCams"]]) == list(range(params["numCams"])))


def Listed(systems, make):
	return [str(s).strip() for s in (systems.get(make) or {}).get("serials", [])]


def Current(systems, params):
	# Each camera's serial as cameraSelection picks it now (None: no such device)
	out = []
	for n, make in enumerate(Makes(params)):
		found = Listed(systems, make)
		sel = params["cameraSelection"][n]
		out.append(found[sel] if isinstance(sel, int) and 0 <= sel < len(found) else None)
	return out


def PinLine(params, serials):
	return "cameraSerials: [{}]".format(", ".join(str(s) if s is not None else "?" for s in serials))


def Pairs(params, serials, cams):
	names = params["cameraNames"]
	return ", ".join("{} {}".format(names[n], serials[n] if serials[n] is not None else "(none found)") for n in cams)


class Choice:
	"""
	What Name decided: how the names were given (how: "cameraSerials",
	"cameraSelection", "remembered", "listing order" or "" with no camera of
	MAKES), each camera's serial, and what to say (lines; loud: framed).
	"""

	def __init__(self, how, serials, lines, loud=False):
		self.how, self.serials, self.lines, self.loud = how, serials, lines, loud

	def Text(self):
		if not self.lines:
			return ""
		if not self.loud:
			return "\n".join(self.lines)
		bar = "!" * 78
		return "\n".join([bar] + ["!! " + line for line in self.lines] + [bar])


def OrderChanged(before, now):
	"""
	Whether the driver lists the cameras in another order than before: the
	serials listed both times, in another order. None when before is not
	known.
	"""
	if not before:
		return None
	both = [s for s in now if s in before]
	return both != [s for s in before if s in both]


def Name(systems, params, sources=None, memory=None, listed_before=None):
	"""
	The main process's choice of which camera each name opens (see the module's
	docstring), after unicam.SelectBySerial: cameraSelection set to it in
	params, and a Choice. memory: Load()'s, and listed_before: LastListed()'s,
	each read from Path() if None.
	"""
	makes = Makes(params)
	cams = [n for n, make in enumerate(makes) if make in Makes_()]
	if not cams:
		return params, Choice("", Current(systems, params), [])
	if Given(params.get("cameraSerials")):
		serials = Current(systems, params)
		return params, Choice("cameraSerials", serials, ["Camera names by serial number (cameraSerials): {}.".format(
			Pairs(params, serials, cams))])
	if SelectionGiven(params, sources):
		serials = Current(systems, params)
		return params, Choice("cameraSelection", serials, [
			"Camera names by cameraSelection, the place of each camera in the camera driver's list, which can "
			"change when a cable moves to another USB port: {}.".format(Pairs(params, serials, cams)),
			"To tie each name to its camera for good, put this in the rig profile instead of cameraSelection: "
			"{}".format(PinLine(params, serials))])
	listed = Current(systems, params)
	remember = str(params.get("rememberCameraNames", True)).lower() not in ("false", "off", "0", "no")
	problem = None
	if memory is None and remember:
		memory, problem = Load()
		if listed_before is None:
			listed_before = LastListed()
	if not remember:
		return params, Choice("listing order", listed, [
			"Camera names in the order the camera driver lists the cameras (rememberCameraNames: False, and no "
			"cameraSerials): {}.".format(Pairs(params, listed, cams)),
			"That order follows the USB ports: a cable moved to another port swaps the names, and a calibration "
			"or a cage made with the old names then goes with the wrong camera.",
			"To tie each name to its camera, put this in the rig profile: {}".format(PinLine(params, listed))],
			loud=True)
	serials, moved, gone, new = Assign(systems, params, cams, memory or {})
	selection = list(params["cameraSelection"])
	for n in cams:
		if serials[n] is not None:
			selection[n] = Listed(systems, makes[n]).index(serials[n])
	params["cameraSelection"] = selection
	names = params["cameraNames"]
	lines = [problem + "." if problem else None]
	known = [n for n in cams if names[n] in (memory or {}).get(makes[n], {})]
	if not known:
		lines += ["No camera names are remembered on this computer yet ({}): named in the order the camera driver "
			"lists the cameras, which follows the USB ports: {}.".format(Path(), Pairs(params, serials, cams)),
			"Check that each name is on the camera you expect. From now on campy keeps each name with that "
			"camera's serial number, wherever it is plugged in."]
	else:
		lines += ["Camera names by the serial numbers remembered on this computer ({}): {}.".format(Path(),
			Pairs(params, serials, cams))]
	# Names not in the driver's order: loud only when that order changed since the last recording (or isn't known),
	# not at every recording after (on the GMKtec EVO-X2, 30 November 2026, the third of three said it again)
	changed = [n for n in moved if OrderChanged((listed_before or {}).get(makes[n]), Listed(systems, makes[n]))
		is not False]
	if changed:
		lines.append("The camera driver lists {} in another order than at the last recording (a cable moved to "
			"another USB port?): each kept its name.".format(", ".join(names[n] for n in changed)))
	steady = [n for n in moved if n not in changed]
	if steady:
		lines.append("{} {} not in the camera driver's order, as at the last recording: each keeps its name by its "
			"serial.".format(", ".join(names[n] for n in steady), "is" if len(steady) == 1 else "are"))
	for n in gone:
		lines.append("{}: its camera (serial {}) isn't connected; {} takes the name, a camera not seen with it "
			"before.".format(names[n], memory[makes[n]][names[n]], serials[n] if serials[n] else "no camera"))
	unseen = [n for n in new if n not in gone]
	if unseen and known:
		lines.append("Not seen before on this computer: {}.".format(", ".join("{} {}".format(names[n],
			serials[n] if serials[n] is not None else "(none found)") for n in unseen)))
	lines.append("To pin each name to its camera in the rig profile itself: {}".format(PinLine(params, serials)))
	lines = [line for line in lines if line]
	return params, Choice("remembered" if known else "listing order", serials, lines,
		loud=bool(not known or changed or gone or problem))


def Assign(systems, params, cams, memory):
	"""
	Each camera's serial: its name's remembered serial when that camera is
	connected, else a free one, in the driver's order, those not remembered
	under another name first. Returns serials (per camera; None for those
	not in cams or with none free), moved (cameras whose remembered serial is
	not where cameraSelection's place would have put it), gone (a remembered
	serial not connected) and new (named a camera it had no memory of).
	"""
	makes, names = Makes(params), params["cameraNames"]
	listed = Current(systems, params)
	serials = list(listed)
	taken, moved, gone, new = set(), [], [], []
	for n in cams:
		serials[n] = None
	for n in cams:
		want = memory.get(makes[n], {}).get(names[n])
		if want is not None and want in Listed(systems, makes[n]) and (makes[n], want) not in taken:
			serials[n] = want
			taken.add((makes[n], want))
			if want != listed[n]:
				moved.append(n)
	for n in cams:
		if serials[n] is not None:
			continue
		make = makes[n]
		mine = memory.get(make, {})
		elsewhere = set(s for name, s in mine.items() if name != names[n])
		free = [s for s in Listed(systems, make) if (make, s) not in taken]
		# Its place in the list as before, if that camera isn't remembered under another name; then the free ones
		# no other name had; then any
		order = ([listed[n]] if listed[n] in free else []) + free
		pick = next((s for s in order if s not in elsewhere), order[0] if order else None)
		serials[n] = pick
		if pick is not None:
			taken.add((make, pick))
		if names[n] in mine:
			gone.append(n)
		new.append(n)
	return serials, moved, gone, new


def Remembering(params):
	"""
	Whether this run uses the memory (rememberCameraNames, default True;
	False, off, 0 or no, in any case, turn it off, as in Name). Off, a
	recording writes nothing to Path(): in campy 2.10.0 it still wrote the
	names it used there, after every recording, and so could move a name
	another profile on this computer remembered (8 December 2026).
	"""
	return str(params.get("rememberCameraNames", True)).lower() not in ("false", "off", "0", "no")


def Remember(params, serials, memory=None, path=None, systems=None):
	"""
	Remembers each camera's name by its serial (cameras of MAKES with one):
	a name or a serial seen with another before loses that pairing, so each
	name has one serial and each serial one name; and, with systems, the
	order the driver listed each make's cameras in (LastListed). Returns the
	error, or None.
	"""
	try:
		if memory is None:
			memory, _ = Load(path)
		for n, make in enumerate(Makes(params)):
			serial = serials[n]
			if make not in Makes_() or serial is None:
				continue
			mine = memory.setdefault(make, {})
			name = params["cameraNames"][n]
			for other in [k for k, s in mine.items() if s == serial and k != name]:
				del mine[other]
			mine[name] = str(serial)
		listed = LastListed(path)
		for make in set(Makes(params)):
			if make in Makes_() and systems is not None and make in systems:
				listed[make] = Listed(systems, make)
		Save(memory, path, listed)
		return None
	except Exception as e:
		return "Could not remember the camera names in {}: {}".format(path or Path(), e)


def Hand(choice):
	# For the camera processes (Follow): the serials, when they picked the cameras
	if choice.how == "remembered" or choice.how == "listing order":
		os.environ[ENV] = strictjson.dumps(choice.serials)
	else:
		os.environ.pop(ENV, None)


def Follow(systems, params):
	"""
	In a camera process: each camera to the serial the main process chose
	(ENV), whatever order this process's list is in. A serial no longer
	there raises unicam.CameraMissing. Without ENV, or with cameraSerials,
	nothing changes.
	"""
	text = os.environ.get(ENV)
	if not text or Given(params.get("cameraSerials")):
		return params
	serials = strictjson.loads(text)
	makes = Makes(params)
	selection = list(params["cameraSelection"])
	for n in range(min(len(serials), params["numCams"])):
		if serials[n] is None:
			continue
		found = Listed(systems, makes[n])
		if str(serials[n]) not in found:
			raise unicam.CameraMissing("{}: its camera (serial {}) isn't connected any more ({} {} cameras "
				"found: {}).".format(params["cameraNames"][n], serials[n], len(found), makes[n], ", ".join(found)))
		selection[n] = found.index(str(serials[n]))
	params["cameraSelection"] = selection
	return params
