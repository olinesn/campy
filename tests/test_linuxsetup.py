"""campy-linux-setup (campy/linuxsetup.py), its launch check and the panel's: against made-up sysfs and /dev trees."""

import os
import sys
import types

import pytest

from campy import linuxsetup, panel, preflight

# Linux's groups and device files, in made-up trees whose names have colons (Windows paths can't); the tests at the
# end run on Windows too
POSIX = pytest.mark.skipif(sys.platform == "win32", reason="Linux's groups and device files")

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = hasattr(os, "geteuid") and os.geteuid() == 0


def tree(tmp_path, cams=(("2-1", 2, 4, "Blackfly S BFS-U3-13Y3M", "24274378"),), usbfs="16", nodes=True):
	# sys/bus/usb/devices/<name>/... for each FLIR camera, sys/module/.../usbfs_memory_mb, dev/bus/usb/BBB/DDD
	sysfs, dev = tmp_path / "sys", tmp_path / "dev"
	base = sysfs / "bus" / "usb" / "devices"
	base.mkdir(parents=True)
	(base / "usb2").mkdir() # a root hub: no idVendor of FLIR's
	(base / "usb2" / "idVendor").write_text("1d6b\n")
	(base / "1-4").mkdir() # a mouse
	(base / "1-4" / "idVendor").write_text("046d\n")
	for name, bus, num, product, serial in cams:
		d = base / name
		d.mkdir()
		for key, value in (("idVendor", "1e10"), ("busnum", bus), ("devnum", num), ("product", product), ("serial",
				serial)):
			(d / key).write_text("{}\n".format(value))
		(base / (name + ":1.0")).mkdir() # its interface
		if nodes:
			node = dev / "bus" / "usb" / "{:03d}".format(bus) / "{:03d}".format(num)
			node.parent.mkdir(parents=True, exist_ok=True)
			node.write_text("")
	if usbfs is not None:
		p = sysfs / "module" / "usbcore" / "parameters"
		p.mkdir(parents=True)
		(p / "usbfs_memory_mb").write_text(usbfs + "\n")
	return str(sysfs), str(dev)


def test_rules_file_is_the_modules():
	with open(os.path.join(REPO, "tools", "linux", linuxsetup.RULES_NAME)) as f:
		assert f.read() == linuxsetup.RULES
	lines = [l for l in linuxsetup.RULES.splitlines() if l and not l.startswith("#")]
	assert len(lines) == 2
	assert 'ATTR{idVendor}=="1e10"' in lines[0] and 'TAG+="uaccess"' in lines[0] and 'GROUP="plugdev"' in lines[0]
	assert 'MODE:="0660"' in lines[0]
	assert lines[1].startswith('ACTION=="add"') and "usbfs_memory_mb" in lines[1] and "echo 1000" in lines[1]
	# Before Spinnaker's 40-flir-spinnaker.rules, whose group then wins where it is installed
	assert linuxsetup.RULES_NAME < linuxsetup.SPINNAKER_RULES


@POSIX
def test_flir_cameras_from_sysfs(tmp_path):
	sysfs, dev = tree(tmp_path, cams=(("2-1", 2, 4, "BFS 13Y3M", "1"), ("4-2.3", 4, 17, "BFS 28S5C", "2")))
	cams = linuxsetup.FlirCameras(sysfs, dev)
	assert [(c["name"], c["serial"], c["node"]) for c in cams] == [
		("2-1", "1", os.path.join(dev, "bus", "usb", "002", "004")),
		("4-2.3", "2", os.path.join(dev, "bus", "usb", "004", "017"))]


@POSIX
def test_checks_ok(tmp_path):
	sysfs, dev = tree(tmp_path, usbfs="1000")
	assert linuxsetup.Checks(sysfs, dev) == [("ok", "1 FLIR camera that {} can open".format(linuxsetup.Me()), None),
		("ok", "USB buffer memory 1000 MB", None)]


@POSIX
def test_checks_usbfs(tmp_path):
	sysfs, dev = tree(tmp_path, usbfs="16")
	warn = [c for c in linuxsetup.Checks(sysfs, dev) if c[0] == "warn"]
	assert len(warn) == 1 and "16 MB" in warn[0][1] and "campy-linux-setup" in warn[0][1] and warn[0][2] == "linux-setup"
	sysfs, dev = tree(tmp_path / "unlimited", usbfs="0")
	assert ("ok", "USB buffer memory unlimited (usbfs_memory_mb 0)", None) in linuxsetup.Checks(sysfs, dev)
	# No camera, enough memory: nothing to say; no camera, too little: still the warning
	sysfs, dev = tree(tmp_path / "none", cams=(), usbfs="1000")
	assert linuxsetup.Checks(sysfs, dev) == []
	sysfs, dev = tree(tmp_path / "none16", cams=(), usbfs="16")
	assert [c[0] for c in linuxsetup.Checks(sysfs, dev)] == ["warn"]


@POSIX
@pytest.mark.skipif(ROOT, reason="root can open any device file")
def test_checks_camera_not_writable(tmp_path, monkeypatch):
	sysfs, dev = tree(tmp_path, usbfs="1000")
	node = os.path.join(dev, "bus", "usb", "002", "004")
	os.chmod(node, 0o440)
	monkeypatch.setattr(linuxsetup, "NodeOwner", lambda n: ("flirimaging", "crw-rw----"))
	monkeypatch.setattr(linuxsetup, "JoinedSinceLogin", lambda g, user=None: False)
	checks = linuxsetup.Checks(sysfs, dev)
	assert checks[0][0] == "block" and checks[0][2] == "linux-setup"
	assert "Blackfly S BFS-U3-13Y3M (serial 24274378) can't be opened" in checks[0][1]
	assert node in checks[0][1] and "group flirimaging" in checks[0][1] and "run campy-linux-setup" in checks[0][1]
	# Added to the group, but this login doesn't have it yet: log out and in, not the setup again
	monkeypatch.setattr(linuxsetup, "JoinedSinceLogin", lambda g, user=None: True)
	text = linuxsetup.Checks(sysfs, dev)[0][1]
	assert "log out and back in" in text and "campy-linux-setup" not in text


@POSIX
def test_checks_missing_device_file(tmp_path):
	sysfs, dev = tree(tmp_path, usbfs="1000", nodes=False)
	checks = linuxsetup.Checks(sysfs, dev)
	assert checks[0][0] == "warn" and "device file" in checks[0][1]


@POSIX
def test_install_rules(tmp_path):
	rules = tmp_path / "rules.d"
	rules.mkdir()
	spinnaker = rules / linuxsetup.SPINNAKER_RULES
	spinnaker.write_text('SUBSYSTEM=="usb", ATTRS{idVendor}=="1e10", GROUP="flirimaging"\n')
	assert linuxsetup.InstallRules(str(rules)) == "installed"
	path = rules / linuxsetup.RULES_NAME
	assert path.read_text() == linuxsetup.RULES and oct(path.stat().st_mode & 0o777) == "0o644"
	assert linuxsetup.InstallRules(str(rules)) == "unchanged"
	path.write_text("# an older campy's\n")
	assert linuxsetup.InstallRules(str(rules)) == "updated"
	assert path.read_text() == linuxsetup.RULES
	assert spinnaker.read_text() == 'SUBSYSTEM=="usb", ATTRS{idVendor}=="1e10", GROUP="flirimaging"\n'
	assert sorted(os.listdir(rules)) == [linuxsetup.RULES_NAME, linuxsetup.SPINNAKER_RULES] # no temporary file left


def fake_setup(tmp_path, monkeypatch, groups, spinnaker=False, rule_sets_it=False, usbfs="16"):
	# SetUp with its commands recorded, not run; the rule's RUN line stood in for by rule_sets_it
	sysfs, dev = tree(tmp_path, usbfs=usbfs)
	usbfs_path = os.path.join(sysfs, "module", "usbcore", "parameters", "usbfs_memory_mb")
	rules = tmp_path / "rules.d"
	rules.mkdir(exist_ok=True)
	if spinnaker:
		(rules / linuxsetup.SPINNAKER_RULES).write_text("# Spinnaker's\n")
	ran, said = [], []

	def run(cmd):
		ran.append(cmd)
		if rule_sets_it and cmd[:2] == ["udevadm", "trigger"]:
			with open(usbfs_path, "w") as f:
				f.write("1000\n")
		if cmd[0] == "usermod":
			groups.append(cmd[2])
		return True, ""
	monkeypatch.setattr(linuxsetup, "Groups", lambda user: list(groups))
	monkeypatch.setattr(linuxsetup, "GroupExists", lambda name: True)
	monkeypatch.setattr(linuxsetup.grp, "getgrnam", lambda name: types.SimpleNamespace(gr_name=name, gr_mem=[]))
	ok = linuxsetup.SetUp("mouse", str(rules), usbfs_path, run=run, say=said.append, sysfs_root=sysfs, dev_root=dev)
	return ok, ran, "\n".join(said), usbfs_path


@POSIX
def test_setup(tmp_path, monkeypatch):
	groups = ["mouse"]
	ok, ran, said, usbfs = fake_setup(tmp_path, monkeypatch, groups)
	assert ok
	assert ran == [["udevadm", "control", "--reload-rules"],
		["udevadm", "trigger", "--action=add", "--subsystem-match=usb", "--attr-match=idVendor=1e10"],
		["udevadm", "settle", "--timeout=15"], ["usermod", "-aG", "plugdev", "mouse"]]
	assert open(usbfs).read().strip() == "1000"
	assert "Installed the camera rule" in said and "raised from 16 to 1000 MB." in said
	assert "Added mouse to the plugdev group" in said and "log out and back in" in said
	assert "Blackfly S BFS-U3-13Y3M (serial 24274378)" in said

	# Again: nothing left to change, nothing to log out for
	ok, ran, said, usbfs = fake_setup(tmp_path / "again", monkeypatch, groups, usbfs="1000")
	assert ok and [c[0] for c in ran] == ["udevadm"] * 3
	assert "mouse is in the plugdev group already" in said and "1000 MB already" in said
	assert "log out" not in said


@POSIX
def test_setup_rule_raises_usbfs(tmp_path, monkeypatch):
	ok, ran, said, usbfs = fake_setup(tmp_path, monkeypatch, ["mouse", "plugdev"], rule_sets_it=True)
	assert ok and "raised from 16 to 1000 MB by the rule" in said


@POSIX
def test_setup_keeps_more_usbfs(tmp_path, monkeypatch):
	ok, ran, said, usbfs = fake_setup(tmp_path, monkeypatch, ["mouse", "plugdev"], usbfs="2048")
	assert open(usbfs).read().strip() == "2048" and "2048 MB already" in said


@POSIX
def test_setup_with_spinnakers_rule(tmp_path, monkeypatch):
	# Its group decides the cameras' group, so the user joins it too; its file is left as it is
	ok, ran, said, usbfs = fake_setup(tmp_path, monkeypatch, ["mouse"], spinnaker=True)
	assert ["usermod", "-aG", "flirimaging", "mouse"] in ran and ["usermod", "-aG", "plugdev", "mouse"] in ran
	assert "left as it is" in said
	assert (tmp_path / "rules.d" / linuxsetup.SPINNAKER_RULES).read_text() == "# Spinnaker's\n"


@POSIX
def test_as_root(monkeypatch):
	monkeypatch.setattr(linuxsetup.shutil, "which", lambda name: "/usr/bin/pkexec")
	cmd = linuxsetup.AsRoot("mouse", gui=True)
	assert cmd[:2] == ["pkexec", sys.executable] and cmd[2].endswith("linuxsetup.py") and cmd[3:] == ["--user", "mouse"]
	assert linuxsetup.AsRoot("mouse", gui=False)[0] == "sudo"
	monkeypatch.setattr(linuxsetup.shutil, "which", lambda name: None)
	assert linuxsetup.AsRoot("mouse", gui=True)[0] == "sudo"


@POSIX
def test_invoker(monkeypatch):
	monkeypatch.setenv("SUDO_USER", "mouse")
	assert linuxsetup.Invoker() == "mouse"
	monkeypatch.delenv("SUDO_USER")
	monkeypatch.setenv("PKEXEC_UID", str(os.getuid()))
	assert linuxsetup.Invoker() == linuxsetup.Me()


def test_runs_as_a_plain_script():
	# pkexec and sudo run the file itself, with any python3: it imports nothing of campy's
	with open(os.path.join(REPO, "campy", "linuxsetup.py")) as f:
		source = f.read()
	assert "from campy" not in source and "import campy" not in source


@POSIX
def test_launch_check(tmp_path, monkeypatch):
	sysfs, dev = tree(tmp_path, usbfs="16")
	cams = [{"cameraMake": "flir", "cameraName": "Camera1"}]
	report = preflight.Report()
	preflight.CheckAccess(cams, report, sysfs, dev)
	assert [(s, c) for s, c, _ in report.lines] == [(preflight.OK, "access"), (preflight.WARN, "access")]
	# Not a FLIR rig: nothing
	report = preflight.Report()
	preflight.CheckAccess([{"cameraMake": "basler", "cameraName": "Camera1"}], report, sysfs, dev)
	assert report.lines == []
	# A made-up sysfs tree finds its device files beside it
	report = preflight.Report()
	os.rename(dev, os.path.join(sysfs, "dev"))
	preflight.CheckAccess(cams, report, sysfs)
	assert report.lines[0][0] == preflight.OK


@POSIX
@pytest.mark.skipif(ROOT, reason="root can open any device file")
def test_launch_check_fails(tmp_path, monkeypatch):
	sysfs, dev = tree(tmp_path, usbfs="1000")
	os.chmod(os.path.join(dev, "bus", "usb", "002", "004"), 0o440)
	report = preflight.Report()
	preflight.CheckAccess([{"cameraMake": "flir", "cameraName": "Camera1"}], report, sysfs, dev)
	assert report.lines[0][:2] == (preflight.FAIL, "access") and "campy-linux-setup" in report.text("")


class Config:
	def __init__(self, **values):
		self.values = values

	def Value(self, key, default=None):
		return self.values.get(key, default)


@POSIX
@pytest.mark.skipif(ROOT, reason="root can open any device file")
def test_panel_checks(tmp_path):
	sysfs, dev = tree(tmp_path, usbfs="16")
	os.chmod(os.path.join(dev, "bus", "usb", "002", "004"), 0o440)
	checks = panel.LinuxCameraChecks(Config(cameraMake="flir"), sysfs, dev)
	assert [(c[0], c[2]) for c in checks] == [("block", "linux-setup"), ("warn", "linux-setup")]
	# preflight "warn": it records anyway, so the panel only warns
	assert [c[0] for c in panel.LinuxCameraChecks(Config(cameraMake=["flir", "flir"], preflight="warn"), sysfs, dev)] \
		== ["warn", "warn"]
	assert panel.LinuxCameraChecks(Config(cameraMake="emu"), sysfs, dev) == []


def test_panel_page_has_the_button():
	from campy import panelpage
	page = panelpage.PAGE if hasattr(panelpage, "PAGE") else open(panelpage.__file__).read()
	assert 'c.action=="linux-setup"' in page and 'post("/linux-setup")' in page


def test_check_command(tmp_path, monkeypatch, capsys):
	monkeypatch.setattr(linuxsetup, "LINUX", True)
	monkeypatch.setattr(linuxsetup, "Checks", lambda: [("warn", "USB buffer memory is 16 MB", "linux-setup")])
	assert linuxsetup.Main(["--check"]) == 1
	assert "WARN  USB buffer memory is 16 MB" in capsys.readouterr().out
	monkeypatch.setattr(linuxsetup, "Checks", lambda: [])
	assert linuxsetup.Main(["--check"]) == 0


# ------------------------------------------------------------------ elsewhere than Linux (Windows, macOS)

def not_linux(monkeypatch):
	monkeypatch.setattr(linuxsetup, "LINUX", False)
	monkeypatch.setattr(preflight, "WINDOWS", sys.platform == "win32")


def test_says_nothing_elsewhere(monkeypatch):
	# The real /sys: on Windows and macOS there is none, and nothing is checked or said
	not_linux(monkeypatch)
	assert linuxsetup.Checks() == []
	assert panel.LinuxCameraChecks(Config(cameraMake="flir")) == []
	report = preflight.Report()
	preflight.CheckAccess([{"cameraMake": "flir", "cameraName": "Camera1"}], report, os.path.join(REPO, "no-sysfs"))
	assert report.lines == []


def test_command_elsewhere(monkeypatch, capsys):
	not_linux(monkeypatch)
	assert linuxsetup.Main([]) == 2
	assert "campy-linux-setup is for Linux" in capsys.readouterr().out
	assert linuxsetup.Elevate() == (False, "Not Linux.")


def test_launch_check_elsewhere(monkeypatch):
	# preflight.Run with a FLIR camera where there is no sysfs (Windows, macOS): no access lines, nothing fails
	not_linux(monkeypatch)
	monkeypatch.setattr(preflight, "CheckEncoders", lambda cams, report, exe=None, encoders=None: {})
	for name in ("CheckNvenc", "CheckColorRange", "CheckCapacity", "CheckFrameRate", "CheckDisk", "CheckGige"):
		monkeypatch.setattr(preflight, name, lambda *a, **k: None)
	monkeypatch.setattr(preflight, "CheckJetson", lambda cams, report, probe=None: cams)
	monkeypatch.setattr(preflight, "UsbDevices", lambda sysfs_root="/sys": None)
	params = {"numCams": 1, "cameraMake": "flir", "cameraNames": ["Camera1"], "cameraSelection": 0,
		"preflight": "warn"}
	monkeypatch.setattr(preflight, "CameraList", lambda systems, p: [{"cameraMake": "flir", "cameraName": "Camera1",
		"cameraSelection": 0, "cameraSerialNo": "1", "pixelFormatInput": "gray", "frameWidth": 64, "frameHeight": 64,
		"frameRate": 10}])
	report = preflight.Run({"flir": {"serials": ["1"]}}, params, os.path.join(REPO, "no-sysfs"))
	assert [c for _, c, _ in report.lines if c == "access"] == []


def test_imports_without_grp(monkeypatch):
	# Windows has no grp or pwd module: the import must still work (preflight and the panel import this module)
	import builtins, importlib
	real = builtins.__import__

	def no_grp(name, *args, **kwargs):
		if name in ("grp", "pwd"):
			raise ImportError(name)
		return real(name, *args, **kwargs)
	monkeypatch.setattr(builtins, "__import__", no_grp)
	try:
		module = importlib.reload(linuxsetup)
		assert module.grp is None and module.pwd is None
		monkeypatch.setattr(module, "LINUX", False)
		assert module.Checks() == []
	finally:
		monkeypatch.undo()
		importlib.reload(linuxsetup)
