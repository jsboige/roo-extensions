<#
.SYNOPSIS
    Behavioural test: a wrapper that still owns a live server is never a kill candidate.

.DESCRIPTION
    v5 (#3713) wrappers outlive their server: a hot-swap respawns the vintage host from the SAME
    wrapper, so the wrapper's StartTime dates the session, not the live stdio pipe. Cluster mode
    used to key only on server StartTime, which made every long-lived wrapper "older than the
    newest cluster" — on po-2026 (2026-12-03) the 14 candidates were exactly the 14 live wrappers,
    each the parent of a live server and the child of a live claude.exe. An -Execute there would
    have cut the MCP transport of all 14 sessions on the seat.

    The helper under test is EXTRACTED from the script (a copy pasted here could diverge), then
    exercised against synthetic process objects shaped like the ones the script builds:
    ProcessId / ParentProcessId / Pattern.

.NOTES
    Found by lane myia-po-2026:roo-extensions, 2026-12-03. Requires Pester 5+.
#>

Describe 'cleanup-mcp-zombies: live wrapper protection (v5 hot-swap)' {

    BeforeAll {
        $scriptPath = Join-Path $PSScriptRoot '..\..\..\scripts\mcp\cleanup-mcp-zombies.ps1'
        $content = Get-Content $scriptPath -Raw
        $m = [regex]::Match($content, '(?s)function Remove-ProtectedWrapperZombies \{.*?\n\}\r?\n')
        if (-not $m.Success) { throw 'Remove-ProtectedWrapperZombies not found in cleanup-mcp-zombies.ps1' }
        $script:fnText = $m.Value
        Invoke-Expression $script:fnText

        # Scriptblock rather than function: Pester 6 runs each test item in a new script scope.
        $script:NewProc = {
            param([int]$Id, [int]$Parent, [string]$Pattern)
            [pscustomobject]@{ ProcessId = $Id; ParentProcessId = $Parent; Pattern = $Pattern }
        }
    }

    It 'Extracts the helper from the script under test (fixture sanity)' {
        $script:fnText | Should -Match 'function Remove-ProtectedWrapperZombies'
        (Get-Command Remove-ProtectedWrapperZombies -ErrorAction SilentlyContinue) | Should -Not -BeNullOrEmpty
    }

    It 'Drops a wrapper whose server child is alive (the po-2026 shape)' {
        $procs = @(
            & $script:NewProc -Id 500 -Parent 100 -Pattern 'mcp-wrapper.cjs'
            & $script:NewProc -Id 501 -Parent 500 -Pattern 'build/index.js'
        )
        # Measured reality on po-2026 03/12: the 14 candidates were the wrappers ONLY (the servers
        # sat in the newest cluster and were preserved); each wrapper's server was alive.
        $zombies = @($procs | Where-Object { $_.Pattern -eq 'mcp-wrapper.cjs' })
        $kept = @(Remove-ProtectedWrapperZombies -AllProcs $procs -Zombies $zombies)
        $kept.Count | Should -Be 0
    }

    It 'Keeps a genuine orphan wrapper (no server child at all)' {
        $procs = @(& $script:NewProc -Id 500 -Parent 100 -Pattern 'mcp-wrapper.cjs')
        $kept = @(Remove-ProtectedWrapperZombies -AllProcs $procs -Zombies $procs)
        $kept.Count | Should -Be 1
        $kept[0].ProcessId | Should -Be 500
    }

    It 'Keeps wrapper AND server when the server is itself a candidate (both die together)' {
        $procs = @(
            & $script:NewProc -Id 500 -Parent 100 -Pattern 'mcp-wrapper.cjs'
            & $script:NewProc -Id 501 -Parent 500 -Pattern 'build/index.js'
            & $script:NewProc -Id 600 -Parent 200 -Pattern 'mcp-wrapper.cjs'
            & $script:NewProc -Id 601 -Parent 600 -Pattern 'build/index.js'
        )
        # Wrapper 500's server is a candidate too; wrapper 600's server is alive.
        $zombies = @($procs | Where-Object { $_.ProcessId -in 500, 501 })
        $kept = @(Remove-ProtectedWrapperZombies -AllProcs $procs -Zombies $zombies)
        $kept.Count | Should -Be 2
        ($kept.ProcessId | Sort-Object) | Should -Be @(500, 501)
    }

    It 'Never filters a server candidate (only wrappers are protected)' {
        $procs = @(
            & $script:NewProc -Id 500 -Parent 100 -Pattern 'mcp-wrapper.cjs'
            & $script:NewProc -Id 501 -Parent 500 -Pattern 'build/index.js'
        )
        $zombies = @($procs | Where-Object { $_.ProcessId -eq 501 })
        $kept = @(Remove-ProtectedWrapperZombies -AllProcs $procs -Zombies $zombies)
        $kept.Count | Should -Be 1
        $kept[0].Pattern | Should -Be 'build/index.js'
    }

    It 'Regression: 14 wrappers each owning a live server leave 0 candidates' {
        $procs = @()
        for ($i = 0; $i -lt 14; $i++) {
            $wid = 500 + (2 * $i)
            $procs += & $script:NewProc -Id $wid -Parent (100 + $i) -Pattern 'mcp-wrapper.cjs'
            $procs += & $script:NewProc -Id ($wid + 1) -Parent $wid -Pattern 'build/index.js'
        }
        $kept = @(Remove-ProtectedWrapperZombies -AllProcs $procs -Zombies @($procs | Where-Object { $_.Pattern -eq 'mcp-wrapper.cjs' }))
        $kept.Count | Should -Be 0
    }

    It 'Handles an empty candidate list without binding errors (mandatory + empty)' {
        $procs = @(& $script:NewProc -Id 500 -Parent 100 -Pattern 'mcp-wrapper.cjs')
        $kept = @(Remove-ProtectedWrapperZombies -AllProcs $procs -Zombies @())
        $kept.Count | Should -Be 0
    }
}
