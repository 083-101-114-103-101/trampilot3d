# Downloads the CC0 texture sets used by Tools/setup-graphics.py and Tools/import-street.py from ambientCG
# (about 160 MB) into RawData\textures\<AssetId>\. RawData is not committed; the imported textures are.
param(
	# asset id -> resolution
	[hashtable]$Sets = @{
		Asphalt031 = '2K'; PavingStones128 = '2K'; PaintedPlaster017 = '2K'; Concrete034 = '2K'; Gravel041 = '2K'
		LeafSet024 = '1K'; Bark012 = '1K'
	}
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$base = Join-Path (Split-Path $PSScriptRoot -Parent) 'RawData\textures'

foreach ($id in $Sets.Keys) {
	$resolution = "$($Sets[$id])-JPG"
	$dir = Join-Path $base $id
	if (Test-Path (Join-Path $dir "${id}_${resolution}_Color.jpg")) { Write-Host "$id already downloaded"; continue }
	New-Item -ItemType Directory -Force $dir | Out-Null
	$zip = Join-Path $dir "$id.zip"
	Invoke-WebRequest -Uri "https://ambientcg.com/get?file=${id}_${resolution}.zip" -OutFile $zip -UserAgent 'texture-fetch/0.1' -TimeoutSec 300
	Expand-Archive -Path $zip -DestinationPath $dir -Force
	Remove-Item $zip -Confirm:$false
	Write-Host "$id downloaded"
}
