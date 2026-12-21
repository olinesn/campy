# Recording a session from the desktop

This page is for anyone who records on a rig that someone has already set up: no terminal needed. A rig is one recording setup: a computer with its cameras and arena. Every campy recording on the rigs starts this way, live tracking (`campy-live`) included, and so do ChronicRecord sessions with their Pico (the small board that sends the cameras their pulses and tells SpikeGLX when to record) and SpikeGLX (the program that records the probe, an electrode that records brain activity) ([below](#chronicrecord-sessions-the-pico-and-spikeglx)). A ChronicRecord session is a long experiment, usually days, of short recorded stretches, usually with a probe. You double-click the rig's one icon, pick the experiment, check that the cameras look right, press **Start recording** (on a rig with a Pico, also press **Start the Pico** once the page says the cameras are ready), and press **Stop** at the end (or let it stop at the set length). The person who set up the rig makes the icon once; how is at the end of this page. That person, or whoever looks after the rig in your lab, is what this page calls **the person in charge of the rig**: ask who it is before your first recording, because the page sends you to them when something is wrong.

## Before you start

- **The animals and the cage are ready**, and the room is as it should be for the recording (lights, doors).
- **You know who the person in charge of the rig is** (above), and how to reach them.
- **Nobody else is recording on this computer.** Only one recording runs at a time; the page tells you if another one is still running.
- **For a *Calibration recording*, the calibration board is at hand:** you move it through the arena while it records ([below](#calibration-and-the-other-camera-only-experiments)).
- **For a ChronicRecord session with fiber photometry, the animal's fiber isn't connected yet:** at Start the page asks for each LED's current and its power at the fiber's tip, measured with a power meter before you connect it ([step 2](#2-fill-in-the-experiment-and-check-the-list); how: the [run book](https://claude.ai/artifact/NFxr3z2Vvpc9G7gFnK255L)'s Fiber photometry section, or ask the person in charge of the rig).

Paths on the rig are written on this page as on Windows, with `\`. On a Linux rig the same files are written with `/`, for example `logs/post.log`.

## 1. Open the panel

Double-click **campy recording** on the desktop. It is the rig's one icon, for every kind of experiment. (A rig not yet changed over may still have one icon per experiment, named something like **Record with campy (rig)**: double-click the one for your experiment, and skip the Experiment list below.)

- A black window (a command window) opens and fills with lines of text. This page calls it **the black window** from here on. Leave it open: it is the panel itself. You don't need to read it.
- Your web browser opens the panel's page. If it doesn't and the black window says `rig busy`, just wait (see below): don't double-click again. Otherwise, double-click the icon again. If there is still no page, the black window's first lines show its address (`http://127.0.0.1:8765/?t=...`): drag the mouse across the whole address, then press Ctrl+C while it is highlighted (Linux rig: Ctrl+Shift+C; Mac: Cmd+C), and paste it into the browser's address bar with Ctrl+V. Take all of it: the long run of letters and digits after `?t=` is a key without which the page won't open. Don't press Ctrl+C in the black window otherwise: on a rig that other tests don't share, it can stop the recording, or close the panel.

**Text too small?** The top left corner has **Text size** buttons: **A+** makes all the page's text larger (up to twice the size), **A−** smaller. The browser remembers the choice for the next time the page opens. The page also follows the browser's own text size (Settings > Appearance > Font size) and its zoom (Ctrl and +).

The page's top right corner says which version of the software it runs, for example `v2.7.0 +96 · dev · 7bf012ec` (96 changes after the 2.7.0 release): give it when you report a problem. This page also says what changed "on campy newer than 2.12.0". You are on one of those if the corner reads `v2.12.0` with a `+` and a number after it (`v2.12.0 +3`), or a higher version number (`v2.13.0`); if it reads plain `v2.12.0` or lower, you are not. If you can't tell, ask the person in charge of the rig. The page is only for this computer. Working over Remote Desktop, open it in the rig's own browser, inside the Remote Desktop window.

On a rig that other tests share (most of them), the panel first waits for the rig to be free, then holds it for as long as it is open, so that no test runs while you record. While it waits, the black window says `rig busy: …; waiting...` and no page opens yet: that is not a fault, and how long it takes depends on the test that is running. While it holds the rig, Ctrl+C in the black window does nothing: close the panel with **Close the panel** at the top of the page once nothing is recording.

### Pick the experiment

The first box on the page, **Experiment**, lists the rig's kinds of recording, for example *ChronicRecord session (Pico + SpikeGLX)*, *Live tracking, 3 mice* or *Look at the cameras (5 min)*. The panel opens on the one picked last on this computer. Pick yours: the rest of the page changes to it (its cameras, its models, its session lengths and bout settings, its checks), and says which config file (the file of settings behind that experiment) it is.

- **You can only change it while nothing is recording.** That includes a recording an earlier panel left running, and a Pico or SpikeGLX still running (the page's **Still running** box). Stop those first.
- **Each experiment keeps its own settings.** Bout settings and the live-model pair you change on the page are remembered for that experiment only, as before.
- **Missing from the list?** Press **Show all configs**. It lists every config in the rig's configs folder (the one the icon was made for; its path is shown under the list), and says why any of them can't be used. The star (☆/★) adds a config to the Experiment list or takes it off. **Use** records with one that isn't on the list, without starring it. **Look again** reads the folder again after someone adds or edits a config. The stars are kept for this computer, in `status\panel-types.json` in campy's own folder: `.campy` in the user folder of the account logged in on the rig, the one the panel runs in (`C:\Users\<name>\.campy` on Windows, which you can open by typing `%USERPROFILE%\.campy` in File Explorer's address bar and pressing Enter; `~/.campy` on a Linux rig, `~` being that user's home folder).

## 2. Fill in the experiment and check the list

At the top of the page, under **Next recording**, **Record** has a switch (a tick box) for each part of the experiment that can be left out of a recording. Untick one, and the next recording runs without it. The switches, and **Live models** and **Bout settings** where the page shows them, are remembered from earlier: check them, and change one only if you were told to. The switches so far:

- **Video** (for experiments with a Pico and SpikeGLX, and no operant box): off, no camera records. SpikeGLX's run and the gate check start as usual, then the Pico waits for **Start the Pico** (or the start time) and runs its bouts without camera pulses (`chronic_control.py`'s `CAMERA=0`; the gate and the LEDs keep their times). `campy-acquire` (the program that records the cameras), `campy-live` and the viewer don't run, the page shows no cameras, **Live tracking** is greyed out, and the recording ends when the Pico's session ends (or at **Stop**). Its `session.json` is campy's usual one with no cameras, and of the steps after it only the copy (and your own `run` commands) run. Alerts still come while it records: with no `campy-acquire`, campy-session watches the Pico (its session ending early or failing), SpikeGLX (its run stopping, its command server silent, a bout's gate with no file) and the disk, which it stops cleanly below `stopAtFreeGB`, and sends a message as the recording starts and ends ([Alerts](alerts.md#the-pico-spikeglx-and-recorder-campy-sessions-devices-watch)). The same Pico and SpikeGLX checks run in recordings with cameras too. A yellow line in the checks says all this.
- **Photometry** (for experiments with `panel.led_power`, such as the ChronicRecord session): off, the Pico runs the same bouts, gate and camera pulses with the LEDs dark (`chronic_control.py`'s `LEDS=0`: no LED edge is sent to the Pico at all), the page doesn't ask for LED powers, the bout's drawing has no LED rows, and a yellow line in the checks says it's off.
- **Probe** (for experiments whose SpikeGLX records a probe and a OneBox, `spikeglx.devices` such as `(20,1,1)(20,obx)`): off, SpikeGLX records the OneBox alone, the disk check counts the OneBox's rate (`spikeglx.onebox_mb_s`, 1 MB/s by default) instead of `write_mb_s`, the page has no **Live ephys** card, and a yellow line in the checks says it's off. It does what a separate photometry-only config did.
- **Live tracking** (for experiments with live tracking): off, the recording runs without `campy-live`. The cameras are recorded and shown in the viewer as usual, but nothing is tracked, the live models can't be picked, and the checks don't look at `campy-live`'s environment. A yellow line in the checks says it's off.

The switches are remembered for that experiment, so the next panel starts with them as you left them at the last Start. The recording's `session.json` says which were on (under `fields`, `switches`), and its `logs\session-config.yaml` begins with a line naming any that were off. The config file isn't changed.

Under **Saved with the recording**:

- **Experiment name**: for example `Social hierarchy, week 3`.
- **Animal IDs**: the animals in the cage, separated by commas: `M12, M14, M15`.
- **Animals to track** (only for experiments with live tracking, and hidden while **Live tracking** is switched off): how many animals are in the cage, a whole number from 1 to 20, the same as the number of **Animal IDs** above. It opens on the number used last, so check it against the cage and change it only if the number of animals changed. The rest of this item is for the person in charge of the rig. Live tracking keeps that many identities in 3D, so set it to the animals really there. It opens on the number last started with that experiment, or the experiment's own (`live.animals` in its config, or 5 when the config doesn't say). The note under it gives the config's number when yours differs, and says in yellow when the Animal IDs above don't count as many (you can still start). The checks list says what it sets: `campy-live --animals` and, unless the config's `live.args` gives one, `--max-instances` too, one more than the animals when the experiment tracks in 3D (a spare detection per camera frame, so a mouse found twice can't push another mouse out: [Live tracking](live-tracking.md#one-spare-detection-per-camera-frame-with-3d---max-instances-animals--1)). With trained models, a number other than the config's makes the first start with it about 30 s slower on the Windows rigs' NVIDIA GPUs, while `campy-live` builds its compiled engines for that many animals; later starts load them from the cache. A `--max-instances` in the config below your number is a warning: `campy-live` can't find more animals than that in a camera's frame. The number is saved in the recording's `session.json` (under `fields`, `liveAnimals`) and in its `logs\session-config.yaml` (`live: animals:`, marked "entered on campy-session panel's page"). The config file isn't changed.
- **Notes**: anything worth knowing later: `cage 2, new bedding`.
- **Copy each recording to** (optional): a folder for the copies, for example the lab's network share (a folder kept on another computer that the whole lab can reach: it looks like `\\server\share\your folder`; ask the person in charge which one is yours, and leave the box as it is if nobody told you to change it). After each recording ends, the computer copies its folder there, in the background, while the next recording goes on. Then it reads every file back from both places and checks that they are the same, byte for byte. The page remembers the folder for next time; empty the box for no copies. For ChronicRecord sessions, some lengths fill this box in with a folder of their own when you pick them (the 6-day session and the gate test go to the lab's server): change it if this recording should go somewhere else. Such a length's folder is its own: starting one of those lengths never changes the folder the other lengths fill in, and if you change the box for it, the page remembers your change for that length only (switching lengths back and forth keeps what you typed for each). Picking a length without a folder of its own puts back the experiment's usual folder, the one last used for such a length.
- **Delete each recording from this computer once its copy is checked** (off unless you tick it): once every file of a recording is the same in the copy, its folder is deleted from this computer, to free the disk for the next one. A recording that didn't end cleanly (the page says "it didn't end cleanly", for example because `campy-acquire` failed) is copied and checked too, but always kept here, and an alert is sent so you know its disk space wasn't freed: look at its logs, then delete it by hand. If any file differs, if a program (SpikeGLX, the viewer) still has a file in it open (on Linux, campy sees only the programs of the user it runs as: close other users' programs first), if anything in it changed after the check, or if the copy is on this computer's own disk, the same as the recording's (as when the network share it goes to isn't mounted and the copy went into the empty folder where it would be) or through a network share of this computer's own (one from `localhost`, a loopback address or this computer's own name), the recording is kept here, and the page says why. This can't be undone, so tick it only when the copy folder is where the recordings are kept for good. Nothing is ever deleted in the copy, and another recording's copy is never copied over: if the copy folder already holds another recording's folder of the same name, the copy fails, an alert is sent, and both stay as they are. The page remembers it for next time, with the folder, so check both before each Start: someone else may have filled them in.

These are saved with the recording, so you can find it again. If the page can't reach the copy folder when you press Start, it says so and doesn't start: check the address, or open the share once in File Explorer. If only the last folder is missing (for example a new `\\server\share\your folder\new-project` in a folder that is there), it says the folder doesn't exist yet and shows **Create this folder**: press it, then **Start recording** again. It makes only that last folder, so a mistyped share or parent folder makes nothing.

Next to them, under **Checks**, is a list of checks:

- **ok** (green): fine.
- **warning** (yellow): you can still record, but read it. The usual one: less free disk space than usual.
- For ChronicRecord sessions the disk line instead compares the free space with what the chosen length needs, and a length that doesn't fit stops the start ([below](#chronicrecord-sessions-the-pico-and-spikeglx)).
- **stops the start** (red): the recording can't start until it is fixed. Ask the person in charge of the rig.

For ChronicRecord sessions, under **Start recording**, a drawing shows **one bout as the Pico runs it**: a row for each of its outputs (the record gate to SpikeGLX on GP2, the camera trigger on GP3, the blue LED on GP4 and the yellow LED on GP5: GP2 to GP5 are the Pico's four output pins, each an on/off electrical signal, a TTL; the gate is high, drawn raised, while SpikeGLX should be writing a file). You don't need to work the drawing out: it is there to check that the bout looks as planned, from 5 s before the gate opens to the next bout, with a time axis under it in seconds from the gate opening (0 s). The stretches between the axis marks aren't drawn to scale. The LEDs' stretch is the exception: it is zoomed in to milliseconds and shows the camera's real pulses, so you can see which frames each LED lights, which LED comes first, and any dark gap between them. It follows the **Bout settings** as you change them: the page sends a setting when you leave its box or press Enter, and also after a short pause in typing.

![One bout as the Pico runs it: the record gate, the camera's pulses, the blue LED and the yellow LED, with the LEDs' stretch zoomed in to milliseconds](images/panel-bout.png)

*(The ChronicRecord config's bout, with its fiber photometry pattern: yellow 50 ms, 150 ms dark, then blue 50 ms, lighting frames 300-302 and 312-314. Each LED row has its wavelength's colour and, with LED power on, the driver current and power at the fiber tip last confirmed at a Start. Dark theme.)*

**LED power (ChronicRecord, fiber photometry).** When you press **Start recording**, the page first asks, for each LED, for its current on the Doric LED driver (mA) and its power at the tip of the fiber (µW), measured with the power meter **before the fiber is connected to the animal**. The boxes are filled in with the last values confirmed with that experiment, and say when that was (in yellow if it was an earlier day). Change them or check them, then press **Confirm and start**. If you change a current, measure that LED again and change its power too: the power box keeps its last value, and **Confirm and start** saves both boxes as they are. The recording doesn't start without them. They are saved in the recording's `session.json` (under `fields`, `ledPower`), with the time they were confirmed. Under **Start recording** the page shows the last ones. A config turns this on with `panel.led_power`, the list of its LEDs' names.

For most experiments the recording's length is fixed by the rig's settings, and the page shows it (for example `2:00:00 each`). For ChronicRecord sessions you pick it, under **Session length** ([below](#chronicrecord-sessions-the-pico-and-spikeglx)).

**Aim cameras.** Only needed when you were told to point or focus the cameras; otherwise skip this paragraph. Under **Start recording**, **Aim cameras** opens `campy-aim`'s window on the rig's own screen: every camera live, without recording, to point each one at the arena, focus it, and set its aperture (how wide the lens opens) and gain (how much the picture is brightened electronically) ([Aiming and focusing the cameras](aim.md)). It opens on the screen the panel was started from: working over Remote Desktop, that is inside the Remote Desktop window. If the browser covers it, look in the taskbar. It opens with the experiment picked on the page, and the icon's own options. While its window is open the page says so, and **Start recording**, the Experiment list and **Close the panel** wait: `campy-aim` uses the cameras, as a recording does. When you are done, press **Close campy-aim** on the page. The browser asks "Close campy-aim?": press OK. Gains you changed in the `campy-aim` window are lost unless you saved them there first: click the window, then press `s`. You can also close the window itself, with its close button, or by clicking it, pressing `q`, and answering **Close campy-aim** to the question it asks. The page then says `campy-aim closed`, or, if it failed, its exit code and why, in `campy-aim`'s own words, for example `Not opened: Camera0 (...)` and `No camera opened.`; the whole of what it printed is in the file the page names (`logs\campy-aim-<date>-<time>.log` in campy's own folder, `.campy`, as under [Pick the experiment](#pick-the-experiment)). Pressing the button again while the window is open starts no second one. The button is greyed out, with the reason beside it, while anything records (a recording, one an earlier panel left running, or a Pico or SpikeGLX still running), with **Video** switched off, or for a config with no cameras. On a rig that holds the rig's lock, `campy-aim` runs inside the panel's hold on it, as a recording does.

## 3. Start

Press **Start recording**. Within about a minute, depending on the rig, the page shows **Recording** at the top.

**On a rig with a Pico** (the page shows a card titled with the Pico's port, for example **Pico (COM5)**), **Recording** only means that campy is running and the cameras are waiting: they take no pictures, and nothing is saved, until the Pico starts. When the card says all the cameras are ready, press **Start the Pico** and confirm; if you gave it a time, it starts by itself then ([ChronicRecord sessions](#chronicrecord-sessions-the-pico-and-spikeglx)).

**If the start fails** before the camera program starts (for example, the audio recorder, RECORDER, the program that records sound on a rig with microphones, doesn't start), nothing is recorded. campy newer than 2.12.0 (see the version in the top right corner, [step 1](#1-open-the-panel)) says **Previous start: nothing was recorded**, with the reason, shows a red **NOT RECORDING** banner and sounds an alarm until you press **Stop the alarm**; 2.12.0 or older shows no banner. A start you stopped yourself with **Stop** ([5. Stop](#5-stop)) says **Previous start: nothing was recorded** too, with no banner and no alarm. Either way, before you start with the animals, check that the page says **Recording** (on a rig with a Pico, also that the Pico has started). If the start failed, tell the person in charge of the rig, or fix the cause, and press **Start recording** again.

Once it is recording, the page shows:

- **Each camera's picture**, refreshed every second. Check that every camera shows the cage. Before a camera's first frame it says "No picture yet" instead (in ChronicRecord sessions, until you start the Pico, since the cameras wait for its pulses). Under each one, a green **OK**, or a yellow label saying what's wrong (see below), and its frames per second, which should be steady.
- **Disk free**, and about how long it lasts. For ChronicRecord sessions, what the rest of the session's plan still needs instead (an estimate), with how many GB it is short in red if it doesn't fit. A ring next to the number shows the drive the recording goes to (for example `of 4.0 TB on D:`): grey for what is already used, yellow for what the rest of the plan needs (red if it doesn't fit), green for what stays free. If the recordings are copied onto another drive of this computer or a network share (the folder in **Copy each recording to**, as it is now), a small ring below shows that drive too, for example `C: 460 GB free of 1.0 TB`.

  ![The Disk free tile: a ring for the 4 TB recording drive, mostly the plan's estimate, and a small one for the drive the copies go to](images/panel-disk-free.png)

  *(An example, with made-up numbers.)*
- **Tracked in 3D**: how many animals the live tracking sees, for example `5 of 5`.
- **Programs**: each should say **running**.
- **Operant box**, on a rig whose experiment runs an [operant box](operant-boxes.md) task: the trial (for example `Trial 12 of 100`), the task's state, and how many times each sensor went active (`poke_left 31 · poke_right 7`). Before the first camera frame it says **Waiting**: the task starts with the recording.
- The time recorded so far, out of the recording's length.

## 4. While it records

- **The time**, at the top right beside **Recording**: how long it has recorded, of how long it records, and how much of it is done (`0:01:36 of 0:10:25 · 15%`), with a bar. It moves on every second. In ChronicRecord sessions it is the Pico's session time (`…, the Pico's`), counted from the moment the Pico started.
- **Bookmarks**: when something happens you'll want to find later (a fight, a rearing, a disturbance in the room), type a few words in the box under **Bookmark** and press **Add** (or Enter). It notes the exact moment, with your words, in the recording's `bookmarks.csv`.
- **The viewer**: a separate window may show the cameras with the tracking drawn on them. If someone closed it, **Open the viewer again** brings it back. Closing it never affects the recording.
- **Warnings** lists anything that went wrong, and things that went wrong and were then fixed. Yellow labels on a camera mean:

| Label | What it means | What to do |
|---|---|---|
| `NO FRAMES` | The camera stopped sending pictures | Tell the person in charge of the rig; the other cameras keep recording |
| `PAUSED 4:30` (grey, on every camera at once; 4:30 is how long the pause has lasted so far) | The trigger (the device that tells every camera when to take each picture) is pausing as planned, as between the bouts (the stretches that record) of a ChronicRecord session: no camera gets pictures until the next bout | Nothing. If it lasts longer than the longest pause the rig allows (a setting of the rig's: `alertNoFramesSec` in its config), it turns into `NO FRAMES`: the trigger has stopped |
| `LOST`, `GAP`, `LATE` | The camera lost or delayed a few frames in the last 10 seconds | Nothing, unless it keeps coming back: then note it in a bookmark |
| `1 FRAME AHEAD` or `BEHIND` | That camera is out of step with the others | Stop, and start a new recording. In a ChronicRecord session, ask the person in charge of the rig first: stopping ends the session |
| `40.0 FPS` (lower than the others) | The camera is falling behind | Tell the person in charge of the rig |

**You can close the page** at any time: the recording goes on. Open it again from the black window's address, or by double-clicking the icon, which opens the same page again. A tab left open, or one the browser brings back when it starts again, keeps working with the next panel too: the page's address stays the same from one panel to the next. While the panel is closed, the page says so at the top (**The panel is closed**) and comes back by itself once the panel is open again. You should only ever have one tab of the panel: when the panel opens a new one, the older tabs close themselves. A tab that couldn't close itself says so:

- **The panel is open in another tab**: close this tab (the × on the tab, at the top of the browser), or press **Show the panel here**, which closes the other one.
- **This tab belongs to a panel that was closed**: close this tab. If you don't have another tab of the panel, double-click the **campy recording** icon to open it.

**Don't close the black window** while recording if you can help it. If you do by mistake, the recording still goes on to its end. When you open the panel again, it shows that recording as still running, with a button to stop it.

## 5. Stop

The recording stops by itself at its set length. To stop earlier, press **Stop** at the top. On a rig with a Pico, SpikeGLX or the audio recorder (RECORDER), the page first asks **End the recording?**: press **Keep recording**, **Stop after this bout** (shown only once the Pico has started) or **Stop now** (what each does: [ChronicRecord sessions](#chronicrecord-sessions-the-pico-and-spikeglx)). Each camera then finishes its video, which takes a few seconds.

**Stop before it records.** On campy newer than 2.12.0 (version in the top right corner, [step 1](#1-open-the-panel)), **Stop** is there once the page says **Checking**, and while it says **Starting SpikeGLX, gate check** or **Starting campy-live**, not only once it says **Recording**. Pressed then, for example while live tracking loads its models (up to 2 minutes) or the operant box sets up, it ends the start: nothing is recorded, and SpikeGLX's run and the audio recorder (RECORDER), if they had started, stop too. On a rig with a Pico, SpikeGLX or RECORDER, the page asks first, and **Stop now** ends the start. The page says **Finishing** while what had started ends, then **Previous start: nothing was recorded**, with the reason (`Stopped (the page's Stop) before the recording started`), and you can press **Start recording** again. On 2.12.0 or older, **Stop** appears only once the page says **Recording**.

If the button has read **Stopping…** for more than a minute, a camera has hung: press it once, and it reads **Stop now, without closing** for 5 seconds; press it again while it does. That stops at once, without waiting for that camera to finish its video. (If the set length has passed and the page still says **Recording** a minute later, a camera has hung: press **Stop** (on a rig with a Pico, then **Stop now**), and then do as above.)

After the recording, the page shows **After the recording** (at the top: **Finishing the recording's files**, with a progress bar and which step of how many is running, for example `Step 4 of 8 · Calibration (calibrat3) · 0:47`; each step is explained [below](#the-steps-after-the-recording)). Under **Steps after the recording**, the running step says what it is doing and for how long. Once those steps are done, the **After the recording** box is called **Previous recording**, with when it ended and how long it lasted. Under **How it went**, a few lines say what went wrong while it recorded, so the problems shown under **Warnings** aren't lost when the recording ends:

- the cameras that dropped frames, each with how many of the frames it took: `6 of 8 cameras dropped frames: Camera2_mid 501 of 3,285, ... (the video encoder fell more than 5 s behind: writeQueueMaxSec)`; the name at the end is the rig's setting, for the person in charge of the rig;
- frames lost in a stopped video encoder (ffmpeg, the program that writes each camera's video) or before they reached the computer, a camera's error, a camera that stopped without closing its video;
- each critical alert, with the time it turned critical and whether it was resolved (the problem went away) or still open (still there when the recording ended), and the warnings still open at the end. An alert is a problem campy noticed while it recorded, the same ones the **Warnings** list showed ([step 4](#4-while-it-records)): a critical one is serious (a camera that sent no frames for 10 s, for example) and is marked **critical** in red there, and a warning is a lesser one, marked **warning** in yellow. An alert's text is as it was when campy noticed it, so a count in it (frames dropped so far, for example) can be lower than that camera's total in the first line.

A recording without a problem says so in one line: `All 8 cameras: every frame saved (3,285 frames each)`. The lines come from the files in the recording's folder (each camera's `metadata.csv`, `logs\campy-acquire.log` from campy-acquire, the program that records the cameras, and the alerts files at the top of the folder: `alerts.log`, plus, on some rigs, `alerts-devices.log` for the Pico, SpikeGLX and RECORDER and `alerts-live.log` for live tracking). They stay on the page until the next recording starts, also when you open the page again, or close the panel and open it again. Lines about frames dropped or lost, a camera's error and critical alerts are red, like the dropped-frames example above; warnings still open at the end are yellow. If a line is red, tell the person in charge of the rig.

### The steps after the recording

Below **How it went**, under **Steps after the recording**, the computer runs the rig's own steps, in this order. A rig has only some of them:

- **Video files**: turns the videos into ordinary video files (checked to be identical to what was recorded);
- **Joined video files**: only when a camera's video was written in more than one file (its ffmpeg was restarted during the recording): joins them into one;
- **Cameras on the trigger's timeline**: writes, for each camera, each frame's trigger pulse and its time (`aligned.csv` in the camera's folder), so the cameras' frames can be matched;
- **Calibration (calibrat3)**: after a calibration recording only: makes the cameras' 3D calibration from its videos, with calibrat3, the program that does this ([Calibration](calibration.md#a-calibration-every-day-made-by-itself-calibrat3));
- **Cage from the box's grid**: on a rig whose box has a 1-inch grid, after the first recording with a new calibration, works out from the videos where the box's floor and walls are, so that nobody has to draw the cage (it takes about a minute). Yellow means it didn't save one, and says why: tell the person in charge of the rig;
- **Audio on the frames' clock**: on a rig that records sound (with Avisoft RECORDER, the program that records it): puts the sound on the cameras' clock, so the sound of each frame can be found;
- **Tracking files for LUC3D**: writes the tracking in the files LUC3D opens (LUC3D is the program for looking at the tracking in 3D and correcting it);
- **Copy**: with a folder in **Copy each recording to** (filled in before the start, [step 2](#2-fill-in-the-experiment-and-check-the-list)): copies the recording there and checks the copy ([Copies](#copies), below);
- **Extra commands**: any the rig's settings add.

Each step turns green when done (grey **skipped** when it has nothing to do). A step that fails turns red (**failed**) and says why: tell the person in charge of the rig. The top of the page then says **Ready to record**: you can start the next recording, even while a copy is still going ([Copies](#copies), next).

### Copies

With a folder in **Copy each recording to**, the page then lists the recording under **Copies**, and as the **Copy** step under **Steps after the recording**: waiting, copying (how many GB so far, at what speed, with a progress bar and about how long is left at that speed, with the time it should be done), checking (how many GB read back so far, at what speed, and about how long is left), done, or failed with the reason. The GB so far are what the copy program has really written, so a big file (a SpikeGLX `.ap.bin`, for example) counts little by little as it copies, not all at once as it starts; a copy whose number keeps rising is still going.

- **verified**, beside the recording's name under **Copies**, means every file is the same in the copy, byte for byte.
- **1 not the same** (or more) means a file differs or is missing there, and the copy failed: the recording stays on this computer, and an alert is sent (a message to whoever the rig's alerts go to). Tell the person in charge of the rig.
- **deleted here** or **kept here**, with **Delete each recording from this computer once its copy is checked** ticked, says what became of the recording on this computer; kept says why. A recording deleted here is in the copy folder only.

Copies go one at a time, so a recording waits while the one before it copies. You can start the next recording right away: copying doesn't disturb it, and the next recording always goes into a new folder, so it never writes to or deletes one still waiting to be copied.

On campy newer than 2.12.0 (version in the top right corner, [step 1](#1-open-the-panel)), a start that fails before the camera program starts (the audio recorder not starting, for example) records nothing: the page says **Previous start: nothing was recorded**, with the reason, and its folder, which holds only logs, isn't copied but stays on this computer.

**The strip at the top of the page.** In short: while a copy runs, a strip at the top of the page shows how much is copied and how long is left, and there is nothing for you to do but leave the computer on. The details: while a copy is running or waiting, a **Copying in the background** strip at the top of the page shows it, with its progress bar and time left, and says you can start a new recording; it stays during the next recording, until the last copy is done. Its top right corner shows how much is done and the time left in big numbers, readable from across the room (`41% copied  4:33 left`), the time left counting down every second, and under them how fast it is going and the time it should be done (`110 MB/s · done around 6:29 PM, then checked`). The row under them says the same speed (`7.2 of 7.7 GB at 110 MB/s`). That is the copy running now: copies waiting behind it come after, and the byte-for-byte check after the copy gets its own time left once it starts (`checked`). Until there is a rate to go by (the first few seconds of each), it says **estimating…**. The speed is the copy's over its last 20 seconds or so (the check's read-back speed while it checks), not its average since it began, so a slowdown shows within seconds; the time left goes by the same speed (by the average until there is one), and eases toward each new estimate rather than jumping.

If nothing more is copied (or read back) for 15 seconds, the corner says **stalled**, in amber, with how long nothing has moved (`nothing copied for 0:45`), and the row says it too, with no speed or time left; it goes back to both once the copy moves again. A stall that lasts minutes is worth a look at the network share.

Under the speed, a small plot shows the speed since the copy began (since the check began, once it checks), from 0 at the bottom to its peak at the top, with the peak written under it (`since it began (5:52) · peak 118 MB/s`): a slow patch or a pause shows as a dip, down to 0 for a pause of a few seconds. It keeps the whole copy on it, however long, in at most 120 points, so on a copy of days each point is the average over a longer stretch.

**Leave the computer on** until the last copy is done, and don't close the panel's command window (the black window that opened with the panel): the copy runs in it, and closing it stops the copy (a recording still running goes on to its end, as in step 4).

**How long it takes.** On the 8-camera rig, a 2.1 GB recording (about 15 minutes) took under 2 minutes to copy to the network share. On the Dell Pro Max Slim FCS1250, a 7.6 GB recording (most of it one 5.5 GB SpikeGLX file) took about 7 minutes to copy to a network share (about 17 MB/s), the page's bar and time left following it the whole way. Checking reads it all back, so expect it to take about as long again.

![The top of the page during a recording, with fake data: the recording's time and percent beside Recording, and the background copy's time left in big numbers at the top right](images/panel-copy-time-left.png)

### At the end of the day

When you are done for the day, press **Close the panel** at the top of the page (it shows whenever nothing is recording and no steps after a recording are running). The browser tab then closes by itself; if it stays, close it. (On a rig that other tests don't share, Ctrl+C in the black window closes the panel too.) If recordings are still being copied, the panel stays open until the copies are done, then closes by itself; leave the computer on until then. **Close now, without the copies** closes it at once: the recordings not copied stay on this computer. Tell the person in charge of the rig, who can copy them later (each one's `logs\post.log` gives them the command).

## ChronicRecord sessions: the Pico and SpikeGLX

*The [ChronicRecord run book](https://claude.ai/artifact/NFxr3z2Vvpc9G7gFnK255L) (source: [chronicrecord-run-book.html](chronicrecord-run-book.html)) takes a multi-day session from the day before to the files on disk, with the wiring and fiber photometry; this section is the panel's part of it.*

For ChronicRecord sessions the same page also runs the Pico (which makes the camera pulses, SpikeGLX's record gate and the two LED drivers' TTLs, on/off electrical signals) and SpikeGLX, which records the probe while the gate is high. It replaces the PowerShell launcher (`chronic6day.ps1`). What changes:

**Before the start.** Pick the **session length**: 6 days, a 15-minute gate test (3 bouts), an hour, or an 8-hour overnight rehearsal (96 bouts; on 6 November it took 152 GB: SpikeGLX 150 GB, the videos only 2 GB with no animal in the cage, so it fits easily; the 6 days, about 2.9 TB, fit on the rig's 4 TB data disk). The page shows what that plan holds (bouts, camera pulses, camera time). campy records exactly the plan's camera time, so the two always agree. A gate test goes into `D:\data\gatetest\`, a rehearsal into `D:\data\rehearsal\`, the others into `D:\data\` (all on the 4 TB data disk). The checks add:

- the Pico answers and isn't running anything;
- SpikeGLX answers, isn't running a run, and its trigger is TTL (so it writes files only while the gate is high). If SpikeGLX isn't open, the page opens it at Start. Before that, if the data folder SpikeGLX remembers (the first `dataDir` in `_Configs\mainapp.ini`, next to `spikeglx.exe`) is gone, for example deleted from this computer after its copy was checked, the page points it at the new recording's `spikeglx` folder (the old ini kept beside it as `mainapp.ini.campy-<date_time>.bak`), since SpikeGLX would otherwise open on a *Created Data Directory* dialog and not answer until someone clicks OK;
- Windows Update is paused until a day after the session ends. If not, it's a warning with a **Pause Windows Update** button: Windows asks for administrator rights, click Yes (on an account that isn't an administrator, Windows asks for an administrator's password: ask the person in charge of the rig);
- USB selective suspend is off (a Windows power setting that lets it switch off a USB device it thinks is idle, a camera for example; a warning if not: tell the person in charge of the rig, who turns it off once, as administrator, with `tools\windows\disable_usb_selective_suspend.ps1`, [Install](install.md), step 9);
- **the disk:** how much the chosen length needs, against the free space where it records, for example `Disk: this length needs about 162 GB of the 370 GB free` for the overnight rehearsal. It counts SpikeGLX (24 MB/s while the gate is open, plus its 1 s margin before and after each bout) and the videos (0.6 MB/s a camera while the cameras take frames, more than a cage with mice usually writes), so it is an estimate, and it keeps `stopAtFreeGB` (2 GB) free on top. A length that doesn't fit is red and stops the start: 6 days need about 2,910 GB, so on the PC's own disk the page says how many GB short it is and asks for a shorter length or a data disk. If you really mean to start it anyway (data will be moved off the disk during the session), **Start recording** asks first, naming the shortfall; nothing else that stops the start can be passed over. Above 80% of the free space it is a warning.

**The bouts.** Under the length, **Bout settings** shows what each bout does, and each setting can be changed there:

| On the page | The Pico's setting | The config's (in brackets, chronic_control.py's own where it differs) |
|---|---|---|
| A bout every (s) | `INTERVAL` | 300 |
| Baseline: gate open to the LEDs, and camera off to gate closed (s) | `TOTAL_BASELINE` | 10 |
| Camera on before the LEDs (s) | `CAMERA_LEAD_IN` | 5 |
| Camera time, normal bout (s) | `STANDARD_STIM_DURATION` | 10 |
| Camera time, long bout (s) | `EXTENDED_STIM_DURATION` | 240 |
| A long bout every (bouts; the first is long) | `EXTENDED_EVERY` | 6 |
| Blue LED on (ms) | `PULSE_WIDTH_C` | 50 (30) |
| Yellow LED on (ms) | `PULSE_WIDTH_D` | 50 (30) |
| Yellow LED first (1), or blue first (0) | `YELLOW_FIRST` | 1 (0) |
| Dark between the two LEDs (ms) | `LED_GAP` | 150 (0) |

Below them a line says what one bout does from the gate's opening, for example *camera on at 5 s; yellow LED at 9.999 s for 50 ms (frames 300-302), then 150 ms dark, then blue for 50 ms (frames 312-314); camera off at 245 s and gate closed at 255 s in a long bout, at 15 s and 25 s in a normal one*, with a warning if an LED would switch during a frame's exposure. Each LED lights once a bout. The config's LED settings are the fiber photometry's "snapshot" pattern for the neuro-seeER reporter: see [Fiber photometry](../chronicrecord/README.md#fiber-photometry-snapshots) for the light path and the photoreceivers' settings. Keep each LED on for at least 18.7 ms (one 60 Hz cycle plus 1 ms at each edge) if you'll read the flashes with `photometry_snapshots.py`: a shorter flash is read over less than a cycle, so the mains hum isn't averaged out of its value (its row's `note` says so). The length's plan (number of bouts, camera time), the disk check and campy's recording time follow at once.

- **The config file isn't changed.** The page's settings are for the recordings started from it. A changed setting is outlined, with the config's value under it. **Back to the config's** undoes every change; an emptied field undoes its own.
- **The page remembers them.** The next panel opened with the same config starts from the last settings its page had, and says so (`2 changed, as the last panel left them (Mon 9 Nov, 3:12 PM)`). They're kept in `status\panel-bouts.json` in campy's own folder (`.campy`, as under [Pick the experiment](#pick-the-experiment)), one entry for each config; **Back to the config's** removes that config's.
- **The checks list says what was changed**, and a setting a bout can't have stops the start with the reason: an LED outside the camera's time, a bout that runs into the next, the camera starting before the gate opens, or more bouts than the Pico holds (2,048: 7.1 days at one bout every 300 s).
- **The recording says which settings it ran with.** Its `logs\session-config.yaml` has them in `pico:`'s `set:`, the line marked `# panel (bout settings set on campy-session panel's page: ...)`, and its `launcher.json` has every setting the Pico ran with. The Pico's own log, in the session's `pico\` folder, lists each bout's times, as always.
- **They can't change while a recording runs.** The Pico starts with the settings the recording was started with.
- **To keep settings for every session,** put them in the config's `pico:` section, in `set:` (for example `set: {INTERVAL: 600}`; the LEDs' in seconds there, `PULSE_WIDTH_C: 0.05`). The camera's rate (`CAMERA_FPS`, which must match campy's `frameRate`) and the finer timing settings are in `set:` only.

You can also give a time for the Pico to start (`7:20 PM`); otherwise you start it yourself.

**Start.** The page shows each step as it goes:

1. **SpikeGLX:** its run starts into the session's folder (`spikeglx\`), with recording on.
2. **Gate check:** the gate blinks once, and SpikeGLX must open a file for it. If it doesn't, nothing else starts and the page says what to check (SpikeGLX's trigger, the gate's cable).
3. **The cameras:** campy starts, and the cameras' window opens. They wait for the Pico's pulses. The **Pico** card counts them as they get ready (`Cameras getting ready: 2 of 4`), then says **All 4 cameras are ready** in green, with a short chime, and the browser tab's title changes to *Cameras ready*: no need to watch the black window. If SpikeGLX doesn't start or the gate check fails, nothing records. campy newer than 2.12.0 (version in the top right corner, [step 1](#1-open-the-panel)) may then show a red **NOT RECORDING** banner over the top of the page, with an alarm every 10 s until you press **Stop the alarm**. With or without it, don't run the trial unless the page reached **Recording** and the Pico started. Fix the cause and press Start again.
4. **The Pico:** once every camera is ready, press **Start the Pico** (it asks first), or it starts by itself at the time you gave. If a camera isn't ready, the button says so: stop, and start again.

While it records, the **Pico** card shows the bout (for example `bout 212 of 1728`, or `between bouts`), the camera pulses so far, and when the session ends. The **SpikeGLX** card shows its run, whether a file is open (the gate is high), and how many files this session has.

**Live ephys.** Below the Pico and SpikeGLX cards, the **Live ephys** card shows the probe while SpikeGLX runs (before, during and after a recording; not while SpikeGLX runs no run). An experiment that records no probe (its `spikeglx.devices` naming only the OneBox, as ChronicRecord's photometry-only one), or one whose **Probe** switch is off, has no card. Press **Show the probe live**:

- **Oscilloscope:** the last 2 seconds of the picked site and its 3 nearest, filtered as for spikes. **−** and **+** change the scale.
- **Spikes, last 10 s:** every spike found, by its depth on the probe; darker is bigger.
- **Probe map:** each site's spikes a second. Click a site to pick it.
- **Its last 30 spikes**, their mean, and the threshold (dashed). The threshold is in multiples of the site's noise (4.5 to start). **All sites** sets it everywhere, **This site** for the picked one only.
- **The camera's frame** (and the Pico's bout) on the card's status line, and a tick for each frame along the top of the oscilloscope. A bout already under way when you opened the card has no frame numbers; they start with the next bout.

- **Units:** with templates from a Kilosort sort of this probe (the config's `spikeglx.templates`), each spike is coloured by its unit, the busiest units are listed with their spikes a second (click one to see its last 30 spikes), and the status line says what share of spikes were sorted ([Live electrophysiology](live-ephys.md#a-live-sorter-from-a-kilosort-4-sort)). With `spikeglx.match: learned` too, the templates also find spikes below the threshold, and the status line says how the matcher keeps up and how far its templates have moved with the probe's drift.

It only reads from SpikeGLX: it never changes SpikeGLX or what it records. It runs in a program of its own at low priority, only while the card is shown, and stops when you press **Hide** or close the page. Its spikes are threshold crossings, sorted into units only with templates (above). How it works and what it costs: [Live electrophysiology](live-ephys.md).

**Stop.** **Stop** asks first, and offers two ways (**Stop after this bout** only once the Pico has started; before the page says **Recording**, **Stop now** ends the start: nothing is recorded, and SpikeGLX's run stops, see [5. Stop](#5-stop)):

- **Stop after this bout:** the Pico finishes the bout it is in, so its gate falls on time and SpikeGLX's file closes as planned; then campy and SpikeGLX stop.
- **Stop now:** the Pico stops at once (every output low), then campy, then SpikeGLX.

**The end.** campy stops by itself after the last bout's last frame. The page then waits for the Pico's last gate (10 s later) and stops SpikeGLX's run.

**If campy fails on its own** (a camera lost, say), the Pico and SpikeGLX are left running: the animal's LED schedule goes on, and SpikeGLX keeps recording its bouts. The page says so under **Still running**, with **Stop the Pico**, then **Stop SpikeGLX's run**, for when you or the person in charge of the rig decide. If you aren't sure, ask them before pressing either. The same buttons appear if the panel's window was closed during a session and the panel was opened again.

The session's folder, `D:\data\<date_time>\` (on the 4 TB data disk; recordings made in `C:\data` before 10 November 2026 were moved there), also holds `spikeglx\` (SpikeGLX's run, named `chronic_<date_time>`) and `pico\` (the Pico's log, `<date>\timestamps.txt`, and its program's output, `session.out`).

### Calibration and the other camera-only experiments

The other experiments on the panel of the rig that runs ChronicRecord sessions, the Dell Pro Max Slim FCS1250 (*Calibration recording*, *Look at the cameras*, the two *Live tracking* ones) use the Pico too, since 10 November 2026: it is the only board on the cameras' trigger line. Each runs a camera-only Pico session (no gate, no LEDs, no SpikeGLX), as long as the experiment's recording (the calibration: 60 s at 10 frames a second). Press **Start recording**, then **Start the Pico** once every camera is ready, as above. The recording stops by itself at the end, and **Stop** stops both. During a calibration, on any rig, move the calibration board through the whole arena while it records (on a rig with a Pico, from when you press **Start the Pico**), turning and tilting it, so that every camera sees it from many angles ([Calibration](calibration.md#a-calibration-every-day-made-by-itself-calibrat3)).

Before that day these experiments still started the Arduino that pulsed the cameras before the Pico, which had been unplugged since 2 November. Each stopped 2 s in, with *campy-acquire ended with exit code 1* and, in its `logs\campy-acquire.log`, *Could not open the trigger Arduino's serial port COM9*. Now the checks list says which board pulses the cameras (**Trigger: the Pico**), and stops the start if that board isn't there ([One trigger board per rig](sync.md#one-trigger-board-per-rig)).

## Where the recording is

At the top of the page, under the rig's name, is the recording's folder, for example `D:\data\2026-10-23_14-02-11`: after **Recording into** while it records, **This recording's folder:** while the steps after it run, and **Previous recording's folder:** once they are done, until the next recording starts (for a calibration recording, the words call it a calibration). The page still shows it after you close the panel and open it again. Earlier recordings are beside it, each in a folder named by the date and time it started. It holds:

- one folder per camera, with its video and its `metadata.csv` (the camera's settings and how many frames it saved);
- `bookmarks.csv`, your bookmarks;
- `session.json`, which records the experiment, the animal IDs, your notes and how everything was set;
- the alerts files: `alerts.log`, plus, on some rigs, `alerts-devices.log` (the Pico, SpikeGLX and RECORDER) and `alerts-live.log` (live tracking). They list what went wrong while it recorded, as **How it went** does ([5. Stop](#5-stop));
- `logs\`, with what each program wrote as it ran (`campy-acquire.log`, and `post.log` for the steps after the recording), which the person in charge of the rig may ask for if something went wrong.

**To open the folder** on Windows: select its path at the top of the page by dragging the mouse across it, without the words before it, and copy it (Ctrl+C), open File Explorer (the Windows key and E), click the address bar at the top of File Explorer, paste the path (Ctrl+V) and press Enter. On a Linux rig, open the Files app, press Ctrl+L, paste the path and press Enter.

A recording deleted from this computer once its copy was checked (**deleted here**, under [Copies](#copies)) is only in the copy: open the folder in **Copy each recording to** instead, and the recording's folder of the same name in it.

**If something went wrong,** tell the person in charge of the rig the recording's folder, as the page shows it, and the version in the page's top right corner ([1. Open the panel](#1-open-the-panel)). The recording's logs are in that folder, so you don't need to copy any file for them unless they ask.

## For the person who sets up the rig

Make the icon once, in the recording environment (the one with `campy-acquire`; if you installed campy by [Getting started](getting-started.md#2-install-campy), open Miniforge Prompt on Windows and run `conda activate campy`), for the rig's folder of configs:

```
campy-session shortcut <folder of configs>
```

Replace `<folder of configs>`, the `< >` included, with the path of the folder that holds the rig's configs, one `.yaml` file per experiment ([Configs](configs.md) says how to write them), in quotes if the path has spaces.

It is named **campy recording** (`--name` gives another name), and opens one panel for every config in the folder, picked on the page's Experiment list. Before anyone stars a config on the page, the list shows the configs that have a title, `panel: {title: "Live tracking, 3 mice"}`, by that title; so give a title to each config people should record with, and leave it out of old or test configs. A config without a title shows under **Show all configs** by its file name. A title belongs to the file that gives it: a config built on a titled one with `extends:` (a short trial of the daily config, say) doesn't take that title, so it stays off the list until it gets a title of its own or a star. The panel holds the rig's lock (below) when any config in the folder asks for it.

An icon for one config still works: `campy-session shortcut <config>.yaml --name "Record: 3 cameras"` opens the panel with that config alone, with no Experiment list.

- **Windows**: a shortcut on the desktop (OneDrive's desktop too).
- **Linux**: a `.desktop` icon on the desktop, and an entry in the applications menu. GNOME may ask once to **Allow Launching** it.
- **macOS**: a `.command` file on the desktop.

The icon runs `campy-session panel <folder or config>` with that environment's Python, by its full path. So make it again after moving the environment, the folder or the config. Options after the folder or config are `campy-acquire`'s, for every recording the icon starts. For example, `--recTimeInSec 3600` records an hour.

Each config needs everything its recording needs: a `live:` section if it tracks, `post:` for what happens after, and, for tracking, `campy-session register-live` run once in the inference environment, the one with PyTorch and sleap-nn ([Two Python environments](live-tracking.md#two-python-environments); [`campy-session`](live-tracking.md#in-one-command-campy-session)). The view (`campy-live-view`) runs in that registered environment too, or in `view.python`. On a rig shared with tests, add `rig_lock: auto` to the `panel:` section, beside any `title:` (`panel: {title: "Live tracking, 3 mice", rig_lock: auto}`; with no `panel:` section yet, add the line `panel: {rig_lock: auto}`; a second `panel:` line is refused): the panel then holds the rig's lock while it is open, through [`rig.py`](https://github.com/olinesn/rig-lock), a program that lets one test at a time use the computer. A Pico, SpikeGLX and the Windows checks are the `pico:`, `spikeglx:` and `windows:` sections; ChronicRecord's config, [`chronicrecord/chronic_session.yaml`](../chronicrecord/chronic_session.yaml), has each, with a comment on every line. A key campy-session doesn't know is refused, with the list of the keys that section takes. The panel starts `campy-acquire` and `campy-live` apart from its own window, so closing that window, or the terminal on Linux, never ends a recording. Its Stop reaches them through `campy-acquire`'s stop file.
