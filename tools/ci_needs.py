#!/usr/bin/env python3
"""
Which of CI's test jobs a pull request needs: the "Changes" job of .github/workflows/tests.yml runs it, and it writes there
  code=true or false    whether anything changed that a test runs on (docs only: the test jobs start, and skip their steps)
  parts=[...]           the jobs of each platform. The installer's (INSTALLER) only when something changed that can affect them

13 of CI's 24 jobs test campy's installer, and a round waits mostly for GitHub's runners. So a pull request that can't affect
it doesn't start them. Everything runs on a push to dev or master, by hand, on a pull request to master, when the version
changes (setup.py), and when the changed files can't be listed. So a break that this misses is found on dev, before a release.

What can affect it, of campy's own modules: the installer itself and what it imports directly, the programs that ask it
something (campy-acquire, campy-live, campy-session, the panel), and the check of the configs, which it runs with a new
version. The others are named below, in LOADED_ONLY and IN_A_PROGRAM. What is only imported further down isn't counted, nor are
test files that the installer's tests only load: if one no longer loads, the main jobs fail too, and every round has those.

A file that none of the rules here knows counts as one that can: a new module too, until it is named there. That costs time,
never a test.

To ask it about the files of a branch: git diff --name-only origin/dev... | python tools/ci_needs.py --files
Only Python's standard library.
"""

import json, os, subprocess, sys

ALWAYS = ["main", "heavy"]
INSTALLER = ["installs", "attacks", "newest", "solo"]

# Files of docs/ that a test reads: a change to one is not docs only
READ_BY_TESTS = {"docs/config-reference.md", "docs/getting-started.md", "docs/quickstart.md", "docs/install.md"}
# and the one that the installer's tests read, for its commands
READ_BY_THE_INSTALLERS = {"docs/install.md"}

# In tests/, what the installer's tests are made of: their own files (test_update*.py), and those they take helpers from
HELPERS = {"conftest.py", "test_emu.py", "test_panel.py", "test_panel_tabs.py", "test_session.py"}

# The modules that the installer's tests load and never run: it only tries whether each still imports. Measured on 2 January 2027
LOADED_ONLY = {
	"campy/aim.py", "campy/aimqt.py", "campy/boardcoverage.py", "campy/bookmarks.py", "campy/box.py", "campy/cagefile.py",
	"campy/cagegrid.py", "campy/cagegrid_numba.py", "campy/cameras/basler.py", "campy/cameras/flir.py",
	"campy/cameras/flir_aravis.py", "campy/cameras/framecount.py", "campy/cameras/ratcam.py", "campy/configedit.py",
	"campy/copycheck.py", "campy/copyrigcheck.py", "campy/cpus.py", "campy/devicewatch.py", "campy/encodecheck.py",
	"campy/ephyslive.py", "campy/ephyssort.py", "campy/ephyssort_numba.py", "campy/ephystemplates.py", "campy/flirreset.py",
	"campy/infer.py", "campy/iobox/clockfile.py", "campy/iobox/daemon.py", "campy/iobox/link.py", "campy/labelmerge.py",
	"campy/labelpack.py", "campy/labsync.py", "campy/linuxsetup.py", "campy/liveaudio.py", "campy/liveexport.py",
	"campy/liveflag.py", "campy/livemodels.py", "campy/liveviewqt.py", "campy/livewatch.py", "campy/match.py",
	"campy/modeleval.py", "campy/modelfit.py", "campy/movedcameras.py", "campy/openephys.py", "campy/panellogo.py",
	"campy/peaks.py", "campy/pose3d.py", "campy/pose3d_numba.py", "campy/prefetch.py", "campy/qtask.py", "campy/quality.py",
	"campy/rules.py", "campy/runstats.py", "campy/spikeglx.py", "campy/sweep.py", "campy/syncmatch.py", "campy/synctest.py",
	"campy/traincheck.py", "campy/trigger/arduino.py", "campy/trigger/outputs.py", "campy/videoread.py",
}
# Those that they run only as part of a recording or a panel that they start. A fault in one shows in the main job's tests of
# that program too. (Or that only Windows runs, which wasn't measured)
IN_A_PROGRAM = {
	"campy/acquireview.py", "campy/align.py", "campy/avisoft.py", "campy/calibrate.py", "campy/calibrationstore.py",
	"campy/cameranames.py", "campy/cameras/emu.py", "campy/cameras/unicam.py", "campy/clock.py", "campy/copyqueue.py",
	"campy/ctrlc.py", "campy/devices.py", "campy/endsummary.py", "campy/frametimes.py", "campy/gpulog.py", "campy/keepawake.py",
	"campy/livefeed.py", "campy/livehealth.py", "campy/liveresults.py", "campy/liveview.py", "campy/newfiles.py",
	"campy/notify.py", "campy/pico.py", "campy/post.py", "campy/preflight.py", "campy/recorderkeep.py", "campy/replug.py",
	"campy/segments.py", "campy/startup.py", "campy/status.py", "campy/statusline.py", "campy/stopfile.py",
	"campy/trigger/trigger.py", "campy/triggercheck.py", "campy/usbwin.py", "campy/utils/utils.py", "campy/watch.py",
	"campy/winsetup.py", "campy/writer.py",
}


def DocsOnly(path):
	return (path.startswith("docs/") or path.endswith(".md")) and path not in READ_BY_TESTS


def Affects(path):
	"""Whether a change to this file can change what the installer's tests find."""
	if path in READ_BY_THE_INSTALLERS:
		return True
	if path.startswith("docs/") or path.endswith(".md"):
		return False
	folder, _, rest = path.partition("/")
	if folder == "tests":
		return rest in HELPERS or rest.startswith("test_update")
	if folder in (".claude", "bench", "chronicrecord", "tools", "ruff.toml"):
		return path == "tools/ci_needs.py"
	return path not in LOADED_ONLY | IN_A_PROGRAM


def Needs(files):
	"""(code, parts, why) for the files a pull request touches; None: they couldn't be listed."""
	if not files:
		return True, ALWAYS + INSTALLER, "No list of the changed files: every test runs."
	code = [path for path in files if not DocsOnly(path)]
	installer = [path for path in code if Affects(path)]
	if installer:
		return True, ALWAYS + INSTALLER, "Every test runs. What can affect the installer: " + ", ".join(installer)
	return bool(code), ALWAYS, "The installer's tests don't run: nothing changed here can affect them (tools/ci_needs.py). They run on dev " \
		"after the merge." + ("" if code else " Docs only: the other test jobs skip their steps.")


def Changed(repo, number, count):
	"""Every file that the pull request touches, a renamed one's old name too; None when GitHub doesn't give them all."""
	try:
		out = subprocess.run(["gh", "api", "repos/{}/pulls/{}/files?per_page=100".format(repo, number), "--paginate", "--jq",
			".[] | [.filename, .previous_filename]"], check=True, stdout=subprocess.PIPE, timeout=120).stdout.decode("utf-8")
		rows = [json.loads(line) for line in out.splitlines() if line.strip()]
		if len(rows) != int(count): # it lists 3000 at most
			print("GitHub lists {} changed files, and counts {}".format(len(rows), count))
			return None
		return [name for row in rows for name in row if name]
	except (OSError, subprocess.SubprocessError, ValueError, TypeError) as e:
		print("Could not list the pull request's files: {}".format(e))
		return None


def Decide(env, changed=Changed):
	if env.get("EVENT") != "pull_request":
		return True, ALWAYS + INSTALLER, "Not a pull request: every test runs."
	if env.get("BASE") == "master":
		return True, ALWAYS + INSTALLER, "A pull request to master: every test runs."
	return Needs(changed(env.get("GITHUB_REPOSITORY"), env.get("PR"), env.get("CHANGED")))


def main():
	if sys.argv[1:] == ["--files"]:
		print(Needs(sys.stdin.read().split("\n")[:-1])[2])
		return
	code, parts, why = Decide(os.environ)
	with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
		f.write("code={}\nparts={}\n".format(str(code).lower(), json.dumps(parts)))
	# On the run's own page too, so that nobody takes the missing jobs for passed ones
	print("::notice title=Which tests run::" + why.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A"))


if __name__ == "__main__":
	main()
