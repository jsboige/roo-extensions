# Import-WorkerFunctions.ps1 -- shared loader for the worker test suites (#5519)
#
# WHY (measured 19/12, ai-01, issue #5519): the worker suites load the functions
# of scripts/scheduling/start-claude-worker.ps1 NAME BY NAME (body extracted from
# the script text, then Invoke-Expression). When a loaded function gains a new
# callee (#5495: Reset-PhantomSubmodulePointers -> Get-SubmoduleLocalWork), the
# suite that did not load the callee breaks SILENTLY: the CommandNotFoundException
# is swallowed by the caller's try/catch, the function returns an empty result,
# and the test fails far from the cause -- or passes. Two PRs were green on their
# own head and red once merged with main (rx#5478 24/2, rx#5465 51/5): neither
# GitHub (clean textual merge) nor the branch-head CI sees it.
#
# This loader fails AT LOAD TIME (in the BeforeAll that dot-sources it), naming
# the caller and the missing callee:
#
#   $fns = . (Join-Path $PSScriptRoot 'Import-WorkerFunctions.ps1') `
#       -Name @('Reset-PhantomSubmodulePointers', 'Get-SubmoduleLocalWork')
#
# Rules of the callee check:
#   - only callees DEFINED in the worker script count: cmdlets, external commands
#     (git, gh) and functions of the scripts/common modules are out of scope;
#   - a callee listed in -Name is covered;
#   - a callee already defined in the session is covered: that is how a suite
#     STUBS a callee (a capture Write-Log) -- define the stub BEFORE the
#     dot-source;
#   - the check is CASE-INSENSITIVE (PowerShell resolves commands that way);
#   - it reads the CommandAst of each loaded body (GetCommandName()): dynamic
#     invocations such as `& $var` are not seen -- no false positive, no
#     guarantee on them either.
#
# DESIGN CONSTRAINTS (both measured on powershell.exe 5.1 and pwsh 7, both
# engines agree):
#   - this MUST stay a parameterized SCRIPT, never a function. A
#     function-wrapped Invoke-Expression defines the worker functions in the
#     function scope, which pops on return -- the suite would see nothing.
#     Dot-sourced (inside the suite BeforeAll), the definitions land in the
#     container scope, where the It blocks find them.
#   - NEVER write `foreach ($name in $Name)` here (or any loop variable that
#     case-insensitively equals a param): the loop variable and the collection
#     are then the SAME variable, and the loop body receives the whole array
#     (measured: type=String[], ContainsKey(array)=$false) -- the very failure
#     this loader exists to prevent, reproduced inside it. Loop variables below
#     are named $wanted/$fn/$cmd on purpose.
#   - the loader computes in a CHILD scope (`& { ... }`): a dot-sourced script has
#     no scope of its own, so a variable assigned at its top level lands in the
#     suite's BeforeAll. The working variables used to land there (review of
#     #5519, 19/12): a suite that parses a file into $ast/$tokens before the
#     dot-source then read the worker's AST in silence. What is still written at
#     the top level carries the reserved prefix __iwf and is removed before the
#     script ends.
#   - the dot-source leaves TWO things in the suite scope, by construction: the
#     function definitions and this script's two parameters ($WorkerScriptPath,
#     $Name) -- PowerShell binds the parameters of a dot-sourced script in the
#     caller's scope. A suite that uses either name for something else renames
#     its own variable.
#   - WHERE to dot-source it: wherever the definitions must live. Measured on
#     powershell.exe 5.1 and pwsh 7, Windows seat (follow-up of #5519): a file,
#     Describe or Context BeforeAll, a scriptblock, a function, an It block. The
#     definitions land in the scope of the dot-source and die with it.
#   - STUBS come BEFORE the dot-source (the callee check reads what is defined at
#     that moment), and a callee a suite shadows on purpose still goes in -Name:
#     load the real one, then define the stub AFTER the dot-source. The same body
#     under another name: Set-Item Function:<alias> ${function:<name>}.
#
# Portability: powershell.exe 5.1 (fleet seats) and pwsh 7 (CI ubuntu and
# windows runners) -- Parser::ParseFile only, no Windows dependency.
#
# Output: a hashtable name -> FunctionDefinitionAst of the loaded functions,
# for the static assertions of the suites ($fns['Get-Sha8'].Extent.Text).
# ALWAYS assign the result: unassigned output would leak into the BeforeAll
# pipeline.

param(
    # The worker script to load from. Default: the worker of this repository,
    # resolved relative to THIS file (scripts/testing/unit/../../scheduling/).
    [Parameter(Mandatory = $false)]
    [string]$WorkerScriptPath = (Join-Path $PSScriptRoot '..\..\scheduling\start-claude-worker.ps1'),

    # The worker functions to define in the current scope.
    [Parameter(Mandatory = $true)]
    [string[]]$Name
)

# The whole computation, in a child scope: nothing it uses reaches the suite.
# Only the result is written at the top level, under the reserved prefix.
$__iwfPlan = & {
    if (-not (Test-Path -LiteralPath $WorkerScriptPath)) {
        throw "Import-WorkerFunctions (#5519): worker script not found: $WorkerScriptPath"
    }

    $tokens = $null
    $parseErrors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile(
        $WorkerScriptPath, [ref]$tokens, [ref]$parseErrors)
    if ($parseErrors -and @($parseErrors).Count -gt 0) {
        throw "Import-WorkerFunctions (#5519): the worker script has $(@($parseErrors).Count) parse error(s): $($parseErrors[0].Message)"
    }

    # PowerShell hashtables are case-insensitive by default, like command resolution.
    $workerFns = @{}
    foreach ($fn in @($ast.FindAll({
        param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst]
    }, $true))) {
        if (-not $workerFns.ContainsKey($fn.Name)) { $workerFns[$fn.Name] = $fn }
    }

    foreach ($wanted in $Name) {
        if (-not $workerFns.ContainsKey($wanted)) {
            throw "Import-WorkerFunctions (#5519): '$wanted' is not defined in $WorkerScriptPath -- check the -Name list."
        }
    }

    # 1) The requested functions: each body once, in the order of -Name.
    $loadedAst = @{}
    $bodies = New-Object System.Collections.Generic.List[string]
    foreach ($wanted in $Name) {
        if ($loadedAst.ContainsKey($wanted)) { continue }
        $loadedAst[$wanted] = $workerFns[$wanted]
        $bodies.Add($workerFns[$wanted].Extent.Text)
    }

    # 2) The #5519 check: every CommandAst of each loaded body whose name is a worker
    #    function must be loaded, or already defined in the session (suite stub).
    #    It runs BEFORE the definitions: a failed load defines nothing.
    $missing = New-Object System.Collections.Generic.List[string]
    foreach ($wanted in $Name) {
        $commandAsts = $workerFns[$wanted].FindAll({
            param($node)
            $node -is [System.Management.Automation.Language.CommandAst]
        }, $true)
        foreach ($cmd in $commandAsts) {
            $callee = $cmd.GetCommandName()
            if ([string]::IsNullOrEmpty($callee)) { continue }
            if (-not $workerFns.ContainsKey($callee)) { continue }  # cmdlet / external / common module
            if ($loadedAst.ContainsKey($callee)) { continue }
            if (Get-Command -Name $callee -ErrorAction SilentlyContinue) { continue }  # suite stub
            $missing.Add("$wanted -> $callee")
        }
    }

    if ($missing.Count -gt 0) {
        $list = (($missing | Sort-Object -Unique) -join "`n  ")
        # Pester 6.1.0 renders a container-level throw as the generic Pester#2669
        # "break/continue escaped" message (measured: ANY BeforeAll throw, direct or
        # dot-sourced, renders the same): the named pairs stay in the ErrorRecord
        # (the loader suite pins them), and this Write-Warning is the one channel
        # that ALSO reaches the console at default output.
        Write-Warning "Import-WorkerFunctions (#5519): loaded function(s) call worker function(s) that are neither loaded nor defined:`n  $list"
        throw @"
Import-WorkerFunctions (#5519): a loaded worker function calls a worker function that is neither loaded nor defined:
  $list
Add each missing callee to -Name, or define its stub BEFORE the dot-source. Without this, the CommandNotFoundException is swallowed by the caller's try/catch and the suite breaks silently (measured: rx#5478 24/2, rx#5465 51/5 once merged into main).
"@
    }

    # 3) The loaded functions as AST nodes, for the static assertions of the suites.
    return [pscustomobject]@{ Bodies = $bodies; Ast = $loadedAst }
}

# The definitions. Invoke-Expression at THIS script's top level runs in the
# caller's scope (the dot-sourcing suite's BeforeAll): the definitions survive
# this script. Created inside the child scope above, they would be lost with it.
foreach ($__iwfBody in $__iwfPlan.Bodies) {
    Invoke-Expression $__iwfBody
}

# The AST map is the output of the script. Then the top level is cleaned: the
# suite scope keeps the definitions and the two parameters, nothing else.
$__iwfPlan.Ast
Remove-Variable -Name __iwfPlan, __iwfBody -ErrorAction SilentlyContinue
