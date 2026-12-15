@echo off
echo Developer build. Official releases come from GitHub Releases.
rem Make a zip of this project to give to someone (developer fallback; official releases come from CI).
rem The zip holds exactly what git tracks at HEAD (git archive), so keys, certificates, per-PC
rem settings, logs and results can never be in it [B5-001, B7-003]. Records in the portal live on
rem this PC: share those with Export backup in the user menu.
setlocal EnableExtensions
title Package Rootline
cd /d "%~dp0"
git rev-parse --is-inside-work-tree >nul 2>&1 || (echo This folder is not a git clone. Package from a clone. & pause & exit /b 1)
for /f %%s in ('git status --porcelain') do (echo Commit or stash your changes first. Packaging needs a clean tree. & pause & exit /b 1)
for /f %%d in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd_HH-mm-ss"') do set "STAMP=%%d"
for /f %%v in ('git describe --tags --always') do set "VER=%%v"
set "ZIP=%~dp0dist-release\Rootline_%VER%_%STAMP%.zip"
if not exist "%~dp0dist-release" mkdir "%~dp0dist-release"
git archive --format=zip -o "%ZIP%" HEAD || (echo git archive failed & pause & exit /b 1)
echo Created "%ZIP%"
pause
