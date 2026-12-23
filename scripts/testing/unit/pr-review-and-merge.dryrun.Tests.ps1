<#
.SYNOPSIS
    Regression coverage for #5281 (the merge guard must not need a terminal) and
    #5299 (a merge is announced only once it has been read).

.DESCRIPTION
    On ai-01 (10/12/2026 07:55Z) `pr-review-and-merge.ps1 -PrNumber 5273 -DryRun`
    ran under Claude Code's non-interactive terminal: tier and CI were read, then
    step 4 died on `InvokeMethodOnNull` because `Read-Host` returned $null at end of
    input and the code called `$response.ToUpper()` unguarded. Nothing was written,
    but a dry-run could not produce a verdict, and the changes-requested branch would
    have called `gh pr comment` without honouring -DryRun.

    Contract asserted here (#5281):
      1. -DryRun renders a readable verdict with no prompt, no simulated answer, and
         NO write of any kind (no comment, no merge) - exit 0. Exit 0 means "the preflight
         went to its end", NOT a merge green light: state, mergeability and review
         decision are printed on the `mesure :` line, not arbitrated (a PR in
         CHANGES_REQUESTED that is not mergeable exits 0 as well).
      2. Without -DryRun, a closed, empty or absent answer refuses explicitly (exit 3) and
         still writes nothing - no affirmative answer is ever invented. Empty line is a
         change announced in the header: before #5281 it left the item unreviewed without
         a word, and a closed input crashed on InvokeMethodOnNull.
      3. A negative answer posts the changes-requested comment and never merges.
      4. A full "y" run asks for exactly one merge and no comment.
      5. A space-padded answer is neither an approval nor a rejection: the semantics held
         before #5281 are kept (no Trim) - the item stays unreviewed, the merge
         confirmation is asked at the end, and a padded confirmation cancels the merge.
      6. (#5299) A merge is announced - console AND dashboard - only when `gh pr merge`
         returned 0 AND the PR has been read again as MERGED. A failing merge command
         (even if the PR reads MERGED), an exit 0 that merged nothing, an unreadable
         state: exit 1, no "merged" line, and NO dashboard report at all.
      7. (#5299) "branch deleted" is written only when read: the head branch is looked
         up after the merge; "still present" and "not verified" are said as such.

    Method: the script is launched in its own `powershell.exe 5.1` process (it calls
    `exit` at top level, so it cannot run in-process under Pester), with a `gh`
    function stubbed in the driver - PowerShell functions shadow native commands, so
    the stub receives unmangled arguments and logs every invocation. GitHub is thus
    fully simulated and no network or credential is touched. `mcp-call-tool` is stubbed
    the same way (#5299): its arguments are logged, so the dashboard report is asserted
    without an MCP host.

    Hosts (review 6286703746, measured 10/12 on web2): the Pester host is whichever
    PowerShell runs this file, the child interpreter is always `powershell.exe 5.1`.
    Under Windows PowerShell 5.1 as the Pester host, `$proc.ExitCode` comes out EMPTY
    once the three streams are redirected (WaitForExit still returns true) - 0/11 before
    the `$proc.Handle` read was added, 11/11 after; pwsh 7 returns the code in both
    shapes. CI runs the Pester step under pwsh: the 5.1 leg is a local measure.

    A guard that dies comes out as exit 1, not 0: the guard is an advanced script, and
    without `$ErrorActionPreference = 'Stop'` in the driver its unhandled exception let
    the driver run on to `exit $LASTEXITCODE` - 0, left by the `gh` stub (independent
    review 7597341728, measured 10/12: the incident's own shape, InvokeMethodOnNull).

    Excluded from CI? No - unit suite, child processes only, temp-dir effects.

    Contract asserted here (#5313): the sk-agent call passes ONE argument carrying valid
    JSON (`arguments={...}`). Before #5313 the inline form wrote `\"`, which is not a
    PowerShell escape: the argument was split at the first quote and `#` started a
    comment, so mcp-call-tool never received a valid `arguments` value - measured with a
    stub that logs the arguments it receives.

    Method: the script is launched in its own `powershell.exe 5.1` process (it calls
    `exit` at top level, so it cannot run in-process under Pester), with `gh`,
    `mcp-list-tools` and `mcp-call-tool` functions stubbed in the driver - PowerShell
    functions shadow native commands, so the stubs receive unmangled arguments and log
    every invocation. GitHub and sk-agent are thus fully simulated and no network or
    credential is touched.

    Contract asserted here (#5321): the dashboard report is ONE argument of valid JSON
    whatever the PR title carries (tab, control character, quote, backslash), and the head
    branch is looked up under its URL-encoded name. Before #5321 the report content was
    escaped by hand - a tab or another control character in a title made the argument
    invalid JSON and the merge report was lost - and the branch name went raw into the
    `matching-refs` path, where `#` opens a fragment and a bare `%` is an invalid escape,
    so the name never reached the API whole and the line read "not verified" for a branch
    the API could have answered about. The `gh` stub refuses a raw `#` or `%` in that path
    (measured 13/12: gh rejects the URL on a bare `%`, and cuts the lookup at `#`).

    Contract asserted here (#5563): before `gh pr merge --delete-branch`, the guard reads
    `GET /pulls?base=<head branch>&state=open` and refuses while the list is non-empty.
    `--delete-branch` closes every open PR based on the branch - without merge, and it
    cannot be reopened (the base of a closed PR is immutable): rx#5466 shut rx#5534 that
    way on 20/12. The list is read twice - before the tier gate (a dry-run sees the
    refusal, no answer is asked for a doomed merge) and again just before `gh pr merge` (a
    PR stacked during the review or the checklist is still seen). An unreadable list
    refuses: a list not read is not an empty list. -Force does not bypass it. The base
    name goes encoded in the query string (`#`, `%`): the stub rejects a raw `#`, a bare
    `%` and an URL without `state=open`.
#>

$script:IsWindowsHost = ($env:OS -eq 'Windows_NT')

Describe 'Merge guard dry-run without stdin (#5281)' -Skip:(-not $script:IsWindowsHost) {
    BeforeAll {
        $script:RepoRoot = (Resolve-Path "$PSScriptRoot\..\..\..").Path
        $script:GuardPath = Join-Path $script:RepoRoot 'scripts\github\pr-review-and-merge.ps1'
        $script:HostExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        @($script:GuardPath, $script:HostExe) | ForEach-Object { $_ | Should -Exist }

        # Fixture: a trivial, open, green PR of the parent repo (LOC 5, docs title).
        $script:FixturePath = Join-Path $TestDrive 'pr-999.json'
        @'
{
  "number": 999, "state": "open", "merged": false,
  "title": "docs(readme): note de test",
  "body": "fixture", "login": "someone",
  "additions": 4, "deletions": 1, "mergeable": "MERGEABLE",
  "head_ref": "wt/fixture", "base_ref": "main", "head_sha": "abc1234",
  "labels": [],
  "files": [ { "path": "README.md", "additions": 4, "deletions": 1 } ],
  "reviews": [ { "state": "APPROVED" } ],
  "check_runs": [
    { "name": "build-and-test", "status": "completed", "conclusion": "success" },
    { "name": "gitleaks", "status": "completed", "conclusion": "success" },
    { "name": "lane-signature", "status": "completed", "conclusion": "success" },
    { "name": "guard", "status": "completed", "conclusion": "success" },
    { "name": "changes", "status": "completed", "conclusion": "success" },
    { "name": "check-submodule-pointer", "status": "completed", "conclusion": "success" },
    { "name": "monitoring-tests", "status": "completed", "conclusion": "success" },
    { "name": "scheduling-harness", "status": "completed", "conclusion": "success" },
    { "name": "scheduling-rotate-harness", "status": "completed", "conclusion": "success" },
    { "name": "marshall-scripts-pester", "status": "completed", "conclusion": "success" },
    { "name": "marshall-scripts-pester-2", "status": "completed", "conclusion": "success" },
    { "name": "unit-pester", "status": "completed", "conclusion": "success" },
    { "name": "sk-agent-inventory", "status": "completed", "conclusion": "success" },
    { "name": "pester-census", "status": "completed", "conclusion": "success" }
  ]
}
'@ | Set-Content -LiteralPath $script:FixturePath -Encoding UTF8
        # #5695 : les jobs de ci.yml autres que build-and-test, verts, pour les fixtures
        # qui remplacent la liste entière.
        $script:OtherCi = @((Get-Content -Raw -LiteralPath $script:FixturePath -Encoding UTF8 | ConvertFrom-Json).check_runs |
            Where-Object { $_.name -notin @('build-and-test', 'gitleaks', 'lane-signature', 'guard') })

        # #5313 : meme PR, au-dessus du seuil de 50 LOC -> l'etape 3 (revue sk-agent) s'execute.
        $script:BigFixturePath = Join-Path $TestDrive 'pr-999-big.json'
        $bigRaw = (Get-Content -Raw -LiteralPath $script:FixturePath).Replace('"additions": 4', '"additions": 60').Replace('"deletions": 1', '"deletions": 2')
        [System.IO.File]::WriteAllText($script:BigFixturePath, $bigRaw, (New-Object System.Text.UTF8Encoding($false)))

        # Driver: stub `gh` (function beats native command), log every call, splat the
        # requested args into the real guard. The guard's top-level `exit` ends the child.
        $script:DriverPath = Join-Path $TestDrive 'driver.ps1'
        @'
param(
    [Parameter(Mandatory)][string]$Fixture,
    [Parameter(Mandatory)][string]$GhLog,
    [Parameter(Mandatory)][string]$DashLog,
    [Parameter(Mandatory)][string]$McpLog,
    [Parameter(Mandatory)][string]$GuardPath,
    [Parameter(Mandatory)][string]$PrNumber,
    [Parameter(Mandatory)][string]$Mode,
    [ValidateSet('merged', 'failed', 'failed-but-merged', 'exit0-not-merged', 'exit0-reread-fails', 'merged-branch-kept', 'merged-branch-unreadable')]
    [string]$MergeOutcome = 'merged',
    [switch]$Force
)

function global:gh {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$A)
    Add-Content -LiteralPath $GhLog -Value ($A -join '|') -Encoding UTF8
    $global:LASTEXITCODE = 0
    if ($A.Count -ge 1 -and $A[0] -eq 'api') {
        $url = ($A | Where-Object { $_ -match '^"?repos/' } | Select-Object -First 1) -replace '"', ''
        $fx = Get-Content -Raw -LiteralPath $Fixture -Encoding UTF8 | ConvertFrom-Json
        if ($url -match '/files(\?|$)') {
            $fx.files | ForEach-Object { [pscustomobject]@{ path = $_.path; additions = $_.additions; deletions = $_.deletions } | ConvertTo-Json -Compress }
            return
        }
        if ($url -match '/reviews(\?|$)') {
            $fx.reviews | ForEach-Object { [pscustomobject]@{ state = $_.state } | ConvertTo-Json -Compress }
            return
        }
        if ($url -match '/check-runs(\?|$)') {
            $fx.check_runs | ForEach-Object { [pscustomobject]@{ name = $_.name; status = $_.status; conclusion = $_.conclusion } | ConvertTo-Json -Compress }
            return
        }
        if ($url -match '/git/matching-refs/') {
            # #5299 : the head branch, read after the merge. Absent = an EMPTY answer.
            if ($MergeOutcome -eq 'merged-branch-unreadable') { $global:LASTEXITCODE = 1; return }
            # #5321 : un `#` nu ouvre un fragment, un `%` non suivi de deux chiffres
            # hexadecimaux est un echappement invalide - le nom n'arrive jamais entier
            # (mesure 13/12 sur l'API reelle : URL refusee par gh sur un `%` nu, lecture
            # tronquee sur un `#` nu). Le bouchon refuse les deux ; seule la forme encodee passe.
            if ($url.Contains('#') -or $url -match '%(?![0-9A-Fa-f]{2})') { $global:LASTEXITCODE = 1; return }
            if ($MergeOutcome -eq 'merged-branch-kept' -or -not $script:Merged) { "refs/heads/$($fx.head_ref)" }
            return
        }
        if ($url -match '/pulls\?') {
            # #5563 : les PR ouvertes dont la base est la branche de tete. Absente du
            # fixture = liste VIDE (ce que rend l API quand rien n est empile). Un nom
            # nu avec # ou % n arrive jamais entier (#5321) ; state=open est exige.
            if ($fx.stacked_unreadable) { $global:LASTEXITCODE = 1; return }
            if ($url.Contains('#') -or $url -match '%(?![0-9A-Fa-f]{2})' -or $url -notmatch 'state=open') { $global:LASTEXITCODE = 1; return }
            $script:StackedReads++
            $from = 1
            if ($fx.stacked_from_read) { $from = [int]$fx.stacked_from_read }
            if ($script:StackedReads -lt $from) { return }
            foreach ($s in @($fx.stacked_on_head)) {
                if ($s) { [pscustomobject]@{ number = $s.number; state = $s.state; merged_at = $null; head_ref = $s.head_ref; base_ref = $s.base_ref } | ConvertTo-Json -Compress }
            }
            return
        }
        if ($url -match '/pulls/\d+$') {
            # #5299 : the PR is read again after the merge - the read fails on demand, and
            # a stubbed merge that succeeded is what GitHub then answers: MERGED.
            if ($script:Merged -and $MergeOutcome -eq 'exit0-reread-fails') { $global:LASTEXITCODE = 1; return }
            [pscustomobject]@{
                number = $fx.number
                state = if ($script:Merged) { 'closed' } else { $fx.state }
                merged = ($script:Merged -or $fx.merged)
                title = $fx.title
                body = $fx.body; login = $fx.login; additions = $fx.additions; deletions = $fx.deletions
                mergeable = $fx.mergeable; head_ref = $fx.head_ref; base_ref = $fx.base_ref
                head_sha = $fx.head_sha; labels = @($fx.labels)
            } | ConvertTo-Json -Compress
            return
        }
        return
    }
    if ($A.Count -ge 2 -and $A[0] -eq 'pr' -and $A[1] -eq 'diff') { 'diff --git a/README.md b/README.md'; return }
    if ($A.Count -ge 2 -and $A[0] -eq 'pr' -and $A[1] -eq 'merge') {
        # #5299 : gh writes its messages to stderr. A function's "stderr" is its error
        # stream - which the guard's `2>&1` turns into output, as for a native process.
        if ($MergeOutcome -eq 'failed-but-merged') {
            # Scenario, not a measured gh message: GitHub merged, gh still returns non-zero.
            $script:Merged = $true
            $global:LASTEXITCODE = 1
            Write-Error 'gh: something went wrong after the merge' -ErrorAction Continue
            return
        }
        if ($MergeOutcome -eq 'failed') {
            $global:LASTEXITCODE = 1
            Write-Error 'gh: pull request is not mergeable: the base branch policy prohibits the merge' -ErrorAction Continue
            return
        }
        $script:Merged = ($MergeOutcome -ne 'exit0-not-merged')
        Write-Error 'Squashed and merged pull request #999 into main' -ErrorAction Continue
        return
    }
    return
}

# Le bouchon sert DEUX appels distincts du garde, journalises separement :
#  - #5299 : le rapport dashboard -> une ligne par appel (arguments joints) dans $DashLog ;
#  - #5313 : la revue sk-agent -> un bloc `COUNT=n` suivi des n arguments dans $McpLog,
#    ce qui rend mesurable le defaut d'origine (l'ancienne forme inline produisait
#    plusieurs arguments tronques au premier guillemet : `\"` n'est pas un echappement
#    PowerShell). Un seul `arguments=` valide = un seul appel a deux arguments.
function global:mcp-list-tools { '{"tools":[{"name":"run_conversation"}]}' }
function global:mcp-call-tool {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$A)
    Add-Content -LiteralPath $DashLog -Value ($A -join ' ') -Encoding UTF8
    Add-Content -LiteralPath $McpLog -Value ("COUNT=" + $A.Count) -Encoding UTF8
    foreach ($one in $A) { Add-Content -LiteralPath $McpLog -Value $one -Encoding UTF8 }
    $global:LASTEXITCODE = 0
    'stub sk-agent review text'
}

$script:Merged = $false
$script:StackedReads = 0

$guardArgs = @{ PrNumber = [int]$PrNumber }
if ($Mode -eq 'dry') { $guardArgs['DryRun'] = $true }
if ($Force) { $guardArgs['Force'] = $true }
# Un garde qui meurt doit sortir en 1, jamais en 0. Le garde est un script AVANCE (bloc
# param avec attributs) : son exception non rattrapee arrete l'instruction `&` mais pas ce
# pilote, qui arrivait jusqu'a `exit $LASTEXITCODE` - 0, laisse par le bouchon `gh`. C'est la
# forme meme de l'incident #5281 (InvokeMethodOnNull sur entree fermee) : mesure 10/12,
# enfant 5.1 - sans la ligne : sortie 0 ; avec : sortie 1.
$ErrorActionPreference = 'Stop'
& $GuardPath @guardArgs
# `exit` inside a called script only ends THAT script (measured, 5.1) : the guard's
# exit code arrives here as $LASTEXITCODE and must be propagated to the process.
exit $LASTEXITCODE
'@ | Set-Content -LiteralPath $script:DriverPath -Encoding UTF8

        # Runs the driver in a child 5.1 process; stdin comes from a file so that an
        # empty file is a TRUE end-of-input (what Claude Code's terminal gives).
        function Invoke-GuardRun {
            param([string]$Mode, [string]$StdinText, [string]$Fixture = $script:FixturePath, [string]$MergeOutcome = 'merged', [int]$TimeoutMs = 120000, [switch]$Force)

            $tag = [guid]::NewGuid().ToString('N')
            $inFile = Join-Path $TestDrive "stdin-$tag.txt"
            $outFile = Join-Path $TestDrive "out-$tag.txt"
            $errFile = Join-Path $TestDrive "err-$tag.txt"
            $logFile = Join-Path $TestDrive "gh-$tag.log"
            $dashLog = Join-Path $TestDrive "dash-$tag.log"
            $mcpLogFile = Join-Path $TestDrive "mcp-$tag.log"
            [System.IO.File]::WriteAllText($inFile, $StdinText, (New-Object System.Text.UTF8Encoding($false)))
            [System.IO.File]::WriteAllText($logFile, '', (New-Object System.Text.UTF8Encoding($false)))
            [System.IO.File]::WriteAllText($dashLog, '', (New-Object System.Text.UTF8Encoding($false)))
            [System.IO.File]::WriteAllText($mcpLogFile, '', (New-Object System.Text.UTF8Encoding($false)))

            $savedComputer = $env:COMPUTERNAME
            $env:COMPUTERNAME = 'MYIA-AI-01'   # opus tier: the gate is not what is under test
            $driverArgs = @(
                '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $script:DriverPath + '"'),
                '-Fixture', ('"' + $Fixture + '"'), '-GhLog', ('"' + $logFile + '"'), '-DashLog', ('"' + $dashLog + '"'),
                '-McpLog', ('"' + $mcpLogFile + '"'),
                '-GuardPath', ('"' + $script:GuardPath + '"'), '-PrNumber', '999', '-Mode', $Mode,
                '-MergeOutcome', $MergeOutcome
            )
            if ($Force) { $driverArgs += '-Force' }
            try {
                $proc = Start-Process -FilePath $script:HostExe -WindowStyle Hidden -PassThru `
                    -ArgumentList $driverArgs `
                    -RedirectStandardInput $inFile -RedirectStandardOutput $outFile -RedirectStandardError $errFile
                # Handle lu tout de suite (review 6286703746) : quand l'hote Pester est Windows
                # PowerShell 5.1, `$proc.ExitCode` rend VIDE apres WaitForExit des que les trois
                # flux sont rediriges - chaque test echouait sur « Expected N, but got $null ».
                # Lire Handle juste apres Start-Process rend le code attendu ; pwsh 7 le rend dans
                # les deux formes (mesure 10/12, web2, enfant 5.1).
                $null = $proc.Handle
                if (-not $proc.WaitForExit($TimeoutMs)) {
                    try { $proc.Kill() } catch { }
                    throw "merge guard hung for $TimeoutMs ms in mode '$Mode' - a prompt with no input must never block"
                }
            } finally {
                $env:COMPUTERNAME = $savedComputer
            }

            $calls = @(Get-Content -LiteralPath $logFile -ErrorAction SilentlyContinue | Where-Object { $_ })
            # #5313 : le journal sk-agent se lit par blocs `COUNT=n` suivis de n lignes.
            $mcpLines = @(Get-Content -LiteralPath $mcpLogFile -ErrorAction SilentlyContinue)
            $mcpCalls = @()
            $i = 0
            while ($i -lt $mcpLines.Count) {
                if ($mcpLines[$i] -match '^COUNT=(\d+)$') {
                    $n = [int]$Matches[1]
                    $argList = @()
                    if ($n -gt 0) { $argList = @($mcpLines[($i + 1)..($i + $n)]) }
                    $mcpCalls += ,[pscustomobject]@{ Args = $argList }
                    $i += 1 + $n
                } else { $i++ }
            }
            [pscustomobject]@{
                ExitCode = $proc.ExitCode
                Output   = ((Get-Content -LiteralPath $outFile -Raw -ErrorAction SilentlyContinue) + "`n" + (Get-Content -LiteralPath $errFile -Raw -ErrorAction SilentlyContinue))
                Calls    = $calls
                Comments = @($calls | Where-Object { $_ -match '^pr\|comment\|' })
                Merges   = @($calls | Where-Object { $_ -match '^pr\|merge\|' })
                Reports  = @(Get-Content -LiteralPath $dashLog -ErrorAction SilentlyContinue | Where-Object { $_ })
                McpCalls = $mcpCalls
            }
        }

        # #5563 : variante du fixture portant des PR empilees sur la branche de tete.
        # -Rows : @{ number; state; head_ref; base_ref } - -FromRead n : la liste n est
        # rendue qu a partir de la n-ieme lecture (PR empilee PENDANT la revue) ;
        # -Unreadable : la lecture echoue (exit 1).
        function New-StackedFixture {
            param([string]$Name, [object[]]$Rows = @(), [int]$FromRead = 0, [switch]$Unreadable, [string]$HeadRef = 'wt/fixture')
            $path = Join-Path $TestDrive $Name
            $fx = Get-Content -Raw -LiteralPath $script:FixturePath -Encoding UTF8 | ConvertFrom-Json
            $fx.head_ref = $HeadRef
            $fx | Add-Member -NotePropertyName stacked_on_head -NotePropertyValue @($Rows)
            if ($FromRead -gt 0) { $fx | Add-Member -NotePropertyName stacked_from_read -NotePropertyValue $FromRead }
            if ($Unreadable) { $fx | Add-Member -NotePropertyName stacked_unreadable -NotePropertyValue $true }
            [System.IO.File]::WriteAllText($path, ($fx | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))
            return $path
        }
    }

    It 'dry-run renders a verdict with no prompt and no write' {
        $r = Invoke-GuardRun -Mode 'dry' -StdinText ''

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match 'VERDICT \(dry-run\)'
        $r.Output | Should -Match 'non effectue'
        $r.Output | Should -Match 'aucune ecriture'
        $r.Output | Should -Not -Match 'InvokeMethodOnNull'
        # The checklist is never prompted in a dry-run: no answer was simulated.
        $r.Output | Should -Not -Match 'press Y to approve'
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
        # The measured conditions were really read (stub was exercised, not bypassed).
        @($r.Calls | Where-Object { $_ -match '/check-runs' }).Count | Should -BeGreaterThan 0
    }

    It 'closed input without -DryRun refuses explicitly and writes nothing' {
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ''

        $r.ExitCode | Should -Be 3
        $r.Output | Should -Match '\[REFUSED\]'
        $r.Output | Should -Match 'entree fermee ou reponse vide'
        $r.Output | Should -Not -Match 'InvokeMethodOnNull'
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
    }

    It 'an empty line is not an answer either (exit 3, nothing written)' {
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("`r`n" * 8)

        $r.ExitCode | Should -Be 3
        # Refused at the FIRST item: the other prompts were never reached.
        $r.Output | Should -Match "\[REFUSED\] aucune reponse pour 'No code deletion without proof'"
        $r.Output | Should -Not -Match 'Some checks were skipped'
        $r.Output | Should -Not -Match 'InvokeMethodOnNull'
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
    }

    It 'a negative answer posts the changes-requested comment and never merges' {
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("n`r`n" * 8)

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'Review failed'
        $r.Output | Should -Not -Match 'InvokeMethodOnNull'
        $r.Comments.Count | Should -Be 1
        ($r.Comments -join "`n") | Should -Match 'Changes Requested'
        $r.Merges.Count | Should -Be 0
    }

    It 'a full approval asks for exactly one merge and no comment' {
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8)

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match 'Review Complete'
        $r.Merges.Count | Should -Be 1
        ($r.Merges -join "`n") | Should -Match '--squash'
        $r.Comments.Count | Should -Be 0
        # #5299 : the merge is announced because it was READ, and reported once, as DONE.
        $r.Output | Should -Match 'PR #999 merged \(gh exit 0, state re-read: MERGED\)'
        $r.Output | Should -Match 'branch wt/fixture: not found in jsboige/roo-extensions after merge'
        $r.Reports.Count | Should -Be 1
        ($r.Reports -join "`n") | Should -Match '"tags":\["DONE","pr-merge"\]'
        ($r.Reports -join "`n") | Should -Match 'state re-read MERGED'
        ($r.Reports -join "`n") | Should -Not -Match 'ERROR'
    }

    It 'skipped items, then a closed input at the merge confirmation, refuse and write nothing' {
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("s`r`n" * 8)

        $r.ExitCode | Should -Be 3
        $r.Output | Should -Match 'Some checks were skipped'
        $r.Output | Should -Match 'aucune reponse a la confirmation de fusion'
        $r.Output | Should -Match '\[REFUSED\]'
        $r.Output | Should -Not -Match 'InvokeMethodOnNull'
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
    }

    It 'an empty line at the merge confirmation is not a confirmation either (exit 3, nothing written)' {
        # Before #5281 this answer said "Merge cancelled." (exit 1). Announced change: an
        # empty line is not a consent, it refuses like a closed input.
        $r = Invoke-GuardRun -Mode 'apply' -StdinText (("s`r`n" * 8) + "`r`n")

        $r.ExitCode | Should -Be 3
        $r.Output | Should -Match 'Some checks were skipped'
        $r.Output | Should -Match 'aucune reponse a la confirmation de fusion'
        $r.Output | Should -Not -Match 'Merge cancelled'
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
    }

    It 'a space-padded approval is not an approval: the item stays unreviewed' {
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("  y  `r`n" * 8)

        # Nothing approved: the 8 items are skipped, the confirmation is asked, input ends there.
        $r.ExitCode | Should -Be 3
        $r.Output | Should -Match 'Some checks were skipped'
        $r.Output | Should -Match 'aucune reponse a la confirmation de fusion'
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
    }

    It 'a space-padded rejection is not a rejection: no comment is posted' {
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("  n  `r`n" * 8)

        $r.ExitCode | Should -Be 3
        $r.Output | Should -Match 'Some checks were skipped'
        $r.Output | Should -Not -Match 'Review failed'
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
    }

    It 'a space-padded confirmation cancels the merge' {
        $r = Invoke-GuardRun -Mode 'apply' -StdinText (("s`r`n" * 8) + "  y  `r`n")

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'Merge cancelled\.'
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
    }

    It 'dry-run exit 0 is not a merge green light: CHANGES_REQUESTED and non-mergeable exit 0 too' {
        # Same PR, refused by its reviewer and not mergeable. Nothing in the dry-run preflight
        # evaluates these two fields: they are PRINTED on the `mesure :` line, and exit 0 only
        # says the preflight went to its end (review 6286703746).
        $red = Join-Path $TestDrive 'pr-999-red.json'
        $raw = Get-Content -Raw -LiteralPath $script:FixturePath
        $raw = $raw.Replace('"MERGEABLE"', '"CONFLICTING"').Replace('"APPROVED"', '"CHANGES_REQUESTED"')
        [System.IO.File]::WriteAllText($red, $raw, (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-GuardRun -Mode 'dry' -StdinText '' -Fixture $red

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match 'VERDICT \(dry-run\)'
        $r.Output | Should -Match 'mergeable=CONFLICTING'
        $r.Output | Should -Match 'review=CHANGES_REQUESTED'
        $r.Output | Should -Match 'aucune ecriture'
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
    }

    # --- #5299 : a merge is announced only once it has been read -------------------

    It 'a failing gh pr merge exits 1, announces no merge and calls no dashboard (#5299)' {
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -MergeOutcome 'failed'

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'Merge NOT confirmed'
        $r.Output | Should -Match 'gh pr merge exit code : 1'
        # The state is READ, not assumed from the exit code - and gh's own message is kept.
        $r.Output | Should -Match 'OPEN \(not merged\)'
        $r.Output | Should -Match 'pull request is not mergeable'
        $r.Output | Should -Not -Match 'PR merged and branch deleted'
        $r.Output | Should -Not -Match 'PR #999 merged'
        $r.Output | Should -Not -Match '=== Review Complete ==='
        $r.Merges.Count | Should -Be 1
        $r.Comments.Count | Should -Be 0
        # Before #5299 this run announced "PR merged and branch deleted" and sent
        # "PR #999 Merged" tagged DONE - and exited 0 under `powershell -File` with a
        # native gh (measured 11/12, 5.1 and 7.7). Nothing reaches the dashboard now.
        $r.Reports.Count | Should -Be 0
    }

    It 'exit 0 from gh is not enough: a PR still read OPEN exits 1 (#5299)' {
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -MergeOutcome 'exit0-not-merged'

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'Merge NOT confirmed'
        $r.Output | Should -Match 'gh pr merge exit code : 0'
        $r.Output | Should -Match 'OPEN \(not merged\)'
        $r.Output | Should -Not -Match 'PR #999 merged'
        $r.Output | Should -Not -Match '=== Review Complete ==='
        $r.Reports.Count | Should -Be 0
    }

    It 'exit 0 with a state that cannot be read is not a confirmed merge either (#5299)' {
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -MergeOutcome 'exit0-reread-fails'

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'Merge NOT confirmed'
        $r.Output | Should -Match 'unreadable'
        $r.Output | Should -Not -Match 'PR #999 merged'
        $r.Reports.Count | Should -Be 0
    }

    It 'a non-zero code stays an error even when the PR reads MERGED (#5299)' {
        # Issue point 1: a non-zero `gh pr merge` is an error, whatever the state says.
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -MergeOutcome 'failed-but-merged'

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'Merge NOT confirmed'
        $r.Output | Should -Match 'gh pr merge exit code : 1'
        $r.Output | Should -Match 'state re-read\s+: MERGED'
        $r.Output | Should -Not -Match 'PR #999 merged'
        $r.Output | Should -Not -Match '=== Review Complete ==='
        $r.Reports.Count | Should -Be 0
    }

    It '"branch deleted" is written only when read: a branch still present is said present (#5299)' {
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -MergeOutcome 'merged-branch-kept'

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match 'branch wt/fixture: still present'
        $r.Output | Should -Not -Match 'not found in'
        ($r.Reports -join "`n") | Should -Match 'branch wt/fixture still present'
    }

    It 'a head branch that cannot be read is "not verified", never "deleted" (#5299)' {
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -MergeOutcome 'merged-branch-unreadable'

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match 'branch wt/fixture: not verified \('
        $r.Output | Should -Not -Match 'not found in'
    }

    It 'mcp-call-tool receives ONE valid JSON argument, not a split at the first quote (#5313)' {
        # Before #5313 the line read arguments="{\"prompt\": ...}" : `\"` is not a
        # PowerShell escape, the string ended at the first quote and `#` opened a comment.
        # The stub receives the arguments unmangled (function beats native command) and
        # logs how many it got - the old form produced several truncated ones.
        $r = Invoke-GuardRun -Mode 'dry' -StdinText '' -Fixture $script:BigFixturePath

        $r.ExitCode | Should -Be 0
        $r.McpCalls.Count | Should -Be 1
        $call = $r.McpCalls[0]
        $call.Args.Count | Should -Be 2
        $call.Args[0] | Should -Be 'tool=run_conversation'
        $call.Args[1] | Should -Match '^arguments=\{'
        $json = $call.Args[1].Substring('arguments='.Length)
        $obj = $json | ConvertFrom-Json   # throws if the argument is not valid JSON
        $obj.conversation | Should -Be 'code-review'
        $obj.prompt | Should -Match 'Review this PR with a focus on INTEGRATION'
        # JSON escaping round-trips the structure: real newlines after parsing, quotes kept.
        $obj.prompt | Should -Match '(?m)^VERDICT: APPROVE / REQUEST_CHANGES / COMMENT\.$'
        $obj.prompt | Should -Match 'CRITICAL PATTERNS TO HUNT'
        # and the dry-run still wrote nothing
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
    }

    # --- #5321 : the merge report reaches the dashboard, the branch is read -------------

    It 'the dashboard report is one JSON argument even when the title carries a tab, a control character, a quote and a backslash (#5321)' {
        # Before #5321 the content was escaped by hand (`\`, `"`, CR, LF only): a tab or
        # another control character in a title made the argument invalid JSON and the merge
        # report was lost - the merge itself was done.
        # JSON escapes in the fixture: \t = TAB, \u0001 = a control character.
        $odd = Join-Path $TestDrive 'pr-999-odd-title.json'
        $raw = (Get-Content -Raw -LiteralPath $script:FixturePath).Replace('"title": "docs(readme): note de test",', '"title": "docs(readme): note\tde test \u0001 vers \"C:\\tmp%dir\"",')
        [System.IO.File]::WriteAllText($odd, $raw, (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -Fixture $odd

        $r.ExitCode | Should -Be 0
        $r.Merges.Count | Should -Be 1
        $report = @($r.Reports | Where-Object { $_ -match '^tool=roosync_dashboard arguments=' })
        $report.Count | Should -Be 1
        $json = $report[0].Substring('tool=roosync_dashboard arguments='.Length)
        # RFC 8259 : aucun caractere de controle brut (U+0000-U+001F) dans une chaine
        # JSON. Le ConvertFrom-Json de l'hote pwsh les accepte ; le consommateur reel
        # (JSON.parse, strict) les refuse - c'est lui que l'assertion modele.
        $json -match '[\x00-\x1F]' | Should -BeFalse
        $obj = $json | ConvertFrom-Json   # throws if the argument is not valid JSON
        $obj.action | Should -Be 'append'
        $obj.type | Should -Be 'workspace'
        @($obj.tags) | Should -Be @('DONE', 'pr-merge')
        # The title comes back whole: real TAB and control character, quote and backslash kept.
        $obj.content.Contains("**Title:** docs(readme): note`tde test ") | Should -BeTrue
        $obj.content.Contains([string][char]1) | Should -BeTrue
        $obj.content.Contains('vers "C:\tmp%dir"') | Should -BeTrue
        $obj.content | Should -Match 'state re-read MERGED'
    }

    It 'a head branch carrying # and % is looked up under its encoded name, so it is read, not "not verified" (#5321)' {
        # Before #5321 the name went raw into the matching-refs path. `#` opens a fragment
        # and a bare `%` is an invalid escape, so the name never reached the API whole
        # (measured 13/12: gh rejects the URL on a bare `%`, and cuts the lookup at `#`).
        # For this name the line read "not verified" - an honest fallback, but a wrong finding.
        $odd = Join-Path $TestDrive 'pr-999-odd-branch.json'
        $raw = (Get-Content -Raw -LiteralPath $script:FixturePath).Replace('"head_ref": "wt/fixture"', '"head_ref": "wt/100%pct#7"')
        [System.IO.File]::WriteAllText($odd, $raw, (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -Fixture $odd

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match 'branch wt/100%pct#7: not found in jsboige/roo-extensions after merge'
        $r.Output | Should -Not -Match 'not verified'
        $lookup = @($r.Calls | Where-Object { $_ -match '/git/matching-refs/' })
        $lookup.Count | Should -Be 1
        # Encoded segment by segment, `/` kept: %25 = `%`, %23 = `#`.
        $lookup[0] | Should -Match '/git/matching-refs/heads/wt/100%25pct%237'
        $lookup[0] | Should -Not -Match '/heads/wt/100%pct#7'
    }

    # --- #5579 : garde côté fusion (base hors main, gates requises absentes) -------

    It 'a stacked PR (base is not main) is refused and the cause is named (#5579)' {
        # A stacked PR (base wt/...) used to merge with mergeable_state: clean while
        # none of the four gates had run on its head. The guard refuses it.
        $stacked = Join-Path $TestDrive 'pr-999-stacked.json'
        $raw = (Get-Content -Raw -LiteralPath $script:FixturePath).Replace('"base_ref": "main"', '"base_ref": "wt/5564-search-census"')
        [System.IO.File]::WriteAllText($stacked, $raw, (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-GuardRun -Mode 'dry' -StdinText '' -Fixture $stacked

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'STACKED-BASE'
        $r.Output | Should -Match 'wt/5564-search-census'
        $r.Output | Should -Match "not 'main'"
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
        $r.Reports.Count | Should -Be 0
    }

    It 'a head without the required gates is refused and the missing gates are named (#5579)' {
        # Head carries build-and-test only (gitleaks, lane-signature, guard never ran):
        # before #5579 the CI step passed on build-and-test alone and the merge went on.
        $nogates = Join-Path $TestDrive 'pr-999-nogates.json'
        $fx = Get-Content -Raw -LiteralPath $script:FixturePath -Encoding UTF8 | ConvertFrom-Json
        $fx.check_runs = @(@{ name = 'build-and-test'; status = 'completed'; conclusion = 'success' })
        [System.IO.File]::WriteAllText($nogates, ($fx | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -Fixture $nogates

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'Required gate check-run\(s\) absent'
        $r.Output | Should -Match 'secret-scan \(gitleaks\)'
        $r.Output | Should -Match 'lane-signature'
        $r.Output | Should -Match 'pr-negation-autoclose \(guard\)'
        $r.Output | Should -Not -Match '  - ci \(build-and-test\)'
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
        $r.Reports.Count | Should -Be 0
    }

    It 'the four gates on a main-based head pass the guard and the merge proceeds (#5579)' {
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8)

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match 'CI passed'
        $r.Output | Should -Not -Match 'STACKED-BASE'
        $r.Output | Should -Not -Match 'Required gate check-run'
        $r.Merges.Count | Should -Be 1
    }

    # --- #5579 revue ai-01 (21/12) : la garde classe Status/Conclusion des gates -----

    It 'a failed gate is refused, named, and not bypassable by -Force (#5579)' {
        # gitleaks FAILURE with build-and-test green: the presence-only guard let it merge.
        $failed = Join-Path $TestDrive 'pr-999-failed-gate.json'
        $fx = Get-Content -Raw -LiteralPath $script:FixturePath -Encoding UTF8 | ConvertFrom-Json
        $fx.check_runs = @(
            @{ name = 'build-and-test'; status = 'completed'; conclusion = 'success' },
            @{ name = 'gitleaks'; status = 'completed'; conclusion = 'failure' },
            @{ name = 'lane-signature'; status = 'completed'; conclusion = 'success' },
            @{ name = 'guard'; status = 'completed'; conclusion = 'success' }
        ) + $script:OtherCi
        [System.IO.File]::WriteAllText($failed, ($fx | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -Fixture $failed

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'Required gate\(s\) did not pass'
        $r.Output | Should -Match 'secret-scan \(gitleaks\) \[COMPLETED/FAILURE\]'
        $r.Output | Should -Not -Match 'CI passed'
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
        $r.Reports.Count | Should -Be 0

        $rf = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -Fixture $failed -Force
        $rf.ExitCode | Should -Be 1
        $rf.Output | Should -Match 'not bypassable by -Force'
        $rf.Merges.Count | Should -Be 0
    }

    It 'a red unit-pester stops the merge although build-and-test is green or skipped (#5695)' -ForEach @(
        @{ Bat = 'success' }, @{ Bat = 'skipped' }
    ) {
        $red = Join-Path $TestDrive "pr-999-red-unit-pester-$Bat.json"
        $fx = Get-Content -Raw -LiteralPath $script:FixturePath -Encoding UTF8 | ConvertFrom-Json
        ($fx.check_runs | Where-Object { $_.name -eq 'build-and-test' }).conclusion = $Bat
        ($fx.check_runs | Where-Object { $_.name -eq 'unit-pester' }).conclusion = 'failure'
        [System.IO.File]::WriteAllText($red, ($fx | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -Fixture $red

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'ci \(unit-pester\) \[COMPLETED/FAILURE\]'
        $r.Merges.Count | Should -Be 0
    }

    It 'a skipped build-and-test with every other job green merges (#5695)' {
        $skip = Join-Path $TestDrive 'pr-999-skipped-bat.json'
        $fx = Get-Content -Raw -LiteralPath $script:FixturePath -Encoding UTF8 | ConvertFrom-Json
        ($fx.check_runs | Where-Object { $_.name -eq 'build-and-test' }).conclusion = 'skipped'
        [System.IO.File]::WriteAllText($skip, ($fx | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -Fixture $skip

        $r.ExitCode | Should -Be 0
        $r.Merges.Count | Should -Be 1
    }

    It 'a pending gate blocks without -Force and follows the -Force rule (#5579)' {
        $pending = Join-Path $TestDrive 'pr-999-pending-gate.json'
        $fx = Get-Content -Raw -LiteralPath $script:FixturePath -Encoding UTF8 | ConvertFrom-Json
        $fx.check_runs = @(
            @{ name = 'build-and-test'; status = 'completed'; conclusion = 'success' },
            @{ name = 'gitleaks'; status = 'completed'; conclusion = 'success' },
            @{ name = 'lane-signature'; status = 'in_progress'; conclusion = $null },
            @{ name = 'guard'; status = 'completed'; conclusion = 'success' }
        ) + $script:OtherCi
        [System.IO.File]::WriteAllText($pending, ($fx | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -Fixture $pending

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'Required gate\(s\) still pending'
        $r.Output | Should -Match 'lane-signature \[IN_PROGRESS\]'
        $r.Output | Should -Not -Match 'CI passed'
        $r.Merges.Count | Should -Be 0

        $rf = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -Fixture $pending -Force
        $rf.ExitCode | Should -Be 0
        $rf.Output | Should -Match 'proceeding with pending gate'
        $rf.Merges.Count | Should -Be 1
    }

    It 'a skipped security gate is refused as not verified (#5579)' {
        $skipped = Join-Path $TestDrive 'pr-999-skipped-gate.json'
        $fx = Get-Content -Raw -LiteralPath $script:FixturePath -Encoding UTF8 | ConvertFrom-Json
        $fx.check_runs = @(
            @{ name = 'build-and-test'; status = 'completed'; conclusion = 'success' },
            @{ name = 'gitleaks'; status = 'completed'; conclusion = 'skipped' },
            @{ name = 'lane-signature'; status = 'completed'; conclusion = 'success' },
            @{ name = 'guard'; status = 'completed'; conclusion = 'success' }
        ) + $script:OtherCi
        [System.IO.File]::WriteAllText($skipped, ($fx | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -Fixture $skipped

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'Required gate\(s\) did not pass'
        $r.Output | Should -Match 'secret-scan \(gitleaks\) \[COMPLETED/SKIPPED\]'
        $r.Output | Should -Not -Match 'CI passed'
        $r.Merges.Count | Should -Be 0
    }

    # --- #5563 : une PR empilée au-dessus — refus de --delete-branch -----------------

    It 'a PR with an open PR stacked on its head branch is refused before the merge, the stacked PR is named, nothing is written (#5563)' {
        # rx#5466 was merged with --delete-branch: rx#5534, based on its branch, was shut by
        # GitHub two seconds later - not merged, and impossible to reopen.
        $above = New-StackedFixture -Name 'pr-999-stacked-above.json' -Rows @(
            @{ number = 5578; state = 'open'; head_ref = 'wt/5564-census-followups'; base_ref = 'wt/fixture' }
        )
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -Fixture $above

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'STACKED-ABOVE'
        $r.Output | Should -Match "1 open pull request\(s\) list 'wt/fixture' as their base"
        $r.Output | Should -Match '#5578 \(wt/5564-census-followups\)'
        $r.Output | Should -Match "Retarget each of them to 'main' first"
        # Refused before the checklist: no human answer was consumed for a doomed merge.
        $r.Output | Should -Not -Match 'press Y to approve'
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
        $r.Reports.Count | Should -Be 0
    }

    It 'dry-run refuses the same case: the refusal is read before the merge, not discovered at it (#5563)' {
        $above = New-StackedFixture -Name 'pr-999-stacked-above-dry.json' -Rows @(
            @{ number = 5578; state = 'open'; head_ref = 'wt/5564-census-followups'; base_ref = 'wt/fixture' }
        )
        $r = Invoke-GuardRun -Mode 'dry' -StdinText '' -Fixture $above

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'STACKED-ABOVE'
        $r.Output | Should -Match '#5578 \(wt/5564-census-followups\)'
        $r.Output | Should -Not -Match 'VERDICT \(dry-run\)'
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
        $r.Reports.Count | Should -Be 0
    }

    It 'a PR stacked DURING the review is still refused: the list is read again just before gh pr merge (#5563)' {
        # First read (before the tier gate): empty. The stacked PR appears afterwards - the
        # checklist runs, and the read that guards the write refuses.
        $late = New-StackedFixture -Name 'pr-999-stacked-late.json' -FromRead 2 -Rows @(
            @{ number = 6001; state = 'open'; head_ref = 'wt/late-child'; base_ref = 'wt/fixture' }
        )
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -Fixture $late

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'press Y to approve'
        $r.Output | Should -Match 'STACKED-ABOVE'
        $r.Output | Should -Match '#6001 \(wt/late-child\)'
        @($r.Calls | Where-Object { $_ -match '/pulls\?base=' }).Count | Should -Be 2
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
        $r.Reports.Count | Should -Be 0
    }

    It 'a stacked list that cannot be read is refused, never taken for an empty list (#5563)' {
        $unreadable = New-StackedFixture -Name 'pr-999-stacked-unreadable.json' -Unreadable
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -Fixture $unreadable

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'STACKED-ABOVE'
        $r.Output | Should -Match 'could not be read'
        $r.Output | Should -Not -Match 'press Y to approve'
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
        $r.Reports.Count | Should -Be 0
    }

    It '-Force does not bypass the refusal: a shut PR cannot be reopened (#5563)' {
        $above = New-StackedFixture -Name 'pr-999-stacked-above-force.json' -Rows @(
            @{ number = 5578; state = 'open'; head_ref = 'wt/5564-census-followups'; base_ref = 'wt/fixture' }
        )
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -Fixture $above -Force

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'STACKED-ABOVE'
        $r.Merges.Count | Should -Be 0
    }

    It 'a closed PR, or a PR of another base, in the answer is not a stacked PR: the merge proceeds (#5563)' {
        # The gh CLI can drop a query-string filter (review #4616): the answer is re-read
        # on the base AND the open state - only an OPEN PR of THIS base is at risk.
        $noise = New-StackedFixture -Name 'pr-999-stacked-noise.json' -Rows @(
            @{ number = 9001; state = 'closed'; head_ref = 'wt/old-child'; base_ref = 'wt/fixture' },
            @{ number = 9002; state = 'open'; head_ref = 'wt/other-child'; base_ref = 'wt/somewhere-else' }
        )
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -Fixture $noise

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Not -Match 'STACKED-ABOVE'
        $r.Merges.Count | Should -Be 1
    }

    It 'with nothing stacked the list is read under the encoded head name, at both reads, and the merge proceeds (#5563)' {
        $odd = New-StackedFixture -Name 'pr-999-odd-branch-stacked.json' -HeadRef 'wt/100%pct#7'
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8) -Fixture $odd

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Not -Match 'STACKED-ABOVE'
        $r.Merges.Count | Should -Be 1
        $reads = @($r.Calls | Where-Object { $_ -match '/pulls\?base=' })
        $reads.Count | Should -Be 2
        foreach ($read in $reads) {
            # Encoded: %2F = `/`, %25 = `%`, %23 = `#`.
            $read | Should -Match '/pulls\?base=wt%2F100%25pct%237&state=open'
            $read | Should -Not -Match '[#]'
        }
    }
}
