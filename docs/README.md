# campy docs

Guides for recording with campy and tracking animals live while it records. The [main README](../README.md) is the front page, for new users. Below are [every guide](#guides) and [every command](#commands), with the page that explains it; the [settings reference](config-reference.md) lists every config key.

## Guides

| Page | What it covers |
|---|---|
| [Getting started](getting-started.md) | For anyone new to the terminal or to machine-vision cameras: opening a terminal, installing Miniforge, git and campy, the parts of a camera and the settings that decide the picture, and a first recording with one camera, from the config to the video, with what to do about the most common mistakes |
| [Quickstart](quickstart.md) | A tracked recording in 15 minutes, with no camera: install, record three emulated cameras, track five mice in 3D with campy-live, open the result in LUC3D |
| [Installation](install.md) | campy and the camera makers' software (Basler Pylon, FLIR Spinnaker and PySpin), FLIR cameras on Ubuntu 20.04 (through Aravis), updating Spinnaker on a Windows computer, and Spinnaker 4.4 on Windows when its installer fails |
| [Configs](configs.md) | Rig profiles (`extends:`, kept outside campy), what campy checks before any camera opens, and `campy-config show`, `diff` and `check` |
| [Settings reference](config-reference.md) | Every config key: its default, what it takes, and what it does (generated from `campy/configschema.py`) |
| [Aiming and focusing the cameras](aim.md) | `campy-aim`: every camera live without recording, with a focus score whose peak is held, a brightness histogram with the share clipped, lines for aiming, a 1:1 view for fine focus, gain keys, and saving the gains into the config; started from a terminal or from the panel's **Aim cameras** button |
| [Recording with campy-acquire](acquire.md) | Starting and stopping a recording, what happens when a camera or its encoder fails, video that survives a crash (`fragmentedVideo`), keeping the computer awake (`keepAwake`), and emulated cameras (`cameraMake: "emu"`) |
| [Recording folders](recordings.md) | What a recording folder holds, `session.json` (how the recording was made), copies of the videos whose frames match across cameras (`campy-match`), the experiment's details and notes, and the warnings for defaults that changed |
| [Alerts](alerts.md) | Slack direct messages and a healthchecks.io heartbeat for unattended recordings: setting them up, and how the messages behave |
| [Video encoding](encoding.md) | NVIDIA NVENC, Intel Quick Sync, VA-API on Linux, full-range video, H.265 on a Mac, denoising (atadenoise: what it does to animals, what it costs), how many cameras an encoder keeps up with (`campy-encode-sweep`, `campy-encode-quality`, the launch check), and building ffmpeg |
| [FLIR cameras](flir.md) | Aravis instead of Spinnaker (`flirBackend`), cameras left at 43 MB/s by a restart (`campy-flir-reset`), Spinnaker's search for GigE cameras, gamma, and the frame rate, frame size and USB limit campy sets |
| [Triggering and synchronization](sync.md) | Arduino, Teensy and external triggers, `campy-align` and `campy-synctest` |
| [Lab time](lab-time.md) | One clock for every rig (TAI over PTP): the rig I/O box's clock file, `iobox-clock.json`, and how a recording's streams reach lab time |
| [RatCam cameras](ratcam.md) | nir-eye-cam's NIR eye cameras, alongside the others and on the same timeline |
| [Hardware](hardware.md) | What to buy for a whole rig, with prices (cameras, lenses, USB, trigger, lights, computer, disk, calibration board), and the computer measurements behind it |
| [Jetson AGX Orin](jetson.md) | The NVIDIA Jetson AGX Orin 64GB Developer Kit, the sixth test machine: what it measured (live tracking with TensorRT, recording on its hardware encoder through GStreamer with `gpuMake: "jetson"`), setting it up (JetPack 7.2.1 and how to flash it, power mode, USB, Spinnaker, the two venvs), checking it (`bench/jetson_setup_check.py`) and its encoder benchmark (`bench/jetson_encode_bench.py`) |
| [ChronicRecord run book](chronicrecord-run-book.html) ([published copy](https://claude.ai/artifact/NFxr3z2Vvpc9G7gFnK255L)) | Running a multi-day ChronicRecord bout session on the Dell Pro Max Slim FCS1250, from the day before to the files on disk: the Pico, SpikeGLX, fiber photometry, the panel, copies, troubleshooting and what hasn't been tested, with wiring, bout and light-path drawings |
| [Recording a session from the desktop](recording-a-session.md) | For labmates who don't use a terminal: the desktop icon, the panel in the browser, Start, bookmarks, Stop, and what the warnings mean (`campy-session shortcut`, `campy-session panel`) |
| [Live tracking](live-tracking.md) | Setting up and running `campy-acquire`, `campy-live` and `campy-live-view` (in one command with `campy-session`) on Linux (AMD/ROCm) and Windows (NVIDIA/CUDA), and opening the results in LUC3D (`campy-live-export`) |
| [Watching it live](live-view.md) | `campy-live-view`: the cameras with the tracking drawn on them, a 3D view, warnings at a glance, bookmarks, the microphones' levels and spectrograms |
| [3D poses](pose3d.md) | How `campy/pose3d.py` matches animals across cameras, keeps their identities and triangulates them, and how it was validated; the cage, clicked or made from a box's own 1-inch grid (`campy-cage`) |
| [The cage file](cage-file.md) | `<calibration>.cage.json`, the cage campy and LUC3D both read and write: the box `campy-live` uses, the same cage as named points and planes (LUC3D's Define Planes), the cameras it was measured against and how a moved calibration moves it; a cage drawn in LUC3D (`campy-cage --from-luc3d`) |
| [Models](models.md) | Training lightweight sleap-nn models for live use, choosing one that keeps up, finding the frames a model gets wrong on a rig (`campy-live-flag`), labelling them in LUC3D for the next model (`campy-label-pack`, `campy-label-merge`), and measuring models against a rig's labelled test sets (`campy-model-eval`, `campy-model-fit`) |
| [Closed-loop outputs](closed-loop.md) | `campy-rules`: TTL outputs from the live poses (regions, distances between animals, identities), photometry pulse trains locked to the frames, the outputs board, safety and latency |
| [Operant boxes](operant-boxes.md) | The outputs board as an operant box's controller: beam breaks, nose pokes and touch or lick sensors read and stamped with the camera frame, hobby servos, valve and cue pulses, reflexes on the board, the safe state, wiring; `campy-box` tasks (states, timers, trials) and what they log; what has been tested |
| [The rig I/O box: the board's network link](iobox.md) | Being built, not yet tried on real hardware: an outputs board owned by a Raspberry Pi over its UART and used by campy over the network (`port: socket://<box>:7400`), what happens when a link fails, the daemon's ports and log, a task for rigs with no operant box |
| [Live electrophysiology](live-ephys.md) | Being built: a Neuropixels probe read live from SpikeGLX (read-only), filtered as Kilosort 4 does but forwards only, and its spikes found, with waveforms in Kilosort 4's window for a live sorter later; the panel's Live ephys card (oscilloscope, spikes by depth, probe map, snippets, thresholds, camera frames); a live sorter trained on a Kilosort 4 sort (`campy-ephys train`, `evaluate`), which can also find spikes with its templates, below the threshold, on the card too (`spikeglx.match`), its templates following the probe's drift; where its spikes differ from Kilosort 4's and why; what it costs (`campy-ephys bench`) |
| [Offline inference](offline-inference.md) | Running SLEAP on recorded videos 6–15× faster than `sleap-nn track`, with `campy-infer`: where sleap-nn's time goes, what helps on cluster GPUs, benchtop PCs and Macs, the accuracy, and how to run `campy-infer` (also as a Slurm job) |
| [Calibration](calibration.md) | Camera placement, exposure and calibration |
| [Troubleshooting](troubleshooting.md) | Problems seen so far, by what you see: the message campy prints, or what is wrong with the recording, with what to do and where to read more |
| [Development](development.md) | Running the tests, timing tests on a shared machine (under a lock such as rig-lock's `rig.py`), branches and releases |
| [One board for the cameras and the box](design/single-board-box.md) | A design, being built: one Arduino Nano ESP32 that makes the camera pulses in hardware and runs an operant box, owned by `campy-box`, beside today's two-board setup |
| [Rig fleet design](https://github.com/olinesn/rig-lock/blob/main/docs/rig-fleet.md) | A proposal, on hold and not built: rig checks for pull requests run from a Mac instead of self-hosted GitHub runners (the repository is public), one-command release updates on every rig, a rig dashboard and nightly checks against each rig's baseline, with diagrams. It moved to rig-lock with the lock |

## Commands

campy installs them all. The ones for live tracking run in its second environment, with PyTorch and sleap-nn ([Live tracking](live-tracking.md#two-python-environments)). The link at the end of each line goes to the page that explains it. A test, `tests/test_docs_index.py`, fails when this list and the commands `setup.py` installs differ, so a new command needs a line here.

- `campy-acquire`: record the cameras ([Recording](acquire.md)).
- `campy-aim`: aim and focus the cameras, and set their aperture and gain, live and without recording; save the gains into the config ([Aiming and focusing](aim.md)).
- `campy-config`: check, show and compare configs without recording (`check`, `show`, `diff`, `where`, `new`); rig profiles ([Configs](configs.md)).
- `campy-notify`: send problems as Slack direct messages, and keep a healthchecks.io heartbeat for unattended recordings ([Alerts](alerts.md)).
- `campy-watch`: beside `campy-live`, send alerts for what only the live view shows: cameras out of step, frames lost before campy got them, and how the tracking is doing ([Alerts](alerts.md#beside-campy-live-campy-watch)).
- `campy-encode-sweep`, `campy-encode-quality`: measure how many cameras each encoder keeps up with, and what each quality costs ([Video encoding](encoding.md#scaling-the-number-of-cameras)).
- `campy-encode-check`: check, once per computer, that each encoder records every gray level and colour right, in full and limited range, as `colorRange: "full"` needs ([Installation](install.md), [Full-range video](encoding.md#full-range-video-colorrange)).
- `campy-flir-reset`: reset FLIR cameras a restart left at USB 2 speed (through Spinnaker or Aravis); turn Spinnaker's GigE search off ([FLIR cameras](flir.md)).
- `campy-linux-setup`: on Linux, once per computer: give the FLIR cameras to their users and raise USB buffer memory, without Spinnaker's installer ([FLIR cameras](flir.md#linux-camera-access-and-usb-memory-campy-linux-setup)).
- `campy-update`: install the newest release next to the version you have, and use it if you say yes; list the versions on this computer (`--versions`) and switch between them (`--use`, `--back`); say whether there is a newer one (`--check`); switch that notice off or on (`--alerts`) ([Updating campy](install.md#updating-campy)).
- `campy-align`, `campy-synctest`: put every camera on the trigger's timeline; check that cameras expose together ([Triggering and synchronization](sync.md)).
- `campy-match`: copies of a recording's videos, all equally long, in which frame *i* is the same trigger in every camera, for tools that pair videos by frame number ([Recording folders](recordings.md#copies-whose-frames-match-campy-match)).
- `campy-syncmatch`: match the sync line's pulses that another recorder (ephys, photometry, audio) saw to the trigger board's plan, and give each camera frame's time on that recorder's clock ([Triggering and synchronization](sync.md#matching-the-recorders-pulses-campy-syncmatch)).
- `campy-labsync`: put every stream of a recording (cameras, audio, Open Ephys, any recorder with the sync line) on lab time, the lab's one clock, through the rig I/O box's `iobox-clock.json`, and grade each against its target ([Lab time](lab-time.md#checking-a-recording-campy-labsync)).
- `campy-session`: a tracked recording in one command (`run`), from a page in the browser (`panel`), and what to do after a clean stop (`post`: remux, align, export, copy and more) ([Live tracking](live-tracking.md#in-one-command-campy-session)).
- `campy-live`: track animals live, in 2D and 3D, while campy records ([Live tracking](live-tracking.md)).
- `campy-live-view`: watch the cameras and the tracking live ([Watching it live](live-view.md)).
- `campy-cage`: make the cage that the 3D is kept inside from a box's own 1-inch grid, with no clicking, and check that each camera's picture matches its calibration ([3D poses](pose3d.md#the-cage-from-the-enclosures-grid-campy-cage)).
- `campy-calibrate`: make a calibration from a recording of the calibration board, through calibrat3, with no clicking; the panel's `calibrate` step runs it after each calibration recording ([Calibration](calibration.md#a-calibration-every-day-made-by-itself-calibrat3)).
- `campy-live-export`: open a tracked recording in LUC3D ([Live tracking](live-tracking.md#opening-a-tracked-recording-in-luc3d)).
- `campy-live-flag`, `campy-label-pack`, `campy-label-merge`, `campy-model-eval`, `campy-model-fit`: find the frames a model gets wrong, label them for the next model, and compare models on a rig ([Models](models.md)).
- `campy-train-check`: read a sleap-nn training config and say which settings will cost hours or change what the model sees, before training starts ([Models](models.md#checking-a-config-before-a-long-run)).
- `campy-infer`: SLEAP predictions on recorded videos, about 10 times faster than `sleap-nn track`, as ordinary `.slp` files ([Offline inference](offline-inference.md#poses-from-recorded-videos-campy-infer)).
- `campy-rules`: switch TTL outputs from the live poses (an animal in a region, two animals close), for closed-loop experiments ([Closed-loop outputs](closed-loop.md)).
- `campy-box`: run an operant box's task (states, timers, trials) on the outputs board: sensors in, servos and valves out, every event stamped with the camera frame ([Operant boxes](operant-boxes.md)).
- `iobox-d`: the daemon of a rig I/O box, run on its Raspberry Pi: owns the outputs board over the UART and serves it to campy over the network ([The rig I/O box](iobox.md)).
- `campy-ephys`: read a Neuropixels probe live from SpikeGLX (read-only), filter it and find its spikes; `bench` measures what that costs; `train` and `evaluate` make and check a live sorter from a Kilosort 4 sort, which can also find spikes with its templates ([Live electrophysiology](live-ephys.md)).

## Keeping these pages current

These pages change in the same pull request as the code or the measurement they describe. A pull request that changes a default, a command, a measured number or a recommendation stated here also updates the page that states it, so the two can't drift apart. Measurements made outside a code change (a new test on a rig) get a docs pull request of their own.

Two pages here are HTML, because they have charts, drawings and styled tables: the hardware guide, [hardware-guide.html](hardware-guide.html), and the ChronicRecord run book, [chronicrecord-run-book.html](chronicrecord-run-book.html). Each is its page's only source: the published copy is made from it. Each footer says which campy pull request it is current up to.
