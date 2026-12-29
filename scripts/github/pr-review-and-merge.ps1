# PR Review and Merge Script for Coordinator
# Part of Issue #958 - Option E Implementation
# Usage: .\scripts\github\pr-review-and-merge.ps1 -PrNumber <PR_NUMBER>
#
# Tier-gate (#2565): GLM-class machines can only merge trivial PRs.
# Trivial criteria sourced from docs/harness/reference/pr-trivial-merge-policy.md.
#
# Exit codes (#5281) : 0 = le preflight est alle au bout. En dry-run : aucune ecriture,
# et ce n'est PAS un feu vert de fusion — state, mergeable et reviewDecision sont
# AFFICHES sur la ligne « mesure : », seules les conditions evaluees (etat OPEN, tier,
# CI) ont ete arbitrees : un dry-run sort 0 sur une PR en CHANGES_REQUESTED. Hors
# dry-run : checklist approuvee puis `gh pr merge` lance — son code de retour est
# examine et l'etat de la PR relu (#5299) : « merged » n'est annonce (console,
# dashboard) que si gh a rendu 0 ET que la relecture dit MERGED — et alors seulement
# il sort 0. 1 = refus/echec d'une condition evaluee, refus humain (N, confirmation
# non donnee), ou fusion non confirmee ; 3 = geste humain non confirme (entree fermee
# ou reponse vide) — rien n'a ete ecrit.
#
# #5579 (garde cote fusion) : sort en 1, sans ecriture, quand la base de la PR n'est
# pas `main` (PR empilee — rebaser sur main d'abord) ou quand l'une des gates requises
# (ci, secret-scan, lane-signature, pr-negation-autoclose ; Get-MergeGateVerdict) n'a
# pas de check-run sur la tete : `clean` sans gate dit « aucune verification requise ».
# La garde classe aussi Status/Conclusion de chaque gate (revue ai-01, 21/12) : absente,
# en attente (-Force possible) ou en echec (FAILURE, CANCELLED, TIMED_OUT, conclusion
# inconnue, SKIPPED d'une gate securite/identite — jamais contourne par -Force).
#
# #5563 (garde cote fusion) : sort en 1, sans ecriture, tant qu'une PR ouverte liste la
# branche de tete de cette PR comme sa base (Get-PullRequestsBasedOn ; liste illisible =
# refus) — `--delete-branch` la fermerait sans fusion et sans reouverture possible.
# Jamais contourne par -Force. Lue avant le tier-gate et relue juste avant gh pr merge.

param(
    [Parameter(Mandatory=$true)]
    [int]$PrNumber,

    [Parameter(Mandatory=$false)]
    [switch]$DryRun,

    [Parameter(Mandatory=$false)]
    [switch]$Force,

    [Parameter(Mandatory=$false)]
    [string]$Repo = "jsboige/roo-extensions"
)

$ErrorActionPreference = "Stop"

# Détail PR en REST seul (#4150 lot 3, doctrine #4604) : `gh pr view` brûlait un point
# GraphQL par invocation ; le helper compose la même forme (state MAJUSCULE, files[].path,
# statusCheckRollup majuscules) depuis l'API REST.
. "$PSScriptRoot\..\common\gh-pull-requests.ps1"

# === Tier-gate constants (#2565) ===
# Opus-class: full merge authority
$OpusClassMachines = @('MYIA-AI-01')
# GLM-class: trivial PRs only
$GlmClassMachines = @('MYIA-PO-2023', 'MYIA-PO-2024', 'MYIA-PO-2025', 'MYIA-PO-2026', 'MYIA-WEB1')

# Trivial title patterns (sourced from pr-trivial-merge-policy.md)
$TrivialTitlePatterns = @(
    '^test(\(coverage\))?: .+',
    '^chore\(submod\): bump pointer [a-f0-9]{7,} -> [a-f0-9]{7,}.*$',
    '^chore\(submod\): bundle pointer-bump .+',
    '^docs\([^)]+\): .+',
    '^(chore|docs)\(#?\d+\): .+\.gitkeep$',
    '^fix\(#?\d+\): .+ test (only|fixup).+$'
)

# Paths that make a PR non-trivial if touched
$ProtectedPaths = @(
    'src/', 'lib/', 'mcps/internal/servers/*/src/', 'mcps/internal/servers/*/build/',
    '.claude/', '.roo/', 'CLAUDE.md', '.roomodes', 'package*.json',
    '.github/workflows/', '.github/CODEOWNERS', '*.env*', '*.yml'
)

# File extensions that make a PR non-trivial (outside test dirs)
$ProtectedExtensions = @('.ts')

function Test-IsTrivialPR {
    param($PrData)
    $loc = $PrData.additions + $PrData.deletions

    # 1. LOC check: >=50 LOC total = non-trivial
    if ($loc -ge 50) {
        Write-Host "  [TIER-GATE] Non-trivial: total LOC = $loc (>=50)" -ForegroundColor DarkGray
        return $false
    }

    # 2. Title must match at least one trivial pattern
    $titleMatch = $false
    foreach ($pattern in $TrivialTitlePatterns) {
        if ($PrData.title -match $pattern) {
            $titleMatch = $true
            break
        }
    }
    if (-not $titleMatch) {
        Write-Host "  [TIER-GATE] Non-trivial: title does not match any trivial pattern" -ForegroundColor DarkGray
        return $false
    }

    # 3. Protected path check: no file in protected paths
    foreach ($file in $PrData.files) {
        $path = $file.path
        foreach ($protected in $ProtectedPaths) {
            if ($protected -like '*/*') {
                # Path prefix match
                if ($path -like "$protected*" -or $path -like "*/$protected*") {
                    Write-Host "  [TIER-GATE] Non-trivial: touches protected path $path" -ForegroundColor DarkGray
                    return $false
                }
            } else {
                if ($path -like $protected -or (Split-Path $path -Leaf) -like $protected) {
                    Write-Host "  [TIER-GATE] Non-trivial: touches protected file $path" -ForegroundColor DarkGray
                    return $false
                }
            }
        }

        # Protected extensions outside test dirs
        $ext = [System.IO.Path]::GetExtension($path)
        $inTestDir = $path -match '(^|/)tests?/' -or $path -match '(^|/)__tests__/'
        if ($ProtectedExtensions -contains $ext -and -not $inTestDir) {
            Write-Host "  [TIER-GATE] Non-trivial: $ext file outside test dir: $path" -ForegroundColor DarkGray
            return $false
        }
    }

    # 4. Labels check: 'security' label = non-trivial
    # (fetched separately if needed — check PR body/labels)
    # REST (#4150 lot 3) : `gh pr view --json labels` -> `gh api pulls/{n}` ; best-effort.
    try {
        $labels = & gh api "repos/$Repo/pulls/$($PrData.number)" --jq '.labels[].name' 2>$null
        if ($labels -contains 'security') {
            Write-Host "  [TIER-GATE] Non-trivial: labeled 'security'" -ForegroundColor DarkGray
            return $false
        }
    } catch {
        # Label check best-effort
    }

    return $true
}

function Get-MachineTier {
    $machine = $env:COMPUTERNAME
    if ($OpusClassMachines -contains $machine) { return 'opus' }
    if ($GlmClassMachines -contains $machine) { return 'glm' }
    # Unknown machine: treat as GLM-class (conservative)
    Write-Host "  [TIER-GATE] Unknown machine '$machine', treating as GLM-class (conservative)" -ForegroundColor Yellow
    return 'glm'
}

function Assert-NothingStackedAbove {
    # #5563 : une PR empilée AU-DESSUS de celle-ci (base = cette branche de tête) est
    # FERMÉE par GitHub dès que `--delete-branch` supprime sa base — sans fusion, et sans
    # réouverture possible (la base d'une PR fermée est immuable : rx#5466 -> rx#5534,
    # 20/12). Tant que `GET /pulls?base=<branche>&state=open` rend une PR, la fusion
    # (qui porte toujours --delete-branch) est refusée sans écriture. Liste illisible =
    # refus : une liste qu'on n'a pas lue n'est pas une liste vide. Jamais contournée par
    # -Force : la PR fermée ne se rouvre pas.
    # Appelée DEUX fois : avant le tier-gate (visible en dry-run, sur tout tier, et aucune
    # réponse n'est demandée pour une fusion vouée au refus) puis à l'instant de
    # l'écriture — une PR empilée pendant la revue ou la checklist est vue par la seconde.
    param([Parameter(Mandatory)][string]$HeadRef)

    $stacked = Get-PullRequestsBasedOn -Repo $Repo -Base $HeadRef
    if (-not $stacked.Ok) {
        Write-Host "✗ STACKED-ABOVE: open pull requests based on '$HeadRef' could not be read ($($stacked.Error)) — refusing to merge with --delete-branch (#5563)" -ForegroundColor Red
        Write-Host "  Nothing was written. Read the list again before merging." -ForegroundColor Yellow
        exit 1
    }
    $items = @($stacked.Items)
    if ($items.Count -eq 0) { return }
    Write-Host "✗ STACKED-ABOVE: $($items.Count) open pull request(s) list '$HeadRef' as their base — refusing to merge with --delete-branch (#5563):" -ForegroundColor Red
    foreach ($s in $items) { Write-Host "  - #$($s.Number) ($($s.HeadRefName))" -ForegroundColor Gray }
    Write-Host "  Retarget each of them to 'main' first (merge this PR after); rebase the stacked branch on main after the retarget, never before." -ForegroundColor Yellow
    exit 1
}

# Log header
Write-Host "`n=== PR Review and Merge ===" -ForegroundColor Cyan
Write-Host "PR #$PrNumber in $Repo" -ForegroundColor Cyan
Write-Host "Machine: $env:COMPUTERNAME" -ForegroundColor Cyan
if ($DryRun) {
    Write-Host "MODE: DRY RUN (no merge)" -ForegroundColor Yellow
}

# Step 1: Get PR details — REST via helper (#4150 lot 3) : même forme que
# `gh pr view --json title,author,body,headRefName,baseRefName,state,mergeable,
# additions,deletions,files,reviewDecision,statusCheckRollup | ConvertFrom-Json`.
Write-Host "`n[Step 1] Fetching PR details..." -ForegroundColor Cyan
$prDetail = Get-PullRequestDetail -Repo $Repo -Number $PrNumber
if (-not $prDetail.Ok) {
    Write-Host "✗ Failed to fetch PR details: $($prDetail.Error)" -ForegroundColor Red
    exit 1
}
$pr = $prDetail.Item

if ($pr.state -ne "OPEN") {
    Write-Host "✗ PR is not open (state: $($pr.state))" -ForegroundColor Red
    exit 1
}

# #5579 (c) — garde côté fusion : une PR dont la base n'est pas main est une PR
# empilée (ou mal ciblée). Avant #5579, aucune des quatre gates ne tournait sur elle
# (filtre de base main) et `mergeable_state: clean` disait « aucune vérification requise ».
# Refus : rebaser la branche sur main puis pousser — les gates tournent sur la nouvelle tête.
if ("$($pr.BaseRefName)" -ne 'main') {
    Write-Host "✗ STACKED-BASE: base branch is '$($pr.BaseRefName)', not 'main' — refusing to merge (#5579)" -ForegroundColor Red
    Write-Host "  Rebase the branch on main and push; the CI gates run on the new head." -ForegroundColor Yellow
    exit 1
}

# #5563 — garde côté fusion, PR empilée AU-DESSUS : la suppression de cette branche
# fermerait chaque PR ouverte qui la prend pour base (voir Assert-NothingStackedAbove).
# Lue ici, avant le tier-gate : le refus est visible en dry-run et sur tout tier ; elle
# est relue à l'instant de l'écriture (Step 5).
Assert-NothingStackedAbove -HeadRef "$($pr.HeadRefName)"

Write-Host "  Title: $($pr.title)" -ForegroundColor Gray
Write-Host "  Author: $($pr.author.login)" -ForegroundColor Gray
Write-Host "  Changes: +$($pr.additions) -$($pr.deletions) lines" -ForegroundColor Gray
Write-Host "  Files: $($pr.files.Count)" -ForegroundColor Gray
Write-Host "  Mergeable: $($pr.mergeable)" -ForegroundColor Gray

# === Tier-gate check (#2565) ===
Write-Host "`n[Tier Gate] Checking merge authority..." -ForegroundColor Cyan
$tier = Get-MachineTier
$isTrivial = Test-IsTrivialPR -PrData (@{title=$pr.title; additions=$pr.additions; deletions=$pr.deletions; files=$pr.files; number=$PrNumber})

Write-Host "  Machine tier: $tier | Trivial: $isTrivial" -ForegroundColor Gray

if ($tier -eq 'glm' -and -not $isTrivial) {
    Write-Host "`n✗ TIER-GATE BLOCKED: GLM-class machine cannot merge non-trivial PR" -ForegroundColor Red
    Write-Host "  This PR must be merged by Opus-class (ai-01/jsboige)." -ForegroundColor Red

    # Post escalation comment on PR
    $escalationComment = @"
## 🔒 Tier-Gate: Merge Refused (GLM-class)

**Machine:** $env:COMPUTERNAME
**Tier:** GLM-class (trivial-only merge authority)
**PR LOC:** $($pr.additions) + $($pr.deletions)
**Title:** $($pr.title)

This PR is **non-trivial** and cannot be merged by a GLM-class machine.
Escalating to **Opus-class (ai-01/jsboige)** for merge authorization.

*Ref: #2565 tier-gate policy*
"@

    if (!$DryRun) {
        try {
            gh pr comment $PrNumber --repo $Repo --body $escalationComment 2>$null
        } catch {
            Write-Host "  Could not post escalation comment" -ForegroundColor Yellow
        }
    } else {
        Write-Host "[DRY RUN] Would post escalation comment" -ForegroundColor Yellow
    }

    # Post [ASK] on dashboard for ai-01
    $askMessage = "[ASK] PR #$PrNumber is non-trivial (LOC $($pr.additions)+$($pr.deletions), title: $($pr.title)). GLM-class $env:COMPUTERNAME cannot merge. Requesting Opus-class merge authorization."
    Write-Host "  Dashboard escalation: $askMessage" -ForegroundColor Yellow

    exit 1
}

if ($tier -eq 'glm' -and $isTrivial) {
    Write-Host "  ✓ GLM-class merge authorized (trivial PR)" -ForegroundColor Green
} elseif ($tier -eq 'opus') {
    Write-Host "  ✓ Opus-class: full merge authority" -ForegroundColor Green
}

# Step 2: Check CI status
Write-Host "`n[Step 2] Checking CI status..." -ForegroundColor Cyan

# #4150 (garde CI sous-dépôt) : le profil CI dépend du DÉPÔT. L'ancien filtre
# en dur sur le nom de job parent refusait toute PR du sous-dépôt (jobs test/lint/
# roo-state-manager/docs, aucun job du profil parent) — dry-run ms#1806 rouge sur
# 7 jobs verts. Un dépôt SANS profil est refusé (fail-closed) : pas de repli parent.
$ciProfile = Get-CiCheckProfile -Repo $Repo
if (-not $ciProfile.Ok) {
    Write-Host "✗ No CI check profile declared for repo $Repo — cannot certify CI (fail-closed)" -ForegroundColor Red
    exit 1
}
# #4150 lot 4a : classification check-run (status/conclusion) via le helper —
# l'ancien test PENDING/FAILED/EXPECTED sur .status lisait le vocabulaire des
# commit-status legacy : un rouge (COMPLETED + FAILURE) ne bloquait jamais.
$ciChecks = @($pr.statusCheckRollup | Where-Object { $_.name -match $ciProfile.Pattern })

# #4838 review : un rollup PARTIEL n'est pas une CI verte. La classification ci-dessous
# juge les runs présents ; elle ne voit pas les jobs absents — « docs: SUCCESS » seul
# passait avec 1 run sur 7 au sous-dépôt. Required est $null sur le parent : ce bloc
# est invisible pour lui et son comportement « au moins un run » reste inchangé.
$ciMissing = Get-CiMissingRequiredChecks -Profile $ciProfile -Checks $ciChecks
if ($ciMissing.Count -gt 0) {
    Write-Host "✗ Incomplete $($ciProfile.Label) rollup — missing required check-run(s):" -ForegroundColor Red
    $ciMissing | ForEach-Object { Write-Host "  - $_" -ForegroundColor Gray }
    Write-Host "Cannot merge. A partial rollup does not certify CI." -ForegroundColor Red
    exit 1
}

$ciGate = Get-CiRollupGate -Checks $ciChecks
$ciPending = $ciGate.Pending
$ciFailed = $ciGate.Failed

# #4150 lot 5 suite (APPROVE #4628, trou a) : un ensemble de runs du profil VIDE
# rendait "✓ CI passed" — zéro run n'est pas un CI vert. Exiger au moins un run.
if ($ciChecks.Count -eq 0) {
    Write-Host "✗ No $($ciProfile.Label) check-runs found — cannot certify CI (empty set is not green)" -ForegroundColor Red
    if (!$Force) {
        Write-Host "Use -Force to merge anyway (not recommended)" -ForegroundColor Yellow
        exit 1
    }
    Write-Host "  -Force: proceeding WITHOUT any $($ciProfile.Label) run" -ForegroundColor Yellow
}

if ($ciPending) {
    Write-Host "✗ CI still pending..." -ForegroundColor Yellow
    $ciPending | ForEach-Object { Write-Host "  - $($_.name): $($_.status)" -ForegroundColor Gray }
    if (!$Force) {
        Write-Host "Use -Force to merge anyway (not recommended)" -ForegroundColor Yellow
        exit 1
    }
}

if ($ciFailed) {
    Write-Host "✗ CI failed!" -ForegroundColor Red
    $ciFailed | ForEach-Object { Write-Host "  - $($_.name): $($_.status)" -ForegroundColor Red }
    Write-Host "Cannot merge. PR author must fix CI issues." -ForegroundColor Red
    exit 1
}

# #5579 (c) — les gates requises doivent avoir tourné sur la tête ET avoir passé : un
# rollup réduit à build-and-test (ou à `sync` seul, cas d'une PR empilée avant #5579)
# n'est pas une CI verte — `clean` sans gate veut dire « aucune vérification requise ».
# Revue ai-01 (21/12) : la présence seule ne certifie rien (un gitleaks FAILURE ou un
# lane-signature IN_PROGRESS passait une garde qui ne lisait que les noms) — la garde
# classe donc chaque gate par Status/Conclusion et refuse toutes les familles.
$gateVerdict = Get-MergeGateVerdict -Repo $Repo -Checks $pr.statusCheckRollup

if ($gateVerdict.Missing.Count -gt 0) {
    Write-Host "✗ Required gate check-run(s) absent from the PR head — the gates did not run on this head (#5579):" -ForegroundColor Red
    $gateVerdict.Missing | ForEach-Object { Write-Host "  - $_" -ForegroundColor Gray }
    Write-Host "Cannot merge: clean without the gates means no check was required, not verified." -ForegroundColor Red
    exit 1
}

# En échec, annulé, expiré, conclusion inconnue, SKIPPED sur une gate sécurité/identité :
# refus non contournable par -Force — un gate rouge ou non vérifié n'est pas un passage.
if ($gateVerdict.Failed.Count -gt 0) {
    Write-Host "✗ Required gate(s) did not pass on the PR head (#5579):" -ForegroundColor Red
    $gateVerdict.Failed | ForEach-Object { Write-Host "  - $_" -ForegroundColor Red }
    Write-Host "Cannot merge: a failed or unverified gate is not a pass (not bypassable by -Force)." -ForegroundColor Red
    exit 1
}

# En attente (QUEUED/IN_PROGRESS) : suit la règle -Force existante, comme $ciPending.
if ($gateVerdict.Pending.Count -gt 0) {
    Write-Host "✗ Required gate(s) still pending on the PR head (#5579):" -ForegroundColor Yellow
    $gateVerdict.Pending | ForEach-Object { Write-Host "  - $_" -ForegroundColor Gray }
    if (!$Force) {
        Write-Host "Use -Force to merge anyway (not recommended)" -ForegroundColor Yellow
        exit 1
    }
    Write-Host "  -Force: proceeding with pending gate(s)" -ForegroundColor Yellow
}

Write-Host "✓ CI passed" -ForegroundColor Green

# Step 3: sk-agent code review (if >50 LOC)
if ($pr.additions -gt 50 -or $pr.deletions -gt 50) {
    Write-Host "`n[Step 3] Running sk-agent code review (>50 LOC)..." -ForegroundColor Cyan

    # Get PR diff
    $diffFile = [System.IO.Path]::GetTempFileName()
    gh pr diff $PrNumber --repo $Repo --color=never | Out-File -FilePath $diffFile -Encoding UTF8

    # Check if sk-agent MCP is available
    $skAgentAvailable = $false
    try {
        $tools = mcp-list-tools 2>$null | ConvertFrom-Json
        if ($tools.tools.name -contains "run_conversation") {
            $skAgentAvailable = $true
        }
    } catch {
        # sk-agent not available via MCP
    }

    if ($skAgentAvailable) {
        # Run sk-agent code review via MCP
        # INTEGRATION TRACING TEMPLATE (issue #1471) - focuses on context flow, not just diff correctness
        $filesTouched = $pr.files | ForEach-Object { $_.path } | Out-String
        $reviewPrompt = @"
Review this PR with a focus on INTEGRATION, not just diff correctness.

DIFF:
```
$(Get-Content $diffFile -Raw)
```

FILES TOUCHED:
$filesTouched

CONTEXT TRACING (required):
For each new field, API, or modified behavior in this PR:
1. Where does a value enter the system? (tool input, request body, env var)
2. Where is it validated? (schema, Zod, manual checks)
3. What code CONSUMES it downstream?
4. Where does it have side effects? (network call, DB write, message dispatch)
5. At each step: is required context (workspace, machineId, auth, traceId) preserved?

Use the codebase to trace these. If the PR adds/modifies a schema field,
grep for consumers. If it changes a function signature, find callers.

CRITICAL PATTERNS TO HUNT:
- Silent failures: `.catch(() {})`, fire-and-forget without logging
- Context loss: passing `machineId` alone where `{`machineId`, workspace}` is needed
- Defaults papering over bugs: `|| undefined`, `?? ''`, `|| []` when missing input should error
- E2E test gap: does any test exercise the full flow from input to effect?
- Dual-definition: check if the same schema/type is duplicated elsewhere (tool-definitions vs handler source)

VERDICT: APPROVE / REQUEST_CHANGES / COMMENT.
Be specific about bugs NOT in the diff but exposed/obscured by it.
"@

        # #5313 : les arguments de mcp-call-tool forment UN argument JSON. L'ancienne forme
        # inline `arguments="{\"prompt\": ...}"` etait eclatee a l'analyse : `\"` n'est pas
        # un echappement PowerShell, la chaine s'arretait au premier guillemet et `#` ouvrait
        # un commentaire (mesure 11/12, bouchon qui journalise ses arguments : l'outil n'a
        # jamais recu un `arguments` en JSON valide). ConvertTo-Json echappe guillemets,
        # barres obliques et sauts de ligne d'un coup ; la variable est passee en UN argument.
        $reviewArgsObj = [ordered]@{ prompt = $reviewPrompt; conversation = 'code-review' }
        $reviewArgs = $reviewArgsObj | ConvertTo-Json -Compress -Depth 3
        $reviewResult = mcp-call-tool tool="run_conversation" arguments=$reviewArgs 2>$null

        if ($LASTEXITCODE -eq 0 -and $reviewResult) {
            $reviewComment = @"
## sk-agent Code Review (automated)

**Reviewer:** myia-ai-01 coordinator + sk-agent LLM analysis
**Date:** $(Get-Date -Format "yyyy-MM-dd HH:mm:ss")
**PR:** #$PrNumber - $($pr.title)

$reviewResult

---
*This review was automatically generated. Critical issues must be addressed before merge.*
"@

            # Post review as PR comment
            if (!$DryRun) {
                gh pr comment $PrNumber --repo $Repo --body $reviewComment
                Write-Host "✓ Review posted as PR comment" -ForegroundColor Green
            } else {
                Write-Host "[DRY RUN] Would post review comment:" -ForegroundColor Yellow
                Write-Host $reviewComment
            }
        } else {
            Write-Host "⚠ sk-agent review failed, skipping..." -ForegroundColor Yellow
        }
    } else {
        Write-Host "⚠ sk-agent not available via MCP, skipping review..." -ForegroundColor Yellow
        Write-Host "  To enable: Configure sk-agent MCP in mcp_settings.json" -ForegroundColor Gray
    }

    Remove-Item $diffFile -ErrorAction SilentlyContinue
} else {
    Write-Host "`n[Step 3] Skipping sk-agent review (≤50 LOC, not required)" -ForegroundColor Gray
}

# Step 4: Manual review checklist
Write-Host "`n[Step 4] Manual review checklist..." -ForegroundColor Cyan

$checklist = @(
    @{ Check = "No code deletion without proof"; Status = $null },
    @{ Check = "No protected directory edits (synthesis/, narrative/)"; Status = $null },
    @{ Check = "Tests preserved (or updated)"; Status = $null },
    @{ Check = "No new stubs (return null, TODO)"; Status = $null },
    @{ Check = "No console.log in new code"; Status = $null },
    @{ Check = "Diff is proportional (not mass deletion)"; Status = $null },
    @{ Check = "Build + tests pass"; Status = $true },
    @{ Check = "No plan-based destruction"; Status = $null }
)

if ($DryRun) {
    # #5281 : un dry-run n'a pas de terminal interactif — et ne doit jamais en attendre.
    # La checklist et la confirmation de fusion sont des gestes d'HUMAIN : un dry-run
    # les rend « non effectuees », jamais « approuvees ». Le verdict separe ce qui a ete
    # MESURE (etat, tier, CI, LOC, reviewDecision) de ce qui n'a pas ete fait.
    Write-Host "  [DRY RUN] Aucune invite : les $($checklist.Count) items de la checklist ne sont PAS mesures" -ForegroundColor Yellow
    $checklist | ForEach-Object { Write-Host "    - $($_.Check) : non mesure" -ForegroundColor Gray }
    Write-Host "`n=== VERDICT (dry-run) ===" -ForegroundColor Yellow
    Write-Host "  mesure : state=$($pr.state) mergeable=$($pr.mergeable) tier=$tier trivial=$isTrivial LOC=+$($pr.additions)-$($pr.deletions) CI=$($ciProfile.Label) runs=$($ciChecks.Count) review=$($pr.ReviewDecision)" -ForegroundColor Gray
    Write-Host "  non effectue : checklist de revue manuelle ($($checklist.Count) items), confirmation de fusion, commentaires, fusion" -ForegroundColor Gray
    Write-Host "  aucune ecriture (ni PR, ni depot)" -ForegroundColor Yellow
    Write-Host "`n=== Review Complete (dry-run) ===" -ForegroundColor Green
    exit 0
}

Write-Host "  Review each item and press Y to approve, N to reject, S to skip:" -ForegroundColor Gray
foreach ($item in $checklist) {
    $response = Read-Host "  [$($item.Check)]"
    if ([string]::IsNullOrWhiteSpace($response)) {
        # #5281 : Read-Host rend $null (ou vide) quand l'entree est fermee (terminal non
        # interactif, stdin NUL) ; `$null.ToUpper()` levait InvokeMethodOnNull. Une reponse
        # ABSENTE n'est pas un accord — refus explicite, aucune ecriture, jamais simulee.
        # Changement annonce : avant #5281, une ligne vide (Entree) laissait l'item non
        # revu sans rien dire ; elle refuse desormais comme une entree fermee.
        Write-Host ""
        Write-Host "✗ [REFUSED] aucune reponse pour '$($item.Check)' — entree fermee ou reponse vide." -ForegroundColor Red
        Write-Host "  Une confirmation humaine est requise ; rien n'a ete ecrit (ni commentaire, ni fusion)." -ForegroundColor Red
        exit 3
    }
    # Comparaison sans Trim, comme avant #5281 : une reponse entouree de blancs («  y  »,
    # «  n  ») ne vaut ni approbation ni rejet — l'item reste non revu et la confirmation
    # de fusion est demandee en fin de parcours.
    switch ($response.ToUpper()) {
        "Y" { $item.Status = $true }
        "N" { $item.Status = $false }
        "S" { $item.Status = $null }
    }
}

$failedChecks = $checklist | Where-Object { $_.Status -eq $false }
$skippedChecks = $checklist | Where-Object { $_.Status -eq $null }

if ($failedChecks) {
    Write-Host "`n✗ Review failed:" -ForegroundColor Red
    $failedChecks | ForEach-Object { Write-Host "  - $($_.Check)" -ForegroundColor Red }
    Write-Host "`nRequest changes from PR author." -ForegroundColor Yellow
    # #5281 (complement ai-01) : la publication du refus suit la meme garde que les
    # autres ecritures — un dry-run ne publie rien, meme si un jour la checklist y tournait.
    if (-not $DryRun) {
        gh pr comment $PrNumber --repo $Repo --body @"
## ❌ Review Changes Requested

The following items must be addressed:

$($failedChecks | ForEach-Object { "- $($_.Check)`n" } )

Please fix and re-push. The coordinator will review again.
"@
    } else {
        Write-Host "[DRY RUN] Would post changes-requested comment" -ForegroundColor Yellow
    }
    exit 1
}

if ($skippedChecks) {
    Write-Host "`n⚠ Some checks were skipped:" -ForegroundColor Yellow
    $skippedChecks | ForEach-Object { Write-Host "  - $($_.Check)" -ForegroundColor Yellow }

    $confirm = Read-Host "Merge anyway with skipped checks? (y/N)"
    if ([string]::IsNullOrWhiteSpace($confirm)) {
        # #5281 : entree fermee ou ligne vide = pas de confirmation = pas de fusion, dit
        # explicitement. Avant #5281, une ligne vide disait « Merge cancelled. » (exit 1).
        Write-Host "✗ [REFUSED] aucune reponse a la confirmation de fusion — entree fermee ou reponse vide." -ForegroundColor Red
        Write-Host "  Rien n'a ete ecrit (ni commentaire, ni fusion)." -ForegroundColor Red
        exit 3
    }
    # Comparaison sans Trim, comme avant #5281 : «  y  » annule la fusion.
    if ($confirm.ToUpper() -ne "Y") {
        Write-Host "Merge cancelled." -ForegroundColor Yellow
        exit 1
    }
}

# Step 5: Merge
Write-Host "`n[Step 5] Merging PR..." -ForegroundColor Cyan

if (!$DryRun) {
    # #5563 : relue à l'instant de l'écriture — une PR empilée pendant la revue ou la
    # checklist est encore vue avant que --delete-branch ne ferme la sienne.
    Assert-NothingStackedAbove -HeadRef "$($pr.HeadRefName)"

    # Squash merge
    # #5299 : le code de retour et la sortie de gh sont LUS. Un echec de `gh pr merge`
    # disait « PR merged », exit 0, et un [DONE] au dashboard (mesure 11/12, 5.1 et 7.7).
    # EAP=Continue le temps de cet appel : sous EAP=Stop, la 1re ligne de stderr d'un
    # natif redirige leve une erreur terminante avant la lecture de $LASTEXITCODE (#3731).
    $savedEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $mergeOutput = @(gh pr merge $PrNumber --repo $Repo --squash --delete-branch --subject "Merge PR #$PrNumber" --body "Automated merge by coordinator after review approval." 2>&1 | ForEach-Object { "$_" })
    $mergeExit = $LASTEXITCODE
    $ErrorActionPreference = $savedEap

    # #5299 : la fusion se LIT, elle ne se deduit pas du code de retour — exit 0 alors que
    # la PR reste ouverte n'est pas une fusion. Un seul appel REST : le detail complet
    # paierait fichiers+revues+check-runs pour deux scalaires.
    $after = Invoke-GhApiJson -Url "repos/$Repo/pulls/$PrNumber" -Jq '{state: .state, merged: .merged}'
    $afterJson = if ($after.Ok) { @($after.Lines) -join "`n" } else { '' }
    $afterPr = $null
    if ($afterJson.Trim()) { $afterPr = $afterJson | ConvertFrom-Json }
    $isMerged = [bool]$afterPr -and [bool]$afterPr.merged
    if ($isMerged) { $stateRead = 'MERGED' }
    elseif ($afterPr) { $stateRead = if ("$($afterPr.state)" -eq 'open') { 'OPEN (not merged)' } else { 'CLOSED (not merged)' } }
    else { $stateRead = "unreadable ($(if ($after.Ok) { 'empty answer' } else { $after.Error }))" }

    # #5299 : les deux sont exigees pour annoncer (points 1 et 2 de l'issue) : gh a rendu
    # 0 ET la relecture dit MERGED. Un code non nul reste une erreur, meme si l'etat relu
    # dit MERGED : l'un et l'autre sont affiches.
    $mergeConfirmed = ($mergeExit -eq 0 -and $isMerged)
    if (-not $mergeConfirmed) {
        Write-Host "`n✗ Merge NOT confirmed" -ForegroundColor Red
        Write-Host "  gh pr merge exit code : $mergeExit" -ForegroundColor Red
        Write-Host "  PR state re-read       : $stateRead" -ForegroundColor Red
        $mergeOutput | ForEach-Object { Write-Host "  | $_" -ForegroundColor Red }
        # #5299 : rien au dashboard, comme les autres refus du garde : un rapport « merged »
        # etait poste sur la seule force d'un appel qui avait echoue.
        exit 1
    }

    Write-Host "✓ PR #$PrNumber merged (gh exit 0, state re-read: MERGED)" -ForegroundColor Green
    $mergeOutput | ForEach-Object { Write-Host "  | $_" -ForegroundColor Gray }
    # #5299 : « branch deleted » seulement LUE. Absence = ensemble vide mesure
    # (matching-refs rend [] ; un echec de lecture est dit comme tel).
    # #5321 : le nom est encode segment par segment dans le chemin (`/` conserve). Nu, il
    # n'arrive jamais entier : `#` ouvre un fragment (lecture sur un nom tronque) et `%`
    # casse l'URL (mesure 13/12 : invalid URL escape "%pc" -> « not verified »).
    $encodedBranch = ((@($pr.HeadRefName -split '/') | ForEach-Object { [uri]::EscapeDataString($_) }) -join '/')
    $branchRefs = Invoke-GhApiJson -Url "repos/$Repo/git/matching-refs/heads/$encodedBranch" -Jq '.[].ref'
    if (-not $branchRefs.Ok) { $branchRead = "not verified ($($branchRefs.Error))" }
    elseif (@($branchRefs.Lines) -contains "refs/heads/$($pr.HeadRefName)") { $branchRead = 'still present' }
    else { $branchRead = "not found in $Repo after merge" }
    $branchColor = if ($branchRead -eq 'still present') { 'Yellow' } elseif ($branchRefs.Ok) { 'Green' } else { 'Yellow' }
    Write-Host "  branch $($pr.HeadRefName): $branchRead" -ForegroundColor $branchColor

    # Report to dashboard
    $dashboardMessage = @"
### PR #$PrNumber Merged

**Title:** $($pr.title)
**Author:** $($pr.author.login)
**Changes:** +$($pr.additions) -$($pr.deletions)
**CI:** Passed
**Review:** Coordinator + sk-agent (if >50 LOC)
**Verified:** gh pr merge exit 0, state re-read MERGED, branch $($pr.HeadRefName) $($branchRead)

**Machine:** $env:COMPUTERNAME ($tier-tier)
**Date:** $(Get-Date -Format "yyyy-MM-dd HH:mm:ss")
"@
    # #5299 : le contenu est du texte libre (titre, sortie de gh) : echappe pour JSON.
    # L'argument est une chaine CONSTRUITE : l'ancienne forme inline `\"` etait eclatee au
    # parse (arguments={\action\:\append\,... : jamais un JSON valide).
    # #5321 : la chaine est construite par ConvertTo-Json, comme celle de la revue sk-agent
    # (#5313). L'echappement a la main couvrait `\`, `"`, CR et LF seulement : une
    # tabulation ou un autre caractere de controle dans un titre rendait l'argument
    # invalide et le rapport de fusion etait perdu (la fusion, elle, etait faite).
    # #5870: le workspace est nommé EXPLICITEMENT — sans lui, l'écriture part
    # sur le défaut du serveur MCP, qui peut être le dossier du paquet serveur
    # (`roo-state-manager`), clé qui n'est le dashboard d'aucun workspace.
    $workspaceName = Split-Path -Leaf (Resolve-Path "$PSScriptRoot\..\..").Path
    $reportArgsObj = [ordered]@{ action = 'append'; type = 'workspace'; workspace = $workspaceName; tags = @('DONE', 'pr-merge'); content = $dashboardMessage }
    $reportArgs = $reportArgsObj | ConvertTo-Json -Compress -Depth 3
    try {
        mcp-call-tool tool=roosync_dashboard arguments=$reportArgs
    } catch {
        Write-Host "⚠ Could not report to dashboard (MCP unavailable)" -ForegroundColor Yellow
    }
} else {
    Write-Host "[DRY RUN] Would merge PR now" -ForegroundColor Yellow
}

Write-Host "`n=== Review Complete ===" -ForegroundColor Green
# #5299 : 0 explicite, comme le dry-run. Appele dans un meme processus (`& $guard`), le
# chemin reussi laissait $LASTEXITCODE au code de la derniere commande native : mesure
# 11/12, enfant 5.1 - 1 apres une fusion confirmee dont la lecture de branche echoue.
# Sous -File, la fin normale rendait deja 0 (5.1 et 7.7).
exit 0
