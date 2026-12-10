"""
What a new user sees on a first run (docs/getting-started.md): a camera
library not installed, a camera not found by campy-aim, and the startup
notices of an example config. Each was a Python traceback, or a screen of
notices meant for configs written for an older campy, before 2.10.1.
"""

import glob, importlib, json, os, subprocess, sys

import pytest

from campy import aim, configurator
from campy.cameras import emu, unicam

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# A rig's own profile, not an example: its startup notices and session.json stay as that rig has them
RIG_PROFILES = {"campy_config_chronicrecord.yaml", "campy_config_evox2.yaml"}
EXAMPLES = sorted(p for p in glob.glob(os.path.join(REPO, "configs", "*.yaml"))
	if os.path.basename(p) not in RIG_PROFILES)


# ------------------------------------------------------------------ an example config's startup notices

@pytest.mark.parametrize("path", EXAMPLES, ids=os.path.basename)
def test_example_configs_rely_on_no_changed_default(path, monkeypatch):
	# Without defaultsVersion, campy-acquire said 3 to 6 defaults that changed since 2.1.0 to someone who had never
	# run an older campy, before saying anything about the camera
	monkeypatch.setattr(os, "environ", dict(os.environ)) # ffmpegPath sets IMAGEIO_FFMPEG_EXE
	monkeypatch.setattr(sys, "argv", ["campy-acquire", path])
	params = configurator.ConfigureParams()
	said = configurator.DefaultWarnings(params, configurator.Sources())
	assert said == [], ("A default changed: set the key in the example configs, or move their defaultsVersion "
		"to the version that changed it ({}).".format("; ".join(said)))


# ------------------------------------------------------------------ a camera library not installed

def import_fresh(monkeypatch, name):
	monkeypatch.delitem(sys.modules, name, raising=False)
	try:
		return importlib.import_module(name)
	finally:
		sys.modules.pop(name, None) # a module loaded with a stand-in library stays out of the other tests' way


@pytest.mark.parametrize("platform", ["linux", "darwin", "win32"])
def test_flir_without_pyspin_says_what_to_install(monkeypatch, platform):
	monkeypatch.setitem(sys.modules, "PySpin", None) # not installed
	monkeypatch.setattr(sys, "platform", platform)
	with pytest.raises(unicam.LibraryMissing) as error:
		import_fresh(monkeypatch, "campy.cameras.flir")
	text = str(error.value)
	assert text.startswith("campy can't open FLIR cameras: PySpin isn't installed in this Python environment ({})."
		.format(sys.prefix)), text
	if platform == "win32":
		# Getting started tells Windows beginners to use Spinnaker: Aravis there needs MSYS2's Python, not conda's
		assert 'docs/getting-started.md, "A FLIR camera on Windows"' in text, text
		assert "aravis" not in text.lower(), text
		with open(os.path.join(REPO, "docs", "getting-started.md"), encoding="utf-8") as f:
			assert "\n#### A FLIR camera on Windows\n" in f.read() # the section the message names is still there
	else:
		assert "docs/install.md, step 3" in text and 'flirBackend: "aravis"' in text
	assert "\n" not in text
	assert isinstance(error.value, ImportError) # code that catches ImportError around a camera module still does


def test_a_pyspin_that_doesnt_load_is_told_apart_from_one_not_installed(monkeypatch, tmp_path):
	# A wheel for another Python or Spinnaker is installed, but fails as it loads
	(tmp_path / "PySpin.py").write_text('raise ImportError("DLL load failed while importing _PySpin")\n')
	monkeypatch.syspath_prepend(str(tmp_path))
	monkeypatch.delitem(sys.modules, "PySpin", raising=False)
	with pytest.raises(unicam.LibraryMissing) as error:
		import_fresh(monkeypatch, "campy.cameras.flir")
	sys.modules.pop("PySpin", None)
	text = str(error.value)
	assert "PySpin is installed in this Python environment" in text, text
	assert "doesn't load (DLL load failed while importing _PySpin)" in text
	assert "cp312" in text and "import PySpin fails" in text


def test_a_module_pyspin_needs_is_not_taken_for_pyspin_itself():
	# numpy missing under PySpin: PySpin is there, but doesn't load
	error = ModuleNotFoundError("No module named 'numpy'", name="numpy")
	text = str(unicam.MissingLibrary("FLIR", "PySpin", error, absent="Install it.", broken="Repair it."))
	assert "PySpin is installed" in text and text.endswith("Repair it.")


def test_basler_without_pypylon_says_what_to_install(monkeypatch):
	monkeypatch.setitem(sys.modules, "pypylon", None)
	monkeypatch.setitem(sys.modules, "pypylon.pylon", None)
	with pytest.raises(unicam.LibraryMissing) as error:
		import_fresh(monkeypatch, "campy.cameras.basler")
	text = str(error.value)
	assert text.startswith("campy can't open Basler cameras: pypylon isn't installed in this Python environment"), text
	assert "pip install pypylon" in text


def flir_config(tmp_path):
	config = tmp_path / "my_camera.yaml"
	config.write_text("\n".join(["numCams: 1", 'cameraMake: "flir"', 'videoFolder: "{}"'.format(tmp_path.as_posix()),
		"recTimeInSec: 1", 'preflight: "off"', "alerts: False", 'defaultsVersion: "2.10.0"', ""]))
	return config


def test_campy_acquire_without_pyspin_says_it_in_one_line(tmp_path):
	# It printed a Python traceback ending in ModuleNotFoundError: No module named 'PySpin'
	env = dict(os.environ, PYTHONPATH=REPO, PYTHONUNBUFFERED="1")
	env.pop("IMAGEIO_FFMPEG_EXE", None)
	code = ("import sys; sys.modules['PySpin'] = None; sys.argv = ['campy-acquire', sys.argv[1]]; "
		"from campy.campy import Main; Main()")
	done = subprocess.run([sys.executable, "-c", code, str(flir_config(tmp_path))], cwd=str(tmp_path), env=env,
		capture_output=True, text=True, timeout=120)
	said = done.stdout + done.stderr
	assert done.returncode == 1, said
	assert "campy can't open FLIR cameras: PySpin isn't installed in this Python environment" in said
	assert "Traceback" not in said and "Check cameraMake" not in said, said


def test_campy_aim_without_pyspin_says_it_in_one_line(tmp_path, monkeypatch, capsys):
	pytest.importorskip("cv2") # campy-aim measures focus with OpenCV
	monkeypatch.chdir(tmp_path)
	monkeypatch.setitem(sys.modules, "PySpin", None)
	monkeypatch.delitem(sys.modules, "campy.cameras.flir", raising=False)
	import campy.cameras
	monkeypatch.delattr(campy.cameras, "flir", raising=False) # or "from campy.cameras import flir" finds it there
	assert aim.Main([str(flir_config(tmp_path)), "--text", "--seconds", "1"]) == 1
	said = capsys.readouterr().out
	assert "campy can't open FLIR cameras: PySpin isn't installed in this Python environment" in said, said


# ------------------------------------------------------------------ campy-aim with a camera not found

def two_cameras(tmp_path):
	from test_aim import rig_config
	return rig_config(tmp_path) # Top and Side, emulated


def test_campy_aim_opens_the_cameras_found_and_names_the_one_not_found(tmp_path):
	# Side's camera isn't connected: it stopped campy-aim with an IndexError, Top's picture with it
	pytest.importorskip("cv2")
	from test_aim import run_aim
	config = two_cameras(tmp_path)
	done, said = run_aim(tmp_path, config, "--text", "--seconds", "1.5", "--rate", "10",
		env=dict(os.environ, CAMPY_EMU_SERIALS="emu0"))
	assert done.returncode == 0, said
	assert ("Not opened: Side (no emu camera for cameraSelection 1; 1 was found (cameraSelection 0). Check that it "
		"is connected, or change cameraSelection.).") in said, said
	assert "1 camera free-running at 10 fps" in said and "Traceback" not in said


def test_campy_aim_with_no_camera_found_says_so(tmp_path, monkeypatch, capsys):
	pytest.importorskip("cv2")
	config = two_cameras(tmp_path)
	monkeypatch.setattr(emu, "LoadSystem", lambda params: []) # the driver lists no camera
	rig = aim.Rig(str(config), rate=10)
	with pytest.raises(aim.AimError, match="No camera opened."):
		rig.Open()
	said = capsys.readouterr().out
	assert ("Not opened: Top (no emu camera for cameraSelection 0; none were found. Check that it is connected.); "
		"Side (no emu camera for cameraSelection 1; none were found. Check that it is connected.).") in said, said


def test_the_launch_check_says_a_camera_not_found_as_before():
	# preflight.CheckDevices and campy-aim share unicam.NotFound; its words are the launch check's
	systems = {"flir": {"serials": ["1", "2", "3"]}, "ratcam": {}}
	cam = {"cameraMake": "flir", "cameraSelection": 3, "cameraName": "Top"}
	assert unicam.NotFound(cam, systems) == ("no flir camera for cameraSelection 3; 3 were found (cameraSelection 0 "
		"to 2). Check that it is connected, or change cameraSelection.")
	assert unicam.NotFound(dict(cam, cameraSelection=2), systems) is None
	assert unicam.NotFound(dict(cam, cameraMake="ratcam"), systems) is None # a make that doesn't list its cameras


# ------------------------------------------------------------------ a camera not found, its name remembered by serial

REMEMBERED = "by the serials remembered on this computer. Check that its camera is connected."


def test_a_name_remembered_by_serial_is_not_told_to_change_cameraselection():
	# With names remembered by serial (campy/cameranames.py), campy sets cameraSelection, not the config: a name with no
	# camera left had "no flir camera for cameraSelection 2; ... or change cameraSelection", a number the config never
	# gave and advice that can't help (found in the review of #690, 8 December 2026)
	systems = {"flir": {"serials": ["1", "2"]}}
	cam = {"cameraMake": "flir", "cameraSelection": 2, "cameraName": "Top", "cameraNamedBy": "remembered"}
	assert unicam.NotFound(cam, systems) == "no flir camera for it; the 2 found are other names' cameras, " + REMEMBERED
	assert unicam.NotFound(cam, {"flir": {"serials": ["1"]}}) == "no flir camera for it; the 1 found is another " \
		"name's camera, " + REMEMBERED
	assert unicam.NotFound(cam, {"flir": {"serials": []}}) == "no flir camera for it; none were found. Check that " \
		"it is connected."
	assert unicam.NotFound(dict(cam, cameraSelection=1), systems) is None
	# Named any other way, as before
	for how in ("listing order", "cameraSelection", "cameraSerials", ""):
		assert "or change cameraSelection" in unicam.NotFound(dict(cam, cameraNamedBy=how), systems)
	assert "or change cameraSelection" in unicam.NotFound({k: v for k, v in cam.items() if k != "cameraNamedBy"},
		systems)


def test_campy_aim_says_a_remembered_name_with_no_camera_left_without_cameraselection(tmp_path):
	# Top and Side remembered on this computer; only Top's camera is connected
	pytest.importorskip("cv2")
	from test_aim import rig_config, run_aim
	config = rig_config(tmp_path, "rememberCameraNames: True", profile_lines=[])
	with open(os.environ["CAMPY_CAMERA_NAMES_FILE"], "w") as f:
		json.dump({"cameras": {"emu": {"Top": "emu0", "Side": "emu1"}}, "listed": {"emu": ["emu0", "emu1"]}}, f)
	done, said = run_aim(tmp_path, config, "--text", "--seconds", "1.5", "--rate", "10",
		env=dict(os.environ, CAMPY_EMU_SERIALS="emu0"))
	assert done.returncode == 0, said
	assert "Not opened: Side (no emu camera for it; the 1 found is another name's camera, " + REMEMBERED + ")." in said, \
		said
	assert "change cameraSelection" not in said and "1 camera free-running at 10 fps" in said, said
