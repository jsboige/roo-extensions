# worker-gh-rest.Tests.ps1 — Pester 5 : câblage REST du worker (#4150 lot 8)
#
# Ce que ces tests prouvent : les 5 jambes converties du worker
# (start-claude-worker.ps1) passent bien par les modules REST — pas seulement
# le code PINNÉ l'affirme, le COMPORTEMENT le montre. Les fonctions sont
# extraites du worker par AST (le script de 5 700 lignes n'est jamais exécuté),
# les modules réels (gh-issues.ps1, gh-pull-requests.ps1) sont dot-sourcés, et
# `gh` est un shim PATH routé par URL — même harness que gh-issues-rest.
#
#   * Test-IssueAlreadyProcessed — fenêtre -Last 5, fail-safe Ok=false = $false ;
#   * Test-GitHubIssueLock — fenêtre -Last 3, unknown-age = locked ;
#   * Test-UserApproval — tous les bodies, TaskId sans issue = zéro appel gh ;
#   * Test-GitHubDecision — détail + commentaires, reprise sur CLOSED ;
#   * Request-StaleReview — reviewRequests+headRefOid en UN appel module,
#     skip si reviewers en attente, jamais de sous-commande GraphQL (sentinelle
#     du log : tout est `gh api`).
#
# Portabilité : les DEUX hôtes (powershell.exe 5.1 sièges, pwsh/ubuntu CI job
# `unit-pester`) — slashes `/`, [IO.Path]::GetTempPath(), shim gh.ps1 PUR sous
# Windows (#5211) / script sh exécutable ailleurs.
#
# #5211 : gh.ps1. Sous pwsh 7, cmd.exe RE-PARSE la ligne d'un batch et coupe
# au `&` de la query string (URL perdue) ; PowerShell résout gh.ps1 AVANT gh.cmd
# et un .ps1 reçoit $args TEL QUEL (URL intacte). Le shim retire les guillemets
# LITTÉRAUX ajoutés par le helper sous 5.1. Request-StaleReview avec des reviewers
# EN ATTENTE n'atteint jamais le `cmd /c "gh api -X POST …"` (skip préalable), et
# ses fixtures par défaut (reviews.json = []) ne produisent jamais de reviewer
# stale : aucun appel cmd.exe n'est donc émis, aucun gh.cmd n'est nécessaire.
#
# Exécution : powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/worker-gh-rest.Tests.ps1

BeforeAll {
    $script:RepoRoot = (git -C "$PSScriptRoot/../../.." rev-parse --show-toplevel).Trim()
    $script:WorkerPath = Join-Path $script:RepoRoot 'scripts/scheduling/start-claude-worker.ps1'
    $script:TmpRoot = [System.IO.Path]::GetTempPath()
    # PAS « IsWindows » : variable AUTOMATIQUE read-only en pwsh 7 (CI).
    $script:HostIsWindows = ($PSVersionTable.PSEdition -eq 'Desktop') -or ($PSVersionTable.Platform -eq 'Win32NT')

    # ---- Extraction AST : les fonctions converties, sans exécuter le worker ----
    $errors = $null
    $tokens = $null
    $script:Ast = [System.Management.Automation.Language.Parser]::ParseFile($script:WorkerPath, [ref]$tokens, [ref]$errors)
    $script:ParseErrors = @($errors)

    # Write-Log : stub AVANT le chargeur (#5519) -- les fonctions chargees
    # journalisent, pas le test ; le chargeur voit le stub comme appele couvert.
    function Write-Log { param($Message, $Level) }

    # Chargeur partage (#5519) : remplace le chargement nom par nom -- il echoue
    # ICI, au BeforeAll, si une fonction chargee appelle une fonction du worker ni
    # chargee ni stubbee (l'ancien mode cassait en silence une fois fusionne :
    # rx#5478 24/2, rx#5465 51/5). Get-WaitStateIssueNumber (#4953) :
    # Test-GitHubDecision le consulte quand ni le TaskId ni le waitFor ne portent
    # de "#" -- la forme "github-N" du worker.
    $script:WorkerFns = . (Join-Path $PSScriptRoot 'Import-WorkerFunctions.ps1') -WorkerScriptPath $script:WorkerPath -Name @('ConvertTo-UtcDateTime', 'Test-IssueAlreadyProcessed', 'Test-GitHubIssueLock', 'Get-WaitStateIssueNumber', 'Test-UserApproval', 'Test-GitHubDecision', 'Get-StaleReviewers', 'Request-StaleReview')

    # ---- Modules réels : c est le câblage qu on teste, pas les modules ----
    . (Join-Path $script:RepoRoot 'scripts/common/gh-issues.ps1')
    . (Join-Path $script:RepoRoot 'scripts/common/gh-pull-requests.ps1')

    # ---- Shim gh routé par URL (copie du harness gh-issues-rest.Tests.ps1) ----
    function New-WorkerGhShim {
        param(
            [Parameter(Mandatory)][string]$Dir,
            [string]$ListJson = '',
            [string]$DetailJson = '',
            [string]$CommentsJson = ''
        )
        New-Item -ItemType Directory -Path $Dir -Force | Out-Null
        $log = Join-Path $Dir 'calls.log'
        if ($script:HostIsWindows) {
            # #5211 : gh.ps1. Routage par URL sur $u (nue).
            # Jambes Request-StaleReview : user, commits/<sha>, pulls/N/reviews.
            # Log sans guillemets (cohérent avec les autres shims REST).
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
if ($u -match '/comments')  { Out-Json 'comments.json'; exit 0 }
if ($u -match '/commits/')  { Out-Json 'commit.json';   exit 0 }
if ($u -match '/reviews')   { Out-Json 'reviews.json';  exit 0 }
if ($u -eq 'user')          { Out-Json 'user.json';     exit 0 }
if ($u -match '/issues\?')  { Out-Json 'list.json';     exit 0 }
Out-Json 'detail.json'; exit 0
'@
            [System.IO.File]::WriteAllText((Join-Path $Dir 'gh.ps1'), $shim, [System.Text.UTF8Encoding]::new($false))
        }
        else {
            # `?` cité dans le case POSIX (glob sinon — review #4641 point a).
            # user / commits routés comme sous Windows : sinon les 2 jambes de
            # Request-StaleReview recevaient detail.json (JSON brut au lieu
            # d'une date / d'un login) — mesuré CI unit-pester : Expected 4, got 1.
            $cmd = @(
                '#!/bin/sh',
                ('LOG=''{0}''' -f ($log -replace '\\', '/')),
                ('DIR=''{0}''' -f ($Dir -replace '\\', '/')),
                'if [ "$1" = "api" ]; then',
                '  printf ''%s\n'' "api $2" >> "$LOG"',
                '  case "$2" in',
                '    */comments*) cat "$DIR/comments.json"; exit 0 ;;',
                '    */commits/*) cat "$DIR/commit.json"; exit 0 ;;',
                '    */reviews) cat "$DIR/reviews.json"; exit 0 ;;',
                '    user) cat "$DIR/user.json"; exit 0 ;;',
                '    */issues/*) cat "$DIR/detail.json"; exit 0 ;;',
                '    */issues"?"*) cat "$DIR/list.json"; exit 0 ;;',
                '    *) cat "$DIR/detail.json"; exit 0 ;;',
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
        # Réponses par défaut des jambes Request-StaleReview (lot 8) : une date
        # ISO pour commits/<sha> (jq du worker : .commit.committer.date), un
        # login pour user. Un test peut les écraser via les paramètres.
        $pairs = @(@{ f = 'list.json'; c = $ListJson }, @{ f = 'detail.json'; c = $DetailJson }, @{ f = 'comments.json'; c = $CommentsJson },
                   @{ f = 'commit.json'; c = ('{"commit":{"committer":{"date":"2026-11-10T00:00:00Z"}}}' + "`n") },
                   @{ f = 'reviews.json'; c = ('[]' + "`n") },
                   @{ f = 'user.json'; c = ('{"login":"tester"}' + "`n") })
        foreach ($pair in $pairs) {
            [System.IO.File]::WriteAllText((Join-Path $Dir $pair.f), $pair.c, [System.Text.Encoding]::ASCII)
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

    # Fixture commentaire — createdAt runtime-relatif (les gardes vivent sur
    # l âge réel : < 6h CLAIMED, < 24h BLOCKED, < 30min LOCK).
    # -Compress OBLIGATOIRE : le ConvertTo-Json de PS 5.1 WRAPPE les chaînes
    # >80 caractères sur plusieurs lignes (mesuré : le body CLAIMED de 52+ chars
    # arrivait en deux lignes, cassant le contrat une-ligne-par-objet du module).
    function New-CommentJson {
        param([string[]]$Bodies, [object[]]$AgesUtc)
        $lines = for ($i = 0; $i -lt $Bodies.Count; $i++) {
            $ts = ((Get-Date).ToUniversalTime().Add([timespan]$AgesUtc[$i])).ToString('yyyy-MM-ddTHH:mm:ssZ')
            '{"author": {"login": "someone"}, "body": ' + ($Bodies[$i] | ConvertTo-Json -Compress) + ', "createdAt": "' + $ts + '"}'
        }
        ($lines -join "`n") + "`n"
    }
}

Describe 'Worker REST wiring — préambule' {
    It 'start-claude-worker.ps1 parse sans erreur (5 700+ lignes, PS 5.1 et pwsh)' {
        $script:ParseErrors.Count | Should -Be 0
    }
}

Describe 'Test-IssueAlreadyProcessed (lot 8 : Get-IssueComments + fenêtre -Last 5)' {
    # PIÈGE Pester 6 : « <...> » dans un NOM de test est un template -TestCases
    # (Pester.psm1:1272 l évalue via ScriptBlock::Create — «< 6h ->» y devient
    # une sous-expression «$ ...» -> CommandNotFoundException «$», AVANT le corps
    # du test, donc incatchable). Aucun chevron ouvrant dans les noms ici.

    It 'CLAIMED by claude de moins de 6h -> $true (skip, ne pas re-traiter)' {
        $json = New-CommentJson @('[CLAIMED] by claude on myia-po-2028:roo-extensions') @([timespan]::FromHours(-2))
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -CommentsJson $json
        try {
            $r = Invoke-WithShim $shim.Dir { Test-IssueAlreadyProcessed -IssueNumber 3560 }
            $r | Should -BeTrue
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'BLOCKED de moins de 24h -> $true ; CLAIMED de plus de 6h sans marqueur -> $false' {
        $blocked = New-CommentJson @('[BLOCKED] awaiting user input') @([timespan]::FromHours(-3))
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -CommentsJson $blocked
        try {
            Invoke-WithShim $shim.Dir { Test-IssueAlreadyProcessed -IssueNumber 1 } | Should -BeTrue
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }

        $stale = New-CommentJson @('[CLAIMED] by claude on myia-po-2028:roo-extensions') @([timespan]::FromHours(-10))
        $dir2 = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim2 = New-WorkerGhShim -Dir $dir2 -CommentsJson $stale
        try {
            Invoke-WithShim $shim2.Dir { Test-IssueAlreadyProcessed -IssueNumber 2 } | Should -BeFalse
        }
        finally { Remove-Item -Recurse -Force $dir2 -ErrorAction SilentlyContinue }
    }

    It 'la fenêtre est bien -Last 5 : un marqueur PLUS VIEUX que la fenêtre n est PAS vu' {
        # L API commentaires rend l ordre chronologique (plus vieux en premier) ;
        # -Last 5 = les 5 PLUS RÉCENTS. Le CLAIMED en PREMIÈRE position (le plus
        # vieux des 6) tombe hors fenêtre : l ancien jq [-5:] ne le voyait pas,
        # le Select-Object -Last 5 non plus.
        $bodies = @('[CLAIMED] by claude on myia-po-2028:roo-extensions', 'plain 1', 'plain 2', 'plain 3', 'plain 4', 'plain 5')
        $ages = @([timespan]::FromHours(-2),
                  [timespan]::FromHours(-1), [timespan]::FromHours(-1.1), [timespan]::FromHours(-1.2),
                  [timespan]::FromHours(-1.3), [timespan]::FromHours(-1.4))
        $json = New-CommentJson $bodies $ages
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -CommentsJson $json
        try {
            Invoke-WithShim $shim.Dir { Test-IssueAlreadyProcessed -IssueNumber 3 } | Should -BeFalse
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }
}

Describe 'Test-GitHubIssueLock (lot 8 : fenêtre -Last 3, âge < 30 min)' {
    It 'CLAIMED 10 min -> verrou ; CLAIMED 40 min -> libre ; timestamp illisible -> verrou' {
        $locked = New-CommentJson @('[CLAIMED] by claude on myia-po-2028:roo-extensions') @([timespan]::FromMinutes(-10))
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -CommentsJson $locked
        try {
            Invoke-WithShim $shim.Dir { Test-GitHubIssueLock -IssueNumber 100 } | Should -BeTrue
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }

        $expired = New-CommentJson @('[CLAIMED] by claude on myia-po-2028:roo-extensions') @([timespan]::FromMinutes(-40))
        $dir2 = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim2 = New-WorkerGhShim -Dir $dir2 -CommentsJson $expired
        try {
            Invoke-WithShim $shim2.Dir { Test-GitHubIssueLock -IssueNumber 101 } | Should -BeFalse
        }
        finally { Remove-Item -Recurse -Force $dir2 -ErrorAction SilentlyContinue }

        # Timestamp illisible : âge inconnu => LOCK (fail-safe anti-course #2958).
        $illisible = '{"author": {"login": "someone"}, "body": "[CLAIMED] by claude", "createdAt": "not-a-date"}' + "`n"
        $dir3 = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim3 = New-WorkerGhShim -Dir $dir3 -CommentsJson $illisible
        try {
            Invoke-WithShim $shim3.Dir { Test-GitHubIssueLock -IssueNumber 102 } | Should -BeTrue
        }
        finally { Remove-Item -Recurse -Force $dir3 -ErrorAction SilentlyContinue }
    }
}

Describe 'Marqueur [RESUME] d un run arrêté par la limite de temps (#5708)' {
    BeforeAll {
        $script:SavedComputerName = $env:COMPUTERNAME
        $script:ResumeText = "[RESULT] test-seat:roo-extensions: INTERRUPTED`n`n[RESUME] lane=test-seat:roo-extensions branch=wt/x"
        function Invoke-Guard {
            param([string]$ComputerName, [string[]]$Bodies, [object[]]$AgesUtc, [scriptblock]$Guard)
            $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
            $shim = New-WorkerGhShim -Dir $dir -CommentsJson (New-CommentJson $Bodies $AgesUtc)
            $env:COMPUTERNAME = $ComputerName
            try { Invoke-WithShim $shim.Dir $Guard }
            finally {
                $env:COMPUTERNAME = $script:SavedComputerName
                Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue
            }
        }
    }
    AfterAll { $env:COMPUTERNAME = $script:SavedComputerName }

    It 'la lane du marqueur reprend son issue : son claim plus ancien ne la barre pas' {
        $claim = '[CLAIMED] by claude on test-seat:roo-extensions'
        Invoke-Guard 'TEST-SEAT' @($claim, $script:ResumeText) @([timespan]::FromHours(-2), [timespan]::FromHours(-1)) { Test-IssueAlreadyProcessed -IssueNumber 10 } | Should -BeFalse
        Invoke-Guard 'OTHER-SEAT' @($claim, $script:ResumeText) @([timespan]::FromHours(-2), [timespan]::FromHours(-1)) { Test-IssueAlreadyProcessed -IssueNumber 11 } | Should -BeTrue
    }

    It 'un claim posé APRÈS le marqueur tient, comme celui d une autre lane' {
        foreach ($seat in 'test-seat', 'other-seat') {
            $bodies = @($script:ResumeText, "[CLAIMED] by claude on ${seat}:roo-extensions")
            Invoke-Guard 'TEST-SEAT' $bodies @([timespan]::FromHours(-2), [timespan]::FromHours(-1)) { Test-IssueAlreadyProcessed -IssueNumber 12 } | Should -BeTrue
        }
        $bodies = @('[CLAIMED] by claude on other-seat:roo-extensions', $script:ResumeText)
        Invoke-Guard 'TEST-SEAT' $bodies @([timespan]::FromHours(-2), [timespan]::FromHours(-1)) { Test-IssueAlreadyProcessed -IssueNumber 13 } | Should -BeTrue
    }

    It 'le marqueur ne verrouille que les autres lanes ; un siège sans nom n en possède aucun' {
        $held = @("[CLAIMED] held`n[RESUME] lane=test-seat:roo-extensions branch=wt/x")
        Invoke-Guard 'TEST-SEAT' $held @(, [timespan]::FromMinutes(-10)) { Test-GitHubIssueLock -IssueNumber 14 } | Should -BeFalse
        Invoke-Guard 'OTHER-SEAT' $held @(, [timespan]::FromMinutes(-10)) { Test-GitHubIssueLock -IssueNumber 15 } | Should -BeTrue
        Invoke-Guard '' $held @(, [timespan]::FromMinutes(-10)) { Test-GitHubIssueLock -IssueNumber 16 } | Should -BeTrue
        Invoke-Guard '' @('[CLAIMED] by claude on x:y') @(, [timespan]::FromHours(-2)) { Test-IssueAlreadyProcessed -IssueNumber 17 } | Should -BeTrue
    }
}

Describe 'Test-UserApproval (lot 8 : tous les bodies via module)' {
    It 'un body d approbation -> $true ; rien -> $false ; TaskId sans issue -> ZÉRO appel gh' {
        $ok = New-CommentJson @('looks good, [OK] to proceed') @([timespan]::FromHours(-1))
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -CommentsJson $ok
        try {
            Invoke-WithShim $shim.Dir { Test-UserApproval -TaskId 'issue-3560' -WaitState @{} } | Should -BeTrue

            $plain = New-CommentJson @('plain status update') @([timespan]::FromHours(-1))
            [System.IO.File]::WriteAllText((Join-Path $dir 'comments.json'), $plain, [System.Text.Encoding]::ASCII)
            Invoke-WithShim $shim.Dir { Test-UserApproval -TaskId 'issue-3560' -WaitState @{} } | Should -BeFalse

            # TaskId sans numéro -> return $false SANS toucher gh : le log n a pas grandi.
            $before = @(Get-CallLog $shim.Log).Count
            Invoke-WithShim $shim.Dir { Test-UserApproval -TaskId 'adhoc-task' -WaitState @{} } | Should -BeFalse
            @(Get-CallLog $shim.Log).Count | Should -Be $before
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }
}

Describe 'Test-GitHubDecision (lot 8 : Get-IssueDetail + Get-IssueComments)' {
    It 'issue CLOSED -> reprise candidate ($true) — l appel détail est bien REST (issues/N)' {
        $detail = '{"number": 500, "title": "T", "body": "", "state": "closed", "url": "https://github.com/jsboige/roo-extensions/issues/500", "updatedAt": "2026-11-10T10:00:00Z", "labels": [], "assignees": [], "is_pr": false}' + "`n"
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -DetailJson $detail -CommentsJson ''
        try {
            $wait = @{ waitFor = '#500'; timestamp = '2026-11-10T00:00:00Z' }
            $r = Invoke-WithShim $shim.Dir { Test-GitHubDecision -TaskId '#500' -WaitState $wait }
            $r | Should -BeTrue
            (Get-CallLog $shim.Log) -match '/issues/500' | Should -Not -BeNullOrEmpty
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'commentaire d approbation PLUS RÉCENT que le timestamp -> $true ; plus vieux -> $false' {
        $detail = '{"number": 501, "title": "T", "body": "", "state": "open", "url": "https://github.com/jsboige/roo-extensions/issues/501", "updatedAt": "2026-11-10T10:00:00Z", "labels": [], "assignees": [], "is_pr": false}' + "`n"
        $recent = New-CommentJson @('lgtm, proceed') @([timespan]::FromHours(-1))
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -DetailJson $detail -CommentsJson $recent
        try {
            # Timestamp de sauvegarde plus vieux que le commentaire -> visible.
            $waitOld = @{ waitFor = '#501'; timestamp = ((Get-Date).ToUniversalTime().AddHours(-2)).ToString('yyyy-MM-ddTHH:mm:ssZ') }
            Invoke-WithShim $shim.Dir { Test-GitHubDecision -TaskId '#501' -WaitState $waitOld } | Should -BeTrue

            # Timestamp plus récent -> le commentaire est ignoré, pas de reprise.
            $waitNew = @{ waitFor = '#501'; timestamp = ((Get-Date).ToUniversalTime().AddMinutes(-30)).ToString('yyyy-MM-ddTHH:mm:ssZ') }
            Invoke-WithShim $shim.Dir { Test-GitHubDecision -TaskId '#501' -WaitState $waitNew } | Should -BeFalse
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    # #4953 (suite) : le worker nomme lui-meme ses wait-states "github-N" (l.1135,
    # id = "github-$($Issue.number)") et Save-WaitState ecrit ce nom tel quel. Les
    # deux tests ci-dessus utilisent "#500"/"#501", une forme que le worker ne
    # produit jamais. Mesure po-204, passages du 27/11 21:07, 28/11 03:07 et 09:07 :
    # "Pas d'issue number trouvée dans TaskId ou waitFor" pour github-4736 et
    # github-4731 (resumeWhen github_comment, waitFor sans "#") -- jamais prêts.

    It 'TaskId "github-500" et waitFor sans diese : issue CLOSED -> $true, et c est bien l issue 500 qui est lue' {
        $detail = '{"number": 500, "title": "T", "body": "", "state": "closed", "url": "https://github.com/jsboige/roo-extensions/issues/500", "updatedAt": "2026-11-10T10:00:00Z", "labels": [], "assignees": [], "is_pr": false}' + "`n"
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -DetailJson $detail -CommentsJson ''
        try {
            $wait = @{ waitFor = 'the writer bail is released, then coverage is re-measured'; timestamp = '2026-11-10T00:00:00Z' }
            $r = Invoke-WithShim $shim.Dir { Test-GitHubDecision -TaskId 'github-500' -WaitState $wait }
            $r | Should -BeTrue
            (Get-CallLog $shim.Log) -match '/issues/500' | Should -Not -BeNullOrEmpty
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'TaskId "github-501" et waitFor sans diese : commentaire de relance plus recent -> $true ; plus vieux -> $false' {
        $detail = '{"number": 501, "title": "T", "body": "", "state": "open", "url": "https://github.com/jsboige/roo-extensions/issues/501", "updatedAt": "2026-11-10T10:00:00Z", "labels": [], "assignees": [], "is_pr": false}' + "`n"
        $recent = New-CommentJson @('lgtm, proceed') @([timespan]::FromHours(-1))
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -DetailJson $detail -CommentsJson $recent
        try {
            $waitOld = @{ waitFor = 'a reply from the other lane, then a GO'; timestamp = ((Get-Date).ToUniversalTime().AddHours(-2)).ToString('yyyy-MM-ddTHH:mm:ssZ') }
            Invoke-WithShim $shim.Dir { Test-GitHubDecision -TaskId 'github-501' -WaitState $waitOld } | Should -BeTrue

            $waitNew = @{ waitFor = 'a reply from the other lane, then a GO'; timestamp = ((Get-Date).ToUniversalTime().AddMinutes(-30)).ToString('yyyy-MM-ddTHH:mm:ssZ') }
            Invoke-WithShim $shim.Dir { Test-GitHubDecision -TaskId 'github-501' -WaitState $waitNew } | Should -BeFalse
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'precedence inchangee : un "#501" dans le waitFor l emporte sur le numero du TaskId "github-500" (meme objet lu qu avant)' {
        $detail = '{"number": 501, "title": "T", "body": "", "state": "closed", "url": "https://github.com/jsboige/roo-extensions/issues/501", "updatedAt": "2026-11-10T10:00:00Z", "labels": [], "assignees": [], "is_pr": false}' + "`n"
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -DetailJson $detail -CommentsJson ''
        try {
            $wait = @{ waitFor = 'APPROVE of #501'; timestamp = '2026-11-10T00:00:00Z' }
            Invoke-WithShim $shim.Dir { Test-GitHubDecision -TaskId 'github-500' -WaitState $wait } | Should -BeTrue
            $log = @(Get-CallLog $shim.Log)
            $log -match '/issues/501' | Should -Not -BeNullOrEmpty
            @($log | Where-Object { $_ -match '/issues/500' }).Count | Should -Be 0
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }
}

Describe 'Request-StaleReview (lot 8 : reviewRequests + headRefOid en UN appel module)' {
    It 'reviewers EN ATTENTE -> skip : UN seul appel api, aucun POST' {
        $detail = '{"reviewers":["alice"],"head_sha":"87460acbff0000000000000000000000000000000"}' + "`n"
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -DetailJson $detail
        try {
            Invoke-WithShim $shim.Dir { Request-StaleReview -PrUrl 'https://github.com/jsboige/roo-extensions/pull/4641' }
            $log = @(Get-CallLog $shim.Log)
            # Un seul appel : le pulls/N du module. Le skip arrive AVANT commits/
            # reviews/user — c est la fusion des deux anciennes jambes gh pr view.
            $log.Count | Should -Be 1
            $log[0] | Should -Match '/pulls/4641'
            @($log | Where-Object { $_ -match '-X' }).Count | Should -Be 0
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'aucun reviewer -> la chaîne continue en REST pur (commits, reviews, user) et la sentinelle tient : tout est gh api' {
        $detail = '{"reviewers":[],"head_sha":"87460acbff0000000000000000000000000000000"}' + "`n"
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -DetailJson $detail
        try {
            Invoke-WithShim $shim.Dir { Request-StaleReview -PrUrl 'https://github.com/jsboige/roo-extensions/pull/4641' }
            $log = @(Get-CallLog $shim.Log)
            # pulls/N (module) + commits/<sha> + pulls/N/reviews + user = 4 appels.
            $log.Count | Should -Be 4
            @($log | Where-Object { $_ -notmatch '^api ' }).Count | Should -Be 0
            @($log | Where-Object { $_ -match 'commits/87460acb' }).Count | Should -Be 1
            @($log | Where-Object { $_ -match '/pulls/4641/reviews' }).Count | Should -Be 1
            @($log | Where-Object { $_ -match 'user' }).Count | Should -Be 1
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'URL de PR non reconnue -> return immédiat, ZÉRO appel gh' {
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -DetailJson '{}'
        try {
            Invoke-WithShim $shim.Dir { Request-StaleReview -PrUrl 'https://example.test/not-a-pr' }
            @(Get-CallLog $shim.Log).Count | Should -Be 0
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }
}

Describe 'Test-GitHubDecision (#4980 : motifs ancres sur une frontiere de mot)' {
    # Le defaut mesure sur `main` : `$Comment.body -match $Pattern` sans
    # frontiere de mot. "ok" matchait "token"/"hook", "done" matchait le
    # [DONE] de n'importe quelle lane, "tested" matchait "untested" -- donc
    # presque tout commentaire postérieur au wait-state rendait le wait-state
    # pret (reprise sur du bruit).

    It 'un commentaire qui CONTIENT "ok" dans un mot (token) ne rend PAS pret' {
        $detail = '{"number": 502, "title": "T", "body": "", "state": "open", "url": "https://github.com/jsboige/roo-extensions/issues/502", "updatedAt": "2026-11-28T10:00:00Z", "labels": [], "assignees": [], "is_pr": false}' + "`n"
        $noise = New-CommentJson @('the token was rotated') @([timespan]::FromHours(-1))
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -DetailJson $detail -CommentsJson $noise
        try {
            $wait = @{ waitFor = 'a reply from the other lane, then a GO'; timestamp = ((Get-Date).ToUniversalTime().AddHours(-2)).ToString('yyyy-MM-ddTHH:mm:ssZ') }
            Invoke-WithShim $shim.Dir { Test-GitHubDecision -TaskId 'github-502' -WaitState $wait } | Should -BeFalse
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'un commentaire qui CONTIENT "ok" dans un mot (hook) ne rend PAS pret' {
        $detail = '{"number": 503, "title": "T", "body": "", "state": "open", "url": "https://github.com/jsboige/roo-extensions/issues/503", "updatedAt": "2026-11-28T10:00:00Z", "labels": [], "assignees": [], "is_pr": false}' + "`n"
        $noise = New-CommentJson @('hook fixed') @([timespan]::FromHours(-1))
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -DetailJson $detail -CommentsJson $noise
        try {
            $wait = @{ waitFor = 'a reply from the other lane, then a GO'; timestamp = ((Get-Date).ToUniversalTime().AddHours(-2)).ToString('yyyy-MM-ddTHH:mm:ssZ') }
            Invoke-WithShim $shim.Dir { Test-GitHubDecision -TaskId 'github-503' -WaitState $wait } | Should -BeFalse
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'LGTM, ok to proceed rend pret (le signal vrai reste la reprise)' {
        $detail = '{"number": 504, "title": "T", "body": "", "state": "open", "url": "https://github.com/jsboige/roo-extensions/issues/504", "updatedAt": "2026-11-28T10:00:00Z", "labels": [], "assignees": [], "is_pr": false}' + "`n"
        $signal = New-CommentJson @('LGTM, ok to proceed') @([timespan]::FromHours(-1))
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -DetailJson $detail -CommentsJson $signal
        try {
            $wait = @{ waitFor = 'a reply from the other lane, then a GO'; timestamp = ((Get-Date).ToUniversalTime().AddHours(-2)).ToString('yyyy-MM-ddTHH:mm:ssZ') }
            Invoke-WithShim $shim.Dir { Test-GitHubDecision -TaskId 'github-504' -WaitState $wait } | Should -BeTrue
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'le [DONE] de la lane du worker ne rend PAS pret (le worker ne se reprend pas lui-meme)' {
        # La lane du worker vient de COMPUTERNAME (identite machine du worker,
        # cf. $MachineId = $env:COMPUTERNAME.ToLower() dans le script). On
        # l'injecte pour que le temoin soit deterministe sur CI (ou
        # COMPUTERNAME n'existe pas) comme sur un siege Windows.
        $detail = '{"number": 505, "title": "T", "body": "", "state": "open", "url": "https://github.com/jsboige/roo-extensions/issues/505", "updatedAt": "2026-11-28T10:00:00Z", "labels": [], "assignees": [], "is_pr": false}' + "`n"
        $own = New-CommentJson @('[DONE] myia-web1:roo-extensions') @([timespan]::FromHours(-1))
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -DetailJson $detail -CommentsJson $own
        $savedComputerName = $env:COMPUTERNAME
        try {
            $env:COMPUTERNAME = 'myia-web1'
            $wait = @{ waitFor = 'a reply from the other lane, then a GO'; timestamp = ((Get-Date).ToUniversalTime().AddHours(-2)).ToString('yyyy-MM-ddTHH:mm:ssZ') }
            Invoke-WithShim $shim.Dir { Test-GitHubDecision -TaskId 'github-505' -WaitState $wait } | Should -BeFalse
        }
        finally {
            if ($null -eq $savedComputerName) { Remove-Item Env:COMPUTERNAME -ErrorAction SilentlyContinue }
            else { $env:COMPUTERNAME = $savedComputerName }
            Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue
        }
    }
}

Describe 'Test-GitHubDecision (#4980 : la forme francaise de "continue")' {
    # Le meme defaut de famille, dans l'autre langue de la flotte : #3442 avait
    # reproduit "continueront" (futur) qui rendait le wait-state pret via
    # `-match 'continue'`. L'ancrage sur une frontiere de mot ne suffit pas si
    # le motif accepte la suite des lettres : `\bcontinue\w*` matcherait encore
    # "continueront". Le motif retenu est donc le MOT ENTIER, pas sa famille.

    It 'un commentaire qui contient "continueront" (forme francaise) ne rend PAS pret' {
        $detail = '{"number": 506, "title": "T", "body": "", "state": "open", "url": "https://github.com/jsboige/roo-extensions/issues/506", "updatedAt": "2026-11-28T10:00:00Z", "labels": [], "assignees": [], "is_pr": false}' + "`n"
        $noise = New-CommentJson @('les tests continueront demain') @([timespan]::FromHours(-1))
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -DetailJson $detail -CommentsJson $noise
        try {
            $wait = @{ waitFor = 'a reply from the other lane, then a GO'; timestamp = ((Get-Date).ToUniversalTime().AddHours(-2)).ToString('yyyy-MM-ddTHH:mm:ssZ') }
            Invoke-WithShim $shim.Dir { Test-GitHubDecision -TaskId 'github-506' -WaitState $wait } | Should -BeFalse
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'le mot "continue" seul (signal francais "je continue") rend toujours pret' {
        $detail = '{"number": 507, "title": "T", "body": "", "state": "open", "url": "https://github.com/jsboige/roo-extensions/issues/507", "updatedAt": "2026-11-28T10:00:00Z", "labels": [], "assignees": [], "is_pr": false}' + "`n"
        $signal = New-CommentJson @('je continue sur ce dossier') @([timespan]::FromHours(-1))
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -DetailJson $detail -CommentsJson $signal
        try {
            $wait = @{ waitFor = 'a reply from the other lane, then a GO'; timestamp = ((Get-Date).ToUniversalTime().AddHours(-2)).ToString('yyyy-MM-ddTHH:mm:ssZ') }
            Invoke-WithShim $shim.Dir { Test-GitHubDecision -TaskId 'github-507' -WaitState $wait } | Should -BeTrue
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }
}

Describe 'Test-GitHubDecision (#5301 : un numero qualifie n est pas une issue de ce depot)' {
    # Le defaut mesure le 2026-12-11 (worker ai-01, github-5278.json) : le waitFor
    # commencait par « fusion de ms#2139 par le cycle coordinateur... » et
    # `#(\d+)` prenait le PREMIER "#chiffres" du texte -- 2139, une issue de
    # roo-extensions fermee depuis mai -- au lieu du 5278 porte par le TaskId.
    # Chaque run reprenait sur ce signal faux (04:44Z et 10:44Z).

    It 'waitFor "fusion de ms#2139" : c est l issue 5278 du TaskId qui est lue, jamais 2139' {
        $detail = '{"number": 5278, "title": "T", "body": "", "state": "closed", "url": "https://github.com/jsboige/roo-extensions/issues/5278", "updatedAt": "2026-12-11T10:00:00Z", "labels": [], "assignees": [], "is_pr": false}' + "`n"
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -DetailJson $detail -CommentsJson ''
        try {
            $wait = @{ waitFor = 'fusion de ms#2139 par le cycle coordinateur, puis bump du pointeur parent'; timestamp = '2026-12-11T00:00:00Z' }
            Invoke-WithShim $shim.Dir { Test-GitHubDecision -TaskId 'github-5278' -WaitState $wait } | Should -BeTrue
            $log = @(Get-CallLog $shim.Log)
            $log -match '/issues/5278' | Should -Not -BeNullOrEmpty
            @($log | Where-Object { $_ -match '/issues/2139' }).Count | Should -Be 0
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }

    It 'un "#N" nu apres une ref qualifiee resout toujours -- la semantique #4953 ne bouge pas' {
        $detail = '{"number": 5278, "title": "T", "body": "", "state": "closed", "url": "https://github.com/jsboige/roo-extensions/issues/5278", "updatedAt": "2026-12-11T10:00:00Z", "labels": [], "assignees": [], "is_pr": false}' + "`n"
        $dir = Join-Path $script:TmpRoot ('worker-gh-shim-' + [guid]::NewGuid().ToString('N'))
        $shim = New-WorkerGhShim -Dir $dir -DetailJson $detail -CommentsJson ''
        try {
            # ms#2139 est saute, #5278 (premier #N NU) est retenu -- meme quand le
            # TaskId porte un autre numero.
            $wait = @{ waitFor = 'ms#2139 est mergee, puis #5278 est fusionnee'; timestamp = '2026-12-11T00:00:00Z' }
            Invoke-WithShim $shim.Dir { Test-GitHubDecision -TaskId 'github-500' -WaitState $wait } | Should -BeTrue
            $log = @(Get-CallLog $shim.Log)
            $log -match '/issues/5278' | Should -Not -BeNullOrEmpty
            @($log | Where-Object { $_ -match '/issues/2139' }).Count | Should -Be 0
            @($log | Where-Object { $_ -match '/issues/500' }).Count | Should -Be 0
        }
        finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    }
}
