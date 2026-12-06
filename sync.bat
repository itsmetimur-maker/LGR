@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" backend\sync_data.py %*
) else (
  echo .venv не найден. Запуск через системный Python.
  python backend\sync_data.py %*
)
exit /b %errorlevel%
