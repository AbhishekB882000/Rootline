@echo off
rem Launch the Exicom RMS Logger. The virtual environment is created on first run, and
rem rebuilt when it doesn't work here (a .venv copied from another PC points at that PC's Python).
title Exicom RMS Logger
cd /d "%~dp0"
".venv\Scripts\python.exe" -c "import flask, flask_sock, openpyxl, reportlab" >nul 2>nul || call :setup || goto :failed
where mqttx >nul 2>nul || echo MQTTX was not found. Sessions need it: npm install -g mqttx
".venv\Scripts\python.exe" app.py || goto :failed
exit /b 0

:setup
set "PY="
for %%P in ("py -3.13" "py -3.12" "py -3.11" "py -3" "python") do (
    %%~P -c "import sys, tkinter; sys.exit(sys.version_info < (3, 10))" >nul 2>nul && (
        set "PY=%%~P"
        goto :install
    )
)
echo Python 3.10 or newer with tkinter was not found. Install it from https://www.python.org/downloads/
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
echo The RMS Logger exited with an error. See the messages above.
pause
exit /b 1
