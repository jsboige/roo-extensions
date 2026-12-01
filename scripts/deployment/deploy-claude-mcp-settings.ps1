# Deploy-ClaudeMcpSettings.ps1
# Deploys MCP servers to Claude Code ~/.claude.json (user scope)
#
# IMPORTANT: Claude Code MCP servers go in ~/.claude.json (user scope),
# NOT in ~/.claude/settings.json (which is for env/permissions/model only).
# See: https://code.claude.com/docs/en/settings#what-uses-scopes
#
# MCPs read their own .env / config files for credentials.
# This script only sets command/args/cwd — no secrets.
#
# Usage:
#   .\deploy-claude-mcp-settings.ps1 [-MachineId <hostname>] [-WhatIf | -DryRun]
#
# Issue: #569, #597 - Claude Code MCP scopes
#        #4149 F1 — playwright + searxng installed once per seat under
#        ~/.claude/mcp-runtimes and launched `node <entry>` directly (no npx
#        chain: 4 processes/session -> 1). Logic in mcp-runtime.lib.ps1.
#
# Strict binding (FRICTION myia-po-2023, 14/11): without [CmdletBinding()] an
# unknown parameter lands silently in $args, so `-DryRun` ran the REAL deploy.
# An unknown parameter now fails before any side effect, and -DryRun (the name
# the other deployers of this repo use) is an alias of -WhatIf.

[CmdletBinding()]
param(
    [string]$MachineId = $env:COMPUTERNAME.ToLower(),
    [Alias('DryRun')]
    [switch]$WhatIf
)

$ErrorActionPreference = "Stop"

# The lib is dot-sourced HERE, ahead of the paths below, because $RepoRoot is
# resolved through Resolve-DeployRepoRoot — and the runtimes section further
# down uses the same file. (#4149)

. (Join-Path $PSScriptRoot "mcp-runtime.lib.ps1")

# Paths
# win-cli quit the managed set (ai-01 arbitration 2026-10-29T01:16Z): the entry,
# its $WinCliPath and its existence guard are gone. A seat that still carries a
# win-cli entry in ~/.claude.json KEEPS it (the merge only upserts managed
# servers); the F1 census lists the seats that still do.
# $RepoRoot starts from this script's location, then Resolve-DeployRepoRoot
# redirects it to the MAIN checkout when the deploy was launched from a linked
# worktree — a worktree path written into ~/.claude.json outlives the worktree
# and leaves the seat without an RSM (#4149).
$RepoRoot = Resolve-DeployRepoRoot -RepoRoot (Get-Item "$PSScriptRoot\..\..").FullName
$RooStatePath = "$RepoRoot\mcps\internal\servers\roo-state-manager\mcp-wrapper.cjs"
$RooStateCwd = "$RepoRoot\mcps\internal\servers\roo-state-manager\"
$ClaudeJsonPath = "$env:USERPROFILE\.claude.json"
$SettingsPath = "$env:USERPROFILE\.claude\settings.json"

# Validate paths
if (-not (Test-Path $RooStatePath)) {
    Write-Error "roo-state-manager not found at: $RooStatePath"
    exit 1
}

# --- Read ~/.claude.json BEFORE building the config (#4149 F1): the searxng
# takeover must copy the live entry's per-seat fields (env with auth,
# alwaysAllow, disabled), and the merge below needs the existing map anyway.

Write-Host "`n=== Claude Code MCP Deployment ===" -ForegroundColor Cyan
Write-Host "Machine: $MachineId" -ForegroundColor Cyan
Write-Host "Target:  $ClaudeJsonPath (user scope)" -ForegroundColor Cyan

if (Test-Path $ClaudeJsonPath) {
    $ClaudeJsonRaw = [System.IO.File]::ReadAllText($ClaudeJsonPath, [System.Text.UTF8Encoding]::new($false))
    # Case-sensitive read (#4149): `| ConvertFrom-Json` builds a PSObject, whose
    # member table cannot hold two keys differing only by case — and this file
    # routinely has them (`projects` keys are recorder paths, and Claude Code
    # stores G:/… and g:/… for the same folder when VS Code reports the drive
    # letter in the other case; measured myia-ai-01 30/11, one such pair). The
    # parse threw before anything was written. The document now lives in a
    # dictionary (see mcp-runtime.lib.ps1), so key access below is $Doc['key'].
    $ClaudeJson = ConvertFrom-JsonToDictionary -Json $ClaudeJsonRaw
} else {
    Write-Error "~/.claude.json not found. Claude Code must be initialized first (run 'claude' once)."
    exit 1
}

# --- MCP runtimes: install once per seat, launch with node directly (#4149 F1) ---
# Versions pinned exactly as measured in the fleet npx cache (po-2027, 28/10):
# @playwright/mcp 0.0.83 (bin cli.js), mcp-searxng 2.9.0 (bin dist/cli.js).
# Bump = edit the table; the bin is re-read from each package manifest.
# (mcp-runtime.lib.ps1 is dot-sourced above, ahead of the $RepoRoot resolution.)

$RuntimesRoot = "$env:USERPROFILE\.claude\mcp-runtimes"

$RuntimeSpecs = @(
    @{ Name = 'playwright'; Package = '@playwright/mcp'; Version = '0.0.83'; BinHint = 'cli.js' },
    @{ Name = 'searxng';    Package = 'mcp-searxng';    Version = '2.9.0';  BinHint = 'dist/cli.js' }
)

$Entries = @{}
foreach ($Spec in $RuntimeSpecs) {
    try {
        $Entries[$Spec.Name] = Resolve-McpRuntimeEntry -Root $RuntimesRoot -Spec $Spec -WhatIf:$WhatIf
    } catch {
        Write-Error $_.Exception.Message
        exit 1
    }
}

# --- Build MCP servers config (no credentials — MCPs load their own .env) ---

$ExistingSearxng = $null
$ExistingRooState = $null
if ($ClaudeJson.ContainsKey('mcpServers')) {
    foreach ($Entry in Get-JsonMapEntries -Map $ClaudeJson['mcpServers']) {
        # -eq is case-insensitive in PowerShell, same match the old
        # PSObject-property lookup gave.
        if ($Entry.Name -eq 'searxng') {
            $ExistingSearxng = $Entry.Value
            Write-Host "[TAKEOVER] searxng joins the managed set; per-seat env/alwaysAllow preserved from the live entry (#4149 F1)" -ForegroundColor DarkGray
        }
        if ($Entry.Name -eq 'roo-state-manager') {
            $ExistingRooState = $Entry.Value
            Write-Host "[TAKEOVER] roo-state-manager: launcher replaced, per-seat fields (env, alwaysAllow, ...) preserved from the live entry (#4149)" -ForegroundColor DarkGray
        }
    }
}
$SearxngConfig = New-SearxngTakeoverConfig -EntryPath $Entries['searxng'] -ExistingEntry $ExistingSearxng

$McpServers = @{
    "roo-state-manager" = New-RooStateManagerTakeoverConfig -EntryPath $RooStatePath -Cwd $RooStateCwd -ExistingEntry $ExistingRooState
    "playwright" = @{
        command = "node"
        args = @($Entries['playwright'])
    }
    "searxng" = $SearxngConfig
}

# --- Update ~/.claude.json (user scope - MCP servers only) ---

# Upsert the managed servers INTO the existing map. A blind assignment here
# replaced the whole object: on a seat carrying five registrations, deploying
# these three deleted the other two (#3411 keeps the global sk-agent entry
# load-bearing — measure 24/10 po-2028: sk-agent, searxng and jupyter-papermill
# would have vanished on the next run). Managed set is now THREE (#4149 F1 adds
# searxng with its per-seat fields taken over, see above; win-cli removed by the
# ai-01 arbitration of 2026-10-29T01:16Z); the unmanaged survivors this merge
# protects remain sk-agent and jupyter-papermill.
$MergedServers = @{}
if ($ClaudeJson.ContainsKey('mcpServers')) {
    foreach ($Entry in Get-JsonMapEntries -Map $ClaudeJson['mcpServers']) {
        $MergedServers[$Entry.Name] = $Entry.Value
    }
}
foreach ($name in $McpServers.Keys) {
    $MergedServers[$name] = $McpServers[$name]
}
$ClaudeJson['mcpServers'] = $MergedServers

# Use -Depth 10 to preserve array structure for args (PowerShell 5.1+)
$OutputJson = $ClaudeJson | ConvertTo-Json -Depth 10

if ($WhatIf) {
    Write-Host "`n[WHATIF] Would write mcpServers to: $ClaudeJsonPath" -ForegroundColor Cyan
    Write-Host "[WHATIF] Managed: $($McpServers.Keys -join ', ')" -ForegroundColor Cyan
    Write-Host "[WHATIF] Merged (preserved + managed): $($MergedServers.Keys -join ', ')" -ForegroundColor Cyan
    Write-Host "`n[WHATIF] mcpServers content:" -ForegroundColor Cyan
    Write-Host ($MergedServers | ConvertTo-Json -Depth 10)
    exit 0
}

# Backup
$BackupPath = "$ClaudeJsonPath.backup-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
Copy-Item $ClaudeJsonPath $BackupPath
Write-Host "[BACKUP] Created: $BackupPath" -ForegroundColor Green

# Write (UTF-8 no BOM)
[System.IO.File]::WriteAllText($ClaudeJsonPath, $OutputJson, [System.Text.UTF8Encoding]::new($false))
Write-Host "[SUCCESS] mcpServers deployed to $ClaudeJsonPath" -ForegroundColor Green
Write-Host "[MCPs] $($McpServers.Keys -join ', ')" -ForegroundColor Green

# --- Ensure settings.json has correct env (separate scope) ---

if (Test-Path $SettingsPath) {
    $SettingsRaw = [System.IO.File]::ReadAllText($SettingsPath, [System.Text.UTF8Encoding]::new($false))
    # Deliberately NOT ConvertFrom-JsonToDictionary (#4149 decision): the
    # throw needs two keys differing only by case, and settings.json has no
    # path-derived key map — measured myia-ai-01 30/11: zero such pair, while
    # ~/.claude.json had one. Its keys are a fixed vocabulary, plus `env` whose
    # four guards below RELY on the PSObject's case-insensitive member lookup
    # to recognise a hand-tuned value (`mcp_timeout` = a `MCP_TIMEOUT`) and
    # preserve it instead of shadowing it; a dictionary read would make each of
    # those look absent and overwrite the machine's choice. Same-API failure,
    # different input shape — and the blast radius here is bounded: .claude.json
    # is already written and backed up when this block runs.
    $Settings = $SettingsRaw | ConvertFrom-Json

    $Changed = $false

    # Remove stale mcpServers from settings.json if present (#597)
    if ($Settings.PSObject.Properties['mcpServers']) {
        $Settings.PSObject.Properties.Remove('mcpServers')
        Write-Host "[FIX] Removed stale mcpServers from settings.json (wrong scope)" -ForegroundColor Yellow
        $Changed = $true
    }

    # Ensure compact settings (#502 baseline, #2173 model-aware defaults)
    # settings.json is the ONE place the compaction window is decided (user 2026-08-22).
    # Nothing overrides it at runtime any more: spawn-claude.ps1, start-claude-worker.ps1
    # and start-claude-executor.ps1 used to set these env vars unconditionally before each
    # `claude -p`, which clamped every spawned session below the configured window. Those
    # overrides were removed; a manual `claude -p` and a spawned one now behave identically.
    if (-not $Settings.PSObject.Properties['env']) {
        $Settings | Add-Member -NotePropertyName 'env' -NotePropertyValue @{}
    }
    # Guard: preserve a deliberate HIGHER threshold (e.g. ai-01 user override =99, 2026-06-01).
    # 90 is the fleet default; >=90 means "compact later" = always safe. Only correct a
    # missing value or a dangerously-low one (<90, e.g. the 50/75 that caused boucle #502).
    # A non-numeric value (e.g. "90%" typed by hand) can be neither classified nor trusted:
    # warn and preserve -- the old [int] cast threw under $ErrorActionPreference=Stop and
    # aborted the whole run BEFORE the window/MCP_TOOL_TIMEOUT/MCP_TIMEOUT fixes below
    # (same class as the MCP_TIMEOUT floor guard; Hermes review of #4331).
    $currentPct = $Settings.env.CLAUDE_AUTOCOMPACT_PCT_OVERRIDE
    $pctParsed = [int]0
    if (-not $currentPct -or ([int]::TryParse([string]$currentPct, [ref]$pctParsed) -and $pctParsed -lt 90)) {
        $Settings.env | Add-Member -NotePropertyName 'CLAUDE_AUTOCOMPACT_PCT_OVERRIDE' -NotePropertyValue "90" -Force
        Write-Host "[FIX] CLAUDE_AUTOCOMPACT_PCT_OVERRIDE set to 90 in settings.json (#2173)" -ForegroundColor Yellow
        $Changed = $true
    } elseif ($currentPct -and -not [int]::TryParse([string]$currentPct, [ref]$pctParsed)) {
        Write-Host "[WARN] CLAUDE_AUTOCOMPACT_PCT_OVERRIDE = $currentPct non-numeric; preserved as configured" -ForegroundColor Yellow
    }
    # Guard: fill an ABSENT window only -- never rewrite a configured one.
    # This guard used to be asymmetric with the threshold guard above: the threshold was
    # protected against a downgrade (`< 90` only), while the window was force-reset to
    # 200000 whenever it differed. One run therefore silently demoted a machine tuned to
    # 280k/310k back to 200k while leaving its percentage intact -- a regression that looked
    # clean because the visible half was preserved. Unlike a LOW percentage (boucle #502),
    # a LARGE window is never dangerous, so there is no floor to enforce here: absence is
    # the only condition worth correcting.
    if (-not $Settings.env.CLAUDE_CODE_AUTO_COMPACT_WINDOW) {
        $Settings.env | Add-Member -NotePropertyName 'CLAUDE_CODE_AUTO_COMPACT_WINDOW' -NotePropertyValue "200000" -Force
        Write-Host "[FIX] CLAUDE_CODE_AUTO_COMPACT_WINDOW absent -> set to 200000 in settings.json" -ForegroundColor Yellow
        $Changed = $true
    } else {
        Write-Host "[KEEP] CLAUDE_CODE_AUTO_COMPACT_WINDOW = $($Settings.env.CLAUDE_CODE_AUTO_COMPACT_WINDOW) (configured, preserved)" -ForegroundColor DarkGray
    }
    # MCP tool-call timeout (#2402 follow-up). Unset → Claude Code default ~180s strangles
    # dashboard auto-condensation (budgeted 720s in dashboard.ts) → append-hang fleet-wide.
    # 900s > 720s budget gives headroom. Applies to interactive sessions (spawn scripts set
    # this at runtime for scheduled workers).
    if ($Settings.env.MCP_TOOL_TIMEOUT -ne "900000") {
        $Settings.env | Add-Member -NotePropertyName 'MCP_TOOL_TIMEOUT' -NotePropertyValue "900000" -Force
        Write-Host "[FIX] MCP_TOOL_TIMEOUT set to 900000 in settings.json (#2402 condensation headroom)" -ForegroundColor Yellow
        $Changed = $true
    }

    # MCP *startup* timeout (#3411). Distinct from MCP_TOOL_TIMEOUT above: this one bounds
    # the initialize handshake. Unset -> Claude Code default 30s, while sk-agent cold start
    # measures 10-28 s across the fleet (po-2024 10.4 s, web1 13.0-23.8 s, web2 28.2 s) and
    # exceeds 30 s when several servers start at once -> the server is dropped with
    # CONNECT_TIMEOUT at every session start (#4289). PROJECT_MEMORY
    # documents 300000 for sk-agent; no deploy step ever wrote it, so the value only existed
    # where someone set it by hand. Absent-only, like the window guard above: a machine that
    # deliberately tuned its own value keeps it (WARN if lower than the documented floor).
    if (-not $Settings.env.MCP_TIMEOUT) {
        $Settings.env | Add-Member -NotePropertyName 'MCP_TIMEOUT' -NotePropertyValue "300000" -Force
        Write-Host "[FIX] MCP_TIMEOUT absent -> set to 300000 in settings.json (#3411 sk-agent start)" -ForegroundColor Yellow
        $Changed = $true
    } else {
        # #3411 follow-up (web1 review): a non-numeric value ("5m", "300s", a
        # hand-mangled entry) must NOT throw here — under
        # $ErrorActionPreference = 'Stop' that aborted the WHOLE deployment, and
        # the PCT/WINDOW/MCP_TOOL_TIMEOUT fixes of the same run were lost over a
        # cosmetic line. Unparsable is treated like "below floor": warn and keep
        # the machine's value.
        $ConfiguredTimeout = [int64]0
        if ([int64]::TryParse([string]$Settings.env.MCP_TIMEOUT, [ref]$ConfiguredTimeout) -and $ConfiguredTimeout -ge 300000) {
            Write-Host "[KEEP] MCP_TIMEOUT = $($Settings.env.MCP_TIMEOUT) (configured, preserved)" -ForegroundColor DarkGray
        } else {
            Write-Host "[WARN] MCP_TIMEOUT = $($Settings.env.MCP_TIMEOUT) < 300000 or non-numeric (documented sk-agent floor); preserved as configured" -ForegroundColor Yellow
        }
    }

    if ($Changed) {
        $SettingsJson = $Settings | ConvertTo-Json -Depth 10
        [System.IO.File]::WriteAllText($SettingsPath, $SettingsJson, [System.Text.UTF8Encoding]::new($false))
        Write-Host "[SUCCESS] settings.json updated (env only, no MCPs)" -ForegroundColor Green
    } else {
        Write-Host "[OK] settings.json already correct" -ForegroundColor Green
    }
}

Write-Host "`nNext steps:" -ForegroundColor Yellow
Write-Host "  1. Restart VS Code to load MCP servers"
Write-Host "  2. Verify with: conversation_browser(action='current')"
Write-Host "  3. Check #597 checklist on GitHub"
