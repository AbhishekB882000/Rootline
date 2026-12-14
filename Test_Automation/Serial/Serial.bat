@echo off
rem Launch the Serial Debug dashboard.
rem Setup (Python 3.12, .venv, requirements.lock): ..\_common\launch_tool.cmd.
title Serial Debug
call "%~dp0..\_common\launch_tool.cmd" "Serial" "main.py" "PySide6" %*
exit /b %errorlevel%
