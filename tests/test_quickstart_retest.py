"""tools/quickstart_retest: the Quickstart's commands, read from docs/quickstart.md itself, so a re-test runs the
page as written. These tests read the real page: a change to it that the re-test can no longer follow fails here."""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(REPO, "tools", "quickstart_retest")
PAGE = os.path.join(REPO, "docs", "quickstart.md")
sys.path.insert(0, TOOL)

import quickstart_commands as qc  # noqa: E402


def Page():
	with open(PAGE, encoding="utf-8") as f:
		return f.read()


@pytest.mark.parametrize("platform", sorted(qc.PLATFORMS))
def test_every_step_is_found_on_the_real_page(platform):
	c = qc.Commands(Page(), platform)
	assert c["recording_env"][0].startswith("conda create -n campy ")
	assert "git clone -b master https://github.com/olinesn/campy.git" in c["recording_env"]
	assert c["recording_env"][-1] == "pip install -e ."
	assert c["tracking_env"] == ["conda create -n campy-live python=3.12 -c conda-forge", "conda activate campy-live"]
	assert any("sleap-nn" in line for line in c["torch"])
	assert c["numba"] == ["pip install numba"]
	assert c["campy_nodeps"] == ["pip install --no-deps -e ."]
	assert len(c["check"]) == 1 and c["check"][0].startswith("python -c ") and "torchvision" in c["check"][0]
	assert c["data"][0].startswith("curl -LO https://github.com/olinesn/campy/releases/download/")
	assert c["data"][-1] == "cd campy-quickstart"
	assert c["live"][0].startswith("campy-live --cameras 3 ")
	assert c["acquire"] == ["campy-acquire campy_config_quickstart.yaml"]
	assert c["export"] == ["campy-live-export {recording} --log {log}"]
	# Nothing of the prose or the fences leaks into a command
	for lines in c.values():
		for line in lines:
			assert "```" not in line and not line.startswith(" ") and line.strip() == line


def test_torch_comes_with_its_torchvision_where_it_comes_from_pytorchs_index():
	# The Quickstart broke on 20 December 2026 when torch came from PyTorch's ROCm index alone and sleap-nn then
	# brought PyPI's CUDA torchvision (pull request 762): a line with --index-url installs torchvision with torch
	for platform in qc.PLATFORMS:
		for line in qc.Commands(Page(), platform)["torch"]:
			if "--index-url" in line:
				assert re.search(r"\btorch\b", line) and "torchvision" in line, (platform, line)


def test_the_amd_and_nvidia_lines_differ():
	amd, nvidia = (qc.Commands(Page(), p)["torch"] for p in ("linux-amd", "linux-nvidia"))
	assert any("rocm" in line for line in amd)
	assert not any("rocm" in line for line in nvidia)


PAGE_PARTS = """# Quickstart
## 1. Install campy
**The recording environment**, on every system:
```
conda create -n campy python=3.12
```
**The tracking environment.** In a new terminal:
```
conda create -n campy-live python=3.12 -c conda-forge
conda activate campy-live
```
- **Mac**:
  ```
  pip install torch "sleap-nn>=0.3.5"
  ```
- **Linux, NVIDIA GPU**: from PyPI:
  ```
  pip install torch "sleap-nn>=0.3.5" opencv-python
  ```
- **Linux, AMD GPU**: as the Linux NVIDIA line.

Optionally, `pip install numba` too.

Last, install campy into it:
```
pip install --no-deps -e .
```
To check PyTorch:
```
python -c "import torch"
```
## 2. Get the data
- **Mac and Linux**:
  ```
  curl -LO https://example.org/q.zip
  ```
## 3. Start campy-live
In the terminal with campy-live:
```
campy-live --cameras 3
```
## 4. Record
In the terminal with campy:
```
campy-acquire q.yaml
```
## 5. Open it
In the `campy-live` terminal, export the results:
```
campy-live-export 2026-10-23_14-05-09 --log campy-live_2026-10-23_14-05-11.npy
```
"""


def test_a_bullet_without_a_block_takes_the_line_it_names():
	c = qc.Commands(PAGE_PARTS, "linux-amd")
	assert c["torch"] == ['pip install torch "sleap-nn>=0.3.5" opencv-python']
	assert qc.Commands(PAGE_PARTS, "mac")["torch"] == ['pip install torch "sleap-nn>=0.3.5"']


@pytest.mark.parametrize("cut, said", [
	("## 4. Record", "'## 4. ...'"),
	("- **Linux, NVIDIA GPU**", "Linux, NVIDIA GPU"),
	("To check PyTorch", "To check PyTorch"),
	("`pip install numba`", "pip install numba"),
])
def test_a_missing_part_is_named(cut, said):
	with pytest.raises(qc.PageError, match=re.escape(said)):
		qc.Commands(PAGE_PARTS.replace(cut, "Something else"), "linux-nvidia")


def test_an_export_of_another_shape_is_refused():
	page = PAGE_PARTS.replace("--log campy-live_2026-10-23_14-05-11.npy", "campy-live_2026-10-23_14-05-11.npy")
	with pytest.raises(qc.PageError, match="not 'campy-live-export <recording> --log <file>'"):
		qc.Commands(page, "linux-nvidia")


def test_the_command_line_prints_a_block_and_says_what_is_missing(tmp_path):
	cli = [sys.executable, os.path.join(TOOL, "quickstart_commands.py")]
	out = subprocess.run(cli + [PAGE, "--platform", "linux-amd", "--block", "acquire"], capture_output=True, text=True)
	assert out.returncode == 0 and out.stdout == "campy-acquire campy_config_quickstart.yaml\n"
	whole = subprocess.run(cli + [PAGE, "--platform", "linux-nvidia"], capture_output=True, text=True)
	assert json.loads(whole.stdout)["acquire"] == ["campy-acquire campy_config_quickstart.yaml"]
	bad = tmp_path / "q.md"
	bad.write_text(PAGE_PARTS.replace("## 3. Start campy-live", "## Three"))
	out = subprocess.run(cli + [str(bad), "--platform", "mac"], capture_output=True, text=True)
	assert out.returncode == 2 and "no heading '## 3. ...'" in out.stderr


def test_the_runner_asks_only_for_blocks_the_page_has():
	with open(os.path.join(TOOL, "run.sh"), encoding="utf-8") as f:
		script = f.read()
	asked = set(re.findall(r"^\s*run \S+ \d+ (\w+)", script, re.M)) | set(re.findall(r"block (\w+)\)", script))
	assert asked and asked <= set(qc.Commands(Page(), "linux-amd")), asked - set(qc.Commands(Page(), "linux-amd"))


def test_the_runner_reads_the_lines_campy_prints():
	# run.sh finds step 5's two names in what campy-acquire and campy-live print; their real Say() lines
	with open(os.path.join(REPO, "campy", "campy.py"), encoding="utf-8") as f:
		assert 'Say("Recording into {}".format(folder))' in f.read()
	with open(os.path.join(REPO, "campy", "live.py"), encoding="utf-8") as f:
		assert 'Say("Logging to {}.npy.".format(out))' in f.read()
	if shutil.which("sed") is None or os.name == "nt":
		pytest.skip("needs sed")
	with open(os.path.join(TOOL, "run.sh"), encoding="utf-8") as f:
		script = f.read()
	# The runner's two sed expressions, in order: the recording's folder, then campy-live's log
	exprs = re.findall(r"sed -n '(s/[^']*)'", script)
	assert len(exprs) == 2, exprs
	for expr, printed, name in zip(exprs,
			("Recording into /a/b/campy-quickstart/2026-12-20_12-08-58", "[12:08:59] Logging to campy-live_2026-12-20_12-08-59.npy."),
			("2026-12-20_12-08-58", "campy-live_2026-12-20_12-08-59.npy")):
		out = subprocess.run(["sed", "-n", expr], input=printed + "\n", capture_output=True, text=True).stdout.strip()
		assert out == name, (expr, out)


@pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="needs bash")
def test_the_runner_is_valid_bash_and_refuses_bad_arguments(tmp_path):
	run = os.path.join(TOOL, "run.sh")
	assert subprocess.run(["bash", "-n", run]).returncode == 0
	out = subprocess.run(["bash", run, "--platform", "mac", "--scratch", str(tmp_path)], capture_output=True, text=True)
	assert out.returncode == 2 and "linux-amd or linux-nvidia" in out.stderr
	out = subprocess.run(["bash", run, "--platform", "linux-amd"], capture_output=True, text=True)
	assert out.returncode == 2 and "--scratch" in out.stderr
