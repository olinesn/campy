"""
A stand-in for Avisoft's RECORDER USGH (tests/test_avisoft.py): rec_usgh.py /CFG=<name> /DIR=<folder> /AUT writes
<folder>/ch1/<name>_<n>.wav, 16-bit mono at 25 kHz, a piece every 0.1 s, until it is asked to close (SIGTERM, or
SIGBREAK/Ctrl-Break on Windows), then finishes the file and exits 0. What it does is chosen by the configuration's
name: "silent" writes nothing; "quits" exits 3 at once; "dies" exits 4 after 1 s of audio; "crashes" exits 4 once
<folder>/crash is there (when a test says, not after a time a busy computer may outlast), having written nothing
with "silent" too; "stubborn" ignores the request to close; "hangs" writes nothing (neither its .wav file nor its ring
buffer) while <folder>/hang is there, and runs on; "windowed" has a real window on Windows, and WM_CLOSE to it asks it to
close (tests/fake_recorder/realwindow.py). With its ring buffer on (the configuration's [Ring] flags=1, read
from the copy campy puts in <folder>), it also writes <folder>/ring.wav as RECORDER does (tests/fake_recorder/ringwav.py),
a 1 s ring, and leaves it there.
"""

import os, re, signal, sys, time, wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))) # run as a program of its own (runpy) too
from ringwav import RingWriter # noqa: E402 (after its folder is on the path)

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
ring = None
try:
	with open(os.path.join(folder, name), errors="replace") as f:
		if out is not None and re.search(r"(?ms)^\[Ring\][^\[]*^flags=1\s*$", f.read()):
			ring = RingWriter(os.path.join(folder, "ring.wav"), 25000, 1, 25000)
except OSError:
	pass
window = None
if "windowed" in name and sys.platform == "win32":
	from realwindow import Window
	window = Window("Avisoft-RECORDER USGH")
t0 = time.monotonic()
while not asked:
	if window is not None and window.Asked() and "stubborn" not in name:
		break
	if out is not None and not ("hangs" in name and os.path.exists(os.path.join(folder, "hang"))):
		out.writeframes(b"\x01\x00" * 2500) # 0.1 s; bit 0 high, as an unwired digital input reads
		raw.flush()
		if ring is not None:
			ring.Write(b"\x01\x00" * 2500)
	if "dies" in name and time.monotonic() - t0 > 1 or "crashes" in name and os.path.exists(os.path.join(folder,
		"crash")):
		if out is not None: # "silentcrashes": a RECORDER that writes nothing, then crashes
			out.close()
			raw.close()
		sys.exit(4)
	time.sleep(0.1)
if out is not None:
	out.close()
	raw.close()
sys.exit(0)
