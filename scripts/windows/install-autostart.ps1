# Installs the MPP logon autostart task for the current Windows user.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/windows/install-autostart.ps1
#
# MPP-Autostart   at log on, 75s delay  -> mpp-autostart.ps1, which starts the
#                                          tunnel if needed and exactly one
#                                          engine (no manual `run` after boot)
# MPP-Watchdog    every 5 minutes       -> starts a missing/hung engine; it is
#                                          enabled at boot too (StartWhenAvailable)
#
# Per-user tasks, no administrator rights. Remove with:
#   schtasks /delete /tn "MPP-Autostart" /f

$ErrorActionPreference = 'Stop'

$source = Join-Path $PSScriptRoot 'mpp-autostart.ps1'
if (-not (Test-Path $source)) { throw "autostart script not found: $source" }

$installRoot = Join-Path $env:LOCALAPPDATA 'MultiPlatformPublisher'
if (-not (Test-Path $installRoot)) { throw "install folder not found: $installRoot" }
$target = Join-Path $installRoot 'mpp-autostart.ps1'
Copy-Item -Path $source -Destination $target -Force

$command = 'powershell.exe -NoProfile -NonInteractive -WindowStyle Hidden ' +
    "-ExecutionPolicy Bypass -File `"$target`""

# The watchdog is the fallback that keeps running every five minutes. schtasks
# creates it without elevation; the autostart task itself is ONLOGON, which
# Windows only allows from an administrator shell, so that one is registered by
# register-autostart-task.ps1.
& schtasks /create /tn 'MPP-Watchdog' /tr $command.Replace($target, (Join-Path $installRoot 'mpp-watchdog.ps1')) /sc minute /mo 5 /f | Out-Null
& schtasks /change /tn 'MPP-Watchdog' /enable | Out-Null

# The Startup-folder link runs the same script a little later, so a disabled
# task cannot leave the PC with no engine at all.
$startup = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup'
$vbs = Join-Path $PSScriptRoot 'startup-mpp.vbs'
if ((Test-Path $startup) -and (Test-Path $vbs)) {
    Copy-Item -Path $vbs -Destination (Join-Path $startup 'MultiPlatformPublisher.vbs') -Force
    Write-Host "Startup launcher updated: $startup\MultiPlatformPublisher.vbs"
}

$autostartExists = & schtasks /query /tn 'MPP-Autostart' 2>$null
if (-not $autostartExists) {
    Write-Host "MPP-Autostart is not registered yet (needs one administrator run):" -ForegroundColor Yellow
    Write-Host "  powershell -ExecutionPolicy Bypass -File scripts\windows\register-autostart-task.ps1"
}

Write-Host "Autostart script installed: $target"
Write-Host "Run it now with: schtasks /run /tn `"MPP-Autostart`""
Write-Host "Autostart log:   $installRoot\logs\autostart.log"
