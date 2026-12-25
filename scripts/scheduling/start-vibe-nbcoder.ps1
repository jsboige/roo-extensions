<#
.SYNOPSIS
    One tick of the Vibe notebook producer (#5541): keep the chat bridge alive, then let the
    nb_coder scheduler reconcile its queue once.

.DESCRIPTION
    The producer is Mistral's official client behind vibe_chat_bridge.py; the harness is
    mcps/internal/servers/sk-agent/harness/nb_coder: it executes the notebook, gates it, has it
    verified by another model, and only then opens the PR. Everything that lasts lives in the
    scheduler's state directory, so a tick can die or be skipped without losing a grain: the
    drivers are detached and the next tick adopts them.

    The scheduler runs the claim script and the guards found in the -CoursIA clone, so each tick
    first moves that clone to origin/main, detached: its branches stay where they are.

    A tick launches nothing new when: the STOP file exists, the disk is under -MinFreeGB, the
    bridge does not answer, the plan is used at -MaxPlanPct or more, or the clone cannot be moved
    (not a git clone, local changes, fetch or switch failed). The reason carries what git said.
    Grains in flight always go on, and the scheduler still collects their results.

    Exit codes: 0 = tick done; 1 = a precondition of the seat is broken (see the log);
    otherwise the scheduler's own code.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts/scheduling/start-vibe-nbcoder.ps1 -DryRun
#>
[CmdletBinding()]
param(
    [string]$RepoRoot = "$PSScriptRoot/../..",   # the checkout that holds the harness and outputs/
    [string]$McpRoot,       # checkout of jsboige-mcp-servers whose nb_coder runs; default: the submodule
    [string]$StateDir,
    [string]$CoursIA = 'D:/dev/CoursIA-vibe-runtime',
    [string]$WorktreeRoot = 'D:/dev/CoursIA-vibe/_nb',
    [string]$Lane = 'myia-po-2025:CoursIA',
    [string]$GhUser = 'jsboige',
    [string]$Agent = 'notebook-coder-vibe',
    [string]$VerifierAgent = 'critic',
    [int]$MaxActive = 3,
    [int]$MaxLaunch = 1,
    [int]$MinFreeGB = 300,
    [int]$MaxPlanPct = 97,
    [int]$Port = 8391,
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path $RepoRoot).Path -replace '\\', '/'
if (-not $StateDir) { $StateDir = "$repo/outputs/vibe/nbcoder" }
$bridgeDir = "$repo/outputs/vibe/bridge"
if (-not $McpRoot) { $McpRoot = "$repo/mcps/internal" }
$harness = "$McpRoot/servers/sk-agent/harness/nb_coder/nb_coder_scheduler.py"
$queue = "$StateDir/queue.jsonl"
$null = New-Item -ItemType Directory -Force $StateDir, $bridgeDir, $WorktreeRoot
$log = "$StateDir/tick-$([DateTime]::UtcNow.ToString('yyyyMMdd')).log"

function Write-Tick([string]$Text) {
    $line = "$([DateTime]::UtcNow.ToString('HH:mm:ssZ')) $Text"
    Write-Output $line
    [System.IO.File]::AppendAllText($log, "$line`n", [System.Text.UTF8Encoding]::new($false))
}

function Test-Bridge {
    try { return (Invoke-RestMethod "http://127.0.0.1:$Port/health" -TimeoutSec 5).status -eq 'ok' }
    catch { return $false }
}

# the first two lines git printed: its error, and usually the file or path it is about
function Get-Cause($Lines) {
    (@($Lines | ForEach-Object { "$_".Trim() } | Where-Object { $_ }) | Select-Object -First 2) -join ' '
}

# returns why the clone could not be brought to origin/main, or nothing; a dry run only reads it
function Update-Clone {
    $ErrorActionPreference = 'Continue'     # git writes its warnings on stderr
    $out = @(git -C $CoursIA status --porcelain --untracked-files=no 2>&1)
    if ($LASTEXITCODE) { return "the CoursIA clone cannot be read: $(Get-Cause $out)" }
    $changed = @($out | Where-Object { $_ -isnot [System.Management.Automation.ErrorRecord] })
    if ($changed) { return "the CoursIA clone has local changes: $(Get-Cause $changed)" }
    if ($DryRun) { return }
    # an explicit refspec: a clone with a narrow one would keep a stale origin/main without an error
    $out = git -C $CoursIA fetch -q origin +refs/heads/main:refs/remotes/origin/main 2>&1
    if ($LASTEXITCODE) { return "the CoursIA clone cannot fetch origin/main: $(Get-Cause $out)" }
    $out = git -C $CoursIA checkout -q --detach origin/main 2>&1
    if ($LASTEXITCODE) { return "the CoursIA clone cannot move to origin/main: $(Get-Cause $out)" }
}

$python = (Get-Command python -ErrorAction SilentlyContinue).Source
foreach ($p in @($python, $harness, $queue, $CoursIA)) {
    if (-not $p -or -not (Test-Path $p)) { Write-Tick "BLOCKED: missing $p (python, harness, queue or CoursIA clone)"; exit 1 }
}

# 1. the bridge: one process, restarted when it does not answer
if (-not (Test-Bridge)) {
    if ($DryRun) { Write-Tick 'DRY-RUN: the bridge is down, it would be started' }
    else {
        $bridgeArgs = @('-X', 'utf8', '-u', "`"$PSScriptRoot/vibe_chat_bridge.py`"", '--port', $Port,
            '--home', "`"$bridgeDir/home`"", '--ledger', "`"$bridgeDir/calls.jsonl`"", '--max-parallel', $MaxActive)
        Start-Process -FilePath $python -ArgumentList $bridgeArgs -WindowStyle Hidden `
            -RedirectStandardOutput "$bridgeDir/bridge.log" -RedirectStandardError "$bridgeDir/bridge.err.log"
        $deadline = [Diagnostics.Stopwatch]::StartNew()
        while (-not (Test-Bridge) -and $deadline.Elapsed.TotalSeconds -lt 30) { Start-Sleep -Seconds 1 }
        Write-Tick "bridge started: answers=$(Test-Bridge)"
    }
}

# 2. may this tick launch something new?
$hold = @()
if (Test-Path "$StateDir/STOP") { $hold += 'STOP file' }
$drive = (Get-Item $WorktreeRoot).PSDrive
$freeGB = [math]::Floor($drive.Free / 1GB)
if ($freeGB -lt $MinFreeGB) { $hold += "disk $($drive.Name): $freeGB GB free < $MinFreeGB" }
if (-not $DryRun -and -not (Test-Bridge)) { $hold += 'the bridge does not answer' }
if (Test-Path "$CoursIA/.git") {
    $stale = Update-Clone
    if ($stale) { $hold += $stale }
    elseif ($DryRun) { Write-Tick 'DRY-RUN: the CoursIA clone would be moved to origin/main' }
} else { $hold += 'the CoursIA clone is not a git clone' }
# /usage is answered by the client itself: no model call
$usage = & $python -X utf8 "$repo/scripts/scheduling/vibe-acp-driver.py" --cwd $CoursIA --prompt '/usage' --timeout 90 2>&1 | Out-String
if ($usage -match 'plan:\s*(\d+)\s*%') {
    $pct = [int]$Matches[1]
    if ($pct -ge $MaxPlanPct) { $hold += "plan used at $pct % >= $MaxPlanPct" }
} else { $pct = '?'; $hold += 'plan usage not readable' }

# 3. one reconciliation pass
$env:NBCODER_LANE = $Lane
$env:NBCODER_GH_USER = $GhUser
$seatAgent = "$repo/mcps/internal/servers/sk-agent"     # the venv and the config of the seat, whatever tree the harness is in
$env:NBCODER_SK_PY = "$seatAgent/venv/Scripts/python.exe"
$env:NBCODER_SK_CONFIG = "$seatAgent/sk_agent_config.json"
$env:PYTHONUTF8 = '1'
# a Rust kernel answers in 40 s and more on a loaded seat; the papermill server gives up at 30 by default
$env:PAPERMILL_MCP_KERNEL_START_TIMEOUT = '180'
$schedArgs = @('-X', 'utf8', $harness, '--queue', $queue, '--state-dir', $StateDir, '--repo', $CoursIA,
    '--lane', $Lane, '--claim', '--claim-late', '--max-stage', '5', '--agent', $Agent, '--verifier-agent', $VerifierAgent,
    '--gate-mode', 'off', '--max-active', $MaxActive, '--max-launch', $MaxLaunch, '--fresh-worktree',
    '--worktree-root', $WorktreeRoot, '--detach-drivers', '--once',
    '--intention', 'production Mistral Vibe par nb_coder (roo-extensions #5541)')
if ($hold) {
    # an existing STOP freezes launches; the scheduler reads another file when only this tick holds
    $holdFile = "$StateDir/HOLD"
    [System.IO.File]::WriteAllText($holdFile, ($hold -join '; '), [System.Text.UTF8Encoding]::new($false))
    $schedArgs += @('--stop-file', $holdFile)
}
if ($DryRun) { $schedArgs += '--dry-run' }
Write-Tick "plan $pct %, disk $freeGB GB, launches: $(if ($hold) { 'HELD (' + ($hold -join '; ') + ')' } else { "up to $MaxLaunch, $MaxActive in flight" })"
$out = & $python @schedArgs 2>&1 | Out-String
$rc = $LASTEXITCODE
Write-Tick "scheduler exit $rc`n$($out.Trim())"
exit $rc
