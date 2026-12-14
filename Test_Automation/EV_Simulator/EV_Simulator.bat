@echo off
rem Launch the EV Simulator tool.
rem Setup (Python 3.12, .venv, requirements.lock): ..\_common\launch_tool.cmd.
rem It needs the Bluetooth folder next to this one (for the look).
title EV Simulator
call "%~dp0..\_common\launch_tool.cmd" "EV_Simulator" "ev_simulator_app.py" "PySide6, pymodbus, serial" %*
exit /b %errorlevel%
