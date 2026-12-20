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
	if platform.startswith("windows"):
		# Windows has its own download lines: cmd and PowerShell have curl.exe and tar, not unzip
		assert c["data"][0].startswith("curl.exe -LO https://github.com/olinesn/campy/releases/download/")
		assert c["data"][1].startswith("tar -xf ")
	else:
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


def test_windows_readers_type_into_miniforge_prompt():
	# Re-tested on Windows on 20 December 2026: the page never said which terminal to use there, and its step 2 sent
	# Windows readers to PowerShell, which doesn't know `conda`. Every command runs in Miniforge Prompt (cmd.exe).
	page = Page()
	assert "**Miniforge Prompt**" in qc.Bullet(qc.Section(page, 1), "Windows")
	download = qc.Bullet(qc.Section(page, 2), "Windows").splitlines()[0]
	assert "Miniforge Prompt" in download and "PowerShell" not in download, download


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


# torch_check.py: each platform's PyTorch lines resolved in turn, then torch's and torchvision's builds compared. The
# real resolver is uv over the network (the weekly workflow quickstart-torch.yml runs it); these tests give it a
# stand-in that answers as the indexes did on 20 December 2026.
import torch_check as tc  # noqa: E402

PYPI_NOW = {"torch": "2.16.0", "torchvision": "0.29.2", "sleap-nn": "0.3.5", "numpy": "2.3.0"}
INDEXES = {
	"https://download.pytorch.org/whl/rocm7.14": {"torch": "2.14.1+rocm7.14", "torchvision": "0.29.2+rocm7.14"},
	"https://download.pytorch.org/whl/rocm10.2": {"torch": "2.16.0+rocm10.2", "torchvision": "0.29.2+rocm10.0"},
	"https://download.pytorch.org/whl/cu128": {"torch": "2.11.0+cu128", "torchvision": "0.26.0+cu128"},
}


def FakeCompile(calls):
	def Compile(reqs, constraints, index, platform):
		calls.append((reqs, dict(constraints), index, platform))
		have = INDEXES.get(index, PYPI_NOW)
		names = [re.match(r"[A-Za-z0-9_.-]+", r).group(0).lower() for r in reqs]
		if "sleap-nn" in names:      # sleap-nn needs torch and torchvision
			names += ["torch", "torchvision", "numpy"]
		got = {}
		for n in names:
			if n in constraints:      # what an earlier line installed stays, by its public version
				got[n] = constraints[n].split("+")[0]
			elif n in have:
				got[n] = have[n]
		return got
	return Compile


@pytest.mark.parametrize("platform", sorted(qc.PLATFORMS))
def test_torch_check_passes_every_platform_of_the_real_page(platform):
	calls = []
	ok, message = tc.Check(Page(), platform, FakeCompile(calls))
	assert ok, message
	assert len(calls) == len(qc.Commands(Page(), platform)["torch"])
	assert {c[3] for c in calls} == {platform}


def test_torch_check_keeps_what_the_first_line_installed():
	calls = []
	got = tc.Installed(qc.Commands(Page(), "linux-amd")["torch"], "linux-amd", FakeCompile(calls))
	assert got["torch"] == "2.14.1+rocm7.14" and got["torchvision"] == "0.29.2+rocm7.14"
	assert calls[0][2] == "https://download.pytorch.org/whl/rocm7.14" and calls[0][1] == {}
	# The sleap-nn line comes from PyPI, with the ROCm pair held as it is
	assert calls[1][2] is None and calls[1][1]["torch"] == "2.14.1+rocm7.14"


def test_torch_check_fails_torch_alone_from_the_rocm_index():
	# What broke the Quickstart: pytorch.org's ROCm line installs torch alone, and sleap-nn then brings PyPI's torchvision
	page = Page().replace('pip install "torch==2.14.*" "torchvision==0.29.*" --index-url https://download.pytorch.org/whl/rocm7.14',
		"pip install torch --index-url https://download.pytorch.org/whl/rocm10.2")
	assert page != Page()
	ok, message = tc.Check(page, "linux-amd", FakeCompile([]))
	assert not ok and "torch 2.16.0+rocm10.2, torchvision 0.29.2" in message and "rocm and PyPI's" in message


def test_torch_check_takes_rocm_pairs_with_different_minor_tags():
	assert tc.Build("2.16.0+rocm10.2") == tc.Build("0.29.2+rocm10.0") == "rocm"
	assert tc.Build("2.11.0+cu128") == "cu" and tc.Build("2.16.0") == "" and tc.Build("2.16.0+cpu") == "cpu"


def test_torch_check_reads_pip_lines_and_refuses_what_it_doesnt_know():
	assert tc.PipLine('pip install "torch==2.14.*" torchvision --index-url https://x/y') == (["torch==2.14.*", "torchvision"], "https://x/y")
	assert tc.PipLine("pip install numba") == (["numba"], None)
	with pytest.raises(qc.PageError, match="not a `pip install` line"):
		tc.PipLine("conda install torch")
	with pytest.raises(qc.PageError, match="--extra-index-url"):
		tc.PipLine("pip install torch --extra-index-url https://x/y")


def test_torch_check_reads_uv_compile_output():
	# uv pip compile --no-header --no-annotate, as it printed for the AMD line on 20 December 2026
	text = "filelock==3.20.0\ntorch==2.14.1+rocm7.14\ntorchvision==0.29.2+rocm7.14\nPyQt5_sip==12.17.0\n"
	assert tc.ParseCompiled(text) == {"filelock": "3.20.0", "torch": "2.14.1+rocm7.14",
		"torchvision": "0.29.2+rocm7.14", "pyqt5-sip": "12.17.0"}


@pytest.mark.skipif(shutil.which("uv") is None or not os.environ.get("CAMPY_NETWORK_TESTS"),
	reason="needs uv and the network (CAMPY_NETWORK_TESTS=1)")
def test_torch_check_with_real_uv():
	ok, message = tc.Check(Page(), "linux-amd")
	assert ok, message
