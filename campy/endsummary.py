"""
What went wrong in a recording that has ended, in a few lines, for
campy-session panel's "After the recording" card (campy/panel.py). Built
only from what campy already writes into the recording's folder, so it is
the same for a page opened again, or a panel started again, later:

  - each camera's metadata.csv: its totals as it closed (totalFrames, the
    frames grabbed; framesWritten, the video's; framesDropped,
    framesLostInEncoder, flirFramesLost, ...; framesWhileGone, while it was
    unplugged) and its errors (cameraError, videoError, frameTimesError);
  - logs/campy-acquire.log, for a camera whose metadata.csv has no totals:
    its end line ("Camera2 grabbed 3285 frames at 60 fps; its video holds
    2784 (501 dropped).") and, in campy-acquire's last lines, why it did not
    record to the end ("  Camera2: the camera is gone, after frame 2784:
    ..."). Its errors are in no metadata.csv then, so a camera read from its
    end line alone is never one that saved every frame: that line can't say;
  - alerts.log, alerts-devices.log and alerts-live.log (JSON lines:
    notify.Notifier.Log; campy-acquire's recording watch, campy-session's
    devices' watch and campy-watch write one each): each critical alert
    raised while it recorded, open at the end or resolved, and the warnings
    still open at the end; and the cameras slower than the trigger, and
    those that missed trigger pulses the others got (KEPT), resolved or not:
    their videos are out of step with the others' from there on, and every
    frame that came was saved, so no total of a camera's own shows it. And
    the cameras whose rate nothing could be compared with (UNCHECKED): not a
    problem, but not the same as none.

Summary(folder) gives {"level": ok, note, warn or bad, "lines": [{"level",
"text"}], "cameras": how many}. A file that is there and can't be opened just
now (another program holds it) is said as that, and read again the next time
the page asks: it is not a camera without totals, nor a recording without
alerts. A recording without a problem is one line:
"All 8 cameras: every frame saved (3,285 frames each)." note: what couldn't
be checked.
"""

import collections, glob, os, re

from campy import manifest, movedcameras, notify, post, strictjson

# The recording watch's (campy/watch.py), the devices' watch's (devicewatch.LOG) and campy-watch's (campy/livewatch.py)
ALERT_LOGS = ("alerts.log", "alerts-devices.log", "alerts-live.log")
# Warnings said even when they were over by the end (the last part of their key), from the recording watch's totals as it
# ended (its "total" events), or, from a campy before those or killed, from the alerts themselves
KEPT = ("slow", "missed")
UNCHECKED = "unchecked" # the recording watch's total of what it couldn't check: a line, not a warning
ACQUIRE_LOG = os.path.join("logs", "campy-acquire.log")
TEXT_MAX = 240 # an alert's first line, at most, on the page

# campy-acquire's end line for each camera (unicam.EndLine)
GRABBED = re.compile(r"(\S+) grabbed ([\d,]+) frames at [^;]*; (?:its video holds|its \d+ video files hold) "
	r"(all of them|[\d,]+)(?: \(([^)]*)\))?")
SAVED = re.compile(r"(\S+) saved ([\d,]+) frames at ")
UNPLUGGED = re.compile(r"; unplugged \d+ times?, (\d+) s and (\d+) frames in all") # in it, for a camera that came back
STOPPED = re.compile(r"([\d,]+) after its ffmpeg stopped") # among the first's reasons
# ... and its last lines, when a camera failed (campy.Main): this one, then "  Camera0: why; why" for each of those
FAILED = re.compile(r"\d+ of \d+ cameras did not record to the end:$")
WHY = re.compile(r"(?:\[\w+\] )?  (\S+): (.+)$")
ORDER = {"bad": 0, "warn": 1, "note": 2, "ok": 3}


def Int(value):
	try:
		return int(float(str(value).replace(",", "")))
	except (TypeError, ValueError):
		return None


def Thousands(n):
	return "{:,}".format(n)


def Plural(n, one, many=None):
	return "{} {}".format(n, one if n == 1 else many or one + "s")


def Unread(what, e):
	# The line for a file that is there and can't be opened (e: the OSError)
	return "{} can't be read just now ({}): what went wrong may be missing here".format(what, e.strerror or e)


# ------------------------------------------------------------------ the cameras

def LogTotals(folder):
	"""
	{camera: {grabbed, held, dropped, lost, ...}} from campy-acquire.log's end lines (the last line for each), with why it
	failed from its last lines (errors, and listed: True).
	"""
	out, failed = {}, False # failed: in the list of the cameras that did not record to the end
	try:
		f = open(os.path.join(folder, ACQUIRE_LOG), encoding="utf-8", errors="replace")
	except FileNotFoundError:
		return out
	with f:
		for line in f:
			why = WHY.match(line) if failed else None
			failed = bool(why) or bool(FAILED.search(line))
			if why and why.group(1) in out:
				out[why.group(1)].update(errors=[why.group(2)], listed=True)
			if why or " frames at " not in line:
				continue
			m = GRABBED.search(line)
			if m:
				grabbed, why = Int(m.group(2)), m.group(4) or ""
				dropped, lost = re.search(r"([\d,]+) dropped", why), re.search(r"([\d,]+) lost in", why)
				out[m.group(1)] = {"grabbed": grabbed, "held": grabbed if m.group(3) == "all of them" else Int(m.group(3)),
					"dropped": Int(dropped.group(1)) if dropped else 0, "lost": Int(lost.group(1)) if lost else 0}
				after = STOPPED.search(why)
				if after or "but its ffmpeg stopped" in line[m.end():]: # its videoError, which metadata.csv then lacks too
					out[m.group(1)]["errors"] = ["its ffmpeg stopped" + (", and {} of its {} frames came after that, so they are "
						"not in its video".format(Thousands(Int(after.group(1))), Thousands(grabbed)) if after else "")]
				continue
			m = SAVED.search(line)
			if m:
				grabbed = Int(m.group(2))
				out[m.group(1)] = {"grabbed": grabbed, "held": grabbed, "dropped": 0, "lost": 0}
				gone = UNPLUGGED.search(line)
				if gone:
					out[m.group(1)].update(gone_s=Int(gone.group(1)), gone=Int(gone.group(2)))
	return out


# Each make's count, in metadata.csv, of the frames a camera lost before they reached campy
CAMERA_LOST = ("flirFramesLost", "baslerFramesLost", "ratcamFramesLost")


def Cameras(folder):
	"""
	Each camera's end, in the order of its folder's name: {name, closed (its
	totals found), grabbed, held, dropped, lost (in stopped ffmpegs),
	camera_lost (before reaching campy, by metadata.csv's camera_lost_key),
	gone and gone_s (the frames, and seconds, it was unplugged for before it
	came back), incomplete, errors, untold (its totals are the log's, which
	doesn't say whether it failed), queue_s (writeQueueMaxSec), unread ((the
	file, the error) of one of its files that can't be opened just now, else
	None)}.
	"""
	cams, log, held = [], None, None
	for name, meta in post.Cameras(folder).items():
		unread = None
		try:
			v = post.Metadata(meta)
		except OSError as e:
			v, unread = {}, ("metadata.csv", e)
		cam = {"name": name, "closed": "framesWritten" in v, "grabbed": Int(v.get("totalFrames")),
			"held": Int(v.get("framesWritten")), "dropped": Int(v.get("framesDropped")) or 0,
			"lost": Int(v.get("framesLostInEncoder")) or 0,
			"camera_lost": sum(Int(v.get(k)) or 0 for k in CAMERA_LOST),
			"camera_lost_key": next((k for k in CAMERA_LOST if Int(v.get(k))), None),
			"gone": Int(v.get("framesWhileGone")) or 0, "gone_s": Int(v.get("secondsGone")) or 0,
			"incomplete": (Int(v.get("flirFramesIncomplete")) or 0) + (Int(v.get("baslerFramesIncomplete")) or 0),
			"errors": [v[k] for k in ("cameraError", "videoError", "frameTimesError") if v.get(k)],
			"untold": False, "queue_s": v.get("writeQueueMaxSec"), "unread": unread}
		if not cam["closed"]:
			# No totals in metadata.csv (it could not be written, or the camera never closed): its end line, if it said one
			if log is None:
				try:
					log = LogTotals(folder)
				except OSError as e:
					log, held = {}, (ACQUIRE_LOG, e)
			said = log.get(name) or log.get(v.get("cameraName"))
			if said:
				cam.update(said, closed=True, untold=not said.get("listed") and not unread)
			cam["unread"] = unread or held
		cams.append(cam)
	return cams


def Seconds(values):
	# "5 s" when every camera has the same writeQueueMaxSec, else None
	seconds = set()
	for value in values:
		try:
			seconds.add("{:g} s".format(float(value)))
		except (TypeError, ValueError):
			return None
	return seconds.pop() if len(seconds) == 1 else None


def CameraLines(cams, apart=False):
	# apart: a camera's frames are out of step with the others' (KEPT): every frame that came was saved, but not every
	# pulse has one
	n, lines = len(cams), []
	closed = [c for c in cams if c["closed"]]

	def listing(which, key, of=True):
		return ", ".join("{} {}".format(c["name"], Thousands(c[key]) + (" of " + Thousands(c["grabbed"])
			if of and c["grabbed"] is not None else "")) for c in which)

	dropped = [c for c in closed if c["dropped"]]
	if dropped:
		behind = Seconds(c["queue_s"] for c in dropped)
		lines.append(("bad", "{} of {} dropped frames: {} (the video encoder fell more than {} behind: writeQueueMaxSec)"
			.format(len(dropped), Plural(n, "camera"), listing(dropped, "dropped"),
			behind or "its writeQueueMaxSec")))
	lost = [c for c in closed if c["lost"]]
	if lost:
		lines.append(("bad", "{} of {} lost frames in a stopped ffmpeg: {}".format(len(lost), Plural(n, "camera"),
			listing(lost, "lost"))))
	early = [c for c in closed if c["camera_lost"]]
	if early:
		keys = ", ".join(k for k in CAMERA_LOST if any(c.get("camera_lost_key") == k for c in early))
		lines.append(("bad", "{} of {} lost frames before they reached campy ({}): {}".format(len(early),
			Plural(n, "camera"), keys, listing(early, "camera_lost", of=False))))
	gone = [c for c in closed if c["gone"]]
	if gone:
		lines.append(("bad", "{} of {} lost frames while unplugged, before being plugged back in: {}".format(len(gone),
			Plural(n, "camera"), ", ".join("{} {} in {}".format(c["name"], Thousands(c["gone"]), notify.Duration(c["gone_s"]))
			for c in gone))))
	incomplete = [c for c in closed if c["incomplete"]]
	if incomplete:
		lines.append(("warn", "{} of {} had frames that arrived incomplete, left out: {}".format(len(incomplete),
			Plural(n, "camera"), listing(incomplete, "incomplete", of=False))))
	unread = collections.OrderedDict() # the line's words: its cameras
	for c in cams:
		if c["unread"]:
			what, e = c["unread"]
			unread.setdefault((what, e.strerror or str(e)), (e, []))[1].append(c["name"])
	for (what, _), (e, names) in unread.items():
		lines.append(("warn", Unread("{}: {}".format(", ".join(names), what), e)))
	for c in cams:
		for error in c["errors"]:
			lines.append(("bad", "{}: {}".format(c["name"], error)))
		if c["untold"]:
			lines.append(("bad", "{}: its totals are not in its metadata.csv, so what went wrong may be missing here: see {}"
				.format(c["name"], ACQUIRE_LOG)))
		if not c["closed"]:
			if c["unread"]:
				continue # it may well have closed
			lines.append(("bad", "{} stopped without closing (no totals in its metadata.csv)".format(c["name"])))
		elif not c["held"] and not c["errors"]:
			lines.append(("bad", "{} saved no frames".format(c["name"])))
	if not lines:
		counts = sorted({c["held"] for c in closed if c["held"] is not None})
		frames = "" if not counts else " ({} frames{})".format(Thousands(counts[0]), " each" if n > 1 else "") \
			if len(counts) == 1 else " ({} to {} frames)".format(Thousands(counts[0]), Thousands(counts[-1]))
		lines.append(("ok", "{}: every frame {}saved{}".format("All {} cameras".format(n) if n > 1 else cams[0]["name"],
			"that came was " if apart else "", frames)))
	return lines


# ------------------------------------------------------------------ the alerts

def Clock(stamp):
	# An alert's ISO time as the page shows it, 12-hour: 2:34:53 PM
	try:
		h, m, s = (int(x) for x in str(stamp)[11:19].split(":"))
	except ValueError:
		return str(stamp or "")[11:19]
	return "{}:{:02d}:{:02d} {}".format(h % 12 or 12, m, s, "AM" if h < 12 else "PM")


def First(text):
	# An alert's first line, without its "worse: " or "also Camera2: " (the full text stays in its alerts log)
	line = re.sub(r"^(worse|still|flapping|coming and going|also [^:]+): ", "", str(text or "").strip().split("\n")[0])
	return line if len(line) <= TEXT_MAX else line[:TEXT_MAX - 1].rstrip() + "…"


def Alerts(folder):
	"""
	(alerts, totals). alerts: each alert's {kept (its kind in KEPT, the recording watch's; else None), critical (ever),
	at (when it turned critical, else when it began; the last time, if it was over in between) and text (as last sent while
	critical, else as last sent, its reminders left out), resolved, state}; and {unread: text} for a log that is there and
	can't be read. An alert's text is as it was then: its counts are not the recording's totals. totals: the recording
	watch's of those kinds, and UNCHECKED, {kind: text}.
	"""
	alerts, totals = collections.OrderedDict(), {}
	for name in ALERT_LOGS:
		try:
			with open(os.path.join(folder, name), encoding="utf-8", errors="replace") as f:
				events = f.readlines()
		except FileNotFoundError:
			continue
		except OSError as e: # another program holds it, or this user may not read it: not the same as no alerts
			alerts[name] = {"unread": Unread(name, e)}
			continue
		for line in events:
			try:
				event = strictjson.loads(line)
			except ValueError:
				continue
			key, state = event.get("key"), event.get("state")
			kind = str(key or "").rpartition("/")[2] if name == ALERT_LOGS[0] else None
			if event.get("event") == "total" and kind in KEPT + (UNCHECKED,):
				totals[kind] = event.get("text")
			if not key or state not in ("open", "resolved"):
				continue # a note, a ping, a send that failed: not an alert's state
			a = alerts.setdefault((name, key), {"kept": kind if kind in KEPT else None, "critical": False, "text": None,
				"at": None, "resolved": None, "state": None, "level": None})
			if state == "open":
				if a["state"] != "open":
					a["resolved"] = a["level"] = None # open again
				critical = event.get("severity") == "critical"
				if critical or not a["critical"]:
					if a["level"] is None or critical and a["level"] != "critical":
						a["at"] = event.get("time") # not a later message's: worse, another camera's, a reminder every 30 min
						a["text"] = None
					if a["text"] is None or event.get("event") != "still":
						a["text"] = event.get("text")
				if a["level"] != "critical":
					a["level"] = event.get("severity")
				a["critical"] = a["critical"] or critical
			else:
				a["resolved"] = event.get("time")
			a["state"] = state
	for a in alerts.values():
		if a.get("kept") == "missed" and "the other cameras got" not in str(a["text"]):
			a["kept"] = None # with no other camera to say, it can as well be the trigger's pause
	return list(alerts.values()), totals


def AlertLines(folder, read=None):
	# read: Alerts(folder), already read
	alerts, totals = read or Alerts(folder)
	lines = [("warn", totals[kind]) for kind in KEPT if totals.get(kind)]
	for a in alerts:
		if "unread" in a:
			lines.append(("warn", a["unread"]))
			continue
		when = "still open at the end" if a["state"] == "open" else "resolved at {}".format(Clock(a["resolved"]))
		if a["critical"]:
			lines.append(("bad", "Critical at {}, {}: {}".format(Clock(a["at"]), when, First(a["text"]))))
		elif a["kept"] not in totals and (a["state"] == "open" or a["kept"]):
			lines.append(("warn", "Warning at {}, {}: {}".format(Clock(a["at"]), when, First(a["text"]))))
	if totals.get(UNCHECKED):
		lines.append(("note", totals[UNCHECKED]))
	return lines


# ------------------------------------------------------------------ the whole

def NoVideo(folder):
	"""A recording with the panel's Video switch off: launcher.json's no_video_end ({clean, why, text}); else None. OSError
	when launcher.json is there and can't be opened."""
	try:
		with open(os.path.join(folder, "launcher.json"), encoding="utf-8") as f:
			status = strictjson.load(f)
	except (FileNotFoundError, ValueError):
		return None
	return (status.get("no_video_end") or {"clean": False, "why": "it hadn't ended"}) if isinstance(status, dict) and \
		status.get("video") is False else None


def CalibrationLines(folder):
	"""
	A line when the recording was tracked with a calibration that may be wrong (calibrate.Doubt, kept by campy-live), and one when
	the recording itself then showed that a camera had moved (the post step "moved").
	"""
	lines = []
	for path in LiveFiles(folder):
		try:
			with open(path, encoding="utf-8") as f:
				doubt = (strictjson.load(f).get("calibration") or {}).get("doubt")
			if doubt:
				lines.append(("warn", "Tracked with a calibration {}. {}".format(doubt["about"], doubt["says"])))
				break
		except (OSError, ValueError, KeyError, TypeError, AttributeError):
			pass # an older campy's, or one that ended before it had written it: the next one's says it
	try:
		with open(os.path.join(folder, movedcameras.FILE), encoding="utf-8") as f:
			result = strictjson.load(f)
		if result["moved"] or result["one_of"] or result.get("blind"):
			text = movedcameras.Says(result)
			lines.append(("warn", text[:1].upper() + text[1:] + "."))
	except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
		pass # not checked (no live tracking, or before that step), or damaged: the step's own line says what it found
	return lines


def LiveFiles(folder):
	# Each campy-live's record of the recording: one started again writes campy-live-session_2.json (LiveSession.Place)
	return sorted(glob.glob(os.path.join(glob.escape(str(folder)), os.path.splitext(manifest.LIVE_FILE)[0] + "*.json")))


def Summary(folder):
	"""The recording's summary (the module's doc), or None without a folder."""
	if not folder or not os.path.isdir(folder):
		return None
	try:
		refused, session = manifest.NotStarted(folder, held=True), None
	except OSError as e:
		refused, session = None, Unread(manifest.SESSION_FILE, e)
	if refused: # requireAllCameras: no camera lines (those that were ready "saved no frames"), nor its alert, which says the same
		return {"level": "bad", "lines": [{"level": "bad", "text": refused["why"]}], "cameras": 0}
	cams = Cameras(folder)
	alerts, totals = read = Alerts(folder)
	unread = any("unread" in a for a in alerts)
	again = unread or bool(session) or any(c["unread"] for c in cams)
	try:
		end, held = NoVideo(folder), None
	except OSError as e: # cameras' folders say that the switch was on; without them, it can't be told
		end, held = None, None if cams else Unread("launcher.json", e)
	if held:
		lines, again = [("warn", held)], True
	elif end is not None:
		# The panel's Video switch off: the Pico and SpikeGLX, no cameras
		lines = [("ok", end.get("text") or "Video off: no cameras")] if end.get("clean") else \
			[("bad", "Video off: {}".format(end.get("why")))]
	else:
		apart = unread or any(totals.get(kind) for kind in KEPT) or any(a["kept"] for a in alerts)
		lines = CameraLines(cams, apart) if cams else [("bad", "No camera saved anything: no camera folder with a metadata.csv")]
	if session:
		lines.append(("warn", session))
	lines += CalibrationLines(folder)
	lines += AlertLines(folder, read)
	level = min((level for level, _ in lines), key=ORDER.get)
	summary = {"level": level, "lines": [{"level": level_, "text": text} for level_, text in lines], "cameras": len(cams)}
	return dict(summary, again=True) if again else summary # (again: to be made again, though no file changes)


def Signature(folder):
	# What Summary reads, by size and time: a summary is made again only when one of them changed
	paths = [os.path.join(folder, name) for name in ALERT_LOGS + (ACQUIRE_LOG, "launcher.json", manifest.SESSION_FILE,
		movedcameras.FILE)] + LiveFiles(folder)
	paths += list(post.Cameras(folder).values())
	sig = [folder]
	for path in paths:
		try:
			st = os.stat(path)
			sig.append((path, st.st_size, st.st_mtime_ns))
		except OSError:
			sig.append((path, None))
	return tuple(sig)


class Cache:
	"""The last folder's summary, made again only when its files change (the page asks every second)."""

	def __init__(self):
		self.sig, self.summary = None, None

	def Get(self, folder):
		if not folder or not os.path.isdir(folder):
			return None
		try:
			sig = Signature(folder)
			if sig != self.sig:
				self.summary = Summary(folder)
				self.sig = None if self.summary.get("again") else sig
		except Exception as e: # never the page's status for it
			self.summary, self.sig = {"level": "warn", "lines": [{"level": "warn", "text":
				"Could not read what went wrong in this recording: {}".format(e)}], "cameras": 0}, None
		return self.summary
