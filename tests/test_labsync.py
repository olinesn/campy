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

import csv, json, os, wave
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from campy import align, configurator, labsync, manifest, syncmatch
from campy.iobox import clockfile
from campy.trigger import arduino, trigger
from labclock_sim import Board, DAY_NS, LAB0_NS
from test_align import HOST0, triggered_camera
from test_openephys import record_node

FS = 25_000 # the audio's samples a second (RECORDER's stand-in's rate)
SECONDS = 240
GOOD = dict(tai_offset_s=37, tai_offset_valid=True, time_source={"kind": "ptp", "port_state": "SLAVE"})
EST = timezone(timedelta(hours=-5)) # Princeton in winter: session.json's times carry their offset


def start(folder, seed=987654321, ready=("CamA",)):
	"""sync.json and trigger.json from campy-acquire's own writer, with CamA grabbing before the trigger."""
	os.makedirs(str(folder), exist_ok=True)
	params = dict(videoFolder=str(folder), startArduino=True, triggerController="arduino", syncPin=7, syncSeed=seed)
	trigger.SaveStart(params, ready=list(ready), missing={}, startedNs=HOST0 - 2_000_000,
		sync=arduino.SyncRecord(configurator.SyncSettings(params), 60))
	with open(os.path.join(str(folder), "sync.json")) as f:
		return json.load(f)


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


def clock(folder, sync, board, seconds=SECONDS, jitter_ns=800, drop=(), holdover=(), seed=None, use_writer=True):
	"""iobox-clock.json from the box's writer: route a, the Pi's stamps of the sync line."""
	stamps, _ = board.PiStamps(sync, seconds, jitter_ns=jitter_ns, drop=drop)
	fit = clockfile.FitRouteA(sync, stamps, 37, 2500, holdover=list(holdover))
	clockfile.Write(str(folder), "rig-box", {"a": fit}, "a", recording={"sync_seed": sync["seed"] if seed is None
		else seed, "folder": os.path.basename(str(folder))}, holdover=list(holdover), **GOOD)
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


def test_a_clock_file_from_another_recording_is_refused(rec):
	sync = start(rec)
	board = Board()
	clock(rec, sync, board, seed=sync["seed"] + 1)
	cameras(rec)
	session(rec, board)
	out, _, s = run(rec)
	assert "for another recording" in out["clock"]["why"] and s["CamA"]["verdict"] == "no lab time"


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


def test_both_tools_take_off_the_one_shared_delay_and_neither_moves_what_was_recorded(rec, monkeypatch):
	# How late a recorder shows the sync line is one value (syncmatch.SYNC_DELAY_SAMPLES): a measured one put there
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
	assert stream["sync_delay_us"] == summary["sync_delay_us"] == pytest.approx(0.5e6 / FS, abs=1e-3)
	assert stream["sync_delay_from"] == summary["sync_delay_from"] and "not measured" in summary["sync_delay_from"]
	monkeypatch.setattr(syncmatch, "SYNC_DELAY_SAMPLES", 2.5)
	stream_, summary_, sample_, recorded_, lab_ = both()
	assert stream_["sync_delay_us"] == summary_["sync_delay_us"] == pytest.approx(2.5e6 / FS, abs=1e-3)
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


def test_streams_given_badly_are_refused():
	for text, said in [("probe", "KIND:NAME=PATH"), ("video:p=x", "kind 'video'"), ("openephys:a b=x", "a name of")]:
		with pytest.raises(labsync.LabSyncError, match=said):
			labsync.ParseStream(text)
	assert labsync.ParseStream("openephys:probeA=Record Node 101") == ("openephys", "probeA", "Record Node 101")
	assert labsync.ParseStream("box=events.csv") == ("other", "box", "events.csv")


def test_a_recording_without_sync_json_is_refused(tmp_path):
	with pytest.raises(labsync.LabSyncError, match="no sync.json"):
		labsync.Run([str(tmp_path)], say=lambda *_: None)


def test_tai_text_counts_days_from_1970_tai():
	assert labsync.TaiText(LAB0_NS) == "2026-12-20 17:00:00.000000 TAI"
	assert labsync.TaiText(20_808 * DAY_NS - 1_000) == "2026-12-20 23:59:59.999999 TAI"
