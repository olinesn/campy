"""
campy-update: whether a newer campy has been released; installing it next to the one you have; and switching between them.

  campy-update                    installs the newest release in a folder of its own, says what using it will change, and asks
                                  whether to use it now (--yes: without asking)
  campy-update --versions         the versions on this computer, and which one is in use
  campy-update --use 2.14.0       uses another of them, without the internet
  campy-update --back             the same, with the one that was in use before this one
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

The rest is campy/updater.py's: where a version goes, how it is tried, and what using it changes. No version is ever moved,
replaced or deleted. Nothing is ever installed or switched unless somebody asked for it here or on the panel's page (FromPage), and never while one of campy's
programs runs (Running): they start programs of the other version.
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
HERE_S = 5
OFF_ENV = "CAMPY_UPDATE_CHECK"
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
		self.asked, self.answer = None, {} # when this panel last asked, and what it heard: updates.json may not be writable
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
		if not Off(known) and Due(known, self.now()) and (mine is None or mine >= (EVERY_S if self.answer else RETRY_S)) and not self.busy():
			self.asked = self.now()
			self.answer = Ask(self.now)
		self.Look()

	def Look(self):
		with self.lock:
			installed = Installed()
			known = Load()
			if self.answer.get("checked", 0) > (known.get("checked") if isinstance(known.get("checked"), (int, float)) else 0):
				known.update(self.answer) # it couldn't be written down
			latest = ToTell(known, installed)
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
	"""Asks GitHub, and keeps the answer in updates.json; it too, {}: none. Why there is none isn't said."""
	try:
		change = {"latest": Newest(), "checked": now()}
	except CheckError:
		change = {}
	try:
		Save(tried=now(), **change)
	except OSError:
		pass
	return change


# ------------------------------------------------------------------ what must have ended first

Program, Running = updater.Program, updater.Running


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
		([path] if path else [])), **{updater.USERS_PATH: path or ""})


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
			configs=request["configs"], folder=request["folder"], say=lambda text: out(say=text))
		out(job=os.path.join(job["folder"], "job.json"))
	except (updater.Refused, updater.Failed) as e:
		out(refused=str(e), unfit=isinstance(e, updater.Unfit))
	except Exception as e:
		out(refused="{}: {}. Nothing was changed.".format(type(e).__name__, e))
	return 0


class FromPage:
	"""
	Another version from the panel's page: Ask (gets the new release, or takes one that is here, tries it, and says what using
	it will change), Cancel, Now (hands it over: the panel then closes). The page gives no address: the new release is the one
	the panel itself was told of by GitHub (Watch), and any other is one of the panel's own list of what is on this computer
	(Here), of which the page says which. busy: why the panel can't be closed now, or None. configs: the panel's configs, and
	the pythons they name. state: what the page shows.
	"""

	def __init__(self, watch, busy, configs=lambda: ([], [])):
		self.watch, self.busy, self.configs = watch, busy, configs
		self.lock = threading.RLock()
		self.state, self.process, self.job, self.command = None, None, None, None
		self.panel, self.rig = None, None # how to open the panel again, and the rig's lock (campy/panel.py)
		self.listed, self.looked = [], None

	def Versions(self):
		"""Here(), for the page, which asks each second: looked for every few seconds."""
		if self.looked is None or time.monotonic() - self.looked > HERE_S:
			self.listed, self.looked = Here(), time.monotonic()
		return self.listed

	def Ask(self, folder=None):
		"""An error text, or None: it is being prepared. folder: one of Here()'s, for a version that is on this computer."""
		with self.lock:
			chosen = None
			if folder is not None:
				# After a switch that didn't finish, this panel's own version too: it isn't every environment's
				chosen = next((v for v in Here() if v["folder"] == folder and (not v["now"] or Halfway())), None)
				if chosen is None:
					return "That version isn't on this computer any more, or is the one in use."
			elif self.watch.notice is None:
				return "There is no newer release to install."
			running = Running()
			why = self.busy() or updater.Updating() or (None if chosen else Halfway()) or (Wait(running) if running else None)
			if why:
				return why
			if self.process is not None:
				return None
			version = chosen["version"] if chosen else self.watch.notice["latest"]
			self.job, self.state = None, {"state": "preparing", "to": version, "text": "Starting", "part": 0.01}
			command, env = Itself()
			self.process = subprocess.Popen(command + ["--preparing"], env=env, stdin=subprocess.PIPE,
				stdout=subprocess.PIPE, creationflags=updater.NO_WINDOW, cwd=tempfile.gettempdir())
			threading.Thread(target=self.Read, args=(self.process, version, chosen and chosen["folder"]), name="campy update",
				daemon=True).start()
		return None

	def Read(self, process, version, folder=None):
		live = LivePython()
		configs, pythons = self.configs()
		request = {"version": version, "folder": folder, "live": live, "others": [p for p in pythons if p not in live],
			"configs": configs}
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
					self.state = dict(self.state, text=said["say"], part=Part(said["say"], self.state["part"]))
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
			self.process = self.looked = None
			job = updater.Read(end["job"]) if end and "job" in end else None
			if job is None:
				self.state = {"state": "refused", "to": version, "help": HELP, "unfit": bool((end or {}).get("unfit")), "text": (end or {}).get("refused") or
					"The preparation ended without a word (exit code {}). Nothing was changed.".format(process.returncode)}
				return
			if not any(updater.SamePython(env["python"], sys.executable) for env in job["envs"]):
				self.state = {"state": "refused", "to": version, "help": HELP, "unfit": False, "text": "The Python this panel runs with, {}, has no "
					"campy installed from this folder, so the panel couldn't open again. Install it first (pip install -e . in campy's folder), or "
					"type campy-update in a terminal.".format(sys.executable)}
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

	def Now(self):
		"""An error text; or None, and command is what the panel hands over to once it has closed."""
		with self.lock:
			why = self.busy()
			if why:
				return why
			if self.panel is None:
				return "This panel was started inside a job of the rig's lock, so it can't close for this and open again: close it, and " \
					"type campy-update in a terminal."
			if self.job is None:
				return "There is nothing prepared."
			job = self.job
			running = Running() # looked for before and after nothing more can start
			if not running:
				try:
					self.command = updater.Launch(job, panel=self.panel(), rig=self.rig)
				except (updater.Refused, OSError) as e:
					return str(e)
				running = Running()
			if running:
				self.command = None
				updater.NotAfterAll(job)
				return Wait(running)
			self.state = dict(Summary(job), state="closing")
			Quiet(job)
		return None


# How far the preparation is as it says these, roughly by how long each takes: the download is most of it
PARTS = (("Looking at this copy", 0.03), ("Downloading campy", 0.1), ("Looking for the environments", 0.45), ("Downloading what installing", 0.5),
	("Trying campy", 0.55), ("Checking your configs", 0.95))


def Part(text, before):
	"""How far it is (0 to 1), for the page's bar: never less than before. Each environment it is tried in takes half of what is left."""
	part = next((part for start, part in PARTS if text.startswith(start)), before)
	return round(before + (0.93 - before) / 2 if text.startswith("Trying campy") and before >= part else max(before, part), 3)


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


def Quiet(job):
	# A version that somebody goes back from isn't said again at once. (One that didn't finish may be tried again)
	if job["kind"] == "back" and not job["half"]:
		try:
			Save(skip=updater.Other(job)["version"])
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
	return found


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


def Here():
	"""Every version of campy on this computer that belongs with this one (updater.Versions), for the page and --versions."""
	from campy import manifest
	return updater.Versions(manifest.CampyRoot())


def Halfway():
	"""Why nothing new can be installed first: a switch didn't finish. None when every environment has a whole campy."""
	from campy import manifest
	try:
		half = updater.Unfinished(manifest.CampyRoot())
	except updater.TooNew as e:
		return str(e)
	return half and ("The last switch between versions of campy didn't finish, and an environment may be without campy. Finish it first: "
		"campy-update --use {}  (or {}), or, when that doesn't start:  {}".format(half["from"]["version"], half["to"]["version"],
		updater.BackCommand(half["to"]["folder"])))


def Summary(job):
	"""What using a version will change, for a person to say yes to."""
	to, other, side = updater.Goal(job), updater.Other(job), job["side"]
	return {"kind": job["kind"], "from": other["version"], "to": to["version"], "folder": to["folder"],
		"stays": other["folder"], "defaults": job["defaults"], "notes": job["notes"], "envs": [{"label": env["label"],
		"packages": ["{} {}".format(name, version) for name, version in env["adds"]["packages"].items() if side == "to"]} for env in job["envs"]]}


def Seen():
	"""The page's OK under the last switch's end."""
	from campy import manifest
	history, last = updater.Entries(), updater.Last(manifest.CampyRoot())
	if last is not None:
		history[history.index(last)]["seen"] = True
		try:
			updater.Write(os.path.join(updater.Folder(), "history.json"), history)
		except OSError as e:
			return "Could not write {}: {}.".format(updater.Folder(), e)
	return None


def Ended():
	"""
	What the page says of the last switch: {kind, from, to, ok, why, sure, at, log, notes, lost, back (the version to go back
	to: version, folder)}. One that didn't finish, until every environment has a whole campy; else how it ended, until OK.
	"""
	from campy import manifest
	if updater.Updating():
		return None
	root = manifest.CampyRoot()
	try:
		job, last = updater.Unfinished(root), updater.Last(root)
	except updater.TooNew as e:
		return {"kind": "back", "ok": None, "sure": False, "at": None, "why": str(e), "notes": [], "lost": [], "log": updater.Folder(), "from": "?",
			"to": "(a newer version)", "command": None, "back": None}
	if job is not None:
		log = os.path.join(job["folder"], "log.txt")
		mine = last if last is not None and last.get("log") == log and not last.get("ok") else {}
		return {"kind": job["kind"], "ok": None, "sure": False, "at": None, "why": mine.get("why") or updater.CUT_OFF["why"], "notes": [],
			"lost": [], "log": log, "from": job["from"]["version"], "to": job["to"]["version"], "command": updater.BackCommand(
			job["to"]["folder"]), "back": {k: job["from"][k] for k in ("version", "folder")}}
	if last is None or last.get("seen"):
		return None
	back = updater.Before(root) if last["kind"] == "update" and last["ok"] else None
	return dict({k: last.get(k) for k in ("kind", "ok", "why", "sure", "at", "log", "notes", "lost", "checked")}, back=back and {k: back[k] for k in
		("version", "folder")}, **{"from": last["from"]["version"], "to": last["to"]["version"]})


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


def Chosen(use=None, back=False):
	"""The folder of the version that --use or --back means. Refused when there is none, or more than one."""
	from campy import manifest
	root, here = manifest.CampyRoot(), Here()
	if back:
		half, before = updater.Unfinished(root), updater.Before(root)
		if half is not None:
			return half["from"]["folder"]
		if before is None:
			raise updater.Refused("Which version was in use before this one isn't known here. Those on this computer, for --use:\n" + Table(here))
		return before["folder"]
	found = [v for v in here if v["version"] == use.lstrip("v") or updater.Same(v["folder"], use)]
	if len(found) > 1: # the one in use among them isn't what somebody asks for
		found = [v for v in found if not v["now"]]
	if len(found) != 1:
		raise updater.Refused("{} Those on this computer:\n{}".format("campy {} is here more than once: give its folder.".format(use) if found else
			"campy {} isn't on this computer (campy-update installs the newest release).".format(use), Table(here)))
	return found[0]["folder"]


def Table(here):
	return "\n".join("  {:<12} {:<7} {}".format(v["version"], "in use" if v["now"] else "", v["folder"]) for v in here)


def Update(yes=False, use=None, back=False, hand=None):
	"""campy-update's, and its exit code. hand: a file to leave the second half's command in, for Apart, instead of running it."""
	from campy import manifest
	try:
		running = Running()
		if running:
			raise updater.Refused(Wait(running))
		if updater.Updating():
			raise updater.Refused(updater.Updating())
		folder = latest = None
		if use is not None or back:
			folder = Chosen(use, back)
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
				print("campy {} is on this computer, and the newest release is {}: nothing to install.".format(installed, latest))
				return 0
		configs = ConfigsNear()
		def say(text):
			if Running(): # a recording started in another terminal meanwhile: it comes first
				raise updater.Refused(Wait(Running()))
			print(text + " ...", flush=True)
		job = updater.Prepare(manifest.CampyRoot(), latest, folder=folder, live=LivePython(), others=PythonsNamed(configs),
			configs=configs, say=say)
	except (updater.Refused, updater.Failed, OSError) as e: # OSError: a full disk, say, as it was prepared
		print("campy-update: {}".format(e), file=sys.stderr)
		return 1
	what = Summary(job)
	print("\ncampy {} is on this computer: {}".format(what["to"], what["folder"]))
	print("campy {} stays as it is, next to it: {}".format(what["from"], what["stays"]))
	if what["kind"] == "update":
		print("What changed: " + ReleasePage(what["to"]))
	print("Using {} changes:".format(what["to"]))
	for env in what["envs"]:
		print("  {} runs campy {}{}".format(env["label"], what["to"], ", with " + ", ".join(env["packages"]) + " added" if env["packages"] else ""))
	for note in what["notes"]:
		print("  Note: " + note)
	if what["defaults"] is None:
		print("  Which defaults differ could not be read: see the release's page.")
	for d in what["defaults"] or []:
		print("  A default is different: {}, {} instead of {}, for a config that doesn't set it. {}".format(d["key"], d["now"], d["was"],
			d["effect"]))
	print("Configs, profiles, calibrations and models stay as they are.")
	later = "campy {} stays in use. To use {} later:  campy-update --use {}".format(what["from"], what["to"], what["to"]) if not job["half"] else \
		"Nothing was changed, so the last switch still isn't finished, and an environment may be without campy. To finish it:  campy-update --use {}  " \
		"(or {})".format(job["from"]["version"], job["to"]["version"])
	if not yes:
		try:
			if input("Use campy {} now? [y/N] ".format(what["to"])).strip().lower() not in ("y", "yes"):
				print(later)
				return 1
		except EOFError:
			print("\nThere is nobody to ask here (--yes goes on without asking). " + later)
			return 1
	try:
		command = updater.Launch(job)
	except (updater.Refused, OSError) as e:
		print("campy-update: {}".format(e), file=sys.stderr)
		return 1
	running = Running()
	if running:
		updater.NotAfterAll(job)
		print("campy-update: {}".format(Wait(running)), file=sys.stderr)
		return 1
	Quiet(job)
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
	p = argparse.ArgumentParser(prog="campy-update", description="Install a newer release of campy next to the one you have, switch "
		"between them, or say whether a newer one is out (python -m pydoc campy.update). Alone, it installs the newest release in "
		"a folder of its own, says what using it will change, and asks first.")
	p.add_argument("--yes", action="store_true", help="use it without asking")
	p.add_argument("--versions", action="store_true", help="the versions on this computer, and which is in use")
	p.add_argument("--use", metavar="VERSION", help="use another version that is on this computer, without the internet")
	p.add_argument("--back", action="store_true", help="use the version that was in use before this one, without the internet")
	p.add_argument("--preparing", action="store_true", help=argparse.SUPPRESS) # the panel's (Preparing)
	p.add_argument("--hand", help=argparse.SUPPRESS) # Apart's
	p.add_argument("--check", action="store_true", help="ask GitHub now, and say. Exit code {}: a newer one is out; 0: "
		"none is; {}: GitHub gave no answer".format(NEWER, NO_ANSWER))
	p.add_argument("--alerts", choices=("on", "off"), help="whether campy-session's panel and campy-acquire say, on this "
		"computer and for this user, that a newer release is out (on unless switched off). Off, the panel doesn't ask GitHub either")
	args = p.parse_args(argv)
	if args.preparing:
		return Preparing(strictjson.loads(sys.stdin.buffer.read().decode("utf-8")))
	if args.versions:
		print(Table(Here()))
		return 0
	if not args.check and args.alerts is None:
		if sys.platform == "win32" and not args.hand:
			return Apart(sys.argv[1:] if argv is None else argv)
		return Update(yes=args.yes, use=args.use, back=args.back, hand=args.hand)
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
