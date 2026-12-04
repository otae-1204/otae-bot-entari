@echo off
title otae-Bot Entari Stop
cd /d "%~dp0.."

echo ========================================
echo   otae Bot Entari Stop
echo   %date% %time%
echo ========================================

powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\stop.ps1"

exit /b %errorlevel%
