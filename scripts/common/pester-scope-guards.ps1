<#
.SYNOPSIS
    Guard against the Pester inline-call scope contamination (#5723).
.DESCRIPTION
    Pester's Invoke-InNewScriptScope (Pester.psm1, Pester 6.x) dot-sources a
    wrapper declared as `param ($private:p, $private:d)` and bound to the CALLER's
    session state. Every inline `Invoke-Pester` therefore writes two variables
    into the scope of its call site:

        $p -> <Pester module dir>/Pester.ScriptScope.ps1
        $d -> the data hashtable @{ ScriptBlock = ... }

    A launcher that keeps a short variable ($p = output path) and calls
    Invoke-Pester inline silently redirects its own output. Measured 23/12/2026 on
    myia-po-2026 (#5723): `Out-File -FilePath $p` overwrote an installed Pester
    module file (restored by hand). Reproduced on myia-ai-01 the same day on
    both hosts (pwsh 7.6.11 / Pester 6.1.0 and powershell.exe 5.1 / Pester 6.2.0).

    Pester 6.3.0 FIXES the leak (measured 24/12/2026 on myia-ai-01: 6.1.0 and
    6.2.0 leak, 6.3.0 leaves $p and $d untouched, on both hosts). The guard
    stays unconditional on purpose: the fleet seats still carry 6.1.0 and 6.2.0
    installed, and the rule that survives every version is the child process.

    The guard is AST-based, not text-based: a `$p` written inside a here-string
    fixture or inside a comment is not a variable, and a `$p` read in another
    scope is not contaminated. A text grep is wrong on both counts.

    Rule per scope (a function, or the script itself): an inline Invoke-Pester
    call followed by a READ of `$p` / `$d` with no assignment to that variable in
    between is a finding. An assignment between the call and the read restores
    the value and neutralises the contamination.

    Usage:

      . "$PSScriptRoot\..\common\pester-scope-guards.ps1"
      $findings = Get-PesterInlineScopeFinding -Path $RepoRoot
      if ($findings) { <refuse> }

    Directory walk: git internals, build outputs, scratch, sibling worktrees,
    reparse points (junctions) and submodule working trees are never entered.
    Only the files that spell `Invoke-Pester` are parsed (cheap pre-filter); a
    command name built dynamically escapes the guard.
    Failure semantics: a file whose AST cannot be parsed is skipped (fail-open,
    like Guard #2351) and reported only with -IncludeUnparsable.
.NOTES
    Issue #5723 - constat filed by myia-po-2026, guard delivered by
    myia-ai-01:roo-extensions.
    Related: #2772 / #2351 (path guards, same "dynamic list, fail-open" idiom),
    #2123 (never walk through a junction).
#>

$script:PesterScopeGuardVariables = @('p', 'd')
$script:PesterScopeGuardExcludedDirectoryNames = @('.git', 'node_modules', 'outputs', 'test-outputs', '.tmp', '__pycache__', '.venv')

function Get-PesterAstScope {
    <#
    .SYNOPSIS
        Scope descriptor of an AST node: the nearest enclosing function, else the
        script itself. Scriptblock literals do NOT open a scope here - a
        scriptblock reads its enclosing scope dynamically, so attributing its
        variables to the enclosing scope stays conservative (may over-flag,
        never under-flags).
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][System.Management.Automation.Language.Ast]$Ast
    )

    $node = $Ast
    while ($node.Parent) {
        $node = $node.Parent
        if ($node -is [System.Management.Automation.Language.FunctionDefinitionAst]) {
            return [pscustomobject]@{
                Key  = "function:$($node.Name)"
                Kind = 'function'
                Name = $node.Name
            }
        }
    }

    return [pscustomobject]@{
        Key  = 'script'
        Kind = 'script'
        Name = '<script>'
    }
}

function Test-PesterVariableWrite {
    <#
    .SYNOPSIS
        True when the variable expression is an assignment target rather than a
        read. An assignment between an Invoke-Pester call and the read of the
        same variable neutralises the contamination.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][System.Management.Automation.Language.VariableExpressionAst]$Variable
    )

    $parent = $Variable.Parent
    if ($parent -is [System.Management.Automation.Language.AssignmentStatementAst]) { return $true }
    if ($parent -is [System.Management.Automation.Language.IndexExpressionAst] -and
        $parent.Parent -is [System.Management.Automation.Language.AssignmentStatementAst]) { return $true }
    if ($parent -is [System.Management.Automation.Language.ForEachStatementAst]) { return $true }
    if ($parent -is [System.Management.Automation.Language.ParameterAst]) { return $true }
    if ($parent -is [System.Management.Automation.Language.CatchClauseAst]) { return $true }
    return $false
}

function Get-PesterGuardCandidateFile {
    <#
    .SYNOPSIS
        Enumerates the .ps1 files under a root without entering the excluded
        directories, the sibling worktrees, reparse points or the submodule
        working trees listed in the root's .gitmodules. Emits objects carrying
        the file and its path relative to the root.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Root
    )

    $rootItem = Get-Item -LiteralPath $Root -Force
    if (-not $rootItem.PSIsContainer) {
        $rel = Split-Path -Leaf $rootItem.FullName
        if ($rootItem.Extension -ieq '.ps1') {
            [pscustomobject]@{ FullName = $rootItem.FullName; Relative = $rel }
        }
        return
    }

    $submoduleRoots = @()
    $gitmodules = Join-Path $rootItem.FullName '.gitmodules'
    if (Test-Path -LiteralPath $gitmodules) {
        foreach ($line in (Get-Content -LiteralPath $gitmodules -ErrorAction SilentlyContinue)) {
            if ($line -match '^\s*path\s*=\s*(.+?)\s*$') {
                # Normalized to forward slashes on both hosts: a POSIX runner must
                # match a submodule path like mcps/external/win-cli/server.
                $submoduleRoots += ((Join-Path $rootItem.FullName $Matches[1]) -replace '\\', '/')
            }
        }
    }

    $excluded = $script:PesterScopeGuardExcludedDirectoryNames
    $stack = New-Object System.Collections.Generic.Stack[string]
    $stack.Push($rootItem.FullName)
    while ($stack.Count -gt 0) {
        $directory = $stack.Pop()
        foreach ($item in (Get-ChildItem -LiteralPath $directory -Force -ErrorAction SilentlyContinue)) {
            if ($item.PSIsContainer) {
                if ($excluded -contains $item.Name) { continue }
                if ($item.Name -eq 'worktrees' -and (Split-Path -Leaf $directory) -eq '.claude') { continue }
                if ($submoduleRoots -contains ($item.FullName -replace '\\', '/')) { continue }
                if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) { continue }
                $stack.Push($item.FullName)
                continue
            }
            if ($item.Extension -ine '.ps1') { continue }
            [pscustomobject]@{
                FullName = $item.FullName
                Relative = $item.FullName.Substring($rootItem.FullName.Length).TrimStart('\', '/') -replace '\\', '/'
            }
        }
    }
}

function Get-PesterInlineScopeFinding {
    <#
    .SYNOPSIS
        Finds the PowerShell scripts where an inline Invoke-Pester call
        contaminates the short variables $p / $d of the calling scope.
    .PARAMETER Path
        Files or directories to scan. A directory is walked recursively.
    .PARAMETER IncludeUnparsable
        Also report the files whose AST could not be parsed (skipped files).
    .OUTPUTS
        One object per finding: File, Line, Column, Variable, VariableLine,
        Scope, Snippet, plus Unparsable = $true for skipped files.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string[]]$Path,
        [switch]$IncludeUnparsable
    )

    $candidates = @()
    foreach ($entry in $Path) {
        if (-not (Test-Path -LiteralPath $entry)) { continue }
        $candidates += @(Get-PesterGuardCandidateFile -Root $entry)
    }

    $findings = @()
    $guardVariables = $script:PesterScopeGuardVariables
    foreach ($candidate in ($candidates | Sort-Object FullName -Unique)) {
        # Cheap pre-filter: only the files that spell the command are parsed.
        # A name built dynamically (& ('Invoke-' + 'Pester')) escapes the guard.
        $raw = [System.IO.File]::ReadAllText($candidate.FullName)
        if ($raw -notmatch 'Invoke-Pester') { continue }

        $tokens = $null
        $parseErrors = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseInput($raw, $candidate.FullName, [ref]$tokens, [ref]$parseErrors)
        if ($parseErrors -and $parseErrors.Count -gt 0) {
            if ($IncludeUnparsable) {
                $findings += [pscustomobject]@{
                    File         = $candidate.Relative
                    Line         = $parseErrors[0].Extent.StartLineNumber
                    Column       = $parseErrors[0].Extent.StartColumnNumber
                    Variable     = $null
                    VariableLine = $null
                    Scope        = $null
                    Snippet      = 'AST parse failed - file skipped'
                    Unparsable   = $true
                }
            }
            continue
        }

        $calls = $ast.FindAll({
                param($node)
                $node -is [System.Management.Automation.Language.CommandAst] -and $node.GetCommandName() -eq 'Invoke-Pester'
            }, $true)
        if (-not $calls -or $calls.Count -eq 0) { continue }

        $variables = $ast.FindAll({
                param($node)
                $node -is [System.Management.Automation.Language.VariableExpressionAst] -and
                $guardVariables -contains $node.VariablePath.UserPath.ToLowerInvariant()
            }, $true)
        if (-not $variables -or $variables.Count -eq 0) { continue }

        foreach ($call in $calls) {
            $callScope = Get-PesterAstScope -Ast $call
            $reported = @{}

            foreach ($variable in $variables) {
                if (Test-PesterVariableWrite -Variable $variable) { continue }
                if ((Get-PesterAstScope -Ast $variable).Key -ne $callScope.Key) { continue }
                # The call's own arguments are evaluated before Invoke-Pester runs.
                if ($variable.Extent.StartOffset -ge $call.Extent.StartOffset -and
                    $variable.Extent.EndOffset -le $call.Extent.EndOffset) { continue }
                if ($variable.Extent.StartOffset -le $call.Extent.StartOffset) { continue }

                $name = $variable.VariablePath.UserPath
                if ($reported.ContainsKey($name)) { continue }

                $neutralised = $false
                foreach ($candidate2 in $variables) {
                    if ($candidate2.VariablePath.UserPath -ne $name) { continue }
                    if (-not (Test-PesterVariableWrite -Variable $candidate2)) { continue }
                    if ((Get-PesterAstScope -Ast $candidate2).Key -ne $callScope.Key) { continue }
                    if ($candidate2.Extent.StartOffset -le $call.Extent.StartOffset) { continue }
                    if ($candidate2.Extent.StartOffset -ge $variable.Extent.StartOffset) { continue }
                    $neutralised = $true
                    break
                }
                if ($neutralised) { continue }

                $reported[$name] = $true
                $findings += [pscustomobject]@{
                    File         = $candidate.Relative
                    Line         = $call.Extent.StartLineNumber
                    Column       = $call.Extent.StartColumnNumber
                    Variable     = $name
                    VariableLine = $variable.Extent.StartLineNumber
                    Scope        = $callScope.Name
                    Snippet      = $variable.Extent.Text
                    Unparsable   = $false
                }
            }
        }
    }

    return $findings
}
