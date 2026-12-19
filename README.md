# campy

**campy records many cameras at once, in step, straight into compressed video files.** It is free, open-source software for filming animal behaviour: it runs the cameras, saves one video per camera, notes when every frame was taken, and can track the animals in 3D while it records.

## Start here

| If you... | Read |
|---|---|
| record on a rig that someone has already set up | [Recording a session from the desktop](docs/recording-a-session.md): double-click the rig's icon, pick the experiment, press Start. No terminal. |
| have never used a terminal, or never set up a machine-vision camera | [Getting started](docs/getting-started.md): the terminal, installing campy, camera basics, and a first recording with one camera, step by step. |
| want to try campy before you have a camera | [Quickstart](docs/quickstart.md): 15 minutes, with three pretend cameras that play a video of five mice, tracked in 3D. |
| are choosing cameras, lenses and a computer for a new rig | [Hardware](docs/hardware.md): a shopping list with prices, and drawings of how the parts connect. |
| got an error message | [Troubleshooting](docs/troubleshooting.md): search it for the words of the message. |
| already use campy | [Every command](docs/README.md#commands) and [every guide](docs/README.md#guides), in the docs' index. |

![campy's panel while it records three cameras. Each camera has a card: its newest picture, of five white mice in a dark box seen from a different side, and under it the camera's name (Camera0, Camera1, Camera2), a green OK, 30 frames a second, frame 306, 0 dropped and a queue of 0.0 s.](docs/images/panel-recording.png)

*campy recording three cameras, as its panel (a page in the browser) shows them: each camera's newest picture, its frame rate, the frames it dropped, and how much video waits to be written. These are the [Quickstart](docs/quickstart.md)'s three emulated cameras, which play a video of five mice.*

## What campy does

- **Records many cameras at once**, each into its own video file: FLIR and Basler machine-vision cameras, and nir-eye-cam's RatCams. It doesn't record webcams.
- **Compresses the video as it records**, on the computer's graphics card (NVIDIA, Intel or AMD) or on its processor, so that long recordings fit on a disk.
- **Keeps the cameras in step.** With a trigger board (an Arduino or a Teensy), every camera takes each picture at the same moment, and campy lines up every camera's frames afterwards ([Triggering and synchronization](docs/sync.md)).
- **Checks before it records**: the settings, the cameras, the USB connections, the disk and the video encoder, and says in plain words what is wrong. It never records over an earlier recording.
- **Tracks animals while it records** (optional). With a trained [SLEAP](https://sleap.ai) model, `campy-live` finds each animal's body parts in every camera and puts them together in 3D. The result opens in [LUC3D](https://luc3d.sleap.ai).

campy's own rigs record on Windows 11 and Ubuntu 24.04; the quickstart also runs on a Mac.

## What you need

- **A computer** with a USB 3 port for each camera (or a USB 3 card), and a disk with room for the videos. A graphics card is optional for recording: without one, campy compresses on the processor. Live tracking at the cameras' pace needs one ([Hardware](docs/hardware.md)).
- **Cameras**: FLIR or Basler USB 3 cameras, each with a lens and a USB 3 cable, and the maker's software for them (FLIR's Spinnaker, or the open-source Aravis; Basler's pylon).
- **A trigger board**, only to keep several cameras in step (one camera needs none): an Arduino or a Teensy, and a trigger cable for each camera ([Hardware](docs/hardware.md#what-to-buy)).
- **Two free tools**, to install campy: Miniforge (which gives you `conda`) and git.

![A campy rig drawn as a cartoon: three cameras look at two mice in a clear box, one from above and one from each side, with an infrared light beside the top camera. Each camera has a USB 3 cable to the recording computer, whose screen shows the cameras live. A small trigger board on the desk sends a trigger line to every camera, so that they all take each picture at the same moment.](docs/images/hardware-rig.svg)

*A campy rig: cameras around an arena, a small trigger board that makes them take each picture at the same moment, and one computer that records them all. [Hardware](docs/hardware.md#what-to-buy) lists every part, with prices.*

## Install

In a terminal (Miniforge Prompt on Windows; [Getting started](docs/getting-started.md#2-install-campy) explains each step, and how to install Miniforge and git first):
```
conda create -n campy python=3.12 imageio-ffmpeg ffmpeg=8.1 -c conda-forge
conda activate campy
git clone -b master https://github.com/olinesn/campy.git
cd campy
pip install -e .
```
This makes a separate copy of Python for campy (an *environment*, named `campy`), downloads campy and installs it. Run `conda activate campy` in every new terminal before using campy. `campy-acquire --help` checks that it worked.

Then install your cameras' software: [Installation](docs/install.md), step 3. Live tracking runs in a second environment, with PyTorch and sleap-nn: [Live tracking](docs/live-tracking.md#two-python-environments).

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

## Commands

The three above are the ones to start with. Two more come next in most labs:

- `campy-session panel my_camera.yaml` opens the page in the picture above: Start and Stop buttons, every camera's picture, and checks before it records, so that labmates can record without a terminal ([Recording a session from the desktop](docs/recording-a-session.md)).
- `campy-live` tracks the animals in 3D while campy records ([Live tracking](docs/live-tracking.md); the [Quickstart](docs/quickstart.md) tries it without a camera).

[Every command](docs/README.md#commands), about 30, is listed in the docs' index with what it does and its guide.

## Words you'll see

- **terminal**: the window where you type commands: Miniforge Prompt on Windows, Terminal on a Mac or Linux ([Getting started](docs/getting-started.md#1-the-terminal)).
- **environment**: a separate copy of Python with campy's packages, made by `conda`. `conda activate campy` switches a terminal to it, and its prompt then starts with `(campy)`.
- **config**: a text file (`.yaml`) of campy's settings, one `name: value` per line ([Configs](docs/configs.md)).
- **frame, frame rate**: a frame is one picture; the frame rate is how many a camera takes each second (fps).
- **exposure**: how long the camera collects light for each picture, in microseconds (`cameraExposureTimeInUs`). Longer is brighter, but moving animals blur.
- **gain**: electronic brightening, in dB (`cameraGain`). It adds grain, so open the lens's aperture first.
- **trigger**: a pulse that tells a camera to take a picture. A trigger board sends one to every camera at once, to keep them in step ([Triggering and synchronization](docs/sync.md)).
- **free-running**: a camera with no trigger, taking pictures at its own pace (`cameraTrigger: "None"`).
- **encoder**: what compresses the frames into a video file, on the graphics card or the processor ([Video encoding](docs/encoding.md)).
- **launch check**: the checks campy runs before any camera opens. Each prints `OK`, `WARN` (worth knowing) or `FAIL` (campy stops, and says what to change).
- **emulated camera**: a video file that campy plays as if it were a camera (`cameraMake: "emu"`), to try campy or test a computer without cameras ([Recording with campy-acquire](docs/acquire.md#emulated-cameras-cameramake-emu)).
- **calibration**: a file that says where each camera is and how its lens bends the picture, needed to put what the cameras see together in 3D ([Calibration](docs/calibration.md)).
- **SLEAP, LUC3D**: [SLEAP](https://sleap.ai) trains models that find animals' body parts in video; [LUC3D](https://luc3d.sleap.ai) opens campy's tracked recordings in the browser, to check and correct them.

## When something goes wrong

campy says what is wrong before it records: read the `FAIL` lines of its launch check, and any lines after a camera's name. [Troubleshooting](docs/troubleshooting.md) lists the messages seen so far, by their words, with what to do. The most common ones for a new user are in [Getting started](docs/getting-started.md#when-something-goes-wrong).

## Documentation

[The docs' index](docs/README.md#guides) lists every guide, with what each covers: recording, cameras, video encoding, synchronization, live tracking and 3D, models, closed-loop outputs and operant boxes, hardware, and troubleshooting.

## This fork

This repository is a fork of [ksseverson57/campy](https://github.com/ksseverson57/campy), from its `master` of November 2025, with about 380 commits since. Several defaults changed on the way, so a config written for the original campy records differently here: each run goes into a folder of its own (`sessionFolder`), FLIR cameras get gamma 0.6 (`cameraGamma`) and a USB limit raised when it is too low (`cameraLinkLimitMBps`), videos are written in fragments that survive a crash (`fragmentedVideo`), and an encoder that falls 5 s behind drops frames instead of filling memory (`writeQueueMaxSec`). campy says so at startup for each of these that applies to the config; [Recording folders](docs/recordings.md#defaults-that-changed-the-startup-warnings) lists them, with the setting that brings back the old behaviour. campy also checks the computer before recording and stops if a check fails (`preflight: "warn"` records anyway), and never overwrites a recording.

## Authors
Written by Kyle Severson with contributions from Diego Aldarondo and Iris Odstrcil.

## Credits
Special thanks to Stefan Oline, Tim Dunn, David Hildebrand, Vincent Prevosto, Manuel Levy, and Paul Thompson for helpful comments.

## License
MIT License
