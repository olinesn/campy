"""
Red team, round 5, on campy's installer (1 January 2027, at a9e0b994): nine confirmed faults, each with the test that showed it; and the cases
next to them that the fixes brought up. All need the tests' own internet (pypi.org, once); none needs root.
"""

import json
import os
import shutil
import signal
import subprocess
import time
import zipfile

import pytest

from campy import manifest, update, updater
from test_panel import call, page_functions, run_node
from test_session import home # noqa: F401 (a fixture)
from test_update_crashes import everything_of
from test_update_redteam import POSIX
from test_update_redteam2 import site_of, wait_for
from test_update_redteam3 import package
from test_update_redteam5 import NEVER, newer_setuptools, uses_it
from test_updater import OLD, WAITS, broken_once_installed, cut_off, in_pip, needs, run, says, source, stale, wheels, world # noqa: F401 (fixtures)

pytestmark = pytest.mark.heavy


# ---- lifecycle, 1: a newer setuptools

def without_find_packages(wheel):
	old = wheel.with_suffix(".old")
	wheel.rename(old)
	with zipfile.ZipFile(str(old)) as a, zipfile.ZipFile(str(wheel), "w", zipfile.ZIP_DEFLATED) as b:
		for name in a.namelist():
			b.writestr(name, a.read(name) + (b"\n\ndel find_packages\n" if name == "setuptools/__init__.py" else b""))
	old.unlink()


def does_without(folder): # the new release's setup.py goes with the times
	path = folder / "setup.py"
	text = path.read_text(encoding="utf-8")
	assert text.count("import setup, find_packages") == 1 and text.count("packages=find_packages()") == 1
	path.write_text(text.replace("import setup, find_packages", "import setup, find_namespace_packages").replace("packages=find_packages()",
		"packages=find_namespace_packages(include=['campy', 'campy.*'])"), encoding="utf-8")


def and_is_broken(folder):
	does_without(folder)
	broken_once_installed(folder)


@pytest.mark.parametrize("breaks", [True, False], ids=["the old version can't be built with it", "control: it can"])
@pytest.mark.parametrize("way", ["its check fails", "the guide's command, later"])
def test_the_way_back_works_after_a_newer_setuptools_came_with_the_new_version(world, way, breaks): # noqa: F811
	python = world.Env()
	world.Release("99.1.0")
	assert world.Run(world.Prepare("99.1.0"))[1]["ok"] and world.Runs() == ["99.1.0"], world.out # the version in use; tools/ is filled
	world.Release("99.2.0", and_is_broken if way == "its check fails" else does_without)
	new = newer_setuptools(world)
	if breaks:
		without_find_packages(new)
	job = world.Prepare("99.2.0") # accepted
	world.patch.setenv("PIP_FIND_LINKS", str(world.tmp / "nowhere")) # no internet from now on
	shutil.rmtree(str(world.tmp / "more-wheels"))
	print("in tools/, the one that built 99.1.0 before too:", sorted(path.name for path in world.Folder("tools").iterdir()))
	code, last = world.Run(job)
	said = world.out
	if way != "its check fails":
		assert code == 0 and last["ok"] and world.Runs() == ["99.2.0"], world.out
		code, said = run(python, updater.BackFile(), "--back", "--yes", cwd=world.home, ok=False, timeout=600)
		assert world.Runs() == ["99.1.0"] and code == 0, "C3: 99.2.0 doesn't please, and there is no way back from it: {}".format(said.strip()[-900:])
	else:
		print(said[-2500:])
		assert code == 1
		assert last["sure"] and world.Runs() == ["99.1.0"], "C3: 99.2.0 failed its check and is what every environment runs now ({}); back to 99.1.0: " \
			"{}".format(world.Runs(), last["why"][-700:])


def test_a_version_that_cant_be_installed_again_is_said_before_it_is_left(world): # noqa: F811
	# The first switch of a computer: there are no older build tools here that did it before
	world.Env()
	world.Release("99.1.0", does_without)
	without_find_packages(newer_setuptools(world))
	with pytest.raises(updater.Refused, match="there would be no way back to it, so nothing was changed") as e:
		world.Prepare("99.1.0")
	assert "campy {} can't be installed".format(OLD) in str(e.value) and str(world.Folder("99.1.0")) in str(e.value) # how to, all the same
	assert not isinstance(e.value, updater.Unfit) and world.Runs() == ["clone"] # Unfit: the page then says that campy would stop working


def test_build_tools_that_are_here_already_arent_kept_twice(world): # noqa: F811
	world.Env()
	world.Env("live") # with the same Python: what builds in the one builds in the other
	trials = []
	for version in ("99.1.0", "99.2.0"):
		world.Release(version)
		job = world.Prepare(version)
		with open(os.path.join(job["folder"], "log.txt"), encoding="utf-8") as f:
			trials.append(sum("--prefix" in line and line.startswith("> ") for line in f))
	kept, = world.Folder("tools").iterdir()
	assert job["tools"] == {"from": str(kept), "to": str(kept)} and sum(path.suffix == ".whl" for path in kept.iterdir()) == 2
	assert trials == [3, 2] # the one in use is tried once with them, not each time
	assert not os.path.exists(os.path.join(job["folder"], "other")) # the copy that the one in use was tried from


# ---- lifecycle, 2: a version whose check never passed, and a third one

@pytest.mark.parametrize("then", ["pip fails", "the power goes again", "control: nothing more"])
def test_an_unchecked_version_isnt_taken_for_one_that_somebody_chose(world, then, monkeypatch): # noqa: F811
	python = world.Env()
	(world.home / "Desktop").mkdir()
	world.Release("99.1.0")
	world.Prepare("99.1.0") # it is here, and not used
	world.Release("99.2.0")
	cut_off(world, world.Prepare("99.2.0"), python) # the computer goes off as 99.2.0 is being checked
	assert world.Runs() == ["99.2.0"] and updater.Unfinished(str(world.clone))
	world.now = str(world.Folder("99.2.0"))
	monkeypatch.setattr(manifest, "CampyRoot", lambda: world.now) # what campy-update and the panel run from now
	assert "didn't finish" in update.Halfway()
	if then != "control: nothing more":
		job = world.Prepare(folder=world.Folder("99.1.0")) # campy-update --use 99.1.0
		assert (job["from"]["version"], job["to"]["version"]) == (OLD, "99.1.0")
	if then == "pip fails": # the disk is full: each time, before it changes anything
		in_pip(world, python, NEVER, times=99)
		code, last = world.Run(job)
		print(world.out[-1500:])
		assert code == 1 and not last["sure"] and "To finish it:  " + updater.BackCommand(str(world.Folder("99.1.0"))) in world.out
		os.remove(str(world.tmp / "in-pip")) # there is room again
	elif then == "the power goes again": # as the first pip starts
		cut_off(world, job)
	assert world.Runs() == ["99.2.0"] # which nobody has checked
	halfway, page, icons = update.Halfway(), update.Ended(), os.listdir(str(world.home / "Desktop"))
	code, out = run(python, updater.BackFile(), "--back", str(world.Folder("99.1.0")), "--yes", cwd=world.home, ok=False, timeout=600)
	print(json.dumps({"halfway": halfway, "page": page, "icons": icons, "the command": [code, out[-900:]], "runs": world.Runs()}, indent=1))
	assert halfway and icons, "C2, C3: {} is in use, whose check never passed, and campy says that nothing is unfinished; the icon is {}; the command to " \
		"finish it says: {}".format("99.2.0", "there" if icons else "gone", out.strip()[-300:])
	assert code == 0 and world.Runs() == ["clone"], "C3: the command to finish it: {}".format(out.strip()[-600:])


def test_a_third_version_after_a_cut_off_switch_must_keep_what_works(world): # noqa: F811
	# It adds a package, so that what it breaks is found only once it is in: then back, as with any newer version
	python = world.Env()
	world.Release("99.1.0")
	cut_off(world, world.Prepare("99.1.0"), python)
	package(world, "2.0", {"campydep/__init__.py": "version = '2.0'\n"})
	def breaks(folder):
		uses_it(folder)
		with open(str(folder / "campy" / "clock.py"), "a") as f:
			f.write("import nothing_like_this\n")
	world.Release("99.2.0", breaks)
	code, last = world.Run(world.Prepare("99.2.0"))
	assert code == 1 and last["sure"] and not last["ok"] and last["at"] == OLD and "campy.clock" in last["why"] and world.Runs() == ["clone"], world.out


# ---- lifecycle, 3: a power cut, and the package that was added

def uses_a_module_of_it(folder):
	needs("campydep")(folder)
	with open(str(folder / "campy" / "bookmarks.py"), "a") as f:
		f.write("from campydep.zones import version as its_version\n")


@POSIX
@pytest.mark.parametrize("lost", ["all that pip wrote of it", "its modules", "its modules, as zeros", "control: nothing"])
def test_a_package_that_a_power_cut_emptied_is_put_right_as_the_switch_is_finished(world, lost): # noqa: F811
	python = world.Env()
	package(world, "2.0", {"campydep/__init__.py": "'''a package'''\n", "campydep/zones.py": "version = '2.0'\n"})
	world.Release("99.1.0", uses_a_module_of_it)
	job = world.Prepare("99.1.0")
	assert job["envs"][0]["adds"]["packages"] == {"campydep": "2.0"}
	there = in_pip(world, python, WAITS) # the package is in; campy's own pip has started
	p = subprocess.Popen(updater.Launch(job), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
	t0 = time.monotonic()
	while not os.path.exists(there):
		assert p.poll() is None and time.monotonic() - t0 < 120
		time.sleep(0.05)
	pids = everything_of(p.pid)
	for sig in (signal.SIGSTOP, signal.SIGKILL): # the power goes
		for pid in pids:
			try:
				os.kill(pid, sig)
			except ProcessLookupError:
				pass
	p.wait()
	site, emptied = site_of(python), []
	for folder in ("campydep", "campydep-2.0.dist-info"):
		for name in sorted(os.listdir(os.path.join(site, folder))):
			path = os.path.join(site, folder, name)
			if os.path.isfile(path) and (lost == "all that pip wrote of it" or lost.startswith("its modules") and folder == "campydep"):
				size = os.path.getsize(path)
				os.truncate(path, 0)
				os.truncate(path, size if lost.endswith("zeros") else 0)
				emptied.append(folder + "/" + name)
	stale(*updater.Both(job))
	assert world.Runs() == ["clone"] and os.path.exists(updater.UnfinishedFile(str(world.clone)))
	wheel = os.listdir(job["envs"][0]["adds"]["wheels"])
	# No internet from now on: the wheel is on the disk. campy-update --use 99.1.0, which is also the page's "Finish switching"
	world.patch.setenv("PIP_FIND_LINKS", str(world.tmp / "nowhere"))
	half = updater.Unfinished(str(world.clone)) is not None
	assert half is (lost != "control: nothing") # the old campy is whole in every case, and the package isn't
	try:
		job = world.Prepare(folder=world.Folder("99.1.0"))
	except updater.Refused as e:
		raise AssertionError("C3: a power cut left {} of campydep empty. Its wheel is there ({}), nothing is said to be unfinished ({}), and the switch to " \
			"99.1.0 is refused, now and each time: {}".format(emptied, wheel, half, e)) from None
	code, last = world.Run(job)
	works, out = run(python, "-P", "-c", "import campy.bookmarks", ok=False)
	print("emptied:", emptied, "| unfinished:", half, "| the switch:", code, {k: last[k] for k in ("ok", "sure", "at", "why", "lost")}, "|",
		out.strip().splitlines()[-1:], "|", world.out[-900:])
	again = None
	if works != 0: # and is there any way on? Back, and once more
		world.now = str(world.Folder("99.1.0")) if world.Runs() == ["99.1.0"] else None
		back = world.Run(world.Prepare(folder=world.clone))[1]["at"] if world.now else "not switched"
		world.now = None
		try:
			again = (back, world.Run(world.Prepare("99.1.0"))[1]["lost"])
		except updater.Refused as e:
			again = (back, str(e)[:500])
		print("back, and again:", again)
	assert works == 0, "C3: after a power cut the switch was finished (ok: {}, lost: {}) with {} of campydep empty, whose wheel is there ({}); going back " \
		"and switching again: {}".format(last["ok"], last["lost"], emptied, wheel, again)


# ---- lifecycle, 4: an environment whose disk isn't there

@pytest.mark.parametrize("there", [False, True], ids=["the disk isn't there yet", "control: it is"])
@pytest.mark.parametrize("way", ["the panel is opened", "the guide's command"])
def test_an_environment_whose_disk_isnt_there_yet_isnt_forgotten(world, way, there, monkeypatch): # noqa: F811
	recording, live = world.Env(), world.Env("../disk2/live")
	(world.home / "Desktop").mkdir()
	world.Release("99.1.0")
	job = world.Prepare("99.1.0", live=[str(live)])
	assert len(job["envs"]) == 2
	# The power goes as pip works in the second environment: with the panel's, on the way back (Stop was pressed: the first is done already)
	cut_off(world, job, live if way == "the panel is opened" else recording)
	record, = updater.Records(site_of(live))
	shutil.rmtree(record) # the old one is out, and the new one not in
	assert world.Runs() == (["clone", None] if way == "the panel is opened" else ["99.1.0", None])
	disk, away = world.home / "disk2", world.home / "disk2-not-mounted"
	if not there:
		disk.rename(away)
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.clone))
	said = ""
	if way == "the panel is opened": # its page asks this once a second
		said = json.dumps(update.Ended())
	else:
		code, said = run(recording, updater.BackFile(), "--back", "--yes", cwd=world.home, ok=False, timeout=600)
		assert code == 0, said
	icons = os.listdir(str(world.home / "Desktop"))
	if not there:
		away.rename(disk) # it is mounted
	works, out = run(live, "-P", "-c", "import campy.strictjson, importlib.metadata as m; m.version('campy')", ok=False)
	halfway = update.Halfway()
	print(said[-1500:], "\nicons:", icons, "halfway:", halfway, "history:", updater.Last(str(world.clone)), "runs:", world.Runs(), out.strip()[-200:])
	named = "disk2" in said or "live" in said.replace("live-", "") or "disk2" in json.dumps(updater.Entries())
	assert works == 0 or halfway or named, "C2, C3: the live-tracking environment has no whole campy ({}), and since campy was opened before its disk was " \
		"there, nothing says so: no note, icons {}, and what was said: {}".format(world.Runs(), icons, said.strip()[-500:])


def test_the_icon_and_the_page_name_an_environment_that_isnt_there(world, monkeypatch): # noqa: F811
	recording, live = world.Env(), world.Env("../disk2/live")
	world.Release("99.1.0")
	cut_off(world, world.Prepare("99.1.0", live=[str(live)]), recording)
	(world.home / "disk2").rename(world.home / "disk2-not-mounted")
	icon = subprocess.Popen([str(recording), updater.BackFile(), "--installer", "--no-browser"], cwd=str(world.home), stdout=subprocess.DEVNULL,
		stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
	try:
		wait_for(updater.Open)
		url = updater.Open()
		says(url, lambda s: s["state"] == "choose")
		assert call(url, "/choose", {"folder": str(world.clone)}) == (200, {"ok": True})
		done = says(url, lambda s: s["state"] == "done", timeout=120)[-1]["updating"]
	finally:
		icon.kill()
		icon.wait()
	line = "\"{}\" -m pip install --no-deps -e \"{}\"".format(live, world.clone)
	assert done["text"] == "Every Python environment that is there now has a whole campy again." and [line in note for note in done["notes"]] == [True]
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.clone))
	assert [line in note for note in update.Ended()["notes"]] == [True]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_the_page_says_the_notes_of_a_switch_that_went_back():
	ended = {"kind": "update", "from": "2.14.0", "to": "99.1.0", "ok": False, "sure": True, "at": "2.14.0", "why": "It was cut off.", "notes": [
		"live runs 2.14.0"], "lost": [], "log": "log.txt", "checked": False, "back": None}
	_, fns = page_functions("esc", "tag", "updText")
	out = run_node("const AGAIN = '';\n" + fns + "\nconsole.log(JSON.stringify(updText(null, {})));".format(json.dumps(ended)))
	assert out[0] == "campy 99.1.0 is not in use: it is still 2.14.0" and "<p>live runs 2.14.0</p>" in out[1]


# ---- contract, 1: a package that somebody installed in the older way

FILES = {"campydep/__init__.py": "from campydep.zones import version\n", "campydep/zones.py": "version = '2.0'\n"}


@pytest.mark.parametrize("how", ["setup.py install, as conda's recipes", "control: pip install"])
def test_a_package_with_an_egg_info_installed_since_the_preparation_is_left_alone(world, how): # noqa: F811
	python = world.Env()
	package(world, "2.0", FILES)
	world.Release("99.1.0", uses_it)
	job = world.Prepare("99.1.0") # the page asks: "Use campy 99.1.0 now?", for as long as it takes
	assert job["envs"][0]["adds"]["packages"] == {"campydep": "2.0"}
	# Meanwhile they install that package themselves, for something of their own
	if how.startswith("control"):
		run(python, "-m", "pip", "install", "-q", "campydep==2.0")
	else:
		folder = world.tmp / "campydep-source"
		for name, text in FILES.items():
			(folder / name).parent.mkdir(parents=True, exist_ok=True)
			(folder / name).write_text(text)
		(folder / "setup.py").write_text("from setuptools import setup\nsetup(name='campydep', version='2.0', packages=['campydep'])\n")
		run(python, "-m", "pip", "install", "-q", "setuptools")
		# conda-build's usual line for such a recipe
		run(python, "setup.py", "install", "--single-version-externally-managed", "--record=record.txt", cwd=folder)
	site = site_of(python)
	def there():
		return sorted(os.path.relpath(os.path.join(at, name), site) for at, _, names in os.walk(site) for name in names
			if "campydep" in os.path.join(at, name) and not name.endswith(".pyc"))
	ask = (python, "-P", "-c", "import campydep; print(campydep.version)")
	before = there()
	assert run(*ask, cwd=world.home).strip() == "2.0" and any(".egg-info" in name for name in before) is not how.startswith("control")
	code, last = world.Run(job)
	works, out = run(*ask, cwd=world.home, ok=False)
	print(world.out[-1500:], "\nbefore:", before, "\nafter:", there(), "\nhistory:", {k: last.get(k) for k in ("ok", "sure", "at", "why", "lost", "checked")})
	assert works == 0 and out.strip() == "2.0", "C7: campydep, which the user had installed, has lost its files ({} are left of {}), and campy says: {}. " \
		"Python: {}".format(there(), before, world.out.strip().splitlines()[-2:], out.strip().splitlines()[-1])
	assert code == 0 and last["ok"], world.out


@pytest.mark.parametrize("listed", [True, False], ids=["with its source's list", "the .egg-info alone"])
def test_a_package_that_somebody_installs_after_a_cut_off_switch_is_theirs(world, listed): # noqa: F811
	# pip had begun to add it, and was stopped; then they install it themselves, in the older way, over what was left
	python = world.Env()
	package(world, "2.0", FILES)
	world.Release("99.1.0", uses_it)
	job = world.Prepare("99.1.0")
	env, = job["envs"]
	wheel, = updater.Inside(env["adds"]["wheels"])
	def half():
		return updater.HalfThere(env, wheel)
	folder = os.path.join(site_of(python), "campydep")
	os.mkdir(folder)
	for name, text in FILES.items():
		with open(os.path.join(site_of(python), *name.split("/")), "w") as f:
			f.write(text)
	assert updater.Added(env) == [] # nobody has begun to: whatever is there is somebody's own
	updater.Adding(env["adds"]["wheels"], ["campydep"])
	assert updater.Added(env) == [wheel] and half()
	info = os.path.join(site_of(python), "campydep-2.0-py3.12.egg-info")
	os.mkdir(info)
	for name, text in (("PKG-INFO", "Metadata-Version: 2.1\nName: campydep\nVersion: 2.0\n"), ("SOURCES.txt", "setup.py\n" + "\n".join(FILES))):
		if listed or name == "PKG-INFO":
			with open(os.path.join(info, name), "w") as f:
				f.write(text)
	assert not half()
	updater.Cleared(env, env["adds"]["wheels"])
	assert sorted(os.listdir(folder)) == ["__init__.py", "zones.py"]


# ---- contract, 2: the icon, for the guide's command

# In the environment's own pip: it waits as the switch's own install begins (not the trial's before it, which goes into a folder aside)
WAITS_FOR_REAL = """if left and "--prefix" not in sys.orig_argv:
		open(flag, "w").write("0")
		open(there, "w").close()
		time.sleep(600)"""


@POSIX
@pytest.mark.alone # campy-update (the control) looks for every program of campy's on the computer
@pytest.mark.parametrize("way", ["the guide's command", "control: campy-update --back"])
def test_the_icon_is_there_while_a_finished_switch_is_taken_back(world, way): # noqa: F811
	python, desktop = world.Env(packages=True), world.home / "Desktop"
	desktop.mkdir()
	world.Release("99.1.0")
	assert world.Run(world.Prepare("99.1.0"))[1]["ok"] and world.Runs() == ["99.1.0"], world.out
	assert list(desktop.iterdir()) == [] # every environment is whole: the icon is gone, as it should be
	there = in_pip(world, python, WAITS_FOR_REAL)
	command = [updater.BackFile()] if way.startswith("the guide") else ["-P", "-m", "campy.update"]
	with open(str(world.tmp / "back.txt"), "wb") as f:
		p = subprocess.Popen([str(python)] + command + ["--back", "--yes"], cwd=str(world.home), stdout=f, stderr=f, stdin=subprocess.DEVNULL)
	try:
		t0 = time.monotonic()
		while not os.path.exists(there): # pip is at work: an environment may be without a campy from now on
			assert p.poll() is None and time.monotonic() - t0 < 240, (world.tmp / "back.txt").read_text()
			time.sleep(0.05)
		icons = [path.name for path in desktop.iterdir()]
	finally:
		for pid in everything_of(p.pid): # the computer goes off
			try:
				os.kill(pid, signal.SIGKILL)
			except ProcessLookupError:
				pass
		p.wait()
	stale(world.clone, world.Folder("99.1.0"))
	print((world.tmp / "back.txt").read_text()[-1500:], "\nicons while pip ran:", icons)
	run(python, "-m", "pip", "uninstall", "-q", "-y", "campy") # as pip takes the one out before it puts the other in
	assert world.Runs() == [None] and updater.Unfinished(str(world.clone)) is not None
	after = [path.name for path in desktop.iterdir()]
	assert icons and after, "C11, C3: the computer went off as {} ran, the environment has no campy, and the icon “{}” was never put on the " \
		"desktop: {}".format(way, updater.ICON, after)


# ---- contract, 3: notes for the version that is in use

def test_after_going_back_nothing_tells_to_install_the_version_that_was_given_up(world, monkeypatch): # noqa: F811
	# Live tracking's environment was made later, from the first folder (docs/install.md, "An environment that stays behind")
	rec, live = world.Env(), world.Env("live")
	world.Release("99.1.0")
	world.Prepare("99.1.0")
	run(rec, "-m", "pip", "install", "-q", "--no-deps", "-e", world.Folder("99.1.0"))
	world.Release("99.2.0")
	world.now = str(world.Folder("99.1.0"))
	job = world.Prepare("99.2.0", live=[str(live)])
	assert len(job["notes"]) == 1 and str(world.Folder("99.2.0")) in job["notes"][0] # right, for a switch to 99.2.0
	cut_off(world, job)
	run(rec, "-m", "pip", "uninstall", "-q", "-y", "campy") # as pip takes the old one out before it puts the new one in
	icon = subprocess.Popen([str(rec), updater.BackFile(), "--installer", "--no-browser"], cwd=str(world.home), stdout=subprocess.DEVNULL,
		stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
	try:
		wait_for(updater.Open)
		url = updater.Open()
		status = says(url, lambda s: s["state"] == "choose")[-1]["updating"]
		back, = [c for c in status["choices"] if c["label"] == "Go back to 99.1.0"]
		assert call(url, "/choose", {"folder": back["folder"]}) == (200, {"ok": True})
		says(url, lambda s: s["state"] != "choose", timeout=60)
		status = says(url, lambda s: s["state"] in ("done", "choose"))[-1]["updating"]
	finally:
		icon.kill()
		icon.wait()
	assert status["title"] == "campy 99.1.0 is in use" and world.Runs() == ["99.1.0", "clone"]
	# The panel is opened
	monkeypatch.setattr(manifest, "CampyRoot", lambda: str(world.Folder("99.1.0")))
	page = update.Ended()
	print(page)
	assert page["ok"] and page["to"] == "99.1.0" # "campy 99.1.0 is in use again", and under it each of its notes
	wrong = [note for note in page["notes"] if str(world.Folder("99.2.0")) in note or "99.2.0" in note]
	assert not wrong, "C2, C6: campy 99.1.0 is in use again, 99.2.0 was given up, and the page says: {}".format(wrong)


# ---- contract, 4: a git pull after a cut-off switch

@pytest.mark.parametrize("pulled", [True, False], ids=["git pull in the first folder", "control: none"])
def test_the_way_back_works_after_the_first_folder_was_updated_by_hand(world, pulled): # noqa: F811
	first, _ = world.Env(), world.Env("live")
	world.Release("99.1.0")
	cut_off(world, world.Prepare("99.1.0"), first)
	assert world.Runs() == ["99.1.0", "clone"] and updater.Unfinished(str(world.clone))
	if pulled:
		world.Release("99.2.0")
		run("git", "pull", "-q", cwd=world.clone)
	back = (first, updater.BackFile(), "--back", "--yes")
	code, out = run(*back, cwd=world.home, ok=False, timeout=600)
	runs, versions = world.Runs(), world.Versions()
	again = run(*back, cwd=world.home, ok=False, timeout=600)
	print(out[-2000:], "\nruns:", runs, versions, "\nthe same command again, as it says:", again)
	assert runs == ["clone", "clone"]
	assert code == 0 and "may be without campy" not in out, "C3, C2: both environments have a whole campy from {} ({}), and the way back says: {}\nThe " \
		"command that it names then says: {}".format(world.clone, versions, out.strip()[-700:], again[1].strip())


# ---- contract, 5: No, to finishing a switch

@pytest.mark.alone # campy-update looks for every program of campy's on the computer
def test_no_to_finishing_a_cut_off_switch_doesnt_say_that_a_version_stays_in_use(world): # noqa: F811
	first, live = world.Env(packages=True), world.Env("live")
	world.Release("99.1.0")
	cut_off(world, world.Prepare("99.1.0"), first)
	run(live, "-m", "pip", "uninstall", "-q", "-y", "campy") # as pip takes the old one out before it puts the new one in
	assert world.Runs() == ["99.1.0", None] and updater.Unfinished(str(world.clone))
	elsewhere = world.tmp / "elsewhere"
	elsewhere.mkdir()
	print(run(first, "-P", "-m", "campy.update", "--versions", cwd=elsewhere))
	for use, other in ((["--back"], "99.1.0"), (["--use", "99.1.0"], OLD)):
		code, out = run(first, "-P", "-m", "campy.update", *use, cwd=elsewhere, ok=False, timeout=600) # nobody says yes
		assert code == 1 and world.Runs() == ["99.1.0", None], out
		assert "campy {} stays in use".format(other) not in out, "C2: the environments run {}, no check has passed, and campy-update says: {}".format(
			world.Runs(), out.strip().splitlines()[-1])
		assert "still isn't finished" in out and "campy-update --use {}  (or 99.1.0)".format(OLD) in out
