@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo The .venv environment was not found in %~dp0
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" panoptes.pyw %*
