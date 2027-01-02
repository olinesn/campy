"""The rig I/O box's daemon (campy/iobox/daemon.py) and campy's connection to it (campy/iobox/link.py): the daemon's
rules on simulated time, with a stand-in for the board, and what happens when a link fails with the board's own sketch
running in real time (tests/arduino_sim live), the daemon a process of its own, and TCP between them."""

import json, os, re, select, signal, socket, subprocess, sys, threading, time, types

import pytest
import yaml

from campy.iobox import daemon, link
from campy.trigger import outputs
from simboard import ROOT, IoBox, SimBoard

PC, OTHER = "192.0.2.10", "192.0.2.20" # two computers (addresses kept for examples)
live = pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal for the simulated board")


def until(test, seconds=10.0):
	deadline = time.monotonic() + seconds
	while not test() and time.monotonic() < deadline:
		time.sleep(0.002)
	return test()


# ---------------------------------------------------------------- the rules, on simulated time

class Conn:
	"""A program's connection, as the hub sees it."""

	def __init__(self):
		self.got, self.closed = [], None # closed: None, "reset" or "ended"

	def Write(self, data):
		assert self.closed is None and data.endswith(b"\r\n")
		self.got += data.decode().splitlines()

	def Close(self, reset):
		self.closed = "reset" if reset else "ended"

	def Said(self):
		return [line for line in self.got if line != "iobox alive"]


class Bench:
	"""
	The hub with a clock of the test's own and a stand-in for the board, which answers as the sketch does (what the
	real one says is checked in the live tests below). sent: [(s, line)] what the hub said to it.
	"""

	def __init__(self, start=True):
		self.now, self.sent, self.watched, self.log = 0.0, [], [], []
		self.answers = True # False: the board hears, and says nothing; or the words it doesn't answer
		self.owner, self.silent_ms = "none", 0 # who has it, and how long that one has said nothing
		self.dropped = 0 # lines it dropped for a framing error
		self.epoch = 0.0
		self.waiting = [] # what the board has heard and not answered yet
		self.hub = daemon.Hub(self.Board, self.watched.append, self.log.append, self.now)
		if start:
			self.Run(0.1)
			assert self.hub.state == "up" and self.hub.safe

	def Board(self, data):
		for line in data.decode().splitlines():
			if line:
				self.sent.append((self.now, line))
				self.waiting.append(line)

	def Run(self, seconds):
		# Time goes by, a tick every 10 ms as the daemon's; the board answers what it heard at the next one
		for _ in range(int(round(seconds / 0.01))):
			self.now = round(self.now + 0.01, 6)
			heard, self.waiting = self.waiting, []
			for line in heard:
				self.Answer(line)
			self.hub.Tick(self.now)

	def Answer(self, line):
		words = line.split()
		if words[0] == "hb" or self.answers is False or (self.answers is not True and words[0] in self.answers):
			return
		if line == "link who":
			self.Says("ok link who {} {} {}".format(self.owner, self.silent_ms, self.dropped))
			return
		if self.owner == "usb" and words[0] != "id":
			return
		if words[0] == "id": # (the board's own rule takes it from USB after 250 ms; the daemon mustn't ask before 20 s)
			self.owner = "uart"
		self.Says({"id": "ok campy_outputs 6", "time": "ok time {} 0 -1".format(int(1e6 * (self.now - self.epoch)))}.get(
			words[0], "ok " + line))

	def Says(self, line):
		self.hub.BoardBytes(line.encode() + b"\r\n", self.now)

	def Open(self, host=PC):
		conn = Conn()
		conn.client = self.hub.Opened(conn, host, self.now)
		return conn

	def Say(self, conn, *lines):
		self.hub.ClientBytes(conn.client, "".join(line + "\n" for line in lines).encode(), self.now)

	def Beat(self, conn, seconds, every_s=0.05):
		# conn says hb every 50 ms, as campy's Board does
		for _ in range(int(round(seconds / every_s))):
			self.Say(conn, "hb")
			self.Run(every_s)

	def Sent(self, since=0.0):
		return [line for t, line in self.sent if t >= since]


def test_the_daemon_takes_the_board_then_makes_the_board_safe_and_only_then_keeps_it_quiet():
	b = Bench(start=False)
	b.answers = {"alloff"} # it doesn't answer that one
	b.Run(0.5)
	assert b.Sent()[:3] == ["link who", "id", "alloff"] and "hb" not in b.Sent() # asked again, but never kept quiet
	b.answers = True
	b.Run(0.5)
	assert b.hub.safe
	answered = max(t for t, line in b.sent if line == "alloff")
	assert min(t for t, line in b.sent if line == "hb") > answered
	beats = [t for t, line in b.sent if line in ("hb", "time")]
	assert max(b2 - b1 for b1, b2 in zip(beats, beats[1:])) < 0.1 # well within the board's 250 ms


def test_nothing_of_the_daemons_own_goes_to_the_board_while_a_program_is_connected():
	# Else a program that hangs with its connection open would never trip the board's watchdog
	b = Bench()
	pc = b.Open()
	at = b.now
	b.Run(5.0) # somebody typing: no hb, so not cut off
	assert b.Sent(at + 0.001) == [] and pc.closed is None
	b.Say(pc, "id", "on 0", "hb")
	b.Run(0.02)
	assert b.Sent(at + 0.001) == ["id", "on 0", "hb"]
	assert pc.Said() == ["ok campy_outputs 6", "ok on 0"]


@pytest.mark.parametrize("how", ["its connection ends", "it is silent", "it gives the board up"])
def test_a_program_gone_means_alloff_first_and_hb_only_once_that_is_answered(how):
	b = Bench()
	pc = b.Open()
	b.Say(pc, "id", "watchdog 1000", "on 0", "hb")
	b.Run(0.05)
	b.answers = {"alloff"}
	at = b.now
	if how == "its connection ends":
		b.hub.Closed(pc.client, "", b.now)
	elif how == "it is silent":
		b.Run(1.1)
		assert pc.closed == "reset"
	else:
		b.Say(pc, "link release")
		assert pc.Said()[-1] == "ok link release" and pc.closed == "ended"
	b.Run(0.5)
	after = b.Sent(at)
	assert after[0] == "alloff" and "hb" not in after and "link release" not in after, after
	b.answers = True
	b.Run(0.4)
	assert "hb" in b.Sent(at)


def test_an_earlier_alloff_s_answer_doesn_t_count_for_a_later_one():
	# The board is slow to answer, and is told alloff twice; a program then switches something on and goes before the
	# second answer. That answer isn't the one to the alloff that came after the program
	b = Bench()
	b.answers = False
	b.hub.Closed(b.Open().client, "", b.now)
	b.Run(0.35)
	b.Says("ok alloff 1")
	assert b.hub.safe
	pc = b.Open()
	b.Say(pc, "on 0")
	b.hub.Closed(pc.client, "", b.now)
	b.Says("ok alloff 2")
	b.Says("ok on 0 3 -1 -1")
	assert not b.hub.safe
	b.Says("ok alloff 4")
	assert b.hub.safe


def test_a_program_back_before_the_board_is_safe_waits_until_it_is():
	# Its alloff, or the answer, lost on the wire. campy that opens a failed link again sends no alloff of its own, and
	# its heartbeats would keep what was on, on
	b = Bench()
	pc = b.Open()
	b.Say(pc, "id", "on 0")
	b.Beat(pc, 0.1)
	b.answers = False
	b.hub.Closed(pc.client, "", b.now)
	pc = b.Open()
	at = b.now
	b.Say(pc, "id", "hb", "arm 0 -1")
	b.Beat(pc, 0.4)
	assert set(b.Sent(at)) == {"alloff"} and len(b.Sent(at)) == 2 and pc.Said() == []
	b.answers = True
	b.Beat(pc, 0.4)
	assert b.Sent(at)[:5] == ["alloff", "alloff", "alloff", "id", "arm 0 -1"]
	assert pc.Said() == ["ok campy_outputs 6", "ok arm 0 -1"] and "hb" in b.Sent(at)
	# Never answered: the board isn't there, and the program is told by its connection's end
	b.answers = False
	b.hub.Closed(pc.client, "", b.now)
	pc = b.Open()
	while pc.closed is None and b.now < 10:
		b.Beat(pc, 0.05)
	assert pc.closed == "reset" and b.hub.state == "asking" and b.hub.why == "it doesn't answer 'alloff'"


@pytest.mark.parametrize("watchdog_ms", [None, 1000, 10000])
def test_a_silent_program_is_cut_off_after_its_own_watchdogs_time(watchdog_ms):
	b = Bench()
	pc = b.Open()
	if watchdog_ms:
		b.Say(pc, "watchdog {}".format(watchdog_ms))
	b.Beat(pc, 0.5)
	limit = (watchdog_ms or 250) / 1000
	last = b.now - 0.05
	b.Run(limit - 0.06)
	assert pc.closed is None
	b.Run(0.04)
	assert pc.closed == "reset" and b.now - last <= limit + 0.04
	# The board's watchdog keeps that time, and so does the next connection, which doesn't say it again (a relink)
	b.Run(0.1)
	pc = b.Open()
	b.Say(pc, "hb")
	b.Run(limit - 0.02)
	assert pc.closed is None
	b.Run(0.05)
	assert pc.closed == "reset"


def test_what_comes_after_a_silence_is_thrown_away():
	# A frozen network delivers it all at once: here before the daemon's own look at the clock
	b = Bench()
	pc = b.Open()
	b.Beat(pc, 0.2)
	b.now += 0.3
	at = b.now
	b.Say(pc, "hb", "pulse 0 10000")
	assert pc.closed == "reset" and b.Sent(at) == ["alloff"]


def test_a_second_program_waits_unless_it_replaces_a_silent_one_from_its_computer():
	b = Bench()
	pc = b.Open()
	b.Say(pc, "id", "watchdog 10000")
	b.Beat(pc, 1.0)
	other, again = b.Open(OTHER), b.Open()
	b.Say(other, "id", "on 0")
	b.Say(again, "id")
	b.Run(0.05)
	assert other.Said() == ["err busy " + PC] * 2 and again.Said() == ["err busy " + PC]
	assert "on 0" not in b.Sent()
	# Silent for over half a second, far from its watchdog's 10 s: another computer still waits, its own doesn't
	b.Run(0.5)
	b.Say(other, "id")
	assert other.Said()[-1] == "err busy " + PC and pc.closed is None
	at = b.now
	new = b.Open()
	b.Say(new, "id")
	b.Run(0.02)
	assert pc.closed == "reset" and b.Sent(at)[:2] == ["alloff", "id"]
	assert new.Said() == ["ok campy_outputs 6"]
	# One that was refused gets it with its next id, once it can; and a refused one isn't kept for ever
	assert again.closed is None
	b.Run(0.6)
	b.Say(again, "id")
	b.Run(0.02)
	assert again.Said()[-1] == "ok campy_outputs 6" and new.closed == "reset"
	b.Run(5.0)
	assert other.closed == "ended" and again.closed is None


def test_a_program_hears_something_every_100_ms():
	b = Bench()
	pc = b.Open()
	heard = []
	for _ in range(300):
		n = len(pc.got)
		b.Run(0.01)
		if len(pc.got) > n:
			heard.append(b.now)
	gaps = [t2 - t1 for t1, t2 in zip(heard, heard[1:])]
	assert max(gaps) <= 0.1 and min(gaps) > 0.05 # and no more than it takes
	assert set(pc.got) == {"iobox alive"}


def test_camwatch_counts_the_programs_silence_and_stops_the_cameras():
	# The daemon's own hb keeps the board from noticing that nobody is there
	b = Bench()
	pc = b.Open()
	b.Say(pc, "camwatch 2000", "cam 16666 11", "camgo 0")
	b.Beat(pc, 1.0)
	b.hub.Closed(pc.client, "", b.now)
	b.Run(1.8)
	assert "camstop" not in b.Sent()
	b.Run(0.3)
	assert b.Sent().count("camstop") == 1
	b.Run(5.0)
	assert b.Sent().count("camstop") == 1
	# A program that comes back in time starts the count again
	pc = b.Open()
	b.Beat(pc, 0.2)
	b.hub.Closed(pc.client, "", b.now)
	b.Run(1.5)
	pc = b.Open()
	b.Beat(pc, 1.0)
	assert b.Sent().count("camstop") == 1
	# The link to the board fails just as the time is up: said again once it is back, until it is answered
	b.hub.Closed(pc.client, "", b.now)
	b.Run(1.9)
	b.answers = False
	at = b.now
	b.Run(3.0)
	assert b.hub.state == "asking"
	b.answers = {"camstop"}
	b.Run(1.0)
	b.answers = True
	b.Run(1.0)
	n = b.Sent(at).count("camstop")
	assert n >= 3
	b.Run(5.0)
	assert b.Sent(at).count("camstop") == n
	pc = b.Open()
	n = b.Sent().count("camstop")
	# Off (0, the default): never
	b.Say(pc, "camwatch 0")
	b.hub.Closed(pc.client, "", b.now)
	b.Run(10.0)
	assert b.Sent().count("camstop") == n


def test_a_board_that_stops_answering_is_asked_who_it_is_again():
	b = Bench()
	pc = b.Open()
	b.Say(pc, "id")
	b.Beat(pc, 0.2)
	b.answers = False
	b.Say(pc, "on 0")
	b.Beat(pc, 1.2)
	assert pc.closed == "reset" and b.hub.state == "asking" and b.Sent()[-1] == "link who"
	late = b.Open()
	b.Say(late, "id")
	assert late.Said() == ["err no board: it doesn't answer 'on 0'"]
	b.answers = True
	b.Run(0.4)
	assert b.hub.state == "up"
	b.Say(late, "id")
	b.Run(0.02)
	assert late.Said()[-1] == "ok campy_outputs 6"
	# With nobody connected too (its time is asked each second)
	b.hub.Closed(late.client, "", b.now)
	b.Run(0.5)
	b.answers = False
	b.Run(2.5)
	assert b.hub.state == "asking" and b.hub.counts["board_down"] == 2


@pytest.mark.parametrize("said", [True, False])
def test_a_board_that_restarted_is_said_and_asked_again(said):
	# Its "ready" line, or, that one lost, a clock that went back. What it was told is gone: its watchdog's time too
	b = Bench()
	pc = b.Open()
	b.Say(pc, "id", "watchdog 5000", "time")
	b.Beat(pc, 0.2)
	b.epoch = b.now
	at = b.now
	if said:
		b.hub.BoardBytes(b"\xff\x00rst:0x1 (POWERON)\xfe\r\nready campy_outputs 6\r\n", b.now)
	else:
		b.Say(pc, "time")
		b.Run(0.02)
	assert pc.Said()[-1] == "ready campy_outputs 6" and pc.closed == "ended"
	b.Run(0.1)
	assert [line for line in b.Sent(at) if line not in ("hb", "time")] == ["alloff", "link who", "id", "alloff"]
	assert b.hub.state == "up" and b.hub.watchdog_s == 0.25


def test_while_usb_has_the_board_the_daemon_asks_without_taking_it():
	# Not with id: the board gives itself to an id once the owner has been silent for 250 ms, and a computer held up
	# for 0.3 s in the middle of a recording would lose it (found by the review of pull request 857)
	b = Bench()
	b.owner = "usb"
	b.Says("link 123456 taken usb")
	at = b.now
	b.Run(1.5)
	b.silent_ms = 19900 # campy opening a stalled USB link again takes up to 15 s
	b.Run(1.55)
	assert b.Sent(at + 0.001) == ["link who"] * 3
	pc = b.Open()
	b.Say(pc, "id")
	assert pc.Said() == ["err no board: in use from its USB port"]
	assert b.hub.Status()["board"] == "busy"
	# Silent for long, and nobody on the network wants it: a rig that goes on over USB, run after run, keeps it
	b.hub.Closed(pc.client, "", b.now)
	b.Run(10.0)
	b.silent_ms = 20000
	b.Run(3.0)
	assert b.hub.state == "busy" and "id" not in b.Sent(at)
	# A program asks: told no, it closes and asks again, as campy does (0.2 s later), and has it
	pc = b.Open()
	at = b.now
	b.Say(pc, "id")
	assert pc.Said() == ["err no board: in use from its USB port"]
	b.hub.Closed(pc.client, "", b.now)
	b.Run(0.2)
	assert b.hub.state == "up" and b.Sent(at)[:3] == ["link who", "id", "alloff"]
	pc = b.Open()
	b.Say(pc, "id")
	b.Run(0.02)
	assert pc.Said() == ["ok campy_outputs 6"]


def test_only_the_boards_own_lines_are_passed_on():
	# ESP-IDF says its errors on the same UART. And every line the sketch can say is known here: read from the sketch
	b = Bench()
	pc = b.Open()
	b.Says("E (1234) ledc: ledc_set_duty(715): LEDC is not initialized")
	b.Says("t 1 1000")
	assert pc.Said() == ["t 1 1000"] and [w for w in b.watched if not w.startswith("iobox")][-1] == "t 1 1000"
	assert "iobox: not the board's: E (1234) ledc: ledc_set_duty(715): LEDC is not initialized" in b.log
	with open(os.path.join(ROOT, "campy", "outputs_board", "campy_outputs", "campy_outputs.ino")) as f:
		sketch = f.read()
	kinds = set(re.findall(r'(?:snprintf\(\w+(?:\[\w+\])?, [\w ]+, |Say\(|Queue\(|SayAside\(\w+, )"([a-z]+) ', sketch))
	assert {"ok", "err", "t", "wd", "link", "e", "ready"} <= kinds <= daemon.KINDS, kinds


def test_a_program_back_after_another_computers_setup_is_told_with_its_id():
	# As the board says of its other link: campy then stops, instead of going on with another's pins and trains
	b = Bench()
	pc = b.Open()
	b.Say(pc, "id", "pin 0 2")
	b.hub.Closed(pc.client, "", b.now)
	pc = b.Open()
	b.Say(pc, "id", "time")
	b.Run(0.02)
	assert pc.Said()[0] == "ok campy_outputs 6" # its own setup still
	b.hub.Closed(pc.client, "", b.now)
	other = b.Open(OTHER)
	b.Say(other, "id", "pin 0 3")
	b.Run(0.02)
	assert other.Said()[0] == "ok campy_outputs 6" # new here: nothing of its own to lose
	b.hub.Closed(other.client, "", b.now)
	pc = b.Open()
	b.Say(pc, "id", "time", "id", "pin 0 2", "id")
	b.Run(0.02)
	assert [line.split()[0] for line in pc.Said()] == ["link", "link", "ok", "ok", "ok", "ok", "ok"]
	assert pc.Said()[0] == "link 0 taken " + OTHER and outputs.TakenBy(pc.Said()[0]) == OTHER


def test_answers_go_to_whoever_asked():
	b = Bench()
	b.answers = False
	pc = b.Open()
	b.Say(pc, "on 0", "box")
	b.hub.Closed(pc.client, "", b.now)
	other = b.Open(OTHER)
	b.Say(other, "status")
	for line in ("ok on 0 5 -1 -1", "t 7 100", "ok box t=1", "ok alloff 6", "err unknown command", "ok stray"):
		b.Says(line)
	assert pc.Said() == [] and other.Said() == ["t 7 100", "err unknown command"]


def test_what_was_lost_on_the_wire_is_counted():
	# A command with no answer may never have run. Found when a later command is answered, or after a second in which
	# the board said something else; and the lines the board itself dropped, asked each minute with nobody connected
	b = Bench()
	pc = b.Open()
	b.answers = {"on", "off"}
	b.Say(pc, "on 0", "status")
	b.Run(0.02)
	assert b.hub.Status()["lost_answers"] == 1 and pc.closed is None
	assert "iobox: no answer to 'on 0': it, or its answer, was lost on the wire" in b.log
	b.Say(pc, "off 0")
	for _ in range(12):
		b.Beat(pc, 0.1)
		b.Says("t 1 1000")
	assert b.hub.Status()["lost_answers"] == 2 and pc.closed is None
	b.answers, b.dropped = True, 7
	b.hub.Closed(pc.client, "", b.now)
	assert b.hub.Status()["uart_dropped"] == 0
	b.Run(61.0)
	assert b.hub.Status()["uart_dropped"] == 7 and b.hub.state == "up" and b.hub.counts["board_down"] == 0


def test_what_isn_t_a_command_never_reaches_the_board():
	b = Bench()
	pc = b.Open()
	at = b.now
	for data in (b"X: \xff\xfe\r\n", b"x" * 300 + b"\n", b"x" * 300, b"\n", b"iobox reboot\n"):
		b.hub.ClientBytes(pc.client, data, b.now)
	assert pc.Said() == ["err that isn't a command"] * 2 + ["err that line is too long",
		"err the box knows no 'iobox reboot'"]
	b.hub.ClientBytes(pc.client, b"pulse 0 10", b.now) # half a command, and gone
	b.hub.Closed(pc.client, "", b.now)
	assert b.Sent(at) == ["alloff"]


def test_the_log_has_both_ways_and_listeners_hear_the_board():
	b = Bench()
	pc = b.Open()
	b.Say(pc, "id", "hb")
	b.Run(0.02)
	b.Says("t 1 1000")
	b.Beat(pc, 1.0)
	for line in ("iobox > id", "iobox > alloff", "ok alloff", "> id", "> hb", "ok campy_outputs 6", "t 1 1000",
			"iobox: {} connected".format(PC)):
		assert line in b.log, line
	assert "t 1 1000" in b.watched
	status = json.loads([w for w in b.watched if w.startswith("iobox status ")][-1].split(" ", 2)[2])
	assert (status["board"], status["client"], status["version"]) == ("up", PC, 6)


# ---------------------------------------------------------------- campy's end of the connection

class Peer:
	"""The other end of a SocketLink: a listening socket and the connection it took."""

	def __init__(self, monkeypatch=None):
		self.server = socket.create_server(("127.0.0.1", 0))
		self.url = "socket://127.0.0.1:{}".format(self.server.getsockname()[1])
		self.link = link.SocketLink(self.url)
		self.sock = self.server.accept()[0]
		self.sock.settimeout(5)

	def Send(self, data):
		self.sock.sendall(data)
		select.select([self.link.sock], [], [], 5) # arrived

	def __enter__(self):
		return self

	def __exit__(self, *exc):
		self.link.close()
		self.sock.close()
		self.server.close()


@pytest.mark.parametrize("url, address", [("socket://box:7400", ("box", 7400)), ("socket://192.0.2.1", ("192.0.2.1", 7400)),
	("socket://[2001:db8::1]:99/", ("2001:db8::1", 99)), ("socket://:7400", None), ("socket://box:port", None),
	("COM5", None), ("socket://box/x", None)])
def test_a_box_s_address(url, address):
	if address is None:
		with pytest.raises(ValueError, match="socket://<name or IP address>:7400"):
			link.Address(url)
	else:
		assert link.Address(url) == address


def test_it_reads_whole_lines_in_blocks_and_leaves_the_daemons_own_out():
	with Peer() as p:
		assert p.link.sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY)
		assert p.link.in_waiting == 0 and p.link.read(1) == b""
		p.Send(b"t 1 100\r\nt 2 200\r\niobox alive\r\nok id")
		n = p.link.in_waiting
		assert n == len(b"t 1 100\r\nt 2 200\r\n") and p.link.read(n) == b"t 1 100\r\nt 2 200\r\n"
		p.Send(b"ox al\r\niobox al")
		assert p.link.read(100) == b"ok idox al\r\n"
		p.Send(b"ive\r\niobox status\r\n")
		assert p.link.read(5) == b"iobox" and p.link.read(100) == b" status\r\n"


def test_silence_is_judged_only_by_a_look_that_found_nothing(monkeypatch):
	now = [100.0]
	monkeypatch.setattr(link, "time", types.SimpleNamespace(monotonic=lambda: now[0]))
	with Peer() as p:
		p.Send(b"iobox alive\r\n")
		assert p.link.read(1) == b"" # heard, at 100
		now[0] = 100.5
		assert p.link.in_waiting == 0
		p.Send(b"ok time 5 0 -1\r\n")
		now[0] = 160.0 # the program held up for a minute: what the box said meanwhile is waiting
		assert p.link.read(100) == b"ok time 5 0 -1\r\n"
		now[0] = 160.51
		with pytest.raises(OSError, match="nothing heard from the box for 0.5 s"):
			p.link.read(1)
		with pytest.raises(OSError):
			p.link.write(b"hb\n")
		with pytest.raises(ConnectionResetError): # and it closed with a reset
			p.sock.recv(1)


@live
def test_a_connection_that_is_reset_as_it_opens_costs_the_daemon_nothing(rig):
	# macOS refuses to set an option on a connection its other end has reset (EINVAL): an error in the daemon's own
	# handling of it would leave the program that has the board, or the next, unserved. 30 come and go so, then one works
	for _ in range(30):
		link.SocketLink(rig.port).close()
	board = outputs.Board(rig.port)
	try:
		assert board.Command("status").Ok() and board.version == 6
	finally:
		board.Close()
	assert rig.box.proc.poll() is None


def test_what_wasn_t_delivered_is_thrown_away_at_the_close():
	# More than the system takes at once is still in this computer when the link gives up: with a plain close it would
	# all arrive later
	with Peer() as p:
		p.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
		with pytest.raises(OSError, match="could not write"):
			for _ in range(10000):
				p.link.write(b"pulse 0 10000\n" * 1000)
		got = 0
		with pytest.raises(ConnectionResetError):
			while p.sock.recv(65536):
				got += 1
	with Peer() as p: # the box closing it is said at once
		p.sock.close()
		with pytest.raises(OSError, match="box"):
			for _ in range(100):
				p.link.read(1)


# ---------------------------------------------------------------- a link failing, live: the sketch, the daemon, TCP

class Proxy:
	"""
	A network that can freeze, between a program and the daemon: freeze() and nothing passes, either way, nor does a
	new connection; resume() and it goes on. As a network, it keeps nothing for a sender who has reset the connection
	meanwhile: what he had written was in his own computer still, waiting to be acknowledged, and went with the reset.
	"""

	def __init__(self, address):
		self.address = address
		self.server = socket.create_server(("127.0.0.1", 0))
		self.port = "socket://127.0.0.1:{}".format(self.server.getsockname()[1])
		self.frozen, self.stop = threading.Event(), threading.Event()
		self.pairs = {}
		self.thread = threading.Thread(target=self.Run, daemon=True)
		self.thread.start()

	def Run(self):
		while not self.stop.is_set():
			if self.frozen.is_set():
				time.sleep(0.005)
				continue
			for sock in select.select([self.server, *self.pairs], [], [], 0.01)[0]:
				if self.frozen.is_set():
					break
				if sock is self.server:
					a = self.server.accept()[0]
					try:
						b = socket.create_connection(self.address)
					except OSError:
						a.close()
						continue
					for s in (a, b):
						link.SetOption(s, socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
					self.pairs[a], self.pairs[b] = b, a
				elif sock in self.pairs:
					self.Pass(sock, self.pairs[sock])

	def Pass(self, a, b):
		try:
			reset = a.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
			data = b"" if reset else a.recv(65536)
			if data:
				b.sendall(data)
				return
		except OSError:
			reset = True
		for s in (a, b):
			self.pairs.pop(s, None)
			if reset:
				link.SetOption(s, socket.SOL_SOCKET, socket.SO_LINGER, link.RESET_ON_CLOSE)
			s.close()

	def freeze(self):
		self.frozen.set()
		time.sleep(0.02) # what it was passing has gone

	def resume(self):
		self.frozen.clear()

	def close(self):
		self.stop.set()
		self.thread.join(5)
		for s in (self.server, *self.pairs):
			s.close()


@pytest.fixture
def rig(tmp_path, outputs_sim):
	# The simulated board with its daemon. Its clock is the computer's (SIM_CLOCK=host): times here are real ones
	env = dict(os.environ, SIM_INPUT="", SIM_CLOCK="host")
	with SimBoard(outputs_sim, tmp_path / "sim.log", "ready campy_outputs", env=env, iobox=tmp_path / "iobox") as board:
		yield board


def pin(board, number):
	# A pin's changes after power-up: [(board us, level)]
	rows = [line.split() for line in board.read_text().splitlines()]
	return [(int(w[0]), int(w[2])) for w in rows if len(w) == 3 and w[0].isdigit() and w[1] == str(number)][1:]


def heard(board, word):
	# When the board received word on its UART, board us
	return [int(line.split()[1]) for line in board.read_text().splitlines() if line.startswith("urx ") and
		re.search(r"(^|\\n| ){}\\n".format(re.escape(word)), line)]


PROGRAM = """
import sys, time
from campy.trigger import outputs
board = outputs.Board(sys.argv[1], relink=15.0)
for command in sys.argv[2:]:
	board.Command(command).Ok()
print("set", flush=True)
time.sleep(60)
"""


def program(port, *commands):
	# A program of its own on the box, as campy-box is: sets it up and goes on with its heartbeats
	proc = subprocess.Popen([sys.executable, "-c", PROGRAM, port, *commands], stdout=subprocess.PIPE, text=True,
		env=dict(os.environ, PYTHONPATH=os.pathsep.join([ROOT, os.environ.get("PYTHONPATH", "")])))
	assert proc.stdout.readline() == "set\n"
	return proc


@live
@pytest.mark.parametrize("watchdog_ms", [250, 10000])
def test_1_a_killed_program_s_output_goes_low_at_once(rig, watchdog_ms):
	# Within 250 ms of the kill, by the daemon's alloff: with a watchdog of 10 s the board itself would leave it on for
	# that long, and a daemon that only kept the board quiet would leave it on for ever
	proc = program(rig.port, "watchdog {}".format(watchdog_ms), "pin 0 2", "on 0")
	time.sleep(0.3)
	assert [level for _, level in pin(rig, 2)] == [1]
	proc.kill()
	proc.wait()
	assert until(lambda: len(pin(rig, 2)) == 2, 5), rig.box.read_text()[-2000:]
	low = pin(rig, 2)[1][0]
	last = [t for t in heard(rig, "hb") if t < low][-1]
	assert low - last < 250000 + 50000, (low - last) # (the last heartbeat can be 50 ms older than the kill)
	time.sleep(0.6)
	assert "wd " not in rig.read_text() # not the board's watchdog: and the daemon keeps it quiet from then on
	assert len([t for t in heard(rig, "hb") if t > low]) >= 5
	proc.stdout.close()


BOX_TASK = """
board: {watchdog_ms: 250}
outputs:
  cue: {channel: 1, pin: D3, max_on_s: 60}
task:
  start: first
  after_watchdog: again
  end: {minutes: 1}
  states:
    first: {do: [{output: cue, action: on}], after_s: 60, next: first}
    again: {do: [{output: cue, action: on}], after_s: 60, next: again}
"""


@live
def test_2_a_program_held_up_past_its_watchdog_is_cut_off_and_its_task_goes_on(rig, tmp_path):
	# campy-box held up for 300 ms: disconnected, its output low; then it reconnects, and the task goes on from
	# after_watchdog. (On the direct link the board's wd is all that happens: tests/test_outputs_sketch.py's
	# test_an_owner_held_up_past_the_watchdog_keeps_the_board)
	(tmp_path / "task.yaml").write_text(BOX_TASK)
	out, console = str(tmp_path / "box"), tmp_path / "console.txt"
	proc = subprocess.Popen([sys.executable, "-m", "campy.box", str(tmp_path / "task.yaml"), "--port", rig.port, "--out",
		out], stdout=open(console, "w"), stderr=subprocess.STDOUT,
		env=dict(os.environ, PYTHONPATH=os.pathsep.join([ROOT, os.environ.get("PYTHONPATH", "")])))
	try:
		assert until(lambda: [level for _, level in pin(rig, 3)][-1:] == [1] or proc.poll() is not None, 30)
		assert proc.poll() is None, console.read_text()
		time.sleep(0.3)
		proc.send_signal(signal.SIGSTOP)
		time.sleep(0.3)
		proc.send_signal(signal.SIGCONT)
		assert until(lambda: [level for _, level in pin(rig, 3)] == [1, 0, 1], 10), pin(rig, 3)
		time.sleep(0.3)
	finally:
		proc.send_signal(signal.SIGINT)
		proc.wait(30)
	changes = pin(rig, 3)
	last = [t for t in heard(rig, "hb") if t < changes[1][0]][-1]
	assert 200000 < changes[1][0] - last < 400000, changes
	assert "said nothing for" in rig.box.read_text()
	events = [json.loads(line) for line in open(out + ".events.jsonl")]
	assert [e["what"] for e in events if e["kind"] == "relink"] == ["down", "back"], events
	assert [e["state"] for e in events if e["kind"] == "state"][:1] == ["first"]
	assert [e["state"] for e in events if e["kind"] == "state"][-1] == "again"


@live
@pytest.mark.parametrize("watchdog_ms", [250, 10000])
def test_3_what_was_sent_into_a_frozen_network_never_happens(rig, watchdog_ms):
	# TCP keeps a command and delivers it when the network is back: a valve would open seconds late. With a watchdog
	# of 250 ms the daemon throws it away; with one of 10 s, allowed that long a silence, campy's end does
	proxy = Proxy(rig.box.address)
	said = []
	board = outputs.Board(proxy.port, relink=15.0, listener=lambda kind, fields, ns, line: said.append((kind, fields)))
	try:
		for command in ("watchdog {}".format(watchdog_ms), "pin 0 2", "pin 1 3"):
			board.Command(command).Ok()
		time.sleep(0.2)
		proxy.freeze()
		pulse = board.Command("pulse 0 10000") # takes it, as TCP does with nobody there
		assert pulse.line is None
		time.sleep(1.2)
		proxy.resume()
		assert until(lambda: ("relink", "back") in [(k, f[0]) for k, f in said if k == "relink"], 10), \
			(said[-3:], rig.box.read_text()[-2000:])
		assert pulse.Wait(1) == "err link down"
		assert board.Command("pulse 1 10000").Ok()
		time.sleep(0.5)
		assert [level for _, level in pin(rig, 3)] == [1, 0]
		assert pin(rig, 2) == [] and "pulse 0" not in rig.read_text(), rig.box.read_text()[-2000:]
	finally:
		board.Close()
		proxy.close()


@live
def test_5_a_new_connection_replaces_the_old_one_that_lingers(rig):
	# The cable was pulled and another way found, or the old connection's end never came: to the daemon it is still
	# there, silent, and allowed 10 s of that. The same computer's new connection gets the board at once, safe first
	proxy = Proxy(rig.box.address)
	ports, said = [proxy.port, rig.box.port], []
	board = outputs.Board(proxy.port, relink=15.0, opener=lambda: link.SocketLink(ports.pop(0) if len(ports) > 1 else
		ports[0]), listener=lambda kind, fields, ns, line: said.append((kind, fields)))
	try:
		for command in ("watchdog 10000", "pin 0 2", "on 0"):
			board.Command(command).Ok()
		proxy.freeze() # for good
		began = time.monotonic()
		assert until(lambda: ("relink", "back") in [(k, f[0]) for k, f in said if k == "relink"], 10), said[-3:]
		assert time.monotonic() - began < 5, "over the 10 s the old one was allowed?"
		assert board.Command("status").Ok()
		assert [level for _, level in pin(rig, 2)] == [1, 0]
		assert "replaced by a new connection" in rig.box.read_text()
	finally:
		board.Close()
		proxy.close()


@live
def test_a_program_on_usb_held_up_for_a_second_keeps_the_board(rig, tmp_path):
	# USB as the fallback, with the Pi and its daemon back: a pause of campy's, 4 times the watchdog's time, isn't a
	# dead owner. (With id in place of link who, the daemon would have the board, and campy would stop)
	rig.box.close()
	proc = program(rig.usb_port, "pin 0 2", "on 0")
	box = IoBox(rig.uart_port, tmp_path / "iobox2", until="in use from its USB port")
	try:
		time.sleep(0.5)
		proc.send_signal(signal.SIGSTOP)
		time.sleep(1.2) # the daemon asks once a second
		proc.send_signal(signal.SIGCONT)
		time.sleep(1.2)
		log = rig.read_text()
		assert "ok link who usb" in log and "taken" not in log and "err busy" not in log
		assert [level for _, level in pin(rig, 2)] == [1, 0] # the watchdog made it safe
		usb = [int(line.split()[1]) for line in log.splitlines() if line.startswith("rx ") and "hb" in line]
		assert usb[-1] > pin(rig, 2)[1][0] + 1000000 # and campy went on talking to it
	finally:
		proc.kill()
		proc.wait()
		proc.stdout.close()
		box.close()


@live
def test_the_daemon_gives_the_board_up_as_it_stops_and_listeners_hear_all(rig):
	# Stopped (an update, the Pi's shutdown): everything low, and USB has the board at once, with no silence to wait
	# for. Until then a listener on the other port hears every line the board says, and its status each second
	with socket.create_connection(rig.box.watch_address) as listener:
		listener.settimeout(5)
		proc = program(rig.port, "pin 0 2", "on 0")
		text = b""
		while not re.search(rb"ok on 0[^\0]*iobox status [^\n]*\n", text):
			listener.sendall(b"alloff\n") # not listened to
			text += listener.recv(65536)
	lines = [line.split(" ", 1) for line in text[:text.rfind(b"\n")].decode().splitlines()]
	assert all(abs(int(ns) - time.time_ns()) < 60e9 for ns, _ in lines)
	assert [level for _, level in pin(rig, 2)] == [1]
	status = json.loads([line for _, line in lines if line.startswith("iobox status ")][-1].split(" ", 2)[2])
	assert status["client"] == "127.0.0.1" and status["board"] == "up"
	import serial
	with serial.Serial(rig.usb_port, 115200, timeout=0.05) as usb:
		usb.write(b"id\n")
		time.sleep(0.1)
		assert b"err busy uart" in usb.read(1000)
		rig.box.proc.terminate()
		rig.box.proc.wait(10)
		usb.write(b"id\n")
		time.sleep(0.05)
		assert b"ok campy_outputs 6" in usb.read(1000)
	assert [level for _, level in pin(rig, 2)] == [1, 0]
	proc.kill()
	proc.wait()
	proc.stdout.close()


def test_a_question_without_an_answer_counts_from_when_it_was_asked(monkeypatch):
	# A board whose answer to one "time" was lost, its pulse lines coming all the while: dated by the end of the wait, nothing would
	# have come since, and a link that is well would be taken down (Run)
	board, now = outputs.Board.__new__(outputs.Board), [100.0]
	monkeypatch.setattr(outputs.time, "monotonic", lambda: now[0])

	def unanswered():
		now[0] += 2.0 # the whole wait
		raise outputs.BoardError("no answer to 'time'")
	board.SyncOnce = unanswered
	board.SafeSync()
	assert board.unanswered == 100.0
