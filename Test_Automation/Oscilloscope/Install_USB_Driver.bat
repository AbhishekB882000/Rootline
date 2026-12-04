@echo off
rem USB driver for oscilloscopes (USB Test and Measurement class). Windows has none of its own, so
rem a scope on a USB cable can't be used until NI-VISA (or Keysight IO Libraries) is installed.
rem Needed once per PC; asks for administrator permission. A scope on the network needs no driver.
title Oscilloscope USB driver (NI-VISA)
rem The NI installer runs reg.exe; a company policy that blocks it makes the installation fail halfway.
reg query "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion" /v ProductName >nul 2>nul || goto :policy
where winget >nul 2>nul || goto :manual
echo Installing NI-VISA from ni.com. This needs internet and can take 10 to 20 minutes.
echo Continuing accepts the NI software licence: https://www.ni.com/en/about-ni/legal/software-license-agreement.html
echo Click Yes when Windows asks for permission.
pause
winget install --id NI.ni-visa --exact --source winget --silent --accept-package-agreements --accept-source-agreements
if errorlevel 1 goto :manual
echo.
echo Done. Unplug the scope's USB cable and plug it in again (restart Windows if it asks for it),
echo then open Oscilloscope and click Scan Instruments.
pause
exit /b 0

:policy
echo A company policy on this Windows account blocks registry tools, and the NI-VISA installer needs them.
echo Nothing was installed. Please ask your IT team:
echo.
echo   Install NI-VISA 26.5 or newer from ni.com on this PC, for a USB oscilloscope.
echo   The installer fails with error -125083 under my account because the policy
echo   DisableRegistryTools blocks reg.exe. Please install it with an account without that policy.
echo.
echo Without the driver, a scope with a LAN port still works: enter its IP address in the tool.
pause
exit /b 1

:manual
echo.
echo NI-VISA was not installed automatically. Download it from the page that opens now:
echo https://www.ni.com/en/support/downloads/drivers/download.ni-visa.html
start "" "https://www.ni.com/en/support/downloads/drivers/download.ni-visa.html"
pause
exit /b 1
