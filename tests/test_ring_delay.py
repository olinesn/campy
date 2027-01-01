"""tools/ring_delay.py: reading RECORDER USGH's ring buffer (ring.wav) as RECORDER writes it, finding every rise of
the sync line once, and working out how far behind the reader was, from made-up rings, pulses and camera frames."""
import csv
import importlib.util
import json
import os
import struct
import threading
import time

import numpy as np
import pytest

from fake_recorder.ringwav import RingWriter

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("ring_delay", os.path.join(REPO, "tools", "ring_delay.py"))
ring_delay = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ring_delay)

RATE = 250000


class Ring(RingWriter):
	"""ring.wav as RECORDER USGH writes it (tests/fake_recorder/ringwav.py), two channels at RATE, written from numpy
	arrays; offs puts that value in its RING chunk instead of where the samples start (44), as no RECORDER would."""

	def __init__(self, path, frames, offs=None):
		super().__init__(path, RATE, 2, frames)
		if offs is not None:
			with open(path, "r+b") as f:
				raw = f.read()
				f.seek(raw.index(b"offs") + 8)
				f.write(struct.pack("<I", offs))

	def Write(self, samples, torn=None):
		super().Write(np.ascontiguousarray(samples, "<i2").tobytes(), torn)


def Audio(n, rises, high=37, seed=0):
	"""n frames of two channels of noise, with the sync line (bit 0 of channel 1) high for high samples from each of
	rises; channel 2's bit 0 is noise, and isn't the sync line."""
	rng = np.random.default_rng(seed)
	a = rng.integers(-3000, 3000, (n, 2)).astype(np.int16)
	line = np.zeros(n, np.int16)
	for r in rises:
		line[r:r + high] = 1
	a[:, 0] = (a[:, 0] & ~1) | line
	return a


def test_every_rise_is_read_once_in_order_round_and_round(tmp_path):
	# A 1,000-frame ring, written 6 times round in uneven blocks with a poll after each, so rises land on a block's
	# first sample, its last, across the wrap, and with one poll finding no new samples
	path = str(tmp_path / "ring.wav")
	sizes = [128, 300, 37, 450, 0, 1, 256, 99]
	cuts = np.cumsum([sizes[i % len(sizes)] for i in range(40)])
	cuts = cuts[cuts <= 6000]
	rises = sorted({5, 128, 427, 999, 1000, 1500, 2000, 2913} | {int(c) for c in cuts[3:12]} |
		{int(c) - 1 for c in cuts[14:20]})
	rises = [r for r, prev in zip(rises, [-100] + rises) if r - prev > 40] # each pulse 37 samples high, then low
	audio = Audio(int(cuts[-1]), rises)
	ring = Ring(path, 1000)
	reader = ring_delay.Reader(path)
	assert reader.Poll(10) == [] # first sight, at the pointer (0)
	got, start = [], 0
	for i, end in enumerate(cuts):
		ring.Write(audio[start:end])
		start = end
		got += [(frame, seen, before) for frame, seen, before in reader.Poll(20 + 10 * i)]
	assert [g[0] for g in got] == [r for r in rises if r >= 1]
	for frame, seen, before in got:
		i = int(np.searchsorted(cuts, frame, side="right")) # the block it was written in
		assert seen == 20 + 10 * i and before == seen - 10
	s = reader.stats
	assert (s["lapped"], s["changed_after_read"], s["not_ring"], s["went_back"], s["first_frame"]) == (0, 0, 0, 0, 0)
	assert s["read_bytes"] == int(cuts[-1]) * 4 and s["rises"] == len(got)
	assert reader.fmt == {"channels": 2, "rate": RATE, "block": 4, "bits": 16}


def test_on_first_sight_it_starts_at_the_pointer_and_a_ring_begun_again_from_its_own(tmp_path):
	path = str(tmp_path / "ring.wav")
	ring = Ring(path, 1000)
	ring.Write(Audio(700, [100, 600]))
	reader = ring_delay.Reader(path)
	assert reader.Poll(1) == [] and reader.stats["first_frame"] == 700
	ring.Write(Audio(200, [50], seed=1))
	assert [r[0] for r in reader.Poll(2)] == [750]
	# RECORDER started again into the folder: a new ring, behind the old pointer
	ring = Ring(path, 1000)
	ring.Write(Audio(300, [10], seed=2))
	assert reader.Poll(3) == [] and reader.stats["went_back"] == 1 and reader.stats["first_frame"] == 300
	ring.Write(Audio(100, [40], seed=3))
	assert [r[0] for r in reader.Poll(4)] == [340]


def test_far_behind_it_reads_only_the_newest_half_of_the_ring(tmp_path):
	path = str(tmp_path / "ring.wav")
	ring = Ring(path, 1000)
	reader = ring_delay.Reader(path)
	reader.Poll(1)
	ring.Write(Audio(400, [50, 250], seed=4))
	ring.Write(Audio(400, [100, 300], seed=5)) # 800 frames since the last poll: more than half
	assert [r[0] for r in reader.Poll(2)] == [500, 700] # frames 300-799 read: the rises at 50 and 250 left out
	assert reader.stats["lapped"] == 1 and reader.stats["changed_after_read"] == 0


def test_a_pointer_read_half_moved_is_read_again(tmp_path):
	# RECORDER moves its pointer's two values, its place in the ring (last) and its turns (loop), one after the other.
	# Once in 2 hours (Dell Pro Tower Plus, 15 December 2026) this reader found the new place with the old turns, a
	# whole ring back, as the pointer passed the ring's end: it started again from there, then read half a ring over
	# again, and had 3 pulses twice. A pointer that seems to have gone back, or on by more than half the ring, is
	# read again (here RECORDER finishes moving it meanwhile) until two reads agree: every rise once, when it came
	import itertools
	path = str(tmp_path / "ring.wav")
	rises = [150, 950, 1050, 1300, 1700, 1950, 2100, 2500, 2950, 3100, 3300, 3500, 3700, 4000, 4200]
	audio = Audio(4300, rises, seed=6)
	ring = Ring(path, 1000)
	ring.Write(audio[:900])
	ring.Write(audio[900:1100], torn="last") # its first sight: frame 100 of the ring's first turn, not its second
	reader = ring_delay.Reader(path)
	reader.wait = lambda s: ring.Point()
	assert reader.Poll(1) == [] and reader.stats["first_frame"] == 1100
	got = []
	for poll, (start, end, torn) in enumerate(((1100, 1500, None), (1500, 1900, None), (1900, 2150, "last"),
			(2150, 2500, None), (2500, 2900, None), (2900, 3200, "loop"), (3200, 3600, None), (3600, 3900, None)), 2):
		ring.Write(audio[start:end], torn=torn)
		got += [(frame, seen) for frame, seen, _ in reader.Poll(poll)]
	# A pointer read differently every time: nothing found this poll, and all of it at the next
	ring.Write(audio[3900:4300], torn="last")
	flips = itertools.cycle(["loop", "last"])
	reader.wait = lambda s: ring.Point(torn=next(flips))
	assert reader.Poll(10) == [] and reader.stats["pointer_unsure"] == 1
	reader.wait = lambda s: ring.Point()
	ring.Point()
	got += [(frame, seen) for frame, seen, _ in reader.Poll(11)]
	assert got == [(1300, 2), (1700, 3), (1950, 4), (2100, 4), (2500, 6), (2950, 7), (3100, 7), (3300, 8), (3500, 8),
		(3700, 9), (4000, 11), (4200, 11)]
	s = reader.stats
	assert (s["went_back"], s["lapped"], s["changed_after_read"], s["pointer_torn"], s["pointer_unsure"]) == \
		(0, 0, 0, 3, 1)


def test_a_file_that_is_no_ring_or_is_gone(tmp_path):
	plain = tmp_path / "plain.wav"
	plain.write_bytes(b"RIFF" + struct.pack("<I", 36) + b"WAVE" + b"fmt " + struct.pack("<I", 16) +
		struct.pack("<HHIIHH", 1, 2, RATE, RATE * 4, 4, 16) + b"data" + struct.pack("<I", 0))
	reader = ring_delay.Reader(str(plain))
	assert reader.Poll(1) == [] and reader.stats["not_ring"] == 1 and "RING" in reader.stats["not_ring_why"]
	moved = str(tmp_path / "moved.wav") # its RING chunk says the samples are elsewhere
	Ring(moved, 1000, offs=48)
	reader = ring_delay.Reader(moved)
	assert reader.Poll(1) == [] and "isn't RECORDER's" in reader.stats["not_ring_why"]
	reader = ring_delay.Reader(moved, sync_channel=3)
	assert reader.Poll(1) == [] and "no channel 3" in reader.stats["not_ring_why"]
	reader = ring_delay.Reader(str(tmp_path / "none.wav"))
	with pytest.raises(FileNotFoundError):
		reader.Poll(1)
	assert reader.stats["open_failed"] == 1


def Until(true, what, limit_s=60):
	"""Waits for true(): however long a busy computer holds the reader's thread up, to a limit only a fault reaches."""
	end = time.monotonic() + limit_s
	while not true():
		assert time.monotonic() < end, "not within {} s: {}".format(limit_s, what)
		time.sleep(0.005)


def test_read_logs_the_rises_and_stops_once_the_ring_is_removed(tmp_path, monkeypatch):
	# The reader opens the ring anew at each poll, so what no poll came for before the file is removed is never read.
	# This test removed it 0.1 s after the last block, and failed once on a busy computer (CI's Windows runner, 29
	# December 2026: the last 15 rises missing). So it follows how far the reader is, and removes the ring after that
	readers = []

	class Followed(ring_delay.Reader):
		def __init__(self, *args):
			super().__init__(*args)
			readers.append(self)

	monkeypatch.setattr(ring_delay, "Reader", Followed)
	path = str(tmp_path / "rec" / "audio" / "ring.wav")
	os.makedirs(os.path.dirname(path))
	out = str(tmp_path / "reader")
	rises = list(range(300, 24000, 700))
	audio = Audio(24000, rises)
	ring = Ring(path, 65536) # more than twice what is written: however late a poll on a busy computer, no lap
	done = {}
	t = threading.Thread(target=lambda: done.update(code=ring_delay.Main(["read", str(tmp_path / "rec" / "*" /
		"ring.wav"), "--out", out, "--poll-ms", "7", "--gone-s", "0.2", "--find-s", "5"])), daemon=True)
	t.start()
	Until(lambda: readers and readers[0].stats["first_frame"] is not None, "the reader's first look at the ring")
	for start in range(0, 24000, 1000): # a block every 13 ms, so blocks land between polls
		ring.Write(audio[start:start + 1000])
		time.sleep(0.013)
	Until(lambda: readers[0].at == ring.written, "everything written read")

	def Removed():
		try:
			os.remove(path)
		except PermissionError: # Windows won't remove a file another thread has open: again
			return False
		return True
	Until(Removed, "the ring removed")
	t.join(60)
	assert not t.is_alive() and done["code"] == 0
	stats = json.load(open(os.path.join(out, "ring-stats.json")))
	with open(os.path.join(out, "ring-rises.csv")) as f:
		rows = list(csv.DictReader(f))
	assert stats["first_frame"] == 0 and [int(r["frame"]) for r in rows] == rises
	assert [int(r["rise"]) for r in rows] == list(range(1, len(rows) + 1)) and stats["rises"] == len(rows)
	assert all(int(r["seen_ns"]) > int(r["prev_poll_ns"]) for r in rows if r["prev_poll_ns"])
	assert stats["format"]["rate"] == RATE and stats["lapped"] == 0 and stats["changed_after_read"] == 0
	assert stats["poll_ms"]["median"] >= 0 and stats["open_errors"].get("FileNotFoundError: 2", 0) >= 1


def test_delay_finds_how_long_after_each_pulse_the_reader_had_it(tmp_path):
	# Made-up: pulses 0.2-1 s apart on the audio's clock; the host's clock 50 ppm fast; a camera at 60 fps whose frames
	# reach campy 3 ms (plus up to 1 ms) after their trigger, one frame dropped; the ring 122,880 frames ahead of the
	# .wav, its reader started after the first 5 pulses, with a stray rise; each pulse had 30 to 49 ms after it
	rng = np.random.default_rng(7)
	pulse_s = 0.15 + np.cumsum(rng.uniform(0.2, 1.0, 200))
	wav_frames = np.round(pulse_s * RATE).astype(np.int64)
	h0 = 5_000_000_000_000

	def Host(audio_s):
		return h0 + (1 + 50e-6) * 1e9 * np.asarray(audio_s)
	rec = tmp_path / "rec"
	(rec / "audio" / "ch1").mkdir(parents=True)
	with open(rec / "audio" / "ch1" / "a_syncmatch.csv", "w", newline="") as f:
		w = csv.writer(f)
		w.writerow(["recorder_s", "width_ms", "pulse", "board_s", "residual_us", "note"])
		for k, s in enumerate(pulse_s):
			w.writerow([round(s, 7), 10, k, "", "", ""])
		w.writerow(["", "", 200, "", "", "missing"])
	trig_s = 0.1 + np.arange(9000) / 60 # trigger j + 1's time on the audio's clock
	with open(rec / "audio" / "ch1" / "a_frames.csv", "w", newline="") as f:
		w = csv.writer(f)
		w.writerow(["frame", "board_s", "recorder_s"])
		for k, s in enumerate(trig_s):
			w.writerow([k, "", round(s, 7)])
	cam = rec / "Camera0"
	cam.mkdir()
	frames = np.array([k for k in range(9000) if k != 500])
	np.save(cam / "frametimes.npy", np.vstack([frames, frames / 60.0]))
	np.save(cam / "hosttimes.npy", (Host(trig_s[frames]) + 3e6 + rng.uniform(0, 1e6, len(frames))).astype(np.int64))
	with open(cam / "aligned.csv", "w", newline="") as f:
		w = csv.writer(f)
		w.writerow(["frame", "trigger", "t_s"])
		for k in frames:
			w.writerow([k, k + 1, round(trig_s[k], 6)])
	late = np.array(30 + (np.arange(195) % 20), float) # ms after the pulse
	seen = Host(pulse_s[5:]) + late * 1e6
	ring_frames = list(wav_frames[5:] + 122880)
	seen_ns = list(seen.astype(np.int64))
	ring_frames.insert(50, ring_frames[49] + 1234) # a stray rise
	seen_ns.insert(50, seen_ns[49] + 1_000_000)
	folder = tmp_path / "reader"
	folder.mkdir()
	json.dump({"format": {"rate": RATE}}, open(folder / "ring-stats.json", "w"))
	with open(folder / "ring-rises.csv", "w", newline="") as f:
		w = csv.writer(f)
		w.writerow(["rise", "frame", "seen_ns", "prev_poll_ns"])
		for i, (fr, s) in enumerate(zip(ring_frames, seen_ns)):
			w.writerow([i + 1, fr, s, s - 10_000_000 if i else ""])
	assert ring_delay.Main(["delay", str(folder), str(rec)]) == 0
	d = json.load(open(folder / "delay.json"))
	assert (d["offset_frames"], d["matched"], d["ring_rises"], d["wav_pulses"]) == (122880, 195, 196, 200)
	assert d["camera"] == "Camera0" and d["camera_frames"] == 8999
	assert d["host_vs_audio_ppm"] == pytest.approx(50, abs=0.5)
	# From about the camera's fastest delivery (3 ms and the fastest 1 in 100 of its up to 1 ms more)
	fastest = 3.01
	assert d["seen_ms"]["median"] == pytest.approx(np.median(late) - fastest, abs=0.05)
	assert d["seen_ms"]["max"] == pytest.approx(late.max() - fastest, abs=0.05)
	assert d["before_ms"]["median"] == pytest.approx(np.median(late) - 10 - fastest, abs=0.05)
	assert d["seen_ms"]["n"] == 195 and d["before_ms"]["n"] == 194 # the first rise had no poll before it
	with open(folder / "ring-delays.csv") as f:
		rows = list(csv.DictReader(f))
	assert len(rows) == 196 and rows[50]["pulse"] == "0" and sum(r["pulse"] == "1" for r in rows) == 195
	assert float(rows[0]["wav_s"]) == pytest.approx(wav_frames[5] / RATE, abs=1e-6)


def test_offset_finds_each_file_of_a_split_recording():
	# RECORDER starts a new file at about 2 GB (71 minutes at 250 kHz), and each file counts its samples from its own
	# start, while the ring counts on from its own: the second file's pulses are thousands of rises into the ring (the
	# Dell Pro Tower Plus's 2-hour check, 15 December 2026). Before, only shifts from the ring's first 10 rises were
	# tried, all of them the first file's: the second file got a wrong shift, and 3 of its 4,948 pulses matched.
	rng = np.random.default_rng(11)
	pulse = np.round((0.15 + np.cumsum(rng.uniform(0.2, 1.0, 600))) * RATE).astype(np.int64)
	split = int(pulse[350]) + 1000 # the first file ends after 351 pulses, and the second goes on from there
	first, second = pulse[:351], pulse[351:] - split
	ring = list(pulse + 122880)
	ring.insert(400, ring[399] + 1234) # a stray rise, in the second file's stretch
	assert ring_delay.Offset(ring, first) == (122880, 351)
	assert ring_delay.Offset(ring, second) == (122880 + split, 249)
	# The reader started late, after the first 20 of the first file's pulses: still found
	assert ring_delay.Offset(ring[20:], first) == (122880, 331)


def test_delay_asks_which_wav_when_there_are_several(tmp_path, capsys):
	folder, rec = tmp_path / "reader", tmp_path / "rec"
	folder.mkdir()
	json.dump({"format": {"rate": RATE}}, open(folder / "ring-stats.json", "w"))
	(folder / "ring-rises.csv").write_text("rise,frame,seen_ns,prev_poll_ns\n")
	for ch in ("ch1", "ch2"):
		(rec / "audio" / ch).mkdir(parents=True)
		(rec / "audio" / ch / "a_syncmatch.csv").write_text("recorder_s\n")
	assert ring_delay.Main(["delay", str(folder), str(rec)]) == 2
	assert "give one as --syncmatch" in capsys.readouterr().err
