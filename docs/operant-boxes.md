# Operant boxes

campy can run an operant box's hardware: read its sensors (IR beam breaks, nose pokes, touch or lick sensors) and drive its actuators (hobby servos for doors and levers, solenoid valves and pumps, cue lights and tones, event marks to a recording system). Every sensor edge is stamped with the camera frame it happened in, so the box's events line up with the video.

It is the [outputs board](closed-loop.md#the-board) grown by a few features, not a new board. The same Arduino Nano ESP32 and the same sketch, `campy/outputs_board/campy_outputs` (version 3), already count the camera's frames, make exact pulses, and switch everything off when the computer goes away. Version 3 adds inputs, servos and *links* (reflexes on the board). One board per box does all of it, so a rule can combine a poke with the animals' live poses.

**What exists today, and what comes next.**

1. **The board** (pull request 449): inputs, servos, links, the safe state; tested on a simulated board.
2. **`campy-box`** (pull request 451): runs a task from a YAML file (states such as *wait for a poke, open the door, give a reward*), and logs every event with the board's time, the computer's time and the camera frame. [Running a task](#running-a-task-campy-box) below.
3. **Recordings** (pull request 454): a `box:` section in the config makes `campy-session` (and the panel) start the task with the recording, keep its logs in the recording's folder, and show its trial and counts. [With a recording](#with-a-recording-the-box-section) below.
4. **The box's sensors in `campy-rules`** (pull request 455): an `input:` condition, alone or with a pose, such as a reward only when mouse 2 is the one at the port ([Closed-loop outputs](closed-loop.md#conditions)). `campy-rules` and `campy-box` can't share a board: a box runs one or the other.
5. **Poses in the task** (pull request 457): `campy-rules`' conditions (an animal in a region, two animals close) as named *poses* in a `campy-box` task: a state moves when one starts or stops holding, and an input's move can depend on one. [Poses in a task](#poses-in-a-task) below.

## How the work is divided

- **The board** reads the sensors and times everything to the microsecond on its own clock. *Links* react to a sensor on the board itself, in microseconds: a poke opens the reward valve, a beam break moves a door. The computer only arms and disarms them.
- **The computer** runs the task: which state the box is in, what is armed, when a trial ends. Its decisions take a few milliseconds over USB, which is fine for task logic but not for a reward that must follow a poke at once. That is what links are for.
- **The camera trigger** goes into the board too (as for `campy-rules`). The board counts its pulses as frames 1, 2, 3, … and says, for each sensor edge, which frame it fell in and how long after that frame's trigger. When the board makes the camera pulses itself, it knows when each one rises, so a sensor edge goes in the right frame even if the board's loop gets to it late. Before stamping the edge, the board first counts any pulse that already rose (`tests/test_outputs_sketch.py`, with the loop held up across a rise). On a real Nano ESP32 (17 November 2026, a test build reading the camera pin as an input, so every camera pulse was an input edge at a known time): without this, 65 of 18,938 edges in 3 minutes of a busy box went in the frame before, 8 of them with no forced hold-up, just 1–44 µs after a rise the board hadn't counted yet; with it, 0 of 18,686.

## Running a task: campy-box

`campy-box` sets the board up from a task file, runs the task's states, and logs everything. Start it before the recording, so that the board's frame 1 is the recording's first frame:

```
campy-box task.yaml --port COM7          # /dev/ttyACM1 or similar on Linux
campy-box task.yaml --check              # check the file, show the board's setup and the states; no board
```

A task file names the box's parts, the reflexes, and the states. For example, a door that opens for each trial and a reward for a poke in the left port:

```yaml
board:
  port: COM7
  trigger_pin: 10           # the camera trigger; none: no camera
  watchdog_ms: 250          # the board makes the box safe if campy-box goes quiet this long
inputs:
  poke_left:  {input: 0, pin: A0, pull: up}          # pull-up: active low, as most beam breaks
  poke_right: {input: 1, pin: A1, pull: up}
  lick:       {input: 2, pin: A2, pull: down, debounce_ms: 0.5}
outputs:
  valve: {channel: 0, pin: D2, pulse_ms: 40}
  cue:   {channel: 1, pin: D3, max_on_s: 60}
  mark:  {channel: 2, pin: D4, pulse_ms: 5}           # event marks to the recording system
servos:
  door: {servo: 0, pin: D11, positions: {closed: 1000, open: 2000}, safe: closed, speed_us_per_s: 2000}
links:
  mark_pokes:  {when: poke_left, do: {output: mark}, armed: always}
  reward_left: {when: poke_left, do: {output: valve}}     # armed by the states that name it
task:
  start: iti
  end: {trials: 100, minutes: 60}
  states:
    iti:
      do: [{servo: door, to: closed}, {output: cue, action: off}]
      after_s: [8, 12]      # a random time between the two
      next: ready
    ready:
      trial: true           # entering it starts a trial
      do: [{servo: door, to: open}, {output: cue, action: on}]
      arm: {reward_left: 1} # armed while in this state, for one firing
      on: {poke_left: reward, poke_right: iti}
      after_s: 30
      next: iti
    reward:
      do: [{output: cue, action: off}]
      after_s: 2
      next: iti
```

- **States** do their actions on entering, arm their links while they last, and move on when an input has an edge (`on`) or when their time is up (`after_s`, then `next`). `on` can wait for an inactive edge or for the n-th edge (`{lever: {to: reward, count: 5}}`, a fixed ratio of 5). `next` can be a random choice (`[left_trial, right_trial]`, or with weights `{left_trial: 3, right_trial: 1}`). `after_s: [8, 12]` is a random time. `trial: true` starts a trial; `end: true` ends the task. `python -m pydoc campy.box` describes every key.
- **The reward is the board's.** The poke rewards through a link, which the board fires within microseconds of the poke. The task's move to `reward` comes a few milliseconds later, when the computer hears of the poke. Leaving `ready` disarms the link. A poke the board sees before the computer's `arm` reaches it (a computer held up just as `ready` began) fires no link, so the task doesn't move on it either: no `reward` state without the reward. The board says everything in the order it happened, so `campy-box` knows. Such a poke is logged with `before_arm` (the links it came too early for), counted in the summary (`before_arm`) and said once (pull request 499).
- **Outputs and servos stay as they are** until a state changes them: `iti` closes the door and switches the cue off itself.
- **Random times and choices** come from a seed, which is logged; `seed:` under `task:` makes a run repeat the same ones.
- **The task ends** after `end: trials` (instead of starting one more), after `end: minutes`, in a state with `end: true`, on Ctrl-C, or with `--duration-s`. Then, and if campy-box fails, the box is made safe.
- **The watchdog.** If campy-box is held up long enough for the board's watchdog to make the box safe, campy-box says so, arms its always-armed links again and goes on from `task: after_watchdog` (default: the start state).
- `on` and `off` can go without quotes: YAML reads them as true and false, and `campy-box` takes them back as the words.

**What it logs** (`--out`, default `campy-box_<date_time>`):

- `<out>.events.jsonl`, a line per event: every input edge (`kind: input`, with `board_us`, `host_ns` on campy's host clock as in `hosttimes.npy`, `frame` and `after_us`, and `before_arm` for one the board saw before the state's links were armed), every link firing, each state entered (with what caused it: the input and its times, or the timer), each pulse with its edges (but not each pulse of a train: the board leaves those lines out, `quiet`, and a train's settings say where each was), levels switched by the board, servo arrivals, every command and its answer, trigger pauses and the watchdog. When the task ends (its trials, its minutes, an end state) or is stopped, `campy-box` still hears the board's lines it hadn't handled yet, and waits for the end of each pulse still on (at most half a second past its width) before it sends `alloff`, so the last reward's pulse is logged too; nothing heard then moves the task. A pulse whose end never came is listed as `kind: pulses_unheard` with its channels (pull request 605: before it, a reward right before the task's last trial ended could be missing from the events, as on GitHub's Arm runner on 30 November);
- `<out>.board.txt`, every line to and from the board;
- `<out>.json`, the summary: trials, why it ended, counts per input, link and state, the seed, the board-to-host clock map, and the frames the board counted to the last (`board_frames`, asked as `campy-box` ends; `last_frame` is the last the board announced, once a second).

## Poses in a task

With `campy-live` tracking the animals, a task can use their live poses: the same conditions as `campy-rules`' ([Closed-loop outputs](closed-loop.md#conditions)), but for `light`, which reads the cameras' frames and works in `campy-rules` only. They are named under `poses:`, with their own `regions:`:

```yaml
live: {stale_ms: 200}       # no set from campy-live this long: no pose holds
regions:
  port: {sphere: {center: [200, 40, 20], radius: 25}}       # in the calibration's mm
poses:
  m2_at_port: {when: {inside: {region: port, animal: 2, node: nose}}, enter_ms: 50, exit_ms: 100}
task:
  states:
    ready:
      on: {m2_at_port: at_port}                # mouse 2 comes to the port
    at_port:
      on:
        poke_left: {to: reward, if: m2_at_port, else: wrong_mouse}
        m2_at_port: {to: ready, edge: inactive}  # it left without poking
    reward:
      do: [{output: valve}]
      after_s: 2
      next: ready
    wrong_mouse:
      after_s: 5
      next: ready
```

- A pose **holds** once its condition has been true for `enter_ms`, and lets go once it has been false for `exit_ms`. A missing animal (seen by fewer than 2 cameras) keeps its last value for `missing_ms` (100 by default), then counts as false, so missing data never starts a pose.
- In a state, `on:` takes a pose as it takes an input: the state moves when the pose starts holding, or with `edge: inactive` when it lets go. A pose is a level, so a state also moves at once if, as it is entered, its pose already holds (or, for `edge: inactive`, already doesn't).
- `if:` (or `unless:`) makes an input's move depend on a pose; `else:` is where to go when the pose says no. Without `else:`, such an edge is ignored.
- **A reward that depends on a pose is the task's**, an action in a state as above, not a link: the board fires links on its own, without the poses. Poses come with `campy-live`'s sets, a few tens of milliseconds after their frame ([Latency](closed-loop.md#latency-what-is-exact-and-what-is-bounded)), so the reward follows the poke by about that much.
- `campy-box` reads `campy-live`'s results feed by its name: `--live-name`, else `live: name:` in the task file, else `campy-live`. With a recording, `campy-session` gives it the config's `liveFeedName`. The conditions are checked against `campy-live`'s cameras, nodes and animals when its results first come; one that doesn't fit stops the task and says why. If `campy-live` stops or restarts, no pose holds until its results come again.
- Each pose's start and end is logged (`kind: pose`, with the set's frame and host time, or `why: stale` when the sets stopped), and a move a pose caused says so (`why: pose`), as does an input's move with its guard (`guard`, `guard_holds`).

## With a recording: the box: section

A `box:` section in the rig's config makes every recording run the task:

```yaml
box:
  task: tasks/two-port-reward.yaml   # from the folder of the file that says it
  port: COM7                         # else the task file's board: port:
  required: true                     # no recording if the board can't be set up (default true)
  end_recording: false               # true: the task's end (its trials or minutes) stops the recording too
  all_cameras: false                 # the older name of requireAllCameras, outside box: (below)
```

- `campy-session` starts `campy-box` before the cameras, waits until it has set the board up (`ready_timeout_s`, 30 s by default), then starts the recording. The task starts with the **first camera frame**, so the board's frame 1 is the recording's frame 1 and every event's frame is a video frame.
- If the board can't be set up, there is no recording (`required: true`, the default), or the recording goes on without the task (`required: false`).
- When the board also makes the camera pulses (`triggerController: box`) and a camera isn't ready, the recording goes on with the cameras that are, and a critical alert names the one that isn't, as with an Arduino trigger. The task runs as usual: its frames come from the board's pulses, not from a camera. For a rig where a recording missing a camera is no use, set [`requireAllCameras: True`](acquire.md#when-a-camera-isnt-ready-requireallcameras) in the config: no pulses, and the recording and `campy-box` end at once, with the camera named. SpikeGLX's run and the audio stop then too, so where those alone are worth having, leave it off. The older `box.all_cameras: true` does the same. (Up to campy 2.14.0 it gave no pulses, but left the recording running without a frame until someone pressed **Stop**; the audio went on meanwhile.) Where the config says `requireAllCameras`, True or False, it decides, and `box.all_cameras` isn't read.
- The task ends with the recording. If its own end comes first (its trials, its minutes, an `end: true` state), the recording goes on to its own end, or stops too with `end_recording: true`.
- `campy-box` is not tied to `campy-session`: if `campy-session` is closed mid-recording, the task goes on and still ends with the recording (it watches the recording's state itself). If `campy-box` fails during the recording, the board makes the box safe, the recording goes on, and an alert says so. If it fails just as the recording ends, an alert says that too.
- Its logs go into the recording's folder: `box/campy-box.events.jsonl`, `.board.txt`, `.json` and `.task.yaml` (the task file as it was), and `logs/campy-box.log`. The panel shows the trial, the state and each sensor's count while it records ([Recording a session](recording-a-session.md)).

## Wiring (Arduino Nano ESP32)

| Board pin | What | Notes |
|---|---|---|
| A0 to A7 | Inputs 0 to 7: beam breaks, nose pokes, lick or touch sensors | Suggested; any free pin works |
| D11, D12 (D13, or a free A pin, if needed) | Servos 0 to 3: the servo's signal wire | Suggested; D13 also lights the board's LED |
| D0, D1 | Leave free: the board's [second link](#the-second-link-the-boards-uart) | Since version 6. D1 is high from power-up. Over USB they can still be used as pins, as before |
| D2 to D9 | Outputs (channels 0 to 7): valves, pumps, cue lights, tone generators, event marks | The sketch's defaults |
| D10 | Camera trigger in: a wire from the trigger board's camera output | The sketch's default |
| GND | Shared with the trigger, every sensor, every servo supply and every driver | |

The host sets every pin when it starts (`in`, `servo`, `pin`, `trig`), so other pins work too. No pin can be both an input or a servo and anything else; the board refuses such a command.

**Two boards.** A rig with a box and an Arduino trigger has two Nano ESP32s (or one for both: [The camera pulses](#the-camera-pulses-one-board-for-both)): one runs `trigger.ino` and pulses the cameras (campy-acquire drives it), the other runs this sketch for the box ([hardware list](hardware.md)). The trigger board's pulse is 3.3 V too, so its camera output goes straight to the box board's D10, with the two boards' grounds joined. A 5 V trigger board (an Uno) needs a divider there instead. On ChronicRecord the Pico is the trigger board: [Beside a Pico](#beside-a-pico-chronicrecord).

**3.3 V logic.** The ESP32's pins take at most 3.3 V.

- *Beam breaks and nose pokes* with an open-collector output (most IR break-beam receivers): set the input to pull-up and active low. The board's own pull-up (about 45 kΩ) holds the line at 3.3 V and the sensor pulls it down when the beam is broken. For long cables, add a 10 kΩ pull-up to 3.3 V at the board.
- *Sensors with a 5 V push-pull output* need a divider (for example 10 kΩ over 20 kΩ) or a level shifter before the pin. The [BNC breakout](bnc-breakout.md#the-inputs-bnc-or-screw-terminal)'s BNC inputs take 5 V logic as they are.
- *Touch or lick sensors (capacitance)*: use a module that does the sensing and gives a digital line (a lickometer, or a TTP223-type touch board), wired like any other input. The board doesn't read capacitance itself.

**Servos.** Power hobby servos from their own 5–6 V supply, never from the board's 5 V pin, and join that supply's ground to the board's. Most hobby servos take the 3.3 V signal directly.

**Valves and pumps.** Never drive a solenoid from a pin. Use a driver (a logic-level MOSFET module or a valve driver board) with a flyback diode across the coil, and its own supply.

**Pull-downs on outputs.** As for `campy-rules`, a 10 kΩ resistor from each output to ground keeps a valve or laser driver off while the board resets. The [BNC breakout](bnc-breakout.md) builds them into a box, with a BNC jack per output.

## Inputs

`in <i> <pin> <pull> <active> <debounce_us>` sets input i (0 to 7): pull 0 none, 1 up, 2 down; active 1 if the sensor's "on" is high, 0 if it is low. The board answers with the input's pin and its level now (`ok in 0 <pin> 0` when inactive). `in <i> -1` frees it. A pin is a number (0 to 48), or 100 to 107 for A0 to A7.

Each change of an input is said as

```
i <input> <1 active, 0 inactive> <t_us> <frame> <us after that frame's trigger>
```

`t_us` is when the pin changed, on the board's clock (microseconds since power-up). 1 always means *active* (a beam broken, a nose in the port, a tongue on the spout), whichever level that is on the wire. The board reads its inputs in every timing loop too, including while it watches for a camera trigger, so the time is that of the change to within a few microseconds. The frame is 0 when no trigger has come yet.

**Debouncing** is a lockout: the first edge is taken at once (no delay for a link to wait on), then the input is ignored for `debounce_us`. A change during the lockout is said when the lockout ends, with the time it happened. So a lever's bouncing contact is one press, at its first contact, and a pulse shorter than the lockout still has both its edges. Clean TTL sensors need little or none (0.5 ms for a lick sensor); a mechanical switch needs a few milliseconds.

## Servos

`servo <s> <pin> <min_us> <max_us> <safe_us> <speed>` sets servo s (0 to 3). The board sends it 50 pulses a second on the ESP32's PWM hardware, so the pulses never jitter whatever else the board is doing. It starts at `safe_us`: the position that is safe when nobody is in charge, such as a door closed or a lever retracted. `speed` is how fast it moves, in microseconds of pulse per second: 2000 takes a 1000–2000 µs servo from one end to the other in half a second. 0 moves it at once (as fast as the servo goes). `min_us` and `max_us` bound every move (500 to 2500 µs).

`move <s> <us>` sends it to a position. The board says `m <s> <us> <t_us>` once its pulse is there; the servo itself takes a little longer to follow. `servo <s> -1` stops its pulses, which leaves a hobby servo limp.

## Links: reflexes on the board

`link <l> <input> <edge> <what> <a> <b>` sets link l (0 to 7): when the input goes active (edge 1) or inactive (edge 0), do *what*:

| what | Does | a | b |
|---|---|---|---|
| 1 | a pulse | channel | width, µs |
| 2 | switch a level on | channel | (0) |
| 3 | switch a level off | channel | (0) |
| 4 | move a servo | servo | position, µs |
| 5 | run a channel's train | channel | pulses (-1 until stopped) |

A link starts disarmed. `arm <l> <n>` lets it fire n times (1: the next poke only), -1 until disarmed, 0 to disarm. Each firing is said as `x <l> <input> <t_us> <frame> <1 done, 0 refused>`, followed by what it did (a pulse's `p` line, a level's `e … link`, a servo's `m`). It is refused, and the box goes on, when the channel is already high, would clash with its group, or has no pin. On the simulated board, a valve's pulse starts within 10 µs of the poke that fired it.

For example, a reward for the next poke in port 0, a 40 ms valve opening on channel 3:

```
in 0 100 1 0 1000        poke port on A0: pull-up, active low, 1 ms lockout
link 0 0 1 1 3 40000     its poke: pulse channel 3 for 40 ms
arm 0 1                  once
```

## The camera pulses (one board for both)

Since version 4 the board can also make the camera pulses, so that one Nano ESP32 can be a rig's trigger and its box's board ([the design](design/single-board-box.md); `campy-box` drives it, below, and `triggerController: box` makes every recording use it). The pulses come from one of the ESP32-S3's hardware PWM units, with `trigger.ino`'s timing: a period of P µs, low for its first half and high for its second, so frame k (from 0) rises at k·P + P/2 after time 0. The sketch's own work can't move an edge. The board's frames then come from these pulses, not from D10, each with its exact time.

| Command | What it does |
|---|---|
| `cam <period_us> <pin> [pin …]` | the camera pulses' period (100–65,535 µs: 16 fps or more) and up to 4 camera pins; `cam 0`: none |
| `camsync <pin> <seed> <width_us> <min_ms> <max_ms>` | the sync output for other recorders, `trigger.ino`'s seeded train from the same time 0; `camsync -1`: none |
| `camgo <n>` | start now: n pulses (0: until stopped) → `ok camgo <n> <t0_us> <period_us>`, t0 being time 0 on the board's clock |
| `camstop` | stop at a period's end, no pulse cut or added → `ok camstop <frames>` |
| `camwatch <ms>` | stop the pulses after that long without a word from the computer (0: never, the default) |
| `camstatus` | `ok camstatus running=… frames=… planned=… hw=… t0=… period=…` |

The board says `camend <frames> <t_us>` when the pulses have ended, `camwd <t_us>` when `camwatch` stopped them, and `camerr …` if the count of rises the timer's interrupt made ever differs from the frames it said. Neither the box's watchdog nor `alloff` stops the camera pulses: a `campy-box` that crashes leaves the cameras running to their count.

**From `campy-box`.** With `--camera-fps`, `campy-box` owns the camera pulses too. It takes the same settings campy-acquire would send `trigger.ino`: the frame rate, the number of frames (recTimeInSec × frameRate, or 0 until stopped), the cameras' pins on the board (`digitalPins`) and the sync output (`syncPin`, `syncSeed`, `syncPulseMs`, `syncGapMs`):

```
campy-box task.yaml --port COM7 --camera-fps 60 --camera-frames 36000 --camera-pins 12,13 --sync-pin 9 --start-with-frames
```

- With `--cameras-when-ready` (and `--recording-folder`), the pulses start once campy-acquire has stopped waiting for the recording's cameras (its `session.json`), with those that are ready, as campy-acquire starts its own trigger: at once when every camera is, else after `readyTimeoutSec` (30 s by default), with a critical alert naming each camera that isn't and why. A camera that comes up later joins at a later pulse. If campy was stopped (Ctrl-C) or its cameras ended while it waited, or `requireAllCameras` kept the recording from starting (`session.json`'s `stopping`), there are no pulses and no alert from `campy-box`. With `--all-cameras` too, they start only if every camera is ready. `campy-session` gives it together with campy-acquire's `requireAllCameras`, which ends the recording; for a `campy-acquire` started by hand without that, there are no pulses for the recording, and an alert says to stop and start again. Without `--cameras-when-ready`, at once. With `--start-with-frames`, the task starts with the first pulse.
- It writes `<out>.cameras.json` (time 0 on the board's clock and the host's, the period, the count, the pins, and with `--cameras-when-ready` the cameras that were waiting for the first pulse, `ready_before_pulses`, which `campy-align` starts at trigger 1, and those that weren't, `not_ready`) and `sync.json` (into the recording's folder, else `<out>.sync.json`) for `campy-syncmatch`, with no holds.
- **The cameras outlive the task.** If the task ends by itself (its trials or minutes), `campy-box` goes on for the pulses until they end. The recording's end (the stop file, its watch), `--duration-s` or Ctrl-C stops them at a period's end first. If `campy-box` fails, they go on to their count; `--camera-watch-ms` makes the board stop them after that long a silence.
- The cameras' pins can't be anything else's: an input, an output, a servo or the sync output. The trigger pin in (D10) is free, as the frames come from the pulses.

**In a recording**, a rig profile with `triggerController: box` (and `startArduino: False`) makes `campy-session` pass all of this to `campy-box` from the config: `frameRate`, `recTimeInSec × frameRate` pulses, `digitalPins`, `syncPin` and the rest, and `--cameras-when-ready` (with `--all-cameras` when the config's `requireAllCameras` is True, or without one, its `box.all_cameras`). campy-acquire opens no trigger port. The config needs a `box:` section, `box.required` stays true, and the panel's Trigger line checks it ([One trigger board per rig](sync.md#one-trigger-board-per-rig)).

## Beside a Pico (ChronicRecord)

ChronicRecord's cameras are triggered by a Raspberry Pi Pico. The Pico also times the bouts, the two photometry LEDs and the SpikeGLX gate ([the run book](chronicrecord-run-book.html)). So a box there uses two boards: the Pico stays the cameras' trigger, and a Nano ESP32 running this sketch runs the box. The Nano reads the Pico's camera pulses on D10, as it would an Arduino trigger's. Nothing of this has run on the rig yet: it was checked on the simulated board (pull request 489; [What has been tested](#what-has-been-tested)).

- **Wiring.** The Pico's camera output (GP3, after its series resistor, the same line the cameras get) to the box board's D10, and the box board's GND to the Pico's ground. Both boards are 3.3 V, so no divider is needed.
- **The config.** The rig's profile keeps `triggerController: pico` and its `pico:` section, and gains a `box:` section: `task:`, and `port:` (the box board's COM port; the Pico has its own). `campy-box` gets no camera options, and the panel's Trigger line still says the Pico.
- **The task starts with the Pico's first camera pulse**, not when campy starts: `campy-session` starts `campy-box` with `--start-with-frames`. That pulse comes when "Start the Pico" is pressed on the panel's page, or at the time set there.
- **Between bouts the box goes on.** The cameras get no pulses there, but the task's timers run on the computer's clock, and inputs, links, servos and pulses act at once. An input's edge in a pause carries the bout's last frame and how long after its pulse it came (`after_us`, which can be minutes). The board's count goes on with the next bout, as campy's frame numbers do, and the pause is logged (`kind: gap`, with its length).
- **Trains wait for frames.** An output's `train:` is locked to the camera pulses, so it makes no pulse in a pause and starts again with the next bout. A cue or reward that must work between bouts should be a pulse or a level, not a train.
- **Check the count once.** The board counts every rise it sees on D10, with no lockout. Before the series resistor was fitted, the Pico's camera line bounced as each pulse fell (the Pico's own counter saw two rises per pulse). After the first recording, compare `board_frames` in `box/campy-box.json` with each camera's frame count: they should be equal.
- **USB on Windows.** The computer can't reset the board's USB port on Windows ([The USB link](#the-usb-link)). Whether the link stalls with Windows' serial driver, and whether the board's own re-attach brings it back there, hasn't been measured yet: the first board-only run on ChronicRecord is for that. What that run found first: every other open of the board's port hears nothing, which campy now retries (pull request 522).

## The USB link

Under heavy two-way traffic the Nano ESP32's USB serial link now and then stops: it passes no data either way while the sketch runs on, as if nothing were wrong. That is the Arduino core's USB driver (2.0.18), found on a real board on 14 November (below). Since version 5 (pull request 463), the board and the programs that drive it recover:

- **`linkwatch <ms>`**: when nothing has come from the computer for that long, the board drops off USB and attaches again, without restarting: its settings, its task's links and the camera pulses go on. Once per silence: a byte arms it again. `campy-box` and `campy-rules` turn it on (2 s; they send a heartbeat every 50 ms) and off again before they close the port, so a board nobody talks to stays on USB.
- **Every other open of the port hears nothing on Windows** (a Nano ESP32 on the Dell Pro Max Slim FCS1250, 23 November): opened ten times in a row, the port alternated between an open that answered at once and one that heard nothing at all, whatever was sent, until it was closed and opened again. `campy-box`'s first open landed on such an open and stopped (the board "did not answer id"). Since pull request 522, `campy-box` and `campy-rules` close an open whose `id` isn't answered within 1 s and open the port again, 3 times at most. Opening again after a stall (below) already retried for 15 s.
- **They open the port again** when a write times out, the port fails, or the board says nothing at all for 2 s after it was asked the time, for up to 15 s, and check that the board answers as before and that its clock went on: a board that really restarted (its clock went back) has lost what it was told, and is reported lost, as before. While the link is down, commands are answered `err link down` at once.
- **Still down after 5 s, they reset the board's USB port from the computer** (Linux only, pull request 469): the computer starts the board's USB over, as if it had been plugged in again, while the chip runs on, so its settings, links and camera pulses go on. On the real board the board's own re-attach left its USB stuck once in 4 stalls, and this reset, done by hand, cleared it. On 17 November `campy-box` did it by itself during such a stall, and the board was back 9.6 s after its link went down. Once per stall; logged (`kind: relink`, `what: reset`, with what happened) and said. It needs write access to the board's USB device, which a udev rule gives without sudo (below). Windows and macOS don't allow it without admin rights, so there the board's own re-attach is all there is.
- **The board's watchdog has made the box safe by then** (it heard nothing for 250 ms): outputs low, links disarmed, servos to their safe positions. So once the link is back, `campy-box` arms its always-armed links and starts its session's trains again and goes on from `task: after_watchdog`, as after the watchdog; `campy-rules` starts its rules over. Each stall and return is logged (`kind: relink`), and the board's own re-attach too (`kind: link_reattached`).
- **`quiet <every> <trains>`**: the board says less, so the stall comes less often. `campy-box` asks for a frame's line once a second (frame 1 always) and none per train pulse: from about 300 lines a second to well under 100 with four trains at 60 fps. `--all-lines` asks for every line again (logged), at the cost of more traffic. `campy-rules` keeps every frame's line (its latency figures need each).

### The second link: the board's UART

Since version 6 the board listens on two links: USB, and its UART (D0 receives, D1 sends, 921,600 baud, 3.3 V), so that a Raspberry Pi beside it can own it. A rig that uses USB alone needs no change. One link has the board at a time:

- **USB takes it with its first command**, whatever that is, as before. **The UART takes it only with `id`**: noise on D0, as a Pi starts up, can look like a command, so anything else there is dropped until then.
- **Only the owner's lines count**: they alone run, are answered and keep the watchdog quiet, and what the board says goes to the owner alone. Only the power-up line (`ready campy_outputs 6`) goes to both. So a serial monitor opened on USB shows nothing until you type a command, and nothing but `err busy uart` in answer to `id` while a Pi has the board.
- **The owner keeps the board when its watchdog fires.** The other link's `id` gets it only once the owner has said nothing for longer than the watchdog's time (250 ms by default); before that it is answered `err busy usb` or `err busy uart`, and `campy-box` and `campy-rules` say which side has it. On a takeover everything goes low first and the camera and sync pulses go on. The link that lost the board is told (`link <t_us> taken <usb|uart>`), again with its next `id` if it couldn't hear it then. `campy-box` and `campy-rules` count such a board as lost and stop, even if it is free again: the other side may have set it up differently.
- **`link release`** gives the board up at once: everything low, the camera and sync pulses go on. **`link who`** asks who has it, on either link, and takes nothing (`ok link who <usb|uart|none> <ms since its last line> <UART lines dropped>`). A program that waits for the board asks that: with `id` it would take the board in any pause of the owner's over the watchdog's time.
- A line on the UART with a framing error in it is dropped whole, and counted (`link who`). `linkwatch` is for USB only: over the UART it answers `ok linkwatch 0`.

[The rig I/O box](iobox.md) is what uses it: the Pi serves the board to campy over the network. Tested on the simulated board only: the UART hasn't been tried on a real Nano ESP32 yet.

### Linux: let campy reset the board's USB port

Once per computer, as root: a rule that puts the Nano ESP32's USB device (Arduino's vendor ID, 2341) in the `dialout` group, which already owns its serial port. Flashing it by DFU (`dfu-util`) needs the same rule.

```bash
echo 'SUBSYSTEMS=="usb", ATTRS{idVendor}=="2341", GROUP="dialout", MODE="0660"' | sudo tee /etc/udev/rules.d/60-arduino.rules
```

```bash
sudo udevadm control --reload-rules && sudo udevadm trigger
```

The user who runs campy must be in `dialout` (`groups` shows it; `sudo usermod -aG dialout $USER`, then log in again). Without the rule, the reset fails, `campy-box` and `campy-rules` say why (`no permission to reset ...`), and the board is reported lost as before.

## Safety

The outputs board's watchdog covers the box too. If the computer says nothing for the watchdog's time (250 ms by default: a crash, a hang, an unplugged cable) while anything is active, or when it sends `alloff`:

- every output goes low and every train stops (as before);
- every link is disarmed, so no reward is given without the task;
- every servo goes back to its safe position, at its own speed.

An armed link and a servo sent away from its safe position count as active, so the watchdog guards them. Once everything is back, there is nothing left to guard and the board stays quiet. `box` says the state: `ok box t=… in=<active inputs, a bit each> armed=<armed links> s0=<position>/<target> …`.

## What has been tested

- **On a simulated board** (`tests/test_outputs_sketch.py`, run in CI on Linux (x86 and Arm) and Windows, and on a Mac): input edges stamped within 3 µs of the change and in the right frame, also while the board watches for a trigger and while a train's pulse is due; pull-up beam breaks; bouncing contacts as one press; a pulse shorter than the lockout keeping both edges; licks at 7 Hz beside two photometry trains, whose pulses stay exact to the microsecond; a link firing once; a servo moving at its speed in 20 ms steps; the watchdog and `alloff` disarming links and sending servos back; pins never shared. The sketch's earlier tests all pass unchanged, so nothing `campy-rules` relies on moved.
- **Compiled for the Nano ESP32** (Arduino ESP32 core 2.0.18, as in CI). The simulated board stands in for the ESP32's input registers and PWM hardware, so the real board's timing is not measured yet.
- **`campy-box`** (`tests/test_box.py`): the file's checks, a task run against a scripted board (pokes, trials, the end after N trials and the last reward's pulse heard after it, a pulse whose end never comes, a fixed ratio, the watchdog, the seed, a poke the board saw before the arm moving nothing), and the whole path on the board's sketch running in real time on a pseudo-terminal: pokes every 0.4 s on a pull-up input, each rewarded by the board's link in the right frame, three trials, the door servo's PWM. Frozen on purpose for 1 s as `ready` began (pull request 499): the pokes the board saw before the late `arm` were logged `before_arm` and moved nothing, and every `reward` state had its reward.
- **Poses** (`tests/test_box.py`): a task reading a real results feed written by the test, with mouse 2's nose in and out of the port: the task moves on the pose, a poke rewarded while it holds, a pose that already holds moving a state at once, `else:` for a poke without mouse 2, a pose letting go when the sets stop, and the conditions checked against `campy-live`'s nodes.
- **Recordings** (`tests/test_session.py`): `campy-session` with emulated cameras and the board's sketch in real time: the task started before the cameras, ended with the recording, its logs in the recording's folder and its status in `launcher.json`; a task ending the recording (`end_recording`); a board that can't be set up, with `required` true and false. The emulated cameras don't take the simulated board's trigger, so there the task starts as soon as the board is set up; on a rig, its frame 1 is the cameras' first.
- **The camera pulses** (`tests/test_outputs_sketch.py`, on the simulated board, whose stand-in for the timer makes its edges and interrupts as the real one is set up to): every rise at exactly k·P + P/2 from time 0 on two pins; the frames said with those times; a stop in a period's first half, its second half and under 50 µs from its end, each ending with no pulse cut or added; the timer stopping itself at its count with the sketch stalled across the end (a test-only command), and after a stop with the sketch stalled right after; the sync output's edges exactly where `campy-syncmatch` works them out with no hold; frame-locked trains and sensor stamps on the generated frames; servo moves, an input at 500 Hz and serial commands moving no camera edge; the box's watchdog never stopping the cameras, `camwatch` stopping them. Compiled for the Nano ESP32 (core 2.0.18), and run on a real one (below).
- **`campy-box` with the camera pulses** (`tests/test_box.py`): the board's setup (the period as `trigger.ino` rounds it, 59.94 fps as 59), the settings' checks; the pulses starting only once campy-acquire has stopped waiting for the cameras: with every camera, with the one that was ready and an alert naming the other, not at all with none ready, and with `--all-cameras` held (with one alert) until every camera is ready; `cameras.json` (with the cameras that were waiting and those that weren't, or none without `--cameras-when-ready`) and `sync.json`, the task waiting for the first pulse; the task's end leaving the pulses running to their end; the stop file stopping them at a period's end. And the whole path in real time on the sketch: 120 frames at 60 fps on two pins, every rise exactly where `trigger.ino` puts it from the time 0 `campy-box` kept, every poke stamped with a frame of those pulses, the sync output where `campy-syncmatch` puts it (within the real-time simulation's few milliseconds). And a camera that campy-acquire gave up on (`readyTimeoutSec`) and that came up a second after the pulses started, also in real time on the sketch: the pulses started once, with the ready camera and one alert, every pulse on both camera pins; from the files `campy-box` left and the frames each camera would have made, `campy-align` started the ready camera at trigger 1 and placed the late one from its arrival times at the pulse it joined, every frame on its pulse. The late camera's frames were made up from the board's pulses (the emulated cameras don't take the simulated board's pulses), with frames reaching the computer 6 ms after their pulse and a little more now and then; frames that take more than about half a period longer than the ready camera's could put it a pulse off (`campy-align`'s summary marks a placement it is unsure of).
- **Beside a Pico** (`tests/test_box.py`, the sketch in real time; `tests/test_session.py`, `tests/test_panel.py`): two bouts of 90 camera pulses at 60 Hz on D10, 3 ms wide as the Pico's, 1.2 s apart, with a poke every 0.4 s through both and the pause. The task started with the first pulse and went on through the pause. The three pokes in the pause were rewarded and marked at once by the board's links, each stamped with the first bout's last frame (90) and 0.3 to 1.1 s after it. The second bout's first pulse was counted as frame 91 and logged as after a pause of 1.22 s. A frame-locked train made a pulse on each of the 180 camera pulses and none in the pause. The summary's `board_frames` was 180. A config with `triggerController: pico`, a `pico:` section and a `box:` section is accepted, `campy-box` gets no camera options, and the panel's Trigger line says the Pico. Not tested: a real Pico and board, a `campy-session` recording with both (the Pico's sessions run from the panel), Windows, a bouncing camera line.
- **On a real board on Windows** (23 November, the Dell Pro Max Slim FCS1250, a new Nano ESP32 alone, nothing wired): the sketch built and uploaded from the PC itself with the Arduino IDE's own `arduino-cli` (version 1.5.1, the Arduino ESP32 core 2.0.18) in 30 s, and the board answered version 5. Its port then alternated: one open answered at once, the next heard nothing for 2 s, even with the command sent 16 times, and so on, five times each way with plain pyserial and with `campy-box`'s own open (pull request 522 retries). The board never restarted (its clock went on). The soak under heavy traffic and the wiring check with a beam break and a servo come next.
- **`triggerController: box`** (`tests/test_configextends.py`, `tests/test_panel.py`, `tests/test_session.py`): the config's checks (no Arduino started, no `pico:` section, the profile's board), the panel's Trigger line, `campy-box`'s options from the config, and a `campy-session` recording with emulated cameras and the sketch in real time: no trigger port opened (`trigger.json` external), the board's pulses started once the cameras were ready, as many as the frames campy-acquire takes, every rise where `trigger.ino` puts it, `sync.json` in the recording, and `campy-align` finding the cameras that were waiting where `campy-box` listed them. `campy-align` itself (`tests/test_align.py`, on made-up recordings whose true trigger for every frame is known): the cameras `campy-box` lists starting at trigger 1 where arrival times alone would put one a trigger late, a listed camera that clearly missed its first pulses, a camera not listed placed by arrival times, and a box recording without the list (no `cameras.json`, a `campy-box` that didn't wait or didn't say, a file cut short) aligned from arrival times as before. The emulated cameras don't take the simulated board's pulses: a real rig's alignment end to end is for the real board.
- **On a real board: one Nano ESP32 for the cameras** (14 November 2026, 1:41–1:50 AM). The EVO-X2's trigger board, an Arduino Nano ESP32, was flashed with the version 4 sketch for the test, then back with the `trigger.ino` it runs. It triggered the test rig's three FLIR Blackfly S cameras (all on one pin, D6, as with `trigger.ino`) in `campy-session` recordings with `triggerController: box` (pull request 461's code), the box idle. Every run was clean on the rig's lock. Intervals are from the cameras' own timestamps:

  | Run | Frames per camera | Interval sd | Largest deviation |
  |---|---|---|---|
  | `trigger.ino`, 60 fps, 60 s | 3,600, none skipped | 1.01–1.04 µs | 8.0–8.4 µs |
  | one board, 60 fps, 60 s | 3,600, none skipped | 0.60–0.62 µs | 1.45–1.61 µs |
  | `trigger.ino`, 100 fps, 60 s | 6,000, none skipped | 0.52–0.57 µs | 1.71–1.84 µs |
  | one board, 100 fps, 60 s | 6,000, none skipped | 0.53–0.57 µs | 1.78–1.88 µs |

  - The board's timer made exactly the planned pulses, its interrupt counted every one, and the board's frames, the timer's count and each camera's frames agreed in every run (no `camerr`). A first check without cameras made 120 pulses, counted 120.
  - The pulses are as steady as `trigger.ino`'s at 100 fps and steadier at 60 fps, where `trigger.ino`'s software loop now and then moves an edge by up to 8 µs. Mean intervals are the same with both, from the same crystal.
  - A stop 30 s into a 100 fps recording (`campy-box`'s stop file) ended the pulses at a period's end: 2,755 frames on the board and on every camera, none cut.
  - `campy-box` killed (SIGKILL) 20 s into a 60 fps recording: the pulses went on to their 3,600, every camera recorded all of them, and `campy-session` noted the problem.
  - Time 0: each camera's first frame reached the computer 7.8–8.5 ms after the first pulse by the board's clock map, the same in every run (a 1.5 ms exposure, its readout and USB).
  - **The box busy beside the cameras** (1:56 AM, after the A0 fix below, 60 fps): two servos sweeping, four frame-locked 3 ms trains, the sync output, an input on A0 with a link armed, and about 60 commands a second, all on pins wired to nothing. **The camera pulses were unchanged**: 3,600 frames on every camera, none skipped, sd 0.61 µs, largest deviation 1.36–1.61 µs, as with the box idle. **But the board's sketch stopped 33 s in** (frame 1,957): it answered nothing more and read nothing more, until it was flashed again; the kernel saw no USB disconnect, so the board didn't reset. Its last line was a train pulse's end, as the next train pulse and four commands were due. The camera pulses, from the timer alone, went on to their 3,600. The 100 fps busy run couldn't open the frozen board. **Found (two diagnosis runs with a diagnostic build, 2:23 and 3:01 AM, cameras idle): it is the USB serial link, not the sketch.** The board froze again under the same load, after 36, 47 and 25 s. Each time its loop went on running and reading (a watcher on its other core saw no stall in it), its own queue was empty and nothing was lost, the USB layer's send buffer was free, and yet no byte arrived from the computer for 2 s while the port was open, with no error, overflow or disconnect reported on either side, until the board restarted itself. So under sustained two-way traffic (about 300 lines a second out, 60 commands in) the USB serial driver of the board's Arduino core (2.0.18) stops passing data, at a different moment each time. Light traffic (the box idle, `trigger.ino`) hasn't met it. **An operant box under load isn't safe until it is avoided or recovered from.**
- **A0–A7 on the real board** (found by that run). Version 3 and 4 boards flashed before pull request 462 refuse every input or other pin given as A0–A7 (100–107): the sketch looked for A0–A7 as macros, and the Nano ESP32's core declares them as constants, so its table was left out. The simulated board declared them as macros, so no test saw it; it now declares them as the cores do, and the earlier line makes 9 of the sketch's tests fail. Upload the sketch again for A0–A7; D-numbered pins worked all along.
- **The USB link's recovery** (`tests/test_outputs_sketch.py`, `tests/test_box.py`): on the simulated board, `linkwatch` dropping and attaching the link at its time, once per silence, armed again by a byte; `quiet` leaving out frame and train lines while the pins pulse the same. With a scripted board whose link stalls: `campy-box` opening the port again, the task going on from `after_watchdog` with its always-armed links armed again, and a board whose clock went back reported lost. **On the real board** (the EVO-X2's Nano ESP32, 14 November, 3:19–3:26 AM, the full busy load with every line, `--all-lines`, cameras idle, 5 min): the link stalled 4 times. The board dropped off USB and attached again each time, and 3 times `campy-box` had it back 0.8, 0.8 and 3.0 s later and went on from `after_watchdog`; the 4th time the board's USB stayed stuck after it attached again (it answered nothing, not even the flashing tool's requests), and `campy-box` rightly reported it lost. A USB port reset from the computer's side (Linux's `USBDEVFS_RESET` on the board's device, which the rig's udev rule allows without sudo) cleared it, and the board was flashed as before. **So the board's own re-attach is not enough on its own**, and an operant box under heavy traffic is still not safe; the default, quieter traffic wasn't soaked yet. **The USB port reset** (pull request 469): with a scripted board whose port can't be opened until its USB port is reset, `campy-box` resets it once, not before 5 s, and the board is back with the task going on from `after_watchdog`; a reset that fails (no permission) is said and the board reported lost; the board's USB device found from its port in a sysfs of the test's own (through a `by-id` link, a new device number after it attaches again, another device or none on that port: no reset). **On the real board** (the EVO-X2's Nano ESP32 running `trigger.ino`, 17 November, 1:13 PM, no stall): campy's own code found the board's USB device from its `by-id` port and reset it; the computer reset it in place (the same device number, no disconnect: the chip didn't restart), its serial port was back within a second, and `trigger.ino` answered as before. **During real stalls** (17 November, 1:22–1:38 PM, the box sketch flashed again): the same 5 min of the full busy load with every line. The link stalled 6 times and came back all 6 times. Five times the board's own re-attach did it, 0.8 to 3.0 s after the link went down. The 6th stayed stuck, as on 14 November, until `campy-box` reset the board's USB port by itself, 6.6 s in; the board was back 9.6 s after the link went down. The task went on from `after_watchdog` each time, and the run went its full 5 min. Then a 10-min one-board recording through `campy-session` (3 cameras at 60 fps, the box busy, its default, quieter traffic) had no stall at all: 36,000 of 36,000 frames on each camera, none skipped, the pulses' period sd 0.61 µs, at most 1.6 µs off. Each flash (the box sketch, then `trigger.ino` back) came back by itself.
- **Not yet on a real sensor or servo.**
