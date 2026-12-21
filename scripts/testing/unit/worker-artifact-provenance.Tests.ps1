# Unit tests - a pull request the run opened under another GitHub login is still its delivered artefact (#5463)
#
# Run of 15/12 on #5431 (myia-ai-01): the agent pushed its submodule branch and opened
# jsboige/jsboige-mcp-servers#2219 itself. The #3560 pass (Get-DeliveredArtifacts) tied a pull
# request to the run by its author login == `git config user.name` of the worktree. On that seat
# the PR is by `jsboige`, its 5 commits by `myia-ai-01` (each signed `Lane: myia-ai-01:roo-extensions`,
# read again through the API on 17/12), and the phantom-pointer guard had already reverted
# mcps/internal to origin/main: the run read "FAIL — no actionable result produced".
#
# Stages (no GitHub call, no network: the PR facts come from a provider, the remotes are local
# bare repositories of the system temp):
# - the wiring is read in the worker's text - every platform;
# - the replay runs the REAL Get-DeliveredArtifacts on a real worktree with a real submodule, after
#   the REAL phantom-pointer guard reverted it - every platform (the worker's `cmd /c` git idiom is
#   replayed through sh where cmd.exe does not exist), and on windows-latest with cmd.exe itself
#   (CI job marshall-scripts-pester).
#
# Positive controls, measured on 17/12 and reported with the PR: on the worker of origin/main the
# behavioural tests are red (the tie function does not exist there); each single-site mutation of
# the tie (gate, reflog read, branch tip, trailer lane, legacy author, issue reference, run start)
# turns this file red on the fixed worker.
#
# Usage:
#   pwsh -NoProfile -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/worker-artifact-provenance.Tests.ps1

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
    foreach ($name in 'Test-WorktreeUsable', 'Get-PullRequestRunTie', 'Get-DeliveredArtifacts', 'Mark-TaskAsComplete',
            'Reset-PhantomSubmodulePointers', 'Test-SubmoduleCommitOnRemote', 'Get-SubmoduleHeadDeliveryVerdict',
            'Test-SubmoduleCommitPresentOnRemote', 'Get-SubmoduleLocalWork') {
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

    # The stubs the worker functions call, defined BEFORE the loader (#5519): its callee check
    # reads what is defined at the dot-source. No test here exercises a phantom-guard refusal,
    # so Save-PhantomRescueMarker only has to exist.
    $script:LogLines = @()
    function Write-Log { param($Message, $Level) $script:LogLines += [pscustomobject]@{ Level = "$Level"; Message = "$Message" } }
    function Get-Sha8([string]$Sha) { if ($Sha) { $Sha.Substring(0, [Math]::Min(8, $Sha.Length)) } else { '' } }
    function Save-PhantomRescueMarker { param($Ref) }

    # The functions under test are defined by the shared loader (#5519): it fails here, at
    # BeforeAll, when a loaded function calls a worker function neither loaded nor stubbed.
    $script:WorkerFns = . (Join-Path $PSScriptRoot 'Import-WorkerFunctions.ps1') -WorkerScriptPath $script:workerScript -Name @(
        'Test-WorktreeUsable', 'Get-PullRequestRunTie', 'Get-DeliveredArtifacts',
        'Reset-PhantomSubmodulePointers', 'Test-SubmoduleCommitOnRemote', 'Get-SubmoduleHeadDeliveryVerdict',
        'Test-SubmoduleCommitPresentOnRemote', 'Get-SubmoduleLocalWork')

    # The measured facts of the run (issue #5431 thread, PR jsboige/jsboige-mcp-servers#2219, API of 17/12).
    # `id` is what the phantom guard names a rescue branch after; PowerShell does not distinguish
    # $Task from $task.
    $script:task = [pscustomobject]@{ issueNumber = 5431; id = 'github-5431' }
    $script:runStart = [DateTime]'2026-12-15T10:44:13Z'      # worker-20261215-114413.log: 11:44:13 local, UTC+1
    $script:lane = 'myia-ai-01:roo-extensions'
    $script:pr2219 = @{
        Number      = 2219
        Url         = 'https://github.com/jsboige/jsboige-mcp-servers/pull/2219'
        Title       = 'perf(rsm): cut the cold start and instrument the PG mailbox read (roo-extensions #5431)'
        Body        = 'Work for roo-extensions #5431'
        HeadRefName = 'wt/5431-pg-inbox-perf'
        CreatedAt   = '2026-12-15T20:16:43Z'
        AuthorLogin = 'jsboige'                               # the login the worker posts with on ai-01
        HeadSha     = $null                                   # the commit the sandbox pushes, per test
        Repository  = 'jsboige/jsboige-mcp-servers'
    }

    # The measured PR with some of its fields replaced.
    function New-Pr([hashtable]$Changes = @{}) {
        $fields = @{}
        foreach ($key in $script:pr2219.Keys) { $fields[$key] = $script:pr2219[$key] }
        foreach ($key in $Changes.Keys) { $fields[$key] = $Changes[$key] }
        return [pscustomobject]$fields
    }

    function New-PrProvider($Prs) {
        return {
            param($repository, $searchQuery)
            foreach ($pr in $Prs) {
                if ("$($pr.Repository)" -eq $repository) { $pr }
            }
        }.GetNewClosure()
    }

    # Runs the extracted verdict chain with the given inputs and returns what it decided.
    function Invoke-Verdict {
        param([bool]$Success, [string]$PrUrl = $null, [array]$DeliveredArtifacts = @())
        $MachineId = $script:lane
        $HoldLock = $false
        $Body = $null
        $script:PhantomRescueRefused = $null
        $script:RescuedSubmoduleBranches = @()
        $script:RecoveryBranchName = $null
        . ([scriptblock]::Create($script:verdictIf.Extent.Text))
        [PSCustomObject]@{ Body = $Body; HoldLock = $HoldLock }
    }

    # The pass as the launcher calls it: the worktree only, the PR list from the provider.
    function Invoke-Reconcile {
        param([string]$WorktreePath, [object[]]$Prs, [string]$ClaimLane = $script:lane)
        $script:LogLines = @()
        @(Get-DeliveredArtifacts -Task $script:task -RunStartUtc $script:runStart -WorktreePath $WorktreePath `
            -PrListProvider (New-PrProvider $Prs) -ClaimLane $ClaimLane)
    }

    # The real phantom-pointer guard, with the session state it reads.
    function Invoke-PhantomGuard([string]$WorktreePath) {
        $script:LogLines = @()
        $script:Task = $script:task
        $script:PhantomRescueRefused = $null
        $script:RescuedSubmoduleBranches = @()
        $Reset = @(Reset-PhantomSubmodulePointers -WorktreePath $WorktreePath)
        [PSCustomObject]@{ Reset = $Reset; Log = @($script:LogLines) }
    }

    # Real repositories, in a sandbox of the system temp (git writes read-only objects, which
    # Pester cannot empty from a TestDrive). Hermetic: no inherited hooks, autocrlf, identity or
    # signature.
    # Git plumbing writes to stderr (a hint, a rejected push). Under Windows PowerShell each
    # redirected line is an error record, terminating under $ErrorActionPreference = 'Stop' - which
    # a host running Pester from its own scope hands down. The suite states what it expects below;
    # stderr is not it.
    $ErrorActionPreference = 'Continue'
    $script:Sandbox = Join-Path ([System.IO.Path]::GetTempPath()) "g5463-run-tie-$([guid]::NewGuid().Guid.Substring(0,8))"
    New-Item -ItemType Directory -Path $script:Sandbox -Force | Out-Null
    $script:EmptyGitConfig = Join-Path $script:Sandbox 'empty.gitconfig'
    [System.IO.File]::WriteAllText($script:EmptyGitConfig, '')
    $script:prevCfgGlobal   = $env:GIT_CONFIG_GLOBAL
    $script:prevCfgNoSystem = $env:GIT_CONFIG_NOSYSTEM
    $env:GIT_CONFIG_GLOBAL   = $script:EmptyGitConfig
    $env:GIT_CONFIG_NOSYSTEM = '1'

    $script:originSub = Join-Path $script:Sandbox 'origin-sub.git'
    $script:originParent = Join-Path $script:Sandbox 'origin-parent.git'
    git init -q --bare -b main $script:originSub
    git init -q --bare -b main $script:originParent

    $subSrc = Join-Path $script:Sandbox 'sub-src'
    git init -q -b main $subSrc
    [System.IO.File]::WriteAllText((Join-Path $subSrc 'README.md'), "submodule`n")
    git -C $subSrc add README.md
    git -C $subSrc -c user.name=t -c user.email=t@example.test -c commit.gpgsign=false commit -q -m 'sub init'
    git -C $subSrc push -q $script:originSub main

    $parentSrc = Join-Path $script:Sandbox 'parent-src'
    git init -q -b main $parentSrc
    [System.IO.File]::WriteAllText((Join-Path $parentSrc 'README.md'), "parent`n")
    git -C $parentSrc add README.md
    git -C $parentSrc -c user.name=t -c user.email=t@example.test -c commit.gpgsign=false commit -q -m 'parent init'
    git -C $parentSrc -c protocol.file.allow=always submodule add -q $script:originSub mcps/internal
    git -C $parentSrc -c user.name=t -c user.email=t@example.test -c commit.gpgsign=false commit -q -m 'add mcps/internal'
    git -C $parentSrc push -q $script:originParent main

    # The seat's main checkout, as the worker knows it: the identity the seat commits with.
    $script:main = Join-Path $script:Sandbox 'main'
    git clone -q $script:originParent $script:main
    git -C $script:main -c protocol.file.allow=always submodule update -q --init
    git -C $script:main config user.name myia-ai-01
    git -C $script:main config user.email myia.ai.01.myia@gmail.com
    $script:subMainTip = (git -C $script:originSub rev-parse refs/heads/main).Trim()

    $script:Worktrees = @()

    function New-SandboxWorktree([string]$Name) {
        $wt = Join-Path $script:Sandbox $Name
        git -C $script:main worktree add -q -b "wt/$Name" $wt 2>$null
        if ($LASTEXITCODE -ne 0) { throw "worktree add failed for $Name (exit $LASTEXITCODE)" }
        git -C $wt -c protocol.file.allow=always submodule update -q --init 2>$null
        if ($LASTEXITCODE -ne 0) { throw "submodule update failed in $Name (exit $LASTEXITCODE)" }
        $script:Worktrees += $wt
        return $wt
    }

    # A commit of the run: authored with the seat's name, signed with the lane trailer.
    function New-AgentCommit([string]$Repo, [string]$FileName, [string]$Subject, [string]$Lane = $script:lane) {
        [System.IO.File]::WriteAllText((Join-Path $Repo $FileName), "work on $FileName`n")
        git -C $Repo add -- $FileName 2>$null
        if ($LASTEXITCODE -ne 0) { throw "git add failed in $Repo" }
        $Message = if ($Lane) { "$Subject`n`nLane: $Lane`n" } else { "$Subject`n" }
        $MessageFile = Join-Path $script:Sandbox "msg-$([guid]::NewGuid().Guid.Substring(0,8)).txt"
        [System.IO.File]::WriteAllText($MessageFile, $Message)
        git -C $Repo -c user.name=myia-ai-01 -c user.email=myia.ai.01.myia@gmail.com -c commit.gpgsign=false commit -q -F $MessageFile 2>$null
        if ($LASTEXITCODE -ne 0) { throw "commit failed in $Repo" }
        return (git -C $Repo rev-parse HEAD).Trim()
    }

    # The push of the real run: the PR branch is NEW on the origin, as it was on GitHub, and the
    # push succeeds. Several replays share the sandbox origins: the branch of the previous replay
    # is dropped first, or this push would be refused - and a refused push is not the run replayed.
    function Push-RunBranch([string]$Repo, [string]$RefSpec, [string]$Origin = $script:originSub) {
        $RemoteRef = ($RefSpec -split ':')[-1]
        if ($RemoteRef -notmatch '^refs/') { $RemoteRef = "refs/heads/$RemoteRef" }
        git -C $Origin update-ref -d $RemoteRef 2>$null
        if ($LASTEXITCODE -ne 0) { throw "update-ref -d $RemoteRef failed on $Origin (exit $LASTEXITCODE)" }
        git -C $Repo push -q origin $RefSpec 2>$null
        if ($LASTEXITCODE -ne 0) { throw "push $RefSpec from $Repo refused (exit $LASTEXITCODE)" }
    }
}

AfterAll {
    $ErrorActionPreference = 'Continue'
    $env:GIT_CONFIG_GLOBAL = $script:prevCfgGlobal
    $env:GIT_CONFIG_NOSYSTEM = $script:prevCfgNoSystem
    if ($script:main -and (Test-Path -LiteralPath $script:main)) {
        foreach ($wt in @($script:Worktrees)) {
            # A worktree that is no longer a registered checkout cannot be removed as one; the
            # prune below drops its registration, the sandbox removal its folder.
            if (Test-Path -LiteralPath (Join-Path $wt '.git')) {
                git -C $script:main worktree remove --force $wt 2>$null
                if ($LASTEXITCODE -ne 0) { throw "worktree remove failed for $wt (exit $LASTEXITCODE)" }
            }
        }
        git -C $script:main worktree prune 2>$null
    }
    if ($script:Sandbox -and (Test-Path -LiteralPath $script:Sandbox)) {
        Remove-Item -LiteralPath $script:Sandbox -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Describe "Worker artifact reconciliation - the tie between a pull request and the run (#5463)" {

    BeforeEach {
        $ErrorActionPreference = 'Continue'
    }

    Context "Wiring" {

        It "parses the worker without syntax errors" {
            $script:parseErrors.Count | Should -Be 0
        }

        It "defines Get-PullRequestRunTie and reads it from the pull request pass" {
            $script:fn['Get-PullRequestRunTie'] | Should -Not -BeNullOrEmpty
            $script:fn['Get-DeliveredArtifacts'] | Should -Not -BeNullOrEmpty
            $pass = $script:fn['Get-DeliveredArtifacts'].Extent.Text
            $pass | Should -Match 'Get-PullRequestRunTie -CheckoutPaths \$CheckoutPaths -PullRequest \$PullRequest -ClaimLane \$ClaimLane'
        }

        It "opens the pull request pass without git config user.name: a checkout to read is enough" {
            $pass = $script:fn['Get-DeliveredArtifacts'].Extent.Text
            $pass | Should -Match 'if \(\$IssueNumber -and \(\$ExpectedAuthor -or \$CheckoutPaths\.Count -gt 0\)\)'
            $pass | Should -Not -Match 'if \(\$IssueNumber -and \$ExpectedAuthor\) \{'
        }

        It "keeps the author comparison where it holds, as one tie among others - never as the only one" {
            $pass = $script:fn['Get-DeliveredArtifacts'].Extent.Text
            $pass | Should -Match 'if \(\$ExpectedAuthor -and \$PullRequestAuthor -eq \$ExpectedAuthor -and \$MatchesRunProvenance\) \{'
            # The acceptance of the worker before #5463.
            $pass | Should -Not -Match 'if \(\$ReferencesIssue -and \$CreatedAt -ge \$RunStart -and \$PullRequestAuthor -eq \$ExpectedAuthor'
        }

        It "reads no remote-tracking ref and makes no GitHub call from the tie" {
            $tie = $script:fn['Get-PullRequestRunTie'].Extent.Text
            $tie | Should -Not -Match 'refs/remotes'
            $tie | Should -Not -Match 'gh (api|pr|issue)'
            $tie | Should -Match 'reflog show HEAD'
            $tie | Should -Match 'trailers:key=Lane,valueonly'
        }

        It "keeps the tie on the artefact, for the report and the audit" {
            $pass = $script:fn['Get-DeliveredArtifacts'].Extent.Text
            $pass | Should -Match 'Tie = \$RunTie'
            $pass | Should -Match 'tied to the run by \$RunTie'
        }

        It "reads a checkout only when it is its own toplevel" {
            $pass = $script:fn['Get-DeliveredArtifacts'].Extent.Text
            $pass | Should -Match 'if \(\$WorktreePath -and \(Test-WorktreeUsable -WorktreePath \$WorktreePath\)\)'
            $pass | Should -Match 'if \(Test-WorktreeUsable -WorktreePath \$RunSubmodulePath\) \{ \$CheckoutPaths \+= \$RunSubmodulePath \}'
        }
    }

    Context "The replay of 15/12 (#5431, PR jsboige-mcp-servers#2219)" {

        It "control - nothing to read the run from: the author mismatch alone still decides, nothing is delivered" {
            # The answer of the worker of main, and of any seat whose worktree is gone.
            $artifacts = @(Invoke-Reconcile -WorktreePath $null -Prs @((New-Pr @{ HeadSha = '5e76658e58719c8131d688c02aed6b01f433c0b9' })))

            $artifacts.Count | Should -Be 0
        }

        It "replays the run: commits by myia-ai-01, PR by jsboige, submodule on a branch and reverted by the guard - the PR is delivered" {
            $wt = New-SandboxWorktree 'wt-5431'
            $sub = Join-Path $wt 'mcps/internal'
            # The facts of the seat: the worktree commits as myia-ai-01, the PR is posted as jsboige.
            (git -C $wt config --get user.name).Trim() | Should -Be 'myia-ai-01'

            # The agent works on a branch of the submodule, signs and pushes it, opens its PR there.
            git -C $sub checkout -q -b $script:pr2219.HeadRefName 2>$null
            $Head = New-AgentCommit -Repo $sub -FileName 'pg-inbox.mjs' -Subject 'perf(rsm): instrument the PG mailbox read'
            (git -C $sub log -1 --format=%an $Head).Trim() | Should -Be 'myia-ai-01'
            Push-RunBranch -Repo $sub -RefSpec $script:pr2219.HeadRefName
            $Pr = New-Pr @{ HeadSha = $Head }

            # Before the report, the phantom-pointer guard reverts the pointer (#5386 path).
            $guard = Invoke-PhantomGuard -WorktreePath $wt
            $guard.Reset | Should -Contain 'mcps/internal'
            @($guard.Log | Where-Object { $_.Message -match 'TIP ALREADY ON REMOTE \(#5386\)' }).Count | Should -Be 1
            (git -C $sub rev-parse HEAD).Trim() | Should -Be $script:subMainTip
            # The branch name survived the revert (the branch was moved), the tip it was pushed at did not.
            (git -C $sub branch --show-current).Trim() | Should -Be $script:pr2219.HeadRefName
            (git -C $sub rev-parse "refs/heads/$($script:pr2219.HeadRefName)").Trim() | Should -Be $script:subMainTip

            $artifacts = @(Invoke-Reconcile -WorktreePath $wt -Prs @($Pr))

            $artifacts.Count | Should -Be 1
            $artifacts[0].Type | Should -Be 'pull_request'
            $artifacts[0].Repository | Should -Be 'jsboige/jsboige-mcp-servers'
            $artifacts[0].Number | Should -Be 2219
            $artifacts[0].Url | Should -Be $script:pr2219.Url
            $artifacts[0].Tie | Should -Be 'head-commit'
            @($script:LogLines | Where-Object { $_.Message -match 'jsboige/jsboige-mcp-servers#2219 tied to the run by head-commit' }).Count | Should -Be 1
        }

        It "replays the run on a detached submodule checkout, the state git submodule update leaves" {
            $wt = New-SandboxWorktree 'wt-5431-detached'
            $sub = Join-Path $wt 'mcps/internal'
            (@(git -C $sub branch --show-current 2>$null) -join '').Trim() | Should -Be ''

            # The agent commits where HEAD is and pushes that commit under the PR's head ref.
            $Head = New-AgentCommit -Repo $sub -FileName 'pg-inbox.mjs' -Subject 'perf(rsm): instrument the PG mailbox read'
            Push-RunBranch -Repo $sub -RefSpec "HEAD:refs/heads/$($script:pr2219.HeadRefName)"

            $guard = Invoke-PhantomGuard -WorktreePath $wt
            $guard.Reset | Should -Contain 'mcps/internal'
            (git -C $sub rev-parse HEAD).Trim() | Should -Be $script:subMainTip
            git -C $sub rev-parse --verify --quiet "refs/heads/$($script:pr2219.HeadRefName)" 2>$null | Should -BeNullOrEmpty

            $artifacts = @(Invoke-Reconcile -WorktreePath $wt -Prs @((New-Pr @{ HeadSha = $Head })))

            $artifacts.Count | Should -Be 1
            $artifacts[0].Number | Should -Be 2219
            $artifacts[0].Tie | Should -Be 'head-commit'
        }

        It "ends in the #3560 verdict: the run fails, the PR is named, the issue lock is held" {
            $wt = New-SandboxWorktree 'wt-5431-verdict'
            $sub = Join-Path $wt 'mcps/internal'
            git -C $sub checkout -q -b $script:pr2219.HeadRefName 2>$null
            $Head = New-AgentCommit -Repo $sub -FileName 'pg-inbox.mjs' -Subject 'perf(rsm): instrument the PG mailbox read'
            Push-RunBranch -Repo $sub -RefSpec $script:pr2219.HeadRefName
            $null = Invoke-PhantomGuard -WorktreePath $wt

            $artifacts = @(Invoke-Reconcile -WorktreePath $wt -Prs @((New-Pr @{ HeadSha = $Head })))
            $v = Invoke-Verdict -Success $false -DeliveredArtifacts $artifacts

            $v.Body | Should -Match '\[RESULT\] myia-ai-01:roo-extensions: FAIL — run terminal en échec, mais artefacts livrés et vérifiés'
            $v.Body | Should -Match ([regex]::Escape("PR #2219 $($script:pr2219.Url)"))
            $v.Body | Should -Match 'ne pas redispatcher \(#3560\)'
            $v.Body | Should -Not -Match 'no actionable result produced'
            $v.HoldLock | Should -Be $true
        }

        It "a PR the agent opened in the parent repository, under the other login, is delivered too" {
            # The shape of a run that changes the parent only: its own branch, pushed, PR by jsboige.
            $wt = New-SandboxWorktree 'wt-5431-parent'
            $Branch = (git -C $wt branch --show-current).Trim()
            $Head = New-AgentCommit -Repo $wt -FileName 'work.ps1' -Subject 'fix(worker): tie a PR to the run'
            Push-RunBranch -Origin $script:originParent -Repo $wt -RefSpec $Branch

            $artifacts = @(Invoke-Reconcile -WorktreePath $wt -Prs @((New-Pr @{ Repository = 'jsboige/roo-extensions'; Url = 'https://example.test/roo-extensions/pull/1'; HeadRefName = $Branch; HeadSha = $Head })))

            $artifacts.Count | Should -Be 1
            $artifacts[0].Repository | Should -Be 'jsboige/roo-extensions'
            $artifacts[0].Tie | Should -Be 'head-commit'
        }
    }

    Context "What ties a pull request to the run" {

        It "the Lane trailer of this run on a head committed in another checkout of the same machine" {
            $wt = New-SandboxWorktree 'wt-lane'
            # The interactive session of the same lane commits in the main checkout, under another
            # branch name than the PR's: neither the worktree's reflog nor a branch tip can say it.
            git -C $script:main checkout -q -b session/coord 2>$null
            try {
                $Head = New-AgentCommit -Repo $script:main -FileName 'session.txt' -Subject 'feat: signed by the lane'
            }
            finally {
                git -C $script:main checkout -q main 2>$null
            }
            $reflog = @(git -C $wt reflog show HEAD --format=%H)
            $reflog | Should -Not -Contain $Head

            $artifacts = @(Invoke-Reconcile -WorktreePath $wt -Prs @((New-Pr @{ HeadRefName = 'wt/pushed-from-session'; HeadSha = $Head })))

            $artifacts.Count | Should -Be 1
            $artifacts[0].Tie | Should -Be 'lane-trailer'
        }

        It "the Lane trailer of ANOTHER lane is no tie" {
            $wt = New-SandboxWorktree 'wt-lane-other'
            git -C $script:main checkout -q -b session/other 2>$null
            try {
                $Head = New-AgentCommit -Repo $script:main -FileName 'session.txt' -Subject 'feat: signed elsewhere' -Lane 'myia-po-2026:roo-extensions'
            }
            finally {
                git -C $script:main checkout -q main 2>$null
            }

            $artifacts = @(Invoke-Reconcile -WorktreePath $wt -Prs @((New-Pr @{ HeadRefName = 'wt/pushed-from-elsewhere'; HeadSha = $Head })))

            $artifacts.Count | Should -Be 0
        }

        It "an unsigned head the run never checked out is no tie" {
            $wt = New-SandboxWorktree 'wt-unsigned'
            git -C $script:main checkout -q -b session/plain 2>$null
            try {
                $Head = New-AgentCommit -Repo $script:main -FileName 'session.txt' -Subject 'feat: unsigned' -Lane ''
            }
            finally {
                git -C $script:main checkout -q main 2>$null
            }

            $artifacts = @(Invoke-Reconcile -WorktreePath $wt -Prs @((New-Pr @{ HeadRefName = 'wt/pushed-from-nowhere'; HeadSha = $Head })))

            $artifacts.Count | Should -Be 0
        }

        It "a head the run only fetched is no tie: a remote-tracking ref is not provenance" {
            $wt = New-SandboxWorktree 'wt-fetched'
            # Another lane pushes from its own clone; this run's fetch brings the commit - nothing more.
            $other = Join-Path $script:Sandbox 'other-lane'
            git clone -q $script:originParent $other 2>$null
            git -C $other checkout -q -b wt/foreign-lane 2>$null
            $Head = New-AgentCommit -Repo $other -FileName 'foreign.txt' -Subject 'feat: another lane' -Lane 'myia-po-2026:roo-extensions'
            Push-RunBranch -Origin $script:originParent -Repo $other -RefSpec 'wt/foreign-lane'
            git -C $wt fetch -q origin 2>$null
            (git -C $wt rev-parse refs/remotes/origin/wt/foreign-lane).Trim() | Should -Be $Head
            git -C $wt cat-file -e "$Head^{commit}" 2>$null
            $LASTEXITCODE | Should -Be 0

            $artifacts = @(Invoke-Reconcile -WorktreePath $wt -Prs @((New-Pr @{ HeadRefName = 'wt/foreign-lane'; HeadSha = $Head })))

            $artifacts.Count | Should -Be 0
        }

        It "a PR without the head commit in its facts cannot be tied without its author" {
            # The item of a provider that predates HeadSha: only the author tie remains.
            $wt = New-SandboxWorktree 'wt-no-sha'
            $sub = Join-Path $wt 'mcps/internal'
            git -C $sub checkout -q -b $script:pr2219.HeadRefName 2>$null
            $null = New-AgentCommit -Repo $sub -FileName 'pg-inbox.mjs' -Subject 'perf(rsm): instrument the PG mailbox read'
            $Pr = New-Pr
            $Pr.PSObject.Properties.Remove('HeadSha')

            $artifacts = @(Invoke-Reconcile -WorktreePath $wt -Prs @($Pr))

            $artifacts.Count | Should -Be 0
        }

        It "where the seat's GitHub login IS its git user.name, the author and the branch still tie the PR" {
            $wt = New-SandboxWorktree 'wt-legacy'
            $Branch = (git -C $wt branch --show-current).Trim()
            $Head = (git -C $wt rev-parse HEAD).Trim()

            $artifacts = @(Invoke-Reconcile -WorktreePath $wt -Prs @((New-Pr @{ Repository = 'jsboige/roo-extensions'; HeadRefName = $Branch; HeadSha = $Head; AuthorLogin = 'myia-ai-01' })))

            $artifacts.Count | Should -Be 1
            $artifacts[0].Tie | Should -Be 'author+branch'
        }

        It "a foreign author on the checked-out branch name, whose head the run never had, ties nothing" {
            # The shape the #3560 tests already reject: the branch name alone is not the run's.
            $wt = New-SandboxWorktree 'wt-foreign-author'
            $Branch = (git -C $wt branch --show-current).Trim()

            $artifacts = @(Invoke-Reconcile -WorktreePath $wt -Prs @((New-Pr @{ Repository = 'jsboige/roo-extensions'; HeadRefName = $Branch; HeadSha = '1111111111111111111111111111111111111111'; AuthorLogin = 'other-account' })))

            $artifacts.Count | Should -Be 0
        }

        It "a branch name carrying command separators reaches no command line: no tie, nothing written" {
            # rx#5478 review (NanoClaw P3, web1 MX-1): the plain-ref filter is what keeps HeadRefName
            # out of the `cmd /c` line, and no case held it. Without the filter this name runs a
            # second command once the branch read fails: `||` is a separator for cmd.exe and for the
            # sh shim alike, and the trailing `"x` keeps the quotes balanced in both.
            $wt = New-SandboxWorktree 'wt-metachar'
            $Marker = Join-Path $script:Sandbox "injected-$([guid]::NewGuid().Guid.Substring(0,8)).txt"
            $Pr = New-Pr @{ HeadRefName = "x"" || echo INJECTED > $Marker || rem ""x"; HeadSha = '2222222222222222222222222222222222222222' }

            $tie = Get-PullRequestRunTie -CheckoutPaths @($wt) -PullRequest $Pr -ClaimLane $script:lane

            $tie | Should -BeNullOrEmpty
            Test-Path -LiteralPath $Marker | Should -BeFalse
        }
    }

    Context "The pass still requires the issue and the run window" {

        BeforeEach {
            $script:wtWindow = New-SandboxWorktree "wt-window-$([guid]::NewGuid().Guid.Substring(0,6))"
            $script:headWindow = New-AgentCommit -Repo $script:wtWindow -FileName 'work.ps1' -Subject 'fix: in the window'
        }

        It "a PR that does not reference the issue is not an artefact, whoever its head is" {
            $Pr = New-Pr @{ Repository = 'jsboige/roo-extensions'; HeadRefName = (git -C $script:wtWindow branch --show-current).Trim(); HeadSha = $script:headWindow; Title = 'fix: unrelated work'; Body = '' }

            $artifacts = @(Invoke-Reconcile -WorktreePath $script:wtWindow -Prs @($Pr))

            $artifacts.Count | Should -Be 0
        }

        It "a PR created before the run started is not an artefact of this run" {
            $Branch = (git -C $script:wtWindow branch --show-current).Trim()
            $Pr = New-Pr @{ Repository = 'jsboige/roo-extensions'; HeadRefName = $Branch; HeadSha = $script:headWindow; CreatedAt = '2026-12-15T09:00:00Z' }

            $artifacts = @(Invoke-Reconcile -WorktreePath $script:wtWindow -Prs @($Pr))

            $artifacts.Count | Should -Be 0
        }
    }

    Context "The worktree as the launcher hands it over" {

        It "reconciles without git config user.name: the tie does not depend on the seat's identity" {
            $wt = New-SandboxWorktree 'wt-no-username'
            $Branch = (git -C $wt branch --show-current).Trim()
            $Head = New-AgentCommit -Repo $wt -FileName 'work.ps1' -Subject 'fix: seat without user.name'
            git -C $script:main config --unset user.name
            try {
                git -C $wt config --get user.name 2>$null | Should -BeNullOrEmpty
                $artifacts = @(Invoke-Reconcile -WorktreePath $wt -Prs @((New-Pr @{ Repository = 'jsboige/roo-extensions'; HeadRefName = $Branch; HeadSha = $Head })))
            }
            finally {
                git -C $script:main config user.name myia-ai-01
            }

            $artifacts.Count | Should -Be 1
            $artifacts[0].Tie | Should -Be 'head-commit'
        }

        It "reads the worktree behind a trailing path separator" {
            $wt = New-SandboxWorktree 'wt-trailing'
            $Branch = (git -C $wt branch --show-current).Trim()
            $Head = New-AgentCommit -Repo $wt -FileName 'work.ps1' -Subject 'fix: trailing separator'

            $artifacts = @(Invoke-Reconcile -WorktreePath ($wt + [IO.Path]::DirectorySeparatorChar) -Prs @((New-Pr @{ Repository = 'jsboige/roo-extensions'; HeadRefName = $Branch; HeadSha = $Head })))

            $artifacts.Count | Should -Be 1
            $artifacts[0].Tie | Should -Be 'head-commit'
        }

        It "a folder that is no checkout reconciles nothing" {
            $plain = Join-Path $script:Sandbox 'not-a-worktree'
            New-Item -ItemType Directory -Path $plain -Force | Out-Null

            $artifacts = @(Invoke-Reconcile -WorktreePath $plain -Prs @((New-Pr @{ HeadSha = '5e76658e58719c8131d688c02aed6b01f433c0b9' })))

            $artifacts.Count | Should -Be 0
        }

        It "a de-registered worktree is not read: the main checkout it lets git climb to ties nothing" {
            # #2609: the agent removed its worktree's registration, the folder stayed - inside the
            # main checkout, so `git -C` there answers for the main checkout (#3454).
            $wt = Join-Path $script:main '.wt/wt-gone'
            git -C $script:main worktree add -q -b wt/gone $wt 2>$null
            $script:Worktrees += $wt
            Remove-Item -LiteralPath (Join-Path $wt '.git') -Force
            ((git -C $wt rev-parse --show-toplevel).Trim() -replace '\\', '/') | Should -Be ($script:main -replace '\\', '/')

            # A commit of the main checkout's own history: this run never had it checked out.
            $Head = New-AgentCommit -Repo $script:main -FileName 'main-only.txt' -Subject 'fix: main checkout only' -Lane ''
            try {
                $artifacts = @(Invoke-Reconcile -WorktreePath $wt -Prs @((New-Pr @{ Repository = 'jsboige/roo-extensions'; HeadRefName = 'wt/never-here'; HeadSha = $Head })))
            }
            finally {
                git -C $script:main reset -q --hard HEAD~1 2>$null
            }

            $artifacts.Count | Should -Be 0
        }
    }
}
