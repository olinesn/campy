# flir_winusb.ps1 - move FLIR cameras between FLIR's own USB driver (Spinnaker) and Microsoft's WinUSB (Aravis).
#
# campy drives FLIR cameras through Spinnaker (flirBackend: "spinnaker", the default) or through the open-source
# Aravis library (flirBackend: "aravis"). On Windows each opens a camera only on its own driver:
#   - Spinnaker: FLIR's driver (service PGRUSBCam3), which Spinnaker's installer puts on every FLIR camera;
#   - Aravis: Microsoft's WinUSB driver (winusb.inf, part of Windows).
# A camera on WinUSB is invisible to Spinnaker and SpinView, and one on FLIR's driver is invisible to Aravis.
# Every FLIR USB3 camera has the same hardware ID (USB\VID_1E10&PID_4000), so Zadig or pnputil would move every
# camera at once; this moves only the cameras named, and adds no driver package or certificate to Windows.
#
# Run at the machine (or over Remote Desktop, or ssh as an administrator), as administrator:
#   1. Start menu > type "PowerShell" > right-click "Windows PowerShell" > "Run as administrator".
#   2. In that window (the folder is wherever this file is, e.g. your campy checkout):
#        powershell -NoProfile -ExecutionPolicy Bypass -File <campy folder>\tools\windows\flir_winusb.ps1 list
#
# Commands (serials are the cameras' serial numbers, as SpinView and campy print them, e.g. 19490066; or "all"):
#   list                      each FLIR camera plugged in: its serial number, its driver, and which library opens it
#   winusb <serial> ...       move these cameras to WinUSB, for Aravis
#   spinnaker <serial> ...    put these cameras back on FLIR's driver, for Spinnaker (Windows reinstalls it)
#
# Nothing records while a camera moves: close campy, SpinView and anything else using the cameras first. Moving a
# camera takes a few seconds; putting one back can take up to a minute before it shows up again. The cameras'
# own settings are not touched. Before it moves a camera, it saves the camera's Windows settings next to this file
# (flir_winusb-<USB serial>-before.reg). Running it again for a camera already on the asked-for driver changes
# nothing. Tested on Windows 11 with Blackfly S BFS-U3-13Y3M cameras (firmware 1608 and 1808), December 2026.

param([Parameter(Position = 0)][string]$Command = 'list', [Parameter(Position = 1, ValueFromRemainingArguments = $true)][string[]]$Serials)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$UsbDeviceClass = '{88bae032-5a81-49f0-bc3d-a4ff138216d6}' # "Universal Serial Bus devices", WinUSB's class
$WinUsbInf = Join-Path $env:windir 'INF\winusb.inf'

function Fail($text) { Write-Host "FAILED: $text" -ForegroundColor Red; exit 1 }

# The FLIR cameras plugged in now: decimal serial, USB instance ID, driver service, status
function Cameras {
	Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -match '^USB\\VID_1E10&PID_[0-9A-F]{4}\\([0-9A-F]{8})$' } | ForEach-Object {
		$usb = $Matches[1]
		$service = (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName DEVPKEY_Device_Service -ErrorAction SilentlyContinue).Data
		[pscustomobject]@{ Serial = [string][Convert]::ToUInt32($usb, 16); Usb = $usb; Id = $_.InstanceId
			Service = $service; Status = $_.Status; Name = $_.FriendlyName }
	}
}

function Library($service) {
	if ($service -eq 'WINUSB') { 'Aravis' } elseif ($service) { 'Spinnaker' } else { 'none (no driver)' }
}

function Show($cams) {
	if (-not $cams) { Write-Host 'No FLIR USB3 camera is plugged in.'; return }
	Write-Host ('{0,-10}  {1,-9}  {2,-11}  {3,-7}  {4}' -f 'serial', 'USB', 'driver', 'status', 'opened by')
	foreach ($c in $cams | Sort-Object Serial) {
		Write-Host ('{0,-10}  {1,-9}  {2,-11}  {3,-7}  {4}' -f $c.Serial, $c.Usb, $c.Service, $c.Status, (Library $c.Service))
	}
}

$cams = @(Cameras)
if ($Command -eq 'list') { Show $cams; exit 0 }
if ($Command -notin 'winusb', 'spinnaker') { Fail "unknown command '$Command': use list, winusb or spinnaker" }
if (-not $Serials) { Fail "name the cameras: flir_winusb.ps1 $Command <serial> ... (or all)" }
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { Fail 'run it as administrator (right-click Windows PowerShell > Run as administrator)' }

if ($Serials -contains 'all') { $chosen = $cams } else {
	$chosen = foreach ($s in $Serials) {
		$c = $cams | Where-Object { $_.Serial -eq $s.Trim() -or $_.Usb -eq $s.Trim().ToUpper() }
		if (-not $c) { Fail "no FLIR camera with serial $s is plugged in (flir_winusb.ps1 list shows them)" }
		$c
	}
}

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class CampyWinUsb {
	[StructLayout(LayoutKind.Sequential)] public struct SP_DEVINFO_DATA { public int cbSize; public Guid ClassGuid; public int DevInst; public IntPtr Reserved; }
	[StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] public struct SP_DEVINSTALL_PARAMS {
		public int cbSize; public int Flags; public int FlagsEx; public IntPtr hwndParent; public IntPtr InstallMsgHandler;
		public IntPtr InstallMsgHandlerContext; public IntPtr FileQueue; public UIntPtr ClassInstallReserved; public int Reserved;
		[MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)] public string DriverPath; }
	[StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] public struct SP_DRVINFO_DATA {
		public int cbSize; public int DriverType; public UIntPtr Reserved;
		[MarshalAs(UnmanagedType.ByValTStr, SizeConst = 256)] public string Description;
		[MarshalAs(UnmanagedType.ByValTStr, SizeConst = 256)] public string MfgName;
		[MarshalAs(UnmanagedType.ByValTStr, SizeConst = 256)] public string ProviderName;
		public long DriverDate; public ulong DriverVersion; }
	[DllImport("setupapi.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern IntPtr SetupDiCreateDeviceInfoList(IntPtr cls, IntPtr hwnd);
	[DllImport("setupapi.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool SetupDiOpenDeviceInfo(IntPtr set, string id, IntPtr hwnd, int flags, ref SP_DEVINFO_DATA d);
	[DllImport("setupapi.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool SetupDiGetDeviceInstallParams(IntPtr set, ref SP_DEVINFO_DATA d, ref SP_DEVINSTALL_PARAMS p);
	[DllImport("setupapi.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool SetupDiSetDeviceInstallParams(IntPtr set, ref SP_DEVINFO_DATA d, ref SP_DEVINSTALL_PARAMS p);
	[DllImport("setupapi.dll", SetLastError = true)] static extern bool SetupDiBuildDriverInfoList(IntPtr set, ref SP_DEVINFO_DATA d, int type);
	[DllImport("setupapi.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool SetupDiEnumDriverInfo(IntPtr set, ref SP_DEVINFO_DATA d, int type, int i, ref SP_DRVINFO_DATA drv);
	[DllImport("setupapi.dll", SetLastError = true)] static extern bool SetupDiDestroyDeviceInfoList(IntPtr set);
	[DllImport("setupapi.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool SetupDiSetDeviceRegistryProperty(IntPtr set, ref SP_DEVINFO_DATA d, int prop, byte[] buf, int size);
	[DllImport("newdev.dll", SetLastError = true)] static extern bool DiInstallDevice(IntPtr hwnd, IntPtr set, ref SP_DEVINFO_DATA d, ref SP_DRVINFO_DATA drv, int flags, out bool reboot);
	const int SPDRP_CLASSGUID = 8, SPDIT_CLASSDRIVER = 1, DI_ENUMSINGLEINF = 0x00010000, DI_FLAGSEX_ALLOWEXCLUDEDDRVS = 0x00000800;

	static Exception Error(string what) { return new Exception(what + ": Windows error " + Marshal.GetLastWin32Error()); }

	// WinUSB on this one device: its device class becomes WinUSB's (winusb.inf offers its driver only to that
	// class), then the driver is installed on this device alone (newdev's DiInstallDevice).
	public static string Install(string instance, string classGuid, string inf) {
		IntPtr set = SetupDiCreateDeviceInfoList(IntPtr.Zero, IntPtr.Zero);
		try {
			var d = new SP_DEVINFO_DATA(); d.cbSize = Marshal.SizeOf(d);
			if (!SetupDiOpenDeviceInfo(set, instance, IntPtr.Zero, 0, ref d)) throw Error("finding " + instance);
			byte[] b = Encoding.Unicode.GetBytes(classGuid + "\0");
			if (!SetupDiSetDeviceRegistryProperty(set, ref d, SPDRP_CLASSGUID, b, b.Length)) throw Error("setting its class");
		} finally { SetupDiDestroyDeviceInfoList(set); }
		set = SetupDiCreateDeviceInfoList(IntPtr.Zero, IntPtr.Zero); // a fresh look at it, in its new class
		try {
			var d = new SP_DEVINFO_DATA(); d.cbSize = Marshal.SizeOf(d);
			if (!SetupDiOpenDeviceInfo(set, instance, IntPtr.Zero, 0, ref d)) throw Error("finding " + instance + " again");
			var p = new SP_DEVINSTALL_PARAMS(); p.cbSize = Marshal.SizeOf(p);
			if (!SetupDiGetDeviceInstallParams(set, ref d, ref p)) throw Error("reading its install settings");
			p.DriverPath = inf; p.Flags |= DI_ENUMSINGLEINF; p.FlagsEx |= DI_FLAGSEX_ALLOWEXCLUDEDDRVS;
			if (!SetupDiSetDeviceInstallParams(set, ref d, ref p)) throw Error("pointing it at " + inf);
			if (!SetupDiBuildDriverInfoList(set, ref d, SPDIT_CLASSDRIVER)) throw Error("listing " + inf + "'s drivers");
			var drv = new SP_DRVINFO_DATA(); drv.cbSize = Marshal.SizeOf(drv);
			for (int i = 0; SetupDiEnumDriverInfo(set, ref d, SPDIT_CLASSDRIVER, i, ref drv); i++) {
				if (drv.Description.IndexOf("WinUsb Device", StringComparison.OrdinalIgnoreCase) < 0) continue;
				bool reboot;
				if (!DiInstallDevice(IntPtr.Zero, set, ref d, ref drv, 0, out reboot)) throw Error("installing WinUSB");
				return reboot ? "restart Windows to finish" : "";
			}
			throw new Exception(inf + " offers no WinUsb Device driver");
		} finally { SetupDiDestroyDeviceInfoList(set); }
	}
}
'@

$moved = @()
foreach ($c in $chosen) {
	if ($Command -eq 'winusb') {
		if ($c.Service -eq 'WINUSB') { Write-Host "$($c.Serial): already on WinUSB"; continue }
		& reg export "HKLM\SYSTEM\CurrentControlSet\Enum\$($c.Id)" (Join-Path $PSScriptRoot "flir_winusb-$($c.Usb)-before.reg") /y | Out-Null
		try { $note = [CampyWinUsb]::Install($c.Id, $UsbDeviceClass, $WinUsbInf) } catch { Fail "$($c.Serial): $($_.Exception.Message)" }
		Write-Host "$($c.Serial): moved to WinUSB $note"
	} else {
		if ($c.Service -ne 'WINUSB') { Write-Host "$($c.Serial): already on $($c.Service)"; continue }
		& pnputil /remove-device $c.Id | Out-Null
		if ($LASTEXITCODE -ne 0) { Fail "$($c.Serial): pnputil /remove-device gave exit code $LASTEXITCODE" }
		Write-Host "$($c.Serial): taken off WinUSB"
	}
	$moved += $c
}
if ($Command -eq 'spinnaker' -and $moved) {
	# Windows finds the cameras again and gives each the best driver it has for it: FLIR's
	& pnputil /scan-devices | Out-Null
	$t0 = Get-Date
	do {
		Start-Sleep 2
		$back = @(Cameras | Where-Object { $moved.Usb -contains $_.Usb -and $_.Service -and $_.Service -ne 'WINUSB' -and $_.Status -eq 'OK' })
	} until ($back.Count -ge $moved.Count -or ((Get-Date) - $t0).TotalSeconds -gt 90)
	if ($back.Count -lt $moved.Count) {
		Show @(Cameras)
		Fail "after 90 s, $($moved.Count - $back.Count) camera(s) were not back on FLIR's driver: is Spinnaker installed? Unplugging and replugging a camera reinstalls its driver too."
	}
}
Write-Host ''
Show @(Cameras)
Write-Host 'DONE' -ForegroundColor Green
