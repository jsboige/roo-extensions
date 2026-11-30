<#
.SYNOPSIS
    Copilot scheduler worker (Phase C fallback via copilot -p).

.DESCRIPTION
    Scheduled worker that validates prerequisites, executes a real non-interactive
    Copilot request through `copilot -p`, and records usage evidence.

    Since 28/11 a billed or unclassifiable link parks the tick before any external
    call (probe: scripts/monitoring/test-link-billed.ps1). One Copilot run is
    unbounded in volume, and the 2026-10-26 leak measured what a scheduled task
    that relaunches heavy work on a metered link does. The park writes no run
    state - same contract as the known-bad CLI park below.

.PARAMETER DryRun
    Print actions only.
#>

[CmdletBinding()]
param(
    [ValidateSet('low','balanced','throughput')]
    [string]$BudgetProfile = 'balanced',
    [int]$IssueNumber = 0,
    [double]$PremiumUsagePercent = -1,
    [double]$SoftUsageCapPercent = 70,
    [double]$HardUsageCapPercent = 90,
    [int]$MaxConsecutiveBlocked = 2,
    [int]$MaxConsecutiveIdle = 4,
    [int]$MinEscalationIntervalMinutes = 180,
    [int]$MaxEscalationsPerDay = 3,
    # #622 harness-change (directive user 05/11): re-target the dispatcher at a
    # fleet repo OTHER than roo-extensions (e.g. CoursIA). -TargetRepoSlug is the
    # owner/name the issue pool is drawn from AND the repo worked on;
    # -TargetRepoPath is that repo's local clone (work happens in a throwaway
    # worktree of it, never in its main checkout). Without -TargetRepoPath a
    # -TargetRepoSlug run is BLOCKED before any Copilot call (fail-closed, zero
    # premium burn) — a slug alone names a repo we have no working clone of.
    [string]$TargetRepoSlug = '',
    [string]$TargetRepoPath = '',
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
# #4150 lot 7 (doctrine #4604) : lectures GitHub en REST — le quota GraphQL
# partage flotte tombe en ~60 s des qu'une lane liste des issues ; ces helpers
# consomment le budget core, jamais epuise en pratique.
. (Join-Path $scriptDir '..\common\gh-issues.ps1')
# Mandate 16/11: the delivery check reads the branch's PRs in REST (doctrine
# #4604) — same contract, 0 GraphQL point.
. (Join-Path $scriptDir '..\common\gh-pull-requests.ps1')
$repoRoot = (Split-Path (Split-Path $scriptDir -Parent) -Parent)
$logDir = if (-not [string]::IsNullOrWhiteSpace($env:COPILOT_DISPATCHER_LOG_DIR)) {
    $env:COPILOT_DISPATCHER_LOG_DIR
} else {
    Join-Path $repoRoot "outputs\scheduling\logs"
}
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
$logFile = Join-Path $logDir ("copilot-dispatcher-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".log")
$reportDir = Join-Path $repoRoot "outputs\scheduling\reports"
if (-not (Test-Path $reportDir)) { New-Item -ItemType Directory -Path $reportDir | Out-Null }
$reportFile = Join-Path $reportDir ("copilot-dispatcher-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".md")
$stateDir = Join-Path $repoRoot ".claude\scheduler"
if (-not (Test-Path $stateDir)) { New-Item -ItemType Directory -Path $stateDir | Out-Null }
$stateFile = Join-Path $stateDir "copilot-dispatcher-state.json"
$budgetPolicyPath = Join-Path $stateDir "copilot-budget.json"

function Write-Log {
    param([string]$Message)
    $line = "[{0}] [INFO] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Write-Host $line
    Add-Content -Path $logFile -Value $line
}

function Get-DefaultState {
    return @{
        consecutiveBlocked = 0
        consecutiveIdle = 0
        lastStatus = "none"
        lastEscalation = "none"
        lastEscalationAt = ""
        escalationWindowStart = ""
        escalationsInWindow = 0
        # Mandate 16/11: terminal delivery state of the last paid call — a PR
        # (URL + state) or a named non-delivery, never implied by exit 0.
        lastDeliveryOutcome = ""
        lastDeliveryReason = ""
        lastDeliveryPrUrl = ""
        lastDeliveryPrState = ""
        lastDeliveryHeadSha = ""
        lastDeliveryCommitCount = -1
    }
}

function ConvertTo-Hashtable {
    param([Parameter(ValueFromPipeline)]$InputObject)
    if ($null -eq $InputObject) { return @{} }
    if ($InputObject -is [System.Collections.IDictionary]) { return $InputObject }
    $ht = @{}
    $InputObject.PSObject.Properties | ForEach-Object { $ht[$_.Name] = $_.Value }
    return $ht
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

function Load-State {
    if (-not (Test-Path $stateFile)) {
        return Get-DefaultState
    }

    try {
        $json = Get-Content -Path $stateFile -Raw | ConvertFrom-Json
        # PS 5.1 returns PSCustomObject; PS 7+ with -AsHashtable returns hashtable.
        # Normalize to hashtable for consistent property access.
        if ($json -is [System.Collections.IDictionary]) { return $json }
        return ($json | ConvertTo-Hashtable)
    } catch {
        Write-Log "State file unreadable, resetting: $stateFile"
        return Get-DefaultState
    }
}

function Save-State {
    param([hashtable]$State)

    $json = $State | ConvertTo-Json -Depth 5
    [System.IO.File]::WriteAllText($stateFile, $json, [System.Text.UTF8Encoding]::new($false))
}

function Save-Report {
    param([string]$Content)

    if ([string]::IsNullOrWhiteSpace($Content)) {
        return
    }

    [System.IO.File]::WriteAllText($reportFile, $Content, [System.Text.UTF8Encoding]::new($false))
    Write-Log "Saved work report: $reportFile"
}

function Get-SanitizedReport {
    param([object[]]$Lines)

    $reportLines = @($Lines | ForEach-Object { [string]$_ })
    $startIndex = -1
    for ($index = 0; $index -lt $reportLines.Count; $index++) {
        if ($reportLines[$index] -match '^## ') {
            $startIndex = $index
            break
        }
    }

    if ($startIndex -ge 0) {
        $reportLines = $reportLines[$startIndex..($reportLines.Count - 1)]
    }

    $reportLines = $reportLines | Where-Object {
        $_ -notmatch '^(●|└|│)' -and
        $_ -notmatch '^Changes\s+' -and
        $_ -notmatch '^Requests\s+' -and
        $_ -notmatch '^Tokens\s+' -and
        $_ -notmatch '^What do you need me to do\?' -and
        $_ -notmatch '^I.m starting as the scheduled Copilot dispatcher' -and
        $_ -notmatch '^Let me ' -and
        $_ -notmatch '^\*\*Dispatcher session initiated' -and
        $_ -notmatch '^No active todos'
    }

    return (($reportLines -join "`n").Trim())
}

function Convert-JsonWorkReport {
    param([string]$RawOutput)

    if ([string]::IsNullOrWhiteSpace($RawOutput)) {
        return ''
    }

    $jsonMatches = [regex]::Matches($RawOutput, '\{[\s\S]*?\}')
    if ($jsonMatches.Count -eq 0) {
        return ''
    }

    for ($index = $jsonMatches.Count - 1; $index -ge 0; $index--) {
        $candidate = $jsonMatches[$index].Value
        try {
            $json = $candidate | ConvertFrom-Json
            $workSummary = [string]$json.work_summary
            $nextAction = [string]$json.next_action
            $risk = [string]$json.risk
            $issueId = [string]$json.issue_id
            $evidence = [string]$json.evidence
            if ($workSummary -or $nextAction -or $risk) {
                return @(
                    '## Work Summary',
                    $workSummary,
                    '## Issue',
                    $issueId,
                    '## Evidence',
                    $evidence,
                    '## Next Action',
                    $nextAction,
                    '## Risk',
                    $risk
                ) -join "`n"
            }
        } catch {
        }
    }

    return ''
}

function Resolve-EscalationTarget {
    param(
        [string]$Status,
        [hashtable]$State,
        [string]$EffectiveProfile
    )

    if ($Status -eq "blocked" -and $State.consecutiveBlocked -ge $MaxConsecutiveBlocked) {
        switch ($EffectiveProfile) {
            'low' { return 'claude-worker-haiku' }
            'balanced' { return 'claude-worker-sonnet' }
            'throughput' { return 'claude-worker-opus' }
        }
    }

    if ($Status -eq "idle" -and $State.consecutiveIdle -ge $MaxConsecutiveIdle) {
        return 'coordinator-review-cadence'
    }

    return 'none'
}

function Test-EscalationAllowed {
    param([hashtable]$State)

    $now = Get-Date

    if (-not $State.ContainsKey('escalationWindowStart') -or [string]::IsNullOrWhiteSpace([string]$State.escalationWindowStart)) {
        return $true
    }

    try {
        $windowStart = [DateTime]::Parse([string]$State.escalationWindowStart)
        if (($now - $windowStart).TotalHours -ge 24) {
            return $true
        }
    } catch {
        return $true
    }

    $count = [int]$State.escalationsInWindow
    if ($count -ge $MaxEscalationsPerDay) {
        Write-Log "Escalation guardrail active: MaxEscalationsPerDay reached ($count/$MaxEscalationsPerDay)"
        return $false
    }

    if ($State.ContainsKey('lastEscalationAt') -and -not [string]::IsNullOrWhiteSpace([string]$State.lastEscalationAt)) {
        try {
            $lastEscalation = [DateTime]::Parse([string]$State.lastEscalationAt)
            if (($now - $lastEscalation).TotalMinutes -lt $MinEscalationIntervalMinutes) {
                Write-Log "Escalation guardrail active: cooldown not reached (min $MinEscalationIntervalMinutes min)"
                return $false
            }
        } catch {
            return $true
        }
    }

    return $true
}

function Register-Escalation {
    param([hashtable]$State)

    $now = Get-Date

    if (-not $State.ContainsKey('escalationWindowStart') -or [string]::IsNullOrWhiteSpace([string]$State.escalationWindowStart)) {
        $State.escalationWindowStart = $now.ToString('o')
        $State.escalationsInWindow = 1
    } else {
        try {
            $windowStart = [DateTime]::Parse([string]$State.escalationWindowStart)
            if (($now - $windowStart).TotalHours -ge 24) {
                $State.escalationWindowStart = $now.ToString('o')
                $State.escalationsInWindow = 1
            } else {
                $State.escalationsInWindow = [int]$State.escalationsInWindow + 1
            }
        } catch {
            $State.escalationWindowStart = $now.ToString('o')
            $State.escalationsInWindow = 1
        }
    }

    $State.lastEscalationAt = $now.ToString('o')
}

function Get-PremiumUsagePercent {
    if ($PremiumUsagePercent -ge 0) {
        return [double]$PremiumUsagePercent
    }

    if (Test-Path $budgetPolicyPath) {
        try {
            $policy = ConvertFrom-JsonToDictionary (Get-Content -Path $budgetPolicyPath -Raw)
            if ($policy.ContainsKey('premiumUsagePercent')) {
                return [double]$policy.premiumUsagePercent
            }
        } catch {
            Write-Log "Budget policy unreadable, ignoring: $budgetPolicyPath"
        }
    }

    $envValue = $env:COPILOT_PREMIUM_USAGE_PERCENT
    if ($envValue) {
        try {
            return [double]$envValue
        } catch {
            Write-Log "Invalid COPILOT_PREMIUM_USAGE_PERCENT value: $envValue"
        }
    }

    return -1
}

function Resolve-EffectiveProfile {
    param(
        [string]$RequestedProfile,
        [double]$UsagePercent
    )

    if ($UsagePercent -lt 0) {
        return $RequestedProfile
    }

    if ($UsagePercent -ge $HardUsageCapPercent) {
        return 'low'
    }

    if ($UsagePercent -ge $SoftUsageCapPercent) {
        switch ($RequestedProfile) {
            'throughput' { return 'balanced' }
            default { return 'low' }
        }
    }

    return $RequestedProfile
}

# Windows PowerShell 5.1 re-quotes arguments to native commands, and an embedded
# double quote TERMINATES the generated quoted string: the rest of the prompt is
# then handed to the process as separate arguments. The work prompt contains a
# quoted phrase, so `copilot` received a dozen stray words and answered
#   error: Invalid command format.
#   It looks like your prompt was not quoted, so the extra words were treated as
#   separate arguments.
# -- the CLI naming the defect precisely, which the dispatcher only became able to
# SEE once the EAP/2>&1 throw below was fixed. Measured on ai-01 07/09, same
# prompt, same flags: 5.1 unescaped rc=1; 5.1 escaped rc=0 with the right answer.
#
# The escape is scoped to 5.1 ON PURPOSE. pwsh 7 passes arguments correctly
# (measured: rc=0 either way), so escaping there would only inject literal
# backslashes into the prompt text. Both shells are in play -- the fleet runs 5.1,
# but setup-copilot-dispatcher.ps1 registers the task with pwsh.exe when present.
#
# Same family as the `--jq` trap in start-claude-coordinator.ps1: an expression
# validated in a pwsh session fails on every 5.1 host, silently.
function ConvertTo-NativeArg {
    param([string]$Value)
    if ($PSVersionTable.PSVersion.Major -lt 6) { return ($Value -replace '"', '\"') }
    return $Value
}

# ========== PROMPT PAYLOAD OUT OF ARGV (#622, 10/10) ==========
# The work prompt travels BY FILE; the argv carries only a short pointer.
#
# Measured failure, 4 scheduled runs (08/10 x2, 09/10, 10/10), same lines each:
#   Phase C execution failed (exit=1)
#   Dispatch output: La ligne de commande est trop longue.
# ATTRIBUTION: those runs executed an UNCOMMITTED `gh copilot -p $Prompt`
# variant of this script that was live in the main checkout (prompt measured
# at 9,147 chars) -- not the committed call below, whose Get-WorkPrompt prompt
# is bounded (~2,231 chars) and which, under PS 5.1, resolves `copilot` to the
# npm copilot.ps1 shim that starts node.exe directly and never crosses cmd.exe
# (see the shim note at the call site). The chain `gh copilot` -> npm
# `copilot.cmd` -> cmd.exe is the RESIDUAL's.
#
# The cap that killed them is cmd.exe's 8,191-character command line -- NOT
# CreateProcess's 32,767. Measured on this host 10/10 (`cmd /c echo <n chars>`):
# n=5000 passes, n=8191 returns exactly the message above with exit 1, and past
# 32,767 PowerShell cannot even start cmd.exe and reports a DIFFERENT text
# ("Nom de fichier ou extension trop long"). The two limits are not
# interchangeable, and the smaller one binds first on any chain that crosses a
# shell. The 180-min escalation cooldown then turned each dead run into a
# SILENT failure (2/day, no escalation, no work): a prompt past the cap never
# reaches the CLI at all.
#
# This change is PREVENTIVE hardening of the committed path: whatever the
# prompt weighs (issue content grows) or the spawn chain turns out to be, the
# argv stays a constant ~100-character pointer, so no command-line cap can be
# reached by the payload -- the class is removed, not just this instance.
# Escaping (ConvertTo-NativeArg above) and length are INDEPENDENT defects:
# escaping can be perfect -- as it is -- and the call still dies on size. The
# CLI reads the file itself (--allow-all-tools already grants file read, same
# scope as before).
#
# Kept under outputs/scheduling/prompts/ (gitignored, like the logs and reports
# beside it): issue content never reaches the repository.
function Write-CopilotPromptFile {
    param(
        [string]$RepositoryRoot,
        [string]$Prompt,
        [datetime]$Stamp
    )

    $promptDir = Join-Path $RepositoryRoot 'outputs\scheduling\prompts'
    if (-not (Test-Path $promptDir)) { New-Item -ItemType Directory -Path $promptDir -Force | Out-Null }
    $promptFile = Join-Path $promptDir ('copilot-prompt-' + $Stamp.ToString('yyyyMMdd-HHmmss') + '.md')
    [System.IO.File]::WriteAllText($promptFile, $Prompt, [System.Text.UTF8Encoding]::new($false))
    return $promptFile
}

# Decision core (tested): what the CLI receives is a POINTER to the payload,
# never the payload. Its own function so the suite can drive it without
# spawning `copilot`.
function Get-DispatchArgv {
    param([string]$PromptFilePath)
    return ('Read the file at "{0}" and execute the instructions it contains.' -f $PromptFilePath)
}

function Invoke-PhaseCDispatch {
    param(
        [string]$Profile,
        [string]$RepositoryRoot,
        [string]$Prompt,
        # #622: bookkeeping root for the prompt FILE. Defaults to the work root;
        # when work runs in a foreign repo's worktree, the dispatcher passes its
        # own repoRoot so the prompt file never lands untracked in the target
        # repo (it would pollute the PR and false-positive repositoryChanges).
        [string]$PromptRepositoryRoot = '',
        # #622 review point 1 (ai-01, 10/11): in DELIVERY mode the mandate is
        # edit-then-commit, and a fresh worktree goes clean -> clean — the
        # porcelain diff alone reads a delivered commit as "no repository
        # change" and a successful delivery lands idle (cadence escalation at
        # 4, AC3 pilot counts successes as no-ops). A moved HEAD is work.
        # Scoped to the isolated worktree, where nothing else commits: NOT the
        # home checkout, where concurrent lanes move HEAD for their own
        # reasons and a bare HEAD diff would credit their work to Copilot.
        [switch]$DetectHeadMoves
    )

    $result = @{
        status = 'blocked'
        exitCode = -1
        premiumRequests = -1.0
        output = @()
        error = ''
        report = ''
        repositoryChanges = $false
        # Review #4791 (NanoClaw R2): pre/post witnesses, exposed so the
        # delivery check can tell "this run produced the branch state" from
        # "the branch already carried it before the call" (reused worktree,
        # see Initialize-CopilotWorktree). Populated under -DetectHeadMoves.
        headBefore = ''
        headAfter = ''
        statusBefore = ''
        statusAfter = ''
        headMoved = $false
    }

    try {
        $beforeStatus = ''
        $afterStatus = ''
        $beforeHead = ''
        $afterHead = ''
        Push-Location $RepositoryRoot
        $beforeStatus = (& git -C $RepositoryRoot status --porcelain 2>$null | Out-String).Trim()
        if ($DetectHeadMoves) {
            $beforeHead = (& git -C $RepositoryRoot rev-parse HEAD 2>$null | Out-String).Trim()
        }
        # --allow-all-tools is REQUIRED for non-interactive mode (-p): without it,
        # Copilot cannot execute any tool (shell/file/git) and falls back to a
        # conversational "ready, standing by" no-op instead of doing real work
        # (copilot --help: "required for non-interactive mode", env COPILOT_ALLOW_ALL).
        # --no-ask-user: in -p non-interactive mode there is no user to answer the
        #   ask_user tool — without it the agent emits "Permission denied and could
        #   not request permission from user" on every tool call instead of running.
        # (kept --allow-all-tools, NOT --allow-all, to keep file-path/url scope
        #  restricted — po-2024 review #3274: blast radius.)
        # Refs: #622 (dispatcher consumed premium but produced no real work), user mandate.
        # PS 5.1 + $ErrorActionPreference='Stop' (set at the top of this script) turns
        # ANY native stderr write into a TERMINATING error when it is merged with
        # `2>&1`. `copilot` on Windows is an npm shim (copilot.ps1 -> node
        # npm-loader.js) that writes to stderr on a perfectly successful run, so the
        # call threw before $exit was ever assigned: the dispatcher logged
        # "Phase C execution failed (exit=-1)" -- the INITIALISER, not a real exit
        # code -- while Copilot had actually answered. Measured on ai-01 07/09: with
        # EAP=Stop and 2>&1 the call throws; without 2>&1, rc=0 and the reply is
        # correct. Stderr from a native command is not a PowerShell error; scope EAP
        # to Continue around the call so it stays captured output.
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            # `2>&1` wraps every stderr line in an ErrorRecord. Logged as-is, the ones
            # PowerShell cannot render collapse to the literal string
            # "System.Management.Automation.RemoteException" -- which is what the log
            # showed while the CLI was plainly saying
            #   You have exceeded your monthly quota (Request ID: ...)
            # on the very same stream (ai-01, 07/09: message invisible in the
            # dispatcher log, readable the moment stdout/stderr were separated).
            # Normalise to text so the lane's own diagnostics survive the trip.
            #
            # Payload out of argv (#622): the prompt goes to a gitignored file and
            # the CLI receives a short pointer to it. Both lengths are logged, so a
            # future regression shows in the run's OWN log instead of surfacing only
            # as a bare "La ligne de commande est trop longue."
            $promptRoot = if ([string]::IsNullOrWhiteSpace($PromptRepositoryRoot)) { $RepositoryRoot } else { $PromptRepositoryRoot }
            $promptFile = Write-CopilotPromptFile -RepositoryRoot $promptRoot -Prompt $Prompt -Stamp (Get-Date)
            $dispatchArgv = Get-DispatchArgv -PromptFilePath $promptFile
            Write-Log ("Phase C prompt payload: {0} chars -> {1}" -f $Prompt.Length, $promptFile)
            Write-Log ("Phase C argv: {0} chars" -f $dispatchArgv.Length)
            $cmdOutput = & copilot -p (ConvertTo-NativeArg $dispatchArgv) --allow-all-tools --no-ask-user 2>&1 |
                ForEach-Object {
                    if ($_ -is [System.Management.Automation.ErrorRecord]) {
                        if ($_.Exception -and $_.Exception.Message) { $_.Exception.Message } else { $_.ToString() }
                    } else { $_ }
                }
            $exit = $LASTEXITCODE
        } finally {
            $ErrorActionPreference = $prevEap
        }
        $afterStatus = (& git -C $RepositoryRoot status --porcelain 2>$null | Out-String).Trim()
        if ($DetectHeadMoves) {
            $afterHead = (& git -C $RepositoryRoot rev-parse HEAD 2>$null | Out-String).Trim()
        }
        Pop-Location

        $result.exitCode = $exit
        $result.output = @($cmdOutput)
        $rawOutput = ($cmdOutput | Out-String)
        $result.report = Convert-JsonWorkReport -RawOutput $rawOutput
        if ([string]::IsNullOrWhiteSpace($result.report)) {
            $result.report = Get-SanitizedReport -Lines $cmdOutput
        }
        # Review point 1 (ai-01): a delivered commit leaves the worktree clean
        # (clean -> clean), so in delivery mode a moved HEAD is the evidence of
        # work that the porcelain diff cannot see.
        $headMoved = (
            $DetectHeadMoves -and
            -not [string]::IsNullOrWhiteSpace($beforeHead) -and
            -not [string]::IsNullOrWhiteSpace($afterHead) -and
            ($beforeHead -ne $afterHead)
        )
        $result.repositoryChanges = ($beforeStatus -ne $afterStatus) -or $headMoved
        $result.headBefore = $beforeHead
        $result.headAfter = $afterHead
        $result.statusBefore = $beforeStatus
        $result.statusAfter = $afterStatus
        $result.headMoved = $headMoved

        $joined = ($cmdOutput | Out-String)
        $usageMatch = [regex]::Match(
            $joined,
            '(?:Requests\s+([0-9]+(?:\.[0-9]+)?)\s+Premium|AI\s+Credits\s+([0-9]+(?:\.[0-9]+)?))',
            [System.Text.RegularExpressions.RegexOptions]::IgnoreCase
        )
        if ($usageMatch.Success) {
            $usageValue = if ($usageMatch.Groups[1].Success) { $usageMatch.Groups[1].Value } else { $usageMatch.Groups[2].Value }
            $result.premiumRequests = [double]$usageValue
        }

        $joinedLower = $joined.ToLowerInvariant()
        $isIdleLike = (
            $joinedLower -match 'standing by' -or
            $joinedLower -match 'no dispatch actions required' -or
            $joinedLower -match 'no pending dispatch tasks' -or
            $joinedLower -match 'no incoming work is queued'
        )
        $hasActionEvidence = $result.repositoryChanges

        if ($exit -eq 0 -and $hasActionEvidence -and -not $isIdleLike) {
            $result.status = 'active'
        } elseif ($exit -eq 0) {
            $result.status = 'idle'
        } else {
            $result.status = 'blocked'
        }
    } catch {
        $result.error = $_.Exception.Message
        if ((Get-Location).Path -ne $RepositoryRoot) {
            try { Pop-Location } catch { }
        }
    }

    return $result
}

function Invoke-GitCapture {
    # Mandate 16/11 (fiabilisation): native git reads for the delivery check.
    # PS 5.1 + $ErrorActionPreference='Stop' turns ANY native stderr write into
    # a TERMINATING error — `2>$null` alone does NOT keep it non-terminating
    # (same trap as `git worktree add`, see Initialize-CopilotWorktree). Scope
    # EAP to Continue around the call; the exit code is the only criterion.
    param(
        [string]$RepositoryRoot,
        [string[]]$Arguments
    )

    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & git -C $RepositoryRoot @Arguments 2>$null
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    return @{ ExitCode = $code; Output = ((@($out) | ForEach-Object { "$_" }) -join "`n").Trim() }
}

function Get-LocalWorkEvidence {
    # Mandate 16/11: what the worktree itself can prove about production —
    # HEAD, commits ahead of the base branch, dirty state. Read BEFORE the PR
    # query; the PR answers a different question (was it relayed?).
    param([string]$WorkRoot)

    $evidence = @{
        Ok = $false
        HeadSha = ''
        CommitCount = -1
        Dirty = $false
        Error = ''
    }
    try {
        $head = Invoke-GitCapture -RepositoryRoot $WorkRoot -Arguments @('rev-parse', 'HEAD')
        if ($head.ExitCode -ne 0 -or [string]::IsNullOrWhiteSpace($head.Output)) {
            $evidence.Error = "git rev-parse HEAD failed (exit $($head.ExitCode))"
            return $evidence
        }
        $evidence.HeadSha = $head.Output

        $status = Invoke-GitCapture -RepositoryRoot $WorkRoot -Arguments @('status', '--porcelain')
        if ($status.ExitCode -ne 0) {
            $evidence.Error = "git status failed (exit $($status.ExitCode))"
            return $evidence
        }
        $evidence.Dirty = -not [string]::IsNullOrWhiteSpace($status.Output)

        # Base of the throwaway branch: origin/main, else origin/HEAD. An
        # unresolvable base leaves CommitCount at -1 — never a fabricated 0.
        foreach ($candidate in @('origin/main', 'origin/HEAD')) {
            $verify = Invoke-GitCapture -RepositoryRoot $WorkRoot -Arguments @('rev-parse', '--verify', '--quiet', $candidate)
            if ($verify.ExitCode -ne 0 -or [string]::IsNullOrWhiteSpace($verify.Output)) { continue }
            $count = Invoke-GitCapture -RepositoryRoot $WorkRoot -Arguments @('rev-list', '--count', "$candidate..HEAD")
            if ($count.ExitCode -eq 0 -and $count.Output -match '^\d+$') {
                $evidence.CommitCount = [int]$count.Output
                break
            }
        }

        $evidence.Ok = $true
    } catch {
        $evidence.Error = $_.Exception.Message
    }
    return $evidence
}

function Select-DeliveredPr {
    # #4806 fix 1 (pure selection): the delivery unit of a GRAIN is a MERGED PR
    # whose title or body references its number with a word boundary — same
    # discipline as the pre-claim check ('#476' must not match '#4766'). OPEN
    # or closed-unmerged PRs do not deliver a grain.
    param([object[]]$Items, [int]$IssueNumber)

    $pattern = "#$IssueNumber([^0-9]|$)"
    foreach ($pr in @($Items)) {
        if ($null -eq $pr) { continue }
        if ("$($pr.State)" -ne 'MERGED') { continue }
        $hay = "{0}`n{1}" -f ([string]$pr.Title), ([string]$pr.Body)
        if ($hay -match $pattern) { return $pr }
    }
    return $null
}

function Test-GrainAlreadyDelivered {
    # #4806 fix 1: was this grain already delivered by a MERGED PR? Read in
    # REST (doctrine #4604): the most recent closed PRs WITH bodies, one page.
    # A query failure returns Ok = $false so the caller can fail CLOSED (skip,
    # zero premium) instead of paying again on an unreadable state.
    param([string]$RepoSlug, [int]$IssueNumber, [int]$MaxCount = 30)

    $r = Get-PullRequestSummary -Repo $RepoSlug -State closed -IncludeBody -MaxCount $MaxCount
    if ($null -eq $r -or -not $r.Ok) {
        $err = if ($null -ne $r) { [string]$r.Error } else { 'PR query unavailable' }
        return @{ Ok = $false; Pr = $null; Error = $err }
    }
    return @{ Ok = $true; Pr = (Select-DeliveredPr -Items @($r.Items) -IssueNumber $IssueNumber); Error = '' }
}

function Invoke-CopilotGhMutation {
    # #4806: dispatcher-local gh api mutation (POST/DELETE). Invoke-GhApiJson
    # (shared module) is read-only by design — mutations stay here so the
    # shared helper's consumers see no contract change. Scoped EAP: PS 5.1 +
    # EAP=Stop turns native stderr into a terminating error (same trap as
    # `git worktree add`, documented in Initialize-CopilotWorktree).
    param([string]$Method, [string]$Endpoint, [hashtable]$Fields = @{})

    $ghArgs = @('api', '-X', $Method, $Endpoint)
    foreach ($k in $Fields.Keys) { $ghArgs += @('-f', "$k=$($Fields[$k])") }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & gh @ghArgs 2>$null | Out-Null
        $code = $LASTEXITCODE
    } catch {
        $code = 1
    } finally {
        $ErrorActionPreference = $prevEap
    }
    return @{ Ok = ($code -eq 0); ExitCode = $code }
}

function Invoke-CopilotIssueComment {
    param([string]$RepoSlug, [int]$IssueNumber, [string]$Body)
    return Invoke-CopilotGhMutation -Method 'POST' -Endpoint "repos/$RepoSlug/issues/$IssueNumber/comments" -Fields @{ body = $Body }
}

function Remove-CopilotTargetLabel {
    # #4806 fix 2: after a no-production run the grain leaves the pool —
    # DELETE the copilot-target label (single-label endpoint, never a
    # whole-set PATCH that could clobber other labels) and comment the
    # measured reason so the coordinator triages without re-reading logs.
    # Failures degrade to Ok = $false with the reason logged by the caller.
    param([string]$RepoSlug, [int]$IssueNumber, [string]$Reason)

    $del = Invoke-CopilotGhMutation -Method 'DELETE' -Endpoint "repos/$RepoSlug/issues/$IssueNumber/labels/copilot-target"
    $commentBody = "[COPILOT-DISPATCHER] no-production on #$IssueNumber - copilot-target retired so the grain cannot be paid twice. Reason: $Reason. Re-provisioning is a coordinator action."
    $cmt = Invoke-CopilotIssueComment -RepoSlug $RepoSlug -IssueNumber $IssueNumber -Body $commentBody
    if (-not $del.Ok) { return @{ Ok = $false; Error = "label DELETE exit $($del.ExitCode)" } }
    if (-not $cmt.Ok) { return @{ Ok = $false; Error = "reason comment exit $($cmt.ExitCode)" } }
    return @{ Ok = $true; Error = '' }
}

function Select-DeliveryPr {
    # Pure selection: the delivery unit of a branch is its newest non-closed PR
    # (an older MERGED PR may precede a replaced one). A closed-unmerged PR is
    # still returned so the outcome can name it instead of saying "no PR".
    param([object[]]$Items)

    $candidates = @($Items | Where-Object { $_ })
    $live = @($candidates | Where-Object { "$($_.State)" -in @('OPEN', 'MERGED') })
    if ($live.Count -gt 0) { return $live | Select-Object -First 1 }
    return $candidates | Select-Object -First 1
}

function Resolve-CopilotDelivery {
    # Mandate 16/11: exit 0 / PROMPT_OK is NOT a delivery. The terminal state of
    # a paid call is a PR (URL + state) or an explicit non-delivery with a cause
    # the next actor can resume from — never "success" by exit code alone.
    # Outcomes:
    #   delivered             PR OPEN|MERGED and it contains every local commit
    #   pr-closed             a PR exists but was closed unmerged -> not delivered
    #   commits-without-pr    production on the branch that no PR carries
    #   dirty-without-commit  uncommitted work (with or without a PR — a PR that
    #                         carries the commits does not carry uncommitted edits)
    #   no-production         the call produced nothing: clean worktree, zero
    #                         commits — including a relic PR on a reused branch
    #                         whose HEAD the run did not move (review #4791 R2)
    #   unverified            an instrument failed — never reported as delivered
    param(
        [psobject]$PrResult,
        [hashtable]$Local,
        [string]$WorkRoot,
        # HEAD captured BEFORE the dispatch (Invoke-PhaseCDispatch headBefore).
        # Empty = witness unavailable: the relic check is skipped, never guessed.
        [string]$HeadBefore = ''
    )

    $result = @{
        Outcome = 'unverified'
        Reason = ''
        PrNumber = 0
        PrUrl = ''
        PrState = ''
        PrHeadSha = ''
        HeadSha = [string]$Local.HeadSha
        CommitCount = [int]$Local.CommitCount
        Dirty = [bool]$Local.Dirty
        CommitsAheadOfPr = -1
    }

    if (-not $Local.Ok) {
        $result.Reason = "local work evidence unavailable: $($Local.Error)"
        return $result
    }
    if ($null -eq $PrResult -or -not $PrResult.Ok) {
        $result.Reason = if ($null -ne $PrResult -and $PrResult.Error) { "PR query failed: $($PrResult.Error)" } else { 'PR query unavailable' }
        return $result
    }

    $pr = Select-DeliveryPr -Items $PrResult.Items
    if ($null -ne $pr) {
        $result.PrNumber = [int]$pr.Number
        $result.PrUrl = [string]$pr.Url
        $result.PrState = [string]$pr.State
        $result.PrHeadSha = [string]$pr.HeadSha

        if ($result.PrState -eq 'CLOSED') {
            $result.Outcome = 'pr-closed'
            $result.Reason = "PR #$($result.PrNumber) was closed without merge"
            return $result
        }

        if ($result.PrHeadSha -eq $result.HeadSha) {
            $result.CommitsAheadOfPr = 0
        } else {
            $ahead = Invoke-GitCapture -RepositoryRoot $WorkRoot -Arguments @('rev-list', '--count', "$($result.PrHeadSha)..HEAD")
            if ($ahead.ExitCode -ne 0 -or $ahead.Output -notmatch '^\d+$') {
                $result.Reason = "cannot prove local HEAD is contained in PR #$($result.PrNumber) head"
                return $result
            }
            $result.CommitsAheadOfPr = [int]$ahead.Output
        }
        if ($result.CommitsAheadOfPr -gt 0) {
            $result.Outcome = 'commits-without-pr'
            $result.Reason = "$($result.CommitsAheadOfPr) local commit(s) are not contained in PR #$($result.PrNumber)"
            return $result
        }
        # Review #4791 (NanoClaw R1): the PR carries the COMMITS, not the
        # working tree. Uncommitted edits alongside it are production no PR
        # relays — name them, never fold them into delivered. Measured on
        # the tir-6 worktree: a healthy delivery leaves it clean (0 porcelain
        # lines), so any dirt here is unrelayed work, not dispatcher noise
        # (prompts/reports/logs live under the dispatcher repo, #622).
        if ($result.Dirty) {
            $result.Outcome = 'dirty-without-commit'
            $result.Reason = "uncommitted changes remain alongside PR #$($result.PrNumber) - the PR carries the commits, not the working tree"
            return $result
        }
        # Review #4791 (NanoClaw R2): Initialize-CopilotWorktree REUSES
        # wt-copilot-<issue>, so a later dispatch on the same issue inherits
        # the earlier run's branch — and its PR. When this run moved nothing
        # (HEAD identical to the pre-dispatch witness) and left nothing
        # dirty, the PR certifies the EARLIER pass: this paid call produced
        # nothing. Empty witness (no -DetectHeadMoves): skip, never guess.
        if (-not [string]::IsNullOrWhiteSpace($HeadBefore) -and $HeadBefore -eq $result.HeadSha) {
            $result.Outcome = 'no-production'
            $result.Reason = "HEAD unchanged since before the run - PR #$($result.PrNumber) certifies an earlier pass on this reused branch, not this call"
            return $result
        }
        $result.Outcome = 'delivered'
        $result.Reason = "PR #$($result.PrNumber) state=$($result.PrState) carries the branch work"
        return $result
    }

    if ($result.CommitCount -lt 0) {
        $result.Reason = 'no PR and the commit count against the base branch is unavailable'
        return $result
    }
    if ($result.CommitCount -gt 0) {
        $result.Outcome = 'commits-without-pr'
        $result.Reason = "$($result.CommitCount) commit(s) on the branch and no PR"
        return $result
    }
    if ($result.Dirty) {
        $result.Outcome = 'dirty-without-commit'
        $result.Reason = 'uncommitted changes, no commit and no PR'
        return $result
    }
    $result.Outcome = 'no-production'
    $result.Reason = 'clean worktree, no commit and no PR'
    return $result
}

function Get-CopilotDeliveryState {
    # Mandate 16/11: collect both independent evidences (worktree, PR) and
    # classify. Called after every Phase C exit 0 with a delivery geometry —
    # decoupled from the $isIdleLike text heuristic (review #4791, ai-01):
    # a committing pass whose output happens to match "standing by" must
    # still be verified, and delivery evidence must be able to RAISE the
    # status to active. "Execution success" and "delivery" stop being the
    # same word.
    param(
        [string]$RepositorySlug,
        [string]$WorkRoot,
        [string]$Branch,
        [string]$HeadBefore = ''
    )

    $local = Get-LocalWorkEvidence -WorkRoot $WorkRoot
    $prResult = $null
    if (-not [string]::IsNullOrWhiteSpace($RepositorySlug) -and -not [string]::IsNullOrWhiteSpace($Branch)) {
        # REST (doctrine #4604): 0 GraphQL point, same contract as the issue legs.
        $prResult = Get-PullRequestSummary -Repo $RepositorySlug -Head $Branch -State all -MaxCount 10
    }
    return Resolve-CopilotDelivery -PrResult $prResult -Local $local -WorkRoot $WorkRoot -HeadBefore $HeadBefore
}

function Get-WorkPrompt {
    param(
        [string]$Profile,
        [hashtable]$State,
        [string]$RepositoryRoot,
        # Lane-signature (#4827 r2): the workspace leaf comes from the MAIN
        # checkout of the target repo, not from the isolated copilot worktree
        # ($RepositoryRoot here IS that worktree when CanDeliver) — a wt-copilot-*
        # leaf is not a workspace.
        [string]$MainRepositoryRoot = '',
        [psobject]$TargetIssue,
        # #622 (item 3 of the 05/11 roadmap): when work runs in a dedicated
        # copilot worktree, the dispatcher LIFTS the commit/PR ban there —
        # a branch + pull request is the only delivery path that makes the
        # run's production visible (0 PR measured over the pilot). The ban
        # stays in force on the default work root (roo-extensions checkout),
        # where an uncontrolled branch would be blast radius, not delivery.
        [bool]$CanDeliver = $false
    )

    $gitSummary = ''
    try {
        $gitSummary = (& git -C $RepositoryRoot status --short --branch 2>$null | Select-Object -First 12) -join "`n"
    } catch {
        $gitSummary = ''
    }

    if ([string]::IsNullOrWhiteSpace($gitSummary)) {
        $gitSummary = 'clean-or-unavailable'
    }

    $previousStatus = if ($State.ContainsKey('lastStatus')) { [string]$State.lastStatus } else { 'none' }
    $lastObservedPremium = if ($State.ContainsKey('lastObservedPremiumRequests')) { [string]$State.lastObservedPremiumRequests } else { 'unknown' }

    # The gate (Get-TargetIssue) already picked ONE actionable issue; the prompt must
    # work on that one, not re-select from the unfiltered seed — otherwise the premium
    # spend the gate avoids can land right back on the noise it just excluded.
    $targetIssueLine = if ($null -ne $TargetIssue) { "#$($TargetIssue.number) — $($TargetIssue.title)" } else { 'none' }
    # #4806 fix 3: the PR body must CLOSE the grain (Closes #N), not merely
    # mention it — a bare Refs leaves the issue open, so the grain stays
    # label-eligible and a later tir can pay for it again. The dispatcher-side
    # delivered gate (fix 1) keys on a MERGED PR referencing the number; the
    # Closes line is what makes the merge actually retire the grain.
    $targetIssueNumber = if ($null -ne $TargetIssue) { [int]$TargetIssue.number } else { 0 }

    # Lane-signature (#4827 review ai-01 3b, r2): the dispatcher's commit mandate
    # must carry the Lane: trailer, computed HERE from the target repo's MAIN
    # checkout workspace — after ENFORCED_SINCE an unsigned Copilot commit reddens
    # its own PR (#4783 precedent). Machine is LOWERCASED ($env:COMPUTERNAME is
    # uppercase; the guard's LANE_RE is case-sensitive).
    $laneWorkspaceRoot = if (-not [string]::IsNullOrWhiteSpace($MainRepositoryRoot)) { $MainRepositoryRoot } else { $RepositoryRoot }
    $laneMachine = "${env:COMPUTERNAME}".ToLower()
    $laneId = "${laneMachine}:$(Split-Path $laneWorkspaceRoot -Leaf)"

    $deliveryMandate = if ($CanDeliver) {
@("- After the local action, commit it on the CURRENT branch only (git add <changed files>, then git commit with a short conventional-commit subject referencing the target issue). The commit MUST carry the trailer: Lane: $laneId. It MUST be the LAST paragraph of the message, as ONE trailer block with no blank line inside it - the Lane: line together with any Co-authored-by line. Write the whole message to a file and commit with git commit -F <file>; never pass several -m flags, because a Lane: paragraph followed by a later trailer stops being a trailer and the lane-signature check rejects the commit.",
"- Then open a pull request from that branch: write the PR body to a file first, then gh pr create with a short title and --body-file <path> (never an inline body) describing the change and the issue it addresses.",
"- The PR body MUST end with a closing line for the target issue: Closes #$targetIssueNumber (not a bare Refs mention) when #$targetIssueNumber is not zero, so the merge retires the grain.",
"- Never push to, rebase onto, or mutate a default branch directly. If the pull request command fails, keep the commit and report the exact error in next_action.") -join "`n"
    } else {
        "- Do not run mutating GitHub commands. Do not create commits or pull requests."
    }

    return @"
TARGET ISSUE — work on this one and no other: $targetIssueLine
REPOSITORY ROOT: $RepositoryRoot

You are a focused repository worker for roo-extensions. The target issue has already been selected for you.

Return exactly one JSON object with these keys:
- work_summary
- issue_id
- evidence
- next_action
- risk

Constraints:
- The full response must be valid JSON only.
- No markdown.
- No code fences.
- Be concrete and repository-specific.
- Focus on useful fleet work, not acknowledgements.
- Never ask a question.
- Never mention tools, sessions, or interactive behavior in your output.
- Keep each value to one short sentence.

Execution mandate:
- Work ONLY on the target issue below. Do not re-select, assign, label, comment on, or dispatch any issue.
- Perform one concrete LOCAL repository action now (edit/add/delete in a file under the repository root).
$deliveryMandate
- Prefer the smallest useful change directly supported by the target issue's existing evidence.
- If no safe local action is possible, output a blocker with the exact reason and still include the issue_id attempted.
- evidence must mention either a changed file path or a validation command/result.

Investigation (ground your answer in real findings, not assumptions):
- Inspect only the target issue and relevant repository files; do not list or triage other open issues.
- Base work_summary and next_action on what you actually observe, so the dispatch consumes real analysis rather than producing a "ready, standing by" acknowledgement.

Context:
- Profile: $Profile
- Previous dispatcher status: $previousStatus
- Last observed premium requests: $lastObservedPremium
- Repository root: $RepositoryRoot
- Git status summary:
$gitSummary

- Target issue (selected by the actionable-issue gate — work on this one and no other):
$targetIssueLine
"@
}

# ========== CLI KNOWN-BAD GUARD (06/09, re-scoped 07/09) ==========
# The guard MECHANISM stays; the list is empty because its only entry was
# measured on ANOTHER RUNTIME than the one this script now invokes.
#
# 06/09 finding: "gh-copilot 1.0.83 refuses ALL mutations on work-prompt
# sessions server-side (Permission denied and could not request permission
# from user), reproduced 3x 05/09" -- measured through the `gh copilot`
# EXTENSION. This script called that path too, so the datum matched its call
# site. It no longer does: the invocation is the standalone `copilot` binary
# (@github/copilot on npm), which is what the -p / --allow-all-tools /
# --no-ask-user flags were written against -- the extension never had them.
#
# Firsthand on ai-01, 07/09, standalone 1.0.83, the exact shipped flags:
#   * work-prompt session (glob + 2 reads + 2 edits + `git commit` via shell):
#     ALL mutations applied, commit 8653400 present, `git status` clean, exit 0.
#   * single-file mutation probe: file written, "Changes +1 -0", exit 0.
# Zero "Permission denied" in either. Cost 4.13-8.63 credits/invocation over
# four probes -- the trivial UNCACHED prompt was the DEAREST (8.63): the ~30k
# system preamble dominates, so cadence costs more than task size.
#
# A version is known-bad only against the runtime it was measured on: re-adding
# an entry here requires a probe through THIS call site, not the extension.
$Script:KnownBadCopilotCliVersions = @()

function Get-CopilotCliVersion {
    try {
        # Real output is multi-line ("GitHub Copilot CLI 1.0.83." + advice line):
        # PS returns an array, and -match on an array filters instead of parsing
        # ($Matches stays empty) — join first, match on the scalar.
        $raw = (& copilot --version 2>$null) -join "`n"
        if ($raw -match 'CLI\s+v?(\d+\.\d+\.\d+)') {
            return $Matches[1]
        }
    } catch { }
    return ''
}

function Test-CopilotCliBlocked {
    $version = Get-CopilotCliVersion
    if ([string]::IsNullOrWhiteSpace($version)) {
        # Unparseable version (probe output changed / gh missing): proceed — the
        # remaining burn guards are the actionable-issue gate and the usage caps;
        # parking the lane on a broken probe would be a silent stall.
        Write-Log "Copilot CLI version unparseable — proceeding without the known-bad guard"
        return $false
    }
    Write-Log "Copilot CLI version: $version"
    if ($Script:KnownBadCopilotCliVersions -contains $version) {
        Write-Log "Copilot CLI $version is known-bad (server-side mutation denials) — parking run (fail-closed)"
        return $true
    }
    return $false
}

function ConvertTo-LinkVerdict {
    # Decision core of the billed-link gate (28/11, po-2027). Pure: no I/O, so the
    # Pester suite drives the SHIPPED text. The probe prints one line whose first
    # word is the verdict AND sets 0/3/4; its own doc warns that "exit 0 alone is
    # not enough to mean go". Both signals are read and the STRICTER one wins
    # (BILLED > UNKNOWN > UNBILLED), so a line/code disagreement can only park a
    # tick, never spend on an unclassified link. An ABSENT or unparseable word
    # counts as UNKNOWN: a silent probe must never read as a go.
    param(
        [string]$ProbeLine = '',
        [int]$ProbeExitCode = -1
    )
    $rank = @{ 'UNBILLED' = 0; 'UNKNOWN' = 1; 'BILLED' = 2 }
    $verdict = switch ($ProbeExitCode) {
        0 { 'UNBILLED' }
        3 { 'BILLED' }
        default { 'UNKNOWN' }
    }
    $word = 'UNKNOWN'
    if (-not [string]::IsNullOrWhiteSpace($ProbeLine)) {
        $word = (($ProbeLine.Trim() -split '\s+')[0]).ToUpperInvariant()
        if (-not $rank.ContainsKey($word)) { $word = 'UNKNOWN' }
    }
    if ($rank[$word] -gt $rank[$verdict]) { $verdict = $word }
    $detail = (($ProbeLine -split "`r?`n")[0]).Trim() -replace '^\S+\s*', ''
    if ([string]::IsNullOrWhiteSpace($detail)) { $detail = "probe-exit=$ProbeExitCode" }
    return [pscustomobject]@{ Verdict = $verdict; Detail = $detail }
}

function Get-LinkGuardVerdict {
    # Runs the probe as a CHILD process: the probe is a CLI by contract (it sets
    # exit codes 0/3/4), and a child keeps its stderr and preference quirks out
    # of this script's Stop EAP. Every failure (probe missing, crash, empty
    # answer, unclassifiable output) lands on UNKNOWN and the caller parks on
    # anything but UNBILLED - a gate that protects a budget fails closed, by
    # construction.
    param([string]$ProbePath)
    if ([string]::IsNullOrWhiteSpace($ProbePath) -or -not (Test-Path -LiteralPath $ProbePath)) {
        return [pscustomobject]@{ Verdict = 'UNKNOWN'; Detail = 'probe-missing' }
    }
    # Host: the probe's PROVEN engine is Windows PowerShell 5.1 (its WinRT
    # connectivity casts are 5.1-only, and the fleet's Keep guard has always run
    # it under powershell.exe). Off Windows - the ubuntu CI runner - that host
    # does not exist, and -ExecutionPolicy is not a pwsh argument there, so the
    # current runner's pwsh is the fallback. Never assume either one.
    $probeHost = if (Get-Command powershell.exe -ErrorAction SilentlyContinue) { 'powershell.exe' } else { Join-Path $PSHOME 'pwsh' }
    $hostArgs = @('-NoProfile')
    if ($env:OS -eq 'Windows_NT') { $hostArgs += @('-ExecutionPolicy', 'Bypass') }
    $hostArgs += @('-File', $ProbePath)
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $line = (& $probeHost @hostArgs 2>$null | Out-String).Trim()
        $code = $LASTEXITCODE
    } catch {
        return [pscustomobject]@{ Verdict = 'UNKNOWN'; Detail = "probe-failed: $($_.Exception.Message)" }
    } finally {
        $ErrorActionPreference = $prevEap
    }
    return ConvertTo-LinkVerdict -ProbeLine $line -ProbeExitCode $code
}

function Get-RepoSlug {
    # Resolve the owner/name slug from the repo's own origin remote so that
    # `gh issue ... -R` queries the queue repo regardless of the scheduler's
    # -WorkingDirectory (which is roo-extensions, not the target repo — #3641 §3).
    # Returns $null when no slug can be derived; callers then fall back to
    # cwd-based resolution (previous behavior).
    param([string]$RepositoryRoot)

    try {
        $remote = (& git -C $RepositoryRoot remote get-url origin 2>$null | Out-String).Trim()
        if ([string]::IsNullOrWhiteSpace($remote)) { return $null }
        # https://github.com/owner/repo(.git) or git@github.com:owner/repo(.git)
        if ($remote -match 'github\.com[:/]([^/]+)/([^/]+?)(\.git)?$') {
            return "{0}/{1}" -f $Matches[1], $Matches[2]
        }
        return $null
    } catch {
        return $null
    }
}

function Test-IsActionableIssue {
    param([psobject]$Issue)

    if ($null -eq $Issue) { return $false }

    $title = [string]$Issue.title
    $labels = @()
    if ($Issue.PSObject.Properties.Name -contains 'labels' -and $Issue.labels) {
        $labels = @($Issue.labels | ForEach-Object {
            if ($_ -is [string]) { $_ }
            elseif ($_.name) { [string]$_.name }
            else { [string]$_ }
        })
    }

    $labelText = ($labels -join ' ')
    $combinedText = "$title $labelText"

    # Fail closed on scheduler/coordination noise. These are operational chatter,
    # not actionable engineering tasks, and are the main source of no-op Copilot runs.
    if ($combinedText -match '(?i)stand[- ]?down|heartbeat|listener|dispatch|coordination|meta|triage|scheduler|routing|idle') {
        return $false
    }

    if ($labels -match '(?i)meta|triage|coordination|scheduler|automation') {
        return $false
    }

    return $true
}

function Get-TargetSkipMessage {
    param([string]$Reason)

    # #4766: tell the three `$null` causes of the pool path apart in the skip log.
    if ($Reason -eq 'pool-empty') {
        return "No actionable target issue (pool-empty: 0 open issues labeled copilot-target; provisioning is a coordinator action); skipping Copilot call to avoid idle premium burn"
    }
    if ($Reason -like 'none-actionable:*') {
        $n = $Reason.Substring('none-actionable:'.Length)
        return "No actionable target issue (none-actionable: $n in pool, 0 actionable); skipping Copilot call to avoid idle premium burn"
    }
    if ($Reason -eq 'pool-query-failed') {
        return "No actionable target issue (pool-query-failed: copilot-target pool query did not succeed); skipping Copilot call to avoid idle premium burn"
    }
    # #4847 : the pinned path (-IssueNumber N) fails closed the same way when
    # the issue read does not prove the target — a distinct, greppable reason.
    if ($Reason -eq 'pinned-issue-unreadable') {
        return "No actionable target issue (pinned-issue-unreadable: the configured issue could not be read or proved actionable); skipping Copilot call to avoid idle premium burn"
    }
    # #4806 fix 1: a delivered grain is never paid twice — distinct, greppable reasons.
    if ($Reason -like 'already-delivered:*') {
        $detail = $Reason.Substring('already-delivered:'.Length)
        return "Skip (already-delivered: $detail): the grain is delivered by a MERGED PR - no Copilot call, zero premium"
    }
    if ($Reason -eq 'delivered-check-failed') {
        return "Skip (delivered-check-failed): merged-PR lookup did not succeed - failing closed before any Copilot call, zero premium"
    }
    return "No actionable target issue discovered; skipping Copilot call to avoid idle premium burn"
}

function Get-TargetIssue {
    param(
        [string]$RepositoryRoot,
        [int]$PreferredIssueNumber = 0,
        # #622: explicit pool repo (owner/name). When set, the pool is queried
        # there instead of deriving the slug from $RepositoryRoot's origin.
        [string]$RepoSlug = ''
    )

    # #3641 §3: pin the queue repo explicitly. The scheduled task runs with
    # -WorkingDirectory = roo-extensions clone, so a bare `gh issue ...` would
    # query roo-extensions regardless of the lane's target repo. Deriving the
    # slug from the target repo's own origin keeps cwd irrelevant.
    $repoArgs = @()
    $repoSlug = $RepoSlug
    if ([string]::IsNullOrWhiteSpace($repoSlug)) {
        $repoSlug = Get-RepoSlug -RepositoryRoot $RepositoryRoot
    }
    if ($repoSlug) { $repoArgs = @('-R', $repoSlug) }

    if ($PreferredIssueNumber -gt 0) {
        try {
            # #4150 lot 7 : jambe REST (doctrine #4604) — champs en casse gh
            # (number/title/state/url/labels), le branchement aval ne change pas.
            $prefR = Get-IssueDetail -Repo $repoSlug -Number $PreferredIssueNumber
            $preferred = if ($prefR.Ok) { $prefR.Item } else { $null }
            if ($preferred) {
                if (-not (Test-IsActionableIssue -Issue $preferred)) {
                    return $null
                }

                return @{
                    number = [int]$preferred.number
                    title = "{0} [state={1}]" -f ([string]$preferred.title), ([string]$preferred.state)
                    url = [string]$preferred.url
                    updatedAt = ''
                }
            }

            # #4847 : the read did NOT prove the target. Get-IssueDetail returns
            # Ok=$false for EVERY failure mode of the read — 404, 403, a
            # network error, an empty output, and even a number that
            # designates a PULL REQUEST — and the actionability gate of
            # 59c91bb9 cannot be applied to an issue nobody read. The
            # fabricated target that used to stand here drove a PREMIUM
            # Copilot call (and re-checked the same grain number) on an
            # unverified issue. The POOL path is already fail-closed on the
            # very same failure (pool-query-failed); the pinned path must be
            # too, with a reason of its own so the log says why.
            $script:TargetSkipReason = 'pinned-issue-unreadable'
            return $null
        } catch {
            # Same verdict as an unreadable read: no proven target, no paid call.
            $script:TargetSkipReason = 'pinned-issue-unreadable'
            return $null
        }
    }

    try {
        # Pool semantics (06/09): the auto-pick fallback draws ONLY from issues
        # the fleet explicitly provisioned for this lane (label `copilot-target`)
        # — the c.112 "no auto-pick" recommendation made durable. An empty pool
        # returns no candidates, and the no-target gate skips fail-closed (zero
        # premium burn). The pinned -IssueNumber path above is unaffected
        # (explicit provisioning beats the pool).
        # `-label:frozen` (#3381): an issue frozen by decision leaves the pool even if provisioned.
        # Both terms live in distinct filters on purpose: gh drops --label when
        # --search is given (measured 23/09: `--label epic --search "-label:epic"`
        # returned 25 issues, not 0). REST separates them cleanly: -Labels is the
        # server-side `labels=` query param, -ExcludeLabels the client-side
        # negation `gh --search "-label:"` used to express (#4150 lot 7).
        $poolR = Get-IssueSummary -Repo $repoSlug -Labels @('copilot-target') -ExcludeLabels @('frozen') -MaxCount 25
        # unary comma: an empty pool must stay @() (not collapse to $null = query failure)
        $items = if ($poolR.Ok) { ,@($poolR.Items) } else { $null }
        if ($null -eq $items) {
            $script:TargetSkipReason = 'pool-query-failed'
            return $null
        }
        if ($items.Count -eq 0) {
            $script:TargetSkipReason = 'pool-empty'
            return $null
        }

        $candidates = @($items | Where-Object { Test-IsActionableIssue -Issue $_ })
        if ($candidates.Count -eq 0) {
            $script:TargetSkipReason = 'none-actionable:' + $items.Count
            return $null
        }

        $selected = $candidates | Sort-Object {[DateTime]$_.updatedAt} -Descending | Select-Object -First 1
        if ($null -eq $selected) {
            return $null
        }

        return @{
            number = [int]$selected.number
            title = [string]$selected.title
            url = [string]$selected.url
            updatedAt = [string]$selected.updatedAt
        }
    } catch {
        return $null
    }
}

function Initialize-CopilotWorktree {
    # #622 (item 2 of the 05/11 roadmap): the dispatcher NEVER edits a target
    # repo's main checkout — on a foreign repo that would be fatal (the host
    # lane lives there). Work lands in a per-issue worktree
    # <RepositoryRoot>/.claude/worktrees/wt-copilot-<issue> on a dedicated
    # wt/copilot-* branch, mirroring the fleet worktree lifecycle: the worktree
    # OUTLIVES the dispatch (the PR is the delivery unit), and its removal
    # belongs to the host lane (.claude/rules/worktree-lifecycle.md) — never
    # to this dispatcher.
    param(
        [string]$RepositoryRoot,
        [int]$IssueNumber
    )

    $worktreeDir = "$RepositoryRoot/.claude/worktrees/wt-copilot-$IssueNumber"
    if (Test-Path $worktreeDir) {
        # Reuse: a later dispatch on the same issue continues where the last
        # one left off (uncommitted work or an open PR branch).
        $existingBranch = (& git -C $worktreeDir branch --show-current 2>$null | Out-String).Trim()
        Write-Log "Reusing existing copilot worktree: $worktreeDir (branch $existingBranch)"
        return @{ Path = $worktreeDir; Branch = $existingBranch; Reused = $true }
    }

    $branch = "wt/copilot-$IssueNumber-" + (Get-Date -Format 'yyyyMMdd-HHmmss')

    # Base the throwaway branch on the remote default when resolvable, else on
    # origin/main, else on the current HEAD — in that order.
    $base = (& git -C $RepositoryRoot symbolic-ref -q --short refs/remotes/origin/HEAD 2>$null | Out-String).Trim()
    if ([string]::IsNullOrWhiteSpace($base)) {
        & git -C $RepositoryRoot rev-parse -q --verify origin/main 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { $base = 'origin/main' }
    }
    if ([string]::IsNullOrWhiteSpace($base)) { $base = 'HEAD' }

    # PS 5.1 + $ErrorActionPreference='Stop' (line 37) turns ANY native stderr
    # write into a TERMINATING error — `2>$null` does NOT keep it
    # non-terminating (same trap as the Phase C payload above). `git worktree
    # add` writes "Preparing worktree (new branch '...')" to stderr on a
    # SUCCESSFUL run, so the first real retargeted dispatch (#4649, po-2027
    # 11/11) created the worktree and branch, then died on the
    # NativeCommandError before any Copilot call: exit 1, no PR. Scope EAP to
    # Continue around the call so stderr stays captured output; the exit code
    # and Test-Path below remain the single success criterion.
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & git -C $RepositoryRoot worktree add $worktreeDir -b $branch $base 2>$null
        $worktreeExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    if ($worktreeExit -ne 0 -or -not (Test-Path $worktreeDir)) {
        Write-Log "Worktree creation failed in target repo (branch $branch, base $base)"
        return $null
    }

    Write-Log "Copilot worktree created: $worktreeDir (branch $branch, base $base)"
    return @{ Path = $worktreeDir; Branch = $branch; Reused = $false }
}

Write-Log "Copilot dispatcher started"
Write-Log "RepoRoot=$repoRoot"
Write-Log "BudgetProfile=$BudgetProfile SoftCap=$SoftUsageCapPercent HardCap=$HardUsageCapPercent BlockedThreshold=$MaxConsecutiveBlocked IdleThreshold=$MaxConsecutiveIdle"
Write-Log "IssueNumber=$IssueNumber EscalationCooldownMinutes=$MinEscalationIntervalMinutes MaxEscalationsPerDay=$MaxEscalationsPerDay TargetRepoSlug=$TargetRepoSlug TargetRepoPath=$TargetRepoPath"

# DryRun MUST terminate here — BEFORE the first external call of the script
# (the `copilot --version` probe below, gh target discovery, the paid
# `copilot -p` dispatch, and Save-State/Save-Report). The previous guard sat
# at the very end of the script, AFTER Invoke-PhaseCDispatch and Save-State:
# a -DryRun run burned a real premium request and rewrote the run state, then
# logged "no external actions" — the log asserted the opposite of what the
# run had just done (qualified 08/09, coordinator dispatch). What DryRun
# still legitimately does before this point is the local init trace only:
# the log/report/state directories are created and the startup lines above
# are written. Nothing else runs, nothing else is written.
if ($DryRun) {
    Write-Log "DryRun mode: exiting before any CLI call (no copilot, no gh, no state write)"
    exit 0
}

# Billed-link park (28/11, po-2027): the 12h tick used to start whatever the link
# was, and one Copilot run is unbounded in volume (shim download, git work,
# pushes). The 2026-10-26 leak is the measured counter-example: a task that
# relaunches heavy work without asking about the link IS the leak. Same contract
# as the CLI park below - exit BEFORE any external call and write no run state
# (a parked lane is not an idle streak, so it must not feed the escalation
# counter). Fail-closed: BILLED and UNKNOWN both park, and the log line names the
# verdict on every tick, so a seat stuck on a broken probe stays visible instead
# of silently starving the Copilot mandate.
$linkProbePath = Join-Path (Join-Path (Split-Path -Parent $scriptDir) 'monitoring') 'test-link-billed.ps1'
$linkVerdict = Get-LinkGuardVerdict -ProbePath $linkProbePath
if ($linkVerdict.Verdict -ne 'UNBILLED') {
    Write-Log "Dispatcher parked this tick - link $($linkVerdict.Verdict) ($($linkVerdict.Detail)): no Copilot call, no download, no premium. Heavy work waits for an unmetered link."
    exit 0
}
Write-Log "Link guard: UNBILLED ($($linkVerdict.Detail))"

# Known-bad CLI park: exit BEFORE any Copilot call, without touching the run
# state (a parked lane is not an idle streak — no escalation accounting).
if (Test-CopilotCliBlocked) {
    Write-Log "Dispatcher parked this tick — no Copilot call, no premium burned."
    exit 0
}

$usagePercent = Get-PremiumUsagePercent
if ($usagePercent -ge 0) {
    Write-Log "PremiumUsagePercent=$usagePercent"
} else {
    Write-Log "PremiumUsagePercent=unknown (no telemetry configured)"
}

$effectiveProfile = Resolve-EffectiveProfile -RequestedProfile $BudgetProfile -UsagePercent $usagePercent
if ($effectiveProfile -ne $BudgetProfile) {
    Write-Log "Budget guard active: profile downgraded to $effectiveProfile"
}

$copilotConfigCandidates = @(
    (Join-Path $env:APPDATA "Code\User\mcp.json"),
    (Join-Path $HOME ".copilot\mcp-config.json")
)
$copilotConfig = $null
$copilotConfig = $copilotConfigCandidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
$status = "idle"
if ($copilotConfig) {
    Write-Log "Found Copilot MCP config: $copilotConfig"
} else {
    Write-Log "Copilot MCP config missing: checked $($copilotConfigCandidates -join ', ')"
    $status = "blocked"
}

$state = Load-State

# #622 harness-change (directive user 05/11): resolve the queue repo and the
# work root. Default (no retarget pair) has NO work root at all — Copilot
# never runs without a delivery geometry (#4669): local mode used to run it
# in this checkout with delivery banned, burning premium for work that could
# never land in a PR. With an explicit target, the issue pool moves to the
# target repo and work moves to a per-issue worktree of its local clone,
# with delivery (branch + PR) unlocked inside that worktree only.
$queueRepoRoot = $repoRoot
$queueSlug = ''
# NIT 2 (ai-01 approve review): $workRoot/$copilotWt are only assigned when a
# target issue is found; the state bookkeeping below reads them on EVERY exit
# path (early guard blocks, missing copilot config, idle no-issue). Initialize
# both so no path reads an undefined variable.
$workRoot = $null
$copilotWt = $null
if (-not [string]::IsNullOrWhiteSpace($TargetRepoSlug)) {
    if ([string]::IsNullOrWhiteSpace($TargetRepoPath) -or -not (Test-Path $TargetRepoPath)) {
        Write-Log "TargetRepoSlug '$TargetRepoSlug' given without a usable -TargetRepoPath - blocking before any Copilot call (fail-closed, zero premium burn)"
        $status = 'blocked'
    } else {
        $queueSlug = $TargetRepoSlug
        $queueRepoRoot = $TargetRepoPath
        Write-Log "Retargeted: queue+work repo $queueSlug (clone $TargetRepoPath)"
    }
} elseif (-not [string]::IsNullOrWhiteSpace($TargetRepoPath)) {
    # Review point 2 (ai-01, 10/11): the guard used to protect only one half of
    # the pair — a -TargetRepoPath without -TargetRepoSlug was silently
    # ignored and the dispatcher fell back to roo-extensions while the caller
    # believed it had retargeted. Fail closed in both directions: the pair is
    # required together.
    Write-Log "-TargetRepoPath '$TargetRepoPath' given without -TargetRepoSlug - blocking before any Copilot call (the pair is required together, fail-closed)"
    $status = 'blocked'
}

$dispatch = $null
$delivery = $null
if ($status -ne 'blocked') {
    $script:TargetSkipReason = $null
    $targetIssue = Get-TargetIssue -RepositoryRoot $queueRepoRoot -PreferredIssueNumber $IssueNumber -RepoSlug $queueSlug
    if ($null -eq $targetIssue) {
        Write-Log (Get-TargetSkipMessage -Reason $script:TargetSkipReason)
        $status = 'idle'
        $dispatch = @{
            status = 'idle'
            exitCode = 0
            premiumRequests = 0.0
            output = @('Skipped: no actionable issue')
            error = ''
            report = ''
            repositoryChanges = $false
        }
    } else {
        # #622 item 2: on a foreign repo, work NEVER lands in the main checkout
        # (the host lane lives there) — an isolated worktree or nothing.
        $workRoot = $repoRoot
        $canDeliver = $false
        if ($queueRepoRoot -ne $repoRoot) {
            $copilotWt = Initialize-CopilotWorktree -RepositoryRoot $queueRepoRoot -IssueNumber ([int]$targetIssue.number)
            if ($null -eq $copilotWt) {
                Write-Log "Blocking: isolated worktree unavailable, and the main checkout of a foreign repo is off-limits - no Copilot call"
                $status = 'blocked'
            } else {
                $workRoot = $copilotWt.Path
                $canDeliver = $true
                Write-Log "Work root (isolated worktree): $workRoot"
            }
        }
        # #4669: Copilot never runs without a delivery geometry. Local mode
        # (no -TargetRepoSlug/-TargetRepoPath) falls through with $workRoot =
        # the MAIN CHECKOUT of the host lane and CanDeliver=false — measured
        # on po-2025: uncommitted edits left in the checkout, ~20 premium
        # requests per run, zero PR. The main checkout of the host lane is
        # never a Copilot work root: skip at zero premium cost and surface the
        # misconfiguration as a blocked run (escalation fires on repeat).
        if (-not $canDeliver -and $status -ne 'blocked') {
            Write-Log "Skipped: no delivery geometry (set -TargetRepoSlug/-TargetRepoPath) - no Copilot call"
            $status = 'blocked'
        }

        # #4806 fix 1: a delivered grain is never paid twice. Sitting AFTER the
        # #4669 geometry guard and BEFORE Invoke-PhaseCDispatch — the only paid
        # call in this script. A MERGED PR already referencing this grain number
        # (word boundary, title or body) means the work is live: skip at zero
        # premium and say so on the issue, so a human reading the grain sees why
        # the dispatcher stopped touching it. Fail closed: if the merged-PR
        # lookup itself fails, block rather than pay on an unverifiable grain.
        # Empty $queueSlug (local mode) never reaches here past the geometry
        # guard — and the check is skipped rather than crashed: Get-PullRequestSummary
        # rejects an empty -Repo (binding exception, measured in the #4669
        # positive control), and a deliverable geometry always sets the slug.
        if ($status -ne 'blocked' -and $null -eq $dispatch -and -not [string]::IsNullOrWhiteSpace($queueSlug)) {
            $deliveredCheck = Test-GrainAlreadyDelivered -RepoSlug $queueSlug -IssueNumber ([int]$targetIssue.number)
            if (-not $deliveredCheck.Ok) {
                Write-Log (Get-TargetSkipMessage -Reason 'delivered-check-failed')
                $status = 'idle'
                $dispatch = @{
                    status = 'idle'
                    exitCode = 0
                    premiumRequests = 0.0
                    output = @('Skipped: delivered-check-failed')
                    error = ''
                    report = ''
                    repositoryChanges = $false
                }
            } elseif ($null -ne $deliveredCheck.Pr) {
                Write-Log (Get-TargetSkipMessage -Reason ("already-delivered:#$($targetIssue.number):PR#$($deliveredCheck.Pr.Number)"))
                $commentOk = Invoke-CopilotIssueComment -RepoSlug $queueSlug -IssueNumber ([int]$targetIssue.number) -Body "[COPILOT-DISPATCHER] Grain already delivered by MERGED PR #$($deliveredCheck.Pr.Number) ($($deliveredCheck.Pr.Url)) - skipping at zero premium. Re-provisioning is a coordinator action."
                if (-not $commentOk.Ok) {
                    Write-Log "already-delivered notice comment failed (exit $($commentOk.ExitCode)) - skip stands, the gate is the log line"
                }
                $status = 'idle'
                $dispatch = @{
                    status = 'idle'
                    exitCode = 0
                    premiumRequests = 0.0
                    output = @("Skipped: already-delivered by PR #$($deliveredCheck.Pr.Number)")
                    error = ''
                    report = ''
                    repositoryChanges = $false
                }
            }
        }

        if ($status -ne 'blocked' -and $null -eq $dispatch) {
            $workPrompt = Get-WorkPrompt -Profile $effectiveProfile -State $state -RepositoryRoot $workRoot -MainRepositoryRoot $queueRepoRoot -TargetIssue $targetIssue -CanDeliver $canDeliver
            # The prompt file MUST live inside the work root: Copilot's sandbox
            # refuses any read outside its working directory without an
            # interactive approval, and the CLI's working directory IS the work
            # root. The first retargeted dispatch on merged #4652 code (18:37Z
            # run, #4649) wrote the pointer under the dispatcher repo and
            # Copilot answered "path is outside the working directory ...
            # Permission denied, no one to approve" — 17 premium requests
            # burned, zero work. Passing no -PromptRepositoryRoot makes Phase C
            # default the prompt root to $RepositoryRoot (the work root here,
            # the dispatcher repo itself in local mode); outputs/ is
            # gitignored, so the file never pollutes Copilot's commit.
            $dispatch = Invoke-PhaseCDispatch -Profile $effectiveProfile -RepositoryRoot $workRoot -Prompt $workPrompt -DetectHeadMoves:$canDeliver
            $status = [string]$dispatch.status
            if ($dispatch.exitCode -eq 0) {
                Write-Log "Phase C execution success (exit=0)"
                # Mandate 16/11 (fiabilisation) + review #4791 (ai-01): exit 0
                # only proves the CLI answered, and the verification must NOT
                # stay behind the $isIdleLike text heuristic — a committing
                # pass whose output matches "standing by" would skip it
                # entirely and record the contradictory reason "exit 0
                # without repository change" while HEAD had moved. Verify on
                # GEOMETRY alone; the outcome decides, and delivery evidence
                # can RAISE the status to active even when the text read idle.
                if ($canDeliver -and $copilotWt -and -not [string]::IsNullOrWhiteSpace([string]$copilotWt.Branch)) {
                    $delivery = Get-CopilotDeliveryState -RepositorySlug $queueSlug -WorkRoot $workRoot -Branch ([string]$copilotWt.Branch) -HeadBefore ([string]$dispatch.headBefore)
                    $prLabel = if ($delivery.PrUrl) { "PR #$($delivery.PrNumber) state=$($delivery.PrState) $($delivery.PrUrl)" } else { 'no PR' }
                    Write-Log ("Delivery: outcome={0}; {1}; branch={2}; head={3}; commits-ahead-of-base={4}; commits-ahead-of-pr={5}; {6}" -f $delivery.Outcome, $prLabel, [string]$copilotWt.Branch, $delivery.HeadSha, $delivery.CommitCount, $delivery.CommitsAheadOfPr, $delivery.Reason)
                    switch ($delivery.Outcome) {
                        'delivered' { $status = 'active' }
                        'no-production' {
                            # #4806 fix 2: a paid call that produced nothing retires
                            # the grain (single copilot-target DELETE + reason
                            # comment) so the next tir cannot re-pay it — the
                            # measured loop was wt-copilot-4766 reused, PR #4783
                            # relic, ~19 premium per tir. Re-provisioning is a
                            # coordinator action, never a dispatcher loop.
                            $retireR = Remove-CopilotTargetLabel -RepoSlug $queueSlug -IssueNumber ([int]$targetIssue.number) -Reason ([string]$delivery.Reason)
                            if (-not $retireR.Ok) {
                                Write-Log "copilot-target retirement failed ($($retireR.Error)) - pool still holds the grain, coordinator attention needed"
                            }
                            $status = 'idle'
                        }
                        default { $status = 'blocked' }
                    }
                } else {
                    # Unreachable while the #4669/#622 gates hold (Phase C only
                    # runs with an isolated worktree); if they ever don't, an
                    # exit-0 run without a worktree/branch has no verifiable
                    # delivery — never report it as active.
                    $delivery = @{ Outcome = 'unverified'; Reason = 'exit 0 without an isolated worktree/branch'; PrNumber = 0; PrUrl = ''; PrState = ''; HeadSha = ''; CommitCount = -1; CommitsAheadOfPr = -1 }
                    $status = 'blocked'
                    Write-Log "Delivery unverified: exit 0 without an isolated delivery worktree/branch"
                }
                if ($dispatch.premiumRequests -ge 0) {
                    Write-Log "Observed Copilot premium requests: $($dispatch.premiumRequests)"
                } else {
                    Write-Log "Copilot output did not expose premium usage metric"
                }
                Save-Report -Content $dispatch.report
            } else {
                Write-Log "Phase C execution failed (exit=$($dispatch.exitCode))"
                if ($dispatch.error) {
                    Write-Log "Dispatch error: $($dispatch.error)"
                }
                if ($dispatch.output.Count -gt 0) {
                    $tailLines = $dispatch.output | Select-Object -Last 6
                    foreach ($line in $tailLines) {
                        Write-Log "Dispatch output: $line"
                    }
                }
            }
        }
    }
}
Write-Log "GitHub issue comment channel disabled for scheduled routine runs"

if ($status -eq "blocked") {
    $state.consecutiveBlocked = [int]$state.consecutiveBlocked + 1
    $state.consecutiveIdle = 0
} elseif ($status -eq 'active') {
    $state.consecutiveIdle = 0
    $state.consecutiveBlocked = 0
} else {
    $state.consecutiveIdle = [int]$state.consecutiveIdle + 1
    $state.consecutiveBlocked = 0
}

$target = Resolve-EscalationTarget -Status $status -State $state -EffectiveProfile $effectiveProfile
if ($target -ne 'none' -and -not (Test-EscalationAllowed -State $state)) {
    Write-Log "Escalation suppressed by guardrails"
    $target = 'none'
}

$state.lastStatus = $status
$state.lastEscalation = $target
$state.lastRequestedProfile = $BudgetProfile
$state.lastEffectiveProfile = $effectiveProfile
$state.lastPremiumUsagePercent = $usagePercent
if ($IssueNumber -gt 0) {
    $state.lastIssueNumber = $IssueNumber
}
if ($dispatch) {
    $state.lastDispatchStatus = [string]$dispatch.status
    $state.lastDispatchExitCode = [int]$dispatch.exitCode
    if ($dispatch.premiumRequests -ge 0) {
        $state.lastObservedPremiumRequests = [double]$dispatch.premiumRequests
    }
    if (-not [string]::IsNullOrWhiteSpace($dispatch.report)) {
        $state.lastReportFile = $reportFile
    }
}
if ($targetIssue) {
    $state.lastTargetIssueNumber = [int]$targetIssue.number
    $state.lastTargetIssueTitle = [string]$targetIssue.title
}

# #622: record where work landed so the host lane can find the worktree and
# the branch its PR should come from.
$state.lastTargetRepoSlug = $queueSlug
if ($workRoot -and $workRoot -ne $repoRoot) {
    $state.lastWorktreePath = $workRoot
}
if ($copilotWt -and $copilotWt.Branch) {
    $state.lastWorkBranch = $copilotWt.Branch
}

# Mandate 16/11: the last run's terminal delivery state, rewritten every run —
# a PR (URL + state) or a named non-delivery. Never implied by exit 0.
if ($delivery) {
    $state.lastDeliveryOutcome = [string]$delivery.Outcome
    $state.lastDeliveryReason = [string]$delivery.Reason
    $state.lastDeliveryPrUrl = [string]$delivery.PrUrl
    $state.lastDeliveryPrState = [string]$delivery.PrState
    $state.lastDeliveryHeadSha = [string]$delivery.HeadSha
    $state.lastDeliveryCommitCount = [int]$delivery.CommitCount
} elseif ($dispatch -and [int]$dispatch.exitCode -ne 0) {
    $state.lastDeliveryOutcome = 'phase-c-failed'
    $state.lastDeliveryReason = "Phase C exit $($dispatch.exitCode)"
    $state.lastDeliveryPrUrl = ''
    $state.lastDeliveryPrState = ''
    $state.lastDeliveryHeadSha = ''
    $state.lastDeliveryCommitCount = -1
} else {
    $state.lastDeliveryOutcome = 'not-attempted'
    $state.lastDeliveryReason = 'this run made no Phase C delivery attempt'
    $state.lastDeliveryPrUrl = ''
    $state.lastDeliveryPrState = ''
    $state.lastDeliveryHeadSha = ''
    $state.lastDeliveryCommitCount = -1
}

if ($target -ne 'none') {
    Register-Escalation -State $state
    Write-Log "Escalation requested: $target"
} else {
    Write-Log "No escalation required"
}

Save-State -State $state

# No late DryRun guard here anymore: the early exit above is the single
# DryRun path. A guard placed after Invoke-PhaseCDispatch/Save-State was
# structurally unable to keep its "no external actions" promise.

if ($status -eq 'active') {
    Write-Log "Phase C fallback complete (real Copilot request executed)."
} elseif ($status -eq 'blocked') {
    Write-Log "Phase C fallback blocked (check copilot auth/runtime)."
} else {
    Write-Log "Phase C fallback ended idle."
}
