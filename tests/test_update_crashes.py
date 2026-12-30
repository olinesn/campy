"""
The installer killed at many moments of a switch, one run for each: whatever is left, the desktop icon's program must bring
every environment to one whole version, and Python must really load that one. The moments go by the switch's own steps, a little
later in each step for every run, so they fall in it however fast the computer is: as pip works in the first environment, in the
second, and in the check. (By the clock alone 48 of 60 came after the end.) CAMPY_CRASHES says how many (6; the stress run: 180).
"""

import json
import os
import signal
import subprocess
import sys
import time

import pytest

from campy import updater
from test_panel import call
from test_session import home # noqa: F401 (a fixture)
from test_update_redteam import POSIX, text
from test_updater import OLD, needs, run, says, source, stale, wheels, world # noqa: F401 (fixtures)

pytestmark = [pytest.mark.heavy, POSIX]
CRASHES = int(os.environ.get("CAMPY_CRASHES") or 6)
LOADS = "import os; from campy import strictjson; from importlib.metadata import version; print(version('campy'), os.path.dirname(os.path.dirname(" \
	"strictjson.__file__)))"
# The icon's program, not kept from working by the other tests' campy programs on this computer
INSTALLER = "import runpy, sys; sys.path.insert(0, sys.argv[1]); sys.argv = [sys.argv[1] + '/updater.py', '--installer', '--no-browser']; import updater; " \
	"updater.Running = lambda: []; sys.exit(updater.Main(sys.argv[1:]))"


def everything_of(pid):
	"""A process and all it started, whatever group each is in: the pids."""
	out, parents = [pid], {}
	for line in subprocess.run(["ps", "-A", "-o", "pid=,ppid="], stdout=subprocess.PIPE, text=True).stdout.splitlines():
		child, parent = map(int, line.split())
		parents.setdefault(parent, []).append(child)
	for p in out:
		out += parents.get(p, [])
	return out


def programs(python):
	return sorted(name for name in os.listdir(os.path.dirname(str(python))) if name.startswith("campy-"))


@pytest.mark.parametrize("n", range(CRASHES))
def test_whatever_moment_the_power_goes_the_icon_brings_back_a_whole_campy(world, n): # noqa: F811
	envs = [world.Env(), world.Env("live")]
	world.Wheel("campynewdep", "1.0") # a package to add, too
	(world.home / "Desktop").mkdir()
	commands = [programs(python) for python in envs]
	assert "campy-session" in commands[0] and "campy-acquire" in commands[1]
	def adds(folder):
		needs("campynewdep")(folder)
		with open(str(folder / "campy" / "bookmarks.py"), "a") as f:
			f.write("import campynewdep\n")
	world.Release("99.1.0", adds)
	job = world.Prepare("99.1.0")
	assert [env["adds"]["packages"] for env in job["envs"]] == [{"campynewdep": "1.0"}] * 2
	# The step, and how long after it begins: pip takes most of a second for each environment, and changes campy at its end
	step = ("in the environment recording ...", "in the environment live ...", "Check that campy")[n % 3]
	moment = (n // 3 + 0.5) / max(1, CRASHES // 3) * 1.5
	p = subprocess.Popen(updater.Launch(job), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
	while p.poll() is None and step not in text(os.path.join(job["folder"], "log.txt")):
		time.sleep(0.002)
	t0 = time.monotonic()
	while p.poll() is None and time.monotonic() - t0 < moment:
		time.sleep(0.002)
	if p.poll() is None:
		pids = everything_of(p.pid)
		for sig in (signal.SIGSTOP, signal.SIGKILL):
			for pid in pids:
				try:
					os.kill(pid, sig)
				except ProcessLookupError:
					pass
	p.wait()
	stale(*updater.Both(job))
	left = {"step": step, "after": round(moment, 3), "runs": world.Runs(), "unfinished": updater.Unfinished(str(world.clone)) is not None}
	print(json.dumps(left))
	if os.environ.get("CAMPY_CRASHES_LOG"): # where each one fell, for whoever runs many
		with open(os.environ["CAMPY_CRASHES_LOG"], "a") as f:
			f.write(json.dumps(dict(left, done=p.returncode == 0)) + "\n")
	last = updater.Last(str(world.clone)) or {}
	assert left["unfinished"] or left["runs"] == ["clone"] * 2 and not last.get("ok") or left["runs"] == ["99.1.0"] * 2 and last["ok"], \
		"half done, or done, and nothing says so: {}, {}".format(left, last)
	with open(str(world.tmp / "icon.txt"), "wb") as f:
		icon = subprocess.Popen([sys.executable, "-c", INSTALLER, os.path.dirname(updater.BackFile())], cwd=str(world.home), stdout=f, stderr=f)
	try:
		t0 = time.monotonic()
		while updater.Open() is None:
			assert icon.poll() is None and time.monotonic() - t0 < 60, (world.tmp / "icon.txt").read_text()
			time.sleep(0.05)
		url = updater.Open()
		status = says(url, lambda s: s["state"] in ("choose", "done"))[-1]["updating"]
		assert (status["state"] == "choose") is left["unfinished"], status
		if status["state"] == "choose":
			assert call(url, "/choose", {"folder": status["choices"][n % 2]["folder"]}) == (200, {"ok": True}) # back, and on, in turn
			status = says(url, lambda s: s["state"] == "done")[-1]["updating"]
			assert not status.get("why") and not status.get("notes"), status
			assert world.Runs() == (["clone"] * 2 if n % 2 == 0 else ["99.1.0"] * 2)
		assert call(url, "/close", {}) == (200, {"ok": True}) and icon.wait(timeout=30) == 0
	finally:
		if icon.poll() is None:
			icon.kill()
		print((world.tmp / "icon.txt").read_text()[-1500:])
	for python in envs: # the package it adds: whole, or not there at all
		code, said = run(python, "-P", "-c", "import campynewdep; from importlib.metadata import files; print(len(files('campynewdep')))", ok=False)
		assert code == 0 or "No module named 'campynewdep'" in said, said
	runs, = set(world.Runs())
	want = (OLD, str(world.clone)) if runs == "clone" else ("99.1.0", str(world.Folder("99.1.0")))
	for python, had in zip(envs, commands, strict=True): # what Python really loads, whatever is written down
		assert programs(python) == had, "commands of campy's are missing"
		version, folder = run(python, "-P", "-c", LOADS).strip().split(" ", 1)
		assert version == want[0] and os.path.samefile(folder, want[1]), (version, folder)
	assert updater.Unfinished(str(world.clone)) is None and not list((world.home / "Desktop").iterdir()) # the icon has gone, too
