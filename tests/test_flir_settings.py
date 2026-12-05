"""
FLIR pixel format, trigger source, chunk data, exposure, a camera not set up, and StartGrabbing's error path, against
stand-ins for PySpin and the camera.
"""

import importlib
import sys
import types

import pytest


class Node:
	# A QuickSpin node (camera.PixelFormat, camera.TriggerSource, ...): records what is set
	def __init__(self, value=None):
		self.value, self.set = value, []

	def GetAccessMode(self):
		return "RW"

	def SetValue(self, value):
		self.set.append(value)
		self.value = value

	def GetValue(self):
		return self.value


class FakeCamera:
	def __init__(self):
		for name in ("PixelFormat", "IspEnable", "TriggerMode", "TriggerSource", "TriggerOverlap"):
			setattr(self, name, Node())

	def BeginAcquisition(self):
		raise RuntimeError("not a SpinnakerException")


def FakePySpin():
	spin = types.ModuleType("PySpin")
	spin.RW = "RW"
	spin.SpinnakerException = type("SpinnakerException", (Exception,), {})
	for name in ("Mono8", "RGB8Packed", "BayerRG8", "BayerBG8", "BayerGB8", "BayerGR8", "Mono16"):
		setattr(spin, "PixelFormat_" + name, name)
	for name in ("Line0", "Line1", "Line2", "Line3", "Software"):
		setattr(spin, "TriggerSource_" + name, name)
	spin.TriggerMode_On, spin.TriggerMode_Off, spin.TriggerOverlap_ReadOut = "On", "Off", "ReadOut"
	return spin


@pytest.fixture
def flir(monkeypatch):
	monkeypatch.setitem(sys.modules, "PySpin", FakePySpin())
	monkeypatch.delitem(sys.modules, "campy.cameras.flir", raising=False)
	module = importlib.import_module("campy.cameras.flir")
	yield module
	sys.modules.pop("campy.cameras.flir", None)


def params(**values):
	p = {"cameraName": "Camera0", "cameraDebug": False, "pixelFormatInput": "gray", "cameraTrigger": "None"}
	p.update(values)
	return p


@pytest.mark.parametrize("pixel_format, expected", [
	("gray", "Mono8"), ("rgb24", "RGB8Packed"), ("bayer_rggb8", "BayerRG8"), ("bayer_bggr8", "BayerBG8"),
	("bayer_gbrg8", "BayerGB8"), ("bayer_grbg8", "BayerGR8")])
def test_the_pixel_formats_campy_sets(flir, pixel_format, expected, capsys):
	# A Bayer pattern is the one pixelFormatInput names, which is what ffmpeg is
	# told the frames are (writer.py): campy set BayerRG8 for bayer_bggr8 too,
	# and ffmpeg then swapped red and blue
	camera = FakeCamera()
	p = flir.ConfigurePixelFormat(camera, params(pixelFormatInput=pixel_format))
	assert camera.PixelFormat.set == [expected]
	assert p["pixelFormatInput"] == pixel_format # what the writer gives ffmpeg, unchanged
	assert camera.IspEnable.set == ([False] if pixel_format.startswith("bayer_") else [])
	assert capsys.readouterr().out == ""


class Refuses(Node):
	# A color camera's PixelFormat, which offers only its sensor's pattern
	def SetValue(self, value):
		if value != "BayerRG8":
			raise sys.modules["PySpin"].SpinnakerException(
				"Spinnaker: GenICam::OutOfRangeException= Failed to write enumeration value. [-2002]")
		super().SetValue(value)


def test_a_bayer_pattern_the_camera_does_not_have_is_said_and_not_recorded(flir, capsys, caplog):
	# The camera is not set up (SetupFailed): it kept its own pattern, which ffmpeg would have demosaiced as
	# another one
	camera = FakeCamera()
	camera.PixelFormat = Refuses("BayerRG8")
	p = flir.ConfigurePixelFormat(camera, params(pixelFormatInput="bayer_gbrg8"))
	assert camera.PixelFormat.value == "BayerRG8" and camera.IspEnable.set == []
	out = capsys.readouterr().out
	assert 'Camera0: the camera did not take pixel format BayerGB8 (pixelFormatInput "bayer_gbrg8"): ' in out
	assert "set pixelFormatInput to the one SpinView shows" in out
	assert len(p["setupFailures"]) == 1
	assert not caplog.records


@pytest.mark.parametrize("pixel_format", ["gray16le", "Mono16", "yuv420p"])
def test_any_other_pixel_format_is_said_and_not_recorded(flir, pixel_format, capsys, caplog):
	# The camera's format is not changed, campy says why, and the camera is not set up
	camera = FakeCamera()
	p = flir.ConfigurePixelFormat(camera, params(pixelFormatInput=pixel_format))
	assert camera.PixelFormat.set == []
	out = capsys.readouterr().out
	assert 'Camera0: campy does not set pixelFormatInput "{}" on a FLIR camera'.format(pixel_format) in out
	assert len(p["setupFailures"]) == 1
	assert not caplog.records # no error logged


@pytest.mark.parametrize("trigger, source", [("Line3", "Line3"), ("Line0", "Line0"), ("Software", "Software")])
def test_trigger_sources(flir, trigger, source):
	camera = FakeCamera()
	p = flir.ConfigureTrigger(camera, params(cameraTrigger=trigger))
	assert camera.TriggerSource.set == [source]
	assert camera.TriggerMode.value == "On" and p["configTrig"]


def test_an_unknown_trigger_source_is_said_and_not_recorded(flir, capsys):
	# Recorded, the camera would have free-run, out of step with the rig's trigger
	camera = FakeCamera()
	p = flir.ConfigureTrigger(camera, params(cameraTrigger="Line9"))
	assert camera.TriggerSource.set == [] and camera.TriggerMode.value == "Off" and not p["configTrig"]
	assert 'Camera0: cameraTrigger "Line9" is not a FLIR trigger source' in capsys.readouterr().out
	assert len(p["setupFailures"]) == 1


class NotWritable(Node):
	def GetAccessMode(self):
		return "RO"


def test_a_trigger_mode_it_cannot_write_is_not_recorded(flir, capsys):
	camera = FakeCamera()
	camera.TriggerMode = NotWritable("Off")
	p = flir.ConfigureTrigger(camera, params(cameraTrigger="Line3"))
	assert p["setupFailures"] == ["could not set its trigger (TriggerMode not writable)"]
	assert "Camera0: could not set its trigger (TriggerMode not writable)" in capsys.readouterr().out


def test_no_trigger_free_runs(flir):
	camera = FakeCamera()
	p = flir.ConfigureTrigger(camera, params(cameraTrigger="None"))
	assert camera.TriggerMode.value == "Off" and camera.TriggerSource.set == [] and not p["configTrig"]


def test_start_grabbing_reports_an_error_that_is_not_spinnaker_s(flir, capsys):
	# It said nothing and raised AttributeError instead: ".foramt"
	assert flir.StartGrabbing(FakeCamera()) is False
	assert "not a SpinnakerException" in capsys.readouterr().out


# ------------------------------------------------------------------ exposure

class Exposure(Node):
	def GetMax(self):
		return 30e6


def test_an_exposure_it_cannot_set_is_not_recorded(flir, monkeypatch):
	monkeypatch.setattr(sys.modules["PySpin"], "ExposureAuto_Off", "Off", raising=False)
	camera = FakeCamera()
	camera.ExposureAuto, camera.ExposureTime = Node("Continuous"), NotWritable(5000.0)
	p = flir.ConfigureExposure(camera, params(cameraExposureTimeInUs=2000))
	assert p["setupFailures"] == ["could not set its exposure (ExposureTime not writable)"]
	camera.ExposureTime = Exposure(5000.0)
	p = flir.ConfigureExposure(camera, params(cameraExposureTimeInUs=2000))
	assert camera.ExposureTime.value == 2000 and not p.get("setupFailures")


# ------------------------------------------------------------------ chunk data

class Entry:
	def __init__(self, name, value):
		self.name, self.value = name, value

	def GetSymbolic(self):
		return self.name

	def GetValue(self):
		return self.value


class ChunkNodes:
	"""ChunkModeActive, ChunkSelector and ChunkEnable. refuses: chunks whose ChunkEnable raises when written."""

	def __init__(self, names=("FrameID", "Timestamp", "ExposureTime", "Gain"), refuses=(), mode=True):
		self.entries = [Entry(n, i) for i, n in enumerate(names)]
		self.enabled = {n: True for n in names} # a camera with every chunk on
		self.selected, self.refuses, self.mode = None, set(refuses), mode
		self.active = False
		outer = self

		class Mode(Node):
			def SetValue(self, value):
				outer.active = value
		self.nodes = {"ChunkModeActive": Mode() if mode else None, "ChunkSelector": self, "ChunkEnable": Enable(self)}

	def GetNode(self, name):
		return self.nodes.get(name)

	def GetEntries(self):
		return self.entries

	def SetIntValue(self, value):
		self.selected = self.entries[value].name


class Enable:
	def __init__(self, chunks):
		self.chunks = chunks

	def SetValue(self, value):
		if self.chunks.selected in self.chunks.refuses:
			raise sys.modules["PySpin"].SpinnakerException("Spinnaker: AccessException [-2006]")
		self.chunks.enabled[self.chunks.selected] = value

	def GetValue(self):
		return self.chunks.enabled[self.chunks.selected]


@pytest.fixture
def chunks(flir, monkeypatch):
	spin = sys.modules["PySpin"]
	for kind in ("CBooleanPtr", "CEnumerationPtr", "CEnumEntryPtr"):
		monkeypatch.setattr(spin, kind, lambda node: node, raising=False)
	monkeypatch.setattr(spin, "IsAvailable", lambda node: node is not None, raising=False)
	monkeypatch.setattr(spin, "IsReadable", lambda node: node is not None, raising=False)
	monkeypatch.setattr(spin, "IsWritable", lambda node: node is not None, raising=False)

	def configure(nodes):
		camera = FakeCamera()
		camera.GetNodeMap = lambda: nodes
		return flir.ConfigureChunkData(camera, params())
	return configure


def test_chunk_data_on_with_only_frame_id_and_timestamp(chunks, capsys):
	nodes = ChunkNodes()
	p = chunks(nodes)
	assert nodes.active is True and not p.get("setupFailures")
	assert nodes.enabled == {"FrameID": True, "Timestamp": True, "ExposureTime": False, "Gain": False}
	assert capsys.readouterr().out == ""


def test_another_chunk_that_cant_be_turned_off_is_left(chunks, caplog):
	nodes = ChunkNodes(refuses=["Gain"])
	p = chunks(nodes)
	assert not p.get("setupFailures") and nodes.enabled["Gain"] is True
	assert "chunk Gain left as it is" in caplog.text


def test_without_a_timestamp_chunk_the_camera_is_not_set_up(chunks, capsys):
	# frametimes.npy's timestamps come from it (GetTimeStamp)
	p = chunks(ChunkNodes(names=("FrameID", "ExposureTime")))
	assert p["setupFailures"] == ["could not turn its Timestamp chunk on"]
	p = chunks(ChunkNodes(refuses=["Timestamp"]))
	assert len(p["setupFailures"]) == 1 and "AccessException" in p["setupFailures"][0]
	p = chunks(ChunkNodes(mode=False))
	assert p["setupFailures"][0].startswith("could not turn chunk data on (ChunkModeActive not writable)")


# ------------------------------------------------------------------ a camera not set up

class Opens:
	"""A camera for OpenCamera: what it was asked to do as it is let go of."""

	def __init__(self):
		self.calls = []

	def Init(self):
		self.calls.append("Init")

	def DeInit(self):
		self.calls.append("DeInit")

	def GetTLDeviceNodeMap(self):
		return None


@pytest.fixture
def opening(flir, monkeypatch):
	for name in ("PrintDeviceInfo", "GetModelName", "GetFirmwareVersion"):
		monkeypatch.setattr(flir, name, lambda *a: None)
	for name in ("RecoverAcquisition", "RecoverFrameRate", "ExpectLeftovers"):
		monkeypatch.setattr(flir, name, lambda camera, cam_params: None)
	for name in ("ConfigureTrigger", "ConfigureCustomImageSettings", "CheckFrameSize", "ConfigureLinkLimit",
			"ConfigureFrameRate"):
		monkeypatch.setattr(flir, name, lambda camera, cam_params: cam_params)
	restored = []
	monkeypatch.setattr(flir, "RestoreFrameRate", lambda camera, cam_params: restored.append(camera))
	return flir, restored


def test_a_camera_set_up_opens(opening):
	flir, restored = opening
	camera = Opens()
	got, p = flir.OpenCamera(params(camera=camera))
	assert got is camera and p["settingsConfig"] is True and camera.calls == ["Init"]


def test_a_camera_not_set_up_is_let_go_and_not_recorded(opening, monkeypatch, capsys):
	# NotSetUp: unicam.OpenCamera says why and stops the camera's writer. Before, the failure was only logged and
	# the camera recorded with the settings it had
	flir, restored = opening
	monkeypatch.setattr(flir, "ConfigureTrigger",
		lambda camera, cam_params: flir.SetupFailed(cam_params, "could not set its trigger (TriggerMode not writable)"))
	camera = Opens()
	with pytest.raises(flir.NotSetUp, match=r"Camera0: not set up \(could not set its trigger \(TriggerMode not "
			r"writable\)\); nothing was recorded from it"):
		flir.OpenCamera(params(camera=camera))
	assert camera.calls == ["Init", "DeInit"] and restored == [camera]
	assert id(camera) not in flir._frameCounts


def test_an_error_while_setting_it_up_is_a_camera_not_set_up(opening, monkeypatch):
	flir, _ = opening

	def broken(camera, cam_params):
		raise RuntimeError("node map gone")
	monkeypatch.setattr(flir, "CheckFrameSize", broken)
	with pytest.raises(flir.NotSetUp, match="could not be set up: node map gone"):
		flir.OpenCamera(params(camera=Opens()))
