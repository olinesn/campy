"""
campy-live-view's audio section (campy/liveaudio.py): the .wav files Avisoft
RECORDER USGH writes as it records, read as they grow, each channel's level
and spectrogram, and what the section says when there is nothing to show.
The files are made here, written in chunks as RECORDER writes them: a 44-byte
header whose sizes are 0 until the file is closed, then a chunk of its own
after the samples (as RECORDER's on 2026-12-10).
"""

import os, struct, threading, time

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from campy import liveaudio, liveview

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


def test_a_band_above_the_files_nyquist():
	channel = liveaudio.Channel("ch1", 44100)
	assert channel.band[1] == 22050 and channel.band[0] >= 20000 # 20-22 kHz of it
	low = liveaudio.Channel("ch1", 22050)
	assert low.band[0] > 0 and low.band[1] == 11025 # all of it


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
