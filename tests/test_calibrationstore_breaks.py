"""
What a red team found in campy/calibrationstore.py on 29 December 2026, before it was merged: each test_break_* failed then,
where a promise of its docstring or of docs/calibration.md ("Stored for everyone: one shared folder") didn't hold, and is fixed
since; each test_held_* is an attack that it withstood. And what a second one found in those fixes on 30 December ("Which
folder, and is it there?").
"""

import errno
import glob
import json
import multiprocessing
import os
import shlex
import shutil
import subprocess
import sys
import threading

import pytest

from campy import calibrate, calibrationstore as store, copycheck, panel, post, session
from test_calibrationstore import AGAIN, Clock, Make, Names, POSIX, Read, Recorded, calibrat3, connected, share # noqa: F401 (fixtures)

NAME = "rig-a_2026-12-29_14-30-05"
NOT_ROOT = pytest.mark.skipif(sys.platform == "win32" or not hasattr(os, "geteuid") or os.geteuid() == 0,
	reason="permission bits, which root passes over")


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
	# It waited for the wrong one still, and the panel went on warning of it for good. Whether that one is wrong, or a share that
	# was never connected yet, campy can't tell (30 December 2026): the config says it, or the person
	store.Watch(now=Clock(store.time.time() + store.RETRY_S), setting=lambda: str(share)).Step()
	assert store.Waiting() == [], store.Lines(str(share))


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


@pytest.mark.usefixtures("connected")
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


# ------------------------------------------------------------------ which folder, and is it there? (30 December 2026)

LATER, OTHER = "rig-a_2026-12-30_09-00-00", "rig-a_2026-12-28_09-00-00"


def Ended():
	for t in threading.enumerate():
		if t.name == "campy shared calibrations":
			t.join(60)


def Back(share, clock, setting=None):
	"""The share is connected again, and the panel, its config naming setting, tries what waits."""
	Ended()
	os.rename(share.parent.parent / "unplugged", share.parent)
	clock.t += store.RETRY_S
	store.Watch(now=clock, setting=lambda: str(setting or share)).Step()


def Folder(tmp_path, name="usb"):
	(tmp_path / name).mkdir()
	return tmp_path / name


def OnItsOwnDisk(monkeypatch, *folders):
	"""The shared folder is on this computer's own disk only where it leads to one of folders (a link stands for a mount)."""
	monkeypatch.setattr(store, "OwnDisk", lambda to: os.path.realpath(to) in [os.path.realpath(f) for f in folders])


def test_break_C5_what_waits_for_a_share_that_is_away_is_not_sent_where_another_is_stored_by_hand(tmp_path, calibrat3, share):
	clock, usb = Clock(), Folder(tmp_path)
	Make(Recorded(tmp_path), calibrat3, share, clock)
	os.rename(share.parent, tmp_path / "unplugged")
	calibrat3.toml = "second"
	Make(Recorded(tmp_path, name="2026-12-30_09-00-00_calibration", seed=1), calibrat3, share, clock)
	calibrat3.toml = "third"
	other = Recorded(tmp_path, name="2026-11-01_09-00-00_calibration", seed=2, where="old")
	calibrate.Calibrate(other, calibrat3.folder, say=lambda t: None)
	assert calibrate.Main([other, "--store-only", "--store", str(usb)]) == 0
	Back(share, clock)
	assert Good(share) == [NAME, LATER] and Good(usb) == ["rig-a_2026-11-01_09-00-00"] and store.Waiting() == []


@pytest.mark.parametrize("kind", ["store", "refuse"])
def test_break_what_waits_for_a_share_that_was_found_before_waits_for_that_one_when_the_config_names_another(tmp_path, calibrat3,
		share, monkeypatch, kind):
	if kind == "refuse":
		monkeypatch.setattr(store, "OwnDisk", lambda to: False) # a connected share's; the other is on this computer's own disk
	folder, clock, new = Recorded(tmp_path), Clock(), Folder(tmp_path, "new server")
	Make(folder, calibrat3, share, clock)
	os.rename(share.parent, tmp_path / "unplugged")
	if kind == "store":
		calibrat3.toml = "second"
		Make(folder, calibrat3, share, clock)
	else: # of the one that is stored in the first share
		calibrat3.fails = "too few views"
		Make(folder, calibrat3, new, clock)
	clock.t += store.RETRY_S
	store.Watch(now=clock, setting=lambda: str(new)).Step() # the panel's config names the new one
	(item,) = store.Waiting()
	assert item["to"] == str(share) and Good(new) == []
	# That they wait for another one is said, and what to do if it never comes back
	((level, text),) = store.Lines(str(new))
	assert level == "warn" and "The config names {} now, and what waits for {} goes on waiting".format(new, share) in text
	assert "The config names" not in store.Lines(str(share))[0][1]
	Back(share, clock, setting=new)
	assert Good(share) == ([NAME, NAME + "_2"] if kind == "store" else []) and store.Waiting() == []


def Command(text):
	"""The campy-calibrate command that campy gives at the end of text, run as it is given."""
	assert calibrate.Main(shlex.split(text[text.index("campy-calibrate ") + len("campy-calibrate "):], posix=os.sep == "/")) == 0


@POSIX
def test_after_a_move_to_a_new_server_the_panels_command_sends_what_waits_there(tmp_path, calibrat3, share, capsys):
	# The owner's choice, 1 January 2027: what waits for a folder that campy found before goes on waiting for it, until a
	# person says that it is gone. One to be stored, and a refusal; the first one's recording is deleted meanwhile
	folder, clock, new = Recorded(tmp_path), Clock(), Folder(tmp_path, "new server")
	Make(folder, calibrat3, share, clock)
	shutil.copytree(share / NAME, new / NAME) # the lab copied everything there
	os.rename(share.parent, tmp_path / "gone for good")
	later = Recorded(tmp_path, name="2026-12-30_09-00-00_calibration", seed=1)
	Make(later, calibrat3, share, clock)
	shutil.rmtree(later)
	calibrat3.fails = "too few views"
	Make(folder, calibrat3, share, clock)
	store.Watch(now=clock, setting=lambda: str(new)).Step()
	Ended()
	((level, text),) = store.Lines(str(new))
	assert level == "warn" and str(share) in text and Good(new) == [NAME] and len(store.Waiting()) == 2
	capsys.readouterr()
	Command(text)
	said = capsys.readouterr().out
	assert "{}: stored in {} (which is on this computer's own disk: is the share connected?)\n".format(LATER, new / LATER) in said
	assert "{}: not good enough, and said so in {} (which".format(NAME, new / NAME) in said
	assert Good(new) == [LATER] and store.Waiting() == [] and store.Lines(str(new))[0][0] != "warn" or "own disk" in store.Lines(
		str(new))[0][1]
	assert calibrate.Main([str(share), "--move-waiting-to", str(new)]) == 1 # nothing waits for it any more
	assert "Nothing waits on this computer for {}".format(share) in capsys.readouterr().out
	for wrong, said in (("not/a/whole/path", "is not a whole path"), ("", "name the shared folder that they go to")):
		with pytest.raises(SystemExit):
			calibrate.Main([str(share), "--move-waiting-to", wrong])
		assert said in capsys.readouterr().err


@POSIX
@pytest.mark.parametrize("lab", ["R&D", "Smith's", "lab (old)"])
def test_the_command_given_reaches_campy_whole_in_a_terminal(tmp_path, calibrat3, lab):
	old, new, clock = tmp_path / lab / "calibrations", Folder(tmp_path, "new"), Clock()
	old.mkdir(parents=True)
	Make(Recorded(tmp_path), calibrat3, old, clock)
	shutil.rmtree(old.parent)
	Make(Recorded(tmp_path, name="2026-12-30_09-00-00_calibration", seed=1), calibrat3, old, clock)
	((_, text),) = store.Lines(str(new))
	command = text[text.rindex("campy-calibrate "):]
	said = subprocess.run(["sh", "-c", command.replace("campy-calibrate", "printf '%s\\n'", 1)], capture_output=True, text=True).stdout
	assert said.splitlines() == [str(old), "--move-waiting-to", str(new)], command
	Command(text[text.rindex("campy-calibrate "):])
	assert Good(new) == [LATER] and store.Waiting() == []


@pytest.mark.parametrize("platform, path, given", [("win32", "Z:\\", "Z:\\"), ("win32", r"\\server\lab$\cal", r"\\server\lab$\cal"),
	("win32", "D:\\R&D data\\", '"D:\\R&D data"'), ("win32", "D:\\R&D", '"D:\\R&D"'), ("linux", "/mnt/lab/", "/mnt/lab"),
	("linux", "/", "/"), ("linux", "/mnt/a b", "'/mnt/a b'")])
def test_the_command_is_given_as_a_terminal_takes_it(monkeypatch, platform, path, given):
	monkeypatch.setattr(store.sys, "platform", platform)
	assert store.MoveCommand(path, "<the right one>") == "campy-calibrate {} --move-waiting-to <the right one>".format(given)


def test_a_move_that_a_full_disk_stops_says_so(tmp_path, calibrat3, share, monkeypatch, capsys):
	usb = Folder(tmp_path)
	os.rename(share.parent, tmp_path / "unplugged")
	Make(Recorded(tmp_path), calibrat3, share)

	def full(path, content):
		raise OSError(errno.ENOSPC, "No space left on device")
	capsys.readouterr()
	with monkeypatch.context() as m:
		m.setattr(store, "Write", full)
		assert calibrate.Main([str(share), "--move-waiting-to", str(usb)]) == 1
	said = capsys.readouterr().out
	assert "Not all moved: OSError" in said and "No space left" in said and "Close its panel" not in said
	assert [i["to"] for i in store.Waiting()] == [str(share)]


def test_a_move_while_another_campy_is_at_that_folder_says_so(tmp_path, calibrat3, share, monkeypatch, capsys):
	usb = Folder(tmp_path)
	os.rename(share.parent, tmp_path / "unplugged")
	Make(Recorded(tmp_path), calibrat3, share)
	lock = post.CopyLock(os.path.join(store.Outbox(), store.Digest(str(share)))) # the panel's, held by a share that hangs
	assert lock.Take("a test")
	capsys.readouterr()
	monkeypatch.setattr(store.time, "sleep", lambda s: None)
	try:
		assert calibrate.Main([str(share), "--move-waiting-to", str(usb)]) == 1
	finally:
		lock.Release()
	assert "Not all moved: another campy on this computer is trying {} just now: close its panel".format(share) in \
		capsys.readouterr().out
	assert [i["to"] for i in store.Waiting()] == [str(share)]


def test_what_waits_goes_on_waiting_for_the_new_one_when_that_is_not_there_either(tmp_path, calibrat3, share, capsys):
	clock, new = Clock(), tmp_path / "new server" / "calibrations"
	Make(Recorded(tmp_path, seed=3, name="2026-12-01_09-00-00_calibration"), calibrat3, share, clock)
	os.rename(share.parent, tmp_path / "gone for good")
	Make(Recorded(tmp_path), calibrat3, share, clock)
	assert calibrate.Main([str(share) + os.sep, "--move-waiting-to", str(new)]) == 0
	assert "{}: waits for {}: it can't be reached".format(NAME, new) in capsys.readouterr().out
	new.mkdir(parents=True)
	clock.t = store.time.time() + store.RETRY_S
	store.Watch(now=clock).Step()
	assert Good(new) == [NAME] and store.Waiting() == []


def test_a_wrong_folder_on_this_computers_own_disk_that_was_stored_in_traps_nothing(tmp_path, calibrat3, share):
	# A mistyped address that happened to exist: found, and then deleted. What came after follows the corrected config
	clock, wrong = Clock(), share.parent / "calibratoins"
	wrong.mkdir()
	Make(Recorded(tmp_path), calibrat3, wrong, clock)
	shutil.rmtree(wrong)
	assert "there is no such folder" in Make(Recorded(tmp_path, name="2026-12-30_09-00-00_calibration", seed=1), calibrat3, wrong,
		clock)
	assert "The config names" not in store.Lines(str(share))[0][1] # it goes by itself
	clock.t += store.RETRY_S
	store.Watch(now=clock, setting=lambda: str(share)).Step()
	assert Good(share) == [LATER] and store.Waiting() == []


@POSIX
def test_a_shared_folder_made_again_on_this_computers_own_disk_traps_nothing(tmp_path, calibrat3, share):
	# campy can't tell it from what an unconnected share leaves (test_break_C4_a_refusal_while_the_share_is_not_mounted)
	folder = Recorded(tmp_path)
	Make(folder, calibrat3, share)
	os.rename(share, tmp_path / "set aside")
	share.mkdir()
	calibrat3.toml = "second"
	text = Make(folder, calibrat3, share)
	assert "the folder that is there is another one" in text and Good(share) == []
	((_, line),) = store.Lines(str(share))
	Command(store.Waiting()[0]["problem"])
	assert "--move-waiting-to {}".format(share) in line and Good(share) == [NAME] and store.Waiting() == []


@POSIX
def test_a_share_moved_for_good_to_this_computers_own_disk_traps_nothing(tmp_path, calibrat3, monkeypatch):
	share, server, own = tmp_path / "calibrations", Folder(tmp_path, "server"), Folder(tmp_path, "own")
	OnItsOwnDisk(monkeypatch, own)
	os.symlink(server, share)
	folder = Recorded(tmp_path)
	Make(folder, calibrat3, share)
	shutil.copytree(server, own, dirs_exist_ok=True)
	os.remove(share)
	os.symlink(own, share)
	calibrat3.fails = "too few views"
	assert "the share isn't connected" in Make(folder, calibrat3, share) and Good(own) == [NAME]
	Command(store.Waiting()[0]["problem"])
	assert Good(own) == [] and store.Waiting() == []
	calibrat3.fails, calibrat3.toml = None, "second"
	Make(folder, calibrat3, share) # and from then on it is the one
	assert Good(own) == [NAME + "_2"] and store.Waiting() == []


@POSIX
@pytest.mark.parametrize("what", ["to be stored", "a refusal"])
@pytest.mark.parametrize("known", ["a share was connected there", "it is another folder, and empty"])
def test_break_C4_an_unconnected_shares_empty_folder_is_known_whatever_disk_it_is_on(tmp_path, calibrat3, monkeypatch, known, what):
	# campy took any folder that isn't on ~/.campy's own disk for the share: where /home is a disk of its own, so was /mnt's
	share, server, left, clock = tmp_path / "calibrations", Folder(tmp_path, "server"), Folder(tmp_path, "mount point"), Clock()
	monkeypatch.setattr(store, "OwnDisk", lambda to: False)
	if known.startswith("a share"):
		real = os.path.ismount
		monkeypatch.setattr(os.path, "ismount", lambda path: path == os.path.realpath(server) or real(path))
		(left / "something").mkdir()
	before = Names(left)

	def Mount(folder):
		if os.path.lexists(share):
			os.remove(share)
		os.symlink(folder, share)
	Mount(server)
	folder = Recorded(tmp_path)
	Make(folder, calibrat3, share, clock)
	Mount(left)
	if what == "a refusal":
		calibrat3.fails = "too few views"
	else:
		calibrat3.toml, folder = "second", Recorded(tmp_path, name="2026-12-30_09-00-00_calibration", seed=1)
	assert "the share isn't connected" in Make(folder, calibrat3, share, clock) and Names(left) == before
	assert store.Lines(str(share))[0][0] == "warn"
	Mount(server)
	clock.t += store.RETRY_S
	store.Watch(now=clock).Step()
	assert Good(server) == ([] if what == "a refusal" else [NAME, LATER]) and store.Waiting() == []


@POSIX
def test_held_a_share_emptied_by_a_person_is_still_the_one(tmp_path, calibrat3, share, monkeypatch):
	monkeypatch.setattr(store, "OwnDisk", lambda to: False)
	folder = Recorded(tmp_path)
	Make(folder, calibrat3, share)
	shutil.rmtree(share / NAME)
	Make(folder, calibrat3, share)
	assert Good(share) == [NAME] and store.Waiting() == []


@POSIX
@pytest.mark.parametrize("disks, own", [({"status": 1, "/": 1, "to": 1}, True), ({"status": 1, "/": 2, "to": 2}, True), ({"status": 1,
	"/": 2, "to": 3}, False), ({"status": 1, "/": 2, "to": 1}, True)])
def test_a_mount_point_is_on_this_computers_own_disk_also_when_home_folders_are_on_another(tmp_path, monkeypatch, disks, own):
	monkeypatch.setattr(copycheck, "Device", lambda path: disks["status" if path == store.Outbox() else "to" if path == str(
		tmp_path) else "/"])
	assert store.OwnDisk(str(tmp_path)) is own


def test_on_windows_the_drive_that_campy_is_started_in_says_nothing_of_the_share(tmp_path, monkeypatch):
	# There "\\" is the current drive's root: started in the share's own drive, campy took that for the computer's own disk
	asked = []
	monkeypatch.setattr(copycheck, "Device", lambda path: asked.append(str(path)) or len(asked))
	monkeypatch.setattr(store.sys, "platform", "win32")
	assert store.OwnDisk(str(tmp_path)) is False and set(asked) == {store.Outbox(), str(tmp_path)}


@pytest.mark.usefixtures("connected")
def test_a_share_that_is_gone_from_beside_others_is_only_away(tmp_path, calibrat3, share):
	# Its mount point went with it (/media/<user>, /Volumes), and what is beside it is there still
	clock, new = Clock(), Folder(share.parent, "another")
	Make(Recorded(tmp_path), calibrat3, share, clock)
	os.rename(share, tmp_path / "away")
	Make(Recorded(tmp_path, name="2026-12-30_09-00-00_calibration", seed=1), calibrat3, share, clock)
	clock.t += store.RETRY_S
	store.Watch(now=clock, setting=lambda: str(new)).Step()
	assert [i["to"] for i in store.Waiting()] == [str(share)] and Names(new) == []


def test_break_C5_one_stored_by_hand_elsewhere_still_goes_to_the_share_it_waits_for(tmp_path, calibrat3, share, capsys):
	# Also when this computer never found that share yet: its address may be right
	folder, clock, usb = Recorded(tmp_path), Clock(), Folder(tmp_path)
	os.rename(share.parent, tmp_path / "unplugged")
	Make(folder, calibrat3, share, clock)
	assert calibrate.Main([folder, "--store-only", "--store", str(usb)]) == 0
	said = capsys.readouterr().out
	assert "Stored in {}, and not in the other shared folder yet. {}: it can't be reached".format(usb / NAME, share) in said
	assert "; stored in {}, and not in".format(usb / NAME) in Shown(folder)
	Back(share, clock)
	assert Good(share) == Good(usb) == [NAME] and store.Waiting() == []
	assert Shown(folder).endswith("; " + store.Said(folder)) and "yet" not in Shown(folder)


def test_break_C5_a_recording_never_checked_stored_by_hand_elsewhere_still_goes_to_the_share_too(tmp_path, calibrat3, share):
	folder, usb, wrong = Recorded(tmp_path), Folder(tmp_path), share.parent / "calibratoins"
	assert calibrate.Main([folder, "--store-only", "--store", str(wrong)]) == 0
	assert [i["to"] for i in store.Waiting()] == [str(wrong)]
	assert calibrate.Main([str(wrong), "--move-waiting-to", str(usb)]) == 0 # a mistyped one, put right by hand
	assert store.Waiting() == [] and Names(usb) == [NAME]
	os.rename(share.parent, tmp_path / "unplugged")
	for to in (share, usb):
		assert calibrate.Main([folder, "--store-only", "--store", str(to)]) == 0
	assert [i["to"] for i in store.Waiting()] == [str(share)]
	Back(share, Clock(store.time.time()))
	assert Names(share) == Names(usb) == [NAME] and store.Waiting() == []


def test_break_C5_one_stored_by_hand_elsewhere_still_goes_to_a_share_that_was_never_connected_yet(tmp_path, calibrat3):
	# Its mount point is made as it is connected, beside others (/media/<user>, /Volumes): it only looks mistyped
	clock, media = Clock(), Folder(tmp_path, "media")
	usb, to = Folder(media, "usb"), media / "calibrations"
	folder = Recorded(tmp_path)
	Make(folder, calibrat3, to, clock)
	assert calibrate.Main([folder, "--store-only", "--store", str(usb)]) == 0
	assert "and not in the other shared folder yet. {}: there is no such folder".format(to) in store.Said(folder)
	to.mkdir()
	clock.t += store.RETRY_S
	store.Watch(now=clock, setting=lambda: str(to)).Step()
	assert Good(usb) == Good(to) == [NAME] and store.Waiting() == []


def Ledgers(fd):
	return os.fstat(fd).st_ino in [os.stat(path).st_ino for path in glob.glob(glob.escape(store.LedgerFile()) + ".*") if
		os.path.exists(path)]


def test_break_C8_a_full_disk_here_keeps_nothing_from_a_share_that_is_back(tmp_path, calibrat3, share, monkeypatch):
	clock, real = Clock(), os.fsync
	os.rename(share.parent, tmp_path / "unplugged")
	Make(Recorded(tmp_path), calibrat3, share, clock)
	mine = os.path.dirname(store.Outbox())

	def fsync(fd): # of what campy writes for itself here
		if os.fstat(fd).st_ino in [os.stat(p).st_ino for p in glob.glob(glob.escape(mine) + "/**/*.tmp", recursive=True) if
				os.path.exists(p)]:
			raise OSError(errno.ENOSPC, "No space left on device")
		return real(fd)
	with monkeypatch.context() as m:
		m.setattr(os, "fsync", fsync)
		Back(share, clock)
		Ended()
		assert Good(share) == [NAME] and len(store.Waiting()) == 1 # (it waits still, as it couldn't be noted)
	clock.t += store.RETRY_S
	store.Watch(now=clock).Step()
	assert Good(share) == Names(share) == [NAME] and store.Waiting() == []


def test_break_C5_a_refusal_waits_for_the_folder_that_has_what_was_refused_also_on_this_computers_own_disk(tmp_path, calibrat3,
		share, monkeypatch):
	# The computer that serves the folder to the others: it is renamed for a while, and the config names another beside it
	folder, clock, year = Recorded(tmp_path), Clock(), Folder(share.parent, "calibrations 2027")
	OnItsOwnDisk(monkeypatch, share)
	Make(folder, calibrat3, share, clock)
	os.rename(share, share.parent / "calibrations 2026")
	calibrat3.fails = "too few views"
	Make(folder, calibrat3, year, clock)
	clock.t += store.RETRY_S
	store.Watch(now=clock, setting=lambda: str(year)).Step()
	((level, text),) = store.Lines(str(year))
	assert level == "warn" and "1 refusal waits to be said there" in text and "--move-waiting-to" in text
	(item,) = store.Waiting() # beside one that goes by itself, it still has to be said
	assert "--move-waiting-to" in store.Elsewhere(str(share), {"to": str(year)}, [item, dict(item, bound=False)])
	assert store.Elsewhere(str(share), {"to": str(year)}, [dict(item, bound=False)]) == ""
	os.rename(share.parent / "calibrations 2026", share)
	clock.t += store.RETRY_S
	store.Watch(now=clock, setting=lambda: str(year)).Step()
	assert Good(share) == [] and store.Waiting() == []


@NOT_ROOT
@pytest.mark.parametrize("moved", [False, True])
def test_break_C2_what_was_tried_once_in_a_wrong_folder_is_not_trapped_there(tmp_path, calibrat3, share, moved):
	# It was there, and this user could not write into it; then it is put right: its name, its rights, and the config
	clock, wrong = Clock(), Folder(share.parent, "calibratoins")
	wrong.chmod(0o555)
	assert "ermission denied" in Make(Recorded(tmp_path), calibrat3, wrong, clock)
	wrong.chmod(0o755)
	if moved: # by hand, to one that is mistyped again
		shutil.rmtree(wrong)
		assert calibrate.Main([str(wrong), "--move-waiting-to", str(share.parent / "calibrtions")]) == 0
		assert [i["reached"] for i in store.Waiting()] == [False] # that was the other folder
		clock.t = store.time.time()
	else:
		wrong.rmdir()
	clock.t += store.RETRY_S
	store.Watch(now=clock, setting=lambda: str(share)).Step()
	assert Good(share) == [NAME] and store.Waiting() == []


@POSIX
def test_held_a_new_server_under_the_same_address_is_the_shared_folder_from_then_on(tmp_path, calibrat3, monkeypatch):
	share, old, new, real = tmp_path / "calibrations", Folder(tmp_path, "old"), Folder(tmp_path, "new"), os.path.ismount
	OnItsOwnDisk(monkeypatch)
	monkeypatch.setattr(os.path, "ismount", lambda path: str(path) in (os.path.realpath(old), os.path.realpath(new)) or real(path))
	os.symlink(old, share)
	Make(Recorded(tmp_path), calibrat3, share)
	share.unlink()
	os.symlink(new, share) # its folder is empty still
	calibrat3.toml = "second"
	Make(Recorded(tmp_path, name="2026-12-30_09-00-00_calibration", seed=1), calibrat3, share)
	assert Good(new) == [LATER] and store.Waiting() == []


def test_an_empty_folder_is_no_proof_that_what_should_be_in_it_does_not_exist(tmp_path):
	# A share's own, which isn't connected
	assert not store.Nowhere(str(tmp_path / "calibrations"))
	(tmp_path / "another").mkdir()
	assert store.Nowhere(str(tmp_path / "calibrations")) and not store.Nowhere(str(tmp_path / "another"))


def test_a_whole_copy_takes_a_damaged_ones_place_in_the_outbox(tmp_path, calibrat3, share):
	folder = Recorded(tmp_path)
	os.rename(share.parent, tmp_path / "unplugged")
	Make(folder, calibrat3, share)
	with open(os.path.join(store.Waiting()[0]["path"], "files", "calibration.toml"), "w"):
		pass
	Make(folder, calibrat3, share)
	assert [store.Intact(i) for i in store.Waiting()] == [True]


@POSIX
@pytest.mark.parametrize("now", ["away", "its empty folder is left"])
def test_a_share_that_an_earlier_campy_stored_in_was_found_too(tmp_path, calibrat3, monkeypatch, now):
	# Its ledger has what was stored, and no notes of the folders (found by the architect's review, 1 January 2027)
	share, server, left, new = tmp_path / "calibrations", Folder(tmp_path, "server"), Folder(tmp_path, "left"), Folder(tmp_path, "new")
	clock, folder = Clock(), Recorded(tmp_path)
	OnItsOwnDisk(monkeypatch, left)
	os.symlink(server, share)
	Make(folder, calibrat3, share, clock)
	store.Write(store.LedgerFile(), {"schema": 1, "stored": store.Stored()})
	share.unlink()
	if now != "away":
		os.symlink(left, share)
	calibrat3.fails = "too few views"
	Make(folder, calibrat3, share, clock)
	clock.t += store.RETRY_S
	store.Watch(now=clock, setting=lambda: str(new)).Step()
	assert [i["to"] for i in store.Waiting()] == [str(share)] and Names(new) == Names(left) == []
	if now != "away":
		share.unlink()
	os.symlink(server, share)
	clock.t += store.RETRY_S
	store.Watch(now=clock, setting=lambda: str(new)).Step()
	assert Good(server) == [] and store.Waiting() == []


@POSIX
@pytest.mark.parametrize("then", ["connected", "it is the shared one, by hand", "a good one is stored first"])
def test_a_first_refusal_waits_when_the_folder_may_be_an_unconnected_shares(tmp_path, calibrat3, monkeypatch, then):
	# The owner's choice, 1 January 2027: this computer never stored there. The refusal went into the empty folder left in the
	# share's place, and the calibration that it is about stayed good in the share
	share, server, left, clock = tmp_path / "calibrations", Folder(tmp_path, "server"), Folder(tmp_path, "left"), Clock()
	OnItsOwnDisk(monkeypatch, left)
	os.symlink(server, share)
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "computer 1"))
	Make(Recorded(tmp_path), calibrat3, share, clock)
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "computer 2"))
	share.unlink()
	os.symlink(left, share)
	calibrat3.fails = "too few views"
	assert "is the share connected?" in Make(Recorded(tmp_path, where="copy"), calibrat3, share, clock) and Names(left) == []
	assert store.Lines(str(share))[0][0] == "warn" and store.Known(str(share)) is None
	if then == "connected":
		share.unlink()
		os.symlink(server, share)
		clock.t += store.RETRY_S
		store.Watch(now=clock).Step()
		assert Good(server) == [] and "REFUSED.txt" in Names(server / NAME)
	elif then.startswith("it is"):
		Command(store.Waiting()[0]["problem"])
		assert Names(left) == [NAME] and "REFUSED.txt" in Names(left / NAME)
	else: # stored, and said, as before: then this folder is the one
		calibrat3.fails = None
		Make(Recorded(tmp_path, name="2026-12-30_09-00-00_calibration", seed=1), calibrat3, share, clock)
		clock.t += store.RETRY_S
		store.Watch(now=clock).Step()
		assert Good(left) == [LATER] and "REFUSED.txt" in Names(left / NAME)
	assert store.Waiting() == []


def test_a_folder_that_is_not_there_is_not_noted_as_found_by_hand(tmp_path, calibrat3, share):
	os.rename(share.parent, tmp_path / "unplugged")
	Make(Recorded(tmp_path), calibrat3, share)
	calibrate.Main([str(share), "--move-waiting-to", str(share)])
	assert store.Known(str(share)) is None and len(store.Waiting()) == 1


def test_the_ledger_keeps_the_last_ones(monkeypatch):
	monkeypatch.setattr(store, "KEEP", 3)
	for n in range(5):
		store.Record({"kind": "store", "to": "/share", "at": n})
	assert [e["at"] for e in store.Stored()] == [2, 3, 4]


def test_break_C4_two_shared_folders_stored_into_at_once_both_note_it(tmp_path, calibrat3, monkeypatch):
	# The ledger's lock was named by its file's id, and each write makes it a new file: two could write at once, and one's note
	# was lost. What wasn't noted is not marked when its recording is refused later
	shares, clock, real = [tmp_path / name / "calibrations" for name in ("a", "b")], Clock(), os.fsync
	for n in range(6):
		calibrat3.toml = "number {}".format(n)
		Make(Recorded(tmp_path, name="2026-12-1{}_09-00-00_calibration".format(n), seed=n + 1), calibrat3, shares[n % 2], clock)
	Ended()
	for to in shares:
		to.mkdir(parents=True)

	def fsync(fd): # a busy disk
		if Ledgers(fd):
			threading.Event().wait(0.1)
		return real(fd)
	monkeypatch.setattr(os, "fsync", fsync)
	clock.t += store.RETRY_S
	store.Watch(now=clock).Step()
	Ended()
	assert [len(Good(to)) for to in shares] == [3, 3] and store.Waiting() == [] and len(store.Stored()) == 6
	assert all(store.Known(str(to)) for to in shares)


@pytest.mark.usefixtures("connected")
def test_break_C4_a_refusal_marks_one_that_is_there_though_noting_it_failed(tmp_path, calibrat3, share, monkeypatch):
	# This computer's disk was full just as the calibration had been stored; then it is refused, the config naming another folder
	folder, usb, real = Recorded(tmp_path), Folder(tmp_path), os.fsync

	def fsync(fd):
		if Good(usb) and Ledgers(fd):
			raise OSError(errno.ENOSPC, "No space left on device")
		return real(fd)
	with monkeypatch.context() as m:
		m.setattr(os, "fsync", fsync)
		assert "No space left" in Make(folder, calibrat3, usb)
	assert Good(usb) == [NAME] and len(store.Waiting()) == 1
	calibrat3.fails = "too few views"
	Make(folder, calibrat3, share)
	assert Good(usb) == Good(share) == [] and "REFUSED.txt" in Names(usb / NAME) and store.Waiting() == []


@POSIX
def test_held_an_entry_that_nobody_can_open_does_not_keep_the_others_from_the_share(tmp_path, calibrat3, share):
	os.symlink(share / "loop", share / "loop")
	folder = Recorded(tmp_path)
	Make(folder, calibrat3, share)
	assert (share / NAME / "calibration.toml").exists() and store.Waiting() == []
	calibrat3.fails = "too few views"
	assert "this user may not: loop" in Make(folder, calibrat3, share) and "REFUSED.txt" in Names(share / NAME)


def test_held_a_mistyped_folder_that_was_made_meanwhile_gets_what_waits_for_it(tmp_path, calibrat3, share):
	# campy said "make it, or correct" the config: it was made, and the same calibration was stored elsewhere by hand
	folder, made = Recorded(tmp_path), share.parent / "calibrations 2"
	Make(folder, calibrat3, made)
	assert store.Waiting()[0]["mistyped"] is True
	made.mkdir()
	assert calibrate.Main([folder, "--store-only", "--store", str(share)]) == 0
	Ended()
	assert Good(share) == Good(made) == [NAME] and store.Waiting() == []


def test_held_an_old_recordings_config_does_not_say_where_what_waits_goes(tmp_path, calibrat3, share, capsys):
	# Calibrated again by hand, a recording from before the lab's share had its name; the new one was never found yet
	old, clock = Folder(tmp_path, "old server"), Clock()
	os.rename(share.parent, tmp_path / "unplugged")
	Make(Recorded(tmp_path), calibrat3, share, clock)
	before = Recorded(tmp_path, name="2026-11-01_09-00-00_calibration", seed=2)
	os.makedirs(os.path.join(before, "logs"))
	with open(os.path.join(before, "logs", "session-config.yaml"), "w") as f:
		f.write("post:\n  store_calibrations: {}\n".format(json.dumps(str(old))))
	assert calibrate.Main([before, "--calibrat3", calibrat3.folder]) == 0
	Back(share, clock)
	assert Good(old) == ["rig-a_2026-11-01_09-00-00"] and Good(share) == [NAME]


@pytest.fixture
def private(share):
	"""A folder in the share that this user may not open: an ext4 disk's lost+found, or a colleague's own."""
	made = []

	def make(name):
		made.append(share / name)
		made[-1].mkdir()
		os.chmod(made[-1], 0)
	yield make
	for folder in made:
		os.chmod(folder, 0o700)


@NOT_ROOT
def test_break_C4_a_refusal_marks_the_stored_one_though_another_folder_there_is_private(tmp_path, calibrat3, share, private):
	folder = Recorded(tmp_path)
	private("lost+found")
	Make(folder, calibrat3, share)
	calibrat3.fails = "too few views"
	text = Make(folder, calibrat3, share)
	assert not (share / NAME / "calibration.toml").exists() and "REFUSED.txt" in Names(share / NAME) and store.Waiting() == []
	assert "is marked as refused there" in text and "not looked into there, as this user may not: lost+found" in text


@NOT_ROOT
def test_held_a_private_folder_that_may_be_this_recordings_keeps_the_refusal_waiting(tmp_path, calibrat3, share, private):
	folder = Recorded(tmp_path)
	Make(folder, calibrat3, share)
	private(NAME + "_2") # of the same recording, by its name
	calibrat3.fails = "too few views"
	text = Make(folder, calibrat3, share)
	assert not (share / NAME / "calibration.toml").exists() # what can be marked is
	assert "may not open {}_2".format(NAME) in text and len(store.Waiting()) == 1


def test_held_a_mark_needs_no_room_for_the_videos(tmp_path, calibrat3, share, monkeypatch):
	# Stored without its videos, then refused, with them: a full share has no room for those
	folder, real = Recorded(tmp_path), store.Copy
	summary = calibrate.Calibrate(folder, calibrat3.folder, say=lambda t: None)
	store.Keep(folder, summary, str(share), lambda t: None, recording=False)
	calibrat3.fails = "too few views"

	def full(*a):
		raise OSError(errno.ENOSPC, "No space left on device")
	with monkeypatch.context() as m:
		m.setattr(store, "Copy", full)
		text = Make(folder, calibrat3, share)
	assert Good(share) == [] and "No space" in text and "REFUSED.txt" in Names(share / NAME)
	monkeypatch.setattr(store, "Copy", real)
	assert store.Push() and store.Waiting() == []
	said = Read(share / NAME / "stored.json")
	assert said["refused"] and said["videos"] == NAME and (share / NAME / "recording").is_dir()


@pytest.mark.parametrize("others", [False, True])
def test_break_C5_a_shared_folder_on_this_computers_own_disk_is_there_after_one_was_deleted(tmp_path, calibrat3, share, others):
	# The computer that shares the folder itself. A person clears a calibration away, to calibrate that recording again
	folder = Recorded(tmp_path)
	if others:
		Make(Recorded(tmp_path, name="2026-12-28_09-00-00_calibration", seed=5), calibrat3, share)
	Make(folder, calibrat3, share)
	shutil.rmtree(share / NAME)
	calibrat3.toml = "second"
	text = Make(folder, calibrat3, share)
	assert Good(share) == ([OTHER] if others else []) + [NAME], text


@pytest.mark.parametrize("others", [False, True])
def test_break_C4_a_refusal_marks_one_that_was_renamed_in_a_shared_folder_on_this_computers_own_disk(tmp_path, calibrat3, share,
		others):
	folder = Recorded(tmp_path)
	if others:
		Make(Recorded(tmp_path, name="2026-12-28_09-00-00_calibration", seed=5), calibrat3, share)
	Make(folder, calibrat3, share)
	os.rename(share / NAME, share / "the best one")
	calibrat3.fails = "too few views"
	text = Make(folder, calibrat3, share)
	assert Good(share) == ([OTHER] if others else []) and "REFUSED.txt" in Names(share / "the best one"), text


@POSIX
def test_held_the_folder_left_in_a_connected_shares_place_is_not_taken_for_it(tmp_path, calibrat3, monkeypatch):
	# The first is stored into that folder, as the share isn't connected yet; then it is, and isn't again
	share, server, left, clock = tmp_path / "calibrations", Folder(tmp_path, "server"), Folder(tmp_path, "mount point"), Clock()

	def Mount(folder):
		if os.path.lexists(share):
			os.remove(share)
		os.symlink(folder, share)
	OnItsOwnDisk(monkeypatch, left)
	Mount(left)
	assert "own disk: is the share connected?" in Make(Recorded(tmp_path, seed=5, name="2026-12-28_09-00-00_calibration"), calibrat3,
		share, clock)
	Mount(server)
	folder = Recorded(tmp_path)
	Make(folder, calibrat3, share, clock)
	shutil.copytree(server / NAME, left / NAME) # (stored here too, in the time before)
	assert Good(server) == [NAME] and Good(left) == [OTHER, NAME]
	Mount(left)
	calibrat3.fails = "too few views"
	assert "the share isn't connected" in Make(folder, calibrat3, share, clock)
	assert Good(left) == [OTHER, NAME]
	Mount(server)
	clock.t += store.RETRY_S
	store.Watch(now=clock).Step()
	assert Good(server) == [] and store.Waiting() == []


def test_held_a_ledger_that_cannot_be_read_moves_nothing(tmp_path, calibrat3, share, monkeypatch):
	clock, new, real = Clock(), Folder(tmp_path, "new server"), store.ReadJson
	Make(Recorded(tmp_path), calibrat3, share, clock)
	os.rename(share.parent, tmp_path / "unplugged")
	Make(Recorded(tmp_path, seed=1, name="2026-12-30_09-00-00_calibration"), calibrat3, share, clock)

	def read(path):
		if path == store.LedgerFile():
			raise PermissionError(errno.EACCES, "in use", path)
		return real(path)
	with monkeypatch.context() as m:
		m.setattr(store, "ReadJson", read)
		clock.t += store.RETRY_S
		store.Watch(now=clock, setting=lambda: str(new)).Step()
	assert [i["to"] for i in store.Waiting()] == [str(share)]
	Back(share, clock)
	assert Good(share) == [NAME, LATER] and Names(new) == []


# The smaller ones of 30 December 2026

def Live(tmp_path, where, setting=None):
	"""What the panel says of live: calibration: where, and the calibration that live tracking would use, or why none."""
	shown = panel.CalibrationCheck(str(where), shared=setting)
	try:
		return shown[0], session.LiveCalibration(str(where), setting)
	except session.SessionError as e:
		assert str(e).replace("live: calibration: ", "").rstrip(".") in shown[1] + "." # the same reason in both
		return shown[0], str(e)


@pytest.mark.parametrize("known_by", ["what was stored from here", "the config's name for it", "the computer's name"])
def test_a_rigs_own_calibration_copied_back_from_the_share_can_be_used(tmp_path, calibrat3, share, monkeypatch, known_by):
	# Its disk was replaced, say. The rig's own folder was then "a shared folder with every rig's calibrations"
	own, setting = Folder(tmp_path, "rig's own"), None
	Make(Recorded(tmp_path), calibrat3, share)
	shutil.copytree(share / NAME, own / NAME)
	if known_by != "what was stored from here": # (a new disk: no notes)
		monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "new disk"))
		assert Live(tmp_path, own)[0] == "block"
		if known_by == "the config's name for it":
			setting = {"to": str(share), "rig": "rig-a"}
		else:
			monkeypatch.setattr(store.platform, "node", lambda: "rig-a")
	level, used = Live(tmp_path, own, setting)
	assert level != "block" and used == str(own / NAME / "calibration.toml")


def test_another_rigs_calibration_is_never_taken_by_itself_from_a_folder_nobody_here_knows(tmp_path, calibrat3, share, monkeypatch):
	# The shared folder, on a computer that never stored in it, and whose config doesn't name it as that
	Make(Recorded(tmp_path, host="rig-b", seed=3), calibrat3, share)
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "another computer"))
	monkeypatch.setattr(store.platform, "node", lambda: "rig-a")
	level, why = Live(tmp_path, share)
	assert level == "block" and "a shared folder with every rig's calibrations" in why and "its newest is rig-b's" in why


def test_the_same_calibration_made_again_after_a_refusal_elsewhere_is_stored(tmp_path, calibrat3, share, monkeypatch):
	# It waited here, was refused on another computer, and was made again here, with the same result: what waited kept its old
	# time, older than the refusal, and was never stored
	folder, clock = Recorded(tmp_path), Clock()

	def At(computer, hour):
		monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "computer {}".format(computer)))
		monkeypatch.setattr(calibrate, "Stamp", lambda: "2026-12-29T{}:00:00-05:00".format(hour))
	At(1, 15)
	os.rename(share.parent, tmp_path / "unplugged")
	Make(folder, calibrat3, share, clock)
	(first,) = store.Waiting()
	os.rename(tmp_path / "unplugged", share.parent)
	monkeypatch.setattr(store, "OwnDisk", lambda to: False) # a connected share's
	At(2, 16)
	calibrat3.fails = "too few views"
	Make(Recorded(tmp_path, where="copy"), calibrat3, share, clock)
	assert Good(share) == []
	At(1, 17)
	calibrat3.fails = None
	os.rename(share.parent, tmp_path / "unplugged")
	clock.t += 60
	summary = calibrate.Calibrate(folder, calibrat3.folder, say=lambda t: None, force=True)
	shutil.rmtree(os.path.join(folder, "Camera0", "calibration_images")) # its videos are gone from there; they waited already
	store.Keep(folder, summary, str(share), lambda t: None, now=clock)
	(item,) = store.Waiting()
	assert item["made"][11:13] == "17" and item["queued"] == first["queued"] # it waits since then still
	assert "recording/Camera0/calibration_images/calibration.mp4" in item["files"] and store.Intact(item)
	Back(share, clock)
	assert Good(share) == [NAME + "_2"] and store.Waiting() == []


def test_store_only_says_by_its_exit_code_that_a_refusal_elsewhere_kept_one_out(tmp_path, calibrat3, share, monkeypatch, capsys):
	folder = Recorded(tmp_path)
	monkeypatch.setattr(store, "OwnDisk", lambda to: False)
	monkeypatch.setattr(calibrate, "Stamp", lambda: "2026-12-29T15:00:00-05:00")
	calibrate.Calibrate(folder, calibrat3.folder, say=lambda t: None)
	monkeypatch.setattr(calibrate, "Stamp", lambda: "2026-12-29T16:00:00-05:00")
	calibrat3.fails = "too few views"
	Make(Recorded(tmp_path, where="copy"), calibrat3, share)
	capsys.readouterr()
	assert calibrate.Main([folder, "--store-only", "--store", str(share)]) == 1
	assert "Not stored in the shared folder, as it isn't good enough" in capsys.readouterr().out


# A recording's folder can be renamed: it is known by its frames' times, when it is stored again too

def Renamed(folder, name="calibration_december"):
	# (its cameras were ready 2 s after its folder was made: its name by those is another)
	with open(os.path.join(folder, "session.json")) as f:
		said = json.load(f)
	said["written"]["start"] = "2026-12-29T14:30:07-05:00"
	with open(os.path.join(folder, "session.json"), "w") as f:
		json.dump(said, f)
	os.rename(folder, os.path.join(os.path.dirname(folder), name))
	return os.path.join(os.path.dirname(folder), name)


def test_break_C1_the_same_calibration_again_from_a_renamed_recording_is_left_as_it_is(tmp_path, calibrat3, share):
	folder = Recorded(tmp_path)
	Make(folder, calibrat3, share)
	assert calibrate.Main([Renamed(folder), "--store-only", "--store", str(share)]) == 0
	assert Names(share) == [NAME]


@pytest.mark.usefixtures("connected")
def test_break_C4_one_refused_elsewhere_under_another_name_while_it_waited_here_is_not_stored_as_good(tmp_path, calibrat3, share,
		monkeypatch):
	clock = Clock()
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "computer 1"))
	monkeypatch.setattr(calibrate, "Stamp", lambda: "2026-12-29T15:00:00-05:00")
	os.rename(share.parent, tmp_path / "unplugged")
	Make(Recorded(tmp_path), calibrat3, share, clock)
	os.rename(tmp_path / "unplugged", share.parent)
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "computer 2"))
	monkeypatch.setattr(calibrate, "Stamp", lambda: "2026-12-29T16:00:00-05:00")
	calibrat3.fails = "too few views"
	Make(Renamed(Recorded(tmp_path, where="copy")), calibrat3, share, clock)
	monkeypatch.setenv("CAMPY_STATUS_DIR", str(tmp_path / "computer 1"))
	store.Push(clock)
	assert Good(share) == []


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
