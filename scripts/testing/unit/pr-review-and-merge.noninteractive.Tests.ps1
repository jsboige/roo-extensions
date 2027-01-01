<#
.SYNOPSIS
    Couverture du chemin NON INTERACTIF de pr-review-and-merge.ps1 (#6071).

.DESCRIPTION
    #6071 : le script de fusion du coordinateur exigeait un clavier (checklist et
    confirmation en Read-Host), mergait la tete du moment (aucun --match-head-commit)
    et jetait le message du commit. Le chemin non interactif (-ReviewFile) lit les
    faits, refuse sur son propre code de sortie, puis approuve avec l'identite qui
    n'est pas l'auteur et fusionne la tete epinglee.

    Codes de refus verifies ici (ordre de reference : commentaire 1 de #6071) :
      2 = usage ou fichier manquant (revue vide, trailer Lane absent dans le corps)
      3 = la tete epinglee n'est plus la tete de la PR
      4 = les checks : reponse illisible, liste vide, champ manquant, gate rouge
      5 = l'approbation n'a pas ete relue APPROVED
      7 = label restreint (critical, security, harness-change)
      8 = la PR ferme une issue
      9 = la fusion a echoue
     10 = chemin sous plafond (.claude/rules, .claude/configs, .claude/commands, CLAUDE.md)

    Regle ajoutee par le coordinateur (#6071, dernier commentaire) : un check qui a
    tourne deux fois doit etre lu sur son DERNIER run seulement — le groupe est
    (workflowName, name). Entree : CANCELLED puis SUCCESS = accepte ; SUCCESS puis
    FAILURE = refuse ; le meme nom dans deux workflows differents = les deux lus.

    Method: le script est lance dans un processus `powershell.exe 5.1` distinct (il
    appelle `exit` au niveau haut), avec `gh`, `mcp-list-tools` et `mcp-call-tool`
    bouchonnes dans le pilote — des fonctions PowerShell masquent les commandes
    natives, les arguments arrivent donc intacts et chaque appel est journalise.
    GitHub est entierement simule : aucun appel reseau, aucune credence touchee
    (GH_AS_ALLOW_HIDDEN=1 court-circuite la garde « compte cache » de gh-as.ps1).
#>

$script:IsWindowsHost = ($env:OS -eq 'Windows_NT')

Describe 'pr-review-and-merge.ps1 — chemin non interactif (#6071)' -Skip:(-not $script:IsWindowsHost) {
    BeforeAll {
        $script:RepoRoot = (Resolve-Path "$PSScriptRoot\..\..\..").Path
        $script:GuardPath = Join-Path $script:RepoRoot 'scripts\github\pr-review-and-merge.ps1'
        $script:HostExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        @($script:GuardPath, $script:HostExe) | ForEach-Object { $_ | Should -Exist }

        # --- le pilote (enfant 5.1) ---
        $script:DriverPath = Join-Path $TestDrive 'driver-noninteractive.ps1'
        @'
param(
    [Parameter(Mandatory)][string]$Fixture,
    [Parameter(Mandatory)][string]$GhLog,
    [Parameter(Mandatory)][string]$GuardPath,
    [Parameter(Mandatory)][string]$PrNumber,
    [string]$ReviewFile = '',
    [string]$HeadSha = '',
    [string]$BodyFile = '',
    [string]$Subject = '',
    [string]$Repo = '',
    [switch]$DryRun,
    [switch]$AllowLabel,
    [switch]$AllowCloses,
    [switch]$AllowCapped
)

# La garde « compte cache » de gh-as.ps1 interroge GitHub sans jeton : le test ne
# touche pas le reseau, la garde est donc court-circuitee.
$env:GH_AS_ALLOW_HIDDEN = '1'

# Le drapeau de fusion vit dans le GLOBAL : le bouchon est appele depuis
# gh-as.ps1 (un script enfant) pour la fusion et depuis le garde pour la relecture —
# un $script: serait different dans les deux cas.
$global:GhStubMerged = $false
$global:GhStubAuthUser = ''

function global:gh {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$A)
    Add-Content -LiteralPath $GhLog -Value ($A -join '|') -Encoding UTF8
    $global:LASTEXITCODE = 0
    $fx = Get-Content -Raw -LiteralPath $Fixture -Encoding UTF8 | ConvertFrom-Json

    $jq = ''
    $jqIdx = [array]::IndexOf($A, '--jq')
    if ($jqIdx -ge 0 -and ($jqIdx + 1) -lt $A.Count) { $jq = "$($A[$jqIdx + 1])" }

    # gh auth token --user X : gh-as.ps1 lit le jeton STOCKE du compte demande.
    if ($A.Count -ge 4 -and $A[0] -eq 'auth' -and $A[1] -eq 'token' -and $A[2] -eq '--user') {
        $global:GhStubAuthUser = $A[3]
        "token-for-$($A[3])"
        return
    }
    # gh api user --jq .login : l'identite que le jeton resout.
    if ($A.Count -ge 2 -and $A[0] -eq 'api' -and $A[1] -eq 'user') {
        $global:GhStubAuthUser
        return
    }
    # gh api graphql ... : les faits de fusion (#6071).
    if ($A.Count -ge 2 -and $A[0] -eq 'api' -and $A[1] -eq 'graphql') {
        if ($fx.facts_unreadable) { $global:LASTEXITCODE = 1; return }
        $nodes = @()
        foreach ($c in @($fx.facts.checks)) {
            $node = [ordered]@{
                name = $c.name; status = $c.status; conclusion = $c.conclusion
                startedAt = $c.started_at; databaseId = $c.id
            }
            if ($c.workflow) { $node['checkSuite'] = @{ workflowRun = @{ workflow = @{ name = $c.workflow } } } }
            $nodes += ,$node
        }
        [pscustomobject]@{
            data = @{ repository = @{ pullRequest = @{
                isDraft = $fx.facts.draft
                closingIssuesReferences = @{ nodes = @($fx.facts.closing | ForEach-Object { [pscustomobject]@{ number = $_ } }) }
                statusCheckRollup = @{ contexts = @{ pageInfo = @{ hasNextPage = [bool]$fx.facts.more }; nodes = $nodes } }
            } } }
        } | ConvertTo-Json -Depth 12 -Compress
        return
    }
    if ($A.Count -ge 1 -and $A[0] -eq 'api') {
        $url = ($A | Where-Object { $_ -match '^"?repos/' } | Select-Object -First 1) -replace '"', ''
        if ($url -match '/files(\?|$)') {
            $fx.files | ForEach-Object { [pscustomobject]@{ path = $_.path; additions = $_.additions; deletions = $_.deletions } | ConvertTo-Json -Compress }
            return
        }
        if ($url -match '/reviews(\?|$)') {
            $fx.reviews | ForEach-Object { [pscustomobject]@{ state = $_.state } | ConvertTo-Json -Compress }
            return
        }
        if ($url -match '/check-runs(\?|$)') {
            $fx.check_runs | ForEach-Object { [pscustomobject]@{ id = $_.id; name = $_.name; status = $_.status; conclusion = $_.conclusion; started_at = $_.started_at } | ConvertTo-Json -Compress }
            return
        }
        if ($url -match '/pulls\?') { return }   # liste vide : rien n'est empile
        if ($url -match '/commits/[^/]+$') {
            [pscustomobject]@{ message = $fx.commit_message } | ConvertTo-Json -Compress
            return
        }
        if ($url -match '/pulls/\d+$') {
            # Le jq « .labels[].name » (Test-IsTrivialPR) demande les libelles seuls ;
            # le jq du detail PR contient la meme chaine dans sa projection.
            if ($jq.Trim() -eq '.labels[].name') { @($fx.labels) | ForEach-Object { $_ }; return }
            [pscustomobject]@{
                number = $fx.number
                state = if ($global:GhStubMerged) { 'closed' } else { $fx.state }
                merged = ($global:GhStubMerged -or $fx.merged)
                title = $fx.title; body = $fx.body; login = $fx.login
                additions = $fx.additions; deletions = $fx.deletions; mergeable = $fx.mergeable
                head_ref = $fx.head_ref; base_ref = $fx.base_ref; head_sha = $fx.head_sha
                labels = @($fx.labels)
            } | ConvertTo-Json -Compress
            return
        }
        return
    }
    # gh pr view N --repo R --json reviewDecision --jq .reviewDecision
    if ($A.Count -ge 2 -and $A[0] -eq 'pr' -and $A[1] -eq 'view') {
        if ($fx.review_decision_unreadable) { $global:LASTEXITCODE = 1; return }
        $fx.review_decision
        return
    }
    # gh pr review ... : l'approbation.
    if ($A.Count -ge 2 -and $A[0] -eq 'pr' -and $A[1] -eq 'review') { return }
    # gh pr merge ... : la fusion.
    if ($A.Count -ge 2 -and $A[0] -eq 'pr' -and $A[1] -eq 'merge') {
        if ($fx.merge_outcome -eq 'failed') {
            $global:LASTEXITCODE = 1
            Write-Error 'gh: pull request is not mergeable: the base branch policy prohibits the merge' -ErrorAction Continue
            return
        }
        $global:GhStubMerged = $true
        Write-Error 'Squashed and merged pull request #999 into main' -ErrorAction Continue
        return
    }
    return
}

function global:mcp-list-tools { '{"tools":[{"name":"run_conversation"}]}' }
function global:mcp-call-tool {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$A)
    Add-Content -LiteralPath $GhLog -Value ('DASH ' + ($A -join ' ')) -Encoding UTF8
    $global:LASTEXITCODE = 0
}

$guardArgs = @{ PrNumber = [int]$PrNumber }
if ($ReviewFile) { $guardArgs['ReviewFile'] = $ReviewFile }
if ($HeadSha) { $guardArgs['HeadSha'] = $HeadSha }
if ($BodyFile) { $guardArgs['BodyFile'] = $BodyFile }
if ($Subject) { $guardArgs['Subject'] = $Subject }
if ($Repo) { $guardArgs['Repo'] = $Repo }
if ($DryRun) { $guardArgs['DryRun'] = $true }
if ($AllowLabel) { $guardArgs['AllowRestrictedLabel'] = $true }
if ($AllowCloses) { $guardArgs['AllowClosesIssue'] = $true }
if ($AllowCapped) { $guardArgs['AllowCappedPath'] = $true }
$ErrorActionPreference = 'Stop'
& $GuardPath @guardArgs
exit $LASTEXITCODE
'@ | Set-Content -LiteralPath $script:DriverPath -Encoding UTF8

        # --- la fixture : une PR ouverte, verte, triviale ---
        function Get-NIChecks {
            # Les jobs de ci.yml du depot parent, verts.
            $names = @('build-and-test', 'gitleaks', 'lane-signature', 'guard', 'changes',
                'check-submodule-pointer', 'monitoring-tests', 'scheduling-harness',
                'scheduling-rotate-harness', 'marshall-scripts-pester', 'marshall-scripts-pester-2',
                'unit-pester', 'sk-agent-inventory', 'pester-census')
            $out = @()
            $id = 1
            foreach ($n in $names) {
                $out += [pscustomobject]@{
                    name = $n; status = 'COMPLETED'; conclusion = 'SUCCESS'
                    started_at = '2027-01-01T10:00:00Z'; id = $id; workflow = 'CI'
                }
                $id++
            }
            return $out
        }

        function Get-NISubChecks {
            # Les jobs de la CI du sous-depot (mesures sur ms#2611), verts ou sautes.
            $id = 100
            foreach ($n in @('changes', 'test (jupyter-mcp-server)', 'test (jinavigator-server)', 'roo-state-manager',
                    'roo-state-manager-windows', 'lint (jupyter-mcp-server)', 'lint (jinavigator-server)', 'docs', 'test-sk-agent')) {
                $id++
                [pscustomobject]@{
                    name = $n; status = 'COMPLETED'; conclusion = $(if ($n -match '^(test|lint)') { 'SKIPPED' } else { 'SUCCESS' })
                    started_at = '2027-01-01T10:00:00Z'; id = $id; workflow = 'CI'
                }
            }
        }

        function Get-NIFixture {
            param(
                [object[]]$Checks = (Get-NIChecks),
                [string[]]$Labels = @(),
                [string[]]$Files = @('README.md'),
                [int[]]$Closing = @(),
                [bool]$Draft = $false,
                [bool]$FactsUnreadable = $false,
                [bool]$ReviewDecisionUnreadable = $false,
                [string]$ReviewDecision = 'APPROVED',
                [string]$MergeOutcome = 'merged',
                [string]$CommitMessage = "chore: fixture`n`nLane: myia-po-2024:roo-extensions`nCo-Authored-By: Claude Code <noreply@anthropic.com>",
                [string]$Title = 'docs(readme): note de test',
                [string]$HeadSha = 'aaaaaaaabbbbbbbbccccccccddddddddeeeeeeee',
                [string]$Login = 'someone',
                [int]$Additions = 4,
                [int]$Deletions = 1
            )
            $rest = @($Checks | ForEach-Object {
                [pscustomobject]@{ id = $_.id; name = $_.name; status = $_.status; conclusion = $_.conclusion; started_at = $_.started_at }
            })
            return [pscustomobject]@{
                number = 999; state = 'open'; merged = $false
                title = $Title; body = 'fixture'; login = $Login
                additions = $Additions; deletions = $Deletions; mergeable = 'MERGEABLE'
                head_ref = 'wt/fixture'; base_ref = 'main'; head_sha = $HeadSha
                labels = @($Labels)
                files = @($Files | ForEach-Object { [pscustomobject]@{ path = $_; additions = 1; deletions = 0 } })
                reviews = @([pscustomobject]@{ state = 'APPROVED' })
                check_runs = $rest
                facts = [pscustomobject]@{
                    checks = @($Checks); closing = @($Closing); draft = $Draft
                    unreadable = $FactsUnreadable
                }
                facts_unreadable = $FactsUnreadable
                review_decision = $ReviewDecision
                review_decision_unreadable = $ReviewDecisionUnreadable
                merge_outcome = $MergeOutcome
                commit_message = $CommitMessage
            }
        }

        # --- le lanceur ---
        function Invoke-NIRun {
            param(
                [object]$Fixture,
                [string]$ReviewFile = '',
                [string]$HeadSha = '',
                [string]$BodyFile = '',
                [string]$Subject = '',
                [string]$Repo = '',
                [switch]$DryRun,
                [switch]$AllowLabel,
                [switch]$AllowCloses,
                [switch]$AllowCapped,
                [string]$ComputerName = 'MYIA-AI-01',
                [string]$HostExe = '',
                [int]$TimeoutMs = 120000
            )
            if (-not $HostExe) { $HostExe = $script:HostExe }
            $tag = [guid]::NewGuid().ToString('N')
            $fxFile = Join-Path $TestDrive "fx-$tag.json"
            $logFile = Join-Path $TestDrive "gh-$tag.log"
            $outFile = Join-Path $TestDrive "out-$tag.txt"
            $errFile = Join-Path $TestDrive "err-$tag.txt"
            $inFile = Join-Path $TestDrive "stdin-$tag.txt"
            # stdin vient d'un fichier VIDE : une fin d'entree vraie (le chemin non
            # interactif ne doit jamais attendre un clavier).
            [System.IO.File]::WriteAllText($inFile, '', (New-Object System.Text.UTF8Encoding($false)))
            [System.IO.File]::WriteAllText($fxFile, ($Fixture | ConvertTo-Json -Depth 12), (New-Object System.Text.UTF8Encoding($false)))
            [System.IO.File]::WriteAllText($logFile, '', (New-Object System.Text.UTF8Encoding($false)))

            $driverArgs = @(
                '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $script:DriverPath + '"'),
                '-Fixture', ('"' + $fxFile + '"'), '-GhLog', ('"' + $logFile + '"'),
                '-GuardPath', ('"' + $script:GuardPath + '"'), '-PrNumber', '999'
            )
            if ($ReviewFile) { $driverArgs += @('-ReviewFile', ('"' + $ReviewFile + '"')) }
            if ($HeadSha) { $driverArgs += @('-HeadSha', ('"' + $HeadSha + '"')) }
            if ($BodyFile) { $driverArgs += @('-BodyFile', ('"' + $BodyFile + '"')) }
            if ($Subject) { $driverArgs += @('-Subject', ('"' + $Subject + '"')) }
            if ($Repo) { $driverArgs += @('-Repo', $Repo) }
            if ($DryRun) { $driverArgs += '-DryRun' }
            if ($AllowLabel) { $driverArgs += '-AllowLabel' }
            if ($AllowCloses) { $driverArgs += '-AllowCloses' }
            if ($AllowCapped) { $driverArgs += '-AllowCapped' }

            # Le tier-gate (autorite de fusion de la machine) n'est pas ce que ces
            # tests mesurent : l'enfant est lance comme une machine Opus-class.
            # Un test dedie mesure le tier sur une machine GLM-class.
            $savedComputer = $env:COMPUTERNAME
            $env:COMPUTERNAME = $ComputerName
            try {
                $proc = Start-Process -FilePath $HostExe -WindowStyle Hidden -PassThru `
                    -ArgumentList $driverArgs -RedirectStandardInput $inFile -RedirectStandardOutput $outFile -RedirectStandardError $errFile
                $null = $proc.Handle
                if (-not $proc.WaitForExit($TimeoutMs)) {
                    try { $proc.Kill() } catch { }
                    throw "the non-interactive merge hung for $TimeoutMs ms — it must never wait for a keyboard"
                }
            } finally {
                $env:COMPUTERNAME = $savedComputer
            }
            $calls = @(Get-Content -LiteralPath $logFile -ErrorAction SilentlyContinue | Where-Object { $_ })
            return [pscustomobject]@{
                ExitCode = $proc.ExitCode
                Out = (Get-Content -Raw -LiteralPath $outFile -ErrorAction SilentlyContinue)
                Calls = $calls
                Log = ($calls -join "`n")
            }
        }

        # Une revue ecrite, dans le disque de test.
        function New-NIReviewFile {
            param([string]$Text = "Revue : lu, traite, conforme.")
            $p = Join-Path $TestDrive ("review-" + [guid]::NewGuid().ToString('N') + ".md")
            [System.IO.File]::WriteAllText($p, $Text, (New-Object System.Text.UTF8Encoding($false)))
            return $p
        }
    }

    It 'refuse un fichier de revue absent (code 2) sans ecrire' {
        $r = Invoke-NIRun -Fixture (Get-NIFixture) -ReviewFile (Join-Path $TestDrive 'absent-review.md')
        $r.ExitCode | Should -Be 2
        ($r.Log -match 'pr\|review') | Should -BeFalse
        ($r.Log -match 'pr\|merge') | Should -BeFalse
    }

    It 'refuse un fichier de revue vide (code 2)' {
        $empty = Join-Path $TestDrive 'empty-review.md'
        [System.IO.File]::WriteAllText($empty, "   `n", (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-NIRun -Fixture (Get-NIFixture) -ReviewFile $empty
        $r.ExitCode | Should -Be 2
        ($r.Log -match 'pr\|review') | Should -BeFalse
    }

    It 'refuse une tete epinglee qui n est pas la tete de la PR (code 3)' {
        $r = Invoke-NIRun -Fixture (Get-NIFixture) -ReviewFile (New-NIReviewFile) `
            -HeadSha '1111111111111111111111111111111111111111'
        $r.ExitCode | Should -Be 3
        ($r.Log -match 'pr\|merge') | Should -BeFalse
    }

    It 'refuse des faits de fusion illisibles (code 4)' {
        $r = Invoke-NIRun -Fixture (Get-NIFixture -FactsUnreadable $true) -ReviewFile (New-NIReviewFile)
        $r.ExitCode | Should -Be 4
        ($r.Log -match 'pr\|review') | Should -BeFalse
    }

    It 'refuse une liste de checks coupee a la premiere page (code 4)' {
        $fx = Get-NIFixture
        $fx.facts | Add-Member -NotePropertyName more -NotePropertyValue $true
        $r = Invoke-NIRun -Fixture $fx -ReviewFile (New-NIReviewFile)
        $r.ExitCode | Should -Be 4
        ($r.Log -match 'pr\|review') | Should -BeFalse
    }

    It 'refuse une liste de checks vide (code 4)' {
        $r = Invoke-NIRun -Fixture (Get-NIFixture -Checks @()) -ReviewFile (New-NIReviewFile)
        $r.ExitCode | Should -Be 4
        ($r.Log -match 'pr\|review') | Should -BeFalse
    }

    It 'refuse un check-run dont un champ manque (code 4)' {
        $broken = @(Get-NIChecks) + @([pscustomobject]@{
            name = ''; status = 'COMPLETED'; conclusion = 'SUCCESS'
            started_at = '2027-01-01T10:00:00Z'; id = 99; workflow = 'CI'
        })
        $r = Invoke-NIRun -Fixture (Get-NIFixture -Checks $broken) -ReviewFile (New-NIReviewFile)
        $r.ExitCode | Should -Be 4
        ($r.Log -match 'pr\|review') | Should -BeFalse
    }

    It 'refuse un label restreint (code 7) et le laisse passer avec -AllowRestrictedLabel' {
        $r = Invoke-NIRun -Fixture (Get-NIFixture -Labels @('security')) -ReviewFile (New-NIReviewFile)
        $r.ExitCode | Should -Be 7
        ($r.Log -match 'pr\|merge') | Should -BeFalse

        $r2 = Invoke-NIRun -Fixture (Get-NIFixture -Labels @('security')) -ReviewFile (New-NIReviewFile) -AllowLabel
        $r2.ExitCode | Should -Be 0
        ($r2.Log -match 'pr\|merge') | Should -BeTrue
    }

    It 'refuse une PR qui ferme une issue (code 8) et le laisse passer avec -AllowClosesIssue' {
        $r = Invoke-NIRun -Fixture (Get-NIFixture -Closing @(4242)) -ReviewFile (New-NIReviewFile)
        $r.ExitCode | Should -Be 8
        ($r.Log -match 'pr\|merge') | Should -BeFalse

        $r2 = Invoke-NIRun -Fixture (Get-NIFixture -Closing @(4242)) -ReviewFile (New-NIReviewFile) -AllowCloses
        $r2.ExitCode | Should -Be 0
    }

    It 'refuse un chemin sous plafond (code 10) et le laisse passer avec -AllowCappedPath' {
        $r = Invoke-NIRun -Fixture (Get-NIFixture -Files @('.claude/rules/une-regle.md')) -ReviewFile (New-NIReviewFile)
        $r.ExitCode | Should -Be 10
        ($r.Log -match 'pr\|merge') | Should -BeFalse

        $r2 = Invoke-NIRun -Fixture (Get-NIFixture -Files @('.claude/rules/une-regle.md')) -ReviewFile (New-NIReviewFile) -AllowCapped
        $r2.ExitCode | Should -Be 0
    }

    It 'refuse une approbation qui n est pas relue APPROVED (code 5)' {
        $r = Invoke-NIRun -Fixture (Get-NIFixture -ReviewDecision 'CHANGES_REQUESTED') -ReviewFile (New-NIReviewFile)
        $r.ExitCode | Should -Be 5
        ($r.Log -match 'pr\|merge') | Should -BeFalse
    }

    It 'refuse une fusion qui echoue (code 9) sans l annoncer' {
        $r = Invoke-NIRun -Fixture (Get-NIFixture -MergeOutcome 'failed') -ReviewFile (New-NIReviewFile)
        $r.ExitCode | Should -Be 9
        $r.Out | Should -Not -Match 'fusionnee'
    }

    It 'refuse un corps sans trailer Lane (code 2)' {
        $body = Join-Path $TestDrive 'body-no-lane.md'
        [System.IO.File]::WriteAllText($body, "Refs #6071", (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-NIRun -Fixture (Get-NIFixture) -ReviewFile (New-NIReviewFile) -BodyFile $body
        $r.ExitCode | Should -Be 2
        ($r.Log -match 'pr\|merge') | Should -BeFalse
    }

    It 'approuve avec l identite qui n est pas l auteur et fusionne la tete epinglee' {
        $r = Invoke-NIRun -Fixture (Get-NIFixture) -ReviewFile (New-NIReviewFile)
        $r.ExitCode | Should -Be 0
        # l'approbation est posee par myia-ai-01 (l'auteur de la fixture est 'someone')
        ($r.Log -match 'auth\|token\|--user\|myia-ai-01') | Should -BeTrue
        ($r.Log -match 'pr\|review\|999') | Should -BeTrue
        # la fusion porte --match-head-commit et le message du squash
        ($r.Log -match 'pr\|merge\|999') | Should -BeTrue
        ($r.Log -match '--match-head-commit\|aaaaaaaabbbbbbbbccccccccddddddddeeeeeeee') | Should -BeTrue
        ($r.Log -match '--subject\|docs\(readme\): note de test \(#999\)') | Should -BeTrue
        ($r.Log -match 'DASH ') | Should -BeTrue
    }

    It 'n ecrit rien en dry-run et rend son verdict' {
        $r = Invoke-NIRun -Fixture (Get-NIFixture) -ReviewFile (New-NIReviewFile) -DryRun
        $r.ExitCode | Should -Be 0
        ($r.Log -match 'pr\|review') | Should -BeFalse
        ($r.Log -match 'pr\|merge') | Should -BeFalse
        $r.Out | Should -Match 'VERDICT'
    }

    It 'lit un check qui a tourne deux fois sur son DERNIER run seulement' {
        # CANCELLED puis SUCCESS, meme workflow : le dernier run passe.
        $doubled = @(Get-NIChecks) + @(
            [pscustomobject]@{ name = 'guard'; status = 'COMPLETED'; conclusion = 'CANCELLED'; started_at = '2027-01-01T11:42:34Z'; id = 900; workflow = 'Guard' },
            [pscustomobject]@{ name = 'guard'; status = 'COMPLETED'; conclusion = 'SUCCESS'; started_at = '2027-01-01T11:42:43Z'; id = 901; workflow = 'Guard' }
        )
        $r = Invoke-NIRun -Fixture (Get-NIFixture -Checks $doubled) -ReviewFile (New-NIReviewFile)
        $r.ExitCode | Should -Be 0

        # SUCCESS puis FAILURE, meme workflow : le dernier run est rouge.
        $doubledBad = @(Get-NIChecks) + @(
            [pscustomobject]@{ name = 'guard'; status = 'COMPLETED'; conclusion = 'SUCCESS'; started_at = '2027-01-01T11:42:34Z'; id = 902; workflow = 'Guard' },
            [pscustomobject]@{ name = 'guard'; status = 'COMPLETED'; conclusion = 'FAILURE'; started_at = '2027-01-01T11:42:43Z'; id = 903; workflow = 'Guard' }
        )
        $r2 = Invoke-NIRun -Fixture (Get-NIFixture -Checks $doubledBad) -ReviewFile (New-NIReviewFile)
        $r2.ExitCode | Should -Be 4
    }

    It 'lit le meme nom dans deux workflows differents (les deux sont lus)' {
        # Le 'guard' rouge est dans un workflow, le vert dans un autre : sans le nom
        # de workflow, un seul des deux serait lu. Les deux doivent l'etre.
        $twoWorkflows = @(Get-NIChecks) + @(
            [pscustomobject]@{ name = 'guard'; status = 'COMPLETED'; conclusion = 'FAILURE'; started_at = '2027-01-01T11:42:34Z'; id = 910; workflow = 'Workflow A' },
            [pscustomobject]@{ name = 'guard'; status = 'COMPLETED'; conclusion = 'SUCCESS'; started_at = '2027-01-01T11:42:43Z'; id = 911; workflow = 'Workflow B' }
        )
        $r = Invoke-NIRun -Fixture (Get-NIFixture -Checks $twoWorkflows) -ReviewFile (New-NIReviewFile)
        $r.ExitCode | Should -Be 4
        ($r.Log -match 'pr\|merge') | Should -BeFalse
    }

    It 'refuse un check rouge que ni le profil ni la liste des gates ne nomme (code 4)' {
        $extra = @(Get-NIChecks) + @([pscustomobject]@{ name = 'sync'; status = 'COMPLETED'; conclusion = 'FAILURE'; started_at = '2027-01-01T11:00:00Z'; id = 920; workflow = 'Sync' })
        $r = Invoke-NIRun -Fixture (Get-NIFixture -Checks $extra) -ReviewFile (New-NIReviewFile)
        $r.ExitCode | Should -Be 4
        ($r.Log -match 'pr\|review') | Should -BeFalse
    }

    It 'lit build-and-test annule puis vert sur son dernier run' {
        $rerun = @([pscustomobject]@{ name = 'build-and-test'; status = 'COMPLETED'; conclusion = 'CANCELLED'; started_at = '2027-01-01T09:00:00Z'; id = 0; workflow = 'CI' }) + @(Get-NIChecks)
        $r = Invoke-NIRun -Fixture (Get-NIFixture -Checks $rerun) -ReviewFile (New-NIReviewFile)
        $r.ExitCode | Should -Be 0
    }

    It 'sous-depot : vert = 0, roo-state-manager-windows rouge = 4, un job relance = 0' {
        $sub = 'jsboige/jsboige-mcp-servers'
        $r = Invoke-NIRun -Fixture (Get-NIFixture -Checks (Get-NISubChecks)) -ReviewFile (New-NIReviewFile) -Repo $sub
        $r.ExitCode | Should -Be 0
        ($r.Log -match "pr\|merge\|999\|--repo\|$sub") | Should -BeTrue

        $red = @(Get-NISubChecks)
        ($red | Where-Object { $_.name -eq 'roo-state-manager-windows' }).conclusion = 'FAILURE'
        $r2 = Invoke-NIRun -Fixture (Get-NIFixture -Checks $red) -ReviewFile (New-NIReviewFile) -Repo $sub
        $r2.ExitCode | Should -Be 4
        ($r2.Log -match 'pr\|review') | Should -BeFalse

        $rerun = @([pscustomobject]@{ name = 'roo-state-manager'; status = 'COMPLETED'; conclusion = 'CANCELLED'; started_at = '2027-01-01T09:00:00Z'; id = 1; workflow = 'CI' }) + @(Get-NISubChecks)
        $r3 = Invoke-NIRun -Fixture (Get-NIFixture -Checks $rerun) -ReviewFile (New-NIReviewFile) -Repo $sub
        $r3.ExitCode | Should -Be 0
    }

    It 'refuse une decision de revue illisible (code 5), meme si une ancienne revue REST approuve' {
        $r = Invoke-NIRun -Fixture (Get-NIFixture -ReviewDecisionUnreadable $true) -ReviewFile (New-NIReviewFile)
        $r.ExitCode | Should -Be 5
        ($r.Log -match 'pr\|merge') | Should -BeFalse
    }

    It 'refuse une PR non triviale sur une machine GLM-class (tier-gate, code 1) sans ecrire' {
        $r = Invoke-NIRun -Fixture (Get-NIFixture -Title 'fix(core): un correctif qui ne passe pas dans la liste triviale') `
            -ReviewFile (New-NIReviewFile) -ComputerName 'MYIA-PO-2024'
        $r.ExitCode | Should -Be 1
        ($r.Log -match 'pr\|review') | Should -BeFalse
        ($r.Log -match 'pr\|merge') | Should -BeFalse
    }

    It 'fait le meme chemin sous pwsh 7 (le script ne depend pas de 5.1)' -Skip:(-not (Get-Command pwsh -ErrorAction SilentlyContinue)) {
        $pwshExe = (Get-Command pwsh -ErrorAction SilentlyContinue).Source
        $r = Invoke-NIRun -Fixture (Get-NIFixture) -ReviewFile (New-NIReviewFile) -HostExe $pwshExe
        $r.ExitCode | Should -Be 0
        ($r.Log -match 'pr\|merge\|999') | Should -BeTrue
        ($r.Log -match '--match-head-commit\|aaaaaaaabbbbbbbbccccccccddddddddeeeeeeee') | Should -BeTrue
    }
}
