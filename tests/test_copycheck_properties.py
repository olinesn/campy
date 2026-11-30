"""Property tests (Hypothesis) for campy/copycheck.py: the list of a recording's files its copy is checked against
(Files, Snapshot, Changed) and the check itself on a true copy. The rules come from copycheck.py's docstrings: run
with HYPOTHESIS_PROFILE=explore for many more random inputs (docs/development.md)."""

import hashlib
import os
import shutil
import tempfile

from hypothesis import example, given
from hypothesis import strategies as st

from campy import copycheck

# Names as a recording's files and folders have them: brackets and other glob characters, spaces, accents, other
# scripts, a backslash (a plain character in a name on Linux and macOS), leading dots, names that differ only in case,
# long ones. A plain name first: Hypothesis shrinks toward it
REAL_NAMES = ["0.mp4", "Camera0", "metadata.csv", "M12 [ChR2]", "day 1 (pilot)", "Ratón_03", "[draft]", "rec*1.csv",
	"what?.txt", "a\\b.csv", ".hidden", ".campy", "Maus_ü.npy", "日本語.txt", "camera0", "CAMERA0", "run_g0_t0.imec0.ap.bin",
	"x" * 200, "ä" * 100, "logs", "post.json"]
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


names = st.one_of(st.sampled_from(REAL_NAMES), st.text(alphabet=CHARS, min_size=1, max_size=24)).filter(_ok)


@st.composite
def trees(draw):
	"""{relative path with / between folders: its bytes}: a recording's files, some in folders, none of whose paths is
	another's folder."""
	paths = draw(st.lists(st.lists(names, min_size=1, max_size=3).map(tuple), min_size=1, max_size=8,
		unique_by=lambda parts: tuple(same(n) for n in parts)))
	files = {}
	spelled = {} # where names ignore case, "Camera0/a" and "camera0/b" share one folder, spelled as made first
	for parts in paths:
		parts = tuple(spelled.setdefault(tuple(same(n) for n in parts[:i + 1]), n) for i, n in enumerate(parts))
		folders = {parts[:i] for i in range(1, len(parts))}
		key = tuple(same(n) for n in parts)
		taken = {tuple(same(n) for n in f) for f in files}
		if any(tuple(same(n) for n in p) in taken for p in folders) or any(t[:len(key)] == key for t in taken):
			continue # a file where another needs a folder, or the other way round
		files[parts] = draw(st.binary(max_size=64))
	return {"/".join(parts): data for parts, data in files.items()}


def holdable(name, tree):
	"""Whether this system can hold the recording: the backslash examples pinned below are names on Linux and macOS
	only (a separator on Windows), so a Windows run skips them."""
	return all(_ok(n) for n in [name] + [p for rel in tree for p in rel.split("/")])


def build(root, name, tree):
	folder = os.path.join(root, name)
	os.makedirs(folder)
	for rel, data in tree.items():
		path = os.path.join(folder, *rel.split("/"))
		os.makedirs(os.path.dirname(path), exist_ok=True)
		with open(path, "wb") as f:
			f.write(data)
	return folder


recording_names = st.one_of(st.just("2026-10-23_14-05-11"), names)


@given(recording_names, trees())
@example(name="2026-10-23_14-05-11", tree={"\\": b""})
@example(name="2026-10-23_14-05-11", tree={"a\\b.csv": b"only here", "a/b.csv": b"another file"})
def test_every_file_of_the_folder_is_listed_once_by_its_own_path(name, tree):
	if not holdable(name, tree):
		return
	with tempfile.TemporaryDirectory() as root:
		folder = build(root, name, tree)
		files = copycheck.Files(folder)
		assert len(files) == len(set(files)), "a file listed twice"
		assert set(files) == set(tree)
		for rel in files: # each listed name leads back to its file, as Check opens it
			assert os.path.isfile(os.path.join(folder, *rel.split("/")))


@given(recording_names, trees())
@example(name="2026-10-23_14-05-11", tree={"0.mp4/0.mp4": b"", "Camera0": b""})
def test_the_files_are_listed_sorted(name, tree):
	# Files' docstring: "The folder's files, relative, with / between folders, sorted"
	if not holdable(name, tree):
		return
	with tempfile.TemporaryDirectory() as root:
		files = copycheck.Files(build(root, name, tree))
		assert files == sorted(files)


@given(recording_names, trees(), st.data())
def test_skip_leaves_out_exactly_the_files_it_names(name, tree, data):
	skip = set(data.draw(st.lists(st.sampled_from(sorted(tree)), max_size=len(tree)))) | set(
		data.draw(st.lists(st.sampled_from(["logs/post.log", "logs/post.json", "logs/post.json.tmp", "nothere"]),
			max_size=3)))
	if not holdable(name, tree):
		return
	with tempfile.TemporaryDirectory() as root:
		folder = build(root, name, tree)
		assert copycheck.Files(folder, tuple(skip)) == [f for f in copycheck.Files(folder) if f not in skip]


@given(recording_names, trees())
@example(name="2026-10-23_14-05-11", tree={"a\\b.csv": b""})
def test_a_folder_unchanged_since_its_snapshot_has_nothing_said_changed(name, tree):
	if not holdable(name, tree):
		return
	with tempfile.TemporaryDirectory() as root:
		folder = build(root, name, tree)
		snap = copycheck.Snapshot(folder)
		assert set(snap) == set(tree)
		assert all(snap[rel] is not None and snap[rel][0] == len(tree[rel]) for rel in snap)
		assert copycheck.Changed(folder, snap) == ""


@given(recording_names, trees(), names)
def test_a_file_new_since_the_snapshot_is_said(name, tree, new):
	if not holdable(name, tree):
		return
	with tempfile.TemporaryDirectory() as root:
		folder = build(root, name, tree)
		snap = copycheck.Snapshot(folder)
		path = os.path.join(folder, new)
		if os.path.exists(path):
			return
		with open(path, "wb") as f:
			f.write(b"written after the check")
		assert copycheck.Changed(folder, snap) != ""


@given(recording_names, trees())
@example(name="2026-10-23_14-05-11", tree={"\\": b""})
def test_a_true_copy_checks_out_every_file_with_its_sha256(name, tree):
	if not holdable(name, tree):
		return
	with tempfile.TemporaryDirectory() as root:
		folder = build(root, name, tree)
		dest = os.path.join(root, "copy", name)
		shutil.copytree(folder, dest)
		files, _, total = copycheck.Check(folder, dest, rate=0)
		assert sorted(f["file"] for f in files) == sorted(tree)
		for f in files:
			assert f["result"] == "verified", f
			assert f["sha256"] == hashlib.sha256(tree[f["file"]]).hexdigest()
		assert total == sum(len(d) for d in tree.values())


@given(recording_names, trees(), st.integers(0, 7), st.sampled_from(["missing", "flipped", "shorter", "longer"]),
	st.integers(0, 63))
@example(name="2026-10-23_14-05-11", tree={"a\\b.csv": b""}, which=0, how="missing", at=0)
@example(name="2026-10-23_14-05-11", tree={"0.mp4": b"", "a\\b.csv": b""}, which=0, how="missing", at=0)
@example(name="2026-10-23_14-05-11", tree={"a\\b.csv": b"only here", "a/b.csv": b"another file"}, which=1, how="missing", at=0)
def test_a_file_spoiled_or_missing_in_the_copy_is_caught_and_only_it(name, tree, which, how, at):
	spoiled = sorted(tree)[which % len(tree)]
	if how in ("flipped", "shorter") and not tree[spoiled]:
		how = "longer"
	if not holdable(name, tree):
		return
	with tempfile.TemporaryDirectory() as root:
		folder = build(root, name, tree)
		dest = os.path.join(root, "copy", name)
		shutil.copytree(folder, dest)
		path = os.path.join(dest, *spoiled.split("/"))
		if how == "missing":
			os.remove(path)
		else:
			b = bytearray(tree[spoiled])
			if how == "flipped":
				b[at % len(b)] ^= 0x10
			elif how == "shorter":
				del b[-1]
			else:
				b += b"\0"
			with open(path, "wb") as f:
				f.write(bytes(b))
		files, _, _ = copycheck.Check(folder, dest, rate=0)
		results = {f["file"]: f["result"] for f in files}
		assert results.get(spoiled) == ("missing" if how == "missing" else "mismatch")
		assert all(r == "verified" for rel, r in results.items() if rel != spoiled)
