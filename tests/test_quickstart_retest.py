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
	assert c["tracking_env"] == ["cd campy", "conda create -n campy-live python=3.12 -c conda-forge",
		"conda activate campy-live"]
	assert any("sleap-nn" in line for line in c["torch"])
	assert c["numba"] == ["pip install numba"]
	assert c["campy_nodeps"] == ["pip install -e ../LUC3D-LIVE/packages/feeds", "pip install --no-deps -e .",
		"pip install --no-deps -e ../LUC3D-LIVE -e ../LUC3D-LIVE/modules/pose", "luc3d-live register"]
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


def test_windows_readers_without_an_nvidia_gpu_have_a_line_and_can_tell_which_they_need():
	# The naive-reader check of 20 December 2026: the page gave Windows only an NVIDIA line, didn't say how to tell
	# which GPU a computer has, and its "No GPU" bullet ("as the Linux NVIDIA line") didn't say it was for Windows too
	page = Page()
	s1 = qc.Section(page, 1)
	assert "Task Manager" in s1 and "**Performance**" in s1
	# lspci lists the EVO-X2's Radeon 8060S as a "Display controller", not VGA or 3D
	assert 'lspci | grep -i -E "vga|3d|display"' in s1
	no_gpu = qc.Bullet(s1, "No GPU")
	assert "Windows" in no_gpu and "processor" in no_gpu, no_gpu
	cpu, nvidia, linux = (qc.Commands(page, p) for p in ("windows-cpu", "windows-nvidia", "linux-nvidia"))
	# The No GPU bullet prints its own copy of the Linux NVIDIA line: the two must stay the same
	assert cpu["torch"] == linux["torch"] and not any("--index-url" in line for line in cpu["torch"])
	assert cpu["data"] == nvidia["data"] and cpu["data"][0].startswith("curl.exe ")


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
	for platform in ("linux-amd", "mac"):
		assert asked and asked <= set(qc.Commands(Page(), platform)), (platform, asked - set(qc.Commands(Page(), platform)))


def test_the_runner_reads_the_lines_campy_prints():
	# run.sh finds step 5's two names in what campy-acquire and campy-live print; their real Say() lines
	with open(os.path.join(REPO, "campy", "campy.py"), encoding="utf-8") as f:
		assert 'Say("Recording into {}".format(folder))' in f.read()
	from luc3d_live_pose import live # campy-live is LUC3D-LIVE's
	with open(live.__file__, encoding="utf-8") as f:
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
	out = subprocess.run(["bash", run, "--platform", "windows-nvidia", "--scratch", str(tmp_path)], capture_output=True, text=True)
	assert out.returncode == 2 and "linux-amd, linux-nvidia or mac" in out.stderr
	# each platform runs only where it is: a Mac's run on Linux, or a Linux one on a Mac, stops before anything
	other = "linux-amd" if sys.platform == "darwin" else "mac"
	out = subprocess.run(["bash", run, "--platform", other, "--scratch", str(tmp_path)], capture_output=True, text=True)
	assert out.returncode == 2 and "runs on" in out.stderr and not os.listdir(tmp_path)
	here = "mac" if sys.platform == "darwin" else "linux-amd"
	out = subprocess.run(["bash", run, "--platform", here], capture_output=True, text=True)
	assert out.returncode == 2 and "--scratch" in out.stderr


@pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None or shutil.which("perl") is None, reason="needs bash and perl")
def test_the_runners_own_timeout_stops_a_step_and_keeps_its_arguments():
	# macOS has no timeout(1), so run.sh makes one from perl: it must stop a step past its limit, pass on the step's
	# own exit code, and keep each argument whole, as the page's quoted lines need (pip install "sleap-nn>=0.3.5")
	shim = re.search(r"^\ttimeout\(\) \{.*\}$", Text(os.path.join(TOOL, "run.sh")), re.M)
	assert shim, "run.sh lost its timeout() for macOS"
	# and its own PATH keeps /sbin, where macOS has md5, which Miniforge's Mac installer runs (its first Mac run
	# stopped there on 20 December 2026: "md5: command not found")
	path = re.search(r"^export PATH=(\S+)", Text(os.path.join(TOOL, "run.sh")), re.M).group(1).split(":")
	assert "/sbin" in path and "/usr/bin" in path, path
	script = shim.group(0).strip() + """
timeout 1 sleep 5; echo "slow $?"
timeout 5 sh -c 'exit 3'; echo "rc $?"
timeout 5 printf '%s|' "sleap-nn>=0.3.5" "a b"; echo
"""
	out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
	assert out.stdout.splitlines() == ["slow 142", "rc 3", "sleap-nn>=0.3.5|a b|"], out


# run_windows.ps1: the same re-test on Windows, typed into two Miniforge Prompts (cmd.exe) by qs_terminal.ps1
WIN_RUN = os.path.join(TOOL, "run_windows.ps1")
WIN_LIB = os.path.join(TOOL, "qs_terminal.ps1")
PWSH = shutil.which("pwsh") or (shutil.which("powershell") if os.name == "nt" else None)


def Text(path):
	with open(path, encoding="utf-8") as f:
		return f.read()


def test_the_windows_runner_runs_every_block_the_page_has_and_no_other():
	asked = set(re.findall(r"\$C\.(\w+)", Text(WIN_RUN)))
	assert asked == set(qc.Commands(Page(), "windows-nvidia")), asked ^ set(qc.Commands(Page(), "windows-nvidia"))


def test_the_windows_runners_own_lines_are_the_pages():
	# Two lines the runner types that are in the page's prose, not in a block: step 2's way out of campy and the other
	# terminal's way into the data. The second terminal's way into campy is its block's first line (the naive-reader
	# check of 20 December 2026 found it only in the prose), so both runners start that terminal in the home folder.
	page = Page()
	typed = set(re.findall(r"Type-Line \$\w \S+ '([^']+)'", Text(WIN_RUN)))
	assert typed == {"conda --version", "cd ..", "cd ../campy-quickstart"}, typed
	assert "It starts in your home folder, where you cloned campy above" in qc.Section(page, 1)
	for platform in qc.PLATFORMS:
		assert qc.Commands(page, platform)["tracking_env"][0] == "cd campy", platform
	assert 'cd "$HOME" || exit 12' in Text(os.path.join(os.path.dirname(WIN_RUN), "run.sh"))
	assert "not inside it: `cd ..` first" in qc.Section(page, 2)
	assert "in the other one, `cd ../campy-quickstart`" in qc.Section(page, 2)
	assert "each one starts in your home folder" in qc.Bullet(page, "Windows")


def Pwsh(script, *args, cwd=None):
	return subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", script, *args],
		capture_output=True, text=True, cwd=cwd, timeout=120)


@pytest.mark.skipif(PWSH is None, reason="needs PowerShell (pwsh)")
def test_the_windows_scripts_parse_and_the_runner_refuses_bad_arguments(tmp_path):
	check = tmp_path / "parse.ps1"
	check.write_text("foreach ($f in $args) { $e = $null; $null = [System.Management.Automation.Language.Parser]::ParseFile("
		"$f, [ref]$null, [ref]$e); foreach ($x in $e) { \"$f`: $($x.Message) line $($x.Extent.StartLineNumber)\" } }\n")
	out = Pwsh(str(check), WIN_RUN, WIN_LIB)
	assert out.returncode == 0 and out.stdout.strip() == "", out.stdout + out.stderr
	# Refused before anything is made or downloaded: none of these reach the scratch folder
	for args, said in [((), "-Scratch <folder> is needed"),
			(("-Scratch", str(tmp_path / "s"), "-Platform", "linux-amd"), "-Platform windows-nvidia"),
			(("-Scratch", str(tmp_path / "a b")), "a path with a space")]:
		out = Pwsh(WIN_RUN, *args)
		assert out.returncode == 2 and said in out.stderr, (args, out.stdout, out.stderr)
	if os.name != "nt":
		out = Pwsh(WIN_RUN, "-Scratch", str(tmp_path / "s"))
		assert out.returncode == 2 and "runs on Windows only" in out.stderr, out.stderr
	assert not (tmp_path / "s").exists()


@pytest.mark.skipif(PWSH is None, reason="needs PowerShell (pwsh)")
def test_the_windows_runner_reads_what_the_page_and_campy_print(tmp_path, capsys):
	# quickstart_commands.py's real JSON for the real page, and campy's real Say() lines, read by qs_terminal.ps1's
	# functions: every line gets a hang limit, conda's creates (which ask to proceed) and nothing else get a `y`
	cmds = tmp_path / "commands.json"
	out = subprocess.run([sys.executable, os.path.join(TOOL, "quickstart_commands.py"), PAGE, "--platform", "windows-nvidia"],
		capture_output=True, text=True)
	assert out.returncode == 0, out.stderr
	cmds.write_text(out.stdout, encoding="utf-8")
	from luc3d_live_pose import live
	from campy.utils import utils
	folder = "C:\\qs\\home\\campy-quickstart\\2026-12-20_15-04-16"
	utils.Say("Recording into {}".format(folder))     # as campy-acquire prints it (campy/campy.py)
	live.Say("Logging to {}.npy.".format("campy-live_2026-12-20_15-04-19"))   # as campy-live does (LUC3D-LIVE's luc3d_live_pose/live.py)
	printed = capsys.readouterr().out
	(tmp_path / "printed.txt").write_text("noise\n" + printed + "more noise\n", encoding="utf-8")
	driver = tmp_path / "driver.ps1"
	driver.write_text(r"""
$ErrorActionPreference = 'Stop'
. $args[0]
$C = Get-Content -LiteralPath $args[1] -Raw | ConvertFrom-Json
$rows = foreach ($p in $C.PSObject.Properties) { foreach ($line in $p.Value) {
	[pscustomobject]@{ block = $p.Name; line = $line; limit = (Get-QsLimit $line); yes = [bool](Test-QsAsks $line) } } }
$text = Get-Content -LiteralPath $args[2] -Raw
[pscustomobject]@{ rows = @($rows); folder = (Get-QsRecordingFolder $text); npy = (Get-QsLiveLog $text)
	leaf = (Get-QsLeaf (Get-QsRecordingFolder $text)) } | ConvertTo-Json -Depth 4
""", encoding="utf-8")
	out = Pwsh(str(driver), WIN_LIB, str(cmds), str(tmp_path / "printed.txt"))
	assert out.returncode == 0, out.stderr
	got = json.loads(out.stdout)
	assert got["folder"] == folder and got["leaf"] == "2026-12-20_15-04-16"
	assert got["npy"] == "campy-live_2026-12-20_15-04-19.npy"
	rows = got["rows"]
	assert len(rows) == sum(len(v) for v in qc.Commands(Page(), "windows-nvidia").values())
	assert {r["line"] for r in rows if r["yes"]} == {r["line"] for r in rows if r["line"].startswith("conda create ")}
	assert sum(r["yes"] for r in rows) == 2
	for r in rows:
		assert 60 <= r["limit"] <= 3600, r
		if "--index-url" in r["line"]:
			assert r["limit"] == 3600, r


# The terminal mechanism itself, on Windows: real cmd.exe terminals opened through a stand-in activate.bat, with a
# stand-in `conda` that asks to proceed. No conda, no network.
TERMINAL_DRIVER = r"""
$ErrorActionPreference = 'Stop'
$lib, $dir = $args[0], $args[1]
. $lib
$QsPoll = 50
$out = [ordered]@{}
$A = Open-QsTerminal -Name A -Activate "$dir\activate.bat" -Prefix $dir -WorkingDirectory "$dir\home" -LogDir "$dir\logs"
$out.cd = Wait-QsLine (Start-QsLine $A 'cd sub') 60
$out.where = Wait-QsLine (Start-QsLine $A 'cd > ..\where.txt') 60
$out.fail = Wait-QsLine (Start-QsLine $A 'fail3') 60
$out.badcd = Wait-QsLine (Start-QsLine $A 'cd nowhere') 60
$out.proceed = Wait-QsLine (Start-QsLine $A 'conda create -n x' -Yes) 60
$out.after = Wait-QsLine (Start-QsLine $A 'echo still here') 60
$h = Start-QsLine $A 'echo Waiting for the live feed of three cameras'
$out.until = Wait-QsLine $h 60 'Waiting for the live feed'
$out.untilEnd = Wait-QsLine $h 60
$out.exit = Wait-QsLine (Start-QsLine $A 'exit') 60
# A line that doesn't end, on a simulated clock: 1000 s pass at every look
$B = Open-QsTerminal -Name B -Activate "$dir\activate.bat" -Prefix $dir -WorkingDirectory "$dir\home" -LogDir "$dir\logs"
$out.ready = Wait-QsLine (Start-QsLine $B 'echo ready') 60
$script:fake = 0.0
$QsNow = { $script:fake += 1000; $script:fake }
$out.hung = Wait-QsLine (Start-QsLine $B 'ping -n 120 127.0.0.1') 900
$out.killed = $B.Proc.WaitForExit(20000)
$out | ConvertTo-Json
"""


@pytest.mark.skipif(os.name != "nt", reason="drives cmd.exe")
@pytest.mark.parametrize("shell", ["powershell", "pwsh"])
@pytest.mark.parametrize("utf8", [False, True], ids=["console-input", "utf8-input"])
def test_the_windows_terminal_types_lines_waits_for_each_and_answers_conda(tmp_path, shell, utf8):
	exe = shutil.which(shell)
	if exe is None:
		pytest.skip("no " + shell)
	for d in ("home/sub", "logs", "bin"):
		(tmp_path / d).mkdir(parents=True, exist_ok=True)
	# What the Miniforge Prompt's activate.bat leaves: a prompt with the environment's name, conda on the PATH
	(tmp_path / "activate.bat").write_text('@set "PATH=%~dp0bin;%PATH%"\n@prompt (base) $P$G\n')
	(tmp_path / "bin" / "conda.bat").write_text(
		'@set /p QSANSWER=Proceed ([y]/n)? \n@if /i "%QSANSWER%"=="y" (echo answered y) else (exit /b 1)\n')
	(tmp_path / "bin" / "fail3.bat").write_text("@exit /b 3\n")
	driver = tmp_path / "driver.ps1"
	# utf8-input: [Console]::InputEncoding as GitHub's runners have it, UTF-8 with its byte order mark, on any machine
	first = "try { [Console]::InputEncoding = New-Object Text.UTF8Encoding($true) } catch { }\n" if utf8 else ""
	driver.write_text(first + TERMINAL_DRIVER, encoding="utf-8")
	out = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(driver), WIN_LIB,
		str(tmp_path)], capture_output=True, text=True, timeout=300)
	assert out.returncode == 0, out.stdout + out.stderr
	got = json.loads(out.stdout)
	log = (tmp_path / "logs" / "term-A.log").read_text(errors="replace")
	logB = (tmp_path / "logs" / "term-B.log").read_text(errors="replace")
	# Every line reached cmd as typed: on GitHub's runners Windows PowerShell 5.1 once put a byte order mark before
	# each terminal's first line, which cmd couldn't run (exit 9009), and terminal B's `echo ready` then gave 9009
	assert "is not recognized" not in log + logB, log + logB
	assert got["cd"] == "0" and got["where"] == "0", log
	# `cd` carries on to the next line, as in a terminal
	assert (tmp_path / "home" / "where.txt").read_text().strip().endswith("sub"), log
	assert got["fail"] == "3" and got["badcd"] == "1", log
	# The lines after it give their own code, not the 3 that cmd's own commands (echo, cd) would leave as it was
	# The `y` went in only once conda asked, and the marker after it: both were read by the right reader
	assert got["proceed"] == "0" and "answered y" in log, log
	assert got["after"] == "0" and "still here" in log
	assert got["until"] == "UNTIL" and got["untilEnd"] == "0"
	assert got["exit"] == "TERMINAL-EXITED"
	assert got["ready"] == "0" and got["hung"] == "HUNG" and got["killed"] is True, logB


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
