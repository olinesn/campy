"""
A simulated rig on the lab clock, for the lab-clock tests: a board whose crystal runs off lab time (TAI) by a few
ppm and wanders a little, the box's Pi stamping its sync line (route a) and the board stamping a PPS on whole lab
seconds (route b). All simulated time: nothing here waits.
"""

import json, os

import numpy as np

from campy import configurator, syncmatch
from campy.iobox import clockfile
from campy.trigger import arduino, trigger

# 2026-12-20 17:00:00 TAI, ns since 1970-01-01 TAI: a lab time of the size the files hold (~1.8e18 ns)
DAY_NS = 86_400 * 1_000_000_000
LAB0_NS = 20_807 * DAY_NS + 17 * 3_600 * 1_000_000_000


def RealSyncJson(folder, seed=123456789, fps=60, pin=7):
	"""sync.json as campy-acquire writes it (trigger.SaveStart, with arduino.SyncRecord's settings), read back."""
	os.makedirs(str(folder), exist_ok=True)
	params = dict(videoFolder=str(folder), startArduino=True, triggerController="arduino", syncPin=pin,
		syncSeed=seed)
	sync = configurator.SyncSettings(params)
	trigger.SaveStart(params, ready=[], missing={}, startedNs=1_000, sync=arduino.SyncRecord(sync, fps))
	with open(os.path.join(str(folder), "sync.json")) as f:
		return json.load(f)


class Board:
	"""
	A board's clock on lab time: board us 0 (the recording's time 0) is lab ns lab0_ns; it runs ppm fast and
	wanders by wander_ns (a slow sine, period wander_s), as a crystal warming up does.
	"""

	def __init__(self, lab0_ns=LAB0_NS, ppm=12.0, wander_ns=3000.0, wander_s=900.0):
		self.lab0_ns, self.ppm, self.wander_ns, self.wander_s = int(lab0_ns), float(ppm), float(wander_ns), wander_s

	def Lab(self, board_us):
		"""True lab ns of each board us (int64)."""
		b = np.asarray(board_us, np.float64)
		off = b * 1e3 * (self.ppm * 1e-6) + self.wander_ns * np.sin(2 * np.pi * b / 1e6 / self.wander_s)
		return self.lab0_ns + np.asarray(board_us, np.int64) * 1000 + np.rint(off).astype(np.int64)

	def Board(self, lab_ns):
		"""The board us (float) at each lab ns, by a few rounds of Newton's method."""
		lab = np.asarray(lab_ns, np.int64)
		b = (lab - self.lab0_ns).astype(np.float64) / 1e3
		for _ in range(4):
			b -= (self.Lab(np.rint(b)) - lab).astype(np.float64) / 1e3 / (1 + self.ppm * 1e-6)
		return b

	def SyncRises(self, sync, seconds):
		"""The sync line's rises, board us, where the board made them."""
		up, _ = syncmatch.SyncEdges(sync, seconds * 1e6)
		return up

	def PiStamps(self, sync, seconds, delay_ns=2500, jitter_ns=800, outliers=(), drop=(), seed=1):
		"""
		Route a: the Pi's CLOCK_REALTIME stamps (UTC ns) of the sync line's rises, delay_ns late with jitter_ns sd,
		these rises late by outliers' ns ({index: ns}), and the rises in drop (a slice or index array) never stamped.
		"""
		rng = np.random.default_rng(seed)
		up = self.SyncRises(sync, seconds)
		late = delay_ns + np.rint(rng.normal(0, jitter_ns, len(up))).astype(np.int64)
		for i, ns in dict(outliers).items():
			late[i] += ns
		keep = np.ones(len(up), bool)
		for d in drop:
			keep[d] = False
		tai = self.Lab(up) + late
		return (tai - clockfile.TAI_OFFSET_S * 1_000_000_000)[keep], up[keep]

	def Pps(self, seconds, latency_ns=3_000_000, t0_board_us=0):
		"""Route b: the board's stamps (its own counter, from t0_board_us) of each whole lab second's PPS, and the
		Pi's TAI when it heard of each (latency_ns later)."""
		first = -(-self.lab0_ns // 1_000_000_000)
		last = (self.lab0_ns + int(seconds * 1e9)) // 1_000_000_000
		secs = np.arange(first, last + 1, dtype=np.int64)
		board = self.Board(secs * 1_000_000_000)
		stamp = np.floor(board).astype(np.int64) + int(t0_board_us) # the board's 1 us tick
		return stamp, secs * 1_000_000_000 + latency_ns
