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
	cameraReconnects: then its arrival times have to show where (Unsaid), and the camera is unconfirmed.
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


LEAP_S = 0.1      # Unsaid: a step whose frames come this much later than their times say, and stay so
LEAP = 3          # and this many periods
OFF_S, OFF = 3e-3, 0.4 # Unsaid: after a second or more without frames, this much and this many periods later or earlier
ENOUGH_S = 1.0    # this long a stretch of frames either side has some that came without delay
BESIDE_S = 2.0    # another camera's frames this near the camera's own can say which pulse it was
WHOLE = 0.3       # periods: a step this far from a whole number of them could be one more or less (as align.UNSURE)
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
		c["joins"] = [dict(row=row, seconds=s, said=True) for row, s in sorted(seconds.items())]
	for c in [c for c in cams if not Told(c["meta"]) and "totalFrames" not in c["meta"]]:
		c["joins"] = [dict(row=row, seconds=None, said=False) for row in Unsaid(c, [o for o in cams if o is not c])]
	for c in cams:
		if c["joins"]:
			_Stretch(c)


def _Hosts(cam):
	return np.zeros(0, np.int64) if cam.get("host_ns") is None else cam["host_ns"]


def Unsaid(cam, others):
	"""
	The rows where a camera came back, in a recording that stopped without closing: where its frames come later than its times
	say from there on, though its frame numbers go on as another camera's, which had been counting (the trigger paused while
	it was gone); or where they come a part of a period or more later or earlier, after a second without frames.
	"""
	host = _Hosts(cam)
	n = min(len(host), len(cam["t"]))
	if n < 3:
		return []
	period = 1 / float(cam["meta"]["frameRate"])
	leap, off = max(LEAP_S, LEAP * period), max(OFF_S, OFF * period)
	late = np.asarray(host[:n] - host[0], float) / 1e9 - (cam["t"][:n] - cam["t"][0])
	gap = (np.diff(cam["t"][:n]) > 1) & (np.diff(cam["frame"][:n]) > 1)
	rows, begin = [], 0
	for row in (np.flatnonzero((np.diff(late) > leap) | gap) + 1).tolist():
		by = late[row:row + 50].min() - late[max(begin, row - 50):row].min()
		clocks = triggercheck.CAMERA_OFF * (cam["t"][row] - cam["t"][row - 1]) # over a pause of hours they part as well
		if by > leap + clocks and any(_CountedOn(cam, row, o) for o in others) or gap[row - 1] and abs(by) > off + clocks:
			rows.append(row)
			begin = row
	return rows


def _CountedOn(cam, row, other):
	"""
	Whether a camera's frame numbers go on at row as another's of the same time, as campy numbers a camera that came back. Frames
	that only reached the computer late had their pulses all along, so their numbers are behind the other camera's.
	"""
	host = _Hosts(other)
	if not len(host):
		return False
	at = int(np.argmin(np.abs(host - cam["host_ns"][row])))
	return abs(int(host[at]) - int(cam["host_ns"][row])) < 0.5e9 and abs(int(other["frame"][at]) - int(cam["frame"][row])) <= 1


def _Stretch(cam):
	"""A camera's times with each step across a join as long as its frames' arrivals say."""
	host, joins = _Hosts(cam), cam["joins"]
	n = min(len(host), len(cam["t"]))
	t = cam["t"] = np.array(cam["t"], float)
	edges = [0] + [j["row"] for j in joins] + [len(t)]
	parts = [(a, min(b, n)) for a, b in zip(edges, edges[1:])]
	at = [triggercheck.Drift(t[a:b], host[a:b]) if b > a else None for a, b in parts]
	lasted = [float(t[b - 1] - t[a]) if b > a else 0.0 for a, b in parts]
	# How fast the camera's clock runs on the computer's, by its longest stretch
	longest = int(np.argmax(lasted))
	rate, off = 1.0, triggercheck.CLOCKS
	if ARRIVALS_S < lasted[longest] * off:
		rate = float(at[longest][-1] - at[longest][0]) / lasted[longest]
		off = ARRIVALS_S / lasted[longest]
	for i, j in enumerate(joins):
		row = j["row"]
		step = float(t[row] - t[row - 1])
		j.update(last=int(cam["frame"][row - 1]), first=int(cam["frame"][row]), sure=False, by=None, why=None, off_s=None, few=False)
		if at[i] is not None and at[i + 1] is not None and parts[i][1] == row and at[i + 1][0] > at[i][-1]:
			j["at"] = float(at[i][-1]), float(at[i + 1][0])
			gone = (j["at"][1] - j["at"][0]) / rate
			j["off_s"] = off * gone
			if min(lasted[i], lasted[i + 1]) < ENOUGH_S:
				j["few"] = True
				j["why"] = "it has too few frames {} to say when".format("before" if lasted[i] < ENOUGH_S else "after")
		else:
			j["at"] = None
			j["why"] = "without arrival times (hosttimes.npy) nothing says for how long"
			# By the seconds campy counted, unless its frame numbers say about the same
			gone = step if j["seconds"] is None or 0 < step and abs(step - j["seconds"]) < SECONDS_OFF else max(j["seconds"],
				1 / float(cam["meta"]["frameRate"]))
		j["gone_s"] = gone
		t[row:] += gone - step


def Rows(cam):
	"""The rows of a camera's first frames back."""
	return np.array([j["row"] for j in cam.get("joins", ())], np.int64)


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
		said = [n for n in said if n is not None]
		# Not one its own clock rules out: a camera that ran at a rate of its own
		near = [n for n in said if abs(n - own) < 0.75 + j["off_s"] / cam["period"]]
		if near:
			votes = Counter(near).most_common(2)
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
	"""The pulses between two times by another camera (or a RatCam) that recorded at both and wasn't unplugged between, or None."""
	if not lead["ratcam"] and (not lead["steady"] or abs(lead["period"] / cam["period"] - 1) > triggercheck.NEAR):
		return None
	a, b = (int(np.argmin(np.abs(at - x))) for x in (before, after))
	if abs(at[a] - before) > BESIDE_S or abs(at[b] - after) > BESIDE_S or np.any((Rows(lead) > a) & (Rows(lead) <= b)):
		return None
	more = ((after - at[b]) - (before - at[a])) / cam["period"]
	return int(count[b] - count[a]) + int(np.rint(more)) if abs(more - np.rint(more)) < WHOLE else None


def Summary(cam):
	"""alignment.json's of a camera's joins."""
	return [dict(last_frame=j["last"], first_frame=j["first"], seconds=round(j["gone_s"], 3), triggers_between=int(
		cam["k"][j["row"]] - cam["k"][j["row"] - 1]) - 1, placed_by=j["by"] if j["sure"] else None) for j in cam["joins"]]
