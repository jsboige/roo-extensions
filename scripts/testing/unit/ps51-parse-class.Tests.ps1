<#
.SYNOPSIS
    Drift-guard for the PS 5.1 parse/encoding class found 2026-09-20 on
    myia-po-2027 (lot 2 follow-up): two independent ways a script that is
    green under pwsh 7 dies under Windows PowerShell 5.1.

    (a) ENCODING: a .ps1 saved UTF-8 WITHOUT BOM is decoded cp1252 by 5.1.
        Any em-dash (E2 80 94) then reads as "a euro-sign + RIGHT DOUBLE
        QUOTATION MARK" -- and 0x94 IS a quote delimiter to PowerShell.
        Inside a double-quoted string it silently CLOSES the string and the
        remainder of the line re-parses as commands: deploy-preop-guard.ps1
        threw CommandNotFoundException 'fail-closed' on EVERY 5.1 call
        (the executor preflight pre-op guard was dead fleet-wide).
    (b) GRAMMAR: pwsh 7 accepts a pipeline whose first segment sits on the
        NEXT line after `|` (leading-pipe continuation); 5.1 rejects it with
        "empty pipeline element". create-worktree.ps1 never parsed under 5.1.

    These assertions are deliberately engine-independent (bytes + regex),
    because the drift-guard itself runs under pwsh/Pester 6 -- the engine
    where both defects are invisible.
#>

Describe 'PS 5.1 parse/encoding class (2026-09-20)' {
    BeforeAll {
        $root = Join-Path $PSScriptRoot '..\..\..'
        $script:guardPath = Join-Path $root 'scripts\mcp\deploy-preop-guard.ps1'
        $script:worktreesRoot = Join-Path $root 'scripts\worktrees'

        # #4139: sync-zoo-provider-profiles.ps1 carried 7 em-dashes with NO BOM. On a seat whose
        # ACP is not UTF-8 that is fatal (po-2027: "terminateur manquant" l.143) while a 65001 seat
        # reads it happily -- reproduced 2026-10-09 by parsing the cp1252-decoded bytes, which
        # yields the reporter's exact error and line. Remedy per this suite's own precedent: BOM.
        $script:zooProfiles = Join-Path $root 'roo-config\scripts\sync-zoo-provider-profiles.ps1'
        # #5736: the inventory collector is run by powershell.exe. Without a BOM, the o-e
        # ligature in one Write-Host closed its string and hundreds of lines of code were read
        # as text, with no parse error: whole inventory sections were silently not published.
        $script:inventoryPath = Join-Path $root 'scripts\inventory\Get-MachineInventory.ps1'
        $script:bomTargets = @($script:guardPath, $script:zooProfiles, $script:inventoryPath)
        # NB (#4139 review): CI parses under pwsh 7 (ubuntu), where '??', ternaries and
        # leading pipes all parse fine — so the parse half below only catches constructs
        # invalid in BOTH engines. The BOM half above is the effective guard for the
        # cp1252 em-dash class this suite was created for.
        $script:parseTargets = @(
            $script:guardPath,
            (Join-Path $script:worktreesRoot 'create-worktree.ps1'),
            $script:zooProfiles
        )
        # create-worktree.ps1 joined the targets after #3745 (leading-pipe
        # repair, 1-char backtick) merged — it now parses under 5.1.
        $script:pipeTargets = @(
            $script:guardPath,
            (Join-Path $script:worktreesRoot 'create-worktree.ps1'),
            (Join-Path $script:worktreesRoot 'cleanup-worktree.ps1'),
            (Join-Path $script:worktreesRoot 'check-worktrees.ps1'),
            (Join-Path $script:worktreesRoot 'submit-pr.ps1')
        )
    }

    It 'every non-ASCII .ps1 target carries a UTF-8 BOM (5.1 decodes no-BOM files as cp1252)' {
        foreach ($p in $script:bomTargets) {
            $bytes = [System.IO.File]::ReadAllBytes($p)
            $bytes.Length | Should -BeGreaterThan 3
            '{0:X2} {1:X2} {2:X2}' -f $bytes[0], $bytes[1], $bytes[2] |
                Should -Be 'EF BB BF' -Because "$p must decode as UTF-8 on a cp1252 seat"
        }
    }

    It 'no script starts a pipeline with a leading pipe (5.1 rejects, pwsh 7 accepts)' {
        foreach ($p in $script:pipeTargets) {
            $lines = Get-Content $p
            for ($i = 0; $i -lt $lines.Count; $i++) {
                if ($lines[$i] -match '^\s*\|\s') {
                    # Legal in 5.1 too when the previous line ends with a
                    # backtick (escape continuation joins the two lines into
                    # one logical line -- the #3745 repair form). A leading
                    # `|` WITHOUT that continuation is the pwsh-7-only form.
                    # The RAW line is tested: a backtick followed by spaces
                    # is NOT a continuation in PowerShell (po-2024 review
                    # nuance on #3750), so TrimEnd() would wrongly exempt it.
                    $prevRaw = if ($i -gt 0) { $lines[$i - 1] } else { '' }
                    if ($prevRaw -notmatch '`$') {
                        "${p}:$($i + 1) leads with a pipe not preceded by a backtick continuation" |
                            Should -BeNullOrEmpty -Because "previous line: $($prevRaw.TrimEnd())"
                    }
                }
            }
        }
    }

    # #5736: without parentheses, the commas turn Join-Path's ChildPath into an array and
    # the whole Python section of the inventory fails.
    It 'the inventory venv candidate list evaluates to three paths' {
        $ast = [System.Management.Automation.Language.Parser]::ParseFile($script:inventoryPath, [ref]$null, [ref]$null)
        $assign = $ast.Find({ param($n)
                $n -is [System.Management.Automation.Language.AssignmentStatementAst] -and
                $n.Left.Extent.Text -eq '$venvPaths' }, $true)
        $assign | Should -Not -BeNullOrEmpty

        $RooExtensionsPath = $TestDrive
        $hadProfile = $env:USERPROFILE
        $env:USERPROFILE = "$TestDrive"
        try {
            $paths = @(& ([scriptblock]::Create($assign.Right.Extent.Text)))
        } finally {
            $env:USERPROFILE = $hadProfile
        }
        $paths.Count | Should -Be 3
    }

    It 'the repaired file parses cleanly under the running engine' {
        foreach ($p in $script:parseTargets) {
            $errors = $null
            [System.Management.Automation.Language.Parser]::ParseFile($p, [ref]$null, [ref]$errors) | Out-Null
            @($errors).Count | Should -Be 0
        }
    }
}
