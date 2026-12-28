"""
A stand-in for SpikeGLX's SDK module (sglx_pkg.sglx, SpikeGLX-CPP-SDK), for
campy's tests (tests/test_devices.py): the c_sglx_* calls campy/spikeglx.py
makes, answered from a JSON file (the environment's FAKE_SGLX_STATE), which
the tests read and change. Its SpikeGLX:

  open        answers on its command server (else connect fails)
  validated   its settings verified (else getParams fails "never validated"
              until selectDevices)
  trigMode    "2": TTL
  devices     the devices it last verified ("(20,1,1)(20,obx)": a probe and a
              OneBox in slot 20), which getProbeAddrs and getOneBoxAddrs give
              and selectDevices sets; no_addrs: those two calls fail (an SDK
              without them); stuck: selectDevices leaves devices as they are
  running     a run started (startRun), its OneBox stream at 30,303 samples a
              second from then; dir, run: its data folder and run name
  preroll_s   a run's samples counted from this many seconds before its
              startRun (default 0): with 3.5, campy's Start finds the trigger's
              margin plus 2 s of samples at once instead of waiting 3 s for them
              (tests/test_devices.py, where only the start's own test waits)
  no_stream   its run goes, but its OneBox's stream never comes: its rate and
              its samples fail with SpikeGLX's own error, as once on a rig
              (docs/chronicrecord-run-book.html)
  stop_s      a run goes on this long after stopRun has answered (default 0):
              SpikeGLX answers first, then stops the run (its CmdServer.cpp)
  enabled     recording enabled; the tests' stand-in Pico writes a .bin file
              into dir at each rise of the gate while it is
  ap_npy      a probe's AP samples (.npy, int16 [samples, channels]), for
              campy/ephyslive.py: its stream (js 2, ip 0) at 30,000 samples
              a second from the run's start, the file over and over. Like
              SpikeGLX's, fetch keeps the last BUFFER_S seconds of it
              (FILTERED_BUFFER_S of the filtered band, js -2), and fails a
              read that starts before them with too_late's error (default
              SpikeGLX's own) rather than give the oldest it still has;
              gives_oldest: answers such a read from the oldest sample it
              still has instead (a fetch that starts later than asked, as
              this stand-in once did), for both streams
  refuses_ahead  fetch fails a read that starts at or past the newest sample
              (none has come yet), for both streams, instead of answering it
              with no samples (default false). It models a SpikeGLX that says
              "nothing yet" with an error; by its source (CmdServer.cpp's
              fetch, AIQ.cpp's getNSampsFromCt) the real one gives no samples
  t_run       when the run's first sample came; null in a run (running true):
              still starting, its count 0 and each fetch without samples, as
              SpikeGLX's is while it sets its probes up
  camera      the OneBox's camera pulses (js 1: XA0-11, XD0, SY0, at 30,303 a
              second), on XD0's bit "bit": {"fps": 60, "bit": 2, "bouts":
              [[start s from the run's start, pulses], ...]}, each pulse 3 ms
              from the sample at or after its time; fetch keeps its last
              BUFFER_S seconds and fails an older read as the probe's does;
              mapSample: the same moment on another stream, both counted from
              the run's start

Its clock (Now: a run's start, and so its sample counts) is the
computer's, unless a test puts a simulated one in its place
(tests/test_ephyslive.py), so that a busy computer can't put a reader
behind.
"""

import ctypes, json, os, time

import numpy as np

RATE = 30303.0
IMEC_RATE = 30000.0
UV = 0.62 / 8192 / 80 # volts per count: a Neuropixels 2.0 probe's
BUFFER_S = 4.0 # SpikeGLX keeps a stream's last 8 s (2 s at the least, on a computer short of memory)
FILTERED_BUFFER_S = 0.5 # and its filtered AP band's (js -2) last 0.5 s, unless set longer (its IM Setup tab)
DEFAULT = {"open": True, "validated": True, "trigMode": "2", "running": False, "enabled": False, "dir": "", "run": "",
	"no_stream": False, "stop_s": 0, "t_stop": None,
	"t_run": None, "calls": [], "devices": "(20,1,1)(20,obx)", "no_addrs": False, "stuck": False, "preroll_s": 0,
	"too_late": "FETCH: Too late.", "gives_oldest": False, "refuses_ahead": False}


def Now():
	return time.time()


def Path():
	return os.environ["FAKE_SGLX_STATE"]


def Load():
	try:
		with open(Path()) as f:
			return dict(DEFAULT, **json.load(f))
	except (OSError, ValueError):
		return dict(DEFAULT)


def Save(state):
	with open(Path() + ".tmp", "w") as f:
		json.dump(state, f)
	os.replace(Path() + ".tmp", Path())


def Call(name, **changes):
	state = Load()
	state["calls"].append(name)
	state.update(changes)
	Save(state)
	return state


class Handle:
	error = b""


def Set(ref, value):
	ref._obj.value = value


def c_sglx_createHandle():
	return Handle()


def c_sglx_destroyHandle(h):
	pass


def c_sglx_connect(h, host, port):
	if not Load()["open"]:
		h.error = b"connection refused"
		return False
	return True


def c_sglx_close(h):
	pass


def c_sglx_getError(h):
	return h.error


def c_sglx_isRunning(ref, h):
	state = Load()
	if state["t_stop"] is not None and Now() >= state["t_stop"]: # stopRun's, stop_s ago
		state.update(running=False, enabled=False, t_stop=None)
		Save(state)
	Set(ref, state["running"])
	return True


def c_sglx_isSaving(ref, h):
	Set(ref, False)
	return True


def c_sglx_getDataDir(ref, h, i):
	Set(ref, Load()["dir"].encode())
	return True


def c_sglx_getParams(ref, h):
	state = Load()
	if not state["validated"]:
		h.error = b"getParams: parameters never validated"
		return False
	h.params = ["trigMode={}".format(state["trigMode"]), "trgTTLStream=obx0", "trgTTLBit=0", "trgTTLMarginS=1",
		"trgTTLMode=1"]
	Set(ref, len(h.params))
	return True


def c_sglx_getstr(ref, h, i):
	return h.params[i].encode()


def c_sglx_selectDevices(h, devices, verify):
	stuck = Load()["stuck"]
	Call("selectDevices " + devices.decode(), validated=True, **({} if stuck else {"devices": devices.decode()}))
	return True


def Entries():
	import re
	return [e.split(",") for e in re.findall(r"\(([^()]*)\)", Load()["devices"])]


def c_sglx_getProbeAddrs(ref, h):
	if Load()["no_addrs"]:
		h.error = b"getProbeAddrs: unknown command"
		return False
	probes = [e for e in Entries() if len(e) == 3]
	Set(ref, ("".join("({},{})".format(i, ",".join(e)) for i, e in enumerate(probes)) or "()").encode())
	return True


def c_sglx_getOneBoxAddrs(ref, h):
	if Load()["no_addrs"]:
		h.error = b"getOneBoxAddrs: unknown command"
		return False
	boxes = [e for e in Entries() if len(e) == 2 and e[1] == "obx"]
	Set(ref, ("".join("({},{})".format(i, e[0]) for i, e in enumerate(boxes)) or "()").encode())
	return True


def c_sglx_setDataDir(h, i, folder):
	Call("setDataDir", dir=folder.decode())
	return True


def c_sglx_setRunName(h, name):
	Call("setRunName", run=name.decode())
	return True


def c_sglx_getRunName(ref, h):
	Set(ref, Load()["run"].encode())
	return True


def c_sglx_startRun(h, name):
	if Load()["running"]:
		h.error = b"sglx_startRun: ERROR STARTRUN: Already running; stop previous run before starting another."
		return False
	Call("startRun", running=True, t_run=Now() - Load()["preroll_s"], enabled=False)
	return True


def Rate(js):
	return IMEC_RATE if abs(js) == 2 else RATE


def NoStream(h, call):
	if Load()["no_stream"]:
		h.error = "sglx_{}: ERROR {}: obx stream not enabled.".format(call, call.upper()).encode()
		return True
	return False


def c_sglx_getStreamSampleRate(h, js, ip):
	if NoStream(h, "getStreamSampleRate"):
		return 0.0
	return Rate(js) if Load()["running"] else 0.0


def c_sglx_getStreamSampleCount(h, js, ip):
	if NoStream(h, "getStreamSampleCount"):
		return 0
	state = Load()
	return int(Rate(js) * (Now() - state["t_run"])) if state["running"] and state["t_run"] else 0


def Ap(h):
	if getattr(h, "ap", None) is None:
		h.ap = np.load(Load()["ap_npy"], mmap_mode="r")
	return h.ap


def c_sglx_getStreamAcqChans(ref, h, js, ip):
	h.ints = [Ap(h).shape[1], 0, 1] if abs(js) == 2 else [12, 1, 1]
	Set(ref, len(h.ints))
	return True


def c_sglx_getint(h, i):
	return h.ints[i]


def c_sglx_getStreamI16ToVolts(ref, h, js, ip, chan):
	Set(ref, UV)
	return True


def c_sglx_getGeomMap(ref, h, ip):
	n = Ap(h).shape[1]
	h.params = ["head_partNumber=NP2000", "head_numShanks=1", "head_shankPitch=0", "head_shankWidth=70"]
	for i in range(n):
		h.params += ["ch{}_s=0".format(i), "ch{}_x={}".format(i, 27 + 32 * (i % 2)), "ch{}_z={}".format(i, 15 * (i // 2)),
			"ch{}_u=1".format(i)]
	h.params.sort() # as SpikeGLX gives them: in ascending alphanumeric order
	Set(ref, len(h.params))
	return True


def CameraWord(state, samples):
	"""XD0 at these OneBox samples: the camera bit high for 3 ms from each pulse's first sample."""
	cam = state.get("camera") or {}
	word = np.zeros(len(samples), np.int16)
	fps, bit = float(cam.get("fps", 60)), int(cam.get("bit", 2))
	for start, n in cam.get("bouts", []):
		rises = np.ceil((start + np.arange(int(n)) / fps) * RATE).astype(np.int64)
		k = np.searchsorted(rises, samples, side="right") - 1
		on = (k >= 0) & (samples - rises[np.maximum(k, 0)] < int(0.003 * RATE))
		word[on] |= 1 << bit
	return word


def c_sglx_mapSample(h, dst_js, dst_ip, src_sample, src_js, src_ip):
	return int(round(src_sample * Rate(dst_js) / Rate(src_js)))


def c_sglx_fetch(data_ref, n_ref, h, js, ip, start, max_samps, channels, n_cs, downsample):
	state = Load()
	state["calls"].append("fetch")
	Save(state)
	if not state["running"]:
		h.error = b"fetch: not running"
		return 0
	count = c_sglx_getStreamSampleCount(h, js, ip)
	oldest = count - int((FILTERED_BUFFER_S if js == -2 else BUFFER_S) * Rate(js))
	if int(start) < oldest: # gone
		if not state["gives_oldest"]:
			h.error = "sglx_fetch: ERROR {}".format(state["too_late"]).encode() # SpikeGLX's server's error, as its SDK says it
			return 0
		start = oldest
	start = int(start)
	end = min(count, start + max_samps)
	if end <= start:
		if state["refuses_ahead"]:
			h.error = b"sglx_fetch: ERROR FETCH: No samples yet." # this stand-in's words, not SpikeGLX's
			return 0
		Set(n_ref, 0)
		return start
	samples = np.arange(start, end)
	if abs(js) == 1: # the OneBox: its XD0 (channel 12) alone
		cols = [CameraWord(state, samples) if c == 12 else np.zeros(len(samples), np.int16) for c in channels[:n_cs]]
		h.block = np.ascontiguousarray(np.stack(cols, axis=1), np.int16).ravel()
	else:
		ap = Ap(h)
		h.block = np.ascontiguousarray(ap[samples % len(ap)][:, list(channels[:n_cs])], np.int16).ravel()
	data_ref._obj.contents = ctypes.c_short.from_buffer(h.block)
	Set(n_ref, len(h.block))
	return start


def c_sglx_setRecordingEnable(h, enable):
	Call("setRecordingEnable", enabled=bool(enable))
	return True


def c_sglx_stopRun(h):
	stop_s = Load()["stop_s"]
	Call("stopRun", **(dict(t_stop=Now() + stop_s) if stop_s else dict(running=False, enabled=False)))
	return True
