# Getting started: no command line or camera experience needed

This page is for anyone who hasn't used a terminal or set up a machine-vision camera before. It goes from nothing installed to a video from one camera, in four parts, and each part ends with a check that it worked:

1. [The terminal](#1-the-terminal): what it is, and the few things you need to know.
2. [Install campy](#2-install-campy): two free tools, then campy itself.
3. [Camera basics](#3-camera-basics): the parts of a camera, and the settings that decide the picture.
4. [Your first recording](#4-your-first-recording-with-one-camera): one camera, from plugging it in to watching the video.

No camera yet? After part 2, the [quickstart](quickstart.md) records three pretend cameras playing a video of mice, so you can see campy work before buying anything. Recording on a rig that someone has already set up? You don't need any of this: see [Recording a session from the desktop](recording-a-session.md).

## 1. The terminal

campy has no window to start it from: you start it by typing a command into a *terminal* (also called the command line, the console or the prompt). A terminal is a window where you type a command, press Enter, and the computer prints its answer below.

**Opening one:**

- **Windows**: use **Miniforge Prompt**, from the Start menu, once you have installed Miniforge in [part 2](#2-install-campy). Use it for every campy command on this page: the ordinary Command Prompt and PowerShell don't know the `conda` command.
- **Mac**: **Terminal**, in Applications ▸ Utilities (or press Cmd+Space and type *Terminal*).
- **Ubuntu Linux**: press Ctrl+Alt+T.

**Using it:**

- **Copy each command from this page exactly**, paste it into the terminal, and press Enter. To paste: Ctrl+V (or a right-click) on Windows, Cmd+V on a Mac, Ctrl+Shift+V on Ubuntu.
- **Wait for the prompt to come back** before typing the next command. The prompt is the text before the cursor; it ends in `>` on Windows and `$` or `%` on a Mac or Linux. A command that is still running shows no prompt.
- **The prompt says where you are.** It shows the folder the terminal is in, and, once you have made campy's environment (part 2), its name in brackets, `(campy)`. A command that names a file (`my_camera.yaml`) looks for it in that folder.
- **Moving between folders:** `cd campy` goes into the folder `campy`, `cd ..` goes back up one, and `dir` (Windows) or `ls` (Mac, Linux) lists what is in the folder you are in. A new terminal starts in your home folder.
- **Stopping a program:** Ctrl+C (on a Mac too: Control, not Command). For a recording, press it once and wait: campy closes every video before it ends.
- **Up arrow** brings back the commands you typed before, to run one again or change it.
- **Errors are normal.** A command that fails prints why, and nothing is harmed. Read the last few lines: that is usually where the reason is.

## 2. Install campy

campy needs two free tools first:

- **Miniforge** gives you `conda`, which makes a separate copy of Python just for campy, called an *environment*, so that campy's packages can't clash with any other program's.
- **git** downloads campy, and keeps it up to date. It is needed before installing campy, which downloads one of its parts with it.

### Miniforge

- **Windows**: download the Windows installer from [conda-forge.org/download](https://conda-forge.org/download/), run it, and keep every suggested choice. Then open **Miniforge Prompt** from the Start menu.
- **Mac and Linux**: in a terminal, run these two commands. The first downloads the installer for your computer, the second runs it:
  ```
  curl -L -O "https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-$(uname)-$(uname -m).sh"
  bash Miniforge3-$(uname)-$(uname -m).sh
  ```
  Press Enter to read the licence (Space pages through it), type `yes` to accept it, press Enter to keep the suggested folder, and answer `yes` when it asks whether to initialize conda. Then close the terminal and open a new one.

**Check:** `conda --version` prints a version number.

### git

- **Windows**: download it from [git-scm.com/downloads](https://git-scm.com/downloads), run the installer and keep every suggested choice. Then close Miniforge Prompt and open it again.
- **Mac**: type `git --version` in the terminal. If git isn't there, macOS offers to install Apple's command line tools, which include it: click **Install**.
- **Ubuntu**: `sudo apt install git` (it asks for your password; nothing shows as you type it).

**Check:** `git --version` prints a version number.

### campy

Run these five commands one at a time, each once the one before has finished:

```
conda create -n campy python=3.12 imageio-ffmpeg ffmpeg=8.1 -c conda-forge
conda activate campy
git clone -b master https://github.com/olinesn/campy.git
cd campy
pip install -e .
```

What each one does:

1. `conda create ...` makes an environment named `campy`, with Python 3.12 and ffmpeg (the program that compresses the video). It lists what it will install and asks `Proceed ([y]/n)?`: press Enter. This takes a few minutes.
2. `conda activate campy` switches the terminal to that environment: the prompt now starts with `(campy)`. **Do this in every new terminal** before running a campy command.
3. `git clone -b master ...` downloads campy into a new folder named `campy`, inside the folder you are in. `master` is the released version.
4. `cd campy` goes into that folder.
5. `pip install -e .` installs campy and everything it needs (`.` means "this folder"). It runs campy from this folder, so keep the folder where it is.

**Check:** `campy-acquire --help` prints a long list of campy's settings, starting with `usage: campy-acquire`.

**Coming back later:** open a terminal (Miniforge Prompt on Windows), then:
```
conda activate campy
cd campy
```

**Updating campy** to the newest release, from inside the `campy` folder with the environment active:
```
git pull
pip install -e .
```

## 3. Camera basics

campy records *machine-vision cameras*: small cameras made for science and industry, controlled entirely by the computer. A camera has no screen, buttons or settings menu of its own; campy sets everything each time it opens it. campy works with FLIR and Basler cameras and with nir-eye-cam's RatCams. It doesn't record webcams. campy's own rigs use the FLIR Blackfly S; [Hardware](hardware.md#what-to-buy) is a shopping list for a whole rig, with prices, and a drawing of each part.

### The parts

- **The camera.** It comes as mono (black and white) or colour, and the two need different settings below, so check which you have: the label or the seller's page says (for a Blackfly S, `BFS-U3-13Y3M` is the mono model and `BFS-U3-13Y3C` the colour one). Mice are often filmed under infrared light, which they barely see, so the light can stay on through their night; that needs a mono camera, since FLIR's colour models have a filter that blocks infrared ([Lighting](hardware.md#lighting)).
- **The lens.** It screws onto the front of the camera (the Blackfly S takes C-mount lenses). It has rings you turn by hand: **focus**, and **aperture** (the f-number: a smaller number lets in more light, but less of the scene is in focus at once). Some lenses also zoom, and have small screws to lock the rings once set.
- **The USB 3 cable.** It carries the pictures and powers the camera. Plug it straight into a USB 3 port on the computer, not through a hub. A USB 3 port is often blue inside, or marked SS; a camera on a USB 2 port can't send pictures fast enough, and campy says so before it records (`not USB 3`).
- **The trigger cable** (only for several cameras in step, below). A thin cable with a small plug on the camera's back, which carries the pulses that tell the camera when to take each picture.
- **The light.** It must not flicker: with the short exposures that keep a moving animal sharp, an LED dimmed by switching it on and off (PWM) makes every picture a different brightness. Use lights driven by constant current ([Lighting](hardware.md#lighting)).

### The settings that decide the picture

Each setting is a line of campy's config file ([part 4](#4-your-first-recording-with-one-camera)).

| Setting | Config line | What it does |
|---|---|---|
| Frame rate | `frameRate: 80` | Pictures per second (fps). More catches faster movement, and makes bigger files. |
| Exposure | `cameraExposureTimeInUs: 1500` | How long the camera collects light for each picture, in microseconds (1,500 µs = 1.5 ms). Longer makes a brighter picture, but a moving animal blurs. It must be shorter than the time between pictures: at 80 fps, 12,500 µs. |
| Gain | `cameraGain: 0` | Brightens the picture electronically, in decibels (dB). It adds grain ("noise"), so open the lens's aperture first and add gain only if the picture is still too dark. |
| Frame size | `frameWidth: 1280`<br>`frameHeight: 1024` | The picture's size in pixels. Your camera's largest size is on the maker's page for its model (1280 × 1024 for a Blackfly S BFS-U3-13Y3M). On a FLIR camera a smaller size is cut from the middle of the picture, and campy says if a size doesn't fit the camera. |
| Mono or colour | `pixelFormatInput: "gray"` | `"gray"` for a mono camera. A colour camera takes its colour pattern instead, such as `"bayer_rggb8"`: [Colour cameras](flir.md#color-cameras-the-bayer-pattern) says which. |
| Trigger | `cameraTrigger: "None"` | `"None"` lets each camera take pictures at its own pace. For a trigger board, the camera's input line, such as `"Line3"`. |
| Where videos go | `videoFolder: "./test"` | The folder recordings go into. `./` means "inside the folder the terminal is in". |
| How long | `recTimeInSec: 30` | campy stops by itself after this many seconds. |

Focus and aperture are set by hand, on the lens. `campy-aim` ([part 4](#4-your-first-recording-with-one-camera)) shows the camera live with a focus score and a brightness meter while you turn the rings.

### When you need a trigger

Without a trigger (`cameraTrigger: "None"`), a camera takes pictures at its own pace. That is all you need for one camera, and for a first recording.

With several cameras, each running at its own pace takes its pictures at slightly different moments from the others. To compare cameras picture by picture, or to track animals in 3D, the cameras need a *trigger*: a small board (an Arduino or a Teensy) that sends every camera a pulse for each picture, so that all of them take it at the same moment. [Triggering and synchronization](sync.md) explains how to set one up, and [Hardware](hardware.md#what-to-buy) has drawings of the wiring.

## 4. Your first recording with one camera

### Install the camera maker's software

campy talks to the camera through its maker's software, which you install once per computer. [Installation](install.md), step 3, has the details for each:

- **FLIR**: the Spinnaker SDK from FLIR's website (it needs a free FLIR account), and its Python part, PySpin, installed into the `campy` environment. Or campy can drive FLIR cameras through the free, open-source Aravis library instead, with no Spinnaker ([Aravis instead of Spinnaker](flir.md#aravis-instead-of-spinnaker-flirbackend)).
- **Basler**: pylon from Basler's website, and its Python part, pypylon, installed into the `campy` environment.
- **FLIR cameras on Linux**: also run `campy-linux-setup` once (it asks for your password), so that you can open the cameras without being an administrator ([FLIR cameras](flir.md#linux-camera-access-and-usb-memory-campy-linux-setup)).

Then plug the camera into a USB 3 port.

### Make a config file

A *config* is a text file of settings, one per line, that you give to every campy command. Its name ends in `.yaml`. Start from one of the examples in campy's `configs` folder. In the terminal, inside the `campy` folder, with the environment active, copy the example for your camera to a file of your own:

| Camera | Windows | Mac and Linux |
|---|---|---|
| FLIR | `copy configs\campy_config_1cam_flir.yaml my_camera.yaml` | `cp configs/campy_config_1cam_flir.yaml my_camera.yaml` |
| Basler, mono | `copy configs\campy_config_1cam_mono.yaml my_camera.yaml` | `cp configs/campy_config_1cam_mono.yaml my_camera.yaml` |

Open it in a text editor: `notepad my_camera.yaml` on Windows, `open -e my_camera.yaml` on a Mac, `gnome-text-editor my_camera.yaml` on Ubuntu. Check these lines, change what doesn't fit your camera, and save:

- `frameWidth` and `frameHeight`: your camera's picture size (FLIR; a Basler camera takes its size from the `.pfs` file the config names).
- `pixelFormatInput`: `"gray"` for a mono camera, or a colour camera's pattern (FLIR).
- `recTimeInSec`: 10 is enough for a first try.

A config's rules: each line is `name: value`, with a space after the colon; text goes in double quotes (`"flir"`); spaces, never tabs, at the start of a line; everything after a `#` is a note for people, which campy ignores.

**Check:** `campy-config check my_camera.yaml` reads the config as campy would, without opening a camera, and prints `OK` with its name, or what is wrong, line by line. For example:

```
FAIL  my_camera.yaml
    my_camera.yaml:3: unknown key "framRate". Did you mean "frameRate"?
```
```
FAIL  my_camera.yaml
    my_camera.yaml:2: cameraMake: 'FLIR' is not "basler", "flir", "ratcam" or "emu". Did you mean "flir"?
```
```
FAIL  my_camera.yaml
    my_camera.yaml:3: campy can't read this YAML (could not find expected ':')
```
The number after the file's name is the line to fix. The last message usually means a missing space after a colon, or a missing quote, on that line or the one before.

### Look through the camera

```
campy-aim my_camera.yaml
```
A window opens with the camera live, recording nothing ([Aiming and focusing](aim.md)). Point the camera at the arena, then:

1. **Brightness**: open the lens's aperture until the brightest part of the arena that matters is just short of the red, which marks pixels too bright to show detail.
2. **Focus**: turn the focus ring slowly one way until the focus score falls, then back until its bar is full again.
3. **Gain**, if the picture is still too dark: the Up and Down arrow keys, then `s` saves the gain into your config.

`q` or Esc closes the window.

### Record

```
campy-acquire my_camera.yaml
```
Before it opens the camera, campy checks the config and the computer (the encoder, the USB ports, the disk) and prints a line for each check: `OK`, `WARN` (worth knowing, campy goes on) or `FAIL` (campy stops, and says what to change). On a new computer a `WARN` that there is no encoder capacity table is expected: it matters only for rigs with many cameras ([Video encoding](encoding.md#scaling-the-number-of-cameras)). Then it prints the folder it records into, opens the camera and prints what it set (`Camera0 ready to trigger: flir Blackfly S ...`), and shows the camera in a window while it records. It stops after `recTimeInSec` seconds, or when you press Ctrl+C. Either way, **wait until the prompt comes back**: campy is closing the video. [Recording with campy-acquire](acquire.md) explains every message.

### Find the video

Each recording goes into a new folder, named by the date and time it started, inside `videoFolder`, so no recording ever replaces another:

```
test/
  2026-12-07_14-05-09/
    session.json        how the recording was made
    Camera0/
      0.mp4             the video
      metadata.csv      the camera's settings, and how many frames it recorded
      frametimes.npy    when each frame was taken (for analysis in Python)
```
Open `0.mp4` in any video player. On Windows, `explorer test` opens the folder; on a Mac, `open test`; on Ubuntu, `xdg-open test`. [Recording folders](recordings.md) explains every file.

## When something goes wrong

- **`'campy-acquire' is not recognized`, or `command not found`**: the environment isn't active in this terminal. Run `conda activate campy`, and check that the prompt starts with `(campy)`.
- **`'conda' is not recognized`** (Windows): you are in the ordinary Command Prompt or PowerShell. Open **Miniforge Prompt** instead.
- **`my_camera.yaml: there is no such file in ..., the folder campy was started in`**: the terminal is in another folder than the config. `cd` into the folder that holds it (`cd campy`), or give the config's full path. (campy 2.10.0 and older printed a long error ending in `FileNotFoundError` instead.)
- **`campy can't open FLIR cameras: PySpin isn't installed in this Python environment (...)`** (or Basler cameras and pypylon): the camera maker's Python part isn't in the environment campy runs in. Install it with `(campy)` at the start of the prompt ([Install the camera maker's software](#install-the-camera-makers-software)).
- **The camera isn't found** (`campy-aim` says `Not opened: Camera0 (no flir camera for cameraSelection 0; none were found. ...)`, or `for it` instead of `for cameraSelection 0` once campy has recorded with that camera, and `campy-acquire`'s launch check says the same): check that its cable is pushed in at both ends and plugged into a USB 3 port on the computer itself, that the maker's software is installed, and, on Linux, that `campy-linux-setup` has run.
- **Anything else**: [Troubleshooting](troubleshooting.md) lists the messages campy prints, with what to do. Search it for the words of yours.

## Next steps

- **More than one camera**: set `numCams`, and name each camera by its serial number (`cameraSerials`), so the names stay right when a cable moves to another port ([Configs](configs.md#names-that-follow-the-cameras-serial-numbers)). `configs` has examples for 3 and 6 cameras.
- **Cameras in step**: a trigger board ([Triggering and synchronization](sync.md)).
- **3D**: calibrate the cameras ([Calibration](calibration.md)).
- **Tracking animals while recording**: the [quickstart](quickstart.md), then [Live tracking](live-tracking.md).
- **A desktop icon for labmates who don't use a terminal**: `campy-session shortcut` ([Recording a session from the desktop](recording-a-session.md#for-the-person-who-sets-up-the-rig)).
- **Every setting**: the [settings reference](config-reference.md).
