"""
Where campy-align starts each camera (align.Starts), whatever the cameras' exposures: never at a pulse it didn't take while calling
it sure. Made-up cameras at 60 Hz, each with a clock of its own; a frame arrives once it is exposed, read out and sent.
"""

import json, math, pathlib, tempfile

import numpy as np
import pytest

pytest.importorskip("hypothesis")
from hypothesis import given, strategies as st # noqa: E402 (after the skip)

from campy import align # noqa: E402
from test_align import HOST0, T_TRUE, trigger_record, write_meta # noqa: E402

N = 240 # pulses: 4 s

# Exposures as rigs have them, and longer than a frame, when a camera takes only every second or third pulse
EXPOSURE_MS = st.sampled_from([0.2, 1.5, 2.0, 7.0]) | st.floats(0.05, 45)


@st.composite
def cameras(draw):
	"""[(its exposure, ms; pulses it missed at its start; how long its frames take besides, ms; its clock's ppm; seed)]"""
	read_ms = draw(st.floats(2, 10)) # reading out and sending: about the same for cameras of one kind
	return [(draw(EXPOSURE_MS), draw(st.sampled_from([0, 0, 0, 1, 2, 30])), read_ms + draw(st.floats(0, 2)),
		draw(st.floats(-60, 60)), draw(st.integers(0, 999))) for _ in range(draw(st.integers(2, 5)))]


def write(root, name, exposure_ms, missed, lag_ms, ppm, seed):
	rng = np.random.default_rng(seed)
	every = max(1, math.ceil((exposure_ms + 0.5) / 1e3 / T_TRUE)) # a pulse that comes while it exposes is not taken
	at = np.arange(missed, N, every) * T_TRUE
	t = at * (1 + ppm * 1e-6)
	(root / name).mkdir()
	np.save(root / name / "frametimes.npy", np.array([np.arange(1, len(t) + 1), t - t[0]]))
	np.save(root / name / "hosttimes.npy", (HOST0 + at * 1e9 + (exposure_ms + lag_ms) * 1e6 + rng.exponential(4e5, len(at))).astype(np.int64))
	write_meta(root / name, cameraName=name, cameraMake="flir", frameRate=60, cameraTrigger="Line3",
		exposureTimeInUs=round(exposure_ms * 1e3, 1))


@given(cams=cameras(), all_ready=st.booleans())
def test_a_camera_is_never_surely_at_a_pulse_it_did_not_take(cams, all_ready):
	with tempfile.TemporaryDirectory() as folder:
		root = pathlib.Path(folder)
		names = ["Cam{}".format(i) for i in range(len(cams))]
		for name, cam in zip(names, cams):
			write(root, name, *cam)
		# A camera that was grabbing before the trigger started normally has pulse 1. When none was, trigger 1 is the first any has
		ready = {name for name, cam in zip(names, cams) if all_ready or cam[1] == 0}
		trigger_record(root, ready)
		said = align.Run(folder, log=lambda *_: None)["cameras"]
		first = min(cam[1] for cam in cams)
		for name, cam in zip(names, cams):
			s = said[name]
			if s["aligned"] and not s["start_unsure"]:
				assert s["start_trigger"] == cam[1] - first + 1, (name, cam, s)
		assert json.loads((root / "alignment.json").read_text())["cameras"].keys() == said.keys()
