"""
Which cameras kept to the trigger: what campy-align (campy/align.py) asks before it puts a camera's frames on the
trigger's pulses.

A camera that runs slower than its trigger takes its next frame when it is done with the last, not at a pulse. Its frames
come evenly, so nothing between two of them looks wrong, and counting them puts each on a pulse further from its own.

The test
--------
Each camera's own steps between frames say how many pulses went by (missed and dropped frames included). That count is
held against the pulses that did go by in the same time. A good camera's two counts stay together for as long as it
records; a slow camera's part, further and further. Two pulses apart (APART) is too far, and one (SLIP) is a doubt.

Time is the camera's own timestamps, put on the computer's clock by the earliest arrivals (Drift): a frame that reached
the computer late moves nothing. Over hours the clocks themselves differ (CLOCKS), so a camera is only refused for more
than they explain. The Pico's log has the board's time only: a bout that some camera has every pulse of compares that
clock with the computer's (BoutClock), and places the other cameras' frames in every bout.

What the pulses are held to (Read), best first:

  count   the trigger's own count of its pulses: the operant box's board (box/campy-box.cameras.json and .events.jsonl,
          its clock by .board.txt), the Pico's log (pico/<date>/timestamps.txt), or a RatCam on the trigger line (ratcam_sync.csv).
          It needs no other camera, and tells when every camera was slow. What a RatCam didn't see (it stopped before the
          cameras, or began after them) is left to the cameras to say of each other.
  rate    the rate the trigger was set to, when campy's Arduino, the box's board or the Pico made the pulses. It is as
          good as the board's clock: within 0.01 % for a crystal, up to 3 % off without one (docs/sync.md).
  none    an external trigger: frameRate is only what the config says. The cameras are held against each other.

What comes of it (Judge), each camera's "check":

  passed
  unconfirmed   its trigger numbers may be wrong, or nothing here can tell: aligned, with a warning. campy-labsync says
                "not verified" of it, never "meets".
  refused       its frames are not of the trigger's pulses: no aligned.csv.

  count   refused: 2 pulses or more apart, still so at the end, and more than the clocks explain; or slow for the whole
          recording; or with frames that keep coming while the trigger made no pulses. Every camera, if need be.
          Unconfirmed: a pulse apart at the end, or more for a while; or a first frame that isn't where it was placed.
  rate    refused: for the whole recording, 3 % and half a frame a second slower than the cameras that kept up (at least
          as many as the slow ones), or over 6 % slower than the rate set (the 3 %, and the 3 % a board can be off).
          Unconfirmed: over 0.1 % off the rate set, or a pulse apart from another camera; or its frames came at another
          rate for a while (every camera's at once, say).
  none    refused: slower than the cameras that kept up, as above. Unconfirmed: a pulse apart from another camera, every
          camera slower than frameRate, or at another rate for a while.

"The whole recording" is nine in ten of its 6 s stretches. A camera too fast for the trigger (its trigger mode didn't
take, and it free-runs) is treated as one too slow. Without a count, two cameras apart from each other are both
unconfirmed, unless more of the others agree with one of them. Timestamps too unsteady to count by (UNSTEADY; 0.3 % of a
period at most on real cameras) refuse a camera only when it is 10 % slower.

Not seen: every camera slow by less than 0.1 % with only a rate; every camera (or the only one) slow by less than 3 % with
no record; and, with a Pico, a camera slow by less than 0.01 % in a session of which no camera has one whole bout.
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
BRIEF = 1.5         # this far apart for a while and back again: a doubt (a frame late on its own is not one)
UNEVEN = 0.25       # a step this far from a whole number of periods is not a clean step
UNSTEADY = 0.12     # timestamps this far from even (in periods) can miscount pulses
UNSTEADY_SLOW = 0.1 # so a camera with such timestamps is refused only when it is this much slower, never for its count
UNSURE = 0.3        # periods: a start this far from a whole number of pulses could be off by one (as align.UNSURE)
ALIKE = 0.75        # periods: the frames that two cameras take of one pulse arrive this near to each other (_Borne)
WINDOW = 50         # arrivals per window when fitting a clock to the computer's (ClockMap)
APART_S = 300.0     # AgainstBouts: two frames this long apart tell two clocks' rates to under a millionth
BLOCK_S = 0.5       # OnTime: two such blocks of frames have to say the same of how late the frames near one came
BLOCK = 4           # frames: longer blocks at a few frames a second
REACHES_S = 5.0, 20.0, 60.0, 600.0 # looked for this far from it: longer than the computer is held up, and then further
ARRIVALS_S = 2e-3   # how well the earliest arrivals place a stretch of frames (0.2 ms on a quiet computer)
DRIFT_S = 60.0      # Drift: the earliest arrival in each stretch this long
EARLY = 0.05        # periods: a frame can seem to come this much before its pulse, by the two clocks' noise
HOST_ERROR_S = 0.1  # campy-box's own times on the computer's clock, on a busy one
WANDER = 2e-6       # a clock's rate can change by this share
LONG_PAUSE_S = 2.5 * 3600 # a camera's clock can wander by a millionth or two: half a pulse of 60 a second in so long
PAUSE = 20          # periods: a longer step is not counted by the middle step alone (OwnPeriod)
SPELL = 512         # frames: a rate of its own shows as APART pulses within this many (a trigger's own clock never does)
LEFT_OVER = 0.02    # a larger share of frames from while the trigger made no pulses: not a few stray edges
RUNNING = 10        # nor are this many of them in a second: the camera free-runs

BOX_RECORD = (newfiles.BOX_LOGS + ".cameras.json").replace(os.sep, "/")
BOX_LOG = (newfiles.BOX_LOGS + ".board.txt").replace(os.sep, "/")
BOX_EVENTS = (newfiles.BOX_LOGS + ".events.jsonl").replace(os.sep, "/")


# ------------------------------------------------------------------ the trigger's own record

class Record:
	"""
	What is known of the trigger's pulses, apart from the cameras.
	evidence: COUNT, RATE or NONE. by: who says so, in words. file: where (relative to the recording's folder, with "/").
	period_s: the pulses' period, by the count or as set; None without either.
	runs: a count's unbroken runs of pulses, [(pulses, its first pulse's time in s)], on the record's own clock.
	host: that clock is the computer's (hosttimes.npy's), not the board's. slack: by how many pulses the two can be apart
	for how well the board's clock is known on the computer's.
	note: why a better record that is there isn't used.
	"""

	def __init__(self, evidence=NONE, by=None, file=None, period_s=None, runs=None, host=False, note=None):
		self.evidence, self.by, self.file, self.period_s = evidence, by, file, period_s
		self.runs, self.host, self.note = runs or [], host, note
		self.eye = None # the RatCam whose pulses it is
		self.slack = 0.0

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


def CamerasEnd(folder, unread=None):
	"""
	campy-box's record of the camera pulses' end ({frames, board_us, host_ns, ...}), or None without one. unread: a list for the
	error, when the log is there and can't be read: that isn't a log without an end.
	"""
	end = None
	try:
		with open(os.path.join(folder, *BOX_EVENTS.split("/")), encoding="utf-8", errors="replace") as f:
			for line in f: # its last line can be cut short, or be what a power cut left there
				if '"cameras_end"' in line:
					try:
						end = strictjson.loads(line)
					except ValueError:
						pass # cut short
	except FileNotFoundError:
		pass
	except OSError as e:
		if unread is not None:
			unread.append(e)
	return end


def BoxRecord(folder):
	"""The operant box's board (triggerController: box): its count, or the rate it was set to; None if it made no pulses."""
	record = _Json(folder, BOX_RECORD)
	if record is None:
		return None
	try:
		rule = syncmatch.FrameRule.Read(record, "period_us")
	except (ValueError, TypeError, OverflowError):
		rule = None # said by campy-align (ReadFrameRule)
	if rule is None:
		return None
	by, period, end = "the operant box's board", rule.MeanPeriodUs() / 1e6, CamerasEnd(folder)
	why = "campy-box didn't write how many pulses the board made (did it stop first?)"
	try:
		n, b0, b1 = int(end["frames"]), int(record["t0_board_us"]), int(end["board_us"])
		t0, t1 = int(record["t0_host_ns"]) / 1e9, int(end["host_ns"]) / 1e9
		t0, t1, error = BoardTimes(folder, (b0, b1)) or (t0, t1, HOST_ERROR_S)
		measured = (t1 - t0) / n if n > 1 else 0.0 # camend's time is the end of the last pulse's period
		if abs(measured / period - 1) <= BOARD_OFF + 2 * error / (n * period):
			out = Record(COUNT, by, BOX_EVENTS, measured, [(n, t0 + measured / 2)], host=True)
			out.slack = 2 * error / period
			return out
		why = "the board's count ({} pulses) doesn't fit the time it took".format(n)
	except (TypeError, KeyError, ValueError, OverflowError):
		pass
	return Record(RATE, by, BOX_RECORD, period, note=why)


def BoardTimes(folder, board_us):
	"""
	Two of the box's board's times on the computer's clock (s), and how far off they can be: from campy-box's log of all it
	said to the board and heard. The board tells its time about once a second, at some moment between the question and the
	answer: the quickest answers within a minute say it best. (campy-box's own t0_host_ns goes by the few it had by then, on
	a busy computer tens of ms off.) None without such answers near both times.
	"""
	asked, heard = [], []
	try:
		with open(os.path.join(folder, *BOX_LOG.split("/")), encoding="utf-8", errors="replace") as f:
			for line in f: # "<host ns> > time", and "<host ns> ok time <board us> ...": a quick answer can be logged first
				words = line.split()
				try:
					if words[1:] == [">", "time"]:
						asked.append(int(words[0]))
					elif words[1:3] == ["ok", "time"]:
						heard.append((int(words[0]), int(words[3])))
				except (IndexError, ValueError):
					pass # cut short
	except OSError:
		return None
	trips, asked = [], np.sort(np.array(asked, np.int64))
	for (before, _), (at, us) in zip([(0, 0)] + heard, heard):
		mine = asked[np.searchsorted(asked, before, side="right"):np.searchsorted(asked, at, side="right")]
		if len(mine) == 1: # else whose answer is whose isn't sure
			trips.append((us, (int(mine[0]) + at) / 2e9, (at - int(mine[0])) / 1e9))
	if len(trips) < 3:
		return None
	board, host, took = (np.array(x) for x in zip(*trips))
	out, error = [], 0.0
	for us in board_us:
		near = np.flatnonzero(np.abs(board - us) <= max(60e6, 2 * np.abs(board - us).min()))
		if np.abs(board - us).min() > 120e6:
			return None
		quick = near[took[near] <= max(1.5 * took[near].min(), took[near].min() + 2e-4)]
		slope = 1e-6
		if len(quick) > 2 and np.ptp(board[quick]) > 20e6: # far enough apart to tell the board's rate
			slope = float(np.polyfit(board[quick] - us, host[quick] - host[quick[0]], 1)[0])
		if abs(slope * 1e6 - 1) > BOARD_OFF:
			return None
		out.append(float(np.median(host[quick] - (board[quick] - us) * slope)))
		error = max(error, float(took[near].min()) / 2)
	return out[0], out[1], error + 5e-4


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
		except (ValueError, TypeError, OverflowError):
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


def OnTime(t, host, rate, off, period, block_s=BLOCK_S):
	"""
	(how much later (s) the first of these frames reached the computer than it would have without delay, whether that is
	sure). A frame is only ever late, so the ones that came soonest after they were taken say it: two half seconds of them have
	to say the same. While the computer is held up they don't: it reads all of those frames at once, so each is less late than
	the one before it. Nor do they when others of these frames came sooner by more than the clocks can have parted since: campy
	can read every frame equally late, for as long as its buffers are full. Looked for as far on as the two clocks allow (rate: the camera's on the computer's, off: by what
	share that can be off). t, host: from the frame outward, either way or both. block_s: shorter than the half seconds.
	"""
	away = np.abs(t - t[0])
	late = np.asarray(host - host[0], float) / 1e9 - (t - t[0]) * rate
	block, far = max(block_s, BLOCK * period), UNSURE / 2 * period / off
	soonest = float((late + max(off, 5 * WANDER) * away).min())
	for reach in REACHES_S:
		some = int(np.searchsorted(away, min(max(reach, 2 * block), far), side="right"))
		blocks = (away[:some] // block).astype(np.int64)
		starts = np.flatnonzero(np.concatenate([[True], np.diff(blocks) != 0]))
		low = np.sort(np.minimum.reduceat(late[:some], starts)[np.diff(np.append(starts, some)) > 1])
		if len(low) > 1 and low[1] - low[0] < UNSURE / 2 * period:
			# Sooner ones far off don't place it either: they can have been late here, or take longer to arrive for good since
			return -float(low[0]), low[0] - soonest < UNSURE * period
		if some == len(t) or reach >= far:
			break
	return -float(late.min()), False


def Pace(t, host, period):
	"""
	(how fast a camera's clock runs on the computer's, by what share that can be off), by a frame at each end that came on
	time, or up to two minutes in, or None: then the two are within CLOCKS. Late frames at one end, taken for its rate, put the other
	end up to a pulse off in a minute, and seconds off when they were all of a stretch.
	"""
	ends = []
	for way in (1, -1):
		for inward in (0.0, 30.0, 60.0, 120.0):
			i = int(np.searchsorted((t[::way] - t[::way][0]) * way, inward))
			if i < len(t):
				late, sure = OnTime(t[::way][i:], host[::way][i:], 1.0, CLOCKS, period)
				if sure:
					ends.append((float(t[::way][i]), int(host[::way][i]), late))
					break
	if len(ends) < 2 or (ends[1][0] - ends[0][0]) * CLOCKS <= ARRIVALS_S:
		return None
	lasted = ends[1][0] - ends[0][0]
	rate = ((ends[1][1] - ends[0][1]) / 1e9 - ends[1][2] + ends[0][2]) / lasted
	if abs(rate - 1) > CAMERA_OFF: # its frames came later, and stayed so
		return None
	return rate, min(ARRIVALS_S, UNSURE / 2 * period) / lasted


def Drift(t, host_ns, most=CAMERA_OFF):
	"""
	A camera's times (s, its own clock) on the computer's clock (s): along a line at its clock's rate (Pace; a RatCam's: ClockMap),
	and with the earliest arrival of each minute, for clocks whose rates wander over hours. host_ns can stop short of the
	times. most: no clock of its kind is further off than this share.
	"""
	t = np.asarray(t, float)
	n = min(len(t), len(host_ns))
	line = ClockMap(t[:n], host_ns[:n])
	rate = float(line(1.0) - line(0.0))
	if most <= CAMERA_OFF:
		usual = float(np.median(np.diff(t[:n]))) if n > 2 else 0.0
		pace = Pace(t[:n], np.asarray(host_ns[:n]), usual) if usual > 0 else None
		if pace is None:
			most = CLOCKS # by late frames, or by few
		else:
			rate, first = 1e9 * min(1 + most, max(1 - most, pace[0])), float(line(t[0]))
			line = lambda x: first + (np.asarray(x, float) - t[0]) * rate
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
	many = np.diff(np.append(starts, n)) >= WINDOW
	if many.any():
		# Of a minute's few frames, all can have come late: then the minute beside it says it better, if there is one
		good = np.concatenate([[-np.inf], t[at[many]], [np.inf]])
		i = np.searchsorted(good, t[at])
		beside = np.minimum(t[at] - good[i - 1], good[i] - t[at]) <= 2 * DRIFT_S
		at, least = at[many | ~beside], least[many | ~beside]
	if most <= CAMERA_OFF:
		# A minute of which all frames came late is later than the ones beside it by more than two clocks part in that time
		x = t[at] * CLOCKS * 1e9
		least = np.minimum(np.minimum.accumulate(least - x) + x, np.minimum.accumulate((least + x)[::-1])[::-1] - x)
	return (line(t) + np.interp(t, t[at], least)) / 1e9


def OwnPeriod(t, nominal):
	"""
	(the pulses' period on one camera's clock, how many of them its usual step is, how far the period can be off, as a
	share of it). A camera that takes every other pulse
	has a usual step of two. One whose usual step is near no whole number of periods runs at a rate of its own, and its
	step is its period. By a straight line through each unbroken stretch: the middle step alone is rounded to the
	timestamps' microseconds, and a millionth too long, times the periods of a long pause, is a whole one too many.
	"""
	steps = np.diff(np.asarray(t, float))
	usual = float(np.median(steps)) if len(steps) else 0.0
	if usual <= 0:
		return nominal, 1, 1.0
	ratio = usual / nominal
	pulses = int(np.rint(ratio))
	if pulses < 1 or abs(ratio - pulses) > UNEVEN:
		pulses = 1
	unsteady = Unsteadiness(t, usual / pulses)
	if unsteady > UNSTEADY:
		# Steps that don't say how many pulses they are: the middle one of 64 steps' times
		n = max(1, len(steps) // 64)
		size = min(64, len(steps))
		return float(np.median(steps[:n * size].reshape(n, size).mean(1))) / pulses, pulses, 0.01
	ratio = steps * pulses / usual
	count = np.rint(ratio)
	# A step that isn't clean for this camera breaks a stretch: two pauses of 3.25 periods, taken for 3, made the period 0.12 %
	# too long. A missed pulse breaks nothing: its step is two, for sure
	broken = (np.abs(ratio - count) > Clean(unsteady)) | (count > PAUSE)
	stretch = np.concatenate([[0], np.cumsum(broken)])
	size = np.bincount(stretch)
	k = np.concatenate([[0], np.cumsum(count)])
	x = k - (np.bincount(stretch, k) / size)[stretch]
	y = t - (np.bincount(stretch, t) / size)[stretch]
	spread = float(x @ x)
	if not spread > 0:
		return usual / pulses, pulses, 1.0
	period = float(x @ y) / spread
	return period, pulses, 3 * float(np.std(y - period * x)) / spread ** 0.5 / period


def Clean(unsteady):
	"""How far from a whole number of periods a camera's step can be for its timestamps alone (Unsteadiness)."""
	return min(UNEVEN, max(0.03, 5 * unsteady))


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
	which no arrival can shift. steady: its timestamps can be counted by. away: from when to when (at) the camera was
	unplugged, in which it counted nothing.
	"""

	def __init__(self, at, k, period, steady=True, own=None, away=()):
		self.at, self.k, self.period, self.steady = np.asarray(at, float), np.asarray(k, float), period, steady
		self.own = self.at if own is None else own
		self.away = away


def SeriesOf(cam, shared):
	"""A camera's count (a RatCam's, its pulses'), on the computer's clock if shared, else on its own from its first."""
	t, k = (cam["pulse_t"], cam["q"]) if cam["ratcam"] else (cam["t"], cam["k"])
	host = cam["pulse_host_ns"] if cam["ratcam"] else cam.get("host_ns")
	at = Drift(t, host, EYE_OFF if cam["ratcam"] else CAMERA_OFF) if shared else np.asarray(t, float) - t[0]
	period = cam["period"]
	if cam["ratcam"] and shared: # on the computer's clock, as the cameras' nearly are
		period *= (at[-1] - at[0]) / (t[-1] - t[0])
	away = [(at[j["row"] - 1], at[j["row"]]) for j in cam.get("joins", ())]
	return Series(at, k, period, cam["steady"], np.asarray(t, float), away)


def AtTheEnd(d):
	"""How far two counts are apart at the end: the middle of their last frames' differences, a second or so of them."""
	return float(np.median(d[-min(60, max(3, len(d) // 10)):]))


def Apart(a, b):
	"""
	(their frames' times, how many pulses more b counted than a by then), from where both had begun to where one ended; (None, None) when they hardly recorded at the same time.
	"""
	first, last = max(a.at[0], b.at[0]), min(a.at[-1], b.at[-1])
	if last - first < 10 * b.period:
		return None, None
	x = np.concatenate([s.at[(s.at >= first) & (s.at <= last)] for s in ((a, b) if len(b.at) > 2 else (a,))])
	x.sort()
	away = (*a.away, *b.away)
	for start, end in away: # the trigger may have paused meanwhile, and only one of the two saw when
		x = x[(x <= start) | (x >= end)]
	if away and len(x) < 10:
		return None, None
	d = np.interp(x, b.at, b.k) - np.interp(x, a.at, a.k)
	return x, d - np.median(d[:3])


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
	limit = limit if s.steady else max(limit, UNSTEADY_SLOW)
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


def Replugged(cam):
	"""What is to be said of a camera that was unplugged as it recorded (campy/replug.py), when nothing says for how many pulses."""
	for j in cam.get("joins", ()):
		if not j["sure"]:
			_Say(cam, UNCONFIRMED, "it was unplugged and plugged back in, and how many pulses went by meanwhile can't be told for "
				"sure: {}".format(j["why"]), j["first"])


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
	set_s, set_by = record.period_s, record.by # as the board was set, if one is known
	if eye is not None:
		seen = SeriesOf(eye, True)
		record = Record(COUNT, "the SYNC pulses of {}".format(eye["name"]), "{}/ratcam_sync.csv".format(os.path.basename(
			eye["folder"])), seen.period, [(len(eye["q"]), float(seen.at[0]))], note=record.note)
		record.eye = eye
	if record.evidence == COUNT and record.host and not shared:
		record = Record(RATE, record.by, record.file, record.period_s, note="a camera has no arrival times (hosttimes.npy), "
			"so the board's count can't be put beside its frames")
	if record.evidence == COUNT and eye is None and not record.host and not AgainstBouts(triggered, record, shared):
		for c in triggered:
			_Say(c, UNCONFIRMED, "no camera's frames fit the bouts in the log of {} ({}), so nothing says whether it kept to the "
				"trigger".format(record.by, record.file))
		record = Record(RATE, record.by, record.file, record.period_s, note="its count doesn't fit the cameras' frames")
	for c in triggered: # (after the Pico's log has placed each bout)
		Replugged(c)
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
		if FarStretches(s, record.period_s, SLOW + record.slack / max(1, record.Pulses())) >= WHOLE:
			_Say(c, REFUSED, _Rates(c, record.period_s, record.by), int(c["frame"][0]))
	if eye is not None:
		# A RatCam can stop before the cameras do, or start after them. For what it didn't see, they have only each other
		past = [c for c in triggered if c["check"] == PASSED and (series[id(c)].at[-1] > ref.at[-1] + 1 or series[id(c)].at[0] <
			ref.at[0] - 1)]
		left = [c for c in triggered if c["check"] != REFUSED]
		if past:
			AgainstEachOther(left, series, nominal, Record(period_s=set_s, by=set_by), shared)
		for c in past if sum(c["check"] == PASSED for c in left) < 2 else ():
			_Say(c, UNCONFIRMED, "{} saw only part of its recording, and no other camera vouches for the rest".format(eye["name"]))
	return record, record.period_s


def AgainstCount(cam, s, ref, record):
	"""One camera against a count that goes on through the recording, on the computer's clock: the box's, or a RatCam's."""
	cam["first_at"] = (s.at[0] - ref.at[0]) / record.period_s # which pulse its first frame came after (CheckStart)
	x, d = Apart(s, ref)
	if x is None:
		_Say(cam, UNCONFIRMED, "it has hardly a frame from while {} counted the trigger's pulses, so nothing says whether it "
			"kept to them".format(record.by))
		return
	if record.host:
		_Outside(cam, (s.at < ref.at[0] - 0.5) | (s.at > ref.at[-1] + 1), record)
	_Counted(cam, s, x, d, record, 0, slack=record.slack)


def _Outside(cam, outside, record):
	"""A camera with frames from while the trigger made no pulses (outside: which) free-runs, unless they are a few strays."""
	outside = outside.copy()
	for a, b in (part for j in cam.get("joins", ()) for part in j["unplaced"]): # nothing says when those frames were (Replugged)
		outside[a:b] = False
	at = np.flatnonzero(outside)
	if not len(at):
		return
	t = np.asarray(cam["t"], float)
	running = len(at) >= RUNNING and np.any(t[at[RUNNING - 1:]] - t[at[:len(at) - RUNNING + 1]] <= max(1.0, 1.5 * RUNNING *
		cam["period"]))
	if running or len(at) > max(RUNNING, LEFT_OVER * len(t)):
		_Say(cam, REFUSED, "has {} frames from while {} made no pulses, so its frames are not of the trigger's pulses".format(
			len(at), record.by), int(cam["frame"][0]))
	elif at[0] == 0:
		_Say(cam, UNCONFIRMED, "its first frame is from before {} made its first pulse".format(record.by))


def _Counted(cam, s, x, d, record, row, clocks=0.0, slack=0.0):
	"""
	What is to be said when the record has d pulses more than the camera counted, at times x; s starts at the camera's frame
	in row. clocks: the share by which the two could be apart for their clocks alone, when nothing in the recording compares
	those. slack: the pulses by which they could be, for how well one clock is known on the other.
	"""
	counted = s.k[-1] - s.k[0]
	end, most, more = AtTheEnd(d), float(np.abs(d).max()), clocks * counted + slack
	if abs(end) < SLIP + more and most < BRIEF + more:
		return
	at = int(np.searchsorted(s.at, x[int(np.argmax(np.abs(d) >= min(most, SLIP + more)))]))
	first = int(cam["frame"][min(row + at, len(cam["frame"]) - 1)])
	what = "its own count of the pulses and that of {} come {:.0f} apart".format(record.by, max(abs(end), most))
	# By its own clock alone, arrivals aside; and not across a time it was unplugged whose pulses nothing could count (Replugged)
	edges = [0] + [j["row"] - row for j in cam.get("joins", ()) if not j["sure"] and 0 < j["row"] - row < len(s.k)] + [len(s.k)]
	by_itself = max(abs((s.own[b - 1] - s.own[a]) / record.period_s - (s.k[b - 1] - s.k[a])) for a, b in zip(edges, edges[1:]))
	if min(abs(end), by_itself) >= APART + CLOCKS * counted + slack and s.steady:
		_Say(cam, REFUSED, "{}: {}".format(_Rates(cam, record.period_s, record.by), what), first)
	else:
		_Say(cam, UNCONFIRMED, what, first)


def CheckStart(cams, record, frame_lag):
	"""
	After campy-align has placed each camera's first frame (start): against the pulse it came after by the count itself. A
	frame reaches the computer up to about a period after its pulse. When every camera began after the box's first pulse,
	trigger 1 is that pulse, not the first that a camera recorded.
	"""
	for c in cams:
		if c.get("begin_doubt") and c["start_how"] != "the trigger's count":
			_Say(c, UNCONFIRMED, c["begin_doubt"], int(c["frame"][0]))
	cams = [c for c in cams if "first_at" in c]
	first = record.eye["start"] if record.eye is not None else 0
	if record.host and cams and record.slack < UNSURE:
		least = min(c["first_at"] - c["start"] for c in cams)
		ready = any(c["ready"] for c in cams) # then trigger 1 is known, unless their frames say otherwise beyond doubt
		all_late = int(np.floor(least if ready else least + frame_lag))
		if all_late >= (2 if ready else 1):
			for c in cams:
				c["start"], c["start_how"] = c["start"] + all_late, "the trigger's count"
				c["unsure"] = c["unsure"] or ready
		for c in cams:
			pulse = int(np.floor(c["first_at"] + EARLY))
			if c["unsure"] and pulse >= 0: # arrival times beside another camera's didn't say; beside the pulses' own, they do
				c["start"], c["start_how"], c["unsure"] = pulse, "the trigger's count", c["first_at"] - pulse > 1 - UNSURE
	for c in cams:
		late = c["first_at"] - (c["start"] - first)
		if not -0.6 - record.slack < late < 2 + record.slack:
			_Say(c, UNCONFIRMED, "its first frame came {:.0f} pulses {} than trigger {}, where it was placed".format(abs(late),
				"later" if late > 0 else "earlier", c["start"] + 1), int(c["frame"][0]))


class BoutClock:
	"""
	A clock beside the Pico's: offset(s) is what it reads more at the Pico's time s. From bouts that a camera has every pulse
	of (whole): their first and last frames are the first and last pulses. Between two of them it is interpolated, and past
	them it goes on at the clocks' own rates, which differ by some millionths: 7 pulses in an hour, so a bout is never placed
	by the one before it alone.
	"""

	def __init__(self, whole, rate):
		self.s, self.o = (np.array(x, float) for x in zip(*sorted(whole)))
		self.rate = rate

	def Offset(self, s):
		o = np.interp(s, self.s, self.o)
		return o + self.rate * (np.minimum(s - self.s[0], 0) + np.maximum(s - self.s[-1], 0))


def AgainstBouts(cams, record, shared):
	"""
	Each camera against a count in bouts, on the board's own clock (the Pico's log): inside each bout, its count against
	its time. Sets each camera's count at each bout's start to the bout's own place on the timeline. False: no camera's
	frames fit the bouts.
	"""
	period, runs = record.period_s, record.runs
	times = [Drift(c["t"], c["host_ns"]) if shared else np.asarray(c["t"], float) - c["t"][0] for c in cams]
	# First guess: the first frame of any camera is a bout's first pulse, the first bout's unless a later one fits better;
	# the clocks' rates by the cameras' own periods. Then each bout is found from the one before
	begin = min(float(at[0]) for at in times)
	paces = [Pace(c["t"][:len(c["host_ns"])], c["host_ns"][:len(c["t"])], c["period"]) if shared else (1.0, 0.0) for c in cams]
	rates = [c["period"] / period * pace[0] - 1 if pace else 0.0 for c, pace in zip(cams, paces)]
	# How well each says so. Over the time a camera was unplugged, its times are the computer's, and say nothing of its clock
	errors = [max(c["period_error"], sum(j["off_s"] or CLOCKS * j["gone_s"] for j in c.get("joins", ())) / max(at[-1] - at[0],
		period), pace[1] if pace else CLOCKS) for c, at, pace in zip(cams, times, paces)]
	near = [(e, r) for e, r in zip(errors, rates) if abs(r) < CLOCKS]
	rate_error, rate = min(near, default=(CLOCKS, 0.0)) # the camera's that says it best
	rate_error = max(rate_error, abs(rate)) # but it can be a clock's, or a camera's that ran that much slower
	best = None
	for skip in range(min(len(runs), 5)):
		clock = BoutClock([(runs[skip][1], begin - runs[skip][1])], rate)
		found = [_Bouts(at, clock, record, follow=True) for at in times]
		inside = sum(b - a for bouts in found for a, b, _ in bouts) / sum(len(at) for at in times)
		same = sum(b - a == n for bouts in found for (a, b, _), (n, _) in zip(bouts, runs))
		if best is None or (round(inside, 2), same) > best[0]:
			best = ((round(inside, 2), same), found)
	found = best[1]
	left_out = [len(at) - sum(b - a for a, b, _ in bouts) for bouts, at in zip(found, times)]
	if all(out > max(RUNNING, LEFT_OVER * len(at)) for out, at in zip(left_out, times)):
		return False

	# Then by the bouts with a frame for every pulse, each camera's own first: they compare the two clocks to the pulse
	def Ends(c, at, a, b, n, start):
		# A bout with a frame for every pulse, no more and no longer: its two ends, by both clocks
		seconds = (n - 1) * period
		if b - a != n or c["k"][b - 1] - c["k"][a] != n - 1 or abs(at[b - 1] - at[a] - seconds) > (0.5 + CLOCKS * n) * period:
			return ()
		return (start, at[a] - start), (start + seconds, at[b - 1] - start - seconds)
	whole = [[x for (a, b, _), (n, start) in zip(bouts, runs) for x in Ends(c, at, a, b, n, start)] for c, bouts, at in zip(
		cams, found, times)]
	# All of a whole bout's frames can have come late: which pulse each is of is known all the same, but not how the clocks compare
	ends = whole if not shared else [[x for x in w if _CameThen(c, at, x, pace)] for c, at, w, pace in zip(cams, times, whole, paces)]

	def AtOne(c, at, w):
		# Whether the whole bouts of a camera that was unplugged say the same of the two clocks each time it was plugged in. Else the
		# last ones before came late, or it takes longer since: then the others are placed as if it weren't there
		back = [float(at[j["row"]]) for j in c["joins"]]
		for n in range(len(back) + 1):
			mine = [sum(r <= s + o + period / 2 for r in back) == n for s, o in w]
			one, rest = [x for x, m in zip(w, mine) if m], [x for x, m in zip(w, mine) if not m]
			if one and rest:
				lasted = one[-1][0] - one[0][0]
				clock = BoutClock(one, (one[-1][1] - one[0][1]) / lasted if lasted > APART_S else rate)
				if any(abs(float(clock.Offset(s)) - o) >= UNSURE * period for s, o in rest):
					return False
		return True
	stayed = [not c.get("joins") for c in cams] # never unplugged
	lends = [w if there or w and AtOne(c, at, w) else [] for c, at, w, there in zip(cams, times, ends, stayed)]
	longest = max(lends, key=lambda w: w[-1][0] - w[0][0] if w else -1.0)
	settled = [bool(w) for w in whole] # whose first pulse is known

	def First(i, n): # whose word comes first for camera i: one that was never unplugged, itself, another that was
		return 0 if stayed[n] or not shared else 1 if n == i else 2
	runs_at = [(rate_error, rate)] * len(cams) # by what share that can be off, and how fast the other clock runs, for each camera
	misfits = [{} for _ in cams] # how far each bout's first frame is from its pulse by that (periods)
	for i, at in enumerate(times):
		theirs = ends[i] or (longest if shared else None)
		# A camera with a whole bout kept to the pulses, so its period says how the clocks run; two of its frames far apart
		# say it better still. (By one that was unplugged, only if it says so better than the first guess)
		lent = lends if longest and shared else ends if not shared else [w if n == i else [] for n, w in enumerate(ends)]
		tied = max(lent, key=lambda w: w[-1][0] - w[0][0] if w else -1.0)
		if tied:
			runs_at[i] = min([(First(i, n), errors[n], rates[n]) for n, w in enumerate(lent) if w and paces[n] and abs(rates[n]) < CAMERA_OFF] + [
				(1, *runs_at[i])])[1:]
			if tied[-1][0] - tied[0][0] > APART_S:
				runs_at[i] = 2e-4 / (tied[-1][0] - tied[0][0]), (tied[-1][1] - tied[0][1]) / (tied[-1][0] - tied[0][0])
		if not theirs:
			continue
		clock, part = BoutClock(theirs, runs_at[i][1]), 0.0
		found[i] = _Bouts(at, clock, record)
		if not ends[i]:
			part = _Phase(found[i], at, clock, record)
			settled[i] = part is not None and abs(part) <= UNSURE or settled[i]
		misfits[i] = {j: (float(at[a]) - float(clock.Offset(start)) - start) / period - (part or 0.0) - late for j, ((a, b, late), (_, start)) in
			enumerate(zip(found[i], runs)) if b > a}
		if not ends[i]: # (after that: it moves all of them alike)
			_Within([(found[i], cams[i]["k"])], record)
	if not longest and any(w for w, there in zip(whole, stayed) if there):
		for c in (c for c, w in zip(cams, whole) if not w):
			_Say(c, UNCONFIRMED, "every bout that some camera has whole reached the computer late, so nothing says to the pulse where this "
				"one's frames are")
	unknown = [i for i in range(len(cams)) if not (whole[i] or (longest and shared))]
	for some in ([unknown] if shared else [[i] for i in unknown]) if unknown else ():
		_Within([(found[i], cams[i]["k"]) for i in some], record)
	for i, (c, bouts) in enumerate(zip(cams, found)):
		if c.get("host_ns") is not None and _PartsOfBouts(c, bouts, runs, period):
			settled[i] = True
	numbers = record.Numbers()
	for i, (c, bouts, at) in enumerate(zip(cams, found, times)):
		rate_error, rate = runs_at[i]
		# How far each bout is from one that ties the two clocks together, or (with none) from the bout before it
		known = np.array([s for s, _ in whole[i] or (longest if shared else ())])
		there = [(j, runs[j][1]) for j, (a, b, _) in enumerate(bouts) if b > a]
		far = [np.abs(known - s).min() if len(known) else s - before for (j, s), (_, before) in zip(there, there[:1] + there) if
			bouts[j][1] - bouts[j][0] != runs[j][0]]
		if max(far, default=0) * max(rate_error, 1e-7) > UNSURE * period:
			_Say(c, UNCONFIRMED, "it lacks a frame in a bout {:.0f} min from the nearest one that some camera has every pulse of, so "
				"nothing says to the pulse where it begins".format(max(far) / 60) if len(known) else "no camera has a frame for every "
				"pulse of any bout, and after a pause of {:.0f} min nothing says to the pulse where the next one begins".format(
				max(far) / 60))
		outside = np.ones(len(at), bool)
		for a, b, _ in bouts:
			outside[a:b] = False
		_Outside(c, outside, record)
		k = np.asarray(c["k"])
		moved = np.zeros(len(k), k.dtype)
		for (a, b, late), (n, start), number in zip(bouts, runs, numbers):
			if b <= a:
				continue
			if b - a > 2:
				mine = Series(at[a:b], k[a:b], c["period"], c["steady"], np.asarray(c["t"], float)[a:b])
				# By the camera's own clock, which no late arrival moves, as the computer's and the Pico's say how fast it goes
				own = (mine.own[-1] - mine.own[0]) if len(bouts) == 1 else c["t"][-1] - c["t"][0]
				real = (at[b - 1] - at[a] if len(bouts) == 1 else at[-1] - at[0]) / (1 + rate)
				went = (mine.own - mine.own[0]) * (real / own) / period
				_Counted(c, mine, mine.at, went - (mine.k - mine.k[0]), record, a, CLOCKS if i in unknown else 0.0)
			moved[a:] = number + late - int(k[a])
			for j in c.get("joins", ()): # unplugged in one bout and back in another: the log says how many pulses went by
				if j["row"] == a and j["at"] is not None and not j["unplaced"]:
					j.update(sure=True, by="the trigger's count")
			if a == 0 and settled[i] and (not shared or all(0 <= its and its + k[y - 1] - k[x] < m for (x, y, its), (m, _) in zip(bouts, runs) if y > x)):
				c["first_pulse"] = number + late
		c["k"] = k + moved - (k[0] + moved[0])
	_Borne(cams, found, times, runs, period, settled, misfits)
	return True


def _Borne(cams, found, times, runs, period, settled, misfits):
	"""
	Whether what the clock says of a camera that was unplugged is borne out. From one time it was plugged in to the next only the
	computer's clock ties its frames to the Pico's log, and how fast that runs is told by two moments. Where all frames of one of
	them came late (the last ones before the plug went, often), by 30 ms in 5 minutes or half a second in two hours, that looks the
	same as a clock that runs a little fast, and the next frames are put on other pulses. So something else has to say where its
	frames are, in the part of a bout just before it was unplugged and in the one just after: that the part ends at the bout's last
	pulse, as it does for a camera that is left plugged in; or that it begins at the first, and the camera was plugged in before; or
	the camera's own clock, from another part that is borne out; or, once it was plugged back in, another camera's frames of
	then (Same). Else it is unconfirmed (Replugged). So it is when its frames take longer to arrive since it was back, beside the other cameras' (Moved).
	settled, misfits: see AgainstBouts.
	"""
	backs = [[j["row"] for j in c.get("joins", ())] for c in cams]
	aside = [0] * len(cams)
	pulse = lambda i, j, row: int(cams[i]["k"][row] - cams[i]["k"][found[i][j][0]]) + found[i][j][2] + aside[i] # of the bout, by where it was put
	for i in (i for i in range(len(cams)) if not settled[i]):
		# Its frames take longer to arrive than another camera's, or less, by a part of a period: all of them can be one pulse aside
		ends = [(pulse(i, j, a), runs[j][0] - 1 - pulse(i, j, b - 1)) for j, (a, b, _) in enumerate(found[i]) if b > a]
		before, after = (min(side) for side in zip(*ends)) if ends else (0, 0)
		aside[i] = 1 if before == -1 and after > 0 else -1 if after == -1 and before > 0 else 0
	parts, borne, outside = {}, set(), set() # (camera, bout, how often it had been plugged back in): its first and last row
	for i, c in enumerate(cams):
		edges = [0] + backs[i] + [len(c["t"])]
		for j, (a, b, _) in enumerate(found[i]):
			for x, (start, end) in enumerate(zip(edges, edges[1:])):
				row, last = max(a, start), min(b, end) - 1
				if row > last:
					continue
				parts[i, j, x] = row, last
				if pulse(i, j, row) < 0 or pulse(i, j, last) >= runs[j][0]: # put where the bout has no pulses
					outside.add((i, j, x))
					continue
				begins, ends = pulse(i, j, row) == 0 and (row > start or x == 0 and not c.get("begun_late")), pulse(i, j, last) == runs[j][0] - 1
				if c["k"][last] - c["k"][row] == runs[j][0] - 1 or (begins or ends) and abs(
						misfits[i].get(j, 0.0)) < UNSURE: # with every pulse, no clock is needed; else it is to fit that pulse
					borne.add((i, j, x))

	def ByItself(i, j, x): # by the camera's own clock. It needn't say which pulse (_PartsOfBouts), only that it isn't the one before or after
		c, row = cams[i], parts[i, j, x][0]
		for _, other, _ in (part for part in borne if part[0] == i and part[2] == x and c["steady"]):
			since = parts[i, other, x][0]
			own = float(c["t"][row] - c["t"][since]) / c["period"]
			apart = (runs[j][1] - runs[other][1]) / period + pulse(i, j, row) - pulse(i, other, since)
			if abs(own - apart) + abs(own) * (c["period_error"] + WANDER) < 1 - UNSURE:
				return True
		return False
	borne |= {part for part in parts.keys() - borne - outside if ByItself(*part)}

	def Later(i, o, j, row): # how many pulses later camera i's frame came than camera o's nearest one in this bout, but for those between them
		near = found[o][j][0] + int(np.argmin(np.abs(times[o][slice(*found[o][j][:2])] - times[i][row])))
		known = (o, j, sum(r <= near for r in backs[o])) in borne
		return (times[i][row] - times[o][near]) / period - (pulse(i, j, row) - pulse(o, j, near)), known

	def Same(i, j, x, o): # whether camera o's frames put this part of a bout of camera i's where it was put
		later, known = Later(i, o, j, parts[i, j, x][0])
		# Its frames can take longer to arrive than the other's, or less: by as much as in its other parts of bouts. But
		# not by a period: then those frames of its own were the late ones
		others = [part for part in parts.keys() - outside - {(i, j, x)} if part[0] == i and found[o][part[1]][1] > found[o][part[1]][0]]
		usual = [than for than, right in (Later(i, o, part[1], parts[part][0]) for part in others) if right or not backs[o]]
		return (known or bool(usual) and not backs[o]) and abs(later) < ALIKE and abs(later - (np.median(usual) if usual else 0.0)) < UNSURE

	# Only where it had just been plugged in. In a bout that began before, without the first pulse: it missed that, or its frames came late, and
	# beside another camera's those look the same
	borne |= {(i, j, x) for i, j, x in parts.keys() - borne - outside if parts[i, j, x][0] == ([0] + backs[i])[x] and any(o != i and
		found[o][j][1] > found[o][j][0] and cams[o]["check"] == PASSED and Same(i, j, x, o) for o in range(len(cams)))}
	borne |= {part for part in parts.keys() - borne - outside if ByItself(*part)}
	def Moved(i, one, other): # whether most of the good cameras say that this one's frames moved against theirs from one part to another
		said = []
		for o in (o for o in range(len(cams)) if o != i and cams[o]["check"] == PASSED and all(found[o][j][1] > found[o][j][0] for j in (one[1],
				other[1]))):
			beside = [than for than, known in (Later(i, o, part[1], parts[part][0]) for part in (one, other)) if known]
			if len(beside) == 2 and max(map(abs, beside)) < BRIEF: # (by more, they came late)
				# Put a pulse aside to make up for it, they seem to have moved by less: then one of the two is most of a period
				said.append(abs(beside[0] - beside[1]) >= (UNSURE if max(map(abs, beside)) < ALIKE else ARRIVALS_S / period))
		return sum(said) > len(said) / 2

	for i, c in enumerate(cams):
		for x, j in enumerate(c.get("joins", ())):
			before, after = (sorted(part for part in parts if part[0] == i and part[2] == side) for side in (x, x + 1))
			if before and after and j["sure"] and Moved(i, before[-1], after[0]):
				j.update(sure=False, by=None, why="beside the other cameras' its frames came by a part of a period later, or sooner, than before it was "
					"unplugged")
	for i, j, x in sorted(parts.keys() - borne):
		c, (row, last) = cams[i], parts[i, j, x]
		after, before = x > 0 and row == backs[i][x - 1], x < len(backs[i]) and last == backs[i][x] - 1
		if not (after or before or row == 0 and c.get("begun_late")):
			continue
		if not (after or before):
			_Say(c, UNCONFIRMED, "it may have been unplugged before its first frame, and only the computer's clock says where in a bout it "
				"begins", int(c["frame"][0]))
		for n, side in [(x - 1, "after")] * after + [(x, "before")] * before:
			if c["joins"][n]["sure"]:
				c["joins"][n].update(sure=False, by=None, why="only the computer's clock says where in a bout its frames {} are, and frames that "
					"came late look the same as a clock that is a little off".format(side))


def _PartsOfBouts(cam, bouts, runs, period):
	"""
	The bouts were placed by when their frames reached the computer. Of a bout that the camera has only some frames of, all of
	those can have come late (it was unplugged just after them, say, as the computer was held up): they would be put on later
	pulses. So such a bout is placed by the camera's own clock, which no late frame moves, from a bout that it has whole.
	Where it has none, or not near enough, frames that came on time have to be near (OnTime), and its clock has to put two
	such bouts as far apart as they were placed: else the camera is unconfirmed. Its clock started again each time it was
	plugged back in. True when it placed the first bout.
	"""
	t, host, k, steady = cam["t"], cam["host_ns"], np.asarray(cam["k"]), cam["steady"]
	back, n_host = [j["row"] for j in cam.get("joins", ())], min(len(cam["t"]), len(cam["host_ns"]))
	spell = lambda row: sum(r <= row for r in back)
	off = lambda pulses: abs(pulses) * (cam["period_error"] + WANDER)
	whole = [(a, start) for (a, b, _), (n, start) in zip(bouts, runs) if b - a == n and spell(a) == spell(b - 1)]
	parts = [i for i, ((a, b, _), (_, start)) in enumerate(zip(bouts, runs)) if b > a and (a, start) not in whole]

	def Came(i): # whether frames near the bout came on time, so that it was placed by those
		a, b = bouts[i][:2]
		begin, end = max([r for r in back if r <= a] + [0]), min([r for r in back if r > a] + [n_host])
		short = BLOCK_S if back else 0.0 # a camera never unplugged can have half a second of a bout, and no hold-up beside it
		return a >= end or any(OnTime(t[part], host[part], 1.0, CLOCKS, cam["period"], short)[1] for part in (slice(a, end), slice(
			min(b, end) - 1, begin - 1 if begin else None, -1)))

	def Place(i, known): # by its own clock from the nearest of those bouts
		(a, b, _), (n, start) = bouts[i], runs[i]
		near = min((w for w in known if spell(w[0]) == spell(a)), key=lambda w: abs(w[0] - a), default=None)
		if near is None or not steady:
			return False
		own = float(t[a] - t[near[0]]) / cam["period"]
		pulse = own + (near[1] - start) / period
		if off(own) + abs(pulse - np.rint(pulse)) >= UNSURE or not 0 <= np.rint(pulse) < n:
			return False
		bouts[i] = a, b, int(np.rint(pulse))
		return True
	placed = {i for i in parts if Place(i, whole)}
	came = [i for i in parts if i not in placed and Came(i)]
	known = [(bouts[i][0], runs[i][1] + bouts[i][2] * period) for i in came]
	placed |= {i for i in parts if i not in placed and i not in came and Place(i, known)}
	first, said = any(bouts[i][0] == 0 for i in placed), []
	for i in (i for i, (a, b, _) in enumerate(bouts) if b > a):
		(a, b, _), start = bouts[i], runs[i][1]
		if i not in parts: # which pulses a whole one is of is sure
			said.append((a, spell(a), start, True))
			continue
		if i not in placed and i not in came:
			_Say(cam, UNCONFIRMED, "it has only some frames of a bout, and all of those reached the computer late, so nothing says to the "
				"pulse where they are", int(cam["frame"][a]))
		said += [(row, spell(row), start + (int(k[row] - k[a]) + bouts[i][2]) * period, False) for row in [a] + [r for r in back if
			a < r < b]]
	for (row, one, s, sure), (after, other, its_s, its_sure) in zip(said, said[1:]):
		own = float(t[after] - t[row]) / cam["period"]
		apart = abs((its_s - s) / period - own)
		if one == other and steady and not (sure and its_sure) and apart > 0.5 + off(own):
			_Say(cam, UNCONFIRMED, "its own clock puts two bouts {:.0f} pulses further apart, or nearer, than when their frames reached "
				"the computer does, so nothing says to the pulse where they begin".format(apart), int(cam["frame"][after]))
	return first


def _CameThen(cam, at, end, pace):
	"""Whether an end of a bout (its time by the log, and at's offset from it) is where frames near it that came on time put it."""
	s, offset = end
	row, t, host = int(np.argmin(np.abs(at - s - offset))), cam["t"], cam["host_ns"]
	if row >= len(host):
		return False
	some = slice(*np.searchsorted(t[:len(host)], [t[row] - REACHES_S[-1], t[row] + REACHES_S[-1]]))
	order = np.argsort(np.abs(t[:len(host)][some] - t[row]), kind="stable") + some.start
	late, sure = OnTime(t[order], host[order], *(pace or (1.0, CLOCKS)), cam["period"])
	return sure and abs(host[row] / 1e9 - late - at[row]) < UNSURE / 2 * cam["period"]


def _Phase(bouts, at, clock, record):
	"""
	A camera without a whole bout, by another one's clock: its frames can take longer to arrive than that one's, or less, by
	a part of a period that is the same in every bout. That part is taken off before the pulses are counted, and returned: small
	enough (UNSURE), it says which pulse is which. None without a frame.
	"""
	late = {i: (float(at[a]) - float(clock.Offset(start)) - start) / record.period_s for i, ((a, b, _), (_, start)) in enumerate(
		zip(bouts, record.runs)) if b > a}
	if not late:
		return None
	part = float(np.angle(np.mean(np.exp(2j * np.pi * np.array(list(late.values()))))) / (2 * np.pi))
	for i, x in late.items():
		a, b = bouts[i][:2]
		bouts[i] = (a, b, 0 if b - a == record.runs[i][0] else int(np.rint(x - part)))
	return part


def _Within(found, record):
	# Moves every bout of these cameras (one clock's) by as few whole pulses as put each frame inside its bout. How many pulses a
	# camera has of one is its own count (k): the time it took, on the computer's clock, is a pulse longer or shorter in ten minutes
	least, most = -10 ** 9, 10 ** 9
	for bouts, k in found:
		for (a, b, late), (n, _) in zip(bouts, record.runs):
			if b > a:
				least = max(least, -late)
				most = min(most, n - 1 - late - int(k[b - 1] - k[a]))
	if len(found) > 1 and least == most + 1 > 0:
		most = least # one camera's frames take longer to arrive than another's: by itself it can be a pulse past the end (_Borne)
	move = min(max(0, least), most) if least <= most else 0
	for bouts, _ in found if move else ():
		bouts[:] = [(a, b, late + move) if b > a else (a, b, late) for a, b, late in bouts]


def _Bouts(at, clock, record, follow=False):
	"""
	Each bout's frames in at, [(first, end, pulses of the bout before its first frame)], by a BoutClock. follow: the clock is
	a guess, so each bout is looked for where the one before it says.
	"""
	period, runs = record.period_s, record.runs
	ends = [start + (n - 1) * period for n, start in runs]
	bouts, more = [], 0.0
	for i, (n, start) in enumerate(runs):
		before = start - ends[i - 1] if i else 4.0
		after = runs[i + 1][1] - ends[i] if i + 1 < len(ends) else 4.0
		first, last = float(clock.Offset(start)) + more, float(clock.Offset(ends[i])) + more
		a = int(np.searchsorted(at, start + first - min(2.0, before / 2)))
		b = max(a, int(np.searchsorted(at, ends[i] + last + min(2.0, after / 2))))
		late = 0
		if b > a:
			late = 0 if b - a == n else int(np.rint((at[a] - first - start) / period))
			if follow:
				more += float(at[a]) - start - first - late * period
			else:
				late = max(late, 0)
		bouts.append((a, b, late))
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
	unsure = [c for c in left if any(not j["sure"] for j in c.get("joins", ()))] # said (Replugged): its count can be off since
	pool = [c for c in left if c not in unsure] or left
	pool = [c for c in pool if c["usual"] == 1] or pool # a slow camera's step can look like every other pulse of a trigger
	pool = [c for c in pool if near(c, NEAR)] or [c for c in pool if near(c, SLOW)] or pool
	apart = {}
	for i, a in enumerate(left):
		for b in left[i + 1:]:
			x, d = Apart(of(a), of(b))
			apart[id(a), id(b)] = apart[id(b), id(a)] = None if x is None else (x, np.abs(d))
	clocks = lambda c: 0 if shared else CLOCKS * float(of(c).k[-1] - of(c).k[0])

	def parted(a, b):
		if a is b or apart[id(a), id(b)] is None or a in unsure or b in unsure:
			return False
		d, more = apart[id(a), id(b)][1], max(clocks(a), clocks(b))
		return AtTheEnd(d) >= SLIP + more or float(d.max()) >= BRIEF + more

	def together(r):
		# For how long the others' counts agreed with this one's. One that ended early agrees with everybody
		return sum(apart[id(r), id(c)][0][-1] - apart[id(r), id(c)][0][0] for c in left if c is not r and apart[id(r), id(c)] is
			not None and not parted(r, c))
	lead = max(pool, key=lambda r: (round(together(r)), -round(abs(of(r).period / (set_s or nominal) - 1), 6), len(r["t"])))
	period = of(lead).period
	slow = [c for c in left if c is not lead and FarStretches(of(c), period, SLOW) >= WHOLE]
	if len(slow) <= len(left) - len(slow):
		for c in slow:
			_Say(c, REFUSED, _Rates(c, period, "by the cameras that kept up"), int(c["frame"][0]))
		left = [c for c in left if c not in slow]
	other = [c for c in left if parted(lead, c)]
	for i, a in enumerate(left): # two that are not apart from the lead can be from each other, once it had ended
		other += [c for b in left[i + 1:] if a not in other and b not in other and parted(a, b) for c in (a, b) if c is not lead]
	doubt = other if len(other) < len(left) - len(other) else left if other else []
	for c in doubt:
		x, d = max((apart[id(a), id(c)] for a in left if parted(a, c)), key=lambda xd: xd[1].max(), default=(None, None))
		if x is None: # not apart from anyone itself, but those that are, are as many as it and its like
			_Say(c, UNCONFIRMED, "the cameras' counts of the pulses come apart, and nothing says which are right")
			continue
		_Say(c, UNCONFIRMED, "the cameras' counts of the pulses come {:.0f} apart, and {}".format(float(d.max()),
			"this one's is not the others'" if doubt is other else "nothing says which are right"),
			int(c["frame"][min(int(np.searchsorted(of(c).at, x[int(np.argmax(d >= min(d.max(), SLIP)))])), len(c["frame"]) - 1)]))
	for c in left:
		steps = np.diff(c["t"])
		for j in c.get("joins", ()):
			if j["sure"] and j["by"] != "its own clock": # others counted the pulses, but for a pause that they had no frames in either
				steps[j["row"] - 1] = j["alone_s"]
		longest = float(np.max(steps))
		if longest > LONG_PAUSE_S:
			_Say(c, UNCONFIRMED, "it has no frame for {:.1f} hours, and nothing counted the pulses meanwhile: its clock alone "
				"doesn't say to the pulse how many there were".format(longest / 3600))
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
