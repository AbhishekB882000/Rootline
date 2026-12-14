@echo off
rem Launch EVAC Testing (web UI on http://127.0.0.1:5300). The virtual environment is created on
rem first run, and rebuilt when it doesn't work here (a .venv copied from another PC points at
rem that PC's Python). It reuses the Bluetooth, Load_Sim, RMS, Energy Meter and EV_Simulator folders next to
rem this one (read-only); without them those drivers fall back to manual or the tests are NOT RUN.
title EVAC Testing
cd /d "%~dp0"
".venv\Scripts\python.exe" -c "import yaml, flask, websockets, cryptography, serial, reportlab, pymodbus" >nul 2>nul || call :setup || goto :failed
".venv\Scripts\python.exe" evac_app.py %* || goto :failed
exit /b 0

:setup
set "PY="
for %%P in ("py -3.13" "py -3.12" "py -3.11" "py -3" "python") do (
    %%~P -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul && (
        set "PY=%%~P"
        goto :install
    )
)
echo Python 3.11 or newer was not found. Install it from https://www.python.org/downloads/
echo and tick "Add python.exe to PATH" in the installer, then try again.
exit /b 1

:install
echo Setting up the Python environment. This needs internet and takes a few minutes...
if exist ".venv" rmdir /s /q ".venv"
%PY% -m venv .venv || exit /b 1
".venv\Scripts\python.exe" -m pip install -r requirements.txt || ".venv\Scripts\python.exe" -m pip install -r requirements.txt || exit /b 1
exit /b 0

:failed
echo.
echo EVAC Testing exited with an error. See the messages above or logs\evac.log.
pause
exit /b 1
