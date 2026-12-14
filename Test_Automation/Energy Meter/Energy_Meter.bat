@echo off
rem Launch the Energy Meter tool.
rem Setup (Python 3.12, .venv, requirements.lock): ..\_common\launch_tool.cmd.
title Energy Meter
call "%~dp0..\_common\launch_tool.cmd" "Energy Meter" "energy_meter_app.py" "webview, serial" %*
exit /b %errorlevel%
