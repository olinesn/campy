"""
replugs.csv, in each camera's folder: each time the camera was unplugged and came back (cameraReconnect), written down as it
happens. metadata.csv says so only once the recording has closed (cameraReconnects), so one that was killed, or lost its
power, had lost it, and campy-align (campy/replug.py) had to work it out from the frame times.

	campy replugs,1                  the sign, as the camera starts: this recording writes each one down
	gone,1200                        the camera is gone, after its frame 1200
	back,1200,1382,6.067,45.25       back: cameraReconnects' row (its last frame before, its first after, seconds gone, the
	                                 offset added to its timestamps since)

With the sign and no note, a camera was never unplugged, so the file must never have its sign while a note is missing:

- **A note is on the disk itself (fsync) before the frame times of any frame after it are written** (FrameTimes, whose writer
  thread makes both, in order; the camera thread waits for neither). Not before the video's frames, which ffmpeg writes: of a
  recording that was killed, the video can hold frames from after a replug that neither file has.
- A write that fails is cut off again and made whole with the next try: each second while the camera is gone, then with each
  batch of frame times. "gone" alone says where the camera was unplugged, so the frame times go on while only "back" fails.
- With neither on the disk as the first frames after it are to be written, the sign is taken back: the file is emptied, through
  the handle it has open. Not deleted: a power cut can undo that, and Windows deletes no open file. Emptying needs no room on
  a full disk. campy-align then works it out as for a recording from before this file.
- When that fails too, the frame times wait in memory (FrameTimes.Flush), until one of these works.
- A disk that refuses to flush at all (some network and virtual machine shares) can keep none of this: asked while the file is
  still empty, and then it never gets its sign.

A line counts once it has its newline: one cut short can read as whole ("back,1200,1382,6.067,4"). What follows the last
newline is a note that was never finished, and no frame after it was written.
"""

import os
from collections import namedtuple

from campy import newfiles
from campy.utils.utils import Say, ErrorText

SIGN = "campy replugs,1"
GONE, BACK = "gone", "back"

# What a replugs.csv says. replugs: [(last frame before, first frame after, seconds gone, offset)], the last three None for a
# camera that had not come back, or whose "back" never got written. damaged: why it can't be believed, or None
Said = namedtuple("Said", "replugs damaged")


class Notes:
	"""
	One camera's replugs.csv, as it records. Begin is the camera thread's, before the camera is ready; the rest is one
	thread's at a time (FrameTimes' writer). Nothing here raises: what fails is said, and tried again.
	"""

	def __init__(self, folder, name):
		self.path, self.name = os.path.join(folder, newfiles.REPLUGS_FILE), name
		self.file = None
		self.signed = False # the file has its sign, or may have: notes are needed
		self.kept = b"" # the lines surely on the disk
		self.good = 0 # how many of their bytes the file surely has: fewer after Withdraw failed
		self.pending = [] # the lines still to be written
		self.away = None # its last frame, while it is gone
		self.broken = False # a write failed: what it left in the file is cut off before the next
		self.error = None # what the latest write that failed said

	def Begin(self):
		self.signed = True
		self.Add(SIGN)

	def Gone(self, last):
		if self.away != last: # gone again before it sent a frame: said already
			self.away = last
			self.Add("{},{:d}".format(GONE, last))

	def Back(self, last, first, seconds, offset):
		self.away = None
		self.Add("{},{:d},{:d},{!r},{!r}".format(BACK, last, first, float(seconds), float(offset)))

	def Add(self, line):
		if self.signed:
			self.pending.append(line)
			self.Try()

	def Try(self):
		"""Writes the lines still to be written, all in one, and has them on the disk. Keeps them for the next try when it fails."""
		if not self.pending:
			return
		text = self.kept + "".join(line + "\n" for line in self.pending).encode("ascii")
		try:
			if self.file is None:
				self.file = newfiles.Open(self.path, "w+b", buffering=0) # no buffer: what a failed write held would go in later
				try:
					os.fsync(self.file.fileno())
				except OSError as e:
					self.signed = False
					self.pending.clear()
					Say("{}: the disk doesn't say when a file is surely on it ({}), so {} stays empty. The recording goes on. Should it be "
						"cut short, campy-align works out from the frame times where the camera was unplugged.".format(self.name, ErrorText(e),
						newfiles.REPLUGS_FILE))
					return
			if self.broken:
				self.Cut(self.good)
			self.file.seek(self.good)
			wrote = self.file.write(text[self.good:])
			if wrote != len(text) - self.good:
				raise OSError("only {} of {} bytes were written (a full disk?)".format(wrote, len(text) - self.good))
			os.fsync(self.file.fileno())
		except Exception as e:
			if self.error is None:
				Say("{}: could not write into {} ({}): {}. Tried again until it works.".format(self.name, newfiles.REPLUGS_FILE,
					"when it was unplugged" if self.Unmarked() or self.kept else "that it notes when the camera is unplugged", ErrorText(e)))
			self.broken, self.error = True, ErrorText(e)
			return
		if self.error is not None:
			Say("{}: {} is written again, and has every time it was unplugged.".format(self.name, newfiles.REPLUGS_FILE))
		self.kept, self.good, self.broken, self.error = text, len(text), False, None
		self.pending.clear()

	def Cut(self, size):
		# The file cut back to its first size bytes: through its handle, which another program that holds the file doesn't
		# stop, else (a disk that was away for a moment) opened again. Written again after that, not only flushed again: on
		# Linux a second fsync says nothing of what the first one lost
		try:
			self.file.truncate(size)
		except OSError:
			again = open(self.path, "r+b", buffering=0) # this process's own file
			try:
				self.file.close()
			except OSError:
				pass
			self.file = again
			self.file.truncate(size)

	def Unmarked(self):
		# Whether a time the camera was unplugged is in no line on the disk
		return self.good < len(self.kept) or any(line.startswith(GONE) for line in self.pending)

	def Safe(self):
		"""Whether frame times from now on can be written: each replug before them is noted, or the file has no sign."""
		if not self.signed:
			return True
		self.Try()
		return not self.Unmarked() or self.Withdraw()

	def Withdraw(self):
		"""The file emptied, sign and all, for good. False when that fails."""
		try:
			if self.file is not None:
				self.good = 0 # from here on, whatever becomes of it
				self.Cut(0)
				os.fsync(self.file.fileno())
			elif newfiles.Size(self.path): # never opened, and not this process's
				return False
		except Exception as e:
			self.broken, self.error = True, ErrorText(e)
			return False
		self.signed = False
		self.pending.clear()
		Say("{}: {} could not be written and is left empty. The recording goes on. Should it be cut short, campy-align works out "
			"from the frame times where the camera was unplugged.".format(self.name, newfiles.REPLUGS_FILE))
		return True

	def Elsewhere(self):
		"""metadata.csv has every replug, on the disk (unicam.SaveMetadata): this file is needed no more."""
		self.signed = False
		self.pending.clear()

	def Close(self):
		if self.signed:
			self.Try()
		if self.file is not None:
			try:
				self.file.close()
			except OSError:
				pass
			self.file = None


def Read(folder):
	"""
	What a camera's replugs.csv says (Said), or None without its sign: no file, an empty one, or one cut off before the sign
	was whole. OSError when it is there and can't be read.
	"""
	try:
		with open(os.path.join(folder, newfiles.REPLUGS_FILE), "rb") as f:
			lines = f.read().decode("latin1").split("\n")[:-1] # what follows the last newline was never finished
	except FileNotFoundError:
		return None
	if not lines:
		return None
	if lines[0].rstrip("\r") != SIGN:
		return Said([], "its first line isn't \"{}\" (a newer campy's, or damaged)".format(SIGN))
	replugs, gone = [], None # gone: the last frame before, of a camera not back yet
	for n, line in enumerate(lines[1:], 2):
		try:
			kind, *values = line.rstrip("\r").split(",")
			if kind == GONE and len(values) == 1 and gone is None:
				gone = int(values[0])
				if gone < (replugs[-1][1] - 1 if replugs else 0):
					raise ValueError
			elif kind == BACK and len(values) == 4 and int(values[0]) == gone < int(values[1]):
				replugs.append((gone, int(values[1]), float(values[2]), float(values[3])))
				gone = None
			else:
				raise ValueError
		except ValueError:
			return Said(replugs, "its line {} can't be read".format(n))
	return Said(replugs + ([(gone, None, None, None)] if gone is not None else []), None)
