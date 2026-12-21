# worker-fn-loader.Tests.ps1 -- the shared loader of the worker suites (#5519)
#
# What this file proves:
#   - the loader defines the requested functions in the suite scope and returns
#     the AST map (dot-source design -- see the loader header for the measured
#     reason why it is a script, not a function);
#   - it fails AT LOAD TIME naming the caller and the missing callee: the exact
#     regression of #5495 (Reset-PhantomSubmodulePointers -> Get-SubmoduleLocalWork,
#     the case that broke rx#5478 and rx#5465 after their merge) is pinned
#     against the REAL worker;
#   - a stub defined before the dot-source covers a callee (the capture-Write-Log
#     pattern of the suites);
#   - non-worker commands (cmdlets, externals) never flag;
#   - the loaded-set check is case-insensitive;
#   - the loader writes nothing of its own in the scope of the suite: after a
#     load, only the definitions and its two parameters are new there, and an
#     $ast/$tokens the suite parsed before the dot-source is left as it was
#     (review of #5519);
#   - every worker-* suite that executes functions loaded by name goes through
#     the loader -- the dot-source itself, and no `Invoke-Expression` left
#     (closure criterion of #5519).
#
# Platform-neutral: the loader only parses, and the fixture body calls nothing
# but cmdlets and git --version. Runs in the unit-pester ubuntu job and on the
# seats (powershell.exe 5.1 / pwsh 7, both engines).
#
# Usage:
#   pwsh -NoProfile -Command "Invoke-Pester -Path ./scripts/testing/unit/worker-fn-loader.Tests.ps1 -Output Detailed"

BeforeAll {
    $script:LoaderPath = Join-Path $PSScriptRoot 'Import-WorkerFunctions.ps1'
    $script:RealWorker = Join-Path $PSScriptRoot '..\..\scheduling\start-claude-worker.ps1'

    # Fixture worker: unique function names (no collision with the real worker
    # functions or with the session), one caller->callee pair whose callee is
    # NEVER loaded by any test below, one stub pair, one plain function calling
    # only cmdlets/externals, and one case-variant call.
    $script:Fixture = Join-Path $TestDrive 'fixture-worker.ps1'
    @'
function Fn-Outer {
    return (Fn-Inner)
}
function Fn-Inner {
    return 'inner-ok'
}
function Fn-StubCaller {
    return (Fn-StubTarget)
}
function Fn-StubTarget {
    return 'real-stub-target'
}
function Fn-CaseCaller {
    return (fn-stubtarget)
}
function Fn-Plain {
    Get-Item -LiteralPath . | Out-Null
    git --version | Out-Null
    return 'plain'
}
'@ | Set-Content -LiteralPath $script:Fixture -Encoding Ascii
}

Describe 'Import-WorkerFunctions (#5519)' {

    It 'fails at load time naming the caller and the missing callee' {
        # The mutant of the issue: one callee missing from the load list. The
        # suite must fail HERE, not later on a swallowed CommandNotFoundException.
        $err = $null
        try { $null = . $script:LoaderPath -WorkerScriptPath $script:Fixture -Name @('Fn-Outer') }
        catch { $err = $_ }
        $err | Should -Not -BeNullOrEmpty
        "$err" | Should -Match 'Fn-Outer -> Fn-Inner'
    }

    It 'flags the callee case-insensitively (PowerShell resolves commands that way)' {
        $err = $null
        try { $null = . $script:LoaderPath -WorkerScriptPath $script:Fixture -Name @('Fn-CaseCaller') }
        catch { $err = $_ }
        $err | Should -Not -BeNullOrEmpty
        "$err" | Should -Match 'Fn-CaseCaller -> fn-stubtarget'
    }

    It 'fails clearly on a name that is not a worker function' {
        $err = $null
        try { $null = . $script:LoaderPath -WorkerScriptPath $script:Fixture -Name @('Fn-DoesNotExist') }
        catch { $err = $_ }
        $err | Should -Not -BeNullOrEmpty
        "$err" | Should -Match "Fn-DoesNotExist.*not defined"
    }

    It 'pins the #5495 regression against the REAL worker: missing Get-SubmoduleLocalWork is named' {
        # Reset-PhantomSubmodulePointers alone, without its #5495 callee: the
        # load must fail naming the pair that broke rx#5478 (24/2) and rx#5465
        # (51/5) once merged into main.
        $err = $null
        try { $null = . $script:LoaderPath -WorkerScriptPath $script:RealWorker -Name @('Reset-PhantomSubmodulePointers') }
        catch { $err = $_ }
        $err | Should -Not -BeNullOrEmpty
        "$err" | Should -Match 'Reset-PhantomSubmodulePointers -> Get-SubmoduleLocalWork'
    }

    It 'loads the requested functions into the suite scope and returns the AST map' {
        # Fn-Plain calls only cmdlets and git: no worker callee, no flag.
        $fns = . $script:LoaderPath -WorkerScriptPath $script:Fixture -Name @('Fn-Plain')
        Get-Command Fn-Plain -ErrorAction SilentlyContinue | Should -Not -BeNullOrEmpty
        $fns['Fn-Plain'] | Should -Not -BeNullOrEmpty
        $fns['Fn-Plain'] -is [System.Management.Automation.Language.FunctionDefinitionAst] | Should -Be $true
        (Fn-Plain) | Should -Be 'plain'
    }

    It 'covers a callee that the suite stubs BEFORE the dot-source' {
        # The capture-Write-Log pattern: the stub wins, the loader accepts it.
        function Fn-StubTarget { 'STUBBED' }
        $null = . $script:LoaderPath -WorkerScriptPath $script:Fixture -Name @('Fn-StubCaller')
        (Fn-StubCaller) | Should -Be 'STUBBED'
    }

    It 'leaves the variables of the suite scope alone (review of #5519)' {
        # Dot-sourced, the loader used to assign its working variables
        # ($tokens, $parseErrors, $ast, $workerFns...) in the scope of the suite.
        # After a load, that scope holds exactly what the dot-source leaves by
        # construction: the definitions and the two parameters of the script.
        # ($scopeNames exists before the first listing, so the listing made
        # after the load sees it in both.)
        $scopeNames = @()
        $scopeNames = @(Get-Variable | Select-Object -ExpandProperty Name)
        $null = . $script:LoaderPath -WorkerScriptPath $script:Fixture -Name @('Fn-Plain')
        $added = @((Get-Variable | Select-Object -ExpandProperty Name) |
            Where-Object { $scopeNames -notcontains $_ } | Sort-Object -Unique)
        $added | Should -Be @('Name', 'WorkerScriptPath')
    }

    It 'does not rewrite the $ast and $tokens a suite parsed before the dot-source (review of #5519)' {
        # worker-artifact-reconciliation.Tests.ps1 parses the worker into its
        # own $ast/$tokens before the dot-source: same file, same value today --
        # a suite parsing ANOTHER file would have read the worker's AST instead.
        $tokens = $null
        $parseErrors = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseInput(
            'function Suite-Owned { 1 }', [ref]$tokens, [ref]$parseErrors)
        $fns = . $script:LoaderPath -WorkerScriptPath $script:Fixture -Name @('Fn-Plain')
        $names = @($ast.FindAll({
            param($node)
            $node -is [System.Management.Automation.Language.FunctionDefinitionAst]
        }, $true) | ForEach-Object { $_.Name })
        $names | Should -Be 'Suite-Owned'
        @($fns.Keys) | Should -Be 'Fn-Plain'
    }
}

Describe 'Import-WorkerFunctions adoption (#5519 closure criterion)' {

    It 'every worker-* suite that executes functions loaded by name goes through the loader' {
        # The suites that Invoke-Expression worker function bodies (found by
        # grep on main at the time of #5519). A revert to bare name-list loading
        # reopens the silent break this file pins.
        $suites = @(
            'worker-artifact-reconciliation.Tests.ps1'
            'worker-gh-rest.Tests.ps1'
            'worker-ghost-hash-digest-exclusion.Tests.ps1'
            'worker-rescue-delivered-content.Tests.ps1'
            'worker-submodule-preservation.Tests.ps1'
            'worker-unreconciled-verdict.Tests.ps1'
        )
        foreach ($suite in $suites) {
            $path = Join-Path $PSScriptRoot $suite
            $raw = Get-Content -LiteralPath $path -Raw
            # The dot-source itself: a bare mention of the loader -- in a
            # comment -- satisfies nothing (review of #5519).
            $raw | Should -Match '\.\s+\(Join-Path\s+\$PSScriptRoot\s+''Import-WorkerFunctions\.ps1''\)' -Because "$suite executes worker functions loaded by name (#5519)"
            # And no body is loaded by name any more. Comment lines are left
            # out of the reading (one suite names the former way in a comment).
            $code = (($raw -split "`r?`n") | Where-Object { $_ -notmatch '^\s*#' }) -join "`n"
            $code | Should -Not -Match 'Invoke-Expression' -Because "$suite must load worker bodies through the loader only (#5519)"
        }
    }
}
