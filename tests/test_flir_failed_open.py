"""
A FLIR camera that fails as it opens is let go of, so that Spinnaker's system
closes after it: campy-aim with a camera that refuses its pixel format (a mono
camera asked for rgb24), one whose setup raises, and one that does not start
grabbing, against stand-ins for PySpin, its camera list and the camera. The
stand-in's system refuses to close while anything holds a camera of it, as
Spinnaker's does (-1004), which then aborted campy-aim with exit code 134.
"""

import importlib
import sys
import types
import weakref

import pytest

pytest.importorskip("cv2") # campy-aim loads OpenCV before any camera opens

from campy import aim, startup

HOLDS = "Spinnaker: Can't clear a camera because something still holds a reference to the camera [-1004]"


class SpinError(Exception):
	pass


class Value:
	# A string node: DeviceSerialNumber, DeviceModelName
	def __init__(self, value):
		self.value = value

	def GetValue(self):
		return self.value


class NodeMap:
	def __init__(self, nodes=None):
		self.nodes = nodes or {}

	def GetNode(self, name):
		return self.nodes.get(name)


class Sensor:
	"""
	A camera as Spinnaker keeps it. formats: the pixel formats it takes (a
	mono Blackfly S: Mono8, not RGB8Packed); grabs: whether it starts grabbing.
	"""
	def __init__(self, serial, formats=("Mono8",), grabs=True):
		self.serial, self.formats, self.grabs = serial, formats, grabs
		self.initialised = False


class Format:
	# camera.PixelFormat
	def __init__(self, sensor):
		self.sensor = sensor

	def GetAccessMode(self):
		return "RW"

	def SetValue(self, value):
		if value not in self.sensor.formats:
			# What a mono Blackfly S said to RGB8Packed (GMKtec EVO-X2, Spinnaker 4.4.0.246)
			raise SpinError("Spinnaker: GenICam::AccessException= Failed to write enumeration value. Enum entry is not "
				"writable : AccessException thrown in node 'PixelFormat' while calling 'PixelFormat.SetIntValue()' [-2006]")


class CameraPtr:
	"""
	What PySpin gives Python for a camera: the camera is Spinnaker's to let go
	of only once every one of these is garbage (System.held).
	"""
	def __init__(self, sensor, system):
		self.sensor = sensor
		self.PixelFormat = Format(sensor)
		system.held.add(self)

	def Init(self):
		self.sensor.initialised = True

	def DeInit(self):
		self.sensor.initialised = False

	def GetTLDeviceNodeMap(self):
		return NodeMap({"DeviceSerialNumber": Value(self.sensor.serial),
			"DeviceModelName": Value("Blackfly S BFS-U3-13Y3M")})

	def GetNodeMap(self):
		return NodeMap()

	def BeginAcquisition(self):
		if not self.sensor.grabs:
			raise SpinError("Spinnaker: Failed waiting for EventData on NEW_BUFFER_DATA event. [-1011]")

	def EndAcquisition(self):
		raise SpinError("Spinnaker: Camera is not started. [-1002]")


class CameraList:
	def __init__(self, system):
		self.system = system
		self.held = [CameraPtr(sensor, system) for sensor in system.sensors]

	def __len__(self):
		return len(self.held)

	def GetSize(self):
		return len(self.held)

	def __getitem__(self, i):
		# A new CameraPtr each time, as PySpin gives
		return CameraPtr(self.held[i].sensor, self.system)

	GetByIndex = __getitem__

	def Clear(self):
		self.held = []


class System:
	def __init__(self, sensors):
		self.sensors = sensors
		self.held = weakref.WeakSet() # every CameraPtr not yet garbage
		self.released = False

	def GetCameras(self):
		return CameraList(self)

	def ReleaseInstance(self):
		if len(self.held):
			raise SpinError(HOLDS)
		self.released = True


def FakePySpin(system):
	spin = types.ModuleType("PySpin")
	spin.SpinnakerException = SpinError
	spin.System = types.SimpleNamespace(GetInstance=lambda: system)
	for kind in ("CStringPtr", "CEnumerationPtr", "CBooleanPtr", "CIntegerPtr", "CFloatPtr", "CCategoryPtr"):
		setattr(spin, kind, lambda node: node)
	spin.IsAvailable = spin.IsReadable = lambda node: node is not None
	spin.RW = "RW"
	for name in ("Mono8", "RGB8Packed", "BayerRG8", "BayerBG8", "BayerGB8", "BayerGR8"):
		setattr(spin, "PixelFormat_" + name, name)
	return spin


@pytest.fixture
def flir_rig(tmp_path, monkeypatch):
	"""
	A config of the FLIR cameras given, each asked for rgb24, and Spinnaker's
	stand-in with those cameras: (config, system, flir).
	"""
	def Make(*sensors, setup=None):
		system = System(list(sensors))
		monkeypatch.setitem(sys.modules, "PySpin", FakePySpin(system))
		monkeypatch.delitem(sys.modules, "campy.cameras.flir", raising=False)
		flir = importlib.import_module("campy.cameras.flir")
		def LoadSettings(camera, cam_params):
			# The setup cut to its pixel format, the step a mono camera refuses rgb24 at
			cam_params["setupFailures"] = []
			if setup is not None:
				setup(camera, cam_params)
			return flir.ConfigurePixelFormat(camera, cam_params)
		monkeypatch.setattr(flir, "LoadSettings", LoadSettings)
		config = tmp_path / "config.yaml"
		config.write_text("\n".join(["numCams: {}".format(len(sensors)), 'cameraMake: "flir"',
			'pixelFormatInput: "rgb24"', 'videoFolder: "{}"'.format(tmp_path.as_posix()),
			"rememberCameraNames: False"]) + "\n")
		return str(config), system, flir
	yield Make
	sys.modules.pop("campy.cameras.flir", None)
	startup.End()


def Raises(camera, cam_params):
	raise SpinError("Spinnaker: Error reading the node [-1010]")


@pytest.mark.parametrize("sensor, setup, why", [
	(Sensor("21000001"), None, "Camera0: not set up (could not set pixel format rgb24: "), # a mono camera
	(Sensor("21000001", formats=("RGB8Packed",)), Raises, "Spinnaker: Error reading the node [-1010]"),
	(Sensor("21000001", formats=("RGB8Packed",), grabs=False), None, "Camera0 (did not start grabbing)")],
	ids=["refused", "raised", "not grabbing"])
def test_a_camera_that_fails_as_it_opens_lets_spinnaker_close(flir_rig, sensor, setup, why, capsys):
	config, system, flir = flir_rig(sensor, setup=setup)
	with pytest.raises(aim.AimError) as error:
		aim.Rig(config).Open()
	said = capsys.readouterr().out
	# Its one line, then campy-aim's own reason; Spinnaker's system closed, nothing raised from it
	assert said.count("Not opened: Camera0 (") == 1 and why in said, said
	assert type(error.value) is aim.AimError and str(error.value) == "No camera opened."
	assert "SpinnakerException" not in said and "-1004" not in said, said
	assert system.released
	# The camera let go of: not left initialised, nor held by campy (what a camera lost is counted from its open)
	assert not sensor.initialised
	assert flir._frameCounts == {}


def test_campy_aim_says_its_lines_and_ends_with_exit_code_1(flir_rig, capsys):
	config, system, flir = flir_rig(Sensor("21000001"))
	assert aim.Main([config, "--text", "--seconds", "1"]) == 1
	said = capsys.readouterr().out
	assert "Not opened: Camera0 (Camera0: not set up (could not set pixel format rgb24: " in said, said
	assert said.rstrip().endswith("No camera opened."), said
	assert "Traceback" not in said and "SpinnakerException" not in said, said
	assert system.released


def test_a_system_that_still_does_not_close_ends_campy_aim_at_once(flir_rig, monkeypatch, capsys):
	# Something else still holding a camera: one line and exit code 1, before Spinnaker's own clean-up can abort
	# Python as it ends (134)
	config, system, flir = flir_rig(Sensor("21000001"))
	kept = CameraPtr(system.sensors[0], system)
	ended = []
	def Exit(code):
		ended.append(code)
		raise SystemExit(code)
	monkeypatch.setattr(aim.os, "_exit", Exit)
	with pytest.raises(SystemExit):
		aim.Main([config, "--text", "--seconds", "1"])
	said = capsys.readouterr().out
	assert ended == [1]
	assert "No camera opened.\nCould not close the camera systems: " in said and "[-1004]" in said, said
	assert "Traceback" not in said
	assert not system.released and kept is not None
