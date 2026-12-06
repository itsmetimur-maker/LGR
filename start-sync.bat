@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Облачная синхронизация временно отключена. Запускается локальная версия LifeGraph.
call start.bat %*
exit /b %errorlevel%
