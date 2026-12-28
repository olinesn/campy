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

What it works out, for every camera:
- the trigger behind each frame, from the camera's own timestamps. A step of
  n periods between two frames means n - 1 triggers left no frame: campy
  dropped some itself (a gap in frametimes.npy's frame numbers, when the
  encoder fell behind) and the camera missed the rest;
- where the trigger paused: triggers that no triggered camera has a frame
  for, with two cameras or more. No frame is lost there, but every frame
  after is later than its number says. A camera's "missed" triggers leave
  those out;
- which cameras kept to the trigger at all (OffTrigger). One that ran slower
  than it (its USB limit or its exposure too long for the frame rate) has
  frames that are not of its pulses, so it is not aligned: "aligned" false,
  no aligned.csv, and a warning with its rate and the trigger's;
- for a RatCam, each frame's fractional trigger, between the pulses around it;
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

Writes aligned.csv in each camera folder, alignment.json in the recording
folder, and prints a summary.
"""

import argparse, ast, csv, json, os, sys
import numpy as np

from campy import livehealth, newfiles, segments, strictjson, syncmatch


IRREGULAR = 0.25   # a step this far from a whole number of periods is not a clean trigger step
NOT_PERIODIC = 0.2 # more irregular steps than this share: not a periodic trigger
OFF_TRIGGER = 0.002, 0.03 # a camera's count of the pulses this share (and 2) off the others': it did not keep to the
                   # trigger. The second for unsteady timestamps, whose steps are themselves miscounted now and then
OFF_BEAT = 0.25    # below this, frames keep to no beat (OnBeat: 1 for steady ones, 0.37 for 35 % of a period off at random)
BEAT_FRAMES = 16   # OnBeat and Spells look at this many frames at a time
STEADY = 0.9       # OnBeat of a camera whose steps are worth looking at one by one (Spells)
UNEVEN = 0.1       # Spells: a step this far from a whole number of periods is not from one pulse to another
UNSURE = 0.3       # a start offset this far from a whole number of triggers could be off by one
FRAME_LAG = 0.2    # see Starts: frames reach the computer after their trigger's pulse does
WINDOW = 50        # arrivals per window when fitting a clock to the computer's (ClockMap)
# The files that say which cameras were grabbing before the trigger's first pulse (ReadStart): in the recording's
# folder, with "/" as alignment.json's ready_before_trigger_from names them
TRIGGER_RECORD = newfiles.TRIGGER_FILE # campy started the trigger (ReadTriggerStart)
BOX_RECORD = (newfiles.BOX_LOGS + ".cameras.json").replace(os.sep, "/") # campy-box, the box's board's (ReadBoxStart)


class AlignError(Exception):
	pass


# ------------------------------------------------------------------ reading

def ReadMetadata(path):
	meta = {}
	with newfiles.ReadMetadataText(path) as f:
		for row in csv.reader(f):
			if len(row) == 2:
				try:
					meta[row[0]] = ast.literal_eval(row[1])
				except (ValueError, SyntaxError):
					meta[row[0]] = row[1]
	return meta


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
	if not record.get("triggerStarted"):
		return None
	return set(record.get("readyBeforeTrigger") or [])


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
	return cams


# ------------------------------------------------------------------ triggers

def OwnPeriod(t, nominal):
	# The trigger period on one camera's clock: the median single step
	dt = np.diff(t)
	single = dt[np.abs(dt / nominal - 1) < IRREGULAR]
	return float(np.median(single)) if len(single) else nominal


def Steps(t, period):
	"""
	Trigger number of each timestamp, 0 for the first, and how many steps
	between timestamps were not a whole number of periods.
	"""
	ratio = np.diff(t) / period
	steps = np.rint(ratio).astype(np.int64)
	irregular = int(np.sum((np.abs(ratio - steps) > IRREGULAR) | (steps < 1)))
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
	cam["period"] = OwnPeriod(cam["t"], nominal)
	cam["k"], steps, cam["irregular"] = Steps(cam["t"], cam["period"])
	cam["without_frame"] = int(np.sum(steps[steps > 1] - 1))
	numbers = np.diff(cam["frame"])
	cam["dropped"] = int(np.sum(numbers - 1))
	cam["missed"] = cam["without_frame"] - cam["dropped"]
	# Where the camera sent no frame (more triggers than frame numbers between two rows): the triggers between, from
	# 0 as k. Campy's own drops alone are none of them; a gap with both is taken whole.
	at = np.nonzero(steps > numbers)[0]
	cam["gaps"] = [(int(cam["k"][i]) + 1, int(cam["k"][i + 1]) - 1) for i in at]
	if cam["irregular"]:
		cam["warnings"].append("{} steps between frames are not a whole number of trigger periods"\
			.format(cam["irregular"]))
	return True


def OnBeat(t, period):
	"""
	How well times keep to a beat of this period, from 0 (they fall anywhere between two beats) to 1 (all at one point
	between them): the length of the mean of their phases. Of BEAT_FRAMES at a time (at most 1000 of those, over the
	recording), and the middle one of them, since a pause of the trigger need not last a whole number of periods, and
	clocks drift.
	"""
	t = np.asarray(t, float)
	n = len(t) // BEAT_FRAMES
	runs = t[:n * BEAT_FRAMES].reshape(n, BEAT_FRAMES)[::max(1, n // 1000)] if n else t.reshape(1, -1)
	return float(np.median(np.abs(np.exp(2j * np.pi * (runs / period)).mean(1))))


def Spells(t, period):
	"""
	Where a camera whose timestamps are steady did not keep to the trigger for a while: which of its steps are in a
	stretch of BEAT_FRAMES of which most are not a whole number of periods (one is at the end of a pause).
	"""
	ratio = np.diff(t) / period
	uneven = (np.abs(ratio - np.rint(ratio)) > UNEVEN) | (ratio < 0.5)
	many = np.convolve(uneven, np.ones(BEAT_FRAMES), "valid") > BEAT_FRAMES / 2 if len(uneven) >= BEAT_FRAMES else np.zeros(0)
	within = np.zeros(len(uneven) + 1, np.int64) # +1 where such a stretch begins, -1 after its end
	np.add.at(within, np.nonzero(many)[0], 1)
	np.add.at(within, np.nonzero(many)[0] + BEAT_FRAMES, -1)
	return uneven & (np.cumsum(within)[:-1] > 0)


def OffTrigger(cams, nominal):
	"""
	Takes the triggered cameras that did not keep to the trigger off its
	timeline (usable False, with a warning). One that ran slower takes a frame
	when it is done with the last, not at a pulse, and each would be put on a
	pulse further and further from its own. Its steps alone can't say so: at 36 of
	40 fps they are regular, of a period of its own. Three ways to tell, each
	against the other cameras:
	- its count of the pulses (Steps) over the time they took is not the trigger's
	  rate, 27 a second where the others count 40. Counted while it had frames: a
	  pause need not last a whole number of periods, and rounds the count.
	  Cameras on the trigger agree to about 0.01 % (their clocks), so OFF_TRIGGER
	  is much tighter than the 3 % they are watched by as they record
	  (livehealth.Slower), which counts a few seconds' frames;
	- its frames keep to no beat of the trigger's (OnBeat). At 40 of 60 fps, a
	  few us of unsteady timestamps round each step of 1.5 pulses to 1 or to 2 at
	  random, and the count comes out right. A camera on the trigger keeps to the
	  beat however unsteady its timestamps are;
	- it was so for a while only (Spells): the pulses it missed then are not
	  known, nor which pulse any later frame is of.
	The trigger's rate is one that most cameras keep to by both of the first two,
	at about frameRate if there is one near it, and best one at which a camera
	takes a frame at every pulse: two slow ones can agree on another, each counted
	as taking every second pulse of it. Without one, nothing says which camera is
	off.
	"""
	counted, each = [], {} # each: whether a camera takes a frame at each pulse, or most
	for c in cams:
		k, t = (c["q"], c["pulse_t"]) if c["ratcam"] else (c["k"], c["t"])
		if t[-1] > t[0]:
			# Its pulses a second while it had frames, over how long, and whether its timestamps are steady: by the beat of
			# its own usual step, or of the pulses in it (two, for a camera that takes every other one)
			steps = np.diff(t)
			step = float(np.median(steps))
			ran = steps <= 1.5 * step
			span = float(steps[ran].sum())
			pulses = max(1, int(np.rint(step / nominal)))
			if span > 0:
				counted.append((c, t, float(np.diff(k)[ran].sum()) / span, span, step > 0 and
					OnBeat(t, step / pulses) >= STEADY))
				each[id(c)] = pulses == 1

	def Keeps(t, rate, span, steady, trigger):
		# Whether a camera's times are of this trigger's pulses, by its own count of them (rate) and by the beat
		return abs(rate - trigger) * span <= max(2, OFF_TRIGGER[0 if steady else 1] * trigger * span) and \
			OnBeat(t, 1 / trigger) >= OFF_BEAT
	rates = [x[2] for x in counted if x[2] > 0]
	near = [rate for rate in rates if not livehealth.Slower(rate, 1 / nominal) and not livehealth.Slower(1 / nominal, rate)]
	kept = {trigger: [each[id(x[0])] for x in counted if Keeps(*x[1:], trigger)] for trigger in near or rates}
	votes = {trigger: (any(by), len(by)) for trigger, by in kept.items()}
	if not any(kept.values()):
		return # the trigger keeps no beat (random), or not this one (frameRate is wrong)
	trigger = max(votes, key=lambda rate: (votes[rate], -abs(rate - 1 / nominal) if near else rate))
	trigger = float(np.median([x[2] for x in counted if Keeps(*x[1:], trigger)]))
	spells = {id(c): Spells(t, 1 / trigger) for c, t, _, _, steady in counted if steady}
	if all(spell.any() for spell in spells.values()):
		spells = {} # every camera's: the trigger's own
	for c, t, *x in counted:
		step, spell = np.diff(t), spells.get(id(c), np.zeros(0, bool))
		if spell.sum() > len(step) / 2:
			spell = np.zeros(0, bool) # not for a while: a rate of its own
		elif not spell.any() and Keeps(t, *x, trigger):
			continue
		if c["ratcam"]:
			continue
		c["usable"] = False
		c["frames_per_s"] = 1 / float(np.median(step[spell] if spell.any() else step)) # (the trigger may have paused)
		c["warnings"].append("ran at {:.2f} frames/s{}, and the trigger at {:.2f}: its frames are not of the trigger's "
			"pulses{}, so it is not aligned (no aligned.csv)".format(c["frames_per_s"], " for {} of its {} frames".format(
			int(spell.sum()), len(t)) if spell.any() else "", trigger, " from frame {} on".format(
			int(c["frame"][np.argmax(spell)])) if spell.any() else ""))


def CountPulses(cam, nominal):
	# Each SYNC pulse's trigger, from 0, by the RatCam's clock
	p = cam["pulse_t"]
	if len(p) < 3:
		cam["warnings"].append("only {} SYNC pulses: is the trigger line wired to its SYNC input?".format(len(p)))
		return False
	cam["period"] = OwnPeriod(p, nominal)
	cam["q"], steps, irregular = Steps(p, cam["period"])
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


# ------------------------------------------------------------------ starts

def ClockMap(dev_s, host_ns):
	"""
	The computer's clock (ns) for a time on a camera's clock (s). Arrivals are
	only ever delayed (USB, queues, a busy process), so the fit goes through
	the earliest arrival in each window of WINDOW: the delay that is always
	there, without the ones that come and go. It is a line, for clock drift.
	A last window shorter than WINDOW joins the one before: a few arrivals
	need not include one that came without delay, and one 100 ms late, at the
	end of the line, tilts it by milliseconds at the start.
	"""
	d = np.asarray(dev_s, float)
	lag = np.asarray(host_ns, float) - d * 1e9
	edges = list(range(0, len(d), WINDOW))
	if len(edges) > 1 and len(d) - edges[-1] < WINDOW:
		edges.pop()
	low = [a + int(np.argmin(lag[a:b])) for a, b in zip(edges, edges[1:] + [len(d)])]
	if len(low) >= 2 and np.ptp(d[low]) > 0:
		slope, offset = np.polyfit(d[low], lag[low], 1)
	else:
		slope, offset = 0.0, float(np.min(lag))
	return lambda x: np.asarray(x, float) * (1e9 + slope) + offset


def Starts(cams, period, ready=None):
	"""
	Each camera's first trigger, as an offset from the earliest camera's. From
	when the camera's first frame (or a RatCam's first pulse) reached the
	computer.

	A RatCam's pulse arrives a moment after its trigger; a triggered camera's
	frame arrives after its exposure, readout and transfer, a good part of a
	period later. So against a RatCam, a camera's start is rounded down after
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
	"""
	ready = ready or set()
	for c in cams:
		c["start"], c["start_how"], c["unsure"] = 0, "assumed", False
		c["ready"] = c["name"] in ready
		if c["ratcam"] and "q" in c and len(c["pulse_host_ns"]) == len(c["pulse_t"]):
			c["anchor_ns"] = float(ClockMap(c["pulse_t"], c["pulse_host_ns"])(c["pulse_t"][0]))
		elif not c["ratcam"] and c.get("host_ns") is not None and len(c["host_ns"]):
			# host_ns can stop short of the frames (LoadCamera): those it has
			c["anchor_ns"] = float(ClockMap(c["t"][:len(c["host_ns"])], c["host_ns"])(c["t"][0]))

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
			triggered["lag_ms"] = round((after - apart) * period * 1e3, 2)
			c["unsure"] = after - apart > 1 - UNSURE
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

def Align(cams, ready=None, rule=None):
	nominal = NominalPeriod(cams)
	for c in cams:
		if c["ratcam"]:
			c["usable"] = CountPulses(c, nominal)
		else:
			c["usable"] = c["triggered"] and CountTriggers(c, nominal)
			if not c["triggered"]:
				c["warnings"].append("not triggered, and not a RatCam: nothing ties it to the trigger")
	OffTrigger([c for c in cams if c["usable"]], nominal)

	periods = [c["period"] for c in cams if c["usable"] and "period" in c]
	period = float(np.median(periods)) if periods else nominal
	ref = Starts([c for c in cams if c["usable"]], period, ready)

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
	return period, ref


def Pauses(cams):
	"""
	Where the trigger paused: [(first, last)] triggers (on the timeline, from
	1) that no triggered camera has a frame for, each camera's gaps
	overlapped. Needs two triggered cameras: one camera alone can't tell a
	pause from pulses it missed. Each camera's in_pauses: how many of its
	triggers without a frame were in them.
	"""
	cams = [c for c in cams if c["usable"] and not c["ratcam"]]
	for c in cams:
		c["in_pauses"] = 0
	if len(cams) < 2:
		return []
	common = [(a + c0["start"] + 1, b + c0["start"] + 1) for c0 in cams[:1] for a, b in c0["gaps"]]
	for c in cams[1:]:
		gaps = [(a + c["start"] + 1, b + c["start"] + 1) for a, b in c["gaps"]]
		common = [(max(a, x), min(b, y)) for a, b in common for x, y in gaps if max(a, x) <= min(b, y)]
	for c in cams:
		c["in_pauses"] = sum(b - a + 1 for a, b in common)
		c["missed"] = max(0, c["missed"] - c["in_pauses"])
	return common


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
	s = {"make": c["make"], "frames": int(len(c["frame"])), "warnings": c["warnings"]}
	if not c["usable"]:
		s["aligned"] = False
		if "frames_per_s" in c: # it did not keep to the trigger (OffTrigger)
			s["frames_per_s"] = round(c["frames_per_s"], 3)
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
			})
		if "lag_ms" in c:
			s["frame_lag_after_pulse_ms"] = c["lag_ms"]
	return s


def WriteAligned(c):
	path = os.path.join(c["folder"], "aligned.csv")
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


def Describe(c):
	if not c["usable"]:
		return "not aligned"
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
	elif c["start_how"] == "ready before the trigger":
		text += "; started at trigger 1 (grabbing before the trigger started)"
	else:
		text += "; started at trigger {}{}".format(c["start"] + 1, " (could be off by one)" if c["unsure"] else "")
	return text


def Run(folder, log=print):
	cams = LoadRecording(folder)
	ready, ready_from = ReadStart(folder)
	rule, rule_from = ReadFrameRule(folder)
	period, ref = Align(cams, ready, rule)
	pauses = Pauses(cams)
	summary = {
		"trigger_period_s": period,
		"trigger_rate_hz": 1.0 / period,
		"ready_before_trigger": sorted(ready) if ready is not None else None,
		"ready_before_trigger_from": ready_from,
		"starts_from": ref["name"] if ref else None,
		"trigger_pauses": [{"first_trigger": a, "triggers": b - a + 1, "seconds": round((b - a + 1) * period, 6),
			"at_s": round((a - 1) * period, 6)} for a, b in pauses],
		"cameras": {c["name"]: CameraSummary(c) for c in cams},
		}
	if rule is not None and rule.rule == syncmatch.EXACT:
		# Only for the exact rule: a recording by the floor rule (every one before it) reads as it always did
		summary["trigger_period_rule"] = dict(rule.Record(), rises=rule.Describe(), from_file=rule_from)
	for c in cams:
		path = os.path.join(c["folder"], "aligned.csv")
		if c["usable"]:
			WriteAligned(c)
		elif os.path.exists(path):
			# An earlier campy-align's, which put it on the timeline: what reads the camera's triggers goes by this file
			try:
				os.remove(path)
				c["warnings"].append("the aligned.csv an earlier campy-align wrote for it is removed")
			except OSError as e: # open in another program, on Windows
				c["warnings"].append("its aligned.csv is an earlier campy-align's and wrong: delete it ({})".format(e))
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
