"""
campy-session panel: a recording run from a page in the browser.

  campy-session panel <config>.yaml [--key value ...] [--port 8765] [--no-browser]
  campy-session panel <folder of configs> [--key value ...] [--port 8765] [--no-browser]

It opens a page (http://127.0.0.1:<port>/?t=<key>) where the recording is
started (the Start button, the only way: never on its own), watched and
stopped, as campy-session run would run it (campy/session.py): the same
programs, the same folder and logs, the same steps after it. One recording
after another, each into a folder of its own, until the panel is closed
(Ctrl-C in its console when nothing records).

One panel for every experiment on a rig: opened with a folder of configs
(the rig's one desktop icon, campy-session shortcut <folder>), the page
starts with an Experiment list: the configs starred on it (the favourites;
before any star, those with a panel.title), each by its panel.title or
its file's name. "Show all configs" lists every config in the folder
(*.yaml, *.yml), with why one can't be used, a star to add or remove it,
and Use. Picking one, while nothing records (nor an earlier panel's
recording, nor a Pico or SpikeGLX left running), loads it as if the panel
had been opened with it: the cameras, the models, the Pico's lengths and
bout settings, the checks (each config's bout settings and model pick are
remembered apart, as before). The favourites and the last pick are kept for
each folder in ~/.campy/status/panel-types.json, so the next panel opens on
the experiment the last one was left on. The rig's lock (panel.rig_lock) is
held when any config in the folder asks for it.

What the page shows, once a second:

- before the start: the switches, one for each part of the experiment the
  page can turn off for a recording (Switches; Video, with a Pico and
  SpikeGLX and no box: no cameras, the Pico's bouts and SpikeGLX alone
  (session.py's NoVideo); Live tracking, with a live:
  section; Photometry, with a Pico and panel.led_power: its bouts without
  the LEDs, and no LED power asked for; Probe, with SpikeGLX's devices a
  probe and a OneBox: the OneBox alone, and no Live ephys card), each remembered for the config's next panel and kept in the
  recording's session.json (sessionFields.switches); the experiment's
  fields (experiment, animal IDs, notes, for session.json); whether the
  recording starts only if every camera is ready (requireAllCameras: the
  config's, for the next recording as the page says); with live
  tracking (a live: section, not switched off), the number of
  animals to track (AnimalCount): campy-live's --animals, the 3D identities
  0 ... n-1, and its --max-instances unless live.args gives one (one more
  with 3D: session.MaxInstancesFor), for this
  panel's recordings only, kept in each one's session.json
  (sessionFields.liveAnimals) and its live: section, and remembered for the
  config's next panel; with trained models (live: model: sleap), the model
  picker: the centroid and instance models campy-live tracks with, from the
  config's pair, panel.model_sets and the folders in panel.models, each with its
  settings and score (campy/livemodels.py), for this panel's recordings only
  (the config is never changed); and the checks: what stops a start (campy-live's
  environment not found or not the same campy, another campy-session
  running) apart from what only warns (disk space). The recording's length
  is the config's recTimeInSec. With a Pico, the length is the page's choice,
  and the disk check is what that length's plan needs (SpikeGLX while the
  gate is open, and the videos: an estimate) against the free space: a
  length that doesn't fit stops the start, unless a confirm on the page
  passes over it.
- while it records: elapsed and planned time; each camera's frames/s,
  frames and health, from the cameras' rings with campy-live-view's own
  checks (campy/livehealth.py: NO FRAMES, behind, LOST, GAP, LATE, frames
  ahead or behind), and their dropped frames and write queue from
  campy-acquire's watch (~/.campy/status/recording.json, when there); a
  grey thumbnail of each camera, once a second; disk space and the time left
  at the rate it fills (with a Pico, what the rest of its plan needs); campy-live's 3D (animals with good 3D in the last
  second) from its results feed; the warnings (the alerts' logs in the
  recording's folder, campy-session's problems); bookmarks, written into the
  recording's bookmarks.csv as campy-live-view writes them; each program's
  state, and a button to open the view again.
- after it: each post-step's progress (campy/post.py).
- Aim cameras: while nothing records (nor an earlier panel's recording,
  nor a Pico or SpikeGLX left running), with video on and cameras in the
  config, the page's button starts campy-aim (campy/aim.py) with the
  config in use and the panel's own --key value options: its window opens
  on this computer's screen, to aim, focus and set the gains. It uses the
  cameras as a recording does, so Start (and picking another experiment,
  or closing the panel) waits until its window is closed, and a second
  press never starts a second one; the page's Close campy-aim closes it
  as its window's close button does (its stop file: the cameras closed in
  order). Under the rig's lock (panel.rig_lock)
  it runs inside the panel's lock job, as a recording does. Once it ends,
  the page shows its exit code and, when it failed, why (its "Not opened:
  ..." lines and its last line); its output is in
  ~/.campy/logs/campy-aim-<time>.log, and in the panel's console.
- with SpikeGLX in the config: the Live ephys card, shown on request, the
  probe read live from SpikeGLX, read-only (EphysView, campy/ephyslive.py,
  in a process of its own).
- copies: with a folder in the page's "Copy each recording to" box, each
  recording is copied into it once it and its post-steps have ended, in the
  background, one at a time, while the next records (campy/copyqueue.py; the
  config's own post copy step is off in the panel, the box takes its place and
  starts from its copy.to). Each copy is read back and checked byte for byte;
  with the page's "Delete each recording from this computer once its copy is
  checked" ticked (off by default, or the config's copy.delete_after_verify),
  a recording whose every file is the same in the copy is then deleted here,
  unless a program has a file in it open or it changed after the check.
  Closing the panel waits for copies still running, unless the page leaves
  them.

The page is served from this computer only (127.0.0.1): over Remote
Desktop, open it in the rig's browser; from another computer, through an SSH
tunnel (ssh -L 8765:127.0.0.1:8765 <rig>). Every request needs the key in
the page's address, so no other program on the computer can press Start
or Stop, and must be addressed to this computer (Host 127.0.0.1, localhost
or [::1]; a POST's Origin the same), so a web page that has learnt the key
still can't. Closing the page stops nothing; it can be opened again at any
time, from the address in the console, or by starting the panel again (the
desktop icon): a panel already open writes its address into
~/.campy/status/panel.json (readable by its user only), and a second one
that finds it answering opens that page in the browser and ends.

One tab of the page, however often the panel is closed and opened again
(the page's Close, Ctrl-C, rig_desktop.ps1 closing it for a rig job, a
crash, a restart with the browser bringing its tabs back):
- a panel that starts opens a tab only when no tab on screen has asked for
  its page within TAB_WAIT_S (OpenTab): a tab left open asks again once a
  second while its panel is gone, and comes back as this panel's page. A
  second launch always opens one (the page may be behind other windows);
- the page's tabs in the browser find each other, and all but one give way:
  each closes itself (a script may close a tab whose history holds one page,
  as the ones the panel opens do) or says the panel is open in another tab
  (campy/panelpage.py's TABS). The one kept: the one whose panel answers,
  then the one on screen, then the newest;
- a tab whose panel is gone, or doesn't know its key, looks for it on the
  ports either side of its own, since the panel takes the next free port when
  its own is taken, and moves there (its sign: /tab.png, an image TAB_SIGN in
  size). A tab of a panel with another key (--new-key) gives way to that
  panel's tab;
- the page's Close closes its tab too; where the browser won't let it, the
  tab says the panel is closed and shows the next panel once it is open.

While nothing records, the page also says when a newer campy has been
released (campy/update.py's Watch): GitHub is asked once a day, in a thread
of its own, never during a recording, and sent nothing about this computer.
Its Install button (update.FromPage) puts that version in a folder of its own,
next to the one in use, tries it, and says what using it will change. Use it
now then closes the panel and hands over to an installer (campy/updater.py):
its own page takes this one's place in the open tab, with the steps, how far
it is and Stop, and opens the panel again. The version number at the top right
lists every version on this computer, and switches to any of them the same way.

Only the standard library and numpy (campy's recording environment): the
page is one file of HTML and JavaScript (campy/panelpage.py), no build step.
"""

import argparse, collections, http.server, json, os, platform, re, secrets, shutil, signal, socket, struct, subprocess, \
	sys, threading, time, webbrowser, zlib
from datetime import datetime
from urllib.parse import parse_qs, urlparse

import numpy as np

from campy import boardcoverage, bookmarks, calibrationstore, children, clock, copyqueue, ctrlc, devices, endsummary, livefeed, livehealth, livemodels, \
	liveresults, pico, session, stopfile, strictjson, update, updater
from campy.panelpage import PORTS, TAB_SIGN # the ports the panel may take, and the size of its sign (/tab.png)

PORT = 8765
TAB_WAIT_S = 3.0 # a panel that starts opens a tab unless one on screen asks for its page within this long (Tabs)
TAB_ON_SCREEN_S = 2.5 # a tab on screen asks once a second: one that asked this recently still shows the panel
THUMB_WIDTH = 192 # px, each camera's thumbnail
SAMPLE_S = 0.25 # how often the rings' slots are read (campy-live-view: about 20 times a second)
THUMB_S = 1.0 # and a frame of each camera, for its thumbnail
LOST_AFTER_S = 2.0 # one camera's feed ended this long while the others' have not: CAMERA LOST (campy-live-view's)
STATUS_FRESH_S = 20 # recording.json older than this is not the recording's now
WARN_FRACTION = 0.8 # the disk check warns when a length needs more than this share of the free space (as the launch
# check's, campy/preflight.py)
DRIVE_FRESH_S = 10 # a copy destination's drive is measured at most this often (a network share can be slow to answer)
EPHYS_IDLE_S = 30 # campy-ephys serve ends when the page hasn't asked for this long (its tab closed)
EPHYS_START_S = 60 # and has this long to say its port
# campy-ephys serve's math library (OpenBLAS, MKL, Accelerate) at one thread. Its matrix products are small: left at
# its default, it spread one probe over 3.5 cores and its matcher ran slower (busy 77% of the time, against 50% and
# 0.9 cores with one thread), and with 3 probes at once their matchers fell 2 s behind and left pieces unmatched; with
# one thread each, 8 probes kept up (Dell Pro Max Slim FCS1250, 18 November 2026, docs/live-ephys.md)
EPHYS_MATH_THREADS = {"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
	"VECLIB_MAXIMUM_THREADS": "1", "NUMEXPR_NUM_THREADS": "1"}
DiskUsage = shutil.disk_usage # (tests replace it: drives of made-up sizes)
AIM_OPEN = "campy-aim is open (Aim cameras): it uses the cameras, so close it first (Close campy-aim, or its window)."
AIM_CLOSE_S = 10 # the panel closing: campy-aim has this long to close its cameras before it is ended


def Mount(path):
	"""
	The drive path is on: its nearest existing folder, walked up to its
	mount point ("D:\\" on Windows, a UNC share's root, "/" or "/mnt/data"
	elsewhere). None when no part of it exists.
	"""
	where = os.path.abspath(os.path.expanduser(str(path)))
	while not os.path.isdir(where):
		parent = os.path.dirname(where)
		if parent == where:
			return None
		where = parent
	while not os.path.ismount(where):
		parent = os.path.dirname(where)
		if parent == where:
			break
		where = parent
	return where


def DriveName(mount, path=os.path):
	# What the page calls a drive: "C:", "\\\\server\\share", "/mnt/data" (path: ntpath, in a test on another system)
	drive, rest = path.splitdrive(mount)
	if drive and not rest.strip("\\/"):
		return drive
	return mount.rstrip("\\/") or mount


def Drive(path):
	"""
	The drive path is on, for the page's disk tile: {name, mount, total_gb,
	used_gb, free_gb}, or None (not there, or not answering). Used is all
	but the free space (on Linux the root's reserve too), so the pie's
	slices add up to the drive.
	"""
	mount = Mount(path)
	if mount is None:
		return None
	try:
		usage = DiskUsage(mount)
	except OSError:
		return None
	return {"name": DriveName(mount), "mount": mount, "total_gb": round(usage.total / 1e9, 1),
		"used_gb": round((usage.total - usage.free) / 1e9, 1), "free_gb": round(usage.free / 1e9, 1)}


LED_REMEMBER = "panel-led-power.json" # the page's last LED powers, for each config


def LedPowerFile():
	return os.path.join(session.StatusDir(), LED_REMEMBER)


def LedRemembered(path, config):
	"""The LED powers last confirmed at a Start with this config: {leds: [{led, driver_mA, fiber_tip_uW}], at}, or None."""
	try:
		with open(path) as f:
			got = strictjson.load(f).get(pico.ConfigKey(config))
		return got if isinstance(got, dict) and isinstance(got.get("leds"), list) else None
	except (OSError, ValueError, AttributeError):
		return None


def LedRemember(path, config, power):
	try:
		with open(path) as f:
			everything = strictjson.load(f)
		if not isinstance(everything, dict):
			everything = {}
	except (OSError, ValueError):
		everything = {}
	everything[pico.ConfigKey(config)] = power
	try:
		os.makedirs(os.path.dirname(path), exist_ok=True)
		session.WriteJson(path, everything)
	except OSError:
		pass


def LedPower(names, given):
	"""
	The LED powers the page sends at Start, checked against the config's
	panel.led_power names: ({leds: [{led, driver_mA, fiber_tip_uW}],
	at, measured}, None), or (None, why not). Every LED needs both
	numbers, 0 or more (0: that LED is off).
	"""
	by = {str(g.get("led")): g for g in given if isinstance(g, dict)} if isinstance(given, list) else {}
	leds = []
	for name in names:
		g = by.get(name)
		if g is None:
			return None, "LED power: the page asks for each LED's driver current and its power at the fiber tip at " \
				"Start; {} has none.".format(name)
		values = []
		for key, what in (("driver_mA", "driver current (mA)"), ("fiber_tip_uW", "power at the fiber tip (µW)")):
			try:
				v = float(str(g.get(key)).strip())
			except (TypeError, ValueError):
				return None, "LED power: {}'s {} is not a number.".format(name, what)
			if not v >= 0 or v == float("inf"):
				return None, "LED power: {}'s {} must be 0 or more.".format(name, what)
			values.append(int(v) if v == int(v) else v)
		leds.append({"led": name, "driver_mA": values[0], "fiber_tip_uW": values[1]})
	return {"leds": leds, "at": datetime.now().astimezone().isoformat(timespec="seconds"),
		"measured": "at the fiber tip, before the animal was connected (confirmed on the panel's page at Start)"}, None


ANIMALS_REMEMBER = "panel-animals.json" # the page's last animal count started, for each config


def AnimalsFile():
	return os.path.join(session.StatusDir(), ANIMALS_REMEMBER)


def AnimalsRemembered(path, config):
	"""The animal count last started with this config, or None."""
	try:
		with open(path) as f:
			got = strictjson.load(f).get(pico.ConfigKey(config))
		n = got.get("animals") if isinstance(got, dict) else None
		return n if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= session.MOST_ANIMALS else None
	except (OSError, ValueError, AttributeError):
		return None


def AnimalsRemember(path, config, n):
	try:
		with open(path) as f:
			everything = strictjson.load(f)
		if not isinstance(everything, dict):
			everything = {}
	except (OSError, ValueError):
		everything = {}
	everything[pico.ConfigKey(config)] = {"animals": n, "at": datetime.now().astimezone().isoformat(timespec="seconds")}
	try:
		os.makedirs(os.path.dirname(path), exist_ok=True)
		session.WriteJson(path, everything)
	except OSError:
		pass


SWITCHES_REMEMBER = "panel-switches.json" # the page's switches at the last Start, for each config


def SwitchesFile():
	return os.path.join(session.StatusDir(), SWITCHES_REMEMBER)


def SwitchesRemembered(path, config):
	"""The switches at the last Start with this config: {name: on}, or {}."""
	try:
		with open(path) as f:
			got = strictjson.load(f).get(pico.ConfigKey(config))
		return {k: v for k, v in got.items() if k in session.SWITCHES and isinstance(v, bool)} \
			if isinstance(got, dict) else {}
	except (OSError, ValueError, AttributeError):
		return {}


def SwitchesRemember(path, config, switches):
	try:
		with open(path) as f:
			everything = strictjson.load(f)
		if not isinstance(everything, dict):
			everything = {}
	except (OSError, ValueError):
		everything = {}
	everything[pico.ConfigKey(config)] = dict(switches)
	try:
		os.makedirs(os.path.dirname(path), exist_ok=True)
		session.WriteJson(path, everything)
	except OSError:
		pass


def Switches(config):
	"""The switches this config offers, each on: {name: True}, in session.SWITCHES' order. Video: a Pico's bouts and
	SpikeGLX, which record without the cameras, and no operant box (its task starts on the camera pulses); Live tracking:
	a live: section; Photometry: a Pico's bouts with panel.led_power (the LEDs whose power the page asks for); Probe:
	SpikeGLX's devices a probe and a OneBox."""
	from campy import spikeglx as sglxmod
	pico_set = (config.pico or {}).get("set") or {}
	sglx = getattr(config, "spikeglx", None)
	offered = {"video": config.pico is not None and sglx is not None and not pico_set.get("CAMERA_ONLY") and
		getattr(config, "box", None) is None,
		"live": config.live is not None,
		"probe": sglx is not None and sglxmod.OneBoxOnly(str(sglx.get("devices") or "")) is not None,
		"photometry": config.pico is not None and bool(config.panel.get("led_power")) and not pico_set.get("CAMERA_ONLY")}
	return {name: True for name in session.SWITCHES if offered.get(name)}


def AnimalCount(value):
	"""
	The page's number of animals to track: (n, None), n a whole number from 1
	to session.MOST_ANIMALS, or (None, why not). "3" and 3.0 are 3; "2.5",
	"", 0 and true are not.
	"""
	if isinstance(value, bool):
		value = None
	try:
		f = float(str(value).strip())
	except (TypeError, ValueError):
		f = None
	if f is None or f != f or f in (float("inf"), float("-inf")) or f != int(f):
		return None, "Animals to track: {!r} is not a whole number.".format(value if value is not None else "")
	n = int(f)
	if not 1 <= n <= session.MOST_ANIMALS:
		return None, "Animals to track: {} is not from 1 to {}.".format(n, session.MOST_ANIMALS)
	return n, None


def SameDrive(a, b):
	return os.path.normcase(a["mount"]) == os.path.normcase(b["mount"])


def Remote(to):
	# [user@]host:/path, for rsync (post.RsyncAddress): no drive of this computer's to measure
	from campy import post
	return post.RsyncAddress(to)


LOCAL_NAMES = ("127.0.0.1", "localhost", "[::1]")


def LocalName(host):
	# A Host header (name[:port]) that names this computer, or none (not from a browser): not a name a web page made
	# point to 127.0.0.1 (DNS rebinding)
	if not host:
		return True
	name = host.strip().lower()
	name = name[:name.find("]") + 1] if name.startswith("[") else name.split(":")[0]
	return name in LOCAL_NAMES


def LocalOrigin(origin):
	# A request's Origin: none (not from a web page), or this computer's own page
	if origin is None:
		return True
	url = urlparse(origin)
	return url.scheme == "http" and LocalName(url.netloc)


def PanelFile():
	# The panel that is open: {pid, url, config, started}, so a second launch opens its page
	return os.path.join(session.CampyFolder(), "status", "panel.json")


def KeyFile():
	# The page's key, kept from one panel to the next (PanelKey)
	return os.path.join(session.CampyFolder(), "status", "panel-key.json")


def PanelKey(new=False):
	"""
	The key every request of the page carries (?t=...). Kept in KeyFile, readable by its owner only, and used again by
	the next panel: a tab the browser restores, or kept open across a panel's restart, is the page again instead of
	a dead one. It still keeps out other users of the computer and other sites (Refused). A new key: new=True
	(campy-session panel --new-key), no file or a damaged one, or, on Linux and macOS, a file others can read.
	"""
	path = KeyFile()
	if not new:
		try:
			private = sys.platform == "win32" or (os.stat(path).st_mode & 0o077) == 0 # Windows: the user's own folder
			with open(path) as f:
				key = strictjson.load(f).get("key")
			if private and isinstance(key, str) and key.isascii() and len(key) >= 20:
				return key
		except (OSError, ValueError, AttributeError):
			pass
	key = secrets.token_urlsafe(18)
	try:
		os.makedirs(os.path.dirname(path), exist_ok=True)
		session.WriteJson(path, {"key": key, "made": datetime.now().astimezone().isoformat(timespec="seconds")},
			private=True)
	except OSError as e:
		Say("Could not keep the page's key in {} ({}): a tab left open won't work with the next panel.".format(path, e))
	return key


def Running():
	"""
	The panel already open on this computer (panel.json), when its page
	answers with its key; else None.
	"""
	try:
		with open(PanelFile()) as f:
			info = strictjson.load(f)
		pid, url = int(info["pid"]), str(info["url"])
	except (OSError, ValueError, KeyError, TypeError):
		return None
	if pid == os.getpid() or not children.Alive(pid):
		return None
	import urllib.request
	try:
		page = urlparse(url)
		check = "{}://{}/status.json?{}".format(page.scheme, page.netloc, page.query)
		opener = urllib.request.build_opener(urllib.request.ProxyHandler({})) # 127.0.0.1: never through a proxy
		with opener.open(check, timeout=5) as r:
			if r.status != 200:
				return None
	except Exception:
		return None
	return info


class Tabs:
	"""
	The page's tabs, as they ask for its status (status.json?tab=<id>&on=<1 or 0>): each tab's id, and whether it was
	on screen when it asked (document.visibilityState). A tab on screen asks once a second; one out of sight as little
	as once a minute (Chrome slows a hidden tab's timers after 5 minutes). A request with a wrong key is refused
	before it gets here: a tab of another panel doesn't count.
	"""

	def __init__(self):
		self.changed = threading.Condition()
		self.seen = {} # tab id: (time.monotonic() it asked, on screen)

	def Seen(self, tab, on_screen, now=None):
		if not tab or len(tab) > 64:
			return
		with self.changed:
			self.seen[tab] = (time.monotonic() if now is None else now, bool(on_screen))
			if len(self.seen) > 100: # a tab that reloads is a new one: keep the last ones
				for old in sorted(self.seen, key=lambda t: self.seen[t][0])[:-100]:
					del self.seen[old]
			self.changed.notify_all()

	def OnScreen(self, now=None, within=TAB_ON_SCREEN_S):
		# A tab shows the panel on screen now: it asked, on screen, within the last TAB_ON_SCREEN_S
		now = time.monotonic() if now is None else now
		with self.changed:
			return any(on and now - at <= within for at, on in self.seen.values())

	def WaitOnScreen(self, timeout):
		"""True as soon as a tab on screen asks, False once timeout has passed without one."""
		with self.changed:
			return self.changed.wait_for(self.OnScreen, timeout)


def Say(text):
	sys.stdout.write("[panel] {}\n".format(text))
	sys.stdout.flush()


# ------------------------------------------------------------------ thumbnails

def Png(gray):
	"""A grey 8-bit PNG of a 2D uint8 array (the standard library's zlib: no image package)."""
	gray = np.ascontiguousarray(gray, np.uint8)
	h, w = gray.shape
	raw = np.zeros((h, w + 1), np.uint8)
	raw[:, 1:] = gray # each row: filter 0, then its pixels
	def Chunk(kind, data):
		return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
	return b"\x89PNG\r\n\x1a\n" + Chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)) + \
		Chunk(b"IDAT", zlib.compress(raw.tobytes(), 6)) + Chunk(b"IEND", b"")


TAB_PNG = Png(np.full(TAB_SIGN[::-1], 128, np.uint8)) # /tab.png: TAB_SIGN wide and high


def Thumb(image, width=THUMB_WIDTH):
	# A camera frame (height x width x channels), grey and about width px wide, as PNG
	img = np.asarray(image)
	if img.ndim == 3:
		img = img[:, :, 0] if img.shape[2] == 1 else img.mean(2).astype(np.uint8)
	step = max(1, -(-img.shape[1] // width))
	return Png(img[::step, ::step])


# ------------------------------------------------------------------ the rings

def Good3D(tracking):
	# (animals with good 3D over the last second, animals wanted), as campy-live-view's warning counts them
	got = tracking.Last(1.0) if tracking is not None and tracking.taken else None
	if got is None:
		return None
	_, err, views = got
	with np.errstate(invalid="ignore"):
		good = ((views >= 2) & (err <= tracking.bad)).mean(0) >= 0.5
	return int(good.sum()), int(tracking.animals or err.shape[1])


def Seconds(value):
	# A config's number of seconds, or None ("None", unset, not a number)
	try:
		return float(value) if value not in (None, "None", "") else None
	except (TypeError, ValueError):
		return None


class Health:
	"""
	The cameras' rings and campy-live's results, read from a thread of its
	own as campy-live-view reads them (only the slots' fields, and a frame a
	second for the thumbnails): livehealth's Rig and Tracking. It attaches
	when a recording's rings appear, and again for the next recording.
	"""

	def __init__(self, name, cameras, animals=0, pause_s=None, stop_s=None):
		self.names = [livefeed.RingName(name, c) for c in range(cameras)]
		self.pause_s, self.stop_s = pause_s, stop_s # alertTriggerPauseSec, alertNoFramesSec (livehealth.Rig)
		self.resultsName = liveresults.RingName(name)
		self.animals = animals
		self.readers = self.rig = self.results = self.tracking = None
		self.lastRow = 0
		self.thumbs = {}
		self.thumbAt = 0.0
		self.snapshot = {"feed": False}
		self.lock = threading.Lock() # the readers: the thread samples them, Mark reads them
		self.done = threading.Event()
		self.thread = None

	def Start(self):
		self.thread = threading.Thread(target=self.Run, name="campy panel health", daemon=True)
		self.thread.start()
		return self

	def Stop(self):
		self.done.set()
		if self.thread is not None:
			self.thread.join(2)
		with self.lock:
			self.Detach()

	def Run(self):
		while not self.done.is_set():
			try:
				with self.lock:
					self.Step()
			except Exception as e:
				self.snapshot = {"feed": False, "error": "{}: {}".format(type(e).__name__, e)}
			self.done.wait(SAMPLE_S)

	def Attach(self):
		readers = []
		try:
			for name in self.names:
				readers.append(livefeed.RingReader(name))
		except (OSError, ValueError):
			for r in readers:
				r.Close()
			return False
		if any(r.Ended() for r in readers):
			for r in readers:
				r.Close()
			return False
		self.readers = readers
		self.frameRate = float(readers[0].Info("frameRate") or 0) or 30.0
		self.rig = livehealth.Rig([r.cameraName or n for r, n in zip(readers, self.names)], self.frameRate,
			readers[0].slots, self.pause_s, self.stop_s)
		self.thumbs, self.lastRow = {}, 0
		self.endedAt = {} # camera: when its feed was first seen ended, while the others' had not
		self.lostFrame = {} # camera lost: its newest frame then (one waited for comes back past it)
		return True

	def Detach(self):
		for r in self.readers or []:
			r.Close()
		if self.results is not None:
			self.results.Close()
		self.readers = self.rig = self.results = self.tracking = None

	def Step(self):
		if self.readers is None and not self.Attach():
			self.snapshot = {"feed": False}
			return
		if any(r.Replaced() for r in self.readers):
			self.Detach() # the next recording's rings
			return
		ended = all(r.Ended() for r in self.readers)
		now = time.monotonic()
		for c, r in enumerate(self.readers):
			# A camera whose feed ended while the others record on (unplugged): CAMERA LOST, as campy-live-view says;
			# at once when campy waits for it (cameraReconnect), and no longer once it is back
			waited = not r.Ended() and r.Lost()
			if not ended and not r.Ended() and not waited:
				if c in self.rig.gone and r.Latest() > self.lostFrame.get(c, 0):
					self.rig.gone.pop(c)
					self.endedAt.pop(c, None)
				continue
			if not ended and c not in self.rig.gone and (waited or now - self.endedAt.setdefault(c, now) >= LOST_AFTER_S):
				self.lostFrame[c] = r.Latest()
				self.rig.gone[c] = "{}: camera lost, {} its frame {:,} while the other cameras record on ({})".format(
					r.cameraName or self.names[c], "gone after" if waited else "its live feed ended at", r.Latest(),
					"unplugged: campy waits for it to be plugged back in" if waited else
					"unplugged, or its camera stopped")
		self.rig.Sample(self.readers)
		status = self.rig.Status()
		cameras = []
		for r, c in zip(self.readers, status.cameras):
			cameras.append({"name": c.name, "fps": round(c.fps, 1) if c.fps is not None else None, "frame": r.Latest(),
				"problems": [tag for tag, _ in c.problems], "sentences": [text for _, text in c.problems],
				"paused_s": round(c.paused_s, 1) if c.paused_s is not None else None})
		self.Results()
		now = time.monotonic()
		if now - self.thumbAt >= THUMB_S:
			self.thumbAt = now
			for c, r in enumerate(self.readers):
				frame = r.Read(r.Latest()) if r.Latest() > 0 else None
				if frame is not None:
					self.thumbs[c] = Thumb(frame.image)
		good = Good3D(self.tracking)
		self.snapshot = {"feed": True, "ended": ended, "recording_s": status.recording_s, "cameras": cameras,
			"tracking": None if self.results is None else {"rows": self.lastRow,
				"good3d": good[0] if good else None, "animals": good[1] if good else self.animals or None,
				"alerts": self.tracking.Alerts() if self.tracking is not None else []}}
		if ended:
			self.Detach()

	def Results(self):
		if self.results is None:
			try:
				self.results = liveresults.Results(self.resultsName)
			except (OSError, ValueError):
				return
			animals = self.results.description.get("animals") or self.animals
			self.tracking = livehealth.Tracking(animals, self.frameRate)
			self.lastRow = 0
		if self.results.Ended():
			return
		latest = self.results.Latest()
		for n in range(max(self.lastRow + 1, latest - self.results.slots + 1), latest + 1):
			row = self.results.Read(n)
			if row is not None:
				self.tracking.Add(row)
		self.lastRow = latest

	def Cameras(self):
		# Each camera's newest frame and when it reached the computer, for a bookmark
		with self.lock:
			if self.readers is None:
				return [(None, None)] * len(self.names)
			out = []
			for r in self.readers:
				n = r.Latest()
				out.append((n, r.HostTime(n)) if n > 0 else (None, None))
			return out


# ------------------------------------------------------------------ what other programs wrote

def StatusDir():
	return session.StatusDir()


def RecordingStatus(folder):
	# campy-acquire's watch's ~/.campy/status/recording.json, when it is this recording's and fresh
	try:
		path = os.path.join(StatusDir(), "recording.json")
		if time.time() - os.path.getmtime(path) > STATUS_FRESH_S:
			return None
		with open(path) as f:
			status = strictjson.load(f)
	except (OSError, ValueError):
		return None
	where = (status.get("session") or {}).get("folder")
	if folder and where and os.path.normcase(os.path.abspath(where)) != os.path.normcase(os.path.abspath(folder)):
		return None
	return status


def Alerts(folder, keep=200):
	"""The alerts' logs in the recording's folder (JSON lines: endsummary.ALERT_LOGS): (open ones, the last resolved ones)."""
	latest = collections.OrderedDict()
	for name in endsummary.ALERT_LOGS:
		try:
			with open(os.path.join(folder, name), encoding="utf-8", errors="replace") as f:
				lines = collections.deque(f, maxlen=keep)
		except OSError:
			continue
		for line in lines:
			try:
				event = strictjson.loads(line)
			except ValueError:
				continue
			key = event.get("key")
			if key:
				latest.pop(key, None)
				latest[key] = event
	events = list(latest.values())
	open_ = [e for e in events if e.get("state") == "open"]
	resolved = [e for e in events if e.get("state") == "resolved"][-3:]
	return open_, resolved


OLDER_CALIBRATION = "older-calibration:" # a check's action: the page's button to choose the older calibration (Panel.OlderCalibration)


def CalibrationCheck(where, now=None, cage=None, shared=None):
	"""
	The check line for live: calibration: which calibration.toml the next recording uses (a folder of calibration
	recordings: the newest whole one), how old, its cameras' reprojection error, and its cage (cage: post: cage:,
	whether the cage step makes one after the recording: CageNote). Older than a day (calibrate.MAX_AGE_H): a warning (record a
	calibration today); none: it stops the start. So does a newest one that was refused, failed or never made: which, why and what to do, with a
	button to choose the older one (action "older-calibration:<the refused one's folder>"), which is never used by itself.
	One that saw too little of the board, with a camera that moved since, or that old (calibrate.Doubt) is a warning here, but
	the page asks about it at Start and keeps it in a banner too (Panel.CalibrationDoubt): a warning in this list alone gets
	missed. On 10 and 18 December 2026 a box was tracked with calibrations 31 and 15 days old, two of its cameras moved since,
	below this list's yellow line. shared: post: store_calibrations:, whose folder is not for live tracking.
	"""
	from campy import calibrate
	try:
		path, summary = calibrate.Newest(where)
	except calibrate.Refused as e:
		text = "3D calibration: {} Live tracking doesn't start with it{}. Record the calibration again (the Calibration " \
			"experiment)".format(e.what, ", nor with the older one by itself" if e.older else "")
		if e.older is None:
			return ("block", text + ". There is no older one to use instead.")
		return ("block", "{}, or use the older one: {} ({}).".format(text, os.path.basename(os.path.dirname(e.older[0])),
			calibrate.Describe(e.older[1])), OLDER_CALIBRATION + os.path.basename(e.folders[0]))
	if path is None:
		return ("block", "3D calibration: none in {} that campy-calibrate made whole: record a calibration (the "
			"Calibration experiment) first".format(where) if os.path.isdir(str(where)) else
			"3D calibration: {} isn't there".format(where))
	why = calibrationstore.NotLive(str(where), path, shared) if os.path.isdir(str(where)) else ""
	if why:
		return ("block", "3D calibration: " + why)
	age = calibrate.AgeOf(path, summary, now)
	text = "3D calibration: {} ({})".format(path, calibrate.Describe(summary) if summary else "no summary beside it")
	over = calibrate.OverLimit(summary)
	doubt = calibrate.DoubtOf(path, now, by_file=not os.path.isdir(str(where)))
	reasons = doubt["reasons"] if doubt else []
	moved = any(r.get("cameras") for r in reasons) # then a mount comes first: what to do, in that order
	notes = [r["says"][:-1] for r in reasons if r["kind"] != "age"] + ([doubt["todo"][:-1]] if moved else [calibrate.BY_FILE[:-1]] if
		doubt and doubt["by_file"] else []) + calibrate.PassedOver(where, path) + (["In this one, " + over] if over else [])
	note = "".join(n + ". " for n in notes) + CageNote(path, cage)
	if age is not None and age > calibrate.MAX_AGE_H:
		return ("warn", "{}: {}. {}{}".format(text, calibrate.AgeText(age), "" if moved else "Record a calibration today (the Calibration "
			"experiment){}. ".format(", so the 3D follows any camera that moved" if age >= 48 else ""), note))
	return ("warn" if notes else "ok", "{}. {}".format(text, note))


def LiveDoubt(live, now=None):
	"""calibrate.Doubt of the calibration live: calibration: gives now, or None (no live tracking, no 3D, or no doubt)."""
	from campy import calibrate
	if not live or not live.get("calibration"):
		return None
	try:
		path = calibrate.Newest(live["calibration"])[0]
	except calibrate.Refused: # it stops the start by itself
		return None
	return calibrate.DoubtOf(path, now, by_file=not os.path.isdir(str(live["calibration"]))) if path else None


def CageNote(calibration, option=None):
	"""
	What the check line says of the calibration's cage (the one beside it, which campy-live uses): made from the box's
	grid, drawn by hand, or none yet, and then whether the cage step (post: cage:, option) makes it after this
	recording.
	"""
	from campy import pose3d, post
	try:
		with open(pose3d.CagePath(calibration), encoding="utf-8") as f:
			made = json.load(f).get("made")
		return "Its cage: " + pose3d.CageMade(made)
	except FileNotFoundError:
		pass
	except (OSError, ValueError, AttributeError) as e:
		return "Its cage can't be read: {}".format(e)
	try:
		on = post.CageOptions(option) is not None
	except ValueError:
		on = False
	return "No cage yet: made from the box's grid after this recording (post: cage)" if on else \
		"No cage yet (k in the view draws one)"


def SerialPorts():
	"""The serial ports on this computer (COM9, /dev/ttyACM0), or None when they can't be listed."""
	try:
		from serial.tools import list_ports
		return [p.device for p in list_ports.comports()]
	except Exception:
		return None


def TriggerCheck(params, pico, ports=SerialPorts, box=None):
	"""
	The check line for the cameras' trigger board, or None (no trigger): the Arduino campy starts must be on its
	serialPort, a config whose rig the Pico pulses (triggerController: pico) needs a pico: section to start it, and
	one whose operant box's board pulses them (triggerController: box) a box: section (campy-box runs the board).
	Any missing stops the start: campy-acquire would stop 2 s in (no Arduino), or wait for pulses nobody makes.
	"""
	from campy import configurator
	triggers = params.get("cameraTrigger", "None")
	triggered = any(str(t) != "None" for t in (triggers if isinstance(triggers, list) else [triggers]))
	board = configurator.Board(params.get("triggerController", "arduino"))
	if configurator.DrivesTrigger(params):
		port = str(params.get("serialPort"))
		found = ports()
		if found is None:
			return None
		here = port.upper() in [p.upper() for p in found] if sys.platform == "win32" else \
			port in found or (port.startswith("/dev/") and os.path.exists(port))
		if not here:
			return ("block", "Trigger: the Arduino campy starts (startArduino) is on {} (serialPort), and there is no {} "
				"on this computer (its serial ports: {}). Plug it in; or, if another board pulses this rig's cameras now, "
				"say so in the rig profile (triggerController) and use a config made for that board".format(port, port,
				", ".join(found) or "none"))
		return ("ok", "Trigger: the Arduino on {}".format(port))
	if board == "pico" and triggered:
		if pico is None:
			return ("block", "Trigger: the Pico pulses this rig's cameras (triggerController: pico), but this config has "
				"no pico: section to start it: the cameras would wait for pulses nobody makes. Add one (a camera-only "
				"session: pico: {set: {CAMERA_ONLY: <seconds>, CAMERA_FPS: <frameRate>}})")
		return ("ok", "Trigger: the Pico")
	if board == "box" and triggered:
		if box is None:
			return ("block", "Trigger: the operant box's board pulses this rig's cameras (triggerController: box), but "
				"this config has no box: section to run it: the cameras would wait for pulses nobody makes. Add one "
				"(box: {task: <the task file>})")
		return ("ok", "Trigger: the operant box's board (campy-box)")
	return None


def CalibrateCheck(config, missing=None):
	"""
	The check line for a calibration recording (videoFilename with "calibration" in it), or None for any other: its
	calibration.toml is made after it by calibrat3 (post: calibrate:), and this computer must have what that needs.
	Missing pieces stop the start: the recording would be made, and its calibration not. post: calibrate: not set is a
	warning: the videos are recorded, and the calibration is left for later.
	"""
	from campy import calibrate, newfiles
	if not newfiles.CalibrationNames(config.Value("videoFilename", "")):
		return None
	options = (config.post or {}).get("calibrate") or {}
	if not options:
		return ("warn", "Calibration: calibrat3 won't make this recording's calibration.toml, as post: calibrate: "
			"isn't set (in the rig profile, it is on for every calibration recording on this computer: docs/"
			"calibration.md)")
	gaps = (missing or calibrate.Missing)(options.get("calibrat3"), options.get("browser", "chrome"))
	if gaps:
		return ("block", "Calibration: calibrat3 can't make this recording's calibration.toml on this computer. "
			"Missing: {}".format("; ".join(gaps)))
	return ("ok", "Calibration: calibrat3 makes calibration.toml after the recording ({})".format(options["calibrat3"]))


def SinceRelease(describe, version):
	"""
	git describe's distance from the newest release tag (v2.7.0-96-g7bf012e): ("+96", "96 commits after the v2.7.0
	release"), or ("(v2.6.0 +12)", ...) when that tag isn't the version setup.py gives; None on the tag itself, or
	without git describe.
	"""
	m = re.match(r"^(.+)-(\d+)-g[0-9a-f]+$", str(describe or ""))
	if not m or int(m.group(2)) == 0:
		return None
	tag, n = m.group(1), int(m.group(2))
	text = "{} commit{} after the {} release".format(n, "" if n == 1 else "s", tag)
	if tag.lstrip("v") == str(version):
		return "+{}".format(n), text
	return "({} +{})".format(tag, n), text


def VersionLabel():
	"""
	Which campy the panel runs, for the page's top right corner (as LUC3D shows its own): {text, title}, e.g.
	text "v2.7.0 +96 · dev · 7bf012ec" (version; how many commits the checkout is past that release's tag, from git
	describe, so a checkout newer than the release doesn't read as the release; branch; commit; "modified" when the
	checkout's files differ from the commit), title the whole of it. Read once as the panel starts: a checkout updated under it shows only once the
	panel is opened again, and so does the label.
	"""
	try:
		from campy import manifest
		info = manifest.CampyInfo()
	except Exception as e: # never the panel's start for it
		return {"text": "version unknown", "title": "Could not tell which campy this is: {}".format(e), "release": False}
	version, commit, branch = info.get("version"), info.get("commit"), info.get("branch")
	parts = ["v{}".format(version) if version else "version unknown"]
	after = SinceRelease(info.get("describe"), version)
	if after:
		parts[0] += " " + after[0]
	if branch and branch != "HEAD":
		parts.append(branch)
	if commit:
		parts.append(commit[:8])
	if info.get("dirty"):
		parts.append("modified")
	title = "campy {}".format(version or "(version unknown)")
	if commit:
		title += ", commit {}{}".format(commit, " on branch " + branch if branch and branch != "HEAD" else "")
		if after:
			title += " ({})".format(after[1])
		elif info.get("describe"):
			title += " ({})".format(info["describe"])
	if info.get("dirty"):
		title += ", with files changed since that commit"
	title += ", from " + str(info.get("path"))
	# release: a release as it is, so its version says it all (master, or a checkout of its tag)
	release = not after and not info.get("dirty") and branch in (None, "HEAD", "master")
	return {"text": " \u00b7 ".join(parts), "title": title, "release": release}


def Ended(status):
	"""A recording's launcher status once it has ended, with whether it stopped cleanly (post.CleanStop): "clean"."""
	try:
		from campy import post
		clean, why = post.CleanStop(status["folder"]) # every camera closed its video, with its totals
	except Exception as e:
		clean, why = False, "could not be told ({})".format(e)
	status["clean"] = {"clean": bool(clean), "why": why}
	try:
		nothing = post.NothingRecorded(status["folder"])
	except Exception:
		nothing = ""
	if nothing:
		status["clean"]["nothing"] = nothing # the page: "Previous start: nothing was recorded", not "didn't end cleanly"
	return status


def Previous():
	"""
	The last recording this computer's campy-session made, from
	~/.campy/status/launcher.json, when it has ended and its folder is still
	there: a panel opened again shows it as the last recording, with its
	steps and what went wrong. None otherwise (one still running is Orphan's).
	"""
	try:
		with open(os.path.join(session.CampyFolder(), "status", "launcher.json")) as f:
			status = strictjson.load(f)
	except (OSError, ValueError):
		return None
	acquire = (status.get("parts") or {}).get("acquire") or {}
	folder = status.get("folder")
	if status.get("state") not in ("done", "failed") or acquire.get("state") != "ended" or not folder or \
			not os.path.isdir(folder):
		return None
	return Ended(status)


def Orphan():
	"""
	A recording an earlier campy-session started that is still running,
	though that campy-session has ended (its window was closed: the panel
	runs campy-acquire apart from it, so the recording went on). From its
	~/.campy/status/launcher.json: {folder, pid, stop (its stop file),
	started}, or None.
	"""
	try:
		with open(os.path.join(session.CampyFolder(), "status", "launcher.json")) as f:
			status = strictjson.load(f)
	except (OSError, ValueError):
		return None
	acquire = (status.get("parts") or {}).get("acquire") or {}
	pid, folder = acquire.get("pid"), status.get("folder")
	if not pid or not folder or acquire.get("state") == "ended" or status.get("pid") == os.getpid():
		return None
	if children.Alive(status.get("pid")) or not children.Alive(pid):
		return None # its campy-session is still there, or the recording has ended
	try:
		import psutil
		if "campy" not in " ".join(psutil.Process(pid).cmdline()):
			return None # that pid is another program's now
	except Exception:
		pass
	return {"folder": folder, "pid": pid, "stop": os.path.join(folder, "logs", "campy-acquire.stop"),
		"started": acquire.get("started")}


# ------------------------------------------------------------------ campy-aim, from the page's Aim cameras

def AimCommand(config_path, args, stop):
	# campy-aim with the panel's config and its --key value options, as campy-session runs campy-acquire: this
	# environment's python (tests replace it: a stand-in that prints and exits). stop: the file the page's Close
	# campy-aim writes, which campy-aim looks for. It starts in the temporary folder (children.Child); -P: no module is taken
	# from there
	return [session.Python(), "-P", "-m", "campy.aim", config_path, "--stop-file", stop] + list(args)


def AimReason(lines):
	"""
	Why campy-aim ended, from its output: its "Not opened: ..." lines (the
	cameras that didn't open, and why) and its last line ("No camera
	opened.", or a traceback's error), one per line; "" when it said nothing.
	"""
	said = [str(line).strip() for line in lines if str(line).strip()]
	picked = [line for line in said if line.startswith("Not opened:")]
	if said and said[-1] not in picked:
		picked.append(said[-1])
	return "\n".join(picked)


# ------------------------------------------------------------------ one panel for a folder of configs

CONFIG_TYPES = (".yaml", ".yml")


def TypesFile():
	# Each folder's favourites and last pick: {folder: {favorites: [config, ...], last: config}}
	return os.path.join(session.CampyFolder(), "status", "panel-types.json")


def Same(a, b):
	return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def Describe(path, args=()):
	"""
	A config of the folder, for the Experiment list: {path, file, title
	(panel.title set in that file itself, else the file's name), titled,
	error (why campy-session can't use it, or None), rig_lock, owner}.
	"""
	path = os.path.abspath(path)
	entry = {"path": path, "file": os.path.basename(path), "title": os.path.splitext(os.path.basename(path))[0],
		"titled": False, "error": None, "rig_lock": "", "owner": ""}
	try:
		config = session.Config(path, args)
	except Exception as e: # anything (a file that isn't YAML, or isn't campy's) is a line on the list, not a failure
		text = str(e) if isinstance(e, session.SessionError) else "{}: {}".format(type(e).__name__, e)
		entry["error"] = text if len(text) <= 400 else text[:400] + "..."
		return entry
	# Its own title only: a config built on another with extends: (a trial of the daily one, say) doesn't take the
	# other's, which would put two lines of one name on the list
	title = " ".join(str(config.panel["title"] or "").split())
	source = config.resolved.section_sources.get("panel", {}).get("title")
	if title and getattr(source, "path", None) and Same(source.path, path):
		entry["title"], entry["titled"] = title, True
	entry["rig_lock"], entry["owner"] = config.panel["rig_lock"], config.panel["owner"]
	return entry


class Types:
	"""
	The experiments of a panel opened with a folder of configs: every config
	in it (Describe), the starred ones (the favourites, the page's
	Experiment list) and the last one picked, both kept for the folder in
	~/.campy/status/panel-types.json. Before any star, the favourites are the
	configs with a panel.title.
	"""

	def __init__(self, folder, args=()):
		self.folder, self.args = os.path.abspath(folder), list(args)
		self.configs = []
		self.Scan()

	def Scan(self):
		try:
			names = sorted(os.listdir(self.folder), key=str.lower)
		except OSError as e:
			raise session.SessionError("Could not read the folder of configs {}: {}".format(self.folder, e))
		self.configs = [Describe(os.path.join(self.folder, name), self.args) for name in names
			if not name.startswith(".") and os.path.splitext(name)[1].lower() in CONFIG_TYPES and
			os.path.isfile(os.path.join(self.folder, name))]
		return self.configs

	def Find(self, path):
		if not isinstance(path, str) or not path:
			return None
		return next((c for c in self.configs if Same(c["path"], path)), None)

	def Saved(self):
		# This folder's {favorites, last}, as the last panel left them
		try:
			with open(TypesFile()) as f:
				entry = strictjson.load(f).get(os.path.normcase(self.folder))
		except (OSError, ValueError, AttributeError):
			return {}
		return entry if isinstance(entry, dict) else {}

	def Save(self, **change):
		path = TypesFile()
		try:
			with open(path) as f:
				data = strictjson.load(f)
			if not isinstance(data, dict):
				data = {}
		except (OSError, ValueError):
			data = {}
		key = os.path.normcase(self.folder)
		data[key] = dict(data[key] if isinstance(data.get(key), dict) else {}, **change)
		try:
			os.makedirs(os.path.dirname(path), exist_ok=True)
			session.WriteJson(path, data)
		except OSError as e:
			Say("Could not write {} ({}): the next panel won't remember it.".format(path, e))

	def Favorites(self):
		"""The starred configs that are in the folder, in the order they were starred."""
		saved = self.Saved().get("favorites")
		if not isinstance(saved, list):
			return [c for c in self.configs if c["titled"]]
		out = []
		for path in saved:
			c = self.Find(path)
			if c is not None and c not in out:
				out.append(c)
		return out

	def Star(self, path, on):
		c = self.Find(path)
		if c is None:
			return "No config {} in {}.".format(path, self.folder)
		favorites = [f["path"] for f in self.Favorites() if not Same(f["path"], c["path"])]
		if on:
			favorites.append(c["path"])
		self.Save(favorites=favorites)
		return None

	def First(self):
		"""The config a panel opens on: the last one picked, else the first favourite, else the folder's first."""
		for c in [self.Find(self.Saved().get("last"))] + self.Favorites() + self.configs:
			if c is not None and not c["error"]:
				return c["path"]
		if not self.configs:
			raise session.SessionError("No config in {} (*.yaml, *.yml).".format(self.folder))
		raise session.SessionError("No config in {} can be used: {}".format(self.folder, "; ".join("{}: {}".format(
			c["file"], c["error"]) for c in self.configs[:5])))

	def RigLock(self):
		# (panel.rig_lock, panel.owner) of the first config (favourites first) that asks for the rig's lock, or ("", "")
		for c in self.Favorites() + self.configs:
			if c["rig_lock"]:
				return c["rig_lock"], c["owner"]
		return "", ""

	def Status(self, chosen):
		favorites = self.Favorites()
		starred = [f["path"] for f in favorites]
		def Entry(c):
			return {"path": c["path"], "file": c["file"], "title": c["title"], "error": c["error"],
				"favorite": c["path"] in starred}
		return {"folder": self.folder, "chosen": chosen, "favorites": [Entry(c) for c in favorites],
			"all": [Entry(c) for c in self.configs]}


# ------------------------------------------------------------------ the panel


class PanelServer(http.server.ThreadingHTTPServer):
	"""The panel's HTTP server: a port another socket listens on counts as taken, on every OS.

	ThreadingHTTPServer sets SO_REUSEADDR. On Linux and macOS that only lets a restarted panel bind its port again
	while the old connections sit in TIME_WAIT. On Windows it also lets it bind a port that another socket with
	SO_REUSEADDR is listening on (seen on GitHub's Windows runner: a second ThreadingHTTPServer bound the first one's
	port), so a second panel, or another Python HTTP server, would share the port instead of moving to the next free
	one, and requests would land on either. There the socket takes the port with SO_EXCLUSIVEADDRUSE instead: binding
	it fails while anything else holds it, and nothing else can bind it while the panel listens.
	"""

	if sys.platform == "win32":
		allow_reuse_address = False

		def server_bind(self):
			self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
			super().server_bind()


class EphysView:
	"""
	The page's Ephys section, with a spikeglx: section: the probe read live
	from SpikeGLX, read-only (campy/ephyslive.py), by campy-ephys serve, a
	process of its own at below-normal priority, started when the page opens
	the section and ended when it closes it, when the page stops asking for
	EPHYS_IDLE_S (its tab closed), or with the panel. The panel passes the
	page's requests on to it, with a key of its own. One thread starts it: on
	Linux a child dies with the thread that started it (campy/children.py),
	and a request's thread ends with the request.
	"""

	def __init__(self, section, pico_status=None):
		self.section, self.pico_status = section, pico_status
		self.frames = True # each spike's camera frame (the camera pulses on the OneBox); off with the Video switch off
		self.key = secrets.token_urlsafe(24)
		self.child, self.port, self.error = None, None, None
		# Its last lines, for the page when it fails: room for a crash's traceback of every thread (faulthandler)
		self.log = collections.deque(maxlen=100)
		self.output = None # the thread reading its output into the log
		self.want, self.stopping = threading.Event(), False
		threading.Thread(target=self.Keep, name="campy panel ephys", daemon=True).start()

	def Keep(self):
		while not self.stopping:
			if self.want.wait(0.5):
				self.want.clear()
				if not self.Running() and not self.stopping:
					self.StartChild()

	def Command(self):
		"""campy-ephys serve's command line, from the spikeglx: section."""
		from campy import spikeglx as sglxmod
		# In the temporary folder (children.Child); -P: no module is taken from there
		cmd = [sys.executable, "-P", "-m", "campy.ephyslive", "serve", "--sdk", str(self.section["sdk"]), "--host",
			str(self.section["host"]), "--port", str(self.section["port"]), "--parent", str(os.getpid()),
			"--idle-s", str(EPHYS_IDLE_S)]
		# The live sorter: templates from a Kilosort 4 sort (spikeglx.templates, campy-ephys train), and with
		# spikeglx.match, spikes found by them too, below the threshold (in a thread of its own)
		templates = str(self.section.get("templates") or "")
		try:
			match = sglxmod.Match(self.section)
		except sglxmod.SpikeGLXError as e:
			match = None
			self.log.append("{}: the threshold's spikes sorted only".format(e))
		try: # a multi-shank probe's shanks matched side by side (spikeglx.split)
			split = sglxmod.Split(self.section)
		except sglxmod.SpikeGLXError as e:
			split = "threads"
			self.log.append("{}: its shanks matched side by side".format(e))
		if templates and os.path.isfile(templates):
			cmd += ["--templates", templates] + (["--match", match, "--split", split] if match else [])
		elif templates:
			self.log.append("spikeglx.templates: {} isn't there: threshold crossings only".format(templates))
		elif match:
			self.log.append("spikeglx.match: no templates to match (spikeglx.templates): threshold crossings only")
		# Each spike's camera frame: the camera pulses on the OneBox that has the gate's TTL (spikeglx.stream: js 1),
		# numbered from the Pico's count of pulses so far
		js, ip = (list(self.section.get("stream") or []) + [None, None])[:2]
		if js == 1 and isinstance(ip, int) and self.frames:
			cmd += ["--obx-ip", str(ip)] + (["--pico-status", self.pico_status] if self.pico_status else [])
		return cmd

	def ChildEnv(self):
		"""campy-ephys serve's environment: the panel's, with the page's key, the same campy as the panel's (wherever it
		was installed from), and one math-library thread (EPHYS_MATH_THREADS: this process only, not the panel's other
		children)."""
		here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
		return dict(os.environ, CAMPY_EPHYS_KEY=self.key, PYTHONPATH=os.pathsep.join(
			[here] + [v for v in [os.environ.get("PYTHONPATH")] if v]), **EPHYS_MATH_THREADS)

	def StartChild(self):
		import subprocess
		cmd = self.Command()
		kwargs = {"creationflags": 0x00004000} if sys.platform == "win32" else {} # BELOW_NORMAL_PRIORITY_CLASS
		self.error, self.port = None, None
		env = self.ChildEnv()
		try:
			child = children.Child(cmd, env=env, stdout=subprocess.PIPE,
				stderr=subprocess.STDOUT, text=True, **kwargs)
		except OSError as e:
			self.error = "campy-ephys serve didn't start: {}".format(e)
			return
		self.child = child

		def Lines():
			for line in child.stdout:
				line = line.rstrip()
				if line.startswith("EPHYS_PORT "):
					self.port = int(line.split()[1])
				elif line:
					self.log.append(line)
		self.output = threading.Thread(target=Lines, name="campy panel ephys output", daemon=True)
		self.output.start()
		deadline = time.monotonic() + EPHYS_START_S
		while self.port is None and child.poll() is None and time.monotonic() < deadline:
			time.sleep(0.05)
		if self.port is None:
			self.error = "campy-ephys serve didn't answer{}{}".format(" (it ended)" if child.poll() is not None else "",
				": " + self.log[-1] if self.log else "")
			child.Close()
			self.child = None

	def Running(self):
		return self.child is not None and self.child.poll() is None and self.port is not None

	def Frames(self, on):
		"""Camera frames for the spikes, or not (the panel's Video switch: no camera pulses to count). A card already
		open starts again with it."""
		if bool(on) == self.frames:
			return
		self.frames = bool(on)
		if self.Running():
			self.Close()
			self.Open()

	def Output(self, timeout=5):
		"""The lines it said, once it has ended and they are all read (or after timeout s)."""
		if self.output is not None:
			self.output.join(timeout)
		return list(self.log)

	def Open(self):
		if not self.Running():
			self.want.set()

	def Close(self):
		child, self.child, self.port = self.child, None, None
		if child is not None:
			child.Close()

	def Shutdown(self):
		self.stopping = True
		self.Close()

	def Ask(self, method, path, body=None):
		"""(HTTP code, JSON) from campy-ephys serve."""
		import urllib.error, urllib.request
		if not self.Running():
			return 200, {"open": False}
		data = strictjson.dumps(body).encode() if body is not None else None
		request = urllib.request.Request("http://127.0.0.1:{}{}".format(self.port, path), data=data, method=method,
			headers={"X-Ephys-Key": self.key, "Content-Type": "application/json"})
		try:
			with urllib.request.urlopen(request, timeout=5) as r:
				return r.status, strictjson.loads(r.read())
		except urllib.error.HTTPError as e:
			try:
				return e.code, strictjson.loads(e.read())
			except ValueError:
				return e.code, {"error": str(e)}
		except (OSError, ValueError) as e:
			return 502, {"error": "campy-ephys serve didn't answer: {}".format(e)}

	def Status(self):
		starting = self.child is not None and self.child.poll() is None and self.port is None
		ended = self.child is not None and self.child.poll() is not None
		code = self.child.returncode if ended else None
		how = "" if not code else " (signal {})".format(-code) if code < 0 else " (exit code {})".format(code)
		return {"open": self.Running(), "starting": starting or self.want.is_set(), "error": self.error or (
			"campy-ephys serve ended" + how + (": " + self.log[-1] if self.log else "") if ended else None)}


class Panel:
	def __init__(self, config_path, args=(), port=PORT, browser=True, new_key=False):
		# The copies of finished recordings (the page's "Copy each recording to"): the panel's for as long as it is
		# open, whichever config it records with
		self.copies = copyqueue.CopyQueue(say=Say, busy=self.CopyBusy)
		self.close_when_copied = False # the page's Close while copies were running: close once they are done
		self.pressed, self.recording = False, False # Ctrl-C with nothing recording; recording or setting one up (CatchCtrlC)
		self.opened, self.args = os.path.abspath(config_path), list(args)
		self.port, self.browser = port, browser
		self.token = PanelKey(new=new_key) # the same as the last panel's: a tab left open still works
		self.session = None
		self.last = None # the last recording's launcher status, after it
		self.summaries = endsummary.Cache() # what went wrong in it, for the page's After the recording
		self.version = VersionLabel() # which campy this panel runs, for the page's top right corner
		# Whether a newer one is out (campy/update.py), looked for while the panel is open
		self.updates = update.Watch(busy=lambda: self.Busy() is not None, runs=None if self.version["release"] else self.version["text"])
		self.from_page = update.FromPage(self.updates, self.CantUpdate, self.ConfigsHere) # the page's Update button
		# Calibrations that wait for the shared folder: tried again by themselves
		self.calibrations = calibrationstore.Watch(setting=lambda: (self.config.post or {}).get("store_calibrations"))
		self.error = None # why the last start failed, before it recorded
		self.wanted = None # the Start button's fields, for the main thread
		self.lock = threading.Lock()
		self.marks = None
		self.disk = collections.deque(maxlen=60) # (time, free bytes), for the rate the disk fills
		self.drives = {} # a copy destination: (time measured, its Drive), for the disk tile
		self.copy_to = None # the recording's "Copy each recording to", while it records
		self.copy_box = None # what the page's "Copy each recording to" box holds now (None: not told yet), CopyBox
		self.closing = False
		self.health = None
		self.aim = None # campy-aim from the page's Aim cameras: {state: starting/open/ended, ...}, AimStatus
		self.aim_wanted = False # its start, for the main thread (a child tied to this process must start from it)
		# Opened with a folder: its configs, one of them in use at a time (the page's Experiment list)
		self.types = Types(config_path, self.args) if os.path.isdir(config_path) else None
		# A config campy-session can't use stops here
		self.Use(self.types.First() if self.types is not None else config_path)
		# A panel opened again after a recording has ended: that recording's steps and summary, as the last panel left them
		self.last = Previous()

	def Use(self, config_path):
		"""
		The config the panel records with, and all the page shows from it:
		the cameras' health, the Pico, SpikeGLX and Windows' settings, the
		lengths, the model picker, the checks. A config campy-session can't
		use raises SessionError, and the panel stays as it was.
		"""
		config = session.Config(config_path, self.args)
		n = config.Cameras()[0]
		live = config.live or {}
		health = Health(str(config.Value("liveFeedName", "campy-live")), n, live.get("animals", 0),
			Seconds(config.Value("alertTriggerPauseSec", None)), Seconds(config.Value("alertNoFramesSec", None)))
		# The Pico, SpikeGLX, Windows' settings, when the config has them (campy/devices.py)
		devs = devices.Devices(config, say=Say)
		if not devs.Enabled():
			devs = None
		if devs is not None and devs.pico is not None:
			# The bout settings the last panel with this config left on its page
			try:
				devs.pico.Restore(pico.Remembered(pico.RememberFile(), config.path))
			except pico.PicoError:
				pass
		lengths = devs.Lengths() if devs is not None else []
		# The model picker (campy/livemodels.py): with trained models only
		picker = livemodels.Picker(config) if config.live is not None and config.live["model"] == "sleap" else None
		old = self.health
		if getattr(self, "ephys", None) is not None:
			self.ephys.Shutdown()
		# The page's Live ephys card: with SpikeGLX in the config, recording a probe (not for the OneBox alone, as for
		# fiber photometry without a probe: the card would have nothing to read)
		from campy import spikeglx as sglxmod
		sglx = getattr(config, "spikeglx", None)
		self.ephys = EphysView(sglx, os.path.join(devs.pico.state_dir, "status.json") if devs is not None and
			devs.pico is not None else None) if sglx is not None and sglxmod.RecordsProbe(sglx) else None
		self.config_path, self.config, self.devices, self.lengths, self.picker = config.path, config, devs, lengths, picker
		# The page's switches: the config's parts, each as the last Start with this config left it (else on)
		self.switches = Switches(config)
		self.switches.update({k: v for k, v in SwitchesRemembered(SwitchesFile(), config.path).items()
			if k in self.switches})
		self.SwitchDevices()
		# The page's animal count: the last one started with this config, else the config's (live.animals), else
		# campy-live's own; None without live tracking
		self.animals = (AnimalsRemembered(AnimalsFile(), config.path) or self.ConfigAnimals()) if config.live is not None \
			else None
		health.animals = self.animals or health.animals
		self.length = lengths[0]["seconds"] if lengths else None # the page's choice
		self.health = health
		self.disk.clear()
		self.copy_box = None # the page fills its box from this config's, and says so
		self.checks = self.Checks()
		if old is not None and old.thread is not None: # the panel is open: this config's cameras from now on
			old.Stop()
			health.Start()

	def ConfigAnimals(self):
		# What the config alone would track: live.animals, or campy-live's own --animals when it is 0
		return int((self.config.live or {}).get("animals") or 0) or session.LIVE_ANIMALS

	def AnimalsCheck(self):
		"""The checks' line on the animal count: campy-live's --animals and --max-instances with it, and what a count
		other than the config's does to the compiled engines; None without live tracking."""
		live, n = self.Live(), getattr(self, "animals", None)
		if live is None or not n:
			return None
		pinned = session.LiveMaxInstances(live["args"])
		pinned_text = any(str(a) == "--max-instances" or str(a).startswith("--max-instances=") for a in live["args"])
		if pinned is not None and pinned < n:
			return ("warn", "Animals to track: {}, but live.args gives --max-instances {}: campy-live finds at most {} "
				"in each camera's frame, so it can't keep {} identities. Raise it in the config, or leave it out of "
				"live.args (the count then sets it).".format(n, pinned, pinned, n))
		most = session.MaxInstancesFor(n, live["calibration"])
		text = "Animals to track: {} (campy-live --animals {}, --max-instances {})".format(n, n, "{} from live.args".format(
			pinned if pinned is not None else "as live.args gives it") if pinned_text else
			"{}: one spare detection per camera frame for the 3D step".format(most) if most > n else n)
		config_n = self.ConfigAnimals()
		if n != config_n and not pinned_text and live["model"] == "sleap":
			# --fixed-crops crops --max-instances animals in every frame: another count is another input shape
			text += "; the config's is {}: a pair's first start with {} builds its compiled engines for that many " \
				"(--engine; about 26-28 s on the Windows rigs' NVIDIA GPUs), then they load from the cache".format(config_n, n)
		elif n != config_n:
			text += "; the config's is {}".format(config_n)
		return ("ok", text)

	def SetAnimals(self, value):
		# The page's animal count (/animals), for this panel's next recordings; an error text, or None
		if self.config.live is None:
			return "This config has no live tracking (no live: section): there is no animal count to set."
		if self.Live() is None:
			return "Live tracking is switched off: switch it on to set its animal count."
		if self.session is not None or self.wanted is not None:
			return "A recording is running: the animal count changes for the next one."
		n, why = AnimalCount(value)
		if why:
			return why
		self.animals = n
		self.checks = self.Checks()
		return None

	def On(self, name):
		# Whether a part of the experiment records: on unless the page switched it off (a part the config lacks: False)
		return getattr(self, "switches", {}).get(name, False)

	def Video(self):
		# Whether the next recording has cameras: the page's Video switch (on unless the config offers it and it's off)
		return getattr(self, "switches", {}).get("video") is not False

	def Live(self):
		# The config's live: section, unless the page's Live tracking switch is off, or its Video switch
		return self.config.live if self.On("live") and self.Video() else None

	def Effective(self):
		# The switches as the recording runs them: no live tracking without video
		switches = dict(getattr(self, "switches", {}))
		if not self.Video() and "live" in switches:
			switches["live"] = False
		return switches

	def SwitchDevices(self):
		# The switches the devices follow: Photometry off, the Pico's bouts without the LEDs (its plans, the page's
		# drawing and the session it starts)
		if self.devices is not None and self.devices.pico is not None:
			self.devices.pico.Switch(dict({"LEDS": 0} if self.switches.get("photometry") is False else {},
				**({"CAMERA": 0} if self.switches.get("video") is False else {})))
			self.lengths = self.devices.Lengths()
		# Probe off: SpikeGLX's OneBoxes alone (its devices and the disk check's rate), and no Live ephys card
		if self.devices is not None and self.devices.sglx is not None:
			self.devices.sglx.Switch(self.switches.get("probe") is not False)
		if self.switches.get("probe") is False and getattr(self, "ephys", None) is not None:
			self.ephys.Close()
		# Video off: no camera pulses, so the card counts no camera frames (they would all be -1)
		if getattr(self, "ephys", None) is not None:
			self.ephys.Frames(self.switches.get("video") is not False)

	def Ephys(self):
		# The page's Live ephys card, unless the Probe switch is off
		return None if getattr(self, "switches", {}).get("probe") is False else getattr(self, "ephys", None)

	def SetSwitch(self, name, on):
		# The page's switch (/switch), for this panel's next recordings; an error text, or None
		if name not in getattr(self, "switches", {}):
			return "This experiment has no switch called {!r}.".format(name)
		if name == "live" and not self.Video():
			return "Video is off: there are no cameras to track. Switch video on first."
		if self.session is not None or self.wanted is not None:
			return "A recording is running: the switches change for the next one."
		if not isinstance(on, bool):
			return "A switch is on (true) or off (false)."
		self.switches[name] = on
		self.SwitchDevices()
		Say("{}: {} for the next recording.".format(session.SWITCHES[name], "on" if on else "off"))
		self.checks = self.Checks()
		return None

	def Busy(self):
		# Why the experiment can't be changed now, or None
		if self.session is not None or self.wanted is not None:
			return "A recording is running: pick another experiment once it has ended."
		if self.AimOpen():
			return AIM_OPEN
		orphan = Orphan()
		if orphan:
			return "A recording an earlier panel started is still running ({}): stop it first.".format(orphan["folder"])
		if self.devices is not None:
			status = self.devices.Status()
			if (status.get("pico") or {}).get("alive") or (status.get("spikeglx") or {}).get("running"):
				return "The Pico or SpikeGLX is still running (Still running, on the page): stop it first."
		return None

	def CantUpdate(self):
		# Why campy can't be updated now, or None
		if self.session is not None or self.wanted is not None:
			return "A recording is running: update campy once it and the steps after it have ended."
		if self.copies.Pending():
			return "Recordings are still being copied: update campy once the copies are done."
		why = self.Busy()
		return why and why.replace("pick another experiment", "update campy")

	def ConfigsHere(self):
		# The panel's configs, which the new version must take as this one does, and the pythons they name
		paths = [self.config.path] + ([c["path"] for c in self.types.configs] if self.types is not None else [])
		configs = [path for n, path in enumerate(paths) if not any(Same(path, p) for p in paths[:n])]
		return configs, update.PythonsNamed(configs, self.args)

	def UpdateNow(self):
		# The page's Use it now: the panel closes, and Main hands over to the switch
		with self.lock:
			error = self.from_page.Now()
			if error is None:
				self.closing = True
		return error

	def Choose(self, path):
		# The page's Experiment list: record with another config of the folder; an error text, or None
		if self.types is None:
			return "This panel was opened with one config: open it with the folder of configs to pick another."
		c = self.types.Find(path)
		if c is None:
			return "No config {} in {}.".format(path, self.types.folder)
		with self.lock:
			why = self.Busy()
			if why:
				return why
			if not Same(c["path"], self.config.path):
				try:
					self.Use(c["path"])
				except (session.SessionError, pico.PicoError) as e:
					c["error"] = str(e)
					return "{} can't be used: {}".format(c["file"], e)
				c["error"] = None
				self.error = None
				Say("Experiment: {} ({}).".format(c["title"], c["path"]))
			self.types.Save(last=c["path"])
		return None

	def Favorite(self, path, on):
		if self.types is None:
			return "This panel was opened with one config."
		return self.types.Star(path, bool(on))

	def Rescan(self):
		if self.types is None:
			return "This panel was opened with one config."
		self.types.Scan()
		return None

	# ---------------------------------------------------------- before the start

	def Checks(self):
		"""[(level, text) or (level, text, action)]: "block" stops a start, "warn" only warns."""
		from campy import calibrate
		checks = []
		live = self.Live()
		self.doubt_at = calibrate.Now()
		self.doubt = LiveDoubt(live, self.doubt_at)
		# A switch off is remembered for the next panel too: said where it can't be missed
		if not self.Video():
			checks.append(("warn", "Video is off (Record, above): no cameras record, and no live tracking; the Pico's bouts "
				"(no camera pulses) and SpikeGLX are the recording. campy-session sends their alerts (the Pico, SpikeGLX, the disk)."))
		elif self.config.live is not None and live is None:
			checks.append(("warn", "Live tracking is switched off (Record, above): this recording runs without campy-live."))
		if getattr(self, "switches", {}).get("probe") is False:
			checks.append(("warn", "The probe is switched off (Record, above): SpikeGLX records the OneBox alone ({}).".format(
				self.devices.sglx.section["devices"] if self.devices is not None and self.devices.sglx is not None else "")))
		if getattr(self, "switches", {}).get("photometry") is False:
			checks.append(("warn", "Photometry is switched off (Record, above): the Pico's bouts run without the LEDs, and "
				"no LED power is asked for."))
		if live is not None:
			try:
				python, where = session.LivePython(live)
				found = session.CheckLiveEnv(python, dict(os.environ, **{str(k): str(v) for k, v in live["env"].items()}))
				problem = session.LiveEnvProblem(python, found, live["model"])
				if problem:
					checks.append(("block", problem))
				else:
					checks.append(("ok", "campy-live's environment: {} ({})".format(python, where)))
					other = session.OtherCampy(python, found)
					if other:
						checks.append(("warn", other))
			except session.SessionError as e:
				checks.append(("block", str(e)))
		if getattr(self, "picker", None) is not None and live is not None:
			checks += self.picker.Checks()
		animals = self.AnimalsCheck()
		if animals is not None:
			checks.append(animals)
		if live is not None and live.get("calibration"):
			checks.append(CalibrationCheck(live["calibration"], cage=(self.config.post or {}).get("cage"),
				shared=(self.config.post or {}).get("store_calibrations")))
		trigger = TriggerCheck(self.config.acquire, self.devices.pico if self.devices is not None else None,
			box=self.config.box)
		if trigger is not None:
			checks.append(trigger)
		calibrate_check = CalibrateCheck(self.config)
		if calibrate_check is not None:
			checks.append(calibrate_check)
		n, names = self.config.Cameras()
		if not self.Video():
			pass # no cameras record: said above
		elif self.devices is not None and self.devices.pico is not None:
			checks.append(("ok", "{} cameras ({})".format(n, ", ".join(names))))
		else:
			planned = self.config.Value("recTimeInSec", 0)
			checks.append(("ok", "{} cameras ({}), {} each (recTimeInSec)".format(n, ", ".join(names), Duration(planned))))
		if self.devices is not None:
			checks += self.devices.Checks(self.length)
		checks += LinuxCameraChecks(self.config)
		need = self.DiskCheck()
		if need is not None:
			checks.append(need)
			copy = self.CopyDiskCheck()
			if copy is not None:
				checks.append(copy)
			return checks
		free = self.Free()
		if free is not None:
			least = self.config.Value("alertDiskFreeGB", 20)
			try:
				least = float(least)
			except (TypeError, ValueError):
				least = 20.0
			checks.append(("warn" if free / 1e9 < least else "ok", "{:.0f} GB free where it records".format(free / 1e9)))
		return checks

	def DiskCheck(self):
		"""
		With a Pico: the disk the chosen length needs (its plan's SpikeGLX
		and videos, devices.Need) against the free space where it records,
		keeping stopAtFreeGB: (level, text, "disk"), "block" when it doesn't
		fit (a start then needs the page's confirm, disk_override), "warn"
		above 80% of the free space. None without a Pico, or when the plan or
		the free space can't be told (then the free space alone, as before).
		"""
		self.need = None
		if self.devices is None or self.devices.pico is None:
			return None
		try:
			_, folder, _ = self.devices.Length(self.length)
			need = self.devices.Need(self.length, self.config.Cameras()[0] if self.Video() else 0)
		except (session.SessionError, pico.PicoError):
			return None # the plan's own check says why
		free = self.Free(folder)
		if need is None or free is None:
			return None
		keep = Seconds(self.config.Value("stopAtFreeGB", 2)) or 0.0
		wanted = need["total_b"] + keep * 1e9
		self.need = (folder, need["total_b"]) # for the copy destination's check
		parts = []
		if self.devices.sglx is not None:
			parts.append("SpikeGLX {}: {:,.0f} s of open gate with its trigger margin, at {:g} MB/s".format(
				GB(need["spikeglx_b"]), need["gate_s"], float(self.devices.sglx.section["write_mb_s"])))
		parts.append("videos about {}, at {:g} MB/s a camera".format(GB(need["videos_b"]),
			float(self.config.panel["video_mb_s"])))
		how = "an estimate ({}; plus {:g} GB kept free, stopAtFreeGB)".format("; ".join(parts), keep)
		text = "Disk: this length needs about {} of the {} free".format(GB(need["total_b"]), GB(free))
		if wanted > free:
			return ("block", "{}: {} short, {}. Pick a shorter length, or add a data disk.".format(text, GB(wanted - free),
				how), "disk")
		return ("warn" if wanted > WARN_FRACTION * free else "ok", "{}, {}".format(text, how), "disk")

	def CopyDiskCheck(self):
		"""
		With a Pico, after DiskCheck: whether the copy destination (the
		page's "Copy each recording to") has room for this length's
		recording, (level, text, "copy-disk"): "warn" when it hasn't (a
		copy that runs out of space fails, the recording stays where it
		was made), "ok" otherwise. On the recording's own drive, it needs
		room for both. None without a destination, for an rsync address,
		or when either drive can't be told.
		"""
		to = self.CopyBox()
		if not getattr(self, "need", None) or not to or Remote(to):
			return None
		folder, need_b = self.need
		there, here = self.CopyDrive(to), Drive(folder or self.config.Value("videoFolder", "."))
		if there is None or here is None:
			return None
		free = there["free_gb"] * 1e9
		if SameDrive(there, here):
			text = "Copies: into {}, on the same drive as the recordings ({}): room for both, about {} of the {} " \
				"free".format(to, there["name"], GB(2 * need_b), GB(free))
			return ("warn" if 2 * need_b > free else "ok", text, "copy-disk")
		text = "Copies: into {} ({}), {} free; this length's recording is about {}".format(to, there["name"], GB(free),
			GB(need_b))
		if need_b > free:
			return ("warn", "{}: it doesn't fit, {} short. Make room there, or copy somewhere else.".format(text,
				GB(need_b - free)), "copy-disk")
		return ("ok", text, "copy-disk")

	def CopyBox(self):
		"""
		The folder in the page's "Copy each recording to" box, which Start
		copies into: what the page last said it holds (SetCopyBox), else,
		before it has, what the page fills it with (CopyDefault). "" when
		it is empty.
		"""
		to = self.copy_box if self.copy_box is not None else self.CopyDefault()
		return str(to or "").strip()

	def SetCopyBox(self, to):
		# From the page, when its box holds another folder: the copy destination's room checked again, in the checks it
		# has (not all of them: campy-live's environment takes seconds to check)
		self.copy_box = str(to or "").strip()
		if not getattr(self, "need", None):
			return None
		copy = self.CopyDiskCheck()
		checks = [c for c in self.checks if c[2:] != ("copy-disk",)]
		if copy is not None:
			at = next((i + 1 for i, c in enumerate(checks) if c[2:] == ("disk",)), len(checks))
			checks.insert(at, copy)
		self.checks = checks
		return None

	def CopyDrive(self, to):
		# A copy destination's Drive, or None: measured at most every DRIVE_FRESH_S (a network share can be slow)
		now = time.monotonic()
		if to not in self.drives or now - self.drives[to][0] > DRIVE_FRESH_S:
			self.drives[to] = (now, Drive(to) if os.path.isdir(to) else None)
		return self.drives[to][1]

	def Free(self, folder=None):
		where = os.path.abspath(str(folder or self.config.Value("videoFolder", ".")))

		while where and not os.path.isdir(where):
			parent = os.path.dirname(where)
			if parent == where:
				break
			where = parent
		try:
			return shutil.disk_usage(where).free
		except OSError:
			return None

	def Start(self, fields):
		# From the page (any thread): ask the main thread to start; an error text, or None
		with self.lock:
			if self.session is not None or self.wanted is not None:
				return "A recording is already running."
			if self.AimOpen():
				return AIM_OPEN
			orphan = Orphan()
			if orphan:
				return "A recording an earlier panel started is still running ({}): stop it first.".format(orphan["folder"])
			if self.devices is not None and self.devices.pico is not None:
				try:
					self.length = self.devices.Length(fields.get("length") or self.length)[0]
					if fields.get("pico_at"):
						devices.When(fields["pico_at"])
				except session.SessionError as e:
					return str(e)
			if self.Live() is not None:
				# The animal count the page shows (sent with Start; the panel's own when the page sends none); none with
				# live tracking switched off
				n, why = AnimalCount(fields["animals"]) if fields.get("animals") not in (None, "") else (self.animals, None)
				if why:
					return why
				self.animals = n
				fields = dict(fields, animals=n)
			else:
				fields = {k: v for k, v in fields.items() if k != "animals"}
			self.checks = self.Checks()
			# The disk check alone can be passed over, from the page's confirm that names the shortfall (data moved off
			# during the session, say); every other block can't
			blocks = [c[1] for c in self.checks if c[0] == "block" and not (fields.get("disk_override") and
				len(c) > 2 and c[2] == "disk")]
			if blocks:
				return "Can't start: " + "; ".join(blocks)
			# A calibration that may be wrong (calibrate.Doubt) starts only once a person has said so for this very start, in the
			# page's box that names it and why (calibration_ok: its id)
			from campy import calibrate
			doubt = self.doubt # (as Checks found it just now)
			if doubt and not calibrate.SaidYes(fields.get("calibration_ok"), doubt):
				return "Not started. {} {} Or press Start once more and choose to use it anyway.".format(doubt["says"], doubt["todo"])
			self.doubted, self.doubted_at = doubt, self.doubt_at
			if doubt:
				Say("Started with this calibration all the same (confirmed on the page): {}. {}".format(doubt["path"], doubt["says"]))
			if fields.get("disk_override") and any(c[0] == "block" for c in self.checks):
				Say("Started though the disk check says it doesn't fit (confirmed on the page): {}".format(next(
					c[1] for c in self.checks if c[0] == "block")))
			# The LED powers (panel.led_power), asked for by the page at Start: checked, kept for the next Start and saved
			# with the recording
			names = self.LedNames()
			if names:
				power, why = LedPower(names, fields.get("led_power"))
				if why:
					return why
				fields = dict(fields, led_power=power)
			# The page's "Copy each recording to": a folder this computer reaches, kept for the next panel too. For a
			# length with a copyTo of its own (pico.lengths), kept for that length alone (nothing to keep when the box
			# still holds that copyTo): the config's folder, which the other lengths start from, stays as it was
			to = str(fields.get("copy_to") or "").strip()
			problem = copyqueue.Problem(to, self.RecordsInto()) # the chosen length's own videoFolder, with a Pico
			if problem:
				return problem
			chosen = self.Chosen()
			if chosen and chosen.get("copyTo"):
				copyqueue.Remember(copyqueue.RememberFile(), self.config.path, None if to == chosen["copyTo"] else to,
					delete=bool(fields.get("copy_delete")), length=chosen["name"])
			else:
				copyqueue.Remember(copyqueue.RememberFile(), self.config.path, to, delete=bool(fields.get("copy_delete")))
			if fields.get("animals"):
				AnimalsRemember(AnimalsFile(), self.config.path, fields["animals"])
				ids = [a for a in str(fields.get("animal_ids") or "").replace(";", ",").split(",") if a.strip()]
				Say("Animals to track: {}{}".format(fields["animals"], " (the page has {} animal ID{})".format(len(ids),
					"" if len(ids) == 1 else "s") if ids and len(ids) != fields["animals"] else ""))
				if self.health is not None:
					self.health.animals = fields["animals"]
			if names:
				LedRemember(LedPowerFile(), self.config.path, fields["led_power"])
				Say("LED power, confirmed for this recording: {}".format("; ".join("{} {:g} mA, {:g} µW at the fiber tip".format(
					l["led"], l["driver_mA"], l["fiber_tip_uW"]) for l in fields["led_power"]["leds"])))
			if self.switches:
				# The switches as they stand: into session.json, and for this config's next panel
				fields = dict(fields, switches=self.Effective())
				SwitchesRemember(SwitchesFile(), self.config.path, self.switches)
				off = [session.SWITCHES[k] for k, v in self.switches.items() if not v]
				if off:
					Say("Switched off for this recording: {}.".format(", ".join(off)))
			if self.closing:
				return "The panel is closing."
			if getattr(self, "from_page", None) is not None:
				self.from_page.Cancel() # an update being prepared, or not said yes to: nothing was changed, and recording comes first
			self.close_when_copied = False # recording again: the page's earlier Close no longer stands
			self.wanted = fields
			self.error = None
		return None

	def CalibrationDoubt(self, folder, launcher):
		# For the page's banner and its box at Start: why the calibration may be wrong (calibrate.Doubt). While a recording
		# runs, of the one it started with; then of the one the next would use, or, with a calibration's own config, of the one
		# this recording gave
		from campy import calibrate
		if self.session is not None and getattr(self.session, "live_calibration", None):
			return self.session.calibration_doubt
		if self.Live() is not None:
			if self.session is not None or self.wanted is not None: # starting: the one Start asked about
				return getattr(self, "doubted", None)
			doubt = getattr(self, "doubt", None) # as the checks last found it
			return dict(doubt, asks=True) if doubt else None # (asks: Start needs a yes to it)
		if folder and (launcher or {}).get("calibrationRecording"):
			path = os.path.join(folder, calibrate.CALIBRATION)
			return calibrate.DoubtOf(path) if os.path.isfile(path) else None
		return None

	def Args(self, fields):
		# The experiment's fields, as campy-acquire's options for this run (session.json); with a Pico, the session's
		# length (recTimeInSec, from its plan) and folder
		args = list(self.args)
		if self.devices is not None:
			args += self.devices.Args(self.length)
		experiment = " ".join(str(fields.get("experiment") or "").split())
		if experiment:
			args += ["--experiment", experiment]
		ids = [a.strip() for a in str(fields.get("animal_ids") or "").replace(";", ",").split(",") if a.strip()]
		if ids:
			args += ["--animalIds", strictjson.dumps(ids)]
		notes = " ".join(str(fields.get("notes") or "").split())
		if notes:
			args += ["--notes", notes]
		every = fields.get("all_cameras")
		if isinstance(every, bool) and self.Video() and every != self.config.AllCameras():
			# The page's "Start only if every camera is ready", when it was changed
			args += ["--requireAllCameras", str(every)]
		# Into session.json's fields, with the config's own (sessionFields): the LED powers, the animal count, the switches
		more = {}
		if isinstance(fields.get("led_power"), dict):
			more["ledPower"] = fields["led_power"]
		if fields.get("animals"):
			more["liveAnimals"] = fields["animals"]
		if isinstance(fields.get("switches"), dict) and fields["switches"]:
			more["switches"] = fields["switches"]
		if more:
			own = self.config.Value("sessionFields", {})
			args += ["--sessionFields", strictjson.dumps(dict(own if isinstance(own, dict) else {}, **more))]
		return args

	def LedNames(self):
		# panel.led_power: the LEDs whose power the page asks for at Start
		if getattr(self, "switches", {}).get("photometry") is False:
			return [] # photometry switched off: no LED lights
		names = self.config.panel.get("led_power") or []
		return [str(n) for n in names] if isinstance(names, list) else []

	# ---------------------------------------------------------- while it records

	def Stop(self, level, mode="now"):
		s = self.session
		if s is None:
			return "Nothing is recording."
		if s.StopStarting(level):
			# Before campy-acquire has started (SpikeGLX's run and RECORDER starting, campy-live loading its models,
			# campy-box setting its board up): the start ends with nothing recorded, as at Ctrl-C. Before December 2026
			# this Stop found no campy-acquire ("campy-acquire isn't running."), or, with a Pico, SpikeGLX or RECORDER,
			# waited for campy-acquire's loop: either way the recording started
			Say("Stop asked from the page before the recording started: nothing is recorded.")
			return None
		if self.devices is not None and level == 1:
			# The Pico (after its bout, or now), then campy, then SpikeGLX: from the session's main thread
			if mode not in ("bout", "now"):
				return "Stop after this bout, or now?"
			self.devices.Ask("stop", mode)
			Say("Stop ({}) asked from the page.".format("after this bout" if mode == "bout" else "now"))
			return None
		if not s.RequestStop(level):
			return None if s.stop_written >= level else "campy-acquire isn't running."
		Say("Stop{} asked from the page.".format(" now" if level == 2 else ""))
		return None

	def StopOrphan(self, now=False):
		orphan = Orphan()
		if orphan is None:
			return "No earlier recording is running."
		try:
			stopfile.Write(orphan["stop"], now=now)
		except OSError as e:
			return "Could not write its stop file: {}".format(e)
		Say("Stop{} asked of the earlier recording in {}.".format(" now" if now else "", orphan["folder"]))
		return None

	def StartPico(self, at):
		s = self.session
		if self.devices is None or self.devices.pico is None:
			return "No Pico in this config."
		if s is None or s.state != "recording":
			return "campy isn't recording yet."
		if at:
			try:
				at = devices.When(at)
			except session.SessionError as e:
				return str(e)
		else:
			why = self.devices.CanStartPico(s)
			if why:
				return why
		self.devices.Ask("start-pico", at or None)
		return None

	def StopLeft(self, what):
		# The Pico's session or SpikeGLX's run, left running (campy failed, or the panel's window was closed)
		if self.devices is None:
			return "No Pico or SpikeGLX in this config."
		if self.session is not None:
			return "A recording is running: use Stop."
		return self.devices.StopLeft(what)

	def PauseUpdates(self):
		from campy import winsetup
		seconds = self.devices.Length(self.length)[2]["ends_s"] if self.devices is not None and self.devices.pico \
			is not None else float(self.config.Value("recTimeInSec", 0) or 0)
		ok, said = winsetup.PauseUpdates(winsetup.Days(seconds))
		Say("Pause Windows Update: {}".format(said))
		self.checks = self.Checks()
		return None if ok else "Windows Update was not paused: {}".format(said)

	def LinuxSetup(self):
		# The Linux camera checks' Fix button: campy-linux-setup as root, through the desktop's password window
		from campy import linuxsetup
		ok, said = linuxsetup.Elevate()
		Say("campy-linux-setup: {}".format(said))
		self.checks = self.Checks()
		return None if ok else "The cameras' settings were not made: {}".format(said)

	def OlderCalibration(self, name):
		# The calibration check's button: a person chooses the older calibration in place of the refused one in folder name,
		# the one the page showed. A new calibration, once it is made, is used as always
		from campy import calibrate
		if self.session is not None or self.wanted is not None:
			return "A recording is running: choose the calibration for the next one once it has ended."
		error = None
		try:
			calibrate.Newest((self.Live() or {}).get("calibration"))
		except calibrate.Refused as e:
			if os.path.basename(e.folders[0]) != name:
				error = "Nothing chosen: another calibration was refused since this page showed {}. Read the check again.".format(
					name)
			else:
				try:
					calibrate.SetAside(e)
					Say("Live tracking uses the older calibration {}, chosen on the page: {}".format(e.older[0], e.what))
				except (calibrate.CalibrateError, OSError) as problem:
					error = "The older calibration was not chosen: {}".format(problem)
		self.checks = self.Checks()
		return error

	def Models(self, body, scan=False):
		# The page's model pick ({set} or {centroid[, instance]}), or a look through panel.models again
		if self.picker is None:
			return "This config has no trained models to pick (live: model: sleap)."
		if self.Live() is None:
			return "Live tracking is switched off: switch it on to pick its models."
		if self.session is not None or self.wanted is not None:
			return "A recording is running: the models change for the next one."
		if scan:
			self.picker.Scan()
			error = None
		else:
			error = self.picker.Choose(body.get("centroid"), body.get("instance") if "instance" in body else None,
				body.get("set"))
		self.checks = self.Checks()
		return error

	def Bouts(self, body):
		# The page's bout settings ({values: {setting: value}}, or {reset: true} for the config's), for this panel's
		# recordings: every length's plan, the disk check and the checks again
		if self.devices is None or self.devices.pico is None:
			return "This config has no Pico."
		if self.session is not None or self.wanted is not None:
			return "A recording is running: the bout settings change for the next one."
		if body.get("reset"):
			self.devices.pico.page, self.devices.pico.spans, self.devices.pico.remembered, error = {}, {}, None, None
		else:
			values = body.get("values")
			if not isinstance(values, dict):
				return "No bout settings given."
			error = self.devices.pico.Choose(values)
		if error is None:
			pico.Remember(pico.RememberFile(), self.config.path, self.devices.pico.page) # for the next panel
		self.lengths = self.devices.Lengths()
		self.checks = self.Checks()
		return error

	def Close(self, leave=False):
		"""The page's Close. With copies still running, the panel closes by itself once they are done
		(close_when_copied); leave closes it now, and each folder not copied says how to copy it by hand."""
		if self.session is not None or self.wanted is not None:
			return "A recording is running: the panel closes once it has ended and you close it."
		if self.AimOpen():
			return "campy-aim is open (Aim cameras): close it first (Close campy-aim, or its window), then the panel."
		if self.copies.Pending() and not leave:
			if not self.close_when_copied:
				Say("Closing once the copies are done ({} left).".format(len(self.copies.Pending())))
			self.close_when_copied = True
			return None
		for job in self.copies.Leave():
			Say("Not copied: {} ({}).".format(job.folder, job.message))
		if self.copies.Pending(): # a copy already checked, finishing (post's logs, the delete): closes once it ends
			Say("Closing once the copy being finished ends.")
			self.close_when_copied = True
			return None
		self.closing = True
		return None

	def MakeCopyFolder(self, path):
		# The page's Create this folder, for a "Copy each recording to" folder that isn't there yet
		error = copyqueue.Create(path, self.RecordsInto())
		if not error:
			Say("Made the copy folder {} (Create this folder, on the page).".format(str(path).strip()))
		return error

	def CopyBusy(self, folder):
		# For the copies: why a recording's folder can't be deleted now (the panel records into it)
		s = self.session
		if s is not None and s.folder and os.path.normcase(os.path.abspath(s.folder)) == os.path.normcase(folder):
			return "a recording is being made into it"
		return ""

	def CopyDelete(self):
		# What the page's "Delete each recording from this computer once its copy is checked" starts from: as a page
		# last left it for this config, or the config's own post copy.delete_after_verify (off by default)
		remembered = copyqueue.RememberedDelete(copyqueue.RememberFile(), self.config.path)
		if remembered is not None:
			return remembered
		copy = (self.config.post or {}).get("copy") or {}
		return bool(copy.get("delete_after_verify")) if isinstance(copy, dict) else False

	def CopyTo(self):
		# What the page's box starts from: the folder this config's recordings were last copied into from a page, or
		# the config's own post copy.to
		remembered = copyqueue.Remembered(copyqueue.RememberFile(), self.config.path)
		if remembered is not None:
			return remembered
		copy = (self.config.post or {}).get("copy") or {}
		return str(copy.get("to") or "") if isinstance(copy, dict) else str(copy or "")

	def CopyDefault(self, length=None, typed=None):
		# What the page's box holds for a length (the chosen one by default): for one with a copyTo of its own
		# (pico.lengths), what a page's Start last had in the box for it, else that copyTo; else CopyTo's, the config's
		# folder. typed: copyqueue.RememberedLengths, when it has been read already
		chosen = self.Chosen(length)
		if chosen and chosen.get("copyTo"):
			if typed is None:
				typed = copyqueue.RememberedLengths(copyqueue.RememberFile(), self.config.path)
			return typed.get(chosen["name"], chosen["copyTo"])
		return self.CopyTo()

	def Chosen(self, length=None):
		# The session length (pico.lengths' entry) with these seconds, the chosen one by default; None without a Pico
		if self.devices is None or self.devices.pico is None:
			return None
		seconds = self.length if length is None else length
		return next((l for l in self.lengths if l["seconds"] == seconds), None)

	def Viewer(self):
		s = self.session
		if s is None or s.state != "recording":
			return "Nothing is recording."
		s.view_wanted = True # the main thread starts it (a child tied to this process must start from it)
		return None

	def Bookmark(self, note):
		s = self.session
		folder = s.folder if s is not None and s.folder else None
		if folder is None:
			return "Nothing is recording.", None
		if self.marks is None or self.marks.fallback != os.path.join(folder, bookmarks.BOOKMARKS):
			self.marks = bookmarks.Bookmarks(os.path.join(folder, bookmarks.BOOKMARKS), say=Say)
		cameras = self.health.Cameras()
		frames = [f for f, _ in cameras if f]
		mark = {"time": datetime.now().isoformat(" ", "milliseconds"), "host_ns": clock.HostNs(), "event": "mark",
			"note": " ".join(str(note or "").split()), "frame": min(frames) if frames else None, "cameras": cameras,
			"recording": folder}
		if self.marks.Add(mark) is None:
			return "Could not write the bookmark.", None
		Say("Bookmark {}, in {}.".format(bookmarks.MarkText(mark), mark["path"]))
		return None, mark

	# ---------------------------------------------------------- campy-aim (Aim cameras)

	def AimOpen(self):
		# campy-aim asked for from the page, or still running
		aim = getattr(self, "aim", None)
		return aim is not None and aim["state"] in ("starting", "open")

	def AimWhy(self):
		"""Why the page's Aim cameras can't start campy-aim now, or None."""
		if not self.Video():
			return "Video is off (Record, above): there are no cameras to aim. Switch video on first."
		if not self.config.Cameras()[0]:
			return "This experiment's config has no cameras (numCams) to aim."
		if self.config.panel.get("rig_lock") and not os.environ.get("RIG_JOB"):
			# The panel itself runs in the rig's lock job when a config asks for it (UnderRig), and campy-aim with it
			return "This experiment asks for the rig's lock (panel.rig_lock), and this panel doesn't hold it: open the " \
				"panel from its desktop icon, which takes it."
		return self.Busy()

	def Aim(self):
		# From the page (any thread): campy-aim with the config in use, started by the main thread; an error text, or None
		with self.lock:
			if self.AimOpen():
				return "campy-aim is already open: its window is on this computer's screen (in the taskbar if the " \
					"browser covers it)."
			why = self.AimWhy()
			if why:
				return why
			self.aim = {"state": "starting", "config": self.config.path, "started": None, "ended": None, "code": None,
				"reason": "", "log": None, "stop": None, "process": None, "tail": None, "closing": None}
			self.aim_wanted = True
		Say("Aim cameras, asked from the page: campy-aim with {}.".format(self.config.path))
		return None

	def AimStart(self):
		"""
		Starts the campy-aim the page asked for: from the main thread (Idle),
		tied to the panel (children.Child: it ends with the panel, so it never
		holds the cameras after it), its output into a log file of its own,
		shown in the panel's console as it comes.
		"""
		self.aim_wanted = False
		aim = self.aim
		if aim is None or aim["state"] != "starting":
			return
		logs = os.path.join(session.CampyFolder(), "logs")
		name = "campy-aim-{}".format(datetime.now().strftime("%Y%m%d-%H%M%S"))
		log, stop = os.path.join(logs, name + ".log"), os.path.join(logs, name + ".stop")
		command = AimCommand(aim["config"], self.args, stop)
		try:
			os.makedirs(logs, exist_ok=True)
			with open(log, "ab") as out:
				process = children.Child(command, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
					env=dict(os.environ, PYTHONUNBUFFERED="1"))
		except OSError as e:
			aim.update(state="ended", ended=time.time(), reason="campy-aim could not start: {}".format(e), log=log)
			Say(aim["reason"])
			return
		aim.update(state="open", started=time.time(), log=log, stop=stop, process=process,
			tail=session.Tail(log, "campy-aim"))
		Say("campy-aim is open (pid {}), its output in {}: Start waits until it is closed (Close campy-aim on the page, or its window).".format(
			process.pid, log))

	def AimCheck(self):
		# Whether campy-aim has ended: its exit code and, when it failed, why (AimReason). Any thread
		aim = getattr(self, "aim", None)
		if aim is None or aim["state"] != "open":
			return
		with self.lock: # the page's status and the main thread both look
			if aim["state"] != "open":
				return
			aim["tail"].Read()
			code = aim["process"].poll()
			if code is None:
				return
			aim["tail"].Read()
			reason = AimReason(aim["tail"].lines) if code else ""
			aim.update(state="ended", ended=time.time(), code=code, reason=reason)
			try:
				os.remove(aim["stop"]) # the page's Close campy-aim, once it has done its work
			except OSError:
				pass
		Say("campy-aim ended (exit code {}){}".format(code, ": " + reason.replace("\n", "; ") if reason else "."))

	def AimClose(self):
		# The page's Close campy-aim: its stop file, which campy-aim looks for 5 times a second and closes its
		# cameras on, as its window's close button does; an error text, or None
		aim = getattr(self, "aim", None)
		if aim is None or aim["state"] != "open":
			return "campy-aim isn't open."
		try:
			stopfile.Write(aim["stop"])
		except OSError as e:
			return "Could not ask campy-aim to close ({}): close its window on this computer's screen.".format(e)
		aim["closing"] = time.time()
		Say("Close campy-aim, asked from the page.")
		return None

	def AimEnd(self, wait=AIM_CLOSE_S):
		# The panel closing (Ctrl-C): a campy-aim still open closes with it, its cameras in order (its stop file),
		# else, after wait seconds, ended
		aim = getattr(self, "aim", None)
		self.aim_wanted = False
		if aim is None or aim.get("process") is None or aim["process"].poll() is not None:
			return
		Say("Closing campy-aim with the panel.")
		try:
			stopfile.Write(aim["stop"])
			aim["process"].wait(wait)
		except Exception: # OSError, subprocess.TimeoutExpired
			pass
		aim["process"].Close()

	def AimStatus(self):
		# The page's Aim cameras: campy-aim's state, or why it can't start
		self.AimCheck()
		aim = getattr(self, "aim", None)
		out = {"state": None, "why": None}
		if aim is not None:
			out.update({k: aim[k] for k in ("state", "config", "code", "reason", "log")}, closing=bool(aim.get("closing")),
				pid=aim["process"].pid if aim.get("process") is not None else None,
				started=session.Stamp(aim["started"]), ended=session.Stamp(aim["ended"]))
		if not self.AimOpen():
			out["why"] = self.AimWhy()
		return out

	# ---------------------------------------------------------- what the page shows

	def Status(self):
		s = self.session
		launcher = s.StatusDict() if s is not None and s.folder else self.last
		folder = (launcher or {}).get("folder")
		free = self.Free() if not folder else self.FreeAt(folder)
		now = time.time()
		if free is not None:
			self.disk.append((now, free))
		rate = None
		if len(self.disk) >= 2 and self.disk[-1][0] - self.disk[0][0] >= 10:
			rate = (self.disk[0][1] - self.disk[-1][1]) / (self.disk[-1][0] - self.disk[0][0])
		recording = RecordingStatus(folder) if folder else None
		open_, resolved = Alerts(folder) if folder else ([], [])
		# Once it has ended (its post steps too): what went wrong in it, until the next recording starts
		ended = folder and (s is None or s.state in ("post", "done", "failed", "stopped"))
		summary = self.summaries.Get(folder) if ended else None
		problems = list((launcher or {}).get("problems") or [])
		marks = [{"number": m["number"], "time": m["time"][11:19], "frame": m["frame"], "note": m["note"]}
			for m in reversed(self.marks.recent)] if self.marks is not None and folder and \
			self.marks.fallback.startswith(folder) else []
		state = "starting" if self.wanted is not None else (s.state if s is not None else "ready")
		if s is not None and state in ("done", "failed", "stopped"):
			state = "finishing" # the recording has ended, and the panel is letting go of it: Start can't take one yet
		typed = copyqueue.RememberedLengths(copyqueue.RememberFile(), self.config.path) if any(l.get("copyTo") for l in
			self.lengths) else {} # what the box last held for each length with a copy folder of its own
		# now: this computer's clock as the status was made, which the page counts its clocks on from between two
		# statuses (the Pico's time from its started, a copy's time left), so they tick every second
		return {"state": state, "now": round(now, 3), "rig": platform.node(), "config": self.config.path,
			"error": self.error, "version": getattr(self, "version", None),
			"update": self.updates.notice if getattr(self, "updates", None) is not None else None,
			"update_page": self.from_page.state if getattr(self, "from_page", None) is not None else None,
			"updated": update.Ended() if s is None else None,
			"versions": self.from_page.Versions() if getattr(self, "from_page", None) is not None else [],
			"types": self.types.Status(self.config.path) if getattr(self, "types", None) is not None else None,
			"orphan": Orphan() if s is None else None,
			"checks": [{"level": c[0], "text": c[1], "action": c[2] if len(c) > 2 else None} for c in self.checks +
				calibrationstore.Lines((self.config.post or {}).get("store_calibrations"))],
			"devices": (launcher or {}).get("devices") if s is not None and s.folder else
				self.devices.Status() if self.devices is not None else None,
			"lengths": [{"name": l["name"], "seconds": l["seconds"], "text": l["plan"].get("text") or l["plan"].get("error"),
				"videoFolder": l["videoFolder"], "copyTo": l.get("copyTo"),
				"copyBox": self.CopyDefault(l["seconds"], typed) if l.get("copyTo") else None} for l in self.lengths],
			"length": self.length,
			"bouts": self.BoutStatus(),
			"launcher": calibrationstore.InSteps(launcher), "health": self.health.snapshot, "recording": recording,
			# A calibration recording's coverage of its board, as campy-live-view last wrote it into the folder
			"coverage": boardcoverage.ReadReport(folder) if folder and launcher.get("calibrationRecording") else None,
			"calibration_doubt": self.CalibrationDoubt(folder, launcher),
			"models": self.picker.Status() if getattr(self, "picker", None) is not None and self.Live() is not None else None,
			"switches": [{"name": k, "label": session.SWITCHES[k], "on": v, "disabled": "video is off" if k == "live" and
				not self.Video() else None} for k, v in getattr(self, "switches", {}).items()],
			"video": self.Video(),
			"animals": {"value": self.animals, "config": self.ConfigAnimals(), "most": session.MOST_ANIMALS,
				"max_instances": session.LiveMaxInstances(self.config.live["args"])}
				if self.Live() is not None and getattr(self, "animals", None) else None,
			"disk": self.Disk(free, rate, s, folder or self.RecordsInto()),
			"alerts": {"open": open_, "resolved": resolved}, "problems": problems, "bookmarks": marks, "summary": summary,
			"copies": dict(self.copies.Status(), close_when_copied=self.close_when_copied),
			"fields": {"experiment": str(self.config.Value("experiment", "") or "").replace("None", ""),
				"animal_ids": ", ".join(str(a) for a in (self.config.Value("animalIds", []) or [])),
				"copy_to": self.CopyTo(), "copy_delete": self.CopyDelete(), "copy_box": self.copy_box,
				"all_cameras": self.config.AllCameras()},
			"led_power": {"leds": self.LedNames(), "last": LedRemembered(LedPowerFile(), self.config.path)}
				if self.LedNames() else None,
			"ephys": self.Ephys().Status() if self.Ephys() is not None else None,
			"aim": self.AimStatus()}

	def BoutStatus(self):
		# The page's bout settings box, with a Pico's bouts (none for a camera-only session)
		if self.devices is None or self.devices.pico is None:
			return None
		try:
			return self.devices.pico.PageStatus()
		except pico.PicoError as e:
			return {"error": str(e), "fields": [], "changed": [], "bout": None}

	def Disk(self, free, rate, s, where=None):
		"""
		The page's disk tile: the free space, and how long it lasts at the
		rate it fills (hours_left). With a Pico's session, what the rest of
		its plan still needs (plan_left_gb, devices.Need) in place of the
		hours: the rate before the Pico starts is the cameras' none at all,
		and SpikeGLX writes only while the gate is open. And each drive it
		involves (drives, for the page's pies): the one where (the
		recording's folder) is on, which the plan's estimate is counted
		against (SpikeGLX writes into the recording's folder too), then the
		copy destinations' drives.
		"""
		disk = {"free_gb": round(free / 1e9, 1) if free is not None else None, "hours_left": None, "plan_left_gb": None,
			"drives": []}
		try:
			left = self.devices.NeedLeft(self.config.Cameras()[0] if self.Video() else 0) if self.devices is not None and s is not None and \
				s.folder else None
		except (session.SessionError, pico.PicoError):
			left = None
		if left is not None:
			disk["plan_left_gb"] = round(left["total_b"] / 1e9, 1)
		elif free is not None and rate and rate > 1e5 and not (self.devices is not None and self.devices.pico is not None):
			disk["hours_left"] = round(free / rate / 3600, 1)
		disk["drives"] = self.Drives(where, disk["plan_left_gb"]) if where else []
		return disk

	def Drives(self, where, plan_gb=None):
		"""
		[{name, mount, total_gb, used_gb, free_gb, recording, copies,
		plan_gb}]: the drive where is on (recording true, with plan_gb, the
		rest of the plan's estimate), then each drive recordings are copied
		onto (copies true; the same drive as the recording's only marks it).
		A copy destination: the recording's own while it records, the ones
		still being copied, else the page's box (CopyBox); an rsync address
		has none.
		"""
		out = []
		here = Drive(where)
		if here is not None:
			out.append(dict(here, recording=True, copies=False, plan_gb=plan_gb))
		tos = [self.copy_to] if self.session is not None and self.copy_to else []
		tos += [j["to"] for j in self.copies.Status()["jobs"] if j["state"] in ("waiting", "copying")]
		if not tos and self.session is None:
			tos = [self.CopyBox()]
		for to in dict.fromkeys(str(t or "").strip() for t in tos): # in order, once each
			if not to or Remote(to):
				continue
			drive = self.CopyDrive(to)
			if drive is None:
				continue
			same = next((d for d in out if SameDrive(d, drive)), None)
			if same is not None:
				same["copies"] = True
			else:
				out.append(dict(drive, recording=False, copies=True, plan_gb=None))
		return out

	def RecordsInto(self):
		# Where the next recording goes: the chosen length's videoFolder (with a Pico), else the config's
		folder = None
		if self.devices is not None and self.devices.pico is not None:
			try:
				folder = self.devices.Length(self.length)[1]
			except (session.SessionError, pico.PicoError):
				pass
		return str(folder or self.config.Value("videoFolder", "."))

	@staticmethod
	def FreeAt(folder):
		try:
			return shutil.disk_usage(folder).free
		except OSError:
			return None

	# ---------------------------------------------------------- running it

	def Serve(self):
		panel = self
		from campy import panelpage
		self.tabs, self.tickets = Tabs(), updater.Tickets()

		class Handler(http.server.BaseHTTPRequestHandler):
			def log_message(self, *args):
				pass

			def Refused(self, query):
				# Why this request is refused ("key": not the page's key), or None
				if not LocalName(self.headers.get("Host")) or not LocalOrigin(self.headers.get("Origin")):
					return "this request is not from this computer's panel page: open the address campy-session printed"
				given = query.get("t", [""])[0] or self.headers.get("X-Campy-Token", "")
				if not (given.isascii() and secrets.compare_digest(given, panel.token)): # compare_digest: ASCII only
					return "key"
				return None

			def Send(self, code, body, kind="application/json"):
				data = body if isinstance(body, bytes) else strictjson.dumps(body).encode()
				self.send_response(code)
				self.send_header("Content-Type", kind)
				self.send_header("Content-Length", str(len(data)))
				self.send_header("Cache-Control", "no-store")
				self.end_headers()
				self.wfile.write(data)

			def do_GET(self):
				self.Safely(self.Get)

			def do_POST(self):
				self.Safely(self.Post)

			def Safely(self, handle):
				# A mistake in the panel answers 500 with what it was (and its traceback in the console), never a
				# dropped connection
				try:
					handle()
				except Exception as e:
					import traceback
					Say("Error answering {} {}:\n{}".format(self.command, urlparse(self.path).path, traceback.format_exc()))
					try:
						self.Send(500, {"error": "the panel failed: {}: {}".format(type(e).__name__, e)})
					except Exception:
						pass

			def Get(self):
				url = urlparse(self.path)
				query = parse_qs(url.query)
				why = self.Refused(query)
				if why == "key" and panel.tickets.Takes(self.path):
					return updater.ToPage(self, panel.token)
				if why == "key" and url.path == "/":
					# A tab from a panel with another key (an old tab the browser restored): a page that says so, not JSON
					return self.Send(403, panelpage.OLD_KEY.encode(), "text/html; charset=utf-8")
				if why:
					return self.Send(403, {"error": "this page's address has the wrong key: open the one campy-session "
						"printed" if why == "key" else why})
				if url.path == "/":
					return self.Send(200, panelpage.PAGE.encode(), "text/html; charset=utf-8")
				if url.path == "/ticket": # for a browser that is about to be started (updater.ForBrowser)
					return self.Send(200, {"ticket": panel.tickets.Give()})
				if url.path == "/status.json":
					# A tab's own polls say which tab asked, and whether it was on screen (Tabs)
					panel.tabs.Seen(query.get("tab", [""])[0], query.get("on", [""])[0] == "1")
					return self.Send(200, panel.Status())
				if url.path == "/tab.png":
					# The panel's sign, for a tab of it looking for it on another port (an image: the one thing a page
					# can tell apart from another port's answer without CORS)
					return self.Send(200, TAB_PNG, "image/png")
				if url.path == "/ephys.json":
					if panel.Ephys() is None:
						return self.Send(404, {"error": "no SpikeGLX in this config, or its probe switched off"})
					ask = "&".join("{}={}".format(k, v[0]) for k, v in query.items() if k != "t" and v and
						re.fullmatch(r"[\w,-]*", v[0]))
					code, body = panel.ephys.Ask("GET", "/snapshot?" + ask)
					return self.Send(code, dict(body, status=panel.ephys.Status()))
				if url.path.startswith("/thumb/") and url.path.endswith(".png"):
					try:
						png = panel.health.thumbs.get(int(url.path[7:-4]))
					except ValueError:
						png = None
					return self.Send(200, png, "image/png") if png else self.Send(404, {"error": "no frame yet"})
				return self.Send(404, {"error": "no such page"})

			def Post(self):
				url = urlparse(self.path)
				query = parse_qs(url.query)
				# The body read before anything is answered, a refusal too: on Windows a connection closed with its
				# request's body still unread is reset, and the browser (and the tests, now and then on GitHub's
				# Windows runner) saw the connection aborted instead of the panel's 403
				try:
					size = int(self.headers.get("Content-Length") or 0)
				except ValueError:
					size = None
				if size is not None and size < 0:
					size = None # read(-1) would wait for the connection to close
				data = self.rfile.read(size) if size else b""
				why = self.Refused(query)
				if why:
					return self.Send(403, {"error": "wrong key" if why == "key" else why})
				try:
					if size is None:
						raise ValueError("no Content-Length")
					body = json.loads(data or b"{}") if size else {}
				except ValueError:
					return self.Send(400, {"error": "not JSON"})
				if url.path == "/start":
					error = panel.Start(body)
				elif url.path == "/stop":
					error = panel.Stop(2 if body.get("now") else 1, body.get("mode") or "now")
				elif url.path == "/pico-start":
					error = panel.StartPico(body.get("at"))
				elif url.path == "/stop-left":
					error = panel.StopLeft(str(body.get("what")))
				elif url.path == "/update-skip":
					error = panel.updates.Skip()
				elif url.path == "/update": # the release that GitHub told this panel of: what the page sends is not read
					error = panel.from_page.Ask()
				elif url.path == "/update-use": # one that is on this computer: which, of the panel's own list
					error = panel.from_page.Ask(str(body.get("folder")))
				elif url.path == "/update-cancel":
					error = panel.from_page.Cancel()
				elif url.path == "/update-now":
					error = panel.UpdateNow()
				elif url.path == "/update-seen":
					error = update.Seen()
				elif url.path == "/pause-updates":
					error = panel.PauseUpdates()
				elif url.path == "/linux-setup":
					error = panel.LinuxSetup()
				elif url.path == "/older-calibration":
					error = panel.OlderCalibration(body.get("refused"))
				elif url.path == "/length":
					if panel.session is not None or panel.devices is None:
						error = "Not now."
					else:
						try:
							panel.length, error = panel.devices.Length(body.get("seconds"))[0], None
							panel.checks = panel.Checks()
						except session.SessionError as e:
							error = str(e)
				elif url.path == "/close":
					error = panel.Close(bool(body.get("leave")))
					if not error and not panel.closing:
						return self.Send(200, {"ok": True, "waiting": len(panel.copies.Pending())})
				elif url.path == "/stop-orphan":
					error = panel.StopOrphan(bool(body.get("now")))
				elif url.path in ("/ephys", "/ephys-scope", "/ephys-threshold"):
					if panel.Ephys() is None:
						return self.Send(404, {"error": "no SpikeGLX in this config, or its probe switched off"})
					if url.path == "/ephys":
						panel.ephys.Open() if body.get("open") else panel.ephys.Close()
						error = None
					else:
						code, answer = panel.ephys.Ask("POST", "/scope" if url.path == "/ephys-scope" else "/threshold", body)
						return self.Send(code, answer)
				elif url.path == "/viewer":
					error = panel.Viewer()
				elif url.path == "/aim":
					error = panel.Aim()
				elif url.path == "/aim-close":
					error = panel.AimClose()
				elif url.path == "/bookmark":
					error, mark = panel.Bookmark(body.get("note", ""))
				elif url.path == "/bouts":
					error = panel.Bouts(body)
				elif url.path == "/switch":
					error = panel.SetSwitch(body.get("name"), body.get("on"))
				elif url.path == "/animals":
					error = panel.SetAnimals(body.get("animals"))
				elif url.path == "/models":
					error = panel.Models(body)
				elif url.path == "/models-scan":
					error = panel.Models(body, scan=True)
				elif url.path == "/type":
					error = panel.Choose(body.get("path"))
				elif url.path == "/favorite":
					error = panel.Favorite(body.get("path"), body.get("on"))
				elif url.path == "/types-scan":
					error = panel.Rescan()
				elif url.path == "/copy-folder":
					error = panel.MakeCopyFolder(body.get("path"))
				elif url.path == "/check" and "copy_to" in body:
					error = panel.SetCopyBox(body.get("copy_to")) # the page's copy box holds another folder
				elif url.path == "/check":
					panel.checks, error = panel.Checks(), None
				else:
					return self.Send(404, {"error": "no such action"})
				if error and url.path == "/start" and copyqueue.Creatable(body.get("copy_to")):
					# The copy folder isn't there yet, though the folder it goes in is: the page offers to make it
					return self.Send(409, {"error": error, "create": str(body.get("copy_to")).strip()})
				return self.Send(409 if error else 200, {"error": error} if error else {"ok": True})

		for port in range(self.port, self.port + PORTS):
			try:
				server = PanelServer(("127.0.0.1", port), Handler)
				break
			except OSError:
				continue
		else:
			raise session.SessionError("No free port from {} to {} for the panel.".format(self.port,
				self.port + PORTS - 1))
		server.daemon_threads = True
		self.server, self.port = server, port
		threading.Thread(target=server.serve_forever, name="campy panel server", daemon=True).start()
		self.url = "http://127.0.0.1:{}/?t={}".format(port, self.token)
		return self.url

	def Run(self):
		lock = session.Lock().Take()
		release_ctrl_c = self.CatchCtrlC()
		try:
			self.health.Start()
			url = self.Serve()
			self.updates.Start()
			self.calibrations.Start()
			try:
				session.WriteJson(PanelFile(), {"pid": os.getpid(), "url": url, "config": self.opened, "started": datetime.now().astimezone().isoformat(timespec="seconds")}, private=True)
			except OSError as e:
				Say("Could not write {} ({}): a second launch won't find this panel.".format(PanelFile(), e))
			Say("The panel: {}".format(url))
			Say("Open it in this computer's browser (over Remote Desktop too); from another computer through an SSH "
				"tunnel: ssh -L {0}:127.0.0.1:{0} <this computer>. Ctrl-C here closes the panel when nothing records."
				.format(self.port))
			if self.browser:
				# Not in this thread: it waits a few seconds for a tab left open to come back (OpenTab)
				threading.Thread(target=self.OpenTab, args=(url,), name="campy panel tab", daemon=True).start()
			while True:
				try:
					pressed = self.Idle()
				except KeyboardInterrupt: # Python's own Ctrl-C, where the panel couldn't set its own (CatchCtrlC)
					pressed = True
				if pressed:
					return self.Interrupted()
				if self.closing:
					Say("Closed from the page.")
					return 0
				self.recording = True
				try:
					if self.pressed: # Ctrl-C as the page's Start came: not recorded
						raise KeyboardInterrupt
					self.Record()
				except KeyboardInterrupt:
					# Ctrl-C outside the recording itself (campy-session's own Ctrl-C handles that): as the next one
					# was set up, or once it had ended, while the checks for the next one ran (a Python started for
					# campy-live's environment, seconds on a busy computer). It used to end the panel with a traceback
					return self.Interrupted()
				finally:
					self.recording = False
		finally:
			self.updates.Stop()
			self.from_page.Cancel()
			self.calibrations.Stop()
			self.AimEnd()
			self.health.Stop()
			if getattr(self, "ephys", None) is not None:
				self.ephys.Shutdown()
			if getattr(self, "server", None) is not None:
				self.server.shutdown()
			try:
				with open(PanelFile()) as f:
					if strictjson.load(f).get("pid") == os.getpid():
						os.remove(PanelFile())
			except (OSError, ValueError, AttributeError):
				pass
			lock.Release()
			release_ctrl_c()

	def OpenTab(self, url, wait=TAB_WAIT_S):
		"""
		The page in the browser, unless a tab already shows it. A tab of the last panel (its page closed by Ctrl-C,
		rig_desktop.ps1's close for a rig job, a crash, or Chrome bringing its tabs back after a restart) asks for the
		status again once a second, with the same key, and on another port too (the page looks for its panel on the
		ports either side of its own). If one on screen asks within wait seconds, it shows this panel already and no tab
		is opened; otherwise one is, and the page's tabs out of sight give way to it (they close themselves). Opening
		one each time left a tab behind at each start: about two dozen of them on a rig on 15 December 2026, only the
		newest of which worked. True when it opened one.
		"""
		if self.tabs.WaitOnScreen(wait):
			Say("The panel's page is already open in the browser, on screen, so no new tab was opened. To open one "
				"anyway, double-click the campy recording icon again.")
			return False
		try:
			webbrowser.open(updater.ForBrowser(url))
		except Exception:
			pass
		return True

	def CatchCtrlC(self):
		"""
		While the panel is open, Ctrl-C with nothing recording only sets self.pressed, which Idle and Interrupted
		look at; while it records, it raises KeyboardInterrupt, as Python's own handler does. Python's own raised it
		at whichever instruction the main thread was on, and on Python 3.13 that could be the idle loop's jump back,
		which no handler covers: not the try around the loop, nor Run's finally. The panel then ended with a traceback,
		its lock, server and panel file left as they were (GitHub's Python 3.13 runner, 30 November 2026). Returns
		what puts the handler back. Not set outside the main thread, nor where Ctrl-C is ignored (IgnoreCtrlC, under
		the rig's lock) or already someone else's (campy/ctrlc.py, which campy-watch and campy-ephys serve use too).
		"""
		self.pressed, self.recording = False, False

		def pressed():
			if self.recording:
				raise KeyboardInterrupt
			self.pressed = True
		return ctrlc.Catch(pressed)

	def Idle(self):
		"""Waits, with nothing recording, for the page's Start or Close: True when Ctrl-C came instead."""
		while self.wanted is None and not self.closing and not self.pressed:
			if self.close_when_copied and not self.copies.Pending():
				self.closing = True
				break
			if getattr(self, "aim_wanted", False):
				self.AimStart() # the page's Aim cameras
			self.AimCheck()
			time.sleep(0.2)
		return self.pressed

	def Interrupted(self):
		# Ctrl-C with nothing recording: the page's copies not started are left (and said), the one being finished ends
		self.recording, self.pressed = False, False # a Ctrl-C from now on: only marked, as when idle (CatchCtrlC)
		for job in self.copies.Leave():
			Say("Not copied: {} ({}).".format(job.folder, job.message))
		try:
			if self.copies.Pending():
				# A copy checked already, its folder being deleted: let it end (Ctrl-C again: now)
				Say("Closing once the copy being finished ends (Ctrl-C again closes now).")
			while self.copies.Pending() and not self.pressed:
				time.sleep(0.2)
		except KeyboardInterrupt: # Python's own Ctrl-C, where the panel couldn't set its own
			pass
		Say("Closed.")
		return 0

	def Record(self):
		# One recording, in this (the main) thread: campy-session's Ctrl-C and its tied children need it
		fields, args = self.wanted, self.Args(self.wanted)
		copy_to = str(fields.get("copy_to") or "").strip()
		self.copy_to = copy_to
		try:
			pick = self.picker.Pick() if self.picker is not None and self.Live() is not None else None
			page = dict(self.devices.pico.page) if self.devices is not None and self.devices.pico is not None else None
			switches = fields.get("switches") or {}
			# The page's animal count, as if the config's live.animals said it (session-config.yaml marks it)
			live = dict(pick or {}, **({"animals": fields["animals"]} if fields.get("animals") else {}))
			config = session.Config(self.config_path, args, live=live, pico_set=page, switches=switches)
			# The page's box copies it, in the background, once it has ended: not the post copy step, which would keep
			# the next recording waiting
			config.post["copy"] = {}
			if page:
				Say("Bout settings from the page: {}".format(self.devices.PageText()))
			if pick:
				Say("Live models: centroid {}, instance {}".format(pick["centroid"], pick["instance"]))
				self.picker.Remember()
			if self.devices is not None:
				self.devices.config = config
				self.devices.Plan(self.length, fields.get("pico_at") or None)
			s = session.Session(config, lock=False, detached=True, devices=self.devices)
			s.calibration_ok, s.calibration_at = str(fields.get("calibration_ok") or ""), getattr(self, "doubted_at", None)
			self.session = s
			self.wanted = None
			s.Run()
		except session.SessionError as e:
			self.error = str(e)
			Say(str(e))
		finally:
			self.wanted = None
			if self.session is not None and self.session.folder:
				self.last = Ended(self.session.StatusDict())
				from campy import post
				nothing = post.NothingRecorded(self.session.folder)
				if copy_to and nothing:
					# A start that failed before the cameras opened: its folder holds only logs, and copied to the share
					# it was taken for a recording whose videos had been deleted (2026-12-17). Kept here, with its logs
					Say("Not copied into {}: {}. Its logs stay on this computer, in {}.".format(copy_to, nothing,
						self.session.folder))
				elif copy_to:
					# The computer kept awake while it copies as while it recorded: the recording's keepAwake
					self.copies.Add(self.session.folder, copy_to, delete=bool(fields.get("copy_delete")),
						keep_awake=bool(self.session.config.Value("keepAwake", True)))
			self.session = None
			self.copy_to = None
			self.checks = self.Checks()


def GB(n):
	# Bytes as the page says them: "7.5 GB", "2,910 GB"
	return "{:,.1f} GB".format(n / 1e9) if n < 9.95e9 else "{:,.0f} GB".format(n / 1e9)


def UsesFlir(config):
	# The config records from FLIR cameras (cameraMake "flir", alone or in a list of one per camera)
	make = config.Value("cameraMake", "")
	return "flir" in ([str(m).lower() for m in make] if isinstance(make, (list, tuple)) else [str(make).lower()])


def LinuxCameraChecks(config, sysfs_root="/sys", dev_root="/dev"):
	"""
	On Linux, with FLIR cameras: campy/linuxsetup.py's checks (each FLIR
	camera plugged in can be opened by this user; USB buffer memory 1000 MB),
	with the action "linux-setup" for the page's Fix button. A camera that
	can't be opened stops the start, as the launch check would (a "warn"
	only when the config's preflight is "warn" or "off").
	"""
	if not UsesFlir(config):
		return []
	from campy import linuxsetup
	mode = config.Value("preflight", "error")
	strict = mode is not False and str(mode).lower() == "error"
	return [("warn" if level == "block" and not strict else level, text, action)
		for level, text, action in linuxsetup.Checks(sysfs_root, dev_root)]


def Duration(seconds):
	try:
		s = int(float(seconds))
	except (TypeError, ValueError):
		return "?"
	return "{}:{:02d}:{:02d}".format(s // 3600, s // 60 % 60, s % 60)


def RigPy(setting):
	"""The lock program that panel.rig_lock names, an external one such as a lab's rig.py: "auto" is rig.py in the
	rig's lock folder (RIG_ROOT, else its usual folder)."""
	if setting != "auto":
		return os.path.abspath(os.path.expanduser(setting))
	root = os.environ.get("RIG_ROOT") or ("C:\\campy_data\\live" if sys.platform == "win32" else
		os.path.expanduser("~/sleap-bench"))
	return os.path.join(root, "rig.py")


def IgnoreCtrlC():
	"""
	Ctrl-C in this window, from now on, does nothing: under rig.py it would
	reach rig.py too, which then ends its whole job (the panel, campy, the
	Pico's session program) before anything is stopped in order. Windows:
	the console's processed input off, so Ctrl-C is only a key; elsewhere
	SIGINT ignored, which every program started from here inherits.
	"""
	if sys.platform == "win32":
		import ctypes
		from ctypes import wintypes
		k32 = ctypes.WinDLL("kernel32", use_last_error=True)
		k32.GetStdHandle.restype = wintypes.HANDLE
		k32.GetStdHandle.argtypes = (wintypes.DWORD,)
		k32.GetConsoleMode.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
		k32.SetConsoleMode.argtypes = (wintypes.HANDLE, wintypes.DWORD)
		handle = k32.GetStdHandle(wintypes.DWORD(-10 & 0xFFFFFFFF)) # STD_INPUT_HANDLE
		mode = wintypes.DWORD()
		if k32.GetConsoleMode(handle, ctypes.byref(mode)):
			k32.SetConsoleMode(handle, mode.value & ~0x0001) # ENABLE_PROCESSED_INPUT
	else:
		import signal
		signal.signal(signal.SIGINT, signal.SIG_IGN)


def UnderRig(rig_lock, owner, name, argv):
	"""
	With panel.rig_lock: this panel run again under the rig's lock program (an
	external one, such as a lab's rig.py, run as rig.py run --log-dir <logs>
	<owner> <tag> -- <command>; held while the panel is open), unless it
	already runs in the rig's job (RIG_JOB).
	Its exit code, or None to go on here. name: the config's (or the
	folder's), for the job's tag.
	"""
	if not rig_lock or os.environ.get("RIG_JOB"):
		return None
	rig = RigPy(rig_lock)
	if not os.path.isfile(rig):
		raise session.SessionError("panel.rig_lock: {} isn't there (the rig's rig.py).".format(rig))
	logs = os.path.join(session.CampyFolder(), "logs")
	os.makedirs(logs, exist_ok=True)
	tag = "panel-{}-{}".format(name, datetime.now().strftime("%Y%m%d-%H%M%S"))
	Say("Taking the rig's lock ({}): the panel waits for the rig to be free, then holds it while it is open. Ctrl-C "
		"does nothing in this window: close the panel from its page.".format(rig))
	IgnoreCtrlC()
	import subprocess
	# SpikeGLX (or Open Ephys) started by hand beside the panel is part of the recording, not someone
	# else's: rig.py neither waits for it nor counts it (RIG_ALLOW; a rig.py from before it ignores this)
	allow = {k for k in os.environ.get("RIG_ALLOW", "").split(",") if k.strip()} | {"ephys"}
	updater.Left() # one from a panel that never got to it
	code = subprocess.call([session.Python(), rig, "run", "--log-dir", logs, owner or "panel", tag, "--",
		session.Python()] + session.AcquireOptions() + ["-m", "campy.session", "panel"] + list(argv), env=dict(os.environ, RIG_ALLOW=",".join(sorted(allow)),
		**{updater.OUTER_ENV: "1"}))
	command = updater.Left() # the page's Update now: the panel has closed, and the lock is free
	return code if command is None else updater.HandOver(command)


def OpensAgain(p, argv, rig_lock, owner):
	"""
	Tells the page's Update how this panel is opened again after it, and, under the rig's lock, the lock's own command: the
	update is a job of its own there, which doesn't wait in line (--no-wait): nothing is changed when somebody else has it.
	"""
	if os.environ.get("RIG_JOB") and not os.environ.get(updater.OUTER_ENV):
		return # in somebody's own job, which would end with this panel: the page says to update from a terminal
	cwd = os.getcwd()
	p.from_page.panel = lambda: {"port": p.port, "key": p.token, "cwd": cwd,
		"command": [session.Python(), "-P", "-m", "campy.session", "panel"] + list(argv)} # -P: the version in use by then
	if rig_lock and os.environ.get("RIG_JOB"):
		p.from_page.rig = [session.Python(), RigPy(rig_lock), "run", "--no-wait", "--log-dir", os.path.join(session.CampyFolder(),
			"logs"), owner or "panel", "campy-update-{}".format(datetime.now().strftime("%Y%m%d-%H%M%S"))]


def Main(argv=None):
	p = argparse.ArgumentParser(prog="campy-session panel", description="Record from a page in the browser: Start, "
		"each camera's health, disk space, bookmarks, Stop (python -m pydoc campy.panel).",
		epilog="Any other --key value is campy-acquire's, for every recording the panel starts.")
	p.add_argument("config", help="the config, as for campy-session run; or a folder of configs: one panel for all of "
		"them, with an Experiment list on its page")
	p.add_argument("--port", type=int, default=PORT, help="the page's port on 127.0.0.1 (the next free one if taken)")
	p.add_argument("--no-browser", action="store_true", help="only print the page's address")
	p.add_argument("--new-key", action="store_true", help="a new key for the page's address (by default the last "
		"panel's is used again, so a tab left open keeps working): tabs with the old one stop working")
	argv = sys.argv[1:] if argv is None else list(argv)
	args, rest = p.parse_known_args(argv)
	installer = updater.Open()
	if installer is not None: # a switch between versions of campy is under way: its page, which opens the panel afterwards
		Say("campy's version is being changed: {}".format(installer))
		if not args.no_browser:
			try:
				webbrowser.open(updater.ForBrowser(installer))
			except Exception:
				pass
		return 0
	running = Running()
	if running is not None:
		# Opened again (the desktop icon, its page closed): that panel's page, not a second panel
		Say("The panel is already open (pid {}): {}".format(running["pid"], running["url"]))
		if running.get("config") and not Same(args.config, running["config"]):
			Say("It was opened with {}, not {}: close it (Close the panel, on its page) to open the panel with "
				"this one.".format(running["config"], os.path.abspath(args.config)))
		if not args.no_browser:
			# Always a tab, even if one shows the panel (it may be behind other windows): the page's other tabs
			# give way to the new one, so one is left
			try:
				webbrowser.open(updater.ForBrowser(running["url"]))
			except Exception:
				pass
		return 0
	try:
		if os.path.isdir(args.config):
			rig_lock, owner = Types(args.config, rest).RigLock()
			name = os.path.basename(os.path.normpath(os.path.abspath(args.config)))
		else:
			config = session.Config(args.config, rest)
			rig_lock, owner = config.panel["rig_lock"], config.panel["owner"]
			name = os.path.splitext(os.path.basename(config.path))[0]
		code = UnderRig(rig_lock, owner, name, argv)
		if code is not None:
			return code
		p = Panel(args.config, rest, port=args.port, browser=not args.no_browser, new_key=args.new_key)
		OpensAgain(p, argv, rig_lock, owner)
		code, command = p.Run(), p.from_page.command
		if command is None:
			return code
		if os.environ.get(updater.OUTER_ENV):
			updater.LeaveFor(command)
			return code
		return updater.HandOver(command)
	except session.SessionError as e:
		print("campy-session panel: {}".format(e), file=sys.stderr)
		return 1
