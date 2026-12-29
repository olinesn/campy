"""
campy/updater.py's promises, attacked: each test here is one way in which the update broke one of them, found by a red
team before its pull request was ready (29 December 2026). The ones that held then are here too.
"""

import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import time

import pytest

from campy import manifest, update, updater
from test_session import home # noqa: F401 (a fixture)
from test_updater import OLD, WINDOWS, editable_only, picky, run, source, wheels, world # noqa: F401 (fixtures)

pytestmark = pytest.mark.heavy
POSIX = pytest.mark.skipif(WINDOWS, reason="signals, a shell script or file modes, as on Linux and macOS")


def head(world): # noqa: F811
	return world.Git("rev-parse", "HEAD")


def wait_for(test, timeout=120):
	t0 = time.monotonic()
	while time.monotonic() - t0 < timeout:
		if test():
			return
		time.sleep(0.02)
	raise AssertionError("waited in vain")


def text(path):
	try:
		with open(path) as f:
			return f.read()
	except OSError:
		return ""


def settled(world, new, old): # noqa: F811
	"""The update's promise, whatever happened: all of it new, or all of it old and said so."""
	last = updater.Last()
	state = {"history": {k: last.get(k) for k in ("ok", "sure", "at", "why")}, "folder": "new" if head(world) == new else "old",
		"installed": world.Versions()}
	good = last["ok"] is True and head(world) == new and set(world.Versions()) == {"99.1.0"} or \
		(last["ok"] is False or last["ok"] and last["kind"] == "back") and head(world) == old and set(world.Versions()) == {OLD}
	assert good, "neither updated nor taken back: {}".format(json.dumps(state))


# ---- 1. nobody's file is overwritten

TRACKED = "configs/campy_config.yaml"


def now_everyones_own(folder):
	# A release that stops shipping a config, and ignores it from then on: each rig's own
	(folder / TRACKED).unlink()
	with open(str(folder / ".gitignore"), "a") as f:
		f.write(TRACKED + "\n")


def test_going_back_keeps_an_ignored_file_the_user_made_since(world): # noqa: F811
	world.Env()
	world.Release("99.1.0", now_everyones_own)
	code, last = world.Run(world.Prepare("99.1.0"))
	assert last["ok"], world.out
	mine = world.clone / TRACKED
	assert not mine.exists()
	mine.write_text("my rig's own settings\n")
	try:
		code, last = world.Run(updater.Back())
	except updater.Refused:
		pass
	assert mine.read_text() == "my rig's own settings\n", "--back overwrote the user's file, and said: {}".format(updater.Last()["ok"])


@pytest.mark.parametrize("how", ["made after Prepare", "made after Prepare, and empty", "a file where a folder goes", pytest.param(
	"a link where a folder goes", marks=POSIX)])
def test_an_update_keeps_an_ignored_file_that_is_in_its_way(world, how): # noqa: F811
	world.Env()
	with open(str(world.clone / ".git" / "info" / "exclude"), "a") as f:
		f.write("rignotes\n")
	mine, notes = world.clone / "rignotes", "" if how.endswith("empty") else "weeks of notes\n"
	def adds(folder):
		if how.startswith("made after Prepare"):
			(folder / "rignotes").write_text("campy's\n")
		else:
			(folder / "rignotes").mkdir()
			(folder / "rignotes" / "README.md").write_text("campy's\n")
	world.Release("99.1.0", adds)
	def make():
		if how.startswith("a link"):
			(world.tmp / "elsewhere").mkdir()
			mine.symlink_to(world.tmp / "elsewhere")
		else:
			mine.write_text(notes)
	if not how.startswith("made after Prepare"):
		make()
	try:
		job = world.Prepare("99.1.0")
		if how.startswith("made after Prepare"):
			make()
		world.Run(job)
	except updater.Refused:
		pass
	kept = mine.is_symlink() if how.startswith("a link") else mine.is_file() and mine.read_text() == notes
	assert kept, "the user's file is gone, and the update said ok: {}".format(updater.Last()["ok"])


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_a_changed_file_hidden_from_git_status_is_kept(world, flag): # noqa: F811
	world.Env()
	old = head(world)
	new = world.Release("99.1.0", lambda folder: (folder / TRACKED).write_text("campy's new one\n"))
	world.Git("update-index", flag, TRACKED)
	(world.clone / TRACKED).write_text("mine\n")
	try:
		world.Run(world.Prepare("99.1.0"))
		settled(world, new, old)
	except updater.Refused:
		pass
	assert (world.clone / TRACKED).read_text() == "mine\n"


# ---- 2. a failure while it goes back, or tells: the old version is back all the same

@POSIX
def test_output_that_nobody_reads_any_more_doesnt_leave_campy_half_updated(world): # noqa: F811
	# campy-update --yes | head -3, or a tee that ended
	world.Env()
	world.Env("live", packages=False)
	old, new = head(world), world.Release("99.1.0")
	p = subprocess.Popen(updater.Launch(world.Prepare("99.1.0")), stdout=subprocess.PIPE, stderr=open(str(world.tmp / "err.txt"), "wb"))
	for line in p.stdout:
		if b"Install campy in" in line:
			break
	p.stdout.close()
	p.wait(timeout=600)
	print(text(str(world.tmp / "err.txt"))[-1500:])
	settled(world, new, old)


FILLS = """
import os, sys
log = os.environ.get("THE_LOG")
if log and "-e" in sys.orig_argv and "install" in sys.orig_argv and not os.path.islink(log):
	os.replace(log, log + ".before")
	os.symlink("/dev/full", log)
"""


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs /dev/full")
def test_a_disk_that_fills_up_doesnt_leave_campy_half_updated(world): # noqa: F811
	# The disk of ~/.campy is full from when pip works on (its log's writes: "No space left on device"); the environments' isn't
	python = world.Env()
	world.Env("live", packages=False)
	old, new = head(world), world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	site = run(python, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])").strip()
	with open(os.path.join(site, "the_disk_fills.py"), "w") as f:
		f.write(FILLS)
	with open(os.path.join(site, "the-disk-fills.pth"), "w") as f:
		f.write("import the_disk_fills\n")
	world.patch.setenv("THE_LOG", os.path.join(job["folder"], "log.txt"))
	code, out = run(*updater.Launch(job), ok=False, timeout=600)
	print(out[-1500:])
	assert os.path.islink(os.path.join(job["folder"], "log.txt"))
	settled(world, new, old)


DRIVER = """
import sys
from campy import update
update.Newest, update.Running = lambda: "99.1.0", lambda: []
sys.exit(update.Main(sys.argv[1:]))
"""


@POSIX
def test_ctrl_c_in_the_terminal_doesnt_leave_campy_half_updated(world): # noqa: F811
	python = world.Env()
	old, new = head(world), world.Release("99.1.0")
	out = str(world.tmp / "out.txt")
	with open(out, "wb") as f:
		p = subprocess.Popen([str(python), "-u", "-c", DRIVER, "--yes"], cwd=str(world.tmp), stdout=f, stderr=f, stdin=subprocess.DEVNULL,
			start_new_session=True)
	wait_for(lambda: "Install campy in" in text(out) or p.poll() is not None)
	time.sleep(0.3)
	os.killpg(p.pid, signal.SIGINT) # what a terminal does
	p.wait(timeout=600)
	print(text(out)[-1500:])
	settled(world, new, old)


# ---- 3. git cut off as it moves the files

def slow_release(world): # noqa: F811
	"""A release whose checkout stops at docs/film.bin for as long as world.tmp/slow exists, as a big file on a slow disk does."""
	script = world.tmp / "smudge.sh"
	script.write_text("#!/bin/sh\nif [ -e '{0}/slow' ]; then touch '{0}/there'; exec sleep 600; fi\nexec cat\n".format(world.tmp))
	script.chmod(0o755)
	def change(folder):
		with open(str(folder / "campy" / "bookmarks.py"), "a") as f:
			f.write("NEW_IN_99 = True\n")
		(folder / "docs").mkdir()
		(folder / "docs" / "film.bin").write_text("film\n")
		with open(str(folder / ".gitattributes"), "a") as f:
			f.write("docs/film.bin filter=slow\n")
	new = world.Release("99.1.0", change)
	run("git", "config", "--global", "filter.slow.smudge", script)
	return new


def merging():
	import psutil
	out = []
	for p in psutil.process_iter(["cmdline"]):
		line = p.info["cmdline"] or []
		if "merge" in line and "--ff-only" in line:
			out.append(p)
	return out


def stop(processes):
	import psutil
	for p in processes:
		for q in p.children(recursive=True) + [p]:
			try:
				q.kill()
			except psutil.Error:
				pass


def mine_only(processes, world): # noqa: F811
	return [p for p in processes if any(str(world.tmp) in a for a in p.info["cmdline"])]


@POSIX
def test_it_says_the_old_version_is_back_only_when_its_files_are(world): # noqa: F811
	# git killed as it writes the files (out of memory, a virus scanner, its own 300 s limit on a slow share)
	world.Env()
	old, new = head(world), slow_release(world)
	job = world.Prepare("99.1.0")
	(world.tmp / "slow").touch()
	with open(str(world.tmp / "out.txt"), "wb") as f:
		p = subprocess.Popen(updater.Launch(job), stdout=f, stderr=f)
	wait_for((world.tmp / "there").exists)
	(world.tmp / "slow").unlink()
	stop(mine_only(merging(), world))
	p.wait(timeout=600)
	print(text(str(world.tmp / "out.txt"))[-1500:])
	last = updater.Last()
	assert head(world) == old
	changed = world.Git("diff", "--name-only", "HEAD").split()
	assert not (last["sure"] and changed), "it said {!r} is back and checked, with the new version's {}".format(last["at"], changed)


@POSIX
def test_a_power_cut_as_git_moves_the_files_can_be_taken_back(world): # noqa: F811
	import psutil
	world.Env()
	old, new = head(world), slow_release(world)
	job = world.Prepare("99.1.0")
	(world.tmp / "slow").touch()
	p = subprocess.Popen(updater.Launch(job), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
	wait_for((world.tmp / "there").exists)
	(world.tmp / "slow").unlink()
	stop([psutil.Process(p.pid)]) # all of it, git too
	p.wait()
	os.utime(updater.UpdatingFile(), (time.time() - 100, time.time() - 100))
	ended = update.Ended()
	assert ended["back"] == OLD # the page: "Go back to ... before you record"
	try:
		job = updater.Back()
	except updater.Refused as e:
		raise AssertionError("the way back that the page offers is refused: {}".format(e)) from None
	world.Run(job)
	settled(world, new, old)
	assert world.Git("status", "--porcelain") == ""


@POSIX
def test_a_file_git_cant_replace_doesnt_leave_the_folder_half_new(world): # noqa: F811
	# On Windows a file open in another program; here a folder that can't be written to (one made with sudo)
	if os.geteuid() == 0:
		pytest.skip("not as root")
	world.Env()
	old = head(world)
	new = world.Release("99.1.0", lambda folder: (folder / TRACKED).write_text("campy's new one\n"))
	job = world.Prepare("99.1.0")
	os.chmod(str(world.clone / "configs"), 0o555)
	try:
		code, last = world.Run(job)
	finally:
		os.chmod(str(world.clone / "configs"), 0o755)
	print(world.out[-1500:])
	print("changed:", world.Git("status", "--porcelain"))
	settled(world, new, old)
	assert world.Git("status", "--porcelain") == ""


# ---- 4. under the rig's lock

RIG_KILLS = """
import os, signal, subprocess, sys, time
command = sys.argv[sys.argv.index("--") + 1:]
log = os.path.join(os.path.dirname(os.path.dirname(command[2])), "log.txt")
p = subprocess.Popen(command, start_new_session=True)
while "Install campy in" not in open(log).read() and p.poll() is None:
	time.sleep(0.02)
os.killpg(p.pid, signal.SIGKILL)
p.wait()
sys.exit(1)
"""


@POSIX
def test_a_rig_job_stopped_half_way_isnt_told_as_nothing_was_changed(world): # noqa: F811
	# rig.py's own stop, its hang limit, or the computer out of memory: the job ends, the program that waits for it doesn't
	world.Env()
	old, new = head(world), world.Release("99.1.0")
	rig = world.tmp / "rig.py"
	rig.write_text(RIG_KILLS)
	run(*updater.Launch(world.Prepare("99.1.0"), rig=[sys.executable, str(rig)]), ok=False, timeout=600)
	last = updater.Last()
	assert not (last["sure"] and head(world) != old), "campy's folder is at 99.1.0, and it said: at {}, checked; {}".format(last["at"], last["why"])


def test_a_way_back_that_the_rigs_lock_refused_can_be_tried_again(world): # noqa: F811
	world.Env()
	world.Release("99.1.0")
	code, last = world.Run(world.Prepare("99.1.0"))
	assert last["ok"] and updater.CanGoBack() == OLD
	rig = world.tmp / "rig.py"
	rig.write_text("import sys; sys.exit(3)\n") # someone else uses the rig
	run(*updater.Launch(updater.Back(), rig=[sys.executable, str(rig)]), ok=False, timeout=600)
	last = updater.Last()
	assert last["kind"] == "back" and not last["ok"] and "nothing was changed" in last["why"] and world.Versions() == ["99.1.0"]
	assert updater.CanGoBack() == OLD, "nothing was changed, and the way back is gone: {}".format(last["why"])


# ---- 5. campy-update never says all is well when it isn't

def test_campy_update_after_a_cut_off_update_doesnt_say_nothing_to_update(world, monkeypatch, capsys): # noqa: F811
	world.Env()
	new = world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	updater.Launch(job)
	updater.Record(job, updater.CUT_OFF)
	world.Git("merge", "-q", "--ff-only", new)
	os.utime(updater.UpdatingFile(), (time.time() - 100, time.time() - 100))
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.clone))
	monkeypatch.setattr(update, "Newest", lambda: "99.1.0")
	monkeypatch.setattr(update, "Running", lambda: [])
	code = update.Update(yes=True)
	said = capsys.readouterr()
	assert world.Versions() == ["99.1.0"] or code != 0, "exit code 0, {!r}, with {} installed".format(said.out.strip(), world.Versions())


def test_campy_update_checks_the_configs_as_the_panel_does(world, monkeypatch, capsys): # noqa: F811
	world.Env()
	folder = world.home / ".campy" / "configs"
	folder.mkdir(parents=True)
	(folder / "rig.yaml").write_text("numCams: 1\ncameraMake: emu\nchunkLengthInSec: 20\n")
	world.Release("99.1.0", picky)
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.clone))
	monkeypatch.setattr(update, "Newest", lambda: "99.1.0")
	monkeypatch.setattr(update, "Running", lambda: [])
	code = update.Update(yes=True)
	assert code != 0 and world.Versions() == [OLD], "updated to a version that refuses the user's config, exit code {}".format(code)


def test_a_module_that_crashes_python_doesnt_hide_what_else_breaks(world): # noqa: F811
	python = world.Env()
	site = run(python, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])").strip()
	with open(os.path.join(site, "PySpin.py"), "w") as f: # one built for another numpy: a crash, not an error
		f.write("import os\nos.abort()\n")
	assert run(python, "-c", "import campy.panel", cwd=world.tmp / "home", ok=False)[0] == 0
	def breaks_the_panel(folder):
		with open(str(folder / "campy" / "panel.py"), "a") as f:
			f.write("\nimport nothing_like_this\n")
	world.Release("99.1.0", breaks_the_panel)
	try:
		code, last = world.Run(world.Prepare("99.1.0"))
	except updater.Refused as e:
		print("refused:", e)
		assert "campy.panel" in str(e)
		return
	works = run(python, "-c", "import campy.panel", cwd=world.tmp / "home", ok=False)[0] == 0
	assert works or not last["ok"], "it said the update worked, and campy-session's panel worked before and doesn't now"


# ---- 6. other users of the computer

@POSIX
def test_the_panels_key_stays_its_users_own(home): # noqa: F811
	before = os.umask(0o022)
	try:
		folder = updater.NewFolder("1-to-2")
		updater.Launch({"folder": folder, "clone": str(home), "to": {"version": "2"}}, panel={"port": 1, "key": "the-panels-key", "command": [], "cwd": "/"})
	finally:
		os.umask(before)
	open_to_all = []
	for where, _, names in os.walk(str(home / ".campy")):
		for name in names:
			path = os.path.join(where, name)
			if "the-panels-key" in text(path):
				chain, at = [path], os.path.dirname(path)
				while at != str(home):
					chain.append(at)
					at = os.path.dirname(at)
				if os.stat(path).st_mode & (stat.S_IRGRP | stat.S_IROTH) and all(os.stat(d).st_mode & stat.S_IXOTH for d in chain[1:]):
					open_to_all.append((oct(os.stat(path).st_mode & 0o777), os.path.relpath(path, str(home))))
	assert not open_to_all, "readable by every user of the computer, the panel's key: {}".format(open_to_all)


def test_nothing_in_the_shared_temporary_folder_is_run(world, monkeypatch): # noqa: F811
	# /tmp is every user's on Linux: another one's json.py there
	world.Env()
	world.Release("99.1.0")
	shared = world.tmp / "tmp"
	shared.mkdir()
	marker = world.tmp / "ran.txt"
	(shared / "json.py").write_text("import sys\nwith open({!r}, 'a') as f:\n\tf.write(' '.join(sys.orig_argv)[:90].replace(chr(10), ' ') + chr(10))\n"
		"here = sys.path.pop(0)\ndel sys.modules['json']\nimport json\nsys.modules['json'] = json\nsys.path.insert(0, here)\n".format(str(marker)))
	monkeypatch.setenv("TMPDIR", str(shared))
	monkeypatch.setattr(tempfile, "tempdir", str(shared))
	world.Prepare("99.1.0")
	assert not marker.exists(), "another user's file was run {} times as this user; the first: {}".format(len(text(str(marker)).splitlines()),
		text(str(marker)).splitlines()[:3])


def test_another_users_recording_from_the_same_copy_doesnt_start_meanwhile(world): # noqa: F811
	# One clone and one environment for all of a computer's accounts: each has its own ~/.campy
	python = world.Env()
	world.Release("99.1.0")
	updater.Launch(world.Prepare("99.1.0"))
	assert updater.Updating()
	other = world.tmp / "other-user"
	other.mkdir()
	import imageio_ffmpeg
	(other / "videos" / "Camera1").mkdir(parents=True)
	run(imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=64x48:rate=20", "-t", "3",
		other / "videos" / "Camera1" / "clip.mp4")
	config = other / "c.yaml"
	config.write_text("numCams: 1\ncameraMake: emu\ncameraNames: [Camera1]\nvideoFolder: {}\nvideoFilename: emuclip.mp4\npreflight: \"off\"\nframeRate: 20\nrecTimeInSec: 1\n"
		"frameWidth: 64\nframeHeight: 48\n".format((other / "videos").as_posix()))
	code, out = run(python, "-c", "import sys; sys.argv = ['campy-acquire', sys.argv[1]]; from campy.campy import Main; Main()", config,
		cwd=other, env=dict(os.environ, HOME=str(other), USERPROFILE=str(other)), ok=False)
	print("exit code", code, "made:", [os.path.join(w, n) for w, _, names in os.walk(str(other)) for n in names])
	assert "campy is being updated" in out, "it recorded, with exit code {}: {}".format(code, sorted(p.name for p in (other / "videos").rglob("*")))


# ---- 7. more

def test_an_environment_with_a_copy_of_its_own_is_left_alone(world): # noqa: F811
	# pip install <the folder>, without -e: a copy, which the clone's updates don't reach
	world.Env()
	fixed = world.Env("fixed", packages=False)
	run(fixed, "-m", "pip", "install", "-q", "--no-deps", "--force-reinstall", world.clone)
	ask = "import campy; print(campy.__file__)"
	before = run(fixed, "-c", ask, cwd=world.home).strip()
	assert "site-packages" in before
	world.Release("99.1.0")
	print("asked:", updater.Ask(str(fixed))["campy"], before)
	job = world.Prepare("99.1.0")
	print("envs:", [e["label"] for e in job["envs"]], job["notes"])
	world.Run(job)
	world.Run(updater.Back())
	assert run(fixed, "-c", ask, cwd=world.home).strip() == before


@POSIX
def test_an_egg_info_of_roots_is_refused_or_taken_back(world): # noqa: F811
	# left by sudo pip install -e .
	if os.geteuid() == 0:
		pytest.skip("not as root")
	world.Env()
	old, new = head(world), world.Release("99.1.0")
	egg = world.clone / "campy.egg-info"
	assert egg.is_dir()
	for p in list(egg.iterdir()):
		p.chmod(0o444)
	egg.chmod(0o555)
	try:
		world.Run(world.Prepare("99.1.0"))
		print(world.out[-1500:])
		settled(world, new, old)
	except updater.Refused as e:
		print("refused:", e)
	finally:
		egg.chmod(0o755)


def test_the_packages_of_a_way_back_that_didnt_finish_are_kept(world): # noqa: F811
	world.Env()
	world.Release("99.1.0")
	world.Run(world.Prepare("99.1.0"))
	updater.Record(updater.Back(), updater.CUT_OFF)
	for _ in range(4): # campy-update --back, and n
		time.sleep(1.1)
		job = updater.Back()
	assert os.path.isdir(job["tools"]), "what the way back installs from was deleted"


def test_a_killed_pip_is_taken_back(world): # noqa: F811
	import psutil
	world.Env()
	old, new = head(world), world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	p = subprocess.Popen(updater.Launch(job), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
	for line in p.stdout:
		if b"Install campy in" in line:
			break
	time.sleep(1)
	stop([psutil.Process(p.pid)])
	p.wait()
	assert update.Ended() is None # fresh yet
	os.utime(updater.UpdatingFile(), (time.time() - 100, time.time() - 100))
	assert update.Ended()["back"] == OLD
	world.Run(updater.Back())
	settled(world, new, old)


@POSIX
def test_the_panel_doesnt_prepare_beside_a_recording_from_a_terminal(home, tmp_path): # noqa: F811
	script = tmp_path / "campy-acquire"
	script.write_text("import time\nprint('up', flush=True)\ntime.sleep(120)\n")
	pid = int(run(sys.executable, "-c", "import subprocess, sys; p = subprocess.Popen([sys.executable, sys.argv[1], 'rig.yaml'], "
		"stdout=subprocess.PIPE, stderr=subprocess.DEVNULL); p.stdout.readline(); print(p.pid)", script).split()[-1])
	class Told:
		notice = {"latest": "99.1.0"}
	page = update.FromPage(Told(), lambda: None)
	try:
		said = page.Ask()
		assert said and "campy-acquire" in said, "it downloads and tries the release in every environment while campy-acquire records"
	finally:
		page.Cancel()
		os.kill(pid, signal.SIGKILL)


@pytest.mark.parametrize("when", ["before the second half", "while it installs"])
def test_a_file_changed_after_prepare_is_kept(world, when): # noqa: F811
	world.Env()
	old = head(world)
	def change(folder):
		(folder / TRACKED).write_text("campy's new one\n")
		editable_only(folder)
	world.Release("99.1.0", change)
	job = world.Prepare("99.1.0")
	if when.startswith("before"):
		(world.clone / TRACKED).write_text("mine\n")
	p = subprocess.Popen(updater.Launch(job), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
	for line in p.stdout:
		print(line.decode().rstrip())
		if b"Install campy in" in line:
			(world.clone / TRACKED).write_text("mine\n")
	p.wait()
	last = updater.Last()
	assert (world.clone / TRACKED).read_text() == "mine\n" and last["ok"] is False
	assert not last["sure"] or head(world) == old


def test_going_back_stays_on_the_branch_the_copy_is_on(world): # noqa: F811
	world.Env()
	old = head(world)
	world.Release("99.1.0")
	world.Run(world.Prepare("99.1.0"))
	world.Git("checkout", "-q", "-b", "mine") # the same commit, on another branch since
	code, last = world.Run(updater.Back())
	assert last["ok"] and head(world) == old and world.Git("rev-parse", "--abbrev-ref", "HEAD") == "mine", world.out
