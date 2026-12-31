# gh-pull-requests-rest.Tests.ps1 — Pester 5 : contrat REST + sentinelle GraphQL
#
# Ce que ces tests prouvent (#4150 lots 2-3, doctrine #4604) :
#   1. la normalisation REST -> contrat historique : `state = closed` + `merged_at`
#      devient MERGED (c'est la forme que les 4 appelants comparaient déjà) ;
#   2. la SENTINELLE : un shim `gh` qui ÉCHOUE sur tout ce qui n'est pas `gh api`
#      (message « rate limit » GraphQL, exit 1) ne gêne pas la lecture — si une jambe
#      GraphQL subsistait, elle échouerait et le test rougirait ;
#   3. échec ≠ absence : un `gh api` en erreur rend Ok = $false (les appelants
#      conservent leur branche), pas un tableau vide ;
#   4. #3731 (review #4616 R2) : sous EAP=Stop en 5.1, le stderr d'un natif redirigé
#      est TERMINANT — le catch du helper contient la panne (Ok défini, pas de crash) ;
#   5. re-filtre `-Head` (review #4616 mineur) : le gh CLI peut manger le filtre
#      `head=` (substitution de placeholder sur le token « branch ») — la réponse est
#      re-filtrée sur ce qui a été demandé.
#   6. LOT 3 : Get-PullRequestDetail compose la forme « gh pr view --json » depuis
#      4 endpoints REST (PR, files, reviews, check-runs) — files[].path (REST:
#      filename), casse MAJUSCULE du rollup (REST: minuscule, mesuré #4620),
#      reviewDecision approximé des revues chronologiques — et tout échec d'appel
#      rend Ok = $false (un détail partiel ne doit jamais passer pour un CI green).
#   7. LOT 5 (review #4626 SHOULDs) : Get-CiRollupGate est une liste de PASSAGE
#      (SUCCESS/SKIPPED/NEUTRAL passent, toute autre conclusion COMPLETED est rouge
#      — STARTUP_FAILURE/STALE inclus), et review-bot consomme la même porte que
#      pr-review-and-merge, plus de classification CI inline.
#
# Portabilité (review #4616 R1) : ce fichier tourne sur les DEUX hôtes — powershell.exe
# 5.1 sur les sièges Windows, pwsh/ubuntu en CI (job `unit-pester`). Conséquences :
#   - chemins en slashes `/` (les backslashs ne sont pas des séparateurs sous POSIX :
#     `git -C "$PSScriptRoot\..\..\.."` crashe le BeforeAll en CI) ;
#   - [IO.Path]::GetTempPath() (pas $env:TEMP, non défini sous Linux) ;
#   - shim gh.ps1 sous Windows (#5211), script sh exécutable sous Linux.
#
# #5211 : le shim Windows est un gh.ps1 (pas de gh.cmd). Sous pwsh 7
# (`PSNativeCommandArgumentPassing=Windows`), `cmd.exe` RE-PARSE la ligne de
# commande d'un batch et COUPE au premier `&` de la query string AVANT de remplir
# `%*` : un gh.cmd ne reçoit jamais l'URL entière (mesuré ai-01 08/12). PowerShell
# résout gh.ps1 AVANT gh.cmd (ExternalScript) et un .ps1 reçoit $args TEL QUEL —
# l'URL avec ses `&` en UN argument. Le shim retire les guillemets LITTÉRAUX que
# le helper ajoute sous 5.1. Pour #3731, seul le chemin bruyant garde un gh.cmd
# sans URL : le test mesure le vrai comportement natif stderr sous PowerShell 5.1.
#
# Exécution : powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/gh-pull-requests-rest.Tests.ps1

BeforeAll {
    # Slashes POSIX : git les accepte sous Windows, ils sont natifs sous Linux.
    $script:RepoRoot = (git -C "$PSScriptRoot/../../.." rev-parse --show-toplevel).Trim()
    $script:Helper = Join-Path $script:RepoRoot 'scripts/common/gh-pull-requests.ps1'
    # $env:TEMP n'existe pas sous Linux ; GetTempPath() rend /tmp là-bas.
    $script:TmpRoot = [System.IO.Path]::GetTempPath()
    # PAS « IsWindows » : variable AUTOMATIQUE read-only en pwsh 7 (CI) — l'assigner
    # lève SessionStateUnauthorizedAccessException ; inexistante en 5.1, d'où le
    # vert local / rouge CI du premier push.
    $script:HostIsWindows = ($PSVersionTable.PSEdition -eq 'Desktop') -or ($PSVersionTable.Platform -eq 'Win32NT')

    # Shim gh : seul `gh api` répond ; tout le reste simule un 403 GraphQL.
    # Le log d'appels (1er argument seulement — jamais %*, qui casserait sur `|` du jq)
    # permet d'affirmer qu'aucune sous-commande GraphQL n'a été invoquée.
    function New-GhShim {
        param(
            [Parameter(Mandatory)][string]$Dir,
            [Parameter(Mandatory)][string]$Json,
            [int]$ExitCode = 0,
            # Émettre du stderr MÊME sur le chemin api (classe #3731) : sous 5.1 EAP=Stop,
            # le stderr d'un natif redirigé est terminant ; le catch du helper doit contenir.
            [switch]$NoisyStderr
        )
        New-Item -ItemType Directory -Path $Dir -Force | Out-Null
        $log = Join-Path $Dir 'calls.log'
        # `gh api --jq '.[] | {...}'` rend UN OBJET JSON PAR LIGNE, jamais un tableau :
        # le shim doit reproduire ce contrat, sinon il testerait une sortie que gh ne
        # produit pas (mesuré : un tableau d'une ligne était relu comme un objet unique
        # dont les champs étaient des tableaux).
        # Windows PowerShell 5.1 rend un tableau JSON comme UN SEUL objet de pipeline
        # (pas d'énumération) : on matérialise d'abord, sinon les deux PR sortent sur
        # une seule ligne et le helper les relit comme un objet unique.
        $parsed = ConvertFrom-Json -InputObject $Json
        $lines = @(foreach ($item in @($parsed)) { $item | ConvertTo-Json -Compress -Depth 5 })
        # Le JSON est REJOUÉ tel quel depuis un FICHIER (jamais echo/type, qui
        # casseraient sous cmd ; jamais un echo inline : parenthèses/guillemets).
        [System.IO.File]::WriteAllText((Join-Path $Dir 'out.json'), (($lines -join "`n") + "`n"), [System.Text.Encoding]::ASCII)
        if ($ExitCode -ne 0) { New-Item -ItemType File -Path (Join-Path $Dir 'exit.flag') -Force | Out-Null }
        if ($NoisyStderr) { New-Item -ItemType File -Path (Join-Path $Dir 'noisy.flag') -Force | Out-Null }
        if ($script:HostIsWindows) {
            if ($NoisyStderr) {
                $cmd = @('@echo off', ('type "{0}"' -f (Join-Path $Dir 'out.json')), 'echo warning: deprecation notice 1>&2', 'exit /b 0')
                [System.IO.File]::WriteAllText((Join-Path $Dir 'gh.cmd'), ($cmd -join "`r`n") + "`r`n", [System.Text.Encoding]::ASCII)
            }
            else {
                # #5211 : gh.ps1 PUR. $args arrive INTACT ; on sert out.json via
                # Get-Content (stdout fidèle), jamais via une commande cmd.
                $shim = @'
$ErrorActionPreference = 'Continue'
$dir = $PSScriptRoot
$log = Join-Path $dir 'calls.log'
$verb = if ($args.Count -gt 0) { "$($args[0])" } else { '' }
$url  = if ($args.Count -gt 1) { "$($args[1])" } else { '' }
if ($verb -ne 'api') {
    [IO.File]::AppendAllText($log, ($verb + [Environment]::NewLine))
    Write-Error 'GraphQL: API rate limit exceeded for user ID 999.'
    exit 1
}
$u = $url
if ($u.Length -ge 2 -and $u.StartsWith('"') -and $u.EndsWith('"')) { $u = $u.Substring(1, $u.Length - 2) }
[IO.File]::AppendAllText($log, ('api ' + $u + [Environment]::NewLine))
Get-Content -LiteralPath (Join-Path $dir 'out.json')
if (Test-Path (Join-Path $dir 'exit.flag')) { exit 1 }
exit 0
'@
                [System.IO.File]::WriteAllText((Join-Path $Dir 'gh.ps1'), $shim, [System.Text.UTF8Encoding]::new($false))
            }
        }
        else {
            # POSIX : script sh exécutable. Les lignes JSON n'y contiennent ni quote
            # simple ni backslash (fixtures contrôlées ci-dessous).
            $cmd = @(
                '#!/bin/sh',
                ('LOG=''{0}''' -f ($log -replace '\\', '/')),
                'if [ "$1" = "api" ]; then',
                '  printf ''%s\n'' "api $2" >> "$LOG"'
            )
            if ($NoisyStderr) { $cmd += '  echo ''warning: deprecation notice'' 1>&2' }
            $cmd += @($lines | ForEach-Object { '  printf ''%s\n'' ''' + $_ + '''' })
            $cmd += @(
                ('  exit {0}' -f $ExitCode),
                'else',
                '  printf ''%s\n'' "$1" >> "$LOG"',
                '  echo ''GraphQL: API rate limit exceeded for user ID 999.'' 1>&2',
                '  exit 1',
                'fi'
            )
            $ghPath = Join-Path $Dir 'gh'
            # LF purs, pas de CRLF final (Set-Content en ajoute un : sous dash,
            # `fi\r` n'est pas le mot-clé fi — fumé WSL, « Syntax error: expecting fi »).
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

    # Shim gh ROUTÉ (lot 3) : Get-PullRequestDetail fait 4 appels `gh api` DISTINCTS
    # (pulls/{n}, pulls/{n}/files, pulls/{n}/reviews, commits/{sha}/check-runs) — un
    # shim à réponse unique ne peut pas les servir. Celui-ci dispatch sur l'URL et
    # `type`/`cat` les FIXTURES (fichiers .json — jamais `echo`, qui casserait sur les
    # parenthèses des noms de check-runs type « build-and-test (20) »).
    # -FailRuns : la route check-runs échoue (exit 1) — pour le test fail-safe.
    # -FailAll : toutes les routes échouent — pour « échec ≠ absence ».
    # Tout ce qui n'est pas `gh api` simule un 403 GraphQL (sentinelle).
    function New-GhShimRouted {
        param(
            [Parameter(Mandatory)][string]$Dir,
            [Parameter(Mandatory)][string]$PrJson,
            [string]$FilesJson = '',
            [string]$ReviewsJson = '',
            [string]$RunsJson = '',
            [string]$ListPage1Json = '',
            [string]$ListPage2Json = '',
            [switch]$FailRuns,
            [int]$ExitCode = 0
        )
        New-Item -ItemType Directory -Path $Dir -Force | Out-Null
        $log = Join-Path $Dir 'calls.log'
        foreach ($pair in @(
            @{ f = 'pr.json'; c = $PrJson }, @{ f = 'files.json'; c = $FilesJson },
            @{ f = 'reviews.json'; c = $ReviewsJson }, @{ f = 'runs.json'; c = $RunsJson },
            @{ f = 'list-page1.json'; c = $ListPage1Json }, @{ f = 'list-page2.json'; c = $ListPage2Json }
        )) {
            [System.IO.File]::WriteAllText((Join-Path $Dir $pair.f), $pair.c, [System.Text.Encoding]::ASCII)
        }
        if ($FailRuns) { New-Item -ItemType File -Path (Join-Path $Dir 'fail-runs.flag') -Force | Out-Null }
        if ($ExitCode -ne 0) { New-Item -ItemType File -Path (Join-Path $Dir 'exit.flag') -Force | Out-Null }
        if ($script:HostIsWindows) {
            # #5211 : gh.ps1 PUR. Routage par URL sur $u (nue, sans guillemets).
            # Ordre : liste (pulls?) AVANT les sous-routes /files /reviews
            # /check-runs ; le détail pr.json en dernier recours. Log sans
            # guillemets (cohérent avec New-GhShim).
            $shim = @'
$ErrorActionPreference = 'Continue'
$dir = $PSScriptRoot
$log = Join-Path $dir 'calls.log'
$verb = if ($args.Count -gt 0) { "$($args[0])" } else { '' }
$url  = if ($args.Count -gt 1) { "$($args[1])" } else { '' }
if ($verb -ne 'api') {
    [IO.File]::AppendAllText($log, ($verb + [Environment]::NewLine))
    Write-Error 'GraphQL: API rate limit exceeded for user ID 999.'
    exit 1
}
$u = $url
if ($u.Length -ge 2 -and $u.StartsWith('"') -and $u.EndsWith('"')) { $u = $u.Substring(1, $u.Length - 2) }
[IO.File]::AppendAllText($log, ('api ' + $u + [Environment]::NewLine))
function Out-Json([string]$f) { Get-Content -LiteralPath (Join-Path $dir $f) }
$ec = 0
if (Test-Path (Join-Path $dir 'exit.flag')) { $ec = 1 }
if ($u -match 'pulls\?') {
    if ($u -match 'page=2') { Out-Json 'list-page2.json' } else { Out-Json 'list-page1.json' }
    exit 0
}
if ($u -match '/files')      { Out-Json 'files.json';   exit $ec }
if ($u -match '/reviews')    { Out-Json 'reviews.json'; exit $ec }
if ($u -match '/check-runs') {
    if (Test-Path (Join-Path $dir 'fail-runs.flag')) { exit 1 }
    Out-Json 'runs.json'; exit $ec
}
Out-Json 'pr.json'; exit $ec
'@
            [System.IO.File]::WriteAllText((Join-Path $Dir 'gh.ps1'), $shim, [System.Text.UTF8Encoding]::new($false))
        }
        else {
            $cmd = @(
                '#!/bin/sh',
                ('LOG=''{0}''' -f ($log -replace '\\', '/')),
                ('DIR=''{0}''' -f ($Dir -replace '\\', '/')),
                ('EXIT={0}' -f $ExitCode),
                'if [ "$1" = "api" ]; then',
                '  printf ''%s\n'' "api $2" >> "$LOG"',
                '  case "$2" in',
                '    */pulls"?"*"page=2"*) cat "$DIR/list-page2.json"; exit 0 ;;',
                '    */pulls"?"*) cat "$DIR/list-page1.json"; exit 0 ;;',
                '    */files*) cat "$DIR/files.json"; exit $EXIT ;;',
                '    */reviews*) cat "$DIR/reviews.json"; exit $EXIT ;;',
                '    */check-runs*) if [ -f "$DIR/fail-runs.flag" ]; then exit 1; fi; cat "$DIR/runs.json"; exit $EXIT ;;',
                '    *) cat "$DIR/pr.json"; exit $EXIT ;;',
                '  esac',
                'else',
                '  printf ''%s\n'' "$1" >> "$LOG"',
                '  echo ''GraphQL: API rate limit exceeded for user ID 999.'' 1>&2',
                '  exit 1',
                'fi'
            )
            $ghPath = Join-Path $Dir 'gh'
            [System.IO.File]::WriteAllText($ghPath, ($cmd -join "`n") + "`n", [System.Text.Encoding]::ASCII)
            & chmod +x $ghPath
        }
        return [pscustomobject]@{ Dir = $Dir; Log = $log }
    }

    function Get-CallLog {
        param([string]$Log)
        if (-not (Test-Path $Log)) { return @() }
        return @(Get-Content -Path $Log | Where-Object { $_ })
    }

    . $script:Helper
}

Describe 'Get-PullRequestSummary — normalisation REST (#4150)' {
    It 'closed + merged_at -> MERGED (le contrat des appelants est préservé)' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '[{"number":42,"state":"closed","merged_at":"2026-08-05T10:00:00Z","head_ref":"wt/merged"}]'
        try {
            $s = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestSummary -Repo jsboige/roo-extensions -Head wt/merged -MaxCount 1 }

            $s.Ok | Should -BeTrue
            $s.Items.Count | Should -Be 1
            $s.Items[0].State | Should -Be 'MERGED'
            $s.Items[0].Number | Should -Be 42
            $s.Items[0].HeadRefName | Should -Be 'wt/merged'
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'closed sans merged_at -> CLOSED ; open -> OPEN' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '[{"number":7,"state":"closed","merged_at":null,"head_ref":"wt/abandoned"},{"number":8,"state":"open","merged_at":null,"head_ref":"wt/wip"}]'
        try {
            $s = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestSummary -Repo jsboige/roo-extensions -State all }
            $s.Ok | Should -BeTrue
            ($s.Items | Where-Object { $_.Number -eq 7 }).State | Should -Be 'CLOSED'
            ($s.Items | Where-Object { $_.Number -eq 8 }).State | Should -Be 'OPEN'
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'SENTINELLE : un gh qui refuse toute sous-commande non-api ne bloque pas la lecture' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '[{"number":43,"state":"open","merged_at":null,"head_ref":"wt/open-pr"}]'
        try {
            $s = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestSummary -Repo jsboige/roo-extensions -Head wt/open-pr -MaxCount 1 }

            $s.Ok | Should -BeTrue
            $s.Items[0].State | Should -Be 'OPEN'
            # Preuve d'absence de jambe GraphQL : le shim échoue (exit 1) sur `pr list`,
            # `issue view`, `graphql` — chaque appel tracé commence par `api` et l'URL
            # est nue (review #4645 : sous pwsh POSIX, des guillemets littéraux font 404).
            $calls = Get-CallLog -Log $shim.Log
            $calls.Count | Should -BeGreaterThan 0
            @($calls | Where-Object { $_ -notmatch '^api ' }) | Should -BeNullOrEmpty
            @($calls | Where-Object { $_.Contains('"') }) | Should -BeNullOrEmpty
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'échec gh -> Ok = $false (fail-safe appelant), pas un tableau vide trompeur' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '{"message":"Server Error"}' -ExitCode 1
        try {
            $s = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestSummary -Repo jsboige/roo-extensions -Head wt/x -MaxCount 1 }

            $s.Ok | Should -BeFalse
            @($s.Items).Count | Should -Be 0
            $s.Error | Should -Match 'exit 1'
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It '#3731 : stderr non vide sous EAP=Stop est terminant en 5.1 — le catch rend Ok, jamais un crash (review #4616 R2)' {
        # Le chemin bruyant délègue à un gh.cmd SANS URL : c'est le vrai natif qui
        # déclenche NativeCommandError sous 5.1, pas une erreur PowerShell du shim.
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '[{"number":9,"state":"open","merged_at":null,"head_ref":"wt/noisy"}]' -NoisyStderr
        try {
            $s = Invoke-WithShim -ShimDir $shim.Dir {
                $ErrorActionPreference = 'Stop'
                Get-PullRequestSummary -Repo jsboige/roo-extensions -Head wt/noisy -MaxCount 1
            }
            ($s.Ok -is [bool]) | Should -BeTrue
            if ($PSVersionTable.PSEdition -ne 'Core') {
                $s.Ok | Should -BeFalse
            }
            elseif ($s.Ok) {
                $s.Items[0].Number | Should -Be 9
            }
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 're-filtre -Head : une réponse non filtrée (placeholder « branch » du gh CLI) ne rend PAS la PR d un tiers (review #4616 mineur)' {
        # Mesuré en review : head=jsboige:branch-foo rend des rows NON filtrés quand le
        # nom contient le token « branch ». Le shim simule exactement ça : on demande
        # wt/wanted, il rend branch-foo — le helper doit rendre ZÉRO item, pas la PR d'autrui.
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '[{"number":77,"state":"open","merged_at":null,"head_ref":"branch-foo"},{"number":78,"state":"closed","merged_at":"2026-08-05T10:00:00Z","head_ref":"other/branch-x"}]'
        try {
            $s = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestSummary -Repo jsboige/roo-extensions -Head wt/wanted -MaxCount 1 }

            $s.Ok | Should -BeTrue
            @($s.Items).Count | Should -Be 0
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

Describe 'Get-MergedPullRequestHeads (#4150)' {
    It 'ne retient que les mergées, une entrée par tête de branche' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '[{"number":42,"state":"closed","merged_at":"2026-08-05T10:00:00Z","head_ref":"wt/a"},{"number":9,"state":"closed","merged_at":null,"head_ref":"wt/b"}]'
        try {
            $r = Invoke-WithShim -ShimDir $shim.Dir { Get-MergedPullRequestHeads -Repo jsboige/roo-extensions }

            $r.Ok | Should -BeTrue
            $r.Map.ContainsKey('wt/a') | Should -BeTrue
            $r.Map['wt/a'] | Should -Be 42
            $r.Map.ContainsKey('wt/b') | Should -BeFalse
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'Heads porte le commit de CHAQUE PR mergée du même nom, Map garde la plus récente (#5400)' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '[{"number":50,"state":"closed","merged_at":"2026-09-05T10:00:00Z","head_ref":"wt/a","head_sha":"sha50"},{"number":45,"state":"closed","merged_at":null,"head_ref":"wt/a","head_sha":"sha45"},{"number":42,"state":"closed","merged_at":"2026-08-05T10:00:00Z","head_ref":"wt/a","head_sha":"sha42"}]'
        try {
            $r = Invoke-WithShim -ShimDir $shim.Dir { Get-MergedPullRequestHeads -Repo jsboige/roo-extensions }

            $r.Map['wt/a'] | Should -Be 50
            @($r.Heads.Keys) | Should -Be @('wt/a')
            (@($r.Heads['wt/a'] | ForEach-Object { "$($_.Number)=$($_.HeadSha)" }) -join ' ') | Should -Be '50=sha50 42=sha42'
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

Describe 'Aucune jambe GraphQL ne subsiste dans le lot (#4150)' {
    It 'les 4 consommateurs ne contiennent plus d appel `gh pr list` exécutable' {
        $root = $script:RepoRoot
        $targets = @(
            'scripts/claude/worktree-cleanup.ps1',
            'scripts/cleanup-orphan-branches.ps1',
            'scripts/scheduling/cleanup-orphan-branches.ps1',
            'scripts/git/triage-merged-branches.ps1'
        )
        foreach ($t in $targets) {
            $src = Get-Content (Join-Path $root $t) -Raw
            # Forme COMMANDE : commentaires de rationale admis, appel nu interdit.
            $src | Should -Not -Match '(?m)^\s*(\$[A-Za-z0-9_]+\s*=\s*)?&?\s*gh\s+pr\s+list'
        }
    }

    It 'lot 3 : review-bot / pr-review-and-merge / dashboard-listener ne contiennent plus d appel `gh pr list|view` / `gh issue view` exécutable' {
        $root = $script:RepoRoot
        $targets = @(
            'scripts/github/review-bot.ps1',
            'scripts/github/pr-review-and-merge.ps1',
            'scripts/dashboard-scheduler/dashboard-listener.ps1'
        )
        foreach ($t in $targets) {
            $src = Get-Content (Join-Path $root $t) -Raw
            # `gh pr diff` (REST-backed) et les mutations (pr review/comment/merge) restent
            # hors périmètre du recensement c.85 — seules les lectures GraphQL-burnantes.
            $src | Should -Not -Match '(?m)^\s*(\$[A-Za-z0-9_]+\s*=\s*)?&?\s*gh\s+(pr\s+(list|view)|issue\s+view)'
        }
    }
}

Describe 'Get-PullRequestDetail — composition REST (#4150 lot 3)' {
    BeforeAll {
        # Fixtures : une ligne JSON par item (contrat `gh api --jq` sans --slurp).
        # Casse REST volontairement minuscule (completed/success — mesuré sur #4620) :
        # la normalisation MAJUSCULE est précisément ce que ces tests vérifient.
        $script:PrJson = '{"number":101,"state":"open","merged":false,"title":"feat: add REST","body":"b","login":"alice","additions":10,"deletions":2,"mergeable":true,"head_ref":"wt/rest","head_sha":"abc123def","base_ref":"main","labels":["bug","approved"]}'
        $script:FilesJson = '{"path":"scripts/a.ps1","additions":5,"deletions":1}' + "`n" + '{"path":"scripts/b.ps1","additions":5,"deletions":1}'
        $script:RunsJson = '{"name":"build-and-test (20)","status":"completed","conclusion":"success"}' + "`n" + '{"name":"pending-check","status":"in_progress","conclusion":null}'
    }

    It 'rend la forme « gh pr view --json » : files[].path (REST: filename), rollup MAJUSCULE, reviewDecision composé' {
        $shim = New-GhShimRouted -Dir (Join-Path $script:TmpRoot ("ghshim3-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -PrJson $script:PrJson -FilesJson $script:FilesJson `
            -ReviewsJson ('{"state":"CHANGES_REQUESTED"}' + "`n" + '{"state":"APPROVED"}') `
            -RunsJson $script:RunsJson
        try {
            $d = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestDetail -Repo jsboige/roo-extensions -Number 101 }

            $d.Ok | Should -BeTrue
            $d.Item.State | Should -Be 'OPEN'
            $d.Item.Title | Should -Be 'feat: add REST'
            $d.Item.Author.login | Should -Be 'alice'
            $d.Item.Mergeable | Should -BeTrue
            $d.Item.Additions | Should -Be 10
            $d.Item.HeadSha | Should -Be 'abc123def'
            # files[].path — parité gh (REST appelle le champ `filename`)
            $d.Item.Files.Count | Should -Be 2
            $d.Item.Files[0].path | Should -Be 'scripts/a.ps1'
            $d.Item.Labels -contains 'bug' | Should -BeTrue
            # reviewDecision : dernière revue significative (CHANGES_REQUESTED puis APPROVED -> APPROVED)
            $d.Item.ReviewDecision | Should -Be 'APPROVED'
            # statusCheckRollup : casse REST minuscule -> MAJUSCULE (forme gh mesurée)
            $d.Item.StatusCheckRollup.Count | Should -Be 2
            $done = @($d.Item.StatusCheckRollup | Where-Object { $_.Name -eq 'build-and-test (20)' })[0]
            $done.Status | Should -Be 'COMPLETED'
            $done.Conclusion | Should -Be 'SUCCESS'
            $pending = @($d.Item.StatusCheckRollup | Where-Object { $_.Name -eq 'pending-check' })[0]
            $pending.Status | Should -Be 'IN_PROGRESS'
            $pending.Conclusion | Should -BeNullOrEmpty
            # SENTINELLE : le shim échoue (exit 1) sur toute sous-commande non-api ;
            # la moindre jambe GraphQL ferait échouer le fetch OU laisserait une trace.
            $calls = Get-CallLog -Log $shim.Log
            $calls.Count | Should -BeGreaterThan 0
            @($calls | Where-Object { $_ -notmatch '^api ' }) | Should -BeNullOrEmpty
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'closed + merged -> MERGED (même normalisation que la liste)' {
        $prMerged = $script:PrJson -replace '"state":"open","merged":false', '"state":"closed","merged":true'
        $shim = New-GhShimRouted -Dir (Join-Path $script:TmpRoot ("ghshim3-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -PrJson $prMerged -FilesJson $script:FilesJson -ReviewsJson '' -RunsJson $script:RunsJson
        try {
            $d = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestDetail -Repo jsboige/roo-extensions -Number 101 }
            $d.Ok | Should -BeTrue
            $d.Item.State | Should -Be 'MERGED'
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'zéro check-run -> StatusCheckRollup vide et Ok (le chemin « pas de CI » de review-bot survit)' {
        $shim = New-GhShimRouted -Dir (Join-Path $script:TmpRoot ("ghshim3-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -PrJson $script:PrJson -FilesJson $script:FilesJson -ReviewsJson '' -RunsJson ''
        try {
            $d = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestDetail -Repo jsboige/roo-extensions -Number 101 }
            $d.Ok | Should -BeTrue
            @($d.Item.StatusCheckRollup).Count | Should -Be 0
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'échec du fetch PR -> Ok = $false avec motif « pr: » (échec != absence)' {
        $shim = New-GhShimRouted -Dir (Join-Path $script:TmpRoot ("ghshim3-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -PrJson $script:PrJson -ExitCode 1
        try {
            $d = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestDetail -Repo jsboige/roo-extensions -Number 101 }
            $d.Ok | Should -BeFalse
            $d.Item | Should -BeNullOrEmpty
            $d.Error | Should -Match '^pr: '
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'échec SEUL des check-runs -> Ok = $false (un détail partiel ne doit pas servir de CI green)' {
        $shim = New-GhShimRouted -Dir (Join-Path $script:TmpRoot ("ghshim3-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -PrJson $script:PrJson -FilesJson $script:FilesJson -ReviewsJson '' -RunsJson $script:RunsJson -FailRuns
        try {
            $d = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestDetail -Repo jsboige/roo-extensions -Number 101 }
            $d.Ok | Should -BeFalse
            $d.Error | Should -Match 'check-runs'
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

Describe 'Get-PullRequestReviewDecision — approximation chronologique (#4150 lot 3)' {
    It 'CHANGES_REQUESTED puis APPROVED -> APPROVED' {
        $shim = New-GhShimRouted -Dir (Join-Path $script:TmpRoot ("ghshim3-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -PrJson '{}' -ReviewsJson ('{"state":"CHANGES_REQUESTED"}' + "`n" + '{"state":"APPROVED"}')
        try {
            $r = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestReviewDecision -Repo jsboige/roo-extensions -Number 101 }
            $r.Ok | Should -BeTrue
            $r.Decision | Should -Be 'APPROVED'
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'APPROVED puis CHANGES_REQUESTED -> CHANGES_REQUESTED (la revue bloquante reste la dernière)' {
        $shim = New-GhShimRouted -Dir (Join-Path $script:TmpRoot ("ghshim3-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -PrJson '{}' -ReviewsJson ('{"state":"APPROVED"}' + "`n" + '{"state":"CHANGES_REQUESTED"}')
        try {
            $r = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestReviewDecision -Repo jsboige/roo-extensions -Number 101 }
            $r.Decision | Should -Be 'CHANGES_REQUESTED'
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'APPROVED puis DISMISSED -> REVIEW_REQUIRED ; aucune revue -> REVIEW_REQUIRED' {
        $shim = New-GhShimRouted -Dir (Join-Path $script:TmpRoot ("ghshim3-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -PrJson '{}' -ReviewsJson ('{"state":"APPROVED"}' + "`n" + '{"state":"DISMISSED"}')
        try {
            $r = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestReviewDecision -Repo jsboige/roo-extensions -Number 101 }
            $r.Decision | Should -Be 'REVIEW_REQUIRED'
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
        $shim2 = New-GhShimRouted -Dir (Join-Path $script:TmpRoot ("ghshim3-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -PrJson '{}' -ReviewsJson ''
        try {
            $r2 = Invoke-WithShim -ShimDir $shim2.Dir { Get-PullRequestReviewDecision -Repo jsboige/roo-extensions -Number 101 }
            $r2.Ok | Should -BeTrue
            $r2.Decision | Should -Be 'REVIEW_REQUIRED'
        }
        finally { Remove-Item $shim2.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'échec du fetch revues -> Ok = $false (skip, pas de commentaire en double)' {
        $shim = New-GhShimRouted -Dir (Join-Path $script:TmpRoot ("ghshim3-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -PrJson '{}' -ReviewsJson '{}' -ExitCode 1
        try {
            $r = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestReviewDecision -Repo jsboige/roo-extensions -Number 101 }
            $r.Ok | Should -BeFalse
            $r.Error | Should -Match 'reviews'
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

Describe 'Get-PullRequestSummary — extensions lot 3 (title / author / labels)' {
    It 'les items portent Title, AuthorLogin et Labels (noms) pour review-bot' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '[{"number":11,"state":"open","merged_at":null,"head_ref":"wt/x","title":"docs: test","login":"bob","labels":["bug","security"]}]'
        try {
            $s = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestSummary -Repo jsboige/roo-extensions -State open }
            $s.Ok | Should -BeTrue
            $s.Items[0].Title | Should -Be 'docs: test'
            $s.Items[0].AuthorLogin | Should -Be 'bob'
            @($s.Items[0].Labels).Count | Should -Be 2
            $s.Items[0].Labels -contains 'security' | Should -BeTrue
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

Describe 'Get-CiRollupGate — porte CI check-run (#4150 lot 4a)' {
    BeforeAll {
        # Forme exacte de ConvertFrom-RestCheckRun (Name/Status/Conclusion MAJUSCULES).
        $script:Run = {
            param($Name, $Status, $Conclusion)
            $c = $null
            if ($Conclusion) { $c = $Conclusion }
            [pscustomobject]@{ Name = $Name; Status = $Status; Conclusion = $c }
        }
    }

    It 'un rouge (COMPLETED + FAILURE) BLOQUE le merge — régression lot 4a' {
        $checks = @(
            & $script:Run 'build-and-test (unit)'   'COMPLETED' 'SUCCESS'
            & $script:Run 'build-and-test (pester)' 'COMPLETED' 'FAILURE'
        )
        $gate = Get-CiRollupGate -Checks $checks
        @($gate.Failed).Count   | Should -Be 1
        @($gate.Pending).Count  | Should -Be 0
        $gate.Failed[0].Name | Should -Be 'build-and-test (pester)'
    }

    It 'un check in_progress BLOQUE (pending, pas failed)' {
        $checks = @(& $script:Run 'build-and-test (unit)' 'IN_PROGRESS' $null)
        $gate = Get-CiRollupGate -Checks $checks
        @($gate.Pending).Count | Should -Be 1
        @($gate.Failed).Count  | Should -Be 0
    }

    It 'QUEUED et COMPLETED-sans-conclusion sont pending ; TIMED_OUT/ACTION_REQUIRED/CANCELLED sont failed (fail-closed)' {
        $checks = @(
            & $script:Run 'a' 'QUEUED'    $null
            & $script:Run 'b' 'COMPLETED' $null
            & $script:Run 'c' 'COMPLETED' 'TIMED_OUT'
            & $script:Run 'd' 'COMPLETED' 'ACTION_REQUIRED'
            & $script:Run 'e' 'COMPLETED' 'CANCELLED'
        )
        $gate = Get-CiRollupGate -Checks $checks
        @($gate.Pending).Count | Should -Be 2
        @($gate.Failed).Count  | Should -Be 3
    }

    It 'liste de PASSAGE (lot 5, review #4626 SHOULD 1) : une conclusion inconnue (STARTUP_FAILURE/STALE) est rouge — elle passait pour green sous la liste de blocage' {
        $checks = @(
            & $script:Run 'workflow-start' 'COMPLETED' 'STARTUP_FAILURE'
            & $script:Run 'stale-run'      'COMPLETED' 'STALE'
        )
        $gate = Get-CiRollupGate -Checks $checks
        @($gate.Failed).Count   | Should -Be 2
        @($gate.Pending).Count  | Should -Be 0
        $gate.Failed[0].Name | Should -Be 'workflow-start'
    }

    It 'tout vert (SUCCESS/SKIPPED/NEUTRAL) -> porte OUVERTE (aucun pending, aucun failed)' {
        $checks = @(
            & $script:Run 'a' 'COMPLETED' 'SUCCESS'
            & $script:Run 'b' 'COMPLETED' 'SKIPPED'
            & $script:Run 'c' 'COMPLETED' 'NEUTRAL'
        )
        $gate = Get-CiRollupGate -Checks $checks
        @($gate.Pending).Count | Should -Be 0
        @($gate.Failed).Count  | Should -Be 0
    }

    It 'vocabulaire commit-status legacy (EXPECTED/ERROR sur .status) toujours couvert' {
        $checks = @(
            & $script:Run 'legacy-status' 'EXPECTED' $null
            & $script:Run 'legacy-error'  'ERROR'    $null
        )
        $gate = Get-CiRollupGate -Checks $checks
        @($gate.Failed).Count | Should -Be 2
    }

    It 'rollup vide -> porte OUVERTE (chemin « pas de CI » de review-bot inchangé)' {
        $gate = Get-CiRollupGate -Checks @()
        @($gate.Pending).Count | Should -Be 0
        @($gate.Failed).Count  | Should -Be 0
    }

    It 'sentinelle : la porte de pr-review-and-merge passe bien par Get-CiRollupGate' {
        $pram = Get-Content (Join-Path $script:RepoRoot 'scripts/github/pr-review-and-merge.ps1') -Raw
        $pram | Should -Match 'Get-CiRollupGate'
        # L'ancien vocabulaire legacy seul (sans le helper) ne doit plus piloter la porte.
        $pram | Should -Not -Match '\$ciPending\s*=\s*\$ciChecks\s*\|\s*Where-Object'
        $pram | Should -Not -Match '\$ciFailed\s*=\s*\$ciChecks\s*\|\s*Where-Object'
    }

    It 'sentinelle : review-bot passe par Get-CiRollupGate (lot 5, review #4626 SHOULD 2) — plus de classification CI inline' {
        $bot = Get-Content (Join-Path $script:RepoRoot 'scripts/github/review-bot.ps1') -Raw
        $bot | Should -Match 'Get-CiRollupGate'
        $bot | Should -Not -Match '\$ciPending\s*=\s*\$ciChecks\s*\|\s*Where-Object'
        $bot | Should -Not -Match '\$ciFailed\s*=\s*\$ciChecks\s*\|\s*Where-Object'
    }

    It 'trou b (APPROVE #4628) : un statut INCONNU non-COMPLETED est ROUGE — il passait vert sous la liste pending-only' {
        $checks = @(& $script:Run 'future-run' 'SOMETHING_NEW' $null)
        $gate = Get-CiRollupGate -Checks $checks
        @($gate.Failed).Count  | Should -Be 1
        @($gate.Pending).Count | Should -Be 0
    }

    It 'trou b : les statuts connus restent classés comme avant (non-régression du durcissement)' {
        $checks = @(
            & $script:Run 'q' 'QUEUED'      $null
            & $script:Run 'p' 'IN_PROGRESS' $null
            & $script:Run 's' 'COMPLETED'   'SUCCESS'
        )
        $gate = Get-CiRollupGate -Checks $checks
        @($gate.Pending).Count | Should -Be 2
        @($gate.Failed).Count  | Should -Be 0
    }

    It 'trou a (APPROVE #4628) : pr-review-and-merge exige au moins un run du profil CI — un ensemble vide ne passe plus pour « CI passed »' {
        $pram = Get-Content (Join-Path $script:RepoRoot 'scripts/github/pr-review-and-merge.ps1') -Raw
        $pram | Should -Match '\$ciChecks\.Count -eq 0'
        $pram | Should -Match 'cannot certify CI \(empty set is not green\)'
        # Le bloc vide est AVANT le verdict « CI passed » (ancre ASCII : console 5.1).
        $pram | Should -Match '(?s)\$ciChecks\.Count -eq 0.*?CI passed'
    }

    It 'trou a : review-bot signale un rollup sans run du profil CI (WARN, non bloquant — le bot audite, ne merge pas)' {
        $bot = Get-Content (Join-Path $script:RepoRoot 'scripts/github/review-bot.ps1') -Raw
        $bot | Should -Match 'CI not certified'
        $bot | Should -Match 'Get-CiCheckProfile'
    }

    It 'lot 6 (INFO ai-01) : la liste des statuts pending n existe plus qu en UN endroit dans Get-CiRollupGate' {
        $src = Get-Content (Join-Path $script:RepoRoot 'scripts/common/gh-pull-requests.ps1') -Raw
        # Une seule source : les deux clauses ($pending / $failed) consomment $pendingStatuses.
        $src | Should -Match '\$pendingStatuses\s*=\s*@\('
        $src | Should -Match '\$_\.Status -in \$pendingStatuses'
        $src | Should -Match '\$_\.Status -notin \$knownStatuses'
        # La liste littérale des 5 statuts pending n'apparaît plus qu'UNE fois
        # (la définition $pendingStatuses) — plus dans les clauses du corps.
        $literalHits = [regex]::Matches($src, "'QUEUED',\s*'IN_PROGRESS',\s*'PENDING',\s*'WAITING',\s*'REQUESTED'")
        $literalHits.Count | Should -Be 1
    }

    It 'lot 6 (INFO ai-01) : un rollup TOTALEMENT vide = CI not certified (plus « proceeding without CI gate »)' {
        $bot = Get-Content (Join-Path $script:RepoRoot 'scripts/github/review-bot.ps1') -Raw
        $bot | Should -Not -Match 'proceeding without CI gate'
        $bot | Should -Match 'no CI check-runs at all'
        $bot | Should -Match 'CI not certified \(empty rollup\)'
    }
}

Describe 'Get-CiCheckProfile — profil CI par dépôt (#4150 garde sous-dépôt)' {
    # Reproduction du refus dry-run ms#1806 : le profil parent (« build-and-test »)
    # appliqué au sous-dépôt rendait un ensemble VIDE alors que 7 jobs étaient verts.
    BeforeAll {
        # Forme EXACTE du rollup ms#1806 (head 24d2ddac, mesuré REST 19/11).
        $script:SubmoduleJobs = @(
            'test (jupyter-mcp-server)', 'test (jinavigator-server)',
            'roo-state-manager', 'lint (jupyter-mcp-server)',
            'lint (jinavigator-server)', 'docs', 'test-sk-agent'
        )
        $script:NewCiCheck = {
            param($Name, $Status = 'COMPLETED', $Conclusion = 'SUCCESS')
            [pscustomobject]@{ Name = $Name; Status = $Status; Conclusion = $Conclusion }
        }
    }

    It 'parent : jsboige/roo-extensions -> profil build-and-test SANS Required (comportement inchangé)' {
        $p = Get-CiCheckProfile -Repo 'jsboige/roo-extensions'
        $p.Ok    | Should -BeTrue
        $p.Label | Should -Be 'build-and-test'
        'build-and-test (20)' | Should -Match $p.Pattern
        'build-and-test'      | Should -Match $p.Pattern
        # Pas de complétude exigée au parent : un seul run du profil reste sa règle.
        $p.Required | Should -BeNullOrEmpty
        $oneRun = @(& $script:NewCiCheck -Name 'build-and-test (20)')
        @(Get-CiMissingRequiredChecks -Profile $p -Checks $oneRun).Count | Should -Be 0
    }

    It 'sous-dépôt : jsboige/jsboige-mcp-servers -> profil build/test/lint (les 7 jobs réels)' {
        $p = Get-CiCheckProfile -Repo 'jsboige/jsboige-mcp-servers'
        $p.Ok | Should -BeTrue
        $selected = @($script:SubmoduleJobs | Where-Object { $_ -match $p.Pattern })
        $selected.Count | Should -Be 7
        # Un job « build-and-test » n'existe PAS au sous-dépôt : l'ancien motif dur
        # rendait 0 run -> refus. Le nouveau motif les sélectionne TOUS.
        'build-and-test' | Should -Not -Match $p.Pattern
        # Les 7 jobs inconditionnels exacts sont exigés au grand complet (#4838 review).
        @($p.Required).Count | Should -Be 7
        @(Compare-Object -ReferenceObject $script:SubmoduleJobs -DifferenceObject @($p.Required)).Count |
            Should -Be 0
    }

    It '#4838 témoin COMPLET VERT : 0 manquant, porte classification ouverte' {
        $p = Get-CiCheckProfile -Repo 'jsboige/jsboige-mcp-servers'
        $checks = @($script:SubmoduleJobs | ForEach-Object { & $script:NewCiCheck -Name $_ })
        @(Get-CiMissingRequiredChecks -Profile $p -Checks $checks).Count | Should -Be 0
        $gate = Get-CiRollupGate -Checks $checks
        @($gate.Pending).Count | Should -Be 0
        @($gate.Failed).Count  | Should -Be 0
    }

    It '#4838 témoin INCOMPLET « docs seul » : classification verte, complétude refuse (6 manquants)' {
        $p = Get-CiCheckProfile -Repo 'jsboige/jsboige-mcp-servers'
        $checks = @(& $script:NewCiCheck -Name 'docs')
        $gate = Get-CiRollupGate -Checks $checks
        # Le défaut mesuré : la classification seule voit 1 run vert et 0 rouge.
        @($gate.Pending).Count | Should -Be 0
        @($gate.Failed).Count  | Should -Be 0
        # La complétude est ce qui refuse le rollup partiel.
        $missing = @(Get-CiMissingRequiredChecks -Profile $p -Checks $checks)
        $missing.Count | Should -Be 6
        $missing -contains 'test-sk-agent' | Should -BeTrue
    }

    It '#4838 témoin INCOMPLET « un job manquant » : exactement le nom absent, porte seule verte' {
        $p = Get-CiCheckProfile -Repo 'jsboige/jsboige-mcp-servers'
        $names = @($script:SubmoduleJobs | Where-Object { $_ -ne 'test-sk-agent' })
        $checks = @($names | ForEach-Object { & $script:NewCiCheck -Name $_ })
        $gate = Get-CiRollupGate -Checks $checks
        @($gate.Pending).Count | Should -Be 0
        @($gate.Failed).Count  | Should -Be 0
        $missing = @(Get-CiMissingRequiredChecks -Profile $p -Checks $checks)
        $missing.Count | Should -Be 1
        $missing[0]   | Should -Be 'test-sk-agent'
    }

    It -TestCases @(
        @{ Conclusion = 'FAILURE' }
        @{ Conclusion = 'CANCELLED' }
    ) '#4838 témoin COMPLET ROUGE/ANNULÉ : 0 manquant, classification refuse (<Conclusion>)' {
        param($Conclusion)
        $p = Get-CiCheckProfile -Repo 'jsboige/jsboige-mcp-servers'
        $checks = @(
            $script:SubmoduleJobs | ForEach-Object {
                $c = if ($_ -eq 'test-sk-agent') { $Conclusion } else { 'SUCCESS' }
                & $script:NewCiCheck -Name $_ -Conclusion $c
            }
        )
        @(Get-CiMissingRequiredChecks -Profile $p -Checks $checks).Count | Should -Be 0
        $gate = Get-CiRollupGate -Checks $checks
        @($gate.Failed).Count  | Should -Be 1
        @($gate.Pending).Count | Should -Be 0
        $gate.Failed[0].Name   | Should -Be 'test-sk-agent'
    }

    It 'dépôt INCONNU : refus fail-closed (Ok = $false), jamais de repli parent muet' {
        $p = Get-CiCheckProfile -Repo 'someone/unknown-repo'
        $p.Ok      | Should -BeFalse
        $p.Pattern | Should -BeNullOrEmpty
        $p.Required | Should -BeNullOrEmpty
    }

    It 'le motif est insensible à la casse du dépôt (ToLowerInvariant)' {
        $p = Get-CiCheckProfile -Repo 'JSBOIGE/Roo-Extensions'
        $p.Ok | Should -BeTrue
    }

    It 'sentinelle : pr-review-and-merge et review-bot passent par Get-CiCheckProfile (plus de motif build-and-test en dur)' {
        $pram = Get-Content (Join-Path $script:RepoRoot 'scripts/github/pr-review-and-merge.ps1') -Raw
        $bot  = Get-Content (Join-Path $script:RepoRoot 'scripts/github/review-bot.ps1') -Raw
        foreach ($src in @($pram, $bot)) {
            $src | Should -Match 'Get-CiCheckProfile'
            # Le filtre dur `-match "build-and-test"` ne pilote plus la sélection.
            $src | Should -Not -Match '\-match\s+"build-and-test"'
        }
    }

    It '#4838 intégration : la porte de fusion consomme la complétude AVANT « CI passed » (sans échappatoire -Force)' {
        $pram = Get-Content (Join-Path $script:RepoRoot 'scripts/github/pr-review-and-merge.ps1') -Raw
        $pram | Should -Match 'Get-CiMissingRequiredChecks'
        $pram | Should -Match 'partial rollup does not certify CI'
        # Le bloc incomplet précède le verdict vert, comme le bloc vide du parent.
        $pram | Should -Match '(?s)Get-CiMissingRequiredChecks.*?CI passed'
        # Extraire le bloc incomplet réel : il exit 1 sans proposer -Force.
        $block = [regex]::Match($pram, '(?s)\$ciMissing\s*=\s*Get-CiMissingRequiredChecks.*?exit 1').Value
        $block | Should -Not -BeNullOrEmpty
        $block | Should -Match 'exit 1'
        $block | Should -Not -Match '-Force'
        # Le bot auditeur nomme aussi le rollup incomplet (WARN, il ne merge pas).
        $bot = Get-Content (Join-Path $script:RepoRoot 'scripts/github/review-bot.ps1') -Raw
        $bot | Should -Match 'Get-CiMissingRequiredChecks'
        $bot | Should -Match 'CI not certified \(incomplete .* rollup'
    }
}

Describe 'Get-PullRequestSummary — pagination du re-filtre Head (#4645)' {
    BeforeAll {
        function New-HeadPaginationShim {
            param([Parameter(Mandatory)][string]$Dir)
            $page1 = (1..100 | ForEach-Object {
                [pscustomobject]@{ number = $_; state = 'open'; merged_at = $null; head_ref = "wt/other-$_" } |
                    ConvertTo-Json -Compress
            }) -join "`n"
            $page2 = [pscustomobject]@{ number = 101; state = 'open'; merged_at = $null; head_ref = 'wt/target' } |
                ConvertTo-Json -Compress
            return New-GhShimRouted -Dir $Dir -PrJson '{}' -ListPage1Json $page1 -ListPage2Json $page2
        }
    }

    It 'trouve une PR de branche au-delà des 100 premières, puis re-filtre la réponse' {
        $shim = New-HeadPaginationShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8)))
        try {
            $s = Invoke-WithShim -ShimDir $shim.Dir {
                Get-PullRequestSummary -Repo jsboige/roo-extensions -State open -Head wt/target -MaxCount 0
            }
            $s.Ok | Should -BeTrue
            @($s.Items).Count | Should -Be 1
            $s.Items[0].HeadRefName | Should -Be 'wt/target'
            @(Get-CallLog -Log $shim.Log).Count | Should -Be 2
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'l audit des branches à supprimer ne borne pas ce scan à la première page' {
        $src = Get-Content (Join-Path $script:RepoRoot 'scripts/maintenance/audit-parasite.ps1') -Raw
        $src | Should -Match 'Get-PullRequestSummary[^\r\n]*-Head \$branch -MaxCount 0'
    }
}

Describe 'Get-PullRequestSummary — extensions lot 8 (#4150 : worker hors GraphQL)' {
    It 'transmet l URL nue sous PowerShell, sans guillemets littéraux (review #4645 point 1)' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '[{"number":101,"state":"open","merged_at":null,"head_ref":"fix/101"}]'
        try {
            $s = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestSummary -Repo jsboige/roo-extensions -State open }
            $s.Ok | Should -BeTrue
            $calls = @(Get-CallLog -Log $shim.Log)
            $calls[0] | Should -Match '^api repos/jsboige/roo-extensions/pulls\?state=open&'
            $calls[0] | Should -Not -Match '"'
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'transmet aussi l URL nue au détail REST (Invoke-GhApiJson)' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '{"reviewers":[],"head_sha":"abc"}'
        try {
            $r = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestReviewState -Repo jsboige/roo-extensions -Number 4641 }
            $r.Ok | Should -BeTrue
            @(Get-CallLog -Log $shim.Log)[0] | Should -BeExactly 'api repos/jsboige/roo-extensions/pulls/4641'
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    # Url/CreatedAt (toujours rendus), IncludeBody (opt-in), CreatedSince (cutoff
    # de pagination created desc), Get-PullRequestReviewState (les deux anciennes
    # jambes `gh pr view` du worker en UN appel).

    It 'rend Url et CreatedAt — CreatedAt en chaîne ISO seconde-précision (parité ConvertTo-IsoString, review #4641 point b)' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '[{"number":101,"state":"open","merged_at":null,"head_ref":"fix/101","title":"t","login":"u","labels":[],"url":"https://example.test/pr/101","created_at":"2026-09-10T12:05:00Z"}]'
        try {
            $s = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestSummary -Repo jsboige/roo-extensions -State open }
            $s.Ok | Should -BeTrue
            $s.Items[0].Url | Should -Be 'https://example.test/pr/101'
            # pwsh 7.4+ coerce l'ISO en [datetime] au ConvertFrom-Json ; 5.1 garde la
            # chaîne — le contrat du module est STRING, les deux hôtes rendent la même forme.
            ($s.Items[0].CreatedAt -is [string]) | Should -BeTrue
            $s.Items[0].CreatedAt | Should -Be '2026-09-10T12:05:00Z'
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'le body n est demandé (jq) et mappé (converter) QUE sous -IncludeBody' {
        # Le shim ne filtre pas par jq : il rend la fixture TELLE QUE le jq l aurait
        # rendue. Deux fixtures, donc : sans body (appel standard — le jq ne le
        # sélectionne pas) et avec body (appel -IncludeBody).
        $shimNoBody = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '[{"number":102,"state":"open","merged_at":null,"head_ref":"fix/102","title":"t","login":"u","labels":[],"url":"https://example.test/pr/102","created_at":"2026-09-10T12:06:00Z"}]'
        $shimWithBody = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '[{"number":102,"state":"open","merged_at":null,"head_ref":"fix/102","title":"t","login":"u","labels":[],"url":"https://example.test/pr/102","created_at":"2026-09-10T12:06:00Z","body":"Refs #3560"}]'
        try {
            # Appel STANDARD : la réponse (filtre jq appliqué) ne contient pas body —
            # la propriété rendue est vide, les listings ne paient pas de bodies.
            $s = Invoke-WithShim -ShimDir $shimNoBody.Dir { Get-PullRequestSummary -Repo jsboige/roo-extensions -State open }
            $s.Ok | Should -BeTrue
            $s.Items[0].Body | Should -BeNullOrEmpty

            # Appel -IncludeBody : le jq sélectionne body, le converter le mappe —
            # la réconciliation d artefacts du worker matche `#N in:title,body`.
            $s2 = Invoke-WithShim -ShimDir $shimWithBody.Dir { Get-PullRequestSummary -Repo jsboige/roo-extensions -State open -IncludeBody }
            $s2.Ok | Should -BeTrue
            $s2.Items[0].Body | Should -Be 'Refs #3560'
        }
        finally {
            Remove-Item $shimNoBody.Dir -Recurse -Force -ErrorAction SilentlyContinue
            Remove-Item $shimWithBody.Dir -Recurse -Force -ErrorAction SilentlyContinue
        }

        # Pin de l OPT-IN (le shim ne peut pas simuler le filtrage jq) : le body
        # n entre dans l expression jq que sous le switch — sans ce pin, un
        # `body: .body` inconditionnel resterait vert aux tests tout en faisant
        # payer des bodies multi-KB à chaque listing de la flotte.
        $moduleSource = Get-Content $script:Helper -Raw
        # Single-quoted (les $ sont LITTÉRAUX ici) ; les ' internes doublées.
        ($moduleSource -match 'if \(\$IncludeBody\) \{ \$jq \+= '', body: \.body'' \}') | Should -BeTrue
    }

    It 'CreatedSince écarte les PR plus vieilles que le cutoff (parité created:>= du search d origine)' {
        # Tri created desc dans la page (contrat REST sort=created&direction=desc) :
        # la PR 10:00 est plus vieille que le cutoff 12:00 — elle n est ni rendue,
        # ni ne peut être suivie de quoi que ce soit de plus récent.
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '[{"number":202,"state":"open","merged_at":null,"head_ref":"fix/newer","title":"t","login":"u","labels":[],"url":"https://example.test/pr/202","created_at":"2026-09-10T12:06:00Z"},{"number":201,"state":"open","merged_at":null,"head_ref":"fix/new","title":"t","login":"u","labels":[],"url":"https://example.test/pr/201","created_at":"2026-09-10T12:05:00Z"},{"number":99,"state":"open","merged_at":null,"head_ref":"fix/old","title":"t","login":"u","labels":[],"url":"https://example.test/pr/99","created_at":"2026-09-10T10:00:00Z"}]'
        try {
            $s = Invoke-WithShim -ShimDir $shim.Dir {
                Get-PullRequestSummary -Repo jsboige/roo-extensions -State all -CreatedSince ([datetime]'2026-09-10T12:00:00Z')
            }
            $s.Ok | Should -BeTrue
            @($s.Items).Count | Should -Be 2
            @($s.Items | Where-Object { $_.Number -eq 99 }) | Should -BeNullOrEmpty
            # Inclusion stricte : une PR CRÉÉE exactement au cutoff passe (created:>= est inclusif).
            $s2 = Invoke-WithShim -ShimDir $shim.Dir {
                Get-PullRequestSummary -Repo jsboige/roo-extensions -State all -CreatedSince ([datetime]'2026-09-10T12:05:00Z')
            }
            @($s2.Items).Count | Should -Be 2
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

Describe 'Get-PullRequestReviewState — lot 8 (reviewRequests + headRefOid en un appel)' {
    It 'rend les reviewers demandés et la SHA de tête (les deux anciennes jambes gh pr view du worker)' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '{"reviewers":["alice","bob"],"head_sha":"87460acb11111111111111111111111111111111"}'
        try {
            $r = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestReviewState -Repo jsboige/roo-extensions -Number 4641 }
            $r.Ok | Should -BeTrue
            @($r.ReviewerLogins).Count | Should -Be 2
            $r.ReviewerLogins -contains 'alice' | Should -BeTrue
            $r.HeadSha | Should -Be '87460acb11111111111111111111111111111111'
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'zéro reviewer demandé = tableau vide, pas null (le caller teste le Count)' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '{"reviewers":[],"head_sha":"abc"}'
        try {
            $r = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestReviewState -Repo jsboige/roo-extensions -Number 7 }
            $r.Ok | Should -BeTrue
            @($r.ReviewerLogins).Count | Should -Be 0
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'échec gh -> Ok = $false (fail-safe : Request-StaleReview return sans POST)' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '{"message":"Not Found"}' -ExitCode 1
        try {
            $r = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestReviewState -Repo jsboige/roo-extensions -Number 404 }
            $r.Ok | Should -BeFalse
            $r.HeadSha | Should -BeNullOrEmpty
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

Describe 'StrictMode : les appelants stricts lisent un jq partiel (#4150 lot 7b)' {
    It 'ConvertFrom-RestPullRequest supporte un objet partiel sous Set-StrictMode -Version Latest' {
        # audit-worktrees-fleet.ps1 hérite `Set-StrictMode -Version Latest` de
        # worktree-classify.ps1 : une lecture de propriété ABSENTE y LÈVE, et le
        # catch de Get-PullRequestIndex avalait l'erreur -> index vide, audit
        # silencieusement dégradé (mesuré au dry-run lot 7b : 0 branche alors que
        # le même listing rendait 498 hors contexte strict). Le convertisseur
        # normalise désormais les champs optionnels avant lecture ; ce pin tient
        # la classe pour tout futur jq partiel (détail 5 champs, listing sans
        # -IncludeBody).
        . $script:Helper
        Set-StrictMode -Version Latest
        try {
            $partial = '{"number":4644,"state":"open","merged_at":null,"head_ref":"wt/x","head_sha":"75f874fc5a1bd0e248780ba0874465344b82bacd"}' | ConvertFrom-Json
            $pr = ConvertFrom-RestPullRequest -Raw $partial
            $pr.Number | Should -Be 4644
            $pr.State | Should -Be 'OPEN'
            $pr.HeadSha | Should -Be '75f874fc5a1bd0e248780ba0874465344b82bacd'
            $pr.Body | Should -BeNullOrEmpty
            $pr.Title | Should -BeNullOrEmpty
        }
        finally { Set-StrictMode -Off }
    }
}

Describe 'Get-MergeGateVerdict — gates requises sur la tête d''une PR (#5579)' {
    # #5579 : les quatre gates du parent (ci, secret-scan, lane-signature,
    # pr-negation-autoclose) n'avaient pas de check-run sur une PR empilée ; ce garde
    # les exige sur la tête avant fusion. Noms mesurés sur rx#5469 (f1fa6b292).
    # Revue ai-01 (21/12) : la garde classe aussi Status/Conclusion — la présence seule
    # ne certifie rien (gitleaks FAILURE, lane-signature IN_PROGRESS passaient).
    # Revue 6433551996 (21/12) : le rollup REST rend un run par check suite — seul le
    # run le plus récent par Name est classé (id, sinon started_at, sinon ordre).
    BeforeAll {
        $script:GateRun = {
            param($Name, $Status = 'COMPLETED', $Conclusion = 'SUCCESS', $Id = $null, $StartedAt = $null)
            [pscustomobject]@{ Name = $Name; Status = $Status; Conclusion = $Conclusion; Id = $Id; StartedAt = $StartedAt }
        }
        $script:AllGates = @('build-and-test (20)', 'build-and-test (22)', 'gitleaks', 'lane-signature', 'guard')
        # #5695 : les autres jobs de ci.yml, verts. Les tests ci-dessous portent sur les
        # quatre gates de #5579 ; ils ajoutent ces jobs pour ne pas les voir absents.
        $script:OtherCiJobs = @('changes', 'check-submodule-pointer', 'monitoring-tests', 'scheduling-harness',
            'scheduling-rotate-harness', 'marshall-scripts-pester', 'marshall-scripts-pester-2', 'unit-pester', 'sk-agent-inventory', 'pester-census')
        $script:OtherCi = @($script:OtherCiJobs | ForEach-Object { & $script:GateRun $_ })
    }

    It 'les quatre gates présentes et vertes -> aucune absente, aucune en attente, aucune en échec' {
        $checks = @($script:AllGates | ForEach-Object { & $script:GateRun $_ })
        $v = Get-MergeGateVerdict -Repo 'jsboige/roo-extensions' -Checks @($checks + $script:OtherCi)
        $v.Declared | Should -BeTrue
        @($v.Missing).Count | Should -Be 0
        @($v.Pending).Count | Should -Be 0
        @($v.Failed).Count | Should -Be 0
    }

    It 'tête sans aucun gate (sync seul) -> les quatre manquent' {
        $checks = @(& $script:GateRun 'sync')
        $v = Get-MergeGateVerdict -Repo 'jsboige/roo-extensions' -Checks @($checks + $script:OtherCi)
        @($v.Missing).Count | Should -Be 4
        $joined = @($v.Missing) -join ' | '
        $joined | Should -Match 'ci \(build-and-test\)'
        $joined | Should -Match 'secret-scan \(gitleaks\)'
        $joined | Should -Match 'lane-signature'
        $joined | Should -Match 'pr-negation-autoclose \(guard\)'
        @($v.Failed).Count | Should -Be 0
    }

    It 'un seul gate absent -> seul son libellé manque' {
        $names = @('build-and-test (20)', 'gitleaks', 'guard')
        $checks = @($names | ForEach-Object { & $script:GateRun $_ })
        $v = Get-MergeGateVerdict -Repo 'jsboige/roo-extensions' -Checks @($checks + $script:OtherCi)
        @($v.Missing).Count | Should -Be 1
        $v.Missing[0] | Should -Be 'lane-signature'
    }

    It 'rollup vide -> toutes les gates manquent (aucune n''a tourné)' {
        $v = Get-MergeGateVerdict -Repo 'jsboige/roo-extensions' -Checks @()
        @($v.Missing).Count | Should -Be (4 + $script:OtherCiJobs.Count)
    }

    # #5695 : la porte ne lisait que build-and-test ; un autre job de ci.yml pouvait être
    # rouge, en attente ou absent sans arrêter la fusion.
    It 'job <Job> de ci.yml : rouge -> Failed, sauté -> Failed, en cours -> Pending, absent -> Missing (#5695)' -ForEach @(
        @{ Job = 'changes' }, @{ Job = 'check-submodule-pointer' }, @{ Job = 'monitoring-tests' },
        @{ Job = 'scheduling-harness' }, @{ Job = 'scheduling-rotate-harness' }, @{ Job = 'marshall-scripts-pester' },
        @{ Job = 'marshall-scripts-pester-2' }, @{ Job = 'unit-pester' }, @{ Job = 'sk-agent-inventory' }, @{ Job = 'pester-census' }
    ) {
        $rest = @($script:AllGates | ForEach-Object { & $script:GateRun $_ }) +
                @($script:OtherCi | Where-Object { $_.Name -ne $Job })
        $repo = 'jsboige/roo-extensions'
        (Get-MergeGateVerdict -Repo $repo -Checks @($rest + (& $script:GateRun $Job 'COMPLETED' 'FAILURE'))).Failed |
            Should -Be "ci ($Job) [COMPLETED/FAILURE]"
        (Get-MergeGateVerdict -Repo $repo -Checks @($rest + (& $script:GateRun $Job 'COMPLETED' 'SKIPPED'))).Failed |
            Should -Be "ci ($Job) [COMPLETED/SKIPPED]"
        (Get-MergeGateVerdict -Repo $repo -Checks @($rest + (& $script:GateRun $Job 'IN_PROGRESS' $null))).Pending |
            Should -Be "ci ($Job) [IN_PROGRESS]"
        (Get-MergeGateVerdict -Repo $repo -Checks $rest).Missing | Should -Be "ci ($Job)"
    }

    It 'build-and-test sauté en entier (un seul run, sans matrice) et le reste vert -> la gate passe (#5695)' {
        $checks = @(& $script:GateRun 'build-and-test' 'COMPLETED' 'SKIPPED') + @(& $script:GateRun 'gitleaks') +
                  @(& $script:GateRun 'lane-signature') + @(& $script:GateRun 'guard')
        $v = Get-MergeGateVerdict -Repo 'jsboige/roo-extensions' -Checks @($checks + $script:OtherCi)
        @($v.Missing + $v.Pending + $v.Failed).Count | Should -Be 0
    }

    It 'les gates « ci (...) » sont exactement les jobs de ci.yml (#5695)' {
        # Un job ajouté à ci.yml sans être déclaré ici ne serait lu par personne.
        $yml = (Get-Content (Join-Path $script:RepoRoot '.github/workflows/ci.yml') -Raw) -replace "`r`n", "`n"
        $jobs = @([regex]::Matches($yml.Substring($yml.IndexOf("`njobs:`n")), '(?m)^  ([A-Za-z0-9_-]+):\s*$') |
            ForEach-Object { $_.Groups[1].Value })
        $jobs.Count | Should -BeGreaterThan 5
        $gates = @((Get-MergeGateVerdict -Repo 'jsboige/roo-extensions' -Checks @()).Missing |
            ForEach-Object { if ($_ -match '^ci \((.+)\)$') { $Matches[1] } })
        ($gates | Sort-Object) -join ',' | Should -Be (($jobs | Sort-Object) -join ',')
    }

    It 'sous-dépôt : pas de liste déclarée -> listes vides (comportement inchangé)' {
        $v = Get-MergeGateVerdict -Repo 'jsboige/jsboige-mcp-servers' -Checks @()
        $v.Declared | Should -BeFalse
        @($v.Missing).Count | Should -Be 0
        @($v.Pending).Count | Should -Be 0
        @($v.Failed).Count | Should -Be 0
    }

    It 'un gate en échec (gitleaks FAILURE) -> Failed, libellé et conclusion nommés' {
        $checks = @($script:AllGates | ForEach-Object {
            if ($_ -eq 'gitleaks') { & $script:GateRun $_ 'COMPLETED' 'FAILURE' } else { & $script:GateRun $_ }
        })
        $v = Get-MergeGateVerdict -Repo 'jsboige/roo-extensions' -Checks @($checks + $script:OtherCi)
        @($v.Missing).Count | Should -Be 0
        @($v.Pending).Count | Should -Be 0
        @($v.Failed).Count | Should -Be 1
        $v.Failed[0] | Should -Be 'secret-scan (gitleaks) [COMPLETED/FAILURE]'
    }

    It 'un gate encore en cours (lane-signature IN_PROGRESS) -> Pending, pas Failed' {
        $checks = @($script:AllGates | ForEach-Object {
            if ($_ -eq 'lane-signature') { & $script:GateRun $_ 'IN_PROGRESS' $null } else { & $script:GateRun $_ }
        })
        $v = Get-MergeGateVerdict -Repo 'jsboige/roo-extensions' -Checks @($checks + $script:OtherCi)
        @($v.Missing).Count | Should -Be 0
        @($v.Failed).Count | Should -Be 0
        @($v.Pending).Count | Should -Be 1
        $v.Pending[0] | Should -Be 'lane-signature [IN_PROGRESS]'
    }

    It 'un gate SKIPPED (gitleaks, lane-signature) -> Failed (non vérifié) ; build-and-test SKIPPED reste toléré' {
        $checks = @($script:AllGates | ForEach-Object {
            if ($_ -eq 'gitleaks' -or $_ -eq 'lane-signature') { & $script:GateRun $_ 'COMPLETED' 'SKIPPED' } else { & $script:GateRun $_ }
        })
        $v = Get-MergeGateVerdict -Repo 'jsboige/roo-extensions' -Checks @($checks + $script:OtherCi)
        @($v.Failed).Count | Should -Be 2
        $joined = @($v.Failed) -join ' | '
        $joined | Should -Match 'secret-scan \(gitleaks\) \[COMPLETED/SKIPPED\]'
        $joined | Should -Match 'lane-signature \[COMPLETED/SKIPPED\]'

        # Le CI matricé garde la liste de passage de Get-CiRollupGate (#4150 lot 5).
        $ciSkip = @(& $script:GateRun 'build-and-test (20)' 'COMPLETED' 'SKIPPED') +
                  @(& $script:GateRun 'gitleaks') + @(& $script:GateRun 'lane-signature') + @(& $script:GateRun 'guard')
        $v2 = Get-MergeGateVerdict -Repo 'jsboige/roo-extensions' -Checks @($ciSkip + $script:OtherCi)
        @($v2.Failed).Count | Should -Be 0
    }

    It 'CANCELLED, TIMED_OUT, conclusion inconnue et statut inconnu -> Failed' {
        $checks = @(& $script:GateRun 'build-and-test (20)') +
                  @(& $script:GateRun 'gitleaks' 'COMPLETED' 'CANCELLED') +
                  @(& $script:GateRun 'lane-signature' 'COMPLETED' 'TIMED_OUT') +
                  @(& $script:GateRun 'guard' 'COMPLETED' 'STARTUP_FAILURE')
        $v = Get-MergeGateVerdict -Repo 'jsboige/roo-extensions' -Checks @($checks + $script:OtherCi)
        @($v.Failed).Count | Should -Be 3
        $joined = @($v.Failed) -join ' | '
        $joined | Should -Match 'gitleaks.*CANCELLED'
        $joined | Should -Match 'lane-signature.*TIMED_OUT'
        $joined | Should -Match 'guard.*STARTUP_FAILURE'

        $odd = @(& $script:GateRun 'build-and-test (20)') + @(& $script:GateRun 'gitleaks' 'WEIRD_STATUS' 'SUCCESS') +
               @(& $script:GateRun 'lane-signature') + @(& $script:GateRun 'guard')
        $v2 = Get-MergeGateVerdict -Repo 'jsboige/roo-extensions' -Checks @($odd + $script:OtherCi)
        @($v2.Failed).Count | Should -Be 1
        $v2.Failed[0] | Should -Match 'gitleaks.*WEIRD_STATUS'
    }

    # Revue ai-01 6433551996 : le rollup REST rend un run par check suite. Un `edited`
    # laisse l'ancien run à côté du nouveau, même Name (mesuré sur rx#5582 : `guard`
    # COMPLETED/CANCELLED de la suite retirée + `guard` SUCCESS du run courant).
    It 'runs homonymes — CANCELLED puis SUCCESS (id croissant) : la gate passe' {
        $checks = @(& $script:GateRun 'build-and-test (20)') + @(& $script:GateRun 'build-and-test (22)') +
                  @(& $script:GateRun 'gitleaks') + @(& $script:GateRun 'lane-signature') +
                  @(& $script:GateRun 'guard' 'COMPLETED' 'CANCELLED' -Id 101) +
                  @(& $script:GateRun 'guard' 'COMPLETED' 'SUCCESS' -Id 102)
        $v = Get-MergeGateVerdict -Repo 'jsboige/roo-extensions' -Checks @($checks + $script:OtherCi)
        @($v.Missing).Count | Should -Be 0
        @($v.Pending).Count | Should -Be 0
        @($v.Failed).Count  | Should -Be 0
    }

    It 'runs homonymes — SUCCESS puis FAILURE : la gate échoue sur le run le plus récent' {
        $checks = @(& $script:GateRun 'build-and-test (20)') + @(& $script:GateRun 'build-and-test (22)') +
                  @(& $script:GateRun 'gitleaks') + @(& $script:GateRun 'lane-signature') +
                  @(& $script:GateRun 'guard' 'COMPLETED' 'SUCCESS' -Id 201) +
                  @(& $script:GateRun 'guard' 'COMPLETED' 'FAILURE' -Id 202)
        $v = Get-MergeGateVerdict -Repo 'jsboige/roo-extensions' -Checks @($checks + $script:OtherCi)
        @($v.Failed).Count | Should -Be 1
        $v.Failed[0] | Should -Be 'pr-negation-autoclose (guard) [COMPLETED/FAILURE]'
    }

    It 'runs homonymes — SUCCESS puis QUEUED : Pending (l''ancien vert ne couvre pas le re-run en attente)' {
        $checks = @(& $script:GateRun 'build-and-test (20)') + @(& $script:GateRun 'build-and-test (22)') +
                  @(& $script:GateRun 'gitleaks') + @(& $script:GateRun 'lane-signature') +
                  @(& $script:GateRun 'guard' 'COMPLETED' 'SUCCESS' -Id 301) +
                  @(& $script:GateRun 'guard' 'QUEUED' $null -Id 302)
        $v = Get-MergeGateVerdict -Repo 'jsboige/roo-extensions' -Checks @($checks + $script:OtherCi)
        @($v.Failed).Count | Should -Be 0
        @($v.Pending).Count | Should -Be 1
        $v.Pending[0] | Should -Be 'pr-negation-autoclose (guard) [QUEUED]'
    }

    It 'run CANCELLED seul (sans plus récent) : Failed (fail-closed)' {
        $checks = @(& $script:GateRun 'build-and-test (20)') + @(& $script:GateRun 'build-and-test (22)') +
                  @(& $script:GateRun 'gitleaks') + @(& $script:GateRun 'lane-signature') +
                  @(& $script:GateRun 'guard' 'COMPLETED' 'CANCELLED' -Id 401)
        $v = Get-MergeGateVerdict -Repo 'jsboige/roo-extensions' -Checks @($checks + $script:OtherCi)
        @($v.Failed).Count | Should -Be 1
        $v.Failed[0] | Should -Be 'pr-negation-autoclose (guard) [COMPLETED/CANCELLED]'
    }

    It 'runs homonymes sans id : started_at départage (CANCELLED 00:40Z puis SUCCESS 00:50Z -> passe)' {
        $checks = @(& $script:GateRun 'build-and-test (20)') + @(& $script:GateRun 'build-and-test (22)') +
                  @(& $script:GateRun 'gitleaks') + @(& $script:GateRun 'lane-signature') +
                  @(& $script:GateRun 'guard' 'COMPLETED' 'CANCELLED' -StartedAt '2026-12-21T00:40:00Z') +
                  @(& $script:GateRun 'guard' 'COMPLETED' 'SUCCESS' -StartedAt '2026-12-21T00:50:00Z')
        $v = Get-MergeGateVerdict -Repo 'jsboige/roo-extensions' -Checks @($checks + $script:OtherCi)
        @($v.Failed).Count | Should -Be 0
        @($v.Pending).Count | Should -Be 0
    }

    It 'sentinelle : pr-review-and-merge passe par Get-MergeGateVerdict et refuse une base hors main' {
        $pram = Get-Content (Join-Path $script:RepoRoot 'scripts/github/pr-review-and-merge.ps1') -Raw
        $pram | Should -Match 'Get-MergeGateVerdict'
        $pram | Should -Match 'GateVerdict\.Failed'
        $pram | Should -Match "BaseRefName.*-ne 'main'"
    }
}

Describe 'Get-PullRequestsBasedOn — PR ouvertes empilées sur une base (#5563)' {
    # #5563 : rx#5466 fusionnée avec --delete-branch a fermé rx#5534, qui la prenait pour
    # base (20/12 : fermée en 2 s, sans fusion ; réouverture refusée). pr-review-and-merge
    # lit cette liste avant `gh pr merge --delete-branch` et refuse tant qu'elle n'est pas
    # vide. Ce que ces tests fixent : forme du module (ConvertFrom-RestPullRequest),
    # re-filtre sur la base ET l'état ouvert (gh peut manger un filtre de query string,
    # review #4616), échec ≠ absence, nom encodé (#5321), pagination au-delà de 100 lignes.

    It 'rend les PR ouvertes dont la base est la branche, sous la forme du module' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '[{"number":5578,"state":"open","merged_at":null,"head_ref":"wt/5564-census-followups","base_ref":"wt/5564-search-census"}]'
        try {
            $s = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestsBasedOn -Repo jsboige/roo-extensions -Base 'wt/5564-search-census' }
            $s.Ok | Should -BeTrue
            @($s.Items).Count | Should -Be 1
            $s.Items[0].Number | Should -Be 5578
            $s.Items[0].HeadRefName | Should -Be 'wt/5564-census-followups'
            $s.Items[0].State | Should -Be 'OPEN'
            # Forme encodée (le `/` devient %2F) ; state=open et pagination explicites.
            $calls = @(Get-CallLog -Log $shim.Log)
            $calls.Count | Should -Be 1
            $calls[0] | Should -BeExactly 'api repos/jsboige/roo-extensions/pulls?base=wt%2F5564-search-census&state=open&per_page=100&page=1'
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 're-filtre sur la base et l''état ouvert : une autre base ou une PR fermée n''est pas empilée' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '[{"number":1,"state":"open","merged_at":null,"head_ref":"wt/a","base_ref":"wt/other"},{"number":2,"state":"closed","merged_at":"2026-12-20T10:00:00Z","head_ref":"wt/b","base_ref":"wt/wanted"},{"number":3,"state":"closed","merged_at":null,"head_ref":"wt/c","base_ref":"wt/wanted"},{"number":4,"state":"open","merged_at":null,"head_ref":"wt/d","base_ref":"wt/wanted"}]'
        try {
            $s = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestsBasedOn -Repo jsboige/roo-extensions -Base 'wt/wanted' }
            $s.Ok | Should -BeTrue
            @($s.Items).Count | Should -Be 1
            $s.Items[0].Number | Should -Be 4
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'liste vide = ensemble VIDE mesuré (Ok, zéro item), pas un échec' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) -Json '[]'
        try {
            $s = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestsBasedOn -Repo jsboige/roo-extensions -Base 'wt/none' }
            $s.Ok | Should -BeTrue
            @($s.Items).Count | Should -Be 0
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'échec ≠ absence : un gh api en erreur rend Ok = $false avec le motif' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) `
            -Json '{"message":"Server Error"}' -ExitCode 1
        try {
            $s = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestsBasedOn -Repo jsboige/roo-extensions -Base 'wt/x' }
            $s.Ok | Should -BeFalse
            @($s.Items).Count | Should -Be 0
            $s.Error | Should -Match 'exit 1'
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'encode le nom de branche dans la query string : # et % nus cassent l''URL (#5321)' {
        $shim = New-GhShim -Dir (Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))) -Json '[]'
        try {
            $s = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestsBasedOn -Repo jsboige/roo-extensions -Base 'wt/100%pct#7' }
            $s.Ok | Should -BeTrue
            $call = @(Get-CallLog -Log $shim.Log)[0]
            $call | Should -Match 'base=wt%2F100%25pct%237&'
            $call | Should -Not -Match '[#]'
        }
        finally { Remove-Item $shim.Dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'pagine : une PR empilée au-delà des 100 premières lignes est lue' {
        $dir = Join-Path $script:TmpRoot ("ghshim-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
        $page1 = (1..100 | ForEach-Object {
            [pscustomobject]@{ number = $_; state = 'open'; merged_at = $null; head_ref = "wt/other-$_"; base_ref = "wt/other-base-$_" } | ConvertTo-Json -Compress
        }) -join "`n"
        $page2 = [pscustomobject]@{ number = 101; state = 'open'; merged_at = $null; head_ref = 'wt/stacked'; base_ref = 'wt/target' } | ConvertTo-Json -Compress
        $shim = New-GhShimRouted -Dir $dir -PrJson '{}' -ListPage1Json $page1 -ListPage2Json $page2
        try {
            $s = Invoke-WithShim -ShimDir $shim.Dir { Get-PullRequestsBasedOn -Repo jsboige/roo-extensions -Base 'wt/target' }
            $s.Ok | Should -BeTrue
            @($s.Items).Count | Should -Be 1
            $s.Items[0].Number | Should -Be 101
            @(Get-CallLog -Log $shim.Log).Count | Should -Be 2
        }
        finally { Remove-Item $dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'sentinelle : pr-review-and-merge lit cette liste, avant le tier-gate et avant gh pr merge (#5563)' {
        $pram = Get-Content (Join-Path $script:RepoRoot 'scripts/github/pr-review-and-merge.ps1') -Raw
        $pram | Should -Match 'Get-PullRequestsBasedOn'
        $pram | Should -Match 'STACKED-ABOVE'
        # La seconde lecture est dans le bloc de fusion, avant l'appel gh pr merge.
        ([regex]::Match($pram, '(?s)\[Step 5\] Merging PR.*?Assert-NothingStackedAbove -HeadRef.*?gh pr merge \$PrNumber --repo \$Repo --squash --delete-branch')).Success | Should -BeTrue
        # La première précède le tier-gate : visible en dry-run, sur tout tier. (Un APPEL,
        # pas la définition de la fonction, qui est aussi au-dessus.)
        $first = $pram.IndexOf('Assert-NothingStackedAbove -HeadRef')
        $tier = $pram.IndexOf('[Tier Gate]')
        $first | Should -BeGreaterThan 0
        $first | Should -BeLessThan $tier
    }
}
