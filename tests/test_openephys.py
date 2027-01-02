"""campy-syncmatch on an Open Ephys GUI recording: the sync line read from a Record Node's TTL events."""

import csv, json, os

import numpy as np
import pytest

from campy import configurator, openephys, syncmatch
from campy.trigger import arduino, trigger

STREAM = "Acquisition_Board-100.Rhythm Data"


def real_sync_json(folder, fps=60):
	# sync.json as campy-acquire writes it (trigger.SaveStart with arduino.SyncRecord)
	params = dict(videoFolder=str(folder), startArduino=True, triggerController="arduino", syncPin=7, syncSeed=4242)
	trigger.SaveStart(params, ready=[], missing={}, startedNs=1, sync=arduino.SyncRecord(
		configurator.SyncSettings(params), fps))
	return str(folder / "sync.json")


def record_node(root, sync, streams=((STREAM, 30000.0),), seconds=120.0, offset_s=4.0, rate=1 + 37e-6, first=1_234_567,
		fmt="0.6", camera_line=2, sync_line=1, experiments=1, start_in_pulse=True):
	"""
	A Record Node folder as the Open Ephys GUI writes one (binary format): for each stream, structure.oebin's entries,
	continuous/<stream>/sample_numbers.npy (0.5.x's timestamps.npy, sample numbers too), and events/<stream>/TTL/ with the sync line on sync_line and the camera
	trigger (60 fps) on camera_line, on a clock running `rate` s per board s, board time 0 offset_s into the
	recording, sample numbers from first (acquisition started before recording). The line starts in a pulse that
	isn't the sync line's. Returns the sync pulses' (rises, falls) on the recorder (s) of the first stream.
	"""
	node = root / "Record Node 101"
	with open(sync) as f:
		plan = json.load(f)
	up, down = syncmatch.SyncEdges(plan, seconds * 1e6)
	cam = np.arange(0, seconds * 1e6, 16666) + 8333
	out = None
	for e in range(1, experiments + 1):
		rec = node / "experiment{}".format(e) / "recording1"
		oebin = {"GUI version": "0.6.7" if fmt == "0.6" else "0.5.5", "continuous": [], "events": [], "spikes": []}
		for name, hz in streams:
			# A TTL change is registered at the first sample on its new level, after the edge
			to_samples = lambda b_us: np.ceil((offset_s + rate * np.asarray(b_us) / 1e6) * hz).astype(np.int64) + first
			r, f, c = to_samples(up), to_samples(down), to_samples(cam)
			events = [(s, sync_line) for s in r] + [(s, -sync_line) for s in f]
			events += [(s, camera_line) for s in c] + [(s, -camera_line) for s in c + int(hz * 0.002)]
			if start_in_pulse:
				events += [(first + 10, -sync_line)] # the recording started while the line was high
			events.sort()
			samples = np.array([s for s, _ in events], np.int64)
			states = np.array([v for _, v in events], np.int16)
			cont = rec / "continuous" / name
			cont.mkdir(parents=True)
			np.save(cont / ("sample_numbers.npy" if fmt == "0.6" else "timestamps.npy"), np.arange(first, first + int(seconds * hz) + int(offset_s * hz) + 10,
				dtype=np.int64))
			oebin["continuous"].append({"folder_name": name + "/", "sample_rate": hz, "stream_name": name.split(".")[-1],
				"source_processor_name": name.split("-")[0], "num_channels": 16})
			ttl = rec / "events" / name / ("TTL" if fmt == "0.6" else "TTL_1")
			ttl.mkdir(parents=True)
			if fmt == "0.6":
				np.save(ttl / "states.npy", states)
				np.save(ttl / "sample_numbers.npy", samples)
				np.save(ttl / "timestamps.npy", (samples - first) / hz + 0.123) # another clock's seconds
			else:
				np.save(ttl / "channel_states.npy", states)
				np.save(ttl / "channels.npy", (np.abs(states) - 1).astype(np.int16))
				np.save(ttl / "timestamps.npy", samples) # sample numbers in 0.5.x
			np.save(ttl / "full_words.npy", np.zeros(len(states), np.uint64))
			oebin["events"].append({"folder_name": "{}/{}/".format(name, ttl.name), "sample_rate": hz,
				"stream_name": name.split(".")[-1], "type": "int16", "channel_name": "TTL Input"})
			if out is None:
				out = ((r - first) / hz, (f - first) / hz)
		(rec / "structure.oebin").write_text(json.dumps(oebin, indent=2))
	(node / "settings.xml").write_text("<SETTINGS/>")
	return node, out


@pytest.mark.parametrize("fmt", ["0.6", "0.5"])
def test_when_a_stream_started_and_ended_is_read_from_its_own_sample_numbers(tmp_path, fmt):
	# Acquisition had run for a while before the recording started, so neither is counted from 0
	node, _ = record_node(tmp_path, real_sync_json(tmp_path), seconds=60.0, first=3_000_000, fmt=fmt)
	info = openephys.ReadTtl(str(node))[2]
	samples = 60 * 30_000 + 4 * 30_000 + 10 # as record_node writes them
	assert info["span_s"] == (3_000_000 / 30_000, (3_000_000 + samples) / 30_000) and info["span_unread"] is None


def test_the_sync_line_on_ttl_1_matches_to_the_sample(tmp_path):
	sync = real_sync_json(tmp_path)
	node, (r, f) = record_node(tmp_path, sync)
	rises, falls, info = openephys.ReadTtl(str(node))
	assert info["stream"] == STREAM and info["sample_rate"] == 30000.0 and info["format"] == "0.6" and info["lines"] == [1, 2]
	assert len(rises) == len(r) # the cut pulse at the start left out; the camera line not taken for it
	assert np.allclose(rises - 1_234_567 / 30000, r) and np.allclose(falls - 1_234_567 / 30000, f)
	with open(sync) as fh:
		result = syncmatch.Match(rises, json.load(fh), falls)
	assert (result["pulse"] >= 0).sum() == len(r) and len(result["missing"]) == 0
	assert np.nanmax(np.abs(result["residual_us"])) <= 34 # within a sample at 30 kHz
	assert result["drift_ppm"] == pytest.approx(37, abs=1)


def test_campy_syncmatch_reads_a_record_node_from_its_command_line(tmp_path, capsys):
	sync = real_sync_json(tmp_path)
	node, (r, _) = record_node(tmp_path, sync)
	summary, rows = syncmatch.Run([str(node), "--sync", sync, "--frames", "100"])
	assert summary["matched"] == len(r) and summary["missing"] == 0 and summary["extra"] == 0
	assert os.path.isfile(node / "openephys_ttl1_syncmatch.json") and os.path.isfile(node / "openephys_ttl1_frames.csv")
	assert syncmatch.Main([str(node / "experiment1" / "recording1" / "structure.oebin"), "--sync", sync,
		"--out", str(tmp_path / "oe")]) == 0
	assert json.loads((tmp_path / "oe_syncmatch.json").read_text())["matched"] == len(r)


def test_frame_times_from_a_record_node_are_right_on_average_not_half_a_sample_late(tmp_path):
	# Open Ephys registers each TTL change at the first sample after it: taken there, the fit and every frame time
	# came out half a sample late (17 us at 30 kHz, a third of the 50 us target). campy-syncmatch takes the half
	# sample off its fit
	sync = real_sync_json(tmp_path)
	node, _ = record_node(tmp_path, sync)
	summary, _ = syncmatch.Run([str(node), "--sync", sync, "--frames", "7000"])
	with open(node / "openephys_ttl1_frames.csv") as f:
		frames = list(csv.DictReader(f))
	with open(sync) as fh:
		rule = syncmatch.FrameRule.Read(json.load(fh))
	k = np.array([int(r["frame"]) for r in frames])
	got_s = np.array([float(r["recorder_s"]) for r in frames])
	true_s = 1_234_567 / 30000 + 4.0 + (1 + 37e-6) * rule.RiseUs(k) / 1e6 # record_node's clock, from sample 0
	err_us = (got_s - true_s) * 1e6
	assert abs(err_us.mean()) < 3 # a tenth of a sample; +16.7 us before
	assert summary["edge_rounding_us"] == pytest.approx(16.667, abs=1e-3) and summary["sample_rate_hz"] == 30000


def test_every_way_of_naming_the_recording_reads_the_same(tmp_path):
	sync = real_sync_json(tmp_path)
	node, _ = record_node(tmp_path, sync)
	rec = node / "experiment1" / "recording1"
	want = openephys.ReadTtl(str(node))[0]
	for path in (node / "experiment1", rec, rec / "structure.oebin", rec / "events" / STREAM / "TTL"):
		assert np.array_equal(openephys.ReadTtl(str(path))[0], want), path


def test_a_probe_with_two_streams_needs_one_named(tmp_path):
	sync = real_sync_json(tmp_path)
	streams = (("Neuropix-PXI-100.ProbeA-AP", 30000.0), ("Neuropix-PXI-100.ProbeA-LFP", 2500.0))
	node, (r, _) = record_node(tmp_path, sync, streams=streams)
	with pytest.raises(openephys.OpenEphysError, match="2 streams.*ProbeA-AP, .*ProbeA-LFP"):
		openephys.ReadTtl(str(node))
	ap = openephys.ReadTtl(str(node), stream="ProbeA-AP")
	lfp = openephys.ReadTtl(str(node), stream="lfp")
	assert ap[2]["sample_rate"] == 30000.0 and lfp[2]["sample_rate"] == 2500.0
	assert len(ap[0]) == len(lfp[0]) == len(r)
	with pytest.raises(openephys.OpenEphysError, match="named like 'ProbeB'"):
		openephys.ReadTtl(str(node), stream="ProbeB")


def test_each_stream_of_a_record_node_keeps_its_own_results(tmp_path):
	# Two probes, each on its own sample clock, matched one after the other (--oe-stream): both runs wrote
	# openephys_ttl1_*, so the second replaced the first's frame times, and nothing said whose the files left were
	sync = real_sync_json(tmp_path)
	names = ["Neuropix-PXI-100.ProbeA-AP", "Neuropix-PXI-100.ProbeB-AP"]
	node, _ = record_node(tmp_path, sync, streams=[(n, 30000.0) for n in names])
	ttl = node / "experiment1" / "recording1" / "events" / names[1] / "TTL"
	np.save(ttl / "sample_numbers.npy", np.load(ttl / "sample_numbers.npy") + 9_000_000) # ProbeB's counter, 300 s on
	first, _ = syncmatch.Run([str(node), "--sync", sync, "--oe-stream", "ProbeA", "--frames", "500"])
	written = {p.name: p.read_bytes() for p in node.glob("openephys_ttl1_*")}
	assert sorted(written) == sorted("openephys_ttl1_{}{}".format(names[0], end) for end in ("_syncmatch.csv",
		"_syncmatch.json", "_frames.csv"))
	second, _ = syncmatch.Run([str(node), "--sync", sync, "--oe-stream", "ProbeB", "--frames", "500"])
	assert second["recorder_s_at_board_0"] - first["recorder_s_at_board_0"] == pytest.approx(300, abs=1e-3)
	assert {n: (node / n).read_bytes() for n in written} == written # ProbeA's, untouched
	assert len(list(node.glob("openephys_ttl1_*"))) == 6
	for name, summary in zip(names, (first, second)): # each summary names the stream whose clock its times are on
		said = json.loads((node / "openephys_ttl1_{}_syncmatch.json".format(name)).read_text())
		assert said["stream"] == name and said["line"] == 1
		assert said["recorder_s_at_board_0"] == summary["recorder_s_at_board_0"]


def test_a_recording_with_one_stream_keeps_its_file_names_and_out_still_decides(tmp_path):
	sync = real_sync_json(tmp_path)
	node, _ = record_node(tmp_path, sync)
	syncmatch.Run([str(node), "--sync", sync, "--frames", "100"])
	assert sorted(p.name for p in node.glob("openephys_*")) == ["openephys_ttl1_frames.csv",
		"openephys_ttl1_syncmatch.csv", "openephys_ttl1_syncmatch.json"]
	assert json.loads((node / "openephys_ttl1_syncmatch.json").read_text())["stream"] == STREAM
	syncmatch.Run([str(node), "--sync", sync, "--out", str(tmp_path / "mine")])
	assert json.loads((tmp_path / "mine_syncmatch.json").read_text())["stream"] == STREAM
	assert len(list(node.glob("openephys_*"))) == 3


def test_the_older_binary_format(tmp_path):
	# GUI 0.5.x: channel_states.npy, and sample numbers in timestamps.npy, in TTL_1
	sync = real_sync_json(tmp_path)
	node, (r, _) = record_node(tmp_path, sync, fmt="0.5")
	rises, _, info = openephys.ReadTtl(str(node))
	assert info["format"] == "0.5" and np.allclose(rises - 1_234_567 / 30000, r)


def test_the_sync_line_on_another_ttl_input(tmp_path):
	sync = real_sync_json(tmp_path)
	node, (r, _) = record_node(tmp_path, sync, sync_line=3, camera_line=1)
	with pytest.raises(SystemExit): # line 1 is the camera trigger here: no stretch of the plan in it
		syncmatch.Run([str(node), "--sync", sync])
	summary, _ = syncmatch.Run([str(node), "--sync", sync, "--oe-line", "3"])
	assert summary["matched"] == len(r)


def test_what_it_refuses_says_why(tmp_path):
	sync = real_sync_json(tmp_path)
	node, _ = record_node(tmp_path, sync, sync_line=4, camera_line=2)
	with pytest.raises(openephys.OpenEphysError, match="line 1 never went high; the lines with events: 2, 4"):
		openephys.ReadTtl(str(node))
	with pytest.raises(openephys.OpenEphysError, match="not --sample-rate 25000"):
		openephys.ReadTtl(str(node), line=4, sample_rate=25000)
	empty = tmp_path / "empty"
	empty.mkdir()
	with pytest.raises(openephys.OpenEphysError, match="no Open Ephys recording"):
		openephys.ReadTtl(str(empty))
	two = tmp_path / "two"
	two.mkdir()
	record_node(two, sync, experiments=2)
	with pytest.raises(openephys.OpenEphysError, match="2 Open Ephys recordings"):
		openephys.ReadTtl(str(two))
	assert len(openephys.ReadTtl(str(two / "Record Node 101" / "experiment2"))[0]) > 50


def test_a_rise_whose_fall_is_missing_is_set_aside_not_paired_with_the_next(tmp_path):
	sync = real_sync_json(tmp_path)
	node, (r, _) = record_node(tmp_path, sync, start_in_pulse=False)
	ttl = node / "experiment1" / "recording1" / "events" / STREAM / "TTL"
	states, samples = np.load(ttl / "states.npy"), np.load(ttl / "sample_numbers.npy")
	falls = np.flatnonzero(states == -1)
	keep = np.ones(len(states), bool)
	keep[falls[10]] = False # the 11th pulse's fall lost
	np.save(ttl / "states.npy", states[keep])
	np.save(ttl / "sample_numbers.npy", samples[keep])
	rises, f, _ = openephys.ReadTtl(str(node))
	assert np.isnan(f[10]) and not np.isnan(f[11])
	with open(sync) as fh:
		result = syncmatch.Match(rises, json.load(fh), f)
	assert result["pulse"][10] == -1 and (result["pulse"] >= 0).sum() == len(r) - 1


GUI_RECORDING = os.path.join(os.path.dirname(__file__), "data", "openephys-gui-1.1.0", "Record Node 101")


def test_a_recording_written_by_the_open_ephys_gui_itself():
	# structure.oebin and the TTL folder exactly as Open Ephys GUI 1.1.0 wrote them (its Acquisition Board stream,
	# a square wave on TTL line 1 at 0.5 Hz; the continuous data left out): the folder names, the 1-based lines and
	# the sample rate are the GUI's own, not this file's guess at them
	assert openephys.IsOpenEphys(GUI_RECORDING)
	rises, falls, info = openephys.ReadTtl(GUI_RECORDING)
	assert info["stream"] == "Acquisition_Board-100.acquisition_board" and info["sample_rate"] == 30000
	np.testing.assert_array_equal(np.rint(rises * 30000), [29999, 89999])
	np.testing.assert_array_equal(np.rint(falls * 30000), [59999, 119999])
	with pytest.raises(openephys.OpenEphysError, match="line 2 never went high; the lines with events: 1"):
		openephys.ReadTtl(GUI_RECORDING, line=2)
