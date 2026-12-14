# Live tracking with campy-live

Three programs work together on the computer that records:

- **`campy-acquire`** records the cameras as usual. With `liveFeed: True` it also copies each frame into shared memory, the *live feed*.
- **`campy-live`** reads the feed and runs a sleap-nn top-down model on each synchronized set of frames, one frame per camera. With a calibration, it also matches the animals across cameras, keeps their identities and triangulates them in 3D. It is never more than one set behind: a set that arrives while it is busy is skipped and counted, never queued.
- **`campy-live-view`** (optional) shows the camera frames with the tracking drawn on them, plus a 3D view.
- **`campy-rules`** (optional) switches TTL outputs from the poses, for closed-loop experiments: see [Closed-loop outputs](closed-loop.md).

campy never waits for `campy-live`, so tracking can't slow down or break a recording. [The reference at the end of this page](#live-pose-estimation-livefeed-campy-live) lists every option.

## Two Python environments

The recording and the inference run in separate environments, because one needs camera drivers and the other needs torch:

- **Recording**: campy's usual environment ([Installation](install.md#installation)), with Spinnaker/PySpin for FLIR cameras.
- **Inference**: Python 3.12 with a GPU build of torch, `sleap-nn` 0.3.5 or later, OpenCV (`opencv-python`) for the view, and optionally `PyQt5` for the view's Qt window. Install campy into it without its dependencies, so the camera drivers aren't needed there:
  ```
  pip install --no-deps -e <campy folder>
  ```
  `campy-live` imports only numpy and campy's own feed modules, besides torch and sleap-nn.
- **Optionally numba** in the inference environment (`pip install numba`, or campy's `fast3d` extra), with 3D tracking (`--calibration`): `campy-live` then runs the 3D step's two busiest loops compiled, with the same numbers to the last bit, and says so in its log ("3D: in numba ...'s compiled loops"). Inside `campy-live` the 3D step took a quarter to two-fifths less time on every rig (table below; offline, on the step alone, a third less on the Jetson AGX Orin and almost half less on the EVO-X2: pull request 421, [Jetson AGX Orin](jetson.md#the-cpus-share-which-cores-and-numpys-threads-12-november)). Without numba, or with `CAMPY_NUMBA=0` set, it runs in numpy. Loading the compiled loops takes about a second (a few the first time, while numba compiles them); `campy-live` starts it as it starts, while its models load.

numba 0.68.1 went into the inference environment of all five rigs on 13 November. pip added only numba and llvmlite, and left numpy as it was. The rig checks run afterwards on dev, which doesn't use numba yet, matched the ones before within 0.1 ms (on the Windows machines the security agent's file scanning flagged some of them for CPU load, as at earlier updates). Then two replay checks on each rig ran pull request 421's code, which does use it; every set was tracked and each job ended `RIG_CLEAN`. The model's inference time didn't change: numba speeds up only the 3D step, which runs on the CPU. The replay check's 3D step, p50 / p99 per set, and the frame to 3D pose, p50 (the EVO-X2's and the Orin's replays are 60 s, the Windows machines' 30 s):

| | 3D step, numpy | 3D step, numba | frame to 3D, numpy → numba |
|---|---|---|---|
| Jetson AGX Orin 64GB | 2.79 / 3.90 ms | 1.81–1.84 / 2.87–2.89 ms | 14.5 → 13.5 ms |
| EVO-X2 | 0.89 / 1.66 ms | 0.66–0.67 / 1.28–1.30 ms | 7.2 → 7.0 ms |
| Precision 7875 | 1.32 / 2.05 ms | 0.81–0.82 / 1.48 ms | 4.6 → 4.2 ms |
| Dell Pro Max Slim FCS1250 | 0.95 / 1.44 ms | 0.66–0.67 / 1.08–1.09 ms | 8.8 → 8.5–8.6 ms |
| Dell Pro Tower Plus | 1.01 / 1.90 ms | 0.69–0.70 / 1.69–1.71 ms | 11.3 → 10.8–10.9 ms |

The Windows virtual machine in the fleet has no inference environment (its checks record only), so it has no numba.

Which torch build:
- **Linux, AMD GPU (ROCm)**: a ROCm build for your GPU. The EVO-X2's Radeon 8060S (gfx1151) used AMD's own torch wheels (torch 2.14.0+rocm10.1.0).
- **Windows, NVIDIA GPU (CUDA)**: a CUDA build, for example `pip install torch --index-url https://download.pytorch.org/whl/cu128`. The Pro Max Slim uses torch 2.11.0+cu128; the Precision 7875 (RTX 6000 Ada and RTX 4000 Ada, driver 596) uses 2.14.1+cu130 (`--index-url https://download.pytorch.org/whl/cu130`). Any recent CUDA build runs on Ada-generation cards.

## Recording with live tracking

### In one command: `campy-session`

`campy-session` starts all three programs, each in its own environment, from one config, and stops them together. Add a `live:` section to the recording's config, and a `view:` section if you like:

```yaml
# ... the recording's keys, as for campy-acquire ...
live:
  python: "C:\\Users\\<you>\\miniconda3\\envs\\campyLive\\python.exe"   # optional, see below
  centroid: "C:\\campy_data\\live\\models\\centroid"
  instance: "C:\\campy_data\\live\\models\\instance"
  animals: 5                     # the panel's page can change it for each recording (Animals to track); with
                                 # calibration, campy-live gets --max-instances 6: one spare detection per frame
  calibration: "C:\\campy_data\\calib\\calibration.toml"
  env: {CUDA_DEVICE_ORDER: PCI_BUS_ID, CUDA_VISIBLE_DEVICES: "0"}   # two GPUs: campy-live on the first
  args: ["--report-sec", "30"]   # any other campy-live option, as a list
view: true                       # or: view: {args: ["--no-3d"], keep_open: true}
```

Then, in the **recording** environment:

```
campy-session run <config>.yaml
```

Options after the config are campy-acquire's, for this run only (`campy-session run <config>.yaml --recTimeInSec 3600`).

**Telling it where the inference environment is.** `campy-session` runs `campy-live` with that environment's python, so neither environment needs activating and nothing needs to be on PATH. It looks in three places, in order:

1. `live.python` in the config;
2. the `CAMPY_LIVE_PYTHON` environment variable;
3. the python registered once per computer: in the inference environment, run `campy-session register-live` (or `python -m campy.session register-live`). It writes that python to `~/.campy/envs.json`.

Both environments must have the same campy installed, or `campy-session` stops before anything starts and says so. It compares their live feed code.

**What happens:**

1. It reads the config exactly as campy-acquire does ([Configs](configs.md)): the same checks, before anything starts, and a config built on a rig profile (`extends:`) works too, its `live:`, `view:` and `post:` sections combined with the profile's one level deep (`live: null` in the experiment turns off the profile's `live:`). It also checks those sections' own keys, and suggests the key you meant for a typo. `view: true` and `view: false` are short for `view: {show: true}` and `view: {show: false}`.
2. It makes the recording's folder (`<videoFolder>/<date and time>/`, as campy-acquire would). Into its `logs/` folder it writes:
   - the config as given (`session-config.original.yaml`);
   - the same combined into one file (`session-config.yaml`): every setting, with the profile and the command-line options in it, each line saying where its value came from. `campy-session post` reads it again;
   - the config campy-acquire runs (`campy-acquire.yaml`): the same, with `liveFeed: True` when something reads the feed.
3. It starts `campy-live` and waits until its models are warmed up: 5–40 s, longest the first time an engine is built (`live.ready_timeout_s`, default 120 s).
4. It starts `campy-live-view` (with `view`), then `campy-acquire`, which records into that folder. `campy-live` tracks from its first frame. Without a `view:` section, the view opens when `campy-live` tracks, or, without a `live:` section, when `displayFrameRate` is above 0: the cameras alone, at that many frames per second. `view: false` opens none. The `campy-acquire` it starts never opens a window of its own.
5. The recording ends at `recTimeInSec`, or at Ctrl-C. `campy-live` tracks to the last frame and ends by itself. The view closes, unless `keep_open` is set.

Each program's output is shown in the terminal, each line marked `[acquire]`, `[live]` or `[view]`, and kept in `<folder>/logs/<program>.log`. `campy-live`'s results go into the recording's folder (`campy-live.npy` and `.json`), ready for `campy-live-export`. `<folder>/launcher.json` records when each program started and ended, and its exit code. The exit code is campy-acquire's: 0 when every camera recorded to the end.

**The recording comes first.**

- `campy-acquire` runs as it does when started by hand. Ctrl-C reaches it directly, and it is never killed. If `campy-session` itself is closed or crashes, the recording goes on to `recTimeInSec`, and `campy-live` keeps tracking it. If `campy-acquire` is killed or crashes before it can say how the recording ended, `campy-session` sends a critical alert with its exit code ([Alerts](alerts.md#when-campy-acquire-is-killed-or-crashes)).
- If `campy-live` can't start (a wrong model folder, say), the recording goes on without tracking. With `live.required: true` instead, nothing is recorded.
- **Ctrl-C as the recording starts.** Before `campy-acquire` starts, nothing is recorded: `campy-session` ends `campy-live`, `campy-watch` and the view, and stops SpikeGLX's run if it started one. A Ctrl-C that comes while `campy-acquire` itself starts also reaches it through its stop file. If `campy-acquire` then ends without a single frame, `campy-session` ends at once. Before pull request 415, it waited 60 s for `campy-live`, and 60 s more for `campy-watch`: both were waiting for a feed that never came. After a recording, `campy-watch` gets 5 s to see the feed end; `campy-live` still gets 60 s to finish tracking.
- `campy-session` also starts **`campy-watch`** beside `campy-live` ([Alerts](alerts.md#beside-campy-live-campy-watch)). It sends what `campy-live-view` shows in red as alerts once it lasts, and writes them into `alerts-live.log` in the recording's folder. `live.watch: false` turns it off. Like `campy-live`, it isn't tied to `campy-session`: it watches the recording to its end. If it stops with an error mid-recording, `campy-session` sends a warning.
- If `campy-live` stops during the recording, or **hangs** (it runs but makes no result for 30 s while every camera records, which `campy-watch` reports; a camera that stops sending frames also stops campy-live's results, and is no reason to restart it), the cameras carry on. `campy-session` ends a hung `campy-live`, through its stop file and by force 30 s later if it must. Either way, it starts `campy-live` again after 10 s, then 1 and 5 minutes, at most 5 times an hour. Each restart writes its own log (`campy-live.part2.npy`, ...). After the fifth restart in an hour, `campy-session` gives up and sends a critical alert to the alerts' channels (`live/campy-live/restarts`). `live.restart: false` turns restarts off.
  - `campy-rules`, if you run it, keeps running through the restart. What its rules switched on goes off, the session's photometry trains keep running, and its rules start again on the new `campy-live`'s results. `campy-session` doesn't start or restart `campy-rules` itself: see [When campy-live ends or restarts](closed-loop.md#when-campy-live-ends-or-restarts).
- Checked with a `campy-live` frozen mid-recording (SIGSTOP): `campy-watch` reported it 31 s later, `campy-session` ended it 30 s after that, and started it again. Every camera kept every frame. `tests/test_session.py` runs the same check on every pull request, with those waits shortened to 5 s, 3 s and 1 s so that it records 30 s instead of 110 ([Development](development.md#running-the-tests)).
- One `campy-session` runs at a time on a computer.

**After the recording.** When every camera has recorded to the end, `campy-session` runs the steps of the config's `post:` section, and logs each one in `<folder>/logs/post.log`. Without a `post:` section, it runs `remux`, `join`, `align` and `export`:

```yaml
post:
  remux: true          # true (the default), keep, or false
  join: true           # a camera's video files after an ffmpeg restart, joined into one (the default)
  align: true          # campy-align: every camera on the trigger's timeline, and where the trigger paused (the default)
  calibrate: {}        # for a calibration recording: {calibrat3: <checkout>} makes calibration.toml (off by default)
  cage: {}             # a box with a 1-inch grid: {size: [W, D]} makes a new calibration's cage (off by default)
  export: true         # campy-live-export, when campy-live ran (the default)
  copy: "\\\\nas\\share\\recordings"   # optional: copies the recording's folder into this one, then checks every file
  run: ["python C:\\tools\\notify.py {folder}"]   # optional: your own commands
```

- **remux** turns each fragmented video (campy's default, readable after a crash) into a plain MP4 without re-encoding. Some readers have trouble with fragmented files (an older calibrat3 did), and a fragmented file's header has no frame count.
  - Before anything is replaced, ffmpeg's packet checksums of the two files are compared line by line: every packet, timestamp and the codec's header must be identical. Only then does the plain file replace the fragmented one.
  - With `remux: keep`, the fragmented file stays beside it as `<name>.fragmented.mp4`.
  - If the check fails, or the disk has no room for one more copy of the video, the original stays as it was, and the log says why.
  - On Windows, an antivirus scanner or an indexer sometimes holds a file that was just closed, and Windows then refuses to rename it. Each rename is tried again for about 5 s. If it is still refused, the original keeps its name (with `remux: keep` too), the log says so, and the other cameras are remuxed all the same. `campy-session post <folder> --only remux` tries that camera again later.
  - A 30 s video of 3 cameras takes a fraction of a second.
- **join** is for a camera whose ffmpeg was restarted during the recording (`restartFfmpeg`), so that its video is in more than one file (`0.mp4`, `0.part2.mp4`, ...). It joins them into one plain MP4, `0.joined.mp4`, without re-encoding, for the tools that read one video per camera: `campy-live-export` (and so LUC3D), `campy-label-pack`, `campy-model-fit` and `campy-synctest`, which say to run it when it hasn't. The files stay as they are.
  - Before it is kept, every packet of the joined video must be the files' packets, in order (ffmpeg's packet checksums), and there must be as many as "frametimes.npy" has rows. Files whose codec headers differ are not joined, since a join without re-encoding keeps only the first file's; each is whole on its own.
  - A file that holds no frame (its ffmpeg stopped before it wrote its first fragment) is left out. A recording without a restart has nothing to join.
  - After a crash (with `--force`), the join counts which frames each file holds, the cut last file too, and leaves out the rows of frames that never reached them ([Recordings](recordings.md#what-is-in-the-folder)).
- **align** runs `campy-align` ([Aligning cameras after recording](sync.md#aligning-cameras-after-recording)): `aligned.csv` in each camera's folder and `alignment.json` in the recording's, with each frame's trigger and its time. The log says where the trigger paused (pulses no camera has a frame for: no frame is lost, but every frame after is later than its number says) and which camera missed pulses the others got. It is skipped when no camera is triggered and none is a RatCam: there is no timeline to put them on.
- **calibrate**, for a calibration recording only (its videos in `<camera>/calibration_images/`) and only when `calibrate:` names a calibrat3 checkout: calibrat3, headless in the computer's Chrome, makes the recording's `calibration.toml` and `calibration_summary.json` ([A calibration every day](calibration.md#a-calibration-every-day-made-by-itself-calibrat3)).
- **cage**, for a box with a 1-inch grid on its floor and walls, only when `cage:` is on (`{size: [W, D]}`, the floor in inches): after a recording `campy-live` tracked in 3D whose calibration has no cage yet, `campy-cage` makes it from the recording's videos and saves it beside the calibration, so the first recording after each new calibration makes the cage for every later one. It never replaces a cage there already, drawn by hand or not. When `campy-cage` won't save one (camera names that look swapped, or a grid that misses the cameras' lines), the step says why, with its check pictures, and the next recording tries again ([The cage, made by itself too](calibration.md#the-cage-made-by-itself-too)).
- **export** runs `campy-live-export` in the inference environment, so the recording opens in LUC3D with the tracking on it (below). If `campy-live` was started again during the recording, its logs are joined first, in order.
- **copy** copies the whole recording folder into `copy.to`: with robocopy on Windows (`/E /J`: unbuffered, robocopy's mode for large files; pull request 627), with rsync on Linux and macOS (rsync also takes an address, `host:/path` or `user@host:/path`). Before pull request 627 robocopy ran with `/Z` (restartable mode), which on the Dell Pro Max Slim FCS1250 (a gigabit link to a network share, 30 November 2026) copied a 4 GB file at 25.6 MB/s; `/J` copied it at 114.8 MB/s and no flag at 116.8 MB/s, the link's own speed. With `/J` a file cut short is copied again from its start rather than from where it got to, and the copy doesn't pass through Windows' memory cache. In the panel, the page's **Copy each recording to** box takes the place of this step (below): it starts from `copy.to`, and copies in the background instead, so the next recording doesn't wait.
  - **Every file is then checked byte for byte.** Each file is read again from the recording's folder and from the copy, a piece at a time, side by side, and the two are compared byte for byte. That includes the cameras' videos, the logs, and SpikeGLX's and the Pico's folders when a session has them. A file missing from the copy, a different size, or one byte that differs fails the step and says which file and where it first differs. A Ctrl-C at `campy-session`'s console while it checks stops the check part way, and the step fails as *stopped (Ctrl-C): the check of the copy ... was not finished*, with how many files it didn't check to their end: those are `stopped` in `logs/post.json`, counted neither the same nor not, and nothing is deleted. Files it did find not the same before the stop are still said. Before pull request 570, such a check was said as every file it hadn't finished being *not the same in the copy*. `logs/post.json` keeps each file's result and its SHA-256 (of the bytes read from the recording's folder); `logs/post.log` has a line per file.
  - The copy's side is read past this computer's memory where the system allows it, so the check compares what the share holds, not what this computer remembers sending. On Windows the file is opened unbuffered, which a network share's client doesn't cache. A share that refuses unbuffered reads that large (Windows' error 87, as `\\localhost\C$` did on GitHub's Windows runner, found by `campy-session copycheck`) is read in smaller pieces, down to 64 KB, and one that refuses those too is read as any file is, said as `maybe cached` (pull request 583). On Linux the file's cached pages are dropped first (only pages already written out can be). On macOS caching is turned off for the file, but pages cached before may still be used. The step's message says which it was ("read uncached", "cache dropped" or "maybe cached"). The share may still answer from its own memory: the check shows that the share holds the same bytes, not that its disks do.
  - The two sides are read in step, so the recording's disk is read no faster than the share sends the copy back. Checking takes about as long as copying again: a chronic recording that writes about 475 GB a day has that much read back each day.
  - **It keeps out of live tracking's way.** It uses no GPU at all. It reads at most 100 MB/s from each side, however fast the share is. Its work, SHA-256 and the byte comparison, runs in two threads of its own at the lowest priority the system gives:
    - on Windows, background mode (lowest CPU, disk and memory priority) and idle CPU priority, so it gets only the time `campy-live`, `campy-acquire` and the encoders leave over;
    - on Linux, nice 19 and the idle disk class. The idle disk class only counts with the BFQ or CFQ disk schedulers; NVMe disks' default scheduler ignores it.

    On Linux, each piece of the recording is dropped from the file cache once read, so reading a day back doesn't push out what else is cached there. On Windows, background mode gives those pages the lowest memory priority. On an M-series Mac (macOS, where nothing is lowered), checking a 2.15 GB file took 0.7 CPU seconds per GB when not held back (1.6 GB/s, a little more than one core), and 15% of one core on average at the 100 MB/s cap.

    **Measured on the Dell Pro Max Slim FCS1250** (Core Ultra 9 285, RTX 2000 Ada, one 1 TB NVMe), on 10 November 2026, with campy dev `c146b51`:
    - **How it was run:** 3 emulated cameras at 60 fps recorded with Quick Sync H.265, with `campy-live` tracking them in 3D (the 5-mouse models), for 120 s (7,200 sets) each time. There were five runs: alone, with a check at its cap, with a check not held back, at the cap again, and alone again. All five ran under the rig lock.
    - **What was checked:** 10.7 GB of files against an identical copy on the same disk. That is harder on the disk than a check against a network share, because both sides are read from the computer's own disk.
    - **At the cap, nothing changed beyond the run-to-run spread.** A set reached 3D in 7.9/8.9 and 7.9/8.8 ms (p50/p99), against 7.8/8.8 and 7.9/8.7 ms alone. Inference stayed at 5.6/5.8 ms. Every set was tracked, none skipped, and every camera recorded all its frames. The check read 100 MB/s and used 12 CPU seconds in 141 s, about 9% of one core (0.85 CPU seconds per GB).
    - **Not held back** (only for comparison), it read 1.07 GB/s and used about one core. A set then reached 3D in 8.3/9.4 ms and inference took 5.7/6.0 ms: 0.4-0.6 ms later, still with nothing skipped. This is what the cap avoids.
    - **The rig lock marked the job as disturbed** (`RIG_CONTAMINATED`), with 7 sightings of load outside it:
      - the job's own disk traffic: writing the test data, and each check starting and ending;
      - the security software reading the test files (107 MB/s at one point);
      - Dell SupportAssist using 2.7 cores early in the last run without a check. It caused that run's one slow set (frame to 3D 18.9 ms).
    - No sighting involved the GPU, the encoders or the cameras.
  - The step writes its own `logs/post.log` and `logs/post.json` while it copies, so those two are left out of the big check. Once the step's result is in them, they are copied again and checked too, so the copy has the complete logs. Each is copied beside the copy's own (`post.json.tmp`) and moved into place once checked, as the recording's own `post.json` is each time post saves it, so a full disk or a share dropping part way leaves the old one whole, never part of a new one. The copy's `logs/post.json` says the copy step is running from the moment the copy begins (the panel's copies too), and once the step ends it says how it ended: done, failed (a file not the same, the copy program failed), stopped by a Ctrl-C, or left when the panel closed (**Close now, without the copies**), whenever the copy's folder can still be reached. Its `logs/post.log` says it too, as the recording's does: the step ends with one line, `copy: done, ...`, `copy: failed, <why>.` or, left, `copy: skipped, the panel closed ...; to copy it: campy-session post ... --only copy --to ...`. The panel's copies write that line just as `campy-session post` does (before pull request 575 they wrote it into `post.json` only, so a panel copy's `post.log` didn't say how it ended, nor give the command to copy it again). A copy cut short by a kill or a lost share keeps saying running, never done, even when an earlier copy into the same folder was done.
  - To an rsync address, `host:/path` or `user@host:/path` (a colon before any slash, as rsync reads it), the copy isn't read back, and the step says so. Such a copy is never checked, so the recording is never deleted after it, even with `--delete-after-verify` or the panel's tick box: `campy-session post` and the panel's alert say that the copy wasn't checked and the recording was kept. Without rsync, nothing is copied there: the step fails. A folder with a colon in its name is written with a slash before the colon (`./a:b`), as for rsync.
  - **Never onto the recording itself.** The step fails, copying and deleting nothing, when the copy's folder (`copy.to/<the recording's name>`) is the recording's own folder, is inside it, or holds it, also when it gets there another way: a link, or a network share of this computer's own disk (the same folder, found by the folders themselves, not their paths: campy makes a file in the recording's folder for a moment and looks for it through the copy's path. On Linux and macOS a share, NFS or FUSE mount of this disk has a device number of its own, so comparing the folders' device and file numbers alone would miss it). For example a recording `D:\data\rec1` with `--to D:\data` would otherwise have every file compared with itself, and pass. An rsync address isn't looked at.
  - **Never into another recording's copy.** Each recording's `logs/post.json` has an id of its own, which goes into its copy's folder before anything else is copied. When `copy.to/<the recording's name>` already holds files without that id, the step fails, copying and deleting nothing, and that folder stays as it was. It is another recording of the same name, or a copy campy can't tell is this one's (made by hand, or by a campy from before this check). With `sessionFolder: false` every recording goes into the same folder, so once one is copied and deleted the next has the same name; two rigs copying into one share can start recordings in the same second. Copying over it would replace that recording's files, perhaps its only copy. Copy into another folder, or move the old copy away first. This recording's own copy from before (cut short, failed, or made again with `--force`) holds its id, and is copied into as before. That id goes in the same way, beside the copy's `post.json` and then moved into place, so a disk that fills as it is written leaves the copy's id there (before pull request 569, a disk that filled just then could leave the copy's `post.json` cut, and the copy made again was refused as another recording's). An rsync address isn't looked at.
  - **Deleting the recording here, once its copy is checked**: off by default. `campy-session post <folder> --only copy --to <folder> --delete-after-verify`, the config's `copy: {to: ..., delete_after_verify: true}`, or the panel's tick box (below) turns it on. Once every file is the same in the copy, the recording's folder is deleted from this computer, after every other step. It is kept, and the log and `post.json` say why, when:
    - the recording didn't stop cleanly (`campy-acquire` failed, or a camera's `metadata.csv` has no totals or an error): it is copied and checked as any other, but always stays here, to be looked at where it was made, even with `--force`. The panel also sends an alert for it (below), since the disk isn't freed;
    - any file differs or is missing (the step fails);
    - a program still has a file in it open: SpikeGLX, ffmpeg, `campy-acquire`, a viewer. On Windows, each file must open for campy alone; on Linux, no process may have a file or its working folder in it (only the processes of the user campy runs as can be seen, so a program another user runs, or a system service, isn't: on a computer others log in to, close their programs first, or delete by hand); on macOS, `lsof` must find none;
    - anything in it changed after the check: a new file, a file gone, or a different size or change time;
    - the panel still wants it (a recording into it, another copy of it waiting);
    - the copy is on the same disk (filesystem) as the recording: a copy into a network share's mount point while the share isn't mounted lands in its empty folder on this computer's own disk, and deleting the recording would leave its only copy here. The copy and its check still run; only the deletion is refused, with why. A copy to a second disk of this computer is elsewhere and deletes as usual. (The disks are told apart by their device numbers, links followed; on Windows by the volume's serial number.)
    - the copy is on this computer's own share: this computer's disk mounted back as a network share (SMB or NFS) from `localhost`, a loopback address, this computer's own name or one of its own addresses, or on Windows a UNC path (`\\localhost\...`) or mapped drive to one. On Linux and macOS such a mount has a device number of its own, so the check above would take it for another disk; the share's server, from the mount table (Linux's `/proc/self/mountinfo`, macOS's `mount`), says it is this computer. Kept, said why. Where the mount table can't be read, the device numbers alone decide, as before.

    The folder is first renamed to `<name>.deleting-campy`, so nothing can open it by its old name, then compared once more, and only then removed. A folder of that name left behind is one whose removal was cut short; its copy was checked in full. Nothing is ever deleted in the copy. `campy-session run` (from a terminal) checks its copy too but never deletes; the panel and `campy-session post` do. With the copy already done, `campy-session post` needs `--force` to copy, check and then delete.
  - **One copy of a recording at a time.** A copy by hand (`campy-session post <folder> --only copy`) and the panel's copy of the same recording, both deleting after the check, could run at once before pull request 574: one could delete the folder while the other was still copying or checking it. Nothing was lost (the one that deleted had checked its copy first), but the other failed with errors about missing files, or said the recording hadn't stopped cleanly. Now each copy holds a lock for that recording from before it copies to after it deletes, and a second copy waits for it, saying once that another copy is running and which (`the panel's copy, process 1234, since ...`). It then finds what the first did: a folder deleted meanwhile is **already copied into ... and deleted from this computer by another copy of it**, not an error, and nothing more is copied or deleted; a copy the first finished is done already (`--force` copies and checks it again); otherwise it copies what is still to copy, checks every file, and deletes if asked. So exactly one of them deletes it. The lock is the operating system's lock on a small file in campy's status folder (`~/.campy/status/copy-locks`), not in the recording's: it is never copied, checked or deleted with the recording, and it ends with the process that holds it, so a copy killed or a power cut never leaves a recording locked. The lock belongs to the recording's folder, not to the path you type: a copy by hand that reaches the recording another way (a link, a bind mount, another drive letter, a network share of this computer's own disk) waits for the panel's all the same (since pull request 578; before it, each path got a lock of its own, so they could run at once again). Where a folder's file id can't be read (some network shares), its path is used, with links resolved. The lock is only between copies on the same computer.

    A copy that holds the lock writes how far it has got into the lock's file every few seconds: the bytes copied and checked so far, and when that last grew. A copy waiting for it keeps waiting however long it takes (a copy of 2.9 TB takes about 7 hours at the 115 MB/s robocopy reached with `/J`, and took two days at the 17 MB/s of `/Z`, before pull request 627), and is never ended or taken over, but once the other has copied or checked nothing for 15 minutes it says **The other copy of this recording seems stalled**, since when, how far it got, who holds it (`the panel's copy, process 1234, since ...`, with that process's command line) and how to end it: stop that process and the copy program it started (`taskkill /PID 1234 /T /F` on Windows, `pkill -P 1234; kill 1234` elsewhere, or close the panel or the `campy-session post` window that runs it). The lock ends with it, and the waiting copy goes on. It says so again only if the other copy moves and then stalls again. The panel's copy, waiting like this, also sends it as an alert, once for each stall. Ctrl-C still stops a copy by hand that waits.
- **run** runs your own commands in a shell, with `{folder}` replaced by the recording's folder. One that fails is logged, and the next one still runs.

After a crash, or when a camera didn't record to the end, none of them run, and `campy-session` says why. The recording's fragmented videos stay readable up to their last second. To run the steps again by hand, or after looking at a crashed recording:

```
campy-session post <recording folder>                 # the steps not done yet
campy-session post <recording folder> --only remux    # one step
campy-session post <recording folder> --only join     # after an ffmpeg restart, before campy-live-export by hand
campy-session post <recording folder> --force         # after a crash, or again
campy-session post <recording folder> --only copy --to "\\nas\share\recordings"   # a copy into this folder
campy-session post <recording folder> --only copy --to "\\nas\share\recordings" --delete-after-verify   # then deleted here
```

`campy-session post` also works on a recording made with `campy-acquire` alone. There, every camera's `metadata.csv` must have its totals and no `cameraError`, `videoError` or `frameTimesError`, unless you give `--force`. What each step did is kept in `<folder>/logs/post.json`, so running `post` again repeats nothing that is done. A Ctrl-C during the steps stops them after the current one.

#### Checking the copy step on a rig: `campy-session copycheck`

`campy-session copycheck` runs the copy step's real code on the rig itself, against small fake sessions it makes for the purpose, and says for each of seven cases whether it behaved as it should. It never touches a recording: every folder it makes is named `campy-copycheck-<date>-<time>-<random>-...` and holds a marker file (`campy-copycheck.json`) with that run's token, and it removes only folders with its own name and marker (or, for a copy cut short, its own session's id in the copy's `post.json`). It makes a folder of its own in `--to`, `<--to>/campy-copycheck-<date>-<time>-<random>` (with its marker), and every copy goes in there, as `<that folder>/<the fake session's name>`, so it can never land in a recording's copy beside it; that folder is removed at the end (pull request 602). Anything it couldn't remove is in the report.

```
campy-session copycheck --to "\\server\share\<your folder>" --here D:\data\copycheck
python -m campy.copyrigcheck --to ... --here ...       # the same
```

`--to` is required: a folder on the share that is there, such as the one the panel's **Copy each recording to** box has; the check makes its own folder in it (pull request 602). When `--to` isn't there, the check says so; it says it can't reach the share only when the folder holding `--to` isn't there either (pull request 596). When it can't make its folder in `--to` (no permission to write there), it says why and runs nothing. On the Dell Pro Max Slim FCS1250 (Windows 11, 29 November 2026) all seven cases passed against its server's share in about a minute, and again on 30 November with the check making its own folder in an existing `--to` (pull request 602), in 12 seconds (pull request 606), and again on 30 November at 11:37 PM with robocopy's `/J` (pull request 627). `--here` is where the fake sessions are made, on the recordings' disk; without it, a `campy-copycheck` folder beside the config's `videoFolder` (`--config`, else the rig profile's). Each fake session is a few MB (`--mb`, default 4): four camera folders with a video and a `metadata.csv` with its totals, SpikeGLX's and the Pico's folders, `launcher.json` and `logs/post.json` as a recording that stopped cleanly has them. A copy by hand is `campy-session post <session> --only copy --to <folder>` in a process of its own, as a person runs it; the panel's copy is campy's copy queue (`copyqueue.CopyQueue`), as the panel runs it. Each case has a time limit (`--timeout`: 180 s for the small sessions, and for a large `--mb` the time to make, copy and read back the session at 8 MB/s each, about 20 hours for `--mb 200000`) and cleans up whatever happened:

1. a copy to the server with the delete on: copied, checked byte for byte, deleted here, the copy's `logs/post.json` and `post.log` saying done (skipped when `--to` is on this computer's own disk or share, where a delete is rightly refused);
2. a copy into a folder on the session's own disk (as a share not mounted leaves its empty folder): copied and checked, kept here, saying why;
3. a copy to this computer's own share (`\\localhost\D$\...` to `--here` on Windows, or `--own-share`): kept, saying why (skipped when no such share is reached);
4. a copy by hand while the panel's copy of the same session runs: it says once that it waits, then that the session was copied and deleted by the other; exactly one deletes it (skipped as 1 is);
5. a copy waiting behind one that holds the lock and is suspended mid-copy (with its copy program): with the stall time made 2 s for the check's own copies (`--stall-s`; the environment variable `CAMPY_TEST_COPY_WAIT_STALL_S`, which only this check and tests set), it says the other seems stalled, naming its process; resumed, both end;
6. the share unreachable as a copy starts (a share that isn't on `--to`'s server, or a path under a file): the copy fails with the reason, the session is kept as it was, nothing is written there;
7. two paths to one session (a `subst` drive letter, Windows only): one lock, the second copy waits. The first copy is held at the lock by a file the check removes once the second says it waits (`CAMPY_TEST_COPY_HOLD`, which only this check sets), not suspended: suspended part way through writing its `logs/post.json`, it left that file refused to the second copy on Windows, and the case failed about 1 run in 100 (pull request 651).

**A large copy** (pull request 625): `--only 1 --mb <MB>` makes one fake session of about 0.95 × that many MB (`--mb 200000` gives a 70 GB SpikeGLX file and four camera files of 30 GB each: 190 GB) and copies it to the server with the delete on, to measure the copy at the size of a real session. Its files are written 8 MB at a time, of random bytes that nothing can compress or find twice, and hashed as they are written, so a session of any size is made in little memory. Before it writes anything, it checks that `--here` and `--to` each have room for it (its size, 1% and 100 MB more), and fails saying how much is free and how much is needed when either doesn't. The report says how fast the session was written here, how long the copy program took and how long the copy step's check took (read back on both sides and compared), each in MB/s, from the copy's own `logs/post.json` (whose copy step now records `bytes`, `copy_seconds` and `check_seconds`, from `campy-session post` and the panel's copy alike). For a session of 1,000 MB or more, the check's own comparison of the copy, after the copy step's, reads each large file's size and 16 pieces of 8 MB (its first, its last and 14 spread between) rather than every byte again: the copy step's check has already read every byte back, and a third full read would add hours over the network. On the Dell Pro Max Slim FCS1250 (Windows 11, a gigabit link to a network share), with robocopy's `/J` (pull request 627): `--mb 20000` (19.0 GB) copied at 113.2 MB/s and was read back at 100.0 MB/s, 6.0 minutes for the whole step; `--mb 200000` (190.0 GB: made on its data disk in 207 s at 918 MB/s) copied in 27.3 minutes at 116.2 MB/s and was read back in 31.7 minutes at 100.0 MB/s, 59 minutes for the step, and passed (30 November–1 December 2026). A 6-day session's 2.9 TB would take about 7 hours to copy and 8 to check at those rates.

The report (PASS, FAIL with what was expected and what happened, or SKIPPED with why) is on the screen and in `--here`: `<run>-report.json`, and `<run>-report.txt`, which writes this computer's paths as `<here>`, `<to>` and `~`, to paste into a run book. The exit code is 1 when any case failed. campy's tests run it end to end on Linux, ARM and Windows with test folders standing in for the share (cases 3 and 7 skipped off Windows, 1 and 4 where no second disk is at hand).


### From a page in the browser: `campy-session panel`

The same recording can be run from a page in the browser. On the rigs this is how every recording starts, with live tracking or without, so nobody types a launcher command:

```
campy-session panel <config>.yaml
campy-session panel <folder of configs>
```

It opens the page in this computer's browser, and prints its address. Given a folder, it is one panel for every experiment on the rig: the page's **Experiment** list picks the config it records with, among the ones starred on the page (before any star, those with a `panel.title`), and **Show all configs** lists the rest of the folder with why any can't be used. Changing it, only while nothing records, loads that config as if the panel had been opened with it. The stars and the last pick are kept for each folder in `~/.campy/status/panel-types.json` ([Recording a session from the desktop](recording-a-session.md#pick-the-experiment)). A recording starts only when someone presses **Start recording** on the page, never on its own. Its length is the config's `recTimeInSec`. After each recording the page is ready for the next one, into a new folder. **Close the panel** at the top of the page closes it when nothing is recording, and so does Ctrl-C in its console, unless the panel holds the rig's lock (below).

**Copies to another folder.** The page's **Copy each recording to** box (optional) names a folder, a network share for example. Once a recording and its other steps have ended, the panel copies its folder there, as the `copy` step does (robocopy or rsync, then every file checked byte for byte), but in the background, one recording at a time, while the next one records. The page lists each copy (waiting; copying, with the GB so far (what robocopy or rsync has written: a big file counts as it copies, not at once as it starts), its speed over the last 20 seconds or so (`at 110 MB/s`), a progress bar and an estimate of the time left at that speed (at its average rate until there is one); checking, with the GB read back so far, its read-back speed and its own time left; nothing done for 15 seconds: **stalled**, with how long, instead of a speed and a time left; done; failed; the copy under way also has its time left in big numbers at the top right of the page's **Copying in the background** strip, with its percent done in front of it, counting down every second, and under them a small plot of its speed since it began), with what the check found (**verified**, or how many files were **not the same**), and shows the last recording's as its copy step. While any copy is running or waiting, a **Copying in the background** strip under the page's header shows it in every state, during the next recording too, and the result goes into the recording's `logs/post.json` as the copy step's, and into its `logs/post.log` as the step's last line, as `campy-session post` writes it (both go into the copy's `logs/` too). The panel checks at Start that the folder can be reached, and refuses the folder the recording goes into (with a Pico, the chosen length's own `videoFolder`) or a folder inside it, also when it is the same folder by another path (a link, a network share of this disk). When the folder isn't there but the one it goes in is, the refusal comes with a **Create this folder** button, which makes that one folder (never more than the last level), and Start can be pressed again. It remembers the folder for each config (`~/.campy/status/panel_copy.json`); the box starts from the config's `post: copy:` otherwise, and an empty box copies nothing. The config's own copy step doesn't run in the panel. Under the box, **Delete each recording from this computer once its copy is checked** (off by default; the config's `post: copy: delete_after_verify: true` ticks it, and the page remembers it for each config with the folder) deletes each recording's folder here once every file of it is the same in the copy, as the `copy` step's `--delete-after-verify` does (above); the list then says **deleted here** or **kept here**, with why. A copy of the same recording by hand (`campy-session post --only copy`) running at the same time is waited for, and waits for the panel's ([One copy of a recording at a time](#one-copy-of-a-recording-at-a-time) above). A copy that fails, or a recording kept though it was to be deleted (one that didn't stop cleanly too), is also sent as an alert to the alerts' channels (`~/.campy/alerts.yaml`), since the disk then fills. **Close the panel** with copies still running waits for them, then closes by itself; **Close now, without the copies** leaves them, and each such recording's `post.log` gives the `campy-session post <folder> --only copy --to <folder>` that copies it by hand. A copy already checked, whose logs are being copied again or whose folder is being deleted, isn't left: the panel closes once it ends (seconds), so its result and its alert still go out, and Ctrl-C in its window does the same (Ctrl-C again closes at once).

On the Dell Pro Tower Plus (8 cameras at 60 fps, AV1 on Quick Sync, 9 November 2026), a 2.1 GB recording copied to a network share at 21 MB/s, during another recording. That recording's frames reached the computer as punctually during the copy as outside it: 99% within 0.24 ms of their time and the latest 0.8 ms, with no frame dropped and no warning. Copying while campy-live tracks, on the same computer the same day (3 emulated cameras at 60 fps recorded with Quick Sync, the 5-mouse models on its RTX A2000, 120 s each, under the rig lock): every one of 7,200 sets was tracked, none skipped, with or without a copy. Alone, before and after, a set took 6.9/7.2 and 7.1/7.4 ms (p50/p99) and reached 3D in 9.3/10.5 and 9.5/10.6 ms; with a 2.1 GB copy running, 7.0/7.4 and 9.4/10.9 ms. In the 10-second windows the copy overlapped, the p99 to 3D was 11.1-11.3 ms instead of 10.5-10.9: about 0.5 ms, and the p50 didn't move. That copy went from disk to disk on the computer at 67 MB/s, three times the network share's rate, so a copy to a share loads it less.

**On a rig shared with tests,** `panel: {rig_lock: auto}` in the config (with a folder, in any of its configs) makes the panel wait for the rig to be free and hold it (an external lock program, such as a lab's `rig.py` from [rig-lock](https://github.com/olinesn/rig-lock), as installed on the rig: `C:\campy_data\live\rig.py` on Windows, `~/sleap-bench/rig.py` on Linux; or give its path) for as long as the panel is open. Ctrl-C in its window then does nothing: it would reach `rig.py` too, which ends every program of its job at once, before anything is stopped in order. Use **Close the panel**. Closing the panel's window instead ends the panel, and whatever it runs, within seconds, but no longer leaves the rig's lock behind: `rig.py` frees it as the window closes ([development.md](development.md)). `panel.owner` is the name `rig.py status` shows (default `panel`). The panel takes the rig with `RIG_ALLOW=ephys`, so SpikeGLX or Open Ephys running beside it, which keeps tests away from the rig, doesn't keep the panel waiting ([development.md](development.md#timing-tests-on-a-shared-machine)).

**The view** (`campy-live-view`) runs with `view.python` when given, else with `campy-live`'s environment (`live.python`, or the one `campy-session register-live` registered), which has the view's OpenCV, even for a recording without a `live:` section; else with the recording's own python.

What the page shows, refreshed every second:

- **Before the start:**
  - the experiment's name, the animal IDs and notes, which go into the recording's `session.json`;
  - **Record**, the switches: one for each part of the experiment the page can leave out of a recording. **Video**, with a Pico and SpikeGLX and no `box:`: off, no cameras: the Pico's bouts with `pico.set` `CAMERA: 0` (no camera pulse) and SpikeGLX's run, without `campy-acquire`, `campy-live` or the viewer; campy-session's devices' watch sends the alerts meanwhile (the Pico, SpikeGLX, the disk: [Alerts](alerts.md#the-pico-and-spikeglx-campy-sessions-devices-watch)). **Probe**, with `spikeglx.devices` naming a probe and a OneBox: off, SpikeGLX records the OneBoxes alone (`spikeglx.devices` and `write_mb_s`, from `onebox_mb_s`, marked in `session-config.yaml`), with no Live ephys card. **Photometry**, with a Pico and `panel.led_power`: off, the Pico's bouts run without the LEDs (`pico.set` `LEDS: 0`, marked in `session-config.yaml`), and no LED power is asked for. **Live tracking**, with a `live:` section: off, the recording runs as if the config had no `live:` section (no `campy-live` and none of its checks; the viewer still shows the cameras), and a yellow check says so. The switches are kept for each config in `~/.campy/status/panel-switches.json` (as the last Start left them), in the recording's `session.json` (`experiment.fields.switches`, for example `{"live": false}`) and as a first line in its `logs/session-config.yaml`;
  - with live tracking (a `live:` section, not switched off), **Animals to track**: `campy-live`'s `--animals` for this panel's recordings (the 3D identities 0 … n−1), and its `--max-instances` too unless `live.args` gives one, as `live.animals` does: one more than the animals with 3D (`live.calibration`), as many without ([One spare detection per camera frame](#one-spare-detection-per-camera-frame-with-3d---max-instances-animals--1)). A whole number from 1 to 20. It opens on the number last started with that config (kept in `~/.campy/status/panel-animals.json`), else `live.animals`, else `campy-live`'s own 5. The config is never changed. The recording keeps it in `session.json` (`experiment.fields.liveAnimals`), in `logs/session-config.yaml` and `campy-acquire.yaml` (`live: animals:`, marked as entered on the page) and in `campy-live-session.json`'s command line. The page warns when the Animal IDs don't count as many, and the checks warn when a `--max-instances` in `live.args` is below it. Another `--max-instances` is another input size for `--fixed-crops`, so with `--engine` a pair's first start with a new number builds new engines (about 26–28 s on the Windows rigs' NVIDIA GPUs); they are cached by their input size ([Compiled networks](#compiled-networks---engine-on-by-default-with-a-gpu)), so an engine built for another number is never used. CUDA graphs are recorded at every start, for every count up to cameras × `--max-instances`. campy-live-view, campy-watch and the panel's **Tracked in 3D** tile take the number from `campy-live`'s results feed;
  - with trained models (`live: model: sleap`), the **live models**: which centroid and instance models `campy-live` tracks with (the model picker, below);
  - the checks. Some stop a start: `campy-live`'s environment not found or not the same campy, or another `campy-session` running. Others only warn: less free disk space than `alertDiskFreeGB`. With a Pico (`pico:`), the disk line is what the chosen length's plan needs instead (SpikeGLX while the gate is open, at `spikeglx.write_mb_s`, and the videos at `panel.video_mb_s` a camera: an estimate), and a length that doesn't fit, keeping `stopAtFreeGB`, stops the start unless the page's confirm passes over it ([Recording a session](recording-a-session.md#chronicrecord-sessions-the-pico-and-spikeglx)). With a folder in **Copy each recording to** as well, a line says whether that folder's drive has room for the length's recording (twice that when it is the recordings' own drive): only a warning when it hasn't, since a copy that runs out of space fails and the recording stays where it was made. It is the folder in the box now, the one Start copies into, checked again each time the box holds another folder (once you click or tab out of it), and the **Disk free** tile's ring for the copies follows it too. A network share is measured at most every 10 s, so a slow one can't slow the page.
- **While it records:**
  - **time:** elapsed, against the planned length;
  - **each camera:** a grey thumbnail, refreshed once a second; its frames per second and frame number; and its health, from the same checks `campy-live-view` draws in red: `NO FRAMES`, `CAMERA LOST` (its feed ended while the others record on: unplugged), behind, `LOST`, `GAP`, `LATE`, frames ahead or behind. With the config's `alertTriggerPauseSec`, every camera stopping at once is a planned trigger pause, shown as a grey `PAUSED` instead of `NO FRAMES` (until `alertNoFramesSec`). When campy-acquire's watch is running, also its dropped frames and write queue;
  - **disk:** free space, and roughly how long it lasts at the rate it's filling (with a Pico, what the rest of its plan still needs);
  - **tracking:** how many animals `campy-live` tracked in 3D over the last second;
  - **warnings:** from the alerts' logs in the recording's folder, and anything `campy-session` reported;
  - **bookmarks:** a note box and an Add button. They write the same `bookmarks.csv` in the recording's folder as `campy-live-view`'s `m` key, and the two never give two bookmarks the same number;
  - **programs:** each one's state, and a button that opens `campy-live-view` again if it was closed.
- **Everywhere:** the LUC3D logo in the page's header and as its browser-tab icon (inline in the page: nothing is fetched); in the top right corner, which campy the panel runs, as LUC3D shows its own: version, git branch and commit, for example `v2.7.0 +96 · dev · 7bf012ec` (`+96`: 96 commits after the v2.7.0 release, from `git describe`, so a checkout newer than the release doesn't read as the release; and `modified` when the checkout's files differ from that commit; the full commit in its tooltip). It is read as the panel starts, so after an update it changes once the panel is opened again; under the title, what the folder or file shown is (the folder being recorded into, the previous recording's, or the settings file).
- **After it:**
  - **what went wrong while it recorded**, in a few lines: the cameras that dropped frames (`framesDropped` of `totalFrames`, with `writeQueueMaxSec`), lost frames in a stopped ffmpeg (`framesLostInEncoder`) or before they reached campy (`flirFramesLost`), a camera's `cameraError`, `videoError` or `frameTimesError`, a camera with no totals (it didn't close), each critical alert (when it turned critical, and whether it was resolved or still open at the end) and the warnings still open at the end. One line when there was nothing: `All 8 cameras: every frame saved (3,285 frames each)`. It is read from the recording's folder: each camera's `metadata.csv` (for a camera whose `metadata.csv` has no totals, its end line in `logs/campy-acquire.log`), `alerts.log` and `alerts-live.log`. It stays until the next recording starts. A panel opened again after a recording has ended shows that recording as the previous one (from `~/.campy/status/launcher.json`), with its steps and this summary;
  - each step of `post:`, as it runs: which one is running ("Step 4 of 8", with a progress bar in the header), for how long, and its latest line, from `logs/post.json`, which `campy-session post` rewrites as each step starts and as it goes (`plan`, `running`, each step's `state`, `message` and, for `calibrate` and `cage`, `fraction`).

#### Picking the live models on the panel

The panel's **Live models** box chooses the trained models for the recordings it starts, so a newly trained pair can be tried without editing the config. It offers:

- the config's own pair, `live.centroid` and `live.instance`;
- named pairs, `panel.model_sets`, the pairs that go together;
- every trained model in the folders `panel.models` names. The panel looks up to 4 folders down for sleap-nn model folders (a `best.ckpt` beside a `training_config.yaml` or `.json`). That includes the `models/` folder of a SLEAP training job.

```yaml
# In the rig profile (~/.campy/configs/<rig>.yaml): the models this rig keeps
panel:
  models: ["C:\\campy_data\\live\\models", "D:\\training\\models"]   # folders to pick from (one folder: no list needed)
  model_sets:
    old pair: {centroid: "C:\\campy_data\\live\\models\\centroid_old", instance: "C:\\campy_data\\live\\models\\instance_old"}

# In the experiment's config, as before: its own pair, still the default
live:
  centroid: "C:\\campy_data\\live\\models\\centroid"
  instance: "C:\\campy_data\\live\\models\\instance"
```

The two lists are `panel:` keys rather than `live:` ones so that a rig profile can hold them. A `live:` section in a profile would turn on live tracking for every experiment built on it; a `panel:` section turns on nothing, and the box shows only for a config with a `live:` section and `model: sleap`. An experiment's own `panel: models:` replaces the profile's. A relative folder in `panel.models` is taken from the folder of the config file that names it: the profile's folder, for a profile's. A config without `panel.models` or `panel.model_sets` works as before, and the box shows the config's pair alone. A config with either can leave out `live.centroid` and `live.instance`. The panel then opens on the first set, or asks for a pick. `campy-session run` still needs the two folders.

Since 8 November 2026 the rig profiles of the EVO-X2, the Pro Max Slim, the Precision 7875 and the Pro Tower Plus each set `panel: models:` to the rig's own model folder (`C:\campy_data\live\models`, or `~/sleap-bench/live/models` on the EVO-X2). The Precision 7875's also names the folder where its SLEAP training jobs are saved. The Windows 11 VM's has none, because it keeps no models.

Each model is described from its own files, without loading it:

- its kind: centroid, centered instance or multi-class top-down. Bottom-up and single-instance models are left out: `campy-live` runs top-down models;
- its input: scale, the crop (instance models), and the frame size it was trained on;
- its network: max stride, output stride, filters;
- its skeleton's node count, and the date of its `best.ckpt`;
- its validation score, when the folder has sleap-nn's `training_log.csv` (a SLEAP training job's folder does; the rigs' copied model folders usually don't). The score is taken at the epoch with the lowest validation loss, the one `best.ckpt` keeps: F1 for a centroid model, mAP and mOKS for an instance model.

Folder names don't say which centroid model goes with which instance model, so the box pairs them by skeleton. The instance list puts the models with the centroid's skeleton first, newest first; the others are marked "(other skeleton)". Picking a centroid model also picks, of the instance models with its skeleton, the one trained nearest to it in time: a training job's two halves, as a rule. An instance model picked after that stays as picked.

The checks list then says what the pick means:

- **stops the start:**
  - a folder, `best.ckpt` or training config missing;
  - a model in the wrong place (a centroid model as the instance model);
  - a centroid model whose anchor part the instance model's skeleton lacks.
- **only warns:**
  - skeletons that differ but share the anchor;
  - a pair `--fixed-crops` can't run: a multi-class model, or box-scaled crops. `campy-live` then runs sleap-nn's own top-down layer, which is slower. If the config's `live.args` force `--fixed-crops on`, this one stops the start too;
  - a model trained on another frame size than the cameras', or an instance crop larger than a camera's frames;
  - with cameras of different sizes, each camera's scale into the model's frame, and a warning when one is resized ([Cameras of different sizes](#cameras-of-different-sizes)).
- **a note:** a pair new to the rig builds its compiled engines at its first start (`--engine`: about 26–28 s on the Windows rigs' NVIDIA GPUs), then loads them from the cache. `live.ready_timeout_s` (120 s) leaves room for it.

The `campy-live` environment's sleap-nn version is checked as before.

**A pick changes only the panel's recordings, never the config.** At Start, it goes into that recording's `live:` section. So the recording's `session-config.yaml` and `campy-acquire.yaml` (and through it `session.json`) say which models it used, each picked line marked `# panel (picked on campy-session panel's page)`. `campy-live-session.json` records the two folders and their `best.ckpt` hashes, as always, and `launcher.json` has `live_models`. The last pair started from each config is kept in `~/.campy/status/panel-models.json`. The next panel opened with that config starts on it, as long as both folders are still there. **Look again** looks through `panel.models` again, for a model trained while the panel was open. While a recording runs, the pick can't change; it applies from the next recording.
- **With a Pico and SpikeGLX** (the config's `pico:` and `spikeglx:` sections, as in ChronicRecord's): the session's length to choose, their own checks, each step (SpikeGLX's run, the gate check, the Pico), the Pico's bout and pulses, SpikeGLX's run and files, a **Start the Pico** button once every camera is ready, and a Stop that asks whether to stop after the Pico's bout or now ([Recording a session from the desktop](recording-a-session.md#chronicrecord-sessions-the-pico-and-spikeglx), [chronicrecord/README.md](../chronicrecord/README.md#from-the-panel)).

**Stop** stops the recording exactly as Ctrl-C does: each camera closes its video. If a camera hangs while closing, the button turns into **Stop now, without closing**, for a few seconds. Closing the page stops nothing, and the page can be opened again at any time: from the printed address, or by running `campy-session panel` again (or double-clicking the icon). The key in the page's address (`?t=...`) is kept in `~/.campy/status/panel-key.json`, readable by your user only, and the next panel uses it again, so a tab left open or restored by the browser keeps working; `campy-session panel --new-key` makes a new one (tabs with the old key then get a page saying they belong to a closed panel). On Linux and macOS a key file that others can read is replaced by a new key. While the panel is closed, the page says so and reconnects by itself. A panel that is already open writes its address into `~/.campy/status/panel.json`, readable by your user only, and a second launch that finds it answering opens that page in the browser and ends, instead of refusing with "Another campy-session is running".

The page is served only to this computer (`127.0.0.1`):

- **Over Remote Desktop** (Windows), open it in the rig's own browser.
- **From another computer**, go through SSH: run `ssh -L 8765:127.0.0.1:8765 <rig>`, then open the printed address on your own computer.

Every request needs the random key in that address, so no other program on the computer can press Start or Stop. It must also be addressed to this computer (`127.0.0.1`, `localhost` or `[::1]`), so a web page in the rig's browser that has somehow learnt the key still can't press Start or Stop. The page is on port 8765; if another program already listens there, the panel takes the next free port (8766, 8767 and so on, up to 8784), and the printed address and SSH line say which. Before pull request 447, a second panel on Windows (or a panel beside another Python web server) could take the port the first was already listening on and share it, so the page's requests could reach the other one. `--port` picks another starting port, and `--no-browser` only prints the address.

**Closing the panel's window never ends a recording.** The panel starts `campy-acquire` and `campy-live` apart from its own console: on Windows in a hidden console of their own, on Linux in a session of their own. So closing the window, or the terminal, or the panel crashing, leaves the recording going to its end, with `campy-live` tracking it. Stop and Ctrl-C in the panel's window reach `campy-acquire` through its stop file. A panel opened again while such a recording is still running says so, refuses to start another (two recordings can't share the cameras), and offers **Stop that recording**. `campy-session run` in a terminal keeps its own behaviour: there, Ctrl-C reaches `campy-acquire` directly.

**A desktop icon** for labmates: `campy-session shortcut <folder of configs>` makes the rig's one icon, **campy recording**, whose panel picks the experiment on its page; `campy-session shortcut <config>.yaml --name "Record: 3 cameras"` makes one for a single config. It's a shortcut on Windows, a `.desktop` file on Linux and a `.command` file on macOS. [Recording a session from the desktop](recording-a-session.md) is the page to give them.

### By hand

The three programs can also be started separately, as `campy-session` does:

1. **Start `campy-live` first**, in the inference environment:
   ```
   campy-live --cameras 3 --model sleap --centroid <centroid model folder> --instance <centered-instance model folder> \
       --animals 5 --calibration calibration.toml
   ```
   It loads the models and warms them up before any frame exists, compiling the networks if it can ([Compiled networks](#compiled-networks---engine-on-by-default-with-a-gpu)), then prints `Waiting for the live feed`. On a computer with performance and efficiency cores (Intel Core Ultra and 12th-generation Core or later) it first moves itself onto the performance cores at High priority, and once the feed appears it moves campy-acquire, its camera processes and their encoders onto the efficiency cores (see below, On Windows). The wait is 5–8 s on the EVO-X2 and up to about 18 s on Windows, mostly imports. The first start with a new model, GPU or update takes 13–35 s longer while the compiled networks are made; they are kept, and later starts take 0–4 s longer than without. It assumes 1280 × 1024 grey frames. For other cameras, give `--frame-shape <height>x<width>x<channels>` (one per camera, separated by commas, when the cameras differ in size: [Cameras of different sizes](#cameras-of-different-sizes)), or it builds the model again when the frames arrive and misses the first seconds. `campy-session` gives it from the config's `frameHeight`, `frameWidth` and `pixelFormatInput`.
2. **Start the recording** with the live feed on:
   ```
   campy-acquire <config>.yaml --liveFeed True
   ```
   Because `campy-live` is already waiting, it analyses the recording from the first frame. It looks for the feed every 20 ms and takes its first set at once, writing `campy-live-session.json` in the background. On the Precision 7875, with three emulated cameras at 60 fps and the trained models with 3D, it tracked from frame 1 both ways, by hand and through `campy-session`, with all 1,200 sets tracked and none skipped. On dev between pull requests 163 and 183 (never in a release), writing that file came first, and the first 64–73 frames, 1.1–1.2 s, went untracked.
3. **Optionally, watch it** in the inference environment:
   ```
   campy-live-view
   ```
   It runs as a separate program at low priority and stays open from one recording to the next. Its `c` key, or the "Fast CPUs" box in its panel, moves `campy-live` on and off the performance cores while both run, and the panel shows `campy-live`'s inference time over the last 2 s, so you can see the difference. A camera unplugged mid-recording leaves the others drawn: its tile shows its last frame dimmed, with `CAMERA LOST` across it, until it is plugged back in (FLIR) (see [Seeing the cameras](acquire.md#seeing-the-cameras-displayframerate)). On a computer without a screen (over SSH), `campy-live-view --no-window --png <folder>` saves pictures instead.
4. **For an unattended recording, also start `campy-watch`**, in either environment:
   ```
   campy-watch --cameras 3
   ```
   It runs campy-live-view's checks without a window, and sends what lasts as a Slack message ([Alerts](alerts.md)): a camera a frame ahead or behind the others, frames lost or late, good 3D for fewer animals than `--animals` for most of 3 minutes, and `campy-live` stopping while the cameras record. It waits for the feed and ends with the recording.

To start the recording from a script once `campy-live` is ready, give `campy-live --ready-file <path>`: it writes that file as it prints `Waiting for the live feed`. To stop a recording that was started without a console, or detached over SSH, give `campy-acquire` a stop file (`--stopFile <path>`) and create that file: campy stops as at Ctrl-C, and `campy-live` analyses the recording to its last frame, as it does when a recording ends by itself ([Stop Recording](acquire.md#stop-recording)).

`campy-live` ends with the recording, or at Ctrl-C. It writes `campy-live_<date_time>.npy`, with one row per set processed (keypoints, confidences, and the 3D poses and identities with `--calibration`), and a `.json` summary (strict JSON: an infinite or NaN number in it is the text `"Infinity"` or `"NaN"`, as in the [recording's manifests](recordings.md#infinity-and-nan-in-campys-json-files)). It also writes `campy-live-session.json` into the recording's folder: which models it ran (named by the SHA-256 of `best.ckpt`), with which calibration, options and environment ([Recording folders](recordings.md#campy-live-sessionjson)). To go through the results frame by frame, open the recording in LUC3D (below).

`campy-live` runs the models in fp16 (`--precision fp16`, the default on NVIDIA and AMD GPUs). Up to 0.3.4, sleap-nn's centroid peak finder lost about 0.7% of the mice per frame in fp16, wherever the two top pixels of a centroid rounded to the same value. `campy-live` kept such a peak itself from pull request 132; sleap-nn 0.3.5, which `campy-live` needs now, keeps it, as one peak at the middle of its tied pixels, so fp16 finds the mice fp32 finds. `--strict-peaks` is gone (see [Models](models.md)).

## Checking that it keeps up

The summary, and the reports it prints every 10 s, give the sets processed and skipped, the inference time per set and the latency from frames to keypoints and to 3D. At 60 fps a set must take less than 16.7 ms, and at 30 fps less than 33.3 ms.

- **Sets skipped through the whole recording**: the model is too slow for this machine and frame rate. Choose a lighter one ([Models](models.md)).
- **A few skipped in the first fraction of a second**: the GPU was still at its idle clock when the frames came. `campy-live` holds the GPU's clock up from the end of its warm-up (`--hold-gpu-clock`, on by default with NVIDIA and AMD GPUs), for up to 10 minutes while it waits for the feed, so this should no longer happen. If the feed takes longer than that, it says so in one line, and cameras without a trigger can still lose a few sets ([The GPU's clock](#the-first-sets-after-waiting-for-the-feed)).
- **"misaligned" sets**: one camera's frames reached the computer late, or a camera lost a frame (`flirFramesLost` in its `metadata.csv`). After 3 in a row, `campy-live` pairs that camera's frames by host time instead, and says so. See [frame numbers](#live-pose-estimation-livefeed-campy-live), below.
- **One pause of about 0.15 s in the middle of a run, with 7–8 sets skipped after it**: that was Python's full garbage collection going through every object `campy-live` held, until pull request 481; see [below](#a-pause-in-the-middle-of-a-run-pythons-garbage-collection).

For a test without animals or without a trained model, `--model random` runs untrained models of the benchmark's default sizes, and `--model none` only reads the feed.

### A pause in the middle of a run (Python's garbage collection)

Python frees objects that refer to each other with a garbage collector, which every so often goes through all of a program's objects at once. `campy-live` holds about 600,000 of them from start-up (torch, sleap-nn, the models and their engines, numba), and that full collection took longer the more there were. During start-up it grows to 80–90 ms. The next one comes about 40 s after start, during the sets. On the Pro Max Slim it took 141–152 ms, all inside one set's 3D step, and the 7–8 sets that came meanwhile were skipped. Whether a 60-second rig check meets it is close to a coin flip, so about 30 earlier runs of the 3-camera check never did, and 4 of 6 on 17 November did. A recording of hours meets it every so often, on every machine.

Since pull request 481, `campy-live` collects once when the models are warm, before the feed (0.12–0.13 s there, with no frames waiting on it), then freezes everything left (`gc.freeze`). A collection during the sets then goes through only what the run made. Just before the first set it freezes again what was made since, and freezes numba's loops if they finish loading after that. It says so in one line: `Garbage collection: the 592,558 objects from start-up set aside (122 ms)`.

On the Pro Max Slim, 3 emulated cameras at 60 fps tracked in 3D for 60 s, every Python garbage collection logged on the same clock as the sets, all runs `RIG_CLEAN`:

| Runs | First frame tracked | Full collections during the sets | Slowest 3D step | Sets skipped |
|---|---|---|---|---|
| Before (3) | 1 | 0, 1 and 1, of 141 and 143 ms | 2.2, 142 and 145 ms | 0, 7 and 8 |
| Collected and frozen after the feed came (6) | 6–7 | none | 2.0–2.7 ms | 0 |
| Collected and frozen before the feed (this pull request, 6) | 1 | none | 2.0–2.3 ms | 0 in 4 runs, 2 in 2 |

Collecting after the feed came cost the first 5–6 frames: they arrived during the collection. Before the feed, nothing waits on it. The 2 sets skipped in two runs weren't `campy-live`'s: in both, a frame from all three cameras reached the computer 60–80 ms late, and `campy-live` went on with the newest one. Nothing else changes: the frozen objects stay in memory as they would anyway, and are given back to the collector when `campy-live` ends.

### The first sets after waiting for the feed

Until pull request 247, `campy-live` began holding the GPU's clock only when the feed appeared. Cameras without a trigger send their first frame as soon as their feed exists, so a GPU that had gone idle was still at its idle clock for the first sets. It takes 150–350 ms to get up to speed. Now the hold starts at the end of the warm-up, so the GPU is already at speed when the feed comes.

The time that matters is the wait between the warm-up and the feed. On the Pro Max Slim's RTX 2000 Ada, with 1 emulated camera at 60 fps and `campy-acquire` started by hand after `campy-live` was ready (which adds its own 1–2 s), 40 runs in random order before the change gave:

| Wait before starting `campy-acquire` | Runs | Slowest first set | Skipped |
|---|---|---|---|
| None | 4 | 2.6–4.6 ms | 0 |
| 1 s | 4 | 10–13 ms | 0 |
| 2–40 s | 32 | 21–31 ms | 2–8 in every run |

All of these runs were `RIG_CLEAN` but one of the 2–40 s waits and one old-code 20 s run below, each marked for a sighting of load, and both looked like the others. Then, old and new code in random order on the same machine:

| Run | Old code: slowest set in the first second | Old: skipped | New: slowest set in the first second | New: skipped |
|---|---|---|---|---|
| No wait, 1 camera (5 runs each) | 2.6–3.0 ms | 0 | 2.4–3.1 ms | 0 |
| 3, 6 and 20 s wait, 1 camera (15 runs each) | 26–29 ms | 3–7 in every run | 2.4–2.6 ms | 0 |
| 6 s wait, 3 cameras with 3D (3 runs each) | 73–74 ms | 9–12 | 5.7–5.9 ms | 0 |
| Replay, 3 cameras with 3D, no wait (3 runs each) | 6.4–6.5 ms | 0 | 5.6–5.7 ms | 0 |

After the first second, the time per set was the same with both: 2.3 ms per set (p99 2.4) with 1 camera, 5.5 ms with 3. Tracking also starts sooner: the first frame analysed was 2–7 with old code (9–13 in the replays) and is now 1 (1–2 in the replays), because starting the hold no longer happens after the feed has appeared.

- **What a real recording loses.** With old code, at most about 0.35 s of slower sets and up to 12 sets skipped, at the very start, and only with cameras that have no trigger. Keypoints were late or missing for those sets, so `campy-rules` could not act on them. With a trigger, the feed appears well before the first frame: 3 real recordings on the Pro Max Slim (4 cameras, triggered, old code) ran at full speed from their first set, and 5 of them, 18,000 sets each, skipped 0 or 1 in total. Real cameras without a trigger were not tested.
- **The cost.** The hold's roughly 20 W now also runs during the wait. It stops after 10 minutes with no feed, so a `campy-live` left waiting doesn't keep the GPU busy. If the feed comes after that, `campy-live` says so in one line and starts the hold, and the first sets behave as with old code: 2 skipped in the one run tested (a 620 s wait). The power was not measured again.
- **Other computers.** The EVO-X2 doesn't have this problem: 15 runs of each code, with waits of 0, 6 and 20 s, skipped nothing, and its time per set stayed at 3.0 ms. The Precision 7875 has it too, but mildly enough that nothing was skipped; see the table below. The earlier tables here that list a few skips in the first seconds may have the same cause; they weren't run again.
- **The Precision 7875.** Old and new code in random order (31 October), 52 runs, all `RIG_CLEAN`, tracking on the RTX 6000 Ada, with NVENC on the RTX 4000 Ada. No run skipped a set, because even its slow sets mostly fit within a frame. The change removes the slow start here too, and the time per set afterwards stayed at 0.9 ms with 1 camera and 1.6 ms with 3:

  | Run | Old code: slowest set in the first second | New: slowest set in the first second |
  |---|---|---|
  | No wait, 1 camera (5 runs each) | 1.1–3.9 ms | 1.0–1.2 ms |
  | 3, 6 and 20 s wait, 1 camera (15 runs each) | 8.2–9.2 ms | 1.0–1.1 ms, and 3.1 ms in one run |
  | 6 s wait, 3 cameras with 3D (3 runs each) | 16.6–18.5 ms | 1.7–2.6 ms |
  | Replay, 3 cameras with 3D, no wait (3 runs each) | 1.7–1.9 ms | 1.7–2.0 ms |

  The one 3.1 ms run had small bumps scattered through the whole run with the GPU at full clock, so it wasn't the slow start. The first frame analysed was 1 with both in the emulated-camera runs; in the replays it went from 4 to 2.
- **Why it looked like idling.** It showed up as "the first run after the machine sat idle", in rig checks on two days. 3 runs after 30–45 minutes idle, each with one straight after it, were all clean, so idling alone doesn't do it. Those bad runs did wait longer (3–5 s from the warm-up to the feed, against about 2 s). Why the wait was longer that day wasn't found; it no longer matters with the hold running through it.

## Before and after the speed-ups of 22–23 October 2026

The three test machines' rig checks, run at each step with `campy-live`'s defaults and no options: the same scripts, models and 5-mouse clips every time. A set is one frame from each camera.

| Code | What it added |
|---|---|
| 2.1.0rc6 (before) | `campy-live` as it was on the morning of 22 October: sleap-nn's own top-down layer, the networks in plain PyTorch fp16 |
| 2.1.0 | fixed crops and one CUDA graph per set (pull requests 126 and 134), faster upsampling on AMD (138), one block of clock hold on the EVO-X2 (141) |
| pull request 147 | the two networks compiled by default (`--engine auto`: TensorRT on NVIDIA, `torch.compile` on the EVO-X2) |
| now | the crops cut with one gather (pull request 151), and the clock hold's two hiccups fixed (152); dev at acdf7b6, measured on 23 October |

In the tables below:

- **Time per set**: from the upload of the frames to the GPU to the 2D results being back on the CPU (`inference_ms` in `campy-live`'s summary). At 60 fps it has to stay under 16.7 ms, or sets are skipped.
- **Frame to 2D** and **frame to 3D**: from the moment the last camera's frame reached the computer (campy-acquire's arrival stamp, or the replay feeder's) until the set's 2D results, or its 3D poses, were ready. These add noticing the set (up to 0.5 ms), the copy out of shared memory (0.2–0.3 ms), any wait while the GPU was still busy with the set before, and the 3D step.
- **3D step**: the 3D calculation alone, which runs on its own thread while the GPU starts the next set.
- p50 is the median, p99 the time 99% of sets stayed under, max the slowest set of the run. Times in ms.

### Recording 3 emulated cameras while tracking 5 mice in 3D (60 s, 3 × 3,600 frames recorded every time)

The EVO-X2 encodes with VA-API on the same GPU that runs the models, the Precision 7875 with NVENC on its RTX 4000 Ada (the models run on the RTX 6000 Ada), and the Pro Max Slim with Quick Sync.

| Machine | Code | Skipped | Time per set p50 / p90 / p99 / max | Frame to 2D p50 / p99 / max | Frame to 3D p50 / p99 / max | 3D step |
|---|---|---|---|---|---|---|
| EVO-X2 | 2.1.0rc6 | 3 | 15.4 / 16.2 / 17.3 / 64.3 | 16.9 / 21.5 / 65.7 | 18.6 / 23.1 / 68.6 | 1.36 |
| | 2.1.0 | 3 | 10.8 / 10.9 / 11.1 / 61.1 | 11.6 / 12.2 / 71.6 | 12.8 / 13.7 / 74.1 | 1.10 |
| | pull request 147 | 2 | 6.1 / 6.2 / 6.3 / 56.5 | 6.8 / 7.6 / 64.5 | 8.1 / 9.1 / 66.6 | 1.07 |
| | **now** | **0** | **5.6 / 5.7 / 5.8 / 7.6** | **6.3 / 7.0 / 9.1** | **7.5 / 8.4 / 10.9** | 1.06 |
| Pro Max Slim (RTX 2000 Ada) | 2.1.0rc6 | 212 (5.9%) | 16.8 / 17.2 / 17.8 / 20.7 | 26.4 / 34.5 / 36.2 | 27.6 / 35.8 / 37.9 | 0.98 |
| | 2.1.0 | 0 | 12.6 / 12.7 / 12.8 / 13.9 | 13.8 / 14.7 / 21.2 | 14.8 / 15.7 / 23.5 | 0.90 |
| | pull request 147 | 0 | 5.9 / 6.1 / 6.5 / 11.2 | 7.1 / 7.9 / 13.4 | 8.2 / 9.3 / 14.5 | 1.03 |
| | **now** ¹ | **0** | **5.5 / 5.6 / 5.7 / 6.4** | **6.7 / 7.1 / 14.2** | **7.7 / 8.4 / 16.0** | 0.98 |
| Precision 7875 (RTX 6000 Ada) | 2.1.0rc6 | 0 | 10.8 / 12.2 / 14.5 / 18.5 | 11.9 / 15.8 / 33.3 | 13.3 / 17.4 / 37.2 | 1.28 |
| | 2.1.0 | 0 | 2.7 / 2.8 / 4.8 / 5.1 | 3.9 / 6.0 / 20.3 | 5.3 / 7.3 / 23.8 | 1.31 |
| | pull request 147 | 0 | 1.6 / 1.7 / 3.7 / 6.0 | 2.8 / 4.9 / 7.5 | 4.1 / 6.2 / 10.2 | 1.24 |
| | **now** | **0** | **1.6 / 1.7 / 1.8 / 3.0** | **2.7 / 3.4 / 18.3** | **4.1 / 5.3 / 21.6** | 1.28 |

### Replaying the 5-mouse recording, 3 cameras, 3D (EVO-X2 60 s, the Windows machines 30 s)

| Machine | Code | Sets (skipped) | Time per set p50 / p90 / p99 / max | Frame to 2D p50 / p99 / max | Frame to 3D p50 / p99 / max | 3D step |
|---|---|---|---|---|---|---|
| EVO-X2 | 2.1.0rc6 | 3,600 (0) | 15.0 / 15.6 / 16.6 / 24.5 | 15.7 / 18.2 / 29.4 | 16.9 / 19.8 / 30.5 | 1.15 |
| | 2.1.0 | 3,597 (3) | 10.6 / 10.7 / 10.8 / 60.8 | 11.2 / 11.6 / 73.0 | 12.2 / 13.0 / 75.3 | 0.91 |
| | pull request 147 | 3,598 (2) | 5.9 / 6.0 / 6.1 / 53.8 | 6.5 / 7.0 / 57.5 | 7.5 / 8.5 / 59.8 | 0.86 |
| | **now** | **3,600 (0)** | **5.5 / 5.5 / 5.6 / 9.6** | **6.1 / 6.5 / 11.6** | **7.1 / 8.1 / 14.2** | 0.89 |
| Pro Max Slim | 2.1.0rc6 | 1,689 (97, 5.4%) | 16.7 / 17.2 / 17.8 / 19.0 | 27.4 / 35.5 / 37.2 | 28.5 / 36.8 / 39.6 | 1.00 |
| | 2.1.0 | 1,788 (0) | 12.6 / 12.7 / 12.8 / 14.1 | 14.8 / 15.4 / 27.3 | 15.7 / 16.5 / 29.6 | 0.86 |
| | pull request 147 | 1,783 (0) | 5.8 / 5.9 / 6.6 / 6.8 | 8.1 / 8.9 / 12.7 | 9.1 / 10.0 / 15.0 | 0.91 |
| | **now** ¹ | **1,787 (0)** | **5.5 / 5.6 / 5.7 / 6.5** | **7.7 / 8.2 / 24.8** | **8.7 / 9.4 / 27.1** | 0.91 |
| Precision 7875 | 2.1.0rc6 | 1,788 (0) | 10.0 / 11.1 / 12.4 / 16.0 | 11.6 / 14.1 / 19.0 | 12.9 / 15.5 / 21.8 | 1.15 |
| | 2.1.0 | 1,787 (0) | 2.7 / 2.8 / 4.7 / 4.8 | 4.2 / 6.5 / 19.9 | 5.7 / 7.7 / 22.9 | 1.31 |
| | pull request 147 | 1,789 (0) | 1.6 / 1.7 / 5.7 / 5.8 | 3.3 / 7.1 / 9.6 | 4.7 / 8.3 / 11.9 | 1.32 |
| | **now** | **1,788 (0)** | **1.6 / 1.7 / 1.7 / 2.0** | **3.1 / 4.1 / 10.9** | **4.7 / 5.8 / 13.1** | 1.34 |

### Recording 1 emulated camera while tracking (no 3D; EVO-X2 30 s, the Windows machines 20 s)

| Machine | Time per set, 2.1.0rc6, p50 / p99 / max | Time per set, now | Frame to 2D, 2.1.0rc6, p50 / p99 | Frame to 2D, now |
|---|---|---|---|---|
| EVO-X2 | 6.4 / 7.5 / 9.4 | **3.0 / 3.1 / 5.2** | 6.9 / 8.0 | **3.4 / 3.8** |
| Pro Max Slim ¹ | 9.1 / 10.1 / 10.8 | **2.3 / 2.4 / 2.8** | 10.0 / 11.1 | **3.3 / 3.5** |
| Precision 7875 | 9.0 / 12.5 / 21.3 | **0.9 / 1.0 / 1.1** | 9.8 / 13.7 | **1.9 / 2.3** |

### Accuracy (EVO-X2 replay, live against offline SLEAP on the same frames)

| Code | 2D error, median / p90 | 3D error, median / p90 | Same identity | Identity switches |
|---|---|---|---|---|
| 2.1.0rc6 | 3.8 / 9.6 px | 4.3 / 10.6 mm | 99.93% | 2 |
| 2.1.0 | 3.8 / 9.3 px | 4.2 / 10.6 mm | 99.93% | 2 |
| pull request 147 | 3.8 / 9.3 px | 4.2 / 10.6 mm | 99.93% | 2 |
| now | 3.8 / 9.3 px | 4.2 / 10.6 mm | 99.93% | 2 |

- **A set takes 2.7 times less time on the EVO-X2, 3 times less on the Pro Max Slim and 6 times less on the RTX 6000 Ada**, with the same tracking accuracy.
- **The Pro Max Slim now keeps up with 5 mice at 60 fps.** Before, each set took just over the 16.7 ms between frames, so the next frame waited and about 1 set in 18 was skipped, and each 3D pose came 28 ms after its frames. Now nothing is skipped and 3D comes 7.7–8.7 ms after.
- **The slow outliers are gone.** On the EVO-X2 the first set of every run used to take 54–64 ms and the frame after it was skipped; now the slowest set is 7.6–9.6 ms and nothing is skipped. On the RTX 6000 Ada, p99 went from 3.7–5.7 to 1.7–1.8 ms.
- **The machines are busy about a third of the time or less.** While recording 3 cameras, the GPU work and the copy out of shared memory take about 6 ms of each 16.7 ms on the EVO-X2 and the Pro Max Slim, and about 2 ms on the RTX 6000 Ada.
- **On the Windows machines one or two sets per run still take 13–27 ms from frame to 3D** (the "max" column), while their time per set stayed normal: the delay is outside the GPU work, and not measured yet.

Notes on the measurements:

- Every run was `RIG_CLEAN` except ¹. The Pro Max Slim's "now" runs were marked `RIG_CONTAMINATED` by one sighting, in the job's first second, before its first check started: 164 MB/s of disk from another test that had just ended. A first attempt shortly before, during which Windows Update and the app-store service were busy (up to 3.6 cores), gave the same times (5.5 / 5.7 ms per set while recording), and so did that PR's own clean runs (5.49 / 5.63 ms). The Pro Max Slim's own rig checks after its update to dev df15047 (pull request 158; 23 October, campy installed from the rig's checkout) were all `RIG_CLEAN` and gave the same times: 5.5 / 5.7 ms per set recording 3 cameras (frame to 3D 7.7 / 8.4 ms), 5.5 / 5.7 ms replaying (8.7 / 9.4 ms), and 2.3 / 2.4 ms with 1 camera, with nothing skipped or misaligned and every camera keeping all its frames. They tracked about a second fewer sets than the frames recorded, though: 1,132 sets for 1,200 frames in smoke1, 3,536 for 3,600 in smoke3 and 1,732 in replay3, against 1,193, 3,593 and 1,783 on the previous build. `campy-live` began at frame 65–69 instead of 6–18. Since pull request 163 it wrote `campy-live-session.json` after finding the feed and before its first set, and asking git, `nvidia-smi` and PowerShell about the computer took about a second on this PC. With pull request 183's `campy-live` (a copy next to the installed campy, all `RIG_CLEAN`), the same checks tracked 1,195, 3,595 and 1,792 sets, from frame 6–9, with the same times per set. Those first 5–8 frames came before its first set because the emulated cameras and the replay send frames as soon as their feed appears; cameras on campy's trigger make their feed seconds before their first frame.
- The Windows machines' 2.1.0rc6 replays are the reruns made after the replay feeder was changed to stamp its frames with campy's own host clock. The first runs' frame-to-pose times (41–57 ms) compared two different clocks and mean nothing; their time per set was the same.
- The "now" runs used a copy of dev's code next to each rig's installed campy; the earlier rows are the rigs' own checks after each update.
- All three rigs' own checkouts were then updated to dev 7d78800, which has pull request 183 (23 October, campy installed from each rig's checkout). Their rig checks were all `RIG_CLEAN`, and none skipped a set or misaligned one. Every check tracked the whole run again, with the same times per set as before:

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.0 / 3.1 | 3,600 / 5.6 / 5.8 / 7.5 / 8.5 | 3,600 / 5.5 / 5.6 / 7.1 / 8.1 |
  | Pro Max Slim | 1,195 / 2.3 / 2.5 | 3,597 / 5.5 / 5.7 / 7.7 / 8.4 | 1,792 / 5.5 / 5.7 / 8.7 / 9.5 |
  | Precision 7875 | 1,200 / 0.9 / 1.0 | 3,600 / 1.6 / 1.8 / 4.1 / 5.2 | 1,797 / 1.6 / 1.7 / 4.7 / 5.8 |

  The runs were 20 s (1,200 frames) on the Windows machines and 30 s on the EVO-X2 with 1 camera, 60 s (3,600 frames) with 3 cameras, and 30 s (Windows) or 60 s (EVO-X2) replaying. At dev df15047, before pull request 183, the Windows machines had tracked about a second less of each run: 1,121–1,132 sets with 1 camera, 3,500–3,536 with 3 and 1,723–1,732 replaying. The EVO-X2 never had that late start: it is a Linux machine with an AMD GPU, so nothing asks PowerShell or `nvidia-smi`, and its rig checks at df15047 had already tracked every set. The replay's accuracy was unchanged: 2D median 3.8 px, 99.93% same identity, 2 switches.
- The same evening (23 October) all three rigs' checkouts moved on to dev cba7620, version 2.2.0rc1 (pull request 186; its only change to the code since 7d78800 is the version number). Both environments on each rig report campy 2.2.0rc1. The rig checks were all `RIG_CLEAN` and gave the same results as at 7d78800, with nothing skipped or misaligned and every camera keeping all its frames. Each run's log of sets shows where `campy-live` began: at frame 1 on the EVO-X2 and the Precision 7875 (frame 3 when replaying on the Precision), and at frames 3, 4 and 10 on the Pro Max Slim. At df15047 the Windows machines had begun at frames 65–69.

  | Machine | 1 camera, sets / first frame / time per set p50 / p99 | 3 cameras, sets / first frame / time per set / frame to 3D p50 / p99 | Replay, sets / first frame / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 1 / 3.0 / 3.1 | 3,600 / 1 / 5.6 / 5.8 / 7.6 / 8.5 | 3,600 / 1 / 5.5 / 5.6 / 7.1 / 8.0 |
  | Pro Max Slim | 1,198 / 3 / 2.3 / 2.5 | 3,597 / 4 / 5.5 / 6.0 / 7.8 / 8.7 | 1,791 / 10 / 5.5 / 6.2 / 8.7 / 9.8 |
  | Precision 7875 | 1,200 / 1 / 0.9 / 1.0 | 3,600 / 1 / 1.6 / 1.7 / 4.1 / 5.2 | 1,798 / 3 / 1.6 / 1.7 / 4.7 / 5.8 |

  The replay's accuracy on the EVO-X2 was unchanged too: 2D median 3.8 px, 3D median 4.2 mm, 99.93% same identity, 2 switches.
- Later that evening the three rigs moved to the `v2.2.0rc1` pre-release itself (d094e43). It adds pull requests 187 (`campy-session` also starts `campy-watch`) and 189 (fixes from unplugging a camera and the trigger mid-recording), neither of which changes tracking. Both environments on each rig report campy 2.2.0rc1. The rig checks were all `RIG_CLEAN`, with nothing skipped or misaligned and every camera keeping all its frames, and their times matched the table above to within 0.1 ms:

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.0 / 3.1 | 3,600 / 5.6 / 5.8 / 7.6 / 8.4 | 3,600 / 5.5 / 5.6 / 7.1 / 8.0 |
  | Pro Max Slim | 1,197 / 2.3 / 2.5 | 3,597 / 5.5 / 5.7 / 7.8 / 8.6 | 1,792 / 5.5 / 5.7 / 8.7 / 9.5 |
  | Precision 7875 | 1,200 / 0.9 / 1.0 | 3,600 / 1.6 / 1.7 / 4.1 / 5.3 | 1,797 / 1.6 / 1.7 / 4.6 / 5.7 |

  The replay's accuracy on the EVO-X2 was again 2D median 3.8 px and 3D median 4.2 mm, with 2 identity switches.
- On 24 October the three rigs moved on to dev 54e981a (pull request 200). It adds pull requests 190–200: strict-JSON manifests (192, 194), a faster first video in `campy-infer` (193), the Jetson scripts (198), and benchmark and docs changes. None of them changes tracking, and the version is still 2.2.0rc1 in both environments on each rig. The rig checks were all `RIG_CLEAN`, with nothing skipped or misaligned and every camera keeping all its frames. Their times matched the v2.2.0rc1 table to within 0.1 ms at the median and 0.4 ms at the 99th percentile, and every `.json` file they wrote (`campy-live`'s summaries and `campy-live-session.json`) is strict JSON:

  | Machine | 1 camera, sets / first frame / time per set p50 / p99 | 3 cameras, sets / first frame / time per set / frame to 3D p50 / p99 | Replay, sets / first frame / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 1 / 3.0 / 3.1 | 3,600 / 1 / 5.6 / 5.8 / 7.5 / 8.5 | 3,600 / 1 / 5.5 / 5.6 / 7.0 / 7.9 |
  | Pro Max Slim | 1,195 / 6 / 2.3 / 2.5 | 3,597 / 4 / 5.5 / 5.7 / 7.7 / 8.6 | 1,792 / 9 / 5.5 / 5.8 / 8.8 / 9.9 |
  | Precision 7875 | 1,200 / 1 / 0.9 / 1.0 | 3,600 / 1 / 1.6 / 1.7 / 4.1 / 5.2 | 1,797 / 4 / 1.6 / 1.7 / 4.7 / 5.8 |

  The replay's accuracy on the EVO-X2 was unchanged: 2D median 3.8 px, 3D median 4.2 mm, 2 switches.
- On 26 October the three rigs moved to the `v2.2.0` release (12ba9ad). It adds pull requests 197 (memory fences in the live feed for ARM processors) and 201–205 (docs, and the version). Both environments on each rig report campy 2.2.0. The rig checks were all `RIG_CLEAN` and matched the table above to within 0.1 ms, with nothing skipped or misaligned and every camera keeping all its frames. The Pro Max Slim's replay was run twice: the first run had the same times, but was marked `RIG_CONTAMINATED` because the computer's security software read 482 MB/s of disk during it. These checks still use 3 emulated cameras, on all three machines.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.0 / 3.1 | 3,600 / 5.6 / 5.8 / 7.5 / 8.4 | 3,600 / 5.5 / 5.6 / 7.0 / 7.9 |
  | Pro Max Slim | 1,198 / 2.3 / 2.5 | 3,598 / 5.5 / 5.7 / 7.8 / 8.6 | 1,790 / 5.5 / 5.7 / 8.7 / 9.5 |
  | Precision 7875 | 1,200 / 0.9 / 1.1 | 3,600 / 1.6 / 1.7 / 4.1 / 5.2 | 1,797 / 1.6 / 1.7 / 4.7 / 5.6 |

  The replay's accuracy on the EVO-X2 was again 2D median 3.8 px, 3D median 4.2 mm, 2 switches.
- Later on 26 October the EVO-X2 alone moved on to dev 78c252a. It adds pull requests 207 (the USB 2 alert and the launch check's USB check on Windows) and 208 (alerts for the AMD GPU's firmware stalls, hung jobs and resets, from the kernel log: [Alerts](alerts.md#the-gpus-kernel-log-amd-on-linux)). Neither changes tracking, and the version is still 2.2.0 in both environments. The Windows rigs were not updated. The rig checks were all `RIG_CLEAN`, with nothing skipped or misaligned, every camera keeping all its frames and `campy-live` starting at frame 1, and they matched the v2.2.0 row above to within 0.1 ms:
  - 1 camera: 1,800 sets, 3.0 / 3.1 ms per set
  - 3 cameras: 3,600 sets, 5.6 / 5.8 ms per set, frame to 3D 7.6 / 8.5 ms
  - replay: 3,600 sets, 5.5 / 5.6 ms per set, frame to 3D 7.0 / 8.0 ms, with 2D median 3.8 px, 3D median 4.2 mm and 2 switches

  In both recordings, `campy-acquire` read the kernel log through journalctl, without sudo, and found no GPU error.
- On 27 October the three rigs moved to dev `7f6983b`. It adds pull requests 207 (Windows: an alert when a USB 3 camera comes back on a USB 2 link), 208 (the EVO-X2's GPU kernel-log alert) and 212 (Windows: `campy-live` keeps off its GPU's interrupt CPU), plus docs. Both environments on each rig report campy 2.2.0 (the version number didn't change). All nine rig checks were `RIG_CLEAN`, with nothing skipped or misaligned, and matched the v2.2.0 table above: to within 0.1 ms on the EVO-X2 and the Precision 7875, and within 0.3 ms on the Pro Max Slim (its 1-camera p99 2.8 against 2.5 ms; the rest within 0.2). On the Windows rigs `campy-live` now names its GPU's interrupt CPU when it starts and leaves it out: CPU 0 for the Precision's RTX 6000 Ada (it runs on CPUs 1–47), CPU 1 for the Pro Max Slim's RTX 2000 Ada (it runs on the performance cores but CPU 1). spock's campy copy, which `campy-infer` uses, moved to the same commit.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.0 / 3.1 | 3,600 / 5.6 / 5.8 / 7.6 / 8.4 | 3,600 / 5.5 / 5.6 / 7.1 / 8.1 |
  | Pro Max Slim | 1,198 / 2.3 / 2.8 | 3,598 / 5.5 / 5.7 / 7.8 / 8.6 | 1,791 / 5.5 / 5.8 / 8.8 / 9.7 |
  | Precision 7875 | 1,200 / 0.9 / 1.2 | 3,600 / 1.6 / 1.8 / 4.1 / 5.3 | 1,797 / 1.6 / 1.7 / 4.6 / 5.6 |

  The replay's accuracy on the EVO-X2 was again 2D median 3.8 px, 3D median 4.2 mm, identity 0.9993, 2 switches.
- Later on 27 October the three rigs moved to dev `4cb0e3a`. It adds pull request 209 (an optional automatic restart of a camera's ffmpeg that stops mid-recording, `restartFfmpeg`, off by default: [Alerts](alerts.md#restarting-a-stopped-ffmpeg-restartffmpeg)), plus docs. Nothing in it changes live tracking. Both environments on each rig report campy 2.2.0. After the rig checks, `restartFfmpeg: True` went into each rig's profile, so their recordings now restart a camera's ffmpeg that stops (`campy-config show` names the profile as its source on each).

  All nine rig checks were `RIG_CLEAN`, with nothing skipped or misaligned, and every camera kept all its frames. They matched the 7f6983b table above, to within 0.1 ms, but for two runs:

  - The Pro Max Slim's 1-camera p99 was 2.5 ms, back to v2.2.0's, against 2.8 ms.
  - The Precision 7875's first 1-camera run had one slow stretch (p99 4.7 ms, p50 0.9). Its rerun a few minutes later gave p99 1.1 ms, which is the number below.

  spock's campy copy, which `campy-infer` uses, moved to the same commit.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.0 / 3.1 | 3,600 / 5.6 / 5.8 / 7.6 / 8.5 | 3,600 / 5.5 / 5.6 / 7.1 / 8.1 |
  | Pro Max Slim | 1,198 / 2.3 / 2.5 | 3,595 / 5.5 / 5.7 / 7.8 / 8.5 | 1,791 / 5.5 / 5.7 / 8.7 / 9.5 |
  | Precision 7875 | 1,200 / 0.9 / 1.1 | 3,600 / 1.6 / 1.7 / 4.1 / 5.3 | 1,797 / 1.6 / 1.7 / 4.6 / 5.7 |

  The replay's accuracy on the EVO-X2 was again 2D median 3.8 px, 3D median 4.2 mm, identity 0.9993, 2 switches.

- On 30 October, before the 2.3.0 release, the three rigs ran their checks again at dev `dcb349d`. It has all of 2.3.0's code, including pull requests 217 (the encoder retry), 222 (the cage) and 224 (the trigger-pause warning). These checks use no drawn cage, so the cage itself isn't tested here. Both environments on each rig report campy 2.2.0, the version before the release's own number.

  In the runs below, every rig lock verdict was `RIG_CLEAN`, nothing was skipped or misaligned, and every camera kept all its frames. They matched the 4cb0e3a table above to within 0.3 ms, but for the Pro Max Slim's 1-camera p99 of 2.9 ms against 2.5. Three first tries were rerun:

  - The Pro Max Slim's first 1-camera run skipped 3 sets near its start (worst set 38.3 ms). The rerun skipped none, and it's the number below. Its first run of the day had also skipped sets at start-up on 29 October (7 sets, and 9 in the 3-camera run after it), so this isn't a one-off. The cause isn't known yet.
  - The Precision 7875's 1-camera and 3-camera runs were marked `RIG_CONTAMINATED` by antivirus load. Neither skipped a set, though the 1-camera run's p99 rose to 3.7 ms. The reruns were clean.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.0 / 3.1 | 3,600 / 5.6 / 5.8 / 7.6 / 8.5 | 3,600 / 5.5 / 5.6 / 7.1 / 8.0 |
  | Pro Max Slim | 1,195 / 2.3 / 2.9 | 3,597 / 5.5 / 5.7 / 7.8 / 8.6 | 1,792 / 5.5 / 5.7 / 8.8 / 9.8 |
  | Precision 7875 | 1,200 / 0.9 / 1.1 | 3,600 / 1.6 / 1.7 / 4.0 / 5.2 | 1,797 / 1.6 / 1.7 / 4.6 / 5.8 |

  The replay's accuracy on the EVO-X2 was again 2D median 3.8 px, 3D median 4.2 mm, identity 0.9993, 2 switches.

- On 4 November, right after the 2.4.0 release, the three rigs ran their checks on campy 2.4.0 (`95291b0`). Both environments on each rig report 2.4.0, and each rig's lock is 2.4.0's (`rig.py install --check`). The release adds pull request 247: `campy-live` holds the GPU's clock from the end of its warm-up, not from when the feed appears.

  Nothing was skipped or misaligned in any run, and every camera kept all its frames. The times matched the dcb349d table above to within 0.3 ms. Tracking now starts at the first frame: every run's first set is frame 1, but for the Pro Max Slim's replay, which starts at frame 2. On dcb349d the replays started at frame 4 on the Precision 7875 and frame 9 on the Pro Max Slim. That's why their replays now track 1,800 and 1,799 sets, against 1,797 and 1,792.

  Antivirus scanning marked several Windows runs `RIG_CONTAMINATED`. Every check was rerun until clean or until three tries had been made, and the clean run is the one in the table:

  - **Precision 7875:** the first 1-camera run was flagged and its rerun was clean.
  - **Pro Max Slim:** the security scanner read the disk at 50–90 MB/s during all three first runs. The reruns of the replay and of the 3-camera run were clean. The 1-camera run was flagged on all three tries, by one to six sightings of the scanner. Its second and third tries gave the same numbers (p99 2.5 ms), and those are the ones below.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.0 / 3.1 | 3,600 / 5.6 / 5.8 / 7.5 / 8.5 | 3,600 / 5.5 / 5.6 / 7.1 / 8.0 |
  | Pro Max Slim | 1,200 / 2.3 / 2.5 | 3,600 / 5.5 / 6.0 / 7.8 / 8.7 | 1,799 / 5.5 / 6.0 / 8.8 / 9.8 |
  | Precision 7875 | 1,200 / 0.9 / 1.0 | 3,600 / 1.6 / 1.7 / 4.1 / 5.3 | 1,800 / 1.6 / 1.7 / 4.6 / 5.7 |

  The replay's accuracy on the EVO-X2 was again 2D median 3.8 px, 3D median 4.2 mm, identity 0.9993, 2 switches.

  The Pro Max Slim's third 3-camera try printed one line once: "Could not move campy-acquire onto CPUs 2-9,14-21 (--campy-cpus): ... [WinError 87] The parameter is incorrect." That run kept every set and was `RIG_CLEAN`, its times matched the others, and the other five 3-camera runs didn't print it.

  The Windows 11 VM had no `campy-live` then, because campy had no device for its Intel Arc Pro B50 (it has since pull request 326: [On an Intel GPU](#on-an-intel-gpu---device-xpu)). So it ran a recording check instead: `campy-acquire` recorded 1 and then 3 emulated cameras playing the same clips at 60 fps, for 20 s and 60 s, with Quick Sync H.265 on the B50. Each camera saved all its frames (1,200, then 3 × 3,600), with none dropped (`framesDropped` 0). The 3-camera run was `RIG_CLEAN`. The 1-camera run was flagged by one sighting of the security scanner.

- On 5 November (12:26–12:53 AM) the Dell Pro Tower Plus, which records experiments every day, ran the same rig check on campy 2.4.0 (`95291b0`, both environments 2.4.0) for the first time. It ran under the experiment-machine rules (pull request 272): each check started only because it was night, nobody had used the machine for 15 minutes or more, no camera or campy was in use and tests weren't paused, and each was shown on the screen's banner with a Stop button. Its one NVIDIA GPU, the RTX A2000, ran the models, and the emulated cameras recorded H.265 with Quick Sync on the processor's integrated GPU, as on the Pro Max Slim. That needs an ffmpeg with Quick Sync (a BtbN 8.1 build, `ffmpegPath`): the recording environment's own ffmpeg has none, and on the first try `campy-acquire` stopped each camera after about 3 s. No real camera was opened.

  Nothing was skipped or misaligned, and every camera kept all its frames. Every set was tracked from frame 1 (the replay from frame 2, as on the Pro Max Slim). The runs below are the rerun, all `RIG_CLEAN`. The run before it gave the same times to within 0.1 ms but was marked `RIG_CONTAMINATED`: the security scanner read 55–61 MB/s while `campy-live` loaded the models, starting 7 s into each check.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | Pro Tower Plus (RTX A2000) | 1,200 / 2.7 / 2.8 | 3,600 / 6.7 / 7.0 / 9.2 / 10.5 | 1,799 / 6.8 / 7.1 / 10.9 / 12.6 |

  The 70 W card is the slowest of the four, as in the 8-camera measurement below: 3 cameras take 6.7 ms per set at a GPU clock of about 1,700 MHz (its power limit held it down at times), against 5.5–5.6 ms on the Pro Max Slim and the EVO-X2 and 1.6 ms on the Precision 7875. That still leaves 10 ms of the 16.7 ms between frames at 60 fps.

- On 5 November (10:28–10:37 PM), right after the 2.5.0 release, the three rigs ran their checks on campy 2.5.0 (`9345fc9`). Both environments on each rig report 2.5.0, and each rig's lock is the release's (`rig.py install --check`: nothing to install). The release changes nothing in `campy-live`'s timing; its new console status line (pull request 281) shows only on a console, so these checks' logs still have the per-camera lines.

  Nothing was skipped or misaligned in any run, and every camera kept all its frames. The times matched 2.4.0's to within 0.2 ms. Antivirus scanning again marked several Windows runs `RIG_CONTAMINATED`. As for 2.4.0, each was rerun until clean or until three tries had been made, and the clean run is the one in the table:

  - **Pro Max Slim:** all three first runs were flagged. The 3-camera and replay reruns were clean. The 1-camera run was clean on its third rerun. Its flagged first run had a p99 of 7.8 ms, all of it in its second half, while the scanner was being seen; the clean run's was 2.4 ms.
  - **Precision 7875:** the 1-camera and 3-camera runs were flagged, and their reruns were clean. The first clean 1-camera run had a slow tail, p99 2.7 ms (3.6 ms from frame to result), with nothing skipped; two more clean runs right after gave 1.0 ms, as on 2.4.0, so that tail was a one-off.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.0 / 3.2 | 3,600 / 5.6 / 5.8 / 7.6 / 8.5 | 3,600 / 5.5 / 5.7 / 7.1 / 8.1 |
  | Pro Max Slim | 1,200 / 2.3 / 2.4 | 3,600 / 5.5 / 5.7 / 7.8 / 8.7 | 1,800 / 5.5 / 5.7 / 8.8 / 9.7 |
  | Precision 7875 | 1,200 / 0.9 / 1.0 | 3,600 / 1.6 / 1.8 / 4.1 / 5.4 | 1,798 / 1.6 / 1.7 / 4.7 / 5.7 |

  In the first round, every 1-camera and 3-camera run was tracked from frame 1. The replays started at frame 1 on the EVO-X2, 2 on the Pro Max Slim and 3 on the Precision 7875 (frame 1 on 2.4.0); the Pro Max Slim's clean replay rerun kept all 1,800 sets. The Windows 11 VM's recording check kept every frame again (1,200, then 3 × 3,600); its 3-camera run was `RIG_CLEAN`, its 1-camera run flagged by one sighting of the security scanner.

  The Dell Pro Tower Plus ran the same checks at 10:39–10:44 PM, under the experiment-machine rules (inside its test hours, nobody had used it for over 40 minutes, the banner showing each run with a Stop button). Again nothing was skipped or misaligned, every camera kept all its frames, and every set was tracked from frame 1 (the replay from frame 2, as on 2.4.0). Its 1-camera run was flagged by two sightings of the security scanner and its rerun was clean; the times matched 2.4.0's to within 0.4 ms:

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | Pro Tower Plus (RTX A2000) | 1,200 / 2.7 / 2.8 | 3,600 / 6.7 / 7.0 / 9.2 / 10.5 | 1,799 / 6.8 / 7.0 / 10.5 / 12.2 |

- On 6 November, right after the 2.5.1 release, the three rigs ran their checks on campy 2.5.1 (`6e87c28`) at 5:37–5:41 PM. Both environments on each rig report 2.5.1, and each rig's lock is the release's (`rig.py install --check`: nothing to install). For `campy-live` the release brings one change, pull request 313: a camera whose frames arrive all at once after a stall is not paired by those frames' arrival times. These checks have no such stall, so they test that nothing else moved.

  Nothing was skipped or misaligned in any run, and every camera kept all its frames. The times matched 2.5.0's to within 0.1 ms. The EVO-X2's and the Precision 7875's runs were all `RIG_CLEAN` the first time. On the Pro Max Slim the security scanner marked all three `RIG_CONTAMINATED`, with the same times as the clean runs; all three reruns that evening (9:48–9:51 PM) were clean, and those are in the table. Only maximums moved: the Precision 7875's replay had one set of 21.5 ms (8.7 ms on 2.5.0) and the Pro Max Slim's replay rerun one of 24.6 ms, with their p99 unchanged.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.0 / 3.1 | 3,600 / 5.6 / 5.9 / 7.6 / 8.5 | 3,600 / 5.5 / 5.6 / 7.1 / 8.0 |
  | Pro Max Slim | 1,200 / 2.3 / 2.4 | 3,600 / 5.5 / 5.7 / 7.8 / 8.7 | 1,800 / 5.5 / 5.6 / 8.7 / 9.8 |
  | Precision 7875 | 1,200 / 0.9 / 1.0 | 3,600 / 1.6 / 1.7 / 4.1 / 5.3 | 1,800 / 1.6 / 1.7 / 4.7 / 5.9 |

  Every run was tracked from frame 1, but for the Pro Max Slim's first replay (frame 2, as before; its rerun kept all 1,800 sets). The EVO-X2's replay agreed with the offline tracking as on 2.5.0: a median of 3.8 px in 2D and 4.2 mm in 3D, and 2 identity switches. The Windows 11 VM's recording check kept every frame (1,200, then 3 × 3,600), and both its runs were `RIG_CLEAN`.

  The Dell Pro Tower Plus updated and ran the same checks at 10:00–10:04 PM, as its test hours opened, under the experiment-machine rules (nobody had used it for 20 hours, the banner showing each run with a Stop button). All three runs were `RIG_CLEAN` the first time, nothing was skipped or misaligned, every camera kept all its frames, and every set was tracked from frame 1. The times matched 2.5.0's to within 0.1 ms, but for the replay's frame to 3D, 0.7 ms slower at the median (10.5 ms on 2.5.0, 10.9 on 2.4.0), with the time per set unchanged; the card's clock ran about 1,700 MHz, at its power limit, as before:

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | Pro Tower Plus (RTX A2000) | 1,200 / 2.7 / 2.8 | 3,600 / 6.8 / 7.0 / 9.3 / 10.6 | 1,800 / 6.7 / 7.1 / 11.2 / 12.8 |

- On 7 November, right after pull request 318 (campy needs sleap-nn 0.3.5) was merged, the three rigs moved to dev `c09dcc8` at 12:47 AM and ran their checks. On each, `campy-live`'s environment went from sleap-nn 0.3.3 to 0.3.5 with torch, torchvision, Triton, TensorRT, ONNX, the NVIDIA libraries, NumPy and OpenCV held at their installed versions (checked after the install: unchanged). The upgrade added `av`, `scikit-learn` and a few small packages, and on the EVO-X2 `sleap-io` 0.9.5 (the Windows rigs already had 0.9.3). Both environments on each rig run campy from the checkout, and each rig's lock needed nothing new. The move also brings pull request 315 (recording-quality scoring in one pass, the Basler grab wait, FLIR Bayer patterns). The Dell Pro Tower Plus and the Windows 11 VM followed later that night: by 2:13 AM both were on `c09dcc8`, the Pro Tower Plus with sleap-nn 0.3.5 in its `campy-live` environment (the VM has none). A machine that moves past pull request 318 needs sleap-nn 0.3.5 in its `campy-live` environment first (the recording panel says so before a recording starts).

  Nothing was skipped or misaligned in any run, and every camera kept all its frames. Each set took up to 0.1 ms longer than on 2.5.1 at the median (up to 0.2 ms at p99 on the EVO-X2), as measured before the merge: sleap-nn 0.3.5's flat-top peak rule takes a few more GPU steps ([Models](models.md#running-the-models-faster-compiled-engines-on-by-default-in-campy-live)). The EVO-X2's replay agreed with the offline tracking as before: a median of 3.8 px in 2D and 4.2 mm in 3D, and 2 identity switches. Every run was tracked from frame 1, but for the Pro Max Slim's replay (frame 2, as on earlier first runs).

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.1 / 3.2 | 3,600 / 5.7 / 6.0 / 7.8 / 8.7 | 3,600 / 5.6 / 5.8 / 7.3 / 8.3 |
  | Pro Max Slim | 1,200 / 2.3 / 2.5 | 3,600 / 5.6 / 5.8 / 7.8 / 8.8 | 1,799 / 5.6 / 5.8 / 8.8 / 10.1 |
  | Precision 7875 | 1,200 / 0.9 / 1.1 | 3,600 / 1.7 / 1.8 / 4.2 / 5.4 | 1,800 / 1.7 / 1.8 / 4.7 / 5.7 |

  The Precision 7875's 3-camera run was `RIG_CONTAMINATED` the first time (one burst of other CPU use, same times) and clean on the rerun, which the table uses; its other runs and all the EVO-X2's were clean the first time. On the Pro Max Slim the first two rounds (12:48 and 1:00 AM) ran with an inference p99 about 1.4 ms higher than 2.5.1's (7.0–7.1 ms with 3 cameras, the median unchanged). To find out why, at 1:05–1:14 AM it ran the replay with three versions of the peak code (dev's, the first version of the flat-top rule, and campy's old rule) and then, alternating, 2.5.1 with sleap-nn 0.3.3 from a side folder against dev with 0.3.5. All three peak codes had the same high p99 at 1:05–1:09; by 1:12–1:14 it was gone, and 2.5.1 gave 5.5 / 5.7 ms against dev's 5.6 / 5.8. So it was something else running on the machine at the time, not the update. A third round of checks at 1:16–1:19 AM was clean, and the table uses it.

- Later on 7 November, after pull request 320 (one campy-live-view window for every camera, no window per camera) was merged, all four rigs and the Windows 11 VM moved to dev `3b0d70f` at 2:16–2:19 AM, each idle at the time. Pull request 320 makes OpenCV one of campy's own requirements, because campy-acquire now shows its cameras in campy-live-view, which draws with it. So each recording environment got `opencv-python-headless` 5.0.0.93, the same OpenCV the `campy-live` environments have. The install was set to refuse if it would change any package already there, and nothing else changed. The `campy-live` environments keep their `opencv-python`, and each rig's lock needed nothing new.

  Each machine then ran a window check under its lock: `campy-acquire` by itself, 3 emulated cameras for 12 s at `displayFrameRate: 5`, with `liveFeed` left off. On every machine, campy-acquire turned the live feed on for all 3 cameras and opened one campy-live-view in Qt's window, on Qt's off-screen platform because SSH has no desktop. The view showed all 3 cameras at 1280x1024, and every camera kept all 720 of its frames. Every window check was `RIG_CLEAN`. The install step on the Dell Pro Tower Plus and on the VM was `RIG_CONTAMINATED` once each, by the endpoint security software scanning the new files. The `campy-live` checks were not rerun: pull request 320 doesn't change `campy-live`, and those checks run with `displayFrameRate: 0`.

  The Pro Tower Plus's daily config then went from `view: false`, `displayFrameRate: 10` to `view: true`, `displayFrameRate: 0`. With `view: false`, its panel would have opened no window at all, where it used to open a preview window for each of its 8 cameras. A test recording from the panel's desktop icon followed at 2:28 AM, over Remote Desktop: 8 real cameras at 60 fps on the trigger for 1 min 19 s. One campy-live-view window opened with all 8 cameras in a grid, each showing 60.0 fps, and no per-camera windows. Every camera saved all 4,218 of its frames, with none dropped or lost. `campy-align` put all 8 on the trigger's timeline, from trigger 1, with no trigger pulse missing a frame. The window closed by itself when the recording ended.

- On the evening of 7 November, after pull request 325 (the clock hold never spins fewer blocks while the frames come) was merged, the three rigs and the Windows 11 VM moved to dev `0466082` at 4:52–4:53 PM. Since 2.6.0 only `campy-live`'s clock hold had changed, with no new requirements, so each checkout was fast-forwarded and nothing was reinstalled. At 6:23–6:27 PM each machine ran its rig check under its lock, the same scripts as before: 1 emulated camera, 3 emulated cameras with 3D, and the 3-camera replay of 5 mice. Every run was `RIG_CLEAN` the first time. Nothing was skipped or misaligned, and every camera kept all its frames. Every set was tracked from frame 1, but for the replay on the two Windows rigs (frame 2, as on every earlier replay there). Times in ms, as on `c09dcc8` to within 0.1 ms but for the Pro Max Slim's 3-camera frame to 3D p99 (9.0 against 8.8):

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.1 / 3.2 | 3,600 / 5.7 / 6.0 / 7.8 / 8.8 | 3,600 / 5.6 / 5.8 / 7.3 / 8.2 |
  | Pro Max Slim | 1,200 / 2.3 / 2.4 | 3,600 / 5.6 / 5.8 / 7.8 / 9.0 | 1,799 / 5.6 / 5.7 / 8.8 / 10.0 |
  | Precision 7875 | 1,200 / 0.9 / 1.1 | 3,600 / 1.7 / 1.8 / 4.2 / 5.4 | 1,799 / 1.7 / 1.8 / 4.6 / 5.6 |

  Each NVIDIA card spun 1 block the whole time and held its clock (2,745–2,760 MHz on the RTX 6000 Ada, 2,505–2,520 on the RTX 2000 Ada); these runs last 20–60 s, so the old try at no block, 10 s in, could have come up only on a first run after a restart. The EVO-X2's replay agreed with the offline tracking as before: a median of 3.8 px in 2D and 4.2 mm in 3D, and 2 identity switches. The slowest replay set on the Precision 7875 took 17.1 ms frame to 3D (one set, in the first 10 s). The VM's recording checks kept every frame (1,200, then 3 × 3,600), both `RIG_CLEAN`.

  The Dell Pro Tower Plus updated and ran the same checks at 8:00–8:03 PM, as its test hours opened, under the experiment-machine rules (nobody had used it for 8 hours, the banner showing each run with a Stop button). The update and the replay were `RIG_CLEAN`; the 1- and 3-camera checks each saw the endpoint security software using about 2 CPU cores as they started, so they ran again at 8:05–8:07 PM, `RIG_CLEAN`, which the table uses (the first runs' times were the same within 0.1 ms). Nothing was skipped or misaligned, every camera kept all its frames, and every set was tracked from frame 1 (frame 2 for the replay, as before). The times match `c09dcc8`'s to within 0.1 ms but for the 3-camera frame to 3D p99 (10.6 against 10.4); the card's clock ran about 1,730 MHz with 3 cameras, held down by its power limit, as before.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | Pro Tower Plus (RTX A2000) | 1,200 / 2.7 / 2.9 | 3,600 / 6.9 / 7.2 / 9.3 / 10.6 | 1,799 / 6.9 / 7.2 / 11.4 / 12.9 |

- Late on 7 November, after pull request 324 (picking the live models on the panel) was merged, all five machines moved to dev `78d146b` at 11:43–11:44 PM, each idle at the time. The move also brings pull request 326 (`campy-live` on Intel GPUs), which changed `campy-live`'s code for running a set as one GPU graph. Neither brought new requirements, so each checkout was fast-forwarded and nothing was reinstalled. Each rig's profile then got its `panel: models:` folder ([Picking the live models on the panel](#picking-the-live-models-on-the-panel)). Every config built on each profile loaded as before, and on the Pro Max Slim and the EVO-X2 the live panel configs listed the rig's 4 models.

  At 12:04–12:08 AM on 8 November each machine ran its rig check under its lock, the same scripts as before; the Pro Tower Plus ran under the experiment-machine rules, inside its test hours. Nothing was skipped or misaligned, every camera kept all its frames, and every set was tracked from frame 1, but for the replay on the Windows rigs (frame 2, as before). On the Precision 7875 the 1- and 3-camera checks each saw one burst of other CPU use the first time (same times), so they ran again at 12:08–12:14 AM, `RIG_CLEAN`, which the table uses; every other run was `RIG_CLEAN` the first time. Times in ms. They match `0466082`'s to within 0.2 ms, but for the Pro Max Slim's frame to 3D p99, which was 0.3–0.4 ms lower:

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.1 / 3.2 | 3,600 / 5.7 / 6.0 / 7.8 / 8.7 | 3,600 / 5.6 / 5.8 / 7.3 / 8.2 |
  | Pro Max Slim | 1,200 / 2.3 / 2.5 | 3,600 / 5.6 / 5.8 / 7.9 / 8.7 | 1,799 / 5.6 / 5.7 / 8.8 / 9.6 |
  | Precision 7875 | 1,200 / 0.9 / 1.1 | 3,600 / 1.7 / 1.8 / 4.2 / 5.4 | 1,799 / 1.7 / 1.8 / 4.6 / 5.6 |
  | Pro Tower Plus (RTX A2000) | 1,200 / 2.7 / 2.9 | 3,600 / 6.9 / 7.1 / 9.3 / 10.7 | 1,799 / 6.9 / 7.2 / 11.3 / 12.7 |

  The EVO-X2's replay agreed with the offline tracking as before: a median of 3.8 px in 2D and 4.2 mm in 3D, and 2 identity switches. The slowest replay set on the Precision 7875 took 22.6 ms frame to 3D (one set, in the first 10 s). The VM's recording checks kept every frame (1,200, then 3 × 3,600), both `RIG_CLEAN`.

- On 9 November, after pull requests 331 and 333 (ChronicRecord's bout settings on the recording page) were merged, all five machines moved to dev `d03d158` at 7:33–7:34 AM, each idle and each under its lock (`RIG_CLEAN`). The move also brings pull requests 330 and 332, whose `rig.py` the machines already had (`rig.py install --check`: nothing to install). None of the four brought new requirements, so each checkout was fast-forwarded and nothing was reinstalled. None of them changes `campy-live`, so the machines didn't run their rig checks again: the 8 November numbers above still stand. On the Pro Max Slim, the bout session's panel config loaded with this campy and planned every length on its page as before (6 days: 1,728 bouts and 5,011,200 camera pulses), with the bout settings at the config's values.
- Later on 9 November, after campy 2.7.0 was released (pull request 335, which only changes the version numbers), all five machines moved to the tag `v2.7.0` (`d014b7a`) and reinstalled campy in their environments, so each now reports 2.7.0. The EVO-X2, Pro Max Slim, Precision 7875 and Windows 11 VM moved at 9:22 AM, each idle and under its lock (`RIG_CLEAN`). On the Pro Tower Plus the lock first said not now, because someone was signed in and using the computer; the update went through on a retry at 9:33 AM, once it had been idle for 15 minutes. That run ended `RIG_CONTAMINATED` with 2 CPU-load sightings, which doesn't matter for an update: nothing was measured. 2.7.0 is the same code as `d03d158` (only this page changed after it), and every machine already had 2.7.0's `rig.py` (`rig.py install --check`: nothing to install), so the machines didn't run their rig checks again: the 8 November numbers above still stand.
- At 11:49 AM on 9 November, after pull request 341 (one panel and one desktop icon for every experiment on a rig) was merged, four machines moved to dev `9146c18`: the EVO-X2, Pro Max Slim, Precision 7875 and Windows 11 VM. Each was idle and under its lock (`RIG_CLEAN`). The move also brings pull requests 338 (`cameraSerials`), 339 (`campy-train-check`) and 342 (copying each recording to another folder from the panel). Pull request 339 adds a command, so campy was reinstalled in every environment, which still reports 2.7.0. Every machine already had this `rig.py` (nothing to install). None of the four changes `campy-live`'s tracking, so the machines didn't run their rig checks again: the 8 November numbers above still stand. The Dell Pro Tower Plus stays on `v2.7.0` for now, while its daily recordings move to the panel.

  The two rigs with panels then got the one icon, **campy recording**, made with `campy-session shortcut` on the rig's configs folder ([Recording a session from the desktop](recording-a-session.md#pick-the-experiment)):
  - Each panel config got a `panel.title`, the name its old icon had. On the Pro Max Slim these are *ChronicRecord session (Pico + SpikeGLX)*, *Live tracking, 3 mice*, *Live tracking, 5 mice*, *Look at the cameras (5 min)* and *Calibration recording*. On the EVO-X2 they are *Record, 3 cameras* and *Live tracking, 3 cameras*.
  - With this campy, every config in each folder loaded. The exception is the Pro Max Slim's PowerShell-launcher config for the Pico, which campy-session never could use (it sets its own stop file); it shows only under **Show all configs**, with that reason.
  - The panel holds each rig's lock, as the old icons' panels did.
  - The old icons, 5 on the Pro Max Slim and 2 on the EVO-X2, moved into a folder of old icons, where each still works.
- At 12:17 PM the same day the Dell Pro Tower Plus moved to `9146c18` too, with campy reinstalled in both of its campy environments (the older environments of its earlier campy versions untouched).
  - It didn't go under its lock. The experiment-machine rules had paused tests for the day, because someone was using the computer. With the user's go-ahead, the update ran at once instead. It touched no camera or trigger, and nothing was recording.
  - Its daily config got a `panel.title` too, and its desktop the one **campy recording** icon. The old icon moved to the folder of old icons.
  - Its 2-minute trial config, built on the daily one with `extends:`, inherited that title, so it showed on the list twice. It was taken off the list by unstarring it. Pull request 348 makes a title count only in the file that sets it.
  - Its rig profile then got `cameraSerials` (pull request 338), all 8 cameras' serial numbers in the order of their names, checked against that day's recordings. Every config built on it passed `campy-config check`, but every recording started from the panel then stopped at once, before recording anything: three starts in a row at 12:19-12:20 PM. campy-session writes out every setting for campy-acquire, the default `cameraSelection` included, and campy-acquire refused the two together. `campy-config check` reads the config as written, so it didn't catch this. The serials were taken back out of the profile within minutes (a copy with them kept beside it), and the panel records again. Pull request 351 fixes the refusal: the default `cameraSelection` no longer counts as given. Minutes later the Pro Tower Plus moved to dev `808b6af`, which has it (a fast-forward; nothing to reinstall), and the serials went back into its profile. A check recording at 12:40 PM, started from the **campy recording** icon, picked every camera by its serial: each name's `metadata.csv` gave the serial the profile lists for it, the same name-to-camera mapping as that morning's and 7 November's recordings. All 8 cameras saved 2,983 frames (49.7 s) with none dropped, lost or incomplete, and each was on the trigger's timeline from its first pulse, with no pause. The panel's copy to the network share took 7 s, every file's size the same but the two post-step logs, written after the copy.

- At 1:00 PM on 9 November all five machines moved to dev `80db1e8`. That brings pull requests 348 (a config's panel title only from its own file), 351 (camera serials with campy-session), 345 (the panel's copies listed in order), and test and docs changes.
  - None of them changes `setup.py`, `rig.py` or campy's defaults, so each checkout was fast-forwarded and nothing was reinstalled; every machine already had this `rig.py`.
  - The EVO-X2, Precision 7875 and Windows 11 VM ran the update under their locks, `RIG_CLEAN`. On the Pro Max Slim it ended `RIG_CONTAMINATED` from one burst of other CPU use, which doesn't matter for an update: nothing was measured.
  - The Dell Pro Tower Plus was already on `8d5265e` (pull request 345). Its tests were paused for the day, so with the user's go-ahead its fast-forward ran at once, after its panel was closed, with nothing running.
  - None of these changes `campy-live`'s tracking, so the machines didn't run their rig checks again: the 8 November numbers above still stand.

- At 5:14–5:27 PM on 9 November, after pull requests 358 (the panel's after-recording summary and copy progress), 340 (the denoise study) and 361 (the `denoise` setting) were merged, four machines moved to dev `4ff6d52`: the Pro Max Slim, Precision 7875, EVO-X2 and Windows 11 VM. The spock cluster's campy copy for `campy-infer` moved with them.
  - Each was idle and ran the fast-forward under its lock. None of the three pull requests changes `setup.py`, `rig.py` or campy's defaults, so nothing was reinstalled.
  - The Dell Pro Tower Plus was already running 358 and 361 together, on a branch made for it, since about 4:15 PM.
  - Denoising (`denoise: "atadenoise"`, [Denoising before encoding](encoding.md#denoising-before-encoding-denoise)) was then turned on, at the user's request, on four rigs:
    - the Pro Tower Plus: its daily config;
    - the Pro Max Slim: the Pico bout sessions' profile, `chronicrecord/chronic_pico.yaml` (pull request 364), not its calibration, look or live-tracking configs;
    - the Precision 7875 and the EVO-X2: their rig profiles, so every recording on them.
  - `campy-config check` passed for every config on those rigs, and each camera's ffmpeg command has `-filter_threads 1` and the filter at the start of its one `-vf` chain. On the EVO-X2 (VA-API, Ubuntu's ffmpeg 6.1), 3 s of noisy frames went through that chain into `h264_vaapi` with every frame written.
  - The rig checks write their own configs, which don't use the rig profiles, so they still record without the filter and their numbers stay comparable. None of these changes touch `campy-live`'s tracking, so the rig checks weren't run again.
  - No recording of animals with the filter on had been checked on these rigs yet.

- At 7:48–7:50 PM on 9 November, after pull requests 363 (a daily calibration made by calibrat3, and the panel's progress while the steps after a recording run), 367 (a cage saved when drawing stops), 369 (the version label's distance from the release) and 370 (the panel's key kept from one panel to the next) were merged, four machines moved to dev `2e3521b`: the Windows 11 VM, the Precision 7875, the Pro Max Slim and the EVO-X2.
  - `setup.py` adds the `campy-calibrate` command, so after the fast-forward campy was reinstalled (`--no-deps`) in each environment that runs this checkout: both on the Precision 7875, the Pro Max Slim and the EVO-X2, and the VM's one. Each now has `campy-calibrate`, and every machine already had this `rig.py`.
  - Each was idle and ran the update under its lock. The VM, the Precision 7875 and the EVO-X2 ended `RIG_CLEAN`. The Pro Max Slim ended `RIG_CONTAMINATED` from one burst of other CPU use during the reinstall, which doesn't matter for an update: nothing was measured.
  - The `calibrate` step is off unless a config asks for it, and it needs Playwright and a calibrat3 checkout ([A calibration every day](calibration.md#a-calibration-every-day-made-by-itself-calibrat3)). Only the Dell Pro Tower Plus has them, so the other machines have the step but don't use it.
  - The Dell Pro Tower Plus was already on `2e3521b` since 7:42 PM, after running these pull requests one by one as they were made. At 7:52 PM, with its panels closed and nothing running, campy was reinstalled in its two environments too (`campy_vPython3.12` and the `campy-live` one; its older campy environments untouched), so it has `campy-calibrate` as well. Its lock refuses jobs while someone uses the computer, so this ran directly, after checking nothing recorded and no lock was held.
  - The spock cluster's campy copy for `campy-infer` followed at 8:05 PM, once the user had logged in there again (a plain fast-forward to `2e3521b`).
  - None of these changes `campy-live`'s tracking (pull request 367 changes the viewer's cage drawing), so the machines didn't run their rig checks again.

- At 8:20–8:26 PM on 9 November, after campy 2.8.0 was released (pull request 372, which only changes the version numbers), all five machines moved to the tag `v2.8.0` (`7089fae`) and reinstalled campy (`--no-deps`) in their environments, so each now reports 2.8.0. The spock cluster's campy copy for `campy-infer` moved to the tag too (a plain fast-forward).
  - 2.8.0 is the same code as `2e3521b`, which every machine already ran: only this page changed after it (pull request 371).
  - The EVO-X2, Precision 7875 and Windows 11 VM moved at 8:20 PM, each idle and under its lock (`RIG_CLEAN`). The Pro Max Slim ended `RIG_CONTAMINATED` from 2 sightings of other CPU load, which doesn't matter for an update: nothing was measured.
  - On the Dell Pro Tower Plus the lock first said not now: tests there were paused until 9 AM, since someone had used the computer during a test at noon, and someone was signed in. With the user's go-ahead the pause was lifted, and once they had signed out, the update went through under the lock on a retry at 8:26 PM, `RIG_CLEAN`, with nothing running.
  - Every machine already had 2.8.0's `rig.py` (`rig.py install --check`: nothing to install). The code didn't change, so the machines didn't run their rig checks again.
- On 11 November an NVIDIA Jetson AGX Orin 64GB Developer Kit joined as a sixth machine, on dev `6cdc979`, with a `~/campy` checkout and two environments like the EVO-X2's, its own rig lock (`rig.py` from pull request 401, which knows its GPU and encoder) and the EVO-X2's rig checks adapted to it: every check `RIG_CLEAN`, every set tracked, 2D 3.8 px and 3D 4.2 mm in the replay, about twice the EVO-X2's time per set ([On a Jetson](#on-a-jetson-nvidia-cuda-on-arm), [Jetson AGX Orin](jetson.md)). It now moves with the other machines at each update.
- At 10:17 PM on 11 November the Jetson AGX Orin moved to dev `5b3aefb` (a fast-forward from `c733a7e`: the Jetson writer, pull request 403, and its encoder benchmark, 404), reinstalled campy (`--no-deps`) in both environments and installed dev's `rig.py` (pull request 405's), all under its lock, `RIG_CLEAN`. Its rig check now records on the Orin's own encoder (`gpuMake: "jetson"`, H.265 quality 21) instead of libx264 on the CPU. The checks right after, `RIG_CLEAN`: every set tracked, none skipped, every frame recorded, the replay at the same accuracy (3.8 px, 4.2 mm, 2 switches) and speed ([Jetson AGX Orin](jetson.md#live-tracking)).
- At 12:25 AM on 12 November the Jetson AGX Orin moved to dev `7952d90` (a fast-forward from `5b3aefb`: the recording watch no longer says free-running cameras are "on an external trigger", pull request 410, which the Orin's first real-camera recording had shown; the Jetson setup check's advice for a kit that boots from its NVMe slot, 406; TensorRT engines run off CUDA's default stream, 408, which the Orin's rig checks don't use (no `--engine`); and test-only changes, 411) and reinstalled campy (`--no-deps`) in both environments, under its lock, `RIG_CLEAN`. Its `rig.py` was already dev's (unchanged since `5b3aefb`). The watch's tests passed on the Orin (59 of 59). Its rig check ran at 12:59–1:03 AM, `RIG_CLEAN`, and gave the same times as on `5b3aefb` to within 0.1 ms, with every set tracked and every frame recorded ([Jetson](jetson.md), its table).
- At 12:29–12:30 AM on 12 November four more machines moved to dev `7952d90` from `56ba492`: the EVO-X2, Pro Max Slim, Precision 7875 and Pro Tower Plus, each idle and under its lock (`RIG_CLEAN`). That brings the Jetson work (pull requests 401, 403–406: the Jetson writer, `gpuMake: "jetson"`, runs only on a Jetson), 408 (TensorRT engines off CUDA's default stream) and 410 (the recording watch's words for free-running cameras), with docs and test changes. `setup.py` didn't change, so campy wasn't reinstalled: every environment imports the checkout, and each reported the new watch. The Pro Max Slim, Precision 7875 and Pro Tower Plus then installed dev's `rig.py` (pull requests 401 and 405: it also knows a Jetson's GPU and encoder); the EVO-X2 already had it. The spock cluster's campy copy moved to `7952d90` too. The Windows 11 VM was off then; it was back at 12:44 AM and moved to `7952d90` at 12:45 AM the same way, with dev's `rig.py`, `RIG_CLEAN`.

  At 12:39–12:43 AM the four rigs ran their rig check under their locks, the same scripts as before; the Pro Tower Plus ran under the experiment-machine rules, inside its test hours. Nothing was skipped or misaligned, every camera kept all its frames, and every set was tracked from frame 1, but for the replay on the Pro Max Slim and the Pro Tower Plus (frame 2, as before; the Precision 7875's replay tracked all 1,800 sets from frame 1 this time). On the Windows rigs the endpoint-security agent and Windows' inventory service used 1–2.6 CPU cores, or read up to 106 MB/s from disk, during six of the twelve runs, so those ran again, a third time where needed; the table uses the `RIG_CLEAN` runs. Two never came out clean: the 3-camera check on the Precision 7875 and on the Pro Tower Plus saw one or more such bursts on each of three tries, with the same times each try (to within 0.1 ms on the Precision 7875 and 0.2 ms on the Pro Tower Plus); the table gives their third tries, marked ¹. Times in ms. They match `78d146b`'s to within 0.2 ms; the Pro Tower Plus's replay was 0.1–0.3 ms faster frame to 3D:

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.1 / 3.2 | 3,600 / 5.7 / 6.0 / 7.8 / 8.7 | 3,600 / 5.6 / 5.8 / 7.3 / 8.1 |
  | Pro Max Slim | 1,200 / 2.3 / 2.5 | 3,600 / 5.6 / 5.8 / 7.9 / 8.8 | 1,799 / 5.6 / 5.8 / 8.8 / 9.6 |
  | Precision 7875 | 1,200 / 0.9 / 1.1 | 3,600 / 1.7 / 1.8 / 4.2 / 5.3 ¹ | 1,800 / 1.7 / 1.8 / 4.6 / 5.8 |
  | Pro Tower Plus (RTX A2000) | 1,200 / 2.8 / 2.9 | 3,600 / 7.0 / 7.3 / 9.4 / 10.4 ¹ | 1,799 / 6.9 / 7.3 / 11.2 / 12.4 |

  ¹ `RIG_CONTAMINATED` on all three tries, by other programs' CPU or disk use, not by anything on the GPU.

  The EVO-X2's replay agreed with the offline tracking as before: a median of 3.8 px in 2D and 4.2 mm in 3D, and 2 identity switches. The Windows 11 VM's recording checks (it has no live-tracking environment) kept every frame at 12:59–1:00 AM: 1,200 from 1 camera, then 3 × 3,600 from 3, none dropped. Both runs were marked `RIG_CONTAMINATED` by other programs' CPU use (the security agent and Windows' compatibility telemetry, up to 3.3 cores), which doesn't change a count of frames. A second try waited while another program used the VM's GPU and ran at 1:56–1:58 AM, once the GPU had been free for 4 minutes: the same frames kept, none dropped, and again `RIG_CONTAMINATED`, by the security agent alone (up to 2.3 cores and 96 MB/s of disk reads).

- At 2:59–3:06 AM on 12 November five machines moved to dev `e99da09` from `7952d90`: the Windows 11 VM and Precision 7875 at 2:59 AM, the Pro Max Slim and Pro Tower Plus at 3:05 AM, and the EVO-X2 at 3:06 AM. Each was idle and updated under its lock (`RIG_CLEAN`); the Pro Tower Plus ran inside its overnight window. That brings pull request 415: Ctrl-C as a recording starts makes `campy-session` end at once instead of after 60 s, and stop SpikeGLX's run, and the panel no longer crashes on a Ctrl-C right after a recording. It also brings the photometry readout taking campy's frames from `aligned.csv` (399) with its docs (398), and test-only changes (413, 414). `setup.py` didn't change, so campy wasn't reinstalled: every environment imports the checkout, and each reported the new `campy-session`. Every machine already had dev's `rig.py`. The spock cluster's campy copy moved to `7836318`, the same code plus the Orin's docs (pull request 416). The Jetson AGX Orin moved the same way at 3:11 AM, once a benchmark that held its lock had ended (`RIG_CLEAN`).

  The Precision 7875 and the Windows 11 VM ran their rig checks at 3:02–3:05 AM. These start `campy-acquire` and `campy-live` directly, not `campy-session`, so they don't exercise pull request 415; they show that nothing else moved. On the Precision 7875 nothing was skipped or misaligned, and every time was within 0.1 ms of `7952d90`:
  - 1 camera: 1,200 sets, 0.9 / 1.1 ms per set (`RIG_CLEAN`);
  - 3 cameras: 3,600 sets, 1.7 / 1.8 ms per set, frame to 3D 4.2 / 5.4 ms (`RIG_CONTAMINATED` by one sighting of the endpoint-security agent's CPU use as the cameras started, as on all three tries before);
  - replay: 1,799 sets from frame 2, 1.7 / 1.8 ms per set, frame to 3D 4.7 / 5.9 ms (`RIG_CLEAN`).

  The VM recorded 1,200 frames from 1 camera and 3 × 3,600 from 3, none dropped; both runs were marked `RIG_CONTAMINATED` by other programs' CPU use only.

  At 3:21–3:25 AM the other four ran their rig checks too, under their locks; the Pro Tower Plus ran inside its overnight window, and the Jetson AGX Orin once another benchmark had released its lock. Nothing was skipped or misaligned, every camera kept all its frames, and every time was within 0.2 ms of `7952d90`. The Pro Max Slim's replay tracked all 1,800 sets from frame 1 this time; the Pro Tower Plus's started at frame 2, as before.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.1 / 3.2 | 3,600 / 5.7 / 5.9 / 7.8 / 8.7 | 3,600 / 5.6 / 5.8 / 7.3 / 8.2 |
  | Pro Max Slim | 1,200 / 2.3 / 2.5 | 3,600 / 5.6 / 5.7 / 7.9 / 8.8 | 1,800 / 5.6 / 5.7 / 8.8 / 9.8 |
  | Pro Tower Plus (RTX A2000) | 1,200 / 2.7 / 2.9 | 3,600 / 6.8 / 7.1 / 9.2 / 10.3 ¹ | 1,799 / 6.9 / 7.2 / 11.1 / 12.4 |
  | Jetson AGX Orin | 1,800 / 3.9 / 4.1 | 3,600 / 10.2 / 10.7 / 14.5 / 16.0 | 3,600 / 10.1 / 10.3 / 14.5 / 15.7 |

  ¹ `RIG_CONTAMINATED` by one sighting of the endpoint-security agent's CPU use as the cameras started, as before; nothing on the GPU.

  The EVO-X2's and the Orin's replays agreed with the offline tracking as before: a median of 3.8 px in 2D and 4.2 mm in 3D, and 2 identity switches.

- At 5:33 PM on 12 November four machines moved to dev `a21e0f6` from `e99da09`: the EVO-X2, Jetson AGX Orin, Precision 7875 and Windows 11 VM, each idle and under its lock (`RIG_CLEAN`; the VM's log said `RIG_CONTAMINATED` from one sighting of other CPU load, which doesn't matter for an update). That brings pull request 422 (campy-live-view, the panel's thumbnails and `campy-watch` keep the other cameras going when one is unplugged, and show it as `CAMERA LOST`) and 423 (`cameraReconnect`, on by default: a FLIR camera unplugged mid-recording is waited for and rejoins the recording, the window and the tracking when it is plugged back in; [Alerts](alerts.md#a-camera-unplugged-and-plugged-back-in-camerareconnect)), with docs (416). `setup.py` and `rig.py` didn't change: no reinstall, and every environment imports the checkout and has the new code (the live feed's lost state, the counters' frames while unplugged). The spock cluster's campy copy moved to `a21e0f6` too. The Pro Tower Plus moved at 8:00 PM, at the start of its test hours (`RIG_CLEAN`). The Pro Max Slim waited for its rig lock, which a recording's panel held, and moved at 7:39 AM on 13 November, when the panel was closed (`RIG_CLEAN`). Each machine's rig profile, and the rig checks' configs, now set `cameraReconnect: True`, so a run no longer says it relies on the new default; on each machine that was done only once its campy knew the key, since campy before pull request 423 refuses it as unknown. `campy-live`'s tracking didn't change.

  The machines ran their rig checks under their locks: the EVO-X2 at 5:57–6:00 PM, the Precision 7875 and Jetson AGX Orin at 7:09–7:13 PM, the Pro Tower Plus at 8:01–8:04 PM, inside its test hours, and the Pro Max Slim at 7:39–7:43 AM the next morning, right after its update. Nothing was skipped or misaligned, every camera kept all its frames, and every set was tracked from frame 1, but for the replay on the Precision 7875 and the Pro Tower Plus (frame 2, as before). The times match `e99da09`'s to within 0.2 ms. Every run was `RIG_CLEAN` but the Precision 7875's 3-camera check, which the endpoint-security agent's CPU use (about 2 cores) marked `RIG_CONTAMINATED` on both tries, with the same times each try, as on `e99da09`, and the Pro Max Slim's 1-camera and 3-camera checks, which the same agent marked `RIG_CONTAMINATED` on both tries (up to 2.8 cores, and 70–110 MB/s of disk reads as each check began), with the same times each try, within 0.1 ms of its clean runs at `e99da09`. Its replay was clean on the second try (7:52 AM), and tracked all 1,800 sets from frame 1; the first try started at frame 2. The Pro Tower Plus's 3-camera check came out clean this time.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.1 / 3.2 | 3,600 / 5.7 / 6.0 / 7.8 / 8.8 | 3,600 / 5.6 / 5.8 / 7.2 / 8.2 |
  | Pro Max Slim | 1,200 / 2.3 / 2.5 ¹ | 3,600 / 5.6 / 5.8 / 7.9 / 8.7 ¹ | 1,800 / 5.6 / 5.7 / 8.8 / 9.7 |
  | Precision 7875 | 1,200 / 0.9 / 1.1 | 3,600 / 1.7 / 1.8 / 4.2 / 5.3 ¹ | 1,799 / 1.7 / 1.8 / 4.6 / 5.9 |
  | Pro Tower Plus (RTX A2000) | 1,200 / 2.7 / 2.9 | 3,600 / 6.8 / 7.1 / 9.3 / 10.5 | 1,799 / 6.9 / 7.2 / 11.2 / 12.4 |
  | Jetson AGX Orin | 1,800 / 3.9 / 4.1 | 3,600 / 10.2 / 10.6 / 14.6 / 16.2 | 3,600 / 10.1 / 10.3 / 14.5 / 15.7 |

  ¹ `RIG_CONTAMINATED`, by other programs' CPU or disk use, not by anything on the GPU: on both tries, with the same times each try.

  Replay against offline SLEAP, on the EVO-X2 and the Jetson AGX Orin alike: 2D median 3.8 px, 3D 4.2 mm, the same identity pairing in 99.93% of sets, 2 switches. The Windows 11 VM's recording checks (it has no live-tracking environment) kept every frame: 1,200 from 1 camera, then 3 × 3,600 from 3, none dropped. Both were marked `RIG_CONTAMINATED`, by the security agent's CPU use and by another program's use of the VM's GPU during the 3-camera run, which doesn't change a count of frames; the first waited about an hour for the VM's rig lock. These checks use emulated cameras, so they don't exercise reconnect itself; that was tested with the EVO-X2's real cameras ([Alerts](alerts.md#a-camera-unplugged-and-plugged-back-in-camerareconnect)).

- At 8:36 AM on 13 November, right after pull request 429 was merged, the three Dell PCs (Precision 7875, Pro Max Slim and Pro Tower Plus) got its lock, `rig.py` version `098e43d141` (`rig.py install`, each idle, its old files kept in `rig-backup`), and a `background.json` listing the IT security agent: its main service and workers by their folder, 4 cores and 200 MB/s together, its main program by name too (on the Pro Max Slim its command line can't always be read), and its payload program, 2 cores and 100 MB/s; on the Pro Max Slim also a second security agent, 1.5 cores and 200 MB/s. The ceilings come from the agent's peaks in every rig log since 21 October ([Which load counts](https://github.com/olinesn/rig-lock#which-load-counts-and-background-programs)). From now on a run there that only the agent disturbed, for no more than a quarter of its looks, ends `RIG_CLEAN_BACKGROUND`, and a single look of other load no longer contaminates a run. A guarded no-op job on the Precision 7875 and the Pro Max Slim ended `RIG_CLEAN`, its log listing the background programs; on the Pro Tower Plus, which runs tests only at night, `rig.py status` showed the agent marked as background. The EVO-X2 and the Windows 11 VM got the same lock at 8:39 AM, and the Jetson AGX Orin at 8:43 AM, once a test it was running had ended. A no-op job under the lock on each ended `RIG_CLEAN`, so all six test machines now run the same lock. At 8:49 AM the Windows 11 VM also got a `background.json` for the same security agent, measured the same way from its 49 rig logs (at most 2.3 cores and 68 MB/s since 21 October): 3 cores and 100 MB/s, as it has 8 virtual cores. With those ceilings, 10 of its 14 runs marked `RIG_CONTAMINATED` since 1 November would have been clean. The EVO-X2 and the Jetson AGX Orin have no background list.

  The three Dell PCs then reran their rig checks under the new lock at 9:02–9:06 AM, the same scripts as the evening before, on campy dev `e1f3d35` on the Precision 7875 and the Pro Max Slim (moved at 8:57 AM, below) and `a330d0b` on the Pro Tower Plus; neither changes what these checks run since `a21e0f6`. The Pro Tower Plus ran during the day with the user's go-ahead (nobody was using it that day), its test hours opened for the day and every other experiment-machine rule kept: the banner and its Stop button showed each run. Every run was clean the first time: 6 `RIG_CLEAN` and 3 `RIG_CLEAN_BACKGROUND`, each of those for one 2-second look in which the security agent took the CPU over 2 cores together with other programs (0.6–1.6 cores of it). The rule before pull request 429 would have marked those three `RIG_CONTAMINATED`, and the evening before, the Pro Max Slim's 1- and 3-camera runs and the Precision 7875's 3-camera run had been `RIG_CONTAMINATED` on both tries. Nothing was skipped or misaligned, every camera kept all its frames, and every set was tracked from frame 1 (the Precision 7875's replay from frame 2, as before). The times matched the evening before to within 0.2 ms:

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | Pro Max Slim | 1,200 / 2.3 / 2.4 | 3,600 / 5.6 / 5.8 / 7.9 / 8.7 | 1,800 / 5.6 / 5.7 / 8.8 / 9.6 |
  | Precision 7875 | 1,200 / 0.9 / 1.1 | 3,600 / 1.7 / 1.8 / 4.2 / 5.4 ² | 1,799 / 1.7 / 1.8 / 4.6 / 5.7 |
  | Pro Tower Plus (RTX A2000) | 1,200 / 2.7 / 2.9 ² | 3,600 / 6.8 / 7.1 / 9.3 / 10.5 ² | 1,800 / 6.9 / 7.2 / 11.1 / 12.4 |

  ² `RIG_CLEAN_BACKGROUND`: one look of the security agent within its ceilings.

  The EVO-X2 (9:09–9:12 AM) and the Jetson AGX Orin (9:11–9:15 AM) reran theirs too, under the same lock: every run `RIG_CLEAN`, with no sighting of other load, nothing skipped or misaligned, every camera keeping all its frames and every set tracked from frame 1. The times matched the evening before to within 0.3 ms, and the Orin's replay agreed with the offline tracking as before (2D median 3.8 px, 2 identity switches):

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.1 / 3.2 | 3,600 / 5.7 / 6.1 / 7.8 / 8.8 | 3,600 / 5.6 / 5.8 / 7.3 / 8.2 |
  | Jetson AGX Orin | 1,800 / 3.9 / 4.1 | 3,600 / 10.2 / 10.7 / 14.5 / 15.9 | 3,600 / 10.1 / 10.3 / 14.5 / 15.7 |

  The Windows 11 VM's recording checks (it has no live-tracking environment) ran at 9:24–9:26 AM under the same lock, after a guarded no-op job (`RIG_CLEAN`): every frame kept, 1,200 from 1 camera and 3 × 3,600 from 3. The 1-camera run was `RIG_CLEAN_BACKGROUND`, for one look in which the security agent's disk reads (40 MB/s) took the disks to 75 MB/s; the 3-camera run was `RIG_CLEAN`. The evening before, both had been `RIG_CONTAMINATED`: the 1-camera run by 2 looks of disk load, the 3-camera run also by another program using the VM's GPU without the lock. The program that had used the GPU is to take the lock from now on, and the VM's checks now wait their turn for the lock instead of giving up when it is held.

- At 8:42 AM on 13 November all six machines moved to dev `a330d0b` from `a21e0f6`, each under its lock and `RIG_CLEAN` (the Pro Tower Plus inside its test hours), but for the Windows 11 VM (below). That brings pull request 417 (`campy-rules` reads the outputs board's lines as they come: on a real board on Windows its answers are heard in 0.66 ms, not 6.0, and the board's times map to the host's to within about 0.2 ms, not up to 7; [Closed-loop outputs](closed-loop.md)), 430 and 432 (the outputs board's and the ChronicRecord timer's sketches no longer drop a line that doesn't fit their USB buffer; a board gets that only once the sketch is uploaded again), 429 (`rig.py`: a machine's known background load), and docs (418, 428). `setup.py` didn't change: no reinstall, and every environment imports the checkout and has the new board reading. Every machine already had pull request 429's `rig.py`, installed by its own session; the Jetson AGX Orin got it the same minute. The Windows 11 VM's update waited, under its lock, for the rig to be quiet: image-generation programs started outside the lock were using its GPU. Since a fast-forward doesn't touch the GPU, that wait was ended and the update run directly, at 8:44 AM. The spock cluster's campy copy moved to `a330d0b` too. None of this changes what the rig checks run (`campy-acquire`, `campy-live`, the encoders). The rig checks every machine ran under pull request 429's lock from 9:02 AM (the entry above) ran on this code on the Pro Tower Plus and the Windows 11 VM, and on the next commit, `e1f3d35`, on the four machines that moved again at 8:56–8:57 AM (the next entry), which doesn't change them either; the times were the same as on `a21e0f6`.

- At 8:56–8:57 AM on 13 November the EVO-X2, Jetson AGX Orin, Precision 7875 and Pro Max Slim moved to dev `e1f3d35` from `a330d0b`, each idle and under its lock (`RIG_CLEAN`). That brings pull request 431: `campy-live` leaves a camera out of its sets as soon as its feed says the camera is lost (unplugged, with `cameraReconnect` waiting for it), instead of after 1 s, during which every camera's sets waited for it and went untracked. The rest is docs and tests (425, 427), the rig lock that was already installed (429), and the outputs board's and ChronicRecord timer's sketches (428, 430, 432), which change only when a board is flashed again. `setup.py` didn't change: no reinstall, and every environment imports the checkout and has the new code. The spock cluster's campy copy moved to `e1f3d35` too. The Windows 11 VM moved at 9:01 AM, once another program had stopped using its GPU (`RIG_CLEAN`). The Pro Tower Plus moved at 9:47 AM, while its test hours were open for the day (`RIG_CLEAN`, nobody using it). The rig checks rerun under the new lock (above) ran on `e1f3d35` on every machine but the Pro Tower Plus, and matched the evening before; their emulated cameras are never unplugged, though, so they don't reach the changed code. A real unplug with `campy-live` running hasn't been tried yet.

  At 10:02–10:11 AM all six machines ran their rig checks on `e1f3d35`, under the new lock: the EVO-X2 at 10:02–10:05 AM, the Jetson AGX Orin at 10:04–10:08 AM, and the three Dell PCs and the Windows 11 VM at 10:06–10:11 AM. The Pro Tower Plus ran during the day, its test hours open for that day. On the three Dell PCs, a traced 1-camera check of its own (a disk trace of what loads the disk at a check's start, `RIG_CLEAN` on each, no burst seen) ran just before, at 10:06–10:08 AM, so these weren't the first `campy-live` runs after the update there. Every run was `RIG_CLEAN` but the VM's 1-camera check, `RIG_CLEAN_BACKGROUND` from one look of the security agent (1.5 cores). It is the first round in which every check on the three Dell PCs came out clean, with no rerun. Nothing was skipped or misaligned, every camera kept all its frames, and every set was tracked from frame 1, but for the replay on the three Dell PCs (frame 2, as before). The times match the reruns earlier that morning and `a21e0f6`'s to within 0.2 ms.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.1 / 3.3 | 3,600 / 5.7 / 6.0 / 7.8 / 8.7 | 3,600 / 5.6 / 5.8 / 7.3 / 8.2 |
  | Pro Max Slim | 1,200 / 2.3 / 2.5 | 3,600 / 5.6 / 5.8 / 7.9 / 8.7 | 1,799 / 5.6 / 5.7 / 8.8 / 9.7 |
  | Precision 7875 | 1,200 / 0.9 / 1.1 | 3,600 / 1.7 / 1.8 / 4.1 / 5.3 | 1,799 / 1.7 / 1.8 / 4.8 / 5.9 |
  | Pro Tower Plus (RTX A2000) | 1,200 / 2.7 / 2.9 | 3,600 / 6.9 / 7.1 / 9.3 / 10.4 | 1,799 / 6.9 / 7.2 / 11.2 / 12.5 |
  | Jetson AGX Orin | 1,800 / 4.0 / 4.1 | 3,600 / 10.2 / 10.6 / 14.5 / 16.0 | 3,600 / 10.1 / 10.3 / 14.4 / 15.6 |

  Replay against offline SLEAP, on the EVO-X2 and the Jetson AGX Orin alike: 2D median 3.8 px, 3D 4.2 mm, the same identity pairing in 99.93% of sets, 2 switches. The Windows 11 VM's recording checks kept every frame: 1,200 from 1 camera, then 3 × 3,600 from 3. These checks don't unplug a camera, so they don't exercise pull request 431's change; they show that nothing else moved.

- At 10:42–10:43 AM on 13 November the EVO-X2, Jetson AGX Orin, Precision 7875, Pro Max Slim and Pro Tower Plus moved to dev `5490252` from `e1f3d35`, each idle and under its lock (`RIG_CLEAN`; the Pro Tower Plus inside its test hours, open that day), and spock's campy copy with them. That brings pull request 420, `campy-live`'s 3D step in fewer, larger numpy operations (17–25% faster, the same results to the last bit), and 438: a camera's live feed now shows its marker only once the rest of its header is written, so a `campy-live` that looks at a feed in the instant it is being made waits for it instead of stopping (seen once in CI). The rest is docs (433, 436, 437). `setup.py` didn't change: no reinstall, and both environments on each machine read the new code. The Windows 11 VM's update waited under its lock for another program to stop using its GPU, and went through at 10:47 AM.

  At 10:45–10:49 AM all six machines ran their rig checks on `5490252`, under their locks; the VM's queued behind its update and ran at 10:47–10:49 AM. Every run was clean the first time: `RIG_CLEAN` but the VM's 3-camera run, `RIG_CLEAN_BACKGROUND` from one look of the security agent (1.9 cores); the VM's 1-camera run had one look of other disk load, too short to count. Nothing was skipped or misaligned, every camera kept all its frames, and every set was tracked from frame 1 (the Pro Max Slim's replay from frame 2). The time per set matched `e1f3d35`'s to within 0.1 ms. Pull request 420 shows in the 3D step itself, 14–23% faster at the median on every machine (3 cameras, then the replay, `e1f3d35` → `5490252`, p50 / p99 in ms): EVO-X2 1.09 / 1.74 → 0.91 / 1.55 and 0.93 / 1.67 → 0.73 / 1.43; Pro Max Slim 0.98 / 1.45 → 0.84 / 1.30 and 0.97 / 1.38 → 0.79 / 1.27; Precision 7875 1.26 / 2.07 → 1.01 / 1.74 and 1.33 / 2.12 → 1.08 / 1.76; Pro Tower Plus 1.03 / 1.99 → 0.85 / 1.81 and 1.01 / 1.87 → 0.83 / 1.73; Jetson AGX Orin 2.84 / 4.00 → 2.40 / 3.56 and 2.73 / 3.80 → 2.26 / 3.33. So a set reaches 3D 0.1–0.5 ms sooner:

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.1 / 3.2 | 3,600 / 5.7 / 6.1 / 7.6 / 8.6 | 3,600 / 5.6 / 5.8 / 7.1 / 8.0 |
  | Pro Max Slim | 1,200 / 2.3 / 2.5 | 3,600 / 5.6 / 5.8 / 7.8 / 8.6 | 1,799 / 5.6 / 5.7 / 8.7 / 9.4 |
  | Precision 7875 | 1,200 / 0.9 / 1.1 | 3,600 / 1.7 / 1.8 / 3.9 / 5.0 | 1,800 / 1.7 / 1.8 / 4.5 / 5.7 |
  | Pro Tower Plus (RTX A2000) | 1,200 / 2.7 / 2.9 | 3,600 / 6.9 / 7.1 / 9.1 / 10.1 | 1,800 / 6.9 / 7.2 / 11.1 / 12.4 |
  | Jetson AGX Orin | 1,800 / 3.9 / 4.1 | 3,600 / 10.2 / 10.6 / 14.1 / 15.4 | 3,600 / 10.0 / 10.3 / 13.9 / 15.1 |

  Replay against offline SLEAP on the Jetson AGX Orin: 2D median 3.8 px, 2 identity switches, as before. The Windows 11 VM's recording checks kept every frame: 1,200 from 1 camera, then 3 × 3,600 from 3.

- At 1:15–1:16 PM on 13 November all six machines moved to dev `865f783` from `5490252`, and spock's campy copy with them. Each was idle and updated under its lock: `RIG_CLEAN`, or on the Precision 7875 `RIG_CLEAN_BACKGROUND` from one look of the security agent. The update brings four pull requests:
  - 421: `campy-live`'s 3D step in numba's compiled loops, where numba is installed (it is on every machine);
  - 442: `--pose3d-cpus`, off by default;
  - 441: the trigger sketch's optional sync output to other recorders, and `campy-syncmatch`;
  - 443: the trigger sketch started as quickly by upstream campy's commands as by its own sketch, and campy telling a sketch without the sync output.

  `setup.py` gained the `campy-syncmatch` command, so both environments on each machine were reinstalled (`--no-deps -e`); each reads the new code and has the command. The EVO-X2's trigger Arduino (a Nano ESP32) runs `865f783`'s `trigger.ino` since 1:11 PM; no other machine's trigger board was flashed.

  At 1:22–1:27 PM all six machines ran their rig checks on `865f783`, under their locks. Every run was clean but one:
  - **The VM's 1-camera check** came out `RIG_CONTAMINATED`: the disk moved 62 MB/s for two looks in a row with no program charged for it, the load described in [Development](development.md). It kept all 1,200 frames, and its rerun at 1:25 PM was `RIG_CLEAN`.
  - **The Pro Max Slim's replay** was `RIG_CLEAN_BACKGROUND`: two looks of the security agent, and one look at 2.1 cores, too short to count.

  Nothing was skipped or misaligned, and every camera kept all its frames. Every set was tracked from frame 1, but the replay on the three Dell PCs from frame 2, as on `e1f3d35`. The time per set matched `5490252`'s to within 0.2 ms. Replay against offline SLEAP on the EVO-X2 and the Jetson AGX Orin: 2D median 3.8 px, 2 identity switches, as before.

  Pull request 421 shows in the 3D step: numba's compiled loops took 9–22% off its median on every machine. In ms, p50 / p99, `5490252` → `865f783`:

  | Machine | 3 cameras | Replay |
  |---|---|---|
  | EVO-X2 | 0.91 / 1.55 → 0.80 / 1.35 | 0.73 / 1.43 → 0.66 / 1.26 |
  | Pro Max Slim | 0.84 / 1.30 → 0.70 / 1.18 | 0.79 / 1.27 → 0.68 / 1.16 |
  | Precision 7875 | 1.01 / 1.74 → 0.81 / 1.53 | 1.08 / 1.76 → 0.84 / 1.43 |
  | Pro Tower Plus | 0.85 / 1.81 → 0.73 / 1.68 | 0.83 / 1.73 → 0.68 / 1.33 |
  | Jetson AGX Orin | 2.40 / 3.56 → 2.01 / 3.10 | 2.26 / 3.33 → 1.87 / 2.93 |

  So a set reached 3D up to 0.5 ms sooner at the median. The Pro Max Slim's replay p99 rose from 9.4 to 10.0 ms in its `RIG_CLEAN_BACKGROUND` run, the agent's look included.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.1 / 3.2 | 3,600 / 5.7 / 5.9 / 7.5 / 8.3 | 3,600 / 5.6 / 5.8 / 7.0 / 7.8 |
  | Pro Max Slim | 1,200 / 2.3 / 2.5 | 3,600 / 5.6 / 5.8 / 7.6 / 8.5 | 1,799 / 5.6 / 5.8 / 8.6 / 10.0 |
  | Precision 7875 | 1,200 / 0.9 / 1.1 | 3,600 / 1.7 / 1.8 / 3.8 / 4.9 | 1,799 / 1.7 / 1.8 / 4.3 / 5.4 |
  | Pro Tower Plus (RTX A2000) | 1,200 / 2.7 / 2.9 | 3,600 / 6.9 / 7.2 / 9.1 / 10.3 | 1,799 / 6.9 / 7.2 / 10.9 / 12.0 |
  | Jetson AGX Orin | 1,800 / 3.9 / 4.1 | 3,600 / 10.1 / 10.5 / 13.6 / 14.9 | 3,600 / 10.0 / 10.3 / 13.6 / 14.8 |

  The Windows 11 VM's recording checks kept every frame: 1,200 from 1 camera, then 3 × 3,600 from 3.

- At 2:06–2:07 PM on 13 November five machines moved to dev `1b244fb` from `865f783`: the Pro Max Slim, Precision 7875, Pro Tower Plus, EVO-X2 and Jetson AGX Orin, and spock's campy copy with them; the Windows 11 VM followed at 2:17 PM. Each was idle and updated under its lock: `RIG_CLEAN`, or on the Precision 7875 `RIG_CLEAN_BACKGROUND` from one look of the security agent. The Windows 11 VM's update waited 9 minutes in the lock's queue, until another program (not under the lock) left its GPU. The update brings pull request 419: the ChronicRecord Pico's optional sync train to the OneBox (`picoSync`, off by default; `chronic_timer` version 3) and `chronicrecord/sync_match.py`. `setup.py` didn't change, so no environment was reinstalled; both environments on each machine read the new code. Nothing on the path of `campy-live` or of a recording's frames changed (a new setting, and the panel's Pico steps). The Pro Max Slim's Pico still runs `chronic_timer` version 2, which runs every session as before while `picoSync` is off.

  At 2:10–2:13 PM the five ran their rig checks on `1b244fb`, under their locks. Every run was `RIG_CLEAN`, but the Precision 7875's 3-camera run and replay, `RIG_CLEAN_BACKGROUND` from one look each of the security agent. Nothing was skipped or misaligned, and every camera kept all its frames. Every set was tracked from frame 1, but the replays on the Precision 7875 and the Pro Tower Plus from frame 2, as before; the Pro Max Slim's replay was tracked from frame 1 this time (1,800 sets). The times matched `865f783`'s to within 0.1 ms at the median; the largest change at p99 was the Pro Tower Plus's replay to 3D, 12.0 → 12.2 ms. Replay against offline SLEAP on the EVO-X2 and the Jetson AGX Orin: 2D median 3.8 px, 3D 4.2 mm, the same identity pairing in 99.93% of sets, 2 switches, as before.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.1 / 3.3 | 3,600 / 5.7 / 6.0 / 7.5 / 8.4 | 3,600 / 5.6 / 5.8 / 7.0 / 7.9 |
  | Pro Max Slim | 1,200 / 2.3 / 2.5 | 3,600 / 5.6 / 5.7 / 7.6 / 8.4 | 1,800 / 5.6 / 5.7 / 8.5 / 9.3 |
  | Precision 7875 | 1,200 / 0.9 / 1.1 | 3,600 / 1.7 / 1.8 / 3.8 / 4.9 | 1,799 / 1.7 / 1.8 / 4.3 / 5.3 |
  | Pro Tower Plus (RTX A2000) | 1,200 / 2.7 / 2.9 | 3,600 / 6.8 / 7.1 / 8.9 / 10.0 | 1,799 / 6.9 / 7.2 / 11.0 / 12.2 |
  | Jetson AGX Orin | 1,800 / 3.9 / 4.1 | 3,600 / 10.1 / 10.6 / 13.6 / 14.9 | 3,600 / 10.0 / 10.3 / 13.5 / 14.7 |

  The Windows 11 VM's recording checks (2:17–2:19 PM) were both `RIG_CLEAN` and kept every frame: 1,200 from 1 camera, then 3 × 3,600 from 3.

- At 2:41–2:44 PM on 13 November all six machines moved on to dev `f563862` from `1b244fb`, and spock's campy copy with them, each under its lock and `RIG_CLEAN`. It brings two pull requests: 445, a camera plugged back in reads its first frame's timestamp once, so its clock carries on across the gap exactly (`cameraReconnect`); and 447, the panel takes its port exclusively on Windows, so a second panel moves to the next free port. `setup.py` didn't change, so no environment was reinstalled. The Pro Tower Plus's first try was stopped before it started, because its on-screen test banner didn't show within 15 s; the try a minute later showed it and ran. The Windows 11 VM's update waited half a minute in the lock's queue for another program to leave its GPU.

  At 2:52–2:55 PM all six machines ran their rig checks on `f563862`, under their locks. Every run was `RIG_CLEAN` but one: the Windows 11 VM's 1-camera check came out `RIG_CONTAMINATED` from an 86–87 MB/s disk burst charged to no program, the load described in [Development](development.md). It kept all 1,200 frames, and its rerun at 2:57 PM was `RIG_CLEAN`. Nothing was skipped or misaligned, and every camera kept all its frames. Every set was tracked from frame 1, but the replays on the Precision 7875 and the Pro Tower Plus from frame 2, as before. The times matched `1b244fb`'s to within 0.07 ms at the median and 0.2 ms at p99. Replay against offline SLEAP on the EVO-X2 and the Jetson AGX Orin: 2D median 3.8 px, 2 switches, as before. The Windows 11 VM's recording checks kept every frame: 1,200 from 1 camera, then 3 × 3,600 from 3.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.1 / 3.2 | 3,600 / 5.7 / 6.0 / 7.5 / 8.4 | 3,600 / 5.6 / 5.8 / 7.0 / 7.8 |
  | Pro Max Slim | 1,200 / 2.3 / 2.5 | 3,600 / 5.6 / 5.8 / 7.6 / 8.4 | 1,800 / 5.6 / 5.7 / 8.5 / 9.4 |
  | Precision 7875 | 1,200 / 0.9 / 1.1 | 3,600 / 1.7 / 1.8 / 3.7 / 4.7 | 1,799 / 1.7 / 1.8 / 4.3 / 5.4 |
  | Pro Tower Plus (RTX A2000) | 1,200 / 2.7 / 2.9 | 3,600 / 6.8 / 7.1 / 9.0 / 10.0 | 1,799 / 6.9 / 7.2 / 11.0 / 12.1 |
  | Jetson AGX Orin | 1,800 / 3.9 / 4.1 | 3,600 / 10.1 / 10.6 / 13.6 / 15.0 | 3,600 / 10.0 / 10.3 / 13.5 / 14.8 |

- At 11:16 PM on 17 November the Dell Pro Max Slim FCS1250 moved on to dev `3013041`, through pull request 472, under its lock and `RIG_CLEAN`. That was a fast-forward of 71 commits from `f563862`: the operant boxes' `campy-box` (a new command, so campy was reinstalled in both of its environments) and the copy card's speed, stall line and speed plot (472). It had been on a test branch for the panel's Live ephys card since that afternoon, and leaves it for dev until that card's pull requests are merged. Its rig lock (`rig.py`) was already dev's. At 11:18–11:21 PM it ran its rig checks on `3013041`, under its lock (the same scripts as `f563862`'s). All four runs were `RIG_CLEAN`, and every camera kept all its frames, nothing misaligned. The times were the same as `f563862`'s to within 0.1 ms at p50. The 3-camera check skipped 8 sets, all in one pause of about 150 ms near the middle of its minute (frame to 3D at most 151.8 ms). The lock saw no other program using the GPU, the cameras or the disk at that moment, and Dell's TechHub service, which used to stall these PCs every 15 minutes, was still disabled. Its rerun at 11:22 PM kept all 3,600 sets, none skipped, so the pause was a one-off. The replay started from frame 2 this time (frame 1 for `f563862`'s), as it has on some earlier rounds.

  | Run | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | `3013041` | 1,200 / 2.3 / 2.5 | 3,592 (8 skipped) / 5.6 / 5.8 / 7.6 / 8.5 | 1,799 / 5.6 / 5.8 / 8.5 / 9.4 |
  | `3013041`, 3 cameras again | | 3,600 / 5.6 / 5.8 / 7.6 / 8.4 | |
  | `f563862` | 1,200 / 2.3 / 2.5 | 3,600 / 5.6 / 5.8 / 7.6 / 8.4 | 1,800 / 5.6 / 5.7 / 8.5 / 9.4 |

- At 11:37–11:39 PM on 17 November the other five machines (EVO-X2, Precision 7875, Pro Tower Plus, Jetson AGX Orin and the Windows 11 VM) moved on to dev `e8c3247` from `f563862`, with spock's campy copy, and the Pro Max Slim from `3013041` (`e8c3247` adds only docs to it). This brings `campy-box` and the copy card's speed, stalled line and speed plot (pull request 472). `campy-box` is a new command, so campy was reinstalled in each machine's environments. Every update ran under its machine's lock and ended `RIG_CLEAN`, except on the Windows 11 VM. There it ran outside the lock, which its image-generation queue held at the time; the update only changed git and pip. Every experiment config on the Windows machines passes `campy-config check`, and every machine's rig lock (`rig.py`) was already dev's. At 11:41–11:52 PM all six ran their rig checks on `e8c3247`, under their locks, with the same scripts as before. Every camera kept all its frames, nothing was misaligned, and the times were `f563862`'s to within 0.2 ms at p50. Every run was `RIG_CLEAN` or `RIG_CLEAN_BACKGROUND` (the Precision 7875's security agent), except the Precision 7875's 1-camera check: `RIG_CONTAMINATED` by the security agent reading the disk at up to 155 MB/s for 10 s. Its rerun at 11:51 PM was clean apart from the background, with the same times. The EVO-X2's 1-camera check skipped one set, in a single 17 ms hiccup. The Windows 11 VM's recording checks (1,200 frames from 1 camera, then 3 × 3,600) ran once its image-generation job let go of the lock, at 11:50 PM; both were `RIG_CLEAN` and kept every frame.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,799 (1 skipped) / 3.1 / 3.3 | 3,600 / 5.7 / 6.0 / 7.5 / 8.3 | 3,600 / 5.6 / 5.8 / 7.0 / 7.9 |
  | Pro Max Slim | 1,200 / 2.3 / 2.5 | 3,593 (7 skipped) / 5.6 / 5.8 / 7.6 / 8.3 | 1,800 / 5.6 / 5.7 / 8.5 / 9.3 |
  | Precision 7875 | 1,200 / 1.0 / 1.1 | 3,600 / 1.7 / 1.9 / 3.7 / 4.9 | 1,799 / 1.7 / 1.8 / 4.1 / 5.2 |
  | Pro Tower Plus (RTX A2000) | 1,200 / 2.8 / 2.9 | 3,600 / 6.9 / 7.1 / 9.0 / 10.2 | 1,799 / 6.9 / 7.2 / 10.9 / 12.1 |
  | Jetson AGX Orin | 1,800 / 3.9 / 4.1 | 3,600 / 10.1 / 10.5 / 13.6 / 15.0 | 3,600 / 10.0 / 10.3 / 13.6 / 14.8 |

  The EVO-X2's and the Jetson's replays still match the offline tracking as before: 3.8 px in 2D and 4.2 mm in 3D at the median, 2 identity switches.

  **The Pro Max Slim's 3-camera check skipped 7–8 sets in 4 of its 6 runs since 17 November.** About 30 runs of it since October had kept up, with a slowest frame to 3D of 10–52 ms. Each time it was a single pause of 140–152 ms in campy-live's 3D step, about 20–40 s into the sets; waiting for frames and inference stayed normal, and nothing outside campy-live showed in the lock's log or in Windows' event logs. Three more runs at 11:57 PM, with every Python garbage collection in campy-live logged on the same clock as its sets, found the cause. Each pause was one full garbage collection, of every object campy-live holds: 141 ms and 143 ms, inside the 3D step of the set that paused, in 2 of the 3 runs. The third had no full collection while its sets came in, and no pause. During start-up these collections already grow to about 90 ms as the models and their engines load; the next one comes about 40 s after start, so a 60-second check may or may not catch it, which is why earlier rounds didn't. Nothing in campy changed here: a long run on any machine meets these collections. The usual remedy is to collect once and then freeze (`gc.collect()`, `gc.freeze()`) once the models are loaded and warmed up, before the first set, so that later collections only go through what the run itself makes. That change to campy-live hasn't been made yet.

- At 1:47 AM on 18 November all six machines moved on to dev `a8598ba` from `e8c3247`, with spock's campy copy. It brings `campy-live`'s garbage collection set aside before the feed (pull request 481, [above](#a-pause-in-the-middle-of-a-run-pythons-garbage-collection)), which ends the Pro Max Slim's pauses of about 0.15 s in the 3D step, and the operant boxes' pull requests 462, 463, 469, 470, 475 and 478. Every update ran under its machine's lock and ended `RIG_CLEAN`, except the Windows 11 VM's, which ran outside it again while its image-generation queue held the lock (git and pip only). campy was reinstalled in each machine's environments, every experiment config on the Windows machines passes `campy-config check`, and every machine's rig lock (`rig.py`) was already dev's. At 1:49–2:02 AM all six ran their rig checks on `a8598ba`, under their locks, with the same scripts, and the Pro Max Slim three more 3-camera runs. Every camera kept all its frames, and no run skipped a set or misaligned one. Every run was `RIG_CLEAN`, or `RIG_CLEAN_BACKGROUND` (the Precision 7875's 3-camera check, the security agent), except the Windows 11 VM's 1-camera check, `RIG_CONTAMINATED` by the security agent and a Windows service using up to 3.7 cores for 4 s; its rerun at 2:00 AM was `RIG_CLEAN`. Each `campy-live` set aside 517,000–645,000 objects from start-up before the feed, in 0.11–0.21 s.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.1 / 3.3 | 3,600 / 5.8 / 6.0 / 7.5 / 8.5 | 3,600 / 5.6 / 5.8 / 6.9 / 7.7 |
  | Pro Max Slim | 1,200 / 2.3 / 2.5 | 3,600 / 5.6 / 5.8 / 7.6 / 8.4 (4 runs: 0 skipped, frame to 3D at most 10.3–10.9 ms) | 1,799 / 5.6 / 5.7 / 8.5 / 9.3 |
  | Precision 7875 | 1,200 / 0.9 / 1.1 | 3,600 / 1.7 / 1.8 / 3.7 / 4.9 | 1,799 / 1.7 / 1.8 / 4.2 / 5.2 |
  | Pro Tower Plus (RTX A2000) | 1,200 / 2.7 / 2.9 | 3,600 / 6.9 / 7.1 / 9.0 / 10.0 | 1,799 / 6.9 / 7.2 / 10.6 / 12.1 |
  | Jetson AGX Orin | 1,800 / 3.9 / 4.1 | 3,600 / 10.1 / 10.5 / 13.6 / 14.9 | 3,600 / 10.0 / 10.3 / 13.6 / 14.8 |

  The times are `e8c3247`'s to within 0.2 ms at p50. The Pro Max Slim's four 3-camera runs, with the installed code this time, kept every set: before pull request 481, 4 of 6 had paused for 140–152 ms and skipped 7–8. The EVO-X2's and the Jetson's replays still match the offline tracking: 3.8 px in 2D and 4.2 mm in 3D at the median, 2 identity switches.

- At 2:55 PM on 18 November the Dell Pro Max Slim FCS1250 alone moved on to dev `6635bd6` from `a8598ba`, for its photometry-only experiment (pull request 493: SpikeGLX records the OneBox without the probe), with pull requests 486–489, 494 and 496. Nothing in the tracking path changed (`campy/box.py`, `campy/panel.py`, `campy/spikeglx.py`, `campy/trigger/outputs.py` and tests), so it had no rig checks; the other machines stay on `a8598ba`.
- Between 4:06 and 4:09 PM on 18 November all six machines moved on to dev `50b0b74`, with spock's campy copy: the Pro Max Slim from `6635bd6`, the others from `a8598ba`. It brings live ephys from SpikeGLX, `campy-ephys` and the panel's **Live ephys** card (pull requests 466, 468, 471, 477 and 482; see [Live ephys](live-ephys.md)), with pull requests 483, 485–489, 491, 493–499 and 501. Nothing in the tracking path changed (`campy-live`, the 3D step, the cameras and the writer). The code that changed is `campy/ephyslive.py`, `campy/ephyssort.py`, `campy/ephyssort_numba.py`, `campy/panel.py`, `campy/panelpage.py`, `campy/spikeglx.py`, `campy/box.py`, `campy/rules.py`, `campy/trigger/outputs.py` and `setup.py`, so there were no rig checks. `campy-ephys` is a new command, so campy was reinstalled (`--no-deps -e`) in each machine's environments, and every machine's configs checked OK. Four updates ran under their machine's lock and ended `RIG_CLEAN`. Two ran outside it, git and pip only. The Windows 11 VM's ran while its image-generation queue held the lock. The Pro Tower Plus is an experiment machine whose lock starts jobs only from 8 PM to 9 AM. Its update ran at 4:08 PM on request, once a check showed nothing running on it and its lock free.
- Between 4:33 and 4:45 PM on 18 November all six machines moved on to dev `f3297e1` from `50b0b74`, with spock's campy copy: the same code, since `f3297e1` adds only a test (pull request 502) and docs (503), so nothing was reinstalled. Five updates ran under their machine's lock and ended `RIG_CLEAN`; the Pro Tower Plus's ran at 4:45 PM on request, outside its hours, once a check showed nothing running on it and its lock free. At 4:51–4:56 PM all six ran their rig checks on `f3297e1`, under their locks, with the same scripts as on `a8598ba`. The Pro Tower Plus ran them on request too: its lock's hours were set to "any" for them and put back, unchanged, when they ended. Every camera kept all its frames, and no run skipped a set or misaligned one. Every run was `RIG_CLEAN`, or `RIG_CLEAN_BACKGROUND` (the Precision 7875's 3-camera check and the Windows 11 VM's, the security agent), except the Windows 11 VM's 1-camera check, `RIG_CONTAMINATED` by load outside it (up to 2.8 cores and 67 MB/s for 6 s). Its rerun at 9:33 PM was `RIG_CLEAN`, and its 3-camera check `RIG_CLEAN_BACKGROUND` again.

  | Machine | 1 camera, sets / time per set p50 / p99 | 3 cameras, sets / time per set / frame to 3D p50 / p99 | Replay, sets / time per set / frame to 3D p50 / p99 |
  |---|---|---|---|
  | EVO-X2 | 1,800 / 3.1 / 3.3 | 3,600 / 5.7 / 5.9 / 7.5 / 8.4 | 3,600 / 5.6 / 5.8 / 7.0 / 7.8 |
  | Pro Max Slim | 1,200 / 2.3 / 2.5 | 3,600 / 5.6 / 5.8 / 7.6 / 8.4 | 1,799 / 5.6 / 5.7 / 8.5 / 9.4 |
  | Precision 7875 | 1,200 / 1.0 / 1.1 | 3,600 / 1.7 / 1.8 / 3.8 / 5.0 | 1,799 / 1.7 / 1.8 / 4.2 / 5.2 |
  | Pro Tower Plus (RTX A2000) | 1,200 / 2.7 / 2.9 | 3,600 / 6.9 / 7.2 / 9.1 / 10.2 | 1,800 / 6.9 / 7.2 / 10.9 / 12.1 |
  | Jetson AGX Orin | 1,800 / 3.9 / 4.1 | 3,600 / 10.1 / 10.5 / 13.6 / 14.9 | 3,600 / 10.0 / 10.3 / 13.5 / 14.8 |

  The times are `a8598ba`'s to within 0.1 ms at p50, except the Pro Tower Plus's replay, whose frame to 3D was 0.3 ms slower at p50 (its replay started at frame 1 this time, frame 2 before). The EVO-X2's and the Jetson's replays still match the offline tracking: 3.8 px in 2D and 4.2 mm in 3D at the median, 2 identity switches.

- At 4:14 PM on 22 November the Pro Tower Plus alone moved on to dev `008a673` from `a292ce5` (pull request 504, 18 November), with the cluster's campy copy. It brings `campy-cage` and the cage step after a recording (pull requests 515 and 516; [The cage, made by itself too](calibration.md#the-cage-made-by-itself-too)), with pull requests 500, 505–507 and 511–514. `campy-cage` is a new command, so campy was reinstalled in both of its environments, which import scikit-image 0.26.0, scipy 1.18.1 and OpenCV 5.0.0. It ran on request outside the computer's hours, once a check showed nothing running on it and its lock free. Its rig profile then turned the cage step on, `post: cage: {size: [18, 10]}` (the box is 18 × 10 inches), and its five experiment configs all load with it. Its lock stays pull request 513's: the checkout's (514) wasn't installed. No rig checks: in the tracking path only `campy-live-view` changed, with its camera-name check, which runs only with a cage made from the grid.
- At 1:52 AM on 27 November the Pro Tower Plus moved on to the tag `v2.9.0` (`7bd979f`) from `008a673`, under its lock in its test hours, and campy was reinstalled (`--no-deps`) in both of its environments, so each reports 2.9.0. The cluster's campy copy moved to the tag too. Since `008a673` only three pull requests changed code: 519 moved the rig lock to its own repository, [rig-lock](https://github.com/olinesn/rig-lock); 523 changed the version numbers; and 524 changed the options campy gives AMD's encoder. None of that is in this computer's recording or tracking path (Quick Sync and NVIDIA), so it ran no rig checks. Its five experiment configs load as before, with the cage step on. Its lock is no longer pull request 513's: since the evening of 22 November it has been rig-lock's `4857e0dbaa`, installed apart from campy.
- On 28 November four more machines moved on to the tag `v2.9.0` (`7bd979f`), each under its lock: the EVO-X2, the Jetson AGX Orin and the Windows 11 VM at 5:17 PM, and the Precision 7875 at 5:19 PM, as soon as the job ahead of it on its lock ended. They came from dev `a292ce5` (pull request 504, which changed only the rig lock and the panel's line for it), where they had been since the evening of 18 November, with the Pro Max Slim. campy was reinstalled (`--no-deps -e`) in each of their environments, so each reports 2.9.0 and has the new `campy-cage` command. Since `a292ce5` the code that changed is `campy-ephys templates` (pull request 500), the panel's **Live ephys** card only for an experiment that records a probe (506), `campy-cage` and the cage step (515 and 516: off unless a config turns it on, and no config on these four does), the rig lock's move to [rig-lock](https://github.com/olinesn/rig-lock) (519), the version numbers (523) and the options campy gives AMD's AMF encoder (524). None of that is in their recording or tracking path: they encode with NVIDIA, Quick Sync, VA-API or the Jetson's own encoder, never AMF, and `campy-live-view`'s camera-name check runs only with a cage made from the grid. So they ran no rig checks. On each, every module that imported before imports, and every config loads, as before; they were checked with the old code and then the new: the EVO-X2's five configs, the Jetson's two and the Precision's two (the VM has none). The checkouts' `bench/rig*.py` are gone; each machine's installed lock is unchanged, rig-lock's `4857e0dbaa` since 22 November. The Dell Pro Max Slim FCS1250 followed at 9:14 PM, once its panel (open since 24 November, holding its lock) was closed: its update had waited in line behind it. Its lock ended `RIG_CLEAN_BACKGROUND`, both of its environments report 2.9.0, and all 16 of its configs load, as before (15 experiment configs and its rig profile). On it, pull request 506 takes the **Live ephys** card off the photometry-only experiment's page, which records no probe; that is the panel's page only, not its recording or tracking, so it had no rig checks either. Every machine now runs 2.9.0. The [ChronicRecord run book](chronicrecord-run-book.html) says so (version 28).
- At 5:27 AM on 29 November the Pro Tower Plus alone moved on to dev `7329758` from the tag `v2.9.0` (`7bd979f`), under its lock in its test hours, and campy was reinstalled (`--no-deps`) in both of its environments; `campy-config check` passes its four configs. It brings pull request 543: campy marks its commands to the trigger Arduino, and the current `trigger.ino` then starts at once. The Pro Tower Plus's Arduino Nano ESP32 got that sketch at 4:55 AM, while pull request 543 was tried there ([Synchronization](sync.md)). A 20 s check recording with its 8 cameras at 60 fps, from its own campy: the start went out 1 ms after every camera was ready, the first frame came 18 ms after it, every camera from the trigger's first pulse, 31.1 s from start to end (41.8–42.2 s with the old start).
- At 10:02–10:04 PM on 29 November all six machines moved on to dev `fc77540` (pull request 586), each under its lock: the EVO-X2 and the Jetson AGX Orin at 10:02 PM, the Windows 11 VM, the Pro Max Slim and the Precision 7875 at 10:03–10:04 PM, and the Pro Tower Plus at 10:04 PM, in its test hours. The Pro Tower Plus came from dev `7329758`, the other five from the tag `v2.9.0` (`7bd979f`). campy was reinstalled (`--no-deps -e`) in each of their environments; it still reports 2.9.0, and on Linux it has a new command, `campy-linux-setup` (pull request 528). Since `v2.9.0` the code that changed is:
  - **recording:** how a restarted or failing ffmpeg's last frames and file are counted (553, 554), a disk error that stops the restart (557), a video with no frames no longer said to be readable (568), metadata and frame times kept whole when campy is killed or a write fails (552, 555, 558, 565, 566, 567), and a recording that would mix with an earlier one's files stops (559);
  - **the trigger:** campy marks its commands to the trigger Arduino, so the current `trigger.ino` starts at once (543); older and upstream sketches start as before;
  - **after a recording:** the copy step (530–536, 569–578, and `campy-session copycheck`, 583), square brackets in a recording's path (535, 537), and `campy-cage` about 40% faster with numba (538);
  - **live ephys:** the panel's **Live ephys** card's reader with one math thread (508), a multi-shank probe matched shank by shank (509), and the templates following the probe's drift (510). The card ends its threads before it ends (582).

  On each machine, every module that imported before imports, campy's live ephys modules included, and every config loads, as before. They were checked with the old code and then the new: the Pro Max Slim's sixteen configs, the Pro Tower Plus's six, the EVO-X2's five, and the Precision's and the Jetson's two each (the VM has none). The cluster's campy copy moved to `fc77540` too. These changes are in the recording path, so every machine then ran its rig checks again, at 10:09–10:22 PM, the same scripts as on 18 November (dev `f3297e1`):
  - **The Precision 7875, the Pro Max Slim, the Pro Tower Plus and the Jetson AGX Orin:** every frame recorded, none skipped, the same times as `f3297e1`'s within 0.3 ms. One run on each Dell saw some disk activity outside it (82–156 MB/s at 0.1–0.3 cores), so its lock called it contaminated; its times match the others'.
  - **The Windows 11 VM:** every frame saved, none dropped.
  - **The EVO-X2:** every frame recorded, but live tracking skipped a few sets in each run, which it never did on 18 November: 1, 2 and 3 of 1,800, 3,600 and 3,600 (one camera, three cameras, the replay), then 2, 1 and 9 on a second try. Each is one stall of 40–136 ms, mostly in inference on its integrated GPU. The same checks with `f3297e1`'s code skipped 6, 0 and 3, so the stalls come from this computer, not from campy's new code. Since 18 November it has restarted (19 November), had Wine installed with newer Mesa graphics drivers (19 November), a desktop signed in (since 23 November) and a newer kernel installed but not yet started (25 November); its tracking environment is the same. After a restart at 10:27 PM (which also started the newer kernel, 7.0.0-44), its checks at 10:28–10:32 PM recorded every frame and skipped none, with the same times as `f3297e1`'s within 0.1 ms. So the stalls came from the state it had been running in since 19 November, when Wine and the new graphics drivers were installed without a restart after them, and the restart cleared it.
- At 2:36 AM on 30 November all six machines moved on to dev `65dc474` (pull request 600) from `fc77540`, each under its lock: the Pro Tower Plus in its test hours, the Precision 7875 as soon as its lock was free. The cluster's campy copy moved with them. campy was reinstalled (`--no-deps -e`) in each of their environments, and it still reports 2.9.0. Since `fc77540` the code that changed is:
  - **Python:** campy needs Python 3.12 or newer (587). Every environment with campy on these machines is already 3.12.
  - **recording:** with `cameraReconnect`, each frame's trigger pulse is now worked out on the computer's clock, so a camera plugged back in numbers its first frame right even when the other cameras' frames are backed up (593). That runs on every frame.
  - **Ctrl-C:** the panel, `campy-watch` and `campy-ephys serve` stop as they should on Python 3.13 and newer, not with an error (598, 600). On these machines' Python 3.12 nothing changes.
  - **after a recording:** `campy-session copycheck` says when its `--to` folder isn't there (596).

  On each machine, every module that imported before still imports, `campy-watch`'s included, and every config still loads. They were checked with the old code and then the new: the Pro Max Slim's sixteen configs, the Pro Tower Plus's six, the EVO-X2's five, and the Precision's and the Jetson's two each (the VM has none). Each lock ended `RIG_CLEAN`, or on the Pro Tower Plus `RIG_CLEAN_BACKGROUND`. Pull request 593 is in the recording path, so every machine then ran its rig checks again, at 2:40–2:59 AM, the same scripts as on 29 November:
  - **The Pro Max Slim, the Precision 7875, the Pro Tower Plus, the EVO-X2 and the Jetson AGX Orin:** every frame recorded, none skipped. Tracking started at frame 1 in every run on the Pro Max Slim and the EVO-X2, and in the one- and three-camera runs on the Precision and the Pro Tower Plus; their replays started at frame 2 (at `fc77540`, 3 and 2). Their times are `fc77540`'s within 0.2 ms at p50, with one exception: the Pro Tower Plus's replay was 0.4–0.5 ms slower from frame to keypoints and to 3D, with its inference and 3D step alone the same. Its security software was busy during all three of its runs (up to 108 MB/s of disk), and its lock called them `RIG_CLEAN_BACKGROUND`. The Precision's waited for another job on its GPUs and ran at 2:53–2:59 AM. The EVO-X2's replay still matches the offline tracking: 3.8 px in 2D and 4.2 mm in 3D at the median.
  - **The Windows 11 VM:** every frame saved, none dropped.
- At 3:27 PM on 30 November all six machines moved on to dev `d302b23` (pull request 608) from `65dc474` (the Pro Max Slim from `e496336`, which it already ran), each under its lock but the Pro Tower Plus. Outside its test hours its lock refused the update, and on request it was updated directly at 3:28 PM, with nothing running and nobody signed in. The cluster's campy copy moved with them. campy was reinstalled (`--no-deps -e`) in each of their environments, and it still reports 2.9.0. Since `65dc474` the code that changed is:
  - **the end of a recording:** when a camera system doesn't close as `campy-acquire` ends (Spinnaker's -1004 after a camera that stuck on USB as it was plugged back in), `campy-acquire` ends with its own exit code and says so, where it used to crash with exit code 134 after the recording was saved (608).
  - **operant boxes:** `campy-box` hears the board's last lines before closing it, so the last reward's pulse is logged (605).
  - **after a recording:** `campy-session copycheck` makes its own folder inside `--to` for its copies, and removes it after (602).

  On each machine, every module that imported before still imports, `campy-box`'s and the copy check's included, and every config still loads. They were checked with the old code and then the new: the Pro Max Slim's sixteen configs, the Pro Tower Plus's six, the EVO-X2's five, and the Precision's and the Jetson's two each (the VM has none). Each lock ended `RIG_CLEAN`, or on the VM `RIG_CLEAN_BACKGROUND` (its security software). The rig checks weren't run again: none of these changes is in the path of a recording's frames or of live tracking.

- At 9:18 PM on 30 November all six machines moved on to dev `9dddb4b` (pull request 620) from `d302b23`, each under its lock. The Pro Tower Plus was inside its test hours, with nothing running and nobody signed in. The cluster's campy copy moved with them. campy was reinstalled (`--no-deps -e`) in each of their environments, and it still reports 2.9.0. Since `d302b23` the code that changed is:
  - **camera names:** without `cameraSerials`, `campy-acquire` gives each camera name the camera (by serial number) it had at the last recording on that computer, and says loudly when the driver's order changed (616, 621; [Configs](configs.md#names-that-follow-the-cameras-serial-numbers)). Every machine with cameras pins `cameraSerials` in its rig profile, the GMKtec EVO-X2's since that evening, so on these machines the names don't change: each start prints one more line, `Camera names by serial number (cameraSerials): ...`, and session.json says `namedBy: cameraSerials` for each camera. The Precision's emulated-camera config isn't remembered either.
  - **the ChronicRecord Pico:** a `stop --now` after a `stop` ends the session at once, from the command line or the panel's Stop (612).
  - **after a recording:** the copy check says how a copy that printed nothing ended (617).

  On each machine, every module that imported before still imports, the new `campy.cameranames` included, and every config still loads. They were checked with the old code and then the new: the Pro Max Slim's sixteen configs, the Pro Tower Plus's six, the EVO-X2's five, and the Precision's and the Jetson's two each (the VM has none). The EVO-X2's, the Jetson's and the Precision's locks ended `RIG_CLEAN`, the Pro Max Slim's and the Pro Tower Plus's `RIG_CLEAN_BACKGROUND` (their security software), and the VM's `RIG_CONTAMINATED` for one look of 65 MB/s of disk outside the job, which doesn't matter for an update. None of these changes is in the path of a recording's frames or of live tracking (the camera names are chosen before the cameras open), but on request every machine ran its rig checks again, at 9:22–9:26 PM, the same scripts as at 2:40 AM. Every run was `RIG_CLEAN`, but the Pro Max Slim's one-camera check, `RIG_CLEAN_BACKGROUND` (its security software):
  - **The Pro Max Slim, the Precision 7875, the Pro Tower Plus, the EVO-X2 and the Jetson AGX Orin:** every frame recorded, none skipped or misaligned. Tracking started at frame 1 in every one- and three-camera run and in the EVO-X2's replay; the other replays started at frame 2 (the Pro Max Slim's started at frame 1 at `65dc474`). Their times are `65dc474`'s within 0.1 ms at p50, with one exception: the Precision 7875's replay was 0.1 ms slower at p50 and 0.3 ms at p99, from frame to keypoints and to 3D, with its inference the same and its 3D step alone 0.03 ms slower at p50.
  - **The Windows 11 VM:** every frame saved, none dropped.
- At 1:39–1:41 AM on 3 December the Pro Max Slim, the Pro Tower Plus, the EVO-X2 and the Jetson AGX Orin moved on to campy 2.10.0rc1, the pre-release (the tag `v2.10.0rc1`, `50ec173`, pull request 647), each under its lock: the Pro Max Slim from dev `05d770a`, the others from `9dddb4b`. The Pro Tower Plus was inside its test hours, with nothing running and nobody signed in. The cluster's campy copy moved with them. The Windows 11 VM moved on to it at 1:54 AM, after a restart at 1:53 AM that its lock needed (an earlier job's ffmpeg there could no longer be ended); it has no configs, so it had no encoder check. The Precision 7875 wasn't updated: it is being reinstalled as a Proxmox host. campy was reinstalled (`--no-deps -e`) in each machine's environments, and every one now reports 2.10.0rc1 and has the new `campy-encode-check` command. Since `9dddb4b` the code that changed is:
  - **recording:** every video is tagged with how its colours were made, BT.601's matrix with sRGB's primaries and transfer and its range, and a colour camera's Bayer frames go through RGB first (633). Mono video, which is all these machines record, decodes to the same pixels as before.
  - **the launch check:** a camera recording full range (`colorRange: "full"`) WARNs until `campy-encode-check` has checked that computer's encoder and ffmpeg in full range, and FAILs if that check failed (639; [Installing](install.md)).
  - **cameras of different sizes:** `campy-live` tracks them in one set, `campy-live-view` shows each whole, `campy-cage` checks pictures only against calibrations of their size, and `campy-encode-sweep` measures each frame shape (640, 641, 646). Every camera on these machines is one size, so nothing changes for them.
  - **FLIR cameras through Aravis** instead of Spinnaker, when a profile asks for it (`flirBackend: "aravis"`; 643, 645), and `campy-flir-reset` without Spinnaker (644). No profile on these machines asks for it.

  On each machine, every module that imported before still imports, the new `campy.encodecheck` included, and every config still loads. They were checked with the old code and then the new: the Pro Max Slim's sixteen configs, the Pro Tower Plus's six, the EVO-X2's five and the Jetson's two. Each lock ended `RIG_CLEAN`, or on the two Dells `RIG_CLEAN_BACKGROUND` (their security software). Then, under the same lock, `campy-encode-check --config` ran on every config of each machine, in the environment that records. Every check passed:

  | Machine | Encoder (mono, `gray` to `yuv420p`) | Configs | Full range: largest error | Limited range: largest error |
  |---|---|---|---|---|
  | Pro Max Slim | Quick Sync H.265 (`hevc_qsv`), ffmpeg 8.1.3 | 16 | 0.0 levels | 1.0 |
  | Pro Tower Plus | Quick Sync AV1 (`av1_qsv`), ffmpeg 8.1.3 | 6 | 0.0 | 2.0 |
  | EVO-X2 | VA-API H.264 (`h264_vaapi`) | 5 | 0.5 | 1.0 |
  | Jetson AGX Orin | its own H.265 encoder (`nvv4l2h265enc`) | 2 | 0.0 | (always full range) |

  Each of these four had already been checked by hand on 1 December, so each launch check's range line read OK before and after (the date of its check moved to 3 December). These changes are in the recording and live-tracking paths, so every machine then ran its rig checks again, at 1:40–1:44 AM, the same scripts as on 30 November (dev `9dddb4b`). Every frame was recorded, and no set skipped or misaligned. Each run was `RIG_CLEAN`, but for the Pro Max Slim's one- and three-camera checks and the Pro Tower Plus's one-camera check, `RIG_CLEAN_BACKGROUND` (their security software, one to four looks). Latency p50 / inference p50 / to 3D p50 / to 3D p99, in ms:

  | Machine | One camera | Three cameras | Three-camera replay | Against `9dddb4b` at p50 |
  |---|---|---|---|---|
  | Pro Max Slim | 3.3 / 2.3 | 6.8 / 5.6 / 7.6 / 8.5 | 7.8 / 5.6 / 8.7 / 9.7 | within 0.1 ms, but the replay's step to 3D: 0.14 ms slower (0.4 at p99) |
  | Pro Tower Plus | 3.7 / 2.7 | 8.1 / 6.8 / 9.0 / 10.1 | 9.7 / 6.9 / 10.6 / 11.9 | within 0.1 ms, but the replay: 0.3–0.4 ms faster |
  | EVO-X2 | 3.5 / 3.1 | 6.6 / 5.7 / 7.5 / 8.3 | 6.3 / 5.6 / 7.1 / 8.1 | within 0.1 ms |
  | Jetson AGX Orin | 4.7 / 4.0 | 11.3 / 10.2 / 13.7 / 15.2 | 11.4 / 10.1 / 13.6 / 14.8 | within 0.1 ms |

  Tracking started at frame 1 in every run but the Pro Max Slim's replay, which started at frame 2, as at `9dddb4b`. Each was one run; the two replay differences are within what these machines have shown between runs before.
  The Windows 11 VM's recording checks recorded nothing: Quick Sync couldn't open (`Error creating a MFX session: -9`), because the VM came back from its restart without a graphics card: its Arc Pro B50 is now used for other work. Windows lists only its basic display adapter. So the VM has no hardware encoder for now, and no recording checks on 2.10.0rc1.
- At 2:45 PM on 3 December the Pro Tower Plus alone moved on to dev `5c9e8c0` (pull request 652) from the tag `v2.10.0rc1`. It was outside its test hours, so on request it was updated directly, not under its lock, with nothing of campy's, no camera program and no SpikeGLX running, and the lock free. campy wasn't reinstalled: `setup.py` didn't change, and it still reports 2.10.0rc1. Since the tag the code that changed is the panel's animal count, entered at each start (652), the frame count after a recording no longer held by an ffmpeg that hangs silent (658), the copy check on Windows (651) and SpikeGLX's remembered data folder (650). Every module that imported before still imports, and all six configs load with the old code and the new. None of these is in the path of a recording's frames or of live tracking, so the rig checks weren't run again. The animal count shows on the panel once the panel is closed and opened again.

- On 5 December the Pro Max Slim, the Pro Tower Plus, the EVO-X2, the Jetson AGX Orin and the Windows 11 VM moved on to dev `73e059b` (pull request 669), at 3:12–3:20 PM. Each went under its lock but the Pro Tower Plus: it was outside its test hours, so on request it was updated directly, with nothing of campy's, no camera program and no SpikeGLX running, and its lock free. The Pro Max Slim came from dev `073db59`, which another update had put there minutes before; the Pro Tower Plus came from `5c9e8c0`, the others from the tag `v2.10.0rc1`. The cluster's campy copy moved with them; the Precision 7875 is still being reinstalled. campy was reinstalled (`--no-deps -e`) in each machine's environments and still reports 2.10.0rc1. Dev now needs the `aravis-cameras` package (0.1.4), which went in beside it from a wheel built from its `v0.1.4` tag, as these machines have no GitHub access. Since the tag the code that changed is:
  - **the launch check:** `campy-encode-check`'s results name the graphics driver they were made with, so a driver update WARNs until the check is run again, as an ffmpeg update does (668). Results saved before name no driver, so each full-range camera WARNed until the check ran again (below).
  - **live tracking with 3D:** `campy-session` asks `campy-live` for one detection more than there are animals (656), and a mouse found twice no longer takes two identities at the start (662).
  - **the panel:** switches for live tracking, photometry, the probe and video (653–657), alerts for sessions with no cameras (660), and the number of animals entered at each start (652).
  - **after a recording:** an ffmpeg that hangs silent no longer holds the frame count open (658); the copy check on Windows (651); SpikeGLX's remembered data folder (650).
  - **FLIR cameras through Aravis** (666, 667, 669). No profile on these machines asks for it.

  On each machine, every module that imported before still imports, `campy.usbwin` and `campy.flirreset` included, and every config still loads, with the old code and then the new: the Pro Max Slim's sixteen configs, the Pro Tower Plus's six, the EVO-X2's five and the Jetson's two (the VM has none). Each lock ended `RIG_CLEAN`. Then `campy-encode-check --config` ran on every config of each machine, in the environment that records. Before it, each launch check's range line WARNed, as expected: the results it had named no driver. Every check passed, and after it every line read OK:

  | Machine | Encoder (mono, `gray` to `yuv420p`) | Configs | Full range: largest error | Limited range: largest error | Driver now recorded |
  |---|---|---|---|---|---|
  | Pro Max Slim | Quick Sync H.265 (`hevc_qsv`), ffmpeg 8.1.3 | 16 | 0.0 levels | 1.0 | Intel Graphics 32.0.101.9150 |
  | Pro Tower Plus | Quick Sync AV1 (`av1_qsv`), ffmpeg 8.1.3 | 6 | 0.0 | 2.0 | Intel Graphics 32.0.101.8991 |
  | EVO-X2 | VA-API H.264 (`h264_vaapi`), ffmpeg 6.1.1 | 5 | 0.5 | 1.0 | kernel 7.0.0-44, intel-media-va-driver 24.1.0, mesa-va-drivers 25.2.8 |
  | Jetson AGX Orin | its own H.265 encoder (`nvv4l2h265enc`), ffmpeg 6.1.1 | 2 | 0.0 | (always full range) | L4T R39, revision 2.1 |

  The changes to live tracking with 3D (656, 662) are in its path, so on request the machines ran their rig checks again at 3:23–3:30 PM, the same scripts as at the tag. Every frame was recorded, no set skipped or misaligned, and each run was `RIG_CLEAN`. Latency p50 / inference p50 / to 3D p50 / to 3D p99, in ms:

  | Machine | One camera | Three cameras | Three-camera replay | Against `v2.10.0rc1` at p50 |
  |---|---|---|---|---|
  | Pro Max Slim | 3.3 / 2.3 | 6.8 / 5.6 / 7.6 / 8.4 | 7.8 / 5.6 / 8.6 / 9.8 | within 0.1 ms, but the replay's step to 3D: 0.11 ms faster |
  | EVO-X2 | 3.5 / 3.1 | 6.6 / 5.7 / 7.5 / 8.3 | 6.3 / 5.6 / 7.0 / 7.8 | within 0.03 ms |
  | Pro Tower Plus | 3.7 / 2.7 | 8.1 / 6.8 / 9.0 / 10.1 | 10.1 / 6.9 / 10.9 / 12.1 | within 0.05 ms, but the replay: 0.4 ms slower (inference the same) |
  | Jetson AGX Orin | 4.7 / 4.0 | 11.3 / 10.2 / 13.8 / 15.2 | 11.4 / 10.1 / 13.6 / 14.8 | within 0.05 ms |

  Tracking started at frame 1 in every run but the Pro Max Slim's replay, which started at frame 2, as at the tag (the Jetson's script doesn't look). Each was one run. The Pro Tower Plus's lock refuses tests outside its hours (6 PM to 9 AM), so on request its hours were widened to the whole day for these checks alone, which still went through its lock, at 3:52–3:55 PM, and then put back as they were. Its replay was 0.4 ms slower at p50 than at the tag, from frame to keypoints and to 3D, with its inference the same. At the tag the same replay had been 0.3–0.4 ms faster than at `9dddb4b`, so this one is back where it was then. Its desktop session, signed in but idle, had 19 programs on the graphics card this time against 2 at the tag, and the card's median clock was 1,665 MHz against 1,717.
- At 4:01–4:02 PM on 5 December the Pro Max Slim, the EVO-X2, the Jetson AGX Orin and the Windows 11 VM moved on to dev `0c66d55` (pull request 673) from `73e059b`, each under its lock; the Pro Tower Plus followed at 4:37 PM, outside its test hours on request, under its lock with its hours widened to the whole day for the update alone and then put back as they were. The cluster's campy copy moved with them. The one code change is in `campy/cameras/flir.py` (672): through Spinnaker, a FLIR camera that refuses its trigger, pixel format, exposure, gain, buffers or its frame-number and timestamp chunks now records nothing, and campy says why, where before it recorded anyway, out of step or in the wrong format, and only logged the failure. `setup.py` didn't change, so campy wasn't reinstalled, and it still reports 2.10.0rc1. On each machine every module that imported before still imports, `campy.cameras.flir` included where Spinnaker is installed, and every config still loads, with the old code and the new. Each lock ended `RIG_CLEAN`. Pull request 672 itself recorded eight cameras through Spinnaker, every frame.

  On request the four camera machines then ran their rig checks again, the same scripts as at `73e059b`: the Pro Max Slim, the EVO-X2 and the Jetson by 4:48 PM, the Pro Tower Plus at 4:48–4:51 PM, outside its test hours on request, under its lock with its hours widened for the checks alone and then put back as they were. Every frame was recorded, no set skipped or misaligned in any final run, and tracking started at frame 1 in every run, the Pro Max Slim's replay included (it started at frame 2 at `73e059b`, and now tracks 1,800 sets against 1,799). Latency p50 / inference p50 / to 3D p50 / to 3D p99, in ms:

  | Machine | One camera | Three cameras | Three-camera replay | Against `73e059b` at p50 |
  |---|---|---|---|---|
  | Pro Max Slim | 3.3 / 2.3 | 6.8 / 5.6 / 7.6 / 8.5 | 7.8 / 5.6 / 8.6 / 10.1 | within 0.03 ms (the replay's p99 0.3–0.4 ms higher) |
  | EVO-X2 | 3.5 / 3.1 | 6.6 / 5.7 / 7.5 / 8.3 | 6.3 / 5.6 / 7.0 / 7.8 | within 0.05 ms |
  | Pro Tower Plus | 3.7 / 2.7 | 8.2 / 6.9 / 9.0 / 10.1 | 10.1 / 6.9 / 10.9 / 12.1 | within 0.1 ms |
  | Jetson AGX Orin | 4.7 / 4.0 | 11.3 / 10.2 / 13.7 / 15.2 | 11.4 / 10.0 / 13.6 / 14.8 | within 0.05 ms |

  Each lock ended `RIG_CLEAN`, but the Pro Tower Plus's three-camera run, which ended `RIG_CLEAN_BACKGROUND`: its security agent went above the limits for one 2-second look of 31. The EVO-X2's first one-camera run skipped 2 of 1,800 sets partway through (its slowest set 5.7 ms, `RIG_CLEAN`); run again, it skipped none. Each check was one run.
- At 5:29–5:31 PM on 7 December the Pro Max Slim, the EVO-X2 and the Jetson AGX Orin moved on to campy 2.10.0rc2, the pre-release (the tag `v2.10.0rc2`, `b14d6ff`, pull request 674), from dev `0c66d55`, each under its lock (the Jetson's after another job's turn); the Pro Tower Plus followed at 6:02 PM, when its test hours began, under its lock. The cluster's campy copy moved with them. The Windows 11 VM stays on `0c66d55`: it didn't answer on the network. campy was reinstalled (`--no-deps -e`) in each machine's environments, and every one now reports 2.10.0rc2 and has the new `campy-aim` command. Since `0c66d55` the one change to the code is `campy-aim` (675; [Aiming and focusing the cameras](aim.md)): it shows a rig's cameras live, without recording, to aim and focus them and set their gain, and can save the gains into the config. For it, each camera library can read and change a camera's gain while it runs, the emulated camera brightens its clip by a gain `campy-aim` changes (its frames are as before otherwise), and a FLIR camera on Aravis words its free-running rate as one on Spinnaker does.

  On each machine every module that imported before still imports, and `campy.aim` and `campy.configedit` import in every environment (`campy.aimqt` too, checked on the Windows machines). Every config still loads, with the old code and the new: the Pro Max Slim's sixteen, the Pro Tower Plus's six, the EVO-X2's five and the Jetson's two. Each launch check's colour-range line still reads OK. Each lock ended `RIG_CLEAN`, or on the two Dells `RIG_CLEAN_BACKGROUND` (their security software).

  On request the four camera machines then ran their rig checks again, the same scripts as at `0c66d55`: the Pro Max Slim, the EVO-X2 and the Jetson at 5:43–5:47 PM, the Pro Tower Plus at 6:03–6:06 PM, right after its update, and its one-camera check again at 6:08 and 6:11 PM. Every frame was recorded, and no set skipped or misaligned. Latency p50 / inference p50 / to 3D p50 / to 3D p99, in ms:

  | Machine | One camera | Three cameras | Three-camera replay | Against `0c66d55` at p50 |
  |---|---|---|---|---|
  | Pro Max Slim | 3.3 / 2.3 | 6.7 / 5.6 / 7.5 / 8.6 | 7.8 / 5.6 / 8.5 / 9.8 | within 0.03 ms (the replay's p99 to 3D 0.3 ms lower) |
  | EVO-X2 | 3.5 / 3.1 | 6.6 / 5.7 / 7.5 / 8.4 | 6.2 / 5.6 / 7.0 / 7.8 | within 0.07 ms |
  | Pro Tower Plus | 3.7 / 2.8 | 8.1 / 6.8 / 9.0 / 10.0 | 10.2 / 6.9 / 11.1 / 12.5 | within 0.1 ms, but the replay's step to 3D: 0.13 ms slower (0.3 at p99) |
  | Jetson AGX Orin | 4.7 / 4.0 | 11.3 / 10.2 / 13.7 / 15.1 | 11.4 / 10.1 / 13.6 / 14.9 | within 0.08 ms |

  Tracking started at frame 1 in every run but the two Dells' replays, which started at frame 2 (1,799 sets): the Pro Max Slim's had at every version before `0c66d55`, the Pro Tower Plus's hadn't (the Jetson's script doesn't look). The replay feeds recorded clips straight to `campy-live`, whose code this release doesn't change, so where it starts is start-up timing. The locks ended `RIG_CLEAN` on the EVO-X2 and the Jetson, and `RIG_CLEAN_BACKGROUND` on the two Dells, whose security agent went above the limits in 1 to 4 looks of each run. The Pro Tower Plus's first two one-camera runs ended `RIG_CONTAMINATED`, its security agent above the limits for 5 looks in a row (4 are allowed), with the same times as the third, `RIG_CLEAN_BACKGROUND`, run in the table (within 0.03 ms at p50). Each other check was one run.

- At 9:07 PM on 7 December the EVO-X2, the Jetson AGX Orin and the Pro Tower Plus moved on to campy 2.10.0, the release (the tag `v2.10.0`, `e35600b`, pull request 685), from the tag `v2.10.0rc2`, each under its lock with nothing running. The Pro Max Slim followed at 9:18 PM, once the window of a switch check that had ended at 6:21 PM (pull request 684), and the simulated SpikeGLX it had opened, were closed. The cluster's campy copy moved with them. The Windows 11 VM stays on `0c66d55`: it wasn't moved to 2.10.0rc2 either. campy was reinstalled (`--no-deps -e`) in each machine's environments, and every one now reports 2.10.0. Since 2.10.0rc2 the code changes only in `campy-aim` (677, 679: eight Blackfly S on Windows through Spinnaker, and Aravis on Windows showing frames from its first second), so recording and live tracking are as checked on 2.10.0rc2 above, and there were no rig checks.

  On each machine every module that imported before still imports, and every config still loads, with the old code and the new: the Pro Max Slim's sixteen, the Pro Tower Plus's six, the EVO-X2's five and the Jetson's two. Each launch check's colour-range line still reads OK. Each lock ended `RIG_CLEAN`, or on the Pro Tower Plus `RIG_CLEAN_BACKGROUND` (its security software, in 1 look).

- At 5:00–5:02 AM on 8 December the EVO-X2, the Jetson AGX Orin, the Pro Tower Plus (in its test hours) and the Pro Max Slim moved on to campy 2.10.2, the release (the tag `v2.10.2`, `5a551f4`, pull request 702), from the tag `v2.10.0`, each under its lock with nothing running. 2.10.1 was skipped on the rigs. The cluster's campy copy moved with them. The Windows 11 VM stays on `0c66d55`. campy was reinstalled (`--no-deps -e`) in each machine's environments, and every one now reports 2.10.2. What came in since 2.10.0:
  - **A camera unplugged mid-recording rejoins it again** (701). In 2.10.0 and 2.10.1, `cameraReconnect` never took a FLIR camera on Spinnaker back ([Alerts](alerts.md)), so every rig had this fault until this update.
  - **campy-rules' frame match** moves only when 3 sets in a row agree (700), so a computer hold-up no longer moves it.
  - **New users' first runs** (2.10.1: 686, 688, 690–695): one plain line where a traceback was, camera names remembered by serial without the `!!` frame for one camera, and the launch check catching a remembered camera that isn't plugged in.
  - **The devices' watch** no longer calls a just-started SpikeGLX run stopped (680).

  Recording with this code was checked on the EVO-X2's three Blackfly S on 8 December (2.10.1, then 701 with a camera reset over USB twice: [Alerts](alerts.md)); not on the other machines' cameras.

  On each machine every module that imported before still imports, and every config still loads, with the old code and the new: the Pro Max Slim's sixteen, the Pro Tower Plus's six, the EVO-X2's five and the Jetson's two. Each launch check's colour-range line still reads OK. Each lock ended `RIG_CLEAN`.

  On request the four camera machines then ran their rig checks at 5:09–5:13 AM, the same scripts as at 2.10.0rc2, each under its lock. `campy-live`'s code is unchanged since 2.10.0, but the recording path changed (2.10.1's camera names and launch check, 701's buffer setup). Every frame was recorded, and no set skipped or misaligned. Latency p50 / inference p50 / to 3D p50 / to 3D p99, in ms:

  | Machine | One camera | Three cameras | Three-camera replay | Against 2.10.0rc2 at p50 |
  |---|---|---|---|---|
  | Pro Max Slim | 3.3 / 2.3 | 6.8 / 5.6 / 7.6 / 8.4 | 7.8 / 5.6 / 8.5 / 9.3 | within 0.05 ms (the replay's p99 to 3D 0.5 ms lower) |
  | EVO-X2 | 3.5 / 3.1 | 6.6 / 5.7 / 7.5 / 8.4 | 6.3 / 5.6 / 7.0 / 7.8 | within 0.02 ms |
  | Pro Tower Plus | 3.7 / 2.7 | 8.2 / 6.9 / 9.1 / 10.2 | 9.3 / 6.9 / 10.2 / 11.8 | within 0.15 ms, but the replay 0.9 ms faster (inference the same) |
  | Jetson AGX Orin | 4.7 / 4.0 | 11.3 / 10.2 / 13.7 / 15.0 | 11.4 / 10.1 / 13.6 / 14.8 | within 0.05 ms |

  The Pro Tower Plus's replay was its fastest yet: its step to 3D had been 10.6 to 11.1 ms at p50 since 29 November. Its inference is the same, and `campy-live`'s code didn't change, so this is the machine, not campy, in one run. Its replay started tracking at frame 1 this time (1,800 sets), where at 2.10.0rc2 it started at frame 2; the Pro Max Slim's started at frame 2, as at 2.10.0rc2. Every other run started at frame 1. The locks ended `RIG_CLEAN` on the EVO-X2 and the Jetson, and on the two Dells `RIG_CLEAN` or `RIG_CLEAN_BACKGROUND` (their security agent above the limits in 1 to 6 looks of a run). Each check was one run.

## Four cameras on the Pro Max Slim (26 October 2026)

A fourth FLIR camera joined the Pro Max Slim's three, on the same trigger. `campy-session` recorded the four at 30 fps for 10 minutes, twice with 3 mice in the cage and four times with 5, while `campy-live` tracked them in 3D with a new 4-camera calibration and `campy-live-view` showed it. Defaults of 2.2.0rc1 (fixed crops, CUDA graphs, TensorRT); every camera kept all 18,000 of its frames each time. Times in ms, median / p99:

| 4 cameras, 30 fps, 10 min | Sets tracked | Inference | Frame to 3D | 3D alone |
|---|---|---|---|---|
| Run 1, 3 mice (`RIG_CLEAN`) | 17,999 of 18,000 (1 skipped at the start) | 5.2 / 6.7 | 8.2 / 10.3 | 1.2 / 2.1 |
| Run 2, 3 mice | 18,000 of 18,000 | 5.2 / 6.7 | 8.3 / 10.4 | 1.3 / 2.2 |
| Run 3, 5 mice (a load sighting only after the recording, in the remux) | 18,000 of 18,000 | 7.3 / 8.9 | 10.9 / 13.0 | 1.7 / 2.5 |
| Run 4, 5 mice (the same) | 18,000 of 18,000 | 7.3 / 9.3 | 11.0 / 13.2 | 1.7 / 2.5 |
| Run 5, 5 mice (another program wrote up to 442 MB/s to disk for a minute) | 18,000 of 18,000 | 7.3 / 8.8 | 10.9 / 12.9 | 1.7 / 2.5 |
| Run 6, 5 mice (other programs used 2–3 CPU cores twice) | 18,000 of 18,000 | 7.3 / 13.3 | 11.4 / 17.6 | 2.1 / 2.8 |
| 4 emulated cameras, 60 fps, 5 mice (`RIG_CLEAN`) | 3,593 of 3,600 (4 skipped in the first 10 s) | 7.2 / 7.9 | 10.0 / 11.2 | 1.2 / 1.9 |

With 5 mice, each camera found all 5 in 69–92% of its frames, and all 5 had a 3D pose in 92.7–95.4% of the sets, 4 in 4.6–7.1%, and never fewer than 3 (at most 0.3% of the sets); with 3 mice, all 3 had one in 99.6–99.7%. A mouse needs only two of the four cameras for its 3D pose, which is how 3D finds all 5 more often than any one camera does. Run 6 shows what other programs on the computer cost: its 99th percentile rose by about 4.5 ms while its median moved 0.5 ms, and nothing was skipped. One more start, between runs 5 and 6, failed in its first seconds: every camera's Quick Sync encoder refused to open, and 40 s later the next start worked. Since pull request 217, campy starts such an ffmpeg again on its own ([Troubleshooting](troubleshooting.md)). In runs 1 and 2, where the 2D allowed a sure match in all four cameras, `campy-live` grouped the same detections into each mouse 99.4% of the time (`bench/pose3d_live_log.py`). Its 3D poses reprojected within 3.3–3.8 px at the median. The 60 fps row records 4 emulated cameras with Quick Sync, playing a 5-mouse recording. With 3 cameras the same check gives 5.5 / 5.7 and 7.7 / 8.6 ms.

### How well those runs tracked, and where they failed (evaluated 27 October)

The six good runs above were copied off the Pro Max Slim and looked at set by set: `campy-live`'s log, the camera frame times, and SLEAP run again afterwards on the same videos (`campy-infer --exact`: sleap-nn's own layer in fp32, on an A100, same two models). The same 3D step (`campy/pose3d.py`) was then run over those offline predictions, so live and offline differ only in the 2D. Median / p90 where two numbers are given:

| 10 min, 4 cameras | Run 1 (3 mice) | Run 2 (3 mice) | Run 3 (5) | Run 4 (5) | Run 5 (5) | Run 6 (5) |
|---|---|---|---|---|---|---|
| Each camera found every mouse, % of frames (lowest–highest camera) | 91–99 | 93–99 | 80–90 | 75–86 | 69–92 | 70–82 |
| Every mouse with a 3D pose, live, % of sets | 99.6 | 99.7 | 92.7 | 94.1 | 95.4 | 92.9 |
| The same, not counting 3D poses far outside the cage | 99.5 | 99.6 | 91.6 | 93.1 | 94.4 | 87.6 |
| The same from offline SLEAP | 99.5 | 99.6 | 91.2 | 92.9 | 94.3 | 88.0 |
| 3D poses far outside the cage (of all the mice's 3D poses) | 0.02% | 0.04% | 0.25% | 0.23% | 0.22% | 1.1% |
| Identity switches not undone within 1 s | 4 | 0 | 13 | 21 | 9 | 31 |
| Reprojection error of the 3D poses, px (every node, as logged; the 3.3–3.8 px above counts only well-scored nodes) | 3.8 / 9.6 | 4.4 / 12.0 | 4.4 / 14.7 | 4.7 / 16.5 | 4.1 / 13.5 | 5.1 / 19.6 |

- **Tracking live lost nothing against SLEAP afterwards.** Offline, each camera found the same mice in all but 0.2–2% of its detections. The keypoints were 0.2–0.5 px apart at the median (p90 3–5 px: offline reads the H.265 video, live the camera's own frames, and live runs in fp16), the 3D poses 0.7–1.1 mm apart, and every mouse had a 3D pose in as many sets, within 0.6 points. So with these models the limits are the models and the camera views, not doing it live.
- **Most failures are mice piled together.** In this cage, about 26 × 22 cm, 5 mice are rarely apart: a mouse's nearest neighbour was 6–7 cm away at the median. When two or more lie against or on top of each other, three of the four cameras often find one mouse where there are two. The 3D step then has too few detections to go round, and identities swap. In run 6, the worst, they often lay piled along one wall: each camera found all 5 in only 70–82% of its frames, and identities switched 31 times.
- **Some 3D poses are impossible.** When a camera's detection is grouped with another mouse's detections in the other cameras, the triangulated point can land far from the cage, up to metres away, often with a reprojection error under 25 px. That happened to 0.2–1.1% of the mice's 3D poses with 5 mice, mostly ones seen by only 2 or 3 cameras (3–10% of 2-camera poses). Counting those as not found, every mouse had a 3D pose in 87.6–94.4% of the sets with 5 mice, not 92.7–95.4%. Most last 1–3 sets (up to 40 in run 6). A rule for closed-loop outputs that asks where a mouse is would take them as real.
- **Why the views can be confused.** All four cameras look into the cage from the same side, so their views of it are close: seen from the cage, the angle between two cameras is 11–41° (11° between Camera0 and Camera2). Two mice at different depths along nearly the same line of sight look alike to all four.
- **Most of the missed piled mice can be seen.** 20 sets were picked at random from the failed ones of the four 5-mouse runs (fewer than 5 mice with a 3D pose in the cage, and some camera finding fewer than 5: 6–12% of each run's sets), and all four views of each were looked at by eye on 28 October. In 9 the missing mouse was clearly visible in two cameras or more, and in 4 more partly visible (a head or half a body). In 6 it was hidden in at least three of the four views, under or behind another mouse. In 1, enough cameras found it and the 3D step lost it. So a model trained on more piles could find about two in three of them, and the rest need a camera looking from another side. Also seen: a second detection on a lone mouse (3 sets, two of them the same pile 3 s apart) and detections in a dark, empty corner of the image (1 set). This is one person's reading of 20 sets, so the shares are rough: about ±20 points.
- **The 3D step's settings barely help.** Re-running it over the live 2D of the four 5-mouse runs with 10 other settings (minimum node score 0.3, weights by node score, a birth threshold, staleness 20 or 120 frames, twice the 3D term's weight, a tighter 3D distance, a floor of 1 on the 3D term, and lower reprojection thresholds) changed the share of sets with every mouse by under 0.5 points. Only the floor of 1 (`max_penalty`) gave fewer swaps in three runs (28, 18 and 6 against 34, 27 and 13, counting every swap, even one undone at once) and as many in the fourth. Refusing a camera's detection whose match scores badly made it much worse: no new identity can start once all 5 exist, so a mouse lost that way is rarely matched again. Keeping a 3D pose far outside the cage out of the next set's matching changed nothing either.
- **A lower centroid threshold finds more of the piled mice.** Offline, with the centroid model's peak threshold at 0.1 instead of 0.2 (keypoints still at 0.2; `campy-live --centroid-threshold 0.1`), each camera found all 5 mice in 2–8 points more of its frames, and every mouse had a 3D pose (outside-the-cage poses not counted) in 94.2% instead of 91.2% of run 3's sets and 91.3% instead of 88.0% of run 6's. But there were more short identity swaps, and about 3 in 10 of the extra detections lay within 40 px of another detection, so some may be the same mouse twice. Labelled frames would tell. This was measured offline only.
- **A sharper instance model gives better keypoints, not more mice.** The same centroid model with the centered-instance model trained at full scale (320 px crops at scale 1.0 instead of 0.5) found exactly the same mice, offline in runs 5 and 6. Its 3D poses' reprojection error fell from 4.1 to 3.7 px and from 5.1 to 4.4 px at the median (p90 13.5 to 11.9 and 19.7 to 17.6 px). On its own validation labels its error is 3.5 px at the median against 3.9. Its networks took 3.5 times as long offline (fp32 on the A100). At 30 fps the Pro Max Slim may have the time, as a set takes 7.3 of the 33 ms between frames now, but it hasn't been timed live.
- **A trigger pause went unnoticed.** In run 4, 7 min 14 s in (frame 13,024), every camera's own clock shows 0.40 s and then 1.93 s between two frames, and no camera's frame counter skipped. So the trigger stopped for 2.3 s, and no frame was lost. Nothing reported it: no alert, and the recording's post-processing didn't run `campy-align`, which counts such gaps. Since pull request 224, both do: the recording watch warns about a pause as it happens, and `campy-session` runs `campy-align` after the recording ([Alerts](alerts.md), the `align` step above). Each `frametimes.npy` has the real times, but anything that counts frames at 30 fps is 2.3 s off after that point.
- **It is the only one found so far.** Every recording on the Pro Max Slim's disk was checked on 28 October for gaps that every camera shares. Of these, 34 were triggered by campy's trigger board (`startArduino`), on the same serial port each time, from 19 to 26 October: 3.8 hours and about 594,000 pulses, at 10, 30 and 60 fps, up to 70 minutes long. Run 4's pause is the only one. One pause in 3.8 hours can't tell how often it happens: with this little data, anywhere from about once an hour to once in 150 hours. In the same recordings, no single camera missed a pulse that the others got. Two recordings on 20 October had a different fault, since fixed: one camera's first frame came 4.5 s before campy started the trigger, a frame left in the camera by the run before, so counted from the start that camera's frames are one ahead of the others'. campy has discarded such frames since pull request 94 ([FLIR cameras](flir.md#frame-rate-frame-size-and-usb-limit)), and it hasn't happened in the 15 triggered recordings since.

What changes with a camera more:

- **campy's config**: `numCams: 4`, and per-camera lists such as `cameraGain` need a fourth value. Without `cameraSerials`, campy names cameras by the serials it remembered on that computer, and a camera it hasn't seen before by its place in the FLIR driver's list (`cameraSelection`): give `cameraSerials` to tie each name to its camera ([Configs](configs.md#names-that-follow-the-cameras-serial-numbers)), or check with `campy-config show <config> --cameras`, or with campy-acquire's "Camera0 ready to trigger: flir ... serial ..." lines, that the older cameras kept their names. Their calibration is matched by name.
- **A new calibration** with all four cameras: `campy-live` matches the calibration's cameras to the feed's by name, and stops if one is missing.
- **`--cameras 4`** for `campy-live`, `campy-live-view` and `campy-watch` run by hand (3 by default). `campy-session` passes `numCams` itself.
- **New TensorRT plans**, built once at the first start (below).
- **USB**: the launch check adds up the cameras' data on each USB controller, on Windows too: four 1280 × 1024 Mono8 cameras at 30 fps are about 157 MB/s, 52 % of the 300 MB/s it gives a controller whose cameras link at 5 Gb/s. At 60 fps (315 MB/s) it warns, as Windows doesn't say whether the controller runs at 5 Gb/s or faster: stream every camera at once at the full rate (SpinView) and set `usbBudgetMBps` to what it carried.

## Eight cameras on one RTX A2000 (29 October 2026)

A Dell Pro Tower Plus (Intel Core Ultra 9 285, NVIDIA RTX A2000 12 GB, a 70 W card) records 8 FLIR cameras, and has one GPU for both jobs. To see whether it can also track all 8 live, campy 2.2.0 recorded 8 emulated cameras there, encoding H.265 on the A2000's NVENC, while `campy-live` tracked them in 3D on the same card. The cameras played all 8 views of the 60 s, 5-mouse recording whose 3 views the rig checks use, and 3D used that recording's own calibration. `campy-live` ran the rig checks' trained models with its defaults (fixed crops, CUDA graphs, TensorRT, the GPU clock held). No real camera was opened. Times in ms, median / p99:

| 8 emulated cameras, 5 mice | Sets tracked | Inference | Frame to 3D | 3D alone |
|---|---|---|---|---|
| 30 fps, 120 s, recording H.265 on the A2000 (NVENC) | 3,600 of 3,600 | 21.5 / 23.1 | 26.2 / 30.5 | 2.2 / 6.1 |
| 30 fps, 120 s, recording AV1 on the iGPU (Quick Sync) | 3,596 of 3,600 (4 skipped in the first second) | 17.7 / 19.0 | 22.3 / 26.0 | 2.1 / 5.6 |
| 60 fps, 60 s, recording H.265 on the A2000 (NVENC) | 2,173 of 3,600 (1,427 skipped) | 25.3 / 28.5 | 39.3 / 50.9 | 2.8 / 7.2 |
| 60 fps, 60 s, recording AV1 on the iGPU (Quick Sync) | 2,689 of 3,600 (911 skipped) | 20.0 / 20.6 | 33.7 / 44.3 | 2.6 / 6.7 |

- **30 fps fits; 60 fps does not.** At 30 fps a set took 21.5 ms of the 33.3 ms between frames, nothing was skipped, and every 3D pose was ready within 30.5 ms at p99 (46.7 ms at most, in the first seconds). At 60 fps a set takes about 25 ms, longer than the 16.7 ms between frames, so `campy-live` tracked 36 sets a second and skipped the rest, as it does when it falls behind (it always takes the newest set).
- **The card's power limit holds it back.** Its clock sat at about 1,450 MHz at 30 fps and 1,350 MHz at 60 (1,875 MHz while the models loaded), held down by its 70 W power cap most of the time, at up to 79 °C. Its encoder was 23% busy at 30 fps and 48% at 60, so the recording was not the limit ([Video encoding](encoding.md#nvidia-gpu-encoding-nvenc): this NVENC keeps up with 14 such cameras at 60 fps).
- **Recording on the iGPU instead frees the A2000 for tracking.** The Quick Sync rows ran later that morning with the same cameras, models and calibration, but encoded AV1 (quality 88) with Quick Sync on the processor's integrated GPU ([Video encoding](encoding.md#intel-gpu-encoding-quick-sync)), so the A2000 only ran the models. A set took 4–5 ms less: 17.7 instead of 21.5 ms at 30 fps, and 20.0 instead of 25.3 at 60, where a quarter of the sets were skipped instead of 40%. So encoding 8 streams on NVENC slowed the models, though NVENC is a separate part of the chip. 60 fps still doesn't fit with these models. The 30 fps run ended `RIG_CLEAN`. The 60 fps run was marked contaminated by other programs' CPU use as it started: Windows Search's indexer, working on the user folder where the Python environments are (not on the recording: it doesn't index campy's folder, see [Troubleshooting](troubleshooting.md#timing-tests)), and the antivirus. Each was measured once.
- **The recording kept every frame**: each of the 8 cameras saved all 3,600 frames in every run.
- **3D**: in the 30 fps run all 5 mice had a 3D pose in 99.9% of the sets (4 in the rest), each seen by 8 cameras at the median, and the poses reprojected within 3.5 px at the median. Each camera found all 5 mice in 71–99% of its frames. Not checked: whether the right detections were grouped into each mouse (`bench/pose3d_live_log.py` cannot try every grouping of 5 animals in 8 cameras), and accuracy against offline SLEAP.
- **Other programs.** Both runs ended `RIG_CONTAMINATED`, by other programs' CPU use only. At 30 fps the antivirus and Windows Search used 2–2.5 cores while the models loaded and as the cameras started; after the first 10 s, each 10 s report's p99 inference was 22.2–23.3 ms. At 60 fps Windows' app and device-enrollment services used 4–5 cores at times. Each run was measured once.
- **Played at half speed.** The clips were recorded at 60 fps, so at 30 fps the mice moved half as fast as in life; that does not change the work per set.

To track 8 cameras at 60 fps here, the A2000 needs a lighter model or a faster card. The guide's model-size sweep has what each GPU does with 8 cameras ([Hardware guide](hardware.md)). With 2 mice, lighter models do it (below).

### Lighter models for 2 mice (November 2026)

The box this computer films holds 2 mice. Pairs trained for it were replayed on the Tower Plus, with the setup above:
- 8 emulated cameras played all 8 views of a 2-mouse session from that box, at 60 fps for 120 s, recording AV1 on Quick Sync.
- `campy-live` tracked in 3D on the A2000 with its defaults.

Every run tracked all 7,200 sets, skipped none and misaligned none. Times are in ms, median / p99 / max. The centroid model is the same size in every row (scale 0.25, 16 filters, output stride 2). How each pair was trained and how accurate it is: [Pose models](models.md#lighter-models-for-8-cameras-on-an-rtx-a2000-2-mice-79-november-2026).

| Centered-instance model | Inference | Frame to 2D | Frame to 3D | GPU clock (median) |
|---|---|---|---|---|
| 320 → 160 px, 24 filters (the earlier pair's size; 7 Nov) | 10.6 / 11.4 | 13.0 / 14.7 / 19.9 | 15.4 / 20.2 / 24.0 | 1,537 MHz |
| 320 → 128 px, 24 filters, round 1 (7 Nov) | 8.5 / 8.9 | 10.7 / 12.4 / 14.4 | 13.4 / 17.0 / 19.9 | 1,605 MHz |
| 320 → 128 px, 16 filters, round 1 (7 Nov) | 6.9 / 7.3 | 9.2 / 10.8 / 13.8 | 12.1 / 15.9 / 21.1 | 1,695 MHz |
| 320 → 160 px, 24 filters, fine-tuned with pseudo-labels (9 Nov) | 10.5 / 11.3 | 13.3 / 14.8 / 17.6 | 15.4 / 19.0 / 26.2 | 1,552 MHz |
| **320 → 128 px, 24 filters, fine-tuned with pseudo-labels (9 Nov; now on the Tower Plus)** | 8.5 / 8.9 | **11.1 / 12.3** / 16.8 | 13.4 / 16.6 / 23.2 | 1,605 MHz |
| 320 → 128 px, 16 filters, fine-tuned with pseudo-labels (9 Nov; the faster spare) | 6.9 / 7.4 | 9.5 / 10.7 / 13.7 | 12.2 / 16.1 / 20.0 | 1,687 MHz |

- **The 128 px pairs fit; 160 px doesn't.** The aim was 2D poses within 13.3 ms at p99 (80% of the 16.7 ms between sets). The 160 px model never skipped a set, but at 14.7–14.8 ms it leaves too little margin. The 128 px models have 1.0 ms (24 filters) and 2.6 ms (16 filters) to spare. These were 2D times with 2 crops a camera. With the third crop campy has given since 2.10.0, and with the aim moved to the 3D poses, none of the pairs fits: [Re-timed with 3 crops](#re-timed-with-3-crops-against-the-3d-poses-14-december-2026).
- **Speed depends on the model's size, not its training.** Fine-tuned and round-1 models of the same size ran within 0.4 ms of each other, at the median and at p99.
- **Each 9 November run ran twice; neither was `RIG_CLEAN`.** Each run was marked `RIG_CONTAMINATED` both times, by the endpoint security software using 1.3–1.8 CPU cores, and only that. The two runs of each pair agreed within 0.05 ms at p99, so the table gives the second. The 7 November runs were `RIG_CLEAN`.
- **The A2000's power limit sets its clock.** Its median clock was 1,550–1,700 MHz, lower for the heavier models, and in the 7 November runs it was at its 70 W limit about 87% of the time. `campy-live` ran on the performance cores except CPU 1, which handles the card's interrupts.
- **Live accuracy wasn't measured here.** Only on the earlier pair (7 November) was live compared with offline SLEAP on the same frames: within 0.03 px at the median ([Pose models](models.md#lighter-models-for-8-cameras-on-an-rtx-a2000-2-mice-79-november-2026)).

### Two real mice at 60 fps, with a lighter pair (9 November 2026)

The runs above replayed recorded video. On 9 November the same computer recorded its 8 real FLIR cameras at 60 fps, on the trigger, for 5 minutes, with 2 mice in the box, while `campy-live` tracked them in 3D on the A2000. The recording was started from the panel (`campy-session panel`), as the box's daily recordings are, and encoded AV1 with Quick Sync on the integrated GPU, so the A2000 only ran the models. campy was dev `2b72a38` with the panel changes of pull request 358, which don't touch tracking.

- **The models**, trained for this box with two-mouse pseudo-labels: the centroid model at 0.25 scale with 16 filters, max stride 16 and output stride 2; the instance model on 320 px crops at 0.5 scale (160 px), with 24 filters, max stride 32 and output stride 2; 12 body points. That is the fine-tuned 160 px pair of the table above, not the 128 px pair now recommended there. TensorRT fp16, fixed crops, one CUDA graph a set (the defaults).
- **The calibration**: the box's newest, from July. The box's older recordings and calibrations name some cameras differently, so before the run each camera's view was compared with the same-named camera's calibration video: all 8 matched.

| 8 real cameras, 2 mice, 60 fps, 300 s | Result |
|---|---|
| Sets tracked | 18,000 of 18,000: none skipped, none misaligned |
| Inference, median / p99 | 11.4 / 13.4 ms |
| Last frame to keypoints, median / p99 / max | 14.3 / 16.7 / 21.6 ms |
| Last frame to 3D pose, median / p99 / max | 19.1 / 25.3 / 31.0 ms |
| 3D step alone, median / p99 | 4.5 / 10.1 ms |
| Frames recorded | 18,000 of 18,000 per camera, none dropped; all 8 on the trigger's timeline, no pulse without a frame |
| Both mice with a 3D pose | every set, with all 12 points |

- **Every set, but little margin.** Frame to 2D poses reached 16.7 ms at p99, against 14.8 ms for the same pair in the replays above and the 13.3 ms aimed for: with real cameras the sets came about 2 ms later. So it fits, as the replays said, but too closely for comfort; the 128 px pair above, about 2 ms faster in the replays, is the one to use. (Later recordings with that 128 px pair, and what the box uses now: [Re-timed with 3 crops](#re-timed-with-3-crops-against-the-3d-poses-14-december-2026).) The A2000's clock started at 1,882 MHz and settled at 1,440–1,575 MHz within the first minute, at its 70 W power limit (64 °C). Inference went from 10.5 to 11.6 ms at the median as it did, still inside the 16.7 ms between frames (13.4 ms at p99).
- **Task Manager shows the GPU about 97% busy.** That is not the models alone: `campy-live`'s clock hold keeps one small block running on the GPU at all times ("1 block spinning" in its log; [On Windows](#on-windows-nvidia-cuda), "The GPU's clock"), and Task Manager counts it as busy. The models took about two thirds of each frame's time.
- **Not checked:** whether each mouse kept its identity through the 5 minutes, and how close the points are to where a person would put them. Both need the recording looked at in LUC3D. This was one run, a real recording, not under the rig lock.


### Re-timed with 3 crops, against the 3D poses (14 December 2026)

Two things changed after the November runs above:
- **3 crops a camera, not 2.** Since campy 2.10.0 (pull request 656), `campy-session` gives `campy-live` one crop more than the animals when the config has a calibration (`--max-instances` = animals + 1). The box's tracked configs have a calibration, so they now cut 3 crops from each of the 8 frames.
- **The aim is now the 3D poses.** A closed-loop rule acts on the 3D poses, so the 13.3 ms aimed for (80% of the 16.7 ms between sets) now counts from the frame to the 3D poses, not to the 2D ones.

So the four 128 px pairs on the Tower Plus were replayed again on campy 2.10.2, as above: 8 emulated cameras played the same held-out 2-mouse session at 60 fps for 120 s, recording AV1 on Quick Sync, with the temporal denoiser on (`denoise: "atadenoise"`, as the box's daily recordings use). The four pairs are the 24- and 16-filter models of round 4 and their distilled versions, which a larger model taught (pull request 400). The centroid model is the same in every row. Each run was its own job under the rig lock, in the computer's test hours. Every run was clean, apart from the endpoint security software within its known limits, and every run tracked all 7,200 sets, skipped none and misaligned none. Times are in ms, median / p99 / max (the 3D step: median / p99).

| Centered-instance model, 320 → 128 px | Crops a camera | Inference | Frame to 2D | Frame to 3D | 3D step | GPU clock (median) |
|---|---|---|---|---|---|---|
| 24 filters, round 4 | 3 | 10.5 / 11.5 | 13.2 / 14.5 / 18.9 | 14.8 / 17.8 / 25.0 | 1.3 / 4.1 | 1,582 MHz |
| 24 filters, distilled | 3 | 10.6 / 11.6 | 13.3 / 14.8 / 20.0 | 14.7 / 17.4 / 23.9 | 1.1 / 3.6 | 1,530 MHz |
| 16 filters, round 4 | 3 | 7.7 / 8.5 | 10.4 / 11.8 / 15.5 | 12.2 / 15.2 / 20.8 | 1.4 / 4.2 | 1,702 MHz |
| **16 filters, distilled (the box's tracked configs since 14 December)** | 3 | 7.7 / 8.4 | **10.4 / 11.7** / 18.1 | **11.9 / 14.6** / 21.9 | 1.2 / 3.7 | 1,695 MHz |
| 24 filters, round 4 | 2 | 8.4 / 9.1 | 11.0 / 12.4 / 14.9 | 12.6 / 15.7 / 18.8 | 1.3 / 4.1 | 1,672 MHz |
| 24 filters, round 4, denoiser off | 2 | 8.4 / 9.1 | 10.9 / 12.4 / 15.1 | 12.6 / 15.4 / 18.6 | 1.3 / 4.0 | 1,657 MHz |
| 16 filters, distilled | 2 | 6.9 / 7.6 | 9.6 / 10.9 / 13.2 | 11.2 / 13.8 / 15.7 | 1.2 / 3.8 | 1,755 MHz |

- **No pair gets its 3D poses within 13.3 ms at p99, even with 2 crops.** The fastest, the distilled 16-filter pair, took 14.6 ms with 3 crops and 13.8 ms with 2. Every pair still tracked every set: each set's models only have to finish before the next set comes, and the 3D runs on its own thread beside the next set's models.
- **The third crop costs 2.4 ms at p99 with 24 filters and 0.8 ms with the distilled 16-filter model**, from frame to 3D (15.7 → 17.8 ms and 13.8 → 14.6 ms).
- **The denoiser costs about 0.3 ms** (15.4 against 15.7 ms at p99, with 2 crops). That is one run each, within run-to-run noise.
- **Distilling changed the weights, not the speed.** Each distilled model ran within 0.6 ms of the round-4 model of its size at p99.
- **Real cameras add about 1 ms to 2D and 2–3 ms to 3D.** On 9 November the box's 8 real cameras recorded 2 mice for 5 minutes, with and without the denoiser, while the 24-filter round-4 pair tracked them with 2 crops ([Encoding](encoding.md#denoising-before-encoding-denoise)): frame to 2D 13.6 ms at p99 without the denoiser and 13.7 with it, frame to 3D 17.6 and 19.0 ms. The replays of that pair with 2 crops took 12.4 ms to 2D and 15.4–15.7 ms to 3D. The distilled 16-filter pair with 3 crops hasn't been timed with real cameras yet; going by this, expect about 13 ms to 2D and 17–18 ms to 3D.
- **What the box uses now.** Since 14 December both of its tracked configs (the 5-minute live test and the daily recording with tracking) use the distilled 16-filter pair with 3 crops: the fastest of the four, and more accurate on the held-out session than the 24-filter round-4 pair they used before (17 against 23 skeletons on the wrong mouse of 400, 5.34 against 5.97 px at the median; pull request 400). The other three pairs stay in the panel's Live models box, each named with its frame-to-3D p99 from this table.
- **Where the rest of the time is.** The 3D step takes 1.2 ms at the median but 3.7 ms at p99 in these replays, and it took 10.1 ms at p99 with real cameras on 9 November. Lighter models alone won't bring the 3D poses under 13.3 ms; the 3D step's slow sets are the next thing to look at.


## Fixed crops (`--fixed-crops`, on by default with a GPU)

Normally `campy-live` runs the centroid model, waits for the GPU to say how many animals it found, and only then cuts that many crops for the instance model. That wait in the middle of every set costs time, and it is why `--cuda-graphs` needs a separate graph for every number of animals. With `--fixed-crops`, every frame always gets `--max-instances` crops. When fewer animals are there, the missing ones get a padding crop whose keypoints are thrown away. Nothing in a set then depends on how many animals were found, so:

- the GPU runs the whole set without the CPU waiting for it in the middle;
- the results come back in one copy at the end, instead of four;
- with `--cuda-graphs` as well, the whole set (both models and everything between them) is a single recorded graph.

Both are on by default with a GPU (NVIDIA's CUDA or AMD's ROCm): `--fixed-crops` and `--cuda-graphs` are `auto`, which means on with a GPU and off on the CPU or a Mac's MPS. A model that fixed crops can't run (sleap-nn's centroid NMS, ground-truth centroids, multi-class models, or refinement other than integral or none) falls back to sleap-nn's own top-down layer, with a graph for each number of animals, and `campy-live` says why when it starts. `--fixed-crops off --cuda-graphs off` gives the old behaviour, and `--fixed-crops on` refuses to start with a model it can't run. In the tables below, "both off" was the default before.

Checked with no options at all, on the 5-mouse replay with 3D (22 October): the Pro Max Slim took 12.6 / 12.9 ms per set, skipped nothing, and had each 3D pose 15.8 ms after its frames (with both off: 16.9 / 18.1 ms, 110 of 1,785 skipped, 28.5 ms); the Precision 7875's RTX 6000 Ada 2.7 / 4.9 ms, 3D after 5.7 ms (both off: 10.2 / 12.6 ms, 13.2 ms); the EVO-X2 13.6 / 14.1 ms, 3D after 15.8 / 18.4 ms at p50 / p99 (both off: 15.2 / 17.2 ms, 17.5 / 30.7 ms), 3 of 3,600 skipped either way.

The animals found and the keypoints are sleap-nn's own. On the 5-mouse replay (3 cameras, 3,600 sets, the trained models below), `campy-live --fixed-crops` found the same animals as sleap-nn's own layer (`--fixed-crops off`) in every set, with identical centroids. In fp32 the keypoints were identical in every set too. In fp16 (the default precision), they were identical in every set where all 15 crops were real animals. In sets with fewer animals the instance model runs on a different number of crops, so fp16 rounds a little differently (99% of those sets within 3.3 px; a handful of keypoints jumped to a second, nearly equally bright spot).

sleap-nn 0.3.3 itself sometimes cuts every crop of a set one pixel too narrow or too short (it works out the crop size from a rounded subtraction): in 1,065 of the 3,600 sets of that replay. That changed some keypoints by up to tens of pixels. `--fixed-crops` always cuts crops at their real size, so the comparison above is against sleap-nn with only that size corrected. Since pull request 131 sleap-nn's own layer, as `campy-live --fixed-crops off` runs it, cuts them at their real size too (next section). sleap-nn 0.3.5, which `campy-live` needs now, cuts them at their real size itself. `bench/fixed_crops_check.py` runs this comparison on any recorded videos.

On the EVO-X2, 5 mice, 3 cameras, 60 fps, trained models (centroid at 0.25 scale with output stride 2, instance on 320-px crops at 0.5 scale), three replays of each:

| | inference per set, p50 / p99 | frame to keypoints, p99 | frame to 3D, p50 / p99 | sets skipped (of 3,600) | graph memory |
|---|---|---|---|---|---|
| both off (the old default) | 15.1 / 17.1–17.5 ms | 28–29 ms | 17.1–17.5 / 30–31 ms | 4–8 | – |
| `--fixed-crops off` (graphs per count) | 15.0 / 16.4–16.8 ms | 19–24 ms | 17.0–17.1 / 21–26 ms | 0–3 | 549 MB (16 graphs) |
| both on (the default now) | 13.6 / 14.2–14.3 ms | 15.3–15.6 ms | 16.0 / 18.0–18.8 ms | 1–3 | 210 MB (1 graph) |

So about 1.4 ms less per set, and a much steadier p99.

On the Precision 7875's RTX 6000 Ada (Windows), the same models and mice, one 30 s replay of each, it did far more:

| | inference per set, p50 / p99 | frame to keypoints, p50 / p99 | frame to 3D, p50 / p99 | sets skipped | graph memory |
|---|---|---|---|---|---|
| both off (the old default) | 10.3 / 12.8 ms | 12.0 / 14.5 ms | 13.3 / 16.0 ms | 0 | – |
| `--fixed-crops off` (graphs per count) | 7.2 / 9.3 ms | 8.8 / 11.0 ms | 10.1 / 12.3 ms | 0 | 549 MB (16 graphs) |
| `--cuda-graphs off` (fixed crops, no graph) | 8.7 / 11.1 ms | 10.3 / 12.8 ms | 11.7 / 14.3 ms | 0 | – |
| both on (the default now) | 2.7 / 4.5 ms | 4.3 / 6.2 ms | 5.7 / 7.4 ms | 0 | 229 MB (1 graph) |

Run alone, a set took 8.9 ms with both off and 2.6 ms as one graph. On Windows, each wait for the GPU and each operation launched cost the CPU far more than the fast GPU needs to compute, so a set that runs as one graph with one wait is most of the gain. There, missing animals cost nothing measurable: 2.6 ms with 11 to 15 of 15. In fp16 the keypoints differed from sleap-nn's (crop size corrected) in only 5 of 3,600 sets. On the EVO-X2's AMD GPU the gain comes from removing the wait, not from the graph: run alone, a set took 14.3 ms with both off, 12.8 ms with `--fixed-crops` and no graph, and 12.9 ms with the graph. `--fixed-crops` without `--cuda-graphs` skipped more sets live (8), because launching every operation without a pause kept the 3D thread waiting. Use the two together.

On the Pro Max Slim's RTX 2000 Ada (Windows), the same models and mice, three 30 s replays of each (about 1,790 sets in each), GPU clock held as `campy-live` does by default:

| | inference per set, p50 / p99 | frame to keypoints, p50 / p99 | frame to 3D, p50 / p99 | sets skipped | graph memory |
|---|---|---|---|---|---|
| both off (the old default) | 16.7–16.9 / 17.9–18.1 ms | 27.2–27.6 / 35.4–35.7 ms | 28.4–28.8 / 36.8–37.0 ms | 97–109 (5.4–6.1%) | – |
| `--fixed-crops off` (graphs per count) | 16.2–16.3 / 17.0–17.2 ms | 26.3–26.8 / 34.8–34.9 ms | 27.4–27.9 / 36.0–36.3 ms | 42–49 | 531 MB (16 graphs) |
| `--cuda-graphs off` (fixed crops, no graph) | 13.8–13.9 / 15.0–15.2 ms | 15.9–16.0 / 18.2–20.0 ms | 16.9 / 19.3–21.5 ms | 0–1 | – |
| both on (the default now) | 12.6 / 12.8 ms | 14.8 / 15.2–15.3 ms | 15.7 / 16.4 ms | 0 | 214 MB (1 graph) |

So 5 mice at 60 fps now fit on the Pro Max Slim with these models, with 4 ms to spare. With both off, the old default, each set took a little longer than the 16.7 ms between frames, so about one set in 17 was skipped and each 3D pose came a whole frame late. As one graph, a set takes 12.6 ms, nothing is skipped, and each 3D pose is ready 15.7 ms after its frames (p99 16.4 ms), a little sooner than on the EVO-X2. Run alone (`bench/fixed_crops_check.py`, 3,600 sets), a set took 18.2 ms with both off, 14.4 ms with `--fixed-crops` and no graph, and 12.6 ms as one graph. Unlike on the EVO-X2, fewer animals didn't make sleap-nn's own layer faster: with 11 to 15 of 15 animals in view, the graph took 12.6 ms every time and sleap-nn's layer 15.3–18.2 ms. The animals found and the centroids were the same as sleap-nn's layer's in every set. With the crop size corrected, the fp16 keypoints were identical in every set with 14 or 15 animals and differed (by up to 3.3 px) in 24 sets with 11 or 13.

The catch, on a GPU that is itself the limit, like the EVO-X2's: every missing animal still costs a crop's worth of instance model. With 14 of 15 animals in view a set took 12.9 ms against 13.7 with both off, about the same with 13, and with 12 both off was faster (12.2 against 12.9 ms). The benchmark puts 15 crops at 13.2 ms against 9.6 ms for 9, so with only 3 animals per frame both off would be about 3.5 ms faster. Set `--max-instances` to the number of animals you really have, or one more with 3D (below); then `--fixed-crops` pays. On such a GPU, with far fewer animals in view than `--max-instances`, `--fixed-crops off` can be faster; on the NVIDIA cards measured (RTX 6000 Ada, RTX 2000 Ada) fixed crops were faster with any number of animals.

## One spare detection per camera frame with 3D (`--max-instances` animals + 1)

`--fixed-crops` keeps each camera frame's `--max-instances` most confident centroids. With exactly as many as there are animals, a mouse found twice (two strong peaks on one body) can push out another mouse's single, weaker detection: that camera then has the first mouse twice and the second not at all. The 3D step (`campy/pose3d.py`) matches detections to identities by where they are, not by their scores, and leaves any detection it can't use over. So given one detection more than animals, it keeps the weaker real mouse and drops the duplicate.

Since pull request 656, `campy-session` (and its panel) gives `campy-live` `--max-instances` = animals + 1 when it tracks in 3D (`live.calibration`), and = animals without 3D, where every detection would go into the exported `.slp` and nothing drops the extra one. A `--max-instances` in `live.args` is used as it is. `campy-live` run by hand keeps its own default (5). Older configs are told once, at the start: "`--max-instances` not set: since 2.10.0 the default is live.animals + 1 with live.calibration". `live.args: ["--max-instances", <animals>]` keeps the old number, as do `defaultsVersion: "2.10.0"` and `defaultWarnings: False`.

**What it changes.** Measured on 3 December 2026 by replaying four 10-minute recordings from the Dell Pro Max Slim FCS1250 (30 fps), recorded on 20 and 26 October, through the 3D step (`bench/max_instances_headroom.py`). The 2D came from the rigs' trained pair (centroid at 0.25 scale, output stride 2; centered instance 320 px crops at 0.5 scale, 24 filters, max stride 32), run once with `--max-instances` animals + 2 (`campy-infer`, fixed crops, fp16), then cut back per camera frame to the K most confident centroids, which is what `--max-instances` K keeps. In fp16 a different number of crops can move a few keypoints slightly, and that is left out here. No labelled test sets from the rigs exist yet, so these numbers are the 3D step's own:

| 10 minutes, 18,000 sets | 5 mice, 4 cameras (a) | 5 mice, 4 cameras (b) | 3 mice, 3 cameras | 3 mice, 4 cameras |
|---|---|---|---|---|
| Camera frames with more detections than mice, at K = mice | 18.0% | 18.6% | 6.2% | 10.7% |
| … where a detection K cut was one the 3D step gave to a mouse | 39% | 45% | 13% | 24% |
| Identity jumps per 1,000 sets (a 3D centre moving over 50 mm in one set), K = mice / +1 / +2 | 9.41 / 5.93 / 5.26 | 10.57 / 7.01 / 6.08 | 2.18 / 1.81 / 1.79 | 2.49 / 1.69 / 1.58 |
| Sets with every mouse in 3D, K = mice / +1 / +2 | 94.59 / 94.66 / 94.68% | 92.85 / 93.17 / 93.17% | 98.77% each | 99.57 / 99.58 / 99.58% |
| Sets with every mouse once (no two identities' centres within 20 mm), K = mice / +1 / +2 | 92.02 / 92.32 / 92.31% | 87.71 / 88.21 / 88.20% | 98.60 / 98.63 / 98.63% | 98.57 / 98.59 / 98.59% |

- **A duplicate pushing a real mouse out is common with 5 mice.** At K = 5, in 7.0% and 8.4% of all camera frames the detection cut was one the 3D step (given every detection) put on a mouse, while a spare one was kept; with 3 mice, in 0.8% and 2.6%.
- **One more removes most of the identity jumps and loses nothing:** a third fewer with 5 mice, a sixth to a third fewer with 3. A second spare one adds little (5.93 to 5.26, 7.01 to 6.08, 1.69 to 1.58).
- **No mouse loses its identity to a duplicate for long.** With LUC3D's way of starting identities, a mouse found twice before another mouse has an identity takes two identities, but only while it is found twice: every set gives each identity a detection, so the first set without the duplicate gives the other mouse its own (`tests/test_pose3d.py`). Since pull request 662 the 3D step starts identities best pair first and none within 30 mm of one there already (`birth_apart`, [3D poses](pose3d.md)), so the duplicate doesn't take the second one at all. Starting the 3D step afresh every 10 s (58 starts per recording, each run for 30 s), no start at any K ended with two identities on one mouse for most of its last 15 s, either way, and the two ways gave the same numbers in these recordings.

**What it costs.** Each camera frame runs one crop more. The trained pair as `campy-live` runs it by default (`bench/sleap_infer_bench.py --trained … --precision fp16 --fixed-crops --cuda-graphs --engine auto --cpus auto --hold-clock on`, 2,000 sets per row, 3 December 2026, each machine under its rig lock, `RIG_CLEAN`), time per set in ms, p50 / p99:

| `--max-instances` | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|
| GMKtec EVO-X2, `torch.compile`, 3 cameras at 60 fps | 4.45 / 4.54 | 4.92 / 5.04 | 5.52 / 5.61 | 6.15 / 6.24 | 6.78 / 6.93 |
| NVIDIA Jetson AGX Orin 64GB, TensorRT, 3 cameras at 60 fps | 7.37 / 7.46 | 8.98 / 9.05 | 9.97 / 10.05 | 11.15 / 11.23 | 12.29 / 12.52 |

| 8 cameras at 30 fps, `--max-instances` | 2 | 3 |
|---|---|---|
| GMKtec EVO-X2 | 7.47 / 7.57 | 9.15 / 9.27 |
| NVIDIA Jetson AGX Orin 64GB | 14.20 / 14.37 | 17.41 / 17.59 |

So one more costs about 0.6 ms per set with 3 cameras on the EVO-X2 and 1–1.6 ms on the Jetson AGX Orin, the slowest machine; with 8 cameras, 1.7 ms on the EVO-X2 and 3.2 ms on the Jetson AGX Orin. Every row stays well inside its frame interval. The first start with the new number builds the compiled engines again once for its size (about 26–28 s on the Windows rigs' NVIDIA GPUs), then they load from the cache.

## Crops cut at their real size (a sleap-nn bug, fixed in sleap-nn 0.3.5)

The top-down model finds each animal's center, cuts a square crop around it (192 px for the default untrained model, 320 px for the trained 5-mouse model), and finds the body parts in that crop. sleap-nn 0.3.3 works out how big to cut the crops from the first animal's box, with a small rounding error: for some positions of that animal it cuts every crop of the set one pixel too narrow or too short, 319 px instead of 320. The model then sees each animal slightly shifted, and some body parts move by a few pixels, now and then by much more. In the 5-mouse replay above, almost a third of the sets were affected.

`campy-live` now corrects this for its own models, without changing sleap-nn's installed files (`ExactCropSize` in `campy/live.py`): the crops are always cut at the model's crop size, in the same place as before. On the EVO-X2, replaying 60 s of 5 mice from 3 cameras with the trained models (3 runs each, alternating), 1,059 of the 3,588 sets came out different from before. In those sets, compared with offline SLEAP, the median body-part error went from 3.92 to 3.79 px and the share within 5 px from 62.9% to 64.1%; over all sets the 3D median went from 4.3 to 4.2 mm, and identities were kept as before. The time per set didn't change (inference p50 14.9–15.2 ms before, 15.1–15.2 ms after). `--fixed-crops` cuts its crops at the real size too.

sleap-nn has since fixed the bug ([talmolab/sleap-nn#780](https://github.com/talmolab/sleap-nn/pull/780), which fixes [talmolab/sleap-nn#778](https://github.com/talmolab/sleap-nn/issues/778), reported from campy). The fix is on sleap-nn's main branch since 22 October 2026 and in its release 0.3.5; 0.3.3 and 0.3.4 still cut short. A sleap-nn with the fix tells its crop step the crop size, and `campy-live`'s correction, written for the old step, stopped with an error on the first animal it cropped. That would have hit every run that uses sleap-nn's own top-down step: on the CPU or a Mac, with `--fixed-crops off`, and with models `--fixed-crops` can't run. Since pull request 166, `campy-live` checks the installed sleap-nn when it loads the models: with the fix, it leaves sleap-nn's crops as they are; without it, it corrects them as above. Checked on a Mac with sleap-nn 0.3.3, 0.3.4 and main: campy's tests pass on all three, and `campy-live` on the CPU tracked an emulated camera on sleap-nn main (before this change, it stopped with that error while warming up). On a sleap-nn with the fix, one test in `tests/test_live_exact_crops.py` is skipped, with a note that the correction can be removed once campy needs that sleap-nn.

sleap-nn 0.3.5 is the first release with the fix, and since pull request 318 `campy-live` and `campy-infer` need it: the correction is gone, and both stop at start-up with an older sleap-nn, saying how to upgrade (`pip install -U "sleap-nn>=0.3.5"` in campy-live's environment). The recording panel and `campy-session` check this too, before a recording with live tracking starts. On sleap-nn 0.3.5 the crops are the ones the correction cut, so nothing changes from it; `tests/test_live_sleap_version.py` checks that sleap-nn cuts the model's crop size for the centroid that used to come out short.

## Compiled networks (`--engine`, on by default with a GPU)

Normally PyTorch runs each layer of the two networks as its own small GPU program. A convolution writes its result to memory, then the next step (bias, activation, upsampling) reads it back, and so on. A compiled engine fuses those steps into fewer, bigger programs made for the exact image size, so far less data travels to and from memory (`bench/compiled_bench.py` measured the networks alone; see the hardware guide). Because an engine is made for one input size, it needs `--fixed-crops`, whose sizes never change. With `--cuda-graphs` too, the engines' programs are recorded into the set's single graph like everything else.

`--engine auto`, the default since pull request 147, picks an engine by itself:

- **TensorRT** (NVIDIA's own) on an NVIDIA GPU, where the `tensorrt` and `onnx` packages are installed;
- otherwise **`torch.compile`**, where Triton is installed. On Linux it comes with PyTorch, for AMD (ROCm) and NVIDIA alike. On Windows it is the `triton-windows` package (see below);
- on an Intel GPU (`--device xpu`), **`torch.compile`** where Triton and a C++ compiler are installed, otherwise **OpenVINO** where the `openvino` and `onnx` packages are ([On an Intel GPU](#on-an-intel-gpu---device-xpu));
- otherwise **none**. The networks run in plain PyTorch, as before, and `campy-live` says so once as it starts: `--engine auto: neither TensorRT (pip install tensorrt onnx) nor Triton (...) is installed; so the networks run in torch`.

If the engine it picked can't be made, `campy-live` doesn't stop. A Triton that doesn't match PyTorch, a TensorRT build that fails, or any other error while the engine is made or first run: it says why in one line (`--engine auto: the torch.compile engine failed (...); so the networks run in torch`), and warms up again without the engine. All of this happens during the warm-up, before `Waiting for the live feed`, so it can never stall or slow a recording. Tested on the three machines with a deliberately broken `tensorrt` or `triton` package: one line, then exactly the default's output and speed (12.6 ms per set on the Pro Max Slim, 2.7 ms on the RTX 6000 Ada, 10.6 ms on the EVO-X2, where `--fast-upsample` comes back on), ready in 5.0–6.7 s. Without a GPU, or with `--fixed-crops off`, there is nothing to compile, and `auto` stays quiet.

The other choices: `--engine compile` or `--engine tensorrt` asks for that engine, and `--engine on` for `auto`'s choice. All three stop `campy-live` with the reason if the engine can't be made. `--engine off` runs the networks in plain PyTorch, the default before.

### Why it is on by default

Measured on 22 October 2026 on the three test machines, with campy 2.1.0. The same 5-mouse replay as above, 3 cameras at 60 fps with 3D, against 2.1.0's defaults (fixed crops, CUDA graphs, and `--fast-upsample` on the EVO-X2). EVO-X2: 3,600 sets per replay. Windows machines: 30 s, about 1,790 sets.

| | inference per set, p50 / p99 | frame to 3D, p50 / p99 | sets skipped | GPU memory (`campy-live`) |
|---|---|---|---|---|
| EVO-X2, 2.1.0 default | 10.6 / 10.7–10.8 ms | 12.2 / 13.0 ms | 3 | 1,055 MB |
| EVO-X2, `--engine auto` (`torch.compile`) | **5.9 / 6.1 ms** | **7.5 / 8.4 ms** | 1–2 | 820 MB |
| Pro Max Slim (RTX 2000 Ada), 2.1.0 default | 12.6 / 12.8 ms | 15.6–15.7 / 16.4 ms | 0 | 615–625 MB |
| Pro Max Slim, `--engine auto` (TensorRT) | **5.8 / 6.5 ms** | **9.1 / 9.8 ms** | 0 | 490–515 MB |
| Pro Max Slim, `--engine compile` | 9.6 / 9.8–10.2 ms | 12.8 / 13.5–13.7 ms | 0 | 545–555 MB |
| RTX 6000 Ada, 2.1.0 default | 2.7 / 4.8–4.9 ms | 5.7–5.8 / 7.9 ms | 0 | 1,000 MB |
| RTX 6000 Ada, `--engine auto` (TensorRT) | **1.6** / 3.9–6.4 ms | **4.7–4.8** / 7.0–9.2 ms | 0 | 870–945 MB |
| RTX 6000 Ada, `--engine compile` | 2.2 / 4.3–6.8 ms | 5.3 / 7.3–9.9 ms | 0–4 | 900–970 MB |
| RTX 4000 Ada, 2.1.0 default | 6.4 / 6.7 ms | 9.3 / 10.6 ms | 0 | 720 MB |
| RTX 4000 Ada, `--engine auto` (TensorRT) | **3.4 / 5.1–5.2 ms** | **6.4–6.5 / 8.1–8.4 ms** | 0 | 670 MB |
| RTX 4000 Ada, `--engine compile` | 5.1 / 6.0 ms | 8.0–8.1 / 9.1–9.4 ms | 0 | |

Every run was `RIG_CLEAN`, except the two first TensorRT builds (the Pro Max Slim's and the RTX 6000 Ada's), during which the security agent briefly used 2–4.5 cores; their timings match the clean runs. GPU memory is the most the GPU's used memory rose while `campy-live` ran. A first TensorRT build needs about 360 MB more for a moment. The Precision 7875's p99 swings from run to run with or without an engine, as before: it comes from the clock hold's tries at one block fewer, during which the RTX 6000 Ada's clock falls for about 1.3 s ([models.md](models.md#where-a-sets-time-goes)). Since pull request 152 a count found too few isn't tried again on that GPU, and its p99 is 1.7–2.0 ms. Since pull request 325 `auto` doesn't try fewer blocks at all, so the first run after a restart has none of these stretches either ("The GPU's clock" in [On Windows](#on-windows-nvidia-cuda) below). Run to run, each setting repeated its p50 to 0.1 ms.

**Accuracy.** Against the offline SLEAP predictions of the same frames (the rig check's comparison), every setting tracked exactly as well as 2.1.0's default, to the digits it reports:

| | 2D error, median / p90 | within 5 px | 3D error, median / p90 | same identity | identity switches |
|---|---|---|---|---|---|
| EVO-X2, default and `--engine auto` | 3.8 / 9.3 px | 64% | 4.2 / 10.6 mm | 99.93% | 2 |
| Pro Max Slim, default, `auto` and `compile` | 3.8 / 9.8 px | 63% | 4.4 / 11.2–11.3 mm | 99.85% | 2 |
| RTX 6000 Ada, default, `auto` and `compile` | 3.8 / 9.8 px | 63% | 4.4 / 11.2 mm | 99.85% | 2 |
| RTX 4000 Ada, default, `auto` and `compile` | 3.8 / 9.8 px | 63% | 4.4 / 11.2–11.3 mm | 99.85% | 2 |

Set by set against the default's own output on the same machine, `torch.compile` moved 0.7% of the keypoints by more than a pixel (p99 0.012–0.013 px), and TensorRT moved 2.0–2.3% (p99 2.9 px). TensorRT runs the whole network in half precision, so now and then a keypoint lands on a second, nearly as bright spot. In about 1,790 sets of 3 cameras, each found the same animals as the default in all but 1 or 2 of the cameras' frames. With this pull request's code, `--engine off`, and `auto` with a deliberately broken TensorRT or Triton installed, gave the default's output to the last bit. The default itself repeated its output exactly from run to run. Those moved keypoints don't show in the comparison with offline SLEAP above, so `auto` takes TensorRT on NVIDIA, where it is clearly the fastest. On the Pro Max Slim it takes 6.8 ms per set off the default, against 3.0 ms for `torch.compile`. For the exact keypoints of plain fp16 PyTorch, use `--engine compile` (on Windows it needs `triton-windows`) or `--engine off`.

**`--fast-upsample` adds nothing on top.** It only applies to the networks run in plain PyTorch, so with an engine it stays off. The engine already fuses the slow upsampling into the layers around it: on the EVO-X2 a set took 12.8 ms with neither, 10.6 ms with `--fast-upsample` and 5.9 ms with `torch.compile`. On NVIDIA, `--fast-upsample on` changed nothing (12.6 and 2.7 ms per set with or without it, the keypoints identical), which is why its `auto` already left it off there. Its default stays `auto`: on with ROCm when the networks run in plain PyTorch, which is when `--engine auto` found no engine or one failed.

### Start-up time, and where the engines are kept

An engine is made while `campy-live` warms up, before it prints `Waiting for the live feed`. It is made once and kept, so only the first start takes longer. Seconds from starting `campy-live` to `Waiting for the live feed`:

| | 2.1.0 default | `--engine auto`, first start | `--engine auto`, later starts |
|---|---|---|---|
| EVO-X2 (`torch.compile`) | 4.4–4.5 s | 17.3–17.5 s (19.8 s with MIOpen's cache empty too) | 6.9–7.0 s |
| Pro Max Slim (TensorRT) | 5.0 s | 26.4–26.9 s | 5.0 s |
| RTX 6000 Ada (TensorRT) | 6.4–6.6 s | 26.8–37.2 s | 6.6–10.8 s |
| RTX 4000 Ada (TensorRT) | 6.4 s | 28.3 s | 6.5 s |
| `--engine compile` on Windows | | 40.7–41.7 s | 7.4–9.8 s |

- **TensorRT** keeps its engines (*plans*) in `--engine-cache`, by default `~/.cache/campy/engines` (on Windows `C:\Users\<you>\.cache\campy\engines`). A plan's name comes from the network's weights, the input size (the centroid network's batch is the number of cameras, the centered-instance network's the cameras × `--max-instances`, so another camera or animal count builds new plans), the precision, the GPU, and the TensorRT and PyTorch versions. So another model, a retrained one, another GPU or an update gets a new plan, built once, and an old plan is never used by mistake. Old plans stay in the folder; delete them to free the space (35–45 MB per model pair).
- **`torch.compile`** keeps its compiled kernels in the same folder, under `inductor/`. On Linux its own default is the temp folder, which is emptied at every restart. On the EVO-X2 that would mean a 17 s start after every reboot, so `campy-live` keeps them with the TensorRT plans. If `TORCHINDUCTOR_CACHE_DIR` is set, that folder is used instead. PyTorch names what it keeps by the traced network, its own version and the GPU. The weights are inputs, so a retrained model of the same size reuses the kernels, and another architecture or a PyTorch update compiles anew.
- `campy-live` says when it is making them: `building the centroid network's TensorRT engine ... once (kept in ...)`, or `compiling the networks with torch.compile (their kernels kept in ...)`.

So after installing or updating campy, PyTorch or TensorRT, or with a new model, the first start takes up to about 40 s. Start `campy-live` before the recording, as always, and wait for `Waiting for the live feed`; then it analyses the recording from the first frame. Or run a short replay once ([Testing without cameras](#testing-without-cameras)), and every start after that is quick.

### Installing the engine packages (Windows)

The engines need packages that a plain campy-live environment doesn't have. Install them into the same conda environment `campy-live` runs from (the one with PyTorch and sleap-nn), not into the recording environment:

```
<env>\python.exe -m pip install tensorrt-cu13==11.4.0.106 onnx==1.23.2 triton-windows==<version>
```

- `tensorrt-cu13` and `onnx` are for `--engine tensorrt`. 11.4.0.106 is the build that was tested. It brings its own copy of NVIDIA's libraries and works next to PyTorch builds for CUDA 12.8 as well as 13.0. The NVIDIA driver must support CUDA 13.
- `triton-windows` is for `--engine compile`. Each PyTorch minor version works with one Triton minor version only, so pick the one that matches `torch.__version__`. PyTorch 2.11 needs Triton 3.6 (`triton-windows==3.6.0.post26`), and PyTorch 2.14 needs Triton 3.8 (`triton-windows==3.8.0.post29`). (On Linux the matching `triton` comes with PyTorch; `triton-windows` uses the same version numbers.) A mismatched Triton fails when the networks compile, during the warm-up.
- None of the three changes PyTorch, NumPy or anything else already installed. Check afterwards with `<env>\python.exe -c "import torch, tensorrt, onnx, triton; print(torch.__version__, tensorrt.__version__, triton.__version__)"`.
- When you upgrade PyTorch in that environment, upgrade `triton-windows` to the matching version too. When you change TensorRT version, the next run rebuilds its engines on its own (about 10–20 s, once).

Then check it with a short replay (see [Testing without cameras](#testing-without-cameras)) with `--engine tensorrt` (or the default, `auto`). The first run prints `building the centroid network's TensorRT engine ... once`, and the report should say `networks: centroid TensorRT fp16`. After installing this way, the same 30 s, 5-mouse, 3-camera replay as in the tables gave:

| | `--engine tensorrt`, inference per set p50 / p99 | `--engine compile` |
|---|---|---|
| RTX 6000 Ada (PyTorch 2.14, Triton 3.8) | 1.6 / 5.9–6.3 ms, 0 skipped | 2.2 / 7.4 ms, 5 skipped in the first seconds |
| Pro Max Slim, RTX 2000 Ada (PyTorch 2.11, Triton 3.6) | 5.8 / 6.5–6.6 ms, 0 skipped | 9.6 / 9.8 ms, 0 skipped |

These match the earlier measurements below, which used the same packages from a separate folder. On the Pro Max Slim `torch.compile` is clearly slower than TensorRT (9.6 against 5.8 ms), so use `--engine tensorrt` (or `auto`) there.

### Earlier measurements (when `--engine` came, pull request 133)

These came before `--fast-upsample` and the clock hold's one block on the EVO-X2, so its default was slower then (13.7 ms per set; 10.6 ms with both). Live, 5 mice, 3 cameras, 60 fps, 3D, the same trained models as above, compared with `--fixed-crops --cuda-graphs`:

| | inference per set, p50 / p99 | frame to 3D, p50 / p99 | sets skipped | graph memory |
|---|---|---|---|---|
| EVO-X2, `--fixed-crops --cuda-graphs` | 13.7 / 14.2–14.3 ms | 17.4–17.6 / 20.4–20.9 ms | 0–3 of 3,600 | 210 MB |
| EVO-X2, `+ --engine compile` | **5.9–6.0** / 6.9–7.0 ms | **7.7** / 9.0–9.2 ms | 3–10 of 3,600 | 126 MB |
| RTX 6000 Ada, `--fixed-crops --cuda-graphs` | 2.7 / 4.6–4.9 ms | 5.7–5.8 / 7.6–8.0 ms | 0 of 1,800 | 229 MB |
| RTX 6000 Ada, `+ --engine compile` | 2.2–2.3 / 4.2–7.2 ms | 5.4 / 7.1–10.0 ms | 0 of 1,800 | |
| RTX 6000 Ada, `+ --engine tensorrt` | **1.6** / 5.6–5.8 ms | **4.7** / 8.1–8.7 ms | 0 of 1,800 | 59 MB |
| Pro Max Slim (RTX 2000 Ada), `--fixed-crops --cuda-graphs` | 12.6 / 12.8–12.9 ms | 15.7 / 16.6–16.8 ms | 0 of 1,800 | |
| Pro Max Slim, `+ --engine tensorrt` | **5.8** / 6.5–6.6 ms | **9.1** / 10.0–10.1 ms | 0 of 1,800 | |

Three replays of each (EVO-X2: the whole 3,600-set replay; Precision 7875 and Pro Max Slim: 30 s each). Every run was `RIG_CLEAN`, except that the Pro Max Slim's job logged 4 sightings of its security agent during the tests that ran before, minutes before the replays; none came during them. On the EVO-X2, whose GPU is itself the limit, `torch.compile` more than halves the time: a set takes 6 ms instead of 13.7, so 10 ms of each 16.7 ms frame are now free. The tracking matched the offline SLEAP predictions exactly as well as before (2D median 3.8 px, 3D median 4.2 mm, the same identities 99.93% of the time). The Pro Max Slim's small RTX 2000 Ada gains as much with TensorRT: 12.6 to 5.8 ms per set, so 5 mice at 60 fps now leave it 10 ms of each frame (`torch.compile`, measured live there later, takes 9.6 ms per set; on the networks alone it is also much slower than TensorRT, 7.4 against 4.5 ms). On the RTX 6000 Ada, where the graph had already made a set short, TensorRT saves another 1.1 ms. The Precision 7875's p99 is set by one stretch of about 60–100 sets (from set ~730) that is slow in every run with or without an engine. Outside it, TensorRT's p95 is 1.7 ms against 2.9–3.3 ms.

Accuracy, set by set (`bench/fixed_crops_check.py --engine … --reference fp32`): 3,600 sets of the same replay, against sleap-nn's own layer in fp32 (crop size corrected), about 575,000 keypoints:

| networks | a set alone (RTX 6000 Ada) | keypoints moved over 1 px | p99 moved | sets where the animals found differ |
|---|---|---|---|---|
| PyTorch fp16 (today's default) | 2.6 ms | 0.71% | 0.055 px | 388 |
| `torch.compile` fp16 | 2.2 ms | 0.66% | 0.024 px | 369 |
| TensorRT fp16 | 1.55 ms | 1.77% | 2.9 px | 393 |
| TensorRT fp32 (`--precision fp32`) | 3.2 ms | 0.49% | 0.017 px | 1 |

On the EVO-X2 the same comparison gave `torch.compile` fp16 and PyTorch fp16 the same accuracy: 1.78% of keypoints moved over 1 px (p99 2.9 px), and the animals found differ in 382 and 381 sets. Half precision on that GPU moves keypoints more than on the RTX 6000 Ada, with or without the engine. On the Pro Max Slim, TensorRT fp16 moved 1.89% of keypoints over 1 px (p99 2.9 px), against 0.69% for PyTorch fp16, as on the RTX 6000 Ada.

So `torch.compile` is as exact as today's fp16 PyTorch. TensorRT fp16 is the fastest, but it runs the whole network in half precision, so about 1 keypoint in 60 moves more than a pixel (often to a second, nearly as bright spot), against 1 in 140 today. In fp32, TensorRT is exact but slower than fp16 PyTorch. The roughly 380 sets where any fp16 run finds different animals than fp32 aren't caused by the engines. In fp16 the two brightest pixels of a peak sometimes round to the same value, and sleap-nn's peak finder then drops that animal (about 0.7% of centroids; see the hardware guide).

## Faster upsampling on AMD (`--fast-upsample`, on by default with ROCm when no engine runs)

The two models make their images bigger again with *bilinear upsampling* layers. PyTorch has two ways to run them, depending on how the image is laid out in memory: NCHW (each channel a whole image after the other, the default on AMD) or channels-last (all channels of one pixel side by side, the default on NVIDIA). In NCHW, PyTorch's upsampling gives each output pixel one GPU thread, which then loops over every crop and every channel. On the deep, small layers (5×5 pixels with 768 channels) that is only a few hundred threads for a GPU built to run tens of thousands, so it sits nearly idle: on the EVO-X2 those layers took 1.45 and 0.98 ms of a set's 9 ms of instance model ([Where a set's time goes](models.md#where-a-sets-time-goes)). In channels-last the work is spread over the channels too, but on the big, shallow layers channels-last is slower.

With `--fast-upsample`, `campy-live` times each upsampling layer both ways while it warms up, for every number of crops it can get, and uses whichever is faster: the input is turned into channels-last, upsampled and turned back, so the layer after it sees no difference. Each output pixel is the same sum of the same four input pixels either way, so the results are identical. `campy-live` says what it chose when it starts (for example "3 of 7 upsampling layer shapes run channels_last ... 2.41 ms less GPU time"). With `--cuda-graphs` the graphs record the faster way. `auto` (the default) turns it on when the models run in NCHW on a GPU, which `--memory-format auto` picks on AMD. On NVIDIA the models already run channels-last, and there every upsampling layer was already at its fastest (RTX 6000 Ada: nothing switched, same time), so it does nothing there. `--fast-upsample off` turns it off. With a compiled engine (`--engine`, above, on by default since pull request 147), which fuses the upsampling into the layers around it and is faster still on the EVO-X2 (5.9 ms per set), it stays off: `--fast-upsample` is for PyTorch's own way of running the networks, which `campy-live` falls back to when no engine can be made, or with `--engine off`.

On the EVO-X2, 5 mice, 3 cameras, 60 fps, the trained models of the table above, two replays of each (3,600 sets each), all on the same day:

| | inference per set, p50 / p99 | sets skipped | 3D step alone, p50 |
|---|---|---|---|
| `--fixed-crops --cuda-graphs` | 13.6 / 14.2 ms | 0, 2 | 1.2–1.7 ms |
| `--fixed-crops --cuda-graphs --fast-upsample on` | **10.6 / 11.7 ms** | 0, 3 | 0.9–1.0 ms |
| `--fixed-crops --cuda-graphs --hold-gpu-clock-blocks 1` | 12.8 / 13.0 ms | 0, 2 | 0.9 ms |
| `--fixed-crops --cuda-graphs --hold-gpu-clock-blocks 1 --fast-upsample on` | **10.6 / 10.8 ms** | 2, 2 | 1.0 ms |
| `--hold-gpu-clock-blocks 1` (no fixed crops, no graphs) | 14.4 / 16.0–16.2 ms | 0, 3 | 1.0 ms |
| `--hold-gpu-clock-blocks 1 --fast-upsample on` | 12.3 / 13.8–14.7 ms | 0, 3 | 1.1 ms |

2D and 3D accuracy against the offline SLEAP predictions were the same in every run (2D median 3.8 px; 3D median 4.2 mm). Run in one process on the same 400 sets, the keypoints were identical to the last bit, with and without it, on the EVO-X2 and on the RTX 6000 Ada (with `--memory-format nchw` forced there: 11.6 to 9.5 ms per set, still slower than channels-last's 8.6).

**The GPU clock hold matters on the EVO-X2.** With `--hold-gpu-clock-blocks auto`, `campy-live` stops its spinning block once the GPU's clock reads above 90% of its fastest, about 10 s in. On the EVO-X2 the clock does read high after that, but every set gets about 1 ms slower, and so does the 3D step, which runs on the CPU. So the whole chip seems to drop to a lower power state between sets, not just the GPU's clock. That hid most of `--fast-upsample`'s gain in runs without fixed crops (about 15.2 ms with or without it once the block stopped, against 12.1 and 14.3 ms while it spun). Keeping one block spinning (`--hold-gpu-clock-blocks 1`) avoids it, as the table shows. With `--fast-upsample` the GPU has more idle time, the clock dips, and `auto` kept its block spinning 95% of the time anyway. Changing `auto` to keep one block on the EVO-X2 was a separate change (pull request 141); since pull request 325 `auto` keeps one block on every GPU.

## Cameras of different sizes

A rig can mix cameras of different resolutions, a 1920 × 1200 camera beside 1280 × 1024 ones, say. Give each camera's size in the config as a list, one per camera (`frameWidth: [1280, 1280, 1280, 1920]`, `frameHeight: [1024, 1024, 1024, 1200]`); a Basler camera takes its size from its settings file and an emulated one from its clip, as before. Recording needs nothing else: each camera has its own video, encoder and live feed at its own size. Binning comes only from a camera's own saved settings; campy has no binning setting.

`campy-live` runs every camera's frame through the model in one set, so it first fits each camera's frame on its own into one shared frame: resized by that camera's scale, then padded with black on the right and at the bottom. This is what sleap-nn does to each frame when it tracks a video offline. Each camera's centroids and keypoints are then put back on its own pixels, and an animal found in a camera's black padding is dropped. Cameras that are all one size go to the model as they always have.

Each camera's scale is set by `--camera-fit`:
- `model` (the default): the model's own frame size, the `max_height` and `max_width` it was trained with. A camera of another size is resized to fit it, as sleap-nn does offline. With the rigs' models, trained on 1024 × 1280 frames, a 1920 × 1200 camera is shrunk to 0.667, so its animals are two-thirds their size in its own frames. A model with no frame size of its own leaves every camera at its own pixels.
- `pixels`: every camera at its own pixels. The shared frame is then the largest camera's, and the model's own frame size is left out (it would shrink the whole shared frame).

`--camera-scale 1,1,1,0.5` sets each camera's scale instead, one per camera (or one for all). Use it for a camera whose animals are more or fewer pixels than the model learned: a camera with twice the others' pixels on the same view at 0.5, say, so its animals are as many pixels as in the others.

The right choice depends on what the new camera sees, not on its resolution: what matters is how many pixels an animal covers. A higher-resolution camera on the same view (more pixels per animal) needs a scale below 1 for a model trained on the other cameras; a camera with a wider view on more pixels may already show animals at about the others' size, and is best kept at its own pixels.

`campy-live` says each camera's scale at the start, with a warning for each camera `--camera-fit model` resized:
```
Cameras of different sizes: Camera0 1280x1024; Camera1 1280x1024; Camera2 1280x1024; Camera3 1920x1200 at 0.667 (1280x800), each into a 1280x1024 frame (the model's frame size, as sleap-nn fits each frame). Warning: Camera3's animals are 0.667 times their size in its own frames. ...
```
The panel's checks say the same before a start, and `campy-live-session.json` keeps it (`camera_fit`: each camera's frame, scale and fitted size, and the shared frame), with each camera's frame size (`frame_shapes`).

What it costs: the centroid model runs on the shared frame for every camera. With a model of its own frame size (`--camera-fit model`) that is the model's frame, the same as before. At each camera's own pixels, the smaller cameras are padded up to the largest: one 1920 × 1200 camera beside three 1280 × 1024 ones is 1.76 times the centroid model's pixels of four 1280 × 1024 cameras (estimated from the pixel counts, not measured). The instance model's crops are the same size either way. The sets are still copied to the GPU in one copy, of the largest camera's size for every camera.

**How it was checked.** In each check, two emulated cameras played the same 5-mouse clip, one of them at another size, and ran the rigs' trained models in one set. The resized camera's keypoints, put back on the other camera's pixels, were then compared with the other camera's in the same set:

| Rig, GPU | Second camera | `--camera-fit` | Keypoints: median, p90, p99 | Within 5 px | Same number of mice | Skipped |
|---|---|---|---|---|---|---|
| Dell Precision 7875, NVIDIA RTX 4000 Ada (1 December 2026) | enlarged to 1920 × 1536 | `model` | 0.055, 0.22, 3.8 px | 99.6% | 99.7% of sets | 0 |
| | | `pixels` | 4.2, 11.4, 42 px | 59% | 95.2% | 0 |
| GMKtec EVO-X2, Radeon 8060S (10 December 2026, campy 2.10.2) | shrunk to 960 × 768 | `model` | 0.15, 2.9, 5.0 px | 99.0% | 99.5% | 0 |
| | | `pixels` | 4.0, 9.9, 66 px | 62% | 83.6% | 0 |

With the model's own frame size, the resized camera tracks as the other does. Shrinking loses more detail than enlarging, so the EVO-X2's p90 is larger. Left at its own pixels, a camera whose animals are another size than the model learned loses keypoints and mice.

Inference on the EVO-X2 took 4.6 ms (p50) with the 960 × 768 camera, against 4.4 ms with two cameras of one size.

On the EVO-X2, the three real FLIR Blackfly S cameras also ran with the trigger Arduino, one of them cropped to a centred 960 × 768:
- every camera saved 3,600 of 3,600 frames in each 60-second recording, its video at its own size;
- `campy-live` (2D) tracked 3,600 sets, none skipped;
- `campy-live-view` drew all 3,600 results.

| Camera2's size | `--camera-fit` | Inference, p50 / p99 | Latency to keypoints, p50 / p99 |
|---|---|---|---|
| 1280 × 1024 | (all one size) | 5.6 / 5.7 ms | 6.3 / 6.7 ms |
| 960 × 768 | `model` | 5.9 / 6.0 ms | 6.5 / 6.9 ms |
| 960 × 768 | `pixels` | 5.8 / 5.9 ms | 6.4 / 6.8 ms |

The `model` run was made twice, with the same results. A last recording at 1280 × 1024 confirmed that the camera went back to its whole frame. The cameras saw a test scene with no mice, so these runs check timing and frames, not tracking.

`campy-live-view` shows each camera whole in its own shape ([Watching it live](live-view.md)), and `campy-cage` scores a picture only against calibrations of its own size.

Not supported yet: grey cameras beside colour ones in one set (`campy-live` stops and says so).

A model meant for such a rig is best trained with `max_height` and `max_width` set on purpose: left empty, sleap-nn takes them from the largest frame in the labels, and enlarges the smaller cameras' frames to it ([Models](models.md#check-two-settings-when-you-reuse-an-old-config)).

## Opening a tracked recording in LUC3D

`campy-session` runs `campy-live-export` itself after a clean stop (`post: export`, above). By hand: after the recording, `campy-live-export` turns `campy-live`'s log into files that [LUC3D](https://github.com/talmolab/luc3d) opens with the results already on the videos: each camera's 2D predictions and, if `campy-live` ran with `--calibration`, each animal's 3D pose and identity. Run it in the inference environment, which has the `sleap-io` package it needs (it comes with sleap-nn):
```
campy-live-export <recording folder> --log campy-live_<date_time>.npy
```
The recording folder is the one `campy-acquire` made, with one folder per camera. The export writes into it:

- **`campy-live.slp`**: everything in one file. In LUC3D, use File > Load SLP and pick it. When LUC3D asks where the videos are, pick the recording folder; it finds each camera's video by the folder's name. Each camera shows its 2D predictions. With 3D, each animal on each frame is grouped across the cameras with its identity ("animal 0", "animal 1", ...) and its 3D pose, as LUC3D's own triangulation would group it, so the 3D view, the reprojections and the identity timeline work at once.
- **`<camera>/campy-live.slp`, `calibration.toml` and `skeleton.json`**: the same 2D in LUC3D's session-folder layout. Use File > Load Session Folder and pick the recording folder. This gives the 2D only, which LUC3D can triangulate itself. It is also how to open a recording tracked without `--calibration`. `calibration.toml` holds only the recorded cameras, under campy's camera names.
- **`points3d.h5`**: the 3D alone, as plain arrays (`points_3d` is frames × animals × nodes × xyz in mm, NaN where unseen, with `frame_indices`, `campy_frames`, `track_names` and `node_names`), for analysis outside LUC3D. LUC3D's File > Load 3D points also reads it, as 3D poses not linked to the 2D.

How the frames line up: `campy-live` skips the sets that arrive while it is busy, so those frames have no predictions. Every prediction goes on the video frame that holds it, found through each camera's `frametimes.npy`. If campy's writer dropped frames from one camera's video, that video runs behind the others in LUC3D from there on. Its 2D still land on its own correct frames, and `campy-live-export` says from which frame. After a crash, only the frames each video holds count; predictions for frames that never reached it are left out, and the export says how many. The export also checks that the log belongs to the recording: each row's host times must match the recording's `hosttimes.npy`.

The summary tells the export the skeleton, the calibration and the number of animals. Logs from campy 2.1.0rc6 and earlier lack the skeleton's edges: add `--skeleton <the instance model's folder>`. If the calibration is not at the path `campy-live` used, give `--calibration`. If the summary is missing because `campy-live` was stopped by an error, also give `--cameras`. The `.slp`'s provenance keeps the recording's `session.json` and `campy-live-session.json`, with the animal IDs. The identities stay "animal 1", "animal 2", …, because campy-live doesn't know which animal ID each one is. With `--calibration`, the export says so if that file isn't the one `campy-live` tracked with.

Checked on the EVO-X2: three emulated cameras played the 5-mouse clips for 30 s while `campy-live` tracked them in 3D (1,791 sets, 3 skipped). In LUC3D, every 2D point and 3D pose sat on the frame its set came from, and LUC3D's reprojection error of `campy-live`'s 3D was 2.1 px.

Long recordings: the export no longer needs much memory, however long the recording. It used to let sleap-io build the whole file in memory first, which took 5.6 minutes and 20.7 GB for an hour of 3 cameras at 60 fps with 5 mice, so a day's recording could not be exported at all. It now writes the files a piece at a time, and the files come out the same, value for value. Measured on the EVO-X2 (Linux) with copies of a real 30-second recording strung together: an hour takes 9 seconds and 0.2 GB of memory (13 seconds and 0.3 GB on an M-series Mac), and a whole day (5,158,080 sets, a 17.8 GB log) takes 3.2 minutes and 0.95 GB, the same when the log has to be read from disk rather than from memory. Tools that report a process's memory show much more for the day, 18.9 GB, because they count the parts of the log the export has read; those are only a copy of the file, which the computer drops and reads again when it needs the memory. Held to 3 GB of memory in all, the day still exported, in 4.6 minutes instead of 3.2, so a computer with 4 GB to spare is enough. The files take about 3 GB per hour of recording, 73 GB for the day: `campy-live.slp` 37 GB, each camera's own `.slp` 9.5 GB, `points3d.h5` 7.5 GB. Leave room for them on the recording's disk.

Opening a long recording in LUC3D is a different matter, because the browser has to hold what it opens. File > Load SLP reads the whole file at once: 10 minutes (257 MB) opened fine, but a whole hour (1.5 GB) ran the browser tab out of memory. LUC3D reads big files a frame at a time in two other places, and both opened the hour: File > Load Project, picking `campy-live.slp`, shows the 3D groups but labels the animals only by their tracks ("animal 0", "animal 1", ...), not as LUC3D identities; File > Load Session Folder shows the 2D. To see a stretch of a long recording with everything, identities included, export just that part with `--frames FIRST:LAST`, given in campy's frame numbers, and open it with Load SLP. It lands on the right frames of the full videos (campy's frame numbers are LUC3D's too, unless campy's writer dropped frames). `--force` replaces the previous part's files.

## Testing without cameras

campy's emulated cameras (`cameraMake: "emu"`) stand in for real ones: each plays a recorded video in a loop, at `frameRate`, and `campy-acquire` records it and copies every frame into the live feed as it would a real camera's. This tests the whole pipeline, encoder included, with real animals and no hardware. Camera n plays `<videoFolder>/<cameraNames[n]>/<videoFilename without its first 3 characters>`, so with `videoFilename: "emuclip.mp4"` each camera plays the `clip.mp4` in its folder:
```
cameraMake: "emu"
numCams: 3
cameraNames: ["Camera1", "Camera2", "Camera3"]
videoFolder: "C:\\campy_data\\replay"     # Camera1\clip.mp4, Camera2\clip.mp4, Camera3\clip.mp4
videoFilename: "emuclip.mp4"
frameRate: 60
pixelFormatInput: "gray"                 # one channel per frame, as a Mono8 FLIR camera's
liveFeed: True
```
Each run's recording goes into a new folder inside `videoFolder`, as usual, and the clips stay where they are. As with a hardware trigger, campy starts every emulated camera at the same moment once all are ready, so frame n of each camera reaches the computer within a few milliseconds of the others', as with real cameras on a trigger. Each emulated camera used to start on its own, and `campy-live` counted every set as misaligned. Use videos of the same length, recorded together, so that each set of frames shows one moment. Each test machine recorded three emulated cameras playing a 5-mouse session at 60 fps for 60 s while `campy-live` tracked them in 3D, and kept all 3,600 frames per camera. With campy's defaults since pull request 147, which run the networks as compiled engines, the Precision 7875 and the Pro Max Slim skipped no set and the EVO-X2 skipped 2. Frame to 3D pose took 4.1 ms on the Precision 7875, 8.1 ms on the EVO-X2 and 8.2 ms on the Pro Max Slim. With 2.1.0rc7's defaults it took 5.2, 12.8 and 14.8 ms, and with 2.1.0rc6 13.3, 18.6 and 27.6 ms. The hardware guide has all of them. [Recording with campy-acquire](acquire.md#emulated-cameras-cameramake-emu) explains the details.

## On Linux (AMD, ROCm)

- **First use of a model**: AMD's MIOpen library tunes every new convolution shape the first time it sees it, so the first warm-up of a new model can take about 10 s. The tuning is cached for later runs.
- **Disk stalls**: some SSDs stop completing writes for 10–16 s. The EVO-X2's config (`configs/campy_config_evox2.yaml`) holds up to 60 s of frames in memory (`writeQueueMaxSec: 60`) so a stall drops nothing. Better still, record to a second drive.
- **Encoding**: VA-API runs on the same GPU as inference. On the EVO-X2 that cost inference only a few percent.
- **Pinning the 3D step makes it slower on the EVO-X2** (`--pose3d-cpus`, pull request 442, 13 November, under the rig lock, `RIG_CLEAN`, with numba). Its 16 cores are two dies of 8 (CPUs 0–7 with their second threads 16–23, and 8–15 with 24–31), each with 32 MB of cache. In the replay check, nothing pinned: 3D step 0.64–0.68 ms, frame to 3D 7.0–7.1 ms. With the 3D thread alone on the second die and the rest of `campy-live` and the feeder on the first: 1.12–1.30 and 7.7–8.2 ms. With the 3D thread on 4 of the second die's cores and the feeder on its other 4: 0.88–0.90 and 7.2 ms. Recording 3 emulated cameras with VA-API, nothing pinned: 0.81–0.82 and 7.5 ms; pinned either way, 0.78–1.16 and 7.5–8.1 ms. Every set was tracked in every run. Why it is slower wasn't measured. Leave it off there (the default), as on the Windows PCs below; on the Jetson AGX Orin it helps the replay check, but not a recording ([Jetson AGX Orin](jetson.md)).

## On Windows (NVIDIA, CUDA)

- **Sleep**: campy keeps Windows awake while it records (`keepAwake`, on by default). If campy is started over SSH while nobody is signed in, Windows refuses the screen part of that request: set the screen timeout to Never as well (Settings > System > Power).
- **Latencies in 15–16 ms steps (fixed)**: on Windows, up to Python 3.12, Python's `time.monotonic` moves in steps of 15.6 ms. campy used to take its host times from it (`hosttimes.npy`, the live feed, and `campy-live`'s timestamps), so the latencies `campy-live` reported there came in 15–16 ms steps (15, 16, 31, 32, 47 ms...). Since pull request 118, campy takes every host time from Windows' precise clock instead (`time.perf_counter_ns`, QueryPerformanceCounter, which Python 3.13 uses for `time.monotonic` anyway): one clock in every process, so the camera processes, `campy-live` and `campy-live-view` still compare their times directly, and latencies are exact to well under a millisecond (on the Pro Max Slim, a 60 fps recording's `hosttimes.npy` then showed frames 16.6 ms apart, and `campy-live` read each set 0.9 ms after its last frame arrived, where it used to say 0, 15 or 16 ms). Inference times were always precise. Latencies measured on Windows before this, such as the hardware guide's 31 / 32 ms, are rounded to those steps. A program that writes frames into the live feed itself (a replay script, say) must stamp them with the same clock, `campy.clock.HostNs`: with `time.monotonic_ns`, a different clock on Windows, the latencies `campy-live` reports mean nothing (40–56 ms in a replay whose real latency was 13 ms).
- **Encoding on the Intel iGPU** (Quick Sync, `gpuMake: "intel"`) keeps the encoder off the inference GPU.
- **The GPU's clock**: an NVIDIA GPU chooses its own clock speed from how busy it looks. Live tracking gives it a short burst of work for each frame, and that didn't look busy: on the Pro Max Slim's RTX 2000 Ada the clock sat at 780 MHz of its 2,500 while tracking, and fell to 210 MHz while `campy-live` waited for the recording to start. So `campy-live` keeps a tiny piece of the GPU busy, at the lowest priority, from the end of its warm-up until it ends (`--hold-gpu-clock`, on by default with NVIDIA and AMD GPUs; [the first sets](#the-first-sets-after-waiting-for-the-feed) say why it starts then). The models' work goes first, so it isn't slowed. That took the time per set from 27.6 to 13.2 ms with 3 mice in view, so the same models now fit 60 fps, and the first sets of a recording are no longer slow. The cost is about 20 W more while waiting, for at most 10 minutes without a feed. `--hold-gpu-clock off` turns it off. While the frames come, `campy-live` reads the GPU's clock every half second and spins 1 block, or 2 if the clock falls with 1 (`--hold-gpu-clock-blocks auto`, or a fixed number). It never spins fewer while the frames come. Until pull request 325, `auto` began at 1 and, after 10 s at full clock, tried none. On the RTX 6000 Ada, which needs 1, the clock fell to about 1,000 MHz within 2 s of that try, and every set was 2–3 times slower for about 1 s until the block was back. Pull request 152 stopped the retries (before it, p99 was 5.1–5.7 ms; after, 1.7–2.0), but the first run after each restart still tried once: on 7 November that run's p99.9 was 3.45 ms and its slowest set 6.4 ms, against 1.94 and 4.6 ms with the try gone. On the Pro Max Slim the same try cost 2 s of sets 12–23% slower and 10 s of a second block. A block added while the frames come stays for the rest of the run, and later runs on that GPU start with it until the computer restarts (`gpu_clock.json` in `--engine-cache`, by the GPU's UUID). One spinning block costs the models 0.02–0.16 ms per set when the clock is already up (a second block: RTX 6000 Ada 1.67 → 1.70 ms, RTX 4000 Ada 3.31 → 3.41, Pro Max Slim 5.60 → 5.76), and on the RTX 6000 Ada about 20 W (128 W with it, 108 W in the 2 s before its clock fell without it). A GPU that keeps its clock with none, as the Pro Max Slim's card did right after a restart in October, is better off with `--hold-gpu-clock-blocks 0`. On 7 November, up for two days, it no longer did: with none, it ran at 1,845 MHz and 6.86 ms per set, against 5.60 ms with 1 block. It reads the clock through NVIDIA's NVML (the `nvidia-ml-py` package, if installed in campy-live's environment), else `nvidia-smi` (a small program that `campy-live` starts and ends; it ends with `campy-live` even when `campy-live` is killed or crashes, so it never keeps polling the GPU or holds a folder open after), and on AMD from the driver. AMD's GPUs slow down too, less: the EVO-X2's ran the default models at 2,117 of its 2,900 MHz, 9.9 ms per set instead of 8.9, so the hold is on there by default as well. On the EVO-X2, whose AMD GPU shares one chip with the CPU, the 1 block matters even though its clock reads high without it. With none, its GPU clock still read 2,650–2,850 MHz, yet every set took about 1 ms longer and the CPU's 3D step too. So the whole chip slows down between sets in a way the GPU clock doesn't show. With 5 mice, 3 cameras, `--fixed-crops --cuda-graphs`, two replays each: 0 blocks 13.7 / 14.2 ms per set (p50 / p99), 3D step 1.3–1.5 ms; 1 block, which `auto` now keeps, 12.8 / 13.0 ms, 3D step 0.85 ms (with `--fast-upsample`, 10.6 / 10.7–10.8 ms). The chip ran at its power limit, about 85 W, in every one of those replays (the replay's own video decoding included), so the block cost no measurable power there. Since pull request 325, `auto` keeps that 1 block on every GPU. A number (`--hold-gpu-clock-blocks 0`, `1`, `2`) still overrides `auto` everywhere.
- **Hybrid Intel CPUs**: `campy-live` runs itself on the performance cores at High priority, and moves campy-acquire's camera processes and encoders onto the efficiency cores when their feed appears (`--cpus auto`, `--priority auto` and `--campy-cpus auto`, the defaults). With 3 cameras recording, that saved about 2 ms per set. `python -m campy.cpus` lists which cores are which. `--cpus none --campy-cpus none` leaves both programs where Windows puts them. When `campy-live` ends (stopped, or crashed mid-recording), it puts campy-acquire's processes back on the CPUs they had before, so a recording that goes on without it gets every core back. The move needs a campy-acquire from this version on, whose live feed reports its processes; with an older one, `campy-live` says so and leaves campy-acquire alone.
- **The 3D step on cores of its own doesn't help on Windows either** (`--pose3d-cpus`, pull request 442, 13 November, the replay check (30 s) and 3 emulated cameras recorded while tracked (60 s), two runs of most layouts, under the rig lock, all `RIG_CLEAN` but two default runs on the Pro Max Slim). On Windows it works through CPU sets: the process's default ones keep the rest of `campy-live` off the CPUs given, and the 3D thread gets its own. The 3D step and frame to 3D, p50:
  - **Dell Pro Max Slim FCS1250** (Core Ultra 9 285, one L3 for all cores; `campy-live` on the performance cores but CPU 1, `campy-acquire` on the efficiency cores, the defaults): no difference. Replay 0.67–0.70 / 8.5–8.6 ms by default, 0.64–0.65 / 8.5 ms with the 3D step on performance cores 22–23, 0.70 / 8.6 ms on 23 alone; recording 0.69–0.71 / 7.6–7.7 ms against 0.66–0.67 / 7.6 ms. One of the two pinned recordings skipped 7 sets in one stall (frame to 3D max 146 ms), the other none.
  - **Dell Pro Tower Plus** (the same CPU, RTX A2000): slower. Replay 0.70 / 10.9 ms by default, 0.99–1.20 / 11.1–11.3 ms on cores 22–23 (0.74 / 10.3 ms on 23 alone, one run); recording 0.70–0.72 / 9.1–9.2 ms against 1.11–1.15 / 9.5 ms.
  - **Precision 7875** (Threadripper PRO 7965WX: four dies of 6 cores, CPUs 0–11, 12–23, 24–35, 36–47, each with its own 32 MB L3): slower. Replay 0.85 / 4.3 ms by default; with `campy-live` on 1–11, the 3D step alone on die 2 (12–23) or one core (12–13) and the feeder on die 4: 1.27–1.29 / 4.7–4.9 ms. Recording 0.77–0.79 / 3.7 ms against 1.15–1.16 / 3.9 ms with `campy-acquire` on 24–47. The feeder alone moved to die 4 helped: 0.69 / 4.0 ms (one run).
- **CUDA graphs** (`--cuda-graphs`, on by default with a GPU): each model's GPU work is recorded once and then replayed in one go. The keypoints are identical; on the RTX 2000 Ada it saved about 0.8 ms per set (13.2 to 12.4 ms with 3 mice). Each number of animals found gets its own graph (up to 15 at 3 cameras with up to 5 animals each, 40 at 8), and all of a model's graphs share one block of GPU memory. On the RTX 6000 Ada, `campy-live`'s graphs hold 0.26 GB at 3 cameras and 0.65 GB at 8; with a block per graph, as before, they held 1.7 and 11.2 GB, for the same time per set. `campy-live` says how much its graphs hold when it starts.
- **channels-last** memory layout is the default on NVIDIA GPUs (`--memory-format auto`), and is faster there.
- **A monitor** plugged into the inference GPU looked like it slowed it, but on the Precision 7875 the slowdown turned out to be the interrupt core below: unplugging the RTX 4000 Ada's monitor changed nothing. With two GPUs, plugging the monitor into the other one is still tidy, but not needed for speed.
- **Windows: inference stays off its GPU's interrupt core** (`--cpus auto`, the default, since pull request 212). Nearly every GPU kernel ends with an interrupt that Windows handles on one fixed CPU, about 20 µs each. If `campy-live` runs on that CPU, every kernel launch waits for it: on the Precision 7875 the RTX 4000 Ada's interrupts go to CPU 2, and a benchmark thread there took 16.7 ms per set instead of 8.4. So before it loads the model, `campy-live` runs about 0.1 s of tiny kernels on its GPU, counts each CPU's interrupts and DPCs while they run and for as long without, and leaves the CPU that took them out of its own CPUs. It says so when it starts, for example `campy-live on CPUs 0-1,3-47 (all but CPU 2, which handles the NVIDIA RTX 4000 Ada Generation's interrupts)`, and `campy-live-session.json` keeps what it found under `cpus`. On a CPU with one kind of core it stays at normal priority; on a hybrid Intel CPU it takes the performance cores without that CPU, at High priority as before, and `campy-live-view`'s `c` key keeps it off that CPU too. When no CPU stands out it pins as before and says why; `--cpus none`, `all` or a list skip the test. `python -m campy.cpus --gpu 1` says which CPU handles GPU 1's interrupts (torch's numbering). Windows picks the interrupt CPU and may change it after a restart or a driver update, which is why `campy-live` looks each time it starts. On the Precision it found CPU 2 for the RTX 4000 Ada and CPU 0 for the RTX 6000 Ada in every one of 12 starts (78–90% of the test's extra interrupts and DPCs). Replaying 3 cameras with 5 mice and 3D on the RTX 4000 Ada for 60 s, every run `RIG_CLEAN`, inference p50 / p99:
  - without compiled engines or CUDA graphs (`--engine off --cuda-graphs off`, the most kernel launches): 10.1 / 15.9 ms anywhere (two runs, one skipped set) against 10.0 / 12.0 ms off CPU 2 (two runs, none skipped); frame to 3D p99 19.3–19.5 against 15.0 ms.
  - with the default TensorRT engines: 3.3 / 5.2 and 3.3 / 3.4 ms anywhere, against 3.3 / 3.4 ms in both runs off CPU 2. Engines launch few kernels, so only the stretches that landed on CPU 2 (one of the two runs) were slower.
  - with CUDA graphs but no engine: 6.4 / 6.5 ms either way.
  - On the RTX 6000 Ada (default engines), whose interrupt CPU is CPU 0, which Windows already keeps programs off: 1.6 / 1.7 ms in both runs anywhere and in two of three runs off CPU 0; the third, the first after its engines were built, had one 10 s stretch with p99 5.9 ms (1.6 / 5.4 over the run).
  - On the Dell Pro Max Slim's RTX 2000 Ada (27 October, same replay, two runs each, every run `RIG_CLEAN`, GPU at 2,490 MHz), the interrupt CPU is CPU 1, one of the performance cores, so `campy-live` used to run on it. Before is `--cpus performance` (the old default: all 8 performance cores at High priority), after is the new default (the performance cores but CPU 1). The gain there is small, since the GPU's own work is most of each set: with the default TensorRT engines 5.5 / 6.3 and 5.5 / 5.7 ms before against 5.5 / 5.7 ms in both runs after; without engines or CUDA graphs 14.0 / 14.9–15.1 ms against 14.0 / 14.5–14.6 ms (frame to 3D p99 18.5–18.8 against 18.2–18.5 ms; 0–1 skipped sets either way); with CUDA graphs but no engine 12.4 / 12.6 ms either way. The test found CPU 1 in all 12 starts there (83% of its extra interrupts and DPCs).
  - Linux doesn't need it, and `campy-live` doesn't look there. On the EVO-X2 (27 October, Ubuntu, ROCm, same replay, every run `RIG_CLEAN`), the GPU's interrupts all go to CPU 30 (`/proc/interrupts`, IRQ 150; irqbalance is off), but ROCm raised only about 100 a second during a replay, against about 85,000 a second for the benchmark on Windows: it doesn't interrupt for each kernel. Keeping `campy-live` off CPU 30 changed nothing: with the default compiled models 5.5 / 5.6–5.7 ms per set either way (two runs each), and uncompiled 10.2 / 11.2–11.4 ms off CPU 30 against 10.2 / 11.3–11.5 ms as today. Pinned to one CPU, CPU 30 was no slower than CPU 29: uncompiled 11.7 / 14.4 ms on CPU 30 against 11.7 / 14.5 on CPU 29, compiled 5.5 / 5.6 against 6.0 / 7.9 (one run each; CPU 29 doesn't take the GPU's interrupts, so that difference is something else). One CPU is slower than many for the uncompiled models, wherever it is.
- **Dell PCs slow down every 15 minutes**: Dell Optimizer's TechHub agent reads the embedded controller through the BIOS twice every 15 minutes, and the BIOS can stop every CPU core while it works, for up to about 1 ms at a time. On the Precision 7875 (7 November, every run `RIG_CLEAN` but one, in which Edge used 2.8 cores before the replay started) a 200 s replay on the RTX 6000 Ada took at most 1.98 ms per set (frame to 3D at most 6.81 ms) in its 11,287 sets outside the agent's 9 s of reads, and up to 6.43 ms (frame to 3D 9.35 ms) in the 591 sets during them. Every set slower than 1.5 times the median came during them. Its second, shorter batch of reads 5.6 minutes later slowed 3 sets on the RTX 4000 Ada from 3.3 to 5.0–5.3 ms. campy can't avoid them. Turning the agent off does: with the DellTechHub service stopped and its helper programs ended, the 600 sets of the same 10 s a quarter-hour later took at most 1.74 ms (frame to 3D 5.96 ms). Stopping only the service changed nothing, because its helpers kept reading. On the Pro Tower Plus (9 November, RTX A2000, 3-camera replay at 60 fps, 5 animals) the agent's 15-minute reads go directly, not through the BIOS, and slowed nothing. Its other commands through the BIOS, mostly in the first quarter-hour after it started, did. With the agent on, for 31 minutes: 19 of 110,998 sets over 15 ms from frame to 3D, the slowest 24.8 ms. With it off, for 15 minutes: 1 of 53,398 (16.2 ms). No set was skipped in either. `tools/windows/check_firmware_pauses.ps1` shows whether a PC has them, and `tools/windows/keep_dell_techhub_disabled.ps1 -Install` keeps the agent off after a Dell update turns it back on ([Hardware guide](hardware-guide.html), "On a Dell PC, Dell's TechHub agent slows live tracking every 15 minutes").
- **Two GPUs**: run `campy-live` on one and let campy's encoders use the other. torch numbers GPUs fastest first unless told otherwise, and `nvidia-smi` by their slot, so start `campy-live` with `CUDA_DEVICE_ORDER=PCI_BUS_ID` and `CUDA_VISIBLE_DEVICES=<the GPU's nvidia-smi index>`. Give the cameras the other GPU's `gpuID` for NVENC. On the Precision 7875 that is `CUDA_VISIBLE_DEVICES=0` (RTX 6000 Ada) for `campy-live` and `gpuID: 1` (RTX 4000 Ada, which also drives the monitor) for the encoders; while it recorded, `nvidia-smi` listed `campy-live` only on the first and ffmpeg only on the second.

## On a Jetson (NVIDIA, CUDA on Arm)

An NVIDIA Jetson AGX Orin runs `campy-live` with the same defaults as an NVIDIA PC: fixed crops, CUDA graphs and TensorRT engines (`--engine auto`, once `tensorrt` from JetPack and `onnx` import). Setting it up, and every measurement, are on [Jetson AGX Orin](jetson.md). In short, measured on 11 November 2026 with JetPack 7.2.1 at full power (MAXN, clocks held):

- **3 cameras at 60 fps fit**, with 5 mice and 3D: in the 5-mouse replay, every one of the 3,600 sets, inference 10.1 / 10.4 ms (p50 / p99), to 3D 14.5 / 15.8 ms, with the EVO-X2's accuracy (2D 3.8 px, 3D 4.2 mm, 2 identity switches). The EVO-X2 takes about half that. 8 cameras fit at 30 fps (22.7 / 22.9 ms per set in the benchmark), not at 60.
- **TensorRT matters more here**: `torch.compile` took 16.3 ms per 3-camera set against TensorRT's 9.6, and plain PyTorch 23.3.
- **Recording uses the Orin's own encoder** (`gpuMake: "jetson"`, since pull request 403: GStreamer encodes, ffmpeg writes the MP4). 3 cameras at 60 fps recorded in H.265 while they were tracked in 3D: every frame recorded, tracking as fast as with the CPU encoder, about a fifth of a core per camera. It keeps up with 8 cameras at 60 fps in H.264, 7 in H.265 at quality 21, and takes at most 8. The CPU path (`gpuID: -1`, `preset: "ultrafast"`, libx264) works too, at three quarters of a core per camera.
- **The 3D step runs on the CPU**, 2.3 ms a set since pull request 420 (2.8 ms before it), against about 1.1 ms on the EVO-X2 before it; that pull request takes about a fifth off on both, with the same results to the last bit. With numba installed (pull request 421) it takes 1.9 ms, with the same results again. Keeping `campy-live` on one cluster of cores (`--cpus 4-7`) and what feeds it on another takes about 0.25 ms off it; numpy's thread count and the desktop make no difference, and running it on the GPU through PyTorch was slower, not faster ([Jetson AGX Orin](jetson.md#the-cpus-share-which-cores-and-numpys-threads-12-november)). Its own cluster of cores (`--pose3d-cpus 4-7`, pull request 442) takes 0.4 ms off it, and 0.6 ms off frame to 3D in the replay check; in a recording, frame to 3D gains only 0.2 ms at the median and loses 0.4–0.5 ms at p99, so it is off by default.

## On an Intel GPU (`--device xpu`)

Since pull request 326, `campy-live` also runs on Intel's Arc GPUs, with PyTorch's build for Intel GPUs (PyTorch calls the device `xpu`). `--device auto` picks one when there is no NVIDIA or AMD GPU. Everything `campy-live` does on NVIDIA works there too: fixed crops, one graph for the whole set (PyTorch's XPU graphs, which work like CUDA graphs), fp16, and compiled networks with `torch.compile`. Intel's own inference library, OpenVINO, works as well (`--engine openvino`). Three things don't apply there:

- **TensorRT**: NVIDIA only.
- **The clock hold** (`--hold-gpu-clock`): NVIDIA and AMD only. The B50 below ran at 2,000–2,300 MHz under load without it, at 35–49 W of its 70 W.
- **fp16 with `--fixed-crops off`**: sleap-nn's own layer switches to fp16 only on CUDA, so it runs in fp32 there whatever `--precision` says.

### Installing

Make a conda environment of its own for it (PyTorch's Intel build can't share one with the CUDA build), with Python 3.12:

```
conda create -n campy-live-xpu --override-channels -c conda-forge python=3.12 pip
<env>\python.exe -m pip install torch==2.14.1+xpu torchvision==0.29.1+xpu --index-url https://download.pytorch.org/whl/xpu
<env>\python.exe -m pip install sleap-nn==0.3.5 openvino==2026.4.1 onnx --extra-index-url https://download.pytorch.org/whl/xpu
```

then install campy into it as for the other `campy-live` environments ([Two Python environments](#two-python-environments)). Keep pip from replacing PyTorch with the CUDA build: if it tries, pin `torch==2.14.1+xpu` and `torchvision==0.29.1+xpu` with a constraints file (`-c`). PyTorch's Intel build brings its own Triton. Check it with `<env>\python.exe -c "import torch; print(torch.xpu.is_available(), torch.xpu.get_device_name(0))"`.

On Windows, `torch.compile` also needs Microsoft's C++ compiler, from the free Visual Studio Build Tools with the "Desktop development with C++" workload (`vs_BuildTools.exe --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended`, about 3 minutes). It doesn't need to be on `PATH`: `campy-live` finds the Build Tools with Visual Studio's own `vswhere` and loads their environment itself. Without them, `--engine auto` uses OpenVINO, and `--engine compile` stops with the reason. On Linux (not tested) it needs a C++ compiler such as `g++`.

### How fast (an Intel Arc Pro B50, in a virtual machine)

Measured on 7 November 2026 with the benchmark (`bench/sleap_infer_bench.py --device xpu --fixed-crops --cuda-graphs --engine compile --cpus auto --precision fp16 --pace 60`, and `--engine off` or `openvino`), on a 16 GB, 70 W Intel Arc Pro B50 passed through to a Windows 11 virtual machine with 8 virtual cores of a Core i9-14900 and 31 GB of memory. Intel's driver was 1.15.39183, with PyTorch 2.14.1+xpu and sleap-nn 0.3.5. **Every number here was measured in that virtual machine.** There was no B50 outside one to compare against, so what the VM costs isn't known. The GPU is passed through to the VM, but its CPU cores are virtual. The VM has no cameras, so `campy-live` itself didn't run on frames there: the benchmark times a set with `campy-live`'s own code (`FixedCrops`), as for the other machines. Runs used 1,000 timed sets (the NVIDIA cards' sweeps used 2,000), under the rig lock (`rig.py`).

The trained 5-mouse pair (centroid scale 0.25, output stride 2; centered instance 320 px crop at scale 0.5, max stride 32, 24 filters), per set of 3 or 8 frames, p50 / p99:

| How the networks ran | 3 cameras | 8 cameras |
|---|---|---|
| `torch.compile`, one XPU graph (`--engine auto` with the Build Tools) | **9.9 / 10.3 ms** | **23.5 / 23.8 ms** |
| PyTorch, one XPU graph (`--engine off`) | 13.8 / 14.8 ms | 35.0 / 35.2 ms |
| OpenVINO (`--engine openvino`; no graph) | 16.4 / 20.5 ms | 30.3 / 34.5 ms |
| for comparison, compiled: RTX A2000 / RTX 2000 Ada / RTX 4000 Ada | 6.9 / 5.3–5.5 / 3.4 ms | 20.9 / 15.4 / 8.7 ms |

So the B50 tracks this pair on 3 cameras at 60 fps with room to spare, and on 8 cameras at 30 fps, not 60. Every trained-pair run was `RIG_CLEAN`. Of the 32 model sizes in the hardware guide, compiled, it fit all 32 at 60 fps with 3 cameras (worst p99 16.5 ms, `RIG_CLEAN`), and 5 at 60 fps and 26 at 30 fps with 8 cameras (worst 41.5 ms; flagged by small disk reads of Windows' SysMain service, under one core of other CPU use). That is about the RTX A2000's count at 8 cameras, slower at 3.

- **`torch.compile` is the fastest here**: about 30% less time per set than plain PyTorch. The first compile took 2–3.5 minutes per model pair, during the warm-up; later starts read the kernels back from `--engine-cache`, and the first set then took about 7 s.
- **OpenVINO is slower live**, though its networks alone are faster than plain PyTorch's (1.7 + 6.5 ms against 3.2 + 10.0 ms for the two networks at 3 cameras). OpenVINO keeps its own GPU memory, so each network's input and output go through the computer's memory, about 0.7 ms each way, and its networks can't be recorded into the set's graph.
- **Memory layout**: channels-last (the default) is faster in plain PyTorch (13.8 against 15.8 ms) and the same with `torch.compile` (9.9 either way).
- **Accuracy**: in every run the graph gave exactly the same output as the same steps without it, compiled or not. campy's tests pass on the B50; in fp32 the fixed crops' centroids there can differ from sleap-nn's own layer by about 0.00001 px (with some of the tests' random weights), where on the CPU and CUDA they match exactly. Not checked: how far `torch.compile`'s or OpenVINO's fp16 moves the keypoints from fp32 on this GPU, and the B50's keypoints against an NVIDIA card's.

## A tracked recording in one command (campy-session)

`campy-session run <config>.yaml`, in the recording environment, starts `campy-live` (in the inference environment), `campy-live-view` and `campy-acquire` from one config, and ends them together. The config holds campy-acquire's keys plus a `live:` section (the trained models, `animals`, `calibration`, `env`, more campy-live `args`) and an optional `view:` section. Every program's output goes into the recording's folder (`logs/`), and so do `campy-live`'s results. `campy-session register-live`, run once in the inference environment, tells it where that environment is; `live.python` in the config does the same. After a clean stop it runs the `post:` section's steps: remux the videos to plain MP4 (each checked packet by packet), `campy-live-export`, an optional copy to another folder or computer, and your own commands. `campy-session post <folder>` runs them again by hand. `campy-session panel <config>.yaml` does the same from a page in the browser, for those who'd rather not use a terminal: Start, each camera's thumbnail and health, disk space, warnings, bookmarks, Stop. `campy-session shortcut <config>.yaml` puts an icon on the desktop that opens it ([Recording a session from the desktop](recording-a-session.md)). The recording comes first: campy-acquire is never killed, and it records on if `campy-session` or `campy-live` stops. See [Live tracking](live-tracking.md#in-one-command-campy-session).

## Live pose estimation (liveFeed, campy-live)

With `liveFeed: True` (or `--liveFeed True`), each camera process also copies every frame it grabs into a ring of shared memory, named `campy-live-0`, `campy-live-1`, ... for cameras 0, 1, ... (`liveFeedName: "campy-live"`), holding the newest `liveFeedSlots` (8) frames, each with its frame number, its camera timestamp, and when it reached the computer (as in "hosttimes.npy"). It is one copy per frame (0.05 ms for a 1280x1024 frame on the EVO-X2), and campy never waits for whatever reads it: a reader that falls behind finds the frames it missed replaced by newer ones. Each ring also says which folder its camera records into, so `campy-live-view` can put its bookmarks beside the recording. If the feed fails, the camera says so once and records on without it. Off by default.

`campy-live` reads the feed and runs a SLEAP top-down model (sleap-nn) on the cameras' frames as campy records. Each time, it takes the newest set of frames that every camera has (the same frame number on each), runs the model on the set as one batch, logs the keypoints, and goes straight back to the newest set. A set that came while it was busy is skipped and counted, never queued, so it is never more than one set behind. It runs in its own Python environment, the one with torch and sleap-nn: it imports only numpy and campy's `livefeed`, `liveresults` and `frametimes` modules, so the camera drivers are not needed there. In that environment:
```
pip install --no-deps -e <campy folder>     # or: PYTHONPATH=<campy folder> python -m campy.live ...
campy-live --cameras 3                                      # random-weight models of the benchmark's sizes
campy-live --cameras 3 --model sleap --centroid <centroid model folder> --instance <centered-instance model folder>
```
Start it before or after `campy-acquire`. It waits for the feed, and ends when the recording does (or at Ctrl-C). `--ready-file <path>` makes it write that file (JSON: its pid and the time) once its models are loaded and warmed up, as it starts waiting for the feed, so a program that starts `campy-acquire` after it knows when to. `--stop-file <path>` stops it, as Ctrl-C does, once that file is there: for a program that started it without a console. It writes `campy-live_<date_time>.npy`, one row per set (frame number, each camera's host time, the keypoints and their confidence, the centroids, and when the set was read and finished), and a summary `.json`: sets processed and skipped, the latency from frames to keypoints, and the skeleton, calibration and number of animals (for `campy-live-export`). It also writes "campy-live-session.json" into the recording's folder (found from the feed): the models' folders and SHA-256s and the settings they were trained with, the calibration's SHA-256, every option and whether it was given, its environment, and how it ended ([Recording folders](recordings.md#campy-live-sessionjson)). Like `campy-acquire`, it says at startup each changed default it relies on (`--defaults-version 2.1.0`, `--default-warnings off`). `python -m pydoc campy.live` describes the fields and the models. `--model random` (the default) times random-weight models of the sizes `bench/sleap_infer_bench.py` picked, with a fixed number of animals per frame; `--model none` only reads the feed. `--cuda-graphs` replays each model as a recorded CUDA graph. `--fixed-crops` crops `--max-instances` animals in every frame, padding the missing ones, so the GPU never stops mid-set to report how many it found and the results come back in one copy. With `--cuda-graphs` as well, the whole set is one graph. It gives the same animals and keypoints, and pays when about `--max-instances` animals are in view: with 5 mice it took each set from 15.0 to 13.6 ms on the EVO-X2, and from 10.3 to 2.7 ms on an RTX 6000 Ada ([Live tracking](live-tracking.md#fixed-crops---fixed-crops-on-by-default-with-a-gpu)). Both are on by default with a GPU (NVIDIA or AMD); `--fixed-crops off --cuda-graphs off` turns them off. With `--fixed-crops`, `--engine` runs the two networks as compiled engines, and its default, `auto`, does so with a GPU: TensorRT on NVIDIA where `tensorrt` and `onnx` are installed, otherwise `torch.compile` where Triton is (it comes with PyTorch on Linux). With 5 mice it took the EVO-X2 from 10.6 to 5.9 ms per set (`torch.compile`), the Pro Max Slim's RTX 2000 Ada from 12.6 to 5.8 ms and an RTX 6000 Ada from 2.7 to 1.6 ms (TensorRT), with tracking as good against offline SLEAP. If no engine can be made, `campy-live` says why in one line and runs the networks in plain PyTorch. The first start with a new model or update takes up to about 40 s while the engines are made; they are kept in `--engine-cache` (`~/.cache/campy/engines`), and later starts are quick. `--engine off` turns it off, and `--engine on`, `compile` or `tensorrt` stops `campy-live` if that engine can't be made ([Compiled networks](live-tracking.md#compiled-networks---engine-on-by-default-with-a-gpu)). `--fast-upsample` (default `auto`: on with AMD GPUs when no engine runs) runs PyTorch's slow upsampling layers in a faster memory layout, with the same results.

Frames of one trigger pulse have the same frame number on every camera, as long as every camera starts on the trigger's first pulse (campy starts the trigger once all are grabbing) and none loses a frame before campy gets it. A camera that loses one (`flirFramesLost` in "metadata.csv") numbers its later frames one lower than the others, so its frame of a given number is of the next pulse. `campy-live` counts the sets whose host times are more than half a frame apart (`misaligned`). After 3 such sets in a row, it finds each camera's frame again by the time it reached the computer (its host time): the frame within half a frame of the others', read from the feed's slot fields, without copying any image. From then on it pairs that camera's frame number n − 1 (or whatever the offset is) with the others' n, and says so once on its console. The same happens when a camera loses more frames at once than its ring holds (8). A camera whose newest frames reached the computer less than half a frame apart is left as it is meanwhile: it is catching up on frames its driver held while it was stopped, which all come at once, so their host times say nothing of their pulses. It is paired once its frames come on time again. Each row's `cam_frame` has each camera's own frame number in the set, and the summary's `feed` has each camera's offset at the end and every change, with the set it was made after. `campy-live-export`, `campy-label-pack` and `campy-live-view` use `cam_frame`, so each camera's keypoints go on its own video frame.

**A camera that stops.** When a camera's feed ends (it was unplugged or lost: campy records on with the others) or sends no frame for 1 s while the others send half a second of frames, `campy-live` says so once and leaves that camera out of its sets: tracking, 3D and `campy-rules` go on with the other cameras. `campy-live-view` draws those sets on the other cameras, with the lost camera's last frame dimmed and `CAMERA LOST` across it (before November 2026 the view stopped drawing at all once one camera's feed ended). A FLIR camera plugged back in mid-recording ([`cameraReconnect`](alerts.md#a-camera-unplugged-and-plugged-back-in-camerareconnect)) keeps its feed: while campy waits for it the feed says it is lost, and `campy-live` leaves it out at once, then takes it back once its frames come again, numbered as the other cameras'. Before pull request 431 it waited 1 s for such a camera, as for one that stalls, and the other cameras' sets waited with it: about a second of tracking, 3D and `campy-rules` was lost to every camera at each unplug. Now only the time Spinnaker takes to report the camera gone is lost. In those sets the camera's columns are empty: `cam_frame` −1, `host_ns` 0, its keypoints NaN, `found` 0, and its `members` −1. A camera that stalled is taken back once its frames come again, its frames found by host time as above. The summary's `feed` says how many sets each camera was left out of. When every camera stops at once, as when the trigger pauses between a ChronicRecord session's bouts, no camera is left out and no offset is taken: the sets go on as before when the frames come back. Before November 2026, `campy-live` waited for the stopped camera, and made no set for the rest of the recording, without saying anything. On the Mac (Apple M2), these checks add about 1–2 µs to each set: 0.2–0.3 µs to look at each set's host times, about 0.5 µs to read each set (3–8 cameras) and 0.6–0.9 µs to write its row. Looking for a stopped camera, done only while waiting for the next frame and at most every 10 ms, takes about 0.5 µs a camera. Finding the frames again by host time takes about 11 µs a camera, and only happens after 3 misaligned sets or a camera's return.

Checked on the GMKtec EVO-X2 on 6 November 2026 (dev 704fcd0, trained models, torch.compile, every run `RIG_CLEAN`):

- **Replay with faults.** The rig check's 60-second, 3-camera, 5-mouse replay (with 3D), fed with four faults: camera 1 lost one frame at frame 600 and numbered its later frames one lower; every camera paused for 3 s at frame 1200; camera 2 stalled for 2 s at frame 1800, losing 120 frames; camera 0's feed ended at frame 2700. The feeder kept which trigger pulse each camera's frame was. Of 3,511 sets, 3 paired frames of different pulses, the 3 after the lost frame; then campy-live paired camera 1 by host time (offset −1), and every later set held one pulse. The pause left nothing out and took no offset. Camera 2 was left out after 1 s and taken back when it went on (offset −120). Camera 0 was left out half a second after its feed ended, and the last 15 s were tracked with the other two. The 2D and 3D matched offline SLEAP as in the plain replay (2D median 3.8 px plain, 3.7 px here; 3D 4.2 and 4.4 mm; the same identity pairing, 0.9993, with 2 switches), and the times did not change (inference p50 5.5 ms, latency from the last frame p50 6.1 ms, p99 6.5). 89 sets were skipped: the second spent waiting before the stalled camera was left out, and the half second after the feed ended.
- **Real cameras.** A 100-second recording of the rig's 3 FLIR Blackfly S at 60 fps with `campy-session` and campy-live with 3D, camera 2's process stopped for 0.25 s at 25 s and for 2 s at 50 s. The camera's driver held its frames meanwhile, so none was lost (6,000 frames per camera, `flirFramesLost` 0); they reached campy late. The 0.25-s stop made 1 misaligned set and 7 skipped ones, and nothing else. After the 2-s stop, camera 2 was left out of 62 sets and taken back. As it came back, its held frames were still arriving all at once, and the first pairing by host time gave it an offset of −97; 6 sets later, once its frames came on time, it was paired again at 0. No set was made with the wrong offset: every one of the 5,921 sets paired each camera's own frame number. Latency from the last frame was p50 6.0 ms, as without the stops.

The shared memory's layout is documented in `campy/livefeed.py`, and plain numpy can read it, from any program.

With `--calibration <calibration.toml>` (anipose's), `campy-live` also turns each set into 3D, in the same loop ([3D poses from live 2D predictions](pose3d.md#3d-poses-from-live-2d-predictions-campypose3dpy)): it works out which animal in each camera is the same one, gives each animal an identity (0 to `--animals` − 1) that it keeps from set to set, and triangulates each animal that 2 or more cameras see. The cameras are found in the calibration by campy's camera names, or by `--calibration-names`, in the feed's camera order:
```
campy-live --cameras 3 --model sleap --centroid <folder> --instance <folder> --animals 3 --calibration calibration.toml
```
Each row then also has `points3d` (per animal and node, x, y, z in the calibration's units, mm), `members` (which detection in each camera is that animal), `n_views`, `reproj_px` and `outside_cage`, and the summary gives the latency from frames to 3D.

When the feed's frames for a camera aren't the size its calibration was made at (the calibration's `size`), `campy-live` warns at the start, and the summary lists those cameras (`calibration_size_mismatch`). A camera recording at another ROI, binning or resolution than when it was calibrated gives 3D in the wrong place, with nothing else to show it. Calibrate it again at the size it records at, or record at the calibration's.

#### The cage: 3D outside it is not found (`--cage`)

Sometimes one camera's detection of a mouse is grouped with another mouse's detections in the other cameras. Their lines of sight can still meet, but far from both mice. On the Dell Pro Max Slim FCS1250's 4-camera rig, whose cameras all look at the cage from one side, that place is often below the cage floor or above the cage, sometimes metres away. On six 4-camera recordings of 3 and 5 mice (26 October 2026), 0.2 to 1.1% of the 3D positions landed more than 25 cm from the cage's middle. A closed-loop rule ("mouse in region X", [campy-rules](closed-loop.md)) would act on such a position as if a mouse were there.

So you can draw the cage, once per calibration: in `campy-live-view`, press `k` and click the cage floor's corners, in the same order, in 2 or more cameras, then press Enter ([Watching it live](live-view.md)). campy keeps it beside the calibration, as `<calibration>.cage.json` (`calibration4.toml` → `calibration4.cage.json`): the floor's corners in 3D, its height (200 mm unless you change it) and a 30 mm margin. From then on, `campy-live` (`--cage auto`, the default) treats a mouse whose 3D lands outside the cage as **not found** that frame:
- its `points3d` and `reproj_px` are NaN, its `members` -1 (none of its detections are grouped) and `n_views` 0, and the row's `outside_cage` is 1 for it. `campy-rules`, `campy-live-export` and `campy-live-view` then all treat it as not seen.
- a pair of detections whose 3D lands outside the cage doesn't start a new identity, so no identity number is taken by a wrong pair.
- a mouse whose own 3D (what the next frame is matched against) lands outside keeps the 3D it had, so a wrong grouping isn't what the next frame is matched to.
- a single body point outside the cage, of a mouse inside it, is dropped.

**A box with a 1-inch grid** on its floor and walls needs no clicking: `campy-cage calibration.toml <recording folder> --size 18,10` finds the floor and the walls from the grid, in each camera's video of a recording (the median of 31 frames spread through it, so the animals are gone), and saves the same `calibration.cage.json`, as high as the walls' grid goes. It also checks that each camera's picture matches its own calibration and refuses a cage when two cameras' names look swapped. Run it once per calibration, on the first recording made with it, or let `campy-session` run it after that recording (`post: cage: {size: [18, 10]}`, [The cage, made by itself too](calibration.md#the-cage-made-by-itself-too)). For 8 cameras it took 12.5 s from pictures on an M-series Mac, and 70 s from a 10-minute recording's videos on an 8-core cluster node. Its check pictures, in `calibration.cage_check/`, show where the grid lands on each camera. How it works, and what it measured on the Dell Pro Tower Plus's 8-camera box: [3D poses](pose3d.md#the-cage-from-the-enclosures-grid-campy-cage).

`campy-live` looks at the file once a second. A cage drawn, changed or removed while it runs is used from then on, and the summary (`campy-live.json`) lists each cage it used and from which frame (`cage`), and how many mouse-frames it set aside (`outside_cage`). A cage drawn for another calibration is refused, and said so: its corners no longer land where they were clicked. `--cage off` keeps every 3D position, and `--cage <file>` uses another file. In a `campy-session` config, pass it in `live.args`, for example `args: ["--cage", "off"]`.

On the six recordings, replayed through the same code with the cage clicked on one of them, every position more than 25 cm from the middle was gone. The positions set aside were 0.04–0.07% with 3 mice and 0.3–1.7% with 5, almost all below the floor or above the top, not past a wall. They were often from 2 cameras (31–66%, against 0–3% of the positions kept), with a median reprojection error of 17–21 px (4–7 px for those kept). Without a cage, the replay gives the logged 3D back exactly. The 3D step took 0.04–0.05 ms more per frame, on its own thread beside inference: that is about 0.5% of the 10 ms from frame to 3D on the Pro Max Slim, and doesn't slow the frame rate. The details, and what it did to identities, are in [3D poses](pose3d.md#the-cage). To see what a cage does to a recording of your own:
```
python bench/pose3d_cage_replay.py <recording folder> --cage <calibration>.cage.json
```

### Opening a tracked recording in LUC3D (campy-live-export)

After the recording, `campy-live-export` writes `campy-live`'s results into the recording folder as files LUC3D opens. Run it in campy-live's environment, which has sleap-io:
```
campy-live-export <recording folder> --log campy-live_<date_time>.npy
```
It writes `campy-live.slp`, which holds each camera's 2D and, with `--calibration`, each animal's identity and 3D pose, grouped across the cameras (LUC3D: File > Load SLP, then pick the recording folder for the videos). It also writes `<camera>/campy-live.slp`, `calibration.toml` and `skeleton.json`, LUC3D's session folder for the 2D (File > Load Session Folder), and `points3d.h5`, the 3D as arrays. Each prediction goes on the video frame that holds it, through each camera's `frametimes.npy`. `--frames FIRST:LAST` exports part of a long recording. `--skeleton <model folder>` gives the skeleton's edges for logs from 2.1.0rc6 and earlier, whose summary lacks them. `--calibration` and `--cameras` cover a calibration that has moved and a log with no summary. See [Live tracking](#opening-a-tracked-recording-in-luc3d) and `python -m pydoc campy.liveexport`. Its provenance keeps the recording's "session.json" and "campy-live-session.json", with the animal IDs. The identities stay "animal 1", "animal 2", ..., because campy-live doesn't know which ID each one is.

### Finding the frames to label next (campy-live-flag)

After the recording, `campy-live-flag` reads `campy-live`'s log and finds the sets the model probably got wrong, then picks a few varied ones to label for the next model. It needs only numpy and scipy, and changes nothing in `campy-live`:
```
campy-live-flag campy-live_<date_time>.npy --budget 25
```
With 3D (`campy-live --calibration`) it flags animals a camera missed while the others saw them, identity swaps and jumps, detections the cameras disagree on, and, with or without 3D, too many or too few animals and low scores. Flags close together make one event; it then picks `--budget` sets (10% at random, the rest from the events, each kind of mistake in turn, each pick the least like the ones before, at least 2 s apart), and writes `flags.csv`, `events.csv` and `sample.json` into `<log>_flags/` with a per-camera count of each kind of mistake. See [Models](models.md#finding-the-frames-a-model-gets-wrong-campy-live-flag) and `python -m pydoc campy.liveflag`.

### Labelling them (campy-label-pack, campy-label-merge)

`campy-label-pack <log>_flags/sample.json --recording <recording folder>` writes the picked sets as one SLEAP package for LUC3D: every camera's frame of each set embedded in the file, with `campy-live`'s detections, identities and 3D on them, ready to correct (File > Load SLP). After correcting and saving in LUC3D, `campy-label-merge <name>.pkg.slp <name>.labels.slp` writes the corrected camera frames as a training package and a test package. Test sets are whole minutes of the recording's own clock, kept out of training for good, with no training set within 3 s of one; `--test-into` adds them to a rig's test set, and `--train-into`/`--train-out` add the rest to a copy of a training package. A camera frame with predictions left in it isn't taken. Both need sleap-io (campy-live's environment). See [Models](models.md#labelling-them-in-luc3d-campy-label-pack-campy-label-merge).

### Measuring models, and whether one suits a rig (campy-model-eval, campy-model-fit)

`campy-model-eval <rig's test package> --pair new=<centroid>,<instance> --pair old=<centroid>,<instance>` runs each pair through campy-live's own inference code on the rig's labelled test sets and reports, per pair and camera: missed and extra animals, skeletons on the wrong mouse, the point error (median, p90, p99), and how often the 3D grouped each animal's detections across the cameras, for the random and the flagged test sets apart. `campy-model-fit stats <training package> --out <model folder>` saves the training images' brightness (and the model's id, `model.json`); `campy-model-fit check <model folder> --recording <recording>` warns when a camera's frames are darker, brighter or more saturated than the training images, its animals' brightness differs, or its gamma isn't the training videos'. See [Models](models.md#measuring-a-model-on-a-rigs-test-sets-campy-model-eval).

### Closed-loop outputs (campy-rules)

`campy-rules` reads `campy-live`'s results as they come, checks each set's poses against rules from a YAML file (an animal in a region, two animals' body parts within a distance, one identity or any), and switches TTL outputs on an Arduino Nano ESP32 of their own (the sketch `campy/outputs_board/campy_outputs`). The board watches the camera trigger. It makes trains of pulses locked to the frames itself, such as 3 ms photometry excitation on alternate frames, and says how long after its frame's trigger each output switched. It refuses commands about frames older than `bound_ms`. Everything goes off if `campy-rules` stops or goes quiet. If `campy-live` ends or restarts during the recording, the pose rules go off and the session's trains keep running until the new `campy-live`'s results come ([When campy-live ends or restarts](closed-loop.md#when-campy-live-ends-or-restarts)). `--dry-run` only logs, and `--replay <campy-live log>` tries the rules on a finished recording:
```
campy-rules rules.yaml --port /dev/ttyACM1
```
See [Closed-loop outputs](closed-loop.md) for the wiring, the rules file, safety and latency.
