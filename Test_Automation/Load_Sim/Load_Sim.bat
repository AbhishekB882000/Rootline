@echo off
rem Launch Load_Sim (load-test jig).
rem Setup (Python 3.12, .venv, requirements.lock): ..\_common\launch_tool.cmd.
title Load_Sim
rem The restart loop below handles errors, so launch_tool.cmd must not pause on them.
set "ROOTLINE_NO_PAUSE=1"

rem A crash with a run active: start again, and the run goes on (README, Unattended running).
rem Exit code 2 = setup failed (launch_tool.cmd already said why): don't restart.
rem At most 5 restarts in a row [B4-002]: a run that lasted over 10 minutes resets the count.
set /a TRIES=0
:run
for /f %%t in ('powershell -NoProfile -Command "[DateTimeOffset]::UtcNow.ToUnixTimeSeconds()"') do set "T0=%%t"
call "%~dp0..\_common\launch_tool.cmd" "Load_Sim" "load_sim.py" "can, webview, serial, bleak, openpyxl, reportlab" %*
set "RC=%errorlevel%"
if "%RC%"=="0" exit /b 0
if "%RC%"=="2" exit /b 2
"%~dp0.venv\Scripts\python.exe" "%~dp0session_store.py" --pending || goto :failed
set "ELAPSED=0"
for /f %%e in ('powershell -NoProfile -Command "[DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - %T0%"') do set "ELAPSED=%%e"
if %ELAPSED% GTR 600 set /a TRIES=0
set /a TRIES+=1
if %TRIES% GTR 5 goto :gave_up
echo Load_Sim stopped unexpectedly while a run was active. Starting it again in 10 s (restart %TRIES% of 5)...
timeout /t 10 /nobreak >nul
goto :run

:gave_up
echo.
echo Load_Sim stopped after 5 restarts in a row. The run is not restarted again.
echo See %LOCALAPPDATA%\Rootline\Logs\LOAD-SIM.log, fix the cause, then start Load_Sim: the run resumes.
pause
exit /b 1

:failed
echo.
echo Load_Sim exited with an error (code %RC%). See the messages above, or the logs folder.
pause
exit /b %RC%
