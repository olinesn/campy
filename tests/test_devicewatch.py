"""
The devices' watch (campy/devicewatch.py): the Pico's and SpikeGLX's alerts
while a panel recording runs, and with the Video switch off the disk, the
start and the end too. Made-up devices here (the Pico's real plan, its status
and SpikeGLX's as Devices.Status gives them); whole sessions from the page
are in tests/test_devices.py.
"""

import json, os, re, types

import pytest

from campy import devicewatch, endsummary, notify, panel, pico, session
from test_avisoft import audio_step, the_devices
from test_session import home # noqa: F401 (a fixture, used by name)
from test_watch import Capture, Clock, Disk

# The short plan of tests/test_devices.py: 2 bouts, the gates rising at 0 s and 6 s of the Pico's session
SHORT = {"TOTAL_BASELINE": 1, "CAMERA_LEAD_IN": 0.5, "STANDARD_STIM_DURATION": 1, "EXTENDED_STIM_DURATION": 3,
	"INTERVAL": 6, "CAMERA_FPS": 20}
STARTED = 1.8e9 # the Pico's session's start, time.time()


class Config:
	def __init__(self, **values):
		self.values = dict({"alertDiskFreeGB": 20, "stopAtFreeGB": 2}, **values)

	def Value(self, key, default=None):
		return self.values.get(key, default)


class Devices:
	"""What the watch reads of campy/devices.py's Devices: the plan, the page's state, Status(), Stop, NeedLeft."""

	def __init__(self, seconds=12, need=None):
		self.pico = pico.Pico(session.Section("pico", {"set": SHORT}, session.SECTIONS["pico"]), fps=20)
		self.sglx = object()
		self.length = seconds
		self.plan = self.pico.Plan(seconds)
		self.settings = {"settings": self.pico.Settings(seconds), "from_page": []}
		self.start_at = None
		self.stop_mode = None
		self.pico_started = None
		self.sglx_started = True
		self.need = need
		self.stops = []
		self.cached_at = 0.0
		self.pico_status = None
		self.sglx_status = {"answers": True, "running": True, "saving": True, "openings": 1}
		self.audio_status = None # RECORDER's, as Devices.WatchAudio leaves it (Status' audio)
		self.audio_still_count, self.audio_still_text = 0, None # its hangs so far, and the last one's text

	def Start(self, at=STARTED):
		self.pico_started = at + 0.5
		self.Pico(state="running", alive=True, session_s=0.0, started=at, bouts=len(self.Gates()), ends_s=None)

	def Gates(self):
		return [t / 1e6 for t, ch, level in self.pico.module.Plan(self.settings["settings"])[2] if ch == 0 and level]

	def Pico(self, **changes):
		self.pico_status = dict(self.pico_status or {}, **changes)

	def Sglx(self, **changes):
		self.sglx_status = dict(self.sglx_status, **changes)

	def Status(self):
		return {"pico": dict(self.pico_status) if self.pico_status else None, "spikeglx": dict(self.sglx_status),
			"audio": dict(self.audio_status) if self.audio_status else None}

	def Audio(self, **changes):
		self.audio_status = dict(self.audio_status or {"state": "recording", "ended": None, "still": None,
			"still_over": None}, **changes)

	def Stop(self, s, mode):
		self.stops.append(mode)
		self.stop_mode = mode

	def NeedLeft(self, cameras):
		return self.need


class Rig:
	def __init__(self, tmp_path, video=False, free=500e9, need=None, **values):
		self.clock = Clock()
		self.channel = Capture()
		self.notifier = notify.Notifier("Test rig", channels=[self.channel], clock=self.clock, background=False,
			say=lambda t: None)
		self.folder = tmp_path / "2026-12-03_10-00-00"
		self.folder.mkdir(parents=True)
		self.devices = Devices(need=need)
		self.disk = Disk(free)
		self.said = []
		self.session = types.SimpleNamespace(folder=str(self.folder), config=Config(**values))
		self.watch = devicewatch.DeviceWatch(self.session, self.devices, video=video, notifier=self.notifier,
			clock=self.clock, disk_usage=self.disk, say=self.said.append,
			openings=lambda folder: self.devices.sglx_status["openings"])

	def Run(self, seconds, every=1.0, at=None):
		# The clock and the Pico's session go on together; a check every second
		for _ in range(int(seconds / every)):
			self.clock.now += every
			if self.devices.pico_status and self.devices.pico_status.get("alive"):
				self.devices.Pico(session_s=self.devices.pico_status["session_s"] + every)
			self.watch.Check()

	def Log(self):
		path = self.folder / devicewatch.LOG
		# Without the lines that say a message went out ("sent to capture"): those have no text of their own
		events = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
		return [e for e in events if e["text"] is not None]

	def Keys(self, event="problem"):
		return [e["key"] for e in self.Log() if e["event"] == event]


@pytest.mark.parametrize("video", [True, False], ids=["video", "video-off"])
def test_the_watch_writes_its_own_log_never_campy_acquires(tmp_path, video):
	# alerts.log is one of campy-acquire's own files (newfiles.RecordingFiles), and the watch starts as campy-acquire
	# does (Session.Record): an alert it wrote there before campy-acquire had checked the folder made campy-acquire stop,
	# "already holds a recording" (tests/test_newfiles.py runs campy-acquire after it). Its own log, then, as
	# campy-watch's alerts-live.log: one writer for each file
	rig = Rig(tmp_path, video=video)
	rig.watch.Start()
	rig.devices.Start()
	rig.devices.Pico(alive=False) # its program gone at once
	rig.Run(2)
	assert sorted(os.listdir(rig.folder)) == ["alerts-devices.log"]
	assert rig.Keys() == ["pico/ended"]
	# Where the page reads it: its Warnings while it records, and its summary once it has ended
	open_, _ = panel.Alerts(str(rig.folder))
	assert [e["key"] for e in open_] == ["pico/ended"]
	(level, text), = endsummary.AlertLines(str(rig.folder))
	assert level == "bad" and "still open at the end: The Pico's program (chronic_control.py) stopped" in text, text


def test_a_session_that_runs_as_planned_is_no_alert(tmp_path):
	rig = Rig(tmp_path)
	rig.watch.Start()
	assert rig.channel.texts[0].startswith(":information_source: *Test rig*: Recording 2026-12-03_10-00-00 started")
	rig.Run(5) # waiting for Start the Pico: nothing to check yet
	rig.devices.Start()
	gates = rig.devices.Gates()
	assert gates == [0.0, 6.0]
	for opened in range(2, 4): # each bout's gate opens a file (the gate check's was the first)
		rig.Run(6)
		rig.devices.Sglx(openings=opened)
	rig.Run(3)
	rig.devices.Pico(state="done", alive=False, done="pulses=0")
	rig.Run(4)
	assert [e for e in rig.Log() if e.get("state")] == [] # no problem opened
	rig.watch.Ended(None, 30)
	notes = [e for e in rig.Log() if e["event"] == "note"]
	assert notes[0]["text"].startswith("Recording 2026-12-03_10-00-00 started, video off: the Pico's 2 bouts over 12 s")
	assert notes[-1]["severity"] == "info" and notes[-1]["text"].splitlines() == [
		"Recording 2026-12-03_10-00-00 (video off) ended after 30 s:", "- The Pico: 2 of 2 bouts",
		"- SpikeGLX: files for 2 of 2 bouts' gates", "- 500.0 GB free on the disk with {}".format(rig.folder)]


def test_the_pause_between_bouts_is_no_alert(tmp_path):
	# A long gap between the gates (the plan's), with SpikeGLX writing nothing: only gates that rose are counted
	rig = Rig(tmp_path)
	rig.watch.Start()
	rig.devices.Start()
	rig.Run(12) # gate 1 at 0 s: its file is due by 10 s
	assert rig.Keys() == ["spikeglx/gate"]
	rig.devices.Sglx(openings=2) # it came late
	rig.Run(2)
	assert rig.Keys("resolved") == ["spikeglx/gate"]
	rig.Run(4) # gate 2 at 6 s: due by 16 s
	assert rig.Keys() == ["spikeglx/gate", "spikeglx/gate"]


def test_a_gate_without_a_file_then_one_with(tmp_path):
	rig = Rig(tmp_path)
	rig.watch.Start()
	rig.devices.Start()
	rig.devices.Sglx(openings=2) # bout 1's
	rig.Run(18) # bout 2's gate (6 s) opened no file
	problem = [e for e in rig.Log() if e["key"] == "spikeglx/gate"]
	assert len(problem) == 1 and problem[0]["severity"] == "critical"
	assert problem[0]["text"].startswith("SpikeGLX opened no file for bout 2's gate (of 2): 1 of 2 bouts' gates so far "
		"without one.")
	assert rig.channel.texts[-1].startswith(":red_circle: *Test rig*: SpikeGLX opened no file for bout 2's gate")
	rig.watch.Ended(None, 20)
	end = rig.Log()[-1]
	assert end["severity"] == "critical" and "- SpikeGLX: files for 1 of 2 bouts' gates" in end["text"].splitlines()
	assert "Still open as it ended:" in end["text"]


def test_a_board_restarted_mid_session(tmp_path):
	# chronic_control.py, told "ready" by the board mid-session, ends the session failed, its outputs low
	rig = Rig(tmp_path)
	rig.watch.Start()
	rig.devices.Start()
	rig.Run(3)
	rig.devices.Pico(state="failed", alive=False, error="the board restarted mid-session (ready chronic_timer 3): "
		"its outputs went low", done="lost")
	rig.Run(2)
	rig.Run(30) # said once
	problem = [e for e in rig.Log() if e["key"] == "pico/ended"]
	assert len(problem) == 1 and problem[0]["severity"] == "critical"
	assert problem[0]["text"].startswith("The Pico's session ended with an error, after 1 of 2 bouts: the board "
		"restarted mid-session")


def test_the_picos_program_gone_while_its_session_ran(tmp_path):
	rig = Rig(tmp_path, video=True)
	rig.watch.Start()
	rig.devices.Start()
	rig.Run(3)
	rig.devices.Pico(alive=False) # state still running: its program was killed
	rig.Run(2)
	assert rig.Keys() == ["pico/ended"]
	assert "The Pico's program (chronic_control.py) stopped while its session ran" in rig.Log()[-1]["text"]
	assert rig.Log()[-1]["text"].endswith("SpikeGLX and campy are still recording.")


def test_the_picos_status_from_before_this_session_is_not_read(tmp_path):
	# status.json is still the last session's (or the gate check's blink) until this one starts
	rig = Rig(tmp_path)
	rig.watch.Start()
	rig.devices.Pico(state="failed", alive=False, error="an old one", started=STARTED - 3600, session_s=50)
	rig.Run(5)
	rig.devices.Start(at=STARTED)
	rig.devices.pico_started = STARTED + 3600 # started later than that status
	rig.devices.Pico(state="done", mode="wiring", started=STARTED + 3590) # the gate check's blink, an hour later
	rig.Run(5)
	assert rig.Log() == [e for e in rig.Log() if e["event"] == "note"]


def test_a_stop_from_the_page_is_no_alert(tmp_path):
	rig = Rig(tmp_path)
	rig.watch.Start()
	rig.devices.Start()
	rig.Run(3)
	rig.devices.stop_mode = "now"
	rig.devices.Pico(state="done", alive=False, end_requested="now", ends_s=3.0)
	rig.Run(15)
	assert rig.Keys() == []
	# Its own stop command, not the page's: said
	rig2 = Rig(tmp_path / "2")
	rig2.watch.Start()
	rig2.devices.Start()
	rig2.Run(3)
	rig2.devices.Pico(state="done", alive=False, end_requested="now", ends_s=3.0)
	rig2.Run(2)
	assert rig2.Keys() == ["pico/ended"] and "stopped from outside the panel" in rig2.Log()[-1]["text"]


def test_spikeglx_stopped_and_its_server_silent(tmp_path):
	rig = Rig(tmp_path)
	rig.watch.Start()
	rig.devices.Sglx(running=False)
	rig.Run(2)
	assert rig.Keys() == ["spikeglx/stopped"] and rig.Log()[-1]["severity"] == "critical"
	rig.devices.Sglx(running=True)
	rig.Run(2)
	assert rig.Keys("resolved") == ["spikeglx/stopped"]
	# Busy (a step talks to it): not asked, no alert
	rig.devices.Sglx(answers=False, busy=True, error="x")
	rig.Run(60)
	assert rig.Keys() == ["spikeglx/stopped"]
	rig.devices.Sglx(busy=False)
	rig.Run(20)
	assert rig.Keys() == ["spikeglx/stopped"] # 30 s first
	rig.Run(12)
	server = [e for e in rig.Log() if e["key"] == "spikeglx/server"]
	assert [e["severity"] for e in server] == ["warning"]
	assert server[0]["text"].startswith("SpikeGLX's command server hasn't answered for 3")
	rig.Run(90)
	assert [e["event"] for e in rig.Log() if e["key"] == "spikeglx/server"] == ["problem", "worse"]
	rig.devices.Sglx(answers=True)
	rig.Run(2)
	assert rig.Keys("resolved") == ["spikeglx/stopped", "spikeglx/server"]


def test_spikeglx_stopped_by_campy_at_the_end_is_no_alert(tmp_path):
	rig = Rig(tmp_path)
	rig.watch.Start()
	rig.watch.Halt() # the recording ends: Devices.After stops SpikeGLX's run
	rig.devices.Sglx(running=False)
	rig.Run(5)
	rig.devices.sglx_started = False
	assert rig.Keys() == []


def test_the_disk_low_then_too_small_then_the_clean_stop(tmp_path):
	rig = Rig(tmp_path, free=30e9, need={"total_b": 5e9})
	rig.watch.Start()
	rig.devices.Start()
	rig.devices.Sglx(openings=3)
	rig.Run(10)
	assert rig.Keys() == []
	rig.disk.free = 19e9
	rig.Run(10)
	assert rig.Keys() == ["disk/{}/low".format(rig.folder)]
	assert rig.Log()[-1]["text"] == "Only 19.0 GB free on the disk with {} (alertDiskFreeGB 20).".format(rig.folder)
	rig.disk.free = 6e9 # the rest of the plan needs 5 GB: 1 GB left, under stopAtFreeGB
	rig.Run(10)
	assert rig.Keys() == ["disk/{}/low".format(rig.folder), "disk/{}/full".format(rig.folder)]
	assert rig.Log()[-1]["severity"] == "critical" and "down to 2.00 GB free before it ends" in rig.Log()[-1]["text"]
	assert rig.devices.stops == []
	rig.disk.free = 1.5e9
	rig.Run(10)
	assert rig.devices.stops == ["now"] # the Pico at once, then SpikeGLX's run (as the page's Stop)
	assert rig.Keys()[-1] == "disk/stop" and rig.watch.stopped.startswith("only 1.50 GB free on the disk with")
	rig.Run(30)
	assert rig.devices.stops == ["now"] # once
	rig.watch.Ended("campy stopped it: " + rig.watch.stopped, 60)
	end = rig.Log()[-1]
	assert end["severity"] == "critical" and end["text"].startswith("Recording 2026-12-03_10-00-00 stopped by campy "
		"after 1 min: only 1.50 GB free")


def test_with_cameras_the_disk_and_notes_are_campy_acquires(tmp_path):
	rig = Rig(tmp_path, video=True, free=1e9)
	rig.watch.Start()
	rig.devices.Start()
	rig.devices.Sglx(openings=3)
	rig.Run(20)
	rig.watch.Ended(None, 20)
	assert rig.Log() == [] and rig.devices.stops == []


def test_a_check_that_fails_is_said_once_and_the_others_go_on(tmp_path):
	rig = Rig(tmp_path)
	rig.watch.Start()
	rig.devices.NeedLeft = lambda cameras: 1 / 0
	rig.devices.Sglx(running=False)
	rig.Run(30)
	assert sorted(set(rig.Keys())) == ["spikeglx/stopped", "watch/disk"]
	assert [s for s in rig.said if s.startswith("Devices' watch:")] == ["Devices' watch: the disk check failed: division by zero"]
	rig.devices.NeedLeft = lambda cameras: None
	rig.Run(10)
	assert rig.Keys("resolved") == ["watch/disk"]


def test_recorder_writing_nothing_then_closed_by_itself(tmp_path):
	# Devices.WatchAudio's findings (tests/test_avisoft.py has them with the stand-in RECORDER) as alerts: a hang,
	# critical until it writes again; its end, critical, once
	rig = Rig(tmp_path, video=True)
	rig.watch.Start()
	rig.devices.Audio()
	rig.Run(4)
	assert rig.Keys() == []
	still = "RECORDER USGH has written no audio since Tue 8:01 AM (its ring buffer's pointer stands still), though it " \
		"still runs: it may hang. The cameras record on."
	rig.devices.Audio(still=still)
	rig.Run(2)
	assert rig.Keys() == ["avisoft/still"] and rig.Log()[-1]["severity"] == "critical" and rig.Log()[-1]["text"] == still
	again = "RECORDER USGH writes audio again, after 14 s with none (from Tue 8:01 AM)"
	rig.devices.Audio(still=None, still_over=again)
	rig.Run(2)
	assert rig.Keys("resolved") == ["avisoft/still"]
	assert [e["text"] for e in rig.Log() if e["event"] == "resolved"] == ["resolved, after 2 s: " + again]
	ended = "RECORDER USGH closed by itself 10:42 into the recording, at Tue 8:12 AM (exit code 3221225477 " \
		"(0xC0000005)): no audio from then on. The cameras record on."
	rig.devices.Audio(state="ended", ended=ended)
	rig.Run(3600) # once: no reminders
	assert rig.Keys() == ["avisoft/still", "avisoft/ended"]
	assert [e["severity"] for e in rig.Log() if e["key"] == "avisoft/ended"] == ["critical"]


@pytest.mark.usefixtures("home") # ~/.campy of the test's own
@pytest.mark.parametrize("away", [False, True], ids=["stands still", "its disk went"])
def test_a_hang_found_and_over_between_two_checks_is_alerted(tmp_path, away):
	# Devices.WatchAudio looks at RECORDER's writing every AUDIO_LOOK_S (1 s); the watch reads what it found every
	# EVERY_S (2 s), each in campy-session's loop (Session.Watch: devices.Watch, then the watch's Check). A stall a
	# little longer than still_s is a hang at one look and over at the next: before, it could fall between two of the
	# watch's reads, and no alert went out, though the Audio step turned red and it was said as a problem. Here the
	# real Devices, with the stand-in RECORDER running (tests/test_avisoft.py), its writing and every clock simulated.
	# away: its files can't be found meanwhile (Written's None), which was no hang at all
	d, s, problems = the_devices(tmp_path, still_s=3)
	d.Before(s)
	try:
		clock = Clock()
		clock.now = 100.0
		notifier = notify.Notifier("Test rig", channels=[Capture()], clock=clock, background=False, say=lambda t: None)
		watch = devicewatch.DeviceWatch(types.SimpleNamespace(folder=s.folder, config=Config()), d, notifier=notifier,
			clock=clock, say=lambda t: None).Start()
		written = [("wav", 1000)]
		d.avisoft.Written = lambda: written[0]
		for i in range(int(12 / 0.25)): # campy-session's loop, a turn every 0.25 s
			clock.now = 100.0 + i * 0.25
			if clock.now <= 102 or clock.now >= 106: # it writes nothing from 102 s to 106 s
				written[0] = ("wav", 1000 + i)
			elif away:
				written[0] = None
			d.WatchAudio(s, now=clock.now) # a hang at its look at 105 s, over at 106 s
			watch.Check(now=clock.now) # the watch's reads at 104 s and 106 s
		assert audio_step(d)["state"] == "done" and len(d.audio_stills) == 1 and len(problems) == 1, (d.steps, problems)
		watch.Ended(timeout=0)
		log = os.path.join(s.folder, devicewatch.LOG) # there once the watch has written something
		events = [json.loads(line) for line in open(log)] if os.path.exists(log) else []
		events = [e for e in events if e["text"] is not None]
		assert [(e["event"], e["key"], e["severity"]) for e in events] == [("problem", "avisoft/still", "critical"),
			("resolved", "avisoft/still", "critical")], events
		assert events[0]["text"] == problems[0] # as the page said it
		assert events[1]["text"] == "resolved, after 0 s: " + d.audio_still_over, events[1]["text"]
		assert re.fullmatch(r"RECORDER USGH writes audio again, after 4 s {} \(from .+\)".format("in which campy saw none" if
			away else "with none"), d.audio_still_over)
		assert watch.criticals == [problems[0]] # and in the end summary (Video off)
	finally:
		d.After(s, 0)


def test_recorder_closed_by_campy_at_the_end_is_no_alert(tmp_path):
	rig = Rig(tmp_path, video=True)
	rig.watch.Start()
	rig.devices.Audio()
	rig.Run(2)
	rig.watch.Halt() # the recording ends: Devices.After closes RECORDER
	rig.devices.Audio(state="stopped")
	rig.Run(5)
	assert rig.Keys() == []
