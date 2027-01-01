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
#
# #6071 : tete epinglee, message de squash conserve, chemin NON INTERACTIF.
# -HeadSha epingle la tete revue : si la tete de la PR n'est plus celle-la, le run
# refuse AVANT toute ecriture, et `gh pr merge --match-head-commit` refuse de meme.
# Sans -HeadSha, c'est la tete lue au debut du run qui est passee.
# -Subject / -BodyFile portent le message du squash ; sans eux, le titre de la PR
# suivi de « (#N) » et les trailers du dernier commit (Lane:, Co-Authored-By:) —
# le message d'aujourd'hui (« Merge PR #N ») jetait le titre du changement et la
# trace de lane.
# -ReviewFile selectionne le chemin NON INTERACTIF : plus aucune question n'est posee
# (ni checklist, ni confirmation), la revue du fichier est postee comme approbation
# par l'identite qui n'est pas l'auteur (gh-as.ps1), puis reviewDecision est relu et
# doit valoir APPROVED. Sans -ReviewFile, le chemin interactif d'aujourd'hui reste
# (la seule chose qui change : le message du squash, qui est le defaut demande).
#
# Codes de refus du chemin non interactif (ordre de reference : commentaire 1 de #6071) :
#   2 = usage ou fichier manquant (revue, corps, message du dernier commit, trailer Lane)
#   3 = la tete a bouge : la tete epinglee n'est plus celle de la PR
#   4 = les checks : reponse illisible, liste vide, champ manquant, gate absente, ou un
#       check quelconque de la tete rouge ou en attente
#   5 = l'approbation n'a pas ete relue APPROVED
#   7 = label restreint (critical, security, harness-change)
#   8 = la PR ferme une issue (closingIssuesReferences)
#   9 = la fusion a echoue (gh pr merge non nul, ou l'etat relu n'est pas MERGED)
#  10 = chemin sous plafond (.claude/rules, .claude/configs, .claude/commands, CLAUDE.md)
# Chaque refus a son interrupteur pour passer outre : -AllowRestrictedLabel,
# -AllowClosesIssue, -AllowCappedPath. -Force n'a pas d'effet sur ce chemin : un
# controle illisible ne se contourne pas. Le tier-gate (autorite de fusion de la
# machine) reste applique, verifie au moment de la fusion sur ce chemin. Une PR
# fermee reste refusee en 1 (garde existante, en amont de ce chemin).

param(
    [Parameter(Mandatory=$true)]
    [int]$PrNumber,

    [Parameter(Mandatory=$false)]
    [switch]$DryRun,

    [Parameter(Mandatory=$false)]
    [switch]$Force,

    [Parameter(Mandatory=$false)]
    [string]$Repo = "jsboige/roo-extensions",

    # --- #6071 : tete epinglee, message de squash, chemin non interactif ---
    [Parameter(Mandatory=$false)]
    [string]$HeadSha,

    [Parameter(Mandatory=$false)]
    [string]$Subject,

    [Parameter(Mandatory=$false)]
    [string]$BodyFile,

    [Parameter(Mandatory=$false)]
    [string]$ReviewFile,

    [Parameter(Mandatory=$false)]
    [switch]$AllowRestrictedLabel,

    [Parameter(Mandatory=$false)]
    [switch]$AllowClosesIssue,

    [Parameter(Mandatory=$false)]
    [switch]$AllowCappedPath,

    [Parameter(Mandatory=$false)]
    [string]$Approver,

    [Parameter(Mandatory=$false)]
    [string]$MergeIdentity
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

# === #6071 : les faits que REST ne rend pas, et le message de squash ===

# La requete des faits de fusion (#6071). Le nom de workflow d'un check-run ne sort
# que de checkSuite.workflowRun.workflow.name : sans lui, deux jobs homonymes de deux
# workflows differents ne sont pas distinguables, et un check relance par une version
# plus recente de lui-meme laisse deux lignes de meme nom dans le rollup.
$script:MergeFactsQuery = @'
query($owner:String!,$name:String!,$number:Int!){
  repository(owner:$owner,name:$name){
    pullRequest(number:$number){
      isDraft
      closingIssuesReferences(first:50){ pageInfo{ hasNextPage } nodes{ number } }
      statusCheckRollup{ contexts(first:100){ pageInfo{ hasNextPage } nodes{
        ... on CheckRun { name status conclusion startedAt databaseId checkSuite { workflowRun { workflow { name } } } }
        ... on StatusContext { context state }
      } } }
    }
  }
}
'@

function Get-PrMergeFacts {
    <#
    .SYNOPSIS
        Les faits de fusion que l'API REST ne rend pas : le caractere brouillon, les
        issues fermees par la PR, et le nom de workflow de chaque check-run.
    .DESCRIPTION
        #6071 : un check-run qui a tourne deux fois (relance par une version plus
        recente de lui-meme) laisse DEUX lignes de meme nom dans le rollup ; celle a
        lire est la DERNIERE. REST ne rend ni closingIssuesReferences, ni isDraft, ni
        le workflow : UN appel GraphQL.
        Une reponse illisible est Ok = $false : une liste de checks qu'on n'a pas lue
        n'est pas une liste vide (#6071 : « un controle illisible est un refus »).
    .OUTPUTS
        @{ Ok = bool; Checks = object[]; ClosingIssues = int[]; IsDraft = bool; Error }
        Checks : Name, Status, Conclusion, Id, StartedAt, WorkflowName (majuscules).
    #>
    param(
        [Parameter(Mandatory)][string]$Repo,
        [Parameter(Mandatory)][int]$Number
    )

    $parts = "$Repo".Split('/')
    if ($parts.Count -lt 2) {
        return [pscustomobject]@{ Ok = $false; Checks = @(); ClosingIssues = @(); IsDraft = $false; Error = "repo illisible: '$Repo'" }
    }

    # La requete tient sur UNE ligne : un argument natif ne transporte pas de saut de
    # ligne fiable sous 5.1 comme sous 7.
    $query = ($script:MergeFactsQuery -replace "\r?\n", ' ')
    $savedEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $raw = @(& gh api graphql -F "query=$query" -F "owner=$($parts[0])" -F "name=$($parts[1])" -F "number=$Number" 2>$null)
    $exit = $LASTEXITCODE
    $ErrorActionPreference = $savedEap

    if ($exit -ne 0 -or $raw.Count -eq 0) {
        return [pscustomobject]@{ Ok = $false; Checks = @(); ClosingIssues = @(); IsDraft = $false; Error = "gh api graphql exit $exit" }
    }
    $payload = $null
    try { $payload = (($raw -join "`n") | ConvertFrom-Json) } catch { $payload = $null }
    $pr = $null
    if ($payload -and $payload.data -and $payload.data.repository) { $pr = $payload.data.repository.pullRequest }
    if (-not $pr) {
        return [pscustomobject]@{ Ok = $false; Checks = @(); ClosingIssues = @(); IsDraft = $false; Error = "reponse GraphQL illisible" }
    }

    # Une page coupee n'est pas une lecture complete : ce qui suit peut etre rouge.
    $cut = @($pr.statusCheckRollup.contexts.pageInfo, $pr.closingIssuesReferences.pageInfo | Where-Object { $_ -and $_.hasNextPage })
    if ($cut.Count -gt 0) {
        return [pscustomobject]@{ Ok = $false; Checks = @(); ClosingIssues = @(); IsDraft = $false; Error = "plus d'une page de checks ou d'issues fermees" }
    }

    $checks = @()
    $nodes = @()
    if ($pr.statusCheckRollup -and $pr.statusCheckRollup.contexts) { $nodes = @($pr.statusCheckRollup.contexts.nodes) }
    foreach ($node in $nodes) {
        if (-not $node) { continue }
        # Un statut legacy (commit status) : pas de workflow, pas de startedAt.
        if ($node.PSObject.Properties['context'] -and "$($node.context)") {
            $checks += [pscustomobject]@{
                Name = "$($node.context)"; Status = 'COMPLETED'; Conclusion = "$($node.state)".ToUpperInvariant()
                Id = $null; StartedAt = $null; WorkflowName = ''
            }
            continue
        }
        $name = if ($node.PSObject.Properties['name']) { "$($node.name)" } else { '' }
        $status = if ($node.PSObject.Properties['status']) { "$($node.status)" } else { '' }
        $conclusion = if ($node.PSObject.Properties['conclusion']) { "$($node.conclusion)" } else { '' }
        # Un champ manquant est un refus : un check sans nom ou sans statut n'est pas
        # un check vert, c'est un check illisible (#6071).
        if (-not $name -or -not $status) {
            return [pscustomobject]@{ Ok = $false; Checks = @(); ClosingIssues = @(); IsDraft = $false; Error = "check-run sans nom ou sans statut" }
        }
        if ($status -eq 'COMPLETED' -and -not $conclusion) {
            return [pscustomobject]@{ Ok = $false; Checks = @(); ClosingIssues = @(); IsDraft = $false; Error = "check-run '$name' termine sans conclusion" }
        }
        $workflow = ''
        if ($node.PSObject.Properties['checkSuite'] -and $node.checkSuite -and $node.checkSuite.workflowRun -and $node.checkSuite.workflowRun.workflow) {
            $workflow = "$($node.checkSuite.workflowRun.workflow.name)"
        }
        $id = $null
        if ($node.PSObject.Properties['databaseId'] -and $node.databaseId) { $id = [int64]$node.databaseId }
        $started = $null
        if ($node.PSObject.Properties['startedAt'] -and $node.startedAt) { $started = "$($node.startedAt)" }
        $checks += [pscustomobject]@{
            Name = $name; Status = $status.ToUpperInvariant(); Conclusion = $conclusion.ToUpperInvariant()
            Id = $id; StartedAt = $started; WorkflowName = $workflow
        }
    }

    $closing = @()
    if ($pr.closingIssuesReferences) {
        $closing = @($pr.closingIssuesReferences.nodes | Where-Object { $_ } | ForEach-Object { [int]$_.number })
    }
    $isDraft = $false
    if ($pr.PSObject.Properties['isDraft']) { $isDraft = [bool]$pr.isDraft }

    return [pscustomobject]@{ Ok = $true; Checks = $checks; ClosingIssues = $closing; IsDraft = $isDraft; Error = $null }
}

function Get-PrMergeMessage {
    <#
    .SYNOPSIS
        Le message de squash : le fichier -BodyFile s'il est donne, sinon le titre de
        la PR suivi de « (#N) » et les trailers du dernier commit (Lane:, Co-Authored-By:).
    .DESCRIPTION
        #6071 : le script jetait le message du commit (sujet « Merge PR #N », corps
        « Automated merge by coordinator after review approval. ») : le titre du
        changement et le trailer de lane disparaisaient de main. Sans -BodyFile, le
        corps est reconstruit depuis le dernier commit de la PR.
        gh prend --body-file, pas --body : le corps est donc ecrit dans un fichier.
    .OUTPUTS
        @{ Ok = bool; Subject = string; BodyPath = string; BodyText = string; Error }
    #>
    param(
        [Parameter(Mandatory)][string]$Repo,
        [Parameter(Mandatory)][string]$HeadSha,
        [Parameter(Mandatory)][string]$Title,
        [Parameter(Mandatory)][int]$Number,
        [string]$Subject,
        [string]$BodyFile
    )

    $finalSubject = if ($Subject -and $Subject.Trim()) { $Subject.Trim() } else { "$Title (#$Number)" }
    $fail = {
        param([string]$Reason)
        [pscustomobject]@{ Ok = $false; Subject = $finalSubject; BodyPath = ''; BodyText = ''; Error = $Reason }
    }

    $bodyText = ''
    $bodyPath = ''
    if ($BodyFile) {
        if (-not (Test-Path -LiteralPath $BodyFile -PathType Leaf)) {
            return & $fail "fichier de corps introuvable: '$BodyFile'"
        }
        try { $bodyText = [System.IO.File]::ReadAllText($BodyFile) } catch { $bodyText = '' }
        if (-not $bodyText.Trim()) {
            return & $fail "fichier de corps vide: '$BodyFile'"
        }
        $bodyPath = (Resolve-Path -LiteralPath $BodyFile).Path
    } else {
        $r = Invoke-GhApiJson -Url "repos/$Repo/commits/$HeadSha" -Jq '{message: .commit.message}'
        if (-not $r.Ok) {
            return & $fail "dernier commit illisible ($($r.Error))"
        }
        $message = ''
        try { $message = (@($r.Lines)[0] | ConvertFrom-Json).message } catch { $message = '' }
        if (-not $message) {
            return & $fail "message du dernier commit illisible"
        }
        $trailers = @($message -split "`r?`n" | Where-Object { $_ -match '^(Lane|Co-Authored-By):' })
        if ($trailers.Count -eq 0) {
            return & $fail "le dernier commit ne porte aucun trailer (Lane:, Co-Authored-By:)"
        }
        $bodyText = ($trailers -join "`n")
        $bodyPath = [System.IO.Path]::GetTempFileName()
        [System.IO.File]::WriteAllText($bodyPath, $bodyText, (New-Object System.Text.UTF8Encoding($false)))
    }

    return [pscustomobject]@{ Ok = $true; Subject = $finalSubject; BodyPath = $bodyPath; BodyText = $bodyText; Error = $null }
}

function Get-PrReviewDecision {
    <#
    .SYNOPSIS
        Le champ reviewDecision de la PR, relu apres l'approbation.
    .DESCRIPTION
        #6071 : le champ de GitHub (GraphQL) fait foi — c'est lui qui bloque la
        fusion quand la branche exige une revue. Une reponse illisible n'est PAS une
        approbation : aucun repli sur les revues REST, qui montrent une approbation
        posee sur un commit plus ancien.
        Le champ suit l'approbation avec un peu de retard : trois lectures au plus,
        a trois secondes, tant qu'il n'est pas tranche.
    .OUTPUTS
        @{ Ok = bool; Decision = string }
    #>
    param(
        [Parameter(Mandatory)][string]$Repo,
        [Parameter(Mandatory)][int]$Number
    )

    $read = [pscustomobject]@{ Ok = $false; Decision = $null }
    foreach ($try in 1..3) {
        if ($try -gt 1) { Start-Sleep -Seconds 3 }
        $savedEap = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        $raw = @(& gh pr view $Number --repo $Repo --json reviewDecision --jq .reviewDecision 2>$null)
        $exit = $LASTEXITCODE
        $ErrorActionPreference = $savedEap
        $value = if ($exit -eq 0 -and $raw.Count -gt 0) { "$($raw[-1])".Trim() } else { '' }
        $read = if ($value -and $value -ne 'null') { [pscustomobject]@{ Ok = $true; Decision = $value } }
                else { [pscustomobject]@{ Ok = $false; Decision = $null } }
        if ($read.Decision -in @('APPROVED', 'CHANGES_REQUESTED')) { break }
    }
    return $read
}

function Send-DashboardReport {
    # Le rapport de fusion part sur le dashboard workspace (canal principal). Le
    # workspace est nomme EXPLICITEMENT (#5870) : sans lui, l'ecriture part sur le
    # defaut du serveur MCP, qui peut etre le dossier du paquet serveur.
    param([Parameter(Mandatory)][string]$Content)
    $workspaceName = Split-Path -Leaf (Resolve-Path "$PSScriptRoot\..\..").Path
    $reportArgsObj = [ordered]@{ action = 'append'; type = 'workspace'; workspace = $workspaceName; tags = @('DONE', 'pr-merge'); content = $Content }
    $reportArgs = $reportArgsObj | ConvertTo-Json -Compress -Depth 3
    try {
        mcp-call-tool tool=roosync_dashboard arguments=$reportArgs
    } catch {
        Write-Host "⚠ Could not report to dashboard (MCP unavailable)" -ForegroundColor Yellow
    }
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

# #6071 : la tete epinglee doit etre celle de la PR. Refus avant toute ecriture :
# le chemin non interactif rend 3 (tete bougee), l'interactif rend 1.
if ($HeadSha -and "$($pr.HeadSha)".ToLowerInvariant() -ne $HeadSha.ToLowerInvariant()) {
    Write-Host "✗ HEAD: la tete de la PR est '$($pr.HeadSha)', pas la tete epinglee '$HeadSha' — refus (#6071), rien n'a ete ecrit." -ForegroundColor Red
    if ($ReviewFile) { exit 3 } else { exit 1 }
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

# === #6071 : chemin NON INTERACTIF (fusion sans clavier) ===
# Son ordre de controles est celui de la reference du coordinateur (commentaire 1 de
# #6071) : les fichiers d'abord, puis la tete, les checks, le label, l'issue fermee,
# les chemins plafonnes — et SEULEMENT ensuite l'approbation et la fusion. Chaque
# refus porte son propre code de sortie et n'ecrit rien.
if ($ReviewFile) {
    Write-Host "`n[Non-interactif] #6071 — fusion sans clavier (revue : $ReviewFile)" -ForegroundColor Cyan

    # --- 1. usage / fichiers (code 2) ---
    if (-not (Test-Path -LiteralPath $ReviewFile -PathType Leaf)) {
        Write-Host "✗ USAGE: fichier de revue introuvable: '$ReviewFile' — rien n'a ete ecrit." -ForegroundColor Red
        exit 2
    }
    $reviewText = ''
    try { $reviewText = [System.IO.File]::ReadAllText($ReviewFile) } catch { $reviewText = '' }
    if (-not $reviewText.Trim()) {
        Write-Host "✗ USAGE: fichier de revue vide: '$ReviewFile' — rien n'a ete ecrit." -ForegroundColor Red
        exit 2
    }
    if ($HeadSha -and $HeadSha -notmatch '^[0-9a-fA-F]{40}$') {
        Write-Host "✗ USAGE: -HeadSha doit etre le SHA 40 caracteres de la tete revue — rien n'a ete ecrit." -ForegroundColor Red
        exit 2
    }
    if ($Subject -and -not $Subject.Trim()) {
        Write-Host "✗ USAGE: -Subject vide — rien n'a ete ecrit." -ForegroundColor Red
        exit 2
    }
    if ($BodyFile -and -not (Test-Path -LiteralPath $BodyFile -PathType Leaf)) {
        Write-Host "✗ USAGE: fichier de corps introuvable: '$BodyFile' — rien n'a ete ecrit." -ForegroundColor Red
        exit 2
    }
    $ghAsPath = Join-Path $PSScriptRoot 'gh-as.ps1'
    if (-not (Test-Path -LiteralPath $ghAsPath -PathType Leaf)) {
        Write-Host "✗ USAGE: enveloppe d'identite introuvable: '$ghAsPath' — rien n'a ete ecrit." -ForegroundColor Red
        exit 2
    }

    # --- 2. faits de fusion (un appel GraphQL) : brouillon, checks, issues fermees ---
    $facts = Get-PrMergeFacts -Repo $Repo -Number $PrNumber
    if (-not $facts.Ok) {
        Write-Host "✗ CHECKS: les faits de fusion sont illisibles ($($facts.Error)) — refus (#6071 : un controle illisible est un refus), rien n'a ete ecrit." -ForegroundColor Red
        exit 4
    }
    if ($facts.IsDraft) {
        Write-Host "✗ USAGE: la PR est un brouillon — rien n'a ete ecrit." -ForegroundColor Red
        exit 2
    }
    if (@($facts.Checks).Count -eq 0) {
        Write-Host "✗ CHECKS: aucun check-run lu — une liste vide n'est pas une CI verte (#6071), rien n'a ete ecrit." -ForegroundColor Red
        exit 4
    }

    # --- 3. tete epinglee (code 3 ; le refus lui-meme est plus haut, dans le prologue) ---
    $expectedHead = if ($HeadSha) { $HeadSha.ToLowerInvariant() } else { "$($pr.HeadSha)".ToLowerInvariant() }
    Write-Host "  tete epinglee : $expectedHead" -ForegroundColor Gray

    # --- 4. checks (code 4) ---
    $niProfile = Get-CiCheckProfile -Repo $Repo
    if (-not $niProfile.Ok) {
        Write-Host "✗ CHECKS: aucun profil CI declare pour $Repo — refus (fail-closed), rien n'a ete ecrit." -ForegroundColor Red
        exit 4
    }
    # TOUS les checks de la tete comptent, sur leur dernier run. Le profil et la liste
    # des gates ne disent que ce qui doit etre PRESENT : un check rouge qu'ils ne
    # nomment pas (roo-state-manager-windows du sous-depot, sync) est rouge aussi.
    $niLatest = @(Select-LatestCheckRun -Checks $facts.Checks)
    $niChecks = @($niLatest | Where-Object { "$($_.Name)" -match $niProfile.Pattern })
    $niMissing = Get-CiMissingRequiredChecks -Profile $niProfile -Checks $niChecks
    if ($niMissing.Count -gt 0) {
        Write-Host "✗ CHECKS: rollup CI incomplet — check(s) requis absent(s) :" -ForegroundColor Red
        $niMissing | ForEach-Object { Write-Host "  - $_" -ForegroundColor Gray }
        Write-Host "  rien n'a ete ecrit." -ForegroundColor Red
        exit 4
    }
    $niGate = Get-CiRollupGate -Checks $niLatest
    if (@($niGate.Pending).Count -gt 0 -or @($niGate.Failed).Count -gt 0) {
        Write-Host "✗ CHECKS: CI en attente ou en echec — rien n'a ete ecrit." -ForegroundColor Red
        $niGate.Pending | ForEach-Object { Write-Host "  - $($_.Name): $($_.Status)" -ForegroundColor Yellow }
        $niGate.Failed | ForEach-Object { Write-Host "  - $($_.Name): $($_.Conclusion)" -ForegroundColor Red }
        exit 4
    }
    $niVerdict = Get-MergeGateVerdict -Repo $Repo -Checks $facts.Checks
    if ($niVerdict.Missing.Count -gt 0 -or $niVerdict.Failed.Count -gt 0 -or $niVerdict.Pending.Count -gt 0) {
        Write-Host "✗ CHECKS: gate(s) requise(s) non verifiee(s) sur la tete — rien n'a ete ecrit." -ForegroundColor Red
        $niVerdict.Missing | ForEach-Object { Write-Host "  - absent  : $_" -ForegroundColor Gray }
        $niVerdict.Failed | ForEach-Object { Write-Host "  - rouge   : $_" -ForegroundColor Red }
        $niVerdict.Pending | ForEach-Object { Write-Host "  - attente : $_" -ForegroundColor Yellow }
        exit 4
    }
    Write-Host "  checks : $($niLatest.Count) lus, tous verts, gates verifiees" -ForegroundColor Green

    # --- 5. label restreint (code 7) ---
    $restricted = @($pr.Labels | Where-Object { "$_" -in @('critical', 'security', 'harness-change') })
    if ($restricted.Count -gt 0) {
        if (-not $AllowRestrictedLabel) {
            Write-Host "✗ LABEL: label(s) restreint(s) : $($restricted -join ', ') — refus (#6071), rien n'a ete ecrit. (-AllowRestrictedLabel pour passer outre)" -ForegroundColor Red
            exit 7
        }
        Write-Host "  label(s) restreint(s) tolere(s) : $($restricted -join ', ')" -ForegroundColor Yellow
    }

    # --- 6. issue fermee (code 8) ---
    if (@($facts.ClosingIssues).Count -gt 0) {
        if (-not $AllowClosesIssue) {
            Write-Host "✗ CLOSES: la PR ferme l'issue(s) $($facts.ClosingIssues -join ', ') — refus (#6071), rien n'a ete ecrit. (-AllowClosesIssue pour passer outre)" -ForegroundColor Red
            exit 8
        }
        Write-Host "  issue(s) fermee(s) toleree(s) : $($facts.ClosingIssues -join ', ')" -ForegroundColor Yellow
    }

    # --- 7. chemins sous plafond (code 10) ---
    $capped = @($pr.Files | Where-Object { "$($_.path)" -match '^\.claude/(rules|configs|commands)/|^CLAUDE\.md$' } | ForEach-Object { "$($_.path)" })
    if ($capped.Count -gt 0) {
        if (-not $AllowCappedPath) {
            Write-Host "✗ CAP: chemin(s) sous plafond : $($capped -join ', ') — refus (#6071), rien n'a ete ecrit. (-AllowCappedPath pour passer outre)" -ForegroundColor Red
            exit 10
        }
        Write-Host "  chemin(s) sous plafond tolere(s) : $($capped -join ', ')" -ForegroundColor Yellow
    }

    # --- 8. message de squash (code 2) ---
    $niMessage = Get-PrMergeMessage -Repo $Repo -HeadSha $expectedHead -Title "$($pr.title)" -Number $PrNumber -Subject $Subject -BodyFile $BodyFile
    if (-not $niMessage.Ok) {
        Write-Host "✗ USAGE: message de squash illisible ($($niMessage.Error)) — rien n'a ete ecrit." -ForegroundColor Red
        exit 2
    }
    # Le trailer de lane doit etre dans les trois dernieres lignes du corps : sans lui,
    # la trace de la lane disparait de main.
    $niLast = @($niMessage.BodyText -split "`r?`n" | Where-Object { "$_".Trim() -ne '' } | Select-Object -Last 3)
    if (-not (@($niLast | Where-Object { "$_" -match '^Lane: ' }))) {
        Write-Host "✗ USAGE: pas de trailer 'Lane: ' dans les trois dernieres lignes du corps — rien n'a ete ecrit." -ForegroundColor Red
        exit 2
    }

    # --- 9. autorite de fusion de la machine (tier-gate) ---
    $niTier = Get-MachineTier
    $niTrivial = Test-IsTrivialPR -PrData (@{title=$pr.title; additions=$pr.additions; deletions=$pr.deletions; files=$pr.files; number=$PrNumber})
    if ($niTier -eq 'glm' -and -not $niTrivial) {
        Write-Host "✗ TIER-GATE: machine $env:COMPUTERNAME (GLM-class) ne peut pas fusionner cette PR non triviale — rien n'a ete ecrit." -ForegroundColor Red
        Write-Host "  Cette PR doit etre fusionnee par une machine Opus-class (ai-01/jsboige)." -ForegroundColor Red
        exit 1
    }

    # --- 10. approbation (code 5) ---
    $niAuthor = "$($pr.author.login)"
    $niApprover = if ($Approver) { $Approver } elseif ($niAuthor -ieq 'myia-ai-01') { 'jsboige' } else { 'myia-ai-01' }
    $niMerger = if ($MergeIdentity) { $MergeIdentity } elseif ($niAuthor -ieq 'myia-ai-01') { 'jsboige' } else { 'myia-ai-01' }

    if ($DryRun) {
        Write-Host "[DRY RUN] Would approve PR #$PrNumber as '$niApprover' (review file : $ReviewFile)" -ForegroundColor Yellow
        Write-Host "[DRY RUN] Would re-read reviewDecision (must be APPROVED)" -ForegroundColor Yellow
    } else {
        $niReviewOut = @(& $ghAsPath -Account $niApprover pr review $PrNumber --repo $Repo --approve --body-file $ReviewFile 2>&1 | ForEach-Object { "$_" })
        $niReviewExit = $LASTEXITCODE
        if ($niReviewExit -ne 0) {
            Write-Host "✗ APPROVAL: l'approbation n'a pas ete postee (exit $niReviewExit) — rien n'a ete fusionne." -ForegroundColor Red
            $niReviewOut | ForEach-Object { Write-Host "  | $_" -ForegroundColor Red }
            exit 5
        }
        $niDecision = Get-PrReviewDecision -Repo $Repo -Number $PrNumber
        if (-not $niDecision.Ok -or "$($niDecision.Decision)" -ne 'APPROVED') {
            Write-Host "✗ APPROVAL: reviewDecision relu = '$($niDecision.Decision)' (lisible : $($niDecision.Ok)) — refus (#6071), rien n'a ete fusionne." -ForegroundColor Red
            exit 5
        }
        Write-Host "  approbation relue : APPROVED (par '$niApprover')" -ForegroundColor Green
    }

    # --- 11. fusion (code 9) ---
    # La tete est relue au dernier moment : une revue peut avoir duree, un commit
    # peut etre pousse entre-temps. --match-head-commit fait refusing meme un
    # deplacement de tete entre cette relecture et la fusion.
    Assert-NothingStackedAbove -HeadRef "$($pr.HeadRefName)"
    $niHeadRead = Invoke-GhApiJson -Url "repos/$Repo/pulls/$PrNumber" -Jq '{head_sha: .head.sha}'
    $niHeadNow = ''
    if ($niHeadRead.Ok) {
        try { $niHeadNow = "$((@($niHeadRead.Lines)[0] | ConvertFrom-Json).head_sha)" } catch { $niHeadNow = '' }
    }
    if (-not $niHeadNow) {
        Write-Host "✗ HEAD: la tete de la PR n'a pas pu etre relue — refus (#6071), rien n'a ete fusionne." -ForegroundColor Red
        exit 3
    }
    if ($niHeadNow.ToLowerInvariant() -ne $expectedHead) {
        Write-Host "✗ HEAD: la tete est '$niHeadNow', pas la tete revue '$expectedHead' — refus (#6071), rien n'a ete fusionne." -ForegroundColor Red
        exit 3
    }

    $niMergeArgs = @('pr', 'merge', "$PrNumber", '--repo', $Repo, '--squash', '--delete-branch',
        '--match-head-commit', $expectedHead, '--subject', $niMessage.Subject, '--body-file', $niMessage.BodyPath)

    if ($DryRun) {
        Write-Host "[DRY RUN] Would merge PR #$PrNumber as '$niMerger' : gh pr merge --squash --delete-branch --match-head-commit $expectedHead --subject '$($niMessage.Subject)' --body-file <corps>" -ForegroundColor Yellow
        Write-Host "`n=== VERDICT (dry-run, non interactif) ===" -ForegroundColor Yellow
        Write-Host "  mesure : state=$($pr.state) tier=$niTier trivial=$niTrivial head=$expectedHead checks=$(@($facts.Checks).Count) labels=$(@($pr.Labels).Count) closing=$(@($facts.ClosingIssues).Count) capped=$($capped.Count)" -ForegroundColor Gray
        Write-Host "  non effectue : approbation, fusion" -ForegroundColor Gray
        Write-Host "  aucune ecriture (ni PR, ni depot)" -ForegroundColor Yellow
        Write-Host "`n=== Review Complete (dry-run) ===" -ForegroundColor Green
        exit 0
    }

    $savedEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $niMergeOut = @(& $ghAsPath -Account $niMerger @niMergeArgs 2>&1 | ForEach-Object { "$_" })
    $niMergeExit = $LASTEXITCODE
    $ErrorActionPreference = $savedEap
    if ($niMergeExit -ne 0) {
        Write-Host "✗ MERGE: gh pr merge a rendu $niMergeExit — refus (#6071), la fusion n'est pas annoncee." -ForegroundColor Red
        $niMergeOut | ForEach-Object { Write-Host "  | $_" -ForegroundColor Red }
        exit 9
    }
    # L'etat est RELU : un exit 0 ne prouve pas la fusion (#5299).
    $niAfter = Invoke-GhApiJson -Url "repos/$Repo/pulls/$PrNumber" -Jq '{state: .state, merged: .merged}'
    $niAfterJson = if ($niAfter.Ok) { @($niAfter.Lines) -join "`n" } else { '' }
    $niAfterPr = $null
    if ($niAfterJson.Trim()) { try { $niAfterPr = $niAfterJson | ConvertFrom-Json } catch { $niAfterPr = $null } }
    if (-not ($niAfterPr -and $niAfterPr.merged)) {
        Write-Host "✗ MERGE: l'etat relu n'est pas MERGED — la fusion n'est pas annoncee." -ForegroundColor Red
        exit 9
    }
    Write-Host "✓ PR #$PrNumber fusionnee (gh exit 0, etat relu MERGED, tete $expectedHead)" -ForegroundColor Green
    $niMergeOut | ForEach-Object { Write-Host "  | $_" -ForegroundColor Gray }

    $niReport = @"
### PR #$PrNumber Merged (non-interactif, #6071)

**Title:** $($pr.title)
**Author:** $($pr.author.login)
**Changes:** +$($pr.additions) -$($pr.deletions)
**Head:** $expectedHead (epingle)
**Approver:** $niApprover (reviewDecision relu APPROVED)
**Merge identity:** $niMerger
**Verified:** gh pr merge exit 0, etat relu MERGED

**Machine:** $env:COMPUTERNAME ($niTier-tier)
**Date:** $(Get-Date -Format "yyyy-MM-dd HH:mm:ss")
"@
    Send-DashboardReport -Content $niReport

    Write-Host "`n=== Review Complete ===" -ForegroundColor Green
    exit 0
}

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
    # #6071 : la tete est relue JUSTE AVANT la fusion — un commit pousse pendant la
    # checklist ne doit pas etre fusionne sans avoir ete relu. La tete epinglee est
    # passee a gh (--match-head-commit) : un deplacement entre cette relecture et la
    # fusion est refuse par GitHub lui-meme.
    $expectedHead = if ($HeadSha) { $HeadSha.ToLowerInvariant() } else { "$($pr.HeadSha)".ToLowerInvariant() }
    $mergeHeadRead = Invoke-GhApiJson -Url "repos/$Repo/pulls/$PrNumber" -Jq '{head_sha: .head.sha}'
    $mergeHeadNow = ''
    if ($mergeHeadRead.Ok) {
        try { $mergeHeadNow = "$((@($mergeHeadRead.Lines)[0] | ConvertFrom-Json).head_sha)" } catch { $mergeHeadNow = '' }
    }
    if (-not $mergeHeadNow) {
        Write-Host "✗ HEAD: la tete de la PR n'a pas pu etre relue — rien n'a ete ecrit." -ForegroundColor Red
        exit 1
    }
    if ($mergeHeadNow.ToLowerInvariant() -ne $expectedHead) {
        Write-Host "✗ HEAD: la tete est '$mergeHeadNow', pas la tete lue au debut du run '$expectedHead' — refus (#6071), rien n'a ete ecrit." -ForegroundColor Red
        Write-Host "  Relire la PR et repasser la revue." -ForegroundColor Yellow
        exit 1
    }

    # #6071 : le message du squash porte le titre du changement et les trailers du
    # dernier commit ; sans -Subject/-BodyFile il est reconstruit. Si la
    # reconstruction echoue, le message d'aujourd'hui est conserve (rien n'est casse).
    $mergeMessage = Get-PrMergeMessage -Repo $Repo -HeadSha "$($pr.HeadSha)" -Title "$($pr.title)" -Number $PrNumber -Subject $Subject -BodyFile $BodyFile
    $mergeSubject = "Merge PR #$PrNumber"
    if ($mergeMessage.Ok) {
        $mergeSubject = $mergeMessage.Subject
        $mergeBodyPath = $mergeMessage.BodyPath
    } else {
        Write-Host "  (message de squash par defaut indisponible : $($mergeMessage.Error) — message d'aujourd'hui conserve)" -ForegroundColor Yellow
        $mergeBodyPath = [System.IO.Path]::GetTempFileName()
        [System.IO.File]::WriteAllText($mergeBodyPath, "Automated merge by coordinator after review approval.", (New-Object System.Text.UTF8Encoding($false)))
    }

    $savedEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $mergeOutput = @(gh pr merge $PrNumber --repo $Repo --squash --delete-branch --match-head-commit $expectedHead --subject $mergeSubject --body-file $mergeBodyPath 2>&1 | ForEach-Object { "$_" })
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
    # #5870 : le workspace est nomme EXPLICITEMENT (Send-DashboardReport) — sans lui,
    # l'ecriture part sur le defaut du serveur MCP, qui peut etre le dossier du paquet
    # serveur (`roo-state-manager`), cle qui n'est le dashboard d'aucun workspace.
    Send-DashboardReport -Content $dashboardMessage
} else {
    Write-Host "[DRY RUN] Would merge PR now" -ForegroundColor Yellow
}

Write-Host "`n=== Review Complete ===" -ForegroundColor Green
# #5299 : 0 explicite, comme le dry-run. Appele dans un meme processus (`& $guard`), le
# chemin reussi laissait $LASTEXITCODE au code de la derniere commande native : mesure
# 11/12, enfant 5.1 - 1 apres une fusion confirmee dont la lecture de branche echoue.
# Sous -File, la fin normale rendait deja 0 (5.1 et 7.7).
exit 0
