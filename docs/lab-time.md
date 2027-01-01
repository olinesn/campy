# Lab time: one clock for every rig

The lab is moving its recorders onto one shared clock, **lab time**: TAI as the lab's PTP grandmaster serves it, whole nanoseconds since 1970-01-01 00:00:00 TAI, with no leap seconds (37 s ahead of UTC). Recordings from different rigs then line up with no wire between the rigs.

Within a rig, the wires stay as they are. Each rig gets one **rig I/O box**: a Raspberry Pi 5 beside campy's output board (a Nano ESP32 running `campy_outputs`). The board makes every edge of the rig, the camera triggers and campy's random-gap sync line ([A sync output for other recorders](sync.md#a-sync-output-for-other-recorders)), on its own crystal. The box fits the board's time to lab time. Every stream of a recording then reaches lab time in two steps:

1. **recorder → board:** the recorder's copy of the sync line, matched to the recording's `sync.json` by `campy-syncmatch`, as today;
2. **board → lab:** the box's fit, in the recording's `iobox-clock.json`.

Nothing here is built into a box yet: the box, its daemon and the PTP network are still being designed and bench-tested. What campy has so far is the file's format, its writer and reader, and `campy-labsync`, which puts a recording's streams on lab time through it.

## The box's clock file: `iobox-clock.json`

The box's daemon writes `iobox-clock.json` into the recording's folder. It holds the fit of lab time on the board's time, in board microseconds from the recording's time 0 (the same board time as `sync.json` and `campy-syncmatch`):

- lab ns = a + b × board µs, one line per **30 s segment** of board time;
- the residuals, and the edges rejected as outliers, each counted and the first 1,000 listed; for each segment, also how far its line is from the edges around it at its worst (`residual_local_ns`), and the size of the one step inside it that would best explain its residuals (`residual_step_ns`; for the first and last segment of a stretch, a step beside their join too);
- the **gaps**: stretches where the box had no edges (a sync line unplugged for a minute) or its time source was in **holdover** (the grandmaster lost). A fit never runs across one. A board time in a gap, however short, is bridged by a straight line between the fits on either side and marked "not verified"; one before or after every fit has no lab time, except within 2 s of the fit's own first or last edge (a recording starts before its first edge and ends after its last) and outside a holdover;
- any **step** in the clock that stamped the edges. The board's crystal runs steadily, so the lines of neighbouring segments must agree where they meet, and so must those on either side of a segment or a gap. Where they are further apart than an honest clock explains (10 µs, or 8 standard errors when the stamps scatter more, and what a crystal whose rate changes adds), that clock jumped: an NTP step, someone's `date`, a grandmaster that came back on another time. One side of the jump is then on the wrong time, and nothing says which, so nothing on that fit is verified: `campy-labsync` gives every row the status `gap`, still with its lab time, and every stream the verdict "not verified", with where the step is and how large. When the step is inside the fit's first or last segment, how large it is can't be told, and `campy-labsync` says only where. The box can warn when it writes the file, and campy works it out again when it reads one, so a file that says nothing of it is checked too;
- the box's time source (PTP or NTP) and its holdover windows. On route a, lab time is the Pi's own clock, so a file that says it was on anything but PTP is not verified: every row reads `gap`, still with its lab time, and every stream "not verified". Nor is a stretch the file says was in holdover, when the fit runs through it. On route b the Pi only names the second, so NTP will do;
- the kernel's TAI offset when written.

The fit comes by one of two **routes** (bench test B4 picks one; a box with both writes both, so B4 compares them on one run):

| Route | What is stamped | By what | Subtracted |
|---|---|---|---|
| **a**, Pi stamps | each rise of the board's sync line | the Pi's kernel (GPIO line events on CLOCK_REALTIME, converted to TAI with the kernel's TAI offset) | the stamp's measured delay (B4 measures it, idle and under load) |
| **b**, PPS capture | each rise of a PPS on whole lab seconds, from an ESP32-P4 on the PTP network, into box input IN 7 (`PPS`) | the board itself, on its 1 µs timer; the Pi names each second | — |

**The writer refuses** unless the kernel's TAI offset is 37 s and marked valid (ptp4l's `currentUtcOffsetValid`). A box whose offset is unset would stamp UTC and call it lab time: 37 s off.

It also refuses a file that doesn't say **which recording it is for**. Board time counts from each recording's own start, so another recording's file would put every time off by the time between the two. The file names its recording by where the board's own counter stood at the start (`t0_board_us`, which `campy-box` also writes into `sync.json`), and by the sync line's seed. The seed alone isn't enough: a rig whose config fixes `syncSeed` uses one for every recording. Only a recording without a sync line has no seed, and only route b can fit one.

Then the box leaves a **refused note** instead, `iobox-clock.refused.json`, in the same format: why it refused, the TAI offset it saw, the time on its own clock (UTC), and where it keeps the raw stamps, so the fit can be redone once the box is fixed. Writing either file removes the other. If that is stopped halfway (on Windows, by a program that holds the old file open), a refused note can be left beside a clock file, the one it withdraws or a newer one. The note then counts, and the clock file is not used until it is saved again and the note is gone. The box hands either one to campy as text, which campy saves in the recording's folder unchanged.

Each fit also keeps the holdover windows it was cut at, with where each came from: for route a, the Pi's own PTP lock; for route b, the ESP32-P4's lock, which the Pi sees only on its own tap of the PPS.

The format, its writer, reader and fit are campy's `campy/iobox/clockfile.py` (version `iobox-clock/1`; the file's fields are listed at the top of it). The box's daemon imports it, so the box and campy read and write the file with one implementation. It needs only numpy. Every lab time in the file is a whole number of nanoseconds, about 1.8 × 10¹⁸: read them as 64-bit integers (a JavaScript reader needs `BigInt`, since a double holds whole numbers only up to 2⁵³).

## Checking a recording: `campy-labsync`

```bash
campy-labsync <recording> [--stream openephys:probeA="<Record Node folder>"]
```

It puts every stream of the recording on lab time and grades each against its target. It needs the recording's `sync.json` (the trigger's sync line) and the box's `iobox-clock.json`. It reads:

- **every camera folder with an `aligned.csv`** (run `campy-align` first): each frame's trigger is in the board's plan, so each frame's trigger rise goes straight to lab time. How sure `campy-align` is of the camera's first trigger is in its `alignment.json`, which `campy-labsync` reads too;
- **the audio** of the sync channel (`audio/ch1/` by default), each `.wav` file on its own, matched with `campy-syncmatch`;
- **each `--stream KIND:NAME=PATH`**: any recorder with the sync line that `campy-syncmatch` reads, such as an Open Ephys Record Node folder (`--oe-line`, `--oe-stream`), a `.wav`, or a `.npy` or `.csv` of edge times in seconds. Those times are taken as given: if each is the time of the edge's first sample on the new level, as an export from a sampled input can be, take half a sample (0.5 ÷ its sample rate, 12.5 µs at 40 kHz) off them first, since nothing in the results can show it. KIND says which target applies: `openephys`, `ni`, `onebox`, `imec`, `audio`, or `other`, which is reported but not graded. NAME names the file it writes, so it can't be another stream's name, not even in other capitals (`Audio` beside the recording's own `audio`) or with an accent encoded another way (a Mac can keep `ó` as one character or as `o` and its accent): on Windows and macOS for capitals, and on macOS for accents, the two would write one file. `campy-labsync` refuses that before it writes anything.

For each stream it writes `<name>_labtime.csv` in the recording's folder:

- **a camera:** one row per frame: frame, trigger, board µs, lab ns and status;
- **a recorder:** one row per matched sync pulse: the sample, its time on the recorder's clock, board µs, lab ns, status, and `to_next`. Between two rows the map is a straight line, so any sample's lab time is read by interpolating between the rows on either side.

`status` is `fit` (on both fits), `gap` (in a gap of the box's fit or its holdover: bridged by a straight line, not verified), or `none` (no lab time: `lab_ns` is empty). A stretch with no lab time makes the stream "not verified" too. A camera's rows read `unsure` instead of `fit` when its first trigger isn't certain (below). `to_next` is `gap` where the recorder's own sync line had no pulse for 5 s or more before the next row: it was unplugged, or the recorder stopped sampling (for 0.1 s or more, where its fit shows it) and its file goes straight on, so that two rows a second apart in the file can be a minute apart on lab time. It is `gap` too where 3 or more of its pulses in a row match nothing in the trigger's plan, since the file lost or gained time there; a pulse beside those that matched a wrong one by chance has the status `gap`, and its lab time can be far off. The stream is then "not verified", with which of these it was. So it is when the sync line was out at an end of the recorder's file, which has no row to say it (below). Lab times are whole nanoseconds, about 1.8 × 10¹⁸: read them as 64-bit integers.

Every row reads `gap`, and every stream "not verified", when the clock that stamped the edges stepped, or wasn't on lab time (its time source, above): then nothing on the box's fit is verified.

On a sampled line (a `.wav`, Open Ephys), an edge shows at its first sample on the new level, so it fell in the sample before: half a sample earlier on average. `campy-labsync` takes that rounding off its fit, as `campy-syncmatch` does ([a sync edge's rounding](sync.md#matching-the-recorders-pulses-campy-syncmatch)), and `labclock.json` says so for each recorder (`edge_rounding_us`, `edge_rounding_from`). Without it, every lab time came out half a sample late (20 µs at 25 kHz) in the tests below. Its rows still name each pulse's own sample.

**A stream's lab times are its sync input's.** How late its data, the sound or the voltage, sits in the file against that input isn't measured for any recorder, so nothing is taken off for it, and neither the error estimate nor the verdict includes it. `campy-labsync` prints that under each recorder's verdict, so "meets" is never read as covering the sound itself. `labclock.json` has it too (`data_delay_us` is `null`, never 0), and so does `session.json` for the lab's database (`dataDelayUs`, below). A sound that comes *D* later through the audio path than an edge through the sync input was made *D* **before** the lab time its sample reads.

It writes `labclock.json` (`campy-labclock/1`), with the box's clock (route, holdover, gaps, residuals, checks) and, for each stream, its match, its start and end on lab time, what is not verified and why, an error estimate and a **verdict**. It is written last: `campy-labsync` writes every file whole under another name first, so a run stopped by a full disk leaves an earlier run's files as they were, and `labclock.json` never stands beside a `_labtime.csv` that contradicts it. A run stopped while it puts the new files in place (a `.csv` open in Excel, say) leaves no `labclock.json`, and `lab.sync.labTime` reads "problem" until it is run again. When a stream gets no lab time, a `_labtime.csv` an earlier run left for it is removed. One left for a stream this run wasn't given stays, and `campy-labsync` names it. The verdicts:

| Verdict | Means |
|---|---|
| **meets** | the error is within the stream's target, over the whole stream and in every stretch of about 30 s. For a recorder, that is the error of its sync input's times: its data's own delay isn't measured (above) |
| **not verified** | part of the stream falls in a gap or holdover, the box's or the recorder's own (bridged, not verified), or outside the box's fit (no lab time there); or a recorder's sync line was out at the start or end of its file while the trigger ran (below); or a camera's first trigger isn't certain, or a RatCam has frames more than 2 s from its SYNC pulses |
| **fails** | the error is over the target, over the whole stream or in any one stretch of about 30 s. `labclock.json` names the worst stretch (`worst_stretch`) and how many are over |
| **no lab time** | no usable `iobox-clock.json` (see below) |
| **no match** | the recorder's pulses could not be matched to `sync.json`, or the stream's files could not be read (a copy cut short); the other streams are graded all the same |
| **reported** | a stream of kind `other`: no target |

The targets, at the 99th percentile: cameras 20 µs (each trigger's lab time), audio 100 µs, Open Ephys, NI and OneBox streams 50 µs, probe streams 75 µs. The error estimate is the root sum of squares of the two fits' residuals at the 99th percentile. A single edge's residual includes its sampling error, which the fit averages over many edges, so the estimate errs high. It leaves out route a's stamp delay, a bias the box measures and subtracts.

**One bad stretch fails the stream.** Thirty seconds is under 1% of an hour, so the whole stream's 99th percentile can't show it: 0.4 ms of samples lost half an hour into an audio file put about 30 s of it up to 0.2 ms off, and that figure stayed at 22 µs. So each stretch of about 30 s, the length of the fits' own pieces, is held to the same target. Its error is the root sum of squares of the recorder's fit's and the box's, and each of those is the larger of two things:

- how far the fitted line is from the pulses around it: the median over 5 pulses, about 3 s, or over the first or last 3 at either end. A line bent by lost samples, or by a pulse at the wrong time, is off by that much, and so is every time read from it;
- how far the line is from its neighbour's where the two pieces meet. Samples lost within a second or so of there leave both lines clean, and only the two no longer meet. For the box, also how far apart the lines on either side of a piece are, which shows a clock that stepped inside it and stayed. The fit's first and last pieces, and those beside a gap, have no line on one side: there, the size of the step that would best explain the piece's own residuals counts instead.

One pulse that comes a little late on its own doesn't count, since it hardly moves the line; one late by half a millisecond or more can bend its piece by more than a 50 µs target, and then it does. A stream that stops a few seconds into a new piece has only 4 to 6 pulses there, and one late one can move its last rows by almost half of how late it is; so for a recorder, the most its line changes when any one pulse is left out counts too. Samples lost between a stream's last two pulses, or its first two, still don't show: about its first or last second. In `labclock.json`, each stream's `worst_stretch` has its start and end (lab time and board time), its error (`total`, in µs, from `recorder_to_board` and `board_to_lab`), and how many stretches are over the target (`over`, of `of`). When one is, `campy-labsync` prints it.

**A sync line out at the start or end of a recorder's file.** A sync cable that comes out and stays out, or goes in late, leaves a recorder's file with a stretch at its end or start that has no pulse. Its lab times cover the rest only. When that stretch is 5 s or longer and the trigger was running, the stream is "not verified", and `not_verified` in `labclock.json` says from when to when (on the recorder's clock and in lab time). Until 1 January 2027 it read "meets" over the whole stream.

A recorder that starts before the trigger, or runs on after it stops, misses no pulse, and isn't marked down. The trigger starts at board time 0. When it stopped is read from the recording, never from the recorder being judged:

- `campy-box`'s log has the end of the camera pulses (`cameras_end` in `box/campy-box.events.jsonl`), and the sync line stops with them;
- without it, other things show that the trigger still ran at some time: the box's own stamps of the sync line (route a), the last trigger that a camera has a frame of (one that kept to the trigger; that its first trigger isn't certain doesn't matter here), and the pulses of the other recorders, or of the recorder's own next file. One that goes on for 5 s or more after the recorder's last pulse shows that its cable was out. When the cameras or the box's stamps end within 5 s of that pulse, the trigger is taken to have stopped then, and a note beside the verdict says so. Another recorder that ends there says nothing, since one cable can carry the sync line to both;
- with none of these, or only ones that had ended earlier (a camera unplugged halfway), a pulled cable and a stopped trigger look the same: a file that runs on for 5 s or more past its last pulse is "not verified", with that reason. When another program holds `campy-box`'s log, the reason says so: close it and run `campy-labsync` again.

A recorder left running into the next recording has that one's pulses in its file too. They are no part of this recording, and mark nothing down. When both recordings have the same sync seed (a `syncSeed` set in the config), nothing in the file says which pulses are whose: the stream is then "no match", with that reason, until the file is cut between the two.

How long the recorder ran comes from its own file: a `.wav`'s samples, or the sample numbers of an Open Ephys stream's continuous data. A file of these that a copy cut short makes the stream "no match", as any other that can't be read. A `.npy` or `.csv` of edge times doesn't say how long, nor does a Record Node that saved only events. Such a stream keeps its verdict, with a note when its pulses start or end 5 s or more from the trigger's.

**A camera's first trigger isn't certain** when the camera was not grabbing before the trigger started and `campy-align` had to place it. If it is one trigger off, every frame of that camera is one frame period off (16.7 ms at 60 fps), however good the box's clock is. So `campy-labsync` marks each of the camera's rows `unsure` and grades it "not verified", with the reason, unless `alignment.json` says the start is certain: the camera was grabbing before the trigger started, or its arrival times put it, without doubt, against a camera that was. The reason is one of:

- `campy-align` says the start could be off by one (`start_unsure`; [Aligning cameras after recording](sync.md#aligning-cameras-after-recording) says how it places them);
- it had no arrival times and assumed the camera started at trigger 1;
- no camera is known to have been grabbing before the trigger started, so trigger 1 is only the first trigger any camera has a frame for;
- `alignment.json` is missing, holds something `campy-align` doesn't write (a `start_unsure` that is neither true nor false, say), or describes another `aligned.csv` than the one in the camera's folder: run `campy-align` again;
- `alignment.json` was made from **other frame times** than those in the folder: an earlier recording's, when a second one was made in the same folder (`sessionFolder: False`) and only the first one's own files were moved away. Both recordings number their frames 1, 2, 3, …, so nothing else gives it away. `alignment.json` keeps a fingerprint of each camera's frame times (`frame_times_sha256`). When one camera's doesn't fit, no camera is graded by that file, since they were placed against each other. Run `campy-align` again, then `campy-labsync`. Until 29 December 2026 such a camera could be graded "meets" by the earlier recording's triggers.

An `alignment.json` from campy 2.14.0 or older has no fingerprint, so `campy-labsync` can't tell whether it is this recording's. The cameras keep the verdict they had, and each one that `campy-align` aligned gets a note beside it that says so. Running `campy-align` again settles it.

**A camera that ran at a slower rate of its own has no lab time.** Its frames are of no trigger pulse (one that took every other pulse is another matter: its frames have theirs), so `campy-align` doesn't align it ([Which cameras kept to the trigger](sync.md#which-cameras-kept-to-the-trigger)), and `campy-labsync` lists it as "no match", with both rates; the recording's status is then "problem". A camera that `campy-align` couldn't clear (`unconfirmed`), or that an earlier campy aligned without checking, is "not verified": its rows are marked `unsure`. A triggered camera with no `aligned.csv` at all is "no match" too, never left out. Before 28 December 2026 a slow camera could be graded "meets", alone or with every other camera slow as well.

**A RatCam's frames outside its SYNC pulses**, from before its first or after its last, are placed by the camera's own clock, at the rate of its pulses (`campy-align`'s `between_pulses` is 0 for them). Up to 2 s from a pulse they read `fit`, as the box's own fit does past its ends. Further off, as when the trigger cable comes off the camera, no pulse checks that clock: their rows read `unsure` and make the RatCam "not verified", with how many there are (`frames_far_from_pulses`). Its other frames still read `fit`.

When `session.json` has a `lab` block (a recording set up for the lab's database), it adds `lab.sync.labTime` to it, under its lock, keeping the rest: `{"status": "ok" | "not verified" | "problem", "file": "labclock.json", "at", "hostCheck": "agrees" | "37 s off" | "not cross-checked" | null, "streams": {name: verdict}, "dataDelayUs": {name: null}}`. `dataDelayUs` names each recorder; `null` means its data's own delay isn't measured (above). Without a `lab` block it leaves `session.json` as it is and says so, as `campy-ephyssync` does: a `lab` block marks a recording for the lab's database, so `campy-labsync` never makes one, and its result is in `labclock.json`. `--no-session` leaves `session.json` alone either way. When `session.json` can't be read or written (another program holds it open, or it is cut short), it says so, and that the result is only in `labclock.json`: close what holds the file and run it again. It exits 0 only when every stream meets its target (or is only reported) and nothing stopped it from adding `lab.sync.labTime`.

**It gives no stream lab time it can't stand behind.** Each stream then reads **no lab time**, with the reason, when:

- there is no `iobox-clock.json` (with the box's reason, when it left `iobox-clock.refused.json` instead);
- the file is for another recording (its `t0_board_us` or its sync seed isn't `sync.json`'s), or it doesn't say which recording it is for (it lacks one of the two: a file with no seed is for a recording with no sync line), or `sync.json` has no `t0_board_us` to compare (the trigger wasn't the box's board);
- its TAI offset isn't 37 s and valid;
- its lab time is 37 s off the PC's clock plus 37 s (the trigger's start in `session.json`): a box or grandmaster on UTC, not TAI. The PC's clock is only trusted to tell 37 s from 0: when it is more than 5 s off both, the check says it couldn't tell, and the box's lab time stands.

A recorder whose clock runs far from its stated sample rate (1,000 ppm or more: its file's rate is wrong) is still matched, up to `--max-rate-error` (3% by default), and the report says so. One further off isn't matched, and the report says to try a larger `--max-rate-error`.

**Tested on simulated recordings** (`tests/test_labsync.py`), with each file from its real writer where campy has one. That means `sync.json` and `trigger.json` from campy-acquire's, `aligned.csv` from campy-align's, and `iobox-clock.json` from the box's. The `.wav` is written by the test, since RECORDER writes those, not campy. Against the simulated truth, over 4 minutes with a board 12 ppm fast that wandered 3 µs, the lab times came out:

- within 0.3 µs for each camera frame's trigger;
- within 1.1 µs at the 99th percentile for audio at 25 kHz and Open Ephys at 30 kHz, and within 2.2 µs for audio that started 2 minutes late;
- the same across midnight TAI, with no step.

**What the grading by stretches finds** (simulated recordings of an hour, 27 December 2026):

| In the recording | Recordings | Off by more than the target | Of those, passed | Within the target, but failed |
|---|---|---|---|---|
| nothing wrong, all five kinds of recorder with a target | 598 | 0 | — | 0 |
| samples lost once, 30 µs to 1.6 ms | 144 | 129 | 0 | 2 |
| one bounced sync pulse, up to 4 ms late | 138 | 97 | 0 | 1 |
| one pulse late by up to 4 ms | 740 | 175 | 6 | 13 |

The six that passed were off by 1.2 times the target at most. The two under "samples lost" lost over 1 ms between two pulses: every row is right, but the samples between those two pulses aren't, so "fails" is the right answer. The other 14 were within a quarter of their target.

**What the step check finds** (22,500 simulated recordings of 2 hours through the real fit, 27 December 2026). In 60 recordings each, a step was found in:

| Where the clock steps | Size | Stamps scatter by 0.8 µs | by 5 µs | by 15 µs |
|---|---|---|---|---|
| where two segments meet | 50 µs | 100% | 100% | 13% |
| inside a segment | 50 µs | 100% | 93% | 0% |
| inside a segment | 100 µs | 100% | 100% | 38% |
| inside a segment | 500 µs, 2 ms | 100% | 100% | 100% |
| in a gap of a minute | 100 µs | 100% | 97% | 0% |
| in a gap of a minute | 500 µs, 2 ms | 100% | 100% | 100% |
| in a gap of 5 minutes | 500 µs | 100% | 100% | 0% |
| in a gap of 5 minutes | 2 ms | 100% | 100% | 100% |

At 15 µs of scatter the cameras miss their target anyway. With only 5 s of the recording after the gap, a step of 500 µs in a gap of a minute and one of 2 ms in a gap of 5 minutes were still found every time.

It called no honest recording a step without a gap or with one of a minute (7,500 of them, on crystals that wander, warm up, or change their rate by 5 ppm within two minutes). With a gap of 5 or 30 minutes it called 45 of 3,000 one, all on a crystal that changed by 5 ppm within two minutes: the streams that run through such a gap are "not verified" already, and their frames outside it then read `gap` too. How a box's crystal really behaves, and how its stamps scatter, is for bench test B4 to measure.

It doesn't find:

- a clock that steps and is back within about 16 s (for 2 ms; up to about 35 s for 100 µs). The times in between are wrong. The grading by stretches does find it when it bends the fit by more than a stream's target;
- many of the steps inside the fit's first or last segment, more than about 2 s from its join. After one in the first segment, everything later is off by the step. The grading finds those too, unless only the fit's very first or last edge is on the other side, or its first or last two are and the step is under about 35 µs (one late edge would look the same). A step just past the join is looked for with the 8 pulses nearest to it in the segment beside, since only one or two of the segment's own are on its far side. In simulated recordings of 2 to 5 minutes with a step of 25 to 45 µs that stayed, stamps scattering by up to 5 µs and 1 in 100 up to 45 µs late, it missed none of 5,000 anywhere in those segments and 1 of 5,000 within 4 pulses of the join (frames 30.5 µs off). Of 5,000 honest ones it called 26 over, or 3 without the late stamps;
- a step smaller than about 30 µs. The grading holds the cameras to 20 µs, and finds nearly all of those: of 600 steps of 25 to 40 µs that stayed, with stamps that scattered by up to 5 µs, it missed one. It called none of 480 honest hours over;
- a small step in a long gap: one of 100 µs in 5 minutes, or 500 µs in half an hour. Everything on one side of the gap is then off by that much;
- a clock dragged by up to about 3 ppm, which looks like a crystal changing its rate: 2 ppm for 1,000 s puts everything after it 2 ms off. Many small steps through most of a recording can pass the same way;
- a recorder that stopped sampling within its first or last 8 sync pulses, about 5 s: so few can each match a wrong pulse of the plan by chance. In about 4,700 simulated recordings with a pause of 0.5 to 90 s that ended up to 3 s past a join of the fit, the hardest place to see one, none read "meets".

What the grading finds reads "fails", and the rest passes. The other way round, a crystal that swings by 0.4 ppm and back every 2 minutes is taken for a step.

Each case of the lab clock's bench test B10 is reported as above:

- a sync line unplugged for 60 s, on the recorder and on the box's tap;
- the box in holdover;
- a late start;
- a midnight crossing;
- a wrong stated rate, 0.8% and 4.2% off;
- a missing `iobox-clock.json`;
- a box 37 s off, either refused by its own writer or on UTC.

**Not checked on real hardware:** no box exists yet. SpikeGLX's NI and OneBox streams need their edges exported to a `.csv` or `.npy` for `--stream` (campy has no SpikeGLX reader on `dev`), and probe streams need TPrime first. No recorder's data has been timed against its own sync input (above); a bench test for it is planned.
