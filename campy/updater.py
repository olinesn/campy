"""
Installs a newer release of campy next to the one in use, each version in a folder of its own, and switches between them.

campy-update (campy/update.py) and campy-session's panel are the ways in.

  <campy>-versions/2.15.0/   beside the campy folder that git clone made: a version, whole, as it was released. The folder
                             in use is only read; nothing of it is moved, replaced or deleted, and no version ever is.
  using a version            pip install --no-deps -e <its folder>, in every environment that runs the one in use now. That
                             is all a switch does, so going back is the same thing again, from a list of what is here.

The work is in two halves:

  Prepare   while campy still runs. Changes nothing it runs from: it gets the release (Get) unless it is here already, finds
            the environments, and tries that version in each, from its folder. No internet, or a package that isn't to be
            had, ends here. A newer version that breaks what works now is refused; an older one is somebody's wish: said.
  Work      once campy's programs have closed: Windows locks the files of a running program. It is a program of its own, a
            copy of this file outside campy (standard library only), given a job file. If a step fails, every environment
            goes back to the version before, without the internet. Then the panel opens again.

One record for each switch: its job.json. It holds the two versions, "from", which was in use and worked, and "to", the other
one, and both keep their places for as long as the switch isn't finished, however often it is tried and in whichever
direction (side): "from" is always the one that is safe to go back to. What differs with the direction is there for both: the notes
(notes, turned), and the tools that pip built each version with (tools). Nothing rewrites it once the switch has begun. What an
environment has now is read from what pip wrote there (Whole). (Until 1 January 2027 the way back was a job of its own, with
the two changed about: the version whose check had failed was then taken for the one that had worked.)

The second half is an installer (Main): while the panel is closed it serves a page of its own at the panel's address
(Installer, campy/installerpage.py), with the steps, how far it is, and Stop. The work itself runs in another process that it
watches (Attempt). There is one way back: the work's own, in the same process (and the same job of a rig's lock) when a step
fails or Stop was pressed; the installer starts the work again for it only when that process has died. When the way back fails
as well, the installer asks. Stop waits for the step that runs: a pip that is killed leaves half a campy.
When the installer itself is gone (the computer went off), the desktop has an icon, "Finish installing campy", put there
before the first change and taken away once every environment is whole: it opens the installer again, from a sound copy of
this file, whether or not any campy starts.

Which copies (Copy): a clone whose origin is github.com/olinesn/campy, with no changed files and no commits of its own,
whose commit is an ancestor of the release's, and the release's an ancestor of the official master.

Which environments (Environments): those whose installed campy is the folder in use (pip install -e), among this one, the
registered live-tracking one (~/.campy/envs.json), those the configs name, conda's, and the usual places of venvs. One that
runs another of the versions here was set so by somebody: named, and left. One it can't change is named, with the command to
type in it. The versions share the environments: camera software (PySpin) is installed there by hand.

What is installed: campy alone. Another package only when setup.py's list has changed: the changed lines, in an environment
that had all of the old list, that has the package itself, or where something that works now would stop without them. A
package is only ever added: when the release needs another version of one that is there, or one that would stand in front of
one that is there (Clashes), nothing is changed and the command to type is said. An added one stays when campy goes back.

What is checked (Probe, Takes): in each environment, which of campy's modules import, and campy-acquire --help; and which
configs campy-config accepts. "import campy" alone proves nothing: its __init__ imports nothing.

~/.campy/updates/ holds:
- a folder for each switch: job.json; the packages it adds; log.txt; and, while it runs, status.json (what the page shows), begun
  (the work's process), stop, and result.json;
- unfinished-<...>.json, from before the first change until every environment has a whole campy again (Unfinished);
- history.json: how each one ended, for the page, and for campy-update --back (Before);
- updating.json while one runs, with the time in it, by this computer's clock, every few seconds (Updating): campy-acquire,
  campy-live and campy-session then don't start. A second one is in the versions' .git, for the other users of the same copy;
- installer.json while an installer is open: its page's address;
- back/, a sound copy of this file: python back/updater.py --installer (the desktop icon's) or --back (a terminal's), which
  work also when campy itself can't start.
The folder is its user's alone: the panel's key is in it.

These files, and campy-versions/versions.json, are read by every version of campy on the computer, older ones too: each says
"format". Something new in them needs no new number; a change to what is there does (FORMAT), and a reader that meets a higher
one than its own says so, or passes it over, instead of guessing (docs/development.md).
"""

import ast, base64, csv, hashlib, http.server, os, re, secrets, shutil, signal, socket, subprocess, sys, sysconfig, tempfile, threading, time, webbrowser, zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from urllib.request import url2pathname
import urllib.request

if __package__:
	from campy import children, installerpage, strictjson
else: # run as a copy of this file (Launch), with copies of these beside it: never the campy being changed
	import children, installerpage, strictjson

OFFICIAL = "github.com/olinesn/campy"
FRESH_S = 60 # an updating.json touched this recently: an update runs
BEAT_S = 5
MOST_CONFIGS = 500 # tried with a new version
KEEP = 3 # switches whose folders (their logs) are kept, and as many that were prepared and never begun
FORMAT = 1 # of the files that other versions of campy read too
STOP_S = 30 # Stop waits this long for the step that runs, which then is ended
INSTALL_S = 10 # what pip takes for an environment, about
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Refused(Exception):
	"""This copy can't be updated, and nothing was changed: why, and what to do."""


class TooNew(Refused):
	"""A file that a newer campy wrote, in a way that this one doesn't know."""


class Unfit(Refused):
	"""The release itself doesn't work on this computer: updating by hand would only break campy here."""


class Failed(Exception):
	"""A step of the update failed."""


# ------------------------------------------------------------------ campy's programs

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
	args = iter(line[1:])
	for arg in args:
		if arg == "-m":
			name = next(args, "")
			return name if name.startswith("campy.") else None
		if arg == "-c":
			return None
		if arg in ("-W", "-X", "--check-hash-based-pycs"):
			next(args, None) # its value
		elif not arg.startswith("-"):
			m = own.fullmatch(base(arg))
			return m.group(1).lower() if m else None
	return None


def Running():
	"""
	campy's programs running on this computer, whoever started them: ["campy-live (pid 123)"]. Not this program, what
	started it and what it started itself (the panel's own).
	"""
	try:
		import psutil
	except ImportError: # an environment half installed: the way back can't look, and goes on
		return []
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


# ------------------------------------------------------------------ files

def Folder():
	return os.path.join(os.path.expanduser("~"), ".campy", "updates")


def Read(path, default=None):
	try:
		with open(path, encoding="utf-8") as f:
			return strictjson.load(f)
	except (OSError, ValueError):
		return default


def Known(said):
	"""Whether this campy knows the way in which a file that it has read (said) was written."""
	at = said.get("format", 1) if isinstance(said, dict) else 1
	return isinstance(at, int) and at <= FORMAT


def Write(path, value, mode=0o600, lasting=False):
	# In one step, readable by its user only (mode), and tried again a moment on Windows, where a reader has it open. lasting: it
	# is on the disk itself when this returns, for a power cut in the next moment
	tmp = "{}.{}.{}.tmp".format(path, os.getpid(), threading.get_ident())
	with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
		strictjson.dump(value, f, indent=1)
		if lasting:
			f.flush()
			os.fsync(f.fileno())
	os.chmod(tmp, mode)
	for attempt in range(40):
		try:
			os.replace(tmp, path)
			if lasting:
				Lasting(os.path.dirname(path))
			return
		except PermissionError:
			time.sleep(0.05)
	os.remove(tmp)
	raise PermissionError("could not write {}".format(path))


def Lasting(path):
	# A file, or a folder's list of names, on the disk itself. (Windows writes a folder's list by itself, and opens none)
	if os.path.isdir(path) and sys.platform == "win32":
		return
	at = os.open(path, os.O_RDONLY if sys.platform != "win32" else os.O_RDWR)
	try:
		os.fsync(at)
	finally:
		os.close(at)


def Home():
	# ~/.campy/updates, made: its user's alone (on Windows the user's folder already is)
	os.makedirs(Folder(), exist_ok=True)
	os.chmod(Folder(), 0o700)
	return Folder()


def Stamp():
	return datetime.now().astimezone().isoformat(timespec="seconds")


def UpdatingFile():
	return os.path.join(Folder(), "updating.json")


def Marks(clone):
	"""The files that say an update runs: this user's, and one in the clone's own git folder, for others who use the copy."""
	dot = os.path.join(clone, ".git")
	if os.path.isfile(dot): # a worktree's: it names its folder
		try:
			with open(dot, encoding="utf-8") as f:
				dot = os.path.join(clone, f.read().strip().partition("gitdir:")[2].strip())
		except OSError:
			pass
	return [UpdatingFile()] + ([os.path.join(dot, "campy-updating.json")] if os.path.isdir(dot) else [])


def Updating():
	"""Why campy can't start now: its version is being changed. None when it isn't. Every program of campy's that records asks."""
	for mark in Marks(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))):
		said = Read(mark)
		if not isinstance(said, dict):
			continue
		# By the time in it, this computer's clock (a file server has a clock of its own); or the file's, touched where a full
		# disk took no new one. Older: it ended without a word, which keeps nobody from recording
		beats = [said.get("beat"), os.stat(mark).st_mtime if os.path.exists(mark) else None]
		if any(isinstance(beat, (int, float)) and -FRESH_S < time.time() - beat < FRESH_S for beat in beats):
			return "campy is being updated on this computer (to {}): start it again once that has finished, in a minute or two.".format(
				said.get("to") or "another version")
	return None


def Announce(folders, to):
	"""Nothing of campy's starts from now on: folders are the versions that are changed between."""
	Home()
	for mark in MarksOf(folders):
		Write(mark, {"to": to, "pid": os.getpid(), "beat": time.time()}, mode=0o644) # the other users' programs read it


def MarksOf(folders):
	return list(dict.fromkeys(mark for folder in folders for mark in Marks(folder)))


def Both(job):
	return [job["from"]["folder"], job["to"]["folder"]]


def Free(folders):
	"""Lets campy's programs start again."""
	for mark in MarksOf(folders):
		try:
			os.remove(mark)
		except OSError:
			pass


def UnfinishedFile(root):
	# One for each campy folder with its versions
	return os.path.join(Folder(), "unfinished-{}.json".format(hashlib.sha256(Place(root).encode("utf-8", "surrogatepass")).hexdigest()[:12]))


def Begin(job):
	"""An environment may be without a whole campy from now on, until Finished."""
	Home()
	note = {"format": FORMAT, "job": job["folder"]}
	if Read(UnfinishedFile(job["to"]["folder"])) == note:
		return # said already, by an earlier try: that one is on the disk, which may be full by now
	if hasattr(os, "sync"):
		os.sync() # the new version's own files too: git doesn't wait for the disk
	Write(UnfinishedFile(job["to"]["folder"]), note, lasting=True)


def Finished(job):
	"""
	Every environment has a whole campy again. What pip wrote is on the disk itself before the note goes: a power cut in the next
	seconds would else leave empty files, and nothing that says so. (A file taken away: that works on a full disk too.)
	Whether there was one, and it was this that took it away.
	"""
	path = UnfinishedFile(job["to"]["folder"])
	if os.path.exists(path):
		Settle(job)
		try:
			os.remove(path)
			return True
		except FileNotFoundError:
			pass
	return False


def Settle(job):
	"""campy's files in each environment, and those of the packages that were added, on the disk itself."""
	for env in job["envs"]:
		paths = [env["site"], env["scripts"]]
		for record in Inside(env["site"]):
			name = os.path.basename(record)
			if name.endswith(".dist-info") and Name(name.split("-")[0]) in {"campy"} | {Name(n) for n in env["adds"]["packages"]}:
				paths += [record] + [os.path.join(env["site"], *row[0].split("/")) for row in Rows(record) or []]
		for path in paths:
			try:
				Lasting(path)
			except OSError: # a program that runs, on Windows; or one of no importance that somebody has deleted
				pass


def Unfinished(root):
	"""The job of a switch that didn't finish, among this campy's versions; None when every environment is whole. May raise TooNew."""
	job = Noted(UnfinishedFile(root))
	if job is None or Updating():
		return job
	side = Whole(job)
	if side in ("from", "other"): # the version that worked before it began; or somebody has mended it by hand
		gone = Absent(job)
		if Finished(job) and gone: # its switch ends without it: that is said, once
			try:
				folder = job["from"]["folder"] if side == "from" else Runs(next(env for env in job["envs"] if env not in gone)["site"])
				Record(job, {"ok": side == job["side"], "why": CUT_OFF["why"], "at": (About(folder) or job["from"])["version"], "sure": True, "lost": []},
					folder)
			except OSError:
				pass
		NoIcons()
		return None
	return job # also with the new version everywhere: whether it works was never found out, or it was found not to


def Noted(path):
	"""
	The job that an unfinished-<...>.json names; None when there is no such file. One that is there and can't be read (a disk that
	lost it) still says that a switch didn't finish: the newest of this campy's then.
	"""
	half = Read(path)
	job = Read(os.path.join(half["job"], "job.json")) if isinstance(half, dict) and isinstance(half.get("job"), str) else None
	if not Known(half) or not Known(job):
		raise TooNew("A newer campy than this one has begun to switch between versions, and it didn't finish. Finish it with the icon "
			"“{}” on the desktop, or in a terminal:  python \"{}\" --back".format(ICON, BackFile()))
	if job is None and os.path.exists(path):
		for folder in reversed(Inside(Folder())):
			job = Read(os.path.join(folder, "job.json"))
			if isinstance(job, dict) and "to" in job and Known(job) and UnfinishedFile(job["to"]["folder"]) == path:
				return Renewed(job)
		return None
	return job and Renewed(job)


def Renewed(job):
	"""A switch's record, each of its two versions with the number that its folder has now: after a git pull there, pip gives that one."""
	return dict(job, **{side: dict(job[side], version=(About(job[side]["folder"]) or job[side])["version"]) for side in ("from", "to")})


def Absent(job):
	"""The environments of a switch that aren't there now: deleted, or on a disk that isn't connected, which nobody can tell apart."""
	return [env for env in job["envs"] if not os.path.isfile(env["python"])]


def AbsentNote(env, folder):
	asked = {"exe": env["python"], "pip": env["pip"][:1] == [env["python"]]}
	return "{} isn't there now ({}), so it was left as it is. If it is on a disk that isn't connected, type this once it is:  {}".format(
		env["label"], env["python"], Command(asked, folder))


def AbsentNotes(job, result):
	return [AbsentNote(env, (Goal(job) if result["ok"] else job["from"])["folder"]) for env in Absent(job)]


def Whole(job):
	"""
	Which version the job's environments all have, whole: "to", "from" or "other"; None when they don't have the same one, or
	one has none, or they have one that an earlier switch left without its check having passed (doubted). Read from what pip wrote
	there, its list of files last: cheap, since the page asks each second.
	"""
	envs = [env for env in job["envs"] if os.path.isfile(env["python"])]
	if any(HalfThere(env, wheel) for env in envs for wheel in Added(env)):
		return None
	runs = [Runs(env["site"]) for env in envs]
	if None in runs or not runs or any(not Same(runs[0], folder) for folder in runs):
		return None
	side = next((side for side in ("to", "from") if Same(runs[0], job[side]["folder"])), "other")
	return None if side == "other" and any(Same(runs[0], folder) for folder in job.get("doubted", [])) else side


def Runs(site):
	"""The folder that an environment's campy runs from (pip install -e), when it is whole; else None."""
	found = Records(site)
	if len(found) != 1 or Orphans(site):
		return None
	url = (Read(os.path.join(found[0], "direct_url.json")) or {}).get("url") or ""
	return PathOf(url) if url.startswith("file:") else None


def Records(site):
	return [path for path in Inside(site) if re.fullmatch(r"campy-[^-]+\.dist-info", os.path.basename(path).lower())]


def Rows(record):
	"""pip's list of a package's files: [[path, hash, size]]; None when it can't be read, or isn't whole."""
	try:
		with open(os.path.join(record, "RECORD"), encoding="utf-8", newline="") as f:
			text = f.read()
		return [(row + ["", ""])[:3] for row in csv.reader(text.splitlines()) if row] if text.endswith("\n") else None
	except (OSError, ValueError, csv.Error):
		return None


HASHES = {} # {a file: (its size and time, its sha256)}: an added package can be large, and the page asks each second


def Hash(path):
	told = os.stat(path)
	told = (told.st_size, told.st_mtime_ns)
	if HASHES.get(path, (None,))[0] != told:
		with open(path, "rb") as f:
			HASHES[path] = told, base64.urlsafe_b64encode(hashlib.sha256(f.read()).digest()).decode().rstrip("=")
	return HASHES[path][1]


def Installed(record):
	"""
	The files that pip says it installed with a package (campy, or one that a switch added), when all of them are there, as it wrote them; None when they aren't, or the
	list isn't whole: pip writes it last, and removes what is on it first of all, so a stop in either leaves one of the two. A
	power cut can leave a file that is there, and empty: so each is held against its hash on the list.
	"""
	rows, site = Rows(record), os.path.dirname(record)
	if rows is None:
		return None
	own = {os.path.relpath(os.path.join(where, name), site).replace(os.sep, "/") for where, _, files in os.walk(record) for name in files} # licenses/LICENSE too
	if own - {name for name, _, _ in rows}:
		return None
	for name, told, _ in rows:
		if name.endswith(".pyc"):
			continue
		kind, _, digest = told.partition("=")
		try:
			if Hash(name if os.path.isabs(name) else os.path.join(site, *name.split("/"))) != digest.rstrip("=") and kind == "sha256":
				return None
		except OSError:
			return None
	return [name for name, _, _ in rows]


def Orphans(site):
	"""
	What a pip that was stopped has left of campy: a record whose list isn't whole or whose files aren't all there, which pip can't
	uninstall as it should; and the links to a campy folder that no whole record lists, by which Python goes on loading that version.
	"""
	out, listed = [], set()
	for record in Records(site):
		names = Installed(record)
		if names is None:
			out.append(record)
		else:
			listed |= set(names)
	return out + [path for path in Inside(site) if re.fullmatch(r"__editable__\.campy-.+\.pth|__editable___campy_.+_finder\.py",
		os.path.basename(path)) and os.path.basename(path) not in listed]


class Beat:
	"""What Announce wrote, kept fresh for as long as the update runs, by a thread."""

	def __init__(self, folders, to):
		self.folders, self.to, self.done, self.thread = folders, to, threading.Event(), None

	def Start(self):
		Announce(self.folders, self.to)
		self.thread = threading.Thread(target=self.Run, daemon=True)
		self.thread.start()
		return self

	def Run(self):
		while not self.done.wait(BEAT_S):
			try:
				Announce(self.folders, self.to)
			except OSError: # a full disk
				for mark in MarksOf(self.folders):
					try:
						os.utime(mark)
					except OSError:
						pass

	def Stop(self):
		self.done.set()
		if self.thread is not None:
			self.thread.join()
		Free(self.folders)


# ------------------------------------------------------------------ git

def Git(clone, *args, timeout=60, check=True, given=None):
	"""git's output in the clone, never asking for a password. check: Failed when it fails, else (code, output)."""
	git = shutil.which("git")
	if git is None:
		raise Refused("git isn't on this computer's PATH (on Windows, open Miniforge Prompt again after installing it).")
	env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", LC_ALL="C", LANGUAGE="C")
	env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")
	try:
		r = subprocess.run([git, "-C", clone, "-c", "core.quotepath=off"] + list(args), env=env,
			**({"stdin": subprocess.DEVNULL} if given is None else {"input": given.encode("utf-8")}), stdout=subprocess.PIPE,
			stderr=subprocess.PIPE, timeout=timeout, creationflags=NO_WINDOW)
	except subprocess.TimeoutExpired:
		raise Failed("git {} took longer than {} s.".format(args[0], timeout)) from None
	out, err = r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace").strip()
	if not check:
		return r.returncode, out if r.returncode == 0 else err
	if r.returncode != 0:
		raise Failed("git {}: {}".format(args[0], err or "exit code {}".format(r.returncode)))
	return out


def Official(url):
	"""Whether a remote's address is campy's own repository."""
	url = url.strip()
	m = re.fullmatch(r"(?:https://|ssh://)(?:[^/@]+@)?([^/:]+)(?::\d+)?/(.+?)", url) or \
		re.fullmatch(r"(?:[^/@:]+@)([^/:]+):(.+?)", url)
	if not m:
		return False
	path = re.sub(r"\.git$", "", m.group(2).strip("/"))
	return "{}/{}".format(m.group(1), path).lower() == OFFICIAL


def Listed(names, most=5):
	return ", ".join(names[:most]) + (" and {} more".format(len(names) - most) if len(names) > most else "")


def Copy(clone):
	"""What this copy is, {folder, commit, branch, version}; Refused when it isn't an official, unchanged clone."""
	if not os.path.exists(os.path.join(clone, ".git")):
		raise Refused("campy isn't a git clone here ({}): it was installed another way, and is updated that way.".format(clone))
	code, commit = Git(clone, "rev-parse", "HEAD", check=False)
	if code:
		raise Refused("git can't read campy's folder {}: {}".format(clone, commit))
	urls = Git(clone, "config", "--get-all", "remote.origin.url", check=False)
	urls = [u for u in urls[1].splitlines() if u.strip()] if urls[0] == 0 else []
	if len(urls) != 1 or not Official(urls[0]):
		raise Refused("campy's folder {} was cloned from {}, not from https://{}: update it from there, with git.".format(
			clone, Plain(urls[0]) if urls else "nowhere", OFFICIAL))
	changed = Changed(clone)
	if changed:
		first = changed[0].replace("/", os.sep)
		raise Refused("These files that came with campy were changed: {}. Nothing of yours is overwritten. To keep your changes "
			"and update: in a terminal, go to {}; copy each of those files to a new name ({} {} my_{}); put the original back (git "
			"checkout -- {}); then update again, and use your copy from then on.".format(Listed(changed), clone, "copy" if
			sys.platform == "win32" else "cp", first, os.path.basename(first), first))
	for probe in (clone, Git(clone, "rev-parse", "--absolute-git-dir").strip(), os.path.join(clone, "campy.egg-info")):
		if not Writable(probe) and (os.path.exists(probe) or not probe.endswith("egg-info")): # pip writes there too
			raise Refused("You can't write to {}: someone who can must update campy.".format(probe))
	branch = Git(clone, "rev-parse", "--abbrev-ref", "HEAD").strip()
	return {"folder": clone, "commit": commit.strip(), "branch": None if branch == "HEAD" else branch,
		"version": SetupVersion(Git(clone, "show", "HEAD:setup.py"))}


def Changed(clone):
	"""The tracked files that differ from the commit (or are staged so)."""
	return [part[3:] for part in Git(clone, "status", "--porcelain", "-z", "--untracked-files=no", "--no-renames").split("\0") if part]


def Plain(url):
	# A remote's address without a name or password in it
	return re.sub(r"//[^/@]*@", "//", url)


def Writable(folder):
	# Tried: os.access says yes to a read-only folder on Windows
	path = os.path.join(folder, ".campy-update-{}".format(secrets.token_hex(4)))
	try:
		with open(path, "w"):
			pass
		os.remove(path)
		return True
	except OSError:
		return False


def Setup(text):
	"""setup.py's own words, read, never run: {version, requires, commands}. ValueError when they can't be."""
	for node in ast.walk(ast.parse(text)):
		if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "setup":
			given = {k.arg: k.value for k in node.keywords}
			return {"version": ast.literal_eval(given["version"]), "requires": list(ast.literal_eval(given["install_requires"]))}
	raise ValueError("no setup() call")


def SetupVersion(text):
	try:
		return Setup(text)["version"]
	except (ValueError, KeyError, SyntaxError):
		return None


def Get(root, here, version, say=lambda text: None):
	"""
	Release version, in a folder of its own beside the one in use (root, which is only read): {folder, commit, version}. It is
	made under another name, and gets its own once it is whole. Refused when it isn't a release this copy can go forward to.
	"""
	where, tag = Where(root), "v" + version
	folder = os.path.join(where, version)
	if os.path.lexists(folder):
		try:
			commit = Git(folder, "rev-parse", "refs/tags/{}^{{commit}}".format(tag)).strip()
			sound = Git(folder, "rev-parse", "HEAD").strip() == commit and not Changed(folder)
		except Failed:
			sound = False
		if not sound:
			raise Refused("{} is there already, and isn't campy {} as it was released. Give that folder another name, then try again.".format(
				folder, version))
		Forward(folder, here, commit, tag)
		return {"folder": folder, "commit": commit, "version": version}
	say("Downloading campy {}".format(version))
	try:
		os.makedirs(where, exist_ok=True)
		for path in Inside(where): # what a preparation that was stopped had begun
			if PART in os.path.basename(path) and time.time() - os.path.getmtime(path) > STALE_S:
				Away(path)
		if not Read(os.path.join(where, "versions.json")):
			Write(os.path.join(where, "versions.json"), {"format": FORMAT, "first": root}, mode=0o644)
		with open(os.path.join(where, "READ ME.txt"), "w", encoding="utf-8") as f:
			f.write(READ_ME.format(root))
	except OSError as e:
		raise Refused("campy {} goes into a folder next to the one you have, and that can't be made: {}. Someone who can write there must "
			"install it.".format(version, e)) from None
	part = "{}{}-{}".format(folder, PART, secrets.token_hex(4))
	try:
		try:
			url = Git(root, "config", "--get", "remote.origin.url").strip()
			# campy's history from the folder in use (on one disk the same files), and from GitHub only what is new. None of its
			# branches and tags: a tag of somebody's own with the release's name would be taken for it
			Git(root, "clone", "-q", "--no-checkout", root, part, timeout=300)
			refs = Git(part, "for-each-ref", "--format=delete %(refname)")
			Git(part, "update-ref", "--no-deref", "--stdin", given=refs)
			Git(part, "symbolic-ref", "HEAD", "refs/heads/master")
			Git(part, "config", "remote.origin.url", url)
			Git(part, "fetch", "-q", "--no-tags", "origin", "+refs/heads/master:refs/remotes/origin/master",
				"+refs/tags/{0}:refs/tags/{0}".format(tag), timeout=300)
		except Failed as e:
			raise Refused("campy {} could not be downloaded from GitHub, and nothing was changed. {}".format(version, e)) from None
		commit = Git(part, "rev-parse", "refs/tags/{}^{{commit}}".format(tag)).strip()
		if not Within(part, commit, "refs/remotes/origin/master"):
			raise Refused("The release {} isn't on campy's released branch, master: not installed.".format(tag))
		said = SetupVersion(Git(part, "show", commit + ":setup.py"))
		if said != version:
			raise Refused("The release {} says it is version {}: not installed.".format(tag, said))
		Forward(part, here, commit, tag)
		Git(part, "checkout", "-q", "-B", "master", commit, timeout=300)
		for key, value in (("remote", "origin"), ("merge", "refs/heads/master")): # a git pull there by hand is an ordinary one
			Git(part, "config", "branch.master." + key, value)
		changed = Changed(part)
		if changed:
			raise Failed("campy {} didn't arrive whole: {}".format(version, Listed(changed)))
		for attempt in range(40): # Windows: a virus scanner may have a file of it open a moment
			try:
				os.rename(part, folder)
				break
			except PermissionError:
				time.sleep(0.25)
		else:
			raise Failed("{} could not be given its name, {}".format(part, os.path.basename(folder)))
	except BaseException:
		Away(part)
		raise
	return {"folder": folder, "commit": commit, "version": version}


PART, STALE_S = ".part", 3600
USERS_PATH = "CAMPY_USERS_PYTHONPATH" # what it was before campy/update.py's Itself put this campy first
READ_ME = """The versions of campy that its Install button (or campy-update) put here, each in a folder of its own.

The panel's version number, at the top right of its page, lists them, and switches between them; so does
campy-update --use VERSION in a terminal, and campy-update --versions says which one is in use.

A version that isn't in use can be deleted. Never delete the first folder, which may also hold your
configs and campy's Python environment: {}
"""


def Within(clone, a, b):
	return Git(clone, "merge-base", "--is-ancestor", a, b, check=False)[0] == 0


def Forward(clone, here, commit, tag):
	# Refused unless the copy in use (here) is simply older than the release. clone: where git knows the release
	if here["commit"] == commit or Within(clone, commit, here["commit"]):
		raise Refused("This copy already has everything in {}.".format(tag))
	if not Within(clone, here["commit"], commit):
		code, own = Git(clone, "rev-list", "--count", "{}..{}".format(commit, here["commit"]), check=False)
		own = own.strip() if code == 0 else "some"
		raise Refused("This copy{} has {} commit{} that {} doesn't have: with {} in use, they would be missing. Update it with git, by "
			"hand.".format(" (branch {})".format(here["branch"]) if here["branch"] else "", own, "" if own == "1" else "s", tag, tag))


def Away(path):
	"""Deletes a folder of this program's own. git's files are read-only, which Windows won't delete."""
	def writable(function, name, error):
		try:
			os.chmod(name, 0o700)
			function(name)
		except OSError:
			pass
	shutil.rmtree(path, onexc=writable)


# ------------------------------------------------------------------ the versions on this computer

def Where(root):
	"""The folder of the versions beside this campy: campy-versions beside campy; for one in there, the folder it is in."""
	root = os.path.realpath(root)
	beside = os.path.dirname(root)
	kept = Read(os.path.join(beside, "versions.json"))
	return beside if isinstance(kept, dict) and "first" in kept else root + "-versions"


def About(folder):
	"""What a folder of campy's is: {folder, commit (None: not to be told), version}; None when it is none."""
	try:
		with open(os.path.join(folder, "setup.py"), encoding="utf-8") as f:
			version = SetupVersion(f.read())
	except (OSError, ValueError):
		return None
	if version is None or not os.path.isdir(os.path.join(folder, "campy")):
		return None
	return {"folder": os.path.realpath(folder), "commit": None, "version": version}


def Versions(root):
	"""Every version here that belongs with this one: [About's, with now: whether it is this one], the newest first."""
	where, out = Where(root), []
	first = (Read(os.path.join(where, "versions.json")) or {}).get("first")
	for folder in [root] + ([first] if isinstance(first, str) else []) + Inside(where):
		about = None if PART in os.path.basename(folder) else About(folder)
		if about is not None and not any(Same(about["folder"], v["folder"]) for v in out):
			out.append(dict(about, now=Same(folder, root)))
	return sorted(out, key=lambda v: Order(v["version"]) if ORDER.fullmatch(v["version"]) else (0,), reverse=True)


def Elsewhere():
	"""
	Whether another of the versions here is the one in use, and not this program: python -m campy.session takes the campy of the
	folder it is started in before the installed one, and an icon starts in its config's folder, often the first campy folder.
	"""
	mine = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
	if sys.flags.safe_path or not sys.path or not Same(sys.path[0] or os.getcwd(), mine):
		return False
	runs = Runs(sysconfig.get_paths()["purelib"])
	return runs is not None and not Same(runs, mine) and Place(runs) == Place(mine)


def InUse(folder, version):
	"""Writes down which version was chosen, for the programs of an environment that wasn't taken along (NotInUse)."""
	path = os.path.join(Where(folder), "versions.json")
	kept = Read(path)
	if isinstance(kept, dict) and "first" in kept and Known(kept):
		try:
			Write(path, dict(kept, inUse={"folder": folder, "version": version, "since": time.time()}), mode=0o644)
		except OSError: # somebody else's folder, a full disk: it is only for a line of text
			pass


def NotInUse():
	"""
	A line for a program of campy's that isn't the version that was chosen last on this computer, or None: its environment is where
	none is looked for, or was left on purpose. Nothing when somebody has installed campy there by hand since.
	"""
	try:
		mine = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
		kept = Read(os.path.join(Where(mine), "versions.json"))
		chosen = kept.get("inUse") if isinstance(kept, dict) and Known(kept) else None
		if chosen is None or Same(chosen["folder"], mine) or About(chosen["folder"]) is None:
			return None
		if any(os.path.getmtime(os.path.join(record, "RECORD")) > chosen["since"] for record in Records(sysconfig.get_paths()["purelib"])):
			return None
		return "This is campy {}, from {}. The version chosen last on this computer is {}, from {}. If this environment was forgotten, " \
			"this has it run that one too:  \"{}\" -m pip install --no-deps -e \"{}\"".format((About(mine) or {}).get("version"), mine,
			chosen["version"], chosen["folder"], sys.executable, chosen["folder"])
	except Exception: # never a recording's trouble
		return None


def Instead(module, argv):
	"""The same program of the version in use, in this one's place: its exit code (on Linux and macOS this doesn't return)."""
	command = [sys.executable, "-P", "-m", module] + list(argv)
	sys.stdout.flush()
	if sys.platform == "win32":
		return subprocess.call(command)
	os.execv(command[0], command)


def Before(root):
	"""The version that was in use before this one, as far as this user's switches say, while it is still here; or None."""
	for entry in reversed(History(root)):
		if entry.get("ok") and not entry.get("undone") and Same(entry["to"]["folder"], root):
			about = About(entry["from"]["folder"])
			return about if about is not None and not Same(about["folder"], root) else None
	return None


def Changes(folder, since, to, back=False):
	"""
	The changed defaults of a folder's campy newer than version since, up to version to: [{key, program, since, was, now,
	effect}]. Read, never run. None when they can't be read. back: as somebody sees them who goes back over them.
	"""
	try:
		for node in ast.parse(Text(folder, "campy", "defaults.py")).body:
			if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "CHANGES":
				out = []
				for call in node.value.elts:
					key, at, was, now, effect = [ast.literal_eval(a) for a in call.args[:5]]
					program = [ast.literal_eval(k.value) for k in call.keywords if k.arg == "program"]
					if Order(since) < Order(at) <= Order(to):
						was, now = (str(now), str(was)) if back else (str(was), str(now))
						out.append({"key": key, "program": (program or ["campy-acquire"])[0], "since": at, "was": was, "now": now,
							"effect": "" if back else effect})
				return out
	except (OSError, ValueError, SyntaxError, AttributeError, TypeError):
		pass
	return None


ORDER = re.compile(r"v?(\d+(?:\.\d+)*)(?:rc(\d+))?")


def Order(version):
	# 2.15.0rc1 before 2.15.0 (campy/defaults.py's VersionKey, which this file can't import)
	m = ORDER.fullmatch(str(version))
	if not m:
		raise ValueError("no version: {!r}".format(version))
	numbers = tuple(int(x) for x in m.group(1).split("."))
	return numbers + (0,) * (4 - len(numbers)) + ((0, int(m.group(2))) if m.group(2) else (1, 0))


# ------------------------------------------------------------------ the environments

# Asked of each environment's python: where it installs to, what is there, and which campy
ASK = r"""
import json, sys, sysconfig
from importlib import metadata, util
have, campy = {}, None
for d in metadata.distributions():
	try:
		name, version, beside = d.metadata["Name"], d.version, str(getattr(d, "_path", ""))
	except Exception: # one package's damaged record is nothing of campy's
		continue
	key = name.lower().replace("_", "-").replace(".", "-") if name else None
	if beside.replace("\\", "/").split("/")[-1].startswith("~"):
		continue # what a pip that was stopped had put aside
	if key and key not in have:
		have[key] = version
		if key == "campy":
			url = json.loads(d.read_text("direct_url.json") or "{}")
			campy = {"version": d.version, "url": url.get("url"), "editable": bool(url.get("dir_info", {}).get("editable")), "beside": beside, "requires": d.requires or []}
try:
	here = util.find_spec("campy.strictjson")
except Exception: # no campy at all
	here = None
print("campy-ask:" + json.dumps({"loads": here and here.origin, "prefix": sys.prefix, "site": sysconfig.get_paths()["purelib"], "scripts": sysconfig.get_paths()["scripts"],
	"python": "%d.%d.%d" % sys.version_info[:3], "pip": util.find_spec("pip") is not None, "have": have, "campy": campy}))
"""

# Which of campy's modules import: a line each as it goes, so that one that crashes Python is known too
PROBE = r"""
import importlib, sys
def say(*what):
	sys.__stdout__.write("campy-probe:" + "\t".join(what) + "\n"); sys.__stdout__.flush()
for m in sys.argv[1:]:
	say("try", m)
	try:
		importlib.import_module(m)
	except BaseException as e:
		say("no", m, (type(e).__name__ + ": " + (str(e).splitlines() or [""])[0])[:300])
	else:
		say("ok", m)
"""
STARTS = "import sys; sys.argv = ['campy-acquire', '--help']; from campy.campy import Main; Main()"


def Python(python, code, *args, timeout=300, tree=None, given=None):
	# A script in an environment's python, from the temporary folder and without PYTHONPATH: what is installed there. tree:
	# with campy from this folder instead of the installed one
	if tree:
		code = "import sys; sys.path.insert(0, {!r})\n".format(tree) + code
	env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP")}
	try:
		# -P: nothing of the folder it runs in is imported: the temporary one is everybody's
		r = subprocess.run([python, "-P", "-W", "ignore", "-c", code] + list(args), cwd=tempfile.gettempdir(), env=env,
			**({"stdin": subprocess.DEVNULL} if given is None else {"input": given.encode("utf-8")}), stdout=subprocess.PIPE,
			stderr=subprocess.PIPE, timeout=timeout, creationflags=NO_WINDOW)
		return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")
	except subprocess.TimeoutExpired as e:
		return None, (e.stdout or b"").decode("utf-8", "replace"), "no answer within {} s".format(timeout)
	except OSError as e:
		return None, "", str(e)


def Ask(python):
	code, out, err = Python(python, ASK, timeout=120)
	for line in out.splitlines():
		if line.startswith("campy-ask:"):
			return dict(strictjson.loads(line[10:]), exe=python)
	return None


def Loads(asked):
	"""The folder that an environment's Python really loads campy from, whatever its record says; None: from none."""
	return os.path.dirname(os.path.dirname(asked["loads"])) if asked["loads"] else None


def Same(a, b):
	try:
		return os.path.samefile(a, b)
	except OSError:
		return False


def SamePython(a, b):
	"""Whether two pythons are one environment's: by their folder. The file itself can be shared: conda hard-links one
	python.exe into every environment, and venvs link to the python they were made with."""
	return Same(os.path.dirname(a), os.path.dirname(b))


def PathOf(url):
	# file:///C:/campy, file:///home/me/campy, and Windows' file://server/share/campy
	at = urlparse(url)
	return ("//" + at.netloc if at.netloc else "") + url2pathname(at.path)


def Uses(asked, clone):
	"""Whether an environment's campy is this folder: pip install -e (its direct_url.json), or an older pip's egg-link."""
	campy = (asked or {}).get("campy")
	if not campy:
		return False
	url = campy.get("url") or ""
	if url.startswith("file:"):
		return campy["editable"] and Same(PathOf(url), clone)
	return bool(campy.get("beside")) and Same(os.path.dirname(campy["beside"]), clone)


def Copied(asked, clone):
	"""Whether its campy was installed from this folder, but as a copy (pip install without -e), which stays as it is."""
	campy = (asked or {}).get("campy") or {}
	return (campy.get("url") or "").startswith("file:") and not campy["editable"] and Same(PathOf(campy["url"]), clone)


def Pythons(folders, home=None):
	"""The pythons of this computer's environments, in the places where they usually are. folders: campy's versions here."""
	home = home or os.path.expanduser("~")
	places = []
	try:
		with open(os.path.join(home, ".conda", "environments.txt"), encoding="utf-8") as f:
			places += [line.strip() for line in f if line.strip()]
	except OSError:
		pass
	for prefix in [sys.prefix] + places[:]:
		if os.path.basename(os.path.dirname(prefix)) == "envs":
			places.append(os.path.dirname(os.path.dirname(prefix)))
			places += Inside(os.path.dirname(prefix))
	for folder in folders:
		for name in (".venv", "venv", "env"):
			places.append(os.path.join(folder, name))
			places.append(os.path.join(os.path.dirname(folder), name))
	for name in ("venvs", ".venvs", ".virtualenvs", "envs"):
		places += Inside(os.path.join(home, name))
	out = []
	for place in places:
		for exe in (("python.exe",), ("Scripts", "python.exe")) if sys.platform == "win32" else (("bin", "python"),):
			path = os.path.join(place, *exe)
			if os.path.isfile(path) and Mentions(place):
				out.append(path)
				break
	return out


def Inside(folder):
	try:
		return sorted(os.path.join(folder, name) for name in os.listdir(folder))
	except OSError:
		return []


def Mentions(prefix):
	# Whether an environment's site-packages holds any campy: read, not asked (a python takes a second to start)
	sites = [os.path.join(prefix, "Lib", "site-packages")] if sys.platform == "win32" else \
		[os.path.join(lib, "site-packages") for lib in Inside(os.path.join(prefix, "lib")) if "python" in os.path.basename(lib)]
	for site in sites:
		for path in Inside(site):
			name = os.path.basename(path).lower()
			if name.startswith("campy-") and name.endswith((".dist-info", ".egg-info")) or name == "campy.egg-link":
				return path
	return None


def Names(prefix, folders):
	# Whether an environment that doesn't answer runs one of these, by what pip wrote there
	url = (Read(os.path.join(Mentions(prefix) or "", "direct_url.json")) or {}).get("url") or ""
	return url.startswith("file:") and any(Same(PathOf(url), folder) for folder in folders)


def Label(asked, live=()):
	name = os.path.basename(asked["prefix"])
	if name in (".venv", "venv", "env"):
		name = os.path.join(os.path.basename(os.path.dirname(asked["prefix"])), name)
	return ("the live-tracking environment, {}" if any(SamePython(asked["exe"], p) for p in live) else "the environment {}").format(name)


def Said(left, goal):
	"""
	The notes on what a switch leaves as it is, for somebody who then uses the version goal. left: [a text, or what gives it for a
	version, or None]: a command to type is another one when the same switch is taken back.
	"""
	return [text for text in (note(goal) if callable(note) else note for note in left) if text]


def Environments(root, live=(), others=(), half=None):
	"""
	Every environment whose campy is this folder, this program's own first: [asked, with label]; and what else was named
	(live, others: the registered and the configs' pythons), or runs another of the versions here: the notes for Said. half: the
	job of a switch that didn't finish: its environments too, whichever of the versions they have now, or none.
	"""
	found, left, seen, here = [], [], [], Versions(root)
	folders = [v["folder"] for v in here]
	begun = [env["python"] for env in half["envs"]] if half else []
	for python in [sys.executable] + list(live) + list(others) + begun + Pythons(folders):
		if not python or any(SamePython(python, s) for s in seen):
			continue
		seen.append(python)
		asked, named = Ask(python), python in live or python in others or python in begun
		if asked is None:
			prefix = os.path.dirname(python)
			prefix = os.path.dirname(prefix) if os.path.basename(prefix).lower() in ("bin", "scripts") else prefix
			if named and os.path.exists(python) or Names(prefix, folders):
				left.append("{} doesn't answer: left as it is.".format(python))
			elif python in begun:
				left.append(lambda goal, env=half["envs"][begun.index(python)]: AbsentNote(env, goal["folder"]))
			continue
		if any(Same(asked["prefix"], f["prefix"]) for f in found):
			continue
		label, runs = Label(asked, live), next((v for v in here if Uses(asked, v["folder"])), None)
		# One whose switch was cut off may have none of its own, see another copy elsewhere
		# (--system-site-packages), or have a record that a stopped pip hadn't finished
		none = asked["campy"] is None or not Same(os.path.dirname(asked["campy"]["beside"]), asked["site"]) or \
			Installed(asked["campy"]["beside"]) is None
		if python in begun and (runs is not None or none):
			asked["label"] = label
			found.append(asked)
		elif runs is not None and not Same(Loads(asked) or "", runs["folder"]):
			left.append("{} has campy {} installed, and Python loads another one there, from {}: left as it is.".format(label, runs["version"],
				Loads(asked)))
		elif runs is not None and Same(runs["folder"], root):
			asked["label"] = label
			found.append(asked)
		elif runs is not None: # somebody chose that
			left.append(lambda goal, asked=asked, label=label, runs=runs, also=python in live: "{} runs another version, campy {}: left as it is.".format(
				label, runs["version"]) + (" If live tracking is to run campy {} too, type this once the switch is done:  {}".format(goal["version"],
				Command(asked, goal["folder"])) if goal and also and not Same(runs["folder"], goal["folder"]) else ""))
		elif any(Copied(asked, folder) for folder in folders):
			left.append("{} has a copy of its own, made by pip install without -e: left as it is.".format(label))
		elif named:
			left.append("{} runs {}, not this one: left as it is.".format(python, "another copy of campy" if asked["campy"] else
				"no installed campy"))
	return found, left


def Modules(folder):
	"""The modules of a folder's campy, as import names: all but campy.campy, which opens the cameras' software as it is imported."""
	out = []
	for where, folders, names in os.walk(os.path.join(folder, "campy")):
		folders[:] = sorted(name for name in folders if name != "__pycache__" and os.path.isfile(os.path.join(where, name, "__init__.py")))
		package = os.path.relpath(where, folder).replace(os.sep, ".")
		out += [package if name == "__init__.py" else package + "." + name[:-3] for name in sorted(names) if name.endswith(".py")]
	return [m for m in out if m != "campy.campy" and not m.endswith(".__main__")]


def Probe(python, modules, tree=None):
	"""What works in an environment: {module, or "campy-acquire --help": None, or why it doesn't}. tree: as for Python."""
	found, left = {}, list(modules)
	while left:
		code, out, err = Python(python, PROBE, *left, timeout=600, tree=tree)
		for line in out.splitlines():
			if line.startswith("campy-probe:"):
				what, name, *why = line[12:].split("\t")
				found[name] = {"ok": None, "no": (why or ["?"])[0], "try": "it ended Python (exit code {})".format(code)}[what]
		after = [name for name in left if name not in found] # one that ends Python is told, and the others tried without it
		if len(after) == len(left):
			found.update({name: "Python didn't start: {}".format(err.strip()[-200:]) for name in after})
			break
		left = after
	code, out, err = Python(python, STARTS, timeout=300, tree=tree)
	found["campy-acquire --help"] = None if code == 0 else (err.strip().splitlines() or ["exit code {}".format(code)])[-1][:300]
	return found


def Lost(works, now):
	"""What worked before (works: names) and doesn't now (Probe's), as text: []: nothing. A module that is gone isn't lost."""
	return ["{} ({})".format(name, now[name]) for name in works if now.get(name)]


# All of them in one go: a python and campy's modules take a second to start, a config a few hundredths
TAKES = r"""
import contextlib, io, json, sys
from campy import configtool
for path in json.loads(sys.stdin.read()):
	said, code = io.StringIO(), 0
	with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
		try:
			code = configtool.Main(["check", path])
		except SystemExit as e:
			code = e.code
		except Exception as e:
			code = "%s: %s" % (type(e).__name__, e)
	text = " ".join(said.getvalue().strip().splitlines()[-3:])[-600:]
	print("campy-takes:" + json.dumps([path, None if not code else text or str(code)]), flush=True)
"""


def Takes(python, configs, tree=None):
	"""Which configs campy-config accepts: {path: None, or what it says}."""
	if not configs:
		return {}
	code, out, err = Python(python, TAKES, timeout=120 + 5 * len(configs), tree=tree, given=strictjson.dumps(list(configs)))
	found = dict(strictjson.loads(line[12:]) for line in out.splitlines() if line.startswith("campy-takes:"))
	return {path: found[path] if path in found else "no answer: {}".format((err.strip().splitlines() or ["?"])[-1][-300:]) for path in configs}


# ------------------------------------------------------------------ pip

def Plainly(requirement):
	# A requirement as setup.py and as pip's own record write it: the same text
	return re.sub(r"[\s'\"()]", "", requirement).lower().replace("_", "-")


def Name(requirement):
	return re.match(r"\s*([A-Za-z0-9._-]+)", requirement).group(1).lower().replace("_", "-").replace(".", "-")


# What pip says around the reason, whatever the reason is
PIPS_OWN = "originates from a subprocess|subprocess-exited-with-error|failed-wheel-build|Failed building|Failed to build|did not run successfully"


def Pip(pip, *args, log=None, timeout=1800, cwd=None, links=None):
	"""
	Runs pip; its output, or Failed with its last lines. links: the one folder that it takes packages from. As a variable, which
	takes the place of any find-links in the user's own settings: next to --find-links pip would look there too, and take the newest.
	"""
	env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONPATH", "PYTHONHOME") + (("PIP_FIND_LINKS",) if links else ())}
	command = pip + [args[0], "--disable-pip-version-check", "--no-input"] + (["--no-index"] if links else []) + list(args[1:])
	if links:
		env["PIP_FIND_LINKS"] = Path(links).as_uri() # (an address: pip parts a variable at its spaces)
	if log:
		log("> " + " ".join(command) + (" (from {})".format(links) if links else ""))
	try:
		r = subprocess.run(command, cwd=cwd or tempfile.gettempdir(), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
			stderr=subprocess.STDOUT, timeout=timeout, creationflags=NO_WINDOW)
		code, out = r.returncode, r.stdout.decode("utf-8", "replace")
	except subprocess.TimeoutExpired:
		code, out = None, "no end within {} minutes".format(timeout // 60)
	except OSError as e:
		code, out = None, str(e)
	if log and out.strip():
		log(out.rstrip())
	if code != 0:
		lines = [line.strip() for line in out.splitlines() if line.strip()]
		errors = [line for line in lines if re.search("error", line, re.I) and not re.search(PIPS_OWN, line)] or lines
		raise Failed("pip {}: {}".format(args[0], " ".join(errors[-3:])[:600] or "exit code {}".format(code)))
	return out


def FindPip(asked, envs):
	"""How to run pip for an environment: its own, or another's with --python (uv makes environments without one); None: neither."""
	if asked["pip"]:
		return [asked["exe"], "-P", "-m", "pip"]
	for python in [e["exe"] for e in envs if e["pip"]] + [p for p in (shutil.which("python3"), shutil.which("python")) if p]:
		pip = [python, "-P", "-m", "pip", "--python", asked["exe"]]
		try:
			Pip(pip, "list", timeout=120)
			return pip
		except Failed:
			pass
	return None


def Command(asked, folder):
	# What to type for an environment that this can't change
	return "uv pip install --python \"{}\" --no-deps -e \"{}\"".format(asked["exe"], folder) if not asked["pip"] else \
		"\"{}\" -m pip install --no-deps -e \"{}\"".format(asked["exe"], folder)


# ------------------------------------------------------------------ the first half: nothing changes yet

def Goal(job):
	"""The version that is asked for: job["to"]; or, as a switch that didn't finish is taken back, job["from"]."""
	return job[job["side"]]


def Other(job):
	return job["from" if job["side"] == "to" else "to"]


def Kind(job):
	return "update" if Later(Goal(job)["version"], Other(job)["version"]) else "back"


def WheelsOf(env):
	"""The folders of wheels that an earlier try of this switch, or a switch that it took over, had begun to add to an environment."""
	return list(dict.fromkeys(wheels for wheels in (env.get("left") or []) + [env["adds"]["wheels"]] if wheels))


def Prepare(root, version=None, folder=None, live=(), others=(), configs=(), say=lambda text: None):
	"""
	All that can be done while campy still runs, for using another version than root, the folder in use: release version, which
	is got first, or folder, one that is here (Versions). A job for Launch, in a folder of its own. Refused, with nothing
	changed, when it can't be done. say(text): what is being done; it may raise Refused itself.
	"""
	root = os.path.realpath(root)
	say("Looking at this copy of campy")
	half = Unfinished(root)
	if folder is None:
		here = Copy(root)
		to = Get(root, here, version, say)
	else:
		here, to = About(root), About(folder)
		if to is None:
			raise Refused("There is no campy in {} any more.".format(folder))
	side, known, doubted = "to", False, []
	if half is not None: # the one that worked before it stays the one to go back to, whichever is asked for now
		here = half["from"]
		if Same(here["folder"], to["folder"]):
			side, to = "from", half["to"]
		known = Same(half["to"]["folder"], to["folder"])
		# A version whose check never passed isn't one that somebody chose, when an environment has it still (Whole)
		doubted = [f for f in half.get("doubted", []) + [half["to"]["folder"]] if not Same(f, to["folder"]) and not Same(f, here["folder"])]
	elif Same(here["folder"], to["folder"]):
		raise Refused("campy {} is the one in use.".format(to["version"]))
	goal = to if side == "to" else here
	say("Looking for the environments that run it")
	envs, left = Environments(root, live, others, half)
	if not envs:
		raise Refused("No Python environment runs campy from {}: install it first (pip install -e . there).".format(root))
	for path in (os.environ.get(USERS_PATH) or ("" if USERS_PATH in os.environ else os.environ.get("PYTHONPATH", ""))).split(os.pathsep):
		if path and About(path):
			left.append("PYTHONPATH on this computer names {}, a campy folder: what is started with it goes on running that one.".format(path))
	job = {"format": FORMAT, "from": here, "to": to, "side": side, "half": half is not None, "doubted": doubted, "envs": [], "live": list(live),
		"others": list(others)}
	# strict: what worked before must work with it, or it goes back. Not when somebody finishes a switch, or asks for an older one
	# turned: the notes for somebody who takes it back
	job.update(kind=Kind(job), strict=Kind(job) == "update" and not known, notes=Said(left, goal), turned=Said(left, Other(job)),
		folder=NewFolder("{}-to-{}".format(Other(job)["version"], goal["version"])))
	try:
		return Fill(job, envs, half, known, configs, folder is None, say)
	except BaseException:
		shutil.rmtree(job["folder"], ignore_errors=True)
		raise


def Later(a, b):
	try:
		return Order(a) > Order(b)
	except ValueError:
		return False


def Fill(job, envs, half, known, configs, fresh, say):
	here, to, folder, notes, update = Other(job), Goal(job), job["folder"], job["notes"], job["kind"] == "update"
	def log(text):
		with open(os.path.join(folder, "log.txt"), "a", encoding="utf-8") as f:
			f.write(text + "\n")
	log("{} campy {} ({}) to {} ({})".format(Stamp(), here["version"], here["folder"], to["version"], to["folder"]))
	for asked in list(envs):
		asked["run"] = FindPip(asked, envs)
		if asked["run"] is None or not Writable(asked["site"]):
			for version, said in ((to, notes), (here, job["turned"])): # taken back, it is to have the other one: most often it has
				if not Uses(asked, version["folder"]):
					said.append("{} can't be changed from here ({}): once this is done, type  {}".format(asked["label"],
						"no pip" if asked["run"] is None else "you can't write to it", Command(asked, version["folder"])))
			envs.remove(asked)
	if not envs:
		raise Refused("campy {} is on this computer, but can't be used from here. ".format(to["version"]) + " ".join(notes))
	try:
		after = Setup(Text(to["folder"], "setup.py"))["requires"]
	except (OSError, ValueError, KeyError) as e:
		raise Refused("What campy {} needs can't be read from its setup.py: {}".format(to["version"], e)) from None
	was = job["from"] if About(job["from"]["folder"]) else here # what worked, worked with this one
	modules, new = Modules(was["folder"]), Modules(to["folder"])
	# Both versions of a switch that is finished or taken back were tried when it was prepared: what fails now would only keep somebody from
	# the way back
	if known and all(Complete(links) for links in half["tools"].values()):
		job["tools"] = half["tools"]
	else:
		Builds(job, [] if known else envs, envs[0]["run"], fresh and not known, say, log)
	coming = []
	for asked in envs:
		say("Trying campy {} in {}".format(to["version"], asked["label"]))
		begun = next((env for env in (half or {}).get("envs", []) if SamePython(env["python"], asked["exe"])), None)
		env = {"python": asked["exe"], "label": asked["label"], "pip": asked["run"], "scripts": asked["scripts"], "site": asked["site"],
			"prefix": asked["prefix"], "adds": {"packages": {}, "wheels": None}, "left": WheelsOf(begun) if begun else []}
		# What works with the version in use. After a switch that was cut off what is installed may be no whole campy: then from
		# the folder of the one that was
		probe = Probe(asked["exe"], modules, was["folder"] if half else None)
		log("{}: works: {} of {}. Not: {}".format(asked["label"], sum(v is None for v in probe.values()), len(probe),
			{k: v for k, v in probe.items() if v is not None}))
		env["works"] = [name for name, why in probe.items() if why is None]
		# What it was installed with, by its own record: setup.py there may be newer (a git pull without pip install)
		env["requires"] = begun["requires"] if begun else [line for line in asked["campy"]["requires"] if "extra ==" not in line]
		began = time.monotonic()
		lost = Lost(env["works"], Probe(asked["exe"], new, to["folder"]))
		env["probe_s"] = round(time.monotonic() - began, 1) # the check after the switch takes as long
		# A switch that is finished adds what it was to add: that is here already, without the internet. It is job["to"]'s, and kept
		# also as it is taken back, for somebody who finishes it after all
		if job["side"] == "from":
			env["adds"] = begun["adds"] if begun else env["adds"]
		elif begun and Same(half["to"]["folder"], to["folder"]) and begun["adds"]["packages"] and os.path.isdir(begun["adds"]["wheels"]):
			env["adds"] = begun["adds"]
		elif update:
			changed = [line for line in after if Plainly(line) not in {Plainly(b) for b in env["requires"]}]
			all_of_it = all(Name(line) in asked["have"] for line in env["requires"])
			lines = [line for line in changed if lost or all_of_it or Name(line) in asked["have"]]
			if lines:
				env["adds"] = Adds(asked, lines, to, os.path.join(folder, "packages-{}".format(len(job["envs"]) + 1)), log)
		broken = {NameOf(wheel) for wheel in Added(env) if HalfThere(env, wheel)} # (those are written again)
		comes = [name for name in env["adds"]["packages"] if name not in asked["have"] or name in broken] if job["side"] == "to" else []
		if not job["envs"]:
			coming = comes # the configs are tried in the first one
		if lost and update and not comes: # with new packages, what it lost may be theirs: told once they are in
			raise Unfit("campy {} doesn't work in {}, so nothing was changed. This works now and wouldn't: {}".format(to["version"],
				asked["label"], Listed(lost, 3)))
		if lost and not update: # somebody wants this one: it is said
			notes.append("In {}, this works now and won't with campy {}: {}.".format(asked["label"], to["version"], Listed(lost, 3)))
		job["envs"].append(env)
	say("Checking your configs")
	if len(configs) > MOST_CONFIGS:
		notes.append("Only the first {} of your {} configs were tried with campy {}: check the others with campy-config check.".format(
			MOST_CONFIGS, len(configs), to["version"]))
	python, configs = envs[0]["exe"], list(configs)[:MOST_CONFIGS]
	job["configs"] = [path for path, why in Takes(python, configs, was["folder"] if half else None).items() if why is None]
	if not coming:
		refused = {path: why for path, why in Takes(python, job["configs"], to["folder"]).items() if why}
		for path, why in refused.items():
			if update:
				raise Unfit("campy {} doesn't take a config that works now, so nothing was changed. {}: {}".format(to["version"], path, why))
			notes.append("campy {} doesn't take {}: {}".format(to["version"], path, why))
	# Read from the newer one of the two, whose list has them all
	job["defaults"] = Changes(to["folder"], here["version"], to["version"]) if update else Changes(here["folder"], to["version"],
		here["version"], back=True)
	Write(os.path.join(folder, "job.json"), job, lasting=True)
	return job


def Text(folder, *name):
	with open(os.path.join(folder, *name), encoding="utf-8") as f:
		return f.read()


def Builds(job, envs, run, fresh, say, log):
	"""
	Gets what pip builds campy with, and tries the step that a switch is made of, in every environment: pip install -e, all of it,
	but into a folder of its own, which is then deleted. (pip's --dry-run doesn't build: a version that can't be was found out once
	the panel had closed.) Unfit when it fails. So with both versions: each is later installed with the tools that did it here
	(job["tools"]), since the newest ones may do for the new version and no longer for the one before, which is the way back.
	"""
	side, where, aside = job["side"], os.path.join(Where(job["to"]["folder"]), "tools"), os.path.join(job["folder"], "tools")
	sets, used, did = Tools(where, aside, run, fresh, say, log), {}, []
	def tried(version, links):
		folder = version["folder"]
		for asked in envs:
			recipe = BuiltBy(version["folder"], asked["python"])
			if version is other:
				if (links, recipe) in did or recipe in (Read(os.path.join(links, "built.json")) or []):
					continue # it was built with these once: just now, or as it was switched to
				folder = CopyOf(version["folder"], os.path.join(job["folder"], "other"))
			trial = os.path.join(job["folder"], "trial")
			try: # --ignore-installed: what is there is neither looked at nor taken out
				Pip(asked["run"], "install", "--ignore-installed", "--no-user", "--prefix", trial, "--no-deps", "-e", ".", log=log, cwd=folder,
					links=links)
			except Failed as e:
				return "campy {} can't be installed in {} (Python {})".format(version["version"], asked["label"], asked["python"]), e
			finally:
				shutil.rmtree(trial, ignore_errors=True)
			did.append((links, recipe))
		return None
	to, other = Goal(job), Other(job)
	for which, version in ((side, to), ("from" if side == "to" else "to", other)):
		for links in sets:
			error = tried(version, links)
			if error is None:
				used[which] = links
				break
		else:
			if which == side:
				raise Unfit("{}, and nothing was changed. {}".format(*error))
			if job["kind"] == "update":
				raise Refused("{} again, with what there is now to install it with: there would be no way back to it, so nothing was changed. To use campy "
					"{} all the same, close campy's programs and type  \"{}\" -m pip install -e \"{}\"  yourself. {}".format(error[0], to["version"],
					envs[0]["exe"], to["folder"], error[1]))
			job["notes"].append("{} again, with what there is now to install it with: there may be no way back to it. {}".format(*error))
			used[which] = sets[0]
	shutil.rmtree(os.path.join(job["folder"], "other"), ignore_errors=True)
	keep = os.path.join(where, SetOf(aside))
	if aside in used.values(): # the newer ones did it: they are kept, for every later switch
		os.makedirs(keep, exist_ok=True)
		for path in Inside(aside): # (in one step: it may be another disk)
			there = os.path.join(keep, os.path.basename(path))
			shutil.copyfile(path, there + ".part")
			Lasting(there + ".part")
			os.replace(there + ".part", there)
		used = {which: keep if links == aside else links for which, links in used.items()}
	job["tools"] = used
	for links in set(used.values()):
		path = os.path.join(links, "built.json")
		try:
			Write(path, sorted(set(Read(path) or []) | {recipe for at, recipe in did if at == links or at == aside and links == keep}), mode=0o644)
		except OSError: # it only saves a trial
			pass


def BuiltBy(folder, python):
	"""What decides whether a campy can be built with a set of tools: its setup.py (and pyproject.toml), and the version of Python."""
	said = hashlib.sha256()
	for name in ("setup.py", "pyproject.toml"):
		try:
			with open(os.path.join(folder, name), "rb") as f:
				said.update(name.encode() + f.read())
		except OSError:
			pass
	return "{} {}".format(said.hexdigest(), python)


def CopyOf(folder, to):
	"""
	What a campy is installed from, copied: pip writes into the folder it builds in, and the one in use is only read. (Without
	git's list of its files, the folder itself: going back to it does the same.)
	"""
	try:
		names = [name for name in Git(folder, "ls-files", "-z").split("\0") if name and not name.startswith(("docs/", "tests/"))]
	except Failed:
		names = []
	if "setup.py" not in names:
		return folder
	if os.path.isdir(to): # for another environment, or other tools
		return to
	for name in names:
		path, there = os.path.join(folder, *name.split("/")), os.path.join(to, *name.split("/"))
		if os.path.isfile(path):
			os.makedirs(os.path.dirname(there), exist_ok=True)
			shutil.copyfile(path, there)
	return to


def SetOf(links):
	"""The name of a set of build tools: setuptools-80.9.0_wheel-0.45.1."""
	return "_".join("-".join(os.path.basename(path).split("-")[:2]) for path in Inside(links))


def Complete(links):
	"""Whether a folder holds what pip makes an editable install with, whole."""
	have = [os.path.basename(path) for path in Inside(links) if path.endswith(".whl") and Sound(path)]
	return all(any(name.startswith(tool + "-") for name in have) for tool in ("setuptools", "wheel"))


def Tools(tools, aside, run, fresh, say, log):
	"""
	What pip makes an editable install with (setuptools, wheel), kept beside the versions: it would fetch them each time, and so
	neither a switch nor the way back needs the internet. The sets to try, the newest first, each in a folder of its own: one
	that a version was installed with is never changed. fresh: newer ones are looked for too, and come into a folder aside, so that
	neither half a file, nor ones that this campy can't be built with, get among those that work.
	"""
	have = sorted((path for path in Inside(tools) if Complete(path)), key=os.path.getmtime, reverse=True)
	if have and not fresh:
		return have
	say("Downloading what installing it needs")
	try:
		Pip(run, "download", "--no-deps", "-d", aside, "setuptools", "wheel", log=log)
		for path in Inside(aside):
			if not Sound(path):
				raise Failed("{} didn't arrive whole".format(os.path.basename(path)))
		os.makedirs(tools, exist_ok=True)
	except (Failed, OSError) as e:
		if not have:
			raise Refused("What installing campy needs could not be downloaded, and nothing was changed. {}".format(e)) from None
		return have
	same = os.path.join(tools, SetOf(aside)) # mostly nothing newer is out
	return [same if same in have else aside] + [path for path in have if path != same]


def Sound(wheel):
	try:
		with zipfile.ZipFile(wheel) as z:
			return z.testzip() is None
	except (OSError, zipfile.BadZipFile, EOFError, NotImplementedError):
		return False


def Entries():
	# history.json as it is, those of a newer campy too: what is written back loses none
	history = Read(os.path.join(Folder(), "history.json"), [])
	return [entry for entry in history if isinstance(entry, dict) and "where" in entry] if isinstance(history, list) else []


def History(root=None):
	"""How this user's switches ended, the newest last, as far as this campy can read them; root: only those among this campy's versions."""
	return [entry for entry in Entries() if Known(entry) and (root is None or entry["where"] == Place(root))]


def Place(root):
	return os.path.normcase(os.path.realpath(Where(root)))


def Last(root):
	"""history.json's newest entry for this campy's versions, or None: there is none, or a newer campy wrote it in its own way."""
	last = ([entry for entry in Entries() if entry["where"] == Place(root)] or [None])[-1]
	return last if Known(last) else None


def NewFolder(name):
	# A folder for this switch. The oldest ones go: of those that were begun, and of those that were only prepared (Not now), each
	# by themselves. What is still needed stays: a switch that didn't finish, the last one among each campy's versions (its list of
	# environments is all that back/updater.py --back has), and the one whose installer is open
	Home()
	old = sorted(n for n in os.listdir(Folder()) if re.match(r"\d{8}-\d{6}-", n))
	needed = {os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))} # this program's own (Launch), if it is there
	for path in Inside(Folder()):
		at = (Read(path) or {}).get("job") if UNFINISHED.fullmatch(os.path.basename(path)) else None
		for env in (Read(os.path.join(at, "job.json")) or {}).get("envs", []) if at else []: # its packages may be an earlier one's
			needed |= {os.path.relpath(wheels, Folder()).split(os.sep)[0] for wheels in WheelsOf(env)}
		needed |= {os.path.basename(at)} if at else set()
	needed |= {os.path.basename(os.path.dirname(entry["log"])) for entry in {entry["where"]: entry for entry in Entries()}.values() if entry.get("log")}
	there = Read(InstallerFile()) or {}
	if isinstance(there.get("folder"), str) and children.Alive(there.get("pid") or 0):
		needed.add(os.path.basename(there["folder"]))
	begun = [n for n in old if os.path.isdir(os.path.join(Folder(), n, "run"))]
	for n in begun[:-KEEP] + [n for n in old if n not in begun][:-KEEP]:
		if n not in needed:
			shutil.rmtree(os.path.join(Folder(), n), ignore_errors=True)
	folder = os.path.join(Folder(), "{}-{}".format(datetime.now().strftime("%Y%m%d-%H%M%S"), name))
	for n in range(100): # two in one second
		try:
			os.makedirs(folder + ("-{}".format(n + 1) if n else ""))
			return folder + ("-{}".format(n + 1) if n else "")
		except FileExistsError:
			pass
	raise Failed("{} is there already".format(folder))


UNFINISHED = re.compile(r"unfinished-[0-9a-f]+\.json")


# ------------------------------------------------------------------ the packages a release adds

# Asked of an environment: which of these names Python finds there, and where; and which packages these files belong to
SEES = r"""
import json, os, sys
from importlib import metadata, util
tops, paths = json.loads(sys.stdin.read())
real = lambda path: os.path.normcase(os.path.realpath(path))
seen, owned, asked = {}, {}, {real(path): path for path in paths}
for top in tops:
	try:
		spec = util.find_spec(top)
	except Exception: # it is there, whatever it is
		seen[top] = ["?"]
		continue
	if spec is not None:
		seen[top] = list(spec.submodule_search_locations or []) or [spec.origin or "?"]
for d in metadata.distributions() if asked else []:
	try:
		for f in d.files or []:
			path = asked.get(real(str(d.locate_file(f))))
			if path:
				owned[path] = d.metadata["Name"]
	except Exception: # one package's damaged record
		continue
print("campy-sees:" + json.dumps([seen, owned]))
"""


def Adds(asked, lines, to, folder, log):
	"""
	The packages an environment lacks for the changed lines of setup.py's list, downloaded: {packages: {name: version}, wheels:
	their folder}. Refused when one that is there would have to be replaced, or would be hidden: nobody's package is touched.
	"""
	os.makedirs(folder)
	report, wheels = os.path.join(folder, "report.json"), os.path.join(folder, "wheels")
	def dry(*options):
		Pip(asked["run"], "install", "--dry-run", *options, "--report", report, *lines, log=log)
		return Read(report)["install"]
	hand = "campy {0} is on this computer, next to the one in use, and nothing else was changed. To use it all the same, close campy's " \
		"programs and type  \"{1}\" -m pip install -e \"{2}\"  yourself: campy can't put the old package back afterwards.".format(
		to["version"], asked["exe"], to["folder"])
	try:
		try:
			items = dry("--no-index") # all there already: no internet needed
		except Failed:
			items = None
		items = items if items == [] else dry()
		specs, adds, other = [], {}, []
		for item in items:
			name, version = item["metadata"]["name"], item["metadata"]["version"]
			vcs = item["download_info"].get("vcs_info")
			specs.append("{} @ {}+{}@{}".format(name, vcs["vcs"], item["download_info"]["url"], vcs["commit_id"]) if vcs else
				"{}=={}".format(name, version))
			adds[Name(name)] = version
			if Name(name) in asked["have"]:
				other.append("{} {}, and it has {}".format(name, version, asked["have"][Name(name)]))
		if other:
			raise Refused("campy {} needs another version of a package that {} has: {}. This never replaces a package of yours. {}".format(
				to["version"], asked["label"], "; ".join(other), hand))
		if not specs:
			return {"packages": {}, "wheels": None}
		Pip(asked["run"], "wheel", "--no-deps", "-w", wheels, *specs, log=log)
		clashes = Clashes(asked, wheels)
		if clashes:
			raise Refused("campy {} needs {} in {}, which would get in front of a package it has: {}. {}".format(to["version"],
				Listed(sorted(adds)), asked["label"], Listed(clashes, 3), hand))
		return {"packages": adds, "wheels": wheels}
	except (Failed, OSError, zipfile.BadZipFile) as e:
		raise Refused("campy {} needs other packages in {} ({}), and they can't be prepared: nothing was changed. {}".format(to["version"],
			asked["label"], ", ".join(lines), e)) from None


def Files(env, wheel):
	"""
	Where a wheel's files go in an environment: [(path, what is written there, how it is told from anybody else's)]: "whole", or
	"script" (pip changes its first line), or "made" (pip makes a program that names this module).
	"""
	out = []
	with zipfile.ZipFile(wheel) as z:
		for name in z.namelist():
			if name.endswith("/"):
				continue
			m = re.fullmatch(r"[^/]+\.data/([^/]+)/(.+)", name)
			kind, rest = m.groups() if m else ("purelib", name)
			base = {"purelib": env["site"], "platlib": env["site"], "scripts": env["scripts"], "data": env["prefix"]}.get(kind)
			if base: # (headers go into a folder of the package's own)
				out.append((os.path.join(base, *rest.split("/")), z.read(name), "script" if kind == "scripts" else "whole"))
			if re.fullmatch(r"[^/]+\.dist-info/entry_points\.txt", name):
				for section, body in re.findall(r"^\[(.+?)\]\s*$(.*?)(?=^\[|\Z)", z.read(name).decode("utf-8", "replace"), re.M | re.S):
					if section.strip() in ("console_scripts", "gui_scripts"):
						for program, module in re.findall(r"^\s*([^\s=#]+)\s*=\s*([\w.]+)", body, re.M):
							out.append((os.path.join(env["scripts"], program + (".exe" if sys.platform == "win32" else "")), module.encode(), "made"))
	return out


def NameOf(wheel):
	return Name(os.path.basename(wheel).split("-")[0])


def BegunFile(wheels):
	return os.path.join(os.path.dirname(wheels), "begun.json")


def Adding(wheels, names):
	"""
	Written down, and on the disk, before pip adds these packages to an environment: only of these can a pip that was stopped have
	left a part. Whatever else is there, half or whole, is somebody's own. (Three rounds of attacks found a package of the
	user's that was taken for such a part by the look of its files.)
	"""
	Write(BegunFile(wheels), sorted(set(Read(BegunFile(wheels)) or []) | set(names)), lasting=True)


def Added(env, of=None):
	"""The wheels of the packages that pip had begun to add to an environment: in this switch, or in one that it took over. of: one's folder."""
	return [wheel for wheels in (WheelsOf(env) if of is None else [of]) for begun in [Read(BegunFile(wheels)) or []] for wheel in Inside(wheels)
		if wheel.endswith(".whl") and NameOf(wheel) in begun]


def HalfThere(env, wheel):
	"""
	Whether a package that a switch had begun to add (Added) isn't whole: a pip that was stopped has left a part of it, or a
	power cut its files empty. Not when somebody has installed it in another way since.
	"""
	with zipfile.ZipFile(wheel) as z:
		names = [name for name in z.namelist() if not name.endswith("/") and not re.match(r"[^/]+\.data/", name)]
	info = next(name.split("/")[0] for name in names if name.endswith(".dist-info/METADATA"))
	if Installed(os.path.join(env["site"], info)) is not None or any(path.endswith(".egg-info") and Name(os.path.basename(path)[:-9].split("-")[0]) ==
			NameOf(wheel) for path in Inside(env["site"])):
		return False
	there = [path for path in (os.path.join(env["site"], *name.split("/")) for name in names) if os.path.isfile(path)]
	return bool(there) and not {os.path.normcase(os.path.normpath(path)) for path in there} <= Owned(env["site"], info)


def Owned(site, but):
	"""Every file that is on the list of some package installed there, other than this one's (but: its .dist-info)."""
	out = set()
	for record in Inside(site):
		if os.path.basename(record) == but:
			continue
		# setup.py install leaves an .egg-info, with its source's list: the same names, when they lie there as they do here
		for name, base in (("RECORD", site), ("SOURCES.txt", site), ("installed-files.txt", record)) if record.endswith((".dist-info", ".egg-info")) else ():
			try:
				with open(os.path.join(record, name), encoding="utf-8", errors="replace", newline="") as f:
					out |= {os.path.normcase(os.path.normpath(os.path.join(base, *row[0].split("/")))) for row in csv.reader(f) if row}
			except (OSError, csv.Error):
				pass
	return out


def Its(path, data, how):
	"""Whether the file there is what pip wrote for this wheel, or the beginning of it: pip was stopped, or the power (the rest is zeros then)."""
	try:
		with open(path, "rb") as f:
			there = f.read()
	except OSError:
		return False
	if how == "made":
		return data in there
	if how == "script":
		there, data = there.partition(b"\n")[2], data.partition(b"\n")[2]
	return data.startswith(there) or data.startswith(there.rstrip(b"\0"))


def Clashes(asked, wheels, only=None):
	"""What new packages would write over, or stand in front of, in an environment: [text]. only: of these names."""
	out, files, tops = [], [], set()
	for wheel in Inside(wheels):
		if only is None or Name(os.path.basename(wheel).split("-")[0]) in only:
			files += Files(asked, wheel)
	for path, _, _ in files:
		rest = os.path.relpath(path, asked["site"]).split(os.sep)
		name, dot, end = rest[0].partition(".")
		if rest[0] != os.pardir and name.isidentifier() and (len(rest) > 1 and not dot or end.split(".")[-1] in ("py", "so", "pyd")):
			tops.add(name)
	there = {path: how for path, data, how in files if os.path.lexists(path)}
	code, said, err = Python(asked["exe"], SEES, timeout=300, given=strictjson.dumps([sorted(tops), sorted(there)]))
	line = next((line for line in said.splitlines() if line.startswith("campy-sees:")), None)
	if line is None:
		raise Failed("{} doesn't say what it has: {}".format(asked["label"], err.strip()[-300:]))
	seen, owned = strictjson.loads(line[11:])
	written = [path for path, _, _ in files]
	for top, places in seen.items():
		mine = os.path.join(asked["site"], top)
		if any(not Same(place, mine) and not any(Same(place, path) for path in written if os.path.dirname(path) == asked["site"]) for place in places):
			out.append("{} ({})".format(top, places[0]))
	for path, data, how in files:
		if path in owned:
			out.append("{} ({})".format(path, owned[path]))
		elif path in there and not Its(path, data, how):
			out.append(path)
	return out


def Cleared(env, wheels):
	"""
	Takes away what a pip that was stopped had written of packages it was adding (wheels), or a power cut has left of them: files
	which weren't there before (Clashes), and are on no other package's list. A package that is whole stays.
	"""
	for wheel in Added(env, wheels):
		if not HalfThere(env, wheel):
			continue
		places = Files(env, wheel)
		info = next(os.path.dirname(path) for path, _, _ in places if path.endswith(os.path.join(".dist-info", "METADATA")))
		theirs = Owned(env["site"], os.path.basename(info)) # somebody may have installed another version of it since, or one with the same files
		files = [(path, data, how) for path, data, how in places if os.path.normcase(os.path.normpath(path)) not in theirs]
		folders = set()
		for path, data, how in files:
			if os.path.isfile(path) and Its(path, data, how):
				os.remove(path)
				folders.add(os.path.dirname(path))
		if os.path.isdir(info):
			shutil.rmtree(info)
		for folder in sorted(folders, key=len, reverse=True):
			while os.path.isdir(folder) and folder not in (env["site"], env["scripts"], env["prefix"]) and set(os.listdir(folder)) <= {"__pycache__"}:
				shutil.rmtree(folder)
				folder = os.path.dirname(folder)


def Leftovers(site):
	"""Takes away what a pip that was stopped has left of campy: Orphans, and what it had put aside (~ampy-2.14.0.dist-info)."""
	for path in Orphans(site):
		(Away if os.path.isdir(path) else os.remove)(path)
	for path in Inside(site):
		if os.path.basename(path).startswith("~") and path.endswith(".dist-info"):
			try:
				with open(os.path.join(path, "METADATA"), encoding="utf-8", errors="replace") as f:
					mine = re.search(r"^Name:\s*campy\s*$", f.read(20000), re.M | re.I)
				if mine:
					shutil.rmtree(path)
			except OSError:
				pass


# ------------------------------------------------------------------ the second half: a program of its own


def BackFile():
	return os.path.join(Folder(), "back", "updater.py")


def BackCommand(root):
	"""What to type to go back when campy itself may not start: a sound copy of this file does it."""
	return 'python "{}" --back "{}"'.format(BackFile(), root)


def Launch(job, panel=None, rig=None):
	"""
	The command that runs the second half: a copy of this file, and what it needs, in the job's folder. panel: {port, key,
	command, cwd} to serve its page meanwhile and open it again; rig: the lock's command, when the panel holds one.
	"""
	here = os.path.dirname(os.path.abspath(__file__))
	run = os.path.join(job["folder"], "run")
	os.makedirs(run, exist_ok=True)
	back = os.path.dirname(BackFile())
	os.makedirs(back, exist_ok=True)
	for name in ("updater.py", "installerpage.py", "strictjson.py", "children.py", "shortcut.py"):
		for folder in (run, back):
			if not Same(here, folder): # back/ is where this may be running from
				shutil.copyfile(os.path.join(here, name), os.path.join(folder, name))
				Lasting(os.path.join(folder, name))
	path = os.path.join(job["folder"], "job.json")
	if Updating(): # another one, begun since this was asked for
		raise Refused(Updating())
	Write(path, dict(job, panel=panel, rig=rig, icons=Icons()), lasting=True) # the last time that it is written
	Announce(Both(job), Goal(job)["version"])
	return [sys.executable, os.path.join(run, "updater.py"), path]


ICON = "Finish installing campy"


def Icons():
	"""
	The way out for somebody whose computer goes off in the middle of it: an icon on the desktop that opens the installer
	again. Its files; [] where none can be made, or there is no desktop: that keeps nobody from switching.
	"""
	try:
		if __package__:
			from campy import shortcut
		else: # the way back by itself: there may be no campy, and there may be an icon already
			there = [path for path in Read(os.path.join(Folder(), "icons.json")) or [] if os.path.exists(path)]
			if there:
				return there
			import shortcut
		desktop = shortcut.Desktop()
		if not os.path.isdir(desktop):
			return []
		path = os.path.join(desktop, ICON + {"win32": ".lnk", "darwin": ".command"}.get(sys.platform, ".desktop"))
		{"win32": shortcut.Windows, "darwin": shortcut.Mac}.get(sys.platform, shortcut.Linux)(path, shortcut.Python(),
			[BackFile(), "--installer"], Folder(), ICON)
		Lasting(path)
		Write(os.path.join(Folder(), "icons.json"), [path], lasting=True)
		return [path]
	except Exception:
		return []


def NotAfterAll(job):
	"""Takes back what Launch announced: something of campy's had started meanwhile."""
	Free(Both(job))
	NoIcons()


def NoIcons():
	"""Takes the icon away once every environment has a whole campy: it has nothing left to do."""
	if any(UNFINISHED.fullmatch(os.path.basename(path)) for path in Inside(Folder())):
		return # another campy of this user's
	for path in Read(os.path.join(Folder(), "icons.json")) or []:
		try:
			os.remove(path)
		except OSError:
			pass


def HandOver(command):
	"""
	This program's end: the second half takes its place. In the same terminal, as the same process, on Linux and macOS; on
	Windows in a window of its own, once this program is gone: the files it has loaded (numpy's, say) can't be replaced before.
	"""
	sys.stdout.flush()
	if sys.platform == "win32":
		subprocess.Popen(command + ["--after", str(os.getpid())], creationflags=subprocess.CREATE_NEW_CONSOLE)
		return 0
	os.execv(command[0], command)


# A panel inside its rig's lock job can't start it (the job ends with the panel): it leaves the command for the panel
# outside the job, which waits for that job's end (campy/panel.py's UnderRig)
OUTER_ENV = "CAMPY_PANEL_OUTER"


def LeaveFor(command):
	Write(os.path.join(Folder(), "handover.json"), {"command": command})


def Left():
	"""The command left by the panel inside the job, once; or None."""
	path = os.path.join(Folder(), "handover.json")
	left = Read(path)
	try:
		os.remove(path)
	except OSError:
		return None
	return (left or {}).get("command")


STOPPED = "Stop was pressed."


def StopFile(folder):
	"""
	Made by whichever comes first: Stop (the installer's page), which the work then finds before its next step; or the work, once the new
	version's check has passed, after which there is nothing left to stop.
	"""
	return os.path.join(folder, "stop")


def MakeStop(folder):
	os.close(os.open(StopFile(folder), os.O_CREAT | os.O_EXCL | os.O_WRONLY)) # FileExistsError: the other one was first


def Untouched(job, why):
	"""The result of a try that changed nothing."""
	whole = not job["half"]
	return {"ok": False, "why": why, "at": job["from"]["version"] if whole else None, "sure": whole, "lost": []}


class Work:
	"""
	A switch to one of its two versions (job["side"]), and the one way back: to job["from"] when a step fails, or Stop was pressed. pip
	install -e in each environment, then the check. job["back"]: why it goes back at once (the process that tried it has died).
	"""

	def __init__(self, job):
		self.job = job
		self.logged = os.path.join(job["folder"], "log.txt")
		self.expect = {"check": 3 + sum(env.get("probe_s") or 15 for env in job["envs"]), "open": 8}
		self.began, self.back = {}, None
		self.Steps(job["side"])

	def Steps(self, side):
		version = self.job[side]["version"]
		self.steps = [["install {}".format(n), "Use campy {} in {}".format(version, env["label"])] for n, env in enumerate(self.job["envs"])] + \
			[["check", "Check that campy {} works".format(version)]] + ([["open", "Open the panel again"]] if self.job.get("panel") and
			not self.back else [])
		self.state = {name: "" for name, _ in self.steps}

	# None of these three may stop the work, least of all the way back: a full disk, a terminal that is gone

	def Log(self, text):
		try:
			with open(self.logged, "a", encoding="utf-8") as f:
				f.write(text + "\n")
		except OSError:
			pass

	def Say(self, text):
		self.Log("{} {}".format(datetime.now().strftime("%-I:%M:%S %p" if sys.platform != "win32" else "%#I:%M:%S %p"), text))
		Print(text)

	def Show(self, name=None, state=None):
		# What the page shows
		if name:
			self.state[name] = state
			if state == "now":
				self.began[name] = time.time()
				self.Say(dict(self.steps)[name] + " ...")
		try:
			Write(os.path.join(self.job["folder"], "status.json"), {"back": self.back, "steps": [{"text": text, "state": self.state[key],
				"expect": self.expect.get(key, INSTALL_S), "began": self.began.get(key)} for key, text in self.steps]})
		except OSError:
			pass

	def Run(self):
		"""
		The result: {ok, why, at (the version in use now), sure (whether every environment has a whole campy), lost (what worked
		before and doesn't now, as text: only when somebody chose that version, or no way back mended it)}.
		"""
		job, why = self.job, self.job.get("back")
		if not why:
			self.Show()
		try:
			Begin(job)
		except OSError as e:
			return Untouched(job, "Nothing was changed: {}.".format(e))
		if job["side"] == "to" and not why:
			try:
				lost = self.Go("to", job["strict"])
				self.NoMoreStop()
				return self.Ends({"ok": True, "why": None, "at": job["to"]["version"], "sure": True, "lost": lost})
			except Exception as e: # whatever it was: back
				why = str(e) or type(e).__name__
				self.Say(why if why == STOPPED else "That didn't work: {}".format(why))
		if why:
			self.back = why
			self.Say("Going back to campy {} ...".format(job["from"]["version"]))
			self.Steps("from")
			self.Show()
		try:
			lost = self.Go("from", False)
			self.Say("campy {} is in use again{}".format(job["from"]["version"], ". This worked before and doesn't now: " + Listed(lost) if lost
				else ", and works as before."))
			return self.Ends({"ok": not why, "why": why, "at": job["from"]["version"], "sure": True, "lost": lost, "checked": not lost})
		except Exception as e:
			self.Say("Going back didn't work{}: {}".format(" either" if why else "", e))
			return {"ok": False, "why": "{} Going back to {} didn't work either: {}".format(why, job["from"]["version"], e) if why else "Going back to {} "
				"didn't work: {}".format(job["from"]["version"], str(e) or type(e).__name__), "at": None, "sure": False, "lost": []}

	def Stops(self, side):
		"""Between two steps: whether Stop was pressed. The way back isn't stopped."""
		if side == "to" and os.path.exists(StopFile(self.job["folder"])):
			raise Failed(STOPPED)

	def NoMoreStop(self):
		try:
			MakeStop(self.job["folder"])
		except FileExistsError:
			raise Failed(STOPPED) from None
		except OSError: # a full disk: no Stop could be written down either
			pass

	def Ends(self, result):
		"""
		Every environment is whole, and checked. That is written down here, and only then is the note of an unfinished switch taken
		away: whatever ends the installer in between, the way back is known, or it is asked about.
		"""
		try:
			Record(self.job, result)
			result = dict(result, written=True)
		except OSError:
			pass
		InUse(self.job["to" if result["ok"] and self.job["side"] == "to" else "from"]["folder"], result["at"])
		Finished(self.job)
		NoIcons()
		return result

	def Go(self, side, strict):
		"""
		One side's campy in every environment, then the check: what worked before and doesn't now, as text ([]: all does);
		strict: Failed when anything does. A campy's own files are never changed, so what doesn't work with the version it worked
		with before isn't the switch's doing (a package that somebody has uninstalled since): that is said, and stops nothing.
		"""
		show, want, envs = self.Show, self.job[side], []
		if About(want["folder"]) is None:
			raise Failed("campy {}'s folder isn't there any more: {}".format(want["version"], want["folder"]))
		for n, env in enumerate(self.job["envs"]):
			self.Stops(side)
			if not os.path.isfile(env["python"]):
				self.Say("{} isn't there any more ({}): left out.".format(env["label"], env["python"]))
				show("install {}".format(n), "gone")
				continue
			envs.append(env)
			show("install {}".format(n), "now")
			adds = env["adds"]
			for wheels in WheelsOf(env):
				Cleared(env, wheels)
			missing = {}
			if side == "to" and adds["packages"]:
				have = (Ask(env["python"]) or {"have": {}})["have"] # one that somebody has installed since is theirs, whatever its version
				missing = {name: version for name, version in adds["packages"].items() if name not in have}
			if missing: # by name, not by file: they are then as if they came from the index
				clashes = Clashes(dict(env, exe=env["python"]), adds["wheels"], missing)
				if clashes:
					raise Failed("{} would get in front of a package that {} has now: {}".format(Listed(sorted(missing)), env["label"], Listed(clashes, 3)))
				Adding(adds["wheels"], missing)
				Pip(env["pip"], "install", "--no-deps", *["{}=={}".format(name, version) for name, version in missing.items()], log=self.Log,
					links=adds["wheels"])
			Leftovers(env["site"])
			if self.Has(env, want): # as it was before a step failed elsewhere: pip may fail here too, with nothing wrong here
				self.Log("{} has campy {} already.".format(env["label"], want["version"]))
			else: # from the folder itself, by ".": its own name may be one that pip reads as something else (campy[rig2])
				aside = Aside(env["scripts"]) if sys.platform == "win32" else {} # (not before Has and Leftovers: a file is missing then)
				try:
					Pip(env["pip"], "install", "--no-deps", "-e", ".", log=self.Log, cwd=want["folder"], links=self.job["tools"][side])
				except Failed:
					for path, old in aside.items(): # pip left all as it was: so is this
						if not os.path.exists(path):
							os.replace(old, path)
					raise
			show("install {}".format(n), "done")
		self.Stops(side)
		show("check", "now")
		modules, lost = Modules(want["folder"]), []
		for env in envs:
			self.Stops(side)
			asked = Ask(env["python"])
			if asked is None or not Uses(asked, want["folder"]) or asked["campy"]["version"] != want["version"]:
				raise Failed("{} says it has campy {}, not {}".format(env["label"], ((asked or {}).get("campy") or {}).get("version"),
					want["version"]))
			if not Loads(asked) or not Same(Loads(asked), want["folder"]):
				raise Failed("{} has campy {} installed, and Python loads campy from {} there".format(env["label"], want["version"], Loads(asked)))
			if not Same(Runs(env["site"]) or "", want["folder"]):
				raise Failed("{}'s campy {} isn't whole: {}".format(env["label"], want["version"], Listed(Orphans(env["site"]) + Records(env["site"]))))
			works = Probe(env["python"], modules)
			self.Log("{}: works: {} of {}. Not: {}".format(env["label"], sum(v is None for v in works.values()), len(works),
				{k: v for k, v in works.items() if v is not None}))
			gone = Lost(env["works"], works)
			if gone and strict:
				raise Failed("In {}, this worked before and doesn't with campy {}: {}".format(env["label"], want["version"], Listed(gone, 3)))
			lost += ["{}, in {}".format(what, env["label"]) for what in gone]
		for path, why in (Takes(envs[0]["python"], self.job["configs"]) if envs else {}).items():
			if why and os.path.exists(path):
				if strict:
					raise Failed("campy {} doesn't take a config that worked before, {}: {}".format(want["version"], path, why))
				lost.append("{} ({})".format(path, why))
		show("check", "done")
		return lost

	def Has(self, env, want):
		"""Whether an environment has this version already, whole, and pip's record there says so too."""
		return Same(Runs(env["site"]) or "", want["folder"]) and \
			[os.path.basename(path).lower() for path in Records(env["site"])] == ["campy-{}.dist-info".format(want["version"]).lower()]


class Installer:
	"""
	The installer's page (campy/installerpage.py) and what is pressed on it. In the panel's place it is at the panel's address,
	with the panel's key, so the open tab stays; opened by the icon, at an address of its own. This computer only, as the panel
	(campy/panel.py's Refused): the right key, by this computer's name, and no other page's request.
	"""

	def __init__(self, port=None, key=None, folder=None):
		self.key, self.server, self.tickets = key or secrets.token_urlsafe(18), None, Tickets()
		self.view, self.work = {"state": "running", "title": "One moment", "steps": []}, None # work: the folder of what runs now
		self.stopped, self.pressed, self.woken = None, None, threading.Event() # stopped: when Stop was pressed
		it = self

		class Handler(http.server.BaseHTTPRequestHandler):
			def log_message(self, *args):
				pass

			def Send(self, code, body, kind="application/json"):
				data = (body if isinstance(body, str) else strictjson.dumps(body)).encode("utf-8")
				self.send_response(code)
				self.send_header("Content-Type", kind + "; charset=utf-8")
				self.send_header("Content-Length", str(len(data)))
				self.send_header("Cache-Control", "no-store")
				self.end_headers()
				self.wfile.write(data)

			def Ours(self):
				host = (self.headers.get("Host") or "127.0.0.1").strip().lower()
				name = host[:host.find("]") + 1] if host.startswith("[") else host.split(":")[0]
				return name in ("127.0.0.1", "localhost", "[::1]") and self.headers.get("Origin") in (None, "http://" + host)

			def Path(self):
				# The path that is asked for, by somebody who may ask; else None
				url, given = urlparse(self.path), parse_qs(urlparse(self.path).query).get("t", [""])[0]
				return url.path if self.Ours() and given.isascii() and secrets.compare_digest(given, it.key) else None

			def do_GET(self):
				path = self.Path()
				if path is None and self.Ours() and it.tickets.Takes(self.path):
					return ToPage(self, it.key)
				if path is None:
					return self.Send(403, {"error": "wrong key"})
				if path == "/ticket":
					return self.Send(200, {"ticket": it.tickets.Give()})
				if path == "/status.json":
					return self.Send(200, {"updating": it.Status()})
				if path == "/":
					return self.Send(200, installerpage.PAGE, "text/html")
				return self.Send(404, {"error": "campy's version is being changed"})

			def do_POST(self):
				data = self.rfile.read(min(100000, max(0, int(self.headers.get("Content-Length") or 0))))
				path = self.Path()
				if path is None:
					return self.Send(403, {"error": "wrong key"})
				try:
					body = strictjson.loads(data.decode("utf-8")) if data else {}
				except ValueError:
					body = {}
				error = it.Press(path, body if isinstance(body, dict) else {})
				self.Send(409 if error else 200, {"error": error} if error else {"ok": True})
				self.wfile.flush()
				if not error:
					it.woken.set() # only now: Close and Open the panel end this program, and the page waits for its answer

		class Server(http.server.ThreadingHTTPServer):
			daemon_threads = True
			if sys.platform == "win32": # as campy/panel.py's PanelServer
				allow_reuse_address = False

				def server_bind(self):
					self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
					super().server_bind()
		for attempt in range(50): # the panel is only just letting go of its own
			try:
				self.server = Server(("127.0.0.1", port or 0), Handler)
				break
			except OSError:
				time.sleep(0.2)
		if self.server is not None:
			self.url = "http://127.0.0.1:{}/?t={}".format(self.server.server_address[1], self.key)
			threading.Thread(target=self.server.serve_forever, daemon=True).start()
			self.Keeps(folder)

	def Keeps(self, folder):
		"""Says that it is open, and which switch's folder it needs: NewFolder deletes none that an open installer runs from."""
		try:
			Home()
			Write(InstallerFile(), {"pid": os.getpid(), "url": self.url, "folder": folder})
		except OSError:
			pass

	def Status(self):
		said = dict(self.view, now=time.time())
		if self.work is not None:
			said.update(Read(os.path.join(self.work, "status.json")) or {})
			if said.get("back"): # a step failed, and it goes back
				said.update(title="Going back to campy {}".format(said["from"]), why=said["back"] if said["back"] == STOPPED else
					"That didn't work: " + said["back"], stop=False)
			elif self.stopped is not None and said["state"] == "running":
				said.update(title="Stopping", text="It stops when the step that runs is done, in half a minute at most, and stays with campy "
					"{}.".format(said["from"]), stop=False)
			said["logfile"] = os.path.join(self.work, "log.txt")
			try:
				with open(said["logfile"], encoding="utf-8", errors="replace") as f:
					said["log"] = "".join(f.readlines()[-60:])[-6000:]
			except OSError:
				pass
		return said

	def Shows(self, state, title, work=None, **more):
		self.work, self.stopped, self.pressed = work, None, None
		self.woken.clear()
		self.view = dict({"state": state, "title": title, "steps": []}, **more)

	def Press(self, path, body):
		"""A button: an error text, or None."""
		said = self.Status()
		if path == "/stop":
			if said["state"] != "running" or not said.get("stop"):
				return "It can't be stopped now."
			at = time.monotonic()
			try:
				if self.work is not None:
					MakeStop(self.work)
			except FileExistsError:
				return "It can't be stopped any more: campy {} is in use in a moment. You can go back from it.".format(said.get("to"))
			except OSError: # a full disk: the work can't be told, and is ended now
				at -= STOP_S
			self.stopped = at
		elif path == "/choose" and said["state"] == "choose":
			if body.get("folder") not in [c["folder"] for c in said["choices"]]:
				return "That isn't one of the two versions."
			self.pressed = body["folder"]
		elif path in ("/open", "/close") and said["state"] == "done":
			self.pressed = path[1:]
		else:
			return "campy's version is being changed: wait until the panel is open again."
		return None

	def Wait(self, timeout=None):
		"""What is pressed, once it is; None after timeout seconds."""
		self.woken.wait(timeout)
		return self.pressed

	def Close(self):
		if self.server is not None:
			self.server.shutdown()
			self.server.server_close()
			try:
				os.remove(InstallerFile())
			except OSError:
				pass


def InstallerFile():
	return os.path.join(Folder(), "installer.json")


# A browser is started with the address on its command line, which on Linux every user of the computer can read: so that one holds a
# ticket, good for one visit, and its answer sends the browser on to the page's own address, with the key. The panel's too
TICKET_S = 120


class Tickets:
	def __init__(self):
		self.given, self.lock = {}, threading.Lock()

	def Give(self):
		ticket = secrets.token_urlsafe(18)
		with self.lock:
			self.given[ticket] = time.monotonic()
		return ticket

	def Takes(self, path):
		"""Whether an address (/?ticket=...) holds a ticket that is good: once."""
		url = urlparse(path)
		ticket = parse_qs(url.query).get("ticket", [""])[0]
		with self.lock:
			at = self.given.pop(ticket, None) if url.path == "/" else None
		return at is not None and time.monotonic() - at < TICKET_S


def ToPage(handler, key):
	"""The answer to a good ticket."""
	handler.send_response(303)
	handler.send_header("Location", "/?t=" + key)
	handler.send_header("Content-Length", "0")
	handler.send_header("Cache-Control", "no-store")
	handler.send_header("Referrer-Policy", "no-referrer")
	handler.end_headers()


def ForBrowser(url):
	"""The address to start a browser with for a page of campy's (/?t=<key>), the key not in it; url itself when the page gives no ticket."""
	try: # never through a proxy
		with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url.replace("/?", "/ticket?"), timeout=3) as r:
			return "{}/?ticket={}".format(url.partition("/?")[0], strictjson.loads(r.read().decode("utf-8"))["ticket"])
	except (OSError, ValueError, KeyError, TypeError): # an older campy's
		return url


def Open():
	"""
	The address of the installer that is open on this computer for this user, or None. It must answer: the file outlives an
	installer that was killed, and after a restart its process's number is soon another program's.
	"""
	said = Read(InstallerFile())
	url = said.get("url") if isinstance(said, dict) else None
	if not isinstance(url, str) or not re.match(r"http://127\.0\.0\.1:\d+/\?t=", url) or not children.Alive(said.get("pid") or 0):
		return None
	try: # never through a proxy
		with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url.replace("/?", "/status.json?"), timeout=3) as r:
			return url if "updating" in strictjson.loads(r.read().decode("utf-8")) else None
	except (OSError, ValueError):
		return None


def Record(job, result, folder=None):
	"""The switch's end, for the page, and for campy-update --back: history.json's newest entry. folder: what is in use, when it is neither's."""
	folder = folder or (Goal(job) if result["ok"] else job["from"])["folder"]
	notes = job["notes"] if result["ok"] or job["side"] == "from" else job["turned"] # those for the version that is in use now
	entry = {"format": FORMAT, "kind": job["kind"], "from": Other(job), "to": Goal(job), "where": Place(job["to"]["folder"]), "ended": Stamp(),
		"log": os.path.join(job["folder"], "log.txt"), "notes": notes + [AbsentNote(env, folder) for env in Absent(job)], "seen": False}
	if job["side"] == "from": # the version it went back from was never in use, as far as anybody knows: not one to go back to (Before)
		entry["undone"] = True
	entry.update(result)
	path = os.path.join(Folder(), "history.json")
	Write(path, (Entries() + [entry])[-50:])
	return entry


CUT_OFF = {"ok": None, "why": "It was cut off: the computer went off, or its window was closed.", "at": None, "sure": False, "lost": []}


def Fresh(folder):
	"""Takes away what an earlier try of this switch left in its folder. (Not as the try begins: Stop may be there by then.)"""
	for name in ("begun", "result.json", "status.json", "stop"):
		try:
			os.remove(os.path.join(folder, name))
		except OSError:
			pass


def Attempt(job, installer=None, back=None):
	"""
	The work, in a process of its own: its crash isn't the installer's. Where the panel holds a rig's lock, as a job of that lock
	(rig.py run --no-wait): never beside somebody else's. Its result, also when it left none (crashed: then). back: why it only goes
	back. What differs from one try to the next is on its command line: nothing is written for it, which a full disk would refuse.
	"""
	folder, rig = job["folder"], job.get("rig")
	told = strictjson.dumps({"side": job["side"], "strict": job["strict"], "half": job["half"] or back is not None, "back": back, "installer": os.getpid()})
	stopped = lambda: installer is not None and installer.stopped is not None
	for attempt in range(24): # what the closed panel left is still ending
		p = subprocess.Popen((rig + ["--"] if rig else []) + [sys.executable, os.path.abspath(__file__), os.path.join(folder, "job.json"),
			"--inside", told])
		while p.poll() is None:
			time.sleep(0.1)
			if stopped() and time.monotonic() - installer.stopped > STOP_S and not (Read(os.path.join(folder, "status.json")) or {}).get("back"):
				EndWork(folder) # a step that doesn't end. Once it goes back it has heard of Stop, and takes the time that it needs
		result = Read(os.path.join(folder, "result.json"))
		if result is not None:
			return result
		if not rig or os.path.exists(os.path.join(folder, "begun")):
			side, why = Whole(job), back or (STOPPED if stopped() else None)
			checked = not os.path.exists(UnfinishedFile(job["to"]["folder"])) # taken away once the check has passed (Finished)
			if side == "from" or side == "to" and checked and not why: # it hadn't begun; or only its result couldn't be written
				Finished(job)
				ok = side == job["side"] and not why
				return {"ok": ok, "why": None if ok else why or "It was ended, or a step failed: see the log.", "at": job[side]["version"],
					"sure": True, "lost": []}
			return dict(CUT_OFF, why=STOPPED if stopped() else "The work ended before it was done (exit code {}).".format(p.returncode), crashed=True)
		if stopped():
			return Untouched(job, STOPPED)
		if p.returncode != 75: # EX_TEMPFAIL: busy
			break
		time.sleep(5)
	whole = not job["half"] and back is None
	return dict(Untouched(job, "The rig's lock didn't let it run ({}), so nothing was changed{}.".format("someone else uses the rig" if
		p.returncode == 75 else "exit code {}".format(p.returncode), "" if whole else ": an environment may still be without campy")),
		at=job["from"]["version"] if whole else None, sure=whole)


def EndWork(folder):
	# The work and all it started (pip, python): it is a group of its own (Main's --inside)
	pid = (Read(os.path.join(folder, "begun")) or {}).get("pid")
	if not pid:
		return # not there yet: asked again in a moment
	try:
		if sys.platform == "win32":
			subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
		else:
			os.killpg(pid, signal.SIGKILL)
	except OSError:
		pass


def Turned(job, side):
	"""A switch's record as it is for one of its two directions: with the notes, and the kind, of that one."""
	new = dict(Renewed(job), side=side)
	if side != job["side"]:
		new.update(notes=job["turned"], turned=job["notes"])
	return dict(new, kind=Kind(new))


def Toward(job, side):
	"""A switch that didn't finish, tried again in one of its two directions, whichever version each environment has now."""
	return dict(Turned(job, side), half=True, strict=False, defaults=None)


def Switch(job, installer=None):
	"""
	A try of a switch to its end: (its result, written down). The work goes back by itself when a step fails; it is started again for
	that here only when its process has died. When somebody took the switch back (side: from) and that fails, there is nothing to go
	back to: it is asked about.
	"""
	beat, before = Beat(Both(job), Goal(job)["version"]), Deaf() # the work goes on without this program: so its sign must stay, too
	def tries(title, back=None, **more):
		Fresh(job["folder"])
		if installer is not None:
			installer.Shows("running", title, job["folder"], **dict({"from": job["from"]["version"], "to": job["to"]["version"],
				"opens": bool(job.get("panel")), "keep": KEEPS if job.get("icons") else ""}, **more))
		result = Attempt(job, installer, back)
		return result, result.pop("crashed", False)
	try:
		try:
			beat.Start()
		except OSError as e:
			result = Untouched(job, "Nothing was changed: {}.".format(e))
		else:
			result, died = tries("Going back to campy {}".format(job["from"]["version"]) if job["side"] == "from" else
				"Switching to campy {}".format(job["to"]["version"]), stop=not job["half"])
			if died and job["side"] == "to":
				why = result["why"]
				Print("{} Going back to campy {} ...".format(why, job["from"]["version"]))
				result, _ = tries("Going back to campy {}".format(job["from"]["version"]), why, why=why, stop=False)
				if not result["sure"] and not result["why"].startswith(why):
					result = dict(result, why="{} Going back didn't work either: {}".format(why, result["why"]))
		try:
			if not result.pop("written", False):
				Record(job, result)
		except OSError as e:
			Print("This couldn't be written down ({}): campy-update --back won't know of it, campy-update --use does.".format(e))
	finally:
		beat.Stop()
		Heard(before)
	if result["sure"]:
		NoIcons()
	return result


KEEPS = "You can close this page: the installer goes on, and the panel's icon opens it again. If the computer goes off in the middle, " \
	"double-click “Finish installing campy” on the desktop once it is on again."


def Told(job, result):
	"""How it ended, for a terminal."""
	Print("Done: campy {} is in use.".format(result["at"]) if result["ok"] else "campy {} is not in use. {}".format(Goal(job)["version"],
		result["why"]))
	if result["lost"]:
		Print("This worked before and doesn't now: {}".format(Listed(result["lost"])))
	for note in AbsentNotes(job, result) if result["sure"] else []:
		Print("Note: " + note)
	if result["ok"]:
		Print("campy {0} is still here: campy-update --use {0} {1} it.".format(Other(job)["version"], "goes back to" if job["side"] == "to" else
			"switches to"))
	elif result["sure"]:
		Print("campy {} is in use{}.".format(result["at"], ", and works as before" if result.get("checked") and not result["lost"] else ""))
	else:
		Print("An environment may be without campy now. Both versions are whole on this computer. To finish it:  {}".format(
			BackCommand(job["to"]["folder"])))
	Print("Its log: {}".format(os.path.join(job["folder"], "log.txt")))


def Asks(job, result, installer):
	"""The page's question after a switch that left things half done: the job that somebody chooses. It waits as long as it takes."""
	choices = [{"folder": job["from"]["folder"], "version": job["from"]["version"], "label": "Go back to {}".format(job["from"]["version"])},
		{"folder": job["to"]["folder"], "version": job["to"]["version"], "label": "Finish switching to {}".format(job["to"]["version"])}]
	while True:
		installer.Shows("choose", "Switching to campy {} didn't finish".format(job["to"]["version"]), why=result["why"], choices=choices,
			text="A Python environment may be without campy now, or with one that wasn't checked, so don't record yet. Both versions are "
			"complete on this computer. Which one do you want to use? If you aren't sure, go back to {}: you recorded with it before, and "
			"can switch again at any time.".format(job["from"]["version"]), logfile=os.path.join(job["folder"], "log.txt"),
			keep=KEEPS if job.get("icons") else "")
		folder, running = installer.Wait(), Running()
		if not running and not Updating():
			return Toward(job, "from" if folder == job["from"]["folder"] else "to")
		result = dict(result, why=Updating() or "These programs of campy's are running: {}. Stop them, or let them finish, then choose "
			"again.".format(Listed(running)))


def Print(text):
	# On a terminal that may be gone (a closed window, | head)
	try:
		print(text, flush=True)
	except (OSError, ValueError):
		sys.stdout = open(os.devnull, "w")


KEYS = [getattr(signal, name) for name in ("SIGINT", "SIGTSTP") if hasattr(signal, name)] # Ctrl-C, and Ctrl-Z


def Deaf():
	"""
	Ctrl-C and Ctrl-Z do nothing from now on, here and in what this starts: the one would leave campy half updated, the other
	would stop the update and the sign that it runs, and moves campy under a recording once it goes on. What they did before.
	"""
	return {key: signal.signal(key, signal.SIG_IGN) for key in KEYS}


def Heard(before):
	"""Ctrl-C and Ctrl-Z do again what they did before Deaf."""
	for key, did in before.items():
		signal.signal(key, did)


def WaitFor(command):
	"""Runs the second half, and waits for it."""
	before = Deaf()
	try:
		return subprocess.call(command)
	finally:
		Heard(before)


def Gone(pid, timeout=60):
	"""Waits until a process has ended."""
	t0 = time.monotonic()
	while children.Alive(pid) and time.monotonic() - t0 < timeout:
		time.sleep(0.1)


def Aside(scripts):
	"""
	Windows: a program that runs can't be replaced or deleted, but its file can be renamed: campy-update.exe itself, which
	waits for this, and any other of campy's that still runs. pip then writes a new one. The ones left by an earlier update go.
	Returns those renamed: {the program's path: where it is now}.
	"""
	moved = {}
	for name in os.listdir(scripts) if os.path.isdir(scripts) else []:
		path = os.path.join(scripts, name)
		if re.fullmatch(r"(campy-[a-z-]+|iobox-d)\.exe\.old-[0-9a-f]+", name):
			try:
				os.remove(path)
			except OSError:
				pass # still running
		elif re.fullmatch(r"(campy-[a-z-]+|iobox-d)\.exe", name):
			try:
				open(path, "r+b").close()
			except OSError:
				moved[path] = "{}.old-{}".format(path, secrets.token_hex(4))
				os.replace(path, moved[path])
	return moved


def Ways():
	"""What this user can go back to: [(the folder in use, the folder before it)], one for each campy; those that didn't finish first."""
	out, seen = [], set()
	for path in Inside(Folder()):
		job = Noted(path) if UNFINISHED.fullmatch(os.path.basename(path)) else None
		if job is not None and Unfinished(job["to"]["folder"]) is not None:
			out.append((job["to"]["folder"], job["from"]["folder"], True))
			seen.add(Place(job["to"]["folder"]))
	for entry in reversed(History()):
		if entry.get("ok") and entry["where"] not in seen:
			seen.add(entry["where"])
			before = Before(entry["to"]["folder"])
			if before is not None:
				out.append((entry["to"]["folder"], before["folder"], False))
	return out


def ByItself(argv):
	"""python back/updater.py --back [folder]: the way back from a sound copy of this file, whatever state campy itself is in."""
	given, yes = next((arg for arg in argv if not arg.startswith("-")), None), "--yes" in argv
	def stop():
		if Updating() or Running():
			raise Refused(Updating() or "These programs of campy's are running: {}. Stop them first.".format(Listed(Running())))
	try:
		stop()
		ways = [way for way in Ways() if given is None or Place(way[0]) == Place(given)]
		if given is None and any(half for _, _, half in ways):
			ways = [way for way in ways if way[2]]
		if not ways:
			raise Refused("There is no version to go back to{}.".format(" for {}".format(given) if given else " on this computer"))
		if len(ways) > 1:
			raise Refused("There is more than one campy on this computer. Say which goes back:\n" + "\n".join("  " + BackCommand(root) for root, _, _
				in ways))
		root, folder, _ = ways[0]
		live, others = LastEnvironments(root)
		job = Prepare(root, folder=folder, live=live, others=others, say=lambda text: print(text + " ...", flush=True))
		print("campy goes back to {} ({}), in {}.".format(Goal(job)["version"], folder, Listed([env["label"] for env in job["envs"]])))
		for note in job["notes"]:
			print("  Note: " + note)
		if not yes and input("Go on? [y/N] ").strip().lower() not in ("y", "yes"):
			print("Nothing was changed.")
			return 1
		stop()
		command = Launch(job)
		if Running(): # looked for before and after nothing more can start
			NotAfterAll(job)
			stop()
	except (Refused, Failed, OSError) as e:
		print(e, file=sys.stderr)
		return 1
	return WaitFor(command)


def LastEnvironments(root):
	# The pythons of the newest switch, live tracking's and the others: campy's own lists of them can't be asked here
	half, last = Unfinished(root), Last(root)
	job = half or Read(os.path.join(os.path.dirname((last or {}).get("log") or ""), "job.json")) or {}
	return job.get("live", []), job.get("others", []) + [env["python"] for env in job.get("envs", [])]


def ByIcon(argv):
	"""
	python back/updater.py --installer: what the desktop icon opens after a switch that was cut off. It says what happened, asks
	which of the two versions to use, and finishes it, in a browser, with nothing of campy's needed.
	"""
	there = Open()
	if there: # it runs already: its page
		Print("The installer is open: {}".format(there))
		return Browse(there, argv)
	installer = Installer()
	if installer.server is None:
		Print("The installer's page can't be opened on this computer. In a terminal:  python \"{}\" --back".format(BackFile()))
		return 1
	Print("campy's installer: {}\nLeave this window open until it is done.".format(installer.url))
	Browse(installer.url, argv)
	try:
		try:
			halves = [Noted(path) for path in Inside(Folder()) if UNFINISHED.fullmatch(os.path.basename(path))]
			gone = [(half, env) for half in halves if half for env in Absent(half)] # (before Ways, which may find them finished)
			job = next((Unfinished(root) for root, _, half in Ways() if half), None)
		except TooNew as e:
			installer.Shows("done", "The switch can't be finished from here", text=str(e), bad=True)
			installer.Wait(IDLE_S)
			return 1
		if job is None:
			NoIcons()
			installer.Shows("done", "There is nothing to finish", text="Every Python environment{} has a whole campy. Open the panel with its own "
				"icon.".format(" that is there now" if gone else ""), notes=[AbsentNote(env, half["from"]["folder"]) for half, env in gone])
			installer.Wait(IDLE_S)
			return 0
		installer.Keeps(job["folder"])
		result = {"why": "The computer went off, or the installer was closed, before it was done."}
		while True:
			job = Asks(job, result, installer)
			result = Switch(job, installer)
			Told(job, result)
			if result["sure"]:
				break
		again = job.get("panel")
		gone = AbsentNotes(job, result)
		installer.Shows("done", "campy {} is in use".format(result["at"]), why=None if result["ok"] else result["why"], notes=gone + result["lost"],
			text="Every Python environment{} has a whole campy again. This worked before the switch, and doesn't now:".format(" that is there now" if gone
			else "") if result["lost"] else "Every Python environment that is there now has a whole campy again." if gone else
			"Everything is in order again.", opens=bool(again))
		if installer.Wait(IDLE_S) == "open" and again:
			installer.Close()
			return Reopen(again)
		return 0
	finally:
		installer.Close()


IDLE_S = 900 # how long the installer's last page stays, with nobody pressing anything


def Browse(url, argv):
	if "--no-browser" not in argv:
		try:
			webbrowser.open(ForBrowser(url))
		except Exception:
			pass # its address is in the window
	return 0


def Reopen(panel):
	"""The panel again, in this program's place."""
	command, cwd = panel["command"], panel["cwd"]
	for key in KEYS: # the panel's own again
		signal.signal(key, signal.SIG_DFL)
	if sys.platform == "win32":
		return subprocess.call(command, cwd=cwd)
	os.chdir(cwd)
	os.execv(command[0], command)


def Main(argv):
	if "--back" in argv:
		return ByItself(argv)
	if "--installer" in argv:
		return ByIcon(argv)
	path = argv[0]
	Deaf()
	job = Read(path)
	if "--inside" in argv: # the work itself, in a process of its own (Attempt)
		told = strictjson.loads(argv[argv.index("--inside") + 1])
		job = dict(Turned(job, told["side"]), **told)
		try:
			if sys.platform != "win32":
				os.setpgrp() # EndWork ends it with all it started
		except OSError: # it is the first of its session, and so of a group
			pass
		beat = Beat(Both(job), Goal(job)["version"]) # its own sign too: it goes on when the installer is gone
		try:
			Write(os.path.join(job["folder"], "begun"), {"pid": os.getpid()}) # from here on, no result means that it was cut off
			beat.Start()
		except OSError:
			pass
		result = Work(job).Run()
		beat.done.set() # the installer takes the sign away
		try:
			Write(os.path.join(job["folder"], "result.json"), result)
			if not children.Alive(job["installer"]): # its window was closed: nobody else writes it down, and cleans up
				if not result.get("written"):
					Record(job, result)
				Free(Both(job))
		except OSError: # a full disk: the installer looks for itself (Whole)
			pass
		return 0
	Print("campy {} is being switched to {}. Don't close this window: it takes a minute or two.".format(Other(job)["version"],
		Goal(job)["version"]))
	installer = None
	try:
		if "--after" in argv:
			Gone(int(argv[argv.index("--after") + 1]))
		if job["panel"]:
			installer = Installer(job["panel"]["port"], job["panel"]["key"], job["folder"])
			if installer.server is None: # somebody else took the panel's address: without a page, then
				installer = None
		result = Switch(job, installer)
		Told(job, result)
		while installer is not None and not result["sure"]:
			job = Asks(job, result, installer)
			result = Switch(job, installer)
			Told(job, result)
		if installer is not None:
			installer.Shows("running", "campy {} is in use".format(result["at"]), text="The panel opens here by itself.", steps=[{"text":
				"Open the panel again", "state": "now", "expect": 8, "began": time.time()}])
			time.sleep(1.5) # the tab asks once a second: it has seen the end
	finally:
		if installer is not None:
			installer.Close()
	if not job["panel"]:
		return 0 if result["ok"] else 1
	return Reopen(job["panel"])


if __name__ == "__main__":
	sys.exit(Main(sys.argv[1:]))
