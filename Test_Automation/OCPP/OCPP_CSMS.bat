@echo off
rem Start the test CSMS. The virtual environment is created on first run, and rebuilt when
rem it doesn't work here (a .venv copied from another PC points at that PC's Python).
title OCPP Test CSMS
cd /d "%~dp0"
".venv\Scripts\python.exe" -c "import ocpp.v16, websockets, flask, pytest" >nul 2>nul || call :setup || goto :failed
".venv\Scripts\python.exe" -m csms || goto :failed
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
".venv\Scripts\python.exe" -m pip install -r requirements-dev.txt || ".venv\Scripts\python.exe" -m pip install -r requirements-dev.txt || exit /b 1
".venv\Scripts\python.exe" -m pip install -e . || ".venv\Scripts\python.exe" -m pip install -e . || exit /b 1
exit /b 0

:failed
echo.
echo The test CSMS exited with an error. See the messages above.
pause
exit /b 1
