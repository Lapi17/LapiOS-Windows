# KanOS for Windows - removal. Run as administrator:
#   powershell -ExecutionPolicy Bypass -File "C:\Program Files\KanOS\uninstall.ps1" [-Purge]   (or: kanos uninstall)
#   -Purge also deletes the settings, users, history and the trash (C:\ProgramData\KanOS).
# Docker containers, installed applications and data folders (e.g. C:\KanOS-Data) are not deleted.
param([switch]$Purge)
$ErrorActionPreference = 'Stop'
$AppDir  = Join-Path $env:ProgramFiles 'KanOS'
$DataDir = Join-Path $env:ProgramData 'KanOS'
$OldData = Join-Path $env:ProgramData 'LapiOS'  # the former name of the project: a link to the data folder, or the folder itself
try { $d = (Get-Content (Join-Path $AppDir 'kanos-service.json') -Raw | ConvertFrom-Json).KANOS_DATA; if ($d) { $DataDir = $d } } catch { Write-Verbose 'default data folder' }

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { Write-Host 'Run as administrator.'; exit 1 }

Stop-ScheduledTask -TaskName 'KanOS' -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName 'KanOS' -Confirm:$false -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
  Where-Object { $_.CommandLine -and $_.CommandLine -like "*$AppDir\app\main.py*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Remove-NetFirewallRule -Name 'KanOS' -ErrorAction SilentlyContinue
Get-NetFirewallRule -DisplayName 'KanOS app: *', 'LapiOS app: *' -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
$mp = [Environment]::GetEnvironmentVariable('Path', 'Machine')
[Environment]::SetEnvironmentVariable('Path', (($mp -split ';') | Where-Object { $_ -and $_ -ne $AppDir }) -join ';', 'Machine')

# The script runs from the program folder: a background command removes the folder after it has exited
$cleanup = "Start-Sleep -Seconds 2; Remove-Item -LiteralPath '$AppDir' -Recurse -Force -ErrorAction SilentlyContinue"
Start-Process -FilePath 'powershell' -ArgumentList '-NoProfile', '-WindowStyle', 'Hidden', '-Command', $cleanup -WindowStyle Hidden
Write-Host 'KanOS removed.'

if ($Purge) {
  $link = Get-Item -LiteralPath $OldData -Force -ErrorAction SilentlyContinue
  if ($link -and ($link.Attributes -band [IO.FileAttributes]::ReparsePoint)) { [IO.Directory]::Delete($OldData) }
  Remove-Item -LiteralPath $DataDir -Recurse -Force -ErrorAction SilentlyContinue
  Write-Host 'Settings deleted.'
} else {
  Write-Host "The settings were kept here: $DataDir (full removal: -Purge)"
}
