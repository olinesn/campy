"""
iobox-clock.json: the rig I/O box's board time on lab time, for one recording.

Lab time is TAI as PTP counts it: whole nanoseconds since 1970-01-01 00:00:00 TAI, with no leap seconds (37 s ahead
of UTC since 2017). The box's board (a Nano ESP32 running campy_outputs) makes every edge of the rig, the camera
triggers and the random-gap sync line, on its own crystal. The box's Pi follows the lab's PTP grandmaster, and fits
the board's time to lab time by one of two routes (the lab clock's design, bench test B4 picks one):

  a  "Pi stamps": the Pi's kernel stamps each rise of the board's sync line (gpiod line events on CLOCK_REALTIME;
     the kernel cannot stamp GPIO on TAI), converted to TAI with the kernel's TAI offset, with the stamp's measured
     delay subtracted. campy-syncmatch's matching names the planned pulse behind each stamp, so its board time.
  b  "PPS capture": an ESP32-P4 on the PTP network puts out a pulse on every whole lab second into box input IN 7
     ("PPS"); the board stamps each rise on its 1 us timer, and the Pi names which lab second it was.

Either way: lab ns = a + b x board us, one line per 30 s of board time (segments), with outliers rejected and
counted, never fitted across a gap (stamps missing for longer than a few edges, or the box's time source in
holdover): a gap is named, and campy-labsync calls what falls in it "not verified". The board's crystal runs steadily,
so the lines must agree where they meet, and across a gap: where they don't, the clock that stamped the edges stepped (an
NTP step, someone's `date`, a grandmaster that came back on another time), and one side of the step is on the wrong time
with nothing here to say which. Then nothing on that fit is verified (Steps).

The box's daemon (iobox-d) writes the file through Write here, and campy-labsync reads it through Read, so both
share one implementation. Write refuses unless the kernel's TAI offset is 37 s and marked valid (ptp4l's
currentUtcOffsetValid): a box whose offset is unset would stamp UTC and call it lab time, 37 s off.

The file (strict JSON; every lab time and board time is a whole number: read them as 64-bit integers, which a
JavaScript reader must do with BigInt, since a double holds whole numbers only to 2^53):

  format          "iobox-clock/1"
  timebase        "TAI ns since 1970-01-01 00:00:00 TAI"
  box             the box's name (its iobox.toml)
  written_tai_ns  when it was written, on the Pi's TAI clock
  writer          {"module", "campy": campy's version}
  recording       {"sync_seed", "t0_board_us", "folder"}: which recording's board time this is (board us are from
                  that recording's time 0, as its sync.json and campy-syncmatch count them). t0_board_us, time 0 on
                  the board's own counter (camgo's answer), is always there: it tells recordings apart, where a rig
                  uses one sync seed for many. sync_seed is null only for a recording with no sync line, which only
                  route b can fit. campy-labsync takes the file only when both are its sync.json's
  tai_offset      {"seconds": 37, "valid": true, "source"}: the kernel's TAI offset when written
  time_source     {"kind": "ptp" | "ntp" | "none", ...}: the Pi's time source and its state (the daemon's own keys:
                  grandmaster, port state, offsets, ...)
  holdover        [{"from_tai_ns", "to_tai_ns", "state", "source"}]: windows when the Pi's own time source was not
                  locked (route a's: ptp4l not locked, or phc2sys's offset past 1 us)
  route           "a" or "b": the fit readers use
  fits            {"a": <fit>, "b": <fit>}: one or both (with both, bench test B4 compares them on one run)

A fit:

  route           "a" or "b"
  inputs          what it was fitted from: {"kind": "sync tap" | "pps", "line", "edges"; route a: "stamp_clock",
                  "matched", "unmatched"; route b: "pps_offset_ns", "misnamed"; and the daemon's own keys, e.g.
                  "load"}
  stamp_delay_ns  route a: {"subtracted", "source"}: how late the kernel stamps an edge, subtracted from every
                  stamp (bench test B4 measures it); null for route b
  segment_s       30
  segments        [{"from_board_us", "to_board_us", "board0_us", "lab0_ns", "ns_per_us", "n", "rejected",
                  "residual_rms_ns", "residual_max_ns", "residual_local_ns" (how far the line is from the edges around
                  it, at its worst: LocalOffset), "residual_step_ns" (the size of the one step inside it that would
                  best explain its residuals: StepInside; for a stretch's first and last, also of one beside their
                  join: StepBeside)}]: lab ns = lab0_ns + ns_per_us x (board us - board0_us)
                  from from_board_us to to_board_us; the segments of one stretch between gaps meet end to end
  gaps            [{"from_board_us", "to_board_us", "from_tai_ns", "to_tai_ns", "why", "verified": false}]: between
                  two stretches of the fit (what falls in one is bridged, not verified), or before or after every
                  stretch (no lab time)
  steps           [{"at_board_us", "step_ns", "limit_ns", "where"}]: where the fit's lines disagree by more than an
                  honest clock explains (Steps; step_ns null where that can't be told): for the box to warn of when it
                  writes the file. A reader works it out from the segments again (ClockFile), so a file without this key
                  is checked too
  residuals       {"n", "rms_ns", "p99_ns", "max_ns"} over every edge kept
  rejected        {"count", "edges": [{"board_us", "tai_ns", "residual_ns", "why"}]} (the first 1000)
  holdover        [{"from_tai_ns", "to_tai_ns", "state", "source"}]: the windows this fit was given and cut at, with
                  where each came from (route b's: the ESP32-P4's lock, as the Pi sees it on its own IN 7 tap)
  problem         null, or why there is no fit at all

When the box can't write the file (Write refuses: the TAI offset is not 37 s and valid), it writes a refused note
instead, iobox-clock.refused.json, in the same format (WriteRefused), so campy-labsync can say why there is no
clock file. Its keys: format, timebase, box, written_tai_ns (null: TAI is the thing in doubt), writer, recording,
time_source, and

  refused         {"reason", "tai_offset_s", "tai_offset_valid", "at_realtime_ns" (the Pi's CLOCK_REALTIME, UTC,
                  when refused), "raw_stamps" (where the box keeps the raw stamps, so the fit can be redone)}

The box hands either file to campy as text (Text), and campy saves it in the recording's folder (Save), under the
name its contents call for.

Needs numpy, campy/strictjson.py (every JSON file campy writes goes through it), and campy/syncmatch.py for route
a's matching; nothing else of campy.
"""

import os, time

import numpy as np

from campy import strictjson

FORMAT = "iobox-clock/1"
FILE = "iobox-clock.json"
REFUSED_FILE = "iobox-clock.refused.json"
TIMEBASE = "TAI ns since 1970-01-01 00:00:00 TAI"
# The kernel's TAI offset the writer requires. It changes only with a leap second (IERS Bulletin C announces each
# months ahead; none is announced as of December 2026): change it here then, with the box's image
TAI_OFFSET_S = 37
SEGMENT_S = 30.0
REACH_S = 2.0 # a board time this close before the fit's first edge or after its last is on its line (never in a gap)
REJECT_SD = 6.0 # an edge further from its line than this many robust sd (and the floor) is rejected
REJECTED_KEPT = 1000 # rejected edges listed in the file (all are counted)
# Route a: a stretch with stamps missing this long is a gap (campy's sync gaps are at most 1 s, so 4 in a row);
# route b: 3 PPS in a row
GAP_S = {"a": 5.0, "b": 3.5}
# The least an edge may sit from its line before it can be rejected: route a's stamps scatter by ~10 us under load
# (B4's bar is 50 us at most); route b's are the board's own, to its 1 us tick (B4's bar: 5 us at most)
REJECT_FLOOR_NS = {"a": 50_000, "b": 5_000}
MIN_EDGES = 5 # edges a stretch needs for a fit
STEP_EDGES = 3 # StepInside: the edges a step needs on either side of it, in its piece. With 2, one late edge near an
# end looks like a step: a fifth of them did, in simulation, by enough to fail the cameras
STEP_BESIDE = 8 # and the edges, about 5 s of the sync line, that a stretch's first or last piece borrows from the one beside
# it to look for a step (StepBeside): on its own it can't show one that only two of its edges are before, or after
LOCAL_EDGES = 5 # LocalOffset: the edges, about 3 s of the sync line, whose median says how far a line is from them there
# Two lines of a fit further apart than this where they should agree are a step in the clock (Steps): half the cameras'
# 20 us target, or this many standard errors of their difference if that is more, plus what the board's crystal can do. In
# simulated 2-hour recordings of honest clocks (stamps scattered by 0.8 to 15 us, 1% of them late, bursts of load) lines
# came to 7.6 standard errors apart at most (27 December 2026)
STEP_FLOOR_NS = 10_000
STEP_SD = 8.0
# How the crystal's rate may change, honestly (judged from how its temperature may change, not measured on a board): how
# fast, and how far in all; and how far there and back, unseen between two lines, after how many s of them
CRYSTAL_PPM_S, CRYSTAL_RANGE_PPM = 0.05, 3.0
CRYSTAL_WANDER_PPM, CRYSTAL_WANDER_S = 1.0, 100.0
BENT = 3.0 # a piece whose residuals are this many times the median piece's isn't one line: a step may be inside it
ROUTES = ("a", "b")
SOURCES = ("ptp", "ntp", "none")
# The Pi's time sources that a fit can be verified on. Route a's lab times are the Pi's own clock, so only PTP will do; route
# b's are the PPS source's, and the Pi only names the second, which NTP does well within the half second it needs
LAB_SOURCES = {"a": ("ptp",), "b": ("ptp", "ntp")}
NONE_NS = np.iinfo(np.int64).min # lab ns where there is none (status "none")


class ClockFileError(Exception):
	pass


# ------------------------------------------------------------------ TAI

def CheckTaiOffset(tai_offset_s, valid):
	"""Refuses (ClockFileError) unless every offset is 37 s and valid is True: else the stamps are UTC, not TAI."""
	offsets = np.atleast_1d(np.asarray(tai_offset_s))
	if valid is not True:
		raise ClockFileError("the kernel's TAI offset is not marked valid (ptp4l's currentUtcOffsetValid is not "
			"set): no iobox-clock.json, since its times could be UTC, {} s off lab time".format(TAI_OFFSET_S))
	if not len(offsets) or not np.all(offsets == TAI_OFFSET_S):
		bad = sorted(set(int(x) for x in offsets if x != TAI_OFFSET_S)) or ["none"]
		raise ClockFileError("the kernel's TAI offset is {} s, not {} s: no iobox-clock.json, since its times would "
			"be off lab time by that difference (is phc2sys running with -w, so it sets the offset from ptp4l's?)"
			.format(", ".join(str(b) for b in bad), TAI_OFFSET_S))


def TaiFromRealtime(realtime_ns, tai_offset_s):
	"""CLOCK_REALTIME stamps (UTC ns) on TAI: + the kernel's TAI offset, read for each stamp (a leap second)."""
	return np.asarray(realtime_ns, np.int64) + np.asarray(tai_offset_s, np.int64) * 1_000_000_000


# ------------------------------------------------------------------ the fit

def _Stats(r):
	r = np.abs(np.asarray(r, np.float64))
	if not len(r):
		return {"n": 0, "rms_ns": None, "p99_ns": None, "max_ns": None}
	return {"n": int(len(r)), "rms_ns": round(float(np.sqrt(np.mean(r ** 2))), 1),
		"p99_ns": round(float(np.percentile(r, 99)), 1), "max_ns": round(float(r.max()), 1)}


def LocalOffset(residuals):
	"""
	How far a line is from the edges around each edge: per edge, the median residual of the LOCAL_EDGES around it, and of
	the first or last 3 for the two at either end (two edges off there are half a stretch of LOCAL_EDGES or less). A line
	bent by a jump in the clock is off by this much there, and so is every time read from it. One edge that came late on its
	own hardly moves it, nor the line.
	"""
	r = np.asarray(residuals, np.float64)
	if len(r) <= 3:
		return np.full(len(r), np.median(r) if len(r) else 0.0)
	out = np.empty(len(r))
	out[:2], out[-2:] = np.median(r[:3]), np.median(r[-3:])
	if len(r) >= LOCAL_EDGES:
		out[2:-2] = np.median(np.lib.stride_tricks.sliding_window_view(r, LOCAL_EDGES), axis=1)
	return out


def StepInside(board_us, residuals):
	"""
	The size, ns, of the one step in the clock that would best explain a line's residuals (from a least-squares line
	through these edges, in time order): of a line and a step fitted together, at the place that leaves the least, with
	STEP_EDGES edges or more on either side. A line drawn through a step bends to it, so it is off its own edges by only
	about half the step (LocalOffset), while everything on one side of the step is off lab time by the whole. 0 for too
	few edges.
	"""
	x, r = np.asarray(board_us, np.float64), np.asarray(residuals, np.float64)
	n = len(x)
	if n < 2 * STEP_EDGES or x[-1] <= x[0]:
		return 0.0
	x = x - x.mean()
	first = np.arange(STEP_EDGES, n - STEP_EDGES + 1) # the first edge after the step
	after = n - first
	# The part of "1 after the step, 0 before" that no line explains: its square, and its product with the residuals
	own = after * (1 - after / n) - np.cumsum(x[::-1])[after - 1] ** 2 / (x @ x)
	with_r = np.cumsum(r[::-1])[after - 1]
	best = np.argmax(with_r ** 2 / own)
	return float(abs(with_r[best] / own[best]))


def StepBeside(pieces, last):
	"""
	StepInside for a stretch's last piece (or, last False, its first), with the STEP_BESIDE nearest edges of the piece beside
	it. pieces: each one's kept edges, (board us, lab ns). A step just past the join leaves an edge or two of the piece on
	its far side: too few to tell it from a late edge there, but not with those before the join.
	"""
	(x0, y0), (x1, y1) = pieces[-2:] if last else pieces[:2]
	x, y = (np.r_[a[-STEP_BESIDE:], b] if last else np.r_[a, b[:STEP_BESIDE]] for a, b in ((x0, x1), (y0, y1)))
	x = (x - x[0]).astype(np.float64)
	y = (y - y[0]).astype(np.float64) - 1000 * x # what is left is small enough for a float
	x -= x.mean()
	slope, middle = np.polyfit(x, y, 1)
	return StepInside(x, y - (middle + slope * x))


def PiecesOff(fit):
	"""
	How far off lab time each piece of a fit may be, ns: (per segment) its line's worst offset from its own edges
	(residual_local_ns; residual_max_ns, never less, in a file from before it), or how far apart the lines on either side
	are, if that is more: neighbours where they meet, and the two beside a piece in its middle, which a clock that steps
	and stays leaves the whole step apart. What two neighbours are apart by is put down to the less clean one. A piece with
	no neighbour on one side (the fit's first and last, and those beside a gap) has no two lines around it to compare: there
	the step its own residuals would show counts (residual_step_ns: StepInside, StepBeside; not in a file from before it). Steps calls
	only what no honest clock explains a step; this is for grading, against a target that can be smaller.
	"""
	segs = fit.get("segments") or []
	own = [s.get("residual_local_ns", s.get("residual_max_ns")) for s in segs]
	own = np.array([0.0 if o is None else float(o) for o in own])
	out = own.copy()

	def Apart(a, b, at):
		ya, yb = (float(s["ns_per_us"]) * (at - int(s["board0_us"])) for s in (a, b))
		return abs(int(b["lab0_ns"]) - int(a["lab0_ns"]) + yb - ya)
	meets = [int(a["to_board_us"]) == int(b["from_board_us"]) for a, b in zip(segs, segs[1:])]
	for i, touching in enumerate(meets):
		if touching:
			worse = i if own[i] >= own[i + 1] else i + 1
			out[worse] = max(out[worse], Apart(segs[i], segs[i + 1], int(segs[i]["to_board_us"])))
			if i + 1 < len(meets) and meets[i + 1]:
				mid = (int(segs[i + 1]["from_board_us"]) + int(segs[i + 1]["to_board_us"])) // 2
				out[i + 1] = max(out[i + 1], Apart(segs[i], segs[i + 2], mid))
	for i, s in enumerate(segs):
		if not (0 < i < len(segs) - 1 and meets[i - 1] and meets[i]):
			out[i] = max(out[i], float(s.get("residual_step_ns") or 0.0))
	return out


def _Line(x, y, floor_ns):
	"""
	A robust least-squares line y = a + b x through (x, y) (floats, small: relative to an origin): rejects edges
	further than REJECT_SD robust sd and floor_ns, up to three rounds. (a, b, kept mask).
	"""
	keep = np.ones(len(x), bool)
	for _ in range(4):
		if keep.sum() < 2:
			break
		xm = x[keep].mean()
		b, a = np.polyfit(x[keep] - xm, y[keep], 1)
		a -= b * xm
		r = y - (a + b * x)
		sd = 1.4826 * np.median(np.abs(r[keep] - np.median(r[keep])))
		new = np.abs(r) <= max(floor_ns, REJECT_SD * sd)
		if np.array_equal(new, keep):
			break
		keep = new
	if keep.sum() >= 2:
		xm = x[keep].mean()
		b, a = np.polyfit(x[keep] - xm, y[keep], 1)
		a -= b * xm
	return float(a), float(b), keep


def _InHoldover(tai_ns, holdover):
	inside = np.zeros(len(tai_ns), bool)
	for w in holdover:
		inside |= (tai_ns >= int(w["from_tai_ns"])) & (tai_ns <= int(w["to_tai_ns"]))
	return inside


def CheckHoldover(holdover):
	out = []
	for w in holdover or ():
		if not isinstance(w, dict) or "from_tai_ns" not in w or "to_tai_ns" not in w:
			raise ClockFileError("a holdover window needs from_tai_ns and to_tai_ns: {!r}".format(w))
		if int(w["to_tai_ns"]) < int(w["from_tai_ns"]):
			raise ClockFileError("a holdover window ends before it starts: {!r}".format(w))
		out.append(dict(w, from_tai_ns=int(w["from_tai_ns"]), to_tai_ns=int(w["to_tai_ns"]),
			state=str(w.get("state", "holdover")), source=None if w.get("source") is None else str(w["source"])))
	return sorted(out, key=lambda w: w["from_tai_ns"])


def FitEdges(board_us, lab_ns, route, holdover=(), segment_s=SEGMENT_S, gap_s=None, reject_floor_ns=None,
		min_edges=MIN_EDGES, why=None):
	"""
	The fit of lab ns on board us through edges (board us, lab ns) whose lab times are already lab time: every
	stretch between gaps cut into segment_s pieces of board time, a robust line through each. An edge in a holdover
	window is left out, and the window cuts the stretch. why: per edge, a reason it was left out before the fit
	(e.g. "misnamed"), or None. Returns the fit's dict, without inputs and stamp_delay_ns.
	"""
	if route not in ROUTES:
		raise ClockFileError("route {!r}: a or b".format(route))
	gap_us = (GAP_S[route] if gap_s is None else float(gap_s)) * 1e6
	floor = REJECT_FLOOR_NS[route] if reject_floor_ns is None else float(reject_floor_ns)
	board = np.asarray(board_us, np.int64)
	lab = np.asarray(lab_ns, np.int64)
	if board.shape != lab.shape:
		raise ClockFileError("board times and lab times differ in number")
	order = np.argsort(board, kind="stable")
	board, lab = board[order], lab[order]
	pre = [None] * len(board) if why is None else [why[i] for i in order]
	out = np.array([w is not None for w in pre], bool)
	holdover = CheckHoldover(holdover)
	held = _InHoldover(lab, holdover)
	rejected = [dict(board_us=int(board[i]), tai_ns=int(lab[i]), residual_ns=None, why=str(pre[i]))
		for i in np.flatnonzero(out)]
	use = ~out & ~held
	b_use, l_use = board[use], lab[use]
	# Stretches: cut where edges are missing for gap_us, and at every holdover window
	cut = np.flatnonzero(np.diff(b_use) > gap_us) + 1
	cuts = set(int(c) for c in cut)
	for w in holdover:
		k = int(np.searchsorted(l_use, w["from_tai_ns"]))
		if 0 < k < len(l_use):
			cuts.add(k)
	bounds = [0] + sorted(cuts) + [len(b_use)]
	stretches = [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1) if bounds[i + 1] > bounds[i]]
	segments, gaps, kept_res = [], [], []
	fitted = [] # (first edge, last edge) of each stretch that has a fit
	for lo, hi in stretches:
		x_all, y_all = b_use[lo:hi], l_use[lo:hi]
		if hi - lo < min_edges:
			for b, t in zip(x_all, y_all):
				rejected.append(dict(board_us=int(b), tai_ns=int(t), residual_ns=None,
					why="in a stretch of {} edges, too few for a fit".format(hi - lo)))
			continue
		start = int(x_all[0])
		piece = np.floor((x_all - start) / (segment_s * 1e6)).astype(np.int64)
		# A last piece with too few edges, or under a third of a segment, joins the one before
		last = piece.max()
		if last > 0 and ((piece == last).sum() < min_edges or x_all[-1] - (start + last * segment_s * 1e6) <
				segment_s * 1e6 / 3):
			piece[piece == last] = last - 1
		seg_here, pieces = [], []
		for p in np.unique(piece):
			inside = piece == p
			x, y = x_all[inside], y_all[inside]
			x0, y0 = int(x[0]), int(y[0])
			a, b, keep = _Line((x - x0).astype(np.float64), (y - y0).astype(np.float64), floor)
			res = (y - y0) - (a + b * (x - x0))
			for bx, ty, r in zip(x[~keep], y[~keep], res[~keep]):
				rejected.append(dict(board_us=int(bx), tai_ns=int(ty), residual_ns=round(float(r), 1),
					why="{:.1f} us from its segment's line".format(r / 1e3)))
			kept_res.append(res[keep])
			pieces.append((x[keep], y[keep]))
			board0 = int(np.round(x[keep].mean())) if keep.any() else x0
			lab0 = y0 + int(np.round(a + b * (board0 - x0)))
			seg_here.append(dict(from_board_us=int(start + p * segment_s * 1e6), to_board_us=None, board0_us=board0,
				lab0_ns=lab0, ns_per_us=b, n=int(keep.sum()), rejected=int((~keep).sum()),
				residual_rms_ns=round(float(np.sqrt(np.mean(res[keep] ** 2))), 1) if keep.any() else None,
				residual_max_ns=round(float(np.abs(res[keep]).max()), 1) if keep.any() else None,
				# Of the rejected ones too: several in a row are the clock on another time there, not late stamps
				residual_local_ns=round(float(np.abs(LocalOffset(res)).max()), 1) if keep.any() else None,
				residual_step_ns=round(StepInside(x[keep], res[keep]), 1) if keep.any() else None))
		if len(pieces) > 1 and all(len(x) for x, _ in pieces[:2] + pieces[-2:]):
			for i in (0, -1): # the ends of the stretch: PiecesOff has two lines around each of the others
				seg_here[i]["residual_step_ns"] = round(max(seg_here[i]["residual_step_ns"], StepBeside(pieces, i == -1)), 1)
		seg_here[0]["from_board_us"] = int(x_all[0])
		for s, nxt in zip(seg_here, seg_here[1:]):
			s["to_board_us"] = nxt["from_board_us"]
		seg_here[-1]["to_board_us"] = int(x_all[-1])
		segments += seg_here
		fitted.append((int(x_all[0]), int(x_all[-1]), int(y_all[0]), int(y_all[-1])))
	# The gaps between stretches with a fit, each with its reason
	for (b0, b1, t0, t1), (c0, c1, u0, u1) in zip(fitted, fitted[1:]):
		inside = [w for w in holdover if w["to_tai_ns"] >= t1 and w["from_tai_ns"] <= u0]
		reason = ("the time source in {} from {} to {} TAI ns".format(inside[0]["state"], inside[0]["from_tai_ns"],
			inside[0]["to_tai_ns"]) if inside else "no edges for {:.1f} s".format((c0 - b1) / 1e6))
		gaps.append(dict(from_board_us=b1, to_board_us=c0, from_tai_ns=t1, to_tai_ns=u0, why=reason, verified=False))
	res = np.concatenate(kept_res) if kept_res else np.zeros(0)
	problem = None
	if not segments:
		problem = ("no edges" if not len(board) else "no stretch of {} edges or more outside holdover".format(min_edges))
	return dict(route=route, segment_s=float(segment_s), segments=segments, gaps=gaps,
		steps=Steps(dict(segments=segments)), residuals=_Stats(res),
		rejected=dict(count=len(rejected), edges=sorted(rejected, key=lambda r: r["board_us"])[:REJECTED_KEPT]),
		holdover=holdover, problem=problem)


def Steps(fit):
	"""
	Where a fit's lines disagree by more than an honest clock explains, from its segments alone: [{"at_board_us" (about
	where), "step_ns" (the later line less the earlier; None when the step is inside a piece with nothing sound on one
	side of it, whose own bent line can't say), "limit_ns", "where"}], none for a sound fit.

	A step within about 2 s of where two pieces meet leaves each a clean line of its own, so neighbours are compared
	there. A step inside a piece bends that piece's line, and swells the scatter that says how sure it is, so each piece is
	compared with the second and third after it as well, and with the next one that isn't bent. The same goes across a
	gap, which the board's crystal ran on through. Two lines are compared in the middle between them, where a steady
	change of rate cancels, and at each one's own centre, since the slope of a stretch of a few seconds says little further
	off.

	Not seen: a clock that steps and is back within a piece or two; often, a step in the fit's first or last piece away from
	its join; one smaller than the limit (about 30 us in a good fit, 0.5 ms across a gap of 5 minutes, 2 ms across half an
	hour); and a clock dragged at up to about 3 ppm, as a crystal changing its rate would look.
	"""
	segs = [dict(s, rms=float(s.get("residual_rms_ns") or 0.0), n=int(s.get("n") or 0)) for s in fit.get("segments") or ()]
	typical = float(np.median([s["rms"] for s in segs])) if segs else 0.0
	bent = [s["rms"] > BENT * typical or s["n"] < MIN_EDGES for s in segs]
	ppm = 1e-3 # in ns per us

	def At(s, x): # the line at board time x, ns from its own lab0_ns; and its variance there, its edges spread evenly
		n = max(s["n"], 1)
		sd = max(s["rms"] * np.sqrt(n / max(n - 2, 1)), typical)
		off, length = x - int(s["board0_us"]), max(int(s["to_board_us"]) - int(s["from_board_us"]), 1)
		return float(s["ns_per_us"]) * off, sd ** 2 * (1 + 12 * (off / length) ** 2) / n

	def Compare(i, j):
		a, b = segs[i], segs[j]
		end, start, ca, cb = (int(x) for x in (a["to_board_us"], b["from_board_us"], a["board0_us"], b["board0_us"]))
		between, reach = start - end, cb - ca
		# What the crystal explains, ns: in the middle, and carrying one line all the way to the other's edges
		middle = max(CRYSTAL_PPM_S * ppm / 1e6 * max(end - ca, cb - start) ** 2 / 2, between / 2 * (abs(float(b["ns_per_us"]) -
			float(a["ns_per_us"])) + ppm * CRYSTAL_WANDER_PPM * min(1, between / 1e6 / CRYSTAL_WANDER_S)))
		far = ppm * reach * min(CRYSTAL_RANGE_PPM, CRYSTAL_PPM_S * reach / 1e6 / 2)
		found = []
		for x, crystal in [((end + start) // 2, middle)] + ([(ca, far), (cb, far)] if between else []):
			(ya, va), (yb, vb) = At(a, x), At(b, x)
			d = int(b["lab0_ns"]) - int(a["lab0_ns"]) + yb - ya
			limit = max(STEP_FLOOR_NS, STEP_SD * float(np.sqrt(va + vb))) + crystal
			if abs(d) > limit:
				found.append((abs(d) / limit, d, limit))
		if found:
			ratio, d, limit = max(found)
			gap = any(int(p["to_board_us"]) != int(q["from_board_us"]) for p, q in zip(segs[i:j], segs[i + 1:j + 1]))
			step = dict(at_board_us=(end + start) // 2, step_ns=round(d, 1), limit_ns=round(limit, 1), where="across a gap" if
				gap else "where two pieces meet" if j == i + 1 else "inside a piece" if j == i + 2 else "within {} pieces".format(
				j - i - 1))
			crooked = [s for s, is_bent in ((a, bent[i]), (b, bent[j])) if is_bent]
			if crooked: # its line is no measure of the step, least of all carried far from it: the step is inside it
				step.update(at_board_us=(int(crooked[0]["from_board_us"]) + int(crooked[0]["to_board_us"])) // 2, step_ns=None,
					where="inside a piece")
			apart.append((bool(crooked), -ratio, ca, cb, step))

	apart, out = [], []
	for i in range(len(segs)):
		sound = next((j for j in range(i + 1, len(segs)) if not bent[j]), i) # the next piece that isn't bent
		for j in sorted({i + 1, i + 2, i + 3, sound} - {i}):
			if j < len(segs):
				Compare(i, j)
	# One step sets every two lines on either side of it apart: the sharpest comparison of two sound ones names it
	for _, _, lo, hi, step in sorted(apart, key=lambda c: c[:4]):
		if all(hi <= other_lo or lo >= other_hi for other_lo, other_hi, _ in out):
			out.append((lo, hi, step))
	return [step for _, _, step in sorted(out, key=lambda c: c[0])]


def FitRouteA(sync, realtime_ns, tai_offset_s, stamp_delay_ns, holdover=(), delay_source=None, line=None,
		segment_s=SEGMENT_S, gap_s=None, reject_floor_ns=None, max_rate_error=0.001, extra_inputs=None):
	"""
	Route a: the Pi's kernel stamps of the board's sync line (CLOCK_REALTIME ns, one per rise), on TAI with the
	kernel's TAI offset (s, per stamp or one for all), stamp_delay_ns subtracted from each, matched to the
	recording's sync plan (sync.json's settings, as campy-syncmatch reads them) for each stamp's board time.
	Refuses (ClockFileError) unless the TAI offset is 37 s for every stamp. The fit's dict.
	"""
	from campy import syncmatch
	realtime = np.asarray(realtime_ns, np.int64)
	offset = np.broadcast_to(np.asarray(tai_offset_s), realtime.shape)
	CheckTaiOffset(offset if len(realtime) else [tai_offset_s], True)
	delay = int(round(float(stamp_delay_ns)))
	tai = np.sort(TaiFromRealtime(realtime, offset) - delay)
	inputs = dict(kind="sync tap", line=line, edges=int(len(tai)),
		stamp_clock="CLOCK_REALTIME + the kernel's TAI offset, less the stamp delay", matched=0, unmatched=0,
		sync_seed=sync.get("seed"))
	inputs.update(extra_inputs or {})
	stamp = dict(subtracted=delay, source=delay_source)
	board = np.zeros(0, np.int64)
	lab = np.zeros(0, np.int64)
	problem = None
	if len(tai) > syncmatch.RUN:
		try:
			result = syncmatch.Match((tai - tai[0]) / 1e9, sync, None, max_rate_error)
		except SystemExit as e:
			problem = "the stamps don't match the recording's sync plan: {}".format(e)
		else:
			m = result["pulse"] >= 0
			board = np.asarray(np.round(result["planned_us"][result["pulse"][m]]), np.int64)
			lab = tai[m]
			inputs.update(matched=int(m.sum()), unmatched=int((~m).sum()))
	else:
		problem = "{} stamps: too few to match to the sync plan".format(len(tai))
	fit = FitEdges(board, lab, "a", holdover, segment_s, gap_s, reject_floor_ns)
	fit["problem"] = problem or fit["problem"]
	return dict(fit, inputs=inputs, stamp_delay_ns=stamp)


def FitRouteB(pps_board_us, pi_tai_ns, holdover=(), t0_board_us=0, pps_offset_ns=0, line="IN 7", segment_s=SEGMENT_S,
		gap_s=None, reject_floor_ns=None, extra_inputs=None):
	"""
	Route b: the board's stamps (board us, on its own counter) of a PPS that rises on every whole lab second (+
	pps_offset_ns, if its source puts it off the second), each named by the Pi: pi_tai_ns, the Pi's TAI when it
	heard of the stamp, which only has to be within half a second (it names the second, nothing more). Board us are
	made the recording's (less t0_board_us). The fit's dict.
	"""
	board = np.asarray(pps_board_us, np.int64) - int(t0_board_us)
	named = np.asarray(pi_tai_ns, np.int64)
	if board.shape != named.shape:
		raise ClockFileError("PPS stamps and the Pi's times differ in number")
	offset = int(pps_offset_ns)
	second = np.floor_divide(named - offset + 500_000_000, 1_000_000_000)
	lab = second * 1_000_000_000 + offset
	# Two stamps named the same second: neither can be trusted
	_, first, counts = np.unique(second, return_index=True, return_counts=True)
	twice = np.isin(second, second[first[counts > 1]])
	why = ["named the same lab second as another stamp" if t else None for t in twice]
	fit = FitEdges(board, lab, "b", holdover, segment_s, gap_s, reject_floor_ns, why=why)
	inputs = dict(kind="pps", line=line, edges=int(len(board)), pps_offset_ns=offset, misnamed=int(twice.sum()),
		t0_board_us=int(t0_board_us))
	inputs.update(extra_inputs or {})
	return dict(fit, inputs=inputs, stamp_delay_ns=None)


# ------------------------------------------------------------------ writing

def Record(box, fits, use, tai_offset_s, tai_offset_valid, time_source, recording=None, holdover=(),
		written_tai_ns=None, tai_offset_source="the kernel (adjtimex), set by phc2sys from ptp4l"):
	"""
	The file's contents, checked. Refuses (ClockFileError) unless the TAI offset is 37 s and valid, and recording says
	which recording it is for: t0_board_us always, and sync_seed when there is a route a fit.
	"""
	CheckTaiOffset(tai_offset_s, tai_offset_valid)
	if not isinstance(fits, dict) or not fits or set(fits) - set(ROUTES):
		raise ClockFileError("fits: a dict with route a, b or both")
	for route, fit in fits.items():
		if fit.get("route") != route:
			raise ClockFileError("fits[{!r}] is route {!r}'s fit".format(route, fit.get("route")))
	if use not in fits:
		raise ClockFileError("route {!r} is not among the fits ({})".format(use, ", ".join(sorted(fits))))
	if not isinstance(time_source, dict) or time_source.get("kind") not in SOURCES:
		raise ClockFileError("time_source needs kind: one of {}".format(", ".join(SOURCES)))
	recording = dict(recording or {})
	if recording.get("t0_board_us") is None:
		raise ClockFileError("recording needs t0_board_us, its time 0 on the board's own counter (camgo's answer): that says "
			"which recording the file is for, since rigs can use one sync seed for many")
	if "a" in fits and recording.get("sync_seed") is None:
		raise ClockFileError("recording needs sync_seed: route a's fit was matched to that recording's sync line")
	return dict(format=FORMAT, timebase=TIMEBASE, box=str(box),
		written_tai_ns=int(written_tai_ns) if written_tai_ns is not None else None,
		writer=dict(module=__name__, campy=_CampyVersion()),
		recording=dict(sync_seed=recording.get("sync_seed"), t0_board_us=recording.get("t0_board_us"),
			folder=recording.get("folder")),
		tai_offset=dict(seconds=int(np.asarray(tai_offset_s).flat[0]), valid=True, source=tai_offset_source),
		time_source=time_source, holdover=CheckHoldover(holdover), route=use, fits=fits)


def _CampyVersion():
	try:
		from importlib.metadata import version
		return version("campy")
	except Exception: # noqa: BLE001 (a copy run from its folder, not installed)
		return None


def _Plain(x):
	# numpy's numbers as Python's, and no NaN or infinity (strict JSON)
	if isinstance(x, dict):
		return {str(k): _Plain(v) for k, v in x.items()}
	if isinstance(x, (list, tuple)):
		return [_Plain(v) for v in x]
	if isinstance(x, np.integer):
		return int(x)
	if isinstance(x, (float, np.floating)):
		x = float(x)
		return x if np.isfinite(x) else None
	return x


def Write(path, box, fits, use, tai_offset_s, tai_offset_valid, time_source, recording=None, holdover=(),
		written_tai_ns=None, **more):
	"""
	Writes iobox-clock.json (path: the file, or a folder to put it in), whole at once (a new file renamed over any
	old one; a refused note beside it is removed). Refuses (ClockFileError, and writes nothing) unless the kernel's
	TAI offset is 37 s and valid, and recording says which recording it is for (Record): then the box calls WriteRefused
	with the error's text. The record written.
	"""
	record = _Plain(Record(box, fits, use, tai_offset_s, tai_offset_valid, time_source, recording, holdover,
		written_tai_ns, **more))
	_WriteText(os.path.join(path, FILE) if os.path.isdir(path) else path, Text(record))
	return record


def Text(record):
	"""The file's text for a record (Record's or Refusal's), exactly as Write and WriteRefused write it."""
	return strictjson.dumps(_Plain(record), indent=1) + "\n"


def _WriteText(path, text):
	# Whole at once: a new file renamed over any old one. Then the other one beside it is removed. Stopped in between
	# (killed, or on Windows another program holding that file open), both are left, and Read then takes the note: a
	# withdrawn clock file is never used, and a new one is only once the note is gone (saving it again finishes that).
	# So the note always goes last: were it removed first, a new clock file that can't be put in place would leave the
	# withdrawn one alone
	temp = "{}.{}.partial".format(path, os.getpid())
	with open(temp, "w", encoding="utf-8") as f:
		f.write(text)
	folder, name = os.path.split(path)
	try:
		os.replace(temp, path)
	finally:
		_Remove(temp)
	other = {FILE: REFUSED_FILE, REFUSED_FILE: FILE}.get(name)
	if other:
		_Remove(os.path.join(folder, other))


def _Remove(path):
	if os.path.exists(path):
		os.remove(path)


def Refusal(box, reason, tai_offset_s, tai_offset_valid, at_realtime_ns, raw_stamps, time_source=None,
		recording=None):
	"""The refused note's contents: why the box wrote no iobox-clock.json for a recording."""
	recording = dict(recording or {})
	return dict(format=FORMAT, timebase=TIMEBASE, box=str(box), written_tai_ns=None,
		writer=dict(module=__name__, campy=_CampyVersion()),
		recording=dict(sync_seed=recording.get("sync_seed"), t0_board_us=recording.get("t0_board_us"),
			folder=recording.get("folder")),
		time_source=time_source,
		refused=dict(reason=str(reason), tai_offset_s=None if tai_offset_s is None else int(np.asarray(
			tai_offset_s).flat[0]), tai_offset_valid=bool(tai_offset_valid), at_realtime_ns=int(at_realtime_ns),
			raw_stamps=None if raw_stamps is None else str(raw_stamps)))


def WriteRefused(path, box, reason, tai_offset_s, tai_offset_valid, at_realtime_ns, raw_stamps, time_source=None,
		recording=None):
	"""
	Writes iobox-clock.refused.json (path: the file, or a folder to put it in): what the box writes when Write
	refuses (reason: its ClockFileError's text). The record written.
	"""
	record = _Plain(Refusal(box, reason, tai_offset_s, tai_offset_valid, at_realtime_ns, raw_stamps, time_source,
		recording))
	_WriteText(os.path.join(path, REFUSED_FILE) if os.path.isdir(path) else path, Text(record))
	return record


def Save(folder, text):
	"""
	Saves the text the box handed over (Text's: a clock file or a refused note) in a recording's folder, unchanged,
	as iobox-clock.json or iobox-clock.refused.json as its contents say, and removes the other one if there was
	one. ClockFileError (and nothing saved) if the text isn't either. The path saved.
	"""
	try:
		data = strictjson.loads(text)
	except ValueError as e:
		raise ClockFileError("what the box sent is not JSON ({})".format(e))
	if not isinstance(data, dict) or data.get("format") != FORMAT:
		raise ClockFileError("what the box sent is not an {} file (format {!r})".format(FORMAT,
			data.get("format") if isinstance(data, dict) else None))
	refused = "refused" in data
	if not refused:
		_Check(data, "what the box sent")
	path = os.path.join(folder, REFUSED_FILE if refused else FILE)
	_WriteText(path, text)
	return path


# ------------------------------------------------------------------ reading

class ClockFile:
	"""
	A read iobox-clock.json: Lab(board_us) puts board times (us from the recording's time 0) on lab time through the
	route it names (or route=, either fit). When that fit's lines step apart (Steps, worked out here whatever the file
	says of it), its steps are in .steps, nothing on it is "fit", and .fit's gaps end with one over all of it that says
	why. The same goes for a fit on a time source that isn't lab time (LAB_SOURCES), and, on route a, for what falls in a
	holdover window the file lists but the fit wasn't cut at (.held).
	"""

	def __init__(self, data, path=None, route=None):
		self.data, self.path = data, path
		self.route = route or data["route"]
		if self.route not in data["fits"]:
			raise ClockFileError("{}: no route {} fit in it ({})".format(path, self.route, ", ".join(data["fits"])))
		self.fit = data["fits"][self.route]
		segs = self.fit.get("segments") or []
		self.lo = np.array([s["from_board_us"] for s in segs], np.int64)
		self.hi = np.array([s["to_board_us"] for s in segs], np.int64)
		self.board0 = np.array([s["board0_us"] for s in segs], np.int64)
		self.lab0 = np.array([s["lab0_ns"] for s in segs], np.int64)
		self.slope = np.array([s["ns_per_us"] for s in segs], np.float64)
		self.gaps = list(self.fit.get("gaps") or [])
		self.steps = Steps(self.fit)
		self.unverified = []
		self.held = []
		if self.steps:
			worst = max(self.steps, key=lambda s: abs(s["step_ns"] or 0) / s["limit_ns"])
			size = "" if worst["step_ns"] is None else " by {:+,.1f} us".format(worst["step_ns"] / 1e3)
			self.unverified.append("its clock steps{} near board time {:.1f} s ({}; an "
				"honest clock's lines agree to {:,.1f} us there). One side of the step is on the wrong lab time and nothing says "
				"which, so none of this fit is verified".format(size, worst["at_board_us"] / 1e6, worst["where"],
				worst["limit_ns"] / 1e3))
		source = data.get("time_source")
		kind = source.get("kind") if isinstance(source, dict) else None
		if len(segs) and "time_source" in data and not (isinstance(kind, str) and kind in LAB_SOURCES[self.route]): # a file always has it: Read refuses one without
			self.unverified.append("the box's clock wasn't on lab time: its time source was {}, not PTP, so none of this fit is "
				"verified".format("NTP" if kind == "ntp" else "none" if kind == "none" else ascii(kind)))
		if self.unverified:
			ends = np.array([self.lo[0] - int(REACH_S * 1e6), self.hi[-1] + int(REACH_S * 1e6)])
			tai = self._On(np.array([0, len(segs) - 1]), ends)
			self.gaps.append(dict(from_board_us=int(ends[0]), to_board_us=int(ends[1]), from_tai_ns=int(tai[0]),
				to_tai_ns=int(tai[1]), verified=False, why="; ".join(self.unverified)))
		if len(segs) and self.route == "a": # the file's own windows are route a's: the Pi's lock
			try:
				cut, listed = (CheckHoldover(h) for h in (self.fit.get("holdover"), data.get("holdover")))
				if any(abs(w[k]) >= 2 ** 63 for w in cut + listed for k in ("from_tai_ns", "to_tai_ns")):
					raise ValueError("a time no lab clock reads")
			except (ClockFileError, TypeError, ValueError, OverflowError) as e:
				raise ClockFileError("{}: its holdover windows can't be read, so nothing says when the box's clock was locked "
					"({})".format(path, e))
			cut = {(w["from_tai_ns"], w["to_tai_ns"]) for w in cut}
			for w in listed:
				if (w["from_tai_ns"], w["to_tai_ns"]) not in cut:
					self.held.append(w)
					self.gaps.append(dict(from_board_us=self._Board(w["from_tai_ns"]), to_board_us=self._Board(w["to_tai_ns"]),
						from_tai_ns=w["from_tai_ns"], to_tai_ns=w["to_tai_ns"], verified=False, why="the time source in {} from {} to "
						"{} TAI ns, though the fit runs through it".format(w["state"], w["from_tai_ns"], w["to_tai_ns"])))
		if self.unverified or self.held:
			self.fit = dict(self.fit, gaps=self.gaps, steps=self.steps)

	@property
	def tai_offset_ok(self):
		t = self.data.get("tai_offset") or {}
		return t.get("seconds") == TAI_OFFSET_S and t.get("valid") is True

	def _On(self, i, board):
		return self.lab0[i] + np.rint(self.slope[i] * (board - self.board0[i]).astype(np.float64)).astype(np.int64)

	def _Board(self, tai_ns):
		"""About when the board's clock read tai_ns, board us: on the line of the piece nearest to it."""
		i = int(np.argmin(np.abs(self.lab0 - int(tai_ns))))
		return int(self.board0[i]) + int(round((int(tai_ns) - int(self.lab0[i])) / float(self.slope[i])))

	def Lab(self, board_us, reach_s=REACH_S):
		"""
		(lab ns, status) for each board us: status "fit" on a segment's line (or within reach_s before the whole fit's
		first edge or after its last, outside any holdover: a recording starts before its first edge and ends after its
		last), "gap" bridged between two stretches (a straight line from one's last edge to the next's first: not
		verified, however short the gap), or "none" (no lab time: NONE_NS). On a fit whose clock steps (.steps), what
		would be "fit" is "gap" too: its lab time is the line's, not verified. So it is on a time source that isn't lab time,
		and inside a holdover the fit runs through (.held).
		"""
		board = np.atleast_1d(np.asarray(board_us, np.int64))
		lab = np.full(board.shape, NONE_NS, np.int64)
		status = np.full(board.shape, "none", object)
		if not len(self.lo):
			return lab, status
		reach = int(reach_s * 1e6)
		i = np.clip(np.searchsorted(self.lo, board, "right") - 1, 0, len(self.lo) - 1)
		on = (board >= self.lo[i]) & (board <= self.hi[i])
		lab[on], status[on] = self._On(i[on], board[on]), "fit"
		# Stretches: segments that meet end to end
		starts = np.r_[0, np.flatnonzero(self.lo[1:] != self.hi[:-1]) + 1]
		ends = np.r_[starts[1:] - 1, len(self.lo) - 1]
		for near, end in (((board < self.lo[0]) & (board >= self.lo[0] - reach), 0),
				((board > self.hi[-1]) & (board <= self.hi[-1] + reach), len(self.lo) - 1)):
			near = np.flatnonzero(near)
			line = self._On(np.full(len(near), end), board[near])
			held = _InHoldover(line, self.fit.get("holdover") or ())
			lab[near[~held]], status[near[~held]] = line[~held], "fit"
		for e, s in zip(ends[:-1], starts[1:]):
			between = (status == "none") & (board > self.hi[e]) & (board < self.lo[s])
			if between.any():
				x0, x1 = int(self.hi[e]), int(self.lo[s])
				y0 = int(self._On(np.array([e]), np.array([x0]))[0])
				y1 = int(self._On(np.array([s]), np.array([x1]))[0])
				frac = (board[between] - x0).astype(np.float64) / (x1 - x0)
				lab[between] = y0 + np.rint(frac * (y1 - y0)).astype(np.int64)
				status[between] = "gap"
		if self.unverified:
			status[status == "fit"] = "gap"
		status[(status == "fit") & _InHoldover(lab, self.held)] = "gap"
		return lab, status

	def Span(self):
		"""(first, last) board us with a fit, or None."""
		return (int(self.lo[0]), int(self.hi[-1])) if len(self.lo) else None


def Read(path, route=None):
	"""
	iobox-clock.json (path: the file, or the folder holding it) as a ClockFile. ClockFileError if it is not one; when
	the box left a refused note instead, the error says why (and carries the note as .refused). A note beside a clock
	file counts, not the clock file: a Save that was stopped between its two steps leaves both (_WriteText).
	"""
	if os.path.isdir(path):
		path = os.path.join(path, FILE)
	note = ReadRefused(os.path.dirname(path) or ".") if os.path.basename(path) == FILE or not os.path.exists(path) else None
	if note is not None:
		r = note["refused"]
		error = ClockFileError("{}: {}; the box ({}) refused to write it: {}{}".format(path, "not used" if
			os.path.exists(path) else "none", note.get("box"), r.get("reason"), "; its raw stamps are kept at {}".format(
			r["raw_stamps"]) if r.get("raw_stamps") else ""))
		error.refused = note
		raise error
	data = _Load(path)
	if "refused" in data:
		error = ClockFileError("{}: a refused note, not a clock file: {}".format(path, data["refused"].get("reason")))
		error.refused = data
		raise error
	_Check(data, path)
	return ClockFile(data, path, route)


def ReadRefused(folder):
	"""The refused note in a recording's folder (iobox-clock.refused.json), or None if there is none."""
	path = os.path.join(folder, REFUSED_FILE)
	if not os.path.exists(path):
		return None
	data = _Load(path)
	if not isinstance(data.get("refused"), dict):
		raise ClockFileError("{}: not a refused note (no refused in it)".format(path))
	return data


def _Load(path):
	try:
		with open(path, encoding="utf-8") as f:
			data = strictjson.load(f)
	except OSError as e:
		raise ClockFileError("{}: {}".format(path, e.strerror or e))
	except ValueError as e:
		raise ClockFileError("{}: not JSON ({})".format(path, e))
	if not isinstance(data, dict) or not str(data.get("format", "")).startswith("iobox-clock/"):
		raise ClockFileError("{}: not an iobox-clock.json (no format iobox-clock/...)".format(path))
	if data["format"] != FORMAT:
		raise ClockFileError("{}: format {}, which this campy can't read (it reads {}): update campy".format(path,
			data["format"], FORMAT))
	return data


def _Check(data, where):
	for key in ("tai_offset", "time_source", "route", "fits"):
		if key not in data:
			raise ClockFileError("{}: no {} in it".format(where, key))
	if data["route"] not in ROUTES or not isinstance(data["fits"], dict):
		raise ClockFileError("{}: route {!r}: a or b, with its fit".format(where, data["route"]))


def NowTaiNs():
	"""The Pi's TAI now (CLOCK_TAI where there is one), for written_tai_ns."""
	clock = getattr(time, "CLOCK_TAI", None)
	return time.clock_gettime_ns(clock) if clock is not None else None
