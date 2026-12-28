"""
What a red team broke in campy-align's check of the cameras (campy/triggercheck.py), and in what campy-labsync makes of it,
on 28 December 2026, before its pull request (olinesn/campy#833) was ready: seven breaks, each kept as the test that
proved it.
"""

import json

import numpy as np
import pytest

from campy import align, box
from labclock_sim import Board
from test_align import HOST0, ratcam
from test_labsync import T0, clock, run, session, slow_recording
from test_triggercheck import (FPS, STEADY, aligned, arduino_record, bout_pulses, box_record, camera, frames_of, pico_record,
	pulses_apart)


# contract-1 (P6, P1): after a pause, a bout in which a camera missed one frame is put pulses off, by the PC's clock
# against the Pico's.

PC_PPM = 30 # the PC's clock against the Pico's: triggercheck.py's own measured figure (0.003 %)


@pytest.mark.parametrize("pause_s", [290, 3600, 7200])
def test_a_bout_with_one_missed_frame_after_a_pause_keeps_its_triggers(tmp_path, pause_s):
	bouts = [(1200, 5.0), (1200, 25.0 + pause_s), (1200, 45.0 + 2 * pause_s)]
	pulses = bout_pulses(bouts)
	true = np.rint(pulses * FPS).astype(int) + 1
	missed = 1200 + 500 # one frame, in the middle of the second bout
	for name, t in (("CamA", pulses), ("CamB", np.delete(pulses, missed))):
		camera(tmp_path, name, t)
		path = tmp_path / name / "hosttimes.npy"
		h = np.load(path)
		np.save(path, (HOST0 + (h - HOST0) * (1 + PC_PPM * 1e-6)).astype(np.int64))
	pico_record(tmp_path, bouts)
	s = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert s["CamA"]["trigger_check"] == "passed" and [int(r["trigger"]) for r in aligned(tmp_path, "CamA")] == true.tolist()
	off = np.abs(np.array([int(r["trigger"]) for r in aligned(tmp_path, "CamB")]) - np.delete(true, missed))
	assert s["CamB"]["trigger_check"] == "passed" and off.max() == 0, "P6/P1: CamB passed with {} frames up to {} pulses " \
		"off".format(int((off > 0).sum()), off.max())


# contract-2 (P1, P4): a camera that free-ran for seconds before the box's first pulse passes, and its trigger 1 is
# seconds early.

FAST, SECONDS, EARLY_S = 100, 600, 10.0 # campy waits this long for the last camera before the pulses start


def test_a_camera_that_free_ran_before_the_first_pulse_is_never_passed(tmp_path):
	n = FAST * SECONDS
	pulses = np.arange(n) / FAST
	free = np.arange(-int(EARLY_S * FAST), n) / FAST + 0.0005 # its trigger mode didn't take: at frameRate, on its own
	names = ["CamF", "CamG"]
	camera(tmp_path, "CamF", free, ppm=0.0, fps=FAST)
	camera(tmp_path, "CamG", pulses[:-1500], fps=FAST, seed=2) # a good camera, unplugged 15 s before the end
	cams = box.Cameras(FAST, 0, [12], sync_pin=7, sync_seed=5)
	t0 = HOST0 - 5_000_000
	sync = cams.SyncRecord(T0, t0)
	(tmp_path / "sync.json").write_text(json.dumps(sync))
	(tmp_path / "box").mkdir()
	(tmp_path / "box" / "campy-box.cameras.json").write_text(json.dumps(dict(board="campy_outputs", fps=FAST, period_us=10000,
		frames=0, pins=[12], t0_board_us=T0, t0_host_ns=t0, sync=sync, ready_before_pulses=names, not_ready={})))
	(tmp_path / "box" / "campy-box.events.jsonl").write_text(json.dumps(dict(kind="cameras_end", frames=n, board_us=T0 + n * 10000,
		host_ns=t0 + n * 10_000_000, heard_ns=0)) + "\n")
	s = align.Run(str(tmp_path), log=lambda *_: None)
	assert s["trigger_record"]["evidence"] == "count"
	board = Board()
	clock(tmp_path, sync, board, seconds=SECONDS)
	session(tmp_path, board)
	out, _, streams = run(tmp_path)
	off = {}
	for name, t in (("CamF", free), ("CamG", pulses[:-1500])):
		if s["cameras"][name]["aligned"]:
			got = np.array([int(r["trigger"]) for r in aligned(tmp_path, name)])
			off[name] = int(np.abs(got - (np.floor(t * FAST + 1e-6) + 1)).max())
	said = {k: (s["cameras"][k]["trigger_check"], off.get(k), streams[k]["verdict"]) for k in names}
	wrong = [k for k in names if said[k][0] == "passed" and said[k][1] >= 2]
	assert not wrong, "P1: (check, pulses off, labsync's verdict): {}".format(said)


def test_nor_one_a_little_slow_whose_frames_happen_to_be_as_many_as_the_pulses(tmp_path):
	# The second way in: 59 of 60 frames a second, from 0.5 s before the first pulse to 0.5 s after the last
	t = np.arange(len(STEADY)) / 59.0
	camera(tmp_path, "CamF", t - (t[-1] - STEADY[-1]) / 2)
	box_record(tmp_path, STEADY, ["CamF"])
	c = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]["CamF"]
	assert c["trigger_check"] != "passed", "P1: 30 pulses off at either end, and passed"


# contract-3 (P1): what cameras did after a RatCam stopped counting the pulses is asked of nothing.

def test_a_camera_slow_after_the_ratcam_was_unplugged_is_never_passed(tmp_path):
	ratcam(tmp_path, "Eye", 1, 1200, duration_s=19.0, pulse_times=list(STEADY[:1200])) # its USB cable out after 20 s
	slow = frames_of(STEADY, [(30, 1e9, 40.6)])
	camera(tmp_path, "CamA", STEADY)
	camera(tmp_path, "CamB", slow, seed=2)
	camera(tmp_path, "CamC", STEADY, seed=3)
	s = align.Run(str(tmp_path), log=lambda *_: None)
	assert s["trigger_record"]["evidence"] == "count" # by 1200 of the 3600 pulses
	assert s["cameras"]["CamA"]["trigger_check"] == s["cameras"]["CamC"]["trigger_check"] == "passed"
	assert s["cameras"]["CamB"]["trigger_check"] != "passed", "P1: passed, {} pulses off".format(
		pulses_apart(tmp_path, "CamB", slow, STEADY))


# contract-4 (P3): a good camera that ended early is the one the others are held against, and they are never held
# against each other.

PULSES = np.arange(600 * 60) * 16666e-6 # ten minutes


@pytest.mark.parametrize("record,ended_s,slow_from_s", [("external", 3, 0), ("external", 400, 450), ("arduino", 400, 450)])
def test_a_slightly_slow_camera_beside_two_good_ones_of_which_one_was_unplugged(tmp_path, record, ended_s, slow_from_s):
	slow = frames_of(PULSES, [(slow_from_s, 1e9, 59.8)])
	camera(tmp_path, "CamA", PULSES[:ended_s * 60])
	camera(tmp_path, "CamB", slow, seed=2)
	camera(tmp_path, "CamC", PULSES, seed=3)
	if record == "arduino":
		arduino_record(tmp_path, PULSES, ["CamA", "CamB", "CamC"])
	c = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	assert c["CamB"]["trigger_check"] != "passed", "P3: passed, {} pulses off".format(pulses_apart(tmp_path, "CamB", slow, PULSES))


# contract-5 (P4): a triggered camera whose frametimes.npy isn't there is in no stream, and the recording reads "ok".

@pytest.mark.parametrize("when", ["before campy-align", "after it"])
def test_a_slow_camera_without_its_frametimes_is_never_left_out(tmp_path, when):
	rec = tmp_path / "rec"
	slow_recording(rec, {"CamB": 40.6}, ("CamA",))
	if when == "after it":
		align.Run(str(rec), log=lambda *_: None)
		assert json.loads((rec / "alignment.json").read_text())["cameras"]["CamB"]["trigger_check"] == "refused"
	(rec / "CamB" / "frametimes.npy").unlink() # a copy to a share that stopped, say
	if when == "before campy-align":
		align.Run(str(rec), log=lambda *_: None)
	out, text, streams = run(rec)
	assert out["status"] != "ok" and "CamB" in streams, "P4: status {}, streams {}".format(out["status"], list(streams))


# contract-6 (P2): in a long Pico bout, a good camera that starts a few pulses late, or ends early, is unconfirmed for
# its clock's ordinary drift.

@pytest.mark.parametrize("what", ["starts late", "ends early"])
@pytest.mark.parametrize("minutes,ppm", [(15, 30), (30, 15), (5, 60), (15, 100)])
def test_a_good_camera_passes_in_a_long_bout(tmp_path, minutes, ppm, what):
	bouts = [(minutes * 3600, 5.0)]
	pulses = bout_pulses(bouts)
	camera(tmp_path, "CamA", pulses[5:] if what == "starts late" else pulses[:-5], ppm=ppm)
	pico_record(tmp_path, bouts)
	c = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]["CamA"]
	assert c["trigger_check"] == "passed", "P2: {}: {}".format(c["trigger_check"], c["trigger_check_why"])


# contract-7 (P5): campy-align stops on a box events file with a damaged end.

def test_a_box_events_file_with_a_damaged_end_does_not_stop_campy_align(tmp_path):
	camera(tmp_path, "CamA", STEADY)
	box_record(tmp_path, STEADY, ["CamA"])
	with open(tmp_path / "box" / "campy-box.events.jsonl", "ab") as f:
		f.write(b"\x8f\xfe\x00\xd1") # what a disk or a copy left after a power cut
	c = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]["CamA"]
	assert c["trigger_check"] == "passed"
