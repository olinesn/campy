# The Windows re-test's "terminals": each one a cmd.exe opened as the Miniforge Prompt shortcut opens one
# (cmd /K <miniforge>\Scripts\activate.bat <miniforge>), with the page's lines typed into it one at a time. Dot-sourced
# by run_windows.ps1, and by tests/test_quickstart_retest.py with a stand-in activate.bat. Functions only: loading it
# changes nothing.
#
# How a line is "typed": it goes to the terminal's input, after `(call )` (which sets %ERRORLEVEL% to 0) and followed
# by `echo QSMARK-<terminal>-<n> rc=%ERRORLEVEL%`, and the line has ended when that marker shows in the terminal's output. cmd reads its input a line at a time, so
# the marker runs only once the line before it has. A line that asks a question would read the marker as its answer:
# with -Yes (for conda's "Proceed ([y]/n)?") the marker is sent only after the question has shown, and `y` before it.
#
# Time comes from $QsNow (seconds) and waits from $QsSleep (milliseconds), so tests can run the hang limits on a
# simulated clock.

$QsNow = { [Diagnostics.Stopwatch]::GetTimestamp() / [double][Diagnostics.Stopwatch]::Frequency }
$QsSleep = { param([int]$ms) Start-Sleep -Milliseconds $ms }
$QsPoll = 500   # ms between looks at a terminal's output

# Lines that stop without the marker: conda's errors before it asks to proceed
$QsCondaErrors = '(?m)^(CondaError|CondaValueError|EnvironmentLocationNotFound|PackagesNotFoundError|' +
	'CondaHTTPError|UnsatisfiableError|LibMambaUnsatisfiableError)'

function Read-QsLog([string]$path) {
	# The whole log so far, while cmd still has it open for writing
	if (-not (Test-Path -LiteralPath $path)) { return '' }
	$fs = [IO.File]::Open($path, 'Open', 'Read', 'ReadWrite')
	try { (New-Object IO.StreamReader($fs)).ReadToEnd() } finally { $fs.Close() }
}

function Open-QsTerminal {
	# A new terminal in -WorkingDirectory (the home folder, as the shortcut opens it). Its output goes to <-LogDir>\term-<Name>.log.
	# -Activate and -Prefix: the shortcut's activate.bat and its argument, the Miniforge folder.
	param([string]$Name, [string]$Activate, [string]$Prefix, [string]$WorkingDirectory, [string]$LogDir)
	$log = Join-Path $LogDir "term-$Name.log"
	# The inner cmd is the Miniforge Prompt; the outer one only routes its output into the log
	$launcher = Join-Path $LogDir "term-$Name.cmd"
	Set-Content -LiteralPath $launcher -Encoding Ascii "@`"%windir%\System32\cmd.exe`" /K $Activate $Prefix >> `"$log`" 2>&1"
	$psi = New-Object Diagnostics.ProcessStartInfo
	$psi.FileName = Join-Path $env:windir 'System32\cmd.exe'
	$psi.Arguments = "/d /c `"$launcher`""
	$psi.UseShellExecute = $false
	$psi.RedirectStandardInput = $true
	$psi.WorkingDirectory = $WorkingDirectory
	# Typed lines must reach cmd as they are. .NET writes a process's input in [Console]::InputEncoding, and when that
	# is UTF-8 (as on GitHub's runners) it starts the stream with a byte order mark, which cmd then reads as part of the
	# first line ("is not recognized", exit 9009). The same code page without the mark: through StandardInputEncoding
	# where .NET has it (PowerShell 7), or [Console]::InputEncoding for the moment of the start (Windows PowerShell 5.1).
	$cur = [Console]::InputEncoding
	$noMark = if ($cur.CodePage -eq 65001) { New-Object Text.UTF8Encoding($false) } else { $cur }
	$swap = $false
	if ($psi.PSObject.Properties['StandardInputEncoding']) { $psi.StandardInputEncoding = $noMark }
	elseif ($cur.GetPreamble().Length -gt 0) { [Console]::InputEncoding = $noMark; $swap = $true }
	try { $p = [Diagnostics.Process]::Start($psi) } finally { if ($swap) { [Console]::InputEncoding = $cur } }
	[pscustomobject]@{ Name = $Name; Proc = $p; Log = $log; N = 0 }
}

function Send-QsLine($t, [string]$line) {
	$t.Proc.StandardInput.WriteLine($line)
	$t.Proc.StandardInput.Flush()
}

function Stop-QsTerminal($t) {
	# The terminal and everything started in it
	# (taskkill's messages are dropped inside cmd: PowerShell 5.1 with $ErrorActionPreference Stop throws on a native
	# command's redirected stderr)
	if (-not $t.Proc.HasExited) { & cmd.exe /d /c "taskkill /T /F /PID $($t.Proc.Id) >nul 2>&1" }
}

function Close-QsTerminal($t) {
	# `exit`, as a reader closes it; stopped if it is still open 5 s later
	if ($t.Proc.HasExited) { return }
	try { Send-QsLine $t 'exit' } catch { }
	if (-not $t.Proc.WaitForExit(5000)) { Stop-QsTerminal $t }
}

function Start-QsLine($t, [string]$line, [switch]$Yes) {
	# Types one line; returns what Wait-QsLine needs to follow it
	$t.N++
	$h = [pscustomobject]@{ Terminal = $t; Line = $line; Mark = "QSMARK-$($t.Name)-$($t.N)"; Yes = [bool]$Yes
		Asked = $false; From = (Read-QsLog $t.Log).Length; Started = (& $QsNow) }
	# cmd's own commands (cd, echo, set) leave %ERRORLEVEL% as it was: `(call )` sets it to 0 first, so the marker
	# gives this line's code and not an earlier line's
	Send-QsLine $t '(call )'
	Send-QsLine $t $line
	if (-not $Yes) { Send-QsLine $t "echo $($h.Mark) rc=%ERRORLEVEL%" }
	$h
}

function Wait-QsLine($h, [double]$Limit, [string]$Until) {
	# Waits for a line typed by Start-QsLine to end. Returns its exit code as text, or
	#   UNTIL            -Until (a regex) showed in its output: the line may still be running, and a second
	#                    Wait-QsLine without -Until waits for its end
	#   HUNG             -Limit seconds went by first (from now): the terminal and all in it are stopped
	#   TERMINAL-EXITED  the terminal closed without the marker
	$t = $h.Terminal
	$from = & $QsNow
	while ($true) {
		$text = Read-QsLog $t.Log
		$new = if ($text.Length -gt $h.From) { $text.Substring($h.From) } else { '' }
		if ($h.Yes -and -not $h.Asked) {
			if ($new -match 'Proceed \(\[y\]/n\)\?\s*$') {
				$h.Asked = $true; Send-QsLine $t 'y'; Send-QsLine $t "echo $($h.Mark) rc=%ERRORLEVEL%"
			} elseif ($new -match $QsCondaErrors) {
				$h.Asked = $true; Send-QsLine $t "echo $($h.Mark) rc=%ERRORLEVEL%"
			}
		}
		if ($Until -and $new -match $Until) { return 'UNTIL' }
		$m = [regex]::Match($new, "(?m)^$([regex]::Escape($h.Mark)) rc=(-?\d+)")
		if ($m.Success) { return $m.Groups[1].Value }
		if ($t.Proc.HasExited) { return 'TERMINAL-EXITED' }
		if ((& $QsNow) - $from -gt $Limit) { Stop-QsTerminal $t; return 'HUNG' }
		& $QsSleep $QsPoll
	}
}

function Get-QsLimit([string]$line) {
	# Each line's hang limit, in seconds, by what it does
	switch -regex ($line) {
		'^cd( |$)' { return 60 }
		'^conda activate ' { return 120 }
		'^conda create ' { return 1800 }
		'^git clone ' { return 600 }
		'--index-url' { return 3600 }   # PyTorch's own build: gigabytes
		'^pip install ' { return 1800 }
		'^python -c ' { return 300 }
		'^(curl|curl\.exe|tar|unzip) ' { return 900 }
		default { return 900 }
	}
}

function Test-QsAsks([string]$line) {
	# Lines that ask "Proceed ([y]/n)?" before they do anything
	return $line -match '^conda (create|install|remove|update) '
}

function Get-QsRecordingFolder([string]$text) {
	# campy-acquire's "Recording into <folder>": the last one's folder
	$m = [regex]::Matches($text, '(?m)Recording into (.+?)\s*$')
	if ($m.Count) { return $m[$m.Count - 1].Groups[1].Value }
	return $null
}

function Get-QsLiveLog([string]$text) {
	# campy-live's "[12:08:59] Logging to campy-live_<date_time>.npy.": the last one's file name
	$m = [regex]::Matches($text, '(?m)Logging to (.+?\.npy)\.?\s*$')
	if ($m.Count) { return Get-QsLeaf $m[$m.Count - 1].Groups[1].Value }
	return $null
}

function Get-QsLeaf([string]$path) {
	# The last part of a path, with \ or / (Split-Path splits only on the computer's own)
	return ($path -split '[\\/]')[-1]
}
