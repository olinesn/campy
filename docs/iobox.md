# The rig I/O box: the board's network link

**Being built, and not yet tried on real hardware.** The plan is a box at each rig with an [outputs board](operant-boxes.md) in it (an Arduino Nano ESP32, which makes every edge: camera triggers, the sync line, valves) and a Raspberry Pi, which puts the board on the network. This page is about the part that exists: the link. The Pi owns the board over its UART and serves it to campy, and `campy-box` and `campy-rules` use it like a board on a USB port.

Everything here has been tested with a simulated board only, on one computer.

## Using it

**On the Pi**, with the board running `campy_outputs` version 6 or later ([uploading it](closed-loop.md#uploading-the-sketch)):

```
iobox-d --uart /dev/ttyAMA0 --log-dir /data/iobox
```

| Pi | Board | |
|---|---|---|
| UART TX | D0 | the board receives |
| UART RX | D1 | the board sends |
| GND | GND | |

Both sides are 3.3 V, so nothing goes in between. The Pi's own console must not use that UART.

**In campy**, the board's port is the box's address, on the command line, in a task or rules file, or in a rig profile's `box:` section:

```yaml
box:
  task: tasks/my-task.yaml
  port: "socket://192.0.2.10:7400"     # the box's name or IP address
```

Anything else stays as with a USB port. USB still works as a fallback: with the daemon stopped, or silent for longer than the board's watchdog, the board answers on USB again ([The second link](operant-boxes.md#the-second-link-the-boards-uart)). While USB has the board, the daemon leaves it alone, run after run. It takes the board back when a program asks for it over the network, once USB has been silent for 20 s.

**A rig with no operant task** whose board only makes the camera pulses (`triggerController: box`) still needs a task file: `configs/tasks/trigger-only.yaml`, a single idle state. Copy it beside the rig's profile. Its first lines show the profile's settings.

## When a link fails

The aim: no failure leaves an output on, and nothing sent during a failure happens later. The camera and sync pulses go on through all of these to their planned count.

| What happens | What follows |
|---|---|
| The program is killed or crashes | Its connection ends, and the daemon's first act is `alloff`: outputs low, trains stopped, links disarmed, servos to safety. Only once the board has answered does the daemon keep it quiet with heartbeats of its own |
| The program hangs or is held up | The daemon says nothing to the board for a connected program, so the board's watchdog fires as over USB. The daemon then disconnects it, once it has been silent for longer than its own `watchdog_ms`. When it wakes up it reconnects, and the task goes on from `after_watchdog` |
| The network freezes or a cable is pulled | The daemon says something every 100 ms, so campy notices within about half a second and opens the connection again, for up to 15 s. What it had sent is thrown away on both sides, instead of arriving when the network is back |
| The old connection lingers | A new connection from the same computer replaces one that has been silent for over 0.5 s. Another computer is told `err busy <address>` |
| The daemon or the Pi dies | The board's watchdog makes it safe, and USB can have the board |
| The board restarts | campy is told, and stops: what the board was told is gone |
| Another computer sets the board up meanwhile | campy is told as it reconnects, and stops. (Two programs on *one* computer can't be told apart: use one at a time) |

- **`--camera-watch-ms`** (stop the cameras after a long silence) works through the box too: the daemon counts the program's silence itself. A daemon that is restarted meanwhile no longer knows of it.
- **Somebody typing** (`nc <box> 7400`, then `id`, `pin 0 2`, `pulse 0 10000`) isn't disconnected for being slow: only a program that has sent `hb` is held to its watchdog's time.
- **Who may connect:** any computer that reaches the port. `--allow <IP address>`, once for each computer, limits it. There is no password, so keep the box on the rig's own network.

## Listening, and the log

- **Port 7401** is for listening only, by as many as like: every line the board says as `<ns> <line>`, and each second `<ns> iobox status {...}` (whether the board is there, who has it, its watchdog, and counts of what went wrong: `lost_answers`, commands that got no answer, and `uart_dropped`, lines the board dropped for a framing error, asked each minute while no program is connected).
- **The log**, `<log-dir>/<date>/iobox-d.log`, has every line both ways: `<ns> <line>` from the board, `<ns> > <line>` from the program, `<ns> iobox > <line>` from the daemon itself, `<ns> iobox: ...` for what happened. The daemon's own heartbeats are counted, not written.
- Times are the Pi's clock, in nanoseconds since 1970 (UTC).

## What has been tested

All of it on a simulated board that runs the real sketch, with the daemon as a process of its own and TCP on one computer (`tests/test_iobox.py`, and the live tests of `tests/test_box.py` and `tests/test_rules.py`, each over USB and through the daemon):

- a program killed with an output on: low within 0.3 s of its last word, also with a watchdog of 10 s;
- `campy-box` held up for 0.3 s with a watchdog of 250 ms: disconnected, its output low, reconnected, the task on from `after_watchdog`;
- the network frozen for 1.2 s: a pulse asked for meanwhile never happens, with a watchdog of 250 ms and of 10 s;
- a reconnect while the old connection lingers.

**Not tested:** a real UART, a Raspberry Pi, a real network with a cable pulled, and how much delay the Pi adds.
