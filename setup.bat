@echo off
rem Grimoire first-time setup: double-click once. Safe to run again.
setlocal
cd /d "%~dp0"
title Grimoire setup
echo.
echo === Grimoire setup ===
echo.

where py >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Install Python 3.12 from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" during installation, then run this file again.
  goto :fail
)
py -3.12 --version >nul 2>nul
if errorlevel 1 (
  echo Python 3.12 was not found. Install Python 3.12 from https://www.python.org/downloads/
  goto :fail
)

if not exist ".venv\Scripts\python.exe" (
  echo [1/4] Creating the Python environment...
  py -3.12 -m venv .venv || goto :fail
) else (
  echo [1/4] Python environment already exists.
)

echo [2/4] Installing the required packages ^(a few minutes the first time^)...
".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet || goto :fail
".venv\Scripts\python.exe" -m pip install -r requirements.txt --quiet || goto :fail

echo [3/4] Preparing the settings file...
".venv\Scripts\python.exe" -m scripts.first_setup || goto :fail
if not exist "assets\reference.docx" ".venv\Scripts\python.exe" -m scripts.build_assets

echo [4/4] Checking the AI model...
where ollama >nul 2>nul
if errorlevel 1 (
  echo Ollama is not installed. Install it from https://ollama.com/download and run this file again.
  goto :fail
)
for /f "tokens=1,* delims==" %%a in ('findstr /b "MODEL_NAME=" .env') do set MODEL=%%b
if "%MODEL%"=="" set MODEL=qwen3:8b
echo Downloading %MODEL% if it is not there yet ^(about 5 GB the first time^)...
ollama pull %MODEL% || goto :fail

echo.
echo Setup finished. Double-click start.bat to open Grimoire.
pause
exit /b 0

:fail
echo.
echo Setup did not finish. Read the message above, fix it, then run setup.bat again.
pause
exit /b 1
