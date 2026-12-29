"""
campy-update (campy/updater.py, campy/update.py) for real: a scratch clone of this copy of campy, a folder that stands in
for github.com/olinesn/campy with newer releases in it, real git and pip, and real environments made for the test. Nothing
here touches the campy under test, its environment or this computer's ~/.campy.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import time
import urllib.error
import urllib.request
import zipfile

import pytest

from campy import manifest, session, update, updater
from test_panel import call, page_functions, run_node
from test_session import emu_session, home # noqa: F401 (home: a fixture)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OLD = manifest.SetupVersion(REPO)
WINDOWS = sys.platform == "win32"
pytestmark = pytest.mark.heavy # each makes an environment and runs pip several times


def stale(clone):
	"""The signs that an update runs, as they are once it has ended without a word (a power cut) a while ago."""
	for mark in updater.Marks(str(clone)):
		said = updater.Read(mark)
		if said:
			updater.Write(mark, dict(said, beat=said["beat"] - 100))
			os.utime(mark, (time.time() - 100, time.time() - 100))


def run(*command, cwd=None, env=None, ok=True, timeout=300):
	r = subprocess.run([str(c) for c in command], cwd=str(cwd) if cwd else None, env=env, stdout=subprocess.PIPE,
		stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=timeout)
	out = r.stdout.decode("utf-8", "replace")
	assert not ok or r.returncode == 0, "{}: {}".format(command, out[-3000:])
	return out if ok else (r.returncode, out)


@pytest.fixture(scope="session")
def wheels(tmp_path_factory):
	"""pip, setuptools and wheel, downloaded once: the tests' whole internet, but for what a test adds to it."""
	folder = tmp_path_factory.mktemp("wheels")
	for name in ("pip", "setuptools", "wheel"):
		for attempt in range(4):
			try:
				with urllib.request.urlopen("https://pypi.org/pypi/{}/json".format(name), timeout=60) as r:
					found, = [u for u in json.load(r)["urls"] if u["packagetype"] == "bdist_wheel"]
				urllib.request.urlretrieve(found["url"], str(folder / found["filename"]))
				break
			except OSError:
				if attempt == 3:
					raise
				time.sleep(5)
	return folder


@pytest.fixture(scope="session")
def source(tmp_path_factory):
	"""A repository with this copy of campy as its first commit, tagged as its version."""
	folder = tmp_path_factory.mktemp("source") / "campy"
	folder.mkdir()
	shutil.copytree(os.path.join(REPO, "campy"), str(folder / "campy"), ignore=shutil.ignore_patterns("__pycache__"))
	shutil.copytree(os.path.join(REPO, "configs"), str(folder / "configs"), ignore=shutil.ignore_patterns("__pycache__"))
	shutil.copy(os.path.join(REPO, "setup.py"), str(folder))
	(folder / ".gitignore").write_text("*.egg-info\n__pycache__\nbuild\n")
	(folder / ".gitattributes").write_text("* -text\n")
	env = dict(os.environ, **WHO)
	run("git", "init", "-q", "-b", "master", folder, env=env)
	run("git", "add", "-A", cwd=folder, env=env)
	run("git", "commit", "-q", "-m", OLD, cwd=folder, env=env)
	run("git", "tag", "v" + OLD, cwd=folder, env=env)
	return folder


WHO = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org",
	"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


class World:
	"""The stand-in for GitHub, a user's clone of it, and their environments."""

	def __init__(self, tmp_path, home, source, wheels, monkeypatch): # noqa: F811
		self.tmp, self.home, self.wheels, self.patch = tmp_path, home, wheels, monkeypatch
		for name, value in WHO.items():
			monkeypatch.setenv(name, value)
		config = tmp_path / "gitconfig"
		monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
		monkeypatch.setenv("PIP_NO_INDEX", "1")
		monkeypatch.setenv("PIP_FIND_LINKS", str(wheels))
		monkeypatch.setenv("PIP_CONFIG_FILE", os.devnull)
		for name in ("PYTHONPATH", "RIG_JOB", updater.OUTER_ENV, "CAMPY_LIVE_PYTHON"): # the last two: this test run's own
			monkeypatch.delenv(name, raising=False)
		self.work, self.github = tmp_path / "work", tmp_path / "github.git"
		run("git", "clone", "-q", source, self.work)
		run("git", "clone", "-q", "--bare", source, self.github)
		run("git", "config", "--global", "url.{}.insteadOf".format(self.github.as_posix()), "https://github.com/olinesn/campy")
		self.clone = tmp_path / "campy"
		run("git", "clone", "-q", "-b", "master", "https://github.com/olinesn/campy", self.clone)
		self.envs = []

	def Git(self, *args):
		return run("git", *args, cwd=self.clone).strip()

	def Env(self, name="recording", packages=False):
		"""
		An environment with campy installed from the clone: with this test run's own packages in sight (as a recording one
		has them all), or none, which is enough for most tests, and saves each look at campy's modules some seconds.
		"""
		folder = self.home / "venvs" / name
		run(sys.executable, "-m", "venv", "--without-pip", folder)
		python = folder / ("Scripts/python.exe" if WINDOWS else "bin/python")
		pip, = self.wheels.glob("pip-*.whl")
		# From the wheel itself, by its name: Windows' pip installs itself only as python -m pip
		run(python, "-m", "pip", "install", "-q", pip, env=dict(os.environ, PYTHONPATH=str(pip)))
		if packages:
			site = run(python, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])").strip()
			with open(os.path.join(site, "the-tests-packages.pth"), "w") as f:
				f.writelines(p + "\n" for p in sys.path if p.endswith(("site-packages", "dist-packages")))
		run(python, "-m", "pip", "install", "-q", "--no-deps", "-e", self.clone)
		self.envs.append(python)
		return python

	def Release(self, version, change=None, branch="master", push=True):
		"""A newer release on GitHub: this campy with that version, and change(folder) done to it."""
		text = (self.work / "setup.py").read_text(encoding="utf-8")
		(self.work / "setup.py").write_text(re.sub(r"version='[^']*'", "version='{}'".format(version), text, count=1), encoding="utf-8")
		if change:
			change(self.work)
		run("git", "add", "-A", cwd=self.work)
		run("git", "commit", "-q", "-m", version, cwd=self.work)
		run("git", "tag", "v" + version, cwd=self.work)
		if push:
			run("git", "push", "-q", self.github, "HEAD:" + branch, "v" + version, cwd=self.work)
		return run("git", "rev-parse", "HEAD", cwd=self.work).strip()

	def Versions(self):
		# -P: not from this folder, where the campy under test may have left its own campy.egg-info (pip install -e .)
		return [run(p, "-P", "-c", "from importlib.metadata import version; print(version('campy'))").strip() for p in self.envs]

	def Prepare(self, version, **more):
		self.said = []
		return updater.Prepare(str(self.clone), version, others=[str(p) for p in self.envs], say=self.said.append, **more)

	def Run(self, job):
		"""The second half, as campy-update runs it: (its exit code, history.json's newest entry)."""
		code, out = run(*updater.Launch(job), ok=False, timeout=600)
		self.out = out
		assert updater.Updating() is None # whatever came of it, campy's programs can start again
		return code, updater.Last()

	def Wheel(self, name, version, folder=None):
		"""A package of the test's own, on the tests' internet."""
		folder = folder or self.tmp / "more-wheels"
		folder.mkdir(exist_ok=True)
		info = "{}-{}.dist-info".format(name, version)
		with zipfile.ZipFile(str(folder / "{}-{}-py3-none-any.whl".format(name, version)), "w") as z:
			z.writestr(name + ".py", "version = {!r}\n".format(version))
			z.writestr(info + "/METADATA", "Metadata-Version: 2.1\nName: {}\nVersion: {}\n".format(name, version))
			z.writestr(info + "/WHEEL", "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
			z.writestr(info + "/RECORD", "".join(p + ",,\n" for p in (name + ".py", info + "/METADATA", info + "/WHEEL", info + "/RECORD")))
		self.patch.setenv("PIP_FIND_LINKS", "{} {}".format(self.wheels, folder))
		return folder


@pytest.fixture
def world(tmp_path, home, source, wheels, monkeypatch): # noqa: F811
	return World(tmp_path, home, source, wheels, monkeypatch)


def needs(line):
	# A change to setup.py: one more package on its list
	def change(folder):
		path = folder / "setup.py"
		text = path.read_text(encoding="utf-8")
		assert text.count("'imageio',") == 1
		path.write_text(text.replace("'imageio',", "'imageio', '{}',".format(line)), encoding="utf-8")
	return change


def broken(folder):
	with open(str(folder / "campy" / "bookmarks.py"), "a") as f:
		f.write("import nothing_like_this\n")


# ------------------------------------------------------------------ the update, and back

def test_an_update_of_both_environments_and_the_way_back_without_internet(world):
	world.Env(packages=True)
	world.Env("live")
	mine = world.clone / "my_camera.yaml"
	mine.write_text("numCams: 1\n") # a user's own file in the clone: not campy's, so in nobody's way
	new = world.Release("99.1.0", lambda folder: (folder / "campy" / "defaults.py").write_text((folder / "campy" / "defaults.py")
		.read_text(encoding="utf-8").replace("CHANGES = [\n", "CHANGES = [\n\tChange(\"codec\", \"99.1.0\", \"h264\", \"hevc\",\n\t\t\"Smaller "
		"videos, \" \"slower to open.\", pr=1),\n"), encoding="utf-8"))
	old = world.Git("rev-parse", "HEAD")
	job = world.Prepare("99.1.0")
	# Nothing changed yet; and what will is said
	assert world.Git("rev-parse", "HEAD") == old and world.Versions() == [OLD, OLD] and world.Git("status", "--porcelain") == "?? my_camera.yaml"
	what = update.Summary(job)
	assert [e["label"] for e in what["envs"]] == ["the environment recording", "the environment live"]
	assert [(d["key"], d["was"], d["now"], d["effect"]) for d in what["defaults"]] == [("codec", "h264", "hevc", "Smaller videos, slower to open.")]
	assert "campy.panel" in job["envs"][0]["works"] and "campy.panel" not in job["envs"][1]["works"] # no numpy there
	code, last = world.Run(job)
	assert code == 0 and last["ok"] and last["at"] == "99.1.0", world.out
	assert world.Git("rev-parse", "HEAD") == new and world.Git("rev-parse", "--abbrev-ref", "HEAD") == "master"
	assert world.Versions() == ["99.1.0", "99.1.0"] and mine.read_text() == "numCams: 1\n"
	# Back, with no GitHub and no package index at all
	shutil.rmtree(str(world.github), onerror=writable)
	world.patch.setenv("PIP_FIND_LINKS", str(world.tmp / "nowhere"))
	assert updater.CanGoBack() == OLD
	code, last = world.Run(updater.Back())
	assert code == 0 and last["ok"] and (last["kind"], last["at"]) == ("back", OLD), world.out
	assert world.Git("rev-parse", "HEAD") == old and world.Versions() == [OLD, OLD]
	assert updater.CanGoBack() is None
	with pytest.raises(updater.Refused, match="no update to take back"):
		updater.Back()


def writable(function, path, error):
	os.chmod(path, 0o700) # git's own files are read-only, which Windows won't delete
	function(path)


def test_the_live_tracking_environment_is_told_from_one_made_with_the_same_python(world):
	# conda hard-links one python.exe into every environment, and venvs link to the python they were made with: by the file
	# alone, the recording environment was the live-tracking one too (a Windows 11 virtual machine with conda, 29 December 2026)
	rec, live = world.Env(), world.Env("live")
	if WINDOWS: # a venv there has a small python.exe of its own: linked, as conda's are
		os.remove(str(live))
		os.link(str(rec), str(live))
	assert os.path.samefile(str(rec), str(live))
	envs, notes = updater.Environments(str(world.clone), live=[str(live)], others=[str(rec)])
	assert sorted(e["label"] for e in envs) == ["the environment recording", "the live-tracking environment, live"] and notes == []


@pytest.mark.parametrize("copy", ["dev", "a tag"])
def test_a_copy_on_another_branch_or_at_a_tag_that_is_simply_older_is_updated(world, copy):
	world.Env()
	if copy == "dev":
		world.Git("checkout", "-q", "-b", "dev")
	else:
		world.Git("checkout", "-q", "v" + OLD)
	new = world.Release("99.1.0")
	code, last = world.Run(world.Prepare("99.1.0"))
	assert code == 0 and last["ok"], world.out
	assert world.Git("rev-parse", "HEAD") == new and world.Git("rev-parse", "--abbrev-ref", "HEAD") == ("dev" if copy == "dev" else "HEAD")


# ------------------------------------------------------------------ what is refused: nothing changes

def own_commit(world):
	(world.clone / "mine.txt").write_text("x")
	world.Git("add", "mine.txt")
	world.Git("commit", "-q", "-m", "mine")


def ahead(world):
	world.Git("fetch", "-q", "origin")
	world.Git("merge", "-q", "--ff-only", "origin/master")
	own_commit(world)


REFUSED = {
	"a changed file": (lambda w: (w.clone / "configs" / "campy_config.yaml").write_text("mine"), "configs/campy_config.yaml"),
	"a commit of its own": (own_commit, "has 1 commit that v99.1.0 doesn't have"),
	"past the release already": (ahead, "already has everything in v99.1.0"),
	"a fork": (lambda w: w.Git("remote", "set-url", "origin", "https://me:secret@github.com/someone/campy.git"),
		"was cloned from https://github.com/someone/campy.git, not from"),
	"a file in the way": (lambda w: (w.clone / "campy" / "newer.py").write_text("mine"), "campy/newer.py"),
	"not a clone": (lambda w: shutil.rmtree(str(w.clone / ".git"), onerror=writable), "isn't a git clone"),
	"no internet": (lambda w: shutil.rmtree(str(w.github), onerror=writable), "could not be downloaded from GitHub"),
	"no package index": (lambda w: w.patch.setenv("PIP_FIND_LINKS", str(w.tmp / "nowhere")), "could not be downloaded, and nothing"),
}


def everything(folder):
	# A folder's files, but for what git and Python keep to themselves
	return {os.path.join(where, name): open(os.path.join(where, name), "rb").read() for where, _, names in os.walk(str(folder))
		for name in names if ".git" + os.sep not in where + os.sep and "__pycache__" not in where}


@pytest.mark.parametrize("name", list(REFUSED))
def test_a_copy_that_cant_simply_move_forward_is_refused_and_left_alone(world, name):
	world.Env()
	world.Release("99.1.0", lambda folder: (folder / "campy" / "newer.py").write_text("# campy's\n"))
	do, said = REFUSED[name]
	do(world)
	before = everything(world.clone)
	with pytest.raises(updater.Refused) as e:
		world.Prepare("99.1.0")
	assert said in str(e.value) and "secret" not in str(e.value)
	assert everything(world.clone) == before and world.Versions() == [OLD]
	assert [n for n in os.listdir(updater.Folder()) if n[0].isdigit()] == [] if os.path.isdir(updater.Folder()) else True


def test_a_tag_that_isnt_on_the_released_branch_or_isnt_its_version_is_refused(world):
	world.Env()
	world.Release("99.1.0", branch="somebodys-branch")
	with pytest.raises(updater.Refused, match="isn't on campy's released branch"):
		world.Prepare("99.1.0")
	run("git", "tag", "v99.2.0", cwd=world.work)
	run("git", "push", "-q", world.github, "HEAD:master", "v99.2.0", cwd=world.work)
	with pytest.raises(updater.Refused, match="says it is version 99.1.0"):
		world.Prepare("99.2.0")


def test_a_release_that_needs_a_newer_python_is_refused_before_anything_changes(world):
	world.Env()
	old = world.Git("rev-parse", "HEAD")
	def newer(folder):
		text = (folder / "setup.py").read_text(encoding="utf-8")
		assert text.count("python_requires='>=3.12'") == 1
		(folder / "setup.py").write_text(text.replace(">=3.12", ">=3.99"), encoding="utf-8")
	world.Release("99.1.0", newer)
	with pytest.raises(updater.Refused, match=r"can't be installed in the environment recording \(Python 3"):
		world.Prepare("99.1.0")
	assert world.Git("rev-parse", "HEAD") == old and world.Versions() == [OLD]


@pytest.mark.parametrize("url, ours", [
	("https://github.com/olinesn/campy", True), ("https://github.com/olinesn/campy.git", True), ("https://GitHub.com/Olinesn/Campy/", True),
	("git@github.com:olinesn/campy.git", True), ("ssh://git@github.com/olinesn/campy.git", True), ("https://me@github.com/olinesn/campy", True),
	("https://github.com/someone/campy", False), ("https://github.com.evil.example/olinesn/campy", False),
	("https://evil.example/github.com/olinesn/campy", False), ("https://evil.example/?github.com/olinesn/campy", False),
	("https://github.com@evil.example/olinesn/campy", False), ("/home/me/campy.bundle", False), ("C:\\campy", False), ("", False),
	("https://github.com/olinesn/campy-tools", False), ("http://github.com/olinesn/campy", False), ("file:///github.com/olinesn/campy", False),
])
def test_only_campys_own_address_is_official(url, ours):
	assert updater.Official(url) is ours


# ------------------------------------------------------------------ what goes wrong, and is put back

def editable_only(folder):
	# pip accepts it, and then can't install it: a pip step that fails after campy's folder has moved
	path = folder / "setup.py"
	path.write_text("import sys\nif 'editable_wheel' in sys.argv:\n\traise SystemExit('error: the made-up failure')\n" +
		path.read_text(encoding="utf-8"), encoding="utf-8")


def picky(folder):
	# A new version that no longer takes a setting
	path = folder / "campy" / "configschema.py"
	text = path.read_text(encoding="utf-8")
	assert "chunkLengthInSec" in text
	path.write_text(text.replace('"chunkLengthInSec"', '"chunkLengthInSeconds"'), encoding="utf-8")


@pytest.mark.parametrize("change, why", [
	(broken, "campy 99.1.0 doesn't work in the environment recording, so nothing was changed. This works now and wouldn't: "
		"campy.bookmarks (ModuleNotFoundError: No module named 'nothing_like_this')"),
	(picky, "doesn't take a config that works now, so nothing was changed. {}: "),
], ids=["a broken module", "a config"])
def test_a_release_that_cant_work_here_is_refused_before_anything_changes(world, change, why):
	world.Env(packages=True)
	config = world.tmp / "rig.yaml"
	config.write_text("numCams: 1\ncameraMake: emu\nchunkLengthInSec: 20\n")
	before = everything(world.clone)
	world.Release("99.1.0", change)
	with pytest.raises(updater.Refused) as e:
		world.Prepare("99.1.0", configs=[str(config)])
	assert why.format(config) in str(e.value) and isinstance(e.value, updater.Unfit)
	assert everything(world.clone) == before and world.Versions() == [OLD]


INSTALLED = "if 'updates' not in __file__.replace(chr(92), '/').split('/'):\n\t" # not when tried from the update's own folder


def broken_once_installed(folder):
	with open(str(folder / "campy" / "bookmarks.py"), "a") as f:
		f.write(INSTALLED + "import nothing_like_this\n")


@pytest.mark.parametrize("change, why", [
	(broken_once_installed, "campy.bookmarks (ModuleNotFoundError: No module named 'nothing_like_this')"),
	(editable_only, "the made-up failure")], ids=["a broken module", "pip"])
def test_a_step_that_fails_takes_everything_back_without_the_internet(world, change, why):
	world.Env()
	world.Env("live")
	old = world.Git("rev-parse", "HEAD")
	world.Release("99.1.0", change)
	job = world.Prepare("99.1.0")
	shutil.rmtree(str(world.github), onerror=writable) # the internet goes once it is under way
	world.patch.setenv("PIP_FIND_LINKS", str(world.tmp / "nowhere"))
	code, last = world.Run(job)
	assert code == 1 and last["ok"] is False and last["sure"] and last["at"] == OLD, world.out
	assert why in last["why"], last["why"]
	assert world.Git("rev-parse", "HEAD") == old and world.Git("status", "--porcelain") == "" and world.Versions() == [OLD, OLD]
	assert updater.CanGoBack() is None # it is back already
	assert "works as before" in world.out and os.path.isfile(last["log"])


@pytest.mark.parametrize("module, in_live", [("panel", False), ("bookmarks", True)], ids=["not used in live", "used in live too"])
def test_a_new_dependency_is_installed_where_it_is_needed(world, module, in_live):
	# campy.panel doesn't import in the live-tracking environment anyway (no numpy in this one); campy.bookmarks does
	rec, live = world.Env(packages=True), world.Env("live")
	world.Wheel("campynewdep", "1.0")
	def change(folder):
		needs("campynewdep")(folder)
		with open(str(folder / "campy" / (module + ".py")), "a") as f:
			f.write("import campynewdep\n")
	world.Release("99.1.0", change)
	job = world.Prepare("99.1.0")
	assert [e["packages"] for e in update.Summary(job)["envs"]] == [["campynewdep 1.0"], ["campynewdep 1.0"] if in_live else []]
	world.patch.setenv("PIP_FIND_LINKS", str(world.tmp / "nowhere")) # downloaded already
	code, last = world.Run(job)
	assert code == 0 and last["ok"], world.out
	assert run(rec, "-c", "import campynewdep; print(campynewdep.version)").strip() == "1.0"
	assert (run(live, "-c", "import campynewdep", ok=False)[0] == 0) is in_live
	# And back: it goes again
	code, last = world.Run(updater.Back())
	assert code == 0 and run(rec, "-c", "import campynewdep", ok=False)[0] != 0, world.out


def test_packages_that_changed_are_put_back_as_they_were(world):
	rec = world.Env(packages=True)
	world.Wheel("campynewdep", "1.0")
	run(rec, "-m", "pip", "install", "-q", "campynewdep==1.0")
	world.Wheel("campynewdep", "2.0")
	world.Wheel("campyother", "1.0")
	def change(folder):
		needs("campynewdep>=2")(folder)
		needs("campyother")(folder)
		broken_once_installed(folder)
	world.Release("99.1.0", change)
	code, last = world.Run(world.Prepare("99.1.0"))
	assert code == 1 and last["sure"] and last["at"] == OLD, world.out
	assert run(rec, "-c", "import campynewdep; print(campynewdep.version)").strip() == "1.0"
	assert run(rec, "-c", "import campyother", ok=False)[0] != 0
	# As they were, for the next update too: one that had been put back was taken for one "installed another way", and the next
	# update refused (a Windows 11 virtual machine, 29 December 2026)
	def mended(folder):
		path = folder / "campy" / "bookmarks.py"
		path.write_text(path.read_text(encoding="utf-8").replace(INSTALLED + "import nothing_like_this\n", ""), encoding="utf-8")
	world.Release("99.2.0", mended)
	code, last = world.Run(world.Prepare("99.2.0"))
	assert code == 0 and last["ok"], world.out
	assert run(rec, "-c", "import campynewdep, campyother; print(campynewdep.version)").strip() == "2.0"
	code, last = world.Run(updater.Back())
	assert code == 0 and last["ok"] and run(rec, "-c", "import campynewdep; print(campynewdep.version)").strip() == "1.0", world.out


def test_a_package_that_cant_be_had_is_refused_before_anything_changes(world):
	world.Env(packages=True)
	old = world.Git("rev-parse", "HEAD")
	world.Release("99.1.0", needs("campy-no-such-package"))
	with pytest.raises(updater.Refused, match="needs other packages in the environment recording"):
		world.Prepare("99.1.0")
	assert world.Git("rev-parse", "HEAD") == old and world.Versions() == [OLD]


def test_an_update_cut_off_half_way_is_said_and_taken_back(world):
	# The computer goes off once campy's folder has moved, before anything is installed
	world.Env()
	old = world.Git("rev-parse", "HEAD")
	new = world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	updater.Launch(job)
	updater.Begin(job, moving=True)
	world.Git("merge", "-q", "--ff-only", new)
	assert updater.Updating() # its file is fresh: a moment later it isn't
	stale(world.clone)
	assert updater.Updating() is None
	ended = update.Ended()
	assert ended["ok"] is None and not ended["sure"] and ended["back"] == OLD
	code, last = world.Run(updater.Back())
	assert code == 0 and last["ok"] and last["at"] == OLD, world.out
	assert world.Git("rev-parse", "HEAD") == old and world.Versions() == [OLD]


@pytest.mark.alone
def test_the_way_back_works_where_the_update_was_cut_off_with_campy_uninstalled(world):
	# pip takes the old campy out before it puts the new one in: cut off between the two, there is no campy-update command
	python = world.Env(packages=True)
	old = world.Git("rev-parse", "HEAD")
	new = world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	updater.Launch(job)
	updater.Begin(job, moving=True)
	world.Git("merge", "-q", "--ff-only", new)
	run(python, "-m", "pip", "uninstall", "-q", "-y", "campy")
	stale(world.clone)
	out = run(python, updater.BackFile(), "--back", "--yes", cwd=world.home, timeout=600) # as docs/install.md says
	assert "Done: campy {}.".format(OLD) in out, out
	assert world.Git("rev-parse", "HEAD") == old and world.Versions() == [OLD]


def test_an_environment_without_pip_is_updated_with_anothers(world):
	# uv makes environments without pip
	rec, bare = world.Env(), world.Env("made-by-uv")
	run(rec, "-m", "pip", "--python", bare, "uninstall", "-q", "-y", "pip")
	world.Release("99.1.0")
	code, last = world.Run(world.Prepare("99.1.0"))
	assert code == 0 and last["ok"] and world.Versions() == ["99.1.0", "99.1.0"], world.out


@pytest.mark.skipif(WINDOWS or not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs a folder its owner can't write to")
def test_an_environment_that_cant_be_written_to_is_named_with_its_command(world):
	world.Env()
	other = world.Env("somebody-elses")
	site = run(other, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])").strip()
	world.Release("99.1.0")
	os.chmod(site, 0o500)
	try:
		job = world.Prepare("99.1.0")
	finally:
		os.chmod(site, 0o700)
	assert [e["label"] for e in job["envs"]] == ["the environment recording"]
	note, = job["notes"]
	assert "somebody-elses can't be updated from here (you can't write to it)" in note
	assert "\"{}\" -m pip install --no-deps -e \"{}\"".format(other, os.path.realpath(str(world.clone))) in note


# ------------------------------------------------------------------ nothing of campy's runs meanwhile

@pytest.mark.parametrize("line, name", [
	(["/env/bin/python", "/env/bin/campy-acquire", "rig.yaml"], "campy-acquire"),
	(["C:\\env\\python.exe", "C:\\env\\Scripts\\campy-acquire.exe", "rig.yaml"], "campy-acquire"),
	(["C:\\env\\Scripts\\campy-live.exe"], "campy-live"),
	(["C:\\env\\python.exe", "\"C:\\env\\Scripts\\campy-live-script.py\""], None), # not how Windows gives it
	(["C:\\env\\python.exe", "C:\\env\\Scripts\\campy-live-script.py"], "campy-live"),
	(["/env/bin/python3.12", "-u", "-W", "ignore", "-m", "campy.live"], "campy.live"), # -W's value isn't the program
	(["/env/bin/python3.12", "-X", "utf8", "/env/bin/campy-acquire", "rig.yaml"], "campy-acquire"),
	(["/env/bin/python3.12", "-X"], None),
	(["/env/bin/python3.12", "-u", "-m", "campy.live", "--model", "none"], "campy.live"),
	(["/env/bin/python", "-m", "campy.session", "panel", "rig.yaml"], "campy.session"),
	(["/env/bin/python", "-m", "pytest", "campy.live"], None),
	(["/env/bin/python", "-c", "campy-acquire"], None),
	(["vim", "campy-acquire"], None), (["/usr/bin/less", "/env/bin/campy-live"], None), (["grep", "campy-live"], None),
	([], None), (None, None), ([""], None),
])
def test_which_programs_are_campys(line, name):
	assert update.Program(line) == name


def test_a_program_of_campys_that_runs_is_found_and_not_this_one(tmp_path):
	script = tmp_path / "campy-acquire" # as pip installs it
	script.write_text("import time\nprint('up', flush=True)\ntime.sleep(120)\n")
	before = update.Running()
	# Started by another program, which has ended: not this test's own child
	starter = "import subprocess, sys; p = subprocess.Popen([sys.executable, sys.argv[1], 'rig.yaml'], stdout=subprocess.PIPE, " \
		"stderr=subprocess.DEVNULL); " \
		"p.stdout.readline(); print(p.pid)"
	pid = int(run(sys.executable, "-c", starter, script).split()[-1])
	import psutil
	try:
		assert "campy-acquire (pid {})".format(pid) in update.Running() and "campy-acquire (pid {})".format(pid) not in before
	finally:
		psutil.Process(pid).kill()


def test_no_recording_starts_during_an_update(home, tmp_path): # noqa: F811
	os.makedirs(updater.Folder())
	updater.Announce(str(tmp_path), "99.1.0")
	with pytest.raises(session.SessionError, match=r"being updated on this computer \(to 99.1.0\)"):
		session.Lock().Take()
	config = tmp_path / "c.yaml"
	config.write_text("numCams: 1\ncameraMake: emu\nvideoFolder: {}\npreflight: \"off\"\n".format((tmp_path / "videos").as_posix()))
	env = dict(os.environ, PYTHONPATH=REPO, HOME=str(home), USERPROFILE=str(home))
	for code in ("import sys; sys.argv = ['campy-acquire', sys.argv[1]]; from campy.campy import Main; Main()",
			"import sys; from campy import live; live.Main(['--model', 'none'])"):
		ended, out = run(sys.executable, "-c", code, config, env=env, ok=False)
		assert ended == 1 and "campy is being updated" in out, out
	assert not (tmp_path / "videos").exists()
	stale(tmp_path) # one that ended without a word stops nobody
	lock = session.Lock().Take()
	lock.Release()


# ------------------------------------------------------------------ campy-update, as it is typed

def test_campy_update_says_what_it_will_do_and_asks_first(world, monkeypatch, capsys):
	world.Env()
	world.Release("99.1.0")
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.clone))
	monkeypatch.setattr(update, "Newest", lambda: "99.1.0")
	monkeypatch.setattr(update, "Running", lambda: [])
	monkeypatch.setattr("builtins.input", lambda text: "n")
	assert update.Update() == 1
	out = capsys.readouterr().out
	assert "campy {} to 99.1.0".format(OLD) in out and "in the environment recording" in out and "Nothing was changed" in out
	assert world.Versions() == [OLD] and updater.Updating() is None
	assert update.Update(yes=True) == 0 and world.Versions() == ["99.1.0"]
	assert update.Update(yes=True) == 0 and "nothing to update" in capsys.readouterr().out
	assert update.Update(yes=True, back=True) == 0 and world.Versions() == [OLD]
	assert update.Load()["skip"] == "99.1.0" # taken back: not said again at once
	monkeypatch.setattr(update, "Running", lambda: ["campy-acquire (pid 5)"])
	assert update.Update(yes=True) == 1
	assert "campy-acquire (pid 5)" in capsys.readouterr().err and world.Versions() == [OLD]


def test_on_windows_the_terminals_process_loads_nothing_that_pip_may_replace(monkeypatch, tmp_path):
	# What campy-update.exe runs: only Python's own modules and campy's files, while a process of its own does the rest
	seen = run(sys.executable, "-c", "import sys; from campy import update; print([m for m in sys.modules if m.split('.')[0] in "
		"('numpy', 'yaml', 'psutil', 'cv2', 'scipy')])", env=dict(os.environ, PYTHONPATH=REPO)).strip()
	assert seen == "[]"
	calls = []
	def call(command, **more):
		calls.append(command)
		if "--hand" in command:
			updater.Write(command[command.index("--hand") + 1], {"command": ["the", "second", "half"]})
		return 7 if command == ["the", "second", "half"] else 0
	monkeypatch.setattr(update.subprocess, "call", call)
	assert update.Apart(["--yes"]) == 7 and calls[0][1:5] == ["-P", "-m", "campy.update", "--yes"] and calls[1] == ["the", "second", "half"]
	monkeypatch.setattr(update.subprocess, "call", lambda command, **more: 1) # said no, or refused
	assert update.Apart([]) == 1


# ------------------------------------------------------------------ the panel's button

def open_panel(world, python, config, *more, env=None):
	"""The panel of the clone's own campy, in its environment: (process, its address)."""
	port = 18900 + os.getpid() % 90 * 10
	log = open(str(world.tmp / "panel.txt"), "ab")
	proc = subprocess.Popen([str(python), "-m", "campy.session", "panel", str(config), "--no-browser", "--port", str(port)] + list(more),
		cwd=str(world.home), env=dict(os.environ, CAMPY_UPDATE_CHECK="", PYTHONUNBUFFERED="1", **(env or {})), stdout=log, stderr=log,
		stdin=subprocess.DEVNULL)
	return proc, address(world, proc)


def address(world, proc=None, timeout=90):
	t0 = time.monotonic()
	while time.monotonic() - t0 < timeout:
		found = updater.Read(str(world.home / ".campy" / "status" / "panel.json"))
		if found:
			return found["url"]
		assert proc is None or proc.poll() is None, (world.tmp / "panel.txt").read_text()
		time.sleep(0.1)
	raise AssertionError("no panel: " + (world.tmp / "panel.txt").read_text())


def until(url, test, timeout=300):
	"""Asks as the page's tab does, once a second or so, through the panel's end and the update's own answers: all it saw."""
	seen, t0 = [], time.monotonic()
	while time.monotonic() - t0 < timeout:
		try:
			status = call(url, "/status.json")[1]
		except OSError:
			status = None # nobody there: between the panel and the update
		if status is not None:
			seen.append(status)
			if test(status):
				return seen
		time.sleep(0.2)
	raise AssertionError("waited in vain; the last: {}".format(json.dumps(seen[-1:])[:3000]))


RIG = textwrap.dedent("""
	# A stand-in for the rig's lock: rig.py run [--no-wait] --log-dir <logs> <owner> <tag> -- <command>
	import os, subprocess, sys
	args, command = sys.argv[1:sys.argv.index("--")], sys.argv[sys.argv.index("--") + 1:]
	with open(os.environ["RIG_SEEN"], "a") as f:
		f.write(" ".join(a for a in args if a.startswith(("run", "--no-wait", "campy-update", "panel"))) + "\\n")
	if "--no-wait" in args and os.environ.get("RIG_SAYS_NO"):
		sys.exit(3)
	sys.exit(subprocess.call(command, env=dict(os.environ, RIG_JOB="job-1")))
	""")


@pytest.mark.alone # an update waits for every program of campy's on the computer: the other tests' too
@pytest.mark.parametrize("rig", ["", "a rig's lock", "a rig's lock that refuses"])
def test_the_panels_button_updates_and_opens_the_panel_again(world, rig):
	python = world.Env(packages=True)
	world.Release("99.1.0")
	(world.tmp / "rig.py").write_text(RIG)
	env = {"RIG_SEEN": str(world.tmp / "rig-seen.txt"), "RIG_SAYS_NO": "1" if "refuses" in rig else ""}
	config = world.tmp / "rig.yaml"
	config.write_text("numCams: 1\ncameraMake: emu\ncameraNames: [Camera1]\nvideoFolder: ./videos\nvideoFilename: a.mp4\nframeRate: 20\n"
		"recTimeInSec: 5\nframeWidth: 64\nframeHeight: 48\n" + ("panel: {{rig_lock: '{}'}}\n".format((world.tmp / "rig.py").as_posix()) if rig else ""))
	update.Save(latest="99.1.0", checked=time.time(), tried=time.time()) # what GitHub said today
	proc, url = open_panel(world, python, config, env=env)
	try:
		assert call(url, "/status.json")[1]["update"]["latest"] == "99.1.0"
		assert call(url, "/update-now", {})[0] == 409 # nothing prepared
		assert call(url, "/update", {"version": "1.0", "url": "https://evil.example"}) == (200, {"ok": True}) # what it sends isn't read
		status = until(url, lambda s: (s["update_page"] or {}).get("state") in ("ready", "refused"))[-1]
		assert status["update_page"]["state"] == "ready" and status["update_page"]["to"] == "99.1.0", status["update_page"]
		assert world.Versions() == [OLD] and status["state"] == "ready"
		assert call(url, "/update-now", {}) == (200, {"ok": True})
		seen = until(url, lambda s: s.get("updated")) # the same address and key all along
		steps = [s["updating"]["steps"] for s in seen if "updating" in s]
		assert steps and steps[-1][-1]["text"] == "Open the panel again", seen[-3:]
		status, did = seen[-1], "refuses" not in rig
		assert status["updated"]["ok"] is did and status["state"] == "ready"
		assert status["version"]["text"].startswith("v99.1.0" if did else "v" + OLD) and world.Versions() == ["99.1.0" if did else OLD]
		if rig:
			lines = (world.tmp / "rig-seen.txt").read_text().splitlines()
			assert [line.split()[:2] for line in lines][0][0] == "run" and "--no-wait" in lines[1] and "campy-update" in lines[1]
			assert len(lines) == 3 and "panel" in lines[2] # the panel's own job again, after the update's
		if not did:
			assert "lock didn't let the update run" in status["updated"]["why"] and status["updated"]["back"] is None
			return
		# And back, from the page
		assert status["updated"]["back"] == OLD
		assert call(url, "/update-back", {}) == (200, {"ok": True})
		status = until(url, lambda s: (s.get("updated") or {}).get("kind") == "back")[-1]
		assert status["updated"]["ok"] and world.Versions() == [OLD]
		assert call(url, "/update-seen", {}) == (200, {"ok": True}) and call(url, "/status.json")[1]["updated"] is None
	finally:
		close(world, url, proc)


def close(world, url, proc):
	try:
		until(url, lambda s: "state" in s, timeout=60)
		call(url, "/close", {})
	except (AssertionError, OSError):
		pass
	found = updater.Read(str(world.home / ".campy" / "status" / "panel.json")) # after an update, not this test's child
	if found and found["pid"] != proc.pid: # its own child is waited for below: ended, it is still there until then
		updater.Gone(found["pid"], timeout=30)
	if proc.poll() is None:
		try:
			proc.wait(timeout=20)
		except subprocess.TimeoutExpired:
			proc.kill()


@pytest.mark.alone
def test_a_recordings_start_stops_an_update_being_prepared_and_cancel_does_too(world):
	python = world.Env(packages=True)
	world.Release("99.1.0")
	config, clips = emu_session(world.tmp, world.home, 120) # a recording that goes on until it is stopped
	update.Save(latest="99.1.0", checked=time.time(), tried=time.time())
	proc, url = open_panel(world, python, config)
	try:
		assert call(url, "/update", {}) == (200, {"ok": True}) and call(url, "/status.json")[1]["update_page"]["state"] == "preparing"
		assert call(url, "/update-cancel", {}) == (200, {"ok": True}) and call(url, "/status.json")[1]["update_page"] is None
		assert call(url, "/update", {}) == (200, {"ok": True})
		assert call(url, "/start", {}) == (200, {"ok": True})
		assert call(url, "/status.json")[1]["update_page"] is None
		code, said = call(url, "/update", {})
		assert code == 409 and "A recording is running" in said["error"]
		code, said = call(url, "/update-now", {})
		assert code == 409 and "A recording is running" in said["error"]
		until(url, lambda s: s["state"] == "recording")
		assert call(url, "/update", {})[0] == 409 and call(url, "/stop", {}) == (200, {"ok": True})
		until(url, lambda s: s["state"] == "ready")
		assert world.Versions() == [OLD]
	finally:
		close(world, url, proc)


def test_only_windows_waits_for_the_panels_end(monkeypatch):
	# On Linux and macOS the update takes the panel's place, as the same process: told to wait for the panel's end, it
	# waited a minute for its own (29 December 2026)
	did = []
	monkeypatch.setattr(updater.os, "execv", lambda path, command: did.append(command))
	monkeypatch.setattr(updater.subprocess, "Popen", lambda command, **more: did.append(command))
	monkeypatch.setattr(updater.subprocess, "CREATE_NEW_CONSOLE", 16, raising=False)
	for platform, after in (("linux", []), ("darwin", []), ("win32", ["--after", str(os.getpid())])):
		monkeypatch.setattr(updater.sys, "platform", platform)
		updater.HandOver(["python", "updater.py", "job.json"])
		assert did.pop() == ["python", "updater.py", "job.json"] + after
	looks = []
	monkeypatch.setattr(updater.children, "Alive", lambda pid: looks.append(pid) or len(looks) < 3)
	monkeypatch.setattr(updater.time, "sleep", lambda s: None)
	updater.Gone(4321)
	assert looks == [4321] * 3


@pytest.mark.skipif(not WINDOWS, reason="Windows locks a running program's file")
def test_a_program_that_runs_is_put_aside_for_pip(tmp_path):
	# campy-update.exe waits for the update that replaces it: pip failed on it, and so did the way back (29 December 2026)
	running, idle = tmp_path / "campy-update.exe", tmp_path / "campy-live.exe"
	for path in (running, idle):
		shutil.copy(os.path.join(os.environ["SystemRoot"], "System32", "PING.EXE"), str(path))
	other = tmp_path / "python.exe"
	other.write_bytes(b"x")
	proc = subprocess.Popen([str(running), "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL)
	try:
		updater.Aside(str(tmp_path))
		assert not running.exists() and idle.exists() and other.exists()
		old, = tmp_path.glob("campy-update.exe.old-*")
		running.write_bytes(b"pip's new one")
		updater.Aside(str(tmp_path)) # the old one still runs: left
		assert old.exists() and running.read_bytes() == b"pip's new one"
	finally:
		proc.kill()
		proc.wait()
	updater.Aside(str(tmp_path))
	assert not old.exists() and running.exists()


def test_the_update_answers_only_the_panels_page(tmp_path):
	path = tmp_path / "status.json"
	updater.Write(str(path), {"to": "99.1.0", "steps": [{"text": "x", "state": "now"}]})
	page = updater.Page(18890, "the-key", str(path))
	try:
		def ask(where, **headers):
			request = urllib.request.Request("http://127.0.0.1:18890" + where, headers={k.replace("_", "-"): v for k, v in headers.items()})
			try:
				with urllib.request.urlopen(request, timeout=10) as r:
					return r.status, r.read().decode()
			except urllib.error.HTTPError as e:
				return e.code, e.read().decode()
		code, said = ask("/status.json?t=the-key")
		assert code == 200 and json.loads(said)["updating"]["steps"][0]["state"] == "now"
		assert ask("/?t=the-key")[0] == 200 and "campy is being updated" in ask("/?t=the-key")[1]
		assert ask("/status.json")[0] == ask("/status.json?t=other")[0] == ask("/status.json?t=%C3%A9")[0] == 403
		assert ask("/status.json?t=the-key", Host="evil.example")[0] == 403
		assert ask("/status.json?t=the-key", Origin="https://evil.example")[0] == 403
		assert call("http://127.0.0.1:18890/?t=the-key", "/start", {})[0] == 409 # it takes no orders
	finally:
		page.Close()


def test_an_open_tab_goes_through_the_update_with_the_panel():
	# The panel says it closes; nobody answers; the update does; nobody; then the panel again, as before (it went back): the
	# page afresh, and never "The panel is closed" on the way. An update that never answers again: said after three minutes
	from test_panel_tabs import page_tick
	got = page_tick(r"""
const said = [], real = Date.now; let at = real();
Date.now = () => at;
gone = title => { if(title) said.push(title); };
globalThis.renderUpdating = U => said.push("update " + U.to);
const v = {version: {text: "v2.15.0"}}, step = async a => { answer = a; at += 1000; await tick(); };
await step(v);
await step({...v, update_page: {state: "closing"}});
await step("down"); await step("down");
await step({updating: {to: "2.16.0"}}); await step({updating: {to: "2.16.0"}});
await step("down");
const quiet = said.slice(), early = reloads;
await step(v);
const back = reloads;
TAB.shows = null; at += 200000; await step("down"); // much later, with nobody there
console.log(JSON.stringify([quiet, early, back, said.slice(quiet.length)]));
""")
	assert got == [["update 2.16.0", "update 2.16.0"], 0, 1, ["The panel is closed"]]


def test_what_the_page_says_of_an_update():
	script, fns = page_functions("esc", "tag", "updText")
	cases = {
		"ready": [{"state": "ready", "from": "2.15.0", "to": "2.16.0", "defaults": [{"key": "codec", "was": "h264", "now": "<b>hevc", "effect": "Smaller."}],
			"envs": [{"label": "the environment campy", "packages": ["aravis-cameras 0.1.5"]}], "notes": ["x can't be updated"]}, None],
		"no defaults": [{"state": "ready", "from": "2.15.0", "to": "2.16.0", "defaults": [], "envs": [], "notes": []}, None],
		"unread": [{"state": "ready", "from": "2.15.0", "to": "2.16.0", "defaults": None, "envs": [], "notes": []}, None],
		"refused": [{"state": "refused", "to": "2.16.0", "text": "a <file> was changed"}, None],
		"unfit": [{"state": "refused", "to": "2.16.0", "text": "x", "unfit": True}, None],
		"done": [None, {"kind": "update", "ok": True, "from": "2.15.0", "to": "2.16.0", "at": "2.16.0", "log": "l"}],
		"failed": [None, {"kind": "update", "ok": False, "sure": True, "from": "2.15.0", "to": "2.16.0", "at": "2.15.0", "why": "pip", "log": "l"}],
		"cut off": [None, {"kind": "update", "ok": None, "sure": False, "from": "2.15.0", "to": "2.16.0", "at": None, "why": "w", "back": "2.15.0", "log": "l"}],
		"back": [None, {"kind": "back", "ok": True, "from": "2.16.0", "to": "2.15.0", "at": "2.15.0", "log": "l"}],
	}
	out = run_node(fns + "\nconst out = {}; for(const [k, v] of Object.entries(" + json.dumps(cases) + ")) out[k] = updText(v[0], v[1]); console.log(JSON.stringify(out));")
	title, body = out["ready"]
	assert title == "Update campy from 2.15.0 to 2.16.0" and "h264, now &lt;b&gt;hevc" in body and "with aravis-cameras 0.1.5" in body and "x can't" in body
	assert "Your recordings are made as before" in out["no defaults"][1] and "could not be read" in out["unread"][1]
	assert "a &lt;file&gt; was changed" in out["refused"][1] and "by hand" not in out["refused"][1]
	assert "don't update by hand" in out["unfit"][1] and "a config of yours" in out["unfit"][1]
	assert out["done"][0] == "campy is updated to 2.16.0" and out["back"][0] == "campy is back at 2.15.0"
	assert out["failed"][0] == "campy was not updated: it is still 2.15.0"
	assert out["cut off"][0] == "The update to 2.16.0 didn't finish" and "Go back to 2.15.0 before you record" in out["cut off"][1]
