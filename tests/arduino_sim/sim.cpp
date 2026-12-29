// Runs trigger.ino (or another sketch) against a simulated clock and prints every pin change as
// "<microseconds> <pin> <level>", and what the sketch says on its serial port
// as "serial <microseconds> <text>" (text with \r and \n written as such).
//   sim <end_us> <command> [<at_us>:<command> ...]
// The first command is waiting at power-up; the others arrive at their times.
// A command "@<path>" is that file's contents (Windows limits a command line's length).
// SIM_UART=1 in the environment gives the board its second link, Serial0 (the UART on D0/D1): "<at_us>u:<command>"
// arrives there, and what the sketch says on it is printed as "uart <microseconds> <text>". In such a command "~XX"
// is a byte XX (hex) that came with a framing error (SimUartError). Unset: nothing comes on it, and what the sketch
// says there is gone.
// SIM_START_US in the environment starts the clock there instead of at 0 (to
// run a sketch across micros()'s 32-bit wrap); all times printed are the clock's.
// SIM_USB_TX="<bytes>:<us>" gives the serial port a transmit buffer of that many bytes, which USB empties at that
// many bytes per <us> (the Nano ESP32's is 64 bytes): availableForWrite says the room left, and a print that
// doesn't fit waits for it, the clock running, as the real one does. Unset: no limit. Simulated clock only.
// SIM_INPUT makes an input pin a pulse train, as a camera trigger:
// "<pin>:<start_us>:<period_us>:<high_us>:<count>", several separated by ";"
// (digitalRead: HIGH during a pulse, or LOW on a pin the sketch set INPUT_PULLUP: a sensor pulling it
// down, as an open-collector beam break does). In live mode, times from the start.
// The camera timer (SimCamStart, as campy_outputs uses the ESP32's MCPWM): from time 0, each period P is low for
// its first half and high for its second; its edges are printed with their exact times as the clock passes them,
// and the sketch's on_rise is called at each rise, as the timer's interrupt. SimCamStopAtZero stops it at its next
// zero (a period's end; at a rise, the end of that period), SimCamHold at once, its pins low.
// PWM (ledcAttach, ledcWrite, ledcDetach) is printed as "pwm <microseconds> <pin> <duty> <freq> <bits>",
// duty -1 once detached.
//
//   sim live
// Runs it in real time instead, as a serial device: it reads its commands
// from stdin and says what it says on stdout (a pseudo-terminal's master end,
// so that campy can open the other end as the Arduino's port), and logs to
// stderr every pin change, "rx <microseconds> <text>" for what it received
// and "serial <microseconds> <text>" for what it said. Not on Windows.
// SIM_UART_FD=<n> gives it Serial0 too: the file descriptor n, another pseudo-terminal's master end, logged as "urx"
// and "uart". Unset: one link, as before.
// Its clock is the computer's, but for the time the computer keeps it waiting on
// its own input and output (its log, the pseudo-terminal) or oversleeping (Waited):
// a real board has no log and no other programs, and neither holds it up.
// The programs talking to it run on through such a wait, so a test starts it with tests/simboard.py, which keeps the
// log off the disk while it runs.
// SIM_CLOCK=host keeps the computer's clock instead, through those waits too, as a real board's crystal goes on
// whatever holds the sketch up. For a test that maps the board's clock to the computer's from round trips once a
// second (campy-rules' ClockMap, as for a real board): the default clock fell behind the computer's under load (53 ms
// in half a second beside other tests), so board times put on the host clock were tens of ms early until the next
// round trip. The cost: a sketch held up longer than an input pulse misses it, as a real board's polled pin would.
#include "Arduino.h"
#include <cctype>
#include <cstdarg>
#include <chrono>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <map>
#include <string>
#include <vector>
#ifndef _WIN32
#include <poll.h>
#include <time.h>
#include <unistd.h>
#endif

void setup();
void loop();

static bool live = false;
static std::chrono::steady_clock::time_point started;
static unsigned long long now_us = 0;
// The board's links to a host: what came on each, how far the sketch has read it, and what comes later (simulated
// clock); live, the file descriptors it reads and writes
struct HostLink {
	const char* said; // what its lines are called in the log: what the sketch said, what it received
	const char* received;
	bool there;
	int in, out;
	std::string input;
	size_t pos;
	std::vector<std::pair<unsigned long long, std::string> > later;
};
static HostLink links[2] = {{"serial", "rx", true, 0, 1, "", 0, {}}, {"uart", "urx", false, -1, -1, "", 0, {}}};
static bool uart_error = false;
static std::map<int, int> level;
struct Pulses { int pin; unsigned long long start, period, high, count; };
static std::vector<Pulses> inputs;
SimSerial Serial = {0}, Serial0 = {1};

// Live: the clock held (SIGUSR1) at held_at until the next byte comes. The signal's handler notes the time itself:
// an idle sketch may not read its clock again until that byte (it waits in poll), and a hold first taken then holds
// nothing. One thread, and the time written before the flag, so Now reads it whole
static std::chrono::steady_clock::time_point hold_time;
static volatile sig_atomic_t hold_asked = 0;
static bool held = false;
static unsigned long long held_at = 0;

#ifndef _WIN32
static void OnHold(int) {
	hold_time = std::chrono::steady_clock::now();
	hold_asked = 1;
}
#endif

static unsigned long long shown = 0; // live: the clock's last reading
static bool host_clock = false; // live: SIM_CLOCK=host, the computer's clock through every wait

static unsigned long long Now() {
	if (live) {
		unsigned long long real = (unsigned long long) std::chrono::duration_cast<std::chrono::microseconds>(
			std::chrono::steady_clock::now() - started).count();
		if (hold_asked && !held) {
			held = true;
			// Signed: a hold asked during a wait the clock then left out (Waited moved started past it) comes before
			// started. Taken as unsigned, that was a huge time, cut to real: the clock held nowhere, at the next byte
			long long at = (long long) std::chrono::duration_cast<std::chrono::microseconds>(hold_time - started).count();
			if (at > (long long) real) at = (long long) real;
			if (at < (long long) shown) at = (long long) shown;
			held_at = (unsigned long long) at;
		}
		hold_asked = 0;
		unsigned long long t = held ? held_at : real;
		if (t < shown) t = shown; // never back: the sketch would take it for micros() wrapping round
		shown = t;
		return t;
	}
	return now_us;
}

static void Release() {
	// The clock on from where it was held
	Now(); // a hold asked for and not yet taken: taken first
	if (!held) return;
	started = std::chrono::steady_clock::now() - std::chrono::microseconds(held_at);
	held = false;
}

// Live: what the computer keeps the simulator waiting for, beyond this, is not
// the board's time. Its clock stands still for it, as when held: a write to its
// log that the disk holds up, a write to the pseudo-terminal that the program on
// the other end isn't reading, and a sleep woken late, waiting for a processor.
// A real board has no log and no other programs, so its clock and its outputs go
// on; the simulator's stopped instead. The Pico's queue (20 ms ahead) then ran
// dry, moving every later edge by the wait: 54.8, 184 and 414 ms on GitHub's
// Linux runners, and log writes held up to 7 s on a Mac with a disk being filled
// beside it. Up to HOST_SLACK_US of each wait still counts: as long as nothing
// holds the simulator up, its clock is the computer's.
static const long long HOST_SLACK_US = 1000;

static void Waited(std::chrono::steady_clock::time_point since, long long asked_us) {
	long long took = (long long) std::chrono::duration_cast<std::chrono::microseconds>(
		std::chrono::steady_clock::now() - since).count();
	long long lost = took - asked_us - HOST_SLACK_US;
	if (live && !host_clock && lost > 0) started += std::chrono::microseconds(lost); // held: Release sets started again
}

static int Log(const char* format, ...) {
	// A line of the log: stdout, or live, stderr (the disk may hold it up: Waited)
	std::chrono::steady_clock::time_point since = std::chrono::steady_clock::now();
	va_list args;
	va_start(args, format);
	int n = std::vfprintf(live ? stderr : stdout, format, args);
	va_end(args);
	Waited(since, 0);
	return n;
}

static void Sleep(unsigned long long us) {
	// Live only, which is not on Windows (MinGW may have no std::thread)
#ifndef _WIN32
	std::chrono::steady_clock::time_point since = std::chrono::steady_clock::now();
	struct timespec wait = {(time_t) (us / 1000000), (long) (us % 1000000) * 1000};
	nanosleep(&wait, 0);
	Waited(since, (long long) us);
#endif
}

static void CamAdvance(unsigned long long now);

unsigned long micros() {
	if (live) {
		Sleep(50); // not a whole core for the sketch's waits
		CamAdvance(Now());
		return (unsigned long) Now();
	}
	++now_us; // each call takes a microsecond
	CamAdvance(now_us);
	return (unsigned long) now_us;
}

void delay(unsigned long ms) {
	if (live) Sleep(1000ULL * ms);
	else now_us += 1000ULL * ms;
}

static std::map<int, int> modes;

void pinMode(int pin, int mode) { modes[pin] = mode; }

int digitalRead(int pin) {
	unsigned long long t = Now();
	int idle = modes.count(pin) && modes[pin] == INPUT_PULLUP ? HIGH : LOW;
	for (const Pulses& p : inputs) {
		if (p.pin != pin || t < p.start || p.period == 0) continue;
		unsigned long long k = (t - p.start) / p.period;
		if (k < p.count && t - p.start - k * p.period < p.high) return idle == HIGH ? LOW : HIGH;
	}
	return idle;
}

static void PrintEdge(unsigned long long t, int pin, int value) {
	if (level.count(pin) && level[pin] == value) return;
	level[pin] = value;
	Log("%llu %d %d\n", t, pin, value);
}

static struct Cam {
	bool on;
	std::vector<int> pins;
	unsigned long long t0, period, stop_at, next; // stop_at: the period it stops before (0: none); next: 2m rise, 2m+1 fall
	void (*on_rise)();
	bool in_rise;
	unsigned long long rise_t;
} cam = {false, std::vector<int>(), 0, 0, 0, 0, 0, false, 0};

static void CamAdvance(unsigned long long now) {
	// The timer's edges up to now, in order, each at its own time; the interrupt at each rise
	while (cam.on) {
		unsigned long long m = cam.next / 2;
		bool rise = cam.next % 2 == 0;
		if (rise && cam.stop_at && m >= cam.stop_at) { cam.on = false; break; }
		unsigned long long t = cam.t0 + m * cam.period + (rise ? cam.period / 2 : cam.period);
		if (t > now) break;
		for (int pin : cam.pins) PrintEdge(t, pin, rise ? 1 : 0);
		cam.next++;
		if (rise && cam.on_rise) {
			cam.in_rise = true;
			cam.rise_t = t;
			cam.on_rise();
			cam.in_rise = false;
		}
	}
}

unsigned long SimCamStart(const int* pins, int npins, unsigned long period_us, void (*on_rise)()) {
	cam.pins.assign(pins, pins + npins);
	cam.t0 = Now();
	cam.period = period_us;
	cam.stop_at = 0;
	cam.next = 0;
	cam.on_rise = on_rise;
	cam.on = true;
	return (unsigned long) cam.t0;
}

void SimCamStopAtZero() {
	// At its next zero: the end of the period it is in (from a rise's interrupt, that rise's period)
	if (!cam.on) return;
	unsigned long long t = cam.in_rise ? cam.rise_t : Now();
	unsigned long long m = t < cam.t0 ? 1 : (t - cam.t0) / cam.period + 1;
	if (!cam.stop_at || m < cam.stop_at) cam.stop_at = m;
}

void SimCamHold() {
	CamAdvance(Now());
	cam.on = false;
	for (int pin : cam.pins) PrintEdge(Now(), pin, 0);
}

void SimUsbDetach() { Log("usb %llu detach\n", Now()); }
void SimUsbAttach() { Log("usb %llu attach\n", Now()); }

static std::map<int, std::pair<unsigned, unsigned> > pwm; // pin -> its frequency and bits

bool ledcAttach(uint8_t pin, uint32_t freq, uint8_t resolution) {
	pwm[pin] = std::make_pair((unsigned) freq, (unsigned) resolution);
	return true;
}

bool ledcWrite(uint8_t pin, uint32_t duty) {
	if (!pwm.count(pin)) return false;
	Log("pwm %llu %d %u %u %u\n", Now(), (int) pin, duty, pwm[pin].first,
		pwm[pin].second);
	return true;
}

bool ledcDetach(uint8_t pin) {
	if (!pwm.count(pin)) return false;
	pwm.erase(pin);
	Log("pwm %llu %d -1 0 0\n", Now(), (int) pin);
	return true;
}

static void ReadInputs() {
	const char* text = std::getenv("SIM_INPUT");
	if (!text) return;
	std::string all = text;
	size_t at = 0;
	while (at < all.size()) {
		size_t end = all.find(';', at);
		if (end == std::string::npos) end = all.size();
		Pulses p = {0, 0, 0, 0, 0};
		if (std::sscanf(all.substr(at, end - at).c_str(), "%d:%llu:%llu:%llu:%llu", &p.pin, &p.start, &p.period,
				&p.high, &p.count) == 5) inputs.push_back(p);
		at = end + 1;
	}
}
void noInterrupts() {}
void interrupts() {}

void digitalWrite(int pin, int value) {
	if (level.count(pin) && level[pin] == value) return;
	level[pin] = value;
	Log("%llu %d %d\n", Now(), pin, value);
}

// A PIO state machine running "out pins, n; out x, 32 - n; jmp x-- self" at 125 MHz:
// each entry's levels last x + 3 ticks. Its entries are worked out as they're
// pushed: the pins it will set are printed then, with the time they change, and
// "pio <tick> <levels>" gives that time exactly. It waits, stalled, when its queue
// is empty, as the real one does, which moves everything after it.
static const unsigned long long TICKS_PER_US = 125;
static int pio_first = 0, pio_count = 0;
static unsigned long long pio_next = 0; // the tick the next entry starts
static std::deque<unsigned long long> pio_queue; // when queued entries start
static bool pio_stalled = true; // waiting for its first entry

static void PioAdvance() {
	unsigned long long now = Now() * TICKS_PER_US;
	while (!pio_queue.empty() && pio_queue.front() <= now) pio_queue.pop_front();
	if (pio_next < now) pio_stalled = true;
}

void SimPioInit(int first_pin, int pins) {
	pio_first = first_pin;
	pio_count = pins;
}

void SimPioPush(uint32_t word) {
	PioAdvance();
	unsigned long long now = Now() * TICKS_PER_US;
	if (pio_next < now) pio_next = now;
	Log("pio %llu %u\n", pio_next, word & ((1u << pio_count) - 1));
	for (int i = 0; i < pio_count; i++) {
		int value = (word >> i) & 1, pin = pio_first + i;
		if (level.count(pin) && level[pin] == value) continue;
		level[pin] = value;
		Log("%llu %d %d\n", pio_next / TICKS_PER_US, pin, value);
	}
	pio_queue.push_back(pio_next);
	pio_next += (word >> pio_count) + 3;
}

bool SimPioFull() {
	PioAdvance();
	return pio_queue.size() > 8;
}

bool SimPioStalled() {
	PioAdvance();
	return pio_stalled;
}

void SimPioClearStall() {
	pio_stalled = false;
}

// The transmit buffer (SIM_USB_TX): its size (0: no limit), how long USB takes to empty it, what's in it
static unsigned long long tx_size = 0, tx_drain_us = 1, tx_fill = 0, tx_at = 0;

static void ReadUsbTx() {
	const char* text = std::getenv("SIM_USB_TX");
	if (!text) return;
	std::sscanf(text, "%llu:%llu", &tx_size, &tx_drain_us);
	if (tx_drain_us == 0) tx_drain_us = 1;
}

static void TxDrain() {
	// What USB took since the last look
	unsigned long long now = Now();
	unsigned long long gone = (now - tx_at) * tx_size / tx_drain_us;
	if (gone > 0 || now < tx_at) {
		tx_fill = gone >= tx_fill ? 0 : tx_fill - gone;
		tx_at = now;
	}
}

int SimSerial::availableForWrite() {
	if (live || tx_size == 0 || link != 0) return 4096;
	TxDrain();
	return (int) (tx_size - tx_fill);
}

static void TxWait(size_t bytes) {
	// A print waits until the buffer has room for all of it: the clock runs meanwhile
	if (live || tx_size == 0) return;
	TxDrain();
	while (tx_fill + bytes > tx_size && bytes <= tx_size) {
		now_us++;
		TxDrain();
	}
	tx_fill += bytes > tx_size ? tx_size : bytes;
}

static std::string Escaped(const std::string& text) {
	std::string out;
	for (char c : text) {
		if (c == '\r') out += "\\r";
		else if (c == '\n') out += "\\n";
		else out += c;
	}
	return out;
}

static void Say(int link, const std::string& text) {
	const HostLink& to = links[link];
	if (!to.there) return;
#ifndef _WIN32
	if (live) {
		std::chrono::steady_clock::time_point since = std::chrono::steady_clock::now();
		if (write(to.out, text.data(), text.size()) < 0) std::exit(0);
		Waited(since, 0); // the program on the other end not reading: a real board's USB doesn't wait for it
		Log("%s %llu %s\n", to.said, Now(), Escaped(text).c_str());
		return;
	}
#endif
	if (link == 0) TxWait(text.size());
	std::printf("%s %llu %s\n", to.said, Now(), Escaped(text).c_str());
}

void SimSerial::print(const char* text) { Say(link, text); }
void SimSerial::print(int value) { Say(link, std::to_string(value)); }
void SimSerial::print(unsigned int value) { Say(link, std::to_string(value)); }
void SimSerial::print(long value) { Say(link, std::to_string(value)); }
void SimSerial::print(unsigned long value) { Say(link, std::to_string(value)); }
void SimSerial::print(double value) {
	char text[64];
	std::snprintf(text, sizeof text, "%.2f", value);
	Say(link, text);
}

static void Receive(int link, int wait_ms) {
	// Live: what came on a link (stdin, or the UART's), waiting up to wait_ms for it. Ends at its end.
#ifndef _WIN32
	HostLink& from = links[link];
	struct pollfd in = {from.in, POLLIN, 0};
	std::chrono::steady_clock::time_point since = std::chrono::steady_clock::now();
	int ready = poll(&in, 1, wait_ms);
	Waited(since, 1000LL * wait_ms); // a look included: the computer can hold a process up in any call
	if (ready <= 0) {
		// A look (wait_ms 0) that found nothing: a short sleep. A sketch waiting for a command looks again and
		// again, and without it every idle simulated board kept a whole core busy on Linux (18% of one on a Mac),
		// on a CI runner already short of them. With it: 1%. Once a turn: USB's look, not the UART's too
		if (wait_ms == 0 && link == 0) Sleep(50);
		return;
	}
	char data[256];
	ssize_t n = read(from.in, data, sizeof data);
	if (n <= 0) std::exit(0);
	Release();
	std::string text(data, (size_t) n);
	Log("%s %llu %s\n", from.received, Now(), Escaped(text).c_str());
	from.input += text;
#else
	std::exit(2);
#endif
}

static std::string WithErrors(const std::string& text) {
	// The UART's: each "~XX" the byte it stands for, and its framing error raised as it arrives (the hardware's bit
	// is set then too, before the sketch reads the byte)
	std::string out;
	for (size_t i = 0; i < text.size(); i++) {
		if (text[i] == '~' && i + 2 < text.size()) {
			out += (char) std::strtol(text.substr(i + 1, 2).c_str(), 0, 16);
			uart_error = true;
			i += 2;
		}
		else out += text[i];
	}
	return out;
}

bool SimUartError() {
	bool had = uart_error;
	uart_error = false;
	return had;
}

int SimSerial::available() {
	HostLink& from = links[link];
	if (!from.there) return 0;
	if (live) Receive(link, 0); // a look, not a wait: the sketch's loop runs on (micros() paces it)
	while (!from.later.empty() && from.later.front().first <= now_us) {
		from.input += link == 1 ? WithErrors(from.later.front().second) : from.later.front().second;
		from.later.erase(from.later.begin());
	}
	return (int) (from.input.size() - from.pos);
}

int SimSerial::read() {
	if (available() <= 0) return -1;
	return (unsigned char) links[link].input[links[link].pos++];
}

static int TimedPeek() {
	// Stream::timedPeek: the next character, waiting up to the 1 s default
	// timeout for it; -1 if none came. USB's only: no sketch parses numbers from the UART
	HostLink& from = links[0];
	unsigned long long deadline = Now() + 1000000;
	while (true) {
		Serial.available();
		if (from.pos < from.input.size()) return (unsigned char) from.input[from.pos];
		if (live) {
			unsigned long long now = Now();
			if (now >= deadline) return -1;
			Receive(0, (int) ((deadline - now + 999) / 1000));
		}
		else if (from.later.empty() || from.later.front().first > deadline) {
			now_us = deadline;
			return -1;
		}
		else now_us = from.later.front().first;
	}
}

static bool Numeric(int c) {
	return std::isdigit(c) || c == '-' || c == '.';
}

float SimSerial::parseFloat() {
	// Like Stream::parseFloat: skip to a number and read it, waiting up to the
	// timeout for each character, so a number at the end of what came is read
	// only once the timeout is up. Nothing there: 0, after the timeout.
	int c;
	while ((c = TimedPeek()) >= 0 && !Numeric(c)) links[0].pos++;
	if (c < 0) return 0;
	std::string number;
	while ((c = TimedPeek()) >= 0 && Numeric(c)) {
		number += (char) c;
		links[0].pos++;
	}
	return std::strtof(number.c_str(), 0);
}

long SimSerial::parseInt() {
	// Like Stream::parseInt: skip to a digit or '-', then read the digits, with the timeout as parseFloat
	int c;
	while ((c = TimedPeek()) >= 0 && !std::isdigit(c) && c != '-') links[0].pos++;
	if (c < 0) return 0;
	std::string number;
	while ((c = TimedPeek()) >= 0 && (std::isdigit(c) || (c == '-' && number.empty()))) {
		number += (char) c;
		links[0].pos++;
	}
	return std::strtol(number.c_str(), 0, 10);
}

int SimSerial::peek() {
	// The next character without taking it, or -1: no waiting
	if (available() <= 0) return -1;
	return (unsigned char) links[link].input[links[link].pos];
}

static std::string Command(const std::string& arg) {
	if (arg.empty() || arg[0] != '@') return arg;
	std::string path = arg.substr(1, arg.find_first_of("\r\n") - 1), text;
	FILE* f = std::fopen(path.c_str(), "rb");
	if (!f) std::exit(3);
	char data[4096];
	size_t n;
	while ((n = std::fread(data, 1, sizeof data, f)) > 0) text.append(data, n);
	std::fclose(f);
	return text;
}

int main(int argc, char** argv) {
	ReadInputs();
	ReadUsbTx();
	if (argc == 2 && std::strcmp(argv[1], "live") == 0) {
		live = true;
		host_clock = std::getenv("SIM_CLOCK") && std::strcmp(std::getenv("SIM_CLOCK"), "host") == 0;
		started = std::chrono::steady_clock::now();
#ifndef _WIN32
		signal(SIGUSR1, OnHold);
		if (const char* fd = std::getenv("SIM_UART_FD")) {
			links[1].there = true;
			links[1].in = links[1].out = std::atoi(fd);
		}
#endif
		setup();
		while (true) loop();
	}
	if (argc < 3) return 2;
	if (std::getenv("SIM_START_US")) now_us = std::strtoull(std::getenv("SIM_START_US"), 0, 10);
	unsigned long long end = std::strtoull(argv[1], 0, 10);
	links[1].there = std::getenv("SIM_UART") != 0;
	links[0].input = Command(argv[2]);
	for (int i = 3; i < argc; i++) {
		std::string arg = argv[i];
		size_t colon = arg.find(':');
		int to = colon != std::string::npos && colon > 0 && arg[colon - 1] == 'u' ? 1 : 0;
		links[to].later.push_back(std::make_pair(std::strtoull(arg.substr(0, colon).c_str(), 0, 10), Command(arg.substr(colon + 1))));
	}
	setup();
	while (now_us < end) {
		loop();
		now_us++; // a real clock runs whether or not the sketch reads it
	}
	CamAdvance(end);
	return 0;
}
