"""campy-box (campy/box.py): an operant box's task file, and its runs, on a scripted board and on the board's sketch
running in real time (tests/arduino_sim live)."""

import argparse, json, os, subprocess, sys, threading, time

import pytest
import yaml

from campy import box, clock
from campy.trigger import outputs
from simboard import ROOT, VIA, SimBoard, through

TASK = """
board: {trigger_pin: 10, watchdog_ms: 250}
inputs:
  poke_left:  {input: 0, pin: A0, pull: up}
  poke_right: {input: 1, pin: A1, pull: up}
  lever:      {input: 2, pin: A2, pull: down, debounce_ms: 5}
outputs:
  valve: {channel: 0, pin: D2, pulse_ms: 40}
  cue:   {channel: 1, pin: D3, max_on_s: 60}
  mark:  {channel: 2, pin: D4, pulse_ms: 5}
servos:
  door: {servo: 0, pin: D11, positions: {closed: 1000, open: 2000}, safe: closed, speed_us_per_s: 2000}
links:
  mark_pokes:  {when: poke_left, do: {output: mark}, armed: always}
  reward_left: {when: poke_left, do: {output: valve}}
task:
  start: iti
  end: {trials: 2}
  states:
    iti:
      do: [{servo: door, to: closed}, {output: cue, action: off}]
      after_s: 0.05
      next: ready
    ready:
      trial: true
      do: [{servo: door, to: open}, {output: cue, action: on}]
      arm: {reward_left: 1}
      on: {poke_left: reward, poke_right: iti}
      after_s: 30
      next: iti
    reward:
      do: [{output: cue, action: off}, {note: rewarded}]
      after_s: 0.05
      next: iti
"""


def Task(text=TASK, **changes):
	config = yaml.safe_load(text)
	for path, value in changes.items():
		where = config
		keys = path.split("__")
		for k in keys[:-1]:
			where = where[k]
		if value is None:
			del where[keys[-1]]
		else:
			where[keys[-1]] = value
	return config


def test_the_board_is_set_up_from_a_clean_slate():
	b = box.Box(Task())
	setup = b.Setup()
	# Everything freed first, whatever another task left on the board, then this box
	assert setup[:23] == ["alloff", "cam 0", "camsync -1"] + ["link {} -1".format(n) for n in range(8)] + \
		["in {} -1".format(n) for n in range(8)] + ["servo {} -1".format(n) for n in range(4)]
	assert setup[23:] == ["pin 3 -1", "pin 4 -1", "pin 5 -1", "pin 6 -1", "pin 7 -1", "trig 10", "watchdog 250",
		"pin 0 2", "group 0 0", "max 0 0", "pin 1 3", "group 1 0", "max 1 60000000", "pin 2 4", "group 2 0", "max 2 0",
		"in 0 100 1 0 1000", "in 1 101 1 0 1000", "in 2 102 2 1 5000", "servo 0 11 1000 2000 1000 2000",
		"link 0 0 1 1 2 5000", "link 1 0 1 1 0 40000", "linkwatch 2000", "quiet 60 0"]
	assert b.SessionStarts() == ["arm 0 -1"]
	b.all_lines = True # --all-lines
	assert b.Setup()[-1] == "quiet 1 1"


def test_check_shows_the_states():
	said = []
	box.Check(box.Box(Task()), say=said.append)
	text = "\n".join(said)
	assert "  iti: does door to closed, cue off; after 0.05 s -> ready" in text
	assert "  ready: starts a trial; does door to open, cue on; arms reward_left (x1); poke_left on -> reward; " \
		"poke_right on -> iti; after 30 s -> iti" in text


def test_on_and_off_unquoted_are_words():
	# YAML 1.1 reads them as true and false
	b = box.Box(Task())
	actions = b.states["iti"].actions
	assert [a.command for a in actions] == ["move 0 1000", "off 1"]
	assert [t.to for t in b.states["ready"].on] == ["reward", "iti"]


@pytest.mark.parametrize("changes, message", [
	(dict(inputs__lever__pin="A9"), r"pin 'A9'"),
	(dict(inputs__lever__pin="D2"), r"output valve and input lever are both on D2|input lever and output valve"),
	(dict(servos__door__pin="D10"), r"the camera trigger and servo door are both on D10"),
	(dict(servos__door__safe="ajar"), r"'ajar' is none of its positions"),
	(dict(servos__door__positions={"closed": 1000, "open": 2600}), r"2600 us is outside"),
	(dict(links__reward_left__when="nose"), r"when: must be one of the inputs"),
	(dict(task__states__ready__on={"poke_middle": "reward"}), r"no input or pose 'poke_middle'"),
	(dict(task__states__ready__next="nowhere"), r"no state 'nowhere'"),
	(dict(task__states__ready__arm={"mark_pokes": 1}), r"armed always already"),
	(dict(task__states__reward__next=None), r"after_s needs next"),
	(dict(task__states__reward__dance=True), r"unknown keys dance"),
	(dict(task__start="begin"), r"start: no state 'begin'"),
	(dict(outputs__cue__channel=0), r"outputs: two of them have the same number"),
	(dict(board__watchdog_ms=20), r"watchdog_ms must be 50-10000"),
	(dict(task__states__reward__do=[{"output": "cue", "action": "burst"}]), r"burst needs the output to have a train"),
])
def test_mistakes_in_the_file_are_said(changes, message):
	with pytest.raises(box.BoxError, match=message):
		box.Box(Task(**changes))


# ---------------------------------------------------------------- a run, on a scripted board

class FakeBoard:
	"""A serial port whose board answers every command as campy_outputs 4 does, and says what the test says."""

	def __init__(self):
		self.written, self.incoming = [], []
		self.lock = threading.Lock()

	def write(self, data):
		command = data.decode().strip()
		words = command.split()
		now = clock.HostNs() // 1000
		with self.lock:
			self.written.append(command)
			if command == "hb":
				return
			if command == "id":
				reply = "ok campy_outputs {}".format(outputs.VERSION)
			elif command == "time":
				reply = "ok time {} 0 -1".format(now)
			elif words[0] in ("pulse", "on"):
				reply = "ok {} {} {} -1 -1".format(words[0], words[1], now)
			elif words[0] == "off":
				reply = "ok off {} {}".format(words[1], now)
			elif words[0] == "move":
				reply = "ok move {} {} {} -1 -1".format(words[1], words[2], now)
			elif words[0] == "cam" and len(words) > 2:
				self.period = int(words[1])
				reply = "ok cam {} {}".format(words[1], len(words) - 2)
			elif words[0] == "camgo":
				self.t0 = now
				reply = "ok camgo {} {} {}".format(words[1], now, self.period)
			elif words[0] == "camstop":
				reply = "ok camstop 42"
			else:
				reply = "ok " + command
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

	def Sent(self):
		with self.lock:
			return [c for c in self.written if c not in ("hb", "time")]

	def close(self):
		pass


# How long a test waits for campy-box's run to end once it is stopped or done. Its stop is bounded at about 6 s by
# design (a second for the cameras' end, the last clock sync's 2 s, linkwatch 0 and alloff a second each, the reading
# thread a second), about 1.1 s on a free machine; its events file is written out only as the run ends (Run closes
# it). On GitHub's Windows runner, busy with the other workers' tests, a 5 s join ran out before the run had ended and
# the events read were none (29 November, PR #576): so a generous ceiling, and the tests that read the run's files
# check that it ended
JOIN_S = 30.0


def ended(thread, said):
	assert not thread.is_alive(), ("campy-box's run had not ended {:g} s after it was stopped".format(JOIN_S), said)


def until(test, seconds=5.0):
	deadline = time.monotonic() + seconds
	while not test() and time.monotonic() < deadline:
		time.sleep(0.002)
	return test()


def start(config, tmp_path, port=None, duration_s=0.0):
	args = argparse.Namespace(task=None, port="", out=str(tmp_path / "box"), check=False, duration_s=duration_s)
	runner = box.Runner(args, box.Box(config), connection=port)
	said = []
	runner.say = said.append
	result = {}
	thread = threading.Thread(target=lambda: result.setdefault("code", runner.Run()), daemon=True)
	thread.start()
	return runner, thread, result, said


def events(tmp_path):
	return [json.loads(l) for l in open(str(tmp_path / "box.events.jsonl"))]


def read_status(path):
	# campy-box's status file while campy-box rewrites it every second (written beside it, then moved into place): not
	# there yet, or on Windows not openable for the moment it is replaced (PermissionError on GitHub's Windows runner,
	# 17 November), is "not yet", as campy-session's BoxStatus takes it
	try:
		with open(path) as f:
			return json.load(f)
	except (OSError, ValueError):
		return {}


def test_a_poke_rewards_and_the_task_ends_after_its_trials(tmp_path):
	port = FakeBoard()
	runner, thread, result, said = start(Task(), tmp_path, port)
	try:
		for trial in (1, 2):
			assert until(lambda: runner.state == "ready" and runner.trial == trial), (runner.state, said)
			assert until(lambda: "arm 1 1" in port.Sent()[-3:])
			t = 1_000_000 * trial
			port.Say("i 0 1 {} {} 300".format(t, 10 * trial)) # poke_left: the board fires both links itself
			port.Say("x 0 0 {} {} 1".format(t, 10 * trial))
			port.Say("x 1 0 {} {} 1".format(t, 10 * trial))
			port.Say("p 2 {} {} {}".format(10 * trial, t + 5, t + 5005)) # mark_pokes' 5 ms pulse, as the board says it
			port.Say("p 0 {} {} {}".format(10 * trial, t + 5, t + 40005))
			assert until(lambda: runner.state != "ready"), said
		thread.join(JOIN_S)
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
	assert result["code"] == 0, said
	sent = port.Sent()
	# The setup, the always-armed link, then the states: ready arms the reward once; leaving it disarms it
	assert sent[:2] == ["id", "alloff"] and "arm 0 -1" in sent
	after = sent[sent.index("arm 0 -1") + 1:]
	assert after[:2] == ["move 0 1000", "off 1"]
	assert after[2:5] == ["move 0 2000", "on 1", "arm 1 1"]
	assert after[5:7] == ["arm 1 0", "off 1"]
	assert after[-1] == "alloff" # the end: the box made safe
	ev = events(tmp_path)
	states = [(e["state"], e["why"], e["trial"]) for e in ev if e["kind"] == "state"]
	assert states == [("iti", "start", 0), ("ready", "timer", 1), ("reward", "input", 1), ("iti", "timer", 1),
		("ready", "timer", 2), ("reward", "input", 2), ("iti", "timer", 2)]
	reward = [e for e in ev if e["kind"] == "state" and e["state"] == "reward"][0]
	assert (reward["input"], reward["board_us"], reward["frame"], reward["after_us"]) == ("poke_left", 1_000_000, 10,
		300)
	pokes = [e for e in ev if e["kind"] == "input"]
	assert [(e["input"], e["active"], e["frame"], e["state"]) for e in pokes] == [("poke_left", 1, 10, "ready"),
		("poke_left", 1, 20, "ready")]
	assert all(e["host_ns"] is not None for e in pokes) # on campy's host clock
	links = [(e["link"], e["done"]) for e in ev if e["kind"] == "link"]
	assert links == [("mark_pokes", True), ("reward_left", True)] * 2
	pulses = [e for e in ev if e["kind"] == "pulse"]
	assert [(p["output"], p["frame"], p["fall_us"] - p["rise_us"]) for p in pulses] == [("mark", 10, 5000),
		("valve", 10, 40000), ("mark", 20, 5000), ("valve", 20, 40000)]
	assert [e["text"] for e in ev if e["kind"] == "note"] == ["rewarded", "rewarded"]
	assert ev[-1]["kind"] == "end" and ev[-1]["why"] == "2 trials"
	summary = json.load(open(str(tmp_path / "box.json")))
	assert summary["trials"] == 2 and summary["ended"] == "2 trials"
	assert summary["counts"]["inputs"]["poke_left"] == 2 and summary["counts"]["links"]["reward_left"] == 2
	assert summary["counts"]["states"] == {"iti": 3, "ready": 2, "reward": 2}
	assert os.path.exists(str(tmp_path / "box.board.txt"))


class LateArmBoard(FakeBoard):
	"""A board that saw a poke before ready's arm reached it (campy-box held up as ready began): the poke's line (and
	the always-armed link's) before the arm's answer, as the board says them in its order."""

	def write(self, data):
		if data.decode().strip() == "arm 1 1" and not getattr(self, "early", False):
			self.early = True
			with self.lock:
				self.incoming.append(b"i 0 1 500000 3 100\r\n")
				self.incoming.append(b"x 0 0 500000 3 1\r\n")
		FakeBoard.write(self, data)


def test_a_poke_the_board_saw_before_the_arm_moves_nothing(tmp_path):
	# Its reward link didn't fire, so the task doesn't move on it either: no reward state without the reward
	port = LateArmBoard()
	runner, thread, result, said = start(Task(task__end={"trials": 1}), tmp_path, port)
	try:
		assert until(lambda: runner.counts["before_arm"] == 1), (runner.state, said)
		time.sleep(0.1)
		assert runner.state == "ready"
		port.Say("i 0 1 1000000 10 300") # after the arm: the board fires both links, the task moves
		port.Say("x 0 0 1000000 10 1")
		port.Say("x 1 0 1000000 10 1")
		assert until(lambda: runner.state != "ready"), said
		thread.join(JOIN_S)
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
	assert result["code"] == 0, said
	ev = events(tmp_path)
	pokes = [(e["board_us"], e["state"], e.get("before_arm")) for e in ev if e["kind"] == "input"]
	assert pokes == [(500000, "ready", ["reward_left"]), (1000000, "ready", None)]
	states = [(e["state"], e["why"]) for e in ev if e["kind"] == "state"]
	assert states == [("iti", "start"), ("ready", "timer"), ("reward", "input"), ("iti", "timer")]
	assert [e for e in ev if e["kind"] == "state" and e["state"] == "reward"][0]["board_us"] == 1000000
	summary = json.load(open(str(tmp_path / "box.json")))
	assert summary["counts"]["before_arm"] == 1 and summary["counts"]["links"]["reward_left"] == 1
	assert sum("before it had reward_left armed" in s for s in said) == 1, said


def test_a_lever_pressed_five_times(tmp_path):
	# Fixed ratio 5: the 5th press in the state moves on; releases don't count
	config = Task(task__states__ready__on={"lever": {"to": "reward", "count": 5}}, task__end={"trials": 1})
	port = FakeBoard()
	runner, thread, result, said = start(config, tmp_path, port)
	try:
		assert until(lambda: runner.state == "ready")
		for n in range(4):
			port.Say("i 2 1 {} 0 -1".format(1000 * n))
			port.Say("i 2 0 {} 0 -1".format(1000 * n + 500))
		time.sleep(0.1)
		assert runner.state == "ready"
		port.Say("i 2 1 9000 0 -1")
		thread.join(JOIN_S)
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
	ev = events(tmp_path)
	reward = [e for e in ev if e["kind"] == "state" and e["state"] == "reward"]
	assert len(reward) == 1 and reward[0]["board_us"] == 9000 and reward[0]["frame"] is None # no camera yet


def test_after_the_watchdog_the_task_starts_over(tmp_path):
	config = Task(task__end={"trials": 5})
	port = FakeBoard()
	runner, thread, result, said = start(config, tmp_path, port, duration_s=3)
	try:
		assert until(lambda: runner.state == "ready")
		n = len(port.Sent())
		port.Say("wd 123456")
		assert until(lambda: runner.counts["watchdog"] == 1)
		assert until(lambda: "arm 0 -1" in port.Sent()[n:]) # the always-armed link again
		assert until(lambda: runner.state == "ready" and runner.trial == 2)
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
	ev = events(tmp_path)
	whys = [(e["state"], e["why"]) for e in ev if e["kind"] == "state"]
	assert ("iti", "watchdog") in whys
	assert any("watchdog made the box safe" in s for s in said)


def test_random_times_and_choices_come_again_with_the_seed(tmp_path):
	config = Task(task__seed=7, task__states__iti__after_s=[0.01, 0.03],
		task__states__iti__next={"ready": 1, "reward": 1}, task__states__ready__after_s=0.02, task__end={"trials": 3})
	picks = []
	for run in range(2):
		folder = tmp_path / str(run)
		folder.mkdir()
		port = FakeBoard()
		runner, thread, result, said = start(config, folder, port, duration_s=1.0)
		thread.join(JOIN_S)
		picks.append([e["state"] for e in events(folder) if e["kind"] == "state"])
		assert json.load(open(str(folder / "box.json")))["seed"] == 7
	assert picks[0] == picks[1] and "reward" in picks[0]


def test_a_board_that_restarts_stops_the_task(tmp_path):
	port = FakeBoard()
	runner, thread, result, said = start(Task(), tmp_path, port)
	try:
		assert until(lambda: runner.state == "ready")
		port.Say("ready campy_outputs 4")
		thread.join(JOIN_S)
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
	assert json.load(open(str(tmp_path / "box.json")))["ended"] == "board restarted"


def test_main_check(tmp_path, capsys):
	path = tmp_path / "task.yaml"
	path.write_text(TASK)
	assert box.Main([str(path), "--check"]) == 0
	assert "reward_left (x1)" in capsys.readouterr().out
	path.write_text(TASK.replace("pull: down", "pull: sideways"))
	assert box.Main([str(path), "--check"]) == 2


# ---------------------------------------------------------------- the board's sketch, in real time

@VIA
@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal for the simulated board")
def test_pokes_on_the_simulated_board(tmp_path, via, outputs_sim):
	"""
	The whole path: campy-box, the sketch in real time on a pty, a 60 Hz camera trigger, and a nose poke on A0
	(pull-up, active low) every 0.4 s. Each poke in the ready state is rewarded by the board itself (a link), with
	the frame it fell in; the task counts its trials and the door servo moves.
	"""
	period_us = 16667
	pokes = "30:500000:400000:30000:1000" # A0 (pin 30 on the simulated board): 30 ms pokes every 0.4 s
	env = dict(os.environ, SIM_INPUT="10:300000:{}:3000:100000;{}".format(period_us, pokes))
	log_path = tmp_path / "sim.log"
	with SimBoard(outputs_sim, log_path, "ready campy_outputs", env=env, iobox=through(via, tmp_path)) as board:
		# The board's watchdog at its longest: a test computer that holds campy-box (or the whole computer) up past the
		# usual 250 ms trips it, as it should, and the box goes safe, a trial without its reward (a 300 ms hold-up did,
		# on a Mac, 18 November). The watchdog's own tests are above; here, the pokes' path
		config = Task(task__end={"trials": 3}, task__states__iti__after_s=0.1,
			servos__door__speed_us_per_s=0, board__watchdog_ms=10000)
		args = argparse.Namespace(task=None, port=board.port, out=str(tmp_path / "box"), check=False,
			duration_s=30)
		runner = box.Runner(args, box.Box(config))
		said = []
		runner.say = said.append
		code = runner.Run()
	assert code == 0, said
	ev = events(tmp_path)
	summary = json.load(open(str(tmp_path / "box.json")))
	assert summary["ended"] == "3 trials", (summary, said)
	rewards = [e for e in ev if e["kind"] == "link" and e["link"] == "reward_left"]
	assert len(rewards) == 3 and all(e["done"] for e in rewards)
	# Every move to reward was on a poke the board rewarded. A test computer that holds campy-box up as ready begins
	# arms the reward late, and the board sees a poke before it: no reward, and the task doesn't move on it either (1 s,
	# held up on purpose on a Mac, 18 November: before_arm)
	rewarded = {e["board_us"] for e in rewards}
	assert all(e["board_us"] in rewarded for e in ev if e["kind"] == "state" and e["state"] == "reward"), rewards
	assert all(e["board_us"] not in rewarded for e in ev if e["kind"] == "input" and e.get("before_arm"))
	pokes = [e for e in ev if e["kind"] == "input" and e["active"] == 1]
	period = 400000
	for e in pokes:
		# Each poke's board time is when the board saw the simulated sensor pull the pin down (in real time, as soon as
		# the process runs: later on a busy computer), and its frame the one it fell in. Or a little before it: the
		# sketch stamps an edge with the time it read just before looking at the pins, and the edge can come in between
		# (up to 10 ms, as in campy-rules' live test, tests/test_rules.py)
		off = (e["board_us"] - 500000) % period
		assert off < 50000 or off > period - 10000, e
		assert e["frame"] >= 1 and 0 <= e["after_us"], e
	valve = [e for e in ev if e["kind"] == "pulse" and e["output"] == "valve"]
	assert len(valve) == 3
	overran = []
	for r, p in zip(rewards, valve):
		# Each pulse rises after its poke, lasts at least its 40 ms, and is over before the next poke (400 ms after
		# this one): a pulse that never ended fails. One still on at the next poke too, but for one: the simulated
		# board ends a pulse at its first clock read past it, so a test computer that holds it up then makes it as
		# long as the hold-up (529 ms, the whole Mac held up 500 ms on purpose, 18 November)
		assert r["board_us"] <= p["rise_us"] and p["rise_us"] + 40000 <= p["fall_us"], (r, p)
		if p["fall_us"] >= r["board_us"] + period:
			overran.append((r, p))
		assert p["frame"] == r["frame"]
	assert len(overran) <= 1, overran
	# How late each rose and how long it lasted, by the middle one of the three: within 50 ms of its poke and under
	# 100 ms. Not each one: in real time the simulated board ends a pulse at its first clock read past it, and each
	# read sleeps 50 us, so on a busy computer the process wakes later and the pulse is longer (42.3 ms once on
	# GitHub's Python 3.9 runner, 13 November, and 102.3 ms there on 18 November; campy-rules' live test saw 54 ms;
	# the simulated board once held up ~270 ms, in the one-board test below). A hold-up between seeing the poke and
	# the rise makes the rise late the same way. On a Mac, 40 runs 4 at a time beside 48 busy loops: at most 7.1 ms
	# late and 46.7 ms long. The exact timing is tests/test_outputs_sketch.py's, on a simulated clock
	late = sorted(p["rise_us"] - r["board_us"] for r, p in zip(rewards, valve))
	widths = sorted(p["fall_us"] - p["rise_us"] for p in valve)
	assert late[len(late) // 2] < 50000 and widths[len(widths) // 2] < 100000, (late, widths, valve)
	moves = [e for e in ev if e["kind"] == "servo"]
	assert {e["position"] for e in moves} == {"open", "closed"}
	sim_log = log_path.read_text()
	assert "pwm" in sim_log # the door's PWM


@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal for the simulated board")
def test_a_poke_before_the_arm_on_the_simulated_board(tmp_path, outputs_sim):
	"""
	A poke while the reward's arm is on its way, on the board's own sketch: the first arm is held up until the sketch
	has said a poke. The board marks that poke (a link always armed) and gives no reward for it, so the task stays in
	ready, and the next poke is rewarded. The scripted boards' order of lines (HeldArmBoard, LateArmBoard) is the sketch's.
	"""
	import serial
	env = dict(os.environ, SIM_INPUT="30:500000:400000:30000:1000") # A0: a 30 ms poke every 0.4 s
	with SimBoard(outputs_sim, tmp_path / "sim.log", "ready campy_outputs", env=env) as board:
		def Pokes():
			return board.read_text().count("i 0 1 ")

		class HeldArmPort(serial.Serial):
			held = False

			def write(self, data):
				if data == b"arm 1 1\n" and not self.held:
					self.held, before = True, Pokes()
					assert until(lambda: Pokes() > before, JOIN_S), "the simulated board said no poke"
				return serial.Serial.write(self, data)

		port = HeldArmPort(port=board.port, baudrate=outputs.BAUD, timeout=0.005, write_timeout=0.5)
		config = Task(task__end={"trials": 1}, servos__door__speed_us_per_s=0, board__watchdog_ms=10000)
		args = argparse.Namespace(task=None, port="", out=str(tmp_path / "box"), check=False, duration_s=30)
		runner = box.Runner(args, box.Box(config), connection=port)
		said = []
		runner.say = said.append
		code = runner.Run()
	assert code == 0, said
	ev = events(tmp_path)
	early = [e["board_us"] for e in ev if e["kind"] == "input" and e.get("before_arm") == ["reward_left"]]
	links = {name: [e["board_us"] for e in ev if e["kind"] == "link" and e["link"] == name and e["done"]]
		for name in ("mark_pokes", "reward_left")}
	moved = [e["board_us"] for e in ev if e["kind"] == "state" and e["state"] == "reward"]
	assert early and set(early) <= set(links["mark_pokes"]), (early, links, said)
	assert len(moved) == 1 and moved == links["reward_left"] and moved[0] > max(early), (moved, early, links, said)
	assert json.load(open(str(tmp_path / "box.json")))["ended"] == "1 trials"


@VIA
@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal for the simulated board")
def test_beside_a_pico_the_box_goes_on_between_its_bouts(tmp_path, via, outputs_sim):
	"""
	ChronicRecord's two boards: the Pico pulses the cameras in bouts with the cameras off between them, and the box's
	board counts those pulses on D10. Here, on the sketch in real time: two bouts of 90 pulses at 60 Hz (3 ms wide, as
	the Pico's), 1.2 s apart, and a poke every 0.4 s through both and the pause. The task starts with the first pulse
	and goes on through the pause; a poke there is rewarded at once (the board's links don't wait for a frame), with
	the last frame before the pause and how long after it; the count goes on with the next bout, which the board says
	came after a pause (gap); and a train locked to the frames makes no pulse while there are none.
	"""
	period = 16667
	b1, b2, n = 1500000, 4200000, 90 # the bouts' first pulses, and pulses in each
	b1_end, b2_end = b1 + (n - 1) * period, b2 + (n - 1) * period
	pokes = "30:1700000:400000:30000:12" # A0: 30 ms pokes every 0.4 s from 1.7 s: three in the pause (3.3, 3.7, 4.1 s)
	env = dict(os.environ, SIM_INPUT="10:{}:{}:3000:{};10:{}:{}:3000:{};{}".format(b1, period, n, b2, period, n, pokes))
	log_path = tmp_path / "sim.log"
	with SimBoard(outputs_sim, log_path, "ready campy_outputs", env=env, iobox=through(via, tmp_path)) as board:
		# The board's watchdog at its longest, as above: a test computer that holds campy-box up past the usual 250 ms
		# trips it, as it should, and the box goes safe, every link disarmed, so a poke then is neither rewarded nor
		# marked (a 0.5 s hold-up as ready began, in the pause, did just that)
		config = Task(task__end={"trials": 1000}, task__states__iti__after_s=0.02, servos__door__speed_us_per_s=0,
			board__watchdog_ms=10000)
		config["outputs"]["strobe"] = {"channel": 3, "pin": "D5", "run": "session",
			"train": {"every": 1, "phase": 0, "offset_us": 0, "width_us": 2000}}
		args = argparse.Namespace(task=None, port=board.port, out=str(tmp_path / "box"), check=False,
			duration_s=6.5, start_with_frames=True, stop_file="", recording_folder="", launcher_pid=0, ready_file="",
			status_file="")
		runner = box.Runner(args, box.Box(config))
		said = []
		runner.say = said.append
		code = runner.Run()
	assert code == 0, said
	ev = events(tmp_path)
	# The task started with the first pulse (the loop wakes with it: frame 2 on a very busy test computer)
	assert [e for e in ev if e["kind"] == "state"][0]["first_frame"] in (1, 2)
	# The second bout's first pulse, said to come after a pause: 1.22 s after the first bout's last (later on a busy
	# computer, if the simulated board's process wakes late)
	gap, = [e for e in ev if e["kind"] == "gap"]
	assert 1150 < gap["gap_ms"] < 1500, gap
	k = gap["frame"] # the second bout's first frame; k - 1 the first bout's last, as the board counted
	# Every pulse of the first bout (90), unless the busy computer held the simulated board's process up past a 3 ms
	# pulse: it then misses that pulse, as a real board wouldn't (86 of 90 once on GitHub's Linux runner, 18 November).
	# What follows is checked against the board's own count
	assert n // 2 < k <= n + 1

	pokes = [e for e in ev if e["kind"] == "input" and e["input"] == "poke_left" and e["active"] == 1]
	in_pause = [e for e in pokes if b1_end + 50000 < e["board_us"] < b2 - 50000]
	assert len(in_pause) == 3, pokes
	for e in in_pause:
		# Stamped with the first bout's last frame and the time since it (0.3 s and more), not a frame of its own
		assert e["frame"] == k - 1 and e["after_us"] > 250000, e
	# In a bout: stamped with a frame of that bout and the time since its pulse. The frame the board saw last: the
	# pulse just before the poke, unless the busy computer held the simulated board's process up past the pulses in
	# between, which it then missed (it polls the pin in real time, as a real board wouldn't miss them). Once on
	# GitHub's Linux runner (PR #576, 29 November) it missed 15 in a row, frames 47 to 61, and the poke after them was
	# stamped frame 46, 257 ms on. So: the time it gives is that of a pulse of the bout (as the polled pin went high,
	# within its 3 ms), its frame is that pulse's count less the pulses the board missed before it, and the pulses
	# since, unseen, are no more than the board missed in that bout by its own count
	counted = json.load(open(str(tmp_path / "box.json")))["board_frames"] # every rise the board counted, both bouts
	for start, first, missed in ((b1, 1, n - (k - 1)), (b2, k, n - (counted - (k - 1)))):
		for e in pokes:
			if not start + 20000 < e["board_us"] < start + (n - 1) * period:
				continue
			rise = e["board_us"] - e["after_us"]
			j = (rise - start + period // 2) // period # the bout's pulse it names, from 0
			due = (e["board_us"] - start) // period # the bout's last pulse due by the poke
			assert 0 <= j <= due and -1000 < rise - (start + j * period) < 4000, (e, j)
			assert first + j - missed <= e["frame"] <= first + j and due - j <= missed, (e, j, due, missed)
	# Each poke in the pause rewarded and marked at once, by the board's links, with no frame to wait for. Unless the
	# busy computer held campy-box up past the 0.4 s since the poke before (the reward state's 50 ms and the iti's 20 ms,
	# then ready arms the reward again; a poke went unrewarded once on GitHub's Linux runner, PR #586, 30 November): the
	# board then sees the poke before ready's arm reaches it, with campy-box still in reward or iti, or in ready with
	# its arm on the way (before_arm), and rightly doesn't reward it. The mark, always armed, comes either way
	pulses = [e for e in ev if e["kind"] == "pulse"]
	late = [e for e in in_pause if e["state"] != "ready" or "reward_left" in (e.get("before_arm") or [])]
	assert len(late) < len(in_pause), in_pause # (a poke in the pause rewarded, all the same)
	for e in in_pause:
		for name in ("mark",) if e in late else ("valve", "mark"):
			got = [p for p in pulses if p["output"] == name and 0 <= p["rise_us"] - e["board_us"] < 50000]
			assert got and got[0]["frame"] == k - 1, (name, e)
	for e in late:
		assert not [p for p in pulses if p["output"] == "valve" and 0 <= p["rise_us"] - e["board_us"] < 50000], e
	rewarded = [e for e in ev if e["kind"] == "link" and e["link"] == "reward_left" and e["done"]]
	assert sum(1 for r in rewarded if b1_end < r["board_us"] < b2) == len(in_pause) - len(late)

	# The strobe's train, locked to the frames: a pulse on each frame the board counted in both bouts, none in the pause
	rises = [int(w[0]) for w in (l.split() for l in log_path.read_text().splitlines())
		if len(w) == 3 and w[0].isdigit() and w[1] == "5" and w[2] == "1"]
	assert sum(1 for t in rises if b1 <= t <= b1_end + 10000) == k - 1
	assert sum(1 for t in rises if b2 <= t <= b2_end + 10000) > n // 2
	assert not [t for t in rises if b1_end + 10000 < t < b2], rises
	# The summary: the frames the board counted to the last (its t lines come once a second, so last_frame can be
	# behind), what to compare with each camera's frames after a recording
	summary = json.load(open(str(tmp_path / "box.json")))
	assert summary["board_frames"] == k - 1 + sum(1 for t in rises if b2 <= t <= b2_end + 10000), summary


# ---------------------------------------------------------------- with a recording (campy-session's box: section)

def test_with_a_recording_it_waits_for_the_first_frame_and_ends_with_the_stop_file(tmp_path):
	port = FakeBoard()
	paths = {k: str(tmp_path / ("box." + k)) for k in ("ready", "stop", "status")}
	args = argparse.Namespace(task=None, port="", out=str(tmp_path / "box"), check=False, duration_s=0,
		start_with_frames=True, stop_file=paths["stop"], recording_folder="", launcher_pid=0,
		ready_file=paths["ready"], status_file=paths["status"])
	runner = box.Runner(args, box.Box(Task()), connection=port)
	said = []
	runner.say = said.append
	result = {}
	thread = threading.Thread(target=lambda: result.setdefault("code", runner.Run()), daemon=True)
	thread.start()
	try:
		assert until(lambda: os.path.exists(paths["ready"]))
		time.sleep(0.3)
		assert runner.state is None # no camera frame yet
		assert until(lambda: read_status(paths["status"]).get("waiting"))
		port.Say("i 0 1 500 0 -1") # a poke before the task: logged, nothing moves
		port.Say("t 1 1000")
		assert until(lambda: runner.state == "ready")
		assert until(lambda: read_status(paths["status"]).get("trial") == 1)
		open(paths["stop"], "w").write("stop\n")
		thread.join(JOIN_S)
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
	assert result["code"] == 0, said
	ev = events(tmp_path)
	first = [e for e in ev if e["kind"] == "state"][0]
	assert first["why"] == "start" and first["first_frame"] == 1
	assert [e["state"] for e in ev if e["kind"] == "input"] == [None]
	summary = json.load(open(str(tmp_path / "box.json")))
	assert summary["ended"] == "stop file" and not summary["task_ended"]
	status = read_status(paths["status"])
	assert status["ended"] == "stop file" and not status["waiting"]
	assert any("starts at the first camera frame" in s for s in said)


def test_the_last_status_waits_for_a_reader_to_let_go(tmp_path, monkeypatch):
	# On Windows a reader that has the status file open stops it being replaced for that moment (PermissionError)
	path = str(tmp_path / "box.status")
	replace, refused = os.replace, []
	def Replace(part, to):
		if to == path and len(refused) < 3:
			refused.append(to)
			raise PermissionError(13, "Permission denied", to)
		replace(part, to)
	monkeypatch.setattr(box.os, "replace", Replace)
	with pytest.raises(PermissionError):
		box.WriteJson(path, {"trial": 1}) # the loop's, every second: tried once
	assert not os.path.exists(path) and not os.path.exists(path + ".part")
	box.WriteJson(path, {"trial": 2}, wait_s=1.0) # the last: tried again
	assert len(refused) == 3 and read_status(path) == {"trial": 2}


def test_it_stops_waiting_when_campy_session_is_gone(tmp_path):
	gone = subprocess.Popen([sys.executable, "-c", "pass"])
	gone.wait()
	args = argparse.Namespace(task=None, port="", out=str(tmp_path / "box"), check=False, duration_s=0,
		start_with_frames=True, stop_file="", recording_folder="", launcher_pid=gone.pid, ready_file="",
		status_file="")
	runner = box.Runner(args, box.Box(Task()), connection=FakeBoard())
	runner.say = lambda text: None
	assert runner.Run() == 0
	assert json.load(open(str(tmp_path / "box.json")))["ended"] == "campy-session ended before the recording started"


def test_the_task_file_is_kept_beside_the_logs(tmp_path):
	path = tmp_path / "task.yaml"
	path.write_text(TASK)
	args = argparse.Namespace(task=str(path), port="", out=str(tmp_path / "out" / "box"), check=False, duration_s=0.3)
	runner = box.Runner(args, box.Box(Task()), connection=FakeBoard())
	runner.say = lambda text: None
	assert runner.Run() == 0
	assert (tmp_path / "out" / "box.task.yaml").read_text() == TASK


# ---------------------------------------------------------------- poses: campy-live's results in the task

POSE_TASK = TASK + """
live: {stale_ms: 150}
regions:
  port: {box: [[0, 0, 0], [100, 100, 50]]}
poses:
  m2_at_port: {when: {inside: {region: port, animal: 2, node: nose}}, enter_ms: 30}
"""


def pose_task(**changes):
	config = Task(POSE_TASK, task__end={"trials": 5}, **changes)
	# ready: waits for mouse 2 at the port; there, a poke rewards only while it is still there, else -> iti
	config["task"]["states"]["ready"]["on"] = {"m2_at_port": "at_port"}
	config["task"]["states"]["at_port"] = {"on": {"poke_left": {"to": "reward", "if": "m2_at_port", "else": "iti"},
		"m2_at_port": {"to": "ready", "edge": "inactive"}}}
	return config


def test_poses_in_the_file_are_checked():
	b = box.Box(pose_task())
	assert b.states["at_port"].on[0].guard == ("m2_at_port", True) and b.states["at_port"].on[0].otherwise == "iti"
	said = []
	box.Check(b, say=said.append)
	text = "\n".join(said)
	assert "Poses (checked against campy-live's results when they come, campy-live): m2_at_port" in text
	assert "poke_left on if m2_at_port (else -> iti) -> reward; m2_at_port lets go -> ready" in text
	bad = pose_task()
	bad["task"]["states"]["at_port"]["on"]["poke_left"]["if"] = "m3_at_port"
	with pytest.raises(box.BoxError, match=r"if: 'm3_at_port' is no pose"):
		box.Box(bad)
	bad = pose_task()
	bad["poses"]["poke_left"] = {"when": {"test": {"every": 2}}}
	with pytest.raises(box.BoxError, match=r"two share a name"):
		box.Box(bad)
	# Fitted to campy-live's results only when they come: a node they don't have is said then
	from test_rules import desc
	bad = pose_task()
	bad["poses"]["m2_at_port"]["when"]["inside"]["node"] = "tail_tip"
	with pytest.raises(box.RulesError, match=r"tail_tip"):
		box.Box(bad).Poses(desc())
	# campy-rules' light condition reads the cameras' live feeds, which a task doesn't open: refused, not always unknown
	bad = pose_task()
	bad["poses"]["m2_at_port"]["when"] = {"light": {"camera": "cam1", "roi": [0, 0, 4, 4], "above": 100}}
	with pytest.raises(box.RulesError, match=r"poses: m2_at_port: light reads the cameras' live feeds, which only "
			r"campy-rules opens"):
		box.Box(bad).Poses(desc())


def test_a_poke_rewarded_only_while_mouse_2_is_at_the_port(tmp_path):
	from test_livefeed import name
	from test_rules import Feed, make_row
	prefix = name()
	feed = Feed(prefix)
	port = FakeBoard()
	args = argparse.Namespace(task=None, port="", out=str(tmp_path / "box"), check=False, duration_s=10,
		live_name=prefix)
	runner = box.Runner(args, box.Box(pose_task()), connection=port)
	said = []
	runner.say = said.append
	result = {}
	thread = threading.Thread(target=lambda: result.setdefault("code", runner.Run()), daemon=True)
	thread.start()
	frame = [0]

	def sets(where, seconds):
		# Sets at 60 Hz with mouse 2's nose at where
		end = time.monotonic() + seconds
		while time.monotonic() < end:
			frame[0] += 1
			feed.Write(make_row(frame[0], {2: {"nose": where}}, t_ns=clock.HostNs()))
			time.sleep(1 / 60)

	inside, outside = [50, 50, 10], [500, 50, 10]
	try:
		assert until(lambda: runner.state == "ready" and runner.counts["live_sets"] == 0 and
			any("campy-live's results: 1 poses" in s for s in said) or runner.state == "ready", 10)
		sets(outside, 0.3)
		assert runner.state == "ready" # mouse 2 elsewhere: no move
		sets(inside, 0.3)
		assert until(lambda: runner.state == "at_port"), (runner.state, said)
		port.Say("i 0 1 5000000 300 100") # a poke while mouse 2 is there: rewarded
		assert until(lambda: runner.state == "reward")
		# Back in ready once the pose let go (no set for stale_ms). Not ready alone: as the reward's iti ends, ready is
		# entered with the pose still held and moves on to at_port at once, and a test that catches that moment and
		# writes sets again before stale_ms keeps the pose held (hold 2 never comes; Windows CI, 18 November)
		assert until(lambda: runner.state == "ready" and not runner.holding["m2_at_port"], 5), (runner.state, said)
		sets(inside, 0.3)
		assert until(lambda: runner.state == "at_port")
		sets(outside, 0.1)
		assert until(lambda: runner.state == "ready") # mouse 2 left before poking: back to ready
		sets(inside, 0.3)
		assert until(lambda: runner.state == "at_port")
		time.sleep(0.4) # no set for longer than stale_ms: the pose lets go
		assert until(lambda: runner.state == "ready")
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
		feed.Close()
	assert result["code"] == 0, said
	ev = events(tmp_path)
	states = [(e["state"], e["why"]) for e in ev if e["kind"] == "state"]
	assert ("at_port", "pose") in states and ("reward", "input") in states
	reward = [e for e in ev if e["kind"] == "state" and e["state"] == "reward"][0]
	assert reward["guard"] == "m2_at_port" and reward["guard_holds"] is True
	poses = [(e["holds"], e["why"]) for e in ev if e["kind"] == "pose"]
	# Held three times: let go when the sets stopped (stale: after the reward, and at the end) and when mouse 2 left.
	# (A test computer busy enough to hold the sets up past stale_ms adds a let-go and a hold: allowed)
	assert poses[0] == (True, None) and (False, None) in poses and poses[-1] == (False, "stale"), poses
	assert all(a[0] != b[0] for a, b in zip(poses, poses[1:])), poses # holds and lets go in turn
	assert json.load(open(str(tmp_path / "box.json")))["counts"]["poses"]["m2_at_port"] == len(poses) // 2 >= 3


def runner_alone(config):
	# A Runner with no board: its moves only
	args = argparse.Namespace(task=None, port="", out="", check=False, duration_s=0)
	runner = box.Runner(args, box.Box(config))
	runner.Send = lambda command, record=None: None
	runner.Event = lambda record: None
	return runner


def test_a_poke_from_the_wrong_mouse_goes_to_else():
	config = pose_task()
	del config["task"]["states"]["at_port"]["on"]["m2_at_port"]
	runner = runner_alone(config)
	runner.Enter("at_port", dict(why="test"))
	# m2_at_port doesn't hold: the poke goes to else
	runner.Edge(runner.box.inputs["poke_left"], True, dict(board_us=1, host_ns=1, frame=1, after_us=0))
	assert runner.state == "iti"


def test_a_pose_that_already_holds_moves_the_state_at_once():
	runner = runner_alone(pose_task())
	runner.holding["m2_at_port"] = True
	runner.Enter("ready", dict(why="test"))
	assert runner.state == "at_port" # mouse 2 at the port already
	runner.holding["m2_at_port"] = False
	runner.Enter("at_port", dict(why="test"))
	assert runner.state == "ready" # entered without mouse 2 there: its lets-go move at once


# ---------------------------------------------------------------- one board for the cameras and the box

def camera_runner(tmp_path, config=None, port=None, frames=600, when_ready=True, folder=None, sync=True,
		all_cameras=False, **args):
	b = box.Box(config or Task())
	b.UseCameras(box.Cameras(60, frames, [12, 13], sync_pin=9 if sync else None, sync_seed=4242,
		when_ready=when_ready, all_cameras=all_cameras))
	ns = argparse.Namespace(task=None, port="", out=str(tmp_path / "box"), check=False, duration_s=0,
		start_with_frames=True, stop_file=str(tmp_path / "box.stop"), recording_folder=str(folder or ""),
		launcher_pid=0, ready_file="", status_file="")
	for k, v in args.items():
		setattr(ns, k, v)
	runner = box.Runner(ns, b, connection=port)
	said = []
	runner.say = said.append
	result = {}
	thread = threading.Thread(target=lambda: result.setdefault("code", runner.Run()), daemon=True)
	thread.start()
	return runner, thread, result, said


NOT_READY = "not ready after 30 s (readyTimeoutSec)"


def session_json(folder, ready, stopping=False):
	"""
	The recording's session.json as campy-acquire leaves it: with ready None, still waiting for the cameras (no
	recording yet); else once it stopped waiting, each camera ready or not, and why not, and whether it was stopping
	by then (manifest.Session.Recording).
	"""
	if ready is None:
		(folder / "session.json").write_text(json.dumps({"start": {}}))
		return
	cams = [dict({"name": "Camera{}".format(n), "ready": r}, **({} if r else {"notReady": NOT_READY}))
		for n, r in enumerate(ready)]
	(folder / "session.json").write_text(json.dumps({"start": {}, "recording": {"stopping": stopping, "cameras": cams}}))


@pytest.fixture
def alerts(monkeypatch):
	# What campy-box sends to the alerts' channels (session.Alert, from a thread of its own)
	from campy import session
	sent = []
	monkeypatch.setattr(session, "Alert", lambda key, text, severity="critical": sent.append((key, severity, text)))
	return sent


def test_the_board_s_cameras_are_set_up_with_the_box():
	b = box.Box(Task())
	b.UseCameras(box.Cameras(59.94, 0, ["12", "D13"], sync_pin=9, sync_seed=7, sync_gap_ms=["200", "1000"]))
	setup = b.Setup()
	assert "trig -1" in setup and not any(c.startswith("trig 10") for c in setup) # the frames come from the pulses
	assert setup[-5:-2] == ["cam 16949 12 13", "camsync 9 7 10000 200 1000", "camwatch 0"] # trigger.ino's 59 fps
	with pytest.raises(box.BoxError, match=r"10 fps is a period of 100000 us"):
		box.Cameras(10, 0, [11])
	with pytest.raises(box.BoxError, match=r"camera pin and input poke_left are both on A0|input poke_left and camera"):
		box.Box(Task()).UseCameras(box.Cameras(60, 0, ["A0"]))
	with pytest.raises(box.BoxError, match=r"ending at least 3 ms before"):
		box.Cameras(60, 0, [11], sync_pin=9, sync_pulse_ms=199, sync_gap_ms=[200, 1000])
	# With the board's cameras, D10 is free: the trigger pin in is no more
	assert box.Box(Task()).trigger_pin == 10
	b.UseCameras(box.Cameras(60, 0, [10]))


def test_the_cameras_start_once_every_camera_is_ready(tmp_path, alerts):
	folder = tmp_path / "rec"
	folder.mkdir()
	session_json(folder, None)
	port = FakeBoard()
	runner, thread, result, said = camera_runner(tmp_path, port=port, folder=folder)
	try:
		assert until(lambda: "camwatch 0" in port.Sent())
		time.sleep(0.5)
		assert "camgo 600" not in port.Sent() and runner.state is None # campy still waits for them: no pulses, no task
		session_json(folder, [True, True])
		assert until(lambda: "camgo 600" in port.Sent())
		assert until(lambda: os.path.exists(str(tmp_path / "box.cameras.json")))
		assert runner.state is None # the task waits for the first frame
		port.Say("t 1 {}".format(port.t0 + 16666 // 2))
		assert until(lambda: runner.state == "iti")
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
	ended(thread, said)
	cams = json.load(open(str(tmp_path / "box.cameras.json")))
	assert (cams["period_us"], cams["frames"], cams["pins"], cams["t0_board_us"]) == (16666, 600, [12, 13], port.t0)
	assert cams["ready_before_pulses"] == ["Camera0", "Camera1"] # campy-align starts these at trigger 1
	assert cams["not_ready"] == {} and alerts == []
	sync = json.load(open(str(folder / "sync.json")))
	assert (sync["seed"], sync["pin"], sync["frame_period_us"], sync["hold_guard_us"], sync["hold_after_us"],
		sync["board"]) == (4242, 9, 16666, 0, 0, "campy_outputs")
	ev = events(tmp_path)
	states = [e for e in ev if e["kind"] == "state"]
	assert states, [e["kind"] for e in ev]
	assert states[0]["first_frame"] == 1
	# Stopped from here (Ctrl-C): the pulses stopped at a period's end first
	assert "camstop" in port.Sent()


def test_a_camera_not_ready_the_pulses_start_with_the_others(tmp_path, alerts):
	# campy-acquire gave up on Camera1 (readyTimeoutSec): the pulses start with Camera0 at once, as campy-acquire starts
	# its own trigger with the cameras that are ready, and an alert names Camera1
	folder = tmp_path / "rec"
	folder.mkdir()
	session_json(folder, [True, False])
	port = FakeBoard()
	runner, thread, result, said = camera_runner(tmp_path, port=port, folder=folder)
	try:
		assert until(lambda: "camgo 600" in port.Sent())
		assert until(lambda: os.path.exists(str(tmp_path / "box.cameras.json")))
		port.Say("t 1 {}".format(port.t0 + 16666 // 2))
		assert until(lambda: runner.state == "iti") # the task with the first pulse, as with every camera
		assert until(lambda: alerts)
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
	cams = json.load(open(str(tmp_path / "box.cameras.json")))
	assert (cams["ready_before_pulses"], cams["not_ready"]) == (["Camera0"], {"Camera1": NOT_READY})
	(key, severity, text), = alerts
	assert (key, severity) == ("session/campy-box-cameras", "critical")
	assert text.startswith("campy-box started the camera pulses with 1 of 2 cameras, without Camera1 (not ready after "
		"30 s (readyTimeoutSec)). The recording goes on without it;") and text in said
	start = [e for e in events(tmp_path) if e["kind"] == "cameras_start"][0]
	assert start["not_ready"] == {"Camera1": NOT_READY}


def test_with_all_cameras_one_not_ready_holds_the_pulses(tmp_path, alerts):
	# --all-cameras, for a campy-acquire started by hand without requireAllCameras (campy-session gives both, and the
	# recording ends): every camera or no pulses, and an alert says why, once
	folder = tmp_path / "rec"
	folder.mkdir()
	session_json(folder, [True, False])
	port = FakeBoard()
	runner, thread, result, said = camera_runner(tmp_path, port=port, folder=folder, all_cameras=True)
	try:
		assert until(lambda: alerts)
		time.sleep(0.6) # campy-box looks at session.json every 0.2 s: still said once
		assert "camgo 600" not in port.Sent() and runner.state is None
		(key, severity, text), = alerts
		assert (key, severity) == ("session/campy-box-cameras", "critical")
		assert text == ("campy-box: no camera pulses for this recording, so no frames: --all-cameras "
			"starts them only with every camera, and campy stopped waiting without Camera1 (not ready after 30 s "
			"(readyTimeoutSec)). Stop, and start again.")
		assert said.count(text) == 1
		session_json(folder, [True, True]) # every camera ready: they start
		assert until(lambda: "camgo 600" in port.Sent())
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
	held = [e for e in events(tmp_path) if e["kind"] == "cameras_held"]
	assert [(e["ready"], e["not_ready"]) for e in held] == [(["Camera0"], {"Camera1": NOT_READY})]


@pytest.mark.parametrize("ready, stopping", [([False, False], False), ([True, False], True)])
def test_no_pulses_with_no_camera_ready_or_campy_stopping(tmp_path, alerts, ready, stopping):
	# campy-acquire stopped waiting with none ready, or because it was stopped (Ctrl-C) or its cameras ended: it starts
	# no trigger then, and campy-box no pulses, nor an alert (the camera stopped by the Ctrl-C is no fault)
	folder = tmp_path / "rec"
	folder.mkdir()
	session_json(folder, ready, stopping=stopping)
	port = FakeBoard()
	runner, thread, result, said = camera_runner(tmp_path, port=port, folder=folder)
	try:
		assert until(lambda: "camwatch 0" in port.Sent())
		time.sleep(0.5)
		assert "camgo 600" not in port.Sent() and alerts == []
	finally:
		runner.stop.set()
		thread.join(JOIN_S)


class HeldArmBoard(FakeBoard):
	"""
	A board whose reward arm (arm 1 1) is held up on its way: campy-box is in ready, and the arm reaches the board only
	once the test has poked, or has looked whether the arm has gone (Sent). A test that pokes as soon as the state is
	ready is too early here every time: most likely what failed one now and then on GitHub's Windows runner (December).
	"""

	def __init__(self):
		FakeBoard.__init__(self)
		self.held, self.go = False, threading.Event()

	def write(self, data):
		if data.decode().strip() == "arm 1 1":
			self.held = True
			assert self.go.wait(JOIN_S), "the test neither poked nor looked for the arm"
		FakeBoard.write(self, data)

	def Say(self, line):
		FakeBoard.Say(self, line)
		if line.startswith("i "):
			self.go.set()

	def Sent(self):
		sent = FakeBoard.Sent(self)
		if self.held:
			self.go.set()
		return sent


@pytest.mark.parametrize("board", [FakeBoard, HeldArmBoard])
def test_the_task_ending_leaves_the_cameras_running_to_the_recording_s_end(tmp_path, board):
	port = board()
	config = Task(task__end={"trials": 1})
	runner, thread, result, said = camera_runner(tmp_path, config=config, port=port, when_ready=False)
	try:
		assert until(lambda: "camgo 600" in port.Sent())
		port.Say("t 1 {}".format(port.t0 + 8333))
		assert until(lambda: runner.state == "ready")
		# And the reward's arm at the board: campy-box is in ready a moment before it sends it, and a poke the board
		# hears first is rightly not rewarded and moves nothing (before_arm)
		assert until(lambda: "arm 1 1" in port.Sent()), said
		port.Say("i 0 1 {} 1 100".format(port.t0 + 9000))
		assert until(lambda: runner.task_done), (runner.state, runner.counts["before_arm"], said) # its trials: the end
		time.sleep(0.5)
		assert thread.is_alive() and "camstop" not in port.Sent() # campy-box goes on for the cameras
		port.Say("camend 600 {}".format(port.t0 + 600 * 16666))
		thread.join(JOIN_S)
		assert not thread.is_alive()
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
	# Started at once, without looking at the cameras: cameras.json names none as waiting, and campy-align places
	# them from their arrival times
	assert json.load(open(str(tmp_path / "box.cameras.json")))["ready_before_pulses"] is None
	summary = json.load(open(str(tmp_path / "box.json")))
	assert summary["ended"] == "1 trials" and summary["task_ended"]
	assert summary["cameras"]["ended"]["frames"] == 600 and not summary["cameras"]["stop_asked"]
	assert any("the camera pulses go on" in s for s in said)


def test_the_recording_s_end_stops_the_cameras_at_a_period_end(tmp_path):
	port = FakeBoard()
	runner, thread, result, said = camera_runner(tmp_path, port=port, when_ready=False, frames=0)
	try:
		assert until(lambda: "camgo 0" in port.Sent())
		port.Say("t 1 {}".format(port.t0 + 8333))
		assert until(lambda: runner.state is not None)
		(tmp_path / "box.stop").write_text("stop\n")
		assert until(lambda: "camstop" in port.Sent())
		port.Say("camend 42 {}".format(port.t0 + 42 * 16666))
		thread.join(JOIN_S)
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
	summary = json.load(open(str(tmp_path / "box.json")))
	assert summary["ended"] == "stop file" and summary["cameras"]["ended"]["frames"] == 42


@VIA
@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal for the simulated board")
def test_one_board_makes_the_cameras_pulses_and_runs_the_box(tmp_path, via, outputs_sim):
	"""
	The whole path in real time: campy-box sets the sketch up with the camera pulses (60 fps, 120 frames, two pins,
	the sync output) and a poke every 0.4 s; the task starts with the first pulse the board made, every poke stamped
	with a frame of those pulses, and the pulses are where trigger.ino puts them from the time 0 campy-box kept.
	"""
	pokes = "30:500000:400000:30000:1000"
	env = dict(os.environ, SIM_INPUT=pokes) # no trigger in: the board makes it
	log_path = tmp_path / "sim.log"
	with SimBoard(outputs_sim, log_path, "ready campy_outputs", env=env, iobox=through(via, tmp_path)) as board:
		b = box.Box(Task(task__states__iti__after_s=0.1))
		b.UseCameras(box.Cameras(60, 120, [12, 13], sync_pin=9, sync_seed=42, sync_gap_ms=[100, 300]))
		args = argparse.Namespace(task=None, port=board.port, out=str(tmp_path / "box"), check=False,
			duration_s=3.5, start_with_frames=True, stop_file="", recording_folder="", launcher_pid=0, ready_file="",
			status_file="")
		runner = box.Runner(args, b)
		said = []
		runner.say = said.append
		code = runner.Run()
	assert code == 0, said
	cams = json.load(open(str(tmp_path / "box.cameras.json")))
	t0, period = cams["t0_board_us"], cams["period_us"]
	assert period == 16666
	edges = {}
	for line in log_path.read_text().splitlines():
		words = line.split()
		if len(words) == 3 and words[0].isdigit():
			edges.setdefault(int(words[1]), []).append((int(words[0]), int(words[2])))
	for pin in (12, 13):
		rises = [t for t, level in edges[pin] if level == 1]
		assert rises == [t0 + k * period + period // 2 for k in range(120)], pin # to the microsecond: the timer's
	ev = events(tmp_path)
	# The task starts with the first pulse: the loop wakes with it (frame 2 on a very busy test computer)
	assert [e for e in ev if e["kind"] == "state"][0]["first_frame"] in (1, 2)
	pokes = [e for e in ev if e["kind"] == "input" and e["active"] == 1 and e["frame"]]
	assert pokes
	late = []
	for e in pokes:
		k = e["frame"]
		# Always after its frame rose; before the next one rose too, unless the simulated board's process was held up
		# (real time: once ~270 ms on GitHub's runner, 14 November), when the first edge it then sees gets the frame
		# it saw last
		assert t0 + (k - 1) * period + period // 2 <= e["board_us"], e
		if e["board_us"] >= t0 + k * period + period // 2:
			late.append(e)
	assert len(late) <= max(1, len(pokes) // 5), late
	assert [e["frames"] for e in ev if e["kind"] == "cameras_end"] == [120]
	# The sync output from the same time 0, where campy-syncmatch puts it. In real time the simulated board makes its
	# own changes as soon as its process runs: tens of us late, and on a busy test computer now and then much later
	# (GitHub's Linux runner, 14 November: past 5 ms). tests/test_outputs_sketch.py checks them to the microsecond
	from campy import syncmatch
	sync = json.load(open(str(tmp_path / "box.sync.json")))
	planned, _ = syncmatch.SyncEdges(sync, 120 * period - 20000)
	got = [t - t0 for t, level in edges.get(9, []) if level == 1]
	late = [g - p for g, p in zip(got, planned)]
	# Every change made, none early, each within 100 ms and most within 5 ms. Except while a test computer held the
	# simulated board's process up (200 ms or more failed this on a Mac held up on purpose, 18 November): the changes
	# it should have made then come late, one after the other, as it catches up. So the changes from the first one
	# 100 ms late to the last are left out of the 5 ms check, but at least half must be in it. A wrong time 0 or period
	# puts every change off, still caught. (Held up 1 s just before the pulses end, it can miss its last changes: fails)
	held = [i for i, d in enumerate(late) if d >= 100000]
	held = set(range(held[0], held[-1] + 1)) if held else set()
	rest = sorted(d for i, d in enumerate(late) if i not in held)
	assert len(got) == len(planned) and all(d >= 0 for d in late) and len(rest) >= len(late) // 2 and \
		rest[len(rest) // 2] < 5000, (got, list(planned))


@VIA
@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal for the simulated board")
def test_the_trigger_only_task_makes_the_camera_pulses_and_nothing_else(tmp_path, via, outputs_sim):
	# configs/tasks/trigger-only.yaml, for a rig with no operant task: every camera pulse where it belongs, no other pin
	path = os.path.join(ROOT, "configs", "tasks", "trigger-only.yaml")
	log_path = tmp_path / "sim.log"
	with SimBoard(outputs_sim, log_path, "ready campy_outputs", iobox=through(via, tmp_path)) as board:
		b = box.Box(box.Load(path))
		b.UseCameras(box.Cameras(60, 60, [10]))
		args = argparse.Namespace(task=path, port=board.port, out=str(tmp_path / "box"), check=False,
			duration_s=2.0, start_with_frames=True, stop_file="", recording_folder="", launcher_pid=0, ready_file="",
			status_file="")
		runner = box.Runner(args, b)
		said = []
		runner.say = said.append
		code = runner.Run()
	assert code == 0, said
	cams = json.load(open(str(tmp_path / "box.cameras.json")))
	rows = [[int(x) for x in w] for w in (line.split() for line in log_path.read_text().splitlines())
		if len(w) == 3 and w[0].isdigit()]
	t0, period = cams["t0_board_us"], cams["period_us"]
	assert [t for t, pin, level in rows if pin == 10 and level] == [t0 + k * period + period // 2 for k in range(60)]
	assert not [r for r in rows if r[1] != 10 and r[2]]
	assert [e["state"] for e in events(tmp_path) if e["kind"] == "state"] == ["idle"]


@VIA
@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal for the simulated board")
def test_a_camera_ready_after_the_timeout_joins_the_pulses_and_is_placed_where_it_joined(tmp_path, via, outputs_sim,
		alerts):
	"""
	triggerController: box, with a camera that campy-acquire gave up on (readyTimeoutSec) and that came up later: the
	board starts the pulses with the ready camera, pulses every camera pin from time 0 whichever camera listens, the
	late camera's frames begin at a later pulse, and campy-align, reading the files campy-box left, starts the ready
	camera at trigger 1 and places the late one from its arrival times, at the pulse it joined.
	"""
	import numpy as np
	from campy import align, configurator, newfiles
	from campy.trigger import trigger
	frames, joined = 240, 61 # 4 s at 60 fps; Camera1's first frame is pulse 61, 1 s in
	folder = tmp_path / "rec"
	folder.mkdir()
	# What campy-acquire leaves once it stops waiting (session.json's recording, and trigger.json: no trigger of its
	# own with triggerController: box)
	session_json(folder, [True, False])
	params = configurator.DefaultParams()
	params.update(videoFolder=str(folder), triggerController="box")
	trigger.SaveStart(params, ["Camera0"], {"Camera1": NOT_READY}, None)
	(folder / "box").mkdir()
	out = str(folder / newfiles.BOX_LOGS)

	log_path = tmp_path / "sim.log"
	with SimBoard(outputs_sim, log_path, "ready campy_outputs", iobox=through(via, tmp_path)) as board:
		b = box.Box(Task(task__states__iti__after_s=0.1))
		b.UseCameras(box.Cameras(60, frames, [12, 13], when_ready=True))
		# Long enough for every pulse to come before --duration-s stops them, on a busy test computer too
		args = argparse.Namespace(task=None, port=board.port, out=out, check=False, duration_s=6.5,
			start_with_frames=True, stop_file="", recording_folder=str(folder), launcher_pid=0, ready_file="",
			status_file="")
		runner = box.Runner(args, b)
		said = []
		runner.say = said.append
		code = runner.Run()
	assert code == 0, said

	# The pulses started without Camera1, once, with one alert naming it
	cams = json.load(open(out + ".cameras.json"))
	assert (cams["ready_before_pulses"], cams["not_ready"]) == (["Camera0"], {"Camera1": NOT_READY})
	ev = [json.loads(l) for l in open(out + ".events.jsonl")]
	assert len([e for e in ev if e["kind"] == "cameras_start"]) == 1
	assert [e["frames"] for e in ev if e["kind"] == "cameras_end"] == [frames]
	# Where the pulses ended, as campy-labsync reads it from this log: a recorder's pulses are due until then, and no longer
	from campy import labsync
	until, by, its_end = labsync.TriggerRan(str(folder), dict(t0_board_us=cams["t0_board_us"], frame_period_us=cams["period_us"]),
		None)
	assert (until, its_end) == (frames * cams["period_us"], True) and by.startswith("campy-box's log")
	assert [key for key, _, _ in alerts] == ["session/campy-box-cameras"]
	# The task with the first pulse, as with every camera (frame 2 on a very busy test computer)
	assert [e for e in ev if e["kind"] == "state"][0]["first_frame"] in (1, 2)
	# Both pins, every pulse, where trigger.ino puts them: the board doesn't know which camera listens
	t0, period = cams["t0_board_us"], cams["period_us"]
	rises = {12: [], 13: []}
	for line in log_path.read_text().splitlines():
		words = line.split()
		if len(words) == 3 and words[0].isdigit() and int(words[1]) in rises and words[2] == "1":
			rises[int(words[1])].append(int(words[0]))
	for pin in (12, 13):
		assert rises[pin] == [t0 + k * period + period // 2 for k in range(frames)], pin

	# The cameras' files, from those pulses: Camera0 (pin 12) a frame for each from pulse 1, Camera1 (pin 13) from
	# the pulse it joined at. Each camera's clock runs a little off; frames reach the computer 6 ms after their pulse
	# and a little more now and then, on the clock campy-box mapped the board's time 0 to (t0_host_ns)
	rng = np.random.default_rng(3)
	truth = {}
	for name, pin, first, ppm in (("Camera0", 12, 1, 20.0), ("Camera1", 13, joined, -35.0)):
		cam = folder / name
		cam.mkdir()
		pulses = list(range(first, frames + 1))
		board_us = np.array([rises[pin][k - 1] for k in pulses], dtype=np.int64)
		t = (board_us - board_us[0]) / 1e6 * (1 + ppm * 1e-6)
		np.save(str(cam / "frametimes.npy"), np.array([np.arange(1, len(pulses) + 1), t]))
		arrive = cams["t0_host_ns"] + (board_us - t0) * 1000 + 6_000_000 + rng.exponential(1.5e6, len(pulses))
		np.save(str(cam / "hosttimes.npy"), arrive.astype(np.int64))
		with open(str(cam / "metadata.csv"), "w") as f:
			for key, value in (("cameraName", name), ("cameraMake", "flir"), ("frameRate", 60),
					("cameraTrigger", "Line0")):
				f.write('"{}","{}"\n'.format(key, value))
		truth[name] = {n: k for n, k in enumerate(pulses, start=1)}

	text = []
	summary = align.Run(str(folder), log=text.append)
	assert summary["ready_before_trigger_from"] == "box/campy-box.cameras.json"
	c0, c1 = summary["cameras"]["Camera0"], summary["cameras"]["Camera1"]
	assert (c0["start_trigger"], c0["start_from"]) == (1, "ready before the trigger")
	assert (c1["start_trigger"], c1["start_from"]) == (joined, "arrival times")
	import csv
	for name in ("Camera0", "Camera1"):
		with open(str(folder / name / "aligned.csv")) as f:
			assert {int(r["frame"]): int(r["trigger"]) for r in csv.DictReader(f)} == truth[name], name


# ---------------------------------------------------------------- the USB link stalling (relink)

class StallingBoard(FakeBoard):
	"""A FakeBoard whose link stalls when told: every write then times out, as the Nano ESP32's USB did."""

	def __init__(self, time_us=None):
		super().__init__()
		self.stalled = False
		self.time_us = time_us # what it answers to time, if given (a board that restarted: an earlier clock)

	def write(self, data):
		if self.stalled:
			import serial
			raise serial.SerialTimeoutException("Write timeout")
		if self.time_us is not None and data.decode().strip() == "time":
			with self.lock:
				self.written.append("time")
				self.incoming.append("ok time {} 0 -1\r\n".format(self.time_us).encode())
			return
		super().write(data)


def test_a_stalled_link_is_opened_again_and_the_task_goes_on(tmp_path):
	first, second = StallingBoard(), StallingBoard()
	args = argparse.Namespace(task=None, port="", out=str(tmp_path / "box"), check=False, duration_s=0)
	runner = box.Runner(args, box.Box(Task()), connection=first, opener=lambda: second)
	said = []
	runner.say = said.append
	result = {}
	thread = threading.Thread(target=lambda: result.setdefault("code", runner.Run()), daemon=True)
	thread.start()
	try:
		assert until(lambda: runner.state == "ready")
		first.stalled = True # the next write (a heartbeat within 50 ms) times out
		assert until(lambda: runner.counts.get("relinks") == 1), said
		# Back on the new connection: the always-armed link armed again, the task from after_watchdog (its start)
		assert until(lambda: "arm 0 -1" in second.Sent() and "move 0 1000" in second.Sent())
		assert until(lambda: runner.state == "ready") # and on from there
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
	assert result["code"] == 0, said
	ev = events(tmp_path)
	assert [e["what"] for e in ev if e["kind"] == "relink"] == ["down", "back"]
	assert any(e["kind"] == "state" and e["why"] == "relink" for e in ev)
	assert second.Sent()[-2:] == ["linkwatch 0", "alloff"] # its clean end: no re-attach once nobody talks to it
	assert any("link is back" in s for s in said)


def test_a_board_that_restarted_is_lost_not_relinked(tmp_path):
	first, second = StallingBoard(), StallingBoard(time_us=5) # its clock went back: it restarted
	args = argparse.Namespace(task=None, port="", out=str(tmp_path / "box"), check=False, duration_s=0)
	runner = box.Runner(args, box.Box(Task()), connection=first, opener=lambda: second)
	runner.say = lambda text: None
	result = {}
	thread = threading.Thread(target=lambda: result.setdefault("code", runner.Run()), daemon=True)
	thread.start()
	try:
		assert until(lambda: runner.state == "ready")
		first.stalled = True
		thread.join(15)
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
	assert json.load(open(str(tmp_path / "box.json")))["ended"] == "board lost"


def test_a_link_still_down_gets_a_usb_port_reset_and_comes_back(tmp_path, monkeypatch):
	# The board's own re-attach left its USB stuck (once in 4 stalls on a real Nano ESP32): no port to open until the
	# computer resets the board's USB port, then the board answers as before, its clock gone on
	monkeypatch.setattr(outputs, "RESET_AFTER_S", 0.5)
	first, second = StallingBoard(), StallingBoard()
	resets = []

	def opener():
		if not resets:
			raise OSError("[Errno 2] could not open port /dev/ttyACM0")
		return second

	def resetter():
		resets.append(time.monotonic())
		return "/dev/bus/usb/003/007"

	args = argparse.Namespace(task=None, port="", out=str(tmp_path / "box"), check=False, duration_s=0)
	runner = box.Runner(args, box.Box(Task()), connection=first, opener=opener, resetter=resetter)
	said = []
	runner.say = said.append
	result = {}
	thread = threading.Thread(target=lambda: result.setdefault("code", runner.Run()), daemon=True)
	thread.start()
	try:
		assert until(lambda: runner.state == "ready")
		first.stalled = True
		assert until(lambda: runner.counts.get("relinks") == 1, 10), said
		assert until(lambda: "arm 0 -1" in second.Sent() and runner.state == "ready")
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
	assert result["code"] == 0, said
	assert len(resets) == 1 and runner.counts["usb_resets"] == 1
	ev = events(tmp_path)
	relinks = [e for e in ev if e["kind"] == "relink"]
	assert [e["what"] for e in relinks] == ["down", "reset", "back"]
	assert relinks[1]["detail"] == "done (/dev/bus/usb/003/007)"
	# Not before RESET_AFTER_S: the board's own re-attach gets its chance first
	assert relinks[1]["heard_ns"] - relinks[0]["heard_ns"] >= 0.5e9
	assert any("USB port reset from the computer, done" in s for s in said)
	assert "relink: USB port reset done (/dev/bus/usb/003/007)" in open(str(tmp_path / "box.board.txt")).read()


def test_a_usb_port_reset_that_fails_is_said_and_the_board_is_lost(tmp_path, monkeypatch):
	monkeypatch.setattr(outputs, "RESET_AFTER_S", 0.3)
	monkeypatch.setattr(box, "RELINK_S", 1.5)
	first = StallingBoard()

	def opener():
		raise OSError("[Errno 2] could not open port /dev/ttyACM0")

	def resetter():
		raise outputs.BoardError("no permission to reset /dev/bus/usb/003/007: a udev rule gives it")

	args = argparse.Namespace(task=None, port="", out=str(tmp_path / "box"), check=False, duration_s=0)
	runner = box.Runner(args, box.Box(Task()), connection=first, opener=opener, resetter=resetter)
	said = []
	runner.say = said.append
	result = {}
	thread = threading.Thread(target=lambda: result.setdefault("code", runner.Run()), daemon=True)
	thread.start()
	try:
		assert until(lambda: runner.state == "ready")
		first.stalled = True
		thread.join(15)
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
	assert json.load(open(str(tmp_path / "box.json")))["ended"] == "board lost"
	relinks = [e for e in events(tmp_path) if e["kind"] == "relink"]
	assert [e["what"] for e in relinks] == ["down", "reset"]
	assert relinks[1]["detail"].startswith("failed: no permission to reset")
	assert any("a udev rule gives it" in s for s in said)


@pytest.mark.skipif(sys.platform == "win32", reason="Linux's sysfs, with symlinks")
def test_the_boards_usb_device_is_found_from_its_port_and_reset(tmp_path):
	# A sysfs of our own: the board's port (a by-id link to ttyACM0) -> its tty's interface -> its USB device, whose
	# bus and device numbers name its node in /dev/bus/usb
	sys_root, dev = tmp_path / "sys", tmp_path / "dev"
	device = sys_root / "devices" / "pci0000:00" / "usb3" / "3-3"
	(device / "3-3:1.1").mkdir(parents=True)
	for name, value in (("busnum", "3"), ("devnum", "7"), ("idVendor", "2341")):
		(device / name).write_text(value + "\n")
	(sys_root / "class" / "tty" / "ttyACM0").mkdir(parents=True)
	os.symlink(str(device / "3-3:1.1"), str(sys_root / "class" / "tty" / "ttyACM0" / "device"))
	(dev / "serial" / "by-id").mkdir(parents=True)
	(dev / "ttyACM0").write_text("")
	port = dev / "serial" / "by-id" / "usb-Arduino_Nano_ESP32_744DBDA0BA6C-if01"
	os.symlink(str(dev / "ttyACM0"), str(port))
	usb = outputs.UsbDevice(str(port), sys_root=str(sys_root))
	assert usb == dict(dir=os.path.realpath(str(device)), vendor="2341")
	assert outputs.UsbDevice(str(dev / "ttyS0"), sys_root=str(sys_root)) is None # not a USB port
	(dev / "bus" / "usb" / "003").mkdir(parents=True)
	(dev / "bus" / "usb" / "003" / "007").write_text("")
	calls = []
	node = outputs.ResetUsbPort(usb, dev_root=str(dev / "bus" / "usb"), ioctl=lambda fd, op, arg: calls.append(op))
	assert node == str(dev / "bus" / "usb" / "003" / "007") and calls == [outputs.USBDEVFS_RESET] == [21780]
	# Attached again: a new device number, the same place
	(device / "devnum").write_text("9\n")
	(dev / "bus" / "usb" / "003" / "009").write_text("")
	assert outputs.ResetUsbPort(usb, dev_root=str(dev / "bus" / "usb"), ioctl=lambda *a: None).endswith("003/009")
	# No write access to the node (no udev rule): said, with where the rule is
	if os.geteuid() != 0:
		os.chmod(str(dev / "bus" / "usb" / "003" / "009"), 0o444)
		with pytest.raises(outputs.BoardError, match=r"no permission to reset .*003/009: a udev rule gives it"):
			outputs.ResetUsbPort(usb, dev_root=str(dev / "bus" / "usb"), ioctl=lambda *a: None)
	# Something else on that port now, or nothing: no reset
	(device / "idVendor").write_text("303a\n")
	with pytest.raises(outputs.BoardError, match="another device"):
		outputs.ResetUsbPort(usb, dev_root=str(dev / "bus" / "usb"), ioctl=lambda *a: None)
	for name in ("busnum", "devnum", "idVendor"):
		(device / name).unlink()
	with pytest.raises(outputs.BoardError, match="nothing on the board's USB port"):
		outputs.ResetUsbPort(usb, dev_root=str(dev / "bus" / "usb"), ioctl=lambda *a: None)


def test_the_last_rewards_pulse_heard_after_the_task_ended_is_logged_and_moves_nothing(tmp_path):
	"""
	The task ends at its last trial right after the reward (here: its pulse's end comes after the end of the task):
	campy-box still hears the board's lines for the pulses still on before it closes the board, and logs them. On ARM
	CI (30 November) the last reward's pulse was missing from the events: the loop stopped at the task's end, with the
	board's "p" line still to come. A poke heard then is logged, but the task, ended, doesn't move on it.
	"""
	port = FakeBoard()
	runner, thread, result, said = start(Task(), tmp_path, port)
	try:
		for trial in (1, 2):
			assert until(lambda: runner.state == "ready" and runner.trial == trial), (runner.state, said)
			assert until(lambda: "arm 1 1" in port.Sent()[-3:])
			t = 1_000_000 * trial
			port.Say("i 0 1 {} {} 300".format(t, 10 * trial))
			port.Say("x 0 0 {} {} 1".format(t, 10 * trial)) # mark_pokes: a 5 ms pulse on channel 2
			port.Say("x 1 0 {} {} 1".format(t, 10 * trial)) # reward_left: a 40 ms pulse on channel 0
			if trial == 1:
				port.Say("p 2 {} {} {}".format(10 * trial, t + 5, t + 5005))
				port.Say("p 0 {} {} {}".format(10 * trial, t + 5, t + 40005))
			assert until(lambda: runner.state != "ready"), said
		# The task's end (2 trials), the board's pulses still on: their ends come now
		assert until(lambda: runner.end_why == "2 trials", 10), (runner.end_why, said)
		port.Say("i 0 1 2100000 30 300") # a poke after the end: logged, nothing moves
		port.Say("p 2 20 2000005 2005005")
		port.Say("p 0 20 2000005 2040005")
		thread.join(JOIN_S)
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
	ended(thread, said)
	assert result["code"] == 0, said
	ev = events(tmp_path)
	pulses = [(e["output"], e["rise_us"], e["fall_us"]) for e in ev if e["kind"] == "pulse"]
	assert pulses == [("mark", 1_000_005, 1_005_005), ("valve", 1_000_005, 1_040_005), ("mark", 2_000_005, 2_005_005),
		("valve", 2_000_005, 2_040_005)], pulses
	assert not [e for e in ev if e["kind"] == "pulses_unheard"]
	late = [e for e in ev if e["kind"] == "input" and e["board_us"] == 2_100_000]
	assert len(late) == 1, late
	states = [(e["state"], e["trial"]) for e in ev if e["kind"] == "state"]
	assert states[-1] == ("iti", 2), states # the late poke moved nothing
	assert port.Sent()[-1] == "alloff"
	assert json.load(open(str(tmp_path / "box.json")))["counts"]["pulses"] == 4


def test_a_pulse_whose_end_never_comes_is_waited_for_a_bounded_time_and_said(tmp_path):
	port = FakeBoard()
	runner, thread, result, said = start(Task(task__end={"trials": 1}), tmp_path, port)
	try:
		assert until(lambda: runner.state == "ready" and runner.trial == 1), (runner.state, said)
		assert until(lambda: "arm 1 1" in port.Sent()[-3:])
		port.Say("i 0 1 1000000 10 300")
		port.Say("x 1 0 1000000 10 1") # the reward's 40 ms pulse; its "p" never comes
		assert until(lambda: runner.end_why == "1 trials", 10), (runner.end_why, said)
		t0 = time.monotonic()
		thread.join(JOIN_S)
		waited = time.monotonic() - t0
	finally:
		runner.stop.set()
		thread.join(JOIN_S)
	ended(thread, said)
	assert result["code"] == 0, said
	# SETTLE_S past the 40 ms pulse, then the rest of the stop (about 1 s on a free machine; generous for CI)
	assert waited < box.SETTLE_S + 0.04 + JOIN_S / 2, waited
	unheard = [e for e in events(tmp_path) if e["kind"] == "pulses_unheard"]
	assert [u["channels"] for u in unheard] == [[0]], unheard
