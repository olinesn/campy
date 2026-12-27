"""
A stand-in for Avisoft's RECORDER USGH (tests/test_avisoft.py): rec_usgh.py /CFG=<name> /DIR=<folder> /AUT writes
<folder>/ch1/<name>_<n>.wav, 16-bit mono at 25 kHz, a piece every 0.1 s, until it is asked to close (SIGTERM, or
SIGBREAK/Ctrl-Break on Windows), then finishes the file and exits 0. As RECORDER does, it writes the file's header only
then (Wav): killed, it leaves 44 zeros there. What it does is chosen by the configuration's
name: "twomics" writes <folder>/ch2/ too; "splits" goes on in a second file after 0.5 s, the first one finished;
"silent" writes nothing; "quits" exits 3 at once; "dies" exits 4 after 1 s of audio; "crashes" exits 4 once
<folder>/crash is there (when a test says, not after a time a busy computer may outlast), having written nothing
with "silent" too; "stubborn" ignores the request to close; "hangs" writes nothing (neither its .wav file nor its ring
buffer) while <folder>/hang is there, and runs on; "windowed" has a real window on Windows, and WM_CLOSE to it asks it to
close (tests/fake_recorder/realwindow.py). With its ring buffer on (the configuration's [Ring] flags=1, read
from the copy campy puts in <folder>), it also writes <folder>/ring.wav as RECORDER does (tests/fake_recorder/ringwav.py),
a 1 s ring, and leaves it there.
"""

import os, re, signal, struct, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))) # run as a program of its own (runpy) too
from ringwav import RingWriter # noqa: E402 (after its folder is on the path)

RATE = 25000


class Wav:
	"""A .wav file as RECORDER USGH 4.4.2.36 writes one (a Dell Pro Tower Plus, 26 December 2026): 44 zeros, then the
	samples; Close adds RECORDER's own chunks, TIME and bext (958 bytes), and only then writes the header over the zeros.
	RECORDER lets nobody else open the file meanwhile: here, elsewhere than on Windows, it is locked (flock), which only
	a program that asks for a lock sees (avisoft.OpenAlone), so that the tests can still look at it."""

	def __init__(self, path):
		os.makedirs(os.path.dirname(path), exist_ok=True)
		self.f, self.bytes = open(path, "wb", buffering=0), 0
		if sys.platform != "win32":
			import fcntl
			fcntl.flock(self.f, fcntl.LOCK_EX)
		self.f.write(bytes(44))

	def Write(self, raw):
		self.f.write(raw)
		self.bytes += len(raw)

	def Close(self):
		self.f.write(b"TIME" + struct.pack("<I", 84) + bytes(84) + b"bext" + struct.pack("<I", 858) + bytes(858))
		length = self.f.tell()
		self.f.seek(0)
		self.f.write(b"RIFF" + struct.pack("<I", length - 8) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, RATE, 2 * RATE,
			2, 16) + b"data" + struct.pack("<I", self.bytes))
		self.f.close()


def Files(n):
	return [Wav(os.path.join(folder, ch, "{}_{:05d}.wav".format(os.path.splitext(name)[0], n))) for ch in (("ch1", "ch2") if
		"twomics" in name else ("ch1",))]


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
	out = Files(1)
ring, split = None, False
try:
	with open(os.path.join(folder, name), errors="replace") as f:
		if out is not None and re.search(r"(?ms)^\[Ring\][^\[]*^flags=1\s*$", f.read()):
			ring = RingWriter(os.path.join(folder, "ring.wav"), RATE, len(out), RATE)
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
		for wav in out:
			wav.Write(b"\x01\x00" * 2500) # 0.1 s; bit 0 high, as an unwired digital input reads
		if ring is not None:
			ring.Write(b"\x01\x00" * 2500 * len(out))
		if "splits" in name and not split and out[0].bytes >= RATE: # 0.5 s
			for wav in out:
				wav.Close()
			out, split = Files(2), True
	if "dies" in name and time.monotonic() - t0 > 1 or "crashes" in name and os.path.exists(os.path.join(folder,
		"crash")):
		if out is not None: # "silentcrashes": a RECORDER that writes nothing, then crashes
			for wav in out:
				wav.Close()
		sys.exit(4)
	time.sleep(0.1)
if out is not None:
	for wav in out:
		wav.Close()
sys.exit(0)
