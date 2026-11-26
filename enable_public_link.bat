@echo off
rem Makes the dashboard reachable from ANY browser via a permanent https link (Tailscale Funnel).
rem Needs: Tailscale installed and signed in on this PC, and a PIN of 6+ characters in config.json.
cd /d "%~dp0"
for /f "usebackq delims=" %%p in (`powershell -NoProfile -Command "(Get-Content config.json -Raw | ConvertFrom-Json).app.pin"`) do set PIN=%%p
if "%PIN%"=="" goto nopin
powershell -NoProfile -Command "if (('%PIN%').Length -lt 6) { exit 1 }" || goto nopin
set TS=tailscale
if exist "C:\Program Files\Tailscale\tailscale.exe" set TS="C:\Program Files\Tailscale\tailscale.exe"
echo Turning on the permanent link... (if a web page asks you to enable Funnel, click Enable)
%TS% funnel --bg 8000 > data\funnel.txt 2>&1
type data\funnel.txt
%TS% funnel status > data\funnel_status.txt 2>&1
type data\funnel_status.txt
echo.
echo The https://....ts.net link above is your permanent dashboard address.
timeout /t 30
exit /b 0
:nopin
echo Refusing to publish: set a PIN of at least 6 characters first.
timeout /t 30
exit /b 1
