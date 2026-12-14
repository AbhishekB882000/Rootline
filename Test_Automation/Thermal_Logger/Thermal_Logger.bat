@echo off
rem Launch the MW100 Thermal Logger.
rem Setup (Python 3.12, .venv, requirements.lock): ..\_common\launch_tool.cmd.
title MW100 Thermal Logger
call "%~dp0..\_common\launch_tool.cmd" "Thermal_Logger" "thermal_logger.py" "requests, openpyxl" %*
if errorlevel 1 exit /b %errorlevel%
echo.
echo Logging stopped. The session folder is shown above.
pause
exit /b 0
