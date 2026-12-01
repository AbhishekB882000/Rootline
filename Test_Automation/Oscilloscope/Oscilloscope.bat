@echo off
rem Launch the Oscilloscope tool. The virtual environment is created on first run, and rebuilt
rem when it doesn't work here (a .venv copied from another PC points at that PC's Python).
rem The Bluetooth folder next to this one provides the shared look (optional).
title Oscilloscope
cd /d "%~dp0"
".venv\Scripts\python.exe" -c "import PySide6, numpy, pyqtgraph, pyvisa, reportlab" >nul 2>nul || call :setup || goto :failed
".venv\Scripts\python.exe" oscilloscope_app.py || goto :failed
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
echo Oscilloscope exited with an error. See the messages above or logs\oscilloscope.log.
pause
exit /b 1
