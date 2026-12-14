@echo off
rem Launch the Oscilloscope tool.
rem Setup (Python 3.12, .venv, requirements.lock): ..\_common\launch_tool.cmd.
rem The Bluetooth folder next to this one provides the shared look (optional).
title Oscilloscope
call "%~dp0..\_common\launch_tool.cmd" "Oscilloscope" "oscilloscope_app.py" "PySide6, numpy, pyqtgraph, pyvisa, reportlab" %*
exit /b %errorlevel%
