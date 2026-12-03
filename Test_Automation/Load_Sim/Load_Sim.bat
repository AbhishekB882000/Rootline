@echo off
rem Launch Load_Sim (load-test jig). The virtual environment is created on first run, and
rem rebuilt when it doesn't work here (a .venv copied from another PC points at that PC's Python).
title Load_Sim
cd /d "%~dp0"
".venv\Scripts\python.exe" -c "import can, webview, serial, bleak, openpyxl, reportlab" >nul 2>nul || call :setup || goto :failed

rem A crash with a run active: start again, and the run goes on (README, Unattended running).
:run
".venv\Scripts\python.exe" load_sim.py
if "%errorlevel%"=="0" exit /b 0
".venv\Scripts\python.exe" session_store.py --pending || goto :failed
echo Load_Sim stopped unexpectedly while a run was active. Starting it again in 10 s...
ping -n 11 127.0.0.1 >nul
goto :run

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
echo Load_Sim exited with an error. See the messages above, or the logs folder.
pause
exit /b 1
