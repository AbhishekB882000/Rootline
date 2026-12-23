@echo off
title Rootline - Validation Portal
cd /d "%~dp0"

rem A release zip brings its own Node (runtime\node\node.exe); otherwise Node from PATH.
set "NODE=node"
if exist "%~dp0runtime\node\node.exe" set "NODE=%~dp0runtime\node\node.exe"
"%NODE%" --version >nul 2>nul
if errorlevel 1 (
  echo Node.js not found. Install Node.js 22 LTS ^(22.12 or a later 22.x^) from https://nodejs.org and try again.
  pause
  exit /b 1
)
"%NODE%" -p "'Using Node.js ' + process.version + ' (' + process.execPath + ')'"

"%NODE%" -e "const [a,b]=process.versions.node.split('.').map(Number);process.exit(a>22||(a===22&&b>=12)?0:1)"
if errorlevel 1 (
  echo This Node.js version is too old. Install Node.js 22 LTS ^(22.12 or a later 22.x^) from https://nodejs.org and try again.
  pause
  exit /b 1
)
"%NODE%" -e "process.exit(Number(process.versions.node.split('.')[0])>22?1:0)"
if errorlevel 1 echo Note: Rootline is supported on Node.js 22 LTS. This newer version is not tested; install Node.js 22 if something does not work.

rem The Rootline agent (127.0.0.1:47800) launches the tools and keeps the records, for this page
rem and for the hosted portal. One that is already running is reused.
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
echo The Rootline agent did not start, so tools can't be launched and records are read-only.
echo See the "Rootline Agent" window for the reason.
:agent_ok

if not exist "%~dp0dist\index.html" goto developer

rem Release: the built portal, served as static files on http://localhost:5173, or on ports.portal
rem from config.json (no dev server). serve.mjs opens the browser once it listens, on that port.
echo Starting Rootline. The dashboard opens in your browser.
echo Close this window to stop the portal (the agent keeps running in its own window).
"%NODE%" "%~dp0server\serve.mjs" --open
pause
exit /b

:developer
echo Developer mode: no built portal (dist\index.html), running the Vite dev server.
rem A missing or copied node_modules that doesn't run on this PC is installed again, exactly as
rem package-lock.json says. Vite runs through node directly: npm's .cmd wrappers break on a folder
rem name with "&" in it.
"%NODE%" "node_modules\vite\bin\vite.js" --version >nul 2>nul
if errorlevel 1 (
  echo Installing dependencies with npm ci. This needs internet and takes a few minutes...
  call npm ci
  if errorlevel 1 (
    echo npm ci failed.
    pause
    exit /b 1
  )
)
"%NODE%" "node_modules\vite\bin\vite.js" --open
pause
exit /b

:agent_up
powershell -NoProfile -NonInteractive -Command "try { $null = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:47800/v1/health; exit 0 } catch { exit 1 }" >nul 2>nul
exit /b %errorlevel%
