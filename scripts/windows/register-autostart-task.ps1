# Registers MPP-Autostart (AtLogOn, 75s delay) for the interactive user.
#
# This one step needs an administrator shell: an ONLOGON task is machine-wide,
# so `schtasks /create /sc onlogon` refuses with "Access is denied" otherwise.
# The task itself runs as the normal user (limited, interactive) so the DPAPI
# master key of that user still opens the database.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/windows/register-autostart-task.ps1
#
# The watchdog is deliberately NOT touched here: it stays a plain five-minute
# repeating task (created without elevation by install-autostart.ps1). Giving
# it an AtLogOn trigger would only arm its repetition at the next logon, so the
# guard would sit idle until a reboot.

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
# 75 seconds: enough for the network stack and the SOCKS tunnel to come up.
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$trigger.Delay = 'PT1M15S'
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit ([TimeSpan]::Zero)

Register-ScheduledTask `
    -TaskName 'MPP-Autostart' `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Principal $principal `
    -Description 'MPP: start the tunnel (if closed) and exactly one engine at log on' `
    -Force | Out-Null

Write-Host "Registered MPP-Autostart for $user (AtLogOn + 75s, limited, interactive)"
