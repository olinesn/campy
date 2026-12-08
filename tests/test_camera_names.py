"""Camera names remembered by serial number (campy/cameranames.py): a camera keeps its name when the driver lists the
cameras in another order, as when two cables swap USB ports (GMKtec EVO-X2, 30 November 2026)."""

import csv
import json
import os
import re
import subprocess
import sys

import numpy as np
import pytest

from campy import cameranames, defaults
from campy.cameras import unicam

# The EVO-X2's three cameras, listed before and after two cables swapped ports
BEFORE = ["23571687", "24243514", "24243505"]
AFTER = ["24243514", "23571687", "24243505"]
NAMES = ["Camera0", "Camera1", "Camera2"]


def params(n=3, names=None, make="flir", **more):
	p = {"numCams": n, "cameraMake": make, "cameraNames": list(names or NAMES[:n]),
		"cameraSelection": list(range(n)), "cameraSerials": "None"}
	p.update(more)
	return p


def systems(listed, make="flir"):
	return {make: {"serials": list(listed)}}


def name(listed, memory, p=None, sources=None, before=None):
	return cameranames.Name(systems(listed), p or params(), sources, memory=memory, listed_before=before or {})


def serials_of(listed, p):
	return [listed[s] for s in p["cameraSelection"]]


def test_with_nothing_remembered_the_names_follow_the_list_and_say_so_loudly():
	p, choice = name(BEFORE, {})
	assert serials_of(BEFORE, p) == BEFORE
	assert choice.how == "listing order" and choice.loud
	text = choice.Text()
	assert text.startswith("!" * 78)
	assert "No camera names are remembered on this computer yet" in text
	assert "Camera0 23571687, Camera1 24243514, Camera2 24243505" in text
	assert "cameraSerials: [23571687, 24243514, 24243505]" in text


def test_cables_swapped_between_ports_the_names_stay_with_their_cameras(tmp_path):
	path = str(tmp_path / "names.json")
	assert cameranames.Remember(params(), BEFORE, path=path) is None
	memory, problem = cameranames.Load(path)
	assert problem is None and memory == {"flir": dict(zip(NAMES, BEFORE))}
	p, choice = name(AFTER, memory)
	assert serials_of(AFTER, p) == BEFORE # Camera0 is still 23571687, though the driver lists it second
	assert p["cameraSelection"] == [1, 0, 2]
	assert choice.how == "remembered" and choice.loud
	assert "lists Camera0, Camera1 in another order than at the last recording" in choice.Text()
	assert "cameraSerials: [23571687, 24243514, 24243505]" in choice.Text()


def test_the_swap_is_said_loudly_when_the_drivers_order_changed_since_the_last_recording():
	p, choice = name(AFTER, {"flir": dict(zip(NAMES, BEFORE))}, before={"flir": BEFORE})
	assert serials_of(AFTER, p) == BEFORE and choice.loud
	assert "lists Camera0, Camera1 in another order than at the last recording" in choice.Text()


def test_names_out_of_the_drivers_order_as_last_time_are_one_quiet_line():
	# The recording after the swap: the driver lists them as it did then, the names still kept by serial. On the
	# EVO-X2 (30 November 2026) this third recording said the swap again, loudly
	p, choice = name(AFTER, {"flir": dict(zip(NAMES, BEFORE))}, before={"flir": AFTER})
	assert serials_of(AFTER, p) == BEFORE
	assert choice.how == "remembered" and not choice.loud
	assert "another order" not in choice.Text()
	assert "Camera0, Camera1 are not in the camera driver's order, as at the last recording" in choice.Text()


def test_the_drivers_order_is_compared_on_the_cameras_there_both_times():
	assert cameranames.OrderChanged(None, BEFORE) is None
	assert cameranames.OrderChanged(BEFORE, AFTER) is True
	assert cameranames.OrderChanged(BEFORE, ["99999999"] + BEFORE[:2]) is False # one camera replaced, one more
	assert cameranames.OrderChanged(BEFORE[:2], BEFORE) is False


def test_the_drivers_order_is_remembered_with_the_names(tmp_path):
	path = str(tmp_path / "names.json")
	cameranames.Remember(params(), BEFORE, path=path, systems=systems(AFTER))
	assert cameranames.LastListed(path) == {"flir": AFTER}
	cameranames.Remember(params(), BEFORE, path=path) # without systems, the last order is kept
	assert cameranames.LastListed(path) == {"flir": AFTER}
	assert cameranames.LastListed(str(tmp_path / "none.json")) == {}


def test_nothing_moved_one_quiet_line_and_the_pin():
	p, choice = name(BEFORE, {"flir": dict(zip(NAMES, BEFORE))})
	assert serials_of(BEFORE, p) == BEFORE
	assert choice.how == "remembered" and not choice.loud
	assert "Camera names by the serial numbers remembered on this computer" in choice.Text()


def test_a_camera_swapped_for_a_new_one_takes_its_name_and_the_others_keep_theirs():
	memory = {"flir": dict(zip(NAMES, BEFORE))}
	listed = ["99999999", "24243505", "23571687"] # Camera1's camera replaced, and the order changed too
	p, choice = name(listed, memory)
	assert serials_of(listed, p) == ["23571687", "99999999", "24243505"]
	assert choice.loud
	assert "Camera1: its camera (serial 24243514) isn't connected; 99999999 takes the name" in choice.Text()


def test_a_new_camera_takes_a_serial_no_other_name_had():
	# Two names remembered, a third camera plugged in: it gets the camera no name had, not one of theirs
	memory = {"flir": {"Camera0": "23571687", "Camera1": "24243514"}}
	listed = ["24243505", "24243514", "23571687"]
	p, choice = name(listed, memory)
	assert serials_of(listed, p) == ["23571687", "24243514", "24243505"]
	assert "Not seen before on this computer: Camera2 24243505." in choice.Text()


def test_a_config_for_fewer_cameras_keeps_each_name():
	memory = {"flir": dict(zip(NAMES, BEFORE))}
	p, _ = name(AFTER, memory, params(n=2))
	assert serials_of(AFTER, p) == BEFORE[:2]


def test_camera_serials_in_the_config_name_them_and_nothing_else_does():
	p = params(cameraSerials=BEFORE)
	p["cameraSelection"] = [1, 0, 2] # as unicam.SelectBySerial set it
	p, choice = name(AFTER, {"flir": {"Camera0": "24243505"}}, p)
	assert p["cameraSelection"] == [1, 0, 2] and choice.how == "cameraSerials" and not choice.loud
	assert choice.serials == BEFORE


def test_a_selection_of_the_configs_own_is_kept_and_the_pin_is_said():
	p = params(cameraSelection=[2, 0, 1])
	p, choice = name(BEFORE, {"flir": dict(zip(NAMES, BEFORE))}, p, sources={"cameraSelection": "file"})
	assert p["cameraSelection"] == [2, 0, 1] and choice.how == "cameraSelection"
	assert "cameraSerials: [24243505, 23571687, 24243514]" in choice.Text()


def test_the_default_selection_written_out_does_not_count_as_given():
	# campy-session writes cameraSelection: [0, 1, 2] into the config campy-acquire runs with
	assert not cameranames.SelectionGiven(params(), {"cameraSelection": "file"})
	assert cameranames.SelectionGiven(params(cameraSelection=[1, 0, 2]), {"cameraSelection": "file"})
	assert not cameranames.SelectionGiven(params(cameraSelection=[1, 0, 2]), {})


def test_remembering_off_is_the_list_order_said_loudly():
	p, choice = name(AFTER, {"flir": dict(zip(NAMES, BEFORE))}, params(rememberCameraNames=False))
	assert serials_of(AFTER, p) == AFTER
	assert choice.how == "listing order" and choice.loud and "rememberCameraNames: False" in choice.Text()


@pytest.mark.parametrize("value", [False, "False", "false", "off", "Off", "OFF", 0, "0", "no", "No"])
def test_every_spelling_of_off_turns_off_the_names_and_their_memory_alike(value):
	# Name names the cameras in the driver's order, and campy-acquire writes nothing (Remembering), for the same values
	p, choice = name(AFTER, {"flir": dict(zip(NAMES, BEFORE))}, params(rememberCameraNames=value))
	assert serials_of(AFTER, p) == AFTER and choice.how == "listing order"
	assert not cameranames.Remembering(params(rememberCameraNames=value))


@pytest.mark.parametrize("value", [None, True, "True", "on", 1, "yes"])
def test_remembering_is_on_by_default_and_for_any_other_value(value):
	p = params() if value is None else params(rememberCameraNames=value)
	assert cameranames.Remembering(p)
	_, choice = name(AFTER, {"flir": dict(zip(NAMES, BEFORE))}, p)
	assert choice.how == "remembered"


def test_makes_without_lasting_serials_are_left_alone():
	p = params(n=2, make="ratcam")
	p, choice = cameranames.Name({"ratcam": {"serials": ["COM5", "COM3"]}}, p, memory={})
	assert p["cameraSelection"] == [0, 1] and choice.how == "" and choice.Text() == ""


def test_emulated_cameras_are_remembered_only_with_a_memory_file_of_their_own(monkeypatch):
	# An emulated rig check or demo never writes this computer's camera-names.json, nor says the !! frame
	p = params(n=2, make="emu")
	monkeypatch.delenv("CAMPY_CAMERA_NAMES_FILE")
	p, choice = cameranames.Name({"emu": {"serials": ["emu0", "emu1"]}}, p, memory={})
	assert choice.how == "" and choice.Text() == ""
	assert "emu" not in cameranames.Makes_()
	monkeypatch.setenv("CAMPY_CAMERA_NAMES_FILE", "x.json")
	assert "emu" in cameranames.Makes_()


def test_each_serial_has_one_name_and_each_name_one_serial(tmp_path):
	path = str(tmp_path / "names.json")
	cameranames.Remember(params(), BEFORE, path=path)
	# Camera0's camera is now called Top, and Camera1 got a new camera
	cameranames.Remember(params(n=2, names=["Top", "Camera1"]), ["23571687", "99999999"], path=path)
	memory, _ = cameranames.Load(path)
	assert memory["flir"] == {"Top": "23571687", "Camera1": "99999999", "Camera2": "24243505"}
	with open(path) as f:
		assert "updated" in json.load(f)


def test_a_file_that_cannot_be_read_is_said_and_the_list_order_used(tmp_path, monkeypatch):
	path = tmp_path / "names.json"
	path.write_text("{not json")
	monkeypatch.setenv("CAMPY_CAMERA_NAMES_FILE", str(path))
	p, choice = cameranames.Name(systems(AFTER), params())
	assert serials_of(AFTER, p) == AFTER
	assert choice.loud and "could not be read" in choice.Text()


def test_each_camera_process_opens_the_serial_the_main_process_chose(monkeypatch):
	_, choice = name(AFTER, {"flir": dict(zip(NAMES, BEFORE))})
	cameranames.Hand(choice)
	assert json.loads(os.environ[cameranames.ENV]) == BEFORE
	# a camera process lists the cameras in yet another order
	listed = ["24243505", "24243514", "23571687"]
	p = cameranames.Follow(systems(listed), params())
	assert serials_of(listed, p) == BEFORE
	with pytest.raises(unicam.CameraMissing) as e:
		cameranames.Follow(systems(listed[:2]), params())
	assert "Camera0: its camera (serial 23571687) isn't connected any more" in str(e.value)


def test_hand_says_nothing_when_cameraserials_pick_them(monkeypatch):
	monkeypatch.setenv(cameranames.ENV, "[]")
	cameranames.Hand(cameranames.Choice("cameraSerials", BEFORE, []))
	assert cameranames.ENV not in os.environ


def test_the_changed_default_is_said_for_two_or_more_real_cameras_not_named_otherwise():
	cams = [{"cameraMake": "flir"}, {"cameraMake": "flir"}]
	said = lambda context: [c.key for c in defaults.Relied({}, {}, context)]
	assert "rememberCameraNames" in said({"cameras": cams, "camerasNamed": False})
	assert "rememberCameraNames" not in said({"cameras": cams, "camerasNamed": True})
	assert "rememberCameraNames" not in said({"cameras": cams[:1], "camerasNamed": False})
	assert "rememberCameraNames" not in said({"cameras": [{"cameraMake": "emu"}] * 2, "camerasNamed": False})


# ------------------------------------------------------------------ two recordings, the driver's order swapped between

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def write_clip(path, frames=10, size=(64, 48)):
	import imageio_ffmpeg
	w = imageio_ffmpeg.write_frames(path, size, fps=20, pix_fmt_in="gray", macro_block_size=16, ffmpeg_log_level="error")
	w.send(None)
	for i in range(frames):
		w.send(np.full((size[1], size[0]), 20 * i, np.uint8))
	w.close()


def acquire(tmp_path, order):
	for name in ("Top", "Side"):
		(tmp_path / name).mkdir(exist_ok=True)
		if not (tmp_path / name / "clip.mp4").exists():
			write_clip(str(tmp_path / name / "clip.mp4"))
	config = tmp_path / "config.yaml"
	config.write_text("\n".join([
		"numCams: 2", 'cameraMake: "emu"', "cameraNames: [Top, Side]",
		'videoFolder: "{}"'.format(tmp_path.as_posix()), "frameRate: 20", "recTimeInSec: 1", "displayFrameRate: 0",
		'videoFilename: "emuclip.mp4"', 'pixelFormatInput: "gray"', 'pixelFormatOutput: "yuv420p"', "gpuID: -1",
		'codec: "h264"', 'preflight: "off"', "alerts: False", ""]))
	env = dict(os.environ, PYTHONPATH=REPO, PYTHONUNBUFFERED="1", CAMPY_EMU_SERIALS=order)
	env.pop("IMAGEIO_FFMPEG_EXE", None)
	code = "import sys; sys.argv = ['campy-acquire', sys.argv[1]]; from campy.campy import Main; Main()"
	return subprocess.run([sys.executable, "-c", code, str(config)], cwd=str(tmp_path), env=env,
		capture_output=True, text=True, timeout=120)


def sessions(tmp_path):
	return sorted(d for d in tmp_path.iterdir() if re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(_\d+)?", d.name))


def recorded(session):
	out = {}
	for name in ("Top", "Side"):
		with open(str(session / name / "metadata.csv")) as f:
			out[name] = dict(row for row in csv.reader(f) if len(row) == 2)["cameraSerialNo"]
	return out


def acquire_with(tmp_path, order, *lines):
	# acquire(), with more lines in the config
	for name in ("Top", "Side"):
		(tmp_path / name).mkdir(exist_ok=True)
		if not (tmp_path / name / "clip.mp4").exists():
			write_clip(str(tmp_path / name / "clip.mp4"))
	config = tmp_path / "config.yaml"
	config.write_text("\n".join([
		"numCams: 2", 'cameraMake: "emu"', "cameraNames: [Top, Side]",
		'videoFolder: "{}"'.format(tmp_path.as_posix()), "frameRate: 20", "recTimeInSec: 1", "displayFrameRate: 0",
		'videoFilename: "emuclip.mp4"', 'pixelFormatInput: "gray"', 'pixelFormatOutput: "yuv420p"', "gpuID: -1",
		'codec: "h264"', 'preflight: "off"', "alerts: False"] + list(lines) + [""]))
	env = dict(os.environ, PYTHONPATH=REPO, PYTHONUNBUFFERED="1", CAMPY_EMU_SERIALS=order)
	env.pop("IMAGEIO_FFMPEG_EXE", None)
	code = "import sys; sys.argv = ['campy-acquire', sys.argv[1]]; from campy.campy import Main; Main()"
	return subprocess.run([sys.executable, "-c", code, str(config)], cwd=str(tmp_path), env=env,
		capture_output=True, text=True, timeout=120)


def test_remembering_off_names_by_the_drivers_order_and_writes_nothing(tmp_path):
	# rememberCameraNames: False named the cameras in the driver's order, but campy 2.10.0 still wrote the names it
	# used into the memory after every recording, and so moved the names another profile on that computer
	# remembered (8 December 2026). Now the memory file is left as it was: not made, and not changed.
	path = os.environ["CAMPY_CAMERA_NAMES_FILE"]
	first = acquire_with(tmp_path, "emu1,emu0", "rememberCameraNames: False")
	assert first.returncode == 0, first.stdout + first.stderr
	assert "rememberCameraNames: False" in first.stdout
	assert not os.path.exists(path) and not os.path.exists(path + ".new")
	session = sessions(tmp_path)[0]
	assert recorded(session) == {"Top": "emu1", "Side": "emu0"} # each camera process opened its name's camera
	with open(str(session / "session.json")) as f:
		cams = json.load(f)["cameras"]
	assert [(c["name"], c["serial"], c["namedBy"]) for c in cams] == [("Top", "emu1", "listing order"),
		("Side", "emu0", "listing order")]

	# Another profile on this computer remembered the names the other way round: not read, and not moved
	assert cameranames.Remember(params(2, ["Top", "Side"], "emu"), ["emu0", "emu1"], path=path,
		systems=systems(["emu0", "emu1"], "emu")) is None
	with open(path, "rb") as f:
		before = f.read()
	second = acquire_with(tmp_path, "emu1,emu0", "rememberCameraNames: off")
	assert second.returncode == 0, second.stdout + second.stderr
	assert recorded(sessions(tmp_path)[1]) == {"Top": "emu1", "Side": "emu0"}
	with open(path, "rb") as f:
		assert f.read() == before


def test_a_second_recording_keeps_each_name_on_its_camera_when_the_order_changes(tmp_path):
	first = acquire(tmp_path, "emu0,emu1")
	assert first.returncode == 0, first.stdout + first.stderr
	assert "No camera names are remembered on this computer yet" in first.stdout
	assert recorded(sessions(tmp_path)[0]) == {"Top": "emu0", "Side": "emu1"}
	with open(os.environ["CAMPY_CAMERA_NAMES_FILE"]) as f:
		assert json.load(f)["cameras"] == {"emu": {"Top": "emu0", "Side": "emu1"}}

	second = acquire(tmp_path, "emu1,emu0") # the cables swapped ports
	assert second.returncode == 0, second.stdout + second.stderr
	assert "lists Top, Side in another order than at the last recording" in second.stdout
	session = sessions(tmp_path)[1]
	assert recorded(session) == {"Top": "emu0", "Side": "emu1"} # each camera process opened the same camera
	with open(str(session / "session.json")) as f:
		cams = json.load(f)["cameras"]
	assert [(c["name"], c["serial"], c["namedBy"]) for c in cams] == [("Top", "emu0", "remembered"),
		("Side", "emu1", "remembered")]

	third = acquire(tmp_path, "emu1,emu0") # the cables left where they are now: said quietly, not as a new swap
	assert third.returncode == 0, third.stdout + third.stderr
	assert "another order" not in third.stdout and "!!" not in third.stdout
	assert "Top, Side are not in the camera driver's order, as at the last recording" in third.stdout
	assert recorded(sessions(tmp_path)[2]) == {"Top": "emu0", "Side": "emu1"}
