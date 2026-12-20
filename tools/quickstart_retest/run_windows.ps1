# Re-test the Quickstart (docs/quickstart.md) as a newcomer would, on Windows: a new Miniforge and an empty home folder
# in a scratch folder, then steps 1 to 5 with the page's own commands for one of its Windows lines, typed into
# two Miniforge Prompts one line at a time. Nothing of the computer's own is read or written: not its conda, its
# ~/.campy, its pip cache, its git settings or its campy checkout. The Windows counterpart of run.sh.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\quickstart_retest\run_windows.ps1 -Scratch D:\qs-retest
#
# -Scratch    a folder of its own, with no path that has a space (Miniforge refuses those); made if missing, and
#             refused if an earlier run left a home folder in it. It ends up large (11.5 GB on 20 December 2026):
#             delete it afterwards.
#             Logs go to <scratch>\logs: progress.txt, one term-<terminal>.log per terminal, and steps.tsv with
#             one line per line typed: the time, the step, its exit code (or HUNG), its seconds and the line.
# -Platform   windows-nvidia (default: the "Windows, NVIDIA GPU" bullet) or windows-cpu (the "No GPU" bullet)
# -Page       the page to take the commands from; default: docs\quickstart.md beside this script
# -Commands   the page's commands as quickstart_commands.py prints them, made elsewhere; by default the new
#             Miniforge's own Python runs quickstart_commands.py on -Page once it is installed
# -NoNumba    leave out the optional `pip install numba`
# -Guard      a script that takes the computer's lock (rig-lock's rig_guard.ps1); default: $env:QS_GUARD. Dot-sourced
#             first, with this script's arguments, as such a script's first line would be.
#
# The two terminals are the page's: A gets the recording environment (campy), B the tracking one (campy-live). Each
# line has a hang limit (Get-QsLimit in qs_terminal.ps1), past which its terminal is stopped and the run ends.
# When it ends well, <scratch>\recording.txt holds the recording's folder, for luc3d_check.mjs, and
# <scratch>\export.txt the export line it ran.
param(
	[string]$Scratch,
	[string]$Page,
	[string]$Platform = 'windows-nvidia',
	[string]$Commands,
	[switch]$NoNumba,
	[string]$Guard = $env:QS_GUARD,
	[string]$MiniforgeUrl = 'https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-Windows-x86_64.exe'
)
$ErrorActionPreference = 'Stop'
$Here = $PSScriptRoot
if (-not $Page) { $Page = Join-Path (Split-Path -Parent (Split-Path -Parent $Here)) (Join-Path 'docs' 'quickstart.md') }

function Refuse([string]$why) { [Console]::Error.WriteLine($why); exit 2 }
if ($Platform -notin 'windows-nvidia', 'windows-cpu') {
	Refuse '-Platform windows-nvidia (the default) or windows-cpu (the "No GPU" line): the page has no other Windows line'
}
if (-not $Scratch) { Refuse '-Scratch <folder> is needed' }
if ($Scratch -match ' ') { Refuse "-Scratch: Miniforge can't be installed under a path with a space: $Scratch" }
if ($env:OS -ne 'Windows_NT') { Refuse 'run_windows.ps1 runs on Windows only (run.sh is the Linux one)' }
if (-not (Test-Path -LiteralPath $Page)) { Refuse "no page $Page" }
if ($Commands -and -not (Test-Path -LiteralPath $Commands)) { Refuse "no commands file $Commands" }

if ($Guard) {
	# The guard re-runs this script under the lock with these arguments, then leaves its exit code in $RigExit
	$forward = @()
	foreach ($k in $PSBoundParameters.Keys) {
		if ($k -eq 'Guard') { continue }
		$v = $PSBoundParameters[$k]
		if ($v -is [switch]) { if ($v) { $forward += "-$k" } } else { $forward += "-$k"; $forward += [string]$v }
	}
	$RigExit = $null
	. $Guard @forward
	if ($null -ne $RigExit) { exit $RigExit }
}

. (Join-Path $Here 'qs_terminal.ps1')

New-Item -ItemType Directory -Force $Scratch | Out-Null
$S = (Resolve-Path -LiteralPath $Scratch).Path
$Page = (Resolve-Path -LiteralPath $Page).Path
$MF = Join-Path $S 'miniforge3'
$H = Join-Path $S 'home'
$L = Join-Path $S 'logs'
if (Test-Path -LiteralPath $H) { Refuse "$H is there from an earlier run: give an empty -Scratch, or delete it" }
foreach ($d in $H, $L, (Join-Path $S 'tmp'), (Join-Path $H 'AppData\Roaming'), (Join-Path $H 'AppData\Local')) {
	New-Item -ItemType Directory -Force $d | Out-Null
}
$Steps = Join-Path $L 'steps.tsv'
Set-Content -LiteralPath $Steps "time`tstep`texit`tseconds`tline"

function Note([string]$t) {
	$line = '{0}  {1}' -f (Get-Date -Format 'h:mm:ss tt'), $t
	Add-Content -LiteralPath (Join-Path $L 'progress.txt') $line
	Write-Host $line
}
function Rec([string]$step, [string]$rc, [double]$sec, [string]$line) {
	Add-Content -LiteralPath $Steps ("{0}`t{1}`t{2}`t{3}`t{4}" -f (Get-Date -Format 'HH:mm:ss'), $step, $rc, [math]::Round($sec, 1), $line)
}
$script:Code = 0
function Must($rc, [string]$what, [int]$code) {
	# Ends the run with exit code $code unless $rc is 0
	if ("$rc" -ne '0') { Note "STOPPED: $what gave $rc"; $script:Code = $code; throw 'QSSTOP' }
}
function Type-Line($t, [string]$step, [string]$line) {
	# One line typed into terminal $t, waited for; returns its exit code (or HUNG, TERMINAL-EXITED)
	Note "[$($t.Name)] $step : $line"
	$h = Start-QsLine $t $line -Yes:(Test-QsAsks $line)
	$rc = Wait-QsLine $h (Get-QsLimit $line)
	$sec = (& $QsNow) - $h.Started
	Rec $step $rc $sec $line
	Note ("[{0}] {1} exit {2} after {3:N1} s" -f $t.Name, $step, $rc, $sec)
	$rc
}
function Type-Block($t, [string]$step, $lines, [int]$code) {
	# A block of the page, line after line, as the reader types it; the run ends at the first that fails
	$i = 0
	foreach ($line in $lines) { $i++; Must (Type-Line $t "$step.$i" $line) $line $code }
}

# A newcomer's computer: the machine's PATH, then their own WindowsApps (Windows' python.exe alias lives there), and
# a new home folder. Nothing of conda's, pip's or Python's from this session's environment.
$userApps = Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps'
$env:USERPROFILE = $H; $env:HOME = $H; $env:HOMEDRIVE = Split-Path -Qualifier $H; $env:HOMEPATH = $H.Substring(2)
$env:APPDATA = Join-Path $H 'AppData\Roaming'; $env:LOCALAPPDATA = Join-Path $H 'AppData\Local'
$env:TEMP = Join-Path $S 'tmp'; $env:TMP = $env:TEMP
@(Get-ChildItem env:) | Where-Object { $_.Name -match '^(CONDA|_CE_|MAMBA|PIP_|PYTHON|VIRTUAL_ENV)' } |
	ForEach-Object { Remove-Item "env:$($_.Name)" }
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ";$userApps"

$Terms = @()
$gpu = $null
$runStart = & $QsNow
try {
	Note "start: scratch $S, page $Page"

	# --- Before step 1: Miniforge, the page's conda link's Windows installer, for "Just Me" --------------------
	$stepStart = & $QsNow
	$exe = Join-Path $S 'Miniforge3-Windows-x86_64.exe'
	& curl.exe -fsSL --max-time 900 -o $exe $MiniforgeUrl
	Rec '0-miniforge-download' $LASTEXITCODE ((& $QsNow) - $stepStart) $MiniforgeUrl
	Must $LASTEXITCODE 'the Miniforge download' 10
	$stepStart = & $QsNow
	# Silent, with the installer's own choices but no shortcuts, PATH, registry or "default Python" (all the computer's)
	$p = Start-Process -FilePath $exe -PassThru -ArgumentList '/S', '/InstallationType=JustMe', '/AddToPath=0',
		'/RegisterPython=0', '/NoShortcuts=1', '/NoRegistry=1', "/D=$MF"
	$rc = if ($p.WaitForExit(900000)) { $p.ExitCode } else { & cmd.exe /d /c "taskkill /T /F /PID $($p.Id) >nul 2>&1"; 'HUNG' }
	Rec '0-miniforge-install' $rc ((& $QsNow) - $stepStart) 'installer /S /InstallationType=JustMe'
	Must $rc 'the Miniforge installer' 10
	$activate = Join-Path $MF 'Scripts\activate.bat'
	if (-not (Test-Path -LiteralPath $activate)) { Must 'no activate.bat' 'the Miniforge installer' 10 }
	Remove-Item -LiteralPath $exe

	# --- The page's commands ------------------------------------------------------------------------------
	$cmdFile = Join-Path $S 'commands.json'
	if ($Commands) {
		Copy-Item -LiteralPath $Commands $cmdFile
	} else {
		# Miniforge's own Python, isolated (-I): nothing is installed into it
		& (Join-Path $MF 'python.exe') -I (Join-Path $Here 'quickstart_commands.py') $Page --platform $Platform |
			Set-Content -LiteralPath $cmdFile -Encoding UTF8
		Must $LASTEXITCODE 'quickstart_commands.py' 2
	}
	$C = Get-Content -LiteralPath $cmdFile -Raw | ConvertFrom-Json

	# --- Step 1: the recording environment, in the first Miniforge Prompt -----------------------------------
	$A = Open-QsTerminal -Name A -Activate $activate -Prefix $MF -WorkingDirectory $H -LogDir $L; $Terms += $A
	Note "terminal A opened (pid $($A.Proc.Id))"
	Must (Type-Line $A '0-conda-version' 'conda --version') 'conda --version' 10
	Type-Block $A '1-recording_env' $C.recording_env 11

	# --- Step 1: the tracking environment: "In a new terminal, go into the same campy folder first" ----------
	$B = Open-QsTerminal -Name B -Activate $activate -Prefix $MF -WorkingDirectory $H -LogDir $L; $Terms += $B
	Note "terminal B opened (pid $($B.Proc.Id))"
	Must (Type-Line $B '1-cd-campy' 'cd campy') 'cd campy' 12
	Type-Block $B '1-tracking_env' $C.tracking_env 12
	Type-Block $B '1-torch' $C.torch 13
	if (-not $NoNumba) { Type-Block $B '1-numba' $C.numba 14 }
	Type-Block $B '1-campy_nodeps' $C.campy_nodeps 15
	Type-Block $B '1-check' $C.check 16
	# Not the page's: what each environment got
	$null = Type-Line $B 'x-pip-list' "pip list > `"$L\pip-list-campy-live.txt`" 2>&1"
	$null = Type-Line $A 'x-pip-list' "pip list > `"$L\pip-list-campy.txt`" 2>&1"

	# --- Step 2: "From the folder that holds your campy folder (not inside it: cd .. first), in either terminal"
	Must (Type-Line $A '2-cd-up' 'cd ..') 'cd ..' 20
	Type-Block $A '2-data' $C.data 20
	# "Run everything below from inside campy-quickstart, in both terminals: in the other one, cd ../campy-quickstart"
	Must (Type-Line $B '2-other-terminal' 'cd ../campy-quickstart') 'cd ../campy-quickstart' 20

	# The GPU's load every second, to show the tracking ran on it
	if (Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue) {
		$gpu = Start-Process -PassThru -WindowStyle Hidden -FilePath nvidia-smi.exe -RedirectStandardOutput (Join-Path $L 'gpu.csv') `
			-ArgumentList '--query-gpu=timestamp,utilization.gpu,memory.used,clocks.sm', '--format=csv', '-l', '1'
	}

	# --- Step 3: campy-live, in the tracking environment, left waiting --------------------------------------
	if (@($C.live).Count -ne 1) { Must "$(@($C.live).Count) lines" "step 3's block" 30 }
	Note "[B] 3-campy-live : $($C.live[0])"
	$live = Start-QsLine $B $C.live[0]
	$rc = Wait-QsLine $live 900 'Waiting for the live feed'   # the model loads and warms up
	Rec '3-campy-live-ready' $(if ($rc -eq 'UNTIL') { 0 } else { $rc }) ((& $QsNow) - $live.Started) $C.live[0]
	Note "[B] campy-live waiting for the feed: $($rc -eq 'UNTIL')"
	if ($rc -ne 'UNTIL') { Must $rc 'campy-live before the feed' 30 }

	# --- Step 4: campy-acquire, in the recording environment ------------------------------------------------
	$acq = Type-Line $A '4-acquire' $C.acquire[0]
	# campy-live ends by itself when the recording does: 3 minutes for that
	$stepStart = & $QsNow
	$rc = Wait-QsLine $live 180
	Rec '4-campy-live-end' $rc ((& $QsNow) - $stepStart) 'campy-live ends with the recording'
	if ($gpu -and -not $gpu.HasExited) { $gpu.Kill() }
	Must $acq 'campy-acquire' 40
	Must $rc 'campy-live' 40

	# --- Step 5: the export, with the names the two programs printed ----------------------------------------
	$folder = Get-QsRecordingFolder (Read-QsLog $A.Log)
	$npy = Get-QsLiveLog (Read-QsLog $B.Log)
	Note "Recording into: $folder ; Logging to: $npy"
	if (-not $folder -or -not $npy) { Must 'missing' "the 'Recording into' or 'Logging to' line" 50 }
	$export = $C.export[0].Replace('{recording}', (Get-QsLeaf $folder)).Replace('{log}', $npy)
	Set-Content -LiteralPath (Join-Path $S 'export.txt') $export
	Must (Type-Line $B '5-export' $export) $export 50
	Set-Content -LiteralPath (Join-Path $S 'recording.txt') $folder
	$null = Type-Line $B 'x-dir-recording' "dir /s `"$folder`" > `"$L\dir-recording.txt`" 2>&1"
	Note ("done in {0:N0} s; recording: {1}" -f ((& $QsNow) - $runStart), $folder)
	Select-String -LiteralPath $B.Log -Pattern 'Done, the recording ended' | ForEach-Object { Note $_.Line }
} catch {
	if ("$_" -ne 'QSSTOP') {
		Note "ERROR: $($_.Exception.Message) $($_.InvocationInfo.PositionMessage)"
		$script:Code = 2
	}
} finally {
	foreach ($t in $Terms) { Close-QsTerminal $t }
	if ($gpu -and -not $gpu.HasExited) { $gpu.Kill() }
}
Get-Content -LiteralPath $Steps | Write-Host
Note "exit $script:Code"
exit $script:Code
