"""A sketch's simulated board (tests/arduino_sim/sim.cpp, `sim live`) in real time behind a pseudo-terminal, for the
tests that let campy open the other end as the board's serial port. Not on Windows."""

import os, re, select, socket, subprocess, sys, threading, time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# A live test through each way to a board: its USB port, and a rig I/O box's daemon and the network
VIA = pytest.mark.parametrize("via", ["usb", "iobox"])


def through(via, tmp_path):
	# SimBoard's iobox for a test marked VIA
	return tmp_path / "iobox" if via == "iobox" else None


class SimBoard:
	"""
	exe, a sketch compiled by conftest's Compile, running as a serial device: port is what campy opens, proc the
	simulator's process. Its log (sim.cpp's header: every pin change, what it received and what it said) is
	read_text() so far, and the file log_path once the board is closed.

	Not straight to the file: the simulator writes its log from the one thread that runs the sketch, so while a write
	waits, the board stands still, and the program at the other end of the port, whose time runs on, hears nothing. A
	real board has no log. A disk that stalled for 7.5 s broke the serial link of another project's test on this
	simulator that way (rig-bench, 19 December 2026), and waits of about 45 ms made its pulses late. So the log comes
	through a pipe, which a thread here reads into memory. A test run that is killed leaves no log file.

	small_pipe: the log through a socket that holds little, for a test of the simulator itself: with reading cleared,
	nothing takes the log and the simulator's writes to it soon wait, as they would on a stalled disk.

	uart: the board has its second link too, the UART on D0 and D1 (campy_outputs 6): uart_port is its other end.

	iobox: a folder: the board is a rig I/O box's. Its daemon (campy/iobox/daemon.py) runs beside it with its log in
	that folder, on the UART, and port is the box's address on the network (socket://...), for a program to open in
	place of the serial port; usb_port is still the board's own.

	ready: text the sketch says once it has started, waited for in the log. A fixed wait isn't one: the first start
	of a just-compiled simulator on a busy computer (4 tests at once) can take seconds, and a program that opens the
	port first gets no answer in time.
	"""

	def __init__(self, exe, log_path, ready=None, env=None, timeout=60, small_pipe=False, uart=False, iobox=None):
		import tty
		self.log_path = log_path
		self.master, self.slave = os.openpty()
		tty.setraw(self.slave)
		self.port = self.usb_port = os.ttyname(self.slave)
		self.uart, self.box = (), None
		if uart or iobox is not None:
			self.uart = os.openpty() # master, slave
			tty.setraw(self.uart[1])
			self.uart_port = os.ttyname(self.uart[1])
			env = dict(os.environ if env is None else env, SIM_UART_FD=str(self.uart[0]))
		if small_pipe:
			ours, theirs = socket.socketpair()
			theirs.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1024)
			ours.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
			self.log, write_end = ours.detach(), theirs.detach()
		else:
			self.log, write_end = os.pipe()
		os.set_blocking(self.log, False)
		try:
			self.proc = subprocess.Popen([exe, "live"], stdin=self.master, stdout=self.master, stderr=write_end, env=env,
				pass_fds=self.uart[:1])
		finally:
			os.close(write_end) # the simulator's copy only: its exit ends the log
		self.data, self.ended = bytearray(), False
		self.lock = threading.Lock()
		self.reading = threading.Event()
		self.reading.set()
		self.reader = threading.Thread(target=self.Read, daemon=True)
		self.reader.start()
		if ready is not None:
			deadline = time.monotonic() + timeout
			while self.proc.poll() is None and ready not in self.read_text() and time.monotonic() < deadline:
				time.sleep(0.01)
			if self.proc.poll() is not None or ready not in self.read_text():
				self.close()
				raise AssertionError("the simulated board didn't start: {}".format(self.read_text()[-2000:]))
		if iobox is not None:
			try:
				self.box = IoBox(self.uart_port, iobox, timeout)
			except BaseException:
				self.close()
				raise
			self.port = self.box.port

	def Take(self):
		# What waits in the pipe, into data. False once the simulator has ended and all of it is taken
		with self.lock:
			while self.reading.is_set() and not self.ended:
				try:
					data = os.read(self.log, 65536)
				except BlockingIOError:
					break
				self.data += data
				self.ended = not data
			return not self.ended

	def Read(self):
		waiting = select.poll()
		waiting.register(self.log, select.POLLIN)
		while True:
			self.reading.wait()
			waiting.poll()
			if not self.Take():
				return

	def read_text(self):
		# All the simulator has written by now, as the file would have it, not only what the thread got to
		self.Take()
		with self.lock:
			return self.data.decode()

	def close(self):
		if self.box is not None:
			self.box.close()
		self.proc.terminate()
		self.proc.wait()
		self.reading.set()
		self.reader.join()
		os.close(self.log)
		with open(str(self.log_path), "wb") as f:
			f.write(self.data)
		for fd in (self.slave, self.master, *self.uart):
			os.close(fd)

	def __enter__(self):
		return self

	def __exit__(self, *exc):
		self.close()


class IoBox:
	"""
	A rig I/O box's daemon (iobox-d) as a process of its own, on a simulated board's UART: port is its control address,
	watch_port the listening-only one. Returned once it has the board and has made it safe, or its log says until.
	"""

	def __init__(self, uart_port, folder, timeout=60, until=" ok alloff"):
		self.folder = str(folder)
		# 115200: a pseudo-terminal has no speed, and macOS refuses to set the real one on it
		self.proc = subprocess.Popen([sys.executable, "-m", "campy.iobox.daemon", "--uart", uart_port, "--baud", "115200",
			"--host", "127.0.0.1", "--port", "0", "--watch-port", "0", "--log-dir", self.folder], stdout=subprocess.PIPE,
			text=True, env=dict(os.environ, PYTHONPATH=os.pathsep.join([ROOT, os.environ.get("PYTHONPATH", "")])))
		said = self.proc.stdout.readline()
		ports = re.search(r"control on port (\d+), listening on port (\d+)", said)
		assert ports, "iobox-d didn't start: {!r}".format(said)
		self.address = ("127.0.0.1", int(ports.group(1)))
		self.watch_address = ("127.0.0.1", int(ports.group(2)))
		self.port = "socket://{}:{}".format(*self.address)
		deadline = time.monotonic() + timeout
		while until not in self.read_text():
			assert self.proc.poll() is None and time.monotonic() < deadline, self.read_text()[-2000:]
			time.sleep(0.01)

	def read_text(self):
		# Its log so far (a folder a day: past midnight, two)
		text = ""
		for day in sorted(os.listdir(self.folder)) if os.path.isdir(self.folder) else ():
			with open(os.path.join(self.folder, day, "iobox-d.log")) as f:
				text += f.read()
		return text

	def close(self):
		self.proc.terminate()
		self.proc.wait(10)
		self.proc.stdout.close()
