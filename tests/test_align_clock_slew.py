"""
campy-align while the computer's own clock is put right (campy/triggercheck.py, ClockMoved).

campy's host clock on Linux is CLOCK_MONOTONIC. It never jumps, but NTP slews it: the kernel takes up what it is off by little by
little, 1/8 to 1/512 of the rest each second (adjtimex(2)). Hours without a network, or a recording begun just after the computer, can
leave 0.1 s and more; every frame then arrives that much later, or sooner, from there on. Taken for frames that came late, that
bent each camera's times: three good cameras were "unconfirmed", or refused (found by the red team before campy 2.15.0). The
slews here are made up after the manual; none was measured on a rig.
"""

import csv, json

import numpy as np
import pytest

import test_align_replug as rp
import test_triggercheck as made
from campy import align, triggercheck
from test_align import HOST0

N = 36000 # 10 min at 60 fps
NAMES = ("CamA", "CamB", "CamC")


def slewed(root, at_s, by_s, tau_s):
	"""Every time on the computer's clock in the recording's files, as the slewed clock had it."""
	start = HOST0 + at_s * 1e9

	def clock(ns):
		ns = np.asarray(ns, np.int64)
		after = np.maximum(ns - start, 0) / 1e9
		return ns + np.rint(by_s * 1e9 * (1 - np.exp(-after / tau_s))).astype(np.int64)
	for path in root.glob("*/hosttimes.npy"):
		np.save(path, clock(np.load(path)))
	for path in root.glob("*/ratcam_*.csv"):
		rows = list(csv.reader(open(path)))
		i = rows[0].index("host_ns")
		host = clock([int(r[i]) for r in rows[1:]])
		for r, h in zip(rows[1:], host):
			r[i] = int(h)
		with open(path, "w", newline="") as f:
			csv.writer(f).writerows(rows)
	box = root / "box"
	if box.is_dir():
		lines = [line.split(" ", 1) for line in (box / "campy-box.board.txt").read_text().splitlines()]
		(box / "campy-box.board.txt").write_text("".join("{} {}\n".format(h, rest) for h, (_, rest) in zip(clock([int(n) for n, _ in
			lines]).tolist(), lines)))
		record = json.loads((box / "campy-box.cameras.json").read_text())
		record["t0_host_ns"] = int(clock(record["t0_host_ns"]))
		(box / "campy-box.cameras.json").write_text(json.dumps(record))
		events = [json.loads(line) for line in (box / "campy-box.events.jsonl").read_text().splitlines()]
		for e in events:
			if "host_ns" in e:
				e["host_ns"] = int(clock(e["host_ns"]))
		(box / "campy-box.events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))


def good(root, kind):
	pulses = rp.record(root, kind, [(N, 5.0)], NAMES)
	for i, name in enumerate(NAMES):
		made.camera(root, name, pulses, ppm=20.0 - 15 * i, seed=i, pc_ppm=rp.PC_PPM)


@pytest.mark.parametrize("by_s, tau_s", [(0.0, 8), (0.1, 8), (-0.2, 8), (0.35, 64), (0.35, 512)])
@pytest.mark.parametrize("kind", ["arduino", "external", "ratcam", "box"])
def test_good_cameras_are_not_blamed_for_the_computers_clock(tmp_path, kind, by_s, tau_s):
	good(tmp_path, kind)
	slewed(tmp_path, 200.0, by_s, tau_s)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	said = {cams[name]["trigger_check"] for name in NAMES}
	if kind in ("ratcam", "box"): # a doubt is no news there: 2.14.0 had it too
		assert "refused" not in said, {name: cams[name].get("trigger_check_why") for name in NAMES}
	else:
		assert said == {"passed"}, {name: cams[name].get("trigger_check_why") for name in NAMES}


@pytest.mark.parametrize("by_s, tau_s", [(0.0, 8), (0.05, 8), (0.1, 8), (0.35, 8)])
@pytest.mark.parametrize("kind", ["pico", "arduino", "external"])
def test_a_camera_replugged_meanwhile_never_passes_on_other_triggers(tmp_path, kind, by_s, tau_s):
	# With a Pico it passed 3 to 21 triggers off: the time it was gone was read from a clock that had moved
	pulses = rp.record(tmp_path, kind, [(N, 5.0)], NAMES)
	places = {name: np.arange(1, N + 1) for name in NAMES}
	for i, name in enumerate(("CamA", "CamC")):
		made.camera(tmp_path, name, pulses, ppm=20.0 - 15 * i, seed=i, pc_ppm=rp.PC_PPM)
	places["CamB"] = rp.replugged(tmp_path, "CamB", pulses, [(11900, 15000)])
	slewed(tmp_path, 200.0, by_s, tau_s)
	cams = align.Run(str(tmp_path), log=lambda *_: None)["cameras"]
	off = {name: sorted({t - p for p, t in rp.triggers(tmp_path, name, places[name]).items()}) for name in NAMES
		if cams[name]["trigger_check"] == "passed"}
	assert all(o == [0] for o in off.values()), (off, cams["CamB"].get("unplugged"))
	assert by_s or len(off) == 3 # with the clock left alone, all of them pass


def test_one_cameras_late_frames_are_not_the_computers_clock():
	# A minute in which every frame of one camera came 60 ms late shows in that camera alone
	t = np.arange(N) / 60
	def camera(late):
		return {"ratcam": False, "t": t, "host_ns": (1e9 * (t + 5 + late(t))).astype(np.int64)}
	still, minute = (lambda t: 0 * t), (lambda t: 0.06 * ((t >= 120) & (t < 180)))
	slew = lambda t: 0.1 * (1 - np.exp(-np.maximum(t - 200, 0) / 8))
	assert not triggercheck.ClockMoved([camera(still), camera(still), camera(minute)])
	assert triggercheck.ClockMoved([camera(slew), camera(slew), camera(slew)])
	assert triggercheck.ClockMoved([camera(slew)]) is None # alone, it can't be told
