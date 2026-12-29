"""
campy-update: whether a newer campy has been released, and the update to it.

  campy-update                    updates campy to the newest release, after saying what will change and asking (--yes: without)
  campy-update --back             takes the last update back: the version before it, without the internet
  campy-update --check            asks GitHub now whether there is a newer one, and says
  campy-update --alerts off       this computer isn't told of newer releases any more (on: told again, of a skipped one too)

campy-session's panel tells people too (Watch): a line on its page while nothing records, "campy 2.15.0 is out", with
a link to what changed. campy-acquire, run in a terminal, says it once its recording has ended well (Known), from
what this computer already knows: it never goes online itself.

What is asked, and what is sent. One address, https://github.com/olinesn/campy/releases/latest, which answers with a
redirect to the newest release's page: its last part is the version. It is GitHub's web address for this, not its API,
whose limit of 60 requests an hour is for all of an institution's computers behind one address together. The request says
"campy-update-check" as its program's name, and nothing about the user, the computer or its campy: no version, no
number that would tell two computers apart. (GitHub sees the network address it comes from, as any web site does.)
A pre-release is never the newest release there, so nobody is told of one.

How often. The panel asks once a day (EVERY_S), in a thread of its own, never while it records or starts to; the
answer is kept in ~/.campy/updates.json, so opening the panel again doesn't ask again. When there is no answer (no
internet, a proxy, GitHub down) it says nothing and asks again an hour later (RETRY_S) at the earliest. --check says why.

Who is told. A copy whose version (setup.py's) is older than the newest release's: so a pre-release, 2.15.0rc1, is told
of 2.15.0 and not of 2.14.0, and a copy on dev only once a release holds what it lacks, since dev takes a release's
version before that release is made. "Skip this version", on the page, is kept in updates.json too: the next version is told.

Off, for a computer: --alerts off (kept in updates.json), or CAMPY_UPDATE_CHECK=off in the environment. Then the panel
and campy-acquire neither ask nor tell. --check still does: it was asked to.

The update itself is campy/updater.py's: which copies of campy it takes, what it does to them, and how it goes back.
Nothing is ever updated unless somebody asked for it here or on the panel's page (FromPage), and never while one of campy's
programs runs (Running): they would be left with half of each version.
"""

import argparse, os, re, shutil, subprocess, sys, tempfile, threading, time
import urllib.error, urllib.parse, urllib.request

from campy import defaults, strictjson, updater

REPO = "https://github.com/olinesn/campy"
LATEST = REPO + "/releases/latest"
HOW = REPO + "/blob/dev/docs/install.md#updating-campy" # how to update
HELP = REPO + "/blob/dev/docs/install.md#when-it-says-it-cant"
AGENT = "campy-update-check"
EVERY_S = 24 * 3600 # the panel asks GitHub once a day
RETRY_S = 3600 # and after no answer, not before this long
LOOK_S = 60 # the panel's thread looks this often whether it is time to ask (and whether --alerts has changed)
FIRST_S = 5 # the panel opens first
TIMEOUT_S = 10
HOPS = 4 # redirects followed: a repository that was renamed sends one more
OFF_ENV = "CAMPY_UPDATE_CHECK"
MOST_CONFIGS = 40 # tried with a new version: each takes a second
NEWER, NO_ANSWER = 10, 1 # --check's exit codes, beside 0: this computer has the newest release (or a newer copy)


class CheckError(Exception):
	"""The newest release could not be told: why, in words for --check."""


# ------------------------------------------------------------------ asking GitHub

class _Stay(urllib.request.HTTPRedirectHandler):
	# A redirect is the answer: not followed
	def redirect_request(self, *args, **kwargs):
		return None


def Newest(url=None, timeout=TIMEOUT_S):
	"""
	The newest release's version, "2.15.0", from GitHub; CheckError when it can't be told. Only the version is taken from
	the answer, and only when it is one: what the page shows and links to is made from it here.
	"""
	url = url or LATEST
	home = urllib.parse.urlparse(url)
	opener = urllib.request.build_opener(_Stay) # with the computer's own proxy settings
	for _ in range(HOPS):
		request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": AGENT})
		try:
			with opener.open(request, timeout=timeout) as r:
				where = None
				said = "GitHub named no release ({} answered {}).".format(url, r.status)
		except urllib.error.HTTPError as e:
			where = e.headers.get("Location") if e.code in (301, 302, 303, 307, 308) else None
			said = "GitHub answered {} ({}).".format(e.code, e.reason)
			e.close()
		except (OSError, ValueError) as e: # URLError (no internet, no such host, a certificate), a timeout, a broken answer
			raise CheckError("GitHub could not be reached: {}.".format(getattr(e, "reason", None) or e)) from None
		except Exception as e: # http.client's own errors
			raise CheckError("GitHub's answer could not be read: {}: {}.".format(type(e).__name__, e)) from None
		if where is None:
			raise CheckError(said)
		url = urllib.parse.urljoin(url, where)
		at = urllib.parse.urlparse(url)
		if (at.scheme, at.netloc) != (home.scheme, home.netloc): # a network's sign-in page, say
			raise CheckError("GitHub's address answered from {} (a network's sign-in page?).".format(at.netloc or url))
		m = re.search(r"/releases/tag/([^/]+)$", at.path)
		if m:
			version = Final(urllib.parse.unquote(m.group(1)))
			if version is None:
				raise CheckError("GitHub's newest release isn't a version of campy's: {!r}.".format(m.group(1)[:40]))
			return version
	raise CheckError("GitHub sent the request on more than {} times.".format(HOPS))


def Final(tag):
	# "v2.15.0" -> "2.15.0"; None for a pre-release, or what is no version
	m = re.fullmatch(r"v?(\d{1,6}(?:\.\d{1,6}){1,3})", str(tag), re.ASCII)
	return m.group(1) if m else None


def Newer(version, than):
	"""Whether version is newer than than; False when either can't be read as one."""
	a, b = defaults.VersionKey(version), defaults.VersionKey(than)
	return a is not None and b is not None and a > b


def ReleasePage(version):
	# What changed: the release's page
	return "{}/releases/tag/v{}".format(REPO, version)


# ------------------------------------------------------------------ what this computer knows

def File():
	return os.path.join(os.path.expanduser("~"), ".campy", "updates.json")


def Load():
	"""
	updates.json: {alerts (false: off), skip (a version not to be told of), latest (the newest release, as last answered),
	checked (when it was answered), tried (when it was last asked), in seconds since 1970}. {} without one, or with a damaged one.
	"""
	try:
		with open(File(), encoding="utf-8") as f:
			known = strictjson.load(f)
	except (OSError, ValueError):
		return {}
	return known if isinstance(known, dict) else {}


def Save(**change):
	# These keys changed, the others kept as they are in the file now (campy-update may have changed them)
	from campy import session
	os.makedirs(os.path.dirname(File()), exist_ok=True)
	session.WriteJson(File(), dict(Load(), **change))


def Off(known=None):
	"""Why this computer isn't told of newer releases, or None."""
	if os.environ.get(OFF_ENV, "").strip().lower() in ("off", "0", "false", "no"):
		return "{} is {} in this computer's environment".format(OFF_ENV, os.environ[OFF_ENV].strip())
	if (Load() if known is None else known).get("alerts") is False:
		return "switched off with campy-update --alerts off"
	return None


def Ago(t, now):
	# Seconds since t; None when t is no time, or is still to come (the clock was set back)
	return now - t if isinstance(t, (int, float)) and not isinstance(t, bool) and t <= now else None


def Due(known, now):
	"""Whether it is time to ask GitHub again."""
	checked, tried = Ago(known.get("checked"), now), Ago(known.get("tried"), now)
	return (checked is None or checked >= EVERY_S) and (tried is None or tried >= RETRY_S)


def Installed():
	"""This copy's version, as it is on the disk now: setup.py's, or an installed package's."""
	from campy import manifest
	return manifest.SetupVersion(manifest.CampyRoot()) or manifest.PackageVersion("campy")


def NotFinished():
	"""
	What is left of an update by hand, or None: this environment runs campy from a folder (pip install -e) that has moved
	on to another version since, as after a git pull alone. A package the new version needs may then be missing.
	"""
	from importlib import metadata
	from campy import manifest
	root = manifest.CampyRoot()
	try:
		dist = metadata.distribution("campy")
		url = strictjson.loads(dist.read_text("direct_url.json") or "{}").get("url", "")
	except (metadata.PackageNotFoundError, OSError, ValueError, AttributeError):
		return None
	folder = urllib.request.url2pathname(urllib.parse.urlparse(url).path) if url.startswith("file:") else None
	now = manifest.SetupVersion(root)
	if not folder or not now or dist.version == now or not os.path.exists(folder) or not os.path.samefile(folder, root):
		return None
	return "This environment was last installed as campy {}, and its folder now holds {}: finish the update with pip " \
		"install -e . in {} (pip install --no-deps -e . in the environment for live tracking).".format(dist.version, now, root)


def ToTell(known, installed):
	"""The newer release this computer should be told of, from what it knows; or None."""
	latest = Final(known.get("latest"))
	if latest is None or Off(known) or not Newer(latest, installed) or known.get("skip") == latest:
		return None
	return latest


def Known():
	"""campy-acquire's line, once its recording has ended: what this computer already knows, or None."""
	installed = Installed()
	latest = ToTell(Load(), installed)
	return latest and "campy {} is out (this computer has {}). What changed: {}".format(latest, installed, ReleasePage(latest))


# ------------------------------------------------------------------ the panel's

class Watch:
	"""
	The panel's look for a newer release: a thread of its own, so that neither the page nor a recording waits for the
	internet. notice is what the page shows, {latest, text, url, how}, or None.

	busy: whether the panel records, starts to, or has anything still running: GitHub is not asked then. runs: which
	campy this is, for a copy that isn't simply a release (a branch, commits after it, changed files): the page says it.
	"""

	def __init__(self, busy=lambda: False, runs=None, now=time.time):
		self.busy, self.runs, self.now = busy, runs, now
		self.notice = None
		self.asked = None # when this panel last asked: updates.json may not be writable
		self.lock = threading.Lock()
		self.thread, self.stopped = None, threading.Event()

	def Start(self):
		self.Look() # what is known already: at once
		self.thread = threading.Thread(target=self.Run, name="campy update check", daemon=True)
		self.thread.start()
		return self

	def Stop(self):
		self.stopped.set() # not waited for: a request still out ends with the program

	def Run(self):
		wait = FIRST_S
		while not self.stopped.wait(wait):
			wait = LOOK_S
			try:
				self.Step()
			except Exception: # never the panel's trouble
				pass

	def Step(self):
		known = Load()
		mine = Ago(self.asked, self.now())
		if not Off(known) and Due(known, self.now()) and (mine is None or mine >= RETRY_S) and not self.busy():
			self.asked = self.now()
			Ask(self.now)
		self.Look()

	def Look(self):
		with self.lock:
			installed = Installed()
			latest = ToTell(Load(), installed)
			self.notice = None if latest is None else {"latest": latest, "url": ReleasePage(latest), "how": HOW,
				"text": "This computer has {}.".format(self.runs or installed)}

	def Skip(self):
		"""The page's "Skip this version": an error text, or None."""
		notice = self.notice
		if notice is None:
			return None # gone already: a second press, or updated meanwhile
		try:
			Save(skip=notice["latest"])
		except OSError as e:
			return "Could not write {}: {}.".format(File(), e)
		self.Look()
		return None


def Ask(now=time.time):
	"""Asks GitHub, and keeps the answer in updates.json. Without one, only that it was asked: why isn't said."""
	try:
		change = {"latest": Newest(), "checked": now()}
	except CheckError:
		change = {}
	try:
		Save(tried=now(), **change)
	except OSError:
		pass


# ------------------------------------------------------------------ what must have ended first

def Program(line):
	"""Which of campy's programs a command line is, or None: campy-acquire, python -m campy.live, ..."""
	if not line:
		return None
	own = re.compile(r"(campy-[a-z-]+?|iobox-d)(?:\.exe|-script\.pyw?|\.py)?", re.I)
	base = lambda path: re.split(r"[\\/]", path)[-1]
	m = own.fullmatch(base(line[0]))
	if m:
		return m.group(1).lower()
	if not re.match(r"python|pypy", base(line[0]), re.I):
		return None
	for n, arg in enumerate(line[1:], 1):
		if arg == "-m":
			return line[n + 1] if n + 1 < len(line) and re.match(r"campy\.", line[n + 1]) else None
		if not arg.startswith("-"):
			m = own.fullmatch(base(arg))
			return m.group(1).lower() if m else None
		if arg == "-c":
			return None
		# -W ignore, -X utf8: their value is the next one
	return None


def Running():
	"""
	campy's programs running on this computer, whoever started them: ["campy-live (pid 123)"]. Not this program, what
	started it and what it started itself (the panel's own).
	"""
	import psutil
	me = psutil.Process()
	try:
		mine = {me.pid} | {p.pid for p in me.parents()} | {p.pid for p in me.children(recursive=True)}
	except psutil.Error:
		mine = {me.pid}
	found = []
	for p in psutil.process_iter(["pid", "cmdline"]): # a process that can't be read has cmdline None
		name = Program(p.info["cmdline"])
		if name and p.info["pid"] not in mine:
			found.append("{} (pid {})".format(name, p.info["pid"]))
	return found


def Wait(running):
	return "These programs of campy's are running: {}. Let them finish, or stop them, then update.".format(updater.Listed(running))


def LivePython():
	# The registered live-tracking environment (campy-session register-live), and the one in the environment's variable
	from campy import session
	known = updater.Read(session.EnvsFile(), {})
	python = (known.get("live") or {}).get("python") if isinstance(known, dict) else None
	return [p for p in (os.environ.get("CAMPY_LIVE_PYTHON"), python) if p]


# ------------------------------------------------------------------ the panel's page

def Itself():
	"""How this module is started in a process of its own: with this copy of campy, also where it isn't installed (any more)."""
	from campy import manifest
	path = os.environ.get("PYTHONPATH")
	return [sys.executable, "-P", "-m", "campy.update"], dict(os.environ, PYTHONPATH=os.pathsep.join([manifest.CampyRoot()] +
		([path] if path else [])))


def Preparing(request):
	"""
	The panel's preparation (updater.Prepare), in a process of its own, so that a recording's Start can simply end it:
	request on its standard input, a line of JSON for each thing it does, and {job: path} or {refused: why} at the end.
	"""
	def out(**what):
		sys.stdout.write(strictjson.dumps(what) + "\n")
		sys.stdout.flush()
	from campy import manifest
	try:
		job = updater.Prepare(manifest.CampyRoot(), request["version"], live=request["live"], others=request["others"],
			configs=request["configs"], say=lambda text: out(say=text))
		out(job=os.path.join(job["folder"], "job.json"))
	except (updater.Refused, updater.Failed) as e:
		out(refused=str(e), unfit=isinstance(e, updater.Unfit))
	except Exception as e:
		out(refused="{}: {}. Nothing was changed.".format(type(e).__name__, e))
	return 0


class FromPage:
	"""
	The update from the panel's page: Ask (prepares it, and says what it will change), Cancel, Now (hands it over: the
	panel then closes), Back. The page gives no version or address: the version is the one the panel itself was told of by
	GitHub (Watch). busy: why the panel can't be closed now, or None. configs: the panel's configs, and the pythons they
	name. state: what the page shows.
	"""

	def __init__(self, watch, busy, configs=lambda: ([], [])):
		self.watch, self.busy, self.configs = watch, busy, configs
		self.lock = threading.RLock()
		self.state, self.process, self.job, self.command = None, None, None, None
		self.panel, self.rig = None, None # how to open the panel again, and the rig's lock (campy/panel.py)

	def Ask(self):
		"""An error text, or None: it is being prepared."""
		with self.lock:
			if self.watch.notice is None:
				return "There is no newer release to update to."
			running = Running()
			why = self.busy() or updater.Updating() or Halfway() or (Wait(running) if running else None)
			if why:
				return why
			if self.process is not None:
				return None
			version = self.watch.notice["latest"]
			self.job, self.state = None, {"state": "preparing", "to": version, "text": "Starting"}
			command, env = Itself()
			self.process = subprocess.Popen(command + ["--preparing"], env=env, stdin=subprocess.PIPE,
				stdout=subprocess.PIPE, creationflags=updater.NO_WINDOW, cwd=tempfile.gettempdir())
			threading.Thread(target=self.Read, args=(self.process, version), name="campy update", daemon=True).start()
		return None

	def Read(self, process, version):
		live = LivePython()
		configs, pythons = self.configs()
		request = {"version": version, "live": live, "others": [p for p in pythons if p not in live], "configs": configs}
		try:
			process.stdin.write(strictjson.dumps(request).encode("utf-8"))
			process.stdin.close()
		except OSError:
			pass
		end = None
		for line in process.stdout:
			try:
				said = strictjson.loads(line.decode("utf-8", "replace"))
			except ValueError:
				continue
			with self.lock:
				if self.process is not process:
					break # cancelled
				if "say" in said:
					self.state = dict(self.state, text=said["say"])
					running = Running()
					if running: # a recording started in a terminal, say: it comes first
						self.process, self.state = None, {"state": "refused", "to": version, "help": HELP, "unfit": False, "text": Wait(running)}
						End(process)
						return
				else:
					end = said
		process.wait()
		with self.lock:
			if self.process is not process:
				return
			self.process = None
			job = updater.Read(end["job"]) if end and "job" in end else None
			if job is None:
				self.state = {"state": "refused", "to": version, "help": HELP, "unfit": bool((end or {}).get("unfit")), "text": (end or {}).get("refused") or
					"The preparation ended without a word (exit code {}). Nothing was changed.".format(process.returncode)}
				return
			self.job = job
			self.state = dict(Summary(job), state="ready")

	def Cancel(self):
		"""The page's Not now, and a recording's Start: nothing was changed, and nothing goes on."""
		with self.lock:
			process, self.process, self.job, self.state = self.process, None, None, None
		if process is not None and process.poll() is None:
			End(process)
		return None

	def Now(self, back=False):
		"""An error text; or None, and command is what the panel hands over to once it has closed."""
		with self.lock:
			why = self.busy()
			if why:
				return why
			if self.panel is None:
				return "This panel was started inside a job of the rig's lock, so it can't close for an update and open again: " \
					"close it, and type campy-update in a terminal."
			if back:
				try:
					self.job = updater.Back()
				except (updater.Refused, updater.Failed) as e:
					return str(e)
			if self.job is None:
				return "There is no update prepared."
			job = self.job
			running = Running() # looked for before and after nothing more can start
			if not running:
				self.command = updater.Launch(job, panel=self.panel(), rig=self.rig)
				running = Running()
			if running:
				self.command = None
				updater.Free(job["clone"])
				return Wait(running)
			self.state = dict(Summary(job), state="closing")
			if back:
				Quiet(job["from"]["version"])
		return None


def End(process):
	# A process and all it started (git, pip)
	import psutil
	try:
		all_of_it = psutil.Process(process.pid).children(recursive=True) + [process]
	except psutil.Error:
		all_of_it = [process]
	for p in all_of_it:
		try:
			p.kill()
		except (OSError, psutil.Error):
			pass
	process.wait()


def Quiet(version):
	# A version taken back isn't said again at once
	try:
		Save(skip=version)
	except OSError:
		pass


def ConfigsNear():
	"""The configs campy-update tries the new version with: those in the folder it is typed in, and the rig profiles'."""
	from campy import configurator
	found = []
	for folder in (os.getcwd(), configurator.ProfileFolder()):
		try:
			found += [os.path.join(folder, name) for name in sorted(os.listdir(folder)) if name.lower().endswith((".yaml", ".yml"))]
		except OSError:
			pass
	return found[:MOST_CONFIGS]


def PythonsNamed(configs, args=()):
	"""The pythons that configs name for their live: and view: sections: environments of campy's, then."""
	from campy import session
	pythons = []
	for path in configs:
		try:
			config = session.Config(path, args)
		except Exception: # one that can't be used: nothing to name
			continue
		for section in (config.live, config.view):
			python = section.get("python") if isinstance(section, dict) else None
			if python and python not in pythons:
				pythons.append(python)
	return pythons


def Halfway():
	"""Why nothing else can be done first: the last update, or way back, didn't finish. None when it did."""
	last = updater.Last()
	if last is None or last.get("sure") or updater.CanGoBack(last) is None:
		return None
	return ("The last update of campy didn't finish, and campy may be left half changed. Go back to {} first: campy-update --back (or, in campy's own folder, python -m "
		"campy.update --back).").format(updater.CanGoBack(last))


def Summary(job):
	"""What an update will do, for a person to say yes to."""
	return {"from": job["from"]["version"], "to": job["to"]["version"], "defaults": job.get("defaults"), "notes": job.get("notes") or [],
		"envs": [{"label": env["label"], "packages": ["{} {}".format(name, version) if version else "without " + name
			for name, version in env["to"]["packages"].items()]} for env in job["envs"]]}


def Seen():
	"""The page's OK under the last update's end."""
	path = os.path.join(updater.Folder(), "history.json")
	history = updater.Read(path, [])
	if history:
		history[-1]["seen"] = True
		try:
			updater.Write(path, history)
		except OSError as e:
			return "Could not write {}: {}.".format(path, e)
	return None


def Ended():
	"""The last update, until the page's OK: {kind, from, to, ok, why, sure, at, log, notes, back (the version to go back to)}."""
	last = updater.Last()
	if last is None or last.get("seen") or updater.Updating():
		return None
	return dict({k: last.get(k) for k in ("kind", "ok", "why", "sure", "at", "log", "notes", "ended")}, back=updater.CanGoBack(last),
		**{"from": last["from"]["version"], "to": last["to"]["version"]})


# ------------------------------------------------------------------ campy-update

def Apart(argv):
	"""
	campy-update on Windows: all that loads anything pip may have to replace (psutil, yaml) runs in a process of its own,
	which has ended by the time the update runs. This one waits, in the same terminal, with nothing of theirs loaded.
	"""
	folder = tempfile.mkdtemp(prefix="campy-update-")
	hand = os.path.join(folder, "command.json")
	try:
		command, env = Itself()
		code = subprocess.call(command + list(argv) + ["--hand", hand], env=env)
		command = (updater.Read(hand) or {}).get("command")
	finally:
		shutil.rmtree(folder, ignore_errors=True)
	return code if command is None else updater.WaitFor(command)


def Update(yes=False, back=False, hand=None):
	"""campy-update's, and its exit code. hand: a file to leave the second half's command in, for Apart, instead of running it."""
	from campy import manifest
	try:
		running = Running()
		if running:
			raise updater.Refused(Wait(running))
		if updater.Updating():
			raise updater.Refused(updater.Updating())
		if back:
			job = updater.Back()
		else:
			if Halfway():
				raise updater.Refused(Halfway())
			installed = Installed()
			try:
				latest = Newest()
			except CheckError as e:
				raise updater.Refused("Nothing was changed. {}".format(e)) from None
			if not Newer(latest, installed):
				if NotFinished():
					raise updater.Refused(NotFinished())
				print("campy {} is on this computer, and the newest release is {}: nothing to update.".format(installed, latest))
				return 0
			configs = ConfigsNear()
			job = updater.Prepare(manifest.CampyRoot(), latest, live=LivePython(), others=PythonsNamed(configs), configs=configs, say=lambda text: print(text + " ...", flush=True))
	except (updater.Refused, updater.Failed) as e:
		print("campy-update: {}".format(e), file=sys.stderr)
		return 1
	what = Summary(job)
	print("\ncampy {} to {}{}".format(what["from"], what["to"], "" if back else ". What changed: " + ReleasePage(what["to"])))
	for env in what["envs"]:
		print("  in {}{}".format(env["label"], ", with " + ", ".join(env["packages"]) if env["packages"] else ""))
	for note in what["notes"]:
		print("  Not: " + note)
	if what["defaults"] is None and not back:
		print("  Which defaults change could not be read: see the release's page.")
	for d in what["defaults"] or []:
		print("  A default changes: {}, from {} to {}, for a config that doesn't set it. {}".format(d["key"], d["was"], d["now"], d["effect"]))
	print("Configs, profiles, calibrations and models stay as they are. If a step fails, campy goes back to {}.".format(what["from"]))
	if not yes:
		try:
			if input("Go on? [y/N] ").strip().lower() not in ("y", "yes"):
				print("Nothing was changed.")
				return 1
		except EOFError:
			print("\nNothing was changed: there is nobody to ask here (--yes goes on without asking).")
			return 1
	command = updater.Launch(job)
	running = Running()
	if running:
		updater.Free(job["clone"])
		print("campy-update: {}".format(Wait(running)), file=sys.stderr)
		return 1
	if back:
		Quiet(job["from"]["version"])
	if hand:
		updater.Write(hand, {"command": command})
		return 0
	return updater.WaitFor(command)


def Check():
	installed = Installed()
	try:
		latest = Newest()
	except CheckError as e:
		print("campy {} is on this computer. Whether a newer one is out could not be told: {}".format(installed, e))
		return NO_ANSWER
	try:
		Save(latest=latest, checked=time.time(), tried=time.time())
	except OSError as e:
		print("(Not kept: {} could not be written: {}.)".format(File(), e))
	off = Off()
	if installed is None:
		print("The newest campy release is {}. Which one this computer has could not be told.".format(latest))
	elif Newer(latest, installed):
		print("campy {} is out; this computer has {}.\n  What changed:  {}\n  How to update: {}".format(latest, installed,
			ReleasePage(latest), HOW))
	elif Newer(installed, latest):
		print("This computer's campy, {}, is newer than the newest release, {}.".format(installed, latest))
	else:
		print("campy {} is the newest release.".format(installed))
	left = NotFinished()
	if left:
		print(left)
	if off:
		print("The panel and campy-acquire don't say when a newer one is out: {}.".format(off))
	return NEWER if Newer(latest, installed) else 0


def Main(argv=None):
	p = argparse.ArgumentParser(prog="campy-update", description="Update campy, or say whether a newer one has been released (python -m "
		"pydoc campy.update). Alone, it updates campy to it: it says what will change, and asks first.")
	p.add_argument("--yes", action="store_true", help="update without asking")
	p.add_argument("--back", action="store_true", help="take the last update back: the version before it, without the internet")
	p.add_argument("--preparing", action="store_true", help=argparse.SUPPRESS) # the panel's (Preparing)
	p.add_argument("--hand", help=argparse.SUPPRESS) # Apart's
	p.add_argument("--check", action="store_true", help="ask GitHub now, and say. Exit code {}: a newer one is out; 0: "
		"none is; {}: GitHub gave no answer".format(NEWER, NO_ANSWER))
	p.add_argument("--alerts", choices=("on", "off"), help="whether campy-session's panel and campy-acquire say, on this "
		"computer and for this user, that a newer release is out (on unless switched off). Off, the panel doesn't ask GitHub either")
	args = p.parse_args(argv)
	if args.preparing:
		return Preparing(strictjson.loads(sys.stdin.buffer.read().decode("utf-8")))
	if not args.check and args.alerts is None:
		if sys.platform == "win32" and not args.hand:
			return Apart(sys.argv[1:] if argv is None else argv)
		return Update(yes=args.yes, back=args.back, hand=args.hand)
	if args.alerts is not None:
		try:
			Save(**({"alerts": True, "skip": None} if args.alerts == "on" else {"alerts": False}))
		except OSError as e:
			print("campy-update: could not write {}: {}".format(File(), e), file=sys.stderr)
			return NO_ANSWER
		if args.alerts == "off":
			print("This computer's panel and campy-acquire no longer say when a newer campy is out, nor ask GitHub. "
				"campy-update --check still does.")
		else:
			print("This computer's panel and campy-acquire say when a newer campy is out." + (" But {}: that still "
				"keeps them quiet.".format(Off()) if Off() else ""))
	return Check() if args.check else 0


if __name__ == "__main__":
	sys.exit(Main())
