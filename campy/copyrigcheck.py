"""
A check of campy's copy step on a rig, in one command, against small fake
sessions it makes itself:

  campy-session copycheck --to <the server's folder> [--here <folder on the data disk>]
  python -m campy.copyrigcheck --to ... (the same)

It runs the real copy code as a rig runs it: a copy by hand is campy-session
post <folder> --only copy --to <folder> [--delete-after-verify], in a process
of its own, and the panel's copy is copyqueue.CopyQueue, in this process, as
the panel runs it. Each scenario makes a fresh fake session of a few MB in
--here (four camera folders with a video and a metadata.csv with its totals,
SpikeGLX's and the Pico's folders, launcher.json and logs/post.json as a
recording that stopped cleanly has them), runs its copies, and says PASS,
FAIL (what was expected, what happened) or SKIPPED (why):

1. a copy to the server, delete on: copied, checked byte for byte, deleted
   here; the copy's logs/post.json and post.log say done (SKIPPED when --to
   is on this computer's own disk or share: then a delete is rightly refused)
2. a copy into a folder on the session's own disk (as a share not mounted
   leaves its empty folder): copied and checked, kept here, and why
3. a copy to this computer's own share (\\\\localhost\\D$ to --here on Windows,
   or --own-share): kept here, and why (SKIPPED when no such share is reached)
4. a copy by hand started while the panel's copy of the same session runs:
   it waits, says so, then says the session was copied and deleted by the
   other; exactly one of them deletes it (SKIPPED as 1 is)
5. a copy waiting behind one that holds the lock and is suspended mid-copy
   (psutil): with the stall time shortened for this check's own copies
   (CAMPY_TEST_COPY_WAIT_STALL_S, post.COPY_WAIT_STALL_S), it says the other
   seems stalled, naming its process; once resumed, both end
6. the share unreachable as a copy starts (a share that isn't there on
   --to's server, or a path under a file): it fails with the reason, the
   session is kept as it was, nothing is written there
7. two paths to one session (a subst drive letter, Windows): one lock, the
   copy by the second path waits (SKIPPED elsewhere, or when subst fails)

It never touches a real recording. Everything it makes is named
campy-copycheck-<time>-<random>-... and holds its marker file
(campy-copycheck.json, with this run's token); it removes only what it made
(Remove: the name, and the marker's token or the copy's post.json id of a
fake session of this run), and says what it couldn't remove. It makes a folder
of its own in --to, <--to>/<run> (campy-copycheck-<time>-<random>, with its
marker), and every copy goes in there, so --to is any folder that is there
(the one the panel's box has) and a recording's copy in it is never touched;
that folder is removed at the end. Each scenario has a time limit (--timeout) and
cleans up after itself, whatever happened.

The report goes to the screen and into --here: <run>-report.json and
<run>-report.txt, which writes this computer's paths as <here>, <to> and ~,
so it can be pasted into the run book.
"""

import argparse, hashlib, os, platform, shutil, subprocess, sys, threading, time, traceback, uuid
from datetime import datetime

from campy import copycheck, post, strictjson

PREFIX = "campy-copycheck-"
MARKER = "campy-copycheck.json"
SCENARIO_S = 180.0 # each scenario's time limit, by default: at least this, more for a large session (TimeLimit)
SLOWEST_MBPS = 8.0 # TimeLimit's: a large session written here, copied and read back, each at no less than this
PIECE = 8 * 1024 * 1024 # a fake file written (and hashed) this much at a time: never all of it in memory
SAMPLED_MB = 1000.0 # sessions of this size and up: this check compares their large files' copies by pieces (Sample)
STALL_ENV = "CAMPY_TEST_COPY_WAIT_STALL_S" # post.COPY_WAIT_STALL_S, for this check's own copies only
STALL_S = 2.0 # the stall time scenario 5's waiting copy is given
MB = 4.0 # each fake session's size
WAITING = "Another copy of this recording is running"
STALLED = "seems stalled"

SCENARIOS = (
	(1, "server", "Copy to the server, delete on",
		"copied into --to and checked byte for byte, then deleted here; the copy's logs/post.json says done and "
		"deleted, its logs/post.log says copy: done"),
	(2, "samedisk", "Copy into a folder on the session's own disk (a share not mounted), delete on",
		"copied and checked byte for byte, but kept here, because its copy is on the session's own disk"),
	(3, "ownshare", "Copy to this PC's own share, delete on",
		"copied and checked byte for byte, but kept here, because its copy is on this PC's own disk, through its own "
		"share"),
	(4, "panelhand", "A copy by hand while the panel's copy of the same session runs, delete on",
		"the copy by hand says once that it waits for the panel's copy, then that the session was already copied and "
		"deleted by another copy; the panel's copy deletes it; exactly one deletes it"),
	(5, "stalled", "A copy waiting behind a stalled copy",
		"the waiting copy says the other seems stalled, naming its process, and goes on waiting; once that one is "
		"resumed it finishes, and the waiting one finds the copy done already"),
	(6, "unreachable", "The share unreachable as a copy starts, delete on",
		"the copy fails with the reason; the session is kept, every file as it was; nothing is written at the "
		"unreachable place or into --to"),
	(7, "subst", "Two paths to one session (a subst drive letter)",
		"both paths give one lock: the copy through the drive letter waits for the one through --here's own path, "
		"says so, then finds the copy done"),
)


class Skipped(Exception):
	pass


class Failed(Exception):
	pass


class TimedOut(Exception):
	pass


# ------------------------------------------------------------------ what it makes, and removes

def Marker(path):
	"""The marker this check put in path (a dict), or None."""
	try:
		with open(os.path.join(path, MARKER), encoding="utf-8") as f:
			got = strictjson.load(f)
		return got if isinstance(got, dict) else None
	except (OSError, ValueError):
		return None


def Remove(path, token, ids=()):
	"""
	path removed, only when this check made it: its name starts with PREFIX, it is a folder (not a link to one), and
	it holds this run's marker (token); or, for a fake session's copy (ids given: the run's fake sessions' ids), its
	logs/post.json has one of those ids (a copy cut short before the marker reached it). (removed or gone already,
	why not).
	"""
	name = os.path.basename(os.path.normpath(str(path)))
	if not name.startswith(PREFIX):
		return False, "not removed: {} isn't a name this check gives".format(path)
	if os.path.islink(path):
		return False, "not removed: {} is a link".format(path)
	if not os.path.lexists(path):
		return True, ""
	if not os.path.isdir(path):
		return False, "not removed: {} isn't a folder".format(path)
	marker = Marker(path)
	ours = marker is not None and marker.get("token") == token
	if not ours and ids:
		ours = post.Load(path).get("id") in set(ids)
	if not ours:
		return False, "not removed: {} doesn't hold this check's marker ({})".format(path, MARKER)
	try:
		if sys.version_info >= (3, 12):
			shutil.rmtree(path, onexc=lambda func, p, e: copycheck._Writable(func, p, (None, e)))
		else:
			shutil.rmtree(path, onerror=copycheck._Writable)
	except OSError as e:
		return False, "couldn't remove {}: {}".format(path, e)
	return True, ""


def Hashes(folder, skip=()):
	"""{file: SHA-256} of every file in folder, post's own logs aside (they say what happened), and those in skip."""
	found = {}
	for rel in copycheck.Files(folder, post.POST_OWN):
		if rel in skip:
			continue
		h = hashlib.sha256()
		with open(os.path.join(folder, *rel.split("/")), "rb") as f:
			for piece in iter(lambda: f.read(1 << 20), b""):
				h.update(piece)
		found[rel] = h.hexdigest()
	return found


def Fill(path, size, sampled=False):
	"""
	A file of size random bytes (nothing a disk or a share could compress or find twice), written PIECE at a time, so
	a session of any size is made in little memory: (its SHA-256, its pieces or None). Its pieces (sampled): the
	SHA-256 of the pieces Sample reads, by where they start.
	"""
	whole, pieces = hashlib.sha256(), {}
	at = set(Pieces(size)) if sampled else set()
	with open(path, "wb") as f:
		done = 0
		while done < size:
			piece = os.urandom(min(PIECE, size - done))
			f.write(piece)
			whole.update(piece)
			if done in at:
				pieces[done] = hashlib.sha256(piece).hexdigest()
			done += len(piece)
	return whole.hexdigest(), ({"bytes": size, "pieces": pieces} if sampled else None)


def Pieces(size, count=16):
	"""Where the pieces Sample reads of a file of size bytes start: its first, its last and others spread between,
	PIECE apart, as Fill writes them."""
	n = -(-size // PIECE) # its pieces
	if n <= count:
		return [i * PIECE for i in range(n)]
	return sorted({i * (n - 1) // (count - 1) * PIECE for i in range(count)})


def Sample(path, pieces):
	"""What differs between a large file and its pieces as made (Fill): its size, then each piece's bytes; "" if none."""
	size = os.path.getsize(path)
	if size != pieces["bytes"]:
		return "{:,} bytes, not {:,}".format(size, pieces["bytes"])
	with open(path, "rb") as f:
		for at, sha in sorted(pieces["pieces"].items()):
			f.seek(int(at))
			if hashlib.sha256(f.read(PIECE)).hexdigest() != sha:
				return "the {:,} bytes from byte {:,} not the same".format(PIECE, int(at))
	return ""


def Differs(made, folder, sampled=None):
	"""
	What differs between a fake session's files as made and folder's (a copy, or the session now): "" when none.
	sampled: {file: its pieces (Fill)}, files compared by their size and those pieces only (a large session's: its
	copy step read every byte back already), the others byte for byte.
	"""
	if not os.path.isdir(folder):
		return "{} isn't there".format(folder)
	sampled = sampled or {}
	now = Hashes(folder, skip=sampled)
	for rel, pieces in sampled.items():
		path = os.path.join(folder, *rel.split("/"))
		if os.path.isfile(path):
			why = Sample(path, pieces)
			now[rel] = made[rel] if not why else "differs: " + why
	missing = sorted(set(made) - set(now))
	extra = sorted(set(now) - set(made))
	changed = sorted(f for f in set(made) & set(now) if made[f] != now[f])
	said = []
	for what, names in (("missing", missing), ("not in the session", extra), ("not the same bytes", changed)):
		if names:
			said.append("{}: {}".format(what, ", ".join(names[:3]) + (" and {} more".format(len(names) - 3)
				if len(names) > 3 else "")))
	return "; ".join(said)


def CleanPostJson():
	# logs/post.json as a recording that stopped cleanly has it once campy-session's own post-steps ran (no copy.to)
	now = post.Stamp()
	return {"schema": 1, "plan": ["remux", "join", "align", "calibrate", "cage", "export", "copy", "run"],
		"running": None, "started": now, "steps": {
		"remux": {"state": "done", "message": "4 videos", "time": now, "seconds": 0.1},
		"join": {"state": "skipped", "message": "no camera's ffmpeg was restarted", "time": now, "seconds": 0.0},
		"align": {"state": "done", "message": "4 cameras", "time": now, "seconds": 0.2},
		"calibrate": {"state": "skipped", "message": "not a calibration recording", "time": now, "seconds": 0.0},
		"cage": {"state": "skipped", "message": "off", "time": now, "seconds": 0.0},
		"export": {"state": "skipped", "message": "campy-live didn't run", "time": now, "seconds": 0.0},
		"copy": {"state": "skipped", "message": "no copy.to", "time": now, "seconds": 0.0},
		"run": {"state": "skipped", "message": "no commands", "time": now, "seconds": 0.0}}}


# ------------------------------------------------------------------ its copies

class Child:
	"""A copy by hand (campy-session post), in a process of its own; what it says, as it says it."""

	def __init__(self, command, env, cwd):
		self.command = command
		self.proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
			env=env, cwd=cwd, text=True, encoding="utf-8", errors="replace")
		self.pid = self.proc.pid
		self.lines, self.guard = [], threading.Lock()
		self.suspended = []
		self.reader = threading.Thread(target=self._Read, name="copy check output", daemon=True)
		self.reader.start()

	def _Read(self):
		try:
			for line in self.proc.stdout:
				with self.guard:
					self.lines.append(line.rstrip("\n"))
		except (OSError, ValueError):
			pass # closed (End)

	def Text(self):
		with self.guard:
			return "\n".join(self.lines)

	def Tail(self, chars=500):
		"""The end of what it said, then whether it is still running or how it ended (its exit code): for a failure's
		reason, which a copy that ended without a word otherwise leaves empty."""
		text = self.Text()[-chars:]
		code = self.proc.poll()
		state = "it is still running" if code is None else "it ended with exit code {}".format(ExitText(code))
		return "{}\n({})".format(text, state) if text.strip() else "nothing ({})".format(state)

	def WaitText(self, needle, deadline, poll=0.1):
		"""Whether it said needle, within the deadline (False once it ended without)."""
		while True:
			if needle in self.Text():
				return True
			if self.proc.poll() is not None:
				self.reader.join(5)
				return needle in self.Text()
			if deadline.Left() <= 0:
				return False
			time.sleep(poll)

	def Wait(self, deadline):
		"""Its exit code; TimedOut past the deadline."""
		try:
			code = self.proc.wait(max(0.1, deadline.Left()))
		except subprocess.TimeoutExpired:
			raise TimedOut("{} hadn't ended".format(Shown(self.command)))
		self.reader.join(5)
		return code

	def Tree(self):
		import psutil
		try:
			me = psutil.Process(self.pid)
			return [me] + me.children(recursive=True)
		except psutil.Error:
			return []

	def Suspend(self):
		"""It and the copy program it started, suspended (psutil): its lock held, nothing moving."""
		import psutil
		for p in self.Tree():
			try:
				p.suspend()
				self.suspended.append(p)
			except psutil.Error:
				pass

	def SuspendBetween(self, folder, deadline):
		"""
		Suspended (Suspend), then resumed and suspended again while the session's logs/post.json can't be read: a copy
		suspended part way through post's Save (a rename on Windows holds the file it renamed until it returns) leaves
		post.json refused to every other process until it is resumed. This narrows that, not closes it: a rename
		already under way when the copy is suspended still finishes after the look. Scenario 7 holds its copy by a
		file instead (post.HeldForCheck); scenario 5's copy, suspended once its copy program runs, writes post.json
		far less often.
		"""
		path = os.path.join(folder, "logs", post.POST_JSON)
		while True:
			self.Suspend()
			if Readable(path) or self.proc.poll() is not None or deadline.Left() <= 0:
				return
			self.Resume()
			time.sleep(0.005)

	def Resume(self):
		import psutil
		for p in self.suspended:
			try:
				p.resume()
			except psutil.Error:
				pass
		self.suspended = []

	def End(self):
		# Resumed (a suspended process can't end on Windows), then ended, with what it started
		import psutil
		self.Resume()
		if self.proc.poll() is None:
			for p in reversed(self.Tree()):
				try:
					p.kill()
				except psutil.Error:
					pass
			try:
				self.proc.wait(10)
			except subprocess.TimeoutExpired:
				pass
		self.reader.join(5) # to the end of what it said (ended, its pipe ends)
		if not self.reader.is_alive():
			try:
				self.proc.stdout.close()
			except OSError:
				pass


# Windows' codes for a process that ended without running its program (NTSTATUS), as an exit code says them
NTSTATUS = {
	0xC0000005: "an access violation",
	0xC000001D: "an illegal instruction",
	0xC00000FD: "a stack overflow",
	0xC000013A: "Ctrl+C, or its console closed",
	0xC0000142: "it couldn't start: a DLL failed to initialize (Windows short of desktop heap, as under load)",
	0xC0000409: "a fail-fast exit (a security check or abort)",
	0xC0000417: "an invalid parameter in the C runtime",
}


def ExitText(code):
	"""An exit code as said in a failure: Windows' NTSTATUS codes in hex with what they mean, a signal by its name."""
	if code is None:
		return "none (still running)"
	if code < 0 and sys.platform != "win32":
		import signal
		try:
			return "{} (killed by {})".format(code, signal.Signals(-code).name)
		except ValueError:
			return "{} (killed by signal {})".format(code, -code)
	unsigned = code & 0xFFFFFFFF
	if unsigned >= 0xC0000000:
		return "{} (0x{:08X}{})".format(code, unsigned, ": " + NTSTATUS[unsigned] if unsigned in NTSTATUS else
			", a Windows error status")
	return str(code)


def Duration(seconds):
	"""seconds as said: 42 s, 12.3 min, 3.2 h."""
	if seconds < 120:
		return "{:.0f} s".format(seconds)
	if seconds < 7200:
		return "{:.1f} min".format(seconds / 60)
	return "{:.1f} h".format(seconds / 3600)


def Shown(command):
	return " ".join('"{}"'.format(c) if " " in c else c for c in command)


class Deadline:
	def __init__(self, seconds):
		self.end = time.monotonic() + seconds
		self.seconds = seconds

	def Left(self):
		return self.end - time.monotonic()

	def Check(self, what):
		if self.Left() <= 0:
			raise TimedOut(what)


def Holding(folder, pid, deadline, poll=0.01):
	"""Whether process pid holds folder's copy lock (its file says so), within the deadline; polled often, so a copy
	is caught as it starts."""
	lock = post.CopyLock(folder)
	while deadline.Left() > 0:
		progress = lock.Read()[1]
		if progress.get("pid") == pid:
			return progress
		time.sleep(poll)
	return None


def Readable(path):
	"""Whether path can be opened and read now (False while Windows refuses it: PermissionError)."""
	try:
		with open(path, "rb") as f:
			f.read(1)
	except PermissionError:
		return False
	except OSError:
		pass
	return True


def StillHeld(folder):
	"""Whether another process still holds folder's copy lock (taken for a moment, and let go, when it doesn't)."""
	probe = post.CopyLock(folder)
	if probe.Take("campy-session copycheck's look", stop=lambda: True):
		probe.Release()
		return False
	return True


def Reachable(path, seconds=20.0):
	"""Whether path is a folder this computer reaches, asked for no longer than seconds (a share may hang)."""
	got = []
	t = threading.Thread(target=lambda: got.append(os.path.isdir(path)), daemon=True)
	t.start()
	t.join(seconds)
	return bool(got and got[0])


def FreeLetter():
	# A drive letter nothing uses (subst's), from Z: down
	import string
	used = {d[0].upper() for d in os.listdrives()} if hasattr(os, "listdrives") else set()
	for letter in reversed(string.ascii_uppercase[3:]):
		if letter not in used and not os.path.exists(letter + ":\\"):
			return letter
	return None


def AdminShare(here):
	"""Windows: --here through this computer's own administrative share (\\\\localhost\\D$\\...), or None."""
	drive, rest = os.path.splitdrive(os.path.abspath(here))
	if sys.platform != "win32" or len(drive) != 2 or drive[1] != ":":
		return None
	return "\\\\localhost\\{}$".format(drive[0].upper()) + rest


# ------------------------------------------------------------------ the check

def Needed(mb):
	"""The free space a fake session of mb MB needs, in bytes: its files (0.95 of mb: Make's), and 1% and 100 MB more."""
	return int(mb * 1e6 * 0.95 * 1.01) + 100 * 1000 * 1000


def Free(path):
	"""The free space where path is (a folder, or a share's), in bytes; None when it can't be told."""
	try:
		return shutil.disk_usage(path).free
	except OSError:
		return None


def Rate(size, seconds):
	"""bytes in seconds, as MB/s said."""
	return "{:.1f} MB/s".format(size / 1e6 / seconds) if seconds and seconds > 0 else "- MB/s"


def TimeLimit(mb):
	"""Each scenario's time limit, by default, for fake sessions of mb MB: SCENARIO_S, and for a large one the time to
	write it here, copy it and read it back (both sides at once) at SLOWEST_MBPS each."""
	return SCENARIO_S + 3 * mb * 0.95 / SLOWEST_MBPS


class Check:
	"""One run of the copy check: its scenarios (Run), each against fake sessions of its own in here."""

	def __init__(self, here, to, own_share=None, mb=MB, timeout=None, stall_s=STALL_S, out=None):
		# to: the folder given (--to); while Run runs, self.to is the run's own folder in it, which the copies go into
		self.here, self.given = os.path.abspath(here), str(to)
		self.to = self.given
		self.own_share = own_share
		self.mb, self.stall_s = float(mb), float(stall_s)
		self.timeout = TimeLimit(self.mb) if timeout is None else float(timeout)
		self.out = out or sys.stdout
		self.token = uuid.uuid4().hex
		self.started = datetime.now().astimezone()
		self.run = "{}{}-{}".format(PREFIX, self.started.strftime("%Y%m%d-%H%M%S"), self.token[:6])
		self.ids = [] # every fake session's post.json id: a copy of one is this run's to remove
		self.sampled = {} # a large fake session's {file: its pieces}, by its folder (Fill, Differs)
		root = os.path.dirname(os.path.dirname(os.path.abspath(post.__file__)))
		self.env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8",
			PYTHONPATH=root + os.pathsep + os.environ.get("PYTHONPATH", ""))
		self.env.pop(STALL_ENV, None) # the rig's own stall time, unless a scenario says otherwise
		self.env.pop(post.COPY_HOLD_ENV, None) # held at the lock only where scenario 7 says so

	# ---------------------------------------------------------- one scenario's

	def Scenario(self, n, slug, title, expected, func):
		ctx = Context(self, n, slug)
		t0 = time.monotonic()
		result = {"n": n, "title": title, "expected": expected}
		self.out.write("{} {}...\n".format(n, title))
		self.out.flush()
		try:
			func(ctx)
			result.update(result="PASS")
		except Skipped as e:
			result.update(result="SKIPPED", why=str(e))
		except Failed as e:
			result.update(result="FAIL", why=str(e))
		except TimedOut as e:
			result.update(result="FAIL", why="it took longer than its {} ({})".format(Duration(self.timeout), e))
		except Exception as e:
			result.update(result="FAIL", why="the check itself failed: {}: {} ({})".format(type(e).__name__, e,
				traceback.format_exc().strip().splitlines()[-2].strip() if traceback.format_exc() else ""))
		finally:
			left = ctx.End()
		result["happened"] = ctx.notes
		if ctx.measured:
			result["measured"] = ctx.measured
		result["seconds"] = round(time.monotonic() - t0, 1)
		result["left"] = left
		if left and result["result"] == "PASS":
			result.update(result="FAIL", why="it couldn't remove what it made: " + "; ".join(left))
		self.out.write("{} {}\n".format(n, result["result"]) if result["result"] == "PASS" else
			"{} {}: {}\n".format(n, result["result"], result.get("why", "")))
		self.out.flush()
		return result

	def Run(self, only=None):
		"""
		Every scenario (those numbered in only), in order: the report (a dict). The copies go into a folder of its own
		in the folder given, made first (an OSError when it can't be) and removed at the end.
		"""
		os.makedirs(self.here, exist_ok=True)
		own = os.path.join(self.given, self.run)
		os.mkdir(own) # never one that is there already: the name is this run's
		results, left = [], []
		try:
			self.Mark(own)
			self.to = own
			for n, slug, title, expected in SCENARIOS:
				if only and n not in only:
					continue
				results.append(self.Scenario(n, slug, title, expected, getattr(self, "S{}".format(n))))
		finally:
			self.to = self.given
			removed, why = Remove(own, self.token)
			if not removed:
				left.append(why)
		counts = {k: sum(r["result"] == k for r in results) for k in ("PASS", "FAIL", "SKIPPED")}
		return {"check": "campy-session copycheck", "run": self.run, "started": self.started.isoformat(timespec="seconds"),
			"ended": datetime.now().astimezone().isoformat(timespec="seconds"), "campy": Version(),
			"system": "{} {} (Python {})".format(platform.system(), platform.release(), platform.python_version()),
			"here": self.here, "to": self.given, "copies_in": own, "mb": self.mb, "timeout": self.timeout,
			"scenarios": results,
			"counts": counts, "left": left}

	# ---------------------------------------------------------- its fake sessions and copies

	def Make(self, ctx, slug, mb=None):
		"""A fresh fake session in here, as a recording that stopped cleanly leaves it: (its folder, {file: SHA-256})."""
		mb = self.mb if mb is None else mb
		need = Needed(mb)
		free = Free(self.here)
		if free is not None and free < need:
			raise Failed("not enough free space in {} for a fake session of {:g} MB: {:.1f} GB free, {:.1f} GB needed"
				.format(self.here, mb, free / 1e9, need / 1e9))
		folder = os.path.join(self.here, "{}-{}-{}".format(self.run, ctx.n, slug))
		os.mkdir(folder) # never one that is there already
		ctx.made.append(folder)
		ctx.made.append(folder + copycheck.DELETING) # a removal cut short
		self.Mark(folder)
		size = int(mb * 1e6)
		t0 = time.monotonic()
		sampled = mb >= SAMPLED_MB
		big, pieces, written = {}, {}, [0]

		def fill(rel, n):
			big[rel], got = Fill(os.path.join(folder, *rel.split("/")), n, sampled)
			written[0] += n
			if got:
				pieces[rel] = got
		for i in range(4):
			cam = os.path.join(folder, "Camera{}".format(i))
			os.mkdir(cam)
			fill("Camera{}/0.mp4".format(i), int(size * 0.15))
			with open(os.path.join(cam, "frametimes.npy"), "wb") as f:
				f.write(os.urandom(2048))
			with open(os.path.join(cam, "metadata.csv"), "w", newline="") as f:
				f.write("cameraName,Camera{}\nframesWritten,120\nframesLost,0\n".format(i))
		glx = os.path.join(folder, "spikeglx", "chronic_g0")
		os.makedirs(glx)
		fill("spikeglx/chronic_g0/chronic_g0_t0.imec0.ap.bin", int(size * 0.35))
		with open(os.path.join(glx, "chronic_g0_t0.imec0.ap.meta"), "w") as f:
			f.write("fileSizeBytes={}\n".format(int(size * 0.35)))
		os.makedirs(os.path.join(folder, "pico", "fake"))
		with open(os.path.join(folder, "pico", "fake", "timestamps.txt"), "w") as f:
			f.write("bout,start\n1,0\n")
		os.makedirs(os.path.join(folder, "logs"))
		with open(os.path.join(folder, "logs", "campy-acquire.log"), "w") as f:
			f.write("a fake session of campy-session copycheck: not a recording\n")
		with open(os.path.join(folder, "launcher.json"), "w") as f:
			strictjson.dump({"parts": {"acquire": {"state": "ended", "exit_code": 0}}}, f)
		with open(os.path.join(folder, "session.json"), "w") as f:
			strictjson.dump({"note": "a fake session of campy-session copycheck"}, f)
		post.Save(folder, CleanPostJson())
		self.ids.append(post.Load(folder)["id"])
		made = dict(Hashes(folder, skip=big), **big)
		if sampled:
			self.sampled[folder] = pieces
			seconds = time.monotonic() - t0
			ctx.Note("made a fake session of {:.1f} GB here in {:.0f} s ({} written)".format(written[0] / 1e9, seconds,
				Rate(written[0], seconds)))
		return folder, made

	def Mark(self, folder):
		with open(os.path.join(folder, MARKER), "w", encoding="utf-8") as f:
			strictjson.dump({"made_by": "campy-session copycheck", "token": self.token, "run": self.run,
				"made": post.Stamp(), "note": "a fake session (or a folder) this check made; it removes it"}, f)

	def Folder(self, ctx, slug):
		"""A folder of this check's own in here (marked), to copy into."""
		folder = os.path.join(self.here, "{}-{}-{}".format(self.run, ctx.n, slug))
		os.mkdir(folder)
		ctx.made.append(folder)
		self.Mark(folder)
		return folder

	def Hand(self, ctx, folder, to, delete=False, stall_s=None, hold=None):
		"""A copy by hand, as a person runs it: campy-session post <folder> --only copy --to <to>, in its own process.
		hold: a file; while it is there, the copy, once it holds the session's lock, waits (post.HeldForCheck)."""
		command = [sys.executable, "-m", "campy.session", "post", folder, "--only", "copy", "--to", to]
		if delete:
			command.append("--delete-after-verify")
		env = dict(self.env)
		if stall_s is not None:
			env[STALL_ENV] = str(stall_s)
		if hold is not None:
			env[post.COPY_HOLD_ENV] = hold
		child = Child(command, env, self.here)
		ctx.children.append(child)
		return child

	def Elsewhere(self, to):
		# Why a copy into to can't be deleted after (to on here's own disk, or this computer's own share), or None
		try:
			if copycheck.SameDisk(self.here, to):
				return "--to is on the same disk as --here, so a delete would rightly be refused (scenario 2 checks " \
					"that); give --to a folder on the server's share"
		except OSError as e:
			return "couldn't tell which disk --to is on ({})".format(e)
		share = copycheck.OwnShare(to)
		if share:
			return "--to is on this computer's own share ({}), so a delete would rightly be refused (scenario 3 " \
				"checks that); give --to a folder on the server's share".format(share)
		return None

	# ---------------------------------------------------------- the scenarios

	def CopiedAndKept(self, ctx, folder, made, target, why):
		# A copy by hand into target, delete on, that is to be copied and checked but kept here, saying why
		dest = os.path.join(target, os.path.basename(folder))
		hand = self.Hand(ctx, folder, target, delete=True)
		code = hand.Wait(ctx.deadline)
		ctx.Note("campy-session post ... --only copy --delete-after-verify ended with exit code {}".format(code))
		copy = post.Load(folder).get("steps", {}).get("copy", {})
		ctx.Require(copy.get("state") == "done", "the copy step says {}: {}".format(copy.get("state"),
			copy.get("message")))
		ctx.Require(copy.get("mismatched") == 0 and copy.get("verified") == len(made),
			"{} files verified, {} not the same, of {}".format(copy.get("verified"), copy.get("mismatched"), len(made)))
		differs = Differs(made, dest, self.sampled.get(folder))
		ctx.Require(not differs, "the copy isn't the session's files: " + differs)
		differs = Differs(made, folder, self.sampled.get(folder))
		ctx.Require(not differs, "the session here isn't as it was: " + differs)
		local = str(copy.get("local") or "")
		ctx.Require(local.startswith("kept here") and why(local), "the session was kept, but not saying why: " +
			(local or "nothing said"))
		ctx.Require(code == 1, "campy-session post's exit code was {}, not 1 (a session kept though its delete was on)"
			.format(code))
		ctx.Note("copied and checked byte for byte ({} files), then: {}".format(copy.get("verified"), local))

	def S1(self, ctx):
		why = self.Elsewhere(self.to)
		if why:
			raise Skipped(why)
		free, need = Free(self.to), Needed(self.mb)
		if free is not None and free < need:
			raise Failed("not enough free space in --to for a fake session of {:g} MB: {:.1f} GB free, {:.1f} GB "
				"needed".format(self.mb, free / 1e9, need / 1e9))
		folder, made = self.Make(ctx, "server")
		dest = ctx.Dest(self.to, folder)
		t0 = time.monotonic()
		hand = self.Hand(ctx, folder, self.to, delete=True)
		code = hand.Wait(ctx.deadline)
		ctx.Note("campy-session post ... --only copy --delete-after-verify ended with exit code {} after {}".format(
			code, Duration(time.monotonic() - t0)))
		ctx.Require(not os.path.exists(folder), "the session is still here: " + str(post.Load(folder).get(
			"steps", {}).get("copy", {}).get("local") or hand.Tail()))
		ctx.Require(not os.path.exists(folder + copycheck.DELETING), "its folder was left half deleted")
		t1 = time.monotonic()
		differs = Differs(made, dest, self.sampled.get(folder))
		ctx.Require(not differs, "the copy isn't the session's files: " + differs)
		if self.sampled.get(folder):
			ctx.Note("this check compared the copy's {} large files by their size and up to {} pieces of {} MB each "
				"(its copy step read every byte back), the others byte for byte, in {}".format(len(self.sampled[
				folder]), 16, PIECE // (1024 * 1024), Duration(time.monotonic() - t1)))
		there = post.Load(dest).get("steps", {}).get("copy", {})
		ctx.Measure(there)
		ctx.Require(there.get("state") == "done" and there.get("verified") == len(made) and there.get("mismatched") == 0,
			"the copy's logs/post.json says {}: {} ({} verified, {} not the same)".format(there.get("state"),
			there.get("message"), there.get("verified"), there.get("mismatched")))
		ctx.Require("deleted from this computer" in str(there.get("local")), "the copy's logs/post.json doesn't say it "
			"was deleted here: {}".format(there.get("local")))
		try:
			with open(os.path.join(dest, "logs", post.POST_LOG), encoding="utf-8") as f:
				log = f.read()
		except OSError as e:
			log = ""
			ctx.Note("its copy's post.log can't be read: {}".format(e))
		ctx.Require("copy: done" in log and "deleted from this computer" in log, "the copy's logs/post.log doesn't say "
			"copy: done and deleted")
		ctx.Require(code == 0, "campy-session post's exit code was {}, not 0".format(code))
		ctx.Note("copied into {}, {} files the same byte for byte (read back {}), deleted here; the copy's post.json "
			"and post.log say done and deleted".format(dest, there.get("verified"), there.get("read_back")))

	def S2(self, ctx):
		folder, made = self.Make(ctx, "samedisk")
		target = self.Folder(ctx, "samedisk-share")
		ctx.Dest(target, folder)
		self.CopiedAndKept(ctx, folder, made, target, lambda local: "own disk" in local)

	def S3(self, ctx):
		share = self.own_share or AdminShare(self.here)
		if not share:
			raise Skipped("no share of this PC's own to --here: on Windows it is \\\\localhost\\<drive>$; elsewhere "
				"give one with --own-share")
		target = self.Folder(ctx, "ownshare-share")
		through = share.rstrip("\\/") + ("\\" if "\\" in share else "/") + os.path.basename(target)
		if not Reachable(through):
			raise Skipped("{} isn't reached from this PC (an administrative share off, or not this user's to open); "
				"name one that reaches --here with --own-share".format(through))
		ctx.Note("--here through this PC's own share: {}".format(through))
		folder, made = self.Make(ctx, "ownshare")
		ctx.Dest(target, folder)
		self.CopiedAndKept(ctx, folder, made, through, lambda local: "own disk" in local)

	def S4(self, ctx):
		from campy import copyqueue
		why = self.Elsewhere(self.to)
		if why:
			raise Skipped(why)
		folder, made = self.Make(ctx, "panelhand")
		dest = ctx.Dest(self.to, folder)
		said, alerts = [], []
		started = threading.Event() # the copy by hand runs
		hand = []

		def busy(_):
			# The panel's copy, checked, asks whether anything still wants the folder (the panel's own question,
			# before its delete): it waits here until the copy by hand says it waits for it
			started.wait(max(0.1, ctx.deadline.Left()))
			if hand and hand[0].WaitText(WAITING, ctx.deadline):
				return ""
			return "the copy check ran out of time waiting for its copy by hand"
		import io
		queue = copyqueue.CopyQueue(say=said.append, out=io.StringIO(), busy=busy,
			alert=lambda key, text, severity: alerts.append(text))
		job = queue.Add(folder, self.to, delete=True)
		ctx.queues.append(queue)
		lock = post.CopyLock(folder)
		while not lock.Holder().startswith("the panel's copy"):
			ctx.deadline.Check("the panel's copy never took the session's lock")
			time.sleep(0.02)
		ctx.Note("the panel's copy holds the lock ({}); the copy by hand starts".format(lock.Holder()))
		hand.append(self.Hand(ctx, folder, self.to, delete=True))
		started.set()
		while queue.Pending():
			ctx.deadline.Check("the panel's copy hadn't ended")
			time.sleep(0.05)
		code = hand[0].Wait(ctx.deadline)
		text = hand[0].Text()
		status = job.Dict(time.time())
		ctx.Note("the panel's copy: {}, {}".format(status["state"], status["message"]))
		ctx.Note("the copy by hand ended with exit code {}".format(code))
		waits = [line for line in text.splitlines() if WAITING in line]
		ctx.Require(len(waits) == 1, "the copy by hand said it waits {} times, not once".format(len(waits)))
		ctx.Require("the panel's copy" in waits[0], "the copy by hand didn't say it waits for the panel's copy: " +
			waits[0])
		ctx.Note("the copy by hand said: " + waits[0].replace("[post] ", ""))
		ctx.Require(status["state"] == "done" and "deleted from this computer" in status["message"],
			"the panel's copy didn't delete it")
		meanwhile = [line for line in text.splitlines() if "by another copy of it" in line]
		ctx.Require(meanwhile and "already copied into" in meanwhile[0], "the copy by hand didn't say the session was "
			"copied and deleted by another copy: " + text[-500:])
		ctx.Note("then: " + meanwhile[0].replace("[post] ", ""))
		ctx.Require(code == 0, "the copy by hand's exit code was {}, not 0".format(code))
		ctx.Require(not os.path.exists(folder), "the session is still here")
		differs = Differs(made, dest)
		ctx.Require(not differs, "the copy isn't the session's files: " + differs)
		ctx.Require(not alerts, "alerts were sent: " + "; ".join(alerts))
		ctx.Note("exactly one deleted it (the panel's); the copy is the session's files byte for byte")

	def S5(self, ctx):
		folder, made = self.Make(ctx, "stalled", mb=self.mb * 3)
		dest = ctx.Dest(self.to, folder)
		holder = self.Hand(ctx, folder, self.to)
		if Holding(folder, holder.pid, ctx.deadline) is None:
			raise Failed("the first copy never took the session's lock: " + holder.Tail())
		# Mid-copy: once its copy has begun (the copy's folder on --to has the session's post.json: post.Claim, just
		# before the copy program starts)
		claimed = os.path.join(dest, "logs", post.POST_JSON)
		while not os.path.isfile(claimed) and holder.proc.poll() is None and ctx.deadline.Left() > 0:
			time.sleep(0.005)
		holder.SuspendBetween(folder, ctx.deadline)
		ctx.Require(holder.proc.poll() is None and StillHeld(folder), "the first copy let go of the lock before it "
			"could be suspended (it copied too fast here: give a larger --mb)")
		ctx.Note("the first copy (process {}) took the lock, began copying into --to, and was suspended there, with "
			"the copy program it started".format(holder.pid))
		waiter = self.Hand(ctx, folder, self.to, stall_s=self.stall_s)
		ctx.Require(waiter.WaitText(WAITING, ctx.deadline), "the second copy didn't say it waits: " +
			waiter.Tail())
		ctx.Require(waiter.WaitText(STALLED, ctx.deadline), "the second copy didn't say the first seems stalled "
			"(stall time {} s): {}".format(self.stall_s, waiter.Tail()))
		stalled = [line for line in waiter.Text().splitlines() if STALLED in line]
		ctx.Require(len(stalled) == 1, "it said the other seems stalled {} times, not once".format(len(stalled)))
		ctx.Require("process {}".format(holder.pid) in stalled[0], "it didn't name the stalled copy's process ({}): {}"
			.format(holder.pid, stalled[0]))
		ctx.Note("the second copy said: " + stalled[0].replace("[post] ", ""))
		ctx.Require(waiter.proc.poll() is None and holder.proc.poll() is None, "a copy ended while the first was "
			"suspended")
		holder.Resume()
		code = holder.Wait(ctx.deadline)
		ctx.Require(code == 0, "the first copy, resumed, failed: " + holder.Tail())
		code = waiter.Wait(ctx.deadline)
		ctx.Require(code == 0, "the second copy failed: " + waiter.Tail())
		ctx.Require("copy: done already" in waiter.Text(), "the second copy didn't find the copy done already: " +
			waiter.Tail())
		differs = Differs(made, dest)
		ctx.Require(not differs, "the copy isn't the session's files: " + differs)
		ctx.Note("resumed, the first copy finished (copied and checked); the second then found it done already")

	def S6(self, ctx):
		folder, made = self.Make(ctx, "unreachable")
		server = copycheck.UncServer(self.to) if sys.platform == "win32" else None
		if server:
			# A share that isn't there on --to's own server: the server answers, the share doesn't
			bad = "\\\\{}\\{}no-such-share-{}\\folder".format(server, PREFIX, self.token[:6])
			ctx.Note("--to given as a share that isn't on the server: " + bad)
		else:
			# A path no copy can make: under a file (a share that isn't there can't be stood in for otherwise here)
			stand = self.Folder(ctx, "unreachable-share")
			with open(os.path.join(stand, "not-a-folder"), "w") as f:
				f.write("a file, where the share's folder should be\n")
			bad = os.path.join(stand, "not-a-folder", "share", "folder")
			ctx.Note("--to given as a path under a file, standing in for a share that isn't there: " + bad)
		hand = self.Hand(ctx, folder, bad, delete=True)
		code = hand.Wait(ctx.deadline)
		copy = post.Load(folder).get("steps", {}).get("copy", {})
		ctx.Note("campy-session post ... --delete-after-verify ended with exit code {}; the copy step says {}: {}"
			.format(code, copy.get("state"), copy.get("message")))
		ctx.Require(copy.get("state") == "failed" and copy.get("message"), "the copy step didn't fail with a reason")
		ctx.Require(code == 1, "campy-session post's exit code was {}, not 1".format(code))
		differs = Differs(made, folder)
		ctx.Require(not differs, "the session here isn't as it was: " + differs)
		ctx.Require(not os.path.lexists(bad) and not os.path.lexists(os.path.join(bad, os.path.basename(folder))),
			"something was written at {}".format(bad))
		ctx.Require(not os.path.lexists(os.path.join(self.to, os.path.basename(folder))), "something was written into "
			"--to")
		ctx.Note("the session is kept, every file as it was; nothing written there or into --to")

	def S7(self, ctx):
		if sys.platform != "win32":
			raise Skipped("subst is Windows'")
		letter = FreeLetter()
		if letter is None:
			raise Skipped("no drive letter free for subst")
		out = subprocess.run(["subst", letter + ":", self.here], capture_output=True, text=True, timeout=30)
		if out.returncode != 0:
			raise Skipped("subst {}: failed: {}".format(letter, (out.stdout + out.stderr).strip()))
		ctx.cleanups.append(lambda: subprocess.run(["subst", letter + ":", "/D"], capture_output=True, timeout=30))
		folder, made = self.Make(ctx, "subst", mb=self.mb * 3)
		other = letter + ":\\" + os.path.basename(folder)
		ctx.Require(os.path.isdir(other), "the session isn't at {}".format(other))
		ctx.Note("the session at {} too (subst {}: --here)".format(other, letter))
		same = post.CopyLockPath(folder) == post.CopyLockPath(other)
		ctx.Note("its lock's file through each path: {}".format("the same" if same else "two different ones"))
		dest = ctx.Dest(self.to, folder)
		# The first copy held at the lock while the other starts, however fast this PC copies: by a file it waits on
		# (post.HeldForCheck), not suspended, which could stop it part way through writing post.json (Windows then
		# refused post.json to the other copy: about 1 run in 100 while other Pythons started)
		hold = os.path.join(self.here, "{}-{}-hold".format(self.run, ctx.n))
		open(hold, "w").close()
		ctx.cleanups.append(lambda: os.path.exists(hold) and os.remove(hold))
		holder = self.Hand(ctx, folder, self.to, hold=hold)
		progress = Holding(folder, holder.pid, ctx.deadline)
		if progress is None:
			raise Failed("the first copy never took the session's lock: " + holder.Tail())
		ctx.Require(holder.proc.poll() is None and StillHeld(folder), "the first copy let go of the lock while it was "
			"to wait: " + holder.Tail())
		waiter = self.Hand(ctx, other, self.to)
		ctx.Require(waiter.WaitText(WAITING, ctx.deadline), "the copy through {} didn't wait for the one through "
			"--here's path: {}".format(other, waiter.Tail()))
		line = [x for x in waiter.Text().splitlines() if WAITING in x][0]
		ctx.Require("process {}".format(holder.pid) in line, "it waits, but not for the first copy: " + line)
		ctx.Note("the copy through {} said: {}".format(other, line.replace("[post] ", "")))
		os.remove(hold) # the first copy goes on
		ctx.Require(holder.Wait(ctx.deadline) == 0, "the first copy failed: " + holder.Tail())
		ctx.Require(waiter.Wait(ctx.deadline) == 0, "the second copy failed: " + waiter.Tail())
		ctx.Require("copy: done already" in waiter.Text(), "the second copy didn't find the copy done: " +
			waiter.Tail())
		differs = Differs(made, dest)
		ctx.Require(not differs, "the copy isn't the session's files: " + differs)
		ctx.Note("then it found the copy done already: one lock for both paths")


class Context:
	"""What one scenario made and started, its notes and its deadline; End undoes it all."""

	def __init__(self, check, n, slug):
		self.check, self.n, self.slug = check, n, slug
		self.deadline = Deadline(check.timeout)
		self.made, self.children, self.queues, self.cleanups, self.notes = [], [], [], [], []
		self.copies = set()
		self.measured = None

	def Note(self, text):
		self.notes.append(text)

	def Measure(self, copy):
		"""How fast a copy went, from its logs/post.json's copy step (bytes, copy_seconds, check_seconds): noted, and
		kept for the report (measured)."""
		size, copied, checked = copy.get("bytes"), copy.get("copy_seconds"), copy.get("check_seconds")
		if not isinstance(size, (int, float)) or not isinstance(copied, (int, float)) or not isinstance(checked,
			(int, float)):
			self.Note("its copy's logs/post.json doesn't say how long the copy and its check took")
			return
		self.measured = {"bytes": size, "copy_seconds": copied, "check_seconds": checked,
			"copy_mbps": round(size / 1e6 / copied, 1) if copied > 0 else None,
			"check_mbps": round(size / 1e6 / checked, 1) if checked > 0 else None}
		self.Note("{:.2f} GB copied in {} ({}), then read back on both sides and compared in {} ({})".format(size / 1e9,
			Duration(copied), Rate(size, copied), Duration(checked), Rate(size, checked)))

	def Require(self, ok, why):
		if not ok:
			raise Failed(why)

	def Dest(self, to, folder):
		# Where folder's copy goes in to: this scenario's to remove (Remove checks it is this run's)
		dest = os.path.join(to, os.path.basename(folder))
		if os.path.lexists(dest):
			raise Failed("{} is there already".format(dest)) # never: the name is this run's own
		self.made.append(dest)
		self.copies.add(dest) # a copy cut short may not hold the marker yet: its post.json's id says whose it is
		return dest

	def End(self):
		"""Its copies ended, what it set up undone, and every folder it made removed: [what couldn't be]."""
		left = []
		for child in self.children:
			try:
				child.End()
			except Exception as e:
				left.append("process {} may still run: {}".format(child.pid, e))
		for queue in self.queues:
			t0 = time.monotonic()
			while queue.Pending() and time.monotonic() - t0 < 60:
				time.sleep(0.1)
			if queue.Pending():
				queue.Leave()
		for cleanup in reversed(self.cleanups):
			try:
				cleanup()
			except Exception as e:
				left.append("couldn't undo a change: {}".format(e))
		for path in reversed(self.made):
			removed, why = Remove(path, self.check.token, self.check.ids if path in self.copies else ())
			if not removed:
				left.append(why)
		return left


# ------------------------------------------------------------------ the report

def Version():
	try:
		from importlib import metadata
		return metadata.version("campy")
	except Exception:
		return "unknown"


class Redact:
	"""This computer's paths written as <here>, <to> and ~, for a report pasted where anyone reads it."""

	def __init__(self, pairs):
		self.pairs = []
		for path, label in pairs:
			if not path:
				continue
			for p in {str(path), os.path.realpath(str(path)), str(path).replace("\\", "/")}:
				p = p.rstrip("\\/")
				if len(p) > 3:
					self.pairs.append((p, label))
		self.pairs.sort(key=lambda pair: -len(pair[0]))

	def __call__(self, text):
		import re
		text = str(text)
		for p, label in self.pairs:
			text = re.sub(re.escape(p), lambda m: label, text, flags=re.IGNORECASE if sys.platform == "win32" else 0)
		return text


def Text(report, redact=None):
	"""The report, as text to read and to paste into the run book."""
	redact = redact or (lambda t: t)
	c = report["counts"]
	lines = ["campy copy check, {} to {}, campy {}, {}".format(report["started"], report["ended"][11:19],
		report["campy"], report["system"]),
		"here: {}   to: {}   (fake sessions of {:g} MB, named {}...)".format(redact(report["here"]), redact(report["to"]),
		report["mb"], redact(report["run"])), ""]
	for r in report["scenarios"]:
		lines.append("{} {}  {} ({:.1f} s)".format(r["n"], r["result"], r["title"], r["seconds"]))
		lines.append("    expected: " + redact(r["expected"]))
		if r.get("why"):
			lines.append("    {}: {}".format("why" if r["result"] == "SKIPPED" else "failed", redact(r["why"])))
		for note in r["happened"]:
			lines.append("    - " + redact(note))
		for left in r["left"]:
			lines.append("    left behind: " + redact(left))
	for gone in report.get("left", []):
		lines.append("left behind: " + redact(gone))
	left = sum(len(r["left"]) for r in report["scenarios"]) + len(report.get("left", []))
	lines += ["", "Result: {} passed, {} failed, {} skipped. {}".format(c["PASS"], c["FAIL"], c["SKIPPED"],
		"Every folder it made was removed." if not left else "{} things it made couldn't be removed (above).".format(
		left))]
	return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ the command

def DataFolder(config=None):
	"""The data folder recordings go into: config's videoFolder, else the rig profiles' (when they say one), or None."""
	if config:
		from campy import session
		return str(session.Config(config).Value("videoFolder", "") or "") or None
	import yaml
	from campy import configurator
	folder, found = configurator.ProfileFolder(), set()
	try:
		names = [f for f in os.listdir(folder) if f.endswith(".yaml")]
	except OSError:
		return None
	for name in names:
		try:
			with open(os.path.join(folder, name), encoding="utf-8") as f:
				value = (yaml.safe_load(f) or {}).get("videoFolder")
		except (OSError, ValueError, AttributeError, yaml.YAMLError):
			continue
		if value:
			found.add(str(value))
	return found.pop() if len(found) == 1 else None


def DefaultHere(data):
	# A scratch folder beside the data folder, on its disk (in it, when it is a disk of its own's top: a mount point)
	base = os.path.abspath(data)
	parent = os.path.dirname(base.rstrip("\\/")) or base
	try:
		beside = parent != base and os.path.isdir(parent) and (not os.path.isdir(base) or
			copycheck.Device(parent) == copycheck.Device(base))
	except OSError:
		beside = False
	return os.path.join(parent if beside else base, "campy-copycheck")


def Main(argv=None):
	"""campy-session copycheck: the copy step checked on this rig, against fake sessions of its own."""
	p = argparse.ArgumentParser(prog="campy-session copycheck", description="Checks campy's copy step on this "
		"computer against small fake sessions it makes itself (never a real recording): a copy to the server with its "
		"delete, copies that must keep the session, a copy by hand beside the panel's, a stalled copy, an unreachable "
		"share, two paths to one session. A report (PASS, FAIL or SKIPPED for each) on the screen and in --here. "
		"python -m pydoc campy.copyrigcheck says more.")
	p.add_argument("--to", required=True, help="a folder on the server's share, as the panel's \"Copy each recording "
		"to\" box has it (e.g. \\\\server\\share\\folder): the check makes a folder of its own in it "
		"(campy-copycheck-<time>-<random>) for its copies, and removes it after")
	p.add_argument("--here", default="", help="the folder its fake sessions are made in, on the data disk (default: "
		"campy-copycheck beside the config's videoFolder)")
	p.add_argument("--config", default="", help="the config whose videoFolder says the data disk (default: the rig "
		"profile's)")
	p.add_argument("--own-share", default="", help="a share of this computer's own that reaches --here (default on "
		"Windows: \\\\localhost\\<drive>$\\...)")
	p.add_argument("--only", default="", help="these scenarios only, comma-separated numbers (1-7)")
	p.add_argument("--mb", type=float, default=MB, help="each fake session's size, MB (default {:g})".format(MB))
	p.add_argument("--timeout", type=float, default=None, help="each scenario's time limit, s (default {:g}, and for "
		"a large --mb the time to make it, copy it and read it back at {:g} MB/s each: 20 h for --mb 200000)".format(
		SCENARIO_S, SLOWEST_MBPS))
	p.add_argument("--stall-s", type=float, default=STALL_S, help="the stall time scenario 5's waiting copy is given, "
		"s (the rig's: {:g} min)".format(post.COPY_WAIT_STALL_S / 60))
	args = p.parse_args(argv)
	try:
		only = {int(x) for x in args.only.split(",") if x.strip()} or None
	except ValueError:
		p.error("--only takes numbers 1-7, comma-separated")
	here = args.here
	if not here:
		try:
			data = DataFolder(args.config or None)
		except Exception as e:
			print("campy-session copycheck: couldn't read the config: {}".format(e), file=sys.stderr)
			return 2
		if not data:
			print("campy-session copycheck: give --here (a folder on the data disk), or --config (a config whose "
				"videoFolder is on it)", file=sys.stderr)
			return 2
		here = DefaultHere(data)
	to = args.to.strip()
	if post.RsyncAddress(to):
		print("campy-session copycheck: --to is an rsync address, whose copies aren't read back: give a folder this "
			"computer reaches", file=sys.stderr)
		return 2
	if not Reachable(to):
		# The folder isn't there, or its share isn't reached: which, when the folder holding it is (a share's own
		# root has no such folder: os.path.dirname gives it back)
		parent = os.path.dirname(os.path.normpath(to))
		if parent and parent != os.path.normpath(to) and Reachable(parent):
			print("campy-session copycheck: there's no folder {}: give a folder that is there, such as the one the "
				"panel copies into (the check makes a folder of its own in it)".format(to), file=sys.stderr)
		else:
			print("campy-session copycheck: can't reach {} from this computer (a share may need opening once in File "
				"Explorer, or signing in, first)".format(to), file=sys.stderr)
		return 2
	if post.Within(to, here) or post.Within(here, to):
		print("campy-session copycheck: --to and --here must be two folders, neither in the other", file=sys.stderr)
		return 2
	os.makedirs(here, exist_ok=True)
	check = Check(here, to, own_share=args.own_share or None, mb=args.mb, timeout=args.timeout, stall_s=args.stall_s)
	print("campy copy check: fake sessions of {:g} MB in {}, copies into {}; each scenario at most {}.".format(
		check.mb, here, os.path.join(to, check.run), Duration(check.timeout)), flush=True)
	try:
		report = check.Run(only)
	except OSError as e:
		print("campy-session copycheck: couldn't make its folder in {}: {}".format(to, e), file=sys.stderr)
		return 2
	redact = Redact([(here, "<here>"), (to, "<to>"), (os.path.expanduser("~"), "~")])
	text = Text(report, redact)
	base = os.path.join(here, check.run + "-report")
	try:
		with open(base + ".json", "w", encoding="utf-8") as f:
			strictjson.dump(report, f, indent=1)
		with open(base + ".txt", "w", encoding="utf-8") as f:
			f.write(text)
		saved = "The report is in {}.txt (to paste: this computer's paths written as <here>, <to> and ~) and .json."\
			.format(base)
	except OSError as e:
		saved = "Couldn't save the report: {}".format(e)
	print("")
	print(text, end="")
	print(saved)
	return 1 if report["counts"]["FAIL"] else 0


if __name__ == "__main__":
	sys.exit(Main())
