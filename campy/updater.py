"""
Moves campy's own folder, a git clone, to a newer release, and installs it again in every Python environment that runs it.

campy-update (campy/update.py) and campy-session's panel are the ways in. The work is in two halves:

  Prepare   while campy still runs. Changes nothing campy runs from: it fetches the release's tag, says why this copy
            can't be updated (Refused), finds the environments, tries the release's install in each, and downloads what
            both the update and the way back will need. No internet, or a package that isn't to be had, ends here.
  Run       once campy's programs have closed: Windows locks the files of a running program. It is a program of its own,
            a copy of this file outside the clone (standard library only), given a job file: the clone is fast-forwarded,
            campy is installed in each environment, and what worked before must still work. If anything fails, all of it
            goes back to the version before, without the internet, and is checked the same way. Then the panel opens again.

Which copies (Copy): a clone whose origin is github.com/olinesn/campy, with no changed files and no commits of its own,
whose commit is an ancestor of the release's, and the release's an ancestor of the official master: git merge --ff-only,
on whatever branch it is. Nobody's change is ever discarded, stashed or merged: of the files the two versions differ in,
one is replaced or deleted only when it is exactly campy's own of one of the two (Repair), or not there; anything else
there, tracked, ignored or not, stops the update, and the way back (InTheWay).

Which environments (Environments): those whose installed campy is this folder (pip install -e), among this one, the
registered live-tracking one (~/.campy/envs.json), those the configs name, conda's, and the usual places of venvs. One it
can't change is named, with the command to type in it.

What is installed: campy alone (--no-deps). Other packages only when setup.py's list has changed between the two versions:
the changed lines, in an environment that had all of the old list, that has the package itself, or where something that
works now would stop without them. So the live-tracking environment, installed without campy's other packages, stays as it is.

What is checked (Probe, Takes): in each environment, which of campy's modules import, and campy-acquire --help; and which
configs campy-config accepts. What works before must work after. It is tried twice: with the release's files in a folder
of their own, before anything changes, so that a release that can't work here is refused with the panel still open; and
once it is installed. "import campy" alone proves nothing: its __init__ imports nothing.

~/.campy/updates/ holds:
- a folder for each update: job.json, status.json, log.txt, the packages it kept;
- unfinished.json, from before the first change until campy is whole again and checked, the new version or the old: the one
  thing that says whether campy may be half changed (Unfinished), whatever ended the update, and however often a way back was
  tried and refused since;
- history.json: how each one ended, for the page, and for taking the newest finished one back (Standing);
- updating.json while one runs, with the time in it, by this computer's clock, every few seconds (Updating): campy-acquire,
  campy-live and campy-session then don't start. A second one is in the clone's .git, for the other users of the same copy;
- back/, a sound copy of this file: python back/updater.py --back takes an update back also when campy itself can't start.
The folder is its user's alone: the panel's key is in it.
"""

import ast, http.server, os, re, secrets, shutil, signal, socket, subprocess, sys, tarfile, tempfile, threading, time, zipfile
from datetime import datetime
from urllib.parse import parse_qs, urlparse
from urllib.request import url2pathname

if __package__:
	from campy import children, strictjson
else: # run as a copy of this file (Launch), with copies of these two beside it: never the campy being changed
	import children, strictjson

OFFICIAL = "github.com/olinesn/campy"
FRESH_S = 60 # an updating.json touched this recently: an update runs
BEAT_S = 5
MOST_CONFIGS = 500 # tried with a new version
KEEP = 3 # updates whose folders (their packages: the way back) are kept
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Refused(Exception):
	"""This copy can't be updated, and nothing was changed: why, and what to do."""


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


def Write(path, value, mode=0o600):
	# In one step, readable by its user only (mode), and tried again a moment on Windows, where a reader has it open
	tmp = "{}.{}.{}.tmp".format(path, os.getpid(), threading.get_ident())
	with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
		strictjson.dump(value, f, indent=1)
	os.chmod(tmp, mode)
	for attempt in range(40):
		try:
			os.replace(tmp, path)
			return
		except PermissionError:
			time.sleep(0.05)
	os.remove(tmp)
	raise PermissionError("could not write {}".format(path))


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
	"""Why campy can't start now: it is being updated. None when it isn't. Every program of campy's that records asks."""
	for mark in Marks(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))):
		said = Read(mark)
		if not isinstance(said, dict):
			continue
		# By the time in it, this computer's clock (a file server has a clock of its own); or the file's, touched where a full
		# disk took no new one. Older: it ended without a word, which keeps nobody from recording
		beats = [said.get("beat"), os.stat(mark).st_mtime if os.path.exists(mark) else None]
		if any(isinstance(beat, (int, float)) and -FRESH_S < time.time() - beat < FRESH_S for beat in beats):
			return "campy is being updated on this computer (to {}): start it again once that has finished, in a few minutes.".format(
				said.get("to") or "another version")
	return None


def Announce(clone, to):
	"""Nothing of campy's starts from now on."""
	Home()
	for mark in Marks(clone):
		Write(mark, {"to": to, "pid": os.getpid(), "beat": time.time()}, mode=0o644) # the other users' programs read it


def Free(clone):
	"""Lets campy's programs start again."""
	for mark in Marks(clone):
		try:
			os.remove(mark)
		except OSError:
			pass


def UnfinishedFile():
	return os.path.join(Folder(), "unfinished.json")


def Begin(job, moving=False):
	"""campy may be half changed from now on (moving: its own files too), until Finished."""
	Home()
	Write(UnfinishedFile(), {"base": job.get("base") or job["folder"], "moving": moving})


def Finished():
	"""campy is whole again, and checked. (A file taken away: that works on a full disk too.)"""
	try:
		os.remove(UnfinishedFile())
	except FileNotFoundError:
		pass


def Unfinished():
	"""The update that campy may be half changed by: (its job, whether git had begun to move files); None when it is whole."""
	half = Read(UnfinishedFile())
	job = Read(os.path.join(half["base"], "job.json")) if isinstance(half, dict) and isinstance(half.get("base"), str) else None
	if job is None:
		return None
	try:
		at = Git(job["clone"], "rev-parse", "HEAD").strip()
	except (Failed, Refused):
		return job, bool(half.get("moving"))
	if at not in (job["from"]["commit"], job["to"]["commit"]): # moved on by hand since: not that update's any more
		Finished()
		return None
	return job, bool(half.get("moving"))


class Beat:
	"""What Announce wrote, kept fresh for as long as the update runs, by a thread."""

	def __init__(self, clone, to):
		self.clone, self.to, self.done, self.thread = clone, to, threading.Event(), None

	def Start(self):
		Announce(self.clone, self.to)
		self.thread = threading.Thread(target=self.Run, daemon=True)
		self.thread.start()
		return self

	def Run(self):
		while not self.done.wait(BEAT_S):
			try:
				Announce(self.clone, self.to)
			except OSError: # a full disk
				for mark in Marks(self.clone):
					try:
						os.utime(mark)
					except OSError:
						pass

	def Stop(self):
		self.done.set()
		if self.thread is not None:
			self.thread.join()
		Free(self.clone)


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


def Copy(clone, cut_off=()):
	"""
	What this copy is, {commit, branch, version}; Refused when it isn't an official, unchanged clone. cut_off: the two
	commits of an update that was cut off, whose half-moved files are no change of anybody's.
	"""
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
	if cut_off:
		changed = Others(clone, *cut_off, only=changed)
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
	return {"commit": commit.strip(), "branch": None if branch == "HEAD" else branch,
		"version": SetupVersion(Git(clone, "show", "HEAD:setup.py"))}


def Changed(clone):
	"""The tracked files that differ from the commit (or are staged so)."""
	return [part[3:] for part in Git(clone, "status", "--porcelain", "-z", "--untracked-files=no", "--no-renames").split("\0") if part]


def Tree(clone, commit):
	"""{path: (mode, blob)} of a commit's files."""
	out = {}
	for line in Git(clone, "ls-tree", "-r", "-z", commit).split("\0"):
		if line:
			what, path = line.split("\t", 1)
			mode, kind, blob = what.split()
			out[path] = (mode, blob)
	return out


def At(clone, path):
	return os.path.join(clone, *path.split("/"))


def Blobs(clone, paths):
	"""
	What git would call each file there (its line endings and filters taken into account): {path: a blob, "" for no file,
	None for what is no plain file}.
	"""
	out, plain = {}, []
	for path in paths:
		where = At(clone, path)
		out[path] = None if os.path.lexists(where) else ""
		if os.path.isfile(where) and not os.path.islink(where):
			plain.append(path)
	if plain:
		blobs = Git(clone, "hash-object", "--stdin-paths", given="".join(path + "\n" for path in plain)).split()
		out.update(zip(plain, blobs, strict=True))
	return out


def Others(clone, a, b, only=None):
	"""
	Of the files that commits a and b differ in (only: of these), and any other in only: those that are neither a's, nor
	b's, nor gone, nor the beginning of one of the two (git was stopped as it wrote it): somebody's own.
	"""
	old, new, out = Tree(clone, a), Tree(clone, b), []
	paths = only if only is not None else sorted(p for p in set(old) | set(new) if old.get(p) != new.get(p))
	blobs = Blobs(clone, paths)
	for path in paths:
		if old.get(path) == new.get(path):
			out.append(path) # changed, and not by the update
		elif blobs[path] is None or blobs[path] not in ("", old.get(path, ("", ""))[1], new.get(path, ("", ""))[1]) and \
				not any(Begins(clone, path, side[path][1]) for side in (old, new) if path in side):
			out.append(path)
	return out


def Mode(path, mode):
	# Whether a file is executable as git has it (Windows' files aren't one way or the other)
	return sys.platform == "win32" or bool(os.stat(path).st_mode & 0o100) == (mode == "100755")


def Begins(clone, path, blob):
	with open(At(clone, path), "rb") as f:
		there = f.read()
	git = subprocess.run([shutil.which("git"), "-C", clone, "cat-file", "--filters", "--path=" + path, blob], stdout=subprocess.PIPE,
		stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
	return git.returncode == 0 and git.stdout.startswith(there)


def Repair(clone, a, b):
	"""
	Puts the files back to the commit the clone is at, a or b, after a move from one to the other that was cut off or
	failed: only files that are the move's own (Others). Failed when somebody's own is among them: it is left.
	"""
	code, branch = Git(clone, "symbolic-ref", "-q", "HEAD", check=False)
	# Left by a git that was stopped: this program runs one at a time
	for name in ["index.lock", "HEAD.lock"] + ([branch.strip() + ".lock"] if code == 0 else []):
		path = os.path.join(clone, Git(clone, "rev-parse", "--git-path", name).strip())
		if os.path.exists(path):
			time.sleep(1)
			try:
				os.remove(path)
			except OSError:
				pass
	head = Git(clone, "rev-parse", "HEAD").strip()
	want, other = Tree(clone, head), Tree(clone, b if head == a else a)
	mine = Others(clone, a, b)
	if any(path in want for path in mine):
		raise Failed("these files were changed meanwhile, and are left as they are: {}".format(Listed([p for p in mine if p in want])))
	Git(clone, "reset", "-q") # the index only
	same = {path.casefold() for path in want} # where capitals make no difference, a name that only changed them is this file
	for path in other:
		if path not in want and path not in mine and path.casefold() not in same and os.path.isfile(At(clone, path)):
			os.remove(At(clone, path))
	differ = [path for path in want if want[path] != other.get(path)]
	blobs = Blobs(clone, differ)
	back = [path for path in differ if blobs[path] != want[path][1] or not Mode(At(clone, path), want[path][0])]
	for n in range(0, len(back), 50):
		Git(clone, "checkout", "-q", "HEAD", "--", *back[n:n + 50], timeout=300)


def InTheWay(clone, a, b):
	"""What stands where commit b has a file, and a has none: a file, a folder or a link that isn't campy's, ignored or not."""
	old, new, out = Tree(clone, a), Tree(clone, b), []
	going = {path.casefold() for path in old if path not in new} # a name that only changes its capitals is no one's
	for path in new:
		if path in old or path.casefold() in going:
			continue
		if os.path.lexists(At(clone, path)):
			out.append(path)
			continue
		parts = path.split("/")
		for n in range(1, len(parts)):
			parent = "/".join(parts[:n])
			there = At(clone, parent)
			if os.path.islink(there) or os.path.lexists(there) and not os.path.isdir(there):
				if parent not in old: # campy's own, gone in b: git takes it away
					out.append(parent)
				break
	return sorted(set(out))


def Move(clone, a, b, begins=lambda: None):
	"""
	campy's files, and the branch it is on, from commit a to b. git itself stops at a file it would have to overwrite.
	begins: called when nothing is in the way, before the first file is touched: Repair has something to do only after it.
	"""
	there = InTheWay(clone, a, b)
	if there:
		raise Failed("these files of yours are where that version puts its own, and are left as they are: {} (in {}). Move them "
			"somewhere else".format(Listed(there), clone))
	branch = Git(clone, "rev-parse", "--abbrev-ref", "HEAD").strip()
	begins()
	if Git(clone, "merge-base", "--is-ancestor", a, b, check=False)[0] == 0:
		Git(clone, "merge", "--ff-only", "--no-overwrite-ignore", "-q", b, timeout=300)
	else:
		Git(clone, "checkout", "-q", "--no-overwrite-ignore", *(["--detach", b] if branch == "HEAD" else ["-B", branch, b]), timeout=300)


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


def Target(clone, here, version):
	"""Fetches release version's tag, and checks that this copy can move to it by going forward only: {commit, version}."""
	tag = "v" + version
	try:
		Git(clone, "fetch", "--no-tags", "origin", "+refs/heads/master:refs/remotes/origin/master",
			"refs/tags/{0}:refs/tags/{0}".format(tag), timeout=300)
	except Failed as e:
		raise Refused("campy {} could not be downloaded from GitHub, and nothing was changed. {}".format(version, e)) from None
	commit = Git(clone, "rev-parse", "refs/tags/{}^{{commit}}".format(tag)).strip()
	def within(a, b):
		return Git(clone, "merge-base", "--is-ancestor", a, b, check=False)[0] == 0
	if not within(commit, "refs/remotes/origin/master"):
		raise Refused("The release {} isn't on campy's released branch, master: not installed.".format(tag))
	said = SetupVersion(Git(clone, "show", commit + ":setup.py"))
	if said != version:
		raise Refused("The release {} says it is version {}: not installed.".format(tag, said))
	if here["commit"] == commit or within(commit, here["commit"]):
		raise Refused("This copy already has everything in {}.".format(tag))
	if not within(here["commit"], commit):
		own = Git(clone, "rev-list", "--count", "{}..HEAD".format(commit)).strip()
		raise Refused("This copy{} has {} commit{} that {} doesn't have: it can't simply move forward. Update it with git, "
			"by hand.".format(" (branch {})".format(here["branch"]) if here["branch"] else "", own, "" if own == "1" else "s", tag))
	there = InTheWay(clone, here["commit"], commit)
	if there:
		raise Refused("These files of yours are where {} puts its own: {} (in {}). Move them somewhere else, then update.".format(
			tag, Listed(there), clone))
	return {"commit": commit, "version": version}


def Changes(text, since, to):
	"""
	The changed defaults of defaults.py (text) newer than version since, up to version to: [{key, program, since, was, now,
	effect}]. Read, never run. None when they can't be read.
	"""
	try:
		for node in ast.parse(text).body:
			if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "CHANGES":
				out = []
				for call in node.value.elts:
					key, at, was, now, effect = [ast.literal_eval(a) for a in call.args[:5]]
					program = [ast.literal_eval(k.value) for k in call.keywords if k.arg == "program"]
					if Order(since) < Order(at) <= Order(to):
						out.append({"key": key, "program": (program or ["campy-acquire"])[0], "since": at, "was": str(was),
							"now": str(now), "effect": effect})
				return out
	except (ValueError, SyntaxError, AttributeError, TypeError):
		pass
	return None


def Order(version):
	# 2.15.0rc1 before 2.15.0 (campy/defaults.py's VersionKey, which this file can't import)
	m = re.fullmatch(r"v?(\d+(?:\.\d+)*)(?:rc(\d+))?", str(version))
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
print("campy-ask:" + json.dumps({"prefix": sys.prefix, "site": sysconfig.get_paths()["purelib"], "scripts": sysconfig.get_paths()["scripts"],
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


def Pythons(clone, home=None):
	"""The pythons of this computer's environments, in the places where they usually are."""
	home = home or os.path.expanduser("~")
	folders = []
	try:
		with open(os.path.join(home, ".conda", "environments.txt"), encoding="utf-8") as f:
			folders += [line.strip() for line in f if line.strip()]
	except OSError:
		pass
	for prefix in [sys.prefix] + folders[:]:
		if os.path.basename(os.path.dirname(prefix)) == "envs":
			folders.append(os.path.dirname(os.path.dirname(prefix)))
			folders += Inside(os.path.dirname(prefix))
	for name in (".venv", "venv", "env"):
		folders.append(os.path.join(clone, name))
		folders.append(os.path.join(os.path.dirname(clone), name))
	for name in ("venvs", ".venvs", ".virtualenvs", "envs"):
		folders += Inside(os.path.join(home, name))
	out = []
	for folder in folders:
		for exe in (("python.exe",), ("Scripts", "python.exe")) if sys.platform == "win32" else (("bin", "python"),):
			path = os.path.join(folder, *exe)
			if os.path.isfile(path) and Mentions(folder):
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


def Names(prefix, clone):
	# Whether an environment that doesn't answer runs this copy, by what pip wrote there
	url = (Read(os.path.join(Mentions(prefix) or "", "direct_url.json")) or {}).get("url") or ""
	return url.startswith("file:") and Same(PathOf(url), clone)


def Label(asked, live=()):
	name = os.path.basename(asked["prefix"])
	if name in (".venv", "venv", "env"):
		name = os.path.join(os.path.basename(os.path.dirname(asked["prefix"])), name)
	return ("the live-tracking environment, {}" if any(SamePython(asked["exe"], p) for p in live) else "the environment {}").format(name)


def Environments(clone, live=(), others=()):
	"""
	Every environment whose campy is this folder, this program's own first: [asked, with label]; and what else was named
	(live, others: the registered and the configs' pythons) and isn't one: [text].
	"""
	found, notes, seen = [], [], []
	for python in [sys.executable] + list(live) + list(others) + Pythons(clone):
		if not python or any(SamePython(python, s) for s in seen):
			continue
		seen.append(python)
		asked = Ask(python)
		if asked is None:
			prefix = os.path.dirname(python)
			prefix = os.path.dirname(prefix) if os.path.basename(prefix).lower() in ("bin", "scripts") else prefix
			if python in live or python in others or Names(prefix, clone):
				notes.append("{} doesn't answer: not updated. Once this is done, type  \"{}\" -m pip install --no-deps -e \"{}\"".format(
					python, python, clone))
			continue
		if any(Same(asked["prefix"], f["prefix"]) for f in found):
			continue
		if Copied(asked, clone):
			notes.append("{} has a copy of its own, made by pip install without -e: not updated. Once this is done, type  \"{}\" -m pip "
				"install --no-deps \"{}\"".format(Label(asked, live), asked["exe"], clone))
			continue
		if not Uses(asked, clone):
			if python in live or python in others:
				notes.append("{} runs {}, not this one: not updated.".format(python, "another copy of campy" if asked["campy"]
					else "no installed campy"))
			continue
		asked["label"] = Label(asked, live)
		found.append(asked)
	return found, notes


def Modules(clone, commit):
	"""campy's modules at a commit, as import names: all but campy.campy, which opens the cameras' software as it is imported."""
	out = []
	for path in Git(clone, "ls-tree", "-r", "--name-only", commit, "campy").splitlines():
		if path.endswith(".py"):
			name = path[:-3].replace("/", ".")
			out.append(name[:-len(".__init__")] if name.endswith(".__init__") else name)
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


def Pip(pip, *args, log=None, timeout=1800, cwd=None):
	"""Runs pip; its output, or Failed with its last lines."""
	env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONPATH", "PYTHONHOME")}
	command = pip + [args[0], "--disable-pip-version-check", "--no-input"] + list(args[1:])
	if log:
		log("> " + " ".join(command))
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


def Command(asked, clone):
	# What to type for an environment that this can't change
	return "uv pip install --python \"{}\" --no-deps -e \"{}\"".format(asked["exe"], clone) if not asked["pip"] else \
		"\"{}\" -m pip install --no-deps -e \"{}\"".format(asked["exe"], clone)


# ------------------------------------------------------------------ the first half: nothing changes yet

def Prepare(clone, version, live=(), others=(), configs=(), opened=None, say=lambda text: None):
	"""
	All that can be done while campy still runs, for the update of clone to version: a job for Launch, in a folder of its
	own. Refused, with nothing changed, when it can't be done. opened: the config the panel was opened with, and opens with
	again. say(text): what is being done; it may raise Refused itself.
	"""
	clone = os.path.realpath(clone)
	say("Looking at this copy of campy")
	here = Copy(clone)
	say("Downloading campy {}".format(version))
	to = Target(clone, here, version)
	say("Looking for the environments that run it")
	envs, notes = Environments(clone, live, others)
	if not envs:
		raise Refused("No Python environment runs campy from {}: install it first (pip install -e . there).".format(clone))
	folder = NewFolder("{}-to-{}".format(here["version"], version))
	try:
		return Fill(clone, here, to, envs, notes, configs, opened, folder, say)
	except BaseException:
		shutil.rmtree(folder, ignore_errors=True)
		raise


def Fill(clone, here, to, envs, notes, configs, opened, folder, say):
	def log(text):
		with open(os.path.join(folder, "log.txt"), "a", encoding="utf-8") as f:
			f.write(text + "\n")
	log("{} campy {} ({}) to {} ({}), {}".format(Stamp(), here["version"], here["commit"], to["version"], to["commit"], clone))
	for asked in list(envs):
		asked["run"] = FindPip(asked, envs)
		if asked["run"] is None or not Writable(asked["site"]):
			notes.append("{} can't be updated from here ({}): once this is done, type  {}".format(asked["label"],
				"no pip" if asked["run"] is None else "you can't write to it", Command(asked, clone)))
			envs.remove(asked)
	if not envs:
		raise Refused("campy can't be installed again from here. " + " ".join(notes))
	tools, tree = os.path.join(folder, "tools"), os.path.join(folder, "tree")
	say("Downloading what installing it needs")
	try:
		# pip makes an editable install with these, and would fetch them each time: here once, so neither the update nor
		# the way back needs the internet
		Pip(envs[0]["run"], "download", "--no-deps", "-d", tools, "setuptools", "wheel", log=log)
	except Failed as e:
		raise Refused("What installing campy needs could not be downloaded, and nothing was changed. {}".format(e)) from None
	Extract(clone, to["commit"], tree)
	after = Setup(Git(clone, "show", to["commit"] + ":setup.py"))["requires"]
	modules, new = Modules(clone, here["commit"]), Modules(clone, to["commit"])
	job = {"kind": "update", "clone": clone, "from": here, "to": to, "tools": tools, "folder": folder, "notes": notes, "envs": []}
	for n, asked in enumerate(envs):
		say("Trying campy {} in {}".format(to["version"], asked["label"]))
		offline = ["--no-deps", "--no-index", "--find-links", tools]
		try:
			Pip(asked["run"], "install", "--dry-run", *offline, "-e", tree, log=log) # its Python version, and that it builds at all
		except Failed as e:
			raise Unfit("campy {} can't be installed in {} (Python {}), and nothing was changed. {}".format(to["version"],
				asked["label"], asked["python"], e)) from None
		env = {"python": asked["exe"], "label": asked["label"], "pip": asked["run"], "scripts": asked["scripts"], "site": asked["site"],
			"to": dict(NOTHING), "from": dict(NOTHING)}
		probe = Probe(asked["exe"], modules)
		log("{}: works: {} of {}. Not: {}".format(asked["label"], sum(v is None for v in probe.values()), len(probe),
			{k: v for k, v in probe.items() if v is not None}))
		env["works"] = [name for name, why in probe.items() if why is None]
		lost = Lost(env["works"], Probe(asked["exe"], new, tree))
		# What it was installed with, by its own record: the clone's setup.py may be newer (a git pull without pip install)
		before = [line for line in asked["campy"]["requires"] if "extra ==" not in line]
		changed = [line for line in after if Plainly(line) not in {Plainly(b) for b in before}]
		all_of_it = all(Name(line) in asked["have"] for line in before)
		lines = [line for line in changed if lost or all_of_it or Name(line) in asked["have"]]
		if lines:
			Packages(asked, lines, env, os.path.join(folder, "packages-{}".format(n + 1)), log)
		if lost and not env["to"]["packages"]: # with new packages, what it lost may be theirs: told once they are installed
			raise Unfit("campy {} doesn't work in {}, so nothing was changed. This works now and wouldn't: {}".format(to["version"],
				asked["label"], Listed(lost, 3)))
		job["envs"].append(env)
	say("Checking your configs")
	if len(configs) > MOST_CONFIGS:
		notes.append("Only the first {} of your {} configs were tried with campy {}: check the others with campy-config check.".format(
			MOST_CONFIGS, len(configs), to["version"]))
	job["configs"] = [path for path, why in Takes(envs[0]["exe"], configs[:MOST_CONFIGS]).items() if why is None]
	Leaving(clone, here, to, job["configs"] + ([opened] if opened else []), opened, notes)
	if not job["envs"][0]["to"]["packages"]:
		refused = {path: why for path, why in Takes(envs[0]["exe"], job["configs"], tree).items() if why}
		if refused:
			raise Unfit("campy {} doesn't take a config that works now, so nothing was changed. {}: {}".format(to["version"],
				*next(iter(refused.items()))))
	shutil.rmtree(tree, ignore_errors=True)
	job["defaults"] = Changes(Git(clone, "show", to["commit"] + ":campy/defaults.py"), here["version"], to["version"])
	Write(os.path.join(folder, "job.json"), job)
	return job


def History():
	history = Read(os.path.join(Folder(), "history.json"), [])
	return [entry for entry in history if isinstance(entry, dict)] if isinstance(history, list) else []


def Last():
	"""history.json's newest entry, or None."""
	return (History() or [None])[-1]


def Standing():
	"""
	The update that can be taken back: (its job, whether campy may be half changed by it, whether git had begun to move
	files); None when there is none. One that didn't finish; else the newest that did, unless it was taken back. What
	changed nothing (a refusal, one that was put back) is passed over.
	"""
	half = Unfinished()
	if half is not None:
		return half[0], True, half[1]
	for entry in reversed(History()):
		if entry.get("ok"):
			job = Read(os.path.join(entry.get("base") or "", "job.json")) if entry.get("kind") == "update" else None
			return None if job is None else (job, False, False)
	return None


def CanGoBack():
	"""The version that an update can be taken back to now; None when there is none to take back."""
	standing = Standing()
	return standing and standing[0]["from"]["version"]


def Back():
	"""The job that takes the last update back, or finishes one that was cut off: Launch's, without the internet."""
	standing = Standing()
	if standing is None:
		raise Refused("There is no update to take back on this computer.")
	job, half, moving = standing
	old, new = job["from"], job["to"]
	here = Copy(job["clone"], cut_off=(old["commit"], new["commit"]) if moving else ())
	if here["commit"] not in (old["commit"], new["commit"]):
		raise Refused("campy's folder {} has moved on since that update: go back by hand, with git.".format(job["clone"]))
	there = InTheWay(job["clone"], here["commit"], old["commit"])
	if there:
		raise Refused("These files of yours are where campy {} has its own: {} (in {}). Move them somewhere else, then go back.".format(
			old["version"], Listed(there), job["clone"]))
	job = dict(job, kind="back", base=job["folder"], half=half, defaults=None, notes=[], **{"from": new, "to": old},
		envs=[dict(env, **{"from": env["to"], "to": env["from"]}) for env in job["envs"]])
	job["folder"] = NewFolder("{}-back-to-{}".format(new["version"], old["version"]))
	Write(os.path.join(job["folder"], "job.json"), job)
	return job


def NewFolder(name):
	# A folder for this update; the oldest ones go (their packages are the way back of updates long past)
	Home()
	old = sorted(n for n in os.listdir(Folder()) if re.match(r"\d{8}-\d{6}-", n))
	standing = Standing() # its folder holds the way back
	for n in old[:-KEEP]:
		if standing is None or n != os.path.basename(standing[0]["folder"]):
			shutil.rmtree(os.path.join(Folder(), n), ignore_errors=True)
	folder = os.path.join(Folder(), "{}-{}".format(datetime.now().strftime("%Y%m%d-%H%M%S"), name))
	for n in range(100): # two in one second: a way back asked for twice
		try:
			os.makedirs(folder + ("-{}".format(n + 1) if n else ""))
			return folder + ("-{}".format(n + 1) if n else "")
		except FileExistsError:
			pass
	raise Failed("{} is there already".format(folder))


def Leaving(clone, here, to, configs, opened, notes):
	"""Configs of campy's own (configs/...) that the new version no longer has: said; and Refused when the panel opens with one."""
	old, new = Tree(clone, here["commit"]), Tree(clone, to["commit"])
	for path in dict.fromkeys(os.path.realpath(path) for path in configs):
		name = os.path.relpath(path, clone).replace(os.sep, "/") if path.startswith(clone + os.sep) else None
		if name in old and name not in new:
			if opened and Same(path, opened):
				raise Refused("This panel was opened with {}, one of campy's own examples, and campy {} no longer has it: the panel "
					"couldn't open again. Copy it to a name of your own, open the panel with your copy (and make the desktop icon again for "
					"it), then update.".format(name, to["version"]))
			notes.append("{} is one of campy's own examples, and campy {} no longer has it: copy it to a name of your own first if you use "
				"it.".format(name, to["version"]))


def Extract(clone, commit, folder):
	# The release's files as they will be, in a folder of their own
	path = folder + ".tar"
	Git(clone, "archive", "--format=tar", "-o", path, commit)
	with tarfile.open(path) as tar:
		tar.extractall(folder, filter="data")
	os.remove(path)


NOTHING = {"packages": {}, "wheels": None, "files": None} # a side of an update that changes no other package


# The files of installed packages, from their own lists, and the folder each is in
FILES = r"""
import json, sys
from importlib import metadata
print("campy-files:" + json.dumps({name: [str(metadata.distribution(name).locate_file("")),
	[str(f.locate()) for f in metadata.files(name) or []]] for name in sys.argv[1:]}))
"""


def Packages(asked, lines, env, folder, log):
	"""
	The other packages an environment needs for the changed lines of setup.py's list, downloaded; and a copy of each file
	that they replace: the way back, whatever way it was installed, and without the internet.
	"""
	os.makedirs(folder)
	report, new, old = os.path.join(folder, "report.json"), os.path.join(folder, "new"), os.path.join(folder, "old")
	try:
		Pip(asked["run"], "install", "--dry-run", "--report", report, *lines, log=log)
		specs, to, back = [], {}, {}
		for item in Read(report)["install"]:
			name, version = item["metadata"]["name"], item["metadata"]["version"]
			vcs = item["download_info"].get("vcs_info")
			specs.append("{} @ {}+{}@{}".format(name, vcs["vcs"], item["download_info"]["url"], vcs["commit_id"]) if vcs else
				"{}=={}".format(name, version))
			to[Name(name)], back[Name(name)] = version, asked["have"].get(Name(name))
		if specs:
			Pip(asked["run"], "wheel", "--no-deps", "-w", new, *specs, log=log)
			Keep(asked, [name for name, version in back.items() if version], new, old)
			env["to"] = {"packages": to, "wheels": new, "files": None}
			env["from"] = {"packages": back, "wheels": None, "files": old}
	except (Failed, OSError, zipfile.BadZipFile) as e:
		raise Refused("This release needs other packages in {} ({}), and they can't be prepared: nothing was changed. {}".format(
			asked["label"], ", ".join(lines), e)) from None


def Keep(asked, names, wheels, folder):
	"""
	A copy of these packages' files, and where each belongs. Two more things that uninstalling the new ones can't give back,
	or needn't: a file of any other package that a new one overwrites (opencv-python's cv2/ and the headless one's are the
	same files) is kept too; and a package that the environment only sees, in a folder outside it (--system-site-packages),
	isn't: the new one goes in front of it, and once that is gone it is seen again.
	"""
	os.makedirs(folder)
	paths = {}
	if names:
		code, out, err = Python(asked["exe"], FILES, *names, timeout=120)
		found = [strictjson.loads(line[12:]) for line in out.splitlines() if line.startswith("campy-files:")]
		for name in names:
			where, files = (found[0].get(name) if found else None) or ["", []]
			if where and not Within(where, asked["prefix"]):
				continue
			files = [path for path in files if os.path.isfile(path)]
			if not files:
				raise Failed("{} there doesn't say which files are its own, so it couldn't be put back".format(name))
			paths.update(dict.fromkeys(os.path.abspath(path) for path in files))
	for wheel in Inside(wheels):
		if wheel.endswith(".whl"):
			with zipfile.ZipFile(wheel) as z:
				for name in z.namelist():
					name = re.sub(r"^[^/]+\.data/(purelib|platlib)/", "", name)
					path = os.path.join(asked["scripts"], name.split("/", 2)[2]) if re.match(r"[^/]+\.data/scripts/.", name) else \
						os.path.join(asked["site"], *name.split("/"))
					if os.path.isfile(path):
						paths[os.path.abspath(path)] = None
	kept = []
	for n, path in enumerate(paths):
		kept.append([path, str(n)])
		shutil.copy2(path, os.path.join(folder, str(n)))
	Write(os.path.join(folder, "files.json"), kept)


def Within(path, folder):
	path, folder = os.path.realpath(path), os.path.realpath(folder)
	return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def PutBack(folder):
	for path, name in Read(os.path.join(folder, "files.json")):
		os.makedirs(os.path.dirname(path), exist_ok=True)
		shutil.copy2(os.path.join(folder, name), path)


def Leftovers(site):
	"""What a pip that was stopped had put aside of campy (~ampy-2.14.0.dist-info): Python may take it for campy."""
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


def BackCommand():
	"""What to type to take an update back when campy itself may not start: a sound copy of this file does it."""
	return 'python "{}" --back'.format(BackFile())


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
	for name in ("updater.py", "strictjson.py", "children.py"):
		for folder in (run, back):
			if not Same(here, folder): # back/ is where this may be running from
				shutil.copyfile(os.path.join(here, name), os.path.join(folder, name))
	path = os.path.join(run, "job.json")
	Write(path, dict(job, panel=panel, rig=rig))
	Announce(job["clone"], job["to"]["version"])
	return [sys.executable, os.path.join(run, "updater.py"), path]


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


class Work:
	"""The update of a job, or its way back: to job["to"], and to job["from"] again when that fails."""

	def __init__(self, job):
		self.job, self.clone = job, job["clone"]
		self.logged = os.path.join(job["folder"], "log.txt")
		self.steps = [["move", "campy's folder to {}".format(job["to"]["version"])]] + \
			[["install {}".format(n), "Install campy in {}".format(env["label"])] for n, env in enumerate(job["envs"])] + \
			[["check", "Check that campy {} works".format(job["to"]["version"])]] + \
			([["open", "Open the panel again"]] if job.get("panel") else [])
		self.state = {name: "" for name, _ in self.steps}
		self.back = None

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
				self.Say(dict(self.steps)[name] + " ...")
		try:
			Write(os.path.join(self.job["folder"], "status.json"), {"from": self.job["from"]["version"], "to": self.job["to"]["version"],
				"kind": self.job["kind"], "back": self.back, "log": self.logged,
				"steps": [{"text": text, "state": self.state[key]} for key, text in self.steps]})
		except OSError:
			pass

	def Run(self):
		"""The result: {ok, why, at (the version campy is at now), sure (whether campy is whole, and that was checked)}."""
		job, touched, whole = self.job, False, not self.job.get("half")
		self.Show()
		try:
			at = Git(self.clone, "rev-parse", "HEAD").strip()
			if at not in (job["from"]["commit"], job["to"]["commit"]):
				raise Failed("campy's folder was moved to another version meanwhile")
			changed = Changed(self.clone)
			if self.Moving(): # what an update that was cut off left isn't
				changed = Others(self.clone, job["from"]["commit"], job["to"]["commit"], only=changed)
			if changed:
				raise Failed("these files were changed meanwhile: {}".format(Listed(changed)))
			Begin(job, moving=self.Moving())
			touched = True
			self.Go("to")
			Finished()
			return {"ok": True, "why": None, "at": job["to"]["version"], "sure": True}
		except Exception as e: # whatever it was: back
			why = str(e) or type(e).__name__
			self.Say("That didn't work: {}".format(why))
		if not touched:
			return {"ok": False, "why": why + ("" if whole else ". campy is still half changed"), "at": job["from"]["version"] if whole else None,
				"sure": whole}
		self.back = why
		self.Say("Going back to campy {} ...".format(job["from"]["version"]))
		self.Show()
		try:
			self.Go("from", quiet=True)
			Finished()
			self.Say("campy {} is back, and works as before.".format(job["from"]["version"]))
			return {"ok": False, "why": why, "at": job["from"]["version"], "sure": True}
		except Exception as e:
			self.Say("Going back didn't work either: {}".format(e))
			return {"ok": False, "why": "{} Going back to {} didn't work either: {}".format(why, job["from"]["version"], e),
				"at": None, "sure": False}

	def Moving(self):
		# Whether git has begun to move campy's files, now or before an update was cut off
		return bool((Read(UnfinishedFile()) or {}).get("moving"))

	def Go(self, side, quiet=False):
		# campy's folder and every environment to one side of the job, then the check
		def show(name, state):
			if not quiet:
				self.Show(name, state)
		want, a, b = self.job[side], self.job["from"]["commit"], self.job["to"]["commit"]
		show("move", "now")
		if self.Moving():
			Repair(self.clone, a, b)
		at = Git(self.clone, "rev-parse", "HEAD").strip()
		if at != want["commit"]:
			Move(self.clone, at, want["commit"], begins=lambda: Begin(self.job, moving=True))
		tree, other = Tree(self.clone, a), Tree(self.clone, b)
		wrong = [path for path in Changed(self.clone) if tree.get(path) != other.get(path)]
		if Git(self.clone, "rev-parse", "HEAD").strip() != want["commit"] or wrong:
			raise Failed("campy's folder isn't at {}{}".format(want["version"], ": " + Listed(wrong) if wrong else ""))
		show("move", "done")
		offline = ["--no-deps", "--no-index", "--find-links", self.job["tools"]]
		gone = [env for env in self.job["envs"] if not os.path.isfile(env["python"])]
		for env in gone:
			self.Say("{} isn't there any more ({}): left out.".format(env["label"], env["python"]))
		for n, env in enumerate(self.job["envs"]):
			if env in gone:
				show("install {}".format(n), "gone")
				continue
			show("install {}".format(n), "now")
			if sys.platform == "win32":
				Aside(env["scripts"])
			packages = env[side]["packages"]
			if env[side]["wheels"]: # by name, not by file: they are then as if they came from the index
				Pip(env["pip"], "install", "--no-deps", "--no-index", "--force-reinstall", "--find-links", env[side]["wheels"],
					*["{}=={}".format(name, version) for name, version in packages.items()], log=self.Log)
			elif packages:
				Pip(env["pip"], "uninstall", "-y", *packages, log=self.Log)
				PutBack(env[side]["files"])
			Leftovers(env["site"])
			# From the folder itself, by ".": its own name may be one that pip reads as something else (campy[rig2])
			Pip(env["pip"], "install", *offline, "-e", ".", log=self.Log, cwd=self.clone)
			show("install {}".format(n), "done")
		show("check", "now")
		modules = Modules(self.clone, want["commit"])
		envs = [env for env in self.job["envs"] if env not in gone]
		for env in envs:
			asked = Ask(env["python"])
			if asked is None or not Uses(asked, self.clone) or asked["campy"]["version"] != want["version"]:
				raise Failed("{} says it has campy {}, not {}".format(env["label"], ((asked or {}).get("campy") or {}).get("version"),
					want["version"]))
			other = {name: asked["have"].get(name) for name, version in env[side]["packages"].items() if asked["have"].get(name) != version}
			if other:
				raise Failed("{} has {}, not {}".format(env["label"], other, {name: env[side]["packages"][name] for name in other}))
			works = Probe(env["python"], modules)
			lost = Lost(env["works"], works)
			self.Log("{}: works: {} of {}. Not: {}".format(env["label"], sum(v is None for v in works.values()), len(works),
				{k: v for k, v in works.items() if v is not None}))
			if lost:
				raise Failed("In {}, this worked before and doesn't with campy {}: {}".format(env["label"], want["version"], Listed(lost, 3)))
		refused = {path: why for path, why in (Takes(envs[0]["python"], self.job["configs"]) if envs else {}).items() if why and
			os.path.exists(path)}
		if refused:
			path, why = next(iter(refused.items()))
			raise Failed("campy {} doesn't take a config that worked before, {}: {}".format(want["version"], path, why))
		show("check", "done")


class Page:
	"""
	The panel's address while the panel is closed for the update: its open tab goes on asking there, with the same key, and
	shows the steps. It takes no orders. This computer only, as the panel (campy/panel.py's Refused).
	"""

	def __init__(self, port, key, path):
		self.server = None

		class Handler(http.server.BaseHTTPRequestHandler):
			def log_message(self, *args):
				pass

			def Send(self, code, body, kind="application/json"):
				data = body.encode("utf-8")
				self.send_response(code)
				self.send_header("Content-Type", kind + "; charset=utf-8")
				self.send_header("Content-Length", str(len(data)))
				self.send_header("Cache-Control", "no-store")
				self.end_headers()
				self.wfile.write(data)

			def do_GET(self):
				url = urlparse(self.path)
				given = parse_qs(url.query).get("t", [""])[0]
				host = (self.headers.get("Host") or "127.0.0.1").strip().lower()
				host = host[:host.find("]") + 1] if host.startswith("[") else host.split(":")[0]
				if host not in ("127.0.0.1", "localhost", "[::1]") or self.headers.get("Origin") or not given.isascii() or \
						not secrets.compare_digest(given, key):
					return self.Send(403, '{"error": "wrong key"}')
				if url.path == "/status.json":
					return self.Send(200, strictjson.dumps({"updating": Read(path) or {"steps": []}}))
				if url.path == "/":
					return self.Send(200, PAGE, "text/html")
				return self.Send(404, '{"error": "campy is being updated"}')

			def do_POST(self):
				self.rfile.read(max(0, int(self.headers.get("Content-Length") or 0)))
				self.Send(409, '{"error": "campy is being updated: wait until the panel is open again"}')

		class Server(http.server.ThreadingHTTPServer):
			daemon_threads = True
			if sys.platform == "win32": # as campy/panel.py's PanelServer
				allow_reuse_address = False

				def server_bind(self):
					self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
					super().server_bind()
		for attempt in range(50): # the panel is only just letting go of it
			try:
				self.server = Server(("127.0.0.1", port), Handler)
				break
			except OSError:
				time.sleep(0.2)
		if self.server is not None:
			threading.Thread(target=self.server.serve_forever, daemon=True).start()

	def Close(self):
		if self.server is not None:
			self.server.shutdown()
			self.server.server_close()


# A tab opened, or loaded again, during the update
PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>campy: updating</title>
<meta name="viewport" content="width=device-width"><meta name="color-scheme" content="light dark">
<style>body{font:17px/1.5 system-ui,sans-serif;max-width:40rem;margin:2rem auto;padding:0 1rem}</style></head><body>
<h1 style="font-size:1.4rem">campy is being updated</h1><ul id="s"></ul><p>The panel opens here by itself afterwards.</p><script>
setInterval(async () => { try { const r = await fetch("/status.json" + location.search), j = await r.json();
  if(!j.updating){ location.reload(); return; }
  const s = document.getElementById("s"); s.textContent = "";
  for(const x of j.updating.steps){ const li = document.createElement("li"); li.textContent = x.text + (x.state ? ": " + x.state : ""); s.appendChild(li); }
} catch(e) {} }, 1000);</script></body></html>"""


def Record(job, result):
	"""The update's end, for the page and for the way back: history.json's newest entry."""
	entry = {"kind": job["kind"], "from": job["from"], "to": job["to"], "ended": Stamp(), "base": job.get("base") or job["folder"],
		"log": os.path.join(job["folder"], "log.txt"), "notes": job.get("notes") or [], "seen": False}
	entry.update(result)
	path = os.path.join(Folder(), "history.json")
	Write(path, (History() + [entry])[-50:])
	return entry


CUT_OFF = {"ok": None, "why": "It was cut off: the computer went off, or its window was closed.", "at": None, "sure": False}


def UnderRig(job, path):
	# The work as a job of the rig's own lock (rig.py run --no-wait): never beside somebody else's
	whole = not job.get("half")
	for attempt in range(24): # what the closed panel left is still ending
		code = subprocess.call(job["rig"] + ["--", sys.executable, os.path.abspath(__file__), path, "--inside"])
		result = Read(os.path.join(job["folder"], "result.json"))
		if result is not None:
			return result
		if os.path.exists(os.path.join(job["folder"], "begun")):
			if Unfinished() is None: # whole, and checked: only its result couldn't be written
				ok = Git(job["clone"], "rev-parse", "HEAD").strip() == job["to"]["commit"]
				return {"ok": ok, "why": None if ok else "A step failed: see the log.", "at": job["to" if ok else "from"]["version"], "sure": True}
			return dict(CUT_OFF, why="The rig's lock ended the update before it was done (exit code {}).".format(code))
		if code != 75: # EX_TEMPFAIL: busy
			break
		time.sleep(5)
	return {"ok": False, "why": "The rig's lock didn't let the update run ({}), so nothing was changed{}.".format("someone else uses "
		"the rig" if code == 75 else "exit code {}".format(code), "" if whole else ": campy is still half changed"),
		"at": job["from"]["version"] if whole else None, "sure": whole}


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


def WaitFor(command):
	"""Runs the second half, and waits for it."""
	before = Deaf()
	try:
		return subprocess.call(command)
	finally:
		for key, did in before.items():
			signal.signal(key, did)


def Gone(pid, timeout=60):
	"""Waits until a process has ended."""
	t0 = time.monotonic()
	while children.Alive(pid) and time.monotonic() - t0 < timeout:
		time.sleep(0.1)


def Aside(scripts):
	"""
	Windows: a program that runs can't be replaced or deleted, but its file can be renamed: campy-update.exe itself, which
	waits for this, and any other of campy's that still runs. pip then writes a new one. The ones left by an earlier update go.
	"""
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
				os.replace(path, "{}.old-{}".format(path, secrets.token_hex(4)))


def ByItself(yes):
	"""python back/updater.py --back: the way back from a sound copy of this file, whatever state campy itself is in."""
	try:
		if Updating() or Running():
			raise Refused(Updating() or "These programs of campy's are running: {}. Stop them first.".format(Listed(Running())))
		job = Back()
	except (Refused, Failed) as e:
		print(e, file=sys.stderr)
		return 1
	print("campy goes back to {}, in {}.".format(job["to"]["version"], Listed([env["label"] for env in job["envs"]])))
	if not yes and input("Go on? [y/N] ").strip().lower() not in ("y", "yes"):
		print("Nothing was changed.")
		return 1
	return WaitFor(Launch(job))


def Main(argv):
	if "--back" in argv:
		return ByItself("--yes" in argv)
	path = argv[0]
	Deaf()
	job = Read(path)
	work = Work(job)
	if "--inside" in argv:
		Write(os.path.join(job["folder"], "begun"), {}) # from here on, no result means that it was cut off
		Write(os.path.join(job["folder"], "result.json"), work.Run())
		return 0
	Print("campy {} is being {} {}. Don't close this window: it takes a few minutes.".format(job["from"]["version"],
		"updated to" if job["kind"] == "update" else "taken back to", job["to"]["version"]))
	beat, page = Beat(job["clone"], job["to"]["version"]), None
	try:
		if "--after" in argv:
			Gone(int(argv[argv.index("--after") + 1]))
		work.Show()
		if job["panel"]:
			page = Page(job["panel"]["port"], job["panel"]["key"], os.path.join(job["folder"], "status.json"))
		try:
			beat.Start()
		except OSError as e:
			whole = not job.get("half")
			result = {"ok": False, "why": "Nothing was changed: {}.".format(e), "at": job["from"]["version"] if whole else None, "sure": whole}
		else:
			result = UnderRig(job, path) if job["rig"] else work.Run() # which never raises
		try:
			Record(job, result)
		except OSError as e:
			Print("This update couldn't be written down ({}): campy can't take it back by itself.".format(e))
		Print("Done: campy {}.".format(result["at"]) if result["ok"] else "campy was not {}. {}".format("updated" if job["kind"] ==
			"update" else "taken back", result["why"]))
		Print("Its log: {}".format(work.logged))
		if job["panel"]:
			work = Work(job)
			work.back = None if result["ok"] else result["why"]
			work.state = {name: "now" if name == "open" else "done" if result["ok"] else "" for name, _ in work.steps}
			work.Show()
			time.sleep(1.5) # the tab asks once a second: it has seen the end
	finally:
		beat.Stop()
		if page is not None:
			page.Close()
	for key in KEYS: # the panel's own again
		signal.signal(key, signal.SIG_DFL)
	if not job["panel"]:
		return 0 if result["ok"] else 1
	command, cwd = job["panel"]["command"], job["panel"]["cwd"]
	if sys.platform == "win32":
		return subprocess.call(command, cwd=cwd)
	os.chdir(cwd)
	os.execv(command[0], command)


if __name__ == "__main__":
	sys.exit(Main(sys.argv[1:]))
