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
  echo Rootline Agent needs Node.js 22 LTS ^(22.12 or a later 22.x^). Install it from https://nodejs.org, then start this again.
  pause
  exit /b 1
)
"%NODE%" -e "process.exit(Number(process.versions.node.split('.')[0])>22?1:0)" >nul 2>nul
if errorlevel 1 echo Note: Rootline is supported on Node.js 22 LTS. This newer version is not tested; install Node.js 22 if something does not work.

"%NODE%" "%~dp0agent.mjs" %*
if errorlevel 1 (
  echo.
  echo Rootline Agent stopped with an error ^(see above^).
  pause
  exit /b 1
)
endlocal
