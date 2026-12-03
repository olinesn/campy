"""
campy-flir-reset: reset FLIR USB3 cameras that a computer's restart left at
their USB 2 throughput limit.

	campy-flir-reset

A Blackfly S sets its USB throughput limit (DeviceLinkThroughputLimit) to 43
MB/s whenever it connects at USB 2 speed (FLIR's release notes for firmware
1808, item F-300). A computer's restart leaves its USB ports powered, so a
camera left plugged in keeps running, and the computer's startup connects it
at USB 2 and then moves it to USB 3: the camera keeps the USB 2 limit until
it is reset or unplugged. Every program then sees 43 MB/s, which holds a
1280x1024 Mono8 camera to 32.8 fps instead of 170, although all of its saved
settings say 380. campy raises such a limit itself (cameraLinkLimitMBps), but
SpinView and other programs do not. Shutting down and switching on did not
leave it on the computer where it was measured, which cut the ports' power.

This checks every FLIR camera and resets each one that is on a USB 3 link
with a limit of at most USB 2's 480 Mbit/s (60 MB/s). A reset (DeviceReset) is
the same as unplugging the camera: it restarts with its saved settings, limit
included. A camera that saved a limit that low is reset too, and comes back
with it; that costs a few seconds and changes nothing. Cameras on a USB 2 link,
and models without the setting, are left alone.

Run it once after the computer starts, before anything opens the cameras: on
Linux, from a systemd service (see docs/flir.md). Exits 1 if a camera did not
come back on USB 3 after its reset.

	campy-flir-reset --library aravis|spinnaker

It talks to the cameras through Spinnaker (PySpin) where PySpin is installed,
and otherwise through the open-source Aravis library (flirBackend "aravis"),
so a computer without Spinnaker needs nothing else; --library picks one. On
Windows each library sees only the cameras on its own driver (Aravis:
WinUSB). Through Aravis the link is the camera's own DeviceLinkSpeed (500
MB/s on USB 3's 5 Gbit/s), where Spinnaker names it (DeviceCurrentSpeed).

	campy-flir-reset --gige off|on

turns Spinnaker's search for GigE cameras off or on (for the user who runs
it; on Windows, for the whole computer), and touches no camera. Each time a program starts Spinnaker
(System.GetInstance), Spinnaker broadcasts for GigE Vision cameras on every
network interface and waits about 0.25 s on each, one after another: 0.95 s
on the EVO-X2, with three, in campy-acquire and again in each camera process.
A computer whose FLIR cameras are all USB3 spends that on cameras it does not
have; with it off, campy-acquire was ready to trigger in 0.99 s instead of
2.86. It is Spinnaker's own setting (EnumerateGEVInterfaces), which Spinnaker
4.0 and newer keep: on Linux for the user, in
~/.config/spinnaker/GenTLSysReg.ini, and on Windows for every user of the
computer, in C:\\ProgramData\\Spinnaker\\Shared\\GenTLSysReg.ini. So while it is
off, no program that user runs (on Windows, no program on the computer) finds
a GigE camera, SpinView included.
"""

import argparse, gc, getpass, os, sys, time
try:
	import PySpin
except ImportError: # no Spinnaker here: Aravis, if it is installed (--library)
	PySpin = None

from campy.utils.utils import Say, ErrorText

USB2_MAX = 60_000_000 # bytes/s: USB 2's 480 Mbit/s. No limit a camera sets for USB 2 is above it.
WAIT_S = 30           # for cameras to show up after the computer starts, and after a reset
SETTLE_S = 2          # after the resets, before looking for the cameras again
FLIR_VENDORS = ("1e10", "1724") # USB vendor IDs: Point Grey / FLIR, and FLIR's newer one
GIGE_NODE = "EnumerateGEVInterfaces" # on the System's node map: Spinnaker 3.2 and newer


def ConnectedFlirDevices(root="/sys/bus/usb/devices"):
	# How many FLIR USB devices the (Linux) kernel has connected; 0 elsewhere
	count = 0
	try:
		devices = os.listdir(root)
	except OSError:
		return 0
	for dev in devices:
		try:
			with open(os.path.join(root, dev, "idVendor")) as f:
				count += f.read().strip() in FLIR_VENDORS
		except OSError:
			pass
	return count


def Read(nodemap, name, kind):
	# The named node's value, or None where the camera has no such node or cannot read it
	node = nodemap.GetNode(name)
	if node is None:
		return None
	node = kind(node)
	if not PySpin.IsAvailable(node) or not PySpin.IsReadable(node):
		return None
	if kind is PySpin.CEnumerationPtr:
		return node.GetCurrentEntry().GetSymbolic()
	return node.GetValue()


def Link(cam):
	# (serial number, link speed, throughput limit) of a camera; the limit is
	# read only on a USB 3 link, and is None where the camera has none
	tl = cam.GetTLDeviceNodeMap()
	serial = Read(tl, "DeviceSerialNumber", PySpin.CStringPtr)
	speed = Read(tl, "DeviceCurrentSpeed", PySpin.CEnumerationPtr) or "unknown"
	if not speed.startswith("SuperSpeed"):
		return serial, speed, None
	cam.Init()
	try:
		limit = Read(cam.GetNodeMap(), "DeviceLinkThroughputLimit", PySpin.CIntegerPtr)
	finally:
		cam.DeInit()
	return serial, speed, limit


def Cameras(system, want):
	# The camera list, once it has at least `want` cameras or WAIT_S has passed
	deadline = time.time() + WAIT_S
	while True:
		system.UpdateCameras()
		cams = system.GetCameras()
		if cams.GetSize() >= want or time.time() > deadline:
			return cams
		cams.Clear()
		time.sleep(1)


def Reset(cam):
	cam.Init()
	PySpin.CCommandPtr(cam.GetNodeMap().GetNode("DeviceReset")).Execute()
	try:
		cam.DeInit()
	except PySpin.SpinnakerException:
		pass # the camera has already gone


def WaitBack(system, serial):
	# (link speed, throughput limit) of a camera once it is back from its
	# reset, or (None, None) if it is not back within WAIT_S
	deadline = time.time() + WAIT_S
	while time.time() < deadline:
		system.UpdateCameras()
		cams = system.GetCameras()
		cam = cams.GetBySerial(serial)
		try:
			if cam.IsValid():
				return Link(cam)[1:]
		except PySpin.SpinnakerException:
			pass # still starting up
		finally:
			del cam
			cams.Clear()
		time.sleep(1)
	return None, None


def MB(limit):
	return "{:.0f} MB/s".format(limit / 1e6)


def Check(serial, speed, limit):
	# Says what a camera's link is; whether it needs a reset (a USB 3 link with USB 2's limit)
	if limit is None:
		Say("{}: {} link, left alone.".format(serial, speed))
		return False
	if limit > USB2_MAX:
		Say("{}: {} link, throughput limit {}.".format(serial, speed, MB(limit)))
		return False
	Say("{}: {} link, but throughput limit {}, as on USB 2: resetting it.".format(serial, speed, MB(limit)))
	return True


def Afterwards(stuck, wait_back):
	# Each reset camera once it is back (wait_back(serial): its link speed and limit, or None, None): exit code
	time.sleep(SETTLE_S) # until the reset cameras have left the list
	failed = 0
	for serial, before in stuck.items():
		speed, limit = wait_back(serial)
		if speed is None:
			Say("{}: not back {} s after its reset.".format(serial, WAIT_S))
			failed += 1
		elif limit is None:
			Say("{}: back on a {} link.".format(serial, speed))
			failed += 1
		elif limit == before:
			Say("{}: back on a {} link, throughput limit {}: the limit it saved.".format(serial, speed, MB(limit)))
		else:
			Say("{}: back on a {} link, throughput limit {}.".format(serial, speed, MB(limit)))
	return 1 if failed else 0


def Run(system):
	connected = ConnectedFlirDevices()
	cams = Cameras(system, connected)
	found = cams.GetSize()
	if found < connected:
		Say("{} FLIR USB device(s) connected, but Spinnaker sees {}: is the udev rule that gives "
			"them to group flirimaging in place?".format(connected, found))
	if found == 0:
		Say("No FLIR cameras.")
		cams.Clear()
		return 0
	stuck = {}
	for i in range(found):
		cam = cams[i]
		try:
			serial, speed, limit = Link(cam)
			if Check(serial, speed, limit):
				Reset(cam)
				stuck[serial] = limit
		except PySpin.SpinnakerException as e:
			Say("Camera {}: {}".format(i, e))
		del cam
	cams.Clear()
	if not stuck:
		return 0
	return Afterwards(stuck, lambda serial: WaitBack(system, serial))


# ------------------------------------------------------------------ through Aravis (no Spinnaker)

def FlirVendor(name):
	# Aravis's vendor name for a FLIR camera: "FLIR", or "Point Grey Research" on older firmware (1608)
	name = (name or "").lower()
	return "flir" in name or "point grey" in name


def AravisCameras(module, want):
	# [(device ID, FLIR's serial number)] of the FLIR USB3 cameras Aravis lists, once there are at least
	# `want` or WAIT_S has passed. module: campy.cameras.flir_aravis (its Aravis, and its serial numbers)
	Aravis = module.Aravis
	deadline = time.time() + WAIT_S
	while True:
		Aravis.update_device_list()
		ids = [Aravis.get_device_id(i) for i in range(Aravis.get_n_devices())
			if Aravis.get_device_protocol(i) == "USB3Vision" and FlirVendor(Aravis.get_device_vendor(i))]
		if len(ids) >= want or time.time() > deadline:
			return [(device_id, module.GetSerialNumber(device_id)) for device_id in ids]
		time.sleep(1)


def AravisLink(Aravis, device_id):
	# (link speed, throughput limit) of a camera, opened briefly; the limit only on a USB 3 link, and None
	# where the camera has none. Aravis reads the camera's DeviceLinkSpeed (bytes/s), named here as Spinnaker
	# names its DeviceCurrentSpeed
	cam = Aravis.Camera.new(device_id)
	dev = cam.get_device()
	try:
		if dev.get_integer_feature_value("DeviceLinkSpeed") <= USB2_MAX:
			return "HighSpeed", None
		if dev.get_feature("DeviceLinkThroughputLimit") is None:
			return "SuperSpeed", None
		return "SuperSpeed", dev.get_integer_feature_value("DeviceLinkThroughputLimit")
	finally:
		del dev, cam
		gc.collect() # let go of its USB interface now, before the reset or the next camera


def AravisReset(Aravis, device_id):
	cam = Aravis.Camera.new(device_id)
	dev = cam.get_device()
	try:
		dev.execute_command("DeviceReset")
	finally:
		del dev, cam
		gc.collect()


def AravisWaitBack(module, serial):
	# (link speed, throughput limit) of a camera once Aravis lists it again and it opens, or (None, None) if
	# it isn't back within WAIT_S
	deadline = time.time() + WAIT_S
	while time.time() < deadline:
		device_id = module.Find(serial) # lists the cameras again
		if device_id is not None:
			try:
				return AravisLink(module.Aravis, device_id)
			except Exception:
				pass # still starting up
		time.sleep(1)
	return None, None


def AravisRun(module=None):
	if module is None:
		from campy.cameras import flir_aravis as module # ImportError says how to install Aravis
	connected = ConnectedFlirDevices()
	devices = AravisCameras(module, connected)
	if len(devices) < connected:
		Say("{} FLIR USB device(s) connected, but Aravis sees {}: can you open them? campy-linux-setup gives "
			"them to you.".format(connected, len(devices)))
	if not devices:
		Say("No FLIR cameras.")
		return 0
	stuck = {}
	for device_id, serial in devices:
		try:
			speed, limit = AravisLink(module.Aravis, device_id)
			if Check(serial, speed, limit):
				AravisReset(module.Aravis, device_id)
				stuck[serial] = limit
		except Exception as e:
			Say("Camera {}: {}".format(serial, ErrorText(e)))
	if not stuck:
		return 0
	return Afterwards(stuck, lambda serial: AravisWaitBack(module, serial))


def GigeScope(user):
	# Whom the GigE search setting is kept for, and who then finds no GigE
	# camera: Spinnaker keeps it for the user on Linux, and on Windows for the
	# whole computer (C:\ProgramData\Spinnaker\Shared\GenTLSysReg.ini)
	if sys.platform == "win32":
		return "for every user of this computer", "no program on this computer"
	return "for user {}".format(user), "no program this user runs"


def SetGige(system, on):
	# Turns Spinnaker's search for GigE cameras on or off, for this user (on
	# Windows, this computer): the System's node map holds it, and Spinnaker
	# 4.0 and newer keep it
	scope, nobody = GigeScope(getpass.getuser())
	node = system.GetTLNodeMap().GetNode(GIGE_NODE)
	if node is None:
		Say("This Spinnaker has no {} setting: 3.2 and newer have it.".format(GIGE_NODE))
		return 1
	node = PySpin.CBooleanPtr(node)
	if PySpin.IsReadable(node) and node.GetValue() == on:
		Say("Spinnaker's search for GigE cameras was already {} {}.".format("on" if on else "off", scope))
		return 0
	if not PySpin.IsReadable(node) or not PySpin.IsWritable(node):
		Say("Spinnaker's {} setting cannot be changed here.".format(GIGE_NODE))
		return 1
	node.SetValue(on)
	if node.GetValue() != on:
		Say("Spinnaker did not take {} = {}.".format(GIGE_NODE, on))
		return 1
	if on:
		Say("Spinnaker's search for GigE cameras is on again {}: programs find GigE cameras, and "
			"Spinnaker takes about 0.25 s per network interface to start.".format(scope))
	else:
		Say("Spinnaker's search for GigE cameras is off {}: Spinnaker starts without waiting on each "
			"network interface, and {} finds a GigE camera, SpinView included, until "
			"campy-flir-reset --gige on.".format(scope, nobody))
	return 0


def Main(argv=None):
	parser = argparse.ArgumentParser(prog="campy-flir-reset",
		description="Reset FLIR USB3 cameras that a computer's restart left at their USB 2 throughput limit (43 MB/s).")
	parser.add_argument("--gige", choices=("off", "on"),
		help="instead, turn Spinnaker's search for GigE cameras off or on for this user, or on Windows for the "
		"whole computer (it costs about 0.25 s per network interface each time a program starts Spinnaker), "
		"and touch no camera")
	parser.add_argument("--library", choices=("auto", "spinnaker", "aravis"), default="auto",
		help="talk to the cameras through Spinnaker (PySpin) or the open-source Aravis library; auto (the "
		"default): Spinnaker where PySpin is installed, otherwise Aravis")
	args = parser.parse_args(argv)
	library = args.library
	if library == "auto":
		library = "spinnaker" if PySpin is not None else "aravis"
	if args.gige:
		if PySpin is None:
			Say("--gige is Spinnaker's own setting, and PySpin isn't installed here: there is nothing to turn "
				"{}.".format(args.gige))
			return 1
		library = "spinnaker"
	if library == "aravis":
		try:
			return AravisRun()
		except ImportError as e:
			Say(str(e))
			return 1
	if PySpin is None:
		Say("PySpin isn't installed here. Install Spinnaker and PySpin, or use the open-source Aravis library: "
			"campy-flir-reset --library aravis (docs/flir.md).")
		return 1
	system = PySpin.System.GetInstance()
	try:
		if args.gige:
			return SetGige(system, args.gige == "on")
		return Run(system)
	finally:
		system.ReleaseInstance()


if __name__ == "__main__":
	sys.exit(Main())
