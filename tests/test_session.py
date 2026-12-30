"""
campy-session (campy/session.py): one command that starts campy-live,
campy-live-view and campy-acquire, from one config, and ends them together,
the recording first. End to end with emulated cameras, and campy-live
--model none (no torch), this test's python standing in for campy-live's.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import types
from datetime import datetime

import numpy as np
import pytest
import yaml

from campy import defaults, keepawake, session
from simboard import SimBoard
from test_emu import write_clip
from test_post import FakeAwake, held_in

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POSIX = pytest.mark.skipif(sys.platform == "win32", reason="signals and process groups as on Linux and macOS")


@pytest.fixture
def home(tmp_path, monkeypatch):
	# ~/.campy of the test's own: the lock, envs.json and the status
	h = tmp_path / "home"
	h.mkdir()
	monkeypatch.setenv("HOME", str(h))
	monkeypatch.setenv("USERPROFILE", str(h))
	monkeypatch.delenv("CAMPY_LIVE_PYTHON", raising=False)
	return h


def write_config(path, acquire, **sections):
	text = yaml.safe_dump(acquire, sort_keys=False)
	for name, value in sections.items():
		text += yaml.safe_dump({name: value}, sort_keys=False)
	path.write_text(text)
	return path


# ------------------------------------------------------------------ the config

def test_the_sections_are_checked_and_taken_out(tmp_path):
	config = write_config(tmp_path / "c.yaml", {"numCams": 2, "videoFolder": "x", "liveFeedName": "f"},
		live={"model": "none", "animals": 3, "env": {"CUDA_VISIBLE_DEVICES": 0}}, view=False)
	c = session.Config(str(config), ["--recTimeInSec", "60"])
	assert c.live["model"] == "none" and c.live["animals"] == 3 and c.live["required"] is False
	assert c.live["restart"] is True and c.live["args"] == []
	assert c.view["show"] is False
	assert c.Value("recTimeInSec") == 60 and c.Value("numCams") == 2 and c.Value("frameRate") == 100 # campy's default
	acquire = yaml.safe_load(c.AcquireYaml()) # every setting, the command line's, the feed on for campy-live
	assert acquire["liveFeed"] is True and acquire["recTimeInSec"] == 60 and acquire["frameRate"] == 100
	assert "extends" not in acquire
	assert c.Cameras() == (2, ["Camera0", "Camera1"])


def test_a_typo_in_a_section_says_what_was_meant(tmp_path):
	config = write_config(tmp_path / "c.yaml", {"numCams": 1}, live={"model": "none", "calibraton": "c.toml"})
	with pytest.raises(session.SessionError, match=r'live\.calibraton: .* Did you mean "calibration"\?'):
		session.Config(str(config))


def test_wrong_kinds_are_refused(tmp_path):
	config = write_config(tmp_path / "c.yaml", {"numCams": 1}, live={"model": "none", "animals": "five"})
	with pytest.raises(session.SessionError, match=r"live\.animals: 'five' is not a whole number"):
		session.Config(str(config))
	config = write_config(tmp_path / "c.yaml", {"numCams": 1}, live={"model": "none", "required": 1})
	with pytest.raises(session.SessionError, match=r"live\.required: 1 is not True or False"):
		session.Config(str(config))


def test_yaml_on_as_a_key_is_explained(tmp_path):
	(tmp_path / "c.yaml").write_text("numCams: 1\nview:\n  on: false\n") # YAML reads on as True
	with pytest.raises(session.SessionError, match=r"the key True is not text .* It takes: show, args, keep_open"):
		session.Config(str(tmp_path / "c.yaml"))


def test_trained_models_need_both_folders(tmp_path):
	config = write_config(tmp_path / "c.yaml", {"numCams": 1}, live={"centroid": "c"})
	with pytest.raises(session.SessionError, match="instance"):
		session.Config(str(config))


def test_campy_session_sets_the_folder_and_stop_file_itself(tmp_path):
	config = write_config(tmp_path / "c.yaml", {"numCams": 1})
	with pytest.raises(session.SessionError, match="sessionPath: campy-session sets it itself"):
		session.Config(str(config), ["--sessionPath", "x"])


def test_without_a_live_section_the_view_follows_display_frame_rate(tmp_path):
	# displayFrameRate 0: no view, and the feed as configured
	c = session.Config(str(write_config(tmp_path / "c.yaml", {"numCams": 1, "displayFrameRate": 0})))
	assert c.live is None and c.view["show"] is False and not c.Feed()
	assert yaml.safe_load(c.AcquireYaml())["liveFeed"] is False
	# Above 0 (campy's default, 10): the view shows the cameras alone, from the feed
	c = session.Config(str(write_config(tmp_path / "c.yaml", {"numCams": 1})))
	assert c.live is None and c.view["show"] is True and c.Feed()
	acquire = yaml.safe_load(c.AcquireYaml())
	assert acquire["liveFeed"] is True and acquire["displayFrameRate"] == 10
	# view: says it alone
	c = session.Config(str(write_config(tmp_path / "c.yaml", {"numCams": 1, "displayFrameRate": 10}, view=False)))
	assert c.view["show"] is False and not c.Feed()
	c = session.Config(str(write_config(tmp_path / "c.yaml", {"numCams": 1, "displayFrameRate": 0}, view=True)))
	assert c.view["show"] is True and c.Feed()


def test_the_view_without_tracking_runs_at_display_frame_rate(tmp_path, monkeypatch):
	started = []
	monkeypatch.setattr(session.Part, "Start", lambda part: started.append(part.command) or part)
	config = write_config(tmp_path / "c.yaml", {"numCams": 2, "displayFrameRate": 7.5, "liveFeedName": "rig",
		"alertTriggerPauseSec": 60})
	s = session.Session(session.Config(str(config)), live_python="py")
	s.folder, s.logs = str(tmp_path), str(tmp_path / "logs")
	s.StartView()
	assert started == [["py", "-P", "-m", "campy.liveview", "--cameras", "2", "--name", "rig", "--fps", "7.5",
		"--pause-sec", "60.0", "--stop-sec", "10.0"]] # alertNoFramesSec: campy's default
	# With tracking, the view keeps up with campy-live's results: no --fps
	config = write_config(tmp_path / "c.yaml", {"numCams": 2, "displayFrameRate": 7.5}, live={"model": "none"})
	s = session.Session(session.Config(str(config)), live_python="py")
	assert s.RateArgs() == []


def test_with_recorder_s_audio_the_view_opens_with_its_audio_section_shown(tmp_path, monkeypatch):
	# The owner's wish (18 December 2026): when the config records audio with RECORDER's ring buffer (avisoft: with
	# ring: true), the viewer starts with its audio section shown; view: args can still start it hidden. Without the
	# ring, hidden: RECORDER lets the section read nothing while it records (the owner's choice, 19 December). The
	# command campy-session builds is read by campy-live-view's own argument parser
	from campy import liveview
	started = []
	monkeypatch.setattr(session.Part, "Start", lambda part: started.append(part.command) or part)

	def Shown(**sections):
		config = write_config(tmp_path / "c.yaml", {"numCams": 2, "displayFrameRate": 10}, **sections)
		s = session.Session(session.Config(str(config)), live_python="py")
		s.folder, s.logs = str(tmp_path), str(tmp_path / "logs")
		started.clear()
		s.StartView()
		[command] = started
		assert command[:4] == ["py", "-P", "-m", "campy.liveview"]
		return liveview.ParseArgs(command[4:]).audio

	audio = {"config": "lab416", "ring": True}
	assert Shown(avisoft=audio) is True
	assert Shown(avisoft=audio, view={"args": ["--no-audio"]}) is False
	assert Shown(avisoft=audio, view={"show": True, "args": ["--audio-seconds", "3"]}) is True
	# RECORDER without its ring buffer (ring's default, false): hidden at first, unless view: args say --audio
	assert Shown(avisoft={"config": "lab416"}) is False
	assert Shown(avisoft={"config": "lab416", "ring": False}) is False
	assert Shown(avisoft={"config": "lab416"}, view={"args": ["--audio"]}) is True
	# Without audio, hidden at first, as before; view: args can show it
	assert Shown() is False
	assert Shown(view={"args": ["--audio"]}) is True


def test_campy_acquire_under_campy_session_opens_no_view_of_its_own(monkeypatch):
	# campy-session starts campy-acquire with CAMPY_LAUNCHER in its environment (manifest.LAUNCHER_ENV)
	from campy import acquireview, configurator, manifest
	assert session.LAUNCHER_ENV == manifest.LAUNCHER_ENV
	p = configurator.DefaultParams()
	monkeypatch.delenv(manifest.LAUNCHER_ENV, raising=False)
	assert p["displayFrameRate"] > 0 and acquireview.Wanted(p)
	monkeypatch.setenv(manifest.LAUNCHER_ENV, session.VERSION)
	assert not acquireview.Wanted(p)


def test_campy_lives_options_come_from_the_config(tmp_path):
	config = write_config(tmp_path / "c.yaml", {"numCams": 3, "liveFeedName": "rig", "frameHeight": 1024,
		"frameWidth": 1280, "pixelFormatInput": "gray"}, live={"centroid": "C", "instance": "I", "animals": 4,
		"calibration": "cal.toml", "args": ["--engine", "off"]})
	s = session.Session(session.Config(str(config)), live_python="py")
	s.folder, s.logs = str(tmp_path), str(tmp_path / "logs")
	command = s.LiveCommand(1)
	text = " ".join(command)
	for part in ("py -m campy.live --cameras 3 --name rig --model sleap", "--centroid C --instance I",
			"--animals 4 --max-instances 5", "--calibration cal.toml", "--frame-shape 1024x1280x1", "--engine off",
			"--ready-file", "--stop-file", "--wait-sec 600"):
		assert part in text, (part, text)
	assert command[command.index("--out") + 1] == str(tmp_path / "campy-live")
	assert s.LiveCommand(2)[s.LiveCommand(2).index("--out") + 1] == str(tmp_path / "campy-live.part2")


def test_the_panels_live_tracking_switch_leaves_the_live_section_out(tmp_path):
	config = write_config(tmp_path / "c.yaml", {"numCams": 2, "videoFolder": str(tmp_path / "data")},
		live={"model": "none", "animals": 3})
	c = session.Config(str(config), switches={"live": False})
	assert c.live is None and c.switched_off == ["live"] and c.Feed()
	assert c.view["show"] is True # the view it would have had, showing the cameras
	assert "live" not in yaml.safe_load(c.AcquireYaml())
	s = session.Session(c)
	s.MakeFolder()
	with open(os.path.join(s.logs, "session-config.yaml"), encoding="utf-8") as f:
		first = f.readline()
	assert first.startswith("# Switched off on campy-session panel's page, for this recording: Live tracking")
	# On, or not given: as before
	assert session.Config(str(config), switches={"live": True}).live["animals"] == 3
	assert session.Config(str(config)).switched_off == []
	with pytest.raises(session.SessionError, match="No switch called lasers"):
		session.Config(str(config), switches={"lasers": False})


def test_the_panels_animal_count_is_the_configs_live_animals_for_that_recording(tmp_path):
	# campy-session panel's count (Config(live={"animals": n})): --animals and --max-instances, as live.animals would,
	# and session-config.yaml / campy-acquire.yaml say it came from the page
	config = write_config(tmp_path / "c.yaml", {"numCams": 2, "liveFeedName": "rig"},
		live={"centroid": "C", "instance": "I", "animals": 2})
	c = session.Config(str(config), live={"animals": 3})
	s = session.Session(c, live_python="py")
	s.folder, s.logs = str(tmp_path), str(tmp_path / "logs")
	text = " ".join(s.LiveCommand(1))
	assert "--animals 3 --max-instances 3" in text and "--animals 2" not in text
	assert s.StatusDict()["live_models"] == {"centroid": "C", "instance": "I", "picked": False, "animals": 3}
	line = next(l for l in c.AcquireYaml().splitlines() if l.strip().startswith("animals:"))
	assert "3" in line and "entered on campy-session panel's page" in line, line
	assert "animals: 2" in open(config).read() # the config itself is as it was
	# A --max-instances in live.args stays, in either spelling
	for args in (["--max-instances", "4"], ["--max-instances=4"]):
		config = write_config(tmp_path / "c.yaml", {"numCams": 2}, live={"model": "none", "args": args})
		s = session.Session(session.Config(str(config), live={"animals": 3}), live_python="py")
		s.folder, s.logs = str(tmp_path), str(tmp_path / "logs")
		command = s.LiveCommand(1)
		assert command[command.index("--animals") + 1] == "3" and command.count("--max-instances") == len(args) - 1
		assert session.LiveMaxInstances(args) == 4
	assert session.LiveMaxInstances(["--engine", "off"]) is None and session.LiveMaxInstances(["--max-instances"]) is None


def test_with_3d_campy_live_gets_one_spare_detection_per_camera_frame(tmp_path):
	# --max-instances = animals + 1 with a calibration (a mouse found twice no longer pushes another out), = animals
	# without one; a --max-instances in live.args is kept
	def command(live, **more):
		config = write_config(tmp_path / "c.yaml", dict({"numCams": 2}, **more), live=dict({"model": "none"}, **live))
		s = session.Session(session.Config(str(config)), live_python="py")
		s.folder, s.logs = str(tmp_path), str(tmp_path / "logs")
		c = s.LiveCommand(1)
		return c, session.LiveDefaultWarnings(s.config)
	c, warned = command({"animals": 3, "calibration": "cal.toml"})
	assert c[c.index("--max-instances") + 1] == "4" and c[c.index("--animals") + 1] == "3"
	assert len(warned) == 1 and warned[0].startswith("--max-instances not set: since {} the default is live.animals + 1 "
		"with live.calibration (was live.animals)".format("2.10.0")), warned
	assert "defaultWarnings: False silences these" in defaults.Message(warned, "campy-session")
	c, warned = command({"animals": 3})
	assert c[c.index("--max-instances") + 1] == "3" and warned == []
	c, warned = command({"animals": 3, "calibration": "cal.toml", "args": ["--max-instances", "3"]})
	assert c.count("--max-instances") == 1 and c[c.index("--max-instances") + 1] == "3" and warned == []
	# live.animals 0: campy-live's own --animals and --max-instances, none given
	c, warned = command({"calibration": "cal.toml"})
	assert "--max-instances" not in c and "--animals" not in c and warned == []
	# A config written for this default, or with the warnings off, isn't told
	assert command({"animals": 3, "calibration": "cal.toml"}, defaultsVersion=defaults.NEXT)[1] == []
	assert command({"animals": 3, "calibration": "cal.toml"}, defaultWarnings=False)[1] == []
	assert session.MaxInstancesFor(5, "cal.toml") == 6 and session.MaxInstancesFor(5, "") == 5


# ------------------------------------------------------------------ campy-live's environment

def test_campy_lives_python_is_found_in_order(home, monkeypatch):
	with pytest.raises(session.SessionError, match="campy-session register-live"):
		session.LivePython({"python": ""})
	envs = home / ".campy" / "envs.json"
	envs.parent.mkdir()
	envs.write_text(json.dumps({"live": {"python": "/registered/python"}}))
	assert session.LivePython({"python": ""}) == ("/registered/python", "registered in {}".format(envs))
	monkeypatch.setenv("CAMPY_LIVE_PYTHON", "/from/env")
	assert session.LivePython({"python": ""})[0] == "/from/env"
	assert session.LivePython({"python": "/from/config"})[0] == "/from/config"


def test_register_live_writes_this_python(home, capsys):
	assert session.Register([]) == 0
	envs = json.loads((home / ".campy" / "envs.json").read_text())
	assert envs["live"]["python"] == sys.executable
	assert "written to" in capsys.readouterr().out


def test_the_live_environment_must_run_the_same_feed_code(tmp_path):
	env = dict(os.environ, PYTHONPATH=REPO)
	found = session.CheckLiveEnv(sys.executable, env)
	assert found["feed"] == session.FeedCode()[1]
	other = tmp_path / "other"
	shutil.copytree(os.path.join(REPO, "campy"), str(other / "campy"))
	with open(str(other / "campy" / "livefeed.py"), "a") as f:
		f.write("\n# another campy\n")
	with pytest.raises(session.SessionError, match="runs another campy than this one"):
		session.CheckLiveEnv(sys.executable, dict(os.environ, PYTHONPATH=str(other)))


def test_the_live_environment_needs_sleap_nn_0_3_5(tmp_path):
	found = session.CheckLiveEnv(sys.executable, dict(os.environ, PYTHONPATH=REPO))
	assert "sleap_nn_version" in found
	ok = {"torch": True, "sleap_nn": True, "sleap_nn_version": "0.3.5"}
	assert session.LiveEnvProblem("py", ok, "sleap") is None
	assert session.LiveEnvProblem("py", dict(ok, sleap_nn_version="0.3.6.dev2+gabc"), "sleap") is None
	assert session.LiveEnvProblem("py", dict(ok, sleap_nn_version="0.4.0a1"), "sleap") is None
	old = session.LiveEnvProblem("py", dict(ok, sleap_nn_version="0.3.3"), "sleap")
	assert "has sleap-nn 0.3.3" in old and "sleap-nn>=0.3.5" in old
	assert "has no torch or sleap-nn" in session.LiveEnvProblem("py", dict(ok, torch=False), "sleap")
	assert session.LiveEnvProblem("py", {"torch": False, "sleap_nn": False, "sleap_nn_version": None}, "none") is None
	from campy import live
	assert session.LIVE_SLEAP_NN == live.SLEAP_NN


def started(args):
	# A child whose command line reads as its own. On Linux, Popen returns while exec is still setting the child up:
	# a command line read then is empty (8% of reads on Linux, Python 3.12), so SessionProcess called it no
	# campy-session and Take didn't raise (CI, 1 December 2026). A real campy-session writes its lock long after that
	import psutil
	p = subprocess.Popen(args)
	end = time.monotonic() + 30
	while args[-1] not in psutil.Process(p.pid).cmdline():
		if time.monotonic() > end:
			p.kill()
			p.wait()
			raise AssertionError("{}'s command line never read as {}".format(p.pid, args))
		time.sleep(0.01)
	return p


def test_one_campy_session_at_a_time(home):
	lock = session.Lock().Take()
	children = []
	try:
		other = started([sys.executable, "-c", "import time; time.sleep(120)", "campy-session-standin"])
		children.append(other)
		stranger = started([sys.executable, "-c", "import time; time.sleep(120)"])
		children.append(stranger)
		with open(lock.path, "w") as f:
			f.write("{} x\n".format(other.pid)) # another live campy-session holds it
		with pytest.raises(session.SessionError, match="Another campy-session is running"):
			session.Lock().Take()
		with open(lock.path, "w") as f:
			f.write("999999999 x\n") # one that ended without removing it
		session.Lock().Take().Release()
		with open(lock.path, "w") as f:
			f.write("{} x\n".format(stranger.pid)) # its pid another program's now (after a power cut): not campy
		session.Lock().Take().Release()
	finally:
		for p in children:
			p.kill()
			p.wait()
		lock.Release()


def test_campy_session_note_adds_a_note(tmp_path):
	# The command the docs give (campy-session note <folder> "text"), run as campy-session is
	(tmp_path / "session.json").write_text(json.dumps({"schema": 1, "annotations": [], "x": 1}))
	env = dict(os.environ, PYTHONPATH=REPO)
	out = subprocess.run([sys.executable, "-m", "campy.session", "note", str(tmp_path), "M3 lost its ear tag"],
		env=env, capture_output=True, text=True, timeout=60)
	assert out.returncode == 0, out.stderr
	data = json.loads((tmp_path / "session.json").read_text())
	assert data["x"] == 1 and [n["text"] for n in data["annotations"]] == ["M3 lost its ear tag"]
	out = subprocess.run([sys.executable, "-m", "campy.session", "note", str(tmp_path / "nothing"), "x"], env=env,
		capture_output=True, text=True, timeout=60)
	assert out.returncode == 1 and "has no session.json" in out.stderr
	out = subprocess.run([sys.executable, "-m", "campy.session"], env=env, capture_output=True, text=True, timeout=60)
	assert out.returncode == 2 and "campy-session note <recording folder>" in out.stderr


# ------------------------------------------------------------------ end to end

NAMES = ["Camera0", "Camera1"]


def emu_session(tmp_path, home, rec_s, live=None, view=False, feed="campy-test-session", post=None):
	clips = tmp_path / "clips"
	for name in NAMES:
		(clips / name).mkdir(parents=True)
		write_clip(str(clips / name / "clip.mp4"), frames=7)
	acquire = {"numCams": len(NAMES), "cameraMake": "emu", "videoFolder": clips.as_posix(),
		"videoFilename": "emuclip.mp4", "frameRate": 20, "recTimeInSec": rec_s, "chunkLengthInSec": 1,
		"displayFrameRate": 0, "pixelFormatInput": "gray", "pixelFormatOutput": "yuv420p", "gpuID": -1,
		"codec": "h264", "preflight": "off", "liveFeedName": "{}-{}".format(feed, os.getpid()),
		"alertDiskFreeGB": 1} # a CI runner can have less than the default's 20 GB free: the panel's check would warn
	sections = {"view": view, "post": post if post is not None else {"remux": False, "export": False}}
	if live is not None:
		sections["live"] = dict({"python": sys.executable}, **live)
	return write_config(tmp_path / "config.yaml", acquire, **sections), clips


def start(tmp_path, home, config, *args, group=False, env=None):
	env = dict(os.environ, PYTHONPATH=REPO, PYTHONUNBUFFERED="1", HOME=str(home), USERPROFILE=str(home), **(env or {}))
	env.pop("IMAGEIO_FFMPEG_EXE", None)
	env.pop("CAMPY_LIVE_PYTHON", None)
	proc = subprocess.Popen([sys.executable, "-m", "campy.session", "run", str(config)] + list(args), cwd=str(tmp_path),
		env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=group)
	lines = []
	proc.reader = threading.Thread(target=lambda: lines.extend(proc.stdout), daemon=True)
	proc.reader.start()
	return proc, lines


def wait_for(lines, pattern, timeout=60):
	# Asserted with "".join(lines) as its message: everything campy-session said. Pytest shortens the list itself to
	# its first two lines, and a wait that ran out once on CI (12 November, campy-live never said "Logging to") left
	# nothing else to go on
	t0 = time.monotonic()
	while time.monotonic() - t0 < timeout:
		if any(re.search(pattern, line) for line in list(lines)):
			return True
		time.sleep(0.1)
	return False


def the_folder(clips):
	folder, = [d for d in clips.iterdir() if re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(_\d+)?", d.name)]
	return folder


def frames(folder, name):
	import imageio
	video = imageio.get_reader(str(folder / name / "emuclip.mp4"))
	try:
		return video.count_frames()
	finally:
		video.close()


def recorded(folder):
	# Each camera: its video's frames, which match its hosttimes.npy
	counts = []
	for name in NAMES:
		n = frames(folder, name)
		assert n == len(np.load(str(folder / name / "hosttimes.npy"))), name
		counts.append(n)
	return counts


def test_a_calibration_recordings_board_and_its_coverage(tmp_path, home):
	# campy-session's way: board.toml, from post: calibrate:, is in the folder before the cameras start, its viewer looks
	# for that board in the live feed, and what it saw (none, in this clip) is in the folder for the panel
	pytest.importorskip("cv2")
	from campy import boardcoverage
	config, clips = emu_session(tmp_path, home, 3, view={"args": ["--no-window"]}, feed="campy-test-board", post={
		"remux": False, "export": False, "calibrate": {"calibrat3": str(tmp_path / "none"), "board": {"board_x": 12}}})
	for name in NAMES:
		shutil.copy(str(clips / name / "clip.mp4"), str(clips / name / "calibration.mp4"))
	config.write_text(config.read_text().replace("emuclip.mp4", "emucalibration.mp4"))
	proc, lines = start(tmp_path, home, config)
	proc.wait(timeout=120)
	out = "".join(lines)
	folder, = [d for d in clips.iterdir() if d.name.endswith("_calibration")]
	assert boardcoverage.ReadBoard(folder / "board.toml")["board_x"] == 12, out
	log = (folder / "logs" / "campy-live-view.log").read_text()
	assert "A calibration recording: how well the board covers each camera is shown (12 x 9 squares" in log, log
	report = boardcoverage.ReadReport(folder)
	assert report["enough"] is False and report["missing"][0].startswith("No camera has seen the board yet."), log


def test_a_tracked_recording_in_one_command(tmp_path, home):
	config, clips = emu_session(tmp_path, home, 3, live={"model": "none"})
	proc, lines = start(tmp_path, home, config)
	proc.wait(timeout=120)
	proc.reader.join(30) # the process can have ended before its last lines are read
	assert not proc.reader.is_alive()
	out = "".join(lines)
	assert proc.returncode == 0, out
	folder = the_folder(clips)
	assert recorded(folder) == [60, 60]
	# Everything in the recording's folder, each program's output marked here
	logs = folder / "logs"
	assert sorted(p.name for p in logs.iterdir()) == ["campy-acquire.log", "campy-acquire.yaml", "campy-live.log",
		"campy-live.ready", "campy-watch.log", "post.json", "post.log", "session-config.original.yaml",
		"session-config.yaml"]
	assert "campy-watch: watching Camera0, Camera1." in (logs / "campy-watch.log").read_text()
	assert "campy-watch: the recording ended." in (logs / "campy-watch.log").read_text()
	# Each on its own, with the whole output as its message: pytest shortens the output in "a in out and b in out", so
	# three failures on CI didn't show what campy-session had said instead
	for text in ("[acquire] Camera0 saved 60 frames", "[live]", "campy-live is ready",
			"campy-live finished: the feed ended."):
		assert text in out, "{!r} is not in what campy-session said:\n{}".format(text, out)
	ran = yaml.safe_load((logs / "campy-acquire.yaml").read_text())
	assert ran["liveFeed"] is True and ran["recTimeInSec"] == 3
	assert "live:" in (logs / "session-config.original.yaml").read_text()
	assert yaml.safe_load((logs / "session-config.yaml").read_text())["live"]["model"] == "none"
	summary = json.loads((folder / "campy-live.json").read_text())
	assert summary["ended"] == "the recording ended" and summary["sets"] > 30
	status = json.loads((folder / "launcher.json").read_text())
	assert status["state"] == "done" and status["parts"]["acquire"]["exit_code"] == 0
	assert status["parts"]["watch"]["exit_code"] == 0
	assert status["live"][0]["exit_code"] == 0 and status["problems"] == []
	assert json.loads((home / ".campy" / "status" / "launcher.json").read_text())["folder"] == str(folder)
	assert not (home / ".campy" / "status" / "launcher.lock").exists()


def test_campy_acquire_alone_with_logs(tmp_path, home):
	# No live section: campy-acquire alone, its log in the recording's folder
	config, clips = emu_session(tmp_path, home, 2)
	proc, lines = start(tmp_path, home, config)
	proc.wait(timeout=120)
	assert proc.returncode == 0, "".join(lines)
	folder = the_folder(clips)
	assert recorded(folder) == [40, 40]
	assert not (folder / "campy-live.npy").exists()


def everything_in(folder):
	# Every file in the folder and below it, with what it holds
	return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def changed_files(before, after):
	return sorted(name for name in set(before) | set(after) if before.get(name) != after.get(name))


@pytest.mark.parametrize("audio", [False, pytest.param(True, marks=pytest.mark.skipif(sys.platform == "win32",
	reason="the stand-in RECORDER runs as a program of its own on Linux and macOS"))])
def test_a_second_run_into_a_folder_that_holds_a_recording_changes_nothing_in_it(tmp_path, home, audio):
	# sessionFolder: false records into videoFolder itself, so the same config run again finds the first recording
	# there. campy-acquire refuses it ("Nothing in the folder is changed", docs/acquire.md), but campy-session wrote
	# into it before campy-acquire started: its logs and launcher.json, and its devices' files, as Devices.Before
	# started them (RECORDER's avisoft.json and configuration copy; SpikeGLX's run and the Pico's folder too). Found
	# by the red team's lifecycle pass
	config, clips = emu_session(tmp_path, home, 2)
	with open(config, "a") as f:
		f.write("sessionFolder: false\n")
		if audio:
			from test_avisoft import a_program # here, not at the top: test_avisoft imports this module
			(tmp_path / "lab416.ini").write_text("")
			f.write("avisoft: {{config: {}, exe: {}}}\n".format(json.dumps(str(tmp_path / "lab416.ini")),
				json.dumps(a_program(tmp_path))))
	proc, lines = start(tmp_path, home, config)
	proc.wait(timeout=120)
	assert proc.returncode == 0, "".join(lines)
	assert recorded(clips) == [40, 40] # the first recording, in videoFolder itself
	if audio:
		record = json.loads((clips / "audio" / "avisoft.json").read_text())
		assert record["started"] < record["stopped"] and record["end"].startswith("closed ")
	first = everything_in(clips)

	proc, lines = start(tmp_path, home, config) # the same config again
	proc.wait(timeout=120)
	out = "".join(lines)
	assert proc.returncode == 1, out
	changed = changed_files(first, everything_in(clips))
	assert changed == [], "the second run changed the first recording's {}\n{}".format(", ".join(changed), out)
	assert "campy-session: Stopped before recording: {} already holds a recording, and campy never replaces " \
		"one.".format(clips) in out, out
	assert "[acquire]" not in out and "Audio: recording into" not in out, out # neither campy-acquire nor RECORDER ran


@pytest.mark.parametrize("video", [True, False])
def test_no_device_starts_in_a_folder_that_holds_a_recording(tmp_path, home, monkeypatch, video):
	# SpikeGLX's run, the Pico and RECORDER start (Devices.Before) before campy-acquire, which refuses a folder that
	# holds a recording; with video off there is no campy-acquire at all. campy-session refuses it first, by the same
	# rule, and keeps no folder: the panel then copies nothing
	rec = tmp_path / "rec"
	rec.mkdir()
	(rec / "session.json").write_text('{"status": "done"}')
	config = write_config(tmp_path / "c.yaml", {"numCams": 2, "cameraMake": "emu", "videoFolder": str(rec),
		"sessionFolder": False, "frameRate": 20, "recTimeInSec": 60, "preflight": "off", "liveFeedName": "x"},
		view=False, post={"remux": False, "export": False})
	monkeypatch.setattr(session, "Alert", lambda *a, **k: None)
	s = session.Session(session.Config(str(config)))
	started = []

	def Before(s):
		started.append("devices")
		raise session.SessionError("the devices started")
	s.devices = types.SimpleNamespace(Before=Before, After=lambda s, code: None, Status=lambda: None,
		pico=object(), sglx=object(), plan=None)
	s.config.video = video
	first = everything_in(rec)
	with pytest.raises(session.SessionError, match=re.escape("Stopped before recording: {} already holds a recording, "
			"and campy never replaces one. These files are there:\n  session.json\n".format(rec))):
		s.Run()
	assert started == [] and s.folder is None
	assert changed_files(first, everything_in(rec)) == []


@POSIX
def test_ctrl_c_stops_the_recording_and_campy_live_tracks_to_its_end(tmp_path, home):
	# Ctrl-C in the console: every process of the console's group gets it, as a terminal sends it.
	# campy-acquire stops its cameras; campy-live, apart from it, ends with the feed.
	config, clips = emu_session(tmp_path, home, 60, live={"model": "none"})
	proc, lines = start(tmp_path, home, config, group=True)
	try:
		assert wait_for(lines, r"\[acquire\] Camera1 collected 40 frames"), "".join(lines)
		os.killpg(proc.pid, signal.SIGINT)
		proc.wait(timeout=60)
	finally:
		if proc.poll() is None:
			os.killpg(proc.pid, signal.SIGKILL)
	out = "".join(lines)
	assert proc.returncode == 0, out
	folder = the_folder(clips)
	counts = recorded(folder)
	assert 40 <= min(counts) and max(counts) < 400, counts
	# Once (5 November, Python 3.9, Linux) it wasn't there; what campy-session said, if it happens again
	assert (folder / "campy-live.json").exists(), out
	summary = json.loads((folder / "campy-live.json").read_text())
	assert summary["ended"] == "the recording ended", summary
	assert not (folder / "logs" / "campy-acquire.stop").exists() # campy-acquire removed it


@POSIX
def test_ctrl_c_as_the_recording_starts_ends_campy_session_at_once(tmp_path, home):
	# Ctrl-C to the console just as campy-live is ready: campy-acquire stops as it starts, with no frames (or dies of it
	# as it loads). campy-live and campy-watch then wait for a feed that never comes (or came and ended before they
	# looked: they don't take an ended one) until campy-session ends, and campy-session waited LIVE_END_S (60 s) for
	# each. With nothing recorded, it asks them to stop at once
	config, clips = emu_session(tmp_path, home, 30, live={"model": "none"})
	proc, lines = start(tmp_path, home, config, group=True)
	try:
		assert wait_for(lines, r"\[session\] campy-live is ready"), "".join(lines)
		os.killpg(proc.pid, signal.SIGINT)
		t0 = time.monotonic()
		try:
			proc.wait(timeout=60)
		except subprocess.TimeoutExpired:
			pass
		took = time.monotonic() - t0
	finally:
		if proc.poll() is None:
			os.killpg(proc.pid, signal.SIGKILL)
	out = "".join(lines)
	assert took < 30, (took, out)
	assert "Ctrl-C" in out, out


@POSIX
def test_campy_live_that_dies_is_started_again_and_the_recording_goes_on(tmp_path, home):
	# Started again 1 s after it died, not 10 (CAMPY_TEST_LIVE_RESTART_S), so that it records 10 s, not 16
	config, clips = emu_session(tmp_path, home, 10, live={"model": "none"})
	proc, lines = start(tmp_path, home, config, env={"CAMPY_TEST_LIVE_RESTART_S": "1,60,300"})
	try:
		assert wait_for(lines, r"\[live\] .*Logging to"), "".join(lines)
		folder = the_folder(clips)
		pid = json.loads((folder / "launcher.json").read_text())["live"][0]["pid"]
		os.kill(pid, signal.SIGKILL)
		proc.wait(timeout=120)
	finally:
		if proc.poll() is None:
			proc.kill()
	out = "".join(lines)
	assert proc.returncode == 0, out
	assert recorded(folder) == [200, 200]
	assert "campy-live stopped while the cameras record (exit code -9)" in out
	assert "Starting it again in 1 s." in out and "Starting campy-live again (campy-live.part2)" in out
	status = json.loads((folder / "launcher.json").read_text())
	assert status["live_restarts"] == 1 and status["live"][1]["exit_code"] == 0
	assert json.loads((folder / "campy-live.part2.json").read_text())["ended"] == "the recording ended"


@POSIX
def test_without_restart_campy_live_stays_down_and_the_recording_goes_on(tmp_path, home):
	config, clips = emu_session(tmp_path, home, 5, live={"model": "none", "restart": False})
	proc, lines = start(tmp_path, home, config)
	try:
		assert wait_for(lines, r"\[live\] .*Logging to"), "".join(lines)
		folder = the_folder(clips)
		os.kill(json.loads((folder / "launcher.json").read_text())["live"][0]["pid"], signal.SIGKILL)
		proc.wait(timeout=120)
	finally:
		if proc.poll() is None:
			proc.kill()
	out = "".join(lines)
	assert proc.returncode == 0, out
	assert recorded(folder) == [100, 100]
	assert "It is not started again (live.restart is false)." in out


@POSIX
def test_the_recording_outlives_campy_session(tmp_path, home):
	# campy-session killed mid-recording: campy-acquire records on to recTimeInSec, and campy-live to its end
	config, clips = emu_session(tmp_path, home, 6, live={"model": "none"})
	proc, lines = start(tmp_path, home, config)
	assert wait_for(lines, r"\[acquire\] Camera1 collected 20 frames"), "".join(lines)
	folder = the_folder(clips)
	status = json.loads((folder / "launcher.json").read_text())
	acquire, live = status["parts"]["acquire"]["pid"], status["live"][0]["pid"]
	proc.kill()
	proc.wait()
	import psutil
	for pid in (acquire, live):
		try:
			psutil.Process(pid).wait(timeout=90)
		except psutil.NoSuchProcess:
			pass
	assert recorded(folder) == [120, 120]
	assert json.loads((folder / "campy-live.json").read_text())["ended"] == "the recording ended"


def test_campy_live_that_cannot_start_leaves_the_recording_alone_or_stops_it(tmp_path, home):
	bad = {"centroid": str(tmp_path / "no-such-model"), "instance": str(tmp_path / "no-such-model")}
	config, clips = emu_session(tmp_path, home, 2, live=dict(bad, required=True))
	# This python may have no torch or sleap-nn: campy-session then stops before anything starts; else campy-live does
	proc, lines = start(tmp_path, home, config)
	proc.wait(timeout=120)
	out = "".join(lines)
	assert proc.returncode == 1, out
	assert "No recording: campy-live did not start" in out or "has no torch or sleap-nn" in out
	assert not any((d / "Camera0").exists() for d in clips.iterdir() if d.is_dir())


def test_campy_live_that_cannot_start_and_is_not_required(tmp_path, home):
	# --model random needs torch; without it campy-live stops as it starts, and the cameras record anyway
	pytest.importorskip("yaml")
	try:
		import torch # noqa: F401
		pytest.skip("this python has torch: --model random would start")
	except ImportError:
		pass
	config, clips = emu_session(tmp_path, home, 2, live={"model": "random"})
	proc, lines = start(tmp_path, home, config)
	proc.wait(timeout=120)
	out = "".join(lines)
	assert proc.returncode == 0, out
	assert "campy-live stopped as it started" in out and "Recording without tracking." in out
	assert recorded(the_folder(clips)) == [40, 40]


def test_a_config_on_a_profile(tmp_path, monkeypatch):
	# extends: a rig profile in ~/.campy/configs (CAMPY_CONFIG_DIR): its keys, and its sections combined one level
	# deep, as campy-acquire combines them; the config campy-acquire runs is one file, profile included
	profiles = tmp_path / "profiles"
	profiles.mkdir()
	monkeypatch.setenv("CAMPY_CONFIG_DIR", str(profiles))
	write_config(profiles / "rig.yaml", {"numCams": 3, "frameRate": 60, "liveFeedName": "rigfeed"},
		live={"model": "sleap", "centroid": "C", "instance": "I", "animals": 5}, post={"remux": "keep"})
	config = write_config(tmp_path / "today.yaml", {"extends": "rig", "recTimeInSec": 600}, live={"animals": 3})
	c = session.Config(str(config))
	assert c.Value("numCams") == 3 and c.Value("frameRate") == 60 and c.Value("recTimeInSec") == 600
	assert (c.live["centroid"], c.live["instance"], c.live["animals"]) == ("C", "I", 3)
	assert c.post["remux"] == "keep"
	ran = yaml.safe_load(c.AcquireYaml())
	assert "extends" not in ran and ran["numCams"] == 3 and ran["liveFeedName"] == "rigfeed" and ran["liveFeed"] is True


def test_view_true_or_false_is_short_for_show(tmp_path):
	for value in (True, False):
		c = session.Config(str(write_config(tmp_path / "c.yaml", {"numCams": 1}, view=value)))
		assert c.view["show"] is value


def test_a_typo_in_campy_acquires_keys_is_caught_before_anything_starts(tmp_path):
	with pytest.raises(session.SessionError, match="frameRate"):
		session.Config(str(write_config(tmp_path / "c.yaml", {"numCams": 1, "framerate": 60})))
	with pytest.raises(session.SessionError, match="campy-session sets it itself"):
		session.Config(str(write_config(tmp_path / "c.yaml", {"numCams": 1, "stopFile": "x"})))


def test_campy_live_stops_waiting_when_campy_session_ended_first(tmp_path):
	# campy-session killed while campy-live warms up: campy-live does not wait live.wait_s for a feed that never comes
	stand_in = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2)"])
	threading.Thread(target=stand_in.wait, daemon=True).start() # reaped as it ends, as a shell reaps campy-session
	env = dict(os.environ, PYTHONPATH=REPO, PYTHONUNBUFFERED="1")
	t0 = time.monotonic()
	proc = subprocess.run([sys.executable, "-m", "campy.live", "--model", "none", "--cameras", "1", "--name",
		"campy-test-orphan-{}".format(os.getpid()), "--wait-sec", "600", "--launcher-pid", str(stand_in.pid)],
		cwd=str(tmp_path), env=env, capture_output=True, text=True, timeout=60)
	stand_in.wait()
	assert proc.returncode == 1 and time.monotonic() - t0 < 30, proc.stdout + proc.stderr
	assert "the program that started campy-live (pid {}) has ended: stopped".format(stand_in.pid) in proc.stdout


def test_alive():
	from campy import children
	assert children.Alive(os.getpid())
	p = subprocess.Popen([sys.executable, "-c", "pass"])
	p.wait()
	assert not children.Alive(p.pid) and not children.Alive(0)


def test_after_a_clean_stop_the_post_steps_run(tmp_path, home):
	from campy import post
	dest = tmp_path / "nas"
	marker = tmp_path / "ran.txt"
	command = "{} -c \"import sys; open(sys.argv[1], 'w').write(sys.argv[2])\" {} {{folder}}".format(
		'"{}"'.format(sys.executable) if sys.platform == "win32" else sys.executable, marker)
	config, clips = emu_session(tmp_path, home, 2, live={"model": "none"},
		post={"remux": "keep", "export": False, "copy": str(dest), "run": [command]})
	proc, lines = start(tmp_path, home, config)
	proc.wait(timeout=180)
	out = "".join(lines)
	assert proc.returncode == 0, out
	folder = the_folder(clips)
	for name in NAMES:
		assert not post.Fragmented(str(folder / name / "emuclip.mp4"))
		assert post.Fragmented(str(folder / name / "emuclip.fragmented.mp4"))
		assert frames(folder, name) == 40
	assert "[post] remux: done, 2 videos remuxed to plain MP4, each checked packet by packet." in out
	assert (dest / folder.name / "Camera0" / "emuclip.mp4").is_file()
	assert marker.read_text() == str(folder)
	status = json.loads((folder / "launcher.json").read_text())
	assert status["state"] == "done"
	assert {k: v["state"] for k, v in status["post"].items()} == {"remux": "done", "join": "done", "align": "skipped",
		"calibrate": "skipped", "moved": "skipped", "cage": "skipped", "audio": "skipped", "export": "skipped", "match": "skipped",
		"copy": "done", "run": "done"}


def test_a_calibration_recordings_folder_says_so_and_keeps_it_in_its_copy(tmp_path, home):
	# videoFilename with "calibration" in it: campy-session names the folder <date_time>_calibration (campy-acquire
	# records into it), and its status (launcher.json, which the panel shows) and session.json say it is one. calibrat3
	# finds its videos as campy-acquire wrote them, and the copy step's copy has the same name
	from campy import calibrate
	dest = tmp_path / "nas"
	config, clips = emu_session(tmp_path, home, 2, post={"remux": False, "export": False, "copy": str(dest)})
	# An emulated camera plays <videoFolder>/<camera>/<videoFilename without its first 3 characters> (campy/cameras/emu.py):
	# emucalibration.mp4 plays calibration.mp4
	for name in NAMES:
		shutil.copy(str(clips / name / "clip.mp4"), str(clips / name / "calibration.mp4"))
	config.write_text(config.read_text().replace("videoFilename: emuclip.mp4", "videoFilename: emucalibration.mp4"))
	# An older calibration beside it, from before the folders were marked
	old = clips / "2026-11-09_09-00-00"
	for name in NAMES:
		(old / name / "calibration_images").mkdir(parents=True)
		(old / name / "calibration_images" / "calibration.mp4").write_bytes(b"")
	proc, lines = start(tmp_path, home, config)
	proc.wait(timeout=180)
	out = "".join(lines)
	assert proc.returncode == 0, out
	folder, = [d for d in clips.iterdir() if re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d_calibration", d.name)]
	assert sorted(calibrate.CalibrationVideos(str(folder))) == sorted(NAMES)
	assert all((folder / name / "calibration_images" / "emucalibration.mp4").stat().st_size > 0 for name in NAMES)
	assert json.loads((folder / "session.json").read_text())["calibrationRecording"] is True
	status = json.loads((folder / "launcher.json").read_text())
	assert status["calibrationRecording"] is True and status["post"]["copy"]["state"] == "done"
	assert status["post"]["calibrate"]["state"] == "skipped" # post: calibrate: off here
	assert (dest / folder.name / NAMES[0] / "calibration_images" / "emucalibration.mp4").is_file()
	# Once calibrat3 has made its calibration there, a live: calibration: folder finds it as the newest
	(folder / calibrate.CALIBRATION).write_text('[cam_0]\nname = "Camera0"\n')
	(folder / calibrate.SUMMARY).write_text(json.dumps({"made": "2026-12-18T14:31:00-05:00", "ok": True}))
	(old / calibrate.CALIBRATION).write_text('[cam_0]\nname = "Camera0"\n')
	(old / calibrate.SUMMARY).write_text(json.dumps({"made": "2026-11-09T09:01:00-05:00", "ok": True}))
	assert session.LiveCalibration(str(clips)) == str(folder / calibrate.CALIBRATION)
	# A recording's folder is named as before, and says it is not one
	config.write_text(config.read_text().replace("videoFilename: emucalibration.mp4", "videoFilename: emuclip.mp4"))
	proc, lines = start(tmp_path, home, config)
	proc.wait(timeout=180)
	assert proc.returncode == 0, "".join(lines)
	plain = [d for d in clips.iterdir() if d not in (folder, old) and
		re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(_\d+)?", d.name)]
	assert len(plain) == 1 and json.loads((plain[0] / "launcher.json").read_text())["calibrationRecording"] is False
	assert json.loads((plain[0] / "session.json").read_text())["calibrationRecording"] is False


def test_the_post_section_is_checked(tmp_path):
	config = write_config(tmp_path / "c.yaml", {"numCams": 1}, post={"remux": "yes please"})
	with pytest.raises(session.SessionError, match="post.remux: 'yes please' is not true, false or keep"):
		session.Config(str(config))
	config = write_config(tmp_path / "c.yaml", {"numCams": 1}, post={"copy": {"to": "x", "delete": True}})
	with pytest.raises(session.SessionError, match="post.copy: it takes to: .* and delete_after_verify: .* only"):
		session.Config(str(config))
	config = write_config(tmp_path / "c.yaml", {"numCams": 1}, post={"cage": {"size": [18, 10], "hight": 300}})
	with pytest.raises(session.SessionError, match="post.cage: it takes size: .*, height: .* and percentile: only, "
			"not hight"):
		session.Config(str(config))
	config = write_config(tmp_path / "c.yaml", {"numCams": 1}, post={"cage": {"size": 18}})
	with pytest.raises(session.SessionError, match="post.cage: size: 18 is not the floor's width and depth"):
		session.Config(str(config))
	assert session.Config(str(write_config(tmp_path / "c.yaml", {"numCams": 1}, post={"cage": {"size": [18, 10]}}))
		).post["cage"] == {"size": [18, 10]}
	c = session.Config(str(write_config(tmp_path / "c.yaml", {"numCams": 1})))
	assert c.post == {"remux": True, "join": True, "align": True, "moved": True, "calibrate": {}, "cage": {}, "audio": True, "export": True,
		"store_calibrations": "", "match": False, "copy": {}, "run": [], "ffmpeg": ""}


def test_a_campy_live_that_hangs_is_stopped_to_be_started_again(tmp_path, monkeypatch):
	# campy-watch's alert (alerts-live.log, key live/campy-live, open) about the campy-live running now: its stop file
	# is written, and once it has stopped it is started again as one that died; an alert from before it started is not
	config = write_config(tmp_path / "c.yaml", {"numCams": 1}, live={"model": "none"})
	s = session.Session(session.Config(str(config)))
	s.folder, s.logs, s.liveStop = str(tmp_path), str(tmp_path), str(tmp_path / "campy-live.stop")
	t0 = time.time() - 3600 # times of today: Windows' astimezone refuses those just after 1970
	live = types.SimpleNamespace(started=t0 + 1000.0, Running=lambda: True, End=lambda: ended.append(1))
	ended = []
	s.parts["live"] = live
	def alert(when, state="open"):
		with open(str(tmp_path / "alerts-live.log"), "a") as f:
			f.write(json.dumps({"time": datetime.fromtimestamp(when).astimezone().isoformat(), "key": "live/campy-live",
				"severity": "critical", "event": "problem", "state": state, "text": "no result for 30 s"}) + "\n")
	alert(t0 + 990.0) # about an earlier campy-live
	s.CheckHung(now=t0 + 1040.0)
	assert s.hung is None and not (tmp_path / "campy-live.stop").exists()
	alert(t0 + 1035.0)
	s.CheckHung(now=t0 + 1050.0)
	assert s.hung is live and (tmp_path / "campy-live.stop").read_text().strip() == "stop"
	monkeypatch.setattr(session, "Say", lambda text: None)
	live.code = -9
	s.CheckHung(now=t0 + 1050.0 + session.LIVE_STOP_S + 1) # it did not stop: ended, and started again
	assert ended == [1] and s.restart_due is not None and s.hung is None
	s.restart_due, s.hung, s.hung_at = None, live, t0 + 1050.0
	live.code = 0 # one that stopped at its stop file: started again too
	s.LiveDied(live)
	assert s.restart_due is not None and s.hung is None


# A campy-live stand-in: ready at once, with the feed found when {feed}; ends with the exit code that the file {go} holds
# once it is there, or with 0 at its stop file, or with at_stop when it is given ("never": it doesn't stop at it). Each at
# most 60 s: then 9, a failure
LIVE_STANDIN = """
import os, sys, time
ready, stop, go = sys.argv[1:4]
at_stop = sys.argv[4] if len(sys.argv) > 4 else '0'
print('[12:00:00] Live feed: stand-in.' if {feed!r} else '[12:00:00] Waiting.', flush=True)
open(ready, 'w').close()
t0 = time.monotonic()
while time.monotonic() - t0 < 60:
	if os.path.exists(go):
		with open(go) as f:
			text = f.read()
		if text.endswith('.'): # whole
			os._exit(int(text[:-1]))
	if at_stop != 'never' and os.path.exists(stop):
		os._exit(int(at_stop))
	time.sleep(0.01)
os._exit(9)
"""


# A campy-acquire stand-in that records until a file is there (at most 60 s), then ends as a whole recording does
ACQUIRE_UNTIL = """
import os, time
t0 = time.monotonic()
while not os.path.exists({!r}) and time.monotonic() - t0 < 60:
	time.sleep(0.01)
os._exit(0)
"""


@pytest.mark.parametrize("ends, code, says", [
	("while the cameras record", 0, "campy-live finished: the feed ended."),
	("after campy-acquire", 0, "campy-live finished: the feed ended."),
	("between the two looks", 0, "campy-live finished: the feed ended."),
	("between the two looks", 3, "campy-live ended with exit code 3: see "),
	("after campy-acquire", 3, "campy-live ended with exit code 3: see "),
	("at its stop file", 0, "campy-live finished: its stop file asked it to."),
	("at its stop file, hung", 0, "campy-live finished: its stop file asked it to."),
])
def test_how_campy_live_ended_is_said_once_whenever_it_ends(tmp_path, home, monkeypatch, ends, code, says):
	# campy-live ends as the feed does, and so does campy-acquire: either can be first. Watch, which looks only while
	# campy-acquire runs, said how campy-live ended; one that ended after it was waited for and never said to have
	# finished, and one that failed as the devices stopped wasn't said to have failed. On a slow computer campy-live is
	# the later one: test_a_tracked_recording_in_one_command failed three times on CI's Windows runner, 30 November and
	# 28 December 2026. Here each order is made to happen: the stand-ins wait for each other, not for a time
	go, acquired = tmp_path / "go", tmp_path / "acquired"
	hung = ends == "at its stop file, hung"
	s = stand_in_session(tmp_path, monkeypatch, ACQUIRE_UNTIL.format(str(acquired)), live={"model": "none", "restart": False, "python": sys.executable})
	said = []

	def Say(text):
		said.append(text)
		if text.startswith("campy-live finished") or text.startswith("campy-live stopped"):
			acquired.write_text("") # Watch saw its end: the cameras may end
		if ends == "after campy-acquire" and text.startswith("Waiting for campy-live to finish"):
			go.write_text("{}.".format(code)) # it still ran when campy-acquire had ended

	def LiveCommand(part):
		s.liveReady, s.liveStop = os.path.join(s.logs, "campy-live.ready"), os.path.join(s.logs, "campy-live.stop")
		return [sys.executable, "-c", LIVE_STANDIN.format(feed="stop file" not in ends or hung), s.liveReady, s.liveStop,
			str(go)]

	def After(s, code_acquire): # the devices stop: after Watch's last look, before EndLive's
		live = s.parts["live"]
		assert live.ended is None or ends == "while the cameras record"
		if ends == "between the two looks":
			go.write_text("{}.".format(code))
			live.process.wait(60)
		if hung: # as CheckHung leaves it
			s.hung = live
			open(s.liveStop, "w").close()
	monkeypatch.setattr(session, "Say", Say)
	monkeypatch.setattr(session, "AnyFrames", lambda folder: False) # whether to wait for it: its log says so
	monkeypatch.setattr(s, "LiveCommand", LiveCommand)
	monkeypatch.setattr(s, "StartWatch", lambda: None)
	s.devices = types.SimpleNamespace(Before=lambda s: None, After=After, Status=lambda: None, Watch=lambda s: None,
		WatchStarting=lambda s: None, pico=None, sglx=None, plan=None)
	if ends == "while the cameras record":
		go.write_text("{}.".format(code))
	else:
		acquired.write_text("")
	assert s.Run() == 0, said
	about_its_end = [text for text in said if re.match("campy-live (finished|ended|stopped)", text)]
	assert len(about_its_end) == 1 and about_its_end[0].startswith(says), said
	assert [text for _, text in s.problems] == (about_its_end if code else []) # a failure is one of the page's problems


BOX_FAILED = "campy-box stopped as the recording ended ("
WATCH_FAILED = "campy-watch stopped as the recording ended (exit code 3): see "
AFTER_LAST_LOOK, WHILE_RECORDING, AT_STOP = "after Watch's last look", "while the cameras record", "at its stop file"


@pytest.mark.parametrize("name, ends, code, summary, says", [
	("box", AFTER_LAST_LOOK, 1, None, BOX_FAILED + "exit code 1): see "),
	("box", AFTER_LAST_LOOK, 0, {"ended": "board lost"}, BOX_FAILED + "exit code 0, board lost): see "),
	("box", AT_STOP, 3, {"ended": "stop file"}, BOX_FAILED + "exit code 3, stop file): see "),
	("box", WHILE_RECORDING, 1, None, "campy-box stopped during the recording (exit code 1): see "),
	("box", AT_STOP, "never", None, "campy-box did not end within 0 s of its stop file: ended."),
	("box", AFTER_LAST_LOOK, 0, {"ended": "the recording ended"}, None),
	("box", AFTER_LAST_LOOK, 0, {"ended": "5 trials", "task_ended": True}, None),
	("box", AT_STOP, 0, {"ended": "stop file"}, None),
	("watch", AFTER_LAST_LOOK, 3, None, WATCH_FAILED),
	("watch", AT_STOP, 3, None, WATCH_FAILED),
	("watch", WHILE_RECORDING, 3, None, "campy-watch stopped (exit code 3): see "),
	("watch", AT_STOP, "never", None, "campy-watch did not stop within 0 s of its stop file: ended."),
	("watch", AFTER_LAST_LOOK, 0, None, None),
	("watch", AT_STOP, 0, None, None),
])
def test_a_campy_box_or_campy_watch_that_fails_is_said_once_whenever_it_fails(tmp_path, home, monkeypatch, name, ends,
		code, summary, says):
	# Watch, which looks only while campy-acquire runs, said when campy-box or campy-watch failed. One that failed after
	# its last look, or as it ended, was never said to have: no problem on the page and no alert. As for campy-live
	# above, each order is made to happen, and one that ends as it should is no problem
	go, acquired = tmp_path / "go", tmp_path / "acquired"
	s = stand_in_session(tmp_path, monkeypatch, ACQUIRE_UNTIL.format(str(acquired)))
	said, sent = [], []

	def Say(text):
		said.append(text)
		if text.startswith("campy-acquire ended") and ends == AFTER_LAST_LOOK: # said before EndBox and EndWatch look
			go.write_text("{}.".format(code))
			s.parts[name].process.wait(60)
		if "stopped" in text and ends == WHILE_RECORDING:
			acquired.write_text("") # Watch said it: the cameras may end

	def Before(s): # the stand-in, started before the cameras
		s.watchStop = os.path.join(s.logs, "campy-watch.stop")
		stop = s.watchStop if name == "watch" else s.BoxPaths()["stop"]
		s.parts[name] = session.Part(name, [sys.executable, "-c", LIVE_STANDIN.format(feed=False), str(tmp_path / "ready"),
			stop, str(go), str(code if ends == AT_STOP else 0)], os.path.join(s.logs, "campy-{}.log".format(name))).Start()
		if summary is not None:
			out = s.BoxPaths()["out"] + ".json"
			os.makedirs(os.path.dirname(out), exist_ok=True)
			with open(out, "w") as f:
				json.dump(dict({"trials": 5, "task_ended": False}, **summary), f)
	monkeypatch.setattr(session, "Say", Say)
	monkeypatch.setattr(session, "Alert", lambda key, text, severity="critical": sent.append((key, severity, text)))
	monkeypatch.setattr(session, "AnyFrames", lambda folder: False) # campy-watch's stop file at once
	if code == "never":
		monkeypatch.setattr(session, "BOX_END_S", 0)
		monkeypatch.setattr(session, "LIVE_STOP_S", 0)
	s.devices = types.SimpleNamespace(Before=Before, After=lambda s, code: None, Status=lambda: None,
		Watch=lambda s: None, WatchStarting=lambda s: None, pico=None, sglx=None, plan=None)
	if ends == WHILE_RECORDING:
		go.write_text("{}.".format(code))
	else:
		acquired.write_text("")
	assert s.Run() == 0, said
	assert not s.parts[name].Running()
	problems = [text for _, text in s.problems]
	if says is None:
		assert problems == [] and sent == [], said
		return
	assert len(problems) == 1 and problems[0].startswith(says) and said.count(problems[0]) == 1, said
	# A failure is an alert too; one that had to be ended is only said, as campy-live is
	assert sent == ([] if code == "never" else [("session/campy-" + name, "critical" if name == "box" else "warning",
		problems[0])])


def test_a_campy_box_that_ends_right_at_its_time_limit_is_said_with_its_exit_code(tmp_path, monkeypatch):
	# Between EndBox's last look for its end and the question whether it still runs: its exit code is read then too, not
	# said as "no exit code"
	class EndsJustThen:
		log, code, over, asked = "campy-box.log", None, False, 0
		tail = types.SimpleNamespace(Read=lambda: None)

		def Running(self):
			self.asked += 1
			self.over = self.asked > 1 # running as EndBox starts, ended by the time it asks again
			return not self.over

		def Check(self):
			if not self.over or self.code is not None:
				return False
			self.code = 3
			return True
	s = stand_in_session(tmp_path, monkeypatch, "")
	s.folder, s.logs = str(tmp_path), str(tmp_path)
	monkeypatch.setattr(session, "BOX_END_S", 0)
	s.parts.update(acquire=object(), box=EndsJustThen())
	s.EndBox()
	((_, problem),) = s.problems
	assert problem.startswith(BOX_FAILED + "exit code 3): see "), problem


@POSIX
def test_a_real_campy_box_ended_from_outside_as_the_recording_ends_is_said(tmp_path, home, outputs_sim, monkeypatch):
	# campy-box itself, on a simulated board, ended by a signal after Watch's last look: what it wrote is read here
	acquired = tmp_path / "acquired"
	monkeypatch.setenv("PYTHONPATH", REPO)
	said, sent = [], []
	with box_board(tmp_path, outputs_sim) as board:
		task = tmp_path / "task.yaml"
		task.write_text(BOX_TASK.replace("TRIALS", "1000"))
		s = stand_in_session(tmp_path, monkeypatch, ACQUIRE_UNTIL.format(str(acquired)),
			box={"task": str(task), "port": board.port})

		def Say(text):
			said.append(text)
			if text.startswith("campy-acquire ended"):
				s.parts["box"].process.terminate()
				s.parts["box"].process.wait(60)
		monkeypatch.setattr(session, "Say", Say)
		monkeypatch.setattr(session, "Alert", lambda key, text, severity="critical": sent.append((key, severity)))
		acquired.write_text("")
		assert s.Run() == 0, said
	assert "campy-box is ready." in said
	((_, problem),) = s.problems
	assert problem.startswith(BOX_FAILED + "exit code 0, stopped): see "), problem
	assert sent == [("session/campy-box", "critical")]


def test_giving_up_on_campy_live_sends_an_alert(tmp_path, monkeypatch):
	config = write_config(tmp_path / "c.yaml", {"numCams": 1}, live={"model": "none"})
	s = session.Session(session.Config(str(config)))
	s.restarts.extend([time.monotonic()] * session.RESTARTS_PER_HOUR)
	sent = []
	monkeypatch.setattr(session, "Alert", lambda key, text, severity="critical": sent.append((key, severity)))
	s.LiveDied(types.SimpleNamespace(code=1, log="x.log"))
	assert sent == [("live/campy-live/restarts", "critical")] and s.restart_due is None


# A campy-acquire stand-in: writes recording.json as its watch would (state, for its folder; none if state is None),
# then ends with exit code code, at once: as killed, crashed, or as one whose watch said how it ended
STANDIN = """
import json, os, sys
folder = sys.argv[sys.argv.index('--sessionPath') + 1]
state, code = {state!r}, {code!r}
if state is not None:
	d = os.environ.get('CAMPY_STATUS_DIR') or os.path.join(os.path.expanduser('~'), '.campy', 'status')
	os.makedirs(d, exist_ok=True)
	with open(os.path.join(d, 'recording.json'), 'w') as f:
		json.dump({{'schema': 1, 'state': state, 'session': {{'folder': folder}}}}, f)
os._exit(code)
"""


# A campy-acquire stand-in that records until its stop file is there (at most 20 s): exit code 0 if it saw it, 7 if not
STOP_STANDIN = """
import os, sys, time
stop = sys.argv[sys.argv.index('--stopFile') + 1]
t0 = time.monotonic()
while not os.path.exists(stop) and time.monotonic() - t0 < 20:
	time.sleep(0.05)
os._exit(0 if os.path.exists(stop) else 7)
"""


def stand_in_session(tmp_path, monkeypatch, standin, view=False, **sections):
	config = write_config(tmp_path / "c.yaml", {"numCams": 2, "cameraMake": "emu", "videoFolder": str(tmp_path /
		"rec"), "frameRate": 20, "recTimeInSec": 60, "preflight": "off", "liveFeedName": "x"}, view=view,
		post={"remux": False, "export": False}, **sections)
	monkeypatch.setattr(session, "Alert", lambda *a, **k: None)
	monkeypatch.setattr(session, "ACQUIRE", standin)
	return session.Session(session.Config(str(config)))


def test_any_frames_reads_the_cameras_hosttimes_without_numpy(tmp_path):
	from campy.frametimes import GrowingNpy
	assert not session.AnyFrames(str(tmp_path)) # campy-acquire made no camera folder
	(tmp_path / "Camera0").mkdir()
	(tmp_path / "Camera1").mkdir()
	empty = GrowingNpy(str(tmp_path / "Camera0" / "hosttimes.npy"), np.int64)
	empty.Close()
	assert not session.AnyFrames(str(tmp_path)) # its header alone
	one = GrowingNpy(str(tmp_path / "Camera1" / "hosttimes.npy"), np.int64)
	one.Append(np.array([123], np.int64))
	one.Close()
	assert session.AnyFrames(str(tmp_path))
	(tmp_path / "Camera1" / "hosttimes.npy").write_bytes(b"not npy")
	assert session.AnyFrames(str(tmp_path)) # can't tell: as if it had


@pytest.mark.parametrize("how", ["ends", "video off", "fails", "off"])
def test_the_session_keeps_the_computer_awake_from_before_the_recording_to_the_end_of_its_steps(tmp_path, home,
		monkeypatch, how):
	# campy-acquire's request ends with its cameras, and post's starts with its steps: in between, campy-session waits
	# for the Pico's last gate, SpikeGLX's last file and campy-live's end (up to 90 s), with nothing held. With video off
	# there is no campy-acquire at all. Before, nothing held the computer awake there
	made = []
	monkeypatch.setattr(keepawake, "KeepAwake", lambda *a, **k: FakeAwake(made, *a, **k))
	s = stand_in_session(tmp_path, monkeypatch, STANDIN.format(state="ended", code=0))
	if how == "off":
		s.config.acquire["keepAwake"] = False
	seen = {}

	def at(name, result=None):
		def Look(*args, **kwargs):
			seen[name] = held_in(made)
			if how == "fails" and name == "live":
				raise RuntimeError("campy-live would not end")
			return result
		return Look
	monkeypatch.setattr(s, "EndBox", at("box"))
	monkeypatch.setattr(s, "EndLive", at("live"))
	monkeypatch.setattr(s, "Post", at("post"))
	s.devices = types.SimpleNamespace(Before=at("before"), After=at("after"), Status=lambda: None, Watch=lambda s: None,
		pico=None, sglx=None, plan=None)
	if how == "video off": # the Pico and SpikeGLX record, with no campy-acquire: one look while they do
		s.config.video = False
		monkeypatch.setattr(s, "NoVideo", at("recording", 0))
	if how == "fails":
		with pytest.raises(RuntimeError, match="would not end"):
			s.Run()
	else:
		assert s.Run() == 0
	(awake,) = made # the session's own (campy-acquire's is in its process, post's in post.Run: both stood in for here)
	assert awake.reason == session.AWAKE_REASON and awake.whole and awake.enabled == (how != "off")
	expected = {"ends": ["before", "box", "after", "live", "post"], "video off": ["recording"],
		"fails": ["before", "box", "after", "live"], "off": ["before", "box", "after", "live", "post"]}[how]
	assert sorted(seen) == sorted(expected)
	assert all(held == [how != "off"] for held in seen.values()), seen # held at each step after the cameras end
	assert not awake.held and awake.stops == 1 # let go once the steps after the recording have ended, however


def test_ctrl_c_while_the_view_starts_records_nothing(tmp_path, home, monkeypatch):
	# Ctrl-C after the last look before the view, as it starts: campy-acquire isn't started, and the view is ended.
	# Before, the press was only said ("stopping before the recording starts"), and the recording ran its full length
	s = stand_in_session(tmp_path, monkeypatch, STOP_STANDIN, view=True)
	ended = []
	monkeypatch.setattr(s, "StartView", lambda: s.Press(signal.SIGINT, None))
	monkeypatch.setattr(s, "EndLive", lambda: ended.append("live"))
	# The devices (SpikeGLX's run, started before campy-live): stopped too. Before, only a Ctrl-C before campy-live
	# started stopped them
	s.devices = types.SimpleNamespace(Before=lambda s: None, After=lambda s, code: ended.append(("devices", code)),
		Status=lambda: None)
	assert s.Run() == 1
	assert "acquire" not in s.parts and s.state == "stopped" and ended == ["live", ("devices", 1)]
	assert s.problems[-1][1] == "Stopped (Ctrl-C) before the recording started: nothing was recorded."


def test_ctrl_c_as_campy_acquire_starts_reaches_it_through_its_stop_file(tmp_path, home, monkeypatch):
	# Ctrl-C while campy-acquire starts, before campy-session has it in its parts: Press finds none to stop, and the
	# press may have come before campy-acquire was there to get it. Its stop file says it. Before, nothing did, and
	# the recording ran its full length
	s = stand_in_session(tmp_path, monkeypatch, STOP_STANDIN)
	real = session.Part.Start

	def Start(part):
		started = real(part)
		if part.name == "acquire":
			s.Press(signal.SIGINT, None) # the handler, run before Start's caller has the part
		return started
	monkeypatch.setattr(session.Part, "Start", Start)
	t0 = time.monotonic()
	assert s.Run() == 0 # the stand-in saw its stop file
	assert time.monotonic() - t0 < 15 and s.stop_written == 1


@pytest.mark.parametrize("state, code, alert", [
	("recording", 9, "while it recorded"), # killed mid-recording: no finally ran, its watch said nothing
	(None, 3, "before its recording watch started"), # an error before the watch started
	("failed", 1, None), # its watch said how it ended (the summary went): nothing more
	("ended", 0, None)])
def test_campy_acquire_that_ends_without_its_watchs_summary_is_an_alert(tmp_path, home, monkeypatch, state, code,
		alert):
	# A campy-acquire killed (SIGKILL, out of memory, Task Manager) or crashed sent nothing: campy-session only said
	# the exit code on its console. The panel's recordings run the same Steps
	config = write_config(tmp_path / "c.yaml", {"numCams": 2, "cameraMake": "emu", "videoFolder": str(tmp_path /
		"rec"), "frameRate": 20, "recTimeInSec": 60, "preflight": "off", "liveFeedName": "x"}, view=False,
		post={"remux": False, "export": False})
	sent = []
	monkeypatch.setattr(session, "Alert", lambda key, text, severity="critical": sent.append((key, severity, text)))
	monkeypatch.setattr(session, "ACQUIRE", STANDIN.format(state=state, code=code))
	s = session.Session(session.Config(str(config)))
	assert s.Run() == code
	if alert is None:
		assert sent == []
		return
	((key, severity, text),) = sent
	assert key == "session/campy-acquire" and severity == "critical"
	assert text.startswith("campy-acquire ended with exit code {} ".format(code)) and alert in text
	assert s.folder in text and os.path.join(s.logs, "campy-acquire.log") in text


def test_a_summary_from_an_earlier_recording_is_not_this_ones(tmp_path, monkeypatch):
	status = tmp_path / "status"
	status.mkdir()
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(status))
	(status / "recording.json").write_text(json.dumps({"state": "ended", "session": {"folder": str(tmp_path / "a")}}))
	assert session.WatchState(str(tmp_path / "a")) == "ended"
	assert session.WatchState(str(tmp_path / "b")) is None # another folder's
	assert session.WatchState(str(tmp_path / "a"), since=time.time() + 60) is None # written before this one began
	(status / "recording.json").write_text("{not json")
	assert session.WatchState(str(tmp_path / "a")) is None


def test_campy_watch_that_stops_is_an_alert(tmp_path, monkeypatch):
	config = write_config(tmp_path / "c.yaml", {"numCams": 1}, live={"model": "none"})
	s = session.Session(session.Config(str(config)))
	sent = []
	monkeypatch.setattr(session, "Alert", lambda key, text, severity="critical": sent.append((key, severity, text)))
	monkeypatch.setattr(session, "Say", lambda text: None)
	s.parts["watch"] = types.SimpleNamespace(Check=lambda: True, code=1, log="campy-watch.log")
	s.Watch()
	assert sent == [("session/campy-watch", "warning", "campy-watch stopped (exit code 1): see campy-watch.log. The "
		"recording goes on, without its alerts about the live tracking, and without telling when campy-live hangs.")]
	assert s.problems[-1][1] == sent[0][2]


def test_without_watch_no_campy_watch(tmp_path, home):
	config, clips = emu_session(tmp_path, home, 2, live={"model": "none", "watch": False})
	proc, lines = start(tmp_path, home, config)
	proc.wait(timeout=120)
	assert proc.returncode == 0, "".join(lines)
	assert not (the_folder(clips) / "logs" / "campy-watch.log").exists()


@POSIX
def test_a_frozen_campy_live_is_found_by_campy_watch_and_replaced(tmp_path, home):
	# campy-live frozen (SIGSTOP) mid-recording: campy-watch says "no result for 30 s", campy-session stops it (its
	# stop file, then ended), and starts it again; the recording keeps every frame. With the waits shortened (30 s
	# with no result, 30 s for the stop file, 10 s before starting again: 5, 3 and 1 here), so that it records
	# 30 s, not 110
	config, clips = emu_session(tmp_path, home, 30, live={"model": "none"}, feed="campy-test-hang")
	proc, lines = start(tmp_path, home, config, env={"CAMPY_TEST_LIVE_STALL_S": "5", "CAMPY_TEST_LIVE_STOP_S": "3",
		"CAMPY_TEST_LIVE_RESTART_S": "1,60,300"})
	try:
		assert wait_for(lines, r"\[live\] .*Logging to"), "".join(lines)
		folder = the_folder(clips)
		pid = json.loads((folder / "launcher.json").read_text())["live"][0]["pid"]
		time.sleep(3)
		os.kill(pid, signal.SIGSTOP)
		proc.wait(timeout=200)
	finally:
		if proc.poll() is None:
			proc.kill()
	out = "".join(lines)
	assert proc.returncode == 0, out
	assert recorded(folder) == [600, 600]
	assert "campy-watch: campy-live made no result for 5 s while the cameras record" in out
	assert "campy-live did not stop within 3 s of its stop file: ended." in out
	assert "Starting it again in 1 s." in out
	assert "Starting campy-live again (campy-live.part2)" in out
	status = json.loads((folder / "launcher.json").read_text())
	assert status["live_restarts"] == 1 and status["live"][1]["exit_code"] == 0


# ------------------------------------------------------------------ an operant box (box:, campy-box)

BOX_TASK = """
board: {trigger_pin: 10, watchdog_ms: 250}
inputs:
  poke: {input: 0, pin: A0, pull: up}
outputs:
  valve: {channel: 0, pin: D2, pulse_ms: 20}
links:
  reward: {when: poke, do: {output: valve}}
task:
  end: {trials: TRIALS}
  states:
    ready:
      trial: true
      arm: {reward: 1}
      on: {poke: done}
    done:
      after_s: 0.05
      next: ready
"""


def test_the_box_section_is_checked(tmp_path):
	(tmp_path / "tasks").mkdir()
	(tmp_path / "tasks" / "t.yaml").write_text(BOX_TASK)
	config = write_config(tmp_path / "c.yaml", {"numCams": 1}, box={"task": "tasks/t.yaml"})
	c = session.Config(str(config))
	assert c.box["task"] == str(tmp_path / "tasks" / "t.yaml") # from the config's folder
	# A profile's box: from the profile's folder
	(tmp_path / "rig").mkdir()
	(tmp_path / "rig" / "t.yaml").write_text(BOX_TASK)
	write_config(tmp_path / "rig" / "profile.yaml", {"numCams": 1}, box={"task": "t.yaml"})
	(tmp_path / "exp.yaml").write_text("extends: rig/profile.yaml\n")
	assert session.Config(str(tmp_path / "exp.yaml")).box["task"] == str(tmp_path / "rig" / "t.yaml")
	assert c.box["required"] is True and c.box["end_recording"] is False and c.box["ready_timeout_s"] == 30
	assert c.box["all_cameras"] is False
	for box, message in [({"required": False}, r"box: needs task:"), ({"task": "nope.yaml"}, r"box\.task: .*nope\.yaml is not a file"),
			({"task": "tasks/t.yaml", "reqired": True}, r'Did you mean "required"')]:
		config = write_config(tmp_path / "c.yaml", {"numCams": 1}, box=box)
		with pytest.raises(session.SessionError, match=message):
			session.Config(str(config))


def box_board(tmp_path, outputs_sim):
	# The board's sketch in real time on a pseudo-terminal: a 60 Hz camera trigger, a poke on A0 every 0.3 s
	return SimBoard(outputs_sim, tmp_path / "sim.log", "ready campy_outputs",
		env=dict(os.environ, SIM_INPUT="10:300000:16667:3000:100000;30:400000:300000:30000:1000"))


@POSIX
def test_a_recording_with_an_operant_box(tmp_path, home, outputs_sim):
	# campy-box starts before the cameras, its task with the first frame; it ends with the recording, its logs in
	# the recording's folder, its state in launcher.json
	with box_board(tmp_path, outputs_sim) as board:
		task = tmp_path / "task.yaml"
		task.write_text(BOX_TASK.replace("TRIALS", "1000"))
		config, clips = emu_session(tmp_path, home, 3)
		with open(str(config), "a") as f:
			f.write(yaml.safe_dump({"box": {"task": str(task), "port": board.port}}))
		proc, lines = start(tmp_path, home, config)
		proc.wait(timeout=180)
	out = "".join(lines)
	assert proc.returncode == 0, out
	assert "campy-box is ready." in out and "[box]" in out
	folder = the_folder(clips)
	assert recorded(folder) == [60, 60]
	logs = folder / "logs"
	assert {"campy-box.log", "campy-box.ready", "campy-box.status.json"} <= {p.name for p in logs.iterdir()}
	boxdir = folder / "box"
	assert sorted(p.name for p in boxdir.iterdir()) == ["campy-box.board.txt", "campy-box.events.jsonl",
		"campy-box.json", "campy-box.task.yaml"]
	summary = json.loads((boxdir / "campy-box.json").read_text())
	assert summary["ended"] in ("stop file", "the recording ended"), summary
	assert summary["trials"] >= 3 and summary["counts"]["links"]["reward"] >= 2
	status = json.loads((folder / "launcher.json").read_text())
	assert status["parts"]["box"]["exit_code"] == 0 and status["problems"] == []
	assert status["box"]["task"] == "task.yaml" and status["box"]["ended"] == summary["ended"]
	assert status["box"]["inputs"]["poke"] >= 3
	assert "campy-box: {} trials; ended".format(summary["trials"]) in out


@POSIX
def test_a_task_that_ends_can_end_the_recording(tmp_path, home, outputs_sim):
	with box_board(tmp_path, outputs_sim) as board:
		task = tmp_path / "task.yaml"
		# 20 trials, a poke every 0.3 s: about 6 s, once the cameras record (the simulated board's trigger runs from
		# before they start, unlike a rig's, so the task starts as soon as the board is set up)
		task.write_text(BOX_TASK.replace("TRIALS", "20"))
		config, clips = emu_session(tmp_path, home, 60)
		with open(str(config), "a") as f:
			f.write(yaml.safe_dump({"box": {"task": str(task), "port": board.port, "end_recording": True}}))
		proc, lines = start(tmp_path, home, config)
		proc.wait(timeout=180)
	out = "".join(lines)
	assert proc.returncode == 0, out
	assert "campy-box: the task ended after its 20 trials. Stopping the recording (box.end_recording)." in out
	folder = the_folder(clips)
	assert 0 < max(recorded(folder)) < 20 * 30 # stopped long before its 60 s


def test_a_box_that_cannot_start_stops_the_recording_or_not(tmp_path, home):
	task = tmp_path / "task.yaml"
	task.write_text(BOX_TASK.replace("TRIALS", "2"))
	for required in (True, False):
		config, clips = emu_session(tmp_path, home, 2)
		with open(str(config), "a") as f:
			f.write(yaml.safe_dump({"box": {"task": str(task), "port": str(tmp_path / "no-such-port"),
				"required": required}}))
		proc, lines = start(tmp_path, home, config)
		proc.wait(timeout=120)
		out = "".join(lines)
		assert "campy-box ended before the board was set up" in out, out
		if required:
			assert proc.returncode == 1 and "No recording: campy-box did not set the board up" in out
		else:
			assert proc.returncode == 0, out
		shutil.rmtree(str(clips))


def test_a_rig_whose_box_board_makes_the_camera_pulses_needs_its_box(tmp_path):
	(tmp_path / "t.yaml").write_text(BOX_TASK)
	rig = {"numCams": 2, "triggerController": "box", "startArduino": False, "frameRate": 60, "recTimeInSec": 30,
		"digitalPins": [12, 13], "syncPin": 9, "syncGapMs": [200, 1000]}
	with pytest.raises(session.SessionError, match=r"triggerController: box: .* no box: section"):
		session.Config(str(write_config(tmp_path / "c.yaml", rig)))
	with pytest.raises(session.SessionError, match=r"box.required: false, but the box's board makes this rig's camera"):
		session.Config(str(write_config(tmp_path / "c.yaml", rig, box={"task": "t.yaml", "required": False})))
	c = session.Config(str(write_config(tmp_path / "c.yaml", rig, box={"task": "t.yaml"})))
	s = session.Session(c, lock=False)
	assert s.CameraArgs() == ["--camera-fps", "60.0", "--camera-frames", "1800", "--camera-pins", "12,13",
		"--cameras-when-ready", "--sync-pin", "9", "--sync-pulse-ms", "10", "--sync-gap-ms", "200,1000"]
	# box.all_cameras, requireAllCameras' older name: the pulses only with every camera ready
	every = session.Config(str(write_config(tmp_path / "c.yaml", rig, box={"task": "t.yaml", "all_cameras": True})))
	assert session.Session(every, lock=False).CameraArgs()[:8] == ["--camera-fps", "60.0", "--camera-frames", "1800",
		"--camera-pins", "12,13", "--cameras-when-ready", "--all-cameras"]
	# The two-board setup (the Arduino pulses the cameras, the box's board reads them on D10): no camera options
	two = session.Config(str(write_config(tmp_path / "c.yaml", dict(rig, triggerController="arduino",
		startArduino=True), box={"task": "t.yaml"})))
	assert session.Session(two, lock=False).CameraArgs() == []
	# ChronicRecord's two boards: the Pico pulses the cameras (its pico: section), the box's board reads them on D10;
	# campy-box gets no camera options, and its task starts with the Pico's first pulse (--start-with-frames)
	pico = session.Config(str(write_config(tmp_path / "c.yaml", dict(rig, triggerController="pico", syncPin="None"),
		pico={"set": {"CAMERA_ONLY": 60}}, box={"task": "t.yaml"})))
	assert pico.pico is not None and pico.box["task"] == str(tmp_path / "t.yaml")
	assert session.Session(pico, lock=False).CameraArgs() == []


@POSIX
def test_a_recording_whose_box_board_makes_the_camera_pulses(tmp_path, home, outputs_sim):
	# campy-session with triggerController: box: campy-acquire opens no trigger port, campy-box starts the board's
	# pulses once every camera is ready (as many as campy-acquire takes frames), and sync.json goes into the recording.
	# (The emulated cameras don't take the simulated board's pulses: their frames run on their own clock.)
	log = tmp_path / "sim.log"
	with SimBoard(outputs_sim, log, "ready campy_outputs",
			env=dict(os.environ, SIM_INPUT="30:400000:300000:30000:1000")) as board:
		task = tmp_path / "task.yaml"
		task.write_text(BOX_TASK.replace("TRIALS", "1000"))
		config, clips = emu_session(tmp_path, home, 3)
		with open(str(config), "a") as f:
			f.write(yaml.safe_dump({"triggerController": "box", "startArduino": False, "digitalPins": [12, 13],
				"syncPin": 9, "syncSeed": 77, "syncGapMs": [100, 300], "box": {"task": str(task),
				"port": board.port}}))
		proc, lines = start(tmp_path, home, config)
		proc.wait(timeout=180)
	out = "".join(lines)
	assert proc.returncode == 0, out
	folder = the_folder(clips)
	assert recorded(folder) == [60, 60]
	trigger = json.loads((folder / "trigger.json").read_text())
	assert trigger["startedBy"] == "external" and not trigger["triggerStarted"] # campy-acquire drove no trigger
	cams = json.loads((folder / "box" / "campy-box.cameras.json").read_text())
	assert (cams["frames"], cams["period_us"], cams["pins"]) == (60, 50000, [12, 13]) # 3 s at 20 fps
	# Every camera was waiting for the first pulse, and campy-align reads that where campy-box left it
	assert cams["ready_before_pulses"] == list(NAMES)
	from campy import align
	assert align.ReadStart(str(folder)) == (set(NAMES), "box/campy-box.cameras.json")
	sync = json.loads((folder / "sync.json").read_text())
	assert (sync["seed"], sync["pin"], sync["t0_board_us"], sync["hold_guard_us"]) == (77, 9, cams["t0_board_us"], 0)
	ev = [json.loads(l) for l in open(str(folder / "box" / "campy-box.events.jsonl"))]
	started = [e for e in ev if e["kind"] == "cameras_start"]
	assert len(started) == 1
	# The board's pulses on both camera pins, where trigger.ino puts them from that time 0
	rises = {}
	for line in log.read_text().splitlines():
		w = line.split()
		if len(w) == 3 and w[0].isdigit() and w[2] == "1":
			rises.setdefault(int(w[1]), []).append(int(w[0]))
	for pin in (12, 13):
		assert rises[pin] == [cams["t0_board_us"] + k * 50000 + 25000 for k in range(len(rises[pin]))]
		assert len(rises[pin]) <= 60
	status = json.loads((folder / "launcher.json").read_text())
	assert status["parts"]["box"]["exit_code"] == 0 and status["problems"] == []
