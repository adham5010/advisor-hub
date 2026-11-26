# Start Advisor automatically (hidden, no window) every time you log in to Windows.
# Run once:  right-click this file -> "Run with PowerShell"   (run start.bat once first)
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$pyw = Join-Path $dir ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pyw)) { Write-Host "Run start.bat once first (it installs Python packages)."; Start-Sleep -Seconds 15; exit 1 }
$action   = New-ScheduledTaskAction -Execute $pyw -Argument "-m advisor serve" -WorkingDirectory $dir
$trigger  = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
            -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5) -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName "Advisor" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName "Advisor"
Write-Host "Done. Advisor now starts hidden at every login: http://localhost:8000"
Write-Host "Logs: $dir\data\app.log   |   Remove: Unregister-ScheduledTask -TaskName Advisor"
Start-Sleep -Seconds 15
