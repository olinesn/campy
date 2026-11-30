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
	if result["result"] == "PASS":
		assert {1: "deleted here", 2: "own disk", 3: "own disk", 4: "exactly one deleted it", 5: "seems stalled",
			6: "the copy step says failed", 7: "one lock for both paths"}[n] in notes, result
	assert code == 0, result
	# Nothing of its own left: only its report in here, nothing new in the share
	assert sorted(f for f in os.listdir(here) if not f.endswith(("-report.json", "-report.txt"))) == [], \
		os.listdir(here)
	assert sorted(os.listdir(to)) == before, os.listdir(to)
	# The text to paste writes this computer's paths as <here> and <to>
	assert "{} {}".format(n, result["result"]) in text and str(here) not in text and to not in text, text
	assert "Every folder it made was removed." in text
	out = capsys.readouterr().out
	assert "{} {}".format(n, result["result"]) in out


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


def test_it_refuses_a_share_it_cant_reach_or_an_rsync_address_and_makes_nothing(tmp_path, capsys):
	here = tmp_path / "here"
	# A folder not made yet, in a folder that is there: said so, with the command that makes it (on the rig, 29
	# November, the check said "can't reach" for a share it reached, its folder not made yet)
	missing = tmp_path / "no-such-folder"
	assert copyrigcheck.Main(["--here", str(here), "--to", str(missing)]) == 2
	err = capsys.readouterr().err
	assert "there's no folder" in err and "mkdir" in err and "can't reach" not in err and not here.exists()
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
