"""A sketch's simulated board (tests/arduino_sim/sim.cpp, `sim live`) in real time behind a pseudo-terminal, for the
tests that let campy open the other end as the board's serial port. Not on Windows."""

import os, select, socket, subprocess, threading, time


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

	ready: text the sketch says once it has started, waited for in the log. A fixed wait isn't one: the first start
	of a just-compiled simulator on a busy computer (4 tests at once) can take seconds, and a program that opens the
	port first gets no answer in time.
	"""

	def __init__(self, exe, log_path, ready=None, env=None, timeout=60, small_pipe=False):
		import tty
		self.log_path = log_path
		self.master, self.slave = os.openpty()
		tty.setraw(self.slave)
		self.port = os.ttyname(self.slave)
		if small_pipe:
			ours, theirs = socket.socketpair()
			theirs.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1024)
			ours.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
			self.log, write_end = ours.detach(), theirs.detach()
		else:
			self.log, write_end = os.pipe()
		os.set_blocking(self.log, False)
		try:
			self.proc = subprocess.Popen([exe, "live"], stdin=self.master, stdout=self.master, stderr=write_end, env=env)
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
		self.proc.terminate()
		self.proc.wait()
		self.reading.set()
		self.reader.join()
		os.close(self.log)
		with open(str(self.log_path), "wb") as f:
			f.write(self.data)
		os.close(self.slave)
		os.close(self.master)

	def __enter__(self):
		return self

	def __exit__(self, *exc):
		self.close()
