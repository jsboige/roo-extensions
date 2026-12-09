# gh-issues-rest.Tests.ps1 — Pester 5 : contrat REST + sentinelle GraphQL (#4150 lot 7)
#
# Ce que ces tests prouvent (même grille que gh-pull-requests-rest.Tests.ps1,
# lots 2-5, doctrine #4604) :
#   1. la parité de forme avec `gh --json` : champs minuscules (number, title,
#      updatedAt), state MAJUSCULE (gh émet OPEN/CLOSES ; REST open/closed),
#      labels [{name}] et assignees [{login}] — OBJETS, pas scalaires (le reaper
#      coordinator lit `$_.assignees | % { $_.login }`) ;
#   2. l'exclusion des PRs : GET /issues renvoie aussi les PRs (is_pr dans la
#      fixture post-jq) — `gh issue list` n'en a jamais rendu ;
#   3. la SENTINELLE : un shim `gh` qui ÉCHOUE sur tout ce qui n'est pas
#      `gh api` ne gêne pas la lecture, et le log n'enregistre QUE des appels
#      api — si une jambe GraphQL subsistait, elle échouerait et rougirait ;
#   4. échec ≠ absence : `gh api` exit 1 rend Ok = $false avec le motif, pas
#      un tableau vide silencieux ;
#   5. #3731 : sous EAP=Stop en 5.1, le stderr d'un natif redirigé est
#      TERMINANT — le catch du helper contient la panne (Ok défini) ;
#   6. la négation de label côté client (-ExcludeLabels) et le paramètre
#      serveur `labels=` asserté dans le log d'URL ;
#   7. Get-IssueDetail refuse un numéro de PR (parité `gh issue view`) et
#      traite une sortie vide en échec, pas en « issue introuvable silencieuse ».
#
# Portabilité : les DEUX hôtes (powershell.exe 5.1 sièges, pwsh/ubuntu CI job
# `unit-pester`) — slashes `/`, [IO.Path]::GetTempPath(), shim gh sous Windows
# / script sh exécutable ailleurs. Fixtures en forme POST-JQ (le shim
# ne filtre pas : il rejoue ce que `gh api --jq` aurait émis, une ligne JSON
# par objet — mesuré lot 2).
#
# #5211 : le shim Windows est un gh.ps1 PUR (pas de gh.cmd). Sous pwsh 7
# (`PSNativeCommandArgumentPassing=Windows`), `cmd.exe` RE-PARSE la ligne de
# commande d'un batch et COUPE au premier `&` de la query string AVANT même de
# remplir `%*` : un gh.cmd ne reçoit jamais l'URL entière (mesuré ai-01 08/12,
# `STAR=[api repos/x/y/issues?state=open]`). PowerShell résout gh.ps1 AVANT
# gh.cmd dans un même dossier (ExternalScript), et un .ps1 reçoit $args TEL QUEL
# — l'URL avec ses `&` en UN argument. Le shim retire les guillemets LITTÉRAUX
# que le helper ajoute sous 5.1 (`PSEdition Desktop`) pour ne pas les loguer.
#
# Exécution : powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/gh-issues-rest.Tests.ps1

BeforeAll {
    $script:RepoRoot = (git -C "$PSScriptRoot/../../.." rev-parse --show-toplevel).Trim()
    $script:Helper = Join-Path $script:RepoRoot 'scripts/common/gh-issues.ps1'
    $script:TmpRoot = [System.IO.Path]::GetTempPath()
    # PAS « IsWindows » : variable AUTOMATIQUE read-only en pwsh 7 (CI).
    $script:HostIsWindows = ($PSVersionTable.PSEdition -eq 'Desktop') -or ($PSVersionTable.Platform -eq 'Win32NT')

    # Shim gh ROUTÉ sur l'URL : /comments, /issues? (liste, &page=2 si fournie),
    # /issues/{n} (détail). Fixtures FICHIERS rejoués par type/cat (jamais echo :
    # les parenthèses des noms casseraient cmd). Tout ce qui n'est pas `gh api`
    # simule un 403 GraphQL.
    # Review #4641 point a : dans un `case` POSIX, `?` est un GLOB (un caractère
    # quelconque) — `*/issues?*` avalait `/issues/101` (détail servi en liste).
    # Le routage teste le détail (`*/issues/*`) AVANT la liste, et le `?` de la
    # liste est CITÉ (`*/issues"?"*`) pour redevenir littéral. findstr /C:
    # (Windows) est littéral par nature — inchangé.
    function New-GhIssuesShim {
        param(
            [Parameter(Mandatory)][string]$Dir,
            [string]$ListJson = '',
            [string]$DetailJson = '',
            [string]$CommentsJson = '',
            [string]$ListPage2Json = '',
            [switch]$FailList,
            [switch]$NoisyStderr
        )
        New-Item -ItemType Directory -Path $Dir -Force | Out-Null
        $log = Join-Path $Dir 'calls.log'
        $files = @(
            @{ f = 'list.json'; c = $ListJson }, @{ f = 'detail.json'; c = $DetailJson },
            @{ f = 'comments.json'; c = $CommentsJson }
        )
        if ($ListPage2Json) { $files += @{ f = 'list-page2.json'; c = $ListPage2Json } }
        foreach ($pair in $files) {
            [System.IO.File]::WriteAllText((Join-Path $Dir $pair.f), $pair.c, [System.Text.Encoding]::ASCII)
        }
        if ($FailList) { New-Item -ItemType File -Path (Join-Path $Dir 'fail-list.flag') -Force | Out-Null }
        if ($script:HostIsWindows) {
            # #5211 : gh.ps1. $args arrive INTACT ; on route sur $url.
            # -FailList / NoisyStderr sont lus via des FICHIERS-drapeaux : le shim
            # ne voit pas les paramètres du test quand PowerShell le relance.
            $noisyFlag = Join-Path $Dir 'noisy.flag'
            if ($NoisyStderr) { New-Item -ItemType File -Path $noisyFlag -Force | Out-Null }
            $shim = @'
$ErrorActionPreference = 'Continue'
$dir = $PSScriptRoot
$log = Join-Path $dir 'calls.log'
$verb = if ($args.Count -gt 0) { "$($args[0])" } else { '' }
$url  = if ($args.Count -gt 1) { "$($args[1])" } else { '' }
if ($verb -ne 'api') {
    # Sentinelle : toute sous-commande non-api = 403 GraphQL.
    [IO.File]::AppendAllText($log, ($verb + [Environment]::NewLine))
    Write-Error 'GraphQL: API rate limit exceeded for user ID 999.'
    exit 1
}
# Retirer les guillemets LITTERAUX ajoutes par le helper sous 5.1 (#5211).
$u = $url
if ($u.Length -ge 2 -and $u.StartsWith('"') -and $u.EndsWith('"')) { $u = $u.Substring(1, $u.Length - 2) }
[IO.File]::AppendAllText($log, ('api ' + $u + [Environment]::NewLine))
if (Test-Path (Join-Path $dir 'noisy.flag')) {
    # stderr via un vrai natif (cmd.exe) : fidele au gh.exe bruyant, sans
    # NativeCommandError artefact (un .ps1 n'est pas un natif).
    & $env:ComSpec /d /c 'echo warning: deprecation notice 1>&2'
}
if ($u -match '/comments') {
    Get-Content -LiteralPath (Join-Path $dir 'comments.json'); exit 0
}
if ($u -match '/issues\?') {
    if (Test-Path (Join-Path $dir 'fail-list.flag')) { exit 1 }
    if ($u -match '&page=2' -and (Test-Path (Join-Path $dir 'list-page2.json'))) {
        Get-Content -LiteralPath (Join-Path $dir 'list-page2.json'); exit 0
    }
    Get-Content -LiteralPath (Join-Path $dir 'list.json'); exit 0
}
Get-Content -LiteralPath (Join-Path $dir 'detail.json'); exit 0
'@
            [System.IO.File]::WriteAllText((Join-Path $Dir 'gh.ps1'), $shim, [System.Text.UTF8Encoding]::new($false))
        }
        else {
            $cmd = @(
                '#!/bin/sh',
                ('LOG=''{0}''' -f ($log -replace '\\', '/')),
                ('DIR=''{0}''' -f ($Dir -replace '\\', '/')),
                'if [ "$1" = "api" ]; then',
                '  printf ''%s\n'' "api $2" >> "$LOG"',
                '  case "$2" in',
                '    */comments*) cat "$DIR/comments.json"; exit 0 ;;',
                '    */issues/*) cat "$DIR/detail.json"; exit 0 ;;',
                '    *"&page=2"*) if [ -f "$DIR/fail-list.flag" ]; then exit 1; fi; if [ -f "$DIR/list-page2.json" ]; then cat "$DIR/list-page2.json"; exit 0; fi; cat "$DIR/list.json"; exit 0 ;;',
                '    */issues"?"*) if [ -f "$DIR/fail-list.flag" ]; then exit 1; fi; cat "$DIR/list.json"; exit 0 ;;',
                '    *) cat "$DIR/detail.json"; exit 0 ;;',
                '  esac',
                'else',
                '  printf ''%s\n'' "$1" >> "$LOG"',
                '  echo ''GraphQL: API rate limit exceeded for user ID 999.'' 1>&2',
                '  exit 1',
                'fi'
            )
            if ($NoisyStderr) { $cmd = $cmd[0..2] + '  echo ''warning: deprecation notice'' 1>&2' + $cmd[3..($cmd.Count - 1)] }
            $ghPath = Join-Path $Dir 'gh'
            [System.IO.File]::WriteAllText($ghPath, ($cmd -join "`n") + "`n", [System.Text.Encoding]::ASCII)
            & chmod +x $ghPath
        }
        return [pscustomobject]@{ Dir = $Dir; Log = $log }
    }

    function Invoke-WithShim {
        param([string]$ShimDir, [scriptblock]$Body)
        $saved = $env:PATH
        try {
            $env:PATH = "$ShimDir$([IO.Path]::PathSeparator)$env:PATH"
            & $Body
        }
        finally { $env:PATH = $saved }
    }

    function Get-CallLog {
        param([string]$Log)
        if (-not (Test-Path $Log)) { return @() }
        return @(Get-Content -Path $Log | Where-Object { $_ })
    }

    . $script:Helper

    # Fixtures en forme post-jq : ce que `gh api --jq $IssueSummaryJq` émettrait.
    # 101/102 copilot-target (102 porte AUSSI frozen), 103 sans label, 900 = PR
    # (is_pr — une PR est une issue côté REST, jamais rendue par gh issue list).
    $script:ListFixture = (@(
        '{"number": 101, "title": "Bug one", "body": "b101", "state": "open", "url": "https://github.com/jsboige/roo-extensions/issues/101", "updatedAt": "2026-11-09T10:00:00Z", "labels": [{"name": "copilot-target"}], "assignees": [{"login": "jsboige"}], "is_pr": false}',
        '{"number": 102, "title": "Bug two", "body": "b102", "state": "closed", "url": "https://github.com/jsboige/roo-extensions/issues/102", "updatedAt": "2026-11-09T11:00:00Z", "labels": [{"name": "copilot-target"}, {"name": "frozen"}], "assignees": [], "is_pr": false}',
        '{"number": 103, "title": "Bug three", "body": "b103", "state": "open", "url": "https://github.com/jsboige/roo-extensions/issues/103", "updatedAt": "2026-11-09T12:00:00Z", "labels": [], "assignees": [], "is_pr": false}',
        '{"number": 900, "title": "PR hidden", "body": "b900", "state": "open", "url": "https://github.com/jsboige/roo-extensions/pull/900", "updatedAt": "2026-11-09T13:00:00Z", "labels": [], "assignees": [], "is_pr": true}'
    ) -join "`n") + "`n"

    $script:DetailFixture = '{"number": 101, "title": "Bug one", "body": "b101", "state": "open", "url": "https://github.com/jsboige/roo-extensions/issues/101", "updatedAt": "2026-11-09T10:00:00Z", "labels": [{"name": "bug"}], "assignees": [{"login": "jsboige"}], "is_pr": false}' + "`n"

    # Fixture « réponse du serveur À la requête labels=copilot-target » (le shim
    # ne filtre pas : il rejoue ce que le serveur aurait rendu POUR cette
    # requête) — 103 sans label n'y vit pas, 102 porte frozen en plus.
    $script:ListLabeledFixture = (@(
        '{"number": 101, "title": "Bug one", "body": "b101", "state": "open", "url": "https://github.com/jsboige/roo-extensions/issues/101", "updatedAt": "2026-11-09T10:00:00Z", "labels": [{"name": "copilot-target"}], "assignees": [], "is_pr": false}',
        '{"number": 102, "title": "Bug two", "body": "b102", "state": "closed", "url": "https://github.com/jsboige/roo-extensions/issues/102", "updatedAt": "2026-11-09T11:00:00Z", "labels": [{"name": "copilot-target"}, {"name": "frozen"}], "assignees": [], "is_pr": false}',
        '{"number": 900, "title": "PR hidden", "body": "b900", "state": "open", "url": "https://github.com/jsboige/roo-extensions/pull/900", "updatedAt": "2026-11-09T13:00:00Z", "labels": [], "assignees": [], "is_pr": true}'
    ) -join "`n") + "`n"

    $script:DetailPrFixture = '{"number": 901, "title": "A pull request", "body": "", "state": "open", "url": "https://github.com/jsboige/roo-extensions/pull/901", "updatedAt": "2026-11-09T10:00:00Z", "labels": [], "assignees": [], "is_pr": true}' + "`n"

    $script:CommentsFixture = (@(
        '{"author": {"login": "worker-a"}, "body": "[CLAIMED] myia-po-2028 takes it", "createdAt": "2026-11-10T10:00:00Z"}',
        '{"author": {"login": "worker-b"}, "body": "plain comment", "createdAt": "2026-11-10T11:00:00Z"}'
    ) -join "`n") + "`n"
}

Describe 'Get-IssueSummary (REST, #4150 lot 7)' {
    It 'rend la forme gh : champs minuscules, state MAJUSCULE, labels/assignees objets — et EXCLUT les PRs' {
        $dir = Join-Path $script:TmpRoot ('gh-issues-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-GhIssuesShim -Dir $dir -ListJson $script:ListFixture
        try {
            $r = Invoke-WithShim $shim.Dir { Get-IssueSummary -Repo jsboige/roo-extensions -State open }
            $r.Ok | Should -BeTrue
            @($r.Items).Count | Should -Be 3
            ($r.Items | Where-Object { $_.number -eq 900 }) | Should -BeNullOrEmpty
            $i = $r.Items | Where-Object { $_.number -eq 102 }
            $i.state | Should -Be 'CLOSED'
            $i.title | Should -Be 'Bug two'
            $i.updatedAt | Should -Be '2026-11-09T11:00:00Z'
            # Review #4641 point b : le contrat est STRING gh-parité — pwsh 7
            # coerce les ISO en [datetime] au parse, le module normalise
            # (ConvertTo-IsoString) pour que les deux hôtes rendent la même
            # chaîne ; ce pin tient la forme sur tout hôte.
            ($i.updatedAt -is [string]) | Should -BeTrue
            @($i.labels).Count | Should -Be 2
            $i.labels[0].name | Should -Be 'copilot-target'
            $a = $r.Items | Where-Object { $_.number -eq 101 }
            $a.assignees[0].login | Should -Be 'jsboige'
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'sentinelle GraphQL : le log ne contient QUE des appels api, jamais une sous-commande gh' {
        $dir = Join-Path $script:TmpRoot ('gh-issues-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-GhIssuesShim -Dir $dir -ListJson $script:ListFixture
        try {
            $null = Invoke-WithShim $shim.Dir { Get-IssueSummary -Repo jsboige/roo-extensions -State open }
            $log = @(Get-CallLog $shim.Log)
            @($log).Count | Should -BeGreaterThan 0
            @($log | Where-Object { $_ -notmatch '^api ' }).Count | Should -Be 0
            # PowerShell n'a pas de couche cmd : aucun guillemet littéral dans
            # l'argv de l'URL (review #4645 — 404 réel sous pwsh POSIX).
            $log[0] | Should -Match '^api repos/jsboige/roo-extensions/issues\?'
            @($log | Where-Object { $_.Contains('"') }).Count | Should -Be 0
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'passe le filtre labels côté SERVEUR (labels= dans l URL loguée)' {
        $dir = Join-Path $script:TmpRoot ('gh-issues-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-GhIssuesShim -Dir $dir -ListJson $script:ListFixture
        try {
            $null = Invoke-WithShim $shim.Dir { Get-IssueSummary -Repo jsboige/roo-extensions -Labels @('copilot-target') }
            (Get-CallLog $shim.Log) -match 'labels=copilot-target' | Should -Not -BeNullOrEmpty
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'ExcludeLabels filtre côté CLIENT (-label:x de --search)' {
        $dir = Join-Path $script:TmpRoot ('gh-issues-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-GhIssuesShim -Dir $dir -ListJson $script:ListLabeledFixture
        try {
            $r = Invoke-WithShim $shim.Dir { Get-IssueSummary -Repo jsboige/roo-extensions -Labels @('copilot-target') -ExcludeLabels @('frozen') }
            $r.Ok | Should -BeTrue
            @($r.Items).Count | Should -Be 1
            $r.Items[0].number | Should -Be 101
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'MaxCount tronque aux plus récentes (ordre created desc conservé)' {
        $dir = Join-Path $script:TmpRoot ('gh-issues-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-GhIssuesShim -Dir $dir -ListJson $script:ListFixture
        try {
            $r = Invoke-WithShim $shim.Dir { Get-IssueSummary -Repo jsboige/roo-extensions -MaxCount 2 }
            @($r.Items).Count | Should -Be 2
            $r.Items[0].number | Should -Be 101
            $r.Items[1].number | Should -Be 102
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'MaxCount compte les issues FILTRÉES : la part de PRs ne rétrécit pas la fenêtre (review #4641)' {
        # Dérive relevée par la review : un budget de pages dérivé de MaxCount
        # compte des items BRUTS (issues+PRs) — une page 1 pleine à 40 % de PRs
        # ne rendait que 60 issues pour MaxCount 100. La boucle doit poursuivre
        # tant que le compte FILTRÉ n'a pas atteint MaxCount (parité
        # `gh issue list --limit N`, qui a toujours rendu N issues).
        # Page 1 : 60 issues (1-60) + 40 PRs (9001-9040) = page pleine (100 bruts).
        # Page 2 : 40 issues (61-100), page courte → arrêt.
        $mk = {
            param([int]$From, [int]$To, [bool]$IsPr)
            $lines = foreach ($n in $From..$To) {
                $kind = if ($IsPr) { 'pull' } else { 'issues' }
                $flag = if ($IsPr) { 'true' } else { 'false' }
                '{"number": ' + $n + ', "title": "t' + $n + '", "body": "", "state": "open", "url": "https://github.com/jsboige/roo-extensions/' + $kind + '/' + $n + '", "updatedAt": "2026-11-09T10:00:00Z", "labels": [], "assignees": [], "is_pr": ' + $flag + '}'
            }
            ($lines -join "`n") + "`n"
        }
        $page1 = (& $mk 1 60 $false) + (& $mk 9001 9040 $true)
        $page2 = & $mk 61 100 $false
        $dir = Join-Path $script:TmpRoot ('gh-issues-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-GhIssuesShim -Dir $dir -ListJson $page1 -ListPage2Json $page2
        try {
            $r = Invoke-WithShim $shim.Dir { Get-IssueSummary -Repo jsboige/roo-extensions -MaxCount 100 }
            $r.Ok | Should -BeTrue
            # Avant le fix : 60 (une seule page). La fenêtre doit être pleine.
            @($r.Items).Count | Should -Be 100
            (@($r.Items) | Where-Object { $_.number -ge 9001 }).Count | Should -Be 0
            (@($r.Items) | Where-Object { $_.number -ge 61 -and $_.number -le 100 }).Count | Should -Be 40
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'échec gh api = Ok false avec motif, PAS un tableau vide (échec != absence)' {
        $dir = Join-Path $script:TmpRoot ('gh-issues-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-GhIssuesShim -Dir $dir -ListJson $script:ListFixture -FailList
        try {
            $r = Invoke-WithShim $shim.Dir { Get-IssueSummary -Repo jsboige/roo-extensions }
            $r.Ok | Should -BeFalse
            $r.Error | Should -Match 'exit 1'
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It '#3731 : stderr bruité sous EAP=Stop 5.1 ne tue pas le helper (Ok défini)' {
        $dir = Join-Path $script:TmpRoot ('gh-issues-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-GhIssuesShim -Dir $dir -ListJson $script:ListFixture -NoisyStderr
        try {
            $r = Invoke-WithShim $shim.Dir { Get-IssueSummary -Repo jsboige/roo-extensions }
            $r.Ok | Should -BeTrue
            @($r.Items).Count | Should -Be 3
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }
}

Describe 'Get-IssueDetail (REST, #4150 lot 7)' {
    It 'rend le détail dans la même forme que la liste' {
        $dir = Join-Path $script:TmpRoot ('gh-issues-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-GhIssuesShim -Dir $dir -DetailJson $script:DetailFixture
        try {
            $r = Invoke-WithShim $shim.Dir { Get-IssueDetail -Repo jsboige/roo-extensions -Number 101 }
            $r.Ok | Should -BeTrue
            $r.Item.number | Should -Be 101
            $r.Item.state | Should -Be 'OPEN'
            $r.Item.url | Should -Be 'https://github.com/jsboige/roo-extensions/issues/101'
            $r.Item.labels[0].name | Should -Be 'bug'
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'refuse un numéro de PR (parité gh issue view), Ok false explicite' {
        $dir = Join-Path $script:TmpRoot ('gh-issues-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-GhIssuesShim -Dir $dir -DetailJson $script:DetailPrFixture
        try {
            $r = Invoke-WithShim $shim.Dir { Get-IssueDetail -Repo jsboige/roo-extensions -Number 901 }
            $r.Ok | Should -BeFalse
            $r.Error | Should -Match 'pull request'
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'sortie vide = échec explicite, pas « issue introuvable » silencieuse' {
        $dir = Join-Path $script:TmpRoot ('gh-issues-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-GhIssuesShim -Dir $dir -DetailJson ''
        try {
            $r = Invoke-WithShim $shim.Dir { Get-IssueDetail -Repo jsboige/roo-extensions -Number 424242 }
            $r.Ok | Should -BeFalse
            $r.Error | Should -Match 'sortie vide'
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }
}

Describe 'Get-IssueComments (REST, #4150 lot 7)' {
    It 'rend les commentaires en casse gh : author.login, body, createdAt' {
        $dir = Join-Path $script:TmpRoot ('gh-issues-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-GhIssuesShim -Dir $dir -CommentsJson $script:CommentsFixture
        try {
            $r = Invoke-WithShim $shim.Dir { Get-IssueComments -Repo jsboige/roo-extensions -Number 101 }
            $r.Ok | Should -BeTrue
            @($r.Items).Count | Should -Be 2
            $r.Items[0].author.login | Should -Be 'worker-a'
            $r.Items[0].body | Should -Match '\[CLAIMED\]'
            $r.Items[0].createdAt | Should -Be '2026-11-10T10:00:00Z'
            # Même pin de forme que updatedAt (review #4641 point b) : STRING
            # gh-parité sur tout hôte, la coercition [datetime] pwsh 7 est
            # normalisée par le module.
            ($r.Items[0].createdAt -is [string]) | Should -BeTrue
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'zéro commentaire = Ok true, Items vide (pas une erreur)' {
        $dir = Join-Path $script:TmpRoot ('gh-issues-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-GhIssuesShim -Dir $dir -CommentsJson ''
        try {
            $r = Invoke-WithShim $shim.Dir { Get-IssueComments -Repo jsboige/roo-extensions -Number 101 }
            $r.Ok | Should -BeTrue
            @($r.Items).Count | Should -Be 0
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'échec gh api = Ok false avec motif (le claim check du vibe-worker reste fail-closed)' {
        $dir = Join-Path $script:TmpRoot ('gh-issues-shim-' + [guid]::NewGuid().ToString('N'))
        # Pas de flag FailComments : on force l échec via une liste en erreur et
        # l URL de commentaires routée vers detail (Dir sans comments.json la
        # route comments sert un fichier vide -> Ok true ; l échec se prouve
        # plutôt par exit non-nul simulé par le shim GraphQL sur sous-commande).
        # Plus direct : shim dont SEULE la route comments échoue.
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        $log = Join-Path $dir 'calls.log'
        if ($script:HostIsWindows) {
            # #5211 : gh.ps1 pur — logue l'appel api puis échoue (exit 1).
            $shim = @'
$ErrorActionPreference = 'Continue'
$log = Join-Path $PSScriptRoot 'calls.log'
$verb = if ($args.Count -gt 0) { "$($args[0])" } else { '' }
$url  = if ($args.Count -gt 1) { "$($args[1])" } else { '' }
$u = $url
if ($u.Length -ge 2 -and $u.StartsWith('"') -and $u.EndsWith('"')) { $u = $u.Substring(1, $u.Length - 2) }
[IO.File]::AppendAllText($log, (($verb + ' ' + $u).Trim() + [Environment]::NewLine))
exit 1
'@
            [System.IO.File]::WriteAllText((Join-Path $dir 'gh.ps1'), $shim, [System.Text.UTF8Encoding]::new($false))
        }
        else {
            $cmd = @('#!/bin/sh', 'exit 1')
            $ghPath = Join-Path $dir 'gh'
            [System.IO.File]::WriteAllText($ghPath, ($cmd -join "`n") + "`n", [System.Text.Encoding]::ASCII)
            & chmod +x $ghPath
        }
        try {
            $r = Invoke-WithShim $dir { Get-IssueComments -Repo jsboige/roo-extensions -Number 101 }
            $r.Ok | Should -BeFalse
            $r.Error | Should -Match 'exit 1'
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }
}

Describe 'Get-IssueSummary — extensions lot 8 (#4150 worker : no:assignee + fenêtre ExcludeLabels)' {
    # Le pool du worker (Get-GitHubTask) appelait `--search "no:assignee -label:x
    # --limit 30"` : la fenêtre comptait les issues NI assignées NI exclues. Les
    # deux extensions du lot 8 restaurent cette parité côté module.

    It '-NoAssignee pousse assignee=none côté SERVEUR (l URL loguée en porte trace)' {
        $dir = Join-Path $script:TmpRoot ('gh-issues-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-GhIssuesShim -Dir $dir -ListJson $script:ListFixture
        try {
            $null = Invoke-WithShim $shim.Dir { Get-IssueSummary -Repo jsboige/roo-extensions -NoAssignee }
            (Get-CallLog $shim.Log) -match 'assignee=none' | Should -Not -BeNullOrEmpty
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }

        # Et l appel standard n ajoute JAMAIS le paramètre (le pool assignable
        # du reaper, lui, veut tout le monde).
        $dir2 = Join-Path $script:TmpRoot ('gh-issues-shim-' + [guid]::NewGuid().ToString('N'))
        $shim2 = New-GhIssuesShim -Dir $dir2 -ListJson $script:ListFixture
        try {
            $null = Invoke-WithShim $shim2.Dir { Get-IssueSummary -Repo jsboige/roo-extensions }
            @(Get-CallLog $shim2.Log) | Where-Object { $_ -match 'assignee=' } | Should -BeNullOrEmpty
        }
        finally { Remove-Item -Recurse -Force $dir2 -ErrorAction SilentlyContinue }
    }

    It 'ExcludeLabels vit DANS la boucle : MaxCount compte les NON-exclues (fenêtre pleine)' {
        # Même classe que la dérive #4641 (part de PRs) : en post-boucle, la fenêtre
        # MaxCount comptait des items exclus ENSUITE — un pool demandé à 80 sur une
        # page à 30 % de frozen ne rendait que 70 candidates réelles.
        # Page 1 : issues 1-70 (sans label) + 71-100 (frozen) = 100 bruts, page pleine.
        # Page 2 : issues 101-110, page courte -> arrêt. Attendu : 80 non-exclues,
        # pagination poursuivie (&page=2 dans le log).
        $mk = {
            param([int]$From, [int]$To, [string]$Label)
            $lines = foreach ($n in $From..$To) {
                $labels = if ($Label) { '[{"name": "' + $Label + '"}]' } else { '[]' }
                '{"number": ' + $n + ', "title": "t' + $n + '", "body": "", "state": "open", "url": "https://github.com/jsboige/roo-extensions/issues/' + $n + '", "updatedAt": "2026-11-09T10:00:00Z", "labels": ' + $labels + ', "assignees": [], "is_pr": false}'
            }
            ($lines -join "`n") + "`n"
        }
        $page1 = (& $mk 1 70 '') + (& $mk 71 100 'frozen')
        $page2 = & $mk 101 110 ''
        $dir = Join-Path $script:TmpRoot ('gh-issues-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-GhIssuesShim -Dir $dir -ListJson $page1 -ListPage2Json $page2
        try {
            $r = Invoke-WithShim $shim.Dir {
                Get-IssueSummary -Repo jsboige/roo-extensions -MaxCount 80 -ExcludeLabels @('frozen')
            }
            $r.Ok | Should -BeTrue
            # Avant le fix (filtre post-boucle) : 70. La fenêtre doit être pleine.
            @($r.Items).Count | Should -Be 80
            (@($r.Items) | Where-Object { $_.number -ge 71 -and $_.number -le 100 }).Count | Should -Be 0
            (@($r.Items) | Where-Object { $_.number -ge 101 }).Count | Should -Be 10
            # La pagination a bien continué après une page 1 pleine d exclues.
            (Get-CallLog $shim.Log) -match '&page=2' | Should -Not -BeNullOrEmpty
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }
}
