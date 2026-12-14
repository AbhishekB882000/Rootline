@echo off
rem Load_Sim: find out why Windows blocks the Bluetooth module on this laptop (read-only).
rem Right-click > Run as administrator for the full details. The report goes to %%LOCALAPPDATA%%\Rootline\Logs.
title Load_Sim BLE policy check
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0ble_policy_check.ps1"
echo.
pause
