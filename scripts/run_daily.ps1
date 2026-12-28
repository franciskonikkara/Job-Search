# The daily run: find + rank + people (app) -> tailor + draft (Claude Code) -> load results (app).
# Run by hand or from Task Scheduler (register_daily_task.ps1). Log: data\logs\daily-YYYY-MM-DD.log
param(
    # Use jobs already found (the dashboard's "Tailor with Claude" button).
    [switch]$SkipFind
)

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
$today = Get-Date -Format "yyyy-MM-dd"
$logDir = Join-Path $root "data\logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir "daily-$today.log"
function Log($msg) { "$(Get-Date -Format 'HH:mm:ss') $msg" | Tee-Object -FilePath $log -Append }

$statusFile = Join-Path $logDir "tailor-status.json"
function Status($state, $msg) {
    @{ status = $state; message = $msg; at = (Get-Date -Format s) } | ConvertTo-Json |
        Set-Content -Path $statusFile -Encoding utf8
}

Set-Location $root
Status "running" "Claude is tailoring today's list."
Log "=== Daily run $today ==="
if ($SkipFind) {
    Log "Exporting today's list for Claude..."
    & $python -m jobagent contacts 2>&1 | ForEach-Object { Log $_ }
    & $python -m jobagent export 2>&1 | ForEach-Object { Log $_ }
} else {
    Log "Finding jobs, building the list, finding people..."
    & $python -m jobagent prepare 2>&1 | ForEach-Object { Log $_ }
}

Log "Claude Code: tailoring resumes, answers and outreach drafts..."
# Use your own Claude Code sign-in, not the settings of whatever app started
# Job Desk (the Claude desktop app passes its own login and proxy down).
Get-ChildItem env: | Where-Object { $_.Name -match '^(CLAUDE|ANTHROPIC)' } |
    ForEach-Object { Remove-Item "env:$($_.Name)" }
# Optional long-lived token from `claude setup-token`, kept in .env.
$envFile = Join-Path $root ".env"
if (Test-Path $envFile) {
    $tok = Select-String -Path $envFile -Pattern '^\s*CLAUDE_CODE_OAUTH_TOKEN\s*=\s*(.+)$' | Select-Object -First 1
    if ($tok) { $env:CLAUDE_CODE_OAUTH_TOKEN = $tok.Matches[0].Groups[1].Value.Trim().Trim('"') }
}
$claudeOut = New-Object System.Collections.Generic.List[string]
# Claude reads picks.json and writes files under data\daily. Its only shell
# access is the resume scorer, for the tailoring loop. It cannot send anything.
& claude -p "/daily-jobs scheduled" `
    --permission-mode acceptEdits `
    --allowedTools "Read,Write,Edit,Glob,Grep,Agent,Bash(.venv/Scripts/python.exe -m jobagent score:*)" `
    2>&1 | ForEach-Object { $claudeOut.Add("$_"); Log $_ }
$authFailed = ($claudeOut -join "`n") -match 'Failed to authenticate|not logged in|Please run /login|Invalid API key'
if ($authFailed) { Log "Claude Code isn't signed in; nothing was tailored." }

Log "Loading Claude's work, drafting follow-ups, checking replies, updating Excel..."
& $python -m jobagent finish 2>&1 | ForEach-Object { Log $_ }
$ingest = (Get-Content $log -Tail 25 | Select-String '"updated":\s*(\d+)' | Select-Object -Last 1)
$n = if ($ingest) { $ingest.Matches[0].Groups[1].Value } else { "0" }
if ($authFailed) {
    Status "error" "Claude Code isn't signed in. Open a normal PowerShell window (not inside the Claude app), run: claude, then type /login. Or run: claude setup-token and put CLAUDE_CODE_OAUTH_TOKEN=... in .env."
} else {
    Status "done" "Claude tailored $n job(s). Results are loaded."
}
Log "=== Done ==="
