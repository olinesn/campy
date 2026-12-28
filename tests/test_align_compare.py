"""tools/align_compare.py: campy-align before and after a change, on copies of a recording's small files."""

import os, sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import align_compare # noqa: E402 (from its own folder)
from test_triggercheck import STEADY, box_record, camera, frames_of # noqa: E402

HERE = os.path.dirname(os.path.dirname(os.path.abspath(align_compare.__file__)))


def test_good_cameras_pass_and_slow_ones_are_said(tmp_path):
	for i, n in enumerate(("CamA", "CamB")):
		camera(tmp_path, n, STEADY[:1200], seed=i)
	box_record(tmp_path, STEADY[:1200], ["CamA", "CamB"])
	(tmp_path / "CamA" / "0.mp4").write_bytes(b"a video, never copied")
	before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
	said = []
	assert align_compare.Compare(str(tmp_path), HERE, HERE, say=said.append)
	text = "\n".join(said)
	assert "CamA: passed, same triggers" in text and "count by the operant box's board" in text
	assert "every camera made at two thirds of the trigger's rate: refused" in text and "LOOK" not in text
	assert {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")} == before # the recording is only read


def test_a_camera_that_is_worse_off_is_named(tmp_path, monkeypatch):
	# The version before aligned both, and the new one refuses one of them
	for i, (n, slow) in enumerate((("CamA", ()), ("CamB", [(0, 99, 40.6)]))):
		camera(tmp_path, n, frames_of(STEADY[:1200], slow), seed=i)
	real = align_compare.Align

	def Align(checkout, folder):
		out, triggers = real(HERE, folder)
		if checkout == "before":
			out["cameras"]["CamB"]["aligned"], triggers["CamB"] = True, np.arange(3)
		return out, triggers
	monkeypatch.setattr(align_compare, "Align", Align)
	said = []
	assert not align_compare.Compare(str(tmp_path), "before", HERE, say=said.append)
	assert any(line.startswith("  LOOK: CamB: refused, not aligned now") for line in said)
