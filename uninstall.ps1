# LapiOS for Windows - removal. Run as administrator:
#   powershell -ExecutionPolicy Bypass -File "C:\Program Files\LapiOS\uninstall.ps1" [-Purge]   (or: lapios uninstall)
#   -Purge also deletes the settings, users, history and the trash (C:\ProgramData\LapiOS).
# Docker containers, installed applications and data folders (e.g. C:\LapiOS-Data) are not deleted.
param([switch]$Purge)
$ErrorActionPreference = 'Stop'
$AppDir  = Join-Path $env:ProgramFiles 'LapiOS'
$DataDir = Join-Path $env:ProgramData 'LapiOS'

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { Write-Host 'Run as administrator.'; exit 1 }

Stop-ScheduledTask -TaskName 'LapiOS' -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName 'LapiOS' -Confirm:$false -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
  Where-Object { $_.CommandLine -and $_.CommandLine -like "*$AppDir\app\main.py*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Remove-NetFirewallRule -Name 'LapiOS' -ErrorAction SilentlyContinue
Get-NetFirewallRule -DisplayName 'LapiOS app: *' -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
$mp = [Environment]::GetEnvironmentVariable('Path', 'Machine')
[Environment]::SetEnvironmentVariable('Path', (($mp -split ';') | Where-Object { $_ -and $_ -ne $AppDir }) -join ';', 'Machine')

# The script runs from the program folder: a background command removes the folder after it has exited
$cleanup = "Start-Sleep -Seconds 2; Remove-Item -LiteralPath '$AppDir' -Recurse -Force -ErrorAction SilentlyContinue"
Start-Process -FilePath 'powershell' -ArgumentList '-NoProfile', '-WindowStyle', 'Hidden', '-Command', $cleanup -WindowStyle Hidden
Write-Host 'LapiOS removed.'

if ($Purge) {
  Remove-Item -LiteralPath $DataDir -Recurse -Force -ErrorAction SilentlyContinue
  Write-Host 'Settings deleted.'
} else {
  Write-Host "The settings were kept here: $DataDir (full removal: -Purge)"
}
