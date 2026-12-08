<#
.SYNOPSIS
    Behavioural test: repair-wake-listener.ps1 must agree with diagnose-wake-listener.ps1 on ZOMBIE,
    and must be able to repair it (end → stop the orphaned inner listener → run).

.DESCRIPTION
    #5192, measured on po-2026 2026-12-07 13:30Z. Same inputs, two instruments that disagreed:

        task Claude-DashboardListener   State=Running, LastTaskResult=0x800710E0,
                                        fires every 15 min
        local heartbeat                 2026-12-06T20:12:27Z (age 62 309 s)
        diagnose-wake-listener.ps1 -Json  -> verdict ZOMBIE
        repair-wake-listener.ps1          -> verdict ALIVE, actionsTaken=[]

    Cause: `$listenerAlive = $hbFresh -or $taskState -eq "Running"` treated State=Running as proof
    of life, which is exactly the zombie signature (MultipleInstancesPolicy=IgnoreNew, so every
    fired instance returns 0x800710E0 and nothing restarts). The repair branch was unreachable for
    that class.

    Complement measured the same day, 16:30Z: `schtasks /end` alone is NOT a fix either — it left
    the child `pwsh` alive (pid 18876) and every later `schtasks /run` died on the single-instance
    guard (#3277). Hence the three-step order and the orphan-selection helper tested here.

    Helpers are EXTRACTED from the script under test (a copy pasted here could diverge), then
    exercised against synthetic objects shaped like the ones the script builds.

.NOTES
    Found by lane myia-po-2026:roo-extensions. Requires Pester 5+.
#>

Describe 'repair-wake-listener: zombie liveness and repair (#5192)' {

    BeforeAll {
        $scriptPath = Join-Path $PSScriptRoot '..\..\..\scripts\dashboard-scheduler\repair-wake-listener.ps1'
        $content = Get-Content $scriptPath -Raw
        foreach ($fn in 'Get-ListenerLivenessVerdict', 'Get-AncestorIds', 'Select-OrphanListenerProcesses') {
            $m = [regex]::Match($content, "(?s)function $fn \{.*?\n\}")
            if (-not $m.Success) { throw "$fn not found in repair-wake-listener.ps1" }
            Invoke-Expression $m.Value
        }

        # Scriptblock rather than function: Pester 6 runs each test item in a new script scope.
        $script:NewProc = {
            param([int]$Id, [int]$Parent, [string]$CommandLine)
            [pscustomobject]@{ ProcessId = $Id; ParentProcessId = $Parent; CommandLine = $CommandLine }
        }
    }

    Context 'verdict taxonomy' {

        It 'Calls the po-2026 07/12 shape ZOMBIE, not ALIVE (the defect)' {
            # State=Running + 62 309 s stale heartbeat: diagnose said ZOMBIE, repair said ALIVE.
            Get-ListenerLivenessVerdict -TaskState 'Running' -HeartbeatAgeSeconds 62309 |
                Should -Be 'ZOMBIE'
        }

        It 'Calls a running task with a fresh heartbeat ALIVE' {
            Get-ListenerLivenessVerdict -TaskState 'Running' -HeartbeatAgeSeconds 120 |
                Should -Be 'ALIVE'
        }

        It 'Calls a running task with NO heartbeat file ZOMBIE' {
            Get-ListenerLivenessVerdict -TaskState 'Running' -HeartbeatAgeSeconds $null |
                Should -Be 'ZOMBIE'
        }

        It 'Calls a stopped task with a stale heartbeat DEAD' {
            Get-ListenerLivenessVerdict -TaskState 'Ready' -HeartbeatAgeSeconds 8000 |
                Should -Be 'DEAD'
        }

        It 'Calls a stopped task with no heartbeat DEAD' {
            Get-ListenerLivenessVerdict -TaskState 'Disabled' -HeartbeatAgeSeconds $null |
                Should -Be 'DEAD'
        }

        It 'Calls a missing task NOT_INSTALLED' {
            Get-ListenerLivenessVerdict -TaskState 'NOT_INSTALLED' -HeartbeatAgeSeconds $null |
                Should -Be 'NOT_INSTALLED'
        }

        It 'Honours a custom -StaleSeconds threshold' {
            Get-ListenerLivenessVerdict -TaskState 'Running' -HeartbeatAgeSeconds 90 -StaleSeconds 60 |
                Should -Be 'ZOMBIE'
            Get-ListenerLivenessVerdict -TaskState 'Running' -HeartbeatAgeSeconds 30 -StaleSeconds 60 |
                Should -Be 'ALIVE'
        }

        It 'Never reports ALIVE without a heartbeat file, whatever the state' {
            Get-ListenerLivenessVerdict -TaskState 'Running' -HeartbeatAgeSeconds $null |
                Should -Not -Be 'ALIVE'
            Get-ListenerLivenessVerdict -TaskState 'Ready' -HeartbeatAgeSeconds $null |
                Should -Not -Be 'ALIVE'
        }
    }

    Context 'ancestor exclusion' {

        It 'Walks the parent chain of the current process' {
            $procs = @(
                & $script:NewProc -Id 100 -Parent 0 -CommandLine 'explorer.exe'
                & $script:NewProc -Id 200 -Parent 100 -CommandLine 'pwsh.exe'
                & $script:NewProc -Id 300 -Parent 200 -CommandLine 'pwsh.exe -File repair-wake-listener.ps1'
            )
            $ids = @(Get-AncestorIds -AllProcesses $procs -StartId 300)
            ($ids | Sort-Object) | Should -Be @(100, 200, 300)
        }

        It 'Stops at a parent that is absent from the snapshot (no infinite loop)' {
            $procs = @(& $script:NewProc -Id 300 -Parent 999 -CommandLine 'pwsh.exe')
            @(Get-AncestorIds -AllProcesses $procs -StartId 300) | Should -Be @(300)
        }
    }

    Context 'orphan inner-listener selection' {

        It 'Selects the child pwsh whose wrapper parent is gone (po-2026 16:30Z shape)' {
            $procs = @(
                & $script:NewProc -Id 18876 -Parent 11156 -CommandLine 'pwsh.exe -File C:\repo\scripts\dashboard-scheduler\dashboard-listener-wrapper.ps1'
            )
            $sel = @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath 'C:\repo\scripts\dashboard-scheduler\dashboard-listener-wrapper.ps1' -ExcludeIds @())
            $sel.Count | Should -Be 1
            $sel[0].ProcessId | Should -Be 18876
        }

        It 'Keeps a listener child whose parent wrapper is still alive' {
            $procs = @(
                & $script:NewProc -Id 11156 -Parent 900 -CommandLine 'wscript.exe listener.vbs'
                & $script:NewProc -Id 18876 -Parent 11156 -CommandLine 'pwsh.exe -File dashboard-listener-wrapper.ps1'
            )
            @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath 'dashboard-listener-wrapper.ps1' -ExcludeIds @()).Count |
                Should -Be 0
        }

        It 'Ignores unrelated processes' {
            $procs = @(
                & $script:NewProc -Id 400 -Parent 0 -CommandLine 'node.exe index.js'
                & $script:NewProc -Id 401 -Parent 0 -CommandLine 'pwsh.exe -File scripts\claude\executor-preflight.ps1'
            )
            @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath 'dashboard-listener-wrapper.ps1' -ExcludeIds @()).Count |
                Should -Be 0
        }

        It 'Never selects a process in the exclusion set (the caller''s own tree)' {
            $procs = @(
                & $script:NewProc -Id 18876 -Parent 11156 -CommandLine 'pwsh.exe -File dashboard-listener-wrapper.ps1'
            )
            @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath 'dashboard-listener-wrapper.ps1' -ExcludeIds @(18876)).Count |
                Should -Be 0
        }

        It 'Matches the wake-claude listener name too' {
            $procs = @(
                & $script:NewProc -Id 500 -Parent 111 -CommandLine 'pwsh.exe -File C:\Users\x\.claude\scripts\wake-claude-listener.ps1'
            )
            $sel = @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath 'C:\repo\dashboard-listener-wrapper.ps1' -ExcludeIds @())
            $sel.Count | Should -Be 1
        }

        It 'Handles an empty snapshot without binding errors' {
            @(Select-OrphanListenerProcesses -AllProcesses @() -WrapperPath 'x.ps1' -ExcludeIds @()).Count | Should -Be 0
        }
    }

    Context 'script contract' {

        It 'No longer treats State=Running as proof of life' {
            $content = Get-Content $scriptPath -Raw
            $content | Should -Not -Match '\$hbFresh\s+-or\s+\$taskState\s+-eq\s+"Running"'
        }

        It 'Has a ZOMBIE repair branch that ends, stops the orphan and restarts' {
            $content = Get-Content $scriptPath -Raw
            $content | Should -Match 'schtasks /end /tn'
            $content | Should -Match 'Select-OrphanListenerProcesses'
            $content | Should -Match 'schtasks /run /tn'
            $content | Should -Match '\$verdict -eq "ZOMBIE"'
        }

        It 'Does not mark ZOMBIE as needing elevation' {
            $content = Get-Content $scriptPath -Raw
            $content | Should -Match 'needsElevation = \$verdict -in @\("DEAD", "NOT_INSTALLED"\)'
        }

        It 'Exposes the ZOMBIE exit contract (1 repaired, 2 failed, 3 dry-run)' {
            $content = Get-Content $scriptPath -Raw
            $content | Should -Match '\$exitCode = if \(\$null -eq \$repairOk\) \{ 3 \}'
        }
    }
}
