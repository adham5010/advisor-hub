@echo off
rem Signs this PC in to Tailscale. The login link is saved to data\ts_login.txt.
cd /d "%~dp0"
set TS="C:\Program Files\Tailscale\tailscale.exe"
echo Waiting for you to sign in to Tailscale in the browser...
%TS% login --hostname advisor-pc > data\ts_login.txt 2>&1
%TS% status > data\ts_status.txt 2>&1
type data\ts_status.txt
timeout /t 15
