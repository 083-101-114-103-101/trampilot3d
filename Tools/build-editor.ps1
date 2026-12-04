# Builds the Trampilot editor module (Development, Win64).
# Usage:  .\Tools\build-editor.ps1
$ErrorActionPreference = 'Stop'
$root   = Split-Path $PSScriptRoot -Parent
$engine = 'C:\Program Files\Epic Games\UE_5.8'

& (Join-Path $engine 'Engine\Build\BatchFiles\Build.bat') TrampilotEditor Win64 Development "-Project=$root\Trampilot.uproject" -WaitMutex -NoHotReloadFromIDE
exit $LASTEXITCODE
