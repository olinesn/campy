# Live electrophysiology from SpikeGLX

*Being built. What exists so far: the engine (`campy/ephyslive.py`), `campy-ephys bench`, which measures what it costs, the campy-session panel's **Live ephys** card, which shows it ([below](#in-the-panel-the-live-ephys-card)), and a live sorter trained on a Kilosort 4 sort, which can also find spikes with the templates themselves, below the threshold, and move them with the probe's drift ([below](#a-live-sorter-from-a-kilosort-4-sort)).*

A Neuropixels probe recorded by SpikeGLX can be watched live: a few channels scrolling like an oscilloscope, and its spikes, found by a threshold on every channel, as snippets, firing rates and a map of the probe. campy reads the probe's samples from SpikeGLX while SpikeGLX records them, and changes nothing in SpikeGLX.

It sorts spikes into units live, with templates trained on a Kilosort 4 sort of an earlier recording of the same probe (curated in phy or not). Spikes keep their waveforms in Kilosort 4's window, and a recording replayed through it gives exactly the spikes the live view showed, which is how the sorter is trained and checked.

## How SpikeGLX gives its samples

SpikeGLX's remote command server (Options > Command Server Settings > Enable; 127.0.0.1, port 4142), through its SDK ([SpikeGLX-CPP-SDK](https://github.com/billkarsh/SpikeGLX-CPP-SDK), the same one campy-session uses to start and stop SpikeGLX's runs):

- `fetch` gives a stream's samples from a sample number on, for chosen channels: a probe's AP or LF band, or a OneBox's channels. Reading on from where the last read ended misses no sample. SpikeGLX keeps a stream's last 8 s (2 s at the least, on a computer short of memory); asked for older samples, it refuses the read ("FETCH: Too late.") rather than give the oldest it still has.
- `fetch` with stream type −2 gives SpikeGLX's own filtered AP band, if its filtered buffers are turned on (IM Setup tab); they keep its last 0.5 s unless set longer there. campy doesn't turn it on, and filters the samples itself unless told to read that buffer (`--spikeglx-filter`).
- `getGeomMap` says where each site is on the probe, `getStreamI16ToVolts` how many volts each count is, and `mapSample` turns a probe sample number into a OneBox one through SpikeGLX's sync.
- The API finds no spikes and sorts none: that is campy's part.

SpikeGLX's own example measures 2 to 3 ms from a signal at the probe to a reaction to it, fetching all 384 channels in a loop. A Neuropixels probe's AP band is 384 channels × 30,000 samples a second × 2 bytes = 23 MB a second, what SpikeGLX writes to disk (23.1 MB/s measured on a Neuropixels 2.0 probe).

## What campy does with them

Each piece of samples, as it arrives (`campy/ephyslive.py`):

1. **Read** them from SpikeGLX with read-only calls only. The reader can't call anything that would start, stop or change SpikeGLX: it is given only the calls that read. If it falls more than 1 s behind (the computer busy), or further back than SpikeGLX keeps the samples, it skips to the newest samples in one jump and counts what it skipped, rather than fall further behind.
2. **High-pass** each channel: a 3rd-order Butterworth at 300 Hz, Kilosort 4's. Kilosort runs its filter forwards and backwards, which a live filter can't, since it would need samples that haven't come yet. This one runs forwards only, so a spike's trough comes up to 3 samples (0.1 ms) earlier than Kilosort's, and its shape is a little different.
3. **Take the median across channels off each sample** (common median reference). Kilosort does this before its filter, after taking each channel's mean over a 2 s batch off. Live there is no batch: the median of unfiltered samples jumps by tens of µV from one sample to the next with each channel's own offset and slow swings, and the high-pass would pass that into every channel. So here it comes after the filter.
4. **Find spikes.** A spike is a sample below −4.5 × its channel's noise, and the lowest on the sites within 50 µm of it from 1.5 ms before to 0.5 ms after.
   - **The noise** is the channel's median absolute value / 0.6745, measured every half second and followed over about 10 s.
   - **Why 1.5 ms before.** Filtered forwards, a spike swings below zero again about 1 ms after its trough, a third as deep or more. A large unit's swing would count as a second spike.
   - **What it loses.** A smaller spike within 1.5 ms after a larger one nearby is lost; telling those apart is a sorter's work.
5. **Keep each spike's waveform** on its 12 nearest sites on its shank (its own first; up to about 60 µm away on a Neuropixels 1.0 or 2.0 probe), in Kilosort 4's window: 61 samples, the trough at sample 20.
6. **Give each spike its unit:** with templates from a Kilosort 4 sort ([below](#a-live-sorter-from-a-kilosort-4-sort)), the unit it matches; otherwise, or when it matches none, −1 (a threshold crossing).
7. **Keep what a view shows:**
   - each millisecond's lowest and highest value of a few channels, for the last 5 s;
   - the last 10 s of spikes;
   - each channel's and each unit's rate;
   - their latest 30 waveforms.

Channels are numbered as SpikeGLX numbers the probe's AP channels, as Kilosort's `channel_map` is. A spike's sample number is on the probe's stream (SpikeGLX's count since its run started). A saved file's first sample is its `.meta`'s `firstSample`.

**The same samples give the same spikes, however they come in pieces.** The filter carries its state from one piece to the next, the noise is measured on fixed blocks of samples, and a sample is judged only once all 61 samples of its window have come. The tests check this with pieces of 13 ms, 50 ms and 0.5 s.

## Measuring what it costs: `campy-ephys bench`

```bash
campy-ephys bench --sdk <the folder holding sglx_pkg> --seconds 120 --json bench.json
campy-ephys bench --replay <run>_g0_t0.imec0.ap.bin --speed 0
```

It reads the probe (from SpikeGLX, or from a saved `.ap.bin` and its `.meta`, as recorded or as fast as it can with `--speed 0`) through the filter and the spike finder. Once a second it prints a line:

- the samples read, and how long each read took;
- how much of a core the filter and the spike finder use;
- spikes a second, how far behind SpikeGLX it is, and the samples skipped;
- the CPU this program and SpikeGLX use.

It runs at below-normal priority unless told otherwise (`--priority normal`).

**Measured so far,** with no SpikeGLX: a 10 s synthetic Neuropixels 2.0 recording (384 channels at 30 kHz, Gaussian noise, slow swings, 24 units), replayed as fast as it could on an Apple M-series Mac.

| Step, per 50 ms of samples | Time |
|---|---|
| High-pass, 384 channels | 4.8 ms |
| Median off each sample | 4.9 ms |
| Finding spikes | 3.3 ms |
| All, with the conversions | about 15 ms: 31% of one core per second of samples |

On the synthetic recordings of the tests (4 units on 96 sites, 8 µV noise, 180 µV spikes), every spike planted after the first half second was found, within 4 samples and 40 µm. Beyond them it found only noise crossing the threshold, fewer than 0.3 a second per channel.

**A real recording:** Kilosort 4's sample data, 45 s from a Neuropixels 1.0 probe recorded by the International Brain Laboratory (public; the file of Kilosort 4's tutorial). It was replayed as fast as it could, in 50 ms pieces, on one core of a cluster node's CPU.

| | |
|---|---|
| Spikes found | 91,406: about 2,000 a second across the probe; 345 of the 384 sites more than once a second |
| Noise (median absolute value / 0.6745) | 13 µV median (11.7 to 14.9 µV, 10th to 90th percentile of sites) |
| A spike's trough | −70 µV median |
| Filter and spike finder | 57% of one core per second of samples (more spikes than the synthetic recording, and a slower core) |
| Samples skipped, gaps | none |

**Against Kilosort 4,** on the same 45 s. Kilosort 4.1.7 sorted the recording on a cluster GPU with its default settings: 281 units, 135 of them labelled "good" by Kilosort, 138,147 spikes. A Kilosort spike counts as found live when a live spike is within 10 samples of it, on a site within 60 µm of its unit's peak site. Recall is measured for each good unit; precision is the share of live spikes (after the first half second) near any Kilosort spike.

| | |
|---|---|
| Good units' spikes found live (median of the 135 units) | 85% (25th to 75th percentile: 59% to 97%) |
| Units with a trough deeper than −100 µV at their peak site (47) | 98% |
| −60 to −100 µV (48) | 80% |
| −40 to −60 µV (36) | 40% |
| Shallower than −40 µV (4) | 16% |
| Live spikes near some Kilosort spike | 70% |
| Live trough minus Kilosort's spike time | 0 samples median; −3 to +3 (5th to 95th percentile) |

A unit's trough here is the median of the live-filtered signal at its peak site around Kilosort's spike times. As expected of a threshold, recall falls for units near the threshold (−4.5 × the 13 µV noise, about −58 µV), where Kilosort's template matching still finds them. These are the numbers a live sorter has to improve on: matching templates finds spikes below the threshold, and tells apart the 30% of live spikes that Kilosort doesn't place on a unit near them (noise crossings, or units Kilosort didn't keep). The same comparison is the yardstick for accuracy before any speed work.

**From a running SpikeGLX (on a test VM):** SpikeGLX v20260826 (API 4.1.3), the release on the Dell Pro Max Slim FCS1250, with no probe attached. It ran a simulated probe (below) playing the same sample recording, labelled as a Neuropixels 2.0 four-shank probe (NP2013, the rig's). The computer was a Windows 11 virtual machine with 8 cores of an Intel Core i9-14900. Numbers on the VM vary with the other VMs on its server, so take them as a first look, not the rig's numbers. 40 s of reading, in a `rig.py` job that came out clean (`RIG_CLEAN`).

| | |
|---|---|
| The live spikes against a replay of the same samples from the file | the same 55,997 spikes, none more on either side |
| One read: 50 to 60 ms of all 384 channels | 2.7 ms on average; `fetchLatest` of 50 ms alone took 1.8 ms median, 2.8 ms at the 95th percentile, 26 ms at most (4 channels: 0.9 ms) |
| Reads | about 16 a second (at most one every 50 ms); none skipped, no gap; at most 15 ms behind SpikeGLX |
| SpikeGLX's CPU | none while it ran no run; 14.5% of one core running the simulated probe (not writing files); 24.8% while campy read it, so about 10% of a core for the reading |
| campy's reader (reading, filtering, finding spikes) | 43% of one core |

Reading as soon as samples come (about 400 small reads a second) took SpikeGLX about 14% of a core and the reader 62%. So the reader asks at most every 50 ms.

**How the test ran a simulated probe,** with no hardware, by its settings files in SpikeGLX's `_Configs` folder (SpikeGLX's help: Simulated Probes):
- `imsimprobes.ini`: `[SIMPROBES]` `naddr=1`, `addr0=40, 1, 1, 1, <the file's path without .ap.bin>`;
- `improbetable.ini`: rows for slot 40 (a simulated slot), port 1 enabled;
- `mainapp.ini`: `[CmdSrv]` `enabled=true` on 127.0.0.1, port 4142;
- then `selectDevices("(40,1,1)")` and `startRun` through the API.

SpikeGLX takes the probe's part number from the file's `.meta`, so the `.meta` of a real recording with its size, length and checksum changed is enough.

**On the Dell Pro Max Slim FCS1250** (Intel Core Ultra 9 285), 17 November 2026: SpikeGLX v20260826 running a run by hand with its real Neuropixels 2.0 probe (NP2013) and OneBox. Its trigger was on TTL with the gate low, so nothing was written. campy read it for 2 minutes, read-only, in a `rig.py` job that came out clean (`RIG_CLEAN`).

| | |
|---|---|
| Read | 118 s of all 384 channels at 30 kHz; no gap, nothing skipped, at most 35 ms behind SpikeGLX |
| One read (about 67 ms of samples) | 5.7 ms on average |
| SpikeGLX's CPU | 17.1% of one core running with no reader; 22.0% while campy read it, so about 5% of a core for the reading |
| campy's reader (reading, filtering, finding spikes) | 38% of one core |
| Written to disk | nothing: SpikeGLX was not saving before or after, and its data folder stayed empty |

**With everything running** (17 November 2026, a ChronicRecord session on the Dell Pro Max Slim FCS1250): a 15-minute gate test (3 bouts, 4 cameras at 60 fps, the Pico, SpikeGLX recording its bouts) from the panel's *ChronicRecord session + live 3D (test)* experiment, which adds campy-live 3D tracking to the rig's session (3 animals, a 4-camera calibration) and draws the camera view with its 3D tile. The Live ephys card was open throughout.

| | |
|---|---|
| Cameras | 15,600 frames each: every one of the Pico's pulses (the Pico: 0 late, 0 lost, 0 stalls) |
| campy-live | every one of the 15,600 frame sets tracked, 0 skipped, 0 misaligned: 60 a second through each bout; frame to 3D 9.0 ms median, 11.4 ms at the 99th percentile, 13.1 ms at most (inference 5.3 ms) |
| The camera view | drew every result (about 60 a second); before, the session's view drew 15 frames a second with no 3D |
| The Live ephys card | 16 reads a second, 15 ms behind SpikeGLX, its reader 45% of one core; the camera frame it showed matched the view's |

Over Remote Desktop the view and the card show at most Remote Desktop's own frame rate (usually 30 a second).

## In the panel: the Live ephys card

With a `spikeglx:` section in its config (as ChronicRecord's has), the campy-session panel's page has a **Live ephys** card. An experiment whose `spikeglx.devices` names only OneBoxes, such as ChronicRecord's photometry-only one, has none: there is no probe for it to read. Neither has one whose **Probe** switch (the page's **Record** row) is off. **Show the probe live** opens it:

- an oscilloscope of the picked site and its 3 nearest, the last 2 s (each millisecond's lowest and highest);
- the last 10 s of spikes, by depth on the probe;
- a probe map of each site's spikes a second; a click picks a site;
- the picked site's last 30 spikes, their mean and its threshold, and the threshold to set, for every site or the picked one (2 to 20 × noise);
- the camera's frame, and a tick for each frame along the oscilloscope's top ([below](#each-spikes-camera-frame)).

**How it runs:**
- **A process of its own.** Showing the card starts `campy-ephys serve` at below-normal priority: the engine above, answering on a port of its own on 127.0.0.1, only with a key the panel gives it.
- **The panel passes the page's requests on to it** (`/ephys.json`, `/ephys-scope`, `/ephys-threshold`), with the page's own key and its checks.
- **It reads only.** It opens its own connection to SpikeGLX and uses only the read calls, so it can't start, stop or change anything, nor get in the way of the panel's own steps with SpikeGLX.
- **It stops** when **Hide** is pressed, when the page hasn't asked for 30 s (its tab closed), or when the panel ends. On Windows it is in the panel's job object, so it ends with it whatever happens. Ending by itself, it ends in order: no more requests, the reader's last read and the matcher's last piece finished, and only then its connection to SpikeGLX closed, so no thread is still inside SpikeGLX's library as the connection goes. A thread that hasn't finished after 10 s is said in its output, with where each thread was, and the process ends with exit code 3 without closing the connection. It loads its filter's library (scipy) before it starts reading: loaded by the reader on its first read, on a busy computer it could still be loading when a page that only looked in stopped asking, and the process aborted as it ended. A crash says where each thread was (Python's faulthandler), in the output the panel keeps (its last 100 lines); the card says how the process ended (a signal, an exit code) and its last line.
- **The page asks 10 times a second** for what came since its last ask: the scope's new bins, the new spikes, the rates, and the picked site's snippets; every 2 s also the probe's sites, noise and thresholds. That is a few kB to some tens of kB a second. Nothing else is fetched: the page works on a rig with no internet.
- **The traces scroll smoothly.** The oscilloscope and the spikes are drawn up to 30 times a second, at a time that moves at the samples' own rate, 0.3 s behind the newest sample, so there is always something to scroll into. (Drawn only when they came in, they jumped in 200 ms steps.) The probe map and the snippets are drawn with each answer. A tab out of sight draws nothing.
- **What the status line counts:** samples the reader skipped because it fell behind: more than 1 s, or further back than SpikeGLX keeps them, when SpikeGLX refuses the read (above; it doesn't say how many of the skipped samples it no longer had). Either way the reader goes on from SpikeGLX's newest samples in one jump, so a hold-up leaves one gap in what it read.
- **Before SpikeGLX runs** (or between runs) the card says it is waiting. A new run starts the view again.

Checked in the tests (`tests/test_panel.py`) with a stand-in SpikeGLX: the card's data comes through the panel, the scope and threshold reach the process, only read calls reach SpikeGLX, and the process ends with **Hide** and, cleanly (exit code 0), when the page stops asking; `tests/test_ephyslive.py` checks that the connection is closed only once a read that was under way has returned.

## Each spike's camera frame

In ChronicRecord sessions the OneBox records the Pico's camera pulses (its XD0 word, bit 2), on the same clock as its other channels, and SpikeGLX keeps the probe and the OneBox in step with its own sync. So with each read of the probe, the reader also reads the OneBox's XD0 channel alone (read calls only) and:

1. **Finds the camera pulses.** A pulse after more than 1 s with none is a bout's first.
2. **Numbers them.** A bout's first pulse is frame *n*, where *n* is the Pico's count of camera pulses so far: `pulses` in `chronic_control.py`'s `status.json`, which counts every pulse of the bouts already ended. Each pulse after it in the bout is one more. That is campy's frame number, since each camera takes one frame a pulse from the recording's first.
   - **The count is taken only from a read made while it stood still.** The reader reads `status.json` every 0.25 s and places each read on the OneBox's clock, between SpikeGLX's sample counts just before and just after it. A bout takes the newest read made at least 2 s after the bout before ended (`chronic_control.py` rewrites its status every second) and at least 0.1 s before one of this bout's own pulses (so the count can't have this bout in it yet).
   - **So a reader that fell behind can't misnumber a bout.** Before this, the reader read the count when it came to the bout's first pulse. A reader held up past the bout's end (the computer busy; SpikeGLX keeps 8 s of samples) read a count that had the bout in it already, and numbered the whole bout from the next bout's first frame, with no warning. Bouts with less than about 7 s of camera time could be misnumbered this way on the rig. The test stand-in did it once on CI (272 for 212).
3. **Gives each spike its frame:** the last pulse's before it, within a frame period, or none (−1) between bouts. A probe sample becomes a OneBox sample through SpikeGLX's own sync (`mapSample`, once a read).

What this means:
- **A bout already under way** when the card was opened has no frame numbers. They come from the next bout's first pulse.
- **A bout with no such read has no frame numbers either (−1)**, rather than wrong ones. That happens when the reader was held up from 2 s after the bout before's end until after this bout's end, or when SpikeGLX no longer had some of the bout's samples (then the rest of that bout has none).
- **After a stall SpikeGLX still has the samples for** (this computer busy for over a second, but less than the 8 s SpikeGLX keeps), a bout keeps its frame numbers, and each camera pulse is counted once. After a stall of more than about 4 s, the spikes of the first 0.2 to 0.3 s can have none (−1) while the reader catches up on the OneBox, 2 s of samples a read. Before this, the reader could take such a stall for a new SpikeGLX run: it counted the camera pulses of a second or more twice, and the rest of the bout had no frame numbers (−1). No spike was given a wrong one, and the next bout was numbered as usual.
- **After a hold-up longer than SpikeGLX keeps samples** (8 s, 2 s at the least), SpikeGLX refuses the OneBox read ("FETCH: Too late."), as it does the probe's. The reader then goes on from the OneBox's newest samples in one jump, as the probe's reader does, and counts the time it skipped (`skipped_s` in the camera's status). The pulses it skipped can't be counted, so the rest of a bout under way when it went on has no frame numbers (−1). The next bout is numbered as any bout is. Before this, the reader kept asking for the samples SpikeGLX no longer had and was refused every time: it found no camera pulse for the rest of the run, and every spike's frame was −1 from then on.
- **After SpikeGLX stops its run and starts another while the reader is held up,** so that the reader never sees it stopped, the reader still finds the new run: SpikeGLX's sample count is below where the reader had got to. The view starts again on it, and its bouts are numbered as any are (one already under way has no frame numbers). The spikes of the last read before the hold-up can have none (−1). By SpikeGLX's source, stopping a run takes 2 s or more, so this needs a hold-up at least that long, or (not seen, only read in the source) a new run started by a program at the moment the old one ends. Before this, the reader showed nothing until the new run had come as far as the old one, then gave its spikes wrong frame numbers for the rest of that bout.
- **After a quiet of less than about 2.5 s between bouts, a bout's first pulses wait** for a read 2 s after the bout before's end. Until then they have no frame numbers (−1), and the card says it is waiting; once the read comes, those pulses get their numbers too, though spikes already passed on keep −1. With `chronic_control.py`'s default settings the camera is quiet for 15 s or more between bouts.
- **With the panel's Video switch off** there are no camera pulses, so the card counts no frames: its spikes have none (−1), and its status line no frame or bout. Switching Video on or off starts an open card again.
- **The Live ephys card** shows the current frame and bout in its status line, and a tick for each frame along the top of its oscilloscope.
- **The panel tells the reader where to look:** the OneBox is `spikeglx.stream`'s (the one with the gate's TTL), and the Pico's `status.json` is the `pico:` section's.
- **It costs** one more read (one channel) and one `mapSample` call each read, and every 0.25 s a read of `status.json` between two sample-count calls.
- **It's approximate:** a camera that drops a frame is one off from then on, live. The recording's exact timeline stays `campy-align`'s and `chronicrecord/sync_match.py`'s.

Checked in the tests on simulated time, with the stand-in SpikeGLX's OneBox (camera pulses in bouts) and the Pico's `status.json` written by `chronic_control.py`'s own code as the board reports each bout's end:
- every spike's frame equals the frame worked out from the pulses' plan;
- a bout under way at the start gets none, and spikes between bouts get none;
- a reader held up across the Pico's next write numbers the bout from the count read before it began; held up through the whole bout, it gives none; held up past SpikeGLX's buffer in the middle of a bout, it gives the rest of that bout none. No spike or pulse gets a frame that isn't its own, except just before a stall longer than SpikeGLX keeps samples: the spikes of the last few milliseconds before it can get a frame number that is 1 too low (in simulated runs for up to 8 ms, and once up to 2 too low for 33 ms);
- a reader held up past SpikeGLX's buffer (the stand-in's 4 s), between bouts or in one, is refused as SpikeGLX refuses it, goes on from the newest samples, and numbers the next bout from its first pulse; so too when the refusal is said otherwise;
- a SpikeGLX run stopped and started while the reader is held up, between two reads or between the probe's and the OneBox's, gives no sample a frame that isn't its own, and the new run's bout is numbered from its first pulse;
- after a short quiet, a bout's first pulses wait, then get their numbers;
- the panel passes the OneBox and the Pico's status on.

Not yet tried with the rig's own OneBox and Pico.

## A live sorter from a Kilosort 4 sort

`campy/ephyssort.py`. Templates are trained on a recording of the same probe that Kilosort 4 sorted, then each live spike is matched to them.

```bash
campy-ephys train --replay <run>_g0_t0.imec0.ap.bin --phy <Kilosort's output folder> --out templates.npz [--span 0:600]
campy-ephys evaluate --replay <run>_g0_t0.imec0.ap.bin --phy <Kilosort's output folder> --templates templates.npz --span 600:900 [--match learned]
```

**Training.** The recording is replayed through the live filter and spike finder, exactly as live.
1. **Labels:** each live spike near a spike of a kept unit (within 10 samples, on a site within 60 µm of the unit's peak site) takes that unit. The kept units are those labelled `good` or `mua`: phy's labels if the sort was curated (`cluster_group.tsv`), else Kilosort's (`cluster_KSLabel.tsv`); `--labels` changes them. Units labelled `noise` in a curated sort get templates too, but only to compete for spikes: what they match stays unsorted, and the card doesn't list them (`--compete`).
2. **Templates:** each unit's template is the median of its spikes' waveforms at Kilosort's spike times, on its 32 nearest sites (a spike's whole footprint), as the live filter shapes them. Kilosort's own templates are whitened and filtered forwards and backwards, so they are not what the live view sees. A threshold's spike is compared on the 12 nearest of them, the sites a spike keeps.
3. **Acceptance:** each unit gets how far its own spikes fall from its template: the 99th percentile of their distances (`--accept-q`).
4. **For matching** ([below](#spikes-found-by-the-templates-below-the-threshold)): the whitening, the templates again in the whitened samples, and each unit's threshold, learned by replaying the training span once more with the templates matched. This replay takes longer than the first: with numba, 1.4 to 1.7 s per second of recording on one core of a cluster node (7 minutes for a 240 s span of a 384-channel probe with 437 templates). `--no-whiten` and `--no-learn` leave these out. The units are saved in their order on the probe, which the matcher's work goes by, and so is where each site is, which following the probe's drift needs ([below](#following-the-probes-drift)): a templates file trained before that can't follow it, so train it again.

**Sorting live.** Each spike is compared with the units whose sites include its channel, on the sites they share. The template is scaled to the spike (0.5 to 2 times), and the distance is the residual per sample, divided by each site's noise. The spike takes the closest unit if it is within that unit's acceptance, and stays unsorted (−1) otherwise.

**Using it on the card:** give the config's `spikeglx:` section `templates: <the .npz>`. The card then colours each spike by its unit, lists the busiest units with their rates (a click shows a unit's last 30 spikes), and says what share of spikes it sorted. A `mua` unit is listed as such.

**Matching on the card:** add `match: learned` to the same section, and the card's reader finds spikes with the templates too, below the threshold, each unit at the threshold learned in training ([below](#spikes-found-by-the-templates-below-the-threshold)). A number (`match: 8`) sets one threshold for every unit instead. It's off by default (`match: 0`, or left out), and needs `templates:`; a value the panel can't use stops the config when it opens, with what it takes.

```yaml
spikeglx:
  templates: D:/sorts/<probe>/templates.npz
  match: learned
```

The status line then says how the matcher keeps up: how busy its thread was in the last second, how far behind it is, and how many seconds of samples it left unmatched (its threshold spikes went out unsorted then).

On a multi-shank probe the card matches each shank in a thread of its own, at the same time, with the same spikes as matching the whole probe at once ([below](#a-multi-shank-probes-shanks-side-by-side)). `split: serial` matches them one after another instead, and `split: whole` the whole probe at once.

### Templates from a recording session: `campy-ephys templates`

`campy/ephystemplates.py` does the whole of it from a session's folder, on the PC that recorded it:

```bash
campy-ephys templates --session <recording folder> --out <folder> --kilosort-python <Kilosort 4's python>
```

1. **The probe's bouts, joined.** A ChronicRecord session has one SpikeGLX file per bout (the Pico's gate: `<run>_g0_t0`, `_t1`, ...). They are joined one after the other, in SpikeGLX's order, into `<probe>.joined.ap.bin`, with its `.meta` (the first bout's, with the joined file's size and length) and `.bouts.csv` (where each bout starts in it). By default it takes the session's first 20 minutes (`--minutes`; 0: all of it). A bout SpikeGLX didn't finish is left out, and the joining stops at a bout whose probe settings (its sites, `imroTbl`) differ from the first's. Each join is a step in the signal, so a few spikes may be found at each one, by Kilosort and live alike.
2. **Kilosort 4,** in an environment of its own (`--kilosort-python`), at low priority, with its defaults and the probe's layout from the `.meta` (its sites, across its shanks). Its output, phy's files, goes in `kilosort4/`.
3. **Training** (`campy-ephys train`, [above](#a-live-sorter-from-a-kilosort-4-sort)) on the joined file's last 240 s (`--span`): the newest, nearest the sessions that follow. The span is held in memory, about 46 MB a second of a 384-channel probe.

It writes only in `--out`: the joined file, `kilosort4/`, `templates.npz` and `templates.json` (what it did), then prints the lines for the panel's config. A step whose output is already there is skipped, so a run that stopped goes on from where it was; delete `--out` to start again. Run it when nothing records: Kilosort holds the GPU for minutes. To curate the units first, open `kilosort4/` in phy, then run `campy-ephys train` on the joined file, as above.

**Kilosort 4 on the Dell Pro Max Slim FCS1250:** a conda environment of its own, `kilosort4` (Python 3.11, Kilosort 4.1.7, torch 2.11.0 with CUDA 12.8, the build campy-live's environment runs on its RTX 2000 Ada). Installed on 18 November, under the rig lock.

**Run on that PC (18 November), on a session recorded with its probe on a bench, not implanted:** 4 bouts (2.5 s, 257 s, 27 s and 27 s) of its Neuropixels 2.0 four-shank probe (384 channels), under the rig lock, with nothing recording:

| Step | Time | Note |
|---|---|---|
| Joining the 4 bouts (7.2 GB, 313 s) | 26 s | |
| Kilosort 4 | 5.8 min | 17.9 GB of memory, 2.6 GB on the GPU; drift correction and spike detection take 80% of it |
| Training on the last 240 s | 6.2 min | the replay 1.6 min, learning the thresholds 3.9 min |
| All of it | 12.2 min | |

Kilosort's time grows with the minutes joined (20 by default); the training's doesn't (its 240 s).

- **A probe that isn't in a brain still gives "units".** Kilosort found 119 in the bench recording (29 it labelled good, 90 mua; 237,047 spikes, about 760 a second), and the training made templates for 117 of them. They are noise and interference, not neurons. So make templates only from sessions with the probe implanted, and look at Kilosort's units in phy before training (`campy-ephys train --phy` on the curated folder): Kilosort's "good" label alone doesn't tell a neuron from noise.

**Checked on Kilosort 4's sample recording** (45 s, Neuropixels 1.0; Kilosort 4.1.7, its labels, not curated). Trained on the first 30 s, evaluated on the last 15 s against Kilosort's sort there, for its good units:

| | Templates for good units only | Good and mua units (the default) |
|---|---|---|
| Units with a template | 129 of 135 good | 275 of 281 (132 good ones reported) |
| A unit's Kilosort spikes found live and given to it (median per unit) | 68% (25th to 75th percentile: 31% to 91%) | 58% (26% to 86%) |
| The spikes given to a unit that are its (median per unit) | 61% (39% to 89%) | 86% (59% to 96%) |
| Live spikes of a good unit given that unit | 91% | 86% (4% left unsorted) |
| Live spikes of no good unit given one anyway | 42% | 10% |
| Time to sort, per spike (one core of a cluster node) | 151 µs | 303 µs |

The first column was measured when templates came from the live spikes Kilosort's spikes matched; they now come from Kilosort's spike times, so units that rarely cross the threshold have one too (the second column).

So the mua units' templates are what keeps their spikes, and noise crossings, from being taken for good units. With the 95th percentile as acceptance instead of the 99th, the spikes given to a unit that are its rose to 89%, and the share of its spikes found and given to it fell to 59%. On synthetic units in the tests (pairs on nearly the same sites, told apart by shape or footprint), nearly every spike the spike finder found went to its unit.

**What limits it:**
- **What the spike finder misses.** It finds 85% of good units' spikes (above), and few of the units near its threshold, where Kilosort's template matching still finds them: the lower quartile of units is under 30%. Matching the templates finds them ([below](#spikes-found-by-the-templates-below-the-threshold)).
- **Drift:** the threshold's spikes are sorted with the templates where training left them; the matcher's templates follow the drift ([below](#following-the-probes-drift)). Train again after a move of more than about 40 µm (between sessions, say).
- **Only the sort's units.** Units the sort didn't keep stay unsorted.
- **Collisions.** Two spikes within 1.5 ms of each other nearby are one live spike, sorted as the bigger.
- **Speed.** At about 280 µs a spike, 2,000 spikes a second would take about half a core. Speed work comes after accuracy (below).

### Spikes found by the templates, below the threshold

With `--match learned` (`campy-ephys evaluate` and `campy-ephys serve`), the templates find spikes themselves, as Kilosort 4 does, so a unit whose trough rarely crosses the threshold is still found. `--match` with a number sets one threshold for every unit instead.

- **The samples are whitened as Kilosort 4 whitens them** (for matching only: the card's waveforms stay as filtered). Each channel is whitened with the covariance of its 32 nearest sites, measured on the training span. Activity that spreads across many sites, such as neurons further from the probe, then no longer looks like a template's spike.
- **Matching.** Each unit's template is slid along the whitened samples (a matched filter, in the frequency domain). Its score at each sample, in noise units (z), says how much of the data the template explains there.
- **Taking spikes away.** The highest score above its unit's threshold is a spike. Its template, at its fitted size, is taken away, and the rest is looked at again, up to 3 times. Nearby units that spike within 0.67 ms of each other are fitted together, up to three, so that one unit's template doesn't take in the others' spikes. Taking a spike away updates the scores through the templates' cross-correlations, as Kilosort does, so nothing is matched twice.
- **Each unit's threshold is learned in training.** The training span is replayed with the templates matched from z 6. Each unit's template spikes are paired one to one with its Kilosort spikes (within 10 samples), and its threshold is the one where F1 is highest: F1 counts both the share of its Kilosort spikes found and the share of its template spikes that are its. One threshold for every unit doesn't work: on a real recording, z 7 gave out three times Kilosort's spike count, mostly to small units.
- **Which unit, when two fit about as well.** Units near each other that peak within 0.67 ms compete for the spike: each counts how well its template explains it (z²/2, the log-likelihood of its fit) plus the log of how often it fired in training. So where two templates fit a spike about equally, it goes to the unit that fires more (Bayes' rule, with each unit's rate as its prior). Without it, a unit that rarely fires took a busy neighbour's spikes at such near-ties.
- **The templates follow the probe's drift** ([below](#following-the-probes-drift)).
- **The threshold's spikes** that no template spike explains (within 10 samples, on its sites) stay as unsorted crossings.
- **The same spikes however they come.** A sample is judged once all it needs has come, so a recording replayed in 50 ms pieces or 1 s pieces gives the same spikes.
- **How it's fast enough** (the same spikes as the first, slower version, on both recordings below):
  - **Scores:** each template is 8 shapes in time with a weight on each of its sites. For a group of about 12 neighbouring units at once, their weights times their channels' transforms is one matrix product, done in whole 2,048-sample blocks.
  - **Candidates:** only samples above their unit's threshold are looked at, and the search for another unit's spike at once is skipped where no unit near it peaks.
  - **The judging loop** (look again, fit, take away) is compiled with numba when numba is installed (`pip install numba`, or campy's `fast3d` extra). It gives numpy's spikes, sizes and scores to the last bit (the tests hold it to that), and `CAMPY_NUMBA=0` turns it off.
  - **Threads:** `--threads N` works the scores out in N threads (the same spikes). Four saved only about a fifth of the scores' time on a cluster node: each group's product is small.
- **Live (`campy-ephys serve`, the card), the matcher runs in a thread of its own** beside the reader, so the two use two cores: its matrix products, transforms and numba's loop let the reader's thread run meanwhile. Spikes reach the view in order, a little later (as they already did, once both finders had judged them).
  - **It never holds the reader up.** A piece that would put the matcher more than 2 s behind goes out with its threshold spikes unsorted, and the matcher starts again after the gap.
  - **The card's health** (`matcher`, and `matcher_busy`: the share of the last second its thread spent matching) says how far behind it is, how busy, and how many pieces it skipped. The card's status line shows them.

**Checked against Kilosort 4** on two recordings (each probe 384 channels), trained on one span and tested on a later one:
- Kilosort 4's sample recording: 45 s, Kilosort's own labels;
- a 63-minute recording sorted by Kilosort 4 and curated in phy (194 good, 61 mua and 282 noise clusters);
- that recording's second probe. Its first Kilosort sort looks split by Kilosort's own drift estimate. Sorted again without drift correction, it agrees with the live sorter about as well as the first probe's sort does ([below](#the-curated-recordings-second-probe)).

For good units, each unit's Kilosort spikes and the spikes given to it are paired one to one; the table gives the median per unit, with the 25th to 75th percentile in brackets:

| | Kilosort's sample (trained 0–30 s, tested 30–45 s) | Curated recording (trained 60–300 s, tested 700–760 s) |
|---|---|---|
| **Threshold's spikes, sorted:** found / right | 58% (26–86%) / 87% (65–98%) | 17% (5–41%) / 32% (7–75%) |
| **Matched, z 7 for every unit:** found / right | 94% / 77% | 82% / 12% |
| **Matched, each unit's threshold, not whitened:** found / right | 87% / 89% | 55% / 45% |
| **Matched, each unit's threshold, whitened:** found / right | 95% (86–99%) / 96% (89–100%) | 75% (45–92%) / 80% (56–95%) |
| **… near ties to the unit that fires more, and the templates following the drift (the default):** found / right | **95% (86–99%) / 96% (88–100%)** | **76% (50–93%) / 81% (55–95%)**, replayed from 5 minutes before, as live; 40 minutes after training (2,400–2,460 s), 71% (46–94%) / 81% (56–95%), where the templates left in place got 63% / 77% ([below](#following-the-probes-drift)) |
| Spikes given to good units a second, whitened (Kilosort's) | 1,362 (1,389) | 2,008 (1,931) |
| One core of a cluster node, per second of recording, whitened, with numba (without) | 0.59 s (0.87 s) | 0.71 s; following the drift, 0.74 s against 0.72 s without (another node) |
| One core of the Dell Pro Max Slim FCS1250 (Intel Core Ultra 9 285), with numba (without) | 0.49 s (0.70 s) | 0.59 s, the whole probe at once; its shanks side by side, following the drift, 0.30 s (0.67 s of CPU) ([below](#following-the-probes-drift)) |

"Found" is the share of a unit's Kilosort spikes found and given to it; "right" is the share of the spikes given to it that are its.

The curated recording is the harder one: 40% of its good units are at 80% or more on both (the default, at 700–760 s), against 80% of those in Kilosort's sample. Small units do worst there: of the units whose trough is under 40 µV, 11% are; of those over 100 µV, 54%. Where its spikes differ from Kilosort's, and why: [below](#where-its-spikes-differ-from-kilosort-4s).

**What limits it:**
- **Speed.** Matching takes 0.6 to 0.7 s of one core of a cluster node per second of a 384-channel probe with numba, and about 0.9 s without. On the Dell Pro Max Slim FCS1250 it took 0.49 s with numba and 0.69 s in the panel's own environment, which had no numba (18 November, Kilosort's sample replayed as fast as it could be, under the rig lock, the same spikes every way). numba went into the panel's environment that night (numba 0.68.1 and llvmlite 0.50.0; pip changed nothing else, numpy stayed 2.5.4), and the card's matcher there then took 0.48 s, with the same 54,413 sorted spikes and the same accuracy.
- **Live, at the recording's own pace** (the same PC and recording, 20 s replayed as SpikeGLX would give it, under the rig lock):

| | Reader's thread | Matcher's thread | Behind at most | Pieces skipped |
|---|---|---|---|---|
| Matcher in the reader's thread, numba | 88% of a core | (the same) | none | none |
| Matcher in its own thread, numba | 37% | 53% | 0.06 s | 0 |
| Matcher in its own thread, the panel's environment (no numba) | 41% | 80% | 0.25 s | 0 |
| Matcher in its own thread, the panel's environment with numba (since 18 November, 9:58 PM) | 37% | 52% | 0.06 s | 0 |

  In its own thread the matcher keeps up even without numba; with numba, which the panel's environment now has, it is busy about half the time. On a cluster node's slower cores, in the reader's thread it couldn't keep up (20 s of samples took 29 s), and without numba it fell 2 s behind and skipped a fifth of the pieces.
- **Not tried on the card yet:** the panel passes `--match` with `spikeglx.match`, but the ChronicRecord probe has no templates from a sort of its own recordings yet.
- **Many probes on one PC.** The Dell Pro Max Slim FCS1250 (Intel Core Ultra 9 285, 24 cores) matched up to 8 probes at once and kept up, once each reader's math library ran on one thread. That's how the panel starts the card's reader since this change. Each simulated probe was a reader process of its own, as the card runs it: Kilosort's sample (384 channels, 275 templates) replayed at the recording's pace for 20 s, each from another point in it, all starting together, the templates matched in their own thread (numba, the panel's environment), at below-normal priority, under the rig lock (18 November):

| Probes at once | 1 | 2 | 3 | 4 | 6 | 8 |
|---|---|---|---|---|---|---|
| **One math thread each:** matcher busy (mean) | 50% | 53% | 55% | 58% | 64% | 72% |
| … matcher behind at most | 0.06 s | 0.06 s | 0.13 s | 0.13 s | 0.13 s | 0.13 s |
| … CPU, whole PC (of 24 cores) | 5% | 10% | 14% | 22% | 31% | 45% |
| **The math library's default threads** (the card before this change): matcher busy | 77% | 95% | 99% | 99% | 71% | 76% |
| … matcher behind at most | 0.13 s | 0.44 s | 2.0 s | 2.0 s | 1.9 s | 2.0 s |
| … pieces left unmatched (all probes) | 0 | 0 | 269 | 728 | 67 | 40 |
| … reader's own thread busy | 39% | 47% | 61% | 83% | 99% | 99% |

  The same test on a heavier recording, 90 s of the curated NP2013 one (384 channels, 437 templates; its probes from 690 s on):

| Probes at once | 1 | 2 | 3 | 4 | 6 | 8 |
|---|---|---|---|---|---|---|
| **One math thread each:** matcher busy (mean) | 58% | 60% | 63% | 66% | 76% | 86% |
| … matcher behind at most | 0.06 s | 0.13 s | 0.13 s | 0.13 s | 0.13 s | 0.25 s |
| … CPU, whole PC | 5% | 10% | 15% | 20% | 33% | 49% |
| **The math library's default threads:** matcher behind at most | 2.0 s | 2.0 s | 2.0 s | 2.0 s | 1.8 s | 1.8 s |
| … pieces left unmatched (all probes) | 17 | 137 | 519 | 903 | 62 | 39 |

  With one math thread no piece was left unmatched on either recording: 8 probes kept up, the busiest matcher at 91% of its time with the curated one. Each probe used 0.9 to 1.4 cores (reader and matcher). With the default threads, the curated recording's matcher fell 2 s behind with a single probe. Left at its default, the math library spread a single probe's small matrix products over 3.5 cores, and its matcher was slower for it. From 3 probes the matchers fell 2 s behind and left pieces unmatched, and from 6 the readers' own threads were busy 99% of the time, close to falling behind SpikeGLX. `campy-ephys serve` started by hand keeps the default: set `OPENBLAS_NUM_THREADS=1` (and `OMP_NUM_THREADS`, `MKL_NUM_THREADS`) before it to do the same.
- **Harder recordings.** On the curated recording, a quarter of good units have under 45% of their Kilosort spikes found, and a quarter have under 56% of what they're given right. Where its spikes differ from Kilosort's, and why: [below](#where-its-spikes-differ-from-kilosort-4s).
- **Drift:** followed as one shift for the whole probe ([below](#following-the-probes-drift)).

### Following the probe's drift

A probe moves a few micrometres in the brain over an hour, and its units' footprints move with it across the sites. Templates trained at the start then fit less well. On the curated recording (trained at 60–300 s), the share of good units' spikes found fell from 77% at 700 s to 64% at 1,500 s and at 2,400 s, while Kilosort's own estimate of the drift went from about 0 to 4 µm. Templates trained just before 2,400 s found 77% there again. So the matcher follows the drift, as Kilosort 4 corrects it, but live:

- **Measured from the units' own spikes, every 30 s.** Each unit's strong spikes of the last 60 s are averaged: those found alone, in the first pass, at 1.5 times its threshold or more, so nearly all of a unit's spikes, not only those that happen to fit its template. The drift is the one shift up or down the probe, for all the templates, that best fits those averages, each unit weighted by its spikes. Each measure is a step from where the templates are (Gauss-Newton), so a large drift is caught up with over a few measures. It needs 10 units with 20 such spikes each; with fewer, the templates stay where they are.
- **The templates are moved, not the samples.** Each template, as filtered, is interpolated across its sites to where the shift puts it, with Kilosort 4's kriging (a 20 µm kernel). The change, whitened as the samples are, is added to the template as trained, so at 0 µm it is the trained template, to the last bit. Kilosort moves its data instead. Done to the live samples, that interpolation smooths them: with no drift to correct, it alone lowered the share found at 700 s from 77% to 67%.
- **One shift for the whole probe,** as Kilosort 4 does by default.
- **The same samples give the same spikes,** however they come. The templates move at fixed samples (every 30 s, counted from the stream's first sample). Before each move, the template spikes up to 0.1 s before it are judged, and the move is measured from them, to 0.01 µm.
- **On a multi-shank probe matched shank by shank** ([below](#a-multi-shank-probes-shanks-side-by-side)), each shank gathers its own units' strong spikes. At each measure, every unit's part of the fit is put together in the templates file's order, which gives the one shift, and every shank's templates move by it. So the moves and the spikes are the same as matching the whole probe at once. campy's tests check both on a synthetic four-shank probe whose units move 30 µm.
- **On the card,** the status line says how far the templates have moved. `--no-drift` (`campy-ephys evaluate`, `serve`) keeps them where training left them.

**On the curated recording** (templates trained at 60–300 s). Each test span was replayed from 5 minutes before it, as the matcher would have run live, so the measure had caught up. Good units, the median per unit, and pooled over all their spikes:

| Tested at | Kilosort's drift since training | Measured live | Found: left / following | Right: left / following | Pooled found and right: left → following |
|---|---|---|---|---|---|
| 300–360 s | 0.5 µm | 0.9 µm | 78% / 78% | 76% / 76% | 86%, 82% → 86%, 82% |
| 700–760 s | 1.7 µm | 2.1 µm | 78% / 76% | 81% / 81% | 85%, 81% → 86%, 81% |
| 1,500–1,560 s | 3.8 µm | 3.3 to 4.4 µm | 64% / **71%** | 78% / 79% | 76%, 78% → **83%, 80%** |
| 2,400–2,460 s | 4.4 µm | 4.8 to 5.1 µm | 63% / **71%** | 77% / **81%** | 78%, 81% → **84%, 80%** |
| 3,600–3,660 s | 4.1 µm | 4.6 to 5.4 µm | 71% / 71% | 78% / 77% | 80%, 80% → **84%, 80%** |

- **It recovers most of what the drift costs.** Templates trained again just before 2,400 s (on Kilosort's sort there) found 77% (median; 87% pooled). Following the drift, with no new sort, got 71% (84% pooled), from 63% (78%).
- **Moving the templates by Kilosort's own estimate** gave about the same (71% and 81% at 2,400 s), so the live measure is as good as Kilosort's for this.
- **Where there is little drift** (300 and 700 s) it changes little either way.
- **Through `campy-ephys evaluate` on 2,160–2,460 s** (the measure catching up from 0 in its first three moves: 3.2, 4.4, then 5.4 µm): 69% found and 79% right, against 63% and 76% with the templates left where they were; 83% and 80% pooled, against 76% and 79%.
- **What it costs:** on one core of a cluster node (the curated recording, 700–760 s, the same node for each), the matcher took 0.74 s per second of recording following the drift, against 0.72 s with `--no-drift` and 0.72 s before any of this. Each measure and move takes about 0.3 s of the matcher's thread every 30 s: 0.1 s to measure, 0.2 s to move the templates and work their cross-correlations out again (from the templates' 8 shapes in time: 0.05 s on an Apple M-series Mac, ten times faster than before). That is well within the 2 s the matcher may fall behind. Setting it up when the matcher starts takes 0.9 s.
- **On the Dell Pro Max Slim FCS1250** (29 November, under the rig lock), as the Live ephys card runs it: shanks side by side, one math thread, numba, the panel's environment. It used the curated recording's 437 templates with their sites and its 90 s piece, as in the probes-per-PC tests ([below](#a-multi-shank-probes-shanks-side-by-side)). Each way twice, taken in turns:

| | Drift following off | On |
|---|---|---|
| One probe flat out: matcher, a second of recording (its CPU) | 0.29 s (0.65 to 0.67 s) | 0.30 s (0.65 to 0.67 s) |
| 8 probes at the recording's pace, 75 s each: matcher busy (mean) | 45 to 48% | 46 to 47% |
| … matcher behind at most | 0.13 s | 0.19 to 0.25 s |
| … CPU cores a probe (reader and matcher); whole PC | 1.36 to 1.45; 49 to 53% | 1.41 to 1.44; 51 to 52% |
| 8 probes beside campy-live's 3-camera rig check: matcher busy | 62 to 63% | 68 to 69% |
| … matcher behind at most | 0.30 to 0.33 s | 0.45 s |
| … CPU cores a probe; whole PC | 1.81 to 1.82; 77 to 80% | 1.94; 82 to 84% |
| … campy-live: frames skipped; frame to 3D, median and slowest | 0; 9.5 ms, 12.0 to 12.1 ms | 0; 9.5 to 9.7 ms, 11.7 to 12.6 ms |

  - **Every run kept up.** No piece was left unmatched, and campy-live skipped no frame. Alone, before and after, campy-live's frame to 3D took 7.5 to 7.6 ms median and 10.6 to 10.7 ms at its slowest.
  - **Each probe's templates moved once or twice,** to −2.1 µm. The one probe that measured first, from 1.4 s of spikes, moved to −2.4 µm.
  - **A measure and move took 0.08 s** for a single probe, 0.17 s with 8 probes running, and 0.25 s beside live tracking.
  - **The extra cost shows only beside live tracking.** Alone it is too small to see. Beside live tracking, the matchers were busy 6 points more, and the readers handed them bigger pieces: 8,300 to 8,500 in all, against 9,100 to 9,400, none skipped.
- **On the Dell Precision 7875** (AMD Ryzen Threadripper PRO 7965WX, 24 cores; 30 November, under the rig lock), the same test, with 16 probes added. The probes ran in campy-live's environment, since the panel's has no numba on this PC:

| | Drift following off | On |
|---|---|---|
| One probe flat out: matcher, a second of recording (its CPU) | 0.25 s (0.52 to 0.54 s) | 0.26 to 0.27 s (0.55 to 0.56 s) |
| 8 probes at the recording's pace, 75 s each: matcher busy (mean) | 54% | 55% |
| … matcher behind at most | 0.12 s | 0.25 s |
| … CPU cores a probe (reader and matcher); whole PC | 1.52 to 1.54; 29 to 30% | 1.53 to 1.54; 29 to 30% |
| 8 probes beside campy-live's 3-camera rig check: matcher busy | 54 to 55% | 56% |
| … matcher behind at most | 0.12 s | 0.25 to 0.31 s |
| … CPU cores a probe; whole PC | 1.53 to 1.55; 33% | 1.58; 34% |
| … campy-live: frames skipped; frame to 3D, median and slowest | 0; 3.9 ms, 7.3 to 7.6 ms | 0; 3.9 ms, 7.3 to 7.6 ms |

  - **Every run kept up,** 16 probes too. No piece was left unmatched, and campy-live skipped no frame. Alone, before and after, campy-live's frame to 3D took 3.7 to 3.8 ms median and 7.3 to 8.0 ms at its slowest (on this PC's RTX 6000 Ada).
  - **16 probes, drift following on,** one run each way:
    - alone, the matchers were busy 77% (mean) and at most 0.56 s behind, with 2.19 cores a probe and 75% of the PC in use;
    - beside the rig check, 74%, at most 0.38 s behind, 2.02 cores a probe and 76% of the PC. campy-live took 4.8 ms median and 8.7 ms at its slowest.
  - **Faster flat out than the Dell Pro Max Slim FCS1250, but busier at the recording's pace:** 0.25 s against 0.29 s a second of recording, but 54 to 55% busy against 45 to 48%, and 1.5 cores a probe against 1.4.
  - **Beside live tracking the matchers were hardly slowed** (56% busy, against 62 to 69% on the Dell). A third of the PC was in use.
  - **A measure and move took 0.07 s** for a single probe, 0.18 s with 8 probes, 0.19 to 0.23 s beside live tracking, and 0.34 s with 16. The templates moved as on the Dell.
  - **The lock counted load outside the job** (`RIG_CONTAMINATED`): Windows' System process at about 2 cores, in 24 of the run's 546 looks. Every sighting came while probes ran, and none during campy-live's runs alone.
- **What it doesn't do:** follow drift that differs along the probe (one shift for all; on this recording that leaves part of the gap to retraining), nor a unit whose shape changes as it moves.

**Measuring the drift from the threshold's spikes instead,** as Kilosort measures it (each spike's depth, counted by depth and size, aligned with the training span's count), followed Kilosort's estimate closely through the hour (correlation 0.99), but at half its size. A threshold spike keeps only its 12 nearest sites, centred on its own, so its measured depth moves about half as far as its unit while the unit stays within a row of sites. Moving the templates by half of Kilosort's estimate recovered less than by all of it, and 1.5 times it less again: Kilosort's size is the right one, and the units' own spikes measure it.

### Where its spikes differ from Kilosort 4's

Measured unit by unit on the curated recording (templates trained at 60–300 s, tested at 700–760 s) and on Kilosort's sample. Each good unit's Kilosort spikes and the live spikes given to it are paired one to one, within 10 samples. Each spike that isn't paired is put down to a cause.

| | Curated recording | Kilosort's sample |
|---|---|---|
| Good units' Kilosort spikes not found for their unit: **given to another good unit near it** | 7.7% | 1.2% |
| … scored under their unit's threshold | 5.1% | 2.5% |
| … given to a noise cluster's template, or to a mua unit | 1.6% | 3.1% |
| … scored over it but not taken | 1.2% | 1.2% |
| Spikes given to a good unit that aren't its: **another good unit's** | 8.6% | 1.1% |
| … where Kilosort has no spike near | 8.4% | 1.1% |
| … a noise cluster's or a mua unit's | 1.8% | 4.0% |
| Paired spikes within 1 sample of the unit's usual offset from Kilosort's time | 99.4% | 99.2% |

What this says:
- **The spike times agree.** Each unit's live spikes come at a steady offset from Kilosort's times (−3 to +3 samples, as the forwards-only filter shifts its trough), and 83% of them exactly at it.
- **Kilosort 4's own labels or phy's make little difference.** phy changed only the curated recording's labels: its 537 units are Kilosort's 537, none merged or split. Trained and tested on Kilosort's own labels instead, its good units came out at 77% found and 80% right (median), as phy's did, and 87% and 84% pooled over all their spikes.
- **What differs most is which unit gets a spike, not whether it is found.** Kilosort 4 doesn't give a spike to the template that found it. It finds spikes with its templates (about 1,500 on this recording), then clusters them again by their shape into its final units (537): a fifth of its spikes end up in a unit that isn't the one their template mostly feeds (a tenth in its sample). The live sorter has one template per final unit and gives each spike to the one that fits it best. Where a spike went to the wrong good unit, the true unit's template scored 0.97 times the taker's (median): near ties, which Kilosort's clustering decided differently.
  - About half of these are swaps (the true unit's spike wasn't found live). The other half are extra spikes beside a true unit's spike that was found too, mostly from fitting two or three units at once.
    - At 700–760 s, of the spikes given to a good unit, 4.4% are such extras: added by a unit whose template is unlike the true unit's (cosine 0.09, median), just over its threshold (1.12 times it, median; right spikes 1.4 times). The true unit's template fits its own spike there as well as it usually does.
    - 4.1% are swaps, at near ties (the true unit scored 0.96 times the taker, median). Only 1.3% are swaps between units whose templates are alike (cosine 0.8 or more).
  - A few pairs of units have nearly the same template (similarity 0.9 to 0.95, on the same sites), likely one neuron that Kilosort split. Only Kilosort's clustering tells them apart.
  - Near ties now go to the unit that fires more (above): 0.4 to 0.8 points more spikes found and right, pooled, on the curated recording; no change on Kilosort's sample.
  - **The spike's size doesn't tell them apart.** The two units' templates are about as big (the true unit's 1.03 times the taker's, median), and adding each unit's usual spike size to the evidence didn't change how many of these the true unit would win.
  - **A correction learned from Kilosort's labels gains little.** It was trained on 60–300 s: for each spike the matcher finds, the scores of the units near it, in the data less the other spikes found, against what Kilosort has there (that unit, another unit, or nothing). It votes with the 15 or 40 nearest training spikes of the same unit. It names Kilosort's unit for 74 to 76% of the matcher's spikes, against 66 to 69% as they are. But at 700 and 2400 s:
    - moving each spike to the unit at least half its neighbours are gives 0.7 to 0.8 points more spikes found and 0.6 to 0.7 more right, pooled; at the median, −0.2 to +0.7 points;
    - also dropping those whose neighbours say Kilosort has nothing there gives 1.5 to 2.6 points more right, pooled, with no more found (−0.2 to +0.3 points); at the median, −1.7 to +0.7 points found and 0.4 to 0.8 more right.
    - It would cost about 55 µs a spike on a cluster node, about 0.17 s a second of recording beside the matcher's 0.3 s. Not used: most of what Kilosort's clustering decides isn't in the templates' scores.
- **The wrong spikes are near the threshold:** they score 1.05 to 1.2 times their unit's threshold (median), the right ones 1.4 times. Raising the threshold for spikes fitted in groups, or found in later passes, traded spikes found for spikes right, but no better overall (F1 0.82 to 0.83 either way): each unit's learned threshold is already where that balance is best.
- **Time since training costs spikes found:** the drift ([above](#following-the-probes-drift)).
- **Refreshing the templates from their own recent spikes,** rather than moving them, didn't work. The means of 2 minutes of a unit's spikes are too noisy (the change they measured was 36% of the template even where nothing had moved), and replacing the templates with them cost spikes right.

### The curated recording's second probe

The same recording's second probe (also a Neuropixels 2.0 four-shank probe, sorted by Kilosort 4 and curated in phy: 313 good, 7 mua and 426 noise clusters) agrees far less. Trained at 60–300 s and tested at 300, 700, 1,500, 2,400 and 3,600 s, its good units had 18% to 30% of their Kilosort spikes found and 24% to 31% right (median per unit; 31% to 36% and 29% to 42% pooled), with or without following the drift. That is the same just after training as an hour later. Most of it comes from Kilosort's sort, not the live sorter:

- **Kilosort's drift estimate for this probe jumps** between about −60, 0 and +50 µm from one 2-second batch to the next: 577 jumps of more than 10 µm in the hour. On the first probe it stays between −4 and +7 µm, with no such jump. The live measure finds no drift on this probe (0.0 µm at every measure).
- **Its units fire in one of those states only.** 158 of the 266 good units with templates (and 131 of 325 noise ones) have more than 90% of their spikes in batches of one state, while each state covers 18% to 51% of the batches. One good unit has 81,778 spikes, all but 0.2% in the 18% of batches where Kilosort's estimate is about 0.
- **So one neuron likely became two or three Kilosort units,** one for each state, with nearly the same template: 155 pairs of units with templates at a similarity of 0.85 or more, on the same sites, each pair firing in different states. The live sorter doesn't move the samples, so it can't tell them apart: it gives a neuron's spikes to whichever of them fits a little better. Of good units' Kilosort spikes, about a third went to their own unit, 11% to 22% to such a twin, 16% to 22% to another unit with nearly the same template, 17% to 26% to other units, and 10% to 12% to none.
- **Counting each set of twins as one unit** raised the share right, pooled, from 38–44% to 56–60%, and the share found from 31–33% to 33–55%. The median per unit hardly changed (26–31% found before, 30–33% after): it is mostly the units with many spikes that gain.

So on this probe the comparison with Kilosort measures Kilosort's splits as much as the live sorter.

**Sorted again without drift correction** (29 November): Kilosort 4.1.7 on the same probe, with the original sort's settings and probe layout but `nblocks: 0`, which turns its drift correction off. This Kilosort is newer than the one that made the original sort, and has two settings that one didn't (`batch_downsampling: 1`, `cluster_init_seed: 5`), at their defaults. It took 35 minutes on one cluster GPU (an A100) and up to 48 GB of memory (all it was given), and found 849 units, 302 of them good and 547 mua by Kilosort's own labels (not curated).

- **Far fewer near-identical units.** 41 pairs of good units with templates at a similarity of 0.85 or more (peaks within 120 µm), out of 239 good units with templates. The original sort had 146 such pairs out of 266 (at 0.95: 20 against 74).
- **Against it, the live sorter agrees about as well as on the first probe** (trained at 60–300 s, following the drift, Kilosort's good units; the median per unit, then pooled over all their spikes):

| Tested at | Found | Right | Pooled found, right |
|---|---|---|---|
| 300–360 s | 73% | 83% | 43%, 74% |
| 700–760 s | 78% | 84% | 52%, 73% |
| 1,500–1,560 s | 67% | 82% | 72%, 71% |
| 2,400–2,460 s | 75% | 86% | 86%, 90% |
| 3,600–3,660 s | 77% | 80% | 86%, 82% |

  On the first probe at 700–760 s, the default gets 76% and 81%. The live measure found no drift on this probe here either.
- **The pooled shares are low at 300 and 700 s** because of four very busy units, at about 50 to 120 spikes a second each, labelled good by Kilosort, not curated. The live sorter gives them only 1% to 4% of their Kilosort spikes. At 2,400 s and later they aren't among the busiest.

So the second probe's low agreement came from its first sort's drift correction, not from the live sorter: that sort's drift estimate, jumping between about −60, 0 and +50 µm, doesn't fit this probe.

### A multi-shank probe's shanks, side by side

On a multi-shank probe (Neuropixels 2.0, NP2013), no unit's sites and no channel's whitening reach from one shank to another, so each shank's matching doesn't depend on the others'. The card's matcher now matches each shank in a thread of its own, all at the same time. That's the default (`split: threads`). The spikes are the same as matching the whole probe at once:

- each shank is given the whole probe's shared shapes in time (its own would be another approximation of its templates, and moved a few spikes by a sample or two);
- the shanks' spikes are put back in the whole probe's order (by sample, then by the unit's row in the templates file);
- following the drift, the shanks measure it together and move together ([above](#following-the-probes-drift)).

campy's tests check this on a synthetic four-shank probe, to the last sample, unit, channel and neighbouring site, in the same order. On 30 s of the curated recording, all three ways found the same 21,801 spikes, 17,182 of them sorted. (That run was before the order fix: the same spikes, but two spikes at the same sample could come out in another order. Only the synthetic test has checked the order since.)

The shanks are found from the templates file, not from the probe's type. A shank is matched on its own when none of its units' sites and none of its channels' whitening reach another shank. Shanks whose recorded sites are close enough to reach each other are matched together, and a single-shank probe is matched whole, as before. At most four parts are matched apart: more (units far apart, in a templates file made without whitening) are put together with their neighbours.

```yaml
spikeglx:
  templates: D:/sorts/<probe>/templates.npz
  match: learned
  split: threads   # the default; serial: one shank after another; whole: the whole probe at once
```

`campy-ephys serve` and `campy-ephys evaluate` take `--split` too. A value the panel can't use stops the config when it opens, with what it takes.

**Precision.** Each shank's whitening sums fewer terms than the whole probe's, in 32-bit floats, so a shank's scores can differ from the whole probe's in their last digits: by up to 0.00003 noise units in the synthetic test, where the scores reach 130 to 150. No spike changed in any test, but a score that close to a unit's threshold could in principle fall the other way. The drift measure is rounded to 0.01 µm, so those last digits don't change where the templates move.

**What it saves**, on the Dell Pro Max Slim FCS1250 (Intel Core Ultra 9 285, 24 cores), with the curated recording's templates (437 units on four shanks: 123, 93, 167 and 54), numba, under the rig lock, 18 and 19 November. First, 30 s replayed as fast as it could be, the time taken per second of recording:

| | Matcher, wall clock | Matcher, CPU | Reader and matcher, wall clock |
|---|---|---|---|
| Whole probe at once | 0.59 s | 0.58 s | 0.95 s |
| Shanks one after another | 0.46 s | 0.47 s | 0.81 s |
| Shanks side by side (4 threads) | 0.27 s | 0.62 s | 0.62 s |

One shank after another is quicker than the whole probe because the whitening is a quarter of the work: the whole probe's is one 384 × 384 product, mostly zeros between shanks. Side by side, the four shanks take about as long as the biggest one, for a little more CPU in all.

Then at the recording's pace, as the card runs it: 1 to 8 probes at once, each a reader process of its own given 20 s from another point in the recording, all starting together:

| Probes at once | 1 | 2 | 4 | 8 |
|---|---|---|---|---|
| **Whole probe:** matcher busy (mean) | 58% | 61% | 66% | 86% |
| … CPU cores a probe (reader and matcher) | 0.94 | 0.99 | 1.05 | 1.36 |
| … whole PC | 8% | 15% | 20% | 49% |
| **Shanks one after another:** matcher busy | 47% | 50% | 55% | 69% |
| … CPU cores a probe | 0.83 | 0.88 | 0.94 | 1.16 |
| … whole PC | 5% | 9% | 18% | 42% |
| **Shanks side by side:** matcher busy | 30% | 30% | 34% | 45% |
| … CPU cores a probe | 1.12 | 1.17 | 1.21 | 1.41 |
| … whole PC | 6% | 12% | 22% | 51% |

Alone, every way kept up: no piece was left unmatched, and no matcher fell more than 0.19 s behind. Side by side halves the time the matcher is busy, which leaves it room when the PC is busy with something else.

Last, 8 probes at once beside live tracking: campy-live's 3-camera rig check (60 s of three cameras at 60 frames a second, replayed, tracked with the rig's SLEAP models and put in 3D on the PC's GPU), three runs each way, taken in turns:

| 8 probes beside campy-live | Whole probe | One after another | Side by side |
|---|---|---|---|
| Pieces left unmatched, each run (of 7,650 to 9,580) | 538, 762, 805 | 0, 48, 98 | 0, 0, 0 |
| Matcher behind at most | 2.0 s | 1.6 to 2.0 s | 0.34 to 0.58 s |
| Matcher busy (mean) | 98 to 99% | 92 to 96% | 67 to 70% |
| Whole PC | 68% | 64 to 66% | 81 to 83% |
| campy-live: frames skipped | 0 | 0 | 0 |
| campy-live: frame to 3D, median (alone: 7.5 ms) | 9.0 to 9.2 ms | 9.0 to 9.2 ms | 9.6 to 9.7 ms |
| campy-live: frame to 3D, slowest (alone: 10.5 ms) | 12.0 to 12.3 ms | 11.8 to 12.0 ms | 11.8 to 12.7 ms |

Beside live tracking, only side by side kept 8 probes up: matching the whole probe, the matchers fell 2 s behind and left 6 to 9% of the pieces unmatched (their threshold spikes went out unsorted). Side by side used more of the PC, since it did the matching the others skipped, and added about half a millisecond to campy-live's median frame to 3D. campy-live skipped no frame in any run. One shank after another uses the least CPU, for a PC short of cores; the whole probe at once is there to compare.

## Next

- **A better sorter:** drift that differs along the probe (one shift for the whole probe now). Kilosort's sorts of both curated probes also used one shift for the whole probe (`nblocks` 1), so this can't bring the live sorter closer to them; it matters for a sort made with more blocks. Which unit gets a spike is still the largest difference from Kilosort, but neither the spike's size nor a correction learned from Kilosort's labels does much for it ([above](#where-its-spikes-differ-from-kilosort-4s)).
- **Matching on the card, on the Dell Pro Max Slim FCS1250:** once its probe is implanted, `campy-ephys templates` on its first session, then `match: learned` tried during the next; then how many probes one PC can match live at once. Until then its probe is on a bench, and its recordings have no units to make templates from.
- **Accuracy first, then speed.** Speed work waits until the live output matches an automated sort made after the recording (Kilosort 4) in precision and accuracy. After that come tests of how many probes one PC can follow live at once, and only then speedups.
- **numba in the panel's environment on the Dell Precision 7875,** as on the Dell Pro Max Slim FCS1250 since 18 November. Without it, the card there matches more slowly than in the test above.
- **Later, on top of live-sorted units:** each neuron's activity plotted live against the population's low-dimensional space and against the behaviour campy-live tracks: keypoint-MoSeq syllables, a PCA or UMAP space of the poses, or another map that describes the behaviour better.
