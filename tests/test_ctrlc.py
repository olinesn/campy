"""
campy/ctrlc.py: Ctrl-C that only marks the press, for campy-watch's and
campy-ephys serve's waiting loops. Python's own KeyboardInterrupt could
escape their `except KeyboardInterrupt` on Python 3.13+, at a loop's jump
back that no handler covers.
"""

import signal
import threading

import pytest

from campy import ctrlc


@pytest.fixture
def python_ctrl_c():
	# Python's own Ctrl-C handler, as in a program started from a console, whatever the test runner's process has
	previous = signal.signal(signal.SIGINT, signal.default_int_handler)
	yield
	signal.signal(signal.SIGINT, previous)


def test_ctrl_c_is_only_marked_and_the_handler_put_back(python_ctrl_c):
	before = signal.getsignal(signal.SIGINT)
	pressed = []
	release = ctrlc.Catch(lambda: pressed.append(True))
	try:
		signal.raise_signal(signal.SIGINT) # raises nothing
		signal.raise_signal(signal.SIGINT)
		assert pressed == [True, True]
	finally:
		release()
	assert signal.getsignal(signal.SIGINT) is before


def test_ignored_ctrl_c_stays_ignored():
	# As under the rig's lock (IgnoreCtrlC), or a program started with SIGINT ignored
	previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
	try:
		release = ctrlc.Catch(lambda: None)
		assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN
		release()
		assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN
	finally:
		signal.signal(signal.SIGINT, previous)


def test_someone_elses_handler_is_kept():
	def theirs(signum, frame):
		pass
	previous = signal.signal(signal.SIGINT, theirs)
	try:
		release = ctrlc.Catch(lambda: None)
		assert signal.getsignal(signal.SIGINT) is theirs
		release()
		assert signal.getsignal(signal.SIGINT) is theirs
	finally:
		signal.signal(signal.SIGINT, previous)


def test_not_set_outside_the_main_thread(python_ctrl_c):
	# signal.signal works only in the main thread: Catch then sets nothing, and the program's except stays
	got = []
	thread = threading.Thread(target=lambda: got.append(ctrlc.Catch(lambda: None)))
	thread.start()
	thread.join(5)
	assert len(got) == 1 and signal.getsignal(signal.SIGINT) is signal.default_int_handler
	got[0]() # puts nothing back
	assert signal.getsignal(signal.SIGINT) is signal.default_int_handler
