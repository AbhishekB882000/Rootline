@echo off
rem Launch the DLB web dashboard.
rem Setup (Python 3.12, .venv, requirements.lock): ..\_common\launch_tool.cmd.
title DLB Intercharger Monitor
call "%~dp0..\_common\launch_tool.cmd" "DLB" "app.py" "flask_socketio, serial, openpyxl, PyQt5" %*
exit /b %errorlevel%
