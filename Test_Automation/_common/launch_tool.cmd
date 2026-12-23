@echo off
rem Rootline: the one launcher every tool's .bat calls [B10-001, B1-001, B1-004].
rem
rem   call "%~dp0..\_common\launch_tool.cmd" "<ToolFolder>" "<entry>" "<import check>" [arguments for the tool]
rem
rem   <entry>         a script (main.py) or a module (-m csms)
rem   <import check>  modules that must import after setup, e.g. "PySide6, bleak" ("" = none)
rem
rem Steps: Python 3.12 -> .venv (rebuilt when it was copied from another PC) -> install
rem requirements.lock (hashes checked) when it changed -> rootline_common -> the tool.
rem Exit code: the tool's own, or 2 when setup failed.
rem ROOTLINE_NO_PAUSE=1: don't pause when the tool exits with an error (Load_Sim's restart loop).
setlocal EnableExtensions
set "TOOL=%~1"
set "ENTRY=%~2"
set "IMPORTS=%~3"
set "ARGS="
:collect
if "%~4"=="" goto :collected
set ARGS=%ARGS% %4
shift /4
goto :collect
:collected
set "STEP=open the tool folder"
cd /d "%~dp0..\%TOOL%" || goto :setup_failed
set "COMMON=%~dp0."
set "VPY=.venv\Scripts\python.exe"

rem 1. A .venv that runs here on Python 3.12. One copied from another PC points at that PC's Python.
"%VPY%" -c "import sys; sys.exit(sys.version_info[:2] != (3, 12))" >nul 2>nul
if errorlevel 1 (
  call :create_venv
  if errorlevel 1 goto :setup_failed
)

rem 2. Dependencies, when requirements.lock is newer than the last install.
"%VPY%" -c "import os, sys; m = os.path.join('.venv', '.installed'); sys.exit(0 if os.path.exists(m) and os.path.getmtime(m) >= os.path.getmtime('requirements.lock') else 1)" >nul 2>nul
if errorlevel 1 (
  call :install
  if errorlevel 1 goto :setup_failed
)

rem 3. rootline_common, from this Rootline folder. The editable install records a path: after the
rem    Rootline or Test_Automation folder was moved or renamed it points at the old place (or at
rem    nothing), so it is installed again from here [AUDIT B5].
call :check_common
if errorlevel 1 (
  call :install_common
  if errorlevel 1 goto :setup_failed
  set "STEP=import check: rootline_common from %COMMON%"
  call :check_common
  if errorlevel 1 goto :setup_failed
)

rem 4. Import check. A half-finished install is installed once more before giving up.
if not "%IMPORTS%"=="" (
  "%VPY%" -c "import %IMPORTS%" >nul 2>nul
  if errorlevel 1 (
    call :install
    if errorlevel 1 goto :setup_failed
  )
)
if not "%IMPORTS%"=="" (
  set "STEP=import check: %IMPORTS%"
  "%VPY%" -c "import %IMPORTS%"
  if errorlevel 1 goto :setup_failed
)

rem 5. The tool.
"%VPY%" %ENTRY% %ARGS%
set "RC=%errorlevel%"
if "%RC%"=="0" exit /b 0
if "%ROOTLINE_NO_PAUSE%"=="1" exit /b %RC%
echo.
echo %TOOL% exited with an error (code %RC%). See the messages above, or %LOCALAPPDATA%\Rootline\Logs.
pause
exit /b %RC%

:create_venv
set "STEP=find Python 3.12"
set "PY="
py -3.12 -c "import tkinter" >nul 2>nul && set "PY=py -3.12"
if not defined PY python -c "import sys, tkinter; sys.exit(sys.version_info[:2] != (3, 12))" >nul 2>nul && set "PY=python"
rem Where the Rootline installer puts Python for this user. Not on PATH yet for an agent that was
rem started before the install finished.
set "USERPY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY if exist "%USERPY%" "%USERPY%" -c "import tkinter" >nul 2>nul && set "PY="%USERPY%""
if not defined PY (
  echo Rootline needs Python 3.12. Install it from python.org ^(tick 'Add to PATH'^), then run this again.
  exit /b 1
)
echo Setting up the Python environment for %TOOL%. This needs internet and takes a few minutes...
set "STEP=create .venv"
if exist ".venv" rmdir /s /q ".venv"
%PY% -m venv .venv || exit /b 1
exit /b 0

:install
echo Installing the %TOOL% dependencies (requirements.lock)...
set "STEP=install requirements.lock"
"%VPY%" -m pip install --disable-pip-version-check --require-hashes --no-deps -r requirements.lock || "%VPY%" -m pip install --disable-pip-version-check --require-hashes --no-deps -r requirements.lock || exit /b 1
rem Editable installs can't be hash-checked, so they are separate calls.
call :install_common || exit /b 1
if exist "pyproject.toml" (
  set "STEP=install this tool's package (pyproject.toml)"
  "%VPY%" -m pip install --disable-pip-version-check --no-deps -e . || exit /b 1
)
type nul > ".venv\.installed"
exit /b 0

:install_common
set "STEP=install rootline_common"
"%VPY%" -m pip install --disable-pip-version-check --no-deps -e "%COMMON%" || exit /b 1
exit /b 0

:check_common
rem Exit 0 only when rootline_common imports and comes from this folder's _common.
"%VPY%" -c "import os, sys, rootline_common as m; here = os.path.realpath(os.path.dirname(os.path.dirname(m.__file__))); sys.exit(0 if os.path.normcase(here) == os.path.normcase(os.path.realpath(sys.argv[1])) else 1)" "%COMMON%" >nul 2>nul
exit /b %errorlevel%

:setup_failed
echo.
echo Rootline: setting up %TOOL% failed at this step: %STEP%.
echo Check the internet connection and the messages above, then run it again.
pause
exit /b 2
