@echo off
rem Restarts Advisor on the latest code, keeps the PC awake on mains power, and writes a short report.
cd /d "%~dp0"
set REPORT=data\setup_report.txt
echo Advisor setup report %date% %time% > %REPORT%
echo Stopping running Advisor copies...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*-m advisor serve*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Add-Content '%REPORT%' ('stopped pid ' + $_.ProcessId) }"
timeout /t 3 /nobreak >nul
powercfg /change standby-timeout-ac 0 && echo sleep on AC: never >> %REPORT%
powercfg /change hibernate-timeout-ac 0 >nul 2>nul
schtasks /run /tn Advisor >> %REPORT% 2>&1
echo Waiting for Advisor to start...
timeout /t 15 /nobreak >nul
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing http://localhost:8000/api/status; 'api status: ' + $r.StatusCode } catch { 'api status: ' + $_.Exception.Response.StatusCode.value__ }" >> %REPORT%
set TS=
where tailscale >nul 2>nul && set TS=tailscale
if exist "C:\Program Files\Tailscale\tailscale.exe" set TS="C:\Program Files\Tailscale\tailscale.exe"
if defined TS (echo tailscale: installed >> %REPORT% & %TS% status >> %REPORT% 2>&1 & %TS% funnel status >> %REPORT% 2>&1) else (echo tailscale: NOT installed >> %REPORT%)
type %REPORT%
echo.
echo Done. This window closes in 20 seconds.
timeout /t 20 >nul
