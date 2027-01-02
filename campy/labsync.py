"""
campy-labsync <recording>: every stream of a recording on lab time, and whether each meets its target.

Lab time is TAI as the lab's PTP grandmaster serves it, whole ns since 1970-01-01 00:00:00 TAI (docs/lab-time.md).
A stream reaches it in two steps:

  recorder -> board  the recorder's copy of the trigger board's random-gap sync line, matched to the recording's
                     sync.json by campy-syncmatch (one line, or 30 s segments). Cameras need no match: each frame's
                     trigger is in the board's plan (campy-align's aligned.csv says which trigger).
  board -> lab       the rig I/O box's fit, in the recording's iobox-clock.json (campy/iobox/clockfile.py).

The streams: every camera folder with an aligned.csv (run campy-align first); the audio of the sync channel
(audio/ch<n>/*.wav, avisoft.sync_channel), each file on its own; and each --stream KIND:NAME=PATH, any input
campy-syncmatch reads (an Open Ephys Record Node, a .wav, a .npy or .csv of edge times in seconds).

A sampled line (a .wav, Open Ephys) shows an edge at its first sample on the new level: the edge fell in the sample
before, half a sample earlier on average. The fit takes that rounding off, as campy-syncmatch's does
(syncmatch.ReadSync); the rows keep each pulse's own sample. A stream's lab times are its sync input's: how late its
data (sound, voltage) sits in the file against that input is not measured for any recorder, and is neither taken off nor
in the verdict (data_delay_us: null). A line under each recorder's verdict says so (SYNC_INPUT_ONLY).

For each stream it writes <recording>/<name>_labtime.csv: cameras, one row per frame (frame, trigger, board_us,
lab_ns, status); a recorder, one row per matched sync pulse (sample, recorder_s, board_us, lab_ns, status, to_next),
a clock map to interpolate between, linearly, for any sample in between. status: "fit" (on both fits), "gap" (bridged
across a gap in the box's fit, or its holdover: not verified), "none" (no lab time there: lab_ns empty), "unsure" (a
camera only: on the box's fit, but campy-align can't say for certain which trigger the camera's first frame is, so every
frame could be a whole number of frame periods off: not verified). to_next: "gap" where the recorder's own sync line had
no pulse for HOLE_S or more before the next row (unplugged?): bridged, not verified. A stream that gets no lab time has
no such file: one an earlier run left is removed.

A recorder's sync line can be out at an end of its file too: it came out and stayed out, or went in late. No row says so
(there are none there), so labclock.json does (not_verified). A pulse is due from the trigger's start, board time 0, to
its end, and a recorder that starts before the one or runs on past the other misses none. The trigger's end is campy-box's
(box/campy-box.events.jsonl). Without that, the trigger ran at least as long as the box stamped its sync line (route a), as a
camera that kept to it has frames, and as another recorder has pulses (TriggerRan): one of these that goes on shows a hole,
and one that ends with the recorder's last pulse shows that the trigger did too (EndHoles).

Then <recording>/labclock.json ("campy-labclock/1", written last, so that it always describes the files beside it): the box's clock (its route, holdover, gaps, residuals, and
the checks below), and for each stream its match, its start and end on lab time, what is not verified, the error
estimate and the verdict against its target (the lab clock design's accuracy targets, at the 99th percentile):

  camera 20 us (each trigger's lab time), audio 100 us, openephys/ni/onebox 50 us, imec 75 us, other: reported only.

  meets         the error is within the target, over the whole stream and in every stretch of about 30 s
  not verified  part of the stream falls in a gap or holdover (the box's, or the recorder's own sync line): bridged;
                or the recorder's file starts or ends with its sync line out while the trigger ran, or runs on past its
                last pulse with nothing to say that the trigger had stopped;
                or outside the box's fit: no lab time there; or a camera whose first trigger campy-align isn't sure of
                (alignment.json: its start could be off by one, was assumed, or isn't tied to the trigger's start), or
                that it couldn't clear of having run slower than the trigger (trigger_check: unconfirmed); or every
                camera, when alignment.json was made from other frame times than are here (frame_times_sha256): an
                earlier recording's, in the same folder. One from a campy that didn't write that keeps its verdict,
                with a note that it can't be told (TIMES_UNSAID)
  fails         the error is over the target, over the whole stream or in any one stretch of about 30 s (worst_stretch
                says which: 30 s is under 1% of an hour, so the whole stream's 99th percentile can't show it)
  no lab time   no usable iobox-clock.json (missing, refused by the box, for another recording, or 37 s off)
  no match      the recorder's pulses could not be matched to sync.json, or its files could not be read; or a triggered
                camera that campy-align didn't align: it did not keep to the trigger, or campy-align hasn't run
  reported      no target for this kind

The error estimate is the root sum of squares of the two fits' residuals at the 99th percentile: what the edges
say of the fits, not a measurement against true time (the lab clock's bench tests measure that). It leaves out
route a's stamp delay, a bias the box measures and subtracts. A stretch's error is how far the two fits' lines are from
the edges around them there, at its worst, or the recorder's line from its neighbour's where they meet, or how far one
pulse may have moved it (WorstStretch).

It never gives a stream lab time it can't stand behind. It refuses lab time, and says why, when:
  - there is no iobox-clock.json (and says the box's reason when it left iobox-clock.refused.json instead);
  - the file is for another recording, or doesn't say which: its t0_board_us (the recording's time 0 on the board's
    counter), or its sync seed, isn't sync.json's, or one of the two says nothing;
  - its TAI offset isn't 37 s and valid;
  - its lab time is 37 s off the PC's clock (session.json's trigger start, UTC, plus 37 s): a box or grandmaster
    on UTC. The PC's clock is trusted only to tell 37 s from 0: one more than 5 s off either is reported, not judged.
A recorder clock far off its stated rate (its file's sample rate is wrong) is matched anyway, up to
--max-rate-error, and reported.

Last, when session.json has a lab block (lab-session/1, a recording set up for the lab's database), it adds
lab.sync.labTime to it, under its lock: {"status": "ok" | "not verified" | "problem", "file": "labclock.json", "at",
"hostCheck": "agrees" | "37 s off" | "not cross-checked" | null, "streams": {name: verdict}, "dataDelayUs": {a
recorder's name: null, for not measured}}. Without a lab block it leaves session.json as it is, as campy-ephyssync does:
a lab block marks a recording for the lab's database, so campy-labsync never makes one. A session.json that can't be
read (another program holds it, or it is cut short) is said to be that, never taken for one without a lab block.

Exit status: 0 when every stream meets its target (or is only reported), else 1; also 1 when session.json couldn't be
read, or lab.sync.labTime couldn't be written to it.
"""

import argparse, csv, glob, os, sys, unicodedata
from datetime import datetime, timezone

import numpy as np

from campy import strictjson

FORMAT = "campy-labclock/1"
OUT = "labclock.json"
SUFFIX = "_labtime.csv"
TAI_UTC_S = 37
TARGETS_US = {"camera": 20.0, "audio": 100.0, "openephys": 50.0, "ni": 50.0, "onebox": 50.0, "imec": 75.0}
KINDS = ("camera", "audio", "openephys", "ni", "onebox", "imec", "other")
STRETCH_S = 30.0 # a stream is graded by its worst stretch this long (WorstStretch), the length of the fits' own pieces
HOLE_S = 5.0 # a recorder with no matched pulse this long: what falls between is not verified
BAD_MATCH_US = 100.0 # a pulse beside those that far from the fit was matched by chance (syncmatch takes up to 50 ms)
STRAY_PULSES = 3 # this many of its pulses in a row that match nothing in the plan: its file isn't on the fit's time there
PAUSED_S = 0.1 # two pulses this much further apart on the board's clock than on the recorder's: it stopped sampling there
AGREE_S = 5.0 # the box's lab time and the PC's clock + 37 s agree within this; 37 s off within this of 37 s
OFF_RATE_PPM = 1000.0 # a recorder clock this far off its stated rate: its stated rate is wrong (crystals: < 100)
# Beside each recorder's verdict: what neither it nor the error includes (syncmatch.NO_DATA_DELAY)
SYNC_INPUT_ONLY = "its sync input's times only: how late its own data (sound, voltage) sits in the file against that " \
	"input isn't measured, and isn't in the error or the verdict"
# Beside the verdict of a camera whose alignment.json has no frame_times_sha256
TIMES_UNSAID = "alignment.json is an earlier campy's, and doesn't say which frame times it was made from: if another " \
	"recording was made in this folder since, these lab times are wrong. Run campy-align again to be sure"
VERDICT_ORDER = ("meets", "reported", "not verified", "fails", "no match", "no lab time")


class LabSyncError(SystemExit):
	pass


def TaiText(lab_ns):
	"""Lab ns as a date and time on TAI: 2026-12-20 17:00:00.000000 TAI (to the us)."""
	s, ns = divmod(int(lab_ns), 1_000_000_000)
	return datetime.fromtimestamp(s, timezone.utc).strftime("%Y-%m-%d %H:%M:%S") + ".{:06d} TAI".format(ns // 1000)


def _P99(x):
	x = np.abs(np.asarray(x, np.float64))
	x = x[np.isfinite(x)]
	return float(np.percentile(x, 99)) if len(x) else None


# ------------------------------------------------------------------ the box's clock

def NotThisRecordings(clock, sync):
	"""
	Why the box's clock file (clock) can't be taken as this recording's (its sync.json), as a list, empty when it is.
	Board time counts from a recording's own time 0, so another recording's fit puts every time off by the time between
	them. t0_board_us, that time 0 on the board's own counter, tells recordings apart; the sync seed alone doesn't, where
	a rig's config fixes it or a day's recordings share one.
	"""
	said = clock.get("recording") or {}
	seed, t0, here = said.get("sync_seed"), said.get("t0_board_us"), sync.get("t0_board_us")
	other = "it is for another recording: "
	if seed is not None and seed != sync["seed"]:
		return [other + "its sync seed is {}, sync.json's is {}".format(seed, sync["seed"])]
	if t0 is None or seed is None: # no seed: a recording with no sync line, and this one has one
		return ["it doesn't say which recording it is for (no {}), so its lab times may be another's".format("t0_board_us, "
			"the recording's time 0 on the board's counter" if t0 is None else "sync_seed")]
	if here is None:
		return ["sync.json doesn't say when the recording's time 0 was on the board's counter (t0_board_us), so nothing says "
			"the box's file is this recording's: campy-box writes it when the box's board makes the trigger"]
	if t0 != here:
		return [other + "its time 0 was at {} us on the board's counter, sync.json's at {} us".format(t0, here)]
	return []


def Clock(folder, sync, session, unread=None):
	"""
	The recording's board -> lab map: (ClockFile or None, its record for labclock.json). None when there is no
	lab time to give: the record's "status" and "why" say why. unread: why session.json couldn't be read, if so.
	"""
	from campy.iobox import clockfile
	record = dict(file=clockfile.FILE, status="ok")
	try:
		cf = clockfile.Read(folder)
	except clockfile.ClockFileError as e:
		refused = getattr(e, "refused", None)
		if refused is not None:
			r = refused["refused"]
			record.update(status="refused", why="the box ({}) refused to write it: {}".format(refused.get("box"),
				r.get("reason")), file=clockfile.REFUSED_FILE, refused=r)
		elif not os.path.exists(os.path.join(folder, clockfile.FILE)):
			record.update(status="missing", why="no {} in the recording's folder: the box's fit never reached it "
				"(was the recording made with a rig I/O box, and did campy fetch its clock at the stop?)".format(
				clockfile.FILE))
		else:
			record.update(status="unreadable", why=str(e))
		return None, record
	d = cf.data
	record.update(box=d.get("box"), route=cf.route, tai_offset=d.get("tai_offset"), time_source=d.get("time_source"),
		holdover=d.get("holdover", []), gaps=cf.fit.get("gaps", []), residuals=cf.fit.get("residuals"),
		rejected=(cf.fit.get("rejected") or {}).get("count"), problem=cf.fit.get("problem"),
		recording=d.get("recording"))
	why = NotThisRecordings(d, sync)
	off = d.get("tai_offset") or {}
	if off.get("seconds") != TAI_UTC_S or off.get("valid") is not True:
		why.append("its TAI offset is {!r} s{}, not {} s and valid".format(off.get("seconds"),
			"" if off.get("valid") is True else " and not marked valid", TAI_UTC_S))
	if not cf.fit.get("segments"):
		why.append("route {} has no fit: {}".format(cf.route, cf.fit.get("problem") or "no segments"))
	if not why:
		check = HostCheck(cf, session, unread)
		record["host_check"] = check
		if check["status"] == "37 s off":
			why.append(check["said"])
	if why:
		record.update(status="refused by campy-labsync", why="; ".join(why))
		return None, record
	return cf, record


def HostCheck(cf, session, unread=None):
	"""
	The box's lab time at board time 0 against the PC's clock when the trigger started (session.json's
	recording.at, UTC) plus 37 s: agrees, 37 s off (lab time on UTC), or not cross-checked.
	"""
	at = ((session or {}).get("recording") or {}).get("at")
	if unread:
		return dict(status="not cross-checked", said=unread)
	if not at:
		return dict(status="not cross-checked", said="session.json has no trigger start time (recording.at)")
	try:
		host = datetime.fromisoformat(str(at))
	except ValueError:
		return dict(status="not cross-checked", said="session.json's recording.at {!r} isn't a time".format(at))
	if host.tzinfo is None:
		return dict(status="not cross-checked", said="session.json's recording.at {!r} has no UTC offset".format(at))
	host_ns = int(host.timestamp()) * 1_000_000_000
	seg = cf.fit["segments"][0]
	lab0 = int(seg["lab0_ns"]) - int(round(float(seg["ns_per_us"]) * int(seg["board0_us"])))
	d_s = (lab0 - (host_ns + TAI_UTC_S * 1_000_000_000)) / 1e9
	out = dict(pc_utc=str(at), lab_at_board_0=TaiText(lab0), difference_s=round(d_s, 3))
	if abs(d_s) <= AGREE_S:
		out.update(status="agrees", said="the box's lab time is the PC's clock + 37 s, to {:+.1f} s".format(d_s))
	elif abs(abs(d_s) - TAI_UTC_S) <= AGREE_S:
		out.update(status="37 s off", said="its lab time is {:+.1f} s off the PC's clock + 37 s: a box or grandmaster "
			"on UTC, not TAI (an unset TAI offset)".format(d_s))
	else:
		out.update(status="not cross-checked", said="the PC's clock is {:+.1f} s off the box's lab time - 37 s, too "
			"far to tell a 37 s error from the PC's own".format(d_s))
	return out


# ------------------------------------------------------------------ streams

def Cameras(folder):
	"""[(name, its folder)] for every camera folder with an aligned.csv."""
	return sorted((os.path.basename(os.path.dirname(p)), os.path.dirname(p))
		for p in glob.glob(os.path.join(glob.escape(folder), "*", "aligned.csv")))


def Quoted(text):
	"""Text of a file's own as it can be printed and written: half of a character pair (\\ud800) can't be."""
	return str(text).encode("utf-8", "replace").decode()


def Alignment(folder):
	"""
	(alignment.json, why it can't be gone by). Read once, for every camera: campy-align can be writing it again
	meanwhile, and two readings would be of two runs. One made from other frame times than a camera's here is an earlier
	recording's, in the same folder (sessionFolder: false), and is gone by for none of them: its cameras were placed
	against each other. Both recordings' frames are numbered 1 to n, so nothing else in it need differ.
	"""
	from campy import align
	try:
		with open(os.path.join(folder, "alignment.json"), encoding="utf-8") as f:
			data = strictjson.load(f)
	except OSError as e:
		return None, "alignment.json can't be read ({})".format(e.strerror or e)
	except (ValueError, RecursionError): # the second: nested too deep
		return None, "alignment.json was cut short"
	if not isinstance(data, dict) or not isinstance(data.get("cameras"), dict):
		return None, "alignment.json doesn't describe the cameras"
	try:
		other = align.OtherTimes(folder, data)
	except OSError as e:
		return None, "a camera's frame times can't be read ({}), so nothing says that alignment.json is of them".format(
			e.strerror or e)
	if other:
		return None, "alignment.json is not of {} frame times (an earlier recording's, in the same folder?)".format(
			", ".join(Quoted(name) + "'s" for name in other))
	return data, None


def Unplaced(folder, alignment):
	"""
	{its folder's name: why} of every triggered camera with no lab time to give because campy-align didn't put it on the
	trigger's timeline. Without an aligned.csv, Cameras alone leaves such a camera out, and the recording's status with
	it. A camera that isn't triggered (a RatCam, one that free-runs) has no trigger to keep to, and is not one of these.
	"""
	from campy import align
	why, aligned = {}, {str(k): c for k, c in (alignment or {}).get("cameras", {}).items() if isinstance(c, dict)}
	folders = {os.path.basename(os.path.dirname(p)) for name in ("metadata.csv", "frametimes.npy", "aligned.csv") for p in
		glob.glob(os.path.join(glob.escape(folder), "*", name))}
	names = {}
	for at in sorted(folders):
		cam_folder = os.path.join(folder, at)
		try:
			meta = align.ReadMetadata(os.path.join(cam_folder, "metadata.csv"))
		except (OSError, ValueError, csv.Error):
			meta = None # a copy that stopped, say: it may be a triggered camera's
		names[str((meta or {}).get("cameraName", at))] = at
		if meta is not None and (str(meta.get("cameraMake", "")) == "ratcam" or str(meta.get("cameraTrigger", "None")) == "None"):
			continue
		cam = aligned.get(str((meta or {}).get("cameraName", at)), {}) # by its name, not its folder's
		if meta is None and not cam and not os.path.isfile(os.path.join(cam_folder, "frametimes.npy")):
			continue # no camera's folder
		if cam.get("trigger_check") == "refused": # even with an aligned.csv still there: an earlier campy-align's
			why[at] = "campy-align: {}. None of its frames has a trigger, nor a lab time".format(Quoted(cam.get("trigger_check_why")))
		elif not os.path.isfile(os.path.join(cam_folder, "aligned.csv")):
			why[at] = "alignment.json says it is aligned, but its aligned.csv is gone: run campy-align again" if \
				cam.get("aligned") else "campy-align could not align it: {}".format("; ".join(map(Quoted, cam["warnings"]))) if \
				cam.get("warnings") and isinstance(cam["warnings"], list) else "it has no frametimes.npy, so campy-align can't align " \
				"it" if not os.path.isfile(os.path.join(cam_folder, "frametimes.npy")) else "it has no aligned.csv: run campy-align"
	for name, cam in aligned.items(): # one whose folder is gone
		if name not in names and cam.get("trigger_check") is not None and cam.get("make") != "ratcam":
			why[Quoted(name)] = "alignment.json names it, and its folder isn't in the recording"
	return dict(sorted(why.items()))


def AudioFiles(folder):
	"""[(name, wav, channel in the file)] for the sync channel's .wav files (as the post step's audio reads them)."""
	from campy import avisoft
	audio = os.path.join(folder, avisoft.FOLDER)
	if not os.path.isdir(audio):
		return []
	channel = int((avisoft.Recorded(folder) or {}).get("sync_channel") or 1)
	own = os.path.join(audio, "ch{}".format(channel))
	wavs = sorted(avisoft.Wavs(own) if os.path.isdir(own) else (p for p in avisoft.Wavs(audio)
		if os.path.dirname(p) == audio))
	name = lambda w: "audio" if len(wavs) == 1 else "audio_" + os.path.splitext(os.path.basename(w))[0]
	return [(name(w), w, 1 if os.path.isdir(own) else channel) for w in wavs]


def ParseStream(text):
	"""--stream KIND:NAME=PATH (KIND: optional, "other" by default) as (kind, name, path)."""
	if "=" not in text:
		raise LabSyncError("--stream {!r}: KIND:NAME=PATH, e.g. openephys:probeA=\"Record Node 101\"".format(text))
	head, path = text.split("=", 1)
	kind, name = head.split(":", 1) if ":" in head else ("other", head)
	if kind not in KINDS:
		raise LabSyncError("--stream {!r}: kind {!r}, not one of {}".format(text, kind, ", ".join(KINDS)))
	if not name or not name.replace("_", "").replace("-", "").isalnum():
		raise LabSyncError("--stream {!r}: a name of letters, digits, - and _ (it names the file it writes)".format(
			text))
	return kind, name, path


def Alike(name):
	"""
	The same text for every name a disk may take for this one: Windows and macOS ignore case, and macOS how an accent is
	encoded too (one character, or a letter and its accent: a folder's name and a typed one can differ in that).
	"""
	return unicodedata.normalize("NFD", unicodedata.normalize("NFD", name).casefold())


def CheckNames(names):
	"""
	Refuses two streams whose <name>_labtime.csv would be one file on some disk (Alike): the second stream would write
	over the first.
	"""
	alike = {}
	for name in names:
		alike.setdefault(Alike(name), []).append(name)
	said = [", ".join(same) for same in alike.values() if len(same) > 1]
	if said:
		raise LabSyncError("two streams named alike: {} (each writes <name>{}, which is one file for names that differ "
			"only in case, on Windows and macOS, or only in how an accent is encoded, on macOS). Give one another name; nothing was written.".format("; ".join(said), SUFFIX))


def Grade(kind, error_us, not_verified, problem=None, worst=None):
	target = TARGETS_US.get(kind)
	if problem:
		return problem, target
	if target is None:
		return "reported", None
	if (error_us is not None and error_us > target) or (worst or {}).get("over"):
		return "fails", target
	if not_verified:
		return "not verified", target
	return "meets", target


def ClockError(cf):
	"""The board -> lab fit's residuals at the 99th percentile, us."""
	p99 = (cf.fit.get("residuals") or {}).get("p99_ns")
	return None if p99 is None else float(p99) / 1000


def BoxStretches(cf):
	"""
	The box's fit piece by piece: (from board us, to board us, how far off lab time it may be, us: clockfile.PiecesOff).
	"""
	from campy.iobox import clockfile
	segs = cf.fit.get("segments") or []
	return (np.array([s["from_board_us"] for s in segs], np.int64), np.array([s["to_board_us"] for s in segs], np.int64),
		clockfile.PiecesOff(cf.fit) / 1000)


def OnePulseMoves(board_us, res_us, at_us):
	"""
	How far, us, one pulse on its own may have moved a fitted line at the board times at_us, at its worst: the most the line
	there changes when any one of its pulses (board_us, with their residuals res_us from it) is left out. One of fifty that
	came late moves its line by about a fiftieth of how late it is, up to a twelfth at the ends; one of five or six, as in a
	stream's short last piece, by up to half, and the pulses beside it hardly show it.
	"""
	x, r = np.asarray(board_us, np.float64), np.asarray(res_us, np.float64)
	if len(x) < 3 or x[-1] <= x[0]:
		return 0.0
	mean = x.mean()
	x, at = x - mean, np.asarray(at_us, np.float64) - mean
	own = 1 / len(x) + x ** 2 / (x @ x) # each pulse's weight in the line at its own time
	there = 1 / len(x) + np.outer(at, x) / (x @ x) # and at each of at_us
	return float(np.abs(there * (r / np.maximum(1 - own, 1e-9))).max())


def Joins(cmap, board_us, runs, local):
	"""
	How far off each piece of the recorder's fit (runs: its pulses) is, us: local, its line's worst offset from its own
	pulses, or how far its line is from its neighbour's where the two meet, if that is more. A recorder that loses samples
	within a second or so of a join leaves each piece a clean line, and only they no longer meet. What they are apart by is
	put down to the less clean of the two, so a bent piece isn't held against a sound one beside it. Not across a hole of
	HOLE_S or more, over which honest clocks part too.
	"""
	out = np.array(local, np.float64)
	for i in range(len(runs) - 1):
		before, after = board_us[runs[i][-1]], board_us[runs[i + 1][0]]
		j, k = cmap.Segment(before / 1e6), cmap.Segment(after / 1e6)
		if j != k and after - before < HOLE_S * 1e6:
			(a0, b0), (a1, b1), at = cmap.lines[j], cmap.lines[k], (before + after) / 2e6
			apart = abs((a1 + b1 * at) - (a0 + b0 * at)) * 1e6
			worse = i if local[i] >= local[i + 1] else i + 1
			out[worse] = max(out[worse], apart)
	return out


def WorstStretch(kind, cf, board_us, status, res_us=None, cmap=None):
	"""
	The stretch of about STRETCH_S of a stream that is worst off lab time, for labclock.json, or None when none can be
	told: board_us and status, the stream's rows in time order; res_us, their residuals from the recorder's own fit, and
	cmap, that fit (None for a camera, which has none of its own). A stretch's error is how far the two fits are from the
	edges around them, at its worst (clockfile.LocalOffset), or how far one pulse may have moved the recorder's
	(OnePulseMoves), or the recorder's from its neighbours' where they meet (Joins), as a root sum of squares. "over": how
	many of the "of" stretches are over the stream's target.
	"""
	from campy.iobox import clockfile
	lo, hi, box = BoxStretches(cf)
	on = np.flatnonzero(status != "none")
	if not len(lo) or not len(on):
		return None
	b = board_us[on]
	if res_us is None: # a camera: the box's own pieces, those with a frame in them
		use = np.flatnonzero((hi >= b[0]) & (lo <= b[-1]))
		starts, ends, own, off = np.maximum(lo[use], b[0]), np.minimum(hi[use], b[-1]), np.zeros(len(use)), box[use]
	else:
		if len(cmap.lines) < 2: # one line for all of it
			piece = ((b - b[0]) // int(STRETCH_S * 1e6)).astype(np.int64)
		else:
			piece = cmap.Segment(b / 1e6)
		cut = np.flatnonzero(np.diff(piece)) + 1
		runs = np.split(np.arange(len(b)), cut)
		starts, ends = np.array([b[r[0]] for r in runs]), np.array([b[r[-1]] for r in runs])
		line = cmap.Segment(board_us / 1e6) # each row's line, those with no lab time included: they are in its fit too
		if len(cmap.lines) > 1: # but not the 1 or 2 of a piece too short for a line: the one before goes on through them
			window = np.unique(board_us // int(STRETCH_S * 1e6), return_inverse=True, return_counts=True)
			line = np.where(window[2][window[1]] >= 3, line, -1)
		at = cmap.Segment(b / 1e6)
		own = Joins(cmap, b, runs, [max(np.abs(clockfile.LocalOffset(res_us[on][r])).max(), OnePulseMoves(*(x[line ==
			at[r[0]]] for x in (board_us, res_us)), b[r[[0, -1]]])) for r in runs])
		off = np.array([box[(hi >= s) & (lo <= e)].max(initial=0.0) for s, e in zip(starts, ends)])
	if not len(starts):
		return None
	total = np.hypot(own, off)
	i, target = int(np.argmax(total)), TARGETS_US.get(kind)
	start, end = int(starts[i]), int(ends[i])
	if res_us is not None and off[i] > own[i]: # the box's fault: name its piece, which two of the recorder's can touch
		touching = np.flatnonzero((hi >= start) & (lo <= end))
		p = touching[np.argmax(box[touching])]
		start, end = max(int(lo[p]), int(b[0])), min(int(hi[p]), int(b[-1]))
	lab, _ = cf.Lab(np.array([start, end]))
	return dict(from_board_us=start, to_board_us=end, from_lab_ns=int(lab[0]), to_lab_ns=int(lab[1]),
		from_tai=TaiText(int(lab[0])), to_tai=TaiText(int(lab[1])), recorder_to_board=round(float(own[i]), 2),
		board_to_lab=round(float(off[i]), 2), total=round(float(total[i]), 2),
		over=0 if target is None else int((total > target).sum()), of=len(total))


def StretchNote(kind, worst):
	"""What to say of a stream's worst stretch when it is over the target, as a list for its notes."""
	if not worst or not worst["over"]:
		return []
	return ["{} of its {} stretches of about {:g} s {} off lab time by more than its target of {:g} us, the worst by {:.0f} us: "
		"{} to {} TAI (board time {:.0f} to {:.0f} s){}".format(worst["over"], worst["of"], STRETCH_S, "is" if worst["over"] ==
		1 else "are", TARGETS_US[kind], worst["total"], worst["from_tai"], worst["to_tai"], worst["from_board_us"] / 1e6,
		worst["to_board_us"] / 1e6, "" if worst["recorder_to_board"] < worst["board_to_lab"] else ". Its own pulses don't lie "
		"on one line there: the recorder lost samples, or a pulse came at the wrong time")]


def Combine(*us):
	us = [u for u in us if u is not None]
	return float(np.sqrt(np.sum(np.square(us)))) if us else None


def ClockWindows(cf, board_us, status, lab):
	"""
	The stretches of a run of board times (in time order) that the box's fit doesn't verify: status "gap" (bridged,
	with the gap's reason) and "none" (no lab time at all: before the fit's first edge or after its last).
	[{from/to_lab_ns (None where there is no lab time), from/to_board_us, why}].
	"""
	out = []
	for kind in ("gap", "none"):
		idx = np.flatnonzero(status == kind)
		if not len(idx):
			continue
		for r in np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1):
			b0, b1 = int(board_us[r[0]]), int(board_us[r[-1]])
			if kind == "gap":
				why = "the box's fit: " + next((g["why"] for g in cf.fit.get("gaps", []) if g["from_board_us"] <= b0 and
					b1 <= g["to_board_us"]), "a gap in it")
				out.append(dict(from_lab_ns=int(lab[r[0]]), to_lab_ns=int(lab[r[-1]]), from_board_us=b0, to_board_us=b1,
					why=why))
			else:
				out.append(dict(from_lab_ns=None, to_lab_ns=None, from_board_us=b0, to_board_us=b1, why="no lab time: "
					"outside the box's fit ({} of its {} here, board time {:.1f} to {:.1f} s)".format(len(r), "rows",
					b0 / 1e6, b1 / 1e6)))
	return sorted(out, key=lambda w: w["from_board_us"])


def TriggerDoubt(cam_folder, alignment, period_us):
	"""
	Why a camera may not have kept to the trigger, or None when campy-align cleared it (alignment.json's trigger_check).
	StartDoubt says what is wrong with the file itself.
	"""
	cam = (alignment or {}).get("cameras", {}).get(CameraName(cam_folder))
	if not isinstance(cam, dict):
		return None
	off = "its frames' lab times could be whole frame periods ({:.1f} ms each) off, more and more".format(period_us / 1e3)
	if cam.get("trigger_check") == "passed":
		return None
	if cam.get("trigger_check") == "unconfirmed":
		return "campy-align can't say that it kept to the trigger: {}. If it didn't, {}".format(Quoted(cam.get("trigger_check_why")),
			off)
	return "alignment.json is from a campy-align that didn't check whether the cameras kept to the trigger. If this one " \
		"didn't, {}. Run campy-align again".format(off)


def CameraName(cam_folder):
	"""A camera's name in alignment.json: its cameraName, which its folder has too unless someone renamed it."""
	from campy import align
	name = os.path.basename(cam_folder)
	try:
		return str(align.ReadMetadata(os.path.join(cam_folder, "metadata.csv")).get("cameraName", name))
	except (OSError, ValueError, csv.Error):
		return name


def StartDoubt(cam_folder, alignment, unread, rows, period_us):
	"""
	Why the trigger numbers in a camera's aligned.csv (its rows) can't be stood behind, or None when they can.
	campy-align counts a camera's triggers from its first frame's, and only alignment.json, from the same run, says how
	sure that first one is: sure when the camera was grabbing before the trigger started, or was placed by arrival
	times, with no doubt, against one that was.
	"""
	any_number = "every frame's lab time could be a whole number of frame periods ({:.1f} ms each) off".format(
		period_us / 1e3)
	if alignment is None:
		return "{}, so nothing says how sure its first frame's trigger is: {}. Run campy-align again".format(unread,
			any_number)
	try:
		ready, ref = alignment.get("ready_before_trigger"), alignment.get("starts_from")
		cam = alignment["cameras"][CameraName(cam_folder)]
		how, unsure, frames = cam["start_from"], cam["start_unsure"], cam["frames"]
		ends = [None if x is None else float(x) for x in (cam["first_trigger"], cam["last_trigger"])]
		# Only what campy-align writes counts as saying so: a null start_unsure isn't "sure", nor NaN any trigger's number
		if not isinstance(unsure, bool) or not isinstance(frames, int) or not isinstance(ready, (list, type(None))) or \
				not all(x is None or np.isfinite(x) for x in ends):
			raise ValueError("not as campy-align writes it")
	except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
		return "alignment.json doesn't say how sure its first frame's trigger is: {}. Run campy-align again".format(
			any_number)
	mine = [float(rows[0]["trigger"]), float(rows[-1]["trigger"])] if rows else [None, None]
	if frames != len(rows) or any((a is None) != (b is None) or a is not None and abs(a - b) > 0.001
			for a, b in zip(ends, mine)):
		return "its aligned.csv isn't the one alignment.json describes ({} frames, triggers {} to {}; aligned.csv has {}, " \
			"{} to {}), so nothing says how sure its first frame's trigger is: {}. Run campy-align again".format(frames,
			*ends, len(rows), *mine, any_number)
	if unsure:
		return "campy-align placed its first frame by arrival times, and that could be off by one trigger " \
			"(alignment.json's start_unsure): every frame's lab time could be one frame period ({:.1f} ms) off".format(
			period_us / 1e3)
	if how in ("ready before the trigger", "the trigger's count") or (how == "arrival times" and ref is not None and
			ref in (ready or [])):
		return None
	if how == "arrival times":
		return "campy-align placed its first frame by arrival times, but against no camera known to have been grabbing " \
			"before the trigger started, so its trigger 1 may not be the trigger's first pulse: {}".format(any_number)
	return "campy-align had no arrival times for it and assumed it started at the trigger's first pulse: {}".format(
		any_number)


def Describes(alignment, cam_folder, rows):
	"""Whether alignment.json has this camera, and as these rows of its aligned.csv: as many frames, from and to the same triggers."""
	try:
		cam = alignment["cameras"][CameraName(cam_folder)]
		return cam["frames"] == len(rows) and all(abs(float(cam[key]) - float(row["trigger"])) <= 0.001 for key, row in
			(("first_trigger", rows[0]), ("last_trigger", rows[-1])))
	except (KeyError, TypeError, ValueError, IndexError, OverflowError):
		return False


def CameraStream(folder, name, cam_folder, cf, rule, alignment, unread, seen=None):
	"""
	One camera's frames on lab time: (record, rows). seen: a list for (the board us of the last trigger it has a frame of,
	what to say of it), for TriggerRan: when it kept to the trigger, and alignment.json describes this aligned.csv. Not knowing for
	certain which trigger its first frame is doesn't matter for that: it is off by one at most, or counted from too late.
	"""
	from campy.iobox import clockfile
	source = os.path.relpath(os.path.join(cam_folder, "aligned.csv"), folder)
	try:
		with open(os.path.join(cam_folder, "aligned.csv"), newline="") as f:
			rows = list(csv.DictReader(f))
		frames = np.array([int(r["frame"]) for r in rows], np.int64)
		trig = np.array([float(r["trigger"]) for r in rows], np.float64)
	except (OSError, ValueError, KeyError, TypeError) as e: # a row cut short, or no such column
		return Finish(dict(name=name, kind="camera", source=source, recorder_to_board=dict(problem="{} can't be read "
			"({}: {}): was it cut short? Run campy-align again".format(source, type(e).__name__, e))), None, [],
			"no match"), None
	k = np.floor(trig - 1).astype(np.int64) # triggers count from 1; frame k (from 0) of the rule
	board = np.asarray(rule.RiseUs(k), np.float64) + (trig - 1 - k) * rule.MeanPeriodUs()
	board_us = np.rint(board).astype(np.int64)
	doubt = StartDoubt(cam_folder, alignment, unread, rows, rule.MeanPeriodUs())
	slow = TriggerDoubt(cam_folder, alignment, rule.MeanPeriodUs())
	doubts = [d for d in (doubt, slow) if d is not None]
	record = dict(name=name, kind="camera", source=source, frames=int(len(frames)), recorder_to_board=dict(how="the trigger plan ({}): exact on the board{}".format(
		rule.Describe(), ", if its frames' triggers are right" if slow is not None else "" if doubt is None else
		", if its first frame's trigger is right"), start_doubt=doubt, trigger_doubt=slow))
	outside = np.array([r.get("between_pulses", "1") != "1" for r in rows], bool) # a RatCam's, before or after its pulses
	if seen is not None and slow is None and Describes(alignment, cam_folder, rows) and not outside.all():
		at = int(board_us[~outside].max())
		seen.append((at, "{} has frames of its pulses to board time {:.1f} s".format(name, at / 1e6), True))
	if cf is None:
		return Finish(record, None, [], "no lab time"), None
	lab, status = cf.Lab(board_us)
	windows = ClockWindows(cf, board_us, status, lab)
	have = np.flatnonzero(status != "none")
	if doubts and len(have):
		windows[:0] = [dict(from_lab_ns=int(lab[have[0]]), to_lab_ns=int(lab[have[-1]]),
			from_board_us=int(board_us[have[0]]), to_board_us=int(board_us[have[-1]]), why=d) for d in doubts]
		status = np.where(status == "fit", "unsure", status)
	# A RatCam's frames before its first SYNC pulse or after its last: campy-align carries those on at the rate of its pulses
	# on the camera's own clock. For REACH_S that is as good as the box's own fit past its ends; further off, nothing verifies it
	if outside.any():
		pulsed = board_us[~outside]
		near = np.zeros(len(rows), bool) if not len(pulsed) else (board_us >= pulsed.min() - clockfile.REACH_S * 1e6) & (
			board_us <= pulsed.max() + clockfile.REACH_S * 1e6)
		outside &= ~near
	idx = np.flatnonzero(outside & (status != "none"))
	for run in np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1) if len(idx) else ():
		windows.append(dict(from_lab_ns=int(lab[run[0]]), to_lab_ns=int(lab[run[-1]]), from_board_us=int(board_us[run[0]]),
			to_board_us=int(board_us[run[-1]]), why="{} frames more than {:g} s {} its SYNC pulses: placed by the camera's own "
			"clock, with no pulse to check it".format(len(run), clockfile.REACH_S, "before" if not (~outside[:run[0]]).any() else
			"after")))
	status = np.where(outside & (status == "fit"), "unsure", status)
	out = [dict(frame=int(f), trigger=t, board_us=int(b), lab_ns=int(l) if s != "none" else "", status=s)
		for f, t, b, l, s in zip(frames, (r["trigger"] for r in rows), board_us, lab, status)]
	none = int((status == "none").sum())
	record.update(Span(lab, status), frames_without_lab_time=none)
	if outside.any():
		record["frames_far_from_pulses"] = int(outside.sum())
	err = ClockError(cf)
	# With its triggers in doubt, the camera's own part has no estimate, nor has the total
	record["error_p99_us"] = dict(recorder_to_board=0.0, board_to_lab=err, total=err) if not doubts else dict(
		recorder_to_board=None, board_to_lab=err, total=None)
	return Finish(record, err, windows, "no lab time" if none == len(frames) else None,
		worst=WorstStretch("camera", cf, board_us, status)), out


def Span(lab, status):
	have = status != "none"
	if not have.any():
		return dict(start_lab_ns=None, end_lab_ns=None)
	lo, hi = int(lab[have].min()), int(lab[have].max())
	return dict(start_lab_ns=lo, end_lab_ns=hi, start_tai=TaiText(lo), end_tai=TaiText(hi))


def Finish(record, error_us, windows, problem=None, notes=(), worst=None):
	verdict, target = Grade(record["kind"], error_us, windows, problem, worst)
	record.update(not_verified=windows, verdict=verdict, target_us=target, notes=list(notes))
	if worst is not None:
		record["worst_stretch"] = worst
		record["notes"] += StretchNote(record["kind"], worst)
	return record


def Strays(rises, result):
	"""
	The runs of STRAY_PULSES or more of a recorder's sync pulses, one after the other, that match nothing in the plan though
	the pulses on either side do, or though a pulse beside them matches one badly (by chance): the file lost or gained time
	there. [(the matched rises just before and just after, None where there is none; how many; the badly matched ones)].
	Not the pulses on one side only of all that match: a file can hold another recording's too.
	"""
	at = np.flatnonzero(result["good"])
	at = at[np.argsort(rises[at])]
	hit, out = result["pulse"][at] >= 0, []
	for run in Runs(~hit):
		if len(run) < STRAY_PULSES:
			continue
		a, b = run[0], run[-1]
		beside = np.r_[at[max(a - STRAY_PULSES + 1, 0):a], at[b + 1:b + STRAY_PULSES]]
		beside = beside[result["pulse"][beside] >= 0]
		bad = beside[np.abs(result["residual_us"][beside]) > BAD_MATCH_US]
		if (a > 0 and b < len(at) - 1) or len(bad):
			out.append((at[a - 1] if a else None, at[b + 1] if b < len(at) - 1 else None, len(run), bad))
	return out


def Runs(which):
	"""The runs of neighbouring rows that which (a mask) marks: their indices, a list for each run."""
	idx = np.flatnonzero(which)
	return np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1) if len(idx) else []


def TriggerRan(folder, sync, cf, seen=()):
	"""
	How long the trigger made its pulses, by what says so apart from the recorder being judged: {"end": its very end, board us,
	from campy-box's log, or None; "log": what to say of that log without one; "seen": [(board us, who says it, whether its own
	end can be the trigger's)], each of them a time it still ran}. seen: what the cameras (CameraStream) and the other recorders
	(RecorderStreams) show; the box's own stamps of its sync line (route a) are added.
	"""
	from campy import syncmatch, triggercheck
	ran = dict(end=None, log="campy-box's log doesn't have its end", seen=list(seen))
	unread = []
	end = triggercheck.CamerasEnd(folder, unread)
	if unread:
		ran["log"] = "campy-box's log can't be read just now ({}: is it open in another program?)".format(unread[0].strerror or unread[0])
	try:
		until = int(end["board_us"]) - int(sync["t0_board_us"])
		if abs(until - int(end["frames"]) * syncmatch.FrameRule.Read(sync).MeanPeriodUs()) < 1e6: # else another recording's
			ran["end"] = until
	except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
		pass # no such record, or one that isn't as campy-box writes it
	fit = (None if cf is None else cf.data["fits"].get("a")) or {}
	stamped = [int(s["to_board_us"]) for s in fit.get("segments") or []]
	try: # the fit leaves out what it stamped in a holdover. So many pulses stamped: the last is that many into the train at least
		pulses = int(fit["inputs"]["matched"])
		stamped.append(int(syncmatch.Gaps(sync["seed"], sync["min_gap_ms"], sync["max_gap_ms"], pulses).sum()) * 1000 if pulses > 0 else 0)
	except (KeyError, TypeError, ValueError, OverflowError):
		pass
	if stamped:
		ran["seen"].append((max(stamped), "the box stamped its sync pulses to board time {:.1f} s".format(max(stamped) / 1e6), True))
	return ran


def EndHoles(span, rec_s, board_us, strays, cmap, ran):
	"""
	Where a recorder's sync line was out at its file's start or end while the trigger ran: [(from, to: recorder s; from, to:
	board us; why)], and what of its ends can't be told, for its notes. span: when its file starts and ends (recorder s;
	None: it doesn't say); rec_s and board_us: its matched pulses; strays: its other pulses (recorder s); ran: TriggerRan's.
	The trigger starts at board time 0. A file's start before that, or its end after the trigger's, misses no pulse.

	What shows that the trigger still ran, 5 s or more after the recorder's last pulse, shows a hole. A camera or the box's stamps
	that end with that pulse, to 5 s, show that the trigger did. What ended before it, a camera unplugged earlier, shows neither;
	nor does another recorder that ends with it, since one cable can carry the sync line to both.
	"""
	limit, last = HOLE_S * 1e6, board_us[-1]
	end, by = ran["end"], "campy-box's log has its end"
	later = [s for s in ran["seen"] if s[0] - last >= limit]
	if later and (end is None or max(later)[0] - end >= limit):
		end, by, _ = max(later)
	elif end is not None:
		by += " at board time {:.1f} s".format(end / 1e6)
	beside = [] if end is not None else [s for s in ran["seen"] if s[2] and s[0] - last > -limit]
	if span is None:
		if board_us[0] < limit and (beside or end is not None and end - last < limit):
			return [], []
		return [], ["its file doesn't say when the recorder started and stopped (a list of edge times, or a Record Node's "
			"events without the sample numbers of its continuous data): whether its sync line was out before its first pulse (board time {:.1f} s) or after its last ({:.1f} s) can't be "
			"told".format(board_us[0] / 1e6, last / 1e6)]
	holes, notes = [], []
	starts, stops = cmap.ToBoard(np.array(span, np.float64)) * 1e6
	No = lambda a, b: "the recorder's sync line: no pulse{}".format(" of the plan" if ((strays > a) & (strays < b)).any() else "")
	due = max(starts, 0.0)
	if board_us[0] - due >= limit:
		at = max(span[0], float(cmap.ToRecorder(due / 1e6)))
		holes.append((at, rec_s[0], due, board_us[0], "{} in the first {:.1f} s that its file and the trigger both ran (plugged in "
			"late?)".format(No(at, rec_s[0]), (board_us[0] - due) / 1e6)))
	over = (stops - last) / 1e6
	if over < HOLE_S:
		return holes, notes
	if end is not None:
		until = min(stops, end)
		if until - last >= limit:
			at = min(span[1], float(cmap.ToRecorder(until / 1e6)))
			holes.append((rec_s[-1], at, last, until, "{} in the last {:.1f} s that its file and the trigger both ran (unplugged?): "
				"{}".format(No(rec_s[-1], at), (until - last) / 1e6, by)))
	elif beside:
		notes.append("its file runs on for {:.1f} s after its last pulse. {}; that is taken as after the trigger stopped, since {} "
			"too, and nothing shows it running later".format(over, ran["log"], max(beside)[1]))
	else:
		holes.append((rec_s[-1], span[1], last, stops, "{} in the last {:.1f} s of its file, and nothing says whether the trigger had "
			"stopped by then: {}, and {}".format(No(rec_s[-1], span[1]), over, ran["log"], "nothing shows it running any later ({})".format(
			max(ran["seen"])[1]) if ran["seen"] else "the box stamped no sync pulse, and no camera or other recorder shows it")))
	return holes, notes


def MatchRecorder(folder, kind, name, path, sync, max_rate_error, wav_channel=1, oe_line=1, oe_stream=None, end_us=None):
	"""
	One recorder's sync line matched to the plan: (its record so far, (its rises, what is known of it, syncmatch.Match's
	result)), or (its record, None) when it can't be. end_us: the trigger's very end, when known (TriggerRan). No pulse is
	planned after it: what comes later on the line is another recording's.
	"""
	from campy import syncmatch
	record = dict(name=name, kind=kind, source=os.path.relpath(path, folder) if os.path.abspath(path).startswith(
		os.path.abspath(folder) + os.sep) else path)
	try:
		syncmatch.FrameRule.Read(sync) # Match reads it too: a rule it can't read is reported, as it is for the cameras
	except ValueError as e:
		record["recorder_to_board"] = dict(problem="sync.json: {}".format(e))
		return Finish(record, None, [], "no match"), None
	try:
		# The fit takes off the sync edges' rounding; the rows name the samples as recorded
		rises, falls, recorder = syncmatch.ReadSync(path, wav_channel=wav_channel, oe_line=oe_line, oe_stream=oe_stream)
		rate = recorder["sample_rate_hz"]
		if rate:
			record["stated_rate_hz"] = rate
		if "stream" in recorder:
			record.update(stream=recorder["stream"], line=oe_line)
		record.update(edge_rounding_us=round(recorder["edge_rounding_s"] * 1e6, 3), edge_rounding_from=recorder[
			"edge_rounding_from"], data_delay_us=recorder["data_delay_us"], data_delay=syncmatch.NO_DATA_DELAY)
		if recorder["span_unread"]: # the stream's own files again: how long it recorded can't be told
			raise ValueError(recorder["span_unread"])
		result = syncmatch.Match(rises, sync, falls, max_rate_error=max_rate_error, rounding_s=recorder["edge_rounding_s"],
			until_s=None if end_us is None else end_us / 1e6)
	except SystemExit as e:
		why = str(e.code if e.code is not None else e)
		if "Too few sync pulses" in why or "fits the plan" in why:
			why += (" If the recorder's stated sample rate may be wrong by more than {:g}%, try a larger "
				"--max-rate-error.".format(max_rate_error * 100))
		record["recorder_to_board"] = dict(problem=why)
		return Finish(record, None, [], "no match"), None
	except (OSError, ValueError, EOFError) as e: # numpy's, for a .npy cut short: this stream's problem, not the others'
		record["recorder_to_board"] = dict(problem="its files can't be read ({}: {}): was a copy of them cut short?"
			.format(type(e).__name__, e))
		return Finish(record, None, [], "no match"), None
	return record, (rises, recorder, result)


def RecorderStreams(folder, todo, sync, cf, seen, args):
	"""
	Every recorder (todo: (kind, name, path, its .wav's channel)) on lab time, each (record, rows). All are matched first, so
	that each one's last pulse says of the others that the trigger still ran then: a recorder beside it, or the next file of its
	own. seen: the cameras' (CameraStream).
	"""
	end = TriggerRan(folder, sync, cf)["end"]
	found = [MatchRecorder(folder, kind, name, path, sync, args.max_rate_error, channel, args.oe_line, args.oe_stream, end)
		for kind, name, path, channel in todo]
	last = []
	for (kind, name, _, _), (_, match) in zip(todo, found):
		if match is not None:
			rises, _, result = match
			at = float(result["map"].ToBoard(rises[result["pulse"] >= 0].max()))
			last.append((int(at * 1e6), "{} has its pulses to board time {:.1f} s".format(name, at), False))
		else:
			last.append(None)
	out = []
	for i, (kind, name, path, channel) in enumerate(todo):
		ran = TriggerRan(folder, sync, cf, seen + [s for j, s in enumerate(last) if s is not None and j != i])
		out.append(RecorderStream(folder, kind, name, path, sync, cf, args.max_rate_error, channel, args.oe_line, args.oe_stream, ran,
			found[i]))
	return out


def RecorderStream(folder, kind, name, path, sync, cf, max_rate_error, wav_channel=1, oe_line=1, oe_stream=None, ran=None,
		found=None):
	"""One recorder put on lab time: (record, rows). ran: TriggerRan's. found: MatchRecorder's, when that has run."""
	ran = ran or TriggerRan(folder, sync, cf)
	record, match = found or MatchRecorder(folder, kind, name, path, sync, max_rate_error, wav_channel, oe_line, oe_stream, ran["end"])
	if match is None:
		return record, None
	rises, recorder, result = match
	rate = recorder["sample_rate_hz"]
	matched = result["pulse"] >= 0
	rec_s = rises[matched]
	res = result["residual_us"][matched]
	notes = []
	match = dict(rises=int(len(rises)), matched=int(matched.sum()), missing=int(len(result["missing"])),
		extra=int((~matched).sum()), mode=result["mode"], drift_ppm=round(result["drift_ppm"], 3),
		residual_p99_us=round(_P99(res), 2), residual_max_us=round(float(np.nanmax(np.abs(res))), 2),
		offset_s=round(result["offset_s"], 7))
	if abs(result["drift_ppm"]) >= OFF_RATE_PPM:
		true = None if rate is None else rate * result["rate"]
		notes.append("the recorder's clock ran {:+,.0f} ppm off its stated rate{}: its stated rate is wrong; the "
			"fit uses the pulses, so its times are right".format(result["drift_ppm"], "" if true is None else
			" (it says {:g} Hz, it ran at {:.1f} Hz)".format(rate, true)))
	record["recorder_to_board"] = match
	# The recorder's own holes: no matched pulse for HOLE_S or more, by its clock or by the board's; or two pulses further
	# apart on the board's than on its own, however close: it stopped sampling, its file goes straight on, and no time between
	# those two is right
	order = np.argsort(rec_s)
	rec_s, res = rec_s[order], res[order]
	board = result["map"].ToBoard(rec_s) * 1e6
	board_us = np.rint(board).astype(np.int64)
	apart, on_board = np.diff(rec_s), np.diff(board) / 1e6
	lost = on_board - apart / result["rate"]
	holes = np.flatnonzero((apart >= HOLE_S) | (on_board >= HOLE_S) | (lost >= PAUSED_S))

	def HoleWhy(i):
		if lost[i] < PAUSED_S:
			return "the recorder's sync line: no pulse for {:.1f} s (unplugged?)".format(apart[i])
		return "the recorder stopped sampling for about {:.1f} s and its file goes straight on: no time in the {:.1f} s of it " \
			"between these two pulses is right".format(lost[i], apart[i])
	out_at_ends, said = EndHoles(recorder["span_s"], rec_s, board, np.sort(rises[~matched & result["good"]]), result["map"], ran)
	notes += said
	windows = []
	if cf is None:
		for i in holes:
			windows.append(dict(from_recorder_s=round(float(rec_s[i]), 6), to_recorder_s=round(float(rec_s[i + 1]), 6),
				why=HoleWhy(i)))
		windows += [dict(from_recorder_s=round(float(a), 6), to_recorder_s=round(float(b), 6), why=why) for a, b, _, _, why in
			out_at_ends]
		return Finish(record, None, windows, "no lab time", notes), None
	lab, status = cf.Lab(board_us)
	windows = ClockWindows(cf, board_us, status, lab)
	for i in holes: # a hole's end outside the box's fit has no lab time: None, as ClockWindows has it
		start, end = (int(lab[j]) if status[j] != "none" else None for j in (i, i + 1))
		windows.append(dict(from_lab_ns=start, to_lab_ns=end, from_recorder_s=round(float(rec_s[i]), 6),
			to_recorder_s=round(float(rec_s[i + 1]), 6), why=HoleWhy(i)))
	for a, b, *on_board_us, why in out_at_ends:
		ends, known = cf.Lab(np.rint(on_board_us).astype(np.int64))
		start, end = (int(t) if k != "none" else None for t, k in zip(ends, known))
		windows.append(dict(from_lab_ns=start, to_lab_ns=end, from_recorder_s=round(float(a), 6), to_recorder_s=round(float(b), 6),
			why=why))
	to_next = np.full(len(rec_s), "fit", object)
	to_next[holes] = "gap"
	row = {int(r): i for i, r in enumerate(np.flatnonzero(matched)[order])}
	for before, after, n, bad in Strays(rises, result):
		ends = [None if r is None else row[int(r)] for r in (before, after)]
		times = [None if i is None or status[i] == "none" else int(lab[i]) for i in ends]
		windows.append(dict(from_lab_ns=times[0], to_lab_ns=times[1], from_recorder_s=None if ends[0] is None else round(float(
			rec_s[ends[0]]), 6), to_recorder_s=None if ends[1] is None else round(float(rec_s[ends[1]]), 6), why="{} of the "
			"recorder's sync pulses in a row match nothing in the plan: its file lost or gained time there".format(n)))
		if ends[0] is not None:
			to_next[ends[0]] = "gap"
		for r in bad:
			i = row[int(r)]
			to_next[max(i - 1, 0):i + 1] = "gap"
			status[i] = "gap" if status[i] == "fit" else status[i]
	to_next[-1:] = ""
	out = [dict(sample="" if rate is None else int(round(r * rate)), recorder_s="{:.7f}".format(r), board_us=int(b),
		lab_ns=int(l) if s != "none" else "", status=s, to_next=t) for r, b, l, s, t in zip(rec_s, board_us, lab, status,
		to_next)]
	none = int((status == "none").sum())
	record.update(Span(lab, status))
	clock = ClockError(cf)
	err = Combine(match["residual_p99_us"], clock)
	record["error_p99_us"] = dict(recorder_to_board=match["residual_p99_us"], board_to_lab=clock,
		total=None if err is None else round(err, 2))
	worst = WorstStretch(kind, cf, board_us, status, res, result["map"])
	if none < len(rec_s):
		notes.append(SYNC_INPUT_ONLY)
	return Finish(record, err, windows, "no lab time" if none == len(rec_s) else None, notes, worst), out


def WriteRows(path, rows):
	with open(path, "w", newline="") as f:
		w = csv.DictWriter(f, fieldnames=list(rows[0]))
		w.writeheader()
		w.writerows(rows)
		f.flush()
		os.fsync(f.fileno()) # a full disk or share is said here, not after the file is in place


def Earlier(folder, streams):
	"""
	The <name>_labtime.csv files already in the folder that this run doesn't write again: (those of its own streams,
	which got no lab time this time: to be removed; the others, of streams it wasn't given). A name that is only like a
	stream's is that stream's file where the disk says so, and another's on a disk that keeps the two apart (Linux).
	"""
	mine = {Alike(s["name"] + SUFFIX): (s["name"] + SUFFIX, "file" in s) for s in streams}

	def Mine(there): # whether this run writes the file, or None for another stream's
		name, writes = mine.get(Alike(there), (None, None))
		if name is None or name == there:
			return writes
		try:
			return writes if os.path.samefile(os.path.join(folder, name), os.path.join(folder, there)) else None
		except OSError: # there is no file by the stream's own name
			return None

	there = sorted(os.path.basename(p) for p in glob.glob(os.path.join(glob.escape(folder), "*" + SUFFIX)))
	return [n for n in there if Mine(n) is False], [n for n in there if Mine(n) is None]


def WriteAll(folder, files, out, stale=()):
	"""
	The run's files, {name: rows} and labclock.json (out), written so that labclock.json never stands beside a
	<name>_labtime.csv it doesn't describe. All of them are written whole under other names first: when that fails (a
	full disk), an earlier run's files are as they were. Then the old labclock.json goes, the stale .csv files (Earlier)
	are removed, each .csv is put in place, and the new labclock.json comes last: stopped in between, no labclock.json
	vouches for what is there. OSError if a file can't be written, removed or replaced.
	"""
	final = os.path.join(folder, OUT)
	temps = {os.path.join(folder, name): os.path.join(folder, "{}.{}.partial".format(name, os.getpid()))
		for name in [*files, OUT]}
	try:
		for name, rows in files.items():
			WriteRows(temps[os.path.join(folder, name)], rows)
		with open(temps[final], "w", encoding="utf-8") as f:
			strictjson.dump(out, f, indent=1)
			f.write("\n")
			f.flush()
			os.fsync(f.fileno())
		if os.path.exists(final):
			os.remove(final)
		for name in stale:
			os.remove(os.path.join(folder, name))
		for path, temp in temps.items(): # labclock.json is the last of them
			os.replace(temp, path)
	finally:
		for temp in temps.values():
			if os.path.exists(temp):
				os.remove(temp)


# ------------------------------------------------------------------ session.json

def SessionStatus(streams):
	verdicts = [s["verdict"] for s in streams]
	if any(v in ("fails", "no match", "no lab time") for v in verdicts) or not verdicts:
		return "problem"
	if "not verified" in verdicts:
		return "not verified"
	return "ok"


def ReadSession(folder):
	"""
	(session.json's record, None), (None, None) when there is no such file, or (None, why) when it can't be read.
	manifest.JsonFile's Read gives None for all of these, and a file that can't be read must not pass for one that
	says nothing.
	"""
	from campy import manifest
	path = manifest.SessionPath(folder)
	if not os.path.isfile(path):
		return None, None
	try:
		with open(path, encoding="utf-8") as f:
			data = strictjson.load(f)
	except OSError as e:
		return None, "session.json can't be read ({}: is it open in another program?)".format(e.strerror or e)
	except ValueError:
		return None, "session.json can't be read (it is empty, cut short or not JSON)"
	return (data, None) if isinstance(data, dict) else (None, "session.json can't be read (it isn't a record)")


def WriteSession(folder, entry):
	"""
	lab.sync.labTime into session.json's lab block, under its lock (the rest kept as it is), when it has one: a lab
	block marks a recording for the lab's database, so one is never made here. (A line saying what it did, or None;
	whether all is well: False when the file couldn't be read or written.)
	"""
	from campy import manifest
	path = manifest.SessionPath(folder)
	session, unread = ReadSession(folder)
	missed = ("{}: lab.sync.labTime isn't in it, so the lab's database won't have this result if the recording is set up "
		"for it. The result is in " + OUT + ": close what holds session.json, or mend it, and run campy-labsync again.")
	if unread:
		return missed.format(unread), False
	if session is None:
		return None, True
	if not isinstance(session.get("lab"), dict):
		return ("session.json has no lab block (the recording isn't set up for the lab's database): left as it is; "
			"the result is in {}.".format(OUT)), True
	f = manifest.JsonFile(path)
	f.written = True # adding to it, not making it

	def add(old):
		if old is None:
			raise LabSyncError("{} cannot be read as JSON: lab.sync not written".format(path))
		lab = old.get("lab")
		if not isinstance(lab, dict):
			return old # gone since it was read: nothing to add to
		sync = lab.get("sync")
		if not isinstance(sync, dict):
			sync = lab["sync"] = {}
		sync["labTime"] = entry
		return old
	try:
		f.Update(add)
	except OSError as e:
		return missed.format("session.json can't be written ({})".format(e.strerror or e)), False
	return "session.json: lab.sync.labTime {}.".format(entry["status"]), True


# ------------------------------------------------------------------ the command

def Run(argv=None, say=print):
	p = argparse.ArgumentParser(prog="campy-labsync", description="Put every stream of a recording on lab time "
		"(TAI), through the trigger's sync line and the rig I/O box's iobox-clock.json, and grade each against its "
		"target. Writes labclock.json, <stream>_labtime.csv and session.json's lab.sync.labTime.")
	p.add_argument("recording", help="The recording's folder (with sync.json and iobox-clock.json).")
	p.add_argument("--stream", action="append", default=[], metavar="KIND:NAME=PATH", help="A recorder with the sync "
		"line, as campy-syncmatch reads it (Open Ephys folder, .wav, .npy or .csv of edge times in s). KIND: {}; "
		"other is reported, not graded.".format(", ".join(KINDS)))
	p.add_argument("--oe-line", type=int, default=1, help="The Open Ephys TTL line with the sync line (1).")
	p.add_argument("--oe-stream", help="The Open Ephys stream, when the Record Node has more than one.")
	p.add_argument("--max-rate-error", type=float, default=0.03, help="How far off its stated rate a recorder's "
		"clock may run (0.03: 3%%).")
	p.add_argument("--no-session", action="store_true", help="Don't add lab.sync.labTime to session.json.")
	args = p.parse_args(argv)
	folder = os.path.abspath(args.recording)
	sync_path = os.path.join(folder, "sync.json")
	try:
		with open(sync_path, encoding="utf-8") as f:
			sync = strictjson.load(f)
	except OSError:
		raise LabSyncError("{}: no sync.json: the trigger had no sync line (syncPin), so nothing can be put on the "
			"board's time, nor on lab time".format(folder))
	from campy import align, manifest
	session, unread = ReadSession(folder)
	cf, clock = Clock(folder, sync, session, unread)
	say("Lab clock: {}".format("{} ({}), route {}, residuals {:.1f} us p99{}".format(clock["file"], clock.get("box"),
		clock["route"], ClockError(cf) or 0, "; " + clock["host_check"]["said"] if clock.get("host_check") else "")
		if cf is not None else "NONE: " + clock["why"]))
	streams, files = [], {} # files: each stream's rows, written once every stream is graded (WriteAll)
	rule_problem = None
	try:
		rule, _ = align.ReadFrameRule(folder)
	except align.AlignError as e:
		rule, rule_problem = None, str(e)
	if rule is None and rule_problem is None:
		rule_problem = "neither sync.json nor campy-box's cameras.json says when the trigger's frames rise"
	alignment, unread_alignment = Alignment(folder)
	unsaid = align.Unsaid(folder, alignment) if alignment is not None else []
	unplaced = Unplaced(folder, alignment)
	cameras = [(name, cam) for name, cam in Cameras(folder) if name not in unplaced]
	todo = [("audio", n, w, ch) for n, w, ch in AudioFiles(folder)]
	todo += [(k, n, pth, 1) for k, n, pth in (ParseStream(s) for s in args.stream)]
	CheckNames([name for name, _ in cameras] + list(unplaced) + [t[1] for t in todo])
	seen = [] # the last trigger each camera has a frame of (TriggerRan)
	for name, cam in cameras:
		if rule is None:
			streams.append(Finish(dict(name=name, kind="camera", recorder_to_board=dict(problem=rule_problem)), None,
				[], "no match"))
			continue
		record, rows = CameraStream(folder, name, cam, cf, rule, alignment, unread_alignment, seen)
		if name in unsaid:
			record["notes"].append(TIMES_UNSAID)
		streams.append(record)
		if rows:
			files[name + SUFFIX] = rows
			record["file"] = name + SUFFIX
	streams += [Finish(dict(name=name, kind="camera", recorder_to_board=dict(problem=why)), None, [], "no match")
		for name, why in unplaced.items()]
	for (_, name, _, _), (record, rows) in zip(todo, RecorderStreams(folder, todo, sync, cf, seen, args)):
		streams.append(record)
		if rows:
			files[name + SUFFIX] = rows
			record["file"] = name + SUFFIX
	if not streams:
		say("No streams: no camera folder with an aligned.csv (run campy-align), no audio, no --stream.")
	status = SessionStatus(streams)
	out = dict(format=FORMAT, recording=folder, written=manifest.Now(), sync=dict(seed=sync.get("seed"),
		file="sync.json"), clock=clock, streams=streams, status=status)
	from campy.iobox.clockfile import _CampyVersion
	out["campy"] = _CampyVersion()
	stale, others = Earlier(folder, streams)
	try:
		WriteAll(folder, files, out, stale)
	except OSError:
		# Stopped once the earlier labclock.json was gone: session.json must not go on giving that run's verdicts
		if not args.no_session and not os.path.exists(os.path.join(folder, OUT)):
			line, _ = WriteSession(folder, dict(status="problem", file=OUT, at=out["written"], hostCheck=None, streams={},
				dataDelayUs={}))
			if line:
				say(line)
		raise
	for s in streams:
		err = (s.get("error_p99_us") or {}).get("total")
		say("  {:<16} {:<9} {:<13} {}{}{}".format(s["name"], s["kind"], s["verdict"].upper(),
			"" if err is None else "{:.1f} us p99 (target {})  ".format(err, "none" if s["target_us"] is None else
			"{:g} us".format(s["target_us"])), "{} to {}".format(s["start_tai"], s["end_tai"]) if s.get("start_tai")
			else (s.get("recorder_to_board") or {}).get("problem", ""), "".join("\n      not verified: " + w["why"]
			for w in s["not_verified"]) + "".join("\n      " + n for n in s.get("notes", []))))
	say("Wrote {}{}.".format(OUT, "".join(", " + s["file"] for s in streams if s.get("file"))))
	if stale:
		say("Removed {}: from an earlier run, and this one gives {} no lab time.".format(", ".join(stale),
			"that stream" if len(stale) == 1 else "those streams"))
	if others:
		say("Left as before: {}, from an earlier run, of no stream in this one.{}".format(", ".join(others), "" if cf is
			not None else " This run has no lab time for the recording: don't use the lab times there."))
	if not args.no_session:
		entry = dict(status=status, file=OUT, at=out["written"], hostCheck=((out.get("clock") or {}).get("host_check")
			or {}).get("status"), streams={s["name"]: s["verdict"] for s in streams}, dataDelayUs={s["name"]: s[
			"data_delay_us"] for s in streams if "data_delay_us" in s})
		line, well = WriteSession(folder, entry)
		if line:
			say(line)
		out["session_missed"] = not well # for Main's exit status; labclock.json is written by now
	say("Lab time: {}.".format(status.upper()))
	return out


def Main(argv=None):
	try:
		out = Run(argv)
	except LabSyncError as e:
		print(e, file=sys.stderr)
		return 1
	except OSError as e:
		print("campy-labsync stopped: {}. {} is only there if it describes the files beside it: free the disk, or close "
			"the program that holds the file, and run it again.".format(e, OUT), file=sys.stderr)
		return 1
	return 0 if out["status"] == "ok" and not out.get("session_missed") else 1


if __name__ == "__main__":
	sys.exit(Main())
