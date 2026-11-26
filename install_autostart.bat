@echo off
REM Double-click: start Advisor hidden at every Windows login
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_autostart.ps1"
