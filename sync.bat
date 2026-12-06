@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Не найдено виртуальное окружение .venv.
  exit /b 1
)
".venv\Scripts\python.exe" backend\sync_data.py %*
exit /b %errorlevel%
