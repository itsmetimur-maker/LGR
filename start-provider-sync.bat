@echo off
chcp 65001 >nul
cd /d "%~dp0"
call start.bat --provider-sync %*
exit /b %errorlevel%
