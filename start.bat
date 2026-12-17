@echo off
rem Start Grimoire and open it in the browser. Close this window (or press Ctrl+C) to stop it.
setlocal
cd /d "%~dp0"
title Grimoire (close this window to stop)

if not exist ".venv\Scripts\python.exe" (
  echo Grimoire is not set up yet. Double-click setup.bat first.
  pause
  exit /b 1
)
if not exist ".env" (
  echo The settings file is missing. Double-click setup.bat first.
  pause
  exit /b 1
)

echo Starting Grimoire. Your browser will open when it is ready.
echo Keep this window open while you use Grimoire.
echo To stop it, close this window (or press Ctrl+C, then Y when asked "Terminate batch job").
echo.
set GRIMOIRE_OPEN_BROWSER=1
".venv\Scripts\python.exe" main.py
echo.
echo Grimoire has stopped.
pause
