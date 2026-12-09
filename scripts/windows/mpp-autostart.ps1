# MPP logon/startup starter: one engine, one tunnel, no duplicates.
#
# Runs from the MPP-Autostart scheduled task (AtStartup + AtLogOn with a short
# delay) and is safe to run by hand at any time:
#   1. starts the SOCKS tunnel app (v2rayN) when 127.0.0.1:10808 has no
#      listener, and waits for it before starting the engine;
#   2. starts mpp.exe only when no live engine exists;
#   3. never starts a second copy, and never touches the database.
#
# Exit 0 means "an engine is running". Exit 1 means the start was attempted and
# failed, so Task Scheduler can retry it (RestartCount) and the watchdog picks
# it up too.

param(
    [int]$TunnelPort = 10808,
    [string]$TunnelExe = $env:MPP_TUNNEL_EXE,
    [int]$TunnelWaitSeconds = 120,
    [int]$EngineStartTimeoutSeconds = 90
)

$ErrorActionPreference = 'Continue'

$root = Join-Path $env:LOCALAPPDATA 'MultiPlatformPublisher'
$exe = Join-Path $root 'mpp.exe'
$alivePath = Join-Path $root 'data\engine-alive.json'
$logDir = Join-Path $root 'logs'
$logPath = Join-Path $logDir 'autostart.log'
if (-not $TunnelExe) {
    # v2rayN: the app that owns the SOCKS listener this engine opens on.
    $TunnelExe = 'D:\Games\Programs\v2rayN-windows-64\v2rayN.exe'
}
$breadcrumbFresh = 120   # seconds: a heartbeat this young means a live engine

function Write-AutostartLog([string]$message) {
    if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
    if ((Test-Path $logPath) -and ((Get-Item $logPath).Length -gt 1MB)) {
        Move-Item -Path $logPath -Destination "$logPath.1" -Force
    }
    $line = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $message
    Add-Content -Path $logPath -Value $line -Encoding UTF8
}

function Test-EngineLive {
    $process = Get-Process -Name 'mpp' -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $process) { return $false }
    if (Test-Path $alivePath) {
        $age = ((Get-Date) - (Get-Item $alivePath).LastWriteTime).TotalSeconds
        if ($age -lt $breadcrumbFresh) {
            Write-AutostartLog "engine already running (pid $($process.Id), heartbeat $([int]$age)s) - nothing to do"
            return $true
        }
    }
    Write-AutostartLog "engine pid $($process.Id) is alive but its heartbeat is stale - watchdog owns that"
    return $true
}

function Test-Tunnel {
    $line = netstat -ano -p tcp | Select-String -Pattern "127.0.0.1:$TunnelPort\s+0.0.0.0:0\s+LISTENING"
    return [bool]$line
}

if (-not (Test-Path $exe)) {
    Write-AutostartLog "engine binary is missing: $exe"
    exit 1
}

if (Test-EngineLive) { exit 0 }

if (-not (Test-Tunnel)) {
    if (Test-Path $TunnelExe) {
        Write-AutostartLog "tunnel port $TunnelPort is closed - starting $TunnelExe"
        Start-Process -FilePath $TunnelExe -WindowStyle Minimized
    } else {
        Write-AutostartLog "tunnel port $TunnelPort is closed and $TunnelExe was not found"
    }
    $waited = 0
    while ($waited -lt $TunnelWaitSeconds -and -not (Test-Tunnel)) {
        Start-Sleep -Seconds 3
        $waited += 3
    }
    if (Test-Tunnel) {
        Write-AutostartLog "tunnel is listening after ${waited}s"
    } else {
        Write-AutostartLog "tunnel still closed after ${TunnelWaitSeconds}s - starting the engine anyway (Telegram may be unreachable)"
    }
}

Start-Process -FilePath $exe `
    -ArgumentList 'run', '--confirm-live' `
    -WorkingDirectory $root `
    -WindowStyle Hidden

# Confirm the process really appeared. A silent failure here used to leave the
# engine down until the next watchdog run (up to five minutes).
$started = $null
$waited = 0
while ($waited -lt $EngineStartTimeoutSeconds) {
    Start-Sleep -Seconds 3
    $waited += 3
    $started = Get-Process -Name 'mpp' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($started) { break }
}

if (-not $started) {
    Write-AutostartLog "engine did not start within ${EngineStartTimeoutSeconds}s - asking the scheduler to retry"
    exit 1
}

Write-AutostartLog "started the engine (logon autostart), pid $($started.Id)"
exit 0
