# Calibration

## Placing 3 cameras

Tested by running campy's 3D tracking on every possible 3 of the 8 cameras in two recorded sessions (5 mice; 3 fighting mice), all 56 triples each. The best layout was **one camera looking down (65–90° above the floor) and two oblique cameras 25–45° up**. The two obliques should be at least about 35° apart, and the three spread around the arena, over at least 100° (best 150–210°). Triples like that grouped a median of 99.75–99.92% of the mice correctly across cameras, with no identity switches.

- Keep every camera at least about 25° above the floor. Triples with a camera close to the floor, or one looking along a clear wall at a grazing angle, did worst.
- Three cameras all looking down from nearly the same direction left fewer mice seen by only two cameras, but doubled the 3D error.

## Before calibrating: lens and exposure

**On a rig that someone has set up, don't touch the cameras or the lenses: go on to [Calibrating](#calibrating).** This section is for setting a rig up.

Calibration holds only as long as focus and zoom stay put, so set the lenses first.

1. **Point and focus** every camera on the arena. `campy-aim` shows every camera live without recording, with lines through each frame's centre, a focus score whose best is held, and a 1:1 view of a camera's centre ([Aiming and focusing the cameras](aim.md)).
2. **Set the brightness to match the pose model's training images** ([Models](models.md#recording-for-a-model)). For the models here that is an image mean of about 15–35 out of 255, with almost no saturated pixels. Close the aperture, shorten the exposure or lower the gain on any camera that is brighter. `campy-aim` shows each camera's mean and the share of its pixels clipped, changes its gain, and saves the gains into the config ([Aperture and gain](aim.md#aperture-and-gain)).
3. **Check with animals in view**: on every camera, the number of animals found should equal the number in the arena, and should be zero when the arena is empty. A camera that is far too bright finds fewer animals and many false ones at fixed spots. A camera that finds nothing at all, with nothing wrong in the software, usually has nothing the model recognises in view.

## Calibrating

There are two ways:
- **On a rig with the recording panel** (the **campy recording** icon, [Recording a session](recording-a-session.md)): double-click the icon, pick *Calibration recording* (or your rig's name for it) under **Experiment**, press **Start recording** (and **Start the Pico**, on a rig with one, once the cameras are ready), and move the board through the whole arena, turning and tilting it, until the recording stops by itself. [Is it enough?](#is-it-enough-the-boards-coverage-live) says what to watch for meanwhile. The panel makes the `calibration.toml` by itself afterwards. **You are done when**, on the page, **The board's coverage** says `enough` and, under **Steps after the recording**, **Calibration (calibrat3)** is green (or yellow, `done, but read this`, only because a camera has moved since the calibration before). After a lost frame the coverage says `record again` instead: do that if you can; if you can't, a green line can still be used. If that line is red, see [what to do](#when-a-camera-lost-a-frame-and-when-a-calibration-is-refused). Skip the numbered steps below: they are for the other way, by hand. To set a rig up for this, see [A calibration every day, made by itself](#a-calibration-every-day-made-by-itself-calibrat3).
- **By hand**, with `campy-acquire`: the steps below. `campy-acquire` only records. It never makes the `calibration.toml`: you do, in step 2.

Either way, the cameras must take their pictures at the same moments, so put them all on one trigger ([Triggering](sync.md#camera-triggering)).

1. **Record a calibration video** with the calibration board moving through the arena. Any `videoFilename` containing "calibration" is treated as one, and goes into each camera's `calibration_images/` folder, where calibration tools look for it ([Recording with campy-acquire](acquire.md#stop-recording)). It goes into a new folder inside the config's `videoFolder`, named by the date and time it started, then `_calibration` (for example `2026-12-18_14-30-05_calibration`), so on a share or in LUC3D it isn't taken for an ordinary recording ([Calibration recordings are marked](recordings.md#calibration-recordings-are-marked)). A slower, shorter run is enough:
   ```
   campy-acquire <config>.yaml --frameRate 10 --recTimeInSec 90 --videoFilename calibration.mp4
   ```
2. **Calibrate** with [calibrat3](https://github.com/talmolab/calibrat3) (`campy-calibrate <folder> --calibrat3 <its folder>`, once [its three pieces are installed](#on-every-rig-once-in-the-rig-profile)), or with another tool that writes the same `calibration.toml`, such as [sleap-anipose](https://github.com/talmolab/sleap-anipose) (not part of campy: install it in an environment of its own, as its page says). With sleap-anipose and the lab's board (calib.io's coarse 300 × 200 mm ChArUco: 14 × 9 squares of 20 mm, 15 mm markers, `DICT_5X5_1000`; see [What to buy](hardware.md#what-to-buy)), first write the board's file (and a picture of the board), then calibrate in the recording's folder:
   ```
   slap-draw_board --board_name charuco_14x9x5.jpg --board_x 14 --board_y 9 --square_length 20 --marker_length 15 --marker_bits 5 --dict_size 1000 --img_width 1440 --img_height 1440 --save charuco_14x9x5.toml
   slap-calibrate --session . --board charuco_14x9x5.toml --calib_fname calibration.toml --metadata_fname calibration_metadata.h5 --histogram_path reprojection_histogram.png --reproj_path .
   ```
3. **Use it live**: with live tracking already set up ([Live tracking](live-tracking.md)), add `--calibration calibration.toml` to your `campy-live` command, or `live: calibration:` to the config the panel uses. The cameras are matched by campy's camera names (`cameraNames`). If the calibration names them differently, give `--calibration-names`, in the feed's camera order.
4. **Check it** in `campy-live-view`. Press `p` to show each camera's own detections. Each one is joined by a line to its animal's 3D pose projected back into that camera, with the distance in pixels. Short lines on every camera mean a good calibration and good matching. To check a logged recording afterwards, `python bench/pose3d_live_log.py <campy-live log>.npy calibration.toml` scores the 3D against the best grouping the 2D allows.
5. **Make the cage.** A box with a 1-inch grid on its floor and walls: `campy-cage calibration.toml <a recording made with this calibration> --size <W,D in inches>` makes it from the grid, with no clicking ([3D poses](pose3d.md#the-cage-from-the-enclosures-grid-campy-cage)). With `post: cage:` in the rig profile, `campy-session` runs it by itself after the first live recording with a new calibration ([below](#the-cage-made-by-itself-too)). Otherwise, **draw it** in `campy-live-view` (`k`): its floor's corners clicked in 2 or more cameras; or in LUC3D's Define Planes, on a recording made with this calibration, then `campy-cage calibration.toml --from-luc3d project.slp` ([The cage file](cage-file.md)). It is kept beside the calibration (`calibration.cage.json`), and campy-live sets aside any 3D outside it ([The cage](live-tracking.md#the-cage-3d-outside-it-is-not-found---cage)). After calibrating again, draw it again: a cage made for another calibration is not used.

## A calibration every day, made by itself (calibrat3)

Cameras get bumped. On 9 November 2026 the Dell Pro Tower Plus's 8-camera box was tracked live with a calibration from July. The overall reprojection error, about 7 px, didn't look alarming (a good one is about 0.1 px), but one camera was 75 px off and another 18 px: they had moved since. The overall figure, averaged over 8 cameras, hid both. So that box now records a calibration each day, and campy makes the `calibration.toml` from it by itself, with [calibrat3](https://github.com/talmolab/calibrat3) running headless in the computer's own Chrome.

1. **A calibration experiment** on the recording panel, once, by the person who sets the rig up: a config with the rig's cameras and trigger, `videoFilename: "calibration.mp4"`, `frameRate: 10`, `recTimeInSec: 60`, its own `videoFolder` (for example `C:\campy_data\calibrations`), and the `calibrate` step on:
   ```yaml
   post:
     calibrate:
       calibrat3: 'C:\campy_data\live\calibrat3'    # a calibrat3 checkout (the folder with its index.html)
       # the defaults: the lab's board, 300 frames sampled, the installed Chrome
       # board: {board_x: 14, board_y: 9, square_length: 20, marker_length: 15, marker_bits: 5, dict_size: 1000}
       # target: 300
       # browser: chrome
   ```
   **Each day, whoever records** starts it, and moves the board through the whole arena for the 60 s, turning and tilting it, so every camera sees it from many angles.
   The viewer shows as you go what each camera has seen of the board, and says when it is enough ([below](#is-it-enough-the-boards-coverage-live)). If the 60 s end before that, record it again.
2. **After the recording**, the `calibrate` step (after `remux` and `align`) runs `campy-calibrate` on the folder. It opens the folder in calibrat3, as you would on its page, and does what you would do there: finds the board in 300 sampled frames, then each camera's intrinsics, the cameras' positions and the bundle adjustment. It writes into the folder `calibration.toml`, `board.toml`, `calibration_summary.json` (each camera's reprojection error, median and p95 in pixels, and the frames where it saw the board) and `logs/calibrate.log`. The panel shows the result under **Steps after the recording**, for example `Calibration (calibrat3): calibration.toml for 8 cameras, by calibrat3: reprojection median 0.08 px, worst Camera2_mid 0.09 px (40 s)`. A camera calibrat3 couldn't place makes the step fail, naming it, so a calibration never silently leaves out a camera. When a camera lost a frame, the step mends that first, and a calibration that isn't good enough is refused ([below](#when-a-camera-lost-a-frame-and-when-a-calibration-is-refused)). By hand: `campy-calibrate <folder> --calibrat3 <checkout>` (`--headful` shows the page while it works).
3. **The live configs** name the folder instead of a file, `live: calibration: 'C:\campy_data\calibrations'`: each recording then uses the newest calibration there that `campy-calibrate` made whole, by the date and time its folder's name starts with (`2026-12-18_14-30-05_calibration`, or `2026-11-20_09-00-00` for one recorded before calibration folders were marked). The panel's checks say which one, and its cameras' errors, and turn yellow when it is more than a day old (`Record a calibration today`); the page then asks about it at each start, too ([below](#when-a-camera-has-moved-or-the-calibration-is-old)). A folder with none stops the start, and so does a newest calibration that was refused, failed or never made: an older one is never used by itself ([what to do then](#when-a-camera-lost-a-frame-and-when-a-calibration-is-refused)). The same line says whether that calibration has a cage yet (below).
4. **The cage.** A new calibration has no cage. For a box with a 1-inch grid, the `cage` step makes it after the first live recording with that calibration ([The cage, made by itself too](#the-cage-made-by-itself-too)). Otherwise make it from that recording by hand, once, with `campy-cage <calibration.toml> <that recording's folder> --size W,D`, or draw it (`k`) during that recording. The calibration recording itself makes poor pictures for `campy-cage`: the board held over the middle of the floor stays in the median (`--percentile 25` worked once, on a board brighter than the floor, but a recording with animals is the better source). The cage is saved beside that calibration (a drawn one with Enter, when you stop drawing, or when the recording ends), and every later recording that uses the same calibration uses it. So give every live experiment of a rig the same `live: calibration:` folder: an experiment that names another calibration has no cage of its own until one is made for it.

The first one on that box (9 November, 8 cameras, AV1) took 68 s: the board in 281–300 of 300 sampled frames on every camera, each camera's reprojection error 0.09–0.11 px at the median. Triangulating the same 5-minute, 2-mouse live recording again with it, each camera's 2D poses were 2.6–5.4 px from the 3D poses at the median, against 6.0–56.7 px with the July calibration (Camera6_sideR 56.7 → 3.4 px). A 5-minute live recording right after, with it, 2 mice: every set tracked, both mice in 3D in 17,996 of 18,000 sets, each camera's 2D poses 2.5–4.9 px from the 3D poses at the median, and the 3D step faster too: each set's 3D poses 13.6 ms after its frames at the median and 17.6 at p99, against 15.5 and 20.6 with the July calibration, because the cameras now agree on where each mouse is.

It needs Playwright's Python package in campy's environment (`pip install playwright`; it drives the installed Chrome, so no browser download) and a calibrat3 checkout. Chrome, not Playwright's own Chromium, because it decodes the recordings' H.265 and AV1. On the Mac, on the 4-camera calibration recording of 26 October (60 s at 10 fps, H.265), it took 37 s and gave the same calibration as calibrat3 run by hand: the board in 281/277/277/277 of 300 frames, each camera's error 0.07–0.09 px, and the same focal lengths and distances between cameras, to 0.1 mm.

### Is it enough? The board's coverage, live

While a calibration records, `campy-live-view` (the window with the cameras' pictures) looks for the board in them and shows how well each camera has seen it, so that a poor calibration is noticed while you still hold the board. The recording panel (the page in the browser) says the same under **The board's coverage**, while it records and after.

**Keep the window open until the recording ends**: closed, it counts nothing. If someone closed it, press **Open the viewer again** on the panel; it then starts its count again. If nothing turns green as you move the board, and the panel has no box **The board's coverage**, ask the person in charge of the rig: the rig has to be [set up for it](#on-every-rig-once-in-the-rig-profile).

![campy-live-view during a calibration, with a drawn board: two cameras covered, and one that has not seen the board](images/calibration-coverage.jpg)

- **On each camera's picture**, the parts the board has been in are tinted green, and dots mark the corners found now. At its foot: how many views it has, how much of the picture they cover, how far the board was tilted, how much nearer its nearest view was than its farthest, and in yellow what that camera still **needs**. It says **covered** in green once it needs nothing.
- **At the top of the column beside the pictures**: whether it is enough, with a line for each thing missing. Below, a table of the views each pair of cameras shares: green for enough, yellow for some, red for none. Its columns are numbered: 0 is the first camera in the list.

**What to do when it says:**

| In the window | On the panel | What to do |
|---|---|---|
| `Not enough of the board yet: keep moving it` | `not yet` | Do what the lines under it ask (below). If the recording ends first, the panel says `too little`: record again |
| `The board has covered every camera: enough for calibrat3` (green) | `enough` | Let the recording stop by itself, and go on moving the board until then, where as many cameras as possible see it together ([why](#how-many-pairs-must-link-the-cameras-and-why)) |
| `Record this calibration again: Camera2 lost frames` (red) | `record again` | Moving the board can't mend it. Record again (below). If it happens twice, tell the person in charge of the rig |
| `Record this calibration again: Camera2 ran out of step with the others` (red), or a line that asks `Are all the cameras on one trigger?` | `record again`, or `not yet` | Don't change any wiring: what the window says about the trigger is for the person in charge of the rig. Tell them which camera it names, and record again once it is put right |
| A line that says a camera's pictures `come 50 ms after the others'` | the same line | Tell the person in charge of the rig. It is fine if that camera is exposed for longer than the others |
| | `The viewer counted only a part of this recording` | Record again, with the window open from the start |

**To record again**, let the recording end, or press **Stop**. Once the page lets you start the next one, press **Start recording** (and **Start the Pico**, on a rig with one). If you can't record it again now, look at the bad recording's **Calibration (calibrat3)** line once its steps have run ([below](#when-a-camera-lost-a-frame-and-when-a-calibration-is-refused)): green or yellow, and *from matched copies*, means that the lost frame was mended, and live tracking can use it. If the page then has a yellow box at its top, the board was shown too little as well: record it again ([below](#when-the-board-was-shown-too-little)).

**What it asks for:**

| | Enough | What to do |
|---|---|---|
| Views, each camera | 20 | Keep moving the board. A view counts only once the board has moved by 2% of the picture's width since the last, so a board held still is one view, however long |
| Views shared by two cameras | 10. Every camera must be linked to the others by such pairs, directly or through other cameras | Move the board about where the two cameras the message names both see it, its printed side to both, so that dots show on both pictures: calibrat3 places each camera from another one that saw the board at the same moment. As above, it counts a view only once the board has moved. If the count doesn't rise, show both more of the board. If there is no place that both see, keep to the camera the message begins with (or one of them, if it begins with several), and show the board to it and any camera that isn't one of those; if there is none, ask the person in charge of the rig |
| Pairs of cameras that link one camera, or one group of cameras, to the others | One camera: 2 different pairs. A group of two cameras or more: 3. Each pair with 10 shared views (a rig of 2 cameras has only one pair, and that is enough). A group is cameras that are linked to each other but hardly to the rest, wherever they hang; the message names the smaller side | Move the board about where the two cameras the message names both see it, as above. If there is no such place, another pair does as well, as long as one of its cameras is named at the start of the message, the other isn't, and the message doesn't list the two as linked already. Where many cameras see it at once, one place does for several pairs |
| Area, each camera | 20% of the picture | Take the board to the part of the picture it names |
| Tilt, each camera | 20° | Tilt the board, so that the camera doesn't see it straight on (the window says how far it `leaned`) |

A camera that has not seen the board at all, and cameras that share too few views with the others, are named: `Camera3 has not seen the board at all`, `Camera2 shares no view with any other camera: move the board where Camera2 and Camera0 both see it (0 of 10 views)`. So are cameras that too few pairs link to the others: `Camera2 shares enough views with Camera0 only: move the board where Camera2 and Camera1 both see it too (3 of 10 views)`, or `Camera2 and Camera3 are joined to the others only by Camera2 with Camera0 and by Camera3 with Camera1: move the board where Camera2 and Camera1 both see it too (6 of 10 views)`. If no camera has found the board after 10 s or more, it says which board it looks for.

**After the recording**, look at three more things on the panel:
- **No yellow box at the top of the page.** One can be there although the calibration was made and its error is small: the board was then shown too little ([below](#when-the-board-was-shown-too-little)).
- **Steps after the recording**, the line **Calibration (calibrat3)**: green, and the good ones here read about 0.1 px. Red means that there is no calibration to use, and the line says why and what to do. Yellow, `done, but read this`, means that there is one, and that the line says something about it: the board was shown too little, or a camera `has moved since the calibration of` an earlier day. In that case this calibration is fine, but tell the person in charge of the rig ([below](#when-a-camera-has-moved-or-the-calibration-is-old)).
- **How it went**: it may say that a camera dropped or lost frames, or missed trigger pulses, also after the window said "enough", as the window can't see every lost frame. If the **Calibration (calibrat3)** line is green or yellow, that did no harm to the calibration: the lost frames were mended (the line then says *from matched copies*), or were at the very end. (Unless the line says that this `couldn't be told`: [below](#when-a-camera-lost-a-frame-and-when-a-calibration-is-refused).) Tell the person in charge of the rig that the camera lost frames, all the same.

### When the board was shown too little

From the first campy release after 2.14.0. A calibration whose recording ended before the coverage said "enough" can still be used, but it may be wrong, and calibrat3's own error doesn't show it: it can be as small as a good one's. So campy says so in every place where someone would see it, until a better one has replaced it:

- **At the top of the recording panel**, a yellow box: `3D may be wrong: this calibration saw too little of the board`, with each camera and what it saw too little of. It is there once the calibration is made, and with every experiment whose live tracking would use it, before, while and after it records.
- **At every start with live tracking**, the same box opens in the middle of the page, and nothing starts until you choose. **Don't start: record the calibration again** is the safe choice (after a camera has moved, the button says **Don't start: tell the person in charge of the rig**): a new one takes about a minute to record and another to work out. **Start with it anyway** starts this one recording, and the next start asks again: ask the person in charge of the rig first. The videos are saved as always; the 3D may be wrong, and so may anything that reacts to it while it records.
- **In the camera window**, a yellow box above the lines beside the pictures.
- **After the recording:** **How it went** has a yellow line, `Tracked with a calibration made ...`, until the next recording starts.
- **In the recording's folder, for good:** open `campy-live-session.json` in a text editor (Notepad, on Windows) and search for `"doubt"`. `null` after it means that campy had nothing to say against the calibration; otherwise what it said is there. With no `"doubt"` in the file, it was tracked by an older campy, or in 2D only.

A recording started without the panel (`campy-session run`) isn't stopped: it prints the same as a `WARNING` before anything starts.

`3D may be wrong: whether this calibration saw enough of the board can't be told` is the same box, for a calibration recording that was only partly counted: the camera window was opened late or closed early, or a camera lost a frame before the cameras had shared enough views.

**No yellow box doesn't prove that a calibration is good.** Of the board, nothing is said when nothing was counted (no camera window: `view: false`), or of an older campy's calibration. To check a recording that is in doubt, the person in charge of the rig can look at it as in step 4 of [Calibrating](#calibrating).

**If the calibration can't be recorded again,** and an older one had enough of the board and no camera has moved since, the person in charge can name that one's `calibration.toml` in the config (`live: calibration:`), and take it out again after the next calibration.

**What it does to the 3D isn't known in advance.** In the tests below, calibrations from too little of the board were anywhere from as good as the whole recording's to hundreds of pixels off.

### When a camera has moved, or the calibration is old

From the first campy release after 2.14.0. A calibration is right only as long as every camera stays exactly where it was, with its focus and zoom untouched. A knock is enough to spoil it, and the calibration's own error doesn't change. On 10 and 18 December 2026 the Dell Pro Tower Plus's 8-camera box was tracked with calibrations 31 and 15 days old, and one, then two of its cameras were about 10 px off. So campy looks for it itself, in two ways, and the yellow box described [above](#when-the-board-was-shown-too-little) comes up for this too.

| The yellow box says | What it means | What to do |
|---|---|---|
| `3D may be wrong: Camera6_sideR has moved since this calibration` | In an earlier recording, the animals were not where this camera should have seen them. The box says by how many pixels, and in which recording. That recording's videos are fine, but its 3D may be wrong | First tell the person in charge of the rig, who checks that camera's mount and tightens it. Only then record the calibration again |
| `3D may be wrong: a camera has moved since this calibration` | The same, but campy can't tell which of the cameras it names. That is always so on a rig with 3 cameras | The same, for the mount of each camera it names |
| `This calibration is 15 days old` (or `30 hours old`) | Its board was filmed more than a day ago. Nothing is known to be wrong, but a camera may have moved since. An old recording that is calibrated again today still counts as old | Record the calibration again |
| `3D may be wrong: whether a camera has moved since this calibration can't be told` | The file in which campy keeps this was damaged, for example by a power cut, and no recording since has shown every camera in place | Record the calibration again |

**The mount comes before the calibration**, because tightening a mount moves its camera a little: done afterwards, it spoils the new calibration. To find the camera, look at the camera window (the one with the cameras' pictures): each camera's name is on its picture. Leave the mounts to the person in charge of the rig, and nobody should touch the focus or the zoom.

When more than one is true, the box says them all. You answer it as before: the button that begins with **Don't start** is the safe choice, and **Start with it anyway** starts this one recording. The same is said in the camera window, in **How it went**, and in the recording's `campy-live-session.json`.

If the box also says `A new calibration alone won't end this message`, a new calibration isn't enough: ask the person in charge of the rig ([below](#an-experiment-that-always-uses-one-calibration-file)).

**After each recording with live tracking,** the step **Cameras that moved** checks the cameras by the animals themselves. It hides one camera at a time, works out from the others where the animals were in 3D, and compares where the hidden camera should have seen them with where it did. It takes a few seconds, and says one of these:

- `8 of 8 cameras are where the calibration has them (at most 3 px off)`: all is well. If the camera has been put back where it was, the yellow box goes away. If campy can't write that down, for example because the calibrations' folder can't be written to, the line says that the box stays, and why.
- `Camera6_sideR has moved since the calibration this recording was tracked with (75 px)`, with a yellow tag, `done, but read this`: this recording's videos are fine, but its 3D may be wrong. **How it went** says it too, and the yellow box comes up at the next start. What to do is in the table above.
- `one or more of Camera0, Camera1 and Camera2 moved since the calibration this recording was tracked with (up to 12 px), and it can't be said which`, with the same yellow tag: the same, for all the cameras it names.
- `Camera3_top found next to none of the animals that should be in its picture`, with the same yellow tag: look at that camera's video. Either the camera was knocked right out of place, or something is in its way. No yellow box comes up for this.
- `whether a camera moved can't be told`, and why: there were fewer than 3 cameras, or too few moments when 3 of them saw an animal, or the animal stayed in one place. This says nothing about the cameras, good or bad.

**After each new calibration,** campy compares it with the one before in the same folder. When a camera has moved in between, the line **Calibration (calibrat3)** has the yellow tag too, and says, for example, `Camera1_topC has moved since the calibration of 24 Nov 5:07 PM (6.8 px)`. The new calibration is right about that camera, so no box comes up. (If the new one saw too little of the board, it may itself be the wrong one: the line then says to record it again.) But the recordings tracked with the older calibration since then may be affected, and a mount that moved once may be loose: tell the person in charge of the rig. **If you tighten or move it now, record the calibration again.**

When half of the cameras or more don't agree with the calibration before, campy can't tell which ones moved. The same line is then yellow and says that `several cameras have moved, or one of the two calibrations is wrong`. If you moved cameras on purpose, that is why, and there is nothing to do. If nobody did, tell the person in charge of the rig, who checks the cameras' mounts; then record the calibration again.

**What this can't see:**

- All cameras moved together, for example when the whole frame was pushed. The 3D stays right then, but the [cage](live-tracking.md#the-cage-3d-outside-it-is-not-found---cage) no longer fits.
- A small move. In a recording, a camera counts as moved from 5 px on; between two calibrations, from 1 px on (with only 3 cameras, a little more).
- A camera turned about its own axis (its picture tilts), or whose zoom changed a little: the middle of its picture hardly moves, and the check after a recording goes by the middle of what it sees. With made-up cameras a tilt of 5° stayed below its limit. The next calibration shows it.
- A camera knocked in the second half of a recording. The next recording shows it.

A camera is also said to have moved when the calibration was wrong about it from the start. Its 3D is wrong then too, and the remedy is the same.

#### An experiment that always uses one calibration file

For the person in charge of the rig. `live: calibration:` in an experiment's config names either a folder of calibrations or one file, and that decides what a new calibration does:

```yaml
live:
  calibration: 'C:\campy_data\calibrations'   # a folder: each recording uses the newest calibration in it, by itself
```
```yaml
live:
  calibration: 'C:\campy_data\calibrations\2026-12-18_14-30-05_calibration\calibration.toml'   # one file: always this one
```

With one file, a new calibration changes nothing until its path is put there, so the yellow box comes back at every start, however often someone records the calibration again. The box then says so. To end it, name the folder instead:

1. Open the experiment's config in a text editor. If it has no `calibration:` under `live:`, the line is in the rig profile it `extends:`.
2. Put the folder that holds the calibration recordings' folders there, which is the `videoFolder` of the *Calibration recording* experiment, and save.
3. Close the panel and open it again. The line **3D calibration** in its checks names the calibration that the next recording uses.

A folder finds only calibrations that `campy-calibrate` made. For one made with another tool, keep naming its file, and change the path after each new calibration.

#### The check's files, and turning it off

For the person in charge of the rig. The step is `moved` ([its setting](live-tracking.md#in-one-command-campy-session)). It leaves two files:

- `moved_cameras.json` in the recording's folder: each camera's shift in pixels, and how many animals it was judged by;
- `calibration.moved.json` beside the calibration: the latest result for each camera, which the next start reads. An older recording checked again never overrules what a newer one found. "Older" goes by the computer's clock: if the clock was ahead for one recording, a camera that moves soon after may not be kept there, and the step's line then says `The next start won't know it`.

**What can be turned off.** `moved: false` under `post:` stops only the check after a recording. A `calibration.moved.json` that is there already still raises the box: delete it to clear an old verdict. The box about a calibration that is more than a day old has no setting.

**To check an earlier recording,** open a terminal on the rig's computer with campy's environment active (its prompt begins with `(campy)`, or that environment's name), and give one recording's folder at a time:

```
campy-session post <the recording's folder> --only moved --force
```

The answer is the line that begins with `[post] moved: done` (or `skipped`, with the reason), and is also in that folder's `moved_cameras.json`. It needs a recording that was tracked live in 3D. For one made with campy 2.14.0 or older, the calibration file it was tracked with must also still be where it was, unchanged.

**The limits** were measured on 30 December 2026 with campy's own code, on 6 recordings of one 8-camera rig with mice. Cameras that were in place read up to 1.9 px (one up to 3.4 px, against calibrations it had moved 1.6 px from), and cameras that had moved 7.2 px and more. Between two of its calibrations (8 pairs), cameras in place were up to 0.6 px off, and those that had moved 1.6 px and more. With 4 of the 8 cameras moved, campy said that it couldn't tell which. An opaque wall between two mice doesn't mislead it (tried with made-up cameras, walls of 10 to 30 cm). They haven't been tried on another rig.

### When a camera lost a frame, and when a calibration is refused

From the first campy release after 2.14.0. calibrat3 pairs the cameras' videos by frame number, so after a frame that one camera lost it pairs pictures of different moments. The `calibrate` step therefore asks `campy-align`'s result first, which knows the trigger pulse behind every frame:

- **Every camera's frames are in step:** calibrat3 calibrates from the recorded videos, as before.
- **A camera lost a frame, or began a pulse later than the others:** the step makes [matched copies](recordings.md#copies-whose-frames-match-campy-match) of the videos first, in which a moment that one camera missed is left out of every copy, and calibrates from those. The line says so: `calibration.toml for 8 cameras, by calibrat3, from matched copies of the videos, as Camera1_topC lost 1 frame: ...`. The lost frame no longer harms the calibration.
- **The copies can't be made:** too much was lost (over 1% of the recording and over 5 s, such as a camera unplugged for a while, or one that stopped long before the others), a camera did not keep to the trigger, or `campy-align` isn't sure which pulse a lost frame was. The calibration is **refused**.
- **Nobody can tell**, because the cameras aren't on a trigger or `campy-align` had no result: calibrat3 calibrates from the recorded videos, and the line adds `whether a camera lost a frame couldn't be told`, with the reason. A green one can be used. Tell the person in charge of the rig, who can look into the reason.

Whichever way it was made, **a calibration whose worst camera is over 1 px off, by calibrat3's own error, is refused too**, and so is one that lacks a camera.

**What you see.** The step's line is red, `failed`, with the reason: `refused: its worst camera, Camera1_topC, is 14.0 px off by calibrat3's own error, and over 1 px it isn't used`. After that, no recording starts with live tracking: the checks list has a red **stops the start** line that says which calibration was refused, why, and what to do. campy doesn't use the older one by itself, because the cameras may have moved since it was made.

**What to do.** Tell the person in charge of the rig, and read what the red line says after **Calibration (calibrat3):**

- **`refused:` or `incomplete:`** The recording can't give a good calibration. **Record the calibration again** right away (the *Calibration recording* experiment). The new one is used by itself once it is made. If that one is refused too, leave it to the person in charge.
- **`no calibration:`** Something else went wrong: calibrat3 found no board, or the computer couldn't start it (`could not start chrome`, say). The person in charge can run the step again, without a new recording: `campy-session post <the recording's folder> --only calibrate`. When the board, or a camera, isn't in the videos, that doesn't help: record the calibration again.

**If you can't record it again**, the person in charge of the rig decides between two other ways:

- **Use the older calibration**, only if no camera has moved since it was made. Pick the experiment with live tracking under **Experiment**: the red line is in its **Checks**, with a button, **Use the older one**, which asks once more. The line then names the older calibration, in yellow, until a new one is made. With no older calibration there is no button. Without the panel: `campy-calibrate <the refused recording's folder> --set-aside`.
- **Record without live tracking:** untick **Live tracking** at the top of the page. The panel remembers that, so tick it again afterwards.

The start is stopped in the same way, with the same button, when the newest calibration recording **has no calibration at all**, because its steps never ran: it didn't stop cleanly, say. Record the calibration again. (The line also gives the command that makes it from that recording, for the person in charge.)

**What is in the folder.** Only a calibration that can be used is called `calibration.toml`. A refused one is kept as `calibration.refused.toml`, for looking into it, and a `calibration.toml` that was there before as `calibration.earlier.toml`. `calibration_summary.json` says which videos were used (`videos`: `recorded` or `matched`), what each camera lost (`lost_frames`), whether it can be used (`ok`), and why not (`why`).

**Calibrations made before this rule** are used as before. If the newest one's worst camera is over 1 px, the panel says so in yellow. A config that names a file (`live: calibration: '...\calibration.toml'`) uses that file, unless it is a refused one.

**How it was checked** (29 December 2026). From three past calibration recordings (3, 4 and 8 cameras) one or three frames were taken out near the start, from one camera or from two. Each was put through `campy-align`, `campy-match` and calibrat3, and every calibration was measured on the whole, unchanged recording's views of the board:

| | Each camera's error on the whole recording |
|---|---|
| The whole recording's own calibration | 0.05 to 0.11 px |
| From the matched copies (12 cases) | 0.05 to 0.11 px, each camera within 0.011 px of the whole recording's |
| From the recorded videos, the frame missing (12 cases) | 0.31 to 7.5 px |

calibrat3's own error for the second kind was over 4 px in the worst camera each time, so the 1 px rule would have caught each one. In an earlier test with one camera's frames taken out, it was over 6 px in all 27 calibrations that came out worse, and at most 0.3 px in the 9 good recordings. The limit has not been tried on recordings it hadn't seen, and none of the 12 past calibration recordings looked at had lost a frame.

**What it can't tell.** A small error doesn't show that a calibration is good:

**Go by the coverage too.** calibrat3 checks a calibration only against the views it was made from. When a camera saw the board from a few places only, the calibration fits those few and is wrong elsewhere. The coverage is strict on purpose: when it says "not enough", believe it.

#### Why a lost frame can spoil a calibration

This is why campy mends such a recording before it calibrates from it, or refuses it ([above](#when-a-camera-lost-a-frame-and-when-a-calibration-is-refused)).

campy puts nothing in a lost frame's place, so that camera's video is a frame shorter than the others, and calibrat3 pairs the videos by frame number: from there on it pairs that camera's pictures with the wrong ones of the others. The same goes for a camera that was unplugged and came back, even before the window was opened. For the causes, see [lost and dropped frames](troubleshooting.md#what-a-recording-holds).

How much harm it does without that depends on when it happens, probably because calibrat3 leaves out the views that fit badly. This was measured on 29 December 2026: from 9 past recordings, one or three frames of one camera were taken out, calibrat3 calibrated what was left, and the result was checked against the whole recording. "Worse" is a camera's error over 1.25 times the whole recording's.

| The frame was lost | Calibrations that came out worse |
|---|---|
| at the start (2% in) | 18 of 18 |
| a quarter in | 4 of 18 |
| halfway | 5 of 36 |
| three quarters in, or later | 0 of 54 |

calibrat3's own error for its worst camera (`worst` on the panel's line `Calibration (calibrat3)`) was over 6 px in all 27 that came out worse, and at most 0.3 px for the 9 recordings with no frame taken out. It was also over 1 px in 21 of the 99 that came out fine.

A camera that isn't on the others' trigger takes its pictures at moments of its own, further from the others' as the recording goes on. Put every camera on one trigger ([Triggering](sync.md#camera-triggering)), or the next recording comes out the same. Now and then the window says that such a camera "lost frames" instead, so check the trigger if you see that again.

#### How the coverage was tested

This was tested on 28 December 2026 with 9 past recordings (3, 4, 5 and 8 cameras). From each, 38 poorer copies were made by leaving out most of what calibrat3 had found: only the first seconds, one camera with few views, few shared views, the board only in the middle or never tilted. calibrat3 calibrated every copy, and each result was checked against its whole recording. A copy counted as poor when a camera's error was over 1.25 times the whole recording's, or a camera couldn't be placed.

| | Poor copies | Of them, refused | Good copies | Of them, refused |
|---|---|---|---|---|
| The 5 recordings the limits were set on | 48 | 47 | 142 | 61 |
| 4 other recordings | 61 | 54 | 91 | 23 |

- **Every copy more than 1.5 times off was refused** (75 of 75; the worst were off by hundreds of pixels). The 8 poor ones it passed were 1.27 to 1.48 times off.
- **calibrat3's own error was small for the poor ones too**: 0.03 to 0.11 px on the first five recordings, the same as for the good ones.
- **It is on the careful side**: about a third of the good copies were refused as well. A whole recording passes easily (all 9 did), so when it says "not yet", go on for a few more seconds.

The table is from before 29 December 2026, when the lean's measure was corrected (the lens's own bend is left out) and its limit raised from 15° to 20°. The copies of 8 of these 9 recordings, and of the tenth below, were made and judged again with both. They came out nearly the same, not exactly (their number of views differs by 3 at the median). Of 351, 350 got the same verdict, and one good copy that was refused before now passes. In 9,506 views of the board from 52 cameras in those recordings, the lean it reads was within 1° of the calibration's own in 98%.

#### How many pairs must link the cameras, and why

From the first campy release after 2.14.0. When a single pair of cameras links one part of the cameras to the rest, all that is known of how the two parts stand to each other comes from those two cameras, and a small error in either moves the whole part. For one camera by itself a second pair mends that: a third made it no better. Two groups of cameras, of two or more each, are still worse with two pairs than with three, as the first table shows, so they need a third pair. That is what was measured; why it takes three isn't known.

This was measured from 29 December 2026 to 1 January 2027, on 13 past recordings: 9 of 3 to 8 cameras, and 4 of one 18-camera rig. They, and rigs of 3 to 5 cameras taken out of the larger ones, were cut down so that only a few pairs linked two parts of the cameras. calibrat3 calibrated each, and the result was checked against the whole recording. These are the 4,496 that had enough of everything else. The error is the worst camera's. The median is the middle one of those calibrations: half were better. The percentages say how many of them were 1 px or more off:

| | Linked by | 3 to 8 cameras: median error | 1 px or more off | 18 cameras: median error | 1 px or more off |
|---|---|---|---|---|---|
| **One camera to the rest** | one pair | 0.15 px | 4.6% | 0.84 px | 42% |
| | two pairs | 0.09 px | 0.3% | 0.34 px | 1.9% |
| | three or more | 0.10 px | 0% | 0.39 px | 0% |
| **Two groups** | one pair | 0.19 px | 8.6% | 0.67 px | 23% |
| | two pairs | 0.15 px | 4.4% | 0.48 px | 8.2% |
| | three or more | 0.11 px | 0.3% | 0.36 px | 0.5% |

Of these, 230 were 1 px or more off. This is how many of them each rule would have called "enough". (The few bad ones of two groups with three pairs or more also had a single camera that only two pairs linked, so "three pairs everywhere" stops them too.)

| What is asked for | 3 to 8 cameras (130) | 18 cameras (100) |
|---|---|---|
| One pair, as before | 130 | 100 |
| Two pairs everywhere | 18 | 23 |
| **Two for one camera, three between groups (what campy asks for)** | 4 | 4 |
| Three pairs everywhere | 0 | 0 |

- **Three everywhere isn't asked for:** in a rig of 4, every two cameras would have to see the board together, also those that face each other. As it is, one facing pair has to when each of the 4 shares the board only with its two neighbours. The board is printed on one side: hold it flat, printed side up, where both look down on it.
- **One view can do for several pairs:** a board that three cameras see at once links each two of them. Between two groups, one place that two cameras of each group see is enough, or two places that three cameras see, if it isn't the same three. Each pair still needs its 10 views, so move the board about there.
- **More views of the same pair hardly help:** in the smaller recordings, the median error with one pair was 0.20 px with 10 views and 0.17 px with 150. Another pair does.
- **calibrat3's own error doesn't show it:** in the 9 smaller recordings it was under 0.5 px in 233 of the 234 one-pair calibrations that were 0.5 px or more off.
- **One recording has most of the bad ones of 3 to 8 cameras**, 125 of 130: one of 2025, of 5 cameras with larger pictures (1680 × 1200). Why it is so much worse isn't known. Without it, one camera linked by one pair or by two was never 1 px or more off, two groups linked by one pair were in 0.6%, and by two in 0.2%. Of the 5 bad ones left, two pairs everywhere let 1 through, and what campy asks for none.
- **An ordinary recording doesn't notice it:** the 13 whole recordings are "enough" at the same moment as when one pair was asked for, 1 s later at most. In each, any part of the cameras is linked to the rest by at least three pairs, where there can be three.

No recording has come out linked by so few pairs by itself, so it has only been measured on recordings that were cut down.

#### What the coverage can't see

It counts views of the board, and notices lost frames, nothing else.

- **Another fault.** A tenth past recording, of 18 May 2026, was covered well (the board in at least 290 of 300 sampled frames on each of its 8 cameras) and still came out at 7.2 px.
- **Every lost frame.** Not one lost in the recording's last second or two, not one lost while the window was closed or after its watch stopped (unless the camera was unplugged), and not one that campy itself left out because the video encoder fell too far behind. The recording's `alignment.json` (from the `align` step, [`campy-align`](sync.md)) counts them all: `missed_by_camera` and `dropped_by_campy`, for each camera. When one is over 0, the `calibrate` step mends the recording first, or refuses it ([above](#when-a-camera-lost-a-frame-and-when-a-calibration-is-refused)).
- **A camera on its own clock at the trigger's very rate.** It looks like one exposed for longer, so there is only the line that says how much later its pictures come.
- **A flat board through a wide lens whose centre is far from the picture's middle.** A lens draws a flat board in at the picture's edges as if it were tilted. That is worked out from how the board's rows bend, and left out, but such a lens leaves some: a flat board read 17° with the centre 40 of 1280 px off, in a test. The real lenses measured were at most 24 px off.

#### How the coverage works

It needs the `calibrate` step to be set (`post: calibrate:`, [below](#on-every-rig-once-in-the-rig-profile)), which is also what says which board to look for. It changes nothing of how calibrat3 makes the calibration. What it counted is kept in the recording's folder as `calibration_coverage.json`, and its verdict in `calibration_summary.json` (`coverage`), from which campy says [when it was too little](#when-the-board-was-shown-too-little). With `view: false` there is no window, and nothing is counted.

**The board** is the one in the recording's `board.toml`, which campy writes as the recording starts from the `calibrate` step's `board:` settings, and which calibrat3 reads afterwards: both look for the same board. Without that step (`post: calibrate:`), there is no `board.toml` and no coverage. `campy-live-view --board <board.toml>` looks for a board in any recording, and `--no-coverage` turns it off (`view: {args: [--no-coverage]}` in a config).

**It keeps out of the recording's way.** The viewer, a program of its own at a low priority, only reads the live feed: it takes the newest frames and passes over the ones it has no time for, and the cameras never wait for it. It looks at 5 sets of frames a second at most, and uses at most half of one CPU core for it. Finding the board takes about 8 ms a 1280 × 1024 picture on a recent desktop CPU, and about 40 ms on a slower computer (a Windows 11 virtual machine): with 8 cameras it then looks at 1 to 2 sets a second, and "enough" comes a little later. Past calibrations of 4 and 8 cameras were played again through emulated cameras at 10 frames a second, twice with it on and twice with it off (28 December 2026): no frame was taken more than 6.2 ms late, of the 100 ms between frames, and with it on they were no later than with it off. It hasn't been checked with real cameras yet.

Played again like that, recordings of 3, 4 and 8 cameras were enough after 11, 18 and 23 s of their 55.

### On every rig: once, in the rig profile

Put the `calibrate` step in the rig profile (`~/.campy/configs/<rig>.yaml`; on Windows `~` is `C:\Users\<you>`), not in each calibration config. It then holds for every config that says `extends: <rig>` ([Configs](configs.md)). The step runs only for calibration recordings (a `videoFilename` with "calibration" in it) and skips every other recording, so every calibration experiment on that computer then makes its `calibration.toml` by itself:

```yaml
# ~/.campy/configs/<rig>.yaml
post:
  calibrate:
    calibrat3: 'C:\campy_data\live\calibrat3'
```

Each computer that records needs, once:
1. **A calibrat3 checkout** (a copy of its code), in the folder the profile names, here `C:\campy_data\live\calibrat3`: `git clone https://github.com/talmolab/calibrat3 C:\campy_data\live\calibrat3` (or from a git bundle, on a computer without GitHub access).
2. **Playwright's Python package** in campy's recording environment: `pip install playwright`. It drives the installed Chrome, so there is no browser to download.
3. **Google Chrome**, installed as usual. On Linux that means Google's own package (`google-chrome-stable`, which needs sudo to install), not a Chromium from the distribution or Playwright's: those lack the H.264 decoder.

**Which videos Chrome can decode headless depends on the computer.** On Windows (the Dell Pro Max Slim FCS1250, 10 November 2026) headless Chrome decoded the rig's H.265 from Quick Sync. On Linux (the EVO-X2, Ubuntu 24.04, Chrome 157, headless, 10 November 2026) it decodes H.264 and AV1 but not H.265, so a Linux rig must record its calibrations in H.264 or AV1 for calibrat3 to read them. The EVO-X2 records H.264.

**Pin each camera's name to its serial number first** (`cameraSerials` in the rig profile, in the order of `cameraNames`). A calibration holds for the names it was recorded with. Without `cameraSerials`, campy 2.9.0 and older named the cameras in the order the camera driver lists them, which can change from one recording to the next; since 2.10.0 campy remembers each name's serial on each computer ([Configs](configs.md#names-that-follow-the-cameras-serial-numbers)), but only `cameraSerials` holds when that memory is new, lost or shared by two profiles. On the Dell Pro Max Slim FCS1250 on 10 November 2026, three recordings that day and the ones of 26 October named the four cameras in three different orders. A live recording whose order differed from its calibration's would have put each camera's 2D poses through another camera's position.

**The panel checks it before Start.** For a calibration recording the checks list has a **Calibration** line:
- **Green:** calibrat3 will make `calibration.toml` after the recording.
- **Red:** a piece is missing (the checkout, Playwright or Chrome). The line names it, and the start is stopped: otherwise the recording would be made and its calibration not.
- **Yellow:** `post: calibrate:` isn't set anywhere. The videos are recorded, and the calibration is left to be made by hand.

**The Dell Pro Max Slim FCS1250, 10 November 2026** (4 FLIR Blackfly S, H.265 on Quick Sync, the Pico's pulses at 10 fps for 60 s): the first calibration made by the panel itself on that computer, headless Chrome decoding the H.265 videos on Windows. It took 47 s: the board in 251–253 of 300 sampled frames on each camera, each camera's reprojection error 0.07–0.08 px at the median and 0.20–0.23 px at p95. Against the calibration of 26 October, once each camera was compared under its own serial number: the lenses agreed (focal lengths within 0.5%, image centres within 2.2 px), and so did the distances between three of the cameras (within 1.4 mm). The fourth camera's distances to the others had changed by 5–15 cm: it had been moved since, and the October calibration no longer held for it.

### Stored for everyone: one shared folder

With `post: store_calibrations:`, every calibration made on the computer is also stored, by itself, in one shared folder on network storage, for everyone who can open that folder. It stays in the recording's folder too, and the `copy` step works as before. Off when unset. Put it in the rig profile, beside `calibrate`:

```yaml
post:
  calibrate:
    calibrat3: 'C:\campy_data\live\calibrat3'
  store_calibrations: '\\server\lab\calibrations'
  # or with a name for the rig (default: the computer's name):
  # store_calibrations: {to: '\\server\lab\calibrations', rig: rig-a}
```

- **Make the folder first.** campy doesn't make it, so that a wrong address is noticed. Once the address is put right in the config, what waited for the wrong one goes to the right one when the panel opens.
- **Only an address that campy has never found counts as a wrong one.** What waits for a folder that it has found before waits for that one, however long it is away. That holds also when the config names another by then, or you store something elsewhere by hand. After a move to a new server, see [below](#after-a-move-to-a-new-server). The one exception is a folder that was only ever on this computer's own disk and was deleted there: new calibrations that wait for it follow the config too.
- **It can't be the folder that `live: calibration:` names.** The shared one holds every rig's calibrations, and live tracking could take another rig's, so it doesn't start with it. It can use one `calibration.toml` in there that you name. A calibration of this rig that you copy from there into the rig's own folder is used as any other.

**What is stored:** one folder for each calibration, named by the rig and by the recording's date and time.

```
calibrations/
  rig-a_2026-12-29_14-30-05/
    calibration.toml            the calibration
    board.toml                  the board it was made with
    calibration_summary.json    each camera's error; "ok": true
    calibration_coverage.json   how well each camera saw the board (when the viewer was open)
    stored.json                 the rig, the recording, when it was made, its cameras; "refused": null
    recording/                  the recording itself: the videos, the frames' times, the board
  rig-b_2026-12-29_14-30-05/
```

- **The recording is there too**, so that it can be [calibrated again](#calibrating-again-from-the-shared-folder) as calibrat3 and campy improve, also once it is gone from the rig. It is stored once for each recording: `videos` in `stored.json` names the folder it is in. Nine past ones here took 29 to 179 MB each.
- **No cage.** It is made later and can be drawn again at any time, so a copy of it would go out of date without anyone noticing.
- **Nothing there is ever replaced.** The same calibration again is left as it is. A different one of the same name (the same recording calibrated again) goes beside it, as `rig-a_2026-12-29_14-30-05_2`.
- **Never half there.** The files are written into a folder whose name starts with a dot, read back and compared, and only then get their folder's name. Leave out names that start with a dot when you list the folder.

**One that isn't good enough is not stored, but the folder says so.** That is a calibration that was [refused](#when-a-camera-lost-a-frame-and-when-a-calibration-is-refused), or lacks a camera, or could not be made. If it were only missing there, people would take the rig's older one for its newest.
- **Nothing was stored from that recording before:** it gets a folder of its own with `REFUSED.txt` (why, in words), `calibration_summary.json` (`"ok": false` and why), `stored.json` (when and why, under `refused`) and the recording, and no calibration.
- **One was stored from that recording before** (it was calibrated again, and then refused): that one is marked. Its `calibration.toml` becomes `calibration.refused.toml`, and the same three files say why. campy finds it by its frames' times, so also when its folder was renamed.
- **A folder in there that you may not open** is passed over, and the line names it. If its name has the recording's date and time, the refusal waits until you may open it.

**For a program that reads the folder:**
- Use a calibration only when `calibration.toml` is there and `calibration_summary.json` says `"ok": true`.
- A rig's newest is the one with the latest `recorded`, then the latest `made`, among those with its name in `stored.json`'s `rig`. If that one is not `ok`, say so and let a person choose. Don't go on to an older one by itself: a camera may have moved since.

**When the shared folder can't be reached,** nothing waits for it: the step after the recording goes on after at most 10 s, and recording and live tracking don't use it at all. The calibration waits on this computer (in `~/.campy/status/calibrations-waiting`) with its recording, even if that is deleted meanwhile. The videos take no extra room while they wait when they are on the same disk as that folder. With less than 2 GB to spare on that disk, the calibration goes without them, and says so. campy tries again every 5 minutes while the panel is open, and whenever another calibration is made.

**What the panel says:**

| Where | It says | What to do |
|---|---|---|
| **Steps after the recording**, the line `Calibration (calibrat3)` | `stored in the shared folder too, as ...` | Nothing |
| The same line | `not stored in the shared folder, as it isn't good enough` | Record the calibration again |
| The same line | `not in the shared folder yet`, and why | Nothing at once. The line changes by itself once it is stored |
| The checks, **Shared calibrations** (yellow) | How many wait, since when, and why | If it stays for more than a day, see whether you can open the shared folder on that computer. On Windows, open it once in File Explorer |
| The same line | `The config names ... now, and what waits for ... goes on waiting for that one` | Nothing, if that folder comes back. If it is gone for good, run the command that the line gives ([below](#after-a-move-to-a-new-server)) |
| The same line | `the share isn't connected: the folder that is there is another one` | Connect the share. What waits is stored by itself then. If that folder is the right one all the same, run the command that the line gives |
| The same line | `NOT stored in the shared folder, and it won't be by itself` | This computer couldn't keep it (its disk is full, say). Make room, then store it by hand (below) |
| The step's line or the checks | `on this computer's own disk: is the share connected?` | The share isn't connected, and its empty folder took the files. Connect it, then store them again (below) |

**A refusal doesn't take an empty folder for the share.** When campy never stored anything in the folder from this computer, and it is empty and on this computer's own disk, the share may only not be connected. A refusal then waits, since the calibration it is about could be in the real share and would stay good there. It goes by itself once the share is connected or a good calibration is stored in the folder. If that empty folder really is the shared one, run the command that the yellow line gives.

#### After a move to a new server

Name the new folder in the config. New calibrations go there from then on. **What already waits for the old folder doesn't move by itself**, because campy can't know whether the old one is gone or only away. The panel's yellow line says what waits for it.

- **If the old folder comes back,** do nothing: what waits is stored there.
- **If it is gone for good,** run the command that the yellow line gives, in a terminal on that computer, with campy's environment active. It sends all that waits for the old folder to the new one, also when the recordings themselves are deleted by now:

```
campy-calibrate \\oldserver\lab\calibrations --move-waiting-to \\server\lab\calibrations
```

Refusals go along. When a calibration that was refused is in the new folder too, because the old folder's content was copied there, it is marked there.

#### Calibrating again, from the shared folder

As calibrat3 and campy improve, a recording in the shared folder can be calibrated again, on any computer that reaches the folder and has [the three pieces](#on-every-rig-once-in-the-rig-profile) calibrat3 needs:

```
campy-calibrate \\server\lab\calibrations\rig-a_2026-12-29_14-30-05 --calibrat3 C:\campy_data\live\calibrat3
```

- It copies the recording to this computer, looks for lost frames in the copy as on the rig (with `campy-align`, if that hadn't been run), calibrates it with the campy and the calibrat3 that are there, and stores what comes out beside the first one, as `rig-a_2026-12-29_14-30-05_2`. The first one stays as it is.
- **The new one counts as the rig's newest** for that recording, because it was made later. `software` in its `calibration_summary.json` says which campy and which calibrat3 made it.
- If the new one is not good enough, nothing changes where a good one of that recording is there. If the recording had only been refused before, a good result goes in beside the note.

#### By hand, and calibrations from before

By hand, `campy-calibrate` stores what it makes in the folder that the recording's own config names, or in `--store <folder>`. `campy-calibrate <recording folder> --store-only` makes nothing: it stores the calibration that is there already, and tries again whatever still waits. `--rig <name>` gives the rig's name, for a recording that doesn't say it.
- **One from before campy refused calibrations over 1 px** goes in as refused when it is over that, with its recording.
- **One that campy never checked** (made with sleap-anipose, say, or never calibrated) goes in with its recording and `NOT_CHECKED.txt`, not as a good one. A calibration that was there is kept as `calibration.earlier.toml`. Calibrate it from the shared folder, as above, and the result is stored beside it.

### The cage, made by itself too

With the `cage` step on, nobody draws the cage. The first live recording after each new calibration makes it, and every later recording with that calibration uses it. Put it in the rig profile, beside `calibrate`, on a rig whose box has a 1-inch grid on its floor and walls:

```yaml
post:
  calibrate:
    calibrat3: 'C:\campy_data\live\calibrat3'
  cage:
    size: [18, 10]       # the floor, in inches: places a wall that has no grid (a clear pane)
    # height: 305        # mm (default: as high as the walls' grid goes)
    # percentile: 50     # per pixel, of the frames read from each video (default: the median)
```

- **When it runs.** After a recording that `campy-live` tracked in 3D, once the cameras have stopped and the videos are remuxed and joined, when the calibration that recording used has no cage yet. The calibration is the one `campy-live` wrote into the recording's `campy-live-session.json` (or its summary, `campy-live.json`), so a newer calibration recorded since doesn't change it. It runs `campy-cage` on the recording's videos: 31 frames spread through each camera's video and, per pixel, their median, so the animals, which move, are gone ([3D poses](pose3d.md#the-cage-from-the-enclosures-grid-campy-cage)). `campy-cage` took 70 s for a 10-minute recording's 8 videos on an 8-core Intel Xeon Platinum 8558P.
- **What it never does.** It never replaces a cage, made from the grid or drawn by hand, nor one drawn for another calibration (it says that one isn't used). A cage drawn in `campy-live-view` while it runs (a view kept open after the recording) is kept, and `campy-cage`'s dropped. It skips calibration recordings, recordings tracked in 2D only, and `campy-live` run with `--cage off`.
- **What the panel shows.** Under **Steps after the recording**, as **Cage from the box's grid**: for example `the cage from the box's grid, floor 458 x 254 mm (18.05 x 10.01 squares), 305 mm high, beside C:\campy_data\calibrations\2026-11-20_09-00-00\calibration.toml: every recording with this calibration uses it`, with where its check pictures are (`calibration.cage_check\sheet.jpg`, beside the calibration). Before Start, the **3D calibration** check line ends with the cage: `No cage yet: made from the box's grid after this recording (post: cage)`, then `Its cage: made from the box's grid` (or `drawn by hand`).
- **When `campy-cage` won't save one**, the step says why, in yellow, with its check pictures, and the next recording with that calibration tries again:
  - `not saved: CAMERA NAMES SWAPPED? ...`: some cameras' pictures match another camera's calibration better than their own. This recording's 3D is wrong for those cameras. Pin each camera's name to its serial number (`cameraSerials`, [below](#on-every-rig-once-in-the-rig-profile)).
  - `not saved: the grid lands on most cameras' lines by less than x2`: something stayed in most frames (a mouse asleep in a corner), so the median isn't the empty arena.
  - A box with no grid where the cameras look makes the step fail, in red (`No cage: no grid on the floor`): take `cage:` out of that rig's profile.

The step itself has so far run on made-up recordings only (a box drawn through campy's lens model, with its true corners known, in campy's tests). It has been on in the Dell Pro Tower Plus's rig profile since 22 November 2026. That computer's newest calibration (9 November) already has a cage drawn by hand, so the step first makes one after the next calibration recorded there. On 22 November `campy-cage`, the code the step runs, was run there by hand on a 12-minute live recording of 10 November made with that calibration, in a folder of its own (the drawn cage left as it was). It took 27 s and made an 18.01 × 10.01-square cage, 318 mm high, with every camera's picture matching its own calibration. The drawn cage's corners were 2–4 mm from it ([3D poses](pose3d.md#the-cage-from-the-enclosures-grid-campy-cage)). Checked line by line against the grid, that calibration's lenses are good where the animals are, but one top camera had turned about 0.1° within 20 minutes of it. The next calibration there fixes that.

Problems and their fixes are in [Troubleshooting](troubleshooting.md).
