"""
A connection to an outputs board through its box: port "socket://<box>:7400" (campy/iobox/daemon.py is at the other end).

SocketLink is what campy/trigger/outputs.py's Board needs of a serial port: read, write, in_waiting, close. Board opens
one by itself when its port starts with "socket://", so campy-box and campy-rules both take such a port. The board's
own protocol goes over it unchanged.

Not pyserial's own socket port (serial_for_url), for two reasons: it says at most 1 byte is waiting, so a line would be
read a byte at a time, and it never notices a cable that was pulled. TCP takes small writes for minutes with nobody at
the other end, and delivers them all once the cable is back: a pulse asked for during the cut would open a valve then.
So here:

- The box says something at least every 100 ms ("iobox alive" when the board is quiet; those lines are taken out). A
  read that finds nothing, with nothing heard for SILENT_S before it, fails: the link is down, and Board opens it again
  (relink). Judged only by such a read: a program that was held up itself finds what the box said waiting for it.
- It closes with a reset, always, a killed program's connection too: the system then throws away what was written and
  not yet delivered, instead of delivering it later.

Nothing here imports more than the standard library.
"""

import select, socket, struct, sys, time, urllib.parse

SCHEME = "socket://"
PORT = 7400
CONNECT_S = 1.0
SILENT_S = 0.5
ALIVE = b"iobox alive"
READ_BYTES = 65536
# SO_LINGER on, 0 s: closing resets the connection. Two ints, but two shorts on Windows
RESET_ON_CLOSE = struct.pack("hh" if sys.platform == "win32" else "ii", 1, 0)


class LinkError(OSError):
	pass


def SetOption(sock, level, option, value):
	# A connection the other end has reset by now takes no options on macOS (EINVAL). That it is gone is said by its
	# next read or write, not here
	try:
		sock.setsockopt(level, option, value)
	except OSError:
		pass


def IsSocket(port):
	return str(port or "").startswith(SCHEME)


def Address(url):
	"""(host, port) of "socket://<host>[:<port>]"; ValueError, saying what it should be, if it isn't one."""
	parts = urllib.parse.urlsplit(str(url))
	try:
		port = parts.port
	except ValueError:
		port = -1
	if parts.scheme != "socket" or not parts.hostname or port == -1 or parts.path not in ("", "/") or parts.query:
		raise ValueError("{!r} is not a box's address: socket://<name or IP address>:{}".format(url, PORT))
	return parts.hostname, port or PORT


class SocketLink:

	def __init__(self, url, timeout=0.005, connect_s=CONNECT_S, silent_s=SILENT_S):
		self.timeout, self.silent_s = timeout, silent_s
		self.sock = socket.create_connection(Address(url), timeout=connect_s)
		# Small commands go out at once: Nagle's algorithm would hold one until the last one is acknowledged (40 ms or more)
		SetOption(self.sock, socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
		SetOption(self.sock, socket.SOL_SOCKET, socket.SO_LINGER, RESET_ON_CLOSE)
		self.sock.settimeout(silent_s) # for writes; reads look first (Look)
		self.heard = time.monotonic()
		self.lines = b"" # whole lines, for the reader
		self.part = b"" # the start of one that hasn't all come

	def Look(self, wait_s):
		# What has come, waiting up to wait_s for something, into lines
		began = time.monotonic()
		if self.sock is None:
			raise LinkError("the connection to the box is closed")
		if not select.select([self.sock], [], [], wait_s)[0]:
			# By when the look began: held up during it, the next one finds what came meanwhile
			if began - self.heard > self.silent_s:
				self.close()
				raise LinkError("nothing heard from the box for {:.1f} s".format(began - self.heard))
			return
		try:
			data = self.sock.recv(READ_BYTES)
		except OSError as e:
			self.close()
			raise LinkError("the connection to the box broke: {}".format(e))
		if not data:
			self.close()
			raise LinkError("the box closed the connection")
		self.heard = time.monotonic()
		whole, end, self.part = (self.part + data).rpartition(b"\n")
		if end:
			self.lines += b"".join(line + b"\n" for line in whole.split(b"\n") if line.strip() != ALIVE)

	@property
	def in_waiting(self):
		if not self.lines:
			self.Look(0)
		return len(self.lines)

	def read(self, size=1):
		# Up to size bytes, as a serial port's read, but only of whole lines, and with what there is after timeout s
		if not self.lines:
			self.Look(self.timeout)
		data, self.lines = self.lines[:size], self.lines[size:]
		return data

	def write(self, data):
		sock = self.sock
		if sock is None:
			raise LinkError("the connection to the box is closed")
		try:
			sock.sendall(data)
		except OSError as e: # (a timeout too: nothing has left for so long that the system holds no more)
			self.close()
			raise LinkError("could not write to the box: {}".format(e))
		return len(data)

	def close(self):
		sock, self.sock = self.sock, None
		if sock is not None:
			sock.close()
