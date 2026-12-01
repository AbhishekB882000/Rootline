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

echo Starting Rootline. The dashboard will open in your browser.
echo Close this window or press Ctrl+C to stop the server.
node "node_modules\vite\bin\vite.js" --open
pause
