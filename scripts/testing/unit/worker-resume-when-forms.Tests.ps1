<#
.SYNOPSIS
    A resumeWhen the worker cannot read never sleeps until the 7-day cleanup (#5422).

.DESCRIPTION
    Save-WaitState wrote resumeWhen as given, while Test-WaitStateReady read
    only a fixed set of shapes. Any other value fell to the switch default --
    one WARN per run, never ready -- until the stale cleanup. Measured on
    github-5266 (ai-01, saved 2026-12-09T23:30Z): a prose resumeWhen. The
    parser default (no RESUME_WHEN line in the status block) and the
    advertised shape written with a space ("timeout_hours: 5") fell there too.

    Since #5422 the shapes live in ONE list (Get-WaitResumeForms) read by ONE
    resolver (Resolve-WaitResumeForm), and both functions go through it: an
    unreadable value is saved as a bounded timeout, its original text kept in
    reason.

    The REAL functions are loaded from the worker through the shared loader of
    the worker suites (Import-WorkerFunctions.ps1, #5519) -- no worker
    dot-source (top-level code, gh, Claude), no real gh/Claude CLI -- and their
    dependencies are stubbed in an isolated temp RepoRoot. Same harness as
    worker-resume-claim-guard.Tests.ps1. Red on main (the list and its reader
    do not exist there), green after the fix.

.NOTES
    Pester 5+, Windows PowerShell 5.1 and pwsh (CI job unit-pester). ASCII-only
    on purpose: PS 5.1 decodes a BOM-less file with the active code page.
#>

Describe 'Worker wait-state: resumeWhen forms are one list, read at both ends (#5422)' {

    BeforeAll {
        $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
        $script:WorkerScript = Join-Path $projectRoot 'scripts/scheduling/start-claude-worker.ps1'

        $tokens = $null; $errors = $null
        $script:Ast = [System.Management.Automation.Language.Parser]::ParseFile(
            $script:WorkerScript, [ref]$tokens, [ref]$errors)
        $script:ParseErrors = $errors

        # A text read, for the two static assertions below. Nothing executes what
        # it returns: the functions under test come from the shared loader,
        # after the stubs.
        function Get-FnText([string]$Name) {
            $fn = $script:Ast.FindAll({
                param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
                          $n.Name -eq $Name
            }, $true) | Select-Object -First 1
            if ($fn) { return $fn.Extent.Text }
            return ''
        }

        # Isolated wait-states directory: both functions join
        # "$RepoRoot\.claude\scheduler\wait-states" (same expressions as the worker).
        $script:RepoRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("worker-resume-when-" + [guid]::NewGuid().ToString('N'))
        $script:WaitStatesDir = Join-Path $script:RepoRoot '.claude\scheduler\wait-states'

        # ---- Dependencies stubbed in this scope (inherited by the extracted functions) ----
        $script:LogLines = New-Object System.Collections.Generic.List[string]
        $script:Consulted = New-Object System.Collections.Generic.List[string]
        $script:EventReady = $false
        function Write-Log { param([string]$Message, [string]$Level = 'INFO') $script:LogLines.Add("[$Level] $Message") }
        function Remove-WaitState {
            param([string]$TaskId)
            $f = Join-Path $script:WaitStatesDir "$TaskId.json"
            if (Test-Path $f) { Remove-Item $f -Force }
        }
        function Get-IssueDetail {
            param($Repo, $Number)
            [pscustomobject]@{ Ok = $true; Item = [pscustomobject]@{ state = 'OPEN' } }
        }
        # The four event predicates share one switch, and each records that it
        # was the one consulted: the proof that a form reached ITS OWN condition.
        function Test-UserApproval       { param($TaskId, $WaitState) $script:Consulted.Add('user_approval'); return $script:EventReady }
        function Test-RooSyncResponse    { param($TaskId, $WaitState) $script:Consulted.Add('roosync_response'); return $script:EventReady }
        function Test-GitHubDecision     { param($TaskId, $WaitState) $script:Consulted.Add('github'); return $script:EventReady }
        function Test-DashboardMessage   { param($TaskId, $WaitState) $script:Consulted.Add('dashboard'); return $script:EventReady }
        function Test-IssueClaimBlocksResume { param([string]$TaskId) return $false }

        # The functions under test and their two helpers, through the shared
        # loader (#5519) -- AFTER the stubs: the loader accepts a worker callee
        # that is already defined here, and fails this BeforeAll, naming the
        # pair, for any other. The worker's top-level code never runs.
        $script:Functions = @('Get-WaitResumeForms', 'Resolve-WaitResumeForm', 'Save-WaitState', 'Test-WaitStateReady')
        $null = . (Join-Path $PSScriptRoot 'Import-WorkerFunctions.ps1') -Name $script:Functions

        # The prose an agent actually wrote in RESUME_WHEN (github-5266, 09/12).
        $script:Prose = 'ms#2139 MERGED, then bump the parent pointer, then re-measure the probe'

        function New-WaitStateInput {
            param([string]$ResumeWhen, [string]$Reason = 'RAISON-SENTINEL')
            @{
                reason     = $Reason
                waitFor    = 'WAITFOR-SENTINEL'
                resumeWhen = $ResumeWhen
                mode       = 'mode-SENTINEL'
                model      = 'model-SENTINEL'
                iteration  = 1
                context    = 'SNIPPET-SENTINEL'
            }
        }
        function Read-WaitStateFile([string]$TaskId) {
            $file = Join-Path $script:WaitStatesDir "$TaskId.json"
            Get-Content -LiteralPath $file -Raw -ErrorAction Stop | ConvertFrom-Json
        }
        function Set-WaitStateAge {
            # Ages the timestamp Save-WaitState wrote -- same format, nothing
            # else touched: the state is still the one the worker saved.
            param([string]$TaskId, [double]$Hours)
            $state = Read-WaitStateFile $TaskId
            $state.timestamp = (Get-Date).ToUniversalTime().AddHours(-$Hours).ToString('o')
            $file = Join-Path $script:WaitStatesDir "$TaskId.json"
            [System.IO.File]::WriteAllText($file, ($state | ConvertTo-Json -Depth 10), [System.Text.UTF8Encoding]::new($false))
        }
    }

    BeforeEach {
        $script:LogLines.Clear()
        $script:Consulted.Clear()
        $script:EventReady = $false
        if (Test-Path $script:WaitStatesDir) {
            Get-ChildItem -Path $script:WaitStatesDir -Filter '*.json' -File | Remove-Item -Force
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

    It 'Defines the single list, its reader, and the two functions that go through them' {
        $missing = @($script:Functions | Where-Object { -not (Get-FnText $_) })
        $missing.Count | Should -Be 0 -Because 'Get-WaitResumeForms and Resolve-WaitResumeForm carry the forms since #5422'
    }

    Context 'One list, read at both ends' {

        It 'Test-WaitStateReady dispatches on the resolved form and keeps no regex of its own' {
            $code = Get-FnText 'Test-WaitStateReady'
            $code | Should -Match 'Resolve-WaitResumeForm\s+-ResumeWhen'
            $code | Should -Not -Match 'switch\s+-Regex'
        }

        It 'Save-WaitState asks the same reader before writing' {
            $code = Get-FnText 'Save-WaitState'
            $code | Should -Match 'Resolve-WaitResumeForm\s+-ResumeWhen'
        }

        It 'Every form of the list reaches its own condition in Test-WaitStateReady' {
            $script:EventReady = $true
            $predicate = @{ github = 'github'; dashboard = 'dashboard'; user_approval = 'user_approval'; roosync_response = 'roosync_response' }
            foreach ($form in @(Get-WaitResumeForms)) {
                # 'timeout_hours:N' is the advertised shape: N=0 is due at once.
                # Case-sensitive: -replace would also turn the final 'n' of
                # 'github_decision' into a digit.
                $value = $form.Token -creplace 'N$', '0'
                Save-WaitState -TaskId 'github-7003' -WaitState (New-WaitStateInput -ResumeWhen $value)
                $script:LogLines.Clear()
                $script:Consulted.Clear()

                (Resolve-WaitResumeForm -ResumeWhen $value).Kind | Should -Be $form.Kind -Because "'$($form.Token)' must resolve to its own kind"
                (Test-WaitStateReady -TaskId 'github-7003') | Should -Not -BeNullOrEmpty -Because "'$($form.Token)' must be read as ready"

                if ($predicate.ContainsKey($form.Kind)) {
                    ($script:Consulted -join ',') | Should -Be $predicate[$form.Kind] -Because "'$($form.Token)' must be decided by its own predicate"
                }
                else {
                    $script:Consulted.Count | Should -Be 0 -Because "'$($form.Token)' is decided by time alone"
                    ($script:LogLines -join "`n") | Should -Match 'timeout'
                }
            }
        }
    }

    Context 'A free-text resumeWhen no longer sleeps until the 7-day cleanup' {

        It 'Is saved as a bounded timeout, which Test-WaitStateReady no longer logs as unknown' {
            Save-WaitState -TaskId 'github-5266' -WaitState (New-WaitStateInput -ResumeWhen $script:Prose)

            $saved = Read-WaitStateFile 'github-5266'
            $saved.resumeWhen | Should -Be 'timeout_hours:6'
            (Resolve-WaitResumeForm -ResumeWhen $saved.resumeWhen) | Should -Not -BeNullOrEmpty

            $script:LogLines.Clear()
            (Test-WaitStateReady -TaskId 'github-5266') | Should -BeNullOrEmpty     # just saved: the 6 hours are not elapsed
            ($script:LogLines -join "`n") | Should -Not -Match 'inconnue'
        }

        It 'Keeps the original text in reason, next to the reason the agent gave' {
            Save-WaitState -TaskId 'github-5266' -WaitState (New-WaitStateInput -ResumeWhen $script:Prose -Reason 'RAISON-SENTINEL')

            $saved = Read-WaitStateFile 'github-5266'
            $saved.reason | Should -Match 'RAISON-SENTINEL'
            $saved.reason | Should -Match ([regex]::Escape($script:Prose))
        }

        It 'Wakes after 6 hours on the timeout alone, not after 7 days on the cleanup' {
            Save-WaitState -TaskId 'github-5266' -WaitState (New-WaitStateInput -ResumeWhen $script:Prose)
            Set-WaitStateAge -TaskId 'github-5266' -Hours 7

            # No event at all: only the elapsed time decides.
            $result = Test-WaitStateReady -TaskId 'github-5266'
            $result | Should -Not -BeNullOrEmpty
            $result.resumeWhen | Should -Be 'timeout_hours:6'
            $script:Consulted.Count | Should -Be 0
        }

        It 'Says so in the log, naming the accepted forms' {
            Save-WaitState -TaskId 'github-5266' -WaitState (New-WaitStateInput -ResumeWhen $script:Prose)

            $notice = @($script:LogLines | Where-Object { $_ -match 'illisible' })
            $notice.Count | Should -Be 1
            $notice[0] | Should -Match '^\[(WARN|ERROR)\]'
            $notice[0] | Should -Match ([regex]::Escape($script:Prose))
            foreach ($token in @(Get-WaitResumeForms | ForEach-Object { $_.Token })) {
                $notice[0] | Should -Match ([regex]::Escape($token)) -Because "the log must name '$token' as an accepted form"
            }
        }

        It 'A missing RESUME_WHEN line (the parser default) gets the same bounded timeout' {
            # What the worker writes when the status block carries no RESUME_WHEN.
            $parserDefault = 'Non sp' + [char]0x00E9 + 'cifi' + [char]0x00E9
            (Resolve-WaitResumeForm -ResumeWhen $parserDefault) | Should -BeNullOrEmpty

            Save-WaitState -TaskId 'github-7001' -WaitState (New-WaitStateInput -ResumeWhen $parserDefault)
            (Read-WaitStateFile 'github-7001').resumeWhen | Should -Be 'timeout_hours:6'
        }
    }

    Context 'A readable resumeWhen is saved exactly as the agent wrote it' {

        It 'Saves the form <token> untouched, without the unreadable-form notice' -ForEach @(
            @{ token = 'github_comment' }
            @{ token = 'github_status' }
            @{ token = 'github_decision' }
            @{ token = 'dashboard_message' }
            @{ token = 'intercom_message' }
            @{ token = 'user_approval' }
            @{ token = 'roosync_response' }
            @{ token = 'timeout_hours:12' }
            @{ token = 'timeout_hours: 12' }
            @{ token = 'timeout_hours 12' }
        ) {
            Save-WaitState -TaskId 'github-7002' -WaitState (New-WaitStateInput -ResumeWhen $_.token)

            $saved = Read-WaitStateFile 'github-7002'
            $saved.resumeWhen | Should -Be $_.token
            $saved.reason | Should -Be 'RAISON-SENTINEL'
            ($script:LogLines -join "`n") | Should -Not -Match 'illisible'
        }
    }

    Context 'Resolve-WaitResumeForm, the single reader' {

        It 'Reads a form whatever its case, or the whitespace between its words' {
            (Resolve-WaitResumeForm -ResumeWhen 'GitHub Comment').Kind | Should -Be 'github'
            (Resolve-WaitResumeForm -ResumeWhen 'user approval').Kind | Should -Be 'user_approval'
            (Resolve-WaitResumeForm -ResumeWhen 'DASHBOARD_MESSAGE').Kind | Should -Be 'dashboard'
            # Unanchored on purpose, as before #5422: a sentence that NAMES a form
            # is read as that form.
            (Resolve-WaitResumeForm -ResumeWhen 'wait for a github_comment on this issue').Kind | Should -Be 'github'
        }

        It 'Reads the advertised timeout shape whatever the whitespace, and keeps the duration' {
            (Resolve-WaitResumeForm -ResumeWhen 'timeout_hours:12').Hours | Should -Be 12
            (Resolve-WaitResumeForm -ResumeWhen 'timeout_hours: 12').Hours | Should -Be 12
            (Resolve-WaitResumeForm -ResumeWhen 'timeout_hours 12').Hours | Should -Be 12
        }

        It 'Returns nothing for prose, an empty value, or no value at all' {
            (Resolve-WaitResumeForm -ResumeWhen $script:Prose) | Should -BeNullOrEmpty
            (Resolve-WaitResumeForm -ResumeWhen '') | Should -BeNullOrEmpty
            (Resolve-WaitResumeForm) | Should -BeNullOrEmpty
        }

        It 'Returns nothing, and raises nothing, for a duration the worker cannot hold' {
            # [int] would overflow inside the reader, and both callers keep their
            # wait-state in a try/catch: the exception would swallow it.
            $huge = 'timeout_hours:99999999999999999999'
            { Resolve-WaitResumeForm -ResumeWhen $huge } | Should -Not -Throw
            (Resolve-WaitResumeForm -ResumeWhen $huge) | Should -BeNullOrEmpty

            Save-WaitState -TaskId 'github-7005' -WaitState (New-WaitStateInput -ResumeWhen $huge)
            (Read-WaitStateFile 'github-7005').resumeWhen | Should -Be 'timeout_hours:6'
        }
    }

    Context 'A wait-state written before #5422 is not resumed on its own' {

        It 'Prose already on disk keeps the pre-fix behaviour: logged unknown, not ready, file kept' {
            # Written the way the worker wrote it before #5422 -- by hand here.
            # Six days old: younger than the 7-day cleanup.
            New-Item -ItemType Directory -Path $script:WaitStatesDir -Force | Out-Null
            $file = Join-Path $script:WaitStatesDir 'github-7004.json'
            $legacy = @{
                taskId = 'github-7004'; timestamp = (Get-Date).ToUniversalTime().AddDays(-6).ToString('o')
                reason = 'R'; waitFor = 'W'; resumeWhen = $script:Prose
                context = @{ mode = 'm'; model = 'm'; iteration = 1; outputSnippet = 's' }
            }
            [System.IO.File]::WriteAllText($file, ($legacy | ConvertTo-Json -Depth 6), [System.Text.UTF8Encoding]::new($false))

            $script:EventReady = $true     # even with every predicate firing
            (Test-WaitStateReady -TaskId 'github-7004') | Should -BeNullOrEmpty
            ($script:LogLines -join "`n") | Should -Match 'inconnue'
            (Test-Path $file) | Should -BeTrue
        }
    }
}
