@echo off
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo The .venv environment was not found in %~dp0
    pause
    exit /b 1
)
rem Arguments are passed to the viewer, e.g. detector.bat --model yolo26n --source iphone
"%PY%" detector.py %*
if errorlevel 1 pause
