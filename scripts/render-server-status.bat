@echo off
title otae Render Server status
cd /d "%~dp0.."
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\render-server\render-server.ps1" -Action status %*
set code=%errorlevel%
pause
exit /b %code%
