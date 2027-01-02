"""
A camera that was unplugged and plugged back in as it recorded (cameraReconnect), for campy-align (campy/align.py): how many
trigger pulses went by while it was gone.

Its clock starts again at 0 as it powers up, so campy carries its timestamps on by its frame numbers (unicam.Resume): the
first frame back comes (numbers apart) x 1/frameRate after the last. The numbers are the other cameras', which count frames,
so a pause of the trigger meanwhile is missing from that step, and over minutes the trigger's rate isn't frameRate to the
pulse (campy's boards make 60.0024 fps for 60). When each frame reached the computer (hosttimes.npy) says how long the
camera was gone, whatever its clock did.

One rule for every time that is read here (triggercheck.OnTime): a frame is only ever late, so when it was taken is said by frames near it
that came on time, two half seconds of them that say the same. Where there are none, nothing is placed by that frame: not the
camera that was gone, nor another one by it, nor how fast its clock runs.

Join, as campy-align reads a recording: where each camera was gone (metadata.csv's cameraReconnects), and its times (t) moved
	so that the step there is as long as it was. A recording that stopped without closing (no totalFrames) has no
	cameraReconnects: then its replugs.csv says, written as it happened (Noted). One from before campy wrote that file has
	neither: campy's own step shows where, and the other cameras whether it was gone or only late (Unsaid).
Settle, once each camera's pulses are counted: the pulses in that step. By the box's board's count of them; else by a
	RatCam's, or by the other cameras that recorded all through it, from their frame of the same pulse before it and after
	it; else by the camera's own clock. The Pico's log places every bout itself (triggercheck.AgainstBouts), so what is
	settled here for it is a step within a bout.

Begin, for a camera unplugged before its first frame: by the others' frames of then.

A step that nothing settles leaves "sure" False and says why: campy-align marks the camera unconfirmed, and doesn't hold the
others against it.
"""

from collections import Counter

import numpy as np

from campy import triggercheck


EXACT = 1e-6      # periods: a step this near to campy's own (Unsaid)
LEAP_S = 0.1      # Unsaid: a step after which the frames come this much later than their times say, and stay so
STALL_S = 20.0    # for this long: frames that were only held up catch up sooner
GONE, LATE, EITHER, UNSEEN = "gone", "late", "either", "unseen" # what the other cameras say of such a step (_Gone)
LEAST_S = 1.0     # campy takes longer to have a camera back, from the last frame it read of it
COMMON = 0.05     # a larger share of a camera's own steps that are campy's to EXACT: one more says nothing of a replug
SHORT = 6         # frames: a shorter gap is a pulse or a few that a camera missed, not the trigger's pause (_Gone)
TOLD_BY = 3       # frames: when a camera is this many later from a step on, the others' frames tell gone from late
BESIDE_S = 2.0    # another camera's frames this near the camera's own can say which pulse it was
WHOLE = triggercheck.UNSURE # periods: a step this far from a whole number of them could be one more or less
ROUNDED = 1.5     # periods: pauses of no whole number of them, each rounded, add up to less than this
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


def Noted(cam):
	"""
	Where a camera was unplugged, as Told, from metadata.csv, or for a recording that stopped without closing, from its
	replugs.csv (cam["notes"]: replugnotes.Said, or None without its sign). None when neither says: then the frame times have to
	(Signs). Sets the camera's notes_doubt: why what these two say can't be relied on, or None.

	A note without its second half ("gone" alone): the camera came back if it has frames numbered past that one, and its first of
	those is where; else it never did. Once the recording has closed, metadata.csv is the one that says: it has every replug,
	and the notes can lack one that the disk wouldn't take.
	"""
	told, notes, frames = Told(cam["meta"]), cam.get("notes"), cam["frame"]
	cam["notes_doubt"] = None
	closed = bool(told) or "totalFrames" in cam["meta"]
	if notes is None:
		return told if closed else None
	noted = []
	for last, first, seconds, _ in notes.replugs:
		since = int(np.searchsorted(frames, last, side="right"))
		if first is not None or since < len(frames):
			noted.append((last, int(frames[since]) if first is None else first, seconds))
		elif not closed:
			cam["warnings"].append("was unplugged after frame {}, and had not come back when the recording stopped (or has no frame "
				"from since)".format(last))
	if not closed:
		if notes.damaged:
			cam["notes_doubt"] = "its replugs.csv, which says when it was unplugged, is damaged: {}".format(notes.damaged)
		return noted
	more = [last for last, first, seconds in noted if not any(last == a and (seconds is None or first == b) for a, b, _ in told)]
	if more:
		cam["notes_doubt"] = "its replugs.csv says that it was unplugged after frame {}, and its metadata.csv doesn't".format(more[0])
	elif notes.damaged or len(noted) < len(told) or any(seconds is None for _, _, seconds in noted):
		cam["warnings"].append("its replugs.csv doesn't have all that its metadata.csv says of when it was unplugged ({}): "
			"metadata.csv's is used".format(notes.damaged or "the disk didn't take a note?"))
	return told


def Join(cams):
	"""Each triggered camera's joins, and its times (t) with the steps across them as long as they were."""
	for c in cams:
		c["joins"] = []
	everyone, cams = cams, [c for c in cams if c["triggered"] and len(c["frame"]) > 1]
	for c in cams:
		seconds, c["replugs"] = {}, Noted(c)
		for _, first, gone in c["replugs"] or ():
			row = int(np.searchsorted(c["frame"], first)) # the first frames back can be ones campy dropped
			if 0 < row < len(c["frame"]):
				seconds[row] = None if gone is None or seconds.get(row, 0.0) is None else seconds.get(row, 0.0) + gone # gone again with no
				# frame saved between
		c["joins"] = [dict(row=row, seconds=s) for row, s in sorted(seconds.items())]
		c["begun_late"] = any(1 < first <= c["frame"][0] for _, first, _ in c["replugs"] or ()) # unplugged before its first frame: Begin
	killed = [c for c in cams if c["replugs"] is None]
	for c in killed:
		c["joins"] = Signs(c)
	for c, joins in [(c, Unsaid(c, cams)) for c in killed]: # each by what the others' files show, not by what is made of it here
		c["joins"] = joins
	for c in killed: # numbered by the frames another one had before it, or by its own that campy dropped: its number doesn't say
		c["begun_late"] = len(_Hosts(c)) > 0 and c["frame"][0] > 1 and any(len(o["pulse_t"]) > 2 if o["ratcam"] else o["triggered"] and len(o["frame"]) > 2 and
			o["frame"][0] < c["frame"][0] for o in everyone if o is not c) # (one that can place it: Begin)
	for c in cams:
		c.pop("pace", None) # (by what may have been joins)
	for c in cams:
		if c["joins"]:
			_Stretch(c)


def _Hosts(cam):
	return np.zeros(0, np.int64) if cam.get("host_ns") is None else cam["host_ns"]


def Signs(cam):
	"""
	Where a camera may have come back, in a recording that stopped without closing, as joins: whether its step there is
	campy's (exact), and whether such steps are common in this camera. campy's step is the frame numbers apart x 1/frameRate,
	exactly. One in a hundred of a real camera's ordinary steps comes that near, and four in ten at 50, 100 or 200 frames a
	second of one whose times are in whole us. So campy has to have waited LEAST_S for that frame too: it reads the last one,
	sees the camera gone and opens it again, all in turn, however late it does. And it has to be a step of over a second, or
	one from which on the frames come LEAP_S or more later than their times say (the trigger paused while it was gone). When
	campy dropped a frame just before or after, the step isn't exact: then only the frames that come later say anything.
	"""
	host = _Hosts(cam)
	n = min(len(host), len(cam["t"]))
	rate = float(cam["meta"]["frameRate"])
	step, numbers = np.diff(cam["t"]), np.diff(cam["frame"])
	exact = np.abs(step * rate - numbers) < EXACT
	common = float(exact.mean()) > COMMON
	# The last second's frames can lack their arrival times, or all can: then by a step of over a second alone, or one over frames
	# that campy dropped. Either is in doubt (Unsaid)
	blind = [dict(row=row, seconds=None, exact=bool(exact[row - 1]), common=common) for row in (np.flatnonzero((exact | (numbers > 1)) &
		(step > 1)) + 1).tolist() if row >= n]
	if n < 2:
		return blind
	step, numbers, exact = step[:n - 1], numbers[:n - 1], exact[:n - 1]
	late = np.asarray(host[:n] - host[0], float) / 1e9 - (cam["t"][:n] - cam["t"][0])
	some, rows = max(1, int(STALL_S * rate)), []
	may = (np.flatnonzero((exact | (numbers > 1)) & (np.diff(host[:n]) > LEAST_S * 1e9)) + 1).tolist()
	for before, row, after in zip([0] + may, may, may[1:] + [n]):
		later = float(late[row:min(after, row + some)].min() - late[max(before, row - some):row].min())
		if later > LEAP_S or exact[row - 1] and step[row - 1] > 1:
			rows.append(dict(row=row, seconds=None, exact=bool(exact[row - 1]), common=common))
	return rows + blind


def Unsaid(cam, cams):
	"""
	The joins of a camera in a recording that stopped without closing, from its Signs: each with whether it is in doubt
	(doubt). A camera that came back and one whose frames only came late from there on look the same by their own files. The
	others tell them apart (_Gone). Where both fit, campy's own step does, if such steps are rare in this camera; with no
	other camera to say, nothing does.
	"""
	spells, out = _Spells(cam), []
	for j, before, after in zip(cam["joins"], spells, spells[1:]):
		said = _Gone(cam, before, after, [o for o in cams if o is not cam]) if before[1] > before[0] and after[1] > after[0] else UNSEEN
		if said != LATE:
			out.append(dict(j, doubt=not j["exact"] or said == UNSEEN or j["common"] and said == EITHER))
	return out


def _Gone(cam, before, after, others):
	"""
	Whether a camera was GONE between two stretches of its rows, or its frames only came LATE from there on, by the other
	cameras: EITHER when both fit; UNSEEN when no other camera was there to say. Its numbers go on as the
	others' do while it is gone. So when the others had far more frames in that time than it counted, and it isn't at the
	number they had come to either, it was never gone. Nor was it when theirs came later from there on as well: that was the
	computer.
	"""
	t, host, rate, row = cam["t"], _Hosts(cam), float(cam["meta"]["frameRate"]), after[0]
	(a, left), (b, back) = (triggercheck.OnTime(t[part][::way], host[part][::way], *Pace(cam), 1 / rate) for part, way in ((slice(*before), -1),
		(slice(*after), 1)))
	a, b = host[row - 1] / 1e9 - a, host[row] / 1e9 - b
	later = (b - a - float(t[row] - t[row - 1])) * rate # frames
	if not (left and back):
		return UNSEEN
	if later < TOLD_BY: # too few frames to tell by; but under half of one, it comes to the same triggers
		return GONE if later < WHOLE else EITHER
	pause = row + int(np.argmax(np.append(np.diff(t[row:after[1]]) * rate > max(SHORT, later / 4), True))) # its first long step since
	said, numbered = [], False
	for o in others:
		i, j = Nearest(o, a), Nearest(o, b)
		if j is None or abs(j[1] - b) * rate > later / 4:
			continue
		same = Nearest(o, a + float(t[pause] - t[row - 1])) if pause + 1 < after[1] else None
		if same is not None and same[0] + 1 < len(o["t"]) and max(abs(same[1] - a - float(t[pause] - t[row - 1])), abs(float(
				o["t"][same[0] + 1] - o["t"][same[0]] - t[pause + 1] + t[pause]))) * rate < 1.5:
			return UNSEEN # the trigger's next pause is where it is for a camera that was never gone
		behind = int(o["frame"][j[0]] - cam["frame"][row])
		if i is None or abs(i[1] - a) * rate > later / 4: # it had no frame as this one went, but can be whose number this one got
			back = j[1] + o["t"][Rows(o)] - o["t"][j[0]] # when it was back itself, or may have been
			numbered |= behind <= later / 2 and not np.any((Rows(o) <= j[0]) & (back >= a))
			continue
		if i[0] == j[0] or np.any((Rows(o) > i[0]) & (Rows(o) <= j[0])): # gone itself, or it may have been
			continue
		theirs = (j[1] - i[1] - float(o["t"][j[0]] - o["t"][i[0]])) * rate
		uncounted = int(o["frame"][j[0]] - o["frame"][i[0]]) - int(cam["frame"][row] - cam["frame"][row - 1])
		if theirs > later / 2:
			return LATE
		if min(uncounted, behind) > later / 2:
			said.append(LATE)
		else:
			said.append(GONE if uncounted <= later / 2 else EITHER) # its numbers were behind already, by about as much
	if not said:
		return UNSEEN
	if set(said) == {LATE}:
		return EITHER if numbered else LATE
	return GONE if GONE in said and LATE not in said else EITHER


def _Stretch(cam):
	"""A camera's times with each step across a join as long as its frames' arrivals say."""
	host, joins = _Hosts(cam), cam["joins"]
	t = cam["t"] = np.array(cam["t"], float)
	period = 1 / float(cam["meta"]["frameRate"])
	parts = _Spells(cam)
	rate, off = Pace(cam)
	own = t.copy() # each stretch by the camera's clock, whatever is done to the ones before it
	for j, (a, b), (c, d) in zip(joins, parts, parts[1:]):
		row = j["row"]
		step = float(own[row] - own[row - 1])
		j.update(last=int(cam["frame"][row - 1]), first=int(cam["frame"][row]), sure=False, by=None, why=None, off_s=None,
			at=None, unplaced=[], alone_s=0.0)
		if b == row and d > c:
			before = triggercheck.OnTime(own[a:b][::-1], host[a:b][::-1], rate, off, period)
			after = triggercheck.OnTime(own[c:d], host[c:d], rate, off, period)
			j["unplaced"] = [part for part, (_, sure) in (((a, b), before), ((c, d), after)) if not sure]
			j["at"] = host[b - 1] / 1e9 - before[0], host[c] / 1e9 - after[0]
			if j["unplaced"]:
				j["why"] = "its frames {} are too few, or all reached the computer late, to say when".format("before" if not before[1]
					else "after")
		if j["at"] is not None and j["at"][1] > j["at"][0]:
			gone = (j["at"][1] - j["at"][0]) / rate
			j["off_s"] = off * gone
			if not j["unplaced"] and j.get("doubt"):
				j["why"] = "its frames came later from there on, and its metadata.csv doesn't say whether it was unplugged (the " \
					"recording stopped without closing?)"
		else:
			if j["at"] is None:
				j["why"] = "without arrival times (hosttimes.npy) nothing says for how long"
			j["at"], j["unplaced"] = None, j["unplaced"] or [(a, b), (c, d)]
			# By the seconds campy counted, unless its frame numbers say about the same
			gone = step if j["seconds"] is None or 0 < step and abs(step - j["seconds"]) < SECONDS_OFF else max(j["seconds"], period)
		j["gone_s"] = gone
		t[row:] += gone - (t[row] - t[row - 1])


def _Spells(cam):
	"""The rows [(first, end)] of a camera's frames from one time it was plugged in to the next, those with an arrival time."""
	n = min(len(_Hosts(cam)), len(cam["t"]))
	edges = [0] + [j["row"] for j in cam.get("joins", ())] + [len(cam["t"])]
	return [(min(a, n), min(b, n)) for a, b in zip(edges, edges[1:])]


def Pace(cam):
	"""triggercheck.Pace of a camera, by the longest time it was plugged in that says it; else the two are within CLOCKS."""
	if "pace" not in cam:
		cam["pace"] = 1.0, triggercheck.CLOCKS
		for a, b in sorted((part for part in _Spells(cam) if part[1] > part[0]), key=lambda part: cam["t"][part[0]] - cam["t"][part[1] - 1]):
			said = triggercheck.Pace(cam["t"][a:b], _Hosts(cam)[a:b], 1 / float(cam["meta"]["frameRate"]))
			if said is not None:
				cam["pace"] = said
				break
	return cam["pace"]


def Nearest(cam, x):
	"""
	(the row of a camera's frame nearest to a time x (s, the computer's clock), when that frame would have reached the
	computer without delay), or None: no frame within BESIDE_S of it, or none near that came on time.
	"""
	host = _Hosts(cam)
	n = min(len(host), len(cam["t"]))
	if not n:
		return None
	row = min(int(np.searchsorted(host[:n], x * 1e9)), n - 1)
	row -= row > 0 and x * 1e9 - host[row - 1] < host[row] - x * 1e9
	(a, b), = [part for part in _Spells(cam) if part[0] <= row < part[1]]
	t = cam["t"][a:b]
	lo, hi = np.searchsorted(t, [t[row - a] - triggercheck.REACHES_S[-1], t[row - a] + triggercheck.REACHES_S[-1]]) + a
	order = np.argsort(np.abs(cam["t"][lo:hi] - cam["t"][row]), kind="stable") + lo
	late, sure = triggercheck.OnTime(cam["t"][order], host[order], *Pace(cam), 1 / float(cam["meta"]["frameRate"]))
	at = host[row] / 1e9 - late
	near = a + int(np.argmin(np.abs(t - t[row - a] - (x - at)))) # frames that came late aren't where they are by their arrival
	at += float(cam["t"][near] - cam["t"][row])
	return (near, at) if sure and abs(at - x) <= BESIDE_S else None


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
	leads = [(c, _Clock(c)) for c in cams if not c.get("notes_doubt") and _Clock(c) is not None]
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
			if len(votes) > 1 and votes[0][1] == votes[1][1] and abs(own - guess) + j["off_s"] / cam["period"] < WHOLE:
				votes = [vote for vote in votes if vote[0] == guess] or votes # as many for each: its own clock says which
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


def _Clock(cam):
	"""A camera's frames (a RatCam's pulses) on the computer's clock, or None without arrival times."""
	times, host = (cam["pulse_t"], cam["pulse_host_ns"]) if cam["ratcam"] else (cam["t"], _Hosts(cam))
	if not len(host) or cam["ratcam"] and len(host) != len(times):
		return None
	return triggercheck.Drift(times, host, triggercheck.EYE_OFF if cam["ratcam"] else triggercheck.CAMERA_OFF)


def _Beside(lead, at, x):
	"""Nearest, or for a RatCam, its pulse nearest to x: those reach the computer within a moment, and its clock says little."""
	if not lead["ratcam"]:
		return Nearest(lead, x)
	i = int(np.argmin(np.abs(at - x)))
	return (i, float(at[i])) if abs(at[i] - x) <= BESIDE_S else None


def _By(cam, before, after, lead, at):
	"""
	By another camera (or a RatCam) that recorded at both of two times and wasn't unplugged between: (the pulses between them,
	the longest time in it that this one had no frame either, so that only its clock says how many pulses that was), or None.
	"""
	if not lead["ratcam"] and (not lead["steady"] or abs(lead["period"] / cam["period"] - 1) > triggercheck.NEAR):
		return None
	a, b = _Beside(lead, at, before), _Beside(lead, at, after)
	if a is None or b is None or np.any((Rows(lead) > a[0]) & (Rows(lead) <= b[0])):
		return None
	more = ((after - b[1]) - (before - a[1])) / cam["period"]
	if abs(more - np.rint(more)) >= WHOLE:
		return None
	count = lead["q"] if lead["ratcam"] else lead["k"]
	return int(count[b[0]] - count[a[0]]) + int(np.rint(more)), float(np.diff(at[a[0]:b[0] + 1]).max(initial=0.0))


def Begin(cam, cams, period):
	"""
	Where a camera that was unplugged before its first frame begins, for align.Starts: its frame number and the period don't say
	(a pause, and the two clocks over minutes), the frames that the others had by then do. Its anchor_ns is made as if it had
	begun with them. cams: the others whose own beginning is known. Its begin_doubt is why they can't say, or None
	(triggercheck.CheckStart).
	"""
	(a, b), *_ = _Spells(cam)
	late, sure = triggercheck.OnTime(cam["t"][a:b], cam["host_ns"][a:b], *Pace(cam), 1 / float(cam["meta"]["frameRate"]))
	first, places = cam["host_ns"][0] / 1e9 - late, []
	for o in cams:
		at = _Clock(o) if "anchor_ns" in o else None
		near = None if at is None else _Beside(o, at, first)
		if near is not None and near[0] > 0:
			count = o["q"] if o["ratcam"] else o["k"]
			places.append((o["check"] == triggercheck.PASSED, o["ratcam"], o["anchor_ns"] + (o["ahead"] + int(count[near[0]] -
				count[0])) * period * 1e9 + (first - near[1]) * 1e9))
	cam["ready"], cam["ahead"] = False, 0
	best = max((place[:2] for place in places), default=(False, False)) # those that passed, and a RatCam of them
	some = sorted(place[2] for place in places if place[:2] == best)
	if some:
		cam["anchor_ns"] = some[len(some) // 2]
	if not sure or not best[0] or some[-1] - some[0] > period * 1e9 / 2:
		cam["begin_doubt"] = "it {} before its first frame, and {}, so where it begins can't be told for sure".format("was unplugged"
			if cam.get("replugs") else "may have been unplugged", "its first frames are too few, or all reached the computer late"
			if not sure else "no other camera says to the pulse when that was")


def Summary(cam):
	"""alignment.json's of a camera's joins."""
	return [dict(last_frame=j["last"], first_frame=j["first"], seconds=round(j["gone_s"], 3), triggers_between=int(
		cam["k"][j["row"]] - cam["k"][j["row"] - 1]) - 1, placed_by=j["by"] if j["sure"] else None) for j in cam["joins"]]
