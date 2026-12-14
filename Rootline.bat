@echo off
title Rootline - Validation Portal
cd /d "%~dp0"

where npm >nul 2>nul
if errorlevel 1 (
  echo Node.js/npm not found. Install Node.js from https://nodejs.org and try again.
  pause
  exit /b 1
)

node -e "const [a,b]=process.versions.node.split('.').map(Number);process.exit((a===20&&b>=19)||(a===22&&b>=12)||a>22?0:1)"
if errorlevel 1 (
  echo This Node.js version is too old. Install version 22 or newer from https://nodejs.org and try again.
  pause
  exit /b 1
)

rem A missing or copied node_modules that doesn't run on this PC is installed again.
rem Vite runs through node directly: npm's .cmd wrappers break on a folder name with "&" in it.
node "node_modules\vite\bin\vite.js" --version >nul 2>nul
if errorlevel 1 (
  echo Installing dependencies. This needs internet and takes a few minutes...
  call npm install
  if errorlevel 1 (
    echo npm install failed.
    pause
    exit /b 1
  )
)

rem The Rootline agent (127.0.0.1:47800) launches the tools, for this page and for the hosted
rem portal. One that is already running is reused; otherwise it starts in its own window.
call :agent_up
if not errorlevel 1 goto agent_ok
echo Starting the Rootline agent...
start "Rootline Agent" /min "%~dp0agent\Rootline-Agent.bat"
set /a AGENT_WAIT=0
:agent_wait
timeout /t 1 /nobreak >nul
call :agent_up
if not errorlevel 1 goto agent_ok
set /a AGENT_WAIT+=1
if %AGENT_WAIT% lss 10 goto agent_wait
echo The Rootline agent did not start, so tools can't be launched from the portal.
echo See the "Rootline Agent" window for the reason.
:agent_ok

echo Starting Rootline. The dashboard will open in your browser.
echo Close this window or press Ctrl+C to stop the server.
node "node_modules\vite\bin\vite.js" --open
pause
exit /b

:agent_up
powershell -NoProfile -NonInteractive -Command "try { $null = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:47800/v1/health; exit 0 } catch { exit 1 }" >nul 2>nul
exit /b %errorlevel%
