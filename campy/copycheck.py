"""
A recording's copy, checked byte for byte, and the recording's own folder
deleted only once every file of it is (the copy step, campy/post.py, and the
panel's copies, campy/copyqueue.py).

Check: every file of the recording is read again on both sides, here and in
the copy, a piece at a time side by side, and the pieces compared byte for
byte; each file's SHA-256 (of the bytes read here) goes into the result too. A
file missing from the copy, a size that differs, or a single byte that does
counts as a mismatch. The two sides are read in step, so the recording's disk
is read no faster than the copy's side comes back (a network share: tens of
MB/s), which keeps the reading from disturbing a recording running meanwhile.

The copy's side is read past this computer's cache where the system lets it,
so what is compared is what the other side holds, not what this computer
still remembers having sent it:
- Windows: the file opened unbuffered (FILE_FLAG_NO_BUFFERING), which a
  network share's client doesn't cache: every byte comes from the server. A
  share that refuses an unbuffered read that large (ERROR_INVALID_PARAMETER:
  seen through \\\\localhost\\C$, campy-session copycheck on GitHub's Windows
  runner, 2026-11-29) is read in smaller pieces, down to 64 KB, and one that
  refuses those too is read as any file is ("maybe cached").
- Linux: the file's cached pages dropped first (posix_fadvise DONTNEED, after
  an fsync); only pages already written out can be dropped.
- macOS: caching turned off for the file (F_NOCACHE); pages cached before may
  still be used.
ReadBack says which it managed: "uncached", "cache dropped" or "maybe cached".
What the server answers with may still come from its own memory: the check
says the server holds these bytes, not that its disk does.

Kept out of tracking's way (campy-live runs on the same computer, perhaps a
recording with it): the check uses no GPU, and
- reads at most MAX_BYTES_PER_S (100 MB/s) in all, however fast the copy's
  side answers. Its CPU is SHA-256 and a byte comparison: on an M-series Mac
  (2026-11-10, a 2.15 GB file) 0.7 CPU s per GB unlimited (1.6 GB/s, 114% of
  one core), and 15% of one core on average at 100 MB/s;
- runs in threads of their own at the lowest priority (Background): on
  Windows background mode (THREAD_MODE_BACKGROUND_BEGIN: the lowest CPU, disk
  and memory priority) and THREAD_PRIORITY_IDLE; on Linux nice 19 and the idle
  disk class (ioprio, which only the BFQ and CFQ disk schedulers use; NVMe's
  default "none" ignores it). On macOS nothing is lowered.
- on Linux, drops each piece of the recording it has read from the file
  cache (posix_fadvise), so a day's recording read back doesn't push out
  what tracking keeps there. Windows' background mode gives the pages it
  reads the lowest memory priority, so they are dropped first.

Delete: only after a check that found every file the same, and only when
- the copy is truly elsewhere: its folder on another disk (filesystem) than
  the recording's (SameDisk: their device numbers, links followed; on Windows
  the volume's serial number). A copy on this computer's own disk, as when
  the share copied to isn't mounted and the copy went into its empty mount
  point, keeps the recording: deleting it would leave its only copy here.
  So does a copy on this computer's own share (OwnShare): its disk mounted
  back as a network share (SMB or NFS from localhost, a loopback address,
  this computer's own name or one of its own addresses; on Windows a UNC
  path or mapped drive to such a share), which has a device number of its
  own on Linux and macOS, yet is this computer's disk,
- nothing else wants the folder (a recording into it, a copy of it waiting),
- no program has a file in it open (SpikeGLX, ffmpeg, campy, a viewer): on
  Windows each file must open for this program alone; on Linux no process's
  open files or working folder are in it (/proc: only the processes of the user
  campy runs as, unless it runs as root; another user's, or a system service's,
  can't be read and aren't seen); on macOS lsof finds none,
- and every file is as it was checked (the same names, sizes and change times):
  nothing was written since.
The folder is first renamed to <name>.deleting-campy (so nothing can open it
by its name meanwhile), its files are compared with the checked ones once more,
and only then removed. A folder of that name left behind is one whose removal
was cut short; its copy was checked in full.
"""

import hashlib, ipaddress, os, platform, re, shutil, socket, subprocess, sys, threading, time

CHUNK = 8 * 1024 * 1024 # bytes compared at a time (a multiple of every disk's sector size, for unbuffered reads)
MAX_BYTES_PER_S = 100e6 # the check reads no faster than this (each side), however fast the copy's side answers
DELETING = ".deleting-campy"


# ------------------------------------------------------------------ reading the copy's side

class _WinUnbuffered:
	"""
	A file opened unbuffered on Windows (FILE_FLAG_NO_BUFFERING): reads into a sector-aligned buffer. A read the
	system refuses as too large (ERROR_INVALID_PARAMETER, 87: a share's limit on unbuffered reads) is tried again at
	half the size, down to SMALLEST; refused at that too, the rest of the file is read as any file is (how: "maybe
	cached").
	"""
	SMALLEST = 65536

	def __init__(self, path):
		self.path, self.pos, self.most, self.plain, self.how = str(path), 0, CHUNK, None, "uncached"
		import ctypes
		from ctypes import wintypes
		self.ctypes = ctypes
		k32 = ctypes.WinDLL("kernel32", use_last_error=True)
		self.CreateFileW, self.ReadFile, self.CloseHandle = k32.CreateFileW, k32.ReadFile, k32.CloseHandle
		self.CreateFileW.restype = wintypes.HANDLE
		self.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
			wintypes.DWORD, wintypes.HANDLE]
		self.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
			wintypes.LPVOID]
		self.ReadFile.restype = wintypes.BOOL
		self.CloseHandle.argtypes = [wintypes.HANDLE]
		GENERIC_READ, SHARE_READ_WRITE, OPEN_EXISTING = 0x80000000, 0x3, 3
		NO_BUFFERING, SEQUENTIAL_SCAN = 0x20000000, 0x08000000
		handle = self.CreateFileW(str(path), GENERIC_READ, SHARE_READ_WRITE, None, OPEN_EXISTING,
			NO_BUFFERING | SEQUENTIAL_SCAN, None)
		if handle is None or handle == wintypes.HANDLE(-1).value:
			raise OSError(ctypes.get_last_error(), "can't open unbuffered", str(path))
		self.handle = handle
		self.raw = ctypes.create_string_buffer(CHUNK + 65536)
		address = ctypes.addressof(self.raw)
		self.at = address + (-address) % 65536 # aligned for any sector size
		self.got = wintypes.DWORD()

	def _Read(self, n):
		# (read, its bytes, the error): one unbuffered read of n bytes (a multiple of 4096) at pos
		if not self.ReadFile(self.handle, self.at, n, self.ctypes.byref(self.got), None):
			return False, b"", self.ctypes.get_last_error()
		return True, self.ctypes.string_at(self.at, self.got.value), 0

	def read(self, n):
		if self.plain is not None:
			return self.plain.read(n)
		n = min(n, self.most) // 4096 * 4096 or 4096
		while True:
			ok, data, error = self._Read(n)
			if ok:
				self.pos += len(data)
				return data
			if error != 87:
				raise OSError(error, "read failed")
			if n > self.SMALLEST:
				n = self.most = max(self.SMALLEST, n // 2 // 4096 * 4096) # this size and smaller from here on
				continue
			# No unbuffered read taken at all: the rest read as any file is, from where it got to
			self.plain = open(self.path, "rb", buffering=0)
			self.plain.seek(self.pos)
			self.how = "maybe cached"
			return self.plain.read(n)

	def close(self):
		if self.plain is not None:
			self.plain.close()
			self.plain = None
		if getattr(self, "handle", None) is not None:
			self.CloseHandle(self.handle)
			self.handle = None


def ReadBack(path):
	"""(the copy's file opened for reading past this computer's cache, how: uncached, cache dropped or maybe cached)."""
	if sys.platform == "win32":
		try:
			return _WinUnbuffered(path), "uncached"
		except (OSError, AttributeError, ValueError):
			return open(path, "rb", buffering=0), "maybe cached"
	f = open(path, "rb", buffering=0)
	how = "maybe cached"
	try:
		if sys.platform == "darwin":
			import fcntl
			fcntl.fcntl(f.fileno(), getattr(fcntl, "F_NOCACHE", 48), 1)
		elif hasattr(os, "posix_fadvise"):
			try:
				os.fsync(f.fileno()) # pages not yet written out can't be dropped
			except OSError:
				pass
			os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
			how = "cache dropped"
	except OSError:
		pass
	return f, how


def ReadAll(f, n):
	# n bytes, or fewer only at the end of the file
	parts, left = [], n
	while left > 0:
		got = f.read(left)
		if not got:
			break
		parts.append(got)
		left -= len(got)
	return b"".join(parts)


# ------------------------------------------------------------------ out of tracking's way

def Background():
	"""
	The calling thread at the lowest priority this system gives without privileges: CPU, and disk where it can
	(see above). True when lowered. For threads of the check's own only: on Linux a thread can't raise itself again.
	"""
	try:
		if sys.platform == "win32":
			import ctypes
			k32 = ctypes.WinDLL("kernel32", use_last_error=True)
			k32.GetCurrentThread.restype = ctypes.c_void_p
			k32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
			me = k32.GetCurrentThread()
			background = bool(k32.SetThreadPriority(me, 0x00010000)) # THREAD_MODE_BACKGROUND_BEGIN: CPU, I/O, memory
			idle = bool(k32.SetThreadPriority(me, -15)) # THREAD_PRIORITY_IDLE
			return background or idle
		if sys.platform.startswith("linux"):
			tid = threading.get_native_id()
			os.setpriority(os.PRIO_PROCESS, tid, 19) # a Linux thread's own nice
			number = {"x86_64": 251, "aarch64": 30}.get(platform.machine()) # ioprio_set
			if number is not None:
				import ctypes
				ctypes.CDLL(None, use_errno=True).syscall(number, 1, tid, 3 << 13) # IOPRIO_WHO_PROCESS, IOPRIO_CLASS_IDLE
			return True
	except (OSError, AttributeError, ValueError):
		pass
	return False


class Pace:
	"""No more than rate bytes a second, over the whole check: Wait(n) after each n bytes read."""

	def __init__(self, rate=None):
		self.rate = MAX_BYTES_PER_S if rate is None else rate
		self.t0, self.bytes = time.monotonic(), 0

	def Wait(self, n):
		self.bytes += n
		if self.rate:
			ahead = self.bytes / self.rate - (time.monotonic() - self.t0)
			if ahead > 0:
				time.sleep(ahead)


def Forget(f, at, n):
	# Linux: the pieces of the recording read so far dropped from the file cache (they're read once only)
	if hasattr(os, "posix_fadvise") and sys.platform.startswith("linux"):
		try:
			os.posix_fadvise(f.fileno(), at, n, os.POSIX_FADV_DONTNEED)
		except OSError:
			pass


# ------------------------------------------------------------------ checking

def Files(folder, skip=()):
	"""The folder's files, relative, with / between folders, sorted; those in skip left out."""
	found = []
	for root, dirs, files in os.walk(folder):
		dirs.sort()
		for name in sorted(files):
			# The system's separator made /, no other: on Linux and macOS a backslash is a character of a name
			rel = os.path.relpath(os.path.join(root, name), folder).replace(os.sep, "/")
			if rel not in skip:
				found.append(rel)
	# one order over every path: os.walk gives a folder's own files before its subfolders'
	return sorted(found)


def Snapshot(folder, skip=()):
	"""{file: (size, change time in ns)} of every file in the folder."""
	snap = {}
	for rel in Files(folder, skip):
		try:
			st = os.stat(os.path.join(folder, rel))
			snap[rel] = (st.st_size, st.st_mtime_ns)
		except OSError:
			snap[rel] = None
	return snap


def CompareFile(src, dst, done=None, stop=None, pool=None, pace=None):
	"""
	One file, here (src) and in the copy (dst), byte for byte: {"bytes", "sha256", "result": verified, mismatch,
	missing, error or stopped (stop() said so before it was compared to its end: not known either way), "why",
	"read_back"}. done(n): bytes compared so far, as it goes. pace: a Pace, shared by the files of one check.
	"""
	result = {"bytes": None, "sha256": None, "result": "error", "why": "", "read_back": None}
	try:
		size = os.path.getsize(src)
	except OSError as e:
		result["why"] = "can't read it here: {}".format(e)
		return result
	result["bytes"] = size
	if not os.path.isfile(dst):
		result.update(result="missing", why="not in the copy")
		return result
	there = os.path.getsize(dst)
	if there != size:
		result.update(result="mismatch", why="{:,} bytes here, {:,} in the copy".format(size, there))
		return result
	h = hashlib.sha256()
	try:
		with open(src, "rb", buffering=0) as a:
			b, how = ReadBack(dst)
			result["read_back"] = how
			try:
				at = 0
				while True:
					if stop is not None and stop():
						result.update(result="stopped", why="the check was stopped part way through it")
						return result
					# The copy's piece read in another thread while this one reads its own: in step, so the two
					# disks (or the network) work at once, and here is read no faster than there comes back
					theirs = pool.submit(ReadAll, b, CHUNK) if pool is not None else None
					mine = ReadAll(a, CHUNK)
					theirs = theirs.result() if theirs is not None else ReadAll(b, CHUNK)
					if mine != theirs:
						n = min(len(mine), len(theirs))
						first = next((i for i in range(n) if mine[i] != theirs[i]), n)
						result.update(result="mismatch", why="differs from byte {:,}".format(at + first))
						return result
					if not mine:
						break
					h.update(mine)
					Forget(a, at, len(mine))
					Forget(b, at, len(mine))
					at += len(mine)
					if done is not None:
						done(len(mine))
					if pace is not None:
						pace.Wait(len(mine))
			finally:
				result["read_back"] = getattr(b, "how", how) # less than hoped for, found as it read (_WinUnbuffered)
				b.close()
	except OSError as e:
		result["why"] = "couldn't read it: {}".format(e)
		return result
	if at != size:
		result.update(result="mismatch", why="{:,} bytes read, {:,} expected (the file changed?)".format(at, size))
		return result
	result.update(sha256=h.hexdigest(), result="verified")
	return result


def Check(folder, dest, skip=(), progress=None, stop=None, rate=None):
	"""
	Every file of folder against its copy in dest, byte for byte (CompareFile). Returns (files: [{"file", ...}],
	snapshot: Snapshot(folder) taken before the check, total bytes). progress(bytes done, bytes in all). stop(): True
	ends the check, each file not compared to its end then "stopped" (neither the same nor not). The reading
	and comparing run in two threads of their own at the lowest priority (Background), no faster than rate bytes a
	second (MAX_BYTES_PER_S; 0: no limit).
	"""
	from concurrent.futures import ThreadPoolExecutor
	snapshot = Snapshot(folder, skip)
	total = sum(s[0] for s in snapshot.values() if s)
	done = [0]

	def step(n):
		done[0] += n
		if progress is not None:
			progress(done[0], total)

	def check(pool):
		pace = Pace(rate)
		files = []
		for rel in snapshot:
			if stop is not None and stop():
				files.append({"file": rel, "bytes": None, "sha256": None, "result": "stopped",
					"why": "the check was stopped before it", "read_back": None})
				continue
			r = CompareFile(os.path.join(folder, *rel.split("/")), os.path.join(dest, *rel.split("/")), step, stop,
				pool, pace)
			files.append(dict(file=rel, **r))
		return files
	# One thread reads here, compares and hashes; the other reads the copy's side
	with ThreadPoolExecutor(2, thread_name_prefix="campy copy check", initializer=Background) as pool:
		files = pool.submit(check, pool).result()
	return files, snapshot, total


def ReadBackText(files):
	# How the copy's side was read, said once for all the files
	kinds = sorted({f.get("read_back") for f in files if f.get("read_back")})
	return "/".join(kinds) if kinds else "-"


def CopyFiles(folder, dest, names):
	"""
	These few files (post's logs, written after the big check) copied again into dest and checked byte for byte.
	(ok, why not, {file: Snapshot entry of the file here as copied}). Each is copied beside its copy (<file>.tmp),
	checked, and moved into place (os.replace): a copy that fails part way (a full disk, a share dropping) or doesn't
	check leaves the copy's file as it was (its post.json, with the recording's id), never a part of the new one.
	"""
	snap = {}
	for rel in names:
		src = os.path.join(folder, *rel.split("/"))
		if not os.path.isfile(src):
			continue
		dst = os.path.join(dest, *rel.split("/"))
		tmp = dst + ".tmp"
		why = None
		try:
			os.makedirs(os.path.dirname(dst), exist_ok=True)
			before = os.stat(src)
			shutil.copyfile(src, tmp)
		except OSError as e:
			why = "couldn't copy {}: {}".format(rel, e)
		if why is None:
			r = CompareFile(src, tmp)
			after = os.stat(src)
			if r["result"] != "verified":
				why = "{}: {} ({})".format(rel, r["result"], r["why"])
			elif (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
				why = "{} was written to while it was copied".format(rel)
		if why is None:
			try:
				os.replace(tmp, dst) # closed first (copyfile): Windows replaces only a closed file
			except OSError as e:
				why = "couldn't copy {}: {}".format(rel, e)
		if why is not None:
			try:
				os.remove(tmp)
			except OSError:
				pass
			return False, why, snap
		snap[rel] = (after.st_size, after.st_mtime_ns)
	return True, "", snap


# ------------------------------------------------------------------ open files

def _OpenWindows(folder):
	# Each file opened for this program alone (no sharing): refused (a sharing violation) when anything has it open
	import ctypes
	from ctypes import wintypes
	k32 = ctypes.WinDLL("kernel32", use_last_error=True)
	k32.CreateFileW.restype = wintypes.HANDLE
	k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
		wintypes.DWORD, wintypes.HANDLE]
	k32.CloseHandle.argtypes = [wintypes.HANDLE]
	invalid = wintypes.HANDLE(-1).value
	busy = []
	for rel in Files(folder):
		path = os.path.join(folder, *rel.split("/"))
		for attempt in range(3): # an antivirus scanner or an indexer may hold a file for a moment
			handle = k32.CreateFileW(path, 0x80000000, 0, None, 3, 0x80, None)
			if handle is not None and handle != invalid:
				k32.CloseHandle(handle)
				break
			error = ctypes.get_last_error()
			if error == 2: # gone meanwhile: the snapshot comparison says so
				break
			if attempt == 2:
				busy.append("{} ({})".format(rel, "open in another program" if error == 32 else
					"Windows error {}".format(error)))
			else:
				time.sleep(1.0)
	return busy


def _OpenLinux(folder):
	# Every process's open files and working folder, from /proc. Only this user's processes can be read (all of them
	# as root): another user's are skipped, unseen. The rig's programs run as one user; docs/live-tracking.md says so
	root = os.path.realpath(folder)
	inside = lambda p: p == root or p.startswith(root + os.sep)
	busy = []
	for pid in os.listdir("/proc"):
		if not pid.isdigit():
			continue
		paths = []
		try:
			paths.append(os.readlink("/proc/{}/cwd".format(pid)))
		except OSError:
			pass
		try:
			for fd in os.listdir("/proc/{}/fd".format(pid)):
				try:
					paths.append(os.readlink("/proc/{}/fd/{}".format(pid, fd)))
				except OSError:
					pass
		except OSError:
			continue
		for p in paths:
			if inside(p):
				busy.append("{} (process {})".format(os.path.relpath(p, root).replace("\\", "/"), pid))
	return busy


def _OpenMac(folder):
	out = subprocess.run(["lsof", "-n", "-P", "-F", "pn", "+D", folder], capture_output=True, text=True, timeout=120)
	busy, pid = [], "?"
	for line in out.stdout.splitlines():
		if line.startswith("p"):
			pid = line[1:]
		elif line.startswith("n") and line[1:].startswith(os.path.realpath(folder)):
			busy.append("{} (process {})".format(os.path.relpath(line[1:], os.path.realpath(folder)), pid))
	return busy


def OpenFiles(folder):
	"""
	The files in folder some program has open, each with which: [] when none. Raises OSError when it can't tell (so
	the folder is kept).
	"""
	if sys.platform == "win32":
		return _OpenWindows(folder)
	if os.path.isdir("/proc/self/fd"):
		return _OpenLinux(folder)
	if sys.platform == "darwin":
		try:
			return _OpenMac(folder)
		except (OSError, subprocess.SubprocessError) as e:
			raise OSError("couldn't ask lsof which files are open: {}".format(e))
	raise OSError("can't tell which files are open on this system")


# ------------------------------------------------------------------ deleting

def Changed(folder, snapshot):
	"""What differs between the folder now and snapshot ({file: (size, change time)}): a few words, or ""."""
	now = Snapshot(folder)
	added = sorted(set(now) - set(snapshot))
	gone = sorted(set(snapshot) - set(now))
	changed = sorted(f for f in set(now) & set(snapshot) if now[f] != snapshot[f])
	said = []
	for what, names in (("new since the check", added), ("gone since the check", gone),
			("written to since the check", changed)):
		if names:
			said.append("{}: {}{}".format(what, ", ".join(names[:3]), " and {} more".format(len(names) - 3)
				if len(names) > 3 else ""))
	return "; ".join(said)


def _Writable(func, path, info):
	# shutil.rmtree's onerror: a read-only file (Windows) made writable and removed again. Anything else it refused
	# (a link it won't follow, a folder it can't list) is raised: not taken for done, nor a link's target made writable
	import stat
	if func not in (os.unlink, os.rmdir) or os.path.islink(path):
		raise info[1]
	try:
		os.chmod(path, stat.S_IWRITE)
		func(path)
	except OSError:
		raise info[1]


def Device(path):
	"""The device number of the disk (filesystem) path is on, links followed: on Windows its volume's serial number."""
	return os.stat(os.path.realpath(str(path))).st_dev


def SameDisk(folder, copy):
	"""Whether the copy's folder is on the same disk (filesystem) as the recording's folder: then it isn't elsewhere
	(a share's empty mount point, the share not mounted). OSError when either can't be looked at."""
	return Device(folder) == Device(copy)


# A copy on this computer's own share. Its disk mounted back as a network share has a device number of its own (on
# Linux and macOS), so SameDisk calls it elsewhere; the share's server, from the mount table (or the UNC path, on
# Windows), says it is this computer

NETWORK_FS = ("cifs", "smb3", "smbfs", "nfs", "nfs4")
LOOPBACK_NAMES = ("localhost", "localhost.localdomain", "localhost6", "localhost6.localdomain6", "ip6-localhost",
	"ip6-loopback")
RESOLVE_S = 10 # longest a server's name is looked up for


def ParseMountinfo(text):
	"""Linux's /proc/self/mountinfo: [(mount point, filesystem type, source, its options)], in the table's order."""
	unescape = lambda s: re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s) # a space is \040
	mounts = []
	for line in text.splitlines():
		left, sep, right = line.partition(" - ")
		fields, rest = left.split(), right.split()
		if not sep or len(fields) < 5 or len(rest) < 2:
			continue
		mounts.append((unescape(fields[4]), rest[0], unescape(rest[1]), rest[2] if len(rest) > 2 else ""))
	return mounts


def ParseMountOutput(text):
	"""macOS's mount (each line "<source> on <mount point> (<type>, <options>)"): as ParseMountinfo."""
	mounts = []
	for line in text.splitlines():
		m = re.match(r"^(.+?) on (.+) \(([^,()]+)(?:, ([^()]*))?\)$", line.strip())
		if m:
			mounts.append((m.group(2), m.group(3).strip(), m.group(1), (m.group(4) or "").strip()))
	return mounts


def Mounts():
	"""
	This computer's mounts, as ParseMountinfo; None when they can't be read (and on Windows, which has none of this
	kind: WinRemote). Tests replace it.
	"""
	if sys.platform.startswith("linux"):
		try:
			with open("/proc/self/mountinfo") as f:
				return ParseMountinfo(f.read())
		except OSError:
			return None
	if sys.platform == "darwin":
		try:
			out = subprocess.run(["/sbin/mount"], capture_output=True, text=True, timeout=30)
		except (OSError, subprocess.SubprocessError):
			return None
		return ParseMountOutput(out.stdout) if out.returncode == 0 else None
	return None


def MountOf(path, mounts):
	"""The mount path (a real path) is on: the one with the longest mount point holding it (the last of equals, which
	is mounted over the others). None when none does."""
	found = None
	for mount in mounts:
		point = mount[0].rstrip("/") or "/"
		if path == point or path.startswith(point.rstrip("/") + "/"):
			if found is None or len(point) >= len(found[0].rstrip("/") or "/"):
				found = mount
	return found


def Host(name):
	"""A server's name or address as compared: lower case, no brackets, port, zone or final dot."""
	h = (name or "").strip().lower()
	if h.startswith("["):
		h = h[1:].partition("]")[0]
	elif h.count(":") == 1:
		h = h.partition(":")[0] # a port
	return h.partition("%")[0].rstrip(".")


def Server(fstype, source, options):
	"""
	(the server, [addresses the mount says it is at: Linux's addr=]) of a network mount (SMB: //[domain;][user@]server
	[:port]/share; NFS: server:/export or [v6 address]:/export), or None for any other filesystem.
	"""
	if fstype not in NETWORK_FS:
		return None
	if fstype.startswith("nfs"):
		host = source.rpartition(":/")[0] if ":/" in source else source.partition(":")[0]
	else:
		s = source.replace("\\", "/")
		if not s.startswith("//"):
			return None
		host = s[2:].split("/", 1)[0].rpartition("@")[2]
	addresses = [o[5:] for o in options.split(",") if o.strip().startswith("addr=")]
	return Host(host), [Host(a) for a in addresses]


def UncServer(path):
	"""The server of a Windows UNC path (\\\\server\\share\\..., \\\\?\\UNC\\server\\..., either slash), or None."""
	p = str(path).replace("/", "\\")
	if p.upper().startswith("\\\\?\\UNC\\"):
		p = "\\\\" + p[8:]
	elif p.startswith("\\\\?\\") or p.startswith("\\\\.\\"):
		return None # a local path written long (\\?\C:\...) or a device
	if not p.startswith("\\\\"):
		return None
	return Host(p[2:].split("\\", 1)[0]) or None


def WinRemote(drive):
	"""Windows: the share a mapped drive ("Z:") is, as \\\\server\\share; None for a local drive, or when it can't
	tell. Tests replace it."""
	try:
		import ctypes
		mpr = ctypes.WinDLL("mpr")
		buf = ctypes.create_unicode_buffer(1024)
		n = ctypes.c_ulong(len(buf))
		if mpr.WNetGetConnectionW(drive, buf, ctypes.byref(n)) == 0:
			return buf.value
	except (OSError, AttributeError, ValueError):
		pass
	return None


def Resolve(host):
	"""The addresses host's name resolves to; [] when it doesn't, or not within RESOLVE_S. Tests replace it."""
	found = []

	def look():
		try:
			found.extend(Host(a[4][0]) for a in socket.getaddrinfo(host, None))
		except (OSError, UnicodeError):
			pass
	t = threading.Thread(target=look, daemon=True)
	t.start()
	t.join(RESOLVE_S)
	return list(found) if not t.is_alive() else []


def OwnAddresses():
	"""This computer's own addresses, as many as it can find: its name's, and on Linux every interface's (/proc)."""
	own = set()
	for name in {socket.gethostname(), socket.getfqdn()}:
		own.update(Resolve(name))
	try:
		with open("/proc/net/fib_trie") as f:
			last = None
			for line in f:
				m = re.match(r"^[\s|`+-]*-- ([0-9.]+)\s*$", line)
				if m:
					last = m.group(1)
				elif "/32 host LOCAL" in line and last:
					own.add(last)
	except OSError:
		pass
	try:
		with open("/proc/net/if_inet6") as f:
			for line in f:
				if line.split():
					own.add(str(ipaddress.ip_address(int(line.split()[0], 16))))
	except (OSError, ValueError):
		pass
	return own


def ThisComputer(server, addresses=()):
	"""
	Whether a share's server is this computer: localhost, a loopback address, this computer's own name, or (its name
	resolved, or the addresses the mount gives) one of this computer's own addresses.
	"""
	host = Host(server)
	if not host:
		return False
	if host in LOOPBACK_NAMES or host.endswith(".localhost"):
		return True
	if host in {Host(socket.gethostname()), Host(socket.getfqdn())}:
		return True
	try:
		ipaddress.ip_address(host)
		candidates = [host]
	except ValueError:
		# A name that doesn't resolve now (the mount does, so rarely): only the mount's own addresses can say
		candidates = Resolve(host)
	candidates = list(addresses) + candidates
	own = None
	for a in candidates:
		try:
			ip = ipaddress.ip_address(Host(a))
		except ValueError:
			continue
		ip = getattr(ip, "ipv4_mapped", None) or ip
		if ip.is_loopback or ip.is_unspecified:
			return True
		if own is None:
			own = {Host(o) for o in OwnAddresses()}
		if str(ip) in own:
			return True
	return False


def OwnShare(copy):
	"""
	Where the copy's folder is a network share of this computer's own (ThisComputer), the share (as //server/share or
	server:/export); None when it isn't, or when that can't be told. Then the device numbers alone (SameDisk) decide,
	as before: a mount table that can't be read says nothing either way, and keeping every recording for it would
	keep them on a computer whose copies are fine.
	"""
	try:
		real = os.path.realpath(str(copy))
		if sys.platform == "win32":
			server = None
			for p in (str(copy), real):
				server = UncServer(p)
				if server is None and len(os.path.splitdrive(p)[0]) == 2:
					remote = WinRemote(os.path.splitdrive(p)[0])
					server = UncServer(remote) if remote else None
				if server is not None:
					return "\\\\{}".format(server) if ThisComputer(server) else None
			return None
		mounts = Mounts()
		if not mounts:
			return None
		mount = MountOf(real, mounts)
		found = Server(*mount[1:]) if mount else None
		if found and ThisComputer(*found):
			return mount[2]
	except (OSError, ValueError):
		pass
	return None


def Delete(folder, snapshot, copy, busy=None):
	"""
	The recording's folder removed from this computer, its copy (in the folder copy, a folder this computer reaches)
	having been checked in full. snapshot: every file of it as checked ({file: (size, change time)}). busy: why
	something still wants the folder, or "".
	Returns (deleted, what happened). Kept (False) when anything below isn't so; nothing is removed then.
	"""
	folder = os.path.realpath(folder) # the folder itself, given a link to it: not only the link moved aside
	# Its copy truly elsewhere: never on the recording's own disk, where deleting the recording would leave its only
	# copy on this computer (a share's empty mount point, when the share isn't mounted)
	try:
		same = SameDisk(folder, copy)
	except OSError as e:
		return False, "kept here: couldn't tell which disk its copy is on ({})".format(e)
	if same:
		return False, "kept here: its copy in {} is on this computer's own disk, the same as the recording's (as when " \
			"the share it is copied to isn't mounted), so deleting it would leave its only copy here".format(copy)
	# Nor on this computer's own disk through a share of it (//localhost/share, this computer's own name): a share's
	# device number is its own, so SameDisk can't see it
	share = OwnShare(copy)
	if share:
		return False, "kept here: its copy in {} is on this computer's own disk, through this computer's own share " \
			"({}), so deleting it would leave its only copy here".format(copy, share)
	if busy:
		return False, "kept here: {}".format(busy)
	try:
		open_files = OpenFiles(folder)
	except OSError as e:
		return False, "kept here: {}".format(e)
	if open_files:
		return False, "kept here: {} open: {}".format("a file is" if len(open_files) == 1 else
			"{} files are".format(len(open_files)), ", ".join(open_files[:3]))
	changed = Changed(folder, snapshot)
	if changed:
		return False, "kept here: {}".format(changed)
	# Renamed first: nothing can open a file in it by its name any more (and on Windows the rename itself is refused
	# while a file in it is open); then compared again, and only then removed
	aside = folder.rstrip("\\/") + DELETING
	if os.path.exists(aside):
		return False, "kept here: {} is there already (an earlier deletion cut short?)".format(aside)
	try:
		os.rename(folder, aside)
	except OSError as e:
		return False, "kept here: couldn't move it aside to delete it ({}): a file in it may be open".format(e)
	changed = Changed(aside, snapshot)
	if changed:
		try:
			os.rename(aside, folder)
		except OSError as e:
			return False, "kept, as {}: {} (couldn't put its name back: {})".format(aside, changed, e)
		return False, "kept here: {}".format(changed)
	try:
		if sys.version_info >= (3, 12):
			shutil.rmtree(aside, onexc=lambda func, path, e: _Writable(func, path, (None, e)))
		else:
			shutil.rmtree(aside, onerror=_Writable)
	except OSError as e:
		return False, "partly deleted: what is left is in {} ({}); its copy was checked in full".format(aside, e)
	return True, "deleted from this computer"
