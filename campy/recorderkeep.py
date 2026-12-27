"""
RECORDER's keeper: a small program that closes Avisoft RECORDER after the
cameras when campy-session can't, because it is gone.

campy-acquire records to its end even when campy-session is killed (Task
Manager, a crash, the panel's window closed). RECORDER did too, but only
campy-session closes it (campy/devices.py), so until December 2026 it then
recorded on after the cameras, about 1 MB/s for two channels, and held the
UltraSoundGate: the next start was refused until someone closed it by hand.

campy-session starts one keeper as it starts RECORDER (Keeper; python -m
campy.recorderkeep), apart from its own console or terminal, so that neither
a Ctrl-C there nor its window closing ends it (but under rig.py, panel's
rig_lock, everything ends with the window). While campy-session lives, the
keeper does nothing but wait, and campy-session never waits for it: without
it, the recording goes on as before.

How it knows that campy-session is gone: its standard input is a pipe, and
only campy-session holds the end that writes. However campy-session ends, the
system closes that end, and the keeper wakes. Before that, campy-session tells
it, a line of JSON each (Keeper.Tell):

- before RECORDER starts: the recording's folder, the avisoft: section,
  whether alerts and video are on, and what the command lines of RECORDER
  (recorder_args) and of the program RECORDER is kept open for (until_args)
  hold;
- recorder, until: their process ids, each as soon as it has started. until
  is campy-acquire, or with video off the Pico's session program;
- done: RECORDER has closed, or its start failed. The keeper then ends.

With campy-session gone and no done, the keeper (Keep) sends an alert, waits
for the cameras (or the Pico's session) to end, closes RECORDER as
campy-session does (avisoft.Avisoft.Stop) and writes its end into
avisoft.json. If RECORDER closes by itself meanwhile, or has to be killed, a
second alert says so at once. One that hangs isn't noticed while the cameras
record: nothing looks at what it writes. A program campy-session was starting as it was killed, and so
never named, is looked for by its command line. What the keeper did goes into
the recording's logs/recorder-keeper.log, which is there only then.
"""

import os, subprocess, sys, tempfile, time, traceback
from datetime import datetime

import psutil

from campy import avisoft, notify, strictjson

LOG = "recorder-keeper.log" # in the recording's logs folder
ALERT, AUDIO_ALERT = "session/gone", "session/gone-audio" # the alerts' keys: campy-session gone; then RECORDER, not as asked
LOOK_S = 3.0 # how long a program campy-session was starting as it was killed may take to be there
PULSE_S = 1.0 # after the cameras' last frame: the trigger's last sync pulse into the audio, as Devices.After waits
EVERY_S = 0.25


class Keeper:
	"""
	campy-session's side: the keeper's process, and what it is told. Nothing
	here raises or waits, and Tell, Done and LetGo do nothing before Start.
	"""

	def __init__(self):
		self.process, self.say = None, None

	def Start(self, python, say, **told):
		"""A keeper for one start of RECORDER, told what it needs to close it. say: a problem, for the page."""
		self.LetGo()
		self.say = say
		if sys.platform == "win32":
			apart = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
		else:
			apart = {"start_new_session": True}
		try:
			# In the temporary folder, so that it can't hold a recording's (campy/children.py); -P: no module is taken
			# from there. Unbuffered, so a line told is never lost with campy-session
			self.process = subprocess.Popen([python, "-P", "-m", "campy.recorderkeep"], stdin=subprocess.PIPE,
				stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, bufsize=0, cwd=tempfile.gettempdir(), **apart)
		except OSError as e:
			say("RECORDER's keeper didn't start ({}): if campy-session is killed, nothing closes RECORDER after the "
				"cameras. The recording goes on.".format(e))
			return
		self.Tell(**told)

	def Tell(self, **told):
		if self.process is None:
			return
		try:
			self.process.stdin.write((strictjson.dumps(told) + "\n").encode())
		except OSError as e:
			self.LetGo() # so it is said once
			self.say("RECORDER's keeper has ended ({}): if campy-session is killed, nothing closes RECORDER after the "
				"cameras. The recording goes on.".format(e))

	def Done(self):
		"""RECORDER has closed, or its start failed: nothing left to keep."""
		self.Tell(done=True)
		self.LetGo()

	def LetGo(self):
		"""The pipe closed. Without Done before it, the keeper takes over, as when campy-session is killed."""
		process, self.process = self.process, None
		if process is not None:
			try:
				process.stdin.close()
			except OSError:
				pass


# ------------------------------------------------------------------ the keeper's own process

def Runs(process):
	"""Whether psutil's process still runs: not another program that got its id since, nor one that has ended but that
	the program that started it hasn't collected yet (a zombie: the panel lives on after an error in a recording)."""
	try:
		if not process.is_running():
			return False
		# (Windows has no zombies, and psutil's status there reads every process: too much for each look)
		return sys.platform == "win32" or process.status() != psutil.STATUS_ZOMBIE
	except psutil.NoSuchProcess:
		return False
	except psutil.Error:
		return True # it is there, but says no more


class Recorder:
	"""RECORDER, which another program started, with what Avisoft.Stop uses of subprocess.Popen."""

	returncode = "unknown" # only the program that started it is told

	def __init__(self, process):
		self.process, self.pid = process, process.pid
		self.killed = False # it had to be, or that was tried

	def poll(self):
		return None if Runs(self.process) else self.returncode

	def wait(self, timeout):
		deadline = time.monotonic() + timeout
		while self.poll() is None:
			if time.monotonic() >= deadline:
				raise subprocess.TimeoutExpired("RECORDER USGH", timeout)
			time.sleep(0.05)
		return self.returncode

	def terminate(self):
		self.End(self.process.terminate)

	def kill(self):
		self.killed = True
		self.End(self.process.kill)

	def End(self, how):
		# psutil's errors as Popen's
		try:
			how()
		except psutil.NoSuchProcess:
			pass
		except psutil.AccessDenied:
			raise PermissionError(13, "Access is denied")


class Left(avisoft.Avisoft):
	"""RECORDER as campy-session left it: its end, in avisoft.json, says who saw to it (by)."""

	by = ""

	def Ended(self, text):
		return super().Ended(text + self.by)


def Opened(pid):
	"""[the process with this id], or [] when it has ended."""
	try:
		return [psutil.Process(pid)]
	except psutil.NoSuchProcess:
		return []


def Look(args, seconds=LOOK_S):
	"""The running processes whose command lines hold all of args, oldest first; looked for until there is one, for
	seconds at most."""
	deadline = time.monotonic() + seconds
	while True:
		found = []
		for process in psutil.process_iter():
			try:
				if set(args) <= set(process.cmdline()):
					found.append((process.create_time(), process.pid, process))
			except (psutil.Error, OSError):
				pass # another user's, or it has just ended
		if found or time.monotonic() >= deadline:
			return [process for _, _, process in sorted(found, key=lambda f: f[:2])]
		time.sleep(EVERY_S)


def Listen(pipe):
	"""What campy-session told, once it is gone; None when it said done, or was gone before it told anything."""
	told = {}
	for line in pipe:
		try:
			new = strictjson.loads(line)
		except ValueError:
			continue # cut short
		if "done" in new:
			return None
		for name in ("recorder", "until"):
			if new.get(name): # opened at once, before another program can have its id
				new[name] = Opened(new[name])
		told.update(new)
	return told or None


def Close(a):
	"""RECORDER closed as campy-session closes it (Avisoft.Stop), its end written: how it ended, as said."""
	a.by = "; {} by RECORDER's keeper, as campy-session was gone".format("asked" if a.Running() else "noted")
	recorder = a.proc
	if recorder is None:
		return a.Ended("it wasn't running")
	try:
		return a.Stop()
	except (OSError, subprocess.TimeoutExpired) as e:
		if recorder.poll() is None:
			said = "asked to close, then killed, but it still hasn't ended ({}): it may hold the UltraSoundGate and its " \
				"files until it has".format(e)
		else:
			said = "closed, but its end couldn't be written ({})".format(e)
		try:
			return a.Ended(said)
		except OSError:
			return said


def Keep(told):
	"""campy-session is gone, and RECORDER was its to close: closed once the cameras (or the Pico's session) end."""
	recording = told["recording"]
	name = os.path.basename(os.path.normpath(recording))
	log = os.path.join(recording, "logs", LOG)
	what, goes, their, have = ("The cameras", "record", "their", "they have") if told["video"] else ("The Pico's session",
		"goes", "its", "it has")

	def Say(text):
		try:
			with open(log, "a", encoding="utf-8") as f:
				f.write("{} {}\n".format(datetime.now().astimezone().isoformat(timespec="seconds"), text))
		except OSError:
			pass

	notifier = None
	if told["alerts"]:
		try:
			notifier = notify.Notifier(say=Say)
		except Exception as e: # RECORDER is closed all the same
			Say("The alerts didn't start: {}".format(e))

	def Alert(key, text):
		# Sent from the notifier's own thread, in order: it holds nothing up
		Say("Alert: " + text)
		if notifier is not None:
			try:
				notifier.Problem(key, text, notify.CRITICAL, remind=False)
			except Exception as e:
				Say("Could not send the alert: {}".format(e))

	gone = "campy-session is gone in the middle of the recording {}: it was killed or closed, or it ended with an error. " \
		.format(name)
	a = Left(told["section"], say=Say)
	a.folder, a.record = os.path.join(recording, avisoft.FOLDER), avisoft.Recorded(recording) or {}
	found = told["recorder"] if "recorder" in told else Look(told["recorder_args"])
	a.proc = Recorder(found[0]) if found else None
	if not a.Running() and a.record.get("stopped"):
		return # campy-session had closed it and written its end: it was killed just before it said done
	named = told.get("until") is not None
	until = told["until"] if named else Look(told["until_args"])
	goes_on = any(Runs(process) for process in until)
	waits = goes_on and a.Running()
	if waits:
		Alert(ALERT, gone + "{} {} on to {} end, and so does the audio. Once {} ended, RECORDER is closed. If it closes before "
			"that, or has to be killed, another alert says so; if it hangs, none does.".format(what, goes, their, have))
	while goes_on and a.Running():
		time.sleep(EVERY_S)
		if not any(Runs(process) for process in until):
			# One found by its command line can have started another that goes on, as chronic_control.py's start does
			until = [] if named else Look(told["until_args"], 0)
			goes_on = bool(until)
	if a.Running():
		time.sleep(PULSE_S)
	recorder, itself = a.proc, not a.Running()
	said = Close(a)
	Say("RECORDER USGH: {}".format(said))
	if not waits: # only now: RECORDER is closed first
		Alert(ALERT, gone + "{}. RECORDER USGH: {}.".format("{} {} on".format(what, goes) if goes_on else
			"Nothing else was recording", said))
	elif itself or recorder.killed:
		Alert(AUDIO_ALERT, "RECORDER USGH {} at {} in the recording {}, after campy-session had gone: {}. {}.".format(
			"closed by itself" if itself else "had to be killed", datetime.now().strftime("%a %I:%M %p").replace(" 0", " "),
			name, said, "{} {} on, without audio".format(what, goes) if goes_on else "{} had ended".format(what)))
	if notifier is not None:
		notifier.Finish(30, "RECORDER's keeper")


def Main():
	told = Listen(sys.stdin.buffer)
	if told is None:
		return
	try:
		Keep(told)
	except Exception: # nobody sees its output: into its log
		with open(os.path.join(told["recording"], "logs", LOG), "a", encoding="utf-8") as f:
			f.write("RECORDER's keeper failed:\n{}".format(traceback.format_exc()))


if __name__ == "__main__":
	Main()
