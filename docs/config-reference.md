# campy-acquire settings

<!-- Generated from campy/configschema.py by `campy-config reference > docs/config-reference.md`. Edit the table there, not this page: a test fails when the two differ. -->

Every key a campy config file can have, and its command-line option (`--key value` means what `key: value` means in the file). "Per camera" says how a list is read: *one, or one per camera* takes one value for every camera or a list with a value for each, in camera order; *one per camera* (`cameraNames`, `cameraSelection`) needs a list with a value for each camera, and takes one value alone only with `numCams: 1`; *one for the rig* refuses a list. A number is never `.inf` or `.nan`. A config can also start with `extends: <rig profile or file>`, which takes every setting the config doesn't give from that file. [Configs](configs.md) explains profiles and how campy checks a config; `campy-config show` prints where each setting of a config came from.

## Recording

| Key | Default | Takes | Per camera | What it does |
|---|---|---|---|---|
| `numCams` | `1` | a whole number, 1 or more | one for the rig | Number of cameras. |
| `cameraNames` | from numCams | text | one per camera | Names assigned to the cameras in the order of cameraSelection. Default: Camera0, Camera1, ... |
| `cameraSelection` | from numCams | a whole number, 0 or more | one per camera | Selects and orders camera indices to include in the recording. List length must be equal to numCams. Default: 0, 1, ... |
| `cameraSerials` | `"None"` | IDs, text or numbers | one per camera | Each camera's serial number, in the order of cameraNames: each name then goes to the camera with that serial, wherever the camera driver lists it, instead of to cameraSelection's place in the list. A serial that isn't connected stops campy before anything records, naming the camera and the serials found. Default: none (each name goes to the serial it had at the last recording on this computer, rememberCameraNames, or else by cameraSelection). |
| `rememberCameraNames` | `True` | True or False | one for the rig | Without cameraSerials or a cameraSelection of its own, each camera name goes to the camera (by its serial number) it had at the last recording on this computer (~/.campy/camera-names.json), wherever the camera driver lists it now: a cable moved to another USB port no longer swaps the names. A camera not seen before takes a free name in the driver's order. FLIR and Basler cameras. False names them in the driver's order, as before 2.10.0, and leaves the file as it is: nothing read, nothing written. |
| `videoFolder` | `"./test"` | text, as typed | one, or one per camera | Folder in which to save videos. Each run records into a new folder inside it, named by the date and time it started (sessionFolder). |
| `sessionFolder` | `True` | True or False | one, or one per camera | Record each run into a new folder inside videoFolder, named by the date and time it started, e.g. 2026-10-18_17-30-05 (default: True). False records into videoFolder itself, and stops if a recording is already there. |
| `labelCalibrationFolder` | `True` | True or False | one for the rig | A calibration recording's folder (videoFilename with "calibration" in it) ends in _calibration, after the date and time it started: 2026-12-18_14-30-05_calibration, so it is told from a recording beside it, on a share and in LUC3D (default: True). False names it by the date and time only, as campy 2.12.0 and older did. A live: calibration: folder finds the newest calibration either way. |
| `sessionPath` | `"None"` | text, as typed | one for the rig | Record into this folder instead of a new one inside videoFolder (default: None). It is made if it is not there, and campy stops if a recording is already in it. For a program that starts campy-acquire and chose the folder itself (campy-session). |
| `stopFile` | `"None"` | text, as typed | one for the rig | Stop the recording, as Ctrl-C does, once this file is there (default: None); "now" in it is a second Ctrl-C. For a program that started campy-acquire, or a run started over SSH. campy stops at once if it is there already, and removes it once it has stopped. |
| `videoFilename` | `"0.mp4"` | text, as typed | one, or one per camera | Name for video output file. A name with "calibration" in it (0-calibration.mp4) is a calibration video: it goes into &lt;camera&gt;/calibration_images/. |
| `frameRate` | `100` | a number above 0 | one, or one per camera | Frame rate equal to trigger frequency. |
| `recTimeInSec` | `10` | a number above 0 | one for the rig | Recording time in seconds. |
| `keepAwake` | `True` | True or False | one for the rig | Keep the computer out of sleep and standby while recording, from campy-session's start to the end of its steps after the recording, and while the panel copies it, screen included (default: True). A Windows PC with Modern Standby otherwise goes into standby when its screen times out, and the recording slows to a crawl. |

## Cameras

| Key | Default | Takes | Per camera | What it does |
|---|---|---|---|---|
| `cameraMake` | `"basler"` | "basler", "flir", "ratcam" or "emu" | one, or one per camera | Company that produced the camera. Currently supported: 'basler', 'flir', 'ratcam' (nir-eye-cam), 'emu' (plays a video file). |
| `flirBackend` | `"spinnaker"` | "spinnaker" or "aravis" | one for the rig | The library that drives FLIR cameras: "spinnaker" (FLIR's Spinnaker and PySpin, the default) or "aravis" (Aravis, open source: no Spinnaker needed). Both make the same settings and record the same frames. On Windows a camera Aravis drives must be on Microsoft's WinUSB driver, and Spinnaker then no longer sees it. See docs/flir.md, "Aravis instead of Spinnaker". |
| `cameraSettings` | `"None"` | text, as typed | one, or one per camera | Path to camera settings file. |
| `frameWidth` | `1152` | a whole number, 1 or more | one, or one per camera | Frame width in pixels. |
| `frameHeight` | `1024` | a whole number, 1 or more | one, or one per camera | Frame height in pixels. |
| `cameraDebug` | `False` | True or False | one, or one per camera | Flag to turn on camera debug mode. |
| `cameraTrigger` | `"None"` | text | one, or one per camera | String indicating trigger input to camera (e.g. 'Line3'). |
| `cameraOut` | `2` | a whole number, 0 or more | one, or one per camera | Integer indicating camera output line for exposure active signal (e.g. 2). |
| `bufferMode` | `"OldestFirst"` | "OldestFirst", "NewestFirst", "NewestOnly" or "OldestFirstOverwrite" | one, or one per camera | Type of buffer to use in camera (default: 'OldestFirst'). |
| `bufferSize` | `100` | a whole number, 1 or more | one, or one per camera | Size of buffer to use in camera in frames (default: 100). |
| `cameraExposureTimeInUs` | `1500` | a whole number above 0 | one, or one per camera | Exposure time (in microseconds) for each camera frame. |
| `cameraGain` | `1` | a number, 0 or more | one, or one per camera | Intensity gain applied to each camera frame. The highest gain depends on the camera (18 dB on a Blackfly S BFS-U3-13Y3M). |

## FLIR cameras

| Key | Default | Takes | Per camera | What it does |
|---|---|---|---|---|
| `cameraGamma` | `0.6` | a number above 0, or "Off" | one, or one per camera | FLIR cameras: the gamma the camera applies to each frame (Gamma, with GammaEnable on): brightness out = brightness in ^ cameraGamma, so below 1 brightens the dark and middle grays and leaves black and white where they are. Default 0.6. 'Off' turns the camera's gamma off (GammaEnable False: brightness in proportion to the light, what disableGamma True did). A value the camera cannot take is set to its nearest limit (a Blackfly S takes 0.25 to 4), and metadata.csv's gamma says what the camera has. Basler cameras take gamma from their .pfs file. |
| `disableGamma` | replaced by `cameraGamma` | True or False | one, or one per camera | Replaced by cameraGamma, and read as it: True is cameraGamma 'Off', False is the default, 0.6. |
| `cameraLinkLimitMBps` | `"auto"` | a number above 0, or "auto" or "None" | one, or one per camera | FLIR USB3 cameras: the camera's USB throughput limit (DeviceLinkThroughputLimit). 'auto' (default) raises it to the camera's maximum when it is too low for frameRate; a number sets it in MB/s; 'None' leaves the camera's own limit. |

## RatCam (nir-eye-cam) cameras

| Key | Default | Takes | Per camera | What it does |
|---|---|---|---|---|
| `ratcamPorts` | `"None"` | text | a list | RatCam serial ports, e.g. ['/dev/ttyACM1']; 'sim' is a simulated camera. Default: every RatCam found by USB, in order of serial number. |
| `ratcamGain` | `0` | a whole number from 0 to 28 | one, or one per camera | RatCam analog gain code (the firmware's AGAIN): RP2040 0-3 (1x-8x), ESP32-P4 0-28. |
| `ratcamLed` | `0` | a whole number from 0 to 1000 | one, or one per camera | RatCam IR LED level, 0-1000 (ESP32-P4: on or off). 0 (the default) = off. |
| `ratcamSyncOut` | `False` | True or False | one, or one per camera | Drive the random sync pulse train on this RatCam's SYNC_OUT (one camera per rig). |

## Compression

| Key | Default | Takes | Per camera | What it does |
|---|---|---|---|---|
| `ffmpegLogLevel` | `"quiet"` | "quiet", "panic", "fatal", "error", "warning", "info", "verbose", "debug" or "trace" | one, or one per camera | Sets verbosity level for ffmpeg logging. ('quiet' (no warnings), 'warning', 'info' (real-time stats)). |
| `ffmpegPath` | `"None"` | text, as typed | one for the rig | Location of ffmpeg binary for imageio. |
| `pixelFormatInput` | `"rgb24"` | text | one, or one per camera | Pixel format input. Use 'gray' for mono, 'rgb24' for RGB, or the 8-bit Bayer pattern the camera has: 'bayer_rggb8', 'bayer_bggr8', 'bayer_gbrg8' or 'bayer_grbg8' (a FLIR camera is set to it). |
| `pixelFormatOutput` | `"rgb0"` | text | one, or one per camera | Pixel format output. Use 'rgb0' for best results. |
| `colorRange` | `"limited"` | "limited" or "full" | one, or one per camera | Video color range: 'limited' (16-235, the default) or 'full' (0-255: every gray level of the camera, and less CPU for ffmpeg; raise quality by about 2 for the same file size). Check a computer with campy-encode-check before recording full range on it. |
| `gpuID` | `-1` | a whole number, -1 or more | one, or one per camera | List of integers assigning the gpu index to stream each camera. Set to -1 to stream with CPU. |
| `gpuMake` | `"nvidia"` | "nvidia", "amd", "intel", "vaapi" or "jetson" | one, or one per camera | Company that produced the GPU. Currently supported: 'nvidia', 'amd', 'intel' (QuickSync), 'vaapi' (Linux VA-API: AMD through Mesa, or Intel), 'jetson' (an NVIDIA Jetson's video encoder, through GStreamer: gray frames, h264 or h265, always full range; docs/jetson.md). |
| `codec` | `"h264"` | "h264", "h265" or "av1" | one, or one per camera | Video codec for compression. Currently supported: 'h264', 'h265' (hevc), and 'av1' with gpuMake 'vaapi', 'nvidia' or 'intel' (quality is then AV1's quantizer index, 0-255). |
| `quality` | `21` | a whole number from 0 to 255 | one, or one per camera | Compression quality: lower is less compression and larger files. libx264/libx265 take it as a CRF, which adapts to the picture; NVENC, VA-API and AMF as a constant quantizer, which spends bits on sensor noise too, so the same number gives much larger files there. One value, or one per camera. campy-encode-quality measures each setting. 0-51 for h264 and h265, 0-255 for av1. |
| `preset` | `"None"` | text | one, or one per camera | Compression preset (e.g. 'slow', 'fast', 'veryfast'). Incorrect settings may break the pipe. Test with ffmpegLogLevel 'warning' or 'info'. gpuMake 'jetson': 'ultrafast' (its default), 'fast', 'medium' or 'slow'. |
| `keyframeInterval` | `"None"` | a number above 0, or "None" | one, or one per camera | Seconds between keyframes (I-frames), e.g. 0.5. Shorter makes seeking and sparse frame sampling cheaper (LUCID's image ID-switch check needs 0.5) but files larger. Default: the encoder's own (NVENC: every 250 frames). |
| `denoise` | `"None"` | "None" or "atadenoise" | one, or one per camera | Temporal denoising before encoding (default: None). 'atadenoise' runs ffmpeg's atadenoise (s=5) on each frame first, on one CPU thread per camera: each pixel is averaged with the same pixel in the 2 frames before and after while they differ by at most 4 gray levels, so no pixel changes by more than 4. Measured on mice: AV1 on Quick Sync files 20-28% smaller, no measurable change in tracking (docs/encoding.md). |
| `fragmentedVideo` | `True` | True or False | one, or one per camera | Write .mp4 and .mov videos in fragments of at most a second (default: True), so that a video whose ffmpeg is stopped before it closes the file (a power cut, an OS crash, ffmpeg killed) is still readable up to its last fragment. A plain MP4 is then unreadable. False writes a plain MP4. |
| `vaapiDevice` | `"/dev/dri/renderD128"` | text, as typed | one, or one per camera | VA-API render device for gpuMake 'vaapi' (default: /dev/dri/renderD128). |
| `vaapiLinearSurfaces` | `True` | True or False | one, or one per camera | gpuMake 'vaapi' on AMD GPUs: keep video surfaces linear (Mesa's AMD_DEBUG=novideotiling), so each frame goes straight from the CPU into GPU memory instead of being copied there by the GPU's compute engine (default: True). |
| `writeQueueMaxSec` | `5` | a number above 0, or "None" | one, or one per camera | Most frames held waiting for the encoder, in seconds of video. When the encoder falls this far behind, new frames are dropped and counted (frametimes.npy shows the gaps, metadata.csv the count) instead of filling memory. 'None' = unbounded. |

## Live feed

| Key | Default | Takes | Per camera | What it does |
|---|---|---|---|---|
| `liveFeed` | `False` | True or False | one, or one per camera | Also copy every frame each camera grabs into shared memory, for a program that reads them live, such as campy-live (default: False). One copy per frame: campy never waits for the reader. campy-acquire turns it on by itself for its campy-live-view window (displayFrameRate above 0), and campy-session when something reads it. |
| `liveFeedName` | `"campy-live"` | text, as typed | one, or one per camera | Name of the live feed's shared memory: camera n's is &lt;liveFeedName&gt;-&lt;n&gt; (default: campy-live). Two campys running at once each need their own. |
| `liveFeedSlots` | `8` | a whole number, 1 or more | one for the rig | Frames each camera's live feed holds (default: 8): how far behind a reader can be and still read a frame. campy-rules' light conditions read each set's frame when its results come, and campy-rules refuses to start with them on a feed holding fewer than bound_ms x frameRate / 1000 + 1 (13 at 60 fps, 31 at 150 fps for a 200 ms bound; 8 is enough for the default 40 ms). |

## Recording watch and alerts

| Key | Default | Takes | Per camera | What it does |
|---|---|---|---|---|
| `alerts` | `True` | True or False | one for the rig | Send the recording watch's alerts (a camera with no frames, dropped frames, a stalled encoder, ffmpeg stopping, a disk filling up, the trigger gone) to the channels in the alerts file, ~/.campy/alerts.yaml (default: True; without that file nothing is sent). They are said on the console, and written to the recording's alerts.log, either way. See docs/alerts.md. |
| `alertNoFramesSec` | `10` | a number above 0 | one for the rig | A camera that has sent frames and sends none for this many seconds is an alert (default: 10). |
| `alertTriggerPauseSec` | `"None"` | a number above 0, or "None" | one for the rig | A trigger that pauses on purpose, such as one that runs the cameras in bouts with long gaps between them: a trigger pause at least this many seconds long is planned. It is written in the recording's alerts.log, counted in recording.json and in the message as the recording ends, but not sent as an alert (default: None = every trigger pause is a warning). Shorter pauses, and a camera that misses pulses the others got, are alerts as before. Set it above the longest pause that would be a fault, and alertNoFramesSec above the longest planned gap. See docs/alerts.md. |
| `alertExternalWaitSec` | `600` | a number above 0, or "None" | one for the rig | With an external trigger (startArduino False, and a camera with cameraTrigger set): no frame from any camera this many seconds after campy started waiting for the trigger is a warning, 'No frame yet ... is it running?' (default: 600, 10 minutes; None = never). Set it above how long campy can wait on purpose, for a session that starts campy well before the device that makes the pulses. With the trigger Arduino (startArduino True), no frame 10 s after it started is critical, whatever this says. See docs/alerts.md. |
| `alertDiskFreeGB` | `20` | a number, 0 or more | one for the rig | Less free space than this on a video folder's disk is an alert (default: 20). |
| `stopAtFreeGB` | `2` | a number, 0 or more | one for the rig | Below this much free space on a video folder's disk, campy stops the recording, cleanly, as at Ctrl-C, so that every video and its metadata are whole: a full disk stops every ffmpeg at once and leaves no room for them (default: 2; 0 = never). |
| `alertGpuLog` | `True` | True or False | one for the rig | Linux with an AMD GPU: read the kernel log while recording, for the GPU's firmware stalls, hung jobs and resets (default: True). It needs the adm or systemd-journal group; without it, campy says so once and records without it. |
| `alertGpuStalls` | `3` | a whole number, 1 or more | one for the rig | This many GPU firmware stalls ('Fence fallback timer expired on ring ...' in the kernel log) within 10 minutes are an alert (default: 3). |
| `cameraReconnect` | `True` | True or False | one for the rig | When a camera is unplugged mid-recording (or its USB link is lost), wait for it, and take it back when it is plugged in again (default: True; FLIR and emulated cameras). Meanwhile the other cameras record on. Its video, frametimes.npy and live feed go on from the trigger pulse it comes back on: the frames while it was gone are a gap in its frame numbers, as dropped frames are, and its timestamps are carried on across the gap, so campy-align puts every later frame on its pulse. replugs.csv says when, as it happens, and metadata.csv's cameraReconnects at the end. False ends its recording when it is unplugged, as before. See docs/alerts.md. |
| `restartFfmpeg` | `False` | True or False | one for the rig | When a camera's ffmpeg stops mid-recording (killed, crashed, an encoder error), start a new one instead of stopping that camera (default: False). The camera never stops; its video goes on in a new file (0.part2.mp4, ...), and segments.csv in its folder says which frames each file holds. The frames inside the stopped ffmpeg (about a second) are lost. At most 3 restarts per camera an hour, never when the disk is the cause, and never for a calibration video. campy-session post's join step joins the files into one. See docs/alerts.md. |

## Launch check

| Key | Default | Takes | Per camera | What it does |
|---|---|---|---|---|
| `preflight` | `"error"` | "error", "warn" or "off" | one for the rig | Launch check of USB bandwidth, encoder capacity, full-range video and disk: 'error' (stop if the configuration does not fit), 'warn' (report only) or 'off'. |
| `capacityFile` | `"None"` | text, as typed | one for the rig | Encoder capacity table written by campy-encode-sweep (default: ~/.campy/capacity.json). campy-encode-check's results (encodecheck.json) go in the same folder. |
| `usbBudgetMBps` | `"None"` | a number above 0, or "None" | one for the rig | Most camera data per USB bus, in MB/s, for the launch check. Default: by bus speed. |

## Display and progress

| Key | Default | Takes | Per camera | What it does |
|---|---|---|---|---|
| `chunkLengthInSec` | `5` | a number above 0 | one, or one per camera | Length of video chunks in seconds for reporting recording progress. |
| `statusLine` | `"auto"` | "auto", "always" or "never" | one for the rig | While recording, one status line on the console, rewritten in place: the time, each camera's frames, the frame rate, the trigger's pauses (docs/acquire.md). It replaces each camera's 'collected N frames' line every chunkLengthInSec. Other messages still print as lines of their own. 'auto' (default): only when the output is a console, so a log file or a launcher's log keeps the lines as before; 'always'; 'never'. |
| `displayFrameRate` | `10` | a number, 0 or more | one, or one per camera | Frames per second of the one campy-live-view window that shows every camera (default: 10). campy-acquire run by itself opens it, with the live feed on (liveFeed); campy-session opens its own instead (its view: section; without one, the view shows when this is above 0). 0 = no window (over SSH, headless). There is no window per camera. |
| `displayDownsample` | `2` | a whole number, 1 or more | one, or one per camera | Ignored: it set the old per-camera preview windows' downsampling, and campy has none any more (campy-live-view scales each camera to its tile). Still accepted, so older configs load. |

## Trigger

| Key | Default | Takes | Per camera | What it does |
|---|---|---|---|---|
| `triggerController` | `"arduino"` | "arduino", "Arduino", "pico", "Pico", "box", "Box", "None" or "none" | one for the rig | The board that makes the cameras' trigger pulses. 'arduino': campy's Arduino, which campy starts itself with startArduino True. 'pico': the ChronicRecord Pico (campy-session's pico: section, or chronic_control.py), never started by campy-acquire: startArduino must be False. 'box': an operant box's board, which campy-box (campy-session's box: section) runs, makes them too: one Nano ESP32 for the cameras and the box (docs/design/single-board-box.md); digitalPins are the cameras' pins on it and syncPin its sync output; never started by campy-acquire: startArduino must be False. 'None' (or 'none'): campy starts no trigger, even with startArduino True. One board per rig: set it in the rig profile, and a config that extends the profile can't name the other board (only None), nor start the Arduino or have a pico: section when the profile names the other one. |
| `startArduino` | `False` | True or False | one for the rig | If True, start Arduino after initializing cameras. |
| `serialPort` | `"COM3"` | text | one for the rig | Serial port for communicating with Arduino. |
| `digitalPins` | `[0, 1, 2, 3, 4, 5, 6]` | a whole number, 0 or more | a list | Digital pins on microcontroller board for sending TTL camera triggers. |
| `readyTimeoutSec` | `30` | a number, 0 or more | one for the rig | Longest wait for every camera to be grabbing before campy starts the trigger anyway (and says which cameras were not ready), or, with requireAllCameras, does not start the recording. |
| `requireAllCameras` | `False` | True or False | one for the rig | True: no recording unless every camera is ready. When one fails to open, or is not ready within readyTimeoutSec, campy sends no trigger pulse, names each camera that was not ready and why, closes every camera and ends with exit code 4; the folder says it is not a recording (NOT_A_RECORDING.txt). For a session someone attends, where a missing view would spoil it. False (default): campy records with the cameras that are ready and names the others, which saves an unattended session. See docs/acquire.md. |
| `blinkPin` | `"None"` | a whole number, 0 or more, or "None" | one for the rig | Arduino pin driving a test LED that every camera can see, for campy-synctest. |
| `blinkHz` | `"None"` | a number, 0 or more, or "None" | one for the rig | Test LED blink rate. Pick one that is not near a whole or half multiple of the frame rate (e.g. 43 Hz at 25 or 60 fps). |
| `syncPin` | `"None"` | a whole number, 0 or more, or "None" | one for the rig | Arduino pin for a sync output: pulses with random gaps, from the trigger's clock, for a recorder with a clock of its own (ephys, photometry, a DAQ). Wire it to one of the recorder's inputs; campy-syncmatch then puts the recorder's time on the trigger's, frame by frame (docs/sync.md). Needs the current trigger.ino, a board with a crystal for the best fit. None: off. |
| `syncSeed` | `"None"` | a whole number from 0 to 2.14748e+09, or "None" | one for the rig | The sync output's seed, which sets its gaps. None: a new random one for each recording. Either way it is saved in the recording's sync.json. |
| `syncPulseMs` | `10` | a number above 0 | one for the rig | How long each sync pulse is high, in ms. |
| `syncGapMs` | `[200, 1000]` | a whole number from 1 to 60000 | a list | The sync pulses' shortest and longest gap (rise to rise), in whole ms. Each gap is one of these values, at random, so any four in a row say where in the recording they are. |
| `picoSync` | `False` | True or False | one for the rig | campy-session's Pico (pico: section) also makes its sync train on GP6 for the OneBox (wired to XA1): 10 ms pulses, a random 200 to 1000 ms apart, from a seed saved in the recording's pico folder, so chronicrecord/sync_match.py can line the Pico's clock up with the OneBox's and find any pulse either missed (default: False). Needs chronic_timer 3 on the Pico. Set it in the rig profile. |

## Session

| Key | Default | Takes | Per camera | What it does |
|---|---|---|---|---|
| `experiment` | `"None"` | text, as typed | one for the rig | The experiment's name, for the recording's session.json. |
| `animalIds` | `[]` | IDs, text or numbers | a list | The animals recorded, e.g. [M1, M2, M3]: one list for the whole rig, kept in session.json. One ID alone is a list of one. |
| `notes` | `"None"` | text, as typed | one for the rig | Notes on this recording, for session.json. Notes after it: campy-session note &lt;folder&gt; "text". |
| `sessionFields` | `{}` | a mapping, e.g. {cage: B3} | one for the rig | Anything else to keep with the recording in session.json, as a mapping: {cage: B3, condition: saline}. |
| `defaultsVersion` | `"None"` | text | one for the rig | The campy version whose defaults this config was written for, e.g. "2.1.0": campy then says only the defaults changed after it that the config relies on (campy/defaults.py). None: every one. |
| `defaultWarnings` | `True` | True or False | one for the rig | Say, at startup, each default that changed in a newer campy and that this run relies on (default: True). Setting a key, or defaultsVersion, stops one. |

## Sections other programs read

| Key | Default | Takes | Per camera | What it does |
|---|---|---|---|---|
| `live` | none | key: value lines of its own | - | campy-session: live tracking while recording (models, calibration, animals, the live environment's python). campy-acquire passes it by; campy-session checks it. |
| `view` | none | key: value lines of its own | - | campy-session: the live view (campy-live-view); view: true or false is short for view: {show: true}. campy-acquire passes it by. |
| `post` | none | key: value lines of its own | - | campy-session: what to do after the recording (remux, join, align, calibrate, cage, audio, export, match, copy, run). campy-acquire passes it by. |
| `panel` | none | key: value lines of its own | - | campy-session: its control panel. campy-acquire passes it by. |
| `pico` | none | key: value lines of its own | - | campy-session: a Raspberry Pi Pico that makes the trigger and the experiment's TTLs (chronicrecord/chronic_control.py): its session's lengths, port, settings. The panel starts it once every camera is ready. campy-acquire passes it by. |
| `box` | none | key: value lines of its own | - | campy-session: an operant box's task (campy-box, campy/box.py) on the outputs board, started before the cameras so that it begins with the first frame, and ended with the recording: its task file, port, whether the recording needs it. campy-acquire passes it by. |
| `spikeglx` | none | key: value lines of its own | - | campy-session: SpikeGLX's run, started into the recording's folder before the cameras and stopped after them, through its command server and SDK. campy-acquire passes it by. |
| `avisoft` | none | key: value lines of its own | - | campy-session: Avisoft RECORDER USGH recording an UltraSoundGate's audio into the recording's audio folder, started before the cameras and closed after them (campy/avisoft.py); with syncPin wired to its digital input, post's audio step puts every frame on the audio's clock. campy-acquire passes it by. |
| `windows` | none | key: value lines of its own | - | campy-session: warn before a recording that Windows Update could restart the PC during it, or that USB selective suspend is on. campy-acquire passes it by. |

