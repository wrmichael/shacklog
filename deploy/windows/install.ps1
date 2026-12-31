# Install or update ShackLog on Windows 10 / 11. Run from the repo folder in PowerShell as Administrator:
#   powershell -ExecutionPolicy Bypass -File deploy\windows\install.ps1
# Needs Python 3.9 or newer from python.org (installed for all users, or at least not the Microsoft Store one).
# Program: %ProgramFiles%\ShackLog. Settings and state (passwords, backups): %ProgramData%\ShackLog, readable only by
# SYSTEM and Administrators. Runs at boot as the "ShackLog" scheduled task (as SYSTEM). Then open http://localhost:7373/,
# Settings, and give the database (or create one there).
param([string]$Python = "", [int]$WebPort = 7373, [int]$ReceivePort = 2333)
$ErrorActionPreference = "Stop"

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw "Run this in PowerShell as Administrator." }
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
if (-not (Test-Path (Join-Path $repo "shacklog\server.py"))) { throw "Run it from the ShackLog repo (deploy\windows)." }

# Python: the one given, else py -3, else python on the PATH; not the Store's app alias (SYSTEM cannot run it)
function Get-PythonExe([string]$cmd, [string[]]$pre) {
    try { $p = & $cmd @pre -c "import sys; print(sys.executable)" 2>$null; if ($LASTEXITCODE -eq 0) { return "$p".Trim() } } catch {}
    return ""
}
$py = ""
if ($Python) { $py = Get-PythonExe $Python @() }
if (-not $py) { $py = Get-PythonExe "py" @("-3") }
if (-not $py) { $py = Get-PythonExe "python" @() }
if (-not $py -or $py -like "*\WindowsApps\*") { throw "Python 3.9 or newer from python.org is needed (not the Microsoft Store one). Or give -Python C:\path\python.exe" }
$ver = & $py -c "import sys; print('%d.%d' % sys.version_info[:2])"
if ([version]$ver -lt [version]"3.9") { throw "Python $ver is too old: 3.9 or newer is needed." }
$pyw = Join-Path (Split-Path $py) "pythonw.exe"
if (-not (Test-Path $pyw)) { $pyw = $py }
Write-Host "Python $ver at $py"

$prog = Join-Path $env:ProgramFiles "ShackLog"
$data = Join-Path $env:ProgramData "ShackLog"
$task = "ShackLog"

# stop a running copy before the files are replaced
if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
    Start-Sleep 2
}
Get-CimInstance Win32_Process -Filter "Name like 'python%.exe'" | Where-Object { $_.CommandLine -like "*$prog*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

New-Item -ItemType Directory -Force (Join-Path $prog "static") | Out-Null
Copy-Item (Join-Path $repo "shacklog\*.py"), (Join-Path $repo "shacklog\schema.sql") $prog -Force
Copy-Item (Join-Path $repo "shacklog\static\index.html") (Join-Path $prog "static") -Force

# PyMySQL (pure Python, MIT) into the program folder: no change to the Python install
if (-not (Test-Path (Join-Path $prog "vendor\pymysql"))) {
    & $py -m pip install --disable-pip-version-check --no-warn-script-location --target (Join-Path $prog "vendor") "PyMySQL>=1.0"
    if ($LASTEXITCODE -ne 0) { throw "PyMySQL was not installed (pip)." }
}

# settings: the example the first time; the web port and receive port given
New-Item -ItemType Directory -Force (Join-Path $data "state") | Out-Null
$ini = Join-Path $data "shacklog.ini"
if (-not (Test-Path $ini)) {
    $t = Get-Content (Join-Path $repo "config.example.ini") -Raw
    $t = $t -replace "(?m)^option_file\s*=.*$", "; option_file = $data\db.cnf"
    $t = $t -replace "(?ms)(\[web\].*?^port\s*=\s*)\d+", "`${1}$WebPort"
    $t = $t -replace "(?ms)(\[receive\].*?^port\s*=\s*)\d+", "`${1}$ReceivePort"
    $t = $t -replace "(?m)(\[rigdeck\]\r?\n(;[^\r\n]*\r?\n)*)([^\[;\r\n][^\r\n]*\r?\n)+", "`${1}`r`n"
    [IO.File]::WriteAllText($ini, $t, (New-Object Text.UTF8Encoding $false))
}
$cnf = Join-Path $data "db.cnf"
if (-not (Test-Path $cnf)) { [IO.File]::WriteAllText($cnf, "[client]`r`n") }
# passwords live here: SYSTEM and Administrators only
& icacls $data /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" /T /Q | Out-Null

# firewall: the web page and the ADIF receive port, on private networks
function Get-IniPort([string]$text, [string]$sec, [int]$def) {
    $m = [regex]::Match($text, "(?ms)^\[$sec\][^\[]*?^port\s*=\s*(\d+)")
    if ($m.Success) { return [int]$m.Groups[1].Value } else { return $def }
}
$it = Get-Content $ini -Raw
$port = Get-IniPort $it "web" $WebPort; $rx = Get-IniPort $it "receive" $ReceivePort
Get-NetFirewallRule -DisplayName "ShackLog*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName "ShackLog web page" -Direction Inbound -Protocol TCP -LocalPort $port -Profile Private,Domain -Action Allow | Out-Null
if ($rx -gt 0) {
    New-NetFirewallRule -DisplayName "ShackLog ADIF (TCP)" -Direction Inbound -Protocol TCP -LocalPort $rx -Profile Private,Domain -Action Allow | Out-Null
    New-NetFirewallRule -DisplayName "ShackLog ADIF (UDP)" -Direction Inbound -Protocol UDP -LocalPort $rx -Profile Private,Domain -Action Allow | Out-Null
}

# the scheduled task: at boot, as SYSTEM, started again if it fails
$act = New-ScheduledTaskAction -Execute $pyw -Argument "`"$prog\winrun.py`"" -WorkingDirectory $prog
$trg = New-ScheduledTaskTrigger -AtStartup
$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable
$pri = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
Register-ScheduledTask -TaskName $task -Action $act -Trigger $trg -Settings $set -Principal $pri -Force | Out-Null
Start-ScheduledTask -TaskName $task

$ok = $false
for ($i = 0; $i -lt 20 -and -not $ok; $i++) {
    Start-Sleep 1
    try { $s = Invoke-RestMethod "http://127.0.0.1:$port/api/status" -TimeoutSec 3; $ok = $true } catch {}
}
if ($ok) { Write-Host "ShackLog $($s.version) is running: http://localhost:$port/ (Settings: the database)" }
else { Write-Host "ShackLog did not answer yet: see $data\state\shacklog.log" }
