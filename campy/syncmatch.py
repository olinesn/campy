"""
The trigger board's random sync pulses, as another recorder saw them, matched
to the pulses the board planned: how the board's clock and the recorder's line
up, and where the recorder missed a pulse or has one the board never made.

  campy-syncmatch <edges.csv | edges.npy | audio.wav | Open Ephys folder> --sync <recording>/sync.json [--sample-rate HZ]

The sync output (syncPin, campy/trigger/trigger.ino; or the ChronicRecord
Pico's, chronicrecord/chronic_timer) makes pulses with random gaps, 200 to 1000
whole milliseconds by default, from a seed campy picks for each recording and
saves in sync.json. Wire it to an input of any recorder with its own clock (an
ephys or photometry system, a DAQ), then give this the recorder's rise times:

- a .npy file: one row per pulse, its rise time; or two columns, rise and fall;
- a .csv/.txt file: the same, one pulse per line (a header line is skipped);
- a .wav file whose samples carry the sync line in one bit (--wav-bit, 0 by
  default, of --wav-channel, 1 by default): an Avisoft UltraSoundGate keeps
  its digital inputs (DIN) in bit 0 of each 16-bit sample, so the sync line
  wired to DIN 1 is read from the audio file itself, to the sample;
- an Open Ephys GUI recording (a Record Node's folder, one of its recordings,
  its structure.oebin or a TTL folder): the TTL events of one line (--oe-line,
  1 by default: the Record Node's default sync line) of one stream (--oe-stream,
  part of its folder's name, when it has several), on that stream's own
  sample clock (campy/openephys.py).

Times are seconds, or samples with --sample-rate (a WAV's own rate is used).
Only the sync line's edges: pulses of the wrong width (with falls given) are
set aside as extra. A .wav or Open Ephys line is sampled: each edge shows at
its first sample on the new level, on average half a sample after the edge
itself. That rounding is taken off the fit and the frame times (ReadSync), never
off the pulses' own times, which stay as recorded. Edges given in seconds, or
as sample numbers with --sample-rate, are taken as given. How late the
recorder's own data sits in its file against its sync input is another matter,
not measured for any recorder and not in these times (data_delay_us: null).

What it does:
- works out every planned rise from the seed: board microseconds from the
  trigger's time 0, when its first frame period starts (frame k's trigger
  rises at k x period + period / 2; on a rig steered to lab time, whose
  sync.json says period_rule "exact", at exact times from k and the frame rate:
  FrameRule); with trigger.ino, each edge that it held back from a camera edge
  (Hold) where it was made;
- finds the board's clock rate first: any four gaps in a row (each one of 801
  values; more gaps of a narrower range) say where in the plan they are, read at rates within
  --max-rate-error of nominal (3% by default: a board run from a ceramic
  resonator, 0.5%, or an internal oscillator, 1-2%, as well as a crystal);
- fits recorder time = a + b x board time through every matched pulse: one
  line, or, when one line doesn't fit to --line-us (a clock whose rate wanders
  with temperature, as every clock's does a little), one line per --segment-s (30 s by default);
- reports the offset, the rate (ppm), the residuals, and every pulse missing
  from the recorder or extra on it.

Writes <edges>_syncmatch.csv (one row per pulse seen, missing or extra) and
<edges>_syncmatch.json (the fit and the counts); with --frames N, also
<edges>_frames.csv: each camera frame's trigger on the recorder's clock.
For an Open Ephys recording, <edges> is openephys_ttl<line> in the folder
given; when several of its streams have TTL events, the stream's name is
added, since each has a clock and results of its own.
"""

import argparse, csv, json, os, sys, wave

import numpy as np

from campy import strictjson

GAMMA = np.uint64(0x9E3779B97F4A7C15)
RUN = 4 # gaps in a row that place a stretch of pulses in the plan: of the default's 801 values (200 to 1000 ms) each (Window)
GAP_TOLERANCE_MS = 0.3 # how far from a whole millisecond a gap may read
RATE_STEP = 1e-4 # the rate search's step: 0.05 ms at most on a 1 s gap
CHUNK = 256 # rises searched together
SEGMENT_S = 30.0 # a line per this many board seconds, when one line does not fit
PLAN_PAST_S = 6 * 3600 # planned at first: the recorder's own length and this much more, as it may have started late
FURTHEST_S = 14 * 86400 # a recorder that isn't in that plan is looked for this far into the train (Match)
FURTHEST_PULSES = 6_100_000 # or as far as so many of the shortest gaps reach, if that is less: 14 days at 200 ms, 7 at 100
# Pulses outside the stretch that gaps place in the plan are this recording's when a run of them is off its planned ones by one
# amount (Ends): to this, or twice what the placed stretch itself scatters by, when a slow recorder's samples make that more
CLOSE_US = 300.0
WANDER_PPM, WANDER_US = 50.0, 10_000.0 # and one or two pulses on their own, to what a clock wanders in the hole before them, at most
BACK_S = 10.0 # a recorder whose pulses go back this far in the plan holds two recordings of one seed
# trigger.ino's hold: a sync edge due within GUARD us before a camera edge, or on it, waits until AFTER us after it
HOLD_GUARD_US = 50
HOLD_AFTER_US = 10
WAV_CHUNK_FRAMES = 1 << 22 # a WAV is read this many samples (per channel) at a time
# A sync edge's rounding, in samples: an input read once per sample shows the edge at the next sample, so half a sample
# late on average (ReadSync). Not the recorder's data's own delay against its sync input: NO_DATA_DELAY
EDGE_ROUNDING_SAMPLES = 0.5
SAID_ROUNDING = "half a sample: an input read once per sample shows an edge at the next sample"
SAID_NO_ROUNDING = "none taken off: edges given as times or sample numbers"
NO_DATA_DELAY = "how late the recorder's own data (sound, voltage) sits in its file against its sync input: not measured, and " \
	"nothing is taken off for it"


def SplitMix64(seed, j):
	"""The j-th numbers (array) of SplitMix64 from seed: as trigger.ino's (and chronic_timer.ino's) SplitMix64."""
	with np.errstate(over="ignore"):
		z = np.uint64(seed) + np.asarray(j, np.uint64) * GAMMA
		z = (z ^ (z >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
		z = (z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
		return z ^ (z >> np.uint64(31))


def Gaps(seed, min_gap_ms, max_gap_ms, count):
	"""The first count gaps, whole milliseconds: gap j (from 1) = min + SplitMix64(seed, j) % (max - min + 1)."""
	span = np.uint64(max_gap_ms - min_gap_ms + 1)
	return (SplitMix64(seed, np.arange(1, count + 1, dtype=np.uint64)) % span).astype(np.int64) + min_gap_ms


def PlannedRises(seed, min_gap_ms, max_gap_ms, until_us):
	"""Every sync rise up to until_us, as planned (before any hold): pulse k at the sum of gaps 1..k+1, in us."""
	count = int(until_us // (min_gap_ms * 1000)) + 2
	rises = np.cumsum(Gaps(seed, min_gap_ms, max_gap_ms, count)) * 1000
	return rises[rises <= until_us]


def Hold(t_us, period_us, guard_us=HOLD_GUARD_US, after_us=HOLD_AFTER_US):
	"""
	How long trigger.ino holds each sync edge planned at t_us (us from time 0):
	the camera edges are at 0 and period // 2 in each frame period, and an edge
	due within guard_us before one, or on it, waits until after_us after it.
	As the sketch's SyncHold.
	"""
	t = np.asarray(t_us, np.int64)
	period = int(period_us)
	half = period // 2
	wait = np.zeros(t.shape, np.int64)
	for _ in range(3):
		r = (t + wait) % period
		to_edge = np.where(r == 0, 0, np.where(r <= half, half - r, period - r))
		hit = to_edge <= guard_us
		if not hit.any():
			break
		wait = np.where(hit, wait + to_edge + after_us, wait)
	return wait


def SyncEdges(sync, until_us):
	"""
	(rises, falls): every sync pulse's edges up to until_us, board us from time 0,
	where the board made them. sync: sync.json's settings (seed, min_gap_ms,
	max_gap_ms, width_us; with the frame rule (FrameRule.Read: frame_period_us, or
	period_rule "exact"), the holds of a board that holds sync edges off camera edges).
	"""
	planned = PlannedRises(sync["seed"], sync["min_gap_ms"], sync["max_gap_ms"], until_us)
	falls = planned + int(sync["width_us"])
	rule = FrameRule.Read(sync)
	if rule is not None:
		guard, after = sync.get("hold_guard_us", HOLD_GUARD_US), sync.get("hold_after_us", HOLD_AFTER_US)
		return planned + rule.Hold(planned, guard, after), falls + rule.Hold(falls, guard, after)
	return planned, falls


def TriggerPeriodUs(frame_rate):
	"""trigger.ino's frame period for a frameRate: it keeps the whole frames per second, then 1e6 / that, in whole us."""
	fps = int(float(frame_rate))
	return int(1e6 / fps) if fps > 0 else None


# ------------------------------------------------------------------ when each camera frame rises

FLOOR, EXACT = "floor", "exact"
TICK_NS = 1000 # a board's timer tick: campy_outputs' and trigger.ino's 1 us


class FrameRule:
	"""
	When the trigger's frame k (k from 0) rises, in board time from the recording's time 0 (the board time sync.json
	and campy-syncmatch count from), by the trigger record's period_rule:

	  floor  (period_rule absent: every recording before the lab clock, and every rig not steered to it) one whole-us
	         period P = floor(1e6 / int(fps)) (TriggerPeriodUs): frame k at k x P + P // 2 us, the camera edges at
	         every multiple of P // 2 and P (trigger.ino's toggling timer). "60 fps" is 16,666 us, 59.9976 fps.
	  exact  (period_rule "exact": rigs steered to lab time) frame k planned at frame0_ns + floor(k x 1e9 x den / num)
	         ns, fps = num / den (a whole number, or a ratio as 60000/1001), computed from k each time and never by
	         adding periods; the board puts each at that floored to its tick (tick_ns, 1 us), so within a tick of
	         the plan and never drifting: at 60 fps the periods run 16,666 and 16,667 us.

	The record (sync.json, or campy-box's cameras.json) says which: period_rule "exact" with fps_num, fps_den (1 when
	absent), frame0_ns (frame 0's planned rise; 0 when absent) and tick_ns (1000 when absent), each a whole number
	(Whole); else frame_period_us, the floor rule's period. An exact record has no frame_period_us, so a campy from
	before it refuses the frame times rather than reading them by the floor rule.
	"""

	def __init__(self, rule=FLOOR, period_us=None, fps_num=None, fps_den=1, frame0_ns=0, tick_ns=TICK_NS):
		if rule == FLOOR:
			if not period_us or int(period_us) <= 0:
				raise ValueError("the floor rule needs a frame period (frame_period_us) above 0, not {!r}".format(
					period_us))
			self.period_us = int(period_us)
		elif rule == EXACT:
			if not fps_num or Whole("fps_num", fps_num) <= 0 or not fps_den or Whole("fps_den", fps_den) <= 0:
				raise ValueError("the exact rule needs fps_num and fps_den above 0, not {!r}/{!r}".format(fps_num,
					fps_den))
			if not tick_ns or Whole("tick_ns", tick_ns) <= 0:
				raise ValueError("tick_ns must be above 0, not {!r}".format(tick_ns))
			self.num, self.den = Whole("fps_num", fps_num), Whole("fps_den", fps_den)
			self.frame0_ns, self.tick_ns = Whole("frame0_ns", frame0_ns), Whole("tick_ns", tick_ns)
			# floor(k x 1e9 x den / num) as k x q + floor(k x r / num): whole numbers that fit 64 bits for any k a
			# recording reaches (k x 1e9 x den alone does not past ~9e9 / den frames)
			self.q, self.r = divmod(1_000_000_000 * self.den, self.num)
		else:
			raise ValueError("period_rule {!r}: {} or {}".format(rule, FLOOR, EXACT))
		self.rule = rule

	@classmethod
	def Floor(cls, period_us):
		return cls(FLOOR, period_us=period_us)

	@classmethod
	def Read(cls, record, period_key="frame_period_us"):
		"""
		The rule a trigger record states; None if it says nothing of the frames. period_key: where the floor rule's
		period is (sync.json's frame_period_us; campy-box's cameras.json has period_us).
		"""
		if not isinstance(record, dict):
			return None
		rule = record.get("period_rule", FLOOR)
		if rule == EXACT:
			num, den = record.get("fps_num"), record.get("fps_den", 1)
			fps = record.get("fps")
			if num is None and fps is not None:
				num, den = Ratio(fps)
			return cls(EXACT, fps_num=num, fps_den=den, frame0_ns=record.get("frame0_ns", 0),
				tick_ns=record.get("tick_ns", TICK_NS))
		if rule != FLOOR:
			raise ValueError("period_rule {!r} in the trigger record: this campy knows {} and {}; update campy".format(
				rule, FLOOR, EXACT))
		period = record.get(period_key)
		return cls.Floor(period) if period else None

	def Record(self):
		"""The rule's keys for a trigger record: the floor rule's are frame_period_us alone, as before it had a name."""
		if self.rule == FLOOR:
			return {"frame_period_us": self.period_us}
		return {"period_rule": EXACT, "fps_num": self.num, "fps_den": self.den, "frame0_ns": self.frame0_ns,
			"tick_ns": self.tick_ns}

	def Describe(self):
		if self.rule == FLOOR:
			return "frame k (from 0) at t0 + k * period_us + period_us // 2"
		return "frame k (from 0) planned at t0 + frame0_ns + floor(k * 1e9 * {} / {}) ns, made at that floored to " \
			"the board's {} ns tick".format(self.den, self.num, self.tick_ns)

	def PlanNs(self, k):
		"""Frame k's planned rise, board ns from time 0 (int64; k: whole numbers from 0)."""
		k = np.asarray(k, np.int64)
		if self.rule == FLOOR:
			return (k * self.period_us + self.period_us // 2) * 1000
		return self.frame0_ns + k * self.q + (k * self.r) // self.num

	def RiseUs(self, k):
		"""Frame k's rise where the board makes it, board us from time 0 (float64; whole us on a 1 us tick)."""
		k = np.asarray(k, np.int64)
		if self.rule == FLOOR:
			return (k * self.period_us + self.period_us // 2).astype(np.float64)
		return ((self.PlanNs(k) // self.tick_ns) * self.tick_ns).astype(np.float64) / 1000

	def MeanPeriodUs(self):
		return float(self.period_us) if self.rule == FLOOR else 1e6 * self.den / self.num

	def Hold(self, t_us, guard_us=HOLD_GUARD_US, after_us=HOLD_AFTER_US):
		"""
		How long a board that holds sync edges off camera edges (trigger.ino) holds each sync edge planned at t_us:
		one due within guard_us before a camera edge, or on it, waits until after_us after it. The floor rule's
		camera edges are Hold's (every P // 2); the exact rule's are each frame's rise and a fall halfway to the next,
		floored to the us.
		"""
		if self.rule == FLOOR:
			return Hold(t_us, self.period_us, guard_us, after_us)
		t = np.asarray(t_us, np.int64)
		wait = np.zeros(t.shape, np.int64)
		if not t.size:
			return wait
		top = int(t.max()) + 4 * (int(guard_us) + int(after_us)) + 2 * int(self.MeanPeriodUs()) + 2
		k = np.arange(0, int(np.ceil(top / self.MeanPeriodUs())) + 3, dtype=np.int64)
		rise = np.floor(self.RiseUs(k)).astype(np.int64)
		edges = np.sort(np.r_[rise, (rise[:-1] + rise[1:]) // 2])
		for _ in range(3):
			at = t + wait
			nxt = edges[np.clip(np.searchsorted(edges, at, "left"), 0, len(edges) - 1)]
			to_edge = nxt - at
			hit = (to_edge >= 0) & (to_edge <= guard_us)
			if not hit.any():
				break
			wait = np.where(hit, wait + to_edge + after_us, wait)
		return wait


def Ratio(fps):
	"""(num, den) of a frame rate given as a whole number, a "num/den" text or a float with a whole value."""
	if isinstance(fps, str) and "/" in fps:
		num, den = fps.split("/", 1)
		return int(num), int(den)
	value = float(fps)
	if not value.is_integer():
		raise ValueError("the exact rule takes fps as a whole number or num/den, not {!r}".format(fps))
	return int(value), 1


def Whole(key, value):
	"""
	An exact record's number (key: its name) as an int: a whole number, a float with a whole value (60.0, 1.5e9) or a
	text int() reads ("60"); anything else (true, null, 59.94, inf, NaN) is refused, never cut to a whole number.
	"""
	if not isinstance(value, bool):
		try:
			if isinstance(value, (int, str)) or float(value).is_integer():
				return int(value)
		except (TypeError, ValueError, OverflowError):
			pass
	raise ValueError("the exact rule takes {} as a whole number, not {!r}".format(key, value))


# ------------------------------------------------------------------ reading the recorder's edges

def ReadWavBit(path, channel=1, bit=0):
	"""
	(rises, falls, sample_rate): the sample numbers where one bit of one channel of a PCM .wav file goes from 0 to 1
	and back, read a piece at a time. Each fall belongs to the rise before it: a fall before the first rise (the
	file started in a pulse) and a rise with no fall (it ended in one) are left out.
	"""
	return _ReadWavBit(path, channel, bit)[:3]


def _ReadWavBit(path, channel, bit):
	"""ReadWavBit's, and how many samples the file holds. A copy cut short, which holds fewer than its header says, is refused."""
	try:
		f = wave.open(path, "rb")
	except (wave.Error, EOFError) as e:
		raise SystemExit("{}: not a WAV file this can read ({})".format(path, e))
	with f:
		channels, width, rate, total = f.getnchannels(), f.getsampwidth(), f.getframerate(), f.getnframes()
		if not 1 <= channel <= channels:
			raise SystemExit("{}: no channel {}: it has {}".format(path, channel, channels))
		if width < 2:
			raise SystemExit("{}: 8-bit samples: an UltraSoundGate keeps its digital inputs only in 16-bit "
				"recordings".format(path))
		if not 0 <= bit < 8 * width:
			raise SystemExit("{}: no bit {} in its {}-bit samples".format(path, bit, 8 * width))
		rises, falls, prev, at, changes = [], [], None, 0, 0
		while at < total:
			raw = np.frombuffer(f.readframes(WAV_CHUNK_FRAMES), np.uint8)
			n = len(raw) // (channels * width)
			if n == 0:
				break
			# PCM is little-endian: bit b of a sample is bit b % 8 of its byte b // 8
			level = (raw[:n * channels * width].reshape(n, channels, width)[:, channel - 1, bit // 8] >> (bit % 8)) & 1
			level = level.astype(np.int8)
			step = np.diff(level) if prev is None else np.diff(np.concatenate(([prev], level)))
			base = at + (1 if prev is None else 0)
			rises.append(np.flatnonzero(step == 1) + base)
			falls.append(np.flatnonzero(step == -1) + base)
			changes += len(rises[-1]) + len(falls[-1])
			prev, at = level[-1], at + n
	if at < total:
		raise SystemExit("{}: cut short: it holds {:.1f} s, and its header says {:.1f} s. Did a copy of it stop partway? Copy it "
			"again.".format(path, at / rate, total / rate))
	rises = np.concatenate(rises) if rises else np.zeros(0, np.int64)
	falls = np.concatenate(falls) if falls else np.zeros(0, np.int64)
	if len(falls) and (not len(rises) or falls[0] < rises[0]):
		falls = falls[1:]
	rises = rises[:len(falls)] if len(rises) > len(falls) else rises
	if not len(rises):
		said = "the file is empty" if prev is None else ("it is {} throughout".format(int(prev)) if not changes else
			"only a pulse cut by the file's start or end")
		raise SystemExit("{}: bit {} of channel {} has no whole pulse ({}). Is the sync line wired to that channel's "
			"digital input? An unwired UltraSoundGate DIN reads 1 throughout.".format(path, bit, channel, said))
	return rises, falls, rate, at


def ReadEdges(path, sample_rate=None, wav_channel=1, wav_bit=0, oe_line=1, oe_stream=None):
	"""(rises, falls or None), in seconds, sorted: from a .npy array, a csv/txt file, a .wav file's bit or an Open Ephys
	recording's TTL line (see the top of this file). A sampled line's edges are its first samples on the new level."""
	rises, falls = _Read(path, sample_rate, wav_channel, wav_bit, oe_line, oe_stream)[:2]
	return rises, falls


def ReadSync(path, sample_rate=None, wav_channel=1, wav_bit=0, oe_line=1, oe_stream=None):
	"""
	(rises, falls or None, recorder): ReadEdges's edges, as recorded, and what is known of the recorder:
	{"sample_rate_hz": its own rate (a .wav's, an Open Ephys stream's), else None; "edge_rounding_s": how late its samples
	show an edge on average, for Match to take off; "edge_rounding_from": where that comes from, in words; "data_delay_us":
	None, since no recorder's is measured (NO_DATA_DELAY); "span_s": when the recording started and ended, on the edges' own
	clock (s), or None where the file doesn't say (a list of edge times); "span_unread": why a file that says it can't be
	read (a copy cut short), or None; and for Open Ephys "stream"}. campy-syncmatch and
	campy-labsync both read a recorder here, so both take off the same rounding.

	A sampled line (a .wav's bit, an Open Ephys TTL line) is read once per sample, so it shows each edge at its first
	sample on the new level: the edge itself fell somewhere in the sample period before, half a sample earlier on average.
	Edges given in seconds, or as sample numbers with --sample-rate, get none: campy can't tell first samples from times
	already corrected.
	"""
	rises, falls, rate, stream, span, unread = _Read(path, sample_rate, wav_channel, wav_bit, oe_line, oe_stream)
	recorder = dict(sample_rate_hz=float(rate) if rate else None, edge_rounding_s=EDGE_ROUNDING_SAMPLES / float(rate) if
		rate else 0.0, edge_rounding_from=SAID_ROUNDING if rate else SAID_NO_ROUNDING, data_delay_us=None, span_s=span,
		span_unread=unread)
	if stream is not None:
		recorder["stream"] = stream
	return rises, falls, recorder


def _Read(path, sample_rate=None, wav_channel=1, wav_bit=0, oe_line=1, oe_stream=None):
	"""
	(rises, falls or None, the recorder's own sample rate or None, an Open Ephys stream's name or None, when it started
	and ended or None, why that can't be read or None).
	"""
	from campy import openephys
	if openephys.IsOpenEphys(path):
		rises, falls, info = openephys.ReadTtl(path, oe_line, oe_stream, sample_rate)
		return rises, falls, info["sample_rate"], info["stream"], info["span_s"], info["span_unread"]
	if path.lower().endswith(".wav"):
		rises, falls, rate, samples = _ReadWavBit(path, wav_channel, wav_bit)
		if sample_rate and float(sample_rate) != rate:
			raise SystemExit("{}: its samples are {:g} a second, not --sample-rate {:g}".format(path, rate, sample_rate))
		return rises / float(rate), falls / float(rate), rate, None, (0.0, samples / float(rate)), None
	if path.lower().endswith(".npy"):
		data = np.asarray(np.load(path), np.float64)
	else:
		rows = []
		with open(path, newline="") as f:
			sample = f.read(4096)
			f.seek(0)
			delimiter = "\t" if "\t" in sample else ("," if "," in sample else None)
			for line in f:
				cells = [c for c in (line.strip().split(delimiter) if delimiter else line.split()) if c.strip() != ""]
				if not cells:
					continue
				try:
					rows.append([float(c) for c in cells[:2]])
				except ValueError:
					if rows:
						raise SystemExit("{}: a line that isn't numbers after the first: {!r}".format(path, line.strip()))
		if not rows:
			raise SystemExit("{}: no edge times in it".format(path))
		width = min(len(r) for r in rows)
		data = np.array([r[:width] for r in rows], np.float64)
	if data.ndim == 1:
		rises, falls = data, None
	elif data.ndim == 2 and data.shape[1] >= 1:
		rises, falls = data[:, 0], (data[:, 1] if data.shape[1] >= 2 else None)
	else:
		raise SystemExit("{}: expected one column of rise times, or two (rise, fall)".format(path))
	if sample_rate:
		rises = rises / float(sample_rate)
		falls = None if falls is None else falls / float(sample_rate)
	order = np.argsort(rises, kind="stable")
	return rises[order], (None if falls is None else falls[order]), None, None, None, None


# ------------------------------------------------------------------ matching

def Window(min_ms, max_ms):
	"""
	How many gaps in a row place a stretch of pulses in the plan. RUN gaps of the default range have 801**4 values, which days
	of plan come nowhere near using up. Of a narrower range (syncGapMs), more are needed to say as much: four gaps of 200 to
	300 ms turn up in 7 hours of plan by chance at one rate or another, and placed a file hours off.
	"""
	run, values = RUN, max_ms - min_ms + 1
	while 1 < values and values ** run < 801 ** RUN:
		run += 1
	return run


def Keys(gaps, min_ms, max_ms, run=RUN):
	"""The plan's keys: key k encodes the run gaps from pulse k on (gaps[k+1..k+run], gaps[0] being pulse 0's), each less min_ms."""
	n = len(gaps) - run
	keys = np.zeros(max(n, 0), np.int64)
	for j in range(run - 1, -1, -1):
		keys = keys * (max_ms - min_ms + 1) + gaps[1 + j:1 + j + n] - min_ms
	order = np.argsort(keys, kind="stable")
	return keys[order], order


def SearchChunk(rises, keys, order, min_ms, max_ms, rates, run=RUN):
	"""
	Anchors in one stretch of rises: for each rate tried, the windows of run
	gaps that read as whole ms and match one place in the plan. Returns
	(rate index, first rise index, pulse) arrays.
	"""
	d = np.diff(rises) * 1000 # recorder ms
	if len(d) < run:
		return np.zeros(0, int), np.zeros(0, int), np.zeros(0, int)
	ms = d[None, :] / rates[:, None]
	whole = np.round(ms).astype(np.int64)
	usable = (np.abs(ms - whole) < GAP_TOLERANCE_MS) & (whole >= min_ms) & (whole <= max_ms)
	base = max_ms - min_ms + 1
	m = len(d) - run + 1
	key = np.zeros((len(rates), m), np.int64)
	ok = np.ones((len(rates), m), bool)
	for j in range(run - 1, -1, -1):
		key = key * base + np.where(usable[:, j:j + m], whole[:, j:j + m] - min_ms, 0)
		ok &= usable[:, j:j + m]
	ri, wi = np.nonzero(ok)
	k = key[ri, wi]
	lo, hi = np.searchsorted(keys, k, "left"), np.searchsorted(keys, k, "right")
	one = (hi - lo) == 1
	return ri[one], wi[one], order[lo[one]]


def Anchors(rises, planned_us, gaps, sync, max_rate_error, agree=1):
	"""
	(rise index, pulse) pairs that place the recorder's rises in the plan, and
	the rate the search found in each stretch (recorder s per board s). Each
	stretch tries the rate before it first (a clock's rate moves slowly), then
	every rate within max_rate_error. agree: how many windows must name one and
	the same stretch of the plan for it to count.
	"""
	min_ms, max_ms = int(sync["min_gap_ms"]), int(sync["max_gap_ms"])
	run = Window(min_ms, max_ms)
	if (max_ms - min_ms + 1) ** run >= 2 ** 62:
		raise SystemExit("max_gap_ms {} is too large to match on".format(max_ms))
	keys, order = Keys(gaps, min_ms, max_ms, run)
	steps = int(np.ceil(max_rate_error / RATE_STEP))
	every = 1 + RATE_STEP * np.arange(-steps, steps + 1)
	pairs, found_rates, last = [], [], None
	for start in range(0, max(len(rises) - run, 0), CHUNK - run):
		chunk = rises[start:start + CHUNK]
		for rates in ([last + RATE_STEP * np.arange(-10, 11)] if last else []) + [every]:
			ri, wi, k = SearchChunk(chunk, keys, order, min_ms, max_ms, rates, run)
			if len(ri) == 0:
				continue
			# The true rate gives the most windows; a window that matches by chance is a lone one
			counts = np.bincount(ri, minlength=len(rates))
			best = int(np.argmax(counts))
			if counts[best] < 2:
				continue
			rate = rates[best]
			near = np.abs(ri - best) <= 2
			w, kk = wi[near], k[near]
			# The true windows agree with each other: against the commonest pulse - rise step (no pulse missed in
			# between), each one's time from that one's is the rate times the plan's, to within the rate's step
			step = kk - w
			values, counts = np.unique(step, return_counts=True)
			ref = int(np.flatnonzero(step == values[np.argmax(counts)])[0])
			dt_plan = (planned_us[kk] - planned_us[kk[ref]]) / 1e6
			dt_rec = chunk[w] - chunk[w[ref]]
			keep = np.abs(dt_rec - rate * dt_plan) < 0.002 + 3 * RATE_STEP * np.abs(dt_plan)
			if len(np.unique(w[keep])) < agree: # one window is found at several rates side by side: it counts once
				continue
			for w, kk in zip(w[keep], kk[keep]):
				pairs += [(start + int(w) + j, int(kk) + j) for j in range(run + 1)]
			found_rates.append(float(rate))
			last = float(rate)
			break
	return sorted(set(pairs)), found_rates


class ClockMap:
	"""
	Recorder seconds = a + b x board seconds: one line, or one line per
	segment of board time (bounds: each segment's first board second).
	"""

	def __init__(self, lines, bounds):
		self.lines = lines # [(a, b)]
		self.bounds = np.asarray(bounds, np.float64) # board s where each line starts (the first is -inf)

	@staticmethod
	def Fit(board_s, rec_s, segment_s=None):
		board_s, rec_s = np.asarray(board_s, np.float64), np.asarray(rec_s, np.float64)
		if not segment_s:
			t0 = board_s.mean()
			b, a = np.polyfit(board_s - t0, rec_s, 1)
			return ClockMap([(a - b * t0, b)], [-np.inf])
		edges = np.arange(np.floor(board_s.min() / segment_s), np.floor(board_s.max() / segment_s) + 1) * segment_s
		lines, bounds = [], []
		for lo in edges:
			inside = (board_s >= lo) & (board_s < lo + segment_s)
			if inside.sum() < 3:
				continue # too few: the line before goes on through it
			t0 = board_s[inside].mean()
			b, a = np.polyfit(board_s[inside] - t0, rec_s[inside], 1)
			lines.append((a - b * t0, b))
			bounds.append(lo)
		if not lines:
			return ClockMap.Fit(board_s, rec_s)
		bounds[0] = -np.inf
		return ClockMap(lines, bounds)

	def Segment(self, board_s):
		return np.clip(np.searchsorted(self.bounds, board_s, "right") - 1, 0, len(self.lines) - 1)

	def ToRecorder(self, board_s):
		board_s = np.asarray(board_s, np.float64)
		i = self.Segment(board_s)
		a, b = np.array(self.lines).T
		return a[i] + b[i] * board_s

	def ToBoard(self, rec_s):
		rec_s = np.asarray(rec_s, np.float64)
		a, b = np.array(self.lines).T
		# Each segment's start on the recorder's clock
		starts = np.where(np.isinf(self.bounds), -np.inf, a + b * np.where(np.isinf(self.bounds), 0, self.bounds))
		i = np.clip(np.searchsorted(starts, rec_s, "right") - 1, 0, len(self.lines) - 1)
		return (rec_s - a[i]) / b[i]

	def Rate(self):
		"""The rate over the whole: recorder s per board s (the lines' rates, weighted alike)."""
		return float(np.mean([b for a, b in self.lines]))


def Nearest(planned, board):
	"""For each board time, the nearest planned time and how far from it; none planned: -1 and inf."""
	if not len(planned):
		return np.full(len(board), -1, np.int64), np.full(len(board), np.inf)
	if len(planned) == 1:
		return np.zeros(len(board), np.int64), board - planned[0]
	k = np.clip(np.searchsorted(planned, board), 1, len(planned) - 1)
	k = np.where(np.abs(planned[k - 1] - board) < np.abs(planned[k] - board), k - 1, k)
	return k, board - planned[k]


def StartsOver(rises, planned_us):
	"""
	Refuses (SystemExit) a file whose pulses (rises, in time order, and the planned time of each) go back in the plan: it holds
	two recordings of one seed, and nothing in it says which of them is this one.
	"""
	back = np.maximum.accumulate(planned_us) - planned_us
	if back.max() > BACK_S * 1e6:
		raise SystemExit("This sync line starts over in it, by {:.1f} s: two recordings with one sync seed (syncSeed set in the "
			"config) in one file, and nothing says which of them is this one. Cut the file between them, and match the part that is "
			"this recording's.".format(rises[np.argmax(back > BACK_S * 1e6)]))


def Between(placed_us, placed_s, rises):
	"""
	About where in board time (us) each rise is, from the few that gaps placed (at placed_us, their rises placed_s): straight
	from each stretch of them to the next, and on past the ends at the rate of them all. For a slow recorder: its samples put
	each edge up to a ms or two off, so a stretch of six gaps hardly ever reads as whole ms, and a line through one alone is
	tens of ms off half a minute on.
	"""
	placed_s, first = np.unique(placed_s, return_index=True)
	placed_us = placed_us[first].astype(np.float64)
	slope = np.polyfit(placed_s - placed_s[0], placed_us - placed_us[0], 1)[0]
	cut = np.flatnonzero(np.diff(placed_s) > SEGMENT_S / 10) + 1
	s, us = (np.array([part.mean() for part in np.split(x, cut)]) for x in (placed_s, placed_us))
	return np.interp(rises, s, us) + slope * (np.minimum(rises - s[0], 0) + np.maximum(rises - s[-1], 0))


def Ends(ok, off_us, rises, first, last, max_gap_s):
	"""
	ok (which rises are near a planned pulse), less another recording's. A recorder left running takes the next recording's
	pulses too, and before its start the last one's: one in six of those is within 50 ms of some planned pulse, by chance.
	This recording's are all off theirs by one amount. So of the rises outside the stretch that gaps placed (first to last:
	Anchors) and what goes straight on from it, each run, with no gap longer than the plan's, counts when most of it is off by
	the same; one or two rises on their own, when that is about what the run before them was off by (a clock wanders: WANDER_PPM
	of the time between them). off_us: how far each rise is from its planned pulse.
	"""
	ok = ok.copy()
	placed = np.arange(first, last + 1)[ok[first:last + 1]]
	close = max(CLOSE_US, 2 * float(np.percentile(np.abs(off_us[placed]), 95))) if len(placed) else CLOSE_US
	for side, edge in ((np.arange(first - 1, -1, -1), first), (np.arange(last + 1, len(ok)), last)):
		if not len(side):
			continue
		apart = np.abs(np.diff(rises[np.r_[edge, side]])) > 1.5 * max_gap_s # side[i] is that far from the rise before it
		near = placed[:5] if edge == first else placed[-5:]
		off, at = float(np.median(off_us[near])) if len(near) else 0.0, rises[edge]
		for run in np.split(side, np.flatnonzero(apart[1:]) + 1):
			if run[0] != side[0] or apart[0]:
				by, to = (float(np.median(off_us[run])), close) if len(run) > 2 else (off, close + min(WANDER_US, WANDER_PPM * abs(
					rises[run[0]] - at)))
				if 2 * (np.abs(off_us[run] - by) <= to).sum() <= len(run):
					ok[run] = False
					continue
			if ok[run].any():
				off, at = float(np.median(off_us[run[ok[run]]])), rises[run[-1]]
	return ok


def Match(rises_s, sync, falls_s=None, max_rate_error=0.03, segment_s=None, line_us=None, until_s=None, rounding_s=0.0):
	"""
	The recorder's rises (seconds) matched to the board's plan. segment_s: None
	= one line if it fits to line_us (default 100 us), else SEGMENT_S segments; 0 =
	one line always; a number = segments that long. Returns a dict: the map
	(ClockMap), "pulse" (each rise's planned pulse, -1 for none), "good" (rises
	of the right width), the planned rises (board us), and the summary numbers.
	rounding_s: how late the recorder's samples show an edge (ReadSync's edge_rounding_s):
	the map is from board time to when the edge itself fell on the recorder's
	clock, so the residuals are of rises_s less rounding_s. until_s: how far into
	the train to plan. By default as far as the recorder's pulses go: its own
	length and PLAN_PAST_S more, and further when it started later than that (one
	of the later files of a long recording), up to FURTHEST_S into the train (FURTHEST_PULSES).
	"""
	rises = np.asarray(rises_s, np.float64) - rounding_s
	falls_s = None if falls_s is None else np.asarray(falls_s, np.float64) - rounding_s
	width_us = float(sync["width_us"])
	if falls_s is not None:
		width = (np.asarray(falls_s, np.float64) - rises) * 1e6
		good = (width > 0.5 * width_us) & (width < 1.5 * width_us)
	else:
		good = np.ones(len(rises), bool)
	use = np.flatnonzero(good)

	furthest_us = min(FURTHEST_S * 1e6, FURTHEST_PULSES * sync["min_gap_ms"] * 1000)

	def Place(planned, agree=1, of=None):
		gaps = Gaps(sync["seed"], sync["min_gap_ms"], sync["max_gap_ms"], len(planned)) # gaps[k]: the one that ends at pulse k
		return Anchors(rises[use] if of is None else of, planned, gaps, sync, max_rate_error, agree)

	def Reach(planned, pairs, rates): # about when the recorder's last pulse fell, board us, and a second more
		i, k = pairs[0]
		return planned[k] + (rises[use[-1]] - rises[use[i]]) / rates[0] * (1 + 10 * RATE_STEP) * 1e6 + 1e6

	said = sync.get("ends_us") or (None if until_s is None else until_s * 1e6)
	span = (rises[-1] - rises[0]) if len(rises) else 0
	until_us = said or (span * (1 + max_rate_error) + PLAN_PAST_S) * 1e6
	planned, _ = SyncEdges(sync, until_us)
	pairs, rates = Place(planned)
	if not said:
		at = planned
		if not pairs: # nowhere in it. So far on, chance alone can place a window or two: three must agree
			at = PlannedRises(sync["seed"], sync["min_gap_ms"], sync["max_gap_ms"], furthest_us)
			pairs, rates = Place(at, agree=3)
		needed = Reach(at, pairs, rates) if pairs else 0
		if needed > until_us: # the plan ended before the recorder's pulses did
			planned, _ = SyncEdges(sync, needed)
			pairs, rates = Place(planned)
	run = Window(int(sync["min_gap_ms"]), int(sync["max_gap_ms"]))
	if len(pairs) < run + 1:
		raise SystemExit("Too few sync pulses to match: no stretch of {} gaps in a row fits the plan at any rate within "
			"{:g}%. Is this the sync line, and is that its sync.json (seed {})?".format(run, max_rate_error * 100,
			sync["seed"]))
	idx = np.array([use[i] for i, k in pairs])
	pk = np.array([k for i, k in pairs])
	first, last = pairs[0][0], pairs[-1][0] # of the rises used, the ones at either end that gaps placed
	StartsOver(rises[idx], planned[pk])
	tol_us = sync["min_gap_ms"] * 1000 / 4
	line_us = 100.0 if line_us is None else float(line_us)

	def Fits(board_s, rec_s):
		# One line where it fits to line_us (or segment_s is 0), else segments
		if segment_s == 0:
			return None
		if segment_s:
			return float(segment_s)
		line = ClockMap.Fit(board_s, rec_s)
		return None if np.abs(rec_s - line.ToRecorder(board_s)).max() * 1e6 <= line_us else SEGMENT_S

	seg = Fits(planned[pk] / 1e6, rises[idx])
	cmap = ClockMap.Fit(planned[pk] / 1e6, rises[idx], seg)
	for round_ in range(4):
		board = cmap.ToBoard(rises[use]) * 1e6
		# Few placed, of the stretch they span: too few in most segments for a line of their own. Not of the whole file: a longer
		# next recording's pulses in it would count against this one's
		if round_ == 0 and 2 * len(np.unique(idx)) < last - first + 1:
			board = Between(planned[pk], rises[idx], rises[use])
		k, d = Nearest(planned, board)
		ok = Ends(np.abs(d) < tol_us, d, rises[use], first, last, sync["max_gap_ms"] / 1000)
		pulse = np.where(ok, k, -1)
		# Two rises on one planned pulse: the nearer one is it
		best = {}
		for i in np.flatnonzero(ok):
			if pulse[i] in best and abs(d[best[pulse[i]]]) <= abs(d[i]):
				pulse[i] = -1
				continue
			if pulse[i] in best:
				pulse[best[pulse[i]]] = -1
			best[pulse[i]] = i
		m = pulse >= 0
		if m.sum() <= run:
			raise SystemExit("Too few sync pulses to match: only {} of its {} fit the plan (seed {}).".format(int(m.sum()), len(use),
				sync["seed"]))
		board_s, rec_s = planned[pulse[m]] / 1e6, rises[use][m]
		if round_ == 0:
			seg = Fits(board_s, rec_s)
		cmap = ClockMap.Fit(board_s, rec_s, seg)
	left = use[pulse < 0]
	if len(left) > 2 * run: # more on the line than this recording's. This train again, from further on or from its start?
		whole = planned if said else PlannedRises(sync["seed"], sync["min_gap_ms"], sync["max_gap_ms"], furthest_us)
		again, _ = Place(whole, agree=3, of=rises[left])
		if again:
			at = np.r_[rises[use][m], rises[left][[i for i, _ in again]]]
			order = np.argsort(at, kind="stable")
			StartsOver(at[order], np.r_[planned[pulse[m]], whole[[k for _, k in again]]][order])
	mode = "line" if seg is None else "segments"
	all_pulse = np.full(len(rises), -1, np.int64)
	all_pulse[use] = pulse
	matched = all_pulse >= 0
	residual = np.full(len(rises), np.nan)
	residual[matched] = (rises[matched] - cmap.ToRecorder(planned[all_pulse[matched]] / 1e6)) * 1e6
	# Planned pulses within the recorder's stretch of the train that it doesn't have
	lo_b, hi_b = cmap.ToBoard(rises[matched][[0, -1]]) * 1e6
	inside = np.flatnonzero((planned > lo_b + tol_us) & (planned < hi_b - tol_us))
	missing = np.setdiff1d(inside, all_pulse[matched])
	rate = cmap.Rate()
	return dict(map=cmap, pulse=all_pulse, good=good, residual_us=residual, planned_us=planned, missing=missing,
		mode=mode, segment_s=seg, rates_found=rates,
		offset_s=float(cmap.ToRecorder(0.0)), rate=rate, drift_ppm=(rate - 1) * 1e6, rounding_s=float(rounding_s))


def FrameTimes(result, rule, frames):
	"""
	Each camera frame's trigger rise (k from 0) on the recorder's clock: (board us, recorder s). rule: a FrameRule,
	or the floor rule's period in us (board time k x period + period // 2).
	"""
	if not isinstance(rule, FrameRule):
		rule = FrameRule.Floor(rule)
	k = np.arange(frames, dtype=np.int64)
	board_us = rule.RiseUs(k)
	if rule.rule == FLOOR:
		board_us = board_us.astype(np.int64) # whole us, as before the rule had a name
	return board_us, result["map"].ToRecorder(board_us / 1e6)


# ------------------------------------------------------------------ the command

def Rows(rises, falls, result):
	"""One row per pulse, at the time it was recorded; a missing one, at the time the recorder would have shown it."""
	planned, pulse, residual = result["planned_us"], result["pulse"], result["residual_us"]
	cmap = result["map"]
	rows = []
	for i in range(len(rises)):
		row = dict(recorder_s=round(float(rises[i]), 7),
			width_ms=round(float(falls[i] - rises[i]) * 1000, 3) if falls is not None else "")
		if pulse[i] >= 0:
			row.update(pulse=int(pulse[i]), board_s=round(planned[pulse[i]] / 1e6, 6), residual_us=round(float(residual[i]), 1))
		else:
			row["note"] = "extra: {}".format("a pulse the board didn't plan" if result["good"][i] else "not the sync pulse's width")
		rows.append(row)
	for j in result["missing"]:
		rows.append(dict(recorder_s=round(float(cmap.ToRecorder(planned[j] / 1e6)) + result["rounding_s"], 7), pulse=int(j),
			board_s=round(planned[j] / 1e6, 6), note="missing: planned, not on the recorder"))
	rows.sort(key=lambda r: r["recorder_s"])
	return rows


def Run(argv=None):
	"""The command's work: (summary, rows). Main is the console script."""
	parser = argparse.ArgumentParser(prog="campy-syncmatch", description=__doc__.split("\n\n")[0].strip(),
		epilog=__doc__.split("\n\n", 1)[1], formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument("edges", help="the recorder's sync rises: .npy, or .csv/.txt (rise[, fall] per line), a .wav "
		"file with the sync line in one bit of its samples, or an Open Ephys recording (its folder or structure.oebin)")
	parser.add_argument("--sync", required=True, help="the recording's sync.json (or the ChronicRecord Pico's sync_*.json)")
	parser.add_argument("--sample-rate", type=float, help="the edges are sample numbers at this many per second")
	parser.add_argument("--max-rate-error", type=float, default=0.03,
		help="how far the board's clock (against the recorder's) may be from nominal, as a fraction (default 0.03)")
	parser.add_argument("--segment-s", type=float, default=None,
		help="one line per this many seconds of board time; 0: one line for all (default: one line if it fits to "
		"--line-us, else 30)")
	parser.add_argument("--line-us", type=float, default=100, help="how close one line must fit (default 100 us)")
	parser.add_argument("--until-s", type=float, help="how far into the board's train to plan (default: as far as the "
		"edges go; a recorder that started more than {:g} days after the trigger needs it, fewer with sync gaps under 200 "
		"ms)".format(FURTHEST_S / 86400))
	parser.add_argument("--frames", type=int, help="also write the first N camera frames' trigger times on the recorder's clock")
	parser.add_argument("--out", help="where the files go, and their name's start (default: next to the edges file)")
	parser.add_argument("--wav-channel", type=int, default=1, help="a .wav file's channel with the sync line (default 1)")
	parser.add_argument("--wav-bit", type=int, default=0, help="the bit of its samples with the sync line (default 0, "
		"where an Avisoft UltraSoundGate keeps the channel's digital input)")
	parser.add_argument("--oe-line", type=int, default=1, help="an Open Ephys recording's TTL line with the sync line "
		"(default 1, the Record Node's default sync line)")
	parser.add_argument("--oe-stream", help="an Open Ephys recording's stream, when it has several: part of its folder's "
		"name (e.g. \"Rhythm Data\", \"ProbeA-AP\")")
	args = parser.parse_args(argv)
	from campy import openephys
	with open(args.sync) as f:
		sync = json.load(f)
	if "sync" in sync and isinstance(sync["sync"], dict): # a trigger.json-style record holding it
		sync = sync["sync"]
	rises, falls, recorder = ReadSync(args.edges, args.sample_rate, args.wav_channel, args.wav_bit, args.oe_line,
		args.oe_stream)
	rounding_s = recorder["edge_rounding_s"]
	result = Match(rises, sync, falls, args.max_rate_error, args.segment_s, args.line_us, args.until_s, rounding_s)
	rows = Rows(rises, falls, result)
	res = result["residual_us"][result["pulse"] >= 0]
	extra = int((result["pulse"] < 0).sum())
	summary = dict(edges=os.path.abspath(args.edges), sync_file=os.path.abspath(args.sync), seed=sync["seed"],
		rises=len(rises), matched=int((result["pulse"] >= 0).sum()), missing=int(len(result["missing"])), extra=extra,
		fit=result["mode"], segment_s=result["segment_s"], recorder_s_at_board_0=result["offset_s"],
		recorder_s_per_board_s=result["rate"], drift_ppm=result["drift_ppm"],
		residual_us_max=float(np.abs(res).max()), residual_us_rms=float(np.sqrt((res ** 2).mean())),
		sample_rate_hz=recorder["sample_rate_hz"], edge_rounding_us=round(rounding_s * 1e6, 3),
		edge_rounding_from=recorder["edge_rounding_from"], data_delay_us=recorder["data_delay_us"], data_delay=NO_DATA_DELAY,
		lines=[dict(from_board_s=None if np.isinf(lo) else float(lo), a=a, b=b)
			for (a, b), lo in zip(result["map"].lines, result["map"].bounds)])
	print("{} rises, {} matched to the board's plan (seed {}), {} missing, {} extra.".format(len(rises), summary["matched"],
		sync["seed"], summary["missing"], extra))
	if rounding_s:
		print("Taken off the fit and the frame times: {:.1f} us, the sync edges' rounding ({}). The pulses' own times stay as "
			"recorded.".format(rounding_s * 1e6, recorder["edge_rounding_from"]))
	print("Not in these times: {}.".format(NO_DATA_DELAY))
	print("Board time 0 is recorder time {:.6f} s.".format(result["offset_s"]))
	print("The recorder counts {:.9f} s per second of the board's clock: {:+.1f} ppm ({:+.1f} ms an hour).".format(
		result["rate"], result["drift_ppm"], result["drift_ppm"] * 3.6))
	if abs(result["drift_ppm"]) > 300:
		print("That is more than a crystal's error: the board (or the recorder) likely runs from a ceramic resonator or "
			"an internal oscillator. The match still holds; its camera frame rate is off by as much.")
	print("Fit: {}; residuals {:.1f} us at most, {:.1f} us rms.".format(
		"one line" if result["mode"] == "line" else "{} lines, one per {:g} s".format(len(result["map"].lines),
		result["segment_s"]), summary["residual_us_max"], summary["residual_us_rms"]))
	for row in [r for r in rows if "note" in r][:20]:
		print("  {:.6f} s: {}".format(row["recorder_s"], row["note"]))
	stem = os.path.splitext(args.edges)[0]
	if openephys.IsOpenEphys(args.edges): # in the folder given (or structure.oebin's): openephys_ttl<line>_...
		recording, _, stream, _ = openephys.Pick(args.edges, args.oe_stream)
		summary.update(stream=stream, line=args.oe_line)
		where = args.edges if os.path.isdir(args.edges) else os.path.dirname(os.path.abspath(args.edges))
		stem = os.path.join(where, "openephys_ttl{}".format(args.oe_line))
		if len({name for _, name, _ in openephys.TtlFolders(recording)}) > 1: # a second stream's run wrote over the first's
			stem += "_" + stream
	stem = args.out or stem
	with open(stem + "_syncmatch.csv", "w", newline="") as f:
		w = csv.DictWriter(f, fieldnames=["recorder_s", "width_ms", "pulse", "board_s", "residual_us", "note"])
		w.writeheader()
		w.writerows(rows)
	if args.frames:
		try:
			rule = FrameRule.Read(sync)
		except ValueError as e:
			raise SystemExit("--frames: {}".format(e))
		if rule is None:
			raise SystemExit("--frames needs the trigger's frame period (frame_period_us in campy's sync.json, or "
				"period_rule exact with its rate)")
		board_us, rec = FrameTimes(result, rule, args.frames)
		with open(stem + "_frames.csv", "w", newline="") as f:
			w = csv.writer(f)
			w.writerow(["frame", "board_s", "recorder_s"])
			for k in range(args.frames):
				w.writerow([k, round(board_us[k] / 1e6, 6), round(float(rec[k]), 7)])
	with open(stem + "_syncmatch.json", "w") as f:
		strictjson.dump(summary, f, indent=1)
	print("Written to {}_syncmatch.csv and .json{}".format(stem, ", and _frames.csv" if args.frames else ""))
	return summary, rows


def Main(argv=None):
	"""campy-syncmatch: exit status 0 once matched (a failed match exits with its reason). The console script exits
	with what this returns, so it must be a status: Run's results there printed as an error, with status 1."""
	Run(argv)
	return 0


if __name__ == "__main__":
	sys.exit(Main())
