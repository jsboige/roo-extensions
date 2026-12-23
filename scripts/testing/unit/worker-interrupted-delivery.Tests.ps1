# Unit tests - a run cut by an API error after pushing its work is not "no actionable result produced" (#5450)
#
# Run of 15/12 on #5431 (myia-ai-01): the agent pushed its submodule branch and opened its
# PR itself (jsboige/jsboige-mcp-servers#2219), its last turn was cut by an API error, the
# launcher posted "[RESULT] myia-ai-01:roo-extensions: FAIL - no actionable result produced",
# and the coordinator read a run to redispatch.
#
# Measured cause: the #3560 reconciliation (Get-DeliveredArtifacts) recognises a PR only when
# its AUTHOR equals `git config user.name` of the worktree. On the coordinator's seat the
# worker posts as `jsboige` while git user.name is `myia-ai-01`: there the comparison can
# never match.
#
# Stages:
# - the [RESULT] verdict chain of Mark-TaskAsComplete and the two helpers are extracted by
#   AST and run with stubbed inputs (no GitHub call) - every platform;
# - Get-RunProvenance runs against real temporary git repositories - every platform;
# - the phantom-pointer guard itself runs on a parent repository with a real submodule, the
#   replay end to end - Windows only (`cmd /c`), like worker-rescue-delivered-content.
#
# Positive control (measured by mutation, 16/12): on the worker of origin/main 45 of the 48
# tests are red - the 3 that pass are so by design (the parse, the #3560 control, the
# unchanged stream verdict and exit code). Each of the 15 single-site mutations of the first
# commit (b259925a: verdict clauses, created-since, head condition, OPEN state, guard's
# record, lock hold, claim window, exit without a lane, default-branch tip, call-site gate,
# provenance record, second repository, verdict wiring, author read) turned the file red on
# that commit; each of the 4 single-site mutations of the review fix (null guard of the branch
# name, try/catch around the record, claim pattern anchored at body start, trailing separator
# stripped) turns it red on this head.
# Follow-up (review of rx#5465, 16/12): the 6 tests of "unverified" (8 red on the previous
# head 42b4906b, 46 passed) make a listing error say so instead of the plain FAIL.
#
# Usage:
#   pwsh -NoProfile -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/worker-interrupted-delivery.Tests.ps1

BeforeAll {
    $script:workerScript = (Resolve-Path -Path "$PSScriptRoot/../../scheduling/start-claude-worker.ps1").Path
    $tokens = $null
    $script:parseErrors = $null
    $script:ast = [System.Management.Automation.Language.Parser]::ParseFile($script:workerScript, [ref]$tokens, [ref]$script:parseErrors)
    $script:content = Get-Content $script:workerScript -Raw

    # Pester 6: a helper defined at the top level of a test file fails the container - define it here.
    function Get-WorkerFn([string]$Name) {
        $predicate = [scriptblock]::Create("param(`$node) `$node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and `$node.Name -eq '$Name'")
        $script:ast.FindAll($predicate, $true) | Select-Object -First 1
    }

    $script:fn = @{}
    foreach ($name in 'Test-WorktreeUsable', 'Get-RunProvenance', 'Get-InterruptedDelivery', 'Get-DeliveredArtifacts',
            'Mark-TaskAsComplete', 'Report-Results', 'Reset-PhantomSubmodulePointers') {
        $script:fn[$name] = Get-WorkerFn $name
    }
    # The [RESULT] verdict chain: the if-statement whose first condition is `$Success -and $PrUrl`.
    $script:verdictIf = $null
    if ($script:fn['Mark-TaskAsComplete']) {
        $script:verdictIf = $script:fn['Mark-TaskAsComplete'].FindAll({
            param($node)
            $node -is [System.Management.Automation.Language.IfStatementAst] -and
                $node.Clauses[0].Item1.Extent.Text -eq '$Success -and $PrUrl'
        }, $true) | Select-Object -First 1
    }

    # The worker reads git through `& cmd /c "..."` (#3731). The CI runner is Linux, where
    # cmd.exe does not exist: replay the same command string through sh there.
    if ([IO.Path]::DirectorySeparatorChar -ne '\') {
        function cmd {
            param([string]$Flag, [string]$Line)
            sh -c (($Line -replace '""', '"') -replace '2>nul', '2>/dev/null')
        }
    }

    $script:LogLines = @()
    function Write-Log { param($Message, $Level) $script:LogLines += [pscustomobject]@{ Level = "$Level"; Message = "$Message" } }
    function Get-Sha8([string]$Sha) { if ($Sha) { $Sha.Substring(0, [Math]::Min(8, $Sha.Length)) } else { '' } }
    function Save-PhantomRescueMarker { param($Ref) $script:LogLines += [pscustomobject]@{ Level = 'MARKER'; Message = 'Save-PhantomRescueMarker' } }

    # The REST modules the worker dot-sources (gh-pull-requests.ps1, gh-issues.ps1) are
    # replaced by recorders: the default leg of the pass is measured, never sent. The answer
    # is an object, or a scriptblock that builds it per repository.
    $script:PrSummaryCalls = @()
    $script:PrSummaryAnswer = $null
    function Get-PullRequestSummary {
        param($Repo, $Head, $State, $MaxCount, $CreatedSince, [switch]$IncludeBody)
        $script:PrSummaryCalls += [pscustomobject]@{ Repo = $Repo; State = $State; IncludeBody = [bool]$IncludeBody; CreatedSince = $CreatedSince }
        $answer = $script:PrSummaryAnswer
        if ($answer -is [scriptblock]) { $answer = & $answer $Repo }
        return $answer
    }
    $script:IssueCommentsCalls = @()
    $script:IssueCommentsAnswer = $null
    function Get-IssueComments {
        param($Repo, $Number, $MaxPages)
        $script:IssueCommentsCalls += [pscustomobject]@{ Repo = $Repo; Number = $Number }
        return $script:IssueCommentsAnswer
    }

    # The functions under test go through the shared loader (#5519), after the stubs above:
    # its callee check reads what is defined at that moment.
    $null = . (Join-Path $PSScriptRoot 'Import-WorkerFunctions.ps1') -Name @(
        'Test-WorktreeUsable', 'Get-RunProvenance', 'Get-InterruptedDelivery', 'Get-DeliveredArtifacts',
        'Get-PullRequestRunTie')

    # Runs the extracted verdict chain with the given inputs and returns what it decided.
    function Invoke-Verdict {
        param(
            [bool]$Success,
            [string]$PrUrl = $null,
            [array]$DeliveredArtifacts = @(),
            [object]$InterruptedDelivery = $null
        )
        $MachineId = 'myia-test:roo-extensions'
        $HoldLock = $false
        $Body = $null
        $script:PhantomRescueRefused = $null
        $script:RescuedSubmoduleBranches = @()
        . ([scriptblock]::Create($script:verdictIf.Extent.Text))
        [PSCustomObject]@{ Body = $Body; HoldLock = $HoldLock }
    }

    function New-TestRepo([string]$Path) {
        New-Item -ItemType Directory -Path $Path -Force | Out-Null
        git -C $Path init -q 2>$null | Out-Null
        git -C $Path -c user.name=t -c user.email=t@example.test -c commit.gpgsign=false commit -q --allow-empty -m init 2>$null | Out-Null
    }

    # The measured facts of the run (issue #5431 thread, PR jsboige/jsboige-mcp-servers#2219).
    # `id` is what the phantom guard names a rescue branch after; PowerShell does not
    # distinguish $Task from $task.
    $script:task = [pscustomobject]@{ issueNumber = 5431; id = 'github-5431' }
    $script:runStart = [DateTime]'2026-12-15T10:44:13Z'      # worker-20261215-114413.log: 11:44:13 local, UTC+1
    $script:lane = 'myia-ai-01:roo-extensions'
    $script:pr2219 = [pscustomobject]@{
        Number      = 2219
        Url         = 'https://github.com/jsboige/jsboige-mcp-servers/pull/2219'
        Title       = 'perf(rsm): cut the cold start and instrument the PG mailbox read (roo-extensions #5431)'
        Body        = 'Closes roo-extensions #5431'
        HeadRefName = 'wt/5431-pg-inbox-perf'
        CreatedAt   = '2026-12-15T20:16:43Z'
        AuthorLogin = 'jsboige'                               # the login the worker posts with on ai-01
        State       = 'OPEN'
        HeadSha     = '5e76658e58719c8131d688c02aed6b01f433c0b9'
    }
    $script:okEmpty = { param($repository) return [pscustomobject]@{ Ok = $true; Items = @(); Error = $null } }
    $script:noComments = { param($issueNumber) return @() }
    $script:prProvider = {
        param($repository)
        if ($repository -eq 'jsboige/jsboige-mcp-servers') { return @($script:pr2219) }
        return @()
    }

    function Get-Evidence {
        param($Provenance, $PrListProvider = $script:prProvider, $IssueCommentsProvider = $script:noComments, [string]$ClaimLane = $script:lane)
        Get-InterruptedDelivery -Task $script:task -RunStartUtc $script:runStart -Provenance $Provenance -ClaimLane $ClaimLane `
            -PrListProvider $PrListProvider -IssueCommentsProvider $IssueCommentsProvider
    }

    # The measured PR with some of its fields replaced.
    function Copy-Pr([hashtable]$Changes) {
        $fields = @{}
        foreach ($property in $script:pr2219.PSObject.Properties) { $fields[$property.Name] = $property.Value }
        foreach ($key in $Changes.Keys) { $fields[$key] = $Changes[$key] }
        return [pscustomobject]$fields
    }

    function New-PrProvider($Pr) {
        return {
            param($repository)
            if ($repository -eq 'jsboige/jsboige-mcp-servers') { return @($Pr) }
            return @()
        }.GetNewClosure()
    }

    function New-Comment([string]$Login, [string]$Body, [string]$At) {
        return [pscustomobject]@{ author = [pscustomobject]@{ login = $Login }; body = $Body; createdAt = $At }
    }
    $script:claim5431 = New-Comment 'jsboige' '[CLAIMED] by claude on myia-ai-01:roo-extensions at 2026-12-15T11:44:38+01:00' '2026-12-15T10:44:39Z'
    $script:progress5431 = New-Comment 'jsboige' '## Progress (Worker claude, myia-ai-01:roo-extensions, 15/12 ~20:30Z) - PR open: jsboige/jsboige-mcp-servers#2219' '2026-12-15T20:21:44Z'

    # Provenance of a run that left a branch of its own which no open PR heads: the PR
    # source is read and ties nothing — the measured absence the plain FAIL is made of.
    # An EMPTY provenance is not one (#5605): a readable worktree answers at least its tip.
    $script:unmatched = @{ Branches = @('wt/untied-run'); Commits = @() }

    # Real repositories, in a sandbox of the system temp (git writes read-only objects, which
    # Pester cannot empty from a TestDrive). Hermetic: no inherited hooks, autocrlf or signature.
    $script:Sandbox = Join-Path ([System.IO.Path]::GetTempPath()) "g5450-interrupted-delivery-$([guid]::NewGuid().Guid.Substring(0,8))"
    New-Item -ItemType Directory -Path $script:Sandbox -Force | Out-Null
    $script:EmptyGitConfig = Join-Path $script:Sandbox 'empty.gitconfig'
    [System.IO.File]::WriteAllText($script:EmptyGitConfig, '')
    $script:prevCfgGlobal   = $env:GIT_CONFIG_GLOBAL
    $script:prevCfgNoSystem = $env:GIT_CONFIG_NOSYSTEM
    $env:GIT_CONFIG_GLOBAL   = $script:EmptyGitConfig
    $env:GIT_CONFIG_NOSYSTEM = '1'

    $script:repo = Join-Path $script:Sandbox 'main'
    New-TestRepo -Path $script:repo
    $script:wt = Join-Path $script:repo '.wt/wt-5431'
    git -C $script:repo worktree add -q -b wt/5431-pg-inbox $script:wt 2>$null | Out-Null
    $script:wtOther = Join-Path $script:repo '.wt/wt-other'
    git -C $script:repo worktree add -q -b wt/other-task $script:wtOther 2>$null | Out-Null
}

AfterAll {
    $env:GIT_CONFIG_GLOBAL = $script:prevCfgGlobal
    $env:GIT_CONFIG_NOSYSTEM = $script:prevCfgNoSystem
    if ($script:Sandbox -and (Test-Path -LiteralPath $script:Sandbox)) {
        Remove-Item -LiteralPath $script:Sandbox -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Describe "Worker - a run cut by an API error after pushing its work is not 'no actionable result produced' (#5450)" {

    BeforeEach {
        $script:LogLines = @()
        $script:RevertedSubmoduleTips = @()
        $script:PrSummaryCalls = @()
        $script:IssueCommentsCalls = @()
        $script:PrSummaryAnswer = $null
        $script:IssueCommentsAnswer = $null
    }

    Context "Extraction" {

        It "parses the worker without syntax errors" {
            $script:parseErrors.Count | Should -Be 0
        }

        It "defines the two helpers and the verdict chain of Mark-TaskAsComplete" {
            $script:fn['Get-RunProvenance'] | Should -Not -BeNullOrEmpty
            $script:fn['Get-InterruptedDelivery'] | Should -Not -BeNullOrEmpty
            $script:verdictIf | Should -Not -BeNullOrEmpty
        }
    }

    Context "The replay of 15/12 (#5431)" {

        It "control - the #3560 pass recognises nothing in this situation: the PR author is not git config user.name" {
            $artifacts = @(Get-DeliveredArtifacts -Task $script:task -RunStartUtc $script:runStart -WorktreePath $null `
                -PrListProvider $script:prProvider -ExpectedAuthor 'myia-ai-01' `
                -ExpectedRefsByRepository @{ 'jsboige/jsboige-mcp-servers' = $script:pr2219.HeadRefName })

            $artifacts.Count | Should -Be 0
        }

        It "replays #5431: API-error failure + the open PR of the submodule repo pushed by this run gives INTERRUPTED, names the PR, holds the lock" {
            # What the launcher finds once the agent's last turn is cut: its worktree on the task
            # branch without a commit of its own, and the submodule tip the phantom-pointer
            # guard recorded before reverting the checkout to origin/main (#5386).
            $script:RevertedSubmoduleTips = @([pscustomobject]@{ Path = 'mcps/internal'; Branch = $script:pr2219.HeadRefName; Commit = $script:pr2219.HeadSha })
            $provenance = Get-RunProvenance -WorktreePath $script:wt
            $provenance.Branches | Should -Contain $script:pr2219.HeadRefName
            $evidence = Get-Evidence $provenance

            $v = Invoke-Verdict -Success $false -InterruptedDelivery $evidence
            $v.Body | Should -Match '\[RESULT\] myia-test:roo-extensions: INTERRUPTED'
            $v.Body | Should -Match ([regex]::Escape("PR #2219 $($script:pr2219.Url)"))
            $v.Body | Should -Match ([regex]::Escape("(jsboige/jsboige-mcp-servers)"))
            $v.Body | Should -Not -Match 'no actionable result produced'
            $v.Body | Should -Not -Match 'PASS'
            $v.HoldLock | Should -Be $true
        }

        It "keeps the plain FAIL verdict for the plain case (API error, nothing delivered)" {
            $nothing = { param($repository) return @() }
            $evidence = Get-Evidence (Get-RunProvenance -WorktreePath $script:wt) -PrListProvider $nothing
            $evidence | Should -BeNullOrEmpty

            $v = Invoke-Verdict -Success $false -InterruptedDelivery $evidence
            $v.Body | Should -Match 'FAIL . no actionable result produced'
            $v.HoldLock | Should -Be $false
        }

        It "names the PR when only its head commit ties it to the run (a detached submodule checkout carries no branch name)" {
            $evidence = Get-Evidence @{ Branches = @(); Commits = @($script:pr2219.HeadSha) }

            $evidence.Kind | Should -Be 'pull_request'
            $evidence.Number | Should -Be 2219
            (Invoke-Verdict -Success $false -InterruptedDelivery $evidence).Body | Should -Match 'PR #2219'
        }

        It "says the issue was written to, and to read it, when no PR ties to the run but comments were posted since the claim" {
            $thread = { param($issueNumber) return @($script:claim5431, $script:progress5431) }
            $evidence = Get-Evidence @{ Branches = @(); Commits = @() } -PrListProvider { param($repository) return @() } -IssueCommentsProvider $thread

            $evidence.Kind | Should -Be 'comment'
            $evidence.Count | Should -Be 1
            $v = Invoke-Verdict -Success $false -InterruptedDelivery $evidence
            $v.Body | Should -Match 'INTERRUPTED.*1 comment\(s\) posted on this issue since the claim'
            $v.Body | Should -Not -Match 'no actionable result produced'
            $v.HoldLock | Should -Be $true
        }

        It "keeps today's verdicts ahead of INTERRUPTED: reconciled artifacts, and the PR the launcher opened itself" {
            $evidence = Get-Evidence @{ Branches = @(); Commits = @($script:pr2219.HeadSha) }
            $artifact = [PSCustomObject]@{
                Type = 'pull_request'; Repository = 'jsboige/jsboige-mcp-servers'; Number = 1613
                Url = 'https://example.test/pull/1613'; Ref = 'fix/2609'; Commit = $null
            }

            (Invoke-Verdict -Success $false -DeliveredArtifacts @($artifact) -InterruptedDelivery $evidence).Body | Should -Match 'FAIL . run terminal'
            (Invoke-Verdict -Success $true -PrUrl 'https://example.test/pull/7' -InterruptedDelivery $evidence).Body | Should -Match 'PASS . PR created: https://example\.test/pull/7'
        }
    }

    Context "Get-InterruptedDelivery ties a PR to the run by its head, never by its author" {

        It "does not read the PR author nor git config user.name" {
            # Red on a worker that has no such function: nothing is read unless the function exists.
            $script:fn['Get-InterruptedDelivery'] | Should -Not -BeNullOrEmpty
            $code = $script:fn['Get-InterruptedDelivery'].Extent.Text
            $code | Should -Not -Match 'AuthorLogin|ExpectedAuthor|user\.name'
        }

        It "does not take a PR created before the run started" {
            (Get-Evidence @{ Branches = @(); Commits = @($script:pr2219.HeadSha) } -PrListProvider (New-PrProvider (Copy-Pr @{ CreatedAt = '2026-12-15T09:00:00Z' }))) | Should -BeNullOrEmpty
        }

        It "does not take a PR whose head belongs to another run (other branch, other commit)" {
            (Get-Evidence @{ Branches = @($script:pr2219.HeadRefName); Commits = @() } -PrListProvider (New-PrProvider (Copy-Pr @{ HeadRefName = 'wt/other-task'; HeadSha = '1111111111111111111111111111111111111111' }))) | Should -BeNullOrEmpty
        }

        It "does not take a closed or merged PR" {
            foreach ($state in 'CLOSED', 'MERGED', '') {
                (Get-Evidence @{ Branches = @($script:pr2219.HeadRefName); Commits = @() } -PrListProvider (New-PrProvider (Copy-Pr @{ State = $state }))) | Should -BeNullOrEmpty
            }
        }

        It "does not take a PR that does not reference the issue (#54310 is not #5431)" {
            (Get-Evidence @{ Branches = @($script:pr2219.HeadRefName); Commits = @() } -PrListProvider (New-PrProvider (Copy-Pr @{ Title = 'perf(rsm): cut the cold start (roo-extensions #54310)'; Body = '' }))) | Should -BeNullOrEmpty
        }

        It "takes a PR whose body names the issue by its GitHub URL (/issues/5431), not /issues/54310 (review of rx#5465, P3-2)" {
            $urlPr = Copy-Pr @{ Title = 'perf(rsm): cut the cold start'; Body = 'Fixes https://github.com/jsboige/jsboige-mcp-servers/issues/5431' }
            $evidence = Get-Evidence @{ Branches = @($script:pr2219.HeadRefName); Commits = @() } -PrListProvider (New-PrProvider $urlPr)
            $evidence.Kind | Should -Be 'pull_request'
            $evidence.Number | Should -Be 2219

            $otherPr = Copy-Pr @{ Title = 'perf(rsm): cut the cold start'; Body = 'Fixes https://github.com/jsboige/jsboige-mcp-servers/issues/54310' }
            (Get-Evidence @{ Branches = @($script:pr2219.HeadRefName); Commits = @() } -PrListProvider (New-PrProvider $otherPr)) | Should -BeNullOrEmpty
        }

        It "takes a PR of the parent repository when its head is the parent worktree's own branch" {
            $parentPr = Copy-Pr @{ HeadRefName = 'wt/5431-pg-inbox' }
            $provider = {
                param($repository)
                if ($repository -eq 'jsboige/roo-extensions') { return @($parentPr) }
                return @()
            }.GetNewClosure()

            $evidence = Get-Evidence @{ Branches = @('wt/5431-pg-inbox'); Commits = @() } -PrListProvider $provider

            $evidence.Repository | Should -Be 'jsboige/roo-extensions'
            $evidence.Number | Should -Be 2219
        }

        It "reads no PR listing for a run that left no branch and no commit: its provenance was read from nowhere, which is unverified, never a measured absence (#5605)" {
            $evidence = Get-Evidence @{ Branches = @(); Commits = @() } -PrListProvider $null

            $evidence.Kind | Should -Be 'unverified'
            $evidence.Reason | Should -Match 'run provenance unreadable'
            $script:PrSummaryCalls.Count | Should -Be 0
        }

        It "reads OPEN pull requests created since the run started in both repositories, and the thread only if no PR is tied" {
            # The open PRs of each repository, as the REST module returns them: nothing in the
            # parent repository for this branch, the agent's own PR in the submodule repository.
            $script:PrSummaryAnswer = {
                param($repository)
                if ($repository -eq 'jsboige/jsboige-mcp-servers') { return [pscustomobject]@{ Ok = $true; Items = @($script:pr2219); Error = $null } }
                return [pscustomobject]@{ Ok = $true; Items = @(); Error = $null }
            }
            $provenance = @{ Branches = @($script:pr2219.HeadRefName); Commits = @() }

            $evidence = Get-Evidence $provenance -PrListProvider $null

            $evidence.Repository | Should -Be 'jsboige/jsboige-mcp-servers'
            $evidence.Number | Should -Be 2219
            @($script:PrSummaryCalls | ForEach-Object { $_.Repo }) | Should -Be @('jsboige/roo-extensions', 'jsboige/jsboige-mcp-servers')
            @($script:PrSummaryCalls | Where-Object { $_.State -ne 'open' -or -not $_.IncludeBody }).Count | Should -Be 0
            @($script:PrSummaryCalls | Where-Object { $_.CreatedSince.ToUniversalTime() -ne $script:runStart.ToUniversalTime() }).Count | Should -Be 0
            $script:IssueCommentsCalls.Count | Should -Be 0

            # No PR tied to the run: the thread of the issue is read, under the claim's window.
            # Both default legs, so no provider at all is handed to the pass.
            $script:PrSummaryAnswer = $script:okEmpty
            $script:IssueCommentsAnswer = [pscustomobject]@{ Ok = $true; Items = @($script:claim5431, $script:progress5431); Error = $null }
            $script:IssueCommentsCalls = @()
            $evidence = Get-InterruptedDelivery -Task $script:task -RunStartUtc $script:runStart -Provenance $provenance -ClaimLane $script:lane

            $evidence.Kind | Should -Be 'comment'
            $evidence.Count | Should -Be 1
            $script:IssueCommentsCalls.Count | Should -Be 1
            $script:IssueCommentsCalls[0].Repo | Should -Be 'jsboige/roo-extensions'
            $script:IssueCommentsCalls[0].Number | Should -Be 5431
        }
    }

    Context "The comment leg reads the issue thread since the lane's claim" {

        It "counts the comments the claim's login posted after the claim, and names the latest" {
            $thread = { param($issueNumber) return @($script:claim5431, $script:progress5431) }

            $evidence = Get-Evidence @{ Branches = @(); Commits = @() } -IssueCommentsProvider $thread

            $evidence.Kind | Should -Be 'comment'
            $evidence.Count | Should -Be 1
            $evidence.LatestAt | Should -Be '2026-12-15T20:21:44Z'
        }

        It "ignores the claim/release/result markers and the comments of other logins" {
            $thread = {
                param($issueNumber)
                return @(
                    (New-Comment 'someone' 'a note before the claim' '2026-12-15T10:40:00Z'),
                    $script:claim5431,
                    (New-Comment 'jsboige' '[RELEASED] by claude on myia-ai-01:roo-extensions - race condition detected' '2026-12-15T11:00:00Z'),
                    (New-Comment 'another-login' 'a note by another login' '2026-12-15T12:00:00Z'),
                    (New-Comment 'jsboige' '## [PR] https://github.com/jsboige/jsboige-mcp-servers/pull/2219' '2026-12-15T20:21:00Z'),
                    (New-Comment 'jsboige' '**[RESULT] myia-ai-01:roo-extensions: PASS**' '2026-12-15T20:22:00Z')
                )
            }

            $evidence = Get-Evidence @{ Branches = @(); Commits = @() } -IssueCommentsProvider $thread

            $evidence.Count | Should -Be 1
            $evidence.LatestAt | Should -Be '2026-12-15T20:21:00Z'
        }

        It "does not count a comment of the same login posted BEFORE the claim" {
            $before = New-Comment 'jsboige' 'a note of the same login before the claim' '2026-12-15T09:00:00Z'
            $thread = { param($issueNumber) return @($before, $script:claim5431) }
            (Get-Evidence $script:unmatched -IssueCommentsProvider $thread) | Should -BeNullOrEmpty

            $thread = { param($issueNumber) return @($before, $script:claim5431, $script:progress5431) }
            (Get-Evidence $script:unmatched -IssueCommentsProvider $thread).Count | Should -Be 1
        }

        It "opens the window at the lane's LATEST claim (a resumed run)" {
            $secondClaim = New-Comment 'jsboige' '[CLAIMED] by claude on myia-ai-01:roo-extensions at 2026-12-15T14:00:00+01:00' '2026-12-15T13:00:00Z'
            $thread = { param($issueNumber) return @($script:claim5431, $script:progress5431, $secondClaim) }

            (Get-Evidence $script:unmatched -IssueCommentsProvider $thread) | Should -BeNullOrEmpty
        }

        It "does not open the window on a quotation of the claim: a note of the quoter is no evidence of this run (review of rx#5465)" {
            # The owner quotes the claim - GitHub writes "> [CLAIMED] by …" - then posts a note,
            # and the run delivered nothing. The claim is read at the very start of a comment's body.
            $note = New-Comment 'owner' 'Looking at this one.' '2026-12-15T20:31:00Z'
            foreach ($quoted in @(('> ' + $script:claim5431.body), ("For the record:`n" + $script:claim5431.body), ('> ' + $script:claim5431.body))) {
                $quote = New-Comment 'owner' $quoted '2026-12-15T20:30:00Z'
                $thread = { param($issueNumber) return @($script:claim5431, $quote, $note) }.GetNewClosure()

                (Get-Evidence $script:unmatched -IssueCommentsProvider $thread) | Should -BeNullOrEmpty -Because "quoted as: $($quoted -replace "`n", '\n')"
            }
        }

        It "counts no marker comment, even one that names a PR: the launcher's own report must never be evidence" {
            # Known cost (review of rx#5465): a delivery comment that starts with [DONE] is not read
            # as evidence. The pull request itself is, through its head (first leg of the pass).
            $done = New-Comment 'jsboige' '[DONE] myia-ai-01:roo-extensions -- PR https://github.com/jsboige/jsboige-mcp-servers/pull/2219' '2026-12-15T20:21:00Z'
            $thread = { param($issueNumber) return @($script:claim5431, $done) }

            (Get-Evidence $script:unmatched -IssueCommentsProvider $thread) | Should -BeNullOrEmpty
            foreach ($head in @('**[RESULT] myia-ai-01:roo-extensions: FAIL**', "## [RELEASED] by claude on myia-ai-01:roo-extensions", "`n`n[DONE] myia-ai-01:roo-extensions -- done")) {
                $marker = New-Comment 'jsboige' $head '2026-12-15T20:21:00Z'
                $thread = { param($issueNumber) return @($script:claim5431, $marker) }.GetNewClosure()
                (Get-Evidence $script:unmatched -IssueCommentsProvider $thread) | Should -BeNullOrEmpty -Because "marker at the head: $head"
            }
        }

        It "counts a delivery comment that QUOTES a marker line in its body (review of rx#5465, P3-1)" {
            # A report that cites a quoted line "> [RESULT] ..." is still the agent's note, not a marker.
            $quoting = New-Comment 'jsboige' "Delivered on the submodule branch; the launcher said:`n> [RESULT] myia-ai-01:roo-extensions: FAIL - no actionable result produced" '2026-12-15T20:21:00Z'
            $thread = { param($issueNumber) return @($script:claim5431, $quoting) }

            $evidence = Get-Evidence @{ Branches = @(); Commits = @() } -IssueCommentsProvider $thread
            $evidence.Kind | Should -Be 'comment'
            $evidence.Count | Should -Be 1
            $evidence.LatestAt | Should -Be '2026-12-15T20:21:00Z'
        }

        It "does not open the window on another lane's claim, nor without a lane" {
            $foreignClaim = New-Comment 'jsboige' '[CLAIMED] by claude on myia-po-2025:roo-extensions at 2026-12-15T11:44:38+01:00' '2026-12-15T10:44:39Z'
            $thread = { param($issueNumber) return @($foreignClaim, $script:progress5431) }
            (Get-Evidence $script:unmatched -IssueCommentsProvider $thread) | Should -BeNullOrEmpty

            (Get-Evidence $script:unmatched -IssueCommentsProvider { param($n) return @($script:claim5431, $script:progress5431) } -ClaimLane '') | Should -BeNullOrEmpty
        }

        It "without a lane, opens no window even on a malformed claim that carries none" {
            # An empty lane would let the claim pattern accept a claim whose lane is blank:
            # whose comments are then this run's is unknown - no evidence, the plain FAIL stays.
            $laneless = New-Comment 'jsboige' "[CLAIMED] by claude on `nlane left blank" '2026-12-15T10:44:39Z'
            $thread = { param($issueNumber) return @($laneless, $script:progress5431) }
            (Get-Evidence $script:unmatched -IssueCommentsProvider $thread -ClaimLane '') | Should -BeNullOrEmpty
        }

        It "does not confuse a lane with a lane that extends it" {
            $thread = { param($issueNumber) return @($script:claim5431, $script:progress5431) }
            (Get-Evidence $script:unmatched -IssueCommentsProvider $thread -ClaimLane 'myia-ai-01') | Should -BeNullOrEmpty
        }
    }

    Context "An unreadable source never costs the verdict" {

        It "a PR listing that throws is logged and skipped: the thread is still read" {
            $throwing = { param($repository) throw 'gh api exit 1' }
            $thread = { param($issueNumber) return @($script:claim5431, $script:progress5431) }

            $evidence = Get-Evidence @{ Branches = @($script:pr2219.HeadRefName); Commits = @() } -PrListProvider $throwing -IssueCommentsProvider $thread

            $evidence.Kind | Should -Be 'comment'
            @($script:LogLines | Where-Object { $_.Level -eq 'WARN' -and $_.Message -match 'PR lookup failed' }).Count | Should -Be 2
        }

        It "a module listing in error is reported as unverified, never as 'nothing delivered' (review of rx#5465)" {
            $script:PrSummaryAnswer = [pscustomobject]@{ Ok = $false; Items = @(); Error = 'gh api exit 1' }

            $evidence = Get-Evidence @{ Branches = @($script:pr2219.HeadRefName); Commits = @() } -PrListProvider $null
            $evidence.Kind | Should -Be 'unverified'
            $evidence.Reason | Should -Match 'pull request listing failed'
            $script:PrSummaryCalls.Count | Should -Be 2
        }

        It "a PR listing that throws for both repositories is reported as unverified when the thread brings nothing" {
            $throwing = { param($repository) throw 'gh api exit 1' }

            $evidence = Get-Evidence @{ Branches = @($script:pr2219.HeadRefName); Commits = @() } -PrListProvider $throwing
            $evidence.Kind | Should -Be 'unverified'
            $evidence.Reason | Should -Match 'pull request listing failed'
        }

        It "a comment listing in error, or that throws, is reported as unverified and logged" {
            $script:IssueCommentsAnswer = [pscustomobject]@{ Ok = $false; Items = @(); Error = 'gh api exit 1' }
            $evidence = Get-Evidence $script:unmatched -IssueCommentsProvider $null
            $evidence.Kind | Should -Be 'unverified'
            $evidence.Reason | Should -Match 'issue comment listing failed'
            $script:IssueCommentsCalls.Count | Should -Be 1

            $evidence = Get-Evidence $script:unmatched -IssueCommentsProvider { param($n) throw 'gh api exit 1' }
            $evidence.Kind | Should -Be 'unverified'
            $evidence.Reason | Should -Match 'issue comment listing failed'
            @($script:LogLines | Where-Object { $_.Level -eq 'WARN' -and $_.Message -match 'issue comment lookup failed' }).Count | Should -Be 1
        }

        It "both listings in error on a run with provenance names both" {
            $script:PrSummaryAnswer = [pscustomobject]@{ Ok = $false; Items = @(); Error = 'gh api exit 1' }
            $script:IssueCommentsAnswer = [pscustomobject]@{ Ok = $false; Items = @(); Error = 'gh api exit 1' }

            $evidence = Get-Evidence @{ Branches = @($script:pr2219.HeadRefName); Commits = @() } -PrListProvider $null -IssueCommentsProvider $null
            $evidence.Kind | Should -Be 'unverified'
            $evidence.Reason | Should -Match 'pull request and issue comment listing failed'
        }

        It "a PR listing in error with no lane to read the thread is unverified, not a plain absence" {
            $throwing = { param($repository) throw 'gh api exit 1' }

            $evidence = Get-Evidence @{ Branches = @($script:pr2219.HeadRefName); Commits = @() } -PrListProvider $throwing -ClaimLane ''
            $evidence.Kind | Should -Be 'unverified'
            $evidence.Reason | Should -Match 'no claim lane'
        }

        It "every source read and nothing found is still a measured absence ($null, the plain FAIL stays)" {
            # No PR listing error, readable thread with the claim and no comment after it.
            $script:PrSummaryAnswer = $script:okEmpty
            $thread = { param($issueNumber) return @($script:claim5431) }

            (Get-Evidence @{ Branches = @($script:pr2219.HeadRefName); Commits = @() } -PrListProvider $null -IssueCommentsProvider $thread) | Should -BeNullOrEmpty
        }

        It "an unverified verdict never reads 'no actionable result produced' and holds the lock" {
            $evidence = [pscustomobject]@{ Kind = 'unverified'; Reason = 'issue comment listing failed' }

            $verdict = Invoke-Verdict -Success $false -InterruptedDelivery $evidence
            $verdict.Body | Should -Match 'INTERRUPTED'
            $verdict.Body | Should -Match 'could NOT be verified \(issue comment listing failed\)'
            $verdict.Body | Should -Not -Match 'no actionable result produced'
            $verdict.HoldLock | Should -BeTrue

            # Success and a reconciled artefact keep their own verdicts over the pass.
            $artifact = [PSCustomObject]@{
                Type = 'pull_request'; Repository = 'jsboige/jsboige-mcp-servers'; Number = 1613
                Url = 'https://example.test/pull/1613'; Ref = 'fix/2609'; Commit = $null
            }
            (Invoke-Verdict -Success $true -InterruptedDelivery $evidence).Body | Should -Match 'PASS'
            (Invoke-Verdict -Success $false -DeliveredArtifacts @($artifact) -InterruptedDelivery $evidence).Body | Should -Match 'FAIL . run terminal'
        }
    }

    Context "A provenance read from nowhere is never a measured absence (#5605, po-2023 21/12)" {

        It "premise: a worktree that can be read answers at least its tip" {
            foreach ($path in @($script:wt, $script:repo, $script:wtOther)) {
                @((Get-RunProvenance -WorktreePath $path).Commits).Count | Should -BeGreaterThan 0 -Because "no tip was read from '$path'"
            }
        }

        It "no branch and no commit: the PR leg was not measured, the verdict says so and holds the lock" {
            $never = { param($repository) throw 'the PR listing must not be attempted' }
            $evidence = Get-Evidence @{ Branches = @(); Commits = @() } -PrListProvider $never

            $evidence.Kind | Should -Be 'unverified'
            $evidence.Reason | Should -BeExactly 'run provenance unreadable: no branch or commit was read from the worktree'
            @($script:LogLines | Where-Object { $_.Message -match 'PR lookup failed' }).Count | Should -Be 0

            $v = Invoke-Verdict -Success $false -InterruptedDelivery $evidence
            $v.Body | Should -Match 'could NOT be verified \(run provenance unreadable'
            $v.Body | Should -Not -Match 'no actionable result produced'
            $v.HoldLock | Should -Be $true
        }

        It "the provenance of a worktree that is gone, a provenance never built, no provenance at all: same verdict" {
            $gone = Get-RunProvenance -WorktreePath (Join-Path $script:Sandbox 'removed-by-the-agent')
            $index = 0
            foreach ($provenance in @($gone, @{}, $null)) {
                $index++
                $evidence = Get-Evidence $provenance -IssueCommentsProvider $script:noComments
                $evidence.Kind | Should -Be 'unverified' -Because "provenance #$index"
                $evidence.Reason | Should -Match 'run provenance unreadable' -Because "provenance #$index"
            }
        }

        It "a worktree that is gone: the log names the path, the reason names the absence (review of rx#5608)" {
            $missing = Join-Path $script:Sandbox 'removed-by-the-agent'
            $script:LogLines = @()

            $provenance = Get-RunProvenance -WorktreePath $missing

            $provenance['Unread'] | Should -BeExactly 'worktree gone'
            $logged = @($script:LogLines | Where-Object { $_.Message -match 'run provenance unreadable, worktree gone or no longer its own repository' })
            $logged.Count | Should -Be 1
            $logged[0].Level | Should -Be 'WARN'
            $logged[0].Message | Should -Match ([regex]::Escape($missing))

            $evidence = Get-Evidence $provenance -IssueCommentsProvider $script:noComments
            $evidence.Kind | Should -Be 'unverified'
            $evidence.Reason | Should -BeExactly 'run provenance unreadable: no branch or commit was read from the worktree (worktree gone)'

            $v = Invoke-Verdict -Success $false -InterruptedDelivery $evidence
            $v.Body | Should -Match 'could NOT be verified \(run provenance unreadable.*worktree gone\)'
            $v.HoldLock | Should -Be $true
        }

        It "a readable worktree leaves no absence reason behind" {
            $provenance = Get-RunProvenance -WorktreePath $script:wt
            @($provenance.Commits).Count | Should -BeGreaterThan 0
            $provenance.ContainsKey('Unread') | Should -Be $false
        }

        It "a comment posted since the claim is still evidence: the thread was read, it decides" {
            $thread = { param($issueNumber) return @($script:claim5431, $script:progress5431) }

            $evidence = Get-Evidence @{ Branches = @(); Commits = @() } -IssueCommentsProvider $thread

            $evidence.Kind | Should -Be 'comment'
            $evidence.Count | Should -Be 1
        }

        It "an unreadable thread on top names both, and so does the absence of a lane to read it" {
            $evidence = Get-Evidence @{ Branches = @(); Commits = @() } -IssueCommentsProvider { param($n) throw 'gh api exit 1' }
            $evidence.Kind | Should -Be 'unverified'
            $evidence.Reason | Should -BeExactly 'run provenance unreadable: no branch or commit was read from the worktree and issue comment listing failed'

            $evidence = Get-Evidence @{ Branches = @(); Commits = @() } -ClaimLane '' -IssueCommentsProvider { param($n) throw 'the thread must not be read' }
            $evidence.Kind | Should -Be 'unverified'
            $evidence.Reason | Should -BeExactly 'run provenance unreadable: no branch or commit was read from the worktree (no claim lane to read the issue thread)'
        }

        It "a PR listing that failed on a run WITH provenance keeps its own reason" {
            $script:PrSummaryAnswer = [pscustomobject]@{ Ok = $false; Items = @(); Error = 'gh api exit 1' }

            $evidence = Get-Evidence $script:unmatched -PrListProvider $null
            $evidence.Kind | Should -Be 'unverified'
            $evidence.Reason | Should -BeExactly 'pull request listing failed'
            $script:PrSummaryCalls.Count | Should -Be 2

            $script:IssueCommentsAnswer = [pscustomobject]@{ Ok = $false; Items = @(); Error = 'gh api exit 1' }
            $evidence = Get-Evidence $script:unmatched -PrListProvider $null -IssueCommentsProvider $null
            $evidence.Reason | Should -BeExactly 'pull request and issue comment listing failed'
        }
    }

    Context "Get-RunProvenance reads what the run left in its worktree" {

        It "returns the branch and the tip of a worktree on its task branch" {
            $provenance = Get-RunProvenance -WorktreePath $script:wt

            $provenance.Branches | Should -Contain 'wt/5431-pg-inbox'
            @($provenance.Branches).Count | Should -Be 1
            @($provenance.Commits).Count | Should -Be 1
            $provenance.Commits | Should -Contain ((git -C $script:wt rev-parse HEAD).Trim())
        }

        It "gives no BRANCH name to a checkout on the default branch: only its tip" {
            $provenance = Get-RunProvenance -WorktreePath $script:repo

            @($provenance.Branches).Count | Should -Be 0
            @($provenance.Commits).Count | Should -Be 1
            $provenance.Commits | Should -Contain ((git -C $script:repo rev-parse HEAD).Trim())
        }

        It "returns nothing for a missing path, or for no path" {
            foreach ($path in @((Join-Path $script:Sandbox 'nope'), '', $null)) {
                $provenance = Get-RunProvenance -WorktreePath $path
                @($provenance.Branches).Count | Should -Be 0 -Because "no branch is expected for '$path'"
                @($provenance.Commits).Count | Should -Be 0 -Because "no commit is expected for '$path'"
            }
        }

        It "reads a path given with a trailing separator (a trailing backslash breaks the argument once cmd hands it to git)" {
            $direct = Get-RunProvenance -WorktreePath $script:wt
            foreach ($tail in @('\', '/')) {
                $padded = Get-RunProvenance -WorktreePath ($script:wt + $tail)

                $padded.Branches | Should -Contain 'wt/5431-pg-inbox' -Because "the path ends with '$tail'"
                @($padded.Commits).Count | Should -Be @($direct.Commits).Count -Because "the path ends with '$tail'"
            }
        }

        It "reads the submodule tip the phantom guard recorded, not the checkout it reverted" {
            $script:RevertedSubmoduleTips = @([pscustomobject]@{ Path = 'mcps/internal'; Branch = ''; Commit = $script:pr2219.HeadSha })

            $provenance = Get-RunProvenance -WorktreePath $script:wt

            $provenance.Branches | Should -Contain 'wt/5431-pg-inbox'
            $provenance.Commits | Should -Contain $script:pr2219.HeadSha
        }

        It "does not let an unpopulated submodule folder answer for the parent repository (#3454)" {
            New-Item -ItemType Directory -Path (Join-Path $script:wtOther 'mcps/internal') -Force | Out-Null

            $provenance = Get-RunProvenance -WorktreePath $script:wtOther

            $provenance.Branches | Should -Contain 'wt/other-task'
            @($provenance.Branches).Count | Should -Be 1
            @($provenance.Commits).Count | Should -Be 1
        }
    }

    Context "Wiring" {

        It "runs the pass only for a run classified FAILURE on an API error, with no PR and nothing reconciled" {
            # #5708: a run stopped by the time limit is reported by the timeout
            # branch, never read as an API-error delivery.
            $script:content | Should -Match 'if \(-not \$Result\.success -and -not \$Result\.timeLimitHit -and \$Result\.apiErrorInOutput -and -not \$PrUrl -and \$DeliveredArtifacts\.Count -eq 0\) \{\s*\$InterruptedDelivery = Get-InterruptedDelivery '
        }

        It "feeds the evidence to both terminal outputs, after the reconciliation" {
            $reconcile = $script:content.IndexOf('$DeliveredArtifacts = Get-DeliveredArtifacts')
            $pass = $script:content.IndexOf('$InterruptedDelivery = Get-InterruptedDelivery')
            $report = $script:content.IndexOf('Report-Results -Task $Task -Result $Result')
            $verdict = $script:content.IndexOf('Mark-TaskAsComplete -Task $Task')

            $reconcile | Should -BeGreaterThan 0
            $pass | Should -BeGreaterThan $reconcile
            $report | Should -BeGreaterThan $pass
            $verdict | Should -BeGreaterThan $report
            $script:content | Should -Match 'Report-Results -Task \$Task -Result \$Result[^\n]*-InterruptedDelivery \$InterruptedDelivery'
            $script:content | Should -Match 'Mark-TaskAsComplete -Task \$Task[^\n]*-InterruptedDelivery \$InterruptedDelivery[^\n]*-DeliveryReconciled \(Test-WorktreeUsable -WorktreePath \$WorktreePath\)'
        }

        It "feeds the pass with the provenance of the worktree and the lane of the claim" {
            $script:content | Should -Match '\$InterruptedDelivery = Get-InterruptedDelivery -Task \$Task -RunStartUtc \$script:ScriptStartTime\.ToUniversalTime\(\) -Provenance \(Get-RunProvenance -WorktreePath \$WorktreePath\) -ClaimLane \$script:ClaimLane'
        }

        It "leaves the stream verdict and the exit code unchanged" {
            $script:content | Should -Match '(?i)success = \$StreamValid -and'
            $script:content | Should -Match 'if \(\$Result\.success\) \{\s*exit 0\s*\} else \{\s*exit 1'
        }

        It "the INTERRUPTED verdicts hold the issue lock: [CLAIMED] is re-opened after the [RESULT] line" {
            $chain = $script:verdictIf.Extent.Text
            ([regex]::Matches($chain, '\$Body = "\[RESULT\] \$MachineId`: INTERRUPTED')).Count | Should -Be 3
            ([regex]::Matches($chain, '\$HoldLock = \$true')).Count | Should -Be 6
            $script:fn['Mark-TaskAsComplete'].Extent.Text | Should -Match '\[CLAIMED\] \$MachineId -- held: work above awaits recovery/review'
        }

        It "the phantom guard records the tip before it reverts the checkout" {
            $guard = $script:fn['Reset-PhantomSubmodulePointers'].Extent.Text
            $record = $guard.IndexOf('$script:RevertedSubmoduleTips = $RecordedTips + [pscustomobject]@{')
            $revert = $guard.IndexOf('reset --hard origin/main')

            $record | Should -BeGreaterThan 0
            $revert | Should -BeGreaterThan $record
            $guard.Substring($record, $revert - $record) | Should -Match 'Commit = \$NewHead'
            $script:content | Should -Match '(?m)^\$script:RevertedSubmoduleTips = @\(\)'
        }

        It "the pass is read-only: three git reads, no gh command" {
            $code = $script:fn['Get-RunProvenance'].Extent.Text + $script:fn['Get-InterruptedDelivery'].Extent.Text
            ([regex]::Matches($code, 'cmd /c')).Count | Should -Be 1
            $reads = [regex]::Matches($code, "& \`$Read \`$\w+ '([^']+)'") | ForEach-Object { $_.Groups[1].Value }
            $reads.Count | Should -BeGreaterThan 0
            @($reads | Where-Object { $_ -notin @('branch --show-current', 'rev-parse HEAD', 'rev-parse --show-toplevel') }).Count | Should -Be 0
            $code | Should -Not -Match '& gh|gh api|gh (pr|issue) '
        }

        It "reads GitHub only through the REST modules (#4604)" {
            $code = $script:fn['Get-InterruptedDelivery'].Extent.Text
            $code | Should -Match 'Get-PullRequestSummary -Repo \$Repository -State open -IncludeBody -CreatedSince \$RunStart'
            $code | Should -Match 'Get-IssueComments -Repo ''jsboige/roo-extensions'' -Number \(\[int\]\$IssueNumber\)'
        }

        It "the worker report says the pushed PR is to be checked before any redispatch" {
            $report = $script:fn['Report-Results'].Extent.Text
            $report | Should -Match '\[object\]\$InterruptedDelivery = \$null'
            $report | Should -Match 'avant tout redispatch :\*\*`n- PR #\$\(\$InterruptedDelivery\.Number\) \$\(\$InterruptedDelivery\.Url\)'
        }

        It "the worker report names an unverified delivery instead of staying silent" {
            $report = $script:fn['Report-Results'].Extent.Text
            $report | Should -Match '\$InterruptedDelivery\.Kind -eq ''unverified''\) \{\s*"'
            $report | Should -Match 'livraison NON v'
        }
    }
}

Describe "Worker - the phantom guard records the tip it reverts: the replay end to end on a real submodule (#5450)" -Skip:($env:OS -ne 'Windows_NT') {

    BeforeAll {
        # The guard and every function it calls, through the shared loader (#5519).
        $null = . (Join-Path $PSScriptRoot 'Import-WorkerFunctions.ps1') -Name @(
            'Reset-PhantomSubmodulePointers', 'Test-SubmoduleCommitOnRemote', 'Test-SubmoduleCommitPresentOnRemote',
            'Get-SubmoduleHeadDeliveryVerdict', 'Get-SubmoduleLocalWork')

        # Hermetic repositories: the sandbox and the isolated git config are those of the
        # BeforeAll of the file.
        $script:GuardRoot = Join-Path $script:Sandbox 'guard'
        New-Item -ItemType Directory -Path $script:GuardRoot -Force | Out-Null

        function Invoke-Git([string]$Repo, [string[]]$GitArgs) {
            $previousPreference = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            try {
                $out = @(& git -C $Repo -c user.email=test@example.com -c user.name=test -c commit.gpgsign=false @GitArgs 2>&1 | ForEach-Object { "$_" })
                $code = $LASTEXITCODE
            } finally { $ErrorActionPreference = $previousPreference }
            if ($code -ne 0) { throw "git -C '$Repo' $($GitArgs -join ' ') => exit $code : $($out -join ' | ')" }
            return $out
        }

        function Set-RepoText([string]$Repo, [string]$RelativePath, [string]$Text) {
            $full = Join-Path $Repo $RelativePath
            $dir = Split-Path -Parent $full
            if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
            [System.IO.File]::WriteAllText($full, $Text, (New-Object System.Text.UTF8Encoding($false)))
        }

        # Renders the full SHA of the commit.
        function Add-Commit([string]$Repo, [string]$RelativePath, [string]$Text, [string]$Message) {
            Set-RepoText $Repo $RelativePath $Text
            Invoke-Git $Repo @('add', '--all') | Out-Null
            Invoke-Git $Repo @('commit', '--quiet', '-m', $Message) | Out-Null
            return (@(Invoke-Git $Repo @('rev-parse', 'HEAD'))[-1]).Trim()
        }

        # <GuardRoot>/<Name>/remote.git : the submodule's origin (bare) ; seed : the clone that
        # delivers to it ; parent : the parent repository whose submodule sits at mcps/internal.
        # Same shape as the fixture of worker-rescue-delivered-content.
        function New-WorkerFixture([string]$Name) {
            $root = Join-Path $script:GuardRoot $Name
            $remote = Join-Path $root 'remote.git'
            $seed = Join-Path $root 'seed'
            $parent = Join-Path $root 'parent'
            New-Item -ItemType Directory -Path $remote, $seed, $parent -Force | Out-Null
            Invoke-Git $remote @('init', '--quiet', '--bare', '--initial-branch=main') | Out-Null
            Invoke-Git $seed @('init', '--quiet', '--initial-branch=main') | Out-Null
            Set-RepoText $seed 'base.txt' "base`n"
            Invoke-Git $seed @('add', '--all') | Out-Null
            Invoke-Git $seed @('commit', '--quiet', '-m', 'base') | Out-Null
            Invoke-Git $seed @('remote', 'add', 'origin', $remote) | Out-Null
            Invoke-Git $seed @('push', '--quiet', 'origin', 'main') | Out-Null
            Invoke-Git $parent @('init', '--quiet', '--initial-branch=main') | Out-Null
            Set-RepoText $parent 'README.txt' "parent`n"
            Invoke-Git $parent @('add', '--all') | Out-Null
            Invoke-Git $parent @('commit', '--quiet', '-m', 'parent base') | Out-Null
            Invoke-Git $parent @('-c', 'protocol.file.allow=always', 'submodule', 'add', '--quiet', '--name', 'internal', $remote, 'mcps/internal') | Out-Null
            Invoke-Git $parent @('commit', '--quiet', '-m', 'add submodule') | Out-Null
            return [pscustomobject]@{ Remote = $remote; Seed = $seed; Parent = $parent; Sub = (Join-Path $parent 'mcps/internal') }
        }
    }

    AfterAll {
        if ($script:GuardRoot -and (Test-Path -LiteralPath $script:GuardRoot)) {
            Remove-Item -LiteralPath $script:GuardRoot -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    BeforeEach {
        $script:LogLines = @()
        $script:RevertedSubmoduleTips = @()
        $script:RescuedSubmoduleBranches = @()
        $script:PhantomRescueRefused = $null
    }

    It "open PR on a pushed work branch: the tip the guard reverts is recorded, and the verdict names the PR" {
        $Fx = New-WorkerFixture 'replay-branch'
        $Sub = $Fx.Sub
        Invoke-Git $Sub @('switch', '--quiet', '-c', 'wt/5431-pg-inbox-perf', 'origin/main') | Out-Null
        $head = Add-Commit $Sub 'src/inbox.txt' "cold start`n" 'perf(rsm): cut the cold start'
        Invoke-Git $Sub @('push', '--quiet', 'origin', 'refs/heads/wt/5431-pg-inbox-perf') | Out-Null
        $main = (@(Invoke-Git $Sub @('rev-parse', 'origin/main'))[-1]).Trim()
        $head | Should -Not -Be $main

        $reset = @(Reset-PhantomSubmodulePointers -WorktreePath $Fx.Parent)

        $reset | Should -Contain 'mcps/internal'
        @($script:LogLines | Where-Object { $_.Message -match 'Reset-PhantomSubmodulePointers error' }).Count | Should -Be 0
        ((@(Invoke-Git $Sub @('rev-parse', 'HEAD'))[-1]).Trim()) | Should -Be $main

        @($script:RevertedSubmoduleTips).Count | Should -Be 1
        $script:RevertedSubmoduleTips[0].Path | Should -Be 'mcps/internal'
        $script:RevertedSubmoduleTips[0].Branch | Should -Be 'wt/5431-pg-inbox-perf'
        $script:RevertedSubmoduleTips[0].Commit | Should -Be $head

        $provenance = Get-RunProvenance -WorktreePath $Fx.Parent
        $provenance.Branches | Should -Contain 'wt/5431-pg-inbox-perf'
        $provenance.Commits | Should -Contain $head

        $evidence = Get-Evidence $provenance -PrListProvider (New-PrProvider (Copy-Pr @{ HeadSha = $head }))
        $v = Invoke-Verdict -Success $false -InterruptedDelivery $evidence
        $v.Body | Should -Match '\[RESULT\] myia-test:roo-extensions: INTERRUPTED'
        $v.Body | Should -Match ([regex]::Escape("PR #2219 $($script:pr2219.Url)"))
        $v.Body | Should -Not -Match 'no actionable result produced'
        $v.HoldLock | Should -Be $true
    }

    It "open PR head pushed under its own ref from a checkout left on the default branch: the commit alone ties the PR to the run" {
        # The agent commits on the branch it found checked out and pushes that tip under the
        # PR's head ref: locally no branch ever carries the PR's name.
        $Fx = New-WorkerFixture 'replay-default-branch'
        $Sub = $Fx.Sub
        ((@(Invoke-Git $Sub @('branch', '--show-current'))[-1]).Trim()) | Should -Be 'main'
        $head = Add-Commit $Sub 'src/inbox.txt' "cold start`n" 'perf(rsm): cut the cold start'
        Invoke-Git $Sub @('push', '--quiet', 'origin', 'HEAD:refs/heads/wt/5431-pg-inbox-perf') | Out-Null

        $reset = @(Reset-PhantomSubmodulePointers -WorktreePath $Fx.Parent)

        $reset | Should -Contain 'mcps/internal'
        @($script:LogLines | Where-Object { $_.Message -match 'Reset-PhantomSubmodulePointers error' }).Count | Should -Be 0

        @($script:RevertedSubmoduleTips).Count | Should -Be 1
        $script:RevertedSubmoduleTips[0].Branch | Should -Be 'main'
        $script:RevertedSubmoduleTips[0].Commit | Should -Be $head

        $provenance = Get-RunProvenance -WorktreePath $Fx.Parent
        @($provenance.Branches).Count | Should -Be 0
        @($provenance.Commits).Count | Should -Be 2      # the parent's own tip, and the submodule's
        $provenance.Commits | Should -Contain $head
        $provenance.Commits | Should -Contain ((@(Invoke-Git $Fx.Parent @('rev-parse', 'HEAD'))[-1]).Trim())

        $evidence = Get-Evidence $provenance -PrListProvider (New-PrProvider (Copy-Pr @{ HeadSha = $head }))
        $evidence.Kind | Should -Be 'pull_request'
        $evidence.Number | Should -Be 2219
        $v = Invoke-Verdict -Success $false -InterruptedDelivery $evidence
        $v.Body | Should -Match ([regex]::Escape("PR #2219 $($script:pr2219.Url)"))
        $v.Body | Should -Not -Match 'no actionable result produced'
    }

    It "records nothing when it does not revert (rescue push refused, #3944): the tip is then read from the checkout itself" {
        $Fx = New-WorkerFixture 'replay-refused'
        $Sub = $Fx.Sub
        Invoke-Git $Sub @('switch', '--quiet', '-c', 'wt/5431-pg-inbox-perf', 'origin/main') | Out-Null
        $head = Add-Commit $Sub 'src/lost.txt' "lost`n" 'work that must not be lost'
        Remove-Item -LiteralPath $Fx.Remote -Recurse -Force

        $reset = @(Reset-PhantomSubmodulePointers -WorktreePath $Fx.Parent)

        $reset | Should -Not -Contain 'mcps/internal'
        @($script:RevertedSubmoduleTips).Count | Should -Be 0
        $script:PhantomRescueRefused | Should -Not -BeNullOrEmpty

        $provenance = Get-RunProvenance -WorktreePath $Fx.Parent
        $provenance.Branches | Should -Contain 'wt/5431-pg-inbox-perf'
        $provenance.Commits | Should -Contain $head
    }

    It "detached submodule checkout (what `git submodule update` leaves): the tip is recorded without a branch name, and the revert still runs (review of rx#5465)" {
        $Fx = New-WorkerFixture 'replay-detached'
        $Sub = $Fx.Sub
        $head = Add-Commit $Sub 'src/inbox.txt' "cold start`n" 'perf(rsm): cut the cold start'
        Invoke-Git $Sub @('push', '--quiet', 'origin', 'HEAD:refs/heads/wt/5431-pg-inbox-perf') | Out-Null
        Invoke-Git $Sub @('switch', '--quiet', '--detach', $head) | Out-Null
        ((@(Invoke-Git $Sub @('branch', '--show-current')) -join '').Trim()) | Should -Be ''
        $main = (@(Invoke-Git $Sub @('rev-parse', 'origin/main'))[-1]).Trim()

        $reset = @(Reset-PhantomSubmodulePointers -WorktreePath $Fx.Parent)

        $reset | Should -Contain 'mcps/internal'
        @($script:LogLines | Where-Object { $_.Message -match 'Reset-PhantomSubmodulePointers error' }).Count | Should -Be 0
        ((@(Invoke-Git $Sub @('rev-parse', 'HEAD'))[-1]).Trim()) | Should -Be $main

        @($script:RevertedSubmoduleTips).Count | Should -Be 1
        # Quiet normal path: a detached checkout is the default state, it is no anomaly.
        @($script:LogLines | Where-Object { $_.Message -match 'REVERTED TIP|Reset-PhantomSubmodulePointers error' }).Count | Should -Be 0
        $script:RevertedSubmoduleTips[0].Branch | Should -Be ''
        $script:RevertedSubmoduleTips[0].Commit | Should -Be $head

        $provenance = Get-RunProvenance -WorktreePath $Fx.Parent
        @($provenance.Branches).Count | Should -Be 0
        $provenance.Commits | Should -Contain $head

        $evidence = Get-Evidence $provenance -PrListProvider (New-PrProvider (Copy-Pr @{ HeadSha = $head }))
        $evidence.Kind | Should -Be 'pull_request'
        (Invoke-Verdict -Success $false -InterruptedDelivery $evidence).Body | Should -Match ([regex]::Escape("PR #2219 $($script:pr2219.Url)"))
    }

    It "a failure while recording the tip never keeps the revert: the pointer is reset all the same (review of rx#5465)" {
        $Fx = New-WorkerFixture 'replay-record-fails'
        $Sub = $Fx.Sub
        Invoke-Git $Sub @('switch', '--quiet', '-c', 'wt/5431-pg-inbox-perf', 'origin/main') | Out-Null
        $head = Add-Commit $Sub 'src/inbox.txt' "cold start`n" 'perf(rsm): cut the cold start'
        Invoke-Git $Sub @('push', '--quiet', 'origin', 'refs/heads/wt/5431-pg-inbox-perf') | Out-Null
        $main = (@(Invoke-Git $Sub @('rev-parse', 'origin/main'))[-1]).Trim()
        # The record cannot be written in this run: the variable is read-only.
        Set-Variable -Name RevertedSubmoduleTips -Value @() -Scope Script -Option ReadOnly
        try {
            $reset = @(Reset-PhantomSubmodulePointers -WorktreePath $Fx.Parent)

            $reset | Should -Contain 'mcps/internal'
            ((@(Invoke-Git $Sub @('rev-parse', 'HEAD'))[-1]).Trim()) | Should -Be $main
            @($script:LogLines | Where-Object { $_.Message -match 'tip .* not recorded' }).Count | Should -Be 1
            @($script:LogLines | Where-Object { $_.Message -match 'Reset-PhantomSubmodulePointers error' }).Count | Should -Be 0
        } finally {
            Remove-Variable -Name RevertedSubmoduleTips -Scope Script -Force -ErrorAction SilentlyContinue
        }
    }
}
