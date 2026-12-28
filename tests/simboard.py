"""A sketch's simulated board (tests/arduino_sim/sim.cpp, `sim live`) in real time behind a pseudo-terminal, for the
tests that let campy open the other end as the board's serial port. Not on Windows."""

import os, subprocess, time


class SimBoard:
	"""
	exe, a sketch compiled by conftest's Compile, running as a serial device: port is what campy opens, proc the
	simulator's process. Its log (sim.cpp's header: every pin change, what it received and what it said) is
	read_text() so far, and the file log_path once the board is closed.

	ready: text the sketch says once it has started, waited for in the log. A fixed wait isn't one: the first start
	of a just-compiled simulator on a busy computer (4 tests at once) can take seconds, and a program that opens the
	port first gets no answer in time.
	"""

	def __init__(self, exe, log_path, ready=None, env=None, timeout=60):
		import tty
		self.log_path = log_path
		self.master, self.slave = os.openpty()
		tty.setraw(self.slave)
		self.port = os.ttyname(self.slave)
		with open(str(log_path), "wb") as log:
			self.proc = subprocess.Popen([exe, "live"], stdin=self.master, stdout=self.master, stderr=log, env=env)
		if ready is not None:
			deadline = time.monotonic() + timeout
			while self.proc.poll() is None and ready not in self.read_text() and time.monotonic() < deadline:
				time.sleep(0.01)
			if self.proc.poll() is not None or ready not in self.read_text():
				self.close()
				raise AssertionError("the simulated board didn't start: {}".format(self.read_text()[-2000:]))

	def read_text(self):
		with open(str(self.log_path)) as f:
			return f.read()

	def close(self):
		self.proc.terminate()
		self.proc.wait()
		os.close(self.slave)
		os.close(self.master)

	def __enter__(self):
		return self

	def __exit__(self, *exc):
		self.close()
