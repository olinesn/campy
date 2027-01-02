"""
campy/calibrationstore.py: every calibration stored in one shared folder too (post: store_calibrations:), whole or not at all,
never over another, never one that isn't good enough, and never holding anything up while the share is away.

The calibrations are made by campy's own calibrate.Calibrate (so calibration_summary.json is its real writer's), with a
stand-in for calibrat3's page, which needs Chrome. The shared folder is a temporary one, the clock a number.
"""

import functools
import json
import os
import re
import shutil
import stat
import sys
import threading
import types

import numpy as np
import pytest

from campy import calibrate, calibrationstore as store, copycheck, panel, post, session

T0 = 1798570000.0 # some time in December 2026
CAMERAS = ("Camera0", "Camera1")
AGAIN = ["board.toml", "calibration.toml", "calibration_summary.json", "stored.json"] # another of a recording that is there
FOUR = sorted(AGAIN + ["recording"])
NOTE = ["REFUSED.txt", "calibration_summary.json", "recording", "stored.json"] # a refused one's: no calibration in it
# A copy is waited for until it ends, which is at once here. This is only when a test gives up on one that never does: a busy
# CI runner took over 1.5 s for one, at the low priority they are copied with (Windows, 30 December 2026)
ENDS_S = 120
POSIX = pytest.mark.skipif(sys.platform == "win32", reason="permission bits")


class Clock:
	def __init__(self, t=T0):
		self.t = t

	def __call__(self):
		return self.t


class Page:
	"""calibrat3's page, as far as campy/calibrate.py drives it (through Playwright)."""

	def __init__(self, stand):
		self.stand = stand

	def on(self, *a):
		pass

	goto = fill = dispatch_event = click = set_input_files = wait_for_selector = lambda self, *a, **k: None

	def evaluate(self, js):
		n = len(CAMERAS)
		if "errorMsg" in js or "__campyBefore = " in js:
			return None
		if "s.totalFrames, fps" in js:
			return {"views": list(CAMERAS), "frames": 40, "fps": 20, "board": {}}
		if "detections.summary(" in js:
			return {"perView": [40] * n}
		if "rmsError" in js:
			return [{"rms": 0.5, "used": 40}] * n
		if "extrinsics.map" in js:
			return [None] * (n - 1) + [self.stand.fails]
		if js.endswith("overall.median"):
			return 0.26
		if js.endswith("reproj.summary"):
			return {"perView": [{"median": 0.08, "p95": 0.3}] * (n - 1) + [{"median": self.stand.px, "p95": 0.3}], "overall": {
				"median": 0.08, "p95": 0.3}}
		if "buildToml" in js:
			return "# {}\n".format(self.stand.toml) + "".join('[cam_{}]\nname = "{}"\n'.format(i, c) for i, c in
				enumerate(CAMERAS))
		return ["done"] if "#logBody" in js else True


@pytest.fixture
def calibrat3(tmp_path, monkeypatch):
	"""A checkout and its page's stand-in. .toml: a word in the calibration it exports; .fails: why its last camera isn't placed;
	.px: that camera's error."""
	checkout = tmp_path / "calibrat3"
	checkout.mkdir()
	(checkout / "index.html").write_text("<html></html>")
	stand = types.SimpleNamespace(folder=str(checkout), toml="first", fails=None, px=0.09)

	class Playwright:
		def __enter__(self):
			browser = types.SimpleNamespace(new_page=lambda **k: Page(stand), close=lambda: None)
			return types.SimpleNamespace(chromium=types.SimpleNamespace(launch=lambda **k: browser))

		def __exit__(self, *a):
			return False
	api = types.ModuleType("playwright.sync_api")
	api.sync_playwright = Playwright
	monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
	monkeypatch.setitem(sys.modules, "playwright.sync_api", api)
	nothing = types.SimpleNamespace(shutdown=lambda: None, server_close=lambda: None) # half a second to stop, each time
	monkeypatch.setattr(calibrate, "Server", lambda root: (nothing, "http://127.0.0.1:0"))
	# What campy itself gives up after, too: the step's 10 s, and the panel's look
	monkeypatch.setattr(store, "Keep", functools.partial(store.Keep, wait_s=ENDS_S))
	monkeypatch.setattr(store, "LOOK_S", ENDS_S)
	return stand


@pytest.fixture
def share(tmp_path):
	folder = tmp_path / "share" / "calibrations"
	folder.mkdir(parents=True)
	return folder


@pytest.fixture
def connected(monkeypatch):
	"""The shared folder is a connected share's: these tests' are on this computer's own disk, where a first refusal waits."""
	monkeypatch.setattr(store, "OwnDisk", lambda to: False)


def Recorded(tmp_path, name="2026-12-29_14-30-05_calibration", host="rig-a", seed=0, where="data"):
	"""A calibration recording's folder, its videos empty (calibrat3's stand-in doesn't look at them)."""
	folder = tmp_path / where / name
	for i, camera in enumerate(CAMERAS):
		(folder / camera / "calibration_images").mkdir(parents=True)
		(folder / camera / "calibration_images" / "calibration.mp4").write_bytes(b"a video")
		np.save(folder / camera / "frametimes.npy", np.arange(40) + 100 * seed + i)
	(folder / "session.json").write_text(json.dumps({"schema": 1, "written": {"start": "2026-12-29T14:30:05-05:00"},
		"host": {"name": host}}))
	return str(folder)


def Make(folder, calibrat3, setting, now=None, wait_s=ENDS_S):
	"""The calibration, by campy's real writer, then into the shared folder: what campy says of it there."""
	summary = calibrate.Calibrate(folder, calibrat3.folder, say=lambda text: None, force=True)
	said = []
	text = store.Keep(folder, summary, str(setting) if isinstance(setting, os.PathLike) else setting, said.append, wait_s=wait_s,
		now=now or Clock())
	assert [s.lower() for s in said] == ([text.lower()] if text else [])
	return text


def Names(folder):
	return sorted(p.name for p in folder.iterdir())


def Read(path):
	return json.loads(path.read_text())


def Files(folder):
	"""Every file in it: {its path: (what is in it, when it was written)}."""
	return {p.relative_to(folder).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.rglob("*") if p.is_file()}


# ------------------------------------------------------------------ stored

def test_a_calibration_is_stored_once_with_its_recording_and_what_says_whose_it_is(tmp_path, calibrat3, share):
	folder = Recorded(tmp_path)
	(tmp_path / "data" / os.path.basename(folder) / "calibration_coverage.json").write_text('{"schema": 1}')
	text = Make(folder, calibrat3, share)
	assert Names(share) == ["rig-a_2026-12-29_14-30-05"] # and nothing half made beside it
	there = share / "rig-a_2026-12-29_14-30-05"
	assert text.startswith("stored in the shared folder too, as {}".format(there))
	assert Names(there) == sorted(FOUR + ["calibration_coverage.json"])
	for name in ("calibration.toml", "board.toml", "calibration_summary.json", "calibration_coverage.json"):
		with open(os.path.join(folder, name), "rb") as f:
			assert (there / name).read_bytes() == f.read()
	assert calibrate.Newest(str(there / "calibration.toml"))[1]["ok"] is True # campy reads it back as one of its own
	said = Read(there / "stored.json")
	assert (said["rig"], said["recorded"], said["recording"], said["cameras"], said["refused"]) == ("rig-a",
		"2026-12-29_14-30-05", "2026-12-29_14-30-05_calibration", list(CAMERAS), None)
	assert said["made"] == Read(there / "calibration_summary.json")["made"]
	assert store.Waiting() == [] and store.Said(folder) == text
	# The recording: all it takes to calibrate it again, and nothing that was made of it
	assert said["videos"] == there.name and sorted(Files(there / "recording")) == ["Camera0/calibration_images/calibration.mp4",
		"Camera0/frametimes.npy", "Camera1/calibration_images/calibration.mp4", "Camera1/frametimes.npy", "board.toml",
		"session.json"]
	assert (there / "recording" / "Camera0" / "calibration_images" / "calibration.mp4").read_bytes() == b"a video"


def test_the_same_calibration_again_is_left_as_it_is(tmp_path, calibrat3, share):
	folder = Recorded(tmp_path)
	Make(folder, calibrat3, share)
	there = share / "rig-a_2026-12-29_14-30-05"
	before = Files(there)
	Make(folder, calibrat3, share)
	assert Names(share) == [there.name]
	assert Files(there) == before


def test_another_calibration_of_the_same_name_goes_beside_it(tmp_path, calibrat3, share):
	folder = Recorded(tmp_path)
	Make(folder, calibrat3, share)
	first = (share / "rig-a_2026-12-29_14-30-05" / "calibration.toml").read_bytes()
	calibrat3.toml = "second" # the same recording, calibrated again
	text = Make(folder, calibrat3, share)
	assert Names(share) == ["rig-a_2026-12-29_14-30-05", "rig-a_2026-12-29_14-30-05_2"] and "14-30-05_2" in text
	assert (share / "rig-a_2026-12-29_14-30-05" / "calibration.toml").read_bytes() == first
	assert b"second" in (share / "rig-a_2026-12-29_14-30-05_2" / "calibration.toml").read_bytes()
	assert Make(folder, calibrat3, share) == text and len(Names(share)) == 2 # that one again: found, not a third
	# The recording is there once
	assert Names(share / "rig-a_2026-12-29_14-30-05_2") == AGAIN
	assert Read(share / "rig-a_2026-12-29_14-30-05_2" / "stored.json")["videos"] == "rig-a_2026-12-29_14-30-05"


def test_two_rigs_at_the_same_second_each_have_their_own(tmp_path, calibrat3, share):
	a, b = Recorded(tmp_path, where="a"), Recorded(tmp_path, host="RIG B", seed=1, where="b")
	Make(a, calibrat3, share)
	Make(b, calibrat3, share)
	assert Names(share) == ["RIG-B_2026-12-29_14-30-05", "rig-a_2026-12-29_14-30-05"]
	# The setting's own name for the rig, before the computer's
	Make(Recorded(tmp_path, seed=2, where="c"), calibrat3, {"to": str(share), "rig": "upstairs"})
	assert "upstairs_2026-12-29_14-30-05" in Names(share)


def test_a_name_another_computer_takes_meanwhile_is_not_replaced(tmp_path, calibrat3, share, monkeypatch):
	folder, real, taken = Recorded(tmp_path), post.ReplaceRetry, []

	def replace(src, dst):
		if os.path.dirname(dst) == str(share) and not taken: # just before this one gets its name
			taken.append(dst)
			os.mkdir(dst)
			with open(os.path.join(dst, "calibration.toml"), "w") as f:
				f.write("another rig's")
		real(src, dst)
	monkeypatch.setattr(post, "ReplaceRetry", replace)
	Make(folder, calibrat3, share)
	assert Names(share) == ["rig-a_2026-12-29_14-30-05", "rig-a_2026-12-29_14-30-05_2"]
	assert (share / "rig-a_2026-12-29_14-30-05" / "calibration.toml").read_text() == "another rig's"


@POSIX
def test_everyone_the_shared_folder_is_open_to_can_read_it_whatever_this_users_umask(tmp_path, calibrat3, share):
	os.chmod(share, 0o775)
	before = os.umask(0o077)
	try:
		Make(Recorded(tmp_path), calibrat3, share)
	finally:
		os.umask(before)
	there = share / "rig-a_2026-12-29_14-30-05"
	assert stat.S_IMODE(there.stat().st_mode) == 0o775
	assert {stat.S_IMODE(p.stat().st_mode) for p in there.rglob("*") if p.is_file()} == {0o664}
	assert {stat.S_IMODE(p.stat().st_mode) for p in there.rglob("*") if p.is_dir()} == {0o775}


# ------------------------------------------------------------------ the share away

def test_while_the_share_is_away_it_waits_and_is_stored_by_itself_once_it_is_back(tmp_path, calibrat3, share):
	folder, clock = Recorded(tmp_path), Clock()
	os.rename(share.parent, tmp_path / "unplugged")
	text = Make(folder, calibrat3, share, clock)
	assert text.startswith("not in the shared folder yet. {}: it can't be reached".format(share))
	assert os.path.isfile(os.path.join(folder, "calibration.toml")) # the calibration itself is made all the same
	Make(folder, calibrat3, share, clock) # made again, the same: it waits once
	(level, line), = store.Lines(str(share))
	assert level == "warn" and "1 calibration waits to be stored (rig-a_2026-12-29_14-30-05), since" in line and \
		"can't be reached" in line and "every 5 min" in line
	# The recording can go meanwhile (copied, then deleted): what waits is kept apart from it
	os.rename(folder, folder + ".gone")
	watch = store.Watch(now=clock)
	os.rename(tmp_path / "unplugged", share.parent)
	clock.t += store.RETRY_S - 1
	assert not watch.Step() and Names(share) == [] # tried a moment ago: not at every look
	clock.t += 1
	assert watch.Step() is True and Names(share) == ["rig-a_2026-12-29_14-30-05"]
	assert Names(share / "rig-a_2026-12-29_14-30-05") == FOUR
	assert store.Waiting() == [] and store.Said(folder).startswith("stored in the shared folder too")
	assert store.Lines(str(share))[0][1].startswith("Shared calibrations: each new one is stored in {} too. The last: rig-a_"
		.format(share))


def test_a_share_that_vanishes_in_the_middle_leaves_nothing_that_looks_like_a_calibration(tmp_path, calibrat3, share, monkeypatch):
	folder, clock, copied, real = Recorded(tmp_path), Clock(), [], copycheck.shutil.copyfile

	def copyfile(src, dst, **k):
		if str(dst).startswith(str(share)):
			copied.append(dst)
			if len(copied) == 3:
				os.rename(share.parent, tmp_path / "unplugged")
		return real(src, dst, **k)
	monkeypatch.setattr(copycheck.shutil, "copyfile", copyfile)
	text = Make(folder, calibrat3, share, clock)
	assert "it went away part way through" in text and len(store.Waiting()) == 1
	left = tmp_path / "unplugged" / "calibrations"
	assert all(name.startswith(".campy-") for name in Names(left)) and Names(left) # two files of it, in no calibration's name
	os.rename(tmp_path / "unplugged", share.parent)
	clock.t += store.RETRY_S
	assert store.Watch(now=clock).Step() is True
	assert Names(share) == ["rig-a_2026-12-29_14-30-05"] and Names(share / Names(share)[0]) == FOUR # and that is cleared


def test_a_file_that_arrives_damaged_is_not_stored(tmp_path, calibrat3, share, monkeypatch):
	real = copycheck.shutil.copyfile

	def copyfile(src, dst, **k):
		real(src, dst, **k)
		if str(dst).startswith(str(share)) and "calibration.toml" in str(dst):
			with open(dst, "r+b") as f:
				f.write(b"X")
	monkeypatch.setattr(copycheck.shutil, "copyfile", copyfile)
	text = Make(Recorded(tmp_path), calibrat3, share)
	assert "calibration.toml: mismatch" in text and Names(share) == []


def test_a_share_that_does_not_answer_holds_nothing_up(tmp_path, calibrat3, share, monkeypatch):
	answer, real = threading.Event(), store.Deliver
	monkeypatch.setattr(store, "Deliver", lambda *a: answer.wait(60) and real(*a))
	folder = Recorded(tmp_path)
	assert Make(folder, calibrat3, share, wait_s=0).startswith("not in the shared folder yet. {}: it hasn't answered".format(
		share))
	thread = next(t for t in threading.enumerate() if t.name == "campy shared calibrations")
	assert thread.daemon # so it doesn't keep campy from ending either
	answer.set()
	thread.join(60)
	assert store.Said(folder).startswith("stored in the shared folder too")


def test_a_folder_that_was_never_made_is_said_so_not_made(tmp_path, calibrat3, share):
	text = Make(Recorded(tmp_path), calibrat3, share / "clibrations")
	assert "there is no such folder: make it, or correct post: store_calibrations:" in text and Names(share) == []


def test_what_goes_wrong_here_never_fails_the_calibration(tmp_path, calibrat3, share, monkeypatch):
	(tmp_path / "file").write_text("not a folder")
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "file" / "status")) # no place for the outbox
	text = Make(Recorded(tmp_path), calibrat3, share)
	assert text.startswith("NOT stored in the shared folder") and "--store-only" in text


def test_a_shared_folder_on_this_computers_own_disk_is_said(tmp_path, calibrat3, share):
	# A share that isn't connected can leave its empty folder behind, which takes files as any other does
	assert "on this computer's own disk: is the share connected?" in Make(Recorded(tmp_path), calibrat3, share)
	assert store.Lines(str(share))[0][0] == "warn"


# ------------------------------------------------------------------ refused, incomplete

def Newest(share, rig):
	"""A rig's newest calibration, by the rule in docs/calibration.md: its folder, and whether it can be used."""
	those = [(s["recorded"], s["made"], p) for p in share.iterdir() if not p.name.startswith(".") for s in [Read(p /
		"stored.json")] if s["rig"] == rig]
	there = max(those)[2]
	return there.name, Read(there / "calibration_summary.json")["ok"] and (there / "calibration.toml").exists()


def test_one_that_is_not_good_enough_is_not_stored_but_said(tmp_path, calibrat3, share, monkeypatch):
	# Only missing there, an older one would be taken for the rig's newest, and nobody would know
	made = iter("2026-12-29T15:0{}:00-05:00".format(i) for i in range(9))
	monkeypatch.setattr(calibrate, "Stamp", lambda: next(made))
	Make(Recorded(tmp_path, name="2026-12-28_09-00-00_calibration", seed=5), calibrat3, share)
	assert Newest(share, "rig-a") == ("rig-a_2026-12-28_09-00-00", True)
	calibrat3.fails = "too few views"
	folder = Recorded(tmp_path)
	there = share / "rig-a_2026-12-29_14-30-05"
	for _ in range(2): # refused twice: said once
		assert "not stored in the shared folder, as it isn't good enough; {} says so there".format(there) in Make(folder,
			calibrat3, share)
		assert Names(share) == ["rig-a_2026-12-28_09-00-00", there.name] and Names(there) == NOTE
	assert Newest(share, "rig-a") == (there.name, False)
	assert "Camera1" in Read(there / "calibration_summary.json")["why"] and "Camera1" in Read(there / "stored.json")["refused"][
		"why"] and "There is no calibration here" in (there / "REFUSED.txt").read_text()
	assert store.Waiting() == [] and Names(share / "rig-a_2026-12-28_09-00-00") == FOUR
	calibrat3.fails = None # calibrated again, well
	Make(folder, calibrat3, share)
	assert Newest(share, "rig-a") == (there.name + "_2", True)


@pytest.mark.usefixtures("connected")
def test_one_the_step_could_not_make_is_said_there_too(tmp_path, calibrat3, share):
	folder = Recorded(tmp_path)
	log = types.SimpleNamespace(Say=lambda text: None, Progress=lambda text, fraction: None)
	settings = {"calibrate": {"calibrat3": str(tmp_path / "nowhere")}, "store_calibrations": str(share)}
	state, text = post.StepCalibrate(folder, settings, log)
	assert state == "failed" and "no calibrat3 checkout" in text
	there = share / "rig-a_2026-12-29_14-30-05"
	assert Names(there) == NOTE and "no calibrat3 checkout" in Read(there / "calibration_summary.json")["why"]
	# A good one of this recording is there already: failing to make it again says nothing against it
	other = Recorded(tmp_path, host="rig-b", seed=1, where="b")
	Make(other, calibrat3, share)
	assert post.StepCalibrate(other, settings, log)[0] == "failed" and Names(share / "rig-b_2026-12-29_14-30-05") == FOUR
	assert len(Names(share)) == 2 and store.Said(other).startswith("stored in the shared folder too")


def test_one_refused_after_it_was_stored_shows_there(tmp_path, calibrat3, share):
	folder, other = Recorded(tmp_path), Recorded(tmp_path, host="rig-b", seed=1, where="b")
	Make(folder, calibrat3, share)
	Make(other, calibrat3, share)
	calibrat3.fails = "too few views"
	text = Make(folder, calibrat3, share)
	there = share / "rig-a_2026-12-29_14-30-05"
	assert "marked as refused there: {}".format(there) in text
	assert Names(there) == ["REFUSED.txt", "board.toml", "calibration.refused.toml", "calibration_summary.json", "recording",
		"stored.json"]
	summary = Read(there / "calibration_summary.json")
	assert summary["ok"] is False and "Camera1" in summary["why"] and summary["cameras"] # what it was is kept
	assert "Don't use this calibration" in (there / "REFUSED.txt").read_text()
	assert "Camera1" in Read(there / "stored.json")["refused"]["why"]
	assert Names(share / "rig-b_2026-12-29_14-30-05") == FOUR # another recording's, at the same second: as it was
	# Calibrated well again: a new one beside it, never the refused one's name
	calibrat3.fails = None
	Make(folder, calibrat3, share)
	assert Names(share / "rig-a_2026-12-29_14-30-05_2") == AGAIN and "calibration.toml" not in Names(there)


def test_one_over_campys_limit_is_refused_there_as_in_its_own_folder(tmp_path, calibrat3, share):
	# campy-calibrate's own refusal (over 1 px, #873), through the step
	log = types.SimpleNamespace(Say=lambda text: None, Progress=lambda text, fraction: None)
	settings = {"calibrate": {"calibrat3": calibrat3.folder}, "store_calibrations": str(share)}
	folder, there = Recorded(tmp_path), share / "rig-a_2026-12-29_14-30-05"
	assert post.StepCalibrate(folder, settings, log)[0] == "done" and Names(there) == FOUR
	calibrat3.px = 7.2
	state, text = post.StepCalibrate(folder, settings, log)
	assert state == "failed" and text.startswith("refused: its worst camera, Camera1, is 7.2 px off")
	summary = Read(there / "calibration_summary.json")
	assert (summary["ok"], summary["refused"], summary["file"]) == (False, True, "calibration.refused.toml")
	assert "7.2 px off" in summary["why"] and not (there / "calibration.toml").exists() and (there / summary["file"]).exists()
	assert "is marked as refused there: {}".format(there) in store.Said(folder)
	with pytest.raises(calibrate.Refused, match="7.2 px off"): # and campy itself, given that very file
		calibrate.Newest(str(there / "calibration.toml"))


@pytest.mark.usefixtures("connected")
def test_one_from_before_the_limit_is_not_stored_when_it_is_over_it(tmp_path, calibrat3, share, monkeypatch, capsys):
	calibrat3.px = 7.2
	with monkeypatch.context() as m:
		m.setattr(calibrate, "MAX_PX", 100.0) # an earlier campy: it called this one ok
		folder = Recorded(tmp_path)
		assert calibrate.Calibrate(folder, calibrat3.folder, say=lambda text: None)["ok"]
	assert calibrate.Main([folder, "--store-only", "--store", str(share)]) == 1
	there = share / "rig-a_2026-12-29_14-30-05" # as a refused one: its recording is there to calibrate again
	assert Names(there) == NOTE and "7.2 px off" in Read(there / "calibration_summary.json")["why"]


def test_a_mark_cut_short_is_finished_at_the_next_try(tmp_path, calibrat3, share, monkeypatch):
	folder, clock, real = Recorded(tmp_path), Clock(), store.Write
	Make(folder, calibrat3, share, clock)
	calibrat3.fails = "too few views"

	def write(path, content):
		if path.startswith(str(share)):
			raise OSError("the connection was reset")
		real(path, content)
	monkeypatch.setattr(store, "Write", write)
	text = Make(folder, calibrat3, share, clock)
	there = share / "rig-a_2026-12-29_14-30-05"
	assert "Once that works, it is said there too" in text and not (there / "calibration.toml").exists() # that first of all
	assert "1 refusal waits to be said there" in store.Lines(str(share))[0][1]
	monkeypatch.setattr(store, "Write", real)
	clock.t += store.RETRY_S
	assert store.Watch(now=clock).Step() is True and store.Waiting() == []
	assert (there / "REFUSED.txt").exists() and Read(there / "calibration_summary.json")["ok"] is False


@pytest.mark.usefixtures("connected")
def test_one_refused_while_it_waits_is_never_stored(tmp_path, calibrat3, share):
	folder, clock = Recorded(tmp_path), Clock()
	os.rename(share.parent, tmp_path / "unplugged")
	Make(folder, calibrat3, share, clock)
	calibrat3.fails = "too few views"
	Make(folder, calibrat3, share, clock)
	assert [i["kind"] for i in store.Waiting()] == ["refuse"]
	os.rename(tmp_path / "unplugged", share.parent)
	clock.t += store.RETRY_S
	store.Watch(now=clock).Step()
	assert [Names(p) for p in share.iterdir()] == [NOTE] and store.Waiting() == []


@pytest.mark.usefixtures("connected")
def test_one_refused_while_it_waits_for_another_folder_is_never_stored_there(tmp_path, calibrat3, share):
	folder, clock, old = Recorded(tmp_path), Clock(), tmp_path / "old server" / "calibrations"
	Make(folder, calibrat3, old, clock)
	calibrat3.fails = "too few views"
	Make(folder, calibrat3, share, clock) # the config names another folder by now
	assert store.Waiting() == [] and [Names(p) for p in share.iterdir()] == [NOTE]
	old.mkdir(parents=True)
	assert store.Push(clock) and Names(old) == []


def test_a_late_refusal_does_not_mark_a_better_one_made_since(tmp_path, calibrat3, share, monkeypatch):
	# Refused on one computer while its share was away; calibrated well on another meanwhile, and stored from there
	folder, clock = Recorded(tmp_path), Clock()
	calibrat3.fails = "too few views"
	monkeypatch.setattr(calibrate, "Stamp", lambda: "2026-12-29T15:00:00-05:00")
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "computer 1"))
	Make(folder, calibrat3, share / "away" / "away", clock)
	(item,) = store.Waiting()
	calibrat3.fails = None
	monkeypatch.setattr(calibrate, "Stamp", lambda: "2026-12-29T16:00:00-05:00")
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "computer 2"))
	Make(folder, calibrat3, share, clock)
	late = dict(item, to=str(share))
	assert store.Refuse(late) == [] and Names(share) == ["rig-a_2026-12-29_14-30-05"] and late["noted"] is False # nothing says it
	assert Names(share / "rig-a_2026-12-29_14-30-05") == FOUR
	assert store.Refuse(dict(item, to=str(share), made="2026-12-29T17:00:00-05:00")) # a later one does


def test_recordings_without_frame_times_are_told_apart_by_their_names(tmp_path, calibrat3, share):
	# Their times' SHA-256 is that of no file, the same for every such recording: here two rigs', at the same second
	a, b = Recorded(tmp_path), Recorded(tmp_path, host="rig-b", where="b")
	for folder in (a, b):
		for camera in CAMERAS:
			os.remove(os.path.join(folder, camera, "frametimes.npy"))
	Make(a, calibrat3, share)
	calibrat3.fails = "too few views"
	Make(b, calibrat3, share)
	assert Names(share / "rig-a_2026-12-29_14-30-05") == FOUR
	Make(a, calibrat3, share)
	assert "REFUSED.txt" in Names(share / "rig-a_2026-12-29_14-30-05")


# ------------------------------------------------------------------ from the panel, and by hand

def test_the_steps_after_a_recording_store_it_and_the_panel_says_where_or_that_it_waits(tmp_path, calibrat3, share):
	class Log:
		said = []

		def Say(self, text):
			self.said.append(text)

		def Progress(self, text, fraction):
			pass
	folder = Recorded(tmp_path)
	settings = {"calibrate": {"calibrat3": calibrat3.folder}, "store_calibrations": str(share)}
	state, text = post.StepCalibrate(folder, settings, Log())
	assert state == "done" and Log.said[-1].startswith("Stored in the shared folder too, as")
	launcher = {"folder": folder, "post": {"calibrate": {"state": state, "message": text}, "copy": {"state": "skipped"}}}
	shown = store.InSteps(launcher)["post"]
	assert shown["calibrate"]["message"].startswith(text + "; stored in the shared folder too, as {}".format(share))
	assert launcher["post"]["calibrate"]["message"] == text and shown["copy"] == {"state": "skipped"}
	assert store.InSteps(None) is None and store.InSteps({"folder": folder, "post": {}}) == {"folder": folder, "post": {}}
	# Off when unset: nothing is stored, and nothing is said
	off = Recorded(tmp_path, seed=2, where="off")
	said = len(Log.said)
	assert post.StepCalibrate(off, {"calibrate": settings["calibrate"], "store_calibrations": ""}, Log())[0] == "done"
	assert len(Log.said) == said and store.Said(off) == "" and len(Names(share)) == 1


def test_the_panels_page_says_what_waits_and_its_recordings_step_does_too(tmp_path, calibrat3, share):
	config = tmp_path / "c.yaml"
	config.write_text("numCams: 2\ncameraMake: emu\nvideoFolder: {}\npost:\n  store_calibrations: {}\n".format(
		json.dumps(str(tmp_path)), json.dumps(str(share))))
	p = panel.Panel(str(config), browser=False)
	lines = lambda: [c for c in p.Status()["checks"] if c["text"].startswith("Shared calibrations")]
	assert [(c["level"], c["text"]) for c in lines()] == [("ok", "Shared calibrations: each new one is stored in {} too".format(
		share))]
	folder = Recorded(tmp_path)
	os.rename(share.parent, tmp_path / "unplugged")
	Make(folder, calibrat3, share)
	p.last = {"folder": folder, "post": {"calibrate": {"state": "done", "message": "calibration.toml for 2 cameras"}}}
	assert lines()[0]["level"] == "warn" # as it is now, not as when the checks were last made
	assert "; not in the shared folder yet" in p.Status()["launcher"]["post"]["calibrate"]["message"]
	os.rename(tmp_path / "unplugged", share.parent)
	assert store.Push()
	assert "; stored in the shared folder too" in p.Status()["launcher"]["post"]["calibrate"]["message"]
	assert "The last: rig-a_2026-12-29_14-30-05" in lines()[0]["text"]


def test_a_panel_that_opens_stores_what_an_earlier_one_could_not(tmp_path, calibrat3, share, monkeypatch):
	os.rename(share.parent, tmp_path / "unplugged")
	Make(Recorded(tmp_path), calibrat3, share)
	os.rename(tmp_path / "unplugged", share.parent)
	(tmp_path / "c.yaml").write_text("numCams: 2\ncameraMake: emu\nvideoFolder: {}\n".format(json.dumps(str(tmp_path))))
	monkeypatch.setenv("HOME", str(tmp_path))
	monkeypatch.setenv("USERPROFILE", str(tmp_path))
	p = panel.Panel(str(tmp_path / "c.yaml"), browser=False)
	monkeypatch.setattr(p, "Serve", lambda: "http://127.0.0.1:0")
	stored = threading.Event()
	monkeypatch.setattr(store.Watch, "Step", lambda self, real=store.Watch.Step: (real(self), stored.set()))
	monkeypatch.setattr(p, "Idle", lambda: setattr(p, "closing", stored.wait(60)))
	assert p.Run() == 0 and p.calibrations.stopped.is_set()
	assert Names(share) == ["rig-a_2026-12-29_14-30-05"]


def test_by_hand_it_goes_where_the_config_that_recorded_it_says(tmp_path, calibrat3, share, capsys):
	folder = Recorded(tmp_path)
	args = [folder, "--calibrat3", calibrat3.folder]
	assert calibrate.Main(args) == 0 and "Not stored in a shared folder: this recording's config names none" in \
		capsys.readouterr().out
	# The recording's config as campy-session writes it into its folder; on this computer its task file isn't there
	(tmp_path / "task.yaml").write_text("")
	(tmp_path / "c.yaml").write_text("numCams: 2\ncameraMake: emu\nbox: {{task: {}}}\npost:\n  store_calibrations: {{to: {}, "
		"rig: box 4}}\n".format(json.dumps(str(tmp_path / "task.yaml")), json.dumps(str(share))))
	written = session.Config(str(tmp_path / "c.yaml")).resolved.ToYaml()
	os.remove(tmp_path / "task.yaml")
	os.makedirs(os.path.join(folder, "logs"))
	with open(os.path.join(folder, "logs", "session-config.yaml"), "w", encoding="utf-8") as f:
		f.write(written)
	assert calibrate.Main(args + ["--force"]) == 0 and "Stored in the shared folder too" in capsys.readouterr().out
	assert Names(share) == ["box-4_2026-12-29_14-30-05"]
	other = tmp_path / "share" / "other"
	other.mkdir()
	assert calibrate.Main([folder, "--store-only", "--store", str(other)]) == 0
	assert Names(other) == ["box-4_2026-12-29_14-30-05"] # another folder, and still the config's name for the rig
	with open(os.path.join(folder, "logs", "session-config.yaml"), "w") as f:
		f.write("post: [")
	os.remove(os.path.join(folder, "calibration.toml"))
	assert calibrate.Main(args) == 0 and os.path.isfile(os.path.join(folder, "calibration.toml")) # that never stops it
	out = capsys.readouterr().out
	assert "NOT stored in the shared folder" in out and "session-config.yaml can't be read" in out and "names none" not in out
	with pytest.raises(SystemExit): # to store is all it was asked to
		calibrate.Main([folder, "--store-only"])
	assert "session-config.yaml can't be read" in capsys.readouterr().err


def test_by_hand_one_made_before_can_be_stored_without_making_it_again(tmp_path, calibrat3, share, capsys):
	folder = Recorded(tmp_path)
	assert calibrate.Main([str(tmp_path), "--store-only", "--store", str(share)]) == 1
	assert "is no calibration recording" in capsys.readouterr().err and Names(share) == []
	calibrate.Calibrate(folder, calibrat3.folder, say=lambda text: None)
	assert calibrate.Main([folder, "--store-only", "--store", str(share)]) == 0
	assert Names(share) == ["rig-a_2026-12-29_14-30-05"]
	with pytest.raises(SystemExit):
		calibrate.Main([folder, "--store-only", "--store", "not/a/whole/path"])
	with pytest.raises(SystemExit):
		calibrate.Main([folder]) # to make one, calibrat3 is still needed
	assert "required: --calibrat3" in capsys.readouterr().err


def test_a_refusal_that_only_raised_leaves_the_stored_one(tmp_path, calibrat3, share, capsys):
	# calibrat3 missing, its page failing: that says nothing against the calibration made before
	folder = Recorded(tmp_path)
	Make(folder, calibrat3, share)
	assert calibrate.Main([folder, "--calibrat3", str(tmp_path / "nowhere"), "--force", "--store", str(share)]) == 1
	assert Names(share / "rig-a_2026-12-29_14-30-05") == FOUR
	# With none made before, it is said there: as in the recording's own folder
	assert calibrate.Main([Recorded(tmp_path, host="rig-b", seed=1, where="b"), "--calibrat3", str(tmp_path / "nowhere"),
		"--store", str(share)]) == 1
	assert Names(share / "rig-b_2026-12-29_14-30-05") == NOTE


# ------------------------------------------------------------------ calibrated again, from the shared folder

def test_a_recording_in_the_shared_folder_can_be_calibrated_again_as_the_software_improves(tmp_path, calibrat3, share, capsys):
	folder, there = Recorded(tmp_path), share / "rig-a_2026-12-29_14-30-05"
	Make(folder, calibrat3, share)
	os.rename(folder, folder + ".gone") # deleted on the rig, long ago
	before = Files(there)
	calibrat3.toml = "a better calibrat3's"
	(tmp_path / "calibrat3" / ".git").mkdir()
	(tmp_path / "calibrat3" / ".git" / "HEAD").write_text("0123456789abcdef0123456789abcdef01234567\n")
	for given in (there, there / "recording"): # either way; the second time there is nothing new
		assert calibrate.Main([str(given), "--calibrat3", calibrat3.folder]) == 0
		assert Names(share) == [there.name, there.name + "_2"] and Files(there) == before
	new = share / (there.name + "_2")
	assert Names(new) == AGAIN and "a better calibrat3's" in (new / "calibration.toml").read_text()
	said, summary = Read(new / "stored.json"), Read(new / "calibration_summary.json")
	assert (said["rig"], said["recording"], said["recorded"], said["videos"]) == ("rig-a", "2026-12-29_14-30-05_calibration",
		"2026-12-29_14-30-05", there.name)
	assert summary["software"]["calibrat3"]["commit"] == "0123456789abcdef0123456789abcdef01234567"
	assert summary["software"]["campy"]["version"] and summary["folder"] == str(there / "recording")
	calibrat3.toml = "the one after that" # from the second one: its recording is the first one's
	assert calibrate.Main([str(new), "--calibrat3", calibrat3.folder]) == 0 and Names(share)[-1] == there.name + "_3"
	assert "Stored in the shared folder too" in capsys.readouterr().out and store.Waiting() == []


def test_calibrated_again_and_not_good_enough_takes_nothing_away(tmp_path, calibrat3, share, capsys):
	folder, there = Recorded(tmp_path), share / "rig-a_2026-12-29_14-30-05"
	Make(folder, calibrat3, share)
	before = Files(share)
	calibrat3.px = 7.2
	assert calibrate.Main([str(there), "--calibrat3", calibrat3.folder]) == 1
	assert "the good one of this recording there, {}, stays as it is".format(there) in capsys.readouterr().out
	assert calibrate.Main([str(there), "--calibrat3", str(tmp_path / "nowhere")]) == 1
	assert "Nothing changed in the shared folder" in capsys.readouterr().err
	with pytest.raises(SystemExit):
		calibrate.Main([str(there), "--store-only", "--store", str(share)])
	assert Files(share) == before and store.Waiting() == []


@pytest.mark.usefixtures("connected")
def test_one_refused_then_can_be_good_with_better_software(tmp_path, calibrat3, share):
	calibrat3.px = 7.2
	folder, there = Recorded(tmp_path), share / "rig-a_2026-12-29_14-30-05"
	Make(folder, calibrat3, share)
	assert Names(there) == NOTE and Read(there / "stored.json")["videos"] == there.name
	calibrat3.px = 0.09
	assert calibrate.Main([str(there), "--calibrat3", calibrat3.folder]) == 0
	assert Names(there) == NOTE and Names(share / (there.name + "_2")) == AGAIN


def test_a_recording_that_lost_a_frame_is_mended_from_the_shared_folder_too(tmp_path, calibrat3, share):
	# Aligned and matched by campy-align and campy-match themselves: what is stored of the recording is all they need
	import test_calibrate_refused as mended
	folder = tmp_path / "2026-12-29_14-30-05_calibration"
	mended.Recorded(folder, {"Camera0": mended.All(40), "Camera1": mended.All(40, 5)})
	Make(str(folder), calibrat3, {"to": str(share), "rig": "rig-a"})
	there = share / "rig-a_2026-12-29_14-30-05"
	assert Read(there / "calibration_summary.json")["videos"] == "matched" and "matched" not in Names(there / "recording")
	calibrat3.toml = "second"
	assert calibrate.Main([str(there), "--calibrat3", calibrat3.folder]) == 0
	summary = Read(share / (there.name + "_2") / "calibration_summary.json")
	assert summary["videos"] == "matched" and summary["lost_frames"] == {"Camera1": 1}


def test_one_stored_before_it_was_aligned_is_aligned_when_calibrated_again(tmp_path, calibrat3, share, capsys):
	import test_calibrate_refused as mended
	folder = tmp_path / "2026-12-29_14-30-05_calibration"
	mended.Recorded(folder, {"Camera0": mended.All(40), "Camera1": mended.All(40, 5)}, aligned=False)
	assert calibrate.Main([str(folder), "--store-only", "--store", str(share), "--rig", "rig-a"]) == 0
	there = share / "rig-a_2026-12-29_14-30-05"
	assert "alignment.json" not in Names(there / "recording")
	before = Files(there)
	assert calibrate.Main([str(there), "--calibrat3", calibrat3.folder]) == 0
	assert "can't be told" not in capsys.readouterr().out and Files(there) == before
	summary = Read(share / (there.name + "_2") / "calibration_summary.json")
	assert summary["videos"] == "matched" and summary["lost_frames"] == {"Camera1": 1}


def test_an_old_recording_that_campy_never_checked_goes_in_as_that(tmp_path, calibrat3, share, capsys):
	# As campy recorded before, calibrated with sleap-anipose: another folder name, no frame times, the board under its name
	folder = tmp_path / "data" / "20260713_172850-calibration"
	for camera in CAMERAS:
		(folder / camera / "calibration_images").mkdir(parents=True)
		(folder / camera / "calibration_images" / "0-{}-calibration.mp4".format(camera)).write_bytes(b"a video")
		(folder / camera / "reprojection-129.png").write_bytes(b"a picture")
	(folder / "calibration.toml").write_text("[cam_0]\n")
	(folder / "charuco_12x9x5.toml").write_text(calibrate.BoardToml({"board_x": 12}))
	args = [str(folder), "--store-only", "--store", str(share), "--rig", "rig-a"]
	assert calibrate.Main(args) == 0 and "campy has not checked this one" in capsys.readouterr().out
	there = share / "rig-a_2026-07-13_17-28-50"
	assert Names(share) == [there.name]
	assert Names(there) == ["NOT_CHECKED.txt", "calibration.earlier.toml", "calibration_summary.json", "recording", "stored.json"]
	assert sorted(Files(there / "recording")) == ["Camera0/calibration_images/0-Camera0-calibration.mp4",
		"Camera1/calibration_images/0-Camera1-calibration.mp4", "board.toml", "charuco_12x9x5.toml"]
	assert Newest(share, "rig-a") == (there.name, False)
	before = Files(there)
	assert calibrate.Main([str(there), "--calibrat3", calibrat3.folder]) == 0
	assert Newest(share, "rig-a") == (there.name + "_2", True) and Files(there) == before
	assert Read(share / (there.name + "_2") / "calibration_summary.json")["board"]["board_x"] == 12 # the recording's own board
	# Stored again, that says nothing against the good one
	before = Files(share)
	assert calibrate.Main(args) == 0 and Files(share) == before


def test_with_no_room_for_the_videos_it_goes_without_them_and_they_can_follow(tmp_path, calibrat3, share, monkeypatch):
	folder, there = Recorded(tmp_path), share / "rig-a_2026-12-29_14-30-05"

	def link(*a, **k):
		raise OSError("another disk")
	with monkeypatch.context() as m:
		m.setattr(os, "link", link)
		m.setattr(store.shutil, "disk_usage", lambda path: types.SimpleNamespace(free=store.KEEP_FREE))
		text = Make(folder, calibrat3, share)
	assert "without its videos: there is no room for its videos on this computer (2.0 GB free)" in text
	assert Names(there) == AGAIN and Read(there / "stored.json")["videos"] is None
	assert calibrate.Main([str(there), "--calibrat3", calibrat3.folder]) == 1 # nothing to calibrate again from
	assert calibrate.Main([folder, "--store-only", "--store", str(share)]) == 0
	assert Names(share) == [there.name] and Names(there) == FOUR and Read(there / "stored.json")["videos"] == there.name


def test_videos_that_wait_take_no_room_and_outlive_their_recording(tmp_path, calibrat3, share):
	folder, clock = Recorded(tmp_path), Clock()
	os.rename(share.parent, tmp_path / "unplugged")
	Make(folder, calibrat3, share, clock)
	(item,) = store.Waiting()
	video = os.path.join("Camera0", "calibration_images", "calibration.mp4")
	assert os.path.samefile(os.path.join(folder, video), os.path.join(item["path"], "files", "recording", video)) # a link
	shutil.rmtree(folder)
	os.rename(tmp_path / "unplugged", share.parent)
	clock.t += store.RETRY_S
	assert store.Watch(now=clock).Step()
	assert (share / "rig-a_2026-12-29_14-30-05" / "recording" / video).read_bytes() == b"a video"
	assert os.listdir(store.Outbox()) == []


# ------------------------------------------------------------------ the setting

@pytest.mark.parametrize("value, wrong", [
	("someone@server:/lab/calibrations", "is an rsync address"),
	("calibrations", "is not a whole path"),
	({"rig": "rig-a"}, "it needs to:"),
	({"to": "/lab", "rigs": "rig-a"}, "it takes a folder, or to:"),
	({"to": "/lab", "rig": "//"}, "is not a name"),
	("/lab/calibrations/", "is live: calibration: too"),
	])
def test_a_setting_that_cannot_work_is_said_before_a_recording(tmp_path, value, wrong):
	with pytest.raises(ValueError, match=re.escape(wrong)):
		store.Options(value, live="/lab/calibrations")
	(tmp_path / "c.yaml").write_text("numCams: 2\ncameraMake: emu\nlive: {{model: none, calibration: /lab/calibrations}}\n"
		"post:\n  store_calibrations: {}\n".format(json.dumps(value)))
	with pytest.raises(session.SessionError, match=re.escape("post.store_calibrations: ") + ".*" + re.escape(wrong)):
		session.Config(str(tmp_path / "c.yaml"))


def test_a_rigs_share_is_a_whole_path_on_every_computer_that_reads_its_config():
	assert store.Options(r"\\server\lab\calibrations") == {"to": r"\\server\lab\calibrations", "rig": None}
	assert store.Options({"to": "/mnt/lab/calibrations", "rig": "rig-a"}) == {"to": "/mnt/lab/calibrations", "rig": "rig-a"}
	assert store.Options("") is store.Options(None) is store.Options({}) is None
