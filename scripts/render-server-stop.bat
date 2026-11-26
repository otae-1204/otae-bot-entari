@echo off
title otae Render Server stop
cd /d "%~dp0.."
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\render-server\render-server.ps1" -Action stop %*
set code=%errorlevel%
exit /b %code%
