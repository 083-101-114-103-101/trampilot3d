# Rebuilds the real Zurich around the route from open data. Close the Unreal editor first.
# Takes about 50 minutes and downloads about 300 MB the first time (see Docs\data-sources.md).
#
#   .\Tools\build-real-city.ps1              everything
#   .\Tools\build-real-city.ps1 -SkipFetch   reuse the downloads in RawData\zurich
#   .\Tools\build-real-city.ps1 -Facades     only the facades again (after tuning Tools\zurich\build_facades.py
#                                            or editing Content\Data\Facades_*.overrides.json; about 6 minutes)
param(
	[switch]$SkipFetch,
	[switch]$Facades,
	[string]$Blender = 'C:\Program Files\Blender Foundation\Blender 5.3\blender.exe',
	[string]$Engine = 'C:\Program Files\Epic Games\UE_5.8'
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path (Split-Path $Blender) '5.3\python\bin\python.exe'   # Blender's Python has numpy; no other install needed
$editor = Join-Path $Engine 'Engine\Binaries\Win64\UnrealEditor-Cmd.exe'
$zurich = Join-Path $PSScriptRoot 'zurich'

function Invoke-Step([string]$Title, [scriptblock]$Action) {
	Write-Host "== $Title"
	& $Action
	if ($LASTEXITCODE -ne 0) { throw "$Title failed (exit code $LASTEXITCODE)" }
}
function Invoke-Blender([string]$Script) {
	$name = [IO.Path]::GetFileNameWithoutExtension($Script) -replace '_', '-'
	& $Blender --background --factory-startup --python $Script | Select-String "${name}:"
}
function Invoke-Unreal([string]$Script) {
	# The editor sometimes crashes while shutting down after a script has finished, so success is judged by
	# the script's own "done" line in the log, not by the exit code.
	$name = $Script -replace '\.py$', ''
	$null = & $editor "$root\Trampilot.uproject" -run=pythonscript "-script=$PSScriptRoot\$Script" -unattended -nosplash -nullrhi
	$lines = Select-String -Path "$root\Saved\Logs\Trampilot.log" -Pattern "LogPython: (Error: )?${name}"
	$lines | Select-Object -Last 3 | ForEach-Object { Write-Host ($_.Line -replace '^\[[^\]]*\]\[[^\]]*\]', '') }
	$global:LASTEXITCODE = if ($lines | Where-Object { $_.Line -match "${name}: done" }) { 0 } else { 1 }
}

if (-not $Facades) {
	if (-not $SkipFetch) {
		if (-not (Test-Path "$root\RawData\osm\section.osm")) {
			# one API extract per street section (the API caps an extract at 50 000 nodes), merged into section.osm
			New-Item -ItemType Directory -Force "$root\RawData\osm" | Out-Null
			$extracts = @(
				'8.5170,47.3815,8.5370,47.3945',   # Escher-Wyss-Platz - Limmatplatz - Museum fuer Gestaltung
				'8.5330,47.3755,8.5460,47.3830',   # Museum fuer Gestaltung - Sihlquai/HB - Stampfenbachplatz
				'8.5360,47.3820,8.5460,47.3895',   # Stampfenbachplatz - Beckenhof - Kronenstrasse
				'8.5340,47.3885,8.5440,47.3960',   # Kronenstrasse - Schaffhauserplatz - Laubiweg
				'8.5290,47.3935,8.5400,47.4010'    # Laubiweg - Bucheggplatz (terminus)
			)
			$parts = @()
			for ($i = 0; $i -lt $extracts.Count; $i++) {
				$part = "$root\RawData\osm\section$($i + 1).osm"
				Invoke-WebRequest "https://api.openstreetmap.org/api/0.6/map?bbox=$($extracts[$i])" -OutFile $part -UserAgent 'Trampilot-prototype/0.1'
				$parts += $part
			}
			& $python "$zurich\merge_osm.py" "$root\RawData\osm\section.osm" @parts
		}
		Invoke-Step 'Route outline (OpenStreetMap + VBZ track axes)' { & $python "$zurich\fetch_city.py"; & $python "$zurich\build_route.py" }
		Invoke-Step '3D mesh tiles along the route' { & $python "$zurich\fetch_mesh.py" --download }
	}
	Invoke-Step 'Ground with photo texture, walls and roofs as rectified photos (Blender, about 30 minutes)' { Invoke-Blender "$zurich\build_city.py" }
	Invoke-Step 'Route with heights' { & $python "$zurich\build_route.py" }
	Invoke-Step 'Raised pavements and kerbs' { & $python "$zurich\build_pavement.py" }
	Invoke-Step 'Street furniture' { & $python "$zurich\build_street.py" }
	Invoke-Step 'Parked cars, streets for cars, pavements, people at stops' { & $python "$zurich\build_traffic.py" }
	if (Test-Path (Join-Path $(if ($env:SUMO_HOME) { $env:SUMO_HOME } else { 'C:\Program Files (x86)\SUMO' }) 'bin\sumo.exe')) {
		Invoke-Step 'Car traffic and road markings (SUMO)' { & $python "$zurich\build_sumo.py" }
	} else {
		Write-Host 'SUMO is not installed: cars will wander without lanes and there are no road markings (https://eclipse.dev/sumo).'
	}
	Invoke-Step 'Sounds' { & $python "$PSScriptRoot\build-sounds.py" }
	Invoke-Step 'Tree models' { Invoke-Blender "$PSScriptRoot\build-trees.py" }
	Invoke-Step 'Car models' { Invoke-Blender "$PSScriptRoot\build-street-life.py" }
	if (Test-Path "$root\RawData\downloads\makehuman_system_assets\pack") {
		# needs the MPFB add-on, so Blender starts with the user's settings here
		Invoke-Step 'People (MakeHuman)' { & $Blender --background --python "$PSScriptRoot\build-people.py" -- --no-preview }
	} else {
		Write-Host 'The MakeHuman asset pack is not unpacked: the people already in Content\People are kept (see Tools\build-people.py).'
	}
}
Invoke-Step 'Facade parts' { Invoke-Blender "$PSScriptRoot\build-facade-kit.py" }
Invoke-Step 'Viaduct (Blender)' { Invoke-Blender "$zurich\build_viaduct.py" }
Invoke-Step 'Bridge decks (Blender)' { Invoke-Blender "$zurich\build_bridges.py" }
Invoke-Step 'Facades: measure the walls, write the description, build the shells (Blender, about 3 minutes)' { Invoke-Blender "$zurich\build_facades.py" }
if (-not $Facades) {
	Invoke-Step 'Materials' { Invoke-Unreal 'setup-graphics.py' }
}
Invoke-Step 'Facade materials and parts' { Invoke-Unreal 'import-facades.py' }
Invoke-Step 'Import city into Unreal' { Invoke-Unreal 'import-city.py' }
if (-not $Facades) {
	Invoke-Step 'Import trees and cars into Unreal' { Invoke-Unreal 'import-street.py' }
	if (Test-Path "$root\RawData\people\people.json") {
		Invoke-Step 'Import people into Unreal' { Invoke-Unreal 'import-people.py' }
	}
	Invoke-Step 'Import sounds into Unreal' { Invoke-Unreal 'import-sounds.py' }
}
Write-Host 'Done. Open the project and press Play.'
