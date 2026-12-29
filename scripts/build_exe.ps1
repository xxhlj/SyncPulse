param(
    [switch]$OneFile
)

$ErrorActionPreference = "Stop"
$env:PATH = "$env:USERPROFILE\.local\bin;$env:PATH"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "==> Ensuring build dependencies..." -ForegroundColor Cyan
uv sync --extra build
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$Args = @(
    "--noconfirm",
    "--clean",
    "--windowed",
    "--name", "SyncPulse",
    "--paths", "src",
    "src/syncpulse/__main__.py"
)

if ($OneFile) {
    $Args = @("--onefile") + $Args
} else {
    $Args = @("--onedir") + $Args
}

Write-Host "==> Running PyInstaller..." -ForegroundColor Cyan
uv run pyinstaller @Args
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "==> Build completed! Output is in: $Root\dist" -ForegroundColor Green
