# Puts two game pictures side by side with a label on each, for before/after comparisons.
#   .\Tools\compare-pictures.ps1 -Left a.png -Right b.png -Out both.png -LeftLabel 'Photo walls' -RightLabel 'Rebuilt facades'
param(
	[Parameter(Mandatory)] [string]$Left,
	[Parameter(Mandatory)] [string]$Right,
	[Parameter(Mandatory)] [string]$Out,
	[string]$LeftLabel = 'Before',
	[string]$RightLabel = 'After',
	[int]$CropTop = 31,     # the window title bar of a capture made by capture-game.ps1
	[int]$CropSide = 8
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$a = [System.Drawing.Image]::FromFile((Resolve-Path $Left))
$b = [System.Drawing.Image]::FromFile((Resolve-Path $Right))
try {
	$w = $a.Width - 2 * $CropSide
	$h = $a.Height - $CropTop - $CropSide
	$gap = 12
	$canvas = New-Object System.Drawing.Bitmap (2 * $w + $gap), $h
	$g = [System.Drawing.Graphics]::FromImage($canvas)
	$g.Clear([System.Drawing.Color]::White)
	$source = New-Object System.Drawing.Rectangle $CropSide, $CropTop, $w, $h
	$g.DrawImage($a, (New-Object System.Drawing.Rectangle 0, 0, $w, $h), $source, [System.Drawing.GraphicsUnit]::Pixel)
	$g.DrawImage($b, (New-Object System.Drawing.Rectangle ($w + $gap), 0, $w, $h), $source, [System.Drawing.GraphicsUnit]::Pixel)
	$font = New-Object System.Drawing.Font 'Segoe UI', 20, ([System.Drawing.FontStyle]::Bold)
	$back = New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(190, 0, 0, 0))
	$i = 0
	foreach ($label in $LeftLabel, $RightLabel) {
		$size = $g.MeasureString($label, $font)
		$x = 16 + $i * ($w + $gap)
		$g.FillRectangle($back, $x, 14, $size.Width + 16, $size.Height + 6)
		$g.DrawString($label, $font, [System.Drawing.Brushes]::White, $x + 8, 17)
		$i++
	}
	$g.Dispose()
	$canvas.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png)
	$canvas.Dispose()
	Write-Output (Resolve-Path $Out).Path
}
finally {
	$a.Dispose()
	$b.Dispose()
}
