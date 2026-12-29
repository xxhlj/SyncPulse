@echo off
setlocal
pushd "%~dp0"

if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" -m syncpulse
    goto :eof
)

if exist "%USERPROFILE%\.local\bin\uv.exe" (
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
)

where uv >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    start "" uv run pythonw -m syncpulse
    goto :eof
)

echo [SyncPulse] Virtual environment and uv not found.
echo Please install uv and run "uv sync" in this folder first.
pause
popd
