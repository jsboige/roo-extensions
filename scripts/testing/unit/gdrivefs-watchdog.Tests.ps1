# Pester 5 tests for the #4508 watchdog rules: no kill on a single failed
# probe, and "repaired" only once a deep write works.
#
# Defects these tests pin (measured on ai-01, night of 03/11, watchdog log
# outputs/gdrivefs-watchdog/watchdog-20261103.log, local time +01:00):
#
#  1. KILL ON A SINGLE PROBE. At 03:04:30 a single 5 s stat timeout on a LIVE
#     DriveFS (pids 22556,23148) was enough for the watchdog to kill it at
#     03:04:33 ("alive but unhealthy -- killing wedged instance"). Windows
#     automatic maintenance (Defender, Chkdsk ProactiveScan, StorageSense,
#     NGEN -- 02:55:37-02:58:52) makes a busy mount slow, not wedged: the kill
#     turned a slow minute into a 20-minute outage. Nightly writers then hit a
#     G: that stats fine but refuses deep writes (NanoClaw 03/11 05:31Z: write
#     probe refused at 03:23:05, 18 min after the relaunch).
#
#  2. "REPAIRED" BEFORE THE DISK IS USABLE. $script:repairs was appended the
#     moment Start-Process returned (03:04:36), and the event-1000 summary
#     "repaired: gdrivefs-relaunch" was logged at 03:04:38 -- while the log's
#     own next line says the mount does not exist yet ("Aucun lecteur nomme
#     « G » n'existe pas"). A consumer cannot tell "process back" from "disk
#     usable".
#
# Fix under test: gdrivefs-watchdog.lib.ps1 supplies three injectable
# decisions -- Confirm-C1Failure (second, longer probe before any kill),
# Invoke-MountWriteProbe (sentinel write/read/delete in a deep folder),
# Get-RepairEventVerdict ('repaired' | 'write-pending' | 'deferred') -- and
# the main script wires them into the poll. Kill-switches restore the legacy
# behaviour: -ConfirmKillProbeSeconds 0 (single-probe kill) and -SkipWriteVerify
# (repaired at Start-Process time).
#
# CI-portable: every probe that touches a real mount is injected; the only
# real filesystem use is a TEMP folder round-trip (works on ubuntu runners).

BeforeAll {
    $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
    $script:wdDir = Join-Path $projectRoot "scripts/gdrivefs-watchdog"
    $script:libPath = Join-Path $script:wdDir "gdrivefs-watchdog.lib.ps1"
    . $script:libPath
    $script:mainText = Get-Content -LiteralPath (Join-Path $script:wdDir "gdrivefs-watchdog.ps1") -Raw
    # How many times a fake probe was invoked (script: scope so the fakes can
    # increment it from inside their scriptblock).
    $script:probeCalls = 0
}

Describe 'Confirm-C1Failure (#4508 rule 1: no kill on a single failed probe)' {

    It 'a failed probe followed by a RECOVERING confirm probe gives NO kill (busy, not wedged)' {
        $script:probeCalls = 0
        $r = Confirm-C1Failure -InitialReason 'mount-probe-timeout-5s' -ConfirmSeconds 30 -RunProbe {
            param($Seconds)
            $script:probeCalls = $script:probeCalls + 1
            @{ Live = $true; Reason = 'mount-stat+enum-ok' }
        }
        $r.Confirmed | Should -BeFalse
        $r.Reason   | Should -Be 'busy-recovered'
        $script:probeCalls | Should -Be 1
    }

    It 'a confirm probe that ALSO fails CONFIRMS the kill (genuinely wedged instance)' {
        $r = Confirm-C1Failure -InitialReason 'mount-probe-timeout-5s' -ConfirmSeconds 30 -RunProbe {
            param($Seconds)
            @{ Live = $false; Reason = 'mount-probe-timeout-30s' }
        }
        $r.Confirmed | Should -BeTrue
        $r.Reason   | Should -Match 'confirmed-by-second-probe-30s'
    }

    It 'kill-switch: ConfirmSeconds 0 restores the legacy single-probe kill WITHOUT any second probe' {
        $script:probeCalls = 0
        $r = Confirm-C1Failure -InitialReason 'mount-probe-timeout-5s' -ConfirmSeconds 0 -RunProbe {
            param($Seconds)
            $script:probeCalls = $script:probeCalls + 1
            @{ Live = $true; Reason = 'unreachable-under-legacy' }
        }
        $r.Confirmed | Should -BeTrue
        $r.Reason   | Should -Be 'legacy-single-probe'
        # The kill-switch must short-circuit BEFORE the probe: a legacy restore
        # that still ran a 30 s probe would be a behaviour change, not a restore.
        $script:probeCalls | Should -Be 0
    }

    It 'a confirm probe returning garbage is treated as CONFIRMED, never as recovery (fail-closed)' {
        $r = Confirm-C1Failure -InitialReason 'mount-probe-timeout-5s' -ConfirmSeconds 30 -RunProbe {
            param($Seconds)
            $null
        }
        $r.Confirmed | Should -BeTrue
    }
}

# #5634 -- measured on ai-01, 23/12: both probes of G: timed out at 19:29:58Z and
# Drive was killed at 19:30:44Z, while another process read 85 files on G: between
# 19:30:36Z and 19:30:56Z. The probes were waiting for a CPU, not for the mount.
Describe 'Confirm-C1Failure witness (#5634: a starved host is not a dead mount)' {

    BeforeEach {
        $script:witnessSeconds = @()
        $script:deadMount = { param($Seconds) @{ Live = $false; Reason = "mount-probe-timeout-${Seconds}s" } }
    }

    It 'the witness times out too: NO kill, and the reason names the host' {
        $r = Confirm-C1Failure -InitialReason 'mount-probe-timeout-5s' -ConfirmSeconds 30 -RunProbe $script:deadMount -RunWitness {
            param($Seconds)
            $script:witnessSeconds += $Seconds
            @{ Live = $false; Reason = "mount-probe-timeout-${Seconds}s" }
        }
        $r.Confirmed | Should -BeFalse
        $r.Reason    | Should -Match '^host-starved'
        $script:witnessSeconds | Should -Be @(30) -Because 'the witness gets the same bound as the probe it judges'
    }

    It 'the witness answers: the mount alone is dead, the kill is CONFIRMED' {
        $r = Confirm-C1Failure -InitialReason 'mount-probe-timeout-5s' -ConfirmSeconds 30 -RunProbe $script:deadMount -RunWitness {
            param($Seconds)
            @{ Live = $true; Reason = 'mount-stat+enum-ok' }
        }
        $r.Confirmed | Should -BeTrue
        $r.Reason    | Should -Match 'confirmed-by-second-probe-30s'
    }

    It 'the mount answered with an ERROR: that is a verdict, the witness is not asked' {
        $r = Confirm-C1Failure -InitialReason 'mount-probe-error: gone' -ConfirmSeconds 30 -RunProbe {
            param($Seconds)
            @{ Live = $false; Reason = 'mount-probe-error: gone' }
        } -RunWitness {
            param($Seconds)
            $script:witnessSeconds += $Seconds
            @{ Live = $false; Reason = 'mount-probe-timeout-30s' }
        }
        $r.Confirmed | Should -BeTrue
        $script:witnessSeconds.Count | Should -Be 0
    }

    It 'a mute witness never saves a dead mount (fail-closed)' {
        $r = Confirm-C1Failure -InitialReason 'mount-probe-timeout-5s' -ConfirmSeconds 30 -RunProbe $script:deadMount -RunWitness { param($Seconds) $null }
        $r.Confirmed | Should -BeTrue
    }

    It 'a witness that FAILS without timing out proves nothing about the host: the kill is CONFIRMED' {
        $r = Confirm-C1Failure -InitialReason 'mount-probe-timeout-5s' -ConfirmSeconds 30 -RunProbe $script:deadMount -RunWitness {
            param($Seconds)
            @{ Live = $false; Reason = 'mount-probe-error: access denied' }
        }
        $r.Confirmed | Should -BeTrue
    }

    It 'wiring: the poll passes a witness on the LOCAL drive, and a starved host only logs' {
        $script:mainText | Should -Match '-RunWitness \{\s+param\(\$Seconds\)\s+Test-GDriveFSMountLive -Path "\$env:SystemDrive\\" -TimeoutSeconds \$Seconds'
        $script:mainText | Should -Match "if \(\`$confirm\.Reason -like 'host-starved\*'\) \{\s+Write-Log 'WARN'"
    }

    It 'wiring: the body leaves the below-normal priority BEFORE its first probe' {
        $raise = $script:mainText.IndexOf(".PriorityClass = 'Normal'")
        $probe = $script:mainText.IndexOf('function Invoke-BoundedMountProbe')
        $raise | Should -BeGreaterThan 0
        $raise | Should -BeLessThan $probe
    }
}

Describe 'Invoke-MountWriteProbe (#4508 rule 2: repaired only once a write works)' {

    It 'writes, reads back and DELETES a sentinel in a real temp folder' {
        $dir = Join-Path ([System.IO.Path]::GetTempPath()) ("gdfs-4508-" + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        try {
            $r = Invoke-MountWriteProbe -FolderPath $dir
            $r.WriteOk | Should -BeTrue
            $r.Detail  | Should -Be 'write+read+delete-ok'
            # The sentinel must not survive the probe.
            @(Get-ChildItem -LiteralPath $dir -Force).Count | Should -Be 0
        } finally {
            Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    It 'reports WriteOk=false with the underlying error when the folder cannot be created' {
        # An existing FILE where the folder should be: New-Item -ItemType
        # Directory fails, the catch returns the reason. Portable (temp FS).
        $blocker = Join-Path ([System.IO.Path]::GetTempPath()) ("gdfs-4508-blocker-" + [guid]::NewGuid().ToString('N'))
        [System.IO.File]::WriteAllText($blocker, 'x', [System.Text.UTF8Encoding]::new($false))
        try {
            $r = Invoke-MountWriteProbe -FolderPath $blocker
            $r.WriteOk | Should -BeFalse
            $r.Detail  | Should -Not -BeNullOrEmpty
        } finally {
            Remove-Item -LiteralPath $blocker -Force -ErrorAction SilentlyContinue
        }
    }

    It 'honors an injected Probe (CI ubuntu: no real mount is ever touched)' {
        $r = Invoke-MountWriteProbe -FolderPath 'Z:\no\such\mount' -Probe {
            param($FolderPath)
            @{ WriteOk = $false; Detail = 'injected-refusal' }
        }
        $r.WriteOk | Should -BeFalse
        $r.Detail  | Should -Be 'injected-refusal'
    }
}

Describe 'Get-RepairEventVerdict (#4508: process back != disk usable)' {

    It 'relaunch with stat OK but the write FAILING gives write-pending, NOT repaired' {
        $r = Get-RepairEventVerdict -ProcessAlive $true -C1Live $true -WriteResult @{ WriteOk = $false; Detail = 'refused' }
        $r | Should -Be 'write-pending'
    }

    It 'relaunch with the write OK gives repaired' {
        $r = Get-RepairEventVerdict -ProcessAlive $true -C1Live $true -WriteResult @{ WriteOk = $true; Detail = 'write+read+delete-ok' }
        $r | Should -Be 'repaired'
    }

    It 'process absent after relaunch stays deferred (the grace window owns the verdict)' {
        $r = Get-RepairEventVerdict -ProcessAlive $false -C1Live $false -WriteResult $null
        $r | Should -Be 'deferred'
    }

    It 'process back but C1 still dead stays deferred' {
        $r = Get-RepairEventVerdict -ProcessAlive $true -C1Live $false -WriteResult $null
        $r | Should -Be 'deferred'
    }
}

Describe 'gdrivefs-watchdog.ps1 wiring (#4508)' {

    It 'dot-sources the lib next to the body' {
        $script:mainText | Should -Match (('\. \(Join-Path \$scriptDir ''') + [regex]::Escape('gdrivefs-watchdog.lib.ps1') + '''\)')
    }

    It 'the C1 failure path routes through the confirm probe' {
        $script:mainText | Should -Match 'Confirm-C1Failure'
    }

    It 'write verification is wired into the poll' {
        $script:mainText | Should -Match 'Invoke-MountWriteProbe'
        $script:mainText | Should -Match 'Get-RepairEventVerdict'
    }

    It 'emits the distinct events relaunch-issued and write-pending' {
        $script:mainText | Should -Match 'relaunch-issued'
        $script:mainText | Should -Match 'write-pending'
        $script:mainText | Should -Match '-EventId 1001'
        $script:mainText | Should -Match '-EventId 1002'
    }

    It 'the survivor alert leaves BEFORE the event-log write (#5191)' {
        # Measured on po-2026 (07/12): Write-EventLog blocked 10 min 47 s between
        # the file-log line and event 2001, and the alert call followed the event.
        # The assertion is scoped to the ESCALATION branch: Send-GitHubAlert also
        # appears in the cooldown-skip branch (which already precedes event 2001),
        # so anchoring on the first occurrence would be green before the fix too.
        $escIdx = $script:mainText.IndexOf('$escMsg = "GDriveFS watchdog ESCALATION')
        $escIdx | Should -BeGreaterThan 0 -Because 'the escalation branch anchor must exist'

        $fastPollIdx = $script:mainText.IndexOf('Set-WatchdogFastPollTask -Enabled $true', $escIdx)
        $alertIdx    = $script:mainText.IndexOf("Send-GitHubAlert -Reason 'cooldown-escalation'", $escIdx)
        $eventIdx    = $script:mainText.IndexOf('Write-WatchdogEvent -EventId 2001', $escIdx)

        $fastPollIdx | Should -BeGreaterThan $escIdx -Because 'the fast-poll must be armed inside the escalation branch'
        $alertIdx    | Should -BeGreaterThan $escIdx -Because 'the survivor alert must be inside the escalation branch'
        $eventIdx    | Should -BeGreaterThan $escIdx -Because 'event 2001 must be written after the escalation anchor'

        # Recovery arming and the survivor channel both precede the local sink that
        # was measured blocking for 10 min 47 s.
        $fastPollIdx | Should -BeLessThan $alertIdx -Because 'a hung gh must not delay the fast-poll arming'
        $alertIdx    | Should -BeLessThan $eventIdx -Because 'the survivor alert must not wait on Write-EventLog'
    }

    It 'pins the new defaults: ConfirmKillProbeSeconds 30, SkipWriteVerify switch' {
        $script:mainText | Should -Match '\[int\]\$ConfirmKillProbeSeconds = 30'
        $script:mainText | Should -Match '\[switch\]\$SkipWriteVerify'
    }

    It 'the harness-dot-sourced sanitation span is Linux-CI safe: no Join-Path on $MountPath' {
        # test-gdrivefs-watchdog.ps1 dot-sources this span per case with
        # drive-letter MountPath fixtures, and the CI scheduling-harness job
        # runs on ubuntu: Join-Path validates the drive letter there
        # ("Cannot find drive 'G'") while being drive-blind on Windows. The
        # WriteProbeDir fallback must stay a lexical join.
        $span = [regex]::Match(
            $script:mainText,
            '(?s)# ---------- MountPath sanitation.*?(?=\r?\n# ---------- event log)'
        )
        $span.Success | Should -BeTrue
        $span.Value | Should -Not -Match 'Join-Path \$MountPath'
    }

    It 'the legacy bare "repaired at Start-Process" append exists ONLY under the SkipWriteVerify kill-switch' {
        # Exactly one bare append, and it sits inside the legacy branch: the
        # default path must never emit repaired without the write verdict.
        ([regex]::Matches($script:mainText, '\$script:repairs \+= ''gdrivefs-relaunch''')).Count | Should -Be 1
        $script:mainText | Should -Match '(?s)if \(\$SkipWriteVerify\).{0,600}\$script:repairs \+= ''gdrivefs-relaunch'''
    }

    It 'the default path appends a write-VERIFIED repair string instead' {
        $script:mainText | Should -Match ([regex]::Escape("gdrivefs-relaunch (write-verified)"))
    }

    It 'the env shared-path join is lexical too — no Join-Path on $env:ROOSYNC_SHARED_PATH (item 5)' {
        # ai-01 measure, 03/11: PS 5.1 Join-Path 'Q:\Mon Drive\x' 'y' ->
        # DriveNotFoundException (NOT drive-blind on Windows), pwsh/Linux ->
        # "Cannot find drive". The harness dot-sources this span on ubuntu CI.
        $span = [regex]::Match(
            $script:mainText,
            '(?s)# ---------- MountPath sanitation.*?(?=\r?\n# ---------- event log)'
        )
        $span.Success | Should -BeTrue
        $span.Value | Should -Not -Match 'Join-Path \$env:ROOSYNC_SHARED_PATH'
        $span.Value | Should -Match 'ROOSYNC_SHARED_PATH -replace'
    }
}

# ============================================================================
# ai-01 follow-up suite (03/11, same #4508): bounded write probe, sentinel
# cleanup, write-pending escalation, dry-run emits nothing, lexical env join.
# Red on 7abb3c7d for every item below.
# ============================================================================

Describe 'Invoke-MountWriteProbe - bounded runner (follow-up item 1)' {
    It 'reports a bounded-runner timeout as WriteOk=false with a timeout detail, never hanging the poll' {
        $r = Invoke-MountWriteProbe -FolderPath 'G:\deep\probe' -TimeoutSeconds 45 -RunBounded {
            param($Worker, $Folder, $Timeout)
            @{ TimedOut = $true; Result = $null }
        }
        $r.WriteOk | Should -BeFalse
        $r.Detail  | Should -Be 'write-probe-timeout-45s'
    }

    It 'passes the worker, the folder AND the timeout to the bounded runner (the bound is real)' {
        $r = Invoke-MountWriteProbe -FolderPath 'G:\deep\probe' -TimeoutSeconds 20 -RunBounded {
            param($Worker, $Folder, $Timeout)
            @{ TimedOut = $false; Result = @{ WriteOk = $true; Detail = "observed-timeout=$Timeout;folder=$Folder" } }
        }
        $r.Detail | Should -Be 'observed-timeout=20;folder=G:\deep\probe'
    }

    It 'the default path runs a real round-trip inside a job bounded by TimeoutSeconds' {
        $dir = Join-Path ([System.IO.Path]::GetTempPath()) ("gdfs-4508f1-" + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        try {
            $r = Invoke-MountWriteProbe -FolderPath $dir -TimeoutSeconds 60
            $r.WriteOk | Should -BeTrue
            $r.Detail  | Should -Be 'write+read+delete-ok'
            @(Get-ChildItem -LiteralPath $dir -Force).Count | Should -Be 0
        } finally {
            Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    It 'TimeoutSeconds 0 is the legacy inline kill-switch: no bound, plain round-trip' {
        $dir = Join-Path ([System.IO.Path]::GetTempPath()) ("gdfs-4508f2-" + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        try {
            $r = Invoke-MountWriteProbe -FolderPath $dir -TimeoutSeconds 0
            $r.WriteOk | Should -BeTrue
            @(Get-ChildItem -LiteralPath $dir -Force).Count | Should -Be 0
        } finally {
            Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    It 'the default bounded runner is the Invoke-BoundedMountProbe job pattern (Start-Job/Wait-Job/finally)' {
        # A blocked write must die at TimeoutSeconds, not at the 5-min
        # ExecutionTimeLimit with IgnoreNew skipping polls (ai-01 measure).
        $libText = Get-Content -LiteralPath $script:libPath -Raw
        $fn = [regex]::Match($libText, '(?s)function Invoke-MountWriteProbe \{.*?\r?\n\}')
        $fn.Success | Should -BeTrue
        $fn.Value | Should -Match 'Start-Job'
        $fn.Value | Should -Match 'Wait-Job'
        ([regex]::Matches($fn.Value, 'Stop-Job')).Count | Should -BeGreaterOrEqual 1
    }
}

Describe 'Invoke-MountWriteProbe - sentinel cleanup (follow-up item 2)' {
    It 'deletes the sentinel even when the read-back THROWS (try/finally, no leak)' {
        # Pester mocks do not cross the job boundary, so the worker runs
        # in-session through an injected bounded runner.
        $dir = Join-Path ([System.IO.Path]::GetTempPath()) ("gdfs-4508f3-" + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        try {
            Mock Get-Content { throw 'read-back exploded' }
            $r = Invoke-MountWriteProbe -FolderPath $dir -TimeoutSeconds 30 -RunBounded {
                param($Worker, $Folder, $Timeout)
                @{ TimedOut = $false; Result = (& $Worker $Folder) }
            }
            $r.WriteOk | Should -BeFalse
            $r.Detail  | Should -Match 'read-back exploded'
            @(Get-ChildItem -LiteralPath $dir -Force).Count | Should -Be 0
        } finally {
            Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

Describe 'Test-WritePendingEscalation (follow-up item 3)' {
    It 'escalates at and after the threshold' {
        Test-WritePendingEscalation -Consecutive 3 -Threshold 3 | Should -BeTrue
        Test-WritePendingEscalation -Consecutive 7 -Threshold 3 | Should -BeTrue
    }

    It 'does not escalate below the threshold' {
        Test-WritePendingEscalation -Consecutive 2 -Threshold 3 | Should -BeFalse
    }

    It 'threshold 0 is the kill-switch: never escalate' {
        Test-WritePendingEscalation -Consecutive 999 -Threshold 0 | Should -BeFalse
    }
}

Describe 'Write-WatchdogEvent dry-run guard (follow-up item 4)' {
    BeforeAll {
        # Pester cannot mock a command that does not exist: New-EventLog /
        # Write-EventLog are Windows-only, the unit-pester CI job runs on
        # ubuntu (measured ai-01, #4515 run 41636629592). Declare no-op stubs
        # when missing so the test RUNS everywhere -- no -Skip.
        if (-not (Get-Command New-EventLog -ErrorAction SilentlyContinue)) {
            function global:New-EventLog { param([Parameter(ValueFromRemainingArguments)]$a) }
        }
        if (-not (Get-Command Write-EventLog -ErrorAction SilentlyContinue)) {
            function global:Write-EventLog { param([Parameter(ValueFromRemainingArguments)]$a) }
        }
        $m = [regex]::Match(
            $script:mainText,
            '(?s)# ---------- event log.*?(?=\r?\n# ---------- GitHub alert)'
        )
        if (-not $m.Success) { throw 'event log section not found in main script' }
        Invoke-Expression $m.Value
    }

    It 'dry-run writes NOTHING to the event log (a real 1000 was measured during a dry-run)' {
        $Mode = 'dry-run'
        Mock New-EventLog {}
        Mock Write-EventLog {}
        Write-WatchdogEvent -EventId 1000 -EntryType Information -Message 'rehearsal'
        Should -Invoke New-EventLog   -Times 0 -Scope It
        Should -Invoke Write-EventLog -Times 0 -Scope It
    }

    It 'the guard sits at the top of Write-WatchdogEvent, before any EventLog call (wiring)' {
        $fn = [regex]::Match(
            $script:mainText,
            "(?s)function Write-WatchdogEvent \{.*?\r?\n\}"
        )
        $fn.Success | Should -BeTrue
        $guardAt  = $fn.Value.IndexOf("if (`$Mode -eq 'dry-run') { return }")
        $firstEvt = $fn.Value.IndexOf('SourceExists')
        $guardAt  | Should -BeGreaterOrEqual 0
        $guardAt  | Should -BeLessThan $firstEvt
    }
}

Describe 'escalation wiring (follow-up item 3 + item 1 params)' {
    It 'the main script carries the escalation state, threshold param and survivor-channel reason' {
        $script:mainText | Should -Match 'consecutive_write_pending'
        $script:mainText | Should -Match 'Test-WritePendingEscalation'
        $script:mainText | Should -Match 'write-pending-escalation'
        $script:mainText | Should -Match '\[int\]\$WritePendingEscalationPolls = 3'
        $script:mainText | Should -Match '\[int\]\$WriteProbeTimeoutSeconds = 45'
    }

    It 'both probe call sites pass the bounded timeout' {
        ([regex]::Matches(
            $script:mainText,
            'Invoke-MountWriteProbe -FolderPath \$WriteProbeDir -TimeoutSeconds \$WriteProbeTimeoutSeconds'
        )).Count | Should -Be 2
    }

    It 'a write-pending poll persists the counter even when nothing else changed (explicit save)' {
        # The healthy-branch C2 reset only saves when OTHER counters are set;
        # the write-pending counter must not rely on it (ai-01 item 3).
        $script:mainText | Should -Match '(?s)write-pending.{0,900}consecutive_write_pending = \[int\]\$state\.consecutive_write_pending \+ 1'
    }

    It 'repaired and a fresh relaunch both reset the write-pending counter' {
        # Three resets: at the relaunch itself, and in both repaired branches.
        ([regex]::Matches($script:mainText, 'consecutive_write_pending = 0')).Count | Should -Be 3
    }
}

# ============================================================================
# po-204 follow-up suite (04/11, #4508): the verdict-currency guard
# (write_verified_at >= last_relaunch_attempt) was inline in the poll loop
# and untested. Under pwsh 7 -- the host install-gdrivefs-watchdog-schtask.ps1
# resolves via Get-Command pwsh -- ConvertFrom-Json auto-parses the state
# file's ISO dates and DROPS the offset, so the inline [string] +
# [datetime]::Parse wall-clock compare could misjudge the verdict or throw,
# and the catch silently re-ran the sentinel probe at EVERY poll: po-2025
# reported one "repaired: gdrivefs-relaunch (write-verified)" line per 15-min
# poll on 31/10. Extraction: Test-WriteVerdictCurrent +
# ConvertTo-WatchdogUtcOffset in the lib, UTC-instant comparison, fail-closed.
# Red on 57fa0dc4 for every item below (the functions do not exist there).
# ============================================================================

Describe 'Test-WriteVerdictCurrent (follow-up: one earned verdict per relaunch)' {

    It 'verified AFTER the attempt (ISO o strings, same offset) -> verdict current, no re-probe' {
        Test-WriteVerdictCurrent -WriteVerifiedAt '2026-10-31T07:41:12.0000000+01:00' -LastRelaunchAttempt '2026-10-31T06:33:50.0000000+01:00' | Should -BeTrue
    }

    It 'verified BEFORE the attempt (same relaunch re-armed since) -> stale verdict, re-probe' {
        Test-WriteVerdictCurrent -WriteVerifiedAt '2026-10-31T06:00:00.0000000+01:00' -LastRelaunchAttempt '2026-10-31T06:33:50.0000000+01:00' | Should -BeFalse
    }

    It 'a null write_verified_at (old state file, field absent) means NEVER verified -> re-probe' {
        Test-WriteVerdictCurrent -WriteVerifiedAt $null -LastRelaunchAttempt '2026-10-31T06:33:50.0000000+01:00' | Should -BeFalse
    }

    It 'crossed offsets: 11:41+05:00 (06:41Z) vs 07:10Z -> compare INSTANTS, the wall clock lies' {
        # Seat-independent discriminator: naive text/wall-clock comparison
        # reads 11:41 > 07:10 and answers True (wrong) on ANY seat; the UTC
        # instant comparison answers False. This is the shape the inline guard
        # got wrong once pwsh 7 hands it offset-stripped datetimes.
        Test-WriteVerdictCurrent -WriteVerifiedAt '2026-10-31T11:41:12.0000000+05:00' -LastRelaunchAttempt '2026-10-31T07:10:00.0000000+00:00' | Should -BeFalse
    }

    It 'crossed offsets, the other direction: 07:10Z vs 11:41+05:00 (06:41Z) -> verified is the later instant' {
        Test-WriteVerdictCurrent -WriteVerifiedAt '2026-10-31T07:10:00.0000000+00:00' -LastRelaunchAttempt '2026-10-31T11:41:12.0000000+05:00' | Should -BeTrue
    }

    It 'auto-parsed [datetime] values (pwsh 7 payload, offset already stripped to seat-local) still order by instant' {
        # pwsh 7 ConvertFrom-Json turns the state file's ISO strings into
        # [datetime] (Kind Local, offset lost) before the guard sees them.
        # Build both sides as .LocalDateTime of FIXED instants: whatever the
        # seat offset, the same conversion applies to both, ordering holds.
        $vDto = [DateTimeOffset]::new([datetime]'2026-10-31T07:41:12', [TimeSpan]::FromHours(1))   # 06:41:12Z
        $aDto = [DateTimeOffset]::new([datetime]'2026-10-31T07:40:00', [TimeSpan]::FromHours(1))   # 06:40:00Z
        Test-WriteVerdictCurrent -WriteVerifiedAt $vDto.LocalDateTime -LastRelaunchAttempt $aDto.LocalDateTime | Should -BeTrue
        Test-WriteVerdictCurrent -WriteVerifiedAt $aDto.LocalDateTime -LastRelaunchAttempt $vDto.LocalDateTime | Should -BeFalse
    }

    It 'offset-less strings keep the legacy LOCAL semantics of [datetime]::Parse' {
        Test-WriteVerdictCurrent -WriteVerifiedAt '2026-10-31 07:41:12' -LastRelaunchAttempt '2026-10-31 06:33:50' | Should -BeTrue
        Test-WriteVerdictCurrent -WriteVerifiedAt '2026-10-31 06:00:00' -LastRelaunchAttempt '2026-10-31 06:33:50' | Should -BeFalse
    }

    It 'an unparseable value fails CLOSED (re-probe) and never throws' {
        { Test-WriteVerdictCurrent -WriteVerifiedAt 'not-a-date' -LastRelaunchAttempt '2026-10-31T06:33:50.0000000+01:00' } | Should -Not -Throw
        Test-WriteVerdictCurrent -WriteVerifiedAt 'not-a-date' -LastRelaunchAttempt '2026-10-31T06:33:50.0000000+01:00' | Should -BeFalse
    }
}

Describe 'verdict-currency guard wiring (follow-up)' {

    It 'the poll loop routes through Test-WriteVerdictCurrent' {
        $script:mainText | Should -Match 'Test-WriteVerdictCurrent'
    }

    It 'no inline parse chain on write_verified_at survives (negative witness)' {
        # A reintroduced inline guard must redden this line -- presence-only
        # assertions do not forbid reintroduction. Scoped to the write-verdict
        # field: five other [datetime]::Parse call sites exist on other state
        # fields (alert cooldown, fast-poll window, relaunch cooldown) and are
        # untouched by this change.
        $script:mainText | Should -Not -Match '\[datetime\]::Parse\(\[string\]\$state\.write_verified_at\)'
    }

    It 'the lib carries the two new decision functions' {
        $libText = Get-Content -LiteralPath $script:libPath -Raw
        $libText | Should -Match 'function Test-WriteVerdictCurrent'
        $libText | Should -Match 'function ConvertTo-WatchdogUtcOffset'
    }
}

# ============================================================================
# po-204 sibling suite (04/11, #4508, dispatched by ai-01 18:23Z): the
# cycle-failure verdict (A0.2, #3466) at gdrivefs-watchdog.ps1:760 read
# last_relaunch_attempt WITHOUT the -is [datetime] guard every other
# state-date reader carries. Under pwsh 7 the schtask host hands the poll an
# auto-parsed [datetime] (offset dropped); [string] + [datetime]::Parse is a
# culture round-trip that can throw on a non-en-US seat, and the catch nulled
# the verdict at EVERY poll -- consecutive_relaunch_failures never rose:
# no cooldown, no fast-poll window, no survivor alert (fail-open: the
# watchdog missed its own escalations). Extraction: Test-RelaunchCycleFailed
# in the lib, normalizing through ConvertTo-WatchdogUtcOffset (#4547).
# Red on 7b349766 for every item below (the function does not exist there).
#
# Follow-up measured for ai-01's review of #4551 (05/11): the round-trip is
# ASYMMETRIC, not merely throw-prone. On the schtask host (pwsh 7.6.9), [string]
# on a [datetime] emits the INVARIANT shape 11/05/2026 01:02:03 under fr-FR,
# en-US and de-DE alike, while [datetime]::Parse honours the seat culture. The
# day of month then decides which wrong answer the legacy chain gave:
#   2026-11-05 (day 5)  -> fr-FR reads 11 May -> +178 d -> spurious FAILED
#   2026-05-12 (day 12) -> fr-FR reads  5 Dec ->  -30 d -> real failure MISSED
#   2026-11-25 (day 25) -> fr-FR throws (month 25) -> verdict deferred/frozen
# The fr-FR block below pins all three on a fixed clock; the legacy chain gets
# all three wrong (two by lying, one by throwing), the predicate gets all three right.
# ============================================================================

Describe 'Test-RelaunchCycleFailed (#4508 sibling: the failure counter must survive pwsh 7 payloads)' {

    It 'attempt older than the grace window -> cycle FAILED (counter must rise)' {
        Test-RelaunchCycleFailed -LastRelaunchAttempt ([DateTimeOffset]::UtcNow.AddSeconds(-600)) -Now ([DateTimeOffset]::UtcNow) -GraceSeconds 300 | Should -BeTrue
    }

    It 'attempt younger than the grace window -> deferred (grace still running)' {
        Test-RelaunchCycleFailed -LastRelaunchAttempt ([DateTimeOffset]::UtcNow.AddSeconds(-100)) -Now ([DateTimeOffset]::UtcNow) -GraceSeconds 300 | Should -BeFalse
    }

    It 'a null attempt (first ever poll) defers, never fails' {
        Test-RelaunchCycleFailed -LastRelaunchAttempt $null -Now ([DateTimeOffset]::UtcNow) -GraceSeconds 300 | Should -BeFalse
    }

    It 'a pwsh 7 payload ([datetime], offset stripped to seat-local) past grace -> FAILED on any seat' {
        # The exact payload the schtask host hands the poll under pwsh 7.
        # The old chain stringify->Parse could throw on a non-en-US seat and
        # defer forever; the predicate reads the datetime payload directly.
        $payload = ([DateTimeOffset]::UtcNow.AddSeconds(-600)).LocalDateTime
        Test-RelaunchCycleFailed -LastRelaunchAttempt $payload -Now ([DateTimeOffset]::UtcNow) -GraceSeconds 300 | Should -BeTrue
    }

    It 'an ISO o string with offset (5.1 payload) past grace -> FAILED' {
        Test-RelaunchCycleFailed -LastRelaunchAttempt ([DateTimeOffset]::UtcNow.AddSeconds(-600)).ToString('o') -Now ([DateTimeOffset]::UtcNow) -GraceSeconds 300 | Should -BeTrue
    }

    It 'an unparseable payload defers (same as the old catch), never throws' {
        { Test-RelaunchCycleFailed -LastRelaunchAttempt 'not-a-date' -Now ([DateTimeOffset]::UtcNow) -GraceSeconds 300 } | Should -Not -Throw
        Test-RelaunchCycleFailed -LastRelaunchAttempt 'not-a-date' -Now ([DateTimeOffset]::UtcNow) -GraceSeconds 300 | Should -BeFalse
    }
}

Describe 'Test-RelaunchCycleFailed under fr-FR (#4551 review: the culture decides the WRONG answer)' {
    # -Now is a parameter, so the clock is fixed here: these tests never depend
    # on the day they run on, and the payload day stays <= 12 where the dd/MM
    # misread is possible at all.

    BeforeAll {
        $script:savedCulture   = [System.Threading.Thread]::CurrentThread.CurrentCulture
        $script:savedUiCulture = [System.Threading.Thread]::CurrentThread.CurrentUICulture
        [System.Threading.Thread]::CurrentThread.CurrentCulture   = [Globalization.CultureInfo]::new('fr-FR')
        [System.Threading.Thread]::CurrentThread.CurrentUICulture = [Globalization.CultureInfo]::new('fr-FR')
    }

    AfterAll {
        [System.Threading.Thread]::CurrentThread.CurrentCulture   = $script:savedCulture
        [System.Threading.Thread]::CurrentThread.CurrentUICulture = $script:savedUiCulture
    }

    It 'pins fr-FR as the active culture (otherwise the block below proves nothing)' {
        [System.Threading.Thread]::CurrentThread.CurrentCulture.Name | Should -Be 'fr-FR'
    }

    It 'day of month at most 12, 5 s before Now: still inside grace, so FALSE (the legacy chain said FAILED)' {
        # 2026-11-05 stringifies to 11/05/2026 and fr-FR reads it as 11 May, i.e.
        # +178 days in the PAST: the legacy chain reported a failed cycle five
        # seconds after the relaunch, and the counter rose on a healthy process.
        $attempt = [datetime]::SpecifyKind([datetime]::new(2026, 11, 5, 1, 2, 3), [DateTimeKind]::Utc)
        $now     = [DateTimeOffset]::new(2026, 11, 5, 1, 2, 8, [TimeSpan]::Zero)
        Test-RelaunchCycleFailed -LastRelaunchAttempt $attempt -Now $now -GraceSeconds 60 | Should -BeFalse
    }

    It 'day = 12, 600 s after the attempt: past grace, so TRUE (the legacy chain deferred)' {
        # 2026-05-12 stringifies to 05/12/2026 and fr-FR reads it as 5 Dec, i.e.
        # 30 days in the FUTURE: the age went negative and a REAL failure was
        # never counted -- the watchdog missed its own escalation.
        $attempt = [datetime]::SpecifyKind([datetime]::new(2026, 5, 12, 1, 2, 3), [DateTimeKind]::Utc)
        $now     = [DateTimeOffset]::new(2026, 5, 12, 1, 12, 3, [TimeSpan]::Zero)
        Test-RelaunchCycleFailed -LastRelaunchAttempt $attempt -Now $now -GraceSeconds 300 | Should -BeTrue
    }

    It 'month above 12 throws in the legacy chain: the predicate still decides, and never throws' {
        # 2026-11-25 stringifies to 11/25/2026, which fr-FR rejects (month 25).
        # The old catch turned that into "no verdict" at every poll, freezing
        # consecutive_relaunch_failures at its previous value.
        $attempt = [datetime]::SpecifyKind([datetime]::new(2026, 11, 25, 1, 2, 3), [DateTimeKind]::Utc)
        $now     = [DateTimeOffset]::new(2026, 11, 25, 1, 12, 3, [TimeSpan]::Zero)
        { Test-RelaunchCycleFailed -LastRelaunchAttempt $attempt -Now $now -GraceSeconds 300 } | Should -Not -Throw
        Test-RelaunchCycleFailed -LastRelaunchAttempt $attempt -Now $now -GraceSeconds 300 | Should -BeTrue
    }

    It 'witness: under pwsh 7 the legacy round-trip does not preserve the instant (misread OR throw)' -Skip:($PSVersionTable.PSVersion.Major -lt 6) {
        # States the premise the extraction rests on. If PowerShell ever casts
        # [datetime] to a culture-formatted string, this test reds and says so.
        $attempt = [datetime]::SpecifyKind([datetime]::new(2026, 11, 5, 1, 2, 3), [DateTimeKind]::Utc)
        $preserved = $false
        try {
            $legacy = [datetime]::Parse([string]$attempt)
            $preserved = ($legacy.ToUniversalTime() -eq $attempt)
        } catch {
            $preserved = $false
        }
        $preserved | Should -BeFalse
    }
}

Describe 'cycle-failure wiring (#4508 sibling)' {

    It 'the A0.2 branch routes through Test-RelaunchCycleFailed' {
        $script:mainText | Should -Match 'Test-RelaunchCycleFailed -LastRelaunchAttempt \$state\.last_relaunch_attempt'
    }

    It 'no unguarded inline parse of the state field survives (negative witness)' {
        # Scoped to the state field: the guarded site in Test-IsInStartupGrace
        # parses a function PARAMETER and keeps its -is [datetime] guard -- it
        # is correct in both host regimes and stays as is.
        $script:mainText | Should -Not -Match '\[datetime\]::Parse\(\[string\]\$state\.last_relaunch_attempt\)'
    }

    It 'the lib carries the function' {
        (Get-Content -LiteralPath $script:libPath -Raw) | Should -Match 'function Test-RelaunchCycleFailed'
    }
}

# ============================================================================
# po-203 suite (20/11, #4843): the watchdog itself must never make an outage
# worse. Measured on ai-01 that morning (issue #4843, 07:24-12:15Z):
#   1. the task runs RunLevel HighestAvailable, so a direct Start-Process
#      handed GoogleDriveFS.exe the ELEVATED token (WebView2 UI death loop,
#      taskkill denied from standard lanes) -- an elevated caller must
#      delegate to the user's non-elevated shell (explorer.exe);
#   2. a failed kill was followed by "continuing with relaunch" -- a second
#      instance beside a wedged one: never relaunch while a survivor lives;
#   3. THREE watchdogs ran in the same second (PT5M kills wscript, leaves
#      the pwsh child alive, IgnoreNew stops protecting) -- a named mutex
#      makes the second live instance exit at once;
#   4. the watchdog relaunched 50 s after boot -- a Drive absent in the
#      first minutes after logon is Drive's auto-start pending, not a
#      failure: judge C0 only past a logon grace.
# Red on 783497d5 for every item below (the lib functions and the wiring do
# not exist there).
# ============================================================================

Describe 'Resolve-DriveLaunchMethod (#4843 criterion 1: never relaunch elevated)' {

    It 'an ELEVATED caller is delegated to the user shell, never Start-Process of the binary' {
        $bin = 'C:\Program Files\Google\Drive File Stream\128.0.0.0\GoogleDriveFS.exe'
        $binEscaped = [regex]::Escape($bin)
        $r = Resolve-DriveLaunchMethod -CallerElevated $true -BinaryPath $bin
        $r.Method       | Should -Be 'explorer-delegated'
        $r.FilePath     | Should -Not -Match 'GoogleDriveFS\.exe'   # the watchdog never launches the binary itself
        $r.FilePath     | Should -Match 'explorer\.exe'
        $r.ArgumentList | Should -Match $binEscaped                # the binary rides as the delegated argument
    }

    It 'a NON-elevated caller launches the binary directly with --startup_mode' {
        $bin = 'C:\Program Files\Google\Drive File Stream\128.0.0.0\GoogleDriveFS.exe'
        $r = Resolve-DriveLaunchMethod -CallerElevated $false -BinaryPath $bin
        $r.Method   | Should -Be 'direct'
        $r.FilePath | Should -Be $bin
        (@($r.ArgumentList) -join ' ') | Should -Match '--startup_mode'
    }

    It 'Test-CallerElevation answers a boolean without throwing (any host)' {
        { [bool](Test-CallerElevation) } | Should -Not -Throw
    }
}

Describe 'kill-abort (#4843 criterion 2: no relaunch beside a survivor)' {

    It 'Test-NoSurvivingInstance: survivors present -> relaunch NOT allowed' {
        Test-NoSurvivingInstance -SurvivingProcesses @([pscustomobject]@{ Id = 4242 }) | Should -BeFalse
    }

    It 'Test-NoSurvivingInstance: nothing survives -> relaunch allowed' {
        Test-NoSurvivingInstance -SurvivingProcesses $null | Should -BeTrue
        Test-NoSurvivingInstance -SurvivingProcesses @()    | Should -BeTrue
    }
}

Describe 'New-WatchdogInstanceMutex (#4843 criterion 3: one watchdog at a time)' {

    It 'a mutex destroyed with its last handle leaves NO ghost: the next run starts clean' -Skip:($env:OS -ne 'Windows_NT') {
        # The scheduler-kill shape (PT5M): the holder died without releasing,
        # every handle closed, the named object died with them. The next run
        # must acquire fresh -- a ghost lock would disable the watchdog forever.
        $name  = 'Global\gdfs-4843-ghost-' + [guid]::NewGuid().ToString('N')
        $first = New-WatchdogInstanceMutex -MutexName $name
        $first.Acquired | Should -BeTrue
        $first.Mutex.Dispose()   # death: handle closed WITHOUT ReleaseMutex
        $second = New-WatchdogInstanceMutex -MutexName $name
        $second.Acquired | Should -BeTrue
        $second.Mutex.Dispose()
    }

    It 'a mutex HELD by a live process blocks a second watchdog (cross-process)' -Skip:($env:OS -ne 'Windows_NT') {
        $name  = 'Global\gdfs-4843-held-' + [guid]::NewGuid().ToString('N')
        $first = New-WatchdogInstanceMutex -MutexName $name
        $first.Acquired | Should -BeTrue
        try {
            # A separate process, like the duplicated schtask exemplar: the
            # same-thread recursion escape must not apply.
            $job = Start-Job -ScriptBlock {
                param($LibPath, $MutexName)
                . $LibPath
                New-WatchdogInstanceMutex -MutexName $MutexName
            } -ArgumentList $script:libPath, $name
            $second = Receive-Job -Job $job -Wait -AutoRemoveJob
            $second.Acquired | Should -BeFalse
            $second.Note     | Should -Be 'held-by-live-instance'
        } finally {
            $first.Mutex.ReleaseMutex()
            $first.Mutex.Dispose()
        }
    }
}

Describe 'logon grace (#4843 criterion 4: no relaunch at session start)' {

    It 'logon 90 s ago, grace 600 s -> grace ACTIVE (the boot+50 s incident shape)' {
        Test-IsInLogonGrace -Now (Get-Date) -LogonTime ((Get-Date).AddSeconds(-90)) -GraceSeconds 600 | Should -BeTrue
    }

    It 'logon 30 min ago, grace 600 s -> no grace (a genuine outage is judged)' {
        Test-IsInLogonGrace -Now (Get-Date) -LogonTime ((Get-Date).AddMinutes(-30)) -GraceSeconds 600 | Should -BeFalse
    }

    It 'null logon time (headless host, no explorer) -> no grace' {
        Test-IsInLogonGrace -Now (Get-Date) -LogonTime $null -GraceSeconds 600 | Should -BeFalse
    }

    It 'grace 0 is the kill-switch: always judge' {
        Test-IsInLogonGrace -Now (Get-Date) -LogonTime ((Get-Date).AddSeconds(-5)) -GraceSeconds 0 | Should -BeFalse
    }
}

Describe 'relaunch + poll wiring (#4843)' {

    BeforeAll {
        $script:relaunchFn = [regex]::Match(
            $script:mainText,
            '(?s)function Invoke-RelaunchGDriveFS \{.*?\r?\n\}'
        )
        if (-not $script:relaunchFn.Success) { throw 'Invoke-RelaunchGDriveFS not found' }
    }

    It 'the relaunch resolves the launch method from the CALLER elevation and LOGS the path taken' {
        $script:relaunchFn.Value | Should -Match 'Test-CallerElevation'
        $script:relaunchFn.Value | Should -Match 'Resolve-DriveLaunchMethod'
        $script:relaunchFn.Value | Should -Match 'Relaunch path'
    }

    It 'the resolution precedes the rehearsal return: dry-run announces the non-elevated path (ai-01 proof)' {
        $resolveAt = $script:relaunchFn.Value.IndexOf('Resolve-DriveLaunchMethod')
        $dryAt     = $script:relaunchFn.Value.IndexOf("if (`$Mode -eq 'dry-run')")
        $resolveAt | Should -BeGreaterOrEqual 0
        $dryAt     | Should -BeGreaterOrEqual 0
        $resolveAt | Should -BeLessThan $dryAt
    }

    It 'the launch goes through the RESOLVED file path, never a bare Start-Process of the binary' {
        $script:relaunchFn.Value | Should -Match 'Start-Process -FilePath \$launch\.FilePath'
        $script:mainText        | Should -Not -Match 'Start-Process -FilePath \$BinaryPath'
    }

    It 'a failed kill ABORTS the relaunch: the "continuing with relaunch" defect string is gone' {
        $script:relaunchFn.Value | Should -Match 'Test-NoSurvivingInstance'
        $script:relaunchFn.Value | Should -Match 'relaunch-aborted-survivor-alive'
        $script:mainText         | Should -Not -Match 'continuing with relaunch'
    }

    It 'the body takes the single-instance mutex before the poll and exits on a held lock' {
        $script:mainText | Should -Match 'New-WatchdogInstanceMutex'
        $script:mainText | Should -Match 'Another watchdog instance holds the mutex'
        # The gate must sit BEFORE the mount sanitation: the first thing a
        # second instance does is log one line and exit.
        $mutexAt = $script:mainText.IndexOf('New-WatchdogInstanceMutex')
        $sanAt   = $script:mainText.IndexOf('# ---------- MountPath sanitation')
        $mutexAt | Should -BeGreaterOrEqual 0
        $mutexAt | Should -BeLessThan $sanAt
    }

    It 'the C0 branch consults the logon grace before triggering a relaunch' {
        $script:mainText | Should -Match 'Test-IsInLogonGrace'
        $script:mainText | Should -Match 'Get-InteractiveLogonTime'
        $script:mainText | Should -Match '\[int\]\$LogonGraceSeconds = 600'
    }
}
