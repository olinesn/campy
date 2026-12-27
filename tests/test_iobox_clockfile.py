"""iobox-clock.json: the box's board time on lab time (TAI), written and read by one implementation, on simulated time."""

import json, os

import numpy as np
import pytest

from campy.iobox import clockfile
from labclock_sim import Board, DAY_NS, LAB0_NS, RealSyncJson
import test_labsync # its helpers: a whole recording, each file from its real writer

GOOD = dict(tai_offset_s=37, tai_offset_valid=True, time_source={"kind": "ptp", "port_state": "SLAVE"})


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
	clockfile.Write(tmp_path, "box-a", {"a": fit}, "a", recording={"sync_seed": sync["seed"]}, **GOOD)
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
		recording={"sync_seed": sync["seed"], "folder": "2026-12-20_17-00-00"}, written_tai_ns=LAB0_NS + 400 * 10**9,
		holdover=[], **GOOD)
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
