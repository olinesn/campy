"""
campy-calibrate: the cameras' calibration from a calibration recording, made
by calibrat3 (talmolab/calibrat3, the browser ChArUco calibration app) run
headless in this computer's own Chrome, with no one at the page.

    campy-calibrate <recording folder> --calibrat3 <calibrat3 checkout>

The folder is a campy calibration recording: each camera's video is in
<camera>/calibration_images/ (a videoFilename with "calibration" in it, as
docs/calibration.md says), so calibrat3 opens it as it opens a session
folder chosen on its page. Then it does what a person does on the page:
detect the board in --target sampled frames, each camera's intrinsics, the
cameras' positions (extrinsics), and the bundle adjustment (SBA).

calibrat3 pairs the videos by frame number, so after a frame that one camera
lost it pairs different moments. So campy-align's result is asked first
(Frames): when frame i isn't the same trigger in every camera, the calibration
is made from campy-match's copies, in which it is (<folder>/matched). A
recording those can't be made for is refused, and so is a calibration whose
worst camera is over MAX_PX off, by calibrat3's own error. It writes into the
folder:

  board.toml               the board (unless one is there), which calibrat3
                           reads from beside the videos
  calibration.toml         anipose's format, as calibrat3's Export writes it;
                           campy-live --calibration reads it. Only a
                           calibration that is good enough gets this name: a
                           refused or incomplete one is
                           calibration.refused.toml, and one that was there
                           before is kept as calibration.earlier.toml
  calibration_summary.json each camera's reprojection error (median, p95, in
                           pixels), the frames where it saw the board, its
                           intrinsics' RMS; software: which campy and
                           calibrat3 made it; ok: whether every camera made it
                           into calibration.toml, none over limit_px; why not;
                           videos: "recorded" or "matched" (the copies), and
                           lost_frames, each camera's; coverage: whether
                           the board was shown enough (Covered), and Doubt
                           says it everywhere when it wasn't; moved_since:
                           the cameras that moved since the calibration
                           before it (MovedSince)
  logs/calibrate.log       what calibrat3 did, step by step

With post: store_calibrations: in the config that recorded it, or --store, the
calibration is stored in a shared folder too, with its recording
(campy/calibrationstore.py). Given a folder in there, campy-calibrate calibrates
that recording again and stores the result beside it. What waits on this computer
for a shared folder that is gone for good: campy-calibrate <that folder>
--move-waiting-to <the new one>.

campy-session runs it as the post step "calibrate" (post: calibrate:
{calibrat3: <checkout>}), after remux and align. A live: calibration: that
names a folder of such recordings uses the newest one's calibration.toml
(Newest). When that one was refused, failed or was never made, nothing is used
by itself, the older ones included: record again, or choose the older one
yourself (the panel's button, or campy-calibrate <the newest one's folder>
--set-aside).

Needs: a calibrat3 checkout; Playwright's Python package in this environment
(pip install playwright; it drives the installed Chrome, --browser chrome, so
no browser download); Chrome, which decodes the recordings' H.265 and AV1
(Playwright's own Chromium has no H.265).
"""

import argparse, contextlib, datetime, functools, hashlib, importlib.util, os, re, shutil, sys, tempfile, threading, time, urllib.parse, uuid

from campy import newfiles, strictjson

SUMMARY = "calibration_summary.json"
CALIBRATION = "calibration.toml"
BOARD = "board.toml"
LOG = "calibrate.log"
REFUSED = "calibration.refused.toml"        # a calibration that isn't good enough: never under calibration.toml's name
EARLIER = "calibration.earlier.toml"        # the calibration.toml that was there when a new one was refused
SET_ASIDE = "calibration_set_aside.json"    # in such a one's folder: a person chose the older one instead

# The most a calibration's worst camera may be off, by calibrat3's own error (its median, px). Measured on 29 December 2026
# on 9 past recordings with frames taken out (docs/calibration.md): over 6 px in all 27 calibrations that came out worse, at
# most 0.3 px in the whole recordings
MAX_PX = 1.0

# The lab's board (calib.io's 300 x 200 mm ChArUco, docs/calibration.md): 14 x 9 squares of 20 mm, 15 mm markers,
# DICT_5X5_1000. calibrat3 reads board.toml's keys, as sleap-anipose writes them
DEFAULT_BOARD = {"board_x": 14, "board_y": 9, "square_length": 20.0, "marker_length": 15.0, "marker_bits": 5,
	"dict_size": 1000}
DEFAULT_TARGET = 300 # frames sampled for the board: of a 60 s recording at 10 fps, every other one
# Said with what to do about a calibration the config names by its file: recording a new one alone changes nothing then
BY_FILE = "A new calibration doesn't take this one's place by itself: this experiment always uses this one file, until the person " \
	"in charge of the rig puts the new one, or the folder of calibrations, in its config (live: calibration:)."
STAMP = re.compile(r"(\d{4})-?(\d\d)-?(\d\d)[_T](\d\d)-?(\d\d)-?(\d\d)") # a recording's folder: 2026-12-29_14-30-05...
MAX_AGE_H = 24 # an older calibration is a doubt (Doubt): a camera may have moved since. One is recorded each day


class CalibrateError(Exception):
	pass


class Refused(CalibrateError):
	"""
	The newest calibration isn't good enough, failed or was never made, and no other is used in its place by itself. what:
	which, and why, in a sentence or two; folders: its recording's folder, and those of older ones like it, up to the one
	offered; older: the (calibration.toml, summary) a person can choose instead, or None.
	"""

	def __init__(self, what, folders, older=None):
		super().__init__("{} Live tracking doesn't start with it{}. Record the calibration again{}.".format(what, ", nor with "
			"an older one by itself" if older else "", ", or choose the older one ({}, {}) yourself: campy-calibrate {} "
			"--set-aside".format(older[0], Describe(older[1]), Quoted(folders[0])) if older else ""))
		self.what, self.folders, self.older = what, folders, older


class CantMatch(Exception):
	"""A camera lost frames, and campy-match can't make copies without those moments: why."""


def Quoted(path):
	return '"{}"'.format(path) if " " in str(path) else str(path)


def Now():
	return datetime.datetime.now().astimezone()


def Stamp():
	return Now().isoformat(timespec="seconds")


def Time(text):
	"""An ISO time as campy writes it (one without its offset: this computer's), or None when it isn't one."""
	try:
		return datetime.datetime.fromisoformat(text).astimezone()
	except (TypeError, ValueError, OverflowError, OSError):
		return None


def CalibrationVideos(folder):
	"""{camera: its calibration video} in a recording folder (newfiles' layout)."""
	found = {}
	try:
		names = sorted(os.listdir(folder))
	except OSError:
		return found
	for name in names:
		sub = os.path.join(folder, name, newfiles.CALIBRATION_FOLDER)
		if not os.path.isdir(sub):
			continue
		videos = sorted(v for v in os.listdir(sub) if newfiles.CALIBRATION_WORD in v.lower() and
			v.lower().endswith((".mp4", ".mov", ".m4v")))
		if videos:
			found[name] = os.path.join(sub, videos[0])
	return found


def Absent(folder, videos):
	"""The cameras session.json says were to record a calibration video, and that have none: they never opened, say."""
	try:
		with open(os.path.join(folder, newfiles.SESSION_FILE), encoding="utf-8") as f:
			return [str(c["name"]) for c in strictjson.load(f)["cameras"] if c.get("calibrationVideo") and
				os.path.basename(str(c.get("folder"))) not in videos]
	except (OSError, ValueError, KeyError, TypeError, AttributeError):
		return [] # no session.json: another program's recording, or an earlier campy's


# Where Playwright's "chrome" channel finds Google Chrome, as Playwright itself looks for it
CHROME = {
	"win32": [os.path.join(os.environ.get(v, ""), "Google", "Chrome", "Application", "chrome.exe")
		for v in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")],
	"darwin": ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"],
	"linux": ["/opt/google/chrome/chrome"],
	}


def ChromeFound():
	"""Google Chrome's path, as Playwright's chrome channel finds it, or None."""
	for path in CHROME.get(sys.platform if sys.platform in CHROME else "linux", []):
		if path and os.path.isfile(path):
			return path
	return None


def Missing(calibrat3, browser="chrome", playwright=None, chrome=ChromeFound):
	"""
	What this computer lacks to make a calibration (Calibrate): [text], empty when nothing; before a recording
	starts, so that a calibration recording isn't made only to find out afterwards (the panel's checks).
	"""
	missing = []
	if not calibrat3 or not os.path.isfile(os.path.join(str(calibrat3), "index.html")):
		missing.append("calibrat3: no checkout at {} (git clone https://github.com/talmolab/calibrat3, and give its "
			"folder as post: calibrate: calibrat3:)".format(calibrat3 or "(none given)"))
	if playwright is None:
		playwright = importlib.util.find_spec("playwright") is not None
	if not playwright:
		missing.append("Playwright's Python package, in this environment ({}): pip install playwright".format(
			sys.executable))
	if browser == "chrome" and chrome() is None:
		missing.append("Google Chrome (Playwright drives the installed Chrome: it decodes the recordings' H.265 and AV1)")
	return missing


def BoardToml(board):
	b = dict(DEFAULT_BOARD, **(board or {}))
	return "".join("{} = {}\n".format(k, b[k]) for k in ("board_x", "board_y", "square_length", "marker_length",
		"marker_bits", "dict_size"))


def UsedBoard(folder, board=None):
	"""The board calibrat3 looks for in folder: its board.toml's, else (one it doesn't say plainly) the settings'."""
	from campy import boardcoverage
	try:
		found = boardcoverage.ReadBoard(os.path.join(folder, BOARD))
	except boardcoverage.BoardError:
		return dict(DEFAULT_BOARD, **(board or {}))
	return {k: found[k] for k in DEFAULT_BOARD}


def WriteBoard(folder, videoFilename, post):
	"""
	board.toml, written into a calibration recording's folder as it starts, when the calibrate step will calibrate it
	(post: calibrate: {calibrat3: ...}): the board of that step's settings. calibrat3 then reads this file, and
	campy-live-view's coverage of the board (campy/boardcoverage.py) too, so the two look for the same board. A
	board.toml already there is kept. Its path, or None when there is none to write. campy-session writes it, whose
	section post: is; a campy-acquire run by itself, from the same config, does too.
	"""
	options = (post or {}).get("calibrate")
	if not isinstance(options, dict) or not options.get("calibrat3") or not newfiles.CalibrationNames(videoFilename):
		return None
	path = os.path.join(folder, BOARD)
	if not os.path.exists(path):
		board = options.get("board")
		if board is not None and not isinstance(board, dict):
			raise CalibrateError("the calibrate step's board: is {!r}, not settings such as {{board_x: 14, board_y: 9}}".format(
				board))
		text = BoardToml(board) # before the file is made: none is left empty
		with open(path, "w", encoding="utf-8") as f:
			f.write(text)
	return path


def ReadSummary(folder):
	"""A calibration recording's calibration_summary.json, or None (none, or not one)."""
	try:
		with open(os.path.join(folder, SUMMARY), encoding="utf-8") as f:
			summary = strictjson.load(f)
	except (OSError, ValueError):
		return None
	return summary if isinstance(summary, dict) else None


def Newest(where):
	"""
	The calibration.toml to use for where: where itself when it is a file; for a folder, the newest of its
	recordings (by folder name, which starts with the date and time: <date_time>_calibration after 2.12.0, <date_time>
	before, so both sort together) whose calibration_summary.json says ok, with
	that summary. (path, summary or None), or (None, None) when there is none. Raises Refused when that summary says it
	isn't ok, or, for a folder, when a newer recording's does or was never calibrated: an older calibration is used only once
	a person chose it (SetAside).
	"""
	where = str(where or "")
	if not os.path.isdir(where):
		folder, name = os.path.split(where)
		summary = ReadSummary(folder) if name else None
		here = os.path.isfile(where)
		if summary is not None and not summary.get("ok") and name in ((summary.get("file"),) if here else (CALIBRATION,)):
			raise Refused(NotOk(folder, summary), [folder])
		if here and summary is not None and summary.get("file", name) != name:
			summary = None # it is about another file: this one was put beside it by hand
		return (where, summary) if here else (None, None)
	refused = []
	for folder in Folders(where):
		summary = ReadSummary(folder)
		path = os.path.join(folder, CALIBRATION)
		if summary is not None and summary.get("ok") and os.path.isfile(path):
			refused = [(f, s) for f, s in refused if Chosen(f, s) != os.path.basename(folder)]
			if refused:
				raise Refused(NotOk(*refused[0]), [f for f, _ in refused], (path, summary))
			return path, summary
		if summary is not None or Uncalibrated(folder):
			refused.append((folder, summary))
	if refused:
		raise Refused(NotOk(*refused[0]), [f for f, _ in refused])
	return None, None


def Folders(where):
	# The recordings' folders in where, the newest first: by the date and time in their names (first in them, unless someone
	# put a word before it: a bad one renamed bad_<date_time> would otherwise be the newest for good), else by when their
	# calibration was made
	def When(name):
		found = re.search(r"(\d{4})-?(\d\d)-?(\d\d)[_T](\d\d)[-:]?(\d\d)[-:]?(\d\d)", name) or re.match(
			r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)", str((ReadSummary(os.path.join(where, name)) or {}).get("made")))
		return found.groups() if found else ()
	try:
		return [os.path.join(where, name) for name in sorted(os.listdir(where), key=lambda n: (When(n), n), reverse=True)]
	except OSError:
		return []


def Result(summary):
	# Which result a summary is: its id, or for an earlier campy's its time (in whole seconds)
	return (summary or {}).get("id") or (summary or {}).get("made")


def Chosen(folder, summary):
	"""
	The folder's name of the older calibration a person chose instead of folder's (SetAside), or None. The choice was made of
	one result: calibrated again, it is judged anew.
	"""
	try:
		with open(os.path.join(folder, SET_ASIDE), encoding="utf-8") as f:
			choice = strictjson.load(f)
		return os.path.basename(os.path.dirname(choice["instead"].replace("\\", "/"))) if choice["of"] == Result(
			summary) else None
	except (OSError, ValueError, KeyError, TypeError, AttributeError):
		return None


def Uncalibrated(folder):
	# Whether folder is a calibration recording, for one with no summary: not a start that requireAllCameras refused
	from campy import manifest
	return bool(CalibrationVideos(folder)) and not manifest.NotStarted(folder)


def NotOk(folder, summary):
	"""What is said of a calibration that can't be used: which one, and why. summary: None when it has none."""
	if summary is None or summary.get("ok"):
		return "The newest calibration recording ({}) has no calibration: {}.".format(os.path.basename(os.path.abspath(
			folder)), "its {} is gone".format(CALIBRATION) if summary else "it wasn't calibrated, as when it didn't stop "
			"cleanly (campy-session post {} --only align,calibrate --force makes it)".format(Quoted(folder)))
	return "The newest calibration ({}, {}) {}: {}.".format(os.path.basename(os.path.abspath(folder)),
		When(summary.get("made")), "was refused" if summary.get("refused") else "failed", str(summary.get("why") or
		"its {} doesn't say why".format(SUMMARY)).rstrip("."))


def PassedOver(where, path):
	"""
	The recordings in the folder where that are newer than path (Newest's) and that a person set aside for it, each as a
	sentence. [] when where is a file.
	"""
	said = []
	for folder in Folders(where) if os.path.isdir(str(where)) else []:
		if os.path.dirname(path) == folder:
			break
		if Chosen(folder, ReadSummary(folder)):
			said.append("{} is newer and can't be used, and this older one was chosen by hand".format(os.path.basename(folder)))
	return said


def SetAside(refused):
	"""A person's choice of the older calibration that a Refused offers: the newer ones, not good enough, are passed over
	from now on. A calibration made after them is used as always."""
	if not refused.older:
		raise CalibrateError("there is no older calibration to use instead of {}'s: record the calibration again".format(
			os.path.basename(refused.folders[0])))
	for folder in refused.folders:
		WriteJson(os.path.join(folder, SET_ASIDE), {"schema": 1, "at": Stamp(), "of": Result(ReadSummary(folder)),
			"what": "A person chose to track with an "
			"older calibration instead of this one, which couldn't be used. Delete this file to undo it.",
			"instead": refused.older[0]})


def WriteJson(path, content):
	# Whole or not at all: a summary cut short would read as none
	from campy import post
	with open(path + ".tmp", "w", encoding="utf-8") as f:
		strictjson.dump(content, f, indent=1)
	post.ReplaceRetry(path + ".tmp", path) # (Windows refuses it while another program holds the file)


def Describe(summary):
	"""One line on a calibration: when, and each camera's median reprojection error, the worst named."""
	if not summary:
		return "no calibration_summary.json beside it"
	cams = summary.get("cameras") or {}
	errors = {n: c.get("median_px") for n, c in cams.items() if c.get("median_px") is not None}
	text = "made {}".format(When(summary.get("made")))
	if errors:
		worst = max(errors, key=errors.get)
		text += ", {} cameras, reprojection median {:.2f}-{:.2f} px (worst {})".format(len(errors),
			min(errors.values()), max(errors.values()), worst)
	if summary.get("videos") == "matched":
		text += ", from the matched copies ({})".format(LostText(summary.get("lost_frames") or {}))
	return text


def LostText(lost):
	# {camera: frames} as it is said: "Camera1 lost 1 frame, Camera3 lost 12"
	return ", ".join("{} lost {:,}{}".format(name, n, "" if i else " frame" if n == 1 else " frames") for i, (name, n) in
		enumerate(lost.items())) or "the cameras' frames were not in step"


def When(stamp):
	# An ISO time as people read it on the panel: 9 Nov 5:05 PM
	try:
		t = datetime.datetime.fromisoformat(str(stamp))
	except ValueError:
		return str(stamp or "?")
	return "{} {} {}:{:02d} {}".format(t.day, t.strftime("%b"), t.hour % 12 or 12, t.minute, "AM" if t.hour < 12 else "PM")


def OverLimit(summary):
	"""What is said of a calibration made before campy refused those over MAX_PX, when its worst camera is, else None."""
	errors = {n: c.get("median_px") for n, c in ((summary or {}).get("cameras") or {}).items()}
	over = {n: e for n, e in errors.items() if e is not None and not e <= MAX_PX}
	if not over:
		return None
	worst = max(over, key=over.get)
	return "its worst camera, {}, is {:.1f} px off, and a new calibration over {:g} px would be refused".format(worst,
		over[worst], MAX_PX)


def Covered(folder):
	"""
	What campy-live-view counted of the board while folder recorded (campy/boardcoverage.py), as the calibration's summary
	keeps it: measured (False: no camera window counted anything), enough (None: it can't be told), short (what was too
	little, a sentence each) and why (what kept it from being told, or None). calibrat3's own error doesn't show too little:
	in the tests of 28 December 2026 such calibrations read 0.03 to 0.11 px, as the good ones did.
	"""
	from campy import boardcoverage
	report = boardcoverage.ReadReport(folder)
	if report is None:
		there = os.path.exists(os.path.join(str(folder), boardcoverage.FILE)) # damaged: not the same as no camera window
		return {"measured": there, "enough": None, "short": [], "why": "what the camera window counted can't be read ({})".format(
			boardcoverage.FILE) if there else None}
	enough, short, why = report["enough"], report["missing"], None
	if report["again"]:
		# A lost frame ended the count of what the cameras share, and not of what each of them saw
		what = ", and ".join(" and ".join(k["camera"] for k in which) + said for which, said in ((report["lost"], " lost a frame"),
			(report["adrift"], " ran out of step with the others")) if which) or "a camera lost a frame"
		short, links = (report["short"] or {}).get("cameras") or [], (report["short"] or {}).get("links") or []
		enough = not short
		if report["short"] is None or links and not short:
			enough, why = None, "{}, and from there on the views that the cameras share can't be counted".format(what)
	if not enough and (report["partial"] or report["open"]):
		# What it counted is too little, but it didn't count all of the recording
		enough, why = None, "the camera window counted only a part of that recording ({})".format(report["partial"]) if \
			report["partial"] else "the camera window was ended before it had counted all of that recording"
	return {"measured": True, "enough": enough, "short": [] if enough else short, "why": why}


def Doubt(summary, path=None, moved=None, age_h=None, by_file=False):
	"""
	Why a calibration that campy uses may be wrong all the same, or None. reasons: every one that holds, the gravest first, each
	{kind, title, items (a sentence each), why (another, or None), says (all of it, in a line)}:
	- moved: a recording tracked with it since showed that a camera moved (moved: movedcameras.Known's);
	- board: it was shown too little of the board (Covered), or that can't be told;
	- age: it is over MAX_AGE_H old (age_h), so that a camera may have moved. That alone isn't "3D may be wrong".
	With them kind, title, items and why (the first one's), says (all of them), todo (what to do, in the order to do it: ToDo), id
	(what a person confirms: this calibration, for these reasons; SaidYes), of (its first part: which calibration), path, about (which calibration) and by_file: the config names
	this very file, so that a new calibration doesn't take its place by itself. summary: {} for a calibration without one.
	"""
	reasons = [r for r in (MovedDoubt(moved), BoardDoubt(summary), AgeDoubt(age_h)) if r]
	if not reasons:
		return None
	for r in reasons:
		r["says"] = "{}.{}".format(r["title"], "".join(" " + text for text in r["items"] + ([r["why"]] if r["why"] else [])))
	of, kinds = str(summary.get("id") or summary.get("made")), "+".join(r.pop("key", r["kind"]) for r in reasons)
	return dict(reasons[0], id=of if kinds == "board" else "{}+{}".format(of, kinds), of=of, path=path, reasons=reasons,
		about="made {}{}".format(When(summary["made"]), FilmedText(summary)) if summary.get("made") else "in {}".format(Quoted(
			os.path.dirname(str(path)))),
		says=" ".join(r["says"] for r in reasons), by_file=bool(by_file), todo=ToDo(reasons, by_file))


def SaidYes(yes, doubt):
	"""Whether a yes to the doubt whose id is yes covers doubt too: the same calibration, and no reason that wasn't said then."""
	of = doubt["of"]
	kinds = lambda text: {"board"} if text == of else set(text[len(of) + 1:].split("+")) if text.startswith(of + "+") else None
	said = kinds(yes) if isinstance(yes, str) else None
	return said is not None and kinds(doubt["id"]) <= said


def ToDo(reasons, by_file=False):
	# A mount that is tightened after the calibration has moved the camera once more: that comes first
	cameras = [name for r in reasons for name in r.get("cameras") or []]
	text = "First tell the person in charge of the rig, who checks and tightens {}; only then record the calibration again.".format(
		"that camera's mount" if len(cameras) == 1 else "each of these cameras' mounts") if cameras else \
		"Record the calibration again before relying on the 3D."
	return text + (" " + BY_FILE if by_file else "")


def BoardDoubt(summary):
	# Nothing when it was enough, or nothing was counted (no camera window, or an older campy)
	covered = (summary or {}).get("coverage")
	if covered is None or isinstance(covered, dict) and (covered.get("measured") is False or covered.get("enough") is True):
		return None
	if isinstance(covered, dict) and covered.get("enough") in (False, None) and isinstance(covered.get("short"), list):
		enough, items, why = covered.get("enough"), [str(text) for text in covered["short"]], str(covered.get("why") or "")
	else: # not as campy writes it
		enough, items, why = None, [], "what its {} says of the board can't be read".format(SUMMARY)
	return {"kind": "board", "title": "3D may be wrong: this calibration saw too little of the board" if enough is False else
		"3D may be wrong: whether this calibration saw enough of the board can't be told", "items": items,
		"why": why[:1].upper() + why[1:] + "." if why else None}


def MovedDoubt(moved):
	from campy import movedcameras
	if not moved:
		return None
	if moved["unread"] and not (moved["moved"] or moved["one_of"]):
		return {"kind": "unread", "title": "3D may be wrong: whether a camera has moved since this calibration can't "
			"be told", "items": [], "why": "{}.".format(moved["unread"])}
	seen = lambda entry: "{:.0f} px off in the recording of {}".format(entry["px"], When(entry["recorded"]))
	names, one = sorted(moved["moved"]), moved["one_of"]
	items = ["{}: {}.".format(name, seen(moved["moved"][name])) for name in names]
	if one:
		items.append("{} may have moved: {}.".format(one["cameras"][0], seen(one)) if len(one["cameras"]) == 1 else # (of several, the
			"One or more of {}: {}. It can't be said which.".format(movedcameras.Listed(one["cameras"]), seen(one))) # rest are cleared)
	if moved["unread"]:
		items.append("Of others it can't be told: {}.".format(moved["unread"]))
	title = "{} ha{} moved".format(movedcameras.Listed(names), "s" if len(names) == 1 else "ve") if names else "a camera has moved"
	recordings = {entry["recorded"] for entry in list(moved["moved"].values()) + ([one] if one else [])}
	key = ["{}:{}".format(what, urllib.parse.quote(name, safe="")) for what, those in (("moved", names), ("one_of", one["cameras"] if one
		else [])) for name in those] + ["unread"] * bool(moved["unread"]) # (quoted: a name can have a + in it)
	return {"kind": "moved", "key": "+".join(key),
		"cameras": names + [name for name in (one["cameras"] if one else []) if name not in names], # those whose mounts to check
		"title": "3D may be wrong: {} since this calibration".format(title), "items": items,
		"why": "The videos of that recording are fine, but its 3D may be wrong." if len(recordings) == 1 else "The videos of those "
			"recordings are fine, but their 3D may be wrong."}


def AgeDoubt(age_h):
	if age_h is None or age_h <= MAX_AGE_H:
		return None
	return {"kind": "age", "title": "This calibration is {}".format(AgeText(age_h)), "items": [],
		"why": "A camera may have moved since."}


def AgeText(age_h):
	return "{:.0f} days old".format(age_h / 24) if age_h >= 48 else "{:.0f} hours old".format(age_h)


def DoubtOf(path, now=None, by_file=False):
	"""
	Doubt of the calibration.toml at path, by what is beside it: its summary (one that is about another file says nothing of
	this one, and one that can't be read is a doubt of its own), and what recordings showed of its cameras since. now: its age
	is judged at that time (a datetime; None: at this one). by_file: the config names the file itself, not a folder of them.
	"""
	from campy import manifest, movedcameras
	path = str(path)
	folder, name = os.path.split(os.path.abspath(path))
	summary = ReadSummary(folder)
	if summary is None and os.path.exists(os.path.join(folder, SUMMARY)):
		summary = {"id": "unreadable-{}".format(str(manifest.Sha256(path))[:16]), "coverage": {"measured": True, "enough": None, "short": [], "why": "its {} can't be read".format(
			SUMMARY)}}
	elif not About(summary, path):
		summary = {"id": "file-{}".format(str(manifest.Sha256(path))[:16])}
	return Doubt(summary, path, movedcameras.Known(path), AgeOf(path, summary, now), by_file)


def About(summary, path):
	# Whether a summary is about the calibration.toml at path: not when another file was put in its place, or under another name
	from campy import manifest
	return bool(summary) and summary.get("file", os.path.basename(path)) == os.path.basename(path) and (not summary.get("toml_sha256")
		or summary["toml_sha256"] == manifest.Sha256(path))


def AgeOf(path, summary, now=None):
	"""How old the calibration.toml at path is, in hours: by its summary, else by the file's own time; None without either."""
	age = AgeHours(summary, now) if About(summary, path) else None
	if age is None:
		try:
			age = ((now or Now()).timestamp() - os.path.getmtime(path)) / 3600
		except OSError:
			pass
	return age


def AgeHours(summary, now=None):
	# Since its board was filmed: calibrated again later, the cameras are as they were then. An older campy's says only when it was
	# made, right after the recording
	times = [t for t in (Time((summary or {}).get("filmed")), Time((summary or {}).get("made"))) if t is not None]
	return ((now or Now()) - min(times)).total_seconds() / 3600 if times else None


def Filmed(folder):
	"""When the calibration recording in folder was made (ISO): by its session.json, else by its folder's name; else None."""
	from campy import manifest, strictjson
	try:
		with open(os.path.join(folder, manifest.SESSION_FILE), encoding="utf-8") as f:
			start = strictjson.load(f)["written"]["start"]
		if Time(start):
			return start
	except (OSError, ValueError, KeyError, TypeError):
		pass
	found = STAMP.match(os.path.basename(os.path.abspath(folder)))
	try:
		return datetime.datetime(*map(int, found.groups())).astimezone().isoformat(timespec="seconds") if found else None
	except (ValueError, OverflowError, OSError): # no such day
		return None


def FilmedText(summary):
	# When its board was filmed, where that was long before it was made
	filmed, made = Time(summary.get("filmed")), Time(summary.get("made"))
	return " from a recording of {}".format(When(summary["filmed"])) if filmed and made and (made - filmed).total_seconds() > \
		MAX_AGE_H * 3600 else ""


def MovedSince(folder):
	"""
	Which cameras moved between the newest earlier calibration of the same cameras beside folder's (one that can be used) and
	folder's own: movedcameras.Compared's result, with calibration (the earlier one's path), made (when) and doubts (why one of
	the two may be wrong itself: too little of the board). None when there is no such calibration. It never raises.
	"""
	try:
		from campy import movedcameras, pose3d
		cameras = lambda f: pose3d.LoadCalibration(os.path.join(f, CALIBRATION))
		new, beside = None, Folders(os.path.dirname(os.path.abspath(folder)))
		own = [os.path.normcase(os.path.basename(f)) for f in beside].index(os.path.normcase(os.path.basename(os.path.abspath(folder))))
		for earlier in beside[own + 1:]:
			summary = ReadSummary(earlier)
			if not summary or not summary.get("ok") or OverLimit(summary):
				continue
			try:
				old = cameras(earlier)
			except Exception: # gone, or not as campy writes it: the one before it
				continue
			new = new or cameras(folder) # (read only once there is one to compare it with: else nothing is asked of it)
			if {c.name for c in old} == {c.name for c in new}:
				doubts = ["{} may have seen too little of the board".format(which) for which, s in (("the earlier one", summary),
					("this one", ReadSummary(folder))) if BoardDoubt(s)]
				return dict(movedcameras.Compared(new, old), calibration=os.path.join(earlier, CALIBRATION), made=summary.get("made"),
					doubts=doubts)
	except Exception as e:
		return {"told": False, "why": "{}: {}".format(type(e).__name__, e), "moved": [], "one_of": []}
	return None


def MovedText(since):
	"""What is said of MovedSince's result, in the calibrate step's line; "" when no camera moved, or there was too little to go by."""
	if since and since.get("apart"): # it can't be told which, but not that all is well either
		return "Since the calibration of {} several cameras have moved, or one of the two calibrations is wrong{}: no more than {} of the " \
			"{} cameras agree with each other. If somebody moved them on purpose, that is why. If nobody did, tell the person in charge of the " \
			"rig, who checks the cameras' mounts, and record the calibration again before relying on the 3D".format(When(since["made"]),
			" ({})".format(" and ".join(since["doubts"])) if since["doubts"] else "", *since["apart"])
	if not since or not (since["moved"] or since["one_of"]):
		return ""
	from campy import movedcameras
	px = lambda n: "{:.1f} px".format(since["cameras"][n]["px"])
	names, when = since["moved"], When(since["made"])
	if names:
		text = "{} ha{} moved since the calibration of {} ({})".format(movedcameras.Listed(names), "s" if len(names) == 1 else "ve", when,
			", ".join(px(n) if len(names) == 1 else "{} {}".format(n, px(n)) for n in names))
	else:
		text = "{} has moved since the calibration of {} (up to {}; it can't be said which)".format(movedcameras.Listed(since["one_of"],
			"or"), when, px(max(since["one_of"], key=lambda n: since["cameras"][n]["px"])))
	one = len(names) == 1
	if since["doubts"]:
		text += ", unless that is an error of the calibrations: " + " and ".join(since["doubts"])
	if any(d.startswith("this one") for d in since["doubts"]): # then it may be this one that is wrong about the camera
		return "{}. So it can't be said which of the two is right: record the calibration again before relying on the 3D. Tell the person " \
			"in charge of the rig first: {} may be loose, and tightening {} afterwards would spoil the new calibration".format(text,
			"the camera's mount" if one else "their mounts", "it" if one else "one of them")
	return "{}. This calibration has it right, but recordings tracked with that one since may be affected. Tell the person in charge " \
		"of the rig: {} may be loose. If you tighten or move {} now, record the calibration again".format(text, "the camera's mount" if
		one else "their mounts", "it" if one else "one of them")


# ------------------------------------------------------------------ calibrat3, served here

def Server(root):
	"""calibrat3's own static server (its server.py: Range requests, which its video reader needs) on a free port."""
	spec = importlib.util.spec_from_file_location("calibrat3_server", os.path.join(root, "server.py"))
	module = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(module)

	class Quiet(module.Handler):
		def log_message(self, *args):
			pass

	from http.server import ThreadingHTTPServer
	server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=root))
	server.daemon_threads = True
	threading.Thread(target=server.serve_forever, name="calibrat3 server", daemon=True).start()
	return server, "http://127.0.0.1:{}".format(server.server_address[1])


def Frames(folder, videos):
	"""
	Whether frame i is the same trigger in every camera's calibration video, as calibrat3 takes it to be, by campy-align's
	result: (True, False, or None when that can't be told, {camera: the frames it lost}, why it can't be told or matched).
	videos, {camera: its video}, gets the files campy-align's result is about, should another be there. A camera that did not
	keep to the trigger took its frames at other moments: False, whatever it lost. So is one that stopped long before the
	others (campy-match's limits), though its frames are in step: a camera with 6 of 300 frames had an error of 0.04 to
	0.40 px by calibrat3, and a true one of up to 1.08 px.
	"""
	from campy import align, match, triggercheck
	try:
		alignment = match.ReadAlignment(folder)
		if align.OtherTimes(folder, alignment):
			return None, {}, "its alignment.json is another recording's: run campy-align again"
	except (match.MatchError, OSError) as e:
		return None, {}, str(e)
	lost = {}
	for name, said in alignment["cameras"].items():
		n = sum(k for k in (said.get("missed_by_camera"), said.get("dropped_by_campy")) if isinstance(k, int))
		if n:
			lost[name] = n
	try:
		cams, _, _ = match.ReadCameras(folder)
	except (match.MatchError, OSError) as e:
		said = [c for c in alignment["cameras"].values() if c.get("make") != "ratcam"]
		apart = any(c.get("trigger_check") == triggercheck.REFUSED for c in said) or len(set(c["first_trigger"] for c in said if
			match.Doubt(c) is None)) > 1 # of the cameras it is sure of, one began later
		return False if lost or apart else None, lost, str(e) # known, though not which frames belong together
	longest = max((cam.trigger for cam in cams), key=len)
	import numpy as np
	if not all(np.array_equal(cam.trigger, longest[:len(cam.trigger)]) for cam in cams):
		return False, lost, None
	try:
		plan = match.Plan(cams)
	except match.MatchError as e:
		return False, lost, str(e)
	try: # in step as far as each goes; one that stopped long before the others lost those frames all the same
		plan.Check(float(alignment["trigger_period_s"]))
	except match.MatchError as e:
		return False, {name: n for name, n in plan.without.items() if n}, str(e)
	untold = sorted(set(videos) - {os.path.basename(cam.folder) for cam in cams})
	videos.update({os.path.basename(cam.folder): cam.video for cam in cams if os.path.basename(cam.folder) in videos})
	return (None, lost, "{} on the cameras' trigger".format("{} isn't".format(untold[0]) if len(untold) == 1 else
		"{} aren't".format(", ".join(untold)))) if untold else (True, lost, None)


def Matched(folder, videos, say, stop=None, ffmpeg=None):
	"""
	{camera: its copy} by campy-match, frame i the same trigger in all of them. CantMatch when they can't be made of this
	recording; CalibrateError when they can't just now (no room, stopped): that is nothing against it, nor against a calibration
	made of it before.
	"""
	from campy import match
	options = dict(log=say, progress=lambda text, fraction: say(text), stop=stop, ffmpeg=ffmpeg)
	try:
		try:
			_, made = match.Run(folder, **options)
		except match.NotNow:
			raise
		except match.MatchError:
			if not os.path.isdir(os.path.join(folder, match.MATCHED)):
				raise
			_, made = match.Run(folder, force=True, **options) # there already, with other cameras or settings
	except match.NotNow as e:
		raise CalibrateError(str(e)) from None
	except (match.MatchError, OSError) as e:
		raise CantMatch(str(e)) from None
	copies = {c["file"].split("/")[0]: os.path.join(folder, match.MATCHED, *c["file"].split("/")) for c in
		made["cameras"].values()}
	missing = sorted(set(videos) - set(copies))
	if missing:
		raise CantMatch("none of {}'s: {}".format(", ".join(missing), "; ".join("{}: {}".format(*kv) for kv in
			made["cameras_not_matched"].items())))
	return {name: copies[name] for name in videos}


@contextlib.contextmanager
def Opened(videos, board):
	"""A folder calibrat3 opens as a calibration recording, holding these videos and this board.toml, while it is used."""
	with tempfile.TemporaryDirectory(prefix="campy-calibrate-", ignore_cleanup_errors=True) as root:
		shutil.copy(board, os.path.join(root, BOARD))
		for name, path in videos.items():
			sub = os.path.join(root, name, newfiles.CALIBRATION_FOLDER)
			os.makedirs(sub)
			try:
				os.link(path, os.path.join(sub, os.path.basename(path)))
			except OSError: # another disk, or one without hard links
				shutil.copy(path, sub)
		yield root


def Judge(cameras, toml, videos):
	"""
	(refused, why) a calibration isn't used, or (False, None). cameras: the summary's. refused: calibrat3 finished it, and it
	isn't good enough; False with a why: it lacks a camera.
	"""
	import tomllib
	try:
		placed = {c.get("name") for c in tomllib.loads(toml or "").values() if isinstance(c, dict)}
	except tomllib.TOMLDecodeError as e:
		return False, "calibrat3's calibration.toml can't be read ({})".format(e)
	if not toml:
		return False, "calibrat3 calibrated no camera"
	names = sorted(set(videos) | set(cameras))
	failed = [n for n in names if n not in placed or n not in cameras or cameras[n]["error"] or
		cameras[n]["median_px"] is None]
	if failed:
		return False, "not calibrated: {}".format(", ".join(failed))
	over = {n: cameras[n]["median_px"] for n in names if not cameras[n]["median_px"] <= MAX_PX} # (NaN is over it too)
	if not over:
		return False, None
	worst = max(over, key=lambda n: float("inf") if over[n] != over[n] else over[n])
	return True, "its worst camera, {}, is {:.1f} px off by calibrat3's own error, and over {:g} px it isn't used (a good " \
		"one is near 0.1)".format(worst, over[worst], MAX_PX)


def Calibrate(folder, calibrat3, board=None, target=DEFAULT_TARGET, browser="chrome", headful=False, say=print,
		force=False, stop=None, ffmpeg=None):
	"""
	Calibrates the cameras of the calibration recording in folder (the module's doc). Returns the summary, whose ok says
	whether the calibration can be used; raises CalibrateError when there is none, saying why, which the summary in the
	folder then says too.
	"""
	from campy import align
	folder = os.path.abspath(folder)
	out = os.path.join(folder, CALIBRATION)
	if os.path.exists(out) and not force:
		raise CalibrateError("{} is there already: --force makes it again".format(out))
	t0 = time.monotonic()

	def step(text):
		say("[{:.0f} s] {}".format(time.monotonic() - t0, text))

	summary = {"schema": 1, "id": uuid.uuid4().hex, "made": None, "filmed": Filmed(folder), "folder": folder, "calibrat3": os.path.abspath(calibrat3 or ""),
		"software": Software(calibrat3), "target": target,
		"board": None, "cameras": {}, "ok": False, "refused": False, "file": None, "limit_px": MAX_PX,
		"frame_times_sha256": {name: align.TimesSha256(os.path.join(folder, name)) for name in CalibrationVideos(folder)}}
	try:
		return Made(folder, summary, calibrat3, board, target, browser, headful, step, stop, ffmpeg)
	except Exception as e:
		if not Stands(folder, summary["frame_times_sha256"]):
			summary.update(made=Stamp(), seconds=round(time.monotonic() - t0, 1), why=str(e) if isinstance(e, CalibrateError)
				else "{}: {}".format(type(e).__name__, e))
			try:
				Write(folder, None, summary)
			except OSError:
				pass # the error itself is what is said
		raise


def Software(calibrat3):
	"""Which campy and which calibrat3 make a calibration, for its summary: the same recording can be calibrated again as they
	improve."""
	from campy import manifest
	campy, gitdir = manifest.CampyInfo(), manifest.GitDir(calibrat3) if calibrat3 else None
	return {"campy": {k: campy.get(k) for k in ("version", "commit", "dirty")}, "calibrat3": {"commit": manifest.ReadHead(gitdir)[0]
		if gitdir else None}}


def Stands(folder, times=None):
	"""
	Whether folder's calibration.toml is a good one of the recording there now, not of an earlier one in the same folder.
	times: the recording's frame_times_sha256. An earlier campy's summary doesn't say it: then by whether anything of the
	recording is newer than it.
	"""
	from campy import align
	summary = ReadSummary(folder)
	if not summary or not summary.get("ok") or not os.path.isfile(os.path.join(folder, CALIBRATION)):
		return False
	videos = CalibrationVideos(folder)
	if "frame_times_sha256" in summary:
		return summary["frame_times_sha256"] == (times or {n: align.TimesSha256(os.path.join(folder, n)) for n in videos})
	try:
		made = datetime.datetime.fromisoformat(summary["made"]).timestamp()
		files = [path for name, video in videos.items() for path in (video, os.path.join(folder, name, "frametimes.npy"),
			os.path.join(folder, name, "hosttimes.npy"))]
		return all(os.path.getmtime(path) <= made for path in files if os.path.exists(path))
	except (OSError, KeyError, TypeError, ValueError):
		return False


def Made(folder, summary, calibrat3, board, target, browser, headful, step, stop, ffmpeg):
	# Calibrate's work: the summary, written with the calibration it is about
	t0 = time.monotonic()
	videos = CalibrationVideos(folder)
	if len(videos) < 2:
		raise CalibrateError("{} has {} calibration video{} (<camera>/{}/*calibration*.mp4): at least 2 cameras are "
			"needed".format(folder, len(videos), "" if len(videos) == 1 else "s", newfiles.CALIBRATION_FOLDER))
	absent = Absent(folder, videos)
	if absent:
		raise CalibrateError("no calibration video of {}, which session.json names: the calibration would lack it".format(
			", ".join(absent)))
	if not calibrat3 or not os.path.isfile(os.path.join(calibrat3, "index.html")):
		raise CalibrateError("no calibrat3 checkout at {!r} (post: calibrate: calibrat3: <folder with its "
			"index.html>)".format(calibrat3))
	if not os.path.exists(os.path.join(folder, BOARD)):
		with open(os.path.join(folder, BOARD), "w") as f:
			f.write(BoardToml(board))
	same, lost, why = Frames(folder, videos)
	summary.update(board=UsedBoard(folder, board), videos="recorded" if same or same is None else "matched",
		lost_frames=lost, frames_in_step=same)
	if same is None:
		summary["frames_untold"] = why
		step("whether a camera lost a frame can't be told: {}".format(why))
	if same is False:
		try:
			if why:
				raise CantMatch(why)
			step("{}: calibrating from matched copies of the videos (campy-match), without those moments".format(LostText(
				lost)))
			videos = Matched(folder, videos, step, stop, ffmpeg)
		except CantMatch as e:
			summary.update(made=Stamp(), seconds=round(time.monotonic() - t0, 1), refused=True, why="{}, and that can't be "
				"mended: no matched copies of the videos could be made ({})".format(LostText(lost), e))
			Write(folder, None, summary)
			step("refused: {}".format(summary["why"]))
			return summary
	if stop and stop():
		raise CalibrateError("stopped (Ctrl-C)")
	as_recorded = videos == CalibrationVideos(folder) # what calibrat3 finds in the folder by itself
	with contextlib.nullcontext(folder) if as_recorded else Opened(videos, os.path.join(folder, BOARD)) as root:
		info, found, intrinsics, extrinsics, reproj, toml, log_tail = Solve(root, videos, calibrat3, board, target, browser,
			headful, step)
	per_view = found.get("perView") or []
	for i, name in enumerate(info["views"]):
		r = (reproj.get("perView") or [None] * len(info["views"]))[i] or {}
		summary["cameras"][name] = {"median_px": r.get("median"), "p95_px": r.get("p95"),
			"board_frames": per_view[i] if i < len(per_view) else None,
			"intrinsics_rms_px": (intrinsics[i] or {}).get("rms") if i < len(intrinsics) else None,
			"error": extrinsics[i] if i < len(extrinsics) else None}
	overall = reproj.get("overall") or {}
	summary.update(made=Stamp(), seconds=round(time.monotonic() - t0, 1), median_px=overall.get("median"),
		p95_px=overall.get("p95"))
	with open(os.path.join(folder, "logs", LOG) if os.path.isdir(os.path.join(folder, "logs")) else
			os.path.join(folder, LOG), "a", encoding="utf-8") as f:
		f.write("\n".join(log_tail) + "\n")
	refused, why = Judge(summary["cameras"], toml, videos)
	summary["coverage"] = Covered(folder)
	summary.update(ok=why is None, refused=refused, file=(CALIBRATION if why is None else REFUSED) if toml else None)
	if why:
		summary["why"] = why
	Write(folder, toml, summary)
	step(Describe(summary) + ("" if summary["ok"] else "; {}{}".format("refused: " if refused else "", why)))
	if summary["ok"]: # it can be used, whatever comes of this
		summary["moved_since"] = since = MovedSince(folder)
		try:
			WriteJson(os.path.join(folder, SUMMARY), summary)
		except OSError as e:
			step("which cameras moved since the calibration before it isn't kept in {} ({})".format(SUMMARY, e))
		if since and not since["told"]:
			step("whether a camera moved since the calibration before it can't be told: {}".format(since["why"]))
	return summary


def Sha256(path):
	with open(path, "rb") as f:
		return hashlib.sha256(f.read()).hexdigest()


def Write(folder, toml, summary):
	"""
	The calibration (toml, or None) and its summary into folder: the calibration first, under calibration.toml's name only when
	it is ok. A calibration.toml that is there is then moved aside, so nothing goes on using it, unless it is an earlier run's
	and this one is ok too: that one is replaced. One a person put there is never overwritten.
	"""
	path, earlier = os.path.join(folder, CALIBRATION), ReadSummary(folder) or {}
	if os.path.exists(path) and not (summary["ok"] and earlier.get("ok") and earlier.get("toml_sha256") == Sha256(path)):
		earlier, n = os.path.join(folder, EARLIER), 1
		while os.path.exists(earlier):
			n += 1
			earlier = os.path.join(folder, "{}-{}.toml".format(EARLIER[:-len(".toml")], n))
		os.replace(path, earlier)
	if toml:
		path = os.path.join(folder, summary["file"])
		with open(path + ".tmp", "w", encoding="utf-8") as f:
			f.write(toml)
		os.replace(path + ".tmp", path)
		summary["toml_sha256"] = Sha256(path)
	if summary["ok"] and os.path.exists(os.path.join(folder, REFUSED)):
		os.remove(os.path.join(folder, REFUSED)) # an earlier run's, of this recording
	WriteJson(os.path.join(folder, SUMMARY), summary)


def Solve(root, videos, calibrat3, board, target, browser, headful, step):
	"""calibrat3's run on the folder root (its page, in this computer's Chrome): what it found, as the page has it."""
	try:
		from playwright.sync_api import sync_playwright
	except ImportError:
		raise CalibrateError("Playwright's Python package isn't in this environment ({}): pip install playwright "
			"(it drives the installed Chrome; no browser download needed)".format(sys.executable))
	server, base = Server(calibrat3)
	try:
		with sync_playwright() as p:
			kind = p.chromium
			try:
				browser_ = kind.launch(channel=browser or None, headless=not headful)
			except Exception as e:
				raise CalibrateError("could not start {} for calibrat3: {}".format(browser or "Playwright's Chromium",
					str(e).splitlines()[0]))
			try:
				page = browser_.new_page(viewport={"width": 1700, "height": 1050})
				errors = []
				page.on("pageerror", lambda e: errors.append(str(e)))

				def wait(predicate, timeout_s, what):
					# Until predicate holds on the page; calibrat3's error banner, or the time, ends it
					deadline = time.monotonic() + timeout_s
					while time.monotonic() < deadline:
						banner = page.evaluate("() => { const e = document.getElementById('errorMsg'); return e && "
							"e.style.display === 'block' ? e.textContent : null; }")
						if banner:
							raise CalibrateError("calibrat3, {}: {}".format(what, banner.strip()))
						if page.evaluate(predicate):
							return
						time.sleep(0.5)
					raise CalibrateError("calibrat3, {}: not done after {:.0f} min".format(what, timeout_s / 60))

				page.goto(base + "/index.html", wait_until="load")
				wait("() => document.getElementById('workerStatus').classList.contains('ok')", 180, "starting")
				page.set_input_files("#folderInput", root)
				wait("() => window.__calibrat3.state.views.length >= 2 && window.__calibrat3.state.totalFrames > 0",
					600, "opening the videos")
				info = page.evaluate("() => { const s = window.__calibrat3.state; return {views: s.views.map(v => "
					"v.name), frames: s.totalFrames, fps: s.fps, board: s.board}; }")
				step("{} cameras ({}), {} frames at {} fps".format(len(info["views"]), ", ".join(info["views"]),
					info["frames"], info["fps"]))
				missing = sorted(set(videos) - set(info["views"]))
				if missing:
					raise CalibrateError("calibrat3 didn't open {}'s video".format(", ".join(missing)))
				page.fill("#targetSamples", str(int(target)))
				page.dispatch_event("#targetSamples", "input")
				# Done once detection has run and left a new detections store (empty too: no board anywhere)
				page.evaluate("() => { window.__campyBefore = window.__calibrat3.state.detections; }")
				page.click("#runDetectionBtn")
				wait("() => !window.__calibrat3.state.detectionRunning && window.__calibrat3.state.detections && "
					"window.__calibrat3.state.detections !== window.__campyBefore", 3600, "finding the board")
				found = page.evaluate("() => window.__calibrat3.state.detections.summary(6)")
				step("board found: {}".format(", ".join("{} {}".format(n, k) for n, k in zip(info["views"],
					found.get("perView") or []))))
				blind = [name for name, n in zip(info["views"], found.get("perView") or []) if not n]
				if blind:
					raise CalibrateError("the board was found in no frame of {}: was it in view, and is the board "
						"right ({})?".format(", ".join(blind), BoardToml(board).replace("\n", ", ").rstrip(", ")))
				page.click("#computeIntrinsicsBtn")
				wait("() => document.getElementById('computeIntrinsicsBtn').disabled === false && "
					"window.__calibrat3.state.intrinsics.length > 0", 3600, "intrinsics")
				intrinsics = page.evaluate("() => window.__calibrat3.state.intrinsics.map(r => r ? {rms: r.rmsError, "
					"used: r.framesUsed} : null)")
				page.click("#computeExtrinsicsBtn")
				wait("() => window.__calibrat3.state.reproj !== null", 3600, "the cameras' positions")
				extrinsics = page.evaluate("() => window.__calibrat3.state.extrinsics.map(e => e && e.error ? "
					"e.error : null)")
				step("positions: median reprojection {:.2f} px".format(page.evaluate(
					"() => window.__calibrat3.state.reproj.summary.overall.median")))
				page.wait_for_selector("#runSbaBtn:not([disabled])", timeout=60000)
				page.click("#runSbaBtn")
				wait("() => window.__calibrat3.state.sbaResult !== null && "
					"!document.getElementById('runSbaBtn').disabled", 3600, "the bundle adjustment")
				reproj = page.evaluate("() => window.__calibrat3.state.reproj.summary")
				toml = page.evaluate("async () => (await import('./ui/stage-export.js')).buildToml()")
				log_tail = page.evaluate("() => Array.from(document.querySelectorAll('#logBody .log-entry'))"
					".map(x => x.textContent)")
			finally:
				browser_.close()
	finally:
		server.shutdown()
		server.server_close()
	return info, found, intrinsics, extrinsics, reproj, toml, log_tail


# ------------------------------------------------------------------ the command

def Main(argv=None):
	p = argparse.ArgumentParser(prog="campy-calibrate", description="The cameras' calibration (calibration.toml) "
		"from a campy calibration recording, by calibrat3 in this computer's Chrome, headless.")
	p.add_argument("folder", help="the calibration recording's folder")
	p.add_argument("--calibrat3", default="", help="the calibrat3 checkout (the folder with its index.html)")
	p.add_argument("--target", type=int, default=DEFAULT_TARGET, help="frames to sample for the board")
	for key, value in DEFAULT_BOARD.items():
		p.add_argument("--" + key.replace("_", "-"), type=type(value), default=value, help="the board's " + key)
	p.add_argument("--browser", default="chrome", help="Playwright's channel: chrome (the installed Chrome, the "
		"default), msedge, or '' for Playwright's own Chromium")
	p.add_argument("--headful", action="store_true", help="show the page while it works")
	p.add_argument("--force", action="store_true", help="make calibration.toml again when there is one")
	p.add_argument("--set-aside", action="store_true", help="make nothing: this recording's calibration can't be used "
		"(refused, failed or never made), and you choose to track with the older one until a new one is made")
	p.add_argument("--store", default=None, help="a shared folder to store the calibration in too (default: post: "
		"store_calibrations: of the config that recorded it)")
	p.add_argument("--store-only", action="store_true", help="make nothing: store the calibration that is there already, with its "
		"videos; one that campy never checked is stored as that, to be calibrated from there")
	p.add_argument("--move-waiting-to", default=None, metavar="SHARED FOLDER", help="make nothing: folder is a shared folder that is "
		"gone for good, and all calibrations that wait on this computer for it go to this one")
	p.add_argument("--rig", default=None, help="with --store: the rig's name to store it under (default: the config's, else the "
		"computer's that recorded it)")
	args = p.parse_args(argv)
	if args.set_aside:
		return SetAsideMain(os.path.abspath(args.folder))
	from campy import calibrationstore
	if args.move_waiting_to is not None:
		try:
			to = calibrationstore.Options(args.move_waiting_to)
		except ValueError as e:
			p.error("--move-waiting-to: {}".format(e))
		if to is None:
			p.error("--move-waiting-to: name the shared folder that they go to")
		return 0 if calibrationstore.MoveWaiting(args.folder, to["to"]) else 1
	try:
		store = calibrationstore.SettingOf(args.folder, args.store, args.rig)
		calibrationstore.Options(store)
	except ValueError as e:
		if args.store is not None or args.store_only:
			p.error("--store: {}".format(e))
		store = e # the recording's config can't be used for it: the calibration is made all the same, and Keep says so
	if args.store_only and calibrationstore.SharedOf(args.folder):
		p.error("--store-only: {} is in a shared folder already".format(args.folder))
	if args.store_only:
		return 0 if calibrationstore.ByHand(args.folder, store) else 1
	if not args.calibrat3:
		p.error("the following arguments are required: --calibrat3")
	board = {k: getattr(args, k) for k in DEFAULT_BOARD}
	shared = calibrationstore.SharedOf(args.folder)
	if shared: # one in a shared folder: from its recording there, on a copy, and what comes out beside it
		try:
			return 0 if calibrationstore.Again(shared, args.calibrat3, board=board, target=args.target, browser=args.browser,
				headful=args.headful) else 1
		except (CalibrateError, OSError) as e:
			print("campy-calibrate: {}. Nothing changed in the shared folder".format(e), file=sys.stderr)
			return 1
	try:
		summary = Calibrate(args.folder, args.calibrat3, board=board, target=args.target, browser=args.browser,
			headful=args.headful, force=args.force)
	except CalibrateError as e:
		print("campy-calibrate: {}".format(e), file=sys.stderr)
		calibrationstore.Keep(args.folder, e, store, wait_s=calibrationstore.HAND_WAIT_S)
		return 1
	calibrationstore.ByHand(args.folder, store, summary)
	return 0 if summary["ok"] else 1


def SetAsideMain(folder):
	try:
		Newest(os.path.dirname(folder))
		why = "live tracking doesn't wait for it"
	except Refused as e:
		if os.path.normcase(e.folders[0]) == os.path.normcase(folder):
			try:
				SetAside(e)
			except (CalibrateError, OSError) as problem:
				print("campy-calibrate: nothing set aside: {}".format(problem), file=sys.stderr)
				return 1
			print("Set aside. Live tracking uses {} ({}) until a new calibration is made.".format(e.older[0], Describe(
				e.older[1])))
			return 0
		why = str(e)
	print("campy-calibrate: nothing set aside: {} isn't the newest calibration there, or can be used ({})".format(folder,
		why), file=sys.stderr)
	return 1


if __name__ == "__main__":
	sys.exit(Main())
