@echo off
REM Double-click: allow your phone (Tailscale only) to reach the dashboard. Accept the admin prompt.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0allow_phone_access.ps1"
