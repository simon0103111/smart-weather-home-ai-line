@echo off
cd /d "%~dp0"
echo [Calendar Sync Test] Starting standalone web server + mobile HTTPS tunnel...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\launch_test.ps1"
echo.
pause
