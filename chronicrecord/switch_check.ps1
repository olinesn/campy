# switch_check.ps1 - checks the panel's Record switches on this PC: four short sessions from the panel, one for each
# case (everything on; Photometry off; Probe off; Video off), each 2 minutes of 4 bouts, then reads each recording.
# Takes about 15 minutes. Run it from Remote Desktop, with the panel CLOSED (its Close the panel button) and NO ANIMAL
# connected to the fiber (the LEDs flash):
#   right-click this file > Run with PowerShell
# What it does: starts the panel with C:\campy_data\switchcheck\switch_check.yaml (the panel waits for the rig and holds
# it, as always), sets the switches on its page, starts each session and presses Start the Pico itself. SpikeGLX opens
# if it isn't open (its Configure dialog opens and closes by itself: don't click in it), and the camera window opens and
# closes for each session with video. Nothing is copied to the server. Recordings go to D:\data\switchcheck (about
# 6 GB), results to C:\campy_data\switchcheck\results.
# The window title shows the step and time; a line every 15 s while it waits; at the end a big green DONE (or red
# FAILED) and a beep. Log: next to this file, and results\switch_check.log.
$ErrorActionPreference = 'Continue'
$Started = Get-Date
$Dir = 'C:\campy_data\switchcheck'
try {
	Add-Type -Namespace SwitchCheck -Name Console -MemberDefinition @'
[DllImport("kernel32.dll")] public static extern System.IntPtr GetStdHandle(int n);
[DllImport("kernel32.dll")] public static extern bool GetConsoleMode(System.IntPtr h, out uint m);
[DllImport("kernel32.dll")] public static extern bool SetConsoleMode(System.IntPtr h, uint m);
'@
	$h = [SwitchCheck.Console]::GetStdHandle(-10); $m = [uint32]0
	if ([SwitchCheck.Console]::GetConsoleMode($h, [ref]$m)) { [void][SwitchCheck.Console]::SetConsoleMode($h, ($m -band (-bnot 0x40)) -bor 0x80) }
} catch { }
try { Start-Transcript -Path (Join-Path $PSScriptRoot 'switch_check.log') -Append | Out-Null } catch { }
function Elapsed { $t = (Get-Date) - $Started; '{0}:{1:00}' -f [int][math]::Floor($t.TotalMinutes), $t.Seconds }
function Title($text) { try { $Host.UI.RawUI.WindowTitle = "Switch check: $text" } catch { } }
function Beep($hz) { try { [console]::Beep($hz, 250); [console]::Beep($hz, 250) } catch { } }
function Finish($code, $why) {
	Write-Host ""
	if ($code -eq 0) {
		Title "DONE ($(Elapsed))"
		Write-Host "   ##########  DONE  ##########   every check passed; you can close this window" -ForegroundColor White -BackgroundColor DarkGreen
		Beep 880
	} else {
		Title "FAILED ($(Elapsed))"
		Write-Host "   ##########  FAILED  ##########   $why; the results are in $Dir\results" -ForegroundColor White -BackgroundColor DarkRed
		Beep 300
	}
	try { Stop-Transcript | Out-Null } catch { }
	Read-Host "Press Enter to close"
	exit $code
}

Title "starting"
Write-Host "Switch check: about 15 minutes (4 sessions of 2 minutes, with SpikeGLX and the cameras starting each time)." -ForegroundColor Cyan
Write-Host "The panel must be closed, and no animal connected: the LEDs flash." -ForegroundColor Cyan
$py = [Environment]::GetEnvironmentVariable('RIG_PYTHON', 'User')
foreach ($need in @($py, "$Dir\switch_check.py", "$Dir\switch_check.yaml")) {
	if (-not $need -or -not (Test-Path $need)) { Finish 2 "missing: $need" }
}
$answer = Read-Host "No animal is connected to the fiber, and the panel is closed? Type yes to start"
if ($answer -ne 'yes') { Finish 3 "not started (answered '$answer')" }

Title "running ($(Elapsed))"
$p = Start-Process -FilePath $py -ArgumentList @("`"$Dir\switch_check.py`"", "`"$Dir\switch_check.yaml`"", '--out', "`"$Dir\results`"") `
	-NoNewWindow -PassThru
$null = $p.Handle # without this, ExitCode is empty once the process has ended (a Start-Process -PassThru quirk)
while (-not $p.HasExited) {
	Title "running ($(Elapsed))"
	Start-Sleep -Seconds 5
}
$p.WaitForExit()
if ($p.ExitCode -eq 0) { Finish 0 "" } else { Finish $p.ExitCode "some checks failed (exit $($p.ExitCode)); see the FAIL lines above" }
