"""
campy-linux-setup: the two root settings FLIR (Teledyne) USB3 Vision cameras
need on Linux, made without Spinnaker's installer, and the check that finds
them missing (campy-acquire's launch check, campy-session's panel).

1. Access to the cameras. Linux gives a USB device's node
   (/dev/bus/usb/BBB/DDD) to root only, unless a udev rule says otherwise.
   Spinnaker's installer writes one (40-flir-spinnaker.rules, group
   flirimaging); Ubuntu's Aravis packages ship none. campy's rule
   (tools/linux/39-campy-cameras.rules, the RULES below) gives each FLIR
   camera to whoever sits at the desktop (uaccess) and to the plugdev group
   (ssh and headless users).
2. USB buffer memory. Linux's usbfs_memory_mb is 16 MB unless raised; FLIR
   cameras need 1000, or frames are dropped. usbcore is built into Ubuntu's
   kernels, so an options line in /etc/modprobe.d never applies. The rule's
   second line raises it when a FLIR camera appears, at boot too; this
   command also raises it at once, so no restart is needed. The other way
   is the kernel command line (usbcore.usbfs_memory_mb=1000), as on the
   Jetson (docs/jetson.md).

Run as yourself: it asks for your password (sudo in a terminal; the
desktop's password window, pkexec, without one) and runs again as root. It
can be run again at any time: it changes only what isn't so yet, and never
touches another file (Spinnaker's rule stays as it is).

Only Python's standard library, so it also runs as a plain script:
python3 campy/linuxsetup.py.
"""

import argparse, os, shutil, stat, subprocess, sys

try:
	import grp, pwd
except ImportError: # Windows: preflight imports this module, whose checks say nothing there
	grp = pwd = None

RULES_NAME = "39-campy-cameras.rules"
RULES_DIR = "/etc/udev/rules.d"
SPINNAKER_RULES = "40-flir-spinnaker.rules"
SPINNAKER_GROUP = "flirimaging"
GROUP = "plugdev"
FLIR_VENDOR = "1e10"
USBFS = "/sys/module/usbcore/parameters/usbfs_memory_mb"
USBFS_MB = 1000
COMMAND = "campy-linux-setup"

# tools/linux/39-campy-cameras.rules holds the same text (tests/test_linuxsetup.py checks).
# Numbered 39, before Spinnaker's 40: where its rule is installed, its group still wins, so nothing changes for
# anyone who has access now. MODE := is final, so 50-udev-default's 0664 doesn't replace it.
# The RUN line keeps a larger value (or 0, no limit); $$ is udev's $.
RULES = """\
# campy: FLIR (Teledyne) USB3 Vision cameras on Linux, without Spinnaker's installer.
# Installed by campy-linux-setup into /etc/udev/rules.d/ (campy's docs/install.md).
#
# 1. The camera is yours if you sit at the desktop (uaccess), or are in the plugdev group
#    (ssh, headless). Numbered 39 so that Spinnaker's own 40-flir-spinnaker.rules, where
#    installed, still decides the group (flirimaging).
# 2. When a FLIR camera appears (at boot too), USB buffer memory goes to 1000 MB: Linux's
#    16 MB drops frames. A larger value, or 0 (no limit), is kept.
SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="1e10", TAG+="uaccess", GROUP="plugdev", MODE:="0660"
ACTION=="add", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="1e10", RUN+="/bin/sh -c 'f=/sys/module/usbcore/parameters/usbfs_memory_mb; v=$$(cat $$f); if [ $$v -ne 0 ] && [ $$v -lt 1000 ]; then echo 1000 > $$f; fi'"
"""

LINUX = sys.platform.startswith("linux")


# ------------------------------------------------------------------ what is so now (no root needed)

def ReadText(path):
	try:
		with open(path) as f:
			return f.read().strip()
	except OSError:
		return None


def FlirCameras(sysfs_root="/sys", dev_root="/dev"):
	"""Every FLIR USB device: [{name, product, serial, node}] (node: its /dev/bus/usb path)."""
	base = os.path.join(sysfs_root, "bus", "usb", "devices")
	try:
		names = sorted(os.listdir(base))
	except OSError:
		return []
	out = []
	for name in names:
		path = os.path.join(base, name)
		if ":" in name or (ReadText(os.path.join(path, "idVendor")) or "").lower() != FLIR_VENDOR:
			continue
		try:
			node = os.path.join(dev_root, "bus", "usb", "{:03d}".format(int(ReadText(os.path.join(path, "busnum")))),
				"{:03d}".format(int(ReadText(os.path.join(path, "devnum")))))
		except (TypeError, ValueError):
			node = None
		out.append({"name": name, "product": ReadText(os.path.join(path, "product")) or "FLIR camera",
			"serial": ReadText(os.path.join(path, "serial")), "node": node})
	return out


def UsbfsMB(path=USBFS):
	"""usbfs_memory_mb, or None when it can't be read."""
	try:
		return int(ReadText(path))
	except (TypeError, ValueError):
		return None


def UsbfsLow(mb):
	return mb is not None and 0 < mb < USBFS_MB # 0 is no limit


def NodeOwner(node):
	# (group name, mode text) of a device node
	try:
		st = os.stat(node)
	except OSError:
		return None, None
	try:
		group = grp.getgrgid(st.st_gid).gr_name
	except KeyError:
		group = str(st.st_gid)
	return group, stat.filemode(st.st_mode)


def Me():
	try:
		return pwd.getpwuid(os.getuid()).pw_name
	except KeyError:
		return str(os.getuid())


def JoinedSinceLogin(group, user=None):
	"""True when user is in group in /etc/group, but this process (started at login) doesn't have it yet."""
	user = user or Me()
	try:
		g = grp.getgrnam(group)
	except KeyError:
		return False
	return user in g.gr_mem and g.gr_gid not in os.getgroups()


def Name(cam):
	return "{} (serial {})".format(cam["product"], cam["serial"]) if cam["serial"] else cam["product"]


def Checks(sysfs_root="/sys", dev_root="/dev", usbfs=None):
	"""
	[(level, text, action)] for this Linux computer's FLIR cameras: "block"
	when one is plugged in but this user can't open it (its /dev/bus/usb node
	isn't writable), "warn" when usbfs_memory_mb is below 1000, "ok" for
	each that is fine. action "linux-setup" for the panel's button. Nothing
	elsewhere than Linux, or with no FLIR camera plugged in and enough USB
	memory.
	"""
	if not LINUX and sysfs_root == "/sys":
		return []
	out = []
	cams = FlirCameras(sysfs_root, dev_root)
	usable = []
	for cam in cams:
		node = cam["node"]
		if node is None or not os.path.exists(node):
			out.append(("warn", "{} is on the USB bus, but its device file ({}) is missing, so it can't be opened "
				"here.".format(Name(cam), node or "/dev/bus/usb/..."), None))
			continue
		if os.access(node, os.R_OK | os.W_OK):
			usable.append(cam)
			continue
		group, mode = NodeOwner(node)
		if group and group != "root" and JoinedSinceLogin(group):
			fix = ("You were added to the {} group after you logged in: log out and back in (or restart the "
				"computer), then try again.".format(group))
		else:
			fix = "Fix: run {} once (it asks for your password).".format(COMMAND)
		out.append(("block", "{} can't be opened by {}: its device file {} belongs to group {} ({}). {}".format(
			Name(cam), Me(), node, group, mode, fix), "linux-setup"))
	if usable:
		out.append(("ok", "{} FLIR camera{} that {} can open".format(len(usable), "" if len(usable) == 1 else "s",
			Me()), None))
	mb = UsbfsMB(usbfs or os.path.join(sysfs_root, "module", "usbcore", "parameters", "usbfs_memory_mb"))
	if UsbfsLow(mb):
		out.append(("warn", "USB buffer memory is {} MB (usbfs_memory_mb); FLIR cameras need {}, or they drop "
			"frames. Fix: run {} once (it asks for your password).".format(mb, USBFS_MB, COMMAND), "linux-setup"))
	elif mb is not None and cams:
		out.append(("ok", "USB buffer memory {}".format("unlimited (usbfs_memory_mb 0)" if mb == 0 else
			"{} MB".format(mb)), None))
	return out


# ------------------------------------------------------------------ the setup (as root)

def Run(cmd):
	try:
		out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
	except (OSError, subprocess.TimeoutExpired) as e:
		return False, str(e)
	return out.returncode == 0, (out.stdout + out.stderr).strip()


def InstallRules(rules_dir=RULES_DIR):
	"""Write campy's rule file unless it already says RULES: "installed", "updated" or "unchanged"."""
	path = os.path.join(rules_dir, RULES_NAME)
	old = None
	try:
		with open(path) as f:
			old = f.read()
	except OSError:
		pass
	if old == RULES:
		return "unchanged"
	os.makedirs(rules_dir, exist_ok=True)
	tmp = path + ".campy-new"
	with open(tmp, "w") as f:
		f.write(RULES)
	os.chmod(tmp, 0o644)
	os.replace(tmp, path)
	return "installed" if old is None else "updated"


def Groups(user):
	return [g.gr_name for g in grp.getgrall() if user in g.gr_mem] + [grp.getgrgid(pwd.getpwnam(user).pw_gid).gr_name]


def SetUp(user, rules_dir=RULES_DIR, usbfs=USBFS, run=Run, say=print, sysfs_root="/sys", dev_root="/dev"):
	"""The setup itself, as root. Returns True when every step worked."""
	ok = True
	said = []

	what = InstallRules(rules_dir)
	where = os.path.join(rules_dir, RULES_NAME)
	said.append({"installed": "Installed the camera rule: {}".format(where),
		"updated": "Updated the camera rule: {}".format(where),
		"unchanged": "The camera rule was already installed: {}".format(where)}[what])
	spinnaker = os.path.exists(os.path.join(rules_dir, SPINNAKER_RULES))
	if spinnaker:
		said.append("Spinnaker's own rule ({}) is installed too, and was left as it is: FLIR cameras stay in its "
			"{} group.".format(SPINNAKER_RULES, SPINNAKER_GROUP))

	# The group the rule names, on a system that lacks it
	try:
		grp.getgrnam(GROUP)
	except KeyError:
		done, out = run(["groupadd", "--system", GROUP])
		said.append("Made the {} group.".format(GROUP) if done else "Could not make the {} group: {}".format(GROUP, out))
		ok = ok and done

	before = UsbfsMB(usbfs)
	for cmd in (["udevadm", "control", "--reload-rules"],
			["udevadm", "trigger", "--action=add", "--subsystem-match=usb", "--attr-match=idVendor=" + FLIR_VENDOR],
			["udevadm", "settle", "--timeout=15"]):
		done, out = run(cmd)
		if not done:
			said.append("'{}' failed: {}".format(" ".join(cmd), out))
			ok = False
	after = UsbfsMB(usbfs)

	if UsbfsLow(after):
		try:
			with open(usbfs, "w") as f:
				f.write(str(USBFS_MB))
		except OSError as e:
			said.append("Could not raise USB buffer memory: {}".format(e))
			ok = False
	now = UsbfsMB(usbfs)
	if now is None:
		said.append("USB buffer memory: could not be read ({}).".format(usbfs))
	elif UsbfsLow(before) and not UsbfsLow(after):
		said.append("USB buffer memory: raised from {} to {} MB by the rule, when it saw your FLIR camera.".format(
			before, now))
	elif UsbfsLow(before):
		said.append("USB buffer memory: raised from {} to {} MB.".format(before, now))
	else:
		said.append("USB buffer memory: {} already.".format("unlimited" if now == 0 else "{} MB".format(now)))

	joined = []
	if user and user != "root":
		try:
			have = Groups(user)
		except KeyError:
			have = None
			said.append("No user named {}: no group was changed.".format(user))
			ok = False
		if have is not None:
			want = [GROUP] + ([SPINNAKER_GROUP] if spinnaker and GroupExists(SPINNAKER_GROUP) else [])
			for group in want:
				if group in have:
					said.append("{} is in the {} group already.".format(user, group))
					continue
				done, out = run(["usermod", "-aG", group, user])
				if done:
					joined.append(group)
					said.append("Added {} to the {} group.".format(user, group))
				else:
					said.append("Could not add {} to the {} group: {}".format(user, group, out))
					ok = False

	say("What campy-linux-setup did:")
	for line in said:
		say("  - " + line)
	say("")
	say("What is now true:")
	cams = FlirCameras(sysfs_root, dev_root)
	for cam in cams:
		group, mode = NodeOwner(cam["node"]) if cam["node"] else (None, None)
		say("  - {}: {} belongs to group {} ({}).".format(Name(cam), cam["node"], group, mode))
	if not cams:
		say("  - No FLIR camera is plugged in now. Each one you plug in gets the same access.")
	say("  - Whoever is logged in at this computer's desktop can use the cameras.")
	say("  - Members of the {} group can use them too, over ssh as well.".format(
		SPINNAKER_GROUP if spinnaker else GROUP))
	say("  - USB buffer memory is {}, and the rule raises it at every start once a FLIR camera "
		"is there.".format("unlimited" if now == 0 else "{} MB".format(now)))
	if joined:
		say("")
		say("One more step: {} must log out and back in (or restart the computer) before using the cameras from a "
			"terminal or over ssh. At the desktop they work now.".format(user))
	return ok


def GroupExists(name):
	try:
		grp.getgrnam(name)
		return True
	except KeyError:
		return False


# ------------------------------------------------------------------ the command

def Invoker():
	"""Who ran the command, when it now runs as root through sudo or pkexec."""
	if os.environ.get("SUDO_USER"):
		return os.environ["SUDO_USER"]
	if os.environ.get("PKEXEC_UID"):
		try:
			return pwd.getpwuid(int(os.environ["PKEXEC_UID"])).pw_name
		except (KeyError, ValueError):
			return None
	return None


def AsRoot(user, gui=None):
	"""The command that runs this file again as root, for user: sudo in a terminal, pkexec without one."""
	if gui is None:
		gui = not sys.stdin.isatty() and bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
	here = [sys.executable, os.path.abspath(__file__), "--user", user]
	if gui and shutil.which("pkexec"):
		return ["pkexec"] + here
	return ["sudo"] + here


def Elevate(gui=True, timeout=300):
	"""For the panel's Fix button: run the setup as root, asking with the desktop's password window. (ok, what it said)."""
	if not LINUX:
		return False, "Not Linux."
	cmd = AsRoot(Me(), gui=gui)
	if cmd[0] == "sudo":
		cmd.insert(1, "-n") # no terminal to ask in: fails at once without a cached password
	try:
		out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
	except (OSError, subprocess.TimeoutExpired) as e:
		return False, str(e)
	said = (out.stdout + out.stderr).strip()
	if out.returncode in (126, 127) and cmd[0] == "pkexec":
		said = ("The password window was closed, or this computer has none to show (an ssh login). Run {} in a terminal "
			"instead. {}".format(COMMAND, said)).strip()
	elif out.returncode and cmd[0] == "sudo":
		said = "Run {} in a terminal: it asks for your password. {}".format(COMMAND, said).strip()
	return out.returncode == 0, said[-1500:]


def Main(argv=None):
	parser = argparse.ArgumentParser(prog=COMMAND, description="Give this computer's users the FLIR cameras and the "
		"USB buffer memory they need, without Spinnaker's installer (Linux). Run it as yourself: it asks for your "
		"password.")
	parser.add_argument("--check", action="store_true", help="only say what is missing; change nothing")
	parser.add_argument("--user", help="the user to add to the cameras' group (default: you)")
	parser.add_argument("--gui", action="store_true", help="ask for the password in the desktop's window (pkexec)")
	args = parser.parse_args(argv)
	if not LINUX:
		print("{} is for Linux. On Windows, campy-session's panel checks Windows' own settings.".format(COMMAND))
		return 2
	if args.check:
		checks = Checks()
		for level, text, _ in checks:
			print("{:<5} {}".format({"block": "FAIL", "warn": "WARN", "ok": "OK"}[level], text))
		if not checks:
			print("No FLIR camera is plugged in, and USB buffer memory is enough.")
		return 1 if any(level != "ok" for level, _, _ in checks) else 0
	if os.geteuid() != 0:
		cmd = AsRoot(args.user or Me(), gui=True if args.gui else None)
		print("campy-linux-setup needs administrator rights: {}".format("the password window asks for your password."
			if cmd[0] == "pkexec" else "sudo asks for your password."), flush=True)
		try:
			return subprocess.call(cmd)
		except OSError as e:
			print("Could not run {}: {}".format(cmd[0], e))
			return 1
	return 0 if SetUp(args.user or Invoker()) else 1


if __name__ == "__main__":
	sys.exit(Main())
