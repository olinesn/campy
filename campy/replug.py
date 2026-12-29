"""
A camera that was unplugged and plugged back in as it recorded (cameraReconnect), for campy-align (campy/align.py): how many
trigger pulses went by while it was gone.

Its clock starts again at 0 as it powers up, so campy carries its timestamps on by its frame numbers (unicam.Resume): the
first frame back comes (numbers apart) x 1/frameRate after the last. The numbers are the other cameras', which count frames,
so a pause of the trigger meanwhile is missing from that step, and over minutes the trigger's rate isn't frameRate to the
pulse (campy's boards make 60.0024 fps for 60). When each frame reached the computer (hosttimes.npy) says how long the
camera was gone, whatever its clock did.

Join, as campy-align reads a recording: where each camera was gone (metadata.csv's cameraReconnects), and its times (t) moved
	so that the step there is as long as it was. A recording that stopped without closing (no totalFrames) has no
	cameraReconnects: then campy's own step shows where (Unsaid).
Settle, once each camera's pulses are counted: the pulses in that step. By the box's board's count of them; else by a
	RatCam's, or by the other cameras that recorded all through it, from their frame of the same pulse before it and after
	it; else by the camera's own clock. The Pico's log places every bout itself (triggercheck.AgainstBouts), so what is
	settled here for it is a step within a bout.

A step that nothing settles leaves "sure" False and says why: campy-align marks the camera unconfirmed, and doesn't hold the
others against it.
"""

from collections import Counter

import numpy as np

from campy import triggercheck


EXACT = 1e-6      # periods: a step this near to campy's own (Unsaid)
LEAP_S = 0.1      # Unsaid: a step after which the frames come this much later than their times say, and stay so
STALL_S = 20.0    # for this long: frames that were only held up catch up sooner
BLOCK_S = 0.5     # _Late: two such blocks of frames have to say the same of how late the frames beside a join came
REACHES_S = 5.0, 20.0, 60.0, 600.0 # looked for this far from it: longer than the computer is held up, and then further
BESIDE_S = 2.0    # another camera's frames this near the camera's own can say which pulse it was
WHOLE = 0.3       # periods: a step this far from a whole number of them could be one more or less (as align.UNSURE)
ROUNDED = 1.5     # periods: pauses of no whole number of them, each rounded, add up to less than this
ARRIVALS_S = 2e-3 # how well the earliest arrivals place a stretch of frames (0.2 ms on a quiet computer)
SECONDS_OFF = 2.0 # cameraReconnects' seconds are from when campy saw the camera go


def Told(meta):
	"""metadata.csv's cameraReconnects: [(its last frame before, its first after, seconds gone)]."""
	out = []
	rows = meta.get("cameraReconnects")
	for row in rows if isinstance(rows, (list, tuple)) else ():
		try:
			out.append((int(row[0]), int(row[1]), float(row[2])))
		except (TypeError, ValueError, IndexError, OverflowError):
			pass
	return out


def Join(cams):
	"""Each triggered camera's joins, and its times (t) with the steps across them as long as they were."""
	for c in cams:
		c["joins"] = []
	cams = [c for c in cams if c["triggered"] and len(c["frame"]) > 1]
	for c in cams:
		seconds = {}
		for _, first, gone in Told(c["meta"]):
			row = int(np.searchsorted(c["frame"], first)) # the first frames back can be ones campy dropped
			if 0 < row < len(c["frame"]):
				seconds[row] = seconds.get(row, 0.0) + gone # gone again with no frame saved between
		c["joins"] = [dict(row=row, seconds=s) for row, s in sorted(seconds.items())]
		c["begun_late"] = any(1 < first <= c["frame"][0] for _, first, _ in Told(c["meta"])) # unplugged before its first frame: Begin
	for c in [c for c in cams if not Told(c["meta"]) and "totalFrames" not in c["meta"]]:
		c["joins"] = [dict(row=row, seconds=None, doubt=doubt) for row, doubt in Unsaid(c)]
	for c in cams:
		if c["joins"]:
			_Stretch(c)


def _Hosts(cam):
	return np.zeros(0, np.int64) if cam.get("host_ns") is None else cam["host_ns"]


def Unsaid(cam):
	"""
	Where a camera came back, in a recording that stopped without closing: [(row, whether that is in doubt)]. campy's step there is the frame numbers
	apart x 1/frameRate, exactly, which a camera's own clock never makes it. One in a hundred of a camera's ordinary steps
	comes that near, so it has to be a step of over a second too, or one from which on the frames come LEAP_S or more later
	than their times say (the trigger paused while it was gone). When campy dropped a frame just before or after, the step isn't
	exact: then frames that come later from there on may be a camera's that came back, or the computer was held up to the end.
	"""
	host = _Hosts(cam)
	n = min(len(host), len(cam["t"]))
	if n < 2:
		return []
	rate = float(cam["meta"]["frameRate"])
	step = np.diff(cam["t"][:n])
	numbers = np.diff(cam["frame"][:n])
	exact = np.abs(step * rate - numbers) < EXACT
	late = np.asarray(host[:n] - host[0], float) / 1e9 - (cam["t"][:n] - cam["t"][0])
	some, rows = max(1, int(STALL_S * rate)), []
	for row in (np.flatnonzero(exact & (step > 1) | (exact | (numbers > 1)) & (np.diff(late) > LEAP_S)) + 1).tolist():
		if exact[row - 1] and step[row - 1] > 1 or late[row:row + some].min() - late[max(0, row - some):row].min() > LEAP_S:
			rows.append((row, not exact[row - 1]))
	return rows


def _Stretch(cam):
	"""A camera's times with each step across a join as long as its frames' arrivals say."""
	host, joins = _Hosts(cam), cam["joins"]
	n = min(len(host), len(cam["t"]))
	t = cam["t"] = np.array(cam["t"], float)
	period = 1 / float(cam["meta"]["frameRate"])
	edges = [0] + [j["row"] for j in joins] + [len(t)]
	parts = [(a, min(b, n)) for a, b in zip(edges, edges[1:])]
	lasted = [float(t[b - 1] - t[a]) if b > a else 0.0 for a, b in parts]
	# How fast the camera's clock runs on the computer's, by its longest stretch
	a, b = parts[int(np.argmax(lasted))]
	rate, off = 1.0, triggercheck.CLOCKS
	if ARRIVALS_S < max(lasted) * off:
		at = triggercheck.Drift(t[a:b], host[a:b])
		rate, off = float(at[-1] - at[0]) / max(lasted), ARRIVALS_S / max(lasted)
	own = t.copy() # each stretch by the camera's clock, whatever is done to the ones before it
	for j, (a, b), (c, d) in zip(joins, parts, parts[1:]):
		row = j["row"]
		step = float(own[row] - own[row - 1])
		j.update(last=int(cam["frame"][row - 1]), first=int(cam["frame"][row]), sure=False, by=None, why=None, off_s=None,
			at=None, unplaced=[], alone_s=0.0)
		if b == row and d > c and host[c] > host[b - 1]:
			before = _Late(own[a:b][::-1], host[a:b][::-1], rate, off, period)
			after = _Late(own[c:d], host[c:d], rate, off, period)
			j["unplaced"] = [part for part, (_, sure) in (((a, b), before), ((c, d), after)) if not sure]
			j["at"] = host[b - 1] / 1e9 - before[0], host[c] / 1e9 - after[0]
		if j["at"] is not None and j["at"][1] > j["at"][0]:
			gone = (j["at"][1] - j["at"][0]) / rate
			j["off_s"] = off * gone
			if j["unplaced"]:
				j["why"] = "its frames {} are too few, or all reached the computer late, to say when".format("before" if not before[1]
					else "after")
			elif j.get("doubt"):
				j["why"] = "its frames came later from there on, and its metadata.csv doesn't say whether it was unplugged (the " \
					"recording stopped without closing?)"
		else:
			j["at"], j["unplaced"] = None, [(a, b), (c, d)]
			j["why"] = "without arrival times (hosttimes.npy) nothing says for how long"
			# By the seconds campy counted, unless its frame numbers say about the same
			gone = step if j["seconds"] is None or 0 < step and abs(step - j["seconds"]) < SECONDS_OFF else max(j["seconds"], period)
		j["gone_s"] = gone
		t[row:] += gone - (t[row] - t[row - 1])


def _Late(t, host, rate, off, period):
	"""
	(how much later (s) the first of these frames reached the computer than it would have without delay, whether that is
	sure). A frame is only ever late, so the ones that came soonest after they were taken say it: two half seconds of them have
	to say the same. While the computer is held up they don't: it reads all of those frames at once, so each is less late than
	the one before it. Looked for as far on as the two clocks allow. t, host: from the join outward, either way.
	"""
	away = np.abs(t - t[0])
	late = np.asarray(host - host[0], float) / 1e9 - (t - t[0]) * rate
	for reach in REACHES_S:
		some = int(np.searchsorted(away, reach, side="right"))
		blocks = (away[:some] // BLOCK_S).astype(np.int64)
		starts = np.flatnonzero(np.concatenate([[True], np.diff(blocks) != 0]))
		low = np.sort(np.minimum.reduceat(late[:some], starts)[np.diff(np.append(starts, some)) > 1])
		if len(low) > 1 and low[1] - low[0] < WHOLE / 2 * period and off * away[some - 1] < WHOLE / 2 * period:
			return -float(low[0]), True
		if some == len(t):
			break
	return -float(late.min()), False


def Rows(cam):
	"""The rows of a camera's first frames back."""
	return np.array([j["row"] for j in cam.get("joins", ())], np.int64)


def Gone(cam):
	"""How many frames a camera would have had, by its numbers, while it was unplugged."""
	return sum(j["first"] - j["last"] - 1 for j in cam.get("joins", ()))


def Settle(cams, record):
	"""The pulses in each join's step, into the camera's count (k). cams: those that have a count (align.CountTriggers)."""
	replugged = [c for c in cams if c.get("joins")]
	if not replugged:
		return
	leads = []
	for c in cams:
		times, host = (c["pulse_t"], c["pulse_host_ns"]) if c["ratcam"] else (c["t"], c.get("host_ns"))
		if host is not None and len(host) and (not c["ratcam"] or len(host) == len(times)):
			at = triggercheck.Drift(times, host, triggercheck.EYE_OFF if c["ratcam"] else triggercheck.CAMERA_OFF)
			leads.append((c, at, c["q"] if c["ratcam"] else c["k"]))
	for c in replugged:
		steps = np.diff(c["k"])
		for j in c["joins"]:
			steps[j["row"] - 1] = _Pulses(c, j, leads, record)
		c["settled"] = np.concatenate([[0], np.cumsum(steps)])
	for c in replugged: # after all of them: each is counted by the others' counts as they were
		c["k"] = c.pop("settled")


def _Pulses(cam, j, leads, record):
	"""The pulses from the last frame before a join to the first after it. Sets the join's sure, by and why."""
	own = j["gone_s"] / cam["period"]
	guess = max(1, int(np.rint(own)))
	if j["at"] is None:
		return guess
	before, after = j["at"]

	def Sure(by):
		j["by"], j["sure"] = by, j["why"] is None
	if record is not None and record.evidence == triggercheck.COUNT and record.host and len(record.runs) == 1:
		(n, first), = record.runs
		x = (after - before) / record.period_s
		if record.slack * x / n < WHOLE / 2 and abs(x - np.rint(x)) < WHOLE and first - 1 < before and after < first + (n - 1) * \
				record.period_s + 1:
			Sure("the trigger's count")
			return max(1, int(np.rint(x)))
	for ratcam in (True, False):
		said = [_By(cam, before, after, *lead) for lead in leads if lead[0] is not cam and lead[0]["ratcam"] == ratcam]
		# Not one its own clock rules out: a camera that ran at a rate of its own
		near = [x for x in said if x is not None and abs(x[0] - own) < ROUNDED + j["off_s"] / cam["period"]]
		if near:
			votes = Counter(n for n, _ in near).most_common(2)
			j["alone_s"] = min(alone for n, alone in near if n == votes[0][0])
			if len(votes) == 1 or votes[0][1] > votes[1][1]:
				Sure("a RatCam's pulses" if ratcam else "the other cameras")
			else:
				j["why"] = j["why"] or "the other cameras' counts of the pulses meanwhile differ"
			return max(1, votes[0][0])
	if j["off_s"] / cam["period"] < WHOLE / 2 and abs(own - guess) < WHOLE:
		Sure("its own clock")
	else:
		j["why"] = j["why"] or "no other camera recorded all the while, and its own clock doesn't say to the pulse"
	return guess


def _By(cam, before, after, lead, at, count):
	"""
	By another camera (or a RatCam) that recorded at both of two times and wasn't unplugged between: (the pulses between them,
	the longest time in it that this one had no frame either, so that only its clock says how many pulses that was), or None.
	"""
	if not lead["ratcam"] and (not lead["steady"] or abs(lead["period"] / cam["period"] - 1) > triggercheck.NEAR):
		return None
	a, b = (int(np.argmin(np.abs(at - x))) for x in (before, after))
	if abs(at[a] - before) > BESIDE_S or abs(at[b] - after) > BESIDE_S or np.any((Rows(lead) > a) & (Rows(lead) <= b)):
		return None
	more = ((after - at[b]) - (before - at[a])) / cam["period"]
	if abs(more - np.rint(more)) >= WHOLE:
		return None
	return int(count[b] - count[a]) + int(np.rint(more)), float(np.diff(at[a:b + 1]).max(initial=0.0))


def Begin(cam, cams, period):
	"""
	Where a camera that was unplugged before its first frame begins, for align.Starts: its frame number and the period don't say
	(a pause, and the two clocks over minutes), the frames that the others had by then do. Its anchor_ns is made as if it had
	begun with them.
	"""
	cam["ready"], cam["ahead"] = False, 0
	first, places = cam["anchor_ns"] / 1e9, []
	for o in cams:
		if o is cam or o.get("begun_late") or "anchor_ns" not in o:
			continue
		times, host, count = (o["pulse_t"], o["pulse_host_ns"], o["q"]) if o["ratcam"] else (o["t"], o["host_ns"], o["k"])
		at = triggercheck.Drift(times, host, triggercheck.EYE_OFF if o["ratcam"] else triggercheck.CAMERA_OFF)
		b = int(np.argmin(np.abs(at - first)))
		if abs(at[b] - first) < BESIDE_S and b > 0:
			places.append((o["ratcam"], o["anchor_ns"] + (o["ahead"] + int(count[b] - count[0])) * period * 1e9 + (first - at[b]) * 1e9))
	if places:
		some = sorted(x for ratcam, x in places if ratcam == any(r for r, _ in places))
		cam["anchor_ns"] = some[len(some) // 2]


def Summary(cam):
	"""alignment.json's of a camera's joins."""
	return [dict(last_frame=j["last"], first_frame=j["first"], seconds=round(j["gone_s"], 3), triggers_between=int(
		cam["k"][j["row"]] - cam["k"][j["row"] - 1]) - 1, placed_by=j["by"] if j["sure"] else None) for j in cam["joins"]]
