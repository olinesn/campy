"""
The panel's Stop while campy-session starts, before campy-acquire runs: as campy-live loads its models (up to
live.ready_timeout_s, 120 s) or campy-box sets its board up (box.ready_timeout_s, 30 s), with or without SpikeGLX and
RECORDER started before them. It ends the start, with nothing recorded, as Ctrl-C does (Session.StopStarting,
StoppedBeforeRecording). Before December 2026 the page showed no Stop then, and its Stop found no campy-acquire to stop
("campy-acquire isn't running."), or, with SpikeGLX or RECORDER, waited for campy-acquire's loop: either way the
recording started. Driven through the panel's own start (Panel.Record, so Session.Run) in this process, with stand-ins
for campy-live, campy-box, SpikeGLX (tests/fake_sglx) and RECORDER (tests/fake_recorder); the Stop comes from another
thread, as the panel's server calls it.
"""

import json, os, signal, sys, threading, time

import pytest

from campy import panel, post, session
from test_avisoft import FAKE, INI, close_fake, popen_fake
from test_panel import page_functions, run_node
from test_session import BOX_TASK, write_config, home # noqa: F401 (home: a fixture)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_SDK = os.path.join(REPO, "tests", "fake_sglx")

# A stand-in for campy-live and campy-box, run in the recording's folder: slow to get ready, as campy-live loading its
# models. It writes its --ready-file only once the test's go file is there, and ends at its --stop-file (exit code 0),
# removing it as campy-live does (stopfile.Watch.Stop), or leaving it as campy-box does (box). As campy-box (box), it
# first writes its logs, as campy-box does before its board is set up (box.Box.Run: <--out>.events.jsonl, .task.yaml,
# .board.txt). Exit code 9 if neither file comes within 120 s
STAND_IN = """
import json, os, sys, time
args = sys.argv[1:]
ready, stop, go = args[args.index('--ready-file') + 1], args[args.index('--stop-file') + 1], {go!r}
if {box!r}:
	out = args[args.index('--out') + 1]
	os.makedirs(os.path.dirname(out), exist_ok=True)
	with open(out + '.events.jsonl', 'x') as f:
		f.write(json.dumps(dict(kind='start', host_ns=time.time_ns())) + '\\n')
	for end in ('.task.yaml', '.board.txt'):
		open(out + end, 'x').close()
t0 = time.monotonic()
while not os.path.exists(stop) and time.monotonic() - t0 < 120:
	if os.path.exists(go) and not os.path.exists(ready):
		open(ready, 'w').close()
	time.sleep(0.02)
if not os.path.exists(stop):
	sys.exit(9)
if not {box!r}:
	os.remove(stop)
"""


def a_panel(tmp_path, monkeypatch, waits_for, required=False, devices=False):
	"""
	A panel (in this process) whose recording starts a stand-in campy-live or campy-box (waits_for, STAND_IN), with
	SpikeGLX and RECORDER before it (devices), then a campy-acquire that ends at once, exit code 0. Its go file makes
	the stand-in ready.
	"""
	go = tmp_path / "go"
	sections = {"view": False, "post": {"remux": False, "export": False}}
	if waits_for == "live":
		sections["live"] = {"model": "none", "python": sys.executable, "required": required, "watch": False,
			"ready_timeout_s": 60}
		monkeypatch.setattr(session, "CheckLiveEnv", lambda python, env=None: {})
		monkeypatch.setattr(session, "LiveEnvProblem", lambda python, found, model: None)
	else:
		task = tmp_path / "task.yaml"
		task.write_text(BOX_TASK.replace("TRIALS", "2"))
		sections["box"] = {"task": str(task), "ready_timeout_s": 60}
	if devices:
		ini = tmp_path / "lab416.ini"
		ini.write_bytes(INI.encode())
		sections["avisoft"] = {"config": str(ini), "exe": FAKE, "start_timeout_s": 10}
		sections["spikeglx"] = {"sdk": FAKE_SDK, "start_timeout_s": 20}
		state = tmp_path / "sglx.json"
		state.write_text(json.dumps({"preroll_s": 3.5})) # campy's start needn't wait for the trigger's margin
		monkeypatch.setenv("FAKE_SGLX_STATE", str(state))
	config = write_config(tmp_path / "c.yaml", {"numCams": 1, "cameraMake": "emu", "videoFolder": str(tmp_path / "rec"),
		"frameRate": 20, "recTimeInSec": 60, "preflight": "off", "liveFeedName": "x"}, **sections)
	real = session.Part.__init__

	def Part(part, name, command, *args, **kwargs):
		if name == waits_for: # [python, "-m", "luc3d_live_pose.live" or "campy.box", its options...]
			command = [sys.executable, "-c", STAND_IN.format(go=str(go), box=name == "box")] + \
				list(command[command.index("-m") + 2:])
		real(part, name, command, *args, **kwargs)
	monkeypatch.setattr(session.Part, "__init__", Part)
	monkeypatch.setattr(session, "ACQUIRE", "import os; os._exit(0)")
	monkeypatch.setattr(session, "Alert", lambda *a, **k: None)
	p = panel.Panel(str(config), browser=False)
	if devices:
		p.devices.avisoft.popen, p.devices.avisoft.close, p.devices.avisoft.dialogs = popen_fake, close_fake, \
			lambda pid, hidden=False: [] # as campy reads RECORDER's dialogs (avisoft.Dialogs, hidden ones too)
	return p, go


def record(p, go, waits_for, stop):
	"""
	The panel's start (Record, in this thread, as the panel's main thread runs it), and stop() from another once
	campy-session waits for the stand-in: what stop() returned. A stop not taken (the page told "campy-acquire isn't
	running.") lets the stand-in get ready, so the start goes on at once instead of waiting for its ready_timeout_s.
	"""
	said = []

	def Stop():
		t0 = time.monotonic()
		while time.monotonic() - t0 < 120:
			s = p.session
			part = s.parts.get(waits_for) if s is not None else None
			if part is not None and part.process is not None: # started: campy-session waits for it
				said.append(stop(s))
				break
			time.sleep(0.01)
		if said and said[0] is not None:
			go.write_text("")
	t = threading.Thread(target=Stop)
	t.start()
	p.wanted = {}
	try:
		p.Record()
	finally:
		t.join(130)
		for name in ("campy-live.stop", "campy-box.stop"): # a stand-in left running (before the fix): it ends
			folder = (p.last or {}).get("folder")
			if folder:
				open(os.path.join(folder, "logs", name), "w").close()
		if getattr(p, "ephys", None) is not None:
			p.ephys.Shutdown()
	return said


def problems(last):
	return [problem["text"] for problem in last["problems"]]


def ended_at_its_stop_file(last, waits_for):
	# The stand-in's exit code: 0 at its stop file (StoppedBeforeRecording's EndLive or EndBox)
	part = last["live"][0] if waits_for == "live" else last["parts"]["box"]
	return part["exit_code"] == 0 and part["state"] == "ended"


@pytest.mark.parametrize("waits_for, required", [("live", False), ("live", True), ("box", True)])
def test_the_pages_stop_while_campy_live_or_campy_box_starts_ends_the_start(tmp_path, home, monkeypatch, waits_for,
		required):
	# The page's Stop while campy-session waits for campy-live's models (live.required true or false) or for campy-box's
	# board: the start ends at once, with nothing recorded, and the stand-in, which never got ready, ends at its stop
	# file. Before, the page was told "campy-acquire isn't running." and the recording started
	p, go = a_panel(tmp_path, monkeypatch, waits_for, required=required)
	said = record(p, go, waits_for, lambda s: p.Stop(1, "now"))
	last = p.last
	assert said == [None], said # taken
	assert last["state"] == "stopped", problems(last)
	assert problems(last) == ["Stopped (the page's Stop) before the recording started: nothing was recorded."]
	assert "acquire" not in last["parts"] and last["recording"]["stop_asked"] == 1
	assert ended_at_its_stop_file(last, waits_for), last
	assert not os.path.exists(os.path.join(last["folder"], "logs", "campy-live.ready" if waits_for == "live" else
		"campy-box.ready")) # it was still starting: the Stop was taken while campy-session waited
	# Nothing recorded, so not copied: campy-box's logs and its stop file, which it leaves, aren't a recording
	assert post.NothingRecorded(last["folder"]) == "nothing was recorded: campy-acquire never started (Stopped (the " \
		"page's Stop) before the recording started: nothing was recorded.)"
	assert p.session is None and p.Stop(1) == "Nothing is recording."


@pytest.mark.parametrize("waits_for", ["live", "box"])
def test_the_pages_stop_while_campy_session_starts_stops_spikeglx_and_recorder(tmp_path, home, monkeypatch, waits_for):
	# With SpikeGLX and RECORDER, started before campy-live and campy-box (Devices.Before): the page's Stop is the
	# start's too (not left for campy-acquire's loop, Devices.Watch, as before: the recording then started once
	# campy-live or campy-box was ready, or its ready_timeout_s had passed). SpikeGLX's run stops and RECORDER closes
	# (Devices.After), and the devices' steps say the Stop
	p, go = a_panel(tmp_path, monkeypatch, waits_for, devices=True)
	said = record(p, go, waits_for, lambda s: p.Stop(1, "now"))
	last = p.last
	assert said == [None], said
	assert last["state"] == "stopped", problems(last)
	assert problems(last) == ["Stopped (the page's Stop) before the recording started: nothing was recorded."]
	assert "acquire" not in last["parts"] and ended_at_its_stop_file(last, waits_for), last
	assert json.loads((tmp_path / "sglx.json").read_text())["running"] is False # SpikeGLX's run stopped
	assert not p.devices.avisoft.Running()
	steps = {step["name"]: step for step in p.devices.steps}
	assert steps["SpikeGLX"]["state"] == "done" and steps["Audio"]["state"] == "done", steps
	assert steps["Audio"]["text"].startswith("RECORDER USGH closed"), steps["Audio"]
	assert steps["Stop"]["state"] == "done" and steps["Stop"]["text"] == "stopped now", steps
	assert steps["End"]["text"] == "stopped (campy's exit code 1)", steps
	assert p.devices.wanted == [] # nothing left for the next recording's loop
	# The devices' watch, on from Devices.Before (pull request 785), is halted before they stop: a Stop is no alert
	path = os.path.join(last["folder"], "alerts-devices.log")
	alerts = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()] if os.path.exists(path) else []
	assert [a for a in alerts if a.get("event") == "problem"] == [], alerts


def test_ctrl_c_while_a_required_campy_live_starts_ends_the_start_and_campy_live(tmp_path, home, monkeypatch):
	# Ctrl-C while campy-session waits for campy-live with live.required: stopped, as without it. Before, it ended as
	# campy-live failing to start ("No recording: campy-live did not start, and live.required is true."), and campy-live
	# was left running
	p, go = a_panel(tmp_path, monkeypatch, "live", required=True)
	record(p, go, "live", lambda s: s.Press(signal.SIGINT, None))
	last = p.last
	assert last["state"] == "stopped", problems(last)
	assert problems(last) == ["Stopped (Ctrl-C) before the recording started: nothing was recorded."]
	assert "acquire" not in last["parts"] and ended_at_its_stop_file(last, "live"), last


def test_a_stop_after_campy_acquire_starts_is_campy_acquires(tmp_path, home, monkeypatch):
	# StopStarting takes a Stop only before campy-acquire runs: from then, as ever, its stop file (RequestStop); with
	# video off, never (NoVideo's loop takes the page's Stop)
	config = write_config(tmp_path / "c.yaml", {"numCams": 1, "cameraMake": "emu", "videoFolder": str(tmp_path / "r"),
		"liveFeedName": "x"}, view=False)
	s = session.Session(session.Config(str(config)), lock=False)
	s.parts["acquire"] = session.Part("acquire", [sys.executable, "-c", "pass"], str(tmp_path / "a.log"))
	assert s.StopStarting(1) is False and s.stop_asked == 0 and not s.StopAsked()
	s.parts.pop("acquire")
	s.config.video = False
	assert s.StopStarting(1) is False and s.stop_asked == 0
	s.config.video = True
	assert s.StopStarting(1) is True and s.StopStarting(2) is True and s.stop_asked == 2 and s.StopAsked()


def test_the_page_shows_stop_while_campy_session_starts():
	# The page's Stop from campy-session's checks to the recording's end; "Stopping…" for a Stop asked of this recording
	# (or its start), not of the last one, whose status the page has until this one has made its folder; the Stop
	# dialog's text before the cameras record; and no failed-start alarm for a start stopped on purpose
	_, fns = page_functions("stopShown", "stopAsked", "stopText", "failedStart", "when")
	out = run_node(fns + """
const shown = ["ready","starting","checking","preparing","starting live","recording","stopping","finishing","post"].filter(stopShown);
const ended = {state: "done", folder: "f0", recording: {stop_asked: 1}};          // the last recording, stopped
const asked = [
  stopAsked({state: "checking", launcher: ended}),                                   // its Stop, before this one's folder
  stopAsked({state: "starting live", launcher: {state: "starting live", recording: {stop_asked: 1}}}),
  stopAsked({state: "starting live", launcher: {state: "starting live", recording: {stop_asked: 0}}}),
  stopAsked({state: "recording", launcher: {state: "recording", recording: {stop_asked: 2}}}),
  stopAsked({})];
const texts = [stopText("starting live", {spikeglx: {}, audio: {}}), stopText("preparing", {spikeglx: {}, audio: null}),
  stopText("checking", {audio: {}}), stopText("recording", {spikeglx: {}})];
const nothing = "nothing was recorded: campy-acquire never started (Stopped (the page's Stop) before the recording started: nothing was recorded.)";
const banner = [failedStart("ready", {folder: "f1", state: "stopped", clean: {clean: false, nothing}}),
  failedStart("ready", {folder: "f2", state: "failed", clean: {clean: false, nothing}}) !== null];
console.log(JSON.stringify({shown, asked, texts, banner}));
""")
	assert out["shown"] == ["checking", "preparing", "starting live", "recording", "stopping"]
	assert out["asked"] == [False, True, False, True, False]
	assert out["texts"] == [
		"The cameras haven't started recording: the start stops, and nothing is recorded (SpikeGLX's run and RECORDER "
		"stop too).",
		"The cameras haven't started recording: the start stops, and nothing is recorded (SpikeGLX's run stops too).",
		"The cameras haven't started recording: the start stops, and nothing is recorded (RECORDER stops too).",
		"campy stops (each camera closes its video), then SpikeGLX's run."]
	assert out["banner"] == [None, True]
