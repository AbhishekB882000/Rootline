@echo off
rem Launch Load_Sim (load-test jig).
rem Setup (Python 3.12, .venv, requirements.lock): ..\_common\launch_tool.cmd.
title Load_Sim
rem The restart loop below handles errors, so launch_tool.cmd must not pause on them.
set "ROOTLINE_NO_PAUSE=1"

rem A crash with a run active: start again, and the run goes on (README, Unattended running).
rem Exit code 2 = setup failed (launch_tool.cmd already said why): don't restart.
:run
call "%~dp0..\_common\launch_tool.cmd" "Load_Sim" "load_sim.py" "can, webview, serial, bleak, openpyxl, reportlab" %*
set "RC=%errorlevel%"
if "%RC%"=="0" exit /b 0
if "%RC%"=="2" exit /b 2
"%~dp0.venv\Scripts\python.exe" "%~dp0session_store.py" --pending || goto :failed
echo Load_Sim stopped unexpectedly while a run was active. Starting it again in 10 s...
ping -n 11 127.0.0.1 >nul
goto :run

:failed
echo.
echo Load_Sim exited with an error (code %RC%). See the messages above, or the logs folder.
pause
exit /b %RC%
