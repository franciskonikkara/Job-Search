# Runs run_daily.ps1 every morning via Windows Task Scheduler.
# Once, in PowerShell, as the user who is signed in to Claude Code:
#   powershell -ExecutionPolicy Bypass -File scripts\register_daily_task.ps1 -Time 06:30
# Remove:  Unregister-ScheduledTask -TaskName "JobAgentDaily" -Confirm:$false
param([string]$Time = "06:30")

$script = Join-Path $PSScriptRoot "run_daily.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`""
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
# StartWhenAvailable: if the PC was off at $Time, run as soon as it's back on.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 3)
Register-ScheduledTask -TaskName "JobAgentDaily" -Action $action -Trigger $trigger `
    -Settings $settings -Description "Find, rank and tailor today's job list" -Force
Write-Host "Registered JobAgentDaily to run daily at $Time."
