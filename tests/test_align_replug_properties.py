"""
Property tests (Hypothesis) for a camera unplugged and plugged back in (campy/replug.py), through campy-align on made-up
recordings with every kind of trigger record: any time gone, across any pauses, once or twice, beside none to three cameras
that miss pulses too. The replugged camera is never refused, never passes with a frame off its pulse, and is only
unconfirmed when nothing was there to count the pulses it missed; the other cameras are as they would be without it. Run with
HYPOTHESIS_PROFILE=explore for many more (docs/development.md).
"""

import pathlib, tempfile

import numpy as np
import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from test_align_replug import replugged
from test_triggercheck import camera
from test_triggercheck_properties import PPM, RECORDS, blind, good, pulses_of, run, said_blind, worst, write_record


@pytest.mark.parametrize("record", RECORDS)
@given(data=st.data(), n=st.integers(0, 3), twice=st.booleans(), say=st.sampled_from([True, True, True, False]))
def test_a_replugged_camera_is_on_its_pulses_or_said(data, record, n, twice, say):
	pulses, bouts = data.draw(pulses_of(record))
	cams = [data.draw(good(pulses, record)) for _ in range(n)]
	keep, ppm, _, lag = data.draw(good(pulses, record))
	if not say: # nothing tells such a camera's numbers from the pulses then: replug.Unsaid
		cams, keep = [(np.ones((1, len(pulses)), bool), *c[1:]) for c in cams], np.ones((1, len(pulses)), bool)
	pc = data.draw(PPM)
	ends = sorted(data.draw(st.lists(st.integers(1, len(pulses) - 1), min_size=4 if twice else 2, max_size=4 if twice else 2,
		unique=True)))
	gone = [(a, b + 1) for a, b in zip(ends[::2], ends[1::2])]
	frames = [int(keep[0][a:b].sum()) for a, b in zip([0] + [b - 1 for _, b in gone], [a for a, _ in gone] + [None])]
	assume((sum if say else min)(frames) >= 60)
	assume(all(pulses[b - 1] - pulses[a - 1] > 1 for a, b in gone)) # campy looks for it once a second, and it takes some to start

	def number(place): # the first other camera's that had this pulse
		return next((int(k[0][:place].sum()) for k, _, _, _ in cams if k[0][place - 1]), None)
	with tempfile.TemporaryDirectory() as folder:
		root = pathlib.Path(folder)
		names = ["Cam{}".format(i) for i in range(n)]
		for i, (k, its_ppm, jitter, its_lag) in enumerate(cams):
			camera(root, names[i], pulses[k[0]], ppm=its_ppm, jitter_s=jitter, lag_s=its_lag, seed=i, pc_ppm=pc)
		places = replugged(root, "Back", pulses, gone, ppm=ppm, lag_s=lag, others=number, say=say, pc_ppm=pc, had=keep[0])
		write_record(root, record, pulses, bouts, names + ["Back"], pc)
		said = run(root)
		mine = np.zeros(len(pulses), bool)
		mine[places - 1] = True
		kept = [k for k, _, _, _ in cams] + [(mine,)]
		for i, name in enumerate(names):
			c = said[name]
			assert c["trigger_check"] == "passed" or blind(bouts, kept, i) and said_blind(c), (name, c["trigger_check_why"], c)
			assert c["trigger_check"] != "passed" or worst(root, name, pulses[cams[i][0][0]], pulses) < 0.5, (name, c)
		back = said["Back"]
		assert back["trigger_check"] != "refused", back
		if back["trigger_check"] == "passed":
			assert worst(root, "Back", pulses[places - 1], pulses) < 0.5, back
		elif say:
			# Something was there to count them: a count, or a camera with frames beside both ends of the time gone
			parts = [p for p in np.split(pulses[places - 1], np.searchsorted(places, [b for _, b in gone])) if len(p)]
			beside = all(any(k[0][a - 1:a + 5].any() and k[0][max(0, b - 5):b + 1].any() for k, _, _, _ in cams) for a, b in gone)
			assert not beside or min(p[-1] - p[0] for p in parts) < 1.2 or "unplugged" not in back["trigger_check_why"], back
