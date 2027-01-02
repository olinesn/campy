import os, shutil, socketserver, subprocess, sys, time, warnings

import pytest
from hypothesis import HealthCheck, Phase, settings

# Hypothesis's profiles, for the property tests (tests/test_*_properties.py; docs/development.md).
# ci (default): the same inputs every run, so a required check never goes red at random; no per-example deadline,
# so a slow runner can't fail an example; no database, since CI runners start empty anyway
settings.register_profile("ci", max_examples=100, derandomize=True, deadline=None, database=None,
	suppress_health_check=[HealthCheck.too_slow])
# explore: new random inputs every run, many more of them: on request only, never in CI. derandomize=False said
# outright: where CI or GITHUB_ACTIONS is set, Hypothesis derandomizes a profile that doesn't say, and every seed would
# try the same inputs
settings.register_profile("explore", max_examples=5000, derandomize=False, deadline=None, database=None,
	print_blob=True)
# mutation: ci without shrinking, for measuring the properties against planted bugs (the fuzz and mutation plugins):
# the same inputs as ci, so the same verdicts, sooner
settings.register_profile("mutation", parent=settings.get_profile("ci"), phases=set(Phase) - {Phase.shrink})
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))

# Waits that no test needs at their full length, several hundred of each in a run (2 January 2027: about 4 minutes of the workers'
# time on Linux). Set before campy is imported, and the programs the tests start inherit them.
# keepAwake watches the command it starts for a refusal for 0.5 s (campy/keepawake.py): tests/test_keepawake.py, which tests
# that, puts the 0.5 s back. SpikeGLX gets 3 s to close its last file (campy/devices.py): its stand-in closes it at once
os.environ.setdefault("CAMPY_TEST_AWAKE_S", "0.05")
os.environ.setdefault("CAMPY_TEST_SGLX_CLOSE_S", "0.1")
# A server's shutdown() returns when its serve_forever next looks, twice a second by default: the servers in the tests' own
# processes (a stand-in for GitHub, the panel, calibrat3's) look 20 times
socketserver.BaseServer.serve_forever.__defaults__ = (0.05,)

HERE = os.path.dirname(os.path.abspath(__file__))
SKETCH = os.path.join(os.path.dirname(HERE), "campy", "trigger", "trigger.ino")
TIMER_SKETCH = os.path.join(os.path.dirname(HERE), "chronicrecord", "chronic_timer", "chronic_timer.ino")
CXX = shutil.which("c++") or shutil.which("g++") or shutil.which("clang++")


def Compile(sketch, exe, *flags):
	# A sketch, compiled for this computer against a simulated Arduino (tests/arduino_sim)
	if CXX is None:
		pytest.skip("needs a C++ compiler")
	sim_dir = os.path.join(HERE, "arduino_sim")
	subprocess.run([CXX, "-std=c++11", "-O2", *flags, "-I", sim_dir, "-include", "Arduino.h", "-x", "c++", sketch,
		"-x", "none", os.path.join(sim_dir, "sim.cpp"), "-o", exe], check=True)
	return exe


def NoColoramaWrapping():
	# colorama's init() sets sys.stdout to a wrapper around the stream current at that moment, and reinit() sets that
	# wrapper again later (libraries call them on Windows when they are imported). In a test worker that stream is one
	# test's captured output, closed when it ends: a later test's print then failed in it, as campy-live said its
	# first line ("I/O operation on closed file", 18 November 2026, GitHub's Windows runner, 3 of 5 runs). campy
	# never uses colorama, and pytest's own use (its terminal writer wraps its file itself) doesn't go through these.
	try:
		import colorama, colorama.initialise
	except ImportError:
		return
	for module in (colorama, colorama.initialise):
		for name in ("init", "reinit", "deinit", "just_fix_windows_console"):
			if hasattr(module, name):
				setattr(module, name, lambda *args, **kwargs: None)


NoColoramaWrapping()


def CtrlCAtDefault():
	# Ctrl-C (SIGINT) at Python's default in this process, whatever started pytest. A job started in the background
	# by a non-interactive shell (nohup pytest ... &, as a run under the rig lock on a lab machine often is) begins
	# with SIGINT ignored, and every program a test starts inherits that: the panel tests' Ctrl-C then never reached
	# the panel, which stayed open and failed its test 30 s later (24 November 2026, 5 tests on one worker of 6)
	import signal
	try:
		signal.signal(signal.SIGINT, signal.default_int_handler)
	except ValueError: # not the main thread: leave it
		pass


CtrlCAtDefault()


@pytest.fixture(autouse=True)
def ctrl_c_kept():
	# Each test leaves Ctrl-C's handler as it found it: campy-acquire run in a test's own process installs its own
	# (campy.utils.utils.QueueKeyboardInterrupt) and leaves it, and an ignored one would be inherited by every program
	# a later test starts on this worker
	import signal
	handler = signal.getsignal(signal.SIGINT)
	yield
	if signal.getsignal(signal.SIGINT) is not handler:
		try:
			signal.signal(signal.SIGINT, handler)
		except (ValueError, TypeError):
			pass


@pytest.fixture(autouse=True)
def camera_names_of_its_own(tmp_path_factory, monkeypatch):
	# Each test's campy-acquire remembers camera names (campy/cameranames.py) in a file of its own, never in this
	# computer's ~/.campy/camera-names.json, and none is there as it starts; the programs it starts inherit this
	folder = tmp_path_factory.mktemp("camera-names")
	monkeypatch.setenv("CAMPY_CAMERA_NAMES_FILE", str(folder / "camera-names.json"))
	monkeypatch.delenv("CAMPY_CAMERA_SERIALS", raising=False)
	monkeypatch.delenv("CAMPY_EMU_SERIALS", raising=False)


@pytest.fixture(autouse=True)
def no_update_check(monkeypatch):
	# No test's panel asks GitHub whether a newer campy is out (campy/update.py), nor any program a test starts: a test
	# of it takes this away, and asks a server of its own
	monkeypatch.setenv("CAMPY_UPDATE_CHECK", "off")


@pytest.fixture(autouse=True)
def std_streams_kept(request):
	# Each test leaves sys.stdout and sys.stderr as it found them: one that replaced them (or a library it imported)
	# would hand the next test on its worker a stream that may be closed. Put back, and the test that did it is said
	streams = (sys.stdout, sys.stderr)
	yield
	changed = [name for name, stream in zip(("stdout", "stderr"), streams) if getattr(sys, name) is not stream]
	if changed:
		sys.stdout, sys.stderr = streams
		warnings.warn("{} left sys.{} replaced: put back".format(request.node.nodeid, " and sys.".join(changed)))


@pytest.fixture(autouse=True)
def copies_end_with_their_test(monkeypatch):
	# Every panel copy queue a test makes (campy/copyqueue.py) has copied all it was given by the time the test ends.
	# Its thread lasts as long as the test process: a recording still waiting in it was copied during the next tests of
	# the same worker, through their stand-ins for keepAwake and post.StepCopy. test_the_computer_is_kept_awake_while_
	# each_copy_runs then counted a third copy and a third keepAwake request, an earlier test's (GitHub's Windows
	# runner, 15 and 18 December 2026). Waited for here, under the test's own stand-ins, so the next test starts without
	# them, and the test that left them fails, saying which
	from campy import copyqueue
	made, real = [], copyqueue.CopyQueue.__init__

	def init(self, *args, **kwargs):
		real(self, *args, **kwargs)
		made.append(self)
	monkeypatch.setattr(copyqueue.CopyQueue, "__init__", init)
	yield
	left = [job.folder for queue in made for job in queue.Pending()]
	t0 = time.monotonic()
	while any(queue.Pending() for queue in made) and time.monotonic() - t0 < 30:
		time.sleep(0.05)
	assert not left, "this test ended with copies still waiting or copying in a copy queue it made ({}): they would " \
		"run during later tests, through those tests' stand-ins. Wait for them before the test ends (Pending() " \
		"empty)".format(", ".join(left))


# The files whose tests CI runs in the CPU-heavy job, once the heavy tests are done, so that a platform's two jobs take about
# as long as each other: on Windows, the slowest, the main job took 10:52 and the heavy one 4:17; with these moved, 7:44 and
# 7:14 (28 December 2026). By 2 January 2027 they took 12.2 and 7.9 minutes there, and six more files moved (the last two lines).
# Many of them wait more than they compute, as the main job's do; those that compute (random inputs, whole recordings made up)
# are here for Windows, where they take up to five times as long as on Linux. Nothing here may need ffprobe or nireyecam, which only the main job
# installs. When tools/ci_time.py's weekly look says a job has grown, move a file: each job's log ends with its tests of 1 s
# or more
LATER = {"test_avisoft.py", "test_chronic_control.py", "test_copycheck.py", "test_ffmpeg_restart.py", "test_labsync.py",
	"test_labsync_properties.py", "test_recorderkeep.py", "test_triggercheck_properties.py", "test_watch_acquire.py",
	"test_align_replug_breaks.py", "test_align_replug_properties.py", "test_boardcoverage_breaks.py", "test_calibrationstore_breaks.py",
	"test_moved_cameras.py", "test_syncmatch.py"}

# campy's installer (campy/updater.py): in jobs of their own. Every test of these files makes a real environment, and is marked
# heavy; those marked alone too run in one more job, one at a time. Each job is stopped after 20 minutes: on Windows, the slowest,
# INSTALLS take 10, ATTACKS 15, and NEWEST would take either past it, so they have their own there (1 January 2027)
INSTALLS = {"test_updater.py"}
ATTACKS = {"test_update_crashes.py", "test_update_redteam.py", "test_update_redteam2.py", "test_update_redteam3.py", "test_update_redteam4.py",
	"test_update_redteam5.py"}
NEWEST = {"test_update_redteam6.py"}


def pytest_configure(config):
	config.addinivalue_line("markers", "alone: needs the machine to itself (a frame writer kept to 100 fps needs a "
		"free core), so it runs with no other test beside it: not on pytest-xdist's workers")
	config.addinivalue_line("markers", "heavy: keeps one or more cores busy for many seconds (numba's spike sorting, "
		"OpenCV's cage pictures). CI runs these in jobs of their own, on runners apart from the rest, so they don't "
		"hold up the tests timed against the clock (emulated cameras, the simulated boards)")
	config.addinivalue_line("markers", "later: CI runs it in the CPU-heavy job, after the heavy tests (LATER, above)")
	config.addinivalue_line("markers", "installs: a test of campy's installer: a job of its own in CI (INSTALLS, above)")
	config.addinivalue_line("markers", "attacks: the same, one of the red teams' (ATTACKS, above)")
	config.addinivalue_line("markers", "newest: the same, one of the newest red team's (NEWEST, above)")


@pytest.hookimpl(tryfirst=True) # before -m picks among the marks
def pytest_collection_modifyitems(config, items):
	for item in items:
		for names, mark in ((LATER, "later"), (INSTALLS, "installs"), (ATTACKS, "attacks"), (NEWEST, "newest")):
			if item.path.name in names:
				item.add_marker(mark)
	# Run in parallel (pytest -n, pytest-xdist), the other workers are Python processes, some with ffmpegs, that hold
	# up the viewer test's 100 fps frame writer. There it is skipped, and runs on its own after: pytest -m alone tests
	# (.github/workflows/tests.yml, docs/development.md)
	if not os.environ.get("PYTEST_XDIST_WORKER"):
		return
	skip = pytest.mark.skip(reason="runs alone, not beside other tests: pytest -m alone tests")
	for item in items:
		if item.get_closest_marker("alone"):
			item.add_marker(skip)


def pytest_terminal_summary(terminalreporter):
	# What a test measured (record_property("measured", "<a line>")), said at the end of the run, so that CI's log
	# keeps it: a passing test's output isn't shown, and pytest-xdist's workers' output never is. tests/test_avisoft.py
	# times a listing of RECORDER's windows on CI's Windows runner
	lines = [value for report in terminalreporter.stats.get("passed", []) for name, value in
		getattr(report, "user_properties", []) if name == "measured"]
	if lines:
		terminalreporter.section("measured")
		for line in lines:
			terminalreporter.write_line(line)


@pytest.fixture(scope="session")
def sim(tmp_path_factory):
	# campy/trigger/trigger.ino
	return Compile(SKETCH, str(tmp_path_factory.mktemp("sketch") / "sim"))


@pytest.fixture(scope="session")
def old_sim(tmp_path_factory):
	# tests/old_trigger/trigger.ino: the trigger sketch an older campy flashed (6 s settling delay, no test LED)
	old = os.path.join(HERE, "old_trigger")
	return Compile(os.path.join(old, "trigger.ino"), str(tmp_path_factory.mktemp("old_sketch") / "sim"), "-include",
		os.path.join(old, "prototypes.h"))


@pytest.fixture(scope="session")
def upstream_sim(tmp_path_factory):
	# The trigger sketch upstream campy (github.com/ksseverson57/campy, master) ships: tests/old_trigger/trigger.ino
	# with its settling delay at 4 s instead of 6 s, its only difference from that copy (checked 13 November 2026)
	old = os.path.join(HERE, "old_trigger")
	folder = tmp_path_factory.mktemp("upstream_sketch")
	with open(os.path.join(old, "trigger.ino")) as f:
		text = f.read()
	assert text.count("delay(6000);") == 1
	sketch = folder / "trigger.ino"
	sketch.write_text(text.replace("delay(6000);", "delay(4000);"))
	return Compile(str(sketch), str(folder / "sim"), "-include", os.path.join(old, "prototypes.h"))


@pytest.fixture(scope="session", params=["pico", "nano"])
def timer_sim(request, tmp_path_factory):
	# chronicrecord/chronic_timer/chronic_timer.ino: ChronicRecord's timer,
	# as the Pico runs it (a PIO state machine makes the outputs) and as the Nano ESP32 does
	flags = ["-DSIM_PIO"] if request.param == "pico" else []
	return Compile(TIMER_SKETCH, str(tmp_path_factory.mktemp("timer") / "sim"), *flags)


@pytest.fixture(autouse=True)
def no_real_alerts(monkeypatch, tmp_path_factory):
	# No test sends to the alerts file of the computer it runs on (Slack, healthchecks.io), or writes its
	# ~/.campy/status/recording.json: campy-acquires started by tests inherit these too. A test that wants
	# alerts names its own file.
	folder = tmp_path_factory.mktemp("campy-home")
	monkeypatch.setenv("CAMPY_ALERTS_FILE", str(folder / "no-alerts.yaml"))
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(folder / "status"))


@pytest.fixture(autouse=True)
def no_camera_opening():
	# campy/startup.py holds what a camera says as it opens, per process: each test starts with none
	from campy import startup
	startup.End()
	yield
	startup.End()


# os's own, taken now: a test can stand in for them (tests/test_cpus.py gives Windows a sched_getaffinity)
GETPRIORITY, GETAFFINITY = getattr(os, "getpriority", None), getattr(os, "sched_getaffinity", None)


def Placement():
	# This process's niceness and CPUs, which every process it starts inherits (None where they can't be read)
	nice = GETPRIORITY(os.PRIO_PROCESS, 0) if GETPRIORITY else None
	cpus = sorted(GETAFFINITY(0)) if GETAFFINITY else None
	return nice, cpus


@pytest.fixture(autouse=True)
def placement_kept():
	# No test leaves the test process niced or pinned. Every campy-acquire and ffmpeg a later test of the same worker
	# starts inherits it, and a process can't raise its own priority again: campy-ephys templates' LowerPriority, run
	# in-process by tests/test_ephystemplates.py, left its xdist worker at nice 10, and on a busy runner a later
	# test_ffmpeg_killed_and_restarted on it waited 20 s for campy's ffmpegs (Linux, 29 November 2026)
	before = Placement()
	yield
	after = Placement()
	assert after == before, "this test left the test process's (niceness, CPUs) at {}, from {}: every process later " \
		"tests start inherits them".format(after, before)


OUTPUTS_SKETCH = os.path.join(os.path.dirname(HERE), "campy", "outputs_board", "campy_outputs", "campy_outputs.ino")


@pytest.fixture(scope="session")
def outputs_sim(tmp_path_factory):
	# campy/outputs_board/campy_outputs: the board campy-rules switches
	return Compile(OUTPUTS_SKETCH, str(tmp_path_factory.mktemp("outputs") / "sim"))


def NumbaLoadersDone():
	"""
	Waits for every numba loader thread of this process (ephyssort's, pose3d's, cagegrid's StartFast: "campy ...
	numba") still compiling or loading. For a test that hides numba (sys.modules["numba"] = None) or replaces a
	module's _FAST: a loader another test started, still running then, would compile with numba gone from under it,
	which breaks the compile and can leave numba's on-disk cache (cache=True, shared by every test worker) holding a
	function it can't load again ("No module named '<dynamic>'"), and would write its state into the test's _FAST.
	"""
	import threading
	for thread in threading.enumerate():
		if thread.name.startswith("campy ") and thread.name.endswith(" numba"):
			thread.join()
