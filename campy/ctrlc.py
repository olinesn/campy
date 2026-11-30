"""
Ctrl-C that only marks the press, for a program's waiting loop.

Python's own Ctrl-C handler raises KeyboardInterrupt at whichever
instruction the main thread is on. From Python 3.13 that can be a loop's
jump back (JUMP_BACKWARD, where 3.13 checks for signals before jumping),
which the compiler leaves outside the try's range with no handler at all:
the KeyboardInterrupt then escapes the loop's `except KeyboardInterrupt`
and any finally around it, and the program ends with a traceback, without
what it does on Ctrl-C. Measured with a copy of the panel's loop: 170 of
300 Ctrl-Cs escaped on 3.13.9, none on 3.11 or 3.12 (olinesn/campy#598).

Catch sets a handler that only calls pressed(); the loop looks at what that
marked and ends as it did at the KeyboardInterrupt. pressed() may raise
KeyboardInterrupt itself where that is wanted (the panel, while it
records: campy-session's own Ctrl-C takes over there). Not set outside the
main thread, nor where Ctrl-C is ignored (SIG_IGN, as under the rig's lock)
or already handled by something else: the program's `except
KeyboardInterrupt` stays for those.
"""

import signal, threading


def Catch(pressed):
	"""Sets the handler (see above); returns what puts the one before it back."""
	if threading.current_thread() is not threading.main_thread() or \
			signal.getsignal(signal.SIGINT) is not signal.default_int_handler:
		return lambda: None
	previous = signal.signal(signal.SIGINT, lambda signum, frame: pressed())
	return lambda: signal.signal(signal.SIGINT, previous)
