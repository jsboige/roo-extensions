<#
.SYNOPSIS
    Resume no longer precedes the issue claim (#4953).

.DESCRIPTION
    The Claude-Worker's resume path (Test-WaitStateReady) tested `resumeWhen`
    but never consulted check_issue_claim.py: a ready wait-state on an issue
    held by ANOTHER lane resumed anyway (measured 2026-11-27 on #4596, two
    iterations, an 11.5 MB journal for a null result). A second defect, same
    switch: the worker prompt advertises `dashboard_message`, but the regex
    only knew `intercom_message`, so such a wait-state fell to `default` and
    slept until the 7-day purge.

    These tests load the REAL Test-WaitStateReady (and the claim verdict helpers)
    through the shared loader of the worker suites
    (Import-WorkerFunctions.ps1, #5519) -- no worker dot-source (which would run
    its top-level code and need gh/Claude), no real gh/Claude CLI -- and stub
    its dependencies. For Test-WaitStateReady the claim guard is stubbed: the
    contract under test is that it CONSULTS the guard and honours its verdict.
    The real exit-code semantics are tested separately (ConvertTo-ClaimGuardBlocked),
    and the REAL invoker (Test-IssueClaimBlocksResume) is exercised first-hand
    with a fake `python` on PATH: a guard that answers exit 0 must clear the
    resume even when it writes to stderr (review ai-01 on #4955).

    `dashboard_message` and the foreign-claim block are RED on main (e2801827)
    and GREEN after the fix; the positive control proves a clear issue still
    resumes.

.NOTES
    Pester 5+, Windows PowerShell 5.1. ASCII-only on purpose (PS 5.1 decodes a
    BOM-less file with the active code page; plain ASCII cannot mis-decode).
#>

# Bound data for `It -ForEach`: MUST be at file scope (Pester reads it during
# DISCOVERY, before BeforeAll runs).
$script:ExitCases = @(
    @{ code = 0; blocked = $false; label = 'exit 0 (clear)' }
    @{ code = 1; blocked = $true;  label = 'exit 1 (foreign claim / closed issue)' }
    @{ code = 2; blocked = $true;  label = 'exit 2 (instrument unreadable)' }
    @{ code = 3; blocked = $true;  label = 'exit 3 (repo ambiguity)' }
)

Describe 'Worker resume honours the issue claim (#4953)' {

    BeforeAll {
        $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
        $script:WorkerScript = Join-Path $projectRoot 'scripts/scheduling/start-claude-worker.ps1'

        $tokens = $null; $errors = $null
        $script:Ast = [System.Management.Automation.Language.Parser]::ParseFile(
            $script:WorkerScript, [ref]$tokens, [ref]$errors)
        $script:ParseErrors = $errors

        # A text read, for the static assertion at the end of this file. Nothing
        # executes what it returns: the functions under test come from the shared
        # loader, further down.
        function Get-FnText([string]$Name) {
            $fn = $script:Ast.FindAll({
                param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
                          $n.Name -eq $Name
            }, $true) | Select-Object -First 1
            if ($fn) { return $fn.Extent.Text }
            return ''
        }

        # Isolated wait-states directory: Test-WaitStateReady reads
        # "$RepoRoot\.claude\scheduler\wait-states\$TaskId.json".
        $script:RepoRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("worker-resume-claim-guard-" + [guid]::NewGuid().ToString('N'))
        $script:WaitStatesDir = Join-Path $script:RepoRoot '.claude\scheduler\wait-states'
        New-Item -ItemType Directory -Path $script:WaitStatesDir -Force | Out-Null

        # Per-test switches read by the stubs below.
        $script:ClaimBlocked   = $false
        $script:GitHubReady    = $false
        $script:DashboardReady = $false

        # ---- Dependencies stubbed in this scope (inherited by the extracted function) ----
        function Write-Log { param([string]$Message, [string]$Level = 'INFO') }
        function Remove-WaitState {
            param([string]$TaskId)
            $f = Join-Path $script:WaitStatesDir "$TaskId.json"
            if (Test-Path $f) { Remove-Item $f -Force }
        }
        function Get-IssueDetail {
            param($Repo, $Number)
            [pscustomobject]@{ Ok = $true; Item = [pscustomobject]@{ state = 'OPEN' } }
        }
        function Test-UserApproval       { param($TaskId, $WaitState) return $false }
        function Test-RooSyncResponse    { param($TaskId, $WaitState) return $false }
        function Test-GitHubDecision     { param($TaskId, $WaitState) return $script:GitHubReady }
        function Test-DashboardMessage    { param($TaskId, $WaitState) return $script:DashboardReady }

        # The function under test, the claim verdict helpers, and the two helpers
        # it reads resumeWhen through (#5422: Get-WaitResumeForms /
        # Resolve-WaitResumeForm) -- with the real claim invoker, see next --,
        # through the shared loader (#5519) and AFTER the stubs: the loader
        # accepts a worker callee that is already defined here, and fails this
        # BeforeAll, naming the pair, for any other. The worker's top-level
        # code never runs.
        $script:WorkerFns = . (Join-Path $PSScriptRoot 'Import-WorkerFunctions.ps1') -Name @('Get-WaitStateIssueNumber', 'ConvertTo-ClaimGuardBlocked', 'Get-WaitResumeForms', 'Resolve-WaitResumeForm', 'Test-WaitStateReady', 'Test-IssueClaimBlocksResume')
        $script:HasWaitStateReady = $script:WorkerFns.ContainsKey('Test-WaitStateReady')

        # The REAL claim invoker, under a distinct name: the stub below shadows
        # it on purpose for Test-WaitStateReady, but the invoker itself has to be
        # exercised first-hand (review ai-01 on #4955). Only the name differs;
        # the body is the worker's, as loaded above.
        Set-Item -Path Function:Invoke-RealClaimInvoker -Value ${function:Test-IssueClaimBlocksResume}
        $script:HasRealInvoker = $script:WorkerFns.ContainsKey('Test-IssueClaimBlocksResume')

        # Stubbed deliberately: the contract is that Resume CONSULTS this guard
        # and honours its verdict. Real exit-code semantics are covered below.
        function Test-IssueClaimBlocksResume { param([string]$TaskId) return $script:ClaimBlocked }

        function New-WaitStateFile {
            param([string]$TaskId, [string]$ResumeWhen)
            $obj = @{
                taskId     = $TaskId
                timestamp  = (Get-Date).ToUniversalTime().ToString('o')
                reason     = 'REASON-SENTINEL'
                waitFor    = 'WAITFOR-SENTINEL'
                resumeWhen = $ResumeWhen
                context    = @{ mode = 'mode-SENTINEL'; model = 'model-SENTINEL'; iteration = 1; outputSnippet = 'SNIP' }
            }
            $file = Join-Path $script:WaitStatesDir "$TaskId.json"
            [System.IO.File]::WriteAllText($file, ($obj | ConvertTo-Json -Depth 6), [System.Text.UTF8Encoding]::new($false))
            return $file
        }
    }

    AfterAll {
        if ($script:RepoRoot -and (Test-Path $script:RepoRoot)) {
            Remove-Item -Path $script:RepoRoot -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    It 'Parses the worker script without syntax errors' {
        $script:ParseErrors.Count | Should -Be 0
    }

    It 'Extracts and defines the real Test-WaitStateReady function' {
        $script:HasWaitStateReady | Should -BeTrue
    }

    Context 'A ready wait-state whose issue is held elsewhere is NOT resumed' {

        It 'Skips the resume and KEEPS the wait-state (red on main, green after)' {
            $script:GitHubReady  = $true
            $script:ClaimBlocked = $true
            $taskId = 'github-4596'
            $file = New-WaitStateFile -TaskId $taskId -ResumeWhen 'github_comment'

            $result = Test-WaitStateReady -TaskId $taskId

            $result | Should -BeNullOrEmpty          # not resumed
            (Test-Path $file) | Should -BeTrue        # wait-state survives the pass
        }

        It 'Positive control: a clear issue resumes as before' {
            $script:GitHubReady  = $true
            $script:ClaimBlocked = $false
            $taskId = 'github-4596'
            $file = New-WaitStateFile -TaskId $taskId -ResumeWhen 'github_comment'

            $result = Test-WaitStateReady -TaskId $taskId

            $result | Should -Not -BeNullOrEmpty
            $result.reason | Should -Be 'REASON-SENTINEL'
            (Test-Path $file) | Should -BeTrue        # readiness does not consume it here
        }
    }

    Context 'dashboard_message reaches the dashboard condition' {

        It 'Is recognised instead of falling to the unknown-condition default (red on main, green after)' {
            $script:DashboardReady = $true
            $script:ClaimBlocked   = $false
            $taskId = 'dashboard-xyz'                 # non-issue task: no claim lookup
            New-WaitStateFile -TaskId $taskId -ResumeWhen 'dashboard_message' | Out-Null

            $result = Test-WaitStateReady -TaskId $taskId

            $result | Should -Not -BeNullOrEmpty
            $result.reason | Should -Be 'REASON-SENTINEL'
        }

        It 'intercom_message still reaches the same condition' {
            $script:DashboardReady = $true
            $script:ClaimBlocked   = $false
            $taskId = 'dashboard-xyz'
            New-WaitStateFile -TaskId $taskId -ResumeWhen 'intercom_message' | Out-Null

            (Test-WaitStateReady -TaskId $taskId) | Should -Not -BeNullOrEmpty
        }
    }

    Context 'Claim verdict is fail-closed (only exit 0 clears)' {

        It 'ConvertTo-ClaimGuardBlocked maps <label> to blocked=<blocked>' -ForEach $script:ExitCases {
            ConvertTo-ClaimGuardBlocked -ExitCode $_.code | Should -Be $_.blocked
        }
    }

    Context 'The REAL invoker, under the worker''s own Stop preference (#4955 review)' {

        BeforeAll {
            # A fake `python` ahead on PATH, answering like check_issue_claim.py
            # does: a verdict line on stderr and an exit code. No real python,
            # no real gh -- and the stderr line is the whole point. A .cmd on
            # Windows (the worker's engine is powershell.exe 5.1), a sh script
            # elsewhere (this suite also runs under pwsh on ubuntu).
            $script:IsWin = ($env:OS -eq 'Windows_NT')
            $script:SavedPath = $env:PATH
            $script:FakeBin = Join-Path $script:RepoRoot 'fake-bin'
            New-Item -ItemType Directory -Path $script:FakeBin -Force | Out-Null
            $script:FakePython = Join-Path $script:FakeBin $(if ($script:IsWin) { 'python.cmd' } else { 'python' })
            $env:PATH = "$($script:FakeBin)$([System.IO.Path]::PathSeparator)$($script:SavedPath)"

            # The guard script the invoker joins to $RepoRoot -- built with the
            # worker's OWN expression, so the placeholder sits exactly where it
            # looks (the fake never reads it).
            $guardScript = Join-Path $script:RepoRoot "scripts\github\check_issue_claim.py"
            $guardDir = Split-Path -Parent $guardScript
            if (-not (Test-Path $guardDir)) { New-Item -ItemType Directory -Path $guardDir -Force | Out-Null }
            [System.IO.File]::WriteAllText($guardScript, "# placeholder`n", [System.Text.UTF8Encoding]::new($false))

            # What the real invoker reads from the worker's script scope.
            $script:ClaimLane = 'myia-po-2024:roo-extensions'

            function Set-FakePythonGuard {
                param([Parameter(Mandatory)][ValidateSet('Clear', 'Blocked')][string]$Verdict)
                $line = if ($Verdict -eq 'Clear') { 'CLEAR -- no active claim on this issue' } else { 'BLOCKED -- another lane holds an active claim' }
                $code = if ($Verdict -eq 'Clear') { 0 } else { 1 }
                $text = if ($script:IsWin) { "@echo off`r`necho $line 1>&2`r`nexit /b $code`r`n" }
                        else                   { "#!/bin/sh`necho '$line' >&2`nexit $code`n" }
                [System.IO.File]::WriteAllText($script:FakePython, $text, [System.Text.UTF8Encoding]::new($false))
                if (-not $script:IsWin) { & chmod +x $script:FakePython }
            }

            # The fake must EXIST before the resolution test below: Get-Command
            # only finds what is on disk.
            Set-FakePythonGuard -Verdict Clear
        }

        AfterAll {
            $env:PATH = $script:SavedPath
        }

        It 'Extracts and defines the real invoker' {
            $script:HasRealInvoker | Should -BeTrue
        }

        It 'Resolves the fake python ahead of any real one (the tests below would be vacuous otherwise)' {
            $python = Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
            $python.Source | Should -Be $script:FakePython
        }

        It 'A guard that exits 0 and writes to stderr does NOT block (red without the Continue guard)' {
            Set-FakePythonGuard -Verdict Clear
            $ErrorActionPreference = 'Stop'   # the worker's script-level preference (L69)

            # Red on 0d5f9c14 under Windows PowerShell 5.1: there, the stderr line
            # of the native call is a TERMINATING NativeCommandError -> the catch
            # -> blocked ($true).
            (Invoke-RealClaimInvoker -TaskId 'github-4953') | Should -Be $false
        }

        It 'Fail-closed control: a non-zero exit still blocks, stderr or not' {
            Set-FakePythonGuard -Verdict Blocked
            $ErrorActionPreference = 'Stop'

            (Invoke-RealClaimInvoker -TaskId 'github-4953') | Should -Be $true
        }

        It 'A non-issue wait-state never shells out (no issue number)' {
            Set-FakePythonGuard -Verdict Blocked

            (Invoke-RealClaimInvoker -TaskId 'dashboard-xyz') | Should -Be $false
        }
    }

    Context 'Issue number extraction from wait-state task ids' {

        It 'reads github-N and issue-N, ignores non-issue ids' {
            (Get-WaitStateIssueNumber -TaskId 'github-4596') | Should -Be 4596
            (Get-WaitStateIssueNumber -TaskId 'issue-12')    | Should -Be 12
            (Get-WaitStateIssueNumber -TaskId 'dashboard-x') | Should -BeNullOrEmpty
            (Get-WaitStateIssueNumber -TaskId 'fallback-maintenance') | Should -BeNullOrEmpty
        }
    }

    Context 'Structural guard' {

        It 'Test-WaitStateReady consults the claim guard (red on main, green after)' {
            (Get-FnText 'Test-WaitStateReady') | Should -Match 'Test-IssueClaimBlocksResume'
        }
    }
}
