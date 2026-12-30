"""
campy/updater.py's promises, attacked again (29 December 2026, four attackers and a verifier, before the pull request was
ready): each test here is one way in which the update, the way back or the notice broke one of them. The first round's are
in tests/test_update_redteam.py. Those about files that git moves within one folder (file modes, a branch's lock, a cut-off
merge) went with that: each version has a folder of its own now, and the user's is only read.
"""

import glob
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import zipfile

import psutil
import pytest

from campy import configurator, manifest, update, updater
from test_emu import write_clip
from test_session import home # noqa: F401 (a fixture)
from test_update_redteam import POSIX, settled
from test_updater import OLD, REPO, broken_once_installed, cut_off, needs, picky, run, source, stale, wheels, world # noqa: F401 (fixtures)

pytestmark = pytest.mark.heavy
NOT_ROOT = pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="file modes, not as root")


# ---- contract, 1

def test_after_a_cut_off_switch_a_way_back_that_the_rigs_lock_refused_can_be_tried_again(world, monkeypatch): # noqa: F811
	first, _ = world.Env(), world.Env("live")
	world.Release("99.1.0")
	cut_off(world, world.Prepare("99.1.0"), first)
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.clone))
	assert update.Ended()["back"]["version"] == OLD and not update.Ended()["sure"] # the page: "press Go back to ... before you record"
	# It is pressed while someone else uses the rig: refused, nothing changed
	rig = world.tmp / "rig.py"
	rig.write_text("import sys; sys.exit(3)\n")
	world.Run(world.Back(), rig=[sys.executable, str(rig)])
	assert world.Runs() == ["99.1.0", "clone"] and update.Ended()["back"]["version"] == OLD and not update.Ended()["sure"]
	world.Run(world.Back()) # the rig is free again
	settled(world)


# ---- contract, 2

def test_a_way_back_after_an_environment_was_deleted(world): # noqa: F811
	world.Env()
	world.Env("live")
	world.Release("99.1.0")
	assert world.Run(world.Prepare("99.1.0"))[1]["ok"], world.out
	# Weeks later the live-tracking environment is deleted, to be made anew (conda env remove -n campy-live)
	shutil.rmtree(str(world.home / "venvs" / "live"))
	del world.envs[1]
	code, last = world.Run(world.Back())
	assert code == 0 and last["ok"] and world.Runs() == ["clone"], world.out
	assert updater.Unfinished(str(world.clone)) is None


# ---- contract, 3

UNFINISHED = "from campy import update; print(update.NotFinished())"


def test_an_update_after_a_git_pull_alone_installs_or_names_what_is_missing(world): # noqa: F811
	python = world.Env(packages=True)
	world.Wheel("campynewdep", "1.0")
	def change(folder):
		needs("campynewdep")(folder)
		with open(str(folder / "campy" / "bookmarks.py"), "a") as f:
			f.write("import campynewdep\n")
	world.Release("99.1.0", change)
	world.Git("pull", "-q", "--ff-only") # by hand, and pip install -e . forgotten: campy.bookmarks doesn't import from here on
	before = run(python, "-P", "-c", UNFINISHED)
	assert "finish the update with pip" in before # campy knows
	assert run(python, "-P", "-c", "import campy.bookmarks", ok=False)[0] != 0
	world.Release("99.2.0")
	try:
		job = world.Prepare("99.2.0")
	except updater.Refused as e:
		assert "campynewdep" in str(e) or "pip" in str(e)
		return
	print(update.Summary(job))
	code, last = world.Run(job)
	print(world.out, last, "\ncampy-update --check now says of it:", run(python, "-P", "-c", UNFINISHED))
	works = run(python, "-P", "-c", "import campy.bookmarks", ok=False)[0] == 0
	named = any("campynewdep" in note for note in last["notes"])
	assert not last["ok"] or works or named, "C2/C6: it said {!r}, exit code {}, and campy.bookmarks doesn't import: campynewdep, on " \
		"setup.py's list, is neither installed nor named".format(world.out.strip().splitlines()[-2], code)


# ---- contract, 5

@pytest.mark.parametrize("later", ["refused by the rig's lock", "failed, and put back"])
def test_a_later_switch_that_changed_nothing_keeps_the_way_back(world, later): # noqa: F811
	world.Env(packages=True)
	world.Release("99.1.0")
	assert world.Run(world.Prepare("99.1.0"))[1]["ok"], world.out
	if later.startswith("refused"):
		world.Release("99.2.0")
		rig = world.tmp / "rig.py"
		rig.write_text("import sys; sys.exit(3)\n") # someone else uses the rig
		code, last = world.Run(world.Prepare("99.2.0"), rig=[sys.executable, str(rig)])
	else:
		world.Release("99.2.0", broken_once_installed)
		code, last = world.Run(world.Prepare("99.2.0"))
	assert last["ok"] is False and last["sure"] and last["at"] == "99.1.0" and world.Runs() == ["99.1.0"]
	before = updater.Before(world.now)
	assert before and before["version"] == OLD, "C2: campy is at 99.1.0, switched to from {}, and --back doesn't know it".format(OLD)
	assert world.Run(world.Prepare(folder=before["folder"]))[1]["ok"] and world.Runs() == ["clone"], world.out


# ---- contract, 6

def test_after_a_cut_off_switch_was_taken_back_the_page_offers_the_release_again(world, monkeypatch): # noqa: F811
	first, _ = world.Env(packages=True), world.Env("live")
	monkeypatch.delenv(update.OFF_ENV, raising=False) # the tests' own switch
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.clone))
	monkeypatch.setattr(update, "Running", lambda: []) # other tests' programs
	monkeypatch.setattr(updater.sys, "executable", str(first)) # the panel's own Python
	world.Release("99.1.0")
	update.Save(latest="99.1.0", checked=time.time(), tried=time.time())
	watch = update.Watch()
	watch.Look()
	assert watch.notice["latest"] == "99.1.0"
	cut_off(world, world.Prepare("99.1.0"), first)
	page = update.FromPage(watch, lambda: None)
	page.panel = lambda: None
	assert "didn't finish" in page.Ask() # nothing new before that is mended
	assert page.Ask(folder=str(world.tmp)) == "That version isn't on this computer any more, or is the one in use."
	assert page.Ask(folder=update.Ended()["back"]["folder"]) is None # the page's Go back: to this panel's own version, which the other one lacks
	wait_for(lambda: page.state["state"] != "preparing")
	assert page.state["state"] == "ready", page.state
	assert page.Now() is None
	run(*page.command, timeout=600)
	assert world.Runs() == ["clone", "clone"]
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.clone))
	watch = update.Watch() # the panel that opened again. Nobody pressed Skip this version
	watch.Look()
	assert watch.notice is not None and watch.notice["latest"] == "99.1.0", "C12: a release whose switch a power cut cut off is skipped for good"


# ---- environment, 1

def package(world, name, says): # noqa: F811
	"""A wheel of a package whose module is campycv2, as opencv-python's and opencv-python-headless's both is cv2."""
	folder = world.tmp / "more-wheels"
	folder.mkdir(exist_ok=True)
	info = "{}-1.0.dist-info".format(name)
	with zipfile.ZipFile(str(folder / "{}-1.0-py3-none-any.whl".format(name)), "w") as z:
		z.writestr("campycv2/__init__.py", "whose = {!r}\n".format(says))
		z.writestr(info + "/METADATA", "Metadata-Version: 2.1\nName: {}\nVersion: 1.0\n".format(name))
		z.writestr(info + "/WHEEL", "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
		z.writestr(info + "/RECORD", "".join(p + ",,\n" for p in ("campycv2/__init__.py", info + "/METADATA", info + "/WHEEL", info + "/RECORD")))
	world.patch.setenv("PIP_FIND_LINKS", "{} {}".format(world.wheels, folder))


def test_a_package_that_shares_files_with_a_new_one_is_left_alone(world): # noqa: F811
	python = world.Env(packages=True) # all of campy's list, so that the new package is wanted here
	package(world, "campycv", "the user's")
	run(python, "-m", "pip", "install", "-q", "campycv")
	ask = "import campycv2; print(campycv2.whose)"
	package(world, "campycvheadless", "the new one's")
	world.Release("99.1.0", needs("campycvheadless"))
	with pytest.raises(updater.Refused, match=r"needs campycvheadless in the environment recording, which would get in front of a package it has: "
			r".*campycv2.__init__\.py \(campycv\)"):
		world.Prepare("99.1.0")
	assert run(python, "-P", "-c", ask).strip() == "the user's" and world.Runs() == ["clone"]


# ---- environment, 2



STARTS = {
	"campy-acquire": "sys.argv = ['campy-acquire', sys.argv[1]]; from campy.campy import Main; Main()",
	"campy-session": "from campy import session; session.Lock().Take(); print('it has the lock')",
}


@pytest.mark.parametrize("ahead", [0, 90, -90], ids=["the same clock", "the server 90 s behind", "the server 90 s ahead"])
@pytest.mark.parametrize("program", list(STARTS))
def test_nothing_starts_during_an_update_when_the_file_servers_clock_is_another(home, tmp_path, monkeypatch, program, ahead): # noqa: F811
	config = tmp_path / "c.yaml"
	config.write_text("numCams: 1\ncameraMake: emu\nvideoFolder: {}\npreflight: \"off\"\n".format((tmp_path / "videos").as_posix()))
	clone = tmp_path / "clone"
	(clone / ".git").mkdir(parents=True)
	monkeypatch.setattr(updater, "BEAT_S", 600) # one sign, whose file's time the server gives
	beat = updater.Beat([str(clone)], "99.1.0").Start() # as the update's second half does
	try:
		for mark in updater.Marks(str(clone)):
			os.utime(mark, (time.time() - ahead, time.time() - ahead))
		code = "import sys; " + STARTS[program]
		ended, out = run(sys.executable, "-c", code, config, env=dict(os.environ, PYTHONPATH=REPO, HOME=str(home), USERPROFILE=str(home)),
			ok=False)
		assert os.path.exists(updater.UpdatingFile()) # the update still runs
	finally:
		beat.Stop()
	assert "campy is being updated" in out, "{} started while campy is being updated (exit code {}): {}".format(program, ended, out[-400:])


# ---- environment, 3

def test_environments_mended_by_hand_after_a_cut_off_switch_are_whole_again(world, monkeypatch, capsys): # noqa: F811
	first, second = world.Env(), world.Env("live")
	world.Release("99.1.0")
	cut_off(world, world.Prepare("99.1.0"), first)
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.clone))
	assert update.Halfway() # said, rightly
	# By hand, once a next release is out: docs/install.md's, in the first folder
	world.Release("99.2.0")
	world.Git("pull", "-q")
	for python in (first, second):
		run(python, "-m", "pip", "install", "-q", "--no-deps", "-e", ".", cwd=world.clone)
	assert world.Versions() == ["99.2.0"] * 2 and update.Halfway() is None
	world.Release("99.3.0")
	monkeypatch.setattr(update, "Newest", lambda: "99.3.0")
	monkeypatch.setattr(update, "Running", lambda: [])
	monkeypatch.setattr(updater.sys, "executable", str(first))
	assert update.Update(yes=True) == 0, capsys.readouterr().err
	assert world.Runs() == ["99.3.0"] * 2


# ---- environment, 4

# The second half's own python: while the file named by DISK_FULL is there, what is written to a new file of ~/.campy/updates
# meets a full disk (/dev/full: "No space left on device", from the system itself). Files that are there already are untouched
FULL = """
import os
_open, _full, _folder = os.open, os.environ.get("DISK_FULL"), os.environ.get("DISK_FOLDER")
def _on_a_full_disk(path, flags, *more, **named):
	if _full and flags & os.O_CREAT and str(path).startswith(_folder) and os.path.exists(_full) and not os.path.exists(path):
		return _open("/dev/full", os.O_WRONLY)
	return _open(path, flags, *more, **named)
os.open = _on_a_full_disk
"""


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs /dev/full (Linux)")
def test_the_terminal_and_the_page_agree_when_the_disk_is_full_at_the_end(world, monkeypatch): # noqa: F811
	world.Env()
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	(world.tmp / "site").mkdir()
	(world.tmp / "site" / "sitecustomize.py").write_text(FULL)
	full = world.tmp / "disk-is-full"
	p = subprocess.Popen(updater.Launch(job), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=dict(os.environ,
		PYTHONPATH=str(world.tmp / "site"), DISK_FULL=str(full), DISK_FOLDER=updater.Folder()))
	out = ""
	for line in p.stdout:
		out += line.decode()
		if "Use campy 99.1.0 in" in out and not full.exists():
			full.touch() # the environment's disk has room
	code = p.wait(timeout=600)
	full.unlink() # room again
	assert world.Runs() == ["99.1.0"], out # the switch itself went well
	# It went well, and all that could be written says so: the terminal; and nothing says that it didn't, nor stands in a next one's way
	assert code == 0 and "Done: campy 99.1.0 is in use." in out and "couldn't be written down" in out
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.Folder("99.1.0")))
	assert updater.Last(str(world.clone)) is None and update.Ended() is None and update.Halfway() is None


# ---- environment, 5

HOUR = 3600


@pytest.mark.skipif(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs a folder its owner can't write to")
def test_github_is_asked_once_a_day_when_the_answer_cant_be_kept(home, monkeypatch): # noqa: F811
	monkeypatch.delenv(update.OFF_ENV, raising=False)
	asked, clock = [], [1.8e9]
	def newest(*args, **more): # GitHub answers, every time
		asked.append((clock[0] - 1.8e9) / HOUR)
		return "2.14.0"
	monkeypatch.setattr(update, "Newest", newest)
	folder = home / ".campy"
	folder.mkdir(exist_ok=True)
	os.chmod(str(folder), 0o555)
	try:
		watch = update.Watch(now=lambda: clock[0])
		while clock[0] < 1.8e9 + 23 * HOUR: # what its thread does, in one panel left open for 23 hours
			watch.Step()
			clock[0] += update.LOOK_S
	finally:
		os.chmod(str(folder), 0o755)
	assert len(asked) <= 1, "GitHub answered, and was asked {} times within 23 hours, at hours {}".format(len(asked), [round(h, 1) for h in asked[:8]])


# ---- inputs, 1

@pytest.fixture(params=[True, False], ids=["with a list of its files", "without one"])
def system_package(world, request): # noqa: F811
	"""The environment sees extra 1.0 in a folder that isn't its own and that this user can't write to, as /usr/lib/python3/dist-packages."""
	python = world.Env(packages=True) # all of campy's list: a new package of it is wanted here
	outside = world.tmp / "usr-lib-python3-dist-packages"
	outside.mkdir()
	folder = world.Wheel("extra", "1.0")
	with zipfile.ZipFile(str(folder / "extra-1.0-py3-none-any.whl")) as z:
		z.extractall(str(outside))
	if not request.param: # Ubuntu's own packages say no files of theirs
		(outside / "extra-1.0.dist-info" / "RECORD").unlink()
	site = run(python, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])").strip()
	with open(os.path.join(site, "system-site.pth"), "w") as f:
		f.write(str(outside) + "\n")
	changed = []
	for where, _, names in os.walk(str(outside), topdown=False):
		for name in names:
			os.chmod(os.path.join(where, name), 0o444)
		os.chmod(where, 0o555)
		changed.append(where)
	world.Wheel("extra", "2.0")
	assert has(python) == "1.0"
	yield python
	for where in changed:
		os.chmod(where, 0o755)


def has(python):
	return run(python, "-P", "-c", "import extra; print(extra.version)").strip()


@NOT_ROOT
def test_a_package_the_environment_only_sees_is_left_alone(world, system_package): # noqa: F811
	world.Release("99.1.0", needs("extra>=2"))
	with pytest.raises(updater.Refused, match="extra 2.0, and it has 1.0"):
		world.Prepare("99.1.0")
	assert world.Runs() == ["clone"] and has(system_package) == "1.0"


@NOT_ROOT
def test_a_new_package_that_would_hide_one_the_environment_only_sees_is_refused(world, system_package): # noqa: F811
	# Another name on the package index, the same name to import
	folder = world.Wheel("extra_fork", "1.0")
	path = str(folder / "extra_fork-1.0-py3-none-any.whl")
	with zipfile.ZipFile(path) as z:
		files = {name.replace("extra_fork.py", "extra.py"): z.read(name) for name in z.namelist()}
	with zipfile.ZipFile(path, "w") as z:
		for name, data in files.items():
			z.writestr(name, data.replace(b"extra_fork.py", b"extra.py"))
	world.Release("99.1.0", needs("extra-fork"))
	with pytest.raises(updater.Refused, match="would get in front of a package it has: extra "):
		world.Prepare("99.1.0")
	assert has(system_package) == "1.0"


# ---- inputs, 3

STARTER = "import subprocess, sys; print(subprocess.Popen(sys.argv[1:], stdout=open('rec.txt', 'wb'), stderr=subprocess.STDOUT, " \
	"stdin=subprocess.DEVNULL, start_new_session=True).pid)"


@pytest.mark.parametrize("options", [["-u"], ["-X", "utf8"], ["-W", "ignore"]], ids=" ".join)
def test_campy_update_is_refused_while_a_recording_runs(world, options, monkeypatch, capfd): # noqa: F811
	python = world.Env(packages=True)
	world.Release("99.1.0")
	(world.tmp / "videos" / "Camera0").mkdir(parents=True)
	write_clip(str(world.tmp / "videos" / "Camera0" / "clip.mp4"), frames=10) # the emulated camera plays it, again and again
	config = world.tmp / "c.yaml"
	config.write_text("numCams: 1\ncameraMake: emu\nvideoFilename: emuclip.mp4\nframeRate: 20\nrecTimeInSec: 600\ngpuID: -1\n"
		"displayFrameRate: 0\npreflight: \"off\"\nvideoFolder: {}\n".format((world.tmp / "videos").as_posix()))
	program = os.path.join(os.path.dirname(python), "campy-acquire" + (".exe" if os.name == "nt" else "")) # which Python runs on Windows too
	pid = int(run(sys.executable, "-c", STARTER, python, *options, program, config, cwd=world.tmp).split()[-1])
	recording = psutil.Process(pid)
	try:
		t0 = time.monotonic()
		while not list((world.tmp / "videos").glob("2*/**/*.mp4")) and recording.is_running() and time.monotonic() - t0 < 60:
			time.sleep(0.2)
		print((world.tmp / "rec.txt").read_text()[-1500:])
		assert list((world.tmp / "videos").glob("2*/**/*.mp4")) and recording.status() != psutil.STATUS_ZOMBIE # it records
		monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.clone))
		monkeypatch.setattr(update, "Newest", lambda: "99.1.0")
		monkeypatch.setattr(updater.sys, "executable", str(python))
		# Only this test's own recording: the other cases' may run on this computer at the same time
		found = update.Running
		def of_this_test():
			pids = [recording.pid] + [p.pid for p in recording.children(recursive=True)]
			return [what for what in found() if any("(pid {})".format(n) in what for n in pids)]
		monkeypatch.setattr(update, "Running", of_this_test)
		asked = []
		def alive():
			return recording.is_running() and recording.status() != psutil.STATUS_ZOMBIE
		def person(text): # who says yes, once campy-update has looked for programs that run, and asks
			asked.append(alive())
			return "y"
		monkeypatch.setattr("builtins.input", person)
		code = update.Update()
		out = "".join(capfd.readouterr())
		print(code, out[-1500:])
		print("the recording ran when it asked:", asked, "and after the update:", alive())
		print((world.tmp / "rec.txt").read_text()[-1500:])
		assert asked == [True] or asked == [] # else the recording had ended by itself
		assert code == 1 and world.Runs() == ["clone"], "C5: campy was switched to {} under a recording that runs (pid {})".format(world.Versions(), pid)
	finally:
		try:
			for p in recording.children(recursive=True) + [recording]:
				p.kill()
		except psutil.Error:
			pass


# ---- inputs, 4

@pytest.mark.parametrize("sessions", [2, 40])
def test_the_rigs_profile_is_tried_however_many_configs_the_folder_has(world, sessions, monkeypatch, capfd): # noqa: F811
	python = str(world.Env(packages=True))
	folder = world.tmp / "sessions"
	folder.mkdir()
	for n in range(sessions): # one config for each animal or day
		(folder / "mouse_{:02d}.yaml".format(n)).write_text("numCams: 1\ncameraMake: emu\n")
	os.makedirs(configurator.ProfileFolder())
	rig = os.path.join(configurator.ProfileFolder(), "rig.yaml")
	with open(rig, "w") as f:
		f.write("numCams: 1\ncameraMake: emu\nchunkLengthInSec: 20\n")
	world.Release("99.1.0", picky) # no longer takes chunkLengthInSec
	assert updater.Takes(python, [rig]) == {rig: None}
	monkeypatch.chdir(folder)
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.clone))
	monkeypatch.setattr(update, "Newest", lambda: "99.1.0")
	monkeypatch.setattr(update, "Running", lambda: [])
	monkeypatch.setattr(updater.sys, "executable", python)
	code = update.Update(yes=True)
	out = "".join(capfd.readouterr())
	print(code, out[-2500:])
	said = updater.Takes(python, [rig])[rig]
	assert said is None or "rig.yaml" in out, "C7: campy-update ended with {} (campy {}), and the rig's profile, accepted before, no longer is, " \
		"with no word of it: {}".format(code, world.Versions(), said)


# ---- inputs, 5

REAL_HOME = os.path.expanduser("~")


def old_python():
	for minor in (10, 9):
		name = "python3.{}".format(minor)
		for path in [shutil.which(name)] + glob.glob(os.path.join(REAL_HOME, ".local/share/uv/python/cpython-3.{}.*/bin/{}".format(minor, name))) + \
				glob.glob(os.path.join(REAL_HOME, "*/envs/*/bin/" + name)):
			if path and subprocess.run([path, "-c", "import venv, ensurepip"], stderr=subprocess.DEVNULL).returncode == 0:
				return path
	return None


def version(python):
	return run(python, "-c", "from importlib.metadata import version; import campy, campy.strictjson; print(version('campy'))", cwd="/").strip()


@pytest.mark.parametrize("why", ["a package's METADATA in Latin-1", "Python 3.10"])
def test_an_environment_that_runs_this_copy_is_updated_or_named(world, why): # noqa: F811
	recording = world.Env()
	if why == "Python 3.10": # campy's own minimum was 3.9 until November 2026: installed then, and git pull since
		base = old_python()
		if base is None:
			pytest.skip("no Python older than 3.11 here")
		folder = world.home / "venvs" / "live"
		run(base, "-m", "venv", folder)
		live = folder / "bin" / "python"
		run(live, "-m", "pip", "install", "-q", "setuptools", "wheel")
		run(live, "-m", "pip", "install", "-q", "--no-deps", "--ignore-requires-python", "--no-build-isolation", "-e", world.clone)
	else:
		live = world.Env("live")
		site = run(live, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])").strip()
		os.makedirs(os.path.join(site, "oldpkg-1.0.dist-info"))
		with open(os.path.join(site, "oldpkg-1.0.dist-info", "METADATA"), "wb") as f:
			f.write("Metadata-Version: 2.1\nName: oldpkg\nVersion: 1.0\nAuthor: J\xfcrgen\n".encode("latin-1"))
	assert version(live) == OLD # campy runs there, from this folder
	world.envs = [recording]
	world.Release("99.1.0")
	job = updater.Prepare(str(world.clone), "99.1.0", others=[str(recording)])
	code, last = world.Run(job)
	assert last["ok"] and version(recording) == "99.1.0"
	what = update.Summary(job)
	print("envs", what["envs"], "notes", what["notes"], "live now says", version(live))
	print(run(live, "-m", "pip", "install", "--no-deps", "-e", world.clone, ok=False)[1][-600:])
	named = any("live" in e["label"] for e in what["envs"]) or any("live" in n for n in what["notes"])
	assert named, "C6: the environment {} runs this copy of campy, and the update neither updated it nor named it".format(live)


# ---- inputs, 6

def test_a_clone_in_a_folder_that_ends_in_brackets(world): # noqa: F811
	python = world.Env()
	there = world.tmp / "campy[rig2]"
	world.clone.rename(there)
	world.clone = there
	run(python, "-m", "pip", "install", "-q", "--no-deps", "-e", ".", cwd=there) # as docs/install.md says
	assert world.Versions() == [OLD]
	world.Release("99.1.0")
	code, last = world.Run(world.Prepare("99.1.0"))
	print(world.out[-2500:])
	assert last["ok"], last["why"]
	assert world.Run(world.Back())[1]["ok"] and world.Versions() == [OLD], world.out


# ---- lifecycle, 1

# In the environment's own pip: the power goes as pip deletes what it had put aside. The update that started it goes too
CUT = """
import os, signal, subprocess, sys
if os.path.exists(os.environ.get("THE_POWER_GOES", "")) and "install" in sys.orig_argv and "-e" in sys.orig_argv:
	def hook(event, args):
		if event == "shutil.rmtree" and os.path.basename(str(args[0])).startswith("~ampy-"):
			for pid in (int(subprocess.run(["ps", "-o", "ppid=", "-p", str(os.getppid())], stdout=subprocess.PIPE).stdout), os.getppid(), os.getpid()):
				os.kill(pid, signal.SIGKILL) # the installer, the work it watches, and pip: the power
	sys.addaudithook(hook)
"""


def site_of(python):
	return run(python, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])").strip()


def listed_first(site, left, new):
	# A folder's order is the file system's own (a hash of the names, on ext4): whether the one left behind comes first
	folder = os.path.join(site, "order")
	os.makedirs(folder)
	for name in (new, left):
		os.makedirs(os.path.join(folder, name))
	first = os.listdir(folder)[0]
	for name in (new, left):
		os.rmdir(os.path.join(folder, name))
	os.rmdir(folder)
	return first == left


def a_version(site, back):
	for n in range(1, 40):
		version = "99.{}.0".format(n)
		left, new = (version, OLD) if back else (OLD, version)
		if listed_first(site, "~ampy-{}.dist-info".format(left), "campy-{}.dist-info".format(new)):
			return version
	pytest.skip("this file system lists campy- before ~ampy- always")


def cut_off_in_pip(world, site, job): # noqa: F811
	flag = world.tmp / "power"
	flag.touch()
	world.patch.setenv("THE_POWER_GOES", str(flag))
	p = subprocess.run(updater.Launch(job), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
	flag.unlink()
	assert p.returncode == -9, p.stdout.decode()[-2000:]
	print("left by the killed pip:", [n for n in os.listdir(site) if "ampy" in n])
	assert any(n.startswith("~ampy-") for n in os.listdir(site))
	stale(*updater.Both(job))
	# The other version is all there, its list of files too: that is a switch that got to its end, and is said to be one
	assert updater.Unfinished(str(world.clone)) is None and updater.Last(str(world.clone))["at"] == job["to"]["version"]
	world.now = job["to"]["folder"]


def prepared(world, back): # noqa: F811
	python = world.Env()
	site = site_of(python)
	version = a_version(site, back)
	with open(os.path.join(site, "the_power_goes.py"), "w") as f:
		f.write(CUT)
	with open(os.path.join(site, "the-power-goes.pth"), "w") as f:
		f.write("import the_power_goes\n")
	world.Release(version)
	return site, version


@POSIX
@pytest.mark.parametrize("back", [False, True], ids=["to the new version", "back"])
def test_versions_can_be_switched_after_a_switch_that_was_cut_off_as_pip_tidied_up(world, back): # noqa: F811
	# What the killed pip leaves, ~ampy-2.14.0.dist-info, is taken for campy's own record by Python, and came first
	site, version = prepared(world, back=back)
	if back:
		assert world.Run(world.Prepare(version))[1]["ok"], world.out
	cut_off_in_pip(world, site, world.Back() if back else world.Prepare(version))
	assert world.Runs() == ["clone" if back else version]
	for folder in ([world.Folder(version), world.clone] if back else [world.clone, world.Folder(version)]):
		code, last = world.Run(world.Prepare(folder=folder))
		assert last["ok"], "C2/C3: no version can be used any more: {}".format(last["why"])
		assert not [n for n in os.listdir(site) if n.startswith("~ampy")]


# ---- lifecycle, 2

def wait_for(test, timeout=120):
	t0 = time.monotonic()
	while not test():
		assert time.monotonic() - t0 < timeout, "waited in vain"
		time.sleep(0.01)


def ways_back():
	# The commands for it in docs/install.md, and in what campy itself says
	with open(os.path.join(REPO, "docs", "install.md"), encoding="utf-8") as f:
		text = f.read()
	found = re.findall(r"^(\S.*--back.*)$", "\n".join(re.findall(r"```\n(.*?)```", text, re.S)), re.M) + re.findall(r"`([^`\n]*--back[^`\n]*)`", text)
	return list(dict.fromkeys(found))


@POSIX
@pytest.mark.alone # it looks for every program of campy's on the computer
def test_a_cut_off_switch_is_taken_back_with_the_command_in_the_guide(world): # noqa: F811
	# The power goes before pip is done: at the worst the environment has no campy at all, and no command of its own
	python = world.Env(packages=True)
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	cut_off(world, job)
	run(python, "-m", "pip", "uninstall", "-q", "-y", "campy")
	env = dict(os.environ, PATH=os.path.dirname(str(python)) + os.pathsep + os.environ["PATH"]) # campy's environment, active
	said, commands = [], ways_back()
	assert commands
	for command in commands:
		r = subprocess.run(command, shell=True, cwd=str(world.home), env=env, input=b"y\n", stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
			timeout=600)
		said.append("{}: exit code {}: {}".format(command, r.returncode, r.stdout.decode()[-300:]))
		if r.returncode == 0:
			break
	assert world.Runs() == ["clone"], "C3: the environment is left without campy, and no way back works:\n" + "\n".join(said)


# ---- lifecycle, 4

UPDATE = """
import os, sys
import psutil
from campy import update
real = update.Running
def of_this_test(): # the other tests' programs may run on this computer at the same time
	return [name for name in real() if any(os.environ["THE_TEST"] in a for a in psutil.Process(int(name.split()[-1][:-1])).cmdline())]
update.Newest, update.Running = lambda: "99.1.0", of_this_test
sys.exit(update.Main(["--yes"]))
"""


def goes_well(test, timeout=120):
	t0 = time.monotonic()
	while not test():
		if time.monotonic() - t0 > timeout:
			return False
		time.sleep(0.02)
	return True


@POSIX
@pytest.mark.parametrize("when", ["as it is prepared", "as it is switched"])
def test_no_recording_starts_during_a_switch_stopped_with_ctrl_z(world, when): # noqa: F811
	import imageio_ffmpeg
	python = world.Env(packages=True)
	slow, there = world.tmp / "slow", world.tmp / "there"
	if when == "as it is prepared":
		script = world.tmp / "smudge.sh" # a slow disk: git waits at docs/film.bin for as long as slow is there
		script.write_text("#!/bin/sh\ntouch '{}'\nwhile [ -e '{}' ]; do sleep 0.1; done\nexec cat\n".format(there, slow))
		script.chmod(0o755)
		run("git", "config", "--global", "filter.slow.smudge", script)
	else: # pip waits as it installs the new version
		with open(os.path.join(site_of(python), "a_slow_disk.py"), "w") as f:
			f.write("import os, sys, time\nif 'install' in sys.orig_argv and '--dry-run' not in sys.orig_argv and '-e' in sys.orig_argv:\n"
				"\topen({!r}, 'w').close()\n\twhile os.path.exists({!r}):\n\t\ttime.sleep(0.1)\n".format(str(there), str(slow)))
		with open(os.path.join(site_of(python), "a-slow-disk.pth"), "w") as f:
			f.write("import a_slow_disk\n")
	def change(folder):
		(folder / "docs").mkdir()
		(folder / "docs" / "film.bin").write_text("film\n")
		with open(str(folder / ".gitattributes"), "a") as f:
			f.write("docs/film.bin filter=slow\n")
	world.Release("99.1.0", change)
	videos = world.tmp / "videos"
	(videos / "Camera1").mkdir(parents=True)
	run(imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=64x48:rate=20", "-t", "60",
		videos / "Camera1" / "clip.mp4")
	config = world.tmp / "c.yaml"
	config.write_text("numCams: 1\ncameraMake: emu\ncameraNames: [Camera1]\nvideoFolder: {}\nvideoFilename: emuclip.mp4\npreflight: \"off\"\n"
		"frameRate: 20\nrecTimeInSec: 40\nframeWidth: 64\nframeHeight: 48\n".format(videos.as_posix()))
	slow.touch()
	with open(str(world.tmp / "out.txt"), "wb") as f:
		# a job of its own in this terminal, as a shell starts it
		p = subprocess.Popen([str(python), "-u", "-c", UPDATE], cwd=str(world.home), stdin=subprocess.DEVNULL, stdout=f, stderr=f,
			process_group=0, env=dict(os.environ, THE_TEST=str(world.tmp)))
	recording = None
	try:
		assert goes_well(there.exists), (world.tmp / "out.txt").read_text()
		os.killpg(p.pid, signal.SIGTSTP) # Ctrl-Z
		time.sleep(1)
		slow.unlink()
		stale(world.clone, world.Folder("99.1.0")) # a minute and a half goes by
		time.sleep(12) # an update that still runs says so again every 5 s
		if p.poll() is not None or updater.Updating():
			return # it went on, or still keeps recordings from starting
		with open(str(world.tmp / "rec.txt"), "wb") as f:
			recording = subprocess.Popen([str(python), os.path.join(os.path.dirname(str(python)), "campy-acquire"), str(config)], cwd=str(world.home), stdin=subprocess.DEVNULL, stdout=f, stderr=f)
		def records():
			return recording.poll() is not None or [n for _, _, names in os.walk(str(videos)) for n in names if n != "clip.mp4" and n.endswith(".mp4")]
		assert goes_well(records)
		time.sleep(2)
		print("campy-acquire:", recording.poll(), (world.tmp / "rec.txt").read_text()[-600:])
		if recording.poll() is not None:
			return # it didn't start
		os.killpg(p.pid, signal.SIGCONT) # fg
		moved = goes_well(lambda: world.Runs() == ["99.1.0"] or p.poll() is not None or recording.poll() is not None, 35)
		during = moved and recording.poll() is None and world.Runs() == ["99.1.0"]
		assert not during, "C5: a recording started during the switch, and campy was then switched to 99.1.0 while it recorded"
	finally:
		for q, sig in ((recording, signal.SIGINT), (p, signal.SIGCONT)):
			if q is not None and q.poll() is None:
				(os.killpg if q is p else os.kill)(q.pid, sig)
		for q in (recording, p):
			if q is not None:
				try:
					q.wait(timeout=120)
				except subprocess.TimeoutExpired:
					q.kill()
		print((world.tmp / "out.txt").read_text()[-800:], file=sys.stdout)


# ---- lifecycle, 5

UPDATE_LI5 = """
import sys
from campy import update
update.Newest = lambda: "99.1.0"
sys.exit(update.Main([]))
"""


@pytest.mark.alone # it looks for every program of campy's on the computer
@POSIX
def test_the_preparation_stops_for_a_recording_started_in_another_terminal(world): # noqa: F811
	python = world.Env(packages=True)
	world.Env("live")
	world.Release("99.1.0")
	script = world.tmp / "campy-acquire"
	script.write_text("import time\nprint('up', flush=True)\ntime.sleep(600)\n")
	p = subprocess.Popen([str(python), "-u", "-c", UPDATE_LI5], cwd=str(world.tmp), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
	pid, after = None, []
	try:
		for line in p.stdout:
			line = line.decode().rstrip()
			print(line)
			if pid is not None:
				after.append(line)
			elif line.startswith("Downloading campy"):
				# in another terminal, not this program's child
				pid = int(run(sys.executable, "-c", "import subprocess, sys; q = subprocess.Popen([sys.executable, sys.argv[1], 'rig.yaml'], "
					"stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True); q.stdout.readline(); print(q.pid)", script).split()[-1])
			if line.startswith("Configs, profiles"): # Go on? comes next
				break
		assert pid is not None, "refused before it began"
	finally:
		p.stdin.close()
		p.wait(timeout=120)
		if pid is not None:
			os.kill(pid, signal.SIGKILL)
	tried = [line for line in after if line.startswith("Trying campy")]
	assert not tried, "C5: beside the recording, it went on for {} steps, the release tried in {} environments among them".format(len(after), len(tried))
