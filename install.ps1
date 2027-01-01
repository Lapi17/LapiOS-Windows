# KanOS for Windows - installer / updater. Run as administrator (install.cmd does it for you):
#   powershell -ExecutionPolicy Bypass -File install.ps1
# Optional environment variables:
#   KANOS_PORT=8080   web interface port (default: 80, or 8080 if 80 is taken; an update keeps the previous port)
#   SKIP_SELFTEST=1    skip the self-test at the end (a quick update skips it unless SELFTEST=1)
#   FULL=1             complete reinstallation even if KanOS is already installed (otherwise: quick update of the files)
#   FORCE=1            continue even if the port is in use
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$Src     = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppDir  = Join-Path $env:ProgramFiles 'KanOS'
$DataDir = Join-Path $env:ProgramData 'KanOS'
$Task    = 'KanOS'
$ConfFile = Join-Path $AppDir 'kanos-service.json'
# The project was called LapiOS before 1.6.0: such an installation is taken over (settings, apps, port, Python environment)
$OldTask   = 'LapiOS'
$OldAppDir = Join-Path $env:ProgramFiles 'LapiOS'
$OldData   = Join-Path $env:ProgramData 'LapiOS'
$NewData   = $DataDir

function Step($t) { Write-Host ''; Write-Host "==> $t" -ForegroundColor Cyan }
function Ok($t)   { Write-Host "  + $t" -ForegroundColor Green }
function Warn($t) { Write-Host "  ! $t" -ForegroundColor Yellow }
$script:Rollback = $false
$script:TakeOver = $false
$PrevDir = Join-Path $AppDir 'previous'
$Wheels = $null
# If the new version cannot be installed completely or does not start, the previous program files are put back
function Restore-Previous {
  if ($script:Wheels -and (Test-Path $script:Wheels)) { Remove-Item $script:Wheels -Recurse -Force -ErrorAction SilentlyContinue }
  if (-not $script:Rollback) { return }
  $script:Rollback = $false
  Warn 'The update failed - restoring the previous version...'
  if ($script:TakeOver) { Restore-FormerName; return }
  try {
    Stop-KanOS
    foreach ($d in 'app', 'web', 'tests', 'requirements-windows.txt', 'uninstall.ps1') {
      $old = Join-Path $PrevDir $d
      if (Test-Path $old) {
        if (Test-Path (Join-Path $AppDir $d)) { Remove-Item (Join-Path $AppDir $d) -Recurse -Force }
        Move-Item $old (Join-Path $AppDir $d)
      }
    }
    Remove-Item $PrevDir -Recurse -Force
    Start-ScheduledTask -TaskName $Task
    Warn 'The previous version is running again. Your settings and applications are unchanged.'
  } catch { Warn "The previous version could not be restored: $($_.Exception.Message)" }
}
# The installation under the former name is still complete, only its data folder may have been renamed
function Restore-FormerName {
  try {
    Stop-KanOS
    Unregister-ScheduledTask -TaskName $Task -Confirm:$false -ErrorAction SilentlyContinue
    Remove-NetFirewallRule -Name 'KanOS' -ErrorAction SilentlyContinue
    Set-MachinePath $null $AppDir
    Remove-Item -LiteralPath $AppDir -Recurse -Force -ErrorAction SilentlyContinue
    $keep = Join-Path $DataDir 'config.json.before-kanos'
    if (Test-Path -LiteralPath $keep) { Move-Item -LiteralPath $keep -Destination (Join-Path $DataDir 'config.json') -Force }
    if ((Test-Link $OldData) -and (Test-Path -LiteralPath $NewData)) {
      [IO.Directory]::Delete($OldData)  # the link only
      try { [IO.Directory]::Move($NewData, $OldData) } catch { New-DataLink }
    }
    Start-ScheduledTask -TaskName $OldTask
    Warn 'The previous version is running again. Your settings and applications are unchanged.'
  } catch { Warn "The previous version could not be restored: $($_.Exception.Message)" }
}
function Test-Link($path) {
  $i = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
  return [bool]($i -and ($i.Attributes -band [IO.FileAttributes]::ReparsePoint))
}
# Existing containers refer to files by the former path: a hidden link leads to the new folder
function New-DataLink {
  New-Item -ItemType Junction -Path $OldData -Target $NewData | Out-Null
  (Get-Item -LiteralPath $OldData -Force).Attributes = 'Directory, Hidden, ReparsePoint'
}
function Set-MachinePath($add, $remove) {
  $parts = @([Environment]::GetEnvironmentVariable('Path', 'Machine') -split ';' | Where-Object { $_ -and $_ -ne $remove })
  if ($add -and $parts -notcontains $add) { $parts += $add }
  [Environment]::SetEnvironmentVariable('Path', ($parts -join ';'), 'Machine')
}
function Stop-KanOS($name = $Task, $dir = $AppDir) {
  Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
  Start-Sleep -Seconds 2
  Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -like "*$dir\app\main.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}
function Die($t)  { Write-Host ''; Write-Host "ERROR: $t" -ForegroundColor Red; Restore-Previous; exit 1 }
trap { Die $_.Exception.Message }

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { Die 'Run as administrator (double-click install.cmd).' }
if ([Environment]::OSVersion.Version.Build -lt 17763) { Die 'Windows 10 version 1809 or newer is required.' }
if (-not (Test-Path (Join-Path $Src 'app\main.py'))) { Die 'Run the installer from the extracted KanOS-Windows folder (app\ is missing).' }
$Version = (Select-String -Path (Join-Path $Src 'app\core.py') -Pattern '^VERSION = "(.+)"').Matches[0].Groups[1].Value

# One-click update from a version with the former name: the installer was started from inside the data folder that is about
# to be renamed (Windows refuses that while files in it are open). It continues from a folder of its own, as a one-off task.
if ($Src.StartsWith($OldData + '\', [StringComparison]::OrdinalIgnoreCase) -and -not (Test-Link $OldData)) {
  $setup = Join-Path $env:ProgramData ('KanOS-Setup-' + [guid]::NewGuid())
  New-Item -ItemType Directory -Path $setup | Out-Null
  icacls $setup /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' /Q | Out-Null
  if ($LASTEXITCODE -ne 0) { Die "Could not protect $setup." }
  Copy-Item -LiteralPath $Src -Destination (Join-Path $setup 'pkg') -Recurse
  $runner = Join-Path $setup 'run.ps1'
  $wanted = if ($env:KANOS_PORT) { $env:KANOS_PORT } else { $env:LAPIOS_PORT }
  $lines = @(
    "Wait-Process -Id $PID -Timeout 60 -ErrorAction SilentlyContinue",
    "`$env:SKIP_SELFTEST = '$(if ($env:SKIP_SELFTEST -eq '1') { '1' })'",
    "`$env:FULL = '$(if ($env:FULL -eq '1') { '1' })'",
    "`$env:KANOS_PORT = '$(if ($wanted) { [int]$wanted })'",
    "& '$setup\pkg\install.ps1' *> '$setup\last.log'",
    "foreach (`$d in '$NewData', '$OldData') { if (Test-Path `"`$d\config.json`") { New-Item -ItemType Directory -Force -Path `"`$d\update`" | Out-Null; Copy-Item '$setup\last.log' `"`$d\update\last.log`" -Force; break } }",
    "Remove-Item -LiteralPath '$setup' -Recurse -Force -ErrorAction SilentlyContinue",
    "Unregister-ScheduledTask -TaskName 'KanOS-Setup' -Confirm:`$false")
  Set-Content -Path $runner -Value $lines -Encoding UTF8
  Register-ScheduledTask -TaskName 'KanOS-Setup' -Force -Description 'KanOS update' `
    -Action (New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$runner`"") `
    -Principal (New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest) `
    -Settings (New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2)) | Out-Null
  Start-ScheduledTask -TaskName 'KanOS-Setup'
  Write-Host "LapiOS is now called KanOS: the update to $Version continues in the background."
  exit 0
}

$Old = -not (Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue) -and [bool](Get-ScheduledTask -TaskName $OldTask -ErrorAction SilentlyContinue)
$CurDir = if ($Old) { $OldAppDir } else { $AppDir }  # where the installed version is now
$Mode = if ((Test-Path $AppDir) -or $Old) { 'Update' } else { 'Install' }

# ------------------------------------------------------------------ port
$PrevPort = $null
$PrevData = $null
$CurConf = if ($Old) { Join-Path $OldAppDir 'lapios-service.json' } else { $ConfFile }
if (Test-Path $CurConf) {
  try {
    $conf = Get-Content $CurConf -Raw | ConvertFrom-Json
    if ($Old) { $PrevPort = $conf.LAPIOS_PORT; $PrevData = $conf.LAPIOS_DATA } else { $PrevPort = $conf.KANOS_PORT; $PrevData = $conf.KANOS_DATA }
  } catch { Write-Verbose 'no previous port' }
}
function Test-PortBusy($p) { [bool](Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue) }
if ($env:KANOS_PORT) { $Port = [int]$env:KANOS_PORT }
elseif ($env:LAPIOS_PORT) { $Port = [int]$env:LAPIOS_PORT }
elseif ($PrevPort) { $Port = [int]$PrevPort }
elseif (Test-PortBusy 80) { $Port = 8080 } else { $Port = 80 }
if ($Port -lt 1 -or $Port -gt 65535) { Die "Invalid port: $Port" }

Write-Host ''
Write-Host "  * KanOS for Windows $Version - $Mode  (port: $Port)" -ForegroundColor White

# ------------------------------------------------------------------ Python
Step 'Checking the installation'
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
  $found += @("$env:ProgramFiles\Python314\python.exe", "$env:ProgramFiles\Python313\python.exe", "$env:ProgramFiles\Python312\python.exe",
              "$env:ProgramFiles\Python311\python.exe", "$env:ProgramFiles\Python310\python.exe")
  foreach ($exe in $found) {
    if ((Test-Path $exe) -and $exe -notmatch 'WindowsApps' -and (Test-ProtectedPath $exe)) { return $exe }
  }
  return $null
}
# Quick update: KanOS is installed and working - only the program files are replaced; Python, the background task,
# the firewall rule and (unless the requirements changed) the packages stay as they are. FULL=1: complete installation.
$Quick = $false
if ($Mode -eq 'Update' -and $env:FULL -ne '1' -and ($Old -or (Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue)) -and
    (Test-Path $CurConf) -and (Test-Path (Join-Path $CurDir 'venv\Scripts\pythonw.exe'))) {
  $cfgFile = Join-Path $CurDir 'venv\pyvenv.cfg'
  $baseHome = if (Test-Path $cfgFile) { (Select-String -Path $cfgFile -Pattern '^home = (.+)$').Matches[0].Groups[1].Value } else { '' }
  if ($baseHome -and (Test-ProtectedPath (Join-Path $baseHome 'python.exe'))) {
    # A damaged environment prints an error here, which must lead to the complete installation, not stop the installer
    try {
      & (Join-Path $CurDir 'venv\Scripts\python.exe') -c 'import fastapi, uvicorn, psutil, winpty' 2>$null
      if ($LASTEXITCODE -eq 0) { $Quick = $true }
    } catch { Write-Verbose 'the Python environment is damaged' }
  }
}
if ($Quick) {
  $Mode = 'Quick update'
  Ok 'KanOS is already installed - only the program files are replaced (full reinstall: set FULL=1)'
} else {
$Python = Find-Python
if (-not $Python) {
  # A per-user Python (AppData) may already be there - it is not used, and winget then often reports "already
  # installed". So: the official python.org installer, checked by its signature, installed for all users.
  $pyVer = '3.13.11'
  $pyExe = Join-Path $env:TEMP "python-$pyVer-amd64.exe"
  Write-Host "  Installing Python $pyVer for all users (official python.org installer)..."
  try {
    Invoke-WebRequest -Uri "https://www.python.org/ftp/python/$pyVer/python-$pyVer-amd64.exe" -OutFile $pyExe -UseBasicParsing -TimeoutSec 300
    $sig = Get-AuthenticodeSignature -FilePath $pyExe
    if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'Python Software Foundation') {
      Remove-Item $pyExe -Force -ErrorAction SilentlyContinue
      Die 'The downloaded Python installer is not signed by the Python Software Foundation - stopped.'
    }
    $target = Join-Path $env:ProgramFiles 'Python313'
    $proc = Start-Process -FilePath $pyExe -Wait -PassThru -ArgumentList '/quiet', 'InstallAllUsers=1', 'PrependPath=0',
      'Include_test=0', 'Include_launcher=0', 'Shortcuts=0', "TargetDir=`"$target`""
    if ($proc.ExitCode -ne 0) { Warn "Python installer exit code: $($proc.ExitCode)" }
  } catch {
    Warn "Download or installation failed: $($_.Exception.Message)"
  } finally {
    Remove-Item $pyExe -Force -ErrorAction SilentlyContinue
  }
  $Python = Find-Python
  if (-not $Python -and (Get-Command winget -ErrorAction SilentlyContinue)) {
    Write-Host '  Trying winget...'
    winget install --id Python.Python.3.13 -e --scope machine --silent --force --accept-package-agreements --accept-source-agreements
    $Python = Find-Python
  }
  if (-not $Python) {
    Die ('No Python in Program Files. Install Python 3.13 from python.org: Customize installation > ' +
         '"Install Python 3.13 for all users" (C:\Program Files\Python313), then run install.cmd again.')
  }
}
Ok "Python: $Python"
}

# ------------------------------------------------------------------ packages first
# The new Python packages are downloaded while the installed version is still running: without internet the update
# stops here and nothing has changed. (They cannot be installed yet: Windows locks the files in use.)
$reqNew = Join-Path $Src 'requirements-windows.txt'
$reqOld = Join-Path $CurDir 'requirements-windows.txt'
$ReqChanged = -not ((Test-Path $reqOld) -and ((Get-FileHash $reqOld).Hash -eq (Get-FileHash $reqNew).Hash))
if ($ReqChanged -or -not $Quick) {
  Step 'Downloading the Python packages'
  $Wheels = Join-Path $env:TEMP ('kanos-wheels-' + [guid]::NewGuid())
  New-Item -ItemType Directory -Path $Wheels | Out-Null
  # Only administrators may change what is installed from here
  icacls $Wheels /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' /Q | Out-Null
  $dlPy = if ($Quick) { Join-Path $CurDir 'venv\Scripts\python.exe' } else { $Python }
  # Wheels only: no package build scripts run with administrator rights
  & $dlPy -m pip download -q --disable-pip-version-check --only-binary=:all: -d $Wheels -r $reqNew
  if ($LASTEXITCODE -ne 0) { Die 'The Python packages could not be downloaded (internet connection?). Nothing was changed.' }
  Ok 'Downloaded'
}

# ------------------------------------------------------------------ stop the running copy
function Get-OwnerSid($path) { (Get-Acl -LiteralPath $path).GetOwner([Security.Principal.SecurityIdentifier]).Value }
function Test-AdminSid($sid) {
  if ($sid -in @('S-1-5-18', 'S-1-5-32-544', [Security.Principal.WindowsIdentity]::GetCurrent().User.Value)) { return $true }
  return [bool](Get-LocalGroupMember -SID 'S-1-5-32-544' -ErrorAction SilentlyContinue | Where-Object { $_.SID.Value -eq $sid })
}
$HaveOldData = (Test-Path -LiteralPath $OldData) -and -not (Test-Link $OldData) -and (Test-Path (Join-Path $OldData 'config.json'))
if ($HaveOldData -and -not (Test-AdminSid (Get-OwnerSid $OldData))) { $HaveOldData = $false; Warn "$OldData was not created by an administrator - not used." }
if ($HaveOldData -and $Old -and (Test-Path (Join-Path $NewData 'config.json'))) {
  Die "Settings were found both in $OldData and $NewData. Move the one you do not need away, then run the installer again. Nothing was changed."
}
if ($Old) {
  Step 'LapiOS is now called KanOS: taking over the installation'
  # The program is copied, the old one stays until the new one has started, so there is a way back
  if (Test-Path $AppDir) { Remove-Item -LiteralPath $AppDir -Recurse -Force }  # no task uses it: an interrupted update
  New-Item -ItemType Directory -Path $AppDir | Out-Null
  $script:TakeOver = $true
  if ($Quick) {
    robocopy (Join-Path $OldAppDir 'venv') (Join-Path $AppDir 'venv') /E /R:2 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { Remove-Item -LiteralPath $AppDir -Recurse -Force; Die 'The Python environment could not be copied (disk full?). Nothing was changed.' }
  }
  if (Test-Path "$OldAppDir\web\vendor") { New-Item -ItemType Directory -Path "$AppDir\web" | Out-Null; Copy-Item "$OldAppDir\web\vendor" "$AppDir\web\vendor" -Recurse }
}
$existing = Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue
if ($existing) {
  Step 'Stopping the running KanOS for the update'
  Stop-KanOS
}
if ($Old) { $script:Rollback = $true; Stop-KanOS $OldTask $OldAppDir }
# The data folder gets the new name. If something keeps it in use, it stays where it is and the next update tries again.
if ($HaveOldData -and -not (Test-Path (Join-Path $NewData 'config.json'))) {
  if (Test-Path -LiteralPath $NewData) { Move-Item -LiteralPath $NewData -Destination ("$NewData.unused-" + (Get-Date -Format 'yyyyMMdd-HHmmss')) }
  Copy-Item -LiteralPath (Join-Path $OldData 'config.json') -Destination (Join-Path $OldData 'config.json.before-kanos') -Force
  $moved = $false
  for ($i = 0; $i -lt 15 -and -not $moved; $i++) {
    try { [IO.Directory]::Move($OldData, $NewData); $moved = $true } catch { Start-Sleep -Seconds 1 }
  }
  if ($moved) { New-DataLink; Ok "Settings and installed applications: $NewData" }
  else { $DataDir = $OldData; Warn "$OldData is in use by another program - the settings stay there for now." }
}
if ((Test-PortBusy $Port) -and $env:FORCE -ne '1') {
  Die "Port $Port is already in use. Choose another: set KANOS_PORT=8090 before running install.ps1 (or FORCE=1)."
}

# ------------------------------------------------------------------ files
Step "Copying files: $AppDir"
# Anyone may create folders under ProgramData: a KanOS folder that existed before KanOS and is not owned by an
# administrator could hold planted accounts or settings - it is moved aside, never used.
if ((Test-Path $DataDir) -and -not (Test-AdminSid (Get-OwnerSid $DataDir))) {
  $aside = "$DataDir.untrusted-" + (Get-Date -Format 'yyyyMMdd-HHmmss')
  Move-Item -LiteralPath $DataDir -Destination $aside
  Warn "$DataDir was not created by an administrator - moved aside to $aside (not used)."
}
New-Item -ItemType Directory -Force -Path $AppDir, $DataDir, (Join-Path $DataDir 'apps') | Out-Null
if (Test-Path $PrevDir) { Remove-Item $PrevDir -Recurse -Force }
if ($existing -and (Test-Path "$AppDir\app\main.py")) {
  New-Item -ItemType Directory -Path $PrevDir | Out-Null
  foreach ($d in 'app', 'web', 'tests', 'requirements-windows.txt', 'uninstall.ps1') {
    if (Test-Path "$AppDir\$d") { Copy-Item "$AppDir\$d" (Join-Path $PrevDir $d) -Recurse }
  }
  $script:Rollback = $true
}
$vendorKeep = Join-Path $env:TEMP ('kanos-vendor-' + [guid]::NewGuid())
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
$AppData = 'C:\KanOS-Data'
if (-not (Test-Path $AppData) -and -not (Test-Path 'C:\LapiOS-Data')) {  # apps installed earlier keep their data folder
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
if ($Quick -and -not $ReqChanged) {
  Ok 'Dependencies unchanged - kept'
} else {
  & $VPy -m pip install -q --disable-pip-version-check --upgrade --only-binary=:all: --no-index --find-links $Wheels -r (Join-Path $AppDir 'requirements-windows.txt')
  if ($LASTEXITCODE -ne 0) { Die 'Installing the Python packages failed.' }
  Remove-Item $Wheels -Recurse -Force -ErrorAction SilentlyContinue
  Ok 'Dependencies installed'
}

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
Set-Content -Path (Join-Path $AppDir 'kanos.cmd') -Encoding ASCII -Value "@`"%~dp0venv\Scripts\python.exe`" `"%~dp0app\cli.py`" %*"
Set-MachinePath $AppDir $null
Ok 'Command-line tool: kanos (help: kanos help, in an administrator terminal)'

# ------------------------------------------------------------------ service (scheduled task as SYSTEM)
Step 'Background service'
$PortChanged = "$Port" -ne "$PrevPort"
if ($Quick -and -not $PortChanged -and -not $Old -and $PrevData -eq $DataDir) {
  Start-ScheduledTask -TaskName $Task
  Ok 'The KanOS task was restarted with the new files'
} else {
@{ KANOS_PORT = $Port; KANOS_DATA = $DataDir } | ConvertTo-Json | Set-Content -Path $ConfFile -Encoding ASCII
$action    = New-ScheduledTaskAction -Execute (Join-Path $AppDir 'venv\Scripts\pythonw.exe') -Argument "`"$AppDir\app\main.py`"" -WorkingDirectory $AppDir
$trigger   = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
               -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $Task -Action $action -Trigger $trigger -Principal $principal -Settings $settings `
  -Description 'KanOS - home server dashboard (web interface)' -Force | Out-Null
Start-ScheduledTask -TaskName $Task
Ok 'The KanOS task runs at start-up as SYSTEM and restarts itself on failure'

# Firewall: private and domain networks only (never public Wi-Fi)
Remove-NetFirewallRule -Name 'KanOS' -ErrorAction SilentlyContinue
New-NetFirewallRule -Name 'KanOS' -DisplayName 'KanOS web interface' -Direction Inbound -Protocol TCP -LocalPort $Port `
  -Action Allow -Profile Private, Domain | Out-Null
Ok "Firewall: TCP $Port allowed on private networks"
}

# ------------------------------------------------------------------ start-up check
Step 'Checking start-up'
$up = $false
for ($i = 0; $i -lt 60; $i++) {
  try { Invoke-WebRequest -Uri "http://127.0.0.1:$Port/api/auth/status" -UseBasicParsing -TimeoutSec 2 | Out-Null; $up = $true; break } catch { Start-Sleep -Seconds 1 }
}
if (-not $up) {
  $log = Join-Path $DataDir 'kanos.log'
  if (Test-Path $log) { Get-Content $log -Tail 40 }
  Die 'KanOS did not start. Details: kanos logs'
}
$script:Rollback = $false
if (Test-Path $PrevDir) { Remove-Item $PrevDir -Recurse -Force -ErrorAction SilentlyContinue }
Ok 'The web interface is responding'

# The new one runs: what is left of the former name goes
if ($Old -or (Test-Path $OldAppDir)) {
  Step 'Finishing the change of name'
  try {
    foreach ($t in $OldTask, 'LapiOS-Update') { Unregister-ScheduledTask -TaskName $t -Confirm:$false -ErrorAction SilentlyContinue }
    Remove-NetFirewallRule -Name 'LapiOS' -ErrorAction SilentlyContinue
    Remove-NetFirewallRule -DisplayName 'LapiOS' -ErrorAction SilentlyContinue
    Get-NetFirewallRule -DisplayName 'LapiOS app: *' -ErrorAction SilentlyContinue | ForEach-Object {
      Set-NetFirewallRule -Name $_.Name -NewDisplayName ($_.DisplayName -replace '^LapiOS', 'KanOS')
    }
    Set-MachinePath $null $OldAppDir
    Copy-Item (Join-Path $AppDir 'kanos.cmd') (Join-Path $AppDir 'lapios.cmd') -Force  # the old command keeps working
    Remove-Item -LiteralPath (Join-Path $DataDir 'config.json.before-kanos') -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $OldAppDir -Recurse -Force
    Ok 'Done'
  } catch { Warn "Something could not be renamed (KanOS runs): $($_.Exception.Message)" }
}

if ($env:SKIP_SELFTEST -ne '1' -and (-not $Quick -or $env:SELFTEST -eq '1')) {
  Step 'Self-test (on an isolated test instance; your settings are not touched)'
  & $VPy (Join-Path $AppDir 'tests\selftest.py')
  if ($LASTEXITCODE -eq 0) { Ok 'All tests passed' } else { Warn 'Some tests failed - KanOS still runs. Run again later: kanos selftest' }
}

# Docker Desktop: installed for all users (Program Files) or for one user (AppData of any profile)
$docker = @("$env:ProgramFiles\Docker\Docker\resources\bin\docker.exe")
Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\*' -ErrorAction SilentlyContinue |
  Where-Object { $_.ProfileImagePath } | ForEach-Object { $docker += "$($_.ProfileImagePath)\AppData\Local\Programs\DockerDesktop\resources\bin\docker.exe" }
$hasDocker = [bool](Get-Command docker -ErrorAction SilentlyContinue) -or [bool]($docker | Where-Object { Test-Path -LiteralPath $_ })
if (-not $hasDocker) {
  Write-Host ''
  Warn 'Docker Desktop is not installed - it is needed for the app store and containers:'
  Warn '  winget install Docker.DockerDesktop   (then sign in once so Docker starts)'
}

# The adapter with the way out to the network: WSL, Hyper-V and other virtual adapters have addresses too
$ips = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' })
$route = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | Sort-Object { $_.RouteMetric + $_.InterfaceMetric } | Select-Object -First 1
$ip = ($ips | Where-Object { $route -and $_.InterfaceIndex -eq $route.InterfaceIndex } | Select-Object -First 1).IPAddress
if (-not $ip) { $ip = ($ips | Select-Object -First 1).IPAddress }
if (-not $ip) { $ip = $env:COMPUTERNAME }
$url = if ($Port -eq 80) { "http://$ip" } else { "http://${ip}:$Port" }
Write-Host ''
Write-Host ' * KanOS is running!' -ForegroundColor Green
Write-Host ''
Write-Host "    Open in a browser: $url"
Write-Host '    kanos status           status and address'
Write-Host '    kanos reset-password   forgotten password'
Write-Host '    kanos help             more commands'
Write-Host ''
