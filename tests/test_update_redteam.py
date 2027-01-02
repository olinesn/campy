"""
campy/updater.py's promises, attacked: each test here is one way in which the update broke one of them, found by a red
team before its pull request was ready (29 December 2026). The ones that held then are here too. Those about files in the
user's own campy folder went with the code that moved it from one version to the next: since then each version has a folder of
its own, and every test checks that the user's is untouched (tests/test_updater.py's World.Untouched).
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
from test_updater import OLD, WINDOWS, cut_off, picky, run, source, stale, wheels, world # noqa: F401 (fixtures)

pytestmark = pytest.mark.heavy
POSIX = pytest.mark.skipif(WINDOWS, reason="signals, a shell script or file modes, as on Linux and macOS")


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


def settled(world): # noqa: F811
	"""The promise, whatever happened: every environment has the new version, or every one the old, and that is what is said."""
	last = updater.Last(str(world.clone))
	state = {"history": {k: last.get(k) for k in ("ok", "sure", "at", "why")}, "runs": world.Runs(), "installed": world.Versions()}
	good = last["ok"] and last["at"] == "99.1.0" and set(world.Runs()) == {"99.1.0"} and set(world.Versions()) == {"99.1.0"} or \
		last["sure"] and last["at"] == OLD and set(world.Runs()) == {"clone"} and set(world.Versions()) == {OLD}
	assert good, "neither the new version nor the old: {}".format(json.dumps(state))


def stop(processes):
	import psutil
	for p in processes:
		for q in p.children(recursive=True) + [p]:
			try:
				q.kill()
			except psutil.Error:
				pass


# ---- 2. a failure while it goes back, or tells: the old version is back all the same

@POSIX
def test_output_that_nobody_reads_any_more_doesnt_leave_campy_half_updated(world): # noqa: F811
	# campy-update --yes | head -3, or a tee that ended
	world.Env()
	world.Env("live")
	world.Release("99.1.0")
	p = subprocess.Popen(updater.Launch(world.Prepare("99.1.0")), stdout=subprocess.PIPE, stderr=open(str(world.tmp / "err.txt"), "wb"))
	for line in p.stdout:
		if b"Use campy 99.1.0 in" in line:
			break
	p.stdout.close()
	p.wait(timeout=600)
	print(text(str(world.tmp / "err.txt"))[-1500:])
	settled(world)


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
	world.Env("live")
	world.Release("99.1.0")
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
	settled(world)


DRIVER = """
import sys
from campy import update
update.Newest, update.Running = lambda: "99.1.0", lambda: []
sys.exit(update.Main(sys.argv[1:]))
"""


@POSIX
def test_ctrl_c_in_the_terminal_doesnt_leave_campy_half_updated(world): # noqa: F811
	python = world.Env(packages=True)
	world.Release("99.1.0")
	out = str(world.tmp / "out.txt")
	with open(out, "wb") as f:
		p = subprocess.Popen([str(python), "-u", "-c", DRIVER, "--yes"], cwd=str(world.tmp), stdout=f, stderr=f, stdin=subprocess.DEVNULL,
			start_new_session=True)
	wait_for(lambda: "Use campy 99.1.0 in" in text(out) or p.poll() is not None)
	time.sleep(0.3)
	os.killpg(p.pid, signal.SIGINT) # what a terminal does
	p.wait(timeout=600)
	print(text(out)[-1500:])
	settled(world)


# ---- 4. under the rig's lock

RIG_KILLS = """
import os, signal, subprocess, sys, time
command = sys.argv[sys.argv.index("--") + 1:]
log = os.path.join(os.path.dirname(command[2]), "log.txt")
p = subprocess.Popen(command, start_new_session=True)
while "Use campy 99.1.0 in" not in open(log).read() and p.poll() is None:
	time.sleep(0.02)
os.killpg(p.pid, signal.SIGKILL)
p.wait()
sys.exit(1)
"""


@POSIX
def test_a_rig_job_stopped_half_way_isnt_told_as_nothing_was_changed(world): # noqa: F811
	# rig.py's own stop, its hang limit, or the computer out of memory: the job ends, the program that waits for it doesn't
	world.Env()
	world.Env("live")
	world.Release("99.1.0")
	rig = world.tmp / "rig.py"
	rig.write_text(RIG_KILLS)
	run(*updater.Launch(world.Prepare("99.1.0"), rig=[sys.executable, str(rig)]), ok=False, timeout=600)
	last, runs = updater.Last(str(world.clone)), world.Runs()
	assert not last["sure"] or runs == ["clone"] * 2 and last["at"] == OLD, "the environments run {}, and it said: at {}, whole; {}".format(runs,
		last["at"], last["why"])
	assert last["sure"] or updater.Unfinished(str(world.clone))


def test_a_way_back_that_the_rigs_lock_refused_can_be_tried_again(world): # noqa: F811
	world.Env()
	world.Release("99.1.0")
	code, last = world.Run(world.Prepare("99.1.0"))
	assert last["ok"] and updater.Before(world.now)["version"] == OLD
	rig = world.tmp / "rig.py"
	rig.write_text("import sys; sys.exit(3)\n") # someone else uses the rig
	code, last = world.Run(world.Back(), rig=[sys.executable, str(rig)])
	assert last["kind"] == "back" and not last["ok"] and "nothing was changed" in last["why"] and world.Runs() == ["99.1.0"]
	before = updater.Before(world.now)
	assert before and before["version"] == OLD, "nothing was changed, and the way back is gone: {}".format(last["why"])


# ---- 5. campy-update never says all is well when it isn't

def test_campy_update_after_a_cut_off_switch_doesnt_say_nothing_to_install(world, monkeypatch, capsys): # noqa: F811
	first, _ = world.Env(), world.Env("live")
	world.Release("99.1.0")
	cut_off(world, world.Prepare("99.1.0"), first)
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.Folder("99.1.0"))) # typed in the environment that has it
	monkeypatch.setattr(update, "Newest", lambda: "99.1.0")
	monkeypatch.setattr(update, "Running", lambda: [])
	code = update.Update(yes=True)
	said = capsys.readouterr()
	assert code != 0 and "didn't finish" in said.err and "campy-update --use " + OLD in said.err, "exit code {}, {!r}, with {}".format(code,
		said.out.strip(), world.Runs())


def test_campy_update_checks_the_configs_as_the_panel_does(world, monkeypatch, capsys): # noqa: F811
	world.Env(packages=True)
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
	python = world.Env(packages=True)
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
		updater.Launch({"folder": folder, "from": {"folder": str(home)}, "to": {"folder": str(home), "version": "2"}, "side": "to"}, panel={"port": 1, "key": "the-panels-key", "command": [], "cwd": "/"})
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
	python = world.Env(packages=True)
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
	fixed = world.Env("fixed")
	run(fixed, "-m", "pip", "install", "-q", "--no-deps", "--force-reinstall", world.clone)
	ask = "import campy; print(campy.__file__)"
	before = run(fixed, "-c", ask, cwd=world.home).strip()
	assert "site-packages" in before
	world.Release("99.1.0")
	print("asked:", updater.Ask(str(fixed))["campy"], before)
	job = world.Prepare("99.1.0")
	print("envs:", [e["label"] for e in job["envs"]], job["notes"])
	world.Run(job)
	world.Run(world.Back())
	assert run(fixed, "-c", ask, cwd=world.home).strip() == before


@POSIX
def test_an_egg_info_of_roots_is_refused_or_works(world): # noqa: F811
	# left by sudo pip install -e . : going back to that folder would need to write there
	if os.geteuid() == 0:
		pytest.skip("not as root")
	world.Env()
	world.Release("99.1.0")
	egg = world.clone / "campy.egg-info"
	assert egg.is_dir()
	for p in list(egg.iterdir()):
		p.chmod(0o444)
	egg.chmod(0o555)
	try:
		world.Run(world.Prepare("99.1.0"))
		print(world.out[-1500:])
		settled(world)
	except updater.Refused as e:
		print("refused:", e)
		assert world.Runs() == ["clone"]
	finally:
		egg.chmod(0o755)


def test_the_folder_of_a_switch_that_didnt_finish_is_kept(world): # noqa: F811
	first, _ = world.Env(), world.Env("live")
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	cut_off(world, job, first)
	job["envs"][0]["adds"]["wheels"] = os.path.join(job["folder"], "packages-1", "wheels")
	os.makedirs(job["envs"][0]["adds"]["wheels"])
	updater.Begin(updater.Toward(job, "to")) # tried again, with the packages of the first one
	for _ in range(updater.KEEP + 1): # campy-update --back, and n
		world.Back()
	assert os.path.isdir(job["envs"][0]["adds"]["wheels"]), "what finishing it needs was deleted"
	assert os.path.isfile(os.path.join(job["folder"], "job.json")) and updater.Unfinished(str(world.clone)), "what says that it didn't finish was deleted"


def test_a_killed_pip_is_taken_back(world, monkeypatch): # noqa: F811
	import psutil
	world.Env()
	world.Env("live")
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	p = subprocess.Popen(updater.Launch(job), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
	for line in p.stdout:
		if b"in the environment live" in line:
			break
	time.sleep(0.5)
	stop([psutil.Process(p.pid)])
	p.wait()
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.clone))
	assert update.Ended() is None # fresh yet
	stale(*updater.Both(job))
	ended = update.Ended()
	assert ended is not None and ended["back"]["version"] == OLD
	world.Run(world.Back())
	settled(world)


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
