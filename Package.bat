@echo off
rem Make a clean zip of this project to give to someone, next to the project folder.
rem Leaves out what is rebuilt on their PC (node_modules, .venv) and this PC's own
rem logs, reports and settings. Records in the portal live in the browser: share those with
rem Export backup in the user menu.
title Package Rootline
setlocal
set "ROOT=%~dp0"
set "ROOT=%ROOT:~0,-1%"
set "STAGE=%TEMP%\Rootline_package\Rootline"
for /f %%D in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd"') do set "STAMP=%%D"
for %%P in ("%ROOT%\..") do set "ZIP=%%~fP\Rootline_%STAMP%.zip"

echo Copying project files...
if exist "%TEMP%\Rootline_package" rmdir /s /q "%TEMP%\Rootline_package"
robocopy "%ROOT%" "%STAGE%" /E /NFL /NDL /NJH /NJS /NP ^
  /XD node_modules dist .venv __pycache__ .pytest_cache .vite captures "%ROOT%\Test_Automation\Bluetooth\logs" ^
      "%ROOT%\Test_Automation\Serial\logs" "%ROOT%\Test_Automation\Bluetooth\reports" ^
      "%ROOT%\Test_Automation\DLB\Logs" "%ROOT%\Test_Automation\OCPP\logs" "%ROOT%\Test_Automation\OCPP\csms_data" ^
      "%ROOT%\Test_Automation\RMS\logs" "%ROOT%\Test_Automation\Thermal_Logger\logs" ^
      "%ROOT%\Test_Automation\Load_Sim\logs" "%ROOT%\Test_Automation\Energy Meter\logs" ^
      "%ROOT%\Test_Automation\Calibration\logs" "%ROOT%\Test_Automation\Calibration\sessions" ^
      "%ROOT%\Test_Automation\Calibration\reports" ^
      "%ROOT%\Test_Automation\Oscilloscope\logs" "%ROOT%\Test_Automation\Oscilloscope\sessions" "%ROOT%\Test_Automation\EV_Simulator\logs" ^
      "%ROOT%\Test_Automation\EVAC Testing\logs" "%ROOT%\Test_Automation\EVAC Testing\Results" ^
      "%ROOT%\Test_Automation\EVAC Testing\certs" "%ROOT%\Test_Automation\EVAC Testing\sim_assets" ^
  /XF serial_settings.json brownout.json energy_meter_settings.json "%ROOT%\Test_Automation\DLB\settings.json" *.tsbuildinfo *.pyc ^
      profiles.json settings_config.json automation_config.json power_restore.json ^
      can_adapter.json auto_load.json load_sim_settings.json load_sim_session.json* calibration_settings.json oscilloscope_settings.json ev_simulator_settings.json thermal_logger_settings.json ^
      *.json.bak
if errorlevel 8 goto :failed

echo Creating the zip...
powershell -NoProfile -Command "Compress-Archive -Path $env:STAGE -DestinationPath $env:ZIP -Force"
if errorlevel 1 goto :failed
rmdir /s /q "%TEMP%\Rootline_package"
echo.
echo Done: %ZIP%
pause
exit /b 0

:failed
echo.
echo Packaging failed. See the messages above.
pause
exit /b 1
