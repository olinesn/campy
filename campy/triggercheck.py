"""
Which cameras kept to the trigger: what campy-align (campy/align.py) asks before it puts a camera's frames on the
trigger's pulses.

A camera that runs slower than its trigger takes its next frame when it is done with the last, not at a pulse. Its frames
come evenly, so nothing between two of them looks wrong, and counting them puts each on a pulse further from its own.

The test
--------
Each camera's own steps between frames say how many pulses went by (missed and dropped frames included). That count is
held against the pulses that did go by in the same time. A good camera's two counts stay together for as long as it
records; a slow camera's part, further and further. Two pulses apart (APART) is too far.

Time is the camera's own timestamps, put on the computer's clock by the earliest arrivals (Drift): a frame that reached
the computer late moves nothing. Over hours the clocks themselves differ (CLOCKS), so a camera is only refused for more
than they explain.

What the pulses are held to (Read), best first:

  count   the trigger's own count of its pulses: the operant box's board (box/campy-box.cameras.json and
          .events.jsonl), the Pico's log (pico/<date>/timestamps.txt), or a RatCam on the trigger line (ratcam_sync.csv).
          It needs no other camera, and tells when every camera was slow.
  rate    the rate the trigger was set to, when campy's Arduino, the box's board or the Pico made the pulses. It is as
          good as the board's clock: within 0.01 % for a crystal, up to 3 % off without one (docs/sync.md).
  none    an external trigger: frameRate is only what the config says. The cameras are held against each other.

What comes of it (Judge), each camera's "check":

  passed
  unconfirmed   its trigger numbers may be wrong, or nothing here can tell: aligned, with a warning. campy-labsync says
                "not verified" of it, never "meets".
  refused       its frames are not of the trigger's pulses: no aligned.csv.

  count   refused: 2 pulses or more apart, still so at the end, and more than the clocks explain; or slow for the whole
          recording. Every camera, if need be. Unconfirmed: apart, but not that surely.
  rate    refused: for the whole recording, 3 % and half a frame a second slower than the cameras that kept up (at least
          as many as the slow ones), or over 6 % slower than the rate set (the 3 %, and the 3 % a board can be off).
          Unconfirmed: over 0.1 % off the rate set, or 2 pulses apart from the other cameras; or its frames came at
          another rate for a while (every camera's at once, say).
  none    refused: slower than the cameras that kept up, as above. Unconfirmed: 2 pulses apart from the other cameras,
          every camera slower than frameRate, or at another rate for a while.

"The whole recording" is nine in ten of its 6 s stretches. A camera too fast for the trigger (its trigger mode didn't
take, and it free-runs) is treated as one too slow.
"""

import glob, os, re

import numpy as np

from campy import livehealth, newfiles, strictjson, syncmatch


COUNT, RATE, NONE = "count", "rate", "none" # what the pulses are held to
PASSED, UNCONFIRMED, REFUSED = "passed", "unconfirmed", "refused"

APART = 2.0         # this many pulses apart, a camera's count is not the trigger's
SLIP = 0.75         # still this far apart at the end: a pulse too many or too few (0.3 at most on real good cameras)
CAMERA_OFF = 3e-4   # a camera's clock is a crystal's: never this far off (0.003 % measured; Drift)
EYE_OFF = 0.05      # a RatCam's can be a board's without one
CLOCKS = 1e-4       # two clocks can differ by this share (0.003 % measured on six recordings)
SET_OFF = 1e-3      # further than this from the rate set, a crystal's clock doesn't explain it
BOARD_OFF = 0.03    # a trigger board without a crystal can be this far off the rate set (docs/sync.md)
SLOW, SLOW_FPS = livehealth.SLOW_SHARE, livehealth.SLOW_FPS # the live alert's rule (livehealth.Slower)
NEAR = 0.005        # cameras this near the rate set are asked first which rate is the trigger's (a resonator's 0.5 %)
STRETCH_S = 6.0     # the live alert's stretch
WHOLE = 0.9         # slow in this share of the stretches: slow for the whole recording
UNEVEN = 0.25       # a step this far from a whole number of periods is not a clean step
UNSTEADY = 0.12     # timestamps this far from even (in periods) miscount pulses: only the 3 % rule judges such a camera
WINDOW = 50         # arrivals per window when fitting a clock to the computer's (ClockMap)
DRIFT_S = 60.0      # Drift: the earliest arrival in each stretch this long
PAUSE = 20          # periods: a longer step is not counted by the middle step alone (OwnPeriod)
SPELL = 512         # frames: a rate of its own shows as APART pulses within this many (a trigger's own clock never does)
LEFT_OVER = 0.02    # a larger share of frames outside the trigger's bouts: not a few stray edges

BOX_RECORD = (newfiles.BOX_LOGS + ".cameras.json").replace(os.sep, "/")
BOX_EVENTS = (newfiles.BOX_LOGS + ".events.jsonl").replace(os.sep, "/")


# ------------------------------------------------------------------ the trigger's own record

class Record:
	"""
	What is known of the trigger's pulses, apart from the cameras.
	evidence: COUNT, RATE or NONE. by: who says so, in words. file: where (relative to the recording's folder, with "/").
	period_s: the pulses' period, by the count or as set; None without either.
	runs: a count's unbroken runs of pulses, [(pulses, its first pulse's time in s)], on the record's own clock.
	host: that clock is the computer's (hosttimes.npy's), not the board's.
	note: why a better record that is there isn't used.
	"""

	def __init__(self, evidence=NONE, by=None, file=None, period_s=None, runs=None, host=False, note=None):
		self.evidence, self.by, self.file, self.period_s = evidence, by, file, period_s
		self.runs, self.host, self.note = runs or [], host, note

	def Pulses(self):
		return sum(n for n, _ in self.runs) if self.runs else None

	def Numbers(self):
		"""Each run's first pulse on the timeline, from 0: it counts on through the pauses, in whole periods."""
		return [int(np.rint((s - self.runs[0][1]) / self.period_s)) for _, s in self.runs]

	def Json(self):
		out = {"evidence": self.evidence, "by": self.by, "from_file": self.file,
			"rate_hz": 1 / self.period_s if self.period_s else None, "pulses": self.Pulses()}
		if self.note:
			out["note"] = self.note
		return out


def _Json(folder, path):
	try:
		with open(os.path.join(folder, *path.split("/")), encoding="utf-8") as f:
			record = strictjson.load(f)
	except (OSError, ValueError):
		return None
	return record if isinstance(record, dict) else None


def BoxRecord(folder):
	"""The operant box's board (triggerController: box): its count, or the rate it was set to; None if it made no pulses."""
	record = _Json(folder, BOX_RECORD)
	if record is None:
		return None
	try:
		rule = syncmatch.FrameRule.Read(record, "period_us")
	except ValueError:
		rule = None # said by campy-align (ReadFrameRule)
	if rule is None:
		return None
	by, period = "the operant box's board", rule.MeanPeriodUs() / 1e6
	end = None
	try:
		with open(os.path.join(folder, *BOX_EVENTS.split("/")), encoding="utf-8") as f:
			for line in f:
				if '"cameras_end"' in line:
					try:
						end = strictjson.loads(line)
					except ValueError:
						pass # cut short
	except OSError:
		pass
	why = "campy-box didn't write how many pulses the board made (did it stop first?)"
	try:
		n, t0, t1 = int(end["frames"]), int(record["t0_host_ns"]), int(end["host_ns"])
		measured = (t1 - t0) / n / 1e9 if n > 1 else 0.0 # camend's time is the end of the last pulse's period
		if abs(measured / period - 1) <= BOARD_OFF:
			return Record(COUNT, by, BOX_EVENTS, measured, [(n, t0 / 1e9 + measured / 2)], host=True)
		why = "the board's count ({} pulses) doesn't fit the time it took".format(n)
	except (TypeError, KeyError, ValueError):
		pass
	return Record(RATE, by, BOX_RECORD, period, note=why)


# The Pico's log (chronicrecord/chronic_control.py, Session.OnReport and Start)
PICO_NEW = "=== NEW SESSION"
PICO_ON = re.compile(r"\(Camera\): ON \(([\d.]+) Hz,")
PICO_OFF = re.compile(r"\(Camera\): OFF after exactly (\d+) pulses .*?from t=(-?[\d.]+) s, bout (\d+)\]")
PICO_DONE = re.compile(r"Board finished the session .*?\bpulses=(\d+)")


def PicoRecord(folder, frame_rate=None):
	"""The Pico's log: each bout's pulses, or only its rate when the log isn't whole; None without a log."""
	logs = sorted(glob.glob(os.path.join(glob.escape(folder), "pico", "*", "timestamps.txt")))
	found = None
	for path in logs:
		try:
			with open(path, encoding="utf-8", errors="replace") as f:
				text = f.read()
		except OSError:
			continue
		text = text[max(0, text.rfind(PICO_NEW)):] # a log can hold an earlier session, of the same day
		hz, off, done = PICO_ON.search(text), PICO_OFF.findall(text), PICO_DONE.search(text)
		if hz and float(hz.group(1)) > 0:
			found = (os.path.relpath(path, folder).replace(os.sep, "/"), 1 / float(hz.group(1)), off, done)
	if found is None:
		rig = (_Json(folder, newfiles.SESSION_FILE) or {}).get("trigger")
		if isinstance(rig, dict) and str(rig.get("controller")).lower() == "pico" and frame_rate:
			return Record(RATE, "the Pico", "session.json", 1 / float(frame_rate), note="its log isn't in the recording")
		return None
	file, period, off, done = found
	runs = [(int(n), float(start)) for n, start, _ in off if int(n)]
	bouts = [int(b) for n, _, b in off if int(n)]
	whole = done is not None and sum(n for n, _ in runs) == int(done.group(1)) and bouts == sorted(set(bouts))
	if whole and runs:
		return Record(COUNT, "the Pico", file, period, runs)
	return Record(RATE, "the Pico", file, period, note="its log isn't whole, so its count can't be used")


def SetRecord(folder, frame_rate=None):
	"""The rate campy's Arduino was set to; None when campy started no trigger."""
	started = (_Json(folder, newfiles.TRIGGER_FILE) or {}).get("triggerStarted")
	if not started:
		return None
	sync = _Json(folder, newfiles.SYNC_FILE)
	if sync is not None:
		try:
			rule = syncmatch.FrameRule.Read(sync)
			if rule is not None:
				return Record(RATE, "campy's trigger board", newfiles.SYNC_FILE, rule.MeanPeriodUs() / 1e6)
		except ValueError:
			pass
	us = syncmatch.TriggerPeriodUs(frame_rate) if frame_rate else None
	return Record(RATE, "campy's trigger board", newfiles.TRIGGER_FILE, us / 1e6) if us else None


def Read(folder, frame_rate=None):
	"""The trigger's own record in a recording's folder. A RatCam's pulses are the cameras' files (Judge takes them)."""
	return BoxRecord(folder) or PicoRecord(folder, frame_rate) or SetRecord(folder, frame_rate) or Record()


# ------------------------------------------------------------------ clocks and periods

def ClockMap(dev_s, host_ns):
	"""
	The computer's clock (ns) for a time on a camera's clock (s). Arrivals are
	only ever delayed (USB, queues, a busy process), so the fit goes through
	the earliest arrival in each window of WINDOW: the delay that is always
	there, without the ones that come and go. It is a line, for clock drift.
	A last window shorter than WINDOW joins the one before: a few arrivals
	need not include one that came without delay, and one 100 ms late, at the
	end of the line, tilts it by milliseconds at the start. A camera held up
	for seconds makes whole windows late, and a least-squares line would lean
	towards them (3 s in a minute put a camera's start 3 triggers off): the
	line goes by the middle slope of windows half the recording apart.
	"""
	d = np.asarray(dev_s, float)
	lag = np.asarray(host_ns, float) - d * 1e9
	edges = list(range(0, len(d), WINDOW))
	if len(edges) > 1 and len(d) - edges[-1] < WINDOW:
		edges.pop()
	low = [a + int(np.argmin(lag[a:b])) for a, b in zip(edges, edges[1:] + [len(d)])]
	if len(low) >= 8 and np.ptp(d[low]) > 0:
		x, y, half = d[low], lag[low], len(low) // 2
		slope = float(np.median((y[half:] - y[:-half]) / (x[half:] - x[:-half])))
		offset = float(np.median(y - slope * x))
	elif len(low) >= 2 and np.ptp(d[low]) > 0:
		slope, offset = np.polyfit(d[low], lag[low], 1)
	else:
		slope, offset = 0.0, float(np.min(lag))
	return lambda x: np.asarray(x, float) * (1e9 + slope) + offset


def Drift(t, host_ns, most=CAMERA_OFF):
	"""
	A camera's times (s, its own clock) on the computer's clock (s): along ClockMap's line, and with the earliest arrival
	of each minute, for clocks whose rates wander over hours. host_ns can stop short of the times. most: no clock of its
	kind is further off than this share; in a short recording, one hold-up of a second would say more.
	"""
	t = np.asarray(t, float)
	n = min(len(t), len(host_ns))
	line = ClockMap(t[:n], host_ns[:n])
	rate = float(line(1.0) - line(0.0))
	if abs(rate / 1e9 - 1) > most:
		rate, first = 1e9 * (1 + np.sign(rate - 1e9) * most), float(line(t[0]))
		line = lambda x: first + (np.asarray(x, float) - t[0]) * rate
	late = np.asarray(host_ns[:n], float) - line(t[:n])
	minute = ((t[:n] - t[0]) // DRIFT_S).astype(np.int64)
	if minute[-1] > 0 and t[n - 1] - t[0] - minute[-1] * DRIFT_S < DRIFT_S / 2:
		minute[minute == minute[-1]] = minute[-1] - 1 # a short last one joins the one before
	starts = np.flatnonzero(np.concatenate([[True], np.diff(minute) != 0]))
	least = np.minimum.reduceat(late, starts)
	at = np.array([a + int(np.argmin(late[a:b])) for a, b in zip(starts, list(starts[1:]) + [n])])
	return (line(t) + np.interp(t, t[at], least)) / 1e9


def OwnPeriod(t, nominal):
	"""
	(the pulses' period on one camera's clock, how many of them its usual step is). A camera that takes every other pulse
	has a usual step of two. One whose usual step is near no whole number of periods runs at a rate of its own, and its
	step is its period. By a straight line through each unbroken stretch: the middle step alone is rounded to the
	timestamps' microseconds, and a millionth too long, times the periods of a long pause, is a whole one too many.
	"""
	steps = np.diff(np.asarray(t, float))
	usual = float(np.median(steps)) if len(steps) else 0.0
	if usual <= 0:
		return nominal, 1
	ratio = usual / nominal
	pulses = int(np.rint(ratio))
	if pulses < 1 or abs(ratio - pulses) > UNEVEN:
		pulses = 1
	if Unsteadiness(t, usual / pulses) > UNSTEADY:
		# Steps that don't say how many pulses they are: the middle one of 64 steps' times
		n = max(1, len(steps) // 64)
		size = min(64, len(steps))
		return float(np.median(steps[:n * size].reshape(n, size).mean(1))) / pulses, pulses
	ratio = steps * pulses / usual
	count = np.rint(ratio)
	broken = (np.abs(ratio - count) > UNEVEN) | (count > PAUSE) # a missed pulse breaks nothing: its step is two, for sure
	stretch = np.concatenate([[0], np.cumsum(broken)])
	size = np.bincount(stretch)
	k = np.concatenate([[0], np.cumsum(count)])
	x = k - (np.bincount(stretch, k) / size)[stretch]
	y = t - (np.bincount(stretch, t) / size)[stretch]
	spread = float(x @ x)
	return float(x @ y) / spread if spread > 0 else usual / pulses, pulses


def Unsteadiness(t, period):
	"""
	How far from even a camera's timestamps are, in periods: how much each step differs from the one before, but for
	whole periods (missed pulses). About how far off the timestamps are, at whatever rate the camera ran.
	"""
	change = np.diff(np.asarray(t, float), 2) / period
	return float(np.median(np.abs(change - np.rint(change)))) if len(change) else 0.0


# ------------------------------------------------------------------ counts, side by side

class Series:
	"""
	One count of the pulses as time goes on: at times (s), the count k. own: the same times on the camera's own clock,
	which no arrival can shift. steady: its timestamps can be counted by.
	"""

	def __init__(self, at, k, period, steady=True, own=None):
		self.at, self.k, self.period, self.steady = np.asarray(at, float), np.asarray(k, float), period, steady
		self.own = self.at if own is None else own


def SeriesOf(cam, shared):
	"""A camera's count (a RatCam's, its pulses'), on the computer's clock if shared, else on its own from its first."""
	t, k = (cam["pulse_t"], cam["q"]) if cam["ratcam"] else (cam["t"], cam["k"])
	host = cam["pulse_host_ns"] if cam["ratcam"] else cam.get("host_ns")
	at = Drift(t, host, EYE_OFF if cam["ratcam"] else CAMERA_OFF) if shared else np.asarray(t, float) - t[0]
	period = cam["period"]
	if cam["ratcam"] and shared: # on the computer's clock, as the cameras' nearly are
		period *= (at[-1] - at[0]) / (t[-1] - t[0])
	return Series(at, k, period, cam["steady"], np.asarray(t, float))


def Apart(a, b):
	"""
	(times, how many pulses more b counted than a by then), from where both had begun to where one ended, a second at a
	time; (None, None) when they hardly recorded at the same time.
	"""
	first, last = max(a.at[0], b.at[0]), min(a.at[-1], b.at[-1])
	if last - first < 10 * b.period:
		return None, None
	x = np.linspace(first, last, max(12, int(last - first) + 1))
	d = np.interp(x, b.at, b.k) - np.interp(x, a.at, a.k)
	return x, d - d[0]


def Spell(cam):
	"""
	Where a camera's frames came at another rate than the rest of its own for a while: (its first frame, how many pulses its
	time and its count came apart), or None. One uneven step among even ones is a pause or a late frame, not a rate.
	"""
	x = np.diff(np.asarray(cam["t"], float)) / cam["period"]
	off = x - np.rint(x)
	uneven = np.abs(off) > UNEVEN
	alone = uneven & (np.convolve(uneven, np.ones(9))[4:4 + len(x)] <= 3)
	total = np.concatenate([[0], np.cumsum(np.where(alone, 0, off))])
	lag = min(SPELL, len(x))
	apart = np.abs(total[lag:] - total[:-lag]) if lag else np.zeros(1)
	if apart.max() < APART:
		return None
	at = int(np.argmax(apart >= APART))
	inside = np.abs(total[at:at + lag + 1] - total[at]) # from where the two begin to part
	return int(cam["frame"][at + int(np.argmax(inside >= 1))]), float(apart.max())


def FarStretches(s, period, limit):
	"""The share of a camera's 6 s stretches in which its count ran more than limit slower or faster than period's."""
	t = s.own
	n = max(1, int((t[-1] - t[0]) // STRETCH_S))
	edges = np.linspace(t[0], t[-1], n + 1)
	seconds = np.diff(edges)
	if not seconds.min() > 0:
		return 0.0
	far = _Far(np.diff(np.interp(edges, t, s.k)) / seconds, 1 / period, limit)
	if not s.steady:
		# Its steps miscount: its frames themselves have to be too few (or many) as well
		far &= _Far(np.diff(np.searchsorted(t, edges)) / seconds, 1 / period, limit)
	return float(far.mean())


def _Far(rate, than, limit):
	# livehealth.Slower, either way round, with a limit of its own
	slow = (rate < (1 - limit) * than) & (than - rate > SLOW_FPS)
	return slow | ((than < (1 - limit) * rate) & (rate - than > SLOW_FPS))


# ------------------------------------------------------------------ the verdicts

def _Say(cam, check, why, first=None):
	# The worst verdict stays, with its first reason
	order = (PASSED, UNCONFIRMED, REFUSED)
	if order.index(check) > order.index(cam["check"]):
		cam["check"], cam["check_why"], cam["check_from"] = check, why, first


def FramesPerSecond(cam):
	return 1 / float(np.median(np.diff(cam["t"])))


def _Rates(cam, period, by):
	return "ran at {:.2f} frames/s, and the trigger at {:.2f} ({})".format(FramesPerSecond(cam), 1 / period, by)


def Judge(cams, nominal, record=None):
	"""
	Each camera's check, check_why and check_from (the frame from which its trigger numbers are wrong, if that is known),
	for the cameras that have a count (align.CountTriggers, CountPulses). Returns (the record used, the trigger's
	period). A Pico's bouts also set each camera's count after a pause (k), as nothing between two bouts does.
	"""
	record = record or Record()
	triggered = [c for c in cams if not c["ratcam"]]
	for c in cams:
		c.update(check=PASSED, check_why=None, check_from=None)
	if not triggered:
		return record, None
	eyes = [c for c in cams if c["ratcam"] and len(c["pulse_host_ns"]) == len(c["q"]) > 2]
	shared = all(c.get("host_ns") is not None and len(c["host_ns"]) for c in triggered) # on the computer's clock
	eye = max(eyes, key=lambda c: len(c["q"])) if eyes and shared and record.evidence != COUNT else None
	if eye is not None:
		seen = SeriesOf(eye, True)
		record = Record(COUNT, "the SYNC pulses of {}".format(eye["name"]), "{}/ratcam_sync.csv".format(os.path.basename(
			eye["folder"])), seen.period, [(len(eye["q"]), float(seen.at[0]))], note=record.note)
	if record.evidence == COUNT and record.host and not shared:
		record = Record(RATE, record.by, record.file, record.period_s, note="a camera has no arrival times (hosttimes.npy), "
			"so the board's count can't be put beside its frames")
	if record.evidence == COUNT and eye is None and not record.host and not AgainstBouts(triggered, record, shared):
		for c in triggered:
			_Say(c, UNCONFIRMED, "no camera's frames fit the bouts in the log of {} ({}), so nothing says whether it kept to the "
				"trigger".format(record.by, record.file))
		record = Record(RATE, record.by, record.file, record.period_s, note="its count doesn't fit the cameras' frames")
	series = {id(c): SeriesOf(c, shared) for c in triggered}
	if record.evidence != COUNT:
		return record, AgainstEachOther(triggered, series, nominal, record, shared)
	if eye is not None:
		ref = seen
	elif record.host:
		(n, first), = record.runs
		ref = Series([first, first + (n - 1) * record.period_s], [0, n - 1], record.period_s)
	else:
		ref = None # in bouts, above
	for c in triggered:
		s = series[id(c)]
		if ref is not None:
			AgainstCount(c, s, ref, record)
		if FarStretches(s, record.period_s, SLOW) >= WHOLE:
			_Say(c, REFUSED, _Rates(c, record.period_s, record.by), int(c["frame"][0]))
	return record, record.period_s


def AgainstCount(cam, s, ref, record):
	"""One camera against a count that goes on through the recording, on the computer's clock: the box's, or a RatCam's."""
	x, d = Apart(s, ref)
	if x is None:
		_Say(cam, UNCONFIRMED, "it has hardly a frame from while {} counted the trigger's pulses, so nothing says whether it "
			"kept to them".format(record.by))
		return
	if record.host:
		_Outside(cam, int(np.sum((s.at < ref.at[0] - 1) | (s.at > ref.at[-1] + 1))), record)
	# As many pulses counted as were made: the camera was there from the first to the last, and missed none unsaid
	if record.host and int(s.k[-1] - s.k[0]) == int(ref.k[-1] - ref.k[0]):
		cam["first_pulse"] = 0
	else:
		_Counted(cam, s, x, d, record, 0)


def _Outside(cam, frames, record):
	if frames > max(10, LEFT_OVER * len(cam["t"])):
		_Say(cam, REFUSED, "has {} frames from while {} made no pulses, so its frames are not of the trigger's pulses".format(
			frames, record.by), int(cam["frame"][0]))


def _Counted(cam, s, x, d, record, row):
	# d: how many pulses more the record has than the camera counted, at times x; s starts at the camera's frame in row
	end, most = float(np.median(d[-3:])), float(np.abs(d).max())
	if abs(end) < SLIP and most < APART:
		return
	at = int(np.searchsorted(s.at, x[int(np.argmax(np.abs(d) >= min(most, SLIP)))]))
	first = int(cam["frame"][min(row + at, len(cam["frame"]) - 1)])
	what = "its own count of the pulses and that of {} come {:.0f} apart".format(record.by, max(abs(end), most))
	counted = s.k[-1] - s.k[0]
	by_itself = (s.own[-1] - s.own[0]) / record.period_s - counted # by its own clock alone, arrivals aside
	if min(abs(end), abs(by_itself)) >= APART + CLOCKS * counted and s.steady:
		_Say(cam, REFUSED, "{}: {}".format(_Rates(cam, record.period_s, record.by), what), first)
	else:
		_Say(cam, UNCONFIRMED, what, first)


def AgainstBouts(cams, record, shared):
	"""
	Each camera against a count in bouts, on the board's own clock (the Pico's log): inside each bout, its count against
	its time. Nothing ties the two clocks together, so the first frame of any camera is taken for a bout's first pulse,
	the first bout's unless the frames fit a later one better; then each bout is found from the one before. Sets each
	camera's count at each bout's start to the bout's own place on the timeline. False: no camera's frames fit the bouts.
	"""
	times = [Drift(c["t"], c["host_ns"]) if shared else np.asarray(c["t"], float) - c["t"][0] for c in cams]
	begin = min(float(t[0]) for t in times)
	best = None
	for skip in range(min(len(record.runs), 5)):
		found = [_Bouts(t, 0, begin - record.runs[skip][1], record) for t in times]
		inside = sum(b - a for bouts in found for a, b, _ in bouts) / sum(len(t) for t in times)
		same = sum(b - a == n for bouts in found for (a, b, _), (n, _) in zip(bouts, record.runs))
		if best is None or (round(inside, 2), same) > best[0]:
			best = ((round(inside, 2), same), found)
	left_out = [len(t) - sum(b - a for a, b, _ in bouts) for bouts, t in zip(best[1], times)]
	if all(out > max(10, LEFT_OVER * len(t)) for out, t in zip(left_out, times)):
		return False
	numbers = record.Numbers()
	# A bout with a frame for every pulse says where the clocks meet: from the first such one, the bouts before it and
	# after it are found again. Until then, a camera that missed a bout's first pulse looks like one that missed its last
	full = [next(((i, float(t[a]) - record.runs[i][1]) for i, (a, b, _) in enumerate(bouts) if b - a == record.runs[i][0]),
		None) for bouts, t in zip(best[1], times)]
	any_full = min((f for f in full if f is not None), default=None) if shared else None
	found = []
	for bouts, t, meet in zip(best[1], times, full):
		meet = meet or any_full
		found.append(bouts if meet is None else _Bouts(t, *meet, record))
	if any_full is None: # else what is known of one bout's end can say it: no frame can be from outside its bout
		_Within([(bouts, t) for bouts, t in zip(found, times)] if shared else [], record)
		for bouts, t, meet in zip(found, times, full):
			if not shared and meet is None:
				_Within([(bouts, t)], record)
	for c, bouts, out, meet in zip(cams, found, left_out, full):
		_Outside(c, out, record)
		k, t = np.asarray(c["k"]), np.asarray(c["t"], float)
		moved = np.zeros(len(k), k.dtype)
		for (a, b, late), (n, _), number in zip(bouts, record.runs, numbers):
			if b <= a:
				continue
			mine = Series(t[a:b], k[a:b], c["period"], c["steady"])
			if b - a > 2 and int(k[b - 1] - k[a]) + 1 != n: # else every pulse is counted
				x = np.linspace(t[a], t[b - 1], max(12, int(t[b - 1] - t[a]) + 1))
				_Counted(c, mine, x, (x - t[a]) / record.period_s - np.interp(x, mine.at, mine.k - mine.k[0]), record, a)
			moved[a:] = number + late - int(k[a])
			if a == 0 and (meet or any_full):
				c["first_pulse"] = number + late
		c["k"] = k + moved - (k[0] + moved[0])
	return True


def _Within(found, record):
	# Moves every bout of these cameras (one clock's) by as few whole pulses as put each frame inside its bout
	least, most = -10 ** 9, 10 ** 9
	for bouts, t in found:
		for (a, b, late), (n, _) in zip(bouts, record.runs):
			if b > a:
				least = max(least, -late)
				most = min(most, n - 1 - late - int(np.rint((t[b - 1] - t[a]) / record.period_s)))
	move = min(max(0, least), most) if least <= most else 0
	for bouts, _ in found if move else ():
		bouts[:] = [(a, b, late + move) if b > a else (a, b, late) for a, b, late in bouts]


def _Bouts(at, first, offset, record):
	# Each bout's frames in at, [(first, end, pulses of the bout before its first frame)]. offset: at's clock less the
	# record's, at the bout numbered first; followed from there to the last bout and to the first, as the two clocks drift
	period, runs = record.period_s, record.runs
	ends = [start + (n - 1) * period for n, start in runs]
	bouts = [(0, 0, 0)] * len(runs)
	for order in (range(first, len(runs)), range(first - 1, -1, -1)):
		here = offset
		for i in order:
			n, start = runs[i]
			before = start - ends[i - 1] if i else 4.0
			after = runs[i + 1][1] - ends[i] if i + 1 < len(ends) else 4.0
			a = int(np.searchsorted(at, start + here - min(2.0, before / 2)))
			b = max(a, int(np.searchsorted(at, ends[i] + here + min(2.0, after / 2))))
			late = 0
			if b - a == n: # every pulse has a frame: the two clocks meet at its first
				here = float(at[a]) - start
			elif b > a:
				late = int(np.rint((at[a] - here - start) / period))
				here = float(at[a]) - start - late * period
			bouts[i] = (a, b, late)
	return bouts


def AgainstEachOther(cams, series, nominal, record, shared):
	"""Cameras without a count to go by: against the rate set, if there is one, and against each other. The period."""
	set_s = record.period_s
	of = lambda c: series[id(c)]
	if set_s:
		for c in cams:
			if FarStretches(of(c), set_s, SLOW + BOARD_OFF) >= WHOLE:
				_Say(c, REFUSED, _Rates(c, set_s, "as {} was set".format(record.by)), int(c["frame"][0]))
	left = [c for c in cams if c["check"] != REFUSED]
	if not left:
		return set_s
	near = lambda c, limit: abs(of(c).period / (set_s or nominal) - 1) <= limit
	pool = [c for c in left if c["usual"] == 1] or left # a slow camera's step can look like every other pulse of a trigger
	pool = [c for c in pool if near(c, NEAR)] or [c for c in pool if near(c, SLOW)] or pool
	apart = {}
	for i, a in enumerate(left):
		for b in left[i + 1:]:
			x, d = Apart(of(a), of(b))
			apart[id(a), id(b)] = apart[id(b), id(a)] = None if x is None else (x, np.abs(d))
	clocks = lambda c: 0 if shared else CLOCKS * float(of(c).k[-1] - of(c).k[0])

	def parted(a, b):
		if a is b or apart[id(a), id(b)] is None:
			return False
		d, more = apart[id(a), id(b)][1], max(clocks(a), clocks(b))
		return float(np.median(d[-3:])) >= SLIP + more or float(d.max()) >= APART + more
	lead = max(pool, key=lambda r: (sum(not parted(r, c) for c in left), -round(abs(of(r).period / (set_s or nominal) - 1), 6),
		len(r["t"])))
	period = of(lead).period
	slow = [c for c in left if c is not lead and FarStretches(of(c), period, SLOW) >= WHOLE]
	if len(slow) <= len(left) - len(slow):
		for c in slow:
			_Say(c, REFUSED, _Rates(c, period, "by the cameras that kept up"), int(c["frame"][0]))
		left = [c for c in left if c not in slow]
	other = [c for c in left if parted(lead, c)]
	doubt = other if len(other) < len(left) - len(other) else left if other else []
	for c in doubt:
		x, d = apart[id(lead), id(c if c in other else other[0])]
		_Say(c, UNCONFIRMED, "the cameras' counts of the pulses come {:.0f} apart, and {}".format(float(d.max()),
			"this one's is not the others'" if doubt is other else "nothing says which are right"),
			int(c["frame"][min(int(np.searchsorted(of(c).at, x[int(np.argmax(d >= min(d.max(), SLIP)))])), len(c["frame"]) - 1)]))
	for c in left:
		spell = Spell(c) if c["steady"] else None
		if spell is not None:
			_Say(c, UNCONFIRMED, "its frames came at another rate for a while, and its time and its count of the pulses {:.0f} "
				"apart: the trigger changed its rate, or the camera did, and nothing here says which".format(spell[1]), spell[0])
	steady = [c for c in left if c["steady"]] or left
	if set_s:
		for c in steady:
			off = of(c).period / set_s - 1
			if abs(off) > SET_OFF:
				_Say(c, UNCONFIRMED, "it took a pulse to be {:.2f} % {} than {} was set to: the board's clock (one without a "
					"crystal can be 3 % off), or the camera, and nothing here says which".format(abs(off) * 100, "longer" if off > 0
					else "shorter", record.by))
	if all(livehealth.Slower(FramesPerSecond(c), 1 / (set_s or nominal)) for c in left):
		for c in left:
			_Say(c, UNCONFIRMED, "{} ran at {:.2f} frames/s, slower than the {:.2f} set: the trigger did, or the camera, and "
				"nothing here says which".format("it" if len(cams) == 1 else "every camera", FramesPerSecond(c), 1 / (set_s or nominal)))
	return period
