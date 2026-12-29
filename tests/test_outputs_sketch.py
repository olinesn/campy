"""campy/outputs_board/campy_outputs/campy_outputs.ino, compiled for this computer and run on a simulated clock.

The simulated clock (tests/arduino_sim) advances a microsecond each time the
sketch reads it, so an edge's time here is when the sketch wrote it, to the
microsecond. The camera trigger is a simulated input (SIM_INPUT) on pin 10,
the sketch's default: 60 Hz, 3 ms high, from 0.1 s. Channels 0-7 are on pins 2-9. The serial port's
transmit buffer is 64 bytes, emptied in 100 us, as a Nano ESP32's USB (SIM_USB_TX), unless a test says otherwise.
The board's second link, its UART (Serial0), is there only in the tests that ask for it (run_links).
"""

import os, subprocess

import pytest

TRIG = 10
PERIOD = 16667
START = 100000
USB = "64:100"  # the Nano ESP32's USB serial transmit buffer: 64 bytes


def trigger(count=60, start=START, period=PERIOD, high=3000, pin=TRIG):
	return "{}:{}:{}:{}:{}".format(pin, start, period, high, count)


def run(sim, end_s, commands, *later, inputs=None, start_us=0, usb=USB):
	"""
	Run the sketch: commands are waiting at power-up, later ones, (seconds,
	commands), arrive then. Returns each pin's changes [(us, level)] (power-up's
	lows left out; a servo's PWM under ("pwm", pin): [(us, duty)], -1 once stopped) and what it said [(us, line)].
	"""
	edges, said, _ = run_links(sim, end_s, commands, later, inputs=inputs, start_us=start_us, usb=usb)
	return edges, said


def run_links(sim, end_s, commands, later=(), uart=None, inputs=None, start_us=0, usb=USB):
	"""
	run, on a board with both its links when uart is given: what arrives on its UART, as later [(seconds, commands)]
	("~XX" in one: a byte XX with a framing error). Returns the pins' changes, what it said on USB and on the UART.
	"""
	env = dict(os.environ, SIM_START_US=str(start_us), SIM_INPUT=inputs if inputs is not None else trigger(),
		SIM_USB_TX=usb)
	if uart is not None:
		env["SIM_UART"] = "1"
	argv = [sim, str(start_us + int(end_s * 1e6)), "\n".join(commands) + "\n"]
	for link, lines_later in (("", later), ("u", uart or [])):
		argv += ["{}{}:{}".format(start_us + int(t * 1e6), link, "\n".join(c) + "\n") for t, c in sorted(lines_later)]
	out = subprocess.run(argv, capture_output=True, text=True, check=True, timeout=120, env=env).stdout
	edges, heard, texts, times = {}, {"serial": [], "uart": []}, {"serial": "", "uart": ""}, {}
	for line in out.splitlines():
		link = line.split(" ", 1)[0]
		if link in heard:
			_, t, chunk = line.split(" ", 2)
			times.setdefault(link, int(t))
			text = texts[link] + chunk
			while "\\r\\n" in text:
				first, text = text.split("\\r\\n", 1)
				heard[link].append((times.pop(link), first))
				if text:
					times[link] = int(t)
			texts[link] = text
			continue
		if line.startswith("usb "):
			_, t, what = line.split()
			edges.setdefault("usb", []).append((int(t), what))
			continue
		if line.startswith("pwm "):
			_, t, pin, duty, _freq, _bits = line.split()
			edges.setdefault(("pwm", int(pin)), []).append((int(t), int(duty)))
			continue
		t, pin, level = (int(x) for x in line.split())
		if t == start_us and level == 0 and not edges.get(pin):
			continue # power-up
		edges.setdefault(pin, []).append((t, level))
	return edges, heard["serial"], heard["uart"]


def pulses(edges, pin):
	# [(rise, fall)] of a pin
	out, rise = [], None
	for t, level in edges.get(pin, []):
		if level:
			rise = t
		elif rise is not None:
			out.append((rise, t))
			rise = None
	return out


def lines(said, word):
	return [(t, line) for t, line in said if line.split()[0] == word]


def rise_of(k, start=START, period=PERIOD):
	return start + (k - 1) * period


HB = ["hb"]


def heartbeats(until_s, every_s=0.1):
	return [(i * every_s, HB) for i in range(1, int(until_s / every_s))]


def test_frames_are_counted_from_the_trigger(outputs_sim):
	edges, said = run(outputs_sim, 0.6, ["id"])
	assert said[0][1] == "ready campy_outputs 6"
	assert ("ok campy_outputs 6" in [line for _, line in said])
	rises = [(int(l.split()[1]), int(l.split()[2])) for _, l in lines(said, "t")]
	assert [k for k, _ in rises] == list(range(1, 31))
	for k, t in rises:
		assert 0 <= t - rise_of(k) <= 2, (k, t)


def test_interleaved_photometry_trains_are_exact_and_never_overlap(outputs_sim):
	# 465 nm on odd frames, 405 nm on even ones, 3 ms each, on the trigger's rise
	setup = ["group 0 1", "group 1 1", "train 0 2 1 0 3000", "train 1 2 0 0 3000", "run 0 -1", "run 1 -1"]
	edges, said = run(outputs_sim, 1.1, setup, *heartbeats(1.1))
	blue, violet = pulses(edges, 2), pulses(edges, 3)
	assert len(blue) == 30 and len(violet) == 30
	# The first two triggers come unexpected (the board learns the rate from
	# them), and are seen within a turn of its loop; then each to the microsecond
	for i, (r, f) in enumerate(blue):
		k = 2 * i + 1
		assert 0 <= r - rise_of(k) <= (10 if k <= 2 else 3), (k, r)
		assert f - r == 3000
	for i, (r, f) in enumerate(violet):
		k = 2 * i + 2
		assert 0 <= r - rise_of(k) <= (10 if k <= 2 else 3), (k, r)
		assert f - r == 3000
	both = sorted(blue + violet)
	assert all(a[1] <= b[0] for a, b in zip(both, both[1:])) # never on together
	reported = lines(said, "p")
	assert len(reported) == 60
	ch, k, rise, fall = (int(x) for x in reported[0][1].split()[1:])
	assert (ch, k, fall - rise) == (0, 1, 3000)


def test_a_train_with_an_offset_and_every_third_frame(outputs_sim):
	edges, said = run(outputs_sim, 0.6, ["train 2 3 1 1500 2000", "run 2 -1"], *heartbeats(0.6))
	got = pulses(edges, 4)
	assert len(got) == 10
	for i, (r, f) in enumerate(got):
		k = 1 + 3 * i
		assert r - (rise_of(k) + 1500) in (0, 1)
		assert f - r == 2000


def test_a_stopped_train_finishes_its_pulse(outputs_sim):
	# Stop half way through frame 5's pulse: that pulse still lasts 3 ms, then none
	stop_at = (rise_of(5) + 1500) / 1e6
	edges, said = run(outputs_sim, 0.6, ["train 0 1 0 0 3000", "run 0 -1"], (stop_at, ["run 0 0"]), *heartbeats(0.6))
	got = pulses(edges, 2)
	assert len(got) == 5
	assert all(f - r == 3000 for r, f in got)


def test_burst_makes_that_many_pulses(outputs_sim):
	# Asked 5 ms after frame 7's trigger: frames 8, 9 and 10
	edges, said = run(outputs_sim, 0.6, ["train 0 1 0 0 3000"], ((rise_of(7) + 5000) / 1e6, ["run 0 3"]),
		*heartbeats(0.6))
	got = pulses(edges, 2)
	assert len(got) == 3
	assert all(0 <= r - rise_of(8 + i) <= 3 and f - r == 3000 for i, (r, f) in enumerate(got))


def test_a_group_never_has_two_channels_high(outputs_sim):
	# A level on channel 1 between channel 0's pulses, in its group: the train's
	# pulses are skipped while it is on (said); a level asked for during a
	# pulse is refused. Never both high.
	setup = ["group 0 1", "group 1 1", "train 0 1 0 0 3000", "run 0 -1"]
	on, off = (rise_of(10) + 5000) / 1e6, (rise_of(15) + 5000) / 1e6
	during = (rise_of(20) + 1000) / 1e6
	edges, said = run(outputs_sim, 0.6, setup, (on, ["on 1"]), (off, ["off 1"]), (during, ["on 1"]),
		*heartbeats(0.6))
	train, level = pulses(edges, 2), pulses(edges, 3)
	assert len(level) == 1
	lo, hi = level[0]
	assert not any(r < hi and f > lo for r, f in train)
	assert [int(l.split()[2]) for _, l in lines(said, "clash")] == [11, 12, 13, 14, 15]
	assert [l.split()[:3] for _, l in said if l.startswith("err clash")] == [["err", "clash", "1"]]
	assert len(train) == 30 - 5


def test_a_command_too_long_after_its_frame_is_refused(outputs_sim):
	# Frame 5 rose at 166.7 ms; at 180 ms that is 13 ms after (allowed with a 20
	# ms bound), at 200 ms 33 ms after (refused, and the pin never moves)
	later = [(0.180, ["pulse 0 1000 5"]), (0.200, ["pulse 1 1000 5"])]
	edges, said = run(outputs_sim, 0.4, ["bound 20000"], *later, *heartbeats(0.4))
	ok = [l for _, l in said if l.startswith("ok pulse 0")]
	assert ok
	words = ok[0].split()
	t, k, after = int(words[3]), int(words[4]), int(words[5])
	assert k == 5 and after == t - rise_of(5)
	assert 13000 <= after <= 13400
	assert [l.split()[:3] for _, l in said if l.startswith("err late")] == [["err", "late", "1"]]
	assert pulses(edges, 3) == []
	assert pulses(edges, 2) and pulses(edges, 2)[0][1] - pulses(edges, 2)[0][0] == 1000


def test_the_watchdog_switches_everything_off(outputs_sim):
	# Nothing heard after 0.2 s: 250 ms later every output is low, the train stopped
	edges, said = run(outputs_sim, 1.0, ["train 0 1 0 0 3000", "run 0 -1", "on 2"], (0.2, ["hb"]))
	assert lines(said, "wd")
	wd_t = int(lines(said, "wd")[0][1].split()[1])
	assert 450000 <= wd_t <= 451000
	assert all(r < wd_t for r, _ in pulses(edges, 2))
	assert edges[4][-1][1] == 0 and edges[4][-1][0] <= wd_t + 2


def test_nothing_on_nothing_to_watch(outputs_sim):
	# The watchdog guards only outputs that are on: an idle board says nothing
	edges, said = run(outputs_sim, 0.8, ["id"])
	assert not lines(said, "wd")


def test_a_level_stays_on_at_most_its_max(outputs_sim):
	edges, said = run(outputs_sim, 0.5, ["max 0 100000", "on 0"], *heartbeats(0.5))
	got = pulses(edges, 2)
	assert len(got) == 1 and got[0][1] - got[0][0] in range(99990, 100010)
	assert any(l.startswith("e 0 0") and l.endswith("max") for _, l in said)


def test_counting_goes_on_through_a_pause(outputs_sim):
	# A pause of 0.8 s (a planned pause between bouts): frames 10, 11, ... go on, as campy's do, and the pause is said
	inputs = trigger(count=9) + ";" + trigger(count=5, start=START + 9 * PERIOD + 800000)
	edges, said = run(outputs_sim, 1.4, ["id"], inputs=inputs)
	ks = [int(l.split()[1]) for _, l in lines(said, "t")]
	assert ks == list(range(1, 15))
	gaps = [l.split()[1:] for _, l in lines(said, "gap")]
	assert len(gaps) == 1 and gaps[0][0] == "10"
	assert abs(int(gaps[0][1]) - (PERIOD + 800000)) <= 2


def test_a_train_keeps_its_frames_through_a_pause(outputs_sim):
	# every 2, phase 1: odd frames. The pause comes after frame 9 (odd), so a count that started again would put
	# the next pulses on the 10th, 12th and 14th triggers; they stay on frames 11 and 13
	second = START + 9 * PERIOD + 800000
	inputs = trigger(count=9) + ";" + trigger(count=5, start=second)
	edges, said = run(outputs_sim, 1.4, ["train 0 2 1 0 3000", "run 0 -1"], *heartbeats(1.4), inputs=inputs)
	rises = [r for r, _ in pulses(edges, 2)]
	assert len(rises) == 5 + 2
	after = [r for r in rises if r >= second]
	assert len(after) == 2
	for r, k in zip(after, (11, 13)):
		assert 0 <= r - (second + (k - 10) * PERIOD) <= 10, (k, r)
	assert [int(l.split()[2]) for _, l in lines(said, "p")][-2:] == [11, 13]


def test_reset_counts_from_1_again(outputs_sim):
	edges, said = run(outputs_sim, 0.6, ["id"], ((rise_of(10) + 5000) / 1e6, ["reset"]))
	assert any(l.startswith("ok reset") for _, l in said)
	ks = [int(l.split()[1]) for _, l in lines(said, "t")]
	assert ks == list(range(1, 11)) + list(range(1, 21))
	assert not lines(said, "gap")


def test_time_answers_with_the_last_frame(outputs_sim):
	edges, said = run(outputs_sim, 0.3, ["id"], (0.25, ["time"]))
	words = [l for _, l in said if l.startswith("ok time")][0].split()
	t, k, rise = int(words[2]), int(words[3]), int(words[4])
	assert 250000 <= t <= 250100 and k == 10 and rise - rise_of(10) in (0, 1)


def test_across_the_micros_wrap(outputs_sim):
	# micros() wraps at 2^32 us (71.6 minutes): times and pulses go on
	start = (1 << 32) - 300000
	inputs = trigger(start=start + START)
	edges, said = run(outputs_sim, 0.8, ["train 0 1 0 0 3000", "run 0 -1"],
		*[(t, c) for t, c in heartbeats(0.8)], inputs=inputs, start_us=start)
	got = pulses(edges, 2)
	assert len(got) >= 35
	assert all(f - r == 3000 for r, f in got)


def test_bad_commands_are_answered(outputs_sim):
	edges, said = run(outputs_sim, 0.05, ["nonsense", "pin 9 2", "train 0 2 2 0 3000", "run 0 -1", "pulse 0 0",
		"on 0 x"], inputs="")
	errs = [l for _, l in said if l.startswith("err")]
	assert len(errs) == 6


# ---------------------------------------------------------------- the 64-byte USB buffer (a real Nano ESP32's)

def status(said):
	line = [l for _, l in said if l.startswith("ok status")][-1]
	return dict(kv.split("=") for kv in line.split()[2:])


def test_status_comes_whole_through_a_64_byte_usb_buffer(outputs_sim):
	# About 110 characters: more than the Nano ESP32's USB takes at once. It was dropped, every time, on the real
	# board (13 November); now it goes out in pieces as USB takes them
	edges, said = run(outputs_sim, 0.3, ["id"], (0.25, ["status"]))
	st = status(said)
	assert set(st) == {"t", "frame", "period", "high", "running", "clashes", "lates", "wds", "late_max", "lost"}
	assert st["frame"] == "10" and st["lost"] == "0"


def test_answers_back_to_back_all_come_in_order(outputs_sim):
	# Seven commands at once: their answers, about 150 bytes together, come out within microseconds of each other
	commands = ["id", "time", "watchdog 300", "bound 40000", "time", "max 0 0", "id"]
	edges, said = run(outputs_sim, 0.05, commands, inputs="")
	answers = [l.split()[1] for _, l in said if l.startswith("ok ")]
	assert answers == ["campy_outputs", "time", "watchdog", "bound", "time", "max", "campy_outputs"]


def test_a_burst_of_pulse_reports_is_not_lost(outputs_sim):
	# Four trains on every frame: each trigger brings a "t" line, and 3 ms later four "p" lines at once (about
	# 150 bytes), more than USB takes at once. Each pulse is reported, and nothing is counted lost
	commands = ["train {} 1 0 0 3000".format(ch) for ch in range(4)] + ["run {} -1".format(ch) for ch in range(4)]
	edges, said = run(outputs_sim, 0.6, commands, *heartbeats(0.6), (0.55, ["status"]))
	for ch in range(4):
		made = pulses(edges, 2 + ch)
		reported = [l for _, l in lines(said, "p") if l.split()[1] == str(ch)]
		assert len(made) >= 25 and len(reported) == len(made), (ch, len(made), len(reported))
	assert [int(l.split()[1]) for _, l in lines(said, "t")] == list(range(1, len(lines(said, "t")) + 1))
	assert status(said)["lost"] == "0"


def test_without_the_usb_limit_nothing_changes(outputs_sim):
	# The same burst with no transmit buffer limit, as before this test simulated one: the same pulses and reports
	commands = ["train 0 1 0 0 3000", "run 0 -1"]
	limited = run(outputs_sim, 0.4, commands, *heartbeats(0.4))
	free = run(outputs_sim, 0.4, commands, *heartbeats(0.4), usb="")
	assert pulses(limited[0], 2) == pulses(free[0], 2)
	assert [l for _, l in limited[1]] == [l for _, l in free[1]]


# ---------------------------------------------------------------- an operant box (version 3): inputs, servos, links

A = {i: 30 + i for i in range(8)} # A0-A7 on the simulated board (tests/arduino_sim/Arduino.h); "100 + i" in commands
SERVO_PIN = 11


def pulse(pin, start, high):
	# One pulse on an input pin (inverted on a pull-up pin: the sensor pulls it low)
	return "{}:{}:{}:{}:1".format(pin, int(start), int(high) + 1, int(high))


def inputs_with(*pulses_):
	return ";".join([trigger()] + list(pulses_))


def said_inputs(said, i=None):
	# [(in, level, t, k, after)]
	out = [tuple(int(x) for x in l.split()[1:]) for _, l in lines(said, "i")]
	return [o for o in out if i is None or o[0] == i]


def duty(us):
	return int((us * (1 << 14) + 10000) // 20000)


def test_an_input_edge_is_stamped_to_the_microsecond_with_its_frame(outputs_sim):
	# A nose poke on A0 (pull-down, active high) 4 ms after frame 12's trigger, out 50 ms later; another just
	# before frame 20's trigger, while the board watches for it with interrupts off; a third while a train's pulse
	# is due. Each edge's time is when the pin changed, its frame the one it fell in.
	edges_at = [rise_of(12) + 4000, rise_of(20) - 120, rise_of(25) + 2999]
	ins = inputs_with(*[pulse(A[0], t, 50000 if n == 0 else 1000) for n, t in enumerate(edges_at)])
	setup = ["in 0 100 2 1 0", "train 0 1 0 0 3000", "run 0 -1"]
	edges, said = run(outputs_sim, 0.6, setup, *heartbeats(0.6), inputs=ins)
	assert [l for _, l in said if l.startswith("ok in")] == ["ok in 0 30 0"]
	got = said_inputs(said, 0)
	assert [g[1] for g in got] == [1, 0, 1, 0, 1, 0]
	for (i, level, t, k, after), want in zip(got[::2], edges_at):
		assert 0 <= t - want <= 3, (t, want)
		assert rise_of(k) <= t < rise_of(k + 1)
		assert after == t - rise_of(k) or abs(after - (t - rise_of(k))) <= 2
	assert got[0][3] == 12 and got[2][3] == 19 and got[4][3] == 25
	assert 0 <= got[1][2] - (edges_at[0] + 50000) <= 3
	# and the train is as exact as without an input
	for n, (r, f) in enumerate(pulses(edges, 2)[2:], start=3):
		assert 0 <= r - rise_of(n) <= 3 and f - r == 3000, (n, r)


def test_a_beam_break_on_a_pull_up_pin_is_active_low(outputs_sim):
	# An open-collector beam break pulls the pin low while the beam is broken: active 0, reported as 1
	t0 = 0.3e6
	ins = inputs_with(pulse(A[1], t0, 20000))
	edges, said = run(outputs_sim, 0.4, ["in 1 101 1 0 1000"], inputs=ins)
	assert [l for _, l in said if l.startswith("ok in")] == ["ok in 1 31 0"] # beam whole at the start
	got = said_inputs(said, 1)
	assert [g[1] for g in got] == [1, 0]
	assert 0 <= got[0][2] - t0 <= 3 and 0 <= got[1][2] - (t0 + 20000) <= 3


def test_bounces_are_one_edge_and_a_short_pulse_keeps_both(outputs_sim):
	# A lever's contact bouncing: 3 short closings, then closed for 30 ms. With 2 ms of lockout that is one press,
	# at its first contact, and one release. Then a 0.5 ms touch, shorter than the lockout: both its edges are said,
	# the release at its own time, once the lockout ends.
	t0, t1 = 0.2e6, 0.35e6
	bounce = [pulse(A[2], t0, 80), pulse(A[2], t0 + 200, 80), pulse(A[2], t0 + 400, 30000)]
	ins = inputs_with(*bounce, pulse(A[2], t1, 500))
	edges, said = run(outputs_sim, 0.45, ["in 2 102 2 1 2000"], inputs=ins)
	got = said_inputs(said, 2)
	assert [g[1] for g in got] == [1, 0, 1, 0]
	assert 0 <= got[0][2] - t0 <= 3
	assert 0 <= got[1][2] - (t0 + 400 + 30000) <= 3
	assert 0 <= got[2][2] - t1 <= 3 and 0 <= got[3][2] - (t1 + 500) <= 3
	release = [t for t, l in said if l.startswith("i 2 0") and int(l.split()[3]) >= t1][0]
	assert release >= t1 + 2000 # said once the lockout was over


def test_a_link_rewards_the_poke_on_the_board_once(outputs_sim):
	# Poke -> 40 ms valve pulse on channel 3 (D5), armed once: the first poke opens the valve within microseconds,
	# the second (the link spent) doesn't
	pokes = [rise_of(10) + 7000, rise_of(30) + 1000]
	ins = inputs_with(*[pulse(A[0], t, 20000) for t in pokes])
	setup = ["in 0 100 2 1 1000", "link 0 0 1 1 3 40000", "arm 0 1"]
	edges, said = run(outputs_sim, 0.7, setup, *heartbeats(0.7), inputs=ins)
	valve = pulses(edges, 5)
	assert len(valve) == 1
	r, f = valve[0]
	assert 0 <= r - pokes[0] <= 10 and f - r == 40000
	fired = [l.split() for _, l in lines(said, "x")]
	assert len(fired) == 1 and fired[0][1:3] == ["0", "0"] and fired[0][5] == "1"
	assert abs(int(fired[0][3]) - pokes[0]) <= 3 and fired[0][4] == "10"
	assert [int(l.split()[2]) for _, l in lines(said, "p") if l.split()[1] == "3"] == [10] # the pulse's frame


def test_a_link_moves_a_servo_and_a_move_goes_at_its_speed(outputs_sim):
	# A door servo on D11, 1000-2000 us, safe (closed) at 1000, 2000 us/s: a poke opens it (link, until disarmed);
	# 0.5 s for the whole way, in steps of 20 ms; said when it's there
	poke = 0.2e6
	ins = inputs_with(pulse(A[0], poke, 10000))
	setup = ["in 0 100 2 1 1000", "servo 0 11 1000 2000 1000 2000", "link 1 0 1 4 0 2000", "arm 1 -1"]
	edges, said = run(outputs_sim, 1.0, setup, *heartbeats(1.0), inputs=ins)
	pwm = edges[("pwm", SERVO_PIN)]
	assert pwm[0][1] == duty(1000)
	assert pwm[-1][1] == duty(2000)
	assert all(b[1] >= a[1] for a, b in zip(pwm, pwm[1:])) # never back
	moving = [t for t, d in pwm if d != duty(1000)]
	assert 0.2e6 + 15000 <= moving[0] <= 0.2e6 + 25000
	there = [(t, l) for t, l in lines(said, "m")]
	assert len(there) == 1 and there[0][1].split()[1:3] == ["0", "2000"]
	assert 0.69e6 <= int(there[0][1].split()[3]) <= 0.74e6
	for (a, _), (b, _) in zip(pwm[1:], pwm[2:]):
		assert 19000 <= b - a <= 21000


def test_move_at_once_and_its_bounds(outputs_sim):
	setup = ["servo 2 12 1000 2000 1500 0"]
	edges, said = run(outputs_sim, 0.2, setup, (0.05, ["move 2 1100"]), (0.1, ["move 2 2500"]), inputs="")
	pwm = edges[("pwm", 12)]
	assert [d for _, d in pwm] == [duty(1500), duty(1100)]
	assert 50000 <= pwm[1][0] <= 50100
	assert [l for _, l in said if l.startswith("err")] == ["err move: past that servo's min or max"]
	assert [l.split()[1:3] for _, l in lines(said, "m")] == [["2", "1100"]]


def test_the_watchdog_disarms_links_and_sends_servos_to_safety(outputs_sim):
	# Door opened, a reward link armed, then the host goes quiet at 0.2 s: 250 ms later the door goes back to its
	# safe position (at its speed) and a poke after that gives no reward
	poke = 0.7e6
	ins = inputs_with(pulse(A[0], poke, 10000))
	setup = ["in 0 100 2 1 1000", "servo 0 11 1000 2000 1000 4000", "move 0 2000", "link 0 0 1 1 3 40000",
		"arm 0 -1"]
	edges, said = run(outputs_sim, 1.2, setup, (0.1, HB), (0.2, HB), inputs=ins)
	wd_t = int(lines(said, "wd")[0][1].split()[1])
	assert 450000 <= wd_t <= 451000
	pwm = edges[("pwm", SERVO_PIN)]
	assert max(d for _, d in pwm) == duty(2000)
	assert pwm[-1][1] == duty(1000) and pwm[-1][0] > wd_t
	assert pulses(edges, 5) == [] and not lines(said, "x")
	assert len(lines(said, "wd")) == 1 # once back at safety, nothing more to guard


def test_alloff_makes_the_box_safe(outputs_sim):
	setup = ["in 0 100 2 1 1000", "servo 0 11 1000 2000 1000 0", "move 0 1800", "link 0 0 1 2 1 0", "arm 0 -1"]
	edges, said = run(outputs_sim, 0.3, setup, (0.1, ["alloff", "box"]), inputs="")
	assert [d for _, d in edges[("pwm", SERVO_PIN)]] == [duty(1000), duty(1800), duty(1000)]
	box = [l for _, l in said if l.startswith("ok box")][0].split()
	assert box[3:] == ["in=0", "armed=0", "s0=1000/1000"]


def test_pins_are_never_shared_with_an_input_or_a_servo(outputs_sim):
	commands = ["in 0 2 2 1 0", "in 0 10 2 1 0", "in 0 100 2 1 0", "servo 0 100 1000 2000 1500 0", "pin 0 100",
		"trig 100", "in 1 100 2 1 0", "servo 0 11 1000 2000 1500 0", "in 1 11 2 1 0", "in 0 -1", "pin 0 100"]
	edges, said = run(outputs_sim, 0.05, commands, inputs="")
	answers = [l for _, l in said if l.startswith(("ok", "err"))]
	assert answers == ["err that pin is taken", "err that pin is taken", "ok in 0 30 0", "err that pin is taken",
		"err that pin is an input's, a servo's or a camera's", "err that pin is an input's, a servo's or a camera's", "err that pin is taken",
		"ok servo 0 11 " + answers[7].split()[4], "err that pin is taken", "ok in 0 -1", "ok pin 0 100"]


def test_licks_alongside_photometry_trains(outputs_sim):
	# A lick sensor at 7 Hz (20 ms contacts) while two photometry trains run on alternate frames: every lick said,
	# both edges, and the trains' pulses as exact as ever
	licks = "{}:{}:{}:{}:{}".format(A[3], 150000, 142857, 20000, 6)
	ins = inputs_with(licks)
	setup = ["in 3 103 2 1 500", "group 0 1", "group 1 1", "train 0 2 1 0 3000", "train 1 2 0 0 3000", "run 0 -1",
		"run 1 -1"]
	edges, said = run(outputs_sim, 1.1, setup, *heartbeats(1.1), inputs=ins)
	got = said_inputs(said, 3)
	assert len(got) == 12 and [g[1] for g in got] == [1, 0] * 6
	for n, (i, level, t, k, after) in enumerate(got[::2]):
		assert 0 <= t - (150000 + n * 142857) <= 3
	for k, (r, f) in enumerate(sorted(pulses(edges, 2) + pulses(edges, 3)), start=1):
		assert 0 <= r - rise_of(k) <= (10 if k <= 2 else 3) and f - r == 3000, (k, r)


def test_bad_box_commands_are_answered(outputs_sim):
	commands = ["in 8 100 2 1 0", "in 0 100 3 1 0", "servo 0 11 400 2000 1500 0", "servo 0 11 1000 2000 2100 0",
		"move 0 1500", "link 0 0 1 1 3 1000", "arm 0 1", "link 0 9 1 1 3 1000", "link 0 0 1 6 3 1000"]
	edges, said = run(outputs_sim, 0.05, commands, inputs="")
	assert len([l for _, l in said if l.startswith("err")]) == len(commands)


# ---------------------------------------------------------------- one board for the cameras and the box (version 4)

CAM_P = 16666 # 60 fps, as trigger.ino rounds it (syncmatch.TriggerPeriodUs(60))
CAMS = (11, 12)


def camgo(said):
	# time 0 and the period, from the answer to camgo
	words = [l for _, l in said if l.startswith("ok camgo")][0].split()
	return int(words[3]), int(words[4])


def check_camera_pulses(edges, t0, n, period=CAM_P, pins=CAMS):
	# Every camera pin: n pulses, frame k (from 0) high from k * P + P / 2 to (k + 1) * P after time 0, exactly
	for pin in pins:
		got = pulses(edges, pin)
		assert len(got) == n, (pin, len(got), n)
		for k, (r, f) in enumerate(got):
			assert r == t0 + k * period + period // 2 and f == t0 + (k + 1) * period, (pin, k, r - t0, f - t0)


def test_the_board_makes_the_camera_pulses_as_trigger_ino_does(outputs_sim):
	# 30 frames at 60 fps on two camera pins: each where trigger.ino puts it, to the microsecond, and the board's frames
	# are those pulses (no trigger pin), each said with its exact time; then camend, and the count checked
	commands = ["cam {} {} {}".format(CAM_P, *CAMS), "camgo 30"]
	edges, said = run(outputs_sim, 0.7, commands, *heartbeats(0.7), (0.65, ["camstatus"]), inputs="")
	assert [l for _, l in said if l.startswith("ok cam ")] == ["ok cam {} 2".format(CAM_P)]
	t0, period = camgo(said)
	assert period == CAM_P
	check_camera_pulses(edges, t0, 30)
	frames = [(int(l.split()[1]), int(l.split()[2])) for _, l in lines(said, "t")]
	assert frames == [(k + 1, t0 + k * CAM_P + CAM_P // 2) for k in range(30)]
	end = [l.split() for _, l in lines(said, "camend")]
	assert end == [["camend", "30", str(t0 + 30 * CAM_P)]]
	assert not lines(said, "camerr")
	st = [l for _, l in said if l.startswith("ok camstatus")][0]
	assert "running=0 frames=30 planned=30 hw=30" in st


def test_frame_locked_trains_and_sensor_stamps_on_the_cameras_frames(outputs_sim):
	# A photometry train on odd frames and a poke stamped with its frame, with the frames from the board's own pulses
	poke = 0.2e6
	ins = pulse(A[0], poke, 20000)
	commands = ["cam {} {}".format(CAM_P, CAMS[0]), "in 0 100 2 1 0", "train 0 2 1 0 3000", "run 0 -1", "camgo 40"]
	edges, said = run(outputs_sim, 0.75, commands, *heartbeats(0.75), inputs=ins)
	t0, _ = camgo(said)
	check_camera_pulses(edges, t0, 40, pins=CAMS[:1])
	for i, (r, f) in enumerate(pulses(edges, 2)):
		k = 2 * i + 1 # frames from 1: odd frames
		assert 0 <= r - (t0 + (k - 1) * CAM_P + CAM_P // 2) <= 3 and f - r == 3000, (k, r)
	got = said_inputs(said, 0)[0]
	k = got[3]
	assert got[2] - poke in range(0, 4) and t0 + (k - 1) * CAM_P + CAM_P // 2 <= got[2] < t0 + k * CAM_P + CAM_P // 2


def test_a_late_loop_counts_the_camera_rise_before_stamping_an_input(outputs_sim):
	# The loop held up (simstall) across frame 11's rise, a poke starting after that rise and during the stall: when
	# the loop comes back, the rise it missed is counted first, so the poke is in frame 11, not frame 10
	commands = ["cam {} {}".format(CAM_P, CAMS[0]), "in 0 100 2 1 0", "camgo 40"]
	edges, said = run(outputs_sim, 0.75, commands, *heartbeats(0.75), inputs="")
	t0, _ = camgo(said)
	stall_at = t0 + 10 * CAM_P # frame 10's period has just ended; frame 11 rises P/2 later
	poke = stall_at + CAM_P // 2 + 1000
	stall = ((stall_at) / 1e6, ["simstall 10000"])
	edges, said = run(outputs_sim, 0.75, commands, stall, *heartbeats(0.75), inputs=pulse(A[0], poke, 20000))
	assert camgo(said)[0] == t0
	check_camera_pulses(edges, t0, 40, pins=CAMS[:1])
	got = said_inputs(said, 0)[0]
	_, level, t, k, after = got
	assert t >= poke and level == 1, got # stamped once the loop came back (after the stall), not before the poke
	assert k == 11 and t0 + 10 * CAM_P + CAM_P // 2 <= t < t0 + 11 * CAM_P + CAM_P // 2, got
	assert after == t - (t0 + 10 * CAM_P + CAM_P // 2), got
	frames = [(int(l.split()[1]), int(l.split()[2])) for _, l in lines(said, "t")]
	assert frames == [(j + 1, t0 + j * CAM_P + CAM_P // 2) for j in range(40)] # each counted once, at its own time


@pytest.mark.parametrize("where, extra", [(0.25, 0), (0.75, 0), (1.0, 1)])
def test_camstop_ends_at_a_period_end_with_no_pulse_cut_or_added(outputs_sim, where, extra):
	# A stop in a period's first half keeps its pulse; in its second half the pulse has risen and ends whole; under
	# CAM_MARGIN_US (50) from its end, one more period goes through. Never a short pulse, never one more than said.
	period_us = CAM_P
	k_stop = 12
	at = {0.25: period_us // 4, 0.75: 3 * period_us // 4, 1.0: period_us - 20}[where]
	commands = ["cam {} {}".format(period_us, CAMS[0]), "camgo 0"]
	# The command reaches the board then; t0 is a few us after the start of the run's clock
	edges, said = run(outputs_sim, 0.5, commands, *heartbeats(0.5), inputs="")
	t0, _ = camgo(said)
	stop_t = (t0 + k_stop * period_us + at) / 1e6
	edges, said = run(outputs_sim, 0.5, commands, (stop_t, ["camstop"]), *heartbeats(0.5), inputs="")
	assert camgo(said)[0] == t0
	planned = int([l for _, l in said if l.startswith("ok camstop")][0].split()[2])
	assert planned == k_stop + 1 + extra, (planned, where)
	check_camera_pulses(edges, t0, planned, pins=CAMS[:1])
	assert [l.split()[1] for _, l in lines(said, "camend")] == [str(planned)]
	assert not lines(said, "camerr")


@pytest.mark.parametrize("stop", [False, True])
def test_the_timer_stops_itself_while_the_sketch_is_stalled(outputs_sim, stop):
	# The loop held up (simstall, the simulated board's only) across the end: the timer's interrupt stops it at its
	# count by itself, the last pulse whole. And a camstop in a period's second half, the loop stalled right after:
	# the order given then stops it at that period's end.
	commands = ["cam {} {}".format(CAM_P, CAMS[0]), "camgo {}".format(0 if stop else 10)]
	edges, said = run(outputs_sim, 0.6, commands, inputs="")
	t0, _ = camgo(said)
	if stop:
		at = (t0 + 6 * CAM_P + 3 * CAM_P // 4) / 1e6
		later = [(at, ["camstop", "simstall 300000"])]
		n = 7
	else:
		later = [((t0 + 8 * CAM_P) / 1e6, ["simstall 300000"])] # from frame 9 to well past the end
		n = 10
	edges, said = run(outputs_sim, 0.6, commands, *later, inputs="")
	check_camera_pulses(edges, t0, n, pins=CAMS[:1])
	assert [l.split()[1] for _, l in lines(said, "camend")] == [str(n)] and not lines(said, "camerr")


def test_the_sync_output_is_where_campy_syncmatch_works_it_out(outputs_sim):
	# trigger.ino's sync train (seed, 10 ms pulses, 200-1000 ms gaps) from the cameras' time 0, its edges exactly where
	# campy-syncmatch puts them with no hold (the camera edges are the timer's: nothing to hold)
	from campy import syncmatch
	sync = dict(seed=4242, width_us=10000, min_gap_ms=200, max_gap_ms=1000, frame_period_us=CAM_P, hold_guard_us=0,
		hold_after_us=0)
	commands = ["cam {} {}".format(CAM_P, CAMS[0]), "camsync 13 4242 10000 200 1000", "camgo 0"]
	edges, said = run(outputs_sim, 4.0, commands, *heartbeats(4.0), inputs="")
	t0, _ = camgo(said)
	got = pulses(edges, 13)
	rises, falls = syncmatch.SyncEdges(sync, 4.0e6 - t0 - 20000)
	assert len(got) == len(rises) >= 4
	for (r, f), wr, wf in zip(got, rises, falls):
		assert 0 <= r - t0 - wr <= 1 and 0 <= f - t0 - wf <= 1, (r - t0, wr, f - t0, wf)


def test_the_sync_output_ends_with_the_cameras(outputs_sim):
	commands = ["cam {} {}".format(CAM_P, CAMS[0]), "camsync 13 7 5000 50 100", "camgo 60"] # 1 s of frames
	edges, said = run(outputs_sim, 2.0, commands, *heartbeats(2.0), inputs="")
	t0, _ = camgo(said)
	end = t0 + 60 * CAM_P
	got = pulses(edges, 13)
	assert got and all(r < end for r, _ in got)
	assert edges[13][-1][1] == 0 # low at the end


def test_the_watchdog_never_stops_the_cameras_but_camwatch_does(outputs_sim):
	# The host goes quiet at 0.2 s with a level on: the box's watchdog switches it off at 0.45 s, and the camera pulses
	# go on to their count. With camwatch 300 ms they stop at a period's end once 300 ms have gone by (camwd).
	commands = ["cam {} {}".format(CAM_P, CAMS[0]), "on 3", "camgo 60"]
	edges, said = run(outputs_sim, 1.3, commands, (0.2, HB), inputs="")
	t0, _ = camgo(said)
	assert lines(said, "wd")
	check_camera_pulses(edges, t0, 60, pins=CAMS[:1])
	edges, said = run(outputs_sim, 1.3, ["camwatch 300"] + commands, (0.2, HB), inputs="")
	t0, _ = camgo(said)
	wd_t = int(lines(said, "camwd")[0][1].split()[1])
	assert 500000 <= wd_t <= 501000
	n = int(lines(said, "camend")[0][1].split()[1])
	assert (wd_t - t0) // CAM_P <= n <= (wd_t - t0) // CAM_P + 2 and n < 60
	check_camera_pulses(edges, t0, n, pins=CAMS[:1])


def test_box_work_moves_no_camera_edge(outputs_sim):
	# A servo moving, an input chattering at 500 Hz, and a burst of serial commands while the camera pulses run: every
	# camera edge where it belongs, and every frame said
	chatter = "{}:{}:{}:{}:{}".format(A[1], 50000, 2000, 1000, 300)
	commands = ["cam {} {}".format(CAM_P, CAMS[0]), "in 1 101 2 1 0", "servo 0 14 1000 2000 1000 5000",
		"camgo 40"]
	busy = [(0.1 + 0.05 * i, ["move 0 {}".format(2000 if i % 2 == 0 else 1000), "status", "box", "camstatus"])
		for i in range(10)]
	edges, said = run(outputs_sim, 0.8, commands, *busy, *heartbeats(0.8), inputs=chatter)
	t0, _ = camgo(said)
	check_camera_pulses(edges, t0, 40, pins=CAMS[:1])
	assert len(lines(said, "t")) == 40 and len(said_inputs(said, 1)) >= 100


def test_camera_commands_are_checked(outputs_sim):
	commands = ["cam 50 11", "cam 70000 11", "cam 16666 2", "cam 16666 11 11", "camgo 10", "cam 16666 11",
		"trig 10", "reset", "camsync 11 1 1000 50 100", "camsync 13 1 60000 50 100", "camstop", "cam 0", "camgo 1"]
	edges, said = run(outputs_sim, 0.05, commands, inputs="")
	answers = [l for _, l in said if l.startswith(("ok", "err"))]
	assert answers[:5] == ["err cam <period_us 100-65535> <pin> [pin ...] (up to 4), or cam 0"] * 2 + \
		["err that pin is taken", "err cam <period_us 100-65535> <pin> [pin ...] (up to 4), or cam 0",
		"err no camera pulses set (cam)"]
	assert answers[5] == "ok cam 16666 1"
	assert answers[6:8] == ["err the board makes the camera pulses (cam): its frames come from them; cam 0 first"] * 2
	assert answers[8] == "err that pin is taken" and answers[9].startswith("err camsync")
	assert answers[10] == "err the camera pulses aren't running" and answers[11] == "ok cam 0"
	assert answers[12] == "err no camera pulses set (cam)"


# ---------------------------------------------------------------- the USB link (version 5): linkwatch and quiet

def test_linkwatch_reattaches_the_link_once_per_silence(outputs_sim):
	# Heartbeats until 0.2 s, then nothing: 500 ms on the link is dropped, attached again 200 ms later (said); not
	# again in that silence; a byte at 1.5 s arms it again, and the next silence drops it once more
	commands = ["linkwatch 500"]
	later = [(t, HB) for t in (0.05, 0.1, 0.15, 0.2)] + [(1.5, HB)]
	edges, said = run(outputs_sim, 2.4, commands, *later, inputs="")
	usb = edges.get("usb", [])
	assert [w for _, w in usb] == ["detach", "attach", "detach", "attach"], usb
	assert 700000 <= usb[0][0] <= 702000 and 199000 <= usb[1][0] - usb[0][0] <= 201000
	assert 2000000 <= usb[2][0] <= 2002000
	said_links = [l.split() for _, l in lines(said, "link")]
	assert [w[2:] for w in said_links] == [["reattached", "1"], ["reattached", "2"]]


def test_linkwatch_is_off_by_default_and_checked(outputs_sim):
	edges, said = run(outputs_sim, 1.0, ["id", "linkwatch 100", "linkwatch 70000", "linkwatch 0"], inputs="")
	assert not edges.get("usb")
	assert [l for _, l in said if l.startswith(("ok link", "err link"))] == ["err linkwatch <ms 200-60000, 0 off>"] * 2 + \
		["ok linkwatch 0"]


def test_quiet_says_fewer_lines_and_pulses_the_same(outputs_sim):
	# A frame's line for frame 1 and every 10th, no line per train pulse, a line still for a pulse asked for; the
	# train's pin pulses on every frame as before
	commands = ["quiet 10 0", "train 0 1 0 0 3000", "run 0 -1"]
	edges, said = run(outputs_sim, 0.65, commands, (0.3, ["pulse 3 1000"]), *heartbeats(0.65))
	assert [int(l.split()[1]) for _, l in lines(said, "t")] == [1, 10, 20, 30]
	assert len(pulses(edges, 2)) == 33 # the train: every frame
	p = [l.split() for _, l in lines(said, "p")]
	assert [w[1] for w in p] == ["3"] # only the asked-for pulse
	assert [l for _, l in said if l.startswith("ok quiet")] == ["ok quiet 10 0"]


# ---------------------------------------------------------------- two links (version 6): USB, and the UART on D0/D1

def answers(said):
	return [line for _, line in said if line.split()[0] in ("ok", "err")]


def beats(start_s, end_s, every_s=0.05):
	# Heartbeats every 50 ms, as campy's Board sends them, from start_s to before end_s
	return [(start_s + i * every_s, HB) for i in range(int(round((end_s - start_s) / every_s)))]


def test_usb_has_the_board_from_its_first_command_and_the_uart_is_told_so(outputs_sim):
	# Any first command on USB takes the board and runs, with no id, as in version 5. From then the UART's id is
	# answered "err busy usb", and nothing else it says is run or answered
	edges, usb, uart = run_links(outputs_sim, 0.3, ["on 0"], beats(0.05, 0.3), [(0.1, ["id", "on 1", "alloff", "id"])],
		inputs="")
	assert usb[0][1] == uart[0][1] == "ready campy_outputs 6" # power-up is said on both
	assert answers(usb)[0].startswith("ok on 0 ") and len(answers(usb)) == 1
	assert [line for _, line in uart[1:]] == ["err busy usb"] * 2
	assert [level for _, level in edges[2]] == [1] and 3 not in edges


def test_the_uart_has_the_board_from_its_id_and_everything_said_goes_to_it_alone(outputs_sim):
	# The camera trigger's frames and the answers follow the claim; before it, nobody hears the frames
	edges, usb, uart = run_links(outputs_sim, 0.6, [], [(0.4, ["id", "on 3", "status"])],
		[(0.29, ["id", "on 1"])] + beats(0.35, 0.6))
	assert answers(uart)[0] == "ok campy_outputs 6" and answers(uart)[1].startswith("ok on 1 ")
	frames = [int(line.split()[1]) for _, line in lines(uart, "t")]
	assert frames == list(range(frames[0], 31)) and frames[0] == 13 # rise_of(13) is the first after 0.29 s
	assert [line for _, line in usb] == ["ready campy_outputs 6", "err busy uart"]
	assert [level for _, level in edges[3]] == [1] and 5 not in edges


def test_noise_on_the_uart_never_takes_the_board_and_never_runs(outputs_sim):
	# Before anyone has the board: whole commands but id, junk, half an id. Then USB takes it as if nothing had come
	noise = ["alloff", "on 0", "pulse 1 5000", "xid", "id 1", "\x01\x02id", "campy login:", "x" * 200, ""]
	edges, usb, uart = run_links(outputs_sim, 0.3, [], [(0.2, ["on 2"])], [(0.05, noise), (0.1, ["id~69", "~00", "id"])],
		inputs="") # the last id: too soon after the framing errors for a line to be trusted
	assert [line for _, line in uart] == ["ready campy_outputs 6"]
	assert answers(usb)[0].startswith("ok on 2 ") # nobody had it: no "err busy"
	assert sorted(p for p in edges if isinstance(p, int)) == [4]


@pytest.mark.parametrize("spoilt", ["pulse 0 1~300000", "pulse 0 10000~30", "~00pulse 0 10000", "pulse 0 1\x020000"])
def test_a_uart_line_with_a_framing_error_is_dropped_whole(outputs_sim, spoilt):
	# The byte it spoilt may be gone or be another: a pulse of 1 s could become one of 100 s. The owner's lines
	# after it run as before (20 ms on: which line the error was in isn't known to the byte)
	edges, usb, uart = run_links(outputs_sim, 0.3, [], [], [(0.05, ["id"]), (0.1, [spoilt]), (0.13, ["pulse 1 5000", "",
		"link who"])], inputs="")
	assert 2 not in edges and len(pulses(edges, 3)) == 1
	assert [a.split()[1] for a in answers(uart)] == ["campy_outputs", "pulse", "link"]
	assert answers(uart)[-1] == "ok link who uart 0 1" # and counted: the desk test of the wire needs to know


@pytest.mark.parametrize("owner", ["usb", "uart"])
def test_an_owner_held_up_past_the_watchdog_keeps_the_board(outputs_sim, owner):
	# Link-failure test 2, the direct link: quiet for 300 ms with the watchdog at 250 and an output on. The board makes
	# itself safe (wd), and the owner's next commands run with no new id. (campy-box sends its setup again after a wd,
	# never an id: version 6's first design gave the board up with the watchdog, and would have dropped all of it)
	mine = [(0.02, ["id", "on 0"])] + beats(0.05, 0.2) + [(0.5, ["on 1"])]
	links = dict(later=mine, uart=[]) if owner == "usb" else dict(later=[], uart=mine)
	edges, usb, uart = run_links(outputs_sim, 0.6, [], inputs="", **links)
	said = usb if owner == "usb" else uart
	assert [level for _, level in edges[2]] == [1, 0]
	assert 400000 <= edges[2][1][0] <= 400100 # 250 ms after the last heartbeat, at 0.15 s
	assert len(lines(said, "wd")) == 1
	assert [a.split()[:2] for a in answers(said)] == [["ok", "campy_outputs"], ["ok", "on"], ["ok", "on"]]
	assert [level for _, level in edges[3]] == [1]


@pytest.mark.parametrize("dead", ["usb", "uart"])
def test_a_dead_owner_s_board_goes_to_the_other_link_and_the_camera_pulses_go_on(outputs_sim, dead):
	# Link-failure test 4: the owner dies with only camera and sync pulses running, so no output is on and the watchdog
	# never fires. The other link's id is refused while the owner is quiet for less than the watchdog's time, and takes
	# the board after it. Every camera pulse to the planned count is made, and the sync output's as planned
	from campy import syncmatch
	first = [(0.02, ["id", "cam {} {}".format(CAM_P, CAMS[0]), "camsync 13 4242 5000 100 200", "camgo 60"])] + \
		beats(0.05, 0.3)
	other = [(0.45, ["id"]), (0.6, ["id", "camstatus"])] + beats(0.65, 1.4)
	links = dict(later=first, uart=other) if dead == "usb" else dict(later=other, uart=first)
	edges, usb, uart = run_links(outputs_sim, 1.4, [], inputs="", **links)
	lost, new = (usb, uart) if dead == "usb" else (uart, usb)
	assert answers(new)[:2] == ["err busy {}".format(dead), "ok campy_outputs 6"]
	assert "running=1" in answers(new)[2] and not lines(lost, "wd")
	t0, _ = camgo(lost)
	check_camera_pulses(edges, t0, 60, pins=CAMS[:1])
	assert lines(new, "camend")[0][1].split()[1] == "60" and not lines(new, "camerr")
	sync = dict(seed=4242, width_us=5000, min_gap_ms=100, max_gap_ms=200, frame_period_us=CAM_P, hold_guard_us=0,
		hold_after_us=0)
	planned, _ = syncmatch.SyncEdges(sync, 60 * CAM_P)
	assert [r - t0 - w for (r, _), w in zip(pulses(edges, 13), planned)] == pytest.approx([0] * len(planned), abs=1)
	# The one that lost it is told, once; nothing the board says goes to it any more
	assert [line.split()[2:] for _, line in lines(lost, "link")] == [["taken", "uart" if dead == "usb" else "usb"]]
	assert lost[-1][1].split()[0] == "link"


def test_the_link_that_lost_the_board_hears_of_it_with_its_next_ids_until_it_goes_on(outputs_sim):
	# USB so slow that it can't take the line when the UART takes the board (10 bytes a ms, 20 lines waiting). When USB
	# has the board back, each id says it, with the time it happened, until USB says something other than hb and time
	later = [(0.2, ["id", "time", "hb"]), (0.25, ["id", "on 0", "id"])]
	edges, usb, uart = run_links(outputs_sim, 0.4, ["watchdog 50"] + ["status"] * 20, later, [(0.06, ["id"])],
		inputs="", usb="10:1000")
	after = [line.split()[0] + " " + line.split()[2 if line.startswith("link") else 1] for t, line in usb if t > 200000
		and line]
	assert all(line.count("link") + line.count("ok ") <= 1 for _, line in usb), usb # no line glued to a half-said one
	assert after[:7] == ["link taken", "ok campy_outputs", "ok time", "link taken", "ok campy_outputs", "ok on",
		"ok campy_outputs"], usb
	assert len({line for _, line in lines(usb, "link")}) == 1 and abs(int(lines(usb, "link")[0][1].split()[1]) - 60000) < 2000


def test_a_glitch_on_an_idle_uart_doesn_t_swallow_the_next_command(outputs_sim):
	# A Pi that starts up leaves half a byte on the wire, and 0.1 s later says its first line
	edges, usb, uart = run_links(outputs_sim, 0.3, [], [], [(0.05, ["~00id"]), (0.1, ["id"])], inputs="")
	assert answers(uart) == ["ok campy_outputs 6"]
	env = dict(os.environ, SIM_UART="1", SIM_INPUT="", SIM_USB_TX=USB)
	argv = [outputs_sim, "400000", "", "50000u:id\n", "100000u:~00~f8", "200000u:pulse 0 1000\n"] # no line's end
	out = subprocess.run(argv, capture_output=True, text=True, check=True, env=env).stdout
	assert "ok pulse 0" in out


def test_the_new_owner_finds_everything_low(outputs_sim):
	# The owner dies with an output on, a train running and a link armed. The other link's id is refused until the
	# watchdog's time is over, and by its answer all of that is off: a poke fires nothing, no train pulse follows. The
	# time is the owner's own: with a watchdog of 10 s, 0.3 s of silence isn't enough, and the output stays on
	first = ["watchdog 50", "in 0 100 2 1 0", "link 0 0 1 2 1 0", "arm 0 -1", "train 2 1 0 0 1000", "run 2 -1", "on 0"]
	edges, usb, uart = run_links(outputs_sim, 0.4, first, [], [(0.045, ["id"]), (0.055, ["id"]), (0.3, ["box", "status"])],
		inputs=pulse(A[0], 200000, 20000) + ";" + trigger())
	assert answers(uart)[:2] == ["err busy usb", "ok campy_outputs 6"]
	assert [level for _, level in edges[2]] == [1, 0] and edges[2][1][0] <= uart[2][0]
	assert 3 not in edges and 4 not in edges
	assert "armed=0" in answers(uart)[2] and "high=0 running=0" in answers(uart)[3]
	edges, usb, uart = run_links(outputs_sim, 0.4, ["watchdog 10000", "on 0"], [], [(0.3, ["id"])], inputs="")
	assert answers(uart) == ["err busy usb"] and [level for _, level in edges[2]] == [1]


def test_who_has_the_board_can_be_asked_without_taking_it(outputs_sim):
	# campy on USB held up for 300 ms, as computers are, with the watchdog at 250. A Pi that asked for the board with
	# id every 100 ms would take it in that pause, and campy would stop: that is the rule, for a dead owner's sake. So a
	# daemon that waits asks "link who" (campy/iobox/daemon.py), which takes nothing, whatever the pause
	pause = beats(0.05, 0.2) + [(0.5, ["time"])]
	asks = [(0.1 * i, ["id"]) for i in range(1, 6)]
	edges, usb, uart = run_links(outputs_sim, 0.6, ["id"], pause, asks, inputs="")
	assert answers(uart)[:3] == ["err busy usb"] * 3 and answers(uart)[3] == "ok campy_outputs 6"
	assert answers(usb) == ["ok campy_outputs 6"] and lines(usb, "link")
	asks = [(0.1 * i, ["link who"]) for i in range(1, 6)]
	edges, usb, uart = run_links(outputs_sim, 0.6, ["id"], pause, asks, inputs="")
	said = [a.split() for a in answers(uart)]
	assert [w[:4] for w in said] == [["ok", "link", "who", "usb"]] * 5
	assert [int(w[4]) for w in said] == [0, 50, 150, 250, 0]
	assert [a.split()[1] for a in answers(usb)] == ["campy_outputs", "time"] and not lines(usb, "link")
	# Nobody has it, and asking takes it on neither link; the owner may ask too
	edges, usb, uart = run_links(outputs_sim, 0.3, ["link who"], [(0.2, ["link who"])], [(0.1, ["link who"]),
		(0.15, ["id", "link who"])], inputs="")
	assert answers(usb)[0] == "ok link who none 0 0" and answers(usb)[1] in ("ok link who uart 49 0",
		"ok link who uart 50 0")
	assert answers(uart) == ["ok link who none 0 0", "ok campy_outputs 6", "ok link who uart 0 0"]


def test_a_board_held_up_itself_reads_its_owner_first(outputs_sim):
	# The board's own loop held up for 300 ms: the owner's heartbeats wait in the UART's buffer, the other link's id
	# in USB's. The owner wasn't silent, the board was deaf: it keeps the board
	owner = [(0.02, ["id"])] + beats(0.05, 0.1) + [(0.1, ["simstall 300000"])] + beats(0.15, 0.6)
	edges, usb, uart = run_links(outputs_sim, 0.6, [], [(0.2, ["id"])], owner + [(0.55, ["time"])], inputs="")
	assert answers(usb) == ["err busy uart"]
	assert [a.split()[1] for a in answers(uart)] == ["campy_outputs", "simstall", "time"]


def test_link_release_gives_the_board_up_at_once(outputs_sim):
	# The daemon's clean end: everything low, camera pulses on, and the other link needn't wait for the silence
	first = [(0.02, ["id", "cam {} {}".format(CAM_P, CAMS[0]), "camgo 20", "on 0"]), (0.1, ["link release"])]
	edges, usb, uart = run_links(outputs_sim, 0.5, [], [(0.101, ["id", "on 1"])] + beats(0.15, 0.5), first, inputs="")
	assert answers(uart)[-1] == "ok link release" and uart[-1][1] == "ok link release" # nothing after it
	assert [a.split()[1] for a in answers(usb)] == ["campy_outputs", "on"]
	assert [level for _, level in edges[2]] == [1, 0] and edges[2][1][0] < 100100
	check_camera_pulses(edges, camgo(uart)[0], 20, pins=CAMS[:1])


def test_the_usb_self_heal_acts_only_while_usb_has_the_board(outputs_sim):
	# linkwatch over the UART: answered 0, whatever is asked, and USB is never dropped for the UART's silence. A USB
	# host that asked for it and died: once the UART has the board, USB is left alone
	edges, usb, uart = run_links(outputs_sim, 1.5, [], [], [(0.02, ["id", "linkwatch 500", "linkwatch 5"])], inputs="")
	assert answers(uart)[1:] == ["ok linkwatch 0", "err linkwatch <ms 200-60000, 0 off>"]
	assert "usb" not in edges
	edges, usb, uart = run_links(outputs_sim, 1.5, ["linkwatch 500"], [], [(0.3, ["id"])], inputs="")
	assert answers(uart) == ["ok campy_outputs 6"] and "usb" not in edges


def test_d0_and_d1_are_the_uarts_while_it_has_the_board(outputs_sim):
	# Over the UART they'd cut the link the command came by. Over USB they are pins as before version 6
	commands = ["pin 0 0", "servo 0 1 1000 2000 1000 0", "in 0 1 0 1 0", "pin 0 2"]
	edges, usb, uart = run_links(outputs_sim, 0.1, [], [], [(0.02, ["id"] + commands)], inputs="")
	assert [a.split()[0] for a in answers(uart)] == ["ok", "err", "err", "err", "ok"]
	edges, usb, uart = run_links(outputs_sim, 0.1, commands[:2], uart=[], inputs="")
	assert [a.split()[0] for a in answers(usb)] == ["ok"] * 2


def test_a_half_said_line_never_joins_the_next_ones(outputs_sim):
	# USB so slow that a line is half said (10 bytes a ms) when the UART takes the board: the rest of it, and what
	# waited behind it, are the old owner's, and never reach the new one
	edges, usb, uart = run_links(outputs_sim, 0.4, ["watchdog 50"] + ["status"] * 20, [], [(0.06, ["id", "time"])],
		inputs="", usb="10:1000")
	assert [a.split()[1] for a in answers(uart)] == ["campy_outputs", "time"]
	edges, usb, uart = run_links(outputs_sim, 0.4, ["watchdog 50"] + ["status"] * 20, [(0.2, ["id"])],
		[(0.06, ["id"])], inputs="", usb="10:1000")
	assert usb[-1][1] == "ok campy_outputs 6" and usb[-2][1].startswith("link ") and \
		usb[-3][1].startswith("ok status t=") and not usb[-3][1].endswith("lost=0"), usb # half of it, and its end
