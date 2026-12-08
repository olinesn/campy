# Troubleshooting

Problems seen so far, by what you see: the message campy prints, or what is wrong with the recording. Each entry says what causes it and what to do, in a few lines, and links to the page that explains it in full. Search this page for the words of the message you got.

Before recording, campy checks the config and the computer, and most problems show up there as a `FAIL` or `WARN` line of the launch check ([Scaling the number of cameras](encoding.md#scaling-the-number-of-cameras)) or as a config error ([Configs](configs.md#what-campy-checks-before-any-camera-opens)). `ffmpegLogLevel: "warning"` in the config shows ffmpeg's own messages, which campy hides by default.

## Installing

**`campy can't open FLIR cameras: PySpin isn't installed in this Python environment (…)`.** `campy-acquire` and `campy-aim` say this when the environment they run in has no PySpin, the Python part of FLIR's Spinnaker SDK. The message names the environment: check that it is the one you installed PySpin into, and not, say, conda's `base`. Install PySpin there ([Installation](install.md#installation), step 3), or drive FLIR cameras through Aravis instead ([Aravis instead of Spinnaker](flir.md#aravis-instead-of-spinnaker-flirbackend)). For Basler cameras the same message names pypylon. campy 2.10.0 and older printed a Python traceback ending in `ModuleNotFoundError: No module named 'PySpin'` instead.

**`import PySpin` fails, or campy says PySpin `is installed in this Python environment (…), but doesn't load`.** The PySpin wheel must match both the Python it is installed into (its `cp312` tag for Python 3.12) and the Spinnaker SDK installed on the computer (its version, e.g. 4.4.0.246). PySpin for Python 3.12 needs NumPy 2.x, and on Windows and macOS Spinnaker 4.4 or newer. On Linux, upgrade a computer's Spinnaker and its campy environment together. On Windows each PySpin wheel brings its own Spinnaker libraries and uses only the installed SDK's camera driver, so an older environment (PySpin 2.3.0.77) kept recording after its computer's Spinnaker went from 4.2.0.88 to 4.4.0.246 ([Installation](install.md#installation), [Updating Spinnaker on a Windows computer](install.md#updating-spinnaker-on-a-windows-computer)).

**PySpin finds 0 cameras, or SpinView is missing, after installing Spinnaker 4.4 on Windows.** Its installer can fail halfway and still list the SDK in Settings ▸ Apps. The packages it saved can be installed directly, and the USB3 camera driver registered with `pnputil` ([Spinnaker 4.4 on Windows: when the installer fails](install.md#spinnaker-44-on-windows-when-the-installer-fails)).

**Spinnaker (or Aravis) doesn't see a FLIR camera that is plugged in, on Linux.** The user who records can't open the camera's device file. The launch check's `access` line says so and names the file's group. Run `campy-linux-setup` once (it asks for your password), then log out and in if it added you to a group ([Linux: camera access and USB memory](flir.md#linux-camera-access-and-usb-memory-campy-linux-setup)). With Spinnaker installed, its group `flirimaging` decides.

**`campy-align` or `campy-synctest` stops without a word on Windows, exit code `-1066598273` (`0xC06D007F`).** NumPy's line fit crashed Python. In that environment NumPy does its linear algebra with Intel's MKL, and conda-forge's MKL 2026.1 calls two functions (`__atomic_compare_exchange`, `__atomic_load`) that the OpenMP library it comes with (`llvm-openmp` 23) doesn't provide. Recording isn't affected: only the fits after it. To check: `python -c "import numpy as np; print(np.polyfit([0, 1, 2], [1, 3, 5], 1))"` prints nothing. To fix it, switch the environment's NumPy to OpenBLAS: `conda install -n campy -c conda-forge "libblas=*=*openblas" "libcblas=*=*openblas" "liblapack=*=*openblas"`. This swaps three small packages that only tell NumPy which library to use, and adds OpenBLAS (5 MB). NumPy and everything else stay as they are. Seen on the Dell Pro Max Slim FCS1250 in October 2026. After the switch, `campy-align` ran there and wrote exactly the same files as in an environment that never had the problem, and recording with live tracking was as fast as before.

**campy stops with "its camera (serial …) isn't connected, or isn't found".** The config's `cameraSerials` names a camera that isn't there. The message lists the serials that were found. Check that camera's cable and USB port; a camera swapped for another needs its new serial in `cameraSerials` ([Configs](configs.md#names-that-follow-the-cameras-serial-numbers)). Nothing was recorded.

**campy starts with a frame of `!!` lines about camera names.** The rig profile gives no `cameraSerials`, and campy names the cameras either in the order the camera driver lists them (the first recording on that computer, or `rememberCameraNames: False`), or by the serials it remembered while that order changed since the last recording (`... in another order than at the last recording (a cable moved to another USB port?): each kept its name.`), or a remembered camera isn't connected. Check that each name is on the camera you expect (each name's serial is in the lines), then copy the `cameraSerials: [...]` line it gives into the rig profile: from then on each name goes to its serial, and a missing camera stops campy instead ([Configs](configs.md#names-that-follow-the-cameras-serial-numbers)). In campy 2.9.0 and older the names followed the driver's order without a word, so a cable moved to another USB port swapped two cameras' names.

**The launch check FAILs a camera's `cameraSelection`, or `campy-aim` says `Not opened: Camera0 (no flir camera for cameraSelection 0; …)`.** It picks a camera that wasn't found: with three FLIR cameras connected, they are 0, 1 and 2, so `cameraSelection` 3 fails. With `none were found`, no camera of that make is connected: check its cable at both ends, and that it is in a USB 3 port of the computer itself. `campy-aim` opens the cameras it finds and names the others; campy 2.10.0 and older stopped with `IndexError: list index out of range` instead ([Scaling the number of cameras](encoding.md#scaling-the-number-of-cameras)).

## Encoding and ffmpeg

**Every camera's writer stops with a broken pipe, and ffmpeg says `Cannot get the preset configuration: unsupported param (12)`.** ffmpeg 4.3 and older ask the NVIDIA driver for NVENC presets in a way drivers from 591.44 (December 2025) refuse. Use ffmpeg 4.4 or newer: the environment's ffmpeg 8.1 from the install command, or another one set with `ffmpegPath` ([NVIDIA GPU encoding](encoding.md#nvidia-gpu-encoding-nvenc)).

**A broken pipe from ffmpeg, for any other reason.** ffmpeg stopped, and campy says so and ends that camera's recording (`videoError` in its `metadata.csv`), or, with `restartFfmpeg: True`, starts a new ffmpeg and goes on in a new file ([Restarting a stopped ffmpeg](alerts.md#restarting-a-stopped-ffmpeg-restartffmpeg)). Set `ffmpegLogLevel: "warning"` to see ffmpeg's own error ([Helpful tips](encoding.md#helpful-tips)). For NVENC, the launch check encodes test frames with each camera's settings first and prints ffmpeg's error with what it means.

**`ffmpeg stopped taking frames and did not exit within 3 s, stuck on its way out: killed it`.** A camera's ffmpeg stopped (its encoder failed), closed its video file, and then hung on its way out, in a GPU driver call for example. campy killed it, so that the camera stops, or with `restartFfmpeg` goes on in a new file, rather than waiting while its frames are dropped. Its video is whole up to where it stopped. If it comes back, look at the GPU: its driver's messages (on Linux, `journalctl -k`), and, on an AMD GPU under Linux, campy's own GPU alerts ([An ffmpeg that does not exit](alerts.md#an-ffmpeg-that-does-not-exit)). If campy then says the ffmpeg `is still there 10 s after it was killed`, the process is stuck inside the operating system, and campy waits for it. The GPU may then need the computer restarted.

**`Driver does not support the required nvenc API version. Required: 13.1 Found: 13.0`.** That ffmpeg was built for a newer NVENC than the driver has. Update the driver, or use an ffmpeg built for the NVENC version the driver has: BtbN's 8.0 and 8.1 builds are NVENC 13.0 (driver 570 or newer) ([NVIDIA GPU encoding](encoding.md#nvidia-gpu-encoding-nvenc)).

**The launch check says ffmpeg `has no hevc_nvenc encoder`.** conda picked an ffmpeg without NVENC, because the driver is older than 535. Update the driver, or set `ffmpegPath` to an ffmpeg built for an older NVENC ([NVIDIA GPU encoding](encoding.md#nvidia-gpu-encoding-nvenc)).

**The Quick Sync encoder is missing: the launch check says ffmpeg `has no hevc_qsv encoder` (or `h264_qsv`, `av1_qsv`).** conda-forge's ffmpeg for Windows has no Quick Sync. Set `ffmpegPath` to an ffmpeg built with Intel's oneVPL, such as BtbN's builds; `ffmpeg -hide_banner -encoders | findstr qsv` lists what one has ([Intel GPU encoding](encoding.md#intel-gpu-encoding-quick-sync)).

**Every Quick Sync camera stops in the first seconds, ffmpeg saying `Selected ratecontrol mode is unsupported`, `Current resolution is unsupported`, then `Error while opening encoder` and `Function not implemented`.** Intel's runtime refused every setting at once: the encoder could not reach the GPU at that moment, though the launch check had passed. On the Dell Pro Max Slim FCS1250 (Windows 11, October 2026) it happened once, at the first frame, while Remote Desktop moved the session campy ran in to another computer (Windows' `Microsoft-Windows-TerminalServices-LocalSessionManager/Operational` log shows the session disconnecting and reconnecting); the same recording started again 40 s later worked. campy now starts such an ffmpeg again on its empty file, up to 3 times 1 s apart, with no frame lost ([Stop Recording](acquire.md#stop-recording)). Better still, don't connect or disconnect Remote Desktop in the seconds after starting a recording.

**VA-API: the device can't be opened, or `vainfo` lists no encoder.** Install `mesa-va-drivers` (AMD) or Intel's media driver, add the user to the `render` group and log out and in, and set `vaapiDevice` if the GPU isn't `renderD128` ([Helpful tips](encoding.md#helpful-tips)).

**On an AMD Ryzen AI Max, a camera's encoder stalls for half a second at a time, and `journalctl -k` shows `amdgpu: Fence fallback timer expired on ring comp_...`.** Mesa's tiled video surfaces use the GPU's compute engine, which misses interrupts on that chip. campy's default, `vaapiLinearSurfaces: True`, avoids it; check that a config doesn't turn it off ([Helpful tips](encoding.md#helpful-tips)). `campy-acquire` sends an alert when they come back: 3 within 10 minutes ([Alerts](alerts.md#the-gpus-kernel-log-amd-on-linux)).

**The launch check's capacity line FAILs or WARNs.** The cameras on an encoder are more than `campy-encode-sweep` measured it keeping up with on this computer, or more than it tried. A WARN says which `--streams` to measure; a missing table (`no encoder capacity table`) only means the sweep hasn't been run here ([Scaling the number of cameras](encoding.md#scaling-the-number-of-cameras)).

## Cameras

**A FLIR camera records at about 33 fps, or its throughput is 43 MB/s.** A camera that stays plugged in through a computer restart comes back with a USB 2 throughput limit. Shutting down and switching on clears it, and so does `campy-flir-reset` ([FLIR cameras](flir.md#flir-cameras-at-43-mbs-after-a-restart)).

**The launch check says a camera is connected at USB 2 speed (`not USB 3`).** Its cable, hub or port runs at USB 2. Plug it straight into a USB 3 port, with a USB 3 cable ([Scaling the number of cameras](encoding.md#scaling-the-number-of-cameras)).

**A free-running FLIR camera records slower than `frameRate`, or the launch check FAILs its frame rate.** Something holds the camera below `frameRate`: an exposure longer than a frame, its USB throughput limit, or its sensor's readout. campy names which; shorten the exposure, or lower the frame rate or frame size ([Frame rate, frame size and USB limit](flir.md#frame-rate-frame-size-and-usb-limit)).

**`Camera0: campy did not close it last time and left it capped at 80.0 fps. Cap removed, as before.`** A run that stopped without closing the camera (a crash, a kill, a restart) left its frame-rate cap on. campy put back the settings it had found. Nothing to do ([Frame rate, frame size and USB limit](flir.md#frame-rate-frame-size-and-usb-limit)).

**`Camera0: still acquiring from a run that did not close it. Stopped it, so its frame size and pixel format can be set.`** The same, for an acquisition a run left going. campy stopped it. Nothing to do. With a trigger campy doesn't start itself, also check `campy-align`'s report, or unplug the camera first ([Frame rate, frame size and USB limit](flir.md#frame-rate-frame-size-and-usb-limit)).

**A video is scrambled, or the launch check says a camera `would send 640x512 frames, not frameWidth x frameHeight 1280x1024`.** The camera can't take the frame size the config asks for right now. Unplug it and plug it back in, or set `frameWidth` and `frameHeight` to the frames it sends ([Frame rate, frame size and USB limit](flir.md#frame-rate-frame-size-and-usb-limit)).

**`Camera0: frameWidth 1000 rounded up to 1008`.** campy sets FLIR frame sizes in steps of 16. To avoid it, use a multiple of 16 ([Frame rate, frame size and USB limit](flir.md#frame-rate-frame-size-and-usb-limit)).

**`Camera0: frameWidth x frameHeight 1152x1024 changed to 1280x1024`.** A Basler camera's video takes the frame size its `.pfs` file gives the camera, and an emulated camera's the clip's. Set `frameWidth` and `frameHeight` to match to make the message go ([Configuration](configs.md#configuration)).

**The launch check says `could not read its frame size from its cameraSettings` (or `from its clip`).** A Basler camera's `.pfs` file, or an emulated camera's clip, could not be read, or the `.pfs` file sets no `Width` or `Height`. The USB and capacity checks then use `frameWidth` x `frameHeight`, which may not be the size the camera sends. Check the path in `cameraSettings` (relative to the folder campy runs in) or the clip's ([Scaling the number of cameras](encoding.md#scaling-the-number-of-cameras)).

**campy takes about a second longer to start than it should, and the launch check WARNs on `gige`.** Spinnaker searches every network interface for GigE cameras each time it starts. On a computer whose FLIR cameras are all USB3, turn the search off with `campy-flir-reset --gige off` ([Faster startup](flir.md#faster-startup-spinnakers-search-for-gige-cameras)).

**A camera fails to open with Spinnaker's "Could not read the XML URL [-1008]".** Seen once, on one of three cameras; campy then recorded the other two. It opened normally on the next run.

**A FLIR camera's frames look darker or brighter than before.** Since 2.1.0, campy sets gamma 0.6 on FLIR cameras unless the config says otherwise (`cameraGamma`); before, it turned gamma off. `cameraGamma: "Off"` gives the old frames ([FLIR gamma](flir.md#flir-gamma-cameragamma)).

## Starting and stopping a recording

**The config is refused before any camera opens** (an unknown key, a value of the wrong kind or out of range, a key given twice, a per-camera list of the wrong length). campy lists every problem with its file and line, and suggests the key you probably meant. `campy-config check <config>` checks a config without recording ([Configs](configs.md#what-campy-checks-before-any-camera-opens)).

**`my_camera.yaml: there is no such file in <folder>, the folder campy was started in`.** campy looks for a config named without its folder in the folder the terminal is in. `cd` into the config's folder, or give its full path. A folder given instead of the config is named as one (`this is a folder`). Every command that takes a config says it this way; campy 2.10.0 and older printed a Python traceback ending in `FileNotFoundError` instead.

**`... not set: since 2.1.0 the default is ...` at startup.** The config leaves out a setting whose default changed, so it records differently than it did with an older campy. Set the setting to keep either behaviour ([Recording folders](recordings.md#defaults-that-changed-the-startup-warnings)).

**`Stopped before recording: ... already holds a recording, and campy never replaces one.`** With `sessionFolder: False`, campy records into `videoFolder` itself, and a recording is already there. Record into a new folder, or move that one away first ([Stop Recording](acquire.md#stop-recording)).

**campy stops with "The trigger Arduino … did not answer".** Before any camera starts, campy checks that the trigger Arduino responds. Unplug its USB cable and plug it back in (or power-cycle it), then run campy again. The Arduino sometimes stays busy with a command from a run that just stopped.

**campy doesn't exit after Ctrl-C.** A camera is hanging as it closes, in its driver or waiting for its ffmpeg. Press Ctrl-C again: campy stops that camera's process at once and names it ([Stop Recording](acquire.md#stop-recording)).

**A camera is reported after 3 s without frames.** It stopped sending them: a trigger that stopped, a loose cable, or a camera that is gone. campy says so every 30 s while it lasts, and ends that camera's recording when the camera is gone for good ([Stop Recording](acquire.md#stop-recording)).

**A Windows recording slows to a crawl after about 10 minutes.** Windows went into Modern Standby when the screen timed out. campy's `keepAwake` (on by default) asks Windows to stay awake, but if campy was started over SSH with nobody signed in, Windows refuses the screen part. Set the screen timeout to Never.

## What a recording holds

**Frames dropped in the middle of a recording** (`framesDropped` in a camera's `metadata.csv`). The encoder fell behind by more than `writeQueueMaxSec`, usually because the disk stopped taking writes. Some SSDs stall for 10–16 s with nothing in the system logs, even with their power saving off. Raise `writeQueueMaxSec` (60 s for 3 cameras takes up to about 14 GB of memory, used only during a stall), or record to a second drive. campy-acquire says so as it happens: once frames waiting for ffmpeg fill a quarter of `writeQueueMaxSec`, and again when any is dropped, on the console and, with [alerts](alerts.md) set up, as a Slack message: one for all the cameras that stalled at the same moment, not one each.

**`Camera0: could not write frametimes.npy (...)`**, or **`frameTimesError`** in a camera's `metadata.csv` (campy exited with code 1). The disk refused a write of the frame times: a disk error, a USB or network disk that dropped out, or a file another program held (an antivirus scan, a search indexer). The frame times wait in memory and go in with the next write that works, and campy says when they have (`frame times written again`): the files are then whole. `frameTimesError` means they never did. The camera's "frametimes.npy" and "hosttimes.npy" then have the video's first frames, one row each, as many as the error says, and the rest of the video has no frame times. Check the disk (its system log, its SMART status) before the next recording ([Stop Recording](acquire.md#stop-recording)).

**`the camera's frame ID skipped 99 frames: they were lost before reaching campy`** (`flirFramesLost` in `metadata.csv`). Frames were lost on the camera, its USB link or in Spinnaker: campy took frames too slowly, or the USB link is too slow for this frame size and rate. Such a camera numbers its later frames one lower than the others ([Stop Recording](acquire.md#stop-recording)).

**A video can't be opened after a crash: `moov atom not found`.** It was written as a plain MP4 (`fragmentedVideo: False`), whose index is written only as ffmpeg closes it. Keep the default, `fragmentedVideo: True`, so a video stays readable up to its last second ([Video that survives a crash](acquire.md#video-that-survives-a-crash-fragmentedvideo)).

**A video cut off by a power cut won't open in MATLAB on a Mac.** Copy it into a new file: `ffmpeg -fflags +discardcorrupt -i 0.mp4 -c copy 0-repaired.mp4` ([Video that survives a crash](acquire.md#video-that-survives-a-crash-fragmentedvideo)).

**A mono camera's full-range video looks green, or too dark and flat.** campy 2.1.0rc1 and rc2 wrote such Quick Sync and VA-API videos with no colour when ffmpeg was older than 8. Check with ffmpeg's `signalstats` (`UAVG=0` is affected) and re-encode a copy ([Full-range video](encoding.md#full-range-video-colorrange)).

**An H.265 video won't open in MATLAB, QuickTime or Safari on a Mac ("Cannot Decode").** Apple's decoder needs the video tagged `hvc1`, which campy now does. A copy of an older video: `ffmpeg -i 0.mp4 -c copy -tag:v hvc1 0-hvc1.mp4` ([H.265 on a Mac](encoding.md#h265-on-a-mac-matlab-quicktime-safari)).

**An AV1 recording won't play in LUC3D in Safari.** Safari decodes AV1 only on Macs with Apple M3 or newer. Open it in Chrome or Firefox, which decode it on any computer ([AV1 in LUC3D](encoding.md#av1-in-luc3d)).

**H.265 videos won't load in LUC3D in Chrome on a computer without a GPU (or with hardware video decode off).** Chrome has no software H.265 decoder; AV1 recordings play there ([AV1 in LUC3D](encoding.md#av1-in-luc3d)).

**An AV1 video won't open in OpenCV (or SLEAP) on Linux.** OpenCV's Linux wheels can't decode AV1. Use SLEAP's PyAV reader (`sleap-label --video-backend pyav`), or record H.264 or H.265 ([Intel GPU encoding](encoding.md#intel-gpu-encoding-quick-sync)).

**Checking that cameras expose together.** `campy-synctest` measures it from a blinking LED that all cameras see ([Triggering and synchronization](sync.md#checking-that-cameras-expose-together)). `campy-align` puts every camera's frames on the trigger's timeline after recording.

## campy-live

**`campy-live` keeps printing `Waiting for the live feed` after the recording started.** The recording has no live feed: add `liveFeed: True` to the config, or `--liveFeed True` to `campy-acquire`. Both programs must run on the same computer, and `campy-live --name` must match the config's `liveFeedName` if that was changed ([Live pose estimation](live-tracking.md#live-pose-estimation-livefeed-campy-live)).

**`campy-live` says a camera's feed `was left by a recording that ended without closing it`.** The last recording was killed (or crashed) and left its live feed behind. `campy-live` doesn't track those old frames: it waits for the next recording's feed, as usual. Nothing to do.

**`campy-live` misses the start of the recording.** Start it before `campy-acquire`, and wait for `Waiting for the live feed`. If the cameras' frames aren't 1280 × 1024 grey, give `--frame-shape` so the model is ready for them (one shape per camera, separated by commas, when they differ; `campy-session` gives it from the config).

**`campy-live` says `Warning: <camera>'s animals are 0.667 times their size in its own frames`.** That camera's frames are another size than the model was trained on, and `campy-live` resized them to the model's frame size, as sleap-nn does offline. If that camera shows animals at about the size the model learned, keep it at its own pixels: `--camera-fit pixels`, or each camera's scale with `--camera-scale` ([Cameras of different sizes](live-tracking.md#cameras-of-different-sizes)).

**`campy-live` stops with `the cameras' frames have different channels`.** A grey camera and a colour one can't share a set yet: track them in separate runs, or record both in grey.

**`campy-live` takes up to 40 s to start.** The first start with a new model, GPU or update builds compiled copies of the networks, and keeps them for later starts. Start it before the recording and wait for `Waiting for the live feed` ([Compiled networks](live-tracking.md#compiled-networks---engine-on-by-default-with-a-gpu)).

**`--engine auto: ... so the networks run in torch`.** No compiled engine could be made: TensorRT and Triton aren't installed, or one failed (the line says why). campy-live runs anyway, only slower. To get the engines on Windows, install `tensorrt-cu13`, `onnx` and the `triton-windows` that matches PyTorch ([Installing the engine packages](live-tracking.md#installing-the-engine-packages-windows)).

**`campy-live` skips sets.** The model is too slow for this machine and frame rate. A few skipped in the first fraction of a second on CUDA mean the GPU was still at its idle clock: `campy-live` waited over 10 minutes for the feed, so it had stopped holding the clock, and it says so in one line ([Live tracking](live-tracking.md#the-first-sets-after-waiting-for-the-feed)). Skips throughout mean you need a lighter model ([Models](models.md#choosing-one-that-keeps-up)). On a Windows PC with an Intel hybrid CPU, see [Hardware](hardware.md) on pinning.

**`campy-live` is slower than the measurements say.** Check that the GPU keeps its clock up (`--hold-gpu-clock`, on by default with NVIDIA and AMD GPUs), that `campy-live` isn't running on the CPU that handles the GPU's interrupts (it avoids that CPU by default on Windows, `--cpus auto`), and that nothing else uses the GPU ([On Windows](live-tracking.md#on-windows-nvidia-cuda)).

**On a Dell PC, a few seconds of slower sets every 15 minutes, at full GPU clock.** Dell Optimizer's TechHub agent reads the embedded controller through the BIOS twice every 15 minutes, and the BIOS can stop every CPU core while it works. On the Precision 7875 it gave about 9 s of scattered sets 2–4 times slower, then about 2 s more 5.6 minutes later, always at the same minutes past the hour (set by when Dell's agent started, usually when the PC did). To check a PC, run `tools\windows\check_firmware_pauses.ps1` (it changes nothing): if Dell's BIOS provider starts every 15 minutes, compare those times with the slow stretches. campy can't avoid them, but turning the agent off does ([install.md](install.md), step 11: set the DellTechHub service to Disabled, stop it, and end the programs it started; stopping only the service leaves its helper programs running, and they keep reading). `Set-Service DellTechHub -StartupType Automatic; Start-Service DellTechHub` brings it back. It is off on the three Dell PCs here since 7 November 2026. On the Pro Max Slim and the Pro Tower Plus the 15-minute reads don't go through the BIOS. There, the slow sets come instead in the first quarter-hour after the agent starts (up to 24.8 ms from frame to 3D on the Pro Tower Plus). If such slow sets come back after the agent was off, a Dell SupportAssist update may have turned it on again: `Get-Service DellTechHub` shows it. `tools\windows\keep_dell_techhub_disabled.ps1 -Install` keeps it off ([install.md](install.md), step 11). Dell Optimizer's features stop with it, and on a managed PC that is a question for whoever manages it ([Hardware guide](hardware-guide.html), "On a Dell PC, Dell's TechHub agent slows live tracking every 15 minutes").

**"misaligned" sets.** A set's frames reached the computer more than half a frame apart: one camera's frames came late, or a camera lost a frame (`flirFramesLost` in its `metadata.csv`) and numbers its frames one lower than the others. After 3 in a row, `campy-live` finds each camera's frame by its host time and pairs them that way from then on: its console says `Camera2's frames paired again by host time`, and its summary's `feed` has the offsets ([Live pose estimation](live-tracking.md#live-pose-estimation-livefeed-campy-live)). Many such messages from cameras without a trigger mean their frames drift apart in time.

**`Camera2's feed ended at its frame 5791 while the other cameras record on`, or `No frame from Camera2 for 1.0 s`.** That camera was lost or stalled. `campy-live` tracks on with the others; a stalled camera is taken back when its frames come again. Look at `campy-acquire`'s messages for that camera.

**Latencies in steps of 15–16 ms on Windows.** That recording was made before campy took its host times from Windows' precise clock (pull request 118). The steps are the old clock's. A program that writes frames into the live feed itself must stamp them with `campy.clock.HostNs` ([On Windows](live-tracking.md#on-windows-nvidia-cuda)).

**`campy-cage`: `Not saved: the grid lands on most cameras' lines by less than x2`.** The pictures weren't of the empty arena: something stayed in most frames (a calibration board held in the middle, a mouse asleep in a corner), or the box has no 1-inch grid where the cameras look. Look at `calibration.cage_check/sheet.jpg`. Use another recording (one with animals that move about), or `--percentile 25` when what stays is brighter than the floor. campy-session's `cage` step says the same after a recording (`not saved: ...`, in yellow on the panel), and tries again after the next recording with that calibration.

**`campy-cage`: the grid misses the lines near the pictures' edges** (red dots there in its check pictures, green in the middle). That is the calibration's lens model, not the cage: a calibration with one distortion term and the image centre fixed can't follow a strongly curving lens to its edges. The cage doesn't need better (a few millimetres, against its 30 mm margin), but the 3D near the edges has the same error. calibrat3's calibrations fit more of the lens. With one of those, the red is in the pictures' outer third (the walls' upper parts), where the animals hardly go: checked against the grid, it doesn't change the 3D ([3D poses](pose3d.md#the-cage-from-the-enclosures-grid-campy-cage)).

**`campy-cage`: one camera's lines are off in the middle of its picture too** (yellow dots there in its check picture, where the other cameras' are green). That camera has turned or moved since the calibration was made. A small bump is enough: 0.1° is about 1 px. Its 3D is a little off too. Record a new calibration.

**3D poses are wrong, or mice swap between cameras.** Check the calibration first (the lines in `campy-live-view`: [Calibration](calibration.md#calibrating)). If it is good, look at the 2D. False detections outside the cage, or a camera that often misses a mouse, pull wrong pairings into the 3D. A wrong pairing whose 3D lands outside the cage (often metres past it, along the cameras' line of sight) is set aside once the cage is drawn (`k` in `campy-live-view`; [The cage](live-tracking.md#the-cage-3d-outside-it-is-not-found---cage)). A model trained on another rig does this more often, and retraining on the rig's own frames helps most.

## campy-live-view's warnings

The view puts a red label on a camera's tile when something is wrong with it ([Watching it live](live-view.md)):

- **`12.0 FPS`, `NO FRAMES`**: the camera is behind the others or has stopped. Look at `campy-acquire`'s messages for that camera.
- **`LOST 2`**: the camera's own timestamps skipped frames in the last 10 seconds (lost before campy got them).
- **`GAP 1`**: frame numbers are missing from its live feed.
- **`LATE 1`**: frames reached the computer a frame late.
- **`1 FRAME AHEAD`**: the camera's frames of a given number were taken a trigger pulse before or after the others'. A camera kept grabbing after a run that didn't close it. `campy-live` pairs that camera's frames by host time instead. To get the frame numbers right again, stop the recording and start it again.
- **`Camera names swapped? sideL -> sideR, ...`** at the top of the panel: those cameras' pictures match each other's calibration, not their own (checked against the cage's grid at the start of the recording). Their 3D is wrong. Pin each camera's name to its serial number (`cameraSerials` in the rig profile, [Calibration](calibration.md#on-every-rig-once-in-the-rig-profile)), or give `campy-live --calibration-names` in the feed's order. `campy-cage <calibration.toml> <recording> --check` prints every picture against every calibration.
- **`#2  bad 3D: 34 px`** on a mouse: its 3D is far from the cameras' 2D (above `--bad-px`). Usually a false detection or a mouse one camera misses.

**No window over SSH.** Without a desktop, use `campy-live-view --no-window --png <folder>`, which saves every 30th view.

## Exporting and LUC3D

**`campy-live-export` says "the log's frames are not this recording's".** The log is from another recording. Give the `.npy` that campy-live wrote during this one ([Opening a tracked recording in LUC3D](live-tracking.md#opening-a-tracked-recording-in-luc3d)).

**`campy-live-export` says `no node names: the log has no summary; give --skeleton <model folder>`.** The log's summary has no skeleton: a log from campy 2.1.0rc6 or earlier, a campy-live stopped by an error, or one that ran untrained models (`--model random`, which have no body parts to name). Give `--skeleton <the instance model's folder>`, and `--cameras` if the summary is missing ([Opening a tracked recording in LUC3D](live-tracking.md#opening-a-tracked-recording-in-luc3d)).

**`campy-live-export` (or `campy-label-pack`, or the join) says a camera `did not close its recording; N of frametimes.npy's rows are frames its video does not hold ... left out`.** The recording was cut short (a crash, a power cut, campy killed). The frames still on their way to the video were lost; their rows are left out, so each prediction stays on the frame that holds it. Nothing to do ([Recordings](recordings.md#what-is-in-the-folder)).

**`campy-live-export` says a camera's `video is in 2 files ... --only join --force`.** Its ffmpeg was restarted, and the recording then ended in a crash. `campy-session post` skips a recording that didn't stop cleanly unless given `--force`; run the command it gives.

**LUC3D's tab runs out of memory opening a long recording.** File ▸ Load SLP reads the whole file at once; an hour was too much. Export the stretch you want with `campy-live-export --frames FIRST:LAST`, or open the whole recording with File ▸ Load Project or Load Session Folder ([Opening a tracked recording in LUC3D](live-tracking.md#opening-a-tracked-recording-in-luc3d)).

**LUC3D shows no video on Windows: "HEVC (H.265) video, which this browser cannot decode".** This is a limit of the browser, not of campy or LUC3D: Chrome has no H.265 decoder of its own. It decodes H.264 and AV1 itself, on the processor, but for H.265 it borrows the GPU's hardware decoder, and without one it can't play the video at all (Edge is the same). A Windows virtual machine with no GPU passed through to it is the usual case: chrome://gpu, or the graphics adapter in Device Manager, shows "Microsoft Basic Render Driver". Give the machine a GPU with an H.265 decoder and install its maker's driver; Chrome needs no add-on. It needn't be a graphics card: most modern CPUs have a built-in GPU that is enough (Intel 6th generation or newer, AMD Ryzen with Radeon graphics). Cards work too (NVIDIA GTX 950/960 or newer, AMD from about 2015). On a virtual machine, pass the host's GPU through to it. Over Remote Desktop, also turn on the Group Policy "Use hardware graphics adapters for all Remote Desktop Services sessions" if Chrome still doesn't use the GPU. Without a GPU, open the session on a Mac, where Chrome and Safari decode H.265, or make H.264 copies that keep every frame: `ffmpeg -i 0.mp4 -c:v libx264 -crf 18 -pix_fmt yuv420p -fps_mode passthrough -an h264/0.mp4`.

**LUC3D can't open folders, in Brave.** Brave turns off the file access LUC3D uses. Use Chrome or Edge, or turn on brave://flags/#file-system-access-api.

## campy-infer

**`campy-infer` says a `.slp` `is already there, but it was made by other models` (or `holds the first 1000 frames`): `NOT run`, and ends with exit status 1.** The `.slp` beside the video was made another way: by other models, by a `--frames` trial given the full run's name, or by a run that stopped early. campy-infer left it alone instead of taking it for this run's result. Give `--overwrite` to replace it, or `--name` to write this run under another name ([Offline inference](offline-inference.md#how-to-run-it)).

**`campy-infer <session folder>` says a camera's `video is in 2 files ... Join them into one first`.** That camera's ffmpeg was restarted during the recording. Run the `campy-session post ... --only join` command it gives, then campy-infer again: it then runs `0.joined.mp4`, whose frames are numbered as campy numbered them.

## Timing tests

**A timing run's log ends `RIG_CONTAMINATED`.** Something outside the run used the GPU, the encoder, the cameras, the trigger, or a lot of CPU or disk for more than a moment (2 looks in a row, or more than a fifth of the run) while it ran. Its numbers can't be compared; the log names what it saw, with the load's peak and how long it lasted. Run it again when the machine is quiet ([Timing tests on a shared machine](development.md#timing-tests-on-a-shared-machine)). If it is the same always-running program every time, such as the IT security agent, it can go in the machine's `background.json` ([Which load counts](https://github.com/olinesn/rig-lock#which-load-counts-and-background-programs)).

**A timing run's log ends `RIG_CLEAN_BACKGROUND`.** Only programs listed in the machine's `background.json` (an IT security agent, say) took the CPU or disk load above the limits, within their ceilings and for no more than a quarter of the run. Its numbers count as clean; the line names the programs, their peak and how long they ran. A script that needs a machine with nothing else running uses `rig.py run --strict`, under which this run would have been `RIG_CONTAMINATED`.

**A timing run's log ends `RIG_CLEAN (brief load outside the job ...)`.** Another program's load went over the limits for a single look, not long enough to count. The run is clean; the `LOAD` line in the log says what it was.

**A timing run's log ends `RIG_ABORTED`, or has no `RIG_` line.** The run was stopped before its job ended: by Ctrl-C, `kill`, a closed terminal or SSH session, or an error inside `rig.py`, which the last line names. With no `RIG_` line, `rig.py` itself was killed outright. Its numbers can't be trusted, even if nothing else was seen until then; run it again. To keep a run going after the terminal or SSH session closes, start it with `setsid` or `nohup`.

**On Windows, the log blames `SearchIndexer.exe`, often at 100 MB/s or more.** Windows Search is indexing the user folder, usually because a Python environment there was created or updated: conda keeps its environments in the user folder, and on one PC a single new file there made the indexer read about 10 GB of its own index. Exclude the environment folders (for example `C:\Users\<you>\miniconda3`) under Settings > Privacy & security > Searching Windows > Excluded folders, or run `tools\windows\exclude_from_search_index.ps1 -AlsoSoftware` as administrator ([Installation](install.md), step 8). The environments work as before. Removing a large folder from the index keeps the indexer busy for several minutes, so wait before the next timing run. Windows Search doesn't index recordings outside the user folder, such as `C:\campy_data`; a recording folder inside it (Documents, Videos, the Desktop) should be excluded too ([Hardware guide](hardware-guide.html), "Keep Windows Search out of the Python environments").
