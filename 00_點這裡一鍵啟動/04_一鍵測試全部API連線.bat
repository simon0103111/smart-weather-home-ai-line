@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\test_all_apis.ps1"
pause
