<#
.SYNOPSIS
    Behavioural test: every documented -Mode of cleanup-mcp-zombies.ps1 must actually take effect.

.DESCRIPTION
    The script documents three modes (ValidateSet of -Mode): Cluster (default), ParentChain and
    Stdio. The two absorbed implementations live at the bottom of the file, after the Cluster
    flow — and that flow ended with `exit 0` on every path. The `switch ($Mode)` was therefore
    dead code since the #3323 consolidation: `-Mode ParentChain` and `-Mode Stdio` ran a Cluster
    pass instead, printed 0 `[Mode: ...]` line and still exited 0. Two documented kill paths
    that report success without doing anything (#5107).

    The witness is behavioural and machine-state independent: each absorbed mode prints its
    banner BEFORE its WMI query, so "the banner is printed" means "the mode was reached", whatever
    the seat hosts. The exit code is deliberately NOT the witness — the dead modes exited 0 too.

    The script runs in a child process, without -Execute: it is read-only, and its `exit` calls
    must not end the Pester run.

    Mutation check hook: set CMZ_SCRIPT_PATH to a copy of the script to test it in place of the
    repo one (red on the pre-#5107 version, green after).

.NOTES
    Issue #5107. Found by myia-po-2026:roo-extensions. Requires Pester 5+.
#>

Describe 'cleanup-mcp-zombies: every documented mode takes effect (#5107)' {

    BeforeAll {
        $script:scriptPath = if ($env:CMZ_SCRIPT_PATH) {
            $env:CMZ_SCRIPT_PATH
        } else {
            Join-Path $PSScriptRoot '..\..\..\scripts\mcp\cleanup-mcp-zombies.ps1'
        }
        $content = Get-Content $script:scriptPath -Raw

        # The documented modes are READ from the script (a copy pasted here could diverge):
        # a mode added to the ValidateSet without a witness below fails the fixture test.
        $m = [regex]::Match($content, '\[ValidateSet\(([^\)]*)\)\]\s*\[string\]\$Mode')
        if (-not $m.Success) { throw 'ValidateSet of -Mode not found in cleanup-mcp-zombies.ps1' }
        $script:documentedModes = @(
            [regex]::Matches($m.Groups[1].Value, "'([^']+)'") | ForEach-Object { $_.Groups[1].Value }
        )

        # Per mode: a line the mode must print, and a line only ANOTHER mode prints.
        $script:witness = @{
            Cluster     = @{ Must = '=== MCP Host Zombie Cleanup ==='; MustNot = '\[Mode: (ParentChain|Stdio)\]' }
            ParentChain = @{ Must = '\[Mode: ParentChain\]';           MustNot = '=== MCP Host Zombie Cleanup ===' }
            Stdio       = @{ Must = '\[Mode: Stdio\]';                 MustNot = '=== MCP Host Zombie Cleanup ===' }
        }

        # Scriptblock rather than function: Pester 6 runs each test item in a new script scope.
        # No $script: reference inside: everything comes in as a parameter.
        #
        # Engine choice: the production seats are Windows (5.1 via powershell.exe) but the
        # unit-pester job runs on ubuntu-latest under pwsh, where `powershell.exe` does not
        # exist (measured: CommandNotFoundException on run 47541848680, 2 cases red).
        # Skipping on non-Windows would leave the guarded dispatch unexercised, so the helper
        # drives whichever engine is present (precedent: classify-machine-usability.Tests.ps1).
        # CMZ_PS_EXE forces an engine (used to reproduce CI locally).
        $script:PsExe = if (-not [string]::IsNullOrEmpty($env:CMZ_PS_EXE)) {
            $env:CMZ_PS_EXE
        } elseif (Get-Command powershell.exe -ErrorAction SilentlyContinue) {
            'powershell.exe'
        } else {
            'pwsh'
        }
        # -ExecutionPolicy is a Windows-only concern; pwsh on Linux has no such policy layer.
        $script:PsBase = @('-NoProfile')
        if ([System.IO.Path]::GetFileNameWithoutExtension($script:PsExe) -eq 'powershell') {
            $script:PsBase += @('-ExecutionPolicy', 'Bypass')
        }

        $script:InvokeDryRun = {
            param([string]$Exe, [string[]]$Base, [string]$Path, [string]$Mode)
            $out = & $Exe @Base -File $Path -Mode $Mode 2>&1
            ($out | Out-String)
        }
        $script:runs = @{}
    }

    It 'Reads the documented modes from the ValidateSet (fixture sanity)' {
        $script:documentedModes.Count | Should -BeGreaterThan 0
        $script:documentedModes | Should -Contain 'ParentChain'
        $script:documentedModes | Should -Contain 'Stdio'
    }

    It 'Every documented mode has a witness (no mode without a test)' {
        foreach ($mode in $script:documentedModes) {
            $script:witness.ContainsKey($mode) | Should -BeTrue -Because "mode '$mode' is documented in -Mode but has no witness in this test"
        }
    }

    It 'Each documented mode reaches its own implementation and prints its own marker' {
        foreach ($mode in $script:documentedModes) {
            $w = $script:witness[$mode]
            if (-not $script:runs.ContainsKey($mode)) {
                $script:runs[$mode] = & $script:InvokeDryRun -Exe $script:PsExe -Base $script:PsBase -Path $script:scriptPath -Mode $mode
            }
            $out = $script:runs[$mode]
            $out | Should -Match $w.Must -Because "mode '$mode' is documented but has no effect: its marker line is absent from the dry-run output"
            $out | Should -Not -Match $w.MustNot -Because "mode '$mode' must not run another mode's flow"
        }
    }

    It 'Regression (#5107): -Mode ParentChain and -Mode Stdio print their [Mode: ...] banner' {
        foreach ($mode in 'ParentChain', 'Stdio') {
            if (-not $script:runs.ContainsKey($mode)) {
                $script:runs[$mode] = & $script:InvokeDryRun -Exe $script:PsExe -Base $script:PsBase -Path $script:scriptPath -Mode $mode
            }
            $script:runs[$mode] | Should -Match ("\[Mode: {0}\]" -f $mode) -Because "before #5107 these two flags ran a Cluster pass and exited 0 without this line"
        }
    }
}
