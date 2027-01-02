"""
campy-update (campy/updater.py, campy/update.py) for real: a scratch clone of this copy of campy, a folder that stands in
for github.com/olinesn/campy with newer releases in it, real git and pip, and real environments made for the test. Nothing
here touches the campy under test, its environment or this computer's ~/.campy. Every step of every test also checks that the
clone, the user's own campy folder, is byte for byte what it was (World.Untouched).
"""

import contextlib
import json
import os
import re
import shlex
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


def stale(*folders):
	"""The signs that a switch runs, as they are once it has ended without a word (a power cut) a while ago."""
	for mark in updater.MarksOf([str(folder) for folder in folders]):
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
	for name in os.listdir(REPO): # setup.py, and all that goes into campy's record with it: LICENSE, README.md
		if os.path.isfile(os.path.join(REPO, name)) and not name.startswith("."):
			shutil.copy(os.path.join(REPO, name), str(folder))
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
		monkeypatch.setenv("CAMPY_DESKTOP", str(home / "Desktop")) # there is none, unless a test makes it
		self.envs, self.now = [], None # now: the folder in use, once it isn't the clone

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

	def Folder(self, version):
		"""The folder that a version is installed in, beside the clone."""
		return self.tmp / (self.clone.name + "-versions") / version

	def Runs(self):
		"""The folder that each environment's campy runs from: "clone", or a version's name."""
		out = []
		for p in self.envs:
			folder = updater.Runs(run(p, "-P", "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])").strip())
			out.append("clone" if folder and os.path.samefile(folder, self.clone) else folder and os.path.basename(folder))
		return out

	def Mine(self):
		"""All of the clone that is its user's: every file, and where git is."""
		return {k: v for k, v in everything(self.clone).items() if "campy.egg-info" not in k}, run("git", "for-each-ref", cwd=self.clone,
			ok=False), run("git", "status", "--porcelain", "--branch", cwd=self.clone, ok=False)

	@contextlib.contextmanager
	def Untouched(self):
		before = self.Mine()
		yield
		assert self.Mine() == before, "the user's own campy folder was changed"

	def Prepare(self, version=None, folder=None, **more):
		self.said = []
		with self.Untouched():
			return updater.Prepare(str(self.now or self.clone), version, folder=folder and str(folder), others=[str(p) for p in self.envs],
				say=self.said.append, **more)

	def Back(self, **more):
		"""Prepared: the clone's own campy again."""
		return self.Prepare(folder=self.clone, **more)

	def Run(self, job, **more):
		"""The second half, as campy-update runs it: (its exit code, history.json's newest entry)."""
		with self.Untouched():
			code, out = run(*updater.Launch(job, **more), ok=False, timeout=600)
		self.out = out
		assert updater.Updating() is None # whatever came of it, campy's programs can start again
		last = updater.Last(str(self.clone))
		if last["ok"]:
			self.now = updater.Goal(job)["folder"]
		return code, last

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


# ------------------------------------------------------------------ a new version beside the old one, and back

def test_a_real_install_of_this_campy_counts_as_whole(world):
	# With all that setup.py's folder really holds: a licence goes into a folder of its own in the record, which for an evening
	# made every switch on a real computer fail its check, and none here (30 December 2026)
	python = world.Env()
	site = run(python, "-P", "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])").strip()
	record, = updater.Records(site)
	assert any(name.startswith("LICENSE") for name in os.listdir(REPO)) and any(os.path.isdir(os.path.join(record, name)) for name in os.listdir(record))
	assert updater.Orphans(site) == [] and world.Runs() == ["clone"]


def test_a_new_version_is_installed_beside_the_old_one_and_used_and_the_old_one_again_without_internet(world):
	world.Env(packages=True)
	world.Env("live")
	(world.clone / "my_camera.yaml").write_text("numCams: 1\n") # a user's own file there
	new = world.Release("99.1.0", lambda folder: (folder / "campy" / "defaults.py").write_text((folder / "campy" / "defaults.py")
		.read_text(encoding="utf-8").replace("CHANGES = [\n", "CHANGES = [\n\tChange(\"codec\", \"99.1.0\", \"h264\", \"hevc\",\n\t\t\"Smaller "
		"videos, \" \"slower to open.\", pr=1),\n"), encoding="utf-8"))
	job = world.Prepare("99.1.0")
	# It is here, whole, and nothing runs it yet; and what using it will change is said
	there = world.Folder("99.1.0")
	assert run("git", "rev-parse", "HEAD", cwd=there).strip() == new and run("git", "status", "--porcelain", cwd=there) == ""
	assert world.Runs() == ["clone", "clone"] and world.Versions() == [OLD, OLD]
	assert [(v["version"], v["now"]) for v in updater.Versions(str(world.clone))] == [("99.1.0", False), (OLD, True)]
	what = update.Summary(job)
	assert what["kind"] == "update" and [e["label"] for e in what["envs"]] == ["the environment recording", "the environment live"]
	assert [(d["key"], d["was"], d["now"], d["effect"]) for d in what["defaults"]] == [("codec", "h264", "hevc", "Smaller videos, slower to open.")]
	assert "campy.panel" in job["envs"][0]["works"] and "campy.panel" not in job["envs"][1]["works"] # no numpy there
	code, last = world.Run(job)
	assert code == 0 and last["ok"] and last["at"] == "99.1.0" and last["lost"] == [], world.out
	assert world.Runs() == ["99.1.0", "99.1.0"] and world.Versions() == ["99.1.0", "99.1.0"]
	assert "campy {} is still here".format(OLD) in world.out
	# A git pull there by hand is an ordinary one, from GitHub
	assert run("git", "rev-parse", "--abbrev-ref", "HEAD", "HEAD@{upstream}", cwd=there).split() == ["master", "origin/master"]
	assert run("git", "config", "remote.origin.url", cwd=there).strip() == "https://github.com/olinesn/campy"
	# Back, with no GitHub and no package index at all
	shutil.rmtree(str(world.github), onerror=writable)
	world.patch.setenv("PIP_FIND_LINKS", str(world.tmp / "nowhere"))
	before = updater.Before(world.now)
	assert before["version"] == OLD and updater.Same(before["folder"], world.clone)
	job = world.Prepare(folder=before["folder"])
	assert job["kind"] == "back" and [(d["key"], d["was"], d["now"]) for d in job["defaults"]] == [("codec", "hevc", "h264")]
	code, last = world.Run(job)
	assert code == 0 and last["ok"] and (last["kind"], last["at"]) == ("back", OLD), world.out
	assert world.Runs() == ["clone", "clone"] and world.Versions() == [OLD, OLD]
	# And the new one once more: it is still here, so that needs no internet either
	assert updater.Before(str(world.clone)) ["version"] == "99.1.0"
	code, last = world.Run(world.Prepare("99.1.0"))
	assert code == 0 and last["ok"] and world.Runs() == ["99.1.0", "99.1.0"], world.out


def test_three_versions_side_by_side_and_any_of_them_used(world):
	world.Env()
	for version in ("99.1.0", "99.2.0"):
		world.Release(version)
		assert world.Run(world.Prepare(version))[1]["ok"], world.out
	assert [(v["version"], v["now"]) for v in updater.Versions(world.now)] == [("99.2.0", True), ("99.1.0", False), (OLD, False)]
	assert updater.Where(world.now) == updater.Where(str(world.clone)) # beside each other, not one inside the next
	for folder, runs in ((world.clone, "clone"), (world.Folder("99.2.0"), "99.2.0"), (world.Folder("99.1.0"), "99.1.0")):
		assert world.Run(world.Prepare(folder=folder))[1]["ok"] and world.Runs() == [runs], world.out
	with pytest.raises(updater.Refused, match="99.1.0 is the one in use"):
		world.Prepare(folder=world.Folder("99.1.0"))
	shutil.rmtree(str(world.Folder("99.2.0")), onerror=writable) # as READ ME.txt there says one may
	assert [v["version"] for v in updater.Versions(world.now)] == ["99.1.0", OLD]
	assert str(world.clone) in (world.Folder("READ ME.txt")).read_text()
	with pytest.raises(updater.Refused, match="no campy in"):
		world.Prepare(folder=world.Folder("99.2.0"))


def test_an_environment_that_runs_another_of_the_versions_is_left_as_it_is_and_named(world):
	# "multiple versions installed side by side": one environment for trying the new one, say
	_, trying = world.Env(), world.Env("trying")
	world.Release("99.1.0")
	world.Prepare("99.1.0")
	run(trying, "-m", "pip", "install", "-q", "--no-deps", "-e", world.Folder("99.1.0"))
	world.Release("99.2.0")
	job = world.Prepare("99.2.0")
	assert [e["label"] for e in job["envs"]] == ["the environment recording"]
	assert job["notes"] == ["the environment trying runs another version, campy 99.1.0: left as it is."]
	assert world.Run(job)[1]["ok"] and world.Runs() == ["99.2.0", "99.1.0"]


def test_a_preparation_that_was_stopped_leaves_nothing_that_counts(world):
	# Cancel, or a recording's Start, ends it at any moment: what it had begun isn't a version, and goes with a later one
	world.Env()
	world.Release("99.1.0")
	begun = [world.Folder("99.1.0" + updater.PART + "-0a0a0a0a"), world.Folder("99.1.0" + updater.PART + "-0b0b0b0b")]
	for folder in begun:
		shutil.copytree(str(world.clone), str(folder))
	os.utime(str(begun[0]), (time.time() - 2 * updater.STALE_S,) * 2)
	updater.Write(str(world.Folder("versions.json")), {"first": str(world.clone)})
	assert [v["version"] for v in updater.Versions(str(world.clone))] == [OLD]
	assert world.Run(world.Prepare("99.1.0"))[1]["ok"]
	assert not begun[0].exists() and begun[1].exists() # another preparation may be at it now


@pytest.mark.parametrize("what", ["a changed file", "another version there", "not campy"])
def test_a_folder_of_that_name_that_isnt_the_release_is_refused_and_left(world, what):
	world.Env()
	world.Release("99.1.0")
	there = world.Folder("99.1.0")
	if what == "not campy":
		there.mkdir(parents=True)
	else:
		world.Prepare("99.1.0")
		if what == "a changed file":
			(there / "campy" / "bookmarks.py").write_text("mine")
		else:
			run("git", "checkout", "-q", "HEAD~1", cwd=there)
	before = everything(there)
	with pytest.raises(updater.Refused, match="is there already, and isn't campy 99.1.0 as it was released"):
		world.Prepare("99.1.0")
	assert everything(there) == before and world.Runs() == ["clone"]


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
	assert sorted(e["label"] for e in envs) == ["the environment recording", "the live-tracking environment, live"] and updater.Said(notes, None) == []


@pytest.mark.parametrize("copy", ["dev", "a tag"])
def test_a_copy_on_another_branch_or_at_a_tag_that_is_simply_older_gets_the_release(world, copy):
	world.Env()
	if copy == "dev":
		world.Git("checkout", "-q", "-b", "dev")
	else:
		world.Git("checkout", "-q", "v" + OLD)
	world.Git("branch", "my-own")
	run("git", "tag", "v99.1.0", cwd=world.clone) # a tag of the user's own with the release's name: not taken for it
	new = world.Release("99.1.0")
	code, last = world.Run(world.Prepare("99.1.0"))
	assert code == 0 and last["ok"], world.out
	there = world.Folder("99.1.0")
	assert run("git", "rev-parse", "HEAD", cwd=there).strip() == new
	assert run("git", "for-each-ref", "--format=%(refname)", cwd=there).split() == ["refs/heads/master", "refs/remotes/origin/master", "refs/tags/v99.1.0"]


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
	"no room beside it": (lambda w: w.Folder("99.1.0").parent.write_text("a file"), "that can't be made"),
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
	before, there = everything(world.clone), updater.About(str(world.clone))["version"]
	with pytest.raises(updater.Refused) as e:
		world.Prepare("99.1.0")
	assert said in str(e.value) and "secret" not in str(e.value)
	assert everything(world.clone) == before and world.Versions() == [OLD]
	assert [v["version"] for v in updater.Versions(str(world.clone))] == (["99.1.0", OLD] if name == "no package index" else [there])
	assert not list(world.tmp.glob("*-versions/*" + updater.PART + "*"))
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
	with pytest.raises(updater.Refused, match="can't be installed"): # nor from the list of what is here
		world.Prepare(folder=world.Folder("99.1.0"))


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

def editable_only(folder, when=""):
	# pip accepts it, and then can't install it
	path = folder / "setup.py"
	path.write_text("import os, sys\nif 'editable_wheel' in sys.argv" + when + ":\n\traise SystemExit('error: the made-up failure')\n" +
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


# Not when it is tried, from its folder in front of everything, but once it is installed
INSTALLED = "import os, sys\nif os.path.dirname(os.path.dirname(os.path.abspath(__file__))) != sys.path[0]:\n\t"


def broken_once_installed(folder):
	with open(str(folder / "campy" / "bookmarks.py"), "a") as f:
		f.write(INSTALLED + "import nothing_like_this\n")


def editable_later(folder): # only once it has been tried: a pip step that fails as it is switched
	editable_only(folder, " and os.path.exists('../it-fails-now')")


@pytest.mark.parametrize("change, why", [
	(broken_once_installed, "campy.bookmarks (ModuleNotFoundError: No module named 'nothing_like_this')"),
	(editable_later, "the made-up failure")], ids=["a broken module", "pip"])
def test_a_step_that_fails_takes_everything_back_without_the_internet(world, change, why):
	world.Env()
	world.Env("live")
	world.Release("99.1.0", change)
	job = world.Prepare("99.1.0")
	world.Folder("it-fails-now").touch()
	shutil.rmtree(str(world.github), onerror=writable) # the internet goes once it is under way
	world.patch.setenv("PIP_FIND_LINKS", str(world.tmp / "nowhere"))
	code, last = world.Run(job)
	assert code == 1 and last["ok"] is False and last["sure"] and last["at"] == OLD, world.out
	assert why in last["why"], last["why"]
	assert world.Runs() == ["clone", "clone"] and world.Versions() == [OLD, OLD]
	assert updater.Before(str(world.clone)) is None and updater.Unfinished(str(world.clone)) is None # it is back already
	assert "works as before" in world.out and last["checked"] and os.path.isfile(last["log"])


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
	# And back: it stays, and is in nobody's way
	code, last = world.Run(world.Back())
	assert code == 0 and last["ok"] and run(rec, "-c", "import campynewdep; print(campynewdep.version)").strip() == "1.0", world.out


def test_a_package_that_is_there_is_never_replaced(world):
	# The owner, 29 December 2026: add a missing package, never replace one. What to type is said, and works
	rec = world.Env(packages=True)
	world.Wheel("campynewdep", "1.0")
	run(rec, "-m", "pip", "install", "-q", "campynewdep==1.0")
	world.Wheel("campynewdep", "2.0")
	world.Release("99.1.0", needs("campynewdep>=2"))
	with pytest.raises(updater.Refused) as e:
		world.Prepare("99.1.0")
	said = str(e.value)
	assert "campynewdep 2.0, and it has 1.0" in said and "never replaces a package of yours" in said
	assert run(rec, "-c", "import campynewdep; print(campynewdep.version)").strip() == "1.0" and world.Runs() == ["clone"]
	command = re.search(r"type  (\".+?\" -m pip install -e \".+?\")  yourself", said).group(1)
	run(*[a or b for a, b in re.findall(r'"([^"]+)"|(\S+)', command)])
	assert world.Runs() == ["99.1.0"] and run(rec, "-c", "import campynewdep; print(campynewdep.version)").strip() == "2.0"
	# One that is new enough is left as it is
	world.now = str(world.Folder("99.1.0"))
	world.Release("99.2.0", lambda folder: (folder / "setup.py").write_text((folder / "setup.py").read_text(encoding="utf-8").replace(
		"campynewdep>=2", "campynewdep>=1.5"), encoding="utf-8"))
	job = world.Prepare("99.2.0")
	assert job["envs"][0]["adds"]["packages"] == {} and world.Run(job)[1]["ok"], world.out


def test_a_package_that_cant_be_had_is_refused_before_anything_changes(world):
	world.Env(packages=True)
	old = world.Git("rev-parse", "HEAD")
	world.Release("99.1.0", needs("campy-no-such-package"))
	with pytest.raises(updater.Refused, match="needs other packages in the environment recording"):
		world.Prepare("99.1.0")
	assert world.Git("rev-parse", "HEAD") == old and world.Versions() == [OLD]


def cut_off(world, job, *done):
	"""The computer goes off once a switch has begun: these environments have the new version, the others the old one."""
	updater.Launch(job)
	updater.Begin(job)
	for python in done:
		run(python, "-m", "pip", "install", "-q", "--no-deps", "-e", job["to"]["folder"])
	assert updater.Updating() # its sign is fresh: a moment later it isn't
	stale(*updater.Both(job))
	assert updater.Updating() is None


@pytest.mark.parametrize("then", ["back", "on"])
def test_a_switch_cut_off_half_way_is_said_and_finished_either_way(world, then, monkeypatch):
	first, _ = world.Env(), world.Env("live")
	world.Release("99.1.0")
	cut_off(world, world.Prepare("99.1.0"), first)
	assert world.Runs() == ["99.1.0", "clone"]
	for root in (world.clone, world.Folder("99.1.0")): # whichever of the two the panel runs from now
		monkeypatch.setattr(manifest, "CampyRoot", lambda: str(root))
		ended = update.Ended()
		assert ended["ok"] is None and not ended["sure"] and ended["back"]["version"] == OLD and "--use " + OLD in update.Halfway()
	world.now = str(world.Folder("99.1.0"))
	code, last = world.Run(world.Back() if then == "back" else world.Prepare(folder=world.now))
	assert code == 0 and last["ok"] and last["at"] == (OLD if then == "back" else "99.1.0"), world.out
	assert world.Runs() == (["clone"] * 2 if then == "back" else ["99.1.0"] * 2) and update.Halfway() is None


@pytest.mark.parametrize("damage", ["empty", "names a folder that is gone"])
def test_a_note_of_an_unfinished_switch_that_cant_be_read_still_says_so(world, damage):
	first, _ = world.Env(), world.Env("live")
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	cut_off(world, job, first)
	note = updater.UnfinishedFile(str(world.clone))
	if damage == "empty": # a disk that lost it
		open(note, "w").close()
	else:
		updater.Write(note, {"job": str(world.tmp / "gone")})
	assert updater.Unfinished(str(world.clone))["folder"] == job["folder"] and [way[2] for way in updater.Ways()] == [True]
	world.now = str(world.Folder("99.1.0"))
	assert world.Run(world.Back())[1]["ok"] and world.Runs() == ["clone"] * 2 and not os.path.exists(note), world.out


def test_a_switch_cut_off_before_its_check_was_done_is_still_said_to_be_unfinished(world, monkeypatch):
	# The new version is everywhere, whole; whether it works was never found out, or was found not to
	python = world.Env()
	world.Release("99.1.0")
	cut_off(world, world.Prepare("99.1.0"), python)
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.Folder("99.1.0")))
	assert world.Runs() == ["99.1.0"] and update.Halfway() and not update.Ended()["sure"]
	world.now = str(world.Folder("99.1.0"))
	assert world.Run(world.Prepare(folder=world.now))[1]["ok"] and update.Halfway() is None, world.out


@pytest.mark.parametrize("left", ["the old link", "the new record without its list", "both, and what was put aside", "the new record with an empty list",
	"the old record without its link", "the old record without its commands"])
@pytest.mark.parametrize("then", ["back", "on"])
def test_what_a_stopped_pip_leaves_of_campy_is_taken_away(world, left, then):
	# The old link alone: Python went on loading the old campy, with the new one said to be in use (29 December 2026)
	python = world.Env()
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	site = run(python, "-P", "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])").strip()
	old, = [n for n in os.listdir(site) if n.startswith("campy-") and n.endswith(".dist-info")]
	links = [n for n in os.listdir(site) if n.startswith("__editable__") and "campy" in n]
	assert links
	cut_off(world, job)
	if left.startswith("the old record"): # pip had only begun to take the old one away
		for name in links if "link" in left else []:
			os.remove(os.path.join(site, name))
		for name in [] if "link" in left else [n for n in os.listdir(os.path.dirname(python)) if n.startswith("campy-")]:
			os.remove(os.path.join(os.path.dirname(python), name))
	elif "aside" in left:
		os.rename(os.path.join(site, old), os.path.join(site, "~" + old[1:]))
	else:
		shutil.rmtree(os.path.join(site, old))
	if left != "the old link" and not left.startswith("the old record"):
		os.mkdir(os.path.join(site, "campy-99.1.0.dist-info"))
		with open(os.path.join(site, "campy-99.1.0.dist-info", "METADATA"), "w") as f:
			f.write("Metadata-Version: 2.1\nName: campy\nVersion: 99.1.0\n")
		if "empty" in left: # what the stress test met: pip was stopped as it wrote it
			open(os.path.join(site, "campy-99.1.0.dist-info", "RECORD"), "w").close()
		if left != "both, and what was put aside":
			for name in links:
				os.remove(os.path.join(site, name))
	assert world.Runs() == [None] and updater.Unfinished(str(world.clone))
	code, last = world.Run(world.Back() if then == "back" else world.Prepare(folder=world.Folder("99.1.0")))
	assert code == 0 and last["ok"], world.out
	loads = run(python, "-P", "-c", "from campy import strictjson; print(strictjson.__file__)").strip()
	assert updater.Same(os.path.dirname(os.path.dirname(loads)), world.clone if then == "back" else world.Folder("99.1.0")), loads
	assert world.Runs() == ["clone" if then == "back" else "99.1.0"] and not [n for n in os.listdir(site) if n.startswith("~")]
	assert len([n for n in os.listdir(site) if n.startswith("campy-")]) == 1 # one record, and not a second beside it
	assert any(n.startswith("campy-session") for n in os.listdir(os.path.dirname(python)))


def test_an_environment_whose_python_loads_another_campy_is_named(world):
	# A link of somebody's own, before the installed campy: a switch wouldn't change what runs there
	world.Env()
	other = world.Env("other")
	site = run(other, "-P", "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])").strip()
	with open(os.path.join(site, "0-mine.pth"), "w") as f:
		f.write(str(world.work) + "\n")
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	assert [e["label"] for e in job["envs"]] == ["the environment recording"]
	note, = job["notes"]
	assert "the environment other has campy {} installed, and Python loads another one there, from {}".format(OLD, world.work) in note


@pytest.mark.alone
def test_the_way_back_works_where_a_switch_was_cut_off_with_campy_uninstalled(world):
	# pip takes the old campy out before it puts the new one in: cut off between the two, there is no campy-update command
	python = world.Env(packages=True)
	world.Release("99.1.0")
	cut_off(world, world.Prepare("99.1.0"))
	run(python, "-m", "pip", "uninstall", "-q", "-y", "campy")
	assert world.Runs() == [None] and updater.Unfinished(str(world.clone))
	out = run(python, updater.BackFile(), "--back", "--yes", cwd=world.home, timeout=600) # as docs/install.md says
	assert "Done: campy {} is in use.".format(OLD) in out and world.Runs() == ["clone"], out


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
	assert "somebody-elses can't be changed from here (you can't write to it)" in note
	assert "\"{}\" -m pip install --no-deps -e \"{}\"".format(other, os.path.realpath(str(world.Folder("99.1.0")))) in note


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
	updater.Announce([str(tmp_path)], "99.1.0")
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

def test_campy_update_as_it_is_typed(world, monkeypatch, capsys):
	world.Env()
	world.Release("99.1.0")
	now = [str(world.clone)]
	monkeypatch.setattr(manifest, "CampyRoot", lambda: now[0])
	monkeypatch.setattr(update, "Newest", lambda: "99.1.0")
	monkeypatch.setattr(update, "Running", lambda: [])
	monkeypatch.setattr("builtins.input", lambda text: "n")
	def typed(*args):
		code, said = update.Update(**dict(args)), capsys.readouterr()
		return code, said.out + said.err
	code, out = typed()
	assert code == 1 and "campy 99.1.0 is on this computer: {}".format(world.Folder("99.1.0")) in out
	assert "campy {} stays as it is, next to it: {}".format(OLD, world.clone) in out and "the environment recording runs campy 99.1.0" in out
	assert "campy {0} stays in use. To use 99.1.0 later:  campy-update --use 99.1.0".format(OLD) in out
	assert world.Runs() == ["clone"] and updater.Updating() is None
	yes = ("yes", True)
	assert typed(yes, ("use", "99.1.0"))[0] == 0 and world.Runs() == ["99.1.0"]
	now[0] = str(world.Folder("99.1.0"))
	assert typed(yes) == (0, "campy 99.1.0 is on this computer, and the newest release is 99.1.0: nothing to install.\n")
	assert update.Main(["--versions"]) == 0
	lines = capsys.readouterr().out.splitlines()
	assert [line.split()[:2] for line in lines] == [["99.1.0", "in"], [OLD, str(world.clone)]]
	assert typed(yes, ("back", True))[0] == 0 and world.Runs() == ["clone"]
	assert update.Load()["skip"] == "99.1.0" # gone back from: not said again at once
	now[0] = str(world.clone)
	code, out = typed(yes, ("use", "98.0.0"))
	assert code == 1 and "campy 98.0.0 isn't on this computer" in out and "99.1.0" in out
	monkeypatch.setattr(update, "Running", lambda: ["campy-acquire (pid 5)"])
	code, out = typed(yes)
	assert code == 1 and "campy-acquire (pid 5)" in out and world.Runs() == ["clone"]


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

def open_panel(world, python, config, *more, env=None, cwd=None):
	"""The panel of the clone's own campy, in its environment: (process, its address)."""
	port = 18900 + os.getpid() % 90 * 10
	log = open(str(world.tmp / "panel.txt"), "ab")
	proc = subprocess.Popen([str(python), "-m", "campy.session", "panel", str(config), "--no-browser", "--port", str(port)] + list(more),
		cwd=str(cwd or world.home), env=dict(os.environ, CAMPY_UPDATE_CHECK="", PYTHONUNBUFFERED="1", **(env or {})), stdout=log, stderr=log,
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
def test_the_panels_button_installs_and_uses_a_version_and_opens_the_panel_again(world, rig):
	python = world.Env(packages=True)
	world.Release("99.1.0")
	(world.tmp / "rig.py").write_text(RIG)
	env = {"RIG_SEEN": str(world.tmp / "rig-seen.txt"), "RIG_SAYS_NO": "1" if "refuses" in rig else ""}
	config = world.clone / "rig.yaml" # where docs/getting-started.md has it, and an icon starts: in the first campy folder
	config.write_text("numCams: 1\ncameraMake: emu\ncameraNames: [Camera1]\nvideoFolder: ./videos\nvideoFilename: a.mp4\nframeRate: 20\n"
		"recTimeInSec: 5\nframeWidth: 64\nframeHeight: 48\n" + ("panel: {{rig_lock: '{}'}}\n".format((world.tmp / "rig.py").as_posix()) if rig else ""))
	update.Save(latest="99.1.0", checked=time.time(), tried=time.time()) # what GitHub said today
	proc, url = open_panel(world, python, config, env=env, cwd=world.clone)
	try:
		status = call(url, "/status.json")[1]
		assert status["update"]["latest"] == "99.1.0" and [(v["version"], v["now"]) for v in status["versions"]] == [(OLD, True)]
		assert call(url, "/update-now", {})[0] == 409 # nothing prepared
		assert call(url, "/update", {"version": "1.0", "url": "https://evil.example"}) == (200, {"ok": True}) # what it sends isn't read
		status = until(url, lambda s: (s["update_page"] or {}).get("state") in ("ready", "refused"))[-1]
		assert status["update_page"]["state"] == "ready" and status["update_page"]["to"] == "99.1.0", status["update_page"]
		assert world.Versions() == [OLD] and status["state"] == "ready"
		assert call(url, "/update-now", {}) == (200, {"ok": True})
		seen = until(url, lambda s: s.get("updated")) # the same address and key all along
		steps = [s["updating"]["steps"] for s in seen if "updating" in s and s["updating"].get("steps")]
		assert steps and steps[-1][-1]["text"] == "Open the panel again", seen[-3:]
		status, did = seen[-1], "refuses" not in rig
		assert status["updated"]["ok"] is did and status["state"] == "ready"
		assert status["version"]["text"].startswith("v99.1.0" if did else "v" + OLD) and world.Versions() == ["99.1.0" if did else OLD]
		if rig:
			lines = (world.tmp / "rig-seen.txt").read_text().splitlines()
			assert [line.split()[:2] for line in lines][0][0] == "run" and "--no-wait" in lines[1] and "campy-update" in lines[1]
			assert len(lines) == 3 and "panel" in lines[2] # the panel's own job again, after the update's
		if not did:
			assert "lock didn't let it run" in status["updated"]["why"] and status["updated"]["back"] is None
			return
		assert [(v["version"], v["now"]) for v in status["versions"]] == [("99.1.0", True), (OLD, False)]
		back = status["updated"]["back"]
		assert back["version"] == OLD and updater.Same(back["folder"], world.clone)
		if not rig: # an icon made before starts in the first campy folder, whose campy Python finds first there: the one in use opens
			close(world, url, proc)
			proc, url = open_panel(world, python, config, env=env, cwd=world.clone)
			assert call(url, "/status.json")[1]["version"]["text"].startswith("v99.1.0"), "the icon opened the version that isn't in use"
		# And back, from the page: a folder that isn't in the panel's own list is nothing to it
		assert call(url, "/update-use", {"folder": str(world.tmp)})[0] == call(url, "/update-use", {})[0] == 409
		assert call(url, "/update-use", {"folder": back["folder"]}) == (200, {"ok": True})
		status = until(url, lambda s: (s["update_page"] or {}).get("state") in ("ready", "refused"))[-1]
		assert (status["update_page"]["state"], status["update_page"]["kind"]) == ("ready", "back"), status["update_page"]
		assert call(url, "/update-now", {}) == (200, {"ok": True})
		status = until(url, lambda s: (s.get("updated") or {}).get("kind") == "back")[-1]
		assert status["updated"]["ok"] and world.Versions() == [OLD] and status["version"]["text"].startswith("v" + OLD)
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


def test_the_installer_answers_only_its_own_page(home): # noqa: F811
	it = updater.Installer(18890, "the-key")
	try:
		def ask(where, data=None, **headers):
			request = urllib.request.Request("http://127.0.0.1:18890" + where, data=data, headers={k.replace("_", "-"): v for k, v in headers.items()})
			try:
				with urllib.request.urlopen(request, timeout=10) as r:
					return r.status, r.read().decode()
			except urllib.error.HTTPError as e:
				return e.code, e.read().decode()
		it.Shows("running", "Switching", stop=True, **{"from": "1", "to": "2"})
		code, said = ask("/status.json?t=the-key")
		assert code == 200 and json.loads(said)["updating"]["title"] == "Switching"
		assert ask("/?t=the-key")[0] == 200 and "campy installer" in ask("/?t=the-key")[1]
		assert ask("/status.json")[0] == ask("/status.json?t=other")[0] == ask("/status.json?t=%C3%A9")[0] == 403
		assert ask("/status.json?t=the-key", Host="evil.example")[0] == 403
		assert ask("/status.json?t=the-key", Origin="https://evil.example")[0] == 403
		assert ask("/stop?t=the-key", b"{}", Origin="https://evil.example")[0] == ask("/stop?t=other", b"{}")[0] == 403 and not it.stopped
		for path in ("/start", "/choose", "/open", "/close"): # nothing that isn't on the page now
			assert ask(path + "?t=the-key", b"{}")[0] == 409
		assert ask("/stop?t=the-key", b"{}", Origin="http://127.0.0.1:18890") == (200, '{"ok": true}') and it.stopped
		it.Shows("choose", "Which?", choices=[{"folder": "/a", "version": "1", "label": "x"}])
		assert ask("/choose?t=the-key", b'{"folder": "/etc"}')[0] == 409 and it.pressed is None
		assert ask("/choose?t=the-key", b'{"folder": "/a"}')[0] == 200 and it.Wait(1) == "/a"
		assert updater.Open() == it.url
	finally:
		it.Close()
	assert updater.Open() is None
	# The file of one that was killed, whose process's number is another program's by now
	updater.Write(updater.InstallerFile(), {"pid": os.getpid(), "url": "http://127.0.0.1:18890/?t=the-key"})
	assert updater.Open() is None


def test_a_button_is_answered_before_the_installer_goes_on(home, monkeypatch): # noqa: F811
	# Close, and Open the panel, end the installer: the page said "The installer doesn't answer" when it was faster than its answer
	it = updater.Installer(18890, "the-key")
	order, wakes = [], it.woken.set
	try:
		it.Shows("done", "campy 2 is in use")
		monkeypatch.setattr(it.woken, "set", lambda: (order.append("goes on"), wakes()))
		real = updater.http.server.BaseHTTPRequestHandler.end_headers
		monkeypatch.setattr(updater.http.server.BaseHTTPRequestHandler, "end_headers", lambda handler: (order.append("answers"), real(handler)))
		assert call(it.url, "/close", {}) == (200, {"ok": True}) and it.Wait(5) == "close"
		assert order == ["answers", "goes on"]
	finally:
		it.Close()


def installer_page(*names):
	from campy import installerpage
	script = installerpage.PAGE.split("<script>")[1].split("</script>")[0]
	return "\n".join(re.search(r"^function " + name + r"\(.*?^}", script, re.M | re.S).group(0) for name in names)


def test_the_installers_bar_never_says_that_a_step_is_done_before_it_is():
	got = run_node(installer_page("progress", "leftText") + """
const steps = (a, b, began) => [{state: a, expect: 10, began}, {state: b, expect: 30, began}];
const at = (a, b, t) => { const p = progress({steps: steps(a, b, 100), now: 100 + t}); return [Math.round(100*p.part), p.left, leftText(p)]; };
console.log(JSON.stringify([at("", "", 0), at("now", "", 0), at("now", "", 5), at("now", "", 500), at("done", "now", 0), at("done", "now", 15), at("done", "now", 29),
  at("done", "now", 60), at("done", "now", 71), at("done", "done", 0), at("gone", "now", 0), progress({steps: []})]));""")
	assert [g[0] for g in got[:-1]] == [0, 0, 12, 24, 25, 62, 96, 96, 96, 100, 25] or [g[0] for g in got[:-1]] == [0, 0, 13, 24, 25, 63, 96, 96, 96, 100, 25]
	assert got[1][2] == "about 40 s left" and got[5][2] == "about 15 s left"
	assert got[8][1:] == [None, "This step takes longer than usual. It may still finish by itself."] and got[3][1] is None
	assert got[-1] == {"part": 0, "left": None, "slow": False}


def test_an_open_tab_goes_to_the_installer_and_isnt_told_that_the_panel_is_closed():
	# The panel says it closes; nobody answers; the installer does: its page is loaded, at the same address. One that never
	# answers: said after three minutes
	from test_panel_tabs import page_tick
	got = page_tick(r"""
const said = [], real = Date.now; let at = real();
Date.now = () => at;
gone = title => { if(title) said.push(title); };
const v = {version: {text: "v2.15.0"}}, step = async a => { answer = a; at += 1000; await tick(); };
await step(v);
await step({...v, update_page: {state: "closing"}});
await step("down"); await step("down");
const early = reloads;
await step({updating: {to: "2.16.0"}});
const loaded = reloads, quiet = said.slice();
at += 200000; await step("down");
console.log(JSON.stringify([quiet, early, loaded, said]));
""")
	assert got == [[], 0, 1, ["The panel is closed"]]


# ------------------------------------------------------------------ the installer, when something goes wrong

IN_PIP = """
import os, signal, sys, time
flag, there = {flag!r}, {there!r}
if os.path.exists(flag) and "install" in sys.orig_argv and "--dry-run" not in sys.orig_argv and "-e" in sys.orig_argv:
	with open(flag) as f:
		left = int(f.read())
	{do}
"""


def in_pip(world, python, do, times=1):
	"""What the environment's own pip does as it installs a campy: do, for the first so many times. The path it says so at."""
	site = run(python, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])").strip()
	flag, there = str(world.tmp / "in-pip"), str(world.tmp / "pip-is-there")
	with open(flag, "w") as f:
		f.write(str(times))
	with open(os.path.join(site, "in_pip.py"), "w") as f:
		f.write(IN_PIP.format(flag=flag, there=there, do=do))
	with open(os.path.join(site, "in-pip.pth"), "w") as f:
		f.write("import in_pip\n")
	return there


# The process that does the work dies, pip with it: nothing says why. As by a crash, or the computer out of memory
DIES = """if left:
		open(flag, "w").write(str(left - 1))
		import glob, shutil, sysconfig
		for path in glob.glob(os.path.join(sysconfig.get_paths()["purelib"], "campy-*.dist-info")):
			shutil.rmtree(path) # at the worst moment: the old campy is out, and the new one isn't in
		if sys.platform == "win32":
			import json, subprocess
			# (its parent is the environment's own small python.exe there, not the work)
			begun = max(glob.glob(os.path.expanduser("~/.campy/updates/*/begun")), key=os.path.getmtime)
			with open(begun) as f:
				subprocess.run(["taskkill", "/F", "/PID", str(json.load(f)["pid"])])
			os._exit(1)
		os.kill(os.getppid(), signal.SIGKILL)
		os._exit(1)"""
WAITS = """if left:
		open(flag, "w").write("0")
		open(there, "w").close()
		time.sleep(600)"""


@contextlib.contextmanager
def installing(world, job, python):
	"""The second half with a panel to open afterwards (it only says so): (its address, what it said)."""
	port = 19000 + os.getpid() % 90 * 10
	opened = world.tmp / "panel-opened.txt"
	panel = {"port": port, "key": "the-key", "cwd": str(world.home), "command": [str(python), "-P", "-c",
		"import sys; from campy import manifest; open(sys.argv[1], 'a').write(manifest.SetupVersion(manifest.CampyRoot()) + '\\n')", str(opened)]}
	with open(str(world.tmp / "installer.txt"), "wb") as f:
		p = subprocess.Popen(updater.Launch(job, panel=panel), stdout=f, stderr=f, stdin=subprocess.DEVNULL)
	try:
		yield "http://127.0.0.1:{}/?t=the-key".format(port), p, opened
	finally:
		if p.poll() is None:
			p.kill()
		print((world.tmp / "installer.txt").read_text(errors="replace")[-3000:])


def says(url, test, timeout=180):
	return until(url, lambda s: "updating" in s and test(s["updating"]), timeout)


def test_stop_leaves_the_version_that_was_in_use(world):
	first, _ = world.Env(), world.Env("live")
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	there = in_pip(world, first, WAITS)
	with world.Untouched(), installing(world, job, first) as (url, p, opened):
		status = says(url, lambda s: os.path.exists(there))[-1]["updating"]
		assert status["title"] == "Switching to campy 99.1.0" and status["stop"] and [x["state"] for x in status["steps"]] == ["now", "", "", ""]
		assert status["steps"][0]["text"] == "Use campy 99.1.0 in the environment recording" and "pip" not in status["title"] and status["log"]
		assert call(url, "/stop", {}) == (200, {"ok": True})
		p.wait(timeout=180)
	assert opened.read_text() == OLD + "\n" and world.Runs() == ["clone", "clone"] # the panel opened again, as it was
	last = updater.Last(str(world.clone))
	assert last["ok"] is False and last["sure"] and last["at"] == OLD and last["why"] == "Stop was pressed." and updater.Open() is None


@pytest.mark.parametrize("times", [1, pytest.param(2, marks=pytest.mark.alone)], ids=["once", "and again as it goes back"]) # an answer to its
# question waits until no campy program runs on the computer: another test's too
def test_a_crash_of_the_work_is_mended_by_the_installer(world, times):
	first, _ = world.Env(), world.Env("live")
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	in_pip(world, first, DIES, times)
	with world.Untouched(), installing(world, job, first) as (url, p, opened):
		if times == 2: # even its way back crashed: it asks, and stays for as long as it takes
			status = says(url, lambda s: s["state"] == "choose")[-1]["updating"]
			assert status["title"] == "Switching to campy 99.1.0 didn't finish" and "don't record yet" in status["text"]
			assert [c["label"] for c in status["choices"]] == ["Go back to " + OLD, "Finish switching to 99.1.0"]
			assert not opened.exists() and updater.Unfinished(str(world.clone))
			assert call(url, "/choose", {"folder": status["choices"][1]["folder"]}) == (200, {"ok": True})
		p.wait(timeout=240)
	assert world.Runs() == (["99.1.0"] * 2 if times == 2 else ["clone"] * 2)
	assert opened.read_text() == ("99.1.0" if times == 2 else OLD) + "\n"
	last = updater.Last(str(world.clone))
	assert last["sure"] and last["ok"] is (times == 2) and updater.Unfinished(str(world.clone)) is None


@pytest.mark.alone # the installer looks for every program of campy's on the computer
@pytest.mark.parametrize("choice", ["back", "on"])
def test_the_desktop_icon_finishes_what_a_power_cut_left(world, choice):
	python = world.Env(packages=True)
	world.Release("99.1.0")
	(world.home / "Desktop").mkdir()
	job = world.Prepare("99.1.0")
	cut_off(world, job)
	run(python, "-m", "pip", "uninstall", "-q", "-y", "campy") # as pip takes the old one out before it puts the new one in
	icon, = (world.home / "Desktop").iterdir()
	assert icon.name.startswith("Finish installing campy")
	if WINDOWS:
		command = [python, updater.BackFile(), "--installer"] # a .lnk isn't read here
	else:
		command = shlex.split(re.search(r"^Exec=(.*)$|&& exec (.*)$", icon.read_text(), re.M).group(1 if icon.suffix == ".desktop" else 2))
		assert os.path.samefile(command[0], sys.executable) and command[1:] == [updater.BackFile(), "--installer"]
		command[0] = str(python) # this test's stand-in for the panel's own Python
	with open(str(world.tmp / "icon.txt"), "wb") as f:
		p = subprocess.Popen(command + ["--no-browser"], cwd=str(world.home), stdout=f, stderr=f, stdin=subprocess.DEVNULL)
	try:
		t0 = time.monotonic()
		while updater.Open() is None:
			assert p.poll() is None and time.monotonic() - t0 < 60, (world.tmp / "icon.txt").read_text()
			time.sleep(0.1)
		url = updater.Open()
		status = says(url, lambda s: s["state"] == "choose")[-1]["updating"]
		assert "The computer went off" in status["why"]
		chosen = status["choices"][0 if choice == "back" else 1]
		assert call(url, "/choose", {"folder": chosen["folder"]}) == (200, {"ok": True})
		status = says(url, lambda s: s["state"] == "done")[-1]["updating"]
		assert status["title"] == "campy {} is in use".format(OLD if choice == "back" else "99.1.0"), status
		assert call(url, "/close", {}) == (200, {"ok": True})
		assert p.wait(timeout=30) == 0
	finally:
		if p.poll() is None:
			p.kill()
		print((world.tmp / "icon.txt").read_text()[-2000:])
	assert world.Runs() == ["clone" if choice == "back" else "99.1.0"] and not list((world.home / "Desktop").iterdir())


def test_the_panels_icon_opens_an_installer_that_runs(home, tmp_path, monkeypatch, capsys): # noqa: F811
	from campy import panel
	opened = []
	def browser(url): # it goes where the address leads (updater.ForBrowser)
		with urllib.request.urlopen(url, timeout=10) as r:
			opened.append(r.url)
	monkeypatch.setattr(panel.webbrowser, "open", browser)
	it = updater.Installer()
	try:
		assert panel.Main([str(tmp_path / "rig.yaml")]) == 0 and opened == [it.url]
	finally:
		it.Close()


def test_how_far_the_preparation_is_never_goes_back():
	at, seen = 0.01, []
	for text in ["Looking at this copy of campy", "Downloading campy 2.16.0", "Looking for the environments that run it", "Downloading what installing it needs"] + \
			["Trying campy 2.16.0 in the environment {}".format(n) for n in range(6)] + ["Something else", "Checking your configs"]:
		at = update.Part(text, at)
		seen.append(at)
	assert seen == sorted(seen) and len(set(seen)) == 11 and seen[-1] == 0.95 and all(0 < x < 1 for x in seen)


def test_what_the_page_says_of_the_versions():
	script, fns = page_functions("esc", "tag", "updText", "inUse", "renderNewer", "renderVersions")
	ready = {"state": "ready", "kind": "update", "from": "2.15.0", "to": "2.16.0", "defaults": [{"key": "codec", "was": "h264", "now": "<b>hevc",
		"effect": "Smaller."}], "envs": [{"label": "the environment campy", "packages": ["aravis-cameras 0.1.5"]}], "notes": ["x can't be changed"]}
	ended = {"kind": "update", "ok": True, "sure": True, "from": "2.15.0", "to": "2.16.0", "at": "2.16.0", "lost": [], "back": {"version": "2.15.0"}, "log": "l"}
	cases = {
		"ready": [ready, None], "ready back": [dict(ready, kind="back", **{"from": "2.16.0", "to": "2.15.0"}), None],
		"no defaults": [dict(ready, defaults=[]), None], "unread": [dict(ready, defaults=None), None],
		"preparing": [{"state": "preparing", "to": "2.16.0", "text": "Downloading campy 2.16.0", "part": 0.45}, None],
		"refused": [{"state": "refused", "to": "2.16.0", "text": "a <file> was changed"}, None],
		"unfit": [{"state": "refused", "to": "2.16.0", "text": "x", "unfit": True}, None],
		"done": [None, ended], "back": [None, dict(ended, kind="back", back=None, lost=["campy.panel (gone)"], **{"from": "2.16.0", "to": "2.15.0"})],
		"failed": [None, dict(ended, ok=False, at="2.15.0", why="pip", checked=True)], "refused by the rig": [None, dict(ended, ok=False, at="2.15.0", why="busy")],
		"cut off": [None, dict(ended, ok=None, sure=False, at=None, why="w")],
	}
	out = run_node("const AGAIN = 'click the version number';\n" + fns + "\nconst out = {}; for(const [k, v] of Object.entries(" + json.dumps(cases) +
		")) out[k] = updText(v[0], v[1]); console.log(JSON.stringify(out));")
	title, body = out["ready"]
	assert out["preparing"][1].count("width:45%") == 1 and "aria-valuenow='45'" in out["preparing"][1] and "Nothing is changed yet" in out["preparing"][1]
	assert title == "Use campy 2.16.0 now?" and "h264 now, &lt;b&gt;hevc with 2.16.0" in body and "with aravis-cameras 0.1.5 added" in body and "x can't" in body
	assert "<b>2.15.0</b> stays too, untouched. If you don't like 2.16.0, you can go back at any time: click the version number" in body
	assert out["ready back"][0] == "Use campy 2.15.0 now?" and "You can switch again at any time" in out["ready back"][1]
	assert "Your recordings are made as before" in out["no defaults"][1] and "could not be read" in out["unread"][1]
	assert "a &lt;file&gt; was changed" in out["refused"][1] and "by hand" not in out["refused"][1]
	assert "don't update by hand" in out["unfit"][1] and "a config of yours" in out["unfit"][1]
	assert out["done"][0] == "campy 2.16.0 is in use" and "campy 2.15.0 is still on this computer. If you don't like 2.16.0, go back to it here" in out["done"][1]
	assert out["back"][0] == "campy 2.15.0 is in use again" and "This worked before and doesn't now" in out["back"][1] and "campy.panel (gone)" in out["back"][1]
	assert out["failed"][0] == "campy 2.16.0 is not in use: it is still 2.15.0" and "was checked, and works as before" in out["failed"][1]
	assert "was checked" not in out["refused by the rig"][1]
	assert out["cut off"][0] == "Switching to campy 2.16.0 didn't finish" and "press Go back to 2.15.0 before you record" in out["cut off"][1]


PAGE = r"""
const els = {}, posts = [];
const $ = id => els[id] ||= {hidden: false, innerHTML: "", textContent: "", setAttribute(){}, querySelectorAll(q){ const all = [...this.innerHTML.matchAll(
  new RegExp("<button " + q.slice(1, -1) + '(?:="(\\d+)")?( disabled)?>([^<]*)', "g"))]; return this.found = all.map(m => ({dataset: {v: m[1]}, text: m[3], off: !!m[2]})); }};
function formShown(st){ return st == "ready"; }
const post = async (path, b) => { posts.push([path, b || null]); return null; }, tick = () => {};
let versOpen = false, versSig = "";
"""


@pytest.mark.parametrize("others", [1, 2, 3])
def test_go_back_is_a_list_where_there_is_more_than_one_version_to_go_back_to(others):
	script, fns = page_functions("esc", "tag", "updText", "backTo", "renderUpdate")
	V = [{"version": "2.16.0", "folder": "/c/2.16.0", "now": True}] + [{"version": v, "folder": "/c/" + v, "now": False} for v in
		("2.15.0", "2.14.0", "2.13.1")[:others]]
	# From 2.14.0 where it is here: the one used before is chosen, though it isn't the newest of the others
	before = V[min(2, others)]
	E = {"kind": "update", "ok": True, "sure": True, "from": before["version"], "to": "2.16.0", "at": "2.16.0", "lost": [], "log": "l",
		"back": {"version": before["version"], "folder": before["folder"]}}
	got = run_node(r"""
const els = {}, $ = id => els[id] ||= {classList: {toggle(){}}};
const RELEASES = "r", AGAIN = "click the version number"; let updSig = "";
function formShown(st){ return st == "ready"; }
""" + fns + "\nconst E = " + json.dumps(E) + ", V = " + json.dumps(V) + r""";
renderUpdate(null, E, "ready", V);
const options = [...$("updpick").innerHTML.matchAll(/<option value="([^"]*)">([^<]*)/g)].map(m => [m[1], m[2]]);
console.log(JSON.stringify([$("updback").hidden, $("updback").textContent, $("updpick").hidden, options]));
""")
	if others == 1:
		assert got == [False, "Go back to 2.15.0", True, [["/c/2.15.0", "2.15.0"]]]
	else:
		rest = [v for v in ("2.15.0", "2.13.1")[:others - 1]]
		assert got == [False, "Go back to", False, [["/c/2.14.0", "2.14.0 (used before)"]] + [["/c/" + v, v] for v in rest]]


def test_the_page_lists_the_versions_and_offers_the_new_one_beside_them():
	script, fns = page_functions("esc", "tag", "inUse", "renderNewer", "renderVersions")
	got = run_node(PAGE + fns + r"""
const V = [{version: "2.15.0", folder: "/home/me/campy", now: true}, {version: "2.14.0", folder: "/home/me/campy-versions/2.14.0", now: false}];
const U = {latest: "2.16.0", text: "This computer has 2.15.0.", url: "u", how: "h"}, out = {};
renderNewer(U, "ready", false, V); out.go = $("newergo").textContent; out.text = $("newertext").textContent;
renderNewer(U, "ready", false, [{version: "2.16.0", folder: "x", now: false}].concat(V)); out.here = [$("newertitle").textContent, $("newergo").textContent];
renderNewer(U, "recording", false, V); out.recording = $("newer").hidden;
renderVersions(V, U, "ready"); out.closed = $("vers").hidden;
versOpen = true; renderVersions(V, U, "ready"); out.open = !$("vers").hidden; out.list = $("verslist").innerHTML.replace(/<[^>]+>/g, "|").split("|").filter(x => x.trim());
(async () => { const uses = $("verslist").querySelectorAll("[data-v]"); renderVersions(V, U, "ready"); versSig = ""; renderVersions(V, U, "ready");
const L = $("verslist"), q = L.querySelectorAll; let b; L.querySelectorAll = function(x){ const f = q.call(this, x); if(x == "[data-v]") b = f; return f; }; versSig = ""; renderVersions(V, U, "ready");
await b[0].onclick(); out.posts = posts; out.after = versOpen;
versOpen = true; versSig = ""; renderVersions(V, U, "recording"); out.off = b.map(x => x.off); console.log(JSON.stringify(out)); })();
""")
	assert got["go"] == "Install 2.16.0 next to 2.15.0" and "leaves 2.15.0 as it is: both stay on this computer" in got["text"]
	assert got["here"] == ["campy 2.16.0 is on this computer, not in use yet", "Use 2.16.0…"] and got["recording"] is True
	assert got["closed"] is True and got["open"] is True
	words = " ".join(got["list"])
	assert "2.16.0" in words and "Install next to 2.15.0" in words and "in use" in words and "Use 2.14.0" in words and "/home/me/campy-versions/2.14.0" in words
	assert got["posts"] == [["/update-use", {"folder": "/home/me/campy-versions/2.14.0"}]] and got["after"] is False # which of the panel's own list
	assert got["off"] == [True] # nothing is switched while it records
