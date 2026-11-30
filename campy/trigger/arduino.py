"""
Module for Python Serial communication with Arduino microcontroller to control trigger rate
Compile campy/trigger/trigger.ino to operate
Inputs (from config.yaml -> params):
	frameRate: rate in frames/sec to trigger
	serialPort: COM port on PC for Arduino, e.g. 'COM3'
Before any camera starts, campy checks that the Arduino answers (OpenTriggers)
"""

import re, serial
import time, logging
from campy import clock, configurator
from campy.utils.utils import Say

# The check: campy sends the stop command and waits for trigger.ino's answer.
# A command that comes while the sketch is still busy with another (below) is
# thrown away unanswered, so campy sends it again every RESEND_S.
CHECK_TIMEOUT_S = 8.0
RESEND_S = 1.0
ANSWER = re.compile(r"Frame rate set to: 0(\.0+)?(?![\d.])")
# After each command, trigger.ino waits a second for one more number (the
# last value ends the command: Stream's 1 s timeout), then 4 s (ResetTimer),
# then throws away whatever came meanwhile. The sketch an older campy flashed
# (campy_v03's, still on some rigs' Arduinos) waits 6 s there, and reads the
# check's last number with that 1 s timeout after it: about 7 s in all. So the
# start command goes out this long after the check's answer, with a second to
# spare, or the sketch never sees it (and no camera gets a frame).
START_AFTER_CHECK_S = 8.0
# Unless the sketch says this after its answer: the current trigger.ino takes a
# command campy marks (Command: a '!' first, a line end last) at once, with no
# second's wait for one more number and no 4 s, so the start can go out as soon
# as every camera is grabbing, and the first pulse comes at once. Older
# sketches, and upstream campy's, read a marked command as before (their
# Serial.parseFloat skips the '!', and the line end ends the last number) and
# never say it, so campy waits for them as before.
AT_ONCE = "Starts at once."


def Command(values):
	# What campy sends trigger.ino: the numbers, comma-separated, marked (AT_ONCE)
	return "!" + ",".join(str(v) for v in values) + "\n"


class TriggerError(Exception):
	pass


class TriggerInterrupted(TriggerError):
	# Ctrl-C during the check
	pass


def Pins(params):
	# One pin can be written without a list (digitalPins: 2), which len() refused
	pins = params["digitalPins"]
	return list(pins) if isinstance(pins, (list, tuple)) else [pins]


def OpenTriggers(systems, params, interrupted=lambda: False):
	"""
	Open the trigger's serial port and check that the Arduino answers, before
	any camera starts; TriggerError says why not, TriggerInterrupted if
	interrupted (Ctrl-C) meanwhile. Its answer replaces the 3 s campy used to
	wait for it blindly. StartTriggers sends the frame rate once every camera
	is grabbing.
	"""
	port = params["serialPort"]
	again = "Unplug its USB cable and plug it back in (or power-cycle it), then run campy again."
	try:
		connection = serial.Serial(port=port, baudrate=115200, timeout=0.1)
	except Exception as e:
		raise TriggerError("Could not open the trigger Arduino's serial port {} (serialPort): {}. Check that it is "
			"plugged in, that serialPort names it, and that no other program (the Arduino IDE's Serial Monitor, "
			"another campy) has it open. {}".format(port, e, again))
	try:
		pins = Pins(params)
		said = []
		systems["triggerCheckedAt"] = Check(connection, Command([len(pins)] + pins + [-1, -1, 0]),
			interrupted=interrupted, said=said)
		systems["triggerSaid"] = "".join(said) # WaitToStart adds the rest of its answer
	except TriggerInterrupted:
		connection.close()
		raise TriggerInterrupted("Stopped (Ctrl-C) while checking the trigger Arduino on {}, before any camera "
			"started: nothing was recorded.".format(port))
	except Exception as e:
		connection.close()
		raise TriggerError("The trigger Arduino on {} did not answer ({}). {}".format(port, e, again))
	systems["serial"] = connection
	Say("Trigger Arduino on {} answered.".format(port))
	return systems


def Check(connection, command, timeout=None, resend=None, interrupted=lambda: False, said=None):
	# Send the stop command until the sketch answers it. Returns when the
	# answer came (time.monotonic): the sketch says it as it reads the command.
	# Ctrl-C (interrupted) stops it within a read's timeout: TriggerInterrupted.
	# said (a list): gets what the sketch said, the answer included.
	timeout = CHECK_TIMEOUT_S if timeout is None else timeout
	resend = RESEND_S if resend is None else resend
	connection.reset_input_buffer() # what it said before campy asked
	t0 = time.monotonic()
	sent, heard = None, ""
	while True:
		if interrupted():
			raise TriggerInterrupted("interrupted")
		now = time.monotonic()
		if sent is None or now - sent >= resend:
			if now - t0 >= timeout:
				raise TriggerError("no reply to the stop command {} within {:g} s".format(command.strip("!\n"),
					timeout))
			connection.write(command.encode())
			sent = now
		heard = (heard + connection.read(256).decode("ascii", "replace"))[-1000:]
		if ANSWER.search(heard):
			if said is not None:
				said.append(heard)
			return time.monotonic()


def WaitToStart(systems, interrupted=lambda: False):
	# Until the sketch is done with the check's command: at once when it said
	# AT_ONCE, else START_AFTER_CHECK_S after its answer. False if interrupted
	# meanwhile. Meanwhile it keeps what the sketch says (triggerSaid): the rest
	# of its answer, which says whether it has a test LED and a sync output, and
	# starts at once (Knows)
	if "triggerCheckedAt" not in systems:
		return True
	while True:
		Listen(systems)
		if Knows(systems, AT_ONCE) or time.monotonic() >= systems["triggerCheckedAt"] + START_AFTER_CHECK_S:
			return True
		if interrupted():
			return False
		time.sleep(0.02)


def Listen(systems):
	# What the sketch said since, without waiting for more
	connection = systems.get("serial")
	try:
		waiting = connection.in_waiting if connection is not None else 0
		if waiting:
			systems["triggerSaid"] = (systems.get("triggerSaid", "") + connection.read(waiting).decode("ascii",
				"replace"))[-2000:]
	except Exception:
		pass


def Knows(systems, words):
	# Whether the sketch on the board has a feature, from its answer to the
	# check: the current trigger.ino says "Test LED off." and "Sync output
	# off." after it; an older sketch, or upstream campy's, says neither.
	# None when campy didn't hear the answer (no check).
	if "triggerSaid" not in systems:
		return None
	return words in systems["triggerSaid"]


def SyncRecord(sync, frameRate):
	"""
	sync.json's settings: what campy-syncmatch needs to work out every sync
	edge where trigger.ino made it. Board time 0 is the start of the trigger's
	first frame period: frame k's trigger rises at k x frame_period_us +
	frame_period_us // 2 (k from 0).
	"""
	from campy import syncmatch
	record = dict(sync, frame_period_us=syncmatch.TriggerPeriodUs(frameRate),
		hold_guard_us=syncmatch.HOLD_GUARD_US, hold_after_us=syncmatch.HOLD_AFTER_US, board="trigger.ino")
	return record


def StartTriggers(systems, params):
	if "serial" not in systems:
		return systems
	try:
		# Serialize pin length, IDs, frame rate, the test LED's pin and rate, and the sync output's pin, seed, pulse
		# (us) and gaps (ms), if any (trigger.ino reads them in this order; a sketch from before the test LED, or
		# the sync output, throws the rest away)
		frameRate = configurator.TriggerFrameRate(params)
		blinkPin, blinkHz = configurator.BlinkSettings(params)
		pins = Pins(params)
		serialList = [len(pins)] + pins + [frameRate, blinkPin, blinkHz]
		sync = configurator.SyncSettings(params)
		if sync is not None and Knows(systems, "Sync output") is False:
			Say("syncPin is {}, but the trigger Arduino on {} runs a sketch without the sync output (an older "
				"trigger.ino, or upstream campy's): it didn't say \"Sync output off.\" to campy's check. Recording "
				"without sync pulses, and without sync.json. Upload campy's current campy/trigger/trigger.ino to have "
				"them.".format(sync["pin"], params["serialPort"]))
			sync = None
		if blinkPin >= 0 and Knows(systems, "Test LED") is False:
			Say("blinkPin is {}, but the trigger Arduino on {} runs a sketch without the test LED (an older "
				"trigger.ino, or upstream campy's): the LED won't blink, and campy-synctest will find no blink in this "
				"recording. Upload campy's current campy/trigger/trigger.ino to have it.".format(blinkPin,
				params["serialPort"]))
		if sync is not None:
			serialList += [sync["pin"], sync["seed"], sync["width_us"], sync["min_gap_ms"], sync["max_gap_ms"]]
			systems["triggerSync"] = SyncRecord(sync, frameRate)
		systems["serialCommand"] = serialList
		serialString = Command(serialList)

		# Send command string, noting when, on hosttimes.npy's clock (trigger.json): kept only once it went out,
		# so a start that failed is never written down as started
		startedNs = clock.HostNs()
		systems["serial"].write(serialString.encode())
		systems["triggerStartedNs"] = startedNs

		Say("Arduino on port {} is triggering pins {} at {} fps{}{}."\
			.format(params["serialPort"], pins, frameRate,
				", and blinking the test LED on pin {} at {} Hz".format(blinkPin, blinkHz)
					if blinkPin >= 0 and Knows(systems, "Test LED") is not False else "",
				", with sync pulses on pin {} (seed {})".format(sync["pin"], sync["seed"]) if sync else ""))

	except Exception as e:
		systems.pop("triggerStartedNs", None)
		systems.pop("triggerSync", None)
		systems["triggerStartError"] = "{}: {}".format(type(e).__name__, e)
		Say("Could not start the trigger on {}: {}. No camera will get a frame: stop the recording (Ctrl-C), check "
			"the trigger Arduino's USB cable, and start again. trigger.json says the trigger did not start.".format(
			params["serialPort"], e))
	return systems


def StopTriggers(systems):
	if "serial" not in systems:
		return
	Say("Closing serial connection...")

	# Repeat the same Pyserial command, except encode frame rate as "-1" and the test LED as off; with nothing
	# after it, the sync output is off too
	if "serialCommand" in systems:
		pins = list(systems["serialCommand"])
		serialList = pins[:1 + int(pins[0])] + [-1, -1, 0]
		systems["serial"].write(Command(serialList).encode())

	# Close connection
	systems["serial"].close()
