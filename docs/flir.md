# FLIR cameras

What campy does with FLIR (Teledyne) cameras through Spinnaker and PySpin, or through the open-source Aravis library instead, beyond recording their frames: the two settings Linux needs for them, the USB 2 limit a restart can leave them at, Spinnaker's search for GigE cameras, gamma, and the frame rate, frame size and throughput settings campy sets at every open. Installing Spinnaker and PySpin is in [Installation](install.md#installation).

## Aravis instead of Spinnaker (`flirBackend`)
campy drives FLIR cameras through FLIR's Spinnaker and PySpin by default. With `flirBackend: "aravis"` in the config it drives them through [Aravis](https://github.com/AravisProject/aravis) instead, an open-source library (LGPL) for USB3 Vision and GigE Vision cameras. The cameras are driven by [aravis-cameras](https://github.com/olinesn/aravis-cameras), a library of its own that campy installs (`campy/cameras/flir_aravis.py` is campy's side of it: its settings and messages); fixes to how Aravis drives a camera, and other makers' cameras, go there. Nothing else in the config changes: campy makes the same settings (trigger, frame size, pixel format, exposure, gain, gamma, chunk data, the USB limit, the frame-rate cap), the launch check, the end summary and `cameraReconnect` work as with Spinnaker, and `session.json` says which library recorded (`host.sdk`: `aravis` and its version, in place of `spinnaker`). Aravis needs no FLIR account, no installer that security software may block, and runs on any Python its bindings are built for.

`bufferMode: "NewestOnly"` works through Aravis too: each grab takes every frame already waiting and keeps the newest, since a camera holds the frames it can't send while every buffer is taken (with 3 buffers, oldest first, a Blackfly S taken at 3 of its 10 fps fell 6.4 s behind). Not there yet through Aravis: `bufferMode` `NewestFirst` and `OldestFirstOverwrite` (it uses oldest first, and says so), white balance, GigE cameras, and the note `flir.RecoverFrameRate` keeps for a run that was killed. The launch check's `gige` line is Spinnaker's alone, so there is none. `campy-flir-reset` works through either library ([below](#flir-cameras-at-43-mbs-after-a-restart)). `flirBackend` is one setting for the whole rig: every FLIR camera in a config goes through the same library.

**Linux (Ubuntu 24.04).** Install Aravis and its Python bindings from Ubuntu, then let campy's environment see the bindings. They are built for Ubuntu's own Python, 3.12, so campy's environment must be Python 3.12 too. On Ubuntu 20.04, whose own Aravis is the older 0.6, build Aravis 0.8 instead: [Ubuntu 20.04 with FLIR cameras](install.md#ubuntu-2004-with-flir-cameras).
```
sudo apt install gir1.2-aravis-0.8 python3-gi
ln -s /usr/lib/python3/dist-packages/gi "$(python -c 'import site; print(site.getsitepackages()[0])')/gi"   # with campy's environment active
python -c "import gi; gi.require_version('Aravis', '0.8'); from gi.repository import Aravis; Aravis.update_device_list(); print(Aravis.get_n_devices(), 'cameras')"
```
Then run `campy-linux-setup` once ([next section](#linux-camera-access-and-usb-memory-campy-linux-setup)): without Spinnaker's installer, nothing else gives the cameras to their users or raises USB buffer memory, and with more than one camera Aravis then loses nearly every frame.

**Windows.** Aravis opens a camera only on Microsoft's WinUSB driver, and Spinnaker only on FLIR's own (`PGRUSBCam3`), which Spinnaker's installer puts on every FLIR camera. So on Windows each camera is either Aravis's or Spinnaker's, and SpinView can't see a camera on WinUSB: `campy-aim` takes its place for aiming, focusing and setting gain, through either library ([Aiming and focusing the cameras](aim.md)). `aravis-cameras-winusb` moves the cameras you name, and only them (every FLIR camera has the same hardware ID, so Zadig or `pnputil` would move them all), with Windows's own `winusb.inf`: nothing is added to Windows. It comes with aravis-cameras, in campy's environment. Run it as administrator:
```
aravis-cameras-winusb list
aravis-cameras-winusb winusb 19490066 19060810
aravis-cameras-winusb maker all
```
Moving a camera changes a Windows device setting, so it needs an administrator, as `campy-linux-setup` needs a password on Linux; recording afterwards doesn't. `maker` (or `spinnaker`) takes cameras off WinUSB, and Windows puts FLIR's driver back on them (it needs Spinnaker installed); one can take 10 s or more to show up again. The launch check's `driver` line says which cameras are on the wrong driver for `flirBackend`, and how to move them; so does campy when a camera `cameraSerials` names isn't found. conda-forge has no Aravis for any platform. The Windows build that was tested is MSYS2's (`mingw-w64-ucrt-x86_64-aravis` 0.8.36, `-python-gobject`, `-python-numpy` and campy's other dependencies from MSYS2's UCRT64 packages), with campy run in MSYS2's Python 3.14.

**Tested** (Blackfly S BFS-U3-13Y3M on firmware 1608 and 1808, and a BFS-U3-28S5C), November and December 2026. Each run recorded every frame it should, with no frame dropped or incomplete, through Aravis and through Spinnaker alike:
- Ubuntu 24.04 on a GMKtec EVO-X2 (x86-64) and a Jetson AGX Orin (Arm64), Aravis 0.8.30: one and three cameras free-running for 10 min at 60 fps and at the most the cameras can (170 fps, 667 MB/s from three), and campy triggered by an Arduino for 10 min at 60 Hz and 2 min at 150 Hz (AV1 on the GPU). A camera whose USB port was reset mid-recording was back in about 2 s (`cameraReconnect`). Three cameras at Linux's default 16 MB of USB buffer memory lost nearly every frame through Aravis; one camera did not.
- Windows 11 on a Dell Pro Tower Plus, Aravis 0.8.36: one, three and eight cameras at once, free-running for 10 min (60 fps; one and three also at 170 fps) and campy triggered for 10 min at 60 Hz (one and three also at 150 Hz for 2 min), AV1 on Intel Quick Sync. After each test the cameras went back to FLIR's driver and recorded with Spinnaker.
- campy itself on that PC, 2 December 2026: the WinUSB tool (then `tools\windows\flir_winusb.ps1`, now `aravis-cameras-winusb`) moved all 8 cameras to WinUSB and back, the missing-camera message named the wrong driver for each library, and the launch check's `driver` line was OK on WinUSB. Three 8-camera recordings in a row through Aravis (60 Hz, 60 s) then got every frame on every camera. Before campy listed the cameras again until nothing new came, and retried opening one, each of three such recordings had lost 1 to 3 cameras as they started: on Windows a camera is opened by one process at a time, and the camera processes list the cameras together.
- campy with the aravis-cameras library on that PC, 4 December 2026: three 8-camera recordings in a row through Aravis got every frame on every camera, and `aravis-cameras-winusb maker all` put all 8 back on FLIR's driver. Two fixes made that hold: camera processes take the main process's list of cameras (aravis-cameras 0.1.3's `devices.as_text()` and `devices.adopt()`; a camera another process has open is missing from every listing on Windows while it stays open, and one camera process that listed late lost its cameras as "missing"), and `aravis-cameras-winusb` waits for a camera that takes 20 s or more to reappear after its driver changes (aravis-cameras 0.1.2).
- Starting through Aravis on that PC, 8 December 2026: each listing through WinUSB takes about 1.1 s, and campy listed until two listings in a row added no camera, at least three times, so finding the cameras took 3.7-3.8 s (Spinnaker: 0.001 s, after 0.4 s loading it). campy now lists once when that listing has every camera `cameraSerials` asks for, and the careful way otherwise (a camera missing, or no `cameraSerials`): 1.08 s. With all 8 cameras, `campy-aim` had its first camera's first frame 2.1-2.2 s after it started, not 4.9-5.2 s, and its eighth at 4.7-4.8 s, not 7.5-7.9 s.
- Aravis took 18-45 % less CPU per frame than Spinnaker on every computer.
- On every pull request, CI's "Aravis fake camera" job runs campy through the real Aravis (Ubuntu 24.04's 0.8.30) against Aravis's own fake camera, which needs no hardware: listing, opening, every setting, frames, and a 3 s `campy-acquire` recording that must have every frame (`tests/test_flir_aravis_fake_camera.py`). The fake camera has no gain in dB and no chunk data, so campy leaves its gain as it is (and says so when `cameraGain` isn't 0), and takes frame numbers and times from Aravis's buffers, as it does on FLIR cameras.

A camera that can't be set up through Aravis (a setting it refuses, such as a trigger line it doesn't have) is treated as one that failed to open: campy says which setting failed, and records nothing from it. The same holds through Spinnaker ([below](#a-flir-camera-that-cant-be-set-up)).

## Linux: camera access and USB memory (`campy-linux-setup`)
A FLIR camera on Linux needs two settings that only an administrator can make. Spinnaker's installer makes both; without Spinnaker (the open-source Aravis library drives the same cameras), a new computer has neither:

- **Access.** Linux gives a USB device's file (`/dev/bus/usb/<bus>/<device>`) to root only, unless a udev rule says otherwise, so a program run as you finds no camera. Spinnaker's installer writes `/etc/udev/rules.d/40-flir-spinnaker.rules` (group `flirimaging`). Ubuntu's Aravis packages ship no rule.
- **USB buffer memory.** Linux lets programs use 16 MB of USB buffers (`usbfs_memory_mb`). FLIR cameras need 1000 MB, or frames are dropped. Ubuntu's kernels have USB built in, so an `options usbcore …` line in `/etc/modprobe.d` never applies.

`campy-linux-setup` makes both, once per computer. Run it as yourself, from the campy environment: it asks for your password (sudo in a terminal; without one, the desktop's password window) and then:

1. installs campy's udev rule, [`tools/linux/39-campy-cameras.rules`](../tools/linux/39-campy-cameras.rules), into `/etc/udev/rules.d/`. Its first line gives every FLIR camera (USB vendor `1e10`) to whoever sits at the computer's desktop (`uaccess`) and to the `plugdev` group, for ssh and headless logins. Its second line raises USB buffer memory to 1000 MB whenever a FLIR camera appears, at every startup too; a larger value, or 0 (no limit), is kept;
2. reloads udev's rules and applies them to the cameras plugged in now (`udevadm control --reload-rules`, `udevadm trigger`), and raises the memory at once if the rule didn't, so no restart is needed;
3. adds you to `plugdev` (and to `flirimaging` where Spinnaker's rule is installed) if you aren't in it;
4. says in plain words what it did, and what is now true for each camera.

It can be run again at any time: it changes only what isn't so yet. It never touches another file. Where Spinnaker's own rule is installed, that rule stays as it is, and its group still decides who may use the cameras. That is why campy's rule is numbered 39: udev reads the files in order, and the last group set wins, so Spinnaker's 40 comes after it. Nobody who has access now loses it. If it added you to a group, log out and back in (or restart) before using the cameras from a terminal or over ssh; at the desktop they work at once.

`campy-linux-setup --check` only says what is missing. `campy-acquire`'s launch check says the same on its `access` lines: a FAIL when a FLIR camera is plugged in but its device file isn't yours to open (the camera check then FAILs too, since Spinnaker finds no camera it can't open), and a WARN when USB buffer memory is below 1000 MB. Each gives the command that fixes it, or says to log out and back in when you were added to the group since you logged in. `campy-session`'s panel shows the same checks before Start, with a **Fix** button that runs `campy-linux-setup` and shows the desktop's password window; a camera you can't open stops the start unless the config's `preflight` is `"warn"` or `"off"`.

The other way to raise USB buffer memory is the kernel's command line: `usbcore.usbfs_memory_mb=1000` (on the Jetson, in `/boot/extlinux/extlinux.conf`: [Jetson AGX Orin](jetson.md#4-usb-for-the-cameras); on a PC, in GRUB's `GRUB_CMDLINE_LINUX_DEFAULT`, then `sudo update-grub`). Spinnaker's own `configure_usbfs.sh` sets it from `/etc/rc.local`. Either works beside the rule.

Tested on 28 November 2026 on Ubuntu 24.04 (systemd 255) on a GMKtec EVO-X2 (x86-64, Blackfly S BFS-U3-13Y3M) and a Jetson AGX Orin (Arm64, BFS-U3-28S5C), each with Spinnaker's rule installed and its user logged in at the desktop. On each:
- With USB buffer memory first set back to Linux's 16 MB, the setup's re-check of the plugged-in camera (the same event Linux sends for each device at startup) ran the rule's second line, which raised it to 1000 MB by itself.
- The setup left Spinnaker's rule alone: the camera stayed in `flirimaging`, mode 0660, and gained the desktop user's access (an ACL entry for that user). On the Jetson it added the user to `plugdev`, and said to log out and back in. Run again, it changed nothing.
- With Spinnaker's rule left out (udev's dry run, `udevadm test`, on a copy of the rules), the camera got group `plugdev`, mode 0660, the `uaccess` tag and the usbfs line.
- A user who is neither at the desktop nor in the group (`nobody`) got the FAIL, naming `campy-linux-setup`. The desktop user, in a process with no groups at all, could still open the camera: `uaccess` alone gives it.
- The panel's Fix button from an ssh login, where there is no password window, said to run `campy-linux-setup` in a terminal. The password window itself (the button at the desktop) was not tried. Neither was a real unplug or a restart: the re-check above stands in for both.

On Windows none of this applies, and campy says nothing about it: `campy-linux-setup` says it is for Linux, and the launch check and the panel have no `access` lines. Checked the same day with campy's Python 3.12 environment on a Windows 11 PC with 8 Blackfly S cameras and on a Windows virtual machine with none. On the PC, the launch check with its 8 cameras gave the same lines with and without this change.

## FLIR cameras at 43 MB/s after a restart
A Blackfly S sets its USB throughput limit (`DeviceLinkThroughputLimit`) to 43 MB/s whenever it connects at USB 2 speed (FLIR's release notes for firmware 1808, item F-300). A computer's restart leaves its USB ports powered, so a camera that stays plugged in keeps running through it, and the computer's startup connects it at USB 2 and then moves it to USB 3. The camera never restarts, so it keeps the USB 2 limit on its USB 3 link until it is reset or unplugged, although every one of its saved settings says 380 MB/s. A 1280x1024 Mono8 camera then runs at 32.8 fps instead of 170. campy raises such a limit itself (`cameraLinkLimitMBps`), but SpinView and other programs get 43 MB/s.

Measured on a GMKtec EVO-X2 (Ubuntu 24.04, AMI BIOS 1.09) with a BFS-U3-13Y3M on firmware 1808.0.120.0, the newest FLIR lists for it, in October 2026. Whether the camera restarted comes from its `DeviceUptime`:

| | Limit afterwards | Camera restarted |
|---|---|---|
| Restart (`sudo reboot`) | 43 MB/s, all 5 times | no: its uptime ran on through the restart, and it was connected twice before Linux started |
| Its USB 3 port turned off (`usb2-port1/disable`), then on again | 43 MB/s | no: it moved to USB 2 and back |
| Shut down, then switched on | 380 MB/s | yes, at power-on |
| Shut down, power cord out for 10 s, switched on | 380 MB/s | yes, at power-on |
| `DeviceReset`, or unplugging the camera | 380 MB/s | yes |

So on this computer, shutting down and switching on clears it, and a restart does not. A computer that keeps its USB ports powered while shut down (a BIOS setting on some) would keep the camera running through that too.

`campy-flir-reset` resets every FLIR camera that is on a USB 3 link with a limit no higher than USB 2's 480 Mbit/s (60 MB/s). A reset (`DeviceReset`) is the same as unplugging the camera: it restarts with its saved settings, and is back about 8 s later. Cameras on a USB 2 link, and cameras with a higher limit, are left alone. A camera that saved a limit that low is reset too, and comes back with it. On Linux, a systemd service can run it at every startup, before anything opens the cameras, so every program finds the saved limit. Put the campy environment's `bin` folder (`dirname $(which campy-flir-reset)` with the environment active) and your user name in it:
```
sudo tee /etc/systemd/system/campy-flir-reset.service <<'EOF'
[Unit]
Description=Reset FLIR USB3 cameras a restart left at their USB 2 throughput limit
After=systemd-udev-trigger.service

[Service]
Type=oneshot
User=<your user name>
ExecStart=<campy environment>/bin/campy-flir-reset
TimeoutStartSec=120

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl enable --now campy-flir-reset.service
journalctl -b -u campy-flir-reset.service    # what it found and did at this startup
```
The user needs access to the cameras (Spinnaker's group `flirimaging`, or `campy-linux-setup`: [above](#linux-camera-access-and-usb-memory-campy-linux-setup)); if a FLIR camera is plugged in but Spinnaker does not see it, the service says so. On the EVO-X2, after each of two restarts, it found the camera at 43 MB/s 7 s into startup and had it back at 380 MB/s by 14.4 s; after both shutdowns it found 380 MB/s and left the camera alone. The login screen came up no later than without it (22.5 s after the kernel started, against 23.3 s). `campy-flir-reset` also runs by hand, on Windows too, but the restart behaviour above was not measured on Windows.

It talks to the cameras through Spinnaker where PySpin is installed, and otherwise through Aravis ([Aravis instead of Spinnaker](#aravis-instead-of-spinnaker-flirbackend)), so a computer without Spinnaker can run the same service; `--library aravis` or `--library spinnaker` picks one. Through Aravis it reads the camera's own link speed (`DeviceLinkSpeed`, 500 MB/s on a 5 Gbit/s USB 3 link) where Spinnaker names it, and says the same lines. On Windows each library sees only the cameras on its own driver. `--gige` is Spinnaker's setting, and needs PySpin. Tested on the GMKtec EVO-X2 on 2 December 2026 with two of its three Blackfly S set to 43 MB/s: from an environment without PySpin it found both and reset them through Aravis, and both were back at 380 MB/s 9.9 s after it started; the third, at 380 MB/s, was left alone, and run again it reset nothing. From campy's environment with PySpin, the same through Spinnaker took 8.9 s. A real restart was not repeated through Aravis.

## Faster startup: Spinnaker's search for GigE cameras
Each time a program starts Spinnaker (`PySpin.System.GetInstance`), Spinnaker searches for GigE Vision cameras: it broadcasts on every network interface and waits about 0.25 s on each, one after another, whether or not a GigE camera is there. campy starts Spinnaker in `campy-acquire` and again in each camera process. On a computer whose FLIR cameras are all USB3, that is time spent looking for cameras it does not have. Measured on the EVO-X2 (Ubuntu 24.04, Spinnaker 4.4.0.246, one BFS-U3-13Y3M; three network interfaces: Ethernet, Tailscale and Docker's), in October 2026, with 3 runs each way:

| | Search on | Search off |
|---|---:|---:|
| `System.GetInstance` in `campy-acquire` | 0.95 s | 0.016 s |
| `System.GetInstance` in the camera process | 0.96 s | 0.026 s |
| `campy-acquire` started to ready to trigger | 2.86 s | 0.99 s |
| `System.ReleaseInstance` as `campy-acquire` ends | 0.75 s | 0.013 s |

Every run recorded 400 frames at 80 fps, and everything else (imports, opening the camera, ffmpeg) took the same time either way. The camera processes start Spinnaker at the same time, so with more cameras the search still costs about a second there, not a second per camera: 8 processes at once took 0.96-1.0 s each with the search, and 0.09-0.13 s without.

To turn the search off, with the campy environment active, run this as the user who records (not with `sudo`: the setting is per user). It touches no camera:
```
campy-flir-reset --gige off
```
and to turn it back on:
```
campy-flir-reset --gige on
```
It changes Spinnaker's own setting, `EnumerateGEVInterfaces` (on the System's node map), not campy's. Spinnaker 4.0 and newer keep it. On Linux it is kept for that user, in `~/.config/spinnaker/GenTLSysReg.ini`, so while it is off, no program that user runs finds a GigE camera, SpinView included. On Windows it is kept for the whole computer, in `C:\ProgramData\Spinnaker\Shared\GenTLSysReg.ini`, so every user and every program there stops finding GigE cameras (below). Leave it on for a computer with GigE cameras.

`campy-acquire`'s launch check reports it on a `gige` line: a WARN while Spinnaker searches and every FLIR camera found for the config is USB3, and with the search off, an OK, or a WARN when a FLIR camera was not found, in case it is a GigE camera.

On Windows, it was turned off on 29 October 2026 on the Dell Pro Max Slim FCS1250 (4 FLIR Blackfly S) and the Dell Pro Tower Plus (8 FLIR Blackfly S), both Windows 11 with campy's Spinnaker 4.4.0.246 for Python, through campy's own `SetGige` (what `campy-flir-reset --gige off` runs), after checking that Spinnaker listed every camera as USB3. A new Python process then read the search as off and still found all 4 and all 8 cameras, without opening any of them. Spinnaker writes the setting to `C:\ProgramData\Spinnaker\Shared\GenTLSysReg.ini`, a folder shared by every user of the computer, not to the user's own profile as on Linux. So on Windows it applies to every account there, and to other Spinnaker programs that read that file, SpinView included. On the Pro Tower Plus that included the Spinnaker 4.2.0.88 SDK installed there at the time (replaced by 4.4.0.246 on 7 November 2026: [Updating Spinnaker on a Windows computer](install.md#updating-spinnaker-on-a-windows-computer)). There `campy-flir-reset` says the search is off "for every user of this computer", and the launch check's `gige` line says "for this computer" where Linux says "for this user". What the search costs at startup on Windows was not measured. The GMKtec EVO-X2 already had it off.

On 6 November 2026 the Pro Tower Plus's launch check (campy 2.5.0) gave the `gige` WARN again: Spinnaker read the search as on there. Opening Spinnaker and listing the 8 cameras still took only 0.54 s.

### An older Spinnaker on the same Windows computer turns the search back on
The Pro Tower Plus also records with an older campy, whose environment (`campy_v03`, Python 3.7) has PySpin 2.3.0.77, with Spinnaker 2.3 inside it. Spinnaker 2.3 has no such setting (3.2 added it). Each time a program on it closes Spinnaker, it rewrites `GenTLSysReg.ini` and the other `GenTL*Reg.ini` files in `C:\ProgramData\Spinnaker\Shared` in its own, older format, without the setting. The next Spinnaker 4.4 to start then reads the search as on, its default. Checked there on 7 November 2026:
- 12:33 AM: `campy-flir-reset --gige off` (campy's Spinnaker 4.4.0.246) wrote the search as off: the file named campy's Spinnaker 4.4.0.246 and held the setting as off.
- 12:39 AM: a 25 s recording with the older campy rewrote the files as it closed. They then named its Spinnaker 2.3.0.77 and were in 2.3's format.
- 12:40 AM: `campy-flir-reset --gige off` found the search on, and turned it off again ("is off", not "was already off").

So on a Windows computer where a Spinnaker older than 3.2 still runs, the search is back on after each of its runs, and campy's launch check gives the `gige` WARN. It costs only startup time. `campy-flir-reset --gige off` after the older program's run turns it off until its next run. Uninstalling a Spinnaker SDK also deletes these files, which turns the search back on too (step 6 of [Updating Spinnaker on a Windows computer](install.md#updating-spinnaker-on-a-windows-computer)).

## Opening the cameras in the launch check: one after another
The launch check's camera check (the `camera` lines) opens each FLIR camera in turn, sets it up as a recording would, reads what limits its frame rate, puts back what it changed and closes it. That takes about 0.3 s per camera. Opening them all at once, from threads, would be quicker, but campy keeps opening them one after another: with 8 cameras, threads would save about 2 s, under the 3 s that would be worth the change.

Measured on 6 November 2026 on the Dell Pro Tower Plus (Windows 11, 8 FLIR Blackfly S BFS-U3-13Y3M at 1280x1024 on one USB 3 controller, campy 2.5.0, Spinnaker 4.4.0.246 for Python), with the PC idle, twice each way. Each camera got the same settings and gave the same results both ways:

| 8 cameras | Round 1 | Round 2 |
|---|---:|---:|
| One after another, as campy does it | 2.39 s | 2.44 s |
| From 8 threads, sharing one Spinnaker System and camera list | 0.39 s | 0.35 s |

So threads were 6.6x as fast and saved 2.0-2.1 s. The whole launch check took 1.95 s, 1.90 s of it the camera check.

Where one camera's 0.3 s goes (median of the 8, one after another):
- `Init` (opening it): 146-159 ms;
- campy's settings: 111 ms. Almost half is the chunk data (49 ms): campy turns on, one at a time, every kind of extra data the camera can send with a frame. Then 12 ms each for the width and the height, 11 ms for the frame rate, and 3-7 ms each for the trigger, pixel format, exposure, gain and gamma;
- `DeInit` (closing it): 17-33 ms;
- the rest (checking for an acquisition an earlier run left on, reading the limits, putting the frame rate back): about 10 ms.

PySpin lets other Python threads run while it works: during `Init`, a Python thread meant to wake every millisecond was held up for 2 ms at most. From threads each camera's `Init` took a little longer (median 180 ms against 152), but the cameras on the one USB controller didn't wait for each other. This follows FLIR's own AcquisitionMultipleThread example.

At 0.3 s a camera, threads would save 3 s from about 12 cameras on. Measure again on a rig with that many.

## FLIR gamma (cameraGamma)
`cameraGamma` sets the gamma a FLIR camera applies to each frame, before campy gets it: brightness out = brightness in ^ `cameraGamma`, on a 0-1 scale. Below 1 it brightens the dark and middle grays and leaves black and white where they are, so it does not clip a highlight that was not clipped already. The default is 0.6. `"Off"` turns the camera's gamma off (`GammaEnable` False), so that each gray level is in proportion to the light. One value applies to every camera, or give one per camera (`cameraGamma: [0.6, "Off"]`). A value the camera cannot take is set to the nearest it can, and campy says so. Each camera's `metadata.csv` keeps the value asked for (`cameraGamma`) and the one the camera has (`gamma`). Like gain and exposure, gamma is set at every open and not put back when campy closes the camera, so SpinView then shows campy's gamma. Basler cameras take their gamma from their `.pfs` file.

On the EVO-X2's three Blackfly S BFS-U3-13Y3M (firmware 1808.0.120.0, Spinnaker 4.4) in October 2026, `Gamma` took 0.25 to 4, and could be read or set only while `GammaEnable` was on. All three had their gamma off, from `disableGamma`, and a stored `Gamma` of 0.6. On one camera at 1500 us and 1 dB, gamma 1 gave the same frames as gamma off (mean gray level 176.8 both). At 0.6 the mean rose to 194.9 and the darkest 5% of pixels went from 13 to 42. Both matched what 255 x (level / 255) ^ 0.6 predicts from the gamma-off frames to within 1 gray level. The share of pixels at 255 was 36.2% with gamma off and 36.6% at 0.6. A 3 s `campy-acquire` with no `cameraGamma` in its config said `Gamma set to 0.6.` (after campy 2.4.0, `gamma 0.6` in the camera's ready line), and its `metadata.csv` said `gamma` 0.6.

`cameraGamma` replaced `disableGamma`, which campy turned on by default. Until then every FLIR recording was made with the camera's gamma off, unless its config said `disableGamma: False`, which left whatever gamma the camera had. A config that still says `disableGamma` is read as `cameraGamma`: True as `"Off"`, False as 0.6. campy says so as it starts. A config that gives both is refused.

## Frame rate, frame size and USB limit
Without a trigger (`cameraTrigger: "None"`), a FLIR camera free-runs: it times its own frames, and campy sets its `AcquisitionFrameRate` to `frameRate`. Left alone, it would run at whatever rate its saved settings say (a Blackfly S at full frame: 170 fps), while campy still stops after `frameRate` × `recTimeInSec` frames and stamps the video at `frameRate`. campy turns on `AcquisitionFrameRateEnable` (on older Point Grey models such as the Grasshopper3 and Chameleon3, `AcquisitionFrameRateEnabled`, with `AcquisitionFrameRateAuto` Off), sets the rate, reads back the rate the camera will run at, and records it in "metadata.csv" as `resultingFrameRate`. `AcquisitionFrameRate` only caps the rate: an exposure longer than a frame, the camera's USB throughput limit, or its sensor's readout can hold it below `frameRate`, and campy then says which, and at what rate it will record (the launch check stops before that; see [Scaling the number of cameras](encoding.md#scaling-the-number-of-cameras)). When it closes the camera, campy puts back the frame rate settings it found: a camera keeps them until it is unplugged, and with the cap on it drops triggers that come faster, so a triggered recording after a free-running one would be held to its `frameRate`. Before it changes them, campy notes what it found in `~/.campy/flir-frame-rate-<serial>.json`, and removes the note once they are back. If campy stops without closing a camera (a crash, a kill, a restart of the computer, which leaves the camera powered), the next run that opens it, triggered or not, puts them back first and says so (`Camera0: campy did not close it last time and left it capped at 80.0 fps. Cap removed, as before.`); the launch check does this too. A cap with no note was set by another program, or by a campy without these notes, and is left as it is (unplug the camera to clear it): on a triggered camera, the launch check reports it if it is below `frameRate`. Triggered cameras are otherwise left as they are: the trigger sets their rate.

A run that stops without closing a FLIR camera, triggered or not, also leaves it acquiring, and while it acquires, its frame size and pixel format cannot be changed. A later run with a different `frameWidth`, `frameHeight` or `pixelFormatInput` then wrote frames of the old size into a video of the new one, which scrambles it (640x512 asked for after a 1280x1024 run: 10 s at 80 fps came out as 3,200 frames instead of 800). So every open, the launch check's too, stops such an acquisition first and says so (`Camera0: still acquiring from a run that did not close it. Stopped it, so its frame size and pixel format can be set.`).

A triggered camera left acquiring also goes on taking a frame at each trigger pulse until the trigger stops, and keeps the frames nobody read in its own transfer queue, which stopping the acquisition does not empty: the next run's first frames were those. Each later frame of that camera was then numbered one ahead of the other cameras' frames of the same pulse, for the whole recording, which shifts it against the others in `campy-align` and pairs frames of different pulses in `campy-live`'s 3D (seen on the Dell Pro Max Slim FCS1250: a camera delivered 11,741 frames to the others' 11,740, each arriving one frame period after the others' of the same number). When campy starts the trigger itself (`startArduino`, or `cameraTrigger: "Software"`), nothing can come before every camera is ready, so each camera discards whatever arrives between the start of its acquisition and then, and says so (`Camera0: discarded 1 frame it still held from the run that did not close it. ...`). It looks only after such an acquisition was stopped (noted in `~/.campy/flir-leftover-frames-<serial>`, since the launch check usually stops it in another process), so a camera closed cleanly starts as fast as before. With a trigger campy does not start, it cannot tell those frames from the recording's, and says to check `campy-align`'s report or to unplug the camera first.

A FLIR frame smaller than the sensor (`frameWidth`, `frameHeight`) is centred on it. campy moves the frame to the sensor's edge before it sets the size, since a camera's width can reach no further than the sensor's edge from its offset: a smaller centred frame an earlier run left on it (640x512 of 1280x1024) would otherwise hold a full frame to 1120x896. If the camera's frame size still is not `frameWidth` x `frameHeight` (larger than the sensor, or a camera that cannot be resized now), the video would be scrambled, so the launch check stops campy and says what to change.

campy sets a FLIR camera's frame size in steps of 16: it rounds `frameWidth` and `frameHeight` up to multiples of 16, and says so (`Camera0: frameWidth 1000 rounded up to 1008: campy sets FLIR frame sizes in steps of 16.`). It does this before the camera and its video open. It used to happen only as the camera was set up, after the video had opened at 1000 wide, so 1008-wide frames went into it, scrambled.

Every FLIR camera's USB throughput limit (`DeviceLinkThroughputLimit`), triggered or not, is set by `cameraLinkLimitMBps`. A camera's live limit is not always the one it saved: a Blackfly S left plugged in through a computer's restart came up at 43 MB/s instead of its saved 380, which holds full-frame Mono8 to 32.8 fps (see [FLIR cameras at 43 MB/s after a restart](#flir-cameras-at-43-mbs-after-a-restart)). With `"auto"` (the default), campy raises a limit that is less than the camera's frames need at `frameRate` (frame size × frame rate, plus 10%) to the camera's maximum, and says so; a limit that is enough is kept, since a lower one can be on purpose, so that cameras can share a USB bus. A number sets the limit in MB/s, and `"None"` leaves the camera's own limit.

## Color cameras: the Bayer pattern
`pixelFormatInput` is what ffmpeg is told the frames are, and campy sets a FLIR camera to the same thing: `"gray"` is Mono8, `"rgb24"` is RGB8Packed, and an 8-bit Bayer pattern sets the camera's matching format, with its on-camera color processing (`IspEnable`) off: `"bayer_rggb8"` is BayerRG8, `"bayer_bggr8"` BayerBG8, `"bayer_gbrg8"` BayerGB8 and `"bayer_grbg8"` BayerGR8. Use the pattern the camera has: its sensor sets it, and flipping the image (`ReverseX`, `ReverseY`) changes it. SpinView shows it under the camera's pixel formats. If the camera does not offer the pattern asked for, campy says so as it opens the camera (`Camera0: the camera did not take pixel format BayerGB8 (pixelFormatInput "bayer_gbrg8"): ...`), and records nothing from it ([A FLIR camera that can't be set up](#a-flir-camera-that-cant-be-set-up)).

**A colour camera sending `"gray"`** makes its Mono8 frames in its own image processor, which can be slower than the sensor. A Blackfly S BFS-U3-28S5C (on the [Jetson AGX Orin](jetson.md#cameras), 11 November 2026) ran at up to 130 fps at full size in BayerRG8, but in Mono8 its processor handled about 117 million pixels a second of full-width rows, whatever width was asked for: 42.4 fps at 1,440 rows, 58.4 at 1,024, 62.0 at 960. campy's launch check reads the camera's own top frame rate with campy's settings, so it says this before a recording (`can run at only 58.4 fps with campy's settings`); fewer rows, or a Bayer format, gets the speed back.

Before campy 2.5.2, both `"bayer_rggb8"` and `"bayer_bggr8"` set BayerRG8, so with `"bayer_bggr8"` ffmpeg read an RG camera's frames as BG, and the video came out with red and blue swapped. `"bayer_gbrg8"` and `"bayer_grbg8"` were not set at all. This was checked with campy's tests against a stand-in for PySpin only: every camera in campy's rigs is a mono Blackfly S.

Bayer frames also came out in the wrong colours on every path where ffmpeg made them YUV (16 levels off on average, saturated red as 203 of 255): campy now makes them RGB first ([Colour tags](encoding.md#colour-tags-bt601)). Checked with test frames, not a colour camera.

## A FLIR camera that can't be set up
A recording depends on some of the settings campy makes as it opens a FLIR camera: its trigger (`cameraTrigger`), pixel format (`pixelFormatInput`), exposure, gain, buffers (`bufferSize`, `bufferMode`), and the FrameID and Timestamp chunk data that `frametimes.npy`'s frame numbers and times come from. When the camera refuses one of these, campy says which (`Camera0: could not set its trigger (TriggerMode not writable)`) and records nothing from that camera, as if it had failed to open (`0 of 1 cameras are ready. Not ready: Camera0 (failed to open: Camera0: not set up (...))`). Before December 2026, through Spinnaker, such a failure was only logged and the camera recorded anyway: free-running when its trigger was not set, or with its own pixel format when the Bayer pattern asked for was not taken.

Other settings are made where the camera allows them, and only warned about where it doesn't: white balance, gamma, the USB limit (`cameraLinkLimitMBps`), the frame-rate cap, a gain the camera has no gain node for, and the frame size (campy records the size the camera sends, and says so). Through Aravis the same rule holds, and a camera without a gain in dB or without chunk data (Aravis's own fake camera) is not a failure: its gain is left as it is, and frame numbers and times come from Aravis's buffers.
