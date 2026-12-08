# MPP engine watchdog.
#
# The engine itself keeps running through network outages, but a crash, a
# closed window or a hung thread leaves nothing behind. This script is meant to
# run every few minutes (Scheduled Task installed by install-watchdog.ps1) and
# does exactly two things:
#   1. start mpp.exe when it is not running;
#   2. restart it when the process is alive but its cycle breadcrumb
#      (data/engine-alive.json) has not been refreshed for $staleSeconds.
# It never starts a second copy and never touches the database.

$ErrorActionPreference = 'Continue'

$root = Join-Path $env:LOCALAPPDATA 'MultiPlatformPublisher'
$exe = Join-Path $root 'mpp.exe'
$dataDir = Join-Path $root 'data'
$alivePath = Join-Path $dataDir 'engine-alive.json'
$logPath = Join-Path $root 'logs\watchdog.log'
$staleSeconds = 180
$startGraceSeconds = 300

function Write-WatchdogLog([string]$message) {
    $dir = Split-Path -Parent $logPath
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    if ((Test-Path $logPath) -and ((Get-Item $logPath).Length -gt 1MB)) {
        Move-Item -Path $logPath -Destination "$logPath.1" -Force
    }
    $line = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $message
    Add-Content -Path $logPath -Value $line -Encoding UTF8
}

function Start-Engine([string]$reason) {
    Start-Process -FilePath $exe `
        -ArgumentList 'run', '--confirm-live' `
        -WorkingDirectory $root `
        -WindowStyle Hidden
    Write-WatchdogLog "started the engine ($reason)"
}

if (-not (Test-Path $exe)) {
    Write-WatchdogLog "engine binary is missing: $exe"
    exit 1
}

$process = Get-Process -Name 'mpp' -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $process) {
    Start-Engine 'process was not running'
    exit 0
}

$startedAt = $process.StartTime
$age = ((Get-Date) - $startedAt).TotalSeconds
if ($age -lt $startGraceSeconds) {
    # Still loading the database and the first sync: no breadcrumb expected yet.
    exit 0
}

if (-not (Test-Path $alivePath)) {
    Write-WatchdogLog "no cycle breadcrumb after $([int]$age)s; restarting pid $($process.Id)"
    Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 3
    Start-Engine 'missing breadcrumb'
    exit 0
}

$stale = ((Get-Date) - (Get-Item $alivePath).LastWriteTime).TotalSeconds
if ($stale -gt $staleSeconds) {
    Write-WatchdogLog "engine cycle stalled for $([int]$stale)s (pid $($process.Id)); restarting"
    Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 3
    Start-Engine 'stalled cycle'
    exit 0
}

exit 0
