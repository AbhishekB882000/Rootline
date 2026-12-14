@echo off
rem Run the OCPP library demo.
rem Setup (Python 3.12, .venv, requirements.lock): ..\_common\launch_tool.cmd.
title OCPP Demo
call "%~dp0..\_common\launch_tool.cmd" "OCPP" "examples\demo.py" "ocpp.v16, websockets, pytest" %*
if errorlevel 1 exit /b %errorlevel%
echo.
pause
exit /b 0
