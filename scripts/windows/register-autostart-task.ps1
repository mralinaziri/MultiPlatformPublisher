# Registers MPP-Autostart for the interactive user.
#
# This one step needs an administrator shell: an ONLOGON task is machine-wide,
# so `schtasks /create /sc onlogon` refuses with "Access is denied" otherwise.
# The task itself runs as the normal user (limited, interactive) so the DPAPI
# master key of that user still opens the database.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/windows/register-autostart-task.ps1
#
# Triggers:
#   AtStartup  + 60s  - the short window right after Windows boots
#   AtLogOn    + 45s  - the case that actually works on this machine, because
#                       the master key is DPAPI-protected for user ali (a task
#                       running before that user logs on cannot decrypt it)
# MultipleInstances=IgnoreNew keeps the two triggers from starting two engines.
#
# Failure handling: RestartCount 3 (every 2 minutes) plus the five-minute
# MPP-Watchdog task. mpp-autostart.ps1 exits 1 when the engine did not appear,
# which is what makes the scheduler retry meaningful.
#
# The watchdog is deliberately NOT touched here: it stays a plain five-minute
# repeating task (created without elevation by install-autostart.ps1).

$ErrorActionPreference = 'Stop'

$installRoot = Join-Path $env:LOCALAPPDATA 'MultiPlatformPublisher'
$target = Join-Path $installRoot 'mpp-autostart.ps1'
if (-not (Test-Path $target)) {
    $source = Join-Path $PSScriptRoot 'mpp-autostart.ps1'
    if (-not (Test-Path $source)) { throw "autostart script not found: $source" }
    Copy-Item -Path $source -Destination $target -Force
}

$user = "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$action = New-ScheduledTaskAction `
    -Execute 'powershell.exe' `
    -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$target`"" `
    -WorkingDirectory $installRoot

$boot = New-ScheduledTaskTrigger -AtStartup
$boot.Delay = 'PT1M'
$logon = New-ScheduledTaskTrigger -AtLogOn -User $user
$logon.Delay = 'PT45S'

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 2) `
    -ExecutionTimeLimit ([TimeSpan]::Zero)

Register-ScheduledTask `
    -TaskName 'MPP-Autostart' `
    -Action $action `
    -Trigger $boot, $logon `
    -Settings $settings `
    -Principal $principal `
    -Description 'MPP: start the tunnel (if closed) and exactly one engine at startup/log on' `
    -Force | Out-Null

Write-Host "Registered MPP-Autostart for $user (AtStartup+60s, AtLogOn+45s, limited, interactive, retry 3x)"
