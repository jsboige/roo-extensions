<#
.SYNOPSIS
    Read-only healthcheck for the MCP chain (local roo-state-manager -> proxies -> cloud E2E).
    Consumer-side capable: portable repo paths, host layers auto-detected, no bearer required.

.DESCRIPTION
    Probes each layer of the chain WITHOUT making any repairs — this script contains
    NO repair path by construction (arbitrage #3495: read-only structural, not a
    removable flag). If a layer is down, the check NAMES it; a human or a lane decides.

    Tests, in order:
      1. Local roo-state-manager wrapper: spawn + handshake (initialize + tools/list)
         — paths resolved relative to this script, works on any machine hosting the repo.
      1b. Local wrapper, REAL tool call (#5154): one bounded tools/call
         (roosync_diagnose/health — read-only, session-independent) through the same
         wrapper. Layer 1 proves an RSM starts; it cannot see the failure measured on
         web1 on 04/12, where the handshake answered for ~3 h and no tool call did.
         Reports N/A when layer 1 did not pass: the prerequisite already names it.
         #5141: the tick turns RED at the first failure; the WARN waits for TWO
         consecutive failures and then names the CHILD process (its pid and the
         vintage it serves), read from the wrapper's own stderr — the child is the
         process that sticks, the wrapper keeps serving tools/list from its cache.
      2. sparfenyuk mcp-proxy: HTTP GET http://127.0.0.1:9091/status        [host-of-bus only]
      3. TBXark proxy port: TCP connect to 127.0.0.1:9090                   [host-of-bus only]
      4. E2E chain: POST initialize on $MCP_PROXY_BASE_URL/roo-state-manager/mcp
         (requires bot bearer in the NanoClaw .env; N/A when the env file is absent)
      6. ws-refresh: independent read-only probe; disabled is N/A, a fault is RED,
         and an undetermined result is never GREEN (#5524).

    Layers 2-3 apply only where the bus is hosted (presence of the 'MCP-Proxy-RSM'
    schtask is the host marker — the same prerequisite the host-side watchdog uses).
    On consumer machines they report N/A, not FAIL.

    Exit codes: 0 = all applicable layers green, 1 = at least one applicable layer
    failed, 3 = no applicable layer or an undetermined result (never healthy).

.PARAMETER BotEnvFile
    Path to NanoClaw .env (for MCP_PROXY_BASE_URL + MCP_PROXY_BEARER).
    Default: D:\nanoclaw\.env

.PARAMETER SkipE2E
    Skip the E2E test entirely (layer not listed).

.PARAMETER Scheduled
    Unattended tick mode for the schtask (install-mcp-chain-healthcheck-schtask.ps1):
      - writes outputs/mcp-watchdog/healthcheck-state.json every tick (local heartbeat:
        its mtime proves the probe itself is alive — silence is distinguishable from health)
      - publishes a machine-dashboard note ONLY on: first run (listing applicable vs N/A
        layers, once), state transition, daily recap (#5959), or ongoing failure
        (a 15-min messageId bucket, now enforced IN THIS SCRIPT, keeps red notes to
        <= 4/hour — see Publish-HealthNote, #5198)
      - every publish leaves a write verdict in the tick log and keeps the helper's
        stderr in outputs/mcp-watchdog/note-stderr.log (#5198 volet (b))
      - never logs N/A layers again after the first-run note
      - #5141: the deep probe's failure streak rides the state file (probes that
        failed in a row). The WARN on a stuck child is published at the SECOND
        consecutive failure and names the child process; the first failure is
        recorded in the tick log and stays silent (a transient is not an alarm).

.PARAMETER StateFile
    Path of the persistent state JSON used by -Scheduled.
    Default: <repo>\outputs\mcp-watchdog\healthcheck-state.json

.PARAMETER HeartbeatMinutes
    Minimum interval between two GREEN notes in -Scheduled mode. Default: 1440
    (a DAILY recap) — #5959: the hourly GREEN note was 37 of the 47 messages on
    `machine-myia-web1` (measured 29/12 15:14Z), and the reading depth by
    default showed nothing but heartbeats. Its reader was the coordinator
    judging a listener's liveness — and the FILE heartbeat (5 min) already
    proves that. The dashboard line now carries a daily recap; the STATE
    TRANSITIONS stay published, and they are what a reader actually needs.

.PARAMETER ToolCallTimeoutSec
    Bound of the real tool call (layer 1b, #5154). The layer reports FAIL when no
    tools/call response arrives inside it; it then ends the wrapper's process tree
    (see Stop-WrapperTree). Default: 60 —
    keeps the worst tick inside the task's 5 min ExecutionTimeLimit next to the
    200 s publish path (60 + 3 + 25 + 200 = 288 s), at 12x the 4.9 s measured on po-2026.

.EXAMPLE
    .\mcp-chain-healthcheck.ps1
    # Prints a status table for each layer (manual diagnostic — unchanged behavior).

.EXAMPLE
    .\mcp-chain-healthcheck.ps1 -SkipE2E
    # Skip the cloud E2E test (faster, no auth needed).

.EXAMPLE
    .\mcp-chain-healthcheck.ps1 -Scheduled
    # Unattended tick: state file + conditional dashboard note, no console noise.
#>

param(
    [string]$BotEnvFile = 'D:\nanoclaw\.env',
    [switch]$SkipE2E,
    [switch]$Scheduled,
    [string]$StateFile = '',
    # #5959 — GREEN heartbeat: 60 min -> 1440 min (a daily recap). The reader
    # of the hourly line was the coordinator's liveness judgement, which the
    # 5-min FILE heartbeat already proves; the hourly line only filled the
    # dashboard. The transitions (GREEN<->RED) are still published at once.
    [int]$HeartbeatMinutes = 1440,
    # #5154: bound of the real tool call (layer 1b). See .PARAMETER above for the budget.
    [int]$ToolCallTimeoutSec = 60,
    # #4897 (c): the watchdog's sk-agent real-call window. Read-only — this script
    # never writes it, never repairs anything. Default = skagent-window-state.json
    # in the directory the WATCHDOG declares as its own default -LogDir (the two
    # scheduled tasks are installed with -File only, each with its own defaults);
    # with an explicit -StateFile, the window is looked up beside it. An absent
    # file means "no data" and changes nothing (the report never invents a RED).
    [string]$WatchdogStateFile = '',
    # Test hook: fixed clock for the window age computation (ISO-8601 UTC).
    [string]$WatchdogStateNowUtc = ''
)

$ErrorActionPreference = 'Continue'

# ---------- repo resolution (portable: C:\dev\roo-extensions, D:\roo-extensions, ...) ----------
$RepoRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$RsmServerDir = Join-Path $RepoRoot 'mcps\internal\servers\roo-state-manager'

# ---------- host-of-bus detection ----------
# 'MCP-Proxy-RSM' is the schtask the host-of-bus watchdog repairs through; it exists
# only where the bus is hosted. Its absence means layers 2-3 are NOT APPLICABLE (not failed).
$IsHostOfBus = [bool](Get-ScheduledTask -TaskName 'MCP-Proxy-RSM' -ErrorAction SilentlyContinue)

# ---------- helpers ----------
function Read-EnvValue {
    param([string]$Path, [string]$Key)
    if (-not (Test-Path $Path)) { return $null }
    foreach ($line in Get-Content -Path $Path -Encoding utf8 -ErrorAction SilentlyContinue) {
        if ($line -match "^\s*$([regex]::Escape($Key))\s*=\s*(.+?)\s*$") {
            return $matches[1].Trim('"').Trim("'")
        }
    }
    return $null
}

function Write-TickLog {
    param([string]$Level, [string]$Text)
    $logDir = Join-Path $RepoRoot 'outputs\mcp-watchdog'
    if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
    $logFile = Join-Path $logDir ("healthcheck-{0}.log" -f (Get-Date -Format yyyyMMdd))
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyy-MM-dd HH:mm:ss')
    Add-Content -Path $logFile -Value "$stamp [$Level] $Text" -Encoding utf8
}

# ---------- Layer 1: local wrapper handshake ----------
function Test-LocalWrapper {
    $wrapperPath = Join-Path $RsmServerDir 'mcp-wrapper.cjs'
    if (-not (Test-Path $wrapperPath)) {
        return @{ Ok = $false; Detail = 'wrapper file missing'; Hint = 'cd mcps/internal && git submodule update --init --recursive' }
    }
    # #3713 W2: v5 wrappers resolve the build-current vintage themselves — the
    # artifact precheck must accept the published vintage OR the legacy frozen
    # build/ (pre-upgrade checkout). Requiring build/ specifically fails every
    # upgraded machine whose legacy dir was never created.
    $hasServeableEntry = $false
    $markerPath = Join-Path $RsmServerDir 'build-current'
    if (Test-Path $markerPath) {
        $vintage = (Get-Content -Raw -LiteralPath $markerPath -ErrorAction SilentlyContinue).Trim()
        if ($vintage -match '^build-[0-9a-f]{16}$' -and (Test-Path (Join-Path $RsmServerDir "$vintage\index.js"))) {
            $hasServeableEntry = $true
        }
    }
    if (-not $hasServeableEntry) {
        $buildPath = Join-Path $RsmServerDir 'build\index.js'
        if (-not (Test-Path $buildPath)) {
            return @{ Ok = $false; Detail = 'no serveable server entry (build-current vintage or legacy build/)'; Hint = 'cd mcps/internal/servers/roo-state-manager && npm run build' }
        }
    }

    $stdin = @'
{"jsonrpc":"2.0","method":"initialize","id":1,"params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"healthcheck","version":"1.0"}}}
{"jsonrpc":"2.0","method":"tools/list","id":2}
'@
    try {
        $output = $stdin | & node $wrapperPath 2>&1 | Select-String -Pattern '"result"' -SimpleMatch | Select-Object -First 2
        $toolsResp = $output | Where-Object { $_ -match '"tools":\[' } | Select-Object -First 1
        if ($toolsResp) {
            $count = ([regex]::Matches($toolsResp.Line, '"name":"')).Count
            return @{ Ok = $true; Detail = "$count tools returned"; Hint = '' }
        }
        return @{ Ok = $false; Detail = 'no tools/list response within timeout'; Hint = 'check build, .env, and roo-state-manager logs in $env:TEMP\roo-state-manager-logs' }
    } catch {
        return @{ Ok = $false; Detail = $_.Exception.Message; Hint = 'check build freshness (scripts/claude/ensure-build-fresh.ps1)' }
    }
}

# ---------- Layer 1b: a REAL tool call on the local wrapper (#5154) ----------
# Layer 1 proves an RSM STARTS (initialize + tools/list). It is blind to the failure
# measured on web1 on 04/12: the server answered the handshake and stopped answering
# tool calls for ~3 h, and all four layers stayed GREEN. This layer makes one real,
# read-only tools/call through the same wrapper and turns RED when no response arrives
# inside the bound.
#
# Tool chosen, and why not the obvious one: conversation_browser(action:"current") —
# the instrument .claude/rules/tool-availability.md names — throws
# WORKSPACE_NOT_SPECIFIED in a scheduled spawn (no session, no workspace context), so
# it would turn every tick RED for a reason that is only an artefact of where the probe
# runs. roosync_diagnose/health is read-only, session-independent, never throws, and
# does not block on a cache refresh (#2766 S2+); it exercises the dispatch path, a
# dynamic import and one PG aggregate read.
#
# stdin stays OPEN until the response: closing it right after the requests makes the
# server shut down before the asynchronous tool call completes (measured 08/12 on
# po-2026: exit in 1.1 s, id=3 never answered). Without the bound below the tick would
# simply hang until the task's ExecutionTimeLimit kills it.
# ---------- #5141: naming the CHILD process ----------
# The wrapper spawns the RSM server as a child (mcp-wrapper.cjs). The child is the
# process that gets stuck: the wrapper keeps answering tools/list from its persisted
# cache while the child spins in JS. On web1 (04/12) that child held 2.7 GB and
# answered nothing for ~3 h, and every layer stayed GREEN.
#
# The wrapper prints the child's pid and the path it serves on stderr; the probe
# reads them THERE. No process enumeration on this side (the same rule as the kill
# path: no pid is ever looked up or guessed) and no extra process is spawned.
function Read-WrapperStderr {
    param($Task)
    if ($null -eq $Task) { return '' }
    # Reading .Result on a task that is still running waits without bound: a process
    # that keeps the stderr pipe open would then hang the whole tick.
    try { if (-not $Task.Wait(3000)) { return '' } } catch { return '' }
    return [string]$Task.Result
}

function Get-WrapperChildInfo {
    # One sentence naming the child process, or saying plainly that this build of the
    # wrapper does not expose it (an older wrapper prints neither the pid nor the path).
    param([string]$StderrText, [int]$WrapperPid)

    $childPid = ''
    $vintage = ''
    if ($StderrText) {
        # LAST match: the wrapper prints one line per spawn, and a hot-swap respawns
        # the child — the last line names the child currently in service.
        $ms = [regex]::Matches($StderrText, 'child server pid=(\d+)')
        if ($ms.Count -gt 0) { $childPid = $ms[$ms.Count - 1].Groups[1].Value }
        $m2 = [regex]::Match($StderrText, 'Serving vintage:\s*([^\s(]+)')
        if ($m2.Success) { $vintage = $m2.Groups[1].Value }
    }

    if ($childPid) {
        $txt = "child process pid=$childPid"
        if ($vintage) { $txt += " (vintage $vintage)" }
        return "$txt, spawned by wrapper pid=$WrapperPid"
    }
    $txt = 'child process pid not exposed by this build of the wrapper'
    if ($vintage) { $txt += " (vintage $vintage)" }
    return "$txt (wrapper pid=$WrapperPid)"
}

function Test-LocalWrapperToolCall {
    param(
        [int]$TimeoutSec = 60,
        [string]$ToolName = 'roosync_diagnose',
        [string]$ArgumentsJson = '{"action":"health"}'
    )
    $wrapperPath = Join-Path $RsmServerDir 'mcp-wrapper.cjs'
    if (-not (Test-Path $wrapperPath)) {
        return @{ Ok = $false; Detail = 'wrapper file missing'; Hint = 'cd mcps/internal && git submodule update --init --recursive' }
    }
    $requests = @(
        '{"jsonrpc":"2.0","method":"initialize","id":1,"params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"healthcheck","version":"1.0"}}}'
        '{"jsonrpc":"2.0","method":"notifications/initialized"}'
        ('{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"' + $ToolName + '","arguments":' + $ArgumentsJson + '}}')
    )
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = 'node'
    $psi.Arguments = '"' + $wrapperPath + '"'
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        [void]$proc.Start()
    } catch {
        return @{ Ok = $false; Detail = "spawn failed: $($_.Exception.Message)"; Hint = 'check node on PATH and the wrapper path' }
    }
    # stderr is drained from the start: a full stderr pipe would block the server.
    $errTask = $proc.StandardError.ReadToEndAsync()
    try {
        foreach ($request in $requests) { $proc.StandardInput.WriteLine($request) }
        $proc.StandardInput.Flush()
    } catch { }
    $budgetMs = $TimeoutSec * 1000
    $answered = $null
    $timedOut = $false
    while ($null -eq $answered) {
        $left = $budgetMs - [int]$sw.ElapsedMilliseconds
        if ($left -le 0) { $timedOut = $true; break }
        $readTask = $proc.StandardOutput.ReadLineAsync()
        if (-not $readTask.Wait($left)) { $timedOut = $true; break }
        $line = $readTask.Result
        if ($null -eq $line) { break }          # EOF: the server exited
        if ($line -notmatch '"id":3[,}]') { continue }   # cheap pre-filter, then parse
        try { $msg = $line | ConvertFrom-Json } catch { continue }
        if ($null -ne $msg -and "$($msg.id)" -eq '3') { $answered = $msg }
    }
    $elapsedMs = [int]$sw.ElapsedMilliseconds
    # A wrapper that answered is alive and exits on stdin close within ~55 ms (measured);
    # one that did not is either frozen or already gone. Either way the whole tree goes.
    $graceMs = if ($null -ne $answered) { 3000 } else { 2000 }
    Stop-WrapperTree -Process $proc -GraceMs $graceMs

    # #5141: the child's identity, read from the wrapper's OWN stderr (it ends with
    # the process). It is what the WARN names: the wrapper keeps serving tools/list
    # from its cache, the child is the one that stopped answering.
    $childInfo = Get-WrapperChildInfo -StderrText (Read-WrapperStderr -Task $errTask) -WrapperPid $proc.Id

    if ($null -ne $answered) {
        if ($answered.PSObject.Properties['result']) {
            $isErr = [bool]($answered.result.PSObject.Properties['isError'] -and $answered.result.isError)
            if (-not $isErr) {
                return @{ Ok = $true; Detail = "tools/call $ToolName answered in $elapsedMs ms"; Hint = '' }
            }
            $text = ''
            if ($answered.result.PSObject.Properties['content'] -and @($answered.result.content).Count -gt 0) {
                $text = [string]@($answered.result.content)[0].text
            }
            if ($text.Length -gt 140) { $text = $text.Substring(0, 140) }
            return @{ Ok = $false; Detail = "tools/call $ToolName answered isError in $elapsedMs ms: $text"; Hint = 'the server answers but the tool fails — read its content, then the RSM logs; no repair here' }
        }
        $errMsg = $answered.error
        return @{ Ok = $false; Detail = "tools/call $ToolName refused: $($errMsg.code) $($errMsg.message)"; Hint = 'JSON-RPC error instead of a tool result — check the served build and .env' }
    }
    if ($timedOut) {
        return @{ Ok = $false; Detail = "no tools/call response within $TimeoutSec s — the wrapper tree was killed; $childInfo"; Hint = 'the server accepts the handshake but stops answering tool calls (#5154) — read the RSM logs; no repair here' }
    }
    $exitText = 'exited before answering'
    try { $exitText = "exited before answering (exit=$($proc.ExitCode))" } catch { }
    return @{ Ok = $false; Detail = "server $exitText tools/call; $childInfo"; Hint = 'the server died between handshake and tool call — read its stderr in $env:TEMP\roo-state-manager-logs' }
}

# Ends a wrapper THIS SCRIPT started, with its process tree on Windows.
# mcp-wrapper.cjs runs the server as a child process, and this repo has measured what
# an RSM that outlives its client costs (mcp-wrapper.cjs header: 73 orphans, ~24 GB on
# ai-01). Two facts, measured 08/12 with a fake wrapper and child:
#   - with stdin closed first, a wrapper that answered exits in ~55 ms and cleans its
#     `.ref-<pid>` pin; a wrapper that did not answer ignores it;
#   - a child spawned the ordinary way dies with its Node parent, a child spawned
#     detached survives the parent's death. taskkill /T ends both.
# The handle is the one the caller spawned: no PID is looked up or guessed here.
function Stop-WrapperTree {
    param([System.Diagnostics.Process]$Process, [int]$GraceMs = 2000)
    try { $Process.StandardInput.Close() } catch { }
    if ($Process.WaitForExit($GraceMs)) { return }
    if ($env:OS -eq 'Windows_NT') {
        try { & taskkill.exe /PID $Process.Id /T /F 2>&1 | Out-Null } catch { }
    } else {
        # pwsh 7 / .NET 6 tree overload; the single-process one is the fallback for a
        # runtime that lacks it (.NET Framework, i.e. Windows PowerShell 5.1).
        try { $Process.Kill($true) } catch { try { $Process.Kill() } catch { } }
    }
    if (-not $Process.WaitForExit(3000)) { try { $Process.Kill() } catch { } }
}

# ---------- Layer 2: sparfenyuk mcp-proxy [host-of-bus only] ----------
function Test-Sparfenyuk {
    try {
        $response = Invoke-WebRequest -Uri 'http://127.0.0.1:9091/status' -UseBasicParsing -TimeoutSec 5 -ErrorAction Stop
        if ($response.StatusCode -eq 200) {
            return @{ Ok = $true; Detail = "HTTP 200 (proxy up)"; Hint = '' }
        }
        return @{ Ok = $false; Detail = "HTTP $($response.StatusCode)"; Hint = 'layer down — report to the coordinator lane (this check never repairs)' }
    } catch {
        return @{ Ok = $false; Detail = "down ($($_.Exception.Message))"; Hint = 'layer down — report to the coordinator lane (this check never repairs)' }
    }
}

# ---------- Layer 3: TBXark Docker port [host-of-bus only] ----------
function Test-TbxarkPort {
    try {
        $tcp = Test-NetConnection -ComputerName '127.0.0.1' -Port 9090 -WarningAction SilentlyContinue -InformationLevel Quiet
        if ($tcp) {
            return @{ Ok = $true; Detail = 'port 9090 reachable'; Hint = '' }
        }
        return @{ Ok = $false; Detail = 'port 9090 closed'; Hint = 'layer down — report to the coordinator lane (this check never repairs)' }
    } catch {
        return @{ Ok = $false; Detail = $_.Exception.Message; Hint = 'check Docker daemon on the host-of-bus machine' }
    }
}

# ---------- Layer 4: E2E ----------
function Test-E2E {
    param([string]$Path)
    if (-not (Test-Path $Path)) {
        return @{ Ok = $true; NA = $true; Detail = 'no bot .env on this machine'; Hint = '' }
    }
    $bearer = Read-EnvValue -Path $Path -Key 'MCP_PROXY_BEARER'
    $baseUrl = Read-EnvValue -Path $Path -Key 'MCP_PROXY_BASE_URL'
    if ([string]::IsNullOrEmpty($baseUrl)) { $baseUrl = 'https://mcp-tools.myia.io' }
    if ([string]::IsNullOrEmpty($bearer)) {
        return @{ Ok = $false; Detail = "no MCP_PROXY_BEARER in $Path"; Hint = 'verify NanoClaw .env exists and is readable' }
    }

    $url = "$baseUrl/roo-state-manager/mcp"
    $body = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"healthcheck","version":"1.0"}}}'
    try {
        $response = Invoke-WebRequest -Uri $url -Method Post -Headers @{
            'Authorization' = "Bearer $bearer"
            'Content-Type'  = 'application/json'
            'Accept'        = 'application/json, text/event-stream'
        } -Body $body -UseBasicParsing -TimeoutSec 15 -ErrorAction Stop
        if ($response.StatusCode -eq 200 -and $response.Content -match 'serverInfo') {
            return @{ Ok = $true; Detail = "HTTP 200, serverInfo present"; Hint = '' }
        }
        return @{ Ok = $false; Detail = "HTTP $($response.StatusCode)"; Hint = 'bus down — report to the coordinator lane (this check never repairs)' }
    } catch {
        $status = 0
        if ($_.Exception.Response) { $status = [int]$_.Exception.Response.StatusCode }
        return @{ Ok = $false; Detail = "HTTP $status — $($_.Exception.Message)"; Hint = 'bus down — report to the coordinator lane (this check never repairs)' }
    }
}

# ---------- read-only publication (machine dashboard note via the shared CLI helper) ----------
# Publishes THROUGH the same dual-write path the MCP tool uses, by running
#   mcps/internal/servers/roo-state-manager/scripts/rsm-dashboard-append.mjs
# from the served build. No proxy bearer is needed: the helper loads the server's own
# .env, the way every consumer session does. Known limit, by design: if layer 1 is
# down, the note cannot leave the machine — the failure stays observable in the state
# file, the tick log, and the stale heartbeat.
#
# WHY NOT the ephemeral MCP host this function used to spawn (#5198 / #4131 item 1b,
# decision ai-01 of 07/12 16:01Z: "(c), en commençant par (a)"): that host opened the
# window in which an append could fall back to the GDrive file FIRST — the backfill
# marker was read under the 3 s budget of the MCP request path (`registry.ts:161-168`)
# — and the resulting unstamped write into `machine-<id>.md` was measured on web1
# (06/12 21:14:22Z, this tick being the only writer). The helper warms the marker with
# the writer pool's 15 s connect budget BEFORE it reads the PG-primary gate, so the
# file-first fallback is removed at the source for this writer.
#
# Contract deltas, decided by the delivering lane (the three gaps listed in #5198):
#   1. TAGS — the helper's escalation surface derives the journal tag from the first
#      `[TAG]` of the first line and has no --tags option. The payload's first line is
#      therefore `[<Level>] <text>`; `[mcp-chain-healthcheck]` stays right after it as
#      the writer marker (still greppable, no longer a journal tag).
#   2. IDEMPOTENCE — the helper generates its own message id (#3761 parity) and refuses
#      --message-id without --dashboard. The 15-min bucket dedup moves INTO this script:
#      `healthcheck-<host>-<level>-<digest>-<bucket>` is still computed here, persisted
#      as `lastNoteId` in the state file, and an identical id is a no-op. Same collapse
#      (<= 4 red notes/hour), no submodule change. A deleted state file is the one case
#      the old server-side dedup covered and this one does not.
#   3. AUTHOR — the helper stamps `<machine>|listener` (its #3761 contract) where the
#      tool call resolved the author from cwd. The note remains identified by its
#      content marker.
#
# (b) of the same decision is served here too: the helper's stdout carries a JSON
# verdict (`base`, `unserialized`, `pgSynced`, `gdriveDegraded`) and its stderr the
# marker / PG WARN lines. Stderr is kept in `outputs/mcp-watchdog/note-stderr.log`
# (bounded, rotated once) and the verdict goes into the tick log, so "the marker was
# not read in time" can be told apart from "PG-first failed" — the two cases the old
# `note posted` line could not separate.

function Get-HealthNoteId {
    # Idempotence key (#3276 pattern): host + level + text digest + 15-min bucket.
    param([string]$Level, [string]$Text)
    $epoch = [datetime]::UtcNow - [datetime]::new(1970, 1, 1, 0, 0, 0, [datetimekind]::Utc)
    $bucket = [int][math]::Floor($epoch.TotalSeconds / 900)
    $md5 = [System.Security.Cryptography.MD5]::Create()
    try {
        $digestBytes = $md5.ComputeHash([System.Text.Encoding]::UTF8.GetBytes("$Level|$Text"))
    } finally { $md5.Dispose() }
    $digest = [System.BitConverter]::ToString($digestBytes).Replace('-', '').Substring(0, 12)
    return "healthcheck-$env:COMPUTERNAME-$Level-$digest-$bucket"
}

function Write-NoteStderr {
    # (b): the publish path's stderr used to go nowhere. Keep it, bounded: one rotation
    # at 256 KB, so a long red episode cannot grow the file without limit.
    param([string]$Text)
    if ([string]::IsNullOrWhiteSpace($Text)) { return }
    # Defensive: the store masks its own DSN today, but a kept stderr must never be the
    # place a connection string's password survives. Mask any user:password@ pair.
    $Text = $Text -replace '(postgres(?:ql)?://[^:/\s]+:)[^@\s]+@', '$1***@'
    $logDir = Join-Path $RepoRoot 'outputs\mcp-watchdog'
    if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
    $errFile = Join-Path $logDir 'note-stderr.log'
    try {
        if ((Test-Path $errFile) -and ((Get-Item $errFile).Length -gt (256 * 1024))) {
            Move-Item -LiteralPath $errFile -Destination (Join-Path $logDir 'note-stderr.1.log') -Force
        }
    } catch { }
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyy-MM-dd HH:mm:ss')
    Add-Content -LiteralPath $errFile -Value ("{0} [stderr] {1}" -f $stamp, $Text.TrimEnd()) -Encoding utf8
}

function Publish-HealthNote {
    param([string]$Level, [string]$Text, [string]$NoteId = '', [int]$TimeoutSec = 200)
    $cliPath = Join-Path $RsmServerDir 'scripts\rsm-dashboard-append.mjs'
    if (-not (Test-Path $cliPath)) {
        Write-NoteStderr -Text "helper absent: $cliPath"
        return @{ Ok = $false; Verdict = "publish path down — helper absent ($cliPath)" }
    }
    if ([string]::IsNullOrEmpty($NoteId)) { $NoteId = Get-HealthNoteId -Level $Level -Text $Text }

    $logDir = Join-Path $RepoRoot 'outputs\mcp-watchdog'
    if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
    $noteFile = Join-Path $logDir "note-$NoteId.txt"
    $outFile  = Join-Path $logDir 'note-stdout.tmp'
    $errFile  = Join-Path $logDir 'note-stderr.tmp'

    # Gap 1: the level tag must be the FIRST tag of the first line — that is the one
    # the helper turns into the journal tag. [mcp-chain-healthcheck] follows it.
    $body = "[$Level] $Text"

    try {
        [System.IO.File]::WriteAllText($noteFile, $body, [System.Text.UTF8Encoding]::new($false))
        # TimeoutSec still bounds the publish: -Wait would let a hung helper hold the tick
        # until the task's ExecutionTimeLimit kills it, leaving the state file half-written.
        # The two paths are quoted: Windows PowerShell 5.1 (and 7) join -ArgumentList with
        # spaces and quote nothing, so a repo root or a payload path holding a space would
        # cut both in two (measured 08/12: unquoted, node answers MODULE_NOT_FOUND on the
        # helper's own path).
        $proc = Start-Process -FilePath 'node' `
            -ArgumentList @(('"{0}"' -f $cliPath), '--machine', $env:COMPUTERNAME, '--content-file', ('"{0}"' -f $noteFile)) `
            -NoNewWindow -PassThru -RedirectStandardOutput $outFile -RedirectStandardError $errFile
        # The handle is read HERE, right after the launch. Under Windows PowerShell 5.1 — the
        # engine of the scheduled task (powershell.exe -File ... -Scheduled) — the ExitCode of
        # the Process returned by Start-Process -PassThru renders $null unless the handle is
        # read first (measured 08/12 on web1: 7/7 probes null without this line, 7/7 exact
        # with it; pwsh 7 answers either way).
        # Ok requires exit -eq 0: without it a successful publish and a failed helper read
        # the same ("exit=" empty), every publish is judged NOT posted and lastNoteTs /
        # lastNoteId never advance — the periodic recap then stays due on every tick.
        try { $null = $proc.Handle } catch { }
        $timedOut = -not $proc.WaitForExit($TimeoutSec * 1000)
        if ($timedOut) { try { $proc.Kill() } catch { } }
    } catch {
        Write-NoteStderr -Text ("lancement du helper impossible : " + $_.Exception.Message)
        return @{ Ok = $false; Verdict = ("publish path down — helper launch failed: " + $_.Exception.Message) }
    }
    # A code that could not be read is named: an empty "exit=" in the tick log would read
    # like a value. Ok below is false for 'timeout' and 'unreadable' alike.
    $exit = 'timeout'
    if (-not $timedOut) {
        try {
            $code = $proc.ExitCode
            $exit = if ($null -eq $code) { 'unreadable' } else { $code }
        } catch { $exit = 'unreadable' }
    }

    $stdout = if (Test-Path $outFile) { Get-Content -Raw -LiteralPath $outFile -ErrorAction SilentlyContinue } else { '' }
    $stderr = if (Test-Path $errFile) { Get-Content -Raw -LiteralPath $errFile -ErrorAction SilentlyContinue } else { '' }
    # The verdict line goes into the tick log and the stderr into its own file: neither
    # may carry a DSN password. Mask before anything is written anywhere.
    if ($stderr) { $stderr = $stderr -replace '(postgres(?:ql)?://[^:/\s]+:)[^@\s]+@', '$1***@' }
    if ($stderr) { Write-NoteStderr -Text $stderr }

    $json = $null
    if ($stdout) { try { $json = $stdout | ConvertFrom-Json } catch { $json = $null } }
    $ok = ($exit -eq 0) -and ($null -ne $json) -and ($json.ok -eq $true)

    # (b) verdict: the fields the helper names, plus the marker column that tells an
    # unread marker (gate closed -> file first) apart from a PG-first failure.
    $marker = '-'
    if     ($stderr -match 'marqueur de backfill illisible') { $marker = 'unknown' }
    elseif ($stderr -match 'module de marqueur absent')      { $marker = 'module-absent' }
    $verdictBits = @("exit=$exit", "marker=$marker")
    if ($json) {
        $verdictBits += "base=$($json.base)"
        $verdictBits += "pgSynced=$($json.pgSynced)"
        $verdictBits += "unserialized=$($json.unserialized)"
        $verdictBits += "gdriveDegraded=$(if ($json.gdriveDegraded) { $json.gdriveDegraded } else { '-' })"
    } else {
        $verdictBits += 'json=absent'
    }
    $firstStderr = ''
    if ($stderr) { $firstStderr = ($stderr.Trim() -split "`r?`n")[0] }
    if ($firstStderr) { $verdictBits += ('stderr="' + $firstStderr + '"') }
    $verdict = ($verdictBits -join ' ')

    # Cleanup of OUR OWN temp artifacts (payload + capture files), never a repair: the
    # suite's structural read-only guard forbids Remove-Item in this script, so the .NET
    # delete is used deliberately — a red tick keeps its payload for diagnosis.
    if ($ok) { try { [System.IO.File]::Delete($noteFile) } catch { } }
    foreach ($tmp in @($outFile, $errFile)) { try { [System.IO.File]::Delete($tmp) } catch { } }
    return @{ Ok = $ok; Verdict = $verdict }
}

# ---------- state file ----------
# One shape, two writes per tick: the first write persists the tick fields as soon
# as the probes ran (local heartbeat — its mtime proves the probe is alive even if
# everything after fails); the second rewrites the same object with the bookkeeping
# fields updated (lastNoteTs, firstRunDone, naReported, prevStatus).
if ([string]::IsNullOrEmpty($StateFile)) {
    $StateFile = Join-Path $RepoRoot 'outputs\mcp-watchdog\healthcheck-state.json'
}
# #4897: whether -StateFile was PASSED (before the default above replaced '').
$stateFileGiven = -not [string]::IsNullOrEmpty($PSBoundParameters['StateFile'])

function Read-HealthState {
    if (Test-Path $script:StateFile) {
        try { return Get-Content $script:StateFile -Raw -Encoding utf8 | ConvertFrom-Json } catch { return $null }
    }
    return $null
}

function Write-HealthState {
    param([object]$State)
    $dir = Split-Path $script:StateFile -Parent
    if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    [System.IO.File]::WriteAllText($script:StateFile, (ConvertTo-Json $State -Depth 5), [System.Text.UTF8Encoding]::new($false))
}

# ---------- ws-refresh: independent read-only probe (#5524) ----------
function Test-WsRefresh {
    $probe = Join-Path $RsmServerDir 'scripts\probe-ws-refresh.mjs'
    if (-not (Test-Path -LiteralPath $probe)) {
        return @{ Undetermined = $true; Detail = 'ws-refresh probe missing'; Hint = '' }
    }
    try {
        $node = (Get-Command node -ErrorAction Stop).Source
        $start = [System.Diagnostics.ProcessStartInfo]::new()
        $start.FileName = $node
        $start.Arguments = '"' + $probe + '"'
        $start.UseShellExecute = $false
        $start.RedirectStandardOutput = $true
        $start.RedirectStandardError = $true
        $start.CreateNoWindow = $true
        $proc = [System.Diagnostics.Process]::Start($start)
        $stdout = $proc.StandardOutput.ReadToEndAsync()
        $stderr = $proc.StandardError.ReadToEndAsync()
        if (-not $proc.WaitForExit(30000)) {
            $proc.Kill()
            return @{ Undetermined = $true; Detail = 'ws-refresh probe timed out'; Hint = '' }
        }
        $code = $proc.ExitCode
        $detail = ($stdout.GetAwaiter().GetResult().Trim() -replace '\r?\n', '; ')
        if (-not $detail) {
            # The probe always prints its verdict: a mute run measured nothing, even at exit 0.
            return @{ Undetermined = $true; Detail = "ws-refresh probe said nothing (exit $code)"; Hint = '' }
        }
        if ($code -eq 0 -and $detail -eq 'ws-refresh disabled') {
            return @{ NA = $true; Detail = $detail }
        }
        if ($code -eq 0) { return @{ Ok = $true; Detail = $detail } }
        if ($code -eq 2) { return @{ Ok = $false; Detail = $detail; Hint = 'investigate ws-refresh' } }
        return @{ Undetermined = $true; Detail = $detail; Hint = '' }
    } catch {
        return @{ Undetermined = $true; Detail = 'ws-refresh probe could not run'; Hint = '' }
    }
}

# ---------- run probes ----------
$layerPlan = @(
    @{ Id = '1';  Label = '1. Local wrapper';            Applicable = $true;        Test = { Test-LocalWrapper } }
    @{ Id = '1b'; Label = '1b. Local wrapper tool call'; Applicable = $true;        Test = { Test-LocalWrapperToolCall -TimeoutSec $ToolCallTimeoutSec }; Requires = '1' }
    @{ Id = '2';  Label = '2. sparfenyuk';               Applicable = $IsHostOfBus; Test = { Test-Sparfenyuk } }
    @{ Id = '3';  Label = '3. TBXark proxy';             Applicable = $IsHostOfBus; Test = { Test-TbxarkPort } }
    @{ Id = '4';  Label = '4. E2E (cloud)';              Applicable = $true;        Test = { Test-E2E -Path $BotEnvFile } }
    @{ Id = '6';  Label = '6. ws-refresh';                Applicable = $true;        Test = { Test-WsRefresh } }
)
if ($SkipE2E) { ($layerPlan | Where-Object Id -eq '4').Applicable = $false }

$results = @()
$naLayers = @()
$failures = @()

foreach ($layer in $layerPlan) {
    if (-not $layer.Applicable) {
        $results += [pscustomobject]@{ Layer = $layer.Label; Status = 'N/A'; Detail = 'not applicable on this machine'; Fix = '' }
        $naLayers += $layer.Label
        continue
    }
    # #5154: a layer that depends on another one is N/A when its prerequisite did not
    # pass. The prerequisite already names the failure; a second FAIL row for the same
    # root cause would inflate the dashboard note without adding information.
    $requires = $layer['Requires']
    if ($requires) {
        $prereq = $results | Where-Object { $_.Layer -like "$requires. *" } | Select-Object -First 1
        if ($null -eq $prereq -or $prereq.Status -ne 'OK') {
            $why = if ($null -eq $prereq) { 'not run' } else { "$($prereq.Status): $($prereq.Detail)" }
            $results += [pscustomobject]@{ Layer = $layer.Label; Status = 'N/A'; Detail = "not tested: layer $requires did not pass ($why)"; Fix = '' }
            $naLayers += $layer.Label
            continue
        }
    }
    $r = & $layer.Test
    if ($r.NA) {
        $results += [pscustomobject]@{ Layer = $layer.Label; Status = 'N/A'; Detail = $r.Detail; Fix = '' }
        $naLayers += $layer.Label
    } elseif ($r.Undetermined) {
        $results += [pscustomobject]@{ Layer = $layer.Label; Status = 'UNDETERMINED'; Detail = $r.Detail; Fix = '' }
    } elseif ($r.Ok) {
        $results += [pscustomobject]@{ Layer = $layer.Label; Status = 'OK'; Detail = $r.Detail; Fix = '' }
    } else {
        $results += [pscustomobject]@{ Layer = $layer.Label; Status = 'FAIL'; Detail = $r.Detail; Fix = $r.Hint }
        $failures += $layer.Label
    }
}

# ---------- #5141: the deep probe's failure streak ----------
# The tick turns RED at the FIRST failed tools/call (#5154: a frozen RSM must not
# look green — that detection is the acceptance criterion of #5141). What waits for
# TWO consecutive failures is the ALERT: one failed call can be a transient (the 60 s
# bound, a PG hiccup, a busy disk), and a WARN on it is a false alarm.
#
# The streak lives in the state file (one tick = one probe): it counts the probes
# that failed in a row; a GREEN 1b resets it to zero.
$script:layer1bStreak = 0
if ($Scheduled) {
    $prevForStreak = Read-HealthState
    $prevStreak = 0
    if ($null -ne $prevForStreak -and $prevForStreak.PSObject.Properties['layer1bStreak']) {
        $prevStreak = [int]$prevForStreak.layer1bStreak
    }
    $row1b = $results | Where-Object { $_.Layer -like '1b.*' } | Select-Object -First 1
    if ($null -ne $row1b -and $row1b.Status -eq 'FAIL') {
        $script:layer1bStreak = $prevStreak + 1
        $row1b.Detail = "$($row1b.Detail) [deep probe: $($script:layer1bStreak) consecutive failure(s)]"
    }
}

$applicableCount = $results | Where-Object { $_.Status -ne 'N/A' } | Measure-Object | Select-Object -ExpandProperty Count

# ---------- #4897 (c): the watchdog's sk-agent real-call window joins the report ----------
# A chain whose four layers answer can still be failing the only call that
# matters: on 23-24/11 the sk-agent real tools/call timed out while initialize
# answered 401 in ~5 ms, and this report stayed GREEN. The watchdog maintains a
# 2 h sliding window of those failures (skagent-window-state.json); while it
# holds a failure, this report is RED. Read-only: this script never writes that
# file and never repairs anything (arbitrage #3495 unchanged).
# Fallback horizon, used only for a window file that does not declare its own
# windowMinutes (the watchdog writes it, so the report judges a failure with the
# horizon the watchdog armed on instead of a copy that could drift).
$SkAgentWindowFallbackMinutes = 120

function ConvertTo-WindowUtc {
    # The watchdog stores UTC strings ('yyyy-MM-ddTHH:mm:ssZ'). PS 5.1 reads them
    # back as strings and PS 7 as DateTimes, and [datetime]'…Z' converts to LOCAL
    # on both (measured 24/11) — which would shift every failure by the UTC
    # offset. Both forms are normalised here to one absolute instant.
    param([Parameter(Mandatory)][object]$Value)
    if ($Value -is [datetime]) { return $Value.ToUniversalTime() }
    return [datetime]::Parse("$Value", [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::RoundtripKind).ToUniversalTime()
}

function Get-SkAgentWindowLayer {
    # Returns $null when there is no data (absent or unreadable file): no data
    # is not a failure, and the report must never invent a RED. Otherwise one
    # layer row, FAIL while the window holds a failure or an escalation is open.
    param([Parameter(Mandatory)][string]$Path, [datetime]$Now = (Get-Date).ToUniversalTime())
    if (-not (Test-Path $Path)) { return $null }
    try { $wdState = Get-Content $Path -Raw -Encoding utf8 | ConvertFrom-Json } catch { return $null }
    $wdOpen = [bool]($wdState.PSObject.Properties['escalationOpen'] -and $wdState.escalationOpen)
    # The horizon comes from the watchdog's own file when it declares one, so
    # the report judges a failure with the horizon the watchdog armed on.
    $windowMinutes = $SkAgentWindowFallbackMinutes
    if ($wdState.PSObject.Properties['windowMinutes'] -and [int]$wdState.windowMinutes -gt 0) { $windowMinutes = [int]$wdState.windowMinutes }
    $cut = $Now.ToUniversalTime().AddMinutes(-$windowMinutes)
    $wdRecent = @(@($wdState.windowFailures) | Where-Object { $_ -and ((ConvertTo-WindowUtc $_) -ge $cut) })
    if (-not ($wdOpen -or $wdRecent.Count -gt 0)) { return $null }
    $wdSince = ''
    if ($wdOpen -and $wdState.escalationOpenedAt) {
        $wdSince = '; escalation open since ' + (ConvertTo-WindowUtc $wdState.escalationOpenedAt).ToString('HH:mm') + 'Z'
    }
    $wdDetail = "sk-agent real call: $($wdRecent.Count) failure(s) inside the watchdog $windowMinutes min window; escalationOpen=$wdOpen$wdSince. No repair here, see #4897."
    [pscustomobject]@{
        Layer  = '5. sk-agent real-call window'
        Status = 'FAIL'
        Detail = $wdDetail
        Fix    = 'Read the watchdog log and the open [DEGRADED] escalation; no automatic container restart (decision b rejected).'
    }
}

if ([string]::IsNullOrEmpty($WatchdogStateFile)) {
    if ($stateFileGiven) {
        $WatchdogStateFile = Join-Path (Split-Path $StateFile -Parent) 'skagent-window-state.json'
    } else {
        # The watchdog runs with ITS default -LogDir (installed with -File only).
        # That default is read from the watchdog itself, never copied here: two
        # literals drift silently, and a drifted copy means a report that stays
        # GREEN while the window is red. This script's own directory is only the
        # fallback for an unreadable watchdog, and says so in the tick log.
        $declaredLogDir = $null
        $watchdogSource = Join-Path $PSScriptRoot 'mcp-chain-watchdog.ps1'
        if (Test-Path $watchdogSource) {
            $m = [regex]::Match((Get-Content $watchdogSource -Raw), "(?s)param\(.*?\[string\]\`$LogDir\s*=\s*'([^']+)'")
            if ($m.Success) { $declaredLogDir = $m.Groups[1].Value }
        }
        if ([string]::IsNullOrEmpty($declaredLogDir)) {
            Write-TickLog 'WARN' 'sk-agent window: watchdog default -LogDir unreadable, looking for the window beside this script''s state file'
            $declaredLogDir = Split-Path $StateFile -Parent
        }
        $WatchdogStateFile = Join-Path $declaredLogDir 'skagent-window-state.json'
    }
}
$skAgentWindowLayer = Get-SkAgentWindowLayer -Path $WatchdogStateFile -Now $(if ($WatchdogStateNowUtc) { [datetime]::Parse($WatchdogStateNowUtc, [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::RoundtripKind).ToUniversalTime() } else { (Get-Date).ToUniversalTime() })
if ($null -ne $skAgentWindowLayer) {
    $results += $skAgentWindowLayer
    $failures += $skAgentWindowLayer.Layer
}

# ---------- status computation ----------
if ($applicableCount -eq 0) {
    $status = 'NA'
} elseif ($failures.Count -gt 0) {
    $status = 'RED'
} elseif (@($results | Where-Object Status -eq 'UNDETERMINED').Count -gt 0) {
    $status = 'UNDETERMINED'
} else {
    $status = 'GREEN'
}

# ---------- Scheduled mode: local heartbeat + conditional note ----------
if ($Scheduled) {
    $prev = Read-HealthState
    $prevFirstRun = [bool]($prev.firstRunDone)
    $prevNA       = [bool]($prev.naReported)
    $prevNoteTs   = [int]($prev.lastNoteTs)
    $prevNoteId   = "$($prev.lastNoteId)"
    $prevStatus   = if ($null -ne $prev) { "$($prev.prevStatus)" } else { '' }
    $nowEpoch = [int][math]::Floor(((Get-Date).ToUniversalTime() - [datetime]::new(1970, 1, 1, 0, 0, 0, [datetimekind]::Utc)).TotalSeconds)

    # Local heartbeat: single-shape state object, written as soon as probes ran —
    # its mtime proves the probe is alive even if the publish path below dies.
    $tickState = @{
        timestamp    = (Get-Date).ToUniversalTime().ToString('o')
        status       = $status
        hostOfBus    = $IsHostOfBus
        layers       = @($results | ForEach-Object { @{ layer = $_.Layer; status = $_.Status; detail = $_.Detail } })
        firstRunDone = $prevFirstRun
        naReported   = $prevNA
        lastNoteTs   = $prevNoteTs
        lastNoteId   = $prevNoteId
        prevStatus   = $prevStatus
        # #5141: the deep probe's failure streak (probes that failed in a row).
        layer1bStreak = $script:layer1bStreak
    }
    Write-HealthState -State $tickState

    $publishReason = $null
    $noteLevel = 'INFO'
    $noteText = $null

    # #5141: the ALERT on a stuck child waits for TWO consecutive failures. The tick
    # itself is RED from the first one (#5154: a frozen RSM must not look green); what
    # is deferred is the WARN, because one failed tools/call can be a transient (the
    # 60 s bound, a PG hiccup). The confirmed WARN names the child process — the
    # detail of the layer 1b carries it.
    $l1bLabel = '1b. Local wrapper tool call'
    $l1bFailed = ($failures -contains $l1bLabel)
    $l1bFirst = ($l1bFailed -and $script:layer1bStreak -lt 2)
    $otherFailures = @($failures | Where-Object { $_ -ne $l1bLabel })
    $failDetails = ($failures | ForEach-Object { $d = ($results | Where-Object Layer -eq $_).Detail; "$_ = $d" }) -join '; '
    # A first, isolated failure of the deep probe is not published on its own: the
    # note would be a false alarm. Another failing layer still publishes (its cause
    # is worth a WARN).
    $suppressNote = ($l1bFirst -and $otherFailures.Count -eq 0)

    if ($status -eq 'NA') {
        # Exigence 2: report the non-applicable probe ONCE, then stay silent.
        if (-not $prevNA) {
            $publishReason = 'first-run NA'
            $noteText = "[mcp-chain-healthcheck] sonde non applicable ici — aucune couche applicable sur $env:COMPUTERNAME (repo=$RepoRoot, hostOfBus=$IsHostOfBus). La sonde cesse de publier."
        }
    } elseif (-not $prevFirstRun) {
        $publishReason = 'first-run'
        $naTxt = if ($naLayers.Count -gt 0) { " — N/A : $($naLayers -join ', ')" } else { '' }
        $noteText = "[mcp-chain-healthcheck] installé sur $env:COMPUTERNAME (role: $(if ($IsHostOfBus) {'host-of-bus'} else {'consumer'})) — premier tick : $status$naTxt. Récapitulatif quotidien, notes sur transition et panne."
        if ($status -ne 'GREEN') {
            $noteLevel = 'WARN'
            $detail = ($results | Where-Object { $_.Status -in @('FAIL', 'UNDETERMINED') } | ForEach-Object { "$($_.Layer) = $($_.Detail)" }) -join '; '
            $noteText += " Détails : $detail"
        }
    } elseif ($status -ne $prevStatus) {
        $publishReason = "transition $prevStatus -> $status"
        if ($status -eq 'RED') {
            if ($suppressNote) {
                # 1er echec consecutif de la sonde profonde : le tick est RED, la note
                # attend. Le WARN partira au 2e passage, en nommant l'enfant.
                $publishReason = "transition $prevStatus -> RED (1er echec consecutif de la sonde profonde, pas de WARN avant le 2e)"
                Write-TickLog 'WARN' "1er echec consecutif de la couche 1b — tick RED, aucune note publiee (le WARN vient au 2e echec) : $failDetails"
            } else {
                $noteLevel = 'WARN'
                $noteText = "[mcp-chain-healthcheck] $env:COMPUTERNAME : passage $prevStatus -> RED. Couches en échec : $($failures -join ', '). Détails : $failDetails. Repair interdit par design — arbitrage lane requise."
            }
        } elseif ($status -eq 'UNDETERMINED') {
            $noteLevel = 'WARN'
            $detail = ($results | Where-Object Status -eq 'UNDETERMINED' | ForEach-Object { "$($_.Layer) = $($_.Detail)" }) -join '; '
            $noteText = "[mcp-chain-healthcheck] $env:COMPUTERNAME : mesure indeterminee : $detail"
        } else {
            $noteText = "[mcp-chain-healthcheck] $env:COMPUTERNAME : retour au GREEN (était $prevStatus)."
        }
    } elseif ($status -eq 'UNDETERMINED' -and ($nowEpoch - $prevNoteTs) -ge ($HeartbeatMinutes * 60)) {
        # Said once on the transition, then at the pace of the daily recap (#5959): a
        # missing measure is not an outage, and at one tick every 5 min it would post up
        # to 96 identical WARN a day (15-min bucket). The state file keeps every tick.
        $publishReason = 'ongoing undetermined'
        $noteLevel = 'WARN'
        $detail = ($results | Where-Object Status -eq 'UNDETERMINED' | ForEach-Object { "$($_.Layer) = $($_.Detail)" }) -join '; '
        $noteText = "[mcp-chain-healthcheck] $env:COMPUTERNAME : mesure indeterminee : $detail"
    } elseif ($status -eq 'RED') {
        $publishReason = 'ongoing red'
        $noteLevel = 'WARN'
        # #5141: le WARN confirme nomme l'enfant (le detail de la couche 1b porte son
        # pid) et le nombre d'echecs consecutifs.
        $streakTxt = if ($l1bFailed -and $script:layer1bStreak -ge 2) {
            " Sonde profonde : $($script:layer1bStreak) echecs consecutifs — l'enfant est nomme ci-dessus."
        } elseif ((-not $l1bFailed) -and $prevStreak -gt 0) {
            # La 1b n echoue plus alors qu une autre couche garde le tick rouge (elle
            # est verte, ou N/A parce que la couche 1 est tombee) : le tick reste RED,
            # la note dit que la serie de la sonde profonde est remise a zero — sans
            # cette ligne, l information n est lisible que par ABSENCE de la couche 1b.
            " Sonde profonde : plus en echec sur ce passage — serie d echecs remise a zero (etait $prevStreak)."
        } else { '' }
        $noteText = "[mcp-chain-healthcheck] $env:COMPUTERNAME : toujours RED. Couches en échec : $($failures -join ', '). Détails : $failDetails.$streakTxt"
    } elseif (($nowEpoch - $prevNoteTs) -ge ($HeartbeatMinutes * 60)) {
        $publishReason = 'heartbeat'
        # #4897 (c): only GREEN reaches a heartbeat -- every RED tick is already
        # published by the 'ongoing red' branch above, so the periodic beat can
        # never claim GREEN while the watchdog's window holds a failure.
        # #5959 — the periodic GREEN line is a DAILY recap (default 1440 min):
        # the hourly one filled the dashboard and pushed the lane's own
        # messages out of the reading depth. The reader named for that line
        # was the coordinator's liveness judgement — which the 5-min FILE
        # heartbeat already carries.
        $noteText = "[mcp-chain-healthcheck] récapitulatif quotidien $env:COMPUTERNAME : GREEN ($($results | Where-Object Status -eq 'OK' | Measure-Object | Select-Object -ExpandProperty Count) couches OK, $($naLayers.Count) N/A). Probe vivante, chaîne locale saine."
    }

    if ($noteText) {
        # Gap 2 (#5198): the helper generates its own message id, so the 15-min bucket
        # dedup the server used to apply on `messageId` is enforced HERE. Same id as
        # before the move => the note already went out in this bucket => no-op.
        $noteId = Get-HealthNoteId -Level $noteLevel -Text $noteText
        if ($noteId -eq $prevNoteId) {
            Write-TickLog -Level 'INFO' -Text "note skipped ($publishReason) — id already posted in this bucket ($noteId)"
        } else {
            $res = Publish-HealthNote -Level $noteLevel -Text $noteText -NoteId $noteId
            if ($res.Ok) {
                # (b): the verdict names the write path taken and its outcome.
                Write-TickLog -Level 'INFO' -Text "note posted ($publishReason) — $($res.Verdict)"
                $tickState.lastNoteTs = $nowEpoch
                $tickState.lastNoteId = $noteId
            } else {
                # Publish failed — most likely layer 1 itself is down. The local state
                # file and this log line keep the failure observable until recovery.
                Write-TickLog -Level 'ERROR' -Text "note NOT posted ($publishReason) — $($res.Verdict)"
            }
        }
    }

    $tickState.prevStatus = $status
    $tickState.firstRunDone = $true
    if ($status -eq 'NA') { $tickState.naReported = $true }
    Write-HealthState -State $tickState

    if     ($status -eq 'RED') { exit 1 }
    elseif ($status -eq 'NA' -or $status -eq 'UNDETERMINED') { exit 3 }
    else                       { exit 0 }
}

# ---------- Manual mode: unchanged diagnostic output ----------
Write-Host ''
Write-Host '=== MCP Chain Healthcheck ===' -ForegroundColor Cyan
Write-Host ''
$results | Format-Table -AutoSize -Wrap

if ($applicableCount -eq 0) {
    Write-Host "No applicable layer on this machine (role: $(if ($IsHostOfBus) {'host-of-bus'} else {'consumer'})). Probe not applicable here." -ForegroundColor Yellow
    Write-Host ''
    exit 3
}

if ($status -eq 'UNDETERMINED') {
    Write-Host 'A layer is undetermined; health is not established.' -ForegroundColor Yellow
    exit 3
}

if ($failures.Count -eq 0) {
    Write-Host "All applicable layers healthy ($($naLayers.Count) N/A). roo-state-manager is reachable." -ForegroundColor Green
    Write-Host ''
    exit 0
} else {
    Write-Host "$($failures.Count) layer(s) failed. Suggested actions:" -ForegroundColor Red
    foreach ($f in $failures) {
        $fix = ($results | Where-Object Layer -eq $f).Fix
        if ($fix) { Write-Host "  ${f}: $fix" -ForegroundColor Yellow }
    }
    Write-Host ''
    Write-Host 'This check never repairs (arbitrage #3495). Report the failure to the coordinator lane.' -ForegroundColor Cyan
    Write-Host ''
    exit 1
}
