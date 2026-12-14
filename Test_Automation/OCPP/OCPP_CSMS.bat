@echo off
rem Start the test CSMS.
rem Setup (Python 3.12, .venv, requirements.lock): ..\_common\launch_tool.cmd.
title OCPP Test CSMS
call "%~dp0..\_common\launch_tool.cmd" "OCPP" "-m csms" "ocpp.v16, websockets, flask, pytest" %*
exit /b %errorlevel%
