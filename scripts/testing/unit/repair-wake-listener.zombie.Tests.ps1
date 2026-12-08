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
        foreach ($fn in 'Get-ListenerLivenessVerdict', 'Get-AncestorIds', 'Test-CommandLineReferencesPath', 'Select-OrphanListenerProcesses', 'Get-ListenerRestartWitness', 'Get-MainRepoRoot') {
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
                & $script:NewProc -Id 18876 -Parent 11156 -CommandLine 'pwsh.exe -File C:\repo\scripts\dashboard-scheduler\dashboard-listener-wrapper.ps1'
            )
            @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath 'C:\repo\scripts\dashboard-scheduler\dashboard-listener-wrapper.ps1' -ExcludeIds @()).Count |
                Should -Be 0
        }

        It 'Ignores unrelated processes' {
            $procs = @(
                & $script:NewProc -Id 400 -Parent 0 -CommandLine 'node.exe index.js'
                & $script:NewProc -Id 401 -Parent 0 -CommandLine 'pwsh.exe -File scripts\claude\executor-preflight.ps1'
            )
            @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath 'C:\repo\scripts\dashboard-scheduler\dashboard-listener-wrapper.ps1' -ExcludeIds @()).Count |
                Should -Be 0
        }

        It 'Never selects a process in the exclusion set (the caller''s own tree)' {
            $procs = @(
                & $script:NewProc -Id 18876 -Parent 11156 -CommandLine 'pwsh.exe -File C:\repo\scripts\dashboard-scheduler\dashboard-listener-wrapper.ps1'
            )
            @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath 'C:\repo\scripts\dashboard-scheduler\dashboard-listener-wrapper.ps1' -ExcludeIds @(18876)).Count |
                Should -Be 0
        }

        It 'Handles an empty snapshot without binding errors' {
            @(Select-OrphanListenerProcesses -AllProcesses @() -WrapperPath 'C:\repo\x.ps1' -ExcludeIds @()).Count | Should -Be 0
        }

        It 'REVIEW: same script name in a worktree is NOT selected (identity = full path)' {
            # The reviewer''s case: a copy of the listener running from another checkout, whose
            # parent has exited, must never be killed by this repair.
            $procs = @(
                & $script:NewProc -Id 7001 -Parent 999 -CommandLine 'pwsh.exe -File D:\Dev\roo-extensions\.claude\worktrees\wt-x\scripts\dashboard-scheduler\dashboard-listener-wrapper.ps1'
            )
            @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath 'D:\Dev\roo-extensions\scripts\dashboard-scheduler\dashboard-listener-wrapper.ps1' -ExcludeIds @()).Count |
                Should -Be 0
        }

        It 'REVIEW: a bare script name in the command line is NOT enough' {
            $procs = @(
                & $script:NewProc -Id 7002 -Parent 999 -CommandLine 'pwsh.exe -File dashboard-listener-wrapper.ps1'
            )
            @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath 'C:\repo\scripts\dashboard-scheduler\dashboard-listener-wrapper.ps1' -ExcludeIds @()).Count |
                Should -Be 0
        }

        It 'REVIEW: the inner listener''s own full path is matched too (in-proc orphan)' {
            $procs = @(
                & $script:NewProc -Id 7003 -Parent 999 -CommandLine 'pwsh.exe -NoProfile -File C:\repo\scripts\dashboard-scheduler\dashboard-listener.ps1'
            )
            $sel = @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath 'C:\repo\scripts\dashboard-scheduler\dashboard-listener-wrapper.ps1' -ListenerPath 'C:\repo\scripts\dashboard-scheduler\dashboard-listener.ps1' -ExcludeIds @())
            $sel.Count | Should -Be 1
            $sel[0].ProcessId | Should -Be 7003
        }

        It 'REVIEW: the listener path does not make the wrapper path match by prefix' {
            $procs = @(
                & $script:NewProc -Id 7004 -Parent 999 -CommandLine 'pwsh.exe -File C:\repo\scripts\dashboard-scheduler\dashboard-listener-wrapper.ps1'
            )
            @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath '' -ListenerPath 'C:\repo\scripts\dashboard-scheduler\dashboard-listener.ps1' -ExcludeIds @()).Count |
                Should -Be 0
        }

        It 'REVIEW: no path given means no selection (fail closed)' {
            $procs = @(
                & $script:NewProc -Id 7005 -Parent 999 -CommandLine 'pwsh.exe -File C:\repo\dashboard-listener-wrapper.ps1'
            )
            @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath '' -ListenerPath '' -ExcludeIds @()).Count | Should -Be 0
        }

        It 'REVIEW: path matching is case-insensitive, as the filesystem is' {
            $procs = @(
                & $script:NewProc -Id 7006 -Parent 999 -CommandLine 'pwsh.exe -File C:\REPO\Scripts\Dashboard-Scheduler\DASHBOARD-LISTENER-WRAPPER.PS1'
            )
            @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath 'C:\repo\scripts\dashboard-scheduler\dashboard-listener-wrapper.ps1' -ExcludeIds @()).Count |
                Should -Be 1
        }

        It 'REVIEW: a .backup sibling path is NOT this listener (whole-argument match)' {
            # The reviewer's case (rx#5202, 08/12): the real path is a PREFIX of the command line.
            $procs = @(
                & $script:NewProc -Id 7007 -Parent 999 -CommandLine 'pwsh.exe -File C:\repo\scripts\dashboard-scheduler\dashboard-listener.ps1.backup'
            )
            @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath 'C:\repo\scripts\dashboard-scheduler\dashboard-listener-wrapper.ps1' -ListenerPath 'C:\repo\scripts\dashboard-scheduler\dashboard-listener.ps1' -ExcludeIds @()).Count |
                Should -Be 0
        }

        It 'REVIEW: a .old sibling path is NOT this listener either' {
            $procs = @(
                & $script:NewProc -Id 7008 -Parent 999 -CommandLine 'pwsh.exe -File C:\repo\scripts\dashboard-scheduler\dashboard-listener.ps1.old'
            )
            @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath '' -ListenerPath 'C:\repo\scripts\dashboard-scheduler\dashboard-listener.ps1' -ExcludeIds @()).Count |
                Should -Be 0
        }

        It 'An unquoted path token at end of line still matches' {
            $procs = @(
                & $script:NewProc -Id 7009 -Parent 999 -CommandLine 'pwsh.exe -File C:\repo\scripts\dashboard-scheduler\dashboard-listener.ps1'
            )
            @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath '' -ListenerPath 'C:\repo\scripts\dashboard-scheduler\dashboard-listener.ps1' -ExcludeIds @()).Count |
                Should -Be 1
        }

        It 'A forward-slash spelling of the same path matches' {
            $procs = @(
                & $script:NewProc -Id 7010 -Parent 999 -CommandLine 'pwsh.exe -File C:/repo/scripts/dashboard-scheduler/dashboard-listener.ps1'
            )
            @(Select-OrphanListenerProcesses -AllProcesses $procs -WrapperPath '' -ListenerPath 'C:\repo\scripts\dashboard-scheduler\dashboard-listener.ps1' -ExcludeIds @()).Count |
                Should -Be 1
        }
    }

    Context 'restart witness (review: schtasks /run exit 0 is not a repair)' {

        BeforeAll {
            # Fixed probes, no real process/heartbeat/task read and no real sleep.
            $script:NoSleep = { param($s) }
            $script:NoProcs = { @() }
            $script:NoHeartbeat = { param($p) $null }
            $script:NoLastRun = { $null }
            $script:Witness = {
                param($HbWrite = $null, $Procs = $null, $Last = $null, $Timeout = 20)
                Get-ListenerRestartWitness `
                    -WrapperPath 'C:\repo\scripts\dashboard-scheduler\dashboard-listener-wrapper.ps1' `
                    -ListenerPath 'C:\repo\scripts\dashboard-scheduler\dashboard-listener.ps1' `
                    -HeartbeatPath 'C:\repo\.claude\locks\dashboard-listener.heartbeat' `
                    -TimeoutSeconds $Timeout -PollSeconds 5 `
                    -StartedAfterUtc ([datetime]'2026-12-08T05:00:00Z') `
                    -GetProcesses $Procs -GetHeartbeatWriteUtc $HbWrite -GetLastRun $Last -Sleep $script:NoSleep
            }
        }

        It 'A heartbeat written AFTER the /run is the witness that proves the repair' {
            # [datetime]'...Z' binds as LOCAL here; the helper normalises it. 05:00:30Z > 05:00Z.
            $w = & $script:Witness -HbWrite { param($p) [datetime]'2026-12-08T05:00:30Z' } -Procs $script:NoProcs -Last $script:NoLastRun
            $w.Witness | Should -Be 'heartbeat'
            $w.GuardRefused | Should -BeFalse
        }

        It 'REVIEW: an OLD-but-fresh heartbeat (written before the /run) is NOT a witness' {
            # The reviewer's case: the old process wrote the heartbeat just before/during /end.
            # It is still fresh, but it predates the /run, so it proves nothing about the restart.
            $w = & $script:Witness -HbWrite { param($p) [datetime]'2026-12-08T04:59:00Z' } -Procs $script:NoProcs -Last $script:NoLastRun -Timeout 1
            $w.Witness | Should -BeNullOrEmpty
        }

        It 'A live wrapper process started after the /run is a start, NOT a repair' {
            $procs = { @([pscustomobject]@{ ProcessId = 4242; ParentProcessId = 1; CommandLine = 'pwsh.exe -File C:\repo\scripts\dashboard-scheduler\dashboard-listener-wrapper.ps1'; CreationDate = [datetime]'2026-12-08T05:01:00Z' }) }
            $w = & $script:Witness -HbWrite $script:NoHeartbeat -Procs $procs -Last $script:NoLastRun
            $w.Witness | Should -Be 'process'
            $w.Detail | Should -Match '4242'
        }

        It 'A process started BEFORE the /run is not a witness' {
            $procs = { @([pscustomobject]@{ ProcessId = 4242; ParentProcessId = 1; CommandLine = 'pwsh.exe -File C:\repo\scripts\dashboard-scheduler\dashboard-listener-wrapper.ps1'; CreationDate = [datetime]'2026-12-08T04:00:00Z' }) }
            $w = & $script:Witness -HbWrite $script:NoHeartbeat -Procs $procs -Last $script:NoLastRun -Timeout 1
            $w.Witness | Should -BeNullOrEmpty
        }

        It 'REVIEW: a sibling path (.backup) is NOT this listener and cannot be a witness' {
            $procs = { @([pscustomobject]@{ ProcessId = 4242; ParentProcessId = 1; CommandLine = 'pwsh.exe -File C:\repo\scripts\dashboard-scheduler\dashboard-listener.ps1.backup'; CreationDate = [datetime]'2026-12-08T05:01:00Z' }) }
            $w = & $script:Witness -HbWrite $script:NoHeartbeat -Procs $procs -Last $script:NoLastRun -Timeout 1
            $w.Witness | Should -BeNullOrEmpty
        }

        It 'LastTaskResult 0x800710E0 (2147946720) from THIS run means the guard refused' {
            $w = & $script:Witness -HbWrite $script:NoHeartbeat -Procs $script:NoProcs -Last { [pscustomobject]@{ Result = 2147946720; LastRunTime = [datetime]'2026-12-08T05:00:10Z' } }
            $w.GuardRefused | Should -BeTrue
            $w.Witness | Should -BeNullOrEmpty
        }

        It 'The same code read as int32 (-2147020576) is recognised too' {
            $w = & $script:Witness -HbWrite $script:NoHeartbeat -Procs $script:NoProcs -Last { [pscustomobject]@{ Result = -2147020576; LastRunTime = [datetime]'2026-12-08T05:00:10Z' } }
            $w.GuardRefused | Should -BeTrue
        }

        It 'REVIEW: a 0x800710E0 left by the PREVIOUS /run is not a refusal of this one' {
            # The founding case sits at 0x800710E0 before the repair. Reading it uncorrelated would
            # report "refused" on a repair that may have succeeded.
            $w = & $script:Witness -HbWrite $script:NoHeartbeat -Procs $script:NoProcs -Last { [pscustomobject]@{ Result = 2147946720; LastRunTime = [datetime]'2026-12-08T04:30:00Z' } } -Timeout 1
            $w.GuardRefused | Should -BeFalse
            $w.Witness | Should -BeNullOrEmpty
        }

        It 'No witness inside the window returns nothing to claim' {
            $w = & $script:Witness -HbWrite $script:NoHeartbeat -Procs $script:NoProcs -Last $script:NoLastRun -Timeout 1
            $w.Witness | Should -BeNullOrEmpty
            $w.GuardRefused | Should -BeFalse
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

        It 'REVIEW: /run exit 0 is never assigned to repairOk' {
            $content = Get-Content $scriptPath -Raw
            $content | Should -Not -Match '(?s)\$runExit -eq 0.{0,200}\$repairOk = \$true'
            $content | Should -Match 'schtasks /run accepted \(exit 0\) — measuring the outcome'
        }

        It 'REVIEW: a restart without a witness is reported, not claimed (exit 4)' {
            $content = Get-Content $scriptPath -Raw
            $content | Should -Match '"RESTARTED" \{ \$exitCode = 4 \}'
            $content | Should -Match 'RESTARTED_UNVERIFIED'
        }

        It 'REVIEW: the single-instance guard is probed, not inferred from the process list' {
            $content = Get-Content $scriptPath -Raw
            $content | Should -Match 'single-instance-mutex\.ps1'
            $content | Should -Match 'Release-SingleInstance'
            $content | Should -Match 'GUARD_HELD'
        }

        It 'REVIEW: no bare-name pattern survives in the orphan selector' {
            $content = Get-Content $scriptPath -Raw
            $content | Should -Not -Match "'wake-claude-listener'"
            $content | Should -Not -Match "\`$patterns = @\('dashboard-listener-wrapper'"
        }
    }

    Context 'heartbeat root resolution (measured 08/12: worktree copy said ZOMBIE on a healthy seat)' {

        It 'Resolves the MAIN checkout from a worktree .git pointer' {
            $main = Join-Path $TestDrive 'main'
            $wt = Join-Path $main '.claude\worktrees\wt-x'
            $gitdir = Join-Path $main '.git\worktrees\wt-x'
            New-Item -ItemType Directory -Force -Path $wt, $gitdir | Out-Null
            [System.IO.File]::WriteAllText((Join-Path $wt '.git'), "gitdir: $gitdir", [System.Text.UTF8Encoding]::new($false))
            Get-MainRepoRoot -FromRoot $wt | Should -Be $main
        }

        It 'Leaves a normal checkout (a .git DIRECTORY) untouched' {
            $main = Join-Path $TestDrive 'plain'
            New-Item -ItemType Directory -Force -Path (Join-Path $main '.git') | Out-Null
            Get-MainRepoRoot -FromRoot $main | Should -Be $main
        }

        It 'Resolves a RELATIVE gitdir against the worktree root' {
            $main = Join-Path $TestDrive 'relmain'
            $wt = Join-Path $main '.claude\worktrees\wt-rel'
            $gitdir = Join-Path $main '.git\worktrees\wt-rel'
            New-Item -ItemType Directory -Force -Path $wt, $gitdir | Out-Null
            $rel = '..\\..\\..\\.git\\worktrees\\wt-rel'
            [System.IO.File]::WriteAllText((Join-Path $wt '.git'), "gitdir: $rel", [System.Text.UTF8Encoding]::new($false))
            (Get-MainRepoRoot -FromRoot $wt) | Should -Be $main
        }

        It 'The default heartbeat path is read from the main checkout, not the worktree' {
            $content = Get-Content $scriptPath -Raw
            $content | Should -Match '\$mainRepoRoot = Get-MainRepoRoot -FromRoot \$RepoRoot'
            $content | Should -Match 'Join-Path \$mainRepoRoot "\.claude\\locks\\dashboard-listener\.heartbeat"'
        }
    }
}
