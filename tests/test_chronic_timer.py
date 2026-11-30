"""chronicrecord/chronic_timer/chronic_timer.ino, compiled for this computer and run on a simulated clock.

The simulated clock (tests/arduino_sim) advances a microsecond each time the
sketch reads it, so an edge's time here is when the sketch wrote it, to the
microsecond. Pins: channel 0 (gate) on 2, 1 (camera) on 3, 2 (LED1) on 4, 3 (LED2) on 5. The tests of what it
says give the serial port a 64-byte transmit buffer, emptied in 100 us, as a Nano ESP32's USB (the Pico's holds
256): SIM_USB_TX. The timing tests don't: they take session time 0 from when "ok go" is said, which a busy buffer
puts later (the session itself doesn't move: test_without_the_usb_limit_nothing_changes).
"""

import os, subprocess, sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "chronicrecord"))
import chronic_control as cc

PIN = {0: 2, 1: 3, 2: 4, 3: 5}
USB = "64:100"  # the Nano ESP32's USB serial transmit buffer: 64 bytes (the Pico's is 256)
GO_DELAY_US = 20000


def run(timer_sim, end_s, commands, *later, start_us=0, usb=""):
	"""
	Run the sketch: commands are waiting at power-up, later ones, (seconds,
	commands), arrive then. Returns each pin's changes [(us, level)] and what
	it said [(us, line)].
	"""
	env = dict(os.environ, SIM_START_US=str(start_us), SIM_USB_TX=usb)
	argv = [timer_sim, str(start_us + int(end_s * 1e6)), "\n".join(commands) + "\n"]
	argv += ["{}:{}".format(start_us + int(t * 1e6), "\n".join(c) + "\n") for t, c in later]
	out = subprocess.run(argv, capture_output=True, text=True, check=True, timeout=120, env=env).stdout
	edges, said, text, text_t = {}, [], "", None
	for line in out.splitlines():
		if line.startswith("pio "):
			continue
		if line.startswith("serial "):
			_, t, chunk = line.split(" ", 2)
			text_t = int(t) if text_t is None else text_t
			text += chunk
			while "\\r\\n" in text:
				first, text = text.split("\\r\\n", 1)
				said.append((text_t, first))
				text_t = None if not text else int(t)
			continue
		t, pin, level = map(int, line.split())
		edges.setdefault(pin, []).append((t, level))
	return edges, said


def went_go(said):
	# Session time 0, on the simulated clock: GO_DELAY_US after the sketch said "ok go"
	t = [t for t, line in said if line == "ok go"]
	assert len(t) == 1, said
	return t[0] + GO_DELAY_US


def changes(edges, pin, after=0):
	# A pin's changes after power-up's "low"
	return [(t, level) for t, level in edges.get(pin, []) if t >= after]


def rises(edges, pin):
	return np.array([t for t, level in edges.get(pin, []) if level == 1], np.int64)


def falls(edges, pin):
	return np.array([t for t, level in edges.get(pin, []) if level == 0], np.int64)[1:] # not power-up's


def test_it_answers_at_once_and_powers_up_low(timer_sim):
	edges, said = run(timer_sim, 0.1, ["id", "status"], usb=USB)
	assert said[0][1] == "ready chronic_timer 3"
	assert [line for _, line in said[1:]] == ["ok chronic_timer 3", "ok status idle edges=0 trains=0"]
	assert said[1][0] < 1000 # microseconds: no timeouts to wait out
	for pin in PIN.values():
		assert edges[pin] == [(edges[pin][0][0], 0)]


def test_a_camera_train_is_exact(timer_sim):
	# 60 Hz, 600 pulses of 3000 us from 0.5 s: every rise on floor(k * 1e6 / 60)
	edges, said = run(timer_sim, 11.5, ["train 1 500000 600 60000 3000", "go"])
	t0 = went_go(said)
	up, down = rises(edges, 3), falls(edges, 3)
	assert len(up) == 600 and len(down) == 600 # exactly the count
	want = t0 + 500000 + np.arange(600) * 10**9 // 60000
	assert np.abs(up - want).max() <= 2
	assert np.abs(down - up - 3000).max() <= 2
	# Over the whole train, the rate is 60 Hz to the microsecond (16666/16667 us periods)
	assert set(np.diff(up)) <= {16665, 16666, 16667, 16668}
	assert up[-1] - up[0] == 599 * 10**9 // 60000
	cam = [line for _, line in said if line.startswith("cam ")]
	assert cam == ["cam 0 600 500000 {}".format(500000 + 599 * 10**9 // 60000 + 3000)]
	assert [line for _, line in said if line.startswith("camon ")] == ["camon 0 500000"]
	done = [line for _, line in said if line.startswith("done ")]
	assert len(done) == 1 and "pulses=600" in done[0] and "late_max=0" in done[0]


def test_led_edges_land_on_their_pulse(timer_sim):
	# The LEDs 1 ms before pulse 300's rise, 30 ms each, the second as the first goes off
	rise = lambda k: 500000 + k * 10**9 // 60000
	on1 = rise(300) - 1000
	commands = ["train 1 500000 600 60000 3000", "edge 0 0 1", "edge 2 {} 1".format(on1), "edge 2 {} 0".format(on1 + 30000),
		"edge 3 {} 1".format(on1 + 30000), "edge 3 {} 0".format(on1 + 60000), "edge 0 {} 0".format(rise(600) + 100000), "go"]
	edges, said = run(timer_sim, 11.5, commands)
	t0 = went_go(said)
	assert changes(edges, 4, 1) == [(t0 + on1, 1), (t0 + on1 + 30000, 0)]
	assert changes(edges, 5, 1) == [(t0 + on1 + 30000, 1), (t0 + on1 + 60000, 0)]
	assert changes(edges, 2, 1) == [(t0, 1), (t0 + rise(600) + 100000, 0)]
	# LED1 lights the exposures of pulses 300 and 301, LED2 302 and 303, whole
	up = rises(edges, 3) - t0
	lit1 = [k for k, r in enumerate(up) if on1 <= r and r + 200 <= on1 + 30000]
	lit2 = [k for k, r in enumerate(up) if on1 + 30000 <= r and r + 200 <= on1 + 60000]
	assert lit1 == [300, 301] and lit2 == [302, 303]
	# The board reports each edge, on time
	ev = [line.split() for _, line in said if line.startswith("ev ")]
	assert [(int(t), int(ch), int(level), int(late)) for _, t, ch, level, late in ev] == [
		(0, 0, 1, 0), (on1, 2, 1, 0), (on1 + 30000, 2, 0, 0), (on1 + 30000, 3, 1, 0), (on1 + 60000, 3, 0, 0),
		(rise(600) + 100000, 0, 0, 0)]


def test_changes_due_together_are_written_together(timer_sim):
	# An LED edge on a camera rise, and two LEDs switching over, at the same microsecond
	r = 500000 + 10 * 10**9 // 60000
	commands = ["train 1 500000 20 60000 3000", "edge 2 {} 1".format(r), "edge 2 {} 0".format(r + 5000),
		"edge 3 {} 1".format(r + 5000), "edge 3 {} 0".format(r + 9000), "go"]
	edges, said = run(timer_sim, 1.5, commands)
	t0 = went_go(said)
	assert t0 + r in rises(edges, 3)
	assert changes(edges, 4, 1)[0] == (t0 + r, 1)
	assert changes(edges, 4, 1)[1] == (t0 + r + 5000, 0) and changes(edges, 5, 1)[0] == (t0 + r + 5000, 1)


def test_serial_traffic_does_not_move_an_edge(timer_sim):
	# The Pi asking for status ten times a second, through a whole train
	later = [(0.6 + 0.1 * i, ["status"]) for i in range(80)]
	edges, said = run(timer_sim, 10, ["train 1 500000 400 60000 3000", "go"], *later, usb=USB)
	t0 = went_go(said)
	want = t0 + 500000 + np.arange(400) * 10**9 // 60000
	assert np.abs(rises(edges, 3) - want).max() <= 2
	assert np.abs(falls(edges, 3) - want - 3000).max() <= 2
	answers = [line for _, line in said if line.startswith("ok status ")]
	running = [line for line in answers if line.startswith("ok status running")]
	# Each answered, whole: a Nano ESP32 used to drop every "running" one (about 85 characters). The train ends
	# after about 7.2 s: the later ones are "idle"
	assert len(answers) == 80 and len(running) >= 60


def test_end_after_a_bout_keeps_its_last_edge(timer_sim):
	# "end" at the first bout's gate-low: that edge still happens, on time; nothing after it does
	commands = ["train 1 100000 30 60000 3000", "edge 0 0 1", "edge 0 800000 0", "edge 0 2000000 1",
		"train 1 2100000 30 60000 3000", "edge 0 2800000 0", "go"]
	edges, said = run(timer_sim, 4, commands, (0.3, ["end 800000"]))
	t0 = went_go(said)
	assert changes(edges, 2, 1) == [(t0, 1), (t0 + 800000, 0)]
	assert len(rises(edges, 3)) == 30 # the first train, whole; not the second
	assert "ok end 800000" in [line for _, line in said]
	assert [line for _, line in said if line.startswith("cam ")][1] == "cam 1 0 -1 -1"
	assert any(line.startswith("done ") and "pulses=30" in line for _, line in said)


def test_an_end_already_past_ends_the_session_when_it_comes(timer_sim):
	# "end" at a time already gone: the session ends when the board reads it, and it says so (the computer's
	# status takes the session's end from that answer), not at the time asked for
	commands = ["train 1 100000 600 60000 3000", "edge 0 0 1", "edge 0 11000000 0", "go"]
	edges, said = run(timer_sim, 3, commands, (0.5, ["end 200000"]))
	t0 = went_go(said)
	(answer,) = [line for _, line in said if line.startswith("ok end ")]
	end = int(answer.split()[2])
	arrived = 500000 - t0 # session time when it came
	assert arrived <= end <= arrived + 21000, (answer, arrived) # at once; on the Pico, after what's queued (20 ms)
	n = len(rises(edges, 3))
	rise = 100000 + np.arange(600) * 10**9 // 60000 # the train's planned rises: those before the end happened
	assert (rise < end).sum() <= n <= (rise <= end).sum(), (n, end)


def test_stop_ends_on_a_whole_pulse_then_everything_low(timer_sim):
	# Stop while a camera pulse is high and an LED is on: the pulse keeps its
	# full width, the LED and gate go low with it, no pulse after
	r = lambda k: 100000 + k * 10**9 // 60000
	commands = ["train 1 100000 600 60000 3000", "edge 0 0 1", "edge 2 {} 1".format(r(10)), "edge 2 {} 0".format(r(200)), "go"]
	t_stop = r(50) + 1000 # 1 ms into pulse 50's 3 ms, after go's 20 ms
	edges, said = run(timer_sim, 3, commands, (GO_DELAY_US / 1e6 + t_stop / 1e6, ["stop"]))
	t0 = went_go(said)
	up, down = rises(edges, 3) - t0, falls(edges, 3) - t0
	n = len(up)
	assert len(down) == n and np.abs(down - up - 3000).max() <= 2 # every pulse whole
	assert np.abs(up - (100000 + np.arange(n) * 10**9 // 60000)).max() <= 2
	assert 49 <= n <= 52
	end = falls(edges, 3)[-1]
	assert changes(edges, 4, 1)[-1][1] == 0 and changes(edges, 2, 1)[-1][1] == 0
	# At once on the Nano; on the Pico, what's queued (LOOKAHEAD_US, 20 ms) still happens
	assert changes(edges, 4, 1)[-1][0] <= end + 21000 and changes(edges, 2, 1)[-1][0] <= end + 21000
	assert any(line.startswith("done ") and "pulses={}".format(n) in line for _, line in said)


def test_it_refuses_what_it_cannot_do(timer_sim):
	commands = ["edge 2 1000 1", "edge 2 500 0", "edge 9 1 1", "train 1 0 10 60000 20000", "train 1 0 10 60000 3000",
		"train 1 100000 10 60000 3000", "edge 1 2000 1", "go", "clear", "go", "nonsense", "edge 2 x 1"]
	edges, said = run(timer_sim, 0.5, commands)
	replies = [line for _, line in said[1:]]
	assert replies == ["ok edge 1", "err edges must come in order of time", "err edge <ch> <t_us> <0|1>",
		"err width must be under the period", "ok train 1", "err trains must come in order, apart", "ok edge 2",
		"err an edge is on a train's channel", "ok clear", "err nothing to run", "err unknown command", "err not a number"]


def test_it_takes_no_new_schedule_while_running(timer_sim):
	edges, said = run(timer_sim, 1.5, ["train 1 0 30 60000 3000", "go"], (0.2, ["edge 2 900000 1", "clear", "status"]))
	replies = [line for t, line in said if t >= 0.2e6]
	assert replies[:2] == ["err running: stop first", "err running: stop first"]
	assert replies[2].startswith("ok status running")
	assert 4 not in edges or len(edges[4]) == 1


def test_it_keeps_time_across_micros_wrap(timer_sim):
	# micros() is 32 bits: it wraps after 71.6 minutes. A train across the wrap stays exact.
	start = 2**32 - 1000000
	edges, said = run(timer_sim, 3, ["train 1 500000 120 60000 3000", "go"], start_us=start)
	t0 = went_go(said)
	assert t0 < 2**32 < t0 + 500000 + 120 * 10**9 // 60000
	want = t0 + 500000 + np.arange(120) * 10**9 // 60000
	assert len(rises(edges, 3)) == 120 and np.abs(rises(edges, 3) - want).max() <= 2


def test_a_standard_bout_from_the_pi_plan(timer_sim):
	# chronic_control.py's plan for one standard bout, loaded as it loads it: every
	# edge within 2 us of the plan, the camera exactly 600 pulses
	s = cc.Settings(["TOTAL_DURATION=300", "EXTENDED_STIM_DURATION=10"]) # one bout, standard length
	bouts, trains, edges = cc.Plan(s)
	commands = ["pin {} {}".format(ch, pin) for ch, (_, pin, _) in enumerate(cc.OUTPUTS)] + ["clear"]
	commands += ["train {} {} {} {} {}".format(*t) for t in trains] + ["edge {} {} {}".format(ch, t, level) for t, ch, level in edges]
	commands += ["go"]
	# Gate high at 0, camera 5-15 s, gate low 10 s after the camera
	assert bouts[0]["pulses"] == 600 and bouts[0]["gate_off"] == 25000000
	got, said = run(timer_sim, 26, commands)
	t0 = went_go(said)
	for t, ch, level in edges:
		pin = cc.OUTPUTS[ch][1]
		assert min(abs(tt - (t0 + t)) for tt, lv in changes(got, pin, 1) if lv == level) <= 2, (t, ch, level)
	up = rises(got, cc.OUTPUTS[cc.CAMERA][1]) - t0
	assert len(up) == 600
	assert np.abs(up - (bouts[0]["camera_start"] + np.arange(600) * 10**9 // 60000)).max() <= 2
	blue, _ = cc.LitFrames(bouts[0], *bouts[0]["blue"], s)
	yellow, _ = cc.LitFrames(bouts[0], *bouts[0]["yellow"], s)
	assert blue == [300, 301] and yellow == [302, 303]
	assert any(line.startswith("done ") and "pulses=600" in line for _, line in said)


def pio_entries(timer_sim, end_s, commands, *later):
	# The Pico's build only: [(tick, levels)] the state machine sets, at 125 MHz
	argv = [timer_sim, str(int(end_s * 1e6)), "\n".join(commands) + "\n"]
	argv += ["{}:{}".format(int(t * 1e6), "\n".join(c) + "\n") for t, c in later]
	out = subprocess.run(argv, capture_output=True, text=True, check=True, timeout=120).stdout
	entries = [tuple(map(int, line.split()[1:])) for line in out.splitlines() if line.startswith("pio ")]
	if not entries:
		pytest.skip("the Nano's build has no state machine")
	return entries, out


def test_the_state_machines_edges_are_exact_to_the_tick(timer_sim):
	# Every rise on its microsecond exactly (125 ticks each), however the entries are cut
	entries, out = pio_entries(timer_sim, 8, ["train 1 500000 400 60000 3000", "edge 2 1000000 1", "edge 2 1030000 0",
		"edge 3 1030000 1", "edge 3 1060000 0", "go"])
	said = [line for line in out.splitlines() if line.startswith("serial ")]
	t0 = int([line.split()[1] for line in said if "ok go" in line][0]) + GO_DELAY_US
	changes_at = {}
	previous = None
	for tick, levels in entries:
		if levels != previous:
			changes_at[(tick - t0 * 125)] = levels
		previous = levels
	want = {}
	for k in range(400):
		r = 500000 + k * 10**9 // 60000
		want[r * 125] = None
		want[(r + 3000) * 125] = None
	for t in (1000000, 1030000, 1060000):
		want[t * 125] = None
	session = {t: v for t, v in changes_at.items() if t >= 0}
	assert set(session) == set(want)
	# The blue-to-yellow handover is one entry: both change in the same tick
	handover = session[1030000 * 125]
	assert handover & 0b0100 == 0 and handover & 0b1000 == 0b1000 # channel 2 off, channel 3 on
	assert "stalls=0" in out


def test_the_queue_never_runs_dry_with_status_requests(timer_sim):
	later = [(0.6 + 0.05 * i, ["status"]) for i in range(100)]
	entries, out = pio_entries(timer_sim, 8, ["train 1 500000 400 60000 3000", "go"], *later)
	assert "stalls=0" in out and "pulses=400" in out


def test_a_camera_only_session(timer_sim):
	s = cc.Settings(["CAMERA_ONLY=2", "CAMERA_FPS=30"])
	bouts, trains, edges = cc.Plan(s)
	assert edges == [] and trains == [(cc.CAMERA, 0, 60, 30000, 3000)]
	assert "Camera only: 60 pulses at 30 Hz" in cc.Describe(s, bouts)[0]
	got, said = run(timer_sim, 3, ["train {} {} {} {} {}".format(*trains[0]), "go"])
	t0 = went_go(said)
	assert np.abs(rises(got, 3) - t0 - np.arange(60) * 10**9 // 30000).max() <= 2
	for pin in (2, 4, 5): # the gate and the LEDs never move
		assert len(rises(got, pin)) == 0
	assert any(line.startswith("done ") and "pulses=60" in line for _, line in said)


def test_the_last_report_arrives_whole(timer_sim):
	# On the Pico its end, self_check_us, is what shows the timing on the real board
	got, said = run(timer_sim, 1, ["train 1 0 10 60000 3000", "go"], usb=USB)
	done = [line for _, line in said if line.startswith("done ")]
	assert len(done) == 1 and "stalls=0" in done[0]
	if "self_check_us" in done[0]:
		assert done[0].endswith("rises=0 self_check_us=0 sync=0")


def test_a_six_day_session_fits_and_starts_at_once(timer_sim, tmp_path):
	# 1728 bouts, loaded as chronic_control.py loads them, from a file (too long for
	# a command line on Windows). The Nano's smaller tables refuse it.
	s = cc.Settings(["TOTAL_DURATION=518400"])
	bouts, trains, edges = cc.Plan(s)
	assert len(bouts) == 1728 and edges[-1][0] == bouts[-1]["gate_off"]
	commands = ["clear"] + ["train {} {} {} {} {}".format(*t) for t in trains] + ["edge {} {} {}".format(ch, t, level) for t, ch, level in edges]
	schedule = tmp_path / "schedule.txt"
	schedule.write_text("\n".join(commands) + "\n")
	go = 0.5
	got, said = run(timer_sim, go + 0.2, ["@" + str(schedule)], (go, ["go", "status"]))
	replies = [line for _, line in said]
	if "err too many edges" in replies:
		pytest.skip("the Nano's tables are smaller")
	assert not [line for line in replies if line.startswith("err")]
	assert "ok train 1728" in replies and "ok edge {}".format(len(edges)) in replies
	t_asked = int(go * 1e6)
	assert [t for t, line in said if line == "ok go"][0] - t_asked < 5000 # no long check before it starts
	assert any(line.startswith("ok status running") for line in replies)


# --- the sync train (chronic_timer 3): output E, GP6, channel 4 ---

import sync_match as sm

SYNC = "sync 4 {} 10000 200 1000" # 10 ms pulses, 200-1000 ms from one rise to the next


def test_the_sync_train_is_the_seeds(timer_sim):
	# Every rise where the seed says (sync_match.py works them out the same way), 10 ms wide, and the camera exact as
	# without it
	seed = 123456789
	commands = ["pin 4 6", "train 1 500000 1000 60000 3000", "edge 0 0 1", "edge 0 20000000 0", SYNC.format(seed), "go"]
	edges, said = run(timer_sim, 21, commands)
	t0 = went_go(said)
	want = sm.PlannedRises(seed, 200, 1000, 20000000)
	up, down = rises(edges, 6) - t0, falls(edges, 6) - t0
	assert len(up) == len(want) > 15 and np.abs(up - want).max() <= 2
	assert len(down) == len(up) and np.abs(down - up - 10000).max() <= 2
	gaps = np.diff(np.r_[0, want])
	assert (gaps % 1000 == 0).all() and gaps.min() >= 200000 and gaps.max() <= 1000000
	assert len(set(gaps)) > len(gaps) * 0.9 # random, not a period
	cam = rises(edges, 3) - t0
	assert len(cam) == 1000 and np.abs(cam - (500000 + np.arange(1000) * 10**9 // 60000)).max() <= 2
	assert changes(edges, 2, 1) == [(t0, 1), (t0 + 20000000, 0)]
	done = [line for _, line in said if line.startswith("done ")]
	assert len(done) == 1 and "pulses=1000" in done[0] and done[0].endswith("sync={}".format(len(want)))
	# Another seed, other gaps
	assert not np.array_equal(sm.PlannedRises(seed + 1, 200, 1000, 20000000)[:5], want[:5])


def test_the_sync_train_ends_with_the_schedule_or_at_end(timer_sim):
	# Without "end" it stops at the schedule's last change (a pulse high then still falls on time); with a later
	# "end" it goes on to that
	seed = 7
	commands = ["pin 4 6", "edge 0 0 1", "edge 0 2000000 0", SYNC.format(seed), "go"]
	for end_us, later in ((2000000, ()), (4000000, ((0.5, ["end 4000000"]),))):
		edges, said = run(timer_sim, 6, commands, *later)
		t0 = went_go(said)
		want = sm.PlannedRises(seed, 200, 1000, end_us)
		up, down = rises(edges, 6) - t0, falls(edges, 6) - t0
		assert len(up) == len(want) and np.abs(up - want).max() <= 2, (end_us, up, want)
		assert len(down) == len(up) and np.abs(down - up - 10000).max() <= 2
		assert edges[6][-1][1] == 0
		assert any(line.startswith("done ") and line.endswith("sync={}".format(len(want))) for _, line in said)


def test_the_sync_train_is_refused_what_it_cannot_do(timer_sim):
	commands = ["pin 4 6", "sync 4 1 300000 200 1000", "sync 4 1 10000 500 200", SYNC.format(1), "edge 4 1000 1",
		"train 1 0 10 60000 3000", "go", "clear", "sync 1 1 10000 200 1000", "train 1 0 10 60000 3000", "go", "clear",
		"status", SYNC.format(1), "status"]
	edges, said = run(timer_sim, 0.5, commands)
	replies = [line for _, line in said[1:]]
	bad = "err sync <ch> <seed> <width_us> <min_gap_ms> <max_gap_ms>, width under the shortest gap"
	assert replies == ["ok pin 4 6", bad, bad, "ok sync 4", "ok edge 1", "ok train 1",
		"err an edge is on the sync train's channel", "ok clear", "ok sync 1", "ok train 1",
		"err a train is on the sync train's channel", "ok clear", "ok status idle edges=0 trains=0", "ok sync 4",
		"ok status idle edges=0 trains=0 sync"]


def test_the_sync_train_moves_no_other_edge_on_the_state_machine(timer_sim):
	# The Pico: the camera and LED edges on their tick exactly, as without the sync train, and every sync edge on its
	# whole millisecond; the queue never runs dry
	seed = 99
	entries, out = pio_entries(timer_sim, 8, ["pin 4 6", "train 1 500000 400 60000 3000", "edge 2 1000000 1",
		"edge 2 1030000 0", SYNC.format(seed), "go"])
	said = [line for line in out.splitlines() if line.startswith("serial ")]
	t0 = int([line.split()[1] for line in said if "ok go" in line][0]) + GO_DELAY_US
	changed = {bit: [] for bit in range(5)}
	previous = 0
	for tick, levels in entries:
		for bit in range(5):
			if (levels ^ previous) >> bit & 1:
				changed[bit].append((tick - t0 * 125, levels >> bit & 1))
		previous = levels
	cam = [t for t, _ in changed[1]]
	want = []
	for k in range(400):
		r = 500000 + k * 10**9 // 60000
		want += [r * 125, (r + 3000) * 125]
	assert cam == want
	assert changed[2] == [(1000000 * 125, 1), (1030000 * 125, 0)]
	last = (500000 + 399 * 10**9 // 60000 + 3000)
	planned = sm.PlannedRises(seed, 200, 1000, last)
	assert [t for t, level in changed[4] if level == 1] == list(planned * 125)
	assert [t for t, level in changed[4] if level == 0] == list((planned + 10000) * 125)
	assert "stalls=0" in out and "sync={}".format(len(planned)) in out


# ---------------------------------------------------------------- a small USB transmit buffer

def test_status_while_running_comes_whole(timer_sim):
	# "ok status running ..." is about 85 characters: more than a Nano ESP32's USB takes at once, so the Nano dropped
	# it every time. Now it goes out in pieces as USB takes them
	got, said = run(timer_sim, 0.6, ["train 1 0 30 60000 3000", "go"], (0.3, ["status"]), usb=USB)
	line = [l for _, l in said if l.startswith("ok status running")]
	assert len(line) == 1, said
	fields = dict(kv.split("=") for kv in line[0].split()[3:])
	assert set(fields) == {"t", "pulses", "edges", "trains", "late_max", "sync"}


@pytest.mark.parametrize("usb", ["64:100", "256:100"])
def test_answers_back_to_back_all_come_in_order(timer_sim, usb):
	# Twenty commands at once (about 250 bytes of answers within microseconds), with a 64-byte buffer (the Nano's)
	# and a 256-byte one (the Pico's): every answer, in order
	commands = ["clear"] + ["edge 0 {} {}".format(100000 * (i + 1), i % 2) for i in range(18)] + ["status"]
	got, said = run(timer_sim, 0.05, commands, usb=usb)
	answers = [l for _, l in said if l.startswith("ok ")]
	assert [a.split()[1] for a in answers] == ["clear"] + ["edge"] * 18 + ["status"]
	assert [int(a.split()[2]) for a in answers[1:19]] == list(range(1, 19))


def test_without_the_usb_limit_nothing_changes(timer_sim):
	# The same session with no transmit buffer limit, as before this test simulated one: the same edges and lines
	commands = ["train 1 0 30 60000 3000", "edge 2 100000 1", "edge 2 200000 0", "go"]
	limited = run(timer_sim, 0.8, commands, (0.3, ["status"]), usb=USB)
	free = run(timer_sim, 0.8, commands, (0.3, ["status"]), usb="")
	assert limited[0] == free[0]
	# The same lines; only "done"'s time can differ by a microsecond or two: it is when the loop noticed the end, and
	# the simulated clock moves with each read, which a line still draining through the small buffer adds to
	done_t = lambda said: [int(l.split()[1]) for _, l in said if l.startswith("done ")]
	plain = lambda said: [" ".join(l.split()[:1] + l.split()[2:]) if l.startswith("done ") else l for _, l in said]
	assert plain(limited[1]) == plain(free[1])
	assert abs(done_t(limited[1])[0] - done_t(free[1])[0]) <= 5
