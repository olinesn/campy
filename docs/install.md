# Installation

How to install campy for recording, with each camera maker's software. New to the command line, or setting up one camera? [Getting started](getting-started.md) goes through the same steps one at a time, with a check after each. Tracking animals live needs a second Python environment, with PyTorch and sleap-nn: [Live tracking](live-tracking.md#two-python-environments) says how, and the [quickstart](quickstart.md) does both in a few minutes.

1. Update graphics drivers
2. Create and activate a new conda environment with Python 3.12. campy needs Python 3.12 or newer, and 3.12 is the version it is set up for: FLIR's PySpin (Spinnaker 4.4) is built for Python 3.12 on Windows, macOS and Ubuntu 24.04. On Ubuntu 22.04, PySpin is built for Python 3.10 only, and on Ubuntu 20.04 for Python 3.8 only, which campy no longer supports, so use Ubuntu 24.04 for FLIR cameras through Spinnaker. On Ubuntu 20.04, campy records FLIR cameras through Aravis instead: [Ubuntu 20.04 with FLIR cameras](#ubuntu-2004-with-flir-cameras).
```
conda create -n campy python=3.12 imageio-ffmpeg ffmpeg=8.1 -c conda-forge
conda activate campy
pip install -U setuptools
```
To encode on an NVIDIA GPU, check this ffmpeg first: see [NVIDIA GPU encoding (NVENC)](encoding.md#nvidia-gpu-encoding-nvenc).

3. Install camera software
- If using Basler cameras, install Pylon software:
  - Install Basler Pylon with Developer options
  - Install pypylon:
  Windows:
  ```
  pip install pypylon
  ```
  Linux:
  ```
  conda install swig
  git clone https://github.com/basler/pypylon.git
  python ./pypylon/setup.py install
  ```
  
- If using FLIR cameras:
  - New to campy, with one FLIR camera on Windows? Follow [A FLIR camera on Windows](getting-started.md#a-flir-camera-on-windows) in Getting started instead, and carry on from there: it has these steps one at a time, and the rest of this page is for setting up a rig.
  - On Ubuntu 20.04, Spinnaker and PySpin don't work with campy: follow [Ubuntu 20.04 with FLIR cameras](#ubuntu-2004-with-flir-cameras) instead of steps 2 to 7.
  - Download and install Spinnaker SDK and SpinView software from Teledyne's website (Teledyne owns FLIR's camera business; the downloads need a free account): https://www.teledynevisionsolutions.com/products/spinnaker-sdk/ ("Download"). FLIR's old download page is gone.
    On Windows, choose the "Application Development" profile: it installs the camera drivers and Visual C++ runtimes PySpin needs. To replace an older Spinnaker on a Windows computer that already records, follow [Updating Spinnaker on a Windows computer](#updating-spinnaker-on-a-windows-computer). For a first install, keep the USB3 camera driver, leave out the GigE parts unless you have GigE cameras, skip any offer to set up network adapters, and restart if it asks. If the installer fails, see [Spinnaker 4.4 on Windows: when the installer fails](#spinnaker-44-on-windows-when-the-installer-fails); on a computer looked after by an IT department, ask them, since security software has blocked this installer ([below](#spinnaker-44-on-windows-when-the-installer-fails)).
  - Manually install binary wheel for PySpin. It is a separate download from the SDK: on Windows a zip (`spinnaker_python-...-win_amd64.zip`; right-click it, Extract All), on Linux a `.tar.gz`, each holding the wheel, a `.whl` file. Install it with the full path to the `.whl` file, with the campy environment active. It must match your Python, by its cpXY tag (cp312 for Python 3.12), and the Spinnaker SDK you installed, by its version: a mismatch fails at `import PySpin`. E.g. for Spinnaker 4.4.0.246 and Python 3.12, install "spinnaker_python-4.4.0.246-cp312-cp312-win_amd64.whl" on Windows, or "spinnaker_python-4.4.0.246-cp312-cp312-linux_x86_64.whl" on Ubuntu 24.04 (x86_64). PySpin for Python 3.12 needs NumPy 2.x, and for Python 3.10 NumPy 1.x (`pip install "numpy<2"`); see the README in the PySpin download. On Windows and macOS, PySpin for Python 3.12 needs Spinnaker 4.4 or newer: 4.4.0.246 added it. On Windows, the PySpin wheel and an older Spinnaker already installed: see [Updating Spinnaker on a Windows computer](#updating-spinnaker-on-a-windows-computer).
  ```
  pip install "<path to the .whl file>"
  ```
  For example, on Windows after Extract All in Downloads: `pip install "%USERPROFILE%\Downloads\spinnaker_python-4.4.0.246-cp312-cp312-win_amd64\spinnaker_python-4.4.0.246-cp312-cp312-win_amd64.whl"`. Check: `python -c "import PySpin"` prints nothing.
  - campy's rigs all run Spinnaker 4.4.0.246, which was still FLIR's newest in November 2026. Before installing a Spinnaker or PySpin file, check that it is the one the rigs run: `python tools/spinnaker_check.py <file or folder>` says OK or MISMATCH for each, or "not listed" for another version or platform (not damaged, but not what the rigs were tested with). campy can't ship these files itself, so get them from Teledyne's site (it needs a free account) or copy them from one of your own computers. See [Spinnaker's files: which ones, and why campy doesn't ship them](#spinnakers-files-which-ones-and-why-campy-doesnt-ship-them).
  - An environment with an older PySpin (e.g. Spinnaker 2.x's, for Python 3.7) kept working on Windows after the computer's Spinnaker was updated: on the Dell Pro Tower Plus, an older campy with PySpin 2.3.0.77 recorded its 8 cameras on Spinnaker 4.4.0.246's camera driver ([Updating Spinnaker on a Windows computer](#updating-spinnaker-on-a-windows-computer)). On Windows, an older Spinnaker (before 3.2) running next to campy turns Spinnaker's search for GigE cameras back on each time it runs ([FLIR cameras](flir.md#an-older-spinnaker-on-the-same-windows-computer-turns-the-search-back-on)). On Linux this wasn't checked: there, upgrade a computer's Spinnaker and its campy environment together.
  - Or skip Spinnaker and PySpin: campy can drive FLIR cameras through the open-source Aravis library instead (`flirBackend: "aravis"`; on Windows each camera then moves to Microsoft's WinUSB driver). See [Aravis instead of Spinnaker](flir.md#aravis-instead-of-spinnaker-flirbackend).
  - On Linux, give the cameras to their users and raise Linux's USB buffer memory, once per computer: `campy-linux-setup`, after step 7 (it asks for your password; [Linux: camera access and USB memory](flir.md#linux-camera-access-and-usb-memory-campy-linux-setup)). Spinnaker's installer makes these settings too; a computer that drives its FLIR cameras with Aravis instead has neither until it runs. Where Spinnaker is installed, it changes nothing for anyone who already has access.
  - On Linux, have `campy-flir-reset` run at startup, so that a camera left plugged in through a restart does not stay at 43 MB/s: see [FLIR cameras at 43 MB/s after a restart](flir.md#flir-cameras-at-43-mbs-after-a-restart).
  - If all of a computer's FLIR cameras are USB3, turn off Spinnaker's search for GigE cameras, which costs about a second each time campy starts: `campy-flir-reset --gige off`, after step 7. See [Faster startup: Spinnaker's search for GigE cameras](flir.md#faster-startup-spinnakers-search-for-gige-cameras).
4. Create a folder to clone campy:
```
cd %USERPROFILE%\Documents
mkdir campy
cd campy
```
5. Clone campy to that folder. `master` is the released campy; `dev`, the repository's default branch, holds work not released yet (see [Development and releases](development.md#development-and-releases)):
```
git clone -b master https://github.com/olinesn/campy.git
```
6. Navigate to the cloned campy folder
```
cd campy
```
7. Finally, install campy and its dependencies (see setup.py):
```
pip install -e .
```
On Linux with FLIR cameras, then run `campy-linux-setup` once (above, in step 3): it asks for your password, says what it did, and `campy-linux-setup --check` says what is missing without changing anything. If it added you to a group, log out and back in.
They include OpenCV (`opencv-python-headless`), which draws the one window that shows the cameras while campy records ([Seeing the cameras](acquire.md#seeing-the-cameras-displayframerate)); the window itself is Qt's (PyQt5). An environment set up before campy 2.5.2 doesn't have it yet: after updating campy, run `pip install opencv-python-headless`, or `pip install -e .` again. An environment that already has `opencv-python` (with OpenCV's own windows) works as it is: both are the same `cv2`, so don't add the headless one beside it.
8. On Windows, keep Windows Search out of the conda environments and the recording folder. It indexes the user folder, where conda keeps its environments, and installing or updating one keeps its indexer busy for hours, during recordings too ([Troubleshooting](troubleshooting.md#timing-tests)). In a PowerShell window opened with "Run as administrator" (it opens in another folder, so its first line goes to the campy folder of step 6; after [Getting started](getting-started.md) or the [Quickstart](quickstart.md), that is `cd $env:USERPROFILE\campy` instead):
```
cd $env:USERPROFILE\Documents\campy\campy
powershell -NoProfile -ExecutionPolicy Bypass -File tools\windows\exclude_from_search_index.ps1 -AlsoSoftware
```
It excludes `C:\campy_data`, `C:\data` and `D:\data` (where ChronicRecord sessions on the Dell Pro Max Slim FCS1250 put each session's folder: `D:\data` since 10 November 2026, `C:\data` before) and your `miniconda3`, `anaconda3`, `venvs` and `sleap-bench` folders, where they exist, and changes nothing else; `-Undo` takes the exclusions back. If you record somewhere else, name that folder instead: `-Folder D:\videos`. Do it while nothing is recording: Windows then spends several minutes removing those folders from its index.
9. On Windows, turn off USB selective suspend, so that Windows never power-manages a camera or a trigger board it thinks is idle. In the same administrator PowerShell window:
```
powershell -NoProfile -ExecutionPolicy Bypass -File tools\windows\disable_usb_selective_suspend.ps1
```
It sets "USB selective suspend" to Disabled in the active power plan (plugged in and on battery; the same as Control Panel > Power Options > Change advanced power settings > USB settings) and changes nothing else. `-Undo` puts the old values back. It applies to the active plan only: if you switch power plans later, run it again.
10. On Windows, pause Windows Update before recording, so that it can't restart the PC in the middle of a session (unpaused, Windows installs updates and restarts by itself outside its active hours; a restart ends every recording). From PowerShell:
```
powershell -NoProfile -ExecutionPolicy Bypass -File tools\windows\pause_windows_update.ps1 -Days 14
```
It asks for administrator rights itself, does what Settings > Windows Update > Pause updates does (1 to 35 days), prints the date it's paused until, and warns if a restart is already pending (restart first, while nothing records). When the pause ends, Windows installs the waiting updates and usually restarts before it allows another pause: let it, between recordings, then pause again. Settings > Windows Update > Resume updates undoes it.
11. On a Dell PC used for live tracking, check whether Dell's agent pauses it (every 15 minutes on the Precision 7875; on the Pro Tower Plus, mostly in the first quarter-hour after the agent starts):
```
powershell -NoProfile -ExecutionPolicy Bypass -File tools\windows\check_firmware_pauses.ps1
```
In a PowerShell window opened with "Run as administrator" (it reads Windows' WMI log). It changes nothing: it lists when Dell's BIOS interface was last used and whether the DellTechHub service runs. With `-Probe 1200` (under the rig lock, `rig.py`, on a shared rig) it also spins two CPUs for 20 minutes and logs every pause of the whole computer. Each pause slows the sets running at that moment ([Hardware guide](hardware-guide.html), "On a Dell PC, Dell's TechHub agent slows live tracking every 15 minutes").
If it does, and nothing else on the PC needs Dell Optimizer, turn the agent off, in PowerShell run as administrator, while nothing records:
```
Set-Service DellTechHub -StartupType Disabled
Stop-Service DellTechHub -Force
Get-Process Dell.TechHub*, DellOptimizer*, Dell.Update.SubAgent, Dell.CoreServices.Client -ErrorAction SilentlyContinue | Stop-Process -Force
```
The last line ends the programs the service started, which otherwise keep reading until the PC restarts. Dell Optimizer and the updates and diagnostics that come through it stop too; SupportAssist and Dell's other services keep running. `Set-Service DellTechHub -StartupType Automatic; Start-Service DellTechHub` undoes it. It is off on the Precision 7875, the Pro Max Slim FCS1250 and the Pro Tower Plus QBT1250 since 7 November 2026.
A Dell SupportAssist update can turn it back on (it did on the Pro Max Slim on 8 November). To keep it off, copy `tools\windows\keep_dell_techhub_disabled.ps1` to `C:\campy_data\launchers` and, in PowerShell run as administrator:
```
powershell -NoProfile -ExecutionPolicy Bypass -File C:\campy_data\launchers\keep_dell_techhub_disabled.ps1 -Install
```
That turns the agent off now if it is on, and adds the scheduled task "campy keep DellTechHub disabled", which does it again every day at 7 PM, when the PC starts, and whenever a service's start type changes. Each time it finds the agent on, it adds a line to `C:\campy_data\dell_techhub_disabled.txt`. To turn the agent on for a test without the task undoing it, put a time such as `2026-11-09T21:30:00` in `C:\campy_data\dell_techhub_hold_until.txt`; the task leaves it alone until then; an empty file, or one without a time, holds nothing. It ends only the programs DellTechHub started after it started, and those named `Dell.TechHub*`: a program whose parent ended long ago, and whose parent's process number DellTechHub now has (Windows uses the numbers again), isn't taken for one of its own. `-Uninstall` removes the task. The task is installed on the three Dell PCs since 9 November 2026. The version of 10 November 2026 (an empty hold file no longer stops the task, and the process-number check) has to be copied to each of them and installed again with `-Install`.

12. Once your config is written, check this computer's encoder with it. To record in full range (`colorRange: "full"`), this is required:
```
campy-encode-check --config <your config>.yaml
```
For each encoder the config's cameras use, it records a short test ramp of every gray level 0-255 (and colour patches for a colour camera) with campy's own command, in full and in limited range, and reads it back: OK when every level comes back, with neutral gray and the colour tags campy writes. It takes under a minute and saves its results beside the encoder capacity table (`~/.campy/encodecheck.json`). From then on, the launch check WARNs a camera set to full range whose encoder and ffmpeg this computer hasn't checked, and FAILs one whose check failed. Run it again after updating ffmpeg or a graphics driver: each result is kept with the ffmpeg and driver it was made with, so the launch check WARNs until you do. campy's default, limited range (16-235), needs no check. Full range (0-255) keeps every gray level of the camera and saves ffmpeg CPU, but some encoders, ffmpeg versions and readers get it wrong, and a video whose levels came out wrong can't be put right afterwards ([Full-range video](encoding.md#full-range-video-colorrange)).

## Updating campy

A new version of campy is installed **next to** the one you have, each in a folder of its own. You choose which one is used, and if you don't like the new one, you go back to the old one with one click. campy never installs or switches anything by itself: only when you press the button or type the command below.

**How you hear of a new version.** On campy newer than 2.14.0, the [panel](recording-a-session.md) says `campy 2.16.0 is out` (with the new version's number) near the top of its page, while nothing records. **What changed** opens the release's page and **How this works** this one. **Skip this version** says nothing more until the next version (so does going back from a version: it stays in the list described [below](#going-back-and-switching-between-versions)).

![The line on the panel's page: campy 2.16.0 is out, this computer has 2.15.0, with What changed, How this works, Install 2.16.0 next to 2.15.0, and Skip this version](images/panel-newer-release.png)

You can also ask at any time, in a terminal with campy's environment active (campy 2.14.0 and older don't have this command yet: if it is `not recognized`, or `command not found`, though the prompt starts with `(campy)`, yours is one of those: update it [by hand](#updating-by-hand), this once):
```
campy-update --check
```
After a check has found a newer version, `campy-acquire` also says so in one line, once a recording has ended well.

**Before you use a new version,** read what changed, on the [releases page](https://github.com/olinesn/campy/releases), for every release newer than yours (the panel's top right corner says which you have), including what a release asks you to do after installing it. Switch between experiments, not during one.

### With the panel's button

Open the panel (the **campy recording** icon, or, in a terminal with campy's environment active, in the folder that holds your config (after [Getting started](getting-started.md), `cd campy`): `campy-session panel my_camera.yaml`), and press **Install 2.16.0 next to 2.15.0**. campy downloads the new version into a folder of its own and tries it. The version you have stays in use. Then it asks whether to use the new one:

![The panel's page once a new version is installed: Use campy 2.16.0 now?, that 2.15.0 stays, the settings whose default is different, the environments that will run it, and the buttons Use 2.16.0 now and Not now](images/panel-update-ready.png)

(An example: the setting and the package in this picture are made up.)

- **Settings whose default is different:** these change your recordings when your config doesn't set them. To keep the old behaviour, set the old value in your config.
- **What will run it:** every Python environment on this computer that runs the version in use now, the one for live tracking too.
- **Good to know,** when there is something: an environment it can't change, with the command to type, for example.

Press **Use 2.16.0 now**, or **Not now** to keep the old version in use. The new one then stays installed for later: the page says `campy 2.16.0 is on this computer, not in use yet`, with a button **Use 2.16.0…**.

**The installer.** When you press **Use 2.16.0 now**, the panel closes, and campy's installer takes its place in the same browser tab, usually for a minute or two. It shows each step, a bar with how far it is, and about how long is left:

![The installer's page: Switching to campy 2.16.0, a progress bar at 31%, about 45 s left, the four steps, and the button Stop, and stay with 2.15.0](images/campy-installer.png)

Then the panel opens again there by itself. No recording can start meanwhile. Your configs, profiles, calibrations and models stay as they are. **Stop, and stay with 2.15.0** ends it. That can take a minute: the step that is running is finished first (it says `Stopping`), then 2.15.0 is put back everywhere (`Going back to campy 2.15.0`), then the panel opens and says that 2.16.0 is not in use. At the very end, once 2.16.0 has been checked, it says that it can't be stopped any more: go back from it instead. Press **OK** there. You can close the page: the installer goes on, and the panel's icon shows it again. On Windows, a second black window opens for this: leave it open, since the panel runs in it afterwards.

### Going back, and switching between versions

**Right after switching to a newer version,** and until you press **OK** there, the panel's page has a button for it: **Go back to 2.15.0**. With more than two versions on the computer, the button says **Go back to**, with a list beside it: pick the version (the one you used before is chosen already), then press the button.

**At any later time,** click the version number at the top right of the panel's page. It lists every version on this computer, says which is in use, and has a **Use** button for each of the others:

![The list behind the version number: 2.16.0 in use, 2.15.0 with the button Use 2.15.0, and each one's folder](images/panel-versions.png)

Either way, campy tries that version first, then says what will be different, and asks: press **Use 2.15.0 now**. Neither needs the internet.

**In a terminal,** with the panel closed, from the folder that holds your configs:
```
cd campy
conda activate campy
campy-update --versions
campy-update --use 2.15.0
```
The third line lists the versions. The last switches to one: type `y` when it asks, and wait for `Done: campy 2.15.0 is in use.` (`campy-update --back` switches to the one that was in use before.)

**An environment that stays behind.** An environment that already runs another version than the one in use is left as it is, and named. Live tracking's can get there without anybody meaning it: when it is made, or made again, after a switch, from the first `campy` folder. The panel then says `Live tracking runs campy 2.15.0 ..., and recording campy 2.16.0 ...`, with the line to type. Whenever a guide says `<campy folder>`, use the folder of the version in use: `campy-update --versions` prints it, and so does the list behind the version number. `campy-acquire` and `campy-live` also say so in one line as they start, in an environment that a switch didn't find. When a switch was cut off, and one of its environments isn't there as it is finished (on a disk that isn't connected, for example), that one is named too, with the line to type once it is back.

**What the versions share.** All of them run in the same Python environments, because camera software such as PySpin is installed there by hand. So a new version may add a package that is missing, which then stays, but never replaces one you have. If it needs that, it says so, and gives the command for doing it yourself.

**Where they are.** Next to the `campy` folder that `git clone` made, in `campy-versions`: `campy-versions/2.16.0`, for example, 15 to 60 MB each. A version that isn't in use can be deleted there. Look in it first for configs or recordings of your own, and move them out. Never delete the first folder, `campy`: your configs, and even campy's Python environment, may be in it.

### With one command

Without the panel, or with the panel closed, in a terminal: go to the folder that holds your configs (after [Getting started](getting-started.md), `cd campy`), so that the new version is tried with them too, then:
```
conda activate campy
campy-update
```
It installs the newest release next to yours, says the same as the page does, then asks `Use campy 2.16.0 now? [y/N]`: type `y` and press Enter (Enter alone keeps the version in use). Wait for `Done: campy 2.16.0 is in use.`

### If it fails, or is cut off

**If a step fails, or the installer's work crashes,** it goes back to the version you had by itself, checks that it works as before, and opens the panel, which says what went wrong and where the log is. If something worked before the switch and doesn't now, it says what.

**If it can't do that either,** the installer stays open and asks: **Go back to 2.15.0** or **Finish switching to 2.16.0**. Both versions are still complete on the computer; what may be missing is the link between them and Python. Don't record before you have chosen one and it says that it is in use. **If you aren't sure, choose Go back to 2.15.0:** you recorded with it before, and you can switch to the new one again at any time.

**If the computer goes off in the middle,** by a power cut for example, or its black window is closed, there is an icon on the desktop: **Finish installing campy**. Double-click it. The installer opens in the browser and asks the same question. When it says `campy 2.15.0 is in use` and `Everything is in order again`, press **Open the panel** (or close it, and open the panel with its own icon). The icon goes away by itself. (If the panel opens, its page says that switching `didn't finish`, and **Go back to 2.15.0**, then **Use 2.15.0 now**, does the same.)

**Without a desktop,** or when the icon doesn't help: close the panel, open a terminal (on Windows, Miniforge Prompt), type `conda activate campy`, then this line. At `Go on? [y/N]` type `y`, and wait for `Done: campy 2.15.0 is in use.` On Windows:
```
python "%USERPROFILE%\.campy\updates\back\updater.py" --back
```
On a Mac or Linux:
```
python ~/.campy/updates/back/updater.py --back
```
(It is a copy of the installer that is kept for this, and works when campy itself doesn't start.) Then try the new version again if you like.

### When it says it can't

It changes nothing, and says why:

- **A program of campy's is running,** a recording, a step after one, a copy, or (for the command) the panel: let it finish, or close it, and try again.
- **A file that came with campy was changed,** often an example config: a new version wouldn't have your change. Keep your version under a new name, then put the original back: [Files of campy's that you changed](#files-of-campys-that-you-changed), below. Then, on the page, press **OK**, and try again.
- **The new version doesn't work on this computer,** can't be installed in one of its environments, needs a newer Python, or no longer takes one of your configs. Stay with the version you have, and don't update by hand: campy would stop working. If it names a config of yours, change the line it names, then try again. Otherwise please [say so](https://github.com/olinesn/campy/issues), with the message.
- **The version you have couldn't be installed again** with today's setuptools, a tool that pip uses for it, nor with an older one that is here: there would be no way back to it. It says what to type if you want to use the new one all the same.
- **It needs another version of a package that you have,** or one whose files would replace or hide one that you have. The new version is installed, and it says what to type if you want to use it all the same; campy can't put the old package back afterwards.
- **GitHub can't be reached.** Try again later.
- **campy's folder didn't come from `https://github.com/olinesn/campy`,** isn't a git clone, has changes of its own that were committed, or can't be written to by you: ask whoever installed it.

It works from any copy of campy that is simply older than the release, whatever branch it is on.

### Updating by hand

You need this once, on campy 2.14.0 or older, which has no **Install** button; and on a newer one, if the button itself doesn't work: each version is installed by the button of the one you have, so a fault in that one can't be mended with it. It replaces the version you have, in the same folder. (If you have used the button before, the version in use is in a folder of its own: do all this in the first folder, `campy`, and it is the one in use afterwards. `campy-update --versions` says so.)

**First, write down which version you have,** in case you want to go back to it. Close the panel, with nothing recording, open a new terminal (on Windows, Miniforge Prompt), and type:
```
conda activate campy
pip show campy
```
It is the number after `Version:` (here 2.14.0).

**To update,** in the same terminal, go into your `campy` folder, the one `git clone` made:

- if you followed [Getting started](getting-started.md) or the [Quickstart](quickstart.md): `cd campy`
- if you followed step 4 at the top of this page: `cd %USERPROFILE%\Documents\campy\campy`

Then type these, one line at a time:
```
conda activate campy
git pull
pip install -e .
```
`git pull` downloads the new version. `pip install -e .` installs any package it newly needs, and its last line says `Successfully installed campy-2.16.0` (with the new number). If you also have an environment for [live tracking](live-tracking.md#two-python-environments), it runs campy from the same folder, so update it too, in the same terminal (`campy-live` is the name the Quickstart gives it; its last line says the same):
```
conda activate campy-live
pip install --no-deps -e .
```

**Check:** go back to campy's environment and ask again. `campy-update --check` prints `campy 2.16.0 is the newest release.` (with the number you updated to):
```
conda activate campy
campy-update --check
```
Then, for each config you record with (here Getting started's, `my_camera.yaml`), see that the new version takes it, and make a short test recording (stop it with Ctrl+C after a few seconds, and wait until campy has closed the videos):
```
campy-config check my_camera.yaml
campy-acquire my_camera.yaml
```
With an environment for live tracking, make a short recording with it switched on too. If its log names a missing module (`No module named ...`), install that one there: `conda activate campy-live`, then `pip install` and the name.

**If `git pull` stops** with `Your local changes to the following files would be overwritten by merge`, nothing was changed: do what [Files of campy's that you changed](#files-of-campys-that-you-changed) says, run `git pull` again, and go on from there.

**If the version in the panel's top right corner says `dev`, or `git pull` says `You are not currently on a branch`,** this copy of campy follows its development, or was set to one version, not to the released `master`. If someone else set it up, ask them. To move it to the release and no further, type these two lines in place of `git pull`, with the new version's number, then go on with `pip install -e .`:
```
git fetch --tags origin
git merge --ff-only v2.16.0
```
(On `dev`, `git pull` would install work that isn't released yet. If the second line stops with `Not possible to fast-forward`, the copy has changes of its own: ask whoever made them.)

**To go back after an update by hand,** because `pip install -e .` failed, a config isn't taken any more, or you simply don't like the new version, today or later: the version you had is the one you wrote down (here 2.14.0). It isn't in the panel's list of versions, since an update by hand replaces it. In the same folder:
```
conda activate campy
git checkout v2.14.0
pip install -e .
```
and, if you have it, in the environment for live tracking, `pip install --no-deps -e .` again. To update later, type `git checkout master` before `git pull`.

### Files of campy's that you changed

A new version has campy's own files, such as the example configs, as they were released, without your edits, so campy asks you to keep an edited one under a name of your own first. For each file it names, keep your version under a new name, then put the original back. Open a terminal (on Windows, Miniforge Prompt) and go to the folder that the message names (`cd /d`, a space and the folder on Windows; `cd` elsewhere). Save your copy where your other configs are, not in there. For `configs/campy_config_1cam_flir.yaml`, say, on Windows (type `\` where the message has `/`):
```
copy configs\campy_config_1cam_flir.yaml %USERPROFILE%\campy\my_flir.yaml
git checkout -- configs\campy_config_1cam_flir.yaml
```
(On a Mac or Linux, `cp` instead of `copy`, and `/` as printed.) Then try again, and record with your copy from now on, `my_flir.yaml` here: the original has the example's settings again. If a config names a file you did this to, change it to your copy's name there: with a Basler camera, `cameraSettings:` names a `.pfs` file. If a desktop icon opens one, make the icon again for your copy ([For the person who sets up the rig](recording-a-session.md#for-the-person-who-sets-up-the-rig)).

### What the panel's check sends

Once a day, while it is open and not recording, the panel asks `https://github.com/olinesn/campy/releases/latest` for the newest version's number. It sends nothing about you, the computer or your recordings, not even which campy you have; as with any web page, GitHub sees the network address the request comes from. Without internet it says nothing, and recording doesn't wait for it. To switch it and the notices off, on this computer for your user account:
```
campy-update --alerts off
```
(`campy-update --alerts on` switches them back, for a skipped version too.) To switch them off for everyone who uses the computer, its administrator sets a Windows (or Linux) environment variable: on Windows, `setx CAMPY_UPDATE_CHECK off /M` in a terminal opened with "Run as administrator"; on Linux, the line `CAMPY_UPDATE_CHECK=off` in `/etc/environment`. Both count from the next sign-in.

## Ubuntu 20.04 with FLIR cameras
campy records FLIR cameras on Ubuntu 20.04, but only through the open-source Aravis library (`flirBackend: "aravis"`, [FLIR cameras](flir.md#aravis-instead-of-spinnaker-flirbackend)), not through Spinnaker and PySpin, and Aravis has to be built from its source code first. Updating the computer to Ubuntu 24.04 is the simpler way, if that's possible (Ubuntu updates one release at a time, so 20.04 goes to 22.04 first): there, the steps above work as written, with Spinnaker or with Ubuntu's own Aravis, and it's what campy's rigs run. On Ubuntu 20.04, the steps below take the place of steps 2 to 7 above.

**Why not Spinnaker.** campy needs Python 3.12 or newer. FLIR builds PySpin for Ubuntu 20.04 for Python 3.8 only (and for Ubuntu 22.04 for Python 3.10 only), and its Ubuntu 24.04 build doesn't run on 20.04: Spinnaker 4.4.0.246's `libSpinnaker.so` needs glibc 2.38 and `GLIBCXX_3.4.32`, and Ubuntu 20.04 has glibc 2.31 and `GLIBCXX_3.4.28`. campy has needed Python 3.9 or newer since October 2026, and 3.12 since November 2026.

**Why Aravis has to be built.** campy's Aravis library needs Aravis 0.8, and Ubuntu 20.04's own package is the older 0.6 (`gir1.2-aravis-0.6`). Aravis 0.8.36 builds on Ubuntu 20.04 from its source, as below.

**Everything else works as it is.** Ubuntu 20.04 ships Python 3.8, but conda (Miniforge) installs Python 3.12 beside it, and every package campy installs comes ready-built for it (each needs glibc 2.28 at most). conda-forge's ffmpeg 8.1 runs there too, with NVENC, VA-API and Quick Sync encoders. Don't use Ubuntu 20.04's own ffmpeg (`sudo apt install ffmpeg` gives 4.2.7): it is too old for NVENC on current NVIDIA drivers ([NVIDIA GPU encoding](encoding.md#nvidia-gpu-encoding-nvenc)). To encode on an NVIDIA GPU, the driver must be 570 or newer for ffmpeg 8.1's NVENC, and 570 is the newest Ubuntu 20.04 offers (`nvidia-driver-570`, in December 2026). So keep to the conda environment below: campy installed by pip alone records with the ffmpeg inside the `imageio-ffmpeg` package (9.0.2 in December 2026), whose NVENC needs driver 610 or newer. Encoding on the processor (`gpuID: -1`) needs none of this.

The steps, in a terminal:

1. Install curl, git and the tools that build Aravis (it asks for your password; nothing shows as you type it):
```
sudo apt install curl git build-essential pkg-config ninja-build libglib2.0-dev libxml2-dev libusb-1.0-0-dev zlib1g-dev gobject-introspection libgirepository1.0-dev libcairo2-dev gettext
```
   Then install Miniforge, which gives you `conda`: only its "Mac and Linux" part in [Getting started](getting-started.md#miniforge), not the rest of that section, whose campy steps step 2 here replaces. Close the terminal and open a new one, as it says.
2. Make campy's environment and install campy (the commands of steps 2 and 4–7 above, together):
```
conda create -n campy python=3.12 imageio-ffmpeg ffmpeg=8.1 -c conda-forge
conda activate campy
git clone -b master https://github.com/olinesn/campy.git
cd campy
pip install -e .
cd ..
```
3. Build and install Aravis 0.8.36, with campy's environment active (it brings a newer `meson` than Ubuntu 20.04's, which is too old for Aravis):
```
pip install meson
curl -fsSL https://github.com/AravisProject/aravis/releases/download/0.8.36/aravis-0.8.36.tar.xz | tar -xJ
cd aravis-0.8.36
meson setup build --prefix=/usr -Dviewer=disabled -Dgst-plugin=disabled -Dusb=enabled -Dintrospection=enabled -Dtests=false -Ddocumentation=disabled -Dpacket-socket=disabled
ninja -C build
sudo ninja -C build install
sudo ldconfig
cd ..
```
   `--prefix=/usr` puts it where Python finds it with no further setting. Ubuntu 20.04 has no Aravis 0.8 package for it to clash with.
4. Install Aravis's Python bindings into campy's environment. PyGObject 3.51 and newer need a newer GLib than Ubuntu 20.04's (2.64), so ask for an older one:
```
pip install "PyGObject<3.51"
```
5. Plug in the cameras, then run `campy-linux-setup` once, with campy's environment active ([Linux: camera access and USB memory](flir.md#linux-camera-access-and-usb-memory-campy-linux-setup)). Without Spinnaker's installer nothing else lets you open the cameras or raises Linux's USB buffer memory, and with more than one camera Aravis then loses nearly every frame. If it says it added you to a group, log out and back in, then open a terminal and type `conda activate campy` again.
6. Check that Aravis sees the cameras: this prints one entry per camera, with its serial number at the end. `[]` means none: check the cables, and that step 5 ran.
```
python -c "from aravis_cameras import library; arv = library.aravis(); arv.update_device_list(); print([arv.get_device_id(i) for i in range(arv.get_n_devices())])"
```
7. Go into the campy folder (`cd campy`) and make a config as in [Getting started](getting-started.md#make-a-config-file), from `configs/campy_config_1cam_flir.yaml`. Add the line `flirBackend: "aravis"` (anywhere in the file). For five BFS-U3-16S2M cameras, also set `numCams: 5`, `frameWidth: 1440` and `frameHeight: 1080`, and set `frameRate` to what the computer's USB carries (the example's 80 is for another camera; 30 fits five cameras on one USB controller: see the paragraph below). Nothing else is needed for the cameras' names: campy notes which camera each name went to and keeps it so ([Names that follow the cameras' serial numbers](configs.md#names-that-follow-the-cameras-serial-numbers)). Then go on with [Look through the camera](getting-started.md#look-through-the-camera) and [Record](getting-started.md#record). `campy-aim` shows all five cameras; Tab or 1–9 picks the one its focus and gain keys act on ([Aiming and focusing](aim.md)). The example config encodes on the processor (`gpuID: -1`): whether it keeps up with five cameras depends on the computer, which `campy-encode-sweep` measures ([Scaling the number of cameras](encoding.md#scaling-the-number-of-cameras)).

Optional, as in step 3 above: have `campy-flir-reset` run at startup, which works through Aravis too ([FLIR cameras at 43 MB/s after a restart](flir.md#flir-cameras-at-43-mbs-after-a-restart)). Leave out `campy-flir-reset --gige off`, which is for Spinnaker only.

**What was tested** (21 December 2026): Ubuntu 20.04.6's own files in a container on a GMKtec EVO-X2, with its three FLIR Blackfly S BFS-U3-13Y3M passed in, campy 2.13.0. Steps 1–4 and 6 as written (as root, so not step 5), then a 30 s `campy-acquire` recording of all three cameras at 60 fps (1280 × 1024, H.264 on the CPU, conda's ffmpeg 8.1.2): every camera saved all 1,800 frames. Twice more with Python 3.12 from uv in place of conda: the same 1,800 frames each. campy's Aravis tests, against Aravis's fake camera, passed (33). campy's test suite passed there too (its tests that need PyTorch, Windows or other hardware were skipped), except four tests of a tool for campy's own docs, which need git 2.28 (Ubuntu 20.04 has 2.25). Not tested: Ubuntu 20.04's own kernel (the container ran on the EVO-X2's newer one), `campy-linux-setup` on Ubuntu 20.04, GPU encoding, live tracking and the panel's desktop icon there, and the BFS-U3-16S2M.

**Five 1440 × 1080 cameras on USB.** A BFS-U3-16S2M (1440 × 1080, mono) sends 47 MB/s at 30 fps, 93 MB/s at 60 fps and 156 MB/s at 100 fps. campy's launch check allows 300 MB/s on each 5 Gb/s USB controller ([Hardware](hardware.md)), so five such cameras fit on one controller at 30 fps (233 MB/s), need two at 60 fps (3 and 2), three at 80 fps (124 MB/s each: 2, 2 and 1) and one each at 100 fps. A computer's USB ports often share one controller; a PCIe USB card with one controller per port adds more ([USB](hardware.md#usb)). `lsusb -t` lists each bus, with the cameras under it: cameras under the same `Bus` share one. campy's launch check does the sum for you before each recording, and says which bus is over.

## Spinnaker's files: which ones, and why campy doesn't ship them
Every rig runs Spinnaker 4.4.0.246 and its PySpin for Python 3.12. On 13 November 2026 FLIR's release notes still listed 4.4.0.246 as the newest version. Its PySpin wheels are built for Python 3.12 on Windows x64, macOS and Ubuntu 24.04 (x86-64 and Arm64), and for Python 3.10 on Ubuntu 22.04. None is built for Python 3.13. The PyPI package `spinnaker-python` holds only an old 2.4.0.144 wheel for Python 3.8 on Windows, so don't install PySpin from PyPI.

These are the files the rigs were installed from. The SHA-256s were worked out from the rigs' own copies on 13 November 2026, and the Arm64 package gave the same SHA-256 on two computers:

| File | Size | For |
|---|---:|---|
| `SpinnakerSDK_FULL_4.4.0.246_x64.exe` | 269 MB | Windows: the SDK, SpinView and the camera drivers |
| `spinnaker_python-4.4.0.246-cp312-cp312-win_amd64.zip` | 360 MB | Windows: PySpin; the zip holds the wheel (70 MB), its README and licences |
| `spinnaker-4.4.0.246-noble-amd64-pkg.tar.gz` | 51 MB | Ubuntu 24.04 x86-64 (GMKtec EVO-X2) |
| `spinnaker_python-4.4.0.246-cp312-cp312-linux_x86_64.tar.gz` | 52 MB | its PySpin; holds the wheel (12 MB) |
| `spinnaker-4.4.0.246-noble-arm64-pkg.tar.gz` | 46 MB | Ubuntu 24.04 Arm64 ([Jetson AGX Orin](jetson.md#6-flir-spinnaker)) |
| `spinnaker_python-4.4.0.246-cp312-cp312-linux_aarch64.tar.gz` | 51 MB | its PySpin; holds the wheel (11 MB) |

`tools/spinnaker_check.py` holds these SHA-256s and the wheels' own. It needs only Python's standard library, so any Python 3.9 or newer can run it before campy or PySpin is installed. Give it files, or a folder such as Downloads, and it checks every file there whose name starts with "spinnaker":
```
python tools/spinnaker_check.py %USERPROFILE%\Downloads     # Windows (Miniforge Prompt)
python tools/spinnaker_check.py ~/Downloads                 # Mac, Linux
python tools/spinnaker_check.py --list        # the pinned files and their SHA-256s
```
Each file is OK, MISMATCH (a damaged or changed file: don't install it) or "not listed" (another version or platform). It matches each file by its name, so a renamed file comes out "not listed". It exits 1 on any MISMATCH. Otherwise it exits 0 if at least one listed file was OK, and 2 if none was. When the rigs move to a new Spinnaker, the same pull request adds its files to the script and to this table.

**Why campy doesn't host them.** FLIR's licence for Spinnaker, the "FLIR Spinnaker SDK License Agreement" in each download (also `licenses/FLIR_license.txt` in the PySpin zip), covers the SDK, SpinView and PySpin alike. Under it, the SDK may be used only with FLIR cameras you own. Its copies must be limited to "a reasonable number of backup copies for your own use only", kept "in your possession and control", and it must not be provided or disclosed to any third party. The one right to pass files on (section 4) is for equipment makers: only the libraries, drivers and programs their own product needs, and only if they stop anyone else from passing them on. Putting the installer or the wheel in this public repository, or in its Releases, would give them to anyone, so campy keeps only their names, versions and SHA-256s. Each computer gets the files from Teledyne's site, which needs a free account, or from a copy already on one of your own computers.

## Updating Spinnaker on a Windows computer
How to replace an older Spinnaker SDK (and its SpinView) with a newer one on a Windows computer that already records, as done on the Dell Pro Tower Plus on 7 November 2026 (Spinnaker 4.2.0.88 to 4.4.0.246, 8 FLIR Blackfly S on USB3). Do it at the computer or over Remote Desktop, while nothing records.

On Windows the PySpin wheel brings its own copy of Spinnaker's libraries and uses only the installed SDK's camera driver: on the Dell Pro Tower Plus, PySpin 4.4.0.246 recorded with Spinnaker 4.2.0.88 still installed. Replacing an older installed Spinnaker (e.g. 4.2) with 4.4 as well keeps SpinView on campy's version.

1. **Before you start.** Keep the old version's installer, so you can go back. Note every campy environment that records on this computer, old ones included: each gets a test recording at the end.
2. **Run the new installer** (`SpinnakerSDK_FULL_4.4.0.246_x64.exe`). It first uninstalls the Spinnaker that is there, then asks for a restart: choose Restart Now. From here until the new version is in, the computer has no FLIR camera driver, so no campy, old or new, can record.
3. **After the restart, run the same installer again.** Choose the "Application Development" profile (Camera Evaluation installs only SpinView and its documentation). Keep the USB3 camera driver. The GigE parts are needed only for GigE cameras. Skip any offer to set up network adapters.
4. **If it stops partway**, with Teledyne Common Components installed and nothing else (no SpinView), don't run it again: install the packages it saved instead ([next section](#spinnaker-44-on-windows-when-the-installer-fails)). On the Pro Tower Plus this happened because the computer's endpoint security software blocked the installer.
5. **Check the cameras**, in PowerShell:
```powershell
Get-PnpDevice -PresentOnly | Where-Object InstanceId -match 'VID_1E10' | Format-Table Status, Class, FriendlyName, InstanceId
```
   Every camera should be `OK`, as a "USB3 Vision Camera" of class `PGRDevices`. The end of a camera's `InstanceId` is its serial number in hexadecimal (`0119E971` is camera 18475377), so a missing camera can be named: unplug it and plug it back in.
6. **Turn Spinnaker's search for GigE cameras off again**, if every FLIR camera is USB3. Uninstalling a Spinnaker deletes the files that keep the setting, so the search is back on, Spinnaker's default. With its full path, campy's copy runs from any prompt, also one where another environment is active:
```
C:\Users\<user>\miniconda3\envs\<campy environment>\Scripts\campy-flir-reset.exe --gige off
```
7. **Open SpinView** once: it should list every camera.
8. **Make a short test recording with each campy environment** that records on this computer, and check every camera's frame count.

What it gave on the Pro Tower Plus:
- The installer uninstalled 4.2.0.88 and asked for a restart. After it, the 4.4.0.246 installer was blocked. So the computer had no Spinnaker and no camera driver, and 7 of its 8 cameras showed as "USB3 Vision Device" with an error, the 8th not at all.
- The packages it had saved installed with the [next section](#spinnaker-44-on-windows-when-the-installer-fails)'s steps, each with exit code 0: VC runtime, GenTL, Binaries (SpinView 4.4.0.246), GenICam, and the USB3 drivers. `pnputil` then installed the camera driver (2.8.3.16) on all 8 cameras, the missing one included, and all 8 were `OK`. Installed this way, Spinnaker is in `C:\Program Files\Spinnaker` and its GenTL producer path (`GENICAM_GENTL64_PATH`) is `C:\Spinnaker\cti64\vs2015`, as on the Dell Pro Max Slim FCS1250.
- `campy-flir-reset --gige off` turned the search off, and SpinView 4.4.0.246 listed all 8 cameras.
- An older campy environment (`campy_v03`: Python 3.7, PySpin 2.3.0.77) recorded all 8 cameras for 25 s at 60 fps on the new driver, 1,504 or 1,505 frames each, and closed normally. It also turned the search back on ([FLIR cameras](flir.md#an-older-spinnaker-on-the-same-windows-computer-turns-the-search-back-on)).
- campy itself (campy 2.5.1, PySpin 4.4.0.246), started from its panel, then recorded all 8 cameras for 21 minutes at 60 fps on the new driver (AV1 with Intel Quick Sync, triggered by the Arduino). Every camera had 78,138 frames, none dropped by campy or missed by the camera, and every camera started on the trigger's first pulse (`campy-align`). It had recorded the same 8 cameras on 4.2.0.88's driver since 28 October.

## Spinnaker 4.4 on Windows: when the installer fails
On a computer looked after by an IT department, ask them first: the steps below need an administrator, and on the second PC below security software was the cause. On two Windows 11 PCs (October and November 2026), Spinnaker 4.4.0.246's installer failed the same way every time. Teledyne Common Components installed, then the installer's administrator process went away and nothing else installed: no SpinView, and PySpin found 0 cameras, although Settings ▸ Apps listed "Teledyne Spinnaker SDK 4.4.0.246". Its log in `%TEMP%` (`Teledyne_Spinnaker_SDK_4.4.0.246_(x64)_*.log`) shows `Applied execute package: TeledyneCommonComponentsSetup.exe, result: 0x0`, then `Error 0x800700e8: Failed to write message type to pipe` as it starts its next package, `GigeVisionInterface.exe`. On the first PC no crash or Microsoft Defender event explained it. On the second, the Dell Pro Tower Plus, the computer's endpoint security software showed an alert at that moment: it had blocked the Spinnaker installer as a "behavioral threat". So security software stopped the administrator process there, not a fault in the installer, and running the installer again is blocked the same way unless whoever manages that software allows it. By then the installer has saved its packages under `C:\ProgramData\Package Cache`, so they can be installed directly, in PowerShell run as administrator:

1. Install the packages with their features. Without `ADDLOCAL` each package installs no features at all and still exits with 0, so the loop prints what each one installs (Binaries' list should include `SpinView_v140`, Drivers' `USBDrivers`). `USBDrivers,USBDriversLegacy` leaves out the GigE drivers; use `ALL` for GigE cameras.
```powershell
$cache = "C:\ProgramData\Package Cache"
$parts = [ordered]@{ VCRedist_v140_x64 = "ALL"; Spinnaker_GenTL_v140_x64 = "ALL"; Spinnaker_Binaries_v140_x64 = "ALL"; Spinnaker_GenICam_v140_x64 = "ALL"; Spinnaker_Drivers_x64 = "USBDrivers,USBDriversLegacy" }
foreach ($n in $parts.Keys) {
  $msi = Get-ChildItem $cache -Recurse -Filter "$n.msi" | Where-Object FullName -like "*v4.4.0.246*" | Select-Object -First 1
  $log = "$env:TEMP\spin440-$n.log"
  $p = Start-Process msiexec.exe -ArgumentList "/i `"$($msi.FullName)`" ADDLOCAL=$($parts[$n]) /qb /norestart /l*v `"$log`"" -Wait -PassThru
  $local = (Select-String -LiteralPath $log -Pattern 'Feature: (\S+);.*Action: Local' | ForEach-Object { $_.Matches[0].Groups[1].Value }) -join ', '
  "$n -> exit code $($p.ExitCode); installing: $local"
}
```
2. Register the USB3 camera driver with Windows. The drivers package copies it to `C:\Program Files\Spinnaker\driver64`, but outside the full installer nothing registers it, so the camera stays a "USB3 Vision Device" with an error. Older USB 2 cameras use `PGRUsb\pgrusbcam.inf` instead.
```powershell
pnputil /add-driver "C:\Program Files\Spinnaker\driver64\PGRUsb3\PGRUSBCam3.inf" /install
pnputil /scan-devices
Get-PnpDevice -PresentOnly | Where-Object InstanceId -match 'VID_1E10' | Format-Table Status, Class, FriendlyName
```
   The camera should then be `OK`, as a "USB3 Vision Camera" of class `PGRDevices`, and PySpin should find it:
```powershell
python -c "import PySpin; s = PySpin.System.GetInstance(); c = s.GetCameras(); print('cameras', c.GetSize()); c.Clear(); s.ReleaseInstance()"
```
3. SpinView is then in the Start menu (`C:\Program Files\Spinnaker\bin64\vs2015\SpinView_WPF_v140.exe`). The half-installed "Teledyne Spinnaker SDK 4.4.0.246" may reopen its wizard at the next login: close it with Exit, since running it again fails the same way. Leave its Settings ▸ Apps entry alone too, as its uninstaller may remove the packages installed above.
