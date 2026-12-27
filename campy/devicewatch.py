"""
The devices' watch: campy-session's checks of the Pico, SpikeGLX and Avisoft
RECORDER (the config's pico:, spikeglx: and avisoft: sections,
campy/devices.py) while a panel recording runs, sent as alerts
(campy/notify.py: Slack direct messages) and written to the recording's
alerts-devices.log (LOG), as campy-acquire's recording watch (campy/watch.py)
does for the cameras into alerts.log.

alerts-devices.log is the devices' watch's own, as alerts-live.log is
campy-watch's (LUC3D-LIVE's luc3d_live/livewatch.py): each file has one writer. alerts.log is
one of campy-acquire's own files (newfiles.RecordingFiles), which it makes
only if the folder doesn't hold it yet. The watch then started as
campy-acquire did, so an alert it raised before campy-acquire had checked
the folder, into alerts.log as before December 2026, made campy-acquire
stop: "Stopped before recording: ... already holds a recording". With
video it now starts earlier still, once the devices have (Devices.Before),
before campy-live and campy-box start: campy-acquire claims only its own
files. The page's summary and its Warnings read all three logs
(endsummary.ALERT_LOGS).

It runs in campy-session's own loops (Session.WatchStarting while campy-live
and campy-box start, then Session.Watch, each every 0.1-0.2 s; checks every
EVERY_S), and reads what the panel's page shows (Devices.Status: the Pico's
status.json and SpikeGLX's command server, read at most every 2 s, and
SpikeGLX's file count, and what Devices.WatchAudio found of RECORDER), so
SpikeGLX is asked nothing more than before. In every recording with a Pico,
SpikeGLX or RECORDER:

  pico/ended       the Pico's session ended with an error (a board that
                   restarted mid-session says "ready": chronic_control.py
                   says so, and its outputs went low), its program
                   (chronic_control.py) stopped while the session ran, or
                   the session was stopped from outside the panel (its own
                   stop command): critical, once. Stop on the page is no
                   alert, nor the session's planned end
  spikeglx/stopped SpikeGLX answers, but its run has stopped while the
                   recording runs: critical; resolved if it runs again
  spikeglx/server  SpikeGLX's command server hasn't answered for SERVER_S
                   (30 s): a warning, critical after SERVER_CRITICAL_S
                   (2 min); resolved once it answers. (While one of
                   campy's steps talks to SpikeGLX, it isn't asked: busy)
  spikeglx/gate    SpikeGLX opened no file for a bout's gate: the gates
                   that rose (the Pico's plan, as the recording planned
                   it, and how far its session is) at least GATE_FILE_S
                   ago, against SpikeGLX's openings (spikeglx.Openings: its
                   files' _g<g>_t<t>, each once) since the watch began
                   (after the gate check's own file): critical, with
                   reminders; resolved when a later gate opens a file.
                   The pause between two bouts is no alert: only gates
                   that rose are counted
  avisoft/ended    RECORDER closed by itself while the recording ran (its
                   exit code, and any dialog it had shown): critical, once.
                   campy closing it at the end is no alert
  avisoft/still    RECORDER still runs but has written nothing for
                   avisoft.still_s (its ring buffer's pointer, with
                   avisoft.ring; else its .wav files): it may hang.
                   Critical; resolved once it writes again. One that
                   WatchAudio found and saw end between two checks is
                   raised and resolved at the next

With the Video switch off (no campy-acquire, so no recording watch), it also
does what that watch does for the recording as a whole:

  disk             free space on the recording's disk, every DISK_EVERY_S:
                   a warning below alertDiskFreeGB (disk/<folder>/low,
                   resolved above 1.1 times it); critical when the rest of
                   the Pico's plan, at spikeglx.write_mb_s while its gate
                   is open (Devices.NeedLeft), would take it below
                   stopAtFreeGB (disk/<folder>/full); and below
                   stopAtFreeGB, the recording is stopped, cleanly
                   (disk/stop): the Pico at once, then SpikeGLX's run,
                   whose last file then closes whole, as the panel's Stop
                   does. stopAtFreeGB 0: never stopped
  notes            the recording's start (info) and how it ended (Ended:
                   critical when the Pico failed, a gate got no file,
                   SpikeGLX's run stopped or the disk stopped it; a warning
                   when problems are still open), and the healthchecks.io
                   heartbeat, paused at the end

An error in a check is said once on the console, and sent once as a warning
(watch/<check>: its alerts are off while it fails), resolved once it works
again; the other checks go on, and so does the recording.
"""

import math, os, shutil, time

from campy import notify

EVERY_S = 2.0
DISK_EVERY_S = 10.0
GATE_FILE_S = 10.0 # how long after a gate rises SpikeGLX has to open its file (devices.GATE_FILE_S, the gate check's)
SERVER_S = 30.0 # SpikeGLX's command server silent this long: a warning
SERVER_CRITICAL_S = 120.0 # and this long: critical
FINISH_S = 30.0 # as the recording ends, how long the alerts get to go
LOG = "alerts-devices.log" # in the recording's folder: the watch's alone (never campy-acquire's alerts.log)
DiskUsage = shutil.disk_usage # (tests replace it: a disk that fills)


def DiskText(n):
	# As campy/watch.py's (not imported: campy-session doesn't load numpy). Rounded down: 1.996 GB is "1.99 GB"
	p = 2 if n < 10e9 else 1
	return "{:.{p}f} GB".format(math.floor(n / 1e9 * 10 ** p) / 10 ** p, p=p)


def Clock(seconds):
	"""Session seconds as "1:02:03" (or "2:03")."""
	seconds = int(max(0, seconds))
	h, m, s = seconds // 3600, seconds // 60 % 60, seconds % 60
	return "{}:{:02d}:{:02d}".format(h, m, s) if h else "{}:{:02d}".format(m, s)


def Plural(n, one, many=None):
	return "{} {}".format(n, one if n == 1 else many or one + "s")


class Problem:
	def __init__(self, severity, text):
		self.severity, self.text = severity, text


class DeviceWatch:
	"""
	One recording's watch of its devices. session: campy-session's Session
	(its folder, config, Problem; RequestStop through devices.Stop);
	devices: its Devices. video: whether cameras record (campy-acquire's
	watch then has the disk, the notes and the heartbeat). Start() once the
	devices have started (Devices.Before), Check() from campy-session's
	loops, Halt() before the devices are stopped (Devices.After), Ended()
	last (video off: the summary).
	"""

	def __init__(self, session, devices, video=True, notifier=None, clock=time.monotonic, disk_usage=None, say=None,
			openings=None):
		self.session, self.devices, self.video = session, devices, video
		self.clock = clock
		self.say = say or (lambda text: print(text, flush=True))
		self.disk_usage = disk_usage or (lambda path: DiskUsage(path))
		self.openings = openings # (folder) -> SpikeGLX's openings there (tests); else spikeglx.Openings
		config = session.config
		if notifier is None:
			notifier = notify.Notifier(say=self.say) if config.Value("alerts", True) else \
				notify.Notifier(channels=[], say=self.say)
		self.notifier = notifier
		self.folder = session.folder
		if self.folder:
			self.notifier.SetLog(os.path.join(self.folder, LOG))
		self.diskFree = float(config.Value("alertDiskFreeGB", 20)) * 1e9
		self.stopAt = float(config.Value("stopAtFreeGB", 2)) * 1e9
		self.problems = {} # key: Problem, open
		self.criticals = [] # the critical problems raised, in order (text): the end summary's
		self.errors, self.failing = set(), set()
		self.at = {} # check: when it last ran
		self.started = None
		self.halted = False
		self.stopped = None # why the watch stopped the recording (the disk), if it did
		self.picoSaid = False # pico/ended raised
		self.audioSaid = False # avisoft/ended raised
		self.audioStills = 0 # RECORDER's times of writing nothing raised as avisoft/still (Devices.audio_still_count)
		self.serverSince = None # since when SpikeGLX's command server hasn't answered
		self.gates = self.Gates()
		self.baseline = None # SpikeGLX's openings as the watch began (the gate check's file)
		self.missed, self.missedDue = 0, 0 # gates without a file, as last said, and the gates due then

	# ------------------------------------------------------------------ the plan

	def Gates(self):
		"""The gate's rises, in the Pico's session seconds, as the recording planned its bouts; [] without a Pico."""
		d = self.devices
		if d.pico is None or not d.length:
			return []
		try:
			settings = dict((d.settings or {}).get("settings") or d.pico.Settings(d.length))
			_, _, edges = d.pico.module.Plan(settings)
		except (Exception, SystemExit) as e:
			self.say("Devices' watch: the Pico's plan couldn't be read, so its gates aren't checked: {}".format(e))
			return []
		gate = getattr(d.pico.module, "GATE", 0)
		return sorted(t / 1e6 for t, channel, level in edges if channel == gate and level)

	def Openings(self):
		if self.devices.sglx is None or not self.folder:
			return None
		from campy import spikeglx
		folder = os.path.join(self.folder, spikeglx.FOLDER)
		return (self.openings or spikeglx.Openings)(folder)

	# ------------------------------------------------------------------ start, checks, end

	def Start(self):
		self.started = self.clock()
		self.recordingAt = time.time()
		try:
			self.baseline = self.Openings()
		except Exception as e:
			self.say("Devices' watch: could not count SpikeGLX's files: {}".format(e))
		if not self.video:
			self.Begun()
			self.notifier.Heartbeat()
		return self

	def Check(self, now=None, force=False):
		"""Every check due (each every EVERY_S; the disk every DISK_EVERY_S). force: all of them, now."""
		if self.halted:
			return
		now = self.clock() if now is None else now
		checks = [("pico", self.CheckPico, EVERY_S), ("spikeglx", self.CheckSpikeGLX, EVERY_S),
			("gate", self.CheckGates, EVERY_S), ("audio", self.CheckAudio, EVERY_S)]
		if not self.video:
			checks.append(("disk", self.CheckDisk, DISK_EVERY_S))
		status = None
		for name, check, every in checks:
			if not force and name in self.at and now - self.at[name] < every:
				continue
			self.at[name] = now
			if status is None:
				status = self.Status()
			self.Step(name, lambda: check(status, now))
		if not self.video:
			self.Step("heartbeat", self.notifier.Heartbeat)
		self.Step("alerts", self.notifier.Tick)

	def Status(self):
		try:
			return self.devices.Status() or {}
		except Exception as e:
			self.Failed("status", e)
			return {}

	def Halt(self):
		"""No more checks: the devices are being stopped (Devices.After), which is no problem."""
		self.halted = True

	def Ended(self, why=None, took=None, timeout=FINISH_S):
		"""
		The recording has ended (video off: why it didn't end cleanly, or None;
		took: its seconds): with the Video switch off, how it ended is said
		(urgent: ahead of the messages still waiting) and the heartbeat
		paused; then the alerts get up to timeout s to go.
		"""
		self.halted = True
		if not self.video:
			try:
				self.Summary(why, took)
			except Exception as e:
				self.say("Devices' watch: could not say how the recording ended: {}".format(e))
			self.notifier.Pause()
		self.notifier.Finish(timeout, "campy-session's devices' watch")

	def Step(self, name, call):
		# A check: an error is said once on the console, and sent as a warning (its alerts are off while it fails);
		# resolved once it works again
		try:
			call()
		except Exception as e:
			self.Failed(name, e)
			return
		if name in self.failing:
			self.failing.discard(name)
			self.Clear("watch/" + name, "The devices' watch's {} check works again.".format(name))

	def Failed(self, name, e):
		if name not in self.errors:
			self.errors.add(name)
			self.say("Devices' watch: the {} check failed: {}".format(name, e))
		self.failing.add(name)
		try:
			self.Raise("watch/" + name, notify.WARNING, "The devices' watch's {} check failed: {}. Its alerts are off "
				"while it fails; the recording goes on.".format(name, e), remind=False)
		except Exception:
			pass # the alerts themselves are what fails: said on the console

	# ------------------------------------------------------------------ problems: raised, cleared

	def Raise(self, key, severity, text, remind=True):
		problem = self.problems.get(key)
		if problem is None:
			self.problems[key] = Problem(severity, text)
			self.say("Alert: {}".format(text))
		else:
			if notify.LEVELS[severity] > notify.LEVELS[problem.severity]:
				self.say("Alert, worse: {}".format(text))
			problem.severity, problem.text = severity, text
		if severity == notify.CRITICAL and (not self.criticals or self.criticals[-1] != text):
			self.criticals.append(text)
		self.notifier.Problem(key, text, severity, remind=remind)

	def Clear(self, key, text=None):
		problem = self.problems.pop(key, None)
		if problem is not None:
			self.say("Alert resolved: {}".format(text or problem.text))
			self.notifier.Resolved(key, text)

	# ------------------------------------------------------------------ the Pico

	def PicoStatus(self, status):
		"""The Pico's status for this recording's session, or None (not started yet; status.json still an earlier
		session's or the gate check's blink)."""
		d = self.devices
		pico = (status or {}).get("pico")
		if d.pico is None or not d.pico_started or not pico or pico.get("mode") == "wiring":
			return None
		if (pico.get("started") or 0) < d.pico_started - 30:
			return None # an earlier session's
		return pico

	def BoutsText(self, pico):
		done = sum(1 for up in self.gates if up <= (pico.get("session_s") or 0))
		return "after {} of {}".format(done, Plural(len(self.gates) or pico.get("bouts") or 0, "bout"))

	def CheckPico(self, status, now):
		pico = self.PicoStatus(status)
		if pico is None or self.picoSaid or self.devices.stop_mode:
			return # a Stop from the page: the Pico ends as asked
		state = pico.get("state")
		if state in ("starting", "running") and not pico.get("alive"):
			text = ("The Pico's program (chronic_control.py) stopped while its session ran, {} ({}): the board may "
				"still run the bouts, but nothing follows it. On the PC, chronic_control.py status says more; "
				"chronic_control.py attach follows it again.".format(self.BoutsText(pico), Clock(pico.get("session_s")
				or 0)))
		elif state == "failed" or pico.get("error"):
			text = "The Pico's session ended with an error, {}: {}. See the Pico's log ({}).".format(
				self.BoutsText(pico), pico.get("error") or "no reason given", pico.get("log") or "session.out")
		elif state == "done" and pico.get("end_requested"):
			text = "The Pico's session was stopped from outside the panel (its stop command), {}.".format(
				self.BoutsText(pico))
		else:
			return
		self.picoSaid = True
		self.Raise("pico/ended", notify.CRITICAL, text + (" SpikeGLX and campy are still recording." if self.video
			else ""), remind=False)

	# ------------------------------------------------------------------ SpikeGLX

	def CheckSpikeGLX(self, status, now):
		d = self.devices
		sglx = (status or {}).get("spikeglx")
		if d.sglx is None or not sglx or not d.sglx_started:
			return
		if sglx.get("busy"):
			return # a step talks to SpikeGLX: not asked now
		if not sglx.get("answers"):
			if self.serverSince is None:
				self.serverSince = now
			silent = now - self.serverSince
			if silent >= SERVER_S:
				severity = notify.CRITICAL if silent >= SERVER_CRITICAL_S else notify.WARNING
				self.Raise("spikeglx/server", severity, "SpikeGLX's command server hasn't answered for {}: {}. Its run "
					"may still record the gates; campy can't tell, nor stop it at the end.".format(
					notify.Duration(silent), sglx.get("error") or "no answer"))
			return
		if self.serverSince is not None:
			self.serverSince = None
			self.Clear("spikeglx/server", "SpikeGLX's command server answers again.")
		if not sglx.get("running"):
			self.Raise("spikeglx/stopped", notify.CRITICAL, "SpikeGLX's run has stopped while the recording runs: "
				"the Pico's next bouts aren't recorded by SpikeGLX. Start a new recording, or Stop.")
		else:
			self.Clear("spikeglx/stopped", "SpikeGLX's run is running again.")

	def CheckGates(self, status, now):
		pico = self.PicoStatus(status)
		sglx = (status or {}).get("spikeglx") or {}
		if pico is None or not self.gates or self.baseline is None or sglx.get("openings") is None:
			return
		due = self.Due(pico, GATE_FILE_S)
		opened = sglx["openings"] - self.baseline
		missed = max(0, due - opened)
		if missed > self.missed:
			self.missed, self.missedDue = missed, due
			self.Raise("spikeglx/gate", notify.CRITICAL, "SpikeGLX opened no file for bout {}'s gate (of {}): {} of {} "
				"bouts' gates so far without one. Check SpikeGLX's trigger (TTL on the gate's line) and the gate's "
				"cable.".format(due, len(self.gates), missed, due))
		elif missed < self.missed or (missed and due > self.missedDue):
			# A later gate opened its file (or a late file came): resolved; a gate missed again is a new alert
			self.missed, self.missedDue = missed, due
			self.Clear("spikeglx/gate", "SpikeGLX opened a file for bout {}'s gate ({} of {} bouts' gates without "
				"one so far).".format(due, missed, due))

	def Due(self, pico, grace):
		# The gates that rose at least grace s ago in the Pico's session, before its end (a stop moves it earlier)
		t = (pico.get("session_s") or 0) - grace
		end = pico.get("ends_s")
		return sum(1 for up in self.gates if up <= t and (end is None or up < end))

	# ------------------------------------------------------------------ RECORDER

	def CheckAudio(self, status, now):
		# What Devices.WatchAudio found (Status' audio): RECORDER closed by itself, or writing nothing (a hang). Each
		# hang it counted (audio_still_count) is raised, even one over by now: WatchAudio looks every second, so a hang
		# a little longer than still_s can be found and be over between two of these checks (EVERY_S); then resolved
		# at once
		audio = (status or {}).get("audio")
		if not audio:
			return
		d = self.devices
		still = audio.get("still")
		if still or d.audio_still_count > self.audioStills:
			self.audioStills = max(self.audioStills, d.audio_still_count)
			self.Raise("avisoft/still", notify.CRITICAL, still or d.audio_still_text)
		if not still and "avisoft/still" in self.problems:
			self.Clear("avisoft/still", audio.get("still_over"))
		if audio.get("ended") and not self.audioSaid:
			self.audioSaid = True
			self.Raise("avisoft/ended", notify.CRITICAL, audio["ended"], remind=False)

	# ------------------------------------------------------------------ the disk (video off)

	def Path(self):
		path = self.folder
		while path and not os.path.isdir(path) and os.path.dirname(path) != path:
			path = os.path.dirname(path)
		return path

	def CheckDisk(self, status, now):
		if not self.folder:
			return
		free = float(self.disk_usage(self.Path()).free)
		where = "the disk with {}".format(self.folder)
		if self.stopAt > 0 and free < self.stopAt:
			if self.stopped is None:
				self.stopped = "only {} free on {} (stopAtFreeGB {:g})".format(DiskText(free), where, self.stopAt / 1e9)
				self.Raise("disk/stop", notify.CRITICAL, "Only {} free on {}: stopping the recording now, cleanly: the "
					"Pico at once, then SpikeGLX's run, so that its last file closes whole (stopAtFreeGB {:g}).".format(
					DiskText(free), where, self.stopAt / 1e9), remind=False)
				self.devices.Stop(self.session, "now")
			return
		key = "disk/{}".format(self.folder)
		if free < self.diskFree:
			self.Raise(key + "/low", notify.WARNING, "Only {} free on {} (alertDiskFreeGB {:g}).".format(DiskText(free),
				where, self.diskFree / 1e9))
		elif free > 1.1 * self.diskFree:
			self.Clear(key + "/low", "{} free on {}".format(DiskText(free), where))
		need = self.devices.NeedLeft(0) # the rest of the plan: SpikeGLX's files while the gate is open
		if not need:
			return
		left = free - need["total_b"]
		if left < self.stopAt:
			self.Raise(key + "/full", notify.CRITICAL, "{} has {} free, and the rest of the Pico's session needs "
				"about {} for SpikeGLX (spikeglx.write_mb_s): down to {} free before it ends.{}".format(
				where[0].upper() + where[1:], DiskText(free), DiskText(need["total_b"]), DiskText(self.stopAt),
				" campy will then stop the recording, cleanly." if self.stopAt > 0 else ""))
		elif left > 1.1 * self.stopAt + 1e9:
			self.Clear(key + "/full", "{} will last to the end of the recording ({} free)".format(
				where[0].upper() + where[1:], DiskText(free)))

	# ------------------------------------------------------------------ notes (video off)

	def Session(self):
		return os.path.basename(os.path.normpath(self.folder)) if self.folder else "the recording"

	def FreeText(self):
		try:
			return "{} free".format(DiskText(self.disk_usage(self.Path()).free))
		except Exception:
			return "Unknown space"

	def Begun(self):
		d = self.devices
		plan = (d.plan or {}).get("text") or "its plan"
		self.notifier.Note("Recording {} started, video off: the Pico's {}, and SpikeGLX's run; no cameras. The Pico "
			"starts {}. {}.".format(self.Session(), plan, "at its start time" if d.start_at else
			"when Start the Pico is pressed", self.FreeText()))

	def Summary(self, why, took):
		d = self.devices
		took = notify.Duration(took) if took is not None else "?"
		lines = []
		pico = self.PicoStatus(self.Status())
		if d.pico is not None:
			if not d.pico_started:
				lines.append("The Pico never started: no bout was recorded")
			elif pico is not None:
				done = self.Due(pico, 0)
				lines.append("The Pico: {} of {}{}".format(done, Plural(len(self.gates), "bout"), ", stopped {}".format(
					"after its bout" if d.stop_mode == "bout" else "early") if d.stop_mode else ""))
				opened = None
				try:
					now = self.Openings()
					opened = now - self.baseline if now is not None and self.baseline is not None else None
				except Exception:
					pass
				if opened is not None:
					lines.append("SpikeGLX: files for {} of {} bouts' gates".format(min(opened, done), done))
		lines.append("{} on the disk with {}".format(self.FreeText(), self.folder))
		still = [p.text for key, p in self.problems.items() if key != "disk/stop"]
		if still:
			lines += ["Still open as it ended:"] + ["- " + t for t in still]
		if self.stopped:
			head, severity = "Recording {} stopped by campy after {}: {}.".format(self.Session(), took, self.stopped), \
				notify.CRITICAL
		elif why:
			head, severity = "Recording {} (video off) ended after {}: {}.".format(self.Session(), took, why), \
				notify.CRITICAL
		elif self.criticals:
			head, severity = "Recording {} (video off) ended after {}, with problems:".format(self.Session(), took), \
				notify.CRITICAL
			lines += ["Critical while it recorded:"] + ["- " + t for t in self.criticals]
		elif still:
			head, severity = "Recording {} (video off) ended after {}, with problems still open:".format(
				self.Session(), took), notify.WARNING
		else:
			head, severity = "Recording {} (video off) ended after {}:".format(self.Session(), took), notify.INFO
		self.notifier.Note("\n".join([head] + ["- " + l if not l.startswith(("- ", "Still", "Critical")) else l
			for l in lines]), severity, urgent=True)
