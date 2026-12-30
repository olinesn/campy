"""
Every calibration campy makes, stored in one shared folder too, for everyone
who can open that folder (the config's post: section, off when unset):

  post:
    store_calibrations: '\\\\server\\lab\\calibrations'
    # or, with the rig's name to store them under (default: the computer's):
    # store_calibrations: {to: '/mnt/lab/calibrations', rig: rig-a}

The panel's calibrate step (post.StepCalibrate) and campy-calibrate by hand
both come here (Keep) once a calibration is made. It stays where it was made as
well, and the copy step copies the recording as it always did.

In the shared folder, one folder for each calibration, <rig>_<date>_<time> of
its recording (rig-a_2026-12-29_14-30-05), with

  calibration.toml, board.toml, calibration_summary.json, and
  calibration_coverage.json when there is one: as they are in the recording
  stored.json      which rig and recording it is of, when it was made, its
                   cameras, and refused: null

No videos, and no cage: the cage is made later, and can be drawn again at any
time, so a copy here would grow old without a word. What is stored never
changes, but for one thing: a calibration refused after it was stored.

Which are good enough is campy-calibrate's to say, its summary's "ok": one that
isn't ok (refused, or a camera missing) is not stored, nor is one that the
panel's step failed to make. But that is not kept quiet, or whoever takes a
rig's newest calibration from here would take an older one without knowing
(Refuse). When the same recording was calibrated before, and that one stored,
the stored one is marked: its calibration.toml is renamed
calibration.refused.toml, its summary says ok: false and why, REFUSED.txt says
it in words, and stored.json's refused has when and why. When none was stored,
a folder of its own says the same, with no calibration in it. So a program reads
one thing, the summary's ok, and one that doesn't finds no calibration.toml.

Never over another. The same calibration again (the same calibration.toml) is
found there and left. Another one of the same name (the same recording
calibrated again, two rigs of one name) goes beside it: <name>_2, _3, ...

Never half there. The files are first written into a folder whose name starts
with a dot (.campy-<id>.part), each read back and compared (copycheck.CopyFiles),
and that folder then gets its name in one step.

The share away. A calibration is first put into this computer's outbox
(~/.campy/status/calibrations-waiting: copies of these few small files, so the
recording can be moved or deleted meanwhile), then stored from there by a thread
of its own. Whoever made the calibration waits for it at most WAIT_S. What
couldn't be stored stays in the outbox, and is tried again every RETRY_S while
the panel is open (Watch), and whenever a calibration is made here. The panel
says what waits, and why (Lines). One campy at a time empties the outbox
(post.CopyLock), so nothing is stored twice.
"""

import hashlib, ntpath, os, platform, posixpath, re, shutil, stat, sys, threading, time, uuid
from datetime import datetime

import yaml

from campy import calibrate, copycheck, newfiles, strictjson

STORED = "stored.json"
REFUSED_TOML = "calibration.refused.toml" # what a stored calibration.toml is called once it is refused
REFUSED_TEXT = "REFUSED.txt"
FILES = (calibrate.CALIBRATION, calibrate.BOARD, calibrate.SUMMARY, newfiles.COVERAGE)
NEEDED = (calibrate.CALIBRATION, calibrate.SUMMARY)
OUTBOX, LEDGER, ITEM = "calibrations-waiting", "calibrations-stored.json", "item.json"
KEEP = 200 # what was stored from this computer, the last so many (LEDGER): what the panel says
WAIT_S = 10.0 # how long the step after a recording waits for the shared folder, at most
HAND_WAIT_S = 60.0 # and campy-calibrate by hand, where nothing else waits
RETRY_S = 300.0 # what waits is tried again this often while the panel is open
LOOK_S = 15.0 # how often the panel looks whether anything is due
STAMP = re.compile(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d")


class Away(Exception):
	"""The shared folder can't be reached now."""


# ------------------------------------------------------------------ the setting

def Options(value, live=None):
	"""
	post: store_calibrations: as {to, rig}, or None when it is off. live: the config's live: calibration:, which must not
	be the same folder. ValueError says what is wrong.
	"""
	from campy import post
	if not value:
		return None
	if isinstance(value, str):
		value = {"to": value}
	if not isinstance(value, dict) or set(value) - {"to", "rig"}:
		raise ValueError("it takes a folder, or to: (the folder) and rig: (the name to store them under) only")
	to, rig = value.get("to"), value.get("rig")
	if not isinstance(to, str) or not to.strip():
		raise ValueError("it needs to: (the shared folder)")
	if rig is not None and not (isinstance(rig, str) and Clean(rig)):
		raise ValueError("rig: {!r} is not a name".format(rig))
	to = os.path.expanduser(to.strip())
	if post.RsyncAddress(to):
		raise ValueError("{} is an rsync address: give a folder this computer reaches (a network share)".format(to))
	if not (ntpath.isabs(to) or posixpath.isabs(to)): # either: a rig's config is also read on other computers
		raise ValueError("{} is not a whole path".format(to))
	if live and os.path.normcase(os.path.abspath(to)) == os.path.normcase(os.path.abspath(str(live))):
		raise ValueError("{} is live: calibration: too. The shared folder has every rig's calibrations, and live tracking "
			"would take another rig's: name this rig's own calibrations folder there".format(to))
	return {"to": to, "rig": rig}


def SettingOf(folder):
	"""
	post: store_calibrations: of the config that recorded folder (logs/session-config.yaml), or None. Read by itself, not as
	a whole config: on another computer than the rig, that is refused for files that are only there. ValueError when it can't be read.
	"""
	path = os.path.join(folder, "logs", "session-config.yaml")
	try:
		with open(path, encoding="utf-8") as f:
			post = (yaml.safe_load(f) or {}).get("post")
	except FileNotFoundError:
		return None
	except (OSError, yaml.YAMLError, AttributeError) as e:
		raise ValueError("{} can't be read ({}): name the shared folder, or '' for none".format(path, e))
	return (post.get("store_calibrations") or None) if isinstance(post, dict) else None


def Clean(name):
	# As a part of a folder's name, on every system
	return re.sub(r"[^\w.-]+", "-", str(name)).strip(".-_")


# ------------------------------------------------------------------ files

def ReadJson(path):
	"""The file's content (a dict), or None when there is no such file, or no such content. Raises OSError otherwise."""
	try:
		with open(path, encoding="utf-8") as f:
			content = strictjson.load(f)
	except (FileNotFoundError, NotADirectoryError, ValueError):
		return None
	return content if isinstance(content, dict) else None


def Write(path, content):
	# A dict as JSON, else text; whole or not at all
	from campy import post, session
	if isinstance(content, dict):
		return session.WriteJson(path, content)
	with open(path + ".tmp", "w", encoding="utf-8") as f:
		f.write(content)
	post.ReplaceRetry(path + ".tmp", path)


def Sha256(path):
	# None: no such file
	try:
		with open(path, "rb") as f:
			return hashlib.sha256(f.read()).hexdigest()
	except (FileNotFoundError, NotADirectoryError):
		return None


def Outbox():
	from campy import session
	return os.path.join(session.StatusDir(), OUTBOX)


def LedgerFile():
	from campy import session
	return os.path.join(session.StatusDir(), LEDGER)


def Same(a, b):
	return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


# ------------------------------------------------------------------ what goes into the outbox

def Recording(folder, summary, rig=None):
	"""
	Which recording a calibration is of: {rig, recording (its folder's name), recorded (its date and time, or None),
	frame_times_sha256 ({camera: ...}, or None)}. rig: the setting's, else the computer that recorded it.
	"""
	from campy import manifest
	folder = os.path.abspath(folder)
	name = os.path.basename(folder)
	try:
		said = ReadJson(os.path.join(folder, manifest.SESSION_FILE)) or {}
	except OSError:
		said = {}
	host, written = said.get("host"), said.get("written")
	at = STAMP.match(name)
	recorded = at.group() if at else NameStamp(written.get("start") if isinstance(written, dict) else None)
	times = summary.get("frame_times_sha256")
	cameras = list(times) if isinstance(times, dict) else list(calibrate.CalibrationVideos(folder))
	if not cameras or not all(os.path.isfile(os.path.join(folder, c, "frametimes.npy")) for c in cameras):
		times = None # not told apart by them: no frame times to go by
	elif not isinstance(times, dict):
		times = FrameTimes(folder, cameras)
	return {"rig": Clean(rig or (host.get("name") if isinstance(host, dict) else None) or platform.node()) or "rig",
		"recording": name, "recorded": recorded, "frame_times_sha256": times}


def FrameTimes(folder, cameras):
	from campy import align
	return {c: align.TimesSha256(os.path.join(folder, c)) for c in cameras}


def NameStamp(iso):
	# An ISO time as a folder's name has it, or None
	try:
		return datetime.fromisoformat(str(iso)).strftime("%Y-%m-%d_%H-%M-%S")
	except ValueError:
		return None


def SameRecording(a, b):
	if a.get("frame_times_sha256") and b.get("frame_times_sha256"):
		return a["frame_times_sha256"] == b["frame_times_sha256"]
	return all(a.get(k) == b.get(k) for k in ("recording", "recorded", "rig"))


def Failed(folder, why):
	"""
	The summary of a calibration that couldn't be made (calibrate.Calibrate raised why), for Keep; None when that says nothing
	of this recording: it isn't a calibration recording, or a good calibration made from it before is there still.
	"""
	cameras = list(calibrate.CalibrationVideos(folder))
	said = ReadJson(os.path.join(folder, calibrate.SUMMARY)) or {}
	stands = said.get("ok") is True and os.path.isfile(os.path.join(folder, calibrate.CALIBRATION)) and \
		said.get("frame_times_sha256") in (None, FrameTimes(folder, cameras))
	return None if stands or not cameras else {"schema": 1, "made": calibrate.Stamp(), "ok": False, "refused": False,
		"why": str(why) or type(why).__name__, "cameras": {}}


def Queue(folder, summary, options, now):
	"""
	The calibration in folder into the outbox, to be stored; or, when its summary says it isn't ok, what says so in the
	shared folder (Refuse). Raises OSError or ValueError when it can't be put there.
	"""
	from campy import post
	folder = os.path.abspath(folder)
	item = dict(Recording(folder, summary, options["rig"]), schema=1, to=options["to"], folder=folder,
		made=summary.get("made") or post.Stamp(now), queued=post.Stamp(now), tried=None, problem=None)
	item["name"] = "{}_{}".format(item["rig"], item["recorded"] or NameStamp(item["made"]) or NameStamp(post.Stamp(now)))
	stored = {"schema": 1, "what": "A camera calibration, stored by campy (docs/calibration.md)", "rig": item["rig"],
		"recording": item["recording"], "recorded": item["recorded"], "made": item["made"],
		"cameras": sorted(summary.get("cameras") or {}), "frame_times_sha256": item["frame_times_sha256"],
		"calibration_sha256": None, "refused": None}
	ok = summary.get("ok") is True
	item["kind"] = "store" if ok else "refuse"
	if not ok:
		item.update(why=str(summary.get("why") or "campy-calibrate doesn't say why"), refused=bool(summary.get("refused")))
		for other in Waiting(): # not stored yet: then never
			if other["kind"] == "store" and SameRecording(other, item):
				Done(other)
		return Put(item, {}, {calibrate.SUMMARY: dict(summary, ok=False, refused=item["refused"], why=item["why"], file=None),
			STORED: dict(stored, refused={"at": item["made"], "why": item["why"]}), REFUSED_TEXT: "There is no calibration here: "
			"the one of this recording ({}) {}:\n{}.\nThis rig's older ones may not hold any more: record the calibration again, "
			"or choose an older one knowingly.\n".format(item["made"], Word(item), item["why"].rstrip("."))}, now)
	missing = [n for n in NEEDED if not os.path.isfile(os.path.join(folder, n))]
	if missing:
		raise ValueError("{} has no {}".format(folder, " and no ".join(missing)))
	item["calibration_sha256"] = Sha256(os.path.join(folder, calibrate.CALIBRATION))
	for other in Waiting():
		if other["kind"] == "store" and other.get("calibration_sha256") == item["calibration_sha256"] and Same(other["to"],
				item["to"]):
			return other # waiting already
	return Put(item, {n: os.path.join(folder, n) for n in FILES if os.path.isfile(os.path.join(folder, n))},
		{STORED: dict(stored, calibration_sha256=item["calibration_sha256"])}, now)


def Word(item):
	return "was refused" if item.get("refused") else "failed"


def Put(item, files, made, now):
	# Into the outbox whole: written beside its place, then moved there. files: {name: the file to copy}; made: {name: what
	# to write}. Its id sorts by time
	from campy import session
	item["id"] = "{:015d}-{}".format(int(now * 1000), uuid.uuid4().hex[:12])
	part = os.path.join(Outbox(), ".{}.part".format(item["id"]))
	item["path"] = os.path.join(Outbox(), item["id"])
	os.makedirs(os.path.join(part, "files"))
	try:
		for name, source in files.items():
			shutil.copyfile(source, os.path.join(part, "files", name))
		for name, content in made.items():
			Write(os.path.join(part, "files", name), content)
		session.WriteJson(os.path.join(part, ITEM), item)
		os.replace(part, item["path"])
	except BaseException:
		shutil.rmtree(part, ignore_errors=True)
		raise
	return item


def Waiting():
	"""What is in the outbox, the oldest first."""
	try:
		names = sorted(n for n in os.listdir(Outbox()) if not n.startswith("."))
	except OSError:
		return []
	items = []
	for name in names:
		try:
			item = ReadJson(os.path.join(Outbox(), name, ITEM))
		except OSError:
			continue # being changed just now
		if item is not None:
			items.append(dict(item, path=os.path.join(Outbox(), name)))
	return items


def Done(item):
	# Out of the outbox, at once: never half of it
	from campy import post
	gone = os.path.join(Outbox(), ".{}.done".format(item["id"]))
	try:
		post.ReplaceRetry(item["path"], gone)
	except FileNotFoundError:
		return
	shutil.rmtree(gone, ignore_errors=True)


# ------------------------------------------------------------------ into the shared folder

def Push(now=time.time):
	"""Tries everything that waits, once. False when another campy on this computer is at it just now."""
	from campy import post, session
	if not Waiting():
		return True
	lock = post.CopyLock(Outbox())
	if not lock.Take("storing calibrations in the shared folder", stop=lambda: True):
		return False
	try:
		away = {} # a folder that can't be reached is asked once, not for each calibration
		for item in Waiting():
			to = item["to"]
			try:
				if to in away:
					raise Away(away[to])
				where = Deliver(item)
			except Away as e:
				problem = away[to] = str(e)
			except Exception as e: # whatever it is, it is said, and tried again
				problem = str(e) or type(e).__name__
			else:
				entries = Stored() + [{"kind": item["kind"], "folder": item["folder"], "to": to, "where": where,
					"at": post.Stamp(now()), "own_disk": bool(where) and OwnDisk(to), "noted": item.get("noted", False)}]
				session.WriteJson(LedgerFile(), {"schema": 1, "stored": entries[-KEEP:]})
				Done(item)
				continue
			try:
				session.WriteJson(os.path.join(item["path"], ITEM), dict(item, tried=post.Stamp(now()), problem=problem))
			except OSError:
				pass # taken out meanwhile (Queue), or no room: it still waits, only without why
		return True
	finally:
		lock.Release()


def Deliver(item):
	"""
	The item into its shared folder: [where it is there], for a refused one what says so (Refuse). Raises Away when the folder can't
	be reached, OSError when something else went wrong.
	"""
	from campy import copyqueue
	to = item["to"]
	if not os.path.isdir(to):
		raise Away("there is no such folder: make it, or correct post: store_calibrations: in the config" if
			copyqueue.Creatable(to) else "it can't be reached from this computer (a network share may need opening once in "
			"File Explorer, or signing in)")
	try:
		return [Store(item)] if item["kind"] == "store" else Refuse(item)
	except OSError as e:
		if not os.path.isdir(to):
			raise Away("it went away part way through ({})".format(e))
		raise


def Store(item):
	"""The item's files into a folder of their own in the shared one, whole or not at all: its path."""
	from campy import post
	to, files, n, copied = item["to"], os.path.join(item["path"], "files"), 1, False
	part = os.path.join(to, ".campy-{}.part".format(item["id"])) # the same at every try: what one left is cleared
	try:
		while True:
			dest = os.path.join(to, item["name"] + ("_{}".format(n) if n > 1 else ""))
			if os.path.lexists(dest):
				if item["kind"] == "store" and Sha256(os.path.join(dest, calibrate.CALIBRATION)) == item["calibration_sha256"]:
					return dest # there already
				n += 1
				continue
			if not copied:
				Copy(files, part, to)
				copied = True
			try:
				post.ReplaceRetry(part, dest)
			except OSError:
				if os.path.lexists(dest):
					continue # another computer took the name meanwhile: look at what it put there
				raise
			return dest
	finally:
		shutil.rmtree(part, ignore_errors=True)


def Copy(files, part, to):
	# The files into part, each read back and compared there, and open to everyone the shared folder is open to
	shutil.rmtree(part, ignore_errors=True)
	os.mkdir(part)
	names = sorted(os.listdir(files))
	ok, why, _ = copycheck.CopyFiles(files, part, names)
	if not ok:
		raise OSError(why)
	for name in names:
		Share(os.path.join(part, name), to)
	Share(part, to)


def Share(path, to):
	# path readable and writable by whom the shared folder is, whatever this user's umask (Windows: by inheritance)
	if sys.platform == "win32":
		return
	try:
		mode = stat.S_IMODE(os.stat(to).st_mode)
		os.chmod(path, mode if os.path.isdir(path) else mode & 0o666)
	except OSError:
		pass # a share that keeps no such bits


def Refuse(item):
	"""
	A calibration that isn't good enough, said in the shared folder: every one stored from its recording before is marked,
	or, with none there, a folder of its own says it (item's noted: True). [their folders]. Nothing when a calibration made
	from that recording since is there.
	"""
	from campy import post
	marked, since = [], False
	for name in sorted(os.listdir(item["to"])):
		if name.startswith(".") or item["recorded"] and item["recorded"] not in name:
			continue
		folder = os.path.join(item["to"], name)
		said = ReadJson(os.path.join(folder, STORED))
		if said is None or not SameRecording(said, item):
			continue
		if Later(said.get("made"), item["made"]):
			since = True
			continue
		if not said.get("refused"): # stored.json is written last: cut short, it is all done again
			toml = os.path.join(folder, calibrate.CALIBRATION)
			if os.path.lexists(toml):
				post.ReplaceRetry(toml, os.path.join(folder, REFUSED_TOML))
			summary = ReadJson(os.path.join(folder, calibrate.SUMMARY)) or {}
			for file, content in (
					(calibrate.SUMMARY, dict(summary, ok=False, refused=bool(item.get("refused")), why=item["why"], file=REFUSED_TOML)),
					(REFUSED_TEXT, "Don't use this calibration. When its recording was calibrated again ({}), that {}:\n{}.\n{} is "
					"kept only to look at.\n".format(item["made"], Word(item), item["why"].rstrip("."), REFUSED_TOML)),
					(STORED, dict(said, refused={"at": item["made"], "why": item["why"]}))):
				Write(os.path.join(folder, file), content)
				Share(os.path.join(folder, file), item["to"])
		marked.append(folder)
	if not os.path.isdir(item["to"]): # a share that went away can look like an empty folder
		raise Away("it went away part way through")
	calibrations = [folder for folder in marked if os.path.lexists(os.path.join(folder, REFUSED_TOML))]
	item["noted"] = not calibrations and not since # said in a folder of its own: now, or when it was refused before
	if marked or since:
		return calibrations or marked
	return [Store(item)]


def Later(a, b):
	# Whether ISO time a is after b; not when that can't be told
	try:
		return datetime.fromisoformat(str(a)) > datetime.fromisoformat(str(b))
	except (ValueError, TypeError):
		return False


def OwnDisk(to):
	"""Whether the shared folder is on this computer's own disk: a share's empty mount point, the share not mounted."""
	try:
		return copycheck.SameDisk(Outbox(), to)
	except OSError:
		return False


def Stored():
	"""What was stored from this computer, the oldest first: [{kind, folder, to, where, at, own_disk}]."""
	try:
		entries = (ReadJson(LedgerFile()) or {}).get("stored")
	except OSError:
		entries = None
	return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


# ------------------------------------------------------------------ what calls it, and what is said

def Keep(folder, summary, setting, say=print, wait_s=WAIT_S, now=time.time):
	"""
	The calibration just made in folder (summary: calibrate.Calibrate's, or what it raised) into the shared folder of the
	setting, or, not ok, what says so there (Refuse). Says what became of it (say) and returns it, "" when the setting is off
	or there is nothing to say (Failed). Never raises, and never waits longer than wait_s: what isn't stored by then waits in the outbox.
	"""
	try:
		options = Options(setting)
		if options is None:
			return ""
		if isinstance(summary, Exception):
			summary = Failed(folder, summary)
			if summary is None:
				return ""
		Queue(folder, summary, options, now())
	except Exception as e:
		text = "NOT stored in the shared folder, and it won't be by itself: {}. To store it: campy-calibrate {} " \
			"--store-only".format(e, '"{}"'.format(folder) if " " in str(folder) else folder)
		say(text)
		return text
	enough = threading.Event()

	def push():
		try:
			while not Push(now) and not enough.wait(0.2):
				pass
		except Exception as e: # it waits in the outbox
			print("campy: the shared calibrations folder: {}: {}".format(type(e).__name__, e), file=sys.stderr)
	# A thread that ends with the program: a share that doesn't answer can hold it for minutes
	thread = threading.Thread(target=push, name="campy shared calibrations", daemon=True)
	thread.start()
	thread.join(wait_s)
	enough.set()
	text = Said(folder)
	say(text[:1].upper() + text[1:])
	return text


def Said(folder):
	"""Where the calibration made last in folder is in the shared folder, or that it waits, in words; "" when neither."""
	mine = [i for i in Waiting() if Same(i["folder"], folder)]
	if mine:
		item = mine[-1]
		why = item.get("problem") or "it hasn't answered yet"
		if item["kind"] == "store":
			return "not in the shared folder yet. {}: {}. It waits on this computer, and is stored by itself once that " \
				"works".format(item["to"], why)
		return "not stored in the shared folder, as it isn't good enough. {}: {}. Once that works, it is said there " \
			"too".format(item["to"], why)
	entry = next((e for e in reversed(Stored()) if Same(e["folder"], folder)), None)
	if entry is None:
		return ""
	where = ", ".join(entry["where"])
	if entry["kind"] == "store":
		return "stored in the shared folder too, as {}{}".format(where, OWN_DISK if entry.get("own_disk") else "")
	return "not stored in the shared folder, as it isn't good enough" + ("; {} says so there".format(where) if
		entry.get("noted") else ". The one stored before from this recording is marked as refused there: {}".format(where) if
		where else "")


OWN_DISK = " (which is on this computer's own disk: is the share connected?)"


def InSteps(launcher):
	"""
	A recording's launcher status for the panel's page, with Said after its calibrate step's result: as it is now, so a
	calibration that waited says so until it is stored. A copy; launcher itself when there is nothing to say.
	"""
	step = ((launcher or {}).get("post") or {}).get("calibrate") or {}
	text = Said(launcher["folder"]) if step.get("state") in ("done", "failed") and launcher.get("folder") else ""
	if not text:
		return launcher
	step = dict(step, message="{}; {}".format(step.get("message") or "", text))
	return dict(launcher, post=dict(launcher["post"], calibrate=step))


def Lines(setting):
	"""The panel's check lines, [(level, text)]: what waits, for each shared folder; else, with the setting on, where the
	next one goes and which was the last."""
	lines, waiting = [], Waiting()
	for to in sorted({i["to"] for i in waiting}):
		items = [i for i in waiting if i["to"] == to]
		store = [i["name"] for i in items if i["kind"] == "store"]
		marks = len(items) - len(store)
		what = " and ".join(t for t in ("{} to be stored ({})".format(Count(len(store), "calibration"), ", ".join(store[:3]) + (
			", ..." if len(store) > 3 else "")) if store else "", "{} to be said there".format(Count(marks, "refusal")) if marks
			else "") if t)
		why = next((i["problem"] for i in items if i.get("problem")), None) or "it hasn't answered yet"
		lines.append(("warn", "Shared calibrations: {}, since {}. {}: {}. campy tries again by itself every {:.0f} min while "
			"this panel is open; recording and live tracking don't wait for it".format(what, calibrate.When(items[0][
			"queued"]), to, why, RETRY_S / 60)))
	try:
		options = Options(setting)
	except ValueError:
		options = None # the config's own check has said so
	if lines or options is None:
		return lines
	last = next((e for e in reversed(Stored()) if e["kind"] == "store" and e["to"] == options["to"]), None)
	text = "Shared calibrations: each new one is stored in {} too".format(options["to"])
	if last is None:
		return [("ok", text)]
	text += ". The last: {}, {}".format(os.path.basename(last["where"][0]), calibrate.When(last["at"]))
	return [("warn", text + OWN_DISK) if last.get("own_disk") else ("ok", text)]


def Count(n, what):
	return "1 {} waits".format(what) if n == 1 else "{} {}s wait".format(n, what)


def Due(now):
	"""Whether anything in the outbox is to be tried again now."""
	for item in Waiting():
		try:
			tried = datetime.fromisoformat(item["tried"]).timestamp()
		except (KeyError, TypeError, ValueError):
			return True # never tried
		if abs(now - tried) >= RETRY_S: # (a clock set back: not days without a try)
			return True
	return False


class Watch:
	"""The panel's: what waits is tried again every RETRY_S, in a thread of its own, while the panel is open."""

	def __init__(self, now=time.time):
		self.now, self.stopped = now, threading.Event()

	def Start(self):
		threading.Thread(target=self.Run, name="campy shared calibrations", daemon=True).start()
		return self

	def Stop(self):
		self.stopped.set() # not waited for: a share that doesn't answer never keeps the panel open

	def Run(self):
		while True:
			try:
				self.Step()
			except Exception: # never the panel's trouble
				pass
			if self.stopped.wait(LOOK_S):
				return

	def Step(self):
		return Push(self.now) if Due(self.now()) else None


def ByHand(folder, setting, summary=None):
	"""
	campy-calibrate's: summary, just made, or (None, --store-only) the calibration that is in folder already. Whether it is
	stored, or waits to be.
	"""
	folder = os.path.abspath(folder)
	if not setting:
		print("Not stored in a shared folder: this recording's config names none (post: store_calibrations:). To store it: "
			"--store-only --store <the shared folder>")
		return False
	if summary is None:
		try:
			summary = ReadJson(os.path.join(folder, calibrate.SUMMARY))
		except OSError as e:
			print("{} can't be read: {}".format(calibrate.SUMMARY, e), file=sys.stderr)
			return False
		if summary is None:
			print("{} has no {}: campy-calibrate makes it".format(folder, calibrate.SUMMARY), file=sys.stderr)
			return False
	text = Keep(folder, summary, setting, wait_s=HAND_WAIT_S)
	return summary.get("ok") is True and not text.startswith("NOT ")
