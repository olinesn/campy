"""Property tests (Hypothesis) for campy/openephys.py's ReadTtl: one TTL line's rises and falls, read from a Record
Node's binary format as the Open Ephys GUI writes it (0.6 and later: states.npy and sample_numbers.npy; 0.5:
channel_states.npy and sample numbers in timestamps.npy), in folders named as people name them, by every path that
names the recording. The rules come from the module's docstring and ReadTtl's: run with HYPOTHESIS_PROFILE=explore
for many more random inputs (docs/development.md)."""

import copy
import json
import os
import shutil
import tempfile

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from campy import openephys

# The Open Ephys GUI 1.1.0's own recording (tests/data): its structure.oebin is the model for the generated ones
GUI_NODE = os.path.join(os.path.dirname(__file__), "data", "openephys-gui-1.1.0", "Record Node 101")
with open(os.path.join(GUI_NODE, "experiment1", "recording1", "structure.oebin"), encoding="utf-8") as _f:
	GUI_OEBIN = json.load(_f)

WINDOWS = os.name == "nt"
# Folders a recording sits in, as people name them: glob characters (brackets, *, ?, braces), spaces, accents, other
# scripts. A plain one first: Hypothesis shrinks toward it. Windows can't hold * or ? in a name
PARENTS = st.sampled_from(["data", "M12 [ChR2]", "day 1 (pilot)", "Ratón_03", "[draft]", "rec*1", "what?", "a{b,c}",
	"日本語", "x" * 40]).filter(lambda n: not (WINDOWS and set(n) & set("*?")))
# Streams' folder names as the GUI makes them (<processor>-<id>.<stream>), and 0.5's (<processor>-<id>.<subprocessor>)
STREAMS = st.sampled_from(["Acquisition_Board-100.acquisition_board", "Rhythm_FPGA-100.0", "Neuropix-PXI-100.ProbeA-AP",
	"OneBox-100.ProbeA [AP]"])
RATES = st.one_of(st.sampled_from([30000.0, 2500.0, 40000.0, 25000.0, 1000.0]), st.floats(100, 100_000))


@st.composite
def ttl_events(draw):
	"""
	Every TTL line's changes as the Record Node keeps them, in time order: [(sample, line, high)]. Each line's changes
	at samples of their own, starting high or low (a recording can start in a pulse), with now and then one the file
	lacks; lines may change at the same sample, in any order. Sample numbers count from the start of acquisition, so
	a recording's first can be large.
	"""
	first = draw(st.one_of(st.just(0), st.integers(0, 10**11)))
	events = []
	for line in sorted(draw(st.sets(st.integers(1, 8), min_size=1, max_size=3))):
		n = draw(st.integers(0, 30))
		gaps = draw(st.lists(st.one_of(st.integers(1, 100_000), st.just(1000)), min_size=n, max_size=n))
		starts_high = draw(st.booleans())
		lost = draw(st.sets(st.integers(0, max(0, n - 1)), max_size=3)) if n else set()
		sample = first
		for i, gap in enumerate(gaps):
			sample += gap
			if i not in lost:
				events.append((sample, line, (i % 2 == 0) == starts_high))
	ties = draw(st.permutations(range(len(events))))
	return [e for _, e in sorted(zip(ties, events), key=lambda te: (te[1][0], te[0]))]


def write_recording(root, events, stream, rate, fmt, in_oebin="both", experiment=1, recording=1, order=None,
		more_streams=(), ttl=True):
	"""
	A Record Node folder holding one recording with these TTL events of one stream, as the GUI writes it. in_oebin:
	which of structure.oebin's entries for the stream give its sample rate ("both", "events", "continuous" or
	"none"). order: the events' order in the files (time order if None). more_streams: [(stream, events)] of other
	streams in the recording. ttl=False: a recording with no events folder at all (continuous data only).
	"""
	node = os.path.join(root, "Record Node 101")
	rec = os.path.join(node, "experiment{}".format(experiment), "recording{}".format(recording))
	os.makedirs(rec)
	oebin = copy.deepcopy(GUI_OEBIN)
	oebin["GUI version"] = "1.1.0" if fmt == "0.6" else "0.5.5"
	continuous, event = oebin["continuous"][0], oebin["events"][0]
	oebin["continuous"], oebin["events"] = [], [] if not ttl else [oebin["events"][1]]
	folder = None
	for i, (name, its) in enumerate([(stream, events)] + list(more_streams)):
		os.makedirs(os.path.join(rec, "continuous", name))
		oebin["continuous"].append(dict(continuous, folder_name=name + "/", sample_rate=rate))
		if in_oebin in ("events", "none"):
			del oebin["continuous"][-1]["sample_rate"]
		if ttl:
			ttl_folder = write_ttl(rec, name, its, rate, fmt, order if i == 0 else None)
			oebin["events"].append(dict(event, folder_name="{}/{}/".format(name, os.path.basename(ttl_folder)),
				sample_rate=rate))
			if in_oebin in ("continuous", "none"):
				del oebin["events"][-1]["sample_rate"]
			folder = folder or ttl_folder
	if ttl:
		os.makedirs(os.path.join(rec, "events", "MessageCenter"))
	with open(os.path.join(rec, "structure.oebin"), "w", encoding="utf-8") as f:
		json.dump(oebin, f, indent=2)
	return node, rec, folder


def write_ttl(rec, stream, events, rate, fmt, order=None):
	"""A stream's TTL folder with these events, in time order or in the order given; its path."""
	ttl = os.path.join(rec, "events", stream, "TTL" if fmt == "0.6" else "TTL_1")
	os.makedirs(ttl)
	samples = np.array([s for s, _, _ in events], np.int64)
	states = np.array([line if high else -line for _, line, high in events], np.int16)
	words, word = [], 0
	for _, line, high in events:
		word = word | (1 << (line - 1)) if high else word & ~(1 << (line - 1))
		words.append(word)
	if order is not None:
		samples, states, words = samples[order], states[order], [words[i] for i in order]
	if fmt == "0.6":
		np.save(os.path.join(ttl, "states.npy"), states)
		np.save(os.path.join(ttl, "sample_numbers.npy"), samples)
		np.save(os.path.join(ttl, "timestamps.npy"), samples / rate - 4.0) # synchronised: another clock's seconds
		np.save(os.path.join(ttl, "full_words.npy"), np.array(words, np.uint64))
	else:
		np.save(os.path.join(ttl, "channel_states.npy"), states)
		np.save(os.path.join(ttl, "timestamps.npy"), samples) # sample numbers, in 0.5.x
		np.save(os.path.join(ttl, "channels.npy"), np.abs(states))
		np.save(os.path.join(ttl, "full_words.npy"), np.array(words, np.uint64))
	return ttl


def reference(events, line):
	"""
	The line's (rises, falls) in samples, by ReadTtl's rule walked one change at a time: each rise's fall is the line's
	next change if that is a fall (None if it is a rise, or the file ends); a fall before the first rise is no one's;
	a last rise with no fall is left out.
	"""
	mine = [(s, high) for s, l, high in events if l == line]
	rises, falls = [], []
	for i, (s, high) in enumerate(mine):
		if high:
			after = mine[i + 1] if i + 1 < len(mine) else None
			rises.append(s)
			falls.append(after[0] if after is not None and not after[1] else None)
	if rises and falls[-1] is None:
		rises, falls = rises[:-1], falls[:-1]
	return rises, falls


@given(events=ttl_events(), parent=PARENTS, stream=STREAMS, rate=RATES, fmt=st.sampled_from(["0.6", "0.5"]),
	pick=st.integers(0, 8), experiment=st.integers(1, 3), recording=st.integers(1, 3),
	by=st.sampled_from(["node", "experiment", "recording", "oebin", "ttl"]), data=st.data())
def test_a_lines_rises_and_falls_are_read_as_the_gui_recorded_them(events, parent, stream, rate, fmt, pick, experiment,
		recording, by, data):
	# Whatever the folder is called and whichever path names the recording: each rise of the line in seconds on the
	# stream's clock (sample number / its rate), each with the line's next change if that is a fall, else NaN; the
	# line's other changes, and every other line's, left out. A line that never went high is refused, with the lines
	# that did. The events' order in the files changes nothing (ReadTtl puts them in time order)
	lines = sorted(set(line for _, line, _ in events))
	line = lines[pick % len(lines)] if lines and pick < 8 else pick % 8 + 1 # one with changes, or any
	with tempfile.TemporaryDirectory() as tmp:
		root = os.path.join(tmp, parent)
		order = data.draw(st.one_of(st.none(), st.permutations(range(len(events)))))
		node, rec, ttl = write_recording(root, events, stream, rate, fmt, experiment=experiment, recording=recording,
			order=order)
		path = dict(node=node, experiment=os.path.dirname(rec), recording=rec, oebin=os.path.join(rec, "structure.oebin"),
			ttl=ttl)[by]
		if not any(l == line and high for _, l, high in events):
			with pytest.raises(openephys.OpenEphysError) as e:
				openephys.ReadTtl(path, line=line)
			assert "never went high" in str(e.value)
			assert ", ".join(str(x) for x in lines) in str(e.value)
			return
		rises_s, falls_s, info = openephys.ReadTtl(path, line=line)
		assert os.path.samefile(info["recording"], rec) and os.path.samefile(info["folder"], ttl)
	rises, falls = reference(events, line)
	assert np.array_equal(rises_s, np.array(rises, np.int64) / rate)
	assert np.array_equal(falls_s, np.array([np.nan if f is None else f for f in falls], np.float64) / rate,
		equal_nan=True)
	assert info["line"] == line and info["lines"] == lines and info["rises"] == len(rises)
	assert info["sample_rate"] == rate and info["format"] == fmt and info["stream"] == stream
	assert info["first_sample"] == (rises[0] if rises else None)
	assert info["last_sample"] == (rises[-1] if rises else None)


@given(events=ttl_events(), rate=RATES, where=st.sampled_from(["both", "events", "continuous", "none"]),
	given_rate=st.sampled_from(["none", "same", "other"]))
def test_the_sample_rate_comes_from_structure_oebin_and_a_different_one_given_is_refused(events, rate, where,
		given_rate):
	# structure.oebin's rate for the stream (its TTL events' entry, else its continuous data's); --sample-rate when
	# it has none; the two differing, or neither, refused
	in_oebin = where != "none"
	sample_rate = dict(none=None, same=rate, other=rate * 2 + 1)[given_rate]
	line = events[0][1] if events else 1
	if not any(l == line and high for _, l, high in events):
		events = events + [(10**12, line, True), (10**12 + 5, line, False)]
	with tempfile.TemporaryDirectory() as tmp:
		_, rec, _ = write_recording(tmp, events, "Rhythm_FPGA-100.0", rate, "0.6", in_oebin=where)
		if (in_oebin and given_rate == "other") or (not in_oebin and given_rate == "none"):
			with pytest.raises(openephys.OpenEphysError):
				openephys.ReadTtl(rec, line=line, sample_rate=sample_rate)
			return
		rises_s, _, info = openephys.ReadTtl(rec, line=line, sample_rate=sample_rate)
	used = rate if in_oebin or given_rate == "same" else sample_rate
	assert info["sample_rate"] == used
	assert np.array_equal(rises_s, np.array(reference(events, line)[0], np.int64) / used)


@given(parent=PARENTS, deeper=st.lists(PARENTS, max_size=1 if WINDOWS else 2), # Windows: paths under 260 characters
	by=st.sampled_from(["node", "experiment", "recording", "oebin", "ttl", "above"]))
def test_the_guis_own_recording_reads_the_same_wherever_it_is_and_by_any_path(parent, deeper, by):
	# The Open Ephys GUI 1.1.0's own recording (tests/data), copied into folders named with glob characters and
	# more: every path that names it reads the same rises and falls as it does where it is
	want = openephys.ReadTtl(GUI_NODE)
	with tempfile.TemporaryDirectory() as tmp:
		above = os.path.join(tmp, parent, *deeper)
		node = os.path.join(above, "Record Node 101")
		shutil.copytree(GUI_NODE, node)
		rec = os.path.join(node, "experiment1", "recording1")
		path = dict(above=above, node=node, experiment=os.path.dirname(rec), recording=rec,
			oebin=os.path.join(rec, "structure.oebin"),
			ttl=os.path.join(rec, "events", "Acquisition_Board-100.acquisition_board", "TTL"))[by]
		got = openephys.ReadTtl(path)
	assert np.array_equal(got[0], want[0]) and np.array_equal(got[1], want[1], equal_nan=True)
	assert {k: v for k, v in got[2].items() if k not in ("recording", "folder")} == \
		{k: v for k, v in want[2].items() if k not in ("recording", "folder")}


def some_events(line=1, n=6, first=1000):
	# A plain pulse train on one line: rises every 1000 samples, 200 samples high
	return [e for k in range(n) for e in ((first + 1000 * k, line, True), (first + 1000 * k + 200, line, False))]


@given(parent=PARENTS, where=st.lists(st.tuples(st.integers(1, 3), st.integers(1, 3), st.booleans()), min_size=2,
	max_size=3, unique_by=lambda w: w[:2]))
def test_a_folder_holding_several_recordings_is_refused_naming_each_never_guessed(parent, where):
	# "When it holds more than one recording ..., say which; this never guesses": a Record Node (or a folder above
	# it) holding several recordings, with events or with continuous data only, is refused, naming every one; each
	# recording that has events reads as its own
	with tempfile.TemporaryDirectory() as tmp:
		root = os.path.join(tmp, parent)
		recs = []
		for k, (experiment, recording, has_events) in enumerate(where):
			_, rec, _ = write_recording(root, some_events(first=1000 + k), "Rhythm_FPGA-100.0", 30000.0, "0.6",
				experiment=experiment, recording=recording, ttl=has_events)
			recs.append((rec, has_events, 1000 + k))
		for path in (root, os.path.join(root, "Record Node 101")):
			with pytest.raises(openephys.OpenEphysError) as e:
				openephys.ReadTtl(path)
			assert "{} Open Ephys recordings".format(len(recs)) in str(e.value)
			assert all(rec in str(e.value) for rec, _, _ in recs)
		for rec, has_events, first in recs:
			if has_events:
				assert openephys.ReadTtl(rec)[2]["first_sample"] == first
			else:
				with pytest.raises(openephys.OpenEphysError):
					openephys.ReadTtl(rec)


@given(parts=st.permutations(["ProbeA-AP", "ProbeA-LFP", "acquisition_board"]), which=st.integers(0, 2),
	case=st.sampled_from([str, str.lower, str.upper, str.swapcase]))
def test_a_recording_with_several_streams_reads_the_one_named_in_any_case(parts, which, case):
	# Several streams with TTL events: refused unless one is named (--oe-stream: part of its folder's name, in any
	# case), and then that stream's events, its own
	streams = ["Neuropix-PXI-100." + p if "Probe" in p else "Acquisition_Board-100." + p for p in parts]
	with tempfile.TemporaryDirectory() as tmp:
		_, rec, _ = write_recording(tmp, some_events(first=100), streams[0], 30000.0, "0.6",
			more_streams=[(s, some_events(first=100 + 10 * i)) for i, s in enumerate(streams[1:], 1)])
		with pytest.raises(openephys.OpenEphysError) as e:
			openephys.ReadTtl(rec)
		assert "3 streams" in str(e.value)
		_, _, info = openephys.ReadTtl(rec, stream=case(parts[which]))
	assert info["stream"] == streams[which] and info["first_sample"] == 100 + 10 * which


@given(events=ttl_events().filter(lambda e: len(e) > 3), cut=st.integers(1, 3), which=st.sampled_from(["states",
	"samples"]), fmt=st.sampled_from(["0.6", "0.5"]))
def test_a_ttl_folder_whose_files_differ_in_length_is_refused(events, cut, which, fmt):
	# A write cut short (the GUI stopped mid-file) can leave the states and the sample numbers of different lengths:
	# refused, saying both, never paired up wrongly or failing with another error
	with tempfile.TemporaryDirectory() as tmp:
		_, rec, ttl = write_recording(tmp, events, "Rhythm_FPGA-100.0", 30000.0, fmt)
		name = {("0.6", "states"): "states.npy", ("0.6", "samples"): "sample_numbers.npy",
			("0.5", "states"): "channel_states.npy", ("0.5", "samples"): "timestamps.npy"}[fmt, which]
		path = os.path.join(ttl, name)
		np.save(path, np.load(path)[:-cut])
		with pytest.raises(openephys.OpenEphysError) as e:
			openephys.ReadTtl(rec, line=events[0][1])
	n, m = (len(events) - cut, len(events)) if which == "states" else (len(events), len(events) - cut)
	assert "{} states but {} sample numbers".format(n, m) in str(e.value)
