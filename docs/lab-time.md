# Lab time: one clock for every rig

The lab is moving its recorders onto one shared clock, **lab time**: TAI as the lab's PTP grandmaster serves it, whole nanoseconds since 1970-01-01 00:00:00 TAI, with no leap seconds (37 s ahead of UTC). Recordings from different rigs then line up with no wire between the rigs.

Within a rig, the wires stay as they are. Each rig gets one **rig I/O box**: a Raspberry Pi 5 beside campy's output board (a Nano ESP32 running `campy_outputs`). The board makes every edge of the rig, the camera triggers and campy's random-gap sync line ([A sync output for other recorders](sync.md#a-sync-output-for-other-recorders)), on its own crystal. The box fits the board's time to lab time. Every stream of a recording then reaches lab time in two steps:

1. **recorder → board:** the recorder's copy of the sync line, matched to the recording's `sync.json` by `campy-syncmatch`, as today;
2. **board → lab:** the box's fit, in the recording's `iobox-clock.json`.

Nothing here is built into a box yet: the box, its daemon and the PTP network are still being designed and bench-tested. What campy has so far is the file's format, its writer and its reader.

## The box's clock file: `iobox-clock.json`

The box's daemon writes `iobox-clock.json` into the recording's folder. It holds the fit of lab time on the board's time, in board microseconds from the recording's time 0 (the same board time as `sync.json` and `campy-syncmatch`):

- lab ns = a + b × board µs, one line per **30 s segment** of board time;
- the residuals, and the edges rejected as outliers, each counted and the first 1,000 listed;
- the **gaps**: stretches where the box had no edges (a sync line unplugged for a minute) or its time source was in **holdover** (the grandmaster lost). A fit never runs across one. A board time in a gap is bridged by a straight line between the fits on either side and marked "not verified"; one before or after every fit has no lab time;
- the box's time source (PTP or NTP) and its holdover windows;
- the kernel's TAI offset when written.

The fit comes by one of two **routes** (bench test B4 picks one; a box with both writes both, so B4 compares them on one run):

| Route | What is stamped | By what | Subtracted |
|---|---|---|---|
| **a**, Pi stamps | each rise of the board's sync line | the Pi's kernel (GPIO line events on CLOCK_REALTIME, converted to TAI with the kernel's TAI offset) | the stamp's measured delay (B4 measures it, idle and under load) |
| **b**, PPS capture | each rise of a PPS on whole lab seconds, from an ESP32-P4 on the PTP network, into box input IN 7 (`PPS`) | the board itself, on its 1 µs timer; the Pi names each second | — |

**The writer refuses** unless the kernel's TAI offset is 37 s and marked valid (ptp4l's `currentUtcOffsetValid`). A box whose offset is unset would stamp UTC and call it lab time: 37 s off.

Then the box leaves a **refused note** instead, `iobox-clock.refused.json`, in the same format: why it refused, the TAI offset it saw, the time on its own clock (UTC), and where it keeps the raw stamps, so the fit can be redone once the box is fixed. A clock file and a refused note never stand side by side in one folder: writing either removes the other. The box hands either one to campy as text, which campy saves in the recording's folder unchanged.

Each fit also keeps the holdover windows it was cut at, with where each came from: for route a, the Pi's own PTP lock; for route b, the ESP32-P4's lock, which the Pi sees only on its own tap of the PPS.

The format, its writer, reader and fit are campy's `campy/iobox/clockfile.py` (version `iobox-clock/1`; the file's fields are listed at the top of it). The box's daemon imports it, so the box and campy read and write the file with one implementation. It needs only numpy. Every lab time in the file is a whole number of nanoseconds, about 1.8 × 10¹⁸: read them as 64-bit integers (a JavaScript reader needs `BigInt`, since a double holds whole numbers only up to 2⁵³).
