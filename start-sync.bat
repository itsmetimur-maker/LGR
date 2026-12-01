@echo off
chcp 65001 >nul
cd /d "%~dp0"
call start.bat --cloud-sync --cloud-setup --remember-cloud-password %*
exit /b %errorlevel%
