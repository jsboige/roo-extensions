# gh-pull-requests.ps1 — lecture des pull requests en REST seul (#4150 lots 2-3)
#
# Doctrine #4604 : `gh pr list` / `gh pr view` / `gh issue view` passent par GraphQL ;
# le budget GraphQL de la flotte est fragmenté entre les sièges et tombe en 403 sous
# charge, alors que `gh api repos/...` consomme le budget REST (5 000 req/h, jamais
# entamé par les cycles). Lot 2 : quatre consommateurs (worktree-cleanup,
# cleanup-orphan-branches ×2, triage-merged-branches) ne lisent qu'une chose :
# « cette branche a-t-elle une PR, et est-elle mergée ? ».
#
# Lot 3 : le détail complet d'une PR (review-bot, pr-review-and-merge). Les champs
# `reviewDecision` et `statusCheckRollup` n'existent pas en REST v3 et sont composés :
#   - reviewDecision  ← GET /pulls/{n}/reviews, dernière revue significative en ordre
#     chronologique (approximation documentée : GraphQL tient aussi compte des
#     dismissals ciblés et du périmètre de branche protégée ; les consommateurs ne
#     comparent qu'à "APPROVED") ;
#   - statusCheckRollup ← GET /commits/{head_sha}/check-runs, avec normalisation de
#     casse (REST rend `completed`/`success` minuscules, gh rend COMPLETED/SUCCESS —
#     forme mesurée sur #4620 ; les consommateurs comparent en MAJUSCULES).
#   Les statuts de commit legacy (GET /commits/{sha}/status) ne sont PAS composés :
#   les deux dépôts de la flotte n'exposent que des check-runs GitHub Actions.
#   `mergeable` peut être null en REST comme en GraphQL (calcul en cours) : pass-through.
#
# Contrat de sortie inchangé : les appelants comparaient `state` à "MERGED" / "OPEN"
# (forme GraphQL, MAJUSCULES). REST rend `state = open|closed` et `merged_at`, d'où la
# normalisation : MERGED (closed + merged_at), CLOSED (closed sans merge), OPEN.
#
# Échec ≠ absence : un appel gh en erreur rend `Ok = $false` — l'appelant garde sa
# branche (fail-safe). Un tableau vide rend `Ok = $true` avec `Items = @()` (aucune PR).
#
# Usage :
#   . "$PSScriptRoot\..\common\gh-pull-requests.ps1"
#   $s = Get-PullRequestSummary -Repo jsboige/roo-extensions -Head wt/foo -MaxCount 1
#   if (-not $s.Ok) { <fail-safe> } else { $s.Items[0].State }

function ConvertFrom-RestPullRequest {
    param([Parameter(Mandatory)]$Raw)

    # Normalise les champs optionnels AVANT toute lecture : un jq partiel
    # (détail 5 champs de Resolve-PullRequest, listing sans -IncludeBody)
    # combiné à `Set-StrictMode -Version Latest` — audit-worktrees-fleet.ps1
    # hérite celui de worktree-classify.ps1 — fait LEVER une lecture de
    # propriété absente ; le catch de Get-PullRequestIndex avalait alors
    # l'erreur et rendait un index vide (mesuré au dry-run lot 7b : 0 branche
    # alors que le même listing marchait hors contexte strict).
    $fields = [ordered]@{}
    foreach ($n in 'number', 'state', 'merged_at', 'head_ref', 'head_sha',
                     'title', 'login', 'labels', 'url', 'created_at', 'body') {
        $fields[$n] = if ($Raw.PSObject.Properties[$n]) { $Raw.$n } else { $null }
    }
    $Raw = [pscustomobject]$fields

    $state = "$($Raw.state)".ToLowerInvariant()
    if ($state -eq 'open') { $state = 'OPEN' }
    elseif ($state -eq 'closed') { $state = if ($Raw.merged_at) { 'MERGED' } else { 'CLOSED' } }
    else { $state = $state.ToUpperInvariant() }

    [pscustomobject]@{
        Number      = $Raw.number
        HeadRefName = $Raw.head_ref
        State       = $state
        MergedAt    = $Raw.merged_at
        # Lot 3 : consommateurs du listing (review-bot) — filtre auteur côté client
        # (remplace `--search author:X`) et labels restreints.
        Title       = $Raw.title
        AuthorLogin = $Raw.login
        Labels      = @($Raw.labels | Where-Object { $_ })
        # Lot 8 (#4150) : url + createdAt pour le worker (PR-exists par branche,
        # réconciliation d'artefacts). CreatedAt en chaîne ISO seconde-précision —
        # même contrat string que ConvertTo-IsoString (gh-issues.ps1, review #4641
        # point b) : pwsh 7.4+ coerce les timestamps au ConvertFrom-Json, 5.1 les
        # laisse en chaîne ; les deux hôtes rendent la même forme.
        Url         = $Raw.url
        # Body : mappé même absent du jq (sans -IncludeBody la propriété vaut $null —
        # les listings standards ne paient pas des bodies multi-KB, seuls les
        # consommateurs de réconciliation d'artefacts l'optent).
        Body        = $Raw.body
        CreatedAt   = if ($Raw.created_at -is [datetime]) {
            $Raw.created_at.ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ', [Globalization.CultureInfo]::InvariantCulture)
        } else { "$($Raw.created_at)" }
        # Lot 7b (#4150) : head.sha pour audit-worktrees-fleet (headRefOid — le
        # worktree HEAD doit être comparé à la SHA de tête de PR). Toujours
        # rendu (léger) — un Get-PullRequestReviewState par PR serait un appel
        # de plus pour la même donnée.
        HeadSha     = "$($Raw.head_sha)"
    }
}

function Get-PullRequestSummary {
    <#
    .SYNOPSIS
        Liste des PR d'un dépôt, lues en REST (0 point GraphQL).
    .PARAMETER Repo
        slug owner/repo.
    .PARAMETER Head
        Filtre sur la branche source (nom de branche nu ; le owner est repris de Repo).
        REST exige `owner:branch` — c'est assemblé ici.
    .PARAMETER State
        open | closed | all (défaut all).
    .PARAMETER MaxCount
        Nombre maximum de PR à ramener (0 = tout, pagination complète).
        Utilisé quand l'appelant avait un `--limit N` : les mêmes PR les plus
        récentes (tri created desc) sont ramenées, à la page près.
    .PARAMETER CreatedSince
        Lot 8 : cutoff created (> = inclusif). Le tri étant created desc, la
        pagination STOPPE dès qu'une PR plus vieille apparaît — parité
        `--search created:>=X` (réconciliation d'artefacts du worker), sans le
        `--limit 1000` arbitraire de l'ancienne jambe.
    .PARAMETER IncludeBody
        Lot 8 : ajoute le body aux items. Opt-in — seul consommateur : la
        réconciliation d'artefacts (match `#N in:title,body`) ; les listings
        standards ne paient pas des bodies multi-KB par ligne.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Repo,
        [string]$Head,
        [ValidateSet('open', 'closed', 'all')][string]$State = 'all',
        [int]$MaxCount = 0,
        [datetime]$CreatedSince,
        [switch]$IncludeBody
    )

    $perPage = 100
    $url = "repos/$Repo/pulls?state=$State&per_page=$perPage&sort=created&direction=desc"
    if ($Head) {
        $owner = ($Repo -split '/')[0]
        $url += "&head=$($owner):$Head"
    }

    # Une ligne JSON compacte par PR : même forme pour toutes les pages, sans --slurp.
    # title/login/labels (lot 3) : filter auteur côté client + labels restreints de
    # review-bot, qui listait via `gh pr list --json number,title,labels,author`.
    # url/created_at (lot 8) : worker — toujours rendus (légers).
    # head_sha (lot 7b) : audit-worktrees-fleet (headRefOid) — idem.
    $jq = ('.[] | {number: .number, state: .state, merged_at: .merged_at, head_ref: .head.ref, head_sha: .head.sha, ' +
        'title: .title, login: .user.login, labels: [.labels[].name], url: .html_url, created_at: .created_at')
    if ($IncludeBody) { $jq += ', body: .body' }
    $jq += '}'

    $items = @()
    $page = 1
    $maxPages = if ($MaxCount -gt 0) { [Math]::Ceiling($MaxCount / $perPage) } else { 200 }
    while ($page -le $maxPages) {
        # Guillemets conditionnés à l'hôte : PowerShell 5.1 les consomme au
        # re-parse Windows ; pwsh POSIX transmet au contraire des guillemets
        # incorporés LITTÉRAUX à gh (404 mesuré sur deux hôtes, review #4645).
        $quotedUrl = if ($PSVersionTable.PSEdition -eq 'Desktop') { '"' + $url + '&page=' + $page + '"' } else { $url + '&page=' + $page }
        try {
            # #3731 : sous EAP=Stop (powershell.exe 5.1), le stderr d'un natif redirigé
            # devient NativeCommandError TERMINANT avant tout check de $LASTEXITCODE.
            # Ce helper tourne en production 5.1 (worktree-cleanup, sched cleanup) :
            # sans ce catch, un gh qui écrit sur stderr (quota, timeout réseau) tue le
            # run AVANT le fail-safe Ok=$false — la panne silencieuse que la PR élimine.
            $out = & gh api $quotedUrl --jq $jq 2>$null
        } catch {
            return [pscustomobject]@{ Ok = $false; Items = @(); Error = "gh api threw: $($_.Exception.Message)" }
        }
        $code = $LASTEXITCODE
        if ($code -ne 0) {
            return [pscustomobject]@{ Ok = $false; Items = @(); Error = "gh api exit $code" }
        }
        $pageItems = @($out | Where-Object { $_ -and $_.ToString().Trim() } | ForEach-Object { $_ | ConvertFrom-Json })
        $reachedCutoff = $false
        foreach ($raw in $pageItems) {
            # Lot 8 : cutoff created. Tri created desc garanti — dès qu'une PR est
            # plus vieille que $CreatedSince, toutes les suivantes le sont aussi :
            # on retient celles de la page qui passent, puis on STOPPE.
            if ($null -ne $CreatedSince) {
                $created = if ($raw.created_at -is [datetime]) { $raw.created_at } else {
                    [datetime]::Parse("$($raw.created_at)", [Globalization.CultureInfo]::InvariantCulture, [System.Globalization.DateTimeStyles]::RoundtripKind)
                }
                if ($created.ToUniversalTime() -lt $CreatedSince.ToUniversalTime()) { $reachedCutoff = $true; continue }
            }
            $items += ConvertFrom-RestPullRequest -Raw $raw
        }
        if ($reachedCutoff) { break }
        if ($MaxCount -gt 0 -and $items.Count -ge $MaxCount) { break }
        if ($pageItems.Count -lt $perPage) { break }
        $page++
    }

    if ($Head) {
        # Le gh CLI peut manger le filtre `head=` par substitution interne de placeholder
        # quand le nom de branche contient le token « branch » (mesuré review #4616 :
        # head=jsboige:branch-foo rend des rows NON filtrés). On ne fait pas confiance à
        # la query string seule : la réponse est re-filtrée sur ce qu'on a demandé.
        $items = @($items | Where-Object { "$($_.HeadRefName)" -eq $Head })
    }

    if ($MaxCount -gt 0 -and $items.Count -gt $MaxCount) { $items = $items[0..($MaxCount - 1)] }
    return [pscustomobject]@{ Ok = $true; Items = @($items); Error = $null }
}

function Get-PullRequestReviewState {
    <#
    .SYNOPSIS
        Reviewers demandés + SHA de tête d'une PR en UN appel REST (lot 8, #4150).
    .DESCRIPTION
        Remplace les deux jambes `gh pr view --json reviewRequests` et
        `gh pr view --json headRefOid` du worker (Request-StaleReview) : les deux
        champs vivent dans la même réponse GET /pulls/{n}. REST :
        requested_reviewers[].login (équivalent gh reviewRequests — un reviewer
        qui soumet une review est retiré des requested dans les deux API) et
        head.sha (= headRefOid).
    .OUTPUTS
        @{ Ok = bool; ReviewerLogins = string[]; HeadSha = string; Error }
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Repo,
        [Parameter(Mandatory)][int]$Number
    )

    $r = Invoke-GhApiJson -Url "repos/$Repo/pulls/$Number" -Jq '{reviewers: [.requested_reviewers[].login], head_sha: .head.sha}'
    if (-not $r.Ok) {
        return [pscustomobject]@{ Ok = $false; ReviewerLogins = @(); HeadSha = $null; Error = $r.Error }
    }
    $raw = @($r.Lines)[0] | ConvertFrom-Json
    return [pscustomobject]@{
        Ok             = $true
        ReviewerLogins = @($raw.reviewers | Where-Object { $_ })
        HeadSha        = "$($raw.head_sha)"
        Error          = $null
    }
}

function Get-MergedPullRequestHeads {
    <#
    .SYNOPSIS
        Hashtable headRefName -> numéro de PR, pour toutes les PR mergées du dépôt.
    .DESCRIPTION
        Remplace `gh pr list --state merged --limit 5000 --json headRefName,number`
        (triage-merged-branches) : REST `state=closed` puis filtre merged_at, comme le
        faisait la jambe GraphQL. `--limit 5000` disparaît : la pagination va au bout.

        `Map` ne porte que le numéro de la PR la plus récente. `Heads` porte, pour chaque
        nom, TOUTES les têtes mergées avec leur commit : un nom de branche se réutilise,
        et une branche peut avancer après la fusion. Le nom seul ne prouve donc pas que
        le contenu d'une branche est livré (#5400).
    #>
    [CmdletBinding()]
    param([Parameter(Mandatory)][string]$Repo)

    $summary = Get-PullRequestSummary -Repo $Repo -State closed
    if (-not $summary.Ok) { return [pscustomobject]@{ Ok = $false; Map = @{}; Heads = @{}; Error = $summary.Error } }

    $map = @{}
    $heads = @{}
    foreach ($pr in $summary.Items) {
        if ($pr.State -ne 'MERGED' -or -not $pr.HeadRefName) { continue }
        if (-not $map.ContainsKey($pr.HeadRefName)) {
            $map[$pr.HeadRefName] = $pr.Number
            $heads[$pr.HeadRefName] = [System.Collections.Generic.List[object]]::new()
        }
        $heads[$pr.HeadRefName].Add([pscustomobject]@{ Number = $pr.Number; HeadSha = $pr.HeadSha })
    }
    return [pscustomobject]@{ Ok = $true; Map = $map; Heads = $heads; Error = $null }
}

function Get-PullRequestsBasedOn {
    <#
    .SYNOPSIS
        PR ouvertes dont la base est une branche donnée — lues en REST (#5563).
    .DESCRIPTION
        #5563 : supprimer la branche de tête d'une PR ferme chaque PR ouverte qui la prend
        pour base (rx#5466 fusionnée avec --delete-branch -> rx#5534 fermée en 2 s, sans
        fusion, réouverture refusée). pr-review-and-merge.ps1 lit cette liste avant
        `gh pr merge --delete-branch` et refuse tant qu'elle n'est pas vide.
        Le nom de branche va ENCODÉ dans la query string : `#` ouvre un fragment et `%`
        casse l'URL (#5321) ; les deux formes, wt/x et wt%2Fx, ont été lues identiques
        sur l'API réelle le 21/12 (rx#5578 sur wt/5564-search-census).
        Comme le filtre `head=` de Get-PullRequestSummary (review #4616), la réponse
        n'est pas prise pour acquise : elle est re-filtrée côté client sur `base.ref` ET
        sur l'état ouvert — seule une PR OUVERTE de CETTE base est à risque.
        Échec ≠ absence : un appel en erreur rend Ok = $false ; l'appelant refuse.
    .OUTPUTS
        @{ Ok = bool; Items = object[]; Error } — Items sous la forme ConvertFrom-RestPullRequest.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Repo,
        [Parameter(Mandatory)][string]$Base
    )

    $encoded = [uri]::EscapeDataString($Base)
    $r = Invoke-GhApiJsonPaged -Url "repos/$Repo/pulls?base=$encoded&state=open" -Jq '.[] | {number: .number, state: .state, merged_at: .merged_at, head_ref: .head.ref, base_ref: .base.ref}'
    if (-not $r.Ok) { return [pscustomobject]@{ Ok = $false; Items = @(); Error = $r.Error } }
    $items = @($r.Lines | ForEach-Object { $_ | ConvertFrom-Json } |
        Where-Object { "$($_.base_ref)" -eq $Base -and "$($_.state)" -eq 'open' } |
        ForEach-Object { ConvertFrom-RestPullRequest -Raw $_ })
    return [pscustomobject]@{ Ok = $true; Items = $items; Error = $null }
}

# ============================================================================
# Lot 3 (#4150) — détail complet d'une PR en REST, forme « gh pr view --json »
# ============================================================================

function Invoke-GhApiJson {
    # Interne au module : UN appel `gh api --jq`, sortie = lignes JSON (le jq rend
    # un objet par ligne, jamais un tableau — même contrat que Get-PullRequestSummary).
    # Échec ≠ absence : exit non-nul ou exception (stderr terminant en 5.1 EAP=Stop,
    # #3731) rend Ok = $false avec le motif — l'appelant décide du fail-safe.
    param(
        [Parameter(Mandatory)][string]$Url,
        [Parameter(Mandatory)][string]$Jq
    )

    # Même condition d'hôte que Get-PullRequestSummary : l'URL doit être nue
    # sous pwsh POSIX, jamais entourée de guillemets littéraux.
    $quotedUrl = if ($PSVersionTable.PSEdition -eq 'Desktop') { '"' + $Url + '"' } else { $Url }
    try {
        $out = & gh api $quotedUrl --jq $Jq 2>$null
    } catch {
        return [pscustomobject]@{ Ok = $false; Lines = @(); Error = "gh api threw: $($_.Exception.Message)" }
    }
    if ($LASTEXITCODE -ne 0) {
        return [pscustomobject]@{ Ok = $false; Lines = @(); Error = "gh api exit $LASTEXITCODE" }
    }
    $lines = @($out | Where-Object { $_ -and $_.ToString().Trim() })
    return [pscustomobject]@{ Ok = $true; Lines = $lines; Error = $null }
}

function Invoke-GhApiJsonPaged {
    # Interne au module : Invoke-GhApiJson + boucle de pagination (per_page=100,
    # arrêt sur page courte). Les endpoints de détail paginent à 30 par défaut —
    # une PR à 40 fichiers ou 40 check-runs serait tronquée sans ceci.
    param(
        [Parameter(Mandatory)][string]$Url,
        [Parameter(Mandatory)][string]$Jq,
        [int]$MaxPages = 10
    )

    $lines = @()
    $page = 1
    while ($page -le $MaxPages) {
        $sep = if ($Url.Contains('?')) { '&' } else { '?' }
        $r = Invoke-GhApiJson -Url "$Url${sep}per_page=100&page=$page" -Jq $Jq
        if (-not $r.Ok) { return $r }
        $pageLines = @($r.Lines)
        $lines += $pageLines
        if ($pageLines.Count -lt 100) { break }
        $page++
    }
    return [pscustomobject]@{ Ok = $true; Lines = $lines; Error = $null }
}

function ConvertFrom-RestReviews {
    # Approximation REST du reviewDecision GraphQL : les revues arrivent en ordre
    # chronologique ; la dernière revue SIGNIFICATIVE l'emporte.
    #   [CHANGES_REQUESTED, APPROVED] -> APPROVED     [APPROVED, CHANGES_REQUESTED] -> CHANGES_REQUESTED
    #   [APPROVED, DISMISSED]         -> REVIEW_REQUIRED (un dismissal annule l'état courant)
    #   COMMENTED est ignoré (informatif). GraphQL tient aussi compte des dismissals
    # ciblés et du périmètre de branche protégée — hors de portée REST ; les
    # consommateurs ne comparent qu'à "APPROVED" (review-bot skip les PR approuvées).
    param([Parameter(Mandatory)]$Reviews)

    $decision = 'REVIEW_REQUIRED'
    foreach ($review in @($Reviews)) {
        $state = "$($review.state)"
        if ($state -eq 'APPROVED') { $decision = 'APPROVED' }
        elseif ($state -eq 'CHANGES_REQUESTED') { $decision = 'CHANGES_REQUESTED' }
        elseif ($state -eq 'DISMISSED') { $decision = 'REVIEW_REQUIRED' }
    }
    return $decision
}

function ConvertFrom-RestCheckRun {
    # REST rend status/conclusion MINUSCULES (completed/success — mesuré sur #4620) ;
    # gh rend la forme MAJUSCULE (COMPLETED/SUCCESS) que les consommateurs comparent.
    # `id` et `started_at` (#5579, revue 6433551996) départagent les runs homonymes :
    # le rollup REST rend un run par check suite — une suite remplacée par un `edited`
    # laisse l'ancien run à côté du nouveau, avec le même Name (mesuré sur rx#5582).
    param([Parameter(Mandatory)]$Run)

    $conclusion = $null
    if ($Run.conclusion) { $conclusion = "$($Run.conclusion)".ToUpperInvariant() }
    $id = $null
    $idProp = $Run.PSObject.Properties['id']
    if ($idProp -and $null -ne $idProp.Value -and "$($idProp.Value)" -ne '') { $id = [int64]$idProp.Value }
    $startedAt = $null
    $startedProp = $Run.PSObject.Properties['started_at']
    if ($startedProp -and $startedProp.Value) { $startedAt = "$($startedProp.Value)" }
    [pscustomobject]@{
        Name       = $Run.name
        Status     = "$($Run.status)".ToUpperInvariant()
        Conclusion = $conclusion
        Id         = $id
        StartedAt  = $startedAt
    }
}

function Get-CiCheckProfile {
    <#
    .SYNOPSIS
        Résout le PROFIL CI d'un dépôt : le motif regex qui sélectionne les check-runs
        de build/test dans un rollup, et le libellé du profil pour les messages.
    .DESCRIPTION
        #4150 (garde CI sous-dépôt, dispatch ai-01 19/11) : pr-review-and-merge
        sélectionnait les check-runs par `-match "build-and-test"` en DUR — le profil
        du dépôt PARENT (roo-extensions). Sur le SOUS-DÉPÔT (jsboige-mcp-servers), les
        jobs s'appellent `test (…)`, `lint (…)`, `roo-state-manager`, `docs`,
        `test-sk-agent` — aucun `build-and-test` : le dry-run de fusion refusait une PR
        dont les 7 jobs étaient verts (« No build-and-test check-runs found », mesuré
        sur ms#1806 head 24d2ddac). Le trou est dans la SÉLECTION, pas dans le
        classifieur (Get-CiRollupGate, lot 4a, reste la source de Pending/Failed).
        Un dépôt INCONNU est REFUSÉ (Ok = $false) : sans profil déclaré, la garde ne
        peut pas certifier la CI — elle ne retombe JAMAIS sur le profil parent par
        défaut (ce serait rejouer le bug sur tout nouveau dépôt). Le profil est une
        liste de PASSAGE de noms de jobs : il sélectionne les runs que la porte classe
        ensuite ; il ne certifie rien lui-même.
        Required (optionnel) durcit le profil en COMPLÉTUDE : les jobs inconditionnels
        que le rollup doit contenir au grand complet. Un rollup « docs seul » du
        sous-dépôt est vert par la classification mais incomplet par Required — la
        fusion refuse (review #4838 sur 061366c9). Le parent garde Required = $null :
        son comportement historique (« au moins un build-and-test ») reste inchangé.
    .OUTPUTS
        @{ Ok = bool; Label = string; Pattern = string; Required = string[]|$null }
        Ok = $false -> dépôt sans profil : l'appelant refuse (fail-closed).
    #>
    param([Parameter(Mandatory)][string]$Repo)

    $key = "$Repo".ToLowerInvariant()
    switch ($key) {
        'jsboige/roo-extensions' {
            return @{ Ok = $true; Label = 'build-and-test'; Pattern = 'build-and-test'; Required = $null }
        }
        'jsboige/jsboige-mcp-servers' {
            # Jobs réels du sous-dépôt (mesuré ms#1806) : test/lint matricés par serveur,
            # roo-state-manager, docs, test-sk-agent. Le motif sélectionne les jobs de
            # build/test/lint ; Required en donne les 7 noms inconditionnels exacts —
            # un rollup partiel ne peut plus se lire comme une CI complète.
            return @{
                Ok      = $true
                Label   = 'build/test/lint'
                Pattern = '^(test|lint)\s*\(|^roo-state-manager$|^test-sk-agent$|^docs$'
                Required = @(
                    'test (jupyter-mcp-server)', 'test (jinavigator-server)',
                    'roo-state-manager', 'lint (jupyter-mcp-server)',
                    'lint (jinavigator-server)', 'docs', 'test-sk-agent'
                )
            }
        }
        default {
            return @{ Ok = $false; Label = 'unknown'; Pattern = $null; Required = $null }
        }
    }
}

function Get-CiMissingRequiredChecks {
    <#
    .SYNOPSIS
        Jobs inconditionnels absents d'un rollup déjà sélectionné par le profil CI.
    .DESCRIPTION
        Complétude du rollup (#4838 review) : la classification seule (vert/rouge/
        pending) certifie les runs PRÉSENTS, jamais les jobs ABSENTS — un rollup
        « docs: SUCCESS » du sous-dépôt passait la porte avec 1 run sur 7. Le parent
        n'a pas de Required déclaré : la fonction rend vide et son comportement
        « au moins un run du profil » reste exactement celui d'avant.
    .OUTPUTS
        string[] — noms de jobs requis absents (vide = complet ou profil sans Required).
    #>
    param(
        [Parameter(Mandatory)]$Profile,
        [Parameter(Mandatory)]$Checks
    )

    $required = @($Profile.Required | Where-Object { $null -ne $_ -and "$_" -ne '' })
    if ($required.Count -eq 0) { return @() }
    $present = @($Checks | ForEach-Object { "$($_.Name)" })
    return @($required | Where-Object { $present -notcontains "$_" })
}

function Select-LatestCheckRun {
    <#
    .SYNOPSIS
        Un run par check : le PLUS RÉCENT de chaque (workflow, nom) d'un rollup.
    .OUTPUTS
        object[] — les runs gardés, dans un ordre quelconque.
    #>
    param([Parameter(Mandatory)][AllowEmptyCollection()]$Checks)

    # Un run par check suite, pas un par nom (revue 6433551996) : ne garder que le
    # plus récent par Name — id croissant, sinon started_at, sinon dernière entrée.
    # #6071 : la cle est (workflow, nom) quand le workflow est connu. Un check
    # relance par une version plus recente de lui-meme laisse DEUX lignes de meme
    # nom dans le rollup : celle a lire est la DERNIERE. Deux jobs homonymes de deux
    # workflows differents ne sont pas le meme check : les deux sont lus.
    $latestByName = @{}
    foreach ($c in @($Checks)) {
        $wfProp = $c.PSObject.Properties['WorkflowName']
        $wfName = if ($wfProp -and $null -ne $wfProp.Value -and "$($wfProp.Value)" -ne '') { "$($wfProp.Value)" } else { '' }
        $n = if ($wfName) { "$wfName|$($c.Name)" } else { "$($c.Name)" }
        if (-not $latestByName.ContainsKey($n)) { $latestByName[$n] = $c; continue }
        $p = $latestByName[$n]
        # $pRunId : PAS $pId — PowerShell est insensible à la casse, `$pId` est le
        # PID automatique en lecture seule (SessionStateUnauthorizedAccessException).
        $cIdProp = $c.PSObject.Properties['Id']; $pIdProp = $p.PSObject.Properties['Id']
        $cRunId = if ($cIdProp -and $null -ne $cIdProp.Value -and "$($cIdProp.Value)" -ne '') { [int64]$cIdProp.Value } else { $null }
        $pRunId = if ($pIdProp -and $null -ne $pIdProp.Value -and "$($pIdProp.Value)" -ne '') { [int64]$pIdProp.Value } else { $null }
        if ($null -ne $cRunId -and $null -ne $pRunId) {
            if ($cRunId -gt $pRunId) { $latestByName[$n] = $c }
            continue
        }
        $cTsProp = $c.PSObject.Properties['StartedAt']; $pTsProp = $p.PSObject.Properties['StartedAt']
        $cTs = $null; $pTs = $null
        if ($cTsProp -and $cTsProp.Value) { try { $cTs = [DateTimeOffset]::Parse("$($cTsProp.Value)", [Globalization.CultureInfo]::InvariantCulture) } catch { $cTs = $null } }
        if ($pTsProp -and $pTsProp.Value) { try { $pTs = [DateTimeOffset]::Parse("$($pTsProp.Value)", [Globalization.CultureInfo]::InvariantCulture) } catch { $pTs = $null } }
        if ($null -ne $cTs -and $null -ne $pTs) {
            if ($cTs -gt $pTs) { $latestByName[$n] = $c }
            continue
        }
        $latestByName[$n] = $c
    }
    return @($latestByName.Values)
}

function Get-MergeGateVerdict {
    <#
    .SYNOPSIS
        Verdict des gates CI déclarées sur la tête d'une PR (#5579, garde côté fusion) :
        absentes, en attente, en échec.
    .DESCRIPTION
        #5579 : les quatre gates du dépôt parent (`ci`, `secret-scan`, `lane-signature`,
        `pr-negation-autoclose`) filtrent `pull_request` sur la base `main`. Une PR
        empilée (base `wt/**`) ne jouait donc aucune gate et s'affichait pourtant
        `mergeable_state: clean` — « aucune vérification requise », pas « vérifié ».
        Le filtre de base est étendu (`branches: [main, 'wt/**']`) et ce garde refuse
        la fusion quand une gate déclarée n'est pas vérifiée sur la tête.
        Revue ai-01 du 21/12 : la PRÉSENCE ne certifie rien — un `gitleaks` FAILURE ou
        un `lane-signature` IN_PROGRESS passait une garde qui ne lisait que les noms.
        Chaque gate est donc classée par Status/Conclusion :
          - Missing : aucun check-run du motif ;
          - Pending : QUEUED/IN_PROGRESS (ou statuts legacy PENDING/WAITING/REQUESTED,
            ou COMPLETED sans conclusion) ;
          - Failed  : tout le reste qui n'est pas une conclusion de passage — FAILURE,
            CANCELLED, TIMED_OUT, conclusions inconnues, statut inconnu, et
            SKIPPED/NEUTRAL des gates sécurité/identité.
        Liste de passage : `build-and-test` garde celle de Get-CiRollupGate (#4150 lot 5 :
        SUCCESS/SKIPPED/NEUTRAL) ; toutes les autres n'admettent que SUCCESS — une gate
        SKIPPED n'est pas vérifiée (suggestion de la revue ai-01).
        #5695 : les autres jobs de ci.yml sont des gates aussi.
        Noms mesurés sur une tête de PR réelle (rx#5469, `f1fa6b292`) :
        `build-and-test (<n>)` matricé, `gitleaks` (job de secret-scan),
        `lane-signature`, `guard` (job de pr-negation-autoclose).
        Revue ai-01 6433551996 : le rollup REST rend un run par check suite, pas un
        par nom (un `edited` remplace la suite et laisse l'ancien run à côté du
        nouveau — mesuré sur rx#5582 : `guard` CANCELLED + `guard` SUCCESS). Seul le
        run le PLUS RÉCENT par Name est classé : id (entier croissant) quand les
        deux en portent un, sinon started_at, sinon la dernière entrée du rollup.
        Liste déclarée pour jsboige/roo-extensions seulement : un dépôt sans liste rend
        Declared=$false et des listes vides (comportement inchangé pour le sous-dépôt).
    .OUTPUTS
        @{ Declared = bool; Missing = string[]; Pending = string[]; Failed = string[] }
        Les entrées Pending/Failed portent le libellé et le statut constaté :
        "label [STATUS/CONCLUSION]" (ou "[STATUS]" sans conclusion).
    #>
    param(
        [Parameter(Mandatory)][string]$Repo,
        [Parameter(Mandatory)][AllowEmptyCollection()]$Checks
    )

    $key = "$Repo".ToLowerInvariant()
    $gates = @()
    switch ($key) {
        'jsboige/roo-extensions' {
            $gates = @(
                @{ Label = 'ci (build-and-test)'; Pattern = '^build-and-test'; Passing = @('SUCCESS', 'SKIPPED', 'NEUTRAL') },
                @{ Label = 'secret-scan (gitleaks)'; Pattern = '^gitleaks$'; Passing = @('SUCCESS') },
                @{ Label = 'lane-signature'; Pattern = '^lane-signature$'; Passing = @('SUCCESS') },
                @{ Label = 'pr-negation-autoclose (guard)'; Pattern = '^guard$'; Passing = @('SUCCESS') }
            )
            # #5695 : les autres jobs de ci.yml. Seul build-and-test était lu : un
            # unit-pester rouge n'arrêtait pas la fusion, et build-and-test peut
            # maintenant être SKIPPED (la PR ne peut pas changer son résultat).
            # Un test compare cette liste aux jobs de ci.yml.
            foreach ($job in @('changes', 'check-submodule-pointer', 'monitoring-tests',
                    'scheduling-harness', 'scheduling-rotate-harness', 'marshall-scripts-pester',
                    'marshall-scripts-pester-2', 'unit-pester', 'sk-agent-inventory', 'pester-census')) {
                $gates += @{ Label = "ci ($job)"; Pattern = "^$job`$"; Passing = @('SUCCESS') }
            }
        }
    }
    if ($gates.Count -eq 0) { return @{ Declared = $false; Missing = @(); Pending = @(); Failed = @() } }

    $latestRuns = @(Select-LatestCheckRun -Checks $Checks)

    # $pendingStatuses : même source que Get-CiRollupGate (déclarée au-dessus).
    $missing = @(); $pending = @(); $failed = @()
    foreach ($g in $gates) {
        $runs = @($latestRuns | Where-Object { "$($_.Name)" -match $g.Pattern })
        if ($runs.Count -eq 0) { $missing += $g.Label; continue }
        foreach ($r in $runs) {
            $status = "$($r.Status)".ToUpperInvariant()
            $concl  = "$($r.Conclusion)".ToUpperInvariant()
            $entry  = if ($concl) { "$($g.Label) [$status/$concl]" } else { "$($g.Label) [$status]" }
            if ($status -in $pendingStatuses -or ($status -eq 'COMPLETED' -and -not $concl)) {
                $pending += $entry
            } elseif ($status -eq 'COMPLETED' -and $g.Passing -contains $concl) {
                # gate vérifiée : conclusion de passage
            } else {
                # FAILURE, CANCELLED, TIMED_OUT, conclusion inconnue, SKIPPED/NEUTRAL
                # d'une gate sécurité/identité, statut legacy en échec, statut inconnu.
                $failed += $entry
            }
        }
    }
    return @{ Declared = $true; Missing = $missing; Pending = $pending; Failed = $failed }
}

# #4150 lot 6 (INFO ai-01) + #5579 : source UNIQUE de la liste des statuts check-run
# « en attente » de ce fichier (le test « lot 6 » compte UNE occurrence du littéral).
# Consommée par Get-CiRollupGate et par Get-MergeGateVerdict.
$pendingStatuses = @('QUEUED', 'IN_PROGRESS', 'PENDING', 'WAITING', 'REQUESTED')

function Get-CiRollupGate {
    <#
    .SYNOPSIS
        Classe un rollup de check-runs (forme ConvertFrom-RestCheckRun : Name/Status/
        Conclusion MAJUSCULES) en Pending / Failed — porte CI de pr-review-and-merge.
    .DESCRIPTION
        #4150 lot 4a : l'ancienne porte testait le vocabulaire des commit-status
        legacy sur .status (PENDING/FAILED/EXPECTED) — un check-run rouge porte
        status=COMPLETED + conclusion=FAILURE : un rouge n'a jamais bloqué le merge
        (constat coordinateur, review #4622). Le modèle check-run : status ∈
        QUEUED/IN_PROGRESS/COMPLETED, conclusion rempli seulement sur COMPLETED.
        Liste de PASSAGE (#4150 lot 5, review #4626 SHOULD 1) : SUCCESS/SKIPPED/NEUTRAL
        passent, toute AUTRE conclusion sur un run COMPLETED est rouge — une conclusion
        inconnue (STARTUP_FAILURE quand un workflow ne démarre pas, STALE) échoue la
        porte au lieu de passer en silence comme sous l'ancienne liste de blocage.
        Un run annulé ne prouve rien : il échoue. Les statuts legacy (EXPECTED/ERROR)
        restent couverts pour un rollup qui mêlerait les deux nomenclatures.
        #4150 lot 5 suite (APPROVE #4628, trou b) : liste de passage aussi sur le
        STATUT — QUEUED/IN_PROGRESS (+ legacy PENDING/WAITING/REQUESTED) = pending,
        COMPLETED = classé par conclusion ; tout AUTRE statut non-COMPLETED est rouge
        au lieu de passer vert (un statut inconnu n'est pas une preuve de CI).
    .OUTPUTS
        @{ Pending = object[]; Failed = object[] }
    #>
    param([Parameter(Mandatory)]$Checks)

    # #4150 lot 6 (INFO ai-01) + #5579 : la liste des statuts pending vit au-dessus de
    # cette fonction — source UNIQUE pour $pending, $failed et Get-MergeGateVerdict.
    $failedLegacyStatuses = @('FAILED', 'EXPECTED', 'ERROR', 'FAILURE')
    $knownStatuses = $pendingStatuses + @('COMPLETED') + $failedLegacyStatuses

    $pending = @($Checks | Where-Object {
        $_.Status -in $pendingStatuses -or
        ($_.Status -eq 'COMPLETED' -and -not $_.Conclusion)
    })
    $failed = @($Checks | Where-Object {
        ($_.Status -eq 'COMPLETED' -and $null -ne $_.Conclusion -and
            $_.Conclusion -notin @('SUCCESS', 'SKIPPED', 'NEUTRAL')) -or
        $_.Status -in $failedLegacyStatuses -or
        ($_.Status -and $_.Status -notin $knownStatuses)
    })
    return @{ Pending = $pending; Failed = $failed }
}

function Get-PullRequestReviewDecision {
    <#
    .SYNOPSIS
        reviewDecision d'une PR, composé depuis GET /pulls/{n}/reviews (0 point GraphQL).
    .OUTPUTS
        @{ Ok = bool; Decision = 'APPROVED'|'CHANGES_REQUESTED'|'REVIEW_REQUIRED'|$null; Error }
        Échec du fetch -> Ok = $false (l'appelant skip : commenter une PR déjà
        approuvée est le risque que ce champ existe pour éviter).
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Repo,
        [Parameter(Mandatory)][int]$Number
    )

    $r = Invoke-GhApiJsonPaged -Url "repos/$Repo/pulls/$Number/reviews" -Jq '.[] | {state: .state}'
    if (-not $r.Ok) {
        return [pscustomobject]@{ Ok = $false; Decision = $null; Error = "reviews: $($r.Error)" }
    }
    $reviews = @($r.Lines | ForEach-Object { $_ | ConvertFrom-Json })
    return [pscustomobject]@{ Ok = $true; Decision = (ConvertFrom-RestReviews -Reviews $reviews); Error = $null }
}

function Get-PullRequestDetail {
    <#
    .SYNOPSIS
        Détail complet d'une PR en REST (5 appels : PR, fichiers, revues, check-runs
        par page), rendu dans la FORME de `gh pr view --json title,author,body,
        headRefName,baseRefName,state,mergeable,additions,deletions,files,
        reviewDecision,statusCheckRollup | ConvertFrom-Json` — propriétés et casse
        identiques, pour que les consommateurs gardent leur branchement.
    .OUTPUTS
        @{ Ok = bool; Item; Error } — Item : Number, State (OPEN|CLOSED|MERGED),
        Title, Body, Author @{login}, Mergeable (peut être null), Additions,
        Deletions, HeadRefName, BaseRefName, Files @{path, additions, deletions}[]
        (`path` = parité gh ; REST l'appelle `filename`), Labels string[], HeadSha,
        ReviewDecision, StatusCheckRollup @{Name, Status, Conclusion, Id, StartedAt}[] MAJUSCULES.
        Tout échec d'appel (PR, fichiers, revues, check-runs) -> Ok = $false :
        les champs obtenus servent tous un branchement consommateur, un détail
        partiel serait une décision prise sur données fausses.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Repo,
        [Parameter(Mandatory)][int]$Number
    )

    $jqPr = '{number: .number, state: .state, merged: .merged, title: .title, body: .body, login: .user.login, additions: .additions, deletions: .deletions, mergeable: .mergeable, head_ref: .head.ref, head_sha: .head.sha, base_ref: .base.ref, labels: [.labels[].name]}'
    $r = Invoke-GhApiJson -Url "repos/$Repo/pulls/$Number" -Jq $jqPr
    if (-not $r.Ok) { return [pscustomobject]@{ Ok = $false; Item = $null; Error = "pr: $($r.Error)" } }
    $pr = @($r.Lines)[0] | ConvertFrom-Json

    # Normalisation d'état — même contrat que la liste (MERGED = closed + merged).
    $state = "$($pr.state)".ToLowerInvariant()
    if ($state -eq 'open') { $state = 'OPEN' }
    elseif ($state -eq 'closed') { $state = if ($pr.merged) { 'MERGED' } else { 'CLOSED' } }

    $filesR = Invoke-GhApiJsonPaged -Url "repos/$Repo/pulls/$Number/files" -Jq '.[] | {path: .filename, additions: .additions, deletions: .deletions}'
    if (-not $filesR.Ok) { return [pscustomobject]@{ Ok = $false; Item = $null; Error = "files: $($filesR.Error)" } }
    $files = @($filesR.Lines | ForEach-Object { $_ | ConvertFrom-Json })

    $decisionR = Get-PullRequestReviewDecision -Repo $Repo -Number $Number
    if (-not $decisionR.Ok) { return [pscustomobject]@{ Ok = $false; Item = $null; Error = $decisionR.Error } }

    # id + started_at (#5579, revue 6433551996) : Get-MergeGateVerdict ne classe que le
    # run le plus récent par Name — cf. `ConvertFrom-RestCheckRun`.
    $runsR = Invoke-GhApiJsonPaged -Url "repos/$Repo/commits/$($pr.head_sha)/check-runs" -Jq '.check_runs[] | {id: .id, name: .name, status: .status, conclusion: .conclusion, started_at: .started_at}'
    if (-not $runsR.Ok) { return [pscustomobject]@{ Ok = $false; Item = $null; Error = "check-runs: $($runsR.Error)" } }
    $rollup = @($runsR.Lines | ForEach-Object { $_ | ConvertFrom-Json } | ForEach-Object { ConvertFrom-RestCheckRun -Run $_ })

    $item = [pscustomobject]@{
        Number           = $pr.number
        State            = $state
        Title            = $pr.title
        Body             = $pr.body
        Author           = [pscustomobject]@{ login = $pr.login }
        Mergeable        = $pr.mergeable
        Additions        = $pr.additions
        Deletions        = $pr.deletions
        HeadRefName      = $pr.head_ref
        BaseRefName      = $pr.base_ref
        HeadSha          = $pr.head_sha
        Files            = $files
        Labels           = @($pr.labels | Where-Object { $_ })
        ReviewDecision   = $decisionR.Decision
        StatusCheckRollup = $rollup
    }
    return [pscustomobject]@{ Ok = $true; Item = $item; Error = $null }
}
