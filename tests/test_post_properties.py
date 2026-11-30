"""Property tests (Hypothesis) for campy/post.py: how a recording's folder and its cameras are found, and how it is
judged to have stopped cleanly. The rules come from post.py's docstrings and docs/: run with HYPOTHESIS_PROFILE=explore
for many more random inputs (docs/development.md)."""

import csv
import json
import os
import tempfile

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from campy import newfiles, post, segments

# ------------------------------------------------------------------ names like the rigs' own

# Folder and file names people give recordings, animals and cameras: brackets and other glob characters, spaces,
# accents, other scripts, a backslash (a plain character on Linux and macOS), leading dots, names that differ only in
# case, and long ones. docs/acquire.md: `--videoFolder "'[draft]'"` is a folder named [draft]. A plain name first:
# Hypothesis shrinks toward it, so a failure shows which name it needs
REAL_NAMES = ["Camera0", "M12 [ChR2]", "day 1 (pilot)", "Ratón_03", "[draft]", "2026-10-23_14-05-11", "rec*1", "what?",
	"a\\b", "mouse 7 {left}", "Maus_ü", "日本語", "rec!", "camera0", "CAMERA0", "top", "Top", "side [L]", "#3",
	"x" * 200, "ä" * 100]
CHARS = "abcXYZ019 _-.()[]*?!{}\\'#&%~,;=+ñüé日"


# Windows (a CI job) can't hold some names Linux and macOS can: no \\ / : * ? " < > | or control characters, no
# trailing dot or space, no device names, and short paths (260 characters in all)
WINDOWS = os.name == "nt"
WINDOWS_BAD = set('\\/:*?"<>|')
DEVICES = {"CON", "PRN", "AUX", "NUL"} | {f"{d}{i}" for d in ("COM", "LPT") for i in range(1, 10)}


def _ok(name):
	if name in (".", "..") or "/" in name or "\0" in name or len(name.encode("utf-8")) > 255:
		return False
	if WINDOWS and (set(name) & WINDOWS_BAD or any(ord(c) < 32 for c in name) or name[-1] in " ." or len(name) > 40
			or name.split(".")[0].upper() in DEVICES):
		return False
	return True


def _ignores_case():
	# Whether the file system the tests build on (the temp folder) takes names that differ only in case for one: so
	# "Camera0" and "camera0" are one folder there. Windows's does, and macOS's by default; Linux's doesn't
	with tempfile.TemporaryDirectory() as folder:
		open(os.path.join(folder, "Aa"), "w").close()
		return os.path.exists(os.path.join(folder, "aA"))


IGNORES_CASE = _ignores_case()


def same(name):
	# what makes two names one file: their case, where the file system ignores it
	return name.casefold() if IGNORES_CASE else name


def names(hidden=True):
	made = st.one_of(st.sampled_from(REAL_NAMES), st.text(alphabet=CHARS, min_size=1, max_size=24)).filter(_ok)
	if not hidden:
		# A camera's folder is its cameraName: never a hidden folder (a leading dot) in a real config
		made = made.filter(lambda n: not n.startswith("."))
	return made


camera_names = st.lists(names(hidden=False), min_size=1, max_size=4, unique_by=same)


@st.composite
def recordings(draw):
	"""(parent folder's name, recording folder's name, camera names, other folders' names): a recording inside a
	videoFolder, or (sessionFolder false) the videoFolder itself, either of which can have any name."""
	parent = draw(names())
	name = draw(st.one_of(st.just("2026-10-23_14-05-11"), names()))
	cameras = draw(camera_names)
	taken = {same(c) for c in cameras}
	others = draw(st.lists(names(hidden=False).filter(lambda n: same(n) not in taken), max_size=3, unique_by=same))
	# Folders without a metadata.csv: SpikeGLX's, the Pico's, logs, or any other
	others = [o for o in others + ["spikeglx", "pico", "logs"] if same(o) not in taken]
	return parent, name, cameras, sorted(set(others))


def write_metadata(path, rows):
	# As campy writes it (campy/cameras/unicam.py WriteMetadata): every value quoted, one key and value per row
	with open(path, "w", newline="", encoding=newfiles.METADATA_ENCODING) as f:
		w = csv.writer(f, delimiter=",", quoting=csv.QUOTE_ALL)
		for row in rows:
			w.writerow(row)


def make(root, parent, name, cameras, others, metadata=None, launcher=None):
	folder = os.path.join(root, parent, name)
	for cam in cameras:
		os.makedirs(os.path.join(folder, cam), exist_ok=True)
		rows = (metadata or {}).get(cam, [("cameraName", cam), ("frameRate", 100), ("framesWritten", 120)])
		write_metadata(os.path.join(folder, cam, "metadata.csv"), rows)
	for other in others:
		os.makedirs(os.path.join(folder, other), exist_ok=True)
		with open(os.path.join(folder, other, "notes.txt"), "w") as f:
			f.write("not a camera\n")
	if launcher is not None:
		# UTF-8, as another tool would write it: campy-session's own is ASCII (json.dumps)
		with open(os.path.join(folder, "launcher.json"), "w", encoding="utf-8") as f:
			f.write(launcher if isinstance(launcher, str) else json.dumps(launcher))
	return folder


ENDED = {"schema": 1, "parts": {"acquire": {"state": "ended", "exit_code": 0}}}

# metadata.csv's values: what campy puts in (numbers, paths, lists, error texts with commas, quotes, new lines)
values = st.one_of(st.integers(-10, 10**6), st.floats(allow_nan=False, allow_infinity=False), names(),
	st.text(alphabet=CHARS + ",\"\n\r", max_size=40))
error_texts = st.text(alphabet=CHARS + ",\"\n", min_size=1, max_size=40)


# ------------------------------------------------------------------ finding the cameras


@given(recordings())
@example(rec=("M12 [ChR2]", "2026-10-23_14-05-11", ["Camera0"], ["logs", "pico", "spikeglx"]))
def test_the_cameras_are_the_recordings_folders_that_have_a_metadata_csv(rec):
	parent, name, cameras, others = rec
	with tempfile.TemporaryDirectory() as root:
		folder = make(root, parent, name, cameras, others)
		found = post.Cameras(folder)
		assert sorted(found) == sorted(cameras)
		for cam, meta in found.items():
			assert os.path.samefile(meta, os.path.join(folder, cam, "metadata.csv"))


def video_names():
	stems = st.one_of(st.sampled_from(["0", "1", "Camera0", "M12 [ChR2]", "top*", "a\\b", "Ratón"]), names(hidden=False))
	made = st.tuples(stems, st.sampled_from([".mp4", ".MP4", ".m4v", ".mov", ".MOV"])).map("".join)
	# videos=[...] is drawn unique_by=same below: "0.mp4" and "0.MP4" are one file where names ignore case (Windows, macOS)
	return made.filter(lambda n: _ok(n) and not segments.NotTheVideo(n))


@given(recordings(), st.lists(video_names(), max_size=3, unique_by=same))
@example(rec=("Camera0", "2026-10-23_14-05-11", ["M12 [ChR2]"], ["logs", "pico", "spikeglx"]), videos=["0.mp4"])
@example(rec=("M12 [ChR2]", "2026-10-23_14-05-11", ["Camera0"], ["logs", "pico", "spikeglx"]), videos=["0.mp4"])
def test_every_cameras_videos_are_found_and_nothing_else(rec, videos):
	# Videos: every camera's videos, in its folder and in calibration_images/ (campy's copies and part-written files
	# aside: segments.NotTheVideo)
	parent, name, cameras, others = rec
	with tempfile.TemporaryDirectory() as root:
		folder = make(root, parent, name, cameras, others)
		expected = set()
		for cam in cameras:
			for sub in ("", "calibration_images"):
				for video in videos:
					path = os.path.join(folder, cam, sub, video)
					os.makedirs(os.path.dirname(path), exist_ok=True)
					with open(path, "wb") as f:
						f.write(b"\0\0\0\x08free")
					expected.add(os.path.normpath(path))
			# Beside them, files that aren't videos, and one of campy's own copies
			for other in ("frametimes.npy", "0.fragmented.mp4"):
				with open(os.path.join(folder, cam, other), "wb") as f:
					f.write(b"x")
		assert {os.path.normpath(v) for v in post.Videos(folder)} == expected


# ------------------------------------------------------------------ metadata.csv


@given(st.lists(st.tuples(st.text(alphabet=CHARS + ",\"\n", min_size=1, max_size=20), values), max_size=8,
	unique_by=lambda r: r[0]))
def test_metadata_reads_back_every_key_and_value_campy_wrote(rows):
	with tempfile.TemporaryDirectory() as root:
		path = os.path.join(root, "metadata.csv")
		write_metadata(path, rows)
		assert post.Metadata(path) == {k: str(v) for k, v in rows}


# ------------------------------------------------------------------ a clean stop


@given(recordings(), st.booleans())
@example(rec=("M12 [ChR2]", "2026-10-23_14-05-11", ["Camera0"], ["logs", "pico", "spikeglx"]), with_launcher=False)
@example(rec=("M12 [ChR2]", "2026-10-23_14-05-11", ["Camera0"], ["logs", "pico", "spikeglx"]), with_launcher=True)
def test_a_recording_whose_cameras_all_closed_without_an_error_stopped_cleanly(rec, with_launcher):
	# docstring: clean when campy-acquire ended with exit code 0 (launcher.json), or without campy-session, every
	# camera's metadata.csv has its totals and no cameraError, videoError or frameTimesError
	parent, name, cameras, others = rec
	with tempfile.TemporaryDirectory() as root:
		folder = make(root, parent, name, cameras, others, launcher=ENDED if with_launcher else None)
		assert post.CleanStop(folder) == (True, "")


@given(recordings(), st.integers(0, 3), st.sampled_from(["no totals", "cameraError", "videoError", "frameTimesError"]),
	error_texts)
@example(rec=("M12 [ChR2]", "2026-10-23_14-05-11", ["Camera0"], ["logs", "pico", "spikeglx"]), which=0, how="no totals", error="0")
def test_a_camera_that_didnt_close_or_had_an_error_makes_an_unclean_stop_that_names_it(rec, which, how, error):
	parent, name, cameras, others = rec
	bad = cameras[which % len(cameras)]
	rows = [("cameraName", bad), ("frameRate", 100)]
	if how != "no totals":
		rows += [("framesWritten", 7), (how, error)]
	with tempfile.TemporaryDirectory() as root:
		folder = make(root, parent, name, cameras, others, metadata={bad: rows}, launcher=ENDED)
		clean, why = post.CleanStop(folder)
		assert not clean
		assert bad in why


@given(recordings(), st.sampled_from(["ended", "running", "starting", "stopping", None]),
	st.one_of(st.none(), st.integers(-2**31, 2**31)))
@example(rec=("M12 [ChR2]", "2026-10-23_14-05-11", ["Camera0"], ["logs", "pico", "spikeglx"]), state="ended", code=0)
def test_only_an_acquire_that_ended_with_exit_code_0_is_a_clean_stop(rec, state, code):
	parent, name, cameras, others = rec
	acquire = {"state": state, "exit_code": code}
	with tempfile.TemporaryDirectory() as root:
		folder = make(root, parent, name, cameras, others, launcher={"schema": 1, "parts": {"acquire": acquire}})
		clean, why = post.CleanStop(folder)
		assert clean == (state == "ended" and code == 0)
		assert isinstance(why, str) and (clean or why)


# launcher.json as campy-session leaves it (campy/session.py Status: always {"schema", ..., "parts": {name: {...}}},
# written whole and renamed over the old one), or as a power cut or another version may: cut short, empty, or with a
# part or its fields missing or null. Not a "parts" or "acquire" of another JSON type: no campy writes one (a
# launcher.json of that shape is another program's file)
part_values = st.one_of(st.none(), st.integers(-3, 3), st.sampled_from(["ended", "running", "starting", ""]))


@st.composite
def launcher_texts(draw):
	whole = json.dumps({"schema": 1, "folder": "x", "parts": {"acquire": {"state": "ended", "exit_code": 0},
		"live": {"state": "ended"}}})
	kind = draw(st.sampled_from(["cut", "acquire", "parts", "whole"]))
	if kind == "cut": # written part way (a power cut, or a copy cut short)
		return whole[:draw(st.integers(0, len(whole) - 1))]
	acquire = draw(st.one_of(st.none(), st.dictionaries(st.sampled_from(["state", "exit_code", "pid", "started"]),
		part_values, max_size=4)))
	if kind == "acquire":
		return json.dumps({"schema": 1, "parts": {"acquire": acquire}})
	if kind == "parts":
		return json.dumps({"schema": 1, "parts": draw(st.one_of(st.none(), st.just({}), st.just({"live": {}})))})
	return json.dumps(draw(st.dictionaries(st.sampled_from(["schema", "folder", "status"]), part_values, max_size=3)))


@given(recordings(), launcher_texts())
def test_any_launcher_json_gives_an_answer_never_an_exception(rec, text):
	parent, name, cameras, others = rec
	with tempfile.TemporaryDirectory() as root:
		folder = make(root, parent, name, cameras, others, launcher=text)
		clean, why = post.CleanStop(folder)
		assert isinstance(clean, bool) and isinstance(why, str)
