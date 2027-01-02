"""
Four faults that a red team found in campy's recording watch and the After the recording card, sorted on 28 December
2026: a camera that ended just after two others was named in no message (campy/watch.py, campy/notify.py); a file that
another program held for a moment made a good camera "stopped without closing" for good, and its recording's steps skipped
(campy/endsummary.py, campy/post.py); a critical alert's time was its last reminder's; and recording.json said "recording"
for good when its last write was refused once.
Made-up cameras, on simulated time. Files are held as Windows does it: an error on opening or replacing them.
"""

import builtins
import errno
import json
import os
import types

import pytest

from campy import configurator, endsummary, notify, post, session, status, watch
from campy.cameras import unicam

from test_endsummary import UNTOLD, closed, texts
from test_watch import Rig

NAMES = ["Camera{}".format(c) for c in range(8)]


# ------------------------------------------------------------------ a camera that joins the others' message

def lose(rig, *cameras):
	for c in cameras:
		rig.rows[c].State(status.LOST)


def back(rig, c):
	# As unicam does when a camera rejoins (cameraReconnect)
	rig.times = getattr(rig, "times", {})
	rig.times[c] = rig.times.get(c, 0) + 1
	rig.rows[c].Reconnected(rig.times[c], 0)
	rig.rows[c].State(status.GRABBING)
	rig.Frame(c)


def logged(rig, *events):
	with open(os.path.join(rig.watch.folder, "alerts.log"), encoding="utf-8") as f:
		return [e for e in map(json.loads, f) if e["event"] in events and e["key"]]


def firsts(rig):
	# Each message after the start's, its first line without the rig's name
	return [t.split("*Test rig*: ", 1)[1].split("\n")[0] for t in rig.Sent()[1:]]


KINDS = pytest.mark.parametrize("make, says", [("basler", "Its recording has ended there"), ("flir", "campy waits for it")],
	ids=["ended for good", "waited for (cameraReconnect)"])


@KINDS
@pytest.mark.parametrize("after", [2, 4, 6])
def test_a_camera_lost_just_after_two_others_is_named(monkeypatch, tmp_path, make, says, after):
	rig = Rig(monkeypatch, tmp_path, names=NAMES[:4], cameraMake=make).Start()
	rig.Run(20)
	lose(rig, 0, 1)
	rig.Run(after, cameras=[2, 3])
	lose(rig, 2)
	rig.Run(3600, cameras=[3])
	assert len(rig.Sent()) == 3 and firsts(rig)[0] == "2 cameras at once: their recordings have ended."
	late = rig.Sent()[2]
	assert "Camera2: the camera is gone" in late and says in late
	assert ("also Camera2: 3 cameras at once: " in late) == (after <= watch.GROUP_S), late
	assert late.startswith(":red_circle: ")
	assert any(e["state"] == "open" and "Camera2: the camera is gone" in e["text"] for e in
		logged(rig, "problem", "joined")) # in alerts.log too
	# The card made from that log: the group's time is its first camera's, and the words are the last message's
	alerts, _ = endsummary.Alerts(rig.watch.folder)
	group = next(a for a in alerts if "3 cameras at once" in a["text"] or "2 cameras at once" in a["text"])
	assert group["at"] == logged(rig, "problem")[0]["time"] and group["critical"] and group["state"] == "open"
	assert endsummary.First(group["text"]) == "{} cameras at once: their recordings have ended.".format(3 if after <=
		watch.GROUP_S else 2)


@KINDS
def test_cameras_lost_one_after_another_are_each_named_without_a_flood(monkeypatch, tmp_path, make, says):
	# A USB hub that takes 8 cameras with it, two and then one at each check (2 s)
	rig = Rig(monkeypatch, tmp_path, names=NAMES, cameraMake=make).Start()
	rig.Run(20)
	lose(rig, 0, 1)
	for c in range(2, 8):
		rig.Run(2, cameras=range(c, 8))
		lose(rig, c)
	rig.Run(3600, cameras=[])
	sent = [t for t in rig.Sent() if "the camera is gone" in t]
	for name in NAMES:
		assert any("- {}: the camera is gone".format(name) in t or "*: {}: the camera is gone".format(name) in t for t in
			sent), (name, sent)
	assert len(sent) == 6 # the two; the two that joined them, in one; and one each for the four after
	assert "*: also Camera2, Camera3: 4 cameras at once: " in sent[1] or "*: also Camera2, Camera3: 4 cameras at once: " in sent[2]


def test_two_that_join_at_one_check_are_one_message(monkeypatch, tmp_path):
	rig = Rig(monkeypatch, tmp_path, names=NAMES[:5]).Start()
	rig.Run(20)
	lose(rig, 1, 4)
	rig.Run(2, cameras=[0, 2, 3])
	lose(rig, 0, 2)
	rig.Run(600, cameras=[3])
	assert firsts(rig) == ["2 cameras at once: their recordings have ended.",
		"also Camera0, Camera2: 4 cameras at once: their recordings have ended."]


def test_a_camera_back_while_its_group_is_open(monkeypatch, tmp_path):
	# Camera0 is plugged back in as Camera2 goes, and goes again once the message about Camera2 has gone, which says
	# that Camera0 is back
	rig = Rig(monkeypatch, tmp_path, names=NAMES[:4], cameraMake="flir").Start()
	rig.Run(20)
	lose(rig, 0, 1)
	rig.Run(2, cameras=[2, 3])
	back(rig, 0)
	lose(rig, 2)
	rig.Run(6, cameras=[0, 3])
	assert firsts(rig)[1:] == ["also Camera2: 3 cameras at once: their recordings have ended."]
	assert [line[:43] for line in rig.Sent()[-1].split("\n")[1:]] == ["- Camera1: the camera is gone (unplugged, o",
		"- Camera2: the camera is gone (unplugged, o", "- Over already: Camera0: back, plugged in a"]
	lose(rig, 0)
	rig.Run(30, cameras=[3])
	assert len(rig.Sent()) == 4 and firsts(rig)[2].startswith("Camera0: the camera is gone")
	for c in range(3):
		back(rig, c)
	rig.Run(10)
	assert rig.watch.groups == [] and rig.notifier.Open() == []
	over = [t.split("resolved, after ")[1].split("\n") for t in rig.Sent()[4:]]
	assert sorted(len(t) for t in over) == [1, 4] # Camera0's own, and the group's
	(group,) = [t for t in over if len(t) == 4]
	assert group[0].endswith(": 3 cameras:") and sorted(line.split(":")[0] for line in group[1:]) == ["- Camera0", "- Camera1",
		"- Camera2"]


def test_a_camera_back_and_gone_again_as_another_joins(monkeypatch, tmp_path):
	# All within the group's 5 s: one more message, with every camera that is gone; and each is over once in the last one
	rig = Rig(monkeypatch, tmp_path, names=NAMES[:4], cameraMake="flir").Start()
	rig.Run(20)
	lose(rig, 0, 1)
	rig.Run(2, cameras=[2, 3])
	back(rig, 0)
	lose(rig, 2)
	rig.Run(2, cameras=[0, 3])
	lose(rig, 0)
	rig.Run(30, cameras=[3])
	assert firsts(rig)[1:] == ["also Camera2: 3 cameras at once: their recordings have ended."]
	assert [line.split(":")[0] for line in rig.Sent()[-1].split("\n")[1:]] == ["- Camera0", "- Camera1", "- Camera2"]
	for c in range(3):
		back(rig, c)
	rig.Run(10)
	assert len(rig.Sent()) == 4 and [line.split(":")[0] for line in sorted(rig.Sent()[-1].split("\n")[1:])] == [
		"- Camera0", "- Camera1", "- Camera2"] and ": 3 cameras:\n" in rig.Sent()[-1]


def test_a_camera_that_joins_and_is_back_before_the_message_goes_is_named(monkeypatch, tmp_path):
	# Found by the architect's review: gone from the group by the time its message went, it was in none
	rig = Rig(monkeypatch, tmp_path, names=NAMES[:4], cameraMake="flir").Start()
	rig.Run(20)
	lose(rig, 0, 1)
	rig.Run(2, cameras=[2, 3])
	lose(rig, 2)
	rig.Run(2, cameras=[3])
	back(rig, 2)
	rig.Run(3600, cameras=[2, 3])
	assert firsts(rig)[1:] == ["also Camera2: 3 cameras at once: their recordings have ended."]
	assert rig.Sent()[-1].split("\n")[-1].startswith("- Over already: Camera2: back, plugged in again: recording again")
	assert "also Camera2" in logged(rig, "joined")[0]["text"]
	assert sorted(p["key"] for p in rig.watch.Status("recording")["open"]) == ["Camera0/ended", "Camera1/ended"]


def test_a_camera_that_joins_as_the_recording_ends_is_named(monkeypatch, tmp_path):
	# The recording ends within the group's 5 s: said then, not left waiting
	rig = Rig(monkeypatch, tmp_path, names=NAMES[:4]).Start()
	rig.Run(20)
	lose(rig, 0, 1)
	rig.Run(2, cameras=[2, 3])
	lose(rig, 2)
	rig.Run(2, cameras=[3])
	assert len(rig.Sent()) == 2
	rig.watch.Stop({})
	assert "also Camera2: 3 cameras at once: " in rig.Sent()[2] and "also Camera2" in logged(rig, "joined")[0]["text"]


def test_a_camera_back_and_gone_again_with_nothing_said_between_is_not_said_twice(monkeypatch, tmp_path):
	# A loose plug: the last message says it is gone, and it is
	rig = Rig(monkeypatch, tmp_path, names=NAMES[:3], cameraMake="flir").Start()
	rig.Run(20)
	lose(rig, 0, 1)
	rig.Run(2, cameras=[2])
	back(rig, 0)
	rig.Run(2, cameras=[0, 2])
	lose(rig, 0)
	rig.Run(60, cameras=[2])
	assert firsts(rig) == ["2 cameras at once: their recordings have ended."]


@pytest.mark.parametrize("severity", [notify.WARNING, notify.CRITICAL])
def test_a_late_camera_of_another_kind_is_named(monkeypatch, tmp_path, severity):
	# Frames waiting for ffmpeg: a warning that a third camera joined was named 30 min later, by the reminder
	rig = Rig(monkeypatch, tmp_path, names=NAMES[:4], writeQueueMaxSec="None").Start()
	rig.Run(20)
	waits = int(30 * (watch.STALL_UNBOUNDED_S[severity == notify.CRITICAL] + 2))
	held = []
	for c in (0, 1, 2):
		held.append(c)
		if c == 0:
			continue
		for _ in range(2):
			rig.clock.now += 1
			for k in range(4):
				rig.Frame(k, 30, queued=waits if k in held else 0)
		rig.watch.Check()
	rig.clock.now += 4
	rig.watch.Check()
	assert [t.split(". ")[0] for t in firsts(rig)] == ["2 cameras at once: frames waiting for ffmpeg",
		"also Camera2: 3 cameras at once: frames waiting for ffmpeg"]


def notifier():
	clock, sent = types.SimpleNamespace(now=1000.0), []
	channel = types.SimpleNamespace(name="capture", min=notify.INFO, Send=lambda text: sent.append(text) or ["D1", "1"],
		Update=lambda handle, text: None)
	return clock, sent, notify.Notifier("Rig", channels=[channel], clock=lambda: clock.now, background=False, say=lambda t: None)


def test_other_cameras_in_a_problem_that_comes_and_goes_are_named_once(monkeypatch):
	# Two cameras come and go: one message says so, then none. Two others in the same alert are still said, once
	clock, sent, n = notifier()

	def once(*names):
		n.Problem("cameras/ended", "gone: " + " ".join(names), notify.CRITICAL, remind=False, names=names)
		clock.now += 20
		n.Resolved("cameras/ended")
		clock.now += 20
	for _ in range(6):
		once("A", "B")
	assert len([t for t in sent if "keeps coming and going" in t]) == 1
	before = len(sent)
	for _ in range(4):
		once("C", "D")
		once("A", "B")
	assert [t.split("*Rig*: ", 1)[1] for t in sent[before:]] == ["also C, D: gone: C D"]


def test_a_worse_message_names_the_camera_that_joined(monkeypatch):
	clock, sent, n = notifier()
	n.Problem("cameras/drops", "A B", notify.WARNING, names=["A", "B"])
	n.Problem("cameras/drops", "A B C", notify.CRITICAL, names=["A", "B", "C"])
	n.Problem("cameras/drops", "A B C", notify.CRITICAL, names=["A", "B", "C"])
	assert [t.split("*Rig*: ")[1] for t in sent] == ["A B", "worse: A B C"]


# ------------------------------------------------------------------ files another program holds for a moment

class Held:
	"""Opening this file fails, as Windows does it while another program holds it: `times` times, or until let go."""

	def __init__(self, monkeypatch, path, times=None):
		self.path, self.times, self.tried, self.real = os.path.abspath(path), times, 0, builtins.open
		self.error = PermissionError(errno.EACCES, "Permission denied", path)
		monkeypatch.setattr(builtins, "open", self)

	def __call__(self, file, *args, **kwargs):
		if isinstance(file, (str, os.PathLike)) and os.path.abspath(os.fspath(file)) == self.path and (self.times is None or
				self.tried < self.times):
			self.tried += 1
			raise self.error
		return self.real(file, *args, **kwargs)

	def LetGo(self):
		self.times = 0


def saved(folder, name, **totals):
	# metadata.csv as campy's cameras write it
	params = dict(configurator.DefaultParams(), cameraName=name, videoFolder=folder, frameRate=60)
	unicam.WriteMetadata(dict(params, **dict({"totalFrames": 3285, "framesWritten": 3285, "framesDropped": 0}, **totals)))


@pytest.fixture
def folder(tmp_path):
	folder = str(tmp_path / "2026-12-28_10-00-00")
	for name in NAMES[:3]:
		saved(folder, name)
	return folder


@pytest.fixture
def slept(monkeypatch):
	# post's and the watch's waits, on no clock at all: how long they were in all
	waits = []
	monkeypatch.setattr(post.time, "sleep", waits.append)
	return waits


@pytest.mark.parametrize("totals", [{}, {"framesDropped": 12, "framesWritten": 3273}], ids=["good", "dropped frames"])
def test_the_card_reads_a_held_metadata_again(folder, monkeypatch, totals):
	saved(folder, "Camera1", **totals)
	right = endsummary.Summary(folder)
	assert right["level"] == ("bad" if totals else "ok")
	cache = endsummary.Cache()
	held = Held(monkeypatch, os.path.join(folder, "Camera1", "metadata.csv"))
	for _ in range(3): # the page asks every second
		card = cache.Get(folder)
		assert texts(card) == ["Camera1: metadata.csv can't be read just now (Permission denied): what went wrong may be "
			"missing here"] and card["level"] == "warn"
	held.LetGo()
	assert cache.Get(folder) == right
	assert cache.Get(folder) is cache.Get(folder) # and then only when a file changes


def test_a_held_metadata_leaves_what_the_log_says(folder, monkeypatch):
	os.makedirs(os.path.join(folder, "logs"))
	with open(os.path.join(folder, endsummary.ACQUIRE_LOG), "w") as f:
		f.write("[acquire] Camera1 grabbed 3,285 frames at 60 fps; its video holds 2,784 (501 dropped).\n")
	Held(monkeypatch, os.path.join(folder, "Camera1", "metadata.csv"))
	said = texts(endsummary.Summary(folder))
	assert said[0].startswith("1 of 3 cameras dropped frames: Camera1 501 of 3,285") and len(said) == 2
	assert said[1].startswith("Camera1: metadata.csv can't be read just now")


def test_the_card_reads_a_held_log_and_launcher_again(tmp_path, monkeypatch):
	# The other files the card is made from: the end line of a camera without totals, and a recording with Video off
	one = str(tmp_path / "one")
	params = dict(configurator.DefaultParams(), cameraName="Camera0", videoFolder=one)
	unicam.WriteMetadata(params) # as the camera opened: no totals
	os.makedirs(os.path.join(one, "logs"))
	with open(os.path.join(one, endsummary.ACQUIRE_LOG), "w") as f:
		f.write("[acquire] Camera0 saved 3285 frames at 60 fps.\n")
	two = tmp_path / "two"
	two.mkdir()
	(two / "launcher.json").write_text(json.dumps({"video": False, "no_video_end": {"clean": True, "text": "Video off"}}))
	for where, name, level, said in ((one, endsummary.ACQUIRE_LOG, "bad", UNTOLD.format("Camera0")), (str(two), "launcher.json",
			"ok", "Video off")):
		right, cache = endsummary.Summary(where), endsummary.Cache()
		assert right["level"] == level and texts(right) == [said]
		held = Held(monkeypatch, os.path.join(where, name))
		card = cache.Get(where)
		assert card["level"] == "warn" and "{} can't be read just now".format(name) in texts(card)[0], card
		held.LetGo()
		assert cache.Get(where) == right


def test_a_camera_that_never_closed_is_still_said(folder):
	params = dict(configurator.DefaultParams(), cameraName="Camera1", videoFolder=folder)
	unicam.WriteMetadata(params)
	assert texts(endsummary.Summary(folder)) == ["Camera1 stopped without closing (no totals in its metadata.csv)"]
	assert post.CleanStop(folder) == (False, "Camera1 stopped without closing (no totals in its metadata.csv)")


@pytest.mark.parametrize("name", [os.path.join("Camera1", "metadata.csv"), "launcher.json"])
def test_the_steps_run_though_a_file_was_held_as_it_ended(folder, monkeypatch, slept, name):
	with open(os.path.join(folder, "launcher.json"), "w") as f:
		json.dump({"parts": {"acquire": {"state": "ended", "exit_code": 0}}}, f)
	held = Held(monkeypatch, os.path.join(folder, name), times=20)
	assert post.CleanStop(folder) == (True, "")
	assert held.tried == 20 and sum(slept) == pytest.approx(2.0)
	held.tried = 0
	results = post.Run(folder, {}, only=["run"], keep_awake=False)
	assert "not a clean stop" not in results["run"][1], results


def test_a_file_held_for_good_is_waited_for_once_and_said(folder, monkeypatch, slept):
	# Every camera's: ~5 s in all, not 5 s each. The recording is not taken for clean, so it is never deleted
	real = post.Metadata

	def Metadata(path):
		raise PermissionError(errno.EACCES, "Permission denied", path)
	monkeypatch.setattr(post, "Metadata", Metadata)
	clean, why = post.CleanStop(folder)
	assert not clean and why.count("can't be read (Permission denied)") == 3 and "stopped without closing" not in why
	assert sum(slept) <= post.REPLACE_TRIES * post.REPLACE_WAIT_S
	monkeypatch.setattr(post, "Metadata", real)
	assert post.Metadata(os.path.join(folder, "Camera9", "metadata.csv")) == {} # none there: no wait, and no error


# ------------------------------------------------------------------ the time of an alert on the card

@pytest.mark.parametrize("then", [None, notify.CRITICAL], ids=["a warning", "critical later"])
def test_an_alert_keeps_the_time_it_began_through_its_reminders(monkeypatch, tmp_path, then):
	clock, sent, n = notifier()
	monkeypatch.setattr(notify, "datetime", types.SimpleNamespace(datetime=types.SimpleNamespace(now=lambda:
		types.SimpleNamespace(astimezone=lambda: types.SimpleNamespace(isoformat=lambda timespec:
		"2026-12-28T{:02d}:{:02d}:{:02d}-05:00".format(*(int(clock.now + 35000) // k % m for k, m in ((3600, 24), (60, 60),
		(1, 60)))))))))
	closed(str(tmp_path), "Camera0", 100)
	n.SetLog(str(tmp_path / "alerts.log"))
	n.Problem("Camera0/queue", "Camera0: behind", notify.WARNING) # 10:00:00
	clock.now += 600
	if then:
		n.Problem("Camera0/queue", "Camera0: far behind", then) # 10:10:00
	for _ in range(400): # reminders at 10:30 and 11:00
		clock.now += 10
		n.Tick()
	assert sum("still, for" in t for t in sent) == 2

	def line():
		(said,) = [t for t in texts(endsummary.Summary(str(tmp_path))) if "Camera0: " in t and "frames" not in t]
		return said
	assert line() == ("Critical at 10:10:00 AM, still open at the end: Camera0: far behind" if then else
		"Warning at 10:00:00 AM, still open at the end: Camera0: behind")
	# Over, and again: the last time it began
	n.Resolved("Camera0/queue")
	clock.now += 890 # 11:31:30
	n.Problem("Camera0/queue", "Camera0: behind again", then or notify.WARNING)
	assert line().endswith(" at 11:31:30 AM, still open at the end: Camera0: behind again"), line()


# ------------------------------------------------------------------ recording.json's last write

class Refused:
	# Windows: os.replace is refused while another program has the file open
	def __init__(self, monkeypatch, times):
		self.left, self.real = times, os.replace
		monkeypatch.setattr(os, "replace", self)

	def __call__(self, src, dst, **k):
		if os.path.basename(os.fspath(dst)) == "recording.json" and self.left > 0:
			self.left -= 1
			raise PermissionError(errno.EACCES, "Access is denied")
		return self.real(src, dst, **k)


@pytest.mark.parametrize("times", [1, 14])
def test_the_recordings_last_state_is_written_though_the_file_was_held(monkeypatch, tmp_path, slept, times):
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "status"))
	rig = Rig(monkeypatch, tmp_path).Start()
	rig.Run(20)
	Refused(monkeypatch, times)
	rig.watch.Stop({"Camera0": ["its ffmpeg stopped"]})
	assert session.WatchState(rig.watch.folder) == "failed" and sum(slept) == pytest.approx(0.2 * times)
	assert not [t for t in rig.said if "could not write" in t]
	# So campy-session, as campy-acquire ends with an error, sends no "was killed, or crashed"
	sent = []
	monkeypatch.setattr(session, "Alert", lambda *a, **k: sent.append(a))
	acquire = types.SimpleNamespace(started=None, code=1, log="campy-acquire.log")
	assert session.Session.AcquireEnded(types.SimpleNamespace(folder=rig.watch.folder), acquire) is False and sent == []


def test_a_last_state_that_is_never_written_is_said_and_holds_nothing_up(monkeypatch, tmp_path, slept):
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "status"))
	rig = Rig(monkeypatch, tmp_path).Start()
	Refused(monkeypatch, 10 ** 9)
	rig.Run(20) # said once as it records: no wait there, which would hold up the checks
	assert slept == [] and len([t for t in rig.said if "could not write" in t]) == 1
	rig.watch.Stop({})
	assert sum(slept) < 3 and "as the recording ended (ended), so it may still say that it records" in rig.said[-1]
	assert "ended after 20 s" in rig.Sent()[-1]
