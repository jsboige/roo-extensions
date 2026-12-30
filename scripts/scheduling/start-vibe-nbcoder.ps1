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

    The plan is read up to -UsageAttempts times (pause -UsageRetryPauseS between tries): a client
    that stays silent once under load must not hold a whole tick. -LaunchGapS hands the scheduler
    --launch-gap-s so one tick launches at most one grain: a burst of checkouts starves the reseal
    of every grain that finishes meanwhile.

    Exit codes: 0 = tick done; 1 = the tick stopped early, on a precondition of the seat or on an
    uncaught error (both leave a line in the log); otherwise the scheduler's own code.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts/scheduling/start-vibe-nbcoder.ps1 -DryRun
#>
[CmdletBinding()]
param(
    [string]$RepoRoot = '',   # the checkout that holds the harness and outputs/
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
    [int]$UsageAttempts = 2,
    [int]$UsageRetryPauseS = 15,
    [int]$UsageFallbackMin = 60,
    [int]$UsageProbeMargin = 10, # a plan within this margin of the cap is read again at once
    [int]$UsageTrustMin = 360,   # how long a reading stays usable as a lower bound (6 h)
    [int]$UsageStaleMargin = 5,  # how far below the cap a stale reading must stay for the launches to go on
    [double]$UsagePointsPerHour = 2, # how fast the plan may grow: bounds the headroom a stale reading leaves
    [int]$LaunchGapS = 60,
    [string]$AcpDriver,     # ACP client asked for /usage; default: the copy beside this script
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
# #5976: the default of -RepoRoot is resolved HERE, not in the parameter block.
# A script that carries [CmdletBinding()] is an ADVANCED script: under Windows
# PowerShell 5.1 its parameters are bound BEFORE the script scope exists, so
# $PSScriptRoot is empty in a default value -- and an interpolated default turns
# silently into a relative path ("/../..", measured 30/12): the tick then read the
# harness and its outputs under the root of the current drive. PowerShell 7 binds
# later and was never affected.
if (-not $RepoRoot) { $RepoRoot = "$PSScriptRoot/../.." }
$repo = (Resolve-Path $RepoRoot).Path -replace '\\', '/'
if (-not $StateDir) { $StateDir = "$repo/outputs/vibe/nbcoder" }
$bridgeDir = "$repo/outputs/vibe/bridge"
if (-not $McpRoot) { $McpRoot = "$repo/mcps/internal" }
$harness = "$McpRoot/servers/sk-agent/harness/nb_coder/nb_coder_scheduler.py"
# the client driver ships beside this script, like vibe_chat_bridge.py: a tick started from an
# interim worktree asks THAT tree's driver, not the clone's (28/12: the 08:36Z tick, run from
# the worktree, asked the clone's driver whose 90 s session/new budget failed under load)
if (-not $AcpDriver) { $AcpDriver = "$PSScriptRoot/vibe-acp-driver.py" }
$queue = "$StateDir/queue.jsonl"
$null = New-Item -ItemType Directory -Force $StateDir, $bridgeDir, $WorktreeRoot
$log = "$StateDir/tick-$([DateTime]::UtcNow.ToString('yyyyMMdd')).log"

function Write-Tick([string]$Text) {
    $line = "$([DateTime]::UtcNow.ToString('HH:mm:ssZ')) $Text"
    Write-Output $line
    [System.IO.File]::AppendAllText($log, "$line`n", [System.Text.UTF8Encoding]::new($false))
}

# Runs a native command for the tick and returns its two streams apart. Under Stop (PS 5.1) the
# first line a native command writes on stderr is a terminating error as soon as it is redirected:
# the 04:51Z tick of 28/12 died at its /usage call, exit 1 and no line in the log. Continue for
# the call only, as Update-Clone does for git.
function Invoke-Native([string]$Exe, [string[]]$Arguments) {
    $ErrorActionPreference = 'Continue'
    $records = @(& $Exe @Arguments 2>&1)
    $code = $LASTEXITCODE
    $err = @($records | Where-Object { $_ -is [System.Management.Automation.ErrorRecord] } |
        ForEach-Object { "$($_.Exception.Message)" })                 # PS 7 hands stderr over as text
    [pscustomobject]@{
        Out  = (@($records | Where-Object { $_ -isnot [System.Management.Automation.ErrorRecord] }) | Out-String)
        Err  = ($err -join "`n")
        Code = $code
    }
}

# any other terminating error of the tick leaves one line in the log: the task runs under
# wscript, which shows nothing (28/12: LastTaskResult 1, no line, nothing to read)
trap {
    if ($log) { Write-Tick "TICK FAILED at line $($_.InvocationInfo.ScriptLineNumber): $($_.Exception.Message)" }
    exit 1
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
foreach ($p in @($python, $harness, $queue, $AcpDriver, $CoursIA)) {
    if (-not $p -or -not (Test-Path $p)) { Write-Tick "BLOCKED: missing $p (python, harness, queue, driver or CoursIA clone)"; exit 1 }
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
# The plan the client read last, with the time it read it. A probe that cannot answer must not
# hold the whole production: three ticks in a row held every launch on an unreadable plan
# (28/12, 07:36Z, 07:51Z, 08:36Z), and the 08:45Z tick froze the launches with the counter at
# 71 % for a cap of 97 %. A reading is a LOWER BOUND -- the plan only grows -- so it stays usable
# for -UsageTrustMin, as long as the headroom it leaves covers the growth since (Get-PlanHeadroom).
function Get-CachedPlan {
    param([int]$MaxAgeMin = 0)
    if ($MaxAgeMin -le 0) { $MaxAgeMin = $UsageFallbackMin }
    $f = "$StateDir/plan.json"
    if (-not (Test-Path $f)) { return $null }
    try { $c = Get-Content $f -Raw | ConvertFrom-Json } catch { return $null }
    if (-not $c -or -not $c.pct) { return $null }
    $age = [int]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - [int64]$c.epoch)
    if ($age -lt 0 -or $age -gt ($MaxAgeMin * 60)) { return $null }
    return @{ pct = [int]$c.pct; ageMin = [int]($age / 60) }
}
# How far below the cap a reading may sit for the launches to go on without a fresh number. A
# reading is a LOWER BOUND (the plan only grows), so the margin has to cover what the plan may
# have grown since: the time that passed, at a generous 2 points per hour.
function Get-PlanHeadroom([int]$AgeMin) {
    $byAge = [int][Math]::Ceiling(($AgeMin / 60.0) * $UsagePointsPerHour)
    return [Math]::Max($UsageStaleMargin, $byAge)
}
# The plan read OUT of the tick's way: the client takes minutes to answer under load, and a tick
# that waits delays every launch (28/12: the 09:36Z passage ran 17 min). The helper writes
# plan.json for the NEXT tick; it decides nothing.
function Start-UsageProbe {
    $probeLog = "$StateDir/usage-probe.log"
    if (Test-Path $probeLog) {
        $last = (Get-Item $probeLog).LastWriteTimeUtc
        if (([DateTime]::UtcNow - $last).TotalMinutes -lt 10) {
            Write-Tick 'a usage probe is already running, none started'
            return
        }
    }
    $probeScript = "$PSScriptRoot/vibe-usage-probe.ps1"
    if (-not (Test-Path $probeScript)) { Write-Tick "no usage probe helper at $probeScript"; return }
    $probeArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"{0}"' -f $probeScript),
        '-Python', ('"{0}"' -f $python), '-AcpDriver', ('"{0}"' -f $AcpDriver),
        '-CoursIA', ('"{0}"' -f $CoursIA), '-StateDir', ('"{0}"' -f $StateDir))
    Start-Process -FilePath 'powershell.exe' -ArgumentList $probeArgs -WindowStyle Hidden
    Write-Tick 'a usage probe runs in the background for the next tick'
}
function Save-CachedPlan([int]$Value) {
    $payload = '{"pct":' + $Value + ',"epoch":' + [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() + '}'
    [System.IO.File]::WriteAllText("$StateDir/plan.json", $payload, [System.Text.UTF8Encoding]::new($false))
}

# /usage is answered by the client itself: no model call. Asked again while it stays unreadable
# (a start that answers in 19 s by hand did not answer in the driver's 120 s under load).
#
# The gate does not have to be read on EVERY passage: under load the client takes minutes to
# answer (28/12: the 09:36Z passage ran 17 min and the 09:51Z passage was REFUSED, the task
# refusing a second instance), and every passage that waits delays every launch. The plan is
# read when its last reading has aged out (-UsageFallbackMin) or when it comes close to the cap
# (-UsageProbeMargin); between those reads the last one stands.
# A reading that aged out but stays far below the cap (-UsageStaleMargin, and far enough for the
# growth it leaves) still lets the launches go on: it is a lower bound, and the refresh runs in the
# background for the next tick. Close to the cap, the client is asked again, blocking.
$pct = '?'
$usage = $null
$cachedFresh = Get-CachedPlan -MaxAgeMin $UsageFallbackMin
$cachedAny = Get-CachedPlan -MaxAgeMin $UsageTrustMin
if ($cachedFresh -and $cachedFresh.pct -lt ($MaxPlanPct - $UsageProbeMargin)) {
    $pct = $cachedFresh.pct
    Write-Tick "plan $pct % (read $($cachedFresh.ageMin) min ago, the client was not asked)"
} elseif ($cachedAny -and $cachedAny.pct -lt ($MaxPlanPct - $UsageProbeMargin) -and
          $cachedAny.pct -lt ($MaxPlanPct - (Get-PlanHeadroom $cachedAny.ageMin))) {
    # The reading aged out, but it is a LOWER BOUND and it sits far below the cap: the launches
    # go on, and the refresh runs in the background for the next tick (28/12: the 08:45Z tick
    # froze every launch on an unreadable plan, with the counter at 71 % for a cap of 97 %).
    $pct = $cachedAny.pct
    Write-Tick "plan $pct % (read $($cachedAny.ageMin) min ago, stale: the launches continue)"
    if (-not $DryRun) { Start-UsageProbe }
} else {
    for ($attempt = 1; $attempt -le [Math]::Max(1, $UsageAttempts); $attempt++) {
        $usage = Invoke-Native $python @('-X', 'utf8', $AcpDriver, '--cwd', $CoursIA,
            '--prompt', '/usage', '--timeout', '90')
        if ($usage.Out -match 'plan:\s*(\d+)\s*%') {
            $pct = [int]$Matches[1]
            Save-CachedPlan $pct
            if ($pct -ge $MaxPlanPct) { $hold += "plan used at $pct % >= $MaxPlanPct" }
            break
        }
        # what the driver said instead of the plan, its error first
        $said = (@($usage.Err, $usage.Out) -join "`n") -split "`n"
        $why = Get-Cause $said
        if ($attempt -lt $UsageAttempts) {
            Write-Tick "usage attempt $attempt/$UsageAttempts unreadable: $why"
            Start-Sleep -Seconds $UsageRetryPauseS
        } else {
            # the plan we read last, while it is fresh: the production does not stop because the
            # client could not answer (28/12: three ticks held every launch on an unreadable plan)
            $cached = Get-CachedPlan -MaxAgeMin $UsageTrustMin
            if ($cached -and $cached.pct -lt ($MaxPlanPct - (Get-PlanHeadroom $cached.ageMin))) {
                $pct = $cached.pct
                Write-Tick "plan $pct % (read $($cached.ageMin) min ago, the client stayed silent)"
                if (-not $DryRun) { Start-UsageProbe }
            } else { $hold += "plan usage not readable: $why" }
        }
    }
}

# 3. one reconciliation pass
$env:NBCODER_LANE = $Lane
$env:NBCODER_GH_USER = $GhUser
$seatAgent = "$repo/mcps/internal/servers/sk-agent"     # the venv and the config of the seat, whatever tree the harness is in
$env:NBCODER_SK_PY = "$seatAgent/venv/Scripts/python.exe"
$env:NBCODER_SK_CONFIG = "$seatAgent/sk_agent_config.json"
$env:PYTHONUTF8 = '1'
# a Rust kernel took 7 s and 20 s to answer on po-2025 (28/12), and 41 s measured alone while six
# grains were in flight; six that start together did not answer in 180 s, and five grains died there
# with their notebook written. The papermill server gives up at 30 by default.
$env:PAPERMILL_MCP_KERNEL_START_TIMEOUT = '600'
$schedArgs = @('-X', 'utf8', $harness, '--queue', $queue, '--state-dir', $StateDir, '--repo', $CoursIA,
    '--lane', $Lane, '--claim', '--claim-late', '--max-stage', '5', '--agent', $Agent, '--verifier-agent', $VerifierAgent,
    '--gate-mode', 'off', '--max-active', $MaxActive, '--max-launch', $MaxLaunch, '--fresh-worktree',
    '--worktree-root', $WorktreeRoot, '--detach-drivers', '--once',
    '--intention', 'production Mistral Vibe par nb_coder (roo-extensions #5541)')
if ($LaunchGapS -gt 0) { $schedArgs += @('--launch-gap-s', $LaunchGapS) }
if ($hold) {
    # an existing STOP freezes launches; the scheduler reads another file when only this tick holds
    $holdFile = "$StateDir/HOLD"
    [System.IO.File]::WriteAllText($holdFile, ($hold -join '; '), [System.Text.UTF8Encoding]::new($false))
    $schedArgs += @('--stop-file', $holdFile)
}
if ($DryRun) { $schedArgs += '--dry-run' }
Write-Tick "plan $pct %, disk $freeGB GB, launches: $(if ($hold) { 'HELD (' + ($hold -join '; ') + ')' } else { "up to $MaxLaunch, $MaxActive in flight" })"
$pass = Invoke-Native $python $schedArgs
$rc = $pass.Code
Write-Tick "scheduler exit $rc`n$($pass.Out.Trim())$(if ($pass.Err) { "`n[scheduler stderr]`n$($pass.Err)" })"
exit $rc
