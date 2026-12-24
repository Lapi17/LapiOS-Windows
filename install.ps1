# LapiOS for Windows - installer / updater. Run as administrator (install.cmd does it for you):
#   powershell -ExecutionPolicy Bypass -File install.ps1
# Optional environment variables:
#   LAPIOS_PORT=8080   web interface port (default: 80, or 8080 if 80 is taken; an update keeps the previous port)
#   SKIP_SELFTEST=1    skip the self-test at the end
#   FORCE=1            continue even if the port is in use
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$Src     = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppDir  = Join-Path $env:ProgramFiles 'LapiOS'
$DataDir = Join-Path $env:ProgramData 'LapiOS'
$Task    = 'LapiOS'
$ConfFile = Join-Path $AppDir 'lapios-service.json'

function Step($t) { Write-Host ''; Write-Host "==> $t" -ForegroundColor Cyan }
function Ok($t)   { Write-Host "  + $t" -ForegroundColor Green }
function Warn($t) { Write-Host "  ! $t" -ForegroundColor Yellow }
function Die($t)  { Write-Host ''; Write-Host "ERROR: $t" -ForegroundColor Red; exit 1 }

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { Die 'Run as administrator (double-click install.cmd).' }
if ([Environment]::OSVersion.Version.Build -lt 17763) { Die 'Windows 10 version 1809 or newer is required.' }
if (-not (Test-Path (Join-Path $Src 'app\main.py'))) { Die 'Run the installer from the extracted LapiOS-Windows folder (app\ is missing).' }
$Version = (Select-String -Path (Join-Path $Src 'app\core.py') -Pattern '^VERSION = "(.+)"').Matches[0].Groups[1].Value
$Mode = if (Test-Path $AppDir) { 'Update' } else { 'Install' }

# ------------------------------------------------------------------ port
$PrevPort = $null
if (Test-Path $ConfFile) { try { $PrevPort = (Get-Content $ConfFile -Raw | ConvertFrom-Json).LAPIOS_PORT } catch { Write-Verbose 'no previous port' } }
function Test-PortBusy($p) { [bool](Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue) }
if ($env:LAPIOS_PORT) { $Port = [int]$env:LAPIOS_PORT }
elseif ($PrevPort) { $Port = [int]$PrevPort }
elseif (Test-PortBusy 80) { $Port = 8080 } else { $Port = 80 }
if ($Port -lt 1 -or $Port -gt 65535) { Die "Invalid port: $Port" }

Write-Host ''
Write-Host "  * LapiOS for Windows $Version - $Mode  (port: $Port)" -ForegroundColor White

# ------------------------------------------------------------------ Python
Step 'Python'
# The service runs as SYSTEM, so its Python must be in a folder only administrators can change (Program Files).
# A per-user Python (AppData) or one in C:\Python3x can be modified by ordinary users - that would hand them SYSTEM.
function Test-ProtectedPath($path) {
  if (-not $path) { return $false }
  $full = [IO.Path]::GetFullPath($path).ToLowerInvariant()
  $roots = @($env:ProgramFiles, ${env:ProgramFiles(x86)}) | Where-Object { $_ } | ForEach-Object { ([IO.Path]::GetFullPath($_)).TrimEnd('\').ToLowerInvariant() + '\' }
  foreach ($r in $roots) { if ($full.StartsWith($r)) { return $true } }
  return $false
}
function Find-Python {
  $probe = "import sys; print(sys.executable if sys.version_info >= (3, 10) else '')"
  $found = @()
  foreach ($c in 'py', 'python') {
    try {
      if (-not (Get-Command $c -ErrorAction SilentlyContinue)) { continue }
      if ($c -eq 'py') { $exe = & py -3 -c $probe 2>$null } else { $exe = & python -c $probe 2>$null }
      if ($LASTEXITCODE -eq 0 -and $exe) { $found += $exe.Trim() }
    } catch { Write-Verbose "no $c" }
  }
  $found += @("$env:ProgramFiles\Python313\python.exe", "$env:ProgramFiles\Python312\python.exe", "$env:ProgramFiles\Python311\python.exe")
  foreach ($exe in $found) {
    if ((Test-Path $exe) -and $exe -notmatch 'WindowsApps' -and (Test-ProtectedPath $exe)) { return $exe }
  }
  return $null
}
$Python = Find-Python
if (-not $Python) {
  if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { Die 'Python 3.10+ installed for all users (in Program Files) is required: install it from python.org, then run again.' }
  Write-Host '  Installing Python 3.12 for all users (winget, python.org package)...'
  winget install --id Python.Python.3.12 -e --scope machine --silent --accept-package-agreements --accept-source-agreements | Out-Null
  $Python = Find-Python
  if (-not $Python) { Die 'Python installation failed - install Python 3.12 from python.org (for all users), then run again.' }
}
Ok "Python: $Python"

# ------------------------------------------------------------------ stop the running copy
$existing = Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue
if ($existing) {
  Step 'Stopping the running LapiOS for the update'
  Stop-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue
  Start-Sleep -Seconds 2
  Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -like "*$AppDir\app\main.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}
if ((Test-PortBusy $Port) -and $env:FORCE -ne '1') {
  Die "Port $Port is already in use. Choose another: set LAPIOS_PORT=8090 before running install.ps1 (or FORCE=1)."
}

# ------------------------------------------------------------------ files
Step "Copying files: $AppDir"
# Anyone may create folders under ProgramData: a LapiOS folder that existed before LapiOS and is not owned by an
# administrator could hold planted accounts or settings - it is moved aside, never used.
function Get-OwnerSid($path) { (Get-Acl -LiteralPath $path).GetOwner([Security.Principal.SecurityIdentifier]).Value }
function Test-AdminSid($sid) {
  if ($sid -in @('S-1-5-18', 'S-1-5-32-544', [Security.Principal.WindowsIdentity]::GetCurrent().User.Value)) { return $true }
  return [bool](Get-LocalGroupMember -SID 'S-1-5-32-544' -ErrorAction SilentlyContinue | Where-Object { $_.SID.Value -eq $sid })
}
if ((Test-Path $DataDir) -and -not (Test-AdminSid (Get-OwnerSid $DataDir))) {
  $aside = "$DataDir.untrusted-" + (Get-Date -Format 'yyyyMMdd-HHmmss')
  Move-Item -LiteralPath $DataDir -Destination $aside
  Warn "$DataDir was not created by an administrator - moved aside to $aside (not used)."
}
New-Item -ItemType Directory -Force -Path $AppDir, $DataDir, (Join-Path $DataDir 'apps') | Out-Null
$vendorKeep = Join-Path $env:TEMP ('lapios-vendor-' + [guid]::NewGuid())
if (Test-Path "$AppDir\web\vendor") { Copy-Item "$AppDir\web\vendor" $vendorKeep -Recurse }
foreach ($d in 'app', 'web', 'tests') { if (Test-Path "$AppDir\$d") { Remove-Item "$AppDir\$d" -Recurse -Force } }
foreach ($d in 'app', 'web', 'tests') { Copy-Item (Join-Path $Src $d) (Join-Path $AppDir $d) -Recurse }
if (Test-Path $vendorKeep) { Copy-Item $vendorKeep "$AppDir\web\vendor" -Recurse; Remove-Item $vendorKeep -Recurse -Force }
Copy-Item (Join-Path $Src 'requirements-windows.txt'), (Join-Path $Src 'uninstall.ps1') $AppDir -Force
Ok 'Done'

# Data folder: only SYSTEM and Administrators (accounts, sessions, keys). Owner, extra rules and child
# permissions are reset too, so nothing planted earlier keeps access.
icacls $DataDir /setowner '*S-1-5-32-544' /T /C /Q | Out-Null
icacls $DataDir /reset /T /C /Q | Out-Null
icacls $DataDir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' /Q | Out-Null
if ($LASTEXITCODE -ne 0) { Die "Could not protect $DataDir." }
Ok "Data folder protected: $DataDir"

# Default app data folder: ordinary users must not plant links or files in it (the console user, who runs
# Docker Desktop, may change it)
$AppData = 'C:\LapiOS-Data'
if (-not (Test-Path $AppData)) {
  New-Item -ItemType Directory -Path $AppData | Out-Null
  icacls $AppData /setowner '*S-1-5-32-544' /Q | Out-Null
  icacls $AppData /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' /Q | Out-Null
  $console = (Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue).UserName
  if ($console) { icacls $AppData /grant "${console}:(OI)(CI)M" /Q | Out-Null }
  Ok "App data folder: $AppData"
}

# ------------------------------------------------------------------ Python environment
Step 'Python environment and dependencies'
$VPy = Join-Path $AppDir 'venv\Scripts\python.exe'
$VCfg = Join-Path $AppDir 'venv\pyvenv.cfg'
if ((Test-Path $VCfg) -and -not (Test-ProtectedPath ((Select-String -Path $VCfg -Pattern '^home = (.+)$').Matches[0].Groups[1].Value + '\python.exe'))) {
  Remove-Item (Join-Path $AppDir 'venv') -Recurse -Force  # built on an unprotected Python earlier: rebuild
}
if (-not (Test-Path $VPy)) { & $Python -m venv (Join-Path $AppDir 'venv'); if ($LASTEXITCODE -ne 0) { Die 'Creating the virtual environment failed.' } }
# Wheels only: no package build scripts run with administrator rights
& $VPy -m pip install -q --upgrade --only-binary=:all: pip 2>$null | Out-Null
& $VPy -m pip install -q --upgrade --only-binary=:all: -r (Join-Path $AppDir 'requirements-windows.txt')
if ($LASTEXITCODE -ne 0) { Die 'Installing the Python packages failed (internet connection?).' }
Ok 'Dependencies installed'

# ------------------------------------------------------------------ browser components (offline use)
Step 'Download web components (terminal, QR code)'
$vendor = Join-Path $AppDir 'web\vendor'
New-Item -ItemType Directory -Force -Path $vendor | Out-Null
$cdn = 'https://cdn.jsdelivr.net/npm'
$parts = @(
  @('xterm.js', "$cdn/xterm@5.3.0/lib/xterm.js", 'f0aea0f75f48559013ae6643c2479dd737d26da42d5524e6d2b70915ae6523c7'),
  @('xterm.css', "$cdn/xterm@5.3.0/css/xterm.css", '832f3f2c603b43ad4351ff04970150cc7a873014276db126a6065c6dd81e4872'),
  @('xterm-addon-fit.js', "$cdn/xterm-addon-fit@0.8.0/lib/xterm-addon-fit.js", '10f3194c5f17c1786fb7d5db865c1ec8539b6736a318063fd38bdaaf7c46848f'),
  @('qrcode.js', "$cdn/qrcode-generator@1.4.4/qrcode.js", '18ae399f81182bc9de916e9c77b195df20cc58d6f2d55a62b085a299f1bf1780'))
$all = $true
foreach ($p in $parts) {
  $f = Join-Path $vendor $p[0]
  if ((Test-Path $f) -and ((Get-FileHash $f -Algorithm SHA256).Hash.ToLower() -eq $p[2])) { continue }
  Remove-Item $f -ErrorAction SilentlyContinue
  try {
    Invoke-WebRequest -Uri $p[1] -OutFile "$f.tmp" -UseBasicParsing -TimeoutSec 30
    if ((Get-FileHash "$f.tmp" -Algorithm SHA256).Hash.ToLower() -eq $p[2]) { Move-Item "$f.tmp" $f -Force }
    else { Remove-Item "$f.tmp"; Warn "Checksum mismatch: $($p[0]) - skipped"; $all = $false }
  } catch { Remove-Item "$f.tmp" -ErrorAction SilentlyContinue; $all = $false }
}
if ($all) { Ok 'Downloaded - the interface works without internet' } else { Warn 'Not everything could be downloaded - the browser will fetch the missing parts from the CDN.' }

# ------------------------------------------------------------------ command-line tool
Set-Content -Path (Join-Path $AppDir 'lapios.cmd') -Encoding ASCII -Value "@`"%~dp0venv\Scripts\python.exe`" `"%~dp0app\cli.py`" %*"
$mp = [Environment]::GetEnvironmentVariable('Path', 'Machine')
if (($mp -split ';') -notcontains $AppDir) { [Environment]::SetEnvironmentVariable('Path', ($mp.TrimEnd(';') + ';' + $AppDir), 'Machine') }
Ok 'Command-line tool: lapios (help: lapios help, in an administrator terminal)'

# ------------------------------------------------------------------ service (scheduled task as SYSTEM)
Step 'Background service'
@{ LAPIOS_PORT = $Port; LAPIOS_DATA = $DataDir } | ConvertTo-Json | Set-Content -Path $ConfFile -Encoding ASCII
$action    = New-ScheduledTaskAction -Execute (Join-Path $AppDir 'venv\Scripts\pythonw.exe') -Argument "`"$AppDir\app\main.py`"" -WorkingDirectory $AppDir
$trigger   = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
               -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $Task -Action $action -Trigger $trigger -Principal $principal -Settings $settings `
  -Description 'LapiOS - home server dashboard (web interface)' -Force | Out-Null
Start-ScheduledTask -TaskName $Task
Ok 'The LapiOS task runs at start-up as SYSTEM and restarts itself on failure'

# Firewall: private and domain networks only (never public Wi-Fi)
Remove-NetFirewallRule -Name 'LapiOS' -ErrorAction SilentlyContinue
New-NetFirewallRule -Name 'LapiOS' -DisplayName 'LapiOS web interface' -Direction Inbound -Protocol TCP -LocalPort $Port `
  -Action Allow -Profile Private, Domain | Out-Null
Ok "Firewall: TCP $Port allowed on private networks"

# ------------------------------------------------------------------ start-up check
Step 'Checking start-up'
$up = $false
for ($i = 0; $i -lt 60; $i++) {
  try { Invoke-WebRequest -Uri "http://127.0.0.1:$Port/api/auth/status" -UseBasicParsing -TimeoutSec 2 | Out-Null; $up = $true; break } catch { Start-Sleep -Seconds 1 }
}
if (-not $up) {
  $log = Join-Path $DataDir 'lapios.log'
  if (Test-Path $log) { Get-Content $log -Tail 40 }
  Die 'LapiOS did not start. Details: lapios logs'
}
Ok 'The web interface is responding'

if ($env:SKIP_SELFTEST -ne '1') {
  Step 'Self-test (on an isolated test instance; your settings are not touched)'
  & $VPy (Join-Path $AppDir 'tests\selftest.py')
  if ($LASTEXITCODE -eq 0) { Ok 'All tests passed' } else { Warn 'Some tests failed - LapiOS still runs. Run again later: lapios selftest' }
}

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
  Write-Host ''
  Warn 'Docker Desktop is not installed - it is needed for the app store and containers:'
  Warn '  winget install Docker.DockerDesktop   (then sign in once so Docker starts)'
}

$ip = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' -and $_.PrefixOrigin -ne 'WellKnown' } | Select-Object -First 1).IPAddress
if (-not $ip) { $ip = $env:COMPUTERNAME }
$url = if ($Port -eq 80) { "http://$ip" } else { "http://${ip}:$Port" }
Write-Host ''
Write-Host ' * LapiOS is running!' -ForegroundColor Green
Write-Host ''
Write-Host "    Open in a browser: $url"
Write-Host '    lapios status           status and address'
Write-Host '    lapios reset-password   forgotten password'
Write-Host '    lapios help             more commands'
Write-Host ''
