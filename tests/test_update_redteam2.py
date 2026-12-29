"""
campy/updater.py's promises, attacked again (29 December 2026, four attackers and a verifier, before the pull request was
ready): each test here is one way in which the update, the way back or the notice broke one of them. The first round's are
in tests/test_update_redteam.py.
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
from test_panel import call
from test_session import home # noqa: F401 (a fixture)
from test_update_redteam import POSIX, head, settled, slow_release, stop
from test_updater import OLD, REPO, broken_once_installed, close, editable_only, needs, open_panel, picky, run, source, stale, \
	wheels, world # noqa: F401 (fixtures)

pytestmark = pytest.mark.heavy
NOT_ROOT = pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="file modes, not as root")


# ---- contract, 1

@POSIX
def test_after_a_cut_off_update_a_way_back_that_the_rigs_lock_refused_can_be_tried_again(world): # noqa: F811
	world.Env()
	old, new = head(world), slow_release(world)
	job = world.Prepare("99.1.0")
	# A power cut as git moves the files (as in test_a_power_cut_as_git_moves_the_files_can_be_taken_back)
	(world.tmp / "slow").touch()
	p = subprocess.Popen(updater.Launch(job), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
	wait_for((world.tmp / "there").exists)
	(world.tmp / "slow").unlink()
	stop([psutil.Process(p.pid)])
	p.wait()
	stale(world.clone)
	assert update.Ended()["back"] == OLD and not update.Ended()["sure"] # the page: "Go back to ... before you record"
	# Go back is pressed while someone else uses the rig: refused, nothing changed
	rig = world.tmp / "rig.py"
	rig.write_text("import sys; sys.exit(3)\n")
	run(*updater.Launch(updater.Back(), rig=[sys.executable, str(rig)]), ok=False, timeout=600)
	ended, half = update.Ended(), world.Git("diff", "--name-only", "HEAD").split()
	print("the page now has:", ended, "\nfiles half moved:", half)
	assert half and ended["back"] == OLD # still half moved, and the page still offers Go back
	# The rig is free again: Go back
	try:
		job = updater.Back()
	except updater.Refused as e:
		raise AssertionError("C3: the way back that the page offers is refused from now on, with half of each version there "
			"(and the page says sure={}, at {}): {}".format(ended["sure"], ended["at"], e)) from None
	world.Run(job)
	settled(world, new, old)
	assert world.Git("status", "--porcelain") == ""


# ---- contract, 2

def test_a_way_back_after_an_environment_was_deleted(world): # noqa: F811
	world.Env()
	world.Env("live")
	world.Release("99.1.0")
	code, last = world.Run(world.Prepare("99.1.0"))
	assert code == 0 and last["ok"], world.out
	# Weeks later the live-tracking environment is deleted, to be made anew (conda env remove -n campy-live)
	shutil.rmtree(str(world.home / "venvs" / "live"))
	del world.envs[1]
	for attempt in range(2):
		try:
			code, last = world.Run(updater.Back())
		except updater.Refused as e: # said before anything was touched: fine too
			print("refused:", e)
			break
		print(world.out[-2500:])
		if last["ok"]:
			break
	last = updater.Last()
	print("campy-update now says:", update.Halfway())
	assert last["sure"], "C3: with one environment gone, neither the way back nor its undoing works, however often it is tried: {}".format(last["why"])
	assert update.Halfway() is None, "C3: and no update is possible any more: {}".format(update.Halfway())
	assert world.Versions() == [last["at"]] and last["at"] in (OLD, "99.1.0")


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


# ---- contract, 4

SHIPPED = "campy_config_ratcam_sim.yaml" # docs/ratcam.md runs it as it is


def poll(url):
	try:
		return call(url, "/status.json")[1]
	except OSError:
		return None


@pytest.mark.alone # it looks for every program of campy's on the computer
def test_the_panel_opens_again_though_the_release_renamed_its_config(world): # noqa: F811
	python = world.Env(packages=True)
	configs = world.clone / "configs"
	world.Release("99.1.0", lambda folder: (folder / "configs" / SHIPPED).rename(folder / "configs" / "ratcam_sim.yaml"))
	update.Save(latest="99.1.0", checked=time.time(), tried=time.time())
	proc, url = open_panel(world, python, configs / SHIPPED)
	try:
		assert call(url, "/update", {}) == (200, {"ok": True})
		t0, page = time.monotonic(), {}
		while page.get("state") not in ("ready", "refused") and time.monotonic() - t0 < 300:
			page = (poll(url) or {}).get("update_page") or {}
			time.sleep(0.2)
		print(page)
		if page["state"] == "refused": # said before anything changes, with the config's name: C7 kept
			assert SHIPPED in page["text"] and world.Versions() == [OLD]
			return
		told = SHIPPED in str(page)
		assert call(url, "/update-now", {}) == (200, {"ok": True})
		t0, status = time.monotonic(), None
		while time.monotonic() - t0 < 300 and proc.poll() is None:
			status = poll(url)
			if status and status.get("updated"):
				break
			time.sleep(0.2)
		said = (world.tmp / "panel.txt").read_text()
		print(said[-2500:])
		assert proc.poll() is None and status and status.get("updated"), "C7, C10: a config that was accepted is gone, the update " \
			"says it worked, and the panel doesn't open again (exit code {}; told before: {}): {}".format(proc.poll(), told, said[-300:])
	finally:
		close(world, url, proc)


# ---- contract, 5

@pytest.mark.parametrize("later", ["refused by the rig's lock", "failed, and put back"])
def test_a_later_update_that_changed_nothing_keeps_the_way_back(world, later): # noqa: F811
	world.Env(packages=True)
	old = world.Git("rev-parse", "HEAD")
	world.Release("99.1.0")
	code, last = world.Run(world.Prepare("99.1.0"))
	assert code == 0 and last["ok"] and updater.CanGoBack() == OLD, world.out
	if later.startswith("refused"):
		world.Release("99.2.0")
		rig = world.tmp / "rig.py"
		rig.write_text("import sys; sys.exit(3)\n") # someone else uses the rig
		run(*updater.Launch(world.Prepare("99.2.0"), rig=[sys.executable, str(rig)]), ok=False, timeout=600)
	else:
		world.Release("99.2.0", broken_once_installed)
		world.Run(world.Prepare("99.2.0"))
	last = updater.Last()
	assert last["ok"] is False and last["sure"] and last["at"] == "99.1.0" and world.Versions() == ["99.1.0"]
	# campy is at 99.1.0, to which it was updated from OLD: docs/install.md, "To take a finished update back: ... Later, ...
	# campy-update --back"
	try:
		job = updater.Back()
	except updater.Refused as e:
		raise AssertionError("C2: campy is at 99.1.0, updated from {}, and --back says: {}".format(OLD, e)) from None
	code, last = world.Run(job)
	assert code == 0 and last["ok"] and last["at"] == OLD and world.Git("rev-parse", "HEAD") == old and world.Versions() == [OLD], world.out


# ---- contract, 6

def test_after_a_cut_off_update_was_taken_back_the_page_offers_it_again(world, monkeypatch): # noqa: F811
	world.Env(packages=True)
	monkeypatch.delenv(update.OFF_ENV, raising=False) # the tests' own switch
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.clone))
	new = world.Release("99.1.0")
	update.Save(latest="99.1.0", checked=time.time(), tried=time.time())
	watch = update.Watch()
	watch.Look()
	assert watch.notice["latest"] == "99.1.0"
	# The computer goes off once campy's folder has moved (as in test_an_update_cut_off_half_way_is_said_and_taken_back)
	job = world.Prepare("99.1.0")
	updater.Launch(job)
	updater.Begin(job, moving=True)
	world.Git("merge", "-q", "--ff-only", new)
	stale(world.clone)
	# The page's Go back
	page = update.FromPage(watch, lambda: None)
	page.panel = lambda: None
	monkeypatch.setattr(update, "Running", lambda: []) # other tests' programs
	assert page.Now(back=True) is None
	run(*page.command, timeout=600)
	assert updater.Last()["ok"] and world.Versions() == [OLD]
	# "Then update again if you like." Nobody pressed Skip this version
	watch = update.Watch() # the panel that opened again
	watch.Look()
	assert watch.notice is not None and watch.notice["latest"] == "99.1.0", "C12: the update that a power cut cut off is " \
		"skipped for good, though nobody skipped it; the page's Update says: {}".format(update.FromPage(watch, lambda: None).Ask())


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


@pytest.mark.parametrize("how", ["campy-update --back", "a step that failed"])
def test_a_package_that_shares_files_with_a_new_one_comes_back_as_it_was(world, how): # noqa: F811
	python = world.Env(packages=True) # all of campy's list, so that the new package is installed here
	package(world, "campycv", "the user's")
	run(python, "-m", "pip", "install", "-q", "campycv")
	ask = "import campycv2; print(campycv2.whose)"
	assert run(python, "-P", "-c", ask).strip() == "the user's"
	package(world, "campycvheadless", "the new one's")
	def change(folder):
		needs("campycvheadless")(folder)
		if how == "a step that failed":
			broken_once_installed(folder)
	world.Release("99.1.0", change)
	job = world.Prepare("99.1.0")
	assert job["envs"][0]["to"]["packages"] == {"campycvheadless": "1.0"} # else nothing is written over
	code, last = world.Run(job)
	if how == "campy-update --back":
		assert last["ok"], world.out
		code, last = world.Run(updater.Back())
		assert code == 0 and last["ok"], world.out
	assert last["at"] == OLD and last["sure"], world.out # it says that the old version is back, checked
	assert "campycv " in run(python, "-m", "pip", "list") # and pip still lists the user's package
	code, said = run(python, "-P", "-c", ask, ok=False)
	assert said.strip() == "the user's", "campy said {} is back and works as before, and the user's own package is broken: {}".format(
		OLD, said.strip().splitlines()[-1])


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
	beat = updater.Beat(str(clone), "99.1.0").Start() # as the update's second half does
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

def test_a_copy_repaired_by_hand_after_a_cut_off_update_can_be_updated_again(world, monkeypatch, capsys): # noqa: F811
	import psutil
	python = world.Env()
	world.Release("99.1.0")
	p = subprocess.Popen(updater.Launch(world.Prepare("99.1.0")), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
	for line in p.stdout:
		if b"Install campy in" in line:
			break
	stop([psutil.Process(p.pid)]) # the power goes
	p.wait()
	stale(world.clone)
	assert update.Halfway() # said, rightly

	# By hand, once a next release is out
	world.Release("99.2.0")
	world.Git("pull", "-q")
	run(python, "-m", "pip", "install", "-q", "--no-deps", "-e", ".", cwd=world.clone)
	assert world.Versions() == ["99.2.0"] and world.Git("status", "--porcelain") == "" and world.Git("describe", "--tags") == "v99.2.0"

	new = world.Release("99.3.0")
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.clone))
	monkeypatch.setattr(update, "Newest", lambda: "99.3.0")
	monkeypatch.setattr(update, "Running", lambda: [])
	capsys.readouterr()
	if update.Update(yes=True) == 0:
		assert world.Git("rev-parse", "HEAD") == new and world.Versions() == ["99.3.0"]
		return
	first = capsys.readouterr().err.strip()
	back = update.Update(yes=True, back=True) # what it says to do first
	second = capsys.readouterr().err.strip()
	assert back == 0, "no way on, from a copy that is sound:\n1. campy-update: {}\n2. campy-update --back: {}".format(first, second)
	assert update.Update(yes=True) == 0, capsys.readouterr().err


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
def test_the_terminal_and_the_page_agree_when_the_disk_is_full_at_the_end(world): # noqa: F811
	world.Env()
	new = world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	(world.tmp / "site").mkdir()
	(world.tmp / "site" / "sitecustomize.py").write_text(FULL)
	full = world.tmp / "disk-is-full"
	p = subprocess.Popen(updater.Launch(job), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=dict(os.environ,
		PYTHONPATH=str(world.tmp / "site"), DISK_FULL=str(full), DISK_FOLDER=updater.Folder()))
	out = ""
	for line in p.stdout:
		out += line.decode()
		if "Install campy in" in out and not full.exists():
			full.touch() # by now campy's folder has moved; the clone's and the environment's disk has room
	code = p.wait(timeout=600)
	full.unlink() # room again
	assert world.Git("rev-parse", "HEAD") == new and world.Versions() == ["99.1.0"], out # the update itself went well
	# It went well, and all that could be written says so: the terminal; and nothing says that it didn't, nor stands in a next one's way
	assert code == 0 and "Done: campy 99.1.0." in out and "couldn't be written down" in out
	assert updater.Last() is None and update.Ended() is None and update.Halfway() is None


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
	python = world.Env()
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
def test_a_finished_update_can_be_taken_back(world, system_package): # noqa: F811
	world.Release("99.1.0", needs("extra>=2"))
	code, last = world.Run(world.Prepare("99.1.0"))
	assert last["ok"] and has(system_package) == "2.0", world.out
	code, last = world.Run(updater.Back())
	print(world.out[-2500:])
	assert last["ok"], "C3: the way back failed ({}), sure: {}, campy is at {}".format(last["why"], last["sure"], world.Versions())
	assert world.Versions() == [OLD] and has(system_package) == "1.0"


@NOT_ROOT
def test_a_failed_update_goes_back(world, system_package): # noqa: F811
	def change(folder):
		needs("extra>=2")(folder)
		editable_only(folder)
	world.Release("99.1.0", change)
	code, last = world.Run(world.Prepare("99.1.0"))
	print(world.out[-2500:])
	assert not last["ok"] and "the made-up failure" in last["why"]
	assert last["sure"] and last["at"] == OLD, "C3: a step failed, and the old version isn't back: {}".format(last["why"])
	assert world.Versions() == [OLD] and has(system_package) == "1.0"


# ---- inputs, 2

@NOT_ROOT
def test_a_file_that_only_became_executable_is_put_back(world): # noqa: F811
	world.Env()
	old = world.Git("rev-parse", "HEAD")
	def change(folder):
		os.chmod(str(folder / "campy" / "bookmarks.py"), 0o755)
		(folder / "configs" / "campy_config.yaml").write_text("campy's new one\n")
	world.Release("99.1.0", change)
	job = world.Prepare("99.1.0")
	os.chmod(str(world.clone / "configs"), 0o555) # made with sudo, say: git can't replace what is in it
	try:
		code, last = world.Run(job)
	finally:
		os.chmod(str(world.clone / "configs"), 0o755)
	print(world.out[-2500:])
	assert not last["ok"] and world.Git("rev-parse", "HEAD") == old
	if not last["sure"]: # and the way back that it offers, now that nothing is in its way
		code, again = world.Run(updater.Back())
		print(world.out[-2500:])
		assert again["ok"], "C3: neither the update's own way back nor --back puts the old version back: {}".format(again["why"])
	assert world.Git("status", "--porcelain") == ""
	assert last["sure"] and last["at"] == OLD, "C3: a step failed, and the old version isn't back: {}".format(last["why"])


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
		assert code == 1 and world.Versions() == [OLD], "C5: campy was updated to {} under a recording that runs (pid {})".format(world.Versions(), pid)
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
	try:
		job = world.Prepare("99.1.0")
	except updater.Refused as e:
		print("refused:", e)
		return
	code, last = world.Run(job)
	print(world.out[-2500:])
	assert last["ok"] or last["sure"], "C3: neither updated nor back: {}".format(last["why"])


# ---- lifecycle, 1

# In the environment's own pip: the power goes as pip deletes what it had put aside. The update that started it goes too
CUT = """
import os, signal, sys
if os.path.exists(os.environ.get("THE_POWER_GOES", "")) and "install" in sys.orig_argv and "-e" in sys.orig_argv:
	def hook(event, args):
		if event == "shutil.rmtree" and os.path.basename(str(args[0])).startswith("~ampy-"):
			os.kill(os.getppid(), signal.SIGKILL)
			os.kill(os.getpid(), signal.SIGKILL)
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


def cut_off(world, site, job): # noqa: F811
	flag = world.tmp / "power"
	flag.touch()
	world.patch.setenv("THE_POWER_GOES", str(flag))
	p = subprocess.run(updater.Launch(job), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
	flag.unlink()
	assert p.returncode == -9, p.stdout.decode()[-2000:]
	print("left by the killed pip:", [n for n in os.listdir(site) if "ampy" in n])
	assert any(n.startswith("~ampy-") for n in os.listdir(site))
	stale(world.clone)
	assert updater.CanGoBack() == OLD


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
def test_a_way_back_cut_off_in_pip_can_be_finished(world): # noqa: F811
	site, version = prepared(world, back=True)
	code, last = world.Run(world.Prepare(version))
	assert last["ok"], world.out
	cut_off(world, site, updater.Back())
	code, last = world.Run(updater.Back()) # as the page and campy-update say to
	assert last["ok"] and last["at"] == OLD, "C3: campy can't be taken back to {} any more: {}".format(OLD, last["why"])


@POSIX
def test_an_update_works_after_one_that_was_cut_off_in_pip_and_taken_back(world): # noqa: F811
	site, version = prepared(world, back=False)
	cut_off(world, site, world.Prepare(version))
	code, last = world.Run(updater.Back())
	assert last["ok"] and last["at"] == OLD, world.out
	code, last = world.Run(world.Prepare(version))
	assert last["ok"] and last["at"] == version, "C2/C3: a release that works here can't be installed any more: {}".format(last["why"])


# ---- lifecycle, 2

def the_power_goes(process):
	everything = [process] + process.children(recursive=True)
	for sig in (signal.SIGSTOP, signal.SIGKILL):
		for p in everything:
			try:
				p.send_signal(sig)
			except psutil.Error:
				pass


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
@pytest.mark.parametrize("when", ["as git writes campy's own files", "before the new version's package is installed"])
def test_a_cut_off_update_is_taken_back_with_the_command_in_the_guide(world, when): # noqa: F811
	python = world.Env(packages=True)
	old = world.Git("rev-parse", "HEAD")
	there, slow = world.tmp / "there", world.tmp / "slow"
	if when.startswith("as git"):
		script = world.tmp / "smudge.sh" # a slow disk: git is at this file for as long as slow is there
		script.write_text("#!/bin/sh\nif [ -e '{}' ]; then touch '{}'; exec sleep 600; fi\nexec cat\n".format(slow, there))
		script.chmod(0o755)
		def change(folder):
			with open(str(folder / "campy" / "update.py"), "a") as f:
				f.write("\n# newer\n")
			with open(str(folder / ".gitattributes"), "a") as f:
				f.write("campy/update.py filter=slow\n")
		world.Release("99.1.0", change)
		run("git", "config", "--global", "filter.slow.smudge", script)
	else:
		world.Wheel("campynewdep", "1.0")
		def change(folder):
			needs("campynewdep")(folder)
			path = folder / "campy" / "session.py"
			text = path.read_text(encoding="utf-8")
			assert text.count("\nimport argparse") == 1
			path.write_text(text.replace("\nimport argparse", "\nimport campynewdep\nimport argparse"), encoding="utf-8")
		world.Release("99.1.0", change)
	job = world.Prepare("99.1.0")
	slow.touch()
	out = world.tmp / "out.txt"
	with open(str(out), "wb") as f:
		p = subprocess.Popen(updater.Launch(job), stdout=f, stderr=f)
	wait_for(lambda: there.exists() or "Install campy in" in out.read_text())
	the_power_goes(psutil.Process(p.pid))
	p.wait()
	slow.unlink()
	print("git status:", world.Git("status", "--porcelain")[:500])
	stale(world.clone)
	assert update.Ended()["back"] == OLD
	env = dict(os.environ, PATH=os.path.dirname(str(python)) + os.pathsep + os.environ["PATH"]) # campy's environment, active
	said, commands = [], ways_back()
	assert commands
	for command in commands:
		r = subprocess.run(command, shell=True, cwd=str(world.clone), env=env, input=b"y\n", stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
			timeout=600)
		said.append("{}: exit code {}: {}".format(command, r.returncode, r.stdout.decode()[-300:]))
		if r.returncode == 0:
			break
	assert world.Git("rev-parse", "HEAD") == old and world.Git("status", "--porcelain") == "" and world.Versions() == [OLD], \
		"C3: campy is left half changed, and no way back works:\n" + "\n".join(said)


# ---- lifecycle, 3

def cut_off_at_the_branch(world, job): # noqa: F811
	"""The power goes as git, its files moved, writes where the branch is now. git's own hook for that moment tells when."""
	slow, there = world.tmp / "slow", world.tmp / "there"
	hook = world.clone / ".git" / "hooks" / "reference-transaction"
	hook.parent.mkdir(exist_ok=True)
	hook.write_text("#!/bin/sh\n[ \"$1\" = prepared ] || exit 0\n[ -e '{0}' ] || exit 0\nif grep -q refs/heads/master; then touch '{1}'; exec sleep 600; fi\n"
		.format(slow, there))
	hook.chmod(0o755)
	slow.touch()
	p = subprocess.Popen(updater.Launch(job), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
	t0 = time.monotonic()
	while not there.exists():
		assert p.poll() is None and time.monotonic() - t0 < 120
		time.sleep(0.01)
	process = psutil.Process(p.pid)
	everything = [process] + process.children(recursive=True)
	for sig in (signal.SIGSTOP, signal.SIGKILL): # all of it at once
		for q in everything:
			q.send_signal(sig)
	p.wait()
	slow.unlink()
	hook.unlink()
	print("left by git:", [os.path.relpath(os.path.join(w, n), str(world.clone)) for w, _, names in os.walk(str(world.clone / ".git"))
		for n in names if n.endswith(".lock")])
	stale(world.clone)
	assert updater.CanGoBack() == OLD


@POSIX
def test_a_way_back_cut_off_as_git_moved_the_branch_can_be_finished(world): # noqa: F811
	world.Env()
	old = world.Git("rev-parse", "HEAD")
	world.Release("99.1.0")
	code, last = world.Run(world.Prepare("99.1.0"))
	assert last["ok"], world.out
	cut_off_at_the_branch(world, updater.Back())
	time.sleep(1.1) # another second: a folder is named by its second
	code, last = world.Run(updater.Back())
	assert last["ok"] and world.Git("rev-parse", "HEAD") == old and world.Versions() == [OLD], \
		"C3: campy can't be taken back to {}: {}".format(OLD, last["why"])


@POSIX
def test_an_update_cut_off_as_git_moved_the_branch_can_be_taken_back(world): # noqa: F811
	world.Env()
	new = world.Release("99.1.0")
	cut_off_at_the_branch(world, world.Prepare("99.1.0"))
	code, last = world.Run(updater.Back()) # as the page and campy-update say to
	assert last["ok"] and last["at"] == OLD and world.Versions() == [OLD], "C3: the way back fails, every time (sure: {}): {}".format(
		last["sure"], last["why"])
	code, last = world.Run(world.Prepare("99.1.0"))
	assert last["ok"] and world.Git("rev-parse", "HEAD") == new, "C3: campy can't be updated any more: {}".format(last["why"])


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
@pytest.mark.parametrize("when", ["as it is prepared", "as git moves the files"])
def test_no_recording_starts_during_an_update_stopped_with_ctrl_z(world, when): # noqa: F811
	import imageio_ffmpeg
	python = world.Env(packages=True)
	slow, there = world.tmp / "slow", world.tmp / "there"
	script = world.tmp / "smudge.sh" # a slow disk: git waits at docs/film.bin for as long as slow is there
	script.write_text("#!/bin/sh\n[ -e '{}' ] || exec cat\ntouch '{}'\nwhile [ -e '{}' ]; do sleep 0.1; done\nexec cat\n".format(
		updater.UpdatingFile() if when.startswith("as git") else slow, there, slow)) # the first: once the second half has begun
	script.chmod(0o755)
	def change(folder):
		(folder / "docs").mkdir()
		(folder / "docs" / "film.bin").write_text("film\n")
		with open(str(folder / ".gitattributes"), "a") as f:
			f.write("docs/film.bin filter=slow\n")
	new = world.Release("99.1.0", change)
	run("git", "config", "--global", "filter.slow.smudge", script)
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
		stale(world.clone) # a minute and a half goes by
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
		moved = goes_well(lambda: world.Git("rev-parse", "HEAD") == new or p.poll() is not None or recording.poll() is not None, 35)
		during = moved and recording.poll() is None and world.Git("rev-parse", "HEAD") == new
		assert not during, "C5: a recording started during the update, and the update then moved campy to 99.1.0 while it recorded"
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
