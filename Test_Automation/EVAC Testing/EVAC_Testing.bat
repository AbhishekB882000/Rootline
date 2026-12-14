@echo off
rem Launch EVAC Testing (web UI on http://127.0.0.1:5300).
rem Setup (Python 3.12, .venv, requirements.lock): ..\_common\launch_tool.cmd.
rem It reuses the Bluetooth, Load_Sim, RMS, Energy Meter and EV_Simulator folders next to
rem this one (read-only); without them those drivers fall back to manual or the tests are NOT RUN.
title EVAC Testing
call "%~dp0..\_common\launch_tool.cmd" "EVAC Testing" "evac_app.py" "yaml, flask, websockets, cryptography, serial, reportlab, pymodbus" %*
exit /b %errorlevel%
