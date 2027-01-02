<#
.SYNOPSIS
    Lance un audit meta-analyse via Claude Code (Tier Meta-Analyst de l'architecture 3x2)

.DESCRIPTION
    Issue #551 - Meta-Analyst tier

    Ce script :
    1. Analyse la flotte entiere : dashboards et messages d'abord, puis conversations (#3110)
    2. Effectue une analyse croisee des deux harnais
    3. Poste les findings sur le dashboard workspace (depuis #1818, INTERCOM deprecated)
    4. Propose des issues GitHub avec label needs-approval si applicable

    Frequence : 72h
    Model : Sonnet (zero-scheduled-opus policy 2026-05-25 — credit Anthropic reserve aux agents interactifs)
    Machines : TOUTES

    MODEL POLICY (zero-scheduled-opus 2026-05-25):
    - Thread principal sur Sonnet (analyse traces, detection incoherences)
    - Recommandations architecturales : rester sur Sonnet (suffisant pour harnais actuel)
    - Aucune escalade Opus en schedule : le credit Anthropic est reserve aux agents interactifs (ai-01 + po-2025 a la demande)

.PARAMETER Model
    Modele Claude a utiliser (defaut: sonnet)

.PARAMETER DryRun
    Mode simulation sans execution reelle

.EXAMPLE
    .\start-meta-audit.ps1
    # Lance l'audit meta-analyse en mode Sonnet (baseline)

.EXAMPLE
    .\start-meta-audit.ps1 -Model "sonnet" -DryRun
    # Simulation (zero-scheduled-opus policy 2026-05-25 : pas d'opus en schedule)

.NOTES
    Auteur: Claude Code (myia-ai-01)
    Date: 2026-03-04
    Version: 1.2.0
    Issue: #551
    Fix: INTERCOM→dashboard workspace (#1818)
    Fix: #3142 — rapport non perdu si RSM absent au spawn :
      (1) pre-flight ensure-build-fresh (cause reproductible connue, #2822, datapoint po-2023 2026-08-18)
      (2) branche de degradation prompt -> fallback .claude/local/META-INTERCOM-{MACHINE}.md [FALLBACK]
      (3) post-run grep JSONL session pour mcp__roo-state-manager -> alerte log si 0 hit sans fallback
    Fix: #3142 v2 — durcissements de c.237 (coordinateur):
      (1) ciblage déterministe via --session-id <uuid> + lecture <projectdir>/<uuid>.jsonl
          (finding web1 c.282, prioritaire — heuristique marqueur "META-ANALYSTE Claude Code"
          avait 7x collisions mesurées dans la session executor web1, et toutes les sessions
          qui lisent le prompt l'ont aussi. Selection heuristique par marqueur = non-fiable
          post-merge puisque le marqueur vit sur main.)
      (2) borne temporelle (Get-Item $FallbackFile).LastWriteTime -ge $StartTime
          (finding po-2023 c.236 — Test-Path seul + Contains [FALLBACK] accepte un fallback
          périmé d'un cycle précédent comme valide, ce qui masque silencieusement les
          répétitions de panne.)
    Fix: #5492 — verdict de sortie (Get-MetaAuditVerdict), plus de SUCCESS inconditionnel :
      (1) code enfant non nul -> === META-AUDIT FAILED (child exit N) ===, exit 1 (le code
          enfant reste dans le diagnostic) ; le timeout existant reste exit 2. Le handle du
          processus est cache juste apres le spawn (sous PS 5.1, sans cache, ExitCode
          se lit $null) ; un code illisible (-1) est un echec, jamais un 0.
      (2) enfant a 0 SANS preuve de rapport attribuable A CE TIR (append roosync_dashboard
          tool_use dans le JSONL de CETTE session dont le tool_result n'est pas is_error —
          un append REFUSE est une tentative, pas un rapport —, ou [FALLBACK] frais de ce
          run) -> === META-AUDIT REPORT-UNCONFIRMED ===, exit 3. Un appel MCP quelconque,
          une sortie texte ou un rapport antérieur ne confirment pas le rapport.
      (3) canal inobservable (JSONL de session non identifie) -> meme verdict non confirme,
          sans declarer une perte (pas d'alerte RAPPORT DE CYCLE PERDU).
      Pinned par scripts/scheduling/start-meta-audit.Tests.ps1 (banc Pester isole).
    Fix: #5734 (decision ai-01 2026-12-25) : l'etape `messages\outbox` est retiree. Ce dossier
      n'existe sur aucun siege (racine partagee identique pour toute la flotte) et rien ne le
      lit : les messages RooSync vivent en PostgreSQL. La branche part avec le marqueur
      [RAPPORT-ROOSYNC-NON-ENVOYE] et les trois messages de #5739 qui ne decrivaient que son
      absence. Un verdict non SUCCESS poste UN [WARN] sur le dashboard workspace DEPUIS le
      lanceur, via rsm-dashboard-append.mjs (un enfant mort ne peut pas poster pour lui-meme) :
      verdict, code de sortie enfant, chemin du log. Un post en echec = ligne ERROR, verdict et
      code de sortie inchanges. SUCCESS ne poste rien : le rapport du tir est deja au dashboard.
#>

[CmdletBinding()]
param(
    [string]$Model = "sonnet",
    [switch]$DryRun = $false
)

# Configuration
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Resolve-Path "$ScriptDir\..\.."
# #5492 bench seam: CLAUDE_META_AUDIT_CLAUDE_BIN pins the child image (the fake claude of
# scripts/scheduling/start-meta-audit.Tests.ps1). Unset in production, where the candidates
# below resolve as before; no scheduled task or fleet config ever sets it.
$ClaudeBinOverride = $env:CLAUDE_META_AUDIT_CLAUDE_BIN
# #3345 D1: spawn-cwd guard (see path-guards.ps1) — Claude Code refuses its own
# isolation worktree when the child cwd's drive letter case mismatches git's toplevel.
. (Join-Path $ScriptDir '..\common\path-guards.ps1')
$LogDir = if (-not [string]::IsNullOrWhiteSpace($env:CLAUDE_META_AUDIT_LOG_DIR)) {
    $env:CLAUDE_META_AUDIT_LOG_DIR
} else {
    Join-Path $RepoRoot "outputs\scheduling\logs"
}

# Fix #726: Load ROOSYNC_MACHINE_ID from .env (primary), with COMPUTERNAME fallback
$EnvPath = Join-Path $RepoRoot "mcps\internal\servers\roo-state-manager\.env"
$MachineName = 'unknown'

if (Test-Path $EnvPath) {
    $EnvLine = Get-Content $EnvPath | Where-Object { $_ -match '^ROOSYNC_MACHINE_ID=' }
    if ($EnvLine) {
        $MachineName = ($EnvLine -split '=', 2)[1].Trim().ToLower()
    }
}

if ($MachineName -eq 'unknown' -and $env:COMPUTERNAME) {
    $MachineName = $env:COMPUTERNAME.ToLower()
}

# Creer repertoire logs si necessaire
if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir | Out-Null
}

# One stamp per run: the log file name and, for a non-SUCCESS verdict, the stable
# --message-id of the [WARN] the launcher posts (#5734: a re-post of the same id is a no-op).
$RunStamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$LogFile = Join-Path $LogDir "meta-audit-$RunStamp.log"
# #5734: the workspace dashboard the [WARN] goes to is named after the repository leaf.
$WorkspaceName = Split-Path -Leaf $RepoRoot.Path

# === Concurrency Guard: skip if another meta-audit is already running ===
$LockFile = Join-Path $LogDir "meta-audit.lock"
if (Test-Path $LockFile) {
    try {
        $LockContent = Get-Content $LockFile -Raw | ConvertFrom-Json
        if ($LockContent.pid) {
            $ExistingProcess = Get-Process -Id $LockContent.pid -ErrorAction SilentlyContinue
            if ($ExistingProcess) {
                $StartedAt = $LockContent.startedAt
                Write-Host "[SKIP] Another meta-audit is already running (PID $($LockContent.pid), started $StartedAt)" -ForegroundColor Yellow
                exit 0
            }
        }
    } catch {
        # Stale or corrupt lock file - proceed
    }
    Remove-Item $LockFile -Force -ErrorAction SilentlyContinue
}
# Acquire lock
@{ pid = $PID; startedAt = (Get-Date -Format "o"); machine = $MachineName } | ConvertTo-Json | Set-Content $LockFile -Force

function Write-Log {
    param([string]$Message, [string]$Level = "INFO")
    $Timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $LogMessage = "[$Timestamp] [$Level] $Message"
    Write-Host $LogMessage
    Add-Content -Path $LogFile -Value $LogMessage
}

function Test-ClaudeCLI {
    # #5492 bench seam: an explicit override is probed alone (no fall-through to the host's
    # real claude). Unset -> the production resolution below.
    if (-not [string]::IsNullOrWhiteSpace($ClaudeBinOverride)) {
        try {
            $OverrideVersion = & $ClaudeBinOverride --version 2>&1
            $OverrideRc = $LASTEXITCODE
            Write-Log "Claude CLI: $OverrideVersion"
            # A probe that EXITS non-zero (while printing an error) is not a usable CLI:
            # `&` does not throw on a non-zero native exit, so the code has to be read.
            if ($null -ne $OverrideRc -and $OverrideRc -ne 0) {
                Write-Log "Claude CLI override ${ClaudeBinOverride}: --version exit $OverrideRc" "WARN"
                return $false
            }
            return $true
        } catch {
            Write-Log "Claude CLI sans reponse via ${ClaudeBinOverride}: $_" "WARN"
            return $false
        }
    }
    # Probe a LAUNCHABLE image, not the bare word `claude`: on a seat where the CLI is not on PATH
    # (po-2027, 30/11: "claude n'est pas reconnu", exit 1 in 4 s) the VS Code native binary still
    # exists, and the launch block below already knows how to find it. Same resolution order.
    $ProbeCandidates = @(
        (Get-ChildItem -Path "$env:USERPROFILE/.vscode/extensions/anthropic.claude-code-*-win32-x64/resources/native-binary/claude.exe" -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 1).FullName,
        (Get-Command claude.cmd -ErrorAction SilentlyContinue | Select-Object -First 1).Source
    )
    foreach ($Probe in $ProbeCandidates) {
        if (-not $Probe) { continue }
        try {
            $Version = & $Probe --version 2>&1
            $ProbeRc = $LASTEXITCODE
            Write-Log "Claude CLI: $Version"
            if ($null -eq $ProbeRc -or $ProbeRc -eq 0) { return $true }
            Write-Log "Claude CLI ${Probe}: --version exit $ProbeRc" "WARN"
        } catch {
            Write-Log "Claude CLI sans reponse via ${Probe}: $_" "WARN"
        }
    }
    Write-Log "Claude CLI non disponible: ni binaire natif de l'extension VS Code, ni sur le PATH" "ERROR"
    return $false
}

function Get-MetaAuditVerdict {
    # #5492: the launcher's exit verdict, pure (no I/O) so the bench can pin it directly.
    #   ChildExitCode != 0                              -> CHILD-FAILED,       exit 1
    #   child 0 + report proof of THIS run              -> SUCCESS,            exit 0
    #     proof = a roosync_dashboard append tool_use in THIS session's JSONL whose own
    #     tool_result is not is_error (an append that was REFUSED is an attempt, not a
    #     published report), or a fresh [FALLBACK] file written by this run. Any other RSM
    #     call, textual output, an earlier report or an unconfirmed append does NOT confirm
    #     this run's report.
    #   child 0 + no proof (channel observed or not)    -> REPORT-UNCONFIRMED, exit 3
    # The timeout (exit 2) is decided earlier and never reaches this function.
    param(
        [int]$ChildExitCode,
        [int]$ReportAppendCount,
        [bool]$FallbackFresh,
        [bool]$ChannelObserved,
        # appends whose tool_result says is_error (diagnostic of the unconfirmed verdict)
        [int]$RefusedAppendCount = 0,
        # how the session JSONL was picked: 'UUID' (--session-id) or 'heuristique (marqueur)'
        [string]$SessionSelection = 'UUID'
    )
    if ($ChildExitCode -ne 0) {
        return [pscustomobject]@{
            Verdict  = 'CHILD-FAILED'
            ExitCode = 1
            Banner   = "=== META-AUDIT FAILED (child exit $ChildExitCode) ==="
            Detail   = "l'enfant a termine sur le code $ChildExitCode - rapport de ce tir non confirme"
        }
    }
    if ($ReportAppendCount -gt 0) {
        return [pscustomobject]@{
            Verdict  = 'SUCCESS'
            ExitCode = 0
            Banner   = '=== META-AUDIT SUCCESS ==='
            Detail   = "$ReportAppendCount append(s) roosync_dashboard confirme(s) par leur tool_result dans le JSONL de la session (selection $SessionSelection)"
        }
    }
    if ($FallbackFresh) {
        return [pscustomobject]@{
            Verdict  = 'SUCCESS'
            ExitCode = 0
            Banner   = '=== META-AUDIT SUCCESS ==='
            Detail   = '[FALLBACK] frais de ce run (rapport machine-local uniquement)'
        }
    }
    if ($ChannelObserved) {
        $Why = "enfant a 0 sans rapport attribuable a ce tir : 0 append(s) roosync_dashboard confirme(s) dans le JSONL de la session (selection $SessionSelection), aucun [FALLBACK] frais"
        if ($RefusedAppendCount -gt 0) {
            $Why = "enfant a 0 sans rapport attribuable a ce tir : $RefusedAppendCount append(s) roosync_dashboard refuse(s) par leur tool_result (is_error) - tentative sans publication ; 0 confirme(s), aucun [FALLBACK] frais (selection $SessionSelection)"
        }
    } else {
        $Why = "enfant a 0 ; canal de rapport inobservable (JSONL de session non identifie) - rapport non confirme, perte non declaree"
    }
    return [pscustomobject]@{
        Verdict  = 'REPORT-UNCONFIRMED'
        ExitCode = 3
        Banner   = '=== META-AUDIT REPORT-UNCONFIRMED ==='
        Detail   = $Why
    }
}

function Publish-MetaAuditWarn {
    # #5734 (decision ai-01 2026-12-25): ONE [WARN] on the workspace dashboard for a run whose
    # verdict is not SUCCESS, posted by the LAUNCHER through rsm-dashboard-append.mjs (the CLI
    # the pre-flight and the monitors already use) — a child that died cannot post for itself.
    # Best effort, and that is the contract: every failure is logged ERROR here and returns
    # $false; the caller changes neither the verdict nor the exit code. $true only when the
    # CLI answered exit 0.
    param([Parameter(Mandatory)][string]$Content, [Parameter(Mandatory)][string]$MessageId)

    $CliPath = Join-Path $RepoRoot "mcps\internal\servers\roo-state-manager\scripts\rsm-dashboard-append.mjs"
    # A launchable image, not the first `node` on PATH: Start-Process cannot run a .ps1 shim
    # (same resolution rule as the claude image below).
    $NodeCmd = Get-Command node -All -ErrorAction SilentlyContinue |
        Where-Object { ([System.IO.Path]::GetExtension($_.Source).ToLowerInvariant() -in @('.exe', '.cmd', '.bat', '.com')) } |
        Select-Object -First 1
    if (-not (Test-Path $CliPath)) {
        Write-Log "Post #5734 NON envoye: CLI introuvable ($CliPath)" "ERROR"
        return $false
    }
    if (-not $NodeCmd) {
        Write-Log "Post #5734 NON envoye: node introuvable sur le PATH" "ERROR"
        return $false
    }

    $NoteFile = Join-Path $LogDir "meta-audit-warn-$RunStamp.txt"
    $OutFile = Join-Path $LogDir "meta-audit-warn-$RunStamp.out.txt"
    $ErrFile = Join-Path $LogDir "meta-audit-warn-$RunStamp.err.txt"
    try {
        [System.IO.File]::WriteAllText($NoteFile, $Content, [System.Text.UTF8Encoding]::new($false))
        # The two paths are quoted: Windows PowerShell 5.1 joins -ArgumentList with spaces and
        # quotes nothing, so a path holding a space would be cut in two. The handle is read
        # right after the launch (under 5.1 the ExitCode reads $null otherwise, #5492) and the
        # wait is BOUNDED: a hung CLI must not hold the run past its own verdict.
        $Proc = Start-Process -FilePath $NodeCmd.Source `
            -ArgumentList @(('"{0}"' -f $CliPath), '--machine', $MachineName, '--dashboard', "workspace:$WorkspaceName", '--message-id', $MessageId, '--author-workspace', $WorkspaceName, '--content-file', ('"{0}"' -f $NoteFile)) `
            -NoNewWindow -PassThru -RedirectStandardOutput $OutFile -RedirectStandardError $ErrFile
        try { $null = $Proc.Handle } catch { }
        $TimedOut = -not $Proc.WaitForExit(120000)
        if ($TimedOut) { try { $Proc.Kill() } catch { } }
    } catch {
        Write-Log "Post #5734 NON envoye: lancement du CLI impossible ($($_.Exception.Message))" "ERROR"
        return $false
    }

    # A code that could not be read is named: an empty "exit=" would read like a value.
    $CliExit = 'timeout'
    if (-not $TimedOut) {
        $Code = $null
        try { $Code = $Proc.ExitCode } catch { }
        if ($null -ne $Code) { $CliExit = "$Code" } else { $CliExit = 'unreadable' }
    }
    if ($CliExit -eq '0') {
        Write-Log "Post #5734: [WARN] poste sur le dashboard workspace:$WorkspaceName (messageId $MessageId)"
        return $true
    }
    $Stderr = ''
    if (Test-Path $ErrFile) { $Stderr = [string](Get-Content -LiteralPath $ErrFile -Raw -ErrorAction SilentlyContinue) }
    $Stderr = ($Stderr -replace '\s*\r?\n\s*', ' | ').Trim()
    if ($Stderr.Length -gt 400) { $Stderr = $Stderr.Substring(0, 400) }
    # A kept stderr line must never be the place a DSN password survives.
    $Stderr = $Stderr -replace '(postgres(?:ql)?://[^:/\s]+:)[^@\s]+@', '$1***@'
    $Why = if ($Stderr) { " - $Stderr" } else { '' }
    Write-Log "Post #5734 NON envoye: CLI exit $CliExit$Why" "ERROR"
    return $false
}

# =============================================================================
# MAIN
# =============================================================================

Write-Log "=== META-AUDIT START ==="
Write-Log "Machine: $MachineName"
Write-Log "Model: $Model"
Write-Log "Repo: $RepoRoot"
Write-Log "DryRun: $DryRun"

# Pre-flight
if (-not (Test-ClaudeCLI)) {
    Write-Log "ABORT: Claude CLI introuvable" "ERROR"
    exit 1
}

# Pre-flight build freshness (#3142, datapoint po-2023 2026-08-18) :
# la seule cause-class REPRODUCTIBLE de "RSM absent au spawn" a ce jour est un build/ stale
# (submod bump sans rebuild, #2822). On elimine la cause connue AVANT le spawn — ce qui reste
# apres est host-side (incident 08-16 po-2026). Non-fatal : un echec de build ne bloque pas le run.
$EnsureBuildScript = Join-Path $ScriptDir "..\claude\ensure-build-fresh.ps1"
if (Test-Path $EnsureBuildScript) {
    Write-Log "Pre-flight: ensure-build-fresh (stale build = cause connue de RSM absent #2822)..."
    try {
        # -Headless: this is a scheduled path. It cannot restart VS Code, so it must never
        # rebuild under live RSM hosts — it would leave the machine ARMED indefinitely (#3489).
        # #2368: pwsh (PS7) is absent on some machines (po-2027) — fall back to Windows
        # PowerShell 5.1. ensure-build-fresh.ps1 carries no PS7-only syntax or runtime call
        # (parse-checked under 5.1.26100.9168, 2026-09-08).
        $psHost = if (Get-Command pwsh -ErrorAction SilentlyContinue) { 'pwsh' } else { 'powershell' }
        # #3575: -RepoRoot is NOT optional here. The schtask chain (wscript/VBS) starts this
        # script with a CWD outside the repo, so without it ensure-build-fresh's own
        # git-rev-parse finds nothing and SKIPs — measured on ALL 9 runs 08-19..09-12
        # ("[SKIP] Not in a git repo and -RepoRoot not given"): the one known reproducible
        # cause of "RSM absent at spawn" (#2822) was never actually pre-flighted.
        $BuildVerdict = & $psHost -NoProfile -ExecutionPolicy Bypass -File $EnsureBuildScript -RepoRoot $RepoRoot.Path -Headless 2>&1 | Select-Object -Last 3
        foreach ($line in $BuildVerdict) { Write-Log "  [BUILD] $line" }
    } catch {
        Write-Log "Pre-flight ensure-build-fresh echoue (non fatal): $_" "WARN"
    }
} else {
    Write-Log "Pre-flight: ensure-build-fresh.ps1 introuvable ($EnsureBuildScript) — skip" "WARN"
}

# Construire le prompt meta-analyse
$Today = Get-Date -Format "yyyy-MM-dd"
# Note: META-INTERCOM deprecated since 2026-04-10 (#1818). Reports go to dashboard workspace.

. "$PSScriptRoot\..\common\extension-paths.ps1"
# #3006 / #3135 : cibler l'extension ACTIVE au lieu de coder RooCode en dur, via le probe
# Get-ActiveExtension (rationale dans scripts/common/extension-paths.ps1 : sur un hote migre,
# la coquille roo-cline survit sans son settings/ et l'etape 1 pointait le mauvais tasks/).
$ActiveExtension = Get-ActiveExtension
$ActiveTasksPath = Get-GlobalStoragePath -Extension $ActiveExtension | Join-Path -ChildPath "tasks"

$Prompt = @"
Tu es le META-ANALYSTE Claude Code, lance depuis la machine $MachineName.
Date du cycle : $Today

## TON ROLE

Tu analyses la FLOTTE ENTIERE (7 machines, agents Claude ET Zoo/Roo) pour identifier des ameliorations — pas seulement cette machine.
Un second meta-analyste, schedule sous Zoo, fait la meme analyse de son cote : ce double regard est voulu (decision user 23/09, #3110).
Tu ne modifies RIEN, tu ne dispatches RIEN. Tu PROPOSES uniquement.

## ETAPES

### 0. Dashboards et messages D'ABORD (flotte entiere, #3110)

AVANT d'ouvrir la moindre conversation de tache, lis ce que la flotte s'est dit sur les 72 dernieres heures :
- roosync_dashboard(action: "read_overview") : les niveaux de dashboard en 1 appel
- roosync_dashboard(action: "read", type: "global", section: "all")
- roosync_dashboard(action: "list"), puis chaque dashboard machine et workspace modifie dans les 72 h : roosync_dashboard(action: "read", ..., section: "intercom", intercomLimit: 20)
- les messages inter-machines et les archives de dashboards : categorie 8 ci-dessous, lue MAINTENANT et non en dernier

Releve : [ERROR]/[BLOCKED]/[ASK] sans reponse, [TASK] sans [CLAIMED]/[DONE], incidents cites sans issue, interventions du user. Ces pistes decident quelles conversations tu ouvres aux etapes 1-2.

### 0bis. Sources longue duree : les tendances que 72 h ne montrent pas (demande user 30/11)

Les etapes 0 et 1 voient 72 h. Les sources ci-dessous gardent l'historique : lis-les sur 30 jours ($((Get-Date).AddDays(-30).ToString('yyyy-MM-dd')) -> $Today) pour les recurrences, les delais de reponse et les taux d'erreur qui montent.

1. **Journal permanent des dashboards (PostgreSQL)** : d'abord les COMPTES, ensuite les corps.
   - Comptes : roosync_dashboard(action: "census", type: "global", tags: ["ERROR","BLOCKED","DEGRADED","ASK","ASK-USER","FRICTION"], since: "$((Get-Date).AddDays(-30).ToString('yyyy-MM-dd'))T00:00:00Z", leadingTokens: true, aggregate: true, format: "json"), puis les dashboards machine et 10 dashboards workspace au plus (cles via roosync_dashboard(action: "list")). Un appel par dashboard rend ``censusCounts`` : total, firstAt/lastAt, byTag, byDay, byDayTag, byAuthor, sans aucun corps (mesure 30/11 sur global, 30 jours, 6 tags : 1 appel, ~5 000 caracteres, la ou la lecture des corps prenait ~15 appels). Les recurrences par jour et les lanes qui escaladent le plus se tirent de ces comptes.
   - Corps : ensuite seulement, sur une fenetre etroite choisie d'apres les comptes (un tag, quelques jours), avec le meme appel sans ``aggregate``. Les pieges ci-dessous valent pour cette lecture. Le total fait foi dans ``censusCounts`` : la lecture paginee des corps en a perdu (mesure 30/11 : 1 494 lignes lues contre 1 680 comptees).
   - Si la reponse n'a pas de ``censusCounts``, le RSM du siege precede #5042 : lis les corps sur toute la fenetre comme ci-dessous, et dis-le dans ton rapport.
   - Passe TOUJOURS ``type`` : sans lui, le census balaie les ~95 dashboards et peut expirer.
   - La sortie est volumineuse : le harnais l'ecrit dans un fichier, agrege-la avec python, jamais par une lecture entiere. Deux pieges de lecture : le texte porte des caracteres de controle bruts (``json.loads(..., strict=False)``) et une ligne de chrono suit le JSON (``json.JSONDecoder(strict=False).raw_decode(texte)``).
   - L'outil COUPE sa sortie a 300 000 caracteres et ajoute ``--- OUTPUT TRUNCATED AT 300000 CHARACTERS ---`` (mesure 30/11 : une seule journee de ASK-USER sur global la depasse). Cherche ce marqueur avant de compter. S'il est la, le JSON est incomplet : decode les messages un par un, puis relance le census avec since = horodatage EXACT du dernier message decode moins 1 s (les messages sont dans l'ordre chronologique), et ecarte par ``id`` les lignes deja comptees. since est INCLUSIF (mesure 30/11 : since = 08:10:10.651Z rend la ligne a 08:10:10.651Z). N'ajoute jamais une seconde : deux lignes peuvent etre a 1 ms d'ecart (mesure 30/11 : 05:57:14.191Z et 05:57:14.192Z, un rapport scinde en deux). Recommence jusqu'a une sortie sans marqueur. Un compte tire d'une sortie coupee est un minimum, jamais un total.
   - Depuis #5342, le census est aussi borne par ``maxChars`` (16 000 caracteres par defaut) : passe ``maxChars: 250000`` pour lire des corps. Si la reponse porte ``truncation``, le JSON est entier mais il manque des lignes : refais le meme appel avec since = ``truncation.resume.since``, jusqu'a une reponse sans ``truncation`` (aucune ligne perdue ni rendue deux fois). ``messageCount`` est alors le total, pas le nombre de lignes rendues.
   - Le census ne rend que les lignes deja archivees (mesure 30/11 : rien apres la derniere condensation du dashboard). La fenetre vivante depuis la derniere condensation reste aux etapes 0-1 : ne presente jamais un census de 30 jours comme couvrant les dernieres heures.
   - ``success: true`` et ``pgCensusWindow: "complete"`` : ce journal remplace la lecture des fichiers d'archive bruts de la categorie 8. ``success: false`` : PG n'a pas repondu, retombe sur la categorie 8.
2. **Usage des outils RSM** : roosync_indexing(action: "tool_usage_stats", start_date: "$((Get-Date).AddDays(-30).ToString('yyyy-MM-dd'))"). Les erreurs y sont classees par l'instrument (#4985, #5125) : sortie non nulle d'une commande du client (``command_nonzero_exit`` : ``grep`` sans match ou ``git diff --quiet`` est un appel correct), contrat d'appel, fonction non prise en charge, panne de l'outil, transport ou hote, non classee. ``errors_total`` compte les six : lis ``error_class_totals`` avant de nommer une erreur une erreur d'appel. L'appel rend en ~15 s un ETAT (#5108) : lis ``state`` avant tout chiffre. ``fresh`` = mesure complete, SAUF si ``files_unreadable`` >= 1 (#5292) : ces fichiers sont illisibles, leur contenu est absent des totaux, qui sont alors un minimum : rapporte ce champ avec le chiffre ; sans champ ``files_unreadable``, le RSM du siege precede #5292 ; ``stale`` = mesure anterieure (``as_of``), qui sous-compte les fichiers modifies depuis ; ``partial`` = ``files_missing`` fichiers jamais scannes, le total est un minimum ; ``computing`` = aucune mesure (les compteurs valent 0), ce n'est PAS zero erreur. Hors ``fresh``, un rescan tourne en arriere-plan (``rescan``) : attends 5 min et relance UNE fois ; toujours pas ``fresh`` -> rapporte l'etat et ``as_of`` avec le chiffre. Sans champ ``state``, le RSM du siege precede #5108 : le premier appel peut durer ~10 min (au timeout client, le serveur continue et ecrit son cache), attends 5 min et relance UNE fois. Sa sortie se termine aussi par une ligne de chrono : meme ``raw_decode``.
3. **Conversations de la flotte (tier PG)** : conversation_browser(action: "list", includeArchives: true, startDate: "$((Get-Date).AddDays(-30).ToString('yyyy-MM-dd'))", compactStats: true, limit: 100, sortBy: "lastActivity", sortOrder: "desc"). ``pagination.total_count`` donne le volume sans tout paginer (100 par page au plus) ; filtre par machineId pour une machine. Releve les volumes par machine et workspace et les plus grosses sessions (categorie 3, explosions de contexte).
   - ``list`` peut expirer alors que le serveur vit (mesure 30/11 sur un siege : 30 s, deux fois, le message nomme ``ensureSkeletonCacheIsFresh``, pendant que ``action: "current"`` repond en 4 ms). Relance UNE fois apres 2 min ; si l'echec persiste, ecris dans ton rapport « conversations : non mesure (timeout list) ». Un timeout n'est jamais « aucune conversation ». Meme regle a l'etape 1.
4. **Paroles du user** (journal ``user-words``) : sur cette machine, ``~/.claude/projects/*/memory/user-words-journal.jsonl``, une ligne par message humain et un fichier par workspace. C'est la categorie 1 : les corrections, et surtout une meme consigne donnee 2 fois ou plus, qui signe un oubli du harnais. PRIVE : aucun verbatim dans une issue ni sur un dashboard. Paraphrase, date, nomme le workspace.
5. **Trafic claudish** : claudish_traffic(bucket_minutes: 60, since: "24h") ne lit que le journal docker du conteneur local. Ce journal tourne souvent : lis la ligne "Observed log span" avant de conclure. L'historique long (captures et archives 7z) vit sur l'hote du hub : AUCUNE lecture lourde hors du creux 05-07Z. Appuie-toi sur les etudes datees de la lane claudish, ou demande-lui la serie sur son dashboard.
6. **Messages inter-machines** : roosync_messages(action: "stats") donne les volumes du pool vivant. Au-dela de ce pool (~30 jours), roosync_messages ne relit aucun historique : pour une tendance plus longue, passe par le census des dashboards (point 1), et dis dans ton rapport que la serie messages est bornee.

Chaque constat tire de ces sources cite sa fenetre, son instrument et son compte, jamais une estimation.

### 1. Conversations de la flotte, guidees par l'etape 0

- conversation_browser(action: "list", includeArchives: true, waitForArchives: true, limit: 30, sortBy: "lastActivity", sortOrder: "desc") : taches de TOUTES les machines (archives partagees), Claude et Zoo/Roo ; filtrer par machineId si une piste de l'etape 0 designe une machine.
- roosync_search(action: "semantic", ...) sans filtre machine : l'index couvre la flotte.
- Ouvre d'abord les conversations que l'etape 0 designe, puis les plus recentes : conversation_browser(action: "view", task_id: "...", detail_level: "summary", smart_truncation: true).

### 2. Collecte des traces $ActiveExtension (5 dernieres taches)

Traces locales, en COMPLEMENT seulement, si l'etape 1 n'a pas couvert $MachineName :
``````
ls -lt "$ActiveTasksPath/" 2>/dev/null | head -10
``````
Ne JAMAIS lire un JSONL de session Claude directement (#1785) : passer par conversation_browser.

### 3. Analyses productives (ordre de priorite — meta-analyst rule v1.8.0)

**STOP & PIVOT** : Si ton instinct te pousse a "comparer 2 fichiers de regles entre eux" (harness Claude vs Roo), STOP IMMEDIATEMENT. Pivote vers les 8 categories ci-dessous. Reference : docs/harness/coordinator-specific/meta-analyst-rule.md.

Cherche dans cet ordre, dans les TRACES de taches (pas dans les fichiers de regles) :

1. **Interventions utilisateur** (TOP PRIORITY) : BLOCAGE/CORRECTION/STOP/NON/arrete/tu hallucines dans sessions Claude/Roo recentes
2. **Incidents reproduits** (>=2 occurrences) : erreurs MCP recurrentes, crashes, freezes, scheduler 0%
3. **Explosions contexte** : taches >100K chars/tour, vitest sans troncature, boucles outils
4. **Dispatches stale** : items sans [CLAIMED]/[DONE] apres 24h
5. **Escalations -simple -> -complex echouees** : patterns boucle sans escalader
6. **Bugs production** : mpengine crashes, vmmem freezes, Docker cascade, MCP disconnects
7. **Frictions agents** : [FRICTION] dashboard + has_errors:true via roosync_search
8. **Archives RooSync** (#3347) — a lire a l'ETAPE 0, avant les traces (#3110) : dashboards archives + messages inter-machines des 7 derniers jours. Racine : $(if ($env:ROOSYNC_SHARED_PATH) { $env:ROOSYNC_SHARED_PATH } else { 'G:/Mon Drive/Synchronisation/RooSync/.shared-state' }). Dashboards : dashboards/archive/, fichiers workspace-*-YYYY-MM-DDTHH-MM-SS.md — PRIORITE aux *-fallback.md (resume LLM absent = l'archive brute est la SEULE copie). Messages : messages/inbox/ + messages/archive/, fichiers msg-YYYYMMDDTHHMMSS-*. Filtrer par horodatage DU NOM DE FICHIER >= $((Get-Date).AddDays(-7).ToString('yyyy-MM-dd')) — JAMAIS de scan recursif complet du pool (~6700 fichiers dashboards, ~60000 messages). Max 10 fichiers lus par cycle. Chercher : [ERROR]/[BLOCKED]/[ASK] restes sans reponse, incidents non trackes en issue, escalations sans suite.

**HARD REJECT** (rejet immediat, ne PAS creer issue) :
- Asymetrie version doc Claude/Roo (rythmes differents = normal)
- "Harmoniser/synchroniser/aligner/standardiser/unifier" sans incident concret
- Refactoring sans incident
- Naming drift cosmetique
- Doublons apparents sans incident
- Metrique sans seuil depasse
- Comparaison Roo vs Claude sans bug observe

Si aucune des 8 categories ne donne de matiere : rapporter "rien a signaler" sur dashboard. NE PAS se rabattre sur HARD REJECT.

### 4. Poster le rapport sur le dashboard workspace

**CHECK PREALABLE (#3142)** : verifie d'abord que les outils roo-state-manager (roosync_dashboard, roosync_messages, ...) sont PRESENTS dans ta session.
- **Si presents** : poste via le MCP comme decrit ci-dessous.
- **Si ABSENTS (0 outil roo-state-manager)** : le dashboard est INJOIGNABLE pour toi. Ecris alors le rapport COMPLET dans `.claude/local/META-INTERCOM-$MachineName.md` (fichier local gitignore) avec le tag `[FALLBACK]` et la date du cycle EN TETE du rapport, et precise que le canal dashboard etait indisponible. C'est la seule exception autorisee a la contrainte "aucun fichier rapport dans le depot".

Utilise le MCP roo-state-manager pour poster le rapport :

``````
roosync_dashboard(action: "append", type: "workspace", workspace: "$WorkspaceName", tags: ["META", "claude-interactive"], content: "...rapport...")
``````

Format du rapport :

## Meta-Analyse Claude Code — $MachineName — $Today

### Couverture des sources 0bis (OBLIGATOIRE, en tete du rapport)

| Source 0bis | Lu (oui / partiel / non) | Fenetre lue | Compte | Motif mesure si partiel ou non |
|---|---|---|---|---|
| 1a. census ``global``, les 6 tags | | | | |
| 1b. census des dashboards machine | | | | |
| 1c. census de 10 dashboards workspace au plus | | | | |
| 2. tool_usage_stats | | | | |
| 3. conversations, tier PG | | | | |
| 4. paroles du user | | | | |
| 5. claudish_traffic | | | | |
| 6. roosync_messages stats | | | | |

Une ligne par source, aucune omise. « Non appele » ou « non lu » n'est pas un motif : un motif se mesure (timeout apres N s, outil absent de la session, erreur citee, sortie coupee). Une source sautee sans motif rend le rapport INCOMPLET : le budget du tir laisse le temps de la lire, reprends-la avant de poster (mesure 30/11 : un tir a saute 3 sources sur 6 en 7 min, sur un budget de 110 min).

### Dashboard Compact (max 10 lignes)

**Traces Roo (analyse croisee) :**
- {N} taches analysees, taux succes {X}%
- Modes utilises : {liste}
- Escalades observees : {details}

**Traces Claude (auto-analyse) :**
- {N} sessions recentes
- Worker executions : {details}
- Patterns remarques

**Analyse harnais :**
- Incoherences : {N} (severity)
- Lacunes : {N}
- Ameliorations proposees : {N}

**Recommandations :**
1. {Rec 1} -> [action: INFO|needs-approval|harness-change]

**ANALYSE APPROFONDIE (zero-scheduled-opus 2026-05-25) :**
Pour recommandations architecturales complexes (ex: refactoring majeur, nouveaux patterns), deleguer l'analyse a un sub-agent (herite du modele parent = Sonnet ; AUCUNE escalade Opus en schedule) :
``````
Task(tool="code-explorer", prompt="Analyse l'architecture [composant] pour identifier [probleme]. Return un plan d'action detaille.")
``````

---

### 5. Creer des issues si recommandations actionnables

UNIQUEMENT si tu identifies des problemes concrets :
- Tout verdict qui passe les HARD REJECT et le Test 3 Questions DOIT aboutir a une issue : un verdict qui ne vit que dans le rapport dashboard est perdu (#3347)
- Avant CHAQUE creation, dedupliquer : ``gh api -X GET search/issues -f q='repo:jsboige/roo-extensions state:open <mots-cles>' -f per_page=10`` — si le probleme est deja tracke, commenter l'issue existante au lieu d'en creer une nouvelle (REST search — lot 7b #4150, le pool GraphQL flotte n'est plus sollicite)
- Utilise ``gh issue create`` avec label ``needs-approval``
- Si changement de harnais : ajouter label ``harness-change``
- Maximum 3 issues par cycle
- NE PAS creer d'issue pour des observations purement informationnelles

## CONTRAINTES ABSOLUES

- NE MODIFIE AUCUN fichier de harnais (.roo/rules/, .claude/rules/, CLAUDE.md, .roomodes)
- NE FERME/ARCHIVE AUCUNE issue GitHub
- NE DISPATCHE AUCUNE tache
- TOUTE issue creee DOIT avoir le label needs-approval
- Limite tes outputs (pas de dump complet de fichiers)
- NE CREER AUCUN fichier rapport dans le depot (docs/, .claude/, etc.) — les rapports vont sur le dashboard workspace (roosync_dashboard) ou en issues GitHub (#1179, #1818). Exception UNIQUE (#3142) : si les outils roo-state-manager sont ABSENTS de la session, rapport en fallback dans .claude/local/META-INTERCOM-$MachineName.md avec tag [FALLBACK]
"@

# Sauvegarder le prompt dans un fichier temporaire (evite les problemes de quoting PS)
$PromptFile = Join-Path $LogDir "meta-audit-prompt-$Today.txt"
[System.IO.File]::WriteAllText($PromptFile, $Prompt, [System.Text.UTF8Encoding]::new($false))

Write-Log "Prompt sauvegarde: $PromptFile"

# Session identity and the argument string are built ONCE here, above the DryRun exit, and
# consumed by BOTH the preview and the real spawn. Before this, the DryRun printed a
# hand-written copy of the arguments and exited ~50 lines before the real ArgumentList was
# assembled: #3166 added --session-id to the spawn alone, so -DryRun advertised a command the
# script no longer ran. That is the divergence #3163 had just removed from
# start-claude-executor.ps1 - a preview that is not the call it previews is worse than no
# preview, because it is believed. Pinned by test-metaaudit-args-single-source.ps1.
#
# UUID path layout: Claude writes <projectdir>/<uuid>.jsonl, where <projectdir> is the cwd
# lowercased with backslash and ':' both replaced by '-'. Verified live against a real spawn
# (web1 c.284, CLI 2.1.86; flag also present on CLI 2.1.17, ai-01 c.238).
$SessionId = [guid]::NewGuid().ToString()
Write-Log "SessionId: $SessionId"
$EncodedCwd = $RepoRoot.Path.ToLowerInvariant() -replace "\\", "-" -replace ":", "-"
$SessionProjectDir = Join-Path (Join-Path $env:USERPROFILE ".claude\projects") $EncodedCwd
$ExpectedJsonl = Join-Path $SessionProjectDir "$SessionId.jsonl"
$ClaudeArgs = "-p --model $Model --dangerously-skip-permissions --session-id $SessionId"
# #3575: MCP budget inherited by the spawned claude (posed just before Start-Process).
# Defined here so the DryRun preview advertises the same values the spawn will set.
# 180000 is a FLOOR, not an override: the documented fleet setting is 300000
# (PROJECT_MEMORY.md, setx machine-wide for sk-agent's slow semantic_kernel load),
# and this spawn must never LOWER a machine-level startup budget.
$McpStartupTimeoutMs = '180000'
if ($env:MCP_TIMEOUT -match '^\d+$' -and [int64]$env:MCP_TIMEOUT -gt [int64]$McpStartupTimeoutMs) {
    $McpStartupTimeoutMs = $env:MCP_TIMEOUT
}
$McpToolTimeoutMs = '900000'

if ($DryRun) {
    Write-Log "[DRY-RUN] Commande qui serait executee:"
    Write-Log "  claude $ClaudeArgs  (stdin: $PromptFile, cwd: $RepoRoot)"
    Write-Log "  env au spawn: MCP_TIMEOUT=$McpStartupTimeoutMs MCP_TOOL_TIMEOUT=$McpToolTimeoutMs"
    Write-Log "  JSONL de session attendu: $ExpectedJsonl"
    Write-Log "=== META-AUDIT DRY-RUN END ==="
    exit 0
}

# Lancer Claude en mode pipe avec timeout protection
$MaxMinutes = 110  # Generous internal timeout (2h schtask limit, 110min internal for graceful exit)
Write-Log "Lancement Claude meta-audit (timeout: ${MaxMinutes}min)..."
$StartTime = Get-Date

# Resolve claude to an image Start-Process can actually launch.
# `Get-Command claude` returns the npm `claude.ps1` FIRST (CommandType=ExternalScript) whenever
# npm's shim directory precedes the others in PATH. Start-Process -FilePath on a .ps1 dies with
# "%1 n'est pas une application Win32 valide" and the audit exits 1 in ~2s. Measured on ai-01
# 2026-08-13 (meta-audit-20260813-193527.log); web1 reported the same symptom.
# "claude is in PATH" was the neighbouring property — true, and it told us nothing. The property
# that counts is "this path is a launchable image", so assert the extension, not the presence.
# Resolution order mirrors spawn-claude.ps1: VS Code native binary, then the .cmd shim.
$ClaudeCmd = $null
$LaunchableExt = @('.exe', '.cmd', '.bat', '.com')
if (-not [string]::IsNullOrWhiteSpace($ClaudeBinOverride)) {
    # #5492 bench seam: only set by the Pester bench (empty in production). The override
    # PINS the child image: when it is not a launchable image the launcher aborts here —
    # it never falls through to the host's real claude.
    if ([System.IO.Path]::GetExtension($ClaudeBinOverride).ToLowerInvariant() -in $LaunchableExt) {
        $ClaudeCmd = $ClaudeBinOverride
    } else {
        Write-Log "ABORT: CLAUDE_META_AUDIT_CLAUDE_BIN=$ClaudeBinOverride is set but is not a launchable image (.exe/.cmd/.bat/.com) - no fallback to the host claude" "ERROR"
        exit 1
    }
} else {
    $ClaudeCandidates = @(
        (Get-ChildItem -Path "$env:USERPROFILE/.vscode/extensions/anthropic.claude-code-*-win32-x64/resources/native-binary/claude.exe" -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 1).FullName,
        (Get-Command claude.cmd -ErrorAction SilentlyContinue | Select-Object -First 1).Source
    )
    foreach ($c in $ClaudeCandidates) {
        if ($c -and ([System.IO.Path]::GetExtension($c).ToLowerInvariant() -in $LaunchableExt)) { $ClaudeCmd = $c; break }
    }
    if (-not $ClaudeCmd) {
        $seen = ($ClaudeCandidates | Where-Object { $_ }) -join ', '
        if (-not $seen) { $seen = '(none)' }
        Write-Log "ABORT: no launchable 'claude' image found. Start-Process needs .exe/.cmd/.bat — a bare claude.ps1 is NOT launchable. Candidates seen: $seen" "ERROR"
        exit 1
    }
}
Write-Log "Claude binary: $ClaudeCmd"

# Raw output files (full output persisted for debugging, streamed to log during run)
$RawOutputFile = Join-Path $LogDir "meta-audit-raw-output-$Today.txt"
$RawErrorFile = Join-Path $LogDir "meta-audit-raw-error-$Today.txt"
Remove-Item $RawOutputFile, $RawErrorFile -Force -ErrorAction SilentlyContinue

try {
    # Launch Claude with stdin from prompt file, stdout/stderr redirected to files.
    # Start-Process resolves .cmd/.bat shims and gives us the real PID for cleanup.
    # This replaces Start-Job which buffered all output until Receive-Job (#3068).
    # --session-id targets the post-run check at THIS session's JSONL (finding web1 c.282):
    # the old textual-marker heuristic matched any session containing "META-ANALYSTE Claude
    # Code" - 7+ collisions measured in web1's own cycle, and post-merge the marker lives on
    # main, so its uniqueness erodes by being read. $ClaudeArgs and $ExpectedJsonl are built
    # once above the DryRun exit, so the preview and this call cannot drift apart.

    # #3575: MCP budget for the headless child (inherited via Start-Process). Both no-RSM
    # cycles (08-25, 09-10) started on a cold machine (09-10: boot 23:40, spawn 23:46 — 17s
    # just for the CLI version check; 08-25: 6h without any claude process on the box) and
    # lost the ENTIRE MCP layer — 0 mcp__* tool_use across ALL servers, not just RSM — with
    # empty stderr and exit 0. Every stdio server is a cold node process; RSM's cold warmup
    # alone measures 75-90s, past the default ~30s MCP startup timeout, after which claude -p
    # proceeds WITHOUT the failed servers, silently. 180s startup = 2x the measured warmup.
    # MCP_TOOL_TIMEOUT mirrors start-claude-worker.ps1: 900s > the 720s dashboard
    # auto-condensation budget, so a mounted RSM is also USABLE for dashboard appends.
    $env:MCP_TIMEOUT = $McpStartupTimeoutMs
    $env:MCP_TOOL_TIMEOUT = $McpToolTimeoutMs
    $ClaudeProcess = Start-Process -FilePath $ClaudeCmd `
        -ArgumentList $ClaudeArgs `
        -WorkingDirectory (ConvertTo-SpawnCwd $RepoRoot) `
        -RedirectStandardInput $PromptFile `
        -RedirectStandardOutput $RawOutputFile `
        -RedirectStandardError $RawErrorFile `
        -NoNewWindow `
        -PassThru

    # #5492: cache the process handle BEFORE the child exits. Under Windows PowerShell 5.1
    # (the engine the Claude-MetaAudit launcher runs under), Start-Process -PassThru loses the
    # handle when the child exits and $ClaudeProcess.ExitCode then reads $null — measured with
    # a probe (2026-12-18): no cache -> null; $ClaudeProcess.Handle cached right after the
    # spawn -> Int32 5. Without this the exit code the verdict rests on was never observed.
    $ClaudeHandle = $ClaudeProcess.Handle
    $ClaudePid = $ClaudeProcess.Id
    Write-Log "Claude process started (PID: $ClaudePid)"

    # Polling loop: stream output to log in real-time, emit heartbeat, enforce timeout.
    # This replaces Wait-Job which produced zero output during the entire run (#3068).
    $TimeoutSeconds = $MaxMinutes * 60
    $Elapsed = 0
    $PollInterval = 5  # seconds
    $LastOutLineCount = 0
    $LastErrLineCount = 0

    while (-not $ClaudeProcess.HasExited -and $Elapsed -lt $TimeoutSeconds) {
        Start-Sleep -Seconds $PollInterval
        $Elapsed += $PollInterval

        # Stream new stdout lines to the log file in real-time
        if (Test-Path $RawOutputFile) {
            $CurrentLines = @(Get-Content $RawOutputFile -ErrorAction SilentlyContinue)
            if ($CurrentLines.Count -gt $LastOutLineCount) {
                foreach ($line in $CurrentLines[$LastOutLineCount..($CurrentLines.Count - 1)]) {
                    Write-Log "  [CLAUDE] $line"
                }
                $LastOutLineCount = $CurrentLines.Count
            }
        }

        # Stream new stderr lines to the log file
        if (Test-Path $RawErrorFile) {
            $CurrentErrLines = @(Get-Content $RawErrorFile -ErrorAction SilentlyContinue)
            if ($CurrentErrLines.Count -gt $LastErrLineCount) {
                foreach ($line in $CurrentErrLines[$LastErrLineCount..($CurrentErrLines.Count - 1)]) {
                    Write-Log "  [CLAUDE-ERR] $line" "WARN"
                }
                $LastErrLineCount = $CurrentErrLines.Count
            }
        }

        # Heartbeat every 60 seconds so a frozen run is distinguishable from a working one
        if ($Elapsed % 60 -eq 0) {
            $MinutesElapsed = [math]::Floor($Elapsed / 60)
            Write-Log "Heartbeat: ${MinutesElapsed}min elapsed, PID $ClaudePid running"
        }
    }

    if (-not $ClaudeProcess.HasExited) {
        # Timeout: kill the specific PID and its process tree.
        # NEVER use Get-Process -Name "claude" — it kills unrelated sessions and misses
        # the actual process (node.exe via npm shim). See issue #3068.
        Write-Log "TIMEOUT: Claude (PID $ClaudePid) depasse ${MaxMinutes}min, arret force" "WARN"

        # taskkill /T kills the process tree (parent + all children including node.exe)
        $KillOutput = & taskkill /T /F /PID $ClaudePid 2>&1
        foreach ($line in $KillOutput) {
            Write-Log "  [KILL] $line"
        }

        # Wait briefly for the kill to take effect
        try { $ClaudeProcess.WaitForExit(5000) | Out-Null } catch { }

        # Flush any remaining output that was written before the kill
        if (Test-Path $RawOutputFile) {
            $FinalLines = @(Get-Content $RawOutputFile -ErrorAction SilentlyContinue)
            if ($FinalLines.Count -gt $LastOutLineCount) {
                foreach ($line in $FinalLines[$LastOutLineCount..($FinalLines.Count - 1)]) {
                    Write-Log "  [CLAUDE] $line"
                }
            }
        }

        Write-Log "=== META-AUDIT TIMEOUT ==="
        exit 2
    }

    # Process completed normally — drain any remaining buffered output
    Start-Sleep -Seconds 1
    if (Test-Path $RawOutputFile) {
        $FinalLines = @(Get-Content $RawOutputFile -ErrorAction SilentlyContinue)
        if ($FinalLines.Count -gt $LastOutLineCount) {
            foreach ($line in $FinalLines[$LastOutLineCount..($FinalLines.Count - 1)]) {
                Write-Log "  [CLAUDE] $line"
            }
        }
    }

    $ExitCode = $ClaudeProcess.ExitCode
    if ($null -eq $ExitCode) {
        # #5492: an unreadable code must never coerce to 0 (SUCCESS). -1 = unknown, non-zero.
        Write-Log "Exit code enfant illisible (handle non cache ?) — traite comme un echec (code -1)" "WARN"
        $ExitCode = -1
    }
    $Duration = (Get-Date) - $StartTime
    Write-Log "Claude termine en $($Duration.TotalMinutes.ToString('F1')) minutes (exit code: $ExitCode)"

    # --- Post-run RSM presence check (#3142 + #3142 v2) ---
    # Sans ce check, un run prive de roo-state-manager au spawn est indiscernable d'un succes :
    # exit 0, output streame, et un rapport nulle part. On lit le JSONL ciblé par UUID
    # (--session-id passé au spawn, finding web1 c.282 — la sélection heuristique par marqueur
    # "META-ANALYSTE Claude Code" avait 7+ collisions mesurées dans la session executor web1,
    # et toutes les sessions qui lisent ou citent le prompt acquièrent le marqueur). Si 0 RSM
    # calls sur la BONNE session -> on vérifie le fallback local prescrit, avec une BORNE
    # TEMPORELLE (finding po-2023 c.236 — Test-Path seul + Contains [FALLBACK] acceptait un
    # fallback écrit par un cycle précédent comme valide, masquant les répétitions de panne).
    # Sans fallback frais (écrit par CE run) : alerte ERROR dans le log schtask.
    # #5492: the fallback freshness is computed ONCE here so the final verdict reads it too.
    $FallbackFile = Join-Path $RepoRoot ".claude\local\META-INTERCOM-$MachineName.md"
    $FallbackFresh = (Test-Path $FallbackFile) -and ((Get-Item $FallbackFile).LastWriteTime -ge $StartTime) -and (([string](Get-Content $FallbackFile -Raw -ErrorAction SilentlyContinue)).Contains("[FALLBACK]"))
    $ChannelObserved = $false
    $JsonlSelection = 'aucune'
    $ReportAppendCount = 0
    $ReportAppendRefusedCount = 0
    try {
        $SessionJsonl = $null
        if ($ExpectedJsonl -and (Test-Path $ExpectedJsonl)) {
            $SessionJsonl = Get-Item $ExpectedJsonl
            $JsonlSelection = 'UUID'
        } else {
            # Defensive fallback: if --session-id was not honored (older Claude binary,
            # launchable wrapping the shim, etc.) fall back to the marker heuristic. This
            # keeps the safety net alive while the targeted path is the primary one.
            Write-Log "Post-run #3142 v2: JSONL cible $ExpectedJsonl absent — fallback heuristique (marqueur). Risque collision reconnu, voir commentaire c.237" "WARN"
            $ProjectsRoot = Join-Path $env:USERPROFILE ".claude\projects"
            $SessionMarker = "META-ANALYSTE Claude Code"
            $SessionJsonl = Get-ChildItem -Path $ProjectsRoot -Recurse -Filter "*.jsonl" -ErrorAction SilentlyContinue |
                Where-Object { $_.LastWriteTime -ge $StartTime.AddSeconds(-30) } |
                Where-Object {
                    $raw = Get-Content $_.FullName -Raw -ErrorAction SilentlyContinue
                    $raw -and ($raw.Contains($SessionMarker))
                } |
                Sort-Object LastWriteTime -Descending |
                Select-Object -First 1
            if ($SessionJsonl) { $JsonlSelection = 'heuristique (marqueur)' }
        }
        if (-not $SessionJsonl) {
            Write-Log "Post-run #3142: session JSONL non identifiee (UUID $SessionId introuvable et heuristique marqueur muette) — presence check annule" "WARN"
        } else {
            $ChannelObserved = $true
            # #3575: count REAL invocations, not substring hits. The old Select-String matched
            # the agent's own PROSE about the absent tools (plus the fallback file's Write
            # call and agent-definition snapshots): both no-RSM cycles were declared "OK"
            # (08-25: 8 substring hits, 09-10: 14) while the sessions contained 0 actual
            # mcp__roo-state-manager__ call. Truth = tool_use blocks in assistant messages.
            # #5492: $ReportAppendCount is the report proof for the verdict: only a
            # roosync_dashboard tool_use whose input.action is "append" counts. Another
            # RSM call (search, browse, read) proves RSM was mounted, not that a report
            # was posted.
            # A tool_use is an ATTEMPT. The append counts only once its own tool_result
            # (user entry, same tool_use_id, written after the assistant entry) is read and
            # is not is_error: a write refused by the server (dashboard cap, RSM down) while
            # the child still exits 0 is a common form of the very defect pinned here. A
            # refused append or one with no result does not confirm the report.
            $RsmCallCount = 0
            # #5914 (#2190, step 4): the server is split into two entry points. The same call
            # arrives as mcp__roo-state-manager__<tool> today, as mcp__vibesync__<tool> or
            # mcp__vibe-conversations__<tool> once a seat has switched. One list: the line
            # filter and the counter are derived from it, never a second copy of the pattern.
            $RsmToolPrefixes = @('mcp__roo-state-manager__', 'mcp__vibesync__', 'mcp__vibe-conversations__')
            $RsmPrefixAlternation = (($RsmToolPrefixes | ForEach-Object { [regex]::Escape($_) }) -join '|')
            $RsmNameRegex = '^(' + $RsmPrefixAlternation + ')'
            $RsmDashboardNames = @('mcp__roo-state-manager__roosync_dashboard', 'mcp__vibesync__roosync_dashboard')
            $AppendToolUseIds = New-Object 'System.Collections.Generic.HashSet[string]'
            $AppendConfirmedIds = New-Object 'System.Collections.Generic.HashSet[string]'
            $AppendRefusedIds = New-Object 'System.Collections.Generic.HashSet[string]'
            foreach ($JsonlLine in [System.IO.File]::ReadLines($SessionJsonl.FullName)) {
                if ($JsonlLine -notmatch $RsmPrefixAlternation -and $JsonlLine -notlike '*tool_result*') { continue }
                try { $Entry = $JsonlLine | ConvertFrom-Json } catch { continue }
                if ($Entry.type -eq 'assistant') {
                    foreach ($Block in @($Entry.message.content)) {
                        if ($Block.type -eq 'tool_use' -and $Block.name -and ([string]$Block.name -match $RsmNameRegex)) {
                            $RsmCallCount++
                        }
                        if ($Block.type -eq 'tool_use' -and ($RsmDashboardNames -contains [string]$Block.name) -and
                            $Block.input -and ($Block.input.PSObject.Properties.Name -contains 'action') -and
                            ($Block.input.action -eq 'append') -and -not [string]::IsNullOrEmpty([string]$Block.id)) {
                            [void]$AppendToolUseIds.Add([string]$Block.id)
                        }
                    }
                } elseif ($Entry.type -eq 'user') {
                    foreach ($Block in @($Entry.message.content)) {
                        if ($Block.type -eq 'tool_result' -and $AppendToolUseIds.Contains([string]$Block.tool_use_id)) {
                            if ($Block.is_error -eq $true) {
                                [void]$AppendRefusedIds.Add([string]$Block.tool_use_id)
                            } else {
                                [void]$AppendConfirmedIds.Add([string]$Block.tool_use_id)
                            }
                        }
                    }
                }
            }
            foreach ($AppendId in $AppendConfirmedIds) {
                if (-not $AppendRefusedIds.Contains($AppendId)) { $ReportAppendCount++ }
            }
            $ReportAppendRefusedCount = $AppendRefusedIds.Count
            if ($RsmCallCount -gt 0) {
                Write-Log "Post-run #3142: OK — $RsmCallCount appel(s) mcp__roo-state-manager__* / mcp__vibesync__* / mcp__vibe-conversations__* (tool_use verifies) dans $($SessionJsonl.Name) (selection $JsonlSelection); $ReportAppendCount append(s) roosync_dashboard confirme(s) par leur tool_result, $ReportAppendRefusedCount refuse(s)"
            } else {
                if ($FallbackFresh) {
                    Write-Log "Post-run #3142: RSM ABSENT de la session, [FALLBACK] FRAIS ($(((Get-Item $FallbackFile).LastWriteTime).ToString('o'))) dans META-INTERCOM-$MachineName.md — rapport NON perdu (visible machine-local uniquement)" "WARN"
                } else {
                    $FallbackExists = Test-Path $FallbackFile
                    Write-Log "Post-run #3142: ALERTE — 0 outil roo-state-manager dans la session $($SessionJsonl.Name) ET aucun [FALLBACK] FRAIS dans META-INTERCOM-$MachineName.md (existe=$FallbackExists; périmé si présent). RAPPORT DE CYCLE PERDU. Remediation connue: (1) build stale #2822 -> relancer scripts/claude/ensure-build-fresh.ps1 puis ce script ; (2) si build fresh -> host-side (incident 2026-08-16) -> STOP & REPAIR .claude/rules/tool-availability.md" "ERROR"
                }
            }
        }
    } catch {
        Write-Log "Post-run #3142 check erreur (non fatal): $_" "WARN"
    }

    # Full output is persisted in the raw file; log last 20 lines as summary
    $AllOutputLines = if (Test-Path $RawOutputFile) { @(Get-Content $RawOutputFile -ErrorAction SilentlyContinue) } else { @() }
    Write-Log "Output: $($AllOutputLines.Count) lines total (full output: $RawOutputFile)"
    Write-Log "Output (dernieres 20 lignes):"
    $LastLines = $AllOutputLines | Select-Object -Last 20
    foreach ($line in $LastLines) {
        Write-Log "  $line"
    }

    # #5492: the verdict comes from the child's exit code AND proof of a report of THIS run.
    # Before, the end of the try block was an unconditional "META-AUDIT SUCCESS" exit 0 — a
    # child that died on a non-zero code (quota, crash, claude_code_version_too_old) was
    # reported as a successful audit, and so was an exit 0 whose session posted nothing.
    # It is decided BEFORE the [WARN] post below (#5734) so that the post carries it.
    $Verdict = Get-MetaAuditVerdict -ChildExitCode $ExitCode -ReportAppendCount $ReportAppendCount -FallbackFresh $FallbackFresh -ChannelObserved $ChannelObserved -RefusedAppendCount $ReportAppendRefusedCount -SessionSelection $JsonlSelection

    # #5734 (decision ai-01 2026-12-25): a verdict that is not SUCCESS must reach us even when
    # the child that would have reported it died - the launcher posts ONE [WARN] itself.
    # SUCCESS posts nothing: the run's report is already on the dashboard. A post that fails
    # is logged ERROR by Publish-MetaAuditWarn and changes neither the verdict nor the exit code.
    if ($Verdict.Verdict -ne 'SUCCESS') {
        $WarnContent = '[WARN] {0}:{1} -- meta-audit: verdict {2} -- child exit code: {3} -- log: {4} -- posted by the launcher (#5734): this run could not report itself.' -f $MachineName, $WorkspaceName, $Verdict.Verdict, $ExitCode, $LogFile
        $WarnMessageId = 'metaaudit-{0}-{1}' -f ($MachineName -replace '[^A-Za-z0-9._-]', '-'), $RunStamp
        [void](Publish-MetaAuditWarn -Content $WarnContent -MessageId $WarnMessageId)
    }

    Write-Log "Verdict: $($Verdict.Verdict) - $($Verdict.Detail) (exit code enfant: $ExitCode)"
    Write-Log $Verdict.Banner
    exit $Verdict.ExitCode

} catch {
    $Duration = (Get-Date) - $StartTime
    Write-Log "ERREUR: $_" "ERROR"
    Write-Log "Duration: $($Duration.TotalMinutes.ToString('F1')) min" "ERROR"
    Write-Log "=== META-AUDIT FAILED ==="
    exit 1
} finally {
    # Release lock file
    Remove-Item $LockFile -Force -ErrorAction SilentlyContinue
    # Cleanup prompt file (garder les 5 derniers)
    Get-ChildItem (Join-Path $LogDir "meta-audit-prompt-*.txt") -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending |
        Select-Object -Skip 5 |
        Remove-Item -Force -ErrorAction SilentlyContinue
}
