# Remove ShackLog from Windows (as Administrator). The settings, backups and journal in %ProgramData%\ShackLog are
# kept unless -RemoveData is given. The database is not touched.
param([switch]$RemoveData)
$ErrorActionPreference = "Stop"
$prog = Join-Path $env:ProgramFiles "ShackLog"
$data = Join-Path $env:ProgramData "ShackLog"
if (Get-ScheduledTask -TaskName "ShackLog" -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName "ShackLog" -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName "ShackLog" -Confirm:$false
}
Get-CimInstance Win32_Process -Filter "Name like 'python%.exe'" | Where-Object { $_.CommandLine -like "*$prog*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Get-NetFirewallRule -DisplayName "ShackLog*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
Start-Sleep 1
if (Test-Path $prog) { Remove-Item -Recurse -Force $prog }
if ($RemoveData -and (Test-Path $data)) { Remove-Item -Recurse -Force $data }
Write-Host ("ShackLog removed" + $(if ($RemoveData) { " with its data." } else { "; settings and backups kept in $data." }))
