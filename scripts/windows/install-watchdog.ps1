# Installs the MPP engine watchdog for the current Windows user.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\install-watchdog.ps1
#
# Per-user task, no administrator rights. It runs every five minutes (and the
# Startup folder already launches the engine at logon), which restarts the
# engine after a crash, a closed window or a hung cycle. Remove it with:
#   schtasks /delete /tn "MPP-Watchdog" /f

$ErrorActionPreference = 'Stop'

$source = Join-Path $PSScriptRoot 'mpp-watchdog.ps1'
if (-not (Test-Path $source)) { throw "watchdog script not found: $source" }

# Copied next to the engine so the task keeps working if the repository moves.
$installRoot = Join-Path $env:LOCALAPPDATA 'MultiPlatformPublisher'
if (-not (Test-Path $installRoot)) { throw "install folder not found: $installRoot" }
$target = Join-Path $installRoot 'mpp-watchdog.ps1'
Copy-Item -Path $source -Destination $target -Force

$command = 'powershell.exe -NoProfile -NonInteractive -WindowStyle Hidden ' +
    "-ExecutionPolicy Bypass -File `"$target`""

# schtasks works without elevation for the current user; the ScheduledTasks
# cmdlets refuse with 0x80070005 on a non-elevated shell.
& schtasks /create /tn 'MPP-Watchdog' /tr $command /sc minute /mo 5 /f | Out-Null

Write-Host "MPP-Watchdog installed: $target"
Write-Host "Run it now with: schtasks /run /tn `"MPP-Watchdog`""
