<#
.SYNOPSIS
    Behavioural test: the parent-chain walk of cleanup-mcp-zombies.ps1 must see a live ancestor.

.DESCRIPTION
    Both absorbed modes (-Mode ParentChain, -Mode Stdio) decide "zombie" by walking the parent
    chain. Their per-mode maps were keyed with CIM's UInt32 ProcessId and read with an Int32:
    [int]29920 -eq [uint32]29920 is true, but Int32.Equals(UInt32) is false, so the lookup
    missed at the first hop and EVERY process looked orphaned. The modes were unreachable
    until #5107, so nothing ever exercised that walk; the day the dispatch was fixed, the dry
    run reported 41 orphans on myia-po-2028, among them the wrappers of live sessions.

    The helper under test is EXTRACTED from the script (a copy pasted here could diverge), then
    exercised against a synthetic process table whose ProcessId values are [uint32] — the type
    CIM hands the script — with the shape measured on po-2028.

    Mutation check hook: set CMZ_SCRIPT_PATH to a copy of the script to test it in place of the
    repo one (red on a copy whose keys lose the [int] cast, green on the repo one).

.NOTES
    Issue #5107. Requires Pester 5+.
#>

Describe 'cleanup-mcp-zombies: parent-chain walk sees a live ancestor (#5107)' {

    BeforeAll {
        $script:scriptPath = if ($env:CMZ_SCRIPT_PATH) {
            $env:CMZ_SCRIPT_PATH
        } else {
            Join-Path $PSScriptRoot '..\..\..\scripts\mcp\cleanup-mcp-zombies.ps1'
        }
        $content = Get-Content $script:scriptPath -Raw
        $m = [regex]::Match($content, '(?s)function Test-ProcessHasAncestor \{.*?\n\}\r?\n')
        if (-not $m.Success) { throw 'Test-ProcessHasAncestor not found in cleanup-mcp-zombies.ps1' }
        Invoke-Expression $m.Value

        # Scriptblock rather than function: Pester 6 runs each test item in a new script scope.
        # [uint32] on purpose: Win32_Process.ProcessId is a UInt32.
        $script:NewProc = {
            param([uint32]$Id, [uint32]$Parent, [string]$Name)
            [pscustomobject]@{ ProcessId = $Id; ParentProcessId = $Parent; Name = $Name }
        }

        # The shape measured on po-2028 for all 16 live wrappers:
        #   wrapper > claude.exe > Code.exe > Code.exe > explorer.exe
        $script:Chain = @(
            & $script:NewProc -Id 41752 -Parent 29920 -Name 'node.exe'
            & $script:NewProc -Id 29920 -Parent 13776 -Name 'claude.exe'
            & $script:NewProc -Id 13776 -Parent 3788 -Name 'Code.exe'
            & $script:NewProc -Id 3788 -Parent 11832 -Name 'Code.exe'
            & $script:NewProc -Id 11832 -Parent 0 -Name 'explorer.exe'
        )
        $script:IsClaudeHost = { param($proc) $proc.Name -eq 'claude.exe' }
        $script:IsCodeEditor = { param($proc) $proc.Name -eq 'Code.exe' }
    }

    It 'Extracts the helper from the script under test (fixture sanity)' {
        (Get-Command Test-ProcessHasAncestor -ErrorAction SilentlyContinue) | Should -Not -BeNullOrEmpty
    }

    It 'Finds a live claude.exe ancestor through a uint32-keyed table (the #5107 regression)' {
        Test-ProcessHasAncestor -AllProcs $script:Chain -ProcessId 41752 -IsAncestor $script:IsClaudeHost |
            Should -BeTrue
    }

    It 'Finds the editor ancestor two hops further up' {
        Test-ProcessHasAncestor -AllProcs $script:Chain -ProcessId 41752 -IsAncestor $script:IsCodeEditor |
            Should -BeTrue
    }

    It 'Returns false when no ancestor matches (a genuine orphan)' {
        $procs = @(
            & $script:NewProc -Id 500 -Parent 600 -Name 'node.exe'
            & $script:NewProc -Id 600 -Parent 0 -Name 'cmd.exe'
        )
        Test-ProcessHasAncestor -AllProcs $procs -ProcessId 500 -IsAncestor $script:IsClaudeHost |
            Should -BeFalse
    }

    It 'Stops at a dead parent instead of throwing (parent PID absent from the table)' {
        $procs = @(& $script:NewProc -Id 500 -Parent 99999 -Name 'node.exe')
        $result = Test-ProcessHasAncestor -AllProcs $procs -ProcessId 500 -IsAncestor $script:IsClaudeHost
        $result | Should -BeFalse
    }

    It 'Terminates on a parent cycle' {
        $procs = @(
            & $script:NewProc -Id 10 -Parent 11 -Name 'node.exe'
            & $script:NewProc -Id 11 -Parent 10 -Name 'node.exe'
        )
        Test-ProcessHasAncestor -AllProcs $procs -ProcessId 10 -IsAncestor $script:IsClaudeHost |
            Should -BeFalse
    }

    It 'Applies the predicate to the starting process itself' {
        Test-ProcessHasAncestor -AllProcs $script:Chain -ProcessId 29920 -IsAncestor $script:IsClaudeHost |
            Should -BeTrue
    }

    It 'Regression: 9 wrappers each under a live claude.exe are not orphans' {
        # The po-2028 list of 2026-12-05: 9 wrappers older than the threshold, each under its
        # own live claude.exe — reported as orphans when the map keys did not match.
        $procs = @()
        $starts = @()
        for ($i = 0; $i -lt 9; $i++) {
            $wrapper = [uint32](41752 + (2 * $i))
            $claude = [uint32](41752 + (2 * $i) + 1)
            $procs += & $script:NewProc -Id $wrapper -Parent $claude -Name 'node.exe'
            $procs += & $script:NewProc -Id $claude -Parent 3788 -Name 'claude.exe'
            $starts += [int]$wrapper
        }
        $procs += & $script:NewProc -Id 3788 -Parent 0 -Name 'Code.exe'
        foreach ($start in $starts) {
            Test-ProcessHasAncestor -AllProcs $procs -ProcessId $start -IsAncestor $script:IsClaudeHost |
                Should -BeTrue -Because "wrapper $start has a live claude.exe parent and must not be a kill candidate"
        }
    }

    It 'Handles an empty table without binding errors (mandatory + empty)' {
        Test-ProcessHasAncestor -AllProcs @() -ProcessId 500 -IsAncestor $script:IsClaudeHost |
            Should -BeFalse
    }
}
