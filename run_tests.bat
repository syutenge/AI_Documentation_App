@echo off
rem Run Grimoire's automated tests (about one minute). Needs no AI model.
setlocal
cd /d "%~dp0"
title Grimoire tests

if not exist ".venv\Scripts\python.exe" (
  echo Grimoire is not set up yet. Double-click setup.bat first.
  pause
  exit /b 1
)
echo Running the automated tests...
echo.
".venv\Scripts\python.exe" -m pytest -q
if errorlevel 1 (
  echo.
  echo Some tests FAILED. See the messages above.
) else (
  echo.
  echo All tests passed.
)
pause
