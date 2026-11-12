@echo off
chcp 65001 >nul
cd /d "%~dp0backend"
echo === Тесты сервера и ИИ-модуля ===
"..\.venv\Scripts\python.exe" -m pytest tests -q -s
echo.
echo === Проверка производительности: 2000 узлов через API ===
"..\.venv\Scripts\python.exe" -m lifegraph.stress 2000
pause
