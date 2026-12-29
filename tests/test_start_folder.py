"""
campy started from the folder that holds its clone: the home folder, after docs/getting-started.md. Python's -c and -m
import from the folder they start in first, and there the clone's folder, campy, was taken for campy itself: campy-session's
recordings ended at once with "cannot import name 'Main' from 'campy.campy'" (29 December 2026). For real: a copy of this
campy in a folder named campy, installed from there with pip install -e into an environment made for the test, which has
no other campy.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

import pytest

from campy import session
from test_panel import call
from test_session import NAMES, recorded, the_folder, write_config
from test_emu import write_clip

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WINDOWS = sys.platform == "win32"


def run(*command, **kwargs):
	r = subprocess.run([str(c) for c in command], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
		text=True, encoding="utf-8", errors="replace", timeout=300, **kwargs)
	assert r.returncode == 0, "{}: {}".format(command, r.stdout[-3000:])
	return r.stdout


def PipWheel(folder):
	for attempt in range(4):
		try:
			with urllib.request.urlopen("https://pypi.org/pypi/pip/json", timeout=60) as r:
				found, = [u for u in json.load(r)["urls"] if u["packagetype"] == "bdist_wheel"]
			urllib.request.urlretrieve(found["url"], str(folder / found["filename"]))
			return str(folder / found["filename"])
		except OSError:
			if attempt == 3:
				raise
			time.sleep(5)


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
	"""(home, scripts): a home folder with campy's clone in it, and the programs of the environment it is installed in."""
	top = tmp_path_factory.mktemp("newcomer")
	home, clone, env = top / "home", top / "home" / "campy", top / "env"
	clone.mkdir(parents=True)
	shutil.copytree(os.path.join(REPO, "campy"), str(clone / "campy"), ignore=shutil.ignore_patterns("__pycache__"))
	shutil.copy(os.path.join(REPO, "setup.py"), str(clone))
	# Without pip, which an Ubuntu Python can't put there (no ensurepip): from PyPI, run from its own wheel
	run(sys.executable, "-m", "venv", "--without-pip", env)
	pip = PipWheel(top)
	scripts = env / ("Scripts" if WINDOWS else "bin")
	python = scripts / ("python.exe" if WINDOWS else "python")
	clean = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
	# pip downloads setuptools, to build with, as it does for a newcomer
	run(python, "-m", "pip", "install", "-q", "--retries", "10", "--no-deps", "-e", clone, env=dict(clean, PYTHONPATH=pip),
		cwd=str(clone))
	# What campy needs is this test's own: its folders alone, not the .pth files in them, which can name another campy
	site = run(python, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])", env=clean, cwd=str(top)).strip()
	with open(os.path.join(site, "the-tests-packages.pth"), "w") as f:
		f.writelines(p + "\n" for p in sys.path if p.endswith(("site-packages", "dist-packages")))
	return home, scripts


def newcomer(home):
	env = dict(os.environ, PYTHONUNBUFFERED="1", HOME=str(home), USERPROFILE=str(home), CAMPY_STATUS_DIR=str(home / "status"))
	for name in ("PYTHONPATH", "PYTHONSAFEPATH", "IMAGEIO_FFMPEG_EXE", "CAMPY_LIVE_PYTHON", "RIG_JOB"):
		env.pop(name, None)
	return env


def write_camera_config(home, path, videos):
	# videoFolder as the example configs have it: relative, to the folder campy is started from
	for name in NAMES:
		(home / videos / name).mkdir(parents=True)
		write_clip(str(home / videos / name / "clip.mp4"), frames=7)
	return write_config(path, {"numCams": len(NAMES), "cameraMake": "emu", "videoFolder": "./" + videos,
		"videoFilename": "emuclip.mp4", "frameRate": 20, "recTimeInSec": 2, "chunkLengthInSec": 1, "displayFrameRate": 0,
		"pixelFormatInput": "gray", "pixelFormatOutput": "yuv420p", "gpuID": -1, "codec": "h264", "preflight": "off",
		"alertDiskFreeGB": 1}, view=False, post={"remux": False, "export": False})


@pytest.mark.heavy # it makes an environment
def test_a_recording_started_from_the_folder_that_holds_the_clone(installed):
	home, scripts = installed
	write_camera_config(home, home / "campy" / "my_camera.yaml", "videos")
	r = subprocess.run([str(scripts / "campy-session"), "run", "campy/my_camera.yaml"], cwd=str(home), env=newcomer(home),
		stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
	assert r.returncode == 0, r.stdout
	assert recorded(the_folder(home / "videos")) == [40, 40] # and videoFolder was still from the folder it started in


@pytest.mark.heavy
@pytest.mark.skipif(WINDOWS, reason="a .lnk is binary: tests/test_shortcut.py has Windows read its command")
def test_a_desktop_icon_for_a_config_beside_the_clone(installed):
	# The icon starts in its config's folder: here the one that holds the clone. Its own command, a recording from its page
	home, scripts = installed
	write_camera_config(home, home / "beside.yaml", "icon-videos")
	run(scripts / "campy-session", "shortcut", "beside.yaml", "--folder", home / "desk", "--no-browser", "--port",
		18900 + os.getpid() % 90, cwd=str(home), env=newcomer(home))
	icon, = (home / "desk").iterdir()
	text = icon.read_text()
	if sys.platform == "darwin":
		command = ["sh", str(icon)]
	else:
		command = re.findall(r'"([^"]*)"', re.search(r"^Exec=(.*)$", text, re.M).group(1))
		assert "Path={}\n".format(home) in text
	proc = subprocess.Popen(command, cwd=str(home), env=newcomer(home), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
		text=True)
	lines = []
	threading.Thread(target=lambda: lines.extend(proc.stdout), daemon=True).start()

	def Wait(what, seconds=60):
		t0 = time.monotonic()
		while time.monotonic() - t0 < seconds:
			found = what()
			if found:
				return found
			assert proc.poll() is None, "".join(lines)
			time.sleep(0.1)
		raise AssertionError("".join(lines))
	try:
		url = Wait(lambda: next((m.group(1) for m in (re.search(r"The panel: (http://\S+)", s) for s in list(lines)) if m), None))
		assert call(url, "/start", {})[0] == 200
		Wait(lambda: list((home / "icon-videos").glob("*/launcher.json")))
		Wait(lambda: call(url, "/status.json")[1]["state"] == "ready", 90)
		assert recorded(the_folder(home / "icon-videos")) == [40, 40], "".join(lines)
		call(url, "/close", {})
		proc.wait(timeout=30)
	finally:
		if proc.poll() is None:
			proc.kill()


@pytest.mark.heavy
def test_python_m_campy_session_beside_the_clone(installed):
	# campy.__file__ is None there: what campy looks up by its own folder, for tracking, the Pico and Windows' settings
	home, scripts = installed
	python = scripts / ("python.exe" if WINDOWS else "python")
	said = run(python, "-m", "campy.session", "register-live", cwd=str(home), env=newcomer(home))
	assert "(campy in {})".format(os.path.realpath(home / "campy" / "campy")) in said
	said = run(python, "-c", "from campy import pico, winsetup; print(pico.CampyControl()); print(winsetup.Tool('x.ps1'))",
		cwd=str(home), env=newcomer(home)).splitlines()
	clone = os.path.realpath(home / "campy")
	assert said == [os.path.join(clone, "chronicrecord", "chronic_control.py"), os.path.join(clone, "tools", "windows", "x.ps1")]


def test_the_folder_is_left_out_unless_it_is_this_campys_own(tmp_path, monkeypatch):
	monkeypatch.chdir(tmp_path)
	assert session.AcquireOptions() == ["-P"]
	# A copy of campy that isn't installed is found only in its own folder: a recording started there is that copy's
	monkeypatch.chdir(REPO)
	assert session.AcquireOptions() == []


def test_the_live_environments_check_takes_no_module_from_the_temporary_folder(tmp_path, monkeypatch):
	# Everyone on a Linux computer can write to it
	(tmp_path / "json.py").write_text("raise SystemExit('json.py from the temporary folder')\n")
	monkeypatch.setattr(session.tempfile, "gettempdir", lambda: str(tmp_path))
	found = session.Probe(sys.executable, dict(os.environ, PYTHONPATH=REPO))
	assert os.path.samefile(found["campy"], os.path.join(REPO, "campy"))
