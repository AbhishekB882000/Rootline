@echo off
rem Launch Bluetooth ATE.
rem Setup (Python 3.12, .venv, requirements.lock): ..\_common\launch_tool.cmd.
title Bluetooth ATE
call "%~dp0..\_common\launch_tool.cmd" "Bluetooth" "main.py" "PySide6, bleak, reportlab, openpyxl" %*
exit /b %errorlevel%
