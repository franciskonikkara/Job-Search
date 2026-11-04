# Daily job run: gather + curate (app) -> tailor + draft (Claude Code) -> ingest (app).
# Run manually or from Task Scheduler (see register_daily_task.ps1).
# Logs go to backend\data\logs\daily-YYYY-MM-DD.log
param(
    [switch]$NoJobSpy,
    # Use the jobs already gathered (the app's "Tailor with Claude" button).
    [switch]$SkipGather
)

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root "backend"
$python = Join-Path $backend ".venv\Scripts\python.exe"
$today = Get-Date -Format "yyyy-MM-dd"
$logDir = Join-Path $backend "data\logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir "daily-$today.log"

function Log($msg) {
    "$(Get-Date -Format 'HH:mm:ss') $msg" | Tee-Object -FilePath $log -Append
}

Log "=== Daily run $today ==="

Set-Location $backend
if ($SkipGather) {
    Log "Curating from jobs already gathered..."
    & $python -m app.cli curate 2>&1 | ForEach-Object { Log $_ }
    & $python -m app.cli export 2>&1 | ForEach-Object { Log $_ }
} else {
    $prepareArgs = @("-m", "app.cli", "prepare")
    if ($NoJobSpy) { $prepareArgs += "--no-jobspy" }
    Log "Gathering and curating jobs..."
    & $python @prepareArgs 2>&1 | ForEach-Object { Log $_ }
}

Set-Location $root
Log "Running Claude Code to tailor resumes and draft outreach..."
# Claude only reads picks.json and writes files under backend\data\daily, so it
# gets file tools and subagents, not a shell.
& claude -p "/daily-jobs scheduled" `
    --permission-mode acceptEdits `
    --allowedTools "Read,Write,Glob,Grep,Agent" 2>&1 | ForEach-Object { Log $_ }

Set-Location $backend
Log "Importing Claude's output..."
& $python -m app.cli ingest 2>&1 | ForEach-Object { Log $_ }
Log "=== Done ==="
