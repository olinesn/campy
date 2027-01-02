"""
The sync line as an Open Ephys GUI recorded it: one TTL line's edges from a Record Node's binary format, for
campy-syncmatch (and campy-labsync).

Wire campy's sync line (syncPin, or the rig I/O box's SYNC) to the acquisition board's TTL input 1, the Record
Node's default sync line for every stream (Open Ephys's synchronization page). The Record Node then keeps every
change of every TTL line of a stream, in its binary format:

  <Record Node>/experiment<N>/recording<M>/structure.oebin    the recording's streams (JSON)
  <Record Node>/experiment<N>/recording<M>/events/<stream>/TTL/
      states.npy          int16, one per change: +line when the line went high, -line when it went low
      sample_numbers.npy  int64, the stream's sample at each change, counted from the start of acquisition
      timestamps.npy      float64, seconds on the Record Node's main stream (-1 when it could not synchronise)
      full_words.npy      every line's state at each change

GUI 0.5.x and before wrote channel_states.npy in place of states.npy and sample numbers in timestamps.npy (in
events/<stream>/TTL_<n>/); both are read. A new experiment (acquisition stopped) starts the sample numbers at 0
again; a new recording in one experiment does not.

Times here are sample numbers / the stream's sample rate (structure.oebin's sample_rate for it): the stream's own
clock, on which its continuous.dat's samples are counted too (its sample_numbers.npy), not the synchronised
timestamps, which are another clock's.

  ReadTtl(path, line=1, stream=None, sample_rate=None) -> (rises_s, falls_s, info)

path: the Record Node's folder, an experiment's, a recording's, its structure.oebin, or one TTL folder. When it holds
more than one recording or stream, say which (stream: part of the stream's folder name, e.g. "Rhythm Data" or
"ProbeA-AP"); this never guesses.
"""

import glob, json, os, re

import numpy as np


class OpenEphysError(SystemExit):
	"""campy-syncmatch's refusals are SystemExit with the reason: so is this."""


def _Json(path):
	try:
		with open(path, encoding="utf-8") as f:
			return json.load(f)
	except (OSError, ValueError):
		return None


def Recordings(path):
	"""Every recording folder (holding structure.oebin or events/) at or below path, or path's own."""
	path = os.path.abspath(path)
	if os.path.isfile(path):
		path = os.path.dirname(path)
	# A TTL folder (or a stream's events folder): its recording is up the tree
	probe = path
	for _ in range(4):
		if os.path.isfile(os.path.join(probe, "structure.oebin")):
			return [probe]
		if os.path.isdir(os.path.join(probe, "events")) and re.match(r"recording\d+$", os.path.basename(probe)):
			return [probe]
		probe = os.path.dirname(probe)
	found = sorted(set(os.path.dirname(p) for p in glob.glob(os.path.join(glob.escape(path), "**", "structure.oebin"),
		recursive=True)))
	if not found:
		found = sorted(p for p in glob.glob(os.path.join(glob.escape(path), "**", "recording*"), recursive=True)
			if os.path.isdir(os.path.join(p, "events")))
	return found


def TtlFolders(recording):
	"""Every TTL folder of a recording: [(folder, stream name, format "0.6" or "0.5")]."""
	out = []
	for folder in sorted(glob.glob(os.path.join(glob.escape(recording), "events", "*", "TTL*"))):
		if not os.path.isdir(folder):
			continue
		stream = os.path.basename(os.path.dirname(folder))
		if os.path.isfile(os.path.join(folder, "states.npy")):
			out.append((folder, stream, "0.6"))
		elif os.path.isfile(os.path.join(folder, "channel_states.npy")):
			out.append((folder, stream, "0.5"))
	return out


def SampleRate(recording, folder, stream):
	"""The stream's sample rate from structure.oebin (its event entry, else its continuous one), or None."""
	oebin = _Json(os.path.join(recording, "structure.oebin")) or {}
	rel = os.path.relpath(folder, os.path.join(recording, "events")).replace(os.sep, "/").strip("/")
	for entry in oebin.get("events") or []:
		name = str(entry.get("folder_name", "")).replace("\\", "/").strip("/")
		if name == rel and entry.get("sample_rate"):
			return float(entry["sample_rate"])
	for entry in oebin.get("continuous") or []:
		name = str(entry.get("folder_name", "")).replace("\\", "/").strip("/")
		if name == stream and entry.get("sample_rate"):
			return float(entry["sample_rate"])
	return None


def Pick(path, stream=None):
	"""(recording, TTL folder, stream name, format): the one path and stream name; OpenEphysError otherwise."""
	if os.path.isdir(path) and (os.path.isfile(os.path.join(path, "states.npy")) or
			os.path.isfile(os.path.join(path, "channel_states.npy"))):
		folders = [(os.path.abspath(path), os.path.basename(os.path.dirname(os.path.abspath(path))),
			"0.6" if os.path.isfile(os.path.join(path, "states.npy")) else "0.5")]
		recordings = Recordings(path) or [os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(path))))]
		return (recordings[0],) + folders[0]
	recordings = Recordings(path)
	if not recordings:
		raise OpenEphysError("{}: no Open Ephys recording in it (a folder recording<N> with structure.oebin and "
			"events/)".format(path))
	if len(recordings) > 1:
		raise OpenEphysError("{}: {} Open Ephys recordings in it; give one of them:\n  {}".format(path,
			len(recordings), "\n  ".join(recordings)))
	recording = recordings[0]
	folders = TtlFolders(recording)
	if stream:
		folders = [f for f in folders if stream.lower() in f[1].lower()]
	streams = sorted(set(f[1] for f in folders))
	if not folders:
		raise OpenEphysError("{}: no TTL events{} (events/<stream>/TTL/states.npy). Did the Record Node record "
			"events?".format(recording, " for a stream named like {!r}".format(stream) if stream else ""))
	if len(streams) > 1:
		raise OpenEphysError("{}: TTL events of {} streams; say which (--oe-stream): {}".format(recording,
			len(streams), ", ".join(streams)))
	if len(folders) > 1:
		raise OpenEphysError("{}: {} TTL folders of stream {}: {}; give the folder itself".format(recording,
			len(folders), streams[0], ", ".join(os.path.basename(f[0]) for f in folders)))
	return (recording,) + folders[0]


def Span(recording, stream, fmt, rate):
	"""
	When a stream's recording started and ended, s on its own clock (sample number / rate): from the first and last sample
	numbers of its continuous data, and why they can't be read, each None without one: (span, unread). Neither when the
	Record Node saved no continuous data, or it wasn't copied.
	"""
	path = os.path.join(recording, "continuous", stream, "sample_numbers.npy" if fmt == "0.6" else "timestamps.npy")
	try:
		samples = np.load(path, mmap_mode="r") # a day's is 20 GB: only its ends are read
		if not len(samples):
			return None, None
		first, last = int(samples[0]), int(samples[-1])
		if last - first < len(samples) - 1: # a copy that stopped can leave the file at its full size, and zeros at its end
			raise ValueError("its last sample number, {}, can't be {:,} samples after its first, {}".format(last, len(samples) - 1, first))
		return (first / rate, (last + 1) / rate), None
	except FileNotFoundError:
		return None, None
	except (OSError, ValueError, EOFError, TypeError) as e:
		return None, "{}: {}".format(os.path.relpath(path, recording), e.strerror or e if isinstance(e, OSError) else e)


def ReadTtl(path, line=1, stream=None, sample_rate=None):
	"""
	(rises_s, falls_s, info): line's rises and falls, seconds on the stream's own clock (sample number / its rate),
	each fall the one after its rise. A fall before the first rise (the recording started in a pulse) and a last rise
	with no fall (it ended in one) are left out; a rise whose fall the file lacks gets NaN (campy-syncmatch then
	sets it aside as not the sync pulse's width). info: the recording, folder, stream, format, sample rate, line,
	first and last sample numbers of the line's edges, and span_s and span_unread, when the stream started and ended on that
	clock, or why that can't be read (Span).
	"""
	recording, folder, name, fmt = Pick(path, stream)
	if fmt == "0.6":
		states = np.load(os.path.join(folder, "states.npy")).astype(np.int64)
		samples = np.load(os.path.join(folder, "sample_numbers.npy")).astype(np.int64)
	else:
		states = np.load(os.path.join(folder, "channel_states.npy")).astype(np.int64)
		samples = np.load(os.path.join(folder, "timestamps.npy")).astype(np.int64) # sample numbers in 0.5.x
	if states.shape != samples.shape:
		raise OpenEphysError("{}: {} states but {} sample numbers".format(folder, len(states), len(samples)))
	rate = SampleRate(recording, folder, name)
	if sample_rate and rate and float(sample_rate) != rate:
		raise OpenEphysError("{}: its stream samples {:g} a second (structure.oebin), not --sample-rate {:g}".format(
			folder, rate, sample_rate))
	rate = rate or (float(sample_rate) if sample_rate else None)
	if not rate:
		raise OpenEphysError("{}: no sample rate for stream {} in structure.oebin: give --sample-rate".format(folder,
			name))
	lines = sorted(set(int(abs(s)) for s in np.unique(states)))
	order = np.argsort(samples, kind="stable")
	states, samples = states[order], samples[order]
	up, down = samples[states == line], samples[states == -line]
	if not len(up):
		raise OpenEphysError("{}: TTL line {} never went high; the lines with events: {}. Is the sync line wired to "
			"TTL input {}?".format(folder, line, ", ".join(str(x) for x in lines) or "none", line))
	down = down[down > up[0]]
	nxt = np.searchsorted(down, up, "right")
	fall = np.full(len(up), np.nan)
	has = nxt < len(down)
	fall[has] = down[nxt[has]]
	# The fall must come before the next rise, or the rise has none
	limit = np.r_[up[1:], np.iinfo(np.int64).max].astype(np.float64)
	fall[has & ~(fall < limit)] = np.nan
	if np.isnan(fall[-1]):
		up, fall = up[:-1], fall[:-1]
	span, unread = Span(recording, name, fmt, rate)
	info = dict(recording=recording, folder=folder, stream=name, format=fmt, sample_rate=rate, line=int(line),
		lines=lines, rises=int(len(up)), first_sample=int(up[0]) if len(up) else None,
		last_sample=int(up[-1]) if len(up) else None, span_s=span, span_unread=unread)
	return up / rate, fall / rate, info


def IsOpenEphys(path):
	"""Whether path is something ReadTtl reads (a folder, or structure.oebin)."""
	return os.path.isdir(path) or os.path.basename(path) == "structure.oebin"
