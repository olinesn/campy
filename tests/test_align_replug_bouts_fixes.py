"""
What a second attack broke in the fixes for the first (test_align_replug_bouts_attack.py), on 2 January 2027: they held at 60 frames a
second, in the recordings they were made for. Each fault kept as the test that proved it; but for the last one's, dev had them too.
"""

import numpy as np
import pytest

import test_triggercheck as made
from test_align_replug import replugged, triggers
from test_align_replug_breaks import checks, closed, run


def recorded(root, monkeypatch, fps, bouts, good, back=None, bare=(), good_ppm=0.0):
	"""
	A recording with a Pico that closed. good: {camera: the places in the pulses it has no frame of}. back: (its last frame before it was
	unplugged, its first back, the places it has no frame of, (from, to, by how many periods those frames came later)). bare: cameras without a
	hosttimes.npy. Returns (the cameras' checks, {camera: how far off each frame's trigger is}).
	"""
	monkeypatch.setattr(made, "FPS", fps)
	pulses = made.bout_pulses(bouts)
	every, places = np.arange(1, len(pulses) + 1), {}
	for i, (name, lacks) in enumerate(good.items()):
		places[name] = np.setdiff1d(every, lacks)
		made.camera(root, name, pulses[places[name] - 1], ppm=good_ppm, jitter_s=1e-6, lag_s=0.007, seed=i, pc_ppm=30.0, fps=fps)
	if back is not None:
		last, first, lacks, late = back
		number = (lambda place: int(np.searchsorted(places[next(iter(good))], place, side="right"))) if good else None
		places["Back"] = mine = replugged(root, "Back", pulses, [(last, first)], ppm=-15.0, lag_s=0.007, others=number, pc_ppm=30.0,
			had=~np.isin(every, lacks), fps=fps)
		if late is not None:
			host = np.load(root / "Back" / "hosttimes.npy")
			host[(mine >= late[0]) & (mine <= late[1])] += int(late[2] / fps * 1e9)
			np.save(root / "Back" / "hosttimes.npy", np.maximum.accumulate(host))
	for name in bare:
		(root / name / "hosttimes.npy").unlink()
	made.pico_record(root, bouts)
	closed(root, *places)
	return run(root), places, np.rint(pulses * fps).astype(int) + 1


def off_by(root, cams, places, true):
	return {c: sorted({g - int(true[p - 1]) for p, g in triggers(root, c, q).items()}) for c, q in places.items() if cams[c]["aligned"]}


@pytest.mark.parametrize("fps, every, later, others", [(60, 7200, 3, 2), (60, 7200, 10, 2), (120, 3600, 1.5, 2), (200, 3600, 3, 2), (60, 7200, 0.5, 0),
	(120, 300, 0.6, 2), (200, 300, 0.6, 2), (200, 300, 0.65, 2)])
def test_a_missed_first_pulse_and_frames_that_take_longer_since_the_replug(tmp_path, monkeypatch, fps, every, later, others):
	# The clock, set by the later bouts, puts its first frame a pulse or more before the bout: that is not "on the first pulse"
	n = 10 * fps
	gone = (n + 6 * fps, 2 * n + 3 * fps) if every > 300 else (n - 3 * fps, n + 5 * fps)
	good = {"Cam{}".format(i): [] for i in range(others)}
	cams, *rest = recorded(tmp_path, monkeypatch, fps, [(n, 5.0 + every * i) for i in range(4)], good, (*gone, [1], (gone[1], 4 * n, later)))
	off = off_by(tmp_path, cams, *rest)
	assert all(cams[c]["trigger_check"] == "passed" and off[c] == [0] for c in good), checks(cams)
	assert cams["Back"]["trigger_check"] == "unconfirmed" or len(off["Back"]) == 1, (off, cams["Back"]["unplugged"])


@pytest.mark.parametrize("fps, every, later", [(60, 7200, 0.8), (60, 7200, 3), (200, 1800, 3), (200, 3600, 1.5)])
def test_late_frames_before_a_replug_do_not_say_how_fast_the_clock_runs_for_another_camera(tmp_path, monkeypatch, fps, every, later):
	# They make the time it was gone too short, and its times with it. Cam0 lacks a frame of every bout, and passed up to 3 triggers off
	n = 10 * fps
	last = n + 6 * fps
	cams, *rest = recorded(tmp_path, monkeypatch, fps, [(n, 5.0 + every * i) for i in range(4)], {"Cam0": [100 + n * i for i in range(4)]},
		(last, 2 * n + 3 * fps, [2 * n + 5 * fps, 3 * n + 5 * fps], (last - 5 * fps, last, later)))
	off = off_by(tmp_path, cams, *rest)
	assert cams["Cam0"]["trigger_check"] == "unconfirmed" or len(off["Cam0"]) == 1, (off, checks(cams))


def test_nor_for_another_one_that_was_unplugged_itself(tmp_path, monkeypatch):
	# Late's last second before it went came 0.33 s late. Back had no late frame, and passed with its first bout 15 triggers off
	fps, bouts = 30, [(77, 5.0), (60, 3607 + 17 / 30), (202, 3619 + 17 / 30), (60, 5426.3)]
	monkeypatch.setattr(made, "FPS", fps)
	pulses = made.bout_pulses(bouts)
	every, places = np.arange(1, len(pulses) + 1), {}
	for i, (name, gone, lacks, ppm) in enumerate([("Late", (110, 341), [359], 6.0), ("Back", (62, 284), [1, 222], -10.0)]):
		places[name] = replugged(tmp_path, name, pulses, [gone], ppm=ppm, lag_s=0.006, others=None, pc_ppm=-35.9, had=~np.isin(every, lacks), fps=fps, seed=i)
	host = np.load(tmp_path / "Late" / "hosttimes.npy")
	host[(places["Late"] >= 78) & (places["Late"] <= 110)] += int(10 / fps * 1e9)
	np.save(tmp_path / "Late" / "hosttimes.npy", np.maximum.accumulate(host))
	made.pico_record(tmp_path, bouts)
	closed(tmp_path, *places)
	cams = run(tmp_path)
	off = off_by(tmp_path, cams, places, np.rint(pulses * fps).astype(int) + 1)
	assert cams["Back"]["trigger_check"] == "unconfirmed" or len(off["Back"]) == 1, (off, cams["Back"]["unplugged"])


def test_without_one_cameras_arrival_times_all_is_as_it_was(tmp_path, monkeypatch):
	# No camera was unplugged. An earlier version of the fixes doubted Cam1, which lacks a frame of every bout
	cams, *rest = recorded(tmp_path, monkeypatch, 60, [(600, 5.0 + 300 * i) for i in range(4)], {"Cam0": [], "Cam1": [100 + 600 * i for i in range(4)],
		"Bare": []}, bare=["Bare"], good_ppm=20.0)
	off = off_by(tmp_path, cams, *rest)
	assert set(map(tuple, off.values())) == {(0,)} and {c[0] for c in checks(cams).values()} == {"passed"}, (off, checks(cams))
