@echo off
rem Launch the MW100 Thermal Logger. The virtual environment is created on first run, and
rem rebuilt when it doesn't work here (a .venv copied from another PC points at that PC's Python).
title MW100 Thermal Logger
cd /d "%~dp0"
".venv\Scripts\python.exe" -c "import requests, openpyxl" >nul 2>nul || call :setup || goto :failed
".venv\Scripts\python.exe" thermal_logger.py %* || goto :failed
echo.
echo Logging stopped. Workbooks are in %~dp0logs
pause
exit /b 0

:setup
set "PY="
for %%P in ("py -3" "python") do (
    %%~P -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul && (
        set "PY=%%~P"
        goto :install
    )
)
echo Python 3.9 or newer was not found. Install it from https://www.python.org/downloads/
echo and tick "Add python.exe to PATH" in the installer, then try again.
exit /b 1

:install
echo Setting up the Python environment. This needs internet and takes a minute...
if exist ".venv" rmdir /s /q ".venv"
%PY% -m venv .venv || exit /b 1
".venv\Scripts\python.exe" -m pip install -r requirements.txt || exit /b 1
exit /b 0

:failed
echo.
echo Thermal Logger exited with an error. See the messages above.
pause
exit /b 1
