@echo off
rem Launch the Calibration tool.
rem Setup (Python 3.12, .venv, requirements.lock): ..\_common\launch_tool.cmd.
rem It needs the Bluetooth and Energy Meter folders next to this one.
title Calibration
call "%~dp0..\_common\launch_tool.cmd" "Calibration" "calibration_app.py" "PySide6, bleak, serial, reportlab" %*
exit /b %errorlevel%
