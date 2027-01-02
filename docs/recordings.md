# Recording folders: what they hold and how they were made

Each run of `campy-acquire` records into a new folder inside `videoFolder`, named by the date and time it started (`2026-10-23_14-05-11`). A calibration recording's folder ends in `_calibration` (`2026-12-18_14-30-05_calibration`: [Calibration recordings are marked](#calibration-recordings-are-marked)). This page covers what goes into that folder, the `session.json` that records how the recording was made, how to enter the experiment's details, and the warnings campy shows at startup when a config relies on a default that has changed.

## What is in the folder

```
2026-10-23_14-05-11/
  session.json                how the recording was made (below)
  trigger.json                how the trigger started (when campy starts it)
  NOT_A_RECORDING.txt         only when the recording never started, and why (requireAllCameras)
  campy-live-session.json     how campy-live tracked it (when campy-live ran)
  Camera0/
    0.mp4                     the video
    frametimes.npy            each frame's number and camera timestamp
    hosttimes.npy             when each frame reached the computer
    frametimes.mat            the same as frametimes.npy, for MATLAB
    metadata.csv              the camera's settings and totals
    replugs.csv               each time the camera was unplugged and came back, written as it happens
  Camera1/ ...
```

A camera whose ffmpeg was restarted during the recording (`restartFfmpeg`, see [Restarting a stopped ffmpeg](alerts.md#restarting-a-stopped-ffmpeg-restartffmpeg)) has its video in more than one file, and a table of them:

```
  Camera1/
    0.mp4                     the video, until its ffmpeg stopped
    0.part2.mp4               the video after the restart (then 0.part3.mp4, ...)
    segments.csv              which frames each file holds, and which were lost
    0.joined.mp4              the files joined into one (campy-session post's join step)
    frametimes.npy ...        one row per frame of the files, read one after the other
```

`segments.csv` has one row per file: `file`, `first_frame` and `last_frame` (campy's frame numbers of the first and last frames given to that file's ffmpeg; both can be empty for the last file of a recording cut short: its frames are those after the file before), `frames` (the frames in the file), `lost` and `lost_frames` (the frames given to that ffmpeg that are not in its file, as ranges such as `3991-4017`), and `ended` (why the file ended). Frame numbers go on from one file to the next, because the camera never stopped. "frametimes.npy" and "hosttimes.npy" have no row for a lost frame, as for a dropped one, so their rows are the frames of the files read in order, and of `0.joined.mp4` one for one. A recording cut short before campy closed it (campy killed, a power cut) can still have rows for the lost frames: `campy-align` and `campy-live-export` leave out the frames `segments.csv` names. campy takes them out of each file by writing it whole beside itself ("frametimes.npy.tmp") and moving it into place, so one killed meanwhile is as it was or as it is after, never part of both; it takes a copy of the file's size on the disk for a moment (140 MB for a day of "frametimes.npy" at 100 fps) and about a second. Killed after "frametimes.npy" and before "hosttimes.npy", "hosttimes.npy" still has the lost frames' rows, and the two tools still give each frame its own arrival time. A ".tmp" file left beside them is part of that cut, and can be deleted. "metadata.csv" adds `ffmpegRestarts`, `videoFiles` and `framesLostInEncoder`. A recording without a restart has no `segments.csv`, and its folder is as above.

"metadata.csv" is written as UTF-8 on every computer, so a folder path or name with é, ü or µ in it reads the same on Windows, Linux and macOS. One written on Windows by an earlier campy is in Windows' own code page (cp1252): campy's tools still read it.

**A recording cut short** (campy killed, a power cut, the computer crashed) has no totals in its cameras' "metadata.csv" (`framesWritten` is missing). Its "frametimes.npy" can then have rows for frames that never reached the video: a frame gets its row as it is queued for the encoder, a second or more before it is in the file, and a fragmented MP4 ends at its last fragment written. The last frame written can also be cut in the middle, and an encoder's frame just before it (a B-frame) can be missing. `campy-live-export`, `campy-label-pack` and `campy-session post`'s join read which frames each video file holds, from its packets (without decoding: seconds for an hour of video), and keep only those frames' rows, as campy does itself when a recording ends normally. They say how many rows were left out. If ffmpeg can't open the file at all, the export keeps every row and says the last frames' results may be off. An .avi file is never counted this way, since its packets have no timestamps: the export keeps every row and says so, as for a file ffmpeg can't open. An .mp4 or .mkv file is counted at any frame rate (an .mkv's timestamps are whole milliseconds; up to this version, one at 60 or 80 fps could not be counted), also at a `frameRate` of more than two decimals, whichever imageio-ffmpeg wrote it ([when ffmpeg stops](acquire.md#stop-recording)). A camera whose ffmpeg was restarted is joined with `campy-session post <folder> --only join --force` (post's steps run after a crash only with `--force`).

`campy-live-export` later adds `campy-live.slp`, `skeleton.json`, `calibration.toml` and `points3d.h5`, and `calibration.cage.json` when the calibration has a cage that fits it, which also goes into `campy-live.slp` ([The cage file](cage-file.md)) (see [Live tracking](live-tracking.md)). After live tracking with 3D, `moved_cameras.json` says whether each camera was still where its calibration has it ([When a camera has moved](calibration.md#when-a-camera-has-moved-or-the-calibration-is-old)).

## Copies whose frames match: campy-match

campy keeps every good frame of every camera, and puts nothing in a missing one's place. When one camera misses a trigger pulse, its video is one frame shorter than the others', and from there on frame *i* shows a different moment in it. `aligned.csv` has the right trigger for each frame, but a tool that pairs the videos by frame number doesn't read it that way. `campy-match` makes copies that such a tool can use:

```bash
campy-align ./test/2026-10-18_17-30-05
campy-match ./test/2026-10-18_17-30-05
```

```
  matched/
    Camera0/0.matched.mp4     a copy: as many frames in each camera's, frame i the same trigger pulse in all
    Camera1/0.matched.mp4
    frames.csv                which trigger and time each copied frame is, and which frame of each recorded video
    matched.json              how each copy was made, which triggers are in none, which cameras were left out and why
```

`campy-session` runs it after a recording with `match: true` in the config's `post:` section (off by default). **The panel can't start the next recording, and copies nothing, until it is done.** With 8 cameras and one missed trigger that is more than an hour for each hour recorded, so on a rig that records one session after another, leave it off and run `campy-match` by hand later, on the recording or on its copy. **The recording's own files are only read.** The copies take at least as much disk again as the videos, also when no frame was missed.

**Do you need it?** Which tools pair the videos by frame number (read in their code, 28 December 2026):

| Tool | After one missed trigger |
|---|---|
| LUC3D | pairs by frame number, and shifts nothing. 1.0.6 doesn't say that anything is wrong; versions after it warn that the views are out of step (from `aligned.csv` or `frametimes.npy`) |
| calibrat3 | pairs by frame number. It only notes when the videos differ in length |
| `campy-live-export`, `campy-label-pack` | put each camera's tracking on its own right frame. LUC3D still shows the project's videos by frame number |
| `campy-infer`, `campy-cage` | take one video at a time |

The `calibrate` step after a calibration recording makes these copies by itself when a camera lost a frame, whatever `match:` says, and calibrates from them ([Calibration](calibration.md#when-a-camera-lost-a-frame-and-when-a-calibration-is-refused)). They stay in the recording's `matched` folder. In campy 2.14.0 and older it always used the recorded videos: there, open the `matched` folder in calibrat3 by hand, or record the calibration again.

In LUC3D, open the `matched` folder itself. Don't mix the copies with the recording's tracking files or labels: those count the recorded videos' frames, and `frames.csv` translates between the two.

Step by step: **File > Load Single Session Folder**, then select the `matched` folder. It holds no calibration, so load that next with **File > Load Calibration**. If LUC3D says instead that it found no SLP file, another folder layout was chosen earlier: choose **Per-Camera SLP** in **File > Session Folder Wizard** (it only sets the layout and opens nothing), then load the folder again. LUC3D calls the session `matched`, whichever recording it is from: give the project a name of its own when you save it. LUC3D's frame counter starts at 1, so its frame 41 is `matched_frame` 40 in `frames.csv`.

**With LUC3D 1.0.6, move `matched` out of the recording's folder before you open a saved project.** That is the version at [luc3d.sleap.ai](https://luc3d.sleap.ai) on 1 January 2027. LUC3D shows its version at the top, beside **Settings**. When you select the recording's folder for the project's videos, it can take the copies for some or all of the cameras. After a missed trigger the labels then sit on the wrong frames, and 1.0.6 gives no warning. **Load SLP** did this with every recording tried, **Load Project** only with one that has no `session.json` (campy 2.2.0 and later write that file). Versions after 1.0.6 (none had been released on 1 January 2027) take the recorded videos, or the copies for a project that was made on them ([talmolab/luc3d#634](https://github.com/talmolab/luc3d/pull/634)). A project that was opened with the copies for every camera by mistake, and then saved, keeps loading them in those versions too.

Checked in LUC3D (its `main` of 27 December 2026) in Chrome on 29 December 2026, with short test recordings whose pictures show their own trigger number: one recorded by campy with an emulated missed trigger, and six made-up ones in H.264, H.265 and AV1. In the `matched` folder, every view showed the same trigger at every frame, stepped through and jumped to, and LUC3D gave no warning. The 3D position of a moving spot was at most 0.31 mm off. From the recorded videos of the recording campy made, it was 6.4 mm off (median) after the missed trigger, and LUC3D warned that the views are out of step. The same menu item on the recording's own folder opens the recorded videos, not the copies. On 1 January 2027, LUC3D 1.0.6 opened the copies of two of these recordings (H.264) just as well, but gave no warning on the recorded videos.

**What the copies hold.** Only the triggers that every matched camera has a frame for, so every picture is real. One trigger missed by one camera is left out of all the copies. The copies then play straight across the gap: use `t_s` in `frames.csv` for times and speeds, not the frame number. `frames.csv` counts a video's frames from 0 (`matched_frame`, `video_frame:<camera>`), and campy's own frame numbers (`frame:<camera>`) from 1, as in `aligned.csv`. `matched.json` counts the triggers left out because some camera has no frame for them (`triggers_left_out`) apart from those that no camera has a frame for (`triggers_no_camera_has`: a pause of the trigger, usually).

**Quality and time.** A camera with nothing taken out, or only frames at its end, is copied without re-encoding, and checked packet by packet. (A video with B-frames, from the CPU encoder, sometimes can't be cut at that frame, and is re-encoded.) A frame inside a video can't be taken out without re-encoding the whole video. That is done with libx264 (`veryfast`, CRF 14; `--crf` sets another). So a single trigger missed by one of 8 cameras re-encodes the other 7. Measured on 1280x1024 noisy gray frames, with 16 threads:

| Setting | Speed | Size, against the recorded video | PSNR against the recorded video |
|---|---|---|---|
| CRF 10 | 312 frames/s | 1.9 times | 47.7 dB |
| **CRF 14** (the default) | 329 frames/s | 1.1 times | 45.4 dB |
| CRF 18 | 407 frames/s | 0.35 times | 42.1 dB |

A video that was recorded strongly compressed grows more: in two short AV1 recordings, videos of 2 to 3 MB became 8 to 10 MB (GMKtec EVO-X2, 28 December 2026). `campy-match` always leaves 3 GB free on the disk, and stops, keeping nothing, when the copies would take more. It looks again all along, since a recording can be filling the same disk meanwhile.

At CRF 14 an hour at 60 fps is about 11 minutes for each camera, plus reading the copy back to check it. It runs at low priority.

**When it refuses.** `campy-match` goes by `campy-align` alone, and writes nothing when that isn't sure which trigger each frame is. It says which camera and why:

- a camera that did not keep to the trigger, or may not have ([Which cameras kept to the trigger](sync.md#which-cameras-kept-to-the-trigger)); one whose first trigger could be off by one, or was only assumed; or one with frames off the trigger's beat (`irregular_steps` in `alignment.json`);
- a camera that took no frame, or never opened;
- an `alignment.json` from an earlier campy, or from an earlier recording in the same folder: run `campy-align` again;
- a camera that did not close its recording, or whose video has other frames than `aligned.csv`;
- a camera whose video is in several files that aren't joined yet: it gives the command that joins them;
- more than 1 % of the triggers left out, and more than 5 s of them. A camera unplugged for ten minutes would cost every other camera those ten minutes. `--max-lost 20` allows 20 %.

`--leave-out Camera3` matches the other cameras without that one. A RatCam is always left out, since it runs on its own clock and has no frame per trigger (its `aligned.csv` places its frames), and so is a camera that wasn't triggered.

**Checks.** The copies are written to `matched.being-written`, and get the name `matched` only when every camera's has passed: as many frames as it should have, evenly timed, and in a re-encoded one every frame decoded again and compared with the frame it came from, by 64 of its pixels. `matched` is in the recording's folder, so the copy step copies, checks and (when you ask for that) deletes it with the rest. To make the copies again, use `--force`. It refuses when `matched` also holds files that `campy-match` didn't make, such as a project saved there, and names them: move them first. A file that another program saves there at the very moment the new copies take the folder's place is kept too, in `matched.being-removed`, and `campy-match` says so. One `campy-match` at a time writes in a recording. If it says that `matched.being-written` is there and none is running, delete that folder.

## Calibration recordings are marked

A calibration recording (a `videoFilename` with "calibration" in it, so each camera's video goes into `<camera>/calibration_images/`) is marked as one, so it isn't taken for an ordinary recording beside them, on a share or in LUC3D:

- **Its folder's name** ends in `_calibration`, after the date and time: `2026-12-18_14-30-05_calibration` (two in the same second: `..._calibration_2`). The date stays first, so folders still sort by when they were made. A copy of the folder, made by the panel or by the `copy` step after the recording, keeps the name. `labelCalibrationFolder: False` in the config (or the rig profile) names it by the date and time only, as before ([settings reference](config-reference.md)).
- **`session.json`** has `"calibrationRecording": true` (`false` for any other recording), whatever the folder is called. (Not to be confused with `calibration` in [campy-live-session.json](#campy-live-sessionjson), which names the calibration a recording was tracked with.)
- **The recording panel** shows a grey **Calibration recording** label at the top of the page, beside the folder's path, while it records and after. Below, the box about the recording that ended is titled **Previous calibration recording: …** (**After the calibration recording** while its steps run).

A calibration recording that calibrat3 will calibrate (`post: calibrate:`) also holds `board.toml`, the board it looks for, from its start, and `calibration_coverage.json`, how well the board was shown to each camera, when `campy-live-view` was open ([Is it enough?](calibration.md#is-it-enough-the-boards-coverage-live)).

Calibration folders named by the date and time only are older ones (campy 2.12.0 and before). They still work as before: a `live: calibration:` folder finds the newest calibration by date among old and new names alike, and calibrat3, `campy-cage` and LUC3D find a calibration's videos by `calibration_images/`, not by the folder's name.

## session.json

`metadata.csv` already listed each camera's settings, but a folder did not say which campy made it, on which computer and drivers, from which config, or what the experiment was. The same config can make different recordings on different campy versions: in 2.1.0, FLIR cameras went from no gamma to gamma 0.6 by default, so the same config gave brighter videos. `session.json` records all of it, in one JSON file any program can read (strict JSON: see [Infinity and NaN](#infinity-and-nan-in-campys-json-files)). Its schema is `"campy-session/1"`.

campy writes it three times during a recording. Each write adds sections and never changes what an earlier one said, except `status`:

1. **At the start**, before the cameras open:
   - `campy`: the version, the git commit and branch, and `dirty` (true when the checkout's files differ from that commit).
   - `host`: the computer's name, operating system, CPU, Python and its environment, each GPU with its driver version (on Linux, where amdgpu and i915 are part of the kernel, the kernel's version, plus the GPU's firmware and ROCm's version where ROCm is installed), ffmpeg's path and version, the camera SDK version (Spinnaker, pylon) and the versions of the Python packages campy uses.
   - `config`: the config file's path, its SHA-256 and its full text, and the command line. It also has `effective`: every setting's value, with where it came from (`"default"`, `"file"` or `"command line"`). A default that has changed since an earlier version also says when and what it was (`"defaultChanged": {"in": "2.1.0", "was": "Off", "now": 0.6}`). Last, the startup warnings (below).
   - `experiment`: the experiment's name, the animal IDs, the notes and any other fields (below).
   - `cameras`: each camera's name, make, serial number, folder and video, and its settings file with a SHA-256 (Basler `.pfs`). `namedBy` says what gave that name to that camera: `cameraSerials`, `remembered` (the serial it had at the last recording on that computer), `listing order` (the camera driver's order, which follows the USB ports) or `cameraSelection` ([Configs](configs.md#names-that-follow-the-cameras-serial-numbers); since 2.10.0).
   - `trigger`: the controller, whether campy drives it, the serial port, the pins and the frame rate.
2. **Once the trigger has started** (or campy has stopped waiting for the cameras): `recording` has `trigger.json`'s record, and each camera's model, firmware, frame size, exposure, gain and gamma as the camera reported them, and whether it was ready (and why not: `notReady`). `stopping` is true when campy was stopped (Ctrl-C), its cameras ended before then, or `requireAllCameras` kept the recording from starting: it starts no trigger then, and `campy-box` starts no camera pulses (`triggerController: box`).
3. **When the cameras stop**: `end` has the exit code, the cameras that did not record to the end and why, and each camera's frames grabbed, written, dropped and lost, its seconds, its errors (`cameraError`, `videoError`, `frameTimesError`: [When a camera fails](acquire.md#stop-recording)) and its video's size. After a camera was unplugged and came back ([`cameraReconnect`](alerts.md#a-camera-unplugged-and-plugged-back-in-camerareconnect)), also its `cameraReconnects`, `framesWhileGone` and `secondsGone`. After an ffmpeg restart, also its `videoFiles`, `ffmpegRestarts` and `framesLostInEncoder`, and `videoBytes` adds up the files.

`status` is `"recording"` from the start, then `"complete"`, `"interrupted"` (stopped with Ctrl-C) `"failed"` (a camera did not record to the end, or campy stopped on an error), or `"not_started"`: with [`requireAllCameras: True`](acquire.md#when-a-camera-isnt-ready-requireallcameras), a camera wasn't ready, so this folder is not a recording. `end.notStarted` then has `why`, and `missing` (each camera that wasn't ready, and its reason), and `end.exitCode` is 4. A `status` still `"recording"` means campy never reached its end: it was killed, or the computer lost power. The videos and frame times are still there up to their last second, but `end` is missing.

Each write replaces the whole file at once (a new file, renamed over the old), so a program reading it never finds half a file.

An abridged example:

```json
{
  "schema": "campy-session/1",
  "status": "complete",
  "written": {"start": "2026-10-23T14:05:11-04:00", "recording": "2026-10-23T14:05:14-04:00", "end": "2026-10-23T14:15:15-04:00"},
  "campy": {"version": "2.1.0", "commit": "5950afd…", "branch": "dev", "dirty": false, "installedFrom": "git checkout"},
  "host": {"os": "Windows-11-…", "cpu": "…", "gpus": [{"vendor": "NVIDIA", "name": "NVIDIA RTX 2000 Ada Generation", "driver": "…"}],
           "ffmpeg": {"path": "…", "version": "ffmpeg version 7.1 …"}, "sdk": {"spinnaker": "4.4.0.…"}, "packages": {"numpy": "…"}},
  "config": {"file": {"path": "…\\chronic.yaml", "sha256": "…", "text": "…"},
             "effective": {"frameRate": {"value": 60, "source": "file"},
                           "quality": {"value": 24, "source": "command line"},
                           "cameraGamma": {"value": 0.6, "source": "default",
                                           "defaultChanged": {"in": "2.1.0", "was": "Off", "now": 0.6}}},
             "defaultWarnings": ["cameraGamma not set: since 2.1.0 the default is 0.6 (was Off). …"]},
  "experiment": {"name": "social", "animalIds": ["M1", "M2", "M3", "M4", "M5"], "notes": "new bedding", "fields": {"cage": "B3"}},
  "annotations": [{"at": "2026-10-23T15:02:40-04:00", "text": "M3 lost its ear tag at about 5 min"}],
  "cameras": [{"index": 0, "name": "Camera0", "make": "flir", "serial": "…", "video": "Camera0/0.mp4"}],
  "trigger": {"controller": "arduino", "drivenByCampy": true, "frameRate": 60},
  "recording": {"trigger": {"triggerStarted": true}, "cameras": [{"name": "Camera0", "cameraModel": "Blackfly S BFS-U3-16S2M", "cameraFirmware": "…", "gamma": 0.6, "ready": true}]},
  "end": {"exitCode": 0, "failures": {}, "cameras": [{"name": "Camera0", "framesGrabbed": 36000, "framesWritten": 36000, "framesDropped": 0, "framesLost": 0, "seconds": 600.0}]}
}
```

Each camera's firmware is now also in its `metadata.csv` (`cameraFirmware`: FLIR's `DeviceFirmwareVersion`, Basler's device version).

`session.json` includes the computer's name and the full paths of the config and the recording. Remember that when you share a recording outside the lab.

## The experiment's details

There are four config keys, each also a command-line option:

| Key | What | Example |
|---|---|---|
| `experiment` | the experiment's name | `experiment: "social-5mice"` |
| `animalIds` | the animals recorded: one list for the whole rig, not one per camera | `animalIds: [M1, M2, M3]` |
| `notes` | anything to note before the recording | `--notes "new bedding"` |
| `sessionFields` | any other fields, as a mapping | `sessionFields: {cage: B3, condition: saline}` |

They go into `session.json`'s `experiment`, and into each camera's `metadata.csv`. A recording started from the panel's page adds its own fields to `sessionFields`: `ledPower` (the LED powers confirmed at Start, with `panel.led_power`) and `liveAnimals` (the number of animals live tracking kept identities for, with a `live:` section) and `switches` (the page's switches, each `true` when that part of the experiment was recorded, for example `{"live": false}`). With `{"video": false}` campy-session wrote `session.json` itself, with `cameras: []`, no `recording` section, and `end` when the Pico's session ended. campy doesn't prompt for them, so rigs started by a script or by the trigger's controller never wait at a prompt. Put the ones that stay the same in the config and give the rest on the command line, for example `campy-acquire config.yaml --animalIds "[M4, M7]" --notes "after surgery"`.

To add a note afterwards (something seen during the recording, a correction):

```bash
campy-session note C:\campy_data\chronicRecording\2026-10-23_14-05-11 "M3 lost its ear tag at about 5 min"
```

The note goes into `annotations`, with the time it was added, and nothing else in the file changes. Until the `campy-session` launcher is installed, `python -m campy.manifest note <folder> "text"` does the same. A note can be added while the recording is still running: campy keeps it when it next writes the file. On Windows, a program that has `session.json` open (a viewer, an editor) holds up a note for up to 5 seconds; a program that also stops others from writing to the file (Excel, some editors) makes the note fail with a message saying so, and the file is not changed: close that program and add the note again.

## campy-live-session.json

When `campy-live` tracks a recording, it writes `campy-live-session.json` next to `session.json` (schema `"campy-live-session/1"`). It finds the recording's folder from the live feed. A second `campy-live` on the same recording writes `campy-live-session_2.json`. If the feed doesn't say where the recording is (an older campy, or a test feed), the file goes next to campy-live's log as `<log>.session.json`. Each program writes only its own file, because two programs rewriting the same file can lose each other's changes.

It holds:

- campy-live's own environment: campy's version and commit, the computer, the GPUs and drivers, and torch with its CUDA or ROCm version, plus sleap-nn, sleap-io and TensorRT.
- `models`: for each trained model, its folder and its `id`, the first 12 hex digits of `best.ckpt`'s SHA-256, so a model is named by its weights. Also the full SHA-256s of `best.ckpt` and `training_config.yaml`, and the settings that describe the model (input scale and size, crop, backbone filters, filters rate, max stride, output stride, anchor part, sigma). It keeps the full text of the training config, and `model.json` when the model folder has one. If `model.json` gives another `id`, `idMismatch` says so (a `model.json` copied into the wrong folder).
- `calibration`: the path, its SHA-256 and the camera names used in it, and from the first campy release after 2.14.0 its text (so the recording can still be checked against it when the file is gone or replaced: [When a camera has moved](calibration.md#when-a-camera-has-moved-or-the-calibration-is-old)), and `doubt`, what campy had to say against it ([When the board was shown too little](calibration.md#when-the-board-was-shown-too-little)).
- `options`: every option's value and whether it was given on the command line or left at its default. A default that has changed says when and what it was.
- `feed`, `model` (the device, the engine that ran) and `pose3d`.
- `cpus`: where `campy-live` put itself (`placed`, as its startup line says it) and, on Windows with `--cpus auto`, `gpuInterrupts`: the GPU, the CPUs that handle its interrupts (`cpus`, left out of campy-live's CPUs), their share of the interrupts and DPCs a short test made, and the reason when no CPU stood out.
- `end`: sets tracked and skipped, inference and latency times, and the paths to its log and summary.

`campy-live`'s summary (`<log>.json`) has the path to it under `session`.

`campy-live` gathers what this file says about campy, the computer and the models while its models load: hashing `best.ckpt` and asking git, `nvidia-smi` and Windows take a second or more. It writes the file in the background once the feed appears, so tracking starts with the recording's first frames and never waits for it.

## Infinity and NaN in campy's JSON files

`session.json` and `campy-live-session.json` are strict JSON, so any JSON reader takes them as they are: JavaScript's `JSON.parse`, `jq`, and the JSON readers in Go, Rust or R. JSON has no way to write infinity or "not a number", so campy writes those as the text `"Infinity"`, `"-Infinity"` and `"NaN"`. Every `campy-live-session.json` has one: `--wait-sec`, whose default is to wait for the live feed as long as it takes.

```json
"--wait-sec": {"value": "Infinity", "source": "default"}
```

Others appear only when something is set that way: a campy-live option given as `inf` or `nan`, a config value written as YAML's `.inf` or `.nan` (for example in `sessionFields`), or `inf` or `nan` in a camera's `metadata.csv`. Python's `float("Infinity")` and JavaScript's `Number("Infinity")` both turn the text back into the number, so `--wait-sec` still reads as "no limit".

Every other JSON file campy writes follows the same rule: `trigger.json`, `alignment.json` and `synctest.json` in the recording's folder, `campy-live`'s summary (`<log>.json`), `campy-live-flag`'s `sample.json`, `campy-rules`' summary and events, `campy-session`'s `launcher.json` and `logs/post.json`, the status that `campy-session`'s panel shows (`~/.campy/status/`), the alert state, `campy-model-fit`'s `image_stats.json` and `model.json`, the encoder sweep's `capacity.json`, `campy-config show --json`, the ChronicRecord Raspberry Pi controller's `status.json` (`chronic_control.py`), and the benchmark scripts' results. Where campy reads these files back itself, it turns the text into the number again, so its own checks work as before.

campy 2.2.0rc1 and earlier wrote them as bare words (`Infinity`, without quotes), which strict JSON readers reject, refusing the whole file. Python's `json` module reads them anyway, and campy's own reader (`campy.manifest.Read`, which `campy-live-export` uses) turns them into the same text new files have, so a `.slp` made from an older recording holds valid JSON too. LUC3D reads both forms.

## In campy-live-export and LUC3D

`campy-live-export` copies `session.json` and the matching `campy-live-session.json` into the `.slp`'s provenance, with the animal IDs. It leaves the identities named "animal 1", "animal 2", …: campy-live numbers the animals in the order it first matches them, which says nothing about which animal ID each one is. When you pass `--calibration`, it checks that file against the one campy-live tracked with, and says so if their SHA-256s differ.

LUC3D reads both files when you open a campy recording's folder (Load Session Folder, or a session folder picked after File → Load SLP or Load Project):

- **Frame rate**: from `session.json`, instead of an estimate from the video. You can still type another rate.
- **Cameras**: the views appear in campy's camera order (`Camera10` after `Camera9`), each camera loads the video campy wrote for it, and without a calibration the views are named after campy's cameras.
- **A Recording section** in the Session tab: the status (with a plain explanation when it isn't complete), the experiment's name, animal IDs, notes and other fields, the notes added afterwards, the frame rate, when it started, campy's version, and each camera's serial number and video.
- **Calibration check**: it compares the calibration file it loads with the SHA-256 in `campy-live-session.json`, and warns on the status bar when campy-live's 3D was made with a different calibration.

LUC3D only shows the animal IDs and never names identities after them, for the reason above. A folder without `session.json` loads as before.

## Defaults that changed: the startup warnings

When a config leaves a setting out, campy uses its default. If a newer campy changes that default, the same config makes a different recording. So at startup, `campy-acquire` lists each changed default that this run relies on, once, as one block:

```
This run relies on 2 defaults that changed (set each in the config, or defaultsVersion: "<version>" for the defaults it was written for; defaultWarnings: False silences these):
  cameraGamma not set: since 2.1.0 the default is 0.6 (was Off). FLIR frames are brighter in the dark and middle grays than with the camera's gamma off (brightness in proportion to the light). cameraGamma: "Off" keeps the old frames.
  writeQueueMaxSec not set: since 2.1.0 the default is 5 (was None). …
```

Each warning appears only where it applies (`cameraGamma` and `cameraLinkLimitMBps` only with a FLIR camera, `fragmentedVideo` only with .mp4 or .mov videos), and goes into `session.json`'s `defaultWarnings` either way. The table is in `campy/defaults.py`:

| Setting | Changed in | Was | Now | Warned when |
|---|---|---|---|---|
| `cameraGamma` | 2.1.0 | `Off` (linear) | 0.6 | a FLIR camera |
| `cameraLinkLimitMBps` | 2.1.0 | `None` (the camera's own USB limit) | `auto` (raised to the camera's maximum when too low) | a FLIR camera |
| `writeQueueMaxSec` | 2.1.0 | `None` (no limit) | 5 s, then frames are dropped and counted | always |
| `fragmentedVideo` | 2.1.0 | `False` (plain MP4) | `True` | .mp4 or .mov videos |
| `sessionFolder` | 2.1.0 | `False` (records into `videoFolder` itself) | `True` | always |
| `labelCalibrationFolder` | 2.13.0 | `False` (a calibration's folder named `<date_time>`) | `True` (`<date_time>_calibration`) | a calibration video |
| campy-live `--fixed-crops` | 2.1.0 | `off` | `auto` (on with a GPU) | a GPU |
| campy-live `--cuda-graphs` | 2.1.0 | `off` | `auto` (on with a GPU) | a GPU |
| campy-live `--fast-upsample` | 2.1.0 | `off` | `auto` (on with ROCm) | ROCm |
| campy-live `--engine` | the release after 2.1.0 | `eager` | `auto` (TensorRT or torch.compile) | a GPU |

There are three ways to stop them:

- **Set the setting**, in the config or on the command line. It's then your choice, not a default, and that warning stops.
- **`defaultsVersion: "2.1.0"`** in the config says it was written knowing 2.1.0's defaults, so only defaults changed after 2.1.0 are warned about. For `campy-live`, use `--defaults-version 2.1.0`.
- **`defaultWarnings: False`** in the config silences them all. For `campy-live`, use `--default-warnings off`.

A pull request that changes a default that changes what a recording holds, or how it is made, adds a row to `campy/defaults.py` and to the table above.
