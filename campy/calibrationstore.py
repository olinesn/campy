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

  recording/       the calibration recording itself: its videos, its frames'
                   times and how it was recorded (RecordingFiles), to calibrate
                   it again from as calibrat3 and campy improve. Once for each
                   recording: stored.json's videos names the folder it is in

No cage: it is made later, and can be drawn again at any time, so a copy here
would grow old without a word. What is stored never changes, but for one thing:
a calibration refused after it was stored.

Calibrated again. campy-calibrate <a folder in the shared one> --calibrat3 ...
takes its recording from there (Again), works on a copy of it on this computer,
and stores what comes out beside the one that is there, as another (<name>_2),
made later: a rig's newest is the latest recorded, then the latest made. One that
is refused then takes nothing away: where a good one of that recording is there,
nothing changes. A recording from before campy judged calibrations goes in with
--store-only too, not as a good one (NOT_CHECKED.txt) until it is calibrated.

Which are good enough is campy-calibrate's to say, its summary's "ok" (for one
made before it refused any, calibrate.OverLimit): one that isn't ok (refused, or a
camera missing) is not stored, nor is one that couldn't be made. But that is not
kept quiet, or whoever takes a rig's newest calibration from here would take an
older one without knowing (Refuse). When the same recording was calibrated before, and that one stored,
the stored one is marked: its calibration.toml is renamed
calibration.refused.toml, its summary says ok: false and why, REFUSED.txt says
it in words, and stored.json's refused has when and why. When none was stored,
a folder of its own says the same, with the recording and no calibration in it. So a program reads
one thing, the summary's ok, and one that doesn't finds no calibration.toml.

Never over another. The same calibration again (the same calibration.toml) is
found there and left. Another one of the same name (the same recording
calibrated again, two rigs of one name) goes beside it: <name>_2, _3, ...

Never half there. The files are first written into a folder whose name starts
with a dot (.campy-<id>.part), each read back and compared (copycheck.CopyFiles),
and that folder then gets its name in one step.

The share away. A calibration is first put into this computer's outbox
(~/.campy/status/calibrations-waiting: copies of these files, the videos linked
where the disk is the same, so the recording can be moved or deleted meanwhile;
with no room for the videos it goes without them, and says so), then stored from there by a thread
of its own, one for each shared folder. Whoever made the calibration waits for it
at most WAIT_S. What couldn't be stored stays in the outbox, and is tried again
every RETRY_S while the panel is open (Watch), and whenever a calibration is made
here. The panel says what waits, and why (Lines). One campy at a time stores into a
shared folder (post.CopyLock), so nothing is stored twice.

Which folder, and is it there? campy keeps a note of every shared folder that it has
found once (Known, in LEDGER). What waits for one of those waits for that one, however
long it is away and whatever the config names meanwhile, also after the lab moved to a
new server (the owner's choice, 1 January 2027): campy can't know that the old one is
gone for good. A person can, and then sends what waits to the new one (MoveWaiting, a
command that the panel's line gives). Only a folder that it has never found can be a
mistyped address, or one that was found only on this computer's own disk and is gone
from there (Free): what waits for one goes to the folder that the panel's config names
by now, if that one is there. But never a refusal of what is stored in it (bound).

A share that isn't connected can leave its empty folder behind, on this computer's
own disk (OwnDisk). The first calibration stored into one is stored, and that is
said. A refusal waits instead (the owner's choice, 1 January 2027): what it is about can
be in the share, and would stay good there. Once a folder was found, the note says which
one is the shared one, and another in its place is not taken for it (NotTheOne).

Every step here was attacked before it was merged: tests/test_calibrationstore_breaks.py.
"""

import errno, hashlib, ntpath, os, platform, posixpath, re, shlex, shutil, stat, sys, tempfile, threading, time, uuid
from datetime import datetime

import yaml

from campy import calibrate, copycheck, newfiles, strictjson

STORED = "stored.json"
REFUSED_TEXT, UNCHECKED_TEXT = "REFUSED.txt", "NOT_CHECKED.txt"
RECORDING = "recording" # in a stored calibration's folder: its recording
# Of a recording's files, these (by extension) and the calibration videos are what calibrating it again can need
RECORDING_KINDS = (".json", ".csv", ".npy", ".toml", ".txt", ".out")
NOT_RECORDING = ("logs", "matched", "audio") # its folders without any
RESULTS = (calibrate.CALIBRATION, calibrate.SUMMARY, calibrate.SET_ASIDE, newfiles.COVERAGE, "launcher.json") # nor these files
KEEP_FREE = 2e9 # bytes left free on this computer's own disk when videos wait there
FILES = (calibrate.CALIBRATION, calibrate.BOARD, calibrate.SUMMARY, newfiles.COVERAGE)
NEEDED = (calibrate.CALIBRATION, calibrate.SUMMARY)
OUTBOX, LEDGER = "calibrations-waiting", "calibrations-stored.json"
ITEM, TRIED = "item.json", "tried.json" # in the outbox: what is to be stored, written once; and its last try
KEEP = 200 # what was stored from this computer, the last so many (LEDGER): what the panel says
WAIT_S = 10.0 # how long the step after a recording waits for the shared folder, at most
NOTE_S = 30.0 # how long a note of what was stored waits for another one, being written just then
HAND_WAIT_S = 60.0 # and campy-calibrate by hand, where nothing else waits
RETRY_S = 300.0 # what waits is tried again this often while the panel is open
LOOK_S = 15.0 # how often the panel looks whether anything is due
STAMP = re.compile(r"(\d{4})-?(\d\d)-?(\d\d)_(\d\d)-?(\d\d)-?(\d\d)") # 2026-12-29_14-30-05, and before 20261229_143005


class Away(Exception):
	"""The shared folder can't be reached now. mistyped: there is surely no such folder, nor a share away (Free)."""

	def __init__(self, text, mistyped=False):
		super().__init__(text)
		self.mistyped = mistyped


# ------------------------------------------------------------------ the setting

def Options(value, live=None):
	"""
	post: store_calibrations: as {to, rig}, or None when it is off. live: the config's live: calibration:, which must not
	be the same folder. ValueError says what is wrong (value itself, when it is one: a setting that couldn't be read).
	"""
	from campy import post
	if isinstance(value, ValueError):
		raise value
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


def SettingOf(folder, to=None, rig=None):
	"""
	post: store_calibrations: of the config that recorded folder (logs/session-config.yaml), or None. to: that folder in its
	place, with the config's name for the rig (or rig), so that the same calibration gets the same name. Read by itself, not as a whole
	config: on another computer than the rig, that is refused for files that are only there. ValueError when it can't be read.
	"""
	if to is not None:
		if to and rig:
			return {"to": to, "rig": rig}
		try:
			return {"to": to, "rig": (Options(SettingOf(folder)) or {}).get("rig")} if to else None
		except ValueError:
			return to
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
	"""A dict as JSON, else text: whole or not at all, and on the disk (a power cut). Raises OSError when it can't be."""
	from campy import post
	tmp = "{}.{}-{}.tmp".format(path, os.getpid(), threading.get_ident())
	try:
		with open(tmp, "w", encoding="utf-8") as f:
			if isinstance(content, dict):
				strictjson.dump(content, f, indent=1)
			else:
				f.write(content)
			f.flush()
			os.fsync(f.fileno())
		post.ReplaceRetry(tmp, path)
	except BaseException:
		try:
			os.remove(tmp)
		except OSError:
			pass
		raise


def Sha256(path):
	# None: no such file
	try:
		with open(path, "rb") as f:
			return hashlib.file_digest(f, "sha256").hexdigest()
	except (FileNotFoundError, NotADirectoryError):
		return None


def Digest(content):
	return hashlib.sha256(strictjson.dumps(content, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def Outbox():
	from campy import session
	return os.path.join(session.StatusDir(), OUTBOX)


def LedgerFile():
	from campy import session
	return os.path.join(session.StatusDir(), LEDGER)


def Same(a, b):
	return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


# ------------------------------------------------------------------ which recording, and what is said of it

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
	recorded = "{}-{}-{}_{}-{}-{}".format(*at.groups()) if at else NameStamp(written.get("start") if isinstance(written, dict) else None)
	times = summary.get("frame_times_sha256")
	cameras = list(times) if isinstance(times, dict) else list(calibrate.CalibrationVideos(folder))
	if not cameras or not all(os.path.isfile(os.path.join(folder, c, "frametimes.npy")) for c in cameras):
		times = None # not told apart by them: no frame times to go by
	elif not isinstance(times, dict):
		times = FrameTimes(folder, cameras)
	return {"rig": Clean(rig or (host.get("name") if isinstance(host, dict) else None) or platform.node()) or "rig",
		"recording": name, "recorded": recorded, "frame_times_sha256": times}


def RecordingFiles(folder):
	"""
	What calibrating the recording in folder again can need: {its path in the recording: the file}. The cameras' calibration
	videos, their frames' times, how it was recorded and triggered, the board; not what was made of it.
	"""
	from campy import boardcoverage
	files = {"/".join(os.path.relpath(path, folder).split(os.sep)): path for path in calibrate.CalibrationVideos(folder).values()}
	for root, folders, names in os.walk(folder):
		folders[:] = [f for f in folders if not f.startswith(".") and not f.startswith(NOT_RECORDING)]
		for name in names:
			if name.lower().endswith(RECORDING_KINDS) and not (name in RESULTS or name.startswith((".", "campy-live",
					"calibration.refused", "calibration.earlier"))):
				path = os.path.join(root, name)
				files["/".join(os.path.relpath(path, folder).split(os.sep))] = path
	if calibrate.BOARD not in files: # sleap-anipose's name for it
		boards = [n for n in files if "/" not in n and n.lower().startswith("charuco") and n.endswith(".toml")]
		try:
			if len(boards) == 1 and boardcoverage.ReadBoard(files[boards[0]]):
				files[calibrate.BOARD] = files[boards[0]]
		except boardcoverage.BoardError:
			pass
	return files


def Unchecked(folder):
	"""The summary of a calibration recording that campy never calibrated, for Keep: what is there may be good, but campy
	doesn't know."""
	made = os.path.isfile(os.path.join(folder, calibrate.CALIBRATION))
	return {"schema": 1, "made": calibrate.Stamp(), "ok": False, "refused": False, "judged": False, "cameras": {n: {} for n in
		calibrate.CalibrationVideos(folder)}, "why": "campy has not checked it: {}".format("its calibration was made before "
		"campy judged any, or by another program" if made else "it was never calibrated")}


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


def RecordingId(item):
	# SameRecording's, in a few characters (the ledger's)
	return Digest(item["frame_times_sha256"] or [item[k] for k in ("recording", "recorded", "rig")])


def Later(a, b):
	# Whether ISO time a is after b; not when that can't be told
	try:
		return datetime.fromisoformat(str(a)) > datetime.fromisoformat(str(b))
	except (ValueError, TypeError):
		return False


def Failed(folder, why):
	"""
	The summary of a calibration that couldn't be made (calibrate.Calibrate raised why), for Keep; None when that says nothing
	of this recording: it isn't a calibration recording, or a good calibration made from it before is there still.
	"""
	if calibrate.Stands(folder) or not calibrate.CalibrationVideos(folder):
		return None
	return {"schema": 1, "made": calibrate.Stamp(), "ok": False, "refused": False, "why": str(why) or type(why).__name__,
		"cameras": {}}


def Word(item):
	return "was refused" if item.get("refused") else "failed"


# ------------------------------------------------------------------ the outbox

def Queue(folder, summary, options, now, recording=True):
	"""
	The calibration in folder into the outbox, to be stored; or, when its summary says it isn't ok, what says so (Refuse), for
	the shared folder and any other this recording's was stored in before. [the items]; none with the setting off (options
	None) and nothing stored before. recording: with the recording itself, to calibrate it again from. Raises OSError or
	ValueError when it can't be put there.
	"""
	from campy import post
	folder = os.path.abspath(folder)
	about = dict(Recording(folder, summary, (options or {}).get("rig")), schema=1, folder=folder,
		made=summary.get("made") or post.Stamp(now), queued=post.Stamp(now), calibration_sha256=None)
	about["name"] = "{}_{}".format(about["rig"], about["recorded"] or NameStamp(about["made"]) or NameStamp(post.Stamp(now)))
	stored = {"schema": 1, "what": "A camera calibration, stored by campy (docs/calibration.md)", "rig": about["rig"],
		"recording": about["recording"], "recorded": about["recorded"], "made": about["made"],
		"cameras": sorted(summary.get("cameras") or {}), "frame_times_sha256": about["frame_times_sha256"],
		"calibration_sha256": None, "refused": None, "videos": None}
	waiting, videos = Waiting(), RecordingFiles(folder) if recording else {}
	if summary.get("ok") is True:
		if options is None:
			return []
		missing = [n for n in NEEDED if not os.path.isfile(os.path.join(folder, n))]
		if missing:
			raise ValueError("{} has no {}".format(folder, " and no ".join(missing)))
		sha = Sha256(os.path.join(folder, calibrate.CALIBRATION))
		same = [i for i in waiting if i["kind"] == "store" and i["calibration_sha256"] == sha and Same(i["to"], options["to"])]
		for other in same: # (what waits for another folder goes on waiting for that one)
			if Intact(other) and not Later(about["made"], other["made"]):
				return [other] # waiting already
		for other in same: # made again since, with the same result: as of now, or a refusal made between would keep it out
			about["queued"] = other["queued"]
			if Intact(other): # its recording too, should that be gone from folder by now
				videos = {**videos, **{n[len(RECORDING) + 1:]: os.path.join(other["path"], "files", *n.split("/")) for n in
					other["files"] if n.startswith(RECORDING + "/")}}
		items = [Put(dict(about, kind="store", to=options["to"], calibration_sha256=sha), {n: os.path.join(folder, n) for n in
			FILES if os.path.isfile(os.path.join(folder, n))}, {STORED: dict(stored, calibration_sha256=sha)}, now, videos)]
		gone = same # damaged, or older
	elif summary.get("judged") is False:
		about.update(why=summary["why"], refused=False, judged=False)
		old = os.path.join(folder, calibrate.CALIBRATION)
		items = [Put(dict(about, kind="refuse", to=options["to"]), {calibrate.EARLIER: old} if os.path.isfile(old) else {}, {
			calibrate.SUMMARY: summary, STORED: stored, UNCHECKED_TEXT: "Not known to be good: {}.\n{}To calibrate the recording: "
			"campy-calibrate <this folder> --calibrat3 <calibrat3's folder>. What comes out is stored beside this one.\n".format(
			about["why"], "{} is what was there. ".format(calibrate.EARLIER) if os.path.isfile(old) else "")}, now, videos)] if \
			options else []
		gone = [i for i in waiting if i.get("judged") is False and SameRecording(i, about) and Same(i["to"], options["to"])] if \
			items else []
	else:
		about.update(why=str(summary.get("why") or "campy-calibrate doesn't say why"), refused=bool(summary.get("refused")))
		said = {calibrate.SUMMARY: dict(summary, ok=False, refused=about["refused"], why=about["why"], file=None),
			STORED: dict(stored, refused={"at": about["made"], "why": about["why"]}), REFUSED_TEXT: "There is no calibration here: "
			"the one of this recording ({}) {}:\n{}.\nThis rig's older ones may not hold any more: record the calibration again, "
			"or choose an older one knowingly.\n".format(about["made"], Word(about), about["why"].rstrip("."))}
		targets, bound = [options["to"]] if options else [], [] # bound: what is refused is in those: nowhere else is it to be marked
		for to in [e["to"] for e in Stored() if e["kind"] == "store" and e.get("recording") == RecordingId(about)] + [i["to"] for i in
				waiting if i["kind"] == "store" and i["reached"] and SameRecording(i, about)]: # (it can be there, when noting that failed)
			bound.append(to)
			if not any(Same(to, t) for t in targets):
				targets.append(to)
		items = [Put(dict(about, kind="refuse", to=to, bound=any(Same(to, b) for b in bound)), {}, said, now, videos) for to in targets]
		# Not stored yet: then never. (A better one made since is.) And an earlier refusal that waits is this one now
		gone = [i for i in waiting if SameRecording(i, about) and not Later(i["made"], about["made"]) and (i["kind"] == "store" or
			any(Same(i["to"], t) for t in targets))]
	for other in gone:
		Done(other)
	return items


def Put(item, files, made, now, recording=()):
	"""
	Into the outbox whole: written beside its place, then moved there. files: {name: the file to copy}; made: {name: what to
	write}; recording: RecordingFiles, left out, and said (without), when there is no room for them. Its id sorts by time.
	"""
	item["id"] = "{:015d}-{}".format(int(now * 1000), uuid.uuid4().hex[:12])
	part = os.path.join(Outbox(), ".{}.part".format(item["id"]))
	os.makedirs(os.path.join(part, "files"))
	try:
		for name, source in files.items():
			Take(source, os.path.join(part, "files", name))
		try:
			for name, source in dict(recording).items():
				Take(source, os.path.join(part, "files", RECORDING, *name.split("/")), link=name.lower().endswith(VIDEOS))
		except OSError as e:
			shutil.rmtree(os.path.join(part, "files", RECORDING), ignore_errors=True)
			recording, item["without"] = {}, str(e)
		for name, content in made.items():
			Write(os.path.join(part, "files", name), content)
		item["files"] = {n: Sha256(os.path.join(part, "files", *n.split("/"))) for n in sorted([*files, *made, *(RECORDING + "/" +
			n for n in recording)])}
		if item["calibration_sha256"] not in (None, item["files"].get(calibrate.CALIBRATION)):
			raise OSError("{} changed while it was copied".format(calibrate.CALIBRATION))
		Write(os.path.join(part, ITEM), item)
		os.replace(part, os.path.join(Outbox(), item["id"]))
	except BaseException:
		shutil.rmtree(part, ignore_errors=True)
		raise
	return dict(item, path=os.path.join(Outbox(), item["id"]))


VIDEOS = (".mp4", ".mov", ".m4v")


def Take(source, dest, link=False):
	# A copy on the disk (a power cut); link: a link where the disk is the same, which takes no room, for what is never written
	# to again
	os.makedirs(os.path.dirname(dest), exist_ok=True)
	if link:
		try:
			return os.link(source, dest)
		except OSError:
			free, size = shutil.disk_usage(os.path.dirname(dest)).free, os.path.getsize(source)
			if free - size < KEEP_FREE:
				raise OSError("there is no room for its videos on this computer ({:.1f} GB free)".format(free / 1e9))
	shutil.copyfile(source, dest)
	with open(dest, "r+b") as f:
		os.fsync(f.fileno())


def Names():
	try:
		return sorted(n for n in os.listdir(Outbox()) if not n.startswith("."))
	except OSError:
		return []


TRY = ("tried", "problem", "copying", "mistyped") # what TRIED says of an item
REACHED = "reached" # an empty file of an item's: its folder was there at some try, so that it can be in there though that wasn't noted


def Waiting():
	"""What is in the outbox, the oldest first: each its ITEM, with its last try (tried, problem) and its path there."""
	items = []
	for name in Names():
		path = os.path.join(Outbox(), name)
		try:
			item = ReadJson(os.path.join(path, ITEM))
			tried = ReadJson(os.path.join(path, TRIED)) or {}
		except OSError:
			continue # being taken out just now
		if item is not None:
			items.append(dict(item, path=path, reached=os.path.exists(os.path.join(path, REACHED)), **{k: tried.get(k) for k in TRY}))
	return items


def Damaged():
	"""What is in the outbox and can't be read (a power cut): [its path]."""
	damaged = []
	for name in Names():
		path = os.path.join(Outbox(), name)
		try:
			if ReadJson(os.path.join(path, ITEM)) is None and os.path.isdir(path):
				damaged.append(path)
		except OSError:
			pass
	return damaged


def Intact(item):
	return all(Sha256(os.path.join(item["path"], "files", *name.split("/"))) == sha for name, sha in item["files"].items())


def Done(item):
	# Out of the outbox, at once: never half of it
	from campy import post
	gone = os.path.join(Outbox(), ".{}.done".format(item["id"]))
	try:
		post.ReplaceRetry(item["path"], gone)
	except FileNotFoundError:
		return
	for name in os.listdir(Outbox()): # and any whose video another program had open then
		if name.endswith(".done"):
			shutil.rmtree(os.path.join(Outbox(), name), ignore_errors=True)


def Ledger():
	"""LEDGER's content: {stored: Stored's, found: {a shared folder (Key): Known's}}. Raises OSError when it can't be read."""
	said = ReadJson(LedgerFile()) or {}
	stored, found = said.get("stored"), said.get("found")
	return {"schema": 1, "stored": [e for e in stored if isinstance(e, dict)] if isinstance(stored, list) else [],
		"found": {k: v for k, v in found.items() if isinstance(v, dict)} if isinstance(found, dict) else {}}


def Stored():
	"""
	What was stored from this computer, the oldest first: [{kind, folder, recording (RecordingId), calibration_sha256, to,
	where, noted, at, own_disk}].
	"""
	try:
		return Ledger()["stored"]
	except OSError:
		return []


def Record(entry=None, found=None):
	"""Into the ledger: what was just stored; found: {Key: Known's} of a shared folder."""
	from campy import post
	lock = post.CopyLock(LedgerFile() + ".notes") # (no such file: a lock is named by its file's id, and the ledger is a new one each time)
	until = time.monotonic() + NOTE_S
	if not lock.Take("noting a stored calibration", stop=lambda: time.monotonic() > until): # (held for a moment only)
		raise OSError("another campy on this computer doesn't finish noting what it stored")
	try:
		ledger = Ledger() # (one that can't be read is never written over)
		ledger["stored"] = (ledger["stored"] + ([entry] if entry else []))[-KEEP:]
		ledger["found"].update(found or {})
		Write(LedgerFile(), ledger)
	finally:
		lock.Release()


# ------------------------------------------------------------------ which folder is the shared one

def Key(to):
	return os.path.normcase(os.path.abspath(to))


def Known(to):
	"""
	What this computer noted of the shared folder to when it last found it (Seen), and elsewhere when it ever was. None: never
	found, as far as is known.
	"""
	ledger = Ledger()
	if Key(to) in ledger["found"]:
		return ledger["found"][Key(to)]
	before = [e for e in ledger["stored"] if Same(e["to"], to)] # stored there by a campy that kept no such notes yet
	return {"elsewhere": any(not e.get("own_disk", True) for e in before)} if before else None


def Free(to):
	"""
	Whether what waits for the shared folder to, which isn't there, needn't wait for that one: it was never found. Or it was found
	on this computer's own disk only, which is never away, and is gone from there: a wrong one that happened to exist, say.
	"""
	try:
		known = Known(to)
	except OSError: # then it isn't known: it may be away
		return False
	return known is None or not known.get("elsewhere") and Nowhere(to)


def Nowhere(to):
	# Whether there is surely no such folder: the one that it would be in is there, with something in it (an empty one can be a
	# share's that isn't connected)
	from campy import copyqueue
	return copyqueue.Creatable(to) and Holds(os.path.dirname(to.rstrip("\\/")))


def Holds(folder):
	# Whether there is anything in it, as far as can be seen
	try:
		return bool(os.listdir(folder))
	except OSError:
		return False


def Seen(to, own):
	"""
	What tells the folder to from another in its place: {elsewhere: it is on another disk than this computer's own (own: OwnDisk);
	disk, id: its disk's number and its own there; mount: a share or a disk is connected right there}.
	"""
	try:
		said = os.stat(to)
		return {"elsewhere": not own, "disk": said.st_dev, "id": said.st_ino, "mount": os.path.ismount(os.path.realpath(to))}
	except OSError:
		return {"elsewhere": not own}


def Note(to, own):
	"""Notes that the shared folder to was found. own: on this computer's own disk."""
	try:
		was, known = Known(to), Seen(to, own)
		known["elsewhere"] = known["elsewhere"] or bool(was and was.get("elsewhere"))
		if known != was:
			Record(found={Key(to): known})
	except OSError:
		pass # this computer's own disk is full, say: that keeps nothing from the shared folder


def NotTheOne(item, own):
	"""
	Whether the folder that is there isn't the item's shared folder, but what is left in its place when its share isn't connected.
	By the note of when it was found: a share was connected right there, or it was on another disk than this computer's own, and
	now neither is so. Or it was another folder, and this one is empty, though campy stored in it: on this computer's own disk,
	where a person can have made it again, this very recording's calibration.
	"""
	to, known = item["to"], Known(item["to"])
	if known is None:
		return False
	now = Seen(to, own)
	if now.get("mount"): # one is connected right there: a new server's too
		return False
	if known.get("elsewhere") and own or known.get("mount"):
		return True
	another = known.get("id") != now.get("id") or known.get("elsewhere") and known.get("disk") != now.get("disk")
	return bool(another) and not os.listdir(to) and any(e["kind"] == "store" and Same(e["to"], to) and (known.get("elsewhere") or
		e.get("recording") == RecordingId(item)) for e in Stored())


# ------------------------------------------------------------------ into the shared folder

def Push(now=time.time, instead=None):
	"""Tries everything that waits, once, one shared folder after another (PushTo). Whether all of it could be tried."""
	return all([PushTo(to, now, instead) for to in sorted({i["to"] for i in Waiting()})])


def PushTo(to, now=time.time, instead=None, decided=False):
	"""
	Tries what waits for the shared folder to, once. False when another campy on this computer is at it just now. instead: the
	folder the panel's config names now: when to isn't there and needn't be waited for (Free), and that one is, it all goes to
	that one. decided: a person said that it does, whatever is there (MoveWaiting).
	"""
	from campy import post
	lock, moved = post.CopyLock(os.path.join(Outbox(), Digest(to))), False # one for each folder: one that hangs holds up no other
	if not lock.Take("storing calibrations in the shared folder", stop=lambda: True):
		return False
	try:
		if instead and not Same(instead, to) and (decided or not os.path.isdir(to) and os.path.isdir(instead) and Free(to)):
			for item in Waiting():
				if item["to"] == to and (decided or not item.get("bound")):
					moved = True
					Write(os.path.join(item["path"], ITEM), dict({k: v for k, v in item.items() if k not in ("path", "reached", *TRY)},
						to=instead, bound=False))
					if item["reached"]: # that was the other folder
						os.remove(os.path.join(item["path"], REACHED))
		away = None # a folder that can't be reached is asked once, not for each calibration
		for item in Waiting():
			if item["to"] != to:
				continue
			try:
				if away:
					raise away
				where = Deliver(item, now)
				Record({"kind": item["kind"], "folder": item["folder"], "recording": RecordingId(item), "calibration_sha256":
					item["calibration_sha256"], "to": to, "where": where, "noted": item.get("noted", False), "judged": item.get("judged", True),
					"without": item.get("without"), "closed": item.get("closed"), "at": post.Stamp(now()),
					"own_disk": OwnDisk(to)})
				Done(item)
				continue
			except Away as e:
				problem, away = str(e), e
			except Exception as e: # whatever it is, it is said, and tried again
				problem = str(e) or type(e).__name__
			try:
				Write(os.path.join(item["path"], TRIED), {"tried": post.Stamp(now()), "problem": problem, "mistyped": bool(away and
					away.mistyped)})
			except OSError:
				pass # taken out meanwhile (Queue), or no room: it still waits, only without why
	finally:
		lock.Release()
	return PushTo(instead, now) if moved else True


def Deliver(item, now=time.time):
	"""
	The item into its shared folder: [where it is there], for a refused one what says so (Refuse). Raises Away when the folder
	can't be reached, OSError when something else went wrong.
	"""
	from campy import copyqueue, post
	to = item["to"]
	if not os.path.isdir(to):
		there, known = copyqueue.Creatable(to), Known(to) # there: the folder that it would be in
		if there and not (known and known.get("elsewhere")):
			raise Away("there is no such folder: make it, or correct post: store_calibrations: in the config. (For what waits already, by "
				"hand: {})".format(MoveCommand(to, "<the right one>")), mistyped=Nowhere(to))
		raise Away("it isn't there any more: is the share connected?" if there else "it can't be reached from this computer (a "
			"network share may need opening once in File Explorer, or signing in)")
	own = OwnDisk(to)
	if own and item["kind"] == "refuse" and item.get("judged", True) and Known(to) is None and not os.listdir(to):
		raise OSError("nothing was ever stored in that folder from here, and it is empty and on this computer's own disk: is the share "
			"connected? If it is the shared folder all the same: {}".format(MoveCommand(to, to)))
	if NotTheOne(item, own): # (Away: for all that waits for it. Else only this one is in doubt, and holds up no other)
		raise (Away if Known(to).get("elsewhere") else OSError)("the share isn't connected: the folder that is there is another one, on this computer. If that is the "
			"right one all the same (made again there, or moved there for good): {}".format(MoveCommand(to, to)))
	Note(to, own)
	if not Intact(item):
		raise OSError("what this computer kept of it is damaged (a power cut?). Store it again: campy-calibrate {} "
			"--store-only".format(Quoted(item["folder"])))
	try: # noted before anything is put there: a refusal later has to know where to mark it
		with open(os.path.join(item["path"], REACHED), "w"):
			pass
		Write(os.path.join(item["path"], TRIED), {"tried": post.Stamp(now()), "problem": None, "copying": True})
	except OSError:
		pass # this computer's disk is full, say: that keeps nothing from the shared folder
	try:
		return Store(item) if item["kind"] == "store" else Refuse(item)
	except OSError as e:
		if not os.path.isdir(to):
			raise Away("it went away part way through ({})".format(e))
		raise


def OfRecording(item):
	"""
	What is in the shared folder of the item's recording: [(folder, its stored.json)]; and the names of the folders there that
	this user may not open. Known by its frames' times, whatever it is called by now, there or where it was recorded; one without
	those, by its name, among the folders with its date and time.
	"""
	found, closed = [], []
	for name in sorted(os.listdir(item["to"])):
		if name.startswith(".") or not item["frame_times_sha256"] and item["recorded"] and item["recorded"] not in name:
			continue
		folder = os.path.join(item["to"], name)
		try:
			said = ReadJson(os.path.join(folder, STORED))
		except OSError as e: # a colleague's own, the disk's lost+found, a link to itself: no reason to give up on the others
			if not isinstance(e, PermissionError) and e.errno != errno.ELOOP:
				raise
			closed.append(name)
			continue
		if said is not None and SameRecording(said, item):
			found.append((folder, said))
	if not os.path.isdir(item["to"]): # a share that went away can look like an empty folder
		raise Away("it went away part way through")
	return found, closed


def MayBeIts(item, closed):
	"""OSError when a folder that can't be opened (OfRecording's closed) has the recording's date and time: it may be of it."""
	those = [name for name in closed if item["recorded"] and item["recorded"] in name]
	if those:
		raise OSError("this user may not open {} there, which may be this recording's".format(" and ".join(those)))


def Store(item):
	"""
	A calibration, stored: [its folder]. Not when it is there already, nor when it was refused since, on another computer
	while it waited here: then where that is said, and the item is a refused one.
	"""
	there, closed = OfRecording(item)
	MayBeIts(item, closed)
	holder = Holder(there)
	for folder, said in there:
		if isinstance(said.get("refused"), dict) and Later(said["refused"].get("at"), item["made"]):
			item.update(kind="refuse", noted=True)
			return [folder]
	for folder, said in there:
		if Sha256(os.path.join(folder, calibrate.CALIBRATION)) == item["calibration_sha256"]:
			if not holder:
				AddRecording(item, folder)
			return [folder]
	return [Place(item, holder)]


def Holder(there):
	# The one of these folders (OfRecording's) that has the recording, or None
	return next((folder for folder, _ in there if os.path.isdir(os.path.join(folder, RECORDING))), None)


def AddRecording(item, folder):
	"""The recording into a calibration's folder that is there without it (there was no room for it then), whole or not at all."""
	from campy import post
	names = [n for n in item["files"] if n.startswith(RECORDING + "/")]
	if not names:
		return
	part = os.path.join(item["to"], ".campy-{}.part".format(item["id"]))
	try:
		Copy(os.path.join(item["path"], "files"), part, item["to"], names)
		post.ReplaceRetry(os.path.join(part, RECORDING), os.path.join(folder, RECORDING))
	finally:
		shutil.rmtree(part, ignore_errors=True)
	said = ReadJson(os.path.join(folder, STORED)) or {}
	Write(os.path.join(folder, STORED), dict(said, videos=os.path.basename(folder)))
	Share(os.path.join(folder, STORED), item["to"])


def Place(item, holder=None):
	"""
	The item's files into a folder of their own in the shared one, whole or not at all: its path. holder: the folder there
	that has its recording already: then without it.
	"""
	from campy import post
	to, files, n, copied = item["to"], os.path.join(item["path"], "files"), 1, False
	part = os.path.join(to, ".campy-{}.part".format(item["id"])) # the same at every try: what one left is cleared
	names = [n for n in item["files"] if not (holder and n.startswith(RECORDING + "/"))]
	own = any(n.startswith(RECORDING + "/") for n in names)
	try:
		while True:
			dest = os.path.join(to, item["name"] + ("_{}".format(n) if n > 1 else ""))
			if os.path.lexists(dest):
				if item["kind"] == "store" and Sha256(os.path.join(dest, calibrate.CALIBRATION)) == item["calibration_sha256"]:
					return dest # there already
				n += 1
				continue
			if not copied:
				Copy(files, part, to, names)
				copied = True
			said = ReadJson(os.path.join(part, STORED))
			Write(os.path.join(part, STORED), dict(said, videos=os.path.basename(holder or dest) if holder or own else None))
			Share(os.path.join(part, STORED), to)
			try:
				post.ReplaceRetry(part, dest)
			except OSError:
				if os.path.lexists(dest):
					continue # another computer took the name meanwhile: look at what it put there
				raise
			return dest
	finally:
		shutil.rmtree(part, ignore_errors=True)


def Copy(files, part, to, names):
	# These files into part, each read back and compared there, and open to everyone the shared folder is open to
	shutil.rmtree(part, ignore_errors=True)
	os.mkdir(part)
	ok, why, _ = copycheck.CopyFiles(files, part, sorted(names))
	if not ok:
		raise OSError(why)
	for root, _, inside in os.walk(part):
		for path in [root] + [os.path.join(root, name) for name in inside]:
			Share(path, to)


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
	or, with none there, a folder of its own says it (item's noted: True). [their folders]. No such folder when a better
	calibration made from that recording since is there, or waits here to be. One that campy never checked says nothing
	against any: only its recording is added, where that isn't there yet. item's closed: the folders there that couldn't be
	looked into.
	"""
	from campy import post
	marked, since = [], any(i["kind"] == "store" and i["id"] > item["id"] and SameRecording(i, item) and not Later(item["made"],
		i["made"]) for i in Waiting())
	there, item["closed"] = OfRecording(item)
	holder = Holder(there)
	if there and item.get("judged") is False:
		if not holder:
			AddRecording(item, there[0][0])
		return [there[0][0]]
	for folder, said in there:
		if Later(said.get("made"), item["made"]):
			since = True
			continue
		if not said.get("refused"): # stored.json is written last: cut short, it is all done again
			toml = os.path.join(folder, calibrate.CALIBRATION)
			if os.path.lexists(toml):
				post.ReplaceRetry(toml, os.path.join(folder, calibrate.REFUSED))
			summary = ReadJson(os.path.join(folder, calibrate.SUMMARY)) or {}
			for file, content in (
					(calibrate.SUMMARY, dict(summary, ok=False, refused=bool(item.get("refused")), why=item["why"], file=calibrate.REFUSED)),
					(REFUSED_TEXT, "Don't use this calibration. When its recording was calibrated again ({}), that {}:\n{}.\n{} is "
					"kept only to look at.\n".format(item["made"], Word(item), item["why"].rstrip("."), calibrate.REFUSED)),
					(STORED, dict(said, refused={"at": item["made"], "why": item["why"]}))):
				Write(os.path.join(folder, file), content)
				Share(os.path.join(folder, file), item["to"])
			if os.path.lexists(os.path.join(folder, UNCHECKED_TEXT)):
				os.remove(os.path.join(folder, UNCHECKED_TEXT))
		marked.append(folder)
	calibrations = [folder for folder in marked if os.path.lexists(os.path.join(folder, calibrate.REFUSED))]
	item["noted"] = not calibrations and not since # said in a folder of its own: now, or when it was refused before
	where = calibrations or marked if marked or since else [Place(item)]
	if there and not holder: # once all are marked: that needs no room, and the videos may find none
		AddRecording(item, there[0][0])
	MayBeIts(item, item["closed"]) # then it waits, and says so, until that one can be looked into
	return where


def OwnDisk(to):
	"""
	Whether the shared folder is on this computer's own disk: a share's empty mount point, the share not mounted. That is where
	campy keeps its status, or the system's: home folders can be on a disk of their own, and mount points aren't there.
	"""
	for own in (Outbox(),) if sys.platform == "win32" else (Outbox(), "/"): # (Windows: a share's drive is gone with the share)
		try:
			if copycheck.SameDisk(own, to):
				return True
		except OSError:
			pass
	return False


def NotLive(where, path, setting=None):
	"""
	Why live tracking doesn't start with the folder where, whose newest calibration is path, or "". A shared folder has every rig's
	in it, known by the notes of those found here (Known), or by a newest one that is of another rig. One of this rig's own, copied
	back from there into its own folder (a new disk, say), is as good as any. setting: post: store_calibrations:, for its rig.
	"""
	try:
		said = ReadJson(os.path.join(os.path.dirname(path), STORED))
		if said is None:
			return "" # made here
		there = os.stat(where)
		try:
			found = Ledger()["found"]
		except OSError:
			found = {}
		if Key(where) in found or any((f.get("disk"), f.get("id")) == (there.st_dev, there.st_ino) for f in found.values()):
			return NOT_LIVE.format(where)
	except OSError as e:
		return "{} can't be looked into: {}".format(where, e)
	try:
		mine = (Options(setting) or {}).get("rig")
	except ValueError:
		mine = None # the config's own check has said so
	# (Not by what was stored from here: that can be another rig's recording, calibrated on this computer)
	return "" if said.get("rig") in (Clean(mine or ""), Clean(platform.node())) else "{} (its newest is {}'s)".format(
		NOT_LIVE.format(where), said.get("rig"))


NOT_LIVE = "{} is a shared folder with every rig's calibrations (post: store_calibrations:), so live tracking could take " \
	"another rig's. Name this rig's own calibrations folder, or one calibration.toml"


# ------------------------------------------------------------------ what calls it, and what is said

LOST = "NOT stored in the shared folder" # Keep's, for one that doesn't even wait
NOT_GOOD = "not stored in the shared folder, as it isn't good enough" # Said's, also of one refused since on another computer


def Quoted(path):
	return '"{}"'.format(path) if " " in str(path) else str(path)


def Keep(folder, summary, setting, say=print, wait_s=WAIT_S, now=time.time, recording=True):
	"""
	The calibration just made in folder (summary: calibrate.Calibrate's, or what it raised) into the shared folder of the
	setting, or, not ok, what says so there (Refuse). Says what became of it (say) and returns it, "" when the setting is off
	or there is nothing to say (Failed). recording: with the recording itself. Never raises, and never
	waits longer than wait_s: what isn't stored by then waits in the outbox.
	"""
	try:
		options = Options(setting)
		if isinstance(summary, Exception):
			summary = Failed(folder, summary) if options else None
		items = Queue(folder, summary, options, now(), recording) if summary is not None else []
		if not items:
			return ""
	except Exception as e:
		text = "{}, and it won't be by itself: {}. To store it: campy-calibrate {} --store-only --store <the shared " \
			"folder>".format(LOST, e, Quoted(folder))
		say(text)
		return text
	mine = {i["to"] for i in items}
	threads = [Pushing(to, now) for to in sorted(mine)]
	for to in sorted({i["to"] for i in Waiting()} - mine): # what else waits here: tried too, not waited for
		Pushing(to, now)
	deadline = time.monotonic() + wait_s
	for thread in threads:
		thread.join(max(0, deadline - time.monotonic()))
	text = Said(items[0]["folder"], now=True)
	say(text[:1].upper() + text[1:])
	return text


def Pushing(to, now, instead=None, decided=False, failed=None):
	"""PushTo in a thread that ends with the program: a share that doesn't answer can hold it for minutes, or for ever."""
	def push():
		copycheck.Background() # out of tracking's way: the videos of a calibration, maybe beside a recording
		try:
			for _ in range(50): # another campy at it just now may not have seen what was put there since: up to 10 s
				if PushTo(to, now, instead, decided):
					return
				time.sleep(0.2)
		except Exception as e: # it waits in the outbox
			if failed is not None:
				return failed.append(e)
			print("campy: the shared calibrations folder: {}: {}".format(type(e).__name__, e), file=sys.stderr)
	thread = threading.Thread(target=push, name="campy shared calibrations", daemon=True)
	thread.start()
	return thread


def Current(entry):
	"""Whether what was stored, or waits, is the calibration in its recording's folder now (or that folder is gone)."""
	folder, sha = entry["folder"], entry.get("calibration_sha256")
	try:
		if not os.path.isdir(folder):
			return True
		if sha:
			return Sha256(os.path.join(folder, calibrate.CALIBRATION)) == sha
		return (ReadJson(os.path.join(folder, calibrate.SUMMARY)) or {}).get("ok") is not True
	except OSError:
		return False # not known: not said


def Said(folder, now=False):
	"""
	Where the calibration in folder is in the shared folder, or that it waits, in words; "" when neither: made since with the
	setting off, say. now: of the one just put there.
	"""
	mine = [i for i in Waiting() if Same(i["folder"], folder) and (now or Current(i))]
	if mine:
		item = mine[-1]
		why = Why(item)
		if item.get("judged") is False:
			return "its recording waits on this computer to be stored in the shared folder. {}: {}".format(item["to"], why)
		if item["kind"] == "store":
			other = next((e for e in reversed(Stored()) if e["kind"] == "store" and e.get("calibration_sha256") == item[
				"calibration_sha256"] and not Same(e["to"], item["to"])), None)
			return "{} yet. {}: {}. It waits on this computer, and is stored by itself once that works".format("stored in {}, and "
				"not in the other shared folder".format(", ".join(other["where"])) if other else "not in the shared folder",
				item["to"], why)
		return NOT_GOOD + ". {}: {}. Once that works, it is said there too".format(item["to"], why)
	entry = next((e for e in reversed(Stored()) if Same(e["folder"], folder)), None)
	if entry is None or not (now or Current(entry)):
		return ""
	where, own = ", ".join(entry["where"]), OWN_DISK if entry.get("own_disk") else ""
	without = "; without its videos: {}".format(entry["without"]) if entry.get("without") else ""
	if not entry.get("judged", True):
		return "in the shared folder as {}{}{}. Not as a good calibration, unless one is there already: campy has not checked " \
			"this one".format(where, own, without)
	if entry["kind"] == "store":
		return "stored in the shared folder too, as {}{}{}".format(where, own, without)
	return NOT_GOOD + ("; {} says so there{}".format(where, own) if
		entry.get("noted") else ". The one stored before from this recording is marked as refused there: {}{}".format(where, own)
		if where else "") + ("; not looked into there, as this user may not: {}".format(", ".join(entry["closed"])) if entry.get(
		"closed") else "")


def Why(item):
	return item.get("problem") or ("it is being copied there now" if item.get("copying") else "it hasn't answered yet")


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
	waiting = Waiting()
	lines = [("warn", "Shared calibrations: one that waited on this computer can't be read any more (a power cut?): {}. Store it "
		"again: campy-calibrate <its recording's folder> --store-only. Then delete that folder".format(path)) for path in
		Damaged()]
	try:
		options = Options(setting)
	except ValueError:
		options = None # the config's own check has said so
	for to in sorted({i["to"] for i in waiting}):
		items = [i for i in waiting if i["to"] == to]
		store = [i["name"] for i in items if i["kind"] == "store"]
		marks = len(items) - len(store)
		what = " and ".join(t for t in ("{} to be stored ({})".format(Count(len(store), "calibration"), ", ".join(store[:3]) + (
			", ..." if len(store) > 3 else "")) if store else "", "{} to be said there".format(Count(marks, "refusal")) if marks
			else "") if t)
		why = Why(next((i for i in items if i.get("problem")), items[0]))
		lines.append(("warn", "Shared calibrations: {}, since {}. campy tries again by itself every {:.0f} min while this panel is "
			"open; recording and live tracking don't wait for it. {}: {}{}".format(what, calibrate.When(items[0]["queued"]),
			RETRY_S / 60, to, why, Elsewhere(to, options, items))))
	if lines or options is None:
		return lines
	last = next((e for e in reversed(Stored()) if e["kind"] == "store" and e["to"] == options["to"]), None)
	text = "Shared calibrations: each new one is stored in {} too".format(options["to"])
	if last is None:
		return [("ok", text)]
	text += ". The last: {}, {}".format(os.path.basename(last["where"][0]), calibrate.When(last["at"]))
	return [("warn", text + OWN_DISK) if last.get("own_disk") else ("ok", text)]


def Elsewhere(to, options, items):
	"""For Lines: what to do when the config names another folder by now than the one that these wait for (Free: nothing)."""
	try:
		if options is None or Same(to, options["to"]) or Known(to) is None or all(i["mistyped"] and not i.get("bound") for i in items):
			return ""
	except OSError:
		return ""
	return ". The config names {0} now, and what waits for {1} goes on waiting for that one. If {1} is gone for good (a new " \
		"server, say), send it all to the new one: {2}".format(options["to"], to, MoveCommand(to, options["to"]))


def MoveCommand(old, new):
	"""The command, as a terminal of this computer takes it. new can be a "<word>", to be filled in."""
	def One(path):
		if path.startswith("<"):
			return path
		path = path.rstrip("\\/") or path # (one just before a closing quote would take the quote with it, in Windows' consoles)
		path += "\\" if path.endswith(":") else "" # a drive
		if sys.platform != "win32":
			return shlex.quote(path)
		return path if re.fullmatch(r"[\w:\\/.$-]+", path) else '"{}"'.format(path)
	return "campy-calibrate {} --move-waiting-to {}".format(One(old), One(new))


def MoveWaiting(old, new, now=time.time, say=print):
	"""
	campy-calibrate <old> --move-waiting-to <new>: all that waits on this computer for the shared folder old goes to new, for good.
	A person's word: old is gone. Or, new being old, the folder that is there now is the shared one, whatever campy noted of it
	(NotTheOne). Whether nothing waits for old any more but for new to be reached.
	"""
	those = [i for i in Waiting() if Same(i["to"], old)]
	if not those:
		others = sorted({i["to"] for i in Waiting()})
		say("Nothing waits on this computer for {}{}".format(old, ". What waits is for {}".format(" and ".join(others)) if others
			else ""))
		return False
	failed = []
	if Same(old, new) and os.path.isdir(new):
		try:
			Record(found={Key(new): Seen(new, OwnDisk(new))})
		except OSError as e:
			failed.append(e)
	deadline = time.monotonic() + HAND_WAIT_S
	for thread in [Pushing(to, now, new, True, failed) for to in sorted({i["to"] for i in those})]:
		thread.join(max(0, deadline - time.monotonic()))
	left, stored = {i["id"]: i for i in Waiting()}, Stored()
	for item in those:
		waits = left.get(item["id"])
		entry = next((e for e in reversed(stored) if Same(e["to"], new) and e.get("recording") == RecordingId(item) and e.get(
			"calibration_sha256") == item["calibration_sha256"]), None)
		say("{}: {}".format(item["name"], "waits for {}: {}".format(waits["to"], Why(waits)) if waits else "done" if entry is None else
			"{} {}".format("stored in" if entry["kind"] == "store" else "not good enough, and said so in", (", ".join(entry["where"]) or new) + (
			OWN_DISK if entry.get("own_disk") else ""))))
	stuck = not Same(old, new) and any(Same(i["to"], old) for i in left.values())
	if stuck or failed:
		say("Not {}: {}. Then run this again".format("all moved" if stuck else "all done", "; ".join("{}: {}".format(type(e).__name__,
			e) for e in failed) if failed else "another campy on this computer is trying {} just now: close its panel".format(old)))
	return not stuck and not failed


def Count(n, what):
	return "1 {} waits".format(what) if n == 1 else "{} {}s wait".format(n, what)


def Due(now):
	"""The shared folders for which something in the outbox is to be tried again now."""
	due = set()
	for item in Waiting():
		try:
			tried = datetime.fromisoformat(item["tried"]).timestamp()
		except (TypeError, ValueError):
			due.add(item["to"]) # never tried
			continue
		if abs(now - tried) >= RETRY_S: # (a clock set back: not days without a try)
			due.add(item["to"])
	return due


class Watch:
	"""
	The panel's: what waits is tried again every RETRY_S, in threads of their own, while the panel is open. setting: the
	panel's config's post: store_calibrations: now.
	"""

	def __init__(self, now=time.time, setting=lambda: None):
		self.now, self.setting, self.stopped = now, setting, threading.Event()
		self.threads = {} # {a shared folder: the thread that stores into it, maybe held by it}

	def Start(self):
		threading.Thread(target=self.Run, name="campy shared calibrations watch", daemon=True).start()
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
		"""Tries what is due; whether anything was."""
		due = [to for to in sorted(Due(self.now())) if to not in self.threads or not self.threads[to].is_alive()]
		try:
			options = Options(self.setting())
		except ValueError:
			options = None
		for to in due:
			self.threads[to] = Pushing(to, self.now, options and options["to"])
		deadline = time.monotonic() + LOOK_S
		for to in due:
			self.threads[to].join(max(0, deadline - time.monotonic()))
		return bool(due)


def SharedOf(folder):
	"""The stored calibration's folder that folder is, or whose recording it is; None when it is no shared folder's."""
	folder = os.path.abspath(folder)
	for place in (folder, os.path.dirname(folder) if os.path.basename(folder) == RECORDING else folder):
		if os.path.isfile(os.path.join(place, STORED)):
			return place
	return None


def Align(folder, say):
	"""campy-align on Again's copy of a recording that was stored without its result: that is how a lost frame is known."""
	from campy import align
	times = [os.path.join(folder, camera, "frametimes.npy") for camera in calibrate.CalibrationVideos(folder)]
	if os.path.isfile(os.path.join(folder, "alignment.json")) or not all(os.path.isfile(path) for path in times):
		return # there already; or a recording from before campy kept its frames' times
	try:
		align.Run(folder, log=lambda *a: None)
	except Exception as e: # then calibrate.Frames says that it can't be told
		say("campy-align: {}: {}".format(type(e).__name__, e))


def Again(place, calibrat3, say=print, **options):
	"""
	campy-calibrate's, on a calibration in the shared folder (place): its recording calibrated again, on a copy on this
	computer, by the campy and the calibrat3 that are here. A good one is stored beside it; one that isn't takes nothing away
	where a good one of the recording is there. Whether a good one came out. Raises calibrate.CalibrateError when none could be
	made: then nothing changes there.
	"""
	to, said = os.path.dirname(place), ReadJson(os.path.join(place, STORED)) or {}
	source = os.path.join(to, str(said.get("videos") or os.path.basename(place)), RECORDING)
	if not os.path.isdir(source):
		raise calibrate.CalibrateError("{} has no {} folder: this calibration was stored without its videos".format(place, RECORDING))
	with tempfile.TemporaryDirectory(prefix="campy-calibrate-", ignore_cleanup_errors=True) as root:
		folder = os.path.join(root, str(said.get("recording") or os.path.basename(place)))
		say("Copying the recording from {}".format(source))
		shutil.copytree(source, folder)
		Align(folder, say)
		summary = calibrate.Calibrate(folder, calibrat3, force=True, say=say, **options)
		if summary["ok"]:
			summary["folder"] = source
			calibrate.WriteJson(os.path.join(folder, calibrate.SUMMARY), summary)
		else:
			item = dict(Recording(folder, summary, said.get("rig")), to=to)
			there, closed = OfRecording(item)
			MayBeIts(item, closed)
			good = [f for f, _ in there if os.path.isfile(os.path.join(f, calibrate.CALIBRATION))]
			if good or any(i["kind"] == "store" and SameRecording(i, item) for i in Waiting()):
				say("Not stored, as it isn't good enough: {}. Nothing changed in the shared folder{}".format(summary.get("why"),
					": the good one of this recording there, {}, stays as it is".format(good[-1]) if good else ""))
				return False
		text = Keep(folder, summary, {"to": to, "rig": said.get("rig")}, say=say, wait_s=HAND_WAIT_S, recording=False)
		return summary["ok"] is True and bool(text) and not text.startswith((LOST, NOT_GOOD))


def ByHand(folder, setting, summary=None):
	"""
	campy-calibrate's: summary, just made, or (None, --store-only) the calibration that is in folder already. Whether it is
	stored, or waits to be.
	"""
	folder = os.path.abspath(folder)
	if summary is None:
		try:
			summary = ReadJson(os.path.join(folder, calibrate.SUMMARY))
		except OSError as e:
			print("{} can't be read: {}".format(calibrate.SUMMARY, e), file=sys.stderr)
			return False
		if summary is None:
			if not calibrate.CalibrationVideos(folder):
				print("{} is no calibration recording: it has no <camera>/{}/ with a video".format(folder, newfiles.CALIBRATION_FOLDER),
					file=sys.stderr)
				return False
			summary = Unchecked(folder)
		over = calibrate.OverLimit(summary) if summary.get("ok") is True else None
		if over:
			summary = dict(summary, ok=False, refused=True, why=over)
	text = Keep(folder, summary, setting, wait_s=HAND_WAIT_S)
	fine = summary.get("ok") is True or summary.get("judged") is False
	if not text and fine:
		print("Not stored in a shared folder: this recording's config names none (post: store_calibrations:). To store it: "
			"--store-only --store <the shared folder>")
	return fine and bool(text) and not text.startswith((LOST, NOT_GOOD))
