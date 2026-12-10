# campy

**campy records video from several cameras at once, in step, straight into compressed video files.** It is free, open-source software for filming animal behaviour: it runs the cameras, saves one video per camera, notes when every frame was taken, and can track the animals in 3D while it records.

![A campy rig drawn as a cartoon: three cameras look at two mice in a clear box, one from above and one from each side, with an infrared light beside the top camera. Each camera has a USB 3 cable to the recording computer, whose screen shows the cameras live. A small trigger board on the desk sends a trigger line to every camera, so that they all take each picture at the same moment.](docs/images/hardware-rig.svg)

*A campy rig: cameras around an arena, a small trigger board that makes them take each picture at the same moment, and one computer that records them all. [Hardware](docs/hardware.md#what-to-buy) lists every part, with prices.*

## Start here

| If you... | Read |
|---|---|
| record on a rig that someone has already set up | [Recording a session from the desktop](docs/recording-a-session.md): double-click the rig's icon, pick the experiment, press Start. No terminal. |
| have never used a terminal, or never set up a machine-vision camera | [Getting started](docs/getting-started.md): the terminal, installing campy, camera basics, and a first recording with one camera, step by step. |
| want to try campy before you have a camera | [Quickstart](docs/quickstart.md): 15 minutes, with three pretend cameras that play a video of five mice, tracked in 3D. |
| are choosing cameras, lenses and a computer for a new rig | [Hardware](docs/hardware.md): a shopping list with prices, and drawings of how the parts connect. |
| got an error message | [Troubleshooting](docs/troubleshooting.md): search it for the words of the message. |
| already use campy | [Commands](#commands) and [Documentation](#documentation), below. |

## What campy does

- **Records many cameras at once**, each into its own video file: FLIR and Basler machine-vision cameras, and nir-eye-cam's RatCams. It doesn't record webcams.
- **Compresses the video as it records**, on the computer's graphics card (NVIDIA, Intel or AMD) or on its processor, so that long recordings fit on a disk.
- **Keeps the cameras in step.** With a trigger board (an Arduino or a Teensy), every camera takes each picture at the same moment, and campy lines up every camera's frames afterwards ([Triggering and synchronization](docs/sync.md)).
- **Checks before it records.** Before any camera opens, campy checks the settings, the cameras, the USB connections, the disk and the video encoder, and says in plain words what is wrong. It never records over an earlier recording: each one goes into a new folder, named by the date and time it started.
- **Tracks animals while it records** (optional). With a trained [SLEAP](https://sleap.ai) model, `campy-live` finds each animal's body parts in every camera, matches them across cameras and puts them together in 3D. The result opens in [LUC3D](https://luc3d.sleap.ai).

campy's own rigs record on Windows 11 and Ubuntu 24.04; the quickstart also runs on a Mac.

## What you need

- **A computer** with a USB 3 port for each camera (or a USB 3 card), and a disk with room for the videos. A graphics card is optional for recording: without one, campy compresses on the processor. Live tracking at the cameras' pace needs one ([Hardware](docs/hardware.md)).
- **Cameras**: FLIR or Basler USB 3 cameras, each with a lens and a USB 3 cable, and the maker's software for them (FLIR's Spinnaker, or the open-source Aravis; Basler's pylon).
- **A trigger board**, only to keep several cameras in step (one camera needs none): an Arduino or a Teensy, and a trigger cable for each camera ([Hardware](docs/hardware.md#what-to-buy)).
- **Two free tools**, to install campy: Miniforge (which gives you `conda`) and git.

## Install

In a terminal (Miniforge Prompt on Windows; [Getting started](docs/getting-started.md#2-install-campy) explains each step, and how to install Miniforge and git first):
```
conda create -n campy python=3.12 imageio-ffmpeg ffmpeg=8.1 -c conda-forge
conda activate campy
git clone -b master https://github.com/olinesn/campy.git
git clone https://github.com/olinesn/LUC3D-LIVE.git
cd campy
pip install -e ../LUC3D-LIVE/packages/feeds
pip install -e .
```
This makes a separate copy of Python for campy (an *environment*, named `campy`), downloads campy and LUC3D-LIVE's small contract package (the cameras' live feed, which campy needs) and installs them. Run `conda activate campy` in every new terminal before using campy. `campy-acquire --help` checks that it worked.

Then install your cameras' software: [Installation](docs/install.md), step 3. Live tracking runs in a second environment, with PyTorch and sleap-nn: [Live tracking](docs/live-tracking.md#two-python-environments). The live programs (`campy-live`, `campy-live-view`, `campy-live-flag`, `campy-watch`, `campy-ephys`) are [LUC3D-LIVE](https://github.com/olinesn/LUC3D-LIVE)'s, the live companion to LUC3D: a platform of modules (pose, ephys) that runs beside campy.

## Record

A *config* is a text file of settings, one per line (`frameRate: 80`), that you give to every campy command. Copy one of the examples in `configs/` and change it for your cameras ([Getting started](docs/getting-started.md#make-a-config-file) shows how, and the [settings reference](docs/config-reference.md) lists every setting). Then:
```
campy-config check my_camera.yaml
campy-aim my_camera.yaml
campy-acquire my_camera.yaml
```
- `campy-config check` reads the config without opening a camera, and names any line with a mistake.
- `campy-aim` shows every camera live, without recording, to aim and focus them and set their brightness ([Aiming and focusing](docs/aim.md)).
- `campy-acquire` records. Each recording goes into a new folder inside the config's `videoFolder`, named by the date and time it started, with a folder per camera. It stops after `recTimeInSec` seconds, or when you press Ctrl+C: then wait for campy to close every video. [Recording with campy-acquire](docs/acquire.md) explains starting, stopping and what happens when something fails, and [Recording folders](docs/recordings.md) what a recording holds.

## Words you'll see

| Word | What it means |
|---|---|
| terminal | The window where you type commands: Miniforge Prompt on Windows, Terminal on a Mac or Linux ([Getting started](docs/getting-started.md#1-the-terminal)). |
| environment | A separate copy of Python with campy's packages, made by `conda`. `conda activate campy` switches a terminal to it, and its prompt then starts with `(campy)`. |
| config | A text file (`.yaml`) of campy's settings, one `name: value` per line ([Configs](docs/configs.md)). |
| frame, frame rate | A frame is one picture; the frame rate is how many a camera takes each second (fps). |
| exposure | How long the camera collects light for each picture, in microseconds (`cameraExposureTimeInUs`). Longer is brighter, but moving animals blur. |
| gain | Electronic brightening, in dB (`cameraGain`). It adds grain, so open the lens's aperture first. |
| trigger | A pulse that tells a camera to take a picture. A trigger board sends one to every camera at once, to keep them in step ([Triggering and synchronization](docs/sync.md)). |
| free-running | A camera with no trigger, taking pictures at its own pace (`cameraTrigger: "None"`). |
| encoder | What compresses the frames into a video file, on the graphics card or the processor ([Video encoding](docs/encoding.md)). |
| launch check | The checks campy runs before any camera opens. Each prints `OK`, `WARN` (worth knowing) or `FAIL` (campy stops, and says what to change). |
| emulated camera | A video file that campy plays as if it were a camera (`cameraMake: "emu"`), to try campy or test a computer without cameras ([Recording with campy-acquire](docs/acquire.md#emulated-cameras-cameramake-emu)). |
| calibration | A file that says where each camera is and how its lens bends the picture, needed to put what the cameras see together in 3D ([Calibration](docs/calibration.md)). |
| SLEAP, LUC3D | [SLEAP](https://sleap.ai) trains models that find animals' body parts in video; [LUC3D](https://luc3d.sleap.ai) opens campy's tracked recordings in the browser, to check and correct them. |

## When something goes wrong

campy says what is wrong before it records: read the `FAIL` lines of its launch check, and any lines after a camera's name. [Troubleshooting](docs/troubleshooting.md) lists the messages seen so far, by their words, with what to do. The most common ones for a new user are in [Getting started](docs/getting-started.md#when-something-goes-wrong).

## Commands

| Command | What it does | Guide |
|---|---|---|
| `campy-acquire` | Record the cameras | [Recording](docs/acquire.md) |
| `campy-aim` | Aim and focus the cameras, and set their aperture and gain, live and without recording; save the gains into the config | [Aiming and focusing](docs/aim.md) |
| `campy-notify` | Send problems as Slack direct messages, and keep a healthchecks.io heartbeat for unattended recordings | [Alerts](docs/alerts.md) |
| `campy-config` | Check, show and compare configs without recording (`check`, `show`, `diff`, `where`, `new`); rig profiles | [Configs](docs/configs.md) |
| `campy-encode-sweep`, `campy-encode-quality` | Measure how many cameras each encoder keeps up with, and what each quality costs | [Video encoding](docs/encoding.md#scaling-the-number-of-cameras) |
| `campy-encode-check` | Check, once per computer, that each encoder records every gray level and colour right, in full and limited range (needed for `colorRange: "full"`) | [Installation](docs/install.md), [Full-range video](docs/encoding.md#full-range-video-colorrange) |
| `campy-flir-reset` | Reset FLIR cameras a restart left at USB 2 speed (through Spinnaker or Aravis); turn Spinnaker's GigE search off | [FLIR cameras](docs/flir.md) |
| `campy-linux-setup` | Linux, once per computer: give the FLIR cameras to their users and raise USB buffer memory, without Spinnaker's installer | [FLIR cameras](docs/flir.md#linux-camera-access-and-usb-memory-campy-linux-setup) |
| `campy-align`, `campy-synctest` | Put every camera on the trigger's timeline; check that cameras expose together | [Triggering and synchronization](docs/sync.md) |
| `campy-session` | A tracked recording in one command (`run`), from a page in the browser (`panel`), and what to do after a clean stop (`post`: remux, export, copy) | [Live tracking](docs/live-tracking.md#in-one-command-campy-session) |
| `campy-live` | Track animals live, in 2D and 3D, while campy records ([LUC3D-LIVE](https://github.com/olinesn/LUC3D-LIVE)) | [Live tracking](docs/live-tracking.md) |
| `campy-live-view` | Watch the cameras and the tracking live (LUC3D-LIVE) | [Watching it live](docs/live-view.md) |
| `campy-cage` | Make the cage that the 3D is kept inside from a box's own 1-inch grid, with no clicking, and check that each camera's picture matches its calibration | [3D poses](docs/pose3d.md#the-cage-from-the-enclosures-grid-campy-cage) |
| `campy-live-export` | Open a tracked recording in LUC3D | [Live tracking](docs/live-tracking.md#opening-a-tracked-recording-in-luc3d) |
| `campy-live-flag`, `campy-label-pack`, `campy-label-merge`, `campy-model-eval`, `campy-model-fit` | Find the frames a model gets wrong, label them for the next model, and compare models on a rig | [Models](docs/models.md) |
| `campy-infer` | SLEAP predictions on recorded videos, about 10 times faster than `sleap-nn track`, as ordinary `.slp` files | [Offline inference](docs/offline-inference.md#poses-from-recorded-videos-campy-infer) |
| `campy-rules` | Switch TTL outputs from the live poses (an animal in a region, two animals close), for closed-loop experiments | [Closed-loop outputs](docs/closed-loop.md) |
| `campy-box` | Run an operant box's task (states, timers, trials) on the outputs board: sensors in, servos and valves out, every event stamped with the camera frame | [Operant boxes](docs/operant-boxes.md) |
| `campy-ephys` | Read a Neuropixels probe live from SpikeGLX (read-only), filter it and find its spikes; `bench` measures what that costs; `train` and `evaluate` make and check a live sorter from a Kilosort 4 sort, which can also find spikes with its templates | [Live electrophysiology](docs/live-ephys.md) |

## Documentation

| Page | What it covers |
|---|---|
| [Getting started](docs/getting-started.md) | For new users: the terminal, installing campy, camera basics, and a first recording with one camera |
| [Quickstart](docs/quickstart.md) | A tracked recording in 15 minutes, with no camera |
| [Recording a session from the desktop](docs/recording-a-session.md) | For labmates who don't use a terminal: the desktop icon and the panel in the browser |
| [Installation](docs/install.md) | campy, the camera makers' software, updating Spinnaker on Windows, and when its installer fails |
| [Configs](docs/configs.md) and [Settings reference](docs/config-reference.md) | How campy reads a config, and every key |
| [Recording with campy-acquire](docs/acquire.md) | Starting and stopping, failures, video that survives a crash, keeping the computer awake, emulated cameras |
| [Recording folders](docs/recordings.md) | What a recording holds, and `session.json` |
| [Alerts](docs/alerts.md) | Slack direct messages and a healthchecks.io heartbeat for unattended recordings |
| [Video encoding](docs/encoding.md) | NVENC, Quick Sync, VA-API, colour range, H.265 on a Mac, how many cameras an encoder keeps up with, building ffmpeg |
| [FLIR cameras](docs/flir.md) | Aravis instead of Spinnaker, 43 MB/s after a restart, GigE search, gamma, frame rate, frame size and USB limit |
| [Triggering and synchronization](docs/sync.md) | Arduino and external triggers, `campy-align`, `campy-synctest` |
| [RatCam cameras](docs/ratcam.md) | nir-eye-cam's NIR eye cameras |
| [Live tracking](docs/live-tracking.md), [Watching it live](docs/live-view.md), [3D poses](docs/pose3d.md) | `campy-live`, `campy-live-view`, `campy-live-export`, and the 3D tracker |
| [Closed-loop outputs](docs/closed-loop.md) | `campy-rules`: TTL outputs on an Arduino from the live poses, with the wiring, the rules file, safety and latency |
| [Operant boxes](docs/operant-boxes.md) | The outputs board as an operant box's controller: sensors stamped with the camera frame, servos, valve and cue pulses, reflexes on the board, wiring and safety |
| [Models](docs/models.md), [Offline inference](docs/offline-inference.md) | Small models that keep up live; running SLEAP faster on recorded videos |
| [Hardware](docs/hardware.md) | What to buy, with the measurements behind it |
| [Calibration](docs/calibration.md) | Camera placement, exposure and calibration |
| [Troubleshooting](docs/troubleshooting.md) | Problems seen so far, by the message or symptom, with what to do |
| [Development](docs/development.md) | Tests, timing tests on a shared machine, branches and releases |

## This fork

This repository is a fork of [ksseverson57/campy](https://github.com/ksseverson57/campy), from its `master` of November 2025, with about 380 commits since. Several defaults changed on the way, so a config written for the original campy records differently here: each run goes into a folder of its own (`sessionFolder`), FLIR cameras get gamma 0.6 (`cameraGamma`) and a USB limit raised when it is too low (`cameraLinkLimitMBps`), videos are written in fragments that survive a crash (`fragmentedVideo`), and an encoder that falls 5 s behind drops frames instead of filling memory (`writeQueueMaxSec`). campy says so at startup for each of these that applies to the config; [Recording folders](docs/recordings.md#defaults-that-changed-the-startup-warnings) lists them, with the setting that brings back the old behaviour. campy also checks the computer before recording and stops if a check fails (`preflight: "warn"` records anyway), and never overwrites a recording.

## Authors
Written by Kyle Severson with contributions from Diego Aldarondo and Iris Odstrcil.

## Credits
Special thanks to Stefan Oline, Tim Dunn, David Hildebrand, Vincent Prevosto, Manuel Levy, and Paul Thompson for helpful comments.

## License
MIT License
