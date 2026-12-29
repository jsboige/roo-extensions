<#
.SYNOPSIS
    Nettoie un worktree apres merge de la PR.

.FAMILY
    F2 (PR-workflow) — appelée par `scripts/worktrees/create-worktree.ps1` et `scripts/worktrees/submit-pr.ps1`.

    Voir aussi (alignement Tâche A #3422, CONSOLIDATION-SCRIPTS-SUPERSEDED.md §2) :
      - F1 planifiée : `scripts/maintenance/cleanup-orphan-worktrees.ps1` (+ `install-worktree-cleanup-schtask.ps1`) — daily/weekly schtask.
      - F3 alternative : `scripts/claude/worktree-cleanup.ps1` (+ `install-worktree-cleanup-scheduled-task.ps1`) — daily 02:00 + skills.

    Différences de scope :
      - F2 (ce script) : cleanup **unitaire** post-merge PR (#IssueNumber requis). Supprime worktree + branche local + remote.
      - F1            : cleanup **.claude/worktrees/** orphelins anciens (>= 7j, mode dry-run défaut).
      - F3            : cleanup **combiné** (worktrees + branches loc + dead remote via PR state, >= 30j par défaut).

.DESCRIPTION
    - Supprime le worktree Git
    - Supprime la branche locale et remote
    - Nettoie le dossier sur disque

.PARAMETER IssueNumber
    Numero de l'issue GitHub

.PARAMETER WorktreeRoot
    Dossier racine des worktrees (defaut: ../roo-extensions-wt)

.PARAMETER KeepRemote
    Ne pas supprimer la branche remote (defaut: false)

.PARAMETER Force
    Forcer la suppression meme si non merge (defaut: false)

.EXAMPLE
    .\cleanup-worktree.ps1 -IssueNumber 417
    .\cleanup-worktree.ps1 -IssueNumber 417 -Force
#>

param(
    [Parameter(Mandatory=$true)]
    [int]$IssueNumber,

    [string]$WorktreeRoot = "",

    [switch]$KeepRemote,

    [switch]$Force
)

$ErrorActionPreference = "Stop"

# Garde jonction (#2933 classe des incidents jonction, 29/12 po-2024) : `git worktree remove`
# SUIT une jonction et supprime l'arbre CIBLE. Le helper délie chaque reparse point trouvé sous
# la cible sans le suivre ; s'il en survit, on ne supprime rien (meme contrat que F1/F3).
$pathGuards = Join-Path $PSScriptRoot "..\common\path-guards.ps1"
if (Test-Path -LiteralPath $pathGuards) {
    . $pathGuards
} else {
    Write-Error "Garde de chemins introuvable: $pathGuards - suppression refusee."
    exit 1
}

# Detecter le repo racine
# cmd-layer stderr discard (#3731 class, lot 2): a PS-level `2>$null`/`2>&1` still lets
# PS 5.1 mint ErrorRecords from stderr; under the file-global EAP=Stop the first one
# terminates. `2>nul`/`2>&1` inside `& cmd /c "..."` never creates one, under any EAP.
$RepoRoot = (& cmd /c "git rev-parse --show-toplevel 2>nul") | Select-Object -First 1
if (-not $RepoRoot) {
    Write-Error "Pas dans un depot Git."
    exit 1
}

if (-not $WorktreeRoot) {
    $WorktreeRoot = Join-Path (Split-Path $RepoRoot -Parent) "roo-extensions-wt"
}

Write-Host "=== Worktree Cleanup ===" -ForegroundColor Cyan
Write-Host "Repo:    $RepoRoot"
Write-Host "Issue:   #$IssueNumber"
Write-Host ""

# 1. Trouver la branche et le worktree correspondant
Write-Host "[1/4] Recherche worktree pour issue #$IssueNumber..." -ForegroundColor Yellow

$worktreeList = & cmd /c "git worktree list --porcelain 2>nul"
$targetBranch = $null
$targetPath = $null

# Chercher dans les worktrees existants
$worktrees = & cmd /c "git worktree list 2>nul"
foreach ($wt in $worktrees) {
    if ($wt -match "\[(.+)\]") {
        $branch = $Matches[1]
        if ($branch -match "feature/$IssueNumber-") {
            $targetBranch = $branch
            $targetPath = ($wt -split '\s+')[0]
            break
        }
    }
}

# Aussi chercher par nom de branche si worktree non trouve
if (-not $targetBranch) {
    $branches = & cmd /c "git branch --list feature/$IssueNumber-* 2>nul"
    if ($branches) {
        # Strip BOTH git branch-list markers: '*' (current branch) AND '+' (checked
        # out in another worktree). The original regex `\*?` only stripped '*', so a
        # branch still checked out in a worktree passed through as "+ feature/..." and
        # broke the downstream worktree/branch removal. [*+]? covers both markers.
        $targetBranch = ($branches[0] -replace '^\s*[*+]?\s*', '').Trim()
        # Chercher le dossier
        $possiblePath = Get-ChildItem $WorktreeRoot -Directory -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -match "^$IssueNumber-" } |
            Select-Object -First 1
        if ($possiblePath) {
            $targetPath = $possiblePath.FullName
        }
    }
}

if (-not $targetBranch) {
    Write-Error "Aucun worktree ou branche trouve pour issue #$IssueNumber"
    Write-Host "Worktrees existants:"
    & cmd /c "git worktree list 2>nul"
    Write-Host ""
    Write-Host "Branches feature existantes:"
    & cmd /c "git branch --list feature/* 2>nul"
    exit 1
}

Write-Host "  Branche: $targetBranch"
Write-Host "  Chemin:  $targetPath"
Write-Host ""

# 2. Verifier si la branche est mergee
Write-Host "[2/4] Verification merge..." -ForegroundColor Yellow
$isMerged = & cmd /c "git branch --merged main --list $targetBranch 2>nul"
if (-not $isMerged -and -not $Force) {
    Write-Warning "La branche '$targetBranch' n'est PAS encore mergee dans main."
    $response = Read-Host "Supprimer quand meme? (o/N)"
    if ($response -ne "o" -and $response -ne "O") {
        Write-Host "Annule. Utilisez -Force pour forcer." -ForegroundColor Red
        exit 0
    }
}
if ($isMerged) {
    Write-Host "  Branche mergee dans main."
} else {
    Write-Host "  Branche NON mergee (suppression forcee)." -ForegroundColor Yellow
}

# 3. Supprimer le worktree
Write-Host "[3/4] Suppression worktree..." -ForegroundColor Yellow
if ($targetPath -and (& cmd /c "git worktree list 2>nul" | Select-String $targetPath)) {
    # Junction guard : `git worktree remove` suit une jonction et supprime l'arbre CIBLE
    # (mesure 10/10, PS 5.1.26100 ; 3e occurrence le 29/12 sur po-2024 : 154 fichiers suivis du
    # RSM du clone principal, `.env` et `build/`). On delie TOUS les reparse points sous la cible
    # avant le remove ; s'il en survit, on ne supprime rien.
    if (Test-Path -LiteralPath $targetPath) {
        $links = Remove-ReparsePointsUnder -Path $targetPath
        foreach ($l in $links.Unlinked) { Write-Host "  Lien de jonction delie: $l" }
        if (-not $links.AllUnlinked) {
            Write-Error "REFUS (garde jonction): impossible de delier $($links.Failed -join '; ') - rien n'est supprime."
            exit 1
        }
    }
    # $targetPath is a caller-reachable filesystem path — quoted doubled inside the
    # cmd string (bare splicing breaks at the first space, measured under 5.1 in #3740).
    if ($Force) {
        & cmd /c "git worktree remove ""$targetPath"" --force 2>&1"
    } else {
        & cmd /c "git worktree remove ""$targetPath"" 2>&1"
    }
    Write-Host "  Worktree supprime."
} elseif ($targetPath -and (Test-Path $targetPath)) {
    Write-Host "  Worktree pas dans git, suppression dossier..."
    # Meme garde : un dossier residuel peut porter une jonction vivante (mesure 29/11).
    $links = Remove-ReparsePointsUnder -Path $targetPath
    foreach ($l in $links.Unlinked) { Write-Host "  Lien de jonction delie: $l" }
    if (-not $links.AllUnlinked) {
        Write-Error "REFUS (garde jonction): impossible de delier $($links.Failed -join '; ') - rien n'est supprime."
        exit 1
    }
    Remove-Item $targetPath -Recurse -Force
    Write-Host "  Dossier supprime."
} else {
    Write-Host "  Pas de worktree a supprimer."
}

# Nettoyer les references worktree invalides
& cmd /c "git worktree prune 2>nul"

# 4. Supprimer les branches
Write-Host "[4/4] Suppression branches..." -ForegroundColor Yellow

# Branche locale
$deleteFlag = if ($Force -or -not $isMerged) { "-D" } else { "-d" }
& cmd /c "git branch $deleteFlag $targetBranch 2>&1" | Out-Null
Write-Host "  Branche locale '$targetBranch' supprimee."

# Branche remote
if (-not $KeepRemote) {
    $remoteBranch = & cmd /c "git ls-remote --heads origin $targetBranch 2>nul"
    if ($remoteBranch) {
        & cmd /c "git push origin --delete $targetBranch 2>&1" | Out-Null
        Write-Host "  Branche remote supprimee."
    } else {
        Write-Host "  Pas de branche remote a supprimer."
    }
}

# Nettoyer le dossier racine si vide
if ((Test-Path $WorktreeRoot) -and -not (Get-ChildItem $WorktreeRoot -Directory)) {
    Remove-Item $WorktreeRoot -Force
    Write-Host "  Dossier racine worktrees supprime (vide)."
}

Write-Host ""
Write-Host "=== Cleanup termine ===" -ForegroundColor Green
Write-Host ""
Write-Host "Worktrees restants:" -ForegroundColor Cyan
git worktree list
