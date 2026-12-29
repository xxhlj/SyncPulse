$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$PythonW = Join-Path $Root ".venv\Scripts\pythonw.exe"

if (Test-Path $PythonW) {
    Start-Process -FilePath $PythonW -ArgumentList "-m", "syncpulse" -WorkingDirectory $Root
    Write-Host "SyncPulse GUI started via .venv\Scripts\pythonw.exe" -ForegroundColor Green
    exit 0
}

$UvBin = Join-Path $env:USERPROFILE ".local\bin"
if (Test-Path $UvBin) {
    $env:PATH = "$UvBin;$env:PATH"
}

Start-Process -FilePath "uv" -ArgumentList "run", "pythonw", "-m", "syncpulse" -WorkingDirectory $Root
Write-Host "SyncPulse GUI started via uv run pythonw -m syncpulse" -ForegroundColor Green
