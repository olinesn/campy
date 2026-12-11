"""
campy-live-view's audio section (u): each microphone's level and a scrolling
spectrogram of the ultrasonic band, while the recording's audio is written.

The audio is Avisoft RECORDER USGH's (campy/avisoft.py), which campy-session
starts with the cameras when the config has an avisoft: section: it writes
<recording>/audio/ch1/*.wav, ch2/*.wav, ... (one folder per channel, 16-bit at
250 kHz on the 416H) as it records. RECORDER lets no other program read a
file while it writes it (a sharing violation, whatever the way of opening it:
Dell Pro Tower Plus, 10 December 2026), so the audio is seen as RECORDER
closes its files: with avisoft.split_s (0.25 s, say) campy has it close them
that often, and this reads each channel's pieces in order, each as soon as it
can be opened (30-75 ms after the split there). Each next piece is found by
RECORDER's name for it (NextPiece: its number one up), not by the folder's
listing, which comes once a second (LOOK_EVERY_S). A file another program lets
be read as it is written is read as it grows. This reads what each channel's
files have gained since it last looked, in a thread of its own (Section),
and draws the section's picture there too: the window's drawing thread only
shows it, so the cameras' view and its timing are not held up by it.

For each channel, a row:
- its level: a bar from -90 to 0 dBFS, the RMS over the last 0.1 s (a full
  scale sine is -3 dBFS), with a tick at the peak of the last 2 s, and CLIP
  in red while a sample at full scale came within the last 3 s;
- its spectrogram: the last --audio-seconds (5) across, a column every
  10 ms (the mean power of 512-point Hann windows, half overlapped: 488 Hz
  bins at 250 kHz), from --audio-khz's low (20 kHz) at the bottom to its high
  (125 kHz, or the file's Nyquist) at the top; the colour is the dB above
  the channel's floor (its median over the picture, followed slowly),
  black at the floor, white --audio-range-db (30) above it.

Bit 0 of each 16-bit sample is set to 0 before any of this: on the 416H the
sync channel's bit 0 is its digital input (DIN), the trigger's pulses, not
sound (campy/post.py's audio step reads it from the files themselves).

A .wav file being written: RECORDER USGH writes a 44-byte header, then the
samples, and on closing the file a chunk of its own after them (958 bytes
on 2026-12-10's files), with the header's sizes then final: its RIFF size
is the file's length less 8. So the header's data size is used only when
its RIFF size says the file's whole length (closed, or a header kept up to
date as it is written); otherwise the samples are read by the file's length
(taken from the open file, not the folder's listing, which may lag on
NTFS). The closing chunk is never read as sound, but for a look between
RECORDER adding it and writing the header's sizes, if it does them in that
order (2 ms of a 5 s picture, once a file). Each look opens the file for reading and closes it again (Python's open
shares reading and writing on Windows), and reads only what it gained: on
first sight of a file, its last --audio-seconds.

When there is nothing to show, the section says why, and never stops the
view: no recording's folder yet (the cameras' feeds say it once campy
records; --audio-folder names one), a recording with no audio folder (its
config has no avisoft: section), no .wav file in it yet, a file RECORDER
won't let be read and no closed piece before it (avisoft.split_s is off), a
file that cannot be read (said with the error), and no new samples for a
while (2 s, or twice split_s and 1 s).
"""

import datetime, json, os, re, struct, threading, time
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
STALLED_S = 2.0 # said when no new samples came for this long (or twice avisoft.split_s and 1 s)
BEHIND_FILES = 40 # more closed pieces than this not read yet (the view held up): on from the newest closed one
LOOK_EVERY_S = 1.0 # the folder is listed again this often (for a new file, or channel; each next piece: NextPiece)
RECORDER_NAME = re.compile(r"^(.*?)(\d{12})_(\d+)(\.wav)$", re.IGNORECASE) # <prefix><yymmddHHMMSS>_<number>.wav
EVERY_S = 0.05 # the thread reads and draws this often
HEADER_BYTES = 1 << 16 # a .wav file's chunks before its samples are within this
FLOOR_FOLLOW = 0.2 # how fast the colours' floor follows the picture's median, a look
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
		self.grewAt = None # when its length last changed (monotonic); None: not seen to yet
		self.closed = False # its header's sizes say its whole length: RECORDER has closed it
		self.end = None # bytes of samples in it, at the last look

	def Done(self):
		"""Closed, and every sample read."""
		return self.closed and self.end is not None and self.pos is not None and self.pos >= self.end

	def Read(self, back_s=SECONDS, now=None):
		now = time.monotonic() if now is None else now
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


class Channel:
	"""One channel's level and spectrogram, from its samples as they come (Add)."""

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
		self.columns = np.full((max(1, int(round(seconds / COLUMN_S))), len(self.bins)), np.nan, np.float32) # dB
		self.head = 0 # where the next column goes
		self.carry = np.zeros(0, np.float32) # samples not yet a column's
		self.recent = np.zeros(0, np.float32) # the last LEVEL_S's samples
		self.peak = (-np.inf, -np.inf) # the highest peak (dBFS) and when
		self.clipAt = -np.inf
		self.floor = None # the colours' (dB)
		self.samples = 0

	def Add(self, x, now=None):
		now = time.monotonic() if now is None else now
		x = np.asarray(x, np.float32)
		if not len(x):
			return
		self.samples += len(x)
		peak = float(np.max(np.abs(x)))
		if peak >= CLIP:
			self.clipAt = now
		peakDb = 20 * np.log10(max(peak, 1e-9))
		if peakDb >= self.peak[0] or now - self.peak[1] > PEAK_HOLD_S:
			self.peak = (peakDb, now)
		keep = max(1, int(LEVEL_S * self.rate))
		self.recent = np.concatenate([self.recent, x[-keep:]])[-keep:]
		buf = np.concatenate([self.carry, x])
		n = len(buf) // self.column
		self.carry = buf[n * self.column:]
		if not n:
			return
		n = min(n, len(self.columns)) # more than the picture holds: its newest
		blocks = buf[len(buf) - len(self.carry) - n * self.column:len(buf) - len(self.carry)].reshape(n, self.column)
		frames = np.lib.stride_tricks.sliding_window_view(blocks, self.nfft, axis=1)[:, ::self.hop]
		power = np.abs(np.fft.rfft(frames * self.window, axis=-1)[..., self.bins]) ** 2
		db = 10 * np.log10(power.mean(axis=1) / self.norm + 1e-20)
		rows = (self.head + np.arange(n)) % len(self.columns)
		self.columns[rows] = db
		self.head = (self.head + n) % len(self.columns)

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
		"""The spectrogram, oldest column first: (bins, columns) dB, the highest frequency at the top; NaN: no sound yet."""
		return np.roll(self.columns, -self.head, axis=0).T[::-1]

	def Strongest(self):
		"""The frequency (Hz) of the newest column's strongest bin, or None."""
		newest = self.columns[(self.head - 1) % len(self.columns)]
		if not np.isfinite(newest).any():
			return None
		return float(self.bins[int(np.nanargmax(newest))] * self.rate / self.nfft)


def Files(folder):
	"""
	{label: [paths]}: each channel's .wav files in folder, in RECORDER's
	order (their names: its file numbers count up): of each folder in it
	(RECORDER's ch1, ch2...), labelled by its name, and of the folder itself
	("audio"). {} when none; None when folder is not there.
	"""
	if not os.path.isdir(folder):
		return None
	found = {}

	def Look(where, label):
		try:
			names = sorted(e.name for e in os.scandir(where) if e.name.lower().endswith(".wav") and e.is_file())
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


def Put(img, text, at, color=TEXT, size=0.42):
	cv2.putText(img, text, (int(at[0]), int(at[1])), FONT, size, color, 1, cv2.LINE_AA)


def Shrink(db, h, w):
	# The spectrogram (bins, columns) at h x w: each row of the picture the loudest of its bins (a narrow call is
	# not averaged away), the columns averaged (fewer) or repeated (more)
	rows = db.shape[0]
	if h < rows:
		starts = (np.arange(h) * rows) // h
		db = np.maximum.reduceat(np.nan_to_num(db, nan=-np.inf), starts, axis=0)
	else:
		db = np.nan_to_num(db, nan=-np.inf)[(np.arange(h) * rows) // h]
	db = np.maximum(db, -400.0).astype(np.float32)
	return cv2.resize(db, (w, h), interpolation=cv2.INTER_AREA if w < db.shape[1] else cv2.INTER_NEAREST)


class Section:
	"""
	The audio section: a thread (Start, Stop) that reads the audio folder's
	channels' .wav files (folder(): the folder, or None) and draws the section's
	picture at the size asked (Want), which Picture gives. Look does one
	round, in the caller's thread (as tests do).
	"""

	def __init__(self, folder, seconds=SECONDS, band_khz=BAND_KHZ, range_db=RANGE_DB, every_s=EVERY_S):
		self.folder = folder
		self.split = 0 # avisoft.json's split_s: RECORDER closes its files this often
		self.dataAt = {} # label: when its samples last came (monotonic)
		self.waiting = {} # label: the piece RECORDER is writing, after every closed one is read
		self.seconds, self.band, self.rangeDb, self.every = seconds, tuple(band_khz), range_db, every_s
		self.size = (900, TITLE_H + 2 * ROW_H) # width, height
		self.where = None # the audio folder looked at
		self.tails = {} # label: WavTail
		self.channels = {} # label (with :k for a file of several channels): Channel
		self.errors = {} # label: why its file cannot be read
		self.found = None # Files', at the last listing
		self.listedAt = -np.inf
		self.said = "" # what the section says above its rows
		self.picture = None # the last one drawn (BGR), with the size it was asked at
		self.lookMs = deque(maxlen=36000) # each Look's time (reading, the FFTs, the drawing)
		self.listMs = deque(maxlen=3600) # each listing's time (Files)
		self.behindMs = deque(maxlen=36000) # each piece: from RECORDER closing it (its time) to its first read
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
		while not self.stop.is_set():
			try:
				self.Look()
			except Exception as e: # never the view's end: said in the section
				self.said = "Audio: could not read or draw it: {}: {}".format(type(e).__name__, e)
				try:
					self.Draw(time.monotonic())
				except Exception:
					pass
			self.stop.wait(self.every)

	def Want(self, width, height):
		self.size = (max(LEFT + 40, int(width)), max(TITLE_H, int(height)))

	def Picture(self):
		with self.lock:
			return self.picture

	def Height(self, channels=None):
		"""The section's height in px for its channels' rows (none: the line saying why there are none)."""
		n = channels if channels is not None else len(set(self.channels) | set(self.errors))
		return TITLE_H + n * ROW_H

	# -- one round

	def Look(self, now=None):
		start = time.perf_counter()
		now = time.monotonic() if now is None else now
		folder = self.folder()
		if folder != self.where:
			self.where, self.tails, self.channels, self.errors, self.found = folder, {}, {}, {}, None
			self.dataAt, self.waiting, self.split = {}, {}, 0
			self.listedAt = -np.inf
		if folder is None:
			self.said = "Audio: no recording yet (the cameras' live feeds say its folder once campy records)."
		else:
			if now - self.listedAt >= LOOK_EVERY_S:
				self.listedAt = now
				listed = time.perf_counter()
				self.found = Files(folder)
				self.listMs.append((time.perf_counter() - listed) * 1e3)
				self.split = Split(folder)
			if self.found is None:
				self.said = "Audio: none in this recording: no {} (its config has no avisoft: section).".format(folder)
			elif not self.found:
				self.said = "Audio: waiting for RECORDER's .wav files in {}.".format(folder)
			else:
				self.Read(now)
		self.Draw(now)
		self.lookMs.append((time.perf_counter() - start) * 1e3)

	def Read(self, now):
		for label, files in sorted(self.found.items()):
			self.ReadChannel(label, files, now)
		rates = sorted({c.rate for c in self.channels.values()})
		self.said = "Audio (u): {}{}; the last {:g} s{}".format(self.where, ", " + ", ".join("{:g} kHz".format(r / 1e3)
			for r in rates) if rates else "", self.seconds, ", each {:g} s piece as RECORDER closes it".format(self.split)
			if self.split else "")

	def ReadChannel(self, label, files, now):
		"""A channel's samples since the last look: on from its piece being read, through each later one that can be
		opened, in order; on first sight (or far behind), from the newest one that can be."""
		tail = self.tails.get(label)
		at = files.index(tail.path) if tail is not None and tail.path in files else None
		if at is None or len(files) - 1 - at > BEHIND_FILES:
			at, tail = len(files) - 1, WavTail(files[-1])
			self.tails[label] = tail
		while True:
			try:
				x = tail.Read(self.seconds, now)
			except PermissionError as e:
				# RECORDER writing it, and letting no other program read it: the piece before (closed), on first sight
				if tail.pos is None and at > 0:
					at -= 1
					tail = self.tails[label] = WavTail(files[at])
					continue
				self.waiting.pop(label, None)
				self.errors[label] = "{}: {} (RECORDER lets no program read the file it writes: avisoft.split_s, 0.25, " \
					"has it closed that often)".format(os.path.basename(tail.path), e.strerror or e)
				return
			except (OSError, WavError) as e:
				self.errors[label] = "{}: {}".format(os.path.basename(tail.path), getattr(e, "strerror", None) or e)
				return
			self.errors.pop(label, None)
			if x is not None and len(x):
				self.Add(label, x, tail.fmt["rate"], now)
			if not (tail.Done() or x is None or not len(x)):
				self.waiting.pop(label, None)
				return
			if at + 1 >= len(files):
				# The piece RECORDER started since the listing (4 a second, listed once): found by its name, so a
				# piece is read once it is closed, not at the next listing
				following = NextPiece(tail.path, self.split) if self.split else None
				if following is None:
					self.waiting.pop(label, None)
					return
				files.append(following)
			# A later piece: on to it from its start, once it can be opened (RECORDER has closed it)
			try:
				with open(files[at + 1], "rb"):
					pass
				closed = os.stat(files[at + 1]).st_mtime
			except PermissionError:
				self.waiting[label] = files[at + 1]
				return
			except OSError:
				return
			self.behindMs.append((time.time() - closed) * 1e3)
			at, tail = at + 1, WavTail(files[at + 1], start=True)
			self.tails[label] = tail

	def Add(self, label, x, rate, now):
		self.dataAt[label] = now
		for k in range(x.shape[1]):
			name = label if x.shape[1] == 1 else "{}:{}".format(label, k + 1)
			channel = self.channels.get(name)
			if channel is None or channel.rate != rate:
				channel = self.channels[name] = Channel(name, rate, self.seconds, self.band)
			channel.Add(x[:, k], now)

	# -- the picture

	def Draw(self, now):
		w, h = self.size
		img = np.empty((h, w, 3), np.uint8)
		img[:] = BACK
		Put(img, Fit(self.said, w - 8), (6, 15), DIM if self.channels else TEXT)
		y = TITLE_H
		labels = sorted(set(self.channels) | set(self.errors))
		rowH = ROW_H if not labels else max(24, min(ROW_H, (h - TITLE_H) // len(labels)))
		for label in labels:
			if y + rowH > h:
				break
			channel = self.channels.get(label)
			self.Row(img[y:y + rowH], label, channel, self.errors.get(label), self.dataAt.get(label.split(":")[0]), now)
			y += rowH
		with self.lock:
			self.picture = img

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
		stalled = max(STALLED_S, 2 * self.split + 1) if self.split else STALLED_S
		if dataAt is not None and now - dataAt > stalled:
			Put(img, "no new sound: {:.0f} s".format(now - dataAt), (6, 68), WARN, 0.4)
		else:
			Put(img, "{:g}-{:g} kHz".format(round(channel.band[0] / 1e3), round(channel.band[1] / 1e3)), (6, 68), DIM,
				0.4)
		# The spectrogram
		sw, sh = w - LEFT - 4, h - 4
		if sw < 8 or sh < 4:
			return
		db = channel.Picture()
		filled = db[np.isfinite(db)]
		if len(filled):
			middle = float(np.median(filled))
			channel.floor = middle if channel.floor is None else \
				channel.floor + FLOOR_FOLLOW * (middle - channel.floor)
		floor = channel.floor if channel.floor is not None else -120.0
		pic = Shrink(db, sh, sw)
		u8 = (np.clip((pic - floor) / self.rangeDb, 0, 1) * 255).astype(np.uint8)
		colors = cv2.applyColorMap(u8, cv2.COLORMAP_INFERNO)
		colors[pic <= -399] = 0 # no sound yet
		img[2:2 + sh, LEFT:LEFT + sw] = colors
		top, bottom = channel.band[1] / 1e3, channel.band[0] / 1e3
		Put(img, "{:g} kHz".format(round(top)), (LEFT + 3, 13), TEXT, 0.38)
		Put(img, "{:g}".format(round(bottom)), (LEFT + 3, h - 6), TEXT, 0.38)


def NextPiece(path, split_s):
	"""
	The piece RECORDER started after path, when it is there: RECORDER names
	each <prefix><its start, yymmddHHMMSS>_<number>.wav, so the number one
	up, started within the seconds a piece (split_s) and 2 s more make. None
	when path is named otherwise, or no such piece is there yet: the next
	listing (LOOK_EVERY_S) finds it then.
	"""
	named = RECORDER_NAME.match(os.path.basename(path))
	if named is None:
		return None
	prefix, stamp, number, ext = named.groups()
	try:
		start = datetime.datetime.strptime(stamp, "%y%m%d%H%M%S")
	except ValueError:
		return None
	following = str(int(number) + 1).zfill(len(number))
	folder = os.path.dirname(path)
	for k in range(int(split_s) + 3):
		name = "{}{}_{}{}".format(prefix, (start + datetime.timedelta(seconds=k)).strftime("%y%m%d%H%M%S"), following,
			ext)
		if os.path.exists(os.path.join(folder, name)):
			return os.path.join(folder, name)
	return None


def Split(folder):
	"""avisoft.json's split_s (campy/avisoft.py): how often RECORDER closes its files; 0 when not split or unknown."""
	try:
		with open(os.path.join(folder, "avisoft.json")) as f:
			return float(json.load(f).get("split_s") or 0)
	except (OSError, ValueError, TypeError, AttributeError):
		return 0.0


def Fit(text, width, size=0.42):
	# text, cut to width px (with ...)
	if cv2.getTextSize(text, FONT, size, 1)[0][0] <= width:
		return text
	while len(text) > 4 and cv2.getTextSize(text + "...", FONT, size, 1)[0][0] > width:
		text = text[:-4]
	return text + "..."
