"""
RECORDER USGH's ring buffer (ring.wav) as RECORDER USGH 4.4.2.36 writes it (Dell Pro Tower Plus, 14 December 2026),
for the tests (tests/fake_recorder/rec_usgh.py, tests/test_liveaudio.py): a 44-byte header; the data chunk, whose size
is the bytes written so far in the first lap and the ring's size after; then RECORDER's TIME chunk (84 bytes) and a
RING chunk of four sub-chunks, each a tag, its size (4) and its value: last (the write pointer, bytes from the first
sample), loop (how many times round), offs (44) and size (the ring's bytes), both right after the samples. Write puts
the samples in at the pointer, wrapping round, and then moves the pointer, as RECORDER does (a reader never found the
samples it had read changed afterwards). Write's torn leaves the pointer half moved, as a reader once found it.
"""

import struct

OFFSET = 44 # where the samples start
TIME = b"TIME" + struct.pack("<I", 76) + bytes(76)


def RingChunk(last, loop, size):
	body = b"".join(tag + struct.pack("<II", 4, value) for tag, value in ((b"last", last), (b"loop", loop),
		(b"offs", OFFSET), (b"size", size)))
	return b"RING" + struct.pack("<I", len(body)) + body


class RingWriter:
	"""ring.wav at path: 16-bit PCM, channels at rate, a ring of frames frames."""

	def __init__(self, path, rate, channels, frames):
		self.path, self.block = path, 2 * channels
		self.size = frames * self.block # bytes
		self.written = 0 # bytes, all laps
		self.before = 0 # bytes, all laps, before the last Write
		fmt = struct.pack("<HHIIHH", 1, channels, rate, rate * self.block, self.block, 16)
		with open(path, "wb") as f:
			f.write(b"RIFF" + struct.pack("<I", 0) + b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + b"data" +
				struct.pack("<I", 0))
			self.Point(f)

	def Write(self, raw, torn=None):
		"""raw (bytes of whole frames, at most the ring's) in at the write pointer, then the pointer past them. torn
		("last" or "loop"): of the pointer's two values, only that one moved yet, as a reader may find the RING chunk
		between RECORDER's writes of the two (a test reader did once in 2 hours, as RECORDER's pointer passed the
		ring's end: Dell Pro Tower Plus, 15 December 2026); Point() then moves the other."""
		assert len(raw) % self.block == 0 and len(raw) <= self.size
		at = self.written % self.size
		first = min(len(raw), self.size - at)
		with open(self.path, "r+b") as f:
			f.seek(OFFSET + at)
			f.write(raw[:first])
			if first < len(raw):
				f.seek(OFFSET)
				f.write(raw[first:])
			self.before = self.written
			self.written += len(raw)
			self.Point(f, torn)

	def Point(self, f=None, torn=None):
		# The data chunk's size, and TIME and RING right after the samples (they move along in the first lap)
		if f is None:
			with open(self.path, "r+b") as f:
				return self.Point(f, torn)
		have = min(self.written, self.size)
		last, loop = self.written % self.size, self.written // self.size
		if torn == "last":
			loop = self.before // self.size
		elif torn == "loop":
			last = self.before % self.size
		else:
			assert torn is None, torn
		ring = RingChunk(last, loop, self.size)
		f.seek(4)
		f.write(struct.pack("<I", 4 + 24 + 8 + have + len(TIME) + len(ring)))
		f.seek(OFFSET - 4)
		f.write(struct.pack("<I", have))
		f.seek(OFFSET + have)
		f.write(TIME + ring)
		f.flush()
