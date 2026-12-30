"""
campy/updater.py's promises, attacked a fourth time (30 December 2026), with each version in a folder of its own and an installer
to carry a switch through a crash: ten ways in which that broke one of them, before the pull request was ready.
"""

import json
import os
import signal
import subprocess
import sys
import time

import psutil
import pytest

from campy import manifest, update, updater
from test_emu import write_clip
from test_panel import call
from test_session import home # noqa: F401 (a fixture)
from test_update_crashes import everything_of
from test_update_redteam import POSIX
from test_update_redteam2 import STARTER, wait_for
from test_update_redteam3 import package
from test_updater import DIES, OLD, cut_off, in_pip, installing, needs, run, says, source, stale, wheels, world # noqa: F401 (fixtures)

pytestmark = pytest.mark.heavy


# ---- contract, 1: Stop, pressed as the new version is checked

def slow_to_load(folder): # as camera software or torch is: the check has to import it
	(folder / "campy" / "slowpart.py").write_text("import time\ntime.sleep(6)\n")


def test_stop_in_the_check_leaves_the_version_that_was_in_use(world): # noqa: F811
	first, _ = world.Env(), world.Env("live")
	world.Release("99.1.0", slow_to_load)
	job = world.Prepare("99.1.0")
	with world.Untouched(), installing(world, job, first) as (url, p, opened):
		status = says(url, lambda s: any(x["text"].startswith("Check") and x["state"] == "now" for x in s["steps"]))[-1]["updating"]
		assert status["state"] == "running" and status["stop"] and status["from"] == OLD # the button is there: "Stop, and stay with <OLD>"
		assert call(url, "/stop", {}) == (200, {"ok": True})
		p.wait(timeout=240)
	last = updater.Last(str(world.clone))
	print("history:", {k: last[k] for k in ("ok", "at", "why", "sure", "lost")}, "runs:", world.Runs())
	assert world.Runs() == ["clone", "clone"] and opened.read_text() == OLD + "\n", \
		"C11: 'Stop, and stay with {}' was pressed and taken, and {} is in use".format(OLD, world.Runs())
	assert last["ok"] is False and last["at"] == OLD


# ---- contract, 2: a check that failed, and an end before the way back began

# The first pip install -e does its work; the second, the way back's, is only just starting
THE_WAY_BACK_STARTS = """if left:
		open(flag, "w").write(str(left - 1))
		if left == 1:
			open(there, "w").close()
			time.sleep(600)"""


def broken_with_a_new_package(folder): # what is wrong shows only once the package is in: the preparation can't tell
	needs("campynewdep")(folder)
	with open(str(folder / "campy" / "bookmarks.py"), "a") as f:
		f.write("import campynewdep\nimport nothing_like_this\n")


@POSIX
@pytest.mark.parametrize("dies", ["the computer", "the work"])
def test_a_version_whose_check_failed_is_not_said_to_be_fine(world, monkeypatch, dies): # noqa: F811
	python = world.Env()
	world.Wheel("campynewdep", "1.0")
	world.Release("99.1.0", broken_with_a_new_package)
	job = world.Prepare("99.1.0")
	assert "campy.bookmarks" in job["envs"][0]["works"] and job["envs"][0]["adds"]["packages"] == {"campynewdep": "1.0"}
	there = in_pip(world, python, THE_WAY_BACK_STARTS, times=2)
	with open(str(world.tmp / "installer.txt"), "wb") as f:
		p = subprocess.Popen(updater.Launch(job), stdout=f, stderr=f, stdin=subprocess.DEVNULL)
	t0 = time.monotonic()
	while not os.path.exists(there):
		assert p.poll() is None and time.monotonic() - t0 < 300, (world.tmp / "installer.txt").read_text()
		time.sleep(0.05)
	status = updater.Read(os.path.join(job["folder"], "status.json"))
	assert "campy.bookmarks" in status["back"] # the check has failed, and says what stopped working
	for pid in everything_of(p.pid if dies == "the computer" else updater.Read(os.path.join(job["folder"], "begun"))["pid"]):
		try:
			os.kill(pid, signal.SIGKILL)
		except ProcessLookupError:
			pass
	code = p.wait(timeout=300)
	said = (world.tmp / "installer.txt").read_text()
	if dies == "the computer":
		stale(*updater.Both(job))
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.Folder("99.1.0") if world.Runs() == ["99.1.0"] else world.clone))
	ended = update.Ended() # what the panel's page says of it
	print(json.dumps({"exit code": code, "runs": world.Runs(), "page": ended and {k: ended[k] for k in ("ok", "sure", "at", "why", "lost")}}))
	print(said[-1500:])
	works, out = run(python, "-P", "-c", "import campy.bookmarks", ok=False)
	assert works == 0 or not (ended and ended["ok"] and not ended["lost"]), \
		"C2: the page says that campy 99.1.0 is in use, with nothing lost, though its check failed: {}".format(out.strip().splitlines()[-1])
	assert works == 0 or code != 0 or "bookmarks" in said.split("Done")[-1]


# ---- contract, 3: a recording started while the installer waits for an answer

@POSIX
@pytest.mark.alone # the installer looks for every program of campy's on the computer
def test_the_installers_question_answered_while_a_recording_runs(world): # noqa: F811
	live, rec = world.Env("live"), world.Env(packages=True)
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	in_pip(world, live, DIES, 2) # the live-tracking environment's pip dies, twice; the recording one is whole all along
	recording = None
	with installing(world, job, rec) as (url, p, opened):
		try:
			status = says(url, lambda s: s["state"] == "choose")[-1]["updating"]
			assert world.Runs() == [None, "clone"] and updater.Updating() is None
			videos = world.tmp / "videos"
			(videos / "Camera0").mkdir(parents=True)
			write_clip(str(videos / "Camera0" / "clip.mp4"), frames=10)
			config = world.tmp / "c.yaml"
			config.write_text("numCams: 1\ncameraMake: emu\nvideoFilename: emuclip.mp4\nframeRate: 20\nrecTimeInSec: 600\ngpuID: -1\n"
				"displayFrameRate: 0\npreflight: \"off\"\nvideoFolder: {}\n".format(videos.as_posix()))
			recording = psutil.Process(int(run(sys.executable, "-c", STARTER, rec, os.path.join(os.path.dirname(str(rec)), "campy-acquire"),
				config, cwd=world.tmp).split()[-1])) # in a terminal
			wait_for(lambda: list(videos.glob("2*/**/*.mp4")))
			assert "campy-acquire (pid {})".format(recording.pid) in updater.Running()
			answer = call(url, "/choose", {"folder": status["choices"][1]["folder"]}) # Finish switching to 99.1.0
			t0 = time.monotonic()
			while time.monotonic() - t0 < 60 and p.poll() is None and world.Runs()[1] == "clone":
				time.sleep(0.5)
			assert recording.is_running() and recording.status() != psutil.STATUS_ZOMBIE
			print("the answer:", answer, "runs:", world.Runs())
			assert world.Runs()[1] == "clone", "C5: campy was switched, in the recording's own environment, while it recorded"
		finally:
			for q in recording.children(recursive=True) + [recording] if recording is not None else []:
				try:
					q.kill()
				except psutil.Error:
					pass


# ---- contract, 4: a config that never worked, as a switch that was cut off is finished

@pytest.mark.alone # campy-update looks for every program of campy's on the computer
def test_a_cut_off_switch_is_finished_beside_a_config_that_never_worked(world): # noqa: F811
	first, _ = world.Env(packages=True), world.Env("live")
	configs = world.tmp / "configs"
	configs.mkdir()
	good, bad = configs / "rig.yaml", configs / "an_old_one.yaml"
	good.write_text("numCams: 1\ncameraMake: emu\nframeRate: 20\n")
	bad.write_text("numCams: 1\ncameraMake: emu\nframeRat: 20\n")
	assert run(first, "-P", "-m", "campy.configtool", "check", bad, ok=False)[0] != 0 # with the version in use
	world.Release("99.1.0")
	job = world.Prepare("99.1.0", configs=[str(good), str(bad)]) # that config is in nobody's way
	assert job["configs"] == [str(good)]
	cut_off(world, job, first)
	assert world.Runs() == ["99.1.0", "clone"] and updater.Unfinished(str(world.clone))
	# What the panel and campy-update say to type: "Finish it first: campy-update --use ..."
	code, out = run(first, "-P", "-m", "campy.update", "--use", "99.1.0", "--yes", cwd=configs, ok=False, timeout=600)
	print(json.dumps([code, out[-1500:]]))
	assert "a config that works now" not in out, "C3/C2: finishing is refused for a config that never worked: {}".format(out[-600:])
	assert code == 0 and world.Runs() == ["99.1.0", "99.1.0"] and updater.Unfinished(str(world.clone)) is None


# ---- contract, 5: a package that somebody has installed since the preparation

def campydep(world, version): # noqa: F811
	package(world, version, {"campydep/__init__.py": "from campydep.core import version\n", "campydep/core.py": "version = {!r}\n".format(version)})


@pytest.mark.parametrize("when", ["once it is prepared", "after it was cut off, then back"])
def test_a_package_installed_by_hand_since_the_preparation_is_left_alone(world, when): # noqa: F811
	python = world.Env(packages=True)
	campydep(world, "1.0")
	world.Release("99.1.0", needs("campydep"))
	job = world.Prepare("99.1.0")
	assert job["envs"][0]["adds"]["packages"] == {"campydep": "1.0"}
	if when != "once it is prepared":
		cut_off(world, job) # before pip did anything
	campydep(world, "2.0") # a newer one is out by now
	run(python, "-m", "pip", "install", "-q", "campydep")
	asks = "import campydep; print(campydep.version)"
	assert run(python, "-P", "-c", asks).strip() == "2.0" # the user's own
	code, last = world.Run(job if when == "once it is prepared" else world.Back())
	print("exit code", code, {k: last[k] for k in ("ok", "at", "why", "lost")})
	works, out = run(python, "-P", "-c", asks, ok=False)
	assert (works, out.strip()) == (0, "2.0"), "C7: the user's own campydep 2.0 was replaced or damaged by the switch: {}".format(out.strip()[-300:])
	assert updater.Unfinished(str(world.clone)) is None
