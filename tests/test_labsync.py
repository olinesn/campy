"""
campy-labsync on simulated recordings whose true lab time is known: every case of the lab clock design's bench test
B10 (a 60 s unplugged sync line, box holdover, a late start, a midnight crossing, a wrong stated rate, a missing
iobox-clock.json, a box 37 s off), each reported, never fitted to the wrong time silently.

The recording's files come from their real writers wherever campy has one: sync.json and trigger.json from
campy-acquire's (trigger.SaveStart with arduino.SyncRecord), aligned.csv from campy-align run on the cameras' files,
iobox-clock.json from the box's writer (campy/iobox/clockfile.py), the Open Ephys folder from test_openephys's
builder. No campy code writes .wav files (Avisoft's RECORDER does): the test writes one with the sync line in bit 0
of its samples, from the real sync.json's plan, and campy-labsync reads it with campy-syncmatch's own reader. All on
simulated time: nothing waits.
"""

import builtins, csv, errno, json, os, re, shutil, unicodedata, wave
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from campy import align, box, configurator, labsync, manifest, newfiles, syncmatch
from campy.iobox import clockfile
from campy.trigger import arduino, trigger
from labclock_sim import Board, DAY_NS, LAB0_NS
from test_align import HOST0, ratcam, triggered_camera
from test_openephys import record_node

FS = 25_000 # the audio's samples a second (RECORDER's stand-in's rate)
SECONDS = 240
GOOD = dict(tai_offset_s=37, tai_offset_valid=True, time_source={"kind": "ptp", "port_state": "SLAVE"})
EST = timezone(timedelta(hours=-5)) # Princeton in winter: session.json's times carry their offset


T0 = 7_204_113_902 # where the board's own counter stood at the recording's time 0: it had been on for 2 hours


def start(folder, seed=987654321, ready=("CamA",), t0=T0):
	"""
	trigger.json from campy-acquire's own writer, with CamA grabbing before the trigger, and sync.json as campy-box writes
	it, whose board makes the trigger on a rig with an I/O box.
	"""
	os.makedirs(str(folder), exist_ok=True)
	params = dict(videoFolder=str(folder), startArduino=True, triggerController="arduino", syncPin=7, syncSeed=seed)
	trigger.SaveStart(params, ready=list(ready), missing={}, startedNs=HOST0 - 2_000_000,
		sync=arduino.SyncRecord(configurator.SyncSettings(params), 60))
	sync = box.Cameras(60, 0, [12], sync_pin=7, sync_seed=seed).SyncRecord(t0, HOST0 - 2_000_000)
	with open(os.path.join(str(folder), "sync.json"), "w") as f:
		json.dump(sync, f)
	return sync


def session(folder, board, pc_off_s=0.0, lab=True):
	"""
	session.json with the trigger's start on the PC's clock (UTC + offset), pc_off_s off true time, and a note; with
	lab, a lab block, as a recording set up for the lab's database has.
	"""
	utc_s = (board.lab0_ns - 37 * 1_000_000_000) / 1e9 + pc_off_s
	at = datetime.fromtimestamp(round(utc_s), timezone.utc).astimezone(EST).isoformat(timespec="seconds")
	record = {"schema": "campy-session/1", "status": "complete", "recording": {"at": at, "stopping": False},
		"annotations": []}
	if lab:
		record["lab"] = {"schema": "lab-session/1", "rig": "rig 1"}
	(folder / "session.json").write_text(json.dumps(record))
	manifest.AddNote(str(folder), "a note campy-labsync must keep")


def clock(folder, sync, board, seconds=SECONDS, jitter_ns=800, drop=(), holdover=(), seed=None, use_writer=True, t0=None):
	"""iobox-clock.json from the box's writer: route a, the Pi's stamps of the sync line."""
	stamps, _ = board.PiStamps(sync, seconds, jitter_ns=jitter_ns, drop=drop)
	fit = clockfile.FitRouteA(sync, stamps, 37, 2500, holdover=list(holdover))
	clockfile.Write(str(folder), "rig-box", {"a": fit}, "a", recording={"sync_seed": sync["seed"] if seed is None
		else seed, "t0_board_us": sync["t0_board_us"] if t0 is None else t0, "folder": os.path.basename(str(folder))},
		holdover=list(holdover), **GOOD)
	return fit


def cameras(folder, seconds=SECONDS):
	"""CamA's files for every trigger, then campy-align's aligned.csv from them."""
	triggered_camera(folder, "CamA", 1, int(seconds * 60) - 1)
	align.Run(str(folder), log=lambda *_: None)
	assert (folder / "CamA" / "aligned.csv").is_file()


def recorder_board_s(t_s, ppm, start_s):
	# A recorder that started at board time start_s, its clock ppm fast: its seconds for board seconds t_s
	return (np.asarray(t_s) - start_s) * (1 + ppm * 1e-6)


def audio(folder, sync, seconds=SECONDS, ppm=40.0, start_s=0.0, rate=FS, stated=None, unplug=None, seed=3):
	"""
	The sync channel's .wav (audio/ch1/), as RECORDER writes it: 16-bit mono, the sync line in bit 0 of each sample
	(the 416H's DIN 1), noise above it. The recorder starts start_s into the trigger's board time, its clock ppm
	fast, sampling at rate while its file says stated (its metadata), and the sync line unplugged (a 0) over the
	board seconds in unplug. Returns the file.
	"""
	up, down = syncmatch.SyncEdges(sync, seconds * 1e6)
	n = int((seconds - start_s) * (1 + ppm * 1e-6) * rate)
	level = np.zeros(n + 1, np.int16)
	for u, d in zip(up / 1e6, down / 1e6):
		if unplug and unplug[0] <= u <= unplug[1]:
			continue
		a, b = np.ceil(recorder_board_s([u, d], ppm, start_s) * rate).astype(np.int64)
		if a >= 0 and b <= n:
			level[a:b] = 1
	noise = np.random.default_rng(seed).integers(-2000, 2000, n + 1).astype(np.int16)
	samples = (noise & ~np.int16(1)) | level
	path = folder / "audio" / "ch1" / "T0000001.wav"
	path.parent.mkdir(parents=True)
	with wave.open(str(path), "wb") as w:
		w.setnchannels(1)
		w.setsampwidth(2)
		w.setframerate(int(stated or rate))
		w.writeframes(samples.astype("<i2").tobytes())
	return path


def run(folder, *more):
	lines = []
	out = labsync.Run([str(folder), *more], say=lines.append)
	return out, "\n".join(lines), {s["name"]: s for s in out["streams"]}


def rows(folder, name):
	with open(folder / (name + "_labtime.csv"), newline="") as f:
		return list(csv.DictReader(f))


def camera_errors_ns(folder, board, sync):
	rule = syncmatch.FrameRule.Read(sync)
	r = rows(folder, "CamA")
	trig = np.array([int(float(x["trigger"])) for x in r])
	truth = board.Lab(rule.RiseUs(trig - 1).astype(np.int64))
	lab = np.array([int(x["lab_ns"]) for x in r], np.int64)
	status = np.array([x["status"] for x in r])
	return (lab - truth)[status == "fit"], status


def audio_errors_ns(folder, board, ppm=40.0, start_s=0.0, rate=FS, stated=None):
	r = rows(folder, "audio")
	sample = np.array([int(x["sample"]) for x in r], np.int64)
	# True board time of each sample: invert the recorder's clock
	board_us = ((sample / rate) / (1 + ppm * 1e-6) + start_s) * 1e6
	truth = board.Lab(np.rint(board_us).astype(np.int64))
	lab = np.array([int(x["lab_ns"]) for x in r], np.int64)
	return lab - truth, r


@pytest.fixture
def rec(tmp_path):
	return tmp_path / "2026-12-20_12-00-00"


def test_a_clean_recording_puts_cameras_and_audio_on_lab_time_within_their_targets(rec, capsys):
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	cameras(rec)
	audio(rec, sync)
	session(rec, board)
	assert labsync.Main([str(rec)]) == 0
	text = capsys.readouterr().out
	out = json.loads((rec / "labclock.json").read_text())
	s = {x["name"]: x for x in out["streams"]}
	assert out["format"] == "campy-labclock/1" and out["status"] == "ok" and out["clock"]["status"] == "ok"
	assert out["clock"]["host_check"]["status"] == "agrees" and out["clock"]["route"] == "a"
	assert s["CamA"]["verdict"] == "meets" and s["CamA"]["target_us"] == 20 and s["CamA"]["not_verified"] == []
	assert s["audio"]["verdict"] == "meets" and s["audio"]["target_us"] == 100
	assert s["audio"]["recorder_to_board"]["missing"] == 0 and s["audio"]["recorder_to_board"]["extra"] == 0
	assert s["audio"]["recorder_to_board"]["drift_ppm"] == pytest.approx(40, abs=2)
	assert s["CamA"]["start_tai"].startswith("2026-12-20 17:00:00.0") and "MEETS" in text
	# Each frame's trigger, and each audio sample, on lab time: against the simulated truth
	cam, status = camera_errors_ns(rec, board, sync)
	assert (status == "fit").all() and np.abs(cam).max() < 5_000
	err, _ = audio_errors_ns(rec, board)
	assert np.percentile(np.abs(err), 99) < 15_000 # within half a sample (40 us) and the fits
	assert s["CamA"]["error_p99_us"]["total"] < 5 and s["audio"]["error_p99_us"]["total"] < 30
	# session.json: lab.sync.labTime added, the rest kept
	sess = json.loads((rec / "session.json").read_text())
	assert sess["lab"]["sync"]["labTime"]["status"] == "ok"
	assert sess["lab"]["sync"]["labTime"]["streams"] == {"CamA": "meets", "audio": "meets"}
	assert sess["lab"]["sync"]["labTime"]["hostCheck"] == "agrees" and sess["lab"]["rig"] == "rig 1"
	assert sess["annotations"][0]["text"] == "a note campy-labsync must keep" and sess["status"] == "complete"
	# The lab times are whole ns as JSON integers, too big for a double
	assert isinstance(s["CamA"]["start_lab_ns"], int) and s["CamA"]["start_lab_ns"] > 1.79e18


def test_a_recorders_verdict_says_beside_it_that_the_datas_own_delay_is_not_in_it(rec, capsys):
	# A recorder is graded on its sync input. How late its sound or voltage sits in the file against that input is not
	# measured, and could be over the target: "MEETS" stood alone on the screen and in the lab's database, and only
	# labclock.json said so
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	cameras(rec)
	audio(rec, sync)
	session(rec, board)
	assert labsync.Main([str(rec)]) == 0 # the verdict itself is as before: the sync input meets the target
	lines = capsys.readouterr().out.splitlines()
	s = {x["name"]: x for x in json.loads((rec / "labclock.json").read_text())["streams"]}
	assert s["audio"]["verdict"] == "meets" and "error_p99_us" in s["audio"]
	at = next(i for i, x in enumerate(lines) if x.split()[:1] == ["audio"])
	assert "MEETS" in lines[at] and "its sync input's times only" in lines[at + 1] and "isn't measured" in lines[at + 1]
	assert lines[at + 1].strip() == s["audio"]["notes"][-1]
	assert sum("sync input's times only" in x for x in lines) == 1 and s["CamA"]["notes"] == [] # not of a camera
	written = (rec / "session.json").read_text()
	lab_time = json.loads(written)["lab"]["sync"]["labTime"]
	assert lab_time["streams"]["audio"] == "meets" and lab_time["dataDelayUs"] == {"audio": None} # null, never 0


@pytest.mark.parametrize("case", ["no match", "no lab time"])
def test_a_recorder_with_no_lab_time_has_no_note_on_what_its_times_leave_out(rec, case):
	sync = start(rec)
	board = Board()
	if case == "no match": # another recording's sync line in the .wav
		clock(rec, sync, board)
		audio(rec, dict(sync, seed=sync["seed"] + 1))
	else: # no iobox-clock.json
		audio(rec, sync)
	session(rec, board)
	_, text, s = run(rec)
	assert s["audio"]["verdict"] == case and "sync input's times only" not in text


def test_a_recording_with_no_lab_block_keeps_its_session_json_as_it_was(rec):
	# A lab block marks a recording for the lab's database: campy-labsync adds to one, never makes one
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	cameras(rec)
	session(rec, board, lab=False)
	before = (rec / "session.json").read_bytes()
	out, text, _ = run(rec)
	assert out["status"] == "ok" and "session.json has no lab block" in text and "labclock.json" in text
	assert (rec / "session.json").read_bytes() == before


@pytest.mark.parametrize("case,said", [("held by another program", "being used by another process"),
	("cut short", "empty, cut short or not JSON"), ("empty", "empty, cut short or not JSON"),
	("held against writing", "can't be written")])
def test_a_session_json_it_cannot_read_or_write_is_said_and_never_called_one_without_a_lab_block(rec, monkeypatch,
		capsys, case, said):
	# session.json has a lab block, but campy-labsync can't use it: on Windows a program can hold a file open with no
	# reading or no writing by others, and a crash can leave it empty or cut. It said the recording wasn't set up for
	# the lab's database, wrote no lab.sync.labTime, and exited 0
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	cameras(rec)
	session(rec, board)
	path = rec / "session.json"
	if case in ("cut short", "empty"):
		path.write_text(path.read_text()[:-40] if case == "cut short" else "")
	before = path.read_bytes()
	held = {"held by another program": "r", "held against writing": "w"}.get(case)
	real_open, real_replace = builtins.open, os.replace
	refuse = lambda file: (_ for _ in ()).throw(PermissionError(errno.EACCES, "The process cannot access the file "
		"because it is being used by another process", str(file)))
	monkeypatch.setattr(manifest.JsonFile, "REPLACE_WAIT_S", 0)
	monkeypatch.setattr(builtins, "open", lambda file, mode="r", *a, **k: refuse(file) if held and held in mode and
		os.path.basename(str(file)) == "session.json" else real_open(file, mode, *a, **k))
	monkeypatch.setattr(os, "replace", lambda src, dst: refuse(dst) if held and os.path.basename(str(dst)) ==
		"session.json" else real_replace(src, dst))
	assert labsync.Main([str(rec)]) == 1 # every stream met its target, but the database's copy isn't there
	monkeypatch.undo()
	text = capsys.readouterr().out
	assert "has no lab block" not in text and said in text and "lab.sync.labTime isn't in it" in text
	assert path.read_bytes() == before and sorted(p.name for p in rec.glob("session.json*")) == ["session.json"]
	out = json.loads((rec / "labclock.json").read_text())
	assert out["status"] == "ok" and out["streams"][0]["verdict"] == "meets" # the result itself is whole
	check = out["clock"]["host_check"]
	if case == "held against writing":
		assert check["status"] == "agrees"
	else: # nor is it called a session.json with no start time
		assert check["status"] == "not cross-checked" and "can't be read" in check["said"]


def test_a_60_s_unplugged_sync_line_is_not_verified_never_fitted_across(rec):
	# The recorder's own sync line out for 60 s (audio), and the box's tap out for 60 s (the box's fit)
	sync = start(rec)
	board = Board()
	rises = board.SyncRises(sync, SECONDS)
	tap_out = np.flatnonzero((rises > 150e6) & (rises < 210e6))
	clock(rec, sync, board, drop=[tap_out])
	cameras(rec)
	audio(rec, sync, unplug=(40, 100))
	session(rec, board)
	out, text, s = run(rec)
	assert out["status"] == "not verified" and labsync.Main([str(rec), "--no-session"]) == 1
	a = s["audio"]
	assert a["verdict"] == "not verified"
	(hole,) = [w for w in a["not_verified"] if "recorder's sync line" in w["why"]]
	assert "no pulse for 6" in hole["why"] and 38 < hole["from_recorder_s"] < 40 and 100 < hole["to_recorder_s"] < 102
	r = rows(rec, "audio")
	gaps = [x for x in r if x["to_next"] == "gap"]
	assert len(gaps) == 1 and float(gaps[0]["recorder_s"]) == pytest.approx(hole["from_recorder_s"], abs=1e-5)
	# The box's own 60 s gap: frames inside it are bridged, not verified, and named
	c = s["CamA"]
	assert c["verdict"] == "not verified"
	(box_gap,) = c["not_verified"]
	assert "the box's fit: no edges for 6" in box_gap["why"]
	assert 140e6 < box_gap["from_board_us"] < 155e6 and 205e6 < box_gap["to_board_us"] < 215e6
	cam, status = camera_errors_ns(rec, board, sync)
	assert (status == "gap").sum() > 50 * 60 and np.abs(cam).max() < 5_000 # the verified frames are still right
	assert "not verified: the box's fit" in text and "not verified: the recorder's sync line" in text


@pytest.mark.parametrize("at_s,pause_s", [(121.35, 26.72), (142.94, 5.74), (155.88, 55.63), (178.5, 4.0), (147.9, 2.6),
	(149.2, 1.1)])
def test_a_recorder_that_stopped_sampling_for_seconds_is_not_verified_there(rec, at_s, pause_s):
	# Its file goes straight on, so two neighbouring rows are 2 s apart in it and up to a minute on the board. Where the pause
	# ended just past a join of the fit, each piece was a clean line, and the stream read "meets" (red team, redteam-1)
	sync, board = start(rec), Board()
	clock(rec, sync, board)
	session(rec, board)
	edges = np.stack(syncmatch.SyncEdges(sync, SECONDS * 1e6), 1) / 1e6
	t = np.ceil(recorder_board_s(edges, 40.0, 0.0) * FS) / FS
	there = (edges[:, 0] < at_s) | (edges[:, 0] > at_s + pause_s)
	np.save(rec / "mic.npy", (t - pause_s * (edges[:, :1] > at_s))[there])
	_, text, s = run(rec, "--stream", "audio:mic={}".format(rec / "mic.npy"))
	r = rows(rec, "mic")
	i = int(np.argmax(np.diff([int(x["lab_ns"]) for x in r]) / 1e9 - np.diff([float(x["recorder_s"]) for x in r])))
	assert s["mic"]["verdict"] == ("not verified" if pause_s > 5 else "fails") and r[i]["to_next"] == "gap"
	w, = [w for w in s["mic"]["not_verified"] if "match nothing in the plan" not in w["why"]] # those near it, by the wrong line
	assert "stopped sampling for about {:.1f} s".format(pause_s) in w["why"] and w["why"] in text and "unplugged" not in text
	assert (w["from_lab_ns"], w["to_lab_ns"]) == (int(r[i]["lab_ns"]), int(r[i + 1]["lab_ns"]))


def test_pulses_that_match_nothing_in_the_plan_are_not_verified_and_another_recordings_are_let_be(rec):
	# A few pulses before a pause can each match a wrong pulse of the plan by chance: one of six did, and the stream read
	# "meets" with that row 26 s off. The five beside it, that matched nothing, are what tells
	sync, board = start(rec), Board()
	clock(rec, sync, board)
	session(rec, board)
	edges = np.stack(syncmatch.SyncEdges(sync, SECONDS * 1e6), 1) / 1e6
	other = 0.003 + np.arange(6)[:, None] * 0.7231 + [0, 0.01] # six pulses of no plan of this recording
	def verdict(*parts):
		np.save(rec / "mic.npy", np.ceil(np.concatenate(parts) * FS) / FS)
		return run(rec, "--stream", "audio:mic={}".format(rec / "mic.npy"))[2]["mic"], [r["to_next"] for r in rows(rec, "mic")]
	early, late = edges[edges[:, 0] < 100], edges[edges[:, 0] > 106]
	mic, to_next = verdict(early, other + 100.5, late)
	why = [w["why"] for w in mic["not_verified"]]
	assert mic["verdict"] == "not verified" and "gap" in to_next and any("in a row match nothing in the plan" in w for w in why)
	mic, to_next = verdict(other, edges + 20) # an earlier recording's pulses in the same file, before all of this one's
	assert mic["verdict"] == "meets" and mic["recorder_to_board"]["extra"] >= 5 and "gap" not in to_next


def box_log(folder, sync, seconds=SECONDS):
	"""campy-box's record of the camera pulses' end, as its Event writes it (test_box.py checks the real one is read)."""
	period = syncmatch.FrameRule.Read(sync).MeanPeriodUs()
	frames = int(seconds * 1e6 // period)
	(folder / "box").mkdir()
	(folder / "box" / "campy-box.events.jsonl").write_text('{"kind":"cameras_start","fps":60}\n' + json.dumps(dict(
		kind="cameras_end", frames=frames, board_us=int(sync["t0_board_us"] + frames * period), host_ns=HOST0), separators=(
		",", ":")) + "\n")


def pps_clock(folder, sync, board, seconds=SECONDS):
	"""iobox-clock.json by route b: its PPS says how long the box ran, not how long the trigger did."""
	pps, heard = board.Pps(seconds, t0_board_us=T0)
	clockfile.Write(str(folder), "rig-box", {"b": clockfile.FitRouteB(pps, heard, t0_board_us=T0)}, "b", recording={
		"sync_seed": sync["seed"], "t0_board_us": T0, "folder": folder.name}, **GOOD)


UNSURE = "a camera unsure of its first trigger" # it wasn't grabbing before the trigger started, as far as anyone knows


def said_by(source, rec, sync, board):
	"""The recording's files with one thing in them that says how long the trigger ran (240 s), or none."""
	if source == "the box's stamps":
		clock(rec, sync, board)
	else:
		pps_clock(rec, sync, board, SECONDS + 100) # the box ran on
	if source == "campy-box's log":
		box_log(rec, sync)
	if source in ("a camera", UNSURE):
		cameras(rec)
	session(rec, board)


@pytest.mark.parametrize("source", ["campy-box's log", "the box's stamps", "a camera", UNSURE])
@pytest.mark.parametrize("unplug", [(60, SECONDS), (0, 180)], ids=["out-to-the-end", "in-late"])
def test_a_sync_line_out_at_an_end_of_a_recorders_file_is_not_verified(rec, unplug, source):
	# The audio's sync cable came out at 60 s and stayed out, or went in at 180 s. Holes were looked for only between two
	# matched pulses, so the audio read "meets" over the whole stream, and nothing named the 180 s without one
	sync = start(rec, ready=() if source == UNSURE else ("CamA",))
	board = Board()
	said_by(source, rec, sync, board)
	audio(rec, sync, unplug=unplug)
	out, text, s = run(rec)
	a = s["audio"]
	assert a["recorder_to_board"]["matched"] < 110 and a["verdict"] == "not verified" and out["status"] == "not verified"
	(hole,) = a["not_verified"]
	assert "no pulse in the {} 1".format("last" if unplug[0] else "first") in hole["why"] and hole["why"] in text
	assert hole["from_recorder_s"] == pytest.approx(unplug[0], abs=1.1) and hole["to_recorder_s"] == pytest.approx(unplug[1],
		abs=1.1)
	ends = [int(x) for x in board.Lab([int(unplug[0] * 1e6), int(unplug[1] * 1e6)])]
	assert [hole["from_lab_ns"], hole["to_lab_ns"]] == pytest.approx(ends, abs=1.1e9)
	if unplug[0]:
		assert {"campy-box's log": "campy-box's log has its end", "the box's stamps": "the box stamped", "a camera":
			"CamA has frames", UNSURE: "CamA has frames"}[source] in hole["why"]


@pytest.mark.parametrize("source", ["campy-box's log", "the box's stamps", "a camera", UNSURE])
def test_a_recorder_that_starts_before_the_trigger_and_ends_after_it_misses_no_pulse(rec, source):
	# 30 s before the trigger's first pulse and 60 s after its last, none is due: the trigger stopped at 240 s
	sync = start(rec, ready=() if source == UNSURE else ("CamA",))
	board = Board()
	said_by(source, rec, sync, board)
	path = audio(rec, sync, seconds=SECONDS + 60, start_s=-30.0, unplug=(SECONDS, SECONDS + 60))
	with wave.open(str(path)) as w:
		assert w.getnframes() / w.getframerate() == pytest.approx(SECONDS + 90, abs=0.1)
	out, text, s = run(rec)
	assert s["audio"]["verdict"] == "meets" and s["audio"]["not_verified"] == [] and out["status"] == ("ok" if source != UNSURE else
		"not verified") # the camera itself
	# Only campy-box's log has the trigger's very end: by the others it ran at least that long, which is said
	assert any("runs on for" in n for n in s["audio"]["notes"]) == (source != "campy-box's log")


@pytest.mark.parametrize("runs_on,verdict", [(60, "not verified"), (0, "meets")])
def test_a_file_that_runs_on_with_nothing_to_say_the_trigger_had_stopped_is_not_verified(rec, runs_on, verdict):
	# No log of campy-box's, no stamps of the sync line, no camera: a pulled cable and a stopped trigger look the same
	sync = start(rec)
	board = Board()
	said_by(None, rec, sync, board)
	audio(rec, sync, seconds=SECONDS + runs_on, unplug=(SECONDS, SECONDS + runs_on))
	_, text, s = run(rec)
	assert s["audio"]["verdict"] == verdict
	assert ("nothing says whether the trigger had stopped" in text) == bool(runs_on)


def test_a_sync_line_dead_at_its_source_is_seen_by_the_cameras(rec):
	# Every copy of the sync line ends at 60 s together, the box's own stamps of it too. The cameras went on to 240 s
	sync = start(rec)
	board = Board()
	clock(rec, sync, board, seconds=60)
	cameras(rec)
	audio(rec, sync, unplug=(60, SECONDS))
	session(rec, board)
	_, _, s = run(rec)
	(hole,) = s["audio"]["not_verified"]
	assert s["audio"]["verdict"] == "not verified" and "CamA has frames of its pulses to board time 2" in hole["why"]
	assert hole["from_lab_ns"] is not None and hole["to_lab_ns"] is None # past the box's fit: no lab time there


def test_another_recordings_box_log_says_nothing_of_this_trigger(rec):
	sync = start(rec)
	box_log(rec, sync, 600)
	log = rec / "box" / "campy-box.events.jsonl"
	assert labsync.TriggerRan(str(rec), sync, None)["end"] == pytest.approx(600e6, abs=2e4)
	assert labsync.TriggerRan(str(rec), dict(sync, t0_board_us=T0 - 900_000_000), None)["end"] is None # it began 15 minutes later
	log.write_text(log.read_text()[:-30]) # cut short
	assert labsync.TriggerRan(str(rec), sync, None) == dict(end=None, log="campy-box's log doesn't have its end", seen=[])


def test_an_open_ephys_sync_line_out_to_the_recordings_end_is_not_verified(rec):
	# The Record Node's continuous data says how long it recorded; its TTL events stop at 60 s
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	session(rec, board)
	node, _ = record_node(rec.parent, str(rec / "sync.json"), seconds=SECONDS - 10)
	(ttl,) = node.glob("experiment1/recording1/events/*/TTL")
	arrays = {name: np.load(ttl / name) for name in ("states.npy", "sample_numbers.npy")}
	keep = arrays["sample_numbers.npy"] < 1_234_567 + 64 * 30_000 # board time 0 is 4 s in
	for name, values in arrays.items():
		np.save(ttl / name, values[keep])
	_, _, s = run(rec, "--stream", "openephys:probeA={}".format(node))
	p = s["probeA"]
	assert p["verdict"] == "not verified" and "no pulse in the last 1" in p["not_verified"][0]["why"]
	# Without its continuous data nothing says so, and that is said
	(rec.parent / "gone").mkdir()
	shutil.move(str(node / "experiment1" / "recording1" / "continuous"), str(rec.parent / "gone"))
	_, text, s = run(rec, "--stream", "openephys:probeA={}".format(node))
	assert s["probeA"]["not_verified"] == [] and "doesn't say when the recorder started and stopped" in text and "list of edge times, or" in text


LONG_H = 9 # hours


@pytest.mark.parametrize("start_h", [5.0, 7.0, 7.5])
def test_an_hour_from_late_in_a_long_recording_is_all_put_on_lab_time(rec, start_h):
	# A long recording's later files start hours in. The sync line was planned for the file's own length and 6 hours: the
	# file from 7 h got lab times for its first 2 minutes and still read "meets", and the one from 7.5 h read "no match"
	sync = start(rec)
	board = Board()
	clock(rec, sync, board, seconds=LONG_H * 3600)
	session(rec, board)
	up, down = (e / 1e6 for e in syncmatch.SyncEdges(sync, (start_h + 1) * 3600e6))
	own = up > start_h * 3600
	edges_ = np.c_[up[own], down[own]] - start_h * 3600
	np.save(rec.parent / "T0000008.npy", np.ceil(edges_ * (1 + 40e-6) * FS) / FS)
	_, _, s = run(rec, "--stream", "audio:T0000008={}".format(rec.parent / "T0000008.npy"))
	a = s["T0000008"]
	assert a["verdict"] == "meets" and a["recorder_to_board"]["matched"] == a["recorder_to_board"]["rises"] == len(edges_)
	lab = np.array([int(r["lab_ns"]) for r in rows(rec, "T0000008")], np.int64)
	assert np.abs(lab - board.Lab((up[own] * 1e6).astype(np.int64))).max() < 50_000 # a sample is 40 us


def test_a_wav_copied_only_in_part_is_no_match(rec, capsys):
	# Its header says 240 s, and it holds 60: a network share dropped out. It read "meets" over the whole stream, with nothing
	# said, and campy-session post's audio step said "done"
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	session(rec, board)
	box_log(rec, sync)
	path = audio(rec, sync)
	whole = path.read_bytes()
	path.write_bytes(whole[:len(whole) // 4])
	assert labsync.Main([str(rec)]) == 1
	_, _, s = run(rec)
	assert s["audio"]["verdict"] == "no match" and "cut short: it holds 60.0 s, and its header says 240.0 s" in s["audio"][
		"recorder_to_board"]["problem"]
	with pytest.raises(SystemExit, match="cut short"):
		syncmatch.Run([str(path), "--sync", str(rec / "sync.json")])
	path.write_bytes(whole) # copied again
	assert run(rec)[2]["audio"]["verdict"] == "meets"


@pytest.mark.parametrize("case", ["cut short", "its end zeros", "its end zeros, from sample 0", "held by another program"])
def test_an_open_ephys_stream_whose_sample_numbers_cannot_be_read_is_no_match(rec, monkeypatch, case):
	# The sync line came out at 60 s of 230. A copy of the continuous data's sample numbers stopped partway: the stream read
	# "meets", and the note beside it called it a list of times
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	session(rec, board)
	box_log(rec, sync)
	node, _ = record_node(rec.parent, str(rec / "sync.json"), seconds=SECONDS - 10, first=0 if case.endswith("sample 0") else
		1_234_567)
	(numbers,) = node.glob("experiment1/recording1/continuous/*/sample_numbers.npy")
	stream = "openephys:probeA={}".format(node)
	assert run(rec, "--stream", stream)[2]["probeA"]["verdict"] == "meets"
	if case == "cut short":
		whole = numbers.read_bytes()
		numbers.write_bytes(whole[:len(whole) // 2])
	elif case.startswith("its end zeros"): # a copy that gives the new file its full size first, stopped at three quarters
		whole = numbers.read_bytes()
		numbers.write_bytes(whole[:len(whole) * 3 // 4] + bytes(len(whole) - len(whole) * 3 // 4))
	else:
		load = np.load
		def held(file, *a, **k):
			if str(file) == str(numbers):
				raise PermissionError(errno.EACCES, "Permission denied", str(file))
			return load(file, *a, **k)
		monkeypatch.setattr(np, "load", held)
	_, text, s = run(rec, "--stream", stream)
	assert s["probeA"]["verdict"] == "no match" and "sample_numbers.npy" in s["probeA"]["recorder_to_board"]["problem"]
	assert "cut short?" in text and ("Permission denied" in text) == (case == "held by another program")
	summary, _ = syncmatch.Run([str(node), "--sync", str(rec / "sync.json")]) # which needs no more than the events
	assert summary["matched"] == summary["rises"]


def wav_of(path, edges, seconds):
	"""A sync channel's .wav with these (rise, fall) times, s, on its line."""
	level = np.zeros(int(seconds * FS), "<i2")
	for a, b in np.ceil(edges * FS).astype(np.int64):
		level[a:b] = 1
	path.parent.mkdir(parents=True, exist_ok=True)
	with wave.open(str(path), "wb") as w:
		w.setparams((1, 2, FS, 0, "NONE", None))
		w.writeframes(level.tobytes())


@pytest.mark.parametrize("source", ["campy-box's log", "the box's stamps", "a camera"])
@pytest.mark.parametrize("where,pause_s", [("after", 300), ("before", 300), ("after", 3)])
def test_another_recordings_pulses_in_the_file_mark_nothing_down(rec, where, pause_s, source):
	# The recorder was left running: the next recording's sync line is in its file too, 5 minutes on, or the last one's before
	# this one. One in six of those pulses is within 50 ms of a planned one, and was taken for it: the audio, with every
	# pulse of this recording, read "fails", 36 ms off
	sync = start(rec)
	board = Board()
	said_by(source, rec, sync, board)
	edges_ = lambda s: np.stack(syncmatch.SyncEdges(s, SECONDS * 1e6), 1) / 1e6
	own, other = edges_(sync), edges_(dict(sync, seed=sync["seed"] + 1))
	both = np.concatenate([own, other + SECONDS + pause_s] if where == "after" else [other, own + SECONDS + pause_s])
	wav_of(rec / "audio" / "ch1" / "T0000001.wav", both, 2 * SECONDS + 330)
	out, _, s = run(rec)
	a = s["audio"]
	assert a["verdict"] == "meets" and out["status"] == "ok", (a["not_verified"], a.get("worst_stretch"))
	m = a["recorder_to_board"]
	assert (m["matched"], m["missing"], m["extra"]) == (len(own), 0, len(other)) and m["residual_max_us"] < 50
	assert len(rows(rec, "audio")) == len(own)


def test_two_recordings_of_one_seed_in_a_file_are_said(rec):
	# A rig whose config fixes syncSeed: nothing in the file says which of the two is this recording
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	session(rec, board)
	own = np.stack(syncmatch.SyncEdges(sync, SECONDS * 1e6), 1) / 1e6
	wav_of(rec / "audio" / "ch1" / "T0000001.wav", np.concatenate([own, own + SECONDS + 300]), 2 * SECONDS + 330)
	a = run(rec)[2]["audio"]
	said = re.search(r"starts over in it, by ([0-9.]+) s", a["recorder_to_board"]["problem"])
	assert a["verdict"] == "no match" and SECONDS + 300 <= float(said[1]) < SECONDS + 400


@pytest.mark.parametrize("witness", ["another recorder", "its own next file", "none"])
def test_a_camera_lost_early_is_not_taken_for_the_triggers_end(rec, witness):
	# CamA was unplugged at 60 s, and the audio's sync cable came out at 150 s of 240. Nothing says when the trigger stopped.
	# The camera's last frame was taken for it, so the audio read "meets": without any camera it read "not verified"
	sync = start(rec)
	board = Board()
	pps_clock(rec, sync, board, SECONDS + 100)
	session(rec, board)
	cameras(rec, 60)
	path = audio(rec, sync, unplug=(150, SECONDS))
	more = ()
	if witness == "another recorder":
		node, _ = record_node(rec.parent, str(rec / "sync.json"), seconds=SECONDS)
		more = ("--stream", "openephys:probeA={}".format(node))
	if witness == "its own next file": # RECORDER closed the first at 240 s; by then the cable was in again
		later = np.stack(syncmatch.SyncEdges(sync, 330e6), 1) / 1e6
		wav_of(path.with_name("T0000002.wav"), later[later[:, 0] > SECONDS + 1] - SECONDS, 91)
	_, text, s = run(rec, *more)
	a = s["audio" if witness != "its own next file" else "audio_T0000001"]
	(hole,) = a["not_verified"]
	assert a["verdict"] == "not verified" and hole["from_recorder_s"] == pytest.approx(150, abs=1.1)
	assert {"another recorder": "probeA has its pulses to board time 2", "its own next file": "audio_T0000002 has its pulses to "
		"board time 329", "none": "nothing shows it running any later (CamA has frames"}[witness] in hole["why"]
	if witness == "another recorder":
		assert s["probeA"]["verdict"] == "meets"
	if witness == "its own next file":
		assert s["audio_T0000002"]["verdict"] == "meets"


@pytest.mark.parametrize("out_s,verdict", [(SECONDS, "meets"), (150, "not verified")])
def test_a_ratcam_that_films_on_shows_no_trigger_running(rec, out_s, verdict):
	# The trigger stopped at 240 s, and a RatCam, which times its own frames, filmed on for a minute, as the audio recorded on.
	# Only its frames between SYNC pulses say that the trigger ran
	sync, board = start(rec, ready=("Eye",)), Board()
	pps_clock(rec, sync, board, SECONDS + 100)
	session(rec, board)
	rise = syncmatch.FrameRule.Read(sync).RiseUs(np.arange(SECONDS * 60)) / 1e6
	ratcam(rec, "Eye", 0, 0, start_s=0.1, duration_s=SECONDS + 59.5, pulse_times=list(rise[rise < SECONDS]))
	align.Run(str(rec), log=lambda *_: None)
	audio(rec, sync, seconds=SECONDS + 60, unplug=(out_s, SECONDS + 60))
	_, text, s = run(rec)
	assert s["Eye"]["frames_far_from_pulses"] > 1000 and s["audio"]["verdict"] == verdict, s["audio"]
	assert "Eye has frames of its pulses to board time 2" in text and "board time 29" not in text


def test_two_recorders_on_one_sync_cable_do_not_vouch_for_each_other(rec):
	# The cable that carries the sync line to both came out at 150 s. Each one's pulses end where the other's do, and that
	# doesn't say that the trigger stopped there
	sync = start(rec)
	board = Board()
	pps_clock(rec, sync, board, SECONDS + 100)
	session(rec, board)
	audio(rec, sync, unplug=(150, SECONDS))
	node, _ = record_node(rec.parent, str(rec / "sync.json"), seconds=SECONDS)
	(ttl,) = node.glob("experiment1/recording1/events/*/TTL")
	arrays = {name: np.load(ttl / name) for name in ("states.npy", "sample_numbers.npy")}
	for name, values in arrays.items():
		np.save(ttl / name, values[arrays["sample_numbers.npy"] < 1_234_567 + 154 * 30_000])
	_, _, s = run(rec, "--stream", "openephys:probeA={}".format(node))
	for name, other in (("audio", "probeA"), ("probeA", "audio")):
		assert s[name]["verdict"] == "not verified" and "{} has its pulses to board time 1".format(other) in s[name][
			"not_verified"][0]["why"]


def test_a_recorder_says_the_trigger_ran_by_its_own_pulses_only(rec):
	# A second recorder was left running into the next recording. The pulses it has of that one are no sign that this
	# recording's trigger still ran, so they don't mark down the audio, which recorded on without them
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	session(rec, board)
	audio(rec, sync, seconds=SECONDS + 400, unplug=(SECONDS, SECONDS + 400))
	edges_ = lambda s: np.stack(syncmatch.SyncEdges(s, SECONDS * 1e6), 1) / 1e6
	np.save(rec.parent / "mic2.npy", np.concatenate([edges_(sync), edges_(dict(sync, seed=sync["seed"] + 1)) + SECONDS + 60]))
	_, _, s = run(rec, "--stream", "audio:mic2={}".format(rec.parent / "mic2.npy"))
	assert s["mic2"]["recorder_to_board"]["extra"] > 300 and s["audio"]["verdict"] == s["mic2"]["verdict"] == "meets", s["audio"]


def test_an_aligned_csv_that_alignment_json_does_not_describe_says_nothing_of_the_trigger(rec):
	# As many frames, from the same first trigger, and another last one: of another run of campy-align, or another recording
	sync = start(rec)
	board = Board()
	pps_clock(rec, sync, board, SECONDS + 100)
	session(rec, board)
	cameras(rec)
	path = rec / "CamA" / "aligned.csv"
	lines = path.read_text().splitlines()
	frame, trigger, *rest = lines[-1].split(",")
	path.write_text("\n".join(lines[:-1] + [",".join([frame, str(290 * 60), *rest])]) + "\n")
	audio(rec, sync, seconds=SECONDS + 60, unplug=(SECONDS, SECONDS + 60))
	_, text, s = run(rec)
	assert s["audio"]["verdict"] == "not verified" and "no camera or other recorder shows it" in text and "CamA has frames" not in text


def test_a_hole_at_a_files_end_goes_no_further_than_the_file(rec):
	# The recorder stopped at 200 s of the trigger's 240, its cable out from 100 s
	sync = start(rec)
	board = Board()
	said_by("campy-box's log", rec, sync, board)
	audio(rec, sync, seconds=200, unplug=(100, 200))
	(hole,) = run(rec)[2]["audio"]["not_verified"]
	assert hole["to_recorder_s"] == pytest.approx(200, abs=0.02) and "no pulse in the last 100." in hole["why"]
	assert hole["to_lab_ns"] == pytest.approx(int(board.Lab([200_000_000])[0]), abs=2e7)


@pytest.mark.parametrize("source", ["a camera to the end", "a camera lost early", "the box's stamps"])
def test_a_box_log_that_cannot_be_opened_is_said(rec, monkeypatch, source):
	# The log has the trigger's end, and another program holds it (Windows), or this user may not read it. It was taken for
	# one that doesn't say, and with a camera lost early the audio, its cable out from 150 s, read "meets"
	sync = start(rec)
	board = Board()
	said_by("the box's stamps" if source == "the box's stamps" else None, rec, sync, board)
	if source != "the box's stamps":
		cameras(rec, SECONDS if source == "a camera to the end" else 60)
	box_log(rec, sync)
	audio(rec, sync, seconds=SECONDS + 60, unplug=(150 if source == "a camera lost early" else SECONDS, SECONDS + 60))
	before = run(rec)[2]["audio"]["verdict"]
	real = builtins.open
	def held(file, *a, **k):
		if str(file).endswith("campy-box.events.jsonl"):
			raise PermissionError(errno.EACCES, "Permission denied", str(file))
		return real(file, *a, **k)
	monkeypatch.setattr(builtins, "open", held)
	_, text, s = run(rec)
	assert s["audio"]["verdict"] == before == ("not verified" if source == "a camera lost early" else "meets")
	assert "campy-box's log can't be read just now (Permission denied" in text and "doesn't have its end" not in text


@pytest.mark.parametrize("out_s", [97, 150])
def test_a_holdover_to_the_end_hides_no_sync_line_that_was_out(rec, out_s):
	# The box stamped every pulse to 240 s, but lost its time source at 100 s, so its fit ends there, and that was taken for how
	# long it had stamped: with the audio's cable out at 97 s, it read "meets" with 143 s missing
	sync = start(rec)
	board = Board()
	fit = clock(rec, sync, board, holdover=[dict(from_tai_ns=int(board.Lab([100_000_000])[0]), to_tai_ns=LAB0_NS + 400 * 10**9,
		state="holdover")])
	assert fit["segments"][-1]["to_board_us"] < 101e6 and fit["inputs"]["matched"] == fit["inputs"]["edges"] > 390
	audio(rec, sync, unplug=(out_s, SECONDS))
	session(rec, board)
	a = run(rec)[2]["audio"]
	hole = a["not_verified"][-1]
	assert a["verdict"] == "not verified" and "the box stamped its sync pulses to board time 23" in hole["why"]
	assert hole["from_recorder_s"] == pytest.approx(out_s, abs=1.1) and hole["to_recorder_s"] > SECONDS - 2


def test_box_holdover_is_named_and_what_falls_in_it_is_not_verified(rec):
	sync = start(rec)
	board = Board()
	hold = [{"from_tai_ns": int(board.Lab([100_000_000])[0]), "to_tai_ns": int(board.Lab([140_000_000])[0]),
		"state": "holdover", "source": "ptp4l: grandmaster lost"}]
	clock(rec, sync, board, holdover=hold)
	cameras(rec)
	audio(rec, sync)
	session(rec, board)
	out, text, s = run(rec)
	assert out["clock"]["holdover"][0]["source"] == "ptp4l: grandmaster lost"
	for name in ("CamA", "audio"):
		assert s[name]["verdict"] == "not verified"
		(w,) = s[name]["not_verified"]
		assert "holdover" in w["why"] and w["from_lab_ns"] >= hold[0]["from_tai_ns"] - 2_000_000_000
	assert out["status"] == "not verified"
	assert json.loads((rec / "session.json").read_text())["lab"]["sync"]["labTime"]["status"] == "not verified"


class FullDisk:
	"""A file on a disk with room for only so many more characters: what fits is written, then ENOSPC."""

	def __init__(self, f, room):
		self.f, self.room = f, room

	def write(self, text):
		if len(text) > self.room:
			self.f.write(text[:self.room])
			self.f.flush()
			raise OSError(errno.ENOSPC, "No space left on device", self.f.name)
		self.room -= len(text)
		return self.f.write(text)

	def __getattr__(self, name):
		return getattr(self.f, name)

	def __enter__(self):
		return self

	def __exit__(self, *exc):
		self.f.close()


@pytest.mark.parametrize("full_at", ["CamA_labtime.csv", "audio_labtime.csv", "labclock.json"])
def test_a_rerun_stopped_by_a_full_disk_leaves_the_earlier_runs_files_whole(rec, monkeypatch, capsys, full_at):
	# The disk fills as campy-labsync, run again, writes one of its files. Each _labtime.csv was written in place, so
	# one cut mid-row stood beside the earlier labclock.json, which said it met its target
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	cameras(rec)
	audio(rec, sync)
	session(rec, board)
	run(rec)
	before = {p.name: p.read_bytes() for p in rec.iterdir() if p.is_file()}
	clock(rec, sync, board, jitter_ns=5_000) # another fit: the second run's files would differ
	before["iobox-clock.json"] = (rec / "iobox-clock.json").read_bytes()
	real_open = builtins.open
	monkeypatch.setattr(builtins, "open", lambda file, mode="r", *a, **k: FullDisk(real_open(file, mode, *a, **k), 1000)
		if "w" in mode and os.path.basename(str(file)).startswith(full_at) else real_open(file, mode, *a, **k))
	assert labsync.Main([str(rec)]) == 1
	monkeypatch.undo()
	assert "No space left on device" in capsys.readouterr().err
	assert {p.name: p.read_bytes() for p in rec.iterdir() if p.is_file()} == before # nor any partial file left
	out, _, _ = run(rec) # with room again, all of it is new
	assert out["status"] == "ok" and all((rec / n).read_bytes() != before[n] for n in ("CamA_labtime.csv",
		"audio_labtime.csv", "labclock.json"))


def test_a_labtime_file_that_cannot_be_replaced_leaves_no_labclock_json_vouching_for_it(rec, monkeypatch, capsys):
	# Windows: audio_labtime.csv is open in a program that lets no one replace it (Excel). CamA's file is the new run's
	# by then and the audio's the old one's, so no labclock.json stands beside them
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	cameras(rec)
	audio(rec, sync)
	session(rec, board)
	run(rec)
	real_replace = os.replace

	def replace(src, dst):
		if os.path.basename(str(dst)) == "audio_labtime.csv":
			raise PermissionError(errno.EACCES, "The process cannot access the file because it is being used by another "
				"process", str(dst))
		real_replace(src, dst)
	monkeypatch.setattr(os, "replace", replace)
	assert labsync.Main([str(rec)]) == 1
	monkeypatch.undo()
	err = capsys.readouterr().err
	assert "audio_labtime.csv" in err and "close the program that holds the file" in err
	assert not (rec / "labclock.json").exists() and not list(rec.glob("*.partial"))
	# Nor does session.json go on giving the lab's database the earlier run's "ok"
	kept = json.loads((rec / "session.json").read_text())
	assert kept["lab"]["sync"]["labTime"]["status"] == "problem" and kept["lab"]["sync"]["labTime"]["streams"] == {}
	assert kept["annotations"][0]["text"] == "a note campy-labsync must keep"
	assert labsync.Main([str(rec)]) == 0 and (rec / "labclock.json").exists()
	assert json.loads((rec / "session.json").read_text())["lab"]["sync"]["labTime"]["status"] == "ok"


def test_a_rerun_that_gives_no_lab_time_removes_the_earlier_runs_lab_times(rec):
	# The box's clock file replaced by its refused note, as the box's own writer leaves it. Every stream then has no lab
	# time, but the first run's _labtime.csv files stayed, every row still "fit"
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	cameras(rec)
	audio(rec, sync)
	session(rec, board)
	node, _ = record_node(rec.parent, str(rec / "sync.json"), seconds=SECONDS - 10)
	run(rec, "--stream", "openephys:probeA={}".format(node))
	probe = (rec / "probeA_labtime.csv").read_bytes()
	# Run again without --stream: probeA's file is of a stream this run knows nothing of, so it is left, and said
	out, text, _ = run(rec)
	assert (rec / "probeA_labtime.csv").read_bytes() == probe
	assert "Left as before: probeA_labtime.csv" in text and "Removed" not in text and "don't use" not in text
	clockfile.WriteRefused(str(rec), "rig-box", "the kernel's TAI offset is 0 s, not 37 s", 0, True,
		board.lab0_ns - 37 * 10**9, None, recording={"sync_seed": sync["seed"]})
	out, text, s = run(rec)
	assert {x["verdict"] for x in s.values()} == {"no lab time"} and set(s) == {"CamA", "audio"}
	assert [p.name for p in rec.glob("*_labtime.csv")] == ["probeA_labtime.csv"]
	assert "Removed CamA_labtime.csv, audio_labtime.csv: from an earlier run" in text
	assert "Left as before: probeA_labtime.csv" in text and "don't use the lab times there" in text


def test_a_rerun_that_no_longer_matches_a_recorder_removes_its_earlier_lab_times(rec):
	# One stream loses its match (its .wav cut to a few seconds); the camera still has lab time
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	cameras(rec)
	wav = audio(rec, sync)
	session(rec, board)
	run(rec)
	with wave.open(str(wav), "rb") as w:
		params, samples = w.getparams(), w.readframes(3 * FS)
	with wave.open(str(wav), "wb") as w:
		w.setparams(params)
		w.writeframes(samples)
	out, text, s = run(rec)
	assert s["audio"]["verdict"] == "no match" and s["CamA"]["verdict"] == "meets"
	assert [p.name for p in rec.glob("*_labtime.csv")] == ["CamA_labtime.csv"]
	assert "Removed audio_labtime.csv: from an earlier run, and this one gives that stream no lab time" in text


def test_a_recorder_started_late_is_placed_on_lab_time(rec):
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	audio(rec, sync, start_s=120.0)
	session(rec, board)
	out, _, s = run(rec)
	a = s["audio"]
	assert a["verdict"] == "meets"
	assert a["recorder_to_board"]["offset_s"] == pytest.approx(-120.0, abs=0.01) # board 0 is 120 s before its start
	assert a["start_tai"].startswith("2026-12-20 17:02:0") # its first pulse, a little after 120 s in
	err, _ = audio_errors_ns(rec, board, start_s=120.0)
	assert np.percentile(np.abs(err), 99) < 15_000


def test_a_recording_across_midnight_tai_reads_straight_through(rec):
	# 00:00 TAI (6:59:23 PM in Princeton in winter) 2 minutes into the recording
	sync = start(rec)
	board = Board(lab0_ns=20_808 * DAY_NS - 120 * 1_000_000_000)
	clock(rec, sync, board)
	cameras(rec)
	audio(rec, sync)
	session(rec, board)
	out, _, s = run(rec)
	assert out["status"] == "ok" and out["clock"]["host_check"]["status"] == "agrees"
	c = s["CamA"]
	assert c["start_tai"].startswith("2026-12-20 23:58:00") and c["end_tai"].startswith("2026-12-21 00:01:5")
	cam, status = camera_errors_ns(rec, board, sync)
	assert (status == "fit").all() and np.abs(cam).max() < 5_000
	lab = np.array([int(x["lab_ns"]) for x in rows(rec, "CamA")], np.int64)
	assert (np.diff(lab) > 16_000_000).all() and lab[0] < 20_808 * DAY_NS < lab[-1] # no step at midnight
	err, _ = audio_errors_ns(rec, board)
	assert np.percentile(np.abs(err), 99) < 15_000


def test_a_wrong_stated_rate_is_reported_and_one_too_wrong_is_not_matched(rec, tmp_path):
	# The file says 25 kHz; the recorder really sampled 0.8% faster: matched, reported, its lab times right
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	audio(rec, sync, rate=FS * 1.008, stated=FS)
	session(rec, board)
	out, text, s = run(rec)
	a = s["audio"]
	assert a["verdict"] == "meets" and a["recorder_to_board"]["drift_ppm"] == pytest.approx(8040, abs=10)
	assert "ppm off its stated rate" in a["notes"][0] and "it says 25000 Hz, it ran at 2520" in a["notes"][0]
	err, _ = audio_errors_ns(rec, board, rate=FS * 1.008)
	assert np.percentile(np.abs(err), 99) < 15_000
	# The file says 24 kHz; it sampled at 25 kHz, 4.2% off: beyond the 3% searched, so no match, and it says why
	other = tmp_path / "other"
	sync = start(other)
	clock(other, sync, board)
	audio(other, sync, rate=FS, stated=24_000)
	out, text, s = run(other)
	a = s["audio"]
	assert a["verdict"] == "no match" and out["status"] == "problem" and "file" not in a
	assert "Too few sync pulses" in a["recorder_to_board"]["problem"] and "--max-rate-error" in a["recorder_to_board"][
		"problem"]
	assert not (other / "audio_labtime.csv").exists()
	out, text, s = run(other, "--max-rate-error", "0.05")
	assert s["audio"]["verdict"] == "meets" and s["audio"]["recorder_to_board"]["drift_ppm"] == pytest.approx(
		41_707, abs=50) # 25000 / 24000
	assert "ppm off its stated rate" in s["audio"]["notes"][0]


def test_without_iobox_clock_json_nothing_gets_lab_time(rec):
	sync = start(rec)
	board = Board()
	cameras(rec)
	audio(rec, sync)
	session(rec, board)
	out, text, s = run(rec)
	assert out["clock"]["status"] == "missing" and "no iobox-clock.json" in out["clock"]["why"]
	assert {x["verdict"] for x in s.values()} == {"no lab time"} and out["status"] == "problem"
	assert s["audio"]["recorder_to_board"]["matched"] > 300 # the recorder -> board match is still reported
	assert not list(rec.glob("*_labtime.csv")) and "Lab clock: NONE" in text
	labtime = json.loads((rec / "session.json").read_text())["lab"]["sync"]["labTime"]
	assert labtime["status"] == "problem" and labtime["hostCheck"] is None # no clock file: nothing to cross-check
	assert labsync.Main([str(rec), "--no-session"]) == 1


def test_a_box_37_s_off_gives_no_lab_time_whichever_way_it_shows(rec, tmp_path):
	# 1. The usual way: the box's TAI offset unset, its writer refuses and leaves its note instead
	sync = start(rec)
	board = Board()
	stamps, _ = board.PiStamps(sync, SECONDS)
	fit = clockfile.FitRouteA(sync, stamps, 37, 2500)
	with pytest.raises(clockfile.ClockFileError) as e:
		clockfile.Write(str(rec), "rig-box", {"a": fit}, "a", 0, True, {"kind": "ptp"})
	clockfile.WriteRefused(str(rec), "rig-box", str(e.value), 0, True, board.lab0_ns - 37 * 10**9,
		"/var/lib/iobox/stamps/2026-12-20_12-00-00")
	cameras(rec)
	session(rec, board)
	out, text, s = run(rec)
	assert out["clock"]["status"] == "refused" and "TAI offset is 0 s" in out["clock"]["why"]
	assert s["CamA"]["verdict"] == "no lab time" and not (rec / "CamA_labtime.csv").exists()
	# 2. A box or grandmaster on UTC whose file says 37 s and valid: lab time 37 s early on the PC's clock + 37 s
	other = tmp_path / "utc-box"
	sync = start(other)
	utc_box = Board(lab0_ns=LAB0_NS - 37 * 1_000_000_000)
	clock(other, sync, utc_box)
	cameras(other)
	session(other, Board()) # the PC's clock is right
	out, text, s = run(other)
	assert out["clock"]["status"] == "refused by campy-labsync" and "-37.0 s off the PC's clock" in out["clock"]["why"]
	assert out["clock"]["host_check"]["status"] == "37 s off" and s["CamA"]["verdict"] == "no lab time"
	# 3. A PC clock 20 s off: too far to tell, so not judged, and the box's lab time stands
	third = tmp_path / "pc-off"
	sync = start(third)
	clock(third, sync, board)
	cameras(third)
	session(third, board, pc_off_s=20.0)
	out, text, s = run(third)
	assert out["clock"]["host_check"]["status"] == "not cross-checked" and s["CamA"]["verdict"] == "meets"


def test_frames_before_the_boxs_fit_have_no_lab_time_and_say_so(rec):
	# The box began stamping 60 s into the recording: what came before has no lab time, and the verdict says so
	sync = start(rec)
	board = Board()
	rises = board.SyncRises(sync, SECONDS)
	clock(rec, sync, board, drop=[np.flatnonzero(rises < 60e6)])
	cameras(rec)
	audio(rec, sync)
	session(rec, board)
	out, text, s = run(rec)
	for name in ("CamA", "audio"):
		assert s[name]["verdict"] == "not verified"
		(w,) = s[name]["not_verified"]
		assert w["why"].startswith("no lab time: outside the box's fit") and w["from_lab_ns"] is None
		assert w["to_board_us"] < 60e6 and s[name]["start_tai"].startswith("2026-12-20 17:00:5")
	assert s["CamA"]["frames_without_lab_time"] > 55 * 60
	cam = rows(rec, "CamA")
	assert {x["status"] for x in cam[:3000]} == {"none"} and {x["lab_ns"] for x in cam[:3000]} == {""}
	assert out["status"] == "not verified"


@pytest.mark.parametrize("unplug,ends", [((10, 30), (None, None)), ((40, 75), (None, int)), ((190, 220), (None, None)),
	((160, 200), (int, None))])
def test_a_recorders_hole_outside_the_boxs_fit_has_no_made_up_lab_time(rec, unplug, ends):
	# The box stamped from 60 to 180 s only, and the audio's own sync line was out for a while: an end of that hole
	# outside the box's fit has no lab time, which labclock.json says as null (it held int64's least, a date in 1677)
	sync = start(rec)
	board = Board()
	rises = board.SyncRises(sync, SECONDS)
	clock(rec, sync, board, drop=[np.flatnonzero((rises < 60e6) | (rises > 180e6))])
	audio(rec, sync, unplug=unplug)
	session(rec, board)
	run(rec)
	(a,) = json.loads((rec / "labclock.json").read_text())["streams"]
	(hole,) = [w for w in a["not_verified"] if "recorder's sync line" in w["why"]]
	for key, end in (("from_lab_ns", ends[0]), ("to_lab_ns", ends[1])):
		assert hole[key] is None if end is None else LAB0_NS < hole[key] < LAB0_NS + SECONDS * 10**9, (key, hole)
	assert hole["from_recorder_s"] < unplug[0] + 1 and hole["to_recorder_s"] > unplug[1] - 1
	assert a["verdict"] == "not verified"


HOUR = 3600 # long enough that a 30 s stretch is under 1% of the stream, so its 99th percentile can't show one


def edges(folder, sync, seconds=HOUR, ppm=40.0, rate=FS, lost=None, bounce=None, late=None, name="edges.npy"):
	"""
	A recorder's sync edges as rises and falls in seconds (a .npy), each at the first sample after it: a recorder ppm fast
	that loses `lost` = (at board s, samples) in a dropout, whose sync line drops out `bounce` = (pulse, from ms, to ms)
	inside one pulse, or that shows one pulse `late` = (pulse, us) late.
	"""
	up, down = (x / 1e6 for x in syncmatch.SyncEdges(sync, seconds * 1e6))
	pulses = np.stack([up, down], 1)
	if late:
		pulses[late[0]] += late[1] / 1e6
	if bounce:
		k, a, b = bounce[0], up[bounce[0]] + bounce[1] / 1e3, up[bounce[0]] + bounce[2] / 1e3
		pulses = np.concatenate([pulses[:k], [[up[k], a], [b, down[k]]], pulses[k + 1:]])
	t = np.ceil(recorder_board_s(pulses, ppm, 0.0) * rate)
	if lost:
		t -= lost[1] * (pulses[:, :1] > lost[0])
	np.save(folder / name, t / rate)
	return folder / name


def hour(rec, stamps=None, **recorder):
	"""An hour-long recording with the box's clock and one recorder given by hand: (the board, the sync line's plan)."""
	sync, board = start(rec), Board()
	if stamps is None:
		clock(rec, sync, board, seconds=HOUR)
	else:
		fit = clockfile.FitRouteA(sync, stamps(board, sync), 37, 2500)
		clockfile.Write(str(rec), "rig-box", {"a": fit}, "a", recording={"sync_seed": sync["seed"], "t0_board_us": T0,
			"folder": rec.name},
			**GOOD)
	session(rec, board)
	return board, sync


def worst_us(rec, name, board, rate=FS, ppm=40.0):
	"""How far a recorder's rows are from true lab time, us, at their worst (a recorder with no lost samples)."""
	r = rows(rec, name)
	at = np.array([float(x["recorder_s"]) for x in r])
	truth = board.Lab(np.rint(at / (1 + ppm * 1e-6) * 1e6).astype(np.int64))
	return np.abs(np.array([int(x["lab_ns"]) for x in r], np.int64) - truth).max() / 1e3


def test_a_dropout_in_an_hour_of_audio_fails_it_and_names_the_stretch(rec):
	# RECORDER lost 10 samples (0.4 ms) half an hour in: about 30 s of rows up to 0.2 ms off, under 1% of the stream, so
	# its 99th percentile (22 us) read "meets"
	board, sync = hour(rec)
	path = edges(rec, sync, lost=(1805.0, 10))
	out, text, s = run(rec, "--stream", "audio:mic={}".format(path))
	mic, worst = s["mic"], s["mic"]["worst_stretch"]
	assert mic["error_p99_us"]["total"] < 30 # the whole stream's, well within its 100 us
	assert mic["verdict"] == "fails" and out["status"] == "problem"
	assert worst["from_board_us"] <= 1805e6 <= worst["to_board_us"] and worst["to_board_us"] - worst["from_board_us"] <= 30e6
	assert 100 < worst["total"] < 400 and worst["recorder_to_board"] > worst["board_to_lab"]
	assert 1 <= worst["over"] <= 2 and worst["of"] == pytest.approx(120, abs=2)
	assert "FAILS" in text and "of about 30 s" in text and worst["from_tai"] in text and "lost samples" in text
	assert mic["notes"][-1] in text


@pytest.mark.parametrize("at_s", [1799.2, 1799.7, 1800.05, 1800.4, 1801.0])
def test_a_dropout_where_two_pieces_of_the_fit_meet_fails_the_stream(rec, at_s):
	# Within a second of a join, one pulse or none is left on the wrong side: each piece is a clean line, and only the two
	# lines no longer meet. Four of 210 simulated faults were missed there, up to 0.5 ms off, before Joins
	board, sync = hour(rec)
	_, _, s = run(rec, "--stream", "audio:mic={}".format(edges(rec, sync, lost=(at_s, 10))))
	worst = s["mic"]["worst_stretch"]
	assert s["mic"]["verdict"] == "fails" and 100 < worst["total"] < 450 and s["mic"]["error_p99_us"]["total"] < 30
	assert worst["from_board_us"] - 1e6 <= at_s * 1e6 <= worst["to_board_us"] + 1e6


@pytest.mark.parametrize("back_ms", [2, 3])
def test_a_bounced_sync_pulse_that_bends_its_stretch_fails_the_stream(rec, back_ms):
	# The sync line drops out 0.5 ms into one pulse and comes back: what is left of the pulse is wide enough to match, 2 to
	# 3 ms late, and pulls its 30 s piece of the fit up to 0.1 ms off
	board, sync = hour(rec)
	path = edges(rec, sync, rate=30_000, bounce=(3000, 0.5, back_ms))
	out, text, s = run(rec, "--stream", "openephys:probeA={}".format(path))
	probe = s["probeA"]
	assert probe["error_p99_us"]["total"] < 25 and probe["verdict"] == "fails"
	at = syncmatch.SyncEdges(sync, HOUR * 1e6)[0][3000]
	assert probe["worst_stretch"]["from_board_us"] <= at <= probe["worst_stretch"]["to_board_us"]
	assert probe["worst_stretch"]["over"] == 1


@pytest.mark.parametrize("seed,step_us,seconds,edge,jitter_seed", [(1025, 33.7, 132.04, 204, 666266),
	(1010, 33.0, 221.95, 353, 879180), (1017, -32.2, 131.73, 200, 706016)])
def test_a_step_two_edges_into_the_boxs_last_piece_fails_the_cameras(rec, seed, step_us, seconds, edge, jitter_seed):
	# Only two of the last piece's edges are before the step: too few for StepInside, and frames up to 41.7 us off read
	# "meets" (red team, redteam-4). The piece before it has plenty more
	sync, board = start(rec, seed=seed), Board()
	ns, up = board.PiStamps(sync, seconds, seed=jitter_seed)
	ns[edge:] += int(step_us * 1000)
	fit = clockfile.FitRouteA(sync, ns, 37, 2500)
	clockfile.Write(str(rec), "rig-box", {"a": fit}, "a", recording={"sync_seed": sync["seed"], "t0_board_us": T0,
		"folder": rec.name}, **GOOD)
	session(rec, board)
	cameras(rec, seconds)
	_, _, s = run(rec)
	last = fit["segments"][-1]["from_board_us"]
	assert ((up >= last) & (up < up[edge])).sum() == 2
	assert np.abs(camera_errors_ns(rec, board, sync)[0]).max() > 30_000 and s["CamA"]["verdict"] == "fails"


def test_a_box_clock_that_steps_and_comes_back_fails_what_it_moved(rec):
	# The Pi's clock 2 ms off for 12 s inside one piece of the box's fit: it bends that piece alone, so its neighbours
	# agree on either side of it, and the cameras' whole-stream figure stays within 20 us
	def stamps(board, sync):
		ns, up = board.PiStamps(sync, HOUR)
		return ns + 2_000_000 * ((up > 1808e6) & (up < 1820e6))
	board, sync = hour(rec, stamps)
	cameras(rec, HOUR)
	out, text, s = run(rec)
	cam = s["CamA"]
	assert cam["verdict"] in ("fails", "not verified") and out["status"] != "ok"
	assert cam["worst_stretch"]["over"] >= 1 and cam["worst_stretch"]["recorder_to_board"] == 0
	assert cam["worst_stretch"]["from_board_us"] <= 1820e6 and cam["worst_stretch"]["to_board_us"] >= 1808e6


def boxed(rec, stamps, seconds=1200, jitter_ns=800, seed=1):
	"""A recording whose box clock is stamps(ns, up) of the Pi's honest stamps, for the edges at up (board us)."""
	sync, board = start(rec), Board()
	ns, up = board.PiStamps(sync, seconds, jitter_ns=jitter_ns, seed=seed)
	fit = clockfile.FitRouteA(sync, stamps(ns, up), 37, 2500)
	clockfile.Write(str(rec), "rig-box", {"a": fit}, "a", recording={"sync_seed": sync["seed"], "t0_board_us": T0,
		"folder": rec.name}, **GOOD)
	session(rec, board)
	return board, sync


@pytest.mark.parametrize("step_us", [200, 2000, 20_000])
def test_a_box_clock_that_steps_in_its_first_seconds_never_reads_meets(rec, step_us):
	# The three edges before the step were rejected as outliers, and what was left lay on a clean line: the whole recording
	# was off by the step and read "meets" (a red team of this grading, as the next three)
	board, sync = boxed(rec, lambda ns, up: ns + step_us * 1000 * (up > 3e6))
	cameras(rec, 1200)
	_, _, s = run(rec, "--stream", "audio:mic={}".format(edges(rec, sync, seconds=1200)))
	assert np.abs(camera_errors_ns(rec, board, sync)[0]).min() > 0.9e3 * step_us # every frame is
	assert s["CamA"]["verdict"] != "meets" and s["mic"]["verdict"] != "meets"


@pytest.mark.parametrize("scatter_ns,step_us,at_s", [(5000, 32, 606), (5000, 36, 606), (5000, 28, 603), (3000, 25, 603)])
def test_a_box_clock_that_steps_by_little_more_than_the_cameras_target_never_reads_meets(rec, scatter_ns, step_us, at_s):
	# Too small a step for the fit to call one (Steps), and each piece clean enough: half the recording was over 20 us off
	board, sync = boxed(rec, lambda ns, up: ns + step_us * 1000 * (up > at_s * 1e6), jitter_ns=scatter_ns, seed=2)
	cameras(rec, 1200)
	_, _, s = run(rec)
	assert np.abs(camera_errors_ns(rec, board, sync)[0]).max() > 20_000 and s["CamA"]["verdict"] != "meets"
	assert s["CamA"]["worst_stretch"]["from_board_us"] <= at_s * 1e6 + 30e6 and s["CamA"]["worst_stretch"]["over"] >= 1


@pytest.mark.parametrize("at_s,step_us", [(24.5, 30), (24.5, -37), (20, 30), (1176, 30), (1179, -37)])
def test_a_small_step_in_the_first_or_last_piece_of_the_boxs_fit_never_reads_meets(rec, at_s, step_us):
	# No piece beyond an end one to compare it with, and its own line bends to the step, so it lay within 20 us of every edge:
	# the frames on one side of the step were 30 us or more off, all of the recording's but the first or last seconds', and
	# read "meets" (found by the property tests of this grading)
	board, sync = boxed(rec, lambda ns, up: ns + step_us * 1000 * (up > at_s * 1e6))
	cameras(rec, 1200)
	_, _, s = run(rec)
	worst = s["CamA"]["worst_stretch"]
	assert np.abs(camera_errors_ns(rec, board, sync)[0]).max() > 24_000 and s["CamA"]["verdict"] == "fails"
	assert worst["from_board_us"] <= at_s * 1e6 <= worst["to_board_us"] and worst["over"] == 1
	assert worst["total"] == pytest.approx(abs(step_us), abs=3)


@pytest.mark.parametrize("where,samples", [("end, in a full piece", 10), ("end, in a new piece", 10),
	("end, in a new piece", 1000), ("start", 10)])
def test_samples_lost_two_pulses_from_either_end_of_a_stream_never_read_meets(rec, where, samples):
	# Two pulses are outvoted by the three beside them, and at an end there is no next piece to disagree with. In a new
	# piece of their own they are in no line at all, and a loss of 40 ms passed
	board, sync = hour(rec)
	seconds, up = HOUR, syncmatch.SyncEdges(sync, (HOUR + 60) * 1e6)[0] / 1e6
	if where == "end, in a new piece":
		first = np.flatnonzero(up >= HOUR - 30)[0]
		seconds = (up[first + 1] + up[first + 2]) / 2
	up = up[up < seconds]
	at_s = (up[1] + up[2]) / 2 if where == "start" else (up[-3] + up[-2]) / 2
	_, _, s = run(rec, "--stream", "audio:mic={}".format(edges(rec, sync, seconds=seconds, lost=(at_s, samples))))
	assert s["mic"]["recorder_to_board"]["matched"] == len(up) and s["mic"]["verdict"] == "fails"


def test_the_stretch_named_is_the_one_with_the_boxs_fault_in_it(rec):
	# A recorder started 28 s late: its stretches aren't the box's pieces, two of them touch the bad one, and its own noise
	# picked between them
	board, sync = boxed(rec, lambda ns, up: ns + 2_000_000 * ((up > 1808e6) & (up < 1820e6)), seconds=2400)
	pulses = np.stack(syncmatch.SyncEdges(sync, 2400e6), 1) / 1e6
	np.save(rec / "probe.npy", np.ceil(recorder_board_s(pulses[pulses[:, 0] > 28], 25.0, 28.0) * 30_000) / 30_000)
	_, _, s = run(rec, "--stream", "openephys:probeA={}".format(rec / "probe.npy"))
	worst = s["probeA"]["worst_stretch"]
	assert s["probeA"]["verdict"] == "fails" and worst["board_to_lab"] > worst["recorder_to_board"]
	assert worst["from_board_us"] <= 1808e6 and worst["to_board_us"] >= 1820e6


@pytest.mark.parametrize("join_s,pulses,which,late_us", [(120, 6, 4, 600), (210, 4, 2, 600), (240, 4, 2, -600),
	(270, 5, 3, 600), (300, 4, 3, 300)])
def test_one_late_pulse_in_a_streams_short_last_piece_never_reads_meets(rec, join_s, pulses, which, late_us):
	# The recorder stopped a few seconds into a new 30 s piece of its fit: one late pulse of 4 to 6 tilts the line, and the
	# median of the three at the end hardly shows it. The last rows were up to 0.28 ms off and read "meets" (found by the
	# property tests of this grading)
	sync, board = start(rec), Board()
	up = syncmatch.SyncEdges(sync, 400e6)[0] / 1e6
	first = np.searchsorted(up, join_s)
	seconds = (up[first + pulses - 1] + up[first + pulses]) / 2
	clock(rec, sync, board, seconds=seconds)
	session(rec, board)
	_, _, s = run(rec, "--stream", "audio:mic={}".format(edges(rec, sync, seconds=seconds, late=(first + which, late_us))))
	assert worst_us(rec, "mic", board) > 160 and s["mic"]["verdict"] == "fails"
	assert s["mic"]["worst_stretch"]["from_board_us"] >= join_s * 1e6 - 1e6 and s["mic"]["worst_stretch"]["over"] == 1
	# With no pulse late, a last piece as short is as good as any other
	_, _, s = run(rec, "--stream", "audio:mic={}".format(edges(rec, sync, seconds=seconds)))
	assert s["mic"]["verdict"] == "meets"


@pytest.mark.parametrize("join_s,pulses", [(120, 1), (150, 2), (210, 1), (240, 2)])
def test_a_late_pulse_after_the_last_line_was_fitted_moves_nothing(rec, join_s, pulses):
	# One or two pulses into a new 30 s piece are too few for a line, so the one before goes on through them: a late one is
	# in no fit, and every row is right
	sync, board = start(rec), Board()
	up = syncmatch.SyncEdges(sync, 400e6)[0] / 1e6
	last = np.searchsorted(up, join_s) + pulses - 1
	seconds = (up[last] + up[last + 1]) / 2
	clock(rec, sync, board, seconds=seconds)
	session(rec, board)
	_, _, s = run(rec, "--stream", "openephys:probeA={}".format(edges(rec, sync, seconds=seconds, rate=30_000,
		late=(last, 1000))))
	assert worst_us(rec, "probeA", board, rate=30_000) < 34 and s["probeA"]["verdict"] == "meets"


def test_one_pulse_moves_a_line_by_what_leaving_it_out_changes():
	x = np.array([0.0, 0.6, 1.1, 2.0, 2.7, 3.1]) * 1e6
	y = np.array([3.0, -2.0, 5.0, 1.0, 613.0, -4.0])
	line = np.polyval(np.polyfit(x, y, 1), x)
	want = max(np.abs(np.polyval(np.polyfit(np.delete(x, i), np.delete(y, i), 1), x) - line).max() for i in range(len(x)))
	assert labsync.OnePulseMoves(x, y - line, x[[0, -1]]) == pytest.approx(want, rel=1e-6) and want > 200
	assert labsync.OnePulseMoves(x[:2], [0.0, 0.0], x[:2]) == labsync.OnePulseMoves([], [], []) == 0.0


def test_one_pulse_late_on_its_own_fails_nothing(rec):
	# One edge of 6,000 moves its piece's line by about a fiftieth of how late it is, so no row is off by more than the
	# target: a stamp 45 us late (the box keeps those under 50) and a pulse 150 us late, against targets of 20 and 100
	def stamps(board, sync):
		return board.PiStamps(sync, HOUR, outliers={3000: 45_000})[0]
	board, sync = hour(rec, stamps)
	cameras(rec, HOUR)
	out, text, s = run(rec, "--stream", "audio:mic={}".format(edges(rec, sync, late=(4000, 150))))
	assert s["CamA"]["verdict"] == "meets" and s["mic"]["verdict"] == "meets" and out["status"] == "ok"
	assert s["CamA"]["worst_stretch"]["over"] == s["mic"]["worst_stretch"]["over"] == 0
	assert "of about 30 s" not in text
	assert np.abs(camera_errors_ns(rec, board, sync)[0]).max() < 20_000 # and so it is, against true lab time


@pytest.mark.parametrize("seed", range(3))
def test_an_honest_hour_meets_every_target_in_every_stretch(rec, seed):
	# Sampling, the stamps' scatter and a wandering crystal, at the rates each kind is recorded at: no stretch fails
	sync, board = start(rec, seed=1000 + seed), Board(wander_ns=3000 + 4000 * seed, wander_s=300 + 300 * seed)
	stamps, _ = board.PiStamps(sync, HOUR, jitter_ns=3000, seed=seed)
	fit = clockfile.FitRouteA(sync, stamps, 37, 2500)
	clockfile.Write(str(rec), "rig-box", {"a": fit}, "a", recording={"sync_seed": sync["seed"], "t0_board_us": T0,
			"folder": rec.name}, **GOOD)
	session(rec, board)
	given = [("audio", FS), ("openephys", 30_000), ("ni", 32_000), ("onebox", 30_300), ("imec", 30_000)]
	args = [x for kind, rate in given for x in ("--stream", "{0}:{0}={1}".format(kind, edges(rec, sync, rate=rate,
		ppm=-20.0 + 15 * seed, name=kind + ".npy")))]
	out, text, s = run(rec, *args)
	for kind, rate in given:
		assert s[kind]["verdict"] == "meets", (kind, s[kind]["worst_stretch"])
		assert s[kind]["worst_stretch"]["total"] < 0.6 * s[kind]["target_us"]
		assert worst_us(rec, kind, board, rate, -20.0 + 15 * seed) < s[kind]["target_us"]


def test_a_clock_file_from_another_recording_is_refused(rec):
	sync = start(rec)
	board = Board()
	clock(rec, sync, board, seed=sync["seed"] + 1)
	cameras(rec)
	session(rec, board)
	out, _, s = run(rec)
	assert "for another recording" in out["clock"]["why"] and s["CamA"]["verdict"] == "no lab time"


@pytest.mark.parametrize("route,kind,verified", [("a", "ptp", True), ("a", "ntp", False), ("a", "none", False),
	("b", "ptp", True), ("b", "ntp", True), ("b", "none", False)])
def test_a_box_whose_clock_was_not_on_lab_time_verifies_nothing(rec, route, kind, verified):
	# Route a's lab times are the Pi's own clock: on NTP, or on nothing, it can be ms off, and its file says so. Every camera
	# read "meets", 8 ms off (red team, redteam-3). On route b the Pi only names the second, which NTP does well enough
	sync, board = start(rec), Board()
	if route == "a":
		fit = clockfile.FitRouteA(sync, board.PiStamps(sync, SECONDS)[0] + (0 if verified else 8_000_000), 37, 2500)
	else:
		fit = clockfile.FitRouteB(*board.Pps(SECONDS, t0_board_us=T0), t0_board_us=T0)
	clockfile.Write(str(rec), "rig-box", {route: fit}, route, 37, True, {"kind": kind}, recording={"sync_seed": sync["seed"],
		"t0_board_us": T0, "folder": rec.name})
	session(rec, board)
	cameras(rec)
	out, text, s = run(rec)
	assert s["CamA"]["verdict"] == ("meets" if verified else "not verified")
	assert {r["status"] for r in rows(rec, "CamA")} == {"fit" if verified else "gap"} # with its lab time all the same
	assert ("wasn't on lab time: its time source was" in text) is not verified


def test_a_holdover_the_fit_runs_through_is_not_verified(rec):
	# The file lists when the Pi's clock wasn't locked, and its fit wasn't cut there: the window stood in labclock.json
	# beside "meets" (red team, redteam-3)
	sync, board = start(rec), Board()
	lo, hi = (int(t) for t in board.Lab([60_000_000, 100_000_000]))
	window = {"from_tai_ns": lo, "to_tai_ns": hi, "state": "holdover", "source": "ptp4l"}
	fit = clockfile.FitRouteA(sync, board.PiStamps(sync, SECONDS)[0], 37, 2500)
	clockfile.Write(str(rec), "rig-box", {"a": fit}, "a", recording={"sync_seed": sync["seed"], "t0_board_us": T0,
		"folder": rec.name}, holdover=[window], **GOOD)
	session(rec, board)
	cameras(rec)
	_, text, s = run(rec)
	assert s["CamA"]["verdict"] == "not verified" and len(s["CamA"]["not_verified"]) == 1
	assert "in holdover from {} to {} TAI ns, though the fit runs through it".format(lo, hi) in text
	assert all((r["status"] == "gap") == (lo <= int(r["lab_ns"]) <= hi) for r in rows(rec, "CamA"))


def test_a_clock_file_ten_minutes_later_with_the_same_seed_is_refused(rec):
	# A rig whose config fixes the sync seed, or whose day has one: every recording's sync line is the same train, and only
	# the board's counter tells them apart. Taken as this one's, every lab time was 600 s off and read "meets"
	sync = start(rec)
	cameras(rec)
	session(rec, Board())
	clock(rec, sync, Board(lab0_ns=LAB0_NS + 600 * 10**9), t0=T0 + 600_000_000)
	out, text, s = run(rec)
	assert "for another recording" in out["clock"]["why"] and str(T0 + 600_000_000) in out["clock"]["why"]
	assert s["CamA"]["verdict"] == "no lab time" and out["status"] == "problem" and "file" not in s["CamA"]
	clock(rec, sync, Board()) # its own
	out, _, s = run(rec)
	assert s["CamA"]["verdict"] == "meets"


@pytest.mark.parametrize("key,said", [("t0_board_us", "time 0 on the board's counter"), ("sync_seed", "no sync_seed")])
def test_a_clock_file_that_does_not_name_its_recording_is_refused(rec, key, said):
	# The writer refuses it (test_iobox_clockfile); one from another program, or from before it did, is refused here
	sync = start(rec)
	clock(rec, sync, Board())
	cameras(rec)
	session(rec, Board())
	data = json.loads((rec / clockfile.FILE).read_text())
	data["recording"][key] = None
	(rec / clockfile.FILE).write_text(json.dumps(data))
	out, _, s = run(rec)
	assert "doesn't say which recording" in out["clock"]["why"] and said in out["clock"]["why"]
	assert s["CamA"]["verdict"] == "no lab time"


def test_a_route_b_file_with_no_seed_is_for_a_recording_with_no_sync_line_not_this_one(rec):
	# Only route b can fit a recording with no sync line, so its file may have no seed; but every recording read here has a
	# sync line. It was taken on its time 0 alone
	sync = start(rec)
	board = Board()
	pps, heard = board.Pps(SECONDS, t0_board_us=T0)
	fit = clockfile.FitRouteB(pps, heard, t0_board_us=T0)
	cameras(rec)
	session(rec, board)
	for seed, verdict in ((None, "no lab time"), (sync["seed"], "meets")):
		clockfile.Write(str(rec), "rig-box", {"b": fit}, "b", recording={"sync_seed": seed, "t0_board_us": T0,
			"folder": rec.name}, **GOOD)
		out, _, s = run(rec)
		assert s["CamA"]["verdict"] == verdict, out["clock"]
		assert ("no sync_seed" in out["clock"].get("why", "")) == (seed is None)


def test_a_sync_json_without_the_boards_counter_cannot_vouch_for_a_clock_file(rec):
	# A trigger that isn't the box's board (trigger.ino) says nothing of the board's counter
	sync = start(rec)
	clock(rec, sync, Board())
	cameras(rec)
	session(rec, Board())
	(rec / "sync.json").write_text(json.dumps({k: v for k, v in sync.items() if k != "t0_board_us"}))
	out, _, s = run(rec)
	assert "sync.json doesn't say" in out["clock"]["why"] and s["CamA"]["verdict"] == "no lab time"


def camera_off_ms(folder, name, true):
	"""How far each frame's trigger, as its _labtime.csv has it, is from the true one ({frame: trigger}), in ms."""
	r = rows(folder, name)
	return {round((int(float(x["trigger"])) - true[int(x["frame"])]) * 1e3 / 60, 1) for x in r}, {x["status"] for x in r}


def test_a_camera_whose_start_align_is_unsure_of_is_not_verified(rec):
	# CamB wasn't grabbing when campy started the trigger, and its frames take 9 ms longer to arrive than CamA's:
	# campy-align puts it one trigger late, and says it could be off by one (alignment.json's start_unsure)
	sync = start(rec, ready=("CamA",))
	board = Board()
	clock(rec, sync, board)
	last = SECONDS * 60 - 1
	triggered_camera(rec, "CamA", 1, last, lag_ms=6)
	true = triggered_camera(rec, "CamB", 31, last, lag_ms=15, seed=5)
	align.Run(str(rec), log=lambda *_: None)
	assert json.loads((rec / "alignment.json").read_text())["cameras"]["CamB"]["start_unsure"] is True
	session(rec, board)
	out, text, s = run(rec)
	off, status = camera_off_ms(rec, "CamB", true)
	assert off == {16.7} and status == {"unsure"} # one frame off, and no row says "fit"
	b = s["CamB"]
	assert b["verdict"] == "not verified" and out["status"] == "not verified"
	(w,) = b["not_verified"]
	assert "off by one trigger" in w["why"] and "16.7 ms" in w["why"] and "not verified: campy-align placed" in text
	assert (w["from_lab_ns"], w["to_lab_ns"]) == (b["start_lab_ns"], b["end_lab_ns"]) # every frame of it
	assert b["recorder_to_board"]["start_doubt"] == w["why"] and b["error_p99_us"]["total"] is None
	# CamA was grabbing before the trigger: sure, and graded as before
	assert s["CamA"]["verdict"] == "meets" and s["CamA"]["recorder_to_board"]["start_doubt"] is None
	assert labsync.Main([str(rec), "--no-session"]) == 1


def test_a_late_camera_placed_without_doubt_meets_its_target(rec):
	# The same late camera, its frames as quick to arrive as CamA's: campy-align is sure of it, and it is right
	sync = start(rec, ready=("CamA",))
	board = Board()
	clock(rec, sync, board)
	last = SECONDS * 60 - 1
	triggered_camera(rec, "CamA", 1, last)
	true = triggered_camera(rec, "CamB", 31, last, seed=5)
	align.Run(str(rec), log=lambda *_: None)
	session(rec, board)
	out, _, s = run(rec)
	assert camera_off_ms(rec, "CamB", true) == ({0.0}, {"fit"})
	assert s["CamB"]["verdict"] == "meets" and s["CamB"]["not_verified"] == [] and out["status"] == "ok"


@pytest.mark.parametrize("case,said", [("no camera ready", "against no camera known to have been grabbing"),
	("no arrival times", "no arrival times for it and assumed"), ("no alignment.json", "alignment.json can't be read"),
	("alignment.json without it", "doesn't say how sure"), ("another run's", "isn't the one alignment.json describes")])
def test_a_camera_whose_start_nothing_vouches_for_is_not_verified(rec, case, said):
	# The camera missed the trigger's first 5 pulses, and nothing says so: its lab times are 5 frames off
	sync = start(rec, ready=("CamA",) if case in ("no alignment.json", "alignment.json without it", "another run's")
		else ())
	board = Board()
	clock(rec, sync, board)
	true = triggered_camera(rec, "CamA", 6, SECONDS * 60 - 1, host=case != "no arrival times")
	align.Run(str(rec), log=lambda *_: None)
	path = rec / "alignment.json"
	if case == "no alignment.json":
		path.unlink()
	elif case == "alignment.json without it":
		path.write_text(json.dumps(dict(json.loads(path.read_text()), cameras={})))
	elif case == "another run's": # aligned.csv left from before, a frame shorter
		csv_path = rec / "CamA" / "aligned.csv"
		csv_path.write_text("".join(csv_path.read_text().splitlines(keepends=True)[:-1]))
	session(rec, board)
	out, text, s = run(rec)
	assert camera_off_ms(rec, "CamA", true) == ({-83.3}, {"unsure"})
	(w,) = s["CamA"]["not_verified"]
	assert s["CamA"]["verdict"] == "not verified" and said in w["why"] and said in text


@pytest.mark.parametrize("change", [dict(start_unsure=None), dict(start_unsure=0), dict(ready_before_trigger=5),
	dict(ready_before_trigger="CamA, CamC"), dict(first_trigger="NaN", last_trigger="NaN"), dict(first_trigger=10**400),
	dict(ready_before_trigger=[None], starts_from=None), dict(frames="\ud800"), "[" * 200_000], ids=lambda c: "nested too deep" if isinstance(c, str)
	else ", ".join(c) + " " + ascii(list(c.values())[0])[:8])
def test_an_alignment_json_with_an_odd_value_vouches_for_nothing_and_ends_no_run(rec, change):
	# campy-align writes none of these, but an edited file or another program's might hold them. A null start_unsure read as
	# "sure", a NaN trigger as any aligned.csv's, and a ready_before_trigger that is no list ended the run in a traceback
	sync = start(rec, ready=("CamA",))
	board = Board()
	clock(rec, sync, board)
	last = SECONDS * 60 - 1
	triggered_camera(rec, "CamA", 1, last)
	triggered_camera(rec, "CamB", 31, last, seed=5)
	align.Run(str(rec), log=lambda *_: None)
	session(rec, board)
	data = json.loads((rec / "alignment.json").read_text())
	for key, value in ({} if isinstance(change, str) else change).items():
		(data if key in data else data["cameras"]["CamB"])[key] = value
	(rec / "alignment.json").write_text(change if isinstance(change, str) else json.dumps(data))
	out, text, s = run(rec)
	text.encode() # printed: half of a character pair, quoted from the file, ended the run there
	assert s["CamB"]["verdict"] == "not verified" and s["CamB"]["not_verified"] and out["status"] == "not verified"
	assert {r["status"] for r in rows(rec, "CamB")} == {"unsure"}
	if "ready_before_trigger" not in change and not isinstance(change, str): # what CamB's entry holds says nothing of CamA
		assert s["CamA"]["verdict"] == "meets"


@pytest.mark.parametrize("change,aligned", [(dict(trigger_check="refused", trigger_check_why="\ud800"), True),
	(dict(trigger_check="unconfirmed", trigger_check_why="\ud800"), True), (dict(aligned=False, warnings=["\ud800"]), False),
	(dict(aligned=False, warnings=5), False), ("a camera with no folder", True)], ids=lambda c: "" if isinstance(c, bool) else
	ascii(c)[:60])
def test_nothing_a_cameras_entry_says_of_it_ends_the_run(rec, change, aligned):
	# What campy-labsync quotes from alignment.json is printed, and half of a character pair can't be
	sync = start(rec)
	clock(rec, sync, Board())
	cameras(rec)
	session(rec, Board())
	data = json.loads((rec / "alignment.json").read_text())
	if isinstance(change, str):
		data["cameras"]["\ud800"] = dict(trigger_check="passed")
	else:
		data["cameras"]["CamA"].update(change)
	(rec / "alignment.json").write_text(json.dumps(data))
	if not aligned:
		(rec / "CamA" / "aligned.csv").unlink()
	out, text, s = run(rec)
	assert text.encode() and out["status"] != "ok" and len(s) == (2 if isinstance(change, str) else 1)
	assert (s["CamA"]["verdict"] == "meets") == isinstance(change, str)


def test_a_box_fit_too_loose_for_the_cameras_fails_them(rec):
	# Stamps scattered by 15 us sd: the box's residuals p99 ~ 39 us, over the cameras' 20 us, under the audio's 100 us
	sync = start(rec)
	board = Board()
	clock(rec, sync, board, jitter_ns=15_000)
	cameras(rec)
	audio(rec, sync)
	session(rec, board)
	out, text, s = run(rec)
	assert s["CamA"]["verdict"] == "fails" and s["CamA"]["error_p99_us"]["total"] > 20
	assert s["audio"]["verdict"] == "meets" and out["status"] == "problem" and "FAILS" in text


def test_an_open_ephys_stream_given_by_hand_is_put_on_lab_time(rec):
	# A Record Node whose TTL line 1 has the sync line (test_openephys's builder), its clock 37 ppm fast
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	session(rec, board)
	node, (r, f) = record_node(rec.parent, str(rec / "sync.json"), seconds=SECONDS - 10)
	out, text, s = run(rec, "--stream", "openephys:probeA={}".format(node))
	p = s["probeA"]
	assert p["verdict"] == "meets" and p["target_us"] == 50 and p["stream"].startswith("Acquisition_Board")
	assert p["recorder_to_board"]["missing"] == 0 and p["recorder_to_board"]["drift_ppm"] == pytest.approx(37, abs=1)
	pr = rows(rec, "probeA")
	# Each row is a sample (the first of a pulse): its true board time, from the builder's clock (record_node's
	# defaults: board time 0 at 4 s, 37 ppm fast, sample numbers from 1,234,567 at 30 kHz)
	sample = np.array([int(x["sample"]) for x in pr], np.int64)
	board_us = ((sample - 1_234_567) / 30000.0 - 4.0) / (1 + 37e-6) * 1e6
	truth = board.Lab(np.rint(board_us).astype(np.int64))
	lab = np.array([int(x["lab_ns"]) for x in pr], np.int64)
	assert np.percentile(np.abs(lab - truth), 99) < 5_000 # 30 kHz samples (33 us), fitted through ~400 pulses


def test_both_tools_take_off_the_one_shared_rounding_and_neither_moves_what_was_recorded(rec, monkeypatch):
	# The sync edges' rounding is one value (syncmatch.EDGE_ROUNDING_SAMPLES): another one put there
	# moves campy-syncmatch's fit and campy-labsync's lab times by the same time, and no pulse's own sample
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	path = audio(rec, sync)
	session(rec, board)

	def both():
		_, _, s = run(rec, "--no-session")
		summary, pulses = syncmatch.Run([str(path), "--sync", str(rec / "sync.json"), "--out", str(rec.parent / "alone")])
		r = rows(rec, "audio")
		return (s["audio"], summary, [x["sample"] for x in r], [p["recorder_s"] for p in pulses],
			np.array([int(x["lab_ns"]) for x in r], np.int64))
	stream, summary, sample, recorded, lab = both()
	assert stream["edge_rounding_us"] == summary["edge_rounding_us"] == pytest.approx(0.5e6 / FS, abs=1e-3)
	assert stream["edge_rounding_from"] == summary["edge_rounding_from"]
	# The data's own delay is neither tool's to know: null, not 0, and said in words
	assert stream["data_delay_us"] is None and summary["data_delay_us"] is None
	assert stream["data_delay"] == summary["data_delay"] and "not measured" in stream["data_delay"]
	assert '"data_delay_us": null' in (rec / "labclock.json").read_text()
	monkeypatch.setattr(syncmatch, "EDGE_ROUNDING_SAMPLES", 2.5)
	stream_, summary_, sample_, recorded_, lab_ = both()
	assert stream_["edge_rounding_us"] == summary_["edge_rounding_us"] == pytest.approx(2.5e6 / FS, abs=1e-3)
	assert sample_ == sample and recorded_ == recorded # as the recorder saw them
	more_us = 2e6 / FS
	assert (summary["recorder_s_at_board_0"] - summary_["recorder_s_at_board_0"]) * 1e6 == pytest.approx(more_us, abs=0.1)
	assert np.abs((lab_ - lab) / 1e3 - more_us).max() < 1.5 # a sample is later on lab time by as much; board us are whole


@pytest.mark.parametrize("change,said", [(dict(frame0_ns=None), "frame0_ns as a whole number, not None"),
	(dict(fps_num=59.94), "fps_num as a whole number, not 59.94"), (dict(period_rule="other"), "period_rule")])
def test_a_frame_rule_that_cannot_be_read_is_reported_for_the_cameras_and_the_audio(rec, change, said):
	# sync.json with the exact rule as campy writes it (FrameRule.Record), then one key as a hand edit or another tool
	# could leave it. Each stream says why it isn't on lab time, and labclock.json is written: the .wav's match read the
	# rule for itself, and its ValueError ended campy-labsync in a traceback, with nothing written
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	cameras(rec)
	audio(rec, sync)
	session(rec, board)
	exact = syncmatch.FrameRule(syncmatch.EXACT, fps_num=60, frame0_ns=500).Record()
	(rec / "sync.json").write_text(json.dumps(dict(sync, **dict(exact, **change))))
	out, text, s = run(rec)
	assert set(s) == {"CamA", "audio"} and out["status"] != "ok"
	for stream in s.values():
		assert said in stream["recorder_to_board"]["problem"] and stream["recorder_to_board"]["problem"].startswith(
			"sync.json: "), stream
		assert stream["verdict"] not in ("meets", "ok") and "file" not in stream
	assert json.loads((rec / "labclock.json").read_text())["streams"] == out["streams"]


@pytest.mark.parametrize("name,part", [("sample_numbers.npy", 0.5), ("sample_numbers.npy", 0.9), ("states.npy", 0.02),
	("states.npy", 0), ("edges.npy", None)])
def test_a_stream_whose_files_are_cut_short_is_no_match_and_the_others_are_still_graded(rec, name, part):
	# A copy off the acquisition PC that stopped partway (part: how much of the file came over; None: none of it). Numpy's
	# error ended campy-labsync with a traceback, before labclock.json was written
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	cameras(rec)
	audio(rec, sync)
	session(rec, board)
	node, _ = record_node(rec.parent, str(rec / "sync.json"), seconds=SECONDS - 10)
	# (the TTL events' own: continuous/ has a sample_numbers.npy too, which campy-labsync doesn't read)
	(path,) = [rec.parent / name] if part is None else node.rglob("TTL/" + name)
	if part is not None:
		data = path.read_bytes()
		path.write_bytes(data[:int(len(data) * part)])
	out, text, s = run(rec, "--stream", "openephys:probeA={}".format(path if part is None else node))
	assert {n: x["verdict"] for n, x in s.items()} == {"CamA": "meets", "audio": "meets", "probeA": "no match"}
	problem = s["probeA"]["recorder_to_board"]["problem"]
	assert "can't be read" in problem and problem in text
	written = json.loads((rec / "labclock.json").read_text())
	assert written["status"] == "problem" and written["streams"] == out["streams"]
	assert sorted(p.name for p in rec.glob("*_labtime.csv")) == ["CamA_labtime.csv", "audio_labtime.csv"]


@pytest.mark.parametrize("last,verdict,said", [("7000,", "no match", "CamA/aligned.csv can't be read"),
	("", "not verified", "isn't the one alignment.json describes")])
def test_an_aligned_csv_cut_short_never_meets_and_the_others_are_still_graded(rec, last, verdict, said):
	# campy-align writes it in place, so a full disk can cut it: mid-row, which ended campy-labsync with a traceback, or
	# at a row's end, which read as a whole camera of half as many frames, and met its target
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	cameras(rec)
	audio(rec, sync)
	session(rec, board)
	path = rec / "CamA" / "aligned.csv"
	path.write_text("".join(path.read_text().splitlines(keepends=True)[:7000]) + last)
	out, text, s = run(rec)
	assert {n: x["verdict"] for n, x in s.items()} == {"CamA": verdict, "audio": "meets"}
	assert said in text.replace(os.sep, "/") and (rec / "labclock.json").is_file()


def test_streams_given_badly_are_refused():
	for text, said in [("probe", "KIND:NAME=PATH"), ("video:p=x", "kind 'video'"), ("openephys:a b=x", "a name of")]:
		with pytest.raises(labsync.LabSyncError, match=said):
			labsync.ParseStream(text)
	assert labsync.ParseStream("openephys:probeA=Record Node 101") == ("openephys", "probeA", "Record Node 101")
	assert labsync.ParseStream("box=events.csv") == ("other", "box", "events.csv")


@pytest.mark.parametrize("name", ["audio", "Audio", "cama", "probe"])
def test_streams_whose_files_would_be_one_are_refused_before_anything_is_written(rec, name):
	# <name>_labtime.csv is one file for "audio" and "Audio" on Windows and macOS: the second stream wrote over the
	# first, and labclock.json still named it as the first's clock map
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	cameras(rec)
	audio(rec, sync)
	node, _ = record_node(rec.parent, str(rec / "sync.json"), seconds=60)
	more = ["--stream", "openephys:{}={}".format(name, node)]
	if name == "probe": # two given by hand
		more += ["--stream", "openephys:PROBE={}".format(node)]
	with pytest.raises(labsync.LabSyncError, match="two streams named alike: ") as e:
		run(rec, *more)
	assert name in str(e.value)
	assert not list(rec.glob("*_labtime.csv")) and not (rec / "labclock.json").exists()


ACCENTS = [unicodedata.normalize(form, "Rat\u00f3n") for form in ("NFD", "NFC")] # one name, encoded in two ways


def test_two_names_whose_accents_are_encoded_differently_are_refused_before_anything_is_written(rec):
	# A camera's folder named with a letter and its accent apart, and --stream as typed: one file on a Mac. The run stopped halfway
	# with "a full disk, or a file open elsewhere?", the camera's file holding the recorder's rows
	folder, typed = ACCENTS
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	cameras(rec)
	(rec / "CamA").rename(rec / folder)
	node, _ = record_node(rec.parent, str(rec / "sync.json"), seconds=60)
	with pytest.raises(labsync.LabSyncError, match="two streams named alike: .*how an accent is encoded"):
		run(rec, "--stream", "openephys:{}={}".format(typed, node))
	assert not list(rec.glob("*_labtime.csv")) and not (rec / "labclock.json").exists()


@pytest.mark.parametrize("left,name", [ACCENTS, ACCENTS[::-1], ("CamA", "cama")], ids=["NFD", "NFC", "case"])
def test_a_file_left_under_a_name_like_a_streams_is_that_streams_only_where_the_disk_keeps_one(tmp_path, left, name):
	# Called another stream's on a Mac, the file stayed beside a labclock.json that says the stream has none. On Linux the
	# two are two files: the one left is not this stream's to remove, and the run names it
	left, name = left + labsync.SUFFIX, name + labsync.SUFFIX
	(tmp_path / left).write_text("an earlier run's")
	one = (tmp_path / name).exists()
	there = os.listdir(tmp_path)
	stream = dict(name=name[:-len(labsync.SUFFIX)])
	assert labsync.Earlier(str(tmp_path), [stream]) == ((there, []) if one else ([], there))
	assert labsync.Earlier(str(tmp_path), [dict(stream, file=name)]) == ([], [] if one else there)


def test_a_recording_without_sync_json_is_refused(tmp_path):
	with pytest.raises(labsync.LabSyncError, match="no sync.json"):
		labsync.Run([str(tmp_path)], say=lambda *_: None)


@pytest.mark.parametrize("start_s,last_s,verdict", [(0.1, SECONDS, "meets"), (-1.0, SECONDS - 2, "meets"), (0.1, 60,
	"not verified"), (-1.0, 60, "not verified")], ids=["every frame between pulses", "an ordinary recording", "cable off after a "
	"minute", "both"])
def test_a_ratcams_frames_far_from_its_sync_pulses_are_not_verified(rec, start_s, last_s, verdict):
	# campy-align carries them on by the camera's own clock and says so (between_pulses 0). They read "fit" and the camera
	# "meets", however far on, with no pulse to check that clock (red team, redteam-2). An ordinary RatCam grabs a second or two
	# before the trigger starts and after it stops: those frames are on lab time, and don't cost it its verdict
	sync, board = start(rec, ready=("Eye",)), Board()
	clock(rec, sync, board)
	session(rec, board)
	rise = syncmatch.FrameRule.Read(sync).RiseUs(np.arange(SECONDS * 60)) / 1e6
	ratcam(rec, "Eye", 0, 0, start_s=start_s, duration_s=SECONDS - 0.4 - start_s, pulse_times=list(rise[rise < last_s]))
	align.Run(str(rec), log=lambda *_: None)
	_, text, s = run(rec)
	r = rows(rec, "Eye")
	true_us = (start_s + np.arange(len(r)) / 20) * 1e6
	off_us = np.abs(np.array([int(x["lab_ns"]) for x in r], np.int64) - board.Lab(np.rint(true_us).astype(np.int64))) / 1e3
	assert off_us.max() < 20 # all of them, on a camera whose clock runs steadily
	with open(rec / "Eye" / "aligned.csv", newline="") as f:
		pulsed = [x["between_pulses"] == "1" for x in csv.DictReader(f)]
	far = true_us > true_us[pulsed].max() + 2e6
	assert [x["status"] for x in r] == ["unsure" if f else "fit" for f in far] and s["Eye"]["verdict"] == verdict
	if far.any():
		w, = s["Eye"]["not_verified"]
		assert s["Eye"]["frames_far_from_pulses"] == far.sum() and w["why"] in text
		assert w["why"].startswith("{} frames more than 2 s after its SYNC pulses".format(far.sum()))
	else:
		assert not s["Eye"]["not_verified"] and "frames_far_from_pulses" not in s["Eye"]


def test_tai_text_counts_days_from_1970_tai():
	assert labsync.TaiText(LAB0_NS) == "2026-12-20 17:00:00.000000 TAI"
	assert labsync.TaiText(20_808 * DAY_NS - 1_000) == "2026-12-20 23:59:59.999999 TAI"


# ------------------------------------------------------------------ cameras that did not keep to the trigger

def own_rate(folder, name, fps, seconds=SECONDS, seed=0):
	"""A triggered camera whose frames come at a rate of its own, evenly, from the trigger's first pulse on."""
	t = np.arange(int(seconds * fps)) / fps
	cam = folder / name
	cam.mkdir()
	np.save(cam / "frametimes.npy", np.array([np.arange(1, len(t) + 1), t]))
	np.save(cam / "hosttimes.npy", (HOST0 + t * 1e9 + 6e6 + np.random.default_rng(seed).exponential(2e5, len(t))).astype(np.int64))
	with open(cam / "metadata.csv", "w") as f:
		for row in (("cameraName", name), ("cameraMake", "flir"), ("frameRate", 60), ("cameraTrigger", "Line0")):
			f.write('"{}","{}"\n'.format(*row))


def slow_recording(folder, slow, good=()):
	"""slow: {camera: frames a second}. The trigger is campy's own at 60, with its sync.json; an earlier labtime of each."""
	sync = start(folder, ready=(*slow, *good))
	board = Board()
	clock(folder, sync, board)
	for i, name in enumerate(good):
		triggered_camera(folder, name, 1, SECONDS * 60 - 1, seed=10 + i)
	for i, (name, fps) in enumerate(slow.items()):
		own_rate(folder, name, fps, seed=i)
		(folder / (name + "_labtime.csv")).write_text("frame\n")
	session(folder, board)


@pytest.mark.parametrize("slow,good", [({"CamA": 40.6}, ()), ({"CamA": 40.6, "CamB": 40.6}, ()), ({"CamB": 40.6}, ("CamA",))])
def test_a_camera_slower_than_the_trigger_has_no_lab_time(rec, slow, good):
	# One alone and all together were "meets" (27 December 2026: 40.6 of 60 frames a second, the last frame 77.6 s off)
	slow_recording(rec, slow, good)
	align.Run(str(rec), log=lambda *_: None)
	out, text, s = run(rec)
	assert {n: s[n]["verdict"] for n in slow} == dict.fromkeys(slow, "no match") and out["status"] == "problem"
	assert all(s[n]["verdict"] == "meets" for n in good)
	assert "ran at 40.60 frames/s, and the trigger at 60.00" in s["CamB" if good else "CamA"]["recorder_to_board"]["problem"]
	assert not any((rec / (n + "_labtime.csv")).exists() for n in slow) and "Removed" in text
	assert json.loads((rec / "session.json").read_text())["lab"]["sync"]["labTime"]["status"] == "problem"


@pytest.mark.parametrize("slow,good", [({"CamA": 59.4}, ()), ({"CamA": 59.4, "CamB": 59.4}, ()), ({"CamB": 59.4}, ("CamA",))])
def test_a_camera_that_may_have_been_slow_is_not_verified(rec, slow, good):
	# 1 % slow: the board could be that far off, so nothing says which it was
	slow_recording(rec, slow, good)
	align.Run(str(rec), log=lambda *_: None)
	out, text, s = run(rec)
	assert {s[n]["verdict"] for n in slow} == {"not verified"} and out["status"] == "not verified"
	for n in slow:
		assert "can't say that it kept to the trigger" in s[n]["not_verified"][0]["why"]
		assert s[n]["error_p99_us"]["total"] is None and {r["status"] for r in rows(rec, n)} == {"unsure"}
	assert "not verified: campy-align can't say" in text


def test_an_alignment_from_before_the_check_vouches_for_no_camera(rec):
	slow_recording(rec, {}, ("CamA",))
	align.Run(str(rec), log=lambda *_: None)
	path = rec / "alignment.json"
	data = json.loads(path.read_text())
	del data["cameras"]["CamA"]["trigger_check"]
	path.write_text(json.dumps(data))
	out, _, s = run(rec)
	assert s["CamA"]["verdict"] == "not verified" and out["status"] == "not verified"
	assert "didn't check whether the cameras kept to the trigger" in s["CamA"]["not_verified"][0]["why"]


def test_a_camera_whose_folder_is_gone_is_said(rec):
	slow_recording(rec, {}, ("CamA", "CamB"))
	align.Run(str(rec), log=lambda *_: None)
	for p in list((rec / "CamB").iterdir()):
		p.unlink()
	(rec / "CamB").rmdir()
	out, _, s = run(rec)
	assert s["CamB"]["verdict"] == "no match" and out["status"] == "problem"


@pytest.mark.parametrize("case", ["campy-align hasn't run", "its aligned.csv is gone", "alignment.json is gone",
	"alignment.json can't be read", "an old aligned.csv is still there", "its folder was renamed"])
def test_a_slow_camera_is_never_left_out(rec, monkeypatch, case):
	# Without an aligned.csv, the slow camera was in no stream, and the recording's status was "ok" without it
	slow_recording(rec, {"CamB": 40.6}, ("CamA",))
	name = "CamB"
	if case == "its folder was renamed":
		(rec / "CamB").rename(rec / "CamB_side")
		(rec / "CamB_labtime.csv").rename(rec / "CamB_side_labtime.csv")
		name = "CamB_side"
	if case != "campy-align hasn't run":
		align.Run(str(rec), log=lambda *_: None)
	if case == "its aligned.csv is gone":
		data = json.loads((rec / "alignment.json").read_text())
		data["cameras"]["CamB"] = dict(data["cameras"]["CamA"])
		(rec / "alignment.json").write_text(json.dumps(data))
	elif case == "alignment.json is gone":
		(rec / "alignment.json").unlink()
	elif case == "alignment.json can't be read":
		real, held = builtins.open, []

		def Open(path, *a, **k): # held by another program as it is first opened, and free a moment later
			if os.path.basename(str(path)) == "alignment.json" and not held:
				held.append(path)
				raise PermissionError(13, "held", str(path))
			return real(path, *a, **k)
		monkeypatch.setattr(builtins, "open", Open)
	elif case == "an old aligned.csv is still there":
		(rec / "CamB" / "aligned.csv").write_text((rec / "CamA" / "aligned.csv").read_text())
	out, text, s = run(rec)
	assert s[name]["verdict"] == "no match" and out["status"] == "problem", text
	assert not (rec / (name + "_labtime.csv")).exists()


def test_a_free_running_camera_is_left_out_without_a_word(rec):
	slow_recording(rec, {}, ("CamA",))
	own_rate(rec, "Side", 30)
	path = rec / "Side" / "metadata.csv"
	path.write_text(path.read_text().replace("Line0", "None"))
	align.Run(str(rec), log=lambda *_: None)
	out, _, s = run(rec)
	assert list(s) == ["CamA"] and out["status"] == "ok"


# ------------------------------------------------------------------ an earlier recording's alignment, in the same folder

def another_recording(rec, missed):
	"""
	Another recording into the folder of one that campy-align has run on (sessionFolder: false), the first one's own files
	moved away: CamA without a frame for the triggers missed. aligned.csv and alignment.json stay. Returns {frame: its trigger}.
	"""
	kept = (rec / "CamA" / "aligned.csv").read_bytes()
	for path in (rec / "CamA").iterdir():
		path.unlink()
	(rec / "CamA").rmdir()
	true = triggered_camera(rec, "CamA", 1, SECONDS * 60 - 1 + len(missed), missed=missed, seed=9)
	(rec / "CamA" / "aligned.csv").write_bytes(kept)
	return true


def test_an_earlier_recordings_alignment_vouches_for_no_camera_of_this_one(rec):
	# As many frames as the earlier recording, numbered 1 to n too, so aligned.csv and alignment.json fit each other. But
	# this one's camera missed trigger 21: every frame after it is one period off by the earlier alignment
	sync = start(rec)
	board = Board()
	clock(rec, sync, board, seconds=SECONDS + 1)
	cameras(rec)
	session(rec, board)
	assert run(rec)[2]["CamA"]["verdict"] == "meets"
	true = another_recording(rec, [21])
	out, text, s = run(rec)
	off, status = camera_off_ms(rec, "CamA", true)
	assert off == {0.0, -16.7} and status == {"unsure"}
	assert s["CamA"]["verdict"] == out["status"] == "not verified"
	(w,) = s["CamA"]["not_verified"]
	assert "alignment.json is not of CamA's frame times" in w["why"] and "Run campy-align again" in w["why"] and w["why"] in text
	assert labsync.Main([str(rec), "--no-session"]) == 1
	align.Run(str(rec), log=lambda *_: None) # what it says to do
	assert run(rec)[2]["CamA"]["verdict"] == "meets"
	assert camera_off_ms(rec, "CamA", true) == ({0.0}, {"fit"})


def test_a_camera_that_saved_no_frame_has_no_earlier_recordings_lab_times(rec):
	# Its empty frametimes.npy is removed as the recording ends (newfiles.Release), and the earlier aligned.csv is still there
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	cameras(rec)
	for name in ("frametimes.npy", "hosttimes.npy"):
		(rec / "CamA" / name).unlink()
	_, _, s = run(rec)
	assert s["CamA"]["verdict"] == "not verified"


def test_an_alignment_of_one_cameras_earlier_frames_vouches_for_none(rec):
	# CamB was placed by arrival times against the earlier CamA's, or is itself the earlier recording's, left behind
	sync = start(rec)
	board = Board()
	clock(rec, sync, board, seconds=SECONDS + 1)
	triggered_camera(rec, "CamB", 31, SECONDS * 60 - 1, seed=5)
	cameras(rec)
	assert {n: c["verdict"] for n, c in run(rec)[2].items()} == dict(CamA="meets", CamB="meets")
	another_recording(rec, [21])
	assert {n: c["verdict"] for n, c in run(rec)[2].items()} == dict(CamA="not verified", CamB="not verified")


def test_an_earlier_recordings_refusal_is_not_said_of_this_ones_camera(rec):
	# The earlier CamB ran slow and was refused; this one's hasn't been looked at
	slow_recording(rec, {"CamB": 40.6}, ("CamA",))
	align.Run(str(rec), log=lambda *_: None)
	assert "campy-align: " in run(rec)[2]["CamB"]["recorder_to_board"]["problem"]
	another_recording(rec, [21])
	b = run(rec)[2]["CamB"]
	assert b["verdict"] == "no match" and b["recorder_to_board"]["problem"] == "it has no aligned.csv: run campy-align"


def test_an_alignment_that_does_not_say_its_frame_times_keeps_its_verdict_and_says_so(rec):
	# campy 2.14.0's: it checked the trigger, and didn't write frame_times_sha256
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	cameras(rec)
	path = rec / "alignment.json"
	data = json.loads(path.read_text())
	del data["cameras"]["CamA"]["frame_times_sha256"]
	path.write_text(json.dumps(data))
	out, text, s = run(rec)
	assert s["CamA"]["verdict"] == "meets" and out["status"] == "ok"
	(note,) = [n for n in s["CamA"]["notes"] if "which frame times" in n]
	assert "Run campy-align again" in note and note in text
	align.Run(str(rec), log=lambda *_: None)
	assert not [n for n in run(rec)[2]["CamA"]["notes"] if "which frame times" in n]


def test_frame_times_that_cannot_be_read_vouch_for_no_camera(rec, monkeypatch):
	# Another program holds frametimes.npy (Windows): not a crash, nor "meets"
	sync = start(rec)
	board = Board()
	clock(rec, sync, board)
	cameras(rec)

	def held(folder):
		raise PermissionError(13, "Permission denied")
	monkeypatch.setattr(align, "TimesSha256", held)
	_, _, s = run(rec)
	assert s["CamA"]["verdict"] == "not verified" and "can't be read (Permission denied)" in s["CamA"]["not_verified"][0]["why"]


def test_its_files_left_from_an_earlier_recording_stop_the_next_one_in_the_folder(rec):
	# What a run really writes, the recording's own files and campy-align's moved away (sessionFolder: false)
	sync = start(rec)
	clock(rec, sync, Board())
	cameras(rec)
	audio(rec, sync)
	run(rec)
	for path in list(rec.iterdir()):
		if path.is_dir():
			shutil.rmtree(path)
		elif path.name != "labclock.json" and not path.name.endswith("_labtime.csv"):
			path.unlink()
	left = sorted(p.name for p in rec.iterdir())
	assert left == ["CamA_labtime.csv", "audio_labtime.csv", "labclock.json"]
	p = configurator.FillCameraLists(dict(configurator.DefaultParams(), videoFolder=str(rec), numCams=1, cameraNames=["CamA"],
		videoFilename="0.mp4", sessionFolder=False))
	for i, name in enumerate(left): # each stops it, the last one alone too
		with pytest.raises(newfiles.WouldOverwrite) as e:
			newfiles.Check(p)
		assert all(n in str(e.value) for n in left[i:])
		(rec / name).unlink()
	newfiles.Check(p)
