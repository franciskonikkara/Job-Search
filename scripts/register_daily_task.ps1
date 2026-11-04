# Registers a Windows Task Scheduler job that runs run_daily.ps1 every morning.
# Run once, in PowerShell, as the user who is logged into Claude Code:
#   powershell -ExecutionPolicy Bypass -File scripts\register_daily_task.ps1 -Time 06:30
# Remove it with:  Unregister-ScheduledTask -TaskName "JobCopilotDaily" -Confirm:$false
param(
    [string]$Time = "06:30"
)

$script = Join-Path $PSScriptRoot "run_daily.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`""
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
# StartWhenAvailable: if the VM was off at $Time, run as soon as it's back.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Hours 3)

Register-ScheduledTask -TaskName "JobCopilotDaily" -Action $action `
    -Trigger $trigger -Settings $settings `
    -Description "Gather, curate and tailor today's job list" -Force
Write-Host "Registered JobCopilotDaily to run daily at $Time."
