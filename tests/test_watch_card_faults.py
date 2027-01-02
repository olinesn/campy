"""
What three fuzz runs broke in campy-acquire's recording watch (campy/watch.py) and the After the recording card
(campy/endsummary.py), sorted on 28 December 2026: no watch at all with a setting given for each camera, good cameras said to
have no frames while an external trigger is waited for or just as it starts, a dead one never named once the trigger is
back, and cards that said every frame was saved, or an alert still open, when it wasn't.
Made-up cameras, on simulated time; an error in one of the watch's checks fails the test (the watch only says it).
"""

import os
import types

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from campy import configurator, endsummary, notify, status, watch
from campy.cameras import unicam

from test_endsummary import UNTOLD, closed, metadata, texts
from test_watch import Rig, alerts, paced

HERE = os.path.dirname(os.path.abspath(__file__))
FLIR, FREE = {"cameraMake": "flir", "cameraTrigger": "Line0"}, {"cameraMake": "flir", "cameraTrigger": "None"}
RATCAM = {"cameraMake": "ratcam", "cameraTrigger": "None"}


def made(monkeypatch, tmp_path, *cams, **values):
	# A recording of these cameras, on an external trigger unless systems says otherwise. What cams doesn't say is the config's
	rig = Rig(monkeypatch, tmp_path, names=["Camera{}".format(c) for c in range(len(cams))], cams=[dict(cam, cameraName=
		"Camera{}".format(c)) for c, cam in enumerate(cams)], **dict({"systems": {}}, **values))

	def Failed(name, e):
		raise e
	rig.watch.Failed = Failed
	return rig.Start()


def critical(rig):
	return {key: p.text for key, p in rig.watch.Open().items() if p.severity == notify.CRITICAL}


# ------------------------------------------------------------------ a setting given for each camera

@pytest.mark.parametrize("setting", [{"frameRate": [30, 30, 30]}, {"writeQueueMaxSec": [5, 10, 5]}], ids=lambda s: list(s)[0])
def test_a_setting_given_for_each_camera_still_gets_a_watch(monkeypatch, tmp_path, setting):
	# float() of the list raised as the watch was made: no alerts, no stop before the disk is full, for the whole recording
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR, **setting)
	rig.Run(20)
	rig.Run(12, cameras=[0, 2])
	assert list(critical(rig)) == ["Camera1/no-frames"]
	rig.disk.free = 1.5e9
	rig.Run(watch.DISK_EVERY_S + watch.EVERY_S)
	assert len(rig.stops) == 1 and "only 1.50 GB free" in rig.stops[0]


@pytest.mark.parametrize("given", ["each camera's own parameters", "the config's lists"])
def test_the_ratcam_example_config_gets_a_watch_at_the_triggers_rate(monkeypatch, tmp_path, given):
	# campy's own example, as campy-acquire reads it: a RatCam at 30 fps, and FLIR cameras on a 60 Hz trigger
	params = configurator.Resolve(os.path.join(os.path.dirname(HERE), "configs", "campy_config_flir_ratcam.yaml")).params
	n = params["numCams"]
	cams = [configurator.CameraParams(params, c) for c in range(n)] if given.startswith("each") else None
	rig = Rig(monkeypatch, tmp_path, names=params["cameraNames"][:n], cams=cams, **dict(params, videoFolder=str(tmp_path)))
	rig.Start()
	assert "at 60 fps, Eye at 30, for 10 min" in rig.Sent()[0]
	assert rig.watch.frameRate == configurator.TriggerFrameRate(params) == 60
	assert [c["fps_target"] for c in rig.watch.Status("recording")["cameras"]] == [30, 60, 60, 60, 60]
	paced(rig, 20, 30, 60, 60, 60, 60)
	rig.clock.now += 1
	for c in range(1, n): # the trigger pauses for a second: 60 pulses
		rig.Pause(c, 60)
	paced(rig, 10, 30, 60, 60, 60, 60)
	((frames, _),) = rig.watch.pauses
	assert frames == 60 and "for the same 60 pulses (1.00 s)" in rig.watch.problems["trigger/paused"].text


@pytest.mark.parametrize("systems, cams", [({}, (FREE, FLIR, FLIR)), (None, (RATCAM, FREE, FREE))], ids=["external",
	"Arduino, no cameraTrigger set"])
def test_pauses_are_in_the_triggers_time_beside_a_faster_camera(monkeypatch, tmp_path, systems, cams):
	# The camera that free-runs is the fast one: a pause of 60 pulses is 2 s of the trigger's 30 Hz, not 0.67 s of its 90 fps
	rig = made(monkeypatch, tmp_path, *cams, systems=systems, frameRate=[90, 30, 30], alertTriggerPauseSec=1.5)
	assert rig.watch.frameRate == 30 and "at 30 fps, Camera0 at 90, for 1 h 0 min" in rig.Sent()[0]
	assert rig.watch.Planned(60) and not rig.watch.Planned(44)


def test_each_cameras_queue_is_judged_by_its_own_rate_and_limit(monkeypatch, tmp_path):
	# 60 frames waiting: 2 s of a camera at 30 fps, 40 % of its 5 s; 1 s of one at 60 fps, 10 % of its 10 s
	rig = made(monkeypatch, tmp_path, dict(RATCAM, frameRate=30, writeQueueMaxSec=5), dict(FLIR, frameRate=60,
		writeQueueMaxSec=10), dict(FLIR, frameRate=60, writeQueueMaxSec="None"))
	paced(rig, 20, 30, 60, 60)

	def Waiting(*queued):
		rig.clock.now += watch.EVERY_S
		for c, n in enumerate(queued):
			rig.Frame(c, 60, queued=n)
		rig.watch.Check()
	Waiting(60, 60, 60)
	assert [k for k in rig.watch.Open() if k.endswith("/queue")] == ["Camera0/queue"]
	text = rig.watch.Open()["Camera0/queue"].text
	assert "2.0 s of frames waiting for ffmpeg (40% of writeQueueMaxSec 5 s)" in text and " a second, of 30)" in text
	assert [c["write_queue_s"] for c in rig.watch.Status("recording")["cameras"]] == [2.0, 1.0, 1.0]


@pytest.mark.parametrize("limits, end", [(("None", 5), ": frames are dropped once it reaches 100 %."), (("None", "None"),
	", and memory fills.")])
def test_a_stall_of_cameras_with_different_limits_says_what_comes_of_it(monkeypatch, tmp_path, limits, end):
	rig = made(monkeypatch, tmp_path, *(dict(FLIR, writeQueueMaxSec=limit) for limit in limits))
	rig.Run(20)
	rig.Run(watch.EVERY_S, queued=450) # 15 s of frames
	assert "2 cameras at once: frames waiting for ffmpeg. The disk or the encoder has stalled" + end in rig.Sent()[-1]


def test_cameras_that_drop_frames_at_once_say_each_ones_limit(monkeypatch, tmp_path):
	rig = made(monkeypatch, tmp_path, dict(FLIR, writeQueueMaxSec=10), dict(FLIR, writeQueueMaxSec=5), FLIR)
	rig.Run(20)
	for c in (0, 1):
		rig.rows[c].Dropped(5)
	rig.Run(watch.EVERY_S)
	assert "2 cameras at once: frames dropped: more than writeQueueMaxSec (5 s or 10 s) of frames" in rig.Sent()[-1]


@pytest.mark.parametrize("lasts", [True, False])
def test_the_disk_is_counted_in_each_cameras_own_frames(monkeypatch, tmp_path, lasts):
	# An hour of 30 + 60 frames a second, 1 MB each: 90 MB/s, 324 GB. At the trigger's rate for both it would be 120 MB/s, and
	# a disk with room for 1.15 times what is needed would be said to fill
	rig = made(monkeypatch, tmp_path, dict(RATCAM, frameRate=30), dict(FLIR, frameRate=60), free=324e9 * (1.15 if lasts else
		0.85) + 2e9)
	for _ in range(120):
		paced(rig, 1, 30, 60)
		rig.disk.free -= 90e6
	assert any(k.endswith("/full") for k in rig.watch.Open()) == (not lasts)
	if not lasts:
		assert "fills at 90 MB/s" in " ".join(critical(rig).values())


# ------------------------------------------------------------------ the first frames

@pytest.mark.parametrize("systems", [{}, None], ids=["external", "Arduino"])
@pytest.mark.parametrize("waits_s", [8, 60, 958])
def test_a_first_frame_just_behind_the_others_is_no_alert(monkeypatch, tmp_path, waits_s, systems):
	# The trigger's first pulse comes that long after campy started, and a check falls between two cameras' first frames
	# (here Camera0's is in, the others' a few ms away): they were critical, "960 s after the others' first"
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR, systems=systems, alertExternalWaitSec="None")
	rig.Run(waits_s, cameras=[])
	rig.clock.now += watch.EVERY_S
	rig.Frame(0)
	rig.watch.Check()
	rig.Run(30)
	assert [k for k, _, _ in alerts(rig) if k != "trigger/first"] == [] and not critical(rig)


def test_a_dead_camera_is_timed_from_the_others_first_frame(monkeypatch, tmp_path):
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR)
	rig.Run(300, cameras=[])
	rig.Run(8, cameras=[0, 1])
	assert not critical(rig)
	rig.Run(4, cameras=[0, 1])
	assert critical(rig) == {"Camera2/no-frames": "Camera2: no frame yet, 10 s after the others' first"}
	assert rig.Sent()[-1].endswith("Camera2: no frame yet, 10 s after the others' first")


def test_a_camera_that_starts_after_the_others_has_its_own_10_s(monkeypatch, tmp_path):
	# readyTimeoutSec was over, so the trigger started without it: at the check just before its first frame it was critical
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR, systems=None)
	rig.rows[2].State(status.WAITING)
	rig.Run(40, cameras=[0, 1])
	rig.rows[2].State(status.GRABBING)
	rig.Run(watch.EVERY_S, cameras=[0, 1])
	assert not critical(rig)
	rig.Run(watch.FIRST_FRAME_S, cameras=[0, 1])
	assert critical(rig) == {"Camera2/no-frames": "Camera2: no frame yet, 50 s after the others' first"}


@pytest.mark.parametrize("frames_at_once", [True, False])
def test_a_camera_stuck_as_it_opens_is_said(monkeypatch, tmp_path, frames_at_once):
	# campy names it once on the console, when readyTimeoutSec is over, and records without it. Slack counted it in ("started: 3
	# cameras"), and said nothing more however long the others recorded
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR)
	rig.rows[2].State(status.WAITING)
	rig.Run(watch.FIRST_FRAME_S - 2, cameras=[0, 1])
	assert not rig.watch.Open()
	rig.Run(1800, cameras=[0, 1])
	assert list(critical(rig)) == ["Camera2/no-frames"]
	assert "Camera2: still not ready, 10 s after campy stopped waiting for it (readyTimeoutSec)" in rig.Sent()[1]
	rig.rows[2].State(status.GRABBING) # its first frame comes at once, or only later
	rig.Run(20, cameras=None if frames_at_once else [0, 1])
	assert "Camera2: ready after all, " + ("and recording (frame 60)" if frames_at_once else "1810 s after") in rig.Sent()[2]
	assert list(critical(rig)) == ([] if frames_at_once else ["Camera2/no-frames"]) # it then has 10 s of its own
	rig.Run(20)
	assert not rig.watch.Open()
	rig.Run(60, cameras=[0, 1]) # from then on it is as any other: no frames is a problem that stays open
	assert list(critical(rig)) == ["Camera2/no-frames"] and "Camera2: no frame for" in rig.Sent()[-1]


def test_a_camera_whose_process_ended_as_it_opened_is_not_said_to_be_still_opening(monkeypatch, tmp_path):
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR)
	rig.rows[2].State(status.WAITING) # as it was left
	rig.cameras.failures["Camera2"] = ["its camera process stopped (exit code 1)"]
	rig.Run(60, cameras=[0, 1])
	assert not any("still not ready" in text for text in rig.Sent())


def test_a_camera_that_fails_as_it_opens_is_not_said_to_be_ready(monkeypatch, tmp_path):
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR)
	rig.rows[2].State(status.WAITING)
	rig.Run(60, cameras=[0, 1])
	rig.rows[2].State(status.NOT_STARTED)
	rig.Run(10, cameras=[0, 1])
	assert list(critical(rig)) == ["Camera2/ended"]
	assert not any("ready after all" in text for text in rig.Sent())


def test_a_camera_lost_again_is_not_said_to_be_back_when_the_group_ends(monkeypatch, tmp_path):
	# A hub drops two cameras; Camera1 comes back, and its plug is out again before Camera2 is back. The newest message, green,
	# said "Camera1: back, plugged in again: recording again"
	def plug(c, state):
		if state == status.GRABBING:
			back[c] += 1
			rig.rows[c].Reconnected(back[c], 0)
		rig.rows[c].State(state)
	back = [0, 0, 0]
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR)
	rig.Run(60)
	plug(1, status.LOST), plug(2, status.LOST)
	rig.Run(60, cameras=[0])
	assert "2 cameras at once: their recordings have ended" in rig.Sent()[-1]
	plug(1, status.GRABBING)
	rig.Run(300, cameras=[0, 1])
	plug(1, status.LOST)
	rig.Run(60, cameras=[0])
	assert "Camera1: the camera is gone" in rig.Sent()[-1]
	plug(2, status.GRABBING)
	rig.Run(60, cameras=[0, 2])
	last = rig.Sent()[-1]
	assert "Camera1: was over, but is there again" in last and "Camera2: back" in last and "Camera1: back" not in last
	assert list(critical(rig)) == ["Camera1/ended"]
	plug(1, status.GRABBING) # back for good, by its own message
	rig.Run(10)
	assert "Camera1: back" in rig.Sent()[-1] and not rig.watch.Open()


def test_a_camera_without_frames_again_is_not_said_to_have_them_when_the_group_ends(monkeypatch, tmp_path):
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR)
	rig.Run(60)
	rig.Run(30, cameras=[0])
	assert "2 cameras at once: no frames" in rig.Sent()[-1]
	rig.Run(300, cameras=[0, 1])
	rig.Run(30, cameras=[0])
	rig.Run(6, cameras=[0, 2])
	last, = (text for text in rig.Sent() if "Camera2: frames again" in text)
	assert "Camera1: was over, but is there again" in last and "Camera1: frames again" not in last


def plugs(rig):
	# unplug(c) and back(c), as the camera's process says it
	times = [0] * len(rig.rows)

	def back(c):
		times[c] += 1
		rig.rows[c].Reconnected(times[c], 0)
		rig.rows[c].State(status.GRABBING)
	return lambda c: rig.rows[c].State(status.LOST), back


def test_a_group_counts_each_camera_once_however_often_it_goes(monkeypatch, tmp_path):
	# A hub drops two; one is back at the next check, and gone again at the one after: two cameras, and nothing is "over already"
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR, FLIR)
	unplug, back = plugs(rig)
	rig.Run(60)
	unplug(1), unplug(2)
	rig.Run(2, cameras=[0, 3])
	back(1)
	rig.Run(2, cameras=[0, 1, 3])
	group, = rig.watch.groups
	assert list(group.members) == ["Camera2/ended"] and list(group.cleared) == ["Camera1/ended"]
	text = rig.watch.GroupText("ended", [rig.watch.problems["Camera2/ended"]], [2], rig.watch.Over(group))
	assert text.startswith("2 cameras at once: ") and "- Over already: Camera1: back" in text # both are counted, both are named
	unplug(1)
	rig.Run(2, cameras=[0, 3])
	assert sorted(group.members) == ["Camera1/ended", "Camera2/ended"] and not group.cleared


def test_a_camera_that_goes_as_the_recording_ends_is_named_too(monkeypatch, tmp_path):
	# A group's message waits a few seconds for more cameras: one that joined it just before the end was in no message
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR, FLIR)
	unplug, _ = plugs(rig)
	rig.Run(60)
	unplug(1), unplug(2)
	rig.Run(2, cameras=[0, 3])
	unplug(3)
	rig.Run(2, cameras=[0])
	before = len(rig.Sent())
	rig.watch.Group(rig.clock.now, final=True)
	assert any("3 cameras at once" in text and "Camera3: the camera is gone" in text for text in rig.Sent()[before:]), rig.Sent()


def test_a_camera_that_is_back_in_the_same_moment_is_said_to_be(monkeypatch, tmp_path):
	# Camera1's other problem ends at the very check at which the group's last one does: then nothing is wrong with it any more
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR)
	unplug, back = plugs(rig)
	rig.Run(60)
	rig.Run(30, cameras=[0])
	rig.Run(120, cameras=[0, 1])
	unplug(1)
	rig.Run(60, cameras=[0])
	back(1)
	rig.Run(2)
	last, = (text for text in rig.Sent() if "Camera2: frames again" in text)
	assert "Camera1: frames again" in last and "nothing now" not in last and not rig.watch.Open()


@pytest.mark.parametrize("first, then", [("frames", "plug"), ("plug", "frames")], ids=["unplugged, after it had none", "without frames, after it was back"])
def test_a_camera_with_another_problem_by_then_is_not_said_to_record_when_the_group_ends(monkeypatch, tmp_path, first, then):
	# Camera1's frames were back, and its plug came out as somebody saw to the hub: the message said "Camera1: frames again"
	rig, back = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR), [0, 0, 0]

	def plug(c, state):
		back[c] += state == status.GRABBING
		rig.rows[c].Reconnected(back[c], 0)
		rig.rows[c].State(state)
	rig.Run(60)
	if first == "plug":
		plug(1, status.LOST), plug(2, status.LOST)
	rig.Run(60, cameras=[0]) # the hub takes both
	assert "2 cameras at once: " in rig.Sent()[-1]
	if first == "plug":
		plug(1, status.GRABBING)
	rig.Run(300, cameras=[0, 1])
	if then == "plug":
		plug(1, status.LOST)
	rig.Run(60, cameras=[0])
	if first == "plug":
		plug(2, status.GRABBING)
	rig.Run(60, cameras=[0, 2])
	last, = (text for text in rig.Sent() if "resolved" in text and "Camera2: " in text)
	assert "Camera1: was over, but it records nothing now (see its own message)" in last
	assert "Camera2: " + ("back" if first == "plug" else "frames again") in last
	assert list(critical(rig)) == ["Camera1/ended" if then == "plug" else "Camera1/no-frames"]


@pytest.mark.parametrize("beside", [RATCAM, FREE], ids=["a RatCam", "a free-running camera"])
def test_waiting_for_an_external_trigger_beside_a_camera_that_free_runs(monkeypatch, tmp_path, beside):
	# Its frames were taken for the trigger's: after 10 s of waiting, every camera on the trigger was critical
	rig = made(monkeypatch, tmp_path, beside, FLIR, FLIR)
	rig.Run(watch.EXTERNAL_WAIT_S - 10, cameras=[0])
	assert not rig.watch.Open() and len(rig.Sent()) == 1
	rig.Run(20, cameras=[0])
	assert rig.Sent()[1:] == [":large_orange_circle: *Test rig*: No frame yet from a camera on the trigger, 10 min after "
		"campy started waiting for the external trigger: is it running?"]
	rig.Run(20)
	assert rig.Sent()[-1].endswith(": The first frames came") and not rig.watch.Open()


def test_a_ratcam_says_nothing_of_the_arduino_either(monkeypatch, tmp_path):
	rig = made(monkeypatch, tmp_path, RATCAM, FLIR, FLIR, systems=None)
	rig.Run(12, cameras=[0])
	assert critical(rig) == {"trigger/first": "No camera on the trigger has had a frame 12 s after the trigger Arduino on COM3 "
		"started."}


def test_a_camera_on_the_trigger_that_is_dead_beside_a_ratcam_is_named(monkeypatch, tmp_path):
	rig = made(monkeypatch, tmp_path, RATCAM, FLIR, FLIR)
	rig.Run(60, cameras=[0])
	rig.Run(12, cameras=[0, 1])
	assert critical(rig) == {"Camera2/no-frames": "Camera2: no frame yet, 10 s after the others' first"}


@pytest.mark.parametrize("trigger", ["waited for", "running"])
def test_a_ratcam_without_a_first_frame_is_said_whatever_the_trigger_does(monkeypatch, tmp_path, trigger):
	rig = made(monkeypatch, tmp_path, RATCAM, FLIR, FLIR)
	rig.Run(12, cameras=[1, 2] if trigger == "running" else [])
	assert critical(rig) == {"Camera0/no-frames": "Camera0: no frame yet, 12 s after the recording started. It free-runs, with "
		"no trigger, so its frames should have come at once."}


def test_where_every_camera_free_runs_a_ratcams_frames_count(monkeypatch, tmp_path):
	# No trigger to wait for: the RatCam has frames, so "No camera has had a frame" is wrong, and the others are named
	rig = made(monkeypatch, tmp_path, RATCAM, FREE, FREE)
	rig.Run(12, cameras=[0])
	assert critical(rig) == {"Camera{}/no-frames".format(c): "Camera{}: no frame yet, 10 s after the others' first".format(c) for
		c in (1, 2)}


def test_a_camera_that_did_not_start_makes_no_other_late(monkeypatch, tmp_path):
	# One camera failed to start, and the external trigger isn't running yet: the others only wait
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR)
	rig.rows[0].State(status.NOT_STARTED)
	rig.Run(60, cameras=[])
	assert list(critical(rig)) == ["Camera0/ended"]


# ------------------------------------------------------------------ dead once the trigger is back

def test_a_camera_without_frames_once_the_trigger_is_back_is_named(monkeypatch, tmp_path):
	# The alert went on saying that no camera had frames, for the rest of the recording
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR)
	rig.Run(20)
	rig.Run(16, cameras=[])
	assert list(critical(rig)) == ["trigger/stopped"]
	rig.Run(watch.EVERY_S + 8, cameras=[0, 2]) # it gets as long as any camera from the others' first
	assert list(critical(rig)) == ["trigger/stopped"]
	rig.Run(watch.EVERY_S, cameras=[0, 2])
	assert critical(rig) == {"Camera1/no-frames": "Camera1: no frame for 28 s, since frame 600"}
	assert rig.Sent()[-2].endswith(": Frames again, but none from Camera1") and rig.Sent()[-1].endswith(
		"Camera1: no frame for 28 s, since frame 600")
	rig.Run(watch.EVERY_S)
	assert not critical(rig) and rig.Sent()[-1].endswith("Camera1: frames again (frame 660)")


@pytest.mark.parametrize("died", ["with the trigger", "while it ran"])
def test_the_trigger_stopping_again_beside_a_dead_camera_blames_no_other(monkeypatch, tmp_path, died):
	# The dead camera's last frame is long before the others', so they no longer "stopped together": each was critical itself
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR)
	rig.Run(20)
	if died == "with the trigger":
		rig.Run(16, cameras=[])
	rig.Run(30, cameras=[0, 2])
	assert list(critical(rig)) == ["Camera1/no-frames"]
	for _ in range(2):
		rig.Run(16, cameras=[])
		assert sorted(critical(rig)) == ["Camera1/no-frames", "trigger/stopped"]
		assert "No camera has had a frame for 16 s: the other 2 stopped together, so the trigger has stopped" in critical(rig)[
			"trigger/stopped"]
		rig.Run(watch.EVERY_S, cameras=[0, 2])
		assert list(critical(rig)) == ["Camera1/no-frames"] # over at once: only the dead one is still without frames
		rig.Run(20, cameras=[0, 2])
	assert {k for k, _, _ in alerts(rig)} == {"Camera1/no-frames", "trigger/stopped"}


@pytest.mark.parametrize("cams, gone", [((FLIR, FLIR), "dead"), ((FLIR, FLIR, FLIR), "dead"), ((FLIR, FLIR), "no first frame"),
	((FLIR, FLIR), "unplugged"), ((FLIR, FLIR, FREE), "dead")], ids=["2", "3", "2, one never had a frame", "2, one unplugged",
	"2 and a free-running one, dead too"])
def test_the_trigger_stopping_with_one_camera_left_is_not_said_as_that_cameras(monkeypatch, tmp_path, cams, gone):
	# Nothing can tell the trigger's stop from the camera's then, and the alert says so
	rig = made(monkeypatch, tmp_path, *cams)
	rig.Run(20, cameras=[0] if gone == "no first frame" else None)
	if gone == "unplugged":
		for row in rig.rows[1:]:
			row.State(status.LOST)
	rig.Run(30, cameras=[0])
	before = set(critical(rig))
	assert len(before) == len(cams) - 1 and not any(key.startswith("Camera0/") for key in before)
	rig.Run(16, cameras=[])
	assert set(critical(rig)) == before | {"trigger/stopped"}
	assert critical(rig)["trigger/stopped"] == "No camera has had a frame for 16 s: Camera0, the last one with frames, has " \
		"stopped too. The trigger has stopped (an external trigger: is it still running?), or that camera has."
	rig.Run(watch.EVERY_S, cameras=[0])
	assert set(critical(rig)) == before


def test_a_free_running_camera_left_alone_is_said_by_its_name(monkeypatch, tmp_path):
	# A trigger's stop has nothing to do with it
	rig = made(monkeypatch, tmp_path, RATCAM, FLIR, FLIR)
	rig.Run(20)
	rig.Run(16, cameras=[0])
	rig.Run(16, cameras=[])
	assert sorted(critical(rig)) == ["Camera0/no-frames", "Camera1/no-frames", "Camera2/no-frames"]


def test_the_last_of_several_free_running_cameras_is_said_by_its_name_too(monkeypatch, tmp_path):
	rig = made(monkeypatch, tmp_path, FREE, FREE)
	rig.Run(20)
	rig.Run(30, cameras=[0])
	rig.Run(16, cameras=[])
	assert sorted(critical(rig)) == ["Camera0/no-frames", "Camera1/no-frames"]


def test_a_ratcams_frames_are_no_frames_again_from_the_trigger(monkeypatch, tmp_path):
	# Every camera stopped; the RatCam is back for good, the trigger for 6 s only, and Camera2 never
	rig = made(monkeypatch, tmp_path, RATCAM, FLIR, FLIR)
	rig.Run(20)
	rig.Run(16, cameras=[])
	rig.Run(6, cameras=[0, 1])
	rig.Run(20, cameras=[0])
	assert sorted(critical(rig)) == ["Camera2/no-frames", "trigger/stopped"]
	assert [event for key, event, _ in alerts(rig) if key == "trigger/stopped"] == ["problem"]


def test_the_only_camera_of_a_recording_is_said_as_before(monkeypatch, tmp_path):
	rig = made(monkeypatch, tmp_path, FLIR)
	rig.Run(20)
	rig.Run(12, cameras=[])
	assert critical(rig) == {"Camera0/no-frames": "Camera0: no frame for 12 s, since frame 600"}


@pytest.mark.parametrize("ran_s", [1, 2, 4, 6, 8, 12])
def test_a_trigger_that_comes_back_for_a_moment_names_only_the_dead_camera(monkeypatch, tmp_path, ran_s):
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR)
	rig.Run(20)
	rig.Run(16, cameras=[])
	rig.Run(ran_s, cameras=[0, 2])
	rig.Run(40, cameras=[])
	assert sorted(critical(rig)) == ["Camera1/no-frames", "trigger/stopped"]
	assert {k for k, _, _ in alerts(rig)} == {"Camera1/no-frames", "trigger/stopped"}
	# No "Frames again" while none come: said to be over only if it ran for as long as Camera1 was given
	events = [event for key, event, _ in alerts(rig) if key == "trigger/stopped"]
	assert events == (["problem"] if ran_s < 10 else ["problem", "resolved", "problem"])


def test_a_camera_that_dies_just_after_the_trigger_is_back_is_named(monkeypatch, tmp_path):
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR)
	rig.Run(20)
	rig.Run(16, cameras=[])
	rig.Run(1)
	rig.Run(20, cameras=[0, 2])
	assert list(critical(rig)) == ["Camera1/no-frames"]


def test_a_camera_that_dies_just_after_the_trigger_is_back_is_named_beside_a_dead_one(monkeypatch, tmp_path):
	# Camera1 never comes back; Camera2 does for a second, and its last frame is then as old as the trigger's return
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR)
	rig.Run(20)
	rig.Run(16, cameras=[])
	rig.Run(1, cameras=[0, 2])
	rig.Run(20, cameras=[0])
	assert sorted(critical(rig)) == ["Camera1/no-frames", "Camera2/no-frames"]


def test_cameras_back_one_after_the_other_name_none(monkeypatch, tmp_path):
	# Twice, so that the second return isn't timed from the first
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR)
	for _ in range(2):
		rig.Run(20)
		rig.Run(16, cameras=[])
		rig.Run(watch.EVERY_S * 2, cameras=[0])
		rig.Run(watch.EVERY_S * 2, cameras=[0, 2])
		rig.Run(watch.EVERY_S * 2)
		assert not rig.watch.Open()
	assert {k for k, _, _ in alerts(rig)} == {"trigger/stopped"}


def test_a_ratcam_back_first_does_not_say_that_the_trigger_is(monkeypatch, tmp_path):
	# Every camera stopped at once (their USB, say), and only the RatCam is back: the others may still wait for the trigger
	rig = made(monkeypatch, tmp_path, RATCAM, FLIR, FLIR)
	rig.Run(20)
	rig.Run(16, cameras=[])
	rig.Run(30, cameras=[0])
	assert list(critical(rig)) == ["trigger/stopped"]


# ------------------------------------------------------------------ the card

def test_frames_lost_while_a_camera_was_unplugged_are_on_the_card(tmp_path):
	# Its totals say framesWhileGone, which was never read: "every frame saved"
	folder = str(tmp_path)
	closed(folder, "Camera0", 10800)
	closed(folder, "Camera1", 9693, framesWhileGone=1107, secondsGone=18.45, cameraReconnects=[[1632, 2740, 18.45, 45.7]])
	s = endsummary.Summary(folder)
	assert s["level"] == "bad" and texts(s) == ["1 of 2 cameras lost frames while unplugged, before being plugged back in: "
		"Camera1 1,107 in 18 s"]


def test_a_camera_unplugged_while_the_trigger_paused_lost_no_frame(tmp_path):
	folder = str(tmp_path)
	closed(folder, "Camera0", 600, framesWhileGone=0, secondsGone=4.2, cameraReconnects=[[300, 301, 4.2, 0.0]])
	assert texts(endsummary.Summary(folder)) == ["Camera0: every frame saved (600 frames)"]


def end_line(folder, name, grabbed, held, error=None, gone=0, dropped=0):
	# A camera whose totals couldn't be written, and campy-acquire's own end line for it
	metadata(folder, name)
	data = {"framesGrabbed": grabbed, "framesDropped": dropped, "firstStamp": 0.0, "lastGrabStamp": (grabbed + gone) / 60}
	if gone:
		data.update(reconnects=[[9, 10 + gone, gone / 60, 0.0]], secondsGone=gone / 60, framesWhileGone=gone)
	recording = unicam.Recording()
	recording.videoError = error
	os.makedirs(os.path.join(folder, "logs"), exist_ok=True)
	with open(os.path.join(folder, "logs", "campy-acquire.log"), "a", encoding="utf-8") as f:
		f.write("[acquire] " + unicam.EndLine(name, data, held, recording) + "\n")


def test_a_camera_that_came_back_without_its_totals_did_not_save_every_frame(tmp_path):
	folder = str(tmp_path)
	end_line(folder, "Camera0", 2655, 2655, gone=630)
	s = endsummary.Summary(folder)
	assert s["level"] == "bad" and texts(s) == ["1 of 1 camera lost frames while unplugged, before being plugged back in: "
		"Camera0 630 in 10 s", UNTOLD.format("Camera0")]


@pytest.mark.parametrize("held, dropped, said", [
	(2784, 0, ["Camera0: its ffmpeg stopped, and 501 of its 3,285 frames came after that, so they are not in its video"]),
	(3285, 0, ["Camera0: its ffmpeg stopped"]),
	(3273, 12, ["1 of 1 camera dropped frames: Camera0 12 of 3,285 (the video encoder fell more than 5 s behind: "
		"writeQueueMaxSec)", "Camera0: its ffmpeg stopped"])], ids=["frames after it", "none after it", "dropped before it"])
def test_a_camera_whose_ffmpeg_stopped_without_its_totals_did_not_save_every_frame(tmp_path, held, dropped, said):
	folder = str(tmp_path)
	end_line(folder, "Camera0", 3285, held, error="its ffmpeg exited with code 1", dropped=dropped)
	s = endsummary.Summary(folder)
	assert s["level"] == "bad" and texts(s) == said + [UNTOLD.format("Camera0")]


@pytest.mark.parametrize("level", [None, notify.CRITICAL], ids=["no channel", "a channel for critical ones only"])
def test_a_resolved_alert_that_no_channel_took_is_not_still_open(monkeypatch, tmp_path, level):
	# Its opening was in alerts.log, its resolution not
	rig = made(monkeypatch, tmp_path, FLIR, FLIR, FLIR)
	rig.channel.min = level
	if level is None:
		rig.notifier.channels = []
	rig.Run(20)
	for c in range(3):
		rig.Pause(c, 45) # the trigger pauses: a warning
	rig.Run(20)
	assert "trigger/paused" in rig.watch.Open()
	if level is None:
		rig.Run(12, cameras=[0, 2]) # Camera1 has no frames for 12 s: critical
	rig.Run(watch.MISSED_CLEAR_S + 10)
	assert not rig.watch.Open() and not rig.Sent()[1:]
	events = [(key, event) for key, event, _ in alerts(rig)]
	assert events.count(("trigger/paused", "resolved")) == 1
	lines = [text for _, text in endsummary.AlertLines(rig.watch.folder)]
	assert not any("still open" in text for text in lines), lines
	assert len(lines) == (1 if level is None else 0) and all(", resolved at " in text for text in lines)


def test_an_alert_first_sent_when_it_became_worse_is_said_to_be_over(monkeypatch, tmp_path):
	# A channel for critical alerts only got "worse: ..." and never that it was over, nor did alerts.log
	sent = []
	channel = types.SimpleNamespace(name="phone", min=notify.CRITICAL, Send=lambda text: sent.append(text) or ["D1", "1"],
		Update=lambda handle, text: None)
	n = notify.Notifier("rig", channels=[channel], background=False, say=lambda t: None)
	n.Problem("Camera0/queue", "Camera0: 3 s of frames waiting", notify.WARNING)
	assert not sent
	n.Problem("Camera0/queue", "Camera0: 9 s of frames waiting", notify.CRITICAL)
	n.Resolved("Camera0/queue", "Camera0: caught up")
	assert [text.split("*: ", 1)[1] for text in sent] == ["worse: Camera0: 9 s of frames waiting",
		"resolved, after 0 s: Camera0: caught up"]


# ------------------------------------------------------------------ any order of stops and deaths

@settings(suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(wait_s=st.integers(0, 40), runs=st.lists(st.tuples(st.integers(1, 30), st.integers(1, 30)), min_size=1, max_size=5),
	deaths=st.lists(st.integers(0, 150), max_size=3), good=st.integers(1, 2), ratcam=st.booleans())
def test_only_dead_cameras_are_ever_named_and_every_dead_one_is(monkeypatch, tmp_path_factory, wait_s, runs, deaths, good,
		ratcam):
	# The external trigger starts after wait_s, then runs and stops for these seconds in turn, and runs on; the first cameras
	# never miss a frame, and the others die at these seconds. (One alone on the trigger from the start can't tell a stop
	# from its own.) A RatCam beside them counts for the first frames only: when the trigger stops while it goes on, each camera
	# on the trigger is said to have no frames (as before)
	runs, good = runs[:1] if ratcam else runs, good if deaths else 2
	rig = made(monkeypatch, tmp_path_factory.mktemp("rig"), *[FLIR] * (good + len(deaths)), *[RATCAM] * ratcam,
		alertExternalWaitSec="None")
	on = [False] * wait_s
	for ran, stopped in runs:
		on += [True] * ran + [False] * stopped * (not ratcam)
	on += [True] * 40
	named = set()
	for second, runs_now in enumerate(on):
		rig.clock.now += 1
		alive = list(range(good)) + [c + good for c, at in enumerate(deaths) if second < at]
		for c in (alive if runs_now else []) + [len(rig.names) - 1] * ratcam:
			rig.Frame(c, 30)
		if second % 2:
			rig.watch.Check()
			named |= {key for key in rig.watch.Open() if key.endswith("/no-frames")}
	dead = {"Camera{}/no-frames".format(c + good) for c, at in enumerate(deaths) if at < len(on) - 15}
	assert dead <= {k for k in rig.watch.Open() if k.endswith("/no-frames")}, "a dead camera isn't named"
	assert not named & {"Camera{}/no-frames".format(c) for c in range(good)}, "a good camera is said to have no frames"
	assert "trigger/stopped" not in rig.watch.Open() and "trigger/first" not in rig.watch.Open()
