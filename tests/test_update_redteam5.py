"""
campy/updater.py's promises, attacked a fifth time (1 January 2027), on the design with a folder for each version: ten ways in which
that broke one of them. Four had one cause: a way back was a job of its own, with the two versions changed about. Then what a
design review of the same day found.
"""

import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile

import psutil
import pytest

try:
	import pty
	import resource
except ImportError: # Windows
	pty = resource = None

from campy import manifest, session, update, updater
from test_emu import write_clip
from test_panel import call, raw, stub_panel
from test_session import home # noqa: F401 (a fixture)
from test_update_crashes import everything_of
from test_update_redteam import POSIX
from test_update_redteam2 import STARTER, site_of, wait_for
from test_update_redteam3 import package
from test_update_redteam4 import NO_ROOM, THE_WAY_BACK_STARTS, TROUBLE, broken_with_a_new_package, slow_to_load
from test_updater import OLD, WINDOWS, broken_once_installed, cut_off, editable_only, in_pip, installing, needs, run, says, source, stale, wheels, world # noqa: F401 (fixtures)

pytestmark = pytest.mark.heavy


# ---- contract, 1: a way back that is cut off, or fails, leaves the unchecked version in use

# The first pip install -e does its work; the second, the way back's, fails at once, with pip's own words; the third works again
FAILS_ONCE = """if left:
		open(flag, "w").write(str(left - 1))
		if left == 1:
			print("ERROR: Could not install packages due to an OSError: [Errno 13] Permission denied", flush=True)
			os._exit(1)"""


def checking(status):
	return any(x["text"].startswith("Check") and x["state"] == "now" for x in status["steps"])


@POSIX
def test_stop_in_the_check_and_a_power_cut_as_it_goes_back_is_still_said_to_be_unfinished(world, monkeypatch): # noqa: F811
	python = world.Env()
	(world.home / "Desktop").mkdir()
	world.Release("99.1.0", slow_to_load)
	job = world.Prepare("99.1.0")
	there = in_pip(world, python, THE_WAY_BACK_STARTS, times=2)
	with installing(world, job, python) as (url, p, opened):
		says(url, checking)
		assert call(url, "/stop", {}) == (200, {"ok": True}) # "Stop, and stay with <OLD>"
		t0 = time.monotonic()
		while not os.path.exists(there): # the way back's pip has started, and changed nothing yet
			assert p.poll() is None and time.monotonic() - t0 < 120
			time.sleep(0.05)
		for pid in everything_of(p.pid): # the computer goes off
			try:
				os.kill(pid, signal.SIGKILL)
			except ProcessLookupError:
				pass
		p.wait()
	stale(*updater.Both(job))
	os.remove(str(world.tmp / "in-pip"))
	assert world.Runs() == ["99.1.0"] # which nobody has checked, and somebody said no to
	icons = [path.name for path in (world.home / "Desktop").iterdir()]
	assert icons, "not this test's subject"
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.Folder("99.1.0"))) # the panel that is opened now
	page, why = update.Ended(), update.Halfway()
	print("page:", page, "| history:", updater.Last(str(world.clone)), "| icons before:", icons, "after:",
		[path.name for path in (world.home / "Desktop").iterdir()])
	assert why and page and not page["sure"], "C2, C3: 'Stop, and stay with {}' was pressed, the computer went off as it went back, campy " \
		"99.1.0 is in use with its check never passed, and campy says that nothing is unfinished (the page: {})".format(OLD, page)


@POSIX
def test_the_command_that_the_installer_tells_to_type_finds_something_to_finish(world): # noqa: F811
	python = world.Env()
	(world.home / "Desktop").mkdir()
	world.Release("99.1.0", slow_to_load)
	job = world.Prepare("99.1.0")
	in_pip(world, python, FAILS_ONCE, times=2)
	with open(str(world.tmp / "installer.txt"), "wb") as f: # in a terminal, as campy-update runs it
		p = subprocess.Popen(updater.Launch(job), stdout=f, stderr=f, stdin=subprocess.DEVNULL)
	t0 = time.monotonic()
	while not checking(updater.Read(os.path.join(job["folder"], "status.json")) or {"steps": []}):
		assert p.poll() is None and time.monotonic() - t0 < 120
		time.sleep(0.05)
	os.kill(updater.Read(os.path.join(job["folder"], "begun"))["pid"], signal.SIGKILL) # the work dies (no memory left, say)
	code = p.wait(timeout=300)
	said = (world.tmp / "installer.txt").read_text()
	print(said[-1500:])
	assert code == 1 and world.Runs() == ["99.1.0"]
	assert "To finish it:  " + updater.BackCommand(str(world.Folder("99.1.0"))) in said # it says itself that it isn't finished
	icons = [path.name for path in (world.home / "Desktop").iterdir()]
	code, out = run(python, updater.BackFile(), "--back", str(world.Folder("99.1.0")), "--yes", cwd=world.home, ok=False, timeout=600)
	print("the command that it told:", code, out, "icons:", icons)
	assert "There is no version to go back to" not in out, "C3: 'To finish it' names a command that says: {} (the desktop has {})".format(
		out.strip(), icons)


# ---- contract, 2: "back" after a way back that was cut off

@POSIX
@pytest.mark.parametrize("way", ["the guide's command", "the icon", "the panel's page"])
def test_back_means_the_version_that_was_in_use_also_after_a_way_back_that_was_cut_off(world, monkeypatch, way): # noqa: F811
	first, live = world.Env(), world.Env("live")
	(world.home / "Desktop").mkdir()
	world.Release("99.1.0", slow_to_load)
	job = world.Prepare("99.1.0")
	there = in_pip(world, live, THE_WAY_BACK_STARTS, times=2)
	with installing(world, job, first) as (url, p, opened):
		says(url, lambda s: any(x["text"].startswith("Check") and x["state"] == "now" for x in s["steps"]))
		assert call(url, "/stop", {}) == (200, {"ok": True}) # "Stop, and stay with <OLD>"
		t0 = time.monotonic()
		while not os.path.exists(there): # it goes back: the first environment is done, the second's pip has started
			assert p.poll() is None and time.monotonic() - t0 < 120
			time.sleep(0.05)
		for pid in everything_of(p.pid): # the computer goes off
			try:
				os.kill(pid, signal.SIGKILL)
			except ProcessLookupError:
				pass
		p.wait()
	stale(*updater.Both(job))
	os.remove(str(world.tmp / "in-pip"))
	assert world.Runs() == ["clone", "99.1.0"] and updater.Unfinished(str(world.clone))
	if way == "the guide's command": # docs/install.md: "wait for Done: campy <OLD> is in use"
		code, out = run(first, updater.BackFile(), "--back", "--yes", cwd=world.home, ok=False, timeout=600)
		print(code, out)
		assert code == 0 and world.Runs() == ["clone", "clone"], "C3: 'updater.py --back' went to the new version, which was never in use " \
			"before nor checked: the environments run {}: {}".format(world.Runs(), out.strip()[-300:])
	elif way == "the panel's page":
		monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.clone))
		page = update.Ended()
		print(page, update.Chosen(back=True))
		assert page["back"]["version"] == OLD, "C2, C3: the page says 'press Go back to {} before you record', after a switch from {} " \
			"that was stopped".format(page["back"]["version"], OLD)
	else:
		icon = subprocess.Popen([str(first), updater.BackFile(), "--installer", "--no-browser"], cwd=str(world.home), stdout=subprocess.DEVNULL,
			stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
		try:
			wait_for(updater.Open)
			status = says(updater.Open(), lambda s: s["state"] == "choose")[-1]["updating"]
		finally:
			icon.kill()
			icon.wait()
		print([c["label"] for c in status["choices"]], status["text"])
		assert "go back to 99.1.0: you recorded with it before" not in status["text"], "C11: the icon's page advises the version that nobody " \
			"ever recorded with: {} {}".format(status["text"], [c["label"] for c in status["choices"]])


# ---- contract, 3: the package that the new version needs, once it is finished after all

# In the environments' own pip, while the flag is there. It only waits: the second one's as it is about to add the new package, and
# then the first one's, as it is about to go back
PIP_WAITS = """
import os, sys, time
flag, there, what = {flag!r}, {there!r}, {what!r}
if os.path.exists(flag) and "install" in sys.orig_argv and ("-e" in sys.orig_argv) is (what == "back") and \\
		(what == "adds" or os.path.exists(there + "-adds")):
	open(there + "-" + what, "w").close()
	time.sleep(600)
"""


def adds(folder):
	needs("campynewdep")(folder)
	with open(str(folder / "campy" / "bookmarks.py"), "a") as f:
		f.write("import campynewdep\n")


@POSIX
def test_finishing_a_switch_after_a_way_back_that_was_cut_off_adds_what_it_needs(world): # noqa: F811
	first, live = world.Env(), world.Env("live")
	world.Wheel("campynewdep", "1.0")
	world.Release("99.1.0", adds)
	job = world.Prepare("99.1.0")
	assert [env["adds"]["packages"] for env in job["envs"]] == [{"campynewdep": "1.0"}] * 2
	flag, there = str(world.tmp / "pip-waits"), str(world.tmp / "pip-is-there")
	open(flag, "w").close()
	for python, what in ((first, "back"), (live, "adds")):
		with open(os.path.join(site_of(python), "waits.py"), "w") as f:
			f.write(PIP_WAITS.format(flag=flag, there=there, what=what))
		with open(os.path.join(site_of(python), "waits.pth"), "w") as f:
			f.write("import waits\n")
	def waits(name, p):
		t0 = time.monotonic()
		while not os.path.exists(name):
			assert p.poll() is None and time.monotonic() - t0 < 120
			time.sleep(0.05)
	with installing(world, job, first) as (url, p, opened):
		waits(there + "-adds", p) # the first environment has the new version and its package, the second nothing yet
		assert call(url, "/stop", {}) == (200, {"ok": True})
		waits(there + "-back", p) # the first one's pip has started to take it back
		for pid in everything_of(p.pid): # the computer goes off
			try:
				os.kill(pid, signal.SIGKILL)
			except ProcessLookupError:
				pass
		p.wait()
	stale(*updater.Both(job))
	os.remove(flag)
	assert updater.Unfinished(str(world.clone)), world.Runs()
	icon = subprocess.Popen([str(first), updater.BackFile(), "--installer", "--no-browser"], cwd=str(world.home), stdout=subprocess.DEVNULL,
		stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
	try:
		wait_for(updater.Open)
		url = updater.Open()
		status = says(url, lambda s: s["state"] == "choose")[-1]["updating"]
		new, = [c for c in status["choices"] if c["version"] == "99.1.0"]
		assert call(url, "/choose", {"folder": new["folder"]}) == (200, {"ok": True})
		says(url, lambda s: s["state"] != "choose", timeout=60) # the question is gone, and it works
		status = says(url, lambda s: s["state"] in ("done", "choose"))[-1]["updating"]
	finally:
		icon.kill()
		icon.wait()
	print({k: status.get(k) for k in ("state", "title", "text", "why", "notes")})
	assert world.Runs() == ["99.1.0"] * 2
	works = [run(python, "-P", "-c", "import campy.bookmarks", ok=False) for python in (first, live)]
	assert [code for code, _ in works] == [0, 0], "C3: the switch to 99.1.0 was finished ('{}. {}') without the package it needs, whose wheel " \
		"is there ({}): {}".format(status["title"], status.get("text"), os.listdir(job["envs"][1]["adds"]["wheels"]),
		works[1][1].strip().splitlines()[-1:])


HOOK = """
import os, sys
trouble, begins, once = {trouble!r}, {begins!r}, {once!r}
if "install" in sys.orig_argv and "--dry-run" not in sys.orig_argv:
	if begins and not os.path.exists(once) and any(a.startswith("campynewdep==") for a in sys.orig_argv):
		open(once, "w").close()
		open(trouble, "w").close()
	if os.path.exists(trouble):
		print("ERROR: Could not install packages due to an OSError: [Errno 13] Permission denied", flush=True)
		os._exit(1)
"""


@pytest.mark.alone # an answer to its question waits until no campy program runs on the computer
def test_a_way_back_that_failed_once_changes_nothing_of_what_the_two_choices_mean(world): # noqa: F811
	# No power cut: somebody presses Go back, that fails, the cause is mended, and they finish the switch after all
	first, live = world.Env(), world.Env("live")
	world.Wheel("campynewdep", "1.0")
	world.Release("99.1.0", adds)
	job = world.Prepare("99.1.0")
	trouble = str(world.tmp / "trouble")
	for python, begins in ((first, False), (live, True)):
		with open(os.path.join(site_of(python), "trouble.py"), "w") as f:
			f.write(HOOK.format(trouble=trouble, begins=begins, once=str(world.tmp / "once")))
		with open(os.path.join(site_of(python), "trouble.pth"), "w") as f:
			f.write("import trouble\n")
	wrong = []
	with installing(world, job, first) as (url, p, opened):
		one = says(url, lambda s: s["state"] == "choose")[-1]["updating"]
		print("FIRST:", one["title"], [c["label"] for c in one["choices"]], one["text"][-130:], world.Runs())
		assert call(url, "/choose", {"folder": str(world.clone)}) == (200, {"ok": True})
		try: # it may ask again at once
			says(url, lambda s: s["state"] != "choose" or s["why"] != one["why"], timeout=60)
		except AssertionError:
			pass
		two = says(url, lambda s: s["state"] == "choose")[-1]["updating"]
		print("SECOND:", two["title"], [c["label"] for c in two["choices"]], two["text"][-130:], two.get("why"), world.Runs())
		if "go back to 99.1.0: you recorded with it before" in two["text"]:
			wrong.append("the question advises the new version")
		os.remove(trouble)
		assert call(url, "/choose", {"folder": str(world.Folder("99.1.0"))}) == (200, {"ok": True})
		says(url, lambda s: s["state"] != "choose", timeout=60)
		try:
			p.wait(timeout=120)
		except Exception:
			print("STILL OPEN:", says(url, lambda s: True)[-1]["updating"])
	last = updater.Last(str(world.clone))
	works = [run(python, "-P", "-c", "import campy.bookmarks", ok=False) for python in (first, live)]
	print("END:", world.Runs(), {k: last.get(k) for k in ("ok", "sure", "at", "why", "lost")}, [(c, o.strip()[-90:]) for c, o in works])
	if [c for c, _ in works] != [0, 0]:
		wrong.append("99.1.0 is in without its package")
	assert not wrong, wrong


# ---- contract, 4: how it ended, in words

def test_the_icons_page_doesnt_say_that_all_is_in_order_when_the_check_found_otherwise(world): # noqa: F811
	python = world.Env()
	world.Wheel("campynewdep", "1.0")
	world.Release("99.1.0", broken_with_a_new_package) # what is wrong shows only once the package is in
	job = world.Prepare("99.1.0")
	assert "campy.bookmarks" in job["envs"][0]["works"]
	cut_off(world, job)
	run(python, "-m", "pip", "uninstall", "-q", "-y", "campy") # as pip takes the old one out before it puts the new one in
	icon = subprocess.Popen([str(python), updater.BackFile(), "--installer", "--no-browser"], cwd=str(world.home), stdout=subprocess.DEVNULL,
		stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
	try:
		wait_for(updater.Open)
		url = updater.Open()
		says(url, lambda s: s["state"] == "choose")
		assert call(url, "/choose", {"folder": str(world.Folder("99.1.0"))}) == (200, {"ok": True})
		says(url, lambda s: s["state"] != "choose", timeout=60) # the question is gone, and it works
		status = says(url, lambda s: s["state"] in ("done", "choose"))[-1]["updating"]
	finally:
		icon.kill()
		icon.wait()
	page = {k: status.get(k) for k in ("state", "title", "text", "why", "notes")}
	works, out = run(python, "-P", "-c", "import campy.bookmarks", ok=False)
	print(page, out.strip()[-200:])
	assert works != 0 and any("campy.bookmarks" in note for note in updater.Last(str(world.clone))["lost"])
	assert "in order" not in (status.get("text") or ""), "C2, C11: the check found that campy.bookmarks worked before and doesn't now, and the " \
		"icon's page says: {}".format(page)


def test_the_terminal_doesnt_say_that_it_works_as_before_when_something_doesnt(world): # noqa: F811
	world.Env(packages=True)
	config = world.tmp / "rig.yaml"
	config.write_text("numCams: 1\ncameraMake: emu\nframeRate: 20\n")
	world.Release("99.1.0", broken_once_installed)
	job = world.Prepare("99.1.0", configs=[str(config)])
	assert job["configs"] == [str(config)]
	config.write_text("numCams: 1\ncameraMake: emu\nframeRat: 20\n") # edited, with a slip, while "Use campy 99.1.0 now?" waits
	code, last = world.Run(job)
	print(world.out[-1500:])
	assert code == 1 and last["at"] == OLD and last["lost"]
	told = world.out.split("is not in use.")[-1] # how it ended
	assert "This worked before and doesn't now" in told
	assert "works as before" not in told, "C2: in one breath: {}".format(told.strip())


# ---- contract, 5: the key on the browser's command line

@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux: everybody may read /proc/<pid>/cmdline")
def test_nobody_else_can_read_the_installers_key(world): # noqa: F811
	python = world.Env()
	world.Release("99.1.0")
	cut_off(world, world.Prepare("99.1.0"), python)
	# The browser: a program that is started with what it is to open, and stays open
	browser, started = world.tmp / "browser", world.tmp / "browser-pid"
	browser.write_text("#!/bin/sh\necho $$ > '{}.part'\nmv '{}.part' '{}'\nsleep 600\n".format(started, started, started))
	browser.chmod(0o755)
	env = dict(os.environ, BROWSER="{} %s &".format(browser)) # as webbrowser takes it: & for one that stays open
	icon = subprocess.Popen([str(python), updater.BackFile(), "--installer"], cwd=str(world.home), env=env, stdout=subprocess.DEVNULL,
		stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
	shown = None
	try:
		wait_for(started.exists)
		shown = psutil.Process(int(started.read_text()))
		url = updater.Open()
		key = url.split("?t=")[1]
		says(url, lambda s: s["state"] == "choose")
		line, mode = shown.cmdline(), os.stat("/proc/{}/cmdline".format(shown.pid)).st_mode
		print(line, stat.filemode(mode), "installer.json:", stat.filemode(os.stat(updater.InstallerFile()).st_mode))
		assert mode & stat.S_IROTH # what ps shows to everybody
		taken = next((arg for arg in line if arg.startswith("http")), None)
		pressed = taken and "?t=" in taken and call(taken, "/choose", {"folder": str(world.clone)}) # as another user's program, with what it read there
		assert not any(key in arg for arg in line), "C9: the installer's key is on the browser's command line, for every user of this " \
			"computer to read: {}; with it, the button was pressed: {}".format(line, pressed)
		# What is there opens the page once, for the browser it was made for
		address, = [arg for arg in line if arg.startswith("http")]
		with urllib.request.urlopen(address, timeout=10) as r:
			assert r.url == url and "campy installer" in r.read().decode()
		with pytest.raises(urllib.error.HTTPError, match="403"):
			urllib.request.urlopen(address, timeout=10)
	finally:
		if shown is not None:
			for p in shown.children(recursive=True) + [shown]:
				p.kill()
		icon.kill()
		icon.wait()


# ---- lifecycle, 1: Ctrl-C in the icon's window

# pip takes its time, before it has changed anything
SLOW = """if left:
		open(flag, "w").write("0")
		open(there, "w").close()
		while not os.path.exists(there + "-goes-on"):
			time.sleep(0.05)"""


@POSIX
@pytest.mark.alone # a recording: the other tests' installers look for one
def test_ctrl_c_in_the_icons_window_lets_no_recording_start_under_the_switch(world): # noqa: F811
	rec, live = world.Env(packages=True), world.Env("live")
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	cut_off(world, job, live)
	assert world.Runs() == ["clone", "99.1.0"] and updater.Unfinished(str(world.clone))
	videos = world.tmp / "videos"
	(videos / "Camera0").mkdir(parents=True)
	write_clip(str(videos / "Camera0" / "clip.mp4"), frames=10)
	config = world.tmp / "c.yaml"
	config.write_text("numCams: 1\ncameraMake: emu\nvideoFilename: emuclip.mp4\nframeRate: 20\nrecTimeInSec: 600\ngpuID: -1\n"
		"displayFrameRate: 0\npreflight: \"off\"\nvideoFolder: {}\n".format(videos.as_posix()))
	there = in_pip(world, rec, SLOW)
	pid, window = pty.fork() # the icon's terminal, with its installer in it
	if pid == 0:
		try:
			os.execv(str(live), [str(live), updater.BackFile(), "--installer", "--no-browser"])
		finally:
			os._exit(1)
	recording = None
	try:
		wait_for(updater.Open)
		url = updater.Open()
		status = says(url, lambda s: s["state"] == "choose")[-1]["updating"]
		finish, = [c for c in status["choices"] if c["version"] == "99.1.0"]
		assert call(url, "/choose", {"folder": finish["folder"]}) == (200, {"ok": True})
		wait_for(lambda: os.path.exists(there)) # pip is at work in the recording environment
		assert updater.Updating()
		folder, = [path for path in updater.Inside(updater.Folder()) if os.path.exists(os.path.join(path, "begun"))]
		work = updater.Read(os.path.join(folder, "begun"))["pid"]
		# Just after the work has said that it runs, which it does every 5 s
		wait_for(lambda: (updater.Read(updater.UpdatingFile()) or {}).get("pid") == work and time.time() - updater.Read(updater.UpdatingFile())["beat"] < 0.3)
		os.write(window, b"\x03") # Ctrl-C
		t0, free = time.monotonic(), False
		while time.monotonic() - t0 < 2 and not free:
			free = updater.Updating() is None
			time.sleep(0.01)
		assert psutil.Process(work).is_running() # and the work goes on, as it should
		recording = psutil.Process(int(run(sys.executable, "-c", STARTER, rec, os.path.join(os.path.dirname(str(rec)), "campy-acquire"), config,
			cwd=world.tmp).split()[-1])) # somebody starts one, in another terminal
		def over():
			return not recording.is_running() or recording.status() == psutil.STATUS_ZOMBIE
		wait_for(lambda: over() or list(videos.glob("2*/**/*.mp4")))
		records = not over()
		open(there + "-goes-on", "w").close()
		t0 = time.monotonic()
		while time.monotonic() - t0 < 60 and world.Runs()[0] == "clone":
			time.sleep(0.5)
		runs = world.Runs()
		print(json.dumps({"the sign was gone": free, "it records": records, "still": not over(), "runs": runs}), (world.tmp / "rec.txt").read_text()[-800:])
		assert not records or runs[0] == "clone", "C5: after Ctrl-C in the icon's window the switch went on without its sign: campy-acquire started, and " \
			"campy was switched in its own environment while it recorded"
	finally:
		for p in [recording] + recording.children(recursive=True) if recording is not None and recording.is_running() else []:
			try:
				p.kill()
			except psutil.Error:
				pass
		for p in everything_of(pid):
			try:
				os.kill(p, signal.SIGKILL)
			except ProcessLookupError:
				pass
		begun = [updater.Read(os.path.join(path, "begun")) for path in updater.Inside(updater.Folder())]
		for p in [b["pid"] for b in begun if b]: # its own group: nobody's child any more
			if "updater.py" in subprocess.run(["ps", "-o", "args=", "-p", str(p)], stdout=subprocess.PIPE, text=True).stdout:
				os.killpg(p, signal.SIGKILL)
		try:
			os.close(window)
			os.waitpid(pid, 0)
		except OSError:
			pass


# ---- lifecycle, 2: versions that were prepared and declined

@pytest.mark.alone # campy-update looks for every program of campy's on the computer
@pytest.mark.parametrize("declined", [4, 0], ids=["declined 4 times", "control: never declined"])
def test_declined_versions_dont_make_the_way_back_forget_an_environment(world, declined): # noqa: F811
	# The live-tracking environment is registered, and in a folder of its own, where environments aren't looked for
	recording = world.Env(packages=True)
	live = world.Env("../lab/live")
	(world.home / ".campy").mkdir(exist_ok=True)
	(world.home / ".campy" / "envs.json").write_text(json.dumps({"live": {"python": str(live)}}))
	world.Release("99.1.0")
	job = world.Prepare("99.1.0", live=[str(live)])
	assert world.Run(job)[1]["ok"] and world.Runs() == ["99.1.0"] * 2, world.out
	elsewhere = world.tmp / "elsewhere"
	elsewhere.mkdir()
	for n in range(declined):
		code, out = run(recording, "-P", "-m", "campy.update", "--use", OLD, cwd=elsewhere, ok=False, timeout=600)
		assert code == 1 and "campy 99.1.0 stays in use" in out, out # nobody said yes
	assert world.Runs() == ["99.1.0"] * 2
	there = os.path.exists(os.path.join(job["folder"], "job.json"))
	# campy doesn't start, say: the guide's command
	code, out = run(recording, updater.BackFile(), "--back", "--yes", cwd=elsewhere, ok=False, timeout=600)
	runs = world.Runs()
	print(out[-2500:], "\nthe last switch's job.json is there:", there, "\nruns:", runs)
	assert code == 0 and runs[0] == "clone", out
	assert runs[1] == "clone" or str(live) in out or "live" in out.replace("live-", ""), "C6, C2: 'Done: campy {} is in use', and the live-tracking " \
		"environment, which the last switch had switched too, still runs {} and isn't named; the last switch's record is {}".format(OLD, runs[1],
		"there" if there else "deleted")


# ---- lifecycle, 3: an installer that is open, and tries in a terminal

@pytest.mark.alone # an answer to its question waits until no campy program runs on the computer
@pytest.mark.parametrize("tries", [2, 0], ids=["tried twice in a terminal", "control: not tried"])
def test_the_open_installer_still_works_after_tries_in_a_terminal(world, tries): # noqa: F811
	first, second = world.Env(), world.Env("live")
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	trouble = str(world.tmp / "trouble")
	for python, begins in ((first, False), (second, True)): # the first gets the new version; then nothing works any more
		with open(os.path.join(site_of(python), "trouble.py"), "w") as f:
			f.write(TROUBLE.format(trouble=trouble, begins=begins, once=str(world.tmp / "once")))
		with open(os.path.join(site_of(python), "trouble.pth"), "w") as f:
			f.write("import trouble\n")
	program = os.path.join(job["folder"], "run", "updater.py")
	with installing(world, job, first) as (url, p, opened):
		status = says(url, lambda s: s["state"] == "choose")[-1]["updating"]
		assert world.Runs() == ["99.1.0", "clone"] and os.path.exists(program)
		for n in range(tries): # (these environments have no psutil: the command isn't kept by another program)
			code, out = run(first, updater.BackFile(), "--back", "--yes", cwd=world.home, ok=False, timeout=600)
			print("in a terminal:", code, out[-500:])
			assert code == 1 and "To finish it:" in out
		os.remove(trouble) # mended
		assert says(url, lambda s: True)[-1]["updating"]["state"] == "choose" # the page is still open, and asks
		assert call(url, "/choose", {"folder": str(world.clone)}) == (200, {"ok": True}), status # Go back to the old version
		try:
			says(url, lambda s: s["state"] != "choose", timeout=30)
		except AssertionError:
			pass
		try:
			p.wait(timeout=60)
			why = None
		except Exception: # still open: it asks again
			why = says(url, lambda s: True)[-1]["updating"].get("why")
	runs, there = world.Runs(), os.path.exists(program)
	assert runs == ["clone"] * 2 and why is None, "C3: nothing is in the way any more, and the open installer's 'Go back' fails: the environments run {}; " \
		"its page says: {}; the program it runs, {}, is {}".format(runs, why, program, "there" if there else "deleted")


# ---- lifecycle, 4: half a download of pip's tools

def newer_setuptools(world): # noqa: F811
	"""A newer setuptools is out: today's own files, with a later version's name."""
	old, = world.wheels.glob("setuptools-*.whl")
	was, now = re.match(r"setuptools-([^-]+)-", old.name).group(1), "999.0"
	folder = world.tmp / "more-wheels"
	folder.mkdir(exist_ok=True)
	new = folder / old.name.replace(was, now)
	with zipfile.ZipFile(str(old)) as a, zipfile.ZipFile(str(new), "w", zipfile.ZIP_DEFLATED) as b:
		for name in a.namelist():
			data = a.read(name)
			if name.endswith(".dist-info/METADATA") and name.count("/") == 1:
				data = re.sub(rb"(?m)^Version: .*$", b"Version: " + now.encode(), data, count=1)
			if name.endswith(".dist-info/RECORD") and name.count("/") == 1: # without the hashes: METADATA's has changed
				data = b"".join(line.split(b",")[0] + b",,\n" for line in data.replace(b"setuptools-" + was.encode(), b"setuptools-" + now.encode()).splitlines())
			b.writestr(name.replace("setuptools-{}.dist-info".format(was), "setuptools-{}.dist-info".format(now)), data)
	world.patch.setenv("PIP_FIND_LINKS", "{} {}".format(world.wheels, folder))
	return new


@pytest.mark.skipif(resource is None, reason="Windows has no limit on a file's size")
@pytest.mark.parametrize("room", [False, True], ids=["the disk is full", "control: there is room"])
def test_a_preparation_that_was_cut_off_as_it_downloaded_leaves_the_way_back(world, room): # noqa: F811
	python = world.Env() # (without psutil: the guide's command can't be kept by another test's campy programs)
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	assert world.Run(job)[1]["ok"] and world.Runs() == ["99.1.0"], world.out
	# Later: 99.2.0 is out, and a newer setuptools. It is prepared, and the disk is full as pip writes that wheel into tools/: the
	# operating system itself ends the write half way (a limit on a file's size, which stands for the room that is left)
	world.Release("99.2.0")
	new = newer_setuptools(world)
	limits = resource.getrlimit(resource.RLIMIT_FSIZE)
	def say(text):
		if text == "Downloading what installing it needs" and not room:
			resource.setrlimit(resource.RLIMIT_FSIZE, (new.stat().st_size // 2, limits[1]))
	try:
		updater.Prepare(world.now, "99.2.0", others=[str(python)], say=say)
		said = "prepared"
	except updater.Refused as e:
		said = str(e)
	finally:
		resource.setrlimit(resource.RLIMIT_FSIZE, limits)
	kept = os.path.dirname(job["tools"]["to"]) # a folder for each set of them
	tools = {os.path.basename(path): os.path.getsize(path) for links in updater.Inside(kept) for path in updater.Inside(links)}
	print("99.2.0:", said, "\ntools:", tools, "whole:", new.stat().st_size)
	assert tools.get(new.name) == (new.stat().st_size if room else None) # whole, or not there
	# There is room again. campy 99.1.0 doesn't please: back, with the guide's command, which needs no internet
	world.patch.setenv("PIP_FIND_LINKS", str(world.tmp / "nowhere"))
	shutil.rmtree(str(world.tmp / "more-wheels"))
	code, out = run(python, updater.BackFile(), "--back", "--yes", cwd=world.home, ok=False, timeout=600)
	assert code == 0 and world.Runs() == ["clone"], "C3: a preparation that ended with {!r} has broken the way back (exit code {}): {}".format(
		said[-300:], code, out.strip()[-600:])


# ---- lifecycle, 5: half a package, and a switch that is finished later

# In the environments' own pip. The disk fills up as it writes the new package's last module, and from then on no pip can install (it
# says so in its own words, with nothing of the campy that is there lost: pip puts back what it had moved)
NO_ROOM_LEFT = """
import os, sys
full = {full!r}
if "install" in sys.orig_argv and "--dry-run" not in sys.orig_argv:
	if "-e" in sys.orig_argv and os.path.exists(full):
		print("ERROR: Could not install packages due to an OSError: [Errno 28] No space left on device", flush=True)
		os._exit(1)
	def hook(event, args):
		if {fills!r} and event == "open" and str(args[0]).endswith(os.path.join("campydep", "zones.py")) and "w" in str(args[1]):
			open(full + ".tmp", "a").close()
			os.rename(full + ".tmp", full)
			raise OSError(28, "No space left on device", str(args[0]))
	sys.addaudithook(hook)
"""


def uses_it(folder):
	needs("campydep")(folder)
	with open(str(folder / "campy" / "bookmarks.py"), "a") as f:
		f.write("import campydep\n")


@POSIX
@pytest.mark.parametrize("both", [True, False], ids=["the way back fails too", "control: the way back works"])
def test_a_half_written_package_is_taken_away_when_the_switch_is_finished_later(world, both): # noqa: F811
	first, live = world.Env(), world.Env("live")
	package(world, "2.0", {"campydep/__init__.py": "from campydep.zones import version\n", "campydep/reader.py": "", "campydep/zones.py":
		"version = '2.0'\n"})
	world.Release("99.1.0", uses_it)
	job = world.Prepare("99.1.0")
	assert [env["adds"]["packages"] for env in job["envs"]] == [{"campydep": "2.0"}] * 2
	full = str(world.tmp / "disk-is-full")
	for python, fills in ((first, False), (live, True)):
		with open(os.path.join(site_of(python), "no_room.py"), "w") as f:
			f.write(NO_ROOM_LEFT.format(full=full if both else full + "-never", fills=fills))
		with open(os.path.join(site_of(python), "no-room.pth"), "w") as f:
			f.write("import no_room\n")
	if not both: # only the package can't be written: the way back has room
		for python in (first, live):
			path = os.path.join(site_of(python), "no_room.py")
			text = open(path).read().replace("os.path.exists(full)", "False")
			open(path, "w").write(text)
	code, last = world.Run(job)
	def left():
		return sorted(name for name in os.listdir(site_of(live)) if "campydep" in name)
	print("the switch:", code, {k: last[k] for k in ("ok", "sure", "at", "why")}, "runs:", world.Runs(), "left:", left())
	if both:
		assert not last["sure"] and left() == ["campydep"] and updater.Unfinished(str(world.clone)), world.out # it says so, and how to go on
		os.remove(full) # they make some room
		job = world.Back() # campy-update --use <OLD>; the page's "Go back to <OLD>"
		print("what the new job knows of the half package:", [env["left"] for env in job["envs"]])
		code, last = world.Run(job)
		assert code == 0 and last["ok"] and last["lost"] == [], world.out
	assert world.Runs() == ["clone"] * 2 and updater.Unfinished(str(world.clone)) is None and last["sure"]
	code, out = run(live, "-P", "-c", "import campydep", ok=False)
	assert code == 0 or "No module named 'campydep'" in out, "C3, C2: campy {} is in use and every environment is said to be whole, and {} is left " \
		"with a part of campydep ({}), which Python takes for the package and pip doesn't know: {}".format(OLD, "the live one", left(),
		out.strip().splitlines()[-1])


# ------------------------------------------------------------------ the design review's

# In the environment's own pip: it fails at once, each time, with nothing changed
NEVER = """if left:
		print("ERROR: Could not install packages due to an OSError: [Errno 28] No space left on device", flush=True)
		os._exit(1)"""


def test_a_pip_that_fails_before_it_changes_anything_leaves_nothing_to_ask(world): # noqa: F811
	# It fails on the way back too, and nothing was wrong: "an environment may be without campy, don't record yet", and no way out
	first, _ = world.Env(), world.Env("live")
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	in_pip(world, first, NEVER, times=9)
	code, last = world.Run(job)
	assert code == 1 and not last["ok"] and last["sure"] and last["at"] == OLD and last["checked"] and "No space left" in last["why"], world.out
	assert world.Runs() == ["clone"] * 2 and updater.Unfinished(str(world.clone)) is None and "works as before" in world.out


# In the environment's own Python, for the program that the test starts
HOLDS = """
import os, time
if os.environ.get("HOLDS"):
	open(os.environ["HOLDS"], "w").close()
	time.sleep(600)
"""


@pytest.mark.skipif(not WINDOWS, reason="Windows: a program that runs can't be replaced, and is renamed for pip")
def test_a_pip_that_fails_beside_a_program_of_campys_that_runs_leaves_it_all_as_it_was(world): # noqa: F811
	# campy-update.exe itself waits for the switch: renamed for pip, its file was missing, and campy's record was taken for half a one
	python = world.Env()
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	for name, text in (("holds.py", HOLDS), ("holds.pth", "import holds\n")):
		with open(os.path.join(site_of(python), name), "w") as f:
			f.write(text)
	program, holds = os.path.join(os.path.dirname(str(python)), "campy-update.exe"), str(world.tmp / "it-runs")
	p = subprocess.Popen([program, "--versions"], env=dict(os.environ, HOLDS=holds), stdin=subprocess.DEVNULL)
	try:
		wait_for(lambda: os.path.exists(holds))
		in_pip(world, python, NEVER, times=9)
		code, last = world.Run(job)
		assert code == 1 and last["sure"] and last["at"] == OLD and "No space left" in last["why"], world.out
		assert world.Runs() == ["clone"] and os.path.exists(program) and updater.Unfinished(str(world.clone)) is None
		assert not [name for name in os.listdir(os.path.dirname(program)) if ".old-" in name]
	finally:
		for q in psutil.Process(p.pid).children(recursive=True) + [p]:
			q.kill()


def test_a_version_that_cant_be_built_is_refused_while_the_panel_is_still_open(world): # noqa: F811
	python = world.Env()
	world.Release("99.1.0", editable_only)
	site = site_of(python)
	def there():
		return {name: os.stat(os.path.join(site, name)).st_mtime_ns for name in os.listdir(site)}, sorted(os.listdir(os.path.dirname(python)))
	before = there()
	with pytest.raises(updater.Unfit, match="can't be installed in the environment recording .* and nothing was changed.*the made-up failure"):
		world.Prepare("99.1.0")
	assert there() == before and world.Runs() == ["clone"]
	world.Release("99.2.0", lambda folder: (folder / "setup.py").write_text((folder / "setup.py").read_text(encoding="utf-8").split("made-up failure')\n")[1],
		encoding="utf-8"))
	job = world.Prepare("99.2.0") # the trial's own folder is gone, and the environment as it was
	assert there() == before and not os.path.exists(os.path.join(job["folder"], "trial"))
	assert world.Run(job)[1]["ok"] and world.Runs() == ["99.2.0"]


TAKES_A_WHILE = """if left:
		open(flag, "w").write("0")
		open(there, "w").close()
		time.sleep(3)
		import atexit
		atexit.register(lambda: open(there + "-ended", "w").close())"""


def test_stop_waits_for_the_step_that_runs(world): # noqa: F811
	first, _ = world.Env(), world.Env("live")
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	there = in_pip(world, first, TAKES_A_WHILE)
	with world.Untouched(), installing(world, job, first) as (url, p, opened):
		says(url, lambda s: os.path.exists(there))
		assert call(url, "/stop", {}) == (200, {"ok": True})
		status = call(url, "/status.json")[1]["updating"]
		assert status["title"] == "Stopping" and not status["stop"] and OLD in status["text"]
		assert call(url, "/stop", {})[0] == 409 # once is enough
		p.wait(timeout=120)
	assert os.path.exists(there + "-ended"), "pip was killed as it worked"
	last = updater.Last(str(world.clone))
	assert world.Runs() == ["clone"] * 2 and last["why"] == "Stop was pressed." and last["sure"] and last["at"] == OLD and opened.read_text() == OLD + "\n"


# In the first environment's own pip: the way back takes longer than Stop waits for a step
SLOW_BACK = """
import os, sys, time
there = {there!r}
if "install" in sys.orig_argv and "-e" in sys.orig_argv and os.path.exists(there):
	import atexit
	time.sleep({seconds})
	atexit.register(lambda: open(there + "-back-ended", "w").close())
"""


def test_a_way_back_that_takes_long_is_not_ended_by_stop(world): # noqa: F811
	first, live = world.Env(), world.Env("live")
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	there = in_pip(world, live, TAKES_A_WHILE) # the first has the new version by then
	with open(os.path.join(site_of(first), "slow_back.py"), "w") as f:
		f.write(SLOW_BACK.format(there=there, seconds=updater.STOP_S + 5))
	with open(os.path.join(site_of(first), "slow-back.pth"), "w") as f:
		f.write("import slow_back\n")
	with world.Untouched(), installing(world, job, first) as (url, p, opened):
		says(url, lambda s: os.path.exists(there))
		assert call(url, "/stop", {}) == (200, {"ok": True})
		status = says(url, lambda s: s["title"].startswith("Going back"))[-1]["updating"]
		assert status["why"] == "Stop was pressed." and not status["stop"]
		p.wait(timeout=180)
	last = updater.Last(str(world.clone))
	assert os.path.exists(there + "-back-ended"), "the way back was killed as it worked"
	assert world.Runs() == ["clone"] * 2 and last["sure"] and last["at"] == OLD and last["checked"]


def test_stop_comes_either_before_the_end_or_not_at_all(home, tmp_path): # noqa: F811
	it = updater.Installer()
	try:
		for first in ("the work", "stop"):
			folder = tmp_path / first
			folder.mkdir()
			it.Shows("running", "Switching", work=str(folder), stop=True, **{"from": "1", "to": "2"})
			job = {"folder": str(folder), "envs": [], "side": "to", "to": {"version": "2"}}
			if first == "the work": # its check has passed, and nothing was pressed
				updater.Work(job).NoMoreStop()
				code, said = call(it.url, "/stop", {})
				assert code == 409 and "can't be stopped any more" in said["error"] and it.stopped is None
			else:
				assert call(it.url, "/stop", {}) == (200, {"ok": True}) and it.stopped is not None
				with pytest.raises(updater.Failed, match="Stop was pressed"):
					updater.Work(job).NoMoreStop()
	finally:
		it.Close()


def test_a_file_that_a_power_cut_emptied_is_no_whole_campy(world): # noqa: F811
	python = world.Env()
	site = site_of(python)
	record, = updater.Records(site)
	scripts = os.path.dirname(str(python))
	program = os.path.join(scripts, next(name for name in os.listdir(scripts) if name.startswith("campy-acquire")))
	link = os.path.join(site, next(name for name in os.listdir(site) if name.startswith("__editable__") and "campy" in name))
	for path in (program, link, os.path.join(record, "METADATA"), os.path.join(record, "entry_points.txt")):
		with open(path, "rb") as f:
			data = f.read()
		assert world.Runs() == ["clone"]
		open(path, "wb").close()
		assert world.Runs() == [None], "empty, and said to be whole: {}".format(path)
		with open(path, "wb") as f:
			f.write(data)
	assert world.Runs() == ["clone"]


def test_what_pip_wrote_is_on_the_disk_before_the_note_goes(world, monkeypatch): # noqa: F811
	python = world.Env()
	world.Release("99.1.0")
	job = world.Prepare("99.1.0")
	cut_off(world, job, python)
	note, synced, real = updater.UnfinishedFile(str(world.clone)), [], updater.Lasting
	monkeypatch.setattr(updater, "Lasting", lambda path: (synced.append((os.path.realpath(path), os.path.exists(note))), real(path)))
	updater.Finished(job)
	record, = updater.Records(site_of(python))
	written = {os.path.realpath(os.path.join(os.path.dirname(record), name)) for name in updater.Installed(record) if not name.endswith(".pyc")}
	assert not os.path.exists(note) and len(written) > 10 and written <= {path for path, before in synced if before}


def another_updater(folder): # a campy of some years on, which writes these files in a way of its own
	path = folder / "campy" / "updater.py"
	text = path.read_text(encoding="utf-8")
	assert text.count("\nFORMAT = 1 #") == 1 and text.count('"ended": Stamp(),') == 1
	path.write_text(text.replace("\nFORMAT = 1 #", "\nFORMAT = 2 #").replace('"ended": Stamp(),', '"ended": {"at": Stamp()}, "why_not": [],'), encoding="utf-8")


@POSIX
def test_two_versions_with_different_updaters(world, monkeypatch): # noqa: F811
	# Each computer's next switch is made by the updater that it has; and what one version writes, the other one reads
	python = world.Env()
	(world.home / "Desktop").mkdir()
	world.Release("99.1.0", another_updater)
	assert world.Run(world.Prepare("99.1.0"))[1]["ok"], world.out
	# Back, by the newer one's updater; and then the older one's page, as it was released, reads what that wrote
	other = [python, "-P", "-c", "import sys; from campy import updater; job = updater.Prepare({!r}, folder={!r}); sys.exit(updater.WaitFor("
		"updater.Launch(job)))".format(str(world.Folder("99.1.0")), str(world.clone))]
	run(*other, cwd=world.home, timeout=600)
	assert world.Runs() == ["clone"] and [entry["format"] for entry in updater.Entries()] == [1, 2]
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.clone))
	assert update.Ended() is None and update.Halfway() is None and updater.Before(str(world.clone)) is None # nothing that it made up
	assert update.Seen() is None and len(updater.Entries()) == 2
	with pytest.raises(updater.Refused, match="isn't known here. Those on this computer"):
		update.Chosen(back=True)
	# One of the newer one's that was cut off: it says so, and who can finish it
	kill = "import os, signal, sys; from campy import updater; job = updater.Prepare({!r}, folder={!r}); updater.Launch(job); updater.Begin(job); " \
		"os.kill(os.getpid(), signal.SIGKILL)".format(str(world.clone), str(world.Folder("99.1.0")))
	run(python, "-P", "-c", "import sys; sys.path.insert(0, {!r})\n{}".format(str(world.Folder("99.1.0")), kill), cwd=world.home, ok=False)
	stale(world.clone, world.Folder("99.1.0"))
	run(python, "-m", "pip", "install", "-q", "--no-deps", "-e", world.Folder("99.1.0"))
	assert "A newer campy" in update.Halfway() and updater.BackFile() in update.Halfway()
	page = update.Ended()
	assert not page["sure"] and page["ok"] is None and "A newer campy" in page["why"]
	with pytest.raises(updater.TooNew):
		updater.Prepare(str(world.clone), folder=str(world.Folder("99.1.0")))
	code, out = run(python, updater.BackFile(), "--back", "--yes", cwd=world.home, ok=False, timeout=600) # what it says to type
	assert code == 0 and world.Runs() == ["clone"] and update.Halfway() is None, out


def test_an_environment_that_a_switch_didnt_find_says_which_version_was_chosen(world): # noqa: F811
	python, other = world.Env(), world.Env("../lab/other") # where no environment is looked for
	says_so = [other, "-P", "-c", "from campy import updater; print(updater.NotInUse())"]
	world.Release("99.1.0")
	job = updater.Prepare(str(world.clone), "99.1.0", others=[str(python)])
	assert run(*says_so, cwd=world.home).strip() == "None"
	assert world.Run(job)[1]["ok"] and world.Runs() == ["99.1.0", "clone"]
	said = run(*says_so, cwd=world.home)
	assert "This is campy {}".format(OLD) in said and "is 99.1.0" in said and str(world.Folder("99.1.0")) in said
	assert run(python, *says_so[1:], cwd=world.home).strip() == "None"
	run(other, "-m", "pip", "install", "-q", "--no-deps", "-e", world.clone) # by hand, since: that is what somebody wants
	assert run(*says_so, cwd=world.home).strip() == "None"


def test_a_live_tracking_environment_on_another_version_is_said_with_what_to_type(world): # noqa: F811
	rec, live = world.Env(), world.Env("live")
	world.Release("99.1.0")
	world.Prepare("99.1.0")
	run(rec, "-m", "pip", "install", "-q", "--no-deps", "-e", world.Folder("99.1.0")) # made later, from the folder that they know
	world.Release("99.2.0")
	world.now = str(world.Folder("99.1.0"))
	job = world.Prepare("99.2.0", live=[str(live)])
	note, = job["notes"]
	command = '"{}" -m pip install --no-deps -e "{}"'.format(live, world.Folder("99.2.0"))
	assert [env["label"] for env in job["envs"]] == ["the environment recording"] and OLD in note and note.endswith(command)
	# And at every start: the live feed's code may be the same in both, and the tracking's not
	found = {"campy": str(world.clone / "campy")}
	assert session.OtherCampy("py", {"campy": session.FeedCode()[0]}) is None
	said = session.OtherCampy("py", found)
	assert "Live tracking runs campy {}".format(OLD) in said and str(world.clone) in said and '"py" -m pip install --no-deps -e' in said


def test_the_panels_ticket_opens_its_page_once():
	p, _ = stub_panel()
	try:
		assert raw(p, "GET", "/ticket")[0] == raw(p, "GET", "/?ticket=made-up")[0] == 403
		address = updater.ForBrowser(p.url)
		assert p.token not in address and "?ticket=" in address
		at = address[address.index("/?"):]
		assert raw(p, "GET", at, {"Host": "evil.example:{}".format(p.port)})[0] == 403
		assert raw(p, "GET", at)[0] == 303 and raw(p, "GET", at)[0] == 403
		p.tickets.given["old"] = time.monotonic() - updater.TICKET_S - 1
		assert raw(p, "GET", "/?ticket=old")[0] == 403
	finally:
		p.server.shutdown()
		p.server.server_close()
