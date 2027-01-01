# worker-resume-worktree.Tests.ps1 -- an interrupted task is found again (#6069)
#
# The worker named a worktree after the SUBJECT of its task (an issue title: it never
# holds its own number and may cite another) and looked for it, at the next run, by the
# NUMBER of the task id. The two never met: every interrupted GitHub task was redone
# from scratch (ai-01, 01/01/2027: #6061 taken twice, the second time beside its own
# unfinished worktree). The former test passed because it typed the folder name itself.
#
# Here the real Create-Worktree makes the name and the real Find-ExistingWorktree looks
# for it, on a real git repository. The rest pins what the match switched on for GitHub
# tasks: a "clean" worktree is removed only when nothing in it is the only copy.
#
# Run:
#   powershell -ExecutionPolicy Bypass -Command "Invoke-Pester -Path ./scripts/testing/unit/worker-resume-worktree.Tests.ps1 -Output Detailed"

BeforeAll {
    $script:SavedComputerName = $env:COMPUTERNAME
    if (-not $env:COMPUTERNAME) { $env:COMPUTERNAME = 'seat-6069' }
    $script:Machine = $env:COMPUTERNAME.ToLower()
    if (-not (Get-Command cmd -ErrorAction SilentlyContinue)) {
        # Linux runner: the worker's `cmd /c "git ..."` lines are plain sh as well.
        function cmd { & sh -c $args[1] }
    }

    $script:LogLines = New-Object System.Collections.ArrayList
    function Write-Log { param([string]$Message, [string]$Level = 'INFO') [void]$script:LogLines.Add("[$Level] $Message") }
    function ConvertTo-SpawnCwd { param([string]$Path) return $Path }
    function Sync-McpSubmoduleBuild { param([string]$Path) }
    function Invoke-BoundedSubmoduleInit { param($WorktreePath, $Subpath, $LogLabel) }
    function Remove-Worktree { param([string]$WorktreePath) [void]$script:Removed.Add($WorktreePath) }
    function Reset-WorktreeForMaintenance { param([string]$WorktreePath) [void]$script:Reset.Add($WorktreePath); return $true }

    # Path given explicitly: on Windows PowerShell 5.1 the helper's default does not resolve.
    $script:WorkerPath = Join-Path $PSScriptRoot '../../scheduling/start-claude-worker.ps1'
    $script:WorkerFns = . (Join-Path $PSScriptRoot 'Import-WorkerFunctions.ps1') -WorkerScriptPath $script:WorkerPath -Name @(
        'Get-TaskIssueNumber', 'Get-LocalOnlyCommitCount', 'Find-ExistingWorktree', 'Create-Worktree',
        'Test-PhantomRescueMarker', 'Get-WorktreeGitDirPath')

    $script:PrevCfgGlobal = $env:GIT_CONFIG_GLOBAL
    $script:PrevCfgNoSystem = $env:GIT_CONFIG_NOSYSTEM
    $script:EmptyGitConfig = Join-Path $TestDrive 'empty.gitconfig'
    [System.IO.File]::WriteAllText($script:EmptyGitConfig, '')
    $env:GIT_CONFIG_GLOBAL = $script:EmptyGitConfig
    $env:GIT_CONFIG_NOSYSTEM = '1'

    function Invoke-TestGit([string]$Repo, [string[]]$GitArgs) {
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            $out = @(& git -C $Repo -c user.email=test@example.com -c user.name=test -c commit.gpgsign=false @GitArgs 2>&1 | ForEach-Object { "$_" })
            $code = $LASTEXITCODE
        } finally { $ErrorActionPreference = $prevEap }
        if ($code -ne 0) { throw "git -C '$Repo' $($GitArgs -join ' ') => exit $code : $($out -join ' | ')" }
        return $out
    }
    function Add-TestCommit([string]$Repo, [string]$Subject) {
        [System.IO.File]::AppendAllText((Join-Path $Repo 'work.txt'), "$Subject`n")
        Invoke-TestGit $Repo @('add', '--all') | Out-Null
        Invoke-TestGit $Repo @('commit', '--quiet', '-m', $Subject) | Out-Null
        return "$(@(Invoke-TestGit $Repo @('rev-parse', 'HEAD'))[-1])".Trim()
    }
    function New-TestRepo([string]$Name) {
        $origin = Join-Path $TestDrive "$Name-origin.git"
        $repo = Join-Path $TestDrive $Name
        New-Item -ItemType Directory -Path $origin, $repo -Force | Out-Null
        Invoke-TestGit $origin @('init', '--quiet', '--bare', '--initial-branch=main') | Out-Null
        Invoke-TestGit $repo @('init', '--quiet', '--initial-branch=main') | Out-Null
        # mcps/ ignored: a nested checkout there leaves the parent status clean.
        [System.IO.File]::WriteAllText((Join-Path $repo '.gitignore'), ".claude/worktrees/`nmcps/`n")
        Invoke-TestGit $repo @('add', '--all') | Out-Null
        Invoke-TestGit $repo @('commit', '--quiet', '-m', 'base') | Out-Null
        Invoke-TestGit $repo @('remote', 'add', 'origin', $origin) | Out-Null
        Invoke-TestGit $repo @('push', '--quiet', 'origin', 'main') | Out-Null
        $script:RepoRoot = $repo
        $script:UseWorktree = $true
        $script:Removed = New-Object System.Collections.ArrayList
        $script:Reset = New-Object System.Collections.ArrayList
        $script:LogLines.Clear()
        return $repo
    }
    # A worktree left by an earlier run, made like the worker makes it (base origin/main).
    function New-LeftWorktree([string]$Repo, [string]$Key) {
        $branch = "wt/$Key-$script:Machine-20260101-000000"
        $path = Join-Path $Repo ".claude/worktrees/$($branch.Replace('/', '-'))"
        Invoke-TestGit $Repo @('worktree', 'add', '--quiet', $path, '-b', $branch, 'origin/main') | Out-Null
        return [pscustomobject]@{ Path = $path; Branch = $branch }
    }
    function Resolve-Full([string]$Path) { return (Resolve-Path -LiteralPath $Path).ProviderPath }
}

AfterAll {
    $env:GIT_CONFIG_GLOBAL = $script:PrevCfgGlobal
    $env:GIT_CONFIG_NOSYSTEM = $script:PrevCfgNoSystem
    $env:COMPUTERNAME = $script:SavedComputerName
}

Describe 'the name of a worktree is the one the next run looks for (#6069)' {

    It '<Id> / "<Subject>" -> <Key>' -TestCases @(
        @{ Id = 'github-7001'; Subject = 'fix(x): a title without any number'; Key = '7001' }
        @{ Id = 'github-7001'; Subject = 'follow-up of #7002: a title that cites another issue'; Key = '7001' }
        @{ Id = 'issue-7003'; Subject = 'REPRISE: waits for an answer on #7002'; Key = '7003' }
        @{ Id = 'msg-20270101-abc'; Subject = '[TASK] please take #7004'; Key = '7004' }
        @{ Id = 'msg-20270101-abc'; Subject = '[TASK] no number at all'; Key = 'worker' }
    ) {
        $repo = New-TestRepo "name-$Key-$([guid]::NewGuid().ToString('N').Substring(0, 6))"
        $task = @{ id = $Id; subject = $Subject; prompt = 'do it'; source = 'github' }

        $made = Create-Worktree -TaskId $task.id -Task $task
        Split-Path -Leaf $made | Should -BeLike "wt-$Key-$script:Machine-*"
        Add-TestCommit $made 'chore(worker): [UNFINISHED] work preserved after the time limit (#5708)' | Out-Null

        $again = @{ id = $Id; subject = $Subject; prompt = 'do it'; source = 'github' }
        Create-Worktree -TaskId $again.id -Task $again | Should -Be $made
        $again.prompt | Should -Match '^\[CONTINUATION FROM PREVIOUS SESSION'
        @(Invoke-TestGit $repo @('worktree', 'list')).Count | Should -Be 2
    }

    It 'nothing else in the worker reads the number of a task in its subject' {
        $text = [System.IO.File]::ReadAllText((Resolve-Full $script:WorkerPath))
        [regex]::Matches($text, "(?i)subject\s+-match\s+'#").Count | Should -Be 1
        $script:WorkerFns['Get-TaskIssueNumber'].Extent.Text | Should -Match "Subject -match '#"
    }
}

Describe 'a clean worktree is removed only when nothing in it is the only copy (#6069)' {

    BeforeEach {
        $script:Fx = New-TestRepo "clean-$([guid]::NewGuid().ToString('N').Substring(0, 6))"
        $script:Left = New-LeftWorktree $script:Fx '7001'
        $script:Task = @{ id = 'github-7001'; subject = 'a title'; prompt = 'do it'; source = 'github' }
    }

    It 'commits never pushed: the next run resumes there' {
        $tip = Add-TestCommit $script:Left.Path 'fix(x): first half'
        # Witness: `worktree add ... origin/main` sets an upstream, which is not a push.
        "$(Invoke-TestGit $script:Left.Path @('config', '--get', "branch.$($script:Left.Branch).merge"))" | Should -Be 'refs/heads/main'

        $got = Create-Worktree -TaskId $script:Task.id -Task $script:Task
        Resolve-Full $got | Should -Be (Resolve-Full $script:Left.Path)
        $script:Removed.Count | Should -Be 0
        $script:Task.prompt | Should -Match 'commits never pushed'
        "$(Invoke-TestGit $got @('rev-parse', 'HEAD'))" | Should -Be $tip
    }

    It 'every commit on the remote: removed, and a new worktree is made' {
        Add-TestCommit $script:Left.Path 'fix(x): delivered' | Out-Null
        Invoke-TestGit $script:Left.Path @('push', '--quiet', '-u', 'origin', $script:Left.Branch) | Out-Null

        $got = Create-Worktree -TaskId $script:Task.id -Task $script:Task
        $script:Removed.Count | Should -Be 1
        Resolve-Full $script:Removed[0] | Should -Be (Resolve-Full $script:Left.Path)
        Split-Path -Leaf $got | Should -Not -Be (Split-Path -Leaf $script:Left.Path)
    }

    It '<Case>: neither resumed nor removed, a new worktree is made' -TestCases @(
        @{ Case = 'pushed once, remote branch gone (delivered by a squash?)' }
        @{ Case = 'detached HEAD with a commit' }
        @{ Case = 'a commit that only the submodule checkout holds' }
    ) {
        switch -Wildcard ($Case) {
            'pushed once*' {
                Add-TestCommit $script:Left.Path 'fix(x): delivered' | Out-Null
                Invoke-TestGit $script:Left.Path @('push', '--quiet', '-u', 'origin', $script:Left.Branch) | Out-Null
                Invoke-TestGit $script:Left.Path @('push', '--quiet', 'origin', '--delete', $script:Left.Branch) | Out-Null
            }
            'detached*' {
                Invoke-TestGit $script:Left.Path @('checkout', '--quiet', '--detach') | Out-Null
                Add-TestCommit $script:Left.Path 'fix(x): on no branch' | Out-Null
            }
            'a commit that only*' {
                Add-TestCommit $script:Left.Path 'fix(x): delivered' | Out-Null
                Invoke-TestGit $script:Left.Path @('push', '--quiet', '-u', 'origin', $script:Left.Branch) | Out-Null
                $sub = Join-Path $script:Left.Path 'mcps/internal'
                Invoke-TestGit $script:Fx @('clone', '--quiet', (Join-Path $TestDrive "$(Split-Path -Leaf $script:Fx)-origin.git"), $sub) | Out-Null
                # On a branch HEAD no longer points to: the whole store goes with the worktree.
                Invoke-TestGit $sub @('checkout', '--quiet', '-b', 'worker/half') | Out-Null
                Add-TestCommit $sub 'fix(x): submodule half' | Out-Null
                Invoke-TestGit $sub @('checkout', '--quiet', 'main') | Out-Null
            }
        }
        "$(Invoke-TestGit $script:Left.Path @('status', '--porcelain'))" | Should -BeNullOrEmpty

        $got = Create-Worktree -TaskId $script:Task.id -Task $script:Task
        $script:Removed.Count | Should -Be 0
        Split-Path -Leaf $got | Should -BeLike "wt-7001-$script:Machine-*"
        Split-Path -Leaf $got | Should -Not -Be (Split-Path -Leaf $script:Left.Path)
        $script:Task.prompt | Should -Be 'do it'
        ($script:LogLines -join "`n") | Should -Match '\[WARN\] Worktree CONSERV'
    }

    It 'a count git cannot give is -1, never 0' {
        Get-LocalOnlyCommitCount -RepoPath (Join-Path $TestDrive 'no-such-folder') | Should -Be -1
        Get-LocalOnlyCommitCount -RepoPath $script:Left.Path | Should -Be 0
    }
}

Describe 'a maintenance run does not reset the worktree of an interrupted task (#6069)' {

    BeforeEach {
        $script:Fx = New-TestRepo "maint-$([guid]::NewGuid().ToString('N').Substring(0, 6))"
        $script:Left = New-LeftWorktree $script:Fx 'worker'
        $script:Task = @{ id = 'fallback-maintenance'; subject = 'Build + tests'; prompt = 'build'; source = 'fallback' }
    }

    It '<Case>: kept as it is, a new worktree is made' -TestCases @(
        @{ Case = 'marked unfinished'; Subjects = @('chore(worker): [UNFINISHED] work preserved after the time limit (#5708)'); Stray = $false }
        @{ Case = 'a commit never pushed'; Subjects = @('fix(x): first half, never pushed'); Stray = $false }
        @{ Case = 'a commit never pushed, next to a modified file'; Subjects = @('fix(x): first half, never pushed'); Stray = $true }
        @{ Case = 'a commit never pushed, under an automatic one'; Subjects = @('fix(x): first half, never pushed', 'chore: Auto-commit uncommitted worker changes'); Stray = $false }
    ) {
        foreach ($subject in $Subjects) { $tip = Add-TestCommit $script:Left.Path $subject }
        if ($Stray) { [System.IO.File]::WriteAllText((Join-Path $script:Left.Path 'half.txt'), 'second half') }
        $got = Create-Worktree -TaskId $script:Task.id -Task $script:Task
        $script:Reset.Count | Should -Be 0
        $script:Removed.Count | Should -Be 0
        Split-Path -Leaf $got | Should -BeLike "wt-worker-$script:Machine-*"
        Split-Path -Leaf $got | Should -Not -Be (Split-Path -Leaf $script:Left.Path)
        "$(Invoke-TestGit $script:Left.Path @('rev-parse', 'HEAD'))" | Should -Be $tip
    }

    It 'leftovers of earlier maintenance runs are still reset (#2834): <Case>' -TestCases @(
        @{ Case = 'automatic commits and a stray file'; Stray = $true }
        @{ Case = 'automatic commits only'; Stray = $false }
    ) {
        foreach ($i in 1..2) { Add-TestCommit $script:Left.Path 'chore: Auto-commit uncommitted worker changes' | Out-Null }
        if ($Stray) { [System.IO.File]::WriteAllText((Join-Path $script:Left.Path 'C'), '') }
        $got = Create-Worktree -TaskId $script:Task.id -Task $script:Task
        $script:Reset.Count | Should -Be 1
        Resolve-Full $got | Should -Be (Resolve-Full $script:Left.Path)
    }
}
