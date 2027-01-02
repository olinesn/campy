"""
The panel's Aim cameras (campy/panel.py): campy-aim started from the page,
only while nothing records, Start locked while it is open, its exit and why
shown, never two at once. A stand-in campy-aim (a script that waits for a
file and exits with the code in it), and campy-aim itself on emulated
cameras.
"""

import json
import os
import subprocess
import sys
import threading
import time

import pytest

from campy import panel, session
from test_aim import rig_config
from test_panel import SERVE_PORT, call, configs_folder, raw
from test_session import home, write_config # noqa: F401 (home: a fixture)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

STANDIN = r"""
import json, os, sys, time
here = os.environ["AIM_STANDIN"]
stop = sys.argv[1] # the panel's stop file (Close campy-aim)
with open(os.path.join(here, "starts"), "a") as f:
	f.write(json.dumps(sys.argv[2:]) + "\n")
print("Opening the cameras.", flush=True)
end = os.path.join(here, "end")
while not os.path.exists(end) and not os.path.exists(stop):
	time.sleep(0.05)
if os.path.exists(stop):
	print("Stopped (the stop file).")
	sys.exit(0)
while True: # an empty file is the writer between creating and writing it: not yet
	try:
		with open(end) as f:
			text = f.read()
	except PermissionError: # Windows, for the moment the file is replaced: not yet
		text = ""
	if text or os.path.exists(stop):
		break
	time.sleep(0.05)
if not text:
	print("Stopped (the stop file).")
	sys.exit(0)
code = int(text)
if code:
	print("Not opened: Camera0 (no flir camera for cameraSelection 0; none were found.)")
	print("No camera opened.")
sys.exit(code)
"""


@pytest.fixture
def standin(tmp_path, monkeypatch):
	# campy-aim's stand-in: each start written down (its arguments), open until end holds its exit code
	here = tmp_path / "standin"
	here.mkdir()
	script = here / "aim.py"
	script.write_text(STANDIN)
	monkeypatch.setenv("AIM_STANDIN", str(here))
	monkeypatch.setattr(panel, "AimCommand", lambda config, args, stop: [sys.executable, str(script), stop, config] +
		list(args))

	class Standin:
		folder = here

		@staticmethod
		def starts():
			f = here / "starts"
			return [json.loads(line) for line in f.read_text().splitlines()] if f.exists() else []

		@staticmethod
		def end(code):
			# whole or not there: a stand-in that polls between create and write would read ''
			(here / "end.tmp").write_text(str(code))
			deadline = time.monotonic() + 10
			while True:
				try:
					return os.replace(here / "end.tmp", here / "end")
				except PermissionError: # Windows, while the stand-in has the file open to read it
					if time.monotonic() > deadline:
						raise
					time.sleep(0.02)

	return Standin


def one_panel(tmp_path, args=(), **panel_section):
	config = write_config(tmp_path / "c.yaml", {"numCams": 2, "frameRate": 60, "videoFolder": str(tmp_path / "data"),
		"recTimeInSec": 60}, **({"panel": panel_section} if panel_section else {}))
	return panel.Panel(str(config), list(args), browser=False)


def wait_for(test, timeout=30):
	t0 = time.monotonic()
	while time.monotonic() - t0 < timeout:
		if test():
			return
		time.sleep(0.05)
	raise AssertionError("waited in vain")


def ended(p, timeout=60):
	wait_for(lambda: p.AimStatus()["state"] == "ended", timeout)
	return p.AimStatus()


def test_the_standin_waits_for_an_end_file_that_is_still_empty(tmp_path, standin):
	# The Windows CI flake of 29 December: the end file existed but was not yet written, and int('') crashed
	(standin.folder / "end").write_text("")
	p = subprocess.Popen([sys.executable, str(standin.folder / "aim.py"), str(tmp_path / "no-stop"), "c.yaml"],
		stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
	try:
		time.sleep(0.5) # several polls at 50 ms see the empty file
		assert p.poll() is None
		standin.end(0)
		out, _ = p.communicate(timeout=30)
	finally:
		if p.poll() is None:
			p.kill()
	assert p.returncode == 0, out


# Put before the stand-in's text: its first reads of the end file (or all of them) are refused, as on Windows
REFUSED = r"""
import builtins, os
def open(path, *args):
	refused = os.path.join(os.environ["AIM_STANDIN"], "refused")
	if os.path.basename(path) == "end":
		with builtins.open(refused, "a") as f:
			f.write("x")
		if os.path.getsize(refused) <= {}:
			raise PermissionError(13, "Permission denied", path)
	return builtins.open(path, *args)
"""


@pytest.mark.parametrize("ends", ["the end file", "the stop file"])
def test_the_standin_waits_for_an_end_file_it_may_not_open_yet(tmp_path, standin, ends):
	# The Windows CI flake of 2 January: opening the end file while it is replaced was a PermissionError, exit code 1
	stop, refused = tmp_path / "stop", standin.folder / "refused"
	script = standin.folder / "aim.py"
	script.write_text(REFUSED.format(3 if ends == "the end file" else 10**9) + STANDIN)
	standin.end(7)
	p = subprocess.Popen([sys.executable, str(script), str(stop), "c.yaml"], stdout=subprocess.PIPE,
		stderr=subprocess.STDOUT, text=True)
	try:
		if ends == "the stop file":
			wait_for(lambda: p.poll() is not None or refused.exists() and refused.stat().st_size >= 3)
			stop.write_text("")
		out, _ = p.communicate(timeout=30)
	finally:
		if p.poll() is None:
			p.kill()
	assert p.returncode == (7 if ends == "the end file" else 0), out
	assert refused.stat().st_size >= 4 if ends == "the end file" else "Stopped (the stop file)." in out


def test_the_end_file_is_replaced_once_its_reader_lets_go(standin, monkeypatch):
	# The same race from the other side: on Windows a file that is open to be read can't be replaced. There the refusals
	# are Windows's own (the file is held open here); elsewhere they are raised
	standin.end(1)
	held, replace, refused = open(standin.folder / "end"), os.replace, []
	def Replace(src, dst):
		try:
			if os.name != "nt" and not held.closed:
				raise PermissionError(13, "Permission denied", str(dst))
			replace(src, dst)
		except PermissionError:
			refused.append(dst)
			if len(refused) == 3:
				held.close()
			raise
	monkeypatch.setattr(os, "replace", Replace)
	try:
		standin.end(0)
	finally:
		held.close()
	assert len(refused) == 3 and (standin.folder / "end").read_text() == "0"


def test_the_reason_is_campy_aims_not_opened_lines_and_its_last():
	assert panel.AimReason(["Loading OpenCV took 3 s.", "Not opened: Camera0 (x); Camera1 (y).", "", "No camera opened."]) \
		== "Not opened: Camera0 (x); Camera1 (y).\nNo camera opened."
	assert panel.AimReason(["Traceback (most recent call last):", "  File ...", "ValueError: bad"]) == "ValueError: bad"
	assert panel.AimReason(["Not opened: Camera0 (x)."]) == "Not opened: Camera0 (x)."
	assert panel.AimReason([]) == "" and panel.AimReason(["  "]) == ""


def test_campy_aim_runs_with_the_config_and_the_panels_options(tmp_path):
	assert panel.AimCommand("/rig/c.yaml", ["--cameraGain", "3"], "/h/a.stop") == [session.Python(), "-P", "-m", "campy.aim",
		"/rig/c.yaml", "--stop-file", "/h/a.stop", "--cameraGain", "3"]


def test_aim_while_nothing_records_locks_start_until_it_ends(tmp_path, home, standin):
	p = one_panel(tmp_path, ["--cameraExposureTimeInUs", "1000"])
	assert p.AimStatus() == {"state": None, "why": None}
	assert p.Aim() is None
	assert p.AimStatus()["state"] == "starting" and p.aim_wanted
	# Asked for, not yet started: Start, the panel's Close and a second press are refused already
	assert p.Start({}) == panel.AIM_OPEN and p.wanted is None
	assert "already open" in p.Aim()
	p.AimStart() # the main thread (Idle)
	status = p.Status()["aim"]
	assert status["state"] == "open" and status["pid"] and status["config"] == str(tmp_path / "c.yaml")
	assert status["log"].startswith(os.path.join(str(home), ".campy", "logs", "campy-aim-"))
	# Open: Start refused, the panel can't close, a second press starts no second campy-aim
	assert p.Start({}) == panel.AIM_OPEN and p.wanted is None
	assert "close it first" in p.Close() and not p.closing
	assert "already open" in p.Aim()
	p.AimStart() # even if the main thread looked again
	wait_for(lambda: standin.starts())
	time.sleep(0.3)
	assert standin.starts() == [[str(tmp_path / "c.yaml"), "--cameraExposureTimeInUs", "1000"]]
	# Its window closed: exit code 0, no reason, and Start works again
	standin.end(0)
	status = ended(p)
	assert (status["code"], status["reason"], status["why"]) == (0, "", None)
	assert "Opening the cameras." in open(status["log"]).read()
	assert p.Start({}) is None and p.wanted is not None


def test_a_failed_campy_aim_says_why(tmp_path, home, standin):
	p = one_panel(tmp_path)
	assert p.Aim() is None
	p.AimStart()
	standin.end(1)
	status = ended(p)
	assert status["code"] == 1
	assert status["reason"] == "Not opened: Camera0 (no flir camera for cameraSelection 0; none were found.)\n" \
		"No camera opened."
	# The button is back: another press starts it again
	assert status["why"] is None and p.Start({}) is None
	p.wanted = None
	(standin.folder / "end").unlink()
	assert p.Aim() is None
	p.AimStart()
	assert p.AimStatus()["state"] == "open"
	standin.end(0)
	assert ended(p)["code"] == 0 and len(standin.starts()) == 2


def test_aim_is_refused_while_anything_records(tmp_path, home, standin, monkeypatch):
	p = one_panel(tmp_path)
	# A recording asked for or running
	assert p.Start({}) is None
	assert "A recording is running" in p.Aim() and p.aim is None
	assert "A recording is running" in p.AimStatus()["why"]
	p.wanted = None
	p.session = object()
	assert "A recording is running" in p.Aim()
	p.session = None
	# An earlier panel's recording, still running
	monkeypatch.setattr(panel, "Orphan", lambda: {"folder": "/data/2026-12-10", "pid": 1, "stop": "x", "started": None})
	assert "/data/2026-12-10" in p.Aim()
	monkeypatch.setattr(panel, "Orphan", lambda: None)
	# A Pico or SpikeGLX left running
	p.devices = type("Devices", (), {"Status": lambda self: {"pico": {"alive": True}}})()
	assert "The Pico or SpikeGLX is still running" in p.Aim()
	p.devices = None
	assert p.Aim() is None and standin.starts() == []


def test_without_cameras_or_with_video_off_there_is_nothing_to_aim(tmp_path, home, standin, monkeypatch):
	p = one_panel(tmp_path)
	p.switches["video"] = False
	assert "Video is off" in p.Aim() and "Video is off" in p.Status()["aim"]["why"]
	p.switches.pop("video")
	monkeypatch.setattr(p.config, "Cameras", lambda: (0, []))
	assert "no cameras" in p.Aim() and p.aim is None


def test_with_the_rig_lock_asked_for_it_runs_inside_the_panels_lock(tmp_path, home, standin, monkeypatch):
	# The panel runs in the rig's lock job (UnderRig: RIG_JOB in its environment), and campy-aim, its child, with it
	monkeypatch.delenv("RIG_JOB", raising=False)
	p = one_panel(tmp_path, rig_lock="auto")
	assert "rig's lock" in p.Aim() and p.aim is None
	monkeypatch.setenv("RIG_JOB", "panel-c-20261210")
	assert p.Aim() is None
	p.AimStart()
	wait_for(lambda: standin.starts())
	standin.end(0)
	assert ended(p)["code"] == 0


def test_a_folder_panel_aims_the_picked_experiment_and_keeps_it_while_open(tmp_path, home, standin, monkeypatch):
	monkeypatch.setenv("RIG_JOB", "panel-configs") # look.yaml asks for the rig's lock
	folder = configs_folder(tmp_path)
	p = panel.Panel(str(folder), ["--cameraGain", "2"], browser=False)
	assert p.Choose(str(folder / "look.yaml")) is None
	assert p.Aim() is None
	p.AimStart()
	wait_for(lambda: standin.starts())
	assert standin.starts() == [[str(folder / "look.yaml"), "--cameraGain", "2"]]
	# Another experiment can't be picked while it is open
	assert p.Choose(str(folder / "live.yaml")) == panel.AIM_OPEN and p.config.path == str(folder / "look.yaml")
	standin.end(0)
	ended(p)
	assert p.Choose(str(folder / "live.yaml")) is None


def test_the_idle_panel_starts_it_and_closing_the_panel_ends_it(tmp_path, home, standin):
	# The page's thread only asks; the panel's main thread, waiting in Idle, starts it (a child tied to the panel)
	p = one_panel(tmp_path)
	assert p.Aim() is None
	done = threading.Event()

	def close_once_open():
		wait_for(lambda: p.aim["state"] == "open" and standin.starts())
		p.closing = True
		done.set()

	threading.Thread(target=close_once_open, daemon=True).start()
	assert p.Idle() is False
	assert done.wait(30)
	process = p.aim["process"]
	assert process.poll() is None
	p.AimEnd() # Run's finally, as the panel closes
	assert process.poll() is not None and standin.starts() == [[str(tmp_path / "c.yaml")]]


def test_the_aim_request_needs_the_pages_key(tmp_path, home, standin):
	p = one_panel(tmp_path)
	p.port = SERVE_PORT + 60
	p.Serve()
	try:
		key = "?t=" + p.token
		assert raw(p, "POST", "/aim?t=wrong", {"Content-Type": "application/json"}, "{}")[0] == 403
		assert raw(p, "POST", "/aim" + key, {"Origin": "https://evil.example", "Content-Type": "application/json"},
			"{}")[0] == 403
		assert p.aim is None
		assert call(p.url, "/aim", {}) == (200, {"ok": True})
		assert call(p.url, "/status.json")[1]["aim"]["state"] == "starting"
		code, said = call(p.url, "/aim", {})
		assert code == 409 and "already open" in said["error"]
		code, said = call(p.url, "/start", {})
		assert code == 409 and said["error"] == panel.AIM_OPEN
		assert raw(p, "POST", "/aim-close?t=wrong", {"Content-Type": "application/json"}, "{}")[0] == 403
		p.AimStart()
		standin.end(1)
		wait_for(lambda: call(p.url, "/status.json")[1]["aim"]["state"] == "ended")
		aim = call(p.url, "/status.json")[1]["aim"]
		assert aim["code"] == 1 and aim["reason"].endswith("No camera opened.")
		assert len(standin.starts()) == 1
	finally:
		p.server.shutdown()
		p.server.server_close()


def test_close_campy_aim_from_the_page(tmp_path, home, standin):
	p = one_panel(tmp_path)
	assert p.AimClose() == "campy-aim isn't open."
	assert p.Aim() is None
	assert p.AimClose() == "campy-aim isn't open." # asked for, not started yet
	p.AimStart()
	wait_for(lambda: standin.starts())
	stop = p.aim["stop"]
	assert stop.startswith(os.path.join(str(home), ".campy", "logs", "campy-aim-")) and stop.endswith(".stop")
	assert p.AimClose() is None and os.path.exists(stop)
	assert p.AimStatus()["closing"] is True
	status = ended(p)
	assert (status["code"], status["reason"]) == (0, "") # it closed itself, as from its window's close button
	assert "Stopped (the stop file)." in open(status["log"]).read()
	assert not os.path.exists(stop) # removed once it has done its work
	assert p.Start({}) is None


def test_the_panel_closing_closes_campy_aim_by_its_stop_file(tmp_path, home, standin):
	p = one_panel(tmp_path)
	assert p.Aim() is None
	p.AimStart()
	wait_for(lambda: standin.starts())
	process = p.aim["process"]
	t0 = time.monotonic()
	p.AimEnd(wait=30)
	assert process.returncode == 0 and time.monotonic() - t0 < 20 # closed itself, not ended by the panel


def test_the_page_has_the_aim_button():
	from campy import panelpage
	page = panelpage.PAGE
	assert '<button id="aim"' in page and ">Aim cameras</button>" in page
	assert 'post("/aim")' in page and "renderAim(s.aim)" in page
	assert '$("start").disabled = open' in page # Start off while campy-aim is open
	assert '<button id="aimclose"' in page and 'post("/aim-close")' in page and 'confirm("Close campy-aim?' in page


# ------------------------------------------------------------------ campy-aim itself, on emulated cameras

@pytest.fixture
def real_aim(monkeypatch):
	# campy-aim as the panel runs it, with --text and --seconds added (no window in the tests)
	monkeypatch.setenv("PYTHONPATH", REPO)
	monkeypatch.delenv("IMAGEIO_FFMPEG_EXE", raising=False)
	command = panel.AimCommand
	seconds = {"s": "2"}
	monkeypatch.setattr(panel, "AimCommand", lambda config, args, stop: command(config, args, stop) + ["--text",
		"--seconds", seconds["s"]])
	return seconds


def test_campy_aim_from_the_panel_opens_the_emulated_cameras(tmp_path, home, real_aim):
	config = rig_config(tmp_path, "cameraGain: 0", "recTimeInSec: 60")
	p = panel.Panel(str(config), ["--cameraGain", "[0, 6]"], browser=False)
	assert p.Aim() is None
	p.AimStart()
	status = ended(p, timeout=120)
	said = open(status["log"]).read()
	assert status["code"] == 0, said
	assert status["reason"] == ""
	assert "2 cameras free-running at 10 fps (campy-aim records nothing)." in said
	assert "gain 6.0 dB" in said # the panel's own --key value options reach it


def test_campy_aim_from_the_panel_says_which_cameras_did_not_open(tmp_path, home, real_aim):
	config = rig_config(tmp_path, "recTimeInSec: 60")
	for name in ("Top", "Side"): # their clips gone: the emulated cameras can't open
		os.remove(tmp_path / name / "clip.mp4")
	p = panel.Panel(str(config), browser=False)
	assert p.Aim() is None
	p.AimStart()
	status = ended(p, timeout=120)
	assert status["code"] == 1, open(status["log"]).read()
	assert status["reason"].startswith("Not opened: Top (") and status["reason"].endswith("No camera opened.")


def test_close_campy_aim_from_the_page_closes_the_emulated_cameras(tmp_path, home, real_aim):
	real_aim["s"] = "120" # it would run for 2 minutes
	config = rig_config(tmp_path, "recTimeInSec: 60")
	p = panel.Panel(str(config), browser=False)
	assert p.Aim() is None
	p.AimStart()
	wait_for(lambda: all("{}: first frame".format(c) in open(p.aim["log"]).read() for c in ("Top", "Side")), timeout=60)
	t0 = time.monotonic()
	assert p.AimClose() is None
	status = ended(p, timeout=60)
	said = open(status["log"]).read()
	assert status["code"] == 0, said # every camera sent frames, and closed
	assert "Stopped (the stop file " in said and time.monotonic() - t0 < 30
