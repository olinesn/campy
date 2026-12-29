"""iobox-clock.json: the box's board time on lab time (TAI), written and read by one implementation, on simulated time."""

import json, os, re

import numpy as np
import pytest

from campy.iobox import clockfile
from labclock_sim import Board, DAY_NS, LAB0_NS, RealSyncJson
import test_labsync # its helpers: a whole recording, each file from its real writer

GOOD = dict(tai_offset_s=37, tai_offset_valid=True, time_source={"kind": "ptp", "port_state": "SLAVE"},
	recording={"sync_seed": 1, "t0_board_us": 5_000_000})


@pytest.fixture
def sync(tmp_path):
	# sync.json from campy-acquire's own writer, not a copy of one
	return RealSyncJson(tmp_path / "rec")


def edge_errors_ns(cf, board, board_us):
	lab, status = cf.Lab(board_us)
	assert (status == "fit").all()
	return lab - board.Lab(board_us)


def test_route_a_puts_every_sync_edge_on_lab_time_and_rejects_the_late_stamps(tmp_path, sync):
	# 10 minutes; the Pi's stamps 2.5 us late (the delay subtracted) with 0.8 us of scatter, and three stamps 300 us
	# late (a loaded Pi): each rejected and counted, every edge's lab time within a few us of the truth
	board = Board()
	stamps, up = board.PiStamps(sync, 600, outliers={50: 300_000, 51: 250_000, 400: 400_000})
	fit = clockfile.FitRouteA(sync, stamps, 37, 2500, delay_source="B4, idle", line="GPIO 17")
	assert fit["problem"] is None and fit["gaps"] == []
	assert fit["rejected"]["count"] == 3
	assert sorted(r["board_us"] for r in fit["rejected"]["edges"]) == sorted(int(up[i]) for i in (50, 51, 400))
	assert fit["inputs"]["matched"] == len(up) and fit["inputs"]["unmatched"] == 0
	assert fit["stamp_delay_ns"] == {"subtracted": 2500, "source": "B4, idle"}
	assert len(fit["segments"]) == 20 # 30 s each
	clockfile.Write(tmp_path, "box-a", {"a": fit}, "a", **dict(GOOD, recording={"sync_seed": sync["seed"], "t0_board_us": 7}))
	cf = clockfile.Read(tmp_path)
	err = edge_errors_ns(cf, board, up)
	assert np.percentile(np.abs(err), 99) < 3_000 and np.abs(np.delete(err, [50, 51, 400])).max() < 4_000
	# Between the edges too: every camera frame's rise at 60 fps
	frames = np.arange(0, 600e6, 16666, dtype=np.int64) + 8333
	assert np.abs(edge_errors_ns(cf, board, frames)).max() < 3_000


def test_a_stamp_delay_not_subtracted_is_a_bias_the_fit_keeps():
	# The fit can't see a delay: subtracting the wrong one moves every lab time by the difference (no wander here, so
	# the line fits to the ns)
	board = Board(wander_ns=0)
	sync = dict(seed=5, width_us=10000, min_gap_ms=200, max_gap_ms=1000, frame_period_us=16666)
	stamps, up = board.PiStamps(sync, 300, delay_ns=10_000, jitter_ns=0)
	right = clockfile.FitRouteA(sync, stamps, 37, 10_000)
	wrong = clockfile.FitRouteA(sync, stamps, 37, 0)
	rec = lambda fit: clockfile.ClockFile(clockfile._Plain(clockfile.Record("b", {"a": fit}, "a", **GOOD)))
	assert np.abs(edge_errors_ns(rec(right), board, up)).max() <= 2
	assert np.abs(edge_errors_ns(rec(wrong), board, up) - 10_000).max() <= 2


def test_route_b_names_each_pps_and_fits_to_the_boards_tick():
	board = Board(ppm=-23.0)
	stamp, pi = board.Pps(600, t0_board_us=5_000_000)
	pi[100] += 600_000_000 # the Pi heard of one 0.6 s late: named the next second, which another stamp has
	fit = clockfile.FitRouteB(stamp, pi, t0_board_us=5_000_000)
	assert fit["inputs"]["misnamed"] == 2 and fit["rejected"]["count"] == 2
	assert all("same lab second" in r["why"] for r in fit["rejected"]["edges"])
	cf = clockfile.ClockFile(clockfile._Plain(clockfile.Record("b", {"b": fit}, "b", **GOOD)))
	frames = np.arange(0, 590e6, 16666, dtype=np.int64)
	assert np.abs(edge_errors_ns(cf, board, frames)).max() < 1_500 # the board's 1 us tick, and the wander


def test_the_writer_refuses_a_box_37_s_off_and_writes_nothing(tmp_path, sync):
	board = Board()
	stamps, _ = board.PiStamps(sync, 120)
	fit = clockfile.FitRouteA(sync, stamps, 37, 2500)
	for offset, valid, said in [(0, True, "is 0 s, not 37"), (37, False, "not marked valid"), (36, True, "36")]:
		with pytest.raises(clockfile.ClockFileError, match=said):
			clockfile.Write(tmp_path, "box", {"a": fit}, "a", offset, valid, {"kind": "ptp"})
	assert os.listdir(tmp_path) == ["rec"] # no file, not even a partial one
	# Route a converts each stamp with its own offset: one stamp at 36 s (a leap second's wrong side) refuses too
	offsets = np.full(len(stamps), 37)
	offsets[7] = 36
	with pytest.raises(clockfile.ClockFileError, match="36"):
		clockfile.FitRouteA(sync, stamps, offsets, 2500)
	assert clockfile.FitRouteA(sync, stamps, np.full(len(stamps), 37), 2500)["segments"]


@pytest.mark.parametrize("recording,said", [(None, "t0_board_us"), ({"sync_seed": 1}, "t0_board_us"),
	({"t0_board_us": 5}, "sync_seed")])
def test_the_writer_refuses_a_file_that_does_not_name_its_recording(tmp_path, recording, said):
	# A file that can't say which recording it is for was taken for any: campy-labsync now refuses it, so never write one
	fit = clockfile.FitEdges(np.arange(0, 60_000_000, 500_000), LAB0_NS + np.arange(0, 60_000_000, 500_000) * 1000, "a")
	with pytest.raises(clockfile.ClockFileError, match="recording needs " + said):
		clockfile.Write(tmp_path, "box", {"a": fit}, "a", **dict(GOOD, recording=recording))
	assert os.listdir(tmp_path) == []
	# Route b's fit isn't matched to a sync line: a recording without one has no seed, and is named all the same
	b = clockfile.FitEdges(np.arange(0, 60_000_000, 1_000_000), LAB0_NS + np.arange(0, 60_000_000, 1_000_000) * 1000, "b")
	clockfile.Write(tmp_path, "box", {"b": b}, "b", **dict(GOOD, recording={"t0_board_us": 5}))
	assert clockfile.Read(tmp_path).data["recording"] == {"sync_seed": None, "t0_board_us": 5, "folder": None}


def test_a_60_s_unplugged_sync_tap_is_a_gap_never_fitted_across(sync):
	board = Board(wander_ns=0)
	rises = board.SyncRises(sync, 600)
	lost = np.flatnonzero((rises > 200e6) & (rises < 260e6))
	stamps, up = board.PiStamps(sync, 600, drop=[lost])
	fit = clockfile.FitRouteA(sync, stamps, 37, 2500)
	(gap,) = fit["gaps"]
	assert gap["verified"] is False and "no edges for 6" in gap["why"]
	assert gap["from_board_us"] < 200e6 and gap["to_board_us"] > 260e6
	assert not any(s["from_board_us"] < gap["from_board_us"] < s["to_board_us"] or
		s["from_board_us"] < gap["to_board_us"] < s["to_board_us"] for s in fit["segments"])
	cf = clockfile.ClockFile(clockfile._Plain(clockfile.Record("b", {"a": fit}, "a", **GOOD)))
	lab, status = cf.Lab([100e6, 230e6, 400e6])
	assert list(status) == ["fit", "gap", "fit"]
	assert abs(int(lab[1]) - int(board.Lab([230_000_000])[0])) < 5_000 # bridged well, but not verified


def test_holdover_cuts_the_fit_and_is_named(sync):
	board = Board()
	stamps, up = board.PiStamps(sync, 900)
	hold = [{"from_tai_ns": int(board.Lab([300_000_000])[0]), "to_tai_ns": int(board.Lab([420_000_000])[0]),
		"state": "holdover"}]
	fit = clockfile.FitRouteA(sync, stamps, 37, 2500, holdover=hold)
	(gap,) = fit["gaps"]
	assert "holdover" in gap["why"] and 290e6 < gap["from_board_us"] <= 300e6 and 420e6 <= gap["to_board_us"] < 430e6
	cf = clockfile.ClockFile(clockfile._Plain(clockfile.Record("b", {"a": fit}, "a", holdover=hold, **GOOD)))
	assert list(cf.Lab([350e6])[1]) == ["gap"]
	assert cf.data["holdover"][0]["state"] == "holdover"


@pytest.mark.parametrize("route", ["a", "b"])
@pytest.mark.parametrize("held_s", [0.05, 1.5, 3.0, 10.0])
def test_what_falls_in_a_holdover_is_never_fit_however_short_it_is(sync, route, held_s):
	# The box named the gap a holdover cut, but a board time within 2 s of either side read "fit": all of a holdover
	# shorter than about 4 s. The 2 s are for the recording's two ends only
	board = Board()
	from_us, to_us = 100_000_000, 100_000_000 + int(held_s * 1e6)
	hold = [{"from_tai_ns": int(board.Lab([from_us])[0]), "to_tai_ns": int(board.Lab([to_us])[0]), "state": "holdover"}]
	if route == "a":
		stamps, up = board.PiStamps(sync, 300)
		fit = clockfile.FitRouteA(sync, stamps, 37, 2500, holdover=hold)
	else:
		fit = clockfile.FitRouteB(*board.Pps(300), holdover=hold)
	(gap,) = fit["gaps"]
	assert gap["from_board_us"] <= from_us and to_us <= gap["to_board_us"] and "holdover" in gap["why"]
	cf = clockfile.ClockFile(clockfile._Plain(clockfile.Record("b", {route: fit}, route, holdover=hold, **GOOD)))
	inside = np.arange(gap["from_board_us"] + 1, gap["to_board_us"], 1000)
	lab, status = cf.Lab(inside)
	assert set(status) == {"gap"} and np.abs(lab - board.Lab(inside)).max() < 4_000 # bridged well, not verified
	edges = [gap["from_board_us"], gap["to_board_us"]]
	assert list(cf.Lab(edges)[1]) == ["fit", "fit"] # the edges on either side are the fit's own


def test_campy_labsync_calls_the_frames_in_a_short_holdover_not_verified(tmp_path):
	# The same through campy-labsync, on campy-acquire's sync.json and campy-align's aligned.csv: 3 s of holdover left
	# every frame "fit" and the camera meeting its target
	rec = tmp_path / "2026-12-20_12-00-00"
	board = Board()
	sync = test_labsync.start(rec)
	hold = [{"from_tai_ns": int(board.Lab([100_000_000])[0]), "to_tai_ns": int(board.Lab([103_000_000])[0]),
		"state": "holdover", "source": "phc2sys: offset past 1 us"}]
	test_labsync.clock(rec, sync, board, holdover=hold)
	test_labsync.cameras(rec)
	test_labsync.session(rec, board)
	out, text, s = test_labsync.run(rec)
	inside = [r for r in test_labsync.rows(rec, "CamA") if 100_000_000 <= int(r["board_us"]) <= 103_000_000]
	assert len(inside) == 180 and {r["status"] for r in inside} == {"gap"}
	(w,) = s["CamA"]["not_verified"]
	assert s["CamA"]["verdict"] == "not verified" and "holdover" in w["why"] and "holdover" in text


def test_a_holdover_at_a_recordings_end_is_not_reached_into(sync):
	# The time source lost 280 s into 300 s, and never back; and locked only 20 s in. No edge beyond, so no gap to
	# bridge: what is in the holdover has no lab time, not 2 s more of the line
	board = Board()
	at = lambda us: int(board.Lab([us])[0])
	hold = [{"from_tai_ns": at(-5_000_000), "to_tai_ns": at(20_000_000), "state": "unlocked"},
		{"from_tai_ns": at(280_000_000), "to_tai_ns": at(310_000_000), "state": "holdover"}]
	stamps, up = board.PiStamps(sync, 300)
	fit = clockfile.FitRouteA(sync, stamps, 37, 2500, holdover=hold)
	cf = clockfile.ClockFile(clockfile._Plain(clockfile.Record("b", {"a": fit}, "a", holdover=hold, **GOOD)))
	first, last = cf.Span()
	assert 20e6 <= first < 21e6 and 279e6 < last <= 280e6
	lab, status = cf.Lab([19_500_000, first, 150_000_000, last, 280_500_000])
	assert list(status) == ["none", "fit", "fit", "fit", "none"]
	assert lab[0] == clockfile.NONE_NS and lab[4] == clockfile.NONE_NS


def test_before_and_after_every_fit_there_is_no_lab_time(sync):
	board = Board()
	rises = board.SyncRises(sync, 300)
	stamps, up = board.PiStamps(sync, 300, drop=[np.flatnonzero(rises < 60e6)]) # the box started stamping late
	fit = clockfile.FitRouteA(sync, stamps, 37, 2500)
	cf = clockfile.ClockFile(clockfile._Plain(clockfile.Record("b", {"a": fit}, "a", **GOOD)))
	first, last = cf.Span()
	lab, status = cf.Lab([first - 10_000_000, first - 1_000_000, last + 1_000_000, last + 10_000_000])
	assert list(status) == ["none", "fit", "fit", "none"] # within 2 s of the ends: the line goes on
	assert lab[0] == clockfile.NONE_NS and lab[3] == clockfile.NONE_NS


def test_a_recording_across_midnight_tai_reads_through_it(tmp_path, sync):
	# 00:00 TAI (6:59:23 PM in Princeton in winter) 5 minutes into a 10-minute recording: lab time just goes on
	board = Board(lab0_ns=20_808 * DAY_NS - 300 * 1_000_000_000)
	stamps, up = board.PiStamps(sync, 600)
	fit = clockfile.FitRouteA(sync, stamps, 37, 2500)
	clockfile.Write(tmp_path, "box", {"a": fit}, "a", **GOOD)
	lab, status = clockfile.Read(tmp_path).Lab(up)
	assert (status == "fit").all() and lab.min() < 20_808 * DAY_NS < lab.max()
	assert np.abs(lab - board.Lab(up)).max() < 4_000


def test_the_file_round_trip_keeps_every_nanosecond_and_both_routes(tmp_path, sync):
	board = Board()
	stamps, up = board.PiStamps(sync, 300)
	pps, pi = board.Pps(300)
	fits = {"a": clockfile.FitRouteA(sync, stamps, 37, 2500), "b": clockfile.FitRouteB(pps, pi)}
	record = clockfile.Write(tmp_path / "iobox-clock.json", "dp-box", fits, "b",
		written_tai_ns=LAB0_NS + 400 * 10**9, holdover=[], **dict(GOOD, recording={"sync_seed": sync["seed"],
		"t0_board_us": 5_000_000, "folder": "2026-12-20_17-00-00"}))
	text = (tmp_path / "iobox-clock.json").read_text()
	data = json.loads(text) # plain JSON, no NaN or Infinity
	assert data == record and data["format"] == "iobox-clock/1" and data["route"] == "b"
	assert data["fits"]["a"]["segments"][0]["lab0_ns"] > 1.79e18 and isinstance(data["fits"]["a"]["segments"][0]["lab0_ns"], int)
	assert data["writer"]["module"] == "campy.iobox.clockfile" and data["recording"]["sync_seed"] == sync["seed"]
	b = clockfile.Read(tmp_path)
	a = clockfile.Read(tmp_path, route="a")
	assert b.route == "b" and a.route == "a"
	lab_a, _ = a.Lab(up)
	lab_b, _ = b.Lab(up)
	assert np.abs(lab_a - lab_b).max() < 4_000 # the two routes agree (B4 compares them on one run)


def test_reading_refuses_what_isnt_a_version_1_clock_file(tmp_path):
	path = tmp_path / "iobox-clock.json"
	with pytest.raises(clockfile.ClockFileError, match="No such file"):
		clockfile.Read(path)
	path.write_text("{not json")
	with pytest.raises(clockfile.ClockFileError, match="not JSON"):
		clockfile.Read(path)
	path.write_text(json.dumps({"format": "iobox-clock/2"}))
	with pytest.raises(clockfile.ClockFileError, match="update campy"):
		clockfile.Read(path)
	path.write_text(json.dumps({"format": "campy-session/1"}))
	with pytest.raises(clockfile.ClockFileError, match="not an iobox-clock"):
		clockfile.Read(path)


def test_a_route_with_too_few_edges_says_so():
	fit = clockfile.FitRouteB([1_000_000, 2_000_000], [LAB0_NS + 10**9, LAB0_NS + 2 * 10**9])
	assert fit["segments"] == [] and "too few" in fit["rejected"]["edges"][0]["why"] and fit["problem"]
	cf = clockfile.ClockFile(clockfile._Plain(clockfile.Record("b", {"b": fit}, "b", **GOOD)))
	assert list(cf.Lab([1_500_000])[1]) == ["none"]


def test_a_refused_box_leaves_a_note_that_says_why_and_reading_says_it_too(tmp_path, sync):
	# The daemon's path when the TAI offset is unset: Write refuses, WriteRefused leaves the note, campy saves the
	# note's text in the recording's folder, and reading the folder says why there is no clock file
	board = Board()
	stamps, up = board.PiStamps(sync, 120)
	fit = clockfile.FitRouteA(sync, stamps, 37, 2500)
	box_dir, rec_dir = tmp_path / "box", tmp_path / "recording"
	box_dir.mkdir()
	rec_dir.mkdir()
	with pytest.raises(clockfile.ClockFileError) as refused:
		clockfile.Write(box_dir, "box", {"a": fit}, "a", 0, True, {"kind": "ptp"})
	note = clockfile.WriteRefused(box_dir, "box", str(refused.value), 0, True, 1_797_778_763_000_000_000,
		"/var/lib/iobox/stamps/2026-12-20_17-00-00", {"kind": "ptp", "port_state": "SLAVE"},
		{"sync_seed": sync["seed"], "folder": "2026-12-20_17-00-00"})
	assert os.listdir(box_dir) == ["iobox-clock.refused.json"]
	text = (box_dir / "iobox-clock.refused.json").read_text()
	assert text == clockfile.Text(note) and json.loads(text)["refused"]["at_realtime_ns"] == 1_797_778_763_000_000_000
	assert clockfile.Save(rec_dir, text) == str(rec_dir / "iobox-clock.refused.json")
	assert (rec_dir / "iobox-clock.refused.json").read_text() == text # saved unchanged
	with pytest.raises(clockfile.ClockFileError, match="refused to write it: the kernel's TAI offset is 0 s") as e:
		clockfile.Read(rec_dir)
	assert "raw stamps are kept at /var/lib/iobox/stamps" in str(e.value) and e.value.refused["box"] == "box"
	with pytest.raises(clockfile.ClockFileError, match="a refused note, not a clock file"):
		clockfile.Read(rec_dir / "iobox-clock.refused.json")
	assert clockfile.ReadRefused(rec_dir)["refused"]["tai_offset_s"] == 0
	# A good file saved later (the box fixed, the fit redone from the raw stamps) replaces the note
	good = clockfile.Write(box_dir, "box", {"a": fit}, "a", **GOOD)
	assert os.listdir(box_dir) == ["iobox-clock.json"]
	clockfile.Save(rec_dir, clockfile.Text(good))
	assert os.listdir(rec_dir) == ["iobox-clock.json"] and clockfile.ReadRefused(rec_dir) is None
	assert (clockfile.Read(rec_dir).Lab(up)[1] == "fit").all()
	# What isn't either is refused, and nothing is saved
	for bad, said in [("{oops", "not JSON"), ('{"format": "iobox-clock/2"}', "not an iobox-clock/1"),
			('{"format": "iobox-clock/1"}', "no tai_offset")]:
		with pytest.raises(clockfile.ClockFileError, match=said):
			clockfile.Save(rec_dir, bad)
	assert os.listdir(rec_dir) == ["iobox-clock.json"]


@pytest.mark.parametrize("stop", ["held", "killed"])
@pytest.mark.parametrize("first,then", [("clock", "note"), ("note", "clock")])
def test_a_save_stopped_between_its_two_steps_never_leaves_a_withdrawn_clock_file_in_use(tmp_path, sync, monkeypatch,
		first, then, stop):
	# Save puts the new file in place and removes the other. Stopped between the two (killed, or Windows refusing to
	# remove a file another program holds open), a refused note stood beside the clock file it withdrew, and Read took
	# the clock file
	board = Board()
	stamps, up = board.PiStamps(sync, 120)
	fit = clockfile.FitRouteA(sync, stamps, 37, 2500)
	text = {"clock": clockfile.Text(clockfile.Record("box", {"a": fit}, "a", **GOOD)), "note": clockfile.Text(
		clockfile.Refusal("box", "the kernel's TAI offset is 0 s, not 37 s", 0, True, 1_797_778_763_000_000_000, None))}
	rec_dir = tmp_path / "recording"
	rec_dir.mkdir()
	clockfile.Save(rec_dir, text[first])
	real_remove = os.remove

	def remove(path, *a, **k):
		if str(path).endswith(".json"):
			if stop == "killed":
				raise KeyboardInterrupt
			raise PermissionError(13, "The process cannot access the file because it is being used by another process",
				str(path))
		real_remove(path, *a, **k)
	monkeypatch.setattr(os, "remove", remove)
	with pytest.raises((PermissionError, KeyboardInterrupt)): # said at the time
		clockfile.Save(rec_dir, text[then])
	monkeypatch.undo()
	assert not list(rec_dir.glob("*.partial"))
	with pytest.raises(clockfile.ClockFileError, match="refused to write it: the kernel's TAI offset is 0 s") as e:
		clockfile.Read(rec_dir)
	assert e.value.refused["box"] == "box"
	with pytest.raises(clockfile.ClockFileError, match="refused to write it"): # by the file's own path too
		clockfile.Read(rec_dir / "iobox-clock.json")
	# The box sends a clock file again while the old one is still held, so it can't be replaced either: the note must not
	# go first, which would leave the withdrawn clock file alone
	if (rec_dir / "iobox-clock.json").exists():
		def replace(src, dst):
			raise PermissionError(13, "The process cannot access the file because it is being used by another process", str(dst))
		monkeypatch.setattr(os, "replace", replace)
		with pytest.raises(PermissionError):
			clockfile.Save(rec_dir, text["clock"])
		monkeypatch.undo()
		with pytest.raises(clockfile.ClockFileError, match="refused to write it"):
			clockfile.Read(rec_dir)
	# Saved again with nothing in the way, the last word stands, alone
	clockfile.Save(rec_dir, text[then])
	assert os.listdir(rec_dir) == ["iobox-clock.json" if then == "clock" else "iobox-clock.refused.json"]
	if then == "clock":
		assert (clockfile.Read(rec_dir).Lab(up)[1] == "fit").all()


def test_each_fit_keeps_the_holdover_windows_it_was_given_with_their_source(sync):
	# Route b's holdover is the ESP32-P4's lock, which only the fit knows; the file's top-level holdover is the Pi's
	board = Board()
	pps, pi = board.Pps(600)
	p4 = [{"from_tai_ns": int(board.Lab([200_000_000])[0]), "to_tai_ns": int(board.Lab([260_000_000])[0]),
		"state": "unlocked", "source": "ESP32-P4: PPS more than 50 us off the Pi's whole second"}]
	fit = clockfile.FitRouteB(pps, pi, holdover=p4)
	assert fit["holdover"] == p4 and len(fit["gaps"]) == 1 and "unlocked" in fit["gaps"][0]["why"]
	pi_hold = [{"from_tai_ns": LAB0_NS + 500 * 10**9, "to_tai_ns": LAB0_NS + 501 * 10**9, "state": "holdover"}]
	record = clockfile._Plain(clockfile.Record("b", {"b": fit}, "b", holdover=pi_hold, **GOOD))
	assert record["holdover"][0]["source"] is None and record["fits"]["b"]["holdover"][0]["source"].startswith("ESP32")
	assert clockfile.FitRouteB(pps, pi)["holdover"] == []


# ------------------------------------------------------------------ a step in the clock that stamps the edges

def stepped(board, sync, seconds, step_ns, at_s, route="a", back_s=None, **more):
	"""The fit of a recording whose clock steps by step_ns at_s of board time after its first edge (and back, back_s
	later), as an NTP step or a `date` on the Pi makes it, and the board us of the step."""
	if route == "a":
		stamps, up = board.PiStamps(sync, seconds, **more)
	else:
		up, stamps = board.Pps(seconds)
	at = int(up[0]) + int(at_s * 1e6)
	on = (up >= at) & (up < (at + int(back_s * 1e6) if back_s else np.inf))
	# Route b's clock is the ESP32-P4's, whose pulses the board stamps: they come early by the step
	return (clockfile.FitRouteA(sync, stamps + on * step_ns, 37, 2500) if route == "a" else clockfile.FitRouteB(
		up - on * (step_ns // 1000), stamps)), at


def read_back(tmp_path, fits, use="a"):
	clockfile.Write(tmp_path, "box", fits, use, **GOOD)
	return clockfile.Read(tmp_path)


@pytest.mark.parametrize("at_s,step_ns", [(30, 2_000_000), (31.5, -2_000_000), (28.5, 2_000_000), (105, 2_000_000),
	(120, 100_000), (130, -100_000)])
def test_a_step_in_the_boxs_clock_is_never_passed_as_meets(tmp_path, at_s, step_ns):
	# A whole recording through campy-labsync, on campy-acquire's sync.json and campy-align's aligned.csv. At a join of
	# two 30 s pieces (30, 120 s) or within 2 s of one, each piece kept a clean line of its own: every frame was "fit" and
	# the cameras met their 20 us target, with those on one side of the step 2 ms off
	rec = tmp_path / "2026-12-20_12-00-00"
	sync = test_labsync.start(rec)
	board = Board()
	fit, at = stepped(board, sync, test_labsync.SECONDS, step_ns, at_s)
	clockfile.Write(rec, "rig-box", {"a": fit}, "a", **dict(GOOD, recording={"sync_seed": sync["seed"],
		"t0_board_us": sync["t0_board_us"], "folder": rec.name}))
	test_labsync.cameras(rec)
	test_labsync.session(rec, board)
	out, text, s = test_labsync.run(rec)
	frames = test_labsync.rows(rec, "CamA")
	off = np.array([int(r["lab_ns"]) for r in frames]) - board.Lab([int(r["board_us"]) for r in frames])
	assert np.abs(off).max() > abs(step_ns) * 0.9 # some frames really are off by the step
	assert {r["status"] for r in frames} == {"gap"} # and none says it is on the fit
	assert s["CamA"]["verdict"] in ("not verified", "fails") and out["status"] != "ok"
	(w,) = s["CamA"]["not_verified"]
	said = float(re.search(r"its clock steps by ([-+][\d,.]+) us", w["why"]).group(1).replace(",", ""))
	assert said == pytest.approx(step_ns / 1e3, rel=0.05) and w["why"] in text
	assert out["clock"]["gaps"][-1]["why"] in w["why"]


@pytest.mark.parametrize("route", ["a", "b"])
@pytest.mark.parametrize("at_s", [60, 61, 65, 75, 89])
def test_a_step_is_found_where_it_is_and_by_how_much(sync, route, at_s):
	board = Board()
	fit, at = stepped(board, sync, 300, 1_000_000, at_s, route)
	assert fit["steps"], "the box can warn as it writes the file"
	worst = max(fit["steps"], key=lambda s: abs(s["step_ns"]) / s["limit_ns"])
	assert abs(worst["step_ns"]) == pytest.approx(1_000_000, rel=0.01) and abs(worst["at_board_us"] - at) <= 16_000_000
	assert worst["limit_ns"] <= 40_000 and len(fit["steps"]) == 1 # one step, named once


def test_a_step_is_found_in_a_file_that_says_nothing_of_it(tmp_path, sync):
	# A file already written, or by a box with an earlier campy: no "steps" in it. The reader works it out
	board = Board()
	fit, at = stepped(board, sync, 300, 2_000_000, 60)
	clockfile.Write(tmp_path, "box", {"a": fit}, "a", **GOOD)
	path = tmp_path / "iobox-clock.json"
	data = json.loads(path.read_text())
	assert data["fits"]["a"].pop("steps") and data["fits"]["a"]["gaps"] == []
	path.write_text(json.dumps(data))
	cf = clockfile.Read(tmp_path)
	frames = np.arange(0, 299_000_000, 16_666)
	lab, status = cf.Lab(frames)
	assert cf.steps and set(status) == {"gap"} and lab.min() > LAB0_NS - 10**9 # the numbers are still given
	(whole,) = cf.fit["gaps"]
	assert whole["verified"] is False and "none of this fit is verified" in whole["why"]
	assert whole["from_board_us"] < frames[0] and frames[-1] < whole["to_board_us"]
	assert list(cf.Lab([-10_000_000, 310_000_000])[1]) == ["none", "none"]


def test_a_step_in_one_route_leaves_the_other_usable(tmp_path, sync):
	board = Board()
	a, _ = stepped(board, sync, 300, 2_000_000, 60)
	fits = {"a": a, "b": clockfile.FitRouteB(*board.Pps(300))}
	assert set(read_back(tmp_path, fits, "a").Lab([100_000_000])[1]) == {"gap"}
	assert set(clockfile.Read(tmp_path, route="b").Lab([100_000_000])[1]) == {"fit"}


@pytest.mark.parametrize("hold", [False, True])
def test_a_step_across_a_gap_is_found_and_an_honest_gap_is_not_one(tmp_path, sync, hold):
	# No edges for a minute, or a minute of holdover; the clock comes back 2 ms off, or as it was
	board = Board()
	rises = board.SyncRises(sync, 600)
	quiet = (rises > 200e6) & (rises < 260e6)
	for step_ns in (0, 2_000_000):
		stamps, up = board.PiStamps(sync, 600)
		stamps = stamps + np.where(up > 230e6, step_ns, 0)
		windows = [{"from_tai_ns": int(board.Lab([200_000_000])[0]), "to_tai_ns": int(board.Lab([260_000_000])[0]) + step_ns,
			"state": "holdover"}] if hold else []
		fit = clockfile.FitRouteA(sync, stamps if hold else stamps[~quiet], 37, 2500, holdover=windows)
		cf = read_back(tmp_path, {"a": fit})
		assert len(fit["gaps"]) == 1
		assert [s["where"] for s in cf.steps] == (["across a gap"] if step_ns else [])
		assert list(cf.Lab([100_000_000, 400_000_000])[1]) == (["gap", "gap"] if step_ns else ["fit", "fit"])


@pytest.mark.parametrize("jitter_ns", [800, 5_000, 15_000])
@pytest.mark.parametrize("before_s,after_s", [(600, 5), (5, 600), (600, 45)])
def test_a_step_across_a_gap_is_found_with_a_few_seconds_on_one_side(tmp_path, sync, before_s, after_s, jitter_ns):
	# A minute unplugged with only 5 s of edges after it (or before): the slope of so short a stretch says nothing of the
	# middle of the gap, where alone the two were compared, and a step passed (an architect review of this change)
	board = Board()
	seconds = before_s + 60 + after_s
	rises = board.SyncRises(sync, seconds)
	quiet = np.flatnonzero((rises > before_s * 1e6) & (rises < (before_s + 60) * 1e6))
	stamps, up = board.PiStamps(sync, seconds, jitter_ns=jitter_ns, drop=[quiet])
	for step_ns in (0, 500_000, -500_000):
		fit = clockfile.FitRouteA(sync, stamps + np.where(up > before_s * 1e6, step_ns, 0), 37, 2500)
		assert len(fit["gaps"]) == 1
		assert [s["where"] for s in fit["steps"]] == (["across a gap"] if step_ns else [])
		if step_ns:
			assert fit["steps"][0]["step_ns"] == pytest.approx(step_ns, abs=60_000)
			assert set(read_back(tmp_path, {"a": fit}).Lab(up)[1]) == {"gap"}


@pytest.mark.parametrize("jitter_ns", [800, 5_000])
def test_a_step_of_50_us_inside_a_piece_is_found(sync, jitter_ns):
	# What the crystal is allowed must not hide a step more than twice the cameras' 20 us target
	board = Board()
	found = 0
	for n in range(10):
		stamps, up = board.PiStamps(sync, 300, jitter_ns=jitter_ns, seed=n + 1)
		fit = clockfile.FitRouteA(sync, stamps + np.where(up > up[0] + 135e6, 50_000, 0), 37, 2500)
		found += len(fit["steps"]) == 1
	assert found >= 8


@pytest.mark.parametrize("route", ["a", "b"])
@pytest.mark.parametrize("first_s,apart_s", [(195, 30), (205, 14), (185, 48), (195, 75)])
def test_two_steps_close_together_do_not_hide_each_other(sync, route, first_s, apart_s):
	# Two steps the same way, in pieces next to each other: every comparison of a piece with the next two had a bent piece
	# in it, whose own scatter excused the disagreement, and half of a long recording was 4 ms off and "fit" (found by a
	# verifier of this change)
	board = Board()
	fit, at = stepped(board, sync, 600, 2_000_000, first_s, route)
	if route == "a":
		stamps, up = board.PiStamps(sync, 600)
		on = (up >= at).astype(np.int64) + (up >= at + int(apart_s * 1e6))
		fit = clockfile.FitRouteA(sync, stamps + on * 2_000_000, 37, 2500)
	else:
		up, pi = board.Pps(600)
		on = (up >= at).astype(np.int64) + (up >= at + int(apart_s * 1e6))
		fit = clockfile.FitRouteB(up - on * 2000, pi)
	assert sum(abs(s["step_ns"]) for s in fit["steps"]) == pytest.approx(4_000_000, rel=0.02)


def test_a_step_inside_a_piece_beside_a_gap_is_found(sync):
	# The piece before a minute unplugged has the step in its middle, so no piece of its own stretch is after it
	board = Board()
	rises = board.SyncRises(sync, 600)
	quiet = np.flatnonzero((rises > 240e6) & (rises < 300e6))
	stamps, up = board.PiStamps(sync, 600, drop=[quiet])
	fit = clockfile.FitRouteA(sync, stamps + np.where(up > 225e6, 2_000_000, 0), 37, 2500)
	assert [s["where"] for s in fit["steps"]] == ["across a gap"]
	assert fit["steps"][0]["step_ns"] == pytest.approx(2_000_000, rel=0.02)


@pytest.mark.parametrize("at_s", [6, 10, 20, 279, 290])
def test_a_step_inside_the_first_or_last_piece_is_never_given_a_size_it_does_not_have(tmp_path, sync, at_s):
	# With no sound piece on one side, only the piece's own bent line disagrees with the others. Carried a minute off, it
	# called a 2 ms step 7.6 ms the other way, a minute from where it was (found by a verifier of this change)
	board = Board()
	fit, at = stepped(board, sync, 300, 2_000_000, at_s)
	for s in fit["steps"]:
		assert s["step_ns"] is None and s["where"] == "inside a piece" and abs(s["at_board_us"] - at) < 31e6
	if fit["steps"]:
		why = read_back(tmp_path, {"a": fit}).fit["gaps"][-1]["why"]
		assert "its clock steps near board time" in why and json.loads((tmp_path / "iobox-clock.json").read_text())["fits"]["a"][
			"steps"][0]["step_ns"] is None


def test_a_piece_whose_every_edge_was_thrown_out_is_not_fit(tmp_path, sync):
	# 14 s of a piece 2 ms off, then back: the robust line throws out every edge of it and still gives a line, which
	# was read as "fit", about 1 ms off
	board = Board()
	fit, at = stepped(board, sync, 300, 2_000_000, 68, back_s=14)
	assert 0 in [s["n"] for s in fit["segments"]]
	assert set(read_back(tmp_path, {"a": fit}).Lab(np.arange(0, 299_000_000, 100_000))[1]) == {"gap"}


@pytest.mark.parametrize("jitter_ns", [0, 800, 5_000, 15_000])
@pytest.mark.parametrize("warm_ppm", [0, 5])
def test_an_honest_clock_has_no_steps(sync, jitter_ns, warm_ppm):
	# Half an hour of the Pi's stamps under more and more load, 1% of them up to 0.4 ms late, on a crystal that wanders
	# and one that also warms up by 5 ppm over 10 minutes; and the board's own stamps of the PPS
	rng = np.random.default_rng(jitter_ns + warm_ppm)
	board = Board(ppm=-20.0, wander_ns=6000.0, wander_s=600.0)
	stamps, up = board.PiStamps(sync, 1800, jitter_ns=jitter_ns, outliers={int(i): int(rng.exponential(60_000)) for i in
		rng.integers(0, 2900, 29)})
	warming = np.rint(warm_ppm * 1e-6 * 600e9 * (1 - np.exp(-up / 600e6))).astype(np.int64)
	fit = clockfile.FitRouteA(sync, stamps + warming, 37, 2500)
	assert fit["steps"] == [] and len(fit["segments"]) == 60
	assert clockfile.FitRouteB(*board.Pps(1800))["steps"] == []


@pytest.mark.parametrize("ppm,tau_s", [(3, 60), (5, 120), (-3, 60)])
def test_a_crystal_that_changes_its_rate_quickly_has_no_steps(sync, ppm, tau_s):
	# A crystal whose temperature changes partway through (a door opened, the box moved): its rate goes to another within
	# a minute or two, and every line is still right to a few us
	board = Board()
	stamps, up = board.PiStamps(sync, 1200)
	for at_s in (605, 615, 625):
		t = np.clip(up / 1e6 - at_s, 0, None)
		off = np.rint(ppm * 1e3 * (t - tau_s * (1 - np.exp(-t / tau_s)))).astype(np.int64)
		assert clockfile.FitRouteA(sync, stamps + off, 37, 2500)["steps"] == []


def test_half_an_hour_without_edges_and_a_crystal_that_wandered_is_not_a_step(sync):
	# Its rate went 0.3 ppm up and back within the gap: the lines on either side miss each other by half a millisecond
	for phase in range(6):
		board = Board(wander_ns=0.3e-6 * 1800e9 / (2 * np.pi), wander_s=1800)
		sync_s, start = 3000, 300 * phase
		rises = board.SyncRises(sync, sync_s + start)
		used = (rises > start * 1e6) & ((rises < (start + 600) * 1e6) | (rises > (start + 2400) * 1e6))
		fit = clockfile.FitEdges(rises[used], board.Lab(rises[used]), "a")
		assert len(fit["gaps"]) == 1 and fit["steps"] == []


def test_a_step_inside_a_piece_with_no_neighbour_on_one_side_counts_whole():
	# A line through a step bends to it: off its own edges by half the step or so, though one side is off by all of it
	x = np.arange(0, 30_000_000, 600_000)
	for at in (3, 10, 25, 40, len(x) - 3):
		y = 25_000.0 * (np.arange(len(x)) >= at)
		slope, start = np.polyfit(x, y, 1)
		res = y - (start + slope * x)
		assert clockfile.StepInside(x, res) == pytest.approx(25_000, abs=1), at
		assert np.abs(clockfile.LocalOffset(res)).max() < 24_000
	assert clockfile.StepInside(x[:5], [0, 0, 9, 9, 9]) == clockfile.StepInside([], []) == 0.0 # too few to say
	board = np.arange(0, 180_000_000, 500_000)

	def off(at_s, gap=False):
		keep = np.ones(len(board), bool) if not gap else (board < 60e6) | (board > 90e6)
		fit = clockfile.FitEdges(board[keep], (LAB0_NS + board * 1000 + 25_000 * (board > at_s * 1e6))[keep], "a")
		return [s["residual_step_ns"] for s in fit["segments"]], clockfile.PiecesOff(fit)
	for at_s, gap, piece in ((24, False, 0), (174, False, 5), (50, True, 1), (110, True, 2)):
		steps, pieces = off(at_s, gap)
		assert steps[piece] == pytest.approx(25_000, abs=10) and pieces.max() == pieces[piece] == pytest.approx(25_000, abs=10)
	# One late edge isn't a step, and nor is an honest clock's scatter
	rng = np.random.default_rng(3)
	fit = clockfile.FitEdges(board, LAB0_NS + board * 1000 + np.rint(rng.normal(0, 3000, len(board))).astype(np.int64) +
		40_000 * (board == 15_000_000), "a")
	assert clockfile.PiecesOff(fit).max() < 10_000
	# A file from before residual_step_ns is graded as it was
	old = dict(segments=[{k: v for k, v in s.items() if k != "residual_step_ns"} for s in fit["segments"]])
	assert (clockfile.PiecesOff(old) <= clockfile.PiecesOff(fit)).all()


def test_each_piece_says_how_far_its_line_is_from_the_edges_around_it():
	# One late edge on its own is not a bent line; a run of them is
	r = np.zeros(50)
	r[20] = 9_000
	assert np.abs(clockfile.LocalOffset(r)).max() == 0
	r[20:30] = 9_000
	assert np.abs(clockfile.LocalOffset(r)).max() == 9_000
	assert list(clockfile.LocalOffset([1.0, 5.0, 3.0])) == [3.0] * 3 and len(clockfile.LocalOffset([])) == 0
	assert list(clockfile.LocalOffset([0, 0, 0, 7, 7])) == [0, 0, 0, 7, 7] # two at an end, which three outvote
	assert list(clockfile.LocalOffset([0, 0, 0, 7])) == [0] * 4 # one at an end is one late edge
	board = np.arange(0, 120_000_000, 500_000)
	lab = LAB0_NS + board * 1000
	bent = lab + 40_000 * ((board > 40e6) & (board < 50e6)) # under the 50 us an edge may be off: kept in the fit
	fit = clockfile.FitEdges(board, bent, "a")
	off = [s["residual_local_ns"] for s in fit["segments"]]
	assert 20_000 < off[1] < 40_000 and max(off[0], off[2], off[3]) < 1
	honest = clockfile.FitEdges(board, lab, "a")
	assert [s["residual_local_ns"] for s in honest["segments"]] == [0.0] * 4 and clockfile.PiecesOff(honest).max() < 1
	# A clock that steps 8 us at a join and stays: each piece is clean, and the two there are 8 us apart
	stayed = clockfile.FitEdges(board, lab + 8_000 * (board >= 60e6), "a")
	assert max(s["residual_local_ns"] for s in stayed["segments"]) < 1 and stayed["steps"] == []
	assert clockfile.PiecesOff(stayed).max() == pytest.approx(8_000, abs=10)


@pytest.mark.parametrize("key,value", [("holdover", 5), ("holdover", [{"from_tai_ns": None, "to_tai_ns": 1}]),
	("holdover", [{"from_tai_ns": "x", "to_tai_ns": 1}]), ("holdover", [{"from_tai_ns": 10**30, "to_tai_ns": 10**30}]),
	("holdover", [{"from_tai_ns": 0, "to_tai_ns": 1e300}]), ("holdover", [{"from_tai_ns": 0, "to_tai_ns": float("nan")}]),
	("time_source", {"kind": ["ptp"]}), ("time_source", {"kind": "\ud800"}), ("time_source", None), ("time_source", "ptp")])
def test_a_time_source_or_a_holdover_that_makes_no_sense_verifies_nothing_and_ends_no_run(key, value):
	# campy-labsync takes a ClockFileError as "no lab time", with its reason; any other error ended the whole run
	board = np.arange(0, 60_000_000, 500_000)
	fit = clockfile.FitEdges(board, LAB0_NS + board * 1000, "a")
	data = json.loads(clockfile.Text(clockfile.Record("b", {"a": fit}, "a", **GOOD)))
	if key == "holdover":
		with pytest.raises(clockfile.ClockFileError, match="its holdover windows can't be read"):
			clockfile.ClockFile(dict(data, holdover=value))
		return
	cf = clockfile.ClockFile(dict(data, time_source=value))
	assert set(cf.Lab(board)[1]) == {"gap"} and "wasn't on lab time" in cf.gaps[-1]["why"].encode().decode()
