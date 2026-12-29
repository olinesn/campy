"""campy-rules (campy/rules.py): rules on campy-live's results, and the outputs board they switch.

The rules run on rows made here, as campy-live makes them (campy/live.py's
RowType): 3 cameras, 3 animals, nodes nose, head, tail. The live tests read a
real results feed (campy/liveresults.py) and, for the board, the sketch
itself in real time on a pseudo-terminal (tests/arduino_sim live), with a
simulated 60 Hz camera trigger.
"""

import json, os, signal, subprocess, sys, threading, time, types

import numpy as np
import pytest

from campy import clock, live, livefeed, liveresults, rules
from campy.trigger import outputs

from simboard import VIA, SimBoard, through
from test_livefeed import name

NODES = ["nose", "head", "tail"]
CAMERAS = ["cam0", "cam1", "cam2"]
ROW = live.RowType(3, 3, 3, 3)
ROW2D = live.RowType(3, 3, 3, 0)


def desc(animals=3):
	fields = (ROW if animals else ROW2D).names
	return rules.Description(CAMERAS, NODES, animals, fields, 60.0)


def make_row(frame, points=None, t_ns=None, keypoints=None, found=None, members=None, row_type=ROW):
	"""
	points: {animal: {node: [x, y, z]}}; the others NaN. keypoints: {(camera,
	instance): {node: [x, y]}}.
	"""
	row = np.zeros((), row_type)
	row["frame"] = frame
	t = int(t_ns if t_ns is not None else frame * 16_666_667)
	row["host_ns"] = [t - 300_000, t - 100_000, t]
	row["done_ns"] = t + 5_000_000
	for f in ("keypoints", "centroids", "peak_vals", "centroid_vals"):
		row[f] = np.nan
	for (c, i), nodes in (keypoints or {}).items():
		for node, p in nodes.items():
			row["keypoints"][c, i, NODES.index(node)] = p
	row["found"] = found if found is not None else [3, 3, 3]
	if "points3d" in row_type.names:
		row["pose3d_ns"] = t + 6_000_000
		row["points3d"] = np.nan
		row["members"] = members if members is not None else np.tile(np.arange(3)[:, None], (1, 3))
		for a, nodes in (points or {}).items():
			for node, p in nodes.items():
				row["points3d"][a, NODES.index(node)] = p
	return row


def build(config, d=None):
	return rules.Rules(config, d or desc())


OUT = {"laser": {"channel": 2, "pin": 4}, "reward": {"channel": 3, "pin": 5, "pulse_ms": 50},
	"blue": {"channel": 0, "pin": 2, "group": 1, "train": {"every": 2, "phase": 1, "width_us": 3000}},
	"violet": {"channel": 1, "pin": 3, "group": 1, "train": {"every": 2, "phase": 0, "width_us": 3000},
		"run": "session"}}
NEST = {"box": [[0, 0, 0], [100, 100, 50]]}


def steps(r, rows, step_ms=16.666667):
	# Each row's commands' texts, by row
	out = []
	for i, row in enumerate(rows):
		values, commands = r.Step(row, int(i * step_ms * 1e6))
		out.append([c[3] for c in commands])
	return out


# ---------------------------------------------------------------- conditions

def test_inside_a_box_switches_a_level_on_and_off():
	r = build({"outputs": OUT, "regions": {"nest": NEST},
		"rules": [{"name": "m2", "when": {"inside": {"region": "nest", "animal": 2, "node": "nose"}}, "do": {"output": "laser"}}]})
	inside, outside = {2: {"nose": [50, 50, 10]}}, {2: {"nose": [150, 50, 10]}}
	got = steps(r, [make_row(1, outside), make_row(2, inside), make_row(3, inside), make_row(4, outside)])
	assert got == [[], ["on 2"], [], ["off 2"]]


def test_identity_matters():
	# Mouse 1 in the nest: a rule for mouse 2 doesn't hold; one for any does
	r = build({"outputs": OUT, "regions": {"nest": NEST},
		"rules": [{"name": "m2", "when": {"inside": {"region": "nest", "animal": 2, "node": "nose"}}, "do": {"output": "laser"}},
			{"name": "any", "when": {"inside": {"region": "nest", "animal": "any", "node": "nose"}},
			"do": {"output": "reward"}}]})
	pts = {0: {"nose": [500, 0, 0]}, 1: {"nose": [50, 50, 10]}, 2: {"nose": [150, 50, 10]}}
	assert steps(r, [make_row(1, pts)]) == [["pulse 3 50000"]]


def test_debounce_enter_and_exit():
	r = build({"outputs": OUT, "regions": {"nest": NEST}, "rules": [{"name": "m", "enter_ms": 40, "exit_ms": 40,
		"when": {"inside": {"region": "nest", "animal": 0, "node": "nose"}}, "do": {"output": "laser"}}]})
	i, o = {0: {"nose": [50, 50, 10]}}, {0: {"nose": [150, 50, 10]}}
	# 16.7 ms apart: in for 1 set (a blip: nothing), then 3 sets (on at the third, 33 ms... 50 ms in)
	seq = [o, i, o, i, i, i, i, o, i, o, o, o, o]
	got = steps(r, [make_row(k + 1, p) for k, p in enumerate(seq)])
	assert got.index(["on 2"]) == 6 # true since set 3 (index 3): 40 ms later is set 6
	assert got.index(["off 2"]) == 12 # false since 9; held through the blip at 8
	assert sum(len(g) for g in got) == 2


def test_margin_is_hysteresis():
	r = build({"outputs": OUT, "regions": {"nest": NEST}, "rules": [{"name": "m",
		"when": {"inside": {"region": "nest", "animal": 0, "node": "nose", "margin": 10}}, "do": {"output": "laser"}}]})
	at = lambda x: {0: {"nose": [x, 50, 10]}}
	got = steps(r, [make_row(1, at(105)), make_row(2, at(95)), make_row(3, at(105)), make_row(4, at(112))])
	assert got == [[], ["on 2"], [], ["off 2"]]


def test_missing_data_holds_then_switches_off_never_on():
	r = build({"outputs": OUT, "regions": {"nest": NEST}, "rules": [{"name": "m", "missing_ms": 50,
		"when": {"inside": {"region": "nest", "animal": 0, "node": "nose"}}, "do": {"output": "laser"}}]})
	i = {0: {"nose": [50, 50, 10]}}
	# unseen from the start: never on
	assert steps(r, [make_row(k, None) for k in range(1, 6)]) == [[]] * 5
	r = build({"outputs": OUT, "regions": {"nest": NEST}, "rules": [{"name": "m", "missing_ms": 45,
		"when": {"inside": {"region": "nest", "animal": 0, "node": "nose"}}, "do": {"output": "laser"}}]})
	got = steps(r, [make_row(1, i)] + [make_row(k, None) for k in range(2, 8)])
	assert got[0] == ["on 2"]
	assert got.index(["off 2"]) == 3 # last known at 0 ms: held at 16.7 and 33.3 ms, false at 50 > 45


def test_near_two_mice_with_leave():
	r = build({"outputs": OUT, "rules": [{"name": "n2n", "when": {"near": {"a": {"animal": "any", "node": "nose"},
		"b": {"animal": "other", "node": "nose"}, "within": 15, "leave": 25}}, "do": {"output": "laser"}}]})
	def pts(d):
		return {0: {"nose": [0, 0, 0]}, 1: {"nose": [d, 0, 0]}, 2: {"nose": [500, 0, 0]}}
	got = steps(r, [make_row(1, pts(30)), make_row(2, pts(10)), make_row(3, pts(20)), make_row(4, pts(26))])
	assert got == [[], ["on 2"], [], ["off 2"]]


def test_near_same_animal_and_mean_of_nodes():
	# Nose to tail of one mouse (curled up), and the mean of nodes
	r = build({"outputs": OUT, "rules": [{"name": "curl", "when": {"near": {"a": {"animal": 1, "node": "nose"},
		"b": {"animal": "same", "node": "tail"}, "within": 20}}, "do": {"output": "laser"}},
		{"name": "center", "when": {"near": {"a": {"animal": 0, "node": ["nose", "tail"]},
		"b": {"animal": 2, "node": "all"}, "within": 5}}, "do": {"output": "reward"}}]})
	p = {0: {"nose": [0, 0, 0], "tail": [10, 0, 0]}, 1: {"nose": [0, 0, 0], "tail": [10, 0, 0]},
		2: {"nose": [4, 0, 0], "head": [5, 0, 0], "tail": [6, 0, 0]}}
	assert steps(r, [make_row(1, p)]) == [["on 2", "pulse 3 50000"]]


def test_sphere_cylinder_and_combinators():
	r = build({"outputs": OUT, "regions": {"port": {"sphere": {"center": [0, 0, 0], "radius": 10}},
		"arena": {"cylinder": {"center": [0, 0], "radius": 100, "z": [0, 50]}}},
		"rules": [{"name": "c", "when": {"all": [{"inside": {"region": "arena", "animal": 0, "node": "nose"}},
			{"not": {"inside": {"region": "port", "animal": 0, "node": "nose"}}}]}, "do": {"output": "laser"}}]})
	at = lambda p: {0: {"nose": p}}
	got = steps(r, [make_row(1, at([5, 0, 5])), make_row(2, at([50, 0, 5])), make_row(3, at([50, 0, 80]))])
	assert got == [[], ["on 2"], ["off 2"]]


def test_a_camera_polygon_without_calibration():
	# 2D only: per camera, on the detections (any animal)
	d = desc(animals=0)
	r = build({"outputs": OUT, "regions": {"door": {"camera": "cam1", "polygon": [[0, 0], [100, 0], [100, 100], [0, 100]]}},
		"rules": [{"name": "door", "when": {"inside": {"region": "door", "node": "head"}}, "do": {"output": "laser"}}]}, d)
	row_in = make_row(1, keypoints={(1, 0): {"head": [500, 500]}, (1, 1): {"head": [50, 50]}}, found=[0, 2, 0],
		row_type=ROW2D)
	row_out = make_row(2, keypoints={(1, 0): {"head": [500, 500]}, (1, 1): {"head": [150, 50]}}, found=[0, 2, 0],
		row_type=ROW2D)
	assert steps(r, [row_in, row_out]) == [["on 2"], ["off 2"]]


def test_identity_in_one_camera_uses_its_members():
	# Animal 2 is camera 0's detection 1
	r = build({"outputs": OUT, "regions": {"door": {"camera": "cam0", "polygon": [[0, 0], [100, 0], [100, 100], [0, 100]]}},
		"rules": [{"name": "d", "when": {"inside": {"region": "door", "animal": 2, "node": "nose"}}, "do": {"output": "laser"}}]})
	members = np.full((3, 3), -1)
	members[2, 0] = 1
	row = make_row(1, keypoints={(0, 0): {"nose": [500, 500]}, (0, 1): {"nose": [50, 50]}}, members=members)
	assert steps(r, [row]) == [["on 2"]]


def test_refractory_and_pulse():
	r = build({"outputs": OUT, "rules": [{"name": "t", "refractory_s": 0.1, "when": {"test": {"every": 2}},
		"do": {"output": "reward"}}]})
	got = steps(r, [make_row(k) for k in range(1, 15)])
	# true on even frames; a start at most every 100 ms (6 sets)
	starts = [i for i, g in enumerate(got) if g]
	assert all(g == ["pulse 3 50000"] for g in got if g)
	assert starts == [1, 7, 13]


def test_trains_and_bursts_and_several_rules_on_one_output():
	r = build({"outputs": OUT, "regions": {"nest": NEST}, "rules": [
		{"name": "a", "when": {"inside": {"region": "nest", "animal": 0, "node": "nose"}}, "do": {"output": "blue"}},
		{"name": "b", "when": {"inside": {"region": "nest", "animal": 1, "node": "nose"}}, "do": {"output": "blue"}},
		{"name": "c", "when": {"inside": {"region": "nest", "animal": 2, "node": "nose"}},
			"do": {"output": "blue", "action": "burst", "pulses": 5}}]})
	i, o = [50, 50, 10], [500, 0, 0]
	seq = [{0: {"nose": o}, 1: {"nose": o}, 2: {"nose": i}},   # c: a burst
		{0: {"nose": i}, 1: {"nose": o}, 2: {"nose": o}},      # a: runs
		{0: {"nose": i}, 1: {"nose": i}, 2: {"nose": o}},      # b too: nothing new
		{0: {"nose": o}, 1: {"nose": i}, 2: {"nose": i}},      # a stops, b holds; c's burst: train running already
		{0: {"nose": o}, 1: {"nose": o}, 2: {"nose": o}}]      # none: stop
	assert steps(r, [make_row(k + 1, p) for k, p in enumerate(seq)]) == [["run 0 5"], ["run 0 -1"], [], [], ["run 0 0"]]


@pytest.mark.parametrize("first", ["level", "train"])
def test_a_level_and_a_train_on_one_output_each_stop_with_their_own_rules(first):
	# One rule holds the laser's level, the other its train. Whichever starts and stops first, each sends its own
	# stop when its own last rule lets go ("off" doesn't stop a train on the board, "run ch 0" doesn't clear a level)
	out = dict(OUT, laser={"channel": 2, "pin": 4, "train": {"every": 1, "width_us": 3000}})
	actions = {"level": "level", "train": "train"}
	second = "train" if first == "level" else "level"
	r = build({"outputs": out, "regions": {"nest": NEST}, "rules": [
		{"name": first, "when": {"inside": {"region": "nest", "animal": 0, "node": "nose"}},
			"do": {"output": "laser", "action": actions[first]}},
		{"name": second, "when": {"inside": {"region": "nest", "animal": 1, "node": "nose"}},
			"do": {"output": "laser", "action": actions[second]}}]})
	i, o = [50, 50, 10], [500, 0, 0]
	seq = [{0: {"nose": i}, 1: {"nose": o}}, {0: {"nose": i}, 1: {"nose": i}}, {0: {"nose": o}, 1: {"nose": i}},
		{0: {"nose": o}, 1: {"nose": o}}]
	start = {"level": "on 2", "train": "run 2 -1"}
	stop = {"level": "off 2", "train": "run 2 0"}
	got = steps(r, [make_row(k + 1, p) for k, p in enumerate(seq)])
	assert got == [[start[first]], [start[second]], [stop[first]], [stop[second]]]
	# The board's state, as the sketch keeps it: nothing left on
	level = train = False
	for text in sum(got, []):
		level = {"on 2": True, "off 2": False}.get(text, level)
		train = {"run 2 -1": True, "run 2 0": False}.get(text, train)
	assert not level and not train
	assert r.Release() == []


def test_release_stops_a_level_and_a_train_on_one_output():
	out = dict(OUT, laser={"channel": 2, "pin": 4, "train": {"every": 1, "width_us": 3000}})
	r = build({"outputs": out, "regions": {"nest": NEST}, "rules": [
		{"name": "t", "when": {"inside": {"region": "nest", "animal": 0, "node": "nose"}},
			"do": {"output": "laser", "action": "train"}}]})
	steps(r, [make_row(1, {0: {"nose": [50, 50, 10]}})])
	assert sorted(c[3] for c in r.Release()) == ["off 2", "run 2 0"]


def test_a_refused_switch_on_is_sent_again_while_its_rule_holds():
	r = build({"outputs": OUT, "regions": {"nest": NEST}, "rules": [
		{"name": "m", "when": {"inside": {"region": "nest", "animal": 0, "node": "nose"}}, "do": {"output": "laser"}},
		{"name": "b", "when": {"inside": {"region": "nest", "animal": 0, "node": "nose"}}, "do": {"output": "blue"}}]})
	i, o = {0: {"nose": [50, 50, 10]}}, {0: {"nose": [500, 0, 0]}}
	assert steps(r, [make_row(1, i)]) == [["on 2", "run 0 -1"]]
	r.Refused("laser", "level")
	r.Refused("blue", "train")
	values, commands = r.Step(make_row(2, i), 2 * 16_666_667)
	assert sorted(c[3] for c in commands) == ["on 2", "run 0 -1"]
	assert all(isinstance(c, rules.Retry) for c in commands)
	values, commands = r.Step(make_row(3, i), 3 * 16_666_667)
	assert commands == [] # the board said ok: nothing more
	# Refused, then the rule lets go before the next set: nothing is sent again
	r.Refused("laser", "level")
	assert sorted(c[3] for c in r.Step(make_row(4, o), 4 * 16_666_667)[1]) == ["off 2", "run 0 0"]
	assert r.Step(make_row(5, o), 5 * 16_666_667)[1] == []


def test_setup_and_session_trains():
	r = build({"outputs": OUT, "rules": []})
	setup = r.Setup()
	assert "train 0 2 1 0 3000" in setup and "train 1 2 0 0 3000" in setup and "group 1 1" in setup
	assert [c[3] for c in r.SessionStarts()] == ["run 1 -1"]


def test_release_switches_off_what_rules_switched_on():
	r = build({"outputs": OUT, "regions": {"nest": NEST}, "rules": [
		{"name": "a", "when": {"inside": {"region": "nest", "animal": 0, "node": "nose"}}, "do": {"output": "laser"}},
		{"name": "b", "when": {"inside": {"region": "nest", "animal": 0, "node": "nose"}}, "do": {"output": "blue"}}]})
	steps(r, [make_row(1, {0: {"nose": [50, 50, 10]}})])
	assert sorted(c[3] for c in r.Release()) == ["off 0", "off 2", "run 0 0"]
	assert r.Release() == []
	assert not any(rule.holding for rule in r.rules)


def test_release_switches_off_an_output_whose_switch_on_was_refused():
	# campy-live gone (or its feed stale) while every "on" so far was refused as late: the board may still have the
	# laser on from a switch-on it made that campy-rules heard no answer to, so the release sends "off" all the same,
	# and the refused switch-on isn't sent again with the next set (laser: closed-loop light must never stick on)
	r = build({"outputs": OUT, "regions": {"nest": NEST}, "rules": [
		{"name": "m", "when": {"inside": {"region": "nest", "animal": 0, "node": "nose"}}, "do": {"output": "laser"}}]})
	i = {0: {"nose": [50, 50, 10]}}
	assert steps(r, [make_row(1, i)]) == [["on 2"]]
	r.Refused("laser", "level")
	assert [c[3] for c in r.Release()] == ["off 2"]
	r.Refused("laser", "level") # a refusal heard after the release: nothing to send again
	assert [c[3] for c in r.Step(make_row(2), 2 * 16_666_667)[1]] == []


@pytest.mark.parametrize("config, words", [
	({"outputs": {}}, "outputs: none"),
	({"outputs": {"a": {"channel": 9}}}, "channel must be 0-7"),
	({"outputs": {"a": {"channel": 1}, "b": {"channel": 1}}}, "two outputs on one channel"),
	({"outputs": OUT, "rules": [{"when": {"test": {"every": 2}}, "do": {"output": "nope"}}]}, "no output"),
	({"outputs": OUT, "rules": [{"when": {"test": {"every": 2}}, "do": {"output": "violet"}}]}, "whole session"),
	({"outputs": OUT, "rules": [{"when": {"inside": {"region": "x", "animal": 0}}, "do": {"output": "laser"}}]}, "no region"),
	({"outputs": OUT, "regions": {"nest": NEST}, "rules": [{"when": {"inside": {"region": "nest", "animal": 7}},
		"do": {"output": "laser"}}]}, "campy-live tracks 3"),
	({"outputs": OUT, "regions": {"nest": NEST}, "rules": [{"when": {"inside": {"region": "nest", "node": "paw"}},
		"do": {"output": "laser"}}]}, "no node 'paw'"),
	({"outputs": OUT, "rules": [{"when": {"near": {"a": {"node": "nose"}, "b": {"node": "nose"}, "within": 9,
		"leave": 5}}, "do": {"output": "laser"}}]}, "leave must be at least"),
	({"outputs": OUT, "rules": [{"when": {"test": {"every": 2}}, "do": {"output": "laser", "action": "burst"}}]},
		"has no train"),
	({"outputs": OUT, "rules": [{"when": {"test": {"every": 2}}, "do": {"output": "laser", "action": "pulse"}}]},
		"needs pulse_ms"),
])
def test_a_bad_file_says_why(config, words):
	with pytest.raises(rules.RulesError, match=words):
		build(config)


def test_3d_needs_a_calibration():
	with pytest.raises(rules.RulesError, match="calibration"):
		build({"outputs": OUT, "regions": {"nest": NEST}, "rules": []}, desc(animals=0))


# ---------------------------------------------------------------- replay

def write_log(path, rows, animals=3):
	np.save(path + ".npy", np.array(rows))
	with open(path + ".json", "w") as f:
		json.dump(dict(cameras=CAMERAS, nodes=NODES, calibration="/x/calibration.toml" if animals else None,
			animals=animals), f)


def write_rules(path, config):
	import yaml
	with open(path, "w") as f:
		yaml.safe_dump(config, f)
	return path


def test_replay_a_log(tmp_path, capsys):
	log = str(tmp_path / "campy-live_x")
	i, o = {1: {"nose": [50, 50, 10]}}, {1: {"nose": [500, 0, 0]}}
	write_log(log, [make_row(k, i if 10 <= k < 70 else o) for k in range(1, 121)])
	path = write_rules(str(tmp_path / "rules.yaml"), {"outputs": OUT, "regions": {"nest": NEST}, "rules": [
		{"name": "m1", "when": {"inside": {"region": "nest", "animal": 1, "node": "nose"}}, "do": {"output": "laser"}}]})
	assert rules.Main([path, "--replay", log + ".npy"]) == 0
	said = capsys.readouterr().out
	assert "m1" in said and "started     1 times" in said
	events = [json.loads(l) for l in open(log + ".rules.events.jsonl")]
	assert [(e["command"], e["frame"]) for e in events] == [("on 2", 10), ("off 2", 70)]


# ---------------------------------------------------------------- live

class Feed:
	"""campy-live's results feed, rows written by the test. rings: the camera rings it names (campy-live's do)."""

	def __init__(self, prefix, animals=3, rings=None):
		self.prefix, self.animals, self.rings = prefix, animals, rings
		self.publisher = self.Publisher()

	def Publisher(self):
		extra = dict(rings=self.rings) if self.rings else {}
		return liveresults.Publisher(liveresults.RingName(self.prefix), ROW, cameras=CAMERAS, nodes=NODES,
			calibration="/x/calibration.toml", calibration_names=CAMERAS, animals=self.animals, frame_rate=60.0,
			**extra)

	def Write(self, row):
		self.publisher.Write(row)

	def Restart(self):
		# campy-live ended (its feed ends), and a new campy-live makes the feed again
		self.Close()
		self.publisher = self.Publisher()

	def Close(self):
		self.publisher.Close()


class CameraRings:
	"""The cameras' live feeds of a recording (campy's camera processes make them): ended by Close."""

	def __init__(self, prefix, pid=None):
		self.names = ["{}-{}".format(prefix, i) for i in range(len(CAMERAS))]
		description = json.dumps({"kind": livefeed.CAMERA_KIND, "pid": pid or os.getpid()})
		self.writers = [livefeed.RingWriter(n, (2, 2, 1), np.uint8, 4, description=description) for n in self.names]

	def Close(self):
		for w in self.writers:
			w.Close()


def args_for(prefix, out, *extra):
	# Runner's own parsing, without running Main's signal setup
	ns = types.SimpleNamespace(rules="rules.yaml", name=prefix, port="", dry_run=False, replay="", out=out,
		bound_ms=None, stale_ms=200.0, poll_ms=0.2, wait_sec=5.0, duration_s=0.0, live_wait_s=float("inf"))
	for i in range(0, len(extra), 2):
		key = extra[i].lstrip("-").replace("-", "_")
		value = extra[i + 1]
		ns.__dict__[key] = type(ns.__dict__[key])(value) if ns.__dict__[key] is not None else float(value)
	return ns


def start(runner):
	result = {}
	thread = threading.Thread(target=lambda: result.setdefault("code", runner.Run()), daemon=True)
	thread.start()
	return thread, result


def test_dry_run_logs_and_releases_when_the_feed_stops(tmp_path):
	prefix = name()
	feed = Feed(prefix)
	out = str(tmp_path / "dry")
	config = {"outputs": OUT, "regions": {"nest": NEST}, "rules": [
		{"name": "m0", "when": {"inside": {"region": "nest", "animal": 0, "node": "nose"}}, "do": {"output": "laser"}}]}
	args = args_for(prefix, out)
	args.dry_run = True
	runner = rules.Runner(args, config)
	runner.say = lambda text: None
	thread, result = start(runner)
	try:
		time.sleep(0.3)
		for k in range(1, 11):
			feed.Write(make_row(k, {0: {"nose": [50, 50, 10]}}, t_ns=clock.HostNs()))
			time.sleep(1 / 60)
		time.sleep(0.4) # no set for 200 ms: released
	finally:
		runner.stop.set()
		thread.join(5)
		feed.Close()
	assert result["code"] == 0
	events = [json.loads(l) for l in open(out + ".events.jsonl")]
	commands = [(e["command"], e["answer"]) for e in events if e["kind"] == "command"]
	assert commands == [("run 1 -1", "dry run"), ("on 2", "dry run"), ("off 2", "dry run")]
	rows = np.load(out + ".npy")
	assert list(rows["frame"]) == list(range(1, 11))
	assert rows["holding"][:, 0].all()
	summary = json.load(open(out + ".json"))
	assert summary["counts"]["stale"] == 1 and summary["dry_run"]


def pty():
	import tty
	master, slave = os.openpty()
	tty.setraw(slave)
	return master, slave


def pause(process, seconds):
	# The process held up, as a busy computer holds it up: stopped, then let go on
	os.kill(process.pid, signal.SIGSTOP)
	try:
		time.sleep(seconds)
	finally:
		os.kill(process.pid, signal.SIGCONT)


@VIA
@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal for the simulated board")
def test_live_rules_switch_the_board_with_the_frame_and_its_latency(tmp_path, via, outputs_sim):
	"""
	The whole path: rows into the results feed, campy-rules, the board's
	sketch in real time on a pty, with a 60 Hz trigger. A test rule pulses
	on every 6th set; each pulse names its frame, the board says how long
	after that frame's trigger its pin rose, and campy-rules logs it.
	"""
	period_us = 16667
	sim_log = tmp_path / "sim.log"
	# SIM_CLOCK=host: the simulated board's clock is the computer's, as a real board's crystal. By default it stands
	# still while the computer holds the simulator up, and on a busy CI runner it fell tens of ms behind between
	# campy-rules' round trips (once a second): the frames, stamped by the clock map as it was, then seemed to come
	# before their triggers once the map caught up (campy-rules matched frame 48 to trigger 47), or 60 ms old (refused
	# as late). A real board's clock doesn't stop; the pauses below check the test with the simulator held up
	env = dict(os.environ, SIM_INPUT="10:300000:{}:3000:100000".format(period_us), SIM_CLOCK="host")
	board_sim = SimBoard(outputs_sim, sim_log, "ready campy_outputs", env=env, iobox=through(via, tmp_path))
	prefix = name()
	feed = Feed(prefix)
	out = str(tmp_path / "live")
	config = {"board": {"trigger_pin": 10, "bound_ms": 60, "watchdog_ms": 250},
		"outputs": {"mark": {"channel": 3, "pin": 5, "pulse_ms": 2}},
		"rules": [{"name": "every6", "when": {"test": {"every": 6}}, "do": {"output": "mark", "action": "pulse"}}]}
	args = args_for(prefix, out)
	args.port = board_sim.port
	runner = rules.Runner(args, config)
	said = []
	runner.say = said.append
	thread, result = start(runner)
	try:
		# Once the board's triggers have begun: rows as campy-live makes them,
		# frame k once the board has reported trigger k (a frame never comes
		# before its trigger; the live simulation's own timing is too rough to
		# place it closer). campy's frame numbers are the board's: both count
		# from the first trigger.
		# Waited for as long as it takes (a busy runner, 4 tests at once, took over 10 s now and then), and not at
		# all once campy-rules has ended (it couldn't open the board: said says why)
		assert until(lambda: "code" in result or (runner.board is not None and len(runner.board.rises) >= 5 and
			runner.board.clock.Ready()), 60), said
		assert "code" not in result, (result, said)
		board = runner.board
		k0 = next(reversed(board.rises))
		for k in range(k0 + 2, k0 + 62):
			# Each trigger looked for every 0.5 ms (not until's 5): the row goes as soon as its trigger is reported
			deadline = time.monotonic() + 10
			while k not in board.rises and time.monotonic() < deadline:
				time.sleep(0.0005)
			assert k in board.rises, (k, said)
			# The frame reached the host 5 ms after its trigger, as a camera's does: its time from the trigger's,
			# not from when this loop got to it. On a busy computer (other tests beside this one) the loop can be
			# held up for more than 3 frames, and a frame stamped then would look late by that much, which
			# campy-rules rightly takes for another frame (frame_offset_changes)
			rise = board.RiseHostNs(k)
			feed.Write(make_row(k, t_ns=rise + 5_000_000 if rise is not None else clock.HostNs()))
			if k % 6 == 2 and k < k0 + 2 + 18:
				# The simulator held up for 30 ms, as a busy computer does, 3 times in 0.3 s (before
				# campy-rules' next round trip), between pulses (every 6th frame): with the simulator's default clock,
				# which leaves the 30 ms out, the clock map is 90 ms behind and every pulse after is refused as late
				pause(board_sim.proc, 0.03)
		time.sleep(0.3)
	finally:
		runner.stop.set()
		thread.join(10)
		feed.Close()
		board_sim.close()
	assert result.get("code") == 0, said
	events = [json.loads(l) for l in open(out + ".events.jsonl")]
	commands = [e for e in events if e["kind"] == "command"]
	assert len(commands) == 10, commands
	# A pulse decided too late is refused, on purpose: a pulse fired late is wrong in a closed loop, and a pulse isn't
	# sent again. The board refuses one it gets past the bound (err late), and campy-rules one it decides past it,
	# without sending it ("late (campy-rules: ...)"). On a busy CI runner (other test workers beside this one) the
	# rows or campy-rules can be held up that long, once: 'err late 3 30 74668' on GitHub's Linux runner, and
	# 'late (campy-rules: 79.9 ms after the frame)' on Python 3.9's (November 2026). So at most 2 of the 10 may be
	# refused late, either way, and the board made exactly the others
	late_board = [e for e in commands if e["answer"].startswith("err late 3 ")]
	late_host = [e for e in commands if e["answer"].startswith("late (campy-rules: ")]
	late = late_board + late_host
	made = [e for e in commands if e not in late]
	assert len(late) <= 2, commands
	for e in made:
		assert e["answer"].startswith("ok pulse 3"), e
		assert e["command"] == "pulse 3 2000 {}".format(e["frame"]) # the frame it was decided on
		# The pin rose after the frame's trigger, by the trigger's report, the
		# row, campy-rules' and the board's own time
		assert 0 < e["after_us"] / 1e3 <= 60, e
	pulses = sorted((e for e in events if e["kind"] == "pulse"), key=lambda p: p["rise_us"])
	# 2 ms each: never shorter, most within a few tenths of a ms, and every one over before the next rose (100 ms
	# later). The simulated clock's tests check the widths exactly. Here the live simulation ends a pulse at its first
	# clock read past 2 ms, and each read sleeps 50 us: when the computer is busy (other tests beside this one) the
	# process can wake much later. On GitHub's Linux runner, 120 runs: at most 2.1 ms alone, at most 5 ms beside 3
	# busy loops, and once 6.6 and 54 ms beside other campy tests; every run's median at most 2.12 ms
	widths = [p["fall_us"] - p["rise_us"] for p in pulses]
	assert len(pulses) == len(made) and min(widths) >= 1900 and np.median(widths) <= 3000, widths
	assert all(a["fall_us"] < b["rise_us"] for a, b in zip(pulses, pulses[1:])), pulses
	summary = json.load(open(out + ".json"))
	assert summary["frame_offset"] == 0 and summary["frame_offset_changes"] == 0
	assert summary["latency_ms"]["trigger_to_pin"]["n"] == len(made)
	assert (summary["counts"]["late_board"], summary["counts"]["late_host"]) == (len(late_board), len(late_host))
	t2h = summary["trigger_to_host_all_ms"]
	assert 0 < t2h["p50"] < 16.7 and t2h["n"] >= 55, t2h
	board = open(out + ".board.txt").read()
	assert "> alloff" in board.splitlines()[-2] or "> alloff" in board # switched off at the end
	# The board's own pin: pulses on pin 5, 2 ms each (the live simulation's clock reads take 50 us)
	pin5 = [line.split() for line in sim_log.read_text().splitlines() if line.split()[1:2] == ["5"]]
	highs = [int(t) for t, pin, level in pin5 if level == "1"]
	assert len(highs) == len(made)


@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal for the simulated board")
def test_board_refuses_a_port_without_the_sketch(tmp_path):
	master, slave = pty()
	try:
		with pytest.raises(outputs.BoardError, match="did not answer"):
			import serial
			outputs.Board(connection=serial.Serial(os.ttyname(slave), 115200, timeout=0.005), port="fake",
				heartbeat=0, sync=0)
	finally:
		os.close(slave)
		os.close(master)


def test_clock_map_is_offset_and_drift():
	m = outputs.ClockMap()
	# board us = (host ns - 5e9) / 1000 * (1 + 20 ppm), round trips 1 ms
	for i in range(30):
		host = 5_000_000_000 + i * 1_000_000_000
		board = (host + 500_000 - 5_000_000_000) / 1000 * (1 + 20e-6)
		m.Add(host, host + 1_000_000, board)
	b = (25_000_000_000 - 5_000_000_000) / 1000 * (1 + 20e-6)
	assert abs(m.HostNs(b) - 25_000_000_000) < 2_000
	assert m.RoundTrip() == 1_000_000


class FakePort:
	"""A serial port whose board answers what the test says, as it says."""

	def __init__(self, version=outputs.VERSION):
		self.written, self.incoming = [], []
		self.lock = threading.Lock()
		self.version = version # what it answers to id

	def write(self, data):
		with self.lock:
			self.written.append(data.decode().strip())
			if data.decode().strip() == "id":
				self.incoming.append("ok campy_outputs {}\r\n".format(self.version).encode())
			elif data.decode().strip() == "time":
				self.incoming.append("ok time {} 0 -1\r\n".format(clock.HostNs() // 1000).encode())

	def read(self, n):
		with self.lock:
			if self.incoming:
				return self.incoming.pop(0)
		time.sleep(0.001)
		return b""

	def Say(self, line):
		with self.lock:
			self.incoming.append((line + "\r\n").encode())

	def close(self):
		pass


class DeadPort(FakePort):
	"""An open port that hears nothing, whatever is sent: every other open of a Nano ESP32's port on Windows."""

	def __init__(self):
		super().__init__()
		self.closed = False

	def write(self, data):
		with self.lock:
			self.written.append(data.decode().strip())

	def close(self):
		self.closed = True


def test_an_open_that_hears_nothing_is_opened_again(monkeypatch):
	# On Windows every other open of the board's port heard nothing (a real Nano ESP32, 23 November): campy-box's
	# first open of the day landed on one and stopped ("did not answer id"). Now such an open is closed and the port
	# opened again
	monkeypatch.setattr(outputs, "OPEN_ANSWER_S", 0.1)
	opened = []

	def alternating():
		opened.append(DeadPort() if len(opened) % 2 == 0 else FakePort())
		return opened[-1]

	board = outputs.Board(port="fake", opener=alternating, heartbeat=0, sync=0)
	try:
		assert len(opened) == 2 and board.connection is opened[1] and opened[0].closed
		assert opened[0].written == ["id"] and opened[1].written[:2] == ["id", "id"] # its own check, then Board's
	finally:
		board.Close(off=False)
	# None answers: OPEN_TRIES opens, then one more whose id fails as before, saying why
	dead = []
	with pytest.raises(outputs.BoardError, match=r"did not answer as campy_outputs"):
		outputs.Board(port="fake", opener=lambda: dead.append(DeadPort()) or dead[-1], heartbeat=0, sync=0)
	assert len(dead) == outputs.OPEN_TRIES + 1 and all(p.closed for p in dead[:-1])


def test_board_refuses_an_older_or_newer_sketch():
	# A board still running the sketch from before pull request 304 answers id with version 1, one from before the
	# operant box's inputs and servos 2, one from before the camera pulses 3, one from before linkwatch 4: campy-rules
	# says to upload the new one, and why
	with pytest.raises(outputs.BoardError, match=r"older campy_outputs \(version 1\).*needs version 5.*frames.*Upload"):
		outputs.Board(connection=FakePort(version=1), port="fake", heartbeat=0, sync=0)
	with pytest.raises(outputs.BoardError, match=r"older campy_outputs \(version 2\).*needs version 5.*servos.*Upload"):
		outputs.Board(connection=FakePort(version=2), port="fake", heartbeat=0, sync=0)
	with pytest.raises(outputs.BoardError, match=r"older campy_outputs \(version 3\).*needs version 5.*camera pulses.*Upload"):
		outputs.Board(connection=FakePort(version=3), port="fake", heartbeat=0, sync=0)
	with pytest.raises(outputs.BoardError, match=r"older campy_outputs \(version 4\).*needs version 5.*USB link.*Upload"):
		outputs.Board(connection=FakePort(version=4), port="fake", heartbeat=0, sync=0)
	with pytest.raises(outputs.BoardError, match=r"newer campy_outputs \(version 7\).*Update campy"):
		outputs.Board(connection=FakePort(version=7), port="fake", heartbeat=0, sync=0)
	assert "not campy_outputs version 5" in outputs.Mismatch("fake", "ok something 2")


@pytest.mark.parametrize("version", [5, 6])
def test_board_works_with_a_version_5_and_a_version_6_sketch(version):
	# A rig's campy moves on before its board gets the new sketch: at the first connect, and when a link that failed is
	# opened again (relink), which asks the version too
	class Port(FakePort):
		stalled = False

		def write(self, data):
			if self.stalled:
				raise OSError("Write timeout")
			super().write(data)

	first, second, said = Port(version), Port(version), []
	board = outputs.Board(connection=first, port="fake", sync=0, relink=5.0, opener=lambda: second,
		listener=lambda kind, fields, heard_ns, line: said.append((kind, fields)))
	try:
		assert board.version == version
		first.stalled = True # the next heartbeat fails
		assert until(lambda: any(k == "relink" and f[0] == "back" for k, f in said), 5), said
		assert not board.lost and board.connection is second
	finally:
		board.Close(off=False)


def test_a_board_another_link_has_is_said():
	# campy_outputs 6 answers "err busy <link>" to the id of the link that doesn't have the board: that is what is said,
	# not that the sketch is missing
	class BusyPort(FakePort):
		def write(self, data):
			with self.lock:
				self.written.append(data.decode().strip())
				self.incoming.append(b"err busy uart\r\n")

	opened = []
	with pytest.raises(outputs.BoardBusy, match=r"is in use from its UART .*link release"):
		outputs.Board(port="fake", opener=lambda: opened.append(BusyPort()) or opened[-1], heartbeat=0, sync=0)
	assert len(opened) == outputs.OPEN_TRIES + 1 # asked a few times: the other side may just have gone quiet



class TakenPort(FakePort):
	"""A board that says it was taken by the other link before it answers each id, as campy_outputs 6 does until the
	link that lost it goes on."""

	def write(self, data):
		if data.decode().strip() == "id":
			self.Say("link 123456 taken uart")
		super().write(data)


def test_a_board_the_other_link_took_is_lost_even_if_it_can_be_had_back():
	# The other side may have set other pins, trains and a watchdog, and going on would drive what isn't this program's
	# setup (found by the review of pull request 857). Told as it happens: no relink is tried
	first, opened, said = FakePort(), [], []
	board = outputs.Board(connection=first, port="fake", heartbeat=0, sync=0, relink=5.0,
		opener=lambda: opened.append(FakePort()) or opened[-1],
		listener=lambda kind, fields, heard_ns, line: said.append((kind, fields)))
	try:
		first.Say("link 123456 taken uart")
		assert until(lambda: board.lost, 5) and not opened
		assert "taken over from its UART" in [f for k, f in said if k == "lost"][0][0], said
	finally:
		board.Close(off=False)


def test_a_board_that_goes_deaf_is_asked_again_and_a_loss_it_never_heard_of_is_found():
	# The line that says so can be lost (a stalled USB link takes nothing): writes still go, and nothing comes back.
	# The clock question that gets no answer, with nothing else heard, makes it a link that failed; the board then says
	# with its id that the other link had it
	class Deaf(FakePort):
		deaf = False

		def write(self, data):
			if self.deaf:
				with self.lock:
					self.written.append(data.decode().strip())
			else:
				super().write(data)

	first, second, said = Deaf(), TakenPort(), []
	board = outputs.Board(connection=first, port="fake", sync=0.1, relink=10.0, opener=lambda: second,
		listener=lambda kind, fields, heard_ns, line: said.append((kind, fields)))
	try:
		first.deaf = True
		assert until(lambda: board.lost, 10), said
		assert ["down"] == [f[0] for k, f in said if k == "relink"] and "said nothing" in said[-2][1][1], said
		assert "taken over from its UART" in said[-1][1][0], said
	finally:
		board.Close(off=False)


def test_a_new_program_isn_t_told_of_an_earlier_one_s_loss():
	# campy-box started again after its board was taken and given back: the board still says so with each id until it is
	# told something. This program has everything to say yet
	board = outputs.Board(connection=TakenPort(), port="fake", heartbeat=0, sync=0, relink=5.0)
	try:
		time.sleep(0.1)
		assert board.version == outputs.VERSION and not board.lost and board.taken is None
	finally:
		board.Close(off=False)


def test_a_lost_answer_never_goes_to_the_wrong_command():
	port = FakePort()
	board = outputs.Board(connection=port, port="fake", heartbeat=0, sync=0)
	try:
		a, b = board.Command("on 2"), board.Command("pulse 3 1000")
		port.Say("ok pulse 3 100 -1 -1") # the answer to "on 2" was lost
		assert b.Wait(1) == "ok pulse 3 100 -1 -1"
		assert a.Wait(1).startswith("err no answer")
	finally:
		board.Close(off=False)


def test_frame_match_reads_only_the_last_rises_and_keeps_its_delays_bounded(monkeypatch):
	# Period: the median gap of the last 8 trigger rises, without copying all 4096 kept (~60 us a row before);
	# the delays for the summary in bounded memory (campy/runstats.py)
	import collections
	from campy import runstats
	board = types.SimpleNamespace(clock=outputs.ClockMap(), rises=collections.OrderedDict())
	for i in range(5):
		board.clock.Add(10**12 + i * 10**9, 10**12 + i * 10**9 + 400_000, i * 10**6)
	gaps = [16_667, 16_666, 16_668, 16_667, 16_670, 16_660, 16_667, 16_666, 16_667]
	t = 0
	for k in range(1, outputs.RISES + 1):
		t += gaps[k % len(gaps)] if k > outputs.RISES - 8 else 10_000 # older rises: another rate, not used
		board.rises[k] = t
	board.RiseHostNs = lambda k: board.clock.HostNs(board.rises.get(k))
	match = rules.FrameMatch(board, print)
	expected = int(np.median(np.diff(list(board.rises.values())[-8:]))) * 1000 # as it was computed
	assert match.Period() == expected == 16_667_000
	board.rises = collections.OrderedDict([(1, 100)])
	assert match.Period() is None
	assert isinstance(match.delays, runstats.Values) and rules.Stats(match.delays) is None
	monkeypatch.setattr(runstats, "BLOCK", 64)
	monkeypatch.setattr(runstats, "EXACT", 256)
	delays = runstats.Values(np.float64, floor=0.001)
	values = np.random.default_rng(4).normal(8.0, 0.5, 2000)
	for v in values:
		delays.Add(v)
	s = rules.Stats(delays)
	assert s["n"] == 2000 and s["max"] == round(values.max(), 3) and s["min"] == round(values.min(), 3)
	assert s["p50"] == pytest.approx(np.percentile(values, 50), rel=2e-3)


def run_frame_match(sets=120, stamp=lambda f, rise: rise + 5_000_000, campy_frame=lambda f: f):
	"""
	FrameMatch on a board whose camera triggers rise every 16.667 ms (60 Hz),
	its clock the host's, each trigger reported 1 ms after it rose. Board frame
	f reaches the host at stamp(f, its trigger's host time) (5 ms after it, as a
	camera's does), as campy's frame campy_frame(f), and its set is matched 8 ms
	later. Returns the match, the board frame each set named (k) beside its own,
	what it said and its events.
	"""
	import collections
	period = 16_667_000
	board = types.SimpleNamespace(rises=collections.OrderedDict(),
		clock=types.SimpleNamespace(HostNs=lambda us: None if us is None else us * 1000, RoundTrip=lambda: 500_000))
	board.RiseHostNs = lambda k: board.clock.HostNs(board.rises.get(k))
	said, events = [], []
	match = rules.FrameMatch(board, said.append, events.append)
	named = []
	for f in range(1, sets + 1):
		first = stamp(f, f * period)
		now = first + 8_000_000
		k = next(reversed(board.rises), 0) + 1
		while k * period + 1_000_000 <= now:
			board.rises[k] = k * period // 1000
			k += 1
		named.append((match.K(campy_frame(f), first)[0], f))
		match.Check()
	return match, named, said, events


@pytest.mark.parametrize("why, stamp", [
	# One set stamped 4 frames late: the host held campy's grab loop up for that one frame. Before, the offset went
	# to +4 for the next set (its command named a trigger 4 frames on, which the board couldn't check against its
	# bound) and back, 2 changes
	("one late", lambda f, rise: rise + (4 * 16_667_000 if f == 50 else 5_000_000)),
	# One set stamped 4 ms before its trigger: the clock map off for a moment. Before, the offset went to -1 and
	# stayed there (a frame late is still within 3 frames): every later command named the trigger before its own,
	# its after_us a frame too long and the board's bound a frame shorter
	("one early", lambda f, rise: rise + (-4_000_000 if f == 50 else 5_000_000)),
	# The host held the grab loop up 120 ms at frame 50, then the frames waiting caught up, 2 ms apart: each set
	# late by less than the one before. Before, 8 changes, 8 of the sets after it naming a later trigger than their
	# own (a pose over 40 ms old, sent as a fresh one's)
	("hold-up 120 ms", lambda f, rise: max(rise + 5_000_000, 50 * 16_667_000 + 120_000_000 + (f - 50) * 2_000_000)
		if f >= 50 else rise + 5_000_000),
	("hold-up 1 s", lambda f, rise: max(rise + 5_000_000, 50 * 16_667_000 + 1_000_000_000 + (f - 50) * 2_000_000)
		if f >= 50 else rise + 5_000_000),
])
def test_frame_match_keeps_its_offset_through_one_set_out_of_line(why, stamp):
	# Out of line on its own, a set doesn't move the offset: every set names its own trigger, so the board's late
	# check and after_us are by the right trigger, and the summary's frame_offset_changes stays 0
	match, named, said, events = run_frame_match(stamp=stamp)
	assert [(k, f) for k, f in named if k != f] == [], why
	assert (match.offset, match.changes, said, events) == (0, 0, [], []), why


def test_frame_match_takes_another_offset_once_sets_in_a_row_agree():
	# campy lost 3 frames at the board's frame 50: from there campy's frame f is the board's f + 3. Each set says so,
	# and the third in a row moves the offset, once (2 sets later than before: those name a trigger 3 frames before
	# their own, which the board refuses as late: no output, rather than a late one)
	assert rules.REMATCH_SETS == 3
	match, named, said, events = run_frame_match(campy_frame=lambda f: f if f < 50 else f - 3)
	assert [f for k, f in named if k != f] == [50, 51, 52]
	assert all(k == f - 3 for k, f in named if k != f)
	assert (match.offset, match.changes) == (3, 1)
	assert [(e["kind"], e["offset"], e["was"], e["sets"]) for e in events] == [("rebase", 3, 0, 3)]
	assert len(said) == 1 and "offset 3" in said[0] and "3 sets in a row" in said[0], said
	# The board started counting 100 frames after the recording: campy's frame f is the board's f - 100, from the
	# first set on. The first set comes before the board has 2 triggers to measure the period by, so it can't say;
	# the next 3 do (before: sets 1 and 2 named the wrong trigger)
	match, named, said, events = run_frame_match(campy_frame=lambda f: f + 100)
	assert [f for k, f in named if k != f] == [1, 2, 3, 4]
	assert (match.offset, match.changes) == (-100, 1)
	# A set that fits the offset in between starts the count again: 2 out of line, 1 in, 2 out is no change
	odd = {50, 51, 53, 54}
	match, named, said, events = run_frame_match(stamp=lambda f, rise: rise + (-4_000_000 if f in odd else 5_000_000))
	assert (match.offset, match.changes, [f for k, f in named if k != f]) == (0, 0, [])


class SketchPort:
	"""
	A serial port whose board answers every command as the sketch does, or as
	refuse(words) says (a line, or None for the sketch's answer). Keeps every
	line written, with its host time.
	"""

	def __init__(self, refuse=None):
		self.written, self.incoming, self.lock = [], [], threading.Lock()
		self.refuse = refuse

	def write(self, data):
		text = data.decode().strip()
		now = clock.HostNs()
		with self.lock:
			self.written.append((now, text))
			w = text.split()
			if not w or w[0] == "hb":
				return
			reply = self.refuse(w) if self.refuse else None
			if reply is None:
				if w[0] == "id":
					reply = "ok campy_outputs {}".format(outputs.VERSION)
				elif w[0] == "time":
					reply = "ok time {} 0 -1".format(now // 1000)
				elif w[0] in ("on", "pulse"):
					reply = "ok {} {} {} -1 -1".format(w[0], w[1], now // 1000)
				elif w[0] == "off":
					reply = "ok off {} {}".format(w[1], now // 1000)
				elif w[0] == "run":
					reply = "ok run {} {} {} -1 -1".format(w[1], w[2], now // 1000)
				else:
					reply = "ok " + w[0]
			self.incoming.append((reply + "\r\n").encode())

	def read(self, n):
		with self.lock:
			if self.incoming:
				return self.incoming.pop(0)
		time.sleep(0.001)
		return b""

	def Say(self, line):
		with self.lock:
			self.incoming.append((line + "\r\n").encode())

	def Lines(self):
		with self.lock:
			return list(self.written)

	def close(self):
		pass


def run_on_port(monkeypatch, tmp_path, port, config, feed_rows, cameras=False, **arg):
	"""
	campy-rules with a board on port, and campy-live's rows: feed_rows(feed,
	runner) writes them. cameras: a recording's camera rings too (feed.cameras),
	which the feed names. Returns the runner and its events.
	"""
	real = outputs.Board
	monkeypatch.setattr(outputs, "Board", lambda name, **kw: real(port=name, connection=port, **kw))
	prefix = name()
	rings = CameraRings(prefix) if cameras else None
	feed = Feed(prefix, rings=rings.names if rings else None)
	feed.cameras = rings
	out = str(tmp_path / "rules")
	args = args_for(prefix, out)
	args.port = "fake"
	args.__dict__.update(arg)
	runner = rules.Runner(args, config)
	said = []
	runner.say = said.append
	thread, result = start(runner)
	try:
		deadline = time.monotonic() + 10
		while runner.board is None and time.monotonic() < deadline:
			time.sleep(0.01)
		time.sleep(0.1)
		feed_rows(feed, runner)
	finally:
		runner.stop.set()
		thread.join(10)
		feed.Close()
		if rings is not None:
			rings.Close()
	assert result.get("code") == 0, said
	runner.said_lines = said
	return runner, [json.loads(l) for l in open(out + ".events.jsonl")]


IN_NEST = {0: {"nose": [50, 50, 10]}}
LASER_RULE = {"outputs": OUT, "regions": {"nest": NEST}, "rules": [
	{"name": "m0", "when": {"inside": {"region": "nest", "animal": 0, "node": "nose"}}, "do": {"output": "laser"}}]}


def test_refused_switch_ons_are_sent_again_with_the_next_sets(monkeypatch, tmp_path):
	# The first set reaches campy-rules too late (it doesn't send), the board then refuses the switch-on as late,
	# then for a clash; each time the next fresh set, the mouse still in the nest, sends it again, and the 4th
	# set's is made. Before, the laser stayed off while the rows said the rule held
	answers = iter(["err late 2 2 50000", "err clash 2 3 0"])

	def refuse(w):
		return next(answers, None) if w[0] == "on" else None
	port = SketchPort(refuse)

	def refused(runner, count):
		# The refusal heard and set to be sent again (runner.rules.retry), by the board's reading thread
		return lambda: runner.counts[count] == 1 and bool(runner.rules.retry)

	def feed_rows(feed, runner):
		# Each set only once the refusal of the one before is in: the board's answer is read on a thread of its own,
		# which polls every ms, and a ms is about 15 on Windows, so with sets 1/60 s apart a refusal could come after
		# the next set, and the retry with the one after (the rule is the next set after the refusal, not a frame)
		feed.Write(make_row(1, IN_NEST, t_ns=clock.HostNs() - 60_000_000)) # 60 ms old: over the 40 ms bound
		assert until(refused(runner, "late_host"))
		feed.Write(make_row(2, IN_NEST, t_ns=clock.HostNs()))
		assert until(refused(runner, "late_board"))
		feed.Write(make_row(3, IN_NEST, t_ns=clock.HostNs()))
		assert until(refused(runner, "clash"))
		for k in range(4, 8):
			feed.Write(make_row(k, IN_NEST, t_ns=clock.HostNs()))
			time.sleep(1 / 60)
		assert until(lambda: runner.counts["rows"] >= 7 and any(x.startswith("on 2 4") for _, x in port.Lines()))
		time.sleep(0.1) # the 4th set's answer, ok
	runner, events = run_on_port(monkeypatch, tmp_path, port, LASER_RULE, feed_rows)
	commands = [e for e in events if e["kind"] == "command" and e["output"] == "laser"]
	assert [(e["frame"], e["answer"].split()[:2]) for e in commands] == [(1, ["late", "(campy-rules:"]),
		(2, ["err", "late"]), (3, ["err", "clash"]), (4, ["ok", "on"])]
	assert [bool(e.get("retry")) for e in commands] == [False, True, True, True]
	ons = [x for _, x in port.Lines() if x.startswith("on 2")]
	assert ons == ["on 2 2", "on 2 3", "on 2 4"]
	c = runner.counts
	assert (c["late_host"], c["late_board"], c["clash"], c["retries"]) == (1, 1, 1, 3)


def test_after_the_watchdog_the_rules_start_over_and_the_session_trains_again(monkeypatch, tmp_path):
	port = SketchPort()

	def feed_rows(feed, runner):
		for k in range(1, 6):
			feed.Write(make_row(k, IN_NEST, t_ns=clock.HostNs()))
			time.sleep(1 / 60)
		# Sets 1-5 decided before the board says its watchdog fired. On a busy CI runner (Windows, 8 December) the
		# decision loop hadn't read set 1 yet when it heard the wd: it rightly started the session's train again
		# first ("run 1 -1" twice), then switched the laser on with set 1, and this test failed on the order
		assert until(lambda: runner.counts["rows"] >= 5, 30)
		port.Say("wd 123456") # the board's watchdog switched everything off
		# Waited for, not slept on: the wd heard (the board's reading thread) and dealt with (the decision loop
		# clears watchdog_fired as it sends the release and the session's train). After a fixed 50 ms, a busy runner
		# could hear the wd only after sets 6-10 were all decided: then no set came after the release, and the
		# laser stayed off
		assert until(lambda: runner.counts["watchdog"] == 1 and not runner.watchdog_fired.is_set(), 30)
		for k in range(6, 11):
			feed.Write(make_row(k, IN_NEST, t_ns=clock.HostNs()))
			time.sleep(1 / 60)
		time.sleep(0.1)
	# --bound-ms 0: no limit on a set's age. The 40 ms limit isn't what this test checks (the refused switch-ons'
	# test does), and on a busy CI runner (Windows, 4 workers) set 1 was now and then decided over 40 ms after it was
	# written: rightly refused as late, so the laser came on with set 2 ("on 2 2"), and this test failed
	runner, events = run_on_port(monkeypatch, tmp_path, port, LASER_RULE, feed_rows, bound_ms=0)
	lines = [x for _, x in port.Lines() if x.split()[0] in ("on", "off", "run")]
	assert lines[:2] == ["run 1 -1", "on 2 1"]
	after = lines[2:]
	assert after[:2] == ["off 2", "run 1 -1"] # released, the session's train started again
	assert after[2].startswith("on 2 ") and int(after[2].split()[2]) >= 6 # the rule holds again: on again
	assert runner.counts["watchdog"] == 1


def test_a_stuck_decision_loop_lets_the_board_watchdog_fire(monkeypatch, tmp_path):
	# The decision loop held up for 1 s with the laser on: the heartbeat stops LOOP_ALIVE_S later, so the board
	# hears nothing for far longer than its watchdog_ms (250) and switches everything off. Before, the reading
	# thread kept the heartbeat going whatever the loop did
	port = SketchPort()
	held = {}
	real_row = rules.Runner.Row

	def Row(self, row, *a):
		if int(row["frame"]) == 5:
			held["at"] = clock.HostNs()
			time.sleep(1.0)
			held["end"] = clock.HostNs()
		return real_row(self, row, *a)
	monkeypatch.setattr(rules.Runner, "Row", Row)

	def feed_rows(feed, runner):
		for k in range(1, 5):
			feed.Write(make_row(k, IN_NEST, t_ns=clock.HostNs()))
			time.sleep(1 / 60)
		# The laser on and the loop going round: heartbeats, as usual (the first comes 50 ms after the board last
		# heard anything). Waited for, not raced: set 5 used to come about 67 ms after the laser's on, 17 ms after the
		# first heartbeat was due, and a busy CI runner (Windows, 4 workers) now and then held it up before one went
		def beat_since_on():
			said = [x for _, x in port.Lines()]
			on = [i for i, x in enumerate(said) if x.startswith("on 2 ")] # set 1's, or a later one's if 1 came late
			return bool(on) and "hb" in said[on[0]:]
		assert until(beat_since_on, 30)
		for k in range(5, 8):
			feed.Write(make_row(k, IN_NEST, t_ns=clock.HostNs()))
			time.sleep(1 / 60)
		assert until(lambda: "end" in held, 30)
		time.sleep(0.3)
	# --bound-ms 0: no limit on a set's age, which isn't what this test checks. On a busy CI runner (Windows, 4
	# workers) sets 1 to 4 were all decided over 40 ms after they were written, now and then: all rightly refused as
	# late, so the laser never came on, no set came after them, and the wait for a heartbeat since the laser's on
	# above ran out
	run_on_port(monkeypatch, tmp_path, port, LASER_RULE, feed_rows, bound_ms=0)
	# The board hears nothing for most of the hold: the longest quiet stretch on the port within it is at least
	# 2 x the watchdog's 250 ms (the hold is 1 s; the heartbeat stops LOOP_ALIVE_S into it). With the heartbeat
	# going whatever the loop does, the longest is about HEARTBEAT_S (50 ms). Not "nothing after exactly
	# LOOP_ALIVE_S + 20 ms": one heartbeat checked for just before that and written a little late, by a busy runner,
	# would fail that without the watchdog being any less sure to fire
	times = [held["at"]] + [t for t, _ in port.Lines() if held["at"] < t < held["end"]] + [held["end"]]
	quiet_ms = max(np.diff(times)) / 1e6
	assert quiet_ms >= 2 * 250, (quiet_ms, [(t - held["at"]) / 1e6 for t in times])
	# Heartbeats before it, as usual
	assert any(x == "hb" and t < held["at"] for t, x in port.Lines())


def test_a_slow_row_log_write_holds_up_neither_the_stale_check_nor_the_heartbeat(monkeypatch, tmp_path):
	# One write of the rows' log held 1.5 s by the disk, the laser on, campy-live's rows then stopping: the laser
	# still goes off about --stale-ms (200) after the last row, and the heartbeat goes on. Before, the write was on
	# the decision thread: off came 1.7 s after the last row
	port = SketchPort()
	from campy.frametimes import GrowingNpy

	class SlowLog(GrowingNpy):
		calls = 0

		def Append(self, values):
			SlowLog.calls += 1
			if SlowLog.calls == 5:
				time.sleep(1.5)
			return super().Append(values)
	monkeypatch.setattr(rules, "GrowingNpy", SlowLog)
	last = {}

	def feed_rows(feed, runner):
		for k in range(1, 6):
			feed.Write(make_row(k, IN_NEST, t_ns=clock.HostNs()))
			last["row"] = clock.HostNs()
			time.sleep(1 / 60)
		time.sleep(1.8)
	runner, events = run_on_port(monkeypatch, tmp_path, port, LASER_RULE, feed_rows)
	off = next(t for t, x in port.Lines() if x.startswith("off 2"))
	assert 150 <= (off - last["row"]) / 1e6 <= 700, (off - last["row"]) / 1e6
	written = [t for t, x in port.Lines() if x == "hb" and last["row"] < t < last["row"] + 1_400_000_000]
	assert len(written) >= 10
	assert len(np.load(str(tmp_path / "rules.npy"))) == 5 # every row logged in the end


# ---------------------------------------------------------------- campy-live ends or restarts mid-recording

def alloff_after(port, t):
	# The board's alloff after host time t (campy-rules' clean exit; it also sends one as it starts)
	return next((u for u, x in port.Lines() if x == "alloff" and u >= t), None)


def until(test, seconds=5.0):
	deadline = time.monotonic() + seconds
	while not test() and time.monotonic() < deadline:
		time.sleep(0.005)
	return test()


def test_campy_live_restarting_keeps_the_session_trains_and_the_rules_resume(monkeypatch, tmp_path):
	# campy-live ends mid-recording (campy-session restarts it): the laser goes off at once, the session's train goes
	# on (no "run 1 0", no alloff), the heartbeat too; then the new campy-live's feed comes and the rule, still true,
	# switches the laser on again from a fresh start. Before, campy-rules ended, and its alloff stopped the train
	port = SketchPort()
	marks = {}

	def feed_rows(feed, runner):
		for k in range(1, 6):
			feed.Write(make_row(k, IN_NEST, t_ns=clock.HostNs()))
			time.sleep(1 / 60)
		time.sleep(0.05)
		marks["gone"] = clock.HostNs()
		feed.Close() # campy-live ended; the cameras record on
		assert until(lambda: runner.counts["live_gaps"] == 1 and runner.results is None)
		time.sleep(1.0) # 4 x the board's watchdog_ms
		marks["back"] = clock.HostNs()
		feed.publisher = feed.Publisher() # campy-session's next campy-live
		assert until(lambda: runner.results is not None)
		for k in range(100, 106):
			feed.Write(make_row(k, IN_NEST, t_ns=clock.HostNs()))
			time.sleep(1 / 60)
		time.sleep(0.1)
	# --bound-ms 0: no limit on a set's age, which isn't what this test checks (the refused switch-ons' test does).
	# On a busy CI runner (Windows, 4 workers) sets 1 and 2 were now and then decided over 40 ms after they were
	# written: rightly refused as late, so the laser came on with set 3 ("on 2 3"), and this test failed
	runner, events = run_on_port(monkeypatch, tmp_path, port, LASER_RULE, feed_rows, cameras=True, bound_ms=0)
	lines = port.Lines()
	switches = [(t, x) for t, x in lines if x.split()[0] in ("on", "off", "run", "alloff")]
	texts = [x for _, x in switches]
	assert texts[:3] == ["alloff", "run 1 -1", "on 2 1"] # campy-rules starts with an alloff
	off = [t for t, x in switches if x == "off 2"]
	assert len(off) == 1 and 0 <= (off[0] - marks["gone"]) / 1e6 < 300 # off at once, not when campy-rules ended
	gap = [x for t, x in switches if marks["gone"] <= t < marks["back"]]
	assert gap == ["off 2"] # the train keeps running: no "run 1 0", no alloff
	after = [x for t, x in switches if t >= marks["back"]]
	assert after[0].startswith("on 2 ") and int(after[0].split()[2]) >= 100 # the new feed's sets, from a fresh start
	assert after[-1] == "alloff" and "run 1 0" not in after[:-1] # Ctrl-C (the test's stop): all off
	# The board heard campy-rules all through the gap: the heartbeat at its usual pace (HEARTBEAT_S, 50 ms; about
	# 62 ms on Windows' 15.6 ms ticks), never quiet near the watchdog's 250 ms more than once, never a stop. Before,
	# the heartbeat stopped for all of the gap; a waiting loop slowed to 300 ms leaves a 200 ms hush every round.
	# One is let by: a busy runner (4 tests at once) can write a heartbeat late, which isn't campy-rules' doing
	heard = [t for t, x in lines if marks["gone"] <= t <= marks["back"]]
	gaps_ms = np.diff(heard) / 1e6
	assert len(heard) >= 8 and sum(gaps_ms >= 200) <= 1 and max(gaps_ms) < 500, list(gaps_ms.round())
	assert runner.counts["watchdog"] == 0 and runner.counts["live_gaps"] == 1
	gone = [e for e in events if e["kind"] == "live_gone"]
	back = [e for e in events if e["kind"] == "live_back"]
	assert len(gone) == 1 and len(back) == 1 and back[0]["back"] and back[0]["why"] is None
	assert 0.9 <= back[0]["gap_s"] < 3 and gone[0]["heard_ns"] == back[0]["gone_ns"]
	summary = json.load(open(str(tmp_path / "rules.json")))
	assert summary["live_gaps"][0]["back"] and summary["counts"]["live_gaps"] == 1
	said = " ".join(runner.said_lines)
	assert "campy-live ended: pose rules off, session trains on (violet), waiting for campy-live" in said
	assert "campy-live is back after" in said
	rows = np.load(str(tmp_path / "rules.npy"))
	assert list(rows["frame"]) == list(range(1, 6)) + list(range(100, 106)) # one log through the restart


def test_the_recording_ending_while_campy_live_is_gone_ends_campy_rules_with_alloff(monkeypatch, tmp_path):
	port = SketchPort()
	marks = {}

	def feed_rows(feed, runner):
		for k in range(1, 6):
			feed.Write(make_row(k, IN_NEST, t_ns=clock.HostNs()))
			time.sleep(1 / 60)
		time.sleep(0.05)
		feed.Close()
		assert until(lambda: runner.counts["live_gaps"] == 1)
		time.sleep(0.3)
		marks["ended"] = clock.HostNs()
		feed.cameras.Close() # then the recording ends
		assert until(lambda: alloff_after(port, marks["ended"]), 3)
		marks["stopped"] = not runner.stop.is_set()
	runner, events = run_on_port(monkeypatch, tmp_path, port, LASER_RULE, feed_rows, cameras=True)
	assert marks["stopped"] # it ended by itself
	alloff = alloff_after(port, marks["ended"])
	assert (alloff - marks["ended"]) / 1e6 < 1500 # within a look at the cameras (RECORDING_CHECK_S) and the exit
	back = [e for e in events if e["kind"] == "live_back"]
	assert len(back) == 1 and not back[0]["back"] and back[0]["why"] == "the recording ended"
	assert any("the recording ended while campy-live was gone" in x for x in runner.said_lines)


def knows_the_cameras(runner):
	# campy-rules has taken the recording's cameras (Recording.Snap: at its first look between sets, once sets came)
	return lambda: runner.recording is not None and runner.recording.Known()


def test_the_recording_ending_first_ends_campy_rules_with_campy_live(monkeypatch, tmp_path):
	# The usual end: the cameras stop, then campy-live ends: no waiting, everything off as before.
	# The recording ends only once campy-rules has taken its cameras, as with a real one (campy-rules started before
	# it, looking between sets 0.2 ms apart). This test's recording is 5 sets, about 150 ms, and campy-rules sets its
	# board up (about 10 commands and their answers) after the test sees it: GitHub's Windows runner, busy, twice
	# looked first only after the recording had ended (18 November), and so said "campy-live ended." alone (the test
	# below makes that start late on purpose)
	port = SketchPort()
	marks = {}

	def feed_rows(feed, runner):
		for k in range(1, 6):
			feed.Write(make_row(k, IN_NEST, t_ns=clock.HostNs()))
			time.sleep(1 / 60)
		assert until(knows_the_cameras(runner))
		time.sleep(0.05)
		marks["ended"] = clock.HostNs()
		feed.cameras.Close()
		feed.Close()
		assert until(lambda: alloff_after(port, marks["ended"]), 3)
	runner, events = run_on_port(monkeypatch, tmp_path, port, LASER_RULE, feed_rows, cameras=True)
	alloff = alloff_after(port, marks["ended"])
	assert (alloff - marks["ended"]) / 1e6 < 1000
	assert runner.counts["live_gaps"] == 0
	assert not [e for e in events if e["kind"] in ("live_gone", "live_back")]
	# How it says so: campy-live's results ending with the cameras' (seen together), or, when it looks at the cameras
	# between the two (the test closes them a moment apart, as campy-acquire and campy-live end; a busy runner let it
	# look in between once, GitHub's Windows runner on 18 November), the cameras' feeds ending, then the results'. Both
	# are this test's end; "campy-live ended." alone would mean it never knew the recording's cameras
	ends = [x for x in runner.said_lines if "ended" in x]
	assert any("campy-live ended, and the recording with it" in x or "the recording ended (its cameras' live feeds "
		"did), and campy-live's results stopped with it" in x for x in ends), ends


def test_a_recording_over_before_campy_rules_looks_ends_it_at_once(monkeypatch, tmp_path):
	# campy-rules' loop starts only after the recording's cameras and campy-live's results have both ended (what a
	# busy runner did to the test above, here on purpose): its first look finds the cameras ended, so it never knew
	# them recording. It ends at once all the same: everything off, no wait for campy-live, no gap counted
	port = SketchPort()
	marks = {}
	over = threading.Event()
	loop = rules.Runner.Loop

	def late(self, *args):
		assert until(over.is_set)
		return loop(self, *args)
	monkeypatch.setattr(rules.Runner, "Loop", late)

	def feed_rows(feed, runner):
		for k in range(1, 6):
			feed.Write(make_row(k, IN_NEST, t_ns=clock.HostNs()))
			time.sleep(1 / 60)
		marks["ended"] = clock.HostNs()
		feed.cameras.Close()
		feed.Close()
		over.set()
		assert until(lambda: alloff_after(port, marks["ended"]), 3)
	runner, events = run_on_port(monkeypatch, tmp_path, port, LASER_RULE, feed_rows, cameras=True)
	assert (alloff_after(port, marks["ended"]) - marks["ended"]) / 1e6 < 1000
	assert not runner.recording.Known() # the cameras had ended at its first look
	assert runner.counts["rows"] == 5 and runner.counts["live_gaps"] == 0
	assert not [e for e in events if e["kind"] in ("live_gone", "live_back")]
	assert [x for x in runner.said_lines if "ended" in x] == ["campy-rules: campy-live ended."]


@pytest.mark.parametrize("cameras, arg", [(False, {}), (True, {"live_wait_s": 0.0})])
def test_without_camera_rings_or_with_live_wait_0_campy_rules_ends_with_campy_live(monkeypatch, tmp_path, cameras,
		arg):
	# Can't tell the recording goes on (a campy-live that doesn't name its rings), or --live-wait-s 0: as before
	port = SketchPort()

	def feed_rows(feed, runner):
		for k in range(1, 4):
			feed.Write(make_row(k, IN_NEST, t_ns=clock.HostNs()))
			time.sleep(1 / 60)
		time.sleep(0.05)
		t = clock.HostNs()
		feed.Close()
		assert until(lambda: alloff_after(port, t), 3)
	runner, events = run_on_port(monkeypatch, tmp_path, port, LASER_RULE, feed_rows, cameras=cameras, **arg)
	assert runner.counts["live_gaps"] == 0
	assert any(x == "campy-rules: campy-live ended." for x in runner.said_lines)


def test_a_stale_feed_ends_campy_rules_once_the_cameras_feeds_end(monkeypatch, tmp_path):
	# campy-live hung (its feed stays open, no sets) and the recording ends: campy-rules ends too. Before, it waited
	# for the hung campy-live's feed to end
	port = SketchPort()
	marks = {}

	def feed_rows(feed, runner):
		for k in range(1, 6):
			feed.Write(make_row(k, IN_NEST, t_ns=clock.HostNs()))
			time.sleep(1 / 60)
		marks["stale"] = clock.HostNs()
		time.sleep(0.6) # stale: the laser off, the train on
		assert not alloff_after(port, marks["stale"])
		marks["ended"] = clock.HostNs()
		feed.cameras.Close()
		assert until(lambda: alloff_after(port, marks["ended"]), 3)
	runner, events = run_on_port(monkeypatch, tmp_path, port, LASER_RULE, feed_rows, cameras=True)
	alloff = alloff_after(port, marks["ended"])
	assert (alloff - marks["ended"]) / 1e6 < 1500
	assert runner.counts["stale"] == 1
	assert any("the recording ended (its cameras' live feeds did)" in x for x in runner.said_lines)


def test_recording_tells_a_killed_or_new_recording_from_one_that_goes_on():
	prefix = name()
	cams = CameraRings(prefix)
	try:
		r = rules.Recording()
		assert not r.Known() and not r.GoesOn()
		r.Snap(cams.names + ["{}-nope".format(prefix)])
		assert r.Known() and r.GoesOn() and sorted(r.rings) == sorted(cams.names)
		cams.writers[0].Close() # one camera stopped: the others record on
		assert r.GoesOn()
		cams.Close()
		assert not r.GoesOn()
	finally:
		cams.Close()
	# The next recording's rings, of the same names: not this recording
	again = CameraRings(prefix)
	try:
		assert not r.GoesOn()
	finally:
		again.Close()
	# Rings left recording by a campy that was killed (their camera process gone)
	dead = subprocess.Popen([sys.executable, "-c", "pass"])
	dead.wait()
	killed = CameraRings(name(), pid=dead.pid)
	try:
		r = rules.Recording()
		r.Snap(killed.names)
		assert not r.Known()
	finally:
		killed.Close()


def test_refractory_counts_from_the_last_start_across_a_release():
	# A reward pulsed, the feed went stale (or campy-live restarted): the rule starts over, but its next pulse still
	# waits refractory_s from the last one
	r = build({"outputs": OUT, "rules": [{"name": "t", "refractory_s": 0.1, "when": {"test": {"every": 1}},
		"do": {"output": "reward"}}]})
	ms = 1_000_000
	assert [c[3] for c in r.Step(make_row(1), 0)[1]] == ["pulse 3 50000"]
	r.Release()
	assert r.Step(make_row(2), 50 * ms)[1] == [] # 50 ms later: not yet
	assert r.Step(make_row(3), 90 * ms)[1] == []
	assert [c[3] for c in r.Step(make_row(4), 110 * ms)[1]] == ["pulse 3 50000"]


@VIA
@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal for the simulated board")
def test_the_board_sketch_keeps_the_session_train_and_never_fires_its_watchdog_while_campy_live_is_gone(tmp_path, via,
		outputs_sim):
	# The sketch itself, in real time with a 60 Hz trigger: campy-live gone for 2 s (4 x watchdog_ms) while the
	# cameras record. The session train's pin keeps pulsing on its frames, the laser goes off, the board's watchdog
	# never fires; the laser comes back on with the new campy-live's sets.
	# watchdog_ms 500 here, not the usual 250: the simulated board and campy-rules are two processes on a CI runner
	# that runs 4 tests at once, and a 250 ms stall of either one (the simulator checks its watchdog before reading
	# what came while it was held up) now and then fired it (ARM runner, November 2026). How campy-rules itself keeps
	# the heartbeat's pace through the gap is checked from its own log of what it sent, below.
	# SIM_CLOCK=host, as in test_live_rules_switch_the_board_with_the_frame_and_its_latency (#699): a real board's clock
	# goes on whatever holds its sketch up, and the simulator's default clock doesn't. On a busy CI runner it fell 70 to
	# 600 ms behind the computer's, campy-rules' clock map put each trigger that much too early, and every "on" was
	# rightly refused as late (bound_ms 60) and sent again with the next set: ['on', 'on', 'on', ...] (CI, 5, 10 and
	# 17 December 2026). The simulator is held up below before each run of sets, so every run checks that case
	sim_log = tmp_path / "sim.log"
	env = dict(os.environ, SIM_INPUT="10:300000:16667:3000:100000", SIM_CLOCK="host")
	board_sim = SimBoard(outputs_sim, sim_log, "ready campy_outputs", env=env, iobox=through(via, tmp_path))
	prefix = name()
	cams = CameraRings(prefix)
	feed = Feed(prefix, rings=cams.names)
	out = str(tmp_path / "live")
	config = dict(LASER_RULE, board={"trigger_pin": 10, "bound_ms": 60, "watchdog_ms": 500})
	args = args_for(prefix, out)
	args.port = board_sim.port
	runner = rules.Runner(args, config)
	said = []
	runner.say = said.append
	thread, result = start(runner)
	marks = {}

	def rows(count):
		board = runner.board
		k0 = next(reversed(board.rises))
		for k in range(k0 + 1, k0 + 1 + count):
			assert until(lambda: k in board.rises, 10)
			rise = board.RiseHostNs(k)
			feed.Write(make_row(k, IN_NEST, t_ns=rise + 5_000_000 if rise is not None else clock.HostNs()))

	def held_up():
		# The simulator held up for 30 ms, as a busy computer does, 3 times in 0.3 s: on its default clock, which leaves
		# the 90 ms out, every set after is refused as late
		for _ in range(3):
			time.sleep(0.07)
			pause(board_sim.proc, 0.03)
	try:
		assert until(lambda: runner.board is not None and len(runner.board.rises) >= 5 and
			runner.board.clock.Ready(), 30)
		board = runner.board
		held_up()
		rows(10)
		time.sleep(0.05)
		marks["gone"] = clock.HostNs()
		feed.Close()
		assert until(lambda: runner.results is None and runner.counts["live_gaps"] == 1, 30)
		time.sleep(2.0)
		marks["back"] = clock.HostNs()
		feed.publisher = feed.Publisher()
		assert until(lambda: runner.results is not None, 30)
		held_up()
		rows(10)
		time.sleep(0.2)
	finally:
		runner.stop.set()
		thread.join(10)
		feed.Close()
		cams.Close()
		board_sim.close()
	assert result.get("code") == 0, said
	# What campy-rules sent the board through the gap, on its own clock: the heartbeat at its usual pace
	# (HEARTBEAT_S, 50 ms), quiet for 200 ms or more at most once (a busy runner), never for 500. This is what
	# catches a waiting loop slowed to 300 ms (a 200 ms hush every round), which the 500 ms watchdog wouldn't.
	# Said with any watchdog below, to tell a stalled runner from a bug
	board_log = [line.split() for line in open(out + ".board.txt")]
	sent = [int(w[0]) for w in board_log if w[1:2] == [">"] and marks["gone"] <= int(w[0]) <= marks["back"]]
	gaps_ms = np.diff(sent) / 1e6
	pace = "{} lines sent in the gap, {} of them 200 ms or more after the one before, at most {:.0f} ms".format(
		len(sent), sum(gaps_ms >= 200), max(gaps_ms))
	assert len(sent) >= 15 and sum(gaps_ms >= 200) <= 1 and max(gaps_ms) < 500, pace
	assert runner.counts["watchdog"] == 0, (pace, said)
	assert not [w for w in board_log if w[1:2] == ["wd"]], pace # the board never said wd
	events = [json.loads(l) for l in open(out + ".events.jsonl")]
	laser = [e for e in events if e["kind"] == "command" and e["output"] == "laser"]
	answers = [(e["command"], e.get("answer")) for e in laser]
	# What the board did: on, off, on (then off once the test's sets stop: stale). A switch-on refused as late
	# (campy-rules' bound_ms, or the board's "err late": a set held up on a busy runner) is no switch: it is logged,
	# and sent again with the next set while the rule holds (test_refused_switch_ons_are_sent_again_with_the_next_sets)
	ok = [(e.get("answer") or "").startswith("ok ") for e in laser]
	done = [e["command"].split()[0] for e, made in zip(laser, ok) if made]
	assert done[:3] == ["on", "off", "on"], answers
	upto = [i for i, made in enumerate(ok) if made][2] # (an answer to the last stale "off" may not come before the stop)
	refused = [e for e, made in zip(laser[:upto], ok) if not made]
	assert all(e["action"] == "on" and e["answer"].startswith(("late ", "err late ")) for e in refused), answers
	# The laser's own pin on the board (pin 4): high with the first sets, low within campy-live's gap, high again
	pin4 = [(int(w[0]), int(w[2])) for w in (line.split() for line in sim_log.read_text().splitlines())
		if len(w) == 3 and w[0].isdigit() and w[1] == "4"]
	assert any(level for _, level in pin4), pin4
	changes = pin4[[level for _, level in pin4].index(1):] # from its first rise (setup's alloff set it low before)
	assert [level for _, level in changes][:3] == [1, 0, 1], changes
	assert marks["gone"] < board.clock.HostNs(changes[1][0]) < marks["back"], (changes, marks)
	# The session's train (violet, pin 3, every 2nd frame) pulsed all through the gap: ~30 pulses a second
	pin3 = [line.split() for line in sim_log.read_text().splitlines() if line.split()[1:3] == ["3", "1"]]
	assert len(pin3) >= 40
	pulses = [e for e in events if e["kind"] == "pulse" and e["channel"] == 1 and e.get("rise_ns")]
	during = [p for p in pulses if marks["gone"] + 100_000_000 < p["rise_ns"] < marks["back"]]
	assert len(during) >= 20, len(during)


# ---------------------------------------------------------------- an operant box's inputs (sketch version 3)

POKE = {"poke": {"input": 0, "pin": "A0", "pull": "up"}}


def test_a_poke_rewarded_only_when_mouse_2_is_at_the_port():
	# all: [the poke, mouse 2's nose in the port]: a poke while mouse 2 is elsewhere gives nothing
	r = build({"outputs": OUT, "inputs": POKE, "regions": {"port": NEST}, "rules": [
		{"name": "m2_poke", "when": {"all": [{"input": "poke"}, {"inside": {"region": "port", "animal": 2,
			"node": "nose"}}]}, "do": {"output": "reward", "action": "pulse"}}]})
	poke = r.inputs["poke"]
	inside, outside = {2: {"nose": [50, 50, 10]}}, {2: {"nose": [500, 50, 10]}}
	poke.Set(False)
	t = lambda k: int(k * 16_666_667)
	assert r.Step(make_row(1, inside), t(1))[1] == []        # mouse 2 there, no poke
	poke.Edge(True)
	assert r.Step(make_row(2, outside), t(2))[1] == []       # a poke, mouse 2 elsewhere
	poke.Edge(False)
	assert r.Step(make_row(3, inside), t(3))[1] == []
	poke.Edge(True)
	assert [c[3] for c in r.Step(make_row(4, inside), t(4))[1]] == ["pulse 3 50000"]
	assert r.inputs["poke"].count == 2


def test_an_input_shorter_than_a_frame_still_counts_once():
	# A lick between two sets (active, then inactive before the next set): true for that set only
	r = build({"outputs": OUT, "inputs": {"lick": {"input": 3, "pin": "A3", "pull": "down", "debounce_ms": 0.5}},
		"rules": [{"name": "lick", "when": {"input": "lick"}, "do": {"output": "laser"}}]})
	lick = r.inputs["lick"]
	lick.Set(False)
	t = lambda k: int(k * 16_666_667)
	assert r.Step(make_row(1), t(1))[1] == []
	lick.Edge(True)
	lick.Edge(False)
	assert [c[3] for c in r.Step(make_row(2), t(2))[1]] == ["on 2"]
	assert [c[3] for c in r.Step(make_row(3), t(3))[1]] == ["off 2"]


def test_an_input_unknown_without_a_board_never_switches_on():
	r = build({"outputs": OUT, "inputs": POKE, "rules": [{"name": "p", "when": {"input": "poke"},
		"do": {"output": "laser"}}]})
	assert all(c == [] for c in steps(r, [make_row(k) for k in range(1, 20)]))


def test_inputs_are_set_up_on_the_board():
	r = build({"outputs": OUT, "inputs": POKE, "rules": []})
	assert r.Setup()[-1] == "in 0 100 1 0 1000"
	free = r.Free()
	assert "in 7 -1" in free and "servo 3 -1" in free and "link 0 -1" in free
	assert [c for c in free if c.startswith("pin")] == ["pin 4 -1", "pin 5 -1", "pin 6 -1", "pin 7 -1"]
	assert build({"outputs": OUT, "rules": []}).Free()[-1] == "servo 3 -1" # no inputs: the channels keep their pins
	with pytest.raises(rules.RulesError, match=r"input poke and output laser are both on D4"):
		build({"outputs": OUT, "inputs": {"poke": {"input": 0, "pin": 4}}, "rules": []})
	with pytest.raises(rules.RulesError, match=r"no input 'nose_poke'"):
		build({"outputs": OUT, "inputs": POKE, "rules": [{"when": {"input": "nose_poke"}, "do": {"output": "laser"}}]})


@VIA
@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal for the simulated board")
def test_live_rules_reward_pokes_from_the_board(tmp_path, via, outputs_sim):
	"""
	The whole path with an input: the sketch in real time, a 60 Hz trigger, a poke on A0 (pulled low) every 0.25 s,
	rows into the results feed. A rule rewards each poke: the board says each edge (logged, with its frame), the
	rules see it with the next set, and the reward pulse follows.
	"""
	period_us = 16667
	sim_log = tmp_path / "sim.log"
	env = dict(os.environ, SIM_INPUT="10:300000:{}:3000:100000;30:500000:250000:40000:1000".format(period_us))
	board_sim = SimBoard(outputs_sim, sim_log, "ready campy_outputs", env=env, iobox=through(via, tmp_path))
	prefix = name()
	feed = Feed(prefix)
	out = str(tmp_path / "live")
	config = {"board": {"trigger_pin": 10, "bound_ms": 200, "watchdog_ms": 250},
		"outputs": {"reward": {"channel": 3, "pin": 5, "pulse_ms": 2}}, "inputs": POKE,
		"rules": [{"name": "poke", "when": {"input": "poke"}, "do": {"output": "reward", "action": "pulse"}}]}
	args = args_for(prefix, out)
	args.port = board_sim.port
	runner = rules.Runner(args, config)
	said = []
	runner.say = said.append
	thread, result = start(runner)
	try:
		assert until(lambda: "code" in result or (runner.board is not None and len(runner.board.rises) >= 5 and
			runner.board.clock.Ready()), 60), said
		assert "code" not in result, (result, said)
		board = runner.board
		k0 = next(reversed(board.rises))
		for k in range(k0 + 1, k0 + 90): # 1.5 s of sets: about 6 pokes
			deadline = time.monotonic() + 10
			while k not in board.rises and time.monotonic() < deadline:
				time.sleep(0.0005)
			rise = board.RiseHostNs(k)
			feed.Write(make_row(k, t_ns=rise + 5_000_000 if rise is not None else clock.HostNs()))
		time.sleep(0.3)
	finally:
		runner.stop.set()
		thread.join(10)
		feed.Close()
		board_sim.close()
	assert result.get("code") == 0, said
	events = [json.loads(l) for l in open(out + ".events.jsonl")]
	pokes = [e for e in events if e["kind"] == "input" and e["active"] == 1]
	assert len(pokes) >= 4, events
	for e in pokes:
		# (seen in real time: later than the edge on a busy computer)
		# (or a little before it: the sketch stamps an edge with the time it read just before looking at the pins,
		# and the edge can come in between; seen 1 us early on GitHub's runner. On a busy computer the simulated
		# board's process can pause between the two reads: up to 3.7 ms in 472 runs on a loaded Mac, so 10 ms)
		off = (e["board_us"] - 500000) % 250000
		assert e["input"] == "poke" and (off < 50000 or off > 250000 - 10000) and e["board_frame"] >= 1, e
	pulses = [e for e in events if e["kind"] == "command" and e["command"].startswith("pulse 3 2000")]
	# Each poke rewarded once (a poke lasts 40 ms: two or three sets, one start of the rule), within a few sets. Only
	# pokes in the frames fed (up to set k0 + 89): the board keeps stamping pokes during the wait and the stop after
	# the last set, with no set to reward them, one usually and two when a busy computer makes the stop slow
	fed = [e for e in pokes if e["board_frame"] <= k0 + 89]
	assert abs(len(pulses) - len(fed)) <= 1, (pokes, pulses)
	summary = json.load(open(out + ".json"))
	assert summary["inputs"]["poke"]["went_active"] == len(pokes) and summary["counts"]["inputs"] >= 2 * len(pokes) - 1
	assert any(l.startswith("> in 0 100 1 0 1000") for l in [x.split(" ", 1)[1] for x in open(out + ".board.txt")])


# ---------------------------------------------------------------- light: an LED in a camera's view

LIT = [20, 10, 8, 6] # the LED's region in cam1's frames: x, y, w, h


class LightCams:
	"""A recording's camera rings (campy's camera processes make them), cam1 seeing an LED at LIT, dark or lit."""

	def __init__(self, prefix, shape=(48, 64, 1), slots=8, frame_rate=60.0):
		self.names = ["{}-{}".format(prefix, i) for i in range(len(CAMERAS))]
		self.shape = shape
		description = json.dumps({"kind": livefeed.CAMERA_KIND, "pid": os.getpid()})
		self.writers = [livefeed.RingWriter(n, shape, np.uint8, slots, frameRate=frame_rate, camera=i,
			cameraName=CAMERAS[i], description=description) for i, n in enumerate(self.names)]

	def Write(self, k, gray=10, host_ns=None):
		# Frame k of every camera, all dark (10) but cam1's LED region, at gray
		dark = np.full(self.shape, 10, np.uint8)
		lit = dark.copy()
		x, y, w, h = LIT
		lit[y:y + h, x:x + w] = gray
		for i, writer in enumerate(self.writers):
			writer.Write(lit if i == 1 else dark, k, host_ns or clock.HostNs())

	def Close(self):
		for writer in self.writers:
			writer.Close()


@pytest.fixture
def light_cams():
	made = []

	def Make(prefix=None, **kwargs):
		cams = LightCams(prefix or name(), **kwargs)
		made.append(cams)
		return cams
	yield Make
	for cams in made:
		cams.Close()


def light_rules(above=150, leave=None, roi=LIT, output="laser"):
	light = {"camera": "cam1", "roi": roi, "above": above}
	if leave is not None:
		light["leave"] = leave
	return {"outputs": {"laser": {"channel": 2, "pin": 4}, "mark": {"channel": 3, "pin": 5, "pulse_ms": 2}},
		"rules": [{"name": "led", "when": {"light": light}, "do": {"output": output}}]}


def light_of(r):
	(light,) = r.frames.lights
	return light


@pytest.mark.parametrize("light, words", [
	(5, r"light is \{camera, roi"),
	({"roi": LIT, "above": 100}, "needs camera"),
	({"camera": "cam9", "roi": LIT, "above": 100}, "no camera 'cam9'"),
	({"camera": "cam1", "above": 100}, "needs roi"),
	({"camera": "cam1", "roi": [1, 2, 3], "above": 100}, r"roi is \[x, y, w, h\]"),
	({"camera": "cam1", "roi": [0, 0, 0, 4], "above": 100}, r"roi is \[x, y, w, h\]"),
	({"camera": "cam1", "roi": [-1, 0, 4, 4], "above": 100}, r"roi is \[x, y, w, h\]"),
	({"camera": "cam1", "roi": [0.5, 0, 4, 4], "above": 100}, r"roi is \[x, y, w, h\]"),
	({"camera": "cam1", "roi": [True, 0, 4, 4], "above": 100}, r"roi is \[x, y, w, h\]"),
	({"camera": "cam1", "roi": LIT}, "needs above"),
	({"camera": "cam1", "roi": LIT, "above": "bright"}, "is not a number"),
	({"camera": "cam1", "roi": LIT, "above": 100, "leave": 120}, "leave must be at most above"),
	({"camera": "cam1", "roi": LIT, "above": 100, "threshold": 50}, "light has no threshold"),
])
def test_a_bad_light_condition_says_why(light, words):
	with pytest.raises(rules.RulesError, match=words):
		build({"outputs": OUT, "rules": [{"name": "led", "when": {"light": light}, "do": {"output": "laser"}}]})


def test_a_light_region_outside_the_cameras_frames_is_refused_at_start(light_cams):
	cams = light_cams() # 64 x 48 frames
	r = rules.Rules(light_rules(roi=[60, 40, 8, 6]), desc(), rules.Frames(cams.names))
	with pytest.raises(rules.RulesError, match=r"rule led: the region \[60, 40, 8, 6\] is outside camera cam1's "
			r"frames \(64 x 48 pixels\)"):
		r.frames.Start(40, 60)
	r.Close()


def test_light_is_the_regions_mean_above_below_and_with_hysteresis(light_cams):
	# above 150, leave 100: on above 150; while on, off only at 100 or below; while off, 140 stays off
	cams = light_cams()
	said = []
	r = rules.Rules(light_rules(above=150, leave=100), desc(), rules.Frames(cams.names, said.append))
	r.frames.Start(40, 60) # 8 frames at 60 fps (133 ms) hold a 40 ms bound: nothing said
	light = light_of(r)
	grays = [10, 200, 120, 160, 100, 140, 151]
	for k, gray in enumerate(grays, 1):
		cams.Write(k, gray)
	got = []
	for k in range(1, len(grays) + 1):
		values, commands = r.Step(make_row(k), k * 16_666_667)
		got.append((values[0], light.value, [c[3] for c in commands]))
	assert got == [(0, 10.0, []), (1, 200.0, ["on 2"]), (1, 120.0, []), (1, 160.0, []), (0, 100.0, ["off 2"]),
		(0, 140.0, []), (1, 151.0, ["on 2"])]
	assert said == [] and light.read == 7 and not any(light.missing.values())
	assert (light.low, light.high) == (10.0, 200.0)
	r.Close()


def test_light_takes_the_mean_over_the_region_and_its_channels(light_cams):
	cams = light_cams(shape=(48, 64, 3))
	frame = np.zeros((48, 64, 3), np.uint8)
	frame[10:16, 20:28] = [30, 60, 90] # the region: its channels' mean is 60
	frame[16:22, 20:28] = 180 # below it, half of a region twice as tall
	cams.writers[1].Write(frame, 1, clock.HostNs())
	r = rules.Rules(light_rules(above=59.5), desc(), rules.Frames(cams.names))
	assert light_of(r)(make_row(1), False) is True and light_of(r).value == 60.0
	tall = rules.Rules(light_rules(roi=[20, 10, 8, 12]), desc(), rules.Frames(cams.names))
	assert light_of(tall)(make_row(1), False) is False and light_of(tall).value == 120.0 # (60 + 180) / 2
	r.Close()
	tall.Close()


def test_light_reads_the_cameras_own_frame_and_is_unknown_for_a_camera_left_out(light_cams):
	cams = light_cams()
	for k, gray in [(12, 10), (13, 200)]:
		cams.Write(k, gray)
	said = []
	r = rules.Rules(light_rules(), desc(), rules.Frames(cams.names, said.append))
	light = light_of(r)
	row = make_row(13)
	assert light(row, False) is True
	# cam1 lost a frame before: its own frame of set 14 is numbered 13 (cam_frame), the others' 14
	row = make_row(14)
	row["cam_frame"] = [14, 13, 14]
	assert light(row, False) is True and light.read == 2
	row = make_row(15)
	row["cam_frame"] = [15, 12, 15]
	assert light(row, False) is False
	# campy-live left cam1 out of the set (its feed stalled): cam_frame -1 and host_ns 0, so unknown, never a guess
	row = make_row(16)
	row["cam_frame"] = [16, -1, 16]
	assert light(row, False) is None and np.isnan(light.value)
	row = make_row(17)
	row["host_ns"][1] = 0
	assert light(row, False) is None
	assert light.missing["not_in_set"] == 2 and len(said) == 1 and "left camera cam1 out of set 16" in said[0]
	r.Close()


def test_light_is_unknown_when_its_frame_was_replaced_is_not_there_yet_or_is_being_written(light_cams):
	cams = light_cams() # 8 slots
	said = []
	r = rules.Rules(light_rules(), desc(), rules.Frames(cams.names, said.append))
	light = light_of(r)
	for k in range(1, 21):
		cams.Write(k, 200)
	assert light(make_row(5), False) is None    # its slot holds frame 13 now: replaced
	assert light(make_row(13), False) is True   # still there
	assert light(make_row(25), False) is None   # not written yet: its slot holds frame 17
	# Frame 20, as the camera begins writing frame 28 into its slot (begin first, then the frame, then end): left alone
	cams.writers[1].ring.slotFields[20 % 8, livefeed.BEGIN] = 28
	assert light(make_row(20), False) is None
	assert light.missing == dict(not_in_set=0, replaced=1, replaced_while_read=1, not_yet=1, no_feed=0, outside=0)
	assert light.read == 1 and len(said) == 3, said
	assert "camera cam1's frame 5 was replaced in its live feed (by frame 13) before its set's results came" in said[0], said
	assert "The feed holds 8 frames, 133 ms at 60 fps; liveFeedSlots sets how many." in said[0], said
	assert "hasn't got frame 25 (that slot holds frame 17)" in said[1], said
	assert "frame 20 was being replaced in its live feed as campy-rules read it" in said[2], said
	# A rule on it: unknown keeps the rule as it was for missing_ms, then false; never switches on from it
	r2 = rules.Rules(light_rules(), desc(), rules.Frames(cams.names))
	assert all(c == [] for c in steps(r2, [make_row(k) for k in range(1, 13)]))
	r.Close()
	r2.Close()


def test_a_lit_frame_replaced_before_its_results_came_makes_the_rule_switch_on_at_the_next_lit_frame(light_cams):
	# The LED lit for frames 10 to 15. Sets 1 to 9 come in time; then the camera writes frames 10 to 18 before set
	# 10's results come (a slow set): frame 10's slot (8 slots) holds frame 18 by then. Its light is unknown, which
	# keeps the rule off, and the rule switches on at frame 11, the first lit frame still in the feed: a latency
	# measurement would see the slow set as one frame more of wait, not as a miss
	cams = light_cams() # 8 slots
	said = []
	r = rules.Rules(light_rules(), desc(), rules.Frames(cams.names, said.append))
	light = light_of(r)
	got = {}
	for k in range(1, 10):
		cams.Write(k, 10)
		got[k] = r.Step(make_row(k), k * 16_666_667)
	for k in range(10, 19):
		cams.Write(k, 200 if k <= 15 else 10)
	for k in range(10, 19):
		got[k] = r.Step(make_row(k), k * 16_666_667)
	commands = {k: [c[3] for c in got[k][1]] for k in got if got[k][1]}
	assert commands == {11: ["on 2"], 16: ["off 2"]}, commands
	assert [got[k][0][0] for k in range(9, 17)] == [0, -1, 1, 1, 1, 1, 1, 0]
	assert light.missing["replaced"] == 1 and light.read == 17
	assert "camera cam1's frame 10 was replaced in its live feed (by frame 18)" in said[0], said
	r.Close()


@pytest.mark.parametrize("slots, fps, bound_ms, need", [(8, 60, 200, 13), (12, 60, 200, 13), (30, 150, 200, 31),
	(13, 60, 200, 0), (31, 150, 200, 0), (8, 60, 40, 0), (8, 150, 40, 0), (8, 30, 40, 0), (8, 60, 0, 0)])
def test_light_refuses_to_start_on_a_feed_shorter_than_bound_ms_needs(light_cams, slots, fps, bound_ms, need):
	# A light rule measures latency: a feed that doesn't hold a set's frame for the whole bound would count a slow
	# set as wait. 8 frames (the default) hold the default 40 ms bound at 30, 60 and 150 fps; 200 ms needs 13 at
	# 60 fps and 31 at 150 (bound_ms x fps / 1000, and one to spare); bound_ms 0: no bound, nothing to hold
	cams = light_cams(slots=slots, frame_rate=float(fps))
	r = rules.Rules(light_rules(), desc(), rules.Frames(cams.names))
	if need:
		with pytest.raises(rules.RulesError, match=r"camera cam1's live feed holds {} frames, \d+ ms at {} fps, and "
				r"bound_ms \({} ms\) needs {}\..* liveFeedSlots: {} or more, or lower bound_ms".format(
				slots, fps, bound_ms, need, need)):
			r.frames.Start(bound_ms, fps)
	else:
		r.frames.Start(bound_ms, fps)
	r.Close()


def test_light_says_once_when_the_next_recordings_feed_is_too_short_and_reads_on(light_cams, monkeypatch):
	# Start checked the first recording's feeds; the next recording's, made again shorter, can't stop campy-rules
	# then: said once, and its sets read as they come
	monkeypatch.setattr(rules, "LIGHT_RETRY_S", 0.0)
	prefix = name()
	cams = light_cams(prefix, slots=16)
	said = []
	r = rules.Rules(light_rules(), desc(), rules.Frames(cams.names, said.append))
	r.frames.Start(200, 60)
	light = light_of(r)
	cams.Write(1, 200)
	assert light(make_row(1), False) is True and said == []
	cams.Close()
	again = light_cams(prefix, slots=8)
	for k in (1, 2, 3):
		again.Write(k, 200)
	got = [light(make_row(k), False) for k in (1, 2, 3)]
	assert got[-1] is True and set(got) <= {None, True}, got
	short = [l for l in said if "liveFeedSlots: 13 or more" in l]
	assert len(short) == 1 and "camera cam1's live feed holds 8 frames, 133 ms at 60 fps" in short[0], said
	r.Close()


def test_light_waits_for_a_feed_that_cant_be_opened_and_opens_a_new_recordings_again(light_cams, monkeypatch):
	monkeypatch.setattr(rules, "LIGHT_RETRY_S", 0.0)
	prefix = name()
	names = ["{}-{}".format(prefix, i) for i in range(len(CAMERAS))]
	said = []
	r = rules.Rules(light_rules(), desc(), rules.Frames(names, said.append))
	r.frames.Start(40, 60) # no feed yet: said, and tried again later
	light = light_of(r)
	assert light(make_row(1), False) is None and light.missing["no_feed"] == 1
	assert len(said) == 1 and "camera cam1's live feed {}-1 can't be opened".format(prefix) in said[0], said
	cams = light_cams(prefix)
	cams.Write(2, 200)
	assert light(make_row(2), False) is True
	# The recording ends, and the next one makes its rings again, frames from 1: campy-rules lets go of the ended
	# feed and opens the new one (POSIX: a new ring of that name; Windows: the same memory, made again)
	cams.Close()
	again = light_cams(prefix)
	for k in (1, 2, 3):
		again.Write(k, 200)
	got = [light(make_row(k), False) for k in (1, 2, 3)]
	assert got[-1] is True and set(got) <= {None, True}, got
	r.Close()
	assert r.frames.readers == {} and light.region is None


def test_light_in_a_replay_is_unknown_even_if_the_log_names_the_feeds(tmp_path, capsys, light_cams):
	cams = light_cams()
	for k in range(1, 9):
		cams.Write(k, 200) # lit, in feeds the log's summary names: a replay still never reads them
	log = str(tmp_path / "campy-live_x")
	np.save(log + ".npy", np.array([make_row(k) for k in range(1, 61)]))
	with open(log + ".json", "w") as f:
		json.dump(dict(cameras=CAMERAS, nodes=NODES, calibration="/x/calibration.toml", animals=3, rings=cams.names), f)
	path = write_rules(str(tmp_path / "rules.yaml"), light_rules())
	assert rules.Main([path, "--replay", log + ".npy"]) == 0
	said = capsys.readouterr().out
	assert "1 light condition: a replay has no camera frames" in said and "it is unknown on every set" in said, said
	assert "led" in said and "started     0 times" in said
	assert open(log + ".rules.events.jsonl").read() == ""


@pytest.mark.parametrize("feeds", [True, False])
def test_light_in_a_dry_run_reads_the_cameras_feeds_or_is_unknown_without_them(tmp_path, light_cams, feeds):
	prefix = name()
	cams = light_cams(prefix)
	feed = Feed(prefix, rings=cams.names if feeds else None) # without: a campy-live that doesn't name its feeds
	out = str(tmp_path / "dry")
	args = args_for(prefix, out)
	args.dry_run = True
	runner = rules.Runner(args, light_rules())
	said = []
	runner.say = said.append
	thread, result = start(runner)
	grays = [200 if 6 <= k < 12 else 10 for k in range(1, 21)]
	try:
		assert until(lambda: "code" in result or runner.rules is not None), said
		time.sleep(0.1)
		for k, gray in enumerate(grays, 1):
			cams.Write(k, gray)
			feed.Write(make_row(k, t_ns=clock.HostNs()))
			time.sleep(1 / 60)
		time.sleep(0.1)
	finally:
		runner.stop.set()
		thread.join(5)
		feed.Close()
	assert result.get("code") == 0, said
	events = [json.loads(l) for l in open(out + ".events.jsonl")]
	commands = [(e["command"], e["frame"], e["answer"]) for e in events if e["kind"] == "command"]
	rows = np.load(out + ".npy")
	(light,) = json.load(open(out + ".json"))["light"]
	assert list(rows["frame"]) == list(range(1, 21))
	if feeds:
		assert commands == [("on 2", 6, "dry run"), ("off 2", 12, "dry run")]
		assert list(rows["light"][:, 0]) == grays
		assert light["read"] == 20 and not any(light["unknown"].values()), light
		assert (light["gray_min"], light["gray_max"]) == (10.0, 200.0)
	else:
		assert commands == []
		assert np.isnan(rows["light"]).all() and (rows["values"][:, 0] == -1).all()
		assert light["read"] == 0 and light["unknown"]["no_feed"] == 20, light
		assert any("campy-live's results don't name its cameras' live feeds, so it is unknown on every set" in l
			for l in said), said
	assert light["camera"] == "cam1" and light["roi"] == LIT and light["ring"] == (cams.names[1] if feeds else None)


def test_reading_a_light_region_takes_microseconds(light_cams):
	# On the decision path, once per set: a 1280 x 1024 frame's 8 x 6 region, its feed checked, copied and averaged.
	# A few microseconds on a Mac (see the pull request); the bound is far above it, for a busy CI runner
	cams = light_cams(shape=(1024, 1280, 1))
	for k in range(1, 9):
		cams.Write(k, 200)
	r = rules.Rules(light_rules(), desc(), rules.Frames(cams.names))
	light = light_of(r)
	rows = [make_row(k) for k in range(1, 9)]
	times = []
	for i in range(2000):
		t0 = time.perf_counter_ns()
		light(rows[i % 8], False)
		times.append(time.perf_counter_ns() - t0)
	assert light.read == 2000
	assert np.median(times) < 200_000, np.percentile(times, [50, 99])
	r.Close()


@VIA
@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal for the simulated board")
def test_live_light_pulses_once_per_lit_stretch_and_decides_only_after_its_sets_3d(tmp_path, via, outputs_sim,
		light_cams):
	"""
	The whole path with an LED in cam1's view: the sketch in real time with a
	60 Hz trigger; at each trigger the cameras' frames into their live feeds,
	cam1's lit for 1 frame, then for 6; each set's row 2 triggers later, as
	campy-live's inference and 3D take, its pose3d_ns stamped as it goes in.
	A light rule pulses once per lit stretch, on its first lit frame, and
	decides only once that set's row came: decided_ns >= pose3d_ns, though the
	pixels were in the feed 2 frames before. The feeds hold 16 frames (267 ms),
	more than the 200 ms bound needs (13), as campy-rules requires: a hold-up
	of this test's loop on a busy machine then delays the rows without the
	frames being replaced before them.
	"""
	period_us = 16667
	sim_log = tmp_path / "sim.log"
	env = dict(os.environ, SIM_INPUT="10:300000:{}:3000:100000".format(period_us), SIM_CLOCK="host")
	board_sim = SimBoard(outputs_sim, sim_log, "ready campy_outputs", env=env, iobox=through(via, tmp_path))
	prefix = name()
	cams = light_cams(prefix, slots=16)
	feed = Feed(prefix, rings=cams.names)
	out = str(tmp_path / "live")
	config = light_rules(above=105, output="mark") # halfway between the LED off (10) and on (200)
	config["rules"][0]["do"]["action"] = "pulse"
	config["board"] = {"trigger_pin": 10, "bound_ms": 200, "watchdog_ms": 250}
	args = args_for(prefix, out)
	args.port = board_sim.port
	runner = rules.Runner(args, config)
	said = []
	runner.say = said.append
	thread, result = start(runner)
	in_feed = {} # frame: when its pixels were in the camera's feed
	try:
		assert until(lambda: "code" in result or (runner.board is not None and len(runner.board.rises) >= 5 and
			runner.board.clock.Ready()), 60), said
		assert "code" not in result, (result, said)
		board = runner.board
		k0 = next(reversed(board.rises))
		first, last = k0 + 2, k0 + 62
		lit = {k0 + 10} | set(range(k0 + 30, k0 + 36))
		host = {}
		for k in range(first, last):
			deadline = time.monotonic() + 10
			while k not in board.rises and time.monotonic() < deadline:
				time.sleep(0.0005)
			assert k in board.rises, (k, said)
			rise = board.RiseHostNs(k)
			host[k] = rise + 5_000_000 if rise is not None else clock.HostNs() # reached the host 5 ms after its trigger
			cams.Write(k, 200 if k in lit else 10, host_ns=host[k])
			in_feed[k] = clock.HostNs()
			j = k - 2
			if j >= first:
				row = make_row(j, t_ns=host[j])
				row["pose3d_ns"] = clock.HostNs() # its 3D done now, 2 frames after its pixels were in the feed
				feed.Write(row)
		time.sleep(0.3)
	finally:
		runner.stop.set()
		thread.join(10)
		feed.Close()
		board_sim.close()
	assert result.get("code") == 0, said
	events = [json.loads(l) for l in open(out + ".events.jsonl")]
	commands = [e for e in events if e["kind"] == "command"]
	assert [e["frame"] for e in commands] == [k0 + 10, k0 + 30], commands
	for e in commands:
		assert e["command"] == "pulse 3 2000 {}".format(e["frame"]) and e["answer"].startswith("ok pulse 3"), e
		assert e["decided_ns"] >= e["pose_ns"] > in_feed[e["frame"]], e # the row, not the pixels, let it decide
		assert 0 < e["after_us"] / 1e3 <= 200, e
	pulses = [e for e in events if e["kind"] == "pulse"]
	assert len(pulses) == 2, pulses
	rows = np.load(out + ".npy")
	assert list(rows["frame"]) == list(range(first, last - 2))
	assert [int(v) for v in rows["light"][:, 0]] == [200 if k in lit else 10 for k in range(first, last - 2)]
	(light,) = json.load(open(out + ".json"))["light"]
	assert light["read"] == len(rows) and not any(light["unknown"].values()), light
	assert not any("liveFeedSlots" in l for l in said), said
