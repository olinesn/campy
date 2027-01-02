# Triggering and synchronization

Triggering cameras together from an Arduino or Teensy (or an external trigger), putting every camera on the trigger's timeline after recording (`campy-align`), sending a sync line to another recorder and putting its clock on the trigger's (`syncPin`, `campy-syncmatch`), and checking that triggered cameras expose at the same moment (`campy-synctest`).

## Camera Triggering
Campy's trigger module supports Python integration with Arduino and Teensy microcontrollers:
1. Download Arduino IDE (https://www.arduino.cc/en/software). If using Teensy, install Teensyduino (https://www.pjrc.com/teensy/teensyduino.html).
3. Connect your microcontroller via USB and note the serial port number (e.g., "COM3" in Windows Device Manager or "/dev/ttyACM0" on Linux).
4. Connect the camera GPIO wires to the microcontroller digital outputs. Note the digital pin numbers (e.g., DO1, DO2, etc.) for each camera. For best results, securely solder the pins. Be careful to use the correct voltage recommended by the camera manufacturer.
5. In your campy config.yaml, configure:
```
startArduino: True
cameraTrigger: "Line0" # or "Line3", whichever color wire you used, but be consistent!
digitalPins: [<pin IDs>] # e.g., [0,1,2], or 2 for one pin
serialPort: "<port>" # e.g., "COM3" or "/dev/ttyACM0"
triggerController: "arduino"
```
4. Open and upload the "trigger.ino" file (in campy/trigger folder) to your board. Make sure the baudrate is set to 115200, and the serial monitor is closed while using pyserial connection.
5. Campy can now communicate with the microcontroller to synchronously trigger the cameras once acquisition has initialized: it opens every camera first, and starts the trigger when all of them are grabbing (it prints "All N cameras are ready."), so every camera's first frame is the trigger's first pulse. A camera that is not grabbing within `readyTimeoutSec` (default 30 s) is named, and the trigger starts for the others; with [`requireAllCameras: True`](acquire.md#when-a-camera-isnt-ready-requireallcameras), the trigger doesn't start and there is no recording.

Every run, before any camera starts, campy checks that the Arduino answers: it opens `serialPort`, sends the stop command (frame rate -1, test LED off) and waits for trigger.ino's reply (`Frame rate set to: 0.00 fps.`; 51 ms after the command on the EVO-X2's Arduino Nano ESP32). An Arduino that is still busy with a command from a run that stopped a moment ago throws the check's away unanswered, so campy sends it again every second, for up to 8 s. If the port does not open, or the Arduino does not answer, campy stops there, before any camera opens, and exits with code 1:
```
The trigger Arduino on /dev/ttyACM0 did not answer (no reply to the stop command 3,0,1,2,-1,-1,0 within 8 s). Unplug its USB cable and plug it back in (or power-cycle it), then run campy again.
```
A dead or hung Arduino used to leave the cameras waiting for triggers that never came. Ctrl-C during the check stops campy at once, also with code 1 (`Stopped (Ctrl-C) while checking the trigger Arduino on /dev/ttyACM0, before any camera started: nothing was recorded.`). The answer replaces the 3 s campy used to wait blindly after opening the port.

**How soon the trigger starts** depends on the sketch on the board (pull request 543). campy marks each command it sends, with a `!` first and a line end last.
- **The current `trigger.ino`** reads a marked command up to its line end and acts on it at once. It says `Starts at once.` after its answer to the check, so campy sends the start as soon as the last camera is grabbing, and the first pulse comes half a frame period later. With emulated cameras and the simulated board, a 10 s recording took 15.9 s from start to end, against 22.2 s with upstream's sketch.
- **Any other sketch** (an older campy's, upstream's) reads a marked command as it always read a command: its number reader skips the `!`, and the line end ends the last number. It reads a command until a second has passed with nothing more, then waits 4 s, then throws away whatever came meanwhile. The sketch older campys flashed (`campy_v03`'s, still on some rigs' Arduinos) waits 6 s there, and takes about 7 s in all after its answer. These sketches never say `Starts at once.`, so campy sends the start command no sooner than 8 s after the check's answer: if the cameras are grabbing sooner, it waits the rest. A run's trigger therefore starts about 8 s after `campy-acquire` opens the port, or when the last camera is grabbing, whichever is later. The first pulse comes about 5 s after that (7 s with the older sketch).
- **An unmarked command** (upstream campy's, or one typed into the Serial Monitor) gets the full wait from the current `trigger.ino` too: upstream campy sends its start before it opens the cameras, and those 4 s are what give them time to start.

Upload the current `trigger.ino` to the trigger Arduino to start faster. **Tried on the Dell Pro Tower Plus** (Intel Core Ultra 9 285; 29 November 2026: its 8 FLIR Blackfly S cameras triggered at 60 fps by an Arduino Nano ESP32, 20 s recordings with `campy-session run`, AV1 on Intel Quick Sync):
- **The sketch before this one, this campy:** the start went out 5.9 s after every camera was ready (8 s after the check's answer), and the first frame came 5.02 s after it. 42.2 s from `campy-session run` to its end.
- **This sketch, this campy** (three recordings): the start went out within 3 ms of every camera being ready, and the first frame came 18 ms after it. 30.7–31.1 s in all: about 11 s less.
- **This sketch, the campy before this one** (unmarked commands): as before, the first frame 5.02 s after the start, 41.8 s in all.
- Every recording: all 8 cameras 1,200 frames, each from the trigger's first pulse, no pulse without a frame (`campy-align`).

The simulated board also runs the sketch as plain C++ (`tests/test_trigger_sketch.py`), and CI compiles it for the Uno, the Uno R4 Minima, the Nano ESP32 and a Teensy.

Until pull request 284, campy sent the start 5.5 s after the answer. That worked with its own sketch, but the older sketch threw the start away, so no camera ever got a frame: the cameras sat ready, and after 10 s the recording watch said "No camera has had a frame". That is what happened on the Dell Pro Tower Plus's 8-camera box on 5 November 2026, with the Arduino still running `campy_v03`'s sketch. `tests/test_trigger_sketch.py` now runs a copy of that sketch on its simulated clock and checks that the start reaches it. Checked on the same rig with this change, the same evening:
- 8 cameras, 2 minutes at 60 fps, the Arduino still on `campy_v03`'s sketch;
- 7,200 frames on every camera, none dropped or missed, and every camera from the trigger's first pulse (campy-align). There is no check without `startArduino: True` and `triggerController: "arduino"` (external triggers, below).

**Upstream campy** ([ksseverson57/campy](https://github.com/ksseverson57/campy)) and this one work with each other's trigger sketch, in both directions. Upstream's `trigger.ino` is this one before the test LED, with the settling delay at 4 s.
- **Upstream campy with this `trigger.ino`:** upstream sends the pin count, the pins and the frame rate, unmarked, and stops with frame rate −1. This sketch then triggers the same pins at the same rate, from the same moment as upstream's own sketch (5.5 s after the command at power-up, at 25 fps), and stops at once. The test LED and the sync output stay off. Until pull request 443 the first pulse came 2 s later, because the sketch waited for the test LED's two numbers.
- **This campy with upstream's `trigger.ino`:** campy's check is answered, and the trigger starts and stops, at the same moments as for unmarked commands. That sketch has no test LED and no sync output. It throws their settings away and never says `Test LED off.`, `Sync output off.` or `Starts at once.` after its answer to the check, so campy says so at the start, records no `sync.json`, doesn't claim a blinking LED, and waits the 8 s. Upload this `trigger.ino` to have them.

`tests/test_trigger_sketch.py` runs upstream's sketch on its simulated clock and checks both directions.

Alternatively, to configure campy for external triggering:
Start campy before triggering. Campy will wait for external triggers to initialize; start them once it prints "All N cameras are ready.", and every camera's first frame is the first trigger. To stop the recording, either configure a set recording time in campy or stop triggers before manually exiting campy (see [Stop Recording](acquire.md#stop-recording)). 
```
startArduino: False
cameraTrigger: "Line0" # or "Line3"
```

## One trigger board per rig

A rig's cameras get their pulses from one board: campy's Arduino, the ChronicRecord Pico, or an operant box's board (one Arduino Nano ESP32 for the cameras and the box, below). The rig profile says which, with `triggerController`, and every config that extends it follows:

```yaml
# ~/.campy/configs/chronicrecord.yaml
triggerController: "pico"   # the Pico pulses Line3; campy starts no Arduino
startArduino: False
cameraTrigger: "Line3"
```

campy refuses a config that would use the other board, before any camera opens (campy-acquire, `campy-config check`, and the panel's list of experiments):
- a config that names the other board in `triggerController` (it may still say `None`, for no trigger: free-running cameras);
- `startArduino: True` on a rig whose profile says `pico`;
- a `pico:` section (campy-session's Pico) with `startArduino: True`, or on a rig whose profile says `arduino`: both boards would pulse the cameras;
- `startArduino: True`, or a `pico:` section, on a rig whose profile says `box`.

A profile without `triggerController` works as before: a Pico config only needs `startArduino: False`, and `pico:` with `startArduino: True` is the one thing refused.

**The panel's checks list** has a **Trigger** line before Start. With the Arduino, campy's `serialPort` must be one of the computer's serial ports. Otherwise the line is red, names the ports there are, and the start is stopped, rather than campy-acquire stopping 2 s into the recording. With the Pico (`triggerController: pico`), the config needs a `pico:` section to start the Pico's pulses. Without one the cameras would wait for pulses nobody makes, so the start is stopped. A camera-only session is enough (`pico: {set: {CAMERA_ONLY: 60, CAMERA_FPS: 10}}`, the length and `frameRate` of the recording; [camera-only sessions](../chronicrecord/README.md#camera-only-sessions)).

With an operant box's board (`triggerController: box`), the config needs a `box:` section, and `box.required` stays true: there is no recording without the board that pulses the cameras. Without a `box:` section, the panel stops the start.

**One board for the cameras and the box** (`triggerController: box`, [the design](design/single-board-box.md)). The operant box's Arduino Nano ESP32 makes the camera pulses itself, on a hardware timer, and `campy-box` runs it ([Operant boxes](operant-boxes.md)):

```yaml
# a rig profile
triggerController: "box"
startArduino: False
cameraTrigger: "Line3"
digitalPins: [12, 13]       # the cameras' pins on the box's board
syncPin: 9                  # optional: the sync output for other recorders
box:
  task: tasks/two-port-reward.yaml
  port: COM7
```

- campy-acquire opens no trigger port: the cameras wait for pulses, as with the Pico.
- `campy-session` gives `campy-box` the trigger's settings: `frameRate` (the period `trigger.ino` would use, in whole µs), `recTimeInSec × frameRate` pulses, `digitalPins`, and the sync output (`syncPin`, `syncSeed`, `syncPulseMs`, `syncGapMs`).
- `campy-box` starts the pulses once campy-acquire has stopped waiting for the cameras (the recording's `session.json`), with the cameras that are ready, as campy-acquire starts its own trigger: at once when every camera is, else after `readyTimeoutSec`, with a critical alert naming the cameras that aren't. `requireAllCameras: True` starts them only with every camera, and otherwise ends the recording ([When a camera isn't ready](acquire.md#when-a-camera-isnt-ready-requireallcameras)). They keep `trigger.ino`'s timing: frame k (from 0) rises at k·P + P/2 after time 0.
- It writes `sync.json` into the recording's folder. `campy-syncmatch` reads it as `trigger.ino`'s, with no holds, since the camera edges come from the timer.
- `campy-align` starts every camera that was waiting for the first pulse at trigger 1, as with `startArduino: True`: `campy-box` lists them in `box/campy-box.cameras.json` (`ready_before_pulses`), and `campy-align` reads that list when `trigger.json` says campy started no trigger (`startedBy: external`). A box recording from an earlier `campy-box`, without the list, is aligned from the cameras' arrival times, as for the Pico.
- The period is at most 65,535 µs (16 fps or more), and at most 4 cameras' pins.
- On a real board (14 November 2026, the EVO-X2's Nano ESP32 with three FLIR Blackfly S cameras): every frame at 60 and 100 fps, as steady as `trigger.ino` or steadier, and the camera pulses unchanged with the box busy ([results](operant-boxes.md#what-has-been-tested)).

Why: on 10 November 2026 every calibration from the ChronicRecord panel on the Dell Pro Max Slim FCS1250 stopped 2 s in. The Pico had pulsed the rig's cameras since 5 November, and the bout sessions' configs said so. But the rig profile, which the calibration, look and live-tracking configs extend, still started the Arduino on COM9, which had not been plugged in since 2 November.

## A sync output for other recorders

An ephys, photometry or other recording system has a clock of its own. To put its samples and the camera frames on one timeline, campy's trigger board can send it a **sync line**: 10 ms pulses with random gaps of 200 to 1000 ms, made from the same clock as the camera triggers. Each gap is a whole number of milliseconds, one of 801 values, so any four gaps in a row (about 2.4 s of pulses) say where in the recording they are. A recorder that started late, missed a stretch or dropped pulses still lines up. It is the same pulse train as the ChronicRecord Pico's (pull request 419), now from `trigger.ino` on any board.

Turn it on in the config, wire the pin to one of the recorder's inputs (and the grounds together), and upload the current `trigger.ino`:

```yaml
syncPin: 7            # the board's pin; None (the default): off
syncSeed: None        # None: a new random seed for each recording
syncPulseMs: 10       # how long each pulse is high
syncGapMs: [200, 1000] # shortest and longest gap
```

The pin must be the sync output's own (not one of `digitalPins`, nor `blinkPin`): campy checks this before it starts. Mind the voltages: the Nano ESP32 and Teensy 4.x put out 3.3 V, an Uno 5 V. campy sends the settings after the test LED's. An older sketch, or upstream campy's, has no sync output: campy hears that from its answer to the check, says so, and records no `sync.json`. The sketch says `Sync output on pin 7, seed ..., 10000 us pulses, gaps 200 to 1000 ms.`, or `Sync output off: <why>` when it can't (`pin triggers a camera`, `frame rate too high for this board`, `pulse too short, or too long for the gaps`).

Each recording keeps the settings in **`sync.json`**, next to `trigger.json` (which also gets `syncPin`, `syncSeed` and `syncFile`): the seed, pulse length and gaps, and the frame period. That is all it takes to work out every pulse. Time 0 is the start of the trigger's first frame period: pulse *k* (from 0) rises at the sum of gaps 1 to *k* + 1, and frame *k*'s trigger rises at *k* × period + period / 2. Gap *j* is 1000 × (shortest + SplitMix64(seed, *j*) mod (longest − shortest + 1)) µs: `campy/syncmatch.py` and the sketch compute it the same way.

**The frame-period rule.** Every trigger board campy drives today uses one whole-microsecond period, ⌊10⁶ / fps⌋ µs: "60 fps" is 16,666 µs (59.9976 fps), so its frames run 40 µs a second ahead of true 60 fps. That is campy's **floor** rule, and every recording so far was made by it. Rigs steered to the lab's shared clock ("lab time", TAI served over PTP) will use the **exact** rule instead: frame *k* is planned at ⌊*k* × 10⁹ / fps⌋ ns from frame 0 (fps a whole number, or a ratio such as 60000/1001), worked out from *k* each time, and the board puts it at that rounded down to its 1 µs tick. At 60 fps its periods then run 16,666 and 16,667 µs, and frame 60 comes exactly one second after frame 0. The trigger record says which rule it was made by (`campy/syncmatch.py`, `FrameRule`):

- no `period_rule`: the floor rule, with `frame_period_us` (`sync.json`) or `period_us` (`campy-box`'s `cameras.json`); every recording until now reads exactly as before;
- `period_rule: "exact"`, with `fps_num`, `fps_den`, `frame0_ns` (frame 0's planned rise from time 0) and `tick_ns` (the board's tick), each a whole number (`60` or `60.0`; a record where one reads `59.94`, `true` or `null` is refused, not cut to a whole number). It has no `frame_period_us`, so an older campy refuses its frame times instead of reading them by the floor rule.

`campy-syncmatch` (its holds and `--frames`) and `campy-align` read the rule. With the exact rule, `campy-align` adds each trigger's sub-µs offset from evenly spaced triggers to its `t_s`, and names the rule in `alignment.json` (`trigger_period_rule`). No board sketch makes the exact rule yet, so nothing campy records uses it today.

### Keeping the camera edges where they were

`trigger.ino` makes every edge in one loop that waits on the board's microsecond clock. A sync edge written just before a camera edge would delay that camera edge by the time the write takes (a few µs on an Uno). So a sync edge due within 50 µs before a camera edge, or at the same moment, waits until 10 µs after it. The rule is deterministic, so `campy-syncmatch` works out the moved edges exactly. How many edges move depends on the frame rate, because whole-millisecond gaps often line up with a whole-millisecond frame period. Over a day of pulses: 20% at 100 and 200 fps (every edge that falls on a camera edge), 5% at 25 fps, 3% at 333 fps, under 1% at 30 and 60 fps. Each moves by 10 to 60 µs, which the matcher allows for. The sketch works out the next sync edge (64-bit arithmetic, slow on an 8-bit board) only while the next camera edge is more than 200 µs away, or 1500 µs on an AVR board such as the Uno. That caps the frame rate with a sync output at about 1,900 fps on 32-bit boards, and 320 fps on an Uno or Mega.

In the tests' simulated board (`tests/test_trigger_sketch.py`), the camera edges came at exactly the same microsecond with and without the sync output, at 25, 100 and 333 fps (2,700 to 36,000 edges each). Every sync edge came 0 to 2 µs after the time the matcher works out for it, across the 32-bit wrap of `micros()` too. On a real board, the cameras saw no difference either. The test (13 November 2026) used the Arduino Nano ESP32 that triggers a test rig's three FLIR Blackfly S cameras, with the sync output on a pin wired to nothing. It made four 60 s recordings, at 60 and 100 fps, each with the sync output off and on. The cameras' own timestamps measured the time between frames, so the figures include the cameras' own jitter:

| | 60 fps, off | 60 fps, on | 100 fps, off | 100 fps, on |
|---|---|---|---|---|
| Frames per camera (none missed) | 3,600 | 3,600 | 6,000 | 6,000 |
| Time between frames: standard deviation | 1.00–1.05 µs | 1.00–1.01 µs | 0.53–0.57 µs | 0.54–0.59 µs |
| 99th percentile of the deviation | 4.4–4.6 µs | 3.8–4.4 µs | 1.32–1.42 µs | 1.36–1.46 µs |
| Largest deviation | 8.2–9.0 µs | 8.6–8.9 µs | 1.6–1.7 µs | 1.8–2.4 µs |

The ranges are over the three cameras. At 100 fps, where one sync edge in five is held back from a camera edge, the largest single deviation was 0.2 to 0.7 µs larger with the sync output. Whether that is the sync output or chance would take longer runs; the spread and the 99th percentile didn't change. The sketch answered campy as in the simulator: sync on, off with campy's stop command, and refused on the camera's pin. The pulses on the sync pin weren't recorded, since nothing was wired to it. On an Uno, whose loop is slower, a camera edge may come 1 to 2 µs later than without the sync output; that is not measured.

### Which board: the clock

What decides how well the recorder's clock can be put on the board's is the clock behind the board's main chip:

| Clock | Boards | How far off nominal | Its sync line |
|---|---|---|---|
| Crystal | Teensy 3.2 and 4.x, Nano ESP32, Pico and Pico 2 (and the Nano RP2040 Connect), Leonardo and Micro, Due, Zero and the MKR boards, Nano 33 IoT, Giga R1 | tens of ppm, and drifts a few ppm with temperature. The test rig's Nano ESP32 was 22 to 30 ppm off against its three cameras' clocks, which differ by 8 ppm among themselves | matched at any rate the search covers; one line when it fits, else 30 s lines |
| Ceramic resonator | Uno R3 and the classic Nano (ATmega328P; the shiny 16 MHz crystal on an Uno drives its USB chip, not the 328P); the Mega 2560's part varies, so measure yours | about 0.5%, and more with temperature | matched the same way; its rate wanders more, so expect the 30 s lines |
| Internal oscillator | Uno R4 Minima (about 1% off on one rig), Nano Every and Uno WiFi Rev2 (ATmega4809, factory-calibrated to about 2%) | 1 to 3% | matched the same way, within the search's 3% |

A resonator or internal-oscillator board also triggers the cameras at the wrong rate: a "100 fps" Uno R4 Minima runs at about 99 or 101 fps. `campy-syncmatch` doesn't mind, but anything that assumes the nominal rate does, and `campy-align` can't tell such a board from cameras that were all a little slow: it marks them `unconfirmed` ([below](#which-cameras-kept-to-the-trigger)). So use a board with a crystal: the Nano ESP32 in [the hardware list](hardware.md), or a Teensy. How far an edge moves in the loop matters little here: a recorder sampling at 30 kHz only sees 33 µs steps.

### Matching the recorder's pulses: `campy-syncmatch`

Export the sync line's rises from the recorder (and its falls, if you can), then:

```bash
campy-syncmatch edges.csv --sync <recording>/sync.json [--sample-rate 30000] [--frames 72000]
```

The edges file is a `.npy` array or a `.csv`/`.txt` file: one pulse per row, its rise time and optionally its fall time, with an optional header line. The times are in seconds, or sample numbers with `--sample-rate`.

It can also be a `.wav` file that carries the sync line in one bit of its samples. An Avisoft UltraSoundGate (such as the 416H) keeps each channel's digital input (DIN) in bit 0 of its 16-bit samples, to the sample. So wire the sync pin to DIN 1, and campy-syncmatch reads the rises and falls from the audio file itself, at the file's own sample rate:

```bash
campy-syncmatch <recording>/audio/ch1/<file>.wav --sync <recording>/sync.json --frames 3600
```

`--wav-channel` (1 by default) picks the channel and `--wav-bit` (0 by default) the bit. An unwired DIN reads 1 throughout, and campy-syncmatch says so. A pulse cut by the file's start or end is left out. The audio itself loses only that one bit. RECORDER USGH keeps the digital inputs in 16-bit recordings only, not in 8-bit ones. The ChronicRecord Pico's `sync_*.json` works as `--sync` too (it has no frame period, so no edge is held back).

It can also read an Open Ephys recording (the GUI's binary format): give it the Record Node folder, any folder inside it, or its `structure.oebin`, and it reads the sync line from the TTL events the Record Node saved. Wire the sync pin to a digital input of the acquisition board or I/O board, and name that line with `--oe-line` (1 by default, counted from 1 as the GUI shows them):

```bash
campy-syncmatch "<Record Node folder>" --sync <recording>/sync.json --oe-line 1 --frames 3600
```

It turns each event's sample number into seconds at that stream's own sample rate (from `structure.oebin`), so the fit gives the board's pulses on the probe's sample clock. When the folder holds more than one recording or more than one stream with TTL events, it lists them and asks for one: point it at the `recordingN` folder, and pick the stream with `--oe-stream`. It reads the GUI 0.6 layout (`states.npy` and `sample_numbers.npy`) and the older 0.5 one (`channel_states.npy` and `timestamps.npy`). A line that never went high is refused, with the lines that did. The output goes into the folder given (the one holding `structure.oebin`, if that is what you gave) as `openephys_ttl<line>_syncmatch.csv` and `.json`, unless `--out` says otherwise. When more than one stream has TTL events, the stream's name is added (`openephys_ttl<line>_<stream>_syncmatch.csv`), so that matching a second probe doesn't replace the first one's results. The `.json` says which stream and line it is of.

What it does:
- works out every planned edge from the seed, with the held ones where the sketch put them;
- finds the board's clock rate first. It reads every stretch of four gaps (more when `syncGapMs` is narrower than the default 200 to 1000 ms: six at 200 to 300 ms, as four of those turn up in hours of plan by chance) at each rate within `--max-rate-error` of nominal (3% by default, in steps of 0.01%), and keeps the rate at which the most stretches name a place in the plan. A gap must read within 0.3 ms of a whole millisecond. At a fixed nominal rate, a clock more than about 300 ppm off would fail that check, so resonator and internal-oscillator boards could not be matched at all;
- plans the train as far as the recorder's pulses go. A recorder can start at any time up to 14 days after the trigger (7 when `syncGapMs` goes down to 100 ms), so each file of a long recording that the recorder split is matched on its own, whole. Until 1 January 2027 the plan ended 6 hours past the file's own length: a file from later on was matched for its first minutes only, or not at all. `--until-s` still sets the plan's end by hand, for a recorder that started later than that;
- fits recorder time = *a* + *b* × board time through every matched pulse. That is one line if it fits to `--line-us` (100 µs); otherwise one line per 30 s of board time (`--segment-s`), which follows a clock whose rate wanders with temperature. On made-up pulses whose rate swung by 100 ppm over an hour, one line was off by tens of ms, and the 30 s lines by under 35 µs, at 30 kHz sampling;
- reports where board time 0 falls on the recorder's clock, the rate in ppm, the residuals, and every pulse missing from the recorder or extra on it. A pulse of the wrong width, when falls are given, is reported as extra too.

**A sync edge's rounding.** A `.wav` or an Open Ephys recording reads its sync input once per sample, so it shows each edge at the next sample: the edge itself fell somewhere in the sample period before, half a sample earlier on average. campy-syncmatch takes that half sample off its fit, and so off the frame times: 2 µs at 250 kHz (the 416H's usual rate), 17 µs at 30 kHz (Open Ephys), 20 µs at 25 kHz. The pulses' own times stay as recorded. The `.json` says what was taken off (`edge_rounding_us`) and why (`edge_rounding_from`), and a pulse's recorded time less `edge_rounding_us` is what its residual compares with the fit. `campy-labsync` takes off the same. Edges given in seconds, or as sample numbers with `--sample-rate`, are taken as given, since campy can't tell first samples from times already corrected.

What says that these inputs are read once per sample:

- **Avisoft 416H:** in a 20-minute recording at 250 kHz (December 2026), fitted in 30 s pieces, the 2,013 pulses lay 1.2 µs rms from the fit. Rounding to a 4 µs sample alone gives 1.15 µs. Two others of the same length, fitted the same way, agree. In one, all pulses lay 1.2 µs rms from the fit. The other was a test in which RECORDER closed its file every 0.1 s, and it logged nine dropouts: the 1,368 pulses more than a minute from any of them lay 1.2 µs rms from the fit too, while pulses nearer to one lay up to 622 µs from it, since the audio's clock jumps at a dropout ([below](#audio-with-every-recording-avisoft-recorder-from-campy-session)).
- **Open Ephys:** the acquisition board's gateware ([open-ephys/rhythm](https://github.com/open-ephys/rhythm), `main.v`) copies its TTL inputs once per sample, with no filter before that in the file. The newer boards' gateware wasn't read.

**The data's own delay is another matter, and isn't measured.** The sound or voltage in a file has come through a converter and its filters, which can be slower than the sync input beside it. The frame times go by the sync input, so they don't include that. campy takes nothing off for it and says so: `data_delay_us` is `null` in the `.json`, never 0. The residuals can't show it, since it moves every edge by the same amount. Measuring it takes the sync line on an analog input and on the sync input of the same recorder at once. Its direction, for when it is known: if the audio path is slower than the sync input by *D*, a sound sits *D* **later** in the file than the frame time of the moment it was made. The sound made at a frame's trigger is then at that frame's time **plus** *D*.

It writes `<edges>_syncmatch.csv` (one row per pulse: recorder time, pulse number, board time, residual, or why it is missing or extra; the recorder time is as recorded, and for a missing pulse where the recorder would have shown it) and `<edges>_syncmatch.json` (the fit and the counts). With `--frames N`, it also writes `<edges>_frames.csv`: frame *k*'s trigger on the recorder's clock, for the first *N* frames. A camera that missed triggers, or a trigger that paused, still needs `campy-align`'s trigger numbers to say which trigger each saved frame came from.

Tested on made-up pulses (`tests/test_syncmatch.py`): crystal-like (3 and 40 ppm), resonator-like (0.5%) and internal-oscillator-like (1% and 2.5%) clocks, sampled at 25 or 30 kHz, with 1 to 2% of pulses lost, stray pulses added, and the recorder starting late. Every pulse was matched, with residuals within about half a sample (under 20 µs at 30 kHz). The test also runs the simulated sketch's own sync edges through a recorder clock running 0.4% fast, and checks every frame's trigger time to within 30 µs. The `.wav` input is tested on made-up 16-bit files with the sync line in one channel's bit 0, read whole and in small pieces. Each edge in them shows at the first sample on its new level. At 25 kHz, the frame times come out within 4 µs of the truth on average, and would be 20 µs late without the half sample taken off. On a made-up Open Ephys recording at 30 kHz, they come out within 3 µs, and would be 17 µs late. These recordings are made to behave as an ideal sampled input does, so they check the arithmetic. On three real recordings of the 416H, of about 20 minutes and 72,000 frames each, the half sample moved every frame time by exactly 2.000 µs, and changed no match and no recorded pulse time (27 December 2026).

**On real hardware** (10 December 2026, a Dell Pro Tower Plus with Windows 11): the trigger Arduino (a Nano ESP32) drove 8 FLIR Blackfly S cameras at 60 fps for 60 s, with `syncPin: 7` wired to DIN 1 of an Avisoft UltraSoundGate 416H recording one channel at 250 kHz through RECORDER USGH 4.4.2.36. Results:
- every camera saved 3,600 frames;
- the WAV's bit 0 held 101 pulses, 9.972 to 10.012 ms wide (one sample is 4 µs);
- all 101 matched the board's plan, none missing or extra, on one line, with residuals of 2.5 µs at most and 1.3 µs rms;
- the 416H's clock ran 85.9 ppm fast against the board's, 0.31 s an hour, so a long recording needs the fit, not the nominal sample rate.

Not yet checked on real hardware: other recorders, hour-long sessions, and a recorder whose file is split into several.

### Audio with every recording: Avisoft RECORDER from campy-session

With an `avisoft:` section in the config, campy-session (the panel, or `campy-session run`) records an UltraSoundGate's audio with the cameras, into the recording's own `audio` folder, and afterwards puts every frame on the audio's clock:

```yaml
syncPin: 7                # the trigger board's sync line, wired to the UltraSoundGate's DIN 1
avisoft:
  config: C:\campy_data\configs\lab416.ini   # RECORDER's configuration, or the name of one in its own folder
  ring: true              # its ring buffer on, so campy-live-view can show the audio as it records (below)
```

1. **Before the cameras start** (after SpikeGLX, if there is one): RECORDER USGH must not be open already, since an open RECORDER holds the UltraSoundGate. campy copies the configuration into RECORDER's configurations folder (as `campy<name>.ini`, letters and digits only) and into `audio\`. Then it starts `rec_usgh.exe /CFG=campy<name>.ini /DIR=<recording>\audio /AUT`, which records at once, into `audio\ch1\`, `audio\ch2\`, and so on. Once RECORDER records, campy minimizes its window to the taskbar (`window: minimized`, the default), out of the way of the panel and the view, and leaves its dialogs where they are. RECORDER is started shown as usual and minimized only then. On the Dell Pro Tower Plus with its 416H (18 December 2026, RECORDER USGH 4.4.2.36, `ring: true`, no cameras), RECORDER started minimized never began monitoring, in 2 of 2 starts. Started as usual, it began monitoring in 9 of 9 starts and recorded in 7, 1.3–1.4 s in. The other two had the 416H's occasional USB trouble, though the configuration's name had no underscore: a "USB Interface Error" dialog and then a crash, and a hang after it began monitoring. Either way no recording starts and campy closes RECORDER (step 2), killing it if it doesn't close within 5 s; the next start recorded, both times. Minimized once it recorded, it recorded on in 4 of 4 starts, with no dropouts, and closed when asked. Leave RECORDER open while the recording runs: closing it ends the audio (step 3). `window: normal` leaves its window as RECORDER opens it. A configuration whose name has an underscore is refused. On a Dell Pro Tower Plus with a 416H and RECORDER USGH 4.4.2.36 (10 December 2026), `campy_cam416.ini` failed 3 of 3 starts (a "USB Interface Error" dialog, a hang, a crash) and `cam_416.ini` 1 of 1 (a crash). The same file named `cam416.ini`, `campy416.ini` or `campycam416.ini` recorded at every start, in between those failures, with no replug. On the same PC on 21 December 2026, though, a copy of `twomics.ini` named `campy_twomics.ini` recorded at 5 of 6 starts, as often as `twomics.ini` itself (6 of 7), so an underscore doesn't always stop RECORDER. Those recordings can't tell whether RECORDER read that file or the configuration it had used just before (the same settings), so campy still refuses such a name. A stuck 416H gives the same "USB Interface Error" (e0000b00) whatever the name; `pnputil /restart-device` on the 416H (`USB\VID_0547&PID_0712`), or a replug, clears it.
   - **RECORDER's file names.** On the Dell Pro Tower Plus (22 December 2026, RECORDER USGH 4.4.2.36), RECORDER named each `.wav` file by the date, the time and a file number, such as `audio_261222105315_12263.wav`. Started twice into one folder this way, it left the first start's `.wav` files as they were and wrote new ones beside them, but `avisoft.json` was replaced. The number was the same both times, so only the date and time kept the names apart. A configuration that names files by number alone wasn't tried; [RECORDER's manual](https://www.avisoft.com/Help/RECORDER/configuration_management.htm) warns that such numbers can overwrite earlier files.
2. **The cameras wait** until a `.wav` file there grows (`start_timeout_s`, 20 s), so the audio holds the trigger's first sync pulses. If RECORDER shows a dialog instead (no UltraSoundGate, say), campy reads the dialog out and closes RECORDER. If it writes nothing or closes, the recording doesn't start. After such a start, a RECORDER that doesn't close when asked is killed after 5 s, since it recorded nothing it must finish, and the failure says it was killed. Until pull request 791, campy waited `stop_timeout_s` (30 s, step 4) first: on the Dell Pro Tower Plus (18 December 2026) a start that wrote no audio and didn't close was said only after that wait. A dialog that Windows keeps hidden doesn't stop the start, but if RECORDER then closes or writes nothing, campy names it, marked "(hidden)". On the Dell Pro Tower Plus (18 December 2026, step 1's failed start), RECORDER's "USB Interface Error" dialog was there 1.5 s into the start, hidden, and RECORDER crashed at most about 1.5 s later. campy then read only the dialogs on screen and named none (until pull request 787). Whether a RECORDER that records ever keeps a hidden dialog isn't known (7 good starts that evening had none when looked at, 0.5 and 1.5 s in), so a hidden one alone never ends a start. With `required: false`, the cameras record without audio, and the page says so. Both were checked with the real RECORDER on the Dell Pro Tower Plus with its 416H (21 December 2026, 7:04–7:14 AM, RECORDER USGH 4.4.2.36, `twomics.ini`, campy's code from pull requests 787 and 791, no cameras), in 22 starts, each looked at every 0.1 s:
   - **A hidden dialog named.** One start showed RECORDER's "USB Interface Error … IOCTL_USBIO_SET_CONFIGURATION failed" dialog from 1.3 s to 4.3 s, hidden all that time, and then RECORDER crashed (exit code 0xC0000005). campy's failure named the dialog, marked "(hidden)".
   - **A hung start said in 25 s.** RECORDER was frozen 0.2 s into each of 4 starts, with its window up and no audio written. Each time campy asked it to close at 20 s (`start_timeout_s`), killed it 5 s later, and said so: 25.3 s from the start to the failure, where campy before pull request 791 took about 50 s.
   - **After a kill, the next start recorded in 3 of 4**, with no replug or restart of the 416H. The fourth showed RECORDER's "USB Interface Error … e0000b00" dialog 0.4 s in; campy said so, and RECORDER closed when asked. The same dialog came in 1 of the 14 starts that had no kill just before them, so one in four may be chance. Of the 18 starts that weren't frozen, 3 failed (2 of 9 on 18 December), each with its dialog named, and the next start that wasn't frozen recorded each time. On 22 December, 2 of 10 starts failed with one of these two dialogs, named each time, and the next start recorded.
   - **Reading RECORDER's dialogs** took 1.0–1.2 ms a look (median; at most 4.7 ms) on that PC's desktop, which had 283 windows, also while RECORDER was frozen.
3. **From the moment it records**, campy-session watches RECORDER every second: first while it waits for campy-live and campy-box to start (up to `live.ready_timeout_s`, 120 s, and `box.ready_timeout_s`, 30 s), then while the cameras record. If RECORDER closes by itself (a crash, say), the panel's **Audio** step turns red at once. It says when that happened, RECORDER's exit code, and the text of any dialog RECORDER had shown. On Windows campy reads RECORDER's dialogs at every look, 0.1–0.2 s apart, those Windows keeps hidden too. campy writes RECORDER's end into `avisoft.json`, and an alert goes out (`avisoft/ended`, [Alerts](alerts.md#the-pico-spikeglx-and-recorder-campy-sessions-devices-watch)). If RECORDER still runs but has written nothing for `still_s` (10 s), it may hang: the step turns red and an alert goes out (`avisoft/still`) until it writes again. With `ring: true`, campy tells this by the ring buffer's write pointer (below), which RECORDER moved every 33 ms on the Dell Pro Tower Plus. Without it, campy goes by the size of the `.wav` files: their size can be read while RECORDER writes them, though their samples can't, and that is how campy tells at the start that RECORDER records. (campy asks each file for its size. The folder's listing showed both files at 0 bytes throughout the check below.) `still_s: 0` turns this check off. Either way the cameras, the Pico and SpikeGLX record on, without audio from then on: press **Stop** on the panel to end the recording. If RECORDER closed before the cameras started, the step and the alert say "before the cameras started", and the cameras start all the same. Before pull request 729, a RECORDER that closed during the recording was said only after the last frame, and no alert went out. Until pull request 785, one that closed while campy-session waited for campy-live or campy-box was said only once the cameras had started, and any dialog it had shown was lost: campy can read RECORDER's dialogs only while RECORDER runs. Until pull request 787, campy read them every 2 s and only those on screen, so a dialog that came up less than 2 s before RECORDER closed, or stayed hidden, was lost. Reading them asks RECORDER nothing (campy lists the windows Windows keeps for it), so a hung RECORDER can't hold campy up. This is tested with the stand-in RECORDER (`tests/test_avisoft.py`) closing by itself and pausing its writing, also while campy-session waits for a stand-in campy-live or campy-box that is slow to get ready, and closing just after a dialog it keeps hidden. On Windows, a test reads such a dialog from a program that answers no message. It was also checked once with the real RECORDER, on the Dell Pro Tower Plus with its 416H and two microphones (15 December 2026, RECORDER USGH 4.4.2.36, `ring: true`, no cameras):
   - **No false alarm.** For 60 s of recording, the ring's pointer and both `.wav` files' sizes grew at every look, once a second, and nothing was said.
   - **A hang.** RECORDER's process was frozen for 18 s, as a hang would. The step turned red 10.3 s after RECORDER's last write, and went back 0.6 s after it ran again.
   - **An end.** RECORDER was ended as Task Manager's **End task** does. It was said 0.2 s later, with exit code 1, and the alert followed 2 s after that (in this check alerts went to `alerts.log` only, not to Slack).
   - **Afterwards,** a new RECORDER recorded normally.
   - **The frozen stretch is missing from the audio.** The files hold 81.4 s of the 99 s RECORDER ran: the 18 s it was frozen are not in them. RECORDER logged no dropout for it. On 22 December 2026, on the same PC, it was frozen four times for 1.0 to 2.0 s in one recording, and its log has a `dropout` for three of the four. So its own log can't be relied on to show where the audio jumps; the step's text and the alert say when. (A real hang may differ from a frozen process.)
   - **The `.wav` sizes over a long recording**, which campy goes by without `ring: true`: a test reader read them once a second beside a 2-hour recording on the same PC, with its 8 cameras and live 3D (15 December 2026, from 6:05 PM, campy 2.11.0, `ring: true`). For the 60 s from minute 10, and again from minute 60, both channels' files grew at every look, by 464 to 512 KiB (250 kHz of 16-bit samples is 500 kB a second), so they never went a second without growing. The folder's listing read 0 bytes throughout. RECORDER started each channel's second file 71 minutes in, when the first held 2,130,002,922 bytes. campy adds up every `.wav` file, so the new one counts as growth, but no look fell on that switch. (The sizes weren't read in a recording with the ring off.)
   - **If campy-session itself is gone** (killed, crashed, or the panel's window closed) while it records, the cameras record on to their end, and the audio with them. A small helper program that campy started with RECORDER, its keeper (`campy/recorderkeep.py`), then sends an alert at once (`session/gone`, [Alerts](alerts.md#the-pico-spikeglx-and-recorder-campy-sessions-devices-watch)). A second after the cameras have ended, it closes RECORDER as step 4 does. If RECORDER closes by itself before that, or has to be killed, a second alert says so at once (`session/gone-audio`). With the **Video** switch off, it waits for the Pico's session instead. If campy-session is killed before the cameras have started, or takes them with it, RECORDER is closed within a few seconds. `audio\avisoft.json` then has RECORDER's end as ever, with "asked by RECORDER's keeper, as campy-session was gone" in it, and `logs\recorder-keeper.log` says what the keeper did. A RECORDER that hangs isn't noticed while the cameras record: from campy-session's end on, nothing checks that it still writes. With `panel: {rig_lock: auto}` it goes differently when the panel's window is closed: that ends everything the panel runs, the cameras, RECORDER and the keeper too ([From a page in the browser](live-tracking.md#from-a-page-in-the-browser-campy-session-panel)). Until December 2026, nothing closed RECORDER then: it recorded on after the cameras, about 1 MB/s for two channels at 250 kHz, and held the UltraSoundGate, so the next start was refused. This was also checked once with the real RECORDER, on the Dell Pro Tower Plus with its 416H and emulated cameras (26 December 2026). campy-session was ended 12 s into a 40 s recording: both cameras recorded on to their end, and RECORDER with them, until it was asked to close 1.0 s after them and closed 0.7 s later. When RECORDER was ended too, the second alert came 0.26 s later. When campy-session was ended while RECORDER was starting, RECORDER had closed 4.8 s later. The panel's window being closed, and Video switched off, are tested with a stand-in only.
4. **After the last frame**, campy waits 1 s, then asks RECORDER to close, as its close button does, so it finishes its files. If it hasn't closed within `stop_timeout_s` (30 s), it is killed, and campy says the last file may lack its end. A RECORDER that closed by itself was said already (step 3), and its step stays red. Each time RECORDER wrote nothing for longer than `still_s` is added to the step's last line. The step stays red if RECORDER was still writing nothing at the end.
5. **The post step `audio`** reads each `.wav` file of the sync channel (`sync_channel`, 1 by default: `audio\ch1\`) with campy-syncmatch, against the recording's `sync.json`. It writes `<wav>_frames.csv`, every frame's trigger on the audio's clock: frame *k* (from 0) is `aligned.csv`'s trigger *k* + 1. Half a sample is taken off these times, as above, so they are 2 µs earlier at 250 kHz than the step gave in campy 2.13.1 and before; running the step again on an older recording gives the new times. It also writes `<wav>_syncmatch.csv` and `.json`. RECORDER may split a long recording into several files, and each one is matched on its own. The step is skipped without audio, or without `sync.json` (no `syncPin`), and fails when a file holds no whole sync pulse, for example when the DIN isn't wired. It also says each **dropout** RECORDER wrote in its own log (`ch1.log` beside the channel's files): the UltraSoundGate's stream broke there and the audio's clock jumps. One during the frames puts the frames' times near it off: campy-syncmatch then fits the pulses in 30 s pieces instead of one line, and its residuals show by how much. In one recording on the Dell Pro Tower Plus (10 December), RECORDER logged one dropout 129.6 s in: the audio's clock jumped 94 samples (0.38 ms), and residuals reached 185 µs near it. Before and after it, the pulses lay on one line each, within 3 µs. A dropout before the trigger's first pulse or after its last touches no frame, and the step says so. In another recording, two came 3 and 6 s after RECORDER started, while the cameras were starting.

**If RECORDER is still there after campy kills it** (steps 2 and 4): Windows ends a program only once its calls into a driver have returned, so a RECORDER stuck in the UltraSoundGate's USB driver can stay for a while. Windows can also refuse the kill. campy waits 10 s, says so as a problem (the panel's **Audio** step turns red), and goes on: the rest of the recording's end and the steps after it run as usual, or the failed start is said. RECORDER may then still hold the UltraSoundGate and its `.wav` files. Until it has gone, the next start can be refused ("RECORDER USGH is open already"), and the `audio` and `copy` steps after the recording can fail: run `campy-session post <recording folder>` again once it has gone. Look for `rec_usgh.exe` on Task Manager's **Details** tab, and restart the computer if it stays. Until pull request 810, campy-session stopped there with an error instead. This is tested with a stand-in RECORDER only: the real one hasn't been seen to do it.

**Watching it as it records** (`ring: true`): RECORDER lets no other program read a `.wav` file while it writes it. Every way of opening one fails with a sharing violation. RECORDER's ring buffer can be read, though. With `ring: true` in the `avisoft:` section, campy turns it on in its copy of the configuration (`[Ring] flags=1`; RECORDER USGH 4.4.2 saves it as `flags=2`, which writes no ring). RECORDER then also writes the audio as it comes into `audio\ring.wav`: one `.wav` file holding every channel, about 4 s long (its `[Ring] buffersize`, 1,048,576 samples), written round and round, with its write pointer in a chunk after the samples. `campy-live-view`'s audio section (`u`, or its **Audio** box) reads it as RECORDER writes it, and shows each channel's level and a spectrogram of 20 to 125 kHz ([Watching it live](live-view.md)). Once RECORDER has closed, campy removes `ring.wav` and `ring.ini`: the channels' own files hold all of it. On the Dell Pro Tower Plus with a 416H and two microphones (14 December 2026), in three 20-minute recordings with 8 cameras and live 3D of 3 mice, a test reader polled `ring.wav`: the first two with a test copy of the configuration and the viewer off, the third with campy's own `ring: true` and the viewer's audio section reading the ring too:
- **How far behind:** RECORDER moved its pointer every 8,192 samples (33 ms at 250 kHz). Polling every 5 ms, the reader had each sync pulse 42 ms after it happened (median; 72 ms for 99 of 100, 90 ms at most). Polling every 10 ms gave 43 ms (73, 78), so the delay is RECORDER's more than the polling's; with the viewer reading it too, 40 ms (72, 87). A pulse's time on the computer's clock came from the camera frames it triggered: when they reached campy, less the cameras' fastest delivery (`tools/ring_delay.py`, below, measures any recording this way). The viewer's audio section looks every 0.01 s and shows its spectrogram a steady lag behind the newest sound it has read (the longest it waited for new sound over the last 3 s), so that it scrolls evenly: in a 10-minute recording on this PC with live 3D (18 December 2026), 45 ms behind the newest sound read (median; 79 ms for 99 of 100), shown with each of the view's results. From a sound to the screen hasn't been timed here with RECORDER; with a stand-in for RECORDER on this PC (as on the Mac, below), a sound reached the strip's right edge after 113 ms (median; 123–128 ms for 99 of 100), where before it was 108–109 ms (167–168). With a stand-in for RECORDER on a Mac, writing each step 16–36 ms after it ends, a sound reached the strip's right edge 115–117 ms after it happened (median; 125–128 ms for 99 of 100), where the strip before December 2026, drawn up to the newest sound at each look every 0.05 s and shown by Qt on a 0.05 s timer of its own, had it there after 102–104 ms (158–160) ([Watching it live](live-view.md)).
- **Never refused:** none of 240,426 polls failed to open the file while RECORDER recorded, and RECORDER refused none of the viewer's 17,771 reads. (In the third recording, 1,472 more polls found no file: they came after campy had removed it, while the post step ran.)
- **No dropouts, and the sync as before:** none of the three recordings had a dropout. 2,032 of 2,032, 2,006 of 2,007 and 1,997 of 1,997 sync pulses matched, on one straight line each, within 66, 26 and 73 µs; the one left out was cut short when the recording stopped. In the third, RECORDER closed 0.3 s after campy asked it to, and campy removed `ring.wav` and `ring.ini`.

**Over 2 hours** (15 December 2026, 6:05–8:05 PM, campy 2.11.0 as released, the same PC, 416H and two microphones, 8 cameras and live 3D of 3 mice, no animals; `ring: true` from the PC's own profile, the viewer's audio section on, and the test reader polling every 10 ms):
- **RECORDER started a new file at 71 minutes**, in each channel's folder: the first held 2,130,002,922 bytes (4,260 s). The ring went on across the switch. The audio step matched each file's pulses on its own: 7,051 of 7,051 and 4,948 of 4,948, within 2.8 and 11.2 µs, with the 416H's clock 85.1 ppm fast in both.
- **No dropouts** in RECORDER's logs, and none of 681,672 polls failed to open `ring.wav` while RECORDER recorded (the 2,864 that found no file came in the 30 s after campy had removed it, while the post steps ran).
- **How far behind:** 34 ms (median), 53 ms for 9 of 10, 66 ms for 99 of 100, 80 ms at most, the same in both files and in each half hour (33–34 ms median, 65–67 ms for 99 of 100). That is less than the 40–43 ms of the 20-minute recordings above, but over 2 hours the line through the camera frames that dates the pulses is less exact: a few dozen pulses came out up to 9 ms before they happened.
- **Once, at 49 minutes, the reader found RECORDER's pointer one turn of the ring (4 s) back,** and at its next poll ahead again. Most likely it read the pointer's two numbers (its turns and its place in the ring) just as RECORDER moved it past the end of the ring, with one of the two updated and not the other. The reader went on from 2 s back, so it had 3 pulses a second time, 0.5–1.6 s late (its `ring-stats.json` counts this as `went_back` 1 and `lapped` 1; those 3 are left out of the times above). The viewer's audio section reads the pointer the same way, and once in the 2 hours it found more than three quarters of the ring new and skipped ahead (`audio_ring`'s `skipped`), so it may have shown the last 3 s of sound over again. Whether that was the same mix-up, or the section held up for more than 3 s, isn't known. The `.wav` files weren't touched: RECORDER writes them apart from the ring. Since #733, both readers read such a pointer again: when it seems to have gone back, or on by more than half the ring, and at their first look, they read it again 1 ms later, up to 5 times, and go on once two reads agree (the second the same or a little on, as RECORDER moves it). The test reader's `ring-stats.json` counts the polls this put right as `pointer_torn`, and the viewer's summary as `audio_ring`'s `torn`. When no two reads agree, that look reads nothing and the next tries again (`pointer_unsure`, `unsure`). This was tested on a made-up ring whose pointer is left half moved, not yet with RECORDER.
- **Memory:** RECORDER stayed at 25 MB the whole time, and no process sampled (every 5 minutes) went above 402 MB. The recording took 27.1 GB, 7.2 GB of it audio. RECORDER closed 0.2 s after campy asked it to, and campy removed `ring.wav` and `ring.ini`.

**A recording from the panel** (18 December 2026, 3:31–3:59 PM, campy 2.12.0, the same PC, 416H and two microphones, 8 cameras at 60 fps and live 3D set up for 3 animals, `ring: true`, started and stopped from the panel, with the viewer's audio section on):
- **Every frame, every pulse:** each camera recorded 100,715 frames and dropped none. All 2,800 sync pulses matched, on one straight line, within 87.6 µs, with the 416H's clock 85.4 ppm fast. Both channels ran the full 1,710.3 s, and RECORDER closed 0.4 s after campy asked it to.
- **One dropout, before the cameras started:** RECORDER logged a dropout in both channels 4.5 s after it started, about 24 s before the cameras' first frame, so the audio step found no frame's time affected. It was the first in the seven recordings with audio made from the panel on that PC (10, 17 and 18 December). Why it came then isn't known.
- **The viewer's audio counts weren't kept:** at the end of a recording, campy-session ends the viewer before it writes its summary (it exits with code 1 on Windows), so this recording has no `audio_ring` counts and no `audio_look_ms`. The live delay wasn't measured either: no test reader ran.

`ring` is off by default: RECORDER writes only its channels' files, and the audio section says it can't read them.

**If RECORDER is killed or crashes, campy puts its `.wav` files right.** RECORDER writes a `.wav` file's header, its first 44 bytes, only as it closes the file. If campy kills it (step 4), Task Manager does, or it crashes, 44 zeros stay there, with the sound after them, and no program opens the file. That was so for each RECORDER ended that way in a check on the Dell Pro Tower Plus (26 December 2026, RECORDER USGH 4.4.2.36, two microphones): 3 of 3 recordings, both channels.
- **What campy does:** once RECORDER has gone, campy writes the header it would have written, and changes nothing else in the file. It says so in the panel, and `audio\avisoft.json` lists each file under `mended`, with its rate and what campy took it from. The last moments of the sound may be missing: RECORDER hadn't written them yet.
- **Where the sample rate comes from:** another file of the same channel that RECORDER did close (it splits a long recording), or `ring.wav` with `ring: true`, or the copy of RECORDER's configuration in `audio\`. If none of them says it, or two disagree, campy leaves the file as it is and says so. Its sound can still be imported as raw data, for example in Audacity: **File → Import → Raw Data**, 16-bit, little-endian, 1 channel, an offset of 44 bytes, and the rate RECORDER recorded at.
- **For an earlier recording,** or one whose file another program still had open: run `campy-session post <recording folder> --only audio`. The `audio` step mends the files first, then matches them. Add `--force` if campy says that the step is done already, or that the recording didn't stop cleanly. It mends only the folder you give it, so run it on a copy made before too, in the copy's own folder. (A mended file keeps its size and modified time, so the `copy` step doesn't copy it again: its check says that the file differs, and nothing is deleted.)
- **What it leaves alone:** a file that has its header, one that another program has open (RECORDER, if it is still there), and anything that doesn't look like RECORDER's (`not_mended` in `avisoft.json` says why).

This is tested with the stand-in RECORDER, and with copies of two files the real one left on that PC, 3,981,356 bytes each: mended, they open in Python, SciPy and ffmpeg with every sample, and their headers match that of a file RECORDER closed, sizes aside. It has run on that PC too, with the real RECORDER killed in three short recordings (27 December 2026): each of the 6 files opened with all its sound, at 250 kHz, a rate read from `ring.wav` twice and from the configuration once. Avisoft's own SASLab hasn't been tried on a mended file, nor a RECORDER that crashed by itself.

**Splitting, tried first, isn't used.** Before the ring buffer, campy had RECORDER close its files every 0.25 s (its DDE command `split`) so the section could read each piece once closed, 32 ms after the split (median). No sample was lost or added at a split, but splitting made RECORDER drop out: its stream from the UltraSoundGate broke (a "dropout" in its log), and the audio's clock jumped there, by 0.35–0.43 ms. On the Dell Pro Tower Plus (10–12 December), with 8 cameras and live 3D: split every 0.1 s, 29 dropouts in 61 minutes; every 0.25 s, 4 in 37 minutes; not split, none in 61 minutes. They came in bursts at times (5 within 5 s), and campy-syncmatch then missed 32 of 1,987 pulses and was off by up to 39 ms near them. Nearly every one came as RECORDER was late to switch files. RECORDER at High priority, its display off, four times as many buffers and Windows' High Performance power plan didn't stop them, and why it happens isn't known. The ring buffer needs no splitting.

`audio\avisoft.json` keeps what ran: RECORDER's arguments, the configuration, the sync channel, whether the ring buffer was on (and its `flags` before campy turned it on), when it started and stopped, whether `ring.wav` and `ring.ini` were removed, and each `.wav` file's size. campy writes it again at each change. On Windows a program that has it open blocks that write: campy-live-view's audio section, which reads it every second, or a virus scanner. campy then tries again for up to 2 s. A write that still fails, or one a full disk refuses, is said in the panel's black window (or campy-session's output, run on its own), and the recording and its end go on: the file keeps what it held before. Until pull request 802, such a failure stopped campy-session with an error: during the recording, at its end, or at the start with RECORDER left recording, so that the next start was refused.

**More than one channel** (two microphones, say): make the configuration in RECORDER itself, not by editing an `.ini`.
1. Open **Options → Configuration…**.
2. For each channel's row in the list, pick the UltraSoundGate under **Device** and its input under **Channel**, tick **Active**, and set **Trigger** to "permanent (unlimited)".
3. Save it with **Save As…** (under Config. File), in RECORDER's own folder, with a name without an underscore.
4. Give that name as `config:` (for example `config: twomics.ini`).

An `.ini` edited by hand easily goes wrong: its `id<n>` is the UltraSoundGate's number (0 for every input of a single 416H), not the input's. Channels written with `id1=1` and up made RECORDER USGH 4.4.2.36 stop with "USB Interface Error … IOCTL_USBIO_SET_CONFIGURATION failed" at every start (2 and 4 channels, at 250 and 125 kHz), while the same two channels saved from RECORDER recorded every time.

**If the configuration can't be copied** (step 1): when RECORDER's configurations folder or the recording's `audio` folder refuses the copy, campy says which one, why and what to do, and no recording starts (with `required: false`, the cameras record without audio). RECORDER's folder is in Documents: Windows' Controlled folder access, if it is on, blocks campy's `python.exe` there until you allow it: the one that campy's message names, since a computer can have several.

RECORDER writes each channel into a folder of its own, named after the channel (`audio\ch1\`, `audio\ch2\`). Each channel keeps its own DIN in bit 0, so the sync line is only in the file of the channel whose DIN is wired (`sync_channel`), and only that file gets a `_frames.csv`. The channels of one UltraSoundGate share its sample clock and their files have the same number of samples, so the times in channel 1's `_frames.csv` hold for the other channels' files too.

**On real hardware with two microphones** (10 December 2026, the same Dell Pro Tower Plus and 416H): two microphones were on inputs 1 and 2, the sync line on DIN 1, and the configuration was saved from RECORDER. One `campy-session run` of 60 s at 60 fps:
- every camera saved 3,600 frames;
- RECORDER wrote 69.4 s into `ch1\` and into `ch2\`, 34,702,314 bytes each;
- the audio step matched 104 of 104 pulses in channel 1's bit 0, on one line, with residuals of 2.9 µs at most and 1.3 µs rms, and the 416H's clock ran 85.8 ppm fast;
- channel 2's bit 0 never changed (its DIN isn't wired).

Each microphone hears the room, not just its own noise. In a 30 s recording with input 3 empty (from 10 s in, after the empty input settled):

| Input | RMS | Energy | 20.1 kHz tone above its surroundings |
|---|---|---|---|
| 1, microphone | −32.6 dBFS | 90% between 2.1 and 20.3 kHz | 48.5 dB |
| 2, microphone | −29.1 dBFS | 90% between 1.8 and 20.2 kHz | 40.7 dB |
| 3, nothing plugged in | −64.4 dBFS | spread up to 125 kHz | 2.6 dB |

The steady 20.1 kHz tone is a sound in that room: both microphones hear it and the empty input doesn't. Finger snaps near the microphones took both to full scale (0 dBFS). The empty input takes about 6 s after RECORDER starts to settle from a DC offset.

The other keys: `exe` (RECORDER's program, by default where its installer puts it), `window` (step 1) and `still_s` (step 3).

**The three times** are in seconds: `start_timeout_s` and `stop_timeout_s` take a number above 0 (at most 4294967, 49 days), `still_s` 0 or more. campy-session and the panel refuse any other value, `-1`, `.nan` and `.inf` included, before anything starts, and name the key. There is no "no limit": for a long wait, give a large number, such as `stop_timeout_s: 3600` (an hour). Before campy checked them, `stop_timeout_s: -1` killed RECORDER as soon as it was asked to close, which can cut the end of the audio, and `still_s: .nan` turned the check for a hang off without a word.

The start and stop are tested with a stand-in RECORDER (`tests/test_avisoft.py`), including whole `campy-session run` recordings with emulated cameras.

**How far behind a live reader of RECORDER is** (`tools/ring_delay.py`): with `ring: true` (above), to measure how long after a sound a program reading `audio\ring.wav` has it, start this on the computer that records, with the recording:

```
python tools/ring_delay.py read "<videoFolder>\20*\audio\ring.wav" --out <a folder>
```

It waits up to 2 minutes for the file, reads every new sample every 10 ms (`--poll-ms`), logs each rise of the sync line (the trigger's sync output on the UltraSoundGate's DIN, as above) with when its poll began on campy's own clock, and stops after `--seconds`, on Ctrl+C, or once the file has been gone for 5 s. After the post step's `audio` step:

```
python tools/ring_delay.py delay <a folder> <the recording's folder>
```

It times each sync pulse by the camera frames it triggered: when they reached campy (`hosttimes.npy`), less the camera's fastest delivery, so the camera's own few milliseconds are left out. It prints how long after each pulse the poll that had it began, and the poll before, which hadn't it, and writes them to `delay.json` and `ring-delays.csv`. On the Dell Pro Tower Plus (14 December 2026, 20 minutes, 8 cameras and live 3D, polling every 10 ms): 39.7 ms (median; 72.4 ms for 99 of 100, 86.6 at most), all 1,997 pulses matched. Tested on made-up rings, pulses and camera frames (`tests/test_ring_delay.py`).

A long recording that RECORDER split into several files (each channel's folder then has one `.wav` file per part, each with its own `_syncmatch.csv`) is timed one file at a time, naming each with `--syncmatch`: each file counts its samples from its own start, while the ring counts on, and the tool finds where each file's pulses are in the ring. (Up to campy 2.11.0, it looked only at the ring's first pulses, so every file but the first matched almost none: in the 2-hour recording above, 3 of 4,948.)

## The ChronicRecord Pico's sync line to the OneBox

In ChronicRecord sessions the Pico can also send the OneBox a sync line that never repeats: 10 ms pulses, a random 200 to 1000 ms apart, from a seed saved with the session (`picoSync: True` in the rig profile; off by default). `chronicrecord/sync_match.py` finds those pulses in SpikeGLX's OneBox files and matches them to the Pico's plan. It reports the offset and drift between the two clocks, every sync pulse that is missing or extra, and, through the same fit, every camera, gate or LED edge on the OneBox that the Pico didn't plan, with its time on the Pico's clock. That is the way to find out where a stray camera pulse came from. `campy-syncmatch` (above) also reads the Pico's `sync_*.json`, for sync edges exported from another recorder. See [Sync pulses for the OneBox](../chronicrecord/README.md#sync-pulses-for-the-onebox). It is not the RatCam's random sync train (`ratcamSyncOut`, below), which `campy-align` can't use.

## Aligning cameras after recording
```
campy-align ./test/2026-10-18_17-30-05        # the recording's folder (its videoFolder with sessionFolder False)
```
puts every camera on the trigger's timeline (`campy-session` runs it after each recording, its `align` step): trigger *k* is at `t_s` = (*k* − 1) × the trigger period. It writes `aligned.csv` in each aligned camera's folder (`frame`, `trigger`, `t_s`; a RatCam's `trigger` is fractional, between the pulses around the frame's start, and its `between_pulses` is 0 for a frame from before its first pulse or after its last, placed from its own clock) and `alignment.json`, and prints a summary:
- **Which cameras kept to the trigger** ([below](#which-cameras-kept-to-the-trigger)). A camera whose frames didn't come at the trigger's pulses, because it ran at a slower rate of its own, is not aligned: it gets no `aligned.csv`, and `alignment.json` says why. One that took only some of the pulses, every other one say, is aligned.
- **Which cameras recorded no frame** (a trigger cable out, say): named `no frames: not aligned`, and in `alignment.json` with `frames` 0 and `aligned` false. Up to campy 2.14.0 such a camera was left out without a word, so count the cameras in an older recording's list.
- **The trigger behind each frame**, from the camera's own timestamps: a step of *n* periods means *n* − 1 triggers left no frame. Those campy dropped itself (gaps in `frametimes.npy`'s frame numbers) are counted apart from those the camera missed. Steps that are not a whole number of periods, outside the trigger's pauses and the time a camera was unplugged, are counted in `irregular_steps` (0 for a good camera): there, a frame's trigger may be off. `frame_times_sha256` says which frame times the alignment was made from, so that `campy-match` and `campy-labsync` never use it for another recording's, made in the same folder, and `campy-session post` runs its `align` step again for that one.
- **Where the trigger paused.** Triggers that no triggered camera recording at that moment has a frame for, with two of them or more, are a pause of the trigger, not misses: `The trigger paused 2 times, 68 triggers (2.27 s) in all, with no frame in any camera: 11 triggers (0.37 s) from trigger 13025 (434.12 s in); 57 triggers (1.90 s) from trigger 13037 (434.52 s in).` (a four-camera recording on the Dell Pro Max Slim FCS1250, 26 October 2026). No frame is lost there, but every frame after is later than its number says, so use `t_s`, not the frame number, to line the video up with anything else. `alignment.json` lists them in `trigger_pauses` (`first_trigger`, `triggers`, `seconds`, `at_s`), and each camera's `in_trigger_pauses`; its `missed_by_camera` leaves them out. A camera's frames campy dropped in every camera at once are no pause: the cameras sent them. With one triggered camera, a pause and triggers the camera missed look the same, and are counted as missed.
- **Where a camera was unplugged** and plugged back in: how many triggers went by meanwhile ([below](#a-camera-that-was-unplugged)).
- **Where each camera started.** With `startArduino: True`, campy starts the trigger once every camera is grabbing and says which were in `trigger.json`; `campy-align` starts those cameras at trigger 1. With `triggerController: box`, `campy-box` starts the operant box's board's camera pulses the same way, once campy has stopped waiting for the cameras, and lists those that were waiting in `box/campy-box.cameras.json`, which `campy-align` reads instead ([The camera pulses](operant-boxes.md#the-camera-pulses-one-board-for-both)). `alignment.json` says which cameras and which file (`ready_before_trigger`, `ready_before_trigger_from`), and each camera's `start_from` how its start was found (`ready before the trigger`, `arrival times`, or `assumed`). If the start command can't be sent (the trigger Arduino unplugged since its check), campy says so on the console, and `trigger.json` says the trigger did not start, with the error (`startError`). No camera gets a frame then, and the recording watch raises its critical "no frame" alert 10 s later. It checks each against the other cameras of its kind, and a camera whose first frame came a whole period or more after theirs is reported as having missed its first triggers. A frame is sent once it is exposed, so a FLIR camera that exposes longer than the others sends each one that much later: what its exposure has more than the shortest is taken off first (`exposure_over_shortest_ms` in `alignment.json`). In campy 2.14.0 and older it wasn't, and a camera exposing for over 0.7 of a frame longer than another (11.7 ms at 60 fps) was put one trigger late, all of its frames, without a doubt said: run `campy-align` again on such a recording. Cameras can still start on different triggers: a camera named as not ready, an external trigger started too early, a recording without `trigger.json` (from a campy that started the trigger first), or a box recording whose `cameras.json` doesn't list the cameras (from an earlier `campy-box`, or one started by hand without `--cameras-when-ready`). For those, the arrival times (`hosttimes.npy`, and `ratcam_sync.csv` for a RatCam's pulses) say by how many triggers, against the cameras that were grabbing, or else the earliest camera's first trigger becomes trigger 1. A RatCam's pulses reach the computer within a moment of their trigger, a triggered camera's frames a few ms after it; when a triggered camera's frames take near a whole period, its place against a RatCam (or a RatCam's against it) could be off by one, and the summary says so. [`campy-labsync`](lab-time.md#checking-a-recording-campy-labsync) then calls that camera's lab times "not verified", as it does for a camera placed against none that was grabbing before the trigger. Recordings without `hosttimes.npy` (from before this version) assume every camera started on the same trigger.
- A RatCam needs a periodic trigger on its SYNC input. A random sync train (`ratcamSyncOut`) cannot be lined up this way.
- A recording that stopped without closing has each file up to its own last write, about every second:
  - frames in a RatCam's `frametimes.npy` that `ratcam_frames.csv` had not written yet: `campy-align` aligns the frames both have, and says how many it left out. A RatCam with none yet is reported with no frames, and its pulses still place the other cameras;
  - frames in `frametimes.npy` without arrival times in `hosttimes.npy` (written just after it): every frame is aligned, the start is worked out from the arrival times there are, and the summary says so;
  - more arrival times in `hosttimes.npy` than frames in `frametimes.npy`: campy was killed as it closed the recording, after cutting `frametimes.npy` to the video's frames and before `hosttimes.npy`. The extra arrival times (frames the video never took, and frames lost in a stopped ffmpeg that `segments.csv` names) are left out, every other frame keeps its own, and the summary says so;
  - `ratcam_sync.csv` not yet in order of time (campy sorts it when the recording closes): `campy-align` sorts it.

### A camera that was unplugged
A FLIR camera plugged back in while it records rejoins the recording ([`cameraReconnect`](alerts.md#a-camera-unplugged-and-plugged-back-in-camerareconnect)). Its own timestamps don't say how long it was gone: its clock started again at 0. `campy-align` works it out from when its frames reached the computer (`hosttimes.npy`), then counts the trigger's pulses in that time by the first of these that there is:

1. the operant box's board's count, or the Pico's log;
2. a RatCam's pulses on the trigger line, or the other cameras that recorded all the while: the pulses between their frame beside its last one and their frame beside its first one back. A pause of the trigger is in that count;
3. its own clock, when no other camera was recording and the time comes to a whole number of periods.

Each camera that was unplugged has `unplugged` in `alignment.json`, one entry for each time: `last_frame`, `first_frame`, `seconds`, `triggers_between` and `placed_by` (which of these it was; empty when none could say).

The camera is `unconfirmed` when none can say. The other cameras are not held against it then. That is so when:

- there are no arrival times;
- its frames just before or just after are too few (about a second is needed), or all of them reached the computer late (it was held up just then), or later than its frames did earlier, by a third of a period or more, for good or for some seconds just then;
- every camera was gone at once, while the trigger paused for no whole number of periods;
- the only cameras left had no frame for more than 2.5 hours of that time themselves;
- the recording stopped without closing, has no `replugs.csv`, and nothing tells a camera that was gone from one whose frames only came late (below);
- its `replugs.csv` is damaged, or says that it was unplugged when its `metadata.csv`, in a recording that closed, doesn't.

Every time in this is taken from frames that reached the computer on time. A frame is only ever late, never early, so two half seconds of frames that were equally quick say when the ones near them were taken. Frames that are seen to have been late place nothing: not the camera that was gone, nor another one by it, nor how fast a camera's clock runs.

A camera that was unplugged before its first frame is placed the same way, by the frames the other cameras had when it came back.

**What it can't see:** frames that take longer to arrive once the camera is back, by about a whole period (16.7 ms at 60 fps, 5 ms at 200), as from a slower USB port. They look like frames of the next pulse, and the camera passes one trigger off. Plug it back into the port it came from. The same goes for any stretch between two replugs in which every frame came equally late, and for frames that came a period or two late in the last minutes before the camera was unplugged, when it had few on time before those.

**A recording that stopped without closing** (a power cut, campy killed) doesn't say in `metadata.csv` that a camera was unplugged: that goes in at the end. So campy (the versions after 2.14.0) also writes it down as it happens, in a small text file in each camera's folder, `replugs.csv`:

```
campy replugs,1                  written as the camera starts: this recording notes each time it is unplugged
gone,1200                        unplugged, after its frame 1200
back,1200,1382,6.067,45.25       back: its last frame before, its first after, the seconds gone, and what campy adds to its timestamps since (s)
```

In such a recording `campy-align` goes by that file, and works nothing out from the frame times:

- **The first line and nothing else:** the camera was never unplugged. Its frame numbers are right, also when its first frames are missing because campy dropped them or an ffmpeg that stopped lost them.
- **`gone` and `back`:** it is placed as in a recording that closed, by the other cameras, or it is `unconfirmed`. So are cameras that were lost together, through one USB hub.
- **`gone` alone:** the camera hadn't come back, and its frames up to then are good. If it has later frames all the same, it did come back and the second note is missing: the first of those frames is where.
- **No file, or an empty one:** nothing is known, and `campy-align` works it out as for an older recording (below).

Each note is on the disk itself before the times of any frame after it are. (The video doesn't wait: after a power cut it can hold frames from after the camera came back that no other file has.) If the disk won't take a note, campy says so and tries again. If the camera is back and there is still no note, campy empties the file, so that it never says less than what happened. If that fails too, that camera's new frame times wait in memory until one of the two works, or until the recording ends: then `metadata.csv` has it. A disk that can't say when something is surely on it (some network and virtual machine shares) gets an empty file from the start, and campy says so. A disk that could say so at the start and answers that it can't as the recording ends (a server that changes its answer, say; not one that fails) gets those frame times all the same: if the power fails within seconds of that, the file can say less than what happened. The same goes, in any power cut, for a disk that says it has written something while it still holds it in a memory of its own. Nothing in the recording would show either.

A recording from before that file is harder. `campy-align` still sees that a camera was unplugged: the step that campy put into the camera's timestamps is a whole number of 1/`frameRate`, exactly, and a camera's own clock seldom makes one that exact. At 50, 80, 100 or 200 frames a second it can do so often. So when the camera's frames also come later from there on, the other cameras have to agree that it was gone: they had few frames meanwhile, as the trigger paused, or its frame number went on as theirs did. If they had frames all along that its number doesn't count, it was never gone, and its frames only came late. The only camera of such a recording is `unconfirmed` then. When campy also dropped the camera's last frames before it was gone or its first ones after, that sign is lost. The camera's frames then come later from there on if the trigger paused meanwhile, and it is marked `unconfirmed`.

In such an older recording, a camera whose first frame isn't number 1, while another camera's has a lower number, is placed by when its frames came too: it may have been unplugged before it. When no camera there can place it, it is `unconfirmed`, also if campy had only dropped its first frames.

A recording aligned by campy 2.14.0 or older, with a camera that was unplugged while the trigger paused or for minutes: run `campy-align` on it again.

### Which cameras kept to the trigger
A camera that can't keep up takes its next frame when it is done with the last, not at a pulse. Its frames come evenly, so nothing looks wrong between two of them, and each would be put on a pulse further from its own. `campy-align` finds such a camera by two counts: the pulses that its own steps between frames add up to, and the pulses that really went by in that time. A good camera's two counts stay together, missed and dropped frames included; a slow camera's part more and more. Frames that only reached the computer late change nothing.

Not every camera that can't keep up is like that. A FLIR camera whose exposure is longer than a frame can also let the pulses go by that come while it is busy, and take the next one after: every other pulse, say. Each of its frames is then of a pulse, so it is aligned and `passed`, with the pulses it missed counted (`missed_by_camera`). On a Dell Pro Tower Plus (28 December 2026), one of eight cameras set to 20 ms at 60 fps took 30.0 frames a second, on pulses 1, 3, 5 and so on. The alert while it records and the panel's card name either kind: match its frames with the other cameras' by `aligned.csv`'s `trigger`, never by frame number.

What the pulses are counted by, best first (`trigger_record` in `alignment.json` says which it was):

| Record | Where it comes from | What it can tell |
|---|---|---|
| **count** | the operant box's board (`triggerController: box`), the Pico's log, or a RatCam on the trigger line | everything, also that every camera was slow |
| **rate** | the rate campy's Arduino was set to (also the box's board or the Pico, when its count is missing) | cameras that differ from each other; every camera slow, from 6 % |
| **none** | an external trigger: `frameRate` is only what the config says | cameras that differ from each other |

Each camera's `trigger_check` in `alignment.json` is one of:

- **`passed`**.
- **`unconfirmed`**: aligned, with a warning. Its trigger numbers may be wrong, or nothing in the recording can tell. `campy-labsync` then says "not verified", never "meets".
- **`refused`**: it did not keep to the trigger. It has `"aligned": false`, its `frames_per_s`, and no `aligned.csv`; one from an earlier `campy-align` is renamed `aligned.old.csv`. Its video and frame times are as they were.

| Record | Refused | Unconfirmed |
|---|---|---|
| **count** | two pulses or more apart at the end, more than the two clocks explain (0.01 %); or frames that keep coming while the trigger made no pulses; every camera, if need be | one pulse apart at the end, or more for a while; or a first frame that isn't where it was placed |
| **rate** | 3 % and half a frame a second slower than the cameras that kept up, for the whole recording; or 6 % slower than the rate set, even if every camera is | over 0.1 % off the rate set; a pulse or more apart from another camera; or at another rate for a while |
| **none** | slower than the cameras that kept up, as above | a pulse or more apart from another camera; at another rate for a while; or every camera slower than `frameRate` |

- **6 %** is the 3 % and the 3 % that a trigger board without a crystal can itself be off. With such a board, every recording's cameras are `unconfirmed` (one Uno R4 Minima ran about 1 % off): use a board with a crystal.
- **Most cameras slow, without a count:** nothing is refused when more cameras are slow than kept up. All are `unconfirmed`. So are both of two cameras that are apart from each other, unless more of the others agree with one of them.
- **A RatCam that stopped before the cameras did** (or began after them) counts only what it saw. For the rest, the cameras are held against each other, and one alone is `unconfirmed`.
- **A camera with very uneven frame times** (12 % of a period or more from even; 0.3 % at most on the real cameras measured) can't be counted by. It is refused only when it is 10 % slower, in place of the 3 %, and otherwise `unconfirmed` where it doesn't fit.
- **A pause of more than 2.5 hours that nothing counted** makes the cameras `unconfirmed`: a camera's own clock doesn't say to the pulse how long it was. The Pico's log does, when some camera has every pulse of at least one bout.
- **What it can't see:** every camera slow by less than 0.1 % with only a rate; and with no record at all, every camera (or the only one) slower than the trigger by less than 3 %; and in a Pico session of which no camera has one whole bout, a camera slow by less than 0.01 %.
- **What it can doubt for nothing:** good cameras on an external trigger that stops several times, each time for no whole number of periods, when it does so within ten pulses or a camera's frame times are uneven (3 % of a period).
- **With a Pico,** a camera that lacks a frame in a bout is `unconfirmed` when that bout is far from every one that it has whole (or, when it has none, that the other camera it goes by has): the two clocks part by a pulse in about ten minutes, and nothing then says to the pulse where that bout begins.
- **What to do about a refused camera:** check its exposure time and, for a FLIR camera, its USB limit ([alerts](alerts.md)). Its video plays, but don't match its frames with the other cameras'.

A recording aligned by an earlier campy has no `trigger_check`: run `campy-align` on it again.

`campy-align` changes no video. For copies of the videos in which frame *i* is the same trigger in every camera, run [`campy-match`](recordings.md#copies-whose-frames-match-campy-match) after it.

**Tested** on made-up recordings (`tests/test_triggercheck.py`, `tests/test_triggercheck_properties.py`), and on real ones (28 December 2026):

- **27 recordings with good cameras** (147 FLIR cameras in all): 16 with a Pico on the Dell Pro Max Slim FCS1250, one of them of 24 hours and 288 bouts, and 11 with a Nano ESP32 on a Dell Pro Tower Plus and a GMKtec EVO-X2, up to 28 minutes. Every camera passed, its frames on the same triggers as before.
- **The same, with cameras made slow afterwards,** one and then all: each was refused or `unconfirmed`, as the tables say.
- **20 recordings of June 2026 with one camera really slow** (27.09 of 40 frames a second, an external trigger): that camera was refused in every one, and the other seven passed.

`tools/align_compare.py` does the first two on any recording. Not tested on a real recording: a box's count, a RatCam's, and one with every camera really slow.

## Checking that cameras expose together
`campy-synctest` checks from a recording that triggered cameras really expose at the same moment, and says how far apart they are, by filming one LED that the trigger controller blinks from the same clock as the trigger.
1. Wire an LED and a 330 Ω resistor in series from a spare pin of the trigger controller to ground, where every camera can see it. A red LED suits visible-light cameras; behind an IR-pass filter, use an IR LED.
2. Upload the current `trigger.ino`: it reads the test LED's pin and rate after the frame rate. (An older sketch ignores them and never blinks; campy says so at the start.)
3. In the config, set the LED's pin and a blink rate that is not near a whole or half multiple of `frameRate` (43 Hz suits 25 and 60 fps), and keep the exposure under a quarter of the blink period (5.8 ms at 43 Hz; about 2 ms is good):
```
blinkPin: 13
blinkHz: 43
cameraExposureTimeInUs: 2000
```
4. Record about a minute, then:
```
campy-synctest ./test/2026-10-18_17-30-05        # the recording's folder
```
It reports each camera's exposure offset from the first camera's (or `--reference`), with its standard error: from frames in which both cameras caught an edge of the blink (a few µs), or from the blink's phase (about 10 µs) when they are more than half an exposure apart, their exposures differ, the LED saturates, or too few frames caught an edge in both. It also counts the triggers on which the LED was clearly on in one camera and off in the other (0 when the cameras are locked). It passes when every 2-second stretch is within `--tolerance-us` (default 100), and writes `synctest.json`. It pairs frames by trigger with `campy-align`, so it writes that tool's files too. A better `quality` (a lower number) makes the edge measurement finer, since the LED's brightness goes through the video encoder.
