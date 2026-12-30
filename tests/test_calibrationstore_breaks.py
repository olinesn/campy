"""
What a red team found in campy/calibrationstore.py on 29 December 2026, before it was merged: each test_break_* failed then,
where a promise of its docstring or of docs/calibration.md ("Stored for everyone: one shared folder") didn't hold, and is fixed
since; each test_held_* is an attack that it withstood.
"""

import errno
import json
import multiprocessing
import os
import threading

import pytest

from campy import calibrate, calibrationstore as store, copycheck, panel, post, session
from test_calibrationstore import AGAIN, Clock, Make, Names, POSIX, Read, Recorded, calibrat3, share # noqa: F401 (fixtures)

NAME = "rig-a_2026-12-29_14-30-05"


def Good(share):
	"""The calibrations in the shared folder that the docs' one rule takes for good ones."""
	found = []
	for name in Names(share):
		there = share / name
		if not name.startswith(".") and (there / "calibration.toml").exists() and store.ReadJson(str(there /
				"calibration_summary.json")).get("ok") is True:
			found.append(name)
	return found


def Config(tmp_path, to, name="c.yaml", more=""):
	path = tmp_path / name
	path.write_text("numCams: 2\ncameraMake: emu\nvideoFolder: {}\n{}post:\n  store_calibrations: {}\n".format(
		json.dumps(str(tmp_path)), more, json.dumps(str(to))))
	return str(path)


def Shown(folder, message="calibration.toml for 2 cameras", state="done"):
	return store.InSteps({"folder": folder, "post": {"calibrate": {"state": state, "message": message}}})["post"]["calibrate"][
		"message"]


# ------------------------------------------------------------------ breaks

def test_break_C5_what_waits_for_a_mistyped_share_is_stored_once_the_config_is_corrected(tmp_path, calibrat3, share):
	clock = Clock()
	wrong = share.parent / "calibratoins"
	text = Make(Recorded(tmp_path), calibrat3, wrong, clock)
	assert "make it, or correct post: store_calibrations: in the config" in text
	# The user does just that, and opens the panel again
	p = panel.Panel(Config(tmp_path, share), browser=False)
	p.calibrations.now = clock
	clock.t += store.RETRY_S
	p.calibrations.Step()
	assert Good(share) == [NAME], [c["text"] for c in p.Status()["checks"] if "Shared calibrations" in c["text"]]


def test_break_C5_a_mistyped_share_cannot_be_put_right_with_store_only_either(tmp_path, calibrat3, share, capsys):
	# What campy's docs and messages offer by hand: it reads the config the recording was made with, the wrong one
	folder, wrong = Recorded(tmp_path), share.parent / "calibratoins"
	Make(folder, calibrat3, wrong)
	assert calibrate.Main([folder, "--store-only", "--store", str(share)]) == 0 # the way that works: named by hand
	assert Good(share) == [NAME]
	assert store.Waiting() == [], store.Lines(str(share)) # and the panel goes on warning of it, for good


def test_break_C4_a_refusal_while_the_share_is_not_mounted_still_marks_it_once_it_is(tmp_path, calibrat3, share):
	folder, clock = Recorded(tmp_path), Clock()
	Make(folder, calibrat3, share, clock)
	os.rename(share, tmp_path / "server") # the share itself is the mount point: unmounted, an empty folder is left
	share.mkdir()
	calibrat3.fails = "too few views"
	text = Make(folder, calibrat3, share, clock)
	os.rmdir(share)
	os.rename(tmp_path / "server", share)
	clock.t += store.RETRY_S
	store.Watch(now=clock).Step()
	assert Good(share) == [], text


def test_break_C1_a_file_cut_short_in_the_outbox_is_not_stored_as_a_good_calibration(tmp_path, calibrat3, share):
	# A power cut soon after: files written without a flush come back empty (ext4, XFS) or as zeros (NTFS)
	folder, clock = Recorded(tmp_path), Clock()
	os.rename(share.parent, tmp_path / "unplugged")
	Make(folder, calibrat3, share, clock)
	(item,) = store.Waiting()
	with open(os.path.join(item["path"], "files", "calibration.toml"), "w"):
		pass
	os.rename(tmp_path / "unplugged", share.parent)
	clock.t += store.RETRY_S
	store.Watch(now=clock).Step()
	assert [n for n in Good(share) if store.Sha256(str(share / n / "calibration.toml")) != Read(share / n / "stored.json")[
		"calibration_sha256"]] == []


@pytest.mark.parametrize("left", [b"", b"\0" * 700])
def test_break_C5_an_item_cut_short_in_the_outbox_is_said_or_stored(tmp_path, calibrat3, share, left):
	# item.json is written again at every try (every 5 min while the share is away), without a flush
	folder, clock = Recorded(tmp_path), Clock()
	os.rename(share.parent, tmp_path / "unplugged")
	Make(folder, calibrat3, share, clock)
	(item,) = store.Waiting()
	with open(os.path.join(item["path"], "item.json"), "wb") as f:
		f.write(left)
	os.rename(tmp_path / "unplugged", share.parent)
	clock.t += store.RETRY_S
	store.Watch(now=clock).Step()
	assert os.path.isfile(os.path.join(item["path"], "files", "calibration.toml")) or Good(share)
	assert Good(share) == [NAME] or store.Lines(str(share))[0][0] == "warn", store.Lines(str(share))


@pytest.mark.parametrize("held", ["calibration_summary.json", "stored.json"])
def test_break_C4_a_mark_that_could_not_be_written_is_tried_again(tmp_path, calibrat3, share, monkeypatch, held):
	# Windows: another program has the shared file open, so os.replace is refused; session.WriteJson then gives up in silence
	folder, clock, real = Recorded(tmp_path), Clock(), os.replace
	Make(folder, calibrat3, share, clock)
	calibrat3.fails = "too few views"
	opened = [True]

	def replace(src, dst, **k):
		if opened[0] and str(dst) == str(share / NAME / held):
			raise PermissionError(errno.EACCES, "Access is denied", str(dst))
		return real(src, dst, **k)
	monkeypatch.setattr(os, "replace", replace)
	monkeypatch.setattr(session.time, "sleep", lambda s: None)
	Make(folder, calibrat3, share, clock)
	opened[0] = False # closed again
	clock.t += store.RETRY_S
	store.Watch(now=clock).Step()
	there = share / NAME
	assert (Read(there / "calibration_summary.json")["ok"], bool(Read(there / "stored.json")["refused"])) == (False, True)


def test_break_C6_a_calibration_made_with_the_setting_off_is_not_said_to_be_stored(tmp_path, calibrat3, share):
	folder = Recorded(tmp_path)
	Make(folder, calibrat3, share)
	calibrat3.toml = "second" # calibrated again, by a config without the setting
	assert Make(folder, calibrat3, "") == ""
	assert Names(share) == [NAME] and b"first" in (share / NAME / "calibration.toml").read_bytes()
	assert "; stored in the shared folder" not in Shown(folder)


def test_break_C6_one_that_could_not_even_wait_is_not_said_to_be_stored(tmp_path, calibrat3, share, monkeypatch):
	folder, real = Recorded(tmp_path), store.shutil.copyfile
	Make(folder, calibrat3, share)
	calibrat3.toml = "second"

	def full(src, dst, **k):
		if str(dst).startswith(store.Outbox()):
			raise OSError(errno.ENOSPC, "No space left on device")
		return real(src, dst, **k)
	monkeypatch.setattr(store.shutil, "copyfile", full)
	assert Make(folder, calibrat3, share).startswith("NOT stored in the shared folder")
	assert "; stored in the shared folder" not in Shown(folder)


def test_break_C6_the_panel_says_so_when_one_could_not_even_wait(tmp_path, calibrat3, share, monkeypatch):
	folder, real = Recorded(tmp_path), store.shutil.copyfile

	def full(src, dst, **k):
		if str(dst).startswith(store.Outbox()):
			raise OSError(errno.ENOSPC, "No space left on device")
		return real(src, dst, **k)
	monkeypatch.setattr(store.shutil, "copyfile", full)

	class Log:
		def Say(self, text):
			pass

		def Progress(self, text, fraction):
			pass
	state, text = post.StepCalibrate(folder, {"calibrate": {"calibrat3": calibrat3.folder}, "store_calibrations": str(share)},
		Log())
	assert Names(share) == [] and store.Waiting() == []
	said = Shown(folder, text, state) + " ".join(t for level, t in store.Lines(str(share)) if level == "warn")
	assert "not stored" in said.lower(), said


def test_break_C4_one_refused_after_its_recordings_folder_was_renamed_is_marked(tmp_path, calibrat3, share):
	folder = Recorded(tmp_path)
	written = json.loads(open(os.path.join(folder, "session.json")).read())
	written["written"]["start"] = "2026-12-29T14:30:07-05:00" # the cameras were ready 2 s after the folder was made
	with open(os.path.join(folder, "session.json"), "w") as f:
		json.dump(written, f)
	Make(folder, calibrat3, share)
	renamed = os.path.join(os.path.dirname(folder), "calibration_december")
	os.rename(folder, renamed)
	calibrat3.fails = "too few views"
	text = Make(renamed, calibrat3, share)
	assert Good(share) == [], text


def test_break_C4_an_older_refusal_does_not_drop_a_newer_good_one_that_waits(tmp_path, calibrat3, share, monkeypatch):
	# The recording was copied with a refused calibration, then calibrated well here: --store-only on the copy
	folder, copy, clock = Recorded(tmp_path), Recorded(tmp_path, where="copy"), Clock()
	calibrat3.fails = "too few views"
	monkeypatch.setattr(calibrate, "Stamp", lambda: "2026-12-29T15:00:00-05:00")
	calibrate.Calibrate(copy, calibrat3.folder, say=lambda t: None)
	os.rename(share.parent, tmp_path / "unplugged")
	calibrat3.fails = None
	monkeypatch.setattr(calibrate, "Stamp", lambda: "2026-12-29T16:00:00-05:00")
	Make(folder, calibrat3, share, clock)
	calibrate.Main([copy, "--store-only", "--store", str(share)])
	os.rename(tmp_path / "unplugged", share.parent)
	store.Push()
	assert Good(share) == [NAME]


def test_break_C4_C7_one_refused_on_another_computer_while_it_waited_here_is_not_stored_as_good(tmp_path, calibrat3, share,
		monkeypatch):
	folder, clock = Recorded(tmp_path), Clock()
	monkeypatch.setattr(calibrate, "Stamp", lambda: "2026-12-29T15:00:00-05:00")
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "computer 1"))
	os.rename(share.parent, tmp_path / "unplugged") # not connected on this one only
	Make(folder, calibrat3, share, clock)
	os.rename(tmp_path / "unplugged", share.parent)
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "computer 2"))
	calibrat3.fails = "too few views"
	monkeypatch.setattr(calibrate, "Stamp", lambda: "2026-12-29T16:00:00-05:00")
	Make(folder, calibrat3, share, clock)
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "computer 1"))
	store.Push()
	assert Good(share) == []


@POSIX
def test_break_live_calibration_reached_by_another_path_is_refused_too(tmp_path, calibrat3, share):
	os.symlink(share, tmp_path / "calibrations")
	session.Config(Config(tmp_path, share, more="live: {{model: none, calibration: {}}}\n".format(json.dumps(str(tmp_path /
		"calibrations")))))
	# The config's check compares the two as they are written, so as never to wait for a share: that a folder is the shared one
	# is known by what is in it, where live tracking looks for its calibration
	Make(Recorded(tmp_path), calibrat3, share)
	where = str(tmp_path / "calibrations")
	with pytest.raises(session.SessionError, match="a shared folder with every rig's calibrations"):
		session.LiveCalibration(where)
	level, text = panel.CalibrationCheck(where)
	assert level == "block" and "a shared folder with every rig's calibrations" in text
	one = os.path.join(where, NAME, "calibration.toml") # one of them, chosen by a person
	assert session.LiveCalibration(one) == one


def test_break_C4_one_stored_by_hand_then_refused_by_hand_is_marked(tmp_path, calibrat3, share, capsys):
	# A recording whose config names no share. campy-calibrate's own message offers --store-only --store <folder>
	folder = Recorded(tmp_path)
	args = [folder, "--calibrat3", calibrat3.folder]
	assert calibrate.Main(args) == 0
	assert calibrate.Main([folder, "--store-only", "--store", str(share)]) == 0
	calibrat3.fails = "too few views"
	assert calibrate.Main(args + ["--force"]) == 1
	assert Good(share) == [], capsys.readouterr().out


def test_break_C1_the_same_calibration_again_by_hand_changes_nothing(tmp_path, calibrat3, share, capsys):
	folder = Recorded(tmp_path)
	Make(folder, calibrat3, {"to": str(share), "rig": "box-4"}) # by the panel, whose config names the rig
	assert calibrate.Main([folder, "--store-only", "--store", str(share)]) == 0
	assert Names(share) == ["box-4_2026-12-29_14-30-05"]


def test_break_C6_a_config_that_cannot_be_read_here_is_not_said_to_name_no_share(tmp_path, calibrat3, share, capsys):
	folder = Recorded(tmp_path)
	calibrate.Calibrate(folder, calibrat3.folder, say=lambda t: None)
	os.makedirs(os.path.join(folder, "logs"))
	with open(os.path.join(folder, "logs", "session-config.yaml"), "w") as f: # by a newer campy, with a setting more
		f.write("numCams: 2\ncameraMake: emu\npost:\n  store_calibrations: {}\n  a_newer_setting: 1\n".format(json.dumps(str(
			share))))
	calibrate.Main([folder, "--store-only"])
	assert "config names none" not in capsys.readouterr().out


def test_break_C5_a_share_that_never_answers_does_not_keep_another_from_its_calibrations(tmp_path, calibrat3, share,
		monkeypatch):
	# The lab moved to a new server; one calibration still waits for the old one, a hard NFS mount that hangs
	old, answer, real = tmp_path / "old server", threading.Event(), os.path.isdir

	def isdir(path):
		if str(path) == str(old):
			answer.wait(30)
		return real(path)
	monkeypatch.setattr(os.path, "isdir", isdir)
	try:
		Make(Recorded(tmp_path, where="before"), calibrat3, old, Clock(), wait_s=0)
		text = Make(Recorded(tmp_path), calibrat3, share, Clock()) # until its own copy ends: not the old one's
		assert Good(share) == [NAME], text
	finally:
		answer.set()
		for t in threading.enumerate():
			if t.name == "campy shared calibrations":
				t.join(30)


def test_break_C6_one_that_waits_already_from_another_folder_is_said_to_wait(tmp_path, calibrat3, share, capsys):
	# The share away; the recording's folder is renamed (or copied, and deleted here), then stored by hand from there
	folder = Recorded(tmp_path)
	os.rename(share.parent, tmp_path / "unplugged")
	Make(folder, calibrat3, share)
	os.rename(folder, folder + "_good")
	capsys.readouterr()
	code = calibrate.Main([folder + "_good", "--store-only", "--store", str(share)])
	out = capsys.readouterr().out
	assert "not in the shared folder yet" in out.lower(), (code, out)


# ------------------------------------------------------------------ held

class Killed(BaseException):
	pass


def Whole(share):
	for name in Names(share):
		if name.startswith("."):
			continue
		there = share / name
		said, summary = store.ReadJson(str(there / "stored.json")), store.ReadJson(str(there / "calibration_summary.json"))
		assert said and summary, name
		if (there / "calibration.toml").exists():
			assert set(AGAIN) <= set(Names(there)) and summary["ok"] is True
			assert store.Sha256(str(there / "calibration.toml")) == said["calibration_sha256"]


@pytest.mark.parametrize("refuse", [False, True])
def test_held_killed_at_every_step_then_tried_again(tmp_path, calibrat3, share, monkeypatch, refuse):
	folder, real, count = Recorded(tmp_path), {n: getattr(os, n) for n in ("replace", "mkdir", "chmod", "rename")}, 0
	copyfile = copycheck.shutil.copyfile
	if refuse:
		Make(folder, calibrat3, share)
		calibrat3.fails = "too few views"
	summary = calibrate.Calibrate(folder, calibrat3.folder, say=lambda t: None, force=True)
	store.Queue(folder, summary, store.Options(str(share)), Clock()())
	left = [0]

	def Wrap(f, after):
		def call(*a, **k):
			if after:
				out = f(*a, **k)
			left[0] -= 1
			if left[0] == 0:
				raise Killed()
			return out if after else f(*a, **k)
		return call
	for after in (False, True):
		for n in range(1, 60):
			with monkeypatch.context() as m:
				for name, f in real.items():
					m.setattr(os, name, Wrap(f, after))
				m.setattr(copycheck.shutil, "copyfile", Wrap(copyfile, after))
				left[0] = n
				try:
					store.Push(Clock())
				except Killed:
					count += 1
			Whole(share)
	store.Push(Clock())
	Whole(share)
	assert count > 3 and store.Waiting() == [] and Names(share) == [NAME]
	assert (Good(share) == []) == refuse


def Computer(status, folder, toml, share, start):
	os.environ["CAMPY_STATUS_DIR"] = status
	with open(os.path.join(folder, "calibration.toml"), "w") as f:
		f.write(toml)
	with open(os.path.join(folder, "calibration_summary.json"), "w") as f:
		json.dump({"ok": True, "made": "2026-12-29T15:00:00-05:00", "cameras": {}}, f)
	with open(os.path.join(folder, "board.toml"), "w") as f:
		f.write("board_x = 14\n")
	start.wait()
	store.Keep(folder, store.ReadJson(os.path.join(folder, "calibration_summary.json")), share, say=lambda t: None, wait_s=60)
	assert not [i for i in store.Waiting() if store.Same(i["folder"], folder)] # (others' may be waiting: put there since)


@pytest.mark.parametrize("computers", ["one", "several"])
@pytest.mark.parametrize("same", [False, True])
def test_held_many_at_once_on_one_computer_or_several(tmp_path, share, computers, same):
	at_once, n = multiprocessing.get_context("spawn"), 6
	start = at_once.Barrier(n)
	folders = [Recorded(tmp_path, where="r{}".format(i)) for i in range(n)]
	all_ = [at_once.Process(target=Computer, args=(str(tmp_path / ("s" if computers == "one" else "s{}".format(i))), folders[i],
		"toml {}".format(0 if same else i), str(share), start)) for i in range(n)]
	for p in all_:
		p.start()
	for p in all_:
		p.join(100)
	assert [p.exitcode for p in all_] == [0] * n
	Whole(share)
	assert len(Names(share)) == (1 if same else n) and all(x.startswith(NAME) for x in Names(share))


@POSIX
def test_held_a_read_only_share_and_a_full_one(tmp_path, calibrat3, share, monkeypatch):
	real = os.mkdir

	def mkdir(path, *a, **k):
		if str(path).startswith(str(share)):
			raise OSError(errno.EROFS, "Read-only file system")
		return real(path, *a, **k)
	clock = Clock()
	with monkeypatch.context() as m:
		m.setattr(os, "mkdir", mkdir)
		assert "Read-only" in Make(Recorded(tmp_path), calibrat3, share, clock)
	copyfile = copycheck.shutil.copyfile

	def full(src, dst, **k):
		if str(dst).startswith(str(share)) and "stored.json" in str(dst):
			raise OSError(errno.ENOSPC, "No space left on device")
		return copyfile(src, dst, **k)
	with monkeypatch.context() as m:
		m.setattr(copycheck.shutil, "copyfile", full)
		clock.t += 300
		store.Watch(now=clock).Step()
		assert Names(share) == [] and "No space" in store.Waiting()[0]["problem"]
	clock.t += 300
	store.Watch(now=clock).Step()
	assert Good(share) == [NAME]


def test_held_refused_from_a_copy_of_the_recording_elsewhere_marks_it(tmp_path, calibrat3, share, monkeypatch):
	Make(Recorded(tmp_path), calibrat3, share)
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "computer 2"))
	calibrat3.fails = "too few views"
	Make(Recorded(tmp_path, where="copy"), calibrat3, {"to": str(share), "rig": "analysis"})
	assert Good(share) == []


def test_held_good_refused_good_while_the_share_is_away(tmp_path, calibrat3, share):
	folder, clock = Recorded(tmp_path), Clock()
	os.rename(share.parent, tmp_path / "unplugged")
	for toml, fails in (("first", None), ("second", "too few views"), ("third", None)):
		calibrat3.toml, calibrat3.fails = toml, fails
		Make(folder, calibrat3, share, clock)
		clock.t += 60
	os.rename(tmp_path / "unplugged", share.parent)
	store.Push(clock)
	assert Good(share) == [NAME] and b"third" in (share / NAME / "calibration.toml").read_bytes()


@pytest.mark.parametrize("at", ["board.toml", "stored.json", "its name"])
def test_held_refused_while_it_is_being_copied_to_a_slow_share(tmp_path, calibrat3, share, monkeypatch, at):
	folder, clock, copyfile, replace, once = Recorded(tmp_path), Clock(), copycheck.shutil.copyfile, os.replace, []

	def refuse(): # by campy-calibrate by hand, in another process: the lock is held here
		if not once:
			once.append(1)
			calibrat3.fails = "too few views"
			summary = calibrate.Calibrate(folder, calibrat3.folder, say=lambda t: None, force=True)
			store.Queue(folder, summary, store.Options(str(share)), clock() + 60)
			assert store.Push(clock) is False

	def copy(src, dst, **k):
		if str(dst).startswith(str(share)) and at in str(dst):
			refuse()
		return copyfile(src, dst, **k)

	def rename(src, dst, **k):
		if at == "its name" and str(dst) == str(share / NAME):
			refuse()
		return replace(src, dst, **k)
	monkeypatch.setattr(copycheck.shutil, "copyfile", copy)
	monkeypatch.setattr(os, "replace", rename)
	Make(folder, calibrat3, share, clock)
	assert once and store.Push(clock) and store.Waiting() == []
	assert Good(share) == [] and not [n for n in Names(share) if n.startswith(".")]
