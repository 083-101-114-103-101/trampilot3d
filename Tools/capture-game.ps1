# Starts the game, waits until the tram is on the track, and saves a picture of the view.
# Used to check the look of the game without opening the editor.
#   .\Tools\capture-game.ps1 -Name cab
#   .\Tools\capture-game.ps1 -Name outside -ExtraArgs '-ChaseCam' -WarmupSeconds 20
# The game runs off screen and silent, so it takes neither the keyboard nor the loudspeakers from whoever is
# working on the computer; the game saves the picture itself (-Shot, see ATramPawn). -Visible opens a window
# instead and takes a picture of that.
param(
	[string]$Name = 'capture',
	[string]$ExtraArgs = '',
	[int]$WarmupSeconds = 25,
	[switch]$Visible,
	[string]$OutDir = (Join-Path $PSScriptRoot '..\Saved\Screenshots\Checks')
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$editor = 'C:\Program Files\Epic Games\UE_5.8\Engine\Binaries\Win64\UnrealEditor.exe'
$log = Join-Path $root 'Saved\Logs\GameCheck.log'

Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class TrampilotWinCap {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
  [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hWnd, IntPtr hdc, uint flags);
}
"@

if (Test-Path $log) { Remove-Item $log -Confirm:$false }
New-Item -ItemType Directory -Force $OutDir | Out-Null
$arguments = "`"$root\Trampilot.uproject`" /Game/Maps/Limmatstrasse -game -windowed -ResX=1600 -ResY=900 -nosplash -log=GameCheck.log $ExtraArgs"
if (-not $Visible) {
	$file = Join-Path $OutDir "$Name.png"
	if (Test-Path $file) { Remove-Item $file -Confirm:$false }
	$process = Start-Process $editor -ArgumentList "$arguments -RenderOffscreen -ForceRes -nosound -NoSound -Shot=`"$file`" -ShotAfter=$WarmupSeconds" -PassThru
	try {
		if (-not $process.WaitForExit(480000)) { throw 'The game did not finish within 8 minutes (see Saved\Logs\GameCheck.log)' }
		if (-not (Test-Path $file)) { throw 'The game saved no picture (see Saved\Logs\GameCheck.log)' }
		Write-Output (Resolve-Path $file).Path
	}
	finally {
		if (-not $process.HasExited)
		{
			Stop-Process -Id $process.Id -Force -Confirm:$false
			[void]$process.WaitForExit(15000)
		}
	}
	return
}
$process = Start-Process $editor -ArgumentList $arguments -PassThru
try {
	$deadline = (Get-Date).AddMinutes(6)
	while ((Get-Date) -lt $deadline -and -not $process.HasExited) {
		Start-Sleep 3
		if ((Test-Path $log) -and (Select-String -Path $log -Pattern 'Shift start' -Quiet)) { break }
	}
	if ($process.HasExited) { throw 'The game closed before the tram was placed (see Saved\Logs\GameCheck.log)' }
	Start-Sleep $WarmupSeconds   # shaders compile and lighting settles
	$process.Refresh()
	$handle = $process.MainWindowHandle
	$rect = New-Object TrampilotWinCap+RECT
	[void][TrampilotWinCap]::GetWindowRect($handle, [ref]$rect)
	$bitmap = New-Object System.Drawing.Bitmap ($rect.Right - $rect.Left), ($rect.Bottom - $rect.Top)
	$graphics = [System.Drawing.Graphics]::FromImage($bitmap)
	$hdc = $graphics.GetHdc()
	[void][TrampilotWinCap]::PrintWindow($handle, $hdc, 2)
	$graphics.ReleaseHdc($hdc); $graphics.Dispose()
	$file = Join-Path $OutDir "$Name.png"
	$bitmap.Save($file, [System.Drawing.Imaging.ImageFormat]::Png); $bitmap.Dispose()
	Write-Output (Resolve-Path $file).Path
}
finally {
	if (-not $process.HasExited)
	{
		Stop-Process -Id $process.Id -Force -Confirm:$false
		[void]$process.WaitForExit(15000)   # so the log file is released before the next run
	}
}
