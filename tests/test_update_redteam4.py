"""
campy/updater.py's promises, attacked a fourth time (30 December 2026), with each version in a folder of its own and an installer
to carry a switch through a crash: ten ways in which that broke one of them, before the pull request was ready.
"""

import json
import os
import select
import signal
import subprocess
import sys
import time

import psutil
import pytest

try:
	import pty
except ImportError: # Windows
	pty = None

from campy import manifest, update, updater
from test_emu import write_clip
from test_panel import call
from test_session import home # noqa: F401 (a fixture)
from test_update_crashes import everything_of
from test_update_redteam import POSIX
from test_update_redteam2 import FULL, STARTER, wait_for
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
		cut_off(world, job)
		run(python, "-m", "pip", "uninstall", "-q", "-y", "campy") # with nothing begun there is nothing to go back from
	campydep(world, "2.0") # a newer one is out by now
	run(python, "-m", "pip", "install", "-q", "campydep")
	asks = "import campydep; print(campydep.version)"
	assert run(python, "-P", "-c", asks).strip() == "2.0" # the user's own
	code, last = world.Run(job if when == "once it is prepared" else world.Back())
	print("exit code", code, {k: last[k] for k in ("ok", "at", "why", "lost")})
	works, out = run(python, "-P", "-c", asks, ok=False)
	assert (works, out.strip()) == (0, "2.0"), "C7: the user's own campydep 2.0 was replaced or damaged by the switch: {}".format(out.strip()[-300:])
	assert updater.Unfinished(str(world.clone)) is None


# ---- lifecycle, 1: Stop, as pip takes the old campy out

# In the environment's own pip, as it installs (-e): it waits at the moment before the old campy's record is moved away. Only a
# wait: every file is where pip itself had put it by then
HOLD = """
import os, sys, time
there = {there!r}
def look(event, args):
	if event == "os.rename" and os.path.basename(str(args[0]).rstrip("/")).startswith("campy-") and str(args[0]).rstrip("/").endswith(".dist-info") \\
			and not os.path.exists(there):
		open(there, "w").close()
		time.sleep(600)
if "install" in sys.orig_argv and "-e" in sys.orig_argv and "--dry-run" not in sys.orig_argv:
	sys.addaudithook(look)
"""


@POSIX
def test_stop_as_pip_takes_the_old_campy_out_leaves_a_campy_that_starts(world): # noqa: F811
	python = world.Env()
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	site = run(python, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])").strip()
	there = str(world.tmp / "pip-is-there")
	with open(os.path.join(site, "hold.py"), "w") as f:
		f.write(HOLD.format(there=there))
	with open(os.path.join(site, "hold.pth"), "w") as f:
		f.write("import hold\n")
	with installing(world, job, python) as (url, p, opened):
		says(url, lambda s: os.path.exists(there))
		assert call(url, "/stop", {}) == (200, {"ok": True}) # "Stop, and stay with <the old version>"
		try:
			p.wait(timeout=240)
		except subprocess.TimeoutExpired:
			pass # it asks: then it doesn't say that all is well
	last = updater.Last(str(world.clone)) or {}
	code, out = run(python, "-P", "-c", "from campy import strictjson; print(strictjson.__file__)", ok=False)
	programs = [n for n in os.listdir(os.path.dirname(str(python))) if n.startswith("campy-")]
	print(last, code, out[-300:], programs, updater.Unfinished(str(world.clone)) is not None)
	assert not last.get("sure") or code == 0 and "campy-acquire" in programs, "C2, C3: it says that every environment has a whole campy " \
		"({} in use), but campy's programs there are {}, and Python says: {}".format(last["at"], programs, out.strip()[-200:])


# ---- lifecycle, 2: a power cut, and what was not on the disk itself yet

# In every Python of the switch: which files were synced, by their number on the disk (a rename keeps it)
SYNCED = """
import os
_log = os.environ.get("SYNCED_LOG")
if _log:
	def _said(what):
		fd = os.open(_log, os.O_WRONLY | os.O_CREAT | os.O_APPEND)
		os.write(fd, (what + "\\n").encode())
		os.close(fd)
	def _wrap(real):
		def sync(fd):
			real(fd)
			_said(str(os.fstat(fd if isinstance(fd, int) else fd.fileno()).st_ino))
		return sync
	os.fsync = _wrap(os.fsync)
	if hasattr(os, "fdatasync"):
		os.fdatasync = _wrap(os.fdatasync)
	_sync = os.sync
	def _all():
		_sync()
		import time
		_said("all {}".format(time.time_ns()))
	os.sync = _all
"""
# In the environment's own pip: it waits once the old campy's record is out of the way
HOLD_ONCE = """
import os, sys, time
there, flag, rename = {there!r}, {flag!r}, os.rename
def waits(src, dst, *more, **named):
	rename(src, dst, *more, **named)
	if os.path.basename(str(src).rstrip("/")).startswith("campy-") and str(src).rstrip("/").endswith(".dist-info"):
		open(there, "w").close()
		time.sleep(600)
if os.path.exists(flag) and "install" in sys.orig_argv and "-e" in sys.orig_argv and "--dry-run" not in sys.orig_argv:
	os.rename = waits
"""


def files(*folders):
	return {os.path.join(at, name) for folder in folders for at, _, names in os.walk(str(folder)) for name in names}


@POSIX
@pytest.mark.parametrize("which", ["the first switch", "a later one"])
def test_after_a_power_cut_the_icon_finishes_the_switch(world, which, monkeypatch): # noqa: F811
	python = world.Env()
	(world.home / "Desktop").mkdir()
	if which == "a later one": # back/updater.py is there already, whole
		world.Release("99.0.0")
		assert world.Run(world.Prepare("99.0.0"))[1]["ok"], world.out
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	site = run(python, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])").strip()
	there, flag, log = str(world.tmp / "pip-is-there"), str(world.tmp / "hold-pip"), str(world.tmp / "synced.txt")
	with open(os.path.join(site, "hold.py"), "w") as f:
		f.write(HOLD_ONCE.format(there=there, flag=flag))
	with open(os.path.join(site, "hold.pth"), "w") as f:
		f.write("import hold\n")
	open(flag, "w").close()
	(world.tmp / "site").mkdir()
	(world.tmp / "site" / "sitecustomize.py").write_text(SYNCED)
	before = files(updater.Folder(), world.home / "Desktop")
	# Launch runs in campy-update's or the panel's own process: this one here
	monkeypatch.setenv("SYNCED_LOG", log)
	for name in ("fsync", "fdatasync", "sync"):
		if hasattr(os, name):
			monkeypatch.setattr(os, name, getattr(os, name)) # put back afterwards
	exec(SYNCED, {})
	p = subprocess.Popen(updater.Launch(job), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=dict(os.environ,
		PYTHONPATH=str(world.tmp / "site")))
	t0 = time.monotonic()
	while not os.path.exists(there):
		assert p.poll() is None and time.monotonic() - t0 < 120
		time.sleep(0.05)
	pids = everything_of(p.pid) # the power goes
	for sig in (signal.SIGSTOP, signal.SIGKILL):
		for pid in pids:
			try:
				os.kill(pid, sig)
			except ProcessLookupError:
				pass
	p.wait()
	os.remove(flag)
	assert world.Runs() == [None] # campy is out, and none is in
	assert updater.Unfinished(str(world.clone)), "not this test's subject: it wasn't said even before the power cut's own loss"
	said = open(log).read().split("\n") if os.path.exists(log) else []
	synced, all_of_it = {int(x) for x in said if x.isdigit()}, max([int(x[4:]) for x in said if x.startswith("all ")] or [0])
	lost = []
	for path in sorted(files(updater.Folder(), world.home / "Desktop") - before):
		at = os.lstat(path)
		if at.st_ino not in synced and at.st_mtime_ns > all_of_it and at.st_size:
			os.truncate(path, 0)
			lost.append(os.path.relpath(path, str(world.home)))
	print("emptied:", json.dumps(lost, indent=1))
	stale(*updater.Both(job))
	# The computer is on again: the person double-clicks "Finish installing campy"
	with open(str(world.tmp / "icon.txt"), "wb") as f:
		icon = subprocess.Popen([sys.executable, updater.BackFile(), "--installer", "--no-browser"], cwd=str(world.home), stdout=f, stderr=f)
	status = {}
	try:
		t0 = time.monotonic()
		while icon.poll() is None and updater.Open() is None and time.monotonic() - t0 < 60:
			time.sleep(0.1)
		while icon.poll() is None and updater.Open() and time.monotonic() - t0 < 60 and status.get("state") not in ("choose", "done"):
			status = call(updater.Open(), "/status.json")[1]["updating"]
			time.sleep(0.2)
	finally:
		code = icon.poll()
		if code is None:
			icon.kill()
			icon.wait()
	assert status.get("state") == "choose", "C3: the environment has no campy, and after a power cut the icon's program {}; emptied: {}".format(
		"says: {}. {}".format(status.get("title"), status.get("text")) if status else "ends without a word (exit code {})".format(code), lost)


# ---- lifecycle, 3: the installer asked again and again

# In the environments' own pip: while the trouble (a file) is there, pip fails before it changes anything, with its own words for a
# disk that is full, or a file that a virus scanner holds. begins: the trouble begins with this environment's first one
TROUBLE = """
import os, sys
trouble, begins, once = {trouble!r}, {begins!r}, {once!r}
if "install" in sys.orig_argv and "-e" in sys.orig_argv and "--dry-run" not in sys.orig_argv:
	if begins and not os.path.exists(once):
		open(once, "w").close()
		open(trouble, "w").close()
	if os.path.exists(trouble):
		print("ERROR: Could not install packages due to an OSError: [Errno 13] Permission denied", flush=True)
		os._exit(1)
"""


@pytest.mark.alone # an answer to its question waits until no campy program runs on the computer
def test_the_installer_can_be_asked_again_once_the_cause_is_mended(world): # noqa: F811
	first, second = world.Env(), world.Env("live")
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	trouble = str(world.tmp / "trouble")
	for python, begins in ((first, False), (second, True)): # the first gets the new version; then nothing works any more
		site = run(python, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])").strip()
		with open(os.path.join(site, "trouble.py"), "w") as f:
			f.write(TROUBLE.format(trouble=trouble, begins=begins, once=str(world.tmp / "once")))
		with open(os.path.join(site, "trouble.pth"), "w") as f:
			f.write("import trouble\n")
	whys = []
	with installing(world, job, first) as (url, p, opened):
		for n in range(3):
			status = says(url, lambda s: s["state"] == "choose")[-1]["updating"]
			whys.append(status["why"])
			assert world.Runs() == ["99.1.0", "clone"] or n == 2
			if n == 2:
				break
			if n == 1: # they have mended it
				os.remove(trouble)
			assert call(url, "/choose", {"folder": status["choices"][1]["folder"]}) == (200, {"ok": True})
			# The question is gone, and it works; then the next question, or the end
			try:
				says(url, lambda s: s["state"] != "choose", timeout=30)
			except AssertionError:
				pass
			if n == 1:
				try:
					p.wait(timeout=60)
					break
				except Exception: # still open: it asks again
					pass
	runs = world.Runs()
	print("\n".join(whys))
	assert runs == ["99.1.0"] * 2, "C3: nothing is in the way any more, and Finish switching to 99.1.0 fails all the same; the environments " \
		"run {} and the page says: {}; the installer's own program {} is {}".format(runs, whys[-1], os.path.join(job["folder"], "run", "updater.py"),
		"there" if os.path.exists(os.path.join(job["folder"], "run", "updater.py")) else "deleted")


# ---- lifecycle, 4: the terminal's window closed, and the work goes on

@POSIX
def test_a_switch_that_went_on_after_its_window_was_closed_can_be_gone_back_from(world): # noqa: F811
	python = world.Env() # (without psutil: the guide's command then can't be kept by another test's campy programs)
	world.Release("99.1.0")
	(world.home / "Desktop").mkdir()
	job = world.Prepare("99.1.0")
	command = updater.Launch(job)
	pid, window = pty.fork() # a terminal, with campy-update's second half in it
	if pid == 0:
		try:
			os.execv(command[0], command)
		finally:
			os._exit(1)
	said, t0 = b"", time.monotonic()
	while b"Use campy 99.1.0 in" not in said: # the first step has begun
		assert time.monotonic() - t0 < 120, said
		if select.select([window], [], [], 1)[0]:
			said += os.read(window, 4096)
	os.close(window) # the window is closed: the system sends SIGHUP to what runs in it
	ended = os.waitpid(pid, 0)[1]
	print("the installer:", ended, said.decode(errors="replace")[-300:])
	begun = updater.Read(os.path.join(job["folder"], "begun"))
	t0 = time.monotonic()
	while begun and subprocess.run(["ps", "-o", "stat=", "-p", str(begun["pid"])], stdout=subprocess.PIPE, text=True).stdout.strip()[:1] not in ("", "Z"):
		assert time.monotonic() - t0 < 180
		time.sleep(0.2)
	print("the work's result:", updater.Read(os.path.join(job["folder"], "result.json")))
	stale(*updater.Both(job)) # a minute later
	if world.Runs() != ["99.1.0"]: # a fix may end the work with the window: then it must say so
		assert world.Runs() == ["clone"] or updater.Unfinished(str(world.clone))
		return
	icons, last = [path.name for path in (world.home / "Desktop").iterdir()], updater.Last(str(world.clone))
	code, out = run(python, updater.BackFile(), "--back", "--yes", cwd=world.home, ok=False, timeout=600)
	assert code == 0 and world.Runs() == ["clone"], "C3: campy 99.1.0 is in use, and the guide's way back from it says (exit code {}): {} " \
		"(history.json's last: {}; on the desktop: {})".format(code, out.strip()[-300:], last, icons)


# ---- lifecycle, 5: a disk that is full both ways

# In the environments' own pip, with the disk full: it can't install, and says so in its own words, with nothing of the old campy lost
# (it puts back what it had moved). fills: the disk fills up as this environment's pip works
NO_ROOM = """
import os, sys
full, fills = {full!r}, {fills!r}
if "install" in sys.orig_argv and "-e" in sys.orig_argv and "--dry-run" not in sys.orig_argv:
	if fills:
		open(full, "w").close()
	if os.path.exists(full):
		print("ERROR: Could not install packages due to an OSError: [Errno 28] No space left on device", flush=True)
		os._exit(1)
"""


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs /dev/full (Linux)")
def test_a_disk_that_is_full_both_ways_leaves_the_installer_open_with_its_question(world): # noqa: F811
	first, second = world.Env(), world.Env("live")
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	full = str(world.tmp / "disk-is-full")
	for python, fills in ((first, False), (second, True)): # the first gets the new version; then the disk is full
		site = run(python, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])").strip()
		with open(os.path.join(site, "no_room.py"), "w") as f:
			f.write(NO_ROOM.format(full=full, fills=fills))
		with open(os.path.join(site, "no-room.pth"), "w") as f:
			f.write("import no_room\n")
	(world.tmp / "site").mkdir()
	(world.tmp / "site" / "sitecustomize.py").write_text(FULL) # /dev/full for each new file of ~/.campy/updates, as the suite's own test
	world.patch.setenv("PYTHONPATH", str(world.tmp / "site"))
	world.patch.setenv("DISK_FULL", full)
	world.patch.setenv("DISK_FOLDER", updater.Folder())
	state = None
	with installing(world, job, first) as (url, p, opened):
		while p.poll() is None and state != "choose":
			try:
				state = call(url, "/status.json")[1]["updating"]["state"]
			except (OSError, KeyError):
				pass
			try:
				p.wait(timeout=0.3)
			except Exception:
				pass
	said = (world.tmp / "installer.txt").read_text(errors="replace")
	assert world.Runs() == ["99.1.0", "clone"], said # half done: two versions
	assert state == "choose" or updater.BackFile() in said, "C3: the environments run two versions, and the installer ended (exit code {}), with no " \
		"question, no way on told, and the panel {}: {}".format(p.returncode, "opened" if opened.exists() else "not opened", said.strip()[-500:])


# ---- more: a way back that was cut off, too

@pytest.mark.alone # the icon's program looks for every program of campy's on the computer
def test_the_icon_opens_the_panel_after_a_way_back_that_was_cut_off_too(world): # noqa: F811
	# The way back is a job of its own: it keeps how the panel is opened again, and its rig's lock
	python = world.Env(packages=True)
	world.Env("live")
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	cut_off(world, job, python)
	opened = world.tmp / "panel-opened.txt"
	updater.Write(os.path.join(job["folder"], "job.json"), dict(job, rig=None, icons=[], panel={"port": 1, "key": "k", "cwd": str(world.home),
		"command": [str(python), "-c", "open({!r}, 'w').close()".format(str(opened))]})) # as Launch does for a panel
	updater.Begin(updater.Toward(job, "from"))
	p = subprocess.Popen([str(python), updater.BackFile(), "--installer", "--no-browser"], cwd=str(world.home), stdout=subprocess.DEVNULL,
		stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
	try:
		wait_for(updater.Open)
		url = updater.Open()
		status = says(url, lambda s: s["state"] == "choose")[-1]["updating"]
		assert call(url, "/choose", {"folder": str(world.clone)})[0] == 200, status
		assert says(url, lambda s: s["state"] == "done")[-1]["updating"]["opens"] is True
		assert call(url, "/open", {}) == (200, {"ok": True})
		p.wait(timeout=60)
	finally:
		if p.poll() is None:
			p.kill()
	assert opened.exists() and world.Runs() == ["clone", "clone"]
