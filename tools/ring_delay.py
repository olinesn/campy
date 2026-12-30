"""How far behind a live reader of Avisoft RECORDER USGH's ring buffer is: from each sync pulse to the poll that had it.

    python tools/ring_delay.py read <ring.wav, or a glob> --out <folder> [--poll-ms 10] [--seconds S]
    python tools/ring_delay.py delay <folder> <recording> [--camera NAME] [--syncmatch FILE]

RECORDER lets no other program read the .wav files it is writing, but with its ring buffer on ([Ring] flags=1 in its
configuration) it also writes the audio as it comes into ring.wav, in its recording folder, and other programs may
read that while it records. The file: a 44-byte header; the samples, every channel, written round and round (4.19 s
for two channels at 250 kHz with RECORDER's buffersize of 1,048,576); then a TIME chunk and a RING chunk, whose four
sub-chunks (a tag, its size, its value) give "last" (the write pointer, in bytes from the first sample), "loop" (how
many times round), "offs" (where the samples start) and "size" (the ring's bytes). In the first lap the data chunk's
size is the bytes written so far, and the two chunks after it move along. RECORDER writes the samples before it moves
the pointer (RECORDER USGH 4.4.2.36 on a Dell Pro Tower Plus, 14 December 2026).

read: polls the ring every --poll-ms and logs each rise of the sync line (bit 0 of --sync-channel, where an
UltraSoundGate puts its digital input, wired to the trigger board's sync output) with when the poll that had it began,
on campy's host clock (campy.clock.HostNs). Run it on the computer that records, with campy-session: the cameras'
arrival times are on that clock too. From the pointer at first sight on, every new sample is read once. Two polls
more than half the ring apart leave out what is older ("lapped"), since RECORDER may be overwriting it. RECORDER
moves the pointer's two values one after the other, and once in 2 hours this reader found the new "last" with the old
"loop", a whole ring back, as the pointer passed the ring's end (Dell Pro Tower Plus, 15 December 2026); so a pointer
that seems to have gone back, or on by more than half the ring, and the first poll's, is read again 1 ms later, up to
5 times, until two reads agree, the second the same or a little on. It writes ring-rises.csv (rise, frame: counted
from the ring's first sample, seen_ns, prev_poll_ns: the poll before, which hadn't it) and ring-stats.json (the
format; polls; opens that failed, and why; lapped; went_back: a ring begun again; pointer_torn: polls whose pointer,
read again, wasn't what it first was; pointer_unsure: polls whose pointer read differently every time, which found
nothing and left it to the next; samples found changed after they were read, which should never happen), and stops
after --seconds, on Ctrl+C, or once the file has been gone for --gone-s (campy removes it after RECORDER closes). It
opens the file anew at each poll, since Windows won't remove one that is held open: if this program is held up as the
recording ends, what was written after its last poll before the removal is never read.

delay: once the recording's post step has matched the sync pulses (campy-syncmatch: <wav>_syncmatch.csv, and
<wav>_frames.csv with every frame's trigger on the audio's clock), works out when each pulse happened on the host
clock and how long after it the reader had it:
- The ring counts its frames from its own start, the .wav from its: the offset is the one that puts the most ring
  rises within 2 samples of the .wav's.
- One camera's frames reached campy (hosttimes.npy) at their trigger's time on the audio's clock, plus the camera's
  own delay (exposure, readout, transfer). A line host_ns = a + b x audio_s is fitted to every frame, with a set at
  the fastest 1 in 100: the delays are from about the camera's fastest delivery, so they leave out its few ms.
- For each ring rise that is a .wav pulse: from the pulse to the poll that had it (seen), and to the poll before
  (before): the reader got it between the two.
It writes delay.json and ring-delays.csv into the folder (or --out) and prints the summary.
"""
import argparse
import csv
import glob
import json
import os
import struct
import sys
import time

import numpy as np

TAGS = (b"last", b"loop", b"offs", b"size")
TAIL = 256 # bytes of the last samples read, checked unchanged at the next poll
AGAIN_S = 0.001 # a pointer that seems to have gone back, or on by over half the ring, is read again after this
TRIES = 5 # this many times at most, until two reads agree
NEAR = 2 # samples: a ring rise and a .wav rise this close are the same pulse
FASTEST = 1 # percent: the camera frames the host line is set at


class RingError(Exception):
	"""A file that isn't RECORDER's ring buffer, or not yet."""


def Chunks(f):
	"""{id: (offset of its data, its size)} for a RIFF/WAVE file's chunks, from their headers only."""
	f.seek(0)
	head = f.read(12)
	if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
		raise RingError("not a RIFF/WAVE file")
	out, at = {}, 12
	end = os.fstat(f.fileno()).st_size
	while at + 8 <= end:
		f.seek(at)
		h = f.read(8)
		if len(h) < 8:
			break
		cid, size = h[:4], struct.unpack("<I", h[4:])[0]
		out[cid] = (at + 8, size)
		at += 8 + size + (size & 1)
	return out


def Fields(raw):
	"""The RING chunk's {last, loop, offs, size}: four sub-chunks, each a tag, its size (4 or 8) and its value; None
	if any is missing."""
	found, at = {}, 0
	while at + 8 <= len(raw):
		tag, n = raw[at:at + 4], struct.unpack("<I", raw[at + 4:at + 8])[0]
		if tag in TAGS and n in (4, 8) and at + 8 + n <= len(raw):
			found[tag.decode()] = struct.unpack("<I" if n == 4 else "<Q", raw[at + 8:at + 8 + n])[0]
		at += 8 + n
	return found if len(found) == len(TAGS) else None


class Reader:
	"""Reads a ring.wav as RECORDER writes it, one Poll at a time, and finds the sync line's rises."""

	def __init__(self, path, sync_channel=1):
		self.path, self.sync = path, sync_channel
		self.fmt = None
		self.at = None # bytes read so far, every lap; None before the first look
		self.level = None # the sync line at the last sample read
		self.tail = None # (offset in the file, bytes) of the last samples read
		self.prev = None # when the last poll began
		self.stats = {"polls": 0, "open_failed": 0, "open_errors": {}, "not_ring": 0, "not_ring_why": None,
			"lapped": 0, "went_back": 0, "pointer_torn": 0, "pointer_unsure": 0, "changed_after_read": 0,
			"read_bytes": 0, "rises": 0, "first_frame": None}
		self.wait = time.sleep # between reads of a pointer read again

	def Poll(self, now_ns):
		"""One look at the file, begun at now_ns: [(frame, now_ns, the poll before's)] for each rise found."""
		self.stats["polls"] += 1
		rises = []
		try:
			with open(self.path, "rb") as f:
				rises = self.Look(f, now_ns)
		except RingError as e:
			self.stats["not_ring"] += 1
			self.stats["not_ring_why"] = str(e)
		except OSError as e:
			self.stats["open_failed"] += 1
			key = "{}: {}".format(type(e).__name__, getattr(e, "winerror", None) or e.errno)
			self.stats["open_errors"][key] = self.stats["open_errors"].get(key, 0) + 1
			raise
		finally:
			self.prev = now_ns
		self.stats["rises"] += len(rises)
		return rises

	def Pointer(self, f, ch=None):
		"""(where the samples start, the RING chunk's {last, loop, offs, size}) as the open file has them now."""
		ch = ch or Chunks(f)
		if b"RING" not in ch or b"data" not in ch:
			raise RingError("no RING chunk yet")
		f.seek(ch[b"RING"][0])
		ring = Fields(f.read(ch[b"RING"][1]))
		data_at = ch[b"data"][0]
		if ring is None or ring["offs"] != data_at or not ring["size"] or ring["size"] % self.fmt["block"] or \
				not 0 <= ring["last"] < ring["size"]:
			raise RingError("its RING chunk isn't RECORDER's: {}".format(ring))
		return data_at, ring

	def Again(self, f, written, size):
		"""The pointer (bytes written, every lap) once two reads of it agree, the second the same or a little on (it
		moves as RECORDER writes), from written, the one read first; None when none do. RECORDER moves the pointer's
		two values, last and loop, one after the other: a read between the two, as the pointer passes the ring's end,
		finds it a whole ring back or on."""
		for k in range(TRIES):
			self.wait(AGAIN_S)
			try:
				ring = self.Pointer(f)[1]
				now = ring["loop"] * size + ring["last"] if ring["size"] == size else None
			except RingError:
				now = None # read as RECORDER moved its chunks along (in the ring's first turn)
			if now is not None and written is not None and 0 <= now - written < size // 4:
				self.stats["pointer_torn"] += k > 0
				return now
			written = now
		return None

	def Look(self, f, now_ns):
		ch = Chunks(f)
		for need in (b"fmt ", b"data", b"RING"):
			if need not in ch:
				raise RingError("no {} chunk yet".format(need.decode().strip()))
		if self.fmt is None:
			f.seek(ch[b"fmt "][0])
			tag, channels, rate, _, block, bits = struct.unpack("<HHIIHH", f.read(16))
			if tag != 1 or bits != 16 or block != 2 * channels:
				raise RingError("not 16-bit PCM (format {}, {} bits)".format(tag, bits))
			if not 1 <= self.sync <= channels:
				raise RingError("no channel {}: the ring has {}".format(self.sync, channels))
			self.fmt = {"channels": channels, "rate": rate, "block": block, "bits": bits}
		block = self.fmt["block"]
		data_at, ring = self.Pointer(f, ch)
		size = ring["size"]
		written = ring["loop"] * size + ring["last"]
		if self.at is None or not 0 <= written - self.at <= size // 2:
			written = self.Again(f, written, size)
			if written is None:
				self.stats["pointer_unsure"] += 1
				return []
		if self.tail is not None and self.at is not None and 0 <= written - self.at <= size - TAIL:
			# Not yet written over: RECORDER writes the samples before it moves the pointer
			f.seek(self.tail[0])
			if f.read(len(self.tail[1])) != self.tail[1]:
				self.stats["changed_after_read"] += 1
		if self.at is None or written < self.at:
			# First sight, or a ring begun again: from its pointer on
			self.stats["went_back"] += self.at is not None
			self.at, self.level, self.tail = written, None, None
			self.stats["first_frame"] = written // block # rises after this one are read
			return []
		if written - self.at > size // 2:
			self.stats["lapped"] += 1
			self.at = written - size // 2 // block * block
			self.level = None
		new = written - self.at
		if not new:
			return []
		start = self.at % size
		f.seek(data_at + start)
		raw = f.read(min(new, size - start))
		if start + new > size:
			f.seek(data_at)
			raw += f.read(start + new - size)
		n = len(raw) // block
		raw = raw[:n * block]
		if not n:
			return []
		self.stats["read_bytes"] += len(raw)
		end = (start + len(raw)) % size
		keep = raw[-TAIL:]
		self.tail = (data_at + end - len(keep), keep) if end >= len(keep) else None
		frame = self.at // block
		line = (np.frombuffer(raw, "<i2").reshape(n, self.fmt["channels"])[:, self.sync - 1] & 1).astype(np.int8)
		if self.level is None:
			steps, first = np.diff(line), frame + 1
		else:
			steps, first = np.diff(np.concatenate(([self.level], line))), frame
		self.level = int(line[-1])
		self.at += len(raw)
		return [(int(first + k), now_ns, self.prev) for k in np.flatnonzero(steps == 1)]


def Read(args):
	from campy.clock import HostNs
	os.makedirs(args.out, exist_ok=True)
	t0, path = time.monotonic(), None
	while path is None:
		hits = sorted(glob.glob(args.ring, recursive=True))
		if hits:
			path = hits[0]
		elif time.monotonic() - t0 > args.find_s:
			print("ring_delay read: no {} after {:.0f} s".format(args.ring, args.find_s), file=sys.stderr)
			return 2
		else:
			time.sleep(0.25)
	print("ring_delay read: {}".format(path))
	reader = Reader(path, args.sync_channel)
	poll_ms, gone_since, seen, n = [], None, False, 0
	with open(os.path.join(args.out, "ring-rises.csv"), "w", newline="") as f:
		w = csv.writer(f)
		w.writerow(["rise", "frame", "seen_ns", "prev_poll_ns"])
		try:
			while args.seconds is None or time.monotonic() - t0 < args.seconds:
				t = HostNs()
				try:
					rises = reader.Poll(t)
					gone_since, seen = None, seen or reader.fmt is not None
				except FileNotFoundError:
					rises = []
					gone_since = gone_since or time.monotonic()
					if seen and time.monotonic() - gone_since > args.gone_s:
						print("ring_delay read: {} gone for {} s: done".format(path, args.gone_s))
						break
				except OSError:
					rises = []
				for frame, at, before in rises:
					n += 1
					w.writerow([n, frame, at, before if before is not None else ""])
				if rises:
					f.flush()
				poll_ms.append((HostNs() - t) / 1e6)
				time.sleep(args.poll_ms / 1000)
		except KeyboardInterrupt:
			pass
	stats = dict(reader.stats, path=path, format=reader.fmt, poll_every_ms=args.poll_ms)
	if poll_ms:
		a = np.array(poll_ms)
		stats["poll_ms"] = {"median": float(np.median(a)), "p99": float(np.percentile(a, 99)), "max": float(a.max())}
	with open(os.path.join(args.out, "ring-stats.json"), "w") as f:
		json.dump(stats, f, indent=1)
	print("ring_delay read: {} polls, {} rises, {} opens failed {}, {} lapped, {} pointers read wrong at first and put "
		"right, {} never read alike, {} changed after read".format(stats["polls"], stats["rises"], stats["open_failed"],
		stats["open_errors"] or "", stats["lapped"], stats["pointer_torn"], stats["pointer_unsure"],
		stats["changed_after_read"]))
	return 0


def Near(x, sorted_y, within=NEAR):
	"""For each of x, whether one of sorted_y is within that many."""
	if not len(sorted_y):
		return np.zeros(len(x), bool)
	i = np.clip(np.searchsorted(sorted_y, x), 1, max(1, len(sorted_y) - 1))
	return np.minimum(np.abs(sorted_y[i] - x), np.abs(sorted_y[i - 1] - x)) <= within


def Offset(ring_frames, wav_frames, within=NEAR, tries=10):
	"""(the frames to take from the ring's frame numbers to give the .wav's, how many ring rises it puts on a .wav
	rise): the shift that puts the most there, tried from each of tries .wav rises, spread over the file, to every ring
	rise. Spread over the .wav, not taken from the ring's first rises: when RECORDER splits a recording into several
	files, each counts from its own start while the ring counts on from its own, so a later file's pulses can be
	anywhere in the ring; and the reader may have started after a file's first pulses."""
	wav = np.sort(np.asarray(wav_frames, np.int64))
	ring = np.asarray(ring_frames, np.int64)
	best, best_n = None, -1
	if not len(wav) or not len(ring):
		return best, 0
	for j in np.unique(np.linspace(0, len(wav) - 1, tries).round().astype(int)):
		for off in np.unique(ring - wav[j]):
			n = int(Near(ring - off, wav, within).sum())
			if n > best_n:
				best, best_n = int(off), n
				if n >= min(len(wav), len(ring)):
					return best, best_n
		if 2 * best_n > min(len(wav), len(ring)):
			# More than half of them on one shift: the pulses' spacing is random, so no other shift does that
			break
	return best, best_n


def HostLine(audio_s_of_trigger, frame_numbers, triggers, host_ns, fastest=FASTEST):
	"""(a, b, delivery_ms above the fastest, frames used): host_ns = a + b x audio_s from one camera's frames.
	audio_s_of_trigger: {trigger number: its time on the audio's clock}; frame_numbers and host_ns: frametimes.npy's
	first row and hosttimes.npy, row by row; triggers: {frame number: its trigger number} (aligned.csv)."""
	xs, ys = [], []
	for k in range(min(len(frame_numbers), len(host_ns))):
		trig = triggers.get(int(frame_numbers[k]))
		if trig is None or trig != int(trig) or int(trig) not in audio_s_of_trigger:
			continue
		xs.append(audio_s_of_trigger[int(trig)])
		ys.append(host_ns[k])
	if len(xs) < 2:
		raise ValueError("{} camera frames have a trigger on the audio's clock: too few".format(len(xs)))
	xs, ys = np.array(xs), np.array(ys, np.float64)
	b = np.polyfit(xs, ys - ys[0], 1)[0]
	resid = ys - b * xs
	a = np.percentile(resid, fastest)
	return a, b, (resid - a) / 1e6, len(xs)


def Delays(ring_frames, seen_ns, before_ns, offset, rate, a, b, wav_frames, within=NEAR):
	"""For each ring rise: whether it is a .wav pulse, and ms from the pulse to the poll that had it, and to the one
	before (nan where there was none)."""
	ring = np.asarray(ring_frames, np.int64) - offset
	ok = Near(ring, np.sort(np.asarray(wav_frames, np.int64)), within)
	happened = a + b * (ring / rate)
	seen = (np.asarray(seen_ns, np.float64) - happened) / 1e6
	before = np.asarray(before_ns, np.float64)
	before = np.where(before > 0, (before - happened) / 1e6, np.nan)
	return ok, seen, before


def Summary(v):
	v = v[~np.isnan(v)]
	if not len(v):
		return None
	return {"median": float(np.median(v)), "p90": float(np.percentile(v, 90)), "p99": float(np.percentile(v, 99)),
		"max": float(v.max()), "min": float(v.min()), "n": int(len(v))}


def Delay(args):
	folder, rec = args.folder, args.recording
	with open(os.path.join(folder, "ring-stats.json")) as f:
		rate = json.load(f)["format"]["rate"]
	with open(os.path.join(folder, "ring-rises.csv")) as f:
		rises = list(csv.DictReader(f))
	ring_frames = [int(r["frame"]) for r in rises]
	seen = [int(r["seen_ns"]) for r in rises]
	before = [int(r["prev_poll_ns"]) if r["prev_poll_ns"] else 0 for r in rises]
	found = [args.syncmatch] if args.syncmatch else sorted(glob.glob(os.path.join(rec, "audio", "*", "*_syncmatch.csv")))
	if len(found) != 1:
		print("ring_delay delay: {} _syncmatch.csv files in {}; give one as --syncmatch".format(len(found),
			os.path.join(rec, "audio")), file=sys.stderr)
		return 2
	syncmatch = found[0]
	frames_csv = syncmatch[:-len("_syncmatch.csv")] + "_frames.csv"
	with open(syncmatch) as f:
		wav_frames = [round(float(r["recorder_s"]) * rate) for r in csv.DictReader(f) if r["recorder_s"]]
	with open(frames_csv) as f:
		audio_s_of_trigger = {int(r["frame"]) + 1: float(r["recorder_s"]) for r in csv.DictReader(f)}
	if args.camera:
		cam = os.path.join(rec, args.camera)
	else:
		cams = [d for d in sorted(glob.glob(os.path.join(rec, "*"))) if all(os.path.exists(os.path.join(d, n))
			for n in ("hosttimes.npy", "frametimes.npy", "aligned.csv"))]
		if not cams:
			print("ring_delay delay: no camera folder in {} with hosttimes.npy, frametimes.npy and aligned.csv".format(
				rec), file=sys.stderr)
			return 2
		cam = cams[0]
	with open(os.path.join(cam, "aligned.csv")) as f:
		triggers = {int(r["frame"]): float(r["trigger"]) for r in csv.DictReader(f)}
	frame_numbers = np.load(os.path.join(cam, "frametimes.npy"))[0]
	host = np.load(os.path.join(cam, "hosttimes.npy"))
	offset, on = Offset(ring_frames, wav_frames)
	a, b, delivery, used = HostLine(audio_s_of_trigger, frame_numbers, triggers, host)
	ok, d_seen, d_before = Delays(ring_frames, seen, before, offset, rate, a, b, wav_frames)
	out = args.out or folder
	with open(os.path.join(out, "ring-delays.csv"), "w", newline="") as f:
		w = csv.writer(f)
		w.writerow(["rise", "frame", "wav_s", "pulse", "seen_ms", "before_ms"])
		for i, r in enumerate(rises):
			w.writerow([r["rise"], r["frame"], round((ring_frames[i] - offset) / rate, 7), int(ok[i]),
				round(float(d_seen[i]), 3), "" if np.isnan(d_before[i]) else round(float(d_before[i]), 3)])
	result = {"ring_rises": len(ring_frames), "wav_pulses": len(wav_frames), "matched": int(ok.sum()),
		"offset_frames": offset, "offset_s": offset / rate, "rate": rate, "camera": os.path.basename(cam),
		"camera_frames": used, "host_vs_audio_ppm": (b / 1e9 - 1) * 1e6,
		"camera_delivery_ms": {"median": float(np.median(delivery)), "p99": float(np.percentile(delivery, 99))},
		"seen_ms": Summary(d_seen[ok]), "before_ms": Summary(d_before[ok]), "syncmatch": syncmatch}
	with open(os.path.join(out, "delay.json"), "w") as f:
		json.dump(result, f, indent=1)

	def Said(s):
		return "none" if s is None else "median {median:.1f}, 90% {p90:.1f}, 99% {p99:.1f}, max {max:.1f} (min " \
			"{min:.1f})".format(**s)
	print("ring rises {}, .wav pulses {}, offset {} frames ({:.3f} s): {} matched".format(len(ring_frames),
		len(wav_frames), offset, offset / rate, result["matched"]))
	print("{}: {} frames; host clock vs audio clock {:.1f} ppm; delivery above its fastest {}%: median {:.2f} ms, "
		"99% {:.2f} ms".format(result["camera"], used, result["host_vs_audio_ppm"], FASTEST,
		*result["camera_delivery_ms"].values()))
	print("from the pulse to the poll that had it (ms): " + Said(result["seen_ms"]))
	print("from the pulse to the poll before, which hadn't it (ms): " + Said(result["before_ms"]))
	return 0


def Main(argv=None):
	p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip(),
		formatter_class=argparse.RawDescriptionHelpFormatter)
	sub = p.add_subparsers(dest="command", required=True)
	r = sub.add_parser("read", help="poll ring.wav and log the sync line's rises")
	r.add_argument("ring", help="ring.wav, or a glob for it (e.g. 'D:/data/20*/audio/ring.wav', quoted)")
	r.add_argument("--out", required=True, help="the folder for ring-rises.csv and ring-stats.json")
	r.add_argument("--poll-ms", type=float, default=10.0, help="how often to look (10)")
	r.add_argument("--sync-channel", type=int, default=1, help="the channel whose bit 0 is the sync line (1)")
	r.add_argument("--seconds", type=float, default=None, help="stop after this long (default: Ctrl+C, or --gone-s)")
	r.add_argument("--find-s", type=float, default=120.0, help="how long to wait for the file to appear (120)")
	r.add_argument("--gone-s", type=float, default=5.0, help="stop once the file has been gone this long (5)")
	d = sub.add_parser("delay", help="from each sync pulse to the poll that had it")
	d.add_argument("folder", help="read's folder (ring-rises.csv, ring-stats.json)")
	d.add_argument("recording", help="the recording's folder, after its post step")
	d.add_argument("--camera", help="the camera folder whose frames time the pulses (default: the first)")
	d.add_argument("--syncmatch", help="the <wav>_syncmatch.csv (default: the only one in audio/*/)")
	d.add_argument("--out", help="where delay.json and ring-delays.csv go (default: the folder)")
	args = p.parse_args(argv)
	return Read(args) if args.command == "read" else Delay(args)


if __name__ == "__main__":
	sys.exit(Main())
