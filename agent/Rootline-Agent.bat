@echo off
rem Rootline Agent: the local API the portal uses to launch tools (127.0.0.1:47800 only).
rem   Rootline-Agent.bat                      run it (keep the window open)
rem   Rootline-Agent.bat --install-autostart  start it when you sign in
rem   Rootline-Agent.bat --remove-autostart   stop doing that
setlocal
title Rootline Agent
cd /d "%~dp0"

set "NODE=node"
if exist "%~dp0..\runtime\node\node.exe" set "NODE=%~dp0..\runtime\node\node.exe"
if exist "%~dp0node.exe" set "NODE=%~dp0node.exe"
"%NODE%" -e "const [a,b]=process.versions.node.split('.').map(Number);process.exit(a>22||(a===22&&b>=12)?0:1)" >nul 2>nul
if errorlevel 1 (
  echo Rootline Agent needs Node.js 22.12 or newer. Install it from https://nodejs.org, then start this again.
  pause
  exit /b 1
)

"%NODE%" "%~dp0agent.mjs" %*
if errorlevel 1 (
  echo.
  echo Rootline Agent stopped with an error ^(see above^).
  pause
  exit /b 1
)
endlocal
