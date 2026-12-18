@echo off
rem Double-click to try your changes on this PC before deploying.
rem Runs a private copy of the hosted portal at http://127.0.0.1:5173 with its own
rem test records (kept in the .wrangler folder). The live site and real records are not touched.
rem Port 5173 on 127.0.0.1: an address the Rootline Agent already accepts, so Launch works.
rem (npm run dev uses localhost:5173, a different site to the browser, so their data stays apart.)
setlocal
cd /d "%~dp0"
title Rootline - local test copy

echo.
echo ===== Rootline: test changes on this PC before deploying =====
echo A private copy of the portal will open at http://127.0.0.1:5173
echo It has its own test records. The live site is NOT touched.
echo.

netstat -ano | findstr ":5173 " | findstr LISTENING >nul
if not errorlevel 1 goto :busy

echo [1/3] Running the automatic checks...
call npx vitest run
if errorlevel 1 goto :checks_failed
goto :build

:checks_failed
echo.
echo Some automatic checks FAILED - see the messages above.
choice /m "Start the local copy anyway"
if errorlevel 2 goto :end

:build
echo.
echo [2/3] Building the website from the latest code...
call npx vite build --mode hosted --outDir dist-hosted
if errorlevel 1 goto :build_failed

echo.
echo [3/3] Starting the local copy. The browser opens in a few seconds.
echo Keep this window open while you test. Close it, or press Ctrl+C, to stop.
echo To start again with empty test records, delete the .wrangler folder.
echo.
if not defined ROOTLINE_NO_BROWSER start "" /min powershell -NoProfile -Command "Start-Sleep 8; Start-Process 'http://127.0.0.1:5173'"
call npx wrangler dev --local --ip 127.0.0.1 --port 5173 --var "ACCESS_TEAM_DOMAIN:" --var "ACCESS_AUD:" --var "DEV_USER:tester@example.com"
goto :end

:build_failed
echo.
echo The build FAILED - see the messages above. Fix that, then run this again.
goto :end

:busy
echo Something is already running on port 5173 - the local copy in another window, or npm run dev.
echo Close that window, then run this again.

:end
echo.
pause
