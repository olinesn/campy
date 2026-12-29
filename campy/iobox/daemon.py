"""
iobox-d: the rig I/O box's daemon. It owns the box's outputs board (a Nano ESP32 running campy_outputs, version 6 or
later) over the Raspberry Pi's UART, and serves it to campy over the network. A forwarder with a log, and the rules
that keep the outputs safe when a link fails:

  iobox-d --uart /dev/ttyAMA0 --log-dir /data/iobox

campy-box and campy-rules then take the board's port as "socket://<box>:7400" (campy/iobox/link.py).

TCP 7400, control. The board's own protocol, unchanged (campy/outputs_board/campy_outputs/campy_outputs.ino), whole
lines each way. One program at a time; the daemon's own lines start with "iobox".
  - It says something at least every 100 ms ("iobox alive" when the board is quiet), so the program at the other end
    notices a cut cable.
  - A connection that ends, for any reason: alloff, first of all. Only once the board has answered that does the daemon
    keep the board quiet with heartbeats of its own (hb), and only while no program is connected: a crashed program's
    open valve would stay open otherwise. A program that connects before that answer waits for it: alloff is said again
    until the board has answered, and only then does what the program says go on to it. While one is connected, the daemon says nothing of its own to the board, so
    a program that hangs trips the board's watchdog, as over USB. The camera pulses go on through all of this.
  - A program that has sent hb and then says nothing for longer than its watchdog's time (its own "watchdog <ms>"
    line; the board's 250 ms until then) is cut off, and what it had on the way is thrown away: a network that was
    frozen would deliver it late. Somebody typing sends no hb and isn't cut off.
  - A second program is answered "err busy <address>", unless it comes from the same computer and the first has said
    nothing for over 0.5 s: then it takes its place (campy opens a new connection when one fails, and the old one can
    linger here).
  - camwatch above 0 (stop the cameras after that long a silence): the daemon counts the program's silence too, and
    sends camstop, since its own hb keeps the board from noticing.
  - A program that comes back after another computer's set the board up is told so with its id ("link 0 taken
    <address>", as the board says of its other link): campy then stops, instead of going on with another's setup.

While USB has the board, the daemon leaves it alone: it only asks who has it ("link who", which takes nothing). It takes
the board back when a program on 7400 asks for it (id), and only once USB has said nothing for 20 s, longer than campy's
own recovery from a stalled USB link (15 s). So a rig can go on over USB, run after run, beside a running daemon.

TCP 7401, listening only, for as many as like: every line the board says, "<ns> <line>", and each second "<ns> iobox
status {...}". Times are this computer's clock, nanoseconds since 1970 (UTC).

The log, <log-dir>/<date>/iobox-d.log: every line both ways, "<ns> <line>" for what the board said, "<ns> > <line>" for
what a program sent it, "<ns> iobox > <line>" for the daemon's own, "<ns> iobox: ..." for what happened. The daemon's
own heartbeats, 20 a second for as long as nobody is connected, are counted, not written.

The Hub class below is all of the rules, with the time passed in (tests/test_iobox.py runs it on simulated time); the
Daemon class is asyncio around it. Needs pyserial (a requirement of campy's) and a computer with a tty: not Windows.
"""

import argparse, asyncio, collections, gc, os, queue, re, signal, socket, sys, threading, time

from campy import strictjson
from campy.iobox.link import PORT, RESET_ON_CLOSE, SetOption

UART_BAUD = 921600
WATCH_PORT = 7401
SKETCH, OLDEST = "campy_outputs", 6 # the sketch, and its first version that listens on the UART
TICK_S = 0.01
ALIVE_S = 0.08 # quiet this long, "iobox alive" at the next tick: within 100 ms
WATCHDOG_MS = 250 # the board's, until it is told another
HEARTBEAT_S = 0.05 # the daemon's own, or a third of the watchdog's time if that is less
ASK_S = 0.3 # link who and id, alloff: again after this long without an answer
ASK_BUSY_S = 1.0 # link who, while USB has the board
TAKE_S = 20.0 # taken from USB only once it has been silent this long: campy tries for 15 s to open a stalled link again
WANTED_S = 5.0 # and only for a program that asked for it this lately (refused, campy closes and asks again)
ALLOFF_TRIES = 3 # then the board is asked who it is again
CHECK_S = 1.0 # nobody connected: the board's time, asked this often, tells whether it is there and hasn't restarted
WHO_S = 60.0 # and how many lines it dropped, this often
ANSWER_S = 1.0 # a command unanswered this long, with nothing else heard from the board: it isn't there
REPLACE_S = 0.5 # a program silent this long gives way to a new one from its computer: SocketLink has given up by then
STATUS_S = 1.0
BEATS_S = 60.0
REFUSED_S = 5.0 # a refused connection is kept this long, so that it reads why
LINE_MAX = 126 # the sketch's line buffer
QUERIES = {"id", "time", "hb", "status", "box", "camstatus"} # what changes nothing on the board
# What a line of the board's starts with (campy_outputs.ino's header). Anything else on the wire isn't the sketch's: an
# error of ESP-IDF's own, a restarting chip's banner
KINDS = {"ok", "err", "ready", "t", "gap", "p", "e", "clash", "wd", "i", "x", "m", "camend", "camwd", "camerr", "link"}
LINE = re.compile(r"[ -~\t]*") # what a line of the protocol is made of


class Client:
	"""A program's connection to 7400, as the Hub knows it. conn has Write(bytes) and Close(reset)."""

	def __init__(self, conn, host, now):
		self.conn, self.host = conn, host
		self.heard = self.said = now
		self.beats = False # has sent hb: it promises to say something all the time
		self.part = b""
		self.held = [] # what it said before the board had answered the alloff that comes first
		self.told = False # of another computer's setup, until it goes on
		self.refused_at = None


class Hub:
	"""
	The rules. board(bytes) writes to the UART; watch(text) goes to every listener on 7401; log(text) to the log. Every
	method takes the time now, in seconds, from whichever clock the caller keeps (it must not go back).
	"""

	def __init__(self, board, watch=lambda text: None, log=lambda text: None, now=0.0):
		self.board, self.watch, self.log = board, watch, log
		self.client = None
		self.refused = []
		self.state, self.why = "asking", "starting" # "asking", "up", or "busy" (USB has it)
		self.version = None
		self.part = b""
		self.pending = collections.deque() # commands the board owes an answer: (who, the answer's word, asked at, line)
		self.board_heard = now
		self.board_us = None # the board's clock, the latest seen
		self.uart_dropped = None # lines the board dropped for a framing error, since its power-up
		self.ask_at = now
		self.safe = False # the last alloff since a program was there is answered: the daemon may send hb
		self.alloff, self.alloff_at, self.alloff_tries = None, now, 0
		self.wanted_at = None # when a program last asked for a board that USB has
		self.beat_at = self.check_at = self.who_at = now
		self.beats, self.beats_at = 0, now # the daemon's own hb since the log last said how many
		self.status_at = now
		self.counts = dict(clients=0, cut_silent=0, replaced=0, refused=0, board_down=0, board_restarts=0,
			lost_answers=0)
		self.Forget()

	def Forget(self):
		# The board has just started: what it was told is gone
		self.watchdog_s = WATCHDOG_MS / 1000.0
		self.camwatch_s, self.controller_heard = 0.0, None
		self.camwatch_done, self.camstop_at = False, None # camstop answered in this silence; when it was last said
		self.setup_by = None # the computer (or "usb") whose setup is on the board
		self.set_up = set() # the computers that have set it up

	# ------------------------------------------------------------- to the board

	def Send(self, line, now, who="iobox"):
		# A line to the board, on who's behalf: a Client, or "iobox" (the daemon's own)
		word = line.split()[0]
		if word != "hb":
			self.pending.append((who, SKETCH if word == "id" else word, now, line))
			self.log("{}> {}".format("iobox " if who == "iobox" else "", line))
		elif who != "iobox":
			self.log("> hb")
		else:
			self.beats += 1
		self.beat_at = now
		self.board(line.encode("ascii") + b"\n")

	def Ask(self, now):
		# Who has the board; then id, which takes it (HasIt). An empty line first: whatever was on the wire ends there
		self.pending.clear()
		self.board(b"\n")
		self.Send("link who", now)
		self.ask_at = now + (ASK_BUSY_S if self.state == "busy" else ASK_S)

	def MakeSafe(self, now):
		self.safe = False
		self.alloff = object() # an alloff said from now on: an earlier one's answer doesn't count, a program was there since
		self.alloff_tries = 0
		self.AllOff(now)

	def AllOff(self, now):
		self.alloff_at = now
		self.pending.append((self.alloff, "alloff", now, "alloff"))
		self.log("iobox > alloff")
		self.board(b"\nalloff\n")

	def Down(self, why, now, state="asking"):
		if self.state == "up":
			self.counts["board_down"] += 1
		if (self.state, self.why) != (state, why):
			self.log("iobox: no board: {}".format(why))
		if self.client is not None:
			self.End(self.client, "no board: " + why, now)
		self.state, self.why, self.safe = state, why, False
		self.ask_at = now if state == "asking" else now + ASK_BUSY_S
		self.pending.clear()

	# ------------------------------------------------------------- from the board

	def BoardBytes(self, data, now):
		self.board_heard = now
		*lines, self.part = (self.part + data).split(b"\n")
		if len(self.part) > 4096: # a wire that never ends a line isn't this board's
			self.part = b""
		for raw in lines:
			line = raw.decode("latin-1").strip()
			if line and LINE.fullmatch(line): # (a restarting ESP32 says a few hundred bytes at another speed)
				self.BoardLine(line, now)

	def BoardLine(self, line, now):
		words = line.split()
		if words[0] not in KINDS:
			self.log("iobox: not the board's: {}".format(line))
			return
		self.log(line)
		self.watch(line)
		if words[0] in ("ok", "err"):
			self.Answered(line, words, now)
			return
		if words[0] == "ready":
			self.Restarted(line, now)
			return
		if self.client is not None:
			self.Tell(self.client, line, now)
		if words[0] == "link" and words[2:3] == ["taken"]:
			# USB took the board: this daemon had been held up for longer than the watchdog's time. The program was just
			# told, and campy stops: USB may set the board up differently
			self.setup_by = "usb"
			if self.client is not None:
				self.End(self.client, "the board was taken over from its USB port", now, reset=False)
			self.Down("taken over from its USB port", now, "busy")

	def Answered(self, line, words, now):
		# The oldest command's answer. An "ok" names its command: those before it whose answers never came get none
		if words[0] == "err":
			n = 0
		else:
			n = next((i for i, p in enumerate(self.pending) if [p[1]] == words[1:2]), len(self.pending))
		if n >= len(self.pending):
			return # nobody's: asked before the board was asked who it is again
		for _ in range(n):
			self.Lost(self.pending.popleft()[3])
		who, word, _, _ = self.pending.popleft()
		if word == "time" and words[0] == "ok" and len(words) > 2 and words[2].isdigit():
			if self.board_us is not None and int(words[2]) < self.board_us:
				self.Restarted(line, now) # its "ready" was missed
				return
			self.board_us = int(words[2])
		if isinstance(who, Client):
			if who is self.client:
				self.Tell(who, line, now)
			return
		if who is self.alloff and words[0] == "ok":
			self.safe = True
			client = self.client
			if client is not None:
				held, client.held = client.held, []
				for line in held:
					if client is self.client:
						self.ClientLine(client, line, now)
		elif word == SKETCH:
			self.Identified(words, now)
		elif word == "camstop":
			self.camwatch_done = True # stopped, or not running
		elif words[1:3] == ["link", "who"] and len(words) > 3:
			self.HasIt(words, now)

	def Lost(self, line):
		# On a UART it can be the command that was lost, not only its answer: then the board never did it
		self.counts["lost_answers"] += 1
		self.log("iobox: no answer to {!r}: it, or its answer, was lost on the wire".format(line))

	def HasIt(self, words, now):
		# ok link who <usb|uart|none> <ms since its last line> <UART lines the board dropped>
		if len(words) > 5 and words[5].isdigit():
			self.uart_dropped = int(words[5])
		if self.state == "up" and words[3] == "uart":
			return # asked for that number
		silent_s = int(words[4]) / 1000.0 if len(words) > 4 and words[4].isdigit() else 0.0
		wanted = self.wanted_at is not None and now - self.wanted_at < WANTED_S
		if words[3] == "usb" and not (wanted and silent_s >= TAKE_S):
			self.Down("in use from its USB port", now, "busy")
		else:
			self.Send("id", now)

	def Identified(self, words, now):
		if words[:2] == ["err", "busy"]:
			who = words[2] if len(words) > 2 else "another link"
			self.Down("in use from its USB port" if who == "usb" else "in use from " + who, now, "busy")
			return
		if words[0] != "ok" or len(words) < 3 or not words[2].isdigit() or int(words[2]) < OLDEST:
			self.Down("answered id with {!r}: not {} {} or later".format(" ".join(words), SKETCH, OLDEST), now, "busy")
			return
		if self.state != "up":
			self.version = int(words[2])
			self.log("iobox: the board is {} {}".format(SKETCH, self.version))
			self.state, self.why = "up", ""
			self.MakeSafe(now) # an earlier daemon's program may have left something on

	def Restarted(self, line, now):
		# It knows nothing of what it was told. The program hears so ("ready"), and has to begin again
		self.counts["board_restarts"] += 1
		self.log("iobox: the board restarted ({})".format(line))
		if self.client is not None:
			self.Tell(self.client, line if line.startswith("ready") else "ready {} {}".format(SKETCH, self.version), now)
			self.End(self.client, "the board restarted", now, reset=False)
		self.Down("it restarted", now)
		self.Forget()
		self.board_us = None

	# ------------------------------------------------------------- the programs (7400)

	def Tell(self, client, line, now):
		client.said = now
		client.conn.Write(line.encode("ascii", "replace") + b"\r\n")

	def Opened(self, conn, host, now):
		client = Client(conn, host, now)
		if not self.Admit(client, now):
			client.refused_at = now
			self.refused.append(client)
			self.counts["refused"] += 1
			self.log("iobox: {} refused: {} has the board".format(host, self.client.host))
		return client

	def Admit(self, client, now):
		# Whether client has the board now: nobody else does, or the one that does is its own computer's and silent
		old = self.client
		if old is not None:
			if old.host != client.host or now - old.heard <= REPLACE_S:
				return False
			self.counts["replaced"] += 1
			self.End(old, "replaced by a new connection from its computer", now)
		self.client = client
		client.refused_at = None
		client.heard = now
		client.told = self.setup_by not in (None, client.host) and client.host in self.set_up
		self.counts["clients"] += 1
		self.log("iobox: {} connected".format(client.host))
		return True

	def Closed(self, client, why, now):
		# Its connection has ended by itself
		if client is self.client:
			self.End(client, why, now)
		elif client in self.refused:
			self.refused.remove(client)

	def End(self, client, why, now, reset=True):
		# The program has gone, or is sent away: everything low before anything else. Its connection is reset, so what
		# it had on the way is thrown away on both sides (not where the last line to it matters more: it has nothing
		# on the way that the board would still take)
		self.client = None
		if self.state == "up":
			self.MakeSafe(now)
		self.log("iobox: {} gone: {}".format(client.host, why))
		client.conn.Close(reset)

	def ClientBytes(self, client, data, now):
		if client is not self.client:
			self.RefusedBytes(client, data, now)
			return
		if self.Silent(client, now):
			return # too late: these bytes too
		client.heard = self.controller_heard = now
		self.camwatch_done, self.camstop_at = False, None
		*lines, client.part = (client.part + data).split(b"\n")
		if len(client.part) > LINE_MAX + 1:
			self.Tell(client, "err that line is too long", now)
			client.part = b""
		for raw in lines:
			self.ClientLine(client, raw.decode("latin-1").strip(), now)
			if client is not self.client:
				return

	def Silent(self, client, now):
		# Cut off, if it promised to say something all the time and hasn't. Also when its bytes come after such a
		# silence: they were held up on the way
		if not client.beats or now - client.heard <= self.watchdog_s:
			return False
		self.counts["cut_silent"] += 1
		self.End(client, "said nothing for {:.0f} ms, over its watchdog's {:.0f}".format(1e3 * (now - client.heard),
			1e3 * self.watchdog_s), now)
		return True

	def ClientLine(self, client, line, now):
		if not line:
			return
		words = line.split()
		if len(line) > LINE_MAX or not LINE.fullmatch(line):
			self.Tell(client, "err that isn't a command", now)
			return
		if line == "link release":
			self.Tell(client, "ok link release", now)
			self.End(client, "gave the board up", now, reset=False)
			return
		if words[0] == "iobox":
			self.Tell(client, "err the box knows no {!r}".format(line), now)
			return
		if words[0] == "hb":
			client.beats = True
		if self.state != "up":
			if words[0] == "id" and self.state == "busy":
				self.wanted_at = self.ask_at = now # it can have the board by its next try, if USB has gone quiet
			if words[0] != "hb":
				self.Tell(client, "err no board: {}".format(self.why), now)
			return
		if not self.safe:
			# Something may still be on: this program's heartbeats would keep it on, and one that comes back after a
			# failed link sends no alloff of its own (found by the review of pull request 858)
			if words[0] != "hb":
				client.held.append(line)
			return
		if client.told and words[0] == "id":
			self.Tell(client, "link 0 taken {}".format(self.setup_by), now)
		if words[0] not in QUERIES:
			client.told = False
			self.setup_by = client.host
			self.set_up.add(client.host)
		number = int(words[1]) if len(words) == 2 and re.fullmatch(r"\d{1,9}", words[1]) else None
		if words[0] == "watchdog" and number is not None and 50 <= number <= 10000:
			self.watchdog_s = number / 1000.0
		elif words[0] == "camwatch" and number is not None:
			self.camwatch_s = number / 1000.0
		self.Send(line, now, client)

	def RefusedBytes(self, client, data, now):
		# Not in charge: asked for the board (id), it gets it if it can have it now
		if client not in self.refused:
			return
		*lines, client.part = (client.part + data).split(b"\n")
		client.part = client.part[-LINE_MAX:]
		for i, raw in enumerate(lines):
			line = raw.decode("latin-1").strip()
			if line == "id" and self.Admit(client, now):
				self.refused.remove(client)
				part, client.part = client.part, b""
				self.ClientBytes(client, b"\n".join(lines[i:]) + b"\n" + part, now)
				return
			if line and line != "hb":
				self.Tell(client, "err busy {}".format(self.client.host if self.client is not None else "iobox"), now)

	# ------------------------------------------------------------- as time goes by

	def Tick(self, now):
		client = self.client
		if client is not None and not self.Silent(client, now) and now - client.said >= ALIVE_S:
			self.Tell(client, "iobox alive", now)
		for other in [c for c in self.refused if now - c.refused_at > REFUSED_S]:
			self.refused.remove(other)
			other.conn.Close(False)
		self.TickBoard(now)
		if self.camwatch_s > 0 and not self.camwatch_done and self.controller_heard is not None and \
				now - self.controller_heard > self.camwatch_s and self.state == "up" and \
				(self.camstop_at is None or now - self.camstop_at > ASK_S):
			# Until it is answered: the link to the board can fail just then
			self.log("iobox: no program has said anything for {:g} s: the cameras stop (camwatch)".format(self.camwatch_s))
			self.camstop_at = now
			self.Send("camstop", now)
		if now - self.status_at >= STATUS_S:
			self.status_at = now
			if self.beats and (now - self.beats_at >= BEATS_S or self.client is not None):
				self.log("iobox > hb x {}".format(self.beats))
				self.beats, self.beats_at = 0, now
			self.watch("iobox status " + strictjson.dumps(self.Status()))

	def TickBoard(self, now):
		if self.state != "up":
			if now >= self.ask_at:
				self.Ask(now)
			return
		while self.pending and now - self.pending[0][2] > ANSWER_S:
			_, _, asked, line = self.pending[0]
			if self.board_heard < asked:
				self.Down("it doesn't answer {!r}".format(line), now)
				return
			self.pending.popleft()
			self.Lost(line) # heard since: the board is there
		if not self.safe:
			if now - self.alloff_at > ASK_S:
				self.alloff_tries += 1
				if self.alloff_tries >= ALLOFF_TRIES:
					self.Down("it doesn't answer 'alloff'", now)
				else:
					self.AllOff(now)
			return
		if self.client is not None:
			return # its lines are all the board hears
		if now - self.check_at >= CHECK_S:
			self.check_at = now
			self.Send("time", now)
			if now - self.who_at >= WHO_S:
				self.who_at = now
				self.Send("link who", now)
		elif now - self.beat_at >= min(HEARTBEAT_S, self.watchdog_s / 3):
			self.Send("hb", now)

	def Status(self):
		return dict(board=self.state, why=self.why, version=self.version, board_us=self.board_us,
			client=self.client.host if self.client is not None else None, safe=self.safe, uart_dropped=self.uart_dropped,
			watchdog_ms=int(round(1e3 * self.watchdog_s)), camwatch_ms=int(round(1e3 * self.camwatch_s)), **self.counts)

	def Finish(self, now):
		# The daemon's own end: everything low, and the board given up, so that USB can have it at once
		if self.client is not None:
			self.End(self.client, "the daemon stops", now)
		if self.state == "up":
			self.board(b"\nalloff\nlink release\n")
			self.log("iobox > alloff, link release")


# ---------------------------------------------------------------- around it

class Log:
	"""The log's lines, written by a thread of its own: an SD card can hold a write up for seconds. One file a day."""

	def __init__(self, folder):
		self.folder = folder
		self.lines = queue.SimpleQueue()
		self.thread = threading.Thread(target=self.Run, name="iobox log", daemon=True)
		self.thread.start()

	def __call__(self, text):
		self.lines.put("{} {}\n".format(time.time_ns(), text))

	def Run(self):
		day, f, failed = None, None, None
		while True:
			lines = [self.lines.get()]
			while not self.lines.empty():
				lines.append(self.lines.get())
			ended = None in lines
			try:
				today = time.strftime("%Y-%m-%d")
				if today != day or f is None:
					if f is not None:
						f.close()
					os.makedirs(os.path.join(self.folder, today), exist_ok=True)
					f, day = open(os.path.join(self.folder, today, "iobox-d.log"), "a"), today
				f.write("".join(line for line in lines if line is not None))
				f.flush()
				failed = None
			except OSError as e: # a full or a broken disk: the board and the programs matter more. Said once
				if failed != str(e):
					failed = str(e)
					print("iobox-d: could not write the log: {}".format(e), file=sys.stderr, flush=True)
				f = None
			if ended:
				if f is not None:
					f.close()
				return

	def Close(self):
		self.lines.put(None)
		self.thread.join(5.0)


class Conn(asyncio.Protocol):
	"""A TCP connection: a program's (7400), or a listener's (7401)."""
	FULL = 1 << 20 # bytes waiting for it: it isn't reading

	def __init__(self, daemon, control):
		self.daemon, self.control = daemon, control
		self.client = self.transport = None

	def connection_made(self, transport):
		self.transport = transport
		sock = transport.get_extra_info("socket")
		SetOption(sock, socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
		if hasattr(socket, "TCP_USER_TIMEOUT"):
			# A computer that has gone without a word (its cable, its power): the connection ends after 5 s of nothing
			# acknowledged, for a program that sends no hb too
			SetOption(sock, socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, 5000)
		host = transport.get_extra_info("peername")[0]
		if self.daemon.allow and host not in self.daemon.allow:
			self.daemon.log("iobox: {} isn't allowed".format(host))
			transport.abort()
		elif self.control:
			self.client = self.daemon.hub.Opened(self, host, time.monotonic())
		else:
			self.daemon.watchers.add(self)

	def data_received(self, data):
		if self.client is not None:
			self.daemon.hub.ClientBytes(self.client, data, time.monotonic())

	def connection_lost(self, error):
		self.daemon.watchers.discard(self)
		if self.client is not None:
			self.daemon.hub.Closed(self.client, "its connection ended{}".format(": {}".format(error) if error else ""),
				time.monotonic())

	def Write(self, data):
		if self.transport.is_closing():
			return
		self.transport.write(data)
		if self.transport.get_write_buffer_size() > self.FULL:
			self.Close(True) # connection_lost tells the hub

	def Close(self, reset):
		if reset:
			SetOption(self.transport.get_extra_info("socket"), socket.SOL_SOCKET, socket.SO_LINGER, RESET_ON_CLOSE)
			self.transport.abort()
		else:
			self.transport.close()


class Uart:
	"""The board's serial port in the event loop: opened again each second if it fails (a USB-serial adapter pulled)."""

	def __init__(self, daemon, port, baud):
		self.daemon, self.port, self.baud = daemon, port, baud
		self.serial, self.waiting = None, b""

	def Open(self):
		import serial
		try:
			self.serial = serial.Serial(self.port, self.baud, timeout=0, write_timeout=0, exclusive=True)
			os.set_blocking(self.serial.fileno(), False)
		except (OSError, ValueError) as e: # (serial.SerialException is an OSError)
			self.Failed("could not open {}: {}".format(self.port, e))
			return
		self.daemon.loop.add_reader(self.serial.fileno(), self.Read)

	def Failed(self, why):
		self.Close()
		self.daemon.hub.Down(why, time.monotonic())
		self.daemon.loop.call_later(1.0, self.Open)

	def Close(self):
		if self.serial is not None:
			self.daemon.loop.remove_reader(self.serial.fileno())
			self.daemon.loop.remove_writer(self.serial.fileno())
			self.serial.close()
			self.serial, self.waiting = None, b""

	def Read(self):
		try:
			data = os.read(self.serial.fileno(), 65536)
		except BlockingIOError:
			return
		except OSError as e:
			data, why = b"", str(e)
		else:
			why = "it hung up"
		if data:
			self.daemon.hub.BoardBytes(data, time.monotonic())
		else:
			self.Failed("{} failed: {}".format(self.port, why))

	def Write(self, data=b""):
		if self.serial is None:
			return
		self.waiting += data
		try:
			self.waiting = self.waiting[os.write(self.serial.fileno(), self.waiting):]
		except BlockingIOError:
			pass
		except OSError as e:
			# Not from here: a write comes from the middle of the hub's work
			self.waiting = b""
			self.daemon.loop.call_soon(self.Failed, "{} failed: {}".format(self.port, e))
			return
		if self.waiting:
			self.daemon.loop.add_writer(self.serial.fileno(), self.Write)
		else:
			self.daemon.loop.remove_writer(self.serial.fileno())


class Daemon:

	def __init__(self, args):
		self.args = args
		self.allow = set(args.allow)
		self.watchers = set()
		self.log = Log(args.log_dir)

	def Watch(self, text):
		if self.watchers:
			data = "{} {}\n".format(time.time_ns(), text).encode("ascii")
			for conn in list(self.watchers):
				conn.Write(data)

	def Tick(self):
		self.loop.call_later(TICK_S, self.Tick) # first: an error below is said by asyncio, and the next tick comes
		self.hub.Tick(time.monotonic())

	async def Run(self):
		args = self.args
		self.loop = asyncio.get_running_loop()
		self.uart = Uart(self, args.uart, args.baud)
		self.hub = Hub(self.uart.Write, self.Watch, self.log, time.monotonic())
		stop = asyncio.Event()
		for sig in (signal.SIGTERM, signal.SIGINT):
			self.loop.add_signal_handler(sig, stop.set)
		self.uart.Open()
		control = await self.loop.create_server(lambda: Conn(self, True), args.host, args.port)
		watch = await self.loop.create_server(lambda: Conn(self, False), args.host, args.watch_port)
		ports = [s.sockets[0].getsockname()[1] for s in (control, watch)]
		print("iobox-d: the board on {}, control on port {}, listening on port {}, log in {}".format(args.uart, *ports,
			args.log_dir), flush=True)
		# Python's full garbage collections stop everything for tens of ms: what is here now is left out of them
		gc.collect()
		gc.freeze()
		self.Tick()
		await stop.wait()
		control.close()
		watch.close()
		self.hub.Finish(time.monotonic())
		await asyncio.sleep(0.05) # what the board was just told goes out
		self.uart.Close()
		self.log.Close()


def Main(argv=None):
	p = argparse.ArgumentParser(prog="iobox-d", description="The rig I/O box's daemon: owns the outputs board over the "
		"Raspberry Pi's UART and serves it to campy over the network (port: socket://<box>:{}).".format(PORT))
	p.add_argument("--uart", default="/dev/ttyAMA0", help="the UART the board's D0 and D1 are on")
	p.add_argument("--baud", type=int, default=UART_BAUD, help="its speed (default: the sketch's)")
	p.add_argument("--host", default="0.0.0.0", help="the address to listen on (default: all)")
	p.add_argument("--port", type=int, default=PORT, help="the control port")
	p.add_argument("--watch-port", type=int, default=WATCH_PORT, help="the listening-only port")
	p.add_argument("--allow", action="append", default=[], metavar="ADDRESS",
		help="only this computer may connect (its IP address; again for each one; default: any)")
	p.add_argument("--log-dir", required=True, help="the folder for the log, a folder a day")
	args = p.parse_args(argv)
	if sys.platform == "win32":
		p.error("iobox-d runs on the box's Raspberry Pi (or another computer with Linux or macOS), not on Windows")
	asyncio.run(Daemon(args).Run())
	return 0


if __name__ == "__main__":
	sys.exit(Main())
