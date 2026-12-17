@echo off
rem Delete all of Grimoire's saved data (accounts, chats, finalized documents, exported files) after a backup.
setlocal
cd /d "%~dp0"
title Reset Grimoire

if not exist ".venv\Scripts\python.exe" (
  echo Grimoire is not set up yet, so there is nothing to reset.
  pause
  exit /b 1
)

echo Reset Grimoire: this deletes every account, chat, finalized document and exported file.
echo Close the Grimoire window first if it is open.
echo.
".venv\Scripts\python.exe" -m scripts.reset_data
echo.
pause
