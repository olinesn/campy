# Aiming and focusing the cameras (`campy-aim`)

`campy-aim` opens every camera of a config and shows them live, without recording, to point each one at the arena, focus its lens, and set its aperture and gain. It does what SpinView did for this, for FLIR cameras on Aravis too: on Windows a camera on Aravis is on the WinUSB driver, where SpinView can't see it ([FLIR cameras](flir.md#aravis-instead-of-spinnaker-flirbackend)). Do this before calibrating, as a calibration holds only while focus and zoom stay put ([Calibration](calibration.md#before-calibrating-lens-and-exposure)).

```
campy-aim <config>                                   # a window: every camera, live
campy-aim <config> --text                            # no window: a line per camera each second (over SSH)
campy-aim <config> --text --seconds 10
campy-aim <config> --cameraExposureTimeInUs 1000     # any of campy-acquire's options, after the config
```

**From the panel.** On a rig run from the `campy-session panel` page ([Recording a session from the desktop](recording-a-session.md#2-fill-in-the-experiment-and-check-the-list)), its **Aim cameras** button starts `campy-aim` with the experiment picked on the page and the panel's own `--key value` options, and its window opens on the rig's screen. It is greyed out, with the reason, while anything records, with the page's **Video** switch off, or for a config with no cameras. While the window is open, **Start recording** waits, and a second press starts no second `campy-aim`. When it ends, the page shows its exit code and, if it failed, its `Not opened: ...` lines and its last line, such as `No camera opened.`; everything it printed is in `~/.campy/logs/campy-aim-<date>-<time>.log` and in the panel's black window. While it is open, the page's **Close campy-aim** closes it from the page. The browser asks first ("Close campy-aim?": press OK), as gains not saved in the window are lost. Then `campy-aim` closes its cameras as from its window's close button, through a stop file it looks for five times a second (`--stop-file`, which the panel gives it). Closing the panel itself (Ctrl-C) closes `campy-aim` the same way, and ends it if it hasn't closed within 10 s. Under the rig's lock (`panel.rig_lock`) it runs inside the panel's hold on the lock, as a recording does.

It reads the config as `campy-acquire` does: rig profiles, `extends:` and the options after it ([Configs](configs.md)). It names the cameras as `campy-acquire` does, by `cameraSerials` or by the serials they had at the last recording on this computer ([Configs](configs.md#names-that-follow-the-cameras-serial-numbers)), and it never changes what that remembers. Each camera opens through its make's own code, FLIR through Spinnaker or Aravis as `flirBackend` says, with the config's frame size, pixel format, exposure, gamma and gain. Every camera runs free at a low frame rate, 10 fps (`--rate`), whatever `cameraTrigger` says, so the trigger board needn't be connected or running. Nothing is recorded: no recording folder, video or metadata.

Each camera hands over only its newest frame (`bufferMode: "NewestOnly"`, 3 buffers, for `campy-aim` alone), so the picture and the focus score keep up with a turning lens even if measuring falls behind. A recording's 100 buffers, oldest first, let them trail it by 6.4 s at 10 fps when measuring took 0.3 s a frame. The frames it passes over are skipped on purpose, so it doesn't print the "frame ID skipped … lost before reaching campy" line a recording prints for each camera as it closes.

Before the cameras open it loads OpenCV, which measures the frames, and says so when that takes 2 s or more: MSYS2's OpenCV, which campy on Aravis runs with on Windows, can take 10 s.

It uses the cameras as a recording does, so it can't run beside one, and on a computer shared under a lock (rig-lock's `rig.py`, [Development](development.md#timing-tests-on-a-shared-machine)) it runs under the lock as well. Started from the panel it is inside the panel's lock already, and the panel won't start a recording while its window is open.

A camera that doesn't open, or refuses a setting it needs, is named on one line, `Not opened: Camera0 (...)`, and the others open as usual. A pixel format is the usual one: a mono camera given `pixelFormatInput: "rgb24"`, or a colour camera given another Bayer pattern than its own ([A FLIR camera that can't be set up](flir.md#a-flir-camera-that-cant-be-set-up)). With no camera open, `campy-aim` says `No camera opened.` and ends with exit code 1. If a camera system still doesn't close, it says `Could not close the camera systems: ...` and ends at once, with exit code 1, since Spinnaker's own clean-up would then crash it. Until December 2026, a FLIR camera that failed its setup through Spinnaker, with no other camera open, ended `campy-aim` with Spinnaker's error `-1004`, a traceback and exit code 134.

## What it shows

Each camera's tile has:

- **Its newest frame**, a colour camera's demosaiced, with dashed lines through the frame's centre and a ring at it, for aiming (`l` hides them).
- **Its focus score**: the variance of the image's Laplacian, higher when sharper. It is measured over the middle of the frame, half its width and half its height (the dashed box), or over the whole frame (`c`, or `--focus-region whole`). The number shown is the average of the last 3 frames, beside its highest since the last reset, the peak, which is held. A bar shows the score against the peak, green within 3 % of it. Turn the focus ring slowly one way until the score falls, then back until the bar is full again. `r` starts the peak again for the picked camera, `Shift+R` for every camera. A gain change starts it again too, since the score grows with the gain.
- **Its brightness**: the mean gray level (0–255), a histogram, and the share of pixels clipped at 255 (any channel; a colour camera's raw Bayer pixels). Clipped pixels are drawn in red (`x` turns that off), and the share turns red from 0.1 %. `--text` also gives the share at 0.
- Its gain and frame rate.

The panel beside them lists every camera's gain, focus (as a share of its peak), mean, clipped share and frame rate, with buttons for what the keys do.

**Keys.** Left and right, Tab or 1–9 pick a camera (or click its tile). Up and down change its gain by 1 dB (`--gain-step`), Shift with them by a tenth of that. `z`, Enter or a double click shows the picked camera's centre at 1:1, one frame pixel to one screen pixel, for fine focus; `z` or Esc goes back to every camera. `s` saves the gains. `q` or Esc quits, once you answer **Close campy-aim** to the question it asks first, "Close campy-aim?" (it says when gains changed since the last save would be lost). **Keep it open** is the default, so Enter, Space or Esc keeps it: a key pressed by mistake never closes it. The window's own close button closes it without asking, as do `--seconds`, Ctrl-C and the panel's **Close campy-aim** (where the browser has already asked).

## Aperture and gain

FLIR cameras on a rig share one exposure (`cameraExposureTimeInUs`), set for the fastest motion to be tracked, and are evened out with each camera's gain (`cameraGain`), since a camera's exposure also limits its frame rate. Brightness should match the pose model's training images: an image mean of about 15–35 out of 255 for the lab's models, with almost no clipped pixels ([Models](models.md#recording-for-a-model)).

1. Start with every camera's gain at 0 dB (`--cameraGain 0`).
2. Open each lens's aperture until the brightest part of the arena that matters is just below clipping on that camera, or the mean is at the target. A wider aperture gives less depth of field, so focus after it.
3. Raise the gain of a camera still too dark, with Up and Down. Gain adds noise, so prefer the aperture. With the camera's gamma on (`cameraGamma`, [FLIR gamma](flir.md#flir-gamma-cameragamma)), the image brightens less than the decibels say: the mean goes up by the gain's factor to the power of the gamma (×1.41 for +3 dB is ×1.23 at gamma 0.6).
4. Press `s`. Each camera's gain is written as `cameraGain` into the config file that sets it: the config given, or the rig profile it extends (`campy-aim` then says that the profile's other configs get these gains too); if none does, into the config given. Only that line changes: the file's other lines, its comments (the one at the end of that line too) and its line endings stay as they were. A camera whose gain can't be read or changed keeps the config's value, and items of a `cameraGain` list beyond `numCams` are kept.

The gains apply from the next recording: `campy-acquire` sets every camera's gain as it opens it. A FLIR camera keeps the gain `campy-aim` left it at until then, as it keeps any setting campy makes ([FLIR gamma](flir.md#flir-gamma-cameragamma)).

Changing gain while the camera runs is supported for FLIR cameras (Spinnaker and Aravis) and emulated cameras. An emulated camera's frames are its clip at the config's `cameraGain`, made brighter or darker by a gain changed from there, so the tests can check it. A camera through Aravis without a gain in decibels (only `GainRaw`, like Aravis's fake camera) shows its gain as `?`, and keeps the config's. Basler and RatCam cameras are shown and measured, but their gain can't be changed here.

## `--text`

Without a window, about once a second (`--every`), one line per camera:

```
[3 s]
  Camera0: focus 412.7 (98% of peak 421.0), mean 31, clipped 0.00%, dark 0.12%, gain 0.0 dB, 10.0 fps
```

Once per camera, under the block where its first frame shows, how long that frame took: from the camera starting to grab, and from `campy-aim` reading its config (so the time OpenCV took to load is in the second):

```
  Camera0: first frame 0.1 s after it started, 1.8 s after campy-aim did
```

Until then the camera's line says how long it has waited: `Camera0: no frame yet 4 s after it started, gain 0.0 dB`.

`--seconds` ends it; otherwise Ctrl-C. Its exit status is 1 if a camera sent no frame. The gains can't be changed or saved in this mode, but `--cameraGain [3, 0, 4.5]` after the config tries gains without editing the file.

## Options

| Option | Default | What it does |
|---|---|---|
| `--text` | off | No window: the numbers as lines of text |
| `--seconds` | until closed | End after this many seconds |
| `--rate` | 10 | The frame rate every camera free-runs at (fps) |
| `--focus-region` | `centre` | The focus score over the middle of the frame, or `whole` |
| `--every` | 1 | `--text`: seconds between blocks of lines |
| `--gain-step` | 1 | The window's gain step (dB); with Shift a tenth of it |
| `--stop-file` | none | End, closing the cameras, once this file is there (the panel's **Close campy-aim** writes it) |
| `--png` | none | Save the window as a PNG at the end (with `--seconds`, just before it ends). With no screen (over SSH), set `QT_QPA_PLATFORM=offscreen`; on Windows `campy-aim` then names Windows' fonts for Qt (`QT_QPA_FONTDIR`), without which it draws no text |

Any other option is `campy-acquire`'s, read after the config as it reads them ([Settings reference](config-reference.md)): `--cameraExposureTimeInUs`, `--cameraGain`, `--flirBackend`, `--frameWidth`, and so on. `cameraTrigger` and `frameRate` are taken from `campy-aim`'s own rule above instead.

## Tested

On a GMKtec EVO-X2 (Ubuntu 24.04) with three FLIR Blackfly S BFS-U3-13Y3M, 5 December 2026, with each `flirBackend` (Spinnaker 4 and PySpin; Aravis 0.8.30), from the rig's own profile, whose cameras are triggered on Line3, with no trigger running:

- Every camera opened and free-ran at 10 fps: 50 frames each in 5 s, through both libraries.
- Gains of +3, +4 and +5 dB raised each camera's mean brightness by ×1.41, ×1.59 and ×1.71–1.73 (×1.41, ×1.59 and ×1.77 expected; the last camera had 5–8 % of its pixels at 0 in a dark room, at a 40 ms exposure).
- The cameras took 3, 4.03 and 4.98 dB (their gain steps), and "save gains" wrote `cameraGain: [3, 4.03, 4.98]` over the config's line, keeping its comment.
- `--text` and the window (on Qt's offscreen platform) ran and closed the cameras, and Spinnaker's system, each time.

On the same EVO-X2 through Spinnaker, 8 December 2026, with configs whose `pixelFormatInput` its mono cameras refuse:

- `"rgb24"` and `"bayer_rggb8"`: one `Not opened: Camera0 (...)` line, then `No camera opened.`, and exit code 1. campy 2.10.0 ended the first with `-1004`, a traceback and exit code 134.
- Three cameras, only the first given `"rgb24"`: the other two free-ran at 10 fps for 6 s, and `campy-aim` closed them and Spinnaker's system, with exit code 0.
- `campy-acquire` with the one-camera `"rgb24"` config said why the camera wasn't ready and ended with exit code 1, in 2.10.0 too: its camera processes end without Spinnaker's own clean-up.

On a Dell Pro Tower Plus (Windows 11) with eight FLIR Blackfly S BFS-U3-13Y3M on FLIR's driver, through Spinnaker (PySpin 4), 5 December 2026, from the rig's profile with the camera trigger on Line3 and no trigger running (2 ms exposure, gamma 0.6):

- Every camera opened, named by its serial number, and free-ran at 10 fps: 50 frames each in 5 s.
- Gains of +3, +4 and +5 dB raised the mean brightness by ×1.20–1.23, ×1.32–1.33 and ×1.37–1.43: the gains' ×1.41, ×1.59 and ×1.77 to the power 0.6 (×1.23, ×1.32, ×1.41).
- The cameras took 7.98, 8.99 and 9.97 dB from 5 dB, and "save gains" wrote them into a config file in UTF-8 with a byte-order mark, which it kept.
- `--text` and the window (offscreen, with Windows' fonts) ran and closed the cameras and Spinnaker each time: eight tiles in a grid of three by three, and the panel.

On the same PC through Aravis (MSYS2's Aravis 0.8.36, Python 3.14), 6 December 2026: one camera moved to WinUSB with `aravis-cameras-winusb` for the test and back to FLIR's driver after it, the others left on FLIR's driver, from the rig's profile as above:

- It free-ran at 10 fps from its first second: 50 frames in 5 s.
- Gains of +3, +4 and +5 dB raised the mean brightness by ×1.22, ×1.32 and ×1.40 (gamma 0.6, as above), and "save gains" wrote 8.99 dB.
- `--text` and the window (offscreen) ran, the window drawing its picture, numbers and panel.
- With measuring slowed to 0.3 s a frame, the frames taken were 6.5 s behind the camera through Spinnaker and 6.4 s through Aravis with a recording's buffers, and 0.1 s and 0 s with the newest frame only.
- Through Aravis with the camera still on FLIR's driver, and through Spinnaker with it on WinUSB, `campy-aim` named the camera's driver and the command that moves it, and recorded nothing.
- MSYS2's OpenCV (built with Qt 6, GStreamer and TBB) took about 10 s to load in three runs in a row, and 1.5 s ten minutes later. Before `campy-aim` loaded it ahead of the cameras, it loaded with the first frame, in each camera's thread, and every camera showed "no frame yet" for that long.

The same PC with all eight cameras moved to WinUSB for the test, and back to FLIR's driver after it, 6 December 2026, `--text` for 8 s, twice:

- Every camera free-ran at 10 fps, through Aravis as through Spinnaker, with the same focus scores and brightness to within a grey level.
- Each camera's first frame came as it started (0.0 s), through both libraries. From `campy-aim`'s start the first camera's took 0.8–0.9 s through Spinnaker, and each next camera 0.2–0.3 s more, as the cameras open one after another: the eighth at 2.4–2.6 s. OpenCV loaded in under 2 s (nothing was said).
- Through Aravis, campy now finds the cameras in one listing (8 December 2026, same PC and cameras): the first camera's first frame came 2.1–2.2 s after `campy-aim` started and the eighth's 4.7–4.8 s. Before that change it listed three times, about 1.1 s each, and the first frame took 4.9–5.0 s. On a GMKtec EVO-X2 (Linux, three cameras) the same change took the first frames from 3.9–4.6 s to 1.4–2.1 s.

On a Jetson AGX Orin (Ubuntu 24.04, Arm64) with a colour Blackfly S BFS-U3-28S5C sending raw Bayer frames (`pixelFormatInput: "bayer_rggb8"`, BayerRG8), through Spinnaker 4 and through Aravis 0.8.30, 6 December 2026, in a dim room lit red:

- It free-ran at 10 fps: 50 frames in 5 s, through both libraries.
- The window showed it demosaiced, in colour; its raw red, green and blue sites averaged 27, 13 and 9.
- Gains of +3, +4 and +5 dB raised the mean brightness by ×1.22, ×1.31 and ×1.40 (gamma 0.6), and "save gains" wrote 5 dB. Both libraries gave the same numbers.
- With measuring slowed to 0.3 s a frame, the frames taken were 6.4 s behind the camera with a recording's buffers, through either library, and 0 s with the newest frame only.

Aravis's fake camera (`Aravis.enable_interface("Fake")`, in campy's CI) is opened by `campy-aim --text` with a `cameraTrigger: "Line3"` it can't take: `campy-acquire` stops on it, `campy-aim` free-runs it. It runs at its own 25 fps (it has no frame-rate setting) and has no gain in decibels.
