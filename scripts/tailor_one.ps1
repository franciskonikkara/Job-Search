# Tailor one job now (the extension's "Tailor for this job" button):
# export just that pick -> Claude runs the four-agent chain on it -> load it.
# Status for the extension: data\logs\tailor-<PickId>.json
param([Parameter(Mandatory = $true)][int]$PickId)

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
$logDir = Join-Path $root "data\logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir "tailor-$PickId.log"
$statusFile = Join-Path $logDir "tailor-$PickId.json"
function Log($msg) { "$(Get-Date -Format 'HH:mm:ss') $msg" | Out-File -FilePath $log -Append -Encoding utf8 }
function Status($state, $msg) {
    @{ status = $state; message = $msg; at = (Get-Date -Format s) } | ConvertTo-Json |
        Set-Content -Path $statusFile -Encoding utf8
}

Set-Location $root
Status "running" "Claude is tailoring your resume for this job (a few minutes)."
$exp = & $python -m jobagent export --pick $PickId 2>&1 | Out-String
Log $exp
$m = [regex]::Match($exp, '"picks_file":\s*"([^"]+)"')
if (-not $m.Success) { Status "error" "Couldn't prepare this job for tailoring."; exit 1 }
$picks = $m.Groups[1].Value -replace '\\\\', '\'

# Your own Claude Code sign-in, not the app that started Job Desk.
Get-ChildItem env: | Where-Object { $_.Name -match '^(CLAUDE|ANTHROPIC)' } |
    ForEach-Object { Remove-Item "env:$($_.Name)" }
$envFile = Join-Path $root ".env"
if (Test-Path $envFile) {
    $tok = Select-String -Path $envFile -Pattern '^\s*CLAUDE_CODE_OAUTH_TOKEN\s*=\s*(.+)$' | Select-Object -First 1
    if ($tok) { $env:CLAUDE_CODE_OAUTH_TOKEN = $tok.Matches[0].Groups[1].Value.Trim().Trim('"') }
}

$out = & claude -p "/daily-jobs scheduled picks_file=$picks" `
    --permission-mode acceptEdits `
    --allowedTools "Read,Write,Edit,Glob,Grep,Agent,Bash(.venv/Scripts/python.exe -m jobagent score:*)" `
    2>&1 | Out-String
Log $out
if ($out -match 'Failed to authenticate|not logged in|Please run /login|Invalid API key') {
    Status "error" "Claude Code isn't signed in. Open PowerShell, run: claude, then type /login."
    exit 1
}

$day = (Split-Path -Leaf (Split-Path -Parent $picks))
$ing = & $python -m jobagent ingest --date $day 2>&1 | Out-String
Log $ing
$sc = & $python -m jobagent score $PickId 2>&1 | Out-String
$s = [regex]::Match($sc, '"score":\s*(\d+)')
if ($s.Success) { Status "done" "Tailored. ATS score $($s.Groups[1].Value) (target 80)." }
else { Status "done" "Finished. Open Job Desk to see the result." }
