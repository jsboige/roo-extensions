# save-tool-usage-snapshot.ps1
# #2336 D4: Weekly tool_usage_stats snapshot via MCP save_snapshot action
# Invoked by scheduled task "roo-save-tool-usage-snapshot"
#
# #4884 (30/11/2026): the weekly run on ai-01 timed out on its only call (300 s client cap) and the
# task still reported 0, so the week had no snapshot and nothing said so. The same task replayed at
# 11:29Z wrote the snapshot on its first call (whole session 20 s). Three changes:
#   - the repo root comes from this script's location: the hard-coded C:\dev\roo-extensions outlived
#     the move to D:\ on ai-01, so logs went to the stale checkout and claude -p ran there;
#   - success is read from the tool result ("status": "saved"), and a miss is retried after a delay:
#     on a client timeout the server keeps computing and writes its cache, so a later call is fast;
#   - the exit code tells the truth: 1 when no attempt saved the snapshot, 2 when the last attempt
#     saved only a partial one (#2319 review: "saved-partial" is not "saved").

param(
    [int]$MaxAttempts = 4,
    [int]$RetryDelaySeconds = 900,
    [string]$ClaudeCommand = 'claude',
    [string]$LogDir = ''
)

$ErrorActionPreference = "Stop"
$RepoRoot = [System.IO.Path]::GetFullPath([System.IO.Path]::Combine($PSScriptRoot, '..', '..'))
if ([string]::IsNullOrWhiteSpace($LogDir)) { $LogDir = [System.IO.Path]::Combine($RepoRoot, 'outputs', 'scheduling', 'logs') }
$LogFile = Join-Path $LogDir "snapshot-$(Get-Date -Format 'yyyyMMdd-HHmmss').log"

if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir -Force | Out-Null }

function Write-SnapLog($msg, $level = "INFO") {
    $entry = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] [$level] $msg"
    Write-Host $entry
    Add-Content -Path $LogFile -Value $entry -ErrorAction SilentlyContinue
}

# The tool result travels JSON-escaped inside a stream-json line: \"status\": \"saved\".
# The status is matched with its closing quote: the pattern without one also matched
# "saved-partial" (ms#2091), which is a measurement, not a success. Only an exact "saved"
# ends the loop; "saved-partial" is retried and, if it is the last attempt, reported as such.
function Test-SnapshotStatus([string[]]$Lines, [string]$Status) {
    $pattern = 'status\\?"\s*:\s*\\?"' + [regex]::Escape($Status) + '\\?"'
    foreach ($l in $Lines) { if ($l -match $pattern) { return $true } }
    return $false
}

Write-SnapLog "=== Weekly Tool Usage Snapshot START (repo $RepoRoot, max $MaxAttempts attempt(s)) ==="

# Write prompt to temp file for stdin pipe
$PromptFile = Join-Path ([System.IO.Path]::GetTempPath()) "snapshot-prompt-$(Get-Random).txt"
$promptContent = @"
Run this single MCP tool call and report the result:
roosync_indexing(action: "save_snapshot")

After the result, report:
1. Number of tools in the snapshot
2. File path where the snapshot was saved
3. Whether the operation succeeded or failed

This is a scheduled automated task. Do not modify any files.

=== AGENT STATUS ===
STATUS: success
REASON: [snapshot saved + tool count + file path]
===================
"@

[System.IO.File]::WriteAllText($PromptFile, $promptContent, (New-Object System.Text.UTF8Encoding($false)))

$saved = $false
$lastStatus = 'none'
try {
    Push-Location $RepoRoot
    for ($attempt = 1; $attempt -le $MaxAttempts; $attempt++) {
        Write-SnapLog "Attempt $attempt/$MaxAttempts"
        # Pipe prompt file to claude -p via stdin
        # (cap `--max-budget-usd` retiré 2026-07-01, mandate user : $ phantom forfait, ne doit pas planter un run scheduled)
        $output = @(Get-Content $PromptFile -Raw | & $ClaudeCommand --dangerously-skip-permissions --model haiku -p - --output-format stream-json --verbose 2>&1 | ForEach-Object { $_.ToString() })
        $output | ForEach-Object { Add-Content -Path $LogFile -Value $_ -ErrorAction SilentlyContinue }

        if (Test-SnapshotStatus $output 'saved') {
            $saved = $true
            Write-SnapLog "Snapshot saved on attempt $attempt"
            break
        }
        if (Test-SnapshotStatus $output 'saved-partial') {
            $lastStatus = 'partial'
            Write-SnapLog "Attempt $attempt saved a PARTIAL snapshot (scan state not fresh); a fresh scan is still wanted, retrying" "WARN"
        } else {
            $lastStatus = 'failed'
            Write-SnapLog "Attempt $attempt did not save the snapshot (no status saved in the tool result)" "WARN"
        }
        if ($attempt -lt $MaxAttempts) {
            Write-SnapLog "Waiting $RetryDelaySeconds s: the server keeps computing after a client timeout and writes its cache"
            Start-Sleep -Seconds $RetryDelaySeconds
        }
    }
    Pop-Location
} catch {
    Pop-Location -ErrorAction SilentlyContinue
    Write-SnapLog "FATAL: $_" "ERROR"
    exit 1
} finally {
    Remove-Item $PromptFile -ErrorAction SilentlyContinue
}

if (-not $saved) {
    if ($lastStatus -eq 'partial') {
        Write-SnapLog "=== Weekly Tool Usage Snapshot PARTIAL: the last attempt saved a partial snapshot (scan not fresh); exit 2, not a success ===" "ERROR"
        exit 2
    }
    Write-SnapLog "=== Weekly Tool Usage Snapshot FAILED: no attempt saved the snapshot ===" "ERROR"
    exit 1
}
Write-SnapLog "=== Weekly Tool Usage Snapshot END ==="
exit 0
