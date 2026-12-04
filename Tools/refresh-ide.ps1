# Regenerates the VSCodium workspace and the clangd compile database.
# Run after adding or removing C++ files:  .\Tools\refresh-ide.ps1
$ErrorActionPreference = 'Stop'
$root   = Split-Path $PSScriptRoot -Parent
$engine = 'C:\Program Files\Epic Games\UE_5.8'
$ubt    = Join-Path $engine 'Engine\Binaries\DotNET\UnrealBuildTool\UnrealBuildTool.exe'

& $ubt -projectfiles "-project=$root\Trampilot.uproject" -game -rocket -progress -VSCode
if ($LASTEXITCODE -ne 0) { throw "Project file generation failed ($LASTEXITCODE)" }

# clangd reads compile_commands.json from the project root.
Copy-Item (Join-Path $root '.vscode\compileCommands_Trampilot.json') (Join-Path $root 'compile_commands.json') -Force
Write-Host 'Workspace and compile_commands.json refreshed.'
