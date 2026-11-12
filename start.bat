@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Не найдено окружение .venv в папке %~dp0
  echo Создайте его командой:  py -3.12 -m venv .venv
  echo и установите пакеты:    .venv\Scripts\pip install -r requirements.txt
  pause
  exit /b 1
)
".venv\Scripts\python.exe" backend\run.py %*
pause
