"""
campy-live-view's audio section (u): each microphone's level and a scrolling
spectrogram of the ultrasonic band, while the recording's audio is written.

The audio is Avisoft RECORDER USGH's (campy/avisoft.py), which campy-session
starts with the cameras when the config has an avisoft: section: it writes
<recording>/audio/ch1/*.wav, ch2/*.wav, ... (one folder per channel, 16-bit at
250 kHz on the 416H) as it records. RECORDER lets no other program read a
file while it writes it (a sharing violation, whatever the way of opening it:
Dell Pro Tower Plus, 10 December 2026). With avisoft.ring, it also writes
the audio as it comes into its ring buffer, <recording>/audio/ring.wav, which
it does let be read: one fixed-size .wav file of every channel (about 4 s),
written round and round, with its write pointer in a chunk after the samples
(RingTail). While that file is there, this reads it: every channel's samples
since the last look, from the one file. RECORDER moves the pointer every
8,192 samples (33 ms at 250 kHz). On a Dell Pro Tower Plus with a 416H (14
December 2026, 8 cameras and live 3D, two 20-minute recordings), a reader
polling it every 5 or 10 ms had each sync pulse 42 ms after it happened
(median; 72 ms for 99 in 100, 90 ms at most) and was never refused the file.
Without a ring buffer, each channel's newest .wav file is read as it grows,
when it can be (another program's, or one RECORDER has closed). This looks
in a thread of its own (Section), every 10 ms (EVERY_S, on a fixed beat),
and draws the section's picture there when new sound comes: the window's
drawing thread only puts each channel's strip in it where the strip is at
that moment (a copy of the picture and a slice or two of the strip's
pixels), so the cameras' view and its timing are not held up by it.

The strip moves on evenly, as the cameras do (Pace, Tape). Drawn up to the
newest sound read, as it was until December 2026, it jumped a step at a
time: a look brought 0, 33 or 66 ms of new sound (RECORDER's steps), a look
came every 63-65 ms (50 ms, and the look's 13-15 ms), and Qt showed the
newest picture on a 50 ms timer of its own, so the owner saw it "quite
choppy, compared to the cameras and tracking" (Dell Pro Tower Plus, 18
December 2026). Now each pixel of a channel's strip is a fixed stretch of its
sound, drawn once, and the strip's right edge is at the clock less a lag: the
longest the section waited for new sound over the last 3 s, so the sound
there has almost always come. Qt shows the strip with each of the cameras'
results (LUC3D-LIVE's luc3d_live/liveviewqt.py), so it moves as far as the time between them,
a whole pixel at a time. It never goes past the newest sound drawn (late
sound: it waits there) nor back. The lag holds the strip a steady distance
behind the newest sound read (about one of RECORDER's steps, and how late
they come), rather than between 0 and 0.1 s and more behind it.

For each channel, a row:
- its level: a bar from -90 to 0 dBFS, the RMS over the last 0.1 s (a full
  scale sine is -3 dBFS), with a tick at the peak of the last 2 s, and CLIP
  in red while a sample at full scale came within the last 3 s;
- its spectrogram: the last --audio-seconds (5) across, a column every
  10 ms (the mean power of 512-point Hann windows, half overlapped: 488 Hz
  bins at 250 kHz), from --audio-khz's low (20 kHz) at the bottom to its high
  (125 kHz, or the file's Nyquist) at the top; the colour is the dB above
  the channel's floor (its median over the picture, followed over about
  0.25 s), black at the floor, white --audio-range-db (30) above it.

Bit 0 of each 16-bit sample is set to 0 before any of this: on the 416H the
sync channel's bit 0 is its digital input (DIN), the trigger's pulses, not
sound (campy/post.py's audio step reads it from the files themselves).

A .wav file being written: RECORDER USGH writes the samples from byte 44
on, and only on closing the file its own chunks after them (958 bytes on
2026-12-10's files) and the 44-byte header, zeros until then (a RECORDER
killed on 26 December 2026 left them: campy/avisoft.py, MendWavs). Its RIFF
size is then the file's length less 8; another program may write a header
first and its sizes last. So the header's data size is used only when
its RIFF size says the file's whole length (closed, or a header kept up to
date as it is written); otherwise the samples are read by the file's length
(taken from the open file, not the folder's listing, which may lag on
NTFS). The closing chunk is never read as sound, but for a look between
RECORDER adding it and writing the header's sizes, if it does them in that
order (2 ms of a 5 s picture, once a file). Each look opens the file for reading and closes it again (Python's open
shares reading and writing on Windows), and reads only what it gained: on
first sight of a file, its last --audio-seconds.

RECORDER USGH 4.4.2.36's ring.wav: a 44-byte header; the data chunk, whose
size is the bytes written so far in the first lap and the ring's size after
(4,194,304: 1,048,576 frames of two 16-bit channels); then RECORDER's TIME
chunk and a RING chunk of four sub-chunks, each a tag, its size (4) and its
value: last (the write pointer, bytes from the first sample), loop (how many
times round), offs (where the samples start: the data chunk's) and size (the
ring's bytes). Each look reads from where the last one stopped to loop x size
+ last, wrapping round at the ring's end; at most three quarters of the ring
at once (RING_MOST: RECORDER may be writing over the oldest), so a view held
up longer goes on from there (counted: skipped). RECORDER moves the pointer's
two values one after the other, and a test reader once found the new last
with the old loop, a whole ring back, as the pointer passed the ring's end
(Dell Pro Tower Plus, 15 December 2026). So a pointer that seems to have gone
back, or on by more than half the ring, and the first look's, is read again
1 ms later, up to 5 times, until two reads agree, the second the same or a
little on (counted: torn, when the first read wasn't one of them); when none
agree, that look reads nothing (counted: unsure) and the next tries again.
The channels are named as RECORDER's folders are (ch1, ch2...).

When there is nothing to show, the section says why, and never stops the
view: no recording's folder yet (the cameras' feeds say it once campy
records; --audio-folder names one), a recording with no audio folder (its
config has no avisoft: section), no .wav file in it yet, a ring buffer
RECORDER hasn't written yet (avisoft.ring), a file RECORDER won't let be
read (its ring buffer off), a file that cannot be read (said with the
error), and no new samples for 2 s.
"""

import json, os, struct, threading, time
from collections import deque

import numpy as np
import cv2

FOLDER = "audio" # in the recording's folder (avisoft.FOLDER)
BAND_KHZ = (20.0, 125.0)
SECONDS = 5.0 # the spectrogram's length
RANGE_DB = 30.0 # the colours' range above the floor
NFFT = 512 # samples a window
COLUMN_S = 0.01 # a spectrogram column
LEVEL_S = 0.1 # the level's RMS: over this long
PEAK_HOLD_S = 2.0
CLIP_HOLD_S = 3.0
CLIP = 0.999 # of full scale
METER_DB = (-90.0, 0.0)
STALLED_S = 2.0 # said when no new samples came for this long
LOOK_EVERY_S = 1.0 # the folder is listed again this often (for a new file, or channel), and avisoft.json read
RING_WAV = "ring.wav" # RECORDER's ring buffer, in the audio folder (avisoft.RING_WAV)
RING_TAGS = (b"last", b"loop", b"offs", b"size") # its RING chunk's sub-chunks
RING_MOST = 0.75 # of the ring: read at most this much at once (older, RECORDER may be writing over)
RING_AGAIN_S = 0.001 # a pointer that seems to have gone back, or on by over half the ring, is read again after this
RING_TRIES = 5 # this many times at most, until two reads agree
RECORD = "avisoft.json" # in the audio folder (avisoft.RECORD)
EVERY_S = 0.01 # the thread looks for new sound this often (on a fixed beat)
HEADER_BYTES = 1 << 16 # a .wav file's chunks before its samples are within this
FLOOR_S = 0.25 # the colours' floor follows the picture's median over about this long
FLOOR_EVERY_S = 0.1 # the median, taken again this often
FLOOR_STEP_DB = 0.5 # a strip's pixels coloured again when the floor has moved this far (else only its new ones)
LAG_WINDOW_S = 3.0 # the strip's lag: the longest the section waited for new sound over this long (Pace)
LAG_ABOVE_S = 0.1 # but at most this much more than the median wait (a hiccup doesn't hold the strip back long)
LAG_MARGIN_S = 0.004 # and this much more
LAG_START_S = 0.07 # the lag before any wait is measured: two of RECORDER's 33 ms steps
LAG_SLEW = 0.05 # the lag changes by at most this many seconds a second (the strip 5% slower or faster)
LAG_JUMP_S = 0.25 # a lag this far from what it should be goes to it at once (sound skipped, or a long hiccup)
TAPE_EXTRA_S = 1.0 # the strip's pixels kept beyond the seconds it shows (its lag)
DRAW_EVERY_S = 0.1 # the levels' part is drawn again at least this often (with no new sound: its count)
ROW_H = 84 # px: each channel's row, in a window
TITLE_H = 22 # px: the line above the rows
LEFT = 178 # px: the level's part of a row, left of the spectrogram
BACK = (18, 18, 18) # BGR
TEXT = (230, 230, 230)
DIM = (150, 150, 150)
WARN = (40, 40, 255)
FINE = (90, 200, 90)
FAIR = (0, 200, 230)
FONT = cv2.FONT_HERSHEY_SIMPLEX


def Now():
	"""The section's clock: time.perf_counter. Not time.monotonic, which on Windows before Python 3.13 moves on
	only every 15.6 ms (GetTickCount64, as on the Dell Pro Tower Plus's Python 3.12, 18 December 2026): a strip
	placed by it would move 15.6 or 31.2 ms of sound at a time, not as far as the time between pictures."""
	return time.perf_counter()


class WavError(Exception):
	pass


def Header(data):
	"""
	A .wav file's format, from its first bytes: {rate, channels, bits, kind
	(1 PCM, 3 float), block (bytes a frame), offset (of the samples), size
	(the header's data size), size_at (where it is)}, or None when the
	file is too short yet to tell. WavError when it is not one this reads.
	"""
	if len(data) < 12:
		return None
	if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
		raise WavError("not a .wav file (no RIFF WAVE header)")
	at, fmt = 12, None
	while True:
		if at + 8 > len(data):
			if len(data) >= HEADER_BYTES:
				raise WavError("no data chunk in its first {} bytes".format(HEADER_BYTES))
			return None
		cid, size = data[at:at + 4], struct.unpack("<I", data[at + 4:at + 8])[0]
		if cid == b"fmt ":
			if at + 8 + 16 > len(data):
				return None
			kind, channels, rate, _, block, bits = struct.unpack("<HHIIHH", data[at + 8:at + 24])
			if kind == 0xFFFE and size >= 40 and at + 8 + 40 <= len(data): # WAVE_FORMAT_EXTENSIBLE: its sub-format
				kind = struct.unpack("<H", data[at + 32:at + 34])[0]
			fmt = dict(rate=rate, channels=channels, bits=bits, kind=kind, block=block)
		elif cid == b"data":
			if fmt is None:
				raise WavError("its data chunk comes before its fmt chunk")
			if (fmt["kind"], fmt["bits"]) not in ((1, 8), (1, 16), (1, 24), (1, 32), (3, 32), (3, 64)) or \
					fmt["channels"] < 1 or fmt["rate"] < 1 or fmt["block"] != fmt["channels"] * fmt["bits"] // 8:
				raise WavError("a format this does not read: {kind} (1 PCM, 3 float), {bits} bits, {channels} channels, "
					"{block} bytes a frame".format(**fmt))
			return dict(fmt, offset=at + 8, size=size, size_at=at + 4)
		at += 8 + size + (size & 1)


def Decode(raw, fmt):
	"""Samples (frames, channels) as float32 in [-1, 1), bit 0 of 16-bit ones set to 0 (the 416H's DIN)."""
	kind, bits, channels = fmt["kind"], fmt["bits"], fmt["channels"]
	if kind == 3:
		x = np.frombuffer(raw, "<f{}".format(bits // 8)).astype(np.float32)
	elif bits == 8:
		x = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128
	elif bits == 16:
		x = (np.frombuffer(raw, "<i2") & ~1).astype(np.float32) / 32768
	elif bits == 24:
		b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
		x = ((b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)) << 8 >> 8).astype(np.float32) / (1 << 23)
	else:
		x = np.frombuffer(raw, "<i4").astype(np.float32) / (1 << 31)
	return x.reshape(-1, channels)


class WavTail:
	"""
	A .wav file that may still be being written: Read gives the samples it
	has gained since the last Read (on the first, its last back_s).
	"""

	def __init__(self, path, start=False):
		self.path = path
		self.fmt = None
		self.pos = 0 if start else None # bytes of samples read; None: on first sight, only its last back_s
		self.length = None # the file's, at the last look
		self.grewAt = None # when its length last changed (Now); None: not seen to yet
		self.closed = False # its header's sizes say its whole length: RECORDER has closed it
		self.end = None # bytes of samples in it, at the last look

	def Done(self):
		"""Closed, and every sample read."""
		return self.closed and self.end is not None and self.pos is not None and self.pos >= self.end

	def Read(self, back_s=SECONDS, now=None):
		now = Now() if now is None else now
		with open(self.path, "rb") as f:
			f.seek(0, os.SEEK_END)
			length = f.tell() # the open file's: a folder's listing may lag behind a file being written (NTFS)
			if self.length is not None and length < self.length:
				self.fmt = self.pos = None # made again: from its start
			if self.length is not None and length != self.length:
				self.grewAt = now
			self.length = length
			if self.fmt is None:
				f.seek(0)
				self.fmt = Header(f.read(HEADER_BYTES))
				if self.fmt is None:
					return None
			fmt = self.fmt
			end = length - fmt["offset"]
			f.seek(4)
			riff = struct.unpack("<I", f.read(4))[0]
			self.closed = riff == length - 8
			if self.closed:
				# The header's sizes say the whole file (closed): its samples end where its data size says, and
				# what follows them (RECORDER's own chunk) is not sound
				f.seek(fmt["size_at"])
				size = struct.unpack("<I", f.read(4))[0]
				end = min(end, size)
			end -= end % fmt["block"]
			self.end = end
			if self.pos is None or end - self.pos > 2 * back_s * fmt["rate"] * fmt["block"]:
				# The first look, or far behind: only the last back_s
				back = int(back_s * fmt["rate"]) * fmt["block"]
				self.pos = max(0, end - back)
			if end <= self.pos:
				return np.zeros((0, fmt["channels"]), np.float32)
			f.seek(fmt["offset"] + self.pos)
			raw = f.read(end - self.pos)
		raw = raw[:len(raw) - len(raw) % fmt["block"]]
		self.pos += len(raw)
		return Decode(raw, fmt)


def Chunks(f, length):
	"""{id: (offset of its data, its size)} of a RIFF file's chunks (the first of each id), from their headers only."""
	out, at = {}, 12
	while at + 8 <= length:
		f.seek(at)
		head = f.read(8)
		if len(head) < 8:
			break
		cid, size = head[:4], struct.unpack("<I", head[4:])[0]
		out.setdefault(cid, (at + 8, size))
		at += 8 + size + (size & 1)
	return out


def RingFields(raw):
	"""A RING chunk's {last, loop, offs, size}: four sub-chunks, each its tag, its size (4) and its value. None when
	it isn't that."""
	found = {}
	for tag in RING_TAGS:
		i = raw.find(tag)
		if i < 0 or i + 12 > len(raw) or struct.unpack("<I", raw[i + 4:i + 8])[0] != 4:
			return None
		found[tag.decode()] = struct.unpack("<I", raw[i + 8:i + 12])[0]
	return found


class RingTail:
	"""
	RECORDER's ring buffer (ring.wav), as it writes it: Read gives every
	channel's samples written since the last Read (frames, channels), on the
	first its last back_s (as far as the ring and RING_MOST go); None while
	RECORDER hasn't written its RING chunk yet. WavError when the file isn't
	a ring buffer as RECORDER USGH 4.4.2.36 writes it.
	"""

	def __init__(self, path):
		self.path = path
		self.fmt = None
		self.at = None # bytes written (loop x size + last) up to which read; None: nothing read yet
		self.moves = 0 # reads that found new samples
		self.skipped = 0 # reads that found more than RING_MOST of the ring new, and went on from there
		self.torn = 0 # reads whose pointer, read again, wasn't what it first was (read as RECORDER moved it)
		self.unsure = 0 # reads whose pointer read differently every time: nothing read, the next tries again
		self.wait = time.sleep # between reads of a pointer read again

	def Pointer(self, f):
		"""(the format, the RING chunk's {last, loop, offs, size}) as the open file has them now; None while RECORDER
		hasn't written its RING chunk yet. WavError when the file isn't a ring buffer as RECORDER USGH writes it."""
		f.seek(0, os.SEEK_END)
		length = f.tell()
		f.seek(0)
		fmt = Header(f.read(4096))
		if fmt is None:
			return None
		chunks = Chunks(f, length)
		if b"RING" not in chunks:
			return None
		f.seek(chunks[b"RING"][0])
		ring = RingFields(f.read(min(chunks[b"RING"][1], 256)))
		block = fmt["block"]
		if ring is None or ring["offs"] != fmt["offset"] or ring["size"] < 2 * block or ring["size"] % block or \
				not 0 <= ring["last"] < ring["size"]:
			raise WavError("not a ring buffer as RECORDER USGH writes it (its RING chunk: {})".format(ring))
		return fmt, ring

	def Again(self, f, written, size):
		"""The pointer (bytes written, every lap) once two reads of it agree, the second the same or a little on (it
		moves as RECORDER writes), from written, the one read first; None when none do. RECORDER moves the pointer's
		two values, last and loop, one after the other: a read between the two, as the pointer passes the ring's end,
		finds it a whole ring back or on."""
		for k in range(RING_TRIES):
			self.wait(RING_AGAIN_S)
			try:
				got = self.Pointer(f)
			except WavError:
				got = None # read as RECORDER moved its chunks along (in the ring's first turn)
			now = got[1]["loop"] * size + got[1]["last"] if got is not None and got[1]["size"] == size else None
			if now is not None and written is not None and 0 <= now - written < size // 4:
				self.torn += k > 0
				return now
			written = now
		return None

	def Read(self, back_s=SECONDS, now=None):
		with open(self.path, "rb") as f:
			got = self.Pointer(f)
			if got is None:
				return None
			fmt, ring = got
			self.fmt, size, block = fmt, ring["size"], fmt["block"]
			written = ring["loop"] * size + ring["last"]
			if self.at is None or not 0 <= written - self.at <= size // 2:
				written = self.Again(f, written, size)
				if written is None:
					self.unsure += 1
					return np.zeros((0, fmt["channels"]), np.float32)
			most = int(size * RING_MOST) // block * block
			if self.at is None or written < self.at:
				# The first look, or the ring begun again (RECORDER started again into this folder): its last back_s
				self.at = max(0, written - min(int(back_s * fmt["rate"]) * block, most))
			elif written - self.at > most:
				self.skipped += 1
				self.at = written - most
			new = written - self.at
			if new <= 0:
				return np.zeros((0, fmt["channels"]), np.float32)
			start = self.at % size
			f.seek(fmt["offset"] + start)
			raw = f.read(min(new, size - start))
			if start + new > size:
				f.seek(fmt["offset"])
				raw += f.read(start + new - size)
		raw = raw[:len(raw) - len(raw) % block]
		self.at += len(raw)
		self.moves += 1
		return Decode(raw, fmt)


class Channel:
	"""
	One channel's level and spectrogram, from its samples as they come (Add):
	its columns (dB), the last seconds and TAPE_EXTRA_S more, column c (made
	counts them) the channel's sound from c x COLUMN_S on, and its Pace.
	"""

	def __init__(self, name, rate, seconds=SECONDS, band_khz=BAND_KHZ):
		self.name, self.rate = name, rate
		self.column = max(2, int(round(rate * COLUMN_S))) # samples a column
		self.nfft = min(NFFT, 1 << int(np.log2(self.column)))
		self.hop = self.nfft // 2
		self.window = np.hanning(self.nfft).astype(np.float32)
		# A full scale sine's peak bin at 0 dB
		self.norm = float((self.window.sum() / 2) ** 2)
		freqs = np.fft.rfftfreq(self.nfft, 1.0 / rate)
		lo, hi = band_khz[0] * 1e3, min(band_khz[1] * 1e3, rate / 2)
		keep = (freqs >= lo) & (freqs <= hi)
		if keep.sum() < 2: # a band above this file's Nyquist: all of it
			keep = freqs > 0
		self.bins = np.flatnonzero(keep)
		self.band = (float(freqs[self.bins[0]]), float(freqs[self.bins[-1]]))
		self.shown = max(1, int(round(seconds / COLUMN_S))) # columns in the picture (Picture)
		self.columns = np.full((self.shown + int(round(TAPE_EXTRA_S / COLUMN_S)), len(self.bins)), np.nan,
			np.float32) # dB, column c at c % len
		self.made = 0 # columns made: the newest is made - 1
		self.head = 0 # where the next column goes (made % len)
		self.pace = Pace() # where the strip shows the channel's sound, at a moment
		self.carry = np.zeros(0, np.float32) # samples not yet a column's
		self.recent = np.zeros(0, np.float32) # the last LEVEL_S's samples
		self.peak = (-np.inf, -np.inf) # the highest peak (dBFS) and when
		self.clipAt = -np.inf
		self.floor = None # the colours' (dB)
		self.flooredAt = None # when it last followed the picture
		self.middle = (None, -np.inf) # the median it follows, and when taken
		self.samples = 0

	def Add(self, x, now=None):
		# Counted (samples) last: another thread that sees the count sees the level, peak and columns of every sample
		# it counts
		now = Now() if now is None else now
		x = np.asarray(x, np.float32)
		if not len(x):
			return
		peak = float(np.max(np.abs(x)))
		if peak >= CLIP:
			self.clipAt = now
		peakDb = 20 * np.log10(max(peak, 1e-9))
		if peakDb >= self.peak[0] or now - self.peak[1] > PEAK_HOLD_S:
			self.peak = (peakDb, now)
		keep = max(1, int(LEVEL_S * self.rate))
		self.recent = np.concatenate([self.recent, x[-keep:]])[-keep:]
		buf = np.concatenate([self.carry, x])
		made = len(buf) // self.column
		self.carry = buf[made * self.column:]
		if made:
			n = min(made, len(self.columns)) # more than it keeps: its newest
			blocks = buf[len(buf) - len(self.carry) - n * self.column:len(buf) - len(self.carry)].reshape(n, self.column)
			frames = np.lib.stride_tricks.sliding_window_view(blocks, self.nfft, axis=1)[:, ::self.hop]
			power = np.abs(np.fft.rfft(frames * self.window, axis=-1)[..., self.bins]) ** 2
			db = 10 * np.log10(power.mean(axis=1) / self.norm + 1e-20)
			self.columns[(self.made + made - n + np.arange(n)) % len(self.columns)] = db
			before, self.made = self.made, self.made + made
			self.head = self.made % len(self.columns)
			self.pace.Got(now, before * self.Seconds(), self.made * self.Seconds())
		self.samples += len(x)

	def Seconds(self):
		"""A column's length (s): COLUMN_S, as near as whole samples make it."""
		return self.column / self.rate

	def Floor(self, now):
		"""The colours' floor (dB): the median of the columns it keeps (taken every FLOOR_EVERY_S), followed over about
		FLOOR_S; None before any sound."""
		middle, at = self.middle
		if middle is None or not 0 <= now - at < FLOOR_EVERY_S:
			kept = self.columns[::3]
			filled = kept[np.isfinite(kept)]
			if len(filled):
				middle = float(np.median(filled))
				self.middle = (middle, now)
		if middle is not None:
			if self.floor is None:
				self.floor = middle
			else:
				self.floor += (1 - np.exp(-max(0.0, now - self.flooredAt) / FLOOR_S)) * (middle - self.floor)
			self.flooredAt = now
		return self.floor

	def Level(self):
		"""The RMS of the last LEVEL_S, dBFS (a full scale sine: -3), or None before any sample."""
		if not len(self.recent):
			return None
		return float(10 * np.log10(float(np.mean(self.recent.astype(np.float64) ** 2)) + 1e-20))

	def Peak(self, now):
		"""The highest peak of the last PEAK_HOLD_S, dBFS, or None."""
		return self.peak[0] if now - self.peak[1] <= PEAK_HOLD_S else None

	def Clipped(self, now):
		return now - self.clipAt <= CLIP_HOLD_S

	def Picture(self):
		"""The spectrogram of the last seconds, oldest column first: (bins, columns) dB, the highest frequency at the
		top; NaN: no sound yet."""
		return np.roll(self.columns, -self.head, axis=0)[-self.shown:].T[::-1]

	def Strongest(self):
		"""The frequency (Hz) of the newest column's strongest bin, or None."""
		newest = self.columns[(self.head - 1) % len(self.columns)]
		if not np.isfinite(newest).any():
			return None
		return float(self.bins[int(np.nanargmax(newest))] * self.rate / self.nfft)


class Pace:
	"""
	Where a channel's strip shows its sound at a moment (At: seconds of the
	channel's sound, from its first sample read), so that it moves on evenly.
	New sound comes in steps: RECORDER moves its ring's pointer every 8,192
	samples (33 ms at 250 kHz), and the section looks every EVERY_S. Drawn up
	to the newest sound, the strip would jump a step at a time, unevenly. So
	it is drawn up to the clock less a lag, a moment the sound has almost
	always reached by then: the longest the section waited for new sound over
	the last LAG_WINDOW_S (from a look that found some back to the end of the
	sound it had before; at most LAG_ABOVE_S more than the median of those
	waits, so that one hiccup doesn't hold the strip back for long), and
	LAG_MARGIN_S more. Got measures the waits. The lag follows them by at
	most LAG_SLEW seconds a second, so the strip goes at most that much slower
	or faster; a lag more than LAG_JUMP_S off goes to the right one at once
	(after sound was skipped or lost, the waits all longer). The strip never
	goes past the newest sound drawn, nor back from where it was shown
	(Shown.Into). The clock is the one the looks are timed by (Now, or a
	test's).
	"""

	def __init__(self):
		self.waits = deque() # (a look that found new sound, how long since the end of the sound before it)
		self.anchor = None # (a moment, the lag then, the lag it goes to)

	def Got(self, now, before, after):
		"""A look at now found the channel's sound from before to after (seconds)."""
		if self.anchor is None: # the first sound: its end LAG_START_S from now
			lag = now - after + LAG_START_S
			self.anchor = (now, lag, lag)
			return
		self.waits.append((now, now - before))
		while self.waits[0][0] < now - LAG_WINDOW_S:
			self.waits.popleft()
		waits = [w for _, w in self.waits]
		target = min(max(waits), float(np.median(waits)) + LAG_ABOVE_S) + LAG_MARGIN_S
		self.anchor = (now, Lag(self.anchor, now), target)

	def At(self, now, anchor=None):
		"""The channel's sound (s) at the strip's right edge at now (of anchor, as Got last left it); None before any."""
		anchor = self.anchor if anchor is None else anchor
		return None if anchor is None else now - Lag(anchor, now)


def Lag(anchor, now):
	# The strip's lag at now: from the anchor's, towards its target by at most LAG_SLEW a second (at once when far off)
	at, lag, target = anchor
	if abs(target - lag) > LAG_JUMP_S:
		return target
	most = LAG_SLEW * max(0.0, now - at)
	return lag + min(max(target - lag, -most), most)


class Tape:
	"""
	A channel's spectrogram in the strip's pixels, w x h: each pixel column a
	fixed stretch of the channel's sound (pixel p from p x ps, ps = seconds /
	w), so that the strip moves a whole pixel at a time and a pixel never
	changes as it moves. Narrower than a column, a pixel shows the column its
	middle is in; wider, the mean of the columns whose middles are in it (in
	dB); each row the loudest of its frequency bins (a narrow call is not
	averaged away). Update draws the pixels the channel's new columns complete
	(each once), the last seconds and TAPE_EXTRA_S more (for the lag), and
	colours them from the channel's floor; View is what the window's thread
	shows, the thread drawing on.
	"""

	def __init__(self, channel, w, h, seconds, range_db):
		self.channel, self.w, self.h, self.rangeDb = channel, w, h, range_db
		self.ps = seconds / w # the sound (s) a pixel shows
		self.cs = channel.Seconds()
		self.n = w + int(np.ceil(TAPE_EXTRA_S / self.ps)) # pixels kept: pixel p at p % n
		self.db = np.full((h, self.n), np.nan, np.float32)
		self.colors = np.zeros((h, self.n, 3), np.uint8)
		self.floor = None # the floor its pixels were coloured from (all of them, but its newest)
		self.coloured = 0 # how many times all of them were coloured again (a new floor)
		self.end = None # the first pixel not drawn yet (all its columns not made)
		self.made = None # the channel's columns when last drawn
		self.edge = None # the sound (s) at the right edge of what was last shown (the window's thread's)

	def Columns(self, p):
		# Pixels p's columns: (the first, the last)
		if self.ps <= self.cs:
			c = np.floor((p + 0.5) * self.ps / self.cs).astype(np.int64)
			return c, c
		return np.ceil(p * self.ps / self.cs - 0.5).astype(np.int64), \
			np.ceil((p + 1) * self.ps / self.cs - 0.5).astype(np.int64) - 1

	def End(self, made):
		# The first pixel not all of whose columns are made
		p = int(np.floor(made * self.cs / self.ps))
		while self.Columns(np.array([p - 1]))[1][0] >= made:
			p -= 1
		while self.Columns(np.array([p]))[1][0] < made:
			p += 1
		return p

	def Update(self, now):
		"""The pixels the channel's new columns complete, drawn, and all of them coloured; whether any were."""
		channel = self.channel
		if channel.made == self.made:
			return False
		self.made = channel.made
		end = self.End(channel.made)
		start = end - self.n if self.end is None else max(self.end, end - self.n)
		if end > start:
			p = np.arange(start, end)
			self.db[:, p % self.n] = self.Draw(p)
		self.end = end
		floor = channel.Floor(now)
		floor = floor if floor is not None else -120.0
		if self.floor is None or abs(floor - self.floor) >= FLOOR_STEP_DB:
			self.floor, self.colors = floor, self.Colour(self.db, floor) # all of it (a new one: the one shown is kept)
			self.coloured += 1
		elif end > start:
			colors = self.colors.copy()
			colors[:, p % self.n] = self.Colour(self.db[:, p % self.n], self.floor) # its new pixels
			self.colors = colors
		return True

	def Colour(self, db, floor):
		# dB as colours: black at floor (and with no sound yet), white rangeDb above it
		blank = np.isnan(db)
		u8 = (np.clip((np.where(blank, -np.inf, db) - floor) / self.rangeDb, 0, 1) * 255).astype(np.uint8)
		colors = cv2.applyColorMap(u8, cv2.COLORMAP_INFERNO)
		colors[blank] = 0
		return colors

	def Draw(self, p):
		# Pixels p's dB (h, len(p)), the top row the highest frequency; NaN where a column isn't kept
		channel = self.channel
		first, last = self.Columns(p)
		c = np.arange(first[0], last[-1] + 1)
		kept = len(channel.columns)
		have = (c >= max(0, channel.made - kept)) & (c < channel.made)
		db = np.full((len(c), len(channel.bins)), np.nan, np.float32)
		db[have] = channel.columns[c[have] % kept]
		db = db[:, ::-1]
		bins = db.shape[1]
		if self.h < bins:
			db = np.maximum.reduceat(db, (np.arange(self.h) * bins) // self.h, axis=1)
		else:
			db = db[:, (np.arange(self.h) * bins) // self.h]
		if self.ps > self.cs:
			starts = first - first[0]
			db = np.add.reduceat(db, starts, axis=0) / np.diff(np.append(starts, len(c)))[:, None]
		else:
			db = db[first - first[0]]
		return db.T

	def View(self, y, x):
		"""What the window's thread shows of it, at (x, y) in the section's picture (Shown), as it is now."""
		return Shown(self, self.colors, self.end, self.coloured, self.channel.pace.anchor, y, x)


class Shown:
	"""A channel's strip as the section's thread last drew it, for the window's thread to show (Into)."""

	def __init__(self, tape, colors, end, coloured, anchor, y, x):
		self.tape, self.colors, self.end, self.coloured = tape, colors, end, coloured
		self.anchor, self.y, self.x = anchor, y, x
		self.top = "{:g} kHz".format(round(tape.channel.band[1] / 1e3))
		self.bottom = "{:g}".format(round(tape.channel.band[0] / 1e3))

	def Place(self, now):
		"""Where the strip is at now: its right edge at the channel's pace, never past the newest pixel drawn nor
		back from where it was last placed: (the pixel right of it, the edge in s of the channel's sound)."""
		tape = self.tape
		ps, newest = tape.ps, self.end * tape.ps
		at = tape.channel.pace.At(now, self.anchor)
		edge = newest if at is None else min(at - ps, newest) # its middle at the pace: the whole pixel there
		if tape.edge is not None:
			edge = min(max(edge, tape.edge), newest)
		tape.edge = edge
		return min(self.end, int(np.floor(edge / ps + 1e-6))), edge

	def Pieces(self, right):
		"""The strip with right at its right edge, left to right: (x in the strip, the first pixel's place in the
		tape (p % n), how many), in one piece or two (round the tape's end); the strip's first x not black (the
		pixels older than those kept)."""
		tape = self.tape
		left = max(right - tape.w, self.end - tape.n)
		x = black = left - (right - tape.w)
		pieces = []
		while left < right:
			a = left % tape.n
			k = min(right - left, tape.n - a)
			pieces.append((x, a, k))
			left, x = left + k, x + k
		return pieces, black

	def Paint(self, img, right):
		"""Into img (the section's picture), the strip with right at its right edge, and its labels."""
		tape = self.tape
		out = img[self.y:self.y + tape.h, self.x:self.x + tape.w]
		pieces, black = self.Pieces(right)
		out[:, :black] = 0
		for x, a, k in pieces:
			out[:, x:x + k] = self.colors[:, a:a + k]
		for text, at in self.Labels():
			Put(img, text, at, TEXT, LABEL_SIZE)

	def Labels(self):
		"""Its labels over it: (text, where in the section's picture, as Put takes it)."""
		return [(self.top, (self.x + 3, self.y + 11)), (self.bottom, (self.x + 3, self.y + self.tape.h - 4))]

	def Into(self, img, now):
		"""Into img, the strip at now (Place, Paint); the edge (s of the channel's sound)."""
		right, edge = self.Place(now)
		self.Paint(img, right)
		return edge


def Files(folder):
	"""
	{label: [paths]}: each channel's .wav files in folder, in RECORDER's
	order (their names: its file numbers count up): of each folder in it
	(RECORDER's ch1, ch2...), labelled by its name, and of the folder itself
	("audio"), RECORDER's ring buffer (ring.wav) left out. {} when none; None
	when folder is not there.
	"""
	if not os.path.isdir(folder):
		return None
	found = {}

	def Look(where, label):
		try:
			names = sorted(e.name for e in os.scandir(where) if e.name.lower().endswith(".wav") and
				e.name.lower() != RING_WAV and e.is_file())
		except OSError:
			return
		if names:
			found[label] = [os.path.join(where, n) for n in names]
	Look(folder, os.path.basename(os.path.normpath(folder)))
	try:
		subs = sorted((e for e in os.scandir(folder) if e.is_dir()), key=lambda e: e.name)
	except OSError:
		subs = []
	for e in subs:
		Look(e.path, e.name)
	return found


def Bar(img, x0, y0, x1, y1, color, filled=True):
	cv2.rectangle(img, (int(x0), int(y0)), (int(x1), int(y1)), color, -1 if filled else 1)


LABEL_SIZE = 0.38 # a strip's labels' text (Put's size)


def Put(img, text, at, color=TEXT, size=0.42):
	cv2.putText(img, text, (int(at[0]), int(at[1])), FONT, size, color, 1, cv2.LINE_AA)


class Section:
	"""
	The audio section: a thread (Start, Stop) that looks at the audio folder's
	ring buffer (ring.wav), or else its channels' .wav files (folder(): the
	folder, or None), every EVERY_S, and draws the section's picture at the
	size asked (Want) when new sound comes: its levels' part, and each
	channel's spectrogram (Tape). Picture gives it, each channel's strip where
	its Pace says at that moment, for the window's thread to show. Look does
	one round, in the caller's thread (as tests do).
	"""

	def __init__(self, folder, seconds=SECONDS, band_khz=BAND_KHZ, range_db=RANGE_DB, every_s=EVERY_S):
		self.folder = folder
		self.recorded = {} # avisoft.json (campy/avisoft.py), at the last listing
		self.ring = None # RingTail, while the folder has RECORDER's ring buffer
		self.lastRing = None # the last RingTail, kept after the ring is removed (its counts, for the summary)
		self.refused = 0 # looks at the ring buffer that couldn't open it (RECORDER may lock it for a moment)
		self.dataAt = {} # channel: when its samples last came (Now)
		self.seconds, self.band, self.rangeDb, self.every = seconds, tuple(band_khz), range_db, every_s
		self.size = (900, TITLE_H + 2 * ROW_H) # width, height
		self.where = None # the audio folder looked at
		self.tails = {} # label: WavTail
		self.channels = {} # label (with :k for a file of several channels): Channel
		self.errors = {} # label: why its file cannot be read
		self.found = None # Files', at the last listing
		self.listedAt = -np.inf
		self.said = "" # what the section says above its rows
		self.picture = None # the last one drawn (BGR), with the size it was asked at, its strips left out
		self.shown = [] # each channel's strip in it, as last drawn (Shown)
		self.tapes = {} # label: Tape
		self.drawn = (None, -np.inf) # what the picture was last drawn of (Draw), and when
		self.edges = deque(maxlen=36000) # each Picture's: (when, the first strip's right edge, its newest, its Tape)
		self.lookMs = deque(maxlen=36000) # each Look's time (reading, the FFTs, the drawing)
		self.listMs = deque(maxlen=3600) # each listing's time (Files)
		self.thread, self.stop = None, threading.Event()
		self.lock = threading.Lock()

	# -- the thread

	def Start(self):
		if self.thread is not None and self.thread.is_alive():
			return
		self.stop.clear()
		self.thread = threading.Thread(target=self.Run, name="campy-live-view audio", daemon=True)
		self.thread.start()

	def Stop(self):
		self.stop.set()
		if self.thread is not None:
			self.thread.join(5)
		self.thread = None

	def Running(self):
		return self.thread is not None and self.thread.is_alive()

	def Run(self):
		beat = Now()
		while not self.stop.is_set():
			try:
				self.Look()
			except Exception as e: # never the view's end: said in the section
				self.said = "Audio: could not read or draw it: {}: {}".format(type(e).__name__, e)
				try:
					self.Draw(Now())
				except Exception:
					pass
			# The next look on the beat (a long one: the beat after it, not looks one after another to catch up)
			now = Now()
			beat += self.every * max(1, int(np.ceil((now - beat) / self.every)))
			self.stop.wait(max(0.0, beat - now))

	def Want(self, width, height):
		self.size = (max(LEFT + 40, int(width)), max(TITLE_H, int(height)))

	def Picture(self, now=None):
		"""The section's picture as last drawn, each channel's strip in it where its Pace says at now (Now's):
		a new one each time while there are strips; None before the first look. For one thread (the window's): it
		keeps where each strip was last shown, never to go back from there."""
		with self.lock:
			image, shown = self.picture, self.shown
		if image is None or not shown:
			return image
		image = image.copy()
		for s, (right, edge) in zip(shown, self.Place(shown, now)):
			s.Paint(image, right)
		return image

	def Drawn(self):
		"""The section's picture as last drawn, without its strips, and its strips (Shown) to place on it; (None,
		[]) before the first look. For a window that paints the strips itself (as liveviewqt's AudioView does)."""
		with self.lock:
			return self.picture, self.shown

	def Place(self, shown, now=None):
		"""Where each of the strips shown (from Drawn) is at now (Now's): [(the pixel right of its right edge, the
		edge in s)], each never back from where it was last placed; the first one's kept for Edge and Strip. For one
		thread (the window's)."""
		now = Now() if now is None else now
		placed = [s.Place(now) for s in shown]
		if placed:
			self.edges.append((now, placed[0][1], shown[0].end * shown[0].tape.ps, shown[0].tape))
		return placed

	def Edge(self):
		"""The sound (s of its channel's) at the right edge of the first strip in the last Picture; None."""
		return self.edges[-1][1] if self.edges else None

	def Strip(self):
		"""How the first channel's strip moved, picture by picture as shown (the summary's audio_strip): pictures shown
		a second; how far its sound moved from one to the next (ms; still: not at all); how far its right edge was
		behind the newest sound drawn (ms; the lag, less what hadn't come yet). None before two."""
		pairs = [(b[0] - a[0], b[1] - a[1], b[2] - b[1]) for a, b in zip(list(self.edges), list(self.edges)[1:])
			if a[3] is b[3] and 0 < b[0] - a[0] < 0.5]
		if not pairs:
			return None
		every, step, behind = (np.array(x) * 1e3 for x in zip(*pairs))
		P = lambda x, q: round(float(np.percentile(x, q)), 2)
		return {"shown": len(pairs) + 1, "per_s": round(1e3 * len(pairs) / float(every.sum()), 1),
			"step_ms": {"p1": P(step, 1), "p50": P(step, 50), "p99": P(step, 99)}, "still": int((step <= 0).sum()),
			"behind_ms": {"p50": P(behind, 50), "p99": P(behind, 99)}}

	def Height(self, channels=None):
		"""The section's height in px for its channels' rows (none: the line saying why there are none)."""
		n = channels if channels is not None else len(set(self.channels) | set(self.errors))
		return TITLE_H + n * ROW_H

	# -- one round

	def Look(self, now=None):
		start = time.perf_counter()
		now = Now() if now is None else now
		folder = self.folder()
		if folder != self.where:
			self.where, self.tails, self.channels, self.errors, self.found = folder, {}, {}, {}, None
			self.dataAt, self.ring, self.recorded = {}, None, {}
			self.listedAt = -np.inf
		if folder is None:
			self.said = "Audio: no recording yet (the cameras' live feeds say its folder once campy records)."
		elif os.path.isfile(os.path.join(folder, RING_WAV)):
			self.ReadRing(os.path.join(folder, RING_WAV), now)
		else:
			if self.ring is not None: # removed once RECORDER closed: on with the channels' own files
				self.ring, self.channels, self.errors, self.dataAt = None, {}, {}, {}
			if now - self.listedAt >= LOOK_EVERY_S:
				self.listedAt = now
				listed = time.perf_counter()
				self.found = Files(folder)
				self.listMs.append((time.perf_counter() - listed) * 1e3)
				self.recorded = Recorded(folder)
			if self.found is None:
				self.said = "Audio: none in this recording: no {} (its config has no avisoft: section).".format(folder)
			elif self.recorded.get("ring") and not self.recorded.get("stopped"):
				self.said = "Audio: waiting for RECORDER's ring buffer ({}) in {} (avisoft.ring).".format(RING_WAV, folder)
			elif not self.found:
				self.said = "Audio: waiting for RECORDER's .wav files in {}.".format(folder)
			else:
				self.Read(now)
		self.Draw(now)
		self.lookMs.append((time.perf_counter() - start) * 1e3)

	def ReadRing(self, path, now):
		"""Every channel's samples since the last look, from RECORDER's ring buffer."""
		if self.ring is None or self.ring.path != path:
			self.ring, self.channels, self.errors, self.dataAt, self.tails = RingTail(path), {}, {}, {}, {}
			self.lastRing = self.ring
		try:
			x = self.ring.Read(self.seconds, now)
		except PermissionError:
			self.refused += 1 # for a moment, as RECORDER writes it: a longer while shows as no new sound
			x = None
		except (OSError, WavError) as e:
			self.errors[RING_WAV] = "{}: {}".format(RING_WAV, getattr(e, "strerror", None) or e)
			return
		self.errors.pop(RING_WAV, None)
		if self.ring.fmt is None:
			self.said = "Audio: waiting for RECORDER's ring buffer to begin ({}).".format(os.path.join(self.where,
				RING_WAV))
			return
		if x is not None and len(x):
			self.Add(RING_WAV, x, self.ring.fmt["rate"], now, ["ch{}".format(k + 1) for k in range(x.shape[1])])
		self.said = "Audio (u): {}, {:g} kHz, RECORDER's ring buffer; the last {:g} s".format(self.where,
			self.ring.fmt["rate"] / 1e3, self.seconds)

	def Read(self, now):
		for label, files in sorted(self.found.items()):
			self.ReadChannel(label, files, now)
		rates = sorted({c.rate for c in self.channels.values()})
		self.said = "Audio (u): {}{}; the last {:g} s".format(self.where, ", " + ", ".join("{:g} kHz".format(r / 1e3)
			for r in rates) if rates else "", self.seconds)

	def ReadChannel(self, label, files, now):
		"""A channel's samples since the last look, from its newest .wav file as it grows: on from the start of a newer
		one when the one before was read to its end, else from its last seconds."""
		tail = self.tails.get(label)
		if tail is None or tail.path != files[-1]:
			tail = self.tails[label] = WavTail(files[-1], start=tail is not None and tail.Done())
		try:
			x = tail.Read(self.seconds, now)
		except PermissionError as e:
			self.errors[label] = "{}: {} (RECORDER lets no program read the file it writes: with avisoft.ring, " \
				"campy-live-view reads its ring buffer instead)".format(os.path.basename(tail.path), e.strerror or e)
			return
		except (OSError, WavError) as e:
			self.errors[label] = "{}: {}".format(os.path.basename(tail.path), getattr(e, "strerror", None) or e)
			return
		self.errors.pop(label, None)
		if x is not None and len(x):
			self.Add(label, x, tail.fmt["rate"], now)

	def Add(self, label, x, rate, now, names=None):
		"""A file's samples (frames, channels): each channel's named from names, else label (with :k for each of
		several)."""
		for k in range(x.shape[1]):
			name = names[k] if names else label if x.shape[1] == 1 else "{}:{}".format(label, k + 1)
			self.dataAt[name] = now
			channel = self.channels.get(name)
			if channel is None or channel.rate != rate:
				channel = self.channels[name] = Channel(name, rate, self.seconds, self.band)
			channel.Add(x[:, k], now)

	# -- the picture

	def Draw(self, now):
		# The picture again, when its size, what it says or a channel's sound changed, or DRAW_EVERY_S on; each
		# channel's strip drawn on (Tape), to be shown by Picture
		w, h = self.size
		labels = sorted(set(self.channels) | set(self.errors))
		state = (w, h, self.said, tuple((k, self.errors.get(k), id(self.channels.get(k)),
			self.channels[k].samples if k in self.channels else None) for k in labels))
		if state == self.drawn[0] and 0 <= now - self.drawn[1] < DRAW_EVERY_S:
			return
		img = np.empty((h, w, 3), np.uint8)
		img[:] = BACK
		Put(img, Fit(self.said, w - 8), (6, 15), DIM if self.channels else TEXT)
		y, shown, tapes = TITLE_H, [], {}
		rowH = ROW_H if not labels else max(24, min(ROW_H, (h - TITLE_H) // len(labels)))
		sw, sh = w - LEFT - 4, rowH - 4 # a strip's
		for label in labels:
			if y + rowH > h:
				break
			channel, error = self.channels.get(label), self.errors.get(label)
			self.Row(img[y:y + rowH], label, channel, error, self.dataAt.get(label), now)
			if channel is not None and error is None and sw >= 8 and sh >= 4:
				tape = self.tapes.get(label)
				if tape is None or tape.channel is not channel or (tape.w, tape.h) != (sw, sh) or \
						tape.ps != self.seconds / sw:
					tape = Tape(channel, sw, sh, self.seconds, self.rangeDb)
				tape.Update(now)
				tapes[label] = tape
				shown.append(tape.View(y + 2, LEFT))
			y += rowH
		self.tapes = tapes
		with self.lock:
			self.picture, self.shown = img, shown
		self.drawn = (state, now)

	def Row(self, img, label, channel, error, dataAt, now):
		h, w = img.shape[:2]
		Put(img, label, (6, 14), TEXT, 0.45)
		if error is not None:
			Put(img, Fit("cannot read " + error, w - 12), (6, 32), WARN)
			return
		if channel is None:
			return
		level, peak = channel.Level(), channel.Peak(now)
		lo, hi = METER_DB
		x0, x1, y0, y1 = 6, LEFT - 10, 22, 34

		def X(db):
			return x0 + (x1 - x0) * (min(max(db, lo), hi) - lo) / (hi - lo)
		Bar(img, x0, y0, x1, y1, (45, 45, 45))
		if level is not None:
			Bar(img, x0, y0, X(level), y1, FINE if level < -12 else FAIR if level < -3 else WARN)
		if peak is not None:
			cv2.line(img, (int(X(peak)), y0 - 2), (int(X(peak)), y1 + 2), TEXT, 1)
		Bar(img, x0, y0, x1, y1, DIM, filled=False)
		Put(img, "{} dBFS".format("{:.1f}".format(level) if level is not None else "--"), (54, 14), TEXT, 0.42)
		Put(img, "peak {}".format("{:.1f}".format(peak) if peak is not None else "--"), (6, 50), DIM, 0.4)
		if channel.Clipped(now):
			Bar(img, LEFT - 54, 38, LEFT - 10, 54, WARN)
			Put(img, "CLIP", (LEFT - 50, 51), TEXT, 0.4)
		if dataAt is not None and now - dataAt > STALLED_S:
			Put(img, "no new sound: {:.0f} s".format(now - dataAt), (6, 68), WARN, 0.4)
		else:
			Put(img, "{:g}-{:g} kHz".format(round(channel.band[0] / 1e3), round(channel.band[1] / 1e3)), (6, 68), DIM,
				0.4)


def Recorded(folder):
	"""The audio folder's avisoft.json (campy/avisoft.py: ring, started, stopped...), or {}."""
	try:
		with open(os.path.join(folder, RECORD)) as f:
			found = json.load(f)
		return found if isinstance(found, dict) else {}
	except (OSError, ValueError):
		return {}


def Fit(text, width, size=0.42):
	# text, cut to width px (with ...)
	if cv2.getTextSize(text, FONT, size, 1)[0][0] <= width:
		return text
	while len(text) > 4 and cv2.getTextSize(text + "...", FONT, size, 1)[0][0] > width:
		text = text[:-4]
	return text + "..."
