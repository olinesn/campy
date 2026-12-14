"""
Avisoft RECORDER USGH around a recording (campy/avisoft.py, the avisoft: section), with a stand-in RECORDER
(tests/fake_recorder/rec_usgh.py): started into <recording>/audio before the cameras, the cameras waiting for its .wav
file to grow, closed after them; what happens when it doesn't start, shows a dialog, dies or won't close; and
campy-session post's audio step (campy/post.py), which puts every frame on the audio's clock with campy-syncmatch.
"""

import csv, datetime, json, os, signal, stat, struct, subprocess, sys, time, types, wave

import numpy as np

import pytest

from campy import avisoft, devices, post, session
from test_session import emu_session, start, the_folder, write_config, home # noqa: F401 (home: a fixture)
from test_syncmatch import SYNC, wav_with_sync

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE = os.path.join(REPO, "tests", "fake_recorder", "rec_usgh.py")
WINDOWS = sys.platform == "win32"
POSIX = pytest.mark.skipif(WINDOWS, reason="the stand-in RECORDER runs as a program of its own on Linux and macOS")


def popen_fake(args, **kwargs):
	# The stand-in, given RECORDER's arguments; in a process group of its own on Windows, so Ctrl-Break reaches it alone
	if WINDOWS:
		kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
	return subprocess.Popen([sys.executable, FAKE] + list(args[1:]), **kwargs)


def close_fake(proc):
	# As WM_CLOSE to RECORDER's window: the stand-in finishes its file and exits
	proc.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGTERM)
	return True


def recorder(tmp_path, name="lab416.ini", dialogs=None, dde=None, **given):
	ini = tmp_path / name
	ini.write_text("[Configuration]\ntypech0=11\n")
	section = session.Section("avisoft", dict({"config": str(ini), "exe": FAKE, "start_timeout_s": 10}, **given),
		avisoft.KEYS)
	return avisoft.Avisoft(section, say=lambda text: None, popen=popen_fake, dialogs=dialogs or (lambda pid: []),
		close=close_fake, running=lambda exe: False, config_folder=str(tmp_path / "configurations"), dde=dde)


def frames_in(path):
	with wave.open(str(path)) as w:
		return w.getnframes()


# ------------------------------------------------------------------ RECORDER itself

def test_recorder_records_into_the_recordings_audio_folder_and_is_closed(tmp_path):
	a = recorder(tmp_path)
	rec = tmp_path / "2026-12-10_14-37-34"
	said = a.Start(str(rec))
	audio = rec / "audio"
	assert said.startswith("recording into {} (campylab416.ini)".format(audio)) and a.Running()
	# Its configuration copied into RECORDER's folder (so /CFG= finds it) and beside the audio; what ran, written down
	assert (tmp_path / "configurations" / "campylab416.ini").exists() and (audio / "campylab416.ini").exists()
	record = json.loads((audio / "avisoft.json").read_text())
	assert record["args"] == ["/CFG=campylab416.ini", "/DIR={}".format(audio), "/AUT"]
	assert record["started"] and record["stopped"] is None and record["sync_channel"] == 1
	time.sleep(0.5)
	said = a.Stop()
	assert said.startswith("closed ") and not a.Running()
	record = json.loads((audio / "avisoft.json").read_text())
	assert record["stopped"] >= record["started"] and list(record["files"]) == [os.path.join("ch1", "campylab416_00001.wav")]
	if not WINDOWS: # Ctrl-Break may end it before it finishes the header there
		assert frames_in(audio / "ch1" / "campylab416_00001.wav") >= 2500 * 5 # at least the 0.5 s, plus its start
	assert a.Stop() == "not running"


def test_recorder_that_writes_nothing_is_closed_and_the_reason_said(tmp_path):
	a = recorder(tmp_path, name="silent.ini", start_timeout_s=1.5)
	with pytest.raises(avisoft.AvisoftError, match=r"wrote no growing \.wav file .* within 1\.5 s .*UltraSoundGate plugged in"):
		a.Start(str(tmp_path / "rec"))
	assert a.proc is None # closed, not left holding the UltraSoundGate
	assert "it wrote no audio" in json.loads((tmp_path / "rec" / "audio" / "avisoft.json").read_text())["end"]


def test_recorder_that_closes_at_once_says_its_exit_code(tmp_path):
	# Seen soon, not at once: the fake RECORDER is a Python process, looked at every 0.25 s, and on a busy Windows
	# runner it took over half a second to start and end ("closed 1 s after it started", 14 December 2026)
	with pytest.raises(avisoft.AvisoftError, match=r"closed [0-2] s after it started \(exit code 3\), writing no audio"):
		recorder(tmp_path, name="quits.ini").Start(str(tmp_path / "rec"))


def test_recorder_showing_a_dialog_is_closed_and_the_dialog_read_out(tmp_path):
	a = recorder(tmp_path, dialogs=lambda pid: ["Avisoft-RECORDER USGH No UltraSoundGate device found!"])
	with pytest.raises(avisoft.AvisoftError, match=r"showed a dialog instead of recording: .*No UltraSoundGate device"):
		a.Start(str(tmp_path / "rec"))
	assert a.proc is None


def test_recorder_that_died_during_the_recording_is_said(tmp_path):
	a = recorder(tmp_path, name="dies.ini")
	a.Start(str(tmp_path / "rec"))
	time.sleep(2)
	assert not a.Running()
	assert a.Stop() == "it had closed by itself during the recording (exit code 4)"


def test_recorder_that_wont_close_is_killed_and_said(tmp_path):
	a = recorder(tmp_path, name="stubborn.ini", stop_timeout_s=1)
	a.Start(str(tmp_path / "rec"))
	assert a.Stop().startswith("killed: it didn't close within 1 s (avisoft.stop_timeout_s)")
	assert not a.Running()


def test_the_section_is_checked(tmp_path):
	with pytest.raises(avisoft.AvisoftError, match=r"avisoft\.config: give RECORDER's configuration"):
		avisoft.Avisoft(session.Section("avisoft", {}, avisoft.KEYS))
	a = avisoft.Avisoft(session.Section("avisoft", {"config": "lab.ini", "exe": FAKE}, avisoft.KEYS),
		config_folder=str(tmp_path), running=lambda exe: False)
	with pytest.raises(avisoft.AvisoftError, match=r"no lab\.ini in RECORDER's configurations folder"):
		a.Check()
	(tmp_path / "lab.ini").write_text("")
	a.Check() # a name in RECORDER's folder is used as it is
	assert a.ConfigName() == ("lab.ini", str(tmp_path / "lab.ini"))
	# RECORDER USGH fails to record with a configuration whose name has an underscore (the camera PC, 10 December):
	# such a name is refused, and a path's copy is named in letters and digits only
	(tmp_path / "lab_416.ini").write_text("")
	a.section = dict(a.section, config="lab_416.ini")
	with pytest.raises(avisoft.AvisoftError, match=r"lab_416\.ini has an underscore in its name"):
		a.Check()
	a.section = dict(a.section, config=str(tmp_path / "lab_416 v2.ini"))
	(tmp_path / "lab_416 v2.ini").write_text("")
	assert a.ConfigName()[0] == "campylab416v2.ini"
	a.section = dict(a.section, config="lab.ini")
	a.running = lambda exe: True
	with pytest.raises(avisoft.AvisoftError, match=r"open already: close it"):
		a.Check()
	a.section = dict(a.section, exe=str(tmp_path / "rec_usgh.exe"))
	with pytest.raises(avisoft.AvisoftError, match=r"isn't at .*rec_usgh\.exe \(avisoft\.exe\)"):
		a.Check()


# ------------------------------------------------------------------ splitting RECORDER's files (avisoft.split_s)

class FakeDde:
	"""RECORDER's DDE, as campy sees it: each command, when, and whether RECORDER was still running then."""

	def __init__(self, avisoft_=None, answer=None):
		self.avisoft, self.answer = avisoft_, answer
		self.commands, self.closed = [], False

	def Execute(self, command):
		self.commands.append((time.monotonic(), command, self.avisoft is not None and self.avisoft.Running()))
		return self.answer

	def Close(self):
		self.closed = True


def test_recorders_files_are_split_every_split_s_until_it_is_asked_to_close(tmp_path):
	# avisoft.split_s: RECORDER's DDE "split" that often, from a thread of its own, from the start of the recording
	# to just before RECORDER is asked to close (never to a RECORDER finishing its files); counted in avisoft.json
	dde = FakeDde()
	a = recorder(tmp_path, split_s=0.25, dde=lambda: dde)
	dde.avisoft = a
	rec = tmp_path / "rec"
	said = a.Start(str(rec))
	assert "its files closed every 0.25 s (avisoft.split_s)" in said
	time.sleep(1.9)
	text = a.Stop()
	n = len(dde.commands)
	assert 5 <= n <= 9 and {c for _, c, _ in dde.commands} == {"split"} and dde.closed
	assert all(running for _, _, running in dde.commands) # every split while RECORDER ran
	gaps = [b[0] - a_[0] for a_, b in zip(dde.commands, dde.commands[1:])]
	assert min(gaps) > 0.15 and max(gaps) < 0.75 # on time, give or take a loaded computer
	assert text.endswith("; {} splits".format(n))
	record = json.loads((rec / "audio" / "avisoft.json").read_text())
	assert record["split_s"] == 0.25 and record["splits"] == {"sent": n, "failed": 0, "why": None}
	time.sleep(0.3)
	assert len(dde.commands) == n # none after the stop


def test_splits_recorder_refuses_are_counted_and_the_recording_goes_on(tmp_path):
	dde = FakeDde(answer="RECORDER answers no DDE conversation (error 0x400a)")
	a = recorder(tmp_path, split_s=0.25, dde=lambda: dde)
	a.Start(str(tmp_path / "rec"))
	time.sleep(0.6)
	assert a.Running()
	text = a.Stop()
	assert text.startswith("closed ") and ", {} failed (RECORDER answers no DDE conversation".format(len(dde.commands)) in text

	def no_dde():
		raise OSError("DdeInitialize failed: 0x4009")
	(tmp_path / "b").mkdir()
	b = recorder(tmp_path / "b", split_s=0.25, dde=no_dde)
	b.Start(str(tmp_path / "rec2"))
	time.sleep(0.45)
	assert b.Running() # the recording goes on, unsplit
	assert "1 failed (no DDE: DdeInitialize failed: 0x4009)" in b.Stop()


def test_split_s_is_checked(tmp_path):
	# 0.25 s or more: split every 0.1 s, RECORDER dropped out about four times as often a minute, in bursts that broke the
	# audio's sync (Dell Pro Tower Plus, 11 December: 29 dropouts in 61 minutes, 32 of 1,987 pulses lost in one recording)
	for bad in (-1, 0.05, 0.1, 0.24):
		with pytest.raises(avisoft.AvisoftError, match=r"avisoft\.split_s: .* is not 0 \(off\) or 0\.25 s or more: split "
				r"more often, RECORDER drops out far more"):
			recorder(tmp_path, split_s=bad)
	assert recorder(tmp_path, split_s=0.25).section["split_s"] == 0.25
	assert recorder(tmp_path).section["split_s"] == 0 # off unless asked for
	a = recorder(tmp_path) # off: no thread, nothing said
	a.Start(str(tmp_path / "rec"))
	assert a.splitter is None
	assert "split" not in a.Stop()
	assert json.loads((tmp_path / "rec" / "audio" / "avisoft.json").read_text())["split_s"] == 0


@pytest.mark.skipif(not WINDOWS, reason="DDE is Windows only")
def test_dde_with_no_recorder_answering_says_so():
	dde = avisoft.Dde()
	try:
		why = dde.Execute("split")
	finally:
		dde.Close()
	assert why.startswith("RECORDER answers no DDE conversation")


# ------------------------------------------------------------------ a split recording's pieces, joined

TRAILER = b"avsf" + struct.pack("<I", 950) + bytes(range(256)) * 3 + bytes(182) # RECORDER's own closing chunk, 958 bytes


def wav_bytes(samples, rate=25000, channels=1, trailer=TRAILER):
	"""A closed .wav file as RECORDER writes one: 44-byte header with final sizes, the samples, its own chunk."""
	data = np.asarray(samples, "<i2").tobytes()
	return (b"RIFF" + struct.pack("<I", 36 + len(data) + len(trailer)) + b"WAVE" + b"fmt " +
		struct.pack("<IHHIIHH", 16, 1, channels, rate, rate * 2 * channels, 2 * channels, 16) + b"data" +
		struct.pack("<I", len(data)) + data + trailer)


def pieces(folder, samples, sizes, rate=25000, channel="ch1", first=5, trailers=None):
	"""samples cut into pieces of sizes, as RECORDER's split files: audio_<time>_<number>.wav. Their paths."""
	where = folder / channel
	where.mkdir(parents=True, exist_ok=True)
	paths, at = [], 0
	for k, n in enumerate(sizes):
		path = where / "audio_261210183651_{:05d}.wav".format(first + k)
		trailer = TRAILER if trailers is None else trailers[k]
		path.write_bytes(wav_bytes(samples[at:at + n], rate, trailer=trailer))
		paths.append(path)
		at += n
	return paths


def samples_of(path):
	with wave.open(str(path)) as w:
		return np.frombuffer(w.readframes(w.getnframes()), "<i2"), w.getframerate()


def test_a_split_recordings_pieces_are_joined_into_one_file_per_channel(tmp_path):
	audio = tmp_path / "audio"
	rng = np.random.default_rng(1)
	x = rng.integers(-30000, 30000, 25000 * 3).astype(np.int16)
	sizes = [8000, 6144, 6144, 8192, 8192, 6144, 32284]
	one = pieces(audio, x, sizes, trailers=[TRAILER[:-2] + bytes([k, k]) for k in range(len(sizes))])
	two = pieces(audio, -x, sizes, channel="ch2")
	said = []
	text = avisoft.Join(str(audio), say=said.append)
	assert text == "joined 14 pieces into 2 files ({}: 7, {}: 7)".format(os.path.join("ch1", one[0].name),
		os.path.join("ch2", two[0].name)), said
	assert sorted(os.listdir(audio / "ch1")) == [one[0].name] and sorted(os.listdir(audio / "ch2")) == [two[0].name]
	got, rate = samples_of(one[0])
	assert rate == 25000 and np.array_equal(got, x) # every sample, in order
	assert np.array_equal(samples_of(two[0])[0], -x)
	raw = one[0].read_bytes()
	assert struct.unpack("<I", raw[4:8])[0] == len(raw) - 8 and struct.unpack("<I", raw[40:44])[0] == 2 * len(x)
	assert raw.endswith(TRAILER[:-2] + bytes([0, 0])) # the first piece's closing chunk, after the samples
	record = json.loads((audio / avisoft.JOINED).read_text())
	assert [e["state"] for e in record["files"]] == ["done", "done"]
	assert record["files"][0]["pieces"] == [p.name for p in one] and record["files"][0]["bytes"] == 2 * len(x)
	# Again (the step run twice): a joined file is never joined into anything
	assert avisoft.Join(str(audio), say=said.append) == "nothing to join"
	assert np.array_equal(samples_of(one[0])[0], x)


def test_a_piece_recorder_didnt_finish_ends_what_is_joined_and_is_kept(tmp_path):
	# A RECORDER killed mid-file leaves a piece whose header is all zeros; a size limit starts another file; a piece of
	# another rate is never joined to these
	audio = tmp_path / "audio"
	x = np.arange(-20000, 20000, dtype=np.int16)
	paths = pieces(audio, x, [5000] * 8)
	paths[4].write_bytes(bytes(44) + x[20000:25000].tobytes()) # the 5th: never finished
	text = avisoft.Join(str(audio), say=print, max_bytes=2 * 10000)
	names = sorted(os.listdir(audio / "ch1"))
	assert names == [paths[0].name, paths[2].name, paths[4].name, paths[5].name, paths[7].name], text
	assert np.array_equal(samples_of(paths[0])[0], x[:10000]) and np.array_equal(samples_of(paths[2])[0], x[10000:20000])
	assert np.array_equal(samples_of(paths[5])[0], x[25000:35000])
	assert np.array_equal(samples_of(paths[7])[0], x[35000:40000]) # alone: nothing to join it to
	assert "kept as it is: {}: not a .wav file".format(os.path.join("ch1", paths[4].name)) in text
	other = tmp_path / "other"
	a, b = pieces(other, x, [5000, 5000], first=1)[0], pieces(other, x, [5000], first=3, rate=50000)[0]
	assert avisoft.Join(str(other), say=print) == "joined 2 pieces into 1 file ({}: 2)".format(os.path.join("ch1", a.name))
	assert samples_of(b)[1] == 50000 and len(samples_of(b)[0]) == 5000


def test_a_join_cut_short_is_finished_never_done_twice(tmp_path):
	# A power cut after the joined file was written and checked: before it took the first piece's name, and after
	# (with some pieces deleted). Run again, the step finishes it from joined.json
	x = np.arange(30000, dtype=np.int16)
	for cut in ("written", "renamed"):
		audio = tmp_path / cut / "audio"
		paths = pieces(audio, x, [10000, 10000, 10000])
		names = [p.name for p in paths]
		group = [(n, avisoft.Piece(str(p))[0]) for n, p in zip(names, paths)]
		entry = avisoft.JoinGroup(str(audio), str(audio / "ch1"), group, 60000, print)
		assert entry["state"] == "checked" and (audio / "ch1" / (names[0] + ".joining")).exists()
		avisoft.WriteJoined(str(audio / avisoft.JOINED), {"files": [entry]})
		if cut == "renamed":
			os.replace(audio / "ch1" / (names[0] + ".joining"), paths[0])
			os.remove(paths[1])
		text = avisoft.Join(str(audio), say=print)
		assert text == "nothing to join" and sorted(os.listdir(audio / "ch1")) == [names[0]], cut
		assert np.array_equal(samples_of(paths[0])[0], x), cut
		assert json.loads((audio / avisoft.JOINED).read_text())["files"][0]["state"] == "done"


def test_pieces_are_kept_when_the_join_cant_be_made(tmp_path, monkeypatch):
	x = np.arange(20000, dtype=np.int16)
	audio = tmp_path / "audio"
	paths = pieces(audio, x, [10000, 10000])
	monkeypatch.setattr(avisoft.shutil, "disk_usage", lambda where: types.SimpleNamespace(free=1000))
	said = []
	text = avisoft.Join(str(audio), say=said.append)
	assert text == "not joined, pieces kept: {}".format(os.path.join("ch1", paths[0].name))
	assert "GB free" in said[0] and all(p.exists() for p in paths)
	monkeypatch.undo()
	# Its samples read back unlike the pieces' (a disk that wrote wrong): no join, no .joining left
	real = avisoft.hashlib.sha256
	calls = []

	def wrong():
		calls.append(1)
		h = real()
		if len(calls) == 2: # the read back's
			h.update(b"x")
		return h
	monkeypatch.setattr(avisoft.hashlib, "sha256", wrong)
	text = avisoft.Join(str(audio), say=said.append)
	assert text.startswith("not joined") and "read back differ" in said[-1]
	assert sorted(os.listdir(audio / "ch1")) == [p.name for p in paths]


def test_the_audio_step_joins_a_split_recordings_pieces_then_matches_them(tmp_path):
	# Split every 0.25 s for campy-live-view: each piece holds 1 or 2 of the sync line's pulses (200-1000 ms apart), too
	# few for campy-syncmatch to place, so each piece matched on its own fails (as it did before this change); joined
	# first, every pulse is matched
	folder, wav, n = a_recording(tmp_path)
	x, rate = samples_of(wav)
	os.remove(wav)
	audio = folder / "audio"
	sizes = [6250] * (len(x) // 6250) + ([len(x) % 6250] if len(x) % 6250 else [])
	paths = pieces(audio, x, sizes, rate=rate, first=1)
	(audio / "avisoft.json").write_text(json.dumps({"sync_channel": 1, "split_s": 0.25}))
	log = Log()
	state, text = post.StepAudio(str(folder), {}, log)
	assert state == "done", text
	assert text.startswith("joined {} pieces into 1 file ({}: {}); {}: {} of {} pulses matched".format(len(paths),
		os.path.join("ch1", paths[0].name), len(paths), os.path.join("audio", "ch1", paths[0].name), n, n)), text
	assert sorted(p for p in os.listdir(audio / "ch1") if p.endswith(".wav")) == [paths[0].name]
	with open(str(paths[0])[:-4] + "_frames.csv") as f:
		assert len(list(csv.DictReader(f))) == 100
	# RECORDER killed (the recording stopped short): its last piece's header all zeros. Kept, said, and not matched
	# alone (it would fail the step over its quarter second), as on the Dell Pro Tower Plus on 10 December
	killed = audio / "ch1" / "audio_99999.wav"
	killed.write_bytes(bytes(44) + x[:6250].tobytes())
	os.remove(str(paths[0])[:-4] + "_frames.csv")
	state, text = post.StepAudio(str(folder), {}, log)
	assert state == "done", text
	assert "kept as it is: {}: not a .wav file".format(os.path.join("ch1", killed.name)) in text
	assert "{} of {} pulses matched".format(n, n) in text and "audio_99999" not in text.split("kept as it is")[0]
	assert killed.exists() and os.path.exists(str(paths[0])[:-4] + "_frames.csv")
	# Not split (no split_s): pieces are left as they are, each matched on its own
	folder2, wav2, _ = a_recording(tmp_path / "unsplit")
	x2, _ = samples_of(wav2)
	os.remove(wav2)
	kept = pieces(folder2 / "audio", x2, [len(x2) // 2, len(x2) - len(x2) // 2], first=1)
	state, text = post.StepAudio(str(folder2), {}, Log())
	assert "joined" not in text and all(p.exists() for p in kept)


def test_one_dropout_in_two_channels_is_said_once_and_two_in_one_channel_twice(tmp_path):
	# RECORDER's channels stamp one dropout up to a few milliseconds apart (Dell Pro Tower Plus, 11 December: ch1 at
	# 00:25:48.965, ch2 at .966, said as two dropouts before this); two in one channel, however close, stay two
	for c, lines in (("ch1", ["00:25:48.965", "00:33:03.749", "00:33:03.799"]), ("ch2", ["00:25:48.966", "00:33:03.749",
			"00:33:05.394"])):
		(tmp_path / c).mkdir()
		(tmp_path / c / (c + ".log")).write_text("12/11/26\t00:18:52.000\tMonitoring_started\n" + "".join(
			"12/11/26\t{}\tdropout\n".format(x) for x in lines))
	found = avisoft.Dropouts(str(tmp_path))
	assert [(when, labels) for when, labels, _ in found] == [("12/11/26 00:25:48.965", ["ch1", "ch2"]),
		("12/11/26 00:33:03.749", ["ch1", "ch2"]), ("12/11/26 00:33:03.799", ["ch1"]), ("12/11/26 00:33:05.394", ["ch2"])]
	assert found[0][2] == pytest.approx(416.965)


def test_the_audio_step_says_the_dropouts_recorder_logged(tmp_path):
	# RECORDER writes each dropout (the UltraSoundGate's stream broken, the audio's clock jumping there) in its ch<n>.log;
	# the step says each, once for the channels that logged it at the same time, and where it falls: during the frames
	# (their times near it are off), or before the first or after the last, touching none. Found on the Dell Pro Tower
	# Plus (10 December): one at 129.6 s, 94 samples, residuals up to 185 us near it; two others 3 and 6 s after
	# RECORDER started, before the trigger's first pulse
	folder, wav, n = a_recording(tmp_path)
	audio = folder / "audio"
	state, text = post.StepAudio(str(folder), {}, Log())
	assert state == "done" and "dropout" not in text # none logged
	with open(str(wav)[:-4] + "_syncmatch.csv") as f:
		matched = [float(r["recorder_s"]) for r in csv.DictReader(f) if r["pulse"] not in ("", "-1")]
	first, last = min(matched), max(matched)
	assert first > 2 # the recording's pulses start a while after the audio's start, as on a rig

	def at(seconds): # RECORDER's log's time, seconds after its Monitoring_started (12/10/26 20:02:31.253)
		t = datetime.datetime(2026, 12, 10, 20, 2, 31, 253000) + datetime.timedelta(seconds=seconds)
		return "12/10/26\t{}".format(t.strftime("%H:%M:%S.%f")[:-3])

	(audio / "ch1" / "ch1.log").write_text("\n{}\\\n12/10/26\t20:02:31.253\tMonitoring_started\n{}\taudio_00001.wav\t0.7 s\n"
		"{}\tdropout\n{}\tMonitoring_stopped\n".format(audio, at(0.6), at((first + last) / 2), at(last + 5)))
	(audio / "ch2").mkdir()
	(audio / "ch2" / "ch2.log").write_text("12/10/26\t20:02:31.254\tMonitoring_started\n{}\tdropout\n{}\tdropout\n"
		"".format(at((first + last) / 2 + 0.001), at(first - 1.5))) # ch2 stamps the same dropout 1 ms later, as on the rig
	state, text = post.StepAudio(str(folder), {}, Log())
	assert state == "done", text
	early, middle = at(first - 1.5).replace("\t", " "), at((first + last) / 2).replace("\t", " ")
	assert text.endswith("; RECORDER logged 2 dropouts, where the audio's clock jumps, so the frames' times near them are "
		"off: {} (ch2; before the first frame), {} (ch1, ch2; during the frames)".format(early, middle)), text
	found = avisoft.Dropouts(str(audio))
	assert [(when, labels) for when, labels, _ in found] == [(early, ["ch2"]), (middle, ["ch1", "ch2"])]
	assert found[1][2] == pytest.approx((first + last) / 2, abs=0.002)
	# Only before the first frame or after the last: no frame's time is affected
	(audio / "ch1" / "ch1.log").write_text("12/10/26\t20:02:31.253\tMonitoring_started\n{}\tdropout\n{}\tdropout\n"
		"".format(at(first - 1.5), at(last + 5)))
	os.remove(audio / "ch2" / "ch2.log")
	state, text = post.StepAudio(str(folder), {}, Log())
	assert text.endswith("; RECORDER logged 2 dropouts, outside the frames, so no frame's time is affected: {} (ch1; "
		"before the first frame), {} (ch1; after the last frame)".format(at(first - 1.5).replace("\t", " "),
		at(last + 5).replace("\t", " "))), text
	# Not placed (no Monitoring_started): said as touching the frames, without a place
	(audio / "ch1" / "ch1.log").write_text("{}\tdropout\n".format(at(first - 1.5)))
	state, text = post.StepAudio(str(folder), {}, Log())
	assert text.endswith("RECORDER logged 1 dropout, where the audio's clock jumps, so the frames' times near it are off: "
		"{} (ch1)".format(at(first - 1.5).replace("\t", " "))), text


@pytest.mark.parametrize("why", ["no sync line", "audio off"])
def test_a_split_recording_is_joined_even_when_its_audio_isnt_matched(tmp_path, why):
	# Without the sync line (no sync.json), or with post's audio step off, nothing is matched, but RECORDER's pieces are
	# still joined: never left, or copied, as thousands of quarter-second files
	folder, wav, n = a_recording(tmp_path)
	x, rate = samples_of(wav)
	os.remove(wav)
	audio = folder / "audio"
	paths = pieces(audio, x, [len(x) // 3, len(x) // 3, len(x) - 2 * (len(x) // 3)], rate=rate, first=1)
	(audio / "avisoft.json").write_text(json.dumps({"sync_channel": 1, "split_s": 0.25}))
	settings = {}
	if why == "no sync line":
		os.remove(folder / "sync.json")
	else:
		settings = {"audio": False}
	state, text = post.StepAudio(str(folder), settings, Log())
	assert state == "skipped"
	assert text.startswith("joined 3 pieces into 1 file ({}: 3); ".format(os.path.join("ch1", paths[0].name))), text
	assert ("audio is off" if why == "audio off" else "no sync.json") in text
	assert sorted(p for p in os.listdir(audio / "ch1") if p.endswith(".wav")) == [paths[0].name]
	assert np.array_equal(samples_of(paths[0])[0], x)
	assert not any(p.endswith("_frames.csv") for p in os.listdir(audio / "ch1"))


# ------------------------------------------------------------------ with the other devices (campy/devices.py)

def the_devices(tmp_path, name="lab416.ini", **given):
	ini = tmp_path / name
	ini.write_text("")
	config = session.Config(str(write_config(tmp_path / "c.yaml", {"numCams": 1, "videoFolder": str(tmp_path)},
		avisoft=dict({"config": str(ini), "exe": FAKE, "start_timeout_s": 1.5}, **given))), [])
	d = devices.Devices(config, say=lambda text: None)
	d.avisoft.popen, d.avisoft.close, d.avisoft.dialogs = popen_fake, close_fake, lambda pid: []
	problems = []
	s = types.SimpleNamespace(folder=str(tmp_path / "rec"), Problem=problems.append)
	return d, s, problems


def test_devices_start_recorder_before_the_cameras_and_close_it_after(tmp_path, home):
	d, s, problems = the_devices(tmp_path)
	assert d.Enabled()
	assert any(level == "ok" and text.startswith("RECORDER USGH is there and not open") for level, text, _ in d.Checks())
	d.Before(s)
	assert d.audio == "recording" and d.avisoft.Running()
	d.After(s, 0)
	steps = {step["name"]: step for step in d.steps}
	assert steps["Audio"]["state"] == "done" and steps["Audio"]["text"].startswith("RECORDER USGH closed")
	# No Pico here: the cameras wait for the trigger's pulses (it said the Pico's, on a rig with none)
	assert steps["Cameras"]["text"] == "campy is starting them: each one waits for the trigger's pulses once it's ready"
	assert not d.avisoft.Running() and problems == []


def test_no_recording_without_audio_unless_it_isnt_required(tmp_path, home):
	d, s, problems = the_devices(tmp_path, name="silent.ini")
	with pytest.raises(session.SessionError, match=r"RECORDER USGH didn't start: .*wrote no growing"):
		d.Before(s)
	d, s, problems = the_devices(tmp_path, name="silent.ini", required=False)
	d.Before(s) # the cameras record without audio
	assert d.audio == "none" and problems and problems[0].startswith("No audio: RECORDER USGH wrote no growing")
	assert {step["name"]: step["state"] for step in d.steps}["Audio"] == "failed"
	d.After(s, 0)


def test_the_panels_checks_block_or_warn(tmp_path, home):
	d, _, _ = the_devices(tmp_path, exe=str(tmp_path / "nowhere.exe"))
	assert [level for level, text, _ in d.Checks() if "RECORDER" in text] == ["block"]
	d, _, _ = the_devices(tmp_path, exe=str(tmp_path / "nowhere.exe"), required=False)
	assert [level for level, text, _ in d.Checks() if "RECORDER" in text] == ["warn"]


def test_a_required_part_that_fails_ends_what_the_devices_started(tmp_path, home, monkeypatch):
	# campy-live required and not starting stopped the session without ending what Devices.Before started (SpikeGLX's
	# run, and now RECORDER): Devices.After is called, as for a Ctrl-C before the recording
	config, clips = emu_session(tmp_path, home, 2, live={"model": "none", "required": True})
	calls = []
	fake = types.SimpleNamespace(Before=lambda s: calls.append("before"), After=lambda s, code: calls.append(("after", code)),
		Status=lambda: None)
	monkeypatch.setattr(session, "CheckLiveEnv", lambda python, env=None: {})
	monkeypatch.setattr(session, "LiveEnvProblem", lambda python, found, model: None)
	monkeypatch.setattr(session.Session, "StartLive", lambda self, part, wait=False: False)
	s = session.Session(session.Config(str(config), []), lock=False, devices=fake)
	assert s.Steps() == 1
	assert calls == ["before", ("after", 1)]
	assert "No recording: campy-live did not start" in " ".join(text for _, text in s.problems)


# ------------------------------------------------------------------ whole recordings (campy-session run)

def a_program(tmp_path):
	# The stand-in as a program of its own, as RECORDER's rec_usgh.exe is
	exe = tmp_path / "rec_usgh"
	exe.write_text("#!{}\nimport runpy, sys\nsys.argv[0] = {!r}\nrunpy.run_path({!r}, run_name='__main__')\n".format(
		sys.executable, FAKE, FAKE))
	exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
	return str(exe)


@POSIX
def test_a_recording_with_audio(tmp_path, home):
	config, clips = emu_session(tmp_path, home, 3)
	(tmp_path / "lab416.ini").write_text("")
	with open(config, "a") as f:
		f.write("avisoft: {{config: {}, exe: {}}}\n".format(json.dumps(str(tmp_path / "lab416.ini")),
			json.dumps(a_program(tmp_path))))
	proc, lines = start(tmp_path, home, config)
	proc.wait(timeout=120)
	out = "".join(lines)
	assert proc.returncode == 0, out
	folder = the_folder(clips)
	assert (folder / "Camera0" / "emuclip.mp4").exists()
	wav = folder / "audio" / "ch1" / "campylab416_00001.wav"
	assert frames_in(wav) >= 3 * 25000 # from before the cameras' first frame to after their last
	record = json.loads((folder / "audio" / "avisoft.json").read_text())
	assert record["started"] < record["stopped"] and record["end"].startswith("closed ")
	assert "Audio: recording into {}".format(folder / "audio") in out and "Audio: RECORDER USGH closed" in out
	# No trigger with a sync line here (emulated cameras): the audio step says so
	steps = json.loads((folder / "logs" / "post.json").read_text())["steps"]
	assert steps["audio"]["state"] == "skipped" and "no sync.json" in steps["audio"]["message"]


@POSIX
def test_no_recording_when_recorder_doesnt_start(tmp_path, home):
	config, clips = emu_session(tmp_path, home, 2)
	(tmp_path / "silent.ini").write_text("")
	with open(config, "a") as f:
		f.write("avisoft: {{config: {}, exe: {}, start_timeout_s: 1.5}}\n".format(json.dumps(str(tmp_path / "silent.ini")),
			json.dumps(a_program(tmp_path))))
	proc, lines = start(tmp_path, home, config)
	proc.wait(timeout=120)
	out = "".join(lines)
	assert proc.returncode == 1, out
	assert "RECORDER USGH didn't start: RECORDER USGH wrote no growing .wav file" in out
	assert not (the_folder(clips) / "Camera0").exists()


# ------------------------------------------------------------------ campy-session post's audio step

class Log:
	def __init__(self):
		self.lines = []

	def Say(self, text):
		self.lines.append(text)


def a_recording(tmp_path, channels=("sync",), sync_channel=1, own_folder=True):
	folder = tmp_path / "2026-12-10_14-37-34"
	audio = folder / "audio"
	(audio / "ch{}".format(sync_channel) if own_folder else audio).mkdir(parents=True)
	wav = (audio / "ch{}".format(sync_channel) if own_folder else audio) / "audio_00001.wav"
	n = wav_with_sync(wav, SYNC, list(channels))
	(audio / "avisoft.json").write_text(json.dumps({"sync_channel": sync_channel}))
	(folder / "sync.json").write_text(json.dumps(dict(SYNC, pin=7)))
	(folder / "alignment.json").write_text(json.dumps({"cameras": {"Camera0": {"last_trigger": 100.0},
		"Camera1": {"last_trigger": 99.0}}}))
	return folder, wav, n


def test_the_audio_step_puts_every_frame_on_the_audios_clock(tmp_path):
	folder, wav, n = a_recording(tmp_path)
	log = Log()
	state, text = post.StepAudio(str(folder), {}, log)
	assert state == "done", text
	matched = json.loads(open(str(wav)[:-4] + "_syncmatch.json").read())
	assert abs(matched["drift_ppm"] - 100) < 1 # the made-up recorder's clock runs 100 ppm fast
	assert text == ("{}: {} of {} pulses matched, {:+.1f} ppm, residuals {:.1f} us at most (100 frames on the audio's "
		"clock in each _frames.csv)".format(os.path.join("audio", "ch1", "audio_00001.wav"), n, n, matched["drift_ppm"],
		matched["residual_us_max"]))
	with open(str(wav)[:-4] + "_frames.csv") as f:
		rows = list(csv.DictReader(f))
	assert len(rows) == 100 # alignment.json's last trigger
	assert abs(float(rows[10]["recorder_s"]) - (2.0 + 1.0001 * 0.105)) < 1 / 25000 # frame 10: trigger 11, at 105 ms
	assert any("matched to the board's plan" in line for line in log.lines)


def test_the_audio_step_reads_a_file_with_every_channel(tmp_path):
	# One .wav file with two channels, the sync line on channel 2's digital input (avisoft.sync_channel: 2)
	folder, _, n = a_recording(tmp_path, channels=("high", "sync"), sync_channel=2, own_folder=False)
	state, text = post.StepAudio(str(folder), {}, Log())
	assert state == "done" and "{} of {} pulses matched".format(n, n) in text, text


def test_the_audio_step_skips_or_fails_with_its_reason(tmp_path):
	assert post.StepAudio(str(tmp_path), {}, Log()) == ("skipped", "no audio in this recording")
	folder, _, _ = a_recording(tmp_path / "a")
	assert post.StepAudio(str(folder), {"audio": False}, Log()) == ("skipped", "audio is off")
	os.remove(folder / "sync.json")
	state, text = post.StepAudio(str(folder), {}, Log())
	assert state == "skipped" and text.startswith("no sync.json: the trigger had no sync line (syncPin)")
	# The sync line not wired to the UltraSoundGate's digital input: bit 0 reads 1 throughout
	folder, _, _ = a_recording(tmp_path / "b", channels=("high",))
	state, text = post.StepAudio(str(folder), {}, Log())
	assert state == "failed" and "has no whole pulse (it is 1 throughout)" in text and "unwired" in text
	assert "audio" in post.STEPS and post.STEPS.index("audio") > post.STEPS.index("align") # it reads alignment.json


def test_a_device_that_refuses_ends_the_session_cleanly_when_run_as_a_module(tmp_path, home):
	# python -m campy.session ran it as __main__ while campy/devices.py imported campy.session: two copies of the module,
	# so a device's SessionError (RECORDER's refusal on the camera PC, 10 December) wasn't caught by Steps and campy-session
	# crashed with a traceback instead of saying "no recording"
	ini = tmp_path / "lab416.ini"
	ini.write_text("")
	config = write_config(tmp_path / "c.yaml", {"numCams": 1, "cameraMake": "emu", "videoFolder": str(tmp_path / "v")},
		avisoft={"config": str(ini), "exe": str(tmp_path / "no-recorder.exe")}, view=False)
	env = dict(os.environ, PYTHONPATH=REPO, HOME=str(home), USERPROFILE=str(home))
	out = subprocess.run([sys.executable, "-m", "campy.session", "run", str(config)], capture_output=True, text=True,
		env=env, cwd=str(tmp_path), timeout=120)
	said = out.stdout + out.stderr
	assert out.returncode == 1, said
	assert "Traceback" not in said and "RECORDER USGH didn't start: RECORDER USGH isn't at" in said
