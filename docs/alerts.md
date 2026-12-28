# Alerts: a message on your phone when a recording goes wrong

A long recording runs overnight with nobody watching. When a camera stops, the encoder falls behind or the disk fills, campy says so on its console, and nobody reads that until the morning. campy's alerts send those problems to you as a Slack direct message within a minute or two, and say when each one is over. A heartbeat on [healthchecks.io](https://healthchecks.io) covers the one thing no program on the rig can report: the computer itself dying (a power cut, a Windows Update restart, campy killed).

This page sets up both, and lists what `campy-acquire` watches as it records. `campy-notify --test` checks the setup.

## 1. A Slack app that messages you

The alerts come from a small Slack app of your own, as direct messages from it to you, so they reach your phone like any other DM. You make it once, for all the rigs:

1. Go to [api.slack.com/apps](https://api.slack.com/apps), **Create New App**, **From scratch**. Name it (say "campy") and pick your workspace.
2. **OAuth & Permissions**, **Bot Token Scopes**: add `chat:write`.
3. **Install to Workspace** (some workspaces need an admin to approve it). Copy the **Bot User OAuth Token**, which starts with `xoxb-`.
4. **App Home**, **Show Tabs**: turn on the **Messages Tab**, where its messages to you show.
5. Your member ID: in Slack, open your profile, **⋮**, **Copy member ID** (it starts with `U`).

To post to a channel instead (one the whole lab watches), invite the app to the channel and give its channel ID as `channel:` instead of `user:`. An [incoming webhook](https://api.slack.com/messaging/webhooks) URL works too (`webhook:`), but a webhook can't edit its messages, so a resolved problem's first message isn't marked as resolved.

## 2. A healthchecks.io check (optional)

1. Make an account on [healthchecks.io](https://healthchecks.io) (the free plan is enough) and **Add Check**, one per rig.
2. Set its **Period** to 1 minute and its **Grace Time** to 5 minutes: campy pings it every minute while it records, and the check alerts 5 minutes after the pings stop.
3. **Integrations**: add Slack (or email), so its alerts reach you too.
4. **Settings**, **API Access**: create an API key (not the read-only one). campy uses it to pause the check when a recording ends cleanly, so the hours between recordings aren't an alert. A paused check starts again at its next ping, the next recording's first.
5. Copy the check's **ping URL** (`https://hc-ping.com/<uuid>`).

## 3. The alerts file on each rig

The tokens go in a file of their own on each computer, never in a campy config: `metadata.csv` copies every config parameter into each recording, and configs get committed. Without the file, campy sends nothing.

The file is `~/.campy/alerts.yaml`, which is `%USERPROFILE%\.campy\alerts.yaml` on Windows. The `CAMPY_ALERTS_FILE` environment variable can name another one.

```yaml
rig: Dell Pro Max Slim FCS1250      # which computer each message says it is from
slack:
  token: xoxb-...                   # the app's Bot User OAuth Token
  user: U0123ABCDEF                 # your member ID: the app messages you directly
  min_severity: warning             # info (start/end summaries too), warning (default) or critical
healthchecks:
  ping_url: https://hc-ping.com/<uuid>
  api_key: ...                      # to pause the check between recordings
```

`slack:` can be a list, for several people or channels, each with its own `min_severity` (for example: you get critical only, a lab channel gets everything). For a ping URL in the slug form (`https://hc-ping.com/<ping key>/<slug>`), add `check: <uuid>` so campy can pause it.

On Linux and macOS, make the file readable by you only, and campy warns if it isn't:

```bash
chmod 600 ~/.campy/alerts.yaml
```

Anyone with the bot token can post as your app. If it leaks, open the app's **OAuth & Permissions** page and revoke it.

Then check it. This sends a test message to each Slack entry and pings and then pauses the check. It says what worked, and exits 1 if anything failed:

```bash
campy-notify --test
```

## What campy-acquire watches

Every recording is watched, however it was started: a thread in `campy-acquire`'s main process reads each camera's counters (frames grabbed, waiting for ffmpeg, given to ffmpeg, dropped) every 2 seconds. That process otherwise only waits for the camera processes, so the cameras never wait for it. Each alert is also said on the console (`Alert: ...`, `Alert resolved: ...`) and written to `alerts.log` in the recording's folder, with or without the alerts file. Without the file, nothing is sent, but the console lines, `alerts.log` and the disk stop below still happen.

| What | When it is an alert | How bad | Over when |
|---|---|---|---|
| A camera sends no frames | it has sent frames, then none for `alertNoFramesSec` (10 s) | critical | frames again |
| Every camera at once | all stopped together (their last frames within 1 s): one message, "the trigger has stopped", not one per camera. When every camera free-runs (`cameraTrigger: "None"`, no trigger Arduino), there is no trigger to blame, and the message says so: "They free-run, with no trigger: is the computer, or their USB, stuck?" | critical | frames again |
| The trigger paused | every triggered camera got no frame for the same trigger pulses, by its own timestamps (each frame's camera clock: a step of *n* frame periods is *n* − 1 pulses without a frame), the pulses of their next frames within 1 s of each other, so a camera whose frames reach campy late as the trigger resumes shares the pause too: one message, with the pulses, how long, and the frame just after. A camera that misses a pulse more soon after (before the pause is said) still shares the pause, and that pulse is said as its own. No frame is lost, but from there on the frames are later than their numbers say. A pause of 10 s or more is also "the trigger has stopped" above. A trigger that pauses on purpose: see [planned pauses](#a-trigger-that-pauses-on-purpose-alerttriggerpausesec) | warning | no pause for 2 minutes |
| A camera misses trigger pulses | a triggered camera got no frame for pulses the other cameras got: counted from the start, its frames are then out of step with theirs; `campy-align` puts them right. A camera that keeps missing them is said after 30 s at the latest. With one triggered camera, or while only one of them is recording, a pause and a miss look the same, and the message says so | warning | none missed for 2 minutes |
| A camera slower than the trigger | a triggered camera gets fewer frames than the other triggered cameras in the same time, by 3 % and half a frame a second: about 10 s into a recording if it was slow from its first frames, after about 20 s if it became slow later ([below](#a-camera-slower-than-the-trigger)). Several at once are one message | warning | as many frames as the others for 2 minutes |
| No first frame | none 10 s after the trigger Arduino started, or 10 s after the recording started when every camera free-runs (`cameraTrigger: "None"`, so its frames come at once); with an external trigger (`startArduino: False` and a camera with `cameraTrigger` set), after `alertExternalWaitSec` (10 minutes) of waiting, or never with `None` | critical; warning for an external trigger | the first frames |
| Dropped frames | frames dropped because more than `writeQueueMaxSec` of frames were waiting for ffmpeg | warning; critical above 1 % of the last minute's frames | none dropped for 2 minutes |
| Writing stalls | the frames waiting for ffmpeg reach a quarter of `writeQueueMaxSec` (critical at three quarters): the disk or the encoder has stopped keeping up, and frames are dropped once it is full. The EVO-X2's SSD stopped taking writes for 10 to 16 s at a time. A camera's first 10 s of frames, and a restarted ffmpeg's, get no warning, only critical: ffmpeg opens its encoder when its first frame comes, and frames pile up meanwhile ([below](#frames-waiting-as-the-encoders-open)) | warning, then critical | below a tenth, for 30 s |
| A camera's recording ends early | ffmpeg stopped (and was not restarted); the camera is gone (unplugged, or its USB link lost: a FLIR camera says so within a second); its camera thread or process died; it did not start grabbing | critical, sent once, no reminders | (it has ended) |
| A camera unplugged, waited for | with `cameraReconnect` (on by default; FLIR and emulated cameras), the camera is gone: "campy waits for it: plug it back in, and it rejoins the recording on the next trigger pulse" ([below](#a-camera-unplugged-and-plugged-back-in-camerareconnect)) | critical, sent once, no reminders | it is plugged back in and its frames come: "back, plugged in again: recording again (at frame N)" |
| ffmpeg restarted | with `restartFfmpeg: True`, a camera's ffmpeg stopped and a new one took over: said once, then again with the frames lost once the stopped ffmpeg's file is counted ([below](#restarting-a-stopped-ffmpeg-restartffmpeg)) | warning, sent once each, no reminders | (nothing stays open) |
| Disk space | less than `alertDiskFreeGB` (20 GB) free on a video folder's disk | warning | more than 10 % above it |
| Disk running out | at the bytes per frame it filled by over the last 5 minutes, the frames still to record (`recTimeInSec` × `frameRate` per camera, less those grabbed) would take it down to `stopAtFreeGB`. Counted in frames, not wall-clock time, so a trigger that runs the cameras only part of the time is counted right. With planned pauses (`alertTriggerPauseSec`, bouts), the bytes per frame are counted over the whole recording instead of the last 5 minutes: other programs fill the same disk around the frames (SpikeGLX while the gate is open), and over 5 minutes that share swings with the kind of bout (in ChronicRecord sessions on the Dell Pro Max Slim FCS1250, 150 to 346 MB/s against about 60 on average, so false alerts all night) | critical | it will last |
| Disk nearly full | below `stopAtFreeGB` (2 GB): campy **stops the recording, cleanly**, as at Ctrl-C | critical | (stopped) |
| The trigger's port | the trigger Arduino's serial port is gone (unplugged, or it reset), checked every 5 s without sending it anything | critical, once | the port is back. campy lets go of the lost port, so a replug brings it back under the same name, but it does not restart the trigger: the cameras get frames again in the next recording |
| USB 2 | a USB 3 camera is now on a USB 2 link, checked every minute as the launch check does: on Linux in sysfs, on Windows by asking the camera's USB hub ([below](#a-camera-on-a-usb-2-link)) | critical | back on USB 3 |
| GPU firmware stalls | Linux with an AMD GPU: `alertGpuStalls` (3) or more `Fence fallback timer expired on ring ...` in the kernel log within 10 minutes ([below](#the-gpus-kernel-log-amd-on-linux)) | warning | none for 10 minutes |
| A GPU job hung | a ring timeout, the GPU's firmware scheduler not answering, a queue that would not stop, a GPU page fault | warning | none for 10 minutes |
| GPU reset | the driver reset a ring of the GPU, or the whole GPU | critical | none for 10 minutes |

A message also says when a recording starts (its cameras, frame rate, length, what makes its frames and free space: `info`, so only channels with `min_severity: info` get it) and how it ended (each camera's frames, dropped frames, ffmpeg restarts and the frames they lost, whether it was slower than the trigger, trigger pulses it alone missed, the trigger's pauses, what went wrong, and the problems still open as it ended; `warning` with dropped frames, an ffmpeg restart, a slow camera, a trigger pause or missed pulses, `critical` when a camera did not record to the end, a critical problem was still open, or an error inside `campy-acquire` ended the recording, which it then names: "Recording ... ended after 2 h 10 min with an error in campy-acquire: ..."; before, that last one was summed up as an ordinary `info` ending, which a `warning` channel never got). Ctrl-C is not an alert: cameras that end because you stopped them are what you asked for. But a recording stopped while a camera had no frames, or with the trigger unplugged, did not record what it should have, and its summary says so.

What makes the frames comes from the config, and the start message ends with it. With the trigger Arduino campy starts (`startArduino: True`), it says nothing more: `Recording ... started: 4 cameras (Camera0, Camera1, Camera2, Camera3) at 60 fps, for 1 h 0 min. ... free.` Without the Arduino, a rig with a camera that has `cameraTrigger` set waits for pulses from a device campy doesn't control (the ChronicRecord Pico, another board): `..., for 1 h 0 min, on an external trigger. ...`. When no camera has `cameraTrigger` set, the cameras free-run, each timing its own frames: `..., for 2 min, free-running (no trigger). ...`. Before, every recording without the trigger Arduino was said to be "on an external trigger", free-running cameras too: the Jetson AGX Orin's first real-camera recording (one Blackfly S, no trigger board) was. Free-running cameras also don't get the 10-minute wait for a first frame ([below](#a-trigger-started-well-after-campy-alertexternalwaitsec)), and when they all stop together the message doesn't blame a trigger.

The end message is said last, once the trigger has stopped and `session.json` is written, so a slow network holds up neither (it used to come first, and they waited up to 15 s for it). It goes ahead of any messages still waiting to be sent, and so does the heartbeat's pause. `campy-acquire` then waits up to 30 s for what's left, trying the other messages once each rather than three times. Whatever it couldn't send by then is said on the console (`Alerts: campy-acquire ends with 2 messages not sent after 30 s (the network is slow or down): ...`) and written to `alerts.log` as `not sent`. Before, it was dropped without a word.


### When campy-acquire is killed or crashes

A `campy-acquire` that is killed (Task Manager, `kill -9`, Linux's out-of-memory killer) or crashes outright runs none of its own ending, so its watch never says how the recording ended. Before, nothing reached the alerts then. `campy-session` (`campy-session run`, and its panel) now looks for that when `campy-acquire` ends with an error: if its watch didn't write its end into `recording.json` (`ended` or `failed`), `campy-session` sends a critical alert itself, with the exit code, the recording's folder and its log:

- `campy-acquire ended with exit code -9 (SIGKILL) while it recorded ..., without saying how the recording ended: it was killed, or crashed.`
- `campy-acquire ended with exit code 1 before its recording watch started, so the recording may not have started at all: ...` (an error before the recording began, such as a camera not found)

When the watch did say how it ended, its own end message has gone, and `campy-session` sends nothing more. A `campy-acquire` started by hand has nobody watching it this way, and a computer that loses power or restarts can't send anything at all: only the [healthchecks.io heartbeat](#2-a-healthchecksio-check-optional) catches those.

If `campy-watch` ([below](#beside-campy-live-campy-watch)) stops with an error mid-recording, `campy-session` sends a warning: the recording goes on, but without the live tracking's alerts, and without telling when `campy-live` hangs.

### A trigger started well after campy (`alertExternalWaitSec`)

With an external trigger (`startArduino: False`, and a camera with `cameraTrigger` set), campy starts its cameras and waits for pulses from a device it doesn't control. If no camera has had a frame 10 minutes after campy started waiting, the watch sends a warning: `No frame yet, 10 min after campy started waiting for the external trigger: is it running?`. It is resolved, with "The first frames came", once they do. Some sessions start campy well ahead of the trigger on purpose, so that every camera is grabbing before the first pulse. In a 1-hour rehearsal of a ChronicRecord session (a Raspberry Pi Pico makes the pulses), the Pico's session started 16 minutes after campy, and this warning was the only false alarm sent. Set `alertExternalWaitSec` above the longest wait you plan, or to `None` to never send it. With `None`, a trigger that is never started is not reported: campy waits until it is stopped. Once the frames have come, a trigger that stops is still caught by `alertNoFramesSec`. The trigger Arduino (`startArduino: True`) is not affected: no frame 10 s after it started is critical. Nor are free-running cameras (no camera with `cameraTrigger` set): nothing makes them wait, so no frame 10 s after the recording started is critical. Default: `600` (10 minutes).

### A trigger that pauses on purpose (`alertTriggerPauseSec`)

Some sessions run the cameras in bouts: the ChronicRecord Pico pulses them for 10 s every 5 minutes, for days. To campy each gap between bouts is a trigger pause, so without this setting every bout after a gap is a "trigger paused" warning, from the third one on it is "coming and going", and Slack gets a reminder every 30 minutes for the whole session.

With `alertTriggerPauseSec` set, a pause at least that many seconds long is planned. It is said on the console (`Trigger: The trigger paused as planned: ...`) and written to `alerts.log` (event `planned pause`, status `logged only`), but not sent. `recording.json` lists it in `trigger_pauses` with `planned: true`, and the message as the recording ends counts them in a line of its own ("The trigger paused as planned 1728 times ...") without making it a warning. With one triggered camera, a gap that long is taken as the trigger's planned pause too.

On the console, each camera's own lines stay quiet through a gap every camera shares (their last frames within 1 s of each other): no "CameraN: no frame for 3 s, since frame 14400 ..." when the gap starts, every 30 s while it lasts, and "frames again" when it ends, which at 4 cameras and 1,727 gaps in 6 days came to some 76,000 lines. The watch's one `Trigger:` line says each gap instead. A camera that stops while the others still get frames, or is still without frames once they have them again, is said on its own as before. The running `CameraN collected N frames at X fps` line leaves the gaps out of its rate and says them apart (`... at 60.0 fps for 250 sec of frames (1810 sec in all, with 6 trigger pauses of 1560 sec)`), and so does the line as each camera ends (`saved N frames at 60 fps over ... s of frames, with ... trigger pauses of ... s in all`); before, they averaged over the gaps, as if frames were missing. Without `alertTriggerPauseSec`, or for a camera without a trigger, these lines are as before. On a console, the running line is replaced by campy's one status line, which says `trigger paused 0:45` during a gap and counts the gaps after it ([The status line](acquire.md#the-status-line-statusline)); the `collected` lines are still printed when the output goes to a log. On every recording, a FLIR camera's grab that timed out (Spinnaker error -1011, `Failed waiting for EventData on NEW_BUFFER_DATA event`) is said as `timed out waiting for a frame (no trigger pulse?) [Spinnaker -1011]`.

Shorter pauses are still a warning, and a camera that misses pulses the others got is still its own alert. The "frames later than their numbers say" in a pause's warning counts the planned pauses before it too. Set it below the shortest planned gap and above any pause that would be a fault, and set `alertNoFramesSec` above the longest planned gap, or each gap is also "the trigger has stopped". A trigger that stops for good is then caught by `alertNoFramesSec`. Default: `None`, every pause is a warning.

### A camera slower than the trigger

`Camera1: 27.0 frames/s for the last 6 s, while the triggered cameras that keep up made 40.0. It is slower than the trigger, so its frame numbers are ever later moments than the other cameras'. Check its exposure time and, for a FLIR camera, its USB limit (cameraLinkLimitMBps).`

A camera that can't keep up takes its next frame when it is done with the last, so its frames come evenly, only further apart. Nothing is dropped, and no step between its frames is longer than the others: before this alert, such a camera passed every check of the recording watch. A FLIR camera left at its 43 MB/s USB limit after a computer's restart does this ([FLIR cameras at 43 MB/s after a restart](flir.md#flir-cameras-at-43-mbs-after-a-restart); campy now raises that limit itself), and so does an exposure longer than the time between two pulses. Its video plays, but frame 1,000 of it is a later moment than frame 1,000 of the others, further off with every frame.

- **What is compared:** each triggered camera's frames against the other triggered cameras', over the last 6 s, by the rule campy-live-view uses. A RatCam or a free-running camera has a rate of its own and is left out, and so is a camera that is gone or has no frames (alerts of their own). While the trigger pauses, nothing is counted. Once the cameras that keep up have all their frames and end, the slow ones still recording aren't compared with each other: they stay slow.
- **When it is said:** a camera whose own timestamps show it slow from its first frames, once the 6 s are full. Otherwise once it has been slow for 18 s more, so that one stop of a few seconds (its missed pulses are an alert already) isn't called slow. A recording too short for either says it in its end message: by the camera's own time between frames, or when it was slow for its last 6 s or more, as last compared with the others.
- **What it needs:** two triggered cameras. One alone has none to be slower than, and the same goes for one left alone, or for slow ones left without a camera that keeps up (the others were unplugged, or stopped). No alert says so while it records. Afterwards, the panel's **How it went** has a line for it, marked **not checked**, when that was 6 s or more: `Camera1's rate couldn't be checked for 2 min 5 s: no other camera on the trigger was recording to compare it with`. One case has no such line: a camera that kept up, left with slower ones only, is compared with those, so if it turns slow itself then, that isn't said unless it falls below them. Compare its rate on the panel or in campy-live-view with `frameRate`.
- **One alert, not two.** The pulses a slow camera misses are counted in the end message, not sent as "misses trigger pulses" too, and `campy-watch` leaves the triggered cameras' rates to this alert.
- **A pause of the trigger** goes by the cameras that keep up. A slow camera counts a pause in its own, longer time between frames (32 where the others count 48), and before, the cameras that keep up were each said to have missed the other 16 "that the other cameras got".
- **Afterwards:** the panel's **How it went** says it. [`campy-align`](sync.md#aligning-cameras-after-recording) doesn't yet: it still calls such a camera aligned, each frame on a pulse further from its own, so don't use that camera's `aligned.csv` or its lab times.

Checked on 27 December 2026 with the timestamps of 20 real recordings from June 2026 (their first 40 s), played through the watch: eight FLIR cameras on one 40 Hz trigger, one of them at 27.1 frames/s in every recording. It was named 8 s in, in all 20, and no other camera was blamed; with a camera that keeps up in its place, nothing was said. No camera was attached, and when each frame reached the computer was made up (6 ms after its time).

### A camera on a USB 2 link

A USB 3 camera on a USB 2 link gets less than a sixth of the bandwidth it needs, so it loses frames. Its link can't slow down while it stays connected, though: when a cable or port fails, the camera leaves and comes back on the port's USB 2 half. campy has lost it by then, so this alert comes right after "the camera is gone", and tells you why it went and what to replace: the cable, a hub, or the port. It also catches a camera that was on USB 2 from the start, when `preflight` is `"warn"` or `"off"`. Otherwise the launch check stops such a recording before it starts.

On Linux the watch reads each link's speed in sysfs, as `lsusb -t` does. On Windows it asks each camera's USB hub what speed its port runs at, as Microsoft's USBView does: it opens nothing but the hub, needs no administrator rights, and reads every USB device in about 1 ms (the Dell Pro Max Slim FCS1250, 12 devices). Both run in `campy-acquire`'s main process, never in a camera's. Windows names a FLIR camera by its serial number in hex (`USB\VID_1E10&PID_4000\01524401` is camera 22168577), which campy matches. On macOS the link isn't checked.

Checked on 26 October 2026 on the Dell Pro Max Slim FCS1250 (Windows 11), with its four FLIR Blackfly S (BFS-U3-13Y3M) at 30 fps on Line3, the rig's own profile and Quick Sync H.265. Its four cameras, the trigger Arduino and the keyboard all hang off the chipset's USB controller (`8086:7f6e`). Windows read the cameras at 5 Gb/s (SuperSpeed), the Arduino Nano ESP32 at 12 Mb/s (full speed) and the keyboard at 1.5 Mb/s (low speed), as they are. A whole reading took 1.1 ms (median of 100; at most 2.9 ms) with the cameras idle, and the same from a normal PowerShell window, not run as administrator (2.6 ms). During a 3-minute recording, the watch was set to read every 5 s instead of every minute, for more readings: 31 readings, median 2.5 ms, at most 13 ms, each one 5 Gb/s for all four cameras, and no alert. Every camera grabbed 5400 frames of 5400, none dropped, and each video decoded whole, with 5400 frame times. `recording.json` ended as `ended`, with `usb_speed` 5000 for each camera. The launch check said `OK usb controller 8086:7f6e, its USB 3 links: Camera0, Camera1, Camera2, Camera3 send 157 of 300 MB/s (52%)`. A camera moved to a USB 2 link was not part of this check: the alert's message is the one Linux sends, and the tests change a made-up camera's link.

### Frames waiting as the encoders open

ffmpeg opens its encoder only when its first frame comes, and takes no more frames until the encoder is open. Meanwhile frames wait in campy's queue. On the Dell Pro Max Slim FCS1250 (Intel Quick Sync H.265), four ffmpegs opening together at 60 fps, 1280x1024, each had 0.82-0.88 s of frames waiting, then caught up within 3 s (measured without cameras, as campy opens them, twice). A real 4-camera recording there, after 30 s of waiting for an external trigger, had 1.8 s of frames waiting at the start, and then wrote every frame, with none dropped. So for a camera's first 10 s of frames, and a restarted ffmpeg's, the watch doesn't warn about frames waiting. It still sends critical (frames about to be dropped), and it still reports dropped frames. A stall that's still there after those 10 s is reported then.

A trigger that pauses doesn't do this: after a 290 s pause without frames, the same four ffmpegs took the next frames at once, with no backlog. Bouts within one recording start without a backlog. Only a new recording, or a restarted ffmpeg, does.

### The one thing it does: a clean stop before the disk is full

A disk that fills stops every camera's ffmpeg at the same moment, and leaves no room for the end of each video, `frametimes.npy` or `metadata.csv`. So below `stopAtFreeGB` (2 GB) of free space, campy stops the recording itself, as Ctrl-C does: every camera stops grabbing, its ffmpeg finishes the frames it has, and its files are saved whole. campy then exits with code 1, saying each camera "stopped early: only 1.95 GB free on the disk with ...". `stopAtFreeGB: 0` turns this off.

Apart from that stop, the watch only reads. It never restarts a camera or the trigger, never deletes anything and never changes a setting mid-recording: a restarted trigger could resume on the wrong device. A FLIR camera unplugged mid-recording is waited for and taken back by its own camera process (`cameraReconnect`, below), not by the watch; another make's needs a replug and a new recording. Meanwhile the other cameras record on, and `campy-live-view` and the panel go on showing them, the lost camera marked `CAMERA LOST`. A stopped ffmpeg is restarted only when you turn that on (`restartFfmpeg`, below); the camera's own process does it, and the watch says so.

An error inside one of its checks is said once on the console, and sent once as a warning: `The recording watch's cameras check failed: .... Its alerts are off while it fails; the recording goes on.` It is resolved once the check works again, and the other checks go on meanwhile. Before, it was said on the console only: a cameras check that kept failing turned the camera alerts off without a message (in a test, two cameras stopped for 2 minutes and nothing was sent). The watch's other steps (resolving problems, reminders, the heartbeat) are caught the same way, so an error in one of them can't end the watch for the rest of the recording.

### A camera unplugged and plugged back in (`cameraReconnect`)

On by default, for FLIR cameras (and emulated ones, for tests). Before November 2026, a camera unplugged mid-recording ended its own recording there: the other cameras went on, and getting it back meant a new recording. Now:

1. Its camera process sees the camera go (Spinnaker says it is no longer valid, within about a second), says so (`Camera1: the camera is gone, after frame 1800: .... campy waits for it to be plugged back in (cameraReconnect); the other cameras record on.`), and the watch sends a critical alert. Its ffmpeg stays open, idle. Its live feed says the camera is lost, so `campy-live-view` and the panel show `CAMERA LOST` at once, and `campy-live` leaves it out of its sets at once and tracks on with the other cameras (before pull request 431 it waited 1 s for it first, and the other cameras' tracking with it).
2. Every second it looks for the camera's serial number among the cameras Spinnaker lists, and says every 30 s that it is still gone. A Blackfly S takes several seconds to start after it is plugged in.
3. Once the camera is there again, campy opens it and sets it up as at the start: trigger, frame size, pixel format, exposure, gain, gamma and the USB link's limit. It powered up with its saved settings, not campy's. Then it starts grabbing.
4. Its first frame is numbered as the other cameras' frame of the same trigger pulse, by when that pulse came on `hosttimes.npy`'s clock (the same in every camera process): each camera works out its frames' pulse times from its own timestamps and the earliest of its frames to arrive in the last 5 to 10 s, the delay that is always there (USB, the driver), without the ones that come and go. So a backlog doesn't move the number: the other cameras' frames reaching campy late (a busy writer, a pause, a loaded computer) or the camera's own first frame back read late. For that last one, campy holds the first frame back until the next 3 have come (a tenth of a second at 30 fps) and takes its pulse from the earliest of the 4. Before pull request 593, the number came from the host times alone: with the other cameras' frames backed up by more than half a frame period (17 ms at 30 fps, 8 ms at 60 fps), it came out that many pulses early, and a FLIR camera's frames then stayed that many pulses off the other cameras' for the rest of the recording. A backlog that lasts all of the last 5 to 10 s, or a first frame back held up for longer than its next 3 frames, can still move it. The frame numbers in between are a gap in its `frametimes.npy`, as frames campy dropped are. Its video goes on in the same file, so the video has no frames for that time (as with dropped frames), and `frametimes.npy` says which frame is which. If no other camera has a frame within a second of it (a recording of one camera, or every camera paused), it is numbered by its own last frame's time instead, and campy says so: off if the trigger paused meanwhile. Before pull request 717, a loaded computer could make it fall back that way too, with the other cameras recording: campy read each camera's frame number and pulse time twice, 1 ms apart, and left a camera out when the two reads differed, which a process held up for longer than a frame period found for every camera at every try (once on GitHub's Windows runner, 14 December 2026). Now each camera marks when it is storing a frame, so a read is of one frame however long the process is held up.
5. A FLIR camera's clock starts again at 0 when it powers up, so campy carries its timestamps on: its first frame's timestamp becomes its last frame's plus the trigger periods between their frame numbers, and later frames step on from there by the camera's own clock. `campy-align` then counts the time it was gone as triggers without a frame (shown as dropped by campy), and puts every later frame on the same trigger pulse as the other cameras' frame of that number. The offset added is in `metadata.csv`, so the camera's own timestamps can be had back.
6. The watch resolves the alert ("Camera1: back, plugged in again: recording again (at frame 2460)"), `campy-live-view` and the panel show its frames again, and `campy-live` takes it back into its sets. The recording's end summary says `unplugged and back 1 time (630 frames while it was gone)`.

If it is not back before the recording ends (its `recTimeInSec`, Ctrl-C, a stop file, or every other camera ended), its recording ends there with `cameraError` (`...; it was not plugged back in before the recording ended`), as before. A camera that came back on USB but never answered (its USB link stuck as it was plugged back in) can leave Spinnaker unable to close as campy-acquire ends: `Could not close the camera systems: Spinnaker: Can't clear a camera because something still holds a reference to the camera [-1004]`. campy then ends at once with its usual exit code (1, since a camera didn't record to the end), without the camera drivers' own clean-up, and says so. Before pull request 608, that clean-up crashed campy-acquire with exit code 134 after the recording was saved (on the GMKtec EVO-X2, 30 November 2026). Pulling the camera's cable once more brings it back.

**In campy 2.10.0 to 2.13.1, `campy-live` crashed as a camera came back**, unplugged or stalled: `TypeError: copyto() argument 1 must be a numpy.ndarray, not int`. The recording was not affected. `campy-session` starts a `campy-live` that ended again after 10 s (`live.restart`), so tracking stopped for those seconds and the time it takes to start, and went on in `campy-live.part2.npy`. A `campy-live` started by hand stayed ended. Fixed in the versions after 2.13.1.

**In campy 2.10.0 and 2.10.1 a FLIR camera on Spinnaker never came back.** campy found it again every second, but setting it up again refused the buffer mode its first setup had left: `Camera1: bufferMode "Oldest First" is not one of 'OldestFirst', 'NewestFirst', 'NewestOnly' or 'OldestFirstOverwrite'`, then every 30 s `Camera1: still gone after 31 s; waiting for it to be plugged back in (last try: ... not set up (bufferMode "Oldest First" ...))`. Its recording ended at the unplug, as with `cameraReconnect: False`. The first setup writes Spinnaker's name for the mode, with a space, into the camera's settings for `metadata.csv`, and setting it up again read that name back. Before pull request 672 (campy 2.10.0rc2) that refusal was only logged; since then a setting the camera refuses stops the camera. Since campy 2.10.2 (pull request 701) both spellings are taken. Found on 8 December 2026 on the GMKtec EVO-X2, by a check of 2.10.1 that reset one of its three Blackfly S over USB mid-recording, from campy's own camera process (Spinnaker's `DeviceReset`: the camera drops off USB and comes back, as when its cable is pulled and plugged back in):

| 75-s recording, 60 fps on the trigger Arduino | Camera1, reset over USB | Camera0, Camera2 | `campy-align` | exit code |
|---|---|---|---|---|
| campy 2.10.1, one reset 20 s in | never back: 488 frames, 47 refused setups in the 60 s left | 4,500 each | Camera1 on triggers 1-488 | 1 |
| the fix, two resets at 20 s and 45 s | back after 6.4 s each time, `found again (serial 24243514)`: 3,733 frames, `unplugged 2 times, 13 s and 767 frames in all` | 4,500 each | every frame of all three on triggers 1-4,500; Camera1's 767 as triggers without a frame | 0 |

Both runs ended `RIG_CLEAN`. Not tried: a cable pulled by hand (a USB reset is what the 30 November tests found closest to it), and Windows: the code is the same there.

`metadata.csv` gets, for a camera that came back: `cameraReconnects`, one `[last frame before, first frame after, seconds gone, timestamp offset in s]` for each time; `framesWhileGone`, the frame numbers skipped in all; and `secondsGone`. `totalFrames` counts the frames it grabbed, not the numbers it skipped. `session.json`'s `end` has the same three. `recording.json` has each camera's `reconnects` and `frames_while_unplugged`.

`cameraReconnect: False` turns it off: the camera's recording ends when it is unplugged, as before. Other makes (Basler, RatCam) can't be opened again mid-recording yet, and end as before. Its counters of frames lost on the camera and in Spinnaker (`flirTransferQueueOverflowCount`, `flirStream...`) start again with the new acquisition; those of before the unplug went with the camera. `flirFramesLost` and `flirFramesIncomplete` carry on.

Tested on a Mac with emulated cameras (camera 1 unplugged at its frame 60 of a 30 fps recording and plugged back in 2 s later, its clock started again at 0): it came back about 2 s later, its frames' host times a median of under half a frame from camera 0's for the same numbers, and `campy-align` gave both the same trigger for every frame number. Since pull request 593 an emulated camera plugged back in keeps to its own pulses whatever number campy gives its first frame, as a real camera does, so that test fails if the number is off; before, it followed campy's number. The unit tests cover the other cameras' frames 1.5 periods late and the first frame back read 1.65 periods late: both numbered 2 pulses off before pull request 593, both right now. Tested with real FLIR cameras under load on 30 November 2026 (below).

Tested with real cameras on 12 November 2026 on the GMKtec EVO-X2: its 3 FLIR Blackfly S BFS-U3-13Y3M at 60 fps on the trigger Arduino, 1280x1024, VA-API H.264, a 180 s recording with campy-acquire's own window open. One camera's USB cable was pulled 22 s in, and plugged back in a few seconds later:
- campy saw it go at once (Spinnaker's -1024, "Camera has been removed"), after frame 1,315; the watch's alert said it waited; the window showed `CAMERA LOST` while the other two went on.
- It was back 18.4 s after it went, the camera's own start-up included: found by its serial, set up again, back on its USB 3 link. Its frames went on from frame 2,423 (1,107 numbers skipped, as 18.4 s at 60 fps), and the window showed it again.
- Numbered as the other cameras: for the same frame number, its host times were a median of 0.00 ms from camera 0's (at most 1.7 ms apart), so the same trigger pulse.
- Every camera ended on frame 10,800; this one saved 9,693 frames, all in its video. `campy-align` put every frame of all three cameras on the same trigger for its number, and counted the 1,107 as triggers without a frame (shown as dropped by campy), none missed by the camera.

Tested again with real cameras on 30 November 2026, on the same rig and cameras, with pull request 593's numbering (campy-acquire run from SSH, so without its window). Two 100 s recordings, the same camera's cable pulled once in each:
- With nothing else running: the camera went after frame 1,632 and was back 17.4 s later, its frames going on from frame 2,678. Its host times were a median of 0.01 ms from camera 0's for the same frame number (at most 1.4 ms apart), and `campy-align` put every frame of all three cameras on the same trigger for its number.
- With the other two cameras' frames backed up: their camera processes were stopped for 30 to 50 ms every 100 to 150 ms for the whole recording, so 28% of their frames reached campy over half a period late (up to 117 ms). The camera went after frame 154 and was back 17.4 s later, its frames going on from frame 1,198, and `campy-align` again put every frame of all three cameras on the same trigger for its number.
- A replug can land at any moment, so the recordings were also checked offline: for every frame of each camera, the number each rule would have given it as the first frame back, by each other camera's frames as they had reached campy. With nothing else running, neither rule got any of about 31,000 cases wrong. With the frames backed up, the rule before pull request 593 got 18% wrong, by up to 7 pulses: 1% when only the other cameras' frames were late, 16 to 30% when the camera's own first frames back were. Pull request 593's rule got 4 wrong, all at one moment: a camera's frames held up 117 ms, so that its first frame back and the next 3 all came at once, which is the case above that can still move the number. The recordings' first 2 s were left out: there the cameras' first frames come in a burst before any frame has come on time.
- One of the three replugs that day went wrong at the USB level. The camera came back on USB, was reset in its first second as campy's search opened it, and then didn't answer any more (the system's log: "device descriptor read/8, error -110" every few seconds). campy waited for it to the end, as it should. On its way out, Spinnaker failed to close ("Can't clear a camera because something still holds a reference to the camera [-1004]") and campy-acquire ended with exit code 134, after every camera's files and metadata were saved. Pulling the cable once more brought the camera back, and the next two replugs went as above. Whether campy's search caused the reset, or it was the camera or the cable, is not known from one case.
- **Looked into on 30 November 2026: not campy's search, as far as can be tested without unplugging by hand.** A replug can be made in software: a camera told to reset itself (DeviceReset) drops off USB and comes back about 5 s later as a new device, as after a replug. So campy-acquire recorded the same three cameras at 60 fps for 15 minutes, twice, with the camera that had stuck reset every 10 s, on the USB port where it had stuck. campy's own search found it again each time, with the other two cameras recording on, as in a real recording. In the first run campy opened it 0.9 s after it was back on USB each time; in the second, a random wait before each of campy's looks spread that over 0.5 to 2.5 s, which covers the 2 s of the replug that stuck. All 108 replugs during the recordings came back, 6 to 8 s after the reset, and the camera never stuck. The computer's own log (back to April 2026) points away from campy too. A camera has stuck this way twice on this computer, both times on the same USB port, and with two different cameras. The first time (20 October 2026) nothing was unplugged and campy wasn't running: a camera that hadn't been unplugged stuck at an ordinary reset, as a test script tried to open it. Out of about 400 resets on each of the two busiest ports (each start of campy resets each camera twice), that port stuck twice and the other never did. So the port, the cable plugged into it, or a rare fault of the camera at a reset is the likely cause. Two cases are too few to tell which. Neither the port's settings nor its error counts differ from the others'. In October, turning the port off and on, and resetting the whole USB controller, didn't bring the camera back either: only unplugging it does.
- **Then 23 replugs by hand, the same evening:** 9 of the camera that had stuck on 30 November, on that port, and, after two cameras swapped ports, 14 of the camera that had stuck there in October, on the same port. Every one came back, 9 to 19 s after it was unplugged, and none stuck. As in every replug that worked, campy opened each camera within about a second of its coming back on USB. So the camera doesn't stick at most replugs: 0 in 23 puts it at under about 1 in 8, and the 1 in 3 of 30 November was probably chance. Neither these replugs nor the software ones could show whether the port, the cable or the camera is to blame, since none stuck. If it happens again, note which port the camera is on: so far that port is the only one where it has.

### Restarting a stopped ffmpeg (`restartFfmpeg`)

Off by default. Each camera's frames go to an ffmpeg of its own, which encodes them and writes the video. When that ffmpeg stops mid-recording (killed, crashed, or an encoder error), campy normally stops that camera: its video ends there, and the other cameras go on. With `restartFfmpeg: True`, campy starts a new ffmpeg instead, and the camera never stops:

1. The camera keeps grabbing. Its frames wait in memory, as they do whenever the encoder is slow (up to `writeQueueMaxSec`, past which they are dropped and counted). A new ffmpeg takes a fraction of a second to start.
2. campy waits for the stopped ffmpeg to exit, so that its file is closed. That normally takes a fraction of a second. An ffmpeg that has stopped taking frames but hasn't exited 3 s later (stuck on its way out, as in a GPU driver call) is killed, and campy says "Camera1: ffmpeg stopped taking frames and did not exit within 3 s, stuck on its way out: killed it (pid ...)". Its file is already closed by then, so the kill costs the video nothing ([below](#an-ffmpeg-that-does-not-exit)). This step is the same without `restartFfmpeg`, where the camera then stops.
3. The new ffmpeg writes a new file next to the first, with the same settings: `0.mp4`, then `0.part2.mp4`, `0.part3.mp4`. Frame numbers go on from one file to the next.
4. The frames that were inside the stopped ffmpeg, given to it but not yet in its file, are lost: about a second (its last fragment, and the frames inside the encoder). In the background, campy reads which frames the old file holds, from its packets' timestamps (without decoding it, at low priority), and names the lost ones. A frame the file was cut in the middle of (ffmpeg stopped as it wrote it), which no decoder gives, is lost too. (campy 2.9.0 and older counted it as held, so its row was kept and every later row was one frame off the joined video.)
5. `segments.csv`, in the camera's folder, says which frames each file holds, and which were lost ([Recording folders](recordings.md#what-is-in-the-folder)). "frametimes.npy" and "hosttimes.npy" have no row for a lost frame, as for a dropped one: their rows are the files' frames, read one after the other.
6. After the recording, `campy-session post`'s `join` step joins the files into one, `0.joined.mp4`, without re-encoding, for the tools that read one video per camera ([Live tracking](live-tracking.md#in-one-command-campy-session)). For a recording made with `campy-acquire` alone: `campy-session post <recording folder> --only join`.

Two messages say it: as it happens, "Camera1: ffmpeg stopped, and campy started a new one (restartFfmpeg; restart 1 of the recording). The camera never stopped: its video goes on in a new file, 0.part2.mp4. ...", and seconds later, once the old file is counted, "Camera1: the stopped ffmpeg's file is counted: 27 frames given to it are not in it, and lost." Both are warnings. The end's summary says "Camera1: 14400 frames, in 2 video files: 1 ffmpeg restart, 27 frames lost". The recording counts as whole: campy exits with 0, and `campy-session`'s post steps run.

It does not restart, and the camera stops as without it (a critical alert, which says why it was not restarted):

- after 3 restarts of that camera within the last hour;
- when the disk is the cause: less free space than `stopAtFreeGB` or 1 GB, whichever is more, or ffmpeg's error says the disk is full, failed, read-only or over its quota, or that the file is too large (a FAT32 disk's 4 GB file limit). campy reads that error from a small report file each camera's ffmpeg writes to the system's temp folder, whatever `ffmpegLogLevel` shows at the console, and removes the file afterwards. A new ffmpeg would only fail again, and the disk stop above ends the recording cleanly;
- for a calibration video, which is short and watched, and which calibration tools read as one file;
- when campy is stopping the recording (its stop file, or the disk stop).

A new ffmpeg that does not start counts as one of the 3 and is tried again a second later. The first ffmpeg not starting at all is a settings or driver problem, and is not retried.

#### Tested on the GMKtec EVO-X2

On 26 October 2026 the GMKtec EVO-X2 (Ubuntu 24.04) recorded with its own config and `restartFfmpeg: True`: three FLIR Blackfly S (BFS-U3-13Y3M) at 60 fps, triggered by its Arduino Nano ESP32, VA-API H.264 with `keyframeInterval: 0.5`, and real Slack direct messages. A script stopped the cameras' ffmpegs on a schedule. Afterwards every file was decoded and counted, and `campy-session post --only join` joined each camera's files.

| Recording | What was done | Result |
|---|---|---|
| 5 min, 18000 frames per camera | Camera0's ffmpeg killed (kill -9) at 60 s and 180 s, Camera1's at 120 s; Camera2's stopped with SIGTERM at 150 s | Every camera recorded to the end, and campy exited with 0. Each new ffmpeg was writing within about a second. Camera0 ended in 3 files with 17945 frames, Camera1 and Camera2 in 2 files with 17977 and 17998. Each killed ffmpeg lost 23 to 32 frames (0.4 to 0.5 s); the one stopped with SIGTERM finished its file, and lost 2 |
| 2.5 min, 9000 frames per camera | Camera2's ffmpeg killed at 20, 40, 60 and 80 s | Restarted 3 times. At the fourth kill Camera2 stopped, with a critical alert saying it had been restarted 3 times. Camera0 and Camera1 recorded all 9000 frames. Camera2's 4 files held 4530 of its 4608 frames, and 78 were lost (77 inside the stopped ffmpegs, and the one it failed on) |

In both recordings:

- Every file decoded to exactly the frames `segments.csv` gives it.
- "frametimes.npy" and "hosttimes.npy" had one row per frame of the files, and none for a lost frame. Frames grabbed equalled frames written plus frames lost.
- The joined videos, made in under a second each, decoded to the files' frames, frame for frame (decoded-frame checksums). `campy-live-export`'s reader found each frame number at its place in them.
- Slack accepted all 18 messages.

The second recording's join needed `--force`, since a camera did not record to the end.

#### On Windows

On 26 October 2026 the same two recordings ran on the Dell Pro Max Slim FCS1250 (Windows 11), with its own config: four FLIR Blackfly S (BFS-U3-13Y3M) at 30 fps, triggered on Line3 by its Arduino Nano ESP32 on COM9, Quick Sync H.265 in full range with `keyframeInterval: 0.5`, and real Slack direct messages. Windows has no gentle stop for ffmpeg like Linux's SIGTERM, so every stop was a kill (`Stop-Process -Force`, which Windows reports as exit code 0xFFFFFFFF). ffmpeg's pipe then failed with `[Errno 32] Broken pipe` or `[Errno 22] Invalid argument`, and both were restarted.

| Recording | What was done | Result |
|---|---|---|
| 5 min, 9000 frames per camera | Camera0's ffmpeg killed at 60 s and 180 s, Camera1's at 120 s, Camera3's at 150 s; Camera2's left alone | Every camera recorded to the end, and campy exited with 0. Camera0 ended in 3 files with 8978 frames, Camera1 and Camera3 in 2 files with 8980 and 8992; Camera2 had all 9000 in one. Each kill lost 8 to 20 frames (0.3 to 0.7 s) |
| 2.5 min, 4500 frames per camera | Camera2's ffmpeg killed at 20, 40, 60 and 80 s | Restarted 3 times. At the fourth kill Camera2 stopped, with the critical alert. The other three cameras recorded all 4500 frames. Camera2's 4 files held 2265 of its 2326 frames |

Every check above passed here too:

- Every file decoded to its `segments.csv` count.
- The frame times matched the files.
- Frames grabbed equalled frames written plus frames lost.
- The joins took 0.2 s each and were identical to the files, frame for frame. Quick Sync's restarted ffmpeg writes the same codec header, so its files join without re-encoding.
- Slack accepted all 18 messages.

On 27 October 2026 the same two recordings ran on the Dell Precision 7875 (Windows 11) for NVIDIA's encoder. No camera is attached there, so three emulated cameras played recorded clips at 60 fps, through the same campy-acquire. They were recorded with NVENC H.265 on its RTX 4000 Ada and `keyframeInterval: 0.5`, with real Slack direct messages.

- **The 5-minute recording.** It had 4 restarts. Every camera recorded all 18000 frames, campy exited with 0, and each kill lost 6 to 26 frames.
- **The 2.5-minute recording.** It had 3 restarts, then the critical stop at the fourth kill. The other two cameras recorded all 9000 frames.
- **The checks.** Every check above passed, and the joins were identical to the files, frame for frame. A restarted NVENC ffmpeg writes the same codec header too.

What it does not cover: an ffmpeg that hangs while it still takes frames, or waits for the next one. The real stalls seen so far were of that kind (the EVO-X2's SSD not taking writes for 10 to 16 s, a GPU's video firmware stalling), and they show as frames waiting for ffmpeg, then dropped frames (the table above). Restarting such an ffmpeg would mean killing it on a guess, so it is alert-only. No ffmpeg has exited mid-recording on its own on the rigs campy has been tested on so far, so this is a safety net for something rare. Besides the rig test above, it is tested with emulated cameras (ffmpeg killed mid-recording; every frame checked to be in its file or named as lost).

#### An ffmpeg that does not exit

An ffmpeg that stops (an encoder error) finishes its video file, closes its input, the pipe campy gives it frames through, and exits. ffmpeg 8.1's own log shows that order. campy notices the closed pipe at its next frame, and then waits for ffmpeg to exit. In campy 2.3.0 and older it waited with no limit. An ffmpeg stuck on its way out, in a GPU driver call that doesn't return, would hold up the restart, or the camera's stop, for as long as it lived. The camera's frames would fill `writeQueueMaxSec` meanwhile, and be dropped, with no message naming the cause.

So now, an ffmpeg that has stopped taking frames but hasn't exited 3 s later is killed. A healthy one exits 0.05 to 0.2 s after the frame it refused (ffmpeg 8.1 on a Mac, libx264 and the Mac's own encoder, 1280×1024 frames). 3 s, plus the second a new ffmpeg takes to start, fit in `writeQueueMaxSec`'s default 5 s, so the restart can come before the first frame is dropped. Its file was closed before its input, so the kill can't cut it. `segments.csv`'s `ended` and the camera's `videoError` say it, for example "ffmpeg stopped after taking 4210 frames, and did not exit within 3 s, so campy killed it: [Errno 32] Broken pipe". A process stuck inside the operating system can't be killed until the driver lets go. If one is still there 10 s after the kill, campy says so, and waits for it.

Two kinds of ffmpeg are never killed this way. One that still has its input open, taking frames slowly or not at all for a while, is the stall above, and alert-only. One finishing its video as the recording ends, however long that takes, is the other.

Tested on 4 November 2026 on a Mac, with emulated cameras and a stand-in ffmpeg. The stand-in passed 100 frames to the real ffmpeg (libx264), which wrote them to the file, then closed its input and didn't exit for 30 s. It was killed 3 to 3.5 s after it stopped, and the restart came at once. Every frame was in a file or named as lost. Without `restartFfmpeg`, the camera stopped. Before this change campy waited out the stand-in: with one that hung for 20 s, the restart came 21.6 s into an 8 s recording, and 107 frames were dropped. With it, the restart came at 5.6 s, and none were dropped. Neither a stand-in that took no frame for 5 s, its input still open, nor one that took 5 s to exit after the recording's end was killed. Not tested: a real ffmpeg stuck this way (none has been seen), or a rig.

### The GPU's kernel log (AMD, on Linux)

On a computer with an AMD Ryzen AI Max (Strix Halo), such as the GMKtec EVO-X2, the GPU's engines can miss an interrupt. The driver then waits for a fallback timer, and the kernel log says `amdgpu: Fence fallback timer expired on ring comp_1.0.0`. Whatever ran on that engine stalled for about half a second: a camera's VA-API encoder, or `campy-live`, which uses the same GPU. Before `vaapiLinearSurfaces` ([Encoding](encoding.md#helpful-tips)) this happened 20 to 70 times an hour with 8 cameras. A job that hangs for longer times out (`ring ... timeout`), and the driver then resets that ring or the whole GPU, which ends what was running on it. Otherwise the watch only sees these as frames waiting for ffmpeg ("Writing stalls" above).

So on Linux with an AMD GPU, `campy-acquire` reads the kernel log while it records and sends what the GPU's driver logs:

- **Firmware stalls**: a warning at `alertGpuStalls` (3) within 10 minutes. A single stall now and then is no alert, but the old rate is. The message gives how many came in the last minute and the last 10 minutes, and each ring with its count, for example `comp_1.0.0 (compute: campy-live, and Mesa's copies into tiled video surfaces) ×4, vcn_unified_0 (video encoder: the cameras' VA-API encoders) ×1`, and the last line itself.
- **A hung GPU job** (`ring ... timeout`, `MES failed to respond`, `Queue preemption failed`, a GPU page fault): a warning at the first.
- **A GPU reset** (`Ring ... reset succeeded` or `failed`, `GPU reset(...) succeeded!`, `GPU Recovery Failed`, `VRAM is lost due to GPU reset`): critical. A reset ends the work on the GPU, so expect the cameras' VA-API encoders or `campy-live` to fail; the camera alerts say which.

Each is over once 10 minutes pass without another. The summary at the end has a line for them when there were any, such as "GPU kernel log: 5 firmware stalls, no GPU reset (comp_1.0.0 ×5)". The kernel log is the whole computer's, so stalls in `campy-live`'s work show up here too.

Some of the driver's messages are not problems and are left out. The main one is `Freeing queue vital buffer ..., queue evicted`, which it logs whenever a GPU program (`campy-live`, a benchmark) exits. On the EVO-X2, 10 days of recordings, live tracking and benchmarks (16 to 26 October 2026, kernel 6.17) logged 54 of those, and no stall, hang or reset at all: linear surfaces took the stalls away.

**How it reads the log.** It runs `journalctl -k -f -n 0 -o cat`, which prints only the kernel's new messages, as a process tied to `campy-acquire`, so it ends when campy does. A thread of its own in campy-acquire's main process reads it. It waits on journalctl without using the CPU, since the kernel logs a few lines an hour, and the cameras never wait for it. Where journalctl isn't there, it reads `/dev/kmsg`.

**Permission.** journalctl shows the kernel log to users in the `adm` or `systemd-journal` group (on Ubuntu, the first user is in `adm`). `/dev/kmsg` is root's only on Ubuntu (`kernel.dmesg_restrict` is 1). If it can read neither, campy says so once, on the console and in `alerts.log`, and records without it. `recording.json`'s `gpu_log` says why too. To let it read the log, type this in a terminal and then log out and back in:

```bash
sudo usermod -aG adm $USER
```

Check it with `journalctl -k -n 5`, which should show the kernel's last lines without sudo. `alertGpuLog: False` turns the reading off. On Windows, macOS, and Linux without an AMD GPU, it does nothing.

**Tested on the EVO-X2** (26 October 2026, Ubuntu 24.04, kernel 6.17). The rig check's smoke test was used: 3 emulated cameras recorded at 60 fps with VA-API H.264, and `campy-live` tracked them in 3D for 60 s. It ran once with the reading on and once with it off.

- With it on, journalctl ran as campy-acquire's child and used 0.00 s of CPU in the minute. campy-acquire's own process used 2.97 s, against 2.94 s with the reading off.
- `campy-live` kept up the same way in both runs: 3600 of 3600 sets, none skipped, inference p50 5.6 / p99 5.8 ms, to 3D 7.6 / 8.5 and 7.6 / 8.4 ms, as in the rig check's baseline.
- No journalctl was left running after either recording.
- A third run swapped journalctl for a script that printed made-up stall, hang and ring-reset lines in the driver's formats. Each alert was said and sent within the watch's 2-second check, and reached the phone as a Slack direct message: the stall warning at the third stall, then the hang warning and the critical reset.

### The recording's state now: `recording.json`

Every 4 seconds, and as it ends, the watch also writes the recording's state to `~/.campy/status/recording.json` (`%USERPROFILE%\.campy\status\recording.json` on Windows), for a control panel to show: the state (`recording`, `stopping`, `ended`, `failed`), the session folder, its start, how long it has run and is planned to; for each camera its frame rate (set and measured), frames, dropped frames, seconds of frames waiting for ffmpeg, USB link speed (Linux and Windows) and state; each disk's free space and when it would be full at the present rate; each camera's trigger pulses without a frame (`trigger_pulses_without_frame`) and the trigger's pauses so far (`trigger_pauses`, each with `planned`: whether it was at least `alertTriggerPauseSec`); the problems open now; the last critical one; and, on Linux with an AMD GPU, `gpu_log`: how the kernel log is read (`journalctl`, `/dev/kmsg`, or why it isn't), and the firmware stalls, hung jobs and resets so far, with each ring's count. Only campy-acquire writes it, and whole each time. `python -m pydoc campy.watch` lists the fields.

### Beside campy-live: `campy-watch`

`campy-acquire` can't see what only campy-live-view shows: whether the cameras' frames of the same number came at the same moment, frames a camera lost before campy got them, and how the tracking is doing. `campy-watch` reads what campy-live-view reads (the live feed, `liveFeed: True`, and campy-live's results), read-only, with campy-live-view's own checks, and sends them once they last. Start it beside `campy-live`, in either environment:

```bash
campy-watch --cameras 3
```

| What | When it is an alert | How bad |
|---|---|---|
| A camera a frame or more ahead or behind | for 10 s: its frames of a given number are of other trigger pulses than the others'. campy-live pairs them by host time instead, and campy-align puts each frame on its pulse, so the recording goes on (before November 2026, campy-live's sets mixed pulses, and this was critical: stop and start again) | warning |
| Frames lost, missing from the feed, or late | in every check for 30 s (counted over the last 10 s, as campy-live-view does) | warning |
| A camera slower than the others | for 30 s, a camera that isn't triggered (free-running, or a RatCam). Of triggered cameras, `campy-acquire` says it ([above](#a-camera-slower-than-the-trigger)) | warning |
| Tracking | good 3D for fewer animals than campy-live's `--animals`, for 70 % of the last 3 minutes | warning |
| campy-live stopped | no new result for 30 s while every camera records (it has stopped or hangs); or it ended while they record | critical (warning) |

"campy-live has ended, while the cameras still record" is resolved once a `campy-live`'s results are there again (`campy-session` started it again), or the cameras stop. Before, only the cameras stopping resolved it, so after each restart it was reminded every 30 minutes for the rest of the recording, while the new `campy-live` tracked.

`campy-session` starts it for you beside `campy-live` (`live.watch`, on by default), and restarts a `campy-live` that `campy-watch` reports as making no results ([Live tracking](live-tracking.md#in-one-command-campy-session)). With `--stop-file` and `--launcher-pid`, as `campy-session` starts it, it also stops at its stop file, and stops waiting if `campy-session` ended before the recording began. A camera with no frames is left to `campy-acquire`, which says it already. So is a camera whose feed ends while the others record on (unplugged): `campy-watch` says it once on its console and watches the other cameras on, until every camera's feed has ended. Before November 2026 it took one camera's feed ending for the end of the recording, and stopped watching all of them. That camera also stops campy-live's results, as campy-live waits for a frame from each camera, so campy-live is not called hung then, and `campy-session` does not restart it for it. `campy-watch` waits for the feed, and ends when the recording does. `--name` is campy's `liveFeedName` (default `campy-live`), `--bad-px` the 3D error that counts as bad, as in campy-live-view. What it finds goes into `alerts-live.log` in the recording's folder, in `alerts.log`'s format (`campy-acquire` writes `alerts.log`, `campy-session`'s devices' watch `alerts-devices.log`; each file has one writer), whether or not the alerts file names a channel.

### The Pico, SpikeGLX and RECORDER: `campy-session`'s devices' watch

`campy-acquire`'s watch sees the cameras and the disk, not the devices around them. When the panel records with a Pico (`pico:`), SpikeGLX (`spikeglx:`) or Avisoft RECORDER USGH (`avisoft:`) in its config, `campy-session` checks them itself every 2 seconds, from the moment they have started: while it waits for `campy-live` and `campy-box` to start, then from its own loop while the cameras record (before pull request 785, only from when `campy-acquire` started), and once more as `campy-acquire` ends, before campy stops them (before pull request 815, a RECORDER that closed in the recording's last 2 seconds, with the cameras on a USB hub that reset, say, was shown on the page but sent no alert). It uses what the page shows of them: the Pico's `status.json`, SpikeGLX's command server and its files (read no more often than the page reads them), and RECORDER's process and how far it has written (looked at every second; [Sync](sync.md#audio-with-every-recording-avisoft-recorder-from-campy-session), step 3). Its alerts go to the same channels, with the same severities, reminders and resolved messages. They are written into `alerts-devices.log` in the recording's folder, in `alerts.log`'s format, and the page's warnings and its summary of the recording list them. Before pull request 760 they went into `alerts.log`, which is `campy-acquire`'s own: the watch then started as `campy-acquire` did, so an alert in the recording's first seconds could be written there before `campy-acquire` had checked its new folder, and `campy-acquire` then stopped with "Stopped before recording: ... already holds a recording, and campy never replaces one", in a folder that held none. That was seen in campy's tests, not on a rig. `alerts-devices.log` is there only once the watch has written something: with the Video switch on, the first alert; with it off, the recording's start. The Pico's and SpikeGLX's alerts are new with pull request 660: before, a SpikeGLX run that stopped, or a Pico that failed, sent nothing. RECORDER's are new with pull request 729: before, a RECORDER that closed during the recording was said only after the last frame, with no alert.

| What | When it is an alert | How bad | Over when |
|---|---|---|---|
| The Pico's session ended early (`pico/ended`) | its session ended with an error (a board that restarts mid-session says `ready`, and `chronic_control.py` ends the session: its outputs went low), its program (`chronic_control.py`) stopped while the session ran, or the session was stopped by its own stop command rather than the panel's **Stop**. The panel's **Stop**, and the session's planned end, are not alerts | critical, sent once | (it has ended) |
| SpikeGLX's run stopped (`spikeglx/stopped`) | SpikeGLX answers, but its run isn't running, while the recording runs. When the recording ends, campy stops the run itself, which isn't an alert | critical | the run is running again |
| SpikeGLX doesn't answer (`spikeglx/server`) | its command server hasn't answered for 30 s (while one of campy's steps talks to SpikeGLX, it isn't asked) | warning; critical after 2 minutes | it answers |
| A bout's gate got no file (`spikeglx/gate`) | SpikeGLX opened fewer files than the gates that rose at least 10 s ago, by the Pico's plan (as the recording planned it) and how far its session is: each gate opening is one file (its `_g0_t<n>`), the gate check's own file aside. The pause between two bouts is not an alert: only gates that rose are counted | critical | a later gate opens its file (a gate missed again is a new alert) |
| `campy-session` is gone while RECORDER records (`session/gone`) | `campy-session` (the panel, or `campy-session run`) was killed or closed, crashed, or stopped with an error in the middle of a recording with RECORDER. The message comes from RECORDER's keeper, a small program that `campy-session` starts with RECORDER. It says what goes on: the cameras to their end (with **Video** off, the Pico's session), and the audio with them. RECORDER is closed once they have ended ([Sync](sync.md#audio-with-every-recording-avisoft-recorder-from-campy-session), step 3). If nothing else was recording, RECORDER is closed first, and the message says how. Not with `alerts: False`; it is written to `logs/recorder-keeper.log` either way | critical, sent once | (it has ended) |
| RECORDER ended, not as asked, after `campy-session` had gone (`session/gone-audio`) | after `session/gone`, RECORDER closed by itself while the cameras (or the Pico's session) recorded on, or it had to be killed after they had ended: when, how it ended, and what still records. Sent by the keeper as it happens. RECORDER closing when the keeper asks it to is not an alert. Nor is a RECORDER that hangs while the cameras record: nothing checks that it still writes then | critical, sent once | (it has ended) |
| RECORDER closed by itself (`avisoft/ended`) | RECORDER USGH closed after it began recording, while the cameras record or while `campy-session` waits for `campy-live` or `campy-box` to start ("before the cameras started"): when, its exit code, and the text of any dialog it had shown (read at every look, hidden ones too, marked "(hidden)"). The panel's **Audio** step turns red at once too. The cameras, the Pico and SpikeGLX record on, without audio. campy closing RECORDER at the end is not an alert | critical, sent once | (it has ended) |
| RECORDER writes nothing (`avisoft/still`) | RECORDER still runs but has written no audio for `avisoft.still_s` (10 s; 0 turns this off): with `avisoft.ring`, its ring buffer's write pointer stood still; without it, its `.wav` files didn't grow. It may hang. The **Audio** step is red meanwhile. A stall that is over before the watch's next check (it checks every 2 s; RECORDER's writing is looked at every second) is sent all the same, and resolved at once. Before pull request 801, a stall a little longer than `still_s` could fall between two checks: the step turned red and the page said it, but no alert went out | critical | it writes again |

With the panel's **Video** switch off, `campy-acquire` doesn't run, so neither does its watch. The devices' watch then also does what that watch does for the recording as a whole:

- **The disk**, every 10 s, on the recording's disk (where SpikeGLX writes): a warning below `alertDiskFreeGB` (over above 1.1 times it); critical when the rest of the Pico's plan, at `spikeglx.write_mb_s` while the gate is open (the panel's own disk estimate), would take it below `stopAtFreeGB`; and below `stopAtFreeGB` it **stops the recording, cleanly**: the Pico at once, then SpikeGLX's run, so its last file closes whole, as the page's **Stop** (stop now) does. Such a recording didn't end cleanly, and the page and `session.json` say why.
- **A message as it starts** (`info`: `Recording ... started, video off: the Pico's ... bouts over ..., and SpikeGLX's run; no cameras. The Pico starts when Start the Pico is pressed. ... free.`) and **one as it ends**: the Pico's bouts run of the plan's, the bouts' gates SpikeGLX opened a file for, the disk's free space and the problems still open; `critical` when the Pico's session failed, SpikeGLX's run stopped, a gate got no file or the disk stopped it, `warning` with problems still open, `info` otherwise.
- **The [healthchecks.io heartbeat](#2-a-healthchecksio-check-optional)**, pinged every minute while it records and paused at its end.

The devices' watch runs inside the panel's own program, so it stops if the panel's program is killed or the computer stops: only the heartbeat catches that (and, with RECORDER, `session/gone`, when it is the program that was killed). An error in one of its checks is said once on the console and sent as a warning (`watch/<check>`), as `campy-acquire`'s are; the other checks go on, and so does the recording. Tested end to end with campy's simulated Pico and SpikeGLX (a SpikeGLX run stopped mid-session, a board restarted mid-session), not yet on a rig. RECORDER's alerts are tested with a stand-in RECORDER that closes by itself or stops writing (`tests/test_avisoft.py`, including a whole `campy-session run` with emulated cameras, and `campy-session`'s own start with a stand-in `campy-live` or `campy-box` that is slow to get ready). They were also checked once with the real RECORDER on the Dell Pro Tower Plus, without cameras: frozen for 18 s, then ended ([Sync](sync.md#audio-with-every-recording-avisoft-recorder-from-campy-session), step 3).

### Settings

| Setting | Default | |
|---|---|---|
| `alerts` | `True` | send the watch's alerts to the alerts file's channels (`False`: the console only) |
| `alertNoFramesSec` | `10` | seconds without a frame before a camera is an alert |
| `alertExternalWaitSec` | `600` | with an external trigger, seconds of waiting for the first frame before "No frame yet" is a warning; `None` = never ([above](#a-trigger-started-well-after-campy-alertexternalwaitsec)) |
| `alertDiskFreeGB` | `20` | free space below which a disk is an alert (with the Video switch off, the recording's disk: [above](#the-pico-spikeglx-and-recorder-campy-sessions-devices-watch)) |
| `stopAtFreeGB` | `2` | free space below which the recording stops, cleanly; `0` = never (with the Video switch off too) |
| `cameraReconnect` | `True` | wait for a FLIR camera unplugged mid-recording, and take it back when it is plugged in again ([above](#a-camera-unplugged-and-plugged-back-in-camerareconnect)) |
| `restartFfmpeg` | `False` | restart a camera's ffmpeg that stops mid-recording, into a new file ([above](#restarting-a-stopped-ffmpeg-restartffmpeg)) |
| `alertGpuLog` | `True` | Linux with an AMD GPU: read the kernel log for the GPU's firmware stalls, hung jobs and resets |
| `alertGpuStalls` | `3` | firmware stalls within 10 minutes that are an alert |

Each can also be given on the command line (`--stopAtFreeGB 5`).

## Tested on a rig, with cables pulled by hand

On 23 October 2026 the alerts were checked on the GMKtec EVO-X2 (Ubuntu 24.04): two FLIR Blackfly S (BFS-U3-13Y3M) on USB 3 at 60 fps, triggered by its Arduino Nano ESP32, recording with the rig's own config, the live feed on, `campy-live` and `campy-watch` beside it, and the messages going to a Slack direct message on a phone. Each 5-minute recording had a camera's USB cable pulled, then the trigger's. The times are from the kernel's log (the cable) and `alerts.log` (the message sent). Every message also showed on the phone within the same minute (Slack shows minutes).

The first recording, with campy 2.2.0rc1, found four things that did not work as this page said. They are fixed, and the second recording, with the fixes, shows each one working:

| What was done | 2.2.0rc1 | With the fixes |
|---|---|---|
| A camera's cable pulled | "Camera1: no frame for 10 s", 10 s later: Spinnaker's error ("Camera has been removed from the list and is no longer valid", -1024) did not count as the camera being gone | "Camera1: the camera is gone ... after frame 2901", about 1 s later. Its video was closed, whole, at once |
| The trigger's cable pulled | "The trigger Arduino on /dev/ttyACM0 is gone", about 1 s later | the same, 2 s later (the port is checked every 5 s) |
| The camera still plugged in, without trigger pulses | "Camera0: no frame for 10 s", 10 s after its last frame | the same |
| The trigger plugged back in | no message: campy still held the lost port open, so Linux gave the Arduino the next name, /dev/ttyACM1. The next recording would not have found it on /dev/ttyACM0 either, until it was replugged once more | back as /dev/ttyACM0, and "resolved: The trigger Arduino's port /dev/ttyACM0 is back", 2 s later |
| `campy-watch` | "campy-live has made no result for 31 s, while the cameras record: it has stopped or hangs", then "resolved" a second later. campy-live was fine: it was waiting for the unplugged camera. `campy-session` would have restarted it for that | no message |
| The end | no message: the summary was sent as `info`, because the recording was stopped (its stop file), as at Ctrl-C | ":red_circle: Recording ... ended after 5 min 35 s, 1 of 2 cameras not to the end", with each camera's frames and "Still open as it ended: Camera0: no frame for 231 s" |

In both recordings, every frame each camera grabbed was in its video, which decoded without an error (7733 and 6037 frames; 5791 and 2901), with `frametimes.npy`, `hosttimes.npy` and `metadata.csv` beside it. `alerts.log` had one JSON line for each problem and one for each message sent, and no token. `recording.json` ended as `failed` (the fixes; `ended` before them), with each camera's state (`lost`, `ended`) and the problems still open.

### On Windows

On 26 October 2026 the same test ran on the Dell Pro Max Slim FCS1250 (Windows 11), with the fixes above (campy 2.2.0rc1 at dev 27830d2): three FLIR Blackfly S (BFS-U3-13Y3M) on USB 3 at 30 fps, triggered on Line3 by its Arduino Nano ESP32 on COM9, recording with the rig's own profile (Quick Sync H.265), the live feed on, `campy-live` and `campy-watch` beside it, and the messages going to the same Slack direct message. One 5-minute recording had a camera's USB cable pulled, then the trigger's, and the trigger plugged back in. The cable times are from Windows' device records (each device's last arrival and removal) and from the cameras' last frames; the message times are from `alerts.log`, which keeps whole seconds.

Everything worked as on Linux. The trigger's messages came a little later than there only because of where the 5-second port check happened to fall:

| What was done | What was sent |
|---|---|
| A camera's cable pulled | "Camera2: the camera is gone ... after frame 2253", about 2 s later. Spinnaker on Windows gives the same error as on Linux (-1024, "Camera has been removed from the list and is no longer valid"). Its video was closed, whole, at once; the other two cameras went on |
| The trigger's cable pulled | "The trigger Arduino on COM9 is gone", about 4 s later (the port is checked every 5 s). The reason Windows gives is "ClearCommError failed ... The device does not recognize the command" |
| The two cameras still plugged in, without trigger pulses | "No camera has had a frame for 10 s: all 2 stopped together, so the trigger has stopped", 10 s after their last frame |
| The trigger plugged back in | "resolved, after 1 min 12 s: The trigger Arduino's port COM9 is back", about 4 s later. Windows keeps a device's COM number, so it came back as COM9 |
| `campy-watch` | no message, although `campy-live` stopped making results once the unplugged camera's frames stopped (it waited for every camera's frame of a set; since November 2026 it leaves such a camera out after a second and tracks on with the others: [A camera that stops](live-tracking.md#live-pose-estimation-livefeed-campy-live)) |
| The end | ":red_circle: Recording ... ended after 5 min 36 s, 1 of 3 cameras not to the end", with each camera's frames and "Still open as it ended: No camera has had a frame for 203 s ... the trigger has stopped" |

Every frame each camera grabbed was in its video, which decoded without an error (3771, 3771 and 2253 frames), with `frametimes.npy`, `hosttimes.npy` and `metadata.csv` beside it and one host time per frame. `alerts.log` had one JSON line for each problem and one for each message sent, Slack accepted every message, and the file holds no token. `recording.json` ended as `failed`, with each camera's state (`ended`, `ended`, `lost`) and the two problems still open. Its `usb_speed` was empty on Windows then, as the USB link check was Linux only; it is read on Windows too now ([A camera on a USB 2 link](#a-camera-on-a-usb-2-link)). The recording's start message, `info`, went only to the log, as the alerts file asks for `warning` and up.

What this means for an unattended recording:

- **A recording with no trigger pulses does not end at `recTimeInSec`.** campy counts frames, and none come. It goes on until it is stopped: Ctrl-C, its stop file, or `campy-session`'s stop. The alerts say so within seconds.
- **Replugging a camera or the trigger does not resume the recording.** Stop it, and start a new one.

## How messages behave

- A problem is sent once, as it starts, marked :red_circle: (critical) or :large_orange_circle: (warning). While it lasts, nothing more is sent, apart from a reminder every 30 minutes. When several problems are due a reminder at once, they share one message.
- When it is over, one :white_check_mark: message says so and how long it lasted. The first message is also edited (struck through, "resolved after ...") so the conversation reads at a glance. Before pull request 801, a first message still on its way when the problem ended was not.
- A problem that becomes worse (warning to critical) is sent again.
- A problem that keeps coming and going (3 times in 10 minutes) gets one message saying so, and is called resolved only once it has stayed away for 10 minutes.
- The same problem in two cameras or more, starting in the same check (every 2 s), is one message, with a line for each camera, and one more when the last of them is over: `3 cameras at once: frames waiting for ffmpeg. The disk or the encoder has stalled ...`. A camera whose problem starts within 5 s of the first joins that message without one of its own, and one after that gets its own. This covers frames waiting for ffmpeg, dropped frames, no frames, a camera's recording ending, and a USB 2 link. A disk that stops taking writes for 14 s, with 3 cameras, used to send 15 messages (each camera's warning, "worse", dropped frames, and both resolutions); it sends 5 now, and the same 5 with 8 cameras, where it used to be 40. The console still says each camera's own, and `recording.json` lists each one; in `alerts.log` the message's key is `cameras/queue` (`cameras/drops`, `cameras/no-frames`, `cameras/ended`, `cameras/usb`).
- At most 20 messages an hour per rig, and 20 critical ones besides, so a critical message never waits behind the others. Past either limit, the rest go into one digest every 15 minutes. Before, the one limit held critical messages too: after a noisy evening, "the trigger has stopped" could reach the phone up to 15 minutes late, inside a digest.
- Messages go out from a thread of their own, each request with a 10 s timeout and up to 3 tries, so a slow or dead network never holds up the recording. Critical messages go ahead of the others waiting. As a recording ends, its end message and the heartbeat's pause go first ([above](#what-campy-acquire-watches)). A message that can't be sent is said on the console and in the log, and so is one still waiting when the program ends.
- A recording's `alerts.log` has one JSON object a line, for programs to read: `time`, `key` (such as `Camera1/no-frames`), `severity`, `event` (`problem`, `worse`, `flapping`, `still`, `resolved`, `note`), `state` (`open` or `resolved`), `status` (`queued`, `sent to ...`, `FAILED on ...: why`, `not sent: campy-acquire ended ...`) and `text`.

## From scripts: `campy-notify`

A job that runs on its own, such as a nightly rig check, can send through the same file:

```bash
campy-notify --note "Nightly rig check passed"
campy-notify --problem rigcheck/drift "Rig check: encoder 3 % slower than last week" --severity warning
campy-notify --resolved rigcheck/drift "Rig check: back to normal"
```

`--problem` and `--resolved` keep what is open in `~/.campy/alerts-state.json` (`--state`), so a problem reported every night is sent once, reminded, and resolved the night it passes. `--source` replaces the file's `rig:` name.

From Python, `campy.notify.Notifier` does the same. Its problems are kept in memory unless `state=` names a file. `python -m pydoc campy.notify` describes it.
