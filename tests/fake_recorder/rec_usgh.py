"""
A stand-in for Avisoft's RECORDER USGH (tests/test_avisoft.py): rec_usgh.py /CFG=<name> /DIR=<folder> /AUT writes
<folder>/ch1/<name>_<n>.wav, 16-bit mono at 25 kHz, a piece every 0.1 s, until it is asked to close (SIGTERM, or
SIGBREAK/Ctrl-Break on Windows), then finishes the file and exits 0. What it does is chosen by the configuration's
name: "silent" writes nothing; "quits" exits 3 at once; "dies" exits 4 after 1 s of audio; "stubborn" ignores the
request to close.
"""

import os, signal, sys, time, wave

args = dict(a[1:].split("=", 1) if "=" in a else (a[1:], "") for a in sys.argv[1:])
name, folder = args.get("CFG", ""), args.get("DIR", ".")
if "quits" in name:
	sys.exit(3)
asked = []
for sig in ("SIGTERM", "SIGBREAK", "SIGINT"):
	if hasattr(signal, sig):
		signal.signal(getattr(signal, sig), lambda *_: None if "stubborn" in name else asked.append(1))
out = None
if "silent" not in name and "AUT" in args:
	os.makedirs(os.path.join(folder, "ch1"), exist_ok=True)
	raw = open(os.path.join(folder, "ch1", os.path.splitext(name)[0] + "_00001.wav"), "wb")
	out = wave.open(raw, "wb")
	out.setnchannels(1)
	out.setsampwidth(2)
	out.setframerate(25000)
t0 = time.monotonic()
while not asked:
	if out is not None:
		out.writeframes(b"\x01\x00" * 2500) # 0.1 s; bit 0 high, as an unwired digital input reads
		raw.flush()
	if "dies" in name and time.monotonic() - t0 > 1:
		out.close()
		raw.close()
		sys.exit(4)
	time.sleep(0.1)
if out is not None:
	out.close()
	raw.close()
sys.exit(0)
