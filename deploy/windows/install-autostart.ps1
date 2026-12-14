# Starts LeadAtlas automatically when you log in to Windows, and keeps it running (restarts on crash).
# Run once in PowerShell:   powershell -ExecutionPolicy Bypass -File deploy\windows\install-autostart.ps1
# Remove again:             Unregister-ScheduledTask -TaskName LeadAtlas -Confirm:$false
$bat = Join-Path $PSScriptRoot "run-forever.bat"
$action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$bat`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
  -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName "LeadAtlas" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Host "LeadAtlas will now start at every login and restart itself if it stops."
Write-Host "Also set Windows to never sleep while plugged in: Settings > System > Power > Screen and sleep > Never."
