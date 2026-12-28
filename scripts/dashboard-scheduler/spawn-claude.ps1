<#
.SYNOPSIS
    Spawn Claude Code (claude -p) with a triggering [WAKE-CLAUDE] message.

.DESCRIPTION
    Invoked by dashboard-listener.ps1 when a [WAKE-CLAUDE] tagged message is
    detected on a workspace dashboard. Runs Claude Code headless with the
    triggering message embedded in the prompt — no re-read of the dashboard
    required (#2004 Phase 2 push pattern, fixes #2004 token waste).

    Defaults to a CAPABLE model (Sonnet on Anthropic-routed machines, GLM on z.ai-routed
    machines); the WAKE caller can downshift to haiku for trivial tasks via `model=haiku`
    on the WAKE line (user mandate 2026-06-11, supersedes #2172 haiku-default — haiku was
    too weak for infra interventions). The listener is responsible for gating — this script
    assumes the spawn is already approved (cooldown OK, path resolved, [WAKE-CLAUDE] found).

    MCP availability: builds a merged config combining top-level mcpServers
    + projects[$WorkspacePath].mcpServers from $McpConfig, so the spawned
    Claude has access to ALL MCPs configured for the target workspace.

.PARAMETER Workspace
    Workspace key to act upon. Required.

.PARAMETER Model
    Claude model to use. Default: $env:WAKE_DEFAULT_MODEL if set, else "sonnet" (capable;
    GLM on z.ai-routed machines). A per-WAKE `model=X` hint flows here from the listener.

.PARAMETER TimeoutMinutes
    Hard kill timeout in minutes (default: 45).

.PARAMETER LockDir
    Directory for per-workspace lock files. Defaults to repo-root/.claude/locks.

.PARAMETER McpConfig
    Path to the MCP config JSON (~/.claude.json). Required so the spawned
    claude -p subprocess can reach roo-state-manager + workspace-specific MCPs
    (#1448: MCP is NOT inherited by subprocess — must be passed explicitly).

.PARAMETER WorkspacePath
    Absolute on-disk path of the target workspace. Used as WorkingDirectory for
    the spawned claude -p process so it loads the correct CLAUDE.md / .claude/rules.
    Resolved by the listener from a per-workspace map.

.PARAMETER MessagePayloadFile
    Path to a UTF-8 JSON file containing the triggering message:
    `{ "timestamp": "...", "author": {"machineId": "...", "workspace": "..."}, "content": "..." }`.
    Written by the listener and cleaned up by this script. Required.

.EXAMPLE
    .\spawn-claude.ps1 -Workspace nanoclaw -WorkspacePath "D:\nanoclaw" -MessagePayloadFile "C:\Temp\wake-claude-payload.json"

.NOTES
    - Lock file prevents concurrent spawns on the same workspace.
    - Exit code is Claude's exit code. claude -p sometimes returns non-zero
      even on success (auto-compact). Caller should not treat non-zero as
      failure without checking for a [REPLY]/[ACK] on the dashboard.
    - Output is truncated symmetrically if >1MB.

    Related: #2004 (push pattern fix), #1430 (budget), #1448 (MCP inheritance), #1423 (auto-compact).
#>

param(
    [Parameter(Mandatory=$true)]
    [string]$Workspace,

    # Woken sessions default to a CAPABLE model: "sonnet" resolves to Claude Sonnet on
    # Anthropic-routed machines and to GLM on z.ai-routed machines (the router maps the
    # alias). Haiku proved too weak for infra interventions (cert rebind, container restart).
    # Per-machine override: $env:WAKE_DEFAULT_MODEL (e.g. a pinned z.ai GLM id). Per-WAKE
    # override: the listener passes -Model from a `model=X` hint on the WAKE line when the
    # caller deems the task trivial (model=haiku). User mandate 2026-06-11, supersedes #2172.
    [string]$Model = $(if ($env:WAKE_DEFAULT_MODEL) { $env:WAKE_DEFAULT_MODEL } else { "sonnet" }),

    [int]$TimeoutMinutes = 45,

    [string]$LockDir = "",

    [string]$McpConfig = "",

    [string]$WorkspacePath = "",

    # #2004 Phase 2: path to a JSON file containing the triggering message
    # ({timestamp, author{machineId,workspace}, content}). The listener writes
    # this file and passes the path so we don't have to hand-craft a long
    # multi-line argument across PowerShell quoting layers.
    [Parameter(Mandatory=$true)]
    [string]$MessagePayloadFile,

    # #4343: a cycle of the lane started after a reboot, not the answer to a wake message.
    # The payload content is the lane prompt; the session cannot arm a cron.
    [switch]$BootCycle,

    # Kill the session as soon as this file exists (boot-cycle stop switch).
    [string]$StopFile = "",

    # Per-worker stop signal when this boot cycle's lane resumes.
    [string]$LaneStopFile = ""
)

$ErrorActionPreference = "Stop"

# #3345 D1: spawn-cwd guard (see path-guards.ps1) — Claude Code's isolation-worktree
# provisioner compares the child cwd against git's toplevel case-sensitively (upstream
# anthropics/claude-code#91618) and refuses its own worktree on a lowercase drive.
. (Join-Path $PSScriptRoot '..\common\path-guards.ps1')

# Compaction: settings.json is authoritative. This script sets NO compaction env var.
#
# It used to force 200000/90 unconditionally here, which silently clamped every
# spawned `claude -p` regardless of the machine's configured window (user decision
# 2026-08-22: that clamp is a bug). Env vars outrank settings.json, so setting them
# here made the configured value unreachable for spawned sessions.
#
# The #502 floor (never a LOW percentage) is enforced where it belongs -- in
# settings.json itself, by deploy-claude-mcp-settings.ps1's `< 90` guard.

$scriptDir = Split-Path $MyInvocation.MyCommand.Path -Parent
$RepoRoot = (Split-Path (Split-Path $scriptDir -Parent) -Parent)

if ([string]::IsNullOrEmpty($LockDir)) {
    $LockDir = Join-Path $RepoRoot ".claude/locks"
}

if (-not (Test-Path $LockDir)) {
    New-Item -ItemType Directory -Path $LockDir -Force | Out-Null
}

if ([string]::IsNullOrEmpty($McpConfig)) {
    $McpConfig = Join-Path $env:USERPROFILE ".claude.json"
}
if (-not (Test-Path $McpConfig)) {
    Write-Host "[$(Get-Date -Format o)] [ERROR] MCP config not found: $McpConfig"
    exit 11
}

$lockFile = Join-Path $LockDir "spawn-$Workspace.lock"

function Write-Log($level, $msg) {
    # Real UTC, same idiom as dashboard-listener.ps1 (#3277 fix 5): this helper writes into the
    # listener log, and a literal "Z" on local time put its lines one hour off their neighbours.
    $ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    Write-Host "[$ts] [$level] $msg"
}

function ConvertFrom-JsonToDictionary {
    <#
    .SYNOPSIS
        Engine-portable JSON -> IDictionary. Works on BOTH Windows PowerShell 5.1 and PowerShell 7+.
    .DESCRIPTION
        MEASURED 2026-09-08 on both engines (ai-01) — the two available mechanisms are
        MUTUALLY EXCLUSIVE, so neither one alone is portable:

          ConvertFrom-Json -AsHashtable : PS 7.6.5 OK (OrderedHashtable)
                                          PS 5.1   FAILS ("parametre ... AsHashtable" introuvable)
          JavaScriptSerializer          : PS 5.1   OK (Dictionary[string,object])
                                          PS 7.6.5 FAILS ("Could not load type
                                          'System.Web.UI.WebResourceAttribute'" — System.Web.Extensions
                                          is .NET Framework only, absent from .NET Core)

        Picking either one hard-codes a dependency on one engine and silently degrades on the
        other, which is exactly the bug this helper exists to end (#2368).

        CALLER CONTRACT: the two shapes are different .NET types. Test membership with
        `-is [System.Collections.IDictionary]` (true for BOTH); `-is [hashtable]` is true only
        for the PS 7 shape and silently drops data under 5.1.
    #>
    param([Parameter(Mandatory = $true)][string]$Json)

    if ($PSVersionTable.PSVersion.Major -ge 7) {
        return $Json | ConvertFrom-Json -AsHashtable
    }

    Add-Type -AssemblyName System.Web.Extensions -ErrorAction Stop
    $serializer = New-Object System.Web.Script.Serialization.JavaScriptSerializer
    $serializer.MaxJsonLength = [int]::MaxValue
    return $serializer.DeserializeObject($Json)
}


# ========== LOCK ==========

if (Test-Path $lockFile) {
    # Unknown termination must not become stale merely because time has passed.
    try {
        $lockContent = Get-Content -LiteralPath $lockFile -Raw -ErrorAction Stop
        $lockAge = (Get-Date) - (Get-Item -LiteralPath $lockFile -ErrorAction Stop).LastWriteTime
    } catch {
        Write-Log "WARN" "Could not inspect spawn lock; refusing this attempt: $_"
        exit 10
    }
    if ($lockContent -match '^UNCONFIRMED\|') {
        Write-Log "ERROR" "Worker termination is unconfirmed; refusing spawn until the lock is investigated: $lockFile"
        exit 10
    }
    if ($lockAge.TotalMinutes -lt ($TimeoutMinutes + 2)) {
        Write-Log "WARN" "Another spawn is in progress (lock age=$([Math]::Round($lockAge.TotalMinutes, 1))min). Aborting."
        exit 10
    }
    Write-Log "WARN" "Stale lock detected (age=$([Math]::Round($lockAge.TotalMinutes, 1))min). Removing."
    Remove-Item $lockFile -Force
}

$retainLock = $false
try {
    "$PID|$(Get-Date -Format o)" | Set-Content -Path $lockFile -Encoding UTF8

    # ========== PROMPT (#2004 Phase 2: push pattern) ==========

    if (-not (Test-Path $MessagePayloadFile)) {
        Write-Log "ERROR" "MessagePayloadFile not found: $MessagePayloadFile"
        exit 12
    }
    try {
        $payloadRaw = [System.IO.File]::ReadAllText($MessagePayloadFile, [System.Text.UTF8Encoding]::new($false))
        $payload = $payloadRaw | ConvertFrom-Json
    } catch {
        Write-Log "ERROR" "Failed to parse MessagePayloadFile: $_"
        exit 13
    }

    $msgTimestamp = $payload.timestamp
    $msgAuthorMachine = $payload.author.machineId
    $msgAuthorWorkspace = $payload.author.workspace
    $msgContent = $payload.content

    $prompt = @"
Tu es invoqué par le dashboard-listener car un message [WAKE-CLAUDE] a été posté sur workspace ``$Workspace``.

MESSAGE DÉCLENCHEUR:
- Timestamp: $msgTimestamp
- Auteur: $msgAuthorMachine ($msgAuthorWorkspace)
- Contenu:
---
$msgContent
---

INSTRUCTIONS:
1. Analyse la demande ci-dessus avec le contexte du workspace courant ($Workspace).
2. Si la demande est claire et actionnable: traite-la, puis poste un [REPLY] avec ta réponse technique.
3. Si la demande est ambiguë: poste un [ACK] avec une question clarifiante via tag [ASK].
4. Si tu déduis que la demande a déjà été traitée (vérification rapide du dashboard récent autorisée): poste un [ACK] court explicatif pour marquer le sweep.
5. Termine.

POSTE LA RÉPONSE VIA:
roo-state-manager.roosync_dashboard(action: "append", type: "workspace", workspace: "$Workspace", tags: ["REPLY"] ou ["ACK"], content: "...")

CONTRAINTES:
- Budget: réponse ciblée, économise les tokens. Le message déclencheur est ci-dessus — pas besoin de re-lire le dashboard sauf vérification ciblée.
- Pas de branch git, pas de PR depuis ce workflow (modification de code = autre circuit).
- Ne pas modifier le dashboard de manière destructive (pas de condense sauf si explicitement demandé dans le message ci-dessus).

Commence.
"@

    if ($BootCycle) {
        $prompt = @"
La machine a redémarré et aucune session n'est ouverte pour la lane ``$Workspace``. Le dashboard-listener te lance pour UN cycle de cette lane (#4343).

CONSIGNE DE LA LANE:
$msgContent

RÈGLES DE CE CYCLE:
- Un seul cycle, puis termine : l'écouteur relancera le suivant à la cadence de la lane.
- N'arme aucun cron ni réveil (CronCreate et ScheduleWakeup sont désactivés) : le siège de la lane reste la session que le mainteneur ouvrira.
- Ne poste pas le tag [REPRISE] : il est réservé à la session interactive.
- Si le dashboard porte un [REPRISE] de cette lane posté depuis le redémarrage, arrête-toi sans rien modifier.
- Rapporte en fin de cycle sur le dashboard workspace, en disant que c'est un cycle de démarrage.

Commence.
"@
    }

    # ========== MCP .ENV PRE-FLIGHT (#2772 layer 1a) ==========
    # Remediation #2772 (web1 .env deleted by agent -> MCP DOWN 28h no alarm).
    # PR #2773 (ai-01) delivered the restore-mcp-env.ps1 helper (bootstrap-safe,
    # no GDrive dependency). This block guards the spawn: if the .env that the
    # roo-state-manager MCP loader reads (mcps/internal/servers/roo-state-manager/.env)
    # is missing or empty, attempt an auto-restore from the local hors-git backup
    # before claude -p boots. If restore fails (true disaster path), log a
    # CRITICAL breadcrumb on the dashboard and continue anyway — we do NOT block
    # the wake dispatch, but the spawned Claude session will start in degraded
    # mode (15 RSM tools unavailable). The breadcrumb is what ai-01 / a human
    # needs to act on next.
    try {
        # #5803: a seat without pwsh still has to run the restore.
        $psHost = if (Get-Command pwsh -ErrorAction SilentlyContinue) { 'pwsh' } else { 'powershell' }
        $mcpEnvRelPath = 'mcps/internal/servers/roo-state-manager/.env'
        $mcpEnvPath = Join-Path $RepoRoot $mcpEnvRelPath
        $mcpEnvPresent = $false
        if (Test-Path -LiteralPath $mcpEnvPath) {
            # -Force: without it Get-Item REFUSES a hidden .env (Windows attribute; a dot-file
            # is hidden by name on Linux) while Test-Path still sees it -- so the guard threw
            # into the catch below on every spawn, and the #2772 auto-restore was never tried,
            # not even for a hidden file that is genuinely empty (measured 09/12, #5254).
            $mcpEnvLen = (Get-Item -LiteralPath $mcpEnvPath -Force).Length
            if ($mcpEnvLen -gt 0) { $mcpEnvPresent = $true }
        }
        if (-not $mcpEnvPresent) {
            Write-Log "WARN" "MCP .env absent or empty at $mcpEnvPath — attempting auto-restore (remediation #2772 layer 1a)"
            $restoreScript = Join-Path $RepoRoot 'scripts/mcp/restore-mcp-env.ps1'
            $restoreEx = $null
            if (Test-Path -LiteralPath $restoreScript) {
                & $psHost -NoProfile -ExecutionPolicy Bypass -File $restoreScript
                $restoreEx = $LASTEXITCODE
            } else {
                Write-Log "WARN" "restore-mcp-env.ps1 not found at $restoreScript — skipping auto-restore."
                $restoreEx = 99
            }
            if ($restoreEx -eq 0) {
                Write-Log "INFO" "MCP .env auto-restored OK — spawn proceeds with full MCP availability."
            } else {
                # True disaster path: no local hors-git backup. Surface loudly on
                # the dashboard workspace so ai-01 / a human can intervene. Best-
                # effort append — do not let a dashboard failure block the spawn.
                Write-Log "CRITICAL" "MCP .env absent and restore FAILED (exit=$restoreEx). Spawned Claude session will run in degraded mode (15 RSM tools unavailable)."
                try {
                    $critMsg = "[CRITICAL] spawn-claude.ps1 pre-flight: MCP .env absent on $env:COMPUTERNAME ($mcpEnvPath) and restore-mcp-env.ps1 exit=$restoreEx. Workspace=$Workspace trigger=$msgTimestamp. Spawned claude -p session will run degraded (15 RSM tools down). Remediation: re-propagate .env from offsite backup or run scripts/mcp/restore-mcp-env.ps1 manually."
                    & $psHost -NoProfile -ExecutionPolicy Bypass -Command "Add-Content -LiteralPath '$((Join-Path $RepoRoot '.claude/local/INTERCOM-CRITICAL-' + $env:COMPUTERNAME + '.log'))' -Value '[$(Get-Date -Format o)] $critMsg' -Encoding UTF8"
                } catch {
                    Write-Log "WARN" "Could not write critical breadcrumb to local log: $_"
                }
            }
        } else {
            Write-Log "INFO" "MCP .env present at $mcpEnvPath ($( (Get-Item -LiteralPath $mcpEnvPath -Force).Length ) bytes) — pre-flight OK."
        }
    } catch {
        # The guard must NEVER block the spawn. Log and continue.
        Write-Log "WARN" ".env pre-flight guard threw (continuing spawn): $_"
    }

    # ========== SPAWN ==========

    Write-Log "INFO" "Spawning claude -p (model=$Model, timeout=${TimeoutMinutes}min, mcp-config=$McpConfig) for workspace=$Workspace trigger=$msgTimestamp from=$msgAuthorMachine"

    $outputFile = [System.IO.Path]::GetTempFileName()
    $errorFile = [System.IO.Path]::GetTempFileName()

    # `claude` on Windows is a .cmd shim, not a .exe — Start-Process can't
    # launch it directly. Resolve to the npm wrapper or VS Code native binary,
    # falling back to claude.cmd in PATH.
    $claudeExe = $null
    $candidates = @(
        (Get-ChildItem -Path "$env:USERPROFILE/.vscode/extensions/anthropic.claude-code-*-win32-x64/resources/native-binary/claude.exe" -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 1),
        (Get-Command claude.cmd -ErrorAction SilentlyContinue | Select-Object -First 1)
    )
    foreach ($c in $candidates) {
        if ($c -and $c.Path) { $claudeExe = $c.Path; break }
        if ($c -and $c.Source) { $claudeExe = $c.Source; break }
        if ($c -and $c.FullName) { $claudeExe = $c.FullName; break }
    }
    if (-not $claudeExe) {
        Write-Log "ERROR" "Cannot find claude executable (looked for VS Code native binary and claude.cmd in PATH)"
        return 11
    }
    Write-Log "INFO" "Using claude executable: $claudeExe"

    # Pass prompt via stdin (matches start-claude-worker.ps1 pattern from #1448).
    # Using `claude -p -` reads prompt from stdin which avoids cmd.exe arg quoting.
    $promptFile = [System.IO.Path]::GetTempFileName()
    [System.IO.File]::WriteAllText($promptFile, $prompt, [System.Text.UTF8Encoding]::new($false))

    # No compaction override: the spawned session inherits settings.json (see header).
    Write-Log "INFO" "Compact: inherited from settings.json (no env override)"

    # MCP tool-call timeout (#2402 follow-up). Unset → Claude Code default ~180s, which
    # STRANGLES the dashboard auto-condensation (budgeted CONDENSE_LLM_TIMEOUT_MS=720s in
    # roo-state-manager dashboard.ts) → append-hang at 180s fleet-wide. 900s > 720s budget.
    $env:MCP_TOOL_TIMEOUT = "900000"

    $argList = @("-p", "-", "--dangerously-skip-permissions", "--model", $Model, "--output-format", "stream-json", "--verbose")
    if ($env:DASHBOARD_WATCHER_DEBUG_SPAWN -eq "1") {
        $argList += "--include-partial-messages"
    }
    if ($BootCycle) {
        $argList += @("--disallowedTools", "CronCreate,CronDelete,ScheduleWakeup")
    }

    # #2004 Phase 2: Build a merged MCP config (top-level + workspace overrides
    # from $McpConfig.projects[$WorkspacePath]) so the spawned claude -p sees ALL
    # MCPs available for the target workspace, not just the top-level ones.
    # Without this merge, a workspace-scoped MCP override is silently dropped.
    $mergedMcpFile = $null
    if (-not [string]::IsNullOrEmpty($McpConfig) -and (Test-Path $McpConfig)) {
        try {
            $rawCfg = [System.IO.File]::ReadAllText($McpConfig, [System.Text.UTF8Encoding]::new($false))
            $cfgObj = ConvertFrom-JsonToDictionary $rawCfg
            $merged = [ordered]@{}
            if ($cfgObj.ContainsKey('mcpServers') -and $null -ne $cfgObj['mcpServers']) {
                foreach ($k in $cfgObj['mcpServers'].Keys) { $merged[$k] = $cfgObj['mcpServers'][$k] }
            }
            # Workspace-specific overrides (key = absolute path, exact or normalized match)
            if ($cfgObj.ContainsKey('projects') -and $null -ne $cfgObj['projects'] -and -not [string]::IsNullOrEmpty($WorkspacePath)) {
                $wsKey = $null
                $wsNormalized = ($WorkspacePath -replace '\\', '/').TrimEnd('/').ToLowerInvariant()
                foreach ($pk in $cfgObj['projects'].Keys) {
                    $pkNormalized = ($pk -replace '\\', '/').TrimEnd('/').ToLowerInvariant()
                    if ($pkNormalized -eq $wsNormalized) { $wsKey = $pk; break }
                }
                if ($null -ne $wsKey) {
                    $proj = $cfgObj['projects'][$wsKey]
                    # -is [IDictionary], NOT -is [hashtable]: under PS 5.1 the portable parser
                    # yields Dictionary[string,object], which is NOT a [hashtable]. Testing the
                    # concrete type here would silently drop every workspace-scoped override and
                    # quietly undo #2004 Phase 2 on 5.1.
                    if ($proj -is [System.Collections.IDictionary] -and $proj.ContainsKey('mcpServers') -and $null -ne $proj['mcpServers']) {
                        foreach ($k in $proj['mcpServers'].Keys) { $merged[$k] = $proj['mcpServers'][$k] }
                    }
                }
            }
            $mergedMcpFile = Join-Path $env:TEMP "spawn-claude-mcp-$Workspace-$([guid]::NewGuid().ToString('N').Substring(0,8)).json"
            $mergedJson = @{ mcpServers = $merged } | ConvertTo-Json -Depth 10
            [System.IO.File]::WriteAllText($mergedMcpFile, $mergedJson, [System.Text.UTF8Encoding]::new($false))
            $argList += @("--mcp-config", $mergedMcpFile)
            Write-Log "INFO" "MCP config merged: $($merged.Keys.Count) servers available ($($merged.Keys -join ', ')) → $mergedMcpFile"
        } catch {
            Write-Log "WARN" "Failed to merge MCP config — falling back to original: $_"
            $argList += @("--mcp-config", $McpConfig)
        }
    }

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $claudeExe
    if ($null -ne $psi.ArgumentList) {
        foreach ($a in $argList) { $psi.ArgumentList.Add($a) }
    } else {
        # #5803: Windows PowerShell 5.1 has no ArgumentList. Quote as the Windows command
        # line is parsed: a run of backslashes is doubled only before a quote.
        $psi.Arguments = @($argList | ForEach-Object {
            if ($_ -notmatch '^$|[\s"&|<>^()]') { $_ }
            else { '"' + ($_ -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"' }
        }) -join ' '
    }
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true

    # Working directory = target workspace (so claude -p loads its CLAUDE.md / .claude/rules).
    # Fall back to listener's repo root only if caller didn't resolve a path.
    # #3345 D1: ConvertTo-SpawnCwd upper-cases the drive letter — lowercase makes the
    # child refuse its own isolation worktree before the agent starts.
    if (-not [string]::IsNullOrEmpty($WorkspacePath) -and (Test-Path $WorkspacePath -PathType Container)) {
        $psi.WorkingDirectory = ConvertTo-SpawnCwd $WorkspacePath
        Write-Log "INFO" "WorkingDirectory = $($psi.WorkingDirectory)"
    } else {
        if (-not [string]::IsNullOrEmpty($WorkspacePath)) {
            Write-Log "WARN" "WorkspacePath not found on disk: $WorkspacePath — falling back to RepoRoot"
        }
        $psi.WorkingDirectory = ConvertTo-SpawnCwd $RepoRoot
    }

    $proc = [System.Diagnostics.Process]::Start($psi)
    # #5803: the stdin writer encodes with the console code page (850 on a French seat) and
    # mangles the accents of the prompt, under both engines. Send the file's UTF-8 bytes.
    $promptBytes = [System.IO.File]::ReadAllBytes($promptFile)
    $proc.StandardInput.BaseStream.Write($promptBytes, 0, $promptBytes.Length)
    $proc.StandardInput.Close()

    $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
    $stderrTask = $proc.StandardError.ReadToEndAsync()

    $stopped = $false
    if ([string]::IsNullOrEmpty($StopFile) -and [string]::IsNullOrEmpty($LaneStopFile)) {
        $timedOut = -not $proc.WaitForExit($TimeoutMinutes * 60 * 1000)
    } else {
        $clock = [System.Diagnostics.Stopwatch]::StartNew()
        $timedOut = $false
        while (-not $proc.WaitForExit(2000)) {
            if ((-not [string]::IsNullOrEmpty($StopFile) -and (Test-Path -LiteralPath $StopFile)) -or
                (-not [string]::IsNullOrEmpty($LaneStopFile) -and (Test-Path -LiteralPath $LaneStopFile))) { $stopped = $true; break }
            if ($clock.Elapsed.TotalMinutes -ge $TimeoutMinutes) { $timedOut = $true; break }
        }
    }

    if ($stopped -or $timedOut) {
        $exitCode = if ($stopped) { 130 } else { 124 }
        Write-Log "WARN" "Stopping worker process tree $($proc.Id) (stop=$stopped, timeout=$timedOut)."
        # Default to retaining exclusion if any part of termination or stream draining throws.
        $retainLock = $true
        $killSucceeded = $false
        try {
            if ($proc.HasExited) {
                $killSucceeded = $true
            } else {
                try {
                    $proc.Kill($true)
                    $killSucceeded = $true
                } catch {
                    # Windows PowerShell 5.1 lacks Kill(entireProcessTree).
                    $oldPreference = $ErrorActionPreference
                    try {
                        $ErrorActionPreference = 'Continue'
                        & taskkill.exe /PID $proc.Id /T /F 2>&1 | Out-Null
                        $killSucceeded = ($LASTEXITCODE -eq 0)
                    } finally {
                        $ErrorActionPreference = $oldPreference
                    }
                    # It may have exited between the stop signal and taskkill.
                    if (-not $killSucceeded -and $proc.HasExited) { $killSucceeded = $true }
                }
            }
            # A parent exit alone is insufficient: descendants may still hold the pipes.
            if ($killSucceeded -and $proc.WaitForExit(10000) -and
                [System.Threading.Tasks.Task]::WaitAll([System.Threading.Tasks.Task[]]@($stdoutTask, $stderrTask), 10000)) {
                $retainLock = $false
            }
        } catch {
            Write-Log "WARN" "Could not confirm worker termination: $_"
        }
        if ($retainLock) {
            Write-Log "ERROR" "Worker termination unconfirmed; retaining exclusion for $Workspace."
            exit 125
        }
    } else {
        $exitCode = $proc.ExitCode
    }

    # ========== CAPTURE OUTPUT ==========

    # Drain async readers + persist to the temp files for the existing
    # truncation/logging code below.
    $stdoutText = $stdoutTask.Result
    $stderrText = $stderrTask.Result
    [System.IO.File]::WriteAllText($outputFile, $stdoutText, [System.Text.UTF8Encoding]::new($false))
    [System.IO.File]::WriteAllText($errorFile, $stderrText, [System.Text.UTF8Encoding]::new($false))
    Remove-Item -Path $promptFile -Force -ErrorAction SilentlyContinue

    $stdoutSize = 0
    $stderrSize = 0
    if (Test-Path $outputFile) { $stdoutSize = (Get-Item $outputFile).Length }
    if (Test-Path $errorFile) { $stderrSize = (Get-Item $errorFile).Length }

    # Truncation: >1MB keep last 1000 lines (~50KB). Threshold raised from 100KB/200 lines
    # per nanoclaw #1430 review — previous asymmetric ratio (kept 10KB out of 100KB) was arbitrary
    # and lost 90% of stream-json output where parse errors live.
    $TruncateThresholdBytes = 1048576  # 1 MB
    $TruncateTailLines = 1000

    $truncatedStdout = ""
    $truncatedStderr = ""
    if ($stdoutSize -gt 0) {
        if ($stdoutSize -gt $TruncateThresholdBytes) {
            $truncatedStdout = "...[truncated, $stdoutSize bytes total, last $TruncateTailLines lines]...`n"
            $truncatedStdout += (Get-Content -Path $outputFile -Tail $TruncateTailLines) -join "`n"
        } else {
            $truncatedStdout = Get-Content -Path $outputFile -Raw
        }
    }
    if ($stderrSize -gt 0) {
        if ($stderrSize -gt $TruncateThresholdBytes) {
            $truncatedStderr = "...[truncated, $stderrSize bytes total, last $TruncateTailLines lines]...`n"
            $truncatedStderr += (Get-Content -Path $errorFile -Tail $TruncateTailLines) -join "`n"
        } else {
            $truncatedStderr = Get-Content -Path $errorFile -Raw
        }
    }

    Remove-Item $outputFile -Force -ErrorAction SilentlyContinue
    Remove-Item $errorFile -Force -ErrorAction SilentlyContinue

    Write-Log "INFO" "Spawn completed: exitCode=$exitCode stdout=${stdoutSize}B stderr=${stderrSize}B"
    if ($truncatedStdout) {
        Write-Log "STDOUT" "`n$truncatedStdout"
    }
    if ($truncatedStderr) {
        Write-Log "STDERR" "`n$truncatedStderr"
    }

    if ($exitCode -eq 0) {
        Write-Log "INFO" "Spawn exit 0. Success (but verify [REPLY]/[ACK] on dashboard)."
    } elseif ($exitCode -eq 1) {
        # #1605 + nanoclaw retry-loop fix 2026-05-18: distinguish auto-compact
        # (benign #1423 case) from rapid_refill_breaker (context bloat — session
        # killed before producing any reply).
        #
        # PRIOR behavior: kept exitCode=1 so poll-dashboard would NOT advance
        # lastack — but this caused an infinite retry loop (next spawn hits the
        # same bloat, same trigger, same kill — ~$2.68/spawn wasted indefinitely).
        # Observed nanoclaw 2026-05-17/18: 5 spawns over 14h, all killed by
        # breaker, ~$13.40 wasted, growing stdout (62KB to 152KB) confirming the
        # bloat replicates per retry.
        #
        # NEW behavior: emit dedicated exitCode=42 for breaker_kill. poll-dashboard
        # treats 42 as "advance lastack to break the loop, but flag as ERROR so the
        # missed trigger is visible". The single trigger may be lost, but that is
        # strictly better than an infinite retry burning budget.
        $breakerMatch = $truncatedStdout -match '"terminal_reason"\s*:\s*"rapid_refill_breaker"'
        if ($breakerMatch) {
            Write-Log "ERROR" "Spawn killed by rapid_refill_breaker (context bloat). Emitting exitCode=42 so poll-dashboard advances lastack and breaks the retry loop. Cost ~`$2.68/spawn. Investigate context bloat for this workspace."
            $exitCode = 42
        } else {
            Write-Log "INFO" "Spawn exit 1. Likely auto-compact produced reply (#1423). Treating as success."
            $exitCode = 0
        }
    } else {
        Write-Log "WARN" "Spawn exit $exitCode. Unexpected. Caller should verify dashboard state."
    }

    exit $exitCode
} finally {
    if ($retainLock) {
        # Never expire this lock automatically: an unconfirmed descendant may survive.
        try {
            "UNCONFIRMED|$PID|$(Get-Date -Format o)" | Set-Content -LiteralPath $lockFile -Encoding UTF8
        } catch {
            Write-Log "ERROR" "Could not mark retained lock ${lockFile}: $_"
        }
    } elseif (Test-Path $lockFile) {
        Remove-Item $lockFile -Force -ErrorAction SilentlyContinue
    }
    # #2004 Phase 2 cleanup: temp files written by listener + this script
    if (-not [string]::IsNullOrEmpty($MessagePayloadFile) -and (Test-Path $MessagePayloadFile)) {
        Remove-Item $MessagePayloadFile -Force -ErrorAction SilentlyContinue
    }
    if (-not [string]::IsNullOrEmpty($mergedMcpFile) -and (Test-Path $mergedMcpFile)) {
        Remove-Item $mergedMcpFile -Force -ErrorAction SilentlyContinue
    }
}
