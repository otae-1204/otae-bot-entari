@echo off
title otae Render Server start
cd /d "%~dp0.."
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\render-server\render-server.ps1" -Action start %*
set code=%errorlevel%
pause
exit /b %code%
