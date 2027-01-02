"""
A disk for tests of what a power cut leaves: of one file it keeps what had been flushed (os.fsync), and it can fail. For a
program that promises what is on the disk before what.

	disk = PowerCut(monkeypatch, module, path, faults)   # module: the one that writes the file (it calls open, os.fsync and newfiles.Open)
	disk.left()      every content that a power cut now could leave in the file, as bytes
	disk.every       a function called after each thing done to the file, and before each flush

faults: an iterator of what the next writes, flushes, cuts and openings do: None (works), or a fault. "fails": nothing is done.
"part": half of a write gets through. "late": it is done, and fails all the same.
"""

import builtins
import os


class PowerCut:
	def __init__(self, monkeypatch, module, path, faults=()):
		self.path, self.faults, self.every = os.fspath(path), iter(faults), lambda: None
		self.flushed = b"" # surely on the disk
		self.since = [] # what the file has held since then: any of it may be what is left
		self.log = [] # what was done to it, in order
		made, fsync = module.newfiles.Open, os.fsync
		monkeypatch.setattr(module.newfiles, "Open", lambda p, *a, **k: self.Opened(made, p, *a, **k))
		monkeypatch.setattr(module, "open", lambda p, *a, **k: self.Opened(builtins.open, p, *a, **k), raising=False)
		monkeypatch.setattr(os, "fsync", lambda fd: self.Flush(fd) if fd in self.handles() else fsync(fd))
		self.files = []

	def handles(self):
		return [f.file.fileno() for f in self.files if not f.file.closed]

	def Opened(self, how, path, *args, **kwargs):
		if os.fspath(path) != self.path or (args and args[0] == "rb"):
			return how(path, *args, **kwargs)
		self.Do("open", lambda: None)
		self.files.append(File(self, how(path, *args, **kwargs)))
		return self.files[-1]

	def Now(self):
		try:
			with builtins.open(self.path, "rb") as f:
				return f.read()
		except FileNotFoundError:
			return b""

	def Do(self, what, how, part=None):
		fault = next(self.faults, None)
		self.log.append((what, fault))
		if fault == "fails" or fault == "part" and part is None:
			raise OSError(5, "Input/output error")
		out = how() if fault != "part" else part()
		self.since.append(self.Now())
		self.every()
		if fault is not None and fault != "part":
			raise OSError(5, "Input/output error")
		return out

	def Flush(self, fd):
		def Flushed():
			self.flushed, self.since = self.Now(), []
		self.every()
		fault = next(self.faults, None)
		self.log.append(("flush", fault))
		if fault is not None: # what was written since may be on the disk, or never get there
			raise OSError(5, "Input/output error")
		Flushed()
		self.every()

	def left(self):
		out = {self.flushed}
		for held in self.since:
			out.add(held)
			same = len(os.path.commonprefix([held, self.flushed]))
			out.update(held[:n] for n in range(same, len(held))) # a write that got there in part
			out.update(held[:n] + b"\0" * (len(held) - n) for n in range(same, len(held))) # its length, and not all it holds
		return out


class File:
	def __init__(self, disk, file):
		self.disk, self.file = disk, file

	def write(self, data):
		return self.disk.Do("write", lambda: self.file.write(data), lambda: self.file.write(data[:len(data) // 2]))

	def truncate(self, size):
		return self.disk.Do("cut", lambda: self.file.truncate(size))

	def __getattr__(self, name):
		return getattr(self.file, name)
