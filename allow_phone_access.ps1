# Lets your phone reach the dashboard over Tailscale ONLY (not your Wi-Fi, not the internet).
# Run once as Administrator: right-click -> "Run with PowerShell" (accept the admin prompt).
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  Start-Process powershell "-ExecutionPolicy Bypass -File `"$PSCommandPath`"" -Verb RunAs; exit
}
New-NetFirewallRule -DisplayName "Advisor 8000 (Tailscale only)" -Direction Inbound -Protocol TCP -LocalPort 8000 `
  -RemoteAddress 100.64.0.0/10 -Action Allow -Profile Any | Out-Null
Write-Host "Firewall rule added: port 8000 open to Tailscale devices (100.64.0.0/10) only."
Start-Sleep -Seconds 15
