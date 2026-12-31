<#
.SYNOPSIS
    Event-driven dashboard listener using FileSystemWatcher (#2004, Epic #1997).

.DESCRIPTION
    Replaces poll-dashboard.ps1 polling with push-based detection.
    Monitors GDrive dashboards directory for file changes via FileSystemWatcher.

    When a workspace dashboard changes:
    1. Debounces 10 seconds (anti-GDrive rafales)
    2. Reads changed dashboard, parses intercom messages
    3. Checks for actionable tags ([WAKE-CLAUDE] by default — Phase 1)
    4. Resolves the workspace's on-disk path (so claude -p starts in the right CWD)
    5. If tag found AND path resolved AND cooldown OK (5 min) → spawns spawn-claude.ps1

    Zero token cost when idle. Latency <30s when triggered.

.PARAMETER AllowedTags
    Comma-separated tags that trigger a spawn.
    Default: WAKE-CLAUDE (Phase 1 — restricted surface). Override via
    DASHBOARD_WATCHER_TAGS env var (e.g. 'ASK,TASK,BLOCKED,URGENT,WAKE-CLAUDE').

.PARAMETER DebounceSeconds
    Seconds to wait after last file change before processing (default: 10).

.PARAMETER CooldownMinutes
    Minimum minutes between spawns for the same workspace (default: 5).

.PARAMETER Workspaces
    Comma-separated workspace list to watch. Empty = auto-discover ALL
    workspace-*.md dashboards under $SharedPath/dashboards, optionally
    filtered by DASHBOARD_WATCHER_WORKSPACES env var.

.PARAMETER SharedPath
    Path to .shared-state directory. Default: $env:ROOSYNC_SHARED_PATH.

.PARAMETER LockDir
    Directory for last-ACK and cooldown marker files. Default: .claude/locks.

.PARAMETER SpawnScript
    Path to spawn-claude.ps1. Default: sibling script.

.PARAMETER McpConfig
    Path to MCP config JSON. Default: ~/.claude.json.

.PARAMETER WorkspacePathsFile
    JSON map { "<workspace-name>": "<absolute-path>", ... } overriding path
    auto-detection per workspace. Default: <repo-root>/.claude/local/workspace-paths.json
    (gitignored, machine-specific).

    Resolution order for a workspace name:
      1. WorkspacePathsFile entry (explicit override)
      2. DASHBOARD_WATCHER_WORKSPACE_PATHS env var (JSON map)
      3. Self-match (ws name == leaf of $RepoRoot) → $RepoRoot
      4. ~/.claude.json `projects` keys — REFUSED (#3641 §2, fail-closed):
         that registry tracks interactive Claude Code sessions by cwd, so it can
         hand the headless spawn the tree of a LIVE session. Log WARN, skip.
      5. Auto-detect — DISABLED (#3641 §2): guessing '<root>\<ws>' has no
         provenance and can land on a live session tree.
      6. If no match → log WARN and SKIP spawn (lastAck NOT advanced)

    To wake a workspace that lives in an interactive tree, map it to a DEDICATED
    listener tree via step 1 or 2 — never the interactive tree itself.

.PARAMETER GitHubRepo
    GitHub repo for closed-issue sanity check (R11). Before spawning on a
    [WAKE-CLAUDE] message that references issue numbers (#NNN), the listener
    verifies those issues are still OPEN. If CLOSED, the message is skipped
    and lastAck advanced. Default: jsboige/roo-extensions.
    Override via DASHBOARD_WATCHER_GITHUB_REPO env var.

.PARAMETER DryRun
    Log decisions but do not spawn.

.PARAMETER Once
    Process all pending workspaces once and exit (for testing).

.EXAMPLE
    .\dashboard-listener.ps1
    .\dashboard-listener.ps1 -Workspaces 'roo-extensions' -DryRun
#>

[CmdletBinding()]
param(
    [string]$AllowedTags = $(if ($env:DASHBOARD_WATCHER_TAGS) { $env:DASHBOARD_WATCHER_TAGS } else { 'WAKE-CLAUDE,WAKE-HERMES,WAKE-NANOCLAW,WAKE-VIBE' }),
    [int]$DebounceSeconds = 10,
    [int]$CooldownMinutes = 5,
    [string]$Workspaces = "",
    [string]$SharedPath = $env:ROOSYNC_SHARED_PATH,
    [string]$LockDir = "",
    [string]$SpawnScript = "",
    [string]$McpConfig = "",
    [string]$WorkspacePathsFile = "",
    [string]$GitHubRepo = $(if ($env:DASHBOARD_WATCHER_GITHUB_REPO) { $env:DASHBOARD_WATCHER_GITHUB_REPO } else { 'jsboige/roo-extensions' }),
    # #3277 fix 4 : lane payant — un [WAKE-VIBE] échoué n'est jamais re-dispatché
    # au-delà de N tentatives (défaut 1). spawn-claude garde sa sémantique retry-gratuit.
    [int]$VibeMaxAttempts = $(if ($env:DASHBOARD_VIBE_MAX_ATTEMPTS) { [int]$env:DASHBOARD_VIBE_MAX_ATTEMPTS } else { 1 }),
    # #3277 fix 1 : suffixe du mutex single-instance (isolation de test uniquement).
    [string]$InstanceSuffix = "",
    # #3277 : chemin du worker Vibe (seam de test ; défaut = chemin de production).
    [string]$VibeWorkerScript = "",
    # #4343: lanes restarted after a reboot. Absent file = feature off.
    [string]$BootCycleConfig = "",
    [switch]$DryRun,
    [switch]$Once
)

$ErrorActionPreference = "Continue"

# ========== PATH RESOLUTION ==========

$scriptDir = Split-Path $MyInvocation.MyCommand.Path -Parent
$RepoRoot = (Split-Path (Split-Path $scriptDir -Parent) -Parent)

if ([string]::IsNullOrEmpty($LockDir)) {
    $LockDir = Join-Path $RepoRoot ".claude/locks"
}
if ([string]::IsNullOrEmpty($SpawnScript)) {
    $SpawnScript = Join-Path $scriptDir "spawn-claude.ps1"
}
if ([string]::IsNullOrEmpty($McpConfig)) {
    $McpConfig = Join-Path $env:USERPROFILE ".claude.json"
}
if ([string]::IsNullOrEmpty($WorkspacePathsFile)) {
    $WorkspacePathsFile = Join-Path $RepoRoot ".claude/local/workspace-paths.json"
}
if (-not (Test-Path $LockDir)) {
    New-Item -ItemType Directory -Path $LockDir -Force | Out-Null
}
if ([string]::IsNullOrEmpty($BootCycleConfig)) {
    $BootCycleConfig = Join-Path $RepoRoot ".claude/local/boot-cycle.json"
}
if ([string]::IsNullOrEmpty($VibeWorkerScript)) {
    $VibeWorkerScript = Join-Path $RepoRoot "scripts/scheduling/start-vibe-worker.ps1"
}

# ========== SINGLE-INSTANCE GUARD (#3277 fix 1) ==========
# Mutex nommé kernel-side : élimine toute 2e invocation concurrente du listener,
# quelle que soit sa voie de spawn (wrapper dupliqué OU invocation bare hors wrapper
# — incident 25/08 : 2 chaînes concurrentes → 1 [WAKE-VIBE] → 3 sessions payées).
# exit 75 = « une autre instance vit » : le wrapper reconnaît ce code et STOPPE sa
# chaîne au lieu de redémarrer en boucle.
. (Join-Path $RepoRoot "scripts\common\single-instance-mutex.ps1")
$script:SingleInstance = Get-SingleInstance -Name "RooSync-DashboardListener$InstanceSuffix"
if (-not $script:SingleInstance.Acquired) {
    Write-Host "[$((Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'))] [ERROR] Another dashboard-listener instance is already active ($($script:SingleInstance.Namespace)mutex) — exiting 75, dispatch chain preserved (#3277)."
    exit 75
}

$tagList = $AllowedTags -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne "" }

# ========== WORKSPACE PATH RESOLUTION ==========

# Cache so we don't re-read the file / re-parse env on every event
$script:_wsPathCache = @{}
$script:_wsPathFileMap = $null
$script:_wsPathEnvMap = $null
$script:_wsPathClaudeJsonMap = $null

function Get-WorkspacePathMaps {
    if ($null -eq $script:_wsPathFileMap) {
        $script:_wsPathFileMap = @{}
        if (Test-Path $WorkspacePathsFile) {
            try {
                $raw = [System.IO.File]::ReadAllText($WorkspacePathsFile, [System.Text.UTF8Encoding]::new($false))
                $obj = $raw | ConvertFrom-Json
                foreach ($prop in $obj.PSObject.Properties) {
                    $script:_wsPathFileMap[$prop.Name] = [string]$prop.Value
                }
            } catch {
                Write-Log "WARN" "Failed to parse $WorkspacePathsFile : $_"
            }
        }
    }
    if ($null -eq $script:_wsPathEnvMap) {
        $script:_wsPathEnvMap = @{}
        $envJson = $env:DASHBOARD_WATCHER_WORKSPACE_PATHS
        if (-not [string]::IsNullOrEmpty($envJson)) {
            try {
                $obj = $envJson | ConvertFrom-Json
                foreach ($prop in $obj.PSObject.Properties) {
                    $script:_wsPathEnvMap[$prop.Name] = [string]$prop.Value
                }
            } catch {
                Write-Log "WARN" "Failed to parse DASHBOARD_WATCHER_WORKSPACE_PATHS env var: $_"
            }
        }
    }
    return @{ file = $script:_wsPathFileMap; env = $script:_wsPathEnvMap }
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

function Get-ClaudeJsonProjectsMap {
    # Returns a hashtable { lowercase-leaf-name → absolute-path } populated from
    # the `projects` section of $McpConfig (typically ~/.claude.json). This is
    # Claude Code's own workspace registry and is the most reliable per-machine
    # source after explicit user overrides.
    if ($null -ne $script:_wsPathClaudeJsonMap) {
        return $script:_wsPathClaudeJsonMap
    }
    $script:_wsPathClaudeJsonMap = @{}
    if ([string]::IsNullOrEmpty($McpConfig) -or -not (Test-Path $McpConfig)) {
        return $script:_wsPathClaudeJsonMap
    }
    try {
        $raw = [System.IO.File]::ReadAllText($McpConfig, [System.Text.UTF8Encoding]::new($false))
        # Engine-portable parse (#2368). The PS 5.1 shim that used to sit here
        # (JavaScriptSerializer, #2186 Bug 2) fixed 5.1 and BROKE PS 7 — and the listener
        # runs under pwsh 7, so path-resolution source #4 was dead on every PS7 machine.
        # Observed 63x in outputs/scheduling/logs/listener-*.log (ai-01, 09-06 -> 09-07):
        #   "Failed to parse ...\.claude.json projects section: Could not load type
        #    'System.Web.UI.WebResourceAttribute'"
        $obj = ConvertFrom-JsonToDictionary $raw
        if ($null -ne $obj -and $obj.ContainsKey('projects') -and $null -ne $obj['projects']) {
            foreach ($absPath in $obj['projects'].Keys) {
                if ([string]::IsNullOrEmpty($absPath)) { continue }
                $leaf = Split-Path $absPath -Leaf
                if ([string]::IsNullOrEmpty($leaf)) { continue }
                $key = $leaf.ToLowerInvariant()
                if (-not $script:_wsPathClaudeJsonMap.ContainsKey($key)) {
                    $script:_wsPathClaudeJsonMap[$key] = $absPath
                }
            }
        }
    } catch {
        Write-Log "WARN" "Failed to parse $McpConfig projects section: $_"
    }
    return $script:_wsPathClaudeJsonMap
}

function Resolve-WorkspacePath($ws) {
    if ($script:_wsPathCache.ContainsKey($ws)) {
        return $script:_wsPathCache[$ws]
    }

    $maps = Get-WorkspacePathMaps

    # 1. Explicit override file
    if ($maps.file.ContainsKey($ws)) {
        $p = $maps.file[$ws]
        if (Test-Path $p -PathType Container) {
            $script:_wsPathCache[$ws] = $p
            return $p
        }
        Write-Log "WARN" "[$ws] Mapped path does not exist: $p (from $WorkspacePathsFile)"
    }

    # 2. Env var map
    if ($maps.env.ContainsKey($ws)) {
        $p = $maps.env[$ws]
        if (Test-Path $p -PathType Container) {
            $script:_wsPathCache[$ws] = $p
            return $p
        }
        Write-Log "WARN" "[$ws] Mapped path does not exist: $p (from DASHBOARD_WATCHER_WORKSPACE_PATHS)"
    }

    # 3. Self-match: ws name equals leaf of $RepoRoot (case-insensitive)
    $selfName = Split-Path $RepoRoot -Leaf
    if ($ws -ieq $selfName) {
        $script:_wsPathCache[$ws] = $RepoRoot
        return $RepoRoot
    }

    # 4. ~/.claude.json projects (Claude Code's own workspace registry)
    # #3641 §2 — FAIL-CLOSED: this registry enumerates *interactive* Claude Code
    # sessions by cwd. Resolving a wake target from it can hand the headless
    # spawn (--dangerously-skip-permissions, spawn-claude.ps1) the working tree
    # of a LIVE interactive session — a git checkout/stash from the spawn then
    # moves the tree out from under that session, silently. We therefore refuse
    # to resolve from this implicit source. To wake a workspace that lives in an
    # interactive tree, point it at a DEDICATED listener tree via step 1
    # ($WorkspacePathsFile) or step 2 (DASHBOARD_WATCHER_WORKSPACE_PATHS) — never
    # the interactive tree itself.
    $cjMap = Get-ClaudeJsonProjectsMap
    $key = $ws.ToLowerInvariant()
    if ($cjMap.ContainsKey($key)) {
        $p = $cjMap[$key]
        Write-Log "WARN" "[$ws] ~/.claude.json projects resolves to '$p', an interactive-session tree. Refusing implicit resolution (fail-closed, #3641 §2) — map a dedicated listener tree in $WorkspacePathsFile instead."
        $script:_wsPathCache[$ws] = $null
        return $null
    }

    # 5. Auto-detect — DISABLED (#3641 §2). Blindly joining the workspace name to
    # a list of common roots (parent of $RepoRoot, D:\, D:\dev, C:\, C:\dev) is
    # guesswork with no provenance: it resolves to whatever directory happens to
    # share the name, including a live interactive tree. That is exactly the
    # failure the fail-closed step-4 guard above exists to prevent, so leaving
    # step 5 active would defeat it. Fail closed: no match.
    Write-Log "WARN" "[$ws] Auto-detect disabled (#3641 §2): guessing '<root>\$ws' has no provenance and can land on a live session tree. Add an explicit entry to $WorkspacePathsFile (or DASHBOARD_WATCHER_WORKSPACE_PATHS)."

    # 6. Not found
    $script:_wsPathCache[$ws] = $null
    return $null
}

# ========== LOGGING ==========

function Write-Log($level, $msg) {
    # #3277 fix 5 : UTC réel. Le "Z" littéral collé sur l'heure locale faisait mentir
    # chaque ligne du log sur le fuseau (fausse piste « 20:06Z » des mémoires 25/08).
    $ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    $line = "[$ts] [$level] $msg"
    Write-Host $line
}

# ========== PERSISTENT STATE ==========

function Get-LastAck($ws) {
    $f = Join-Path $LockDir "watcher-$ws.lastack"
    if (Test-Path $f) { return (Get-Content $f -Raw).Trim() }
    return ""
}

function Set-LastAck($ws, $ts) {
    $f = Join-Path $LockDir "watcher-$ws.lastack"
    [System.IO.File]::WriteAllText($f, $ts, [System.Text.UTF8Encoding]::new($false))
}

# ========== #3761 REMEDIES 2+3 — definitive-skip escalation + skip tally ==========
# Decision coordinator 07/10 11:21Z (issue #3761), conditions 1-2:
# - Remedy 2 : un skip DEFINITIF (chemin workspace non resolvable) escalade UNE fois
#   par (machine, workspace, message de reveil) sur le dashboard MACHINE (WARN, jamais
#   ERROR, jamais global), puis avance lastAck pour CE message — la boucle chaude de
#   re-detection meurt. Un echec TRANSITOIRE (chemin resolu, spawn echoue) garde le
#   comportement actuel : pas d'avance, pas d'escalade.
# - Remedy 3 : compteur de skips quotidien par workspace, ecrit a cote du heartbeat
#   partage (lecture fleet health : check-all-listeners.ps1).

function Get-EscalationKeyFile($ws) {
    # Cle de dedupe a cote du .lastack qu'elle garde (condition 1 de la decision).
    return Join-Path $LockDir "watcher-$ws.escalated"
}

function New-EscalationEntry($machineId, $ws, $msgTs, $msgAuthor) {
    # Identite = tuple de la condition 1 : (machine, workspace, message de reveil).
    return "$machineId|$ws|$msgTs|$msgAuthor"
}

function Test-Escalated($keyFile, $key) {
    if (-not (Test-Path $keyFile)) { return $false }
    try {
        $lines = [System.IO.File]::ReadAllLines($keyFile)
        return ($lines -contains $key)
    } catch {
        # Fail-open (la re-escalade reste bornee par lastAck, garde primaire) mais
        # trace — une erreur IO reste visible sans spammer le WARN a chaque poll.
        Write-Log "DEBUG" "Test-Escalated read failed (fail-open, lastAck reste la garde primaire): $_"
        return $false
    }
}

function Add-EscalatedKey($keyFile, $key, $keepDays) {
    # Append + prune : les entrees plus vieilles que $keepDays jours tombent — le
    # fichier reste borne sans 2e mecanisme. Prune par [DateTime]::TryParse (pas
    # comparaison de chaines : un format de timestamp inattendu ne doit JAMAIS
    # vider le fichier) et conservateur : ligne non parsable = gardee.
    $cutoffDt = [DateTime]::UtcNow.AddDays(-$keepDays)
    $kept = @()
    if (Test-Path $keyFile) {
        foreach ($line in [System.IO.File]::ReadAllLines($keyFile)) {
            if ([string]::IsNullOrEmpty($line)) { continue }
            $parts = $line -split '\|', 4
            if ($parts.Count -ge 3) {
                $entryTs = [DateTime]::MinValue
                $parsed = [DateTime]::TryParse($parts[2], [ref]$entryTs)
                if ($parsed -and $entryTs.ToUniversalTime() -lt $cutoffDt) { continue }
            }
            $kept += $line
        }
    }
    $kept += $key
    $dir = Split-Path $keyFile -Parent
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    [System.IO.File]::WriteAllText($keyFile, ($kept -join "`n") + "`n", [System.Text.UTF8Encoding]::new($false))
}

# ========== G-C #4131 : IO DASHBOARD PG-FIRST VIA LES CLI DU SUBMODULE ==========
# Les 4 sites d'IO dashboard (decouverte, lecture intercom, poll, append
# d'escalade) passent D'ABORD par les scripts .mjs du submodule RSM (journal PG,
# dual-write, verrou append cross-process). Fail-open partout : un appel CLI qui
# echoue (node absent, submodule absent, PG-UNREACHABLE exit 1, usage exit 2)
# rend $null et le site retombe sur son chemin fichier existant, inchange — le
# listener ne doit jamais devenir PLUS dependent de PG qu'il ne l'etait de GDrive.

$script:RsmScriptsDirCache = $null

function Get-RsmScriptsDir {
    # Resolution (une fois, cachee) : RSM_SERVER_ROOT env > submodule sibling du
    # depot qui porte ce script. Retourne "" si introuvable -> repli fichier.
    if ($null -ne $script:RsmScriptsDirCache) { return $script:RsmScriptsDirCache }
    $candidates = @()
    if (-not [string]::IsNullOrEmpty($env:RSM_SERVER_ROOT)) { $candidates += $env:RSM_SERVER_ROOT }
    $candidates += [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\..\mcps\internal\servers\roo-state-manager"))
    foreach ($c in $candidates) {
        if ((Test-Path (Join-Path $c "scripts\rsm-dashboard-intercom.mjs")) -and
            (Test-Path (Join-Path $c "scripts\rsm-dashboard-append.mjs"))) {
            $script:RsmScriptsDirCache = Join-Path $c "scripts"
            return $script:RsmScriptsDirCache
        }
    }
    Write-Log "DEBUG" "RSM CLI dir not found (PG-first IO disabled, file paths only)."
    $script:RsmScriptsDirCache = ""
    return ""
}

function Invoke-RsmCliJson($scriptName, $cliArgs, [switch]$Dictionary) {
    # Appelle un CLI .mjs du submodule, rend le JSON stdout parse ou $null
    # (fail-open, repli fichier garanti par le caller). Exit CLI : 0 ok ·
    # 1 panne (PG-UNREACHABLE, ecriture) · 2 verdict (usage ou refus) — un exit
    # non nul SANS verdict replie sur le chemin fichier d'origine.
    #
    # #5139 : deux verdicts de la CLI sont des REFUS que le repli fichier ne
    # doit PAS contourner — le repli est un SECOND ecrivain qui ferait ce que
    # la CLI vient de refuser :
    #   - cle machine refusee : stderr porte le marqueur "REFUS...(#5139)"
    #     (machineKeyRefusalMessage, dashboard.ts) ; le repli recreerait
    #     machine-ai-01.md pour l'alias 'ai-01' ;
    #   - contenu refuse : stderr porte "ERREUR: contenu refuse : ..." (garde
    #     de tag #3761, usageError de rsm-dashboard-append.mjs) ; le repli
    #     ecrirait le fichier avec le contenu que la CLI vient de refuser.
    # Ces cas rendent une sentinelle @{ ok=$false; refused=$true; exitCode;
    # message } : le caller journalise le refus et n'ecrit AUCUN fichier.
    # Toute AUTRE sortie non nulle garde le repli d'aujourd'hui — une escalade
    # ne doit jamais etre perdue sur une panne.
    #
    # #5871 (-Dictionary) : la reponse est lue en IDictionary au lieu de
    # PSCustomObject — pour les reponses CLEES PAR UN NOM DE WORKSPACE. Le
    # journal porte des cles qui ne different que par la casse (coursia-2 /
    # CoursIA-2, #5140) : ConvertFrom-Json refuse alors la reponse ENTIERE sur
    # les deux moteurs (DuplicateKeysInJsonString en 5.1,
    # KeysWithDifferentCasingInJsonString en 7) et rendait $null ; le dictionnaire
    # garde les deux cles. Sans le switch, le contrat objet ne change pas : les
    # sites 1, 2 et 4 lisent des champs au nom fixe, jamais en collision.
    $dir = Get-RsmScriptsDir
    if ($dir -eq "") { return $null }
    $node = Get-Command node -ErrorAction SilentlyContinue
    if ($null -eq $node) { return $null }
    $errFile = $null
    try {
        $errFile = [System.IO.Path]::GetTempFileName()
        $out = & $node.Source (Join-Path $dir $scriptName) @cliArgs 2> $errFile
        $exit = $LASTEXITCODE
        if ($exit -ne 0) {
            # stderr capture : le message du refus y vit (la CLI l'ecrit sur
            # stderr avant de sortir en 2). PowerShell 5.1 le DECORE ("node.exe
            # : <msg>" puis "Au caractere ..." — "At line:..." sous un Windows
            # anglais), PowerShell 7 le laisse brut : la detection se fait sur
            # le marqueur, la decoration est coupee.
            $raw = ""
            try { $raw = [System.IO.File]::ReadAllText($errFile) } catch { $raw = "" }
            if (($raw -match 'REFUS[^\r\n]{0,8}\(#5139\)') -or ($raw -match 'contenu\s+refus')) {
                $keep = @()
                foreach ($ln in ($raw -split "`r?`n")) {
                    if ($ln -match '^\s*Au\s+caract' -or $ln -match '^\s*At\s+line' -or $ln -match '^\s*\+\s') { break }
                    $keep += $ln
                }
                $refusal = (($keep -join ' ') -replace '^\s*\S+\s+:\s+', '').Trim()
                Write-Log "WARN" "RSM CLI $scriptName REFUS (exit $exit) : $refusal"
                return @{ ok = $false; refused = $true; exitCode = $exit; message = $refusal }
            }
            Write-Log "DEBUG" "RSM CLI $scriptName exit $exit (repli fichier)."
            return $null
        }
        $json = $out -join "`n"
        if ($Dictionary) {
            try { return (ConvertFrom-JsonToDictionary -Json $json) } catch { return $null }
        }
        try { return ($json | ConvertFrom-Json) } catch { return $null }
    } catch {
        # Fail-open (revue rx#5817, point 3) : un echec du harnais lui-meme
        # (GetTempFileName, lancement de node) rend $null, pas une exception —
        # le caller garde son repli fichier.
        return $null
    } finally {
        if ($errFile) { Remove-Item $errFile -Force -ErrorAction SilentlyContinue }
    }
}

# Carte du tick de poll : ws -> ISO du dernier message vivant (site 3), ou $null
# tant qu'aucun tick PG n'a reussi (Get-DashboardFileLWT garde alors le mtime).
$script:PollMaxCreatedCache = $null

function Update-PollMaxCreatedCache($workspaces) {
    # G-C #4131 site 3 : poll GROUPE — une seule requete --max-created pour tous
    # les ws du tick (le SQL agrege par dashboard_key). Les valeurs sont des ISO
    # strings (ou $null = aucun message vivant) ; le repli mtime rend des DateTime.
    # Un flip de source entre deux ticks declenche au pire un re-traitement
    # idempotent (filtrage lastAck rejoue sans effet de bord) — jamais une perte.
    if ($null -eq $workspaces -or @($workspaces).Count -eq 0) { $script:PollMaxCreatedCache = @{}; return }
    # #5871 : la reponse est lue en DICTIONNAIRE et gardee telle quelle — son
    # comparateur distingue « coursia-2 » de « CoursIA-2 » ; un @{} ne le fait
    # pas et fusionnerait les deux entrees. Valeur $null dans la carte = aucun
    # message vivant ; carte $null = aucun tick PG reussi (repli mtime).
    $pg = Invoke-RsmCliJson "rsm-dashboard-intercom.mjs" @('--max-created', (@($workspaces) -join ',')) -Dictionary
    $map = $null
    if ($null -ne $pg -and $pg -is [System.Collections.IDictionary] -and [string]$pg['mode'] -eq 'max-created') {
        if ($pg['maxCreatedAt'] -is [System.Collections.IDictionary]) { $map = $pg['maxCreatedAt'] }
    }
    $script:PollMaxCreatedCache = $map
}

function Write-MachineDashboardMessage($dashboardFile, $machineId, $content) {
    # Append Intercom canonique (meme forme que le FLEET-ALERT de check-all-listeners.ps1) :
    # ### [ts] auteur / [msg: id] / contenu. Dashboard MACHINE uniquement — le contrat
    # d'escalade (#3761 condition 1) interdit global et interdit ERROR.
    #
    # G-C #4131 site 4 : l'escalade passe D'ABORD par le CLI append du build
    # servi (dual-write journal PG + fichier, verrou append cross-process,
    # #3761 condition 1 par construction : machine uniquement, [ERROR] refuse,
    # auteur <machine>|listener). Repli : l'ecriture fichier directe ci-dessous,
    # inchangee (node/submodule absent, PG-UNREACHABLE, echec d'ecriture).
    $cli = Invoke-RsmCliJson "rsm-dashboard-append.mjs" @('--machine', $machineId, '--content', $content)
    if ($null -ne $cli -and $cli.ok -eq $true) {
        return [string]$cli.messageId
    }
    if ($null -ne $cli -and $cli.refused -eq $true) {
        # #5139 : la CLI a REFUSE la cle machine (alias non canonique). Le
        # repli fichier ci-dessous recreerait exactement la cle refusee
        # (machine-ai-01.md) : on n'ecrit RIEN, le refus est dans le journal.
        Write-Log "WARN" "RSM CLI a refuse le poste sur le tableau machine '$machineId' (aucun repli fichier, #5139)."
        return $null
    }
    # --- repli fichier (chemin d'avant le re-cablage, inchange) ---
    $ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ss.fffZ")
    $randSuffix = -join ((48..57) + (97..122) | Get-Random -Count 4 | ForEach-Object { [char]$_ })
    # Stamp a la seconde (pas la minute) : deux escalades la meme minute ne se
    # distinguent que par les 4 aleas sinon (pre-review #4124).
    $msgId = $machineId + ':listener:ic-' + (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmss') + '-' + $randSuffix
    $newMessage = "`r`n### [$ts] $machineId|listener`r`n[msg: $msgId]`r`n`r`n$content`r`n"
    $dir = Split-Path $dashboardFile -Parent
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    if (Test-Path $dashboardFile) {
        $existing = [System.IO.File]::ReadAllText($dashboardFile)
        $existing = $existing.TrimEnd() + "`r`n" + $newMessage
        # Bump du compteur + pluralisation : "(1 messages)" -> "(2 messages)" ; le
        # pattern singulier ne peut venir que d'un autre redacteur (le MCP rend
        # toujours le pluriel, dashboard.ts:1936 ; le parseur listener l'exige,
        # l.564). Ceinture+ Bretelle pour les deux.
        $existing = [regex]::Replace($existing, '(?<=## Intercom\s*\()\d+(?=\s*messages?\))', { param($m) ([int]$m.Value + 1).ToString() })
        $existing = [regex]::Replace($existing, '(## Intercom \(\d+) message\)', '$1 messages)')
    } else {
        # Seed au PLURIEL "(1 messages)" : convention exacte du MCP (template
        # literal inconditionnel, dashboard.ts:1936) et exigence du parseur
        # listener (l.564 exige "messages"). Le singulier rendrait le fichier
        # illisible pour les deux.
        $existing = "---`r`ntype: machine`r`nlastModified: '$ts'`r`nlastModifiedBy:`r`n  machineId: $machineId`r`n  workspace: listener`r`ntotalMessages: 1`r`n---`r`n`r`n## Status`r`n`r`n## Intercom (1 messages)`r`n$newMessage"
    }
    [System.IO.File]::WriteAllText($dashboardFile, $existing, [System.Text.UTF8Encoding]::new($false))
    return $msgId
}

# ========== #5713 : L'EXPEDITEUR D'UN REVEIL ABANDONNE EST PREVENU ==========
# L'escalade #3761 part sur le tableau de la machine CIBLE, que l'expediteur ne
# lit pas : il croit avoir relance la lane. Le fait est donc aussi poste une fois
# sur le tableau workspace de l'expediteur, ou global si absent. Aucune ligne ne
# commence par un tag de reveil, le listener ne se reveille pas lui-meme.

function New-UndeliveredWakeNotice($targetMachine, $ws, $wakeMsg) {
    $sender = [string]$wakeMsg.author.machineId
    if (-not [string]::IsNullOrEmpty($wakeMsg.author.workspace)) { $sender = "${sender}:$($wakeMsg.author.workspace)" }
    return "[WARN][LISTENER] @$sender : ton réveil de $($wakeMsg.timestamp) n'a pas été délivré sur ${targetMachine}:$ws. " +
        "Aucun dossier n'y est déclaré pour ce workspace. La lane n'a pas été relancée : lui écrire par l'inbox."
}

function Send-WorkspaceWakeNotice($machineId, $ws, $content, $wakeTs, $senderWorkspace) {
    # CLI only: shared dashboards cannot safely be rewritten without a lock.
    # Hash the complete, length-delimited identity; truncation must not merge wakes.
    $identity = "{0}:{1}{2}:{3}{4}:{5}" -f $machineId.Length, $machineId, $ws.Length, $ws, $wakeTs.Length, $wakeTs
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { $digest = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($identity))).Replace('-', '').ToLowerInvariant() }
    finally { $sha.Dispose() }
    $messageId = "listener:undelivered-$digest"
    $dashboard = if ([string]::IsNullOrWhiteSpace($senderWorkspace)) { 'global' } else { "workspace:$senderWorkspace" }
    $cli = Invoke-RsmCliJson "rsm-dashboard-append.mjs" @(
        '--machine', $machineId, '--dashboard', $dashboard,
        '--message-id', $messageId, '--author-workspace', 'listener', '--content', $content)
    return ($null -ne $cli -and $cli.ok -eq $true)
}

function Update-DailySkipCount($skipsFile, $ws, $dateUtc) {
    # Tally remede 3 : format ligne `date|workspace|count` — UTF-8 no BOM, lisible par
    # fleet health sans le piege UTF-16LE mesure sur le log listener (datapoint po-2027).
    # Prune : seules aujourd'hui et la veille survivent (fichier borne, 1 ligne/ws/jour).
    $kept = @()
    $found = $false
    if (Test-Path $skipsFile) {
        $yesterday = [DateTime]::ParseExact($dateUtc, 'yyyy-MM-dd', $null).AddDays(-1).ToString('yyyy-MM-dd')
        foreach ($line in [System.IO.File]::ReadAllLines($skipsFile)) {
            if ([string]::IsNullOrEmpty($line)) { continue }
            $parts = $line -split '\|', 3
            if ($parts.Count -lt 3) { continue }
            if ($parts[0] -ne $dateUtc -and $parts[0] -ne $yesterday) { continue }
            if ($parts[0] -eq $dateUtc -and $parts[1] -eq $ws) {
                # Garde TryParse : un compte corrompu ne doit jamais throw — la
                # remontee abortirait avant Set-LastAck et re-armait la boucle
                # chaude (pre-review #4124). Ligne ilisible = ecartee.
                $n = 0
                if (-not [int]::TryParse($parts[2], [ref]$n)) { continue }
                $kept += "$dateUtc|$ws|$($n + 1)"
                $found = $true
            } else {
                $kept += $line
            }
        }
    }
    if (-not $found) { $kept += "$dateUtc|$ws|1" }
    $dir = Split-Path $skipsFile -Parent
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    [System.IO.File]::WriteAllText($skipsFile, ($kept -join "`n") + "`n", [System.Text.UTF8Encoding]::new($false))
}

function Get-LastSpawn($ws) {
    $f = Join-Path $LockDir "listener-$ws.lastrun"
    if (Test-Path $f) {
        $val = (Get-Content $f -Raw).Trim()
        if (-not [string]::IsNullOrEmpty($val)) { return $val }
    }
    return ""
}

function Set-LastSpawn($ws) {
    $f = Join-Path $LockDir "listener-$ws.lastrun"
    $ts = (Get-Date).ToUniversalTime().ToString("o")
    [System.IO.File]::WriteAllText($f, $ts, [System.Text.UTF8Encoding]::new($false))
}

# ========== VIBE WAKE ATTEMPTS (#3277 fix 4 : lane payant, tentative bornée) ==========
# Un [WAKE-VIBE] échoué (timeout = exit 1) restait actionable pour toujours :
# lastAck n'avance que sur exit 0 et le cooldown (5 min) expire bien avant la fin
# du runtime (600-900 s) → re-dispatch payé à chaque cycle (session #3 du 25/08 =
# 15 min après le double-spawn). Ce store compte les tentatives PAR message ;
# au-delà de $VibeMaxAttempts le message est consommé (lastAck avancé) avec un
# WARN — jamais re-fire automatiquement un échec sur un lane Mistral payant.

$VibeAttemptsFile = Join-Path $LockDir "vibe-wake-attempts.json"

function Get-VibeAttemptsMap {
    if (Test-Path $VibeAttemptsFile) {
        try {
            $obj = [System.IO.File]::ReadAllText($VibeAttemptsFile, [System.Text.UTF8Encoding]::new($false)) | ConvertFrom-Json
            $map = @{}
            foreach ($prop in $obj.PSObject.Properties) { $map[$prop.Name] = [int]$prop.Value }
            return $map
        } catch { }
    }
    return @{}
}

function Save-VibeAttemptsMap($map) {
    # Prune : garde les 100 clés les plus récentes (les clés sont des timestamps ISO).
    if ($map.Count -gt 100) {
        $sorted = $map.GetEnumerator() | Sort-Object Name -Descending | Select-Object -First 100
        $map = @{}
        foreach ($e in $sorted) { $map[$e.Key] = $e.Value }
    }
    $obj = [pscustomobject]$map
    [System.IO.File]::WriteAllText($VibeAttemptsFile, ($obj | ConvertTo-Json), [System.Text.UTF8Encoding]::new($false))
}

function Get-VibeAttemptCount($msgTs) {
    $map = Get-VibeAttemptsMap
    if ($map.ContainsKey($msgTs)) { return $map[$msgTs] }
    return 0
}

function Add-VibeAttempt($msgTs) {
    $map = Get-VibeAttemptsMap
    if ($map.ContainsKey($msgTs)) { $map[$msgTs] = $map[$msgTs] + 1 } else { $map[$msgTs] = 1 }
    Save-VibeAttemptsMap $map
}

function Remove-VibeAttempt($msgTs) {
    $map = Get-VibeAttemptsMap
    if ($map.ContainsKey($msgTs)) {
        $map.Remove($msgTs)
        Save-VibeAttemptsMap $map
    }
}

# ========== WORKSPACE RESOLUTION ==========

function Resolve-Workspaces {
    if (-not [string]::IsNullOrEmpty($Workspaces)) {
        return $Workspaces -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne "" }
    }
    $envWs = $env:DASHBOARD_WATCHER_WORKSPACES
    if (-not [string]::IsNullOrEmpty($envWs)) {
        Write-Log "INFO" "Using DASHBOARD_WATCHER_WORKSPACES: $envWs"
        return $envWs -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne "" }
    }
    # G-C #4131 site 1 : decouverte PG d'abord (le listing GDrive meurt avec
    # DriveFS, incident fondateur de #4131) — le journal connait les workspaces
    # qui ont deja publie. Repli : le listing workspace-*.md ci-dessous, inchange.
    $pg = Invoke-RsmCliJson "rsm-dashboard-intercom.mjs" @('--discover')
    if ($null -ne $pg -and $pg.mode -eq 'discover') {
        return @($pg.workspaces | ForEach-Object { [string]$_ } | Where-Object { $_ -ne "" })
    }
    # Auto-discover from dashboards directory
    $dbDir = Join-Path $SharedPath "dashboards"
    if (-not (Test-Path $dbDir)) { return @() }
    return @(Get-ChildItem -Path $dbDir -Filter "workspace-*.md" -File |
             ForEach-Object { $_.BaseName -replace '^workspace-', '' })
}

# ========== DASHBOARD PARSING ==========

function Read-DashboardMessages($ws) {
    # G-C #4131 site 2 : journal PG d'abord — rowToListenerMessage (CLI) rend
    # la MEME shape que le parseur fichier (timestamp/content/author.machineId/
    # author.workspace, ordre chronologique ASC), donc Invoke-ProcessWorkspace
    # et le routage WAKE restent inchanges. Repli : le parse markdown
    # ci-dessous, inchange.
    $pg = Invoke-RsmCliJson "rsm-dashboard-intercom.mjs" @('--workspace', $ws)
    if ($null -ne $pg -and $pg.mode -eq 'messages') {
        # Review c.556 (mesure) : sous pwsh 7 — le runtime de prod
        # (Claude-DashboardListener.vbs lance pwsh.exe, pas powershell.exe) —
        # ConvertFrom-Json deserialise les ISO-8601 en [DateTime] (Kind=Utc),
        # alors que le chemin fichier rend des STRING. Le consommateur l.~900
        # fait [DateTime]::Parse($msg.timestamp) : sur un DateTime, PowerShell
        # le stringifie en invariant ("10/14/2026 18:00:00") que Parse relit en
        # culture courante -> FormatException sous fr-FR, avalée par le catch
        # de la boucle -> filtre lastAck contourne (re-fire des WAKE stale) et
        # Set-LastAck persiste ce format illisible. Normaliser au bord pour
        # garantir la shape STRING ISO des deux cotes, sur les deux runtimes.
        return @($pg.messages | ForEach-Object {
            [pscustomobject]@{
                timestamp = if ($_.timestamp -is [datetime]) { $_.timestamp.ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'") } else { [string]$_.timestamp }
                content   = $_.content
                author    = $_.author
            }
        })
    }
    $dashboardFile = Join-Path $SharedPath "dashboards/workspace-$ws.md"
    if (-not (Test-Path $dashboardFile)) { return @() }

    # Fix #2926 (TOCTOU race, po-2024 firsthand 2026-07-24) :
    # Test-Path ci-dessus passe, puis ReadAllText échoue → le cache online-only GDriveFS
    # a évincé le fichier OU le dossier parent entre le check et le read (time-of-check
    # vs time-of-use). Attendu/bénin → DEBUG + return @() (retry au prochain poll). On
    # reserve l'ERROR du caller (L841) aux VRAIES erreurs (IOException disque, permission
    # refusée) en relançant l'exception. Match sur les types (pas le message : localisé
    # FR/EN fragile). PowerShell enveloppe FileNotFoundException/DirectoryNotFoundException
    # dans MethodInvocationException → c'est `InnerException` qui porte le type réel.
    # Les 2 premiers checks sont défensifs (peuvent matcher sur certains chemins PowerShell
    # non-wrap) — le check effectif passe par InnerException (#2927 review web1).
    try {
        $raw = [System.IO.File]::ReadAllText($dashboardFile, [System.Text.UTF8Encoding]::new($false))
    } catch {
        $isMissingFile = ($_.Exception -is [System.IO.FileNotFoundException]) -or
                         ($_.Exception -is [System.IO.DirectoryNotFoundException]) -or
                         ($_.Exception -is [System.Management.Automation.ItemNotFoundException]) -or
                         ($_.Exception.InnerException -is [System.IO.FileNotFoundException]) -or
                         ($_.Exception.InnerException -is [System.IO.DirectoryNotFoundException])
        if ($isMissingFile) {
            Write-Log "DEBUG" "[$ws] Dashboard file or directory disappeared (race GDriveFS post-Test-Path): $dashboardFile"
            return @()
        }
        throw
    }

    # Find intercom section
    $intercomMatch = [regex]::Match($raw, '(?ms)^## Intercom \(\d+ messages\)\s*\n(.+)$')
    if (-not $intercomMatch.Success) { return @() }
    $intercomBody = $intercomMatch.Groups[1].Value

    # Parse messages: ### [TIMESTAMP] machineId|workspace
    $msgPattern = '(?ms)^### \[(?<ts>[^\]]+)\] (?<machine>[^|]+)\|(?<workspace>[^\r\n]+)\r?\n(?:\[msg:[^\r\n]*\]\r?\n)?\r?\n(?<body>.*?)(?=\r?\n^### \[|\z)'
    $msgMatches = [regex]::Matches($intercomBody, $msgPattern)

    $messages = @()
    foreach ($m in $msgMatches) {
        $body = $m.Groups['body'].Value.Trim()
        $body = [regex]::Replace($body, '\r?\n---\s*$', '')
        $messages += [pscustomobject]@{
            timestamp = $m.Groups['ts'].Value.Trim()
            content   = $body
            author    = [pscustomobject]@{
                machineId = $m.Groups['machine'].Value.Trim()
                workspace = $m.Groups['workspace'].Value.Trim()
            }
        }
    }
    return $messages
}

# ========== TAG DETECTION ==========

function Test-ActionableContent($content) {
    # #2004 Phase 2: Strict header-only tag detection.
    # Previous regex matched any [TAG] anywhere in body text → false positives
    # on meta-discussions about the tag (e.g. an ACK explaining what [WAKE-CLAUDE]
    # means triggered itself recursively). Now: tag MUST be in a markdown header
    # (### [TAG] ...) or at the very start of a line as a bracketed prefix.
    $nonCodeLines = @()
    $inCodeBlock = $false
    foreach ($line in ($content -split "`n")) {
        $trimmed = $line.Trim()
        if ($trimmed -match '^```') { $inCodeBlock = -not $inCodeBlock; continue }
        if (-not $inCodeBlock) { $nonCodeLines += $line }
    }
    $nonCode = $nonCodeLines -join "`n"

    foreach ($tag in $tagList) {
        # Markdown header: ## [TAG] / ### [TAG] / # [TAG]
        if ($nonCode -match "(?m)^#{1,3}\s*\[$tag\]") { return $true }
        # Bracket-prefix at start of line: [TAG] ...
        if ($nonCode -match "(?m)^\[$tag\]") { return $true }
    }
    return $false
}

# #2117 + #2240 + #3647: Parse a targeted WAKE-CLAUDE instruction.
# The prefix is line-anchored so prose citations stay inert. Dispatchers may add
# classification tags between WAKE-CLAUDE and the target; without this allowance,
# e.g. `[WAKE-CLAUDE][TASK] myia-po-2026:roo-extensions` parsed as broadcast and
# woke every machine (measured 15/09: duplicate review plus three off-target lanes).
# Accepted forms include an optional Markdown header, zero or more intermediate
# tags, an optional arrow, and an optional :workspace suffix.
function Get-WakeTargetMachine($content) {
    if ($content -match '(?m)^(?:#{1,3}\s*)?\[WAKE-CLAUDE\](?:\[[A-Z0-9_-]+\])*\s*(?:→|->)?\s*(myia-[a-z0-9]+(?:-[a-z0-9]+)*)(?::([a-zA-Z0-9_.-]+))?') {
        return $Matches[1].ToLowerInvariant()
    }
    return $null
}

# #2240 + #3647: Extract the workspace through the same anchored, multi-tag
# instruction prefix as Get-WakeTargetMachine. Keeping the prefixes identical is
# load-bearing: parsing only the machine would still broadcast across workspaces.
function Get-WakeTargetWorkspace($content) {
    if ($content -match '(?m)^(?:#{1,3}\s*)?\[WAKE-CLAUDE\](?:\[[A-Z0-9_-]+\])*\s*(?:→|->)?\s*myia-[a-z0-9]+(?:-[a-z0-9]+)*:([a-zA-Z0-9_.-]+)') {
        return $Matches[1]
    }
    return $null
}

# #2244: Bot wake routing — [WAKE-HERMES] → myia-ai-01:hermes-agent (moved from po-2026,
#   #2245 step 1: Hermes runs on ai-01 — D:\hermes-agent + the 5 Hermes-* scheduled tasks
#   live there; the po-2026 target woke nobody), [WAKE-NANOCLAW] → myia-ai-01:nanoclaw.
# #3202: [WAKE-VIBE] → CoursIA (Mistral Vibe — spawn is NOT claude -p, see Process-WakeTags).
# Returns @{ machine = '<id>'; workspace = '<ws>' } or $null if no bot tag matched.
function Get-WakeBotTarget($content) {
    if ($content -match '\[WAKE-HERMES\]') {
        return @{ machine = 'myia-ai-01'; workspace = 'hermes-agent' }
    }
    if ($content -match '\[WAKE-NANOCLAW\]') {
        return @{ machine = 'myia-ai-01'; workspace = 'nanoclaw' }
    }
    if ($content -match '\[WAKE-VIBE\]') {
        return @{ machine = 'myia-po-2025'; workspace = 'CoursIA' }
    }
    return $null
}

# ========== CLOSED ISSUE CHECK (R11 sanity) ==========

# #2431 follow-up: Extract ONLY the WAKE-instruction line(s) from a message.
# R11 (closed-issue check) must scan these lines, not the whole body. Coordinator
# dispatches cite merged PRs (e.g. "PRs #617-#621 merged") as accomplished context;
# scanning the full body made R11 reject the entire WAKE because those #NNN are CLOSED,
# advancing lastAck and dropping the spawn permanently (26 days of missed wakes — the
# #2558 attempt used `^\[$tag\]` on whole content, which misses WAKE tags embedded in
# multi-part dispatches). Reuses the same line/header anchoring as Test-ActionableContent,
# so a genuine "[WAKE-CLAUDE] ... #2415" with a closed target #2415 is still caught (R11
# intent preserved), but context references on other lines are ignored.
function Get-WakeInstructionLines($content) {
    $inCodeBlock = $false
    $wakeLines = @()
    foreach ($line in ($content -split "`n")) {
        $trimmed = $line.Trim()
        if ($trimmed -match '^```') { $inCodeBlock = -not $inCodeBlock; continue }
        if ($inCodeBlock) { continue }
        foreach ($tag in $tagList) {
            if ($line -match "^#{1,3}\s*\[$tag\]" -or $line -match "^\[$tag\]") {
                $wakeLines += $line
                break
            }
        }
    }
    return ($wakeLines -join "`n")
}

# #2431 follow-up (model selection, user mandate 2026-06-11): a WAKE line may carry an
# optional `model=X` hint, e.g. `[WAKE-CLAUDE] myia-po-2023:IISManagement model=haiku`.
# No hint → spawn-claude uses its own default (Sonnet/GLM, capable). The hint lets the
# caller downshift to haiku when the task is trivial, or pin a heavier/explicit model.
# Scoped to the WAKE-instruction line(s) only, so `model=` words elsewhere in the body
# are ignored. The routing regexes (Get-WakeTarget*) stop the workspace capture at the
# first space, so a trailing ` model=X` suffix never corrupts machine/workspace routing.
function Get-WakeModelHint($content) {
    $wakeLines = Get-WakeInstructionLines $content
    if ($wakeLines -match '(?i)\bmodel\s*=\s*([A-Za-z0-9._-]+)') {
        return $Matches[1]
    }
    return ""
}

function Test-ReferencedClosedIssues($content, $repo) {
    # R11 sanity check: extracts issue numbers (#NNN) from message content
    # and checks their state via gh CLI. Returns array of CLOSED issue strings.
    # Non-blocking: if gh unavailable or network fails, returns empty array.
    $closed = @()
    if ([string]::IsNullOrEmpty($repo)) { return $closed }

    # The lookbehind is load-bearing. Without it, '#(\d+)' matches the tail of any
    # token ending in #N -- and acceptance criteria are written "AC#4". On
    # 2026-08-16 that swallowed a real WAKE addressed to ai-01: the line read
    # "[WAKE-CLAUDE] myia-ai-01 - #1357 AC#4 : probe E2E", the check extracted
    # BOTH #1357 (open) and #4 (closed, unrelated), and the message was dropped.
    #
    # The {4,} length floor is load-bearing for the same reason. A bare ordinal at
    # a word boundary -- "Calibration #1", "run #2", "cycle #3" -- passes the
    # lookbehind, and #1..#999 are all closed issues in roo-extensions. On
    # 2026-08-24 that silently swallowed po-2025's dispatch "Calibration #1"
    # (skipped + lastAck advanced, never retried). Both live repos number their
    # issues in the thousands (roo-extensions ~#3261, jsboige-mcp-servers ~#1037),
    # so a genuine reference always has 4+ digits. Ordinals never do.
    #
    # The two error directions are not symmetric, which is what sets the bias:
    #   false positive -> the WAKE is skipped AND lastAck advances (see caller),
    #                     so it is never retried. The instruction is destroyed.
    #   false negative -> an agent wakes on a stale target, reads the issue, and
    #                     says so. Cheap and self-correcting.
    # So this pattern deliberately under-matches: "PR#3083" is not treated as a
    # reference either. Only a # at a word boundary counts, and only 4+ digits.
    $issueMatches = [regex]::Matches($content, '(?<![A-Za-z0-9_])#(\d{4,})')
    $checked = 0
    foreach ($m in $issueMatches) {
        if ($checked -ge 5) { break }
        $issueNum = $m.Groups[1].Value
        try {
            # REST (#4150 lot 3, doctrine #4604) : `gh issue view --json state` brûlait
            # un point GraphQL par référence vérifiée. REST rend `state` MINUSCULE
            # (open/closed) — la comparaison historique est en MAJUSCULES, d'où la
            # normalisation. Introuvable/réseau = exit non-nul = référence ignorée
            # (comportement inchangé : seules les issues FERMÉES sont collectées).
            $result = & gh api "repos/$repo/issues/$issueNum" --jq .state 2>$null
            if ($LASTEXITCODE -eq 0 -and $result) {
                if ("$result".Trim().ToUpperInvariant() -eq 'CLOSED') {
                    $closed += "#$issueNum"
                }
            }
        } catch {
            # gh not available or network issue — don't block
        }
        $checked++
    }
    return $closed
}

# ========== COOLDOWN CHECK ==========

function Test-CooldownOk($ws) {
    $lastSpawn = Get-LastSpawn $ws
    if ([string]::IsNullOrEmpty($lastSpawn)) { return $true }
    try {
        $last = [DateTime]::Parse($lastSpawn).ToUniversalTime()
        $elapsed = ((Get-Date).ToUniversalTime() - $last).TotalMinutes
        if ($elapsed -lt $CooldownMinutes) {
            Write-Log "INFO" "[$ws] Cooldown active: ${elapsed:N1}/${CooldownMinutes}min since last spawn."
            return $false
        }
        return $true
    } catch {
        return $true
    }
}

# ========== PROCESS WORKSPACE ==========

function Invoke-ProcessWorkspace($ws) {
    Write-Log "INFO" "[$ws] Processing (debounce expired)..."

    $lastAck = Get-LastAck $ws
    $messages = Read-DashboardMessages $ws
    if ($messages.Count -eq 0) {
        Write-Log "INFO" "[$ws] No messages found."
        return
    }

    # Filter: newer than lastAck + actionable tag
    $actionable = @()
    foreach ($msg in $messages) {
        # Timestamp filter
        if (-not [string]::IsNullOrEmpty($lastAck)) {
            try {
                $msgTs = [DateTime]::Parse($msg.timestamp).ToUniversalTime()
                $ackTs = [DateTime]::Parse($lastAck).ToUniversalTime()
                if ($msgTs -le $ackTs) { continue }
            } catch { }
        }

        # Tag filter
        if (Test-ActionableContent $msg.content) {
            $actionable += $msg
        }
    }

    # #2117: Filter messages targeting a specific machine.
    $localMachine = if ($env:ROOSYNC_MACHINE_ID) {
        $env:ROOSYNC_MACHINE_ID.ToLowerInvariant()
    } elseif ($env:COMPUTERNAME) {
        $env:COMPUTERNAME.ToLowerInvariant()
    } else {
        $null
    }
    if ($localMachine) {
        $filtered = @()
        foreach ($msg in $actionable) {
            # #2244: Bot wake routing — [WAKE-HERMES]/[WAKE-NANOCLAW] target specific machines.
            $botTarget = Get-WakeBotTarget $msg.content
            if ($null -ne $botTarget) {
                if ($botTarget.machine -ne $localMachine) {
                    Write-Log "INFO" "[$ws] Skipping bot WAKE targeting '$($botTarget.machine):$($botTarget.workspace)' (local=$localMachine)."
                    continue
                }
                # Bot target matches local machine — accept regardless of workspace.
                $filtered += $msg
                continue
            }
            # Standard [WAKE-CLAUDE] routing.
            $target = Get-WakeTargetMachine $msg.content
            if ($null -ne $target -and $target -ne $localMachine) {
                Write-Log "INFO" "[$ws] Skipping WAKE targeting '$target' (local=$localMachine)."
                continue
            }
            # #2240: Workspace-targeted filtering.
            $targetWs = Get-WakeTargetWorkspace $msg.content
            if ($null -ne $targetWs -and $targetWs -ne $ws) {
                Write-Log "INFO" "[$ws] Skipping WAKE targeting workspace '$targetWs' (local=$ws)."
                continue
            }
            $filtered += $msg
        }
        $actionable = $filtered
    }

    if ($actionable.Count -eq 0) {
        Write-Log "INFO" "[$ws] No actionable messages since lastAck."
        # Still advance lastAck to prevent re-processing on next event
        $latestTs = ($messages | Sort-Object timestamp | Select-Object -Last 1).timestamp
        Set-LastAck $ws $latestTs
        return
    }

    Write-Log "INFO" "[$ws] Found $($actionable.Count) actionable message(s)."
    foreach ($msg in $actionable) {
        $preview = $msg.content.Substring(0, [Math]::Min(100, $msg.content.Length)).Replace("`n", " ")
        Write-Log "INFO" "[$ws]   [$($msg.timestamp)] $($msg.author.machineId): $preview..."
    }

    $latestTs = ($actionable | Sort-Object timestamp | Select-Object -Last 1).timestamp

    # R11 sanity check: filter out WAKEs whose TARGET is a closed GitHub issue.
    # Prevents waking agents for stale targets (incident: po-2023 woken 3x on #1496 CLOSED).
    # #2431 fix: scope the check to the WAKE-instruction line(s) only (Get-WakeInstructionLines),
    # NOT the whole body — context refs to merged PRs were rejecting every legitimate WAKE.
    if (-not [string]::IsNullOrEmpty($GitHubRepo)) {
        $filtered = @()
        foreach ($msg in $actionable) {
            $closedRefs = Test-ReferencedClosedIssues (Get-WakeInstructionLines $msg.content) $GitHubRepo
            if ($closedRefs.Count -gt 0) {
                $preview = $msg.content.Substring(0, [Math]::Min(80, $msg.content.Length)).Replace("`n", " ")
                Write-Log "WARN" "[$ws] Skipping message from $($msg.author.machineId): references CLOSED issue(s) $($closedRefs -join ', '). Preview: $preview..."
            } else {
                $filtered += $msg
            }
        }
        if ($filtered.Count -eq 0 -and $actionable.Count -gt 0) {
            Write-Log "INFO" "[$ws] All actionable messages reference closed issues. Advancing lastAck to $latestTs."
            Set-LastAck $ws $latestTs
            return
        }
        $actionable = $filtered
    }

    # #3277 fix 4 : consommer (sans re-fire) les [WAKE-VIBE] épuisés AVANT le check de
    # cooldown — l'épuisement ne doit pas dépendre d'une fenêtre de 5 min. Un message
    # vibe dont les tentatives >= $VibeMaxAttempts est skippé + ack : la perte est
    # EXPLICITE (WARN), un humain peut re-dispatcher manuellement, la machine ne brûle
    # plus de crédits en boucle. Les WAKE-CLAUDE ne passent pas par ce filtre
    # (retry-gratuit : réessayer spawn-claude ne coûte rien).
    $vibeKept = @()
    $vibeExhausted = 0
    foreach ($msg in $actionable) {
        if ($msg.content -match '\[WAKE-VIBE\]') {
            $attempts = Get-VibeAttemptCount $msg.timestamp
            if ($attempts -ge $VibeMaxAttempts) {
                Write-Log "WARN" "[$ws] [WAKE-VIBE] exhausted (attempts=$attempts >= max=$VibeMaxAttempts, ts=$($msg.timestamp)) — consuming without re-fire (paid lane, #3277)."
                $vibeExhausted++
                continue
            }
        }
        $vibeKept += $msg
    }
    if ($vibeKept.Count -eq 0 -and $actionable.Count -gt 0) {
        Write-Log "INFO" "[$ws] All actionable messages exhausted (vibe attempts). Advancing lastAck to $latestTs."
        Set-LastAck $ws $latestTs
        return
    }
    $actionable = $vibeKept

    # Resolve workspace path so claude -p starts in the correct CWD.
    # #3761 remède 2 (décision coord 07/10 11:21Z) : irrésolvable = skip DÉFINITIF —
    # escalade UNE fois par (machine, workspace, message de réveil) sur le dashboard
    # machine (WARN), puis avance lastAck POUR CE message : la boucle chaude de
    # re-détection meurt, et le réveil n'est pas perdu (escaladé avec son id).
    # La file se vide en FIFO, un message par poll, une escalade chacun. Un échec
    # TRANSITOIRE (chemin résolu, spawn échoué) garde le comportement d'avant :
    # pas d'escalade, lastAck inchangé.
    $wsPath = Resolve-WorkspacePath $ws
    if ([string]::IsNullOrEmpty($wsPath)) {
        $triggerSkipMsg = $actionable | Sort-Object timestamp | Select-Object -First 1
        $escAuthor = $triggerSkipMsg.author.machineId
        $escKey = New-EscalationEntry $HeartbeatMachineId $ws $triggerSkipMsg.timestamp $escAuthor
        $escKeyFile = Get-EscalationKeyFile $ws
        if (-not (Test-Escalated $escKeyFile $escKey)) {
            $escContent = "[WARN][LISTENER][#3761] Réveil non délivrable, définitivement consommé." + "`r`n" +
                "- Workspace : ``$ws`` — aucun chemin résolu (map/env/self/auto-detect en échec). Ajouter une entrée dans ``$WorkspacePathsFile`` pointant vers un arbre DÉDIÉ au listener (remède 1, jamais un arbre de session)." + "`r`n" +
                "- Réveil consommé : ``[$($triggerSkipMsg.timestamp)] $escAuthor`` — lastAck avancé à ce message, pas de re-détection en boucle." + "`r`n" +
                "- Escalade unique par (machine, workspace, réveil) — ce message ne sera pas reposté."
            if ($DryRun) {
                Write-Log "DRYRUN" "[$ws] Would escalate on machine dashboard ($MachineDashboardFile): $escContent"
                try {
                    Write-Log "DRYRUN" "[$ws] Would tell the sender: $(New-UndeliveredWakeNotice $HeartbeatMachineId $ws $triggerSkipMsg)"
                } catch {
                    Write-Log "WARN" "[$ws] Sender notice preview failed (best-effort): $_"
                }
            } else {
                Add-EscalatedKey $escKeyFile $escKey 7
                try {
                    $escId = Write-MachineDashboardMessage $MachineDashboardFile $HeartbeatMachineId $escContent
                    if ($null -eq $escId) {
                        Write-Log "WARN" "[$ws] Definitive skip NOT posted (RSM CLI refusal - no file fallback, #5139)."
                    } else {
                        Write-Log "WARN" "[$ws] Definitive skip escalated once on machine dashboard (dedupe key on disk)."
                    }
                } catch {
                    Write-Log "WARN" "[$ws] Escalation post failed (best-effort, tally still counted): $_"
                }
                # #5713 : meme cle anti-repetition, try separe — aucun des deux
                # posts ne conditionne l'autre ni l'avance de lastAck.
                try {
                    $notice = New-UndeliveredWakeNotice $HeartbeatMachineId $ws $triggerSkipMsg
                    if (Send-WorkspaceWakeNotice $HeartbeatMachineId $ws $notice $triggerSkipMsg.timestamp $triggerSkipMsg.author.workspace) {
                        Write-Log "WARN" "[$ws] Sender told once on the workspace dashboard."
                    } else {
                        Write-Log "WARN" "[$ws] Sender notice NOT posted on the workspace dashboard (best-effort)."
                    }
                } catch {
                    Write-Log "WARN" "[$ws] Sender notice post failed (best-effort): $_"
                }
                Update-DailySkipCount $ListenerSkipsFile $ws ([DateTime]::UtcNow.ToString('yyyy-MM-dd'))
            }
        } elseif ($DryRun) {
            Write-Log "DRYRUN" "[$ws] Already escalated (dedupe key present) — no new message for [$($triggerSkipMsg.timestamp)] $escAuthor."
        }
        Write-Log "WARN" "[$ws] No on-disk workspace path resolved (file/env/self/auto-detect all failed). Definitive skip: escalated above, lastAck advanced to $($triggerSkipMsg.timestamp)."
        Set-LastAck $ws $triggerSkipMsg.timestamp
        return
    }

    # Cooldown check
    if (-not (Test-CooldownOk $ws)) {
        if (-not $Once) {
            # Queue the lane once, when the cooldown is over, instead of on every debounce tick.
            $delayMinutes = $CooldownMinutes
            try {
                $lastSpawn = Get-LastSpawn $ws
                if (-not [string]::IsNullOrEmpty($lastSpawn)) {
                    $remaining = $CooldownMinutes - ((Get-Date).ToUniversalTime() - [DateTime]::Parse($lastSpawn).ToUniversalTime()).TotalMinutes
                    if ($remaining -gt 0) { $delayMinutes = $remaining }
                }
            } catch { }
            $pending[$ws] = [DateTime]::UtcNow.AddMinutes($delayMinutes)
        }
        return
    }

    # #2004 Phase 2: Push the triggering message into spawn-claude instead of
    # asking the spawned agent to re-read the dashboard. We pick the OLDEST
    # actionable message (FIFO) — additional messages get processed at the next
    # trigger after lastAck advances.
    $triggerMsg = $actionable | Sort-Object timestamp | Select-Object -First 1
    $payloadObj = [pscustomobject]@{
        timestamp = $triggerMsg.timestamp
        author    = $triggerMsg.author
        content   = $triggerMsg.content
    }
    $payloadJson = $payloadObj | ConvertTo-Json -Depth 4 -Compress

    # #3202: [WAKE-VIBE] spawns the Vibe worker, not spawn-claude.ps1.
    # Detect early so DryRun logs the right target too.
    $isVibeWake = ($triggerMsg.content -match '\[WAKE-VIBE\]')

    if ($DryRun) {
        $payloadSize = $payloadJson.Length
        $dryTarget = if ($isVibeWake) { "start-vibe-worker.ps1 -ConfigPath <coursia.json>" } else { "$SpawnScript -Workspace $ws -WorkspacePath $wsPath" }
        Write-Log "DRYRUN" "[$ws] Would spawn: $dryTarget -MessagePayloadFile <${payloadSize}B JSON>"
        Set-LastAck $ws $latestTs
        return
    }

    # Persist payload to a temp file (avoid Windows command-line length limits
    # and quoting hell for multi-line markdown content).
    $payloadFile = Join-Path $env:TEMP "wake-claude-payload-$ws-$([guid]::NewGuid().ToString('N').Substring(0,8)).json"
    [System.IO.File]::WriteAllText($payloadFile, $payloadJson, [System.Text.UTF8Encoding]::new($false))

    if ($isVibeWake) {
        $effectiveSpawnScript = $VibeWorkerScript
        $vibeProfile = Join-Path $RepoRoot "scripts/scheduling/vibe-profiles/coursia.json"
        Write-Log "INFO" "[$ws] Invoking start-vibe-worker.ps1 (profile=$vibeProfile, payload=$payloadFile)..."
        $spawnArgs = @(
            "-ConfigPath", $vibeProfile,
            "-MessagePayloadFile", $payloadFile
        )
    } else {
        $effectiveSpawnScript = $SpawnScript
        Write-Log "INFO" "[$ws] Invoking spawn-claude.ps1 (cwd=$wsPath, payload=$payloadFile)..."
        $spawnArgs = @(
            "-Workspace", $ws,
            "-McpConfig", $McpConfig,
            "-WorkspacePath", $wsPath,
            "-MessagePayloadFile", $payloadFile
        )
    }

    # Real spawn — existence check on the effective script.
    # Remove the temp payload on this error path: it was written above, and returning
    # without spawning would otherwise leave it orphaned in %TEMP% (review #3203).
    if (-not (Test-Path $effectiveSpawnScript)) {
        Write-Log "ERROR" "[$ws] Spawn script not found: $effectiveSpawnScript"
        Remove-Item $payloadFile -Force -ErrorAction SilentlyContinue
        return
    }
    # Per-WAKE model selection (user mandate 2026-06-11): a `model=X` hint on the WAKE line
    # overrides spawn-claude's capable default (Sonnet/GLM) — e.g. `model=haiku` for trivial
    # tasks. No hint → spawn-claude picks its own default.
    # #3202: only the claude branch takes -Model. Get-WakeModelHint matches `model=X` on ANY
    # wake line, so an operator writing `[WAKE-VIBE] … model=haiku` (the routing doc presents
    # the suffix as generic) would otherwise pass -Model to the vibe worker and lose the wake
    # on a parameter-binding error.
    if (-not $isVibeWake) {
        $modelHint = Get-WakeModelHint $triggerMsg.content
        if (-not [string]::IsNullOrEmpty($modelHint)) {
            $spawnArgs += @("-Model", $modelHint)
            Write-Log "INFO" "[$ws] WAKE model hint applied: -Model $modelHint"
        }
    }

    # Fire-time cooldown arm: write lastrun BEFORE spawn so failed/in-flight
    # spawns still respect CooldownMinutes.  Without this, a non-zero exit leaves
    # both lastAck (message stays actionable) and lastrun (cooldown never starts)
    # untouched → the next loop iteration re-fires the same message indefinitely.
    Set-LastSpawn $ws

    # #3277 fix 4 : la tentative est comptée AVANT le spawn — un crash pendant le spawn
    # doit compter (sinon crash-loop = re-fire payé illimité). Rollback si SKIP.
    if ($isVibeWake) {
        Add-VibeAttempt $triggerMsg.timestamp
        Write-Log "INFO" "[$ws] [WAKE-VIBE] attempt recorded (ts=$($triggerMsg.timestamp))"
    }

    try {
        # #2368: pwsh (PS7) is absent on some machines (po-2027). Fall back to Windows
        # PowerShell 5.1, present everywhere. Safe only because the spawn target is now
        # engine-portable (ConvertFrom-JsonToDictionary above + in spawn-claude.ps1).
        $psHost = if (Get-Command pwsh -ErrorAction SilentlyContinue) { 'pwsh' } else { 'powershell' }
        $job = Start-WakeWorker $psHost $effectiveSpawnScript $spawnArgs
        $script:ActiveWake = @{
            Job = $job; Workspace = $ws; Timestamp = $triggerMsg.timestamp
            IsVibe = $isVibeWake; Remaining = $actionable.Count - 1
            ExitCode = $null
        }
        Write-Log "INFO" "[$ws] Worker queued; detection continues while completion is pending."
        return
    } catch {
        Write-Log "ERROR" "[$ws] Spawn failed: $_"
        return
    }

}

# One outstanding worker globally preserves the old concurrency ceiling. Pending
# workspaces remain coalesced in $pending while polling and heartbeats continue.
$script:ActiveWake = $null
function Start-WakeWorker {
    param([string]$HostExecutable, [string]$ScriptPath, [string[]]$ScriptArguments)
    Start-Job -ScriptBlock {
        param($HostExecutable, $ScriptPath, $ScriptArguments)
        $ErrorActionPreference = 'Stop'
        # Resolve before invocation: failure here proves no child was started.
        try {
            $hostCommand = Get-Command $HostExecutable -CommandType Application -ErrorAction Stop | Select-Object -First 1
            if (-not (Test-Path -LiteralPath $ScriptPath -PathType Leaf)) { throw 'Worker script missing' }
        } catch {
            [pscustomobject]@{ WakeWorkerExitCode = -2 }
            return
        }
        # Native stderr is not a terminating job error on Windows PowerShell 5.1.
        $ErrorActionPreference = 'Continue'
        & $hostCommand.Source -File $ScriptPath @ScriptArguments 2>&1 | ForEach-Object { "$_" }
        if ($null -ne $LASTEXITCODE) {
            [pscustomobject]@{ WakeWorkerExitCode = $LASTEXITCODE }
        }
    } -ArgumentList $HostExecutable, $ScriptPath, $ScriptArguments
}

function Receive-WakeCompletion {
    if ($null -eq $script:ActiveWake) { return }
    $active = $script:ActiveWake
    $job = $active.Job
    # Snapshot terminal state BEFORE draining: completion can race Receive-Job.
    # A marker arriving after a running snapshot is collected on the next tick.
    $terminal = $job.State -in @('Completed', 'Failed', 'Stopped')
    Receive-Job $job -ErrorAction SilentlyContinue | ForEach-Object {
        if ($null -ne $_.PSObject.Properties['WakeWorkerExitCode']) {
            $parsedExit = 0
            if ($null -ne $_.WakeWorkerExitCode -and [int]::TryParse([string]$_.WakeWorkerExitCode, [ref]$parsedExit)) {
                $active.ExitCode = $parsedExit
            }
        } else {
            Write-Host $_
        }
    }
    if (-not $terminal) { return }
    # A dead wrapper does not prove its native child exited. Keep exclusion
    # fail-closed when completion evidence is missing; never launch a replacement.
    if ($null -eq $active.ExitCode -or $active.ExitCode -eq 125 -or $job.State -ne 'Completed') {
        if (-not $active.ContainsKey('CompletionUnknown')) {
            $active.CompletionUnknown = $true
            Write-Log "ERROR" "[$($active.Workspace)] Worker completion unknown (job=$($job.State)); exclusion retained, no ACK or replacement."
            try {
                $notice = "[WARN][LISTENER] Fin du worker inconnue pour $($active.Workspace) (job=$($job.State)) ; exclusion maintenue, aucun réveil ne sera lancé."
                $posted = Write-MachineDashboardMessage $MachineDashboardFile $HeartbeatMachineId $notice
                if ($null -eq $posted) { Write-Log "WARN" "[$($active.Workspace)] Machine dashboard notice not posted." }
            } catch {
                Write-Log "WARN" "[$($active.Workspace)] Machine dashboard notice failed: $_"
            }
        }
        return
    }
    $exitCode = $active.ExitCode
    $ws = $active.Workspace
    $isVibeWake = $active.IsVibe
    $triggerMsg = @{ timestamp = $active.Timestamp }
    $remainingCount = $active.Remaining
    Remove-Job $job
    $script:ActiveWake = $null
    # #4343: a boot cycle answers no dashboard message - nothing to ACK or re-read.
    if ($active.Kind -eq 'boot') {
        Write-Log "INFO" "[boot-cycle] [$ws] Cycle ended with exit $exitCode."
        return
    }
    # Retry/re-read even if the dashboard did not change during execution.
    if (-not $Once) { $pending[$ws] = [DateTime]::UtcNow.AddSeconds(-$DebounceSeconds - 1) }

    # #3277 fix 3 : exit 75 = SKIP du worker (un worker vivant détient le lock). Le
    # dispatch n'est PAS consommé (pas d'ack) ET la tentative est retirée — le travail
    # est en cours ailleurs, le re-fire après cooldown livrera le résultat manquant.
    if ($exitCode -eq 75) {
        if ($isVibeWake) { Remove-VibeAttempt $triggerMsg.timestamp }
        Write-Log "INFO" "[$ws] Worker SKIPped (exit 75 — lock held by a live worker). lastAck NOT advanced, attempt rolled back."
        return
    }

    if ($exitCode -eq 0) {
        # FIFO head, not the batch tail: the spawn above consumed ONLY $triggerMsg
        # (the OLDEST actionable message). Acking $latestTs — the NEWEST of the
        # batch — pushes every message between the two under the marker, where the
        # `$msgTs -le $ackTs` filter above makes them permanently non-actionable:
        # silent loss, no WARN, no retry. Measured 2026-09-12 on CoursIA: the
        # coordinator posted 9 [WAKE-VIBE] fournees in 4 min, the listener spawned
        # for the first, acked the ninth, and 7 grains (13 h of paid lane) were
        # swallowed. Acking the handled message keeps the rest actionable, which is
        # exactly what the FIFO comment at $triggerMsg already promises.
        Set-LastAck $ws $triggerMsg.timestamp
        Write-Log "INFO" "[$ws] Spawn completed. lastAck advanced to $($triggerMsg.timestamp) (FIFO head). $remainingCount other actionable message(s) stay pending for the next trigger."
    } else {
        Write-Log "WARN" "[$ws] Spawn exited with code $exitCode. lastAck NOT advanced."
    }
}

# ========== FILESYSTEMWATCHER SETUP ==========

if ([string]::IsNullOrEmpty($SharedPath) -or -not (Test-Path $SharedPath)) {
    Write-Log "ERROR" "SharedPath not set or missing: $SharedPath. Set ROOSYNC_SHARED_PATH."
    exit 1
}

$dashboardDir = Join-Path $SharedPath "dashboards"
if (-not (Test-Path $dashboardDir)) {
    Write-Log "ERROR" "Dashboards directory not found: $dashboardDir"
    exit 1
}

$wsList = Resolve-Workspaces
if ($wsList.Count -eq 0) {
    Write-Log "ERROR" "No workspaces to watch. Set -Workspaces or DASHBOARD_WATCHER_WORKSPACES."
    exit 1
}

Write-Log "INFO" "Dashboard Listener starting (#2004)"
Write-Log "INFO" "Watch: $dashboardDir | Workspaces: $($wsList -join ', ') | Tags: [$AllowedTags]"
Write-Log "INFO" "Debounce: ${DebounceSeconds}s | Cooldown: ${CooldownMinutes}min | DryRun: $DryRun"
Write-Log "INFO" "WorkspacePathsFile: $WorkspacePathsFile (exists=$(Test-Path $WorkspacePathsFile))"

# Pre-resolve all workspace paths to surface mapping issues at startup
foreach ($ws in $wsList) {
    $p = Resolve-WorkspacePath $ws
    if ([string]::IsNullOrEmpty($p)) {
        Write-Log "WARN" "[$ws] No path resolved at startup — spawns will be skipped until an entry is added to $WorkspacePathsFile."
    } else {
        Write-Log "INFO" "[$ws] resolved to $p"
    }
}

# Synchronized hashtable for pending workspace changes
$pending = [hashtable]::Synchronized(@{})

# Create FileSystemWatcher
$watcher = New-Object System.IO.FileSystemWatcher
$watcher.Path = $dashboardDir
$watcher.Filter = "workspace-*.md"
$watcher.NotifyFilter = [System.IO.NotifyFilters]::LastWrite -bor [System.IO.NotifyFilters]::FileName
$watcher.EnableRaisingEvents = $true

# Event handler: record workspace + timestamp
$action = {
    $fileName = $Event.SourceEventArgs.Name
    if ($fileName -match '^workspace-(.+)\.md$') {
        $ws = $Matches[1]
        $pending[$ws] = [DateTime]::UtcNow
    }
}

Register-ObjectEvent -InputObject $watcher -EventName Changed -Action $action | Out-Null
Register-ObjectEvent -InputObject $watcher -EventName Created -Action $action | Out-Null

# ========== FALLBACK POLLING STATE ==========

# FileSystemWatcher doesn't fire on GDrive virtual filesystem.
# Fallback: check LastWriteTime of each workspace file every $PollIntervalSeconds.
$PollIntervalSeconds = 20
$lastPollTime = [DateTime]::MinValue
# #2431 follow-up: decouple the GDrive liveness heartbeat from the 20s poll cadence.
# Polling must stay snappy (20s) for [WAKE-CLAUDE] responsiveness, but a wake-listener is
# NOT a real-time service — fleet coordination runs on 2h+ crons, so minute-by-minute
# proof-of-life is pointless and writing the shared heartbeat to GDrive that often = churn.
# A 5min ping is ample: the coordinator only flags a listener dead after ~2h of silence (the span
# of most fleet crons; -StaleSeconds 7200 in diagnose-wake-listener.ps1), and a genuinely dead
# wrapper self-heals within 15min via the schtask repeat trigger regardless.
$HeartbeatIntervalSeconds = if ($env:DASHBOARD_HEARTBEAT_INTERVAL_SECONDS) { [int]$env:DASHBOARD_HEARTBEAT_INTERVAL_SECONDS } else { 300 }
$lastHeartbeatTime = [DateTime]::MinValue
$lastWriteCache = @{}

# #3761 (exit-99, po-2027 07/10 00:43Z): the dashboard-file reads used to build the path and
# probe it inline. A null on either step raised an uncaught parameter-binding error
# ("Cannot bind argument to parameter 'Path' because it is null") that killed the process: the
# wrapper logs "exit code 99" and restarts after 60s, re-running the startup sweep every time.
# The exact null source was never established and is not needed - the read simply had no guard.
# Both steps now live behind the guard below, so a transient hiccup costs one skipped tick,
# never a process death. An absent file stays silent, exactly as before; a null/empty path is
# an anomaly and warns - throttled, so a persistent one cannot become a hot WARN loop (#3761
# remedy 2).
$script:lastPollPathWarnAt = [DateTime]::MinValue
function Get-DashboardFileLWT {
    param([string]$DashboardDir, [string]$Workspace)
    # G-C #4131 site 3 : la carte PG du tick d'abord (dernier message vivant,
    # maj une fois par tick par Update-PollMaxCreatedCache). Semantique plus
    # juste que le mtime fichier : une condensation (archivage) change le
    # fichier sans ajouter de message — le poll PG ne re-declenche pas une
    # re-lecture fantome. $null dans la carte = aucun message vivant = rien
    # a faire (equivalent fichier absent). Repli : le mtime fichier ci-dessous.
    if ($null -ne $script:PollMaxCreatedCache -and $script:PollMaxCreatedCache.ContainsKey($Workspace)) {
        return $script:PollMaxCreatedCache[$Workspace]
    }
    $path = $null
    try { $path = Join-Path $DashboardDir "workspace-$Workspace.md" } catch { $path = $null }
    if ([string]::IsNullOrEmpty($path)) {
        $nowUtc = (Get-Date).ToUniversalTime()
        if (($nowUtc - $script:lastPollPathWarnAt).TotalMinutes -ge 5) {
            $script:lastPollPathWarnAt = $nowUtc
            Write-Log "WARN" "Dashboard path resolved to null/empty - read skipped, not fatal (#3761 exit-99)."
        }
        return $null
    }
    try {
        if (Test-Path $path) { return (Get-Item $path).LastWriteTimeUtc }
    } catch { return $null }
    return $null
}

# G-C #4131 site 3 (seed) : la carte PG du premier tick se construit AVANT le
# seed du cache mtime — le poll et son seed doivent lire la meme source.
Update-PollMaxCreatedCache $wsList
foreach ($ws in $wsList) {
    $lwt = Get-DashboardFileLWT $dashboardDir $ws
    if ($null -ne $lwt) { $lastWriteCache[$ws] = $lwt }
}

# ========== LIVENESS HEARTBEAT (#2431) ==========
# Truthful liveness: written periodically from INSIDE the main loop, not just
# once at start/exit by the wrapper. The wrapper-level heartbeat went stale within
# ~1 min even while the listener was healthy, making a live listener look dead.
#   - Local file  → wrapper / diagnostics confirm this listener is alive.
#   - Shared file → the coordinator (ai-01) reads every machine's listener across
#                   GDrive and flags stale ones (#2431 observability criterion).
$HeartbeatMachineId = if ($env:ROOSYNC_MACHINE_ID) {
    $env:ROOSYNC_MACHINE_ID.ToLowerInvariant()
} elseif ($env:COMPUTERNAME) {
    $env:COMPUTERNAME.ToLowerInvariant()
} else {
    "unknown-machine"
}

# ========== #5139 : UN SIEGE SOUS UN ALIAS NE TOURNE PAS ==========
# $HeartbeatMachineId alimente le heartbeat partage ET la cible d'escalade
# (machine-<id>.md). Un id court d'alias (ai-01, po-2024, web2) n'est pas une
# cle canonique : la CLI refuse chaque poste sur machine-<alias> (#5139) et,
# depuis rx#5817, le refus n'est plus contourne par le repli fichier — les
# escalades du listener seraient perdues en journal WARN pendant des jours.
# Le refus est donc pose au demarrage, une fois, visible : exit 78, que le
# wrapper reconnait pour arreter sa chaine (comme le 75 du mutex) au lieu de
# redemarrer en boucle.
function Get-MachineAliasRefusal([string]$MachineId) {
    # Miroir du verdict #5139 « alias » du sous-module (dashboard.ts :
    # SHORT_MACHINE_ALIAS -> canonique = 'myia-<id>'). Rend l'id canonique a
    # utiliser quand $MachineId est un alias court, sinon $null. Une graphie
    # de casse (MYIA-PO-2023) est deja pliee en minuscules par l'appelant :
    # jamais un alias.
    $id = ([string]$MachineId).Trim().ToLowerInvariant()
    if ($id -match '^(?:ai-[0-9]+|po-[0-9]{4}|web[0-9]+)$') { return "myia-$id" }
    return $null
}
$aliasCanonical = Get-MachineAliasRefusal $HeartbeatMachineId
if ($null -ne $aliasCanonical) {
    Write-Log "ERROR" "Machine id '$HeartbeatMachineId' is a short alias of '$aliasCanonical' (#5139): refusing to start under an alias — escalations to machine-$HeartbeatMachineId would be refused by the CLI. Set ROOSYNC_MACHINE_ID=$aliasCanonical (or rename the host) and restart the listener. Exiting 78."
    Release-SingleInstance $script:SingleInstance
    exit 78
}
$LocalHeartbeatFile = Join-Path $LockDir "dashboard-listener.heartbeat"
$SharedHeartbeatDir = Join-Path $SharedPath "listener-heartbeats"
$SharedHeartbeatFile = Join-Path $SharedHeartbeatDir "$HeartbeatMachineId.heartbeat"
# #3761 remèdes 2+3 : cible d'escalade (dashboard MACHINE — jamais global) + tally skips.
$MachineDashboardFile = Join-Path (Join-Path $SharedPath "dashboards") "machine-$HeartbeatMachineId.md"
$ListenerSkipsFile = Join-Path $LockDir "listener-skips.txt"

function Write-ListenerHeartbeat {
    $ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    # Local — best effort, must never break the loop.
    try {
        [System.IO.File]::WriteAllText($LocalHeartbeatFile, $ts, [System.Text.UTF8Encoding]::new($false))
    } catch {
        Write-Log "WARN" "Failed to write local heartbeat: $_"
    }
    # Shared (GDrive) — best effort; GDrive may be briefly unavailable.
    try {
        if (-not (Test-Path $SharedHeartbeatDir)) {
            New-Item -ItemType Directory -Path $SharedHeartbeatDir -Force | Out-Null
        }
        [System.IO.File]::WriteAllText($SharedHeartbeatFile, $ts, [System.Text.UTF8Encoding]::new($false))
    } catch {
        Write-Log "WARN" "Failed to write shared heartbeat ($SharedHeartbeatFile): $_"
    }
    # #3761 remède 3 : miroir du tally de skips à côté du heartbeat partagé — lecture
    # fleet health (check-all-listeners.ps1). Best-effort, comme le heartbeat lui-même.
    try {
        if (Test-Path $ListenerSkipsFile) {
            if (-not (Test-Path $SharedHeartbeatDir)) {
                New-Item -ItemType Directory -Path $SharedHeartbeatDir -Force | Out-Null
            }
            Copy-Item $ListenerSkipsFile (Join-Path $SharedHeartbeatDir "$HeartbeatMachineId.skips") -Force
        }
    } catch {
        Write-Log "WARN" "Failed to mirror skips tally: $_"
    }
}

Write-Log "INFO" "Heartbeat: local=$LocalHeartbeatFile | shared=$SharedHeartbeatFile"

# ========== BOOT CYCLE (#4343) ==========

. (Join-Path $scriptDir "boot-cycle.ps1")
try {
    Initialize-BootCycle -ConfigPath $BootCycleConfig -LockDir $LockDir -SpawnScript $SpawnScript `
        -McpConfig $McpConfig -Machine $HeartbeatMachineId -DryRun:$DryRun
} catch {
    Write-Log "WARN" "[boot-cycle] Initialisation failed, feature off: $_"
}
$lastBootTick = [DateTime]::MinValue

# ========== MAIN LOOP ==========

function Invoke-PendingWakeWorkspaces {
    param([string[]]$Workspaces)
    foreach ($workspace in $Workspaces) {
        if ($null -ne $script:ActiveWake) { break }
        $pending.Remove($workspace)
        try {
            Invoke-ProcessWorkspace $workspace
        } catch {
            Write-Log "ERROR" "[$workspace] Unhandled error: $_"
        }
    }
}

$running = $true

try {
    # Initial sweep on startup
    Write-Log "INFO" "Running initial sweep..."
    Write-ListenerHeartbeat
    foreach ($ws in $wsList) {
        $pending[$ws] = [DateTime]::UtcNow.AddSeconds(-$DebounceSeconds - 1)
    }

    while ($running) {
        $now = [DateTime]::UtcNow
        $toProcess = @()
        Receive-WakeCompletion

        # Find workspaces whose debounce has expired
        foreach ($ws in @($pending.Keys)) {
            # Only process workspaces we care about
            if ($wsList -notcontains $ws) {
                $pending.Remove($ws)
                continue
            }
            $changedAt = $pending[$ws]
            if (($now - $changedAt).TotalSeconds -ge $DebounceSeconds) {
                $toProcess += $ws
            }
        }

        # Process expired workspaces
        Invoke-PendingWakeWorkspaces $toProcess

        # #4343: once a minute, and after the wakes so a waiting message goes first.
        if (($now - $lastBootTick).TotalSeconds -ge 60) {
            $lastBootTick = $now
            try { Invoke-BootCycleTick $now } catch { Write-Log "ERROR" "[boot-cycle] Tick failed: $_" }
        }

        if ($Once -and ($script:ActiveWake.CompletionUnknown -or ($null -eq $script:ActiveWake -and $pending.Count -eq 0))) {
            Write-Log "INFO" "-Once mode: exiting after processing pending."
            break
        }

        # #2431 follow-up: refresh liveness heartbeat on its own (slower) cadence,
        # not on every 20s poll — cuts GDrive heartbeat traffic ~3x.
        if (($now - $lastHeartbeatTime).TotalSeconds -ge $HeartbeatIntervalSeconds) {
            $lastHeartbeatTime = $now
            Write-ListenerHeartbeat
        }

        # Fallback polling: check LastWriteTime every $PollIntervalSeconds
        if (($now - $lastPollTime).TotalSeconds -ge $PollIntervalSeconds) {
            $lastPollTime = $now
            # G-C #4131 site 3 : une requete PG groupee par tick, avant les
            # comparaisons (Get-DashboardFileLWT consulte la carte du tick).
            Update-PollMaxCreatedCache $wsList
            foreach ($ws in $wsList) {
                $currentLWT = Get-DashboardFileLWT $dashboardDir $ws
                if ($null -ne $currentLWT) {
                    $cachedLWT = if ($lastWriteCache.ContainsKey($ws)) { $lastWriteCache[$ws] } else { [DateTime]::MinValue }
                    if ($currentLWT -ne $cachedLWT) {
                        # File was modified — add to pending if not already
                        if (-not $pending.ContainsKey($ws)) {
                            Write-Log "INFO" "[$ws] File change detected via polling (LWT: $currentLWT)"
                        }
                        $pending[$ws] = $now
                        $lastWriteCache[$ws] = $currentLWT
                    }
                }
            }
        }

        Start-Sleep -Seconds 1
    }
} finally {
    # Do not release the listener exclusion while its worker is still alive.
    if ($null -ne $script:ActiveWake) {
        Write-Log "WARN" "Waiting for outstanding worker before releasing listener exclusion."
        # An unknown completion never resolves: waiting for it would spin forever.
        while ($null -ne $script:ActiveWake -and -not $script:ActiveWake.CompletionUnknown) {
            Receive-WakeCompletion
            if ($null -ne $script:ActiveWake) { Start-Sleep -Seconds 1 }
        }
        if ($script:ActiveWake.CompletionUnknown) {
            Write-Log "ERROR" "[$($script:ActiveWake.Workspace)] Leaving with worker completion unknown: no ACK."
        }
    }
    Write-Log "INFO" "Dashboard Listener shutting down."
    $watcher.EnableRaisingEvents = $false
    $watcher.Dispose()
    Get-EventSubscriber | Where-Object { $_.SourceObject -eq $watcher } | Unregister-Event -ErrorAction SilentlyContinue
    Get-Job | Where-Object { $_.Name -like "*FileSystemWatcher*" } | Remove-Job -Force -ErrorAction SilentlyContinue
    Release-SingleInstance $script:SingleInstance
}
