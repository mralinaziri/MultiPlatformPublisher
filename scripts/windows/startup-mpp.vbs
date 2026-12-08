' MPP at Windows logon: wait for the network, then run the one autostart script.
'
' This file lives in the user's Startup folder
' (%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\MultiPlatformPublisher.vbs)
' and is the fallback for when the MPP-Autostart scheduled task is disabled.
' It never starts a second engine: mpp-autostart.ps1 checks the running process
' and the cycle breadcrumb first.

Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

root = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\MultiPlatformPublisher"
script = root & "\mpp-autostart.ps1"

' The scheduled task fires 75s after logon; waiting a little longer here means
' the task wins when both exist and this one becomes a pure safety net.
WScript.Sleep 90000

If Not fso.FileExists(script) Then
    ' Nothing to launch yet: record why instead of failing silently.
    Set log = fso.OpenTextFile(root & "\logs\autostart.log", 8, True)
    log.WriteLine Now & " startup vbs: script missing: " & script
    log.Close
    WScript.Quit 1
End If

sh.CurrentDirectory = root
sh.Run "powershell.exe -NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File """ & script & """", 0, False
