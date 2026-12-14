@echo off
rem Launch the Exicom RMS Logger.
rem Setup (Python 3.12, .venv, requirements.lock): ..\_common\launch_tool.cmd.
title Exicom RMS Logger
where mqttx >nul 2>nul || echo MQTTX was not found. Sessions need it: npm install -g mqttx
call "%~dp0..\_common\launch_tool.cmd" "RMS" "app.py" "flask, flask_sock, openpyxl, reportlab" %*
exit /b %errorlevel%
