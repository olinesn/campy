"""The trigger starts once every camera is grabbing, from campy's main process only."""

import json, os, re, sys, queue, subprocess, threading, time, types

import numpy as np
import pytest

from campy import configurator, newfiles
from campy.cameras import unicam
from campy.trigger import arduino, trigger

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def params(n=2, timeout=0.5):
	p = configurator.DefaultParams()
	p.update(numCams=n, readyTimeoutSec=timeout)
	return configurator.FillCameraLists(p)


class Result:
	# Stands in for the pool's AsyncResult
	def __init__(self, done=False):
		self.done = done

	def ready(self):
		return self.done


def test_all_ready():
	q, said = queue.Queue(), []
	q.put((1, "Camera1", True, ""))
	q.put((0, "Camera0", True, ""))
	ready, missing = unicam.WaitForCameras(q, params(), Result(), log=said.append)
	assert sorted(ready) == ["Camera0", "Camera1"] and missing == {}
	assert said == ["All 2 cameras are ready."]


def test_a_camera_that_fails_to_open_is_named():
	q, said = queue.Queue(), []
	q.put((0, "Camera0", True, ""))
	q.put((1, "Camera1", False, "failed to open: no such device"))
	ready, missing = unicam.WaitForCameras(q, params(), Result(), log=said.append)
	assert ready == ["Camera0"]
	assert missing == {"Camera1": "failed to open: no such device"}
	assert said == ["1 of 2 cameras are ready. Not ready: Camera1 (failed to open: no such device)."]


def test_waits_no_longer_than_ready_timeout():
	q, said = queue.Queue(), []
	q.put((0, "Camera0", True, ""))
	t0 = time.monotonic()
	ready, missing = unicam.WaitForCameras(q, params(timeout=0.5), Result(), log=said.append)
	assert 0.4 < time.monotonic() - t0 < 2
	assert missing == {"Camera1": "not ready after 0.5 s (readyTimeoutSec)"}


def test_stops_waiting_when_the_camera_processes_end():
	q = queue.Queue()
	t0 = time.monotonic()
	ready, missing = unicam.WaitForCameras(q, params(timeout=30), Result(done=True), log=lambda s: None)
	assert time.monotonic() - t0 < 2
	assert ready == [] and set(missing.values()) == {"stopped before it was ready"}


def test_signal_ready_reports_only_when_asked():
	cam = {"n_cam": 3, "cameraName": "Camera3"}
	unicam.SetReadyQueue(None)
	unicam.SignalReady(cam) # no queue: nothing happens
	q = queue.Queue()
	unicam.SetReadyQueue(q)
	try:
		unicam.SignalReady(cam, False, "why")
		assert q.get_nowait() == (3, "Camera3", False, "why")
	finally:
		unicam.SetReadyQueue(None)


class ReadyQueue:
	# Stands in for the queue to campy's main process: notes, as each camera
	# says it is ready, whether its metadata.csv was there to read
	def __init__(self, folder):
		self.folder, self.said = folder, []

	def put(self, message):
		n_cam, name, ok, error = message
		path = os.path.join(self.folder, name, "metadata.csv")
		self.said.append((ok, error, os.path.exists(path) and open(path).read()))


def grab_with(q, started):
	cam_params = {"n_cam": 0, "cameraName": "Camera0", "videoFolder": q.folder,
		"cameraModel": "Emulated_Camera", "frameWidth": 64, "frameHeight": 48}
	unicam.SetReadyQueue(q)
	try:
		return unicam.StartGrabbing(object(), cam_params, types.SimpleNamespace(StartGrabbing=lambda camera: started))
	finally:
		unicam.SetReadyQueue(None)


def test_metadata_is_written_before_the_camera_says_it_is_ready(tmp_path):
	# campy's main process reads every camera's metadata.csv for session.json
	# as soon as they are all ready, and with an external trigger it does so
	# at once. It used to be written just after: session.json then sometimes
	# lacked what the cameras opened as (cameraModel, frameWidth...)
	q = ReadyQueue(str(tmp_path))
	assert grab_with(q, True)
	[(ok, error, metadata)] = q.said
	assert ok and error == ""
	assert '"cameraModel","Emulated_Camera"' in metadata and '"frameWidth","64"' in metadata


def test_a_camera_that_does_not_grab_writes_no_metadata(tmp_path):
	q = ReadyQueue(str(tmp_path))
	assert not grab_with(q, False)
	assert q.said == [(False, "", False)]
	assert not (tmp_path / "Camera0").exists()


def test_a_camera_that_cannot_write_its_metadata_says_so(tmp_path):
	# metadata.csv already holds another recording's (campy never replaces
	# a recording's files): not ready, with why, and the error goes on up
	(tmp_path / "Camera0").mkdir()
	(tmp_path / "Camera0" / "metadata.csv").write_text("someone else's")
	q = ReadyQueue(str(tmp_path))
	with pytest.raises(newfiles.WouldOverwrite):
		grab_with(q, True)
	[(ok, error, metadata)] = q.said
	assert not ok and error.startswith("could not write metadata.csv: ") and "already there" in error
	assert metadata == "someone else's"


def test_a_port_that_does_not_open_stops_campy(capsys):
	with pytest.raises(arduino.TriggerError) as e:
		arduino.OpenTriggers({}, {"serialPort": "/dev/no-such-port", "digitalPins": [2]})
	assert "Could not open the trigger Arduino's serial port /dev/no-such-port (serialPort)" in str(e.value)
	assert "plug it back in" in str(e.value)
	assert arduino.StartTriggers({}, {}) == {}
	arduino.StopTriggers({}) # used to raise KeyError


class Port:
	# Stands in for serial.Serial: keeps what campy writes, and answers the
	# stop command as trigger.ino does, unless it is busy (ignores the first
	# `busy` commands) or dead (answer None)
	def __init__(self, answer="\r\nFrame rate set to: 0.00 fps.\r\nFrame period set to: 4294967295 microseconds.", busy=0):
		self.written, self.writes, self.waiting = b"", [], ""
		self.answer, self.busy, self.closed = answer, busy, False

	def reset_input_buffer(self):
		self.waiting = ""

	def write(self, data):
		self.written += data
		self.writes.append((time.monotonic(), data.decode()))
		if self.answer is not None and len(self.writes) > self.busy:
			self.waiting += self.answer

	def read(self, n):
		if not self.waiting:
			time.sleep(0.01) # the timeout
		data, self.waiting = self.waiting[:n], self.waiting[n:]
		return data.encode()

	def close(self):
		self.closed = True


def open_with(monkeypatch, port):
	monkeypatch.setattr(arduino.serial, "Serial", lambda **kwargs: port)
	return arduino.OpenTriggers({}, {"serialPort": "COM7", "digitalPins": [2, 3]})


def test_the_check_sends_the_stop_command(monkeypatch, capsys):
	port = Port()
	systems = open_with(monkeypatch, port)
	assert port.written == b"!2,2,3,-1,-1,0\n" # once: it answered
	assert systems["serial"] is port and not port.closed
	assert systems["triggerCheckedAt"] == pytest.approx(port.writes[0][0], abs=0.05) # when it answered
	assert "Trigger Arduino on COM7 answered." in capsys.readouterr().out


def test_the_check_tries_again_while_the_arduino_is_busy(monkeypatch):
	# Still busy with a command (a run that stopped a moment ago): it throws
	# this one away. The start command waits for its answer to the last one.
	monkeypatch.setattr(arduino, "RESEND_S", 0.1)
	port = Port(busy=2)
	systems = open_with(monkeypatch, port)
	assert [data for _, data in port.writes] == ["!2,2,3,-1,-1,0\n"] * 3
	assert systems["triggerCheckedAt"] == pytest.approx(port.writes[-1][0], abs=0.05)


def test_an_arduino_that_does_not_answer_stops_campy(monkeypatch):
	monkeypatch.setattr(arduino, "CHECK_TIMEOUT_S", 0.5)
	monkeypatch.setattr(arduino, "RESEND_S", 0.2)
	port = Port(answer=None)
	t0 = time.monotonic()
	with pytest.raises(arduino.TriggerError) as e:
		open_with(monkeypatch, port)
	assert 0.4 < time.monotonic() - t0 < 2
	assert str(e.value).startswith("The trigger Arduino on COM7 did not answer "
		"(no reply to the stop command 2,2,3,-1,-1,0 within 0.5 s). Unplug its USB cable")
	assert port.closed and len(port.writes) == 3


def test_another_frame_rate_is_not_the_answer(monkeypatch):
	# What a sketch says about some other command is not the check's answer
	monkeypatch.setattr(arduino, "CHECK_TIMEOUT_S", 0.3)
	with pytest.raises(arduino.TriggerError):
		open_with(monkeypatch, Port(answer="Frame rate set to: 80.00 fps."))
	for said in ("Frame rate set to: 0.00 fps.", "Frame rate set to: 0", "Frame rate set to: 0 fps"):
		assert arduino.ANSWER.search(said)
	for said in ("Frame rate set to: 0.50 fps.", "Frame rate set to: 05", "Frame rate set to: 80.00"):
		assert not arduino.ANSWER.search(said)


def test_the_start_command_waits_for_the_arduino(monkeypatch):
	monkeypatch.setattr(arduino, "START_AFTER_CHECK_S", 0.3)
	t0 = time.monotonic()
	assert arduino.WaitToStart({"triggerCheckedAt": t0 - 0.1})
	assert 0.15 < time.monotonic() - t0 < 1
	assert not arduino.WaitToStart({"triggerCheckedAt": time.monotonic()}, interrupted=lambda: True)
	assert arduino.WaitToStart({}) # no check, nothing to wait for


def test_the_start_waits_not_at_all_for_a_sketch_that_starts_at_once():
	# The current trigger.ino says "Starts at once." after its answer to the check (campy's commands are marked): the
	# start goes out as soon as every camera is grabbing, not START_AFTER_CHECK_S after the answer
	systems = {"serial": Talking("\r\nTest LED off.\r\nSync output off.\r\nStarts at once."),
		"triggerCheckedAt": time.monotonic(), "triggerSaid": "\r\nFrame rate set to: 0.00 fps."}
	t0 = time.monotonic()
	assert arduino.WaitToStart(systems)
	assert time.monotonic() - t0 < 0.5 and arduino.Knows(systems, arduino.AT_ONCE)


def test_one_pin_without_a_list(capsys):
	# digitalPins: 2 is one pin. len(2) failed, and the trigger did not start.
	p = params(n=1)
	p.update(digitalPins=2, frameRate=60)
	systems = arduino.StartTriggers({"serial": Port()}, p)
	assert systems["serial"].written == b"!1,2,60,-1,0\n" # pin count, pins, fps, no test LED
	assert "is triggering pins [2] at 60 fps" in capsys.readouterr().out


def test_the_sync_output_in_the_start_command_and_the_recording(tmp_path, capsys):
	# syncPin: its pin, seed, pulse (us) and gaps (ms) after the test LED's; sync.json and trigger.json keep them, with
	# what campy-syncmatch needs (the frame period); the stop command leaves the sync output off
	p = params(n=1)
	p.update(digitalPins=[2, 3], frameRate=100, syncPin=7, syncSeed=42, videoFolder=str(tmp_path / "rec"))
	systems = arduino.StartTriggers({"serial": Port()}, p)
	assert systems["serial"].written == b"!2,2,3,100,-1,0,7,42,10000,200,1000\n"
	assert "with sync pulses on pin 7 (seed 42)" in capsys.readouterr().out
	sync = systems["triggerSync"]
	assert sync == dict(pin=7, seed=42, width_us=10000, min_gap_ms=200, max_gap_ms=1000, frame_period_us=10000,
		hold_guard_us=50, hold_after_us=10, board="trigger.ino")
	path = trigger.SaveStart(p, ["Camera0"], {}, systems["triggerStartedNs"], None, sync)
	record = json.loads(open(path).read())
	assert (record["syncPin"], record["syncSeed"], record["syncFile"]) == (7, 42, "sync.json")
	assert json.loads((tmp_path / "rec" / "sync.json").read_text()) == sync
	systems["serial"].written = b""
	arduino.StopTriggers(systems)
	assert systems["serial"].written == b"!2,2,3,-1,-1,0\n"


class Talking(Port):
	# A port on which the sketch has said something since the check: Listen reads it
	def __init__(self, text):
		super().__init__()
		self.pending = text.encode()

	@property
	def in_waiting(self):
		return len(self.pending)

	def read(self, n=256):
		data, self.pending = self.pending[:n], self.pending[n:]
		return data


@pytest.mark.parametrize("sketch", ["current", "upstream"])
def test_a_sketch_without_the_sync_output_gets_no_sync_json(tmp_path, capsys, sketch):
	# An older trigger.ino, or upstream campy's, says neither "Test LED off." nor "Sync output off." after its answer
	# to the check: campy then says so, and records no sync.json, rather than claim pulses nobody makes
	answer = "\r\nFrame rate set to: 0.00 fps.\r\nFrame period set to: 4294967295 microseconds."
	rest = "\r\nTest LED off.\r\nSync output off.\r\nStarts at once." if sketch == "current" else ""
	p = params(n=1)
	p.update(digitalPins=[2, 3], frameRate=100, syncPin=7, syncSeed=42, blinkPin=13, blinkHz=43,
		videoFolder=str(tmp_path / "rec"))
	systems = {"serial": Talking(rest), "triggerCheckedAt": time.monotonic() - arduino.START_AFTER_CHECK_S,
		"triggerSaid": answer}
	assert arduino.WaitToStart(systems)
	systems = arduino.StartTriggers(systems, p)
	out = capsys.readouterr().out
	if sketch == "current":
		assert systems["serial"].written == b"!2,2,3,100,13,43,7,42,10000,200,1000\n"
		assert "triggerSync" in systems and "with sync pulses on pin 7" in out and "without the" not in out
	else:
		assert systems["serial"].written == b"!2,2,3,100,13,43\n" # no sync settings for a sketch without it
		assert "triggerSync" not in systems
		assert "runs a sketch without the sync output" in out and "runs a sketch without the test LED" in out
		assert "with sync pulses" not in out and "blinking the test LED" not in out
		trigger.SaveStart(p, ["Camera0"], {}, systems["triggerStartedNs"], None, systems.get("triggerSync"))
		assert not (tmp_path / "rec" / "sync.json").exists()


def test_a_new_seed_for_each_recording():
	p = params(n=1)
	p.update(syncPin=7)
	seeds = {configurator.SyncSettings(p)["seed"] for _ in range(20)}
	assert len(seeds) > 15 and all(0 <= s < 2 ** 31 for s in seeds)
	p.update(syncSeed=5, syncGapMs=[300, 900], syncPulseMs=5)
	assert configurator.SyncSettings(p) == dict(pin=7, seed=5, width_us=5000, min_gap_ms=300, max_gap_ms=900)
	assert configurator.SyncSettings(params(n=1)) is None


@pytest.mark.parametrize("change, problem", [
	(dict(syncPin=3), "syncPin 3 is one of digitalPins"),
	(dict(syncPin=13, blinkPin=13, blinkHz=43), "syncPin 13 is also blinkPin"),
	(dict(syncPin=7, syncGapMs=[900, 300]), "syncGapMs: give the shortest and longest gap"),
	(dict(syncPin=7, syncPulseMs=199), "syncPulseMs 199 leaves too little of the shortest gap"),
])
def test_sync_settings_that_cannot_work_are_refused(change, problem):
	p = params(n=1)
	p.update(digitalPins=[2, 3], **change)
	with pytest.raises(ValueError, match=re.escape(problem)):
		configurator.ValidateSync(p)


def test_a_start_command_that_fails_is_not_written_down_as_started(tmp_path, capsys):
	# The Arduino unplugged between the check and the start: the write fails. trigger.json then says the trigger
	# did not start (campy-align would otherwise put the ready cameras at trigger 1), and why
	class Unplugged(Port):
		def write(self, data):
			raise OSError(5, "Input/output error")
	p = params()
	p.update(serialPort="COM7", digitalPins=[2, 3], frameRate=60, videoFolder=str(tmp_path / "rec"))
	systems = arduino.StartTriggers({"serial": Unplugged()}, p)
	assert "triggerStartedNs" not in systems and systems["triggerStartError"].startswith("OSError: [Errno 5]")
	said = capsys.readouterr().out
	assert "Could not start the trigger on COM7: [Errno 5] Input/output error. No camera will get a frame" in said
	path = trigger.SaveStart(p, ["Camera0", "Camera1"], {}, systems.get("triggerStartedNs"),
		systems.get("triggerStartError"))
	record = json.loads(open(path).read())
	assert (record["triggerStarted"], record["readyBeforeTrigger"], record["startedHostNs"]) == (False, [], None)
	assert record["startError"] == systems["triggerStartError"]
	# One that went out: its time, and no error
	systems = arduino.StartTriggers({"serial": Port()}, p)
	assert systems["triggerStartedNs"] > 0 and "triggerStartError" not in systems


# ------------------------------------------------------------------ end to end

def write_clip(path, frames=30):
	import numpy as np
	import imageio_ffmpeg
	w = imageio_ffmpeg.write_frames(path, (64, 48), fps=20, pix_fmt_in="rgb24", macro_block_size=16)
	w.send(None)
	for i in range(frames):
		w.send(np.full((48, 64, 3), 8 * i, np.uint8))
	w.close()


def start_campy(tmp_path, port, rec=10, more=()):
	# campy-acquire, two emulated cameras, the trigger Arduino on port; more: config lines
	config = tmp_path / "config.yaml"
	config.write_text("\n".join([
		# Forward slashes: in YAML's double quotes, Windows' C:\Users would be an escape
		"numCams: 2", 'cameraMake: "emu"', 'videoFolder: "{}"'.format(tmp_path.as_posix()), 'videoFilename: "emuclip.mp4"',
		"frameRate: 20", "recTimeInSec: {}".format(rec), "chunkLengthInSec: 1", "displayFrameRate: 0",
		'pixelFormatInput: "rgb24"', 'pixelFormatOutput: "yuv420p"', "gpuID: -1", 'codec: "h264"',
		'preflight: "off"', "startArduino: True", 'triggerController: "arduino"',
		'serialPort: "{}"'.format(port), "digitalPins: [2, 3]", "blinkPin: 13", "blinkHz: 43"] + list(more) + [""]))
	env = dict(os.environ, PYTHONPATH=REPO, PYTHONUNBUFFERED="1")
	env.pop("IMAGEIO_FFMPEG_EXE", None)
	code = "import sys; sys.argv = ['campy-acquire', sys.argv[1]]; from campy.campy import Main; Main()"
	return subprocess.Popen([sys.executable, "-c", code, str(config)], cwd=str(tmp_path), env=env,
		stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def run_campy(tmp_path, port, rec=10, more=()):
	proc = start_campy(tmp_path, port, rec, more)
	try:
		proc.stdout_text, proc.stderr_text = proc.communicate(timeout=120)
	finally:
		proc.kill()
	return subprocess.CompletedProcess(proc.args, proc.returncode, proc.stdout_text, proc.stderr_text)


def sessions(tmp_path):
	# The runs' own folders, inside videoFolder (sessionFolder)
	return [d for d in tmp_path.iterdir() if re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d", d.name)]


def pty():
	# A pseudo-terminal, raw: campy opens the slave end as the Arduino's port
	import tty
	master, slave = os.openpty()
	tty.setraw(slave)
	return master, slave


def sim_up(proc, log_path, said, timeout=60):
	"""
	Waits until the live simulator has started its sketch: it said said (its
	first line, in the log). A fixed wait isn't one: the first start of a
	just-compiled simulator on a busy computer (4 tests at once) can take
	seconds, and a program that opens the port first gets no answer in time.
	"""
	deadline = time.monotonic() + timeout
	while proc.poll() is None and said not in log_path.read_text() and time.monotonic() < deadline:
		time.sleep(0.01)
	if proc.poll() is not None or said not in log_path.read_text():
		proc.kill()
		proc.wait()
		raise AssertionError("the simulated board didn't start: {}".format(log_path.read_text()[-2000:]))


@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal for the fake Arduino")
@pytest.mark.parametrize("board", ["sim", "old_sim", "upstream_sim"])
def test_trigger_starts_once_after_every_camera_is_grabbing(tmp_path, request, board):
	# The Arduino: trigger.ino itself, in real time (tests/arduino_sim, live) on
	# the pty's master end. It logs what it received and said, and its pins.
	# Or the sketch an older campy flashed (old_sim: campy_v03's, 6 s after a
	# command) or upstream campy's (upstream_sim, 4 s): neither says it starts at
	# once, has the test LED or the sync output, so campy waits for them as before
	sim = request.getfixturevalue(board)
	current = board == "sim"
	master, slave = pty()
	log_path = tmp_path / "sim.log"
	with open(str(log_path), "w") as log:
		arduino_sim = subprocess.Popen([sim, "live"], stdin=master, stdout=master, stderr=log)
	sim_up(arduino_sim, log_path, "Set baudrate to ")
	try:
		for name in ("Camera0", "Camera1"):
			(tmp_path / name).mkdir()
			write_clip(str(tmp_path / name / "clip.mp4")) # emu reads videoFilename minus its first 3 characters
		# The emulated cameras wait for campy to start the trigger, as triggered cameras do
		# (cameras/emu.py StartClock), then record 10 s from there.
		# With the sync output, on pin 7: the sketch makes it while it triggers
		proc = run_campy(tmp_path, os.ttyname(slave), more=["syncPin: 7", "syncSeed: 42"])
		time.sleep(0.2)
	finally:
		arduino_sim.terminate()
		arduino_sim.wait()
		os.close(slave)
		os.close(master)
	out = proc.stdout
	assert proc.returncode == 0, out + proc.stderr

	received, said, pin2, pin7 = [], [], [], []
	for line in log_path.read_text().splitlines():
		kind, t, rest = line.split(" ", 2)
		if kind == "rx":
			received.append((int(t) / 1e6, rest))
		elif kind == "serial":
			said.append((int(t) / 1e6, rest))
		elif (t, rest) == ("2", "1"): # pin 2 rises
			pin2.append(int(kind) / 1e6)
		elif (t, rest) == ("7", "1"):
			pin7.append(int(kind) / 1e6)

	# The check's stop command, which it answered; one start command, from the
	# main process only (each camera process used to send its own), with the
	# test LED (and the sync output, to a sketch that has it); and the stop
	# command at the end, with it off. Each marked ('!' first, a line end last:
	# the log shows it as \\n)
	start_command = r"!2,2,3,20,13,43,7,42,10000,200,1000\\n" if current else r"!2,2,3,20,13,43\\n"
	assert re.fullmatch(r"(!2,2,3,-1,-1,0\\n)+" + start_command + r"!2,2,3,-1,-1,0\\n",
		"".join(data for _, data in received))
	start = [t for t, data in received if data.startswith("!2,2,3,20")][0]
	answered = [t for t, text in said if text == "0.00" and t < start]
	assert answered and any(t >= start and text == "20.00" for t, text in said) # the sketch took it
	if current:
		# It said it starts at once after its answer to the check: the start went out once every camera was
		# grabbing, and the first pulse came at once (half a period, 25 ms, and the live board's turns), not 5 s on
		assert any(text == arduino.AT_ONCE and t < start for t, text in said)
		assert pin2 and start < min(pin2) < start + 0.5
	else:
		# The start command came START_AFTER_CHECK_S after the check's answer (the sketch says it as it reads the
		# command), and the first pulse when that sketch always started
		assert not any(arduino.AT_ONCE in text for t, text in said)
		assert start - answered[-1] >= arduino.START_AFTER_CHECK_S - 0.05
		assert pin2 and min(pin2) > start + 4.9 # its 4 s (6 s) and a second for the leftovers' last digit

	session, = sessions(tmp_path)
	assert "Recording into {}\n".format(session) in out

	lines = out.splitlines()
	def first(pattern):
		found = [i for i, line in enumerate(lines) if re.search(pattern, line)]
		assert found, "no line matching {!r} in campy's output:\n{}".format(pattern, out)
		return found[0]
	assert first(r"Trigger Arduino on .* answered\.") < first(r"Recording into")
	triggering = first(r"Arduino on port .* is triggering pins \[2, 3\] at 20 fps" +
		(", and blinking the test LED on pin 13 at 43 Hz" if current else r"\."))
	if not current:
		assert "runs a sketch without the sync output" in out and "runs a sketch without the test LED" in out
	assert first(r"All 2 cameras are ready\.") < triggering
	# Each camera said it is ready. Its line goes out through its own process's printer thread (utils.Printer),
	# so on a busy computer it can reach the output after the main process's "triggering": only the main
	# process's own lines (all ready, then triggering) are in order
	assert first(r"Camera0 ready to trigger") >= 0 and first(r"Camera1 ready to trigger") >= 0

	# Each video has the clip's frame size, not the config's (1152x1024, the
	# default), and every frame: it was opened at 1152x1024, and came out empty
	import imageio
	for name in ("Camera0", "Camera1"):
		assert "{}: frameWidth x frameHeight 1152x1024 changed to 64x48, the clip's frame size.".format(name) in out
		video = imageio.get_reader(str(session / name / "emuclip.mp4"))
		try:
			assert video.get_meta_data()["size"] == (64, 48)
			assert video.count_frames() == 200 # 10 s at 20 fps
		finally:
			video.close()

	# What campy-align reads: which cameras were grabbing when campy started the trigger
	record = json.loads((session / "trigger.json").read_text())
	assert (record["triggerStarted"], record["startedBy"]) == (True, "campy")
	assert record["readyBeforeTrigger"] == ["Camera0", "Camera1"] and record["notReady"] == {}
	assert isinstance(record["startedHostNs"], int) and record["startedHostNs"] > 0
	if not current:
		assert not (session / "sync.json").exists() # no sync pulses from a sketch without them
		return
	assert (record["blinkPin"], record["blinkHz"]) == (13, 43) # campy-synctest reads the rate
	# The sync output: its settings kept for campy-syncmatch, and its pulses, from the trigger's start on (live, the
	# simulated board's clock is the computer's: a pulse every 200 to 1000 ms)
	assert (record["syncPin"], record["syncSeed"]) == (7, 42)
	sync = json.loads((session / "sync.json").read_text())
	assert (sync["seed"], sync["frame_period_us"], sync["min_gap_ms"], sync["max_gap_ms"]) == (42, 50000, 200, 1000)
	assert len(pin7) >= 5 and min(pin7) > min(pin2)
	from campy import syncmatch
	want = syncmatch.PlannedRises(42, 200, 1000, 5e6) / 1e6
	got = np.array(pin7[:4]) - (pin2[0] - 0.025) # time 0: half a period before the first camera rise
	# Live, the simulated board's loop sleeps 50 us a turn, and on a busy test computer its process now and then runs
	# much later (GitHub's Linux runner, 18 November: one edge of four 84 ms late, the others within 0.3 ms). So the
	# median stays within 5 ms, and none is off by the shortest gap (200 ms) or more. tests/test_trigger_sketch.py
	# checks the edges to the microsecond, on a simulated clock
	off = np.abs(got - want[:4])
	assert off.max() < 0.2 and np.median(off) < 0.005, (got, want[:4])


@pytest.mark.parametrize("how", ["no port", "no answer"])
def test_campy_stops_before_the_cameras_when_the_arduino_does_not_answer(tmp_path, how):
	if how == "no port":
		port = "COM250" if sys.platform == "win32" else "/dev/no-such-port"
	elif sys.platform == "win32":
		pytest.skip("needs a pseudo-terminal for the dead Arduino")
	else:
		master, slave = pty() # nothing answers on the other end
		port = os.ttyname(slave)
	t0 = time.monotonic()
	try:
		proc = run_campy(tmp_path, port)
	finally:
		if how == "no answer":
			os.close(slave)
			os.close(master)
	out = proc.stdout
	assert proc.returncode == 1, out + proc.stderr
	if how == "no port":
		assert "Could not open the trigger Arduino's serial port {} (serialPort): ".format(port) in out, out + proc.stderr
	else:
		assert "The trigger Arduino on {} did not answer (no reply to the stop command 2,2,3,-1,-1,0 within 8 s). "\
			"Unplug its USB cable and plug it back in (or power-cycle it), then run campy again.".format(port) in out
		assert time.monotonic() - t0 > arduino.CHECK_TIMEOUT_S
	# Before anything started: no camera, no recording folder
	# no camera started: no line about Camera0 but the camera names campy says as it starts (campy/cameranames.py)
	assert not [line for line in out.splitlines() if "Camera0" in line and not line.startswith("!!")], out
	assert "Recording into" not in out, out
	assert sessions(tmp_path) == []


def test_ctrl_c_stops_the_check_and_campy(monkeypatch):
	monkeypatch.setattr(arduino, "RESEND_S", 0.1)
	port, t0 = Port(answer=None), time.monotonic()
	with pytest.raises(arduino.TriggerInterrupted) as e:
		monkeypatch.setattr(arduino.serial, "Serial", lambda **kwargs: port)
		arduino.OpenTriggers({}, {"serialPort": "COM7", "digitalPins": [2]},
			interrupted=lambda: time.monotonic() - t0 > 0.35)
	assert time.monotonic() - t0 < 1 # not the 8 s timeout
	assert str(e.value) == "Stopped (Ctrl-C) while checking the trigger Arduino on COM7, before any camera started: nothing was recorded."
	assert port.closed and 3 <= len(port.writes) <= 5


@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal and SIGINT")
def test_ctrl_c_during_the_check_stops_campy_at_once(tmp_path):
	import select, signal
	master, slave = pty() # nothing answers on the other end
	port = os.ttyname(slave)
	proc = start_campy(tmp_path, port)
	try:
		# Once the check has sent its first stop command, Ctrl-C
		heard = b""
		while b"2,2,3,-1,-1,0" not in heard:
			assert select.select([master], [], [], 60)[0], "campy sent no stop command"
			heard += os.read(master, 1024)
		t0 = time.monotonic()
		proc.send_signal(signal.SIGINT)
		out, err = proc.communicate(timeout=30)
		stopped = time.monotonic() - t0
	finally:
		proc.kill()
		os.close(slave)
		os.close(master)
	assert proc.returncode == 1, out + err
	assert stopped < 3, out # not the check's 8 s
	assert "Stopped (Ctrl-C) while checking the trigger Arduino on {}, before any camera started: "\
		"nothing was recorded.".format(port) in out, out
	assert "did not answer" not in out
	# no camera started: no line about Camera0 but the camera names campy says as it starts (campy/cameranames.py)
	assert not [line for line in out.splitlines() if "Camera0" in line and not line.startswith("!!")], out
	assert "Recording into" not in out, out
	assert sessions(tmp_path) == []


def test_an_external_trigger_is_recorded_as_not_started_by_campy(tmp_path):
	p = params()
	p.update(videoFolder=str(tmp_path / "rec"), startArduino=False)
	path = trigger.SaveStart(p, ["Camera0", "Camera1"], {}, None)
	record = json.loads(open(path).read())
	assert (record["triggerStarted"], record["startedBy"], record["readyBeforeTrigger"]) == (False, "external", [])
