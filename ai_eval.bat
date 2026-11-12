@echo off
chcp 65001 >nul
cd /d "%~dp0backend"
echo === Проверка ИИ на эталонных фразах ===
echo Нужна запущенная Ollama и скачанная модель. Ваши данные не затрагиваются.
echo Другая модель:  ai_eval.bat --model qwen3:4b-instruct      Часть фраз:  ai_eval.bat --only 1-10
echo.
"..\.venv\Scripts\python.exe" -m lifegraph.ai.eval %*
pause
