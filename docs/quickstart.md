# Quickstart: a tracked recording in 15 minutes

This page takes you from nothing installed to a recording of five mice, tracked in 3D while it recorded, open in LUC3D. It needs no camera, no trigger and no GPU. Three *emulated cameras* play short videos as if they were live cameras, and campy records them exactly as it records real ones. A small pose model, a calibration and the videos come in one download.

You'll run three programs:

- **`campy-acquire`** records the cameras and copies every frame into a part of the computer's memory that other programs can read too, the *live feed*.
- **`campy-live`** reads the live feed, finds each mouse's body parts in every camera, and puts them together in 3D.
- **`campy-live-export`** turns the result into files that [LUC3D](https://luc3d.sleap.ai) opens.

![What the Quickstart builds. Three short videos, one per camera, are played as emulated cameras. campy-acquire, in the campy environment, records them for 20 seconds (step 4) into a new recording folder named by the date and time, one emuclip.mp4 per camera, and copies every frame into the live feed, in shared memory. campy-live, in the campy-live environment, is started first (step 3): it reads the live feed with the model and the calibration from the download, finds each mouse's body parts in every camera, puts them together in 3D, and writes its results to campy-live_<date_time>.npy. campy-live-export (step 5) turns that file and the recording folder into campy-live.slp, which LUC3D, at luc3d.sleap.ai, opens with the three videos.](images/quickstart-overview.svg)

Each step below is one section, so you can skip the ones you've done.

**Tested on.** The steps below were run, as this page said at the time (each line says what wasn't), on a computer with a newly installed Miniforge (step 1 installs it) and campy's released version (`master`, which step 1's `git clone -b master` downloads):

- **Linux** (Ubuntu 24.04), on a GMKtec EVO-X2 with an AMD Radeon 8060S GPU, on 2026-12-28, with campy 2.14.0 and the AMD GPU's install lines. [luc3d.sleap.ai](https://luc3d.sleap.ai) opened the export and drew the cage in 3D. The NVIDIA and no-GPU install line was installed and imported there too on 2026-12-20, with campy 2.12.0, but not run.
- **Windows 11**, on a virtual machine with an NVIDIA RTX 4000 Ada, on 2026-12-28, with campy 2.14.0 and the NVIDIA GPU's install lines, typed into Miniforge Prompt. Every step passed, and luc3d.sleap.ai opened the export and drew the cage in 3D. The no-GPU install line ran there too on 2026-12-20, with campy 2.12.0, on the processor alone, through step 5, and luc3d.sleap.ai opened its export.
- **Mac** with Apple silicon (an M2 Pro, macOS 26), on 2026-12-20, with campy 2.12.0 and the page's Mac lines. luc3d.sleap.ai opened the export, without the cage, as with any 2.12.0 export (step 5).

The runs were made by [scripts](../tools/quickstart_retest/README.md) that type the page's lines in one at a time, so they can be repeated whenever the page changes. They are for the people who keep this page up to date: you don't need them.

## 1. Install campy (about 5 minutes)

campy uses two Python environments: one records, with the camera drivers, and one tracks, with PyTorch and sleap-nn. They are kept apart so that neither's packages can break the other's.

You need [conda](https://conda-forge.org/download/) (Miniforge, Miniconda or Anaconda) and [git](https://git-scm.com/downloads).

- **Windows**: install Miniforge (its Windows installer for x86_64, from the conda link above; the arm64 one is only for a computer with an ARM processor) and git, keeping every suggested choice in both installers. Then open **Miniforge Prompt** from the Start menu, and type every command on this page into it: the ordinary Command Prompt and PowerShell don't know the `conda` command. When a step says "a new terminal", open another Miniforge Prompt; each one starts in your home folder.
- **Linux**: Miniforge's installer is a `.sh` file. Open a terminal (Ctrl+Alt+T on Ubuntu) and run it with `bash` from where it was saved, e.g. `bash ~/Downloads/Miniforge3-Linux-x86_64.sh`. Press Enter to read its licence (Space pages through it), type `yes` to accept it, press Enter to keep the folder it suggests, and type `yes` when it offers to initialize conda, then open a new terminal so that `conda` is found. Then type `sudo apt install git curl unzip`, which the commands below need (it asks for your password, which doesn't show as you type it; any you have already are at most updated).

![Two terminals, step by step. Terminal 1 has the campy environment, terminal 2 the campy-live environment; the word in brackets at the start of each prompt says which environment is active, (base) before either is. Each prompt also shows the folder it is in, with backslashes in paths on Windows, and the dates in the names are this example's: yours are when you record. Step 1, install: terminal 1 makes and activates campy, clones campy and installs it; terminal 2 goes into the campy folder, makes and activates campy-live, and installs PyTorch, sleap-nn and campy. Step 2, data: terminal 1 goes up a folder, downloads and unpacks the quickstart data with step 2's lines for its system, and goes into campy-quickstart; terminal 2 goes into ../campy-quickstart. Step 3: terminal 2 starts campy-live, which prints Waiting for the live feed; leave it running. Step 4: terminal 1 runs campy-acquire campy_config_quickstart.yaml, which prints Recording into the new folder and saved 600 frames at 30 fps for each camera; meanwhile terminal 2 prints Logging to its file, a report every 10 seconds, and Done, the recording ended, then its prompt comes back. Step 5: terminal 2 runs campy-live-export with the recording folder's name and the log's name, and it prints where it wrote campy-live.slp. On Windows each terminal is a Miniforge Prompt. Optional, before step 4: a third terminal with campy-live active runs campy-live-view to watch.](images/quickstart-terminals.svg)

Type the commands below one line at a time, pressing Enter after each. Each `conda create` lists what it will install and asks `Proceed ([y]/n)?`: press Enter again.

**The recording environment**, on every system:
```
conda create -n campy python=3.12 imageio-ffmpeg ffmpeg=8.1 -c conda-forge
conda activate campy
git clone -b master https://github.com/olinesn/campy.git
cd campy
pip install -e .
```
That's all the quickstart needs. For real cameras you'll also install the camera maker's software ([Installation](install.md#installation)).

**The tracking environment.** Open a new terminal (not the one above, which is already inside `campy`). It starts in your home folder, where you cloned campy above (the `git clone` line made the `campy` folder there), so its first line goes into the same `campy` folder (if you cloned campy somewhere else, `cd` there instead):
```
cd campy
conda create -n campy-live python=3.12 -c conda-forge
conda activate campy-live
```
Then install PyTorch for your computer, sleap-nn and the viewer's packages. (PyQt5 draws campy's windows. `"PyQt5!=5.15.12"` means any version of it except 5.15.12, which crashed campy's camera-aiming window on Linux and Windows.) Not sure which GPU your computer has? On Windows, open Task Manager (Ctrl+Shift+Esc), click **Performance** on the left (if only icons show there, click ☰ at the top left to show their names), and read the name under each **GPU** (GPU 0, GPU 1 …). On Linux, `lspci | grep -i -E "vga|3d|display"` prints a line for each. A GPU with NVIDIA in its name takes your system's NVIDIA line; on Linux, one from AMD (`[AMD/ATI]`) takes the AMD line, which was tested only on the Radeon 8060S: if the check below still prints `False` with it after what is said there, make the tracking environment again (its `conda env remove` line is under [When something goes wrong](#when-something-goes-wrong)) and use the **No GPU** line this time. Anything else, or no GPU, takes the **No GPU** line.

- **Mac** with Apple silicon (PyTorch uses the Mac's GPU). Apple menu ▸ **About This Mac** says which: **Chip** Apple M1, M2 … is Apple silicon; **Processor** … Intel is not. The line below doesn't work on an Intel Mac (PyPI's last PyTorch for it is 2.2, older than sleap-nn needs), and the Quickstart hasn't been tried on one. On Apple silicon:
  ```
  pip install torch "sleap-nn>=0.3.5" opencv-python "PyQt5!=5.15.12"
  ```
- **Windows, NVIDIA GPU**: PyTorch's CUDA build and its torchvision first, then the rest:
  ```
  pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
  pip install "sleap-nn>=0.3.5" opencv-python "PyQt5!=5.15.12"
  ```
- **Linux, NVIDIA GPU**: PyTorch from PyPI is already the CUDA build:
  ```
  pip install torch "sleap-nn>=0.3.5" opencv-python "PyQt5!=5.15.12"
  ```
- **Linux, AMD GPU**: PyTorch's ROCm build and its torchvision first, then the rest:
  ```
  pip install "torch==2.14.*" "torchvision==0.29.*" --index-url https://download.pytorch.org/whl/rocm7.14
  pip install "sleap-nn>=0.3.5" opencv-python "PyQt5!=5.15.12"
  ```
  These are the versions that were tested, on the EVO-X2's Radeon 8060S. The first line downloads about 9 GB, so allow for that on a slow connection. On the disk, everything in this guide took 31 GB there (11.5 GB on Windows with an NVIDIA GPU). Install torchvision in the same command as torch: pytorch.org's own ROCm command installs torch alone, and sleap-nn then brings PyPI's torchvision, which is built for CUDA. `campy-live` then stops at its start with `operator torchvision::nms does not exist`.
- **No GPU**, or a GPU that no line above is for (such as an AMD or Intel GPU on Windows), on Windows or Linux. It is the same line as Linux with an NVIDIA GPU: on Windows it installs PyTorch's build for the processor, and on Linux its CUDA build, a few GB, which runs on the processor too:
  ```
  pip install torch "sleap-nn>=0.3.5" opencv-python "PyQt5!=5.15.12"
  ```
  It works, but slowly: on 8 processor cores of a Windows 11 virtual machine, it tracked 37 of the 600 frames each camera recorded and skipped the rest (step 4 says why that is expected).

Optionally, `pip install numba` too, in this same `campy-live` environment: with 3D tracking, `campy-live` then runs the 3D step's busiest loops compiled, faster and with the same numbers ([Live tracking](live-tracking.md#two-python-environments)).

Last, install campy into it without its dependencies, so it doesn't need the camera drivers:
```
pip install --no-deps -e .
```

To check PyTorch:
```
python -c "import torch, torchvision; print(torch.__version__, torch.cuda.is_available())"
```
It prints PyTorch's version, then `True` with an NVIDIA or AMD GPU (`False` on a Mac, which campy-live checks differently, with no GPU, and with an AMD GPU on Windows; on Windows, the No GPU line's version ends in `+cpu`). `False` with an NVIDIA GPU, or with an AMD GPU on Linux, means PyTorch can't use it, and campy-live would track on the processor, slowly: check that you picked your computer's line above, and the GPU's driver. With an NVIDIA GPU, type `nvidia-smi`: it should print the GPU's name and its driver's version. If it isn't found, install the driver ([NVIDIA's drivers](https://www.nvidia.com/en-us/drivers/) on Windows, `sudo ubuntu-drivers install` on Ubuntu) and restart the computer. With an AMD GPU on Linux, the usual reason is that Ubuntu doesn't let your user use the GPU yet: type `sudo usermod -aG render,video $USER` (it asks for your password, which stays invisible as you type it), and restart the computer. A restart closes both terminals. Open one, type `conda activate campy-live` and then the check line again. For the other one, open a second terminal and type `conda activate campy`. An error here means torch and torchvision don't match ([When something goes wrong](#when-something-goes-wrong)).

On the Mac, installing both took 2–4 minutes, most of it downloading PyTorch. On the EVO-X2, with the AMD lines, it took 2½ minutes, 1½ of them downloading PyTorch, on the lab's fast network. On the Windows machine, with the NVIDIA lines, it took 5 minutes on a fast network, 3½ of them for PyTorch's line and sleap-nn's: PyTorch's CUDA build is a 2.8 GB download. On a slower connection the download takes longer.

## 2. Get the quickstart data (80 MB)

From the folder that holds your `campy` folder (not inside it: `cd ..` first), in either terminal (one opened anew after a restart is there already):

- **Mac and Linux**:
  ```
  curl -LO https://github.com/olinesn/campy/releases/download/v2.12.0/campy-quickstart-2.zip
  unzip campy-quickstart-2.zip
  cd campy-quickstart
  ```
- **Windows** (in Miniforge Prompt):
  ```
  curl.exe -LO https://github.com/olinesn/campy/releases/download/v2.12.0/campy-quickstart-2.zip
  tar -xf campy-quickstart-2.zip
  cd campy-quickstart
  ```

The folder holds:

| | |
|---|---|
| `Camera0/clip.mp4`, `Camera1/clip.mp4`, `Camera2/clip.mp4` | 20 s of five mice, filmed by three cameras at once (1280 × 1024, grey, 30 fps): Camera0 looks down from high up, Camera1 from halfway up, and Camera2 from low down, with a longer lens |
| `calibration.toml` | where the three cameras are, so the mice can be put together in 3D |
| `calibration.cage.json` | the cage: where the floor and walls are of the box the mice are in, in millimetres. campy-live sets aside any 3D position outside it ([The cage file](cage-file.md)) |
| `models/centroid`, `models/centered_instance` | a small two-part sleap-nn model fast enough to track live ([Models](models.md)) |
| `campy_config_quickstart.yaml` | campy's settings for the three emulated cameras |
| `README.txt` | what's in the folder |

![The three quickstart videos at the same moment, 10 seconds in: five white mice in a dark box with a grid on its floor and walls, seen from the same side at three heights: from high up, looking down on the floor; from halfway up; and from low down, through a longer lens that shows the box's back wall nearly straight on. The two wider lenses bend the box's edges. In Camera0's view, the shiny surface in front of the box mirrors the mice, so they seem to be more than five.](images/quickstart-cameras.jpg)

Run everything below from inside `campy-quickstart`, in both terminals: in the other one, `cd ../campy-quickstart`. (In a terminal you opened anew since step 1, after a restart say, type its `conda activate` line first, then `cd campy-quickstart`.)

## 3. Start campy-live

In the terminal with the **`campy-live`** environment active:
```
campy-live --cameras 3 --model sleap --centroid models/centroid --instance models/centered_instance --animals 5 --calibration calibration.toml
```
It loads the model, warms it up, lists a few defaults that changed in earlier versions of campy (nothing to do about them on a first run), and prints:
```
Waiting for the live feed of campy-live-0, campy-live-1, campy-live-2 (campy-acquire with liveFeed True)...
```
Leave it waiting. It took 12 s on the Mac. On Linux with an NVIDIA or AMD GPU, the first start also builds a faster, compiled copy of the model, which takes up to about 40 s once ([Live tracking](live-tracking.md#compiled-networks---engine-on-by-default-with-a-gpu)): 25 s in all on the EVO-X2. On Windows, the install lines above leave out the packages that build it, so campy-live says `--engine auto: neither TensorRT ... nor Triton ... is installed; so the networks run in torch`. That is expected here, and it still tracked every set of frames (one from each camera); the same Live tracking section shows how to add them. On the Windows machine's first start it took 43 s in the first run, 19 s of it before campy-live printed its first line, and 25 s and 23 s in two later runs. On an AMD GPU, a `MIOpen(HIP): Warning` line and a few `xnack 'Off' was requested` lines come first; they are harmless.

Starting it first means it tracks the recording from its first frame.

With the No GPU line, campy-live runs on the processor: it builds no compiled copy and prints no `--engine auto` message about one. It was waiting after 23 s on the Windows virtual machine.

**Optional, watch it live:** open a third terminal and type `conda activate campy-live`, then `campy-live-view` (from any folder), now, before step 4 (it needs a desktop, not a remote terminal). It shows each camera with the tracked mice drawn on it, and a 3D view ([live view](live-view.md#watching-it-live-campy-live-view)).

## 4. Record

In the terminal with the **`campy`** environment active, also inside `campy-quickstart`:
```
campy-acquire campy_config_quickstart.yaml
```
campy first lists a few defaults that changed, as campy-live did, then runs its launch check (one `WARN` about a missing encoder capacity table is expected: it only matters for real rigs), then prints `Recording into …/campy-quickstart/2026-10-23_14-05-09`, a new folder named by the date and time it started. It opens the three cameras, starts them together once all are ready, records for 20 seconds, and closes each camera's video. You should see `saved 600 frames at 30 fps` for each camera.

Meanwhile `campy-live` reports every 10 seconds, and when the recording ends:
```
Done, the recording ended: 489 sets (24.3/s), 111 skipped, 0 misaligned; latency p50 58.0 p99 77.4 max 149.1 ms; inference p50 40.1 p99 46.6 ms; to 3D p50 59.2 p99 79.0 ...
```
Those are a Mac's numbers (an M2 Pro). A *set* is one frame from each camera, taken at the same moment. campy-live always works on the newest set and skips any that arrive while it is busy, so it never falls behind. The Mac needs about 40 ms per set, so it tracked about four in five of the 30 sets a second. With this model and five mice, the test machines' NVIDIA and AMD GPUs tracked every set, or all but a handful, at 60 fps ([Hardware](hardware.md) has the measurements). The EVO-X2 tracked all of this one's: `600 sets (29.6/s), 0 skipped, 0 misaligned; latency p50 6.7 p99 14.8 max 24.8 ms`. So did the Windows machine's RTX 4000 Ada, without a compiled copy: `600 sets (29.6/s), 0 skipped, 0 misaligned; latency p50 8.6 p99 23.7 max 59.8 ms`. campy-live then stops by itself, and its terminal shows the prompt again. `0 misaligned` means every set's three frames were taken together.

![campy-live's last line from step 4, on the Windows virtual machine with an RTX 4000 Ada, with each part numbered. 1, 600 sets (29.6/s): a set is one frame from each camera, taken at the same moment; 20 s at 30 fps is 600 sets, and every one was tracked. 2, 0 skipped: sets that came while campy-live was busy with the one before, which it skips so it never falls behind; the Mac tracked 489 and skipped 111. 3, 0 misaligned: no set had frames that were not all taken at the same moment. 4, latency: from the last camera's frame reaching the computer until that set's body parts were found in each camera. 5, inference: the networks' time per set, which must stay under 33.3 ms at 30 fps, or 16.7 ms at 60 fps, for nothing to be skipped. 6, to 3D: as latency, but until the mice were put together in 3D. 7, 3D alone: the 3D step by itself, on the processor. p50 means half the sets took less, p99 all but 1 in 100, and max is the slowest set.](images/quickstart-done-line.svg)

On the processor (the No GPU line), most sets are skipped, and that is expected: the Windows virtual machine's 8 cores tracked `37 sets (2.1/s), 563 skipped, 0 misaligned; latency p50 477.5 p99 2288.3 max 3054.4 ms`, and in step 5 LUC3D shows those 37 sets, spread over the 20 s. That was one run on 8 cores of a fast processor: a laptop may track fewer.

The recording's folder now holds one folder per camera with its video (`emuclip.mp4`), its frame times and its settings. campy-live wrote its results into the folder it was started from, `campy-quickstart`: `campy-live_<date_time>.npy` and a `.json` summary. Its name is in campy-live's `Logging to` line, printed when the recording started, e.g. `Logging to campy-live_2026-10-23_14-05-11.npy.` (the last full stop ends the sentence; it isn't part of the name).


## 5. Open it in LUC3D

In the `campy-live` terminal, export the results into the recording's folder (put in your recording's folder name, from campy's `Recording into` line, and campy-live's file name, from its `Logging to` line). To copy a name from a terminal rather than type it, drag the mouse across the whole name (a double-click stops at the first `-`), press Ctrl+C, and paste it with Ctrl+V (in a Linux terminal, Ctrl+Shift+C and Ctrl+Shift+V; on a Mac, ⌘C and ⌘V). For the recording, copy only the folder's own name, its last part (like `2026-10-23_14-05-09`):
```
campy-live-export 2026-10-23_14-05-09 --log campy-live_2026-10-23_14-05-11.npy
```
It takes a few seconds, writes `campy-live.slp` into the recording's folder, and prints that folder's full path: it is the folder to pick in LUC3D below. (Its last line names another way, `Load Session Folder`, which opens the 2D alone. Use the steps below, which bring the 3D too.)

Then open [luc3d.sleap.ai](https://luc3d.sleap.ai) in Chrome or Edge (LUC3D needs their file access; in Brave it says how to turn it on). Ubuntu comes with Firefox only: install [Google Chrome](https://www.google.com/chrome/) first, by typing these two lines into one terminal: `curl -LO https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb`, then `sudo apt install ./google-chrome-stable_current_amd64.deb` (it asks for your password, which stays invisible as you type it).

1. **File ▸ Load SLP**, and pick `campy-live.slp` in the recording's folder.
2. LUC3D asks for the videos: click **Select Session Folder** and pick the recording's folder.

You'll see the three cameras with each mouse's body parts and its identity, the mice in 3D, and a timeline with one row per mouse and camera. LUC3D also shows a reprojection error (`Error:` at the bottom right, for the frame on screen): how far, in pixels, campy-live's 3D body parts land from the ones found in each camera when drawn back into that camera. It averaged 5.5 px over the frames of an earlier Windows run, on 20 December with the NVIDIA GPU's lines, and half of the frames were under 3.8 px.

The picture below also shows the cage in 3D: the box's floor in blue and the outline of its walls in orange. campy 2.13.0 and later put the cage into `campy-live.slp`. If you installed campy before 2.13.0 was released, you have 2.12.0 (`pip show campy` says which), and LUC3D shows the mice in 3D without the cage: nothing is wrong. The picture was made from that run of 20 December, exported again by 2.13.0's `campy-live-export`.

The timeline has gaps where a mouse wasn't found in a frame, and frames that campy-live skipped have no poses at all.

![LUC3D at luc3d.sleap.ai with the export of the Windows run of 20 December open, at frame 300 of 600. Across the top, the three camera views, Camera0, Camera1 and Camera2, with each mouse's body parts drawn on it in its own colour; to their right, the 3D view: the cage drawn as a blue floor with an orange outline of its walls, and the mice, small at this distance, on its floor. Below, the timeline: for each camera a row per mouse, animal 0 to animal 4, coloured where that mouse was tracked; some rows have long gaps where that mouse wasn't found. At the bottom, the time 00:09.967 of 00:20.000 and the status line: SLP loaded (1 session(s), 12 nodes, 600 labeled frames, 3 views), and Triangulated: 600.](images/quickstart-luc3d.png)

## Your own camera

To record a real camera instead, install its maker's software into the `campy` environment ([Installation](install.md#installation), step 3), then copy `campy_config_quickstart.yaml` and change the camera lines. For one FLIR camera, running at its own pace (no trigger):
```
numCams: 1
cameraMake: "flir"
cameraNames: ["Camera0"]
cameraTrigger: "None"
cameraExposureTimeInUs: 1500
cameraGain: 0
```
Delete `videoFilename`, or set it to the video's name (`0.mp4`). Set `videoFolder` to where recordings should go. For a Basler camera, `cameraMake: "basler"` with `cameraSettings` pointing to a `.pfs` file saved from Pylon Viewer (`configs/mono8.pfs` is an example). [Configuration](configs.md#configuration) and `campy-acquire --help` list every setting, and `configs/` has examples for more cameras, GPU encoders and triggers.

The quickstart model was trained on about 1,000 frames of three mice from several camera angles ([Models](models.md#how-they-were-trained)), so expect it to do worse on a rig with other lighting, cameras or animals. The same page explains how to train a small model that keeps up live. With one camera, run `campy-live --cameras 1 --model sleap --centroid <folder> --instance <folder>` without `--calibration`: you get 2D poses, and LUC3D opens them with File ▸ Load Session Folder.

## When something goes wrong

- **`campy-live` keeps waiting** after the recording started: `liveFeed: True` must be in the config (or `--liveFeed True` on the command line), and both programs must run on the same computer.
- **Every set "misaligned"**: the cameras' frames came at different moments. With emulated cameras this means a very busy computer; close other programs.
- **`campy-live-export` says "the log's frames are not this recording's"**: the log is from another recording. Use the `.npy` that campy-live wrote during this one.
- **`campy-live` stops at its start with `RuntimeError: operator torchvision::nms does not exist`**: torch and torchvision don't match, usually because torch came from PyTorch's own site and torchvision from PyPI. Make the tracking environment again: `conda deactivate`, then `conda env remove -n campy-live`, and answer each of its questions with `y` and Enter (Enter alone means no to one of them). Then open a new terminal and type step 1's tracking-environment lines for your computer again, from the first one, `cd campy`.

[Troubleshooting](troubleshooting.md) covers more.
