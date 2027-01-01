"""
A red team's breaks of the promises about a calibration whose board was shown too little (tests/test_calibration_doubt.py;
docs/calibration.md, "When the board was shown too little"). Each test failed on 7103d6b6, the code it was written against.
"""

import json, os, re

import numpy as np
import pytest

from campy import boardcoverage, calibrate, live, manifest, panel, post, session
from test_boardcoverage import Fed, Pulses, detector, picture, tour # noqa: F401 (fixtures)
from test_calibrate_refused import All, Log, Made, Recorded, calibrat3 # noqa: F401 (calibrat3: a fixture)
from test_calibration_doubt import NOON, SHORT, TITLE, Report, rig # noqa: F401 (rig: a fixture)
from test_livefeed import name, rings # noqa: F401 (rings: a fixture)
from test_liveviewqt import qt, window # noqa: F401 (fixtures)
from test_panel import home, page_functions, run_node # noqa: F401 (home: a fixture)


# ------------------------------------------------------------------ 3: no false alarm

def test_recording_the_calibration_again_is_not_held_up_by_the_box(tmp_path, home, monkeypatch): # noqa: F811
	# The Calibration experiment's own panel (no live tracking), after a calibration from too little of the board. The person
	# does what the banner says and presses Start to record it again: no live tracking would use the old one
	from test_session import write_config
	folder = Made(tmp_path / "calibrations", "2026-12-29_09-00-00_calibration", "2026-12-29T09:01:00-05:00", id="thin", coverage=SHORT)
	os.makedirs(os.path.join(session.CampyFolder(), "status"), exist_ok=True)
	with open(os.path.join(session.CampyFolder(), "status", "launcher.json"), "w") as f: # as campy-session left it
		json.dump({"state": "done", "folder": str(folder), "calibrationRecording": True, "parts": {"acquire": {"state": "ended"}}}, f)
	config = write_config(tmp_path / "c.yaml", {"numCams": 2, "frameRate": 10, "videoFolder": str(tmp_path / "calibrations"),
		"videoFilename": "calibration.mp4", "recTimeInSec": 60})
	monkeypatch.setattr(panel.Panel, "Free", lambda self, folder=None: 500e9)
	monkeypatch.setattr(calibrate, "Now", lambda: NOON) # (over a day old, it would be a doubt too)
	p = panel.Panel(str(config), browser=False)
	status = p.Status()
	assert p.Live() is None and status["calibration_doubt"]["id"] == "thin" # the banner: right
	script, fns = page_functions("startNext", "doubtBody", "doubtMoved", "doubtFile", "askDoubt", "esc")
	start = script[script.index('$("start").onclick'):]
	start = start[:start.index("startNext(start); };") + len("startNext(start); };")]
	out = run_node("""
const els = {}; const $ = id => els[id] = els[id] || {id, hidden: true, value: "", focus(){}}; const sent = [];
function startWith(s){ sent.push(s); } function askLeds(s){ sent.push(s); } let doubtStart = null; const confirm = () => true;
const last = """ + json.dumps({k: status[k] for k in ("checks", "calibration_doubt", "led_power", "state")}) + ";\n" + fns + "\n" + start + """
$("start").onclick(); console.log(JSON.stringify({sent: sent.length, asked: !$("doubtdlg").hidden, text: $("doubttext").innerHTML || ""}));
""")
	assert out["sent"] == 1 and not out["asked"], "recording the calibration again is held up by: " + re.sub("<[^>]+>", " ", out["text"])[:90]
	assert p.Start({}) is None # (the panel itself takes it)


def test_enough_stays_enough_when_the_window_is_opened_again_after_a_lost_frame(rings, tour, tmp_path): # noqa: F811
	# The first window saw all of the board, then Camera1 lost a frame. Someone closed it and pressed "Open the viewer again"
	first, enough = Fed(rings, tour, tmp_path, lambda c: Pulses(200, [180] if c else ()))
	assert enough[60] and first["again"] and first["short"] == {"cameras": [], "links": []}
	assert calibrate.Doubt({"id": "a", "made": "x", "coverage": calibrate.Covered(tmp_path)}) is None
	Fed(rings, tour, tmp_path, lambda c: [(n + 200, p + 200, late) for n, p, late in Pulses(12)])
	doubt = calibrate.Doubt({"id": "a", "made": "x", "coverage": calibrate.Covered(tmp_path)})
	assert doubt is None, "the board had been shown enough, yet: " + doubt["says"]


# ------------------------------------------------------------------ the camera window

def test_qts_window_shows_the_doubt_too(qt, window, tmp_path): # noqa: F811
	# Qt's window is the one people see (--gui auto, wherever PyQt5 is installed, as on every rig); it has a panel of its own
	from campy import liveview
	folder = Made(tmp_path / "calibrations", "2026-12-29_09-00-00_calibration", "2026-12-29T09:01:00-05:00", id="thin", coverage=SHORT)
	win, viewer = window.win, window.viewer
	kept = viewer.calibration, viewer.scene
	viewer.Describe(dict(viewer.description, calibration=str(folder / "calibration.toml"), started=NOON.isoformat()))
	viewer.calibration, viewer.scene = kept
	assert viewer.doubt["id"] == "thin"
	window.Result(9)
	win.Say(viewer.last[1])
	qt.app.processEvents()
	said = " ".join(label.text() for label in win.findChildren(qt.QtWidgets.QLabel) if not label.isHidden())
	said += " ".join(str(item) for item in viewer.words.Items())
	yellow = (np.abs(win.picture.image.astype(int) - liveview.DOUBT).max(axis=2) < 12).sum()
	assert "3D may be wrong" in said or yellow > 2000, "nothing in Qt's window says the calibration saw too little of the board"


@pytest.mark.parametrize("size", [(1800, 960), (1400, 800), (1100, 600)])
def test_an_opencv_window_with_the_audio_shown_survives_the_box(tmp_path, size):
	from campy import liveview
	viewer = liveview.Viewer(liveview.ParseArgs(["--no-window", "--cameras", "4", "--name", name(), "--audio", "--size", "{}x{}".format(*size),
		"--audio-folder", str(tmp_path)]))
	try:
		items = ["Camera{}: 12 of 20 views; the board has been in 31% of its picture (needs 50%; not yet bottom right); the board "
			"has leaned at most 11 degrees (needs 25).".format(c) for c in range(4)]
		viewer.scene = object() # with 3D: its buttons, and its cell
		layout = liveview.Layout(5, (1024, 1280), size=size, panel_lines=22)
		viewer.audio.Look()
		assert viewer.audio.Picture() is not None
		canvas = np.zeros(layout.size + (3,), np.uint8)
		viewer.Panel(canvas, layout, [], None) # without the box: fine
		viewer.doubt = {"title": TITLE, "items": items}
		viewer.Panel(canvas, layout, [], None)
	finally:
		viewer.Close()


# ------------------------------------------------------------------ 1, 7: a yes to that very calibration

def test_a_calibration_made_between_the_yes_and_the_recording_is_not_used_unasked(rig, monkeypatch): # noqa: F811
	# Start asked about "thin", and the yes was to it. While the recording is set up (campy-live's environment is looked at
	# once more, some seconds), another one is put into the calibrations' folder: made again by hand, or copied there
	p, root = rig
	assert p.Start({"calibration_ok": "thin"}) is None
	used = []
	def Env(*a):
		if not (root / "2026-12-29_10-00-00_calibration").exists():
			Made(root, "2026-12-29_10-00-00_calibration", "2026-12-29T10:01:00-05:00", id="thinner", coverage=dict(SHORT,
				short=["Camera0 has not seen the board at all."]))
		return {}
	monkeypatch.setattr(session, "CheckLiveEnv", Env)
	monkeypatch.setattr(session, "LivePython", lambda live: ("python", "here"))
	def Folder(self): # as far as this test goes: the calibration is chosen, and the recording would begin
		used.append((calibrate.DoubtOf(self.live_calibration) or {}).get("id"))
		used.append((p.Status()["calibration_doubt"] or {}).get("id"))
		raise session.SessionError("far enough")
	monkeypatch.setattr(session.Session, "MakeFolder", Folder)
	p.Record()
	assert used in ([], ["thin", "thin"]), "the yes was to thin; the recording uses {}, and the banner is about {}".format(*used)


# ------------------------------------------------------------------ 2: the banner while recording

def test_the_banner_is_never_about_another_calibration_than_the_recordings(rig, monkeypatch): # noqa: F811
	# A recording started with a good calibration; a poorer one is made meanwhile (by hand, of another recording), and
	# something looks at the checks again: the page's Pause Windows Update button
	from campy import winsetup
	p, root = rig
	Made(root, "2026-12-29_10-00-00_calibration", "2026-12-29T10:01:00-05:00", id="best", coverage=dict(SHORT, enough=True, short=[]))
	assert p.Start({}) is None and p.Status()["calibration_doubt"] is None
	Made(root, "2026-12-29_11-00-00_calibration", "2026-12-29T11:01:00-05:00", id="later", coverage=SHORT)
	monkeypatch.setattr(winsetup, "PauseUpdates", lambda days: (True, "paused"))
	assert p.PauseUpdates() is None
	doubt = p.Status()["calibration_doubt"]
	assert doubt is None, "the recording is tracked with 'best', and the banner says {}: {}".format(doubt["id"], doubt["says"])


# ------------------------------------------------------------------ 4, 6: files that are damaged

@pytest.mark.parametrize("damage", [lambda b: b[:len(b) // 2], lambda b: b"\0" * len(b), lambda b: b""], ids=["cut", "zeros", "empty"])
def test_a_damaged_coverage_file_is_not_taken_for_no_camera_window(tmp_path, calibrat3, damage): # noqa: F811
	# The computer lost power as the recording ended; the calibration is then made by hand (campy-session post, as campy says)
	folder = Recorded(tmp_path / "rec", {"Camera0": All(40), "Camera1": All(40), "Camera2": All(40)})
	Report(folder, views=12)
	path = os.path.join(folder, boardcoverage.FILE)
	with open(path, "rb") as f:
		whole = f.read()
	with open(path, "wb") as f:
		f.write(damage(whole))
	state, text = post.StepCalibrate(folder, {"calibrate": {"calibrat3": calibrat3.folder}}, Log())
	assert state == "done"
	assert "3D may be wrong" in text, "the window counted too little, its file can't be read, and nothing says so"
	assert calibrate.DoubtOf(os.path.join(folder, "calibration.toml")) is not None


def test_a_damaged_summary_beside_a_calibration_named_by_its_file_is_not_silence(rig, tmp_path, capsys): # noqa: F811
	from test_session import write_config
	_, root = rig
	path = root / "2026-12-29_09-00-00_calibration" / "calibration.toml"
	summary = path.parent / calibrate.SUMMARY
	summary.write_bytes(summary.read_bytes()[:200])
	config = write_config(tmp_path / "file.yaml", {"numCams": 2, "frameRate": 60, "videoFolder": str(tmp_path / "data"),
		"recTimeInSec": 60}, live={"model": "none", "python": "python", "calibration": str(path)})
	p = panel.Panel(str(config), browser=False)
	level, text = [c for c in p.checks if c[1].startswith("3D calibration")][0][:2]
	asked = p.Start({})
	capsys.readouterr()
	session.LiveCalibration(str(path))
	said = capsys.readouterr().out
	assert asked or level != "ok" or "WARNING" in said, "used without a word: " + text


@pytest.mark.parametrize("where", ["panel", "session", "viewer", "record"])
def test_a_summary_edited_by_hand_stops_nothing(rig, tmp_path, where, capsys): # noqa: F811
	p, root = rig
	path = root / "2026-12-29_09-00-00_calibration" / "calibration.toml"
	summary = json.loads((path.parent / calibrate.SUMMARY).read_text())
	summary["coverage"]["short"] = 1 # one camera, someone noted
	(path.parent / calibrate.SUMMARY).write_text(json.dumps(summary))
	if where == "panel":
		p.Checks()
	elif where == "session":
		session.LiveCalibration(str(root))
	elif where == "viewer":
		from campy import liveview
		viewer = liveview.Viewer(liveview.ParseArgs(["--no-window", "--cameras", "2", "--name", name()]))
		try:
			viewer.Describe({"calibration": str(path)})
		finally:
			viewer.Close()
	else:
		folder = tmp_path / "recording"
		folder.mkdir()
		(folder / "session.json").write_text("{}")
		args = live.Parser().parse_args(["--cameras", "2", "--calibration", str(path)])
		writer = live.SessionFile.__new__(live.SessionFile)
		writer.recording, writer.extra = str(folder), {}
		facts = type("Facts", (), {"Get": lambda self: {"models": {}, "campy": {}, "host": {}}})()
		writer.Run(args, facts, str(folder / "campy-live"), [], ["Camera0", "Camera1"])
		text = (folder / manifest.LIVE_FILE).read_text()
		assert text and json.loads(text)["calibration"], "the recording's own record is empty: " + capsys.readouterr().out


def test_how_it_went_says_it_when_the_first_campy_live_left_half_a_file(rig, tmp_path): # noqa: F811
	# campy-live died as it started, its file made and nothing in it yet; the one campy-session started in its place tracked
	# the recording, and wrote campy-live-session_2.json (manifest.LiveSession.Place)
	from campy import endsummary
	_, root = rig
	folder = tmp_path / "recording"
	folder.mkdir()
	(folder / "session.json").write_text("{}")
	assert manifest.LiveSession.Place(str(folder), "x").endswith(manifest.LIVE_FILE)
	args = live.Parser().parse_args(["--cameras", "2", "--calibration", str(root / "2026-12-29_09-00-00_calibration" / "calibration.toml")])
	writer = live.SessionFile.__new__(live.SessionFile)
	writer.recording, writer.extra = str(folder), {}
	facts = type("Facts", (), {"Get": lambda self: {"models": {}, "campy": {}, "host": {}}})()
	writer.Run(args, facts, str(folder / "campy-live"), [], ["Camera0", "Camera1"])
	assert json.loads((folder / "campy-live-session_2.json").read_text())["calibration"]["doubt"]["id"] == "thin"
	lines = [line["text"] for line in endsummary.Summary(str(folder))["lines"]]
	assert any("Tracked with a calibration" in text for text in lines), lines


# ------------------------------------------------------------------ 4: the wording

def test_a_camera_out_of_step_is_not_said_to_have_lost_a_frame(tmp_path):
	coverage = boardcoverage.Coverage(["Camera0", "Camera1"], [(1024, 1280)] * 2, dict(calibrate.DEFAULT_BOARD))
	coverage.looked, coverage.seen[:], coverage.views[:], coverage.cells[:], coverage.pairs[:] = 60, [60] * 2, [30] * 2, 9, 3
	coverage.Lean = lambda c: (35.0, 1.8)
	coverage.adrift[1] = 5.0
	watcher = boardcoverage.Watcher(["a", "b"], coverage.board, str(tmp_path))
	watcher.coverage = coverage
	watcher.Write(last=True)
	assert "lost a frame" not in calibrate.Covered(tmp_path)["why"]
