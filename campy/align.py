"""
campy-align: put every camera of a recording on one timeline.

	campy-align ./test/2026-10-18_17-30-05        # the recording's folder

The timeline is the trigger. A triggered camera (cameraTrigger set) makes one
frame per trigger pulse. A RatCam (cameraMake "ratcam") runs on its own
clock, but with the trigger line wired to its SYNC input it timestamps every
pulse, so each of its frames lands between two pulses. Trigger k is at
t_s = (k - 1) x the trigger period. On a rig steered to lab time, whose
trigger record (campy-box's cameras.json, or sync.json) says period_rule
"exact" (campy/syncmatch.py, FrameRule), its frames are planned at exact
times that a whole-us board tick rounds, so the periods are not all alike
(16,666 and 16,667 us at 60 fps): each trigger's t_s then also has the plan's
sub-us offset from evenly spaced, and alignment.json names the rule.

Which cameras kept to the trigger is asked first (campy/triggercheck.py): each camera's count of the pulses is held
against the trigger's own record, where the recording has one, else against the other cameras'. A camera that ran at a
rate of its own is not aligned: each of its frames would be put on a pulse further from its own. One that nothing here
can clear is aligned and marked unconfirmed. alignment.json says which record was used (trigger_record) and what it said
of each camera (trigger_check).

What it works out, for every camera:
- the trigger behind each frame, from the camera's own timestamps. A step of
  n periods between two frames means n - 1 triggers left no frame: campy
  dropped some itself (a gap in frametimes.npy's frame numbers, when the
  encoder fell behind) and the camera missed the rest;
- where the trigger paused: triggers that no triggered camera has a frame
  for, of those recording then, with two of them or more. No frame is lost
  there, but every frame after is later than its number says. A camera's
  "missed" triggers leave those out;
- for a RatCam, each frame's fractional trigger, between the pulses around it;
- where a camera was unplugged and plugged back in: how many triggers went by
  while it was gone (campy/replug.py). Its own timestamps don't say;
- which cameras recorded no frame: named, and not aligned (NoFrames);
- where the camera started. When campy starts the trigger itself
  (startArduino), it waits until every camera is grabbing, and trigger.json
  says which were: each of those starts at trigger 1. So does each camera
  that box/campy-box.cameras.json names, when the operant box's board makes
  the camera pulses (triggerController: box): campy-box starts them once campy
  stops waiting for the cameras, as campy starts its own trigger, and says
  which were grabbing. Otherwise (a camera that was not
  ready, an external trigger, or a recording from a campy that started the
  trigger first or a campy-box that did not say) a camera's first frame need
  not be the first trigger.
  campy saves when each frame and each RatCam pulse reached the computer, all
  on one clock (hosttimes.npy, ratcam_sync.csv), and comparing those says how
  many triggers later each camera began. Without either file, the earliest
  camera's first trigger is trigger 1.

Writes aligned.csv in each aligned camera's folder, alignment.json in the
recording folder, and prints a summary. An aligned.csv that an earlier
campy-align wrote for a camera this one doesn't align is set aside
(aligned.old.csv), so that nothing reads it.
"""

import argparse, ast, csv, glob, hashlib, json, os, sys
import numpy as np

from campy import newfiles, replug, segments, strictjson, syncmatch, triggercheck
from campy.triggercheck import ClockMap, OwnPeriod


IRREGULAR = 0.25   # a step this far from a whole number of periods is not a clean trigger step
NOT_PERIODIC = 0.2 # more irregular steps than this share: not a periodic trigger
UNSURE = 0.3       # a start offset this far from a whole number of triggers could be off by one
IN_A_ROW = 4       # so many uneven steps in a row can be frames that came late; more, a rate of its own
PAUSED = 2.25      # a step longer than this can be the trigger's pause; a shorter one, a frame that came late
APART = 1e-6       # two cameras' clocks, each against the trigger, differ by this share of a pause at most (2e-7 on 1,833 real ones)
UNSETTLED = 0.2    # frames this far (periods) from the trigger's beat beside them are not on it (SharePauses)
FRAME_LAG = 0.2    # see Starts: frames reach the computer after their trigger's pulse does
EARLY = 0.05       # a frame that seems this much earlier than its pulse took most of a period to arrive, or its pulse was late
# The files that say which cameras were grabbing before the trigger's first pulse (ReadStart): in the recording's
# folder, with "/" as alignment.json's ready_before_trigger_from names them
TRIGGER_RECORD = newfiles.TRIGGER_FILE # campy started the trigger (ReadTriggerStart)
BOX_RECORD = triggercheck.BOX_RECORD # campy-box, the box's board's (ReadBoxStart)
ALIGNED, SET_ASIDE = "aligned.csv", "aligned.old.csv" # in a camera's folder


class AlignError(Exception):
	pass


# ------------------------------------------------------------------ reading

def ReadMetadata(path):
	meta = {}
	with newfiles.ReadMetadataText(path) as f:
		for row in csv.reader(f):
			if len(row) == 2:
				if row[0] == "cameraName": # a name, never a number: "00" is not 0, nor "1_1" 11
					meta[row[0]] = row[1]
					continue
				try:
					meta[row[0]] = ast.literal_eval(row[1])
				except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError): # a damaged file's
					meta[row[0]] = row[1]
	return meta


def TimesSha256(folder):
	"""
	A camera's frame times, as a SHA-256 of frametimes.npy and hosttimes.npy: alignment.json keeps it, so that what reads an
	aligned.csv can tell it from another recording's, whose frames are numbered 1, 2, 3, ... too.
	"""
	h = hashlib.sha256()
	for name in ("frametimes.npy", "hosttimes.npy"):
		h.update(name.encode())
		try:
			with open(os.path.join(folder, name), "rb") as f:
				for block in iter(lambda: f.read(1 << 20), b""):
					h.update(block)
		except FileNotFoundError:
			pass
	return h.hexdigest()


def OtherTimes(folder, alignment):
	"""
	The camera folders in folder whose frame times are not those that alignment (alignment.json's, already read) was made
	from, by name: an earlier recording's, in the same folder. A camera it says no frame_times_sha256 of is not one: an
	earlier campy-align wrote it (Unsaid). Raises OSError when frame times can't be read.
	"""
	return [name for name, cam_folder, said in _Said(folder, alignment) if "frame_times_sha256" in said and
		said["frame_times_sha256"] != TimesSha256(cam_folder)]


def Unsaid(folder, alignment):
	"""The aligned cameras of folder that alignment doesn't say the frame times of: an earlier campy-align's."""
	return [name for name, _, said in _Said(folder, alignment) if said.get("aligned") and "frame_times_sha256" not in said]


def _Said(folder, alignment):
	# [(its folder's name, its folder, alignment.json's word on it)] of every camera folder that alignment names. By its
	# frametimes.npy or aligned.csv: a camera that saved no frame has only an earlier recording's aligned.csv
	found = {os.path.dirname(p) for name in ("frametimes.npy", ALIGNED) for p in
		glob.glob(os.path.join(glob.escape(str(folder)), "*", name))}
	cameras, out = alignment.get("cameras"), []
	for cam_folder in sorted(found):
		name = os.path.basename(cam_folder)
		try:
			known = str(ReadMetadata(os.path.join(cam_folder, "metadata.csv")).get("cameraName", name))
		except (OSError, ValueError, csv.Error):
			known = name
		said = cameras.get(known) if isinstance(cameras, dict) else None
		if isinstance(said, dict):
			out.append((name, cam_folder, said))
	return out


def ReadColumns(path):
	# A CSV with a header row, as {column: int64 array}
	with open(path, newline="") as f:
		rows = list(csv.reader(f))
	if not rows:
		return {}
	header, data = rows[0], rows[1:]
	return {name: np.array([int(r[i]) for r in data], dtype=np.int64) for i, name in enumerate(header)}


def LoadCamera(folder):
	meta = ReadMetadata(os.path.join(folder, "metadata.csv"))
	cam = {
		"folder": folder,
		"name": str(meta.get("cameraName", os.path.basename(folder))),
		"make": str(meta.get("cameraMake", "")),
		"meta": meta,
		"warnings": [],
		}
	frametimes = np.load(os.path.join(folder, "frametimes.npy"))
	cam["frame"] = frametimes[0].astype(np.int64)
	cam["t"] = frametimes[1].astype(float) # seconds on the camera's clock, from its first frame
	path = os.path.join(folder, "hosttimes.npy")
	cam["host_ns"] = np.load(path).astype(np.int64) if os.path.exists(path) else None
	# Frames lost in a stopped ffmpeg (restartFfmpeg) are in no video: campy
	# takes their rows out as the recording ends, and segments.csv names them
	# for a recording cut short before it did
	lost = segments.LostFrames(folder)
	keep = segments.KeepRows(cam["frame"], lost)
	if not keep.all():
		cam["warnings"].append("{} frames lost in a stopped ffmpeg still had rows (the recording stopped without "
			"closing?), and are left out".format(int((~keep).sum())))
		if cam["host_ns"] is not None and len(cam["host_ns"]) <= len(keep):
			# hosttimes.npy's rows are frametimes.npy's, in order, up to its last
			# write: a recording killed between the two writes of a batch has a
			# batch fewer (below), and the rows it has lose the lost frames' too
			cam["host_ns"] = cam["host_ns"][keep[:len(cam["host_ns"])]]
		cam["frame"], cam["t"] = cam["frame"][keep], cam["t"][keep]
	cam["ratcam"] = cam["make"] == "ratcam"
	cam["triggered"] = not cam["ratcam"] and str(meta.get("cameraTrigger", "None")) != "None"
	if cam["host_ns"] is not None and len(cam["host_ns"]) != len(cam["frame"]):
		if cam["ratcam"]:
			# Not needed: a RatCam's arrival times are its pulses' (ratcam_sync.csv)
			cam["host_ns"] = None
		elif len(cam["host_ns"]) < len(cam["frame"]):
			# frametimes.FrameTimes writes a batch to frametimes.npy, then to
			# hosttimes.npy: a recording killed between the two has about a second
			# more frames than arrival times. Every frame still has its timestamp,
			# and the first frames' arrival times are what place the camera (Starts)
			cam["warnings"].append("hosttimes.npy has arrival times for {} of its {} frames (the recording "
				"stopped without closing?){}".format(len(cam["host_ns"]), len(cam["frame"]),
				": its start is worked out from those" if len(cam["host_ns"]) else ""))
			if not len(cam["host_ns"]):
				cam["host_ns"] = None
		else:
			# FrameTimes.Close cuts frametimes.npy, then hosttimes.npy, to the
			# frames the video took: killed between the two. The lost frames'
			# rows (segments.csv) are left out with the rest
			cam["warnings"].append("hosttimes.npy has {} more arrival times than frametimes.npy has frames, "
				"and they are left out".format(len(cam["host_ns"]) - len(cam["frame"])))
			cam["host_ns"] = segments.HostRows(cam["frame"], cam["host_ns"], lost)

	if cam["ratcam"]:
		frames = ReadColumns(os.path.join(folder, "ratcam_frames.csv"))
		sync = ReadColumns(os.path.join(folder, "ratcam_sync.csv"))
		# The frames campy wrote, on the camera's own clock (frametimes is zeroed)
		t_us = dict(zip(frames.get("frame", np.zeros(0)).tolist(), frames.get("t_us", np.zeros(0)).tolist()))
		# A recording that stopped without closing has each file up to its own
		# last write, about a second apart: align the frames both have
		have = np.array([n in t_us for n in cam["frame"].tolist()], dtype=bool)
		if not have.any():
			# Cut off before either file got its first batch: its pulses can still
			# place the other cameras
			cam["warnings"].append("{} (the recording stopped without closing?): no frames to align".format(
				"none of its {} frames in frametimes.npy are in ratcam_frames.csv".format(len(have)) if len(have)
				else "frametimes.npy has no frames"))
		elif not have.all():
			cam["warnings"].append("its last {} frames in frametimes.npy are not in ratcam_frames.csv "
				"(the recording stopped without closing?), and are left out".format(int(np.sum(~have))))
		cam["frame"], cam["t"] = cam["frame"][have], cam["t"][have]
		if cam["host_ns"] is not None:
			cam["host_ns"] = cam["host_ns"][have]
		cam["frame_t"] = np.array([t_us[n] for n in cam["frame"].tolist()], dtype=float) / 1e6
		# In order of time, keeping the order of equal times, as SortByTime
		# (ratcam.py) leaves them. It sorts only when the recording closes, and
		# the steps between pulses, the first pulse and np.interp all need it
		order = np.argsort(sync.get("t_us", np.zeros(0, np.int64)), kind="stable")
		cam["pulse"] = sync.get("pulse", np.zeros(0, np.int64))[order]
		cam["pulse_t"] = sync.get("t_us", np.zeros(0, np.int64))[order] / 1e6
		cam["pulse_host_ns"] = sync.get("host_ns", np.zeros(0, np.int64))[order]
	return cam


def ReadTriggerStart(folder):
	"""
	The cameras campy saw grabbing before it started the trigger, from
	trigger.json; None if it did not start the trigger (or the recording
	predates trigger.json).
	"""
	try:
		with open(os.path.join(folder, "trigger.json")) as f:
			record = strictjson.load(f)
	except (OSError, ValueError):
		return None
	if not isinstance(record, dict) or not record.get("triggerStarted"):
		return None
	ready = record.get("readyBeforeTrigger")
	return set(str(name) for name in ready) if isinstance(ready, list) else set()


def ReadBoxStart(folder):
	"""
	The cameras campy-box saw waiting before the operant box's board started
	the camera pulses (triggerController: box), from box/campy-box.cameras.json;
	None without it, when campy-box did not wait for the cameras (no
	--cameras-when-ready), or from a campy-box that did not say which were.
	"""
	try:
		with open(os.path.join(folder, *BOX_RECORD.split("/"))) as f:
			record = strictjson.load(f)
	except (OSError, ValueError):
		return None
	ready = record.get("ready_before_pulses") if isinstance(record, dict) else None
	if not isinstance(ready, list):
		return None
	return set(str(name) for name in ready)


def ReadStart(folder):
	"""
	The cameras that were grabbing before the trigger's first pulse, and the
	file that says so (relative to folder, with "/"): trigger.json when campy
	started the trigger, else campy-box's cameras.json when the box's board
	did; (None, None) without either.
	"""
	for read, path in ((ReadTriggerStart, TRIGGER_RECORD), (ReadBoxStart, BOX_RECORD)):
		ready = read(folder)
		if ready is not None:
			return ready, path
	return None, None


def ReadFrameRule(folder):
	"""
	When each of the trigger's frames rises (syncmatch.FrameRule), and the file
	that says so (relative to folder, with "/"): campy-box's cameras.json when
	the box's board made the camera pulses, else sync.json; (None, None)
	without either, or when they say nothing of the frames. AlignError for a
	period_rule this campy doesn't know.
	"""
	for path, key in ((BOX_RECORD, "period_us"), (newfiles.SYNC_FILE, "frame_period_us")):
		try:
			with open(os.path.join(folder, *path.split("/"))) as f:
				record = strictjson.load(f)
		except (OSError, ValueError):
			continue
		try:
			rule = syncmatch.FrameRule.Read(record, key)
		except ValueError as e:
			raise AlignError("{}: {}".format(path, e))
		if rule is not None:
			return rule, path
	return None, None


def PlanOffsetS(rule, trigger):
	"""
	The exact rule's offset of each trigger (from 1; a RatCam's fractional ones
	by the trigger before) from evenly spaced triggers, in s: under one tick.
	"""
	k = np.maximum(np.floor(np.asarray(trigger, np.float64) - 1), 0).astype(np.int64)
	return (rule.RiseUs(k) - rule.RiseUs(0) - k * rule.MeanPeriodUs()) / 1e6


def LoadRecording(folder):
	cams = []
	for name in sorted(os.listdir(folder)):
		path = os.path.join(folder, name)
		if os.path.isfile(os.path.join(path, "metadata.csv")) and os.path.isfile(os.path.join(path, "frametimes.npy")):
			cams.append(LoadCamera(path))
	if not cams:
		raise AlignError("no camera folders (with metadata.csv and frametimes.npy) in {}".format(folder))
	LessExposure(cams)
	replug.Join(cams)
	return cams


def NoFrames(folder):
	"""
	The recording's cameras without a frame, as LoadRecording's cameras have it: one that opened and never got a frame (its
	trigger cable out, say) has its metadata.csv, and no frametimes.npy, which comes with the first frames. Nothing puts
	them on the trigger, and they say nothing of the others: they are only named, not left out without a word.
	"""
	cams = []
	for name in sorted(os.listdir(folder)):
		path = os.path.join(folder, name)
		if os.path.isfile(os.path.join(path, "metadata.csv")) and not os.path.isfile(os.path.join(path, "frametimes.npy")):
			try:
				meta = ReadMetadata(os.path.join(path, "metadata.csv"))
			except (OSError, ValueError, csv.Error): # the other cameras are aligned all the same
				meta = {}
			cams.append({"name": str(meta.get("cameraName", name)), "folder": path, "make": str(meta.get("cameraMake", "")),
				"frame": [], "usable": False, "warnings": ["it recorded no frame (it has no frametimes.npy)"]})
	return cams


def ExposureUs(meta):
	"""
	The exposure a FLIR camera was set to (metadata.csv's exposureTimeInUs, us), or None: no other kind says its own. Through
	Aravis, campy 2.14.0 and older wrote only the config's (cameraExposureTimeInUs), which is what it asked the camera for.
	"""
	us = meta.get("exposureTimeInUs")
	if us is None and meta.get("cameraBackend") == "aravis":
		us = meta.get("cameraExposureTimeInUs")
	try:
		us = float(us)
	except (TypeError, ValueError, OverflowError):
		return None
	return us if meta.get("cameraMake") == "flir" and 0 < us < 60e6 else None # not NaN either; a minute: the longest a camera has


def LessExposure(cams):
	"""
	A camera sends a frame once it is exposed. One that exposes longer than the others sends every frame that much later
	after its pulse, and by arrival times alone that can look like a pulse missed: at 60 Hz, a ready camera exposing for 20 ms
	beside others at 2 ms was put one trigger late, all of its frames, and called sure (8 real cameras, 28 December 2026). So
	what its exposure has more than the shortest is taken off its arrival times (over_ns). Triggered cameras of one exposure,
	or with none known, keep theirs as they are.
	"""
	known = [(c, us) for c in cams if c["triggered"] and c.get("host_ns") is not None for us in [ExposureUs(c["meta"])] if
		us is not None]
	shortest = min((us for _, us in known), default=0)
	for c, us in known:
		if us > shortest:
			c["over_ns"] = int(round((us - shortest) * 1e3))
			c["host_ns"] = c["host_ns"] - c["over_ns"]


# ------------------------------------------------------------------ triggers

def OnBeat(ratio, clean, own=True):
	"""
	Each step between timestamps, in periods, with the frames that came late put back on the beat: a step of 1.6 and one of 0.4
	are two of 1. And which of them are pauses of no whole number of periods: such a pause leaves every frame after it off
	the beat before, where a late one is made up for by the next. clean: how far from whole a step can be for the timestamps
	alone. own: the steps that are the camera's own (all but those of a replug).
	"""
	ratio, uneven = ratio.copy(), own & (np.abs(ratio - np.rint(ratio)) > clean)
	pauses = np.zeros(len(ratio), bool)
	paused = PAUSED - 1 + max(1, np.median(np.rint(ratio))) if len(ratio) else PAUSED # a camera on every third pulse: 4.25
	# A few in a row that are whole together are late frames, however near the next ones are
	ends = np.diff(np.concatenate([[0], uneven, [0]]))
	first, last = np.flatnonzero(ends > 0), np.flatnonzero(ends < 0) # each run's first step, and the one after it
	time, long = np.cumsum(np.concatenate([[0], ratio])), np.cumsum(np.concatenate([[0], uneven & (ratio > paused)]))
	took, many = time[last] - time[first], last - first
	late = (many <= IN_A_ROW) & (np.abs(took - np.rint(took)) <= clean) & (long[last] - long[first] < 2)
	rows = np.flatnonzero(uneven)[np.repeat(late, many)]
	start = np.repeat(time[first[late]], many[late])
	# By where they end: 1.5 and 0.5 are 2 together, never 1 or 3. To the nearest, as triggercheck holds a count against the time
	ratio[rows] = np.rint(time[rows + 1] - start) - np.rint(time[rows] - start)
	uneven[rows] = False
	uneven &= np.convolve(uneven, np.ones(9))[4:4 + len(ratio)] <= 3 # of the rest, many close together are a rate of its own
	# A pause of 3.5 and its first frame half a period late are 4 and 0.5: a longer step beside such a short one is in it too
	short = np.convolve(uneven & (ratio <= paused), [1, 0, 1])[1:1 + len(ratio)] > 0
	rows = np.flatnonzero(uneven | own & (ratio > paused) & short)
	for run in np.split(rows, np.flatnonzero(np.diff(rows) > 1) + 1) if len(rows) else ():
		long = run[uneven[run] & (ratio[run] > paused)]
		if len(long) > 1: # two pauses with a frame between them
			pauses[long] = True
			continue
		after = np.cumsum(ratio[run])
		left = after[-1] - np.rint(after[-1])
		itself = run[uneven[run] & (ratio[run] > 1 + UNSETTLED)] # not the whole gap beside it
		pause = max(itself if len(itself) else run, key=lambda row: ratio[row])
		# At either end of the recording, nothing says that a short one wasn't a late frame
		pauses[pause] = abs(left) > clean and (ratio[pause] > paused or 0 < run[0] and run[-1] < len(ratio) - 1)
		after[run >= pause] -= left # whole again, whichever way the pause itself is rounded
		ratio[run] = np.diff(np.rint(after), prepend=0) # by where they end
		ratio[pause] += left if pauses[pause] else 0
	return ratio, pauses


def Steps(t, period, clean=IRREGULAR, joins=()):
	"""
	Trigger number of each timestamp, 0 for the first, and how many steps
	between timestamps were not a whole number of periods. What a pause of no
	whole number of periods is rounded by is carried to the next one, so that
	two of 3.5 are 7 in all, as for a camera with no frame between them. clean:
	how far from whole a step can be for the timestamps alone. joins: the rows of
	the first frames after the camera was plugged back in, whose steps are by
	arrival times: replug.Settle counts those.
	"""
	ratio = np.diff(t) / period
	steps = np.rint(ratio).astype(np.int64)
	own = np.ones(len(ratio), bool)
	own[np.asarray(joins, np.int64) - 1] = False
	irregular = int(np.sum(own & ((np.abs(ratio - steps) > IRREGULAR) | (steps < 1))))
	beat, pauses = OnBeat(ratio, clean, own)
	steps = np.rint(beat).astype(np.int64)
	steps[pauses] = np.diff(np.rint(np.cumsum(beat[pauses])), prepend=0).astype(np.int64)
	return np.concatenate([[0], np.cumsum(steps)]), steps, irregular


def NominalPeriod(cams):
	rates = sorted(set(float(c["meta"]["frameRate"]) for c in cams if c["triggered"]))
	if len(rates) > 1:
		raise AlignError("the triggered cameras have different frame rates ({}): one trigger cannot "
			"have made them".format(", ".join("{:g}".format(r) for r in rates)))
	if rates:
		return 1.0 / rates[0]
	# No triggered camera: the pulses the RatCams recorded are the trigger
	for c in cams:
		if c["ratcam"] and len(c["pulse_t"]) > 2:
			return float(np.median(np.diff(c["pulse_t"])))
	raise AlignError("nothing to align to: no triggered camera, and no RatCam recorded SYNC pulses")


def CountTriggers(cam, nominal):
	# Each frame's trigger, from 0, by the camera's own clock
	if len(cam["t"]) < 3:
		cam["warnings"].append("only {} frames".format(len(cam["t"])))
		return False
	cam["period"], cam["usual"], cam["period_error"] = OwnPeriod(cam["t"], nominal)
	unsteady = triggercheck.Unsteadiness(cam["t"], cam["period"])
	cam["steady"], cam["clean"] = unsteady <= triggercheck.UNSTEADY, triggercheck.Clean(unsteady)
	cam["k"], _, cam["irregular"] = Steps(cam["t"], cam["period"], cam["clean"], replug.Rows(cam))
	if cam["irregular"]:
		cam["warnings"].append("{} steps between frames are not a whole number of trigger periods"\
			.format(cam["irregular"]))
	return True


def CountGaps(cam):
	# The triggers a camera has no frame for, once its count (k) is settled
	steps = np.diff(cam["k"])
	cam["without_frame"] = int(np.sum(steps[steps > 1] - 1))
	numbers = np.diff(cam["frame"])
	cam["dropped"] = int(np.sum(numbers - 1))
	cam["missed"] = cam["without_frame"] - cam["dropped"]
	# Where the camera sent no frame (more triggers than frame numbers between two rows): the triggers between, from
	# 0 as k. Campy's own drops alone are none of them; a gap with both is taken whole.
	at = np.nonzero(steps > numbers)[0]
	cam["gaps"] = [(int(cam["k"][i]) + 1, int(cam["k"][i + 1]) - 1) for i in at]


def CountPulses(cam, nominal):
	# Each SYNC pulse's trigger, from 0, by the RatCam's clock
	p = cam["pulse_t"]
	if len(p) < 3:
		cam["warnings"].append("only {} SYNC pulses: is the trigger line wired to its SYNC input?".format(len(p)))
		return False
	cam["period"], cam["usual"], cam["period_error"] = OwnPeriod(p, nominal)
	cam["steady"], cam["clean"] = True, triggercheck.Clean(triggercheck.Unsteadiness(p, cam["period"]))
	cam["q"], steps, irregular = Steps(p, cam["period"], cam["clean"])
	cam["irregular"] = irregular
	if irregular > NOT_PERIODIC * len(steps):
		cam["warnings"].append("its SYNC pulses are not periodic ({} of {} steps irregular): a random sync "
			"train? campy-align needs the trigger line".format(irregular, len(steps)))
		return False
	cam["pulse_gaps"] = int(np.sum(steps[steps > 1] - 1))
	counted = np.diff(cam["pulse"])
	if np.any(counted != steps):
		cam["warnings"].append("its pulse counter disagrees with the pulse times at {} steps"\
			.format(int(np.sum(counted != steps))))
	return True


def SharePauses(cams, nominal):
	"""
	One pause, one length: a pause of an external trigger need not last a whole number of periods, and one of 40.5 is 40
	for one camera's clock and 41 for the next one's. A RatCam that has the pulses counts them for every camera. Without one,
	the cameras' frames together make one timeline of the trigger's beat (Beat), with each pause in it once, however much of
	the time around it each of them missed; every camera then takes the same count for it (TakePauses). A camera that was
	held up on its own, or slow for a while, makes no pause in it, and keeps its own count.
	"""
	def Times(c):
		return np.asarray(c["pulse_t"] if c["ratcam"] else c["t"], float)
	if len(cams) < 2:
		return
	known = all(len(c["pulse_host_ns"]) == len(c["pulse_t"]) if c["ratcam"] else c.get("host_ns") is not None and
		len(c["host_ns"]) for c in cams)
	at = {id(c): (triggercheck.Drift(Times(c), c["pulse_host_ns"], triggercheck.EYE_OFF) if c["ratcam"] else
		triggercheck.Drift(Times(c), c["host_ns"])) if known else Times(c) - Times(c)[0] for c in cams}
	cameras = [c for c in cams if not c["ratcam"]]
	settled = {id(c): np.zeros(len(c["t"]) - 1, bool) for c in cameras}
	for c in cameras: # the time a camera was unplugged is no pause: settled apart (replug.Settle)
		settled[id(c)][replug.Rows(c) - 1] = True
	clean = [c for c in cams if c["irregular"] <= 0.1 * len(Times(c))]
	for eye in sorted((c for c in clean if c["ratcam"]), key=lambda c: (round(abs(c["period"] / nominal - 1), 3), -len(c["q"]))):
		for c in cameras:
			CountedBy(eye, c, at[id(eye)], at[id(c)], settled[id(c)])

	# The cameras nearest to the rate set first (one at a rate of its own may have frames all through a pause), then the
	# steadiest, then the one with the most frames: whose frames the others' are put beside
	clean = sorted((c for c in clean if not c["ratcam"]), key=lambda c: (round(abs(c["period"] / nominal - 1), 3), round(c[
		"clean"], 2), -len(c["t"])))
	steps, breaks = {}, {}
	for c in clean:
		steps[id(c)], breaks[id(c)] = Breaks(c)
		at[id(c)] = at[id(c)] + np.concatenate([[0], np.cumsum(steps[id(c)] - np.diff(c["t"]) / c["period"])]) * c["period"]
	near = lambda a, b: abs(a["period"] / b["period"] - 1) < triggercheck.NEAR
	# Plugged back in while the computer was held up, a camera can be put seconds from where it was, onto the others' pauses
	clean = [c for c in clean if all(j["why"] is None for j in c.get("joins", ()))]
	for c in clean: # two pauses of half periods in one of its gaps are a whole number: where another camera broke, it did too
		for other in clean:
			if other is not c and near(other, c):
				_Around(c, at[id(c)], breaks[id(c)], at[id(other)], np.flatnonzero(breaks[id(other)] & ~settled[id(other)]))
	clean = [c for c in clean if not RanThrough(c, [other for other in clean if other is not c and near(other, c)], at, breaks)]
	for i, lead in enumerate(clean):
		beside = [c for c in clean if near(lead, c)]
		if not any(np.any((breaks[id(c)] | (np.diff(c["k"]) != np.rint(steps[id(c)]))) & ~settled[id(c)]) for c in (beside if i == 0
				else [lead])):
			continue
		mine = at[id(lead)]
		period = lead["period"] * (mine[-1] - mine[0]) / (lead["t"][-1] - lead["t"][0]) # on the computer's clock
		on = {id(c): at[id(c)] - _Later(at[id(c)], mine, period) for c in cameras if near(lead, c) and (c in beside or id(c) not
			in breaks)}
		beat = Beat([(on[id(c)], steps[id(c)], c["clean"], np.flatnonzero(breaks[id(c)]), Late(np.diff(on[id(c)]) / period,
			steps[id(c)])) for c in [lead] + [c for c in beside if c is not lead]], period)
		for c in cameras:
			if id(c) in on:
				TakePauses(c, on[id(c)], steps.get(id(c), np.diff(c["t"]) / c["period"]), beat, period, settled[id(c)])


def CountedBy(eye, cam, theirs, mine, settled):
	"""SharePauses, for one camera's gaps by a RatCam's count of the pulses. theirs, mine: their times on one clock."""
	gaps = np.flatnonzero((np.diff(cam["t"]) / cam["period"] > 1.5) & ~settled)

	def Nearest(times):
		i = np.clip(np.searchsorted(theirs, times), 1, len(theirs) - 1)
		return i - (times - theirs[i - 1] < theirs[i] - times)
	before, after = Nearest(mine[gaps]), Nearest(mine[gaps + 1])
	more = ((mine[gaps + 1] - theirs[after]) - (mine[gaps] - theirs[before])) / eye["period"]
	steps, own = eye["q"][after] - eye["q"][before] + np.rint(more).astype(np.int64), np.diff(cam["t"])[gaps] / cam["period"]
	# It can round a pause the other way, no more: further apart, the camera's frames beside the gap all came late
	seen = (after > before) & (np.abs(more - np.rint(more)) < UNSETTLED) & (np.abs(steps - own) < 1.5 + triggercheck.CLOCKS * own)
	_Count(cam, gaps[seen], steps[seen], settled)


def _Count(cam, gaps, steps, settled):
	# A camera's pulses in these of its gaps, settled
	every = np.diff(cam["k"])
	every[gaps] = steps
	cam["k"] = np.concatenate([[0], np.cumsum(every)])
	settled[gaps] = True


def Breaks(cam):
	"""
	A camera's steps in periods, late frames put back on the beat (OnBeat); and in which of them the trigger's beat may have
	broken: its pauses of no whole number of periods, and the times it was unplugged.
	"""
	own = np.ones(len(cam["t"]) - 1, bool)
	own[replug.Rows(cam) - 1] = False
	steps, pauses = OnBeat(np.diff(cam["t"]) / cam["period"], cam["clean"], own)
	return steps, pauses | ~own


def _Around(cam, mine, breaks, theirs, rows):
	# Adds to a camera's breaks each longer step of its own that another one's break (rows) is in
	if not len(rows):
		return
	own = np.flatnonzero((np.diff(cam["t"]) / cam["period"] > 1.5) & ~breaks)
	i = np.searchsorted(theirs[rows], mine[own] - cam["period"] / 2)
	breaks[own[(i < len(rows)) & (theirs[rows + 1][np.minimum(i, len(rows) - 1)] <= mine[own + 1] + cam["period"] / 2)]] = True


def RanThrough(cam, others, at, breaks):
	"""
	Whether a camera had frames all through the other cameras' pauses, more often than it paused with them: it isn't on this
	trigger, whatever its rate, and says nothing about its beat. A frame missed is no pause: that leaves the next on the beat.
	"""
	mine, rows, half = at[id(cam)], np.flatnonzero(breaks[id(cam)]), cam["period"] / 2
	through = paused = 0
	for other in others:
		theirs = np.setdiff1d(np.flatnonzero(breaks[id(other)]), replug.Rows(other) - 1)
		start, end = at[id(other)][theirs] + half, at[id(other)][theirs + 1] - half
		there = (mine[0] < start) & (mine[-1] > end)
		broke = np.searchsorted(mine[rows], end) > np.searchsorted(mine[rows + 1], start, side="right")
		paused += int(np.sum(there & broke))
		through += int(np.sum(there & ~broke & (np.searchsorted(mine, end) > np.searchsorted(mine, start))))
	return through > paused


def _Later(mine, theirs, period):
	"""
	How much later than another camera's a camera's frames of one pulse reached the computer (s), to within whole periods: one
	more or less puts all of its frames a pulse aside, and the time between any two of them stays what it was.
	"""
	times = mine[::max(1, len(mine) // 4000)]
	i = np.clip(np.searchsorted(theirs, times), 1, len(theirs) - 1)
	late = np.where(times - theirs[i - 1] < theirs[i] - times, times - theirs[i - 1], times - theirs[i]) / period
	late = late[np.abs(late) < 1]
	return float(np.angle(np.mean(np.exp(2j * np.pi * late)))) / (2 * np.pi) * period if len(late) else 0.0


def Late(arrived, own):
	"""Whether frames beside these gaps came late: how long they are by when the frames arrived, and by the camera's own clock."""
	return np.abs(arrived - own) > UNSETTLED / 2 + APART * own


def Beat(cameras, period):
	"""
	The trigger's beat as these cameras' frames show it together, in time: [(from, to, periods, pulses)], the last two since the
	stretch before. Between two stretches no camera has a frame: a pause, or pulses they all missed. What an uneven one is
	rounded by is carried to the next, as in Steps. cameras: [(times on one clock, each step in its own periods, how far from
	whole one can be that is, after which frames the beat may have broken, which steps have late frames beside them)]; each one
	after the first fills what those before it left open.
	"""
	beat = []
	for camera in cameras:
		before, beat = beat, []
		for stretch in before + [None]:
			left, right = beat[-1][1] if beat else None, stretch[0] if stretch else None
			inside = [] if stretch and stretch[4] else _Inside(*camera, left, right, period)
			for new in inside + ([stretch] if stretch else []):
				between = inside and beat and (new is inside[0] or new is stretch) # from one camera's frame to another's
				if between:
					new[2:] = [(new[0] - beat[-1][1]) / period, UNSETTLED / 2, False]
				if between and new[2] < 1.5:
					beat[-1][1] = max(beat[-1][1], new[1]) # the next pulse: the beat went on
				else:
					beat.append(new)
	start, end, long, clean = np.array([b[:4] for b in beat]).T
	long[0] = 0
	uneven = np.where(np.abs(long - np.rint(long)) > clean, long, np.rint(long))
	return start, end, long, np.diff(np.floor(np.cumsum(uneven) + 0.5), prepend=0).astype(np.int64)


def _Inside(times, steps, clean, breaks, late, left, right, period):
	"""
	A camera's stretches between two of the beat's (None: before the first, after the last): [[from, to, periods since the one
	before, how near to whole those are if they are, whether frames beside that gap came late]]. None of them when they
	themselves came late.
	"""
	next_one = (1 - UNSETTLED) * period # nearer, it is a frame of the same pulse
	a = 0 if left is None else int(np.searchsorted(times, left + next_one))
	b = len(times) if right is None else int(np.searchsorted(times, right - next_one))
	if a >= b:
		return []
	within = breaks[np.searchsorted(breaks, a - 1):np.searchsorted(breaks, b)]
	if (left is not None or right is not None) and np.any(late[within]):
		return []
	ends = within[(within >= a) & (within < b - 1)].tolist() + [b - 1]
	starts = [a] + [i + 1 for i in ends[:-1]]
	return [[float(times[i]), float(times[j]), float(steps[i - 1]) if i else 0.0, clean, bool(i and late[i - 1])] for i, j in
		zip(starts, ends)]


def TakePauses(cam, times, own, beat, period, settled):
	"""
	A camera's pulses in each of its gaps: the beat's own count of the pauses in it, and the periods around them. times: its
	frames', on the beat's clock; own: each step in its own periods (Breaks). Those by when
	its frames reached the computer; but where its own clock has the gap shorter or longer than that, they came late, and it
	is its clock that counts.
	"""
	start, end, long, pulses = beat
	gaps = np.flatnonzero((own > 1 + UNSETTLED) & ~settled)
	gaps = gaps[(times[gaps] > start[0] - period / 2) & (times[gaps + 1] < end[-1] + period / 2)]
	middle = (end[:-1] + start[1:]) / 2
	first, last = np.searchsorted(middle, times[gaps]), np.searchsorted(middle, times[gaps + 1])

	def Within(each): # of each pause, those in each gap together
		total = np.concatenate([[0], np.cumsum(each)])
		return total[last] - total[first]
	around = (times[gaps + 1] - times[gaps] - Within(start[1:] - end[:-1])) / period
	by_clock = own[gaps] - Within(long[1:])
	around = np.where(np.abs(around - by_clock) > UNSETTLED / 2 + APART * own[gaps], by_clock, around)
	sure = np.abs(around - np.rint(around)) < UNSETTLED
	_Count(cam, gaps[sure], (np.rint(around).astype(np.int64) + Within(pulses[1:]))[sure], settled)


# ------------------------------------------------------------------ starts

def Starts(cams, period, ready=None):
	"""
	Each camera's first trigger, as an offset from the earliest camera's. From
	when the camera's first frame (or a RatCam's first pulse) reached the
	computer.

	A RatCam's pulse arrives a moment after its trigger; a triggered camera's
	frame arrives after its exposure, readout and transfer, a good part of a
	period later (its exposure beyond the shortest one's is taken off: LessExposure).
	So against a RatCam, a camera's start is rounded down after
	allowing FRAME_LAG periods early; between cameras of one kind, to nearest.
	A RatCam placed against a triggered camera (the RatCam was not ready, and
	that camera was) is the same pair the other way round: rounded up after
	allowing FRAME_LAG periods late, so that either way round the pair ends up
	the same number of triggers apart, and is as sure of it.

	ready: the cameras that were grabbing before campy started the trigger
	(trigger.json), or campy-box the box's board's camera pulses (its
	cameras.json): ReadStart. Their first frame is the trigger's first pulse,
	so they start at trigger 1, and the earliest of them is the reference that
	places the others. A ready camera is checked only against the earliest ready
	camera of its own kind: cameras of one kind take about as long from pulse to
	arrival, so a whole period later there means pulses it missed. Across kinds
	that delay is unknown (a frame can take most of a period, more than
	FRAME_LAG allows), so arrival times there cannot overrule the record.

	Frames campy numbered before the first one it saved (lost in an ffmpeg that
	stopped, or dropped) had pulses of their own: a camera's start is its frame
	1's, and its first saved frame is that many pulses later (ahead). Not those of
	a camera unplugged before its first frame: replug.Begin.
	"""
	ready = ready or set()
	for c in cams:
		c["start"], c["start_how"], c["unsure"] = 0, "assumed", False
		c["ready"] = c["name"] in ready
		if c["ratcam"] and "q" in c and len(c["pulse_host_ns"]) == len(c["pulse_t"]):
			c["anchor_ns"] = 1e9 * float(triggercheck.Drift(c["pulse_t"], c["pulse_host_ns"], triggercheck.EYE_OFF)[0])
		elif not c["ratcam"] and c.get("host_ns") is not None and len(c["host_ns"]):
			# host_ns can stop short of the frames (LoadCamera): those it has
			c["anchor_ns"] = 1e9 * float(triggercheck.Drift(c["t"], c["host_ns"])[0])
		c["ahead"] = 0 if c["ratcam"] or not len(c["frame"]) else max(0, int(c["frame"][0]) - 1)
		if "anchor_ns" in c and not c.get("begun_late"):
			c["anchor_ns"] -= c["ahead"] * period * 1e9
	known = [c for c in cams if not c.get("begun_late")]
	for c in sorted((c for c in cams if c.get("begun_late") and "anchor_ns" in c), key=lambda c: c["anchor_ns"]):
		replug.Begin(c, known, period)
		known += [c] if c.get("begin_doubt") is None else []

	anchored = [c for c in cams if "anchor_ns" in c]
	armed = [c for c in anchored if c["ready"]]
	ref = ArrivalStarts(anchored, period, armed or anchored) if anchored else None

	for c in cams:
		if c["ready"]:
			c["start"], c["start_how"], c["unsure"] = 0, "ready before the trigger", False
	for ratcam in (True, False):
		group = [c for c in armed if c["ratcam"] == ratcam]
		if not group:
			continue
		base = min(group, key=lambda c: c["anchor_ns"])
		for c in group:
			delta = (c["anchor_ns"] - base["anchor_ns"]) / (period * 1e9)
			missed = int(np.rint(delta))
			if missed >= 1 and abs(delta - missed) <= UNSURE:
				c["start"], c["start_how"] = missed, "arrival times"
				c["warnings"].append("was grabbing before the trigger started, but its first frame came at "
					"trigger {}: it missed its first {}".format(missed + 1, missed))
			elif delta >= 1:
				# A period late or more is a pulse missed, or frames that take that much longer than the others'
				c["unsure"] = True
				c["warnings"].append("was grabbing before the trigger started, but its first frame came {:.1f} periods after "
					"the first camera's: it may have missed its first {}".format(delta, missed))
	for c in cams:
		c["start"] += c["ahead"]
		if c.get("first_pulse") is not None and (c["start"] != c["first_pulse"] or c["unsure"] or not c["ready"]):
			# The trigger's own count says (triggercheck.Judge)
			c["start"], c["start_how"], c["unsure"] = c["first_pulse"], "the trigger's count", False
	return ref


def ArrivalStarts(anchored, period, candidates):
	# Starts from arrival times, against the earliest of candidates (a RatCam if any)
	pulses = [c for c in candidates if c["ratcam"]]
	ref = min(pulses or candidates, key=lambda c: c["anchor_ns"])
	for c in anchored:
		delta = (c["anchor_ns"] - ref["anchor_ns"]) / (period * 1e9)
		if ref["ratcam"] != c["ratcam"]:
			# The triggered camera of the pair, and how many periods after the
			# RatCam's first pulse its first frame arrived
			triggered, after = (c, delta) if ref["ratcam"] else (ref, -delta)
			apart = int(np.floor(after + FRAME_LAG)) # triggers from the RatCam's start to the camera's
			triggered["lag_ms"] = round((after - apart) * period * 1e3 + triggered.get("over_ns", 0) / 1e6, 2)
			c["unsure"] = after - apart > 1 - UNSURE or after - apart < -EARLY
			start = apart if ref["ratcam"] else -apart
		else:
			start = int(np.rint(delta))
			c["unsure"] = abs(delta - start) > UNSURE
		c["start"], c["start_how"] = start, "arrival times"
	# Trigger 1 is the earliest camera's first trigger
	first = min(c["start"] for c in anchored)
	for c in anchored:
		c["start"] -= first
	return ref


# ------------------------------------------------------------------ align

def FrameRate(cams):
	# frameRate of the triggered cameras (NominalPeriod has made sure they share one), or None
	return next((float(c["meta"]["frameRate"]) for c in cams if c["triggered"]), None)


def Align(cams, ready=None, rule=None, record=None):
	"""
	Each camera's triggers (trigger, t_s), for those that kept to them. record: the trigger's own
	(triggercheck.Read). Returns (the trigger's period, the camera the starts were placed by, the record used).
	"""
	nominal = NominalPeriod(cams)
	for c in cams:
		if c["ratcam"]:
			c["usable"] = CountPulses(c, nominal)
		else:
			c["usable"] = c["triggered"] and CountTriggers(c, nominal)
			if not c["triggered"]:
				c["warnings"].append("not triggered, and not a RatCam: nothing ties it to the trigger")

	counted = [c for c in cams if c["usable"]]
	if record is None or record.evidence != triggercheck.COUNT: # a count says itself how long a pause was
		SharePauses(counted, nominal)
	replug.Settle(counted, record)
	record, judged = triggercheck.Judge(counted, nominal, record)
	for c in counted:
		if c["check"] == triggercheck.REFUSED:
			c["usable"] = False
			c["frames_per_s"] = triggercheck.FramesPerSecond(c)
			c["warnings"].append("{}{}: not aligned (no {})".format(c["check_why"], From(c), ALIGNED))
		if not c["ratcam"]:
			CountGaps(c)

	# The trigger's period: of the cameras that kept to it, else as the check took it to be
	usable = [c for c in cams if c["usable"]]
	kept = [c["period"] for c in usable if c["check"] == triggercheck.PASSED and c["steady"]]
	period = float(np.median(kept)) if kept else judged or float(np.median([c["period"] for c in usable] or [nominal]))
	ref = Starts(usable, period, ready)
	triggercheck.CheckStart(usable, record, FRAME_LAG)
	for c in usable:
		if c["check"] == triggercheck.UNCONFIRMED:
			c["warnings"].append("unconfirmed: {}{}. Its trigger numbers may be wrong".format(c["check_why"], From(c)))

	for c in cams:
		if not c["usable"]:
			continue
		if c["ratcam"]:
			pulse_trigger = c["q"] + c["start"] + 1
			f, p = c["frame_t"], c["pulse_t"]
			trigger = np.interp(f, p, pulse_trigger)
			before, after = f < p[0], f > p[-1]
			trigger[before] = pulse_trigger[0] - (p[0] - f[before]) / c["period"]
			trigger[after] = pulse_trigger[-1] + (f[after] - p[-1]) / c["period"]
			c["trigger"] = trigger
			c["between_pulses"] = ~(before | after)
		else:
			c["trigger"] = c["k"] + c["start"] + 1
		c["t_s"] = (c["trigger"] - 1) * period
		if rule is not None and rule.rule == syncmatch.EXACT:
			c["t_s"] = c["t_s"] + PlanOffsetS(rule, c["trigger"])
	return period, ref, record


def From(c):
	# Where a camera's trigger numbers go wrong, for its warning
	return "" if c["check_from"] is None or len(c["frame"]) and c["check_from"] == int(c["frame"][0]) else \
		", from about frame {} on".format(c["check_from"])


def Pauses(cams):
	"""
	Where the trigger paused: [(first, last)] triggers (on the timeline, from
	1) that no triggered camera recording then has a frame for. Needs two of
	them: one camera alone can't tell a pause from pulses it missed. A camera
	that has ended, or not begun, is not asked. One that was unplugged then has no
	frame either, so beside it a single other camera's gap is only a pause when
	it is longer than a pulse or two missed. Each camera's in_pauses: how many of
	its triggers without a frame were in them.
	"""
	cams = [c for c in cams if c["usable"] and not c["ratcam"]]
	for c in cams:
		c["in_pauses"] = 0
	sure = [c for c in cams if c["check"] == triggercheck.PASSED]
	asked = sure if len(sure) > 1 else cams # one whose numbers may be wrong would place a pause elsewhere
	if len(asked) < 2:
		return []
	# Along the timeline: how many cameras are recording (between their first frame and last), and how many have a gap
	at, recording, gap, away = [], [], [], []
	for c in asked:
		first, last = int(c["trigger"][0]), int(c["trigger"][-1])
		at += [first, last + 1]
		recording += [1, -1]
		gap += [0, 0]
		away += [0, 0]
		for a, b in c["gaps"]:
			at += [a + c["start"] + 1, b + c["start"] + 2]
			recording += [0, 0]
			gap += [1, -1]
			away += [0, 0]
		for row in replug.Rows(c):
			at += [int(c["trigger"][row - 1]) + 1, int(c["trigger"][row])]
			recording += [0, 0]
			gap += [0, 0]
			away += [1, -1]
	where, index = np.unique(np.array(at, np.int64), return_inverse=True)
	recording = np.cumsum(np.bincount(index, recording)).astype(int)
	gap = np.cumsum(np.bincount(index, gap)).astype(int)
	there = recording - np.cumsum(np.bincount(index, away)).astype(int)
	paused = (recording > 1) & (gap == recording)
	edges = np.flatnonzero(np.diff(np.concatenate([[False], paused, [False]]).astype(int)))
	pauses = [(int(where[a]), int(where[b]) - 1) for a, b in zip(edges[::2], edges[1::2]) if there[a:b].max() > 1 or
		where[b] - where[a] > PAUSED]
	for c in cams:
		mine = [(a + c["start"] + 1, b + c["start"] + 1) for a, b in c["gaps"]]
		c["in_pauses"] = Shared(mine, pauses)
		c["missed"] = max(0, c["missed"] - c["in_pauses"])
	return pauses


def Uneven(c, pauses):
	"""
	How many of a camera's steps between frames are not a whole number of periods (Steps' irregular), those across a pause of
	the trigger aside: a pause need not last whole periods. There, which trigger a frame is may be off. Not the steps in which
	it was unplugged, as in Steps: replug.Settle counts those, and a camera it isn't sure of doesn't pass.
	"""
	ratio = np.diff(c["t"]) / c["period"]
	ratio[replug.Rows(c) - 1] = 1
	at = np.flatnonzero((np.abs(ratio - np.rint(ratio)) > IRREGULAR) | (np.rint(ratio) < 1))
	return sum(1 for i in at if not Shared([(int(c["trigger"][i]) + 1, int(c["trigger"][i + 1]) - 1)], pauses))


def Shared(gaps, pauses):
	# How many triggers of these gaps are in the pauses: both in order, none overlapping its neighbour
	total = i = 0
	for a, b in gaps:
		while i < len(pauses) and pauses[i][1] < a:
			i += 1
		j = i
		while j < len(pauses) and pauses[j][0] <= b:
			total += min(b, pauses[j][1]) - max(a, pauses[j][0]) + 1
			j += 1
	return total


def PausesText(pauses, period):
	if not pauses:
		return None
	n = sum(b - a + 1 for a, b in pauses)
	where = "; ".join("{} trigger{} ({:.2f} s) from trigger {} ({:.2f} s in)".format(b - a + 1, "" if a == b else "s",
		(b - a + 1) * period, a, (a - 1) * period) for a, b in pauses[:5])
	return "The trigger paused {} time{}, {} triggers ({:.2f} s) in all, with no frame in any camera: {}{}. No frame " \
		"is lost there, but each frame after is later than its number says; aligned.csv's t_s has the right time."\
		.format(len(pauses), "" if len(pauses) == 1 else "s", n, n * period, where, "; ..." if len(pauses) > 5 else "")


# ------------------------------------------------------------------ output

def CameraSummary(c):
	s = {"make": c["make"], "frames": int(len(c["frame"])), "warnings": c["warnings"],
		"frame_times_sha256": TimesSha256(c["folder"])}
	if "check" in c:
		s["trigger_check"] = c["check"]
		if c["check_why"]:
			s["trigger_check_why"] = c["check_why"]
			s["trigger_check_from_frame"] = c["check_from"]
	if c.get("joins") and "k" in c:
		s["unplugged"] = replug.Summary(c)
	if not c["usable"]:
		s["aligned"] = False
		if "frames_per_s" in c:
			s["frames_per_s"] = c["frames_per_s"]
		return s
	s.update({
		"aligned": True,
		"first_trigger": round(float(c["trigger"][0]), 3) if len(c["trigger"]) else None,
		"last_trigger": round(float(c["trigger"][-1]), 3) if len(c["trigger"]) else None,
		"start_trigger": int(c["start"]) + 1,
		"start_from": c["start_how"],
		"start_unsure": bool(c["unsure"]),
		"period_ms_own_clock": round(c["period"] * 1e3, 5),
		})
	if c["ratcam"]:
		s.update({
			"pulses": int(len(c["pulse_t"])),
			"triggers_without_pulse": c["pulse_gaps"],
			"frames_outside_pulses": int(np.sum(~c["between_pulses"])),
			})
	else:
		s.update({
			"triggers_without_frame": c["without_frame"],
			"dropped_by_campy": c["dropped"],
			"in_trigger_pauses": c.get("in_pauses", 0),
			"missed_by_camera": c["missed"],
			"irregular_steps": c.get("uneven", c["irregular"]), # outside the trigger's pauses
			})
		if "lag_ms" in c:
			s["frame_lag_after_pulse_ms"] = c["lag_ms"]
		if "over_ns" in c:
			s["exposure_over_shortest_ms"] = round(c["over_ns"] / 1e6, 3)
	return s


def WriteAligned(c):
	path = os.path.join(c["folder"], ALIGNED)
	with open(path, "w", newline="") as f:
		w = csv.writer(f)
		if c["ratcam"]:
			w.writerow(["frame", "trigger", "t_s", "between_pulses"])
			for row in zip(c["frame"], c["trigger"], c["t_s"], c["between_pulses"]):
				w.writerow([int(row[0]), "{:.4f}".format(row[1]), "{:.6f}".format(row[2]), int(row[3])])
		else:
			w.writerow(["frame", "trigger", "t_s"])
			for row in zip(c["frame"], c["trigger"], c["t_s"]):
				w.writerow([int(row[0]), int(row[1]), "{:.6f}".format(row[2])])
	return path


def SetAside(c):
	# An earlier campy-align's aligned.csv for a camera this one doesn't align: what reads triggers goes by that file
	path = os.path.join(c["folder"], ALIGNED)
	if not os.path.exists(path):
		return
	try:
		os.replace(path, os.path.join(c["folder"], SET_ASIDE))
		c["warnings"].append("the {} an earlier campy-align wrote for it is now {}: don't use it".format(ALIGNED, SET_ASIDE))
	except OSError as e: # open in another program, on Windows
		c["warnings"].append("its {} is an earlier campy-align's and wrong, and couldn't be set aside: delete it ({})".format(
			ALIGNED, e))


def Describe(c):
	if not c["usable"]:
		if not len(c["frame"]):
			return "no frames: not aligned"
		return "not aligned" + (": it did not keep to the trigger" if c.get("check") == triggercheck.REFUSED else "")
	if c["ratcam"] and not len(c["frame"]):
		text = "no frames; {} pulses".format(len(c["pulse_t"]))
	elif c["ratcam"]:
		text = "{} frames between triggers {:.1f} and {:.1f}; {} pulses".format(
			len(c["frame"]), c["trigger"][0], c["trigger"][-1], len(c["pulse_t"]))
	else:
		text = "{} frames, triggers {}-{}".format(len(c["frame"]), c["trigger"][0], c["trigger"][-1])
		if c["without_frame"]:
			text += ": {} triggers without a frame ({} dropped by campy, {}{} missed by the camera)".format(
				c["without_frame"], c["dropped"], "{} while the trigger paused, ".format(c["in_pauses"])
				if c.get("in_pauses") else "", c["missed"])
	if c["start_how"] == "assumed":
		text += "; started at trigger {} (assumed: no arrival times)".format(c["start"] + 1)
	elif c["start_how"] == "the trigger's count":
		text += "; started at trigger {} (by the trigger's own count)".format(c["start"] + 1)
	elif c["start_how"] == "ready before the trigger":
		text += "; started at trigger 1 (grabbing before the trigger started)"
	else:
		text += "; started at trigger {}{}".format(c["start"] + 1, " (could be off by one)" if c["unsure"] else "")
	return text


def Run(folder, log=print):
	cams = LoadRecording(folder)
	ready, ready_from = ReadStart(folder)
	rule, rule_from = ReadFrameRule(folder)
	period, ref, record = Align(cams, ready, rule, triggercheck.Read(folder, FrameRate(cams)))
	pauses = Pauses(cams)
	for c in cams:
		if c["usable"] and not c["ratcam"]:
			c["uneven"] = Uneven(c, pauses)
	# Only now: how the others are placed doesn't go by these
	cams = sorted(cams + NoFrames(folder), key=lambda c: c["folder"])
	cameras = {}
	for c in cams:
		if c["usable"] or len(c["frame"]) or c["name"] not in cameras: # (two folders of one name: the one with frames)
			cameras[c["name"]] = CameraSummary(c)
	summary = {
		"trigger_period_s": period,
		"trigger_rate_hz": 1.0 / period,
		"trigger_record": record.Json(),
		"ready_before_trigger": sorted(ready) if ready is not None else None,
		"ready_before_trigger_from": ready_from,
		"starts_from": ref["name"] if ref else None,
		"trigger_pauses": [{"first_trigger": a, "triggers": b - a + 1, "seconds": round((b - a + 1) * period, 6),
			"at_s": round((a - 1) * period, 6)} for a, b in pauses],
		"cameras": cameras,
		}
	if rule is not None and rule.rule == syncmatch.EXACT:
		# Only for the exact rule: a recording by the floor rule (every one before it) reads as it always did
		summary["trigger_period_rule"] = dict(rule.Record(), rises=rule.Describe(), from_file=rule_from)
	# The old aligned.csv of a camera that is not aligned goes first, then the old alignment.json, and the new one comes
	# last: stopped anywhere (a full disk, a file open in another program), no files are left that vouch for such a
	# camera. What reads an aligned.csv doubts it without an alignment.json that describes it
	for c in cams:
		if not c["usable"]:
			SetAside(c)
	try:
		os.remove(os.path.join(folder, "alignment.json"))
	except FileNotFoundError:
		pass
	for c in cams:
		if c["usable"]:
			WriteAligned(c)
	with open(os.path.join(folder, "alignment.json"), "w") as f:
		strictjson.dump(summary, f, indent=2)

	if any(c["usable"] and c.get("ready") for c in cams):
		log("Trigger period {:.4f} ms ({:.4f} Hz). Trigger 1 is the trigger's first pulse: {} started it "
			"once the cameras were grabbing.".format(period * 1e3, 1.0 / period, "campy-box (the operant box's board)"
			if ready_from == BOX_RECORD else "campy"))
	elif any(c["usable"] for c in cams):
		log("Trigger period {:.4f} ms ({:.4f} Hz). Trigger 1 is the first trigger any camera recorded{}."\
			.format(period * 1e3, 1.0 / period, ", by arrival times" if ref else " (assumed: no arrival times)"))
	else:
		log("No camera could be put on a trigger timeline:")
	if record.evidence != triggercheck.NONE:
		log("The trigger's own record: {} by {} ({}).".format("a count of {} pulses".format(record.Pulses()) if
			record.evidence == triggercheck.COUNT else "the rate set, {:.4f} Hz,".format(1 / record.period_s), record.by, record.file))
	if "trigger_period_rule" in summary:
		log("The trigger's frames are on the exact rule ({}, from {}): each trigger's t_s has the plan's offset from "
			"evenly spaced, under {} us.".format(rule.Describe(), rule_from, rule.tick_ns / 1000))
	if pauses:
		log(PausesText(pauses, period))
	width = max(len(c["name"]) for c in cams)
	for c in cams:
		log("  {:<{w}}  {:<6}  {}".format(c["name"], c["make"], Describe(c), w=width))
		for warning in c["warnings"]:
			log("  {:<{w}}  WARN    {}".format("", warning, w=width))
	log("Wrote {}{}.".format("aligned.csv in each aligned camera's folder, and "
		if any(c["usable"] for c in cams) else "", os.path.join(folder, "alignment.json")))
	return summary


def Main(argv=None):
	parser = argparse.ArgumentParser(prog="campy-align",
		description="Put every camera of a campy recording on the trigger's timeline.")
	parser.add_argument("folder", help="the recording's folder: videoFolder/<date_time> (sessionFolder), or videoFolder")
	args = parser.parse_args(argv)
	try:
		summary = Run(args.folder)
	except AlignError as e:
		print("campy-align: {}".format(e), file=sys.stderr)
		return 1
	return 0 if any(c["aligned"] for c in summary["cameras"].values()) else 1


if __name__ == "__main__":
	sys.exit(Main())
