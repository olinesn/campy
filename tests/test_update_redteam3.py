"""
campy/updater.py's promises, attacked a third time (29 December 2026): ten more ways in which an update that moved one folder
from version to version, and put packages back, broke one of them. Most came from those two things. Versions side by side,
and no package ever replaced, took their place; these tests hold the same promises there.
"""

import base64
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import sysconfig
import time
import zipfile

import psutil
import pytest

from campy import manifest, update, updater
from test_emu import write_clip
from test_panel import call
from test_session import home # noqa: F401 (a fixture)
from test_update_redteam import POSIX
from test_update_redteam2 import NOT_ROOT, STARTER, site_of, wait_for
from test_updater import OLD, close, needs, open_panel, run, source, stale, until, wheels, world # noqa: F401 (fixtures)

pytestmark = pytest.mark.heavy


# ---- contract, 1: a package of the user's own site (pip install --user), which an environment that is no venv sees

IS = "import campyextra; print(campyextra.version, campyextra.__file__)"


def conda_like(world): # noqa: F811
	"""An environment that is a Python installation of its own, with pip and campy (-e) in it: its python."""
	folder, name = world.home / "miniforge3" / "envs" / "campy", "python{}.{}".format(*sys.version_info[:2])
	base = os.path.realpath(sys.base_prefix)
	(folder / "bin").mkdir(parents=True)
	exe = os.path.realpath(os.path.join(sysconfig.get_config_var("BINDIR"), name))
	if not os.path.isfile(exe):
		exe = os.path.realpath(sys.executable)
	shutil.copy2(exe, str(folder / "bin" / "python"))
	def but(where, names):
		return [n for n in names if n in ("site-packages", "dist-packages", "__pycache__", "test", "EXTERNALLY-MANAGED", "sitecustomize.py")]
	shutil.copytree(os.path.join(base, "lib", name), str(folder / "lib" / name), ignore=but)
	for n in os.listdir(os.path.join(base, "lib")): # what the copy is linked with, beside it: conda's, uv's
		path = os.path.join(base, "lib", n)
		if base != "/usr" and re.search(r"\.(so|dylib)(\.|$)", n) and os.path.isfile(path):
			shutil.copy2(path, str(folder / "lib" / n), follow_symlinks=False) if os.path.islink(path) else os.link(path, str(folder / "lib" / n)) \
				if os.stat(path).st_dev == os.stat(str(folder)).st_dev else shutil.copy2(path, str(folder / "lib" / n))
	(folder / "lib" / name / "site-packages").mkdir(exist_ok=True)
	python = folder / "bin" / "python"
	pip, = world.wheels.glob("pip-*.whl")
	run(python, "-m", "pip", "install", "-q", pip, env=dict(os.environ, PYTHONPATH=str(pip)))
	run(python, "-m", "pip", "install", "-q", "--no-deps", "-e", world.clone)
	world.envs.append(python)
	said = run(python, "-c", "import site, sys; print(sys.prefix == sys.base_prefix, site.ENABLE_USER_SITE, site.getusersitepackages())").split()
	assert said[:2] == ["True", "True"] and said[2].startswith(str(world.home)), said # no venv, and the test's own ~/.local
	return python


@POSIX
def test_a_package_in_the_users_own_site_is_left_alone(world): # noqa: F811
	# Outside a venv pip uninstalls it when it installs another version, and nothing brought it back
	python = conda_like(world)
	world.Wheel("campyextra", "1.0")
	run(python, "-m", "pip", "install", "-q", "--user", "campyextra==1.0")
	before = run(python, "-P", "-c", IS)
	assert before.startswith("1.0 ") and "/.local/" in before, before
	world.Wheel("campyextra", "2.0")
	world.Release("99.1.0", needs("campyextra>=2"))
	with pytest.raises(updater.Refused, match="campyextra 2.0, and it has 1.0"):
		world.Prepare("99.1.0")
	assert run(python, "-P", "-c", IS) == before and world.Runs() == ["clone"]
	# An environment of conda's is switched, and back, as any other
	world.Release("99.2.0", lambda folder: (folder / "setup.py").write_text((folder / "setup.py").read_text(encoding="utf-8").replace(
		" 'campyextra>=2',", ""), encoding="utf-8"))
	assert world.Run(world.Prepare("99.2.0"))[1]["ok"] and world.Runs() == ["99.2.0"], world.out
	assert world.Run(world.Back())[1]["ok"] and world.Runs() == ["clone"], world.out


# ---- contract, 2: two campys on one computer, each with its environment

# campy-update as it is typed; other tests' programs may run on this computer at the same time, so none is looked for
TYPED = "import sys; from campy import update; update.Running = lambda: []; sys.exit(update.Main(sys.argv[1:]))"


@POSIX
def test_back_goes_back_in_the_copy_it_is_typed_in(world): # noqa: F811
	first, rig = world.Env("recording", packages=True), world.clone
	world.clone = other = world.tmp / "try" / "campy"
	run("git", "clone", "-q", "-b", "master", "https://github.com/olinesn/campy", other)
	second = world.Env("trying")
	world.Release("99.1.0")
	for clone, python in ((rig, first), (other, second)): # both switched, the rig's first
		job = updater.Prepare(str(clone), "99.1.0", others=[str(python)])
		assert [e["python"] for e in job["envs"]] == [str(python)], job["envs"]
		assert run(*updater.Launch(job), timeout=600)
	def runs():
		return [updater.Runs(site_of(python)) for python in (first, second)]
	assert runs() == [str(rig) + "-versions/99.1.0", str(other) + "-versions/99.1.0"]
	code, out = run(first, "-P", "-c", TYPED, "--back", "--yes", cwd=world.tmp, ok=False, timeout=600)
	assert code == 0 and runs() == [str(rig), str(other) + "-versions/99.1.0"], "C2/C3: typed in the rig's environment, it went back in {}: {}".format(
		runs(), out[-1500:])
	# The way back by itself can't tell which is meant, and asks
	code, out = run(sys.executable, "-c", "import runpy, sys; sys.path.insert(0, sys.argv[1]); u = runpy.run_path(sys.argv[1] + '/updater.py'); "
		"u['ByItself'].__globals__['Running'] = lambda: []; sys.exit(u['ByItself'](['--back', '--yes']))", os.path.dirname(updater.BackFile()),
		cwd=world.tmp, ok=False, timeout=600)
	assert code == 1 and "more than one campy" in out and '--back "{}-versions/99.1.0"'.format(other) in out, out
	assert runs() == [str(rig), str(other) + "-versions/99.1.0"]


# ---- contract, 3: an environment made since, as the guide says

def test_the_way_back_takes_an_environment_made_since_along_or_names_it(world): # noqa: F811
	world.Env("recording")
	world.Release("99.1.0")
	assert world.Run(world.Prepare("99.1.0"))[1]["ok"], world.out
	since = world.Env("made-since") # with pip install -e . in the first folder
	job = world.Back()
	assert job["notes"] == ["the environment made-since runs another version, campy {}: left as it is.".format(OLD)]
	run(since, "-m", "pip", "install", "-q", "--no-deps", "-e", world.Folder("99.1.0")) # or in the one that is in use
	assert world.Run(world.Back())[1]["ok"] and world.Runs() == ["clone", "clone"], world.out


# ---- contract, 4: a package that somebody has upgraded since

def test_the_way_back_leaves_a_package_that_was_upgraded_since(world): # noqa: F811
	python = world.Env(packages=True)
	world.Wheel("campynewdep", "1.0")
	world.Release("99.1.0", needs("campynewdep"))
	assert world.Run(world.Prepare("99.1.0"))[1]["ok"], world.out
	world.Wheel("campynewdep", "2.0")
	run(python, "-m", "pip", "install", "-q", "--upgrade", "campynewdep")
	ask = "import campynewdep; from importlib.metadata import version; print(campynewdep.version, version('campynewdep'))"
	assert world.Run(world.Back())[1]["ok"] and run(python, "-P", "-c", ask).split() == ["2.0", "2.0"], world.out


# ---- contract, 5: the answer of GitHub that can't be written down

@NOT_ROOT
def test_the_newest_release_heard_of_is_told_when_the_file_cant_be_written(home, monkeypatch): # noqa: F811
	monkeypatch.delenv(update.OFF_ENV, raising=False)
	monkeypatch.setattr(update, "Installed", lambda: "2.15.0")
	monkeypatch.setattr(update, "Newest", lambda *args, **more: "2.16.0") # GitHub's answer today
	now, folder = 1.8e9, home / ".campy"
	folder.mkdir(exist_ok=True)
	(folder / "updates.json").write_text(json.dumps({"latest": "2.15.0", "checked": now - 9e4, "tried": now - 9e4}))
	os.chmod(str(folder), 0o555)
	try:
		watch = update.Watch(now=lambda: now)
		watch.Step()
	finally:
		os.chmod(str(folder), 0o755)
	assert watch.notice and watch.notice["latest"] == "2.16.0", "C12: the panel has just heard of 2.16.0, and nobody is told: {}".format(watch.notice)
	# What another program has written down since is newer than what this one heard
	(folder / "updates.json").write_text(json.dumps({"latest": "2.17.0", "checked": now + 60, "tried": now + 60}))
	watch.Look()
	assert watch.notice["latest"] == "2.17.0"


# ---- lifecycle, 1: what starts while the way back by itself waits for an answer

def at_the_question(world, python): # noqa: F811
	"""The guide's command, as a person has it in front of them: it has said what it will do, and waits for y."""
	p = subprocess.Popen([str(python), "-u", updater.BackFile(), "--back"], cwd=str(world.home), stdin=subprocess.PIPE,
		stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
	said = b""
	while b"Go on? [y/N]" not in said:
		c = p.stdout.read(1)
		assert c, said.decode()
		said += c
	return p


@POSIX
@pytest.mark.alone # it looks for every program of campy's on the computer
@pytest.mark.parametrize("what", ["a recording", "another switch"])
def test_the_way_back_by_itself_looks_again_after_the_yes(world, what): # noqa: F811
	python = world.Env(packages=True)
	world.Release("99.1.0")
	assert world.Run(world.Prepare("99.1.0"))[1]["ok"], world.out
	p, recording, beat = at_the_question(world, python), None, None
	try:
		if what == "another switch":
			beat = updater.Beat([str(world.clone)], "99.2.0").Start() # its sign, as its second half keeps it
		else:
			videos = world.tmp / "videos"
			(videos / "Camera0").mkdir(parents=True)
			write_clip(str(videos / "Camera0" / "clip.mp4"), frames=10)
			config = world.tmp / "c.yaml"
			config.write_text("numCams: 1\ncameraMake: emu\nvideoFilename: emuclip.mp4\nframeRate: 20\nrecTimeInSec: 600\ngpuID: -1\n"
				"displayFrameRate: 0\npreflight: \"off\"\nvideoFolder: {}\n".format(videos.as_posix()))
			recording = psutil.Process(int(run(sys.executable, "-c", STARTER, python, os.path.join(os.path.dirname(str(python)), "campy-acquire"),
				config, cwd=world.tmp).split()[-1])) # in another terminal
			wait_for(lambda: list(videos.glob("2*/**/*.mp4")))
		out = p.communicate(b"y\n", timeout=600)[0].decode()
		assert recording is None or recording.is_running() and recording.status() != psutil.STATUS_ZOMBIE
		assert world.Runs() == ["99.1.0"] and p.returncode == 1, "C5: campy was switched beside {}: {}".format(what, out[-1500:])
	finally:
		if beat:
			beat.Stop()
		for q in ([p] if p.poll() is None else []) + (recording.children(recursive=True) + [recording] if recording is not None else []):
			try:
				q.kill()
			except psutil.Error:
				pass


# ---- lifecycle, 2: what a person has changed since, weeks later

@pytest.mark.parametrize("since", ["the camera's software was uninstalled", "a config was edited, and has a mistake"])
@pytest.mark.parametrize("when", ["after it", "once it is prepared"])
def test_a_version_can_be_gone_back_to_weeks_later(world, since, when): # noqa: F811
	python = world.Env(packages=True)
	world.Wheel("PySpin", "4.0") # Spinnaker's Python part, which campy.cameras.flir imports; not on setup.py's list
	run(python, "-m", "pip", "install", "-q", "PySpin")
	config = world.tmp / "rig.yaml"
	config.write_text("numCams: 1\ncameraMake: emu\nframeRate: 20\n")
	world.Release("99.1.0")
	job = world.Prepare("99.1.0", configs=[str(config)])
	assert "campy.cameras.flir" in job["envs"][0]["works"] and job["configs"] == [str(config)]
	assert world.Run(job)[1]["ok"], world.out
	def change():
		if since.startswith("the camera"):
			run(python, "-m", "pip", "uninstall", "-q", "-y", "PySpin") # the cameras are Basler's now
		else:
			config.write_text("numCams: 1\ncameraMake: emu\nframeRat: 20\n")
	if when == "after it":
		change()
	job = world.Back(configs=[str(config)])
	if when != "after it":
		change()
	code, last = world.Run(job)
	assert code == 0 and last["ok"] and world.Runs() == ["clone"], world.out
	assert [("PySpin" in x or "frameRat" in x) for x in last["lost"]] == ([] if when == "after it" else [True]) # said, and in nobody's way


# ---- lifecycle, 3: the power goes while pip copies a new package

# In the environment's own pip: as it copies the new package's last module. What started it goes too
CUT = """
import os, signal, subprocess, sys
if os.path.exists(os.environ.get("THE_POWER_GOES", "")) and "--dry-run" not in sys.orig_argv and "install" in sys.orig_argv:
	def hook(event, args):
		if event == "open" and str(args[0]).endswith(os.path.join("campydep", "zones.py")) and "w" in str(args[1]):
			installer = int(subprocess.run(["ps", "-o", "ppid=", "-p", str(os.getppid())], stdout=subprocess.PIPE).stdout)
			for pid in ([] if os.environ.get("ONLY_THE_WORK") else [installer]) + [os.getppid(), os.getpid()]:
				os.kill(pid, signal.SIGKILL)
	sys.addaudithook(hook)
"""


def package(world, version, files): # noqa: F811
	folder = world.tmp / "more-wheels"
	folder.mkdir(exist_ok=True)
	info = "campydep-{}.dist-info".format(version)
	files = dict(files, **{info + "/METADATA": "Metadata-Version: 2.1\nName: campydep\nVersion: {}\n".format(version),
		info + "/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"})
	with zipfile.ZipFile(str(folder / "campydep-{}-py3-none-any.whl".format(version)), "w") as z:
		for name, text in files.items():
			z.writestr(name, text)
		z.writestr(info + "/RECORD", "".join("{},sha256={},{}\n".format(name, base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).decode()
			.rstrip("="), len(text.encode())) for name, text in files.items()) + info + "/RECORD,,\n") # as any real wheel's
	world.patch.setenv("PIP_FIND_LINKS", "{} {}".format(world.wheels, folder))


@POSIX
@pytest.mark.parametrize("then", ["back", "on", "the installer mends it"])
def test_a_new_package_that_was_half_copied_is_taken_away_or_finished(world, then): # noqa: F811
	python = world.Env(packages=True)
	package(world, "2.0", {"campydep/__init__.py": "import nothing_yet\n", "campydep/reader/__init__.py": "version = '2.0'\n", "campydep/zones.py": "",
		"campydep-2.0.dist-info/entry_points.txt": "[console_scripts]\ncampydep-tool = campydep.reader:main\n"})
	site = site_of(python)
	with open(os.path.join(site, "the_power_goes.py"), "w") as f:
		f.write(CUT)
	with open(os.path.join(site, "the-power-goes.pth"), "w") as f:
		f.write("import the_power_goes\n")
	world.Release("99.1.0", needs("campydep>=2"))
	job = world.Prepare("99.1.0")
	assert job["envs"][0]["adds"]["packages"] == {"campydep": "2.0"}
	flag = world.tmp / "power"
	flag.touch()
	world.patch.setenv("THE_POWER_GOES", str(flag))
	mends = then.startswith("the installer") # only the work dies, not the installer that watches it
	p = subprocess.run(updater.Launch(job), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600,
		env=dict(os.environ, ONLY_THE_WORK="1" if mends else ""))
	flag.unlink()
	def left():
		return [n for n in os.listdir(site) if "campydep" in n]
	if mends:
		assert p.returncode == 1 and world.Runs() == ["clone"] and not left(), p.stdout.decode()[-2000:]
		assert updater.Last(str(world.clone))["sure"] and updater.Unfinished(str(world.clone)) is None
		return
	assert p.returncode == -signal.SIGKILL, p.stdout.decode()[-2000:]
	stale(*updater.Both(job))
	assert left() and updater.Unfinished(str(world.clone)) # a part of it, which pip has written down nothing of
	if then == "on":
		assert world.Run(world.Prepare(folder=world.Folder("99.1.0")))[1]["ok"], world.out
	else:
		assert world.Run(world.Back())[1]["ok"], world.out
	assert world.Runs() == ["clone" if then == "back" else "99.1.0"]
	assert not left() or then == "on", "C2/C6: half a package is left, which Python takes for one"


# ---- lifecycle, 4: a borrowed pip, whose environment was deleted

def test_a_way_back_after_the_environment_whose_pip_was_borrowed_was_deleted(world): # noqa: F811
	recording, live = world.Env(), world.Env("live")
	run(live, "-m", "pip", "uninstall", "-q", "-y", "pip") # as uv venv makes one
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	assert [env["pip"][0] for env in job["envs"]] == [str(recording)] * 2
	assert world.Run(job)[1]["ok"] and world.Versions() == ["99.1.0", "99.1.0"], world.out
	# Weeks later the recording environment is deleted and made anew, under another name
	shutil.rmtree(str(world.home / "venvs" / "recording"))
	del world.envs[0]
	second = world.Env("recording2")
	run(second, "-m", "pip", "install", "-q", "--no-deps", "-e", world.Folder("99.1.0"))
	assert world.Run(world.Back())[1]["ok"] and world.Runs() == ["clone", "clone"], world.out


# ---- lifecycle, 5: a git that is stopped as it fetches

@POSIX
@pytest.mark.alone # the panel looks for every program of campy's on the computer
def test_an_installation_cancelled_as_git_fetches_can_be_asked_for_again(world): # noqa: F811
	python = world.Env(packages=True)
	world.Release("99.1.0")
	config = world.tmp / "c.yaml"
	config.write_text("numCams: 1\ncameraMake: emu\nvideoFolder: {}\n".format((world.tmp / "videos").as_posix()))
	update.Save(latest="99.1.0", checked=time.time(), tried=time.time())
	# git's own hook for the moment when it has the lock of a branch, and is about to write it
	slow, there, hooks = world.tmp / "slow", world.tmp / "there", world.tmp / "hooks"
	hooks.mkdir()
	(hooks / "reference-transaction").write_text("#!/bin/sh\n[ \"$1\" = prepared ] || exit 0\n[ -e '{0}' ] || exit 0\n"
		"if grep -q refs/tags/v99.1.0; then touch '{1}'; exec sleep 600; fi\n".format(slow, there))
	(hooks / "reference-transaction").chmod(0o755)
	run("git", "config", "--global", "core.hooksPath", hooks)
	slow.touch()
	before = world.Mine()
	proc, url = open_panel(world, python, config)
	try:
		assert call(url, "/update", {}) == (200, {"ok": True})
		wait_for(there.exists)
		assert call(url, "/update-cancel", {}) == (200, {"ok": True}) # Not now; a recording's Start does the same
		slow.unlink()
		assert call(url, "/update", {}) == (200, {"ok": True})
		page = until(url, lambda s: (s.get("update_page") or {}).get("state") in ("ready", "refused"))[-1]["update_page"]
		assert page["state"] == "ready", "C5/C3: after Cancel no installation works any more: {}".format(page["text"])
		assert world.Mine() == before
	finally:
		close(world, url, proc)


# ---- an icon, or python -m, in the first campy folder

def test_python_m_in_the_first_campy_folder_starts_the_version_in_use(world): # noqa: F811
	# Python takes the folder it is started in before the installed campy: an icon made before a switch starts there, and would
	# have opened the old version for good
	python = world.Env(packages=True)
	def change(folder):
		path = folder / "campy" / "session.py"
		text = path.read_text(encoding="utf-8")
		assert text.count('"usage: campy-session run') == 1
		path.write_text(text.replace('"usage: campy-session run', '"usage of 99.1.0: campy-session run'), encoding="utf-8")
	world.Release("99.1.0", change)
	typed = [python, "-m", "campy.session"]
	assert "usage: campy-session run" in run(*typed, cwd=world.clone, ok=False)[1]
	assert world.Run(world.Prepare("99.1.0"))[1]["ok"], world.out
	for cwd in (world.clone, world.home):
		assert "usage of 99.1.0" in run(*typed, cwd=cwd, ok=False)[1], "the version that isn't in use started in {}".format(cwd)
	# Not when this environment has no campy of these: somebody who tries the folder's own
	run(python, "-m", "pip", "uninstall", "-q", "-y", "campy")
	assert "usage: campy-session run" in run(*typed, cwd=world.clone, ok=False)[1]


@pytest.mark.alone
def test_a_recording_from_the_first_campy_folder_is_made_by_the_version_in_use(world, monkeypatch): # noqa: F811
	python = world.Env(packages=True)
	world.Release("99.1.0")
	assert world.Run(world.Prepare("99.1.0"))[1]["ok"], world.out
	videos = world.tmp / "videos"
	(videos / "Camera0").mkdir(parents=True)
	write_clip(str(videos / "Camera0" / "clip.mp4"), frames=10)
	config = world.clone / "my_camera.yaml"
	config.write_text("numCams: 1\ncameraMake: emu\nvideoFilename: emuclip.mp4\nframeRate: 20\nrecTimeInSec: 1\ngpuID: -1\ndisplayFrameRate: 0\n"
		"preflight: \"off\"\nvideoFolder: {}\n".format(videos.as_posix()))
	out = run(python, "-m", "campy.session", "run", config, cwd=world.clone, timeout=300)
	made, = videos.glob("2*/session.json")
	assert json.loads(made.read_text(encoding="utf-8"))["campy"]["version"] == "99.1.0", out[-1500:]
