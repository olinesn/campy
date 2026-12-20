# Re-testing the Quickstart

These scripts run [the Quickstart](../../docs/quickstart.md) as a newcomer would: a new Miniforge and an empty home folder, then steps 1 to 5. They take the commands from the page itself, so they test what the page says, not a copy of it. Re-test the page right after each release reaches `master` (the page clones `-b master`, so a run before the release would test the previous release), and after any change to its install lines. Then update its "Tested on" line from the result in a docs pull request.

- **`quickstart_commands.py`** reads `docs/quickstart.md` and prints each step's commands for one platform: `mac`, `windows-nvidia`, `linux-nvidia` or `linux-amd`. It needs only Python's standard library. If the page loses a heading, bullet or code block it relies on, it stops and names what is missing. `tests/test_quickstart_retest.py` runs it on the real page in CI, so a page change it can no longer follow fails there.
- **`run.sh`** runs steps 1 to 5 on Linux for `linux-amd` or `linux-nvidia`, the latter also being the "No GPU" line. Everything goes into one scratch folder: Miniforge, the home folder (so `~/.campy` and pip's cache are new and the computer's own are untouched), campy's clone, the data and the recording. Each step has a hang limit and its own log in `<scratch>/logs`, and `<scratch>/steps.txt` gives each step's exit code and seconds.
- **`luc3d_check.mjs`** does step 5's LUC3D part in a headless Chromium. It opens [luc3d.sleap.ai](https://luc3d.sleap.ai), loads `campy-live.slp` with File ▸ Load SLP, picks the recording's folder with Select Session Folder, and checks that the load finishes with one view and one video per camera. It needs Playwright: LUC3D's own `tests/e2e` folder has it after `npm install` there. It drives LUC3D's page by its menu ids and its `window.__lucid` state, so a LUC3D release can break it: it was last checked against LUC3D v1.0.6, on 20 December 2026.
- **`torch_check.py`** checks, without installing anything, that each platform's PyTorch lines still give a torch and a torchvision of the same build. It resolves the lines one after the other with `uv pip compile`, as pip would install them, and compares the builds: PyPI's, CUDA (`cu…`), ROCm (`rocm…`) or CPU. A torch from PyTorch's ROCm index with PyPI's torchvision is what broke the AMD line in December 2026. It needs uv and the network, but no GPU, and takes a few seconds. The workflow `.github/workflows/quickstart-torch.yml` runs it every Monday, and on pull requests that change the page or these scripts. When it fails, the page's step 1 needs a new line, tried on a real machine with `run.sh`.

```
python3 tools/quickstart_retest/torch_check.py docs/quickstart.md
tools/quickstart_retest/run.sh --platform linux-amd --scratch /data/qs-retest
PLAYWRIGHT_DIR=<luc3d>/tests/e2e node tools/quickstart_retest/luc3d_check.mjs "$(cat /data/qs-retest/recording.txt)"
rm -rf /data/qs-retest
```

**Size and time.** On the GMKtec EVO-X2 on 20 December 2026, `run.sh --platform linux-amd` took 193 s from nothing to the export, on a fast network: 112 s of it installing PyTorch's ROCm build, which is about 9 GB to download. The scratch folder came to 31 GB: delete it afterwards. `luc3d_check.mjs` then took 6 s on a Mac.

**On a shared computer** that runs timing tests, set `QS_GUARD` to a script that, when sourced, takes the computer's lock and runs `run.sh` under it. rig-lock's `rig_guard.sh` does this ([Timing tests on a shared machine](../../docs/development.md#timing-tests-on-a-shared-machine)):
```
QS_GUARD=~/sleap-bench/rig_guard.sh RIG_OWNER=<you> RIG_TAG=qs tools/quickstart_retest/run.sh --platform linux-amd --scratch ...
```

**What it doesn't do.**
- `run.sh` doesn't run the Mac and Windows commands. `torch_check.py` resolves their PyTorch lines, but nothing here installs them. The Windows commands were last run by hand on 20 December 2026, typed into a new Miniforge's Miniforge Prompt, with `quickstart_commands.py --platform windows-nvidia` giving the lines, Windows' own download lines included.
- The optional `campy-live-view` step needs a desktop, so it isn't run.
- The clone is `git clone -b master`, as the page says, so it tests the released campy against the page you give it with `--page`.
