# Re-testing the Quickstart

These scripts run [the Quickstart](../../docs/quickstart.md) as a newcomer would: a new Miniforge and an empty home folder, then steps 1 to 5. They take the commands from the page itself, so they test what the page says, not a copy of it. Re-test the page right after each release reaches `master` (the page clones `-b master`, so a run before the release would test the previous release), and after any change to its install lines. Then update its "Tested on" line from the result in a docs pull request.

- **`quickstart_commands.py`** reads `docs/quickstart.md` and prints each step's commands for one platform: `mac`, `windows-nvidia`, `windows-cpu` (the "No GPU" line, with Windows' download lines), `linux-nvidia` (also Linux's "No GPU" line) or `linux-amd`. It needs only Python's standard library. If the page loses a heading, bullet or code block it relies on, it stops and names what is missing. `tests/test_quickstart_retest.py` runs it on the real page in CI, so a page change it can no longer follow fails there.
- **`run.sh`** runs steps 1 to 5 on Linux for `linux-amd` or `linux-nvidia` (the latter also being the "No GPU" line), or on a Mac with Apple silicon for `mac`. It refuses a platform of the other system. On a Mac it installs Miniforge's MacOSX installer, and stands in for `timeout`, which macOS lacks, with perl's `alarm`. Everything goes into one scratch folder: Miniforge, the home folder (so `~/.campy` and pip's cache are new and the computer's own are untouched), campy's clone, the data and the recording. Each step has a hang limit and its own log in `<scratch>/logs`, and `<scratch>/steps.txt` gives each step's exit code and seconds.
- **`run_windows.ps1`** does the same on Windows, for `-Platform windows-nvidia` (the default) or `windows-cpu`. It installs a new Miniforge silently into the scratch folder (for "Just Me", without shortcuts, PATH, registry or "default Python"), gives the run a new home folder (`USERPROFILE`, `HOME`, `APPDATA`, `LOCALAPPDATA` and `TEMP`, so the computer's own conda, pip cache, `~/.campy` and git settings are untouched), and opens two "terminals" as the Miniforge Prompt shortcut opens one: `cmd.exe /K <miniforge>\Scripts\activate.bat <miniforge>`, in the home folder. It types the page's lines into them one at a time, as a newcomer does, and answers conda's `Proceed ([y]/n)?` with `y` only once conda asks. Terminal A gets the recording environment and runs step 4, terminal B the tracking environment and steps 3 and 5. Logs go to `<scratch>\logs`: `progress.txt`, each terminal's whole output (`term-A.log`, `term-B.log`), and `steps.tsv`, one line per line typed with its exit code (or `HUNG`) and seconds. The new Miniforge's own Python reads the page with `quickstart_commands.py`, so the computer needs no Python of its own; `-Commands` takes its JSON made elsewhere instead.
- **`qs_terminal.ps1`** is `run_windows.ps1`'s terminals: how a line is typed and waited for (an `echo QSMARK-… rc=%ERRORLEVEL%` after it), each line's hang limit, and reading campy's `Recording into` and `Logging to` lines. `tests/test_quickstart_retest.py` drives it on Windows CI with a stand-in `activate.bat` and `conda`.
- **`luc3d_check.mjs`** does step 5's LUC3D part in a headless Chromium. It opens [luc3d.sleap.ai](https://luc3d.sleap.ai), loads `campy-live.slp` with File ▸ Load SLP, picks the recording's folder with Select Session Folder, and checks that the load finishes with one view and one video per camera. It needs Playwright: LUC3D's own `tests/e2e` folder has it after `npm install` there. It drives LUC3D's page by its menu ids and its `window.__lucid` state, so a LUC3D release can break it: it was last checked against LUC3D v1.0.6, on 20 December 2026.
- **`torch_check.py`** checks, without installing anything, that each platform's PyTorch lines still give a torch and a torchvision of the same build. It resolves the lines one after the other with `uv pip compile`, as pip would install them, and compares the builds: PyPI's, CUDA (`cu…`), ROCm (`rocm…`) or CPU. A torch from PyTorch's ROCm index with PyPI's torchvision is what broke the AMD line in December 2026. It needs uv and the network, but no GPU, and takes a few seconds. The workflow `.github/workflows/quickstart-torch.yml` runs it every Monday, and on pull requests that change the page or these scripts. When it fails, the page's step 1 needs a new line, tried on a real machine with `run.sh`.

```
python3 tools/quickstart_retest/torch_check.py docs/quickstart.md
tools/quickstart_retest/run.sh --platform linux-amd --scratch /data/qs-retest
PLAYWRIGHT_DIR=<luc3d>/tests/e2e node tools/quickstart_retest/luc3d_check.mjs "$(cat /data/qs-retest/recording.txt)"
rm -rf /data/qs-retest
```
On Windows, in a PowerShell (not as administrator), from campy's folder:
```
powershell -NoProfile -ExecutionPolicy Bypass -File tools\quickstart_retest\run_windows.ps1 -Scratch D:\qs-retest
Remove-Item -Recurse -Force D:\qs-retest
```
The scratch path can't have a space (Miniforge refuses those). `luc3d_check.mjs` takes the folder in `D:\qs-retest\recording.txt`: run it there if the computer has LUC3D's `tests/e2e`, or copy the recording's folder (about 90 MB) to one that has.

**Size and time.** On 20 December 2026, with campy 2.12.0 and the quickstart data's version 2 (`campy-quickstart-2.zip`), each from nothing to the export:
- the GMKtec EVO-X2, `run.sh --platform linux-amd`: about 3½ minutes on a fast network, 125 s of it installing PyTorch's ROCm build, which is about 9 GB to download. The scratch folder came to 31 GB: delete it afterwards. `luc3d_check.mjs` then took 6 s on a Mac.
- a Windows 11 virtual machine with an RTX 4000 Ada (8 cores of an i9-14900), `run_windows.ps1`: 7 minutes, 36 s of it Miniforge's installer, 4 minutes PyTorch's CUDA build (a 2.8 GB download) and sleap-nn, 22 s for campy-live to start. Windows' own background work ran beside it, so take these as rough. The scratch folder came to 11.5 GB. With `-Platform windows-cpu`, 5½ minutes and a 5.4 GB scratch folder, and campy-live tracked 37 of the 600 sets on the processor.
- a Mac with an M2 Pro, `run.sh --platform mac`: 19 minutes on a slow network (8½ of them PyTorch and sleap-nn, 4 the recording environment), 62 s for campy-live to start. Other work ran beside it. The scratch folder came to 4 GB.

On 21 December 2026, with campy 2.13.0 just released, the same two runs from `master`: the GMKtec EVO-X2 took 196 s (PyTorch's ROCm build 114 s, 26 s for campy-live to start), and the Windows 11 virtual machine 398 s (PyTorch's CUDA build 98 s, sleap-nn 98 s, 21 s for campy-live to start; the security software ran beside it, so take these as rough). `luc3d_check.mjs` passed on both exports, and LUC3D drew the cage in 3D.

On 27 December 2026, with campy 2.13.1 just released, again from `master`: the GMKtec EVO-X2 took 207 s (PyTorch's ROCm build 121 s, 25 s for campy-live to start), and the Windows 11 virtual machine 444 s (PyTorch's CUDA build 99 s, sleap-nn 107 s, 27 s for campy-live to start; other programs' load ran beside it, so take these as rough). Both tracked all 600 sets, and pip chose PyQt5 5.15.13. `luc3d_check.mjs` passed on both exports, and its screenshots show the cage in 3D.

On 28 December 2026, with campy 2.14.0 just released, again from `master`: the GMKtec EVO-X2 took 195 s (PyTorch's ROCm build 112 s, 25 s for campy-live to start), and the Windows 11 virtual machine 429 s (PyTorch's CUDA build 106 s, sleap-nn 108 s, 25 s for campy-live to start; other programs' load ran beside it, so take these as rough). Both tracked all 600 sets. `luc3d_check.mjs` passed on both exports, and its screenshot of the EVO-X2's shows the cage in 3D.

**On a shared computer** that runs timing tests, set `QS_GUARD` to a script that, when sourced, takes the computer's lock and runs `run.sh` under it. rig-lock's `rig_guard.sh` does this ([Timing tests on a shared machine](../../docs/development.md#timing-tests-on-a-shared-machine)):
```
QS_GUARD=~/sleap-bench/rig_guard.sh RIG_OWNER=<you> RIG_TAG=qs tools/quickstart_retest/run.sh --platform linux-amd --scratch ...
```
`run_windows.ps1` takes `-Guard` (or `QS_GUARD`) the same way: rig-lock's `rig_guard.ps1`, dot-sourced first with the script's own arguments. Set `RIG_TAG`, since the guard otherwise names the run after the first argument, `-Scratch`:
```
$env:RIG_OWNER = '<you>'; $env:RIG_TAG = 'qs-win'
powershell -NoProfile -ExecutionPolicy Bypass -File tools\quickstart_retest\run_windows.ps1 -Scratch D:\qs-retest -Guard <folder>\rig_guard.ps1
```

**What it doesn't do.**
- On a Mac, `run.sh` types the page's lines into one shell, as on Linux, not into two Terminal windows.
- `run_windows.ps1` doesn't run Miniforge's and git's graphical installers as a reader does, clicking through them: Miniforge's is run silently, and git must be installed already. Its terminals are `cmd.exe`s fed through a pipe, not a console window, so a program that behaves differently in a console isn't seen as a reader would see it.
- The optional `campy-live-view` step needs a desktop, so it isn't run.
- The clone is `git clone -b master`, as the page says, so it tests the released campy against the page you give it with `--page`.
