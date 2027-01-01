"""
A calibration whose board was shown too little (campy/boardcoverage.py's verdict) is used, but never without a word: its
summary keeps the verdict, and the panel's page (a banner, and a box at every start), the camera window, campy-session and
the recording's own record all say it from there. calibrat3's own error can't: such calibrations read as small as good ones.

The owner, 29 December 2026: "make sure the yellow warning can't be missed". Until then an old calibration's yellow line was the
model, and three recordings had been tracked below it with cameras that had moved.
"""

import datetime, functools, json, os

import numpy as np
import pytest

from campy import boardcoverage, calibrate, calibrationstore, endsummary, manifest, panel, post, session
from test_calibrate_refused import All, Log, Made, Recorded, calibrat3 # noqa: F401 (calibrat3: a fixture)
from test_panel import home, page_functions, run_node # noqa: F401 (home: a fixture)

NAMES = ["Camera0", "Camera1", "Camera2"]
BOARD = {"board_x": 14, "board_y": 9, "square_length": 20.0, "marker_length": 15.0, "marker_bits": 5, "dict_size": 1000}
TITLE = "3D may be wrong: this calibration saw too little of the board"


def Report(folder, views=30, pairs=20, lost=None, partial=None, done=True):
	"""
	calibration_coverage.json as campy-live-view writes it (Watcher.Write, from Coverage.Judge) for 3 cameras: Camera2 with
	that many views, sharing that many with each other camera, and lost: which camera lost frames.
	"""
	coverage = boardcoverage.Coverage(NAMES, [(1024, 1280)] * 3, BOARD)
	coverage.looked, coverage.seen[:] = 60, [60] * 3
	coverage.views[:] = [30, 30, views]
	coverage.cells[:] = 9
	coverage.Lean = lambda c: (35.0, 1.8)
	coverage.pairs[:] = 20
	coverage.pairs[2, :2] = coverage.pairs[:2, 2] = pairs
	if lost is not None:
		coverage.lost[lost] = (1, 12.0)
	watcher = boardcoverage.Watcher(["a", "b", "c"], BOARD, str(folder))
	watcher.coverage, watcher.partial = coverage, partial
	watcher.Write(last=done)
	report = boardcoverage.ReadReport(folder)
	assert report is not None
	return report


def test_what_was_too_little_is_kept_a_lost_frame_or_not(tmp_path):
	assert Report(tmp_path)["short"] == {"cameras": [], "links": []}
	assert Report(tmp_path, views=12)["short"] == {"cameras": ["Camera2: 12 of 20 views."], "links": []}
	short = Report(tmp_path, pairs=3)["short"]
	assert short["cameras"] == [] and len(short["links"]) == 1 and "(3 of 10 views)" in short["links"][0]
	lost = Report(tmp_path, views=12, pairs=3, lost=0)
	assert lost["again"] and lost["missing"][0].startswith("Camera0 lost a frame") # what the window says is as before
	assert lost["short"]["cameras"] == ["Camera2: 12 of 20 views."] and len(lost["short"]["links"]) == 1


@pytest.mark.parametrize("given, enough, items", [
	({}, True, None),
	({"views": 12}, False, ["Camera2: 12 of 20 views."]),
	# Too little in the part it counted: what it didn't count can't be told
	({"views": 12, "partial": "it was opened 30 s into the recording"}, None, ["Camera2: 12 of 20 views.",
		"The camera window counted only a part of that recording (it was opened 30 s into the recording)."]),
	({"partial": "it was opened 30 s into the recording"}, True, None), # enough was seen in the part it counted
	({"views": 12, "done": False}, None, ["Camera2: 12 of 20 views.",
		"The camera window was ended before it had counted all of that recording."]),
	# A lost frame is mended by campy-match before calibrat3 runs: what matters is what the board was shown
	({"lost": 0}, True, None),
	({"lost": 0, "views": 12}, False, ["Camera2: 12 of 20 views."]),
	({"lost": 0, "pairs": 3}, None, ["Camera0 lost a frame, and from there on the views that the cameras share can't be counted."]),
])
def test_the_calibrations_own_summary_says_whether_the_board_was_shown_enough(tmp_path, given, enough, items):
	Report(tmp_path, **given)
	covered = calibrate.Covered(tmp_path)
	assert covered["measured"] and covered["enough"] is enough
	doubt = calibrate.Doubt({"id": "a1", "made": "2026-12-29T17:03:00-05:00", "coverage": covered}, "there")
	if items is None:
		assert doubt is None
		return
	assert doubt["items"] + [doubt["why"]] * bool(doubt["why"]) == items and doubt["id"] == "a1" and doubt["about"] == "made 29 Dec 5:03 PM" and doubt["path"] == "there"
	assert doubt["title"] == (TITLE if enough is False else "3D may be wrong: whether this calibration saw enough of the board can't be told")
	assert doubt["says"] == doubt["title"] + ". " + " ".join(items)


def test_a_pair_that_shares_too_little_is_said_with_what_to_do(tmp_path):
	Report(tmp_path, pairs=3)
	[item] = calibrate.Doubt({"made": "x", "coverage": calibrate.Covered(tmp_path)})["items"]
	assert item.startswith("Camera2 shares too few views with any other camera: move the board where Camera2 and Camera0 both see it (3 of 10")


def test_two_parts_of_the_cameras_joined_by_a_single_pair_bring_up_the_box(tmp_path):
	# Every two cameras share 20 views in Report; here Camera1 and Camera2 share 3, so each hangs on Camera0 alone
	report = Report(tmp_path)
	assert report["short"] == {"cameras": [], "links": []}
	Report(tmp_path, pairs=[20, 3])
	doubt = calibrate.Doubt({"id": "a1", "made": "x", "coverage": calibrate.Covered(tmp_path)})
	assert doubt["title"] == TITLE and doubt["items"] == ["Camera1 shares enough views with Camera0 only: move the board where Camera1 and "
		"Camera2 both see it too (3 of 10 views)."]


def test_no_camera_window_and_an_older_campys_calibration_are_no_doubt(tmp_path):
	assert calibrate.Covered(tmp_path) == {"measured": False, "enough": None, "short": [], "why": None}
	assert calibrate.Doubt({"made": "x", "coverage": calibrate.Covered(tmp_path)}) is None
	assert calibrate.Doubt({"made": "x"}) is None and calibrate.Doubt(None) is None and calibrate.DoubtOf(tmp_path / "none.toml") is None


def test_the_calibrate_step_keeps_it_and_says_it(tmp_path, calibrat3): # noqa: F811
	folder = Recorded(tmp_path / "rec", {"Camera0": All(40), "Camera1": All(40), "Camera2": All(40)})
	Report(folder, views=12)
	state, text = post.StepCalibrate(folder, {"calibrate": {"calibrat3": calibrat3.folder}}, Log())
	assert state == "done" and "worst " in text and text.endswith(TITLE + ". Camera2: 12 of 20 views. Record the calibration again")
	summary = calibrate.ReadSummary(folder)
	assert summary["ok"] and summary["coverage"] == {"measured": True, "enough": False, "short": ["Camera2: 12 of 20 views."], "why": None}
	assert calibrate.DoubtOf(os.path.join(folder, "calibration.toml"))["id"] == summary["id"]
	Report(folder)
	state, text = post.StepCalibrate(folder, {"calibrate": {"calibrat3": calibrat3.folder}}, Log())
	assert state == "done" and "3D may be wrong" not in text and calibrate.DoubtOf(os.path.join(folder, "calibration.toml")) is None


def test_the_copy_in_the_shared_folder_keeps_it_too(tmp_path, calibrat3, monkeypatch): # noqa: F811
	# post: store_calibrations: (campy/calibrationstore.py): whoever takes the calibration from there can see it
	folder = Recorded(tmp_path / "2026-12-29_09-00-00_calibration", {"Camera0": All(40), "Camera1": All(40), "Camera2": All(40)})
	Report(folder, views=12)
	# Until the copy ends, not the step's own 10 s (tests/test_calibrationstore.py's ENDS_S says why)
	monkeypatch.setattr(calibrationstore, "Keep", functools.partial(calibrationstore.Keep, wait_s=120))
	(tmp_path / "shared").mkdir() # (one that isn't there is a share that is away: the store waits for it)
	state, _ = post.StepCalibrate(folder, {"calibrate": {"calibrat3": calibrat3.folder}, "store_calibrations": {"to":
		str(tmp_path / "shared"), "rig": "Rig 1"}}, Log())
	[stored] = [os.path.join(at, name) for at, _, names in os.walk(tmp_path / "shared") for name in names if name ==
		"calibration.toml"]
	assert state == "done" and calibrate.DoubtOf(stored)["items"] == ["Camera2: 12 of 20 views."]


NOON = datetime.datetime.fromisoformat("2026-12-29T12:00:00-05:00") # when these tests are, three hours after the calibration
SHORT = {"measured": True, "enough": False, "short": ["Camera1: 12 of 20 views."], "why": None}


@pytest.fixture
def rig(tmp_path, home, monkeypatch): # noqa: F811
	"""A panel with live tracking from a folder of calibrations, the newest of which saw too little of the board."""
	from test_session import write_config
	root = tmp_path / "calibrations"
	Made(root, "2026-12-28_09-00-00_calibration", "2026-12-28T21:01:00-05:00", id="good") # (over a day old, it would be a doubt too)
	Made(root, "2026-12-29_09-00-00_calibration", "2026-12-29T09:01:00-05:00", id="thin", coverage=SHORT)
	config = write_config(tmp_path / "c.yaml", {"numCams": 2, "frameRate": 60, "videoFolder": str(tmp_path / "data"),
		"recTimeInSec": 60}, live={"model": "none", "python": "python", "calibration": str(root)})
	monkeypatch.setattr(calibrate, "Now", lambda: NOON)
	monkeypatch.setattr(session, "CheckLiveEnv", lambda *a: {})
	monkeypatch.setattr(session, "LiveEnvProblem", lambda *a: None)
	monkeypatch.setattr(panel.Panel, "Free", lambda self, folder=None: 500e9)
	return panel.Panel(str(config), browser=False), root


def test_every_start_needs_a_persons_yes_to_that_calibration(rig):
	p, root = rig
	assert not any(c[0] == "block" for c in p.checks), p.checks
	assert [c[0] for c in p.checks if c[1].startswith("3D calibration")] == ["warn"]
	said = p.Start({})
	assert said.startswith("Not started. " + TITLE + ". Camera1: 12 of 20 views.") and p.wanted is None
	assert p.Start({"calibration_ok": "good"}) == said and p.Start({"calibration_ok": True}) == said and p.wanted is None
	assert p.Start({"calibration_ok": "thin"}) is None and p.wanted is not None
	p.wanted = None
	assert p.Start({}) == said # the next start asks again: another person may be at the page


def test_the_page_is_told_until_a_good_calibration_takes_its_place(rig):
	p, root = rig
	doubt = p.Status()["calibration_doubt"]
	assert doubt["id"] == "thin" and doubt["title"] == TITLE and doubt["items"] == ["Camera1: 12 of 20 views."]
	assert p.Start({"calibration_ok": "thin"}) is None
	Made(root, "2026-12-29_10-00-00_calibration", "2026-12-29T10:01:00-05:00", id="new", coverage=dict(SHORT, enough=True, short=[]))
	p.checks = p.Checks()
	assert p.Status()["calibration_doubt"]["id"] == "thin" # while it records: the one it is tracked with
	p.wanted = None
	assert p.Status()["calibration_doubt"] is None and p.Start({}) is None


def test_a_start_without_live_tracking_doesnt_ask(rig):
	p, root = rig
	assert p.SetSwitch("live", False) is None
	assert p.Status()["calibration_doubt"] is None and p.Start({}) is None


def test_the_calibrations_own_panel_says_it_once_it_is_made(rig, tmp_path):
	p, root = rig
	p.SetSwitch("live", False)
	folder = str(root / "2026-12-29_09-00-00_calibration")
	assert p.CalibrationDoubt(folder, {"calibrationRecording": True})["id"] == "thin"
	assert p.CalibrationDoubt(folder, {"calibrationRecording": False}) is None
	assert p.CalibrationDoubt(str(root / "2026-12-28_09-00-00_calibration"), {"calibrationRecording": True}) is None


def test_campy_session_says_it_before_anything_starts(rig, capsys):
	_, root = rig
	path = session.LiveCalibration(str(root))
	assert path == str(root / "2026-12-29_09-00-00_calibration" / "calibration.toml")
	said = capsys.readouterr().out
	assert "WARNING: " + TITLE in said and "Camera1: 12 of 20 views." in said and "Record the calibration again" in said
	assert session.LiveCalibration(path) == path and "WARNING: " + TITLE in capsys.readouterr().out # named by its file
	session.LiveCalibration(str(root / "2026-12-28_09-00-00_calibration" / "calibration.toml"))
	assert "WARNING" not in capsys.readouterr().out


def test_the_recordings_own_record_keeps_it(rig, tmp_path):
	from campy import live
	_, root = rig
	folder = tmp_path / "recording"
	folder.mkdir()
	(folder / "session.json").write_text("{}")
	args = live.Parser().parse_args(["--cameras", "2", "--calibration", str(root / "2026-12-29_09-00-00_calibration" / "calibration.toml")])
	writer = live.SessionFile.__new__(live.SessionFile)
	writer.recording, writer.extra = str(folder), {}
	facts = type("Facts", (), {"Get": lambda self: {"models": {}, "campy": {}, "host": {}}})()
	writer.Run(args, facts, str(folder / "campy-live"), [], ["Camera0", "Camera1"])
	kept = json.loads((folder / manifest.LIVE_FILE).read_text())["calibration"]["doubt"]
	assert kept["id"] == "thin" and kept["items"] == ["Camera1: 12 of 20 views."]
	lines = [line for line in endsummary.Summary(str(folder))["lines"] if "Tracked with a calibration" in line["text"]]
	assert lines == [{"level": "warn", "text": "Tracked with a calibration made 29 Dec 9:01 AM. " + TITLE + ". Camera1: 12 of 20 views."}]


def test_the_camera_window_has_a_yellow_box_over_its_panel(rig):
	from campy import liveview
	_, root = rig
	viewer = liveview.Viewer.__new__(liveview.Viewer)
	viewer.ended, viewer.doubt = False, None
	canvas = np.zeros((400, 420, 3), np.uint8)
	assert viewer.DoubtBox(canvas) == 0 and not canvas.any()
	viewer.doubt = calibrate.DoubtOf(root / "2026-12-29_09-00-00_calibration" / "calibration.toml")
	height = viewer.DoubtBox(canvas)
	assert 60 < height < 200 and (canvas[2, 20:400] == liveview.DOUBT).all() and not canvas[height:].any()
	viewer.doubt = dict(viewer.doubt, items=["Camera{}: 12 of 20 views.".format(i) for i in range(8)])
	assert viewer.DoubtBox(np.zeros((400, 420, 3), np.uint8)) < 260 # eight cameras: the first four, and "4 more"


def test_the_page_asks_in_a_box_at_start_and_keeps_a_banner():
	from campy import panelpage
	page = panelpage.PAGE
	assert 'id="doubt" class="card doubt" role="alert"' in page and 'role="alertdialog"' in page
	assert "if(D && D.asks) return askDoubt(start, D);" in page
	yes, no = page.index('$("doubtyes").onclick'), page.index('$("doubtno").onclick')
	buttons = page[no:page.index("\n", yes)]
	how = next(line for line in page.splitlines() if line.startswith("const DOUBT_HOW = "))
	_, fns = page_functions("esc", "startNext", "doubtBody", "doubtMoved", "doubtFile", "askDoubt", "doubtBanner", "renderDoubt")
	out = run_node("""
const els = {}; let focused = null, last = {}; const sent = [], leds = [];
const $ = id => els[id] = els[id] || {id, hidden: true, focus(){ focused = id; }};
function startWith(s){ sent.push(s); } function askLeds(s){ leds.push(s); } let doubtStart = null, doubtShown = null;
""" + how + "\n" + fns + "\n" + buttons + """
const D = {id: "thin", title: "3D <may> be wrong", about: "made 29 Dec 9:01 AM", items: ["Camera1: <12> of 20 views."], why: "It <was> closed."};
askDoubt({notes: "a"}, D); const asked = [$("doubtdlg").hidden, focused, $("doubttitle").textContent, $("doubttext").innerHTML];
$("doubtno").onclick(); const refused = [$("doubtdlg").hidden, sent.length, $("starterr").innerHTML];
askDoubt({notes: "a"}, D); $("doubtyes").onclick(); $("doubtyes").onclick(); // (a second click starts nothing more)
last = {led_power: {}}; askDoubt({notes: "b"}, D); $("doubtyes").onclick();
const banner = ["ready", "recording"].map(st => { renderDoubt(D, st); return [$("doubt").hidden, $("doubt").innerHTML]; });
renderDoubt(null, "ready");
console.log(JSON.stringify({asked, refused, sent, leds, banner, gone: $("doubt").hidden}));
""")
	hidden, focused, title, text = out["asked"]
	assert not hidden and focused == "doubtno" and title == "3D <may> be wrong" # Enter alone starts nothing
	assert "made 29 Dec 9:01 AM" in text and "<li>Camera1: &lt;12&gt; of 20 views.</li>" in text and "<p>It &lt;was&gt; closed.</p>" in text and "can look small all the same" in text
	assert "pick <b>Calibration recording</b>" in text and "the videos are saved as always" in text
	assert out["refused"][:2] == [True, 0] and out["refused"][2].startswith("Not started. To record the calibration again: Under <b>Experiment</b>, pick")
	assert out["sent"] == [{"notes": "a", "calibration_ok": "thin"}] and out["leds"] == [{"notes": "b", "calibration_ok": "thin"}]
	(ready, html), (recording, during) = out["banner"]
	assert not ready and not recording and "3D &lt;may&gt; be wrong" in html and "Record it again" in html and "Record it again" not in during
	assert out["gone"]
