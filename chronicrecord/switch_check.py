"""
switch_check.py: the panel's Record switches checked with real hardware (the Pico, SpikeGLX, the cameras) on the
Dell Pro Max Slim FCS1250 that runs ChronicRecord sessions, by driving the panel's own page, one short session for
each case.

  python switch_check.py <check config.yaml> [--out <folder>] [--port 8790] [--cases all,photometry,probe,video]

The cases, each a session of the config's (first) length:

  all on          the defaults: camera pulses, the LEDs' flashes and the
                  receivers' readings in every bout, campy's frames = the
                  Pico's pulses, SpikeGLX records the probe and the OneBox
  photometry off  the bouts with no LED flash (chronic_control.py's LEDS=0),
                  the camera pulses as ever
  probe off       SpikeGLX records the OneBox alone (no imec files)
  video off       no camera folders and no camera pulse (CAMERA=0), the
                  flashes and readings in every bout all the same

For each it sets the switches on the page (every one the config offers on,
but the case's), starts the session with the last LED powers confirmed on the
page (zeros if none: they are only recorded), presses Start the Pico once the
page allows it, waits for the end, and reads the recording: its session.json
(which switches were on), the Pico's settings, its log's edges of both LEDs,
SpikeGLX's files, the camera folders and photometry_snapshots.py's readout. A
switch the config doesn't offer skips its case. Nothing is copied (the copy box is left empty), and the
panel is closed at the end; the config file is never changed.

The panel takes the rig's lock itself (panel.rig_lock), as for any panel
session. Run it from the rig's desktop (Remote Desktop), where SpikeGLX's
window can open: never over SSH. With an animal connected the LEDs would
flash into its fiber: run it with none.

Results: switch_check.json and switch_check.log in --out (default: the
folder of this script), one line per check, PASS or FAIL, and a summary.
Standard library only, with the campy that runs it (the panel and
photometry_snapshots.py).
"""

import argparse, glob, json, os, re, subprocess, sys, threading, time, urllib.error, urllib.request

CASES = {"all": ("all on", {}), "photometry": ("photometry off", {"photometry": False}),
	"probe": ("probe off", {"probe": False}), "video": ("video off", {"video": False})}


class Check:
	def __init__(self, out):
		self.out, self.results, self.log = out, [], open(os.path.join(out, "switch_check.log"), "a", encoding="utf-8")

	def Say(self, text):
		line = "{} {}".format(time.strftime("%I:%M:%S %p"), text)
		print(line, flush=True)
		self.log.write(line + "\n")
		self.log.flush()

	def Result(self, case, what, ok, detail=""):
		self.results.append({"case": case, "check": what, "ok": bool(ok), "detail": detail})
		self.Say("  {} {}: {}{}".format("PASS" if ok else "FAIL", case, what, " ({})".format(detail) if detail else ""))
		return ok


class Panel:
	"""campy-session panel, started here, and its page's actions (the key from its address)."""

	def __init__(self, config, port, say):
		self.say = say
		self.lines = []
		self.proc = subprocess.Popen([sys.executable, "-m", "campy.session", "panel", config, "--no-browser", "--port",
			str(port)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
		threading.Thread(target=self.Read, daemon=True).start()
		t0, said = time.monotonic(), 0
		while True:
			found = [m for m in (re.search(r"The panel: (http://\S+)", line) for line in list(self.lines)) if m]
			if found:
				self.url = found[0].group(1)
				return
			if self.proc.poll() is not None:
				raise SystemExit("The panel ended before it opened (another panel open? close it first):\n" +
					"".join(self.lines[-20:]))
			if time.monotonic() - t0 > 30 * (said + 1):
				said += 1
				self.say("waiting for the panel (it waits for the rig's lock): {:.0f} s".format(time.monotonic() - t0))
			time.sleep(0.2)

	def Read(self):
		for line in self.proc.stdout:
			self.lines.append(line)

	def Call(self, path, body=None, timeout=30):
		base, key = self.url.split("/?t=")
		request = urllib.request.Request("{}{}?t={}".format(base, path, key), data=None if body is None else
			json.dumps(body).encode(), method="GET" if body is None else "POST", headers={"Content-Type": "application/json"})
		try:
			with urllib.request.urlopen(request, timeout=timeout) as r:
				return r.status, json.loads(r.read() or b"{}")
		except urllib.error.HTTPError as e:
			return e.code, json.loads(e.read() or b"{}")

	def Status(self):
		return self.Call("/status.json")[1]

	def Wait(self, test, timeout, what, every=15):
		t0, last = time.monotonic(), time.monotonic()
		while time.monotonic() - t0 < timeout:
			status = self.Status()
			if test(status):
				return status
			if time.monotonic() - last >= every:
				last = time.monotonic()
				steps = {s["name"]: s["state"] for s in ((status.get("devices") or {}).get("steps") or [])}
				self.say("  waiting for {} ({:.0f} s): panel {}, {}".format(what, time.monotonic() - t0, status.get("state"),
					", ".join("{} {}".format(k, v) for k, v in steps.items()) or "no steps yet"))
			time.sleep(1.0)
		raise TimeoutError("{} didn't come within {:.0f} s".format(what, timeout))

	def Close(self):
		if self.proc.poll() is None:
			self.Call("/close", {"leave": True})
			try:
				self.proc.wait(timeout=60)
			except subprocess.TimeoutExpired:
				self.say("the panel didn't close by itself: close its window")


def Snapshots():
	"""photometry_snapshots, from the campy that runs this (its checkout's chronicrecord folder), else beside this file."""
	import campy
	for folder in (os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(campy.__file__))), "chronicrecord"),
			os.path.dirname(os.path.abspath(__file__))):
		if os.path.isfile(os.path.join(folder, "photometry_snapshots.py")):
			sys.path.insert(0, folder)
			import photometry_snapshots
			return photometry_snapshots
	raise SystemExit("photometry_snapshots.py not found in campy's chronicrecord folder.")


def Readout(snapshots, folder, video, out, case):
	# photometry_snapshots.py's rows, into its CSV in --out (not the recording's folder)
	args = [folder, "--csv", os.path.join(out, "photometry_snapshots_{}.csv".format(case.replace(" ", "_")))]
	if video:
		args += ["--campy", folder]
	return snapshots.Main(args)


def PicoLeds(folder):
	"""Each LED's ON and OFF edges in the Pico's own log (chronic_control.py's timestamps.txt in the recording's pico
	folder), {"blue ON": n, "blue OFF": n, "yellow ON": n, "yellow OFF": n}; None without a log. Both LEDs: the OneBox
	readout stops at the first LED line that has no flash, so with the LEDs off it sees only the blue one."""
	logs = glob.glob(os.path.join(folder, "pico", "*", "timestamps.txt"))
	if not logs:
		return None
	edges = {"{} {}".format(c, e): 0 for c in ("blue", "yellow") for e in ("ON", "OFF")}
	for path in logs:
		with open(path, encoding="utf-8", errors="replace") as f:
			for line in f:
				m = re.search(r"Output [CD] \((Blue|Yellow) LED\): (ON|OFF)\b", line)
				if m:
					edges["{} {}".format(m.group(1).lower(), m.group(2))] += 1
	return edges


def CheckRecording(check, case, wanted, status, out, snapshots):
	"""The ended session's files against what the case should give."""
	launcher = status.get("launcher") or {}
	folder = launcher.get("folder")
	if not folder or not os.path.isdir(folder):
		return check.Result(case, "the recording's folder", False, str(folder))
	check.Say("  recording: {}".format(folder))
	clean = (status.get("launcher") or {}).get("clean") or {}
	check.Result(case, "ended cleanly", launcher.get("state") == "done" and clean.get("clean"), "{} {}".format(
		launcher.get("state"), clean.get("why") or ""))
	try:
		with open(os.path.join(folder, "session.json"), encoding="utf-8") as f:
			fields = (json.load(f).get("experiment") or {}).get("fields") or {}
	except (OSError, ValueError) as e:
		fields = {"error": str(e)}
	check.Result(case, "session.json says which switches were on", fields.get("switches") == wanted,
		"{} (wanted {})".format(fields.get("switches"), wanted))
	video, photometry, probe = (wanted.get(k, True) for k in ("video", "photometry", "probe"))
	settings = (((launcher.get("devices") or {}).get("settings") or {}).get("settings")) or {}
	check.Result(case, "the Pico ran CAMERA={} LEDS={}".format(int(video), int(photometry)),
		int(settings.get("CAMERA", 1)) == int(video) and int(settings.get("LEDS", 1)) == int(photometry),
		"CAMERA={} LEDS={}".format(settings.get("CAMERA", 1), settings.get("LEDS", 1)))
	bouts = ((launcher.get("devices") or {}).get("plan") or {}).get("bouts")
	edges = PicoLeds(folder)
	want = bouts if photometry else 0
	check.Result(case, "the Pico's log: {}".format("each LED on and off once a bout" if photometry else
		"no LED edge"), edges is not None and bouts is not None and all(edges[k] == want for k in edges),
		"none read: no pico\\*\\timestamps.txt" if edges is None else ", ".join("{} {}".format(k, v) for k, v in
		sorted(edges.items())) + " (wanted {} each)".format(want))
	sglx = os.path.join(folder, "spikeglx")
	obx = glob.glob(os.path.join(sglx, "**", "*.obx0.obx.bin"), recursive=True)
	imec = glob.glob(os.path.join(sglx, "**", "*.imec*.bin"), recursive=True)
	check.Result(case, "SpikeGLX: a OneBox file for the gate check and each bout", bouts is not None and
		len(obx) == bouts + 1, "{} OneBox files, {} bouts planned".format(len(obx), bouts))
	check.Result(case, "SpikeGLX: probe files {}".format("present" if probe else "none"), bool(imec) == probe,
		"{} imec files".format(len(imec)))
	cams = [d for d in glob.glob(os.path.join(folder, "Camera*")) if os.path.isfile(os.path.join(d, "metadata.csv"))]
	check.Result(case, "camera folders {}".format("present" if video else "none"), bool(cams) == video,
		"{} camera folders".format(len(cams)))
	try:
		rows = Readout(snapshots, folder, video, out, case)
	except (SystemExit, Exception) as e:
		return check.Result(case, "photometry_snapshots.py read it", False, str(e))
	read = [r for r in rows if "video" in r]
	check.Result(case, "photometry_snapshots.py: every bout found", bouts is not None and len(read) == bouts,
		"{} bouts read, {} planned".format(len(read), bouts))
	for r in read:
		n = r.get("bout")
		pulses = r.get("camera_pulses") or 0
		check.Result(case, "bout {}: camera pulses {}".format(n, "present" if video else "none"),
			(pulses > 0) == video and r.get("video") == ("on" if video else "off"), "{} pulses".format(pulses))
		if photometry:
			ok = isinstance(r.get("green_V"), float) and isinstance(r.get("red_V"), float)
			check.Result(case, "bout {}: both flashes read (green_V, red_V)".format(n), ok, "green {} V, red {} V{}".format(
				r.get("green_V"), r.get("red_V"), "; " + r["note"] if r.get("note") else ""))
		else:
			check.Result(case, "bout {}: no LED flash".format(n), "not one flash" in str(r.get("note", "")) and
				"green_V" not in r, str(r.get("note", "")))
		if video:
			frames = {k: v for k, v in r.items() if re.match(r"Camera\w*_frames$", k)}
			check.Result(case, "bout {}: each camera's frames = the Pico's pulses".format(n), bool(frames) and
				all(v == pulses for v in frames.values()), ", ".join("{} {}".format(k[:-7], v) for k, v in frames.items()))
	return True


def RunCase(check, panel, key, out, snapshots):
	case, off = CASES[key]
	status = panel.Status()
	offered = [w["name"] for w in status.get("switches") or []]
	missing = [k for k in off if k not in offered]
	if missing:
		check.Result(case, "the config offers the {} switch".format(", ".join(missing)), False, "offered: {}".format(
			", ".join(offered) or "none"))
		return
	check.Say("{}: switches {}".format(case, ", ".join("{} {}".format(k, "off" if k in off else "on") for k in offered)))
	for name in offered:
		code, said = panel.Call("/switch", {"name": name, "on": name not in off})
		if code != 200:
			check.Result(case, "switch {} set".format(name), False, said.get("error", code))
			return
	status = panel.Status()
	blocks = [c["text"] for c in status.get("checks") or [] if c["level"] == "block"]
	if blocks:
		check.Result(case, "the page's checks allow a start", False, "; ".join(blocks))
		return
	wanted = {name: name not in off for name in offered}
	if not wanted.get("video", True) and "live" in wanted:
		wanted["live"] = False # no live tracking without video (the panel's Effective)
	body = {"experiment": "switch check: " + case, "length": status.get("length"), "copy_to": "", "copy_delete": False}
	leds = status.get("led_power")
	if leds:
		last = {l["led"]: l for l in ((leds.get("last") or {}).get("leds") or [])}
		body["led_power"] = [{"led": n, "driver_mA": (last.get(n) or {}).get("driver_mA", 0),
			"fiber_tip_uW": (last.get(n) or {}).get("fiber_tip_uW", 0)} for n in leds["leds"]]
	code, said = panel.Call("/start", body)
	if code != 200:
		check.Result(case, "the session started", False, said.get("error", code))
		return
	check.Say("  started; waiting for the Pico's button")
	status = panel.Wait(lambda s: s.get("state") == "recording" and s.get("devices") and
		s["devices"].get("can_start_pico") is None, 300, "the page to allow Start the Pico")
	folder = (status.get("launcher") or {}).get("folder") # this session's: the page shows the last one's until then
	code, said = panel.Call("/pico-start", {})
	if code != 200:
		check.Result(case, "the Pico started", False, said.get("error", code))
		panel.Call("/stop", {"mode": "now"})
	seconds = float(status.get("length") or 0)
	check.Say("  the Pico started; the session takes about {:.0f} s".format(seconds))
	status = panel.Wait(lambda s: s.get("state") == "ready" and s.get("launcher") and s["launcher"].get("folder") ==
		folder and s["launcher"].get("state") in ("done", "failed", "stopped"), seconds + 600, "the session's end")
	CheckRecording(check, case, wanted, status, out, snapshots)


def Main(argv=None):
	p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
	p.add_argument("config", help="the check config (a short length; chronicrecord/switch_check.yaml)")
	p.add_argument("--out", default=os.path.dirname(os.path.abspath(__file__)), help="where the results go")
	p.add_argument("--port", type=int, default=8790)
	p.add_argument("--cases", default="all,photometry,probe,video")
	args = p.parse_args(argv)
	os.makedirs(args.out, exist_ok=True)
	check = Check(args.out)
	snapshots = Snapshots()
	cases = [c.strip() for c in args.cases.split(",") if c.strip()]
	for c in cases:
		if c not in CASES:
			raise SystemExit("No case {!r} (cases: {}).".format(c, ", ".join(CASES)))
	check.Say("switch check: {} with {}".format(", ".join(CASES[c][0] for c in cases), args.config))
	panel = Panel(args.config, args.port, check.Say)
	check.Say("panel open: {}".format(panel.url.split("?")[0]))
	try:
		for c in cases:
			try:
				RunCase(check, panel, c, args.out, snapshots)
			except TimeoutError as e:
				check.Result(CASES[c][0], "the session", False, str(e))
				panel.Call("/stop", {"mode": "now"})
				panel.Wait(lambda s: s.get("state") == "ready", 300, "the stop")
	finally:
		panel.Close()
	failed = [r for r in check.results if not r["ok"]]
	with open(os.path.join(args.out, "switch_check.json"), "w", encoding="utf-8") as f:
		json.dump({"config": args.config, "cases": cases, "results": check.results, "failed": len(failed)}, f, indent=1)
	check.Say("{} checks, {} failed{}".format(len(check.results), len(failed), "" if not failed else ": " + "; ".join(
		"{} / {}".format(r["case"], r["check"]) for r in failed)))
	return 1 if failed else 0


if __name__ == "__main__":
	sys.exit(Main())
