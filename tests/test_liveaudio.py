"""
campy-live-view's audio section (campy/liveaudio.py): Avisoft RECORDER
USGH's ring buffer (ring.wav), read as RECORDER writes it round and round,
and .wav files read as they grow; each channel's level and spectrogram, and
what the section says when there is nothing to show.
The files are made here, written in chunks as RECORDER writes them: a 44-byte
header whose sizes are 0 until the file is closed, then a chunk of its own
after the samples (as RECORDER's on 2026-12-10).
"""

import json, os, struct, threading, time, types

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from campy import liveaudio, liveview
from fake_recorder.ringwav import RingWriter

RATE = 250000


def header(rate=RATE, channels=1, bits=16, data=0, after=0):
	# A 44-byte header for data bytes of samples (and after bytes of other chunks after them)
	block = channels * bits // 8
	return (b"RIFF" + struct.pack("<I", 36 + data + after) + b"WAVE" + b"fmt " +
		struct.pack("<IHHIIHH", 16, 1, channels, rate, rate * block, block, bits) + b"data" + struct.pack("<I", data))


def tone(seconds, khz, amplitude, rate=RATE, start=0):
	t = (start + np.arange(int(seconds * rate))) / rate
	return amplitude * np.sin(2 * np.pi * khz * 1e3 * t)


def pcm(x):
	return np.round(np.clip(x, -1, 32767 / 32768) * 32768).astype("<i2")


class Recorder:
	"""A stand-in RECORDER: one channel's .wav file, written in chunks (Write), closed as RECORDER closes it (Close)."""

	def __init__(self, path, rate=RATE):
		os.makedirs(os.path.dirname(path), exist_ok=True)
		self.path, self.rate, self.bytes = path, rate, 0
		with open(path, "wb") as f:
			f.write(header(rate))

	def Write(self, samples):
		raw = pcm(samples).tobytes() if not isinstance(samples, bytes) else samples
		with open(self.path, "ab") as f:
			f.write(raw)
		self.bytes += len(raw)

	def Close(self, trailer=958):
		# The header's sizes, final, and RECORDER's own chunk after the samples (loud, were it read as sound)
		with open(self.path, "r+b") as f:
			f.seek(0, os.SEEK_END)
			f.write(b"avsf" + struct.pack("<I", trailer - 8) + b"\xff\x7f" * ((trailer - 8) // 2))
			f.seek(0)
			f.write(header(self.rate, data=self.bytes, after=trailer))


# -------------------------------------------------------------- reading a file being written

def test_a_growing_file_is_read_as_it_grows_whatever_its_chunks(tmp_path):
	# The header's sizes are 0 while RECORDER writes: the samples are read by the file's length, each once, in
	# order, a sample split across two writes too; bit 0 (the 416H's DIN) is 0
	rec = Recorder(str(tmp_path / "ch1" / "a.wav"))
	x = pcm(tone(0.2, 40, 0.3))
	raw = x.tobytes()
	tail = liveaudio.WavTail(rec.path)
	assert tail.Read(now=0.0).shape == (0, 1) # the header alone
	got, at, now = [], 0, 0.0
	for size in (1, 999, 4096, 3, 20000, 1, 12345):
		rec.Write(raw[at:at + size])
		at += size
		now += 0.05
		got.append(tail.Read(now=now))
	rec.Write(raw[at:])
	got.append(tail.Read(now=now + 0.05))
	samples = np.concatenate(got)[:, 0]
	assert len(samples) == len(x)
	assert np.array_equal(samples, (x & ~1) / 32768)
	assert tail.fmt["rate"] == RATE and tail.fmt["offset"] == 44


def test_a_closed_file_is_read_up_to_its_header_s_data_size(tmp_path):
	# Closed, the header's RIFF size is the file's length less 8: its data size is final, and RECORDER's chunk
	# after the samples (full scale, were it read as sound) is never read
	rec = Recorder(str(tmp_path / "ch1" / "a.wav"))
	tail = liveaudio.WavTail(rec.path)
	rec.Write(tone(0.1, 40, 0.1))
	assert len(tail.Read(now=0.0)) == 25000
	rec.Write(tone(0.1, 40, 0.1))
	rec.Close()
	x = tail.Read(now=0.1)
	assert len(x) == 25000 and np.abs(x).max() < 0.11
	assert len(tail.Read(now=0.2)) == 0
	# A file seen first once closed (the view opened after the recording): the samples alone
	x = liveaudio.WavTail(rec.path).Read(now=0.0)
	assert len(x) == 50000 and np.abs(x).max() < 0.11
	# A header kept up to date as the file is written: by its sizes, which are its length's
	kept = Recorder(str(tmp_path / "kept.wav"))
	tail = liveaudio.WavTail(kept.path)
	for k in range(3):
		kept.Write(tone(0.01, 40, 0.1))
		with open(kept.path, "r+b") as f:
			f.write(header(data=kept.bytes))
		assert len(tail.Read(now=k)) == 2500
	# A header whose sizes were written early and not since (not RECORDER's): by the file's length
	early = Recorder(str(tmp_path / "early.wav"))
	with open(early.path, "r+b") as f:
		f.write(header(data=10000))
	early.Write(tone(0.1, 40, 0.1))
	assert len(liveaudio.WavTail(early.path).Read(now=0.0)) == 25000


def test_a_new_file_and_a_file_made_again(tmp_path):
	rec = Recorder(str(tmp_path / "ch1" / "a.wav"))
	rec.Write(tone(0.02, 40, 0.1))
	tail = liveaudio.WavTail(rec.path)
	assert len(tail.Read(now=0.0)) == 5000
	Recorder(rec.path).Write(tone(0.01, 40, 0.1)) # made again, shorter: read from its start
	assert len(tail.Read(now=0.1)) == 2500


def test_a_file_that_is_not_a_wav_or_too_short_yet(tmp_path):
	path = tmp_path / "a.wav"
	path.write_bytes(b"RIFF")
	assert liveaudio.WavTail(str(path)).Read(now=0.0) is None # its header not all there yet
	path.write_bytes(b"not a wav file at all")
	with pytest.raises(liveaudio.WavError, match="not a .wav"):
		liveaudio.WavTail(str(path)).Read(now=0.0)
	path.write_bytes(header(bits=12))
	with pytest.raises(liveaudio.WavError, match="format"):
		liveaudio.WavTail(str(path)).Read(now=0.0)


@pytest.mark.parametrize("bits", [8, 24, 32])
def test_other_sample_sizes(tmp_path, bits):
	x = tone(0.01, 10, 0.5)
	if bits == 8:
		raw = np.round(x * 127 + 128).astype(np.uint8).tobytes()
	elif bits == 24:
		v = np.round(x * (1 << 23)).astype(np.int32)
		raw = np.stack([v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF], axis=1).astype(np.uint8).tobytes()
	else:
		raw = np.round(x * (1 << 31) * 0.999).astype("<i4").tobytes()
	path = tmp_path / "a.wav"
	path.write_bytes(header(bits=bits) + raw)
	got = liveaudio.WavTail(str(path)).Read(now=0.0)[:, 0]
	assert np.abs(got - x).max() < 0.01


def test_two_channels_in_one_file(tmp_path):
	left, right = pcm(tone(0.05, 30, 0.5)), pcm(tone(0.05, 90, 0.05))
	(tmp_path / "audio").mkdir()
	(tmp_path / "audio" / "both.wav").write_bytes(header(channels=2) + np.stack([left, right], 1).tobytes())
	section = liveaudio.Section(lambda: str(tmp_path / "audio"))
	section.Look(now=0.0)
	assert sorted(section.channels) == ["audio:1", "audio:2"]
	assert abs(section.channels["audio:1"].Strongest() - 30e3) < 500
	assert abs(section.channels["audio:2"].Strongest() - 90e3) < 500


# -------------------------------------------------------------- level and spectrogram

def test_the_level_peak_and_clipping():
	channel = liveaudio.Channel("ch1", RATE)
	assert channel.Level() is None and channel.Peak(0.0) is None
	channel.Add(pcm(tone(0.2, 40, 0.5)) / 32768, now=0.0)
	assert channel.Level() == pytest.approx(20 * np.log10(0.5 / np.sqrt(2)), abs=0.05) # -9.03 dBFS
	assert channel.Peak(0.0) == pytest.approx(-6.02, abs=0.05)
	assert not channel.Clipped(0.0)
	channel.Add(np.full(10, 32767 / 32768), now=1.0) # full scale
	assert channel.Clipped(1.0) and channel.Clipped(1.0 + liveaudio.CLIP_HOLD_S)
	assert not channel.Clipped(1.1 + liveaudio.CLIP_HOLD_S)
	assert channel.Peak(1.0) == pytest.approx(0.0, abs=0.01)
	channel.Add(np.full(RATE // 10, 0.001), now=1.5) # quieter: the peak held for PEAK_HOLD_S
	assert channel.Peak(1.5) == pytest.approx(0.0, abs=0.01) and channel.Level() == pytest.approx(-60, abs=0.1)
	channel.Add(np.full(100, 0.001), now=1.1 + liveaudio.PEAK_HOLD_S)
	assert channel.Peak(1.1 + liveaudio.PEAK_HOLD_S) == pytest.approx(-60, abs=0.1)


def test_a_channel_counts_its_samples_only_once_their_level_and_columns_are_made(monkeypatch):
	# Another thread (the window's, a test's) that sees the count must see what was made of every sample it counts.
	# The count went up first: a reader saw a new file's samples counted while the newest column was still the old
	# file's tone (test_the_section_reads_recorders_files_as_they_grow_in_its_own_thread, on CI's Windows and ARM
	# runners, 19 December 2026). Each FFT sees the count as it was before this Add
	channel = liveaudio.Channel("ch1", RATE)
	seen, rfft = [], np.fft.rfft

	def Watched(*a, **k):
		seen.append((channel.samples, len(channel.recent)))
		return rfft(*a, **k)

	monkeypatch.setattr(np.fft, "rfft", Watched)
	channel.Add(tone(0.05, 30, 0.2), now=0.0)
	assert seen == [(0, len(channel.recent))] and channel.samples == RATE // 20
	assert abs(channel.Strongest() - 30e3) < 500
	channel.Add(tone(0.05, 45, 0.2), now=0.05)
	assert seen[1] == (RATE // 20, len(channel.recent)) and channel.samples == RATE // 10
	assert abs(channel.Strongest() - 45e3) < 500
	channel.Add(tone(0.0001, 45, 0.2), now=0.1) # fewer samples than a column: counted all the same
	assert len(seen) == 2 and channel.samples == RATE // 10 + int(0.0001 * RATE)


def test_the_416h_sync_bit_is_not_sound():
	# Silence, with the trigger's pulses in bit 0 (DIN 1 on the sync channel): no level, no spectrogram
	bits = np.zeros(RATE // 10, "<i2")
	bits[(np.arange(len(bits)) // 2083) % 2 == 1] = 1 # 60 Hz pulses
	channel = liveaudio.Channel("ch1", RATE)
	channel.Add(liveaudio.Decode(bits.tobytes(), dict(kind=1, bits=16, channels=1))[:, 0])
	assert channel.Level() < -150


@pytest.mark.parametrize("khz", [25, 42.5, 70, 110])
def test_the_spectrogram_shows_a_tone_at_its_frequency(khz):
	# A call-like tone in noise: the strongest bin, and the picture's brightest row, at its frequency
	rng = np.random.default_rng(0)
	x = tone(0.5, khz, 0.05) + rng.normal(0, 0.002, int(0.5 * RATE))
	channel = liveaudio.Channel("ch1", RATE)
	channel.Add(pcm(x) / 32768)
	bin_hz = RATE / channel.nfft
	assert abs(channel.Strongest() - khz * 1e3) <= bin_hz
	picture = channel.Picture() # highest frequency at the top
	assert picture.shape == (len(channel.bins), int(liveaudio.SECONDS / liveaudio.COLUMN_S))
	filled = picture[:, -50:] # the newest half second, at the right
	assert np.isfinite(filled).all() and np.isnan(picture[:, :400]).all()
	row = int(np.argmax(filled.mean(axis=1)))
	low, high = channel.band
	assert abs(high - row * (high - low) / (len(channel.bins) - 1) - khz * 1e3) <= bin_hz
	# Its level in the picture: a 0.05 sine's peak bin, -26 dB of full scale
	assert filled.max() == pytest.approx(20 * np.log10(0.05), abs=1.5)
	assert channel.band == (pytest.approx(20e3, abs=bin_hz), 125e3)


def test_columns_come_whatever_the_chunks():
	# 10 ms a column: what does not fill one waits for the next samples
	channel = liveaudio.Channel("ch1", RATE)
	x = pcm(tone(0.105, 60, 0.1)) / 32768
	for chunk in np.array_split(x, 37):
		channel.Add(chunk)
	assert np.isfinite(channel.columns[:, 0]).sum() == 10 and len(channel.carry) == 1250


def test_the_level_is_the_last_level_s_whatever_the_pieces_it_came_in():
	# RECORDER's ring moves on 8,192 samples (33 ms at 250 kHz) at a time, less than LEVEL_S (0.1 s): the level is the
	# RMS of the last LEVEL_S of samples, over the pieces they came in, however loud each was
	channel = liveaudio.Channel("ch1", RATE)
	keep = int(liveaudio.LEVEL_S * RATE)
	fed = np.zeros(0, np.float32)
	for k, amplitude in enumerate([0.5, 0.05, 0.2, 0.01, 0.3, 0.02, 0.02, 0.4]):
		piece = (pcm(tone(STEP / RATE, 40, amplitude, start=len(fed))) / 32768).astype(np.float32)
		channel.Add(piece, now=k * STEP / RATE)
		fed = np.concatenate([fed, piece])
		want = 10 * np.log10(np.mean(fed[-keep:].astype(np.float64) ** 2))
		assert channel.Level() == pytest.approx(want, abs=0.05), k
	# The last piece alone (0.4) would be -11 dBFS; the last 0.1 s (0.3, 0.02, 0.02 and 0.4) is about -13
	assert channel.Level() < 20 * np.log10(0.4 / np.sqrt(2)) - 1


def test_after_a_hold_up_the_newest_columns_hold_the_newest_sound(tmp_path):
	# A view held up while RECORDER's file grows: WavTail then gives up to 2 x back_s (10 s) at once, more than the
	# columns a channel keeps (the picture's SECONDS and TAPE_EXTRA_S: 6 s). Of them, the newest are kept, in order: the
	# picture's right end, and the newest column, the newest sound. The file is grown by the tests' stand-in RECORDER,
	# read by WavTail, as the section reads a channel's file
	rec = Recorder(str(tmp_path / "ch1" / "audio_1.wav"))
	rec.Write(tone(0.1, 30, 0.2))
	tail = liveaudio.WavTail(rec.path)
	channel = liveaudio.Channel("ch1", RATE)
	channel.Add(tail.Read(now=0.0)[:, 0], now=0.0)
	assert channel.made == 10
	rec.Write(tone(7.0, 30, 0.2, start=int(0.1 * RATE))) # the hold-up: 7 s at 30 kHz, then 1 s at 90 kHz
	rec.Write(tone(1.0, 90, 0.2, start=int(7.1 * RATE)))
	x = tail.Read(now=8.0)[:, 0]
	assert len(x) == 8 * RATE and len(x) > len(channel.columns) * channel.column # more than it keeps
	channel.Add(x, now=8.0)
	assert channel.made == 810
	assert abs(channel.Strongest() - 90e3) < 500
	picture = channel.Picture() # columns 310 to 809, oldest first; 710 on: 90 kHz
	assert picture.shape[1] == 500 and np.isfinite(picture).all()
	hz = channel.bins[::-1][np.argmax(picture, axis=0)] * RATE / channel.nfft
	bin_hz = RATE / channel.nfft
	assert np.all(np.abs(hz[-99:] - 90e3) <= bin_hz) and np.all(np.abs(hz[:-101] - 30e3) <= bin_hz)


def test_the_colours_floor_follows_a_change_of_loudness_over_about_floor_s():
	# The colours' floor is the median of the columns, followed over about FLOOR_S (0.25 s): sound 40 dB louder all
	# at once moves it a third of the way in 0.1 s, about 63% in FLOOR_S, nearly all in four times that
	rng = np.random.default_rng(5)
	quiet, loud = rng.normal(0, 0.001, 6 * RATE), rng.normal(0, 0.1, 6 * RATE)
	channel = liveaudio.Channel("ch1", RATE)
	channel.Add(quiet, now=0.0)
	low = channel.Floor(0.0)
	alone = liveaudio.Channel("ch1", RATE) # the floor of the loud sound alone
	alone.Add(loud, now=0.0)
	high = alone.Floor(0.0)
	assert high - low == pytest.approx(40, abs=1)
	channel.Add(loud, now=0.0) # the whole picture loud
	t = np.arange(1, 21) * liveaudio.FLOOR_EVERY_S
	gone = np.array([(channel.Floor(now) - low) / (high - low) for now in t])
	assert 0.2 < gone[0] < 0.5 # 1 - exp(-0.4): 0.33
	assert 0.5 < np.interp(liveaudio.FLOOR_S, t, gone) < 0.75 # 1 - exp(-1): 0.63
	assert np.all(np.diff(gone) > 0) and gone[9] > 0.95 and gone[-1] == pytest.approx(1, abs=0.01)


# -------------------------------------------------------------- the section

def section_at(folder, **kw):
	return liveaudio.Section(lambda: folder, **kw)


def test_the_section_says_why_when_there_is_nothing_to_show(tmp_path):
	none = section_at(None)
	none.Look()
	assert "no recording yet" in none.said and none.Picture() is not None
	recording = tmp_path / "2026-12-10_16-14-36"
	recording.mkdir()
	audio = str(recording / "audio")
	section = section_at(audio)
	section.Look(now=0.0)
	assert "none in this recording" in section.said and "avisoft" in section.said
	os.makedirs(os.path.join(audio, "ch1"))
	section.Look(now=liveaudio.LOOK_EVERY_S) # listed again: a folder, no file yet
	assert "waiting for RECORDER's .wav files" in section.said
	assert section.Picture().shape == (section.size[1], section.size[0], 3)
	# A file that cannot be read: said on its row, never the view's end
	with open(os.path.join(audio, "ch1", "a.wav"), "wb") as f:
		f.write(b"this is not a wav file, but is long enough")
	section.Look(now=2 * liveaudio.LOOK_EVERY_S)
	assert "not a .wav" in section.errors["ch1"]
	section.Want(700, section.Height(1))
	section.Look(now=2.1 * liveaudio.LOOK_EVERY_S)
	picture = section.Picture()
	assert picture.shape == (liveaudio.TITLE_H + liveaudio.ROW_H, 700, 3)
	red = np.all(picture == liveaudio.WARN, axis=-1) | (np.abs(picture.astype(int) - liveaudio.WARN).sum(-1) < 60)
	assert red.any() # the row says it in red


def test_the_section_reads_recorders_files_as_they_grow_in_its_own_thread(tmp_path):
	# Two channels' files written in chunks while the section's thread reads them: each channel's level and
	# spectrogram, a tone apiece; then a channel's next file
	audio = tmp_path / "audio"
	one, two = Recorder(str(audio / "ch1" / "audio_1.wav")), Recorder(str(audio / "ch2" / "audio_2.wav"))
	section = section_at(str(audio), every_s=0.01)
	section.Want(900, section.Height(2))
	section.Start()
	try:
		assert section.Running()
		written = 0
		for k in range(40): # 0.4 s of audio, 10 ms a chunk
			n = RATE // 100
			one.Write(tone(0.01, 45, 0.2, start=written))
			two.Write(tone(0.01, 80, 0.02, start=written))
			written += n
			time.sleep(0.005)
		deadline = time.monotonic() + 10
		while time.monotonic() < deadline and min((c.samples for c in section.channels.values()), default=0) < written:
			time.sleep(0.02)
		ch1, ch2 = section.channels["ch1"], section.channels["ch2"]
		assert ch1.samples == ch2.samples == written
		assert ch1.Level() == pytest.approx(20 * np.log10(0.2 / np.sqrt(2)), abs=0.1)
		assert ch2.Level() == pytest.approx(20 * np.log10(0.02 / np.sqrt(2)), abs=0.2)
		assert abs(ch1.Strongest() - 45e3) < 500 and abs(ch2.Strongest() - 80e3) < 500
		assert "250 kHz" in section.said and str(audio) in section.said
		picture = section.Picture()
		assert picture.shape == (section.Height(2), 900, 3)
		# The spectrogram's right end (the newest) is lit, its left (5 s ago: no sound yet) black: below its "125 kHz"
		# label and right of it (the label's width is OpenCV's font's, which differs between versions)
		rows = [liveaudio.TITLE_H + 18, liveaudio.TITLE_H + liveaudio.ROW_H + 18]
		for y in rows:
			assert picture[y:y + 50, 880:895].max() > 100 and picture[y:y + 50, liveaudio.LEFT + 80:300].max() < 30
		# RECORDER's next file for ch1: read from its start, the spectrogram going on
		time.sleep(0.02) # a later modification time
		three = Recorder(str(audio / "ch1" / "audio_3.wav"))
		three.Write(tone(0.05, 30, 0.2))
		deadline = time.monotonic() + 5
		while time.monotonic() < deadline and section.tails["ch1"].path != three.path:
			time.sleep(0.05)
		while time.monotonic() < deadline and ch1.samples < written + RATE // 20:
			time.sleep(0.02)
		assert section.channels["ch1"] is ch1 and ch1.samples == written + RATE // 20
		assert abs(ch1.Strongest() - 30e3) < 500
		assert len(section.lookMs) > 5
	finally:
		section.Stop()
	assert not section.Running()


def test_a_file_that_stops_growing_is_said(tmp_path):
	rec = Recorder(str(tmp_path / "audio" / "ch1" / "a.wav"))
	rec.Write(tone(0.1, 40, 0.1))
	section = section_at(str(tmp_path / "audio"))
	section.Look(now=0.0)
	rec.Write(tone(0.1, 40, 0.1))
	section.Look(now=0.1) # grew
	section.Look(now=0.2 + liveaudio.STALLED_S)
	tail = section.tails["ch1"]
	assert tail.grewAt == 0.1
	picture = section.Picture()
	row = picture[liveaudio.TITLE_H:liveaudio.TITLE_H + liveaudio.ROW_H, :liveaudio.LEFT]
	assert (np.abs(row.astype(int) - liveaudio.WARN).sum(-1) < 60).any() # "not growing", in red


# -------------------------------------------------------------- RECORDER's ring buffer (avisoft.ring)

class Locks:
	"""RECORDER's hold on the file it writes: no other program can open it (a sharing violation on Windows, which
	Python gives as PermissionError), whatever the way of opening it (Dell Pro Tower Plus, 10 December 2026)."""

	def __init__(self, monkeypatch):
		import builtins
		self.held, self.real = set(), builtins.open
		monkeypatch.setattr(liveaudio, "open", self.Open, raising=False)

	def Open(self, path, *args, **kwargs):
		if os.path.normcase(str(path)) in self.held:
			raise PermissionError(13, "Permission denied", str(path))
		return self.real(path, *args, **kwargs)

	def Hold(self, path):
		self.held = {os.path.normcase(str(path))}


def frames(n, start=0, channels=2):
	"""n frames of channels' 16-bit samples, each its own (its frame number and channel), bit 0 high on the first
	channel (the 416H's DIN): (the bytes, the samples as the section reads them)."""
	k = np.arange(start, start + n)[:, None] * channels + np.arange(channels)
	x = ((k * 7919) % 60000 - 30000).astype("<i2")
	x[:, 0] |= 1
	return x.tobytes(), (x & ~1).astype(np.float32) / 32768


def test_the_ring_buffer_is_read_as_recorder_writes_it_round_and_round(tmp_path):
	# Every sample once, in order, across three laps, whatever the steps: the pointer's wrap, a step that wraps, the
	# first lap's data chunk growing (its size the bytes so far, the TIME and RING chunks moving along after it)
	ring = RingWriter(str(tmp_path / "ring.wav"), RATE, 2, 8192 * 4) # a ring of 4 of RECORDER's blocks
	tail = liveaudio.RingTail(ring.path)
	got, want, at = [], [], 0
	assert tail.Read().shape == (0, 2) # nothing written yet
	for n in [8192] * 3 + [5000, 11384, 8192, 3, 8189] + [8192] * 6 + [20000, 7]:
		raw, x = frames(n, at)
		ring.Write(raw)
		want.append(x)
		at += n
		got.append(tail.Read())
	assert ring.written // ring.size >= 3
	assert np.array_equal(np.concatenate(got), np.concatenate(want))
	assert tail.skipped == 0 and tail.fmt["rate"] == RATE and tail.fmt["channels"] == 2
	assert tail.Read().shape == (0, 2) # nothing new


def test_on_first_sight_the_ring_is_read_from_its_last_seconds(tmp_path):
	ring = RingWriter(str(tmp_path / "ring.wav"), 25000, 1, 25000) # a 1 s ring
	raw, x = frames(10000, channels=1)
	ring.Write(raw) # 0.4 s, in the first lap
	assert np.array_equal(liveaudio.RingTail(ring.path).Read(back_s=5), x) # all there is
	assert np.array_equal(liveaudio.RingTail(ring.path).Read(back_s=0.1), x[-2500:])
	raw, x = frames(25000, 10000, channels=1)
	ring.Write(raw) # a full lap more: at most three quarters of the ring (RECORDER may be writing over the oldest)
	assert np.array_equal(liveaudio.RingTail(ring.path).Read(back_s=5), x[-int(25000 * liveaudio.RING_MOST):])


def test_far_behind_the_ring_reader_goes_on_from_its_newest_three_quarters(tmp_path):
	# The view held up for more than three quarters of the ring: the oldest of it may be being written over, so the
	# reader goes on from the newest three quarters, and counts it (the summary's audio_ring skipped)
	ring = RingWriter(str(tmp_path / "ring.wav"), 25000, 1, 25000)
	tail = liveaudio.RingTail(ring.path)
	tail.Read()
	raw, x = frames(15000, channels=1)
	ring.Write(raw)
	assert np.array_equal(tail.Read(), x) and tail.skipped == 0 # 0.6 of the ring, read as one
	ring.Write(frames(25000, 15000, channels=1)[0])
	raw, x = frames(15000, 40000, channels=1)
	ring.Write(raw)
	got = tail.Read()
	assert tail.skipped == 1 and len(got) == int(25000 * liveaudio.RING_MOST) and np.array_equal(got[-15000:], x)


def test_a_ring_begun_again_or_not_a_ring(tmp_path):
	path = str(tmp_path / "ring.wav")
	ring = RingWriter(path, 25000, 1, 25000)
	ring.Write(frames(20000, channels=1)[0])
	tail = liveaudio.RingTail(path)
	assert len(tail.Read(back_s=5)) == int(25000 * liveaudio.RING_MOST)
	# RECORDER started again into the folder: a new ring, its pointer behind the one read: read from its start
	ring = RingWriter(path, 25000, 1, 25000)
	raw, x = frames(3000, channels=1)
	ring.Write(raw)
	assert np.array_equal(tail.Read(back_s=5), x)
	# No RING chunk yet (RECORDER writing its header): nothing yet, said by the section as waiting
	with open(path, "r+b") as f:
		f.truncate(44 + 3000 * 2 + 84)
	assert liveaudio.RingTail(path).Read() is None
	# A RING chunk that isn't RECORDER's ring as this reads it: said, never misread as sound
	with open(path, "r+b") as f:
		f.seek(0, os.SEEK_END)
		f.write(b"RING" + struct.pack("<I", 8) + b"last" + struct.pack("<I", 7))
	with pytest.raises(liveaudio.WavError, match="not a ring buffer"):
		liveaudio.RingTail(path).Read()


def test_a_pointer_read_half_moved_is_read_again(tmp_path):
	# RECORDER moves its pointer's two values, its place in the ring (last) and its turns (loop), one after the other.
	# A test reader once found the new place with the old turns as the pointer passed the ring's end, a whole ring
	# back (Dell Pro Tower Plus, 15 December 2026), and the viewer once skipped ahead. A pointer that seems to have gone
	# back, or on by more than half the ring, is read again (here RECORDER finishes moving it meanwhile) until two
	# reads agree; every sample is still read once, in order
	import itertools
	ring = RingWriter(str(tmp_path / "ring.wav"), 25000, 1, 25000)
	tail = liveaudio.RingTail(ring.path)
	tail.wait = lambda s: ring.Point()
	ring.Write(frames(20000, channels=1)[0])
	assert len(tail.Read(back_s=5)) == int(25000 * liveaudio.RING_MOST)
	at = 20000
	for n, torn in ((10000, "last"), (15000, None), (10000, "loop"), (5000, None), (10000, None)):
		raw, x = frames(n, at, channels=1)
		ring.Write(raw, torn) # "last": 5,000 frames into the ring's second turn read as its first's
		at += n
		assert np.array_equal(tail.Read(), x), torn
	assert (tail.torn, tail.skipped, tail.unsure) == (2, 0, 0)
	# A pointer read differently every time (a whole ring back, then on): nothing read this look, all of it at the next
	raw, x = frames(10000, at, channels=1) # across the ring's end again
	ring.Write(raw, "last")
	flips = itertools.cycle(["loop", "last"])
	tail.wait = lambda s: ring.Point(torn=next(flips))
	assert tail.Read().shape == (0, 1) and tail.unsure == 1
	ring.Point()
	assert np.array_equal(tail.Read(), x) and (tail.torn, tail.skipped, tail.unsure) == (2, 0, 1)


def test_the_section_reads_recorders_ring_buffer_in_its_own_thread(tmp_path):
	# With avisoft.ring, RECORDER writes ring.wav beside its channels' folders, and holds the channels' own files: the
	# section reads the ring, every channel from it (named as RECORDER's folders are), the 416H's sync bit not sound.
	# RECORDER's blocks (8,192 samples) come every 33 ms, between the section's looks as well as on them
	audio = tmp_path / "audio"
	(audio / "ch1").mkdir(parents=True)
	(audio / "ch2").mkdir()
	(audio / "avisoft.json").write_text(json.dumps({"ring": True, "started": 1.0, "stopped": None}))
	ring = RingWriter(str(audio / "ring.wav"), RATE, 2, 1 << 20)
	section = section_at(str(audio), every_s=0.02)
	section.Want(900, section.Height(2))
	section.Start()
	try:
		written = 0
		for k in range(16): # 0.5 s, a block every 33 ms
			t = (written + np.arange(8192)) / RATE
			x = np.stack([0.2 * np.sin(2 * np.pi * 45e3 * t), 0.02 * np.sin(2 * np.pi * 80e3 * t)], 1)
			raw = pcm(x)
			raw[:, 0] |= 1 # the sync line high: not sound
			ring.Write(raw.tobytes())
			written += 8192
			time.sleep(0.033)
		deadline = time.monotonic() + 10
		while time.monotonic() < deadline and min((c.samples for c in section.channels.values()), default=0) < written:
			time.sleep(0.02)
		assert sorted(section.channels) == ["ch1", "ch2"]
		ch1, ch2 = section.channels["ch1"], section.channels["ch2"]
		assert ch1.samples == ch2.samples == written
		assert ch1.Level() == pytest.approx(20 * np.log10(0.2 / np.sqrt(2)), abs=0.1)
		assert ch2.Level() == pytest.approx(20 * np.log10(0.02 / np.sqrt(2)), abs=0.2)
		assert abs(ch1.Strongest() - 45e3) < 500 and abs(ch2.Strongest() - 80e3) < 500
		assert "RECORDER's ring buffer" in section.said and "250 kHz" in section.said and not section.errors
		assert section.ring.moves >= 2 and section.ring.skipped == 0
	finally:
		section.Stop()


def test_the_section_waits_for_the_ring_then_goes_on_to_the_channels_files_once_it_is_removed(tmp_path, monkeypatch):
	locks = Locks(monkeypatch)
	audio = tmp_path / "audio"
	(audio / "ch1").mkdir(parents=True)
	(audio / "avisoft.json").write_text(json.dumps({"ring": True, "started": 1.0, "stopped": None}))
	rec = Recorder(str(audio / "ch1" / "audio_1.wav"))
	rec.Write(tone(0.2, 40, 0.1))
	locks.Hold(rec.path) # RECORDER writing it
	section = section_at(str(audio))
	section.Look(now=0.0)
	assert "waiting for RECORDER's ring buffer (ring.wav)" in section.said and not section.errors
	ring = RingWriter(str(audio / "ring.wav"), RATE, 1, 1 << 16)
	section.Look(now=0.05)
	assert "RECORDER's ring buffer" in section.said and not section.channels # begun, nothing written yet
	ring.Write(pcm(tone(0.1, 40, 0.1)).tobytes())
	section.Look(now=0.1)
	assert section.channels["ch1"].samples == RATE // 10
	# A moment RECORDER won't let the ring be read: counted, the picture kept, said only if it lasts (no new sound)
	locks.Hold(ring.path)
	section.Look(now=0.15)
	assert section.refused == 1 and not section.errors and section.channels["ch1"].samples == RATE // 10
	locks.Hold(rec.path)
	# RECORDER closed: campy removes the ring, and the section goes on with the channel's own file, closed now
	rec.Close()
	locks.held = set()
	os.remove(ring.path)
	(audio / "avisoft.json").write_text(json.dumps({"ring": True, "started": 1.0, "stopped": 2.0}))
	section.Look(now=1.2)
	assert section.ring is None and section.channels["ch1"].samples == RATE // 5 and "ring buffer" not in section.said
	assert section.lastRing.moves == 1 # kept for the summary's audio_ring


def test_a_file_recorder_holds_says_to_turn_its_ring_buffer_on(tmp_path, monkeypatch):
	locks = Locks(monkeypatch)
	rec = Recorder(str(tmp_path / "audio" / "ch1" / "audio_1.wav"))
	rec.Write(tone(0.1, 40, 0.1))
	locks.Hold(rec.path)
	section = section_at(str(tmp_path / "audio"))
	section.Look(now=0.0)
	assert "Permission denied" in section.errors["ch1"] and "avisoft.ring" in section.errors["ch1"]


def test_a_band_above_the_files_nyquist():
	channel = liveaudio.Channel("ch1", 44100)
	assert channel.band[1] == 22050 and channel.band[0] >= 20000 # 20-22 kHz of it
	low = liveaudio.Channel("ch1", 22050)
	assert low.band[0] > 0 and low.band[1] == 11025 # all of it


# -------------------------------------------------------------- the strip's pace (smooth, as the cameras)

class Clock:
	"""The section's clock, the test's own: liveaudio's time.perf_counter (Now, which also times the looks: 0 ms
	here), and its sleep (between reads of a ring's pointer) moving it on. Its time.monotonic moves on only every
	tick, as on Windows before Python 3.13 (1/64 s: GetTickCount64), to show the section doesn't place the strip by
	it."""

	def __init__(self, monkeypatch, tick=1 / 64):
		self.now = 0.0
		monkeypatch.setattr(liveaudio, "time", types.SimpleNamespace(perf_counter=lambda: self.now,
			monotonic=lambda: self.now // tick * tick, sleep=self.Sleep))

	def Sleep(self, seconds):
		self.now += seconds


STEP = 8192 # RECORDER moves its ring's pointer every 8,192 samples (33 ms at 250 kHz)


class Steps:
	"""RECORDER writing two channels into ring.wav (by the tests' writer, as the stand-in RECORDER writes it), a
	step at a time, each written its delay after its last sample was recorded (Due), at the earliest the step before
	it; a 60 kHz call at call_s in the sound."""

	def __init__(self, path, delay, call_s=1.0):
		self.ring = RingWriter(path, RATE, 2, 1 << 20)
		self.delay, self.call_s, self.steps, self.due = delay, call_s, 0, delay(0)

	def Write(self, now):
		"""The steps due by now; how many."""
		n = 0
		while now >= self.due:
			t = (self.steps * STEP + np.arange(STEP)) / RATE
			x = np.random.default_rng(self.steps).normal(0, 0.003, STEP)
			call = (t >= self.call_s) & (t < self.call_s + 0.02)
			x[call] += 0.3 * np.sin(2 * np.pi * 60e3 * t[call])
			self.ring.Write(pcm(np.stack([x, x], 1)).tobytes())
			self.steps += 1
			self.due = max(self.due, self.delay(self.steps))
			n += 1
		return n


def CallX(picture, row=0):
	# Where the call's left edge is in a channel's strip (x in the section's picture, right of its kHz labels); None
	y = liveaudio.TITLE_H + row * liveaudio.ROW_H + 2
	lit = picture[y:y + liveaudio.ROW_H - 4, liveaudio.LEFT + 80:].astype(int).sum(-1).max(axis=0) > 600
	return liveaudio.LEFT + 80 + int(np.argmax(lit)) if lit.any() else None


@pytest.mark.parametrize("tick", [1e-9, 1 / 64], ids=["fine-monotonic", "windows-py312-monotonic"])
def test_the_strip_moves_evenly_whenever_recorders_steps_come(tmp_path, monkeypatch, tick):
	# The owner saw the strip "quite choppy, compared to the cameras and tracking" (Dell Pro Tower Plus, 18 December
	# 2026): drawn up to the newest sound, it jumped a step (33 or 66 ms) at a time, when the section next looked.
	# Here RECORDER writes each step 15-35 ms after it was recorded, at random; the section looks every 10 ms and the
	# window shows it 60 times a second, on the test's own clock. A call in the sound moves left, from one shown
	# picture to the next, as far as the time between them (4 or 5 pixels at 3.8 ms a pixel): never not at all,
	# never back, never a step at once, whether its step came just before a look or between two. Also where
	# time.monotonic moves on only every 1/64 s, as on that PC's Python 3.12: placed by it, the strip moved 15.6 or
	# 31.2 ms at a time (4 or 8 pixels)
	clock = Clock(monkeypatch, tick)
	audio = tmp_path / "audio"
	audio.mkdir()
	rng = np.random.default_rng(1)
	recorder = Steps(str(audio / "ring.wav"), lambda k: (k + 1) * STEP / RATE + rng.uniform(0.015, 0.035))
	section = section_at(str(audio))
	section.Want(1500, section.Height(2))
	ps = liveaudio.SECONDS / (1500 - liveaudio.LEFT - 4)
	shows, unread, frame = [], False, 0
	for ms in range(3500):
		clock.now = ms / 1000
		unread |= recorder.Write(clock.now) > 0 # sound written since the last look
		if ms % 10 == 0:
			section.Look(now=clock.now)
			unread = False
		if ms >= np.ceil(frame * 1000 / 60):
			frame += 1
			picture = section.Picture() # the window's, at the clock's now
			shows.append((clock.now, CallX(picture), CallX(picture, 1), unread))
	late = [s for s in shows if s[0] >= 1.6] # the call in the strip, and the lag settled
	assert all(x is not None and x == x2 for _, x, x2, _ in late) # both channels alike
	moved = -np.diff([x for _, x, _, _ in late])
	assert set(moved) <= {4, 5}, sorted(moved)
	assert any(u for *_, u in late[1:]) # some shown with a step written but not read yet: they moved as the rest
	elapsed = late[-1][0] - late[0][0]
	assert abs(moved.sum() * ps - elapsed) <= liveaudio.LAG_SLEW * elapsed + ps
	strip = section.Strip() # the summary's audio_strip
	assert strip["per_s"] == pytest.approx(60, abs=1) and strip["step_ms"]["p50"] == pytest.approx(1000 / 60, abs=1)


def test_the_strip_waits_for_late_sound_and_never_goes_back(tmp_path, monkeypatch):
	# A step 0.4 s late (a hiccup): the strip goes on until it reaches the newest sound, waits there (never past it,
	# no blank at its right edge), and goes on once the sound comes, never back. Sound lost (the waits all 1 s longer
	# from then on): its lag goes to the new one at once, not 5% at a time
	clock = Clock(monkeypatch)
	audio = tmp_path / "audio"
	audio.mkdir()
	recorder = Steps(str(audio / "ring.wav"), lambda k: (k + 1) * STEP / RATE + 0.02 + (0.4 if k == 60 else 0))
	section = section_at(str(audio))
	section.Want(1500, section.Height(2))
	edges = []
	for ms in range(4000):
		clock.now = ms / 1000
		recorder.Write(clock.now)
		if ms % 10 == 0:
			section.Look(now=clock.now)
		if ms % 16 == 0:
			section.Picture()
			if section.shown: # sound, so a strip
				shown = section.shown[0]
				edges.append((clock.now, section.Edge(), shown.end * shown.tape.ps))
	t, edge, newest = (np.array(x) for x in zip(*edges))
	assert np.all(edge <= newest + 1e-9) and np.all(np.diff(edge) >= 0)
	held = (t > 2.0) & (t < 2.4)
	assert np.any(np.diff(edge)[held[1:]] == 0) # it waited for the late step
	after = t > 3.0
	assert np.all(np.diff(edge)[after[1:]] > 0) # and goes on evenly again
	pace = section.channels["ch1"].pace
	lag = liveaudio.Lag(pace.anchor, clock.now)
	pace.Got(clock.now + 0.01, edge[-1] - 1.0, edge[-1] - 0.97) # sound lost: a wait 1 s longer
	for k in range(1, 200):
		pace.Got(clock.now + 0.01 + k * 0.033, edge[-1] - 1.0 + k * 0.033, edge[-1] - 0.97 + k * 0.033)
	assert liveaudio.Lag(pace.anchor, clock.now + 6.6) == pytest.approx(lag + 1.0, abs=0.06)


def test_the_pace_lag_is_the_longest_wait_and_changes_slowly():
	# Steps of 33 ms found 20-30 ms after they ended: the strip's lag the longest wait (a step and the most it was
	# late) and LAG_MARGIN_S; its right edge goes on as the clock does, within LAG_SLEW
	pace = liveaudio.Pace()
	assert pace.At(0.0) is None
	rng = np.random.default_rng(3)
	step = STEP / RATE
	waits = [] # (a look, its wait)
	for k in range(1, 200):
		now = k * step + rng.uniform(0.02, 0.03)
		if k > 1:
			waits.append((now, now - (k - 1) * step))
		pace.Got(now, (k - 1) * step, k * step)
	recent = [w for at, w in waits if at >= now - liveaudio.LAG_WINDOW_S]
	assert pace.anchor[2] == pytest.approx(max(recent) + liveaudio.LAG_MARGIN_S, abs=1e-9)
	assert liveaudio.Lag(pace.anchor, now + 1) == pytest.approx(pace.anchor[2], abs=1e-9) # reached
	t = np.arange(now, now + 1, 0.001)
	at = np.array([pace.At(x) for x in t])
	assert np.all(np.abs(np.diff(at) / 0.001 - 1) <= liveaudio.LAG_SLEW + 1e-9)
	# One step 0.5 s late (a hiccup): the lag goes at most LAG_ABOVE_S above the median wait, at LAG_SLEW
	late = 200 * step + 0.5
	pace.Got(late, 199 * step, 200 * step)
	middle = np.median([w for at, w in waits if at >= late - liveaudio.LAG_WINDOW_S] + [late - 199 * step])
	assert pace.anchor[2] == pytest.approx(middle + liveaudio.LAG_ABOVE_S + liveaudio.LAG_MARGIN_S, abs=1e-9)
	assert liveaudio.Lag(pace.anchor, late + 0.1) - pace.anchor[1] == pytest.approx(liveaudio.LAG_SLEW * 0.1)


def test_the_strip_starts_lag_start_s_behind_the_first_sound_whenever_the_clock_began(tmp_path, monkeypatch):
	# The section's clock (Now: time.perf_counter) counts from whenever it began (the PC's start, say), the sound from
	# its first sample: the strip's first right edge is the first sound's end less LAG_START_S, whatever the clock read
	# then, and it goes on from there as the clock does
	clock = Clock(monkeypatch)
	start = 1234.5 # the clock when RECORDER recorded the first sample
	audio = tmp_path / "audio"
	audio.mkdir()
	recorder = Steps(str(audio / "ring.wav"), lambda k: start + (k + 1) * STEP / RATE + 0.02)
	section = section_at(str(audio))
	section.Want(1500, section.Height(2))
	ps = liveaudio.SECONDS / (1500 - liveaudio.LEFT - 4)
	edges, first = [], None
	for ms in range(int(start * 1000), int(start * 1000) + 300):
		clock.now = ms / 1000
		recorder.Write(clock.now)
		if ms % 10 == 0:
			section.Look(now=clock.now)
			if first is None and section.shown: # the first look that found sound: shown at once
				channel = section.channels["ch1"]
				first = channel.made * channel.Seconds()
				section.Picture(now=clock.now)
				edges.append((clock.now, section.Edge(), section.shown[0].end * section.shown[0].tape.ps))
		if ms % 16 == 0 and section.shown:
			section.Picture(now=clock.now)
			edges.append((clock.now, section.Edge(), section.shown[0].end * section.shown[0].tape.ps))
	t, edge, newest = (np.array(x) for x in zip(*edges))
	assert first > 0 and t[0] - start < 0.1 and len(t) > 10
	# Its middle (half a pixel left of the edge) at the first sound's end less LAG_START_S
	assert edge[0] == pytest.approx(first - liveaudio.LAG_START_S - ps, abs=ps)
	# From there on as the clock goes (within LAG_SLEW), never past the newest sound drawn, never back
	elapsed = t[-1] - t[0]
	assert abs(edge[-1] - edge[0] - elapsed) <= liveaudio.LAG_SLEW * elapsed + 2 * ps
	assert np.all(edge <= newest + 1e-9) and np.all(np.diff(edge) >= 0)


@pytest.mark.parametrize("w", [1318, 200]) # a pixel 3.8 ms (less than a column) or 25 ms (two and a half)
def test_a_strips_pixels_are_drawn_once_whatever_the_chunks(w):
	# Each pixel is a fixed stretch of the sound, drawn once all its columns are made: in chunks as the sound comes,
	# the same as at once
	rng = np.random.default_rng(4)
	x = pcm(tone(1.5, 45, 0.05) + tone(1.5, 90, 0.05) + rng.normal(0, 0.003, int(1.5 * RATE))) / 32768
	chunked, whole = liveaudio.Channel("ch1", RATE), liveaudio.Channel("ch1", RATE)
	tape = liveaudio.Tape(chunked, w, 60, liveaudio.SECONDS, liveaudio.RANGE_DB)
	for k, chunk in enumerate(np.array_split(x, 97)):
		chunked.Add(chunk, now=k * 0.015)
		tape.Update(k * 0.015)
	whole.Add(x)
	once = liveaudio.Tape(whole, w, 60, liveaudio.SECONDS, liveaudio.RANGE_DB)
	once.Update(0.0)
	assert tape.end == once.end and abs(tape.end * tape.ps - whole.made * whole.Seconds()) <= tape.ps
	p = np.arange(tape.end - tape.n, tape.end) % tape.n
	np.testing.assert_allclose(tape.db[:, p], once.db[:, p], atol=1e-4, equal_nan=True)
	drawn = once.db[:, np.arange(once.end - int(1.4 / once.ps), once.end) % once.n]
	assert np.isfinite(drawn).all()
	# Each row the loudest of its bins, the top the highest: the tones' rows
	bins = len(whole.bins)
	row = lambda khz: int((whole.band[1] - khz * 1e3) / (RATE / whole.nfft) * once.h / bins)
	mean = drawn.mean(axis=1)
	assert abs(int(np.argmax(mean[:30])) - row(90)) <= 1 and abs(30 + int(np.argmax(mean[30:])) - row(45)) <= 1
	# A pixel: its columns' (the middle one's, or the mean of those whose middles are in it)
	p = once.end - 5
	first, last = once.Columns(np.array([p]))
	assert last[0] - first[0] + 1 in ({1} if once.ps < once.cs else {2, 3})
	columns = whole.columns[np.arange(first[0], last[0] + 1) % len(whole.columns)][:, ::-1]
	rows = np.maximum.reduceat(columns, (np.arange(once.h) * bins) // once.h, axis=1)
	np.testing.assert_allclose(once.db[:, p % once.n], rows.mean(axis=0), atol=1e-4)


# -------------------------------------------------------------- in the viewer

def test_the_viewer_s_audio_key_is_off_at_first(tmp_path):
	# u (or --audio) shows the section and starts its thread; u again hides it and stops the thread
	args = liveview.ParseArgs(["--no-window", "--priority", "normal", "--cameras", "1", "--name", "audiotest"])
	viewer = liveview.Viewer(args)
	try:
		assert not viewer.showAudio and viewer.audio is None
		recording = tmp_path / "2026-12-10_16-14-36"
		viewer.recording = str(recording)
		assert viewer.AudioFolder() == os.path.join(str(recording), "audio")
		assert viewer.Key(ord("u"))
		assert viewer.showAudio and viewer.audio.Running()
		deadline = time.monotonic() + 5
		while time.monotonic() < deadline and "none in this recording" not in viewer.audio.said:
			time.sleep(0.02)
		assert "none in this recording" in viewer.audio.said
		assert "u audio" in viewer.PanelText(None)[-1][0]
		canvas = np.zeros((400, 600, 3), np.uint8)
		viewer.Buttons(canvas, 0, 0, 600)
		assert any(key == ord("u") for *_, key in viewer.buttons)
		viewer.Key(ord("u"))
		assert not viewer.showAudio and not viewer.audio.Running()
		assert "audio_look_ms" in viewer.Summary(1.0)
		viewer.audio.lastRing = liveaudio.RingTail(str(tmp_path / "ring.wav")) # as once it has read a ring
		viewer.audio.lastRing.torn = 1
		assert viewer.Summary(1.0)["audio_ring"] == {"moves": 0, "skipped": 0, "refused": 0, "torn": 1, "unsure": 0}
	finally:
		viewer.Close()
	on = liveview.Viewer(liveview.ParseArgs(["--no-window", "--cameras", "1", "--name", "audiotest", "--audio",
		"--audio-folder", str(tmp_path), "--audio-khz", "30,110", "--audio-seconds", "3"]))
	try:
		assert on.showAudio and on.audio.Running() and on.AudioFolder() == str(tmp_path)
		assert on.audio.band == (30.0, 110.0) and on.audio.seconds == 3.0
	finally:
		on.Close()
	assert not on.audio.Running()
	with pytest.raises(SystemExit):
		liveview.ParseArgs(["--audio-khz", "125,20"])
