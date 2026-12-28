"""tests/simboard.py: the simulated board the live tests run, and its log."""

import os, sys, threading, time

import pytest

from campy.trigger import outputs
from simboard import SimBoard

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal for the simulated board")


class StalledDisk:
	"""
	A file (path, a named pipe) that takes nothing until Resume(), as one on a disk that stalls: a pipe nobody reads,
	full before the board starts, so that the first write to it waits. got: what it took once it came back.
	"""

	def __init__(self, path):
		self.path = path
		os.mkfifo(str(path))
		self.reader = os.open(str(path), os.O_RDONLY | os.O_NONBLOCK) # first: a pipe opens for writing only with one
		self.writer = os.open(str(path), os.O_WRONLY | os.O_NONBLOCK) # kept, so the pipe never ends in between
		for size in (4096, 1): # pages, then bytes into the last page's room: full to the byte
			try:
				while True:
					os.write(self.writer, b"\0" * size)
			except BlockingIOError:
				pass
		os.set_blocking(self.reader, True)
		self.got = bytearray()
		self.thread = None

	def Resume(self):
		def Drain():
			while True:
				data = os.read(self.reader, 65536)
				if not data:
					return
				self.got += data
		self.thread = threading.Thread(target=Drain, daemon=True)
		self.thread.start()

	def Close(self):
		os.close(self.writer)
		if self.thread is not None:
			self.thread.join(10)
		os.close(self.reader)


def test_a_stalled_disk_under_the_board_s_log_holds_up_none_of_its_answers(tmp_path, outputs_sim):
	# The board answers while the disk its log goes to takes nothing, and the whole log is on the disk once that is
	# back. Straight to the disk, the simulator's one thread waits in its first write (sim.cpp, Waited): the board is
	# silent, and whatever talks to it takes it for gone. A real wait, not simulated time: it is a process that must
	# not stand still. 10 s an answer: a board held up never answers, a busy computer's does well within it
	import serial
	disk = StalledDisk(tmp_path / "sim.log")
	board = SimBoard(outputs_sim, disk.path)
	heard = b""
	try:
		with serial.Serial(board.port, outputs.BAUD, timeout=0.05) as port:
			asked = [("id", "ok campy_outputs {}".format(outputs.VERSION))] + [("time", "ok time ")] * 10
			for i, (command, answer) in enumerate(asked):
				want = heard.count(answer.encode()) + 1
				port.write(command.encode() + b"\n")
				deadline = time.monotonic() + 10
				while heard.count(answer.encode()) < want and time.monotonic() < deadline:
					heard += port.read(256)
				assert heard.count(answer.encode()) >= want, (i, command, heard[-300:])
	finally:
		disk.Resume()
		board.close()
		disk.Close()
	log = disk.got.lstrip(b"\0").decode()
	assert "ready campy_outputs" in log and log.count("ok time ") == 10, log[-2000:]


def test_the_log_read_so_far_is_all_the_board_wrote_and_the_file_the_same_once_closed(tmp_path, outputs_sim):
	path = tmp_path / "sim.log"
	with SimBoard(outputs_sim, path, "ready campy_outputs") as board:
		so_far = board.read_text()
		assert "ready campy_outputs" in so_far
	assert path.read_text().startswith(so_far) and path.read_text() == board.read_text()


def test_a_board_that_doesnt_start_is_said_with_its_log_kept(tmp_path):
	# Python asked to run a file named live: it ends at once, its complaint on stderr, where the board's log goes
	path = tmp_path / "sim.log"
	with pytest.raises(AssertionError, match="didn't start: .*can't open file"):
		SimBoard(sys.executable, path, "ready campy_outputs", timeout=30)
	assert "can't open file" in path.read_text()
