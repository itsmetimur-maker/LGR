@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" backend\provider_sync.py %*
) else (
  echo .venv не найден. Запуск через системный Python.
  python backend\provider_sync.py %*
)
set result=%errorlevel%
pause
exit /b %result%
