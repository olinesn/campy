"""
The frames a camera loses before they reach campy, counted as it records: the
FLIR (flir.py) and Basler (basler.py) modules' counts, by each camera's own
frame number and by the frames that arrived damaged.
"""

import time

from campy.utils.utils import Say

# An incomplete frame is said at most this often, with the count so far (as
# unicam.DropFrame says the frames it drops)
INCOMPLETE_REPORT_SEC = 5

# A counter that steps back is taken to have wrapped when that makes it a step of this many frames or fewer; otherwise it
# started over
WRAP_WITHIN = 1000


class FrameCount:
	"""
	What a camera loses before its frames reach campy: the frames its own
	number (FLIR's FrameID, Basler's block ID) skipped, and the incomplete
	frames its GrabFrame left out.
	"""

	def __init__(self, name):
		self.name = name
		self.frameID = None # the last frame's number: None before the first, or after one it could not read
		self.counted = False # the number has stepped forward once, so lost counts something
		self.lost = 0 # frames the number skipped
		self.incomplete = 0 # incomplete frames left out
		self.reported = float("-inf") # when they were last said

	def Step(self, frameID, wrapsAt=None):
		"""
		Each frame GrabFrame returns, by the camera's own number for it, or
		None when it could not be read. The number goes up by 1 from one frame
		the camera makes to the next, so a bigger step is frames that never
		reached campy. A step back, or none, is the number starting over (a
		counter that was reset), not frames lost: counting goes on from there.
		A frame whose number cannot be read breaks the count, so nothing is
		counted across it. A number that never steps forward (a camera that
		sends none, read as 0) counts nothing, and leaves counted False.
		wrapsAt: the highest number, on a camera whose next one after it is 1;
		frames skipped across the wrap are then counted too.
		"""
		if frameID is not None and self.frameID is not None:
			step = frameID - self.frameID
			if step < 0 and wrapsAt is not None and self.frameID <= wrapsAt and step + wrapsAt <= WRAP_WITHIN:
				step += wrapsAt
			if step > 0:
				self.lost += step - 1
				self.counted = True
		self.frameID = frameID

	def Incomplete(self, why, frameNumber):
		# An incomplete frame left out: counted, and said at most every
		# INCOMPLETE_REPORT_SEC. Said for every one, a camera on a failing USB
		# link printed a line per frame.
		self.incomplete += 1
		now = time.perf_counter()
		if now - self.reported >= INCOMPLETE_REPORT_SEC:
			self.reported = now
			Say("{}: a frame arrived incomplete ({}). Left out {} incomplete frames so far (latest: "
				"after frame {}).".format(self.name, why, self.incomplete, frameNumber))
