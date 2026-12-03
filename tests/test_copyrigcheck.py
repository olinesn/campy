"""campy-session copycheck (campy/copyrigcheck.py): the copy step checked on a rig against fake sessions of its own,
run here end to end with folders of the test's standing in for the server's share."""

import json
import os
import shutil
import sys
import tempfile

import pytest

from campy import copycheck, copyrigcheck, post

WINDOWS = sys.platform == "win32"


def another_disk(tmp_path):
	"""A folder on another disk than tmp_path's, not a share of this computer's own (a share's stand-in a copy can be
	deleted after), made for the test; None when this computer has none to hand (macOS: the scenarios that delete say
	SKIPPED then). Linux: /dev/shm (tmpfs); GitHub's Windows runners: their D: (RUNNER_TEMP)."""
	for base in ("/dev/shm", os.environ.get("RUNNER_TEMP"), os.environ.get("GITHUB_WORKSPACE")):
		if not base or not os.path.isdir(base):
			continue
		try:
			folder = tempfile.mkdtemp(prefix="copyrigcheck-test-", dir=base)
		except OSError:
			continue
		try:
			if not copycheck.SameDisk(str(tmp_path), folder) and not copycheck.OwnShare(folder):
				return folder
		except OSError:
			pass
		shutil.rmtree(folder, ignore_errors=True)
	return None


@pytest.fixture
def share(tmp_path):
	# (the share's stand-in, whether it is on another disk than the fake sessions)
	other = another_disk(tmp_path)
	if other is None:
		folder = tmp_path / "share"
		folder.mkdir()
		yield str(folder), False
	else:
		yield other, True
		shutil.rmtree(other, ignore_errors=True)


def run(here, to, *args):
	# Sessions of 1 MB (4 on the rig): the copies' work is small beside the tests timed against the clock on the other
	# workers (tests/test_ephyslive.py's live reading)
	code = copyrigcheck.Main(["--here", str(here), "--to", str(to), "--timeout", "90", "--mb", "1"] + list(args))
	reports = sorted(f for f in os.listdir(here) if f.endswith("-report.json"))
	assert len(reports) == 1, os.listdir(here)
	with open(os.path.join(here, reports[0]), encoding="utf-8") as f:
		report = json.load(f)
	with open(os.path.join(here, reports[0][:-5] + ".txt"), encoding="utf-8") as f:
		text = f.read()
	return code, report, text


def expected(n, elsewhere):
	"""What scenario n says here: the ones that need Windows, or a share of another disk, SKIPPED without them."""
	if n in (1, 4):
		return ("PASS",) if elsewhere else ("SKIPPED",)
	if n in (3, 7):
		return ("PASS", "SKIPPED") if WINDOWS else ("SKIPPED",)
	return ("PASS",)


@pytest.mark.parametrize("n", [1, 2, 3, 4, 5, 6, 7])
def test_each_scenario_passes_or_says_why_it_was_skipped_and_leaves_nothing(tmp_path, share, n, capsys):
	to, elsewhere = share
	here = tmp_path / "here"
	before = sorted(os.listdir(to))
	code, report, text = run(here, to, "--only", str(n))
	[result] = report["scenarios"]
	assert result["n"] == n and result["result"] in expected(n, elsewhere), result
	assert result["left"] == [], result
	if result["result"] == "SKIPPED":
		assert result["why"], result
	else:
		assert result["happened"], result
	# What the copies said, in its notes
	notes = " ".join(result["happened"])
	if result["result"] == "PASS" and n == 1:
		# How fast the copy went and its check, from the copy's own logs/post.json, in the report and its text
		measured = result["measured"]
		assert measured["bytes"] > 0 and measured["copy_mbps"] and measured["check_mbps"], measured
		assert "copied in" in notes and "read back on both sides and compared in" in notes and "MB/s" in notes, notes
	if result["result"] == "PASS":
		assert {1: "deleted here", 2: "own disk", 3: "own disk", 4: "exactly one deleted it", 5: "seems stalled",
			6: "the copy step says failed", 7: "one lock for both paths"}[n] in notes, result
	assert code == 0, result
	# Nothing of its own left: only its report in here, nothing new in the share
	assert sorted(f for f in os.listdir(here) if not f.endswith(("-report.json", "-report.txt"))) == [], \
		os.listdir(here)
	assert sorted(os.listdir(to)) == before, os.listdir(to)
	# Its copies went into a folder of its own in --to (named as the run), gone now
	own = report["copies_in"]
	assert os.path.dirname(own) == to and os.path.basename(own) == report["run"] and not os.path.lexists(own), report
	assert report["left"] == [], report
	# The text to paste writes this computer's paths as <here> and <to>
	assert "{} {}".format(n, result["result"]) in text and str(here) not in text and to not in text, text
	assert "Every folder it made was removed." in text
	out = capsys.readouterr().out
	assert "{} {}".format(n, result["result"]) in out


def test_a_copy_is_held_only_where_the_sessions_post_json_can_be_read(tmp_path, monkeypatch):
	# Scenarios 5 and 7 suspend the first copy: never part way through its post.json's replace, which on Windows left
	# post.json refused to the copy started next until the first was resumed (scenario 7, GitHub's Windows runner).
	# Suspended there, it is resumed and suspended again until post.json can be read
	class Proc:
		def poll(self):
			return None
	class Held:
		proc = Proc()
		def __init__(self):
			self.did = []
		def Suspend(self):
			self.did.append("suspend")
		def Resume(self):
			self.did.append("resume")
	real, readable, looked = copyrigcheck.Readable, iter([False, False, True]), []
	monkeypatch.setattr(copyrigcheck, "Readable", lambda path: looked.append(path) or next(readable))
	held = Held()
	copyrigcheck.Child.SuspendBetween(held, str(tmp_path), copyrigcheck.Deadline(10))
	assert held.did == ["suspend", "resume", "suspend", "resume", "suspend"]
	assert looked == [os.path.join(str(tmp_path), "logs", post.POST_JSON)] * 3
	# Readable: False only while it is refused
	(tmp_path / "logs").mkdir()
	(tmp_path / "logs" / post.POST_JSON).write_text("{}")
	assert real(looked[0]) and real(str(tmp_path / "none.json"))


def test_the_cleanup_removes_only_folders_with_its_marker(tmp_path):
	check = copyrigcheck.Check(str(tmp_path / "here"), str(tmp_path / "share"))
	os.makedirs(check.here)
	# Its own name, but no marker: a folder it didn't make (a real recording's could be anything): kept
	plain = os.path.join(check.here, check.run + "-9-plain")
	os.makedirs(os.path.join(plain, "Camera0"))
	open(os.path.join(plain, "Camera0", "0.mp4"), "wb").write(b"a recording")
	removed, why = copyrigcheck.Remove(plain, check.token, check.ids)
	assert not removed and copyrigcheck.MARKER in why and os.path.isfile(os.path.join(plain, "Camera0", "0.mp4"))
	# Another run's marker: kept
	with open(os.path.join(plain, copyrigcheck.MARKER), "w") as f:
		json.dump({"token": "another run's"}, f)
	assert not copyrigcheck.Remove(plain, check.token, check.ids)[0] and os.path.isdir(plain)
	# This run's marker in a folder not named as it names them: kept
	other = tmp_path / "2026-11-29_10-00-00"
	other.mkdir()
	check.Mark(str(other))
	assert not copyrigcheck.Remove(str(other), check.token, check.ids)[0] and other.is_dir()
	# A link to one of its own: kept (and what it points at)
	ctx = copyrigcheck.Context(check, 1, "test")
	folder, made = check.Make(ctx, "server")
	if not WINDOWS:
		link = os.path.join(check.here, check.run + "-link")
		os.symlink(folder, link)
		assert not copyrigcheck.Remove(link, check.token, check.ids)[0] and os.path.isdir(folder)
		os.remove(link)
	# A copy of one of its sessions cut short before the marker reached it: its post.json's id says whose it is
	cut = os.path.join(str(tmp_path / "share"), os.path.basename(folder))
	post.Claim(folder, cut)
	assert copyrigcheck.Remove(cut, check.token, check.ids) == (True, "") and not os.path.exists(cut)
	# Its own fake session, marked: removed
	assert copyrigcheck.Remove(folder, check.token, check.ids) == (True, "") and not os.path.exists(folder)
	assert copyrigcheck.Remove(folder, check.token, check.ids) == (True, "") # gone already: nothing to do
	assert os.path.isdir(plain) and other.is_dir()


def test_a_scenario_that_fails_still_removes_what_it_made_and_says_so(tmp_path, monkeypatch):
	check = copyrigcheck.Check(str(tmp_path / "here"), str(tmp_path / "share"))
	os.makedirs(check.here)
	os.makedirs(check.to)
	made = []

	def broken(ctx):
		made.append(check.Make(ctx, "broken")[0])
		ctx.Note("made its session")
		raise RuntimeError("something went wrong part way")
	result = check.Scenario(2, "broken", "a broken scenario", "nothing", broken)
	assert result["result"] == "FAIL" and "something went wrong part way" in result["why"], result
	assert result["happened"] == ["made its session"] and result["left"] == []
	assert made and not os.path.exists(made[0])

	def leaves(ctx):
		folder = check.Make(ctx, "leaves")[0]
		os.remove(os.path.join(folder, copyrigcheck.MARKER)) # no longer known to be its own
	result = check.Scenario(2, "leaves", "a scenario whose folder lost its marker", "nothing", leaves)
	assert result["result"] == "FAIL" and "couldn't remove" in result["why"] and len(result["left"]) == 1, result


def test_a_scenario_past_its_time_limit_fails_and_ends_its_copies(tmp_path):
	check = copyrigcheck.Check(str(tmp_path / "here"), str(tmp_path / "share"), timeout=1.0)
	os.makedirs(check.here)
	children = []

	def slow(ctx):
		children.append(copyrigcheck.Child([sys.executable, "-c", "import time; time.sleep(60)"], check.env,
			check.here))
		ctx.children.append(children[0])
		children[0].Wait(ctx.deadline)
	result = check.Scenario(5, "slow", "a slow scenario", "nothing", slow)
	assert result["result"] == "FAIL" and "longer than its 1 s" in result["why"], result
	assert children[0].proc.poll() is not None


def test_a_copy_that_ends_without_a_word_says_its_exit_code(tmp_path):
	# Scenario 7 on GitHub's Windows runner (30 November 2026) failed with "didn't wait ...: " and nothing after: its
	# copy had ended without a line, and how it ended wasn't said
	child = copyrigcheck.Child([sys.executable, "-c", "import sys; sys.exit(15)"], dict(os.environ), str(tmp_path))
	assert not child.WaitText(copyrigcheck.WAITING, copyrigcheck.Deadline(30))
	assert child.Tail() == "nothing (it ended with exit code 15)"
	talks = copyrigcheck.Child([sys.executable, "-c", "print('a line'); import time; time.sleep(60)"],
		dict(os.environ, PYTHONUNBUFFERED="1"), str(tmp_path))
	try:
		assert talks.WaitText("a line", copyrigcheck.Deadline(30))
		assert talks.Tail() == "a line\n(it is still running)"
	finally:
		talks.End()
	child.End()


@pytest.mark.parametrize("code, said", [
	(0, "0"), (1, "1"),
	(3221225794, "3221225794 (0xC0000142: it couldn't start: a DLL failed to initialize"),
	(0xC0000005, "3221225477 (0xC0000005: an access violation)"),
	(0xC0000001, "3221225473 (0xC0000001, a Windows error status)"),
])
def test_exit_codes_are_said_with_what_windows_means_by_them(code, said):
	assert copyrigcheck.ExitText(code).startswith(said)


@pytest.mark.skipif(WINDOWS, reason="POSIX signals")
def test_a_copy_killed_by_a_signal_says_which():
	assert copyrigcheck.ExitText(-9) == "-9 (killed by SIGKILL)"


def test_it_refuses_a_share_it_cant_reach_or_an_rsync_address_and_makes_nothing(tmp_path, capsys):
	here = tmp_path / "here"
	# A folder that isn't there, in a folder that is: said so (on the rig, 29 November, the check said "can't reach"
	# for a share it reached, the folder given not made yet)
	missing = tmp_path / "no-such-folder"
	assert copyrigcheck.Main(["--here", str(here), "--to", str(missing)]) == 2
	err = capsys.readouterr().err
	assert "there's no folder" in err and "can't reach" not in err and not here.exists()
	assert not missing.exists()
	# Nothing reached at all (neither the folder nor the one holding it)
	assert copyrigcheck.Main(["--here", str(here), "--to", str(tmp_path / "no-such-share" / "folder")]) == 2
	assert "can't reach" in capsys.readouterr().err and not here.exists()
	if not WINDOWS:
		assert copyrigcheck.Main(["--here", str(here), "--to", "server:/recordings"]) == 2
		assert "rsync" in capsys.readouterr().err and not here.exists()
	(tmp_path / "share").mkdir()
	assert copyrigcheck.Main(["--here", str(tmp_path / "share" / "here"), "--to", str(tmp_path / "share")]) == 2
	assert "neither in the other" in capsys.readouterr().err


def test_here_defaults_to_a_folder_beside_the_configs_data_folder(tmp_path):
	data = tmp_path / "data"
	data.mkdir()
	config = tmp_path / "rig.yaml"
	config.write_text("videoFolder: {}\n".format(json.dumps(str(data))))
	assert copyrigcheck.DataFolder(str(config)) == str(data)
	assert copyrigcheck.DefaultHere(str(data)) == str(tmp_path / "campy-copycheck")


def test_campy_session_runs_it(tmp_path, monkeypatch):
	from campy import session
	got = []
	monkeypatch.setattr(copyrigcheck, "Main", lambda argv: got.append(argv) or 0)
	with pytest.raises(SystemExit) as e:
		session.Main(["copycheck", "--to", str(tmp_path)])
	assert e.value.code == 0 and got == [["--to", str(tmp_path)]]


def test_its_copies_go_into_a_folder_of_its_own_that_it_removes_beside_a_recordings_copy(tmp_path):
	# --to is the folder the panel copies into: a recording's copy there is left as it was, and the check's copies go
	# into campy-copycheck-<time>-<random> in it, made at the start (with its marker) and removed at the end
	to = tmp_path / "share"
	recording = to / "chronic_2026-11-29_10-00-00"
	(recording / "logs").mkdir(parents=True)
	(recording / "logs" / "post.json").write_text("{}")
	check = copyrigcheck.Check(str(tmp_path / "here"), str(to))
	seen = []

	def scenario(ctx):
		seen.append(check.to)
		assert os.path.isdir(check.to) and copyrigcheck.Marker(check.to)["token"] == check.token
		dest = ctx.Dest(check.to, check.Make(ctx, "own")[0])
		shutil.copytree(os.path.join(check.here, os.path.basename(dest)), dest)

	check.S2 = scenario
	report = check.Run({2})
	assert seen == [str(to / check.run)] and report["copies_in"] == seen[0], (seen, report)
	assert report["scenarios"][0]["result"] == "PASS" and report["left"] == [], report
	assert sorted(os.listdir(to)) == [recording.name] and (recording / "logs" / "post.json").read_text() == "{}"
	assert check.to == str(to) # the folder given again, once it ends


def test_a_to_it_cant_make_its_folder_in_is_said_and_nothing_runs(tmp_path, monkeypatch, capsys):
	to = tmp_path / "share"
	to.mkdir()
	real = os.mkdir

	def refused(path, *args, **kwargs):
		if os.path.dirname(str(path)) == str(to):
			raise PermissionError(13, "Access is denied", str(path))
		return real(path, *args, **kwargs)

	monkeypatch.setattr(copyrigcheck.os, "mkdir", refused)
	assert copyrigcheck.Main(["--here", str(tmp_path / "here"), "--to", str(to)]) == 2
	err = capsys.readouterr()
	assert "couldn't make its folder in" in err.err and "Access is denied" in err.err, err
	assert os.listdir(to) == [] and "PASS" not in err.out and "SKIPPED" not in err.out


def test_a_large_session_is_written_a_piece_at_a_time_and_its_hashes_are_right(tmp_path, monkeypatch):
	# --mb 200000 on the rig: a 70 GB SpikeGLX file and four of 30 GB, never whole in memory (64 GB on that PC)
	monkeypatch.setattr(copyrigcheck, "PIECE", 64 * 1024)
	asked = []
	real = os.urandom
	monkeypatch.setattr(copyrigcheck.os, "urandom", lambda n: asked.append(n) or real(n))
	check = copyrigcheck.Check(str(tmp_path / "here"), str(tmp_path / "share"), mb=2)
	os.makedirs(check.here)
	ctx = copyrigcheck.Context(check, 1, "big")
	folder, made = check.Make(ctx, "big")
	assert max(asked) <= 64 * 1024 and len(asked) > 20, (max(asked), len(asked))
	assert made == copyrigcheck.Hashes(folder) # hashed as written: the same as read back
	glx = "spikeglx/chronic_g0/chronic_g0_t0.imec0.ap.bin"
	assert os.path.getsize(os.path.join(folder, *glx.split("/"))) == int(2e6 * 0.35)
	ctx.End()


def test_a_large_sessions_copy_is_compared_by_its_size_and_pieces(tmp_path, monkeypatch):
	monkeypatch.setattr(copyrigcheck, "PIECE", 16 * 1024)
	monkeypatch.setattr(copyrigcheck, "SAMPLED_MB", 1.0)
	check = copyrigcheck.Check(str(tmp_path / "here"), str(tmp_path / "share"), mb=2)
	os.makedirs(check.here)
	ctx = copyrigcheck.Context(check, 1, "big")
	folder, made = check.Make(ctx, "big")
	sampled = check.sampled[folder]
	glx = "spikeglx/chronic_g0/chronic_g0_t0.imec0.ap.bin"
	assert sorted(sampled) == sorted(["Camera{}/0.mp4".format(i) for i in range(4)] + [glx])
	# 16 pieces of the 700,000-byte file's 43: its first and its last among them
	starts = sorted(int(a) for a in sampled[glx]["pieces"])
	assert len(starts) == 16 and starts[0] == 0 and starts[-1] == (int(2e6 * 0.35) - 1) // (16 * 1024) * 16 * 1024
	copy = str(tmp_path / "copy")
	shutil.copytree(folder, copy)
	assert copyrigcheck.Differs(made, copy, sampled) == ""
	path = os.path.join(copy, *glx.split("/"))
	with open(path, "r+b") as f: # a byte of its last piece
		f.seek(starts[-1] + 5)
		byte = f.read(1)
		f.seek(starts[-1] + 5)
		f.write(bytes([byte[0] ^ 1]))
	assert glx in copyrigcheck.Differs(made, copy, sampled)
	with open(path, "r+b") as f:
		f.seek(starts[-1] + 5)
		f.write(byte)
	with open(path, "ab") as f: # a byte more
		f.write(b"x")
	assert "not the same bytes: " + glx in copyrigcheck.Differs(made, copy, sampled)
	# A small file is still compared byte for byte
	with open(os.path.join(copy, "Camera0", "metadata.csv"), "a") as f:
		f.write("x")
	assert "Camera0/metadata.csv" in copyrigcheck.Differs(made, copy, sampled)
	ctx.End()


def test_the_time_limit_grows_with_the_sessions_size(tmp_path):
	assert copyrigcheck.TimeLimit(4) == pytest.approx(copyrigcheck.SCENARIO_S, abs=2)
	# --mb 200000 (190 GB): made, copied and read back at no less than 8 MB/s each: about 20 h
	assert 19 * 3600 < copyrigcheck.TimeLimit(200000) < 21 * 3600
	assert copyrigcheck.Check(str(tmp_path), str(tmp_path), mb=200000).timeout == copyrigcheck.TimeLimit(200000)
	assert copyrigcheck.Check(str(tmp_path), str(tmp_path), mb=200000, timeout=60).timeout == 60
	assert copyrigcheck.Duration(42) == "42 s" and copyrigcheck.Duration(600) == "10.0 min" and \
		copyrigcheck.Duration(11520) == "3.2 h"


def test_a_disk_without_room_for_the_session_fails_before_anything_is_written(tmp_path, monkeypatch):
	check = copyrigcheck.Check(str(tmp_path / "here"), str(tmp_path / "share"), mb=200000)
	os.makedirs(check.here)
	monkeypatch.setattr(copyrigcheck, "Free", lambda path: 150 * 10 ** 9)
	result = check.Scenario(2, "samedisk", "too big", "nothing", lambda ctx: check.Make(ctx, "samedisk"))
	assert result["result"] == "FAIL" and "not enough free space" in result["why"] and "150.0 GB free" in \
		result["why"] and "192.0 GB needed" in result["why"], result
	assert result["left"] == [] and os.listdir(check.here) == []


def test_a_large_copy_to_the_server_passes_and_says_how_fast(tmp_path, share, monkeypatch):
	# Scenario 1 as --mb 200000 runs it, made small: its files sampled (SAMPLED_MB) and written in pieces
	to, elsewhere = share
	if not elsewhere:
		pytest.skip("no second disk to stand in for the server's share here")
	monkeypatch.setattr(copyrigcheck, "PIECE", 64 * 1024)
	monkeypatch.setattr(copyrigcheck, "SAMPLED_MB", 0.5)
	code, report, text = run(tmp_path / "here", to, "--only", "1")
	[result] = report["scenarios"]
	assert code == 0 and result["result"] == "PASS", result
	notes = " ".join(result["happened"])
	assert "made a fake session of" in notes and "MB/s written" in notes, notes
	assert "compared the copy's 5 large files by their size and up to 16 pieces" in notes, notes
	assert result["measured"]["copy_mbps"] and result["measured"]["check_mbps"], result
	assert "read back on both sides and compared in" in text
