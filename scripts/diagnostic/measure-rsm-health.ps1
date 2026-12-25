<#
.SYNOPSIS
    Measures this seat's RSM health and prints one [RSM-HEALTH] line (#4289, grain h-RSM).

.DESCRIPTION
    A seat whose RSM is struggling cannot report it through RSM, so the coordinator reads
    silence as health (user, 27/10: "quand RSM est en souffrance, tu ne vois rien"). This
    instrument makes the suffering readable from the seat itself, at every pre-flight.

    It measures five things:
      - the number of live RSM hosts on the machine;
      - the max private memory of a single host;
      - the [pg-resume] connection-timeout and (cloud-only?) events in today's RSM log;
      - the median [dashboard-pg] read latency;
      - whether the build this seat SERVES is the one origin/main carries (#2766 pt 7
        volet 2): build=FRESH/STALE/UNKNOWN, plus buildLag=<h> when a lag was measured.

    WARN never blocks (#3169 posture): exit 0 = OK, 2 = WARN, 1 = instrument error.
    The pre-flight relays the WARN, it does not stop the cycle.

    Thresholds (grain definition, comment 6447705634; the RAM and conn-timeout rules
    come from the #4388 review: po-2023 fell on TOTAL memory -- 24 hosts, 16.9 GB
    private, 0.7 GB free RAM -- which maxPrivMB alone never sees, and its 95 cold-pool
    timeouts were counted but never judged):
      - max private memory above -MaxPrivateMBThreshold (default 1536 MB);
      - at least -CloudOnlyPerHourThreshold (cloud-only?) events per observed hour
        (default 1);
      - at least -ConnTimeoutPerHourThreshold connection-timeout events per observed
        hour (default 5: po-2023 measured 95/18.1 h = 5.25/h, WARN; ai-01 0/h, OK);
      - free physical RAM under -FreeRamWarnPercent percent of total (default 10) OR
        under -FreeRamWarnFloorMB (default 4096 MB). Unknown RAM judges nothing.
      - build STALE: the served sha differs from the gitlink of origin/main AND main has
        carried that gitlink for strictly more than -BuildStaleHours (default 4). The
        clock is the LANDING of the gitlink on origin/main, not the age of the build: a
        seat serving exactly what main carries is FRESH however old its build is. Only
        STALE flips the verdict to WARN. UNKNOWN -- unreadable served sha (no
        build-current, no build-info.json, short form), unreadable gitlink or landing
        time, landing in the future, or a mismatch still inside the window -- is printed
        but judges nothing, so a worktree whose submodule is not populated never posts a
        fleet-wide WARN about something nobody can act on.

    Counting rule -- the log is NOT one-line-per-event. A single failure writes an event
    header (`[2026-10-27 00:28:59] [WARN] [pg-cold-pool-resume] ...`) followed by indented
    JSON detail lines that repeat the same words. A naive `grep -c "connection timeout"`
    double- and triple-counts (measured 27/10 on myia-po-2023: 298 raw lines, 95 events).
    Only lines that begin with `[` are counted, so one event costs one.

.NOTES
    The [RSM-HEALTH] line is written to stdout whatever the verdict; the exit status
    (0 OK, 2 WARN, 1 instrument error) carries the judgement.

    RSM_HEALTH_FREE_RAM_FLOOR_MB overrides -FreeRamWarnFloorMB for callers that pass no
    arguments -- the pre-flight among them. It exists so a forced WARN can be run end to
    end on a healthy seat (#4388 review r2); unset, the default applies.

    PS 5.1 compatible. ASCII only on purpose: a non-ASCII .ps1 without a UTF-8 BOM is
    decoded as cp1252 by 5.1 (ps51-parse-class.Tests.ps1).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts/diagnostic/measure-rsm-health.ps1
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts/diagnostic/measure-rsm-health.ps1 -Json
#>
[CmdletBinding()]
param(
    # RSM log files. Default: today's log under the RSM temp log directory.
    [string[]]$LogPath,

    # Local-time day used to pick the default log file (YYYYMMDD).
    [string]$DayStamp = (Get-Date).ToString('yyyyMMdd'),

    [double]$MaxPrivateMBThreshold = 1536,

    [double]$CloudOnlyPerHourThreshold = 1,

    [double]$ConnTimeoutPerHourThreshold = 5,

    [double]$FreeRamWarnPercent = 10,

    [double]$FreeRamWarnFloorMB = 4096,

    # #2766 pt 7 volet 2: the build served is compared with the gitlink of origin/main.
    # STALE only strictly beyond this window, so a bump merged minutes ago -- whose
    # rebuild is in flight on the seat -- is not reported as an illness.
    [double]$BuildStaleHours = 4,

    # Test seam for the served-build read (defaults to this repo's submodule path).
    # The default is resolved in the body, never here: Windows PowerShell 5.1 leaves
    # $PSScriptRoot EMPTY in a script's param defaults under -File, which is how the
    # pre-flight calls this script (measured 03/12: Join-Path on '' killed the run).
    [string]$RsmServerPath,

    # Machine-readable output instead of the [RSM-HEALTH] line.
    [switch]$Json,

    # #5141: the file that carries the memory streak (probes above the threshold, in
    # a row). Default resolved in the body: outputs/ is gitignored and local.
    # One run of this script = one probe, scheduled or not: launching it by hand
    # three times to inspect a spike advances the streak like three scheduled
    # probes, and the next [RSM-HEALTH] line reads maxPrivStreak=3. Use a throwaway
    # -MemoryStreakFile for a manual diagnostic that must not move the counter.
    [string]$MemoryStreakFile
)

$ErrorActionPreference = 'Stop'

if (-not $RsmServerPath) {
    $RsmServerPath = Join-Path (Join-Path $PSScriptRoot '..\..') 'mcps\internal\servers\roo-state-manager'
}

# Acceptance seam (#4388 review r2: "run a forced WARN end to end, e.g. a threshold
# override"). The pre-flight invokes this script with no arguments, so a forced WARN
# needs an override that survives that call: the environment is inherited by the
# child process. Unset, nothing changes; an explicit -FreeRamWarnFloorMB always wins.
if (-not $PSBoundParameters.ContainsKey('FreeRamWarnFloorMB') -and $env:RSM_HEALTH_FREE_RAM_FLOOR_MB) {
    $FreeRamWarnFloorMB = [double]$env:RSM_HEALTH_FREE_RAM_FLOOR_MB
}

# --- pure helpers -----------------------------------------------------------

function Get-MedianValue {
    param([double[]]$Values)

    if (-not $Values -or $Values.Count -eq 0) { return $null }
    $sorted = @($Values | Sort-Object)
    $count = $sorted.Count
    if ($count % 2 -eq 1) {
        return [double]$sorted[[int](($count - 1) / 2)]
    }
    $mid = $count / 2
    return [double](($sorted[$mid - 1] + $sorted[$mid]) / 2)
}

function Get-RsmLogMetrics {
    <#
        Counts events, not log lines (see .DESCRIPTION). Returns an object with
        CloudOnly, ConnectionTimeouts, PgLatencies and LogFiles. A missing log file is
        not an error: it means no RSM activity was logged today.

        -Since trims events older than the given instant. It exists because the host
        binds its log FILE at process start, not at midnight (see
        Get-DefaultRsmLogPaths): right after the day rolls over the file handed to us
        also holds the previous day, whose events must not land in this day's rate.
        Header stamps are UTC (logger derives them from toISOString; measured 01/11
        on po-2027: header read 00:12:20 while the local clock said 01:12:20), so
        headers are parsed as UTC and $Since must arrive as a UTC instant -- the main
        block converts its local midnight before calling. Comparing a local midnight
        to UTC fields silently drops the whole offset window each night (671 events
        thrown vs 146 kept, measured on the boundary file, po-2027 review r1).
    #>
    param([string[]]$Files, [datetime]$Since = [datetime]::MinValue)

    $cloudOnly = 0
    $connTimeouts = 0
    $latencies = New-Object System.Collections.Generic.List[double]
    $seen = 0
    $inv = [System.Globalization.CultureInfo]::InvariantCulture

    foreach ($file in @($Files)) {
        if (-not $file -or -not (Test-Path -LiteralPath $file)) { continue }
        $seen++
        foreach ($line in (Get-Content -LiteralPath $file -ErrorAction SilentlyContinue)) {
            # Event headers start with the timestamp bracket; JSON detail lines are indented.
            if ($line -notmatch '^\[') { continue }
            if ($Since -gt [datetime]::MinValue) {
                $stamp = [regex]::Match($line, '^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]')
                # An unparseable header is COUNTED, not dropped: hiding an event is the
                # failure this whole grain removes, and the counts here are dominated by
                # well-formed headers anyway.
                if ($stamp.Success) {
                    # AssumeUniversal+AdjustToUniversal: the header string is UTC, and
                    # the comparison below is between INSTANTS, not calendar fields.
                    $ts = [datetime]::ParseExact($stamp.Groups[1].Value, 'yyyy-MM-dd HH:mm:ss', $inv,
                        [System.Globalization.DateTimeStyles]::AssumeUniversal -bor
                        [System.Globalization.DateTimeStyles]::AdjustToUniversal)
                    if ($ts -lt $Since) { continue }
                }
            }
            if ($line -match 'cloud-only\?') { $cloudOnly++ }
            if ($line -match 'connection timeout') { $connTimeouts++ }
            if ($line -match '\[dashboard-pg\] dashboard served from PG in (\d+)ms') {
                $latencies.Add([double]$Matches[1])
            }
        }
    }

    return [pscustomobject]@{
        CloudOnly          = $cloudOnly
        ConnectionTimeouts = $connTimeouts
        PgLatencies        = @($latencies)
        LogFiles           = $seen
    }
}

# ---------- #5141: the memory streak ----------
# The max-memory WARN was an isolated observation: one probe above the threshold
# sounded the same as a seat that has been above it for an hour. The streak counts
# the probes that stayed above the threshold IN A ROW, and it rides the [RSM-HEALTH]
# line (maxPrivStreak=N) — that line is what the pre-flight posts as the alert.
#
# The state lives in a small JSON file under outputs/ (gitignored, local to the seat).
# A probe below the threshold resets the streak to zero: the count is about
# CONSECUTIVE probes, not about the seat's history.
function Update-MemoryStreak {
    param(
        [string]$Path,
        [bool]$Over,
        [double]$MaxMB = 0,
        [double]$ThresholdMB = 0,
        [datetime]$NowUtc = [datetime]::UtcNow
    )

    $streak = 0
    $prev = $null
    if ($Path -and (Test-Path -LiteralPath $Path)) {
        try { $prev = Get-Content -LiteralPath $Path -Raw -Encoding utf8 | ConvertFrom-Json } catch { $prev = $null }
    }
    if ($Over) {
        $streak = 1
        if ($null -ne $prev -and $prev.PSObject.Properties['streak']) { $streak = [int]$prev.streak + 1 }
    }

    $payload = [pscustomobject]@{
        streak       = $streak
        over         = [bool]$Over
        maxMB        = [int]$MaxMB
        thresholdMB  = [int]$ThresholdMB
        lastProbeUtc = $NowUtc.ToUniversalTime().ToString('o')
    }
    try {
        $dir = Split-Path $Path -Parent
        if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
        [System.IO.File]::WriteAllText($Path, ($payload | ConvertTo-Json -Depth 3), [System.Text.UTF8Encoding]::new($false))
    } catch {
        # The counter is an enrichment: a state file that cannot be written must not
        # turn the measurement into an instrument error.
    }
    return $streak
}

function Get-RsmHealthReport {
    <#
        Pure aggregation + verdict. Inputs are already-measured data so the Pester test
        can run on any OS without touching real processes or files.
    #>
    param(
        $Hosts,
        $LogMetrics,
        $RamMetrics,
        [double]$HoursObserved = 1,
        [double]$MaxPrivateMBThreshold = 1536,
        [double]$CloudOnlyPerHourThreshold = 1,
        [double]$ConnTimeoutPerHourThreshold = 5,
        [double]$FreeRamWarnPercent = 10,
        [double]$FreeRamWarnFloorMB = 4096,
        # #5141: how many probes in a row stayed above the memory threshold (0 = the
        # caller does not track it). It rides the reason and the line.
        [int]$MaxMemoryStreak = 0,
        $BuildFreshness
    )

    $hostList = @($Hosts | Where-Object { $_ -ne $null })
    $hostCount = $hostList.Count
    $maxPrivateMB = 0
    $totalPrivateMB = 0
    if ($hostCount -gt 0) {
        $maxPrivateMB = ($hostList | Measure-Object -Property PrivateMB -Maximum).Maximum
        # #4388: the sum, not the max, is what ate po-2023's RAM (24 modest hosts,
        # 16.9 GB together). Informational in the line; the WARN itself fires on
        # free RAM, which is the consequence a seat actually feels.
        $sumResult = ($hostList | Measure-Object -Property PrivateMB -Sum).Sum
        if ($null -ne $sumResult) { $totalPrivateMB = [double]$sumResult }
    }

    $cloudOnly = 0
    $connTimeouts = 0
    $pgLatencies = @()
    $logFiles = 0
    if ($LogMetrics) {
        $cloudOnly = [int]$LogMetrics.CloudOnly
        $connTimeouts = [int]$LogMetrics.ConnectionTimeouts
        $pgLatencies = @($LogMetrics.PgLatencies)
        $logFiles = [int]$LogMetrics.LogFiles
    }

    # Unknown RAM (non-Windows, CIM failure) stays null and judges nothing.
    $freeRamMB = $null
    $totalRamMB = $null
    if ($RamMetrics) {
        if ($null -ne $RamMetrics.FreeRamMB) { $freeRamMB = [double]$RamMetrics.FreeRamMB }
        if ($null -ne $RamMetrics.TotalRamMB) { $totalRamMB = [double]$RamMetrics.TotalRamMB }
    }

    $windowHours = $HoursObserved
    if (-not $windowHours -or $windowHours -le 0) { $windowHours = 1 }
    $cloudOnlyPerHour = [math]::Round($cloudOnly / $windowHours, 2)
    $connTimeoutPerHour = [math]::Round($connTimeouts / $windowHours, 2)

    # Reasons ride the same greppable line as Format-RsmHealthLine, so they owe the
    # same invariant-decimal contract: a French seat renders 5.25 as "5,25", which
    # breaks the key=value line the coordinator greps (caught by the #4388 tests
    # running under fr-FR; the cloud-only reason carried the same latent bug).
    $inv = [System.Globalization.CultureInfo]::InvariantCulture
    $reasons = @()
    if ($maxPrivateMB -gt $MaxPrivateMBThreshold) {
        # #5141: the count of CONSECUTIVE probes above the threshold rides the reason
        # (and the line): an isolated spike and a seat that never comes back down are
        # not the same thing, and the alert says which one it is. A report built
        # without the counter keeps the reason as it was.
        $streakTxt = if ($MaxMemoryStreak -gt 0) { ' ({0} consecutive probe(s))' -f $MaxMemoryStreak } else { '' }
        $reasons += ('max-memory: {0}MB > {1}MB{2}' -f [int]$maxPrivateMB, [int]$MaxPrivateMBThreshold, $streakTxt)
    }
    if ($cloudOnlyPerHour -ge $CloudOnlyPerHourThreshold) {
        $reasons += ('cloud-only: {0}/h >= {1}/h' -f `
            $cloudOnlyPerHour.ToString('0.##', $inv), $CloudOnlyPerHourThreshold.ToString('0.##', $inv))
    }
    if ($connTimeoutPerHour -ge $ConnTimeoutPerHourThreshold) {
        $reasons += ('conn-timeout: {0}/h >= {1}/h' -f `
            $connTimeoutPerHour.ToString('0.##', $inv), $ConnTimeoutPerHourThreshold.ToString('0.##', $inv))
    }
    if ($null -ne $freeRamMB -and $null -ne $totalRamMB -and $totalRamMB -gt 0) {
        $pctFree = [math]::Round(100 * $freeRamMB / $totalRamMB, 1)
        $underPercent = $freeRamMB -lt ($totalRamMB * $FreeRamWarnPercent / 100)
        $underFloor = $freeRamMB -lt $FreeRamWarnFloorMB
        if ($underPercent -or $underFloor) {
            $reasons += ('free-ram: {0}MB free of {1}MB ({2}%) -- under {3}% or {4}MB' -f `
                [int]$freeRamMB, [int]$totalRamMB, $pctFree.ToString('0.#', $inv), $FreeRamWarnPercent.ToString('0.#', $inv), [int]$FreeRamWarnFloorMB)
        }
    }

    # #2766 pt 7 volet 2: only STALE judges. UNKNOWN never flips the verdict -- an
    # unreadable build is reported as unreadable in the line, and an unpopulated
    # submodule must not post a fleet-wide WARN about a problem nobody can act on.
    if ($BuildFreshness -and $BuildFreshness.Verdict -eq 'STALE') {
        $reasons += $BuildFreshness.Reason
    }

    $verdict = if ($reasons.Count -gt 0) { 'WARN' } else { 'OK' }

    return [pscustomobject]@{
        HostCount                = $hostCount
        MaxPrivateMB             = [int]$maxPrivateMB
        TotalPrivateMB           = [int]$totalPrivateMB
        FreeRamMB                = $freeRamMB
        TotalRamMB               = $totalRamMB
        CloudOnly                = $cloudOnly
        CloudOnlyPerHour         = $cloudOnlyPerHour
        ConnectionTimeouts       = $connTimeouts
        ConnTimeoutPerHour       = $connTimeoutPerHour
        PgMedianMs               = Get-MedianValue -Values $pgLatencies
        PgSamples                = $pgLatencies.Count
        LogFiles                 = $logFiles
        WindowHours              = [math]::Round($windowHours, 1)
        ThresholdMaxPrivateMB    = $MaxPrivateMBThreshold
        ThresholdCloudOnlyPerH   = $CloudOnlyPerHourThreshold
        ThresholdConnTimeoutPerH = $ConnTimeoutPerHourThreshold
        ThresholdFreeRamPct      = $FreeRamWarnPercent
        ThresholdFreeRamFloorMB  = $FreeRamWarnFloorMB
        MaxMemoryStreak          = $MaxMemoryStreak
        BuildVerdict             = $(if ($BuildFreshness) { $BuildFreshness.Verdict } else { $null })
        BuildReason              = $(if ($BuildFreshness) { $BuildFreshness.Reason } else { $null })
        BuildLagHours            = $(if ($BuildFreshness) { $BuildFreshness.LagHours } else { $null })
        Verdict                  = $verdict
        Reasons                  = @($reasons)
    }
}

function Format-RsmHealthLine {
    param($Report)

    if (-not $Report) { return '[RSM-HEALTH] no report' }

    # Invariant culture: a French seat renders 139,5 with a comma, which breaks the
    # "one key=value line" contract the coordinator greps.
    $inv = [System.Globalization.CultureInfo]::InvariantCulture
    $median = 'n/a'
    if ($null -ne $Report.PgMedianMs) {
        # '0.##' keeps a fractional median (139.5) and drops the noise on an integer
        # one (139). Formatting with '0' would silently round 139.5 up to 140: a
        # measurement that moves without saying so.
        $median = ([double]$Report.PgMedianMs).ToString('0.##', $inv)
    }

    $freeRam = 'n/a'
    if ($null -ne $Report.FreeRamMB) {
        $freeRam = ([double]$Report.FreeRamMB).ToString('0.#', $inv)
    }

    # #2766 pt 7 volet 2: build=<verdict> rides the line only when a measurement was
    # handed in. A caller that dot-sources the functions and builds a report without it
    # keeps the earlier line byte for byte.
    $buildSegment = ''
    if ($Report.BuildVerdict) {
        $buildSegment = ' build=' + $Report.BuildVerdict
        if ($null -ne $Report.BuildLagHours) {
            $buildSegment += ' buildLag=' + ([double]$Report.BuildLagHours).ToString('0.##', $inv) + 'h'
        }
    }

    # #5141: the consecutive-probe counter rides the line (the alert the pre-flight
    # posts IS this line). Only when the caller tracked it — a report built without
    # the counter keeps the line byte for byte.
    $streakSegment = ''
    if ($Report.PSObject.Properties['MaxMemoryStreak'] -and [int]$Report.MaxMemoryStreak -gt 0) {
        $streakSegment = ' maxPrivStreak=' + [int]$Report.MaxMemoryStreak
    }

    $line = '[RSM-HEALTH] hosts={0} maxPrivMB={1} totalPrivMB={2} freeRamMB={3} cloudOnly={4} connTimeout={5} pgMedianMs={6} pgSamples={7} window={8}h{9} verdict={10}' -f `
        $Report.HostCount, $Report.MaxPrivateMB, $Report.TotalPrivateMB, $freeRam, $Report.CloudOnly, $Report.ConnectionTimeouts,
        $median, $Report.PgSamples, ([double]$Report.WindowHours).ToString('0.0', $inv), ($buildSegment + $streakSegment), $Report.Verdict

    if ($Report.Reasons -and $Report.Reasons.Count -gt 0) {
        $line += ' (' + ($Report.Reasons -join '; ') + ')'
    }
    return $line
}

function ConvertTo-UtcInstant {
    # A DateTime compared as an INSTANT, whatever its Kind. PS 5.1 has no -AsUTC, and a
    # literal '[datetime]"...Z"' parses with Kind=Local: comparing raw values would
    # silently mix zones on a UTC+ seat (same family as the #4289 day-boundary bug).
    param([datetime]$Value)
    if ($Value.Kind -eq [System.DateTimeKind]::Local) { return $Value.ToUniversalTime() }
    return [datetime]::SpecifyKind($Value, [System.DateTimeKind]::Utc)
}

function Get-Sha40 {
    # Normalizes a sha to 40 lowercase hex chars, or $null when it is not one. build-info
    # writes the full sha; a short form (7/8/16) must be REFUSED, never padded: a
    # comparison on a prefix would call two different commits equal.
    param([string]$Value)
    if ([string]::IsNullOrWhiteSpace($Value)) { return $null }
    $v = $Value.Trim().ToLowerInvariant()
    if ($v -notmatch '^[0-9a-f]{40}$') { return $null }
    return $v
}

function Get-BuildFreshnessVerdict {
    <#
        #2766 pt 7 volet 2 -- is the build this seat SERVES the one origin/main carries?

          FRESH   = served sha equals the gitlink of origin/main, compared on 40 chars;
          STALE   = the shas differ AND origin/main has carried its gitlink for strictly
                    more than -StaleHours (default 4). The clock is the LANDING of the
                    gitlink on origin/main, not the age of the build: a seat that serves
                    exactly what main carries is fresh however old that build is, and a
                    seat that has not rebuilt yet is not ill while the rebuild is expected;
          UNKNOWN = anything that cannot be judged: served sha unreadable (no
                    build-current, no build-info.json, short form), gitlink unreadable,
                    landing time unreadable, or a clock that puts the landing in the
                    future. Also the state of a sha mismatch INSIDE the window: measured,
                    nothing to act on yet, but never read as FRESH -- the failure this
                    grain removes is a seat reporting itself deployed when it is not.

        Unknown never reads as FRESH. Pure on its inputs, so every boundary (exactly 4 h,
        a shared 8-char prefix, Kind of the instants) is assertable without a submodule.
    #>
    param(
        [string]$ServedSha,
        [string]$GitlinkSha,
        # UTC instant at which origin/main started carrying $GitlinkSha; $null if unreadable.
        [object]$GitlinkSince = $null,
        [datetime]$Now,
        [double]$StaleHours = 4
    )

    $result = {
        param([string]$Verdict, [string]$Reason, $LagHours = $null)
        [pscustomobject]@{
            Verdict    = $Verdict
            Reason     = $Reason
            ServedSha  = $served
            GitlinkSha = $link
            LagHours   = $LagHours
        }
    }

    $served = Get-Sha40 -Value $ServedSha
    $link = Get-Sha40 -Value $GitlinkSha

    if (-not $served) { return (& $result 'UNKNOWN' 'build-unknown: served sha unreadable (no build-current / build-info.json, or not a 40-char sha)') }
    if (-not $link) { return (& $result 'UNKNOWN' 'build-unknown: origin/main gitlink unreadable') }

    $nowUtc = ConvertTo-UtcInstant -Value $Now
    if ($served -eq $link) { return (& $result 'FRESH' 'build=fresh: served sha = origin/main gitlink') }

    if ($null -eq $GitlinkSince) {
        return (& $result 'UNKNOWN' 'build-unknown: sha mismatch, landing time of the gitlink on origin/main unreadable')
    }
    $lagHours = [math]::Round(($nowUtc - (ConvertTo-UtcInstant -Value ([datetime]$GitlinkSince))).TotalHours, 2)
    if ($lagHours -lt 0) {
        return (& $result 'UNKNOWN' ('build-unknown: sha mismatch, gitlink landing {0} is after now' -f $GitlinkSince) $lagHours)
    }
    if ($lagHours -gt $StaleHours) {
        return (& $result 'STALE' ('build-stale: served {0} != origin/main {1} for {2}h (limit {3}h)' -f `
            $served.Substring(0, 8), $link.Substring(0, 8), $lagHours.ToString('0.##', [System.Globalization.CultureInfo]::InvariantCulture), `
            $StaleHours.ToString('0.##', [System.Globalization.CultureInfo]::InvariantCulture)) $lagHours)
    }
    return (& $result 'UNKNOWN' ('build-lagging: served {0} != origin/main {1} for {2}h, inside the {3}h window' -f `
        $served.Substring(0, 8), $link.Substring(0, 8), $lagHours.ToString('0.##', [System.Globalization.CultureInfo]::InvariantCulture), `
        $StaleHours.ToString('0.##', [System.Globalization.CultureInfo]::InvariantCulture)) $lagHours)
}

function Get-RsmBuildFreshness {
    <#
        Impure side, never throws: reads what the seat SERVES and what origin/main
        carries, and hands both to the pure verdict. Any unreadable input is carried as
        $null, so a broken seat still gets its [RSM-HEALTH] line with build=UNKNOWN --
        an exception here would turn the whole line into an instrument error (exit 1)
        and hide the memory/timeout measurements taken next to it.

        SERVED = build-current -> build-<16hex>/build-info.json (the vintage layout of
        ensure-build-fresh.ps1), legacy build/build-info.json as the only fallback.
    #>
    param(
        [string]$ServerPath,
        # Path of the PARENT checkout whose origin/main is the reference.
        [string]$RepoRoot = (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent),
        [datetime]$Now = [datetime]::MinValue,
        [double]$StaleHours = 4
    )

    $served = $null
    $link = $null
    $since = $null
    try {
        $infoPath = $null
        $marker = Join-Path $ServerPath 'build-current'
        if (Test-Path -LiteralPath $marker -PathType Leaf) {
            $vintage = ([string](Get-Content -LiteralPath $marker -TotalCount 1)).Trim()
            # Vintage pattern of ensure-build-fresh.ps1: a stray value must not become a path.
            if ($vintage -match '^build-[0-9a-f]{16}$') {
                $candidate = Join-Path (Join-Path $ServerPath $vintage) 'build-info.json'
                if (Test-Path -LiteralPath $candidate -PathType Leaf) { $infoPath = $candidate }
            }
        }
        if (-not $infoPath) {
            $legacy = Join-Path (Join-Path $ServerPath 'build') 'build-info.json'
            if (Test-Path -LiteralPath $legacy -PathType Leaf) { $infoPath = $legacy }
        }
        if ($infoPath) {
            $meta = Get-Content -LiteralPath $infoPath -Raw | ConvertFrom-Json
            if ($meta -and $meta.sha) { $served = [string]$meta.sha }
        }
    } catch { $served = $null }

    try {
        if (Test-Path -LiteralPath (Join-Path $RepoRoot '.git')) {
            $gitlinkOut = & git -C $RepoRoot rev-parse --verify --quiet 'origin/main:mcps/internal' 2>$null
            if ($LASTEXITCODE -eq 0 -and $gitlinkOut) { $link = ([string](@($gitlinkOut)[-1])).Trim() }
            # Landing time: the commit on origin/main that last changed the gitlink, i.e.
            # the instant main started carrying the value compared above.
            $whenOut = & git -C $RepoRoot log -1 '--format=%cI' origin/main -- mcps/internal 2>$null
            if ($LASTEXITCODE -eq 0 -and $whenOut) {
                $parsed = [datetimeoffset]::MinValue
                if ([datetimeoffset]::TryParse(([string](@($whenOut)[-1])).Trim(), [System.Globalization.CultureInfo]::InvariantCulture,
                        [System.Globalization.DateTimeStyles]::None, [ref]$parsed)) { $since = $parsed.UtcDateTime }
            }
        }
    } catch { $link = $null; $since = $null }

    if ($Now -eq [datetime]::MinValue) { $Now = [datetime]::UtcNow }
    return (Get-BuildFreshnessVerdict -ServedSha $served -GitlinkSha $link -GitlinkSince $since -Now $Now -StaleHours $StaleHours)
}

# --- impure measurement -----------------------------------------------------

function Get-RsmHostMetrics {
    <#
        Live RSM hosts: node processes whose command line mentions roo-state-manager.
        Private memory (not working set) is the number that matters for the hourly sweep
        cost: each host hydrates its own copy of the skeleton cache.
    #>
    $metrics = @()
    $candidates = @()
    try {
        $candidates = @(Get-CimInstance Win32_Process -Filter "Name='node.exe'" -ErrorAction Stop |
            Where-Object { $_.CommandLine -and $_.CommandLine -match 'roo-state-manager' })
    } catch {
        # Get-CimInstance is Windows-only; on another OS the host count is simply unknown
        # (0) and the rest of the line still stands.
        return $metrics
    }

    foreach ($proc in $candidates) {
        $procId = [int]$proc.ProcessId
        $privateMB = 0
        $gp = Get-Process -Id $procId -ErrorAction SilentlyContinue
        if ($gp) {
            try { $privateMB = [int][math]::Round($gp.PrivateMemorySize64 / 1MB, 0) } catch { $privateMB = 0 }
            $gp.Dispose()
        }
        $metrics += [pscustomobject]@{ ProcessId = $procId; PrivateMB = $privateMB }
    }
    return $metrics
}

function Get-RamMetrics {
    <#
        Free and total physical RAM in MB. The free-ram verdict is what caught po-2023
        (0.7 GB free) while maxPrivMB stayed blind to it: the seats that suffer are the
        ones whose TOTAL host memory ate the machine, with no single fat host.
        Non-Windows / CIM failure returns null fields: unknown RAM judges nothing.
    #>
    $freeKB = $null
    $totalKB = $null
    try {
        $os = Get-CimInstance Win32_OperatingSystem -ErrorAction Stop
        $freeKB = $os.FreePhysicalMemory
        $totalKB = $os.TotalVisibleMemorySize
    } catch {
        return [pscustomobject]@{ FreeRamMB = $null; TotalRamMB = $null }
    }
    $freeMB = $null
    $totalMB = $null
    if ($null -ne $freeKB) { $freeMB = [math]::Round([double]$freeKB / 1024, 0) }
    if ($null -ne $totalKB) { $totalMB = [math]::Round([double]$totalKB / 1024, 0) }
    return [pscustomobject]@{ FreeRamMB = $freeMB; TotalRamMB = $totalMB }
}

function Get-DefaultRsmLogPaths {
    param(
        [string]$DayStamp,
        # Test seam: the Pester suite points this at $TestDrive so no test depends on
        # whatever the CI machine happens to have under its temp directory.
        [string]$LogDir = (Join-Path ([System.IO.Path]::GetTempPath()) 'roo-state-manager-logs')
    )

    # Stamps to read: the local day, plus the day of the newest existing file. The
    # two differ for two measured reasons:
    #  (a) day boundary (#4289): the host binds its log FILE when the PROCESS starts,
    #      not when the day changes. Just after local midnight the live host keeps
    #      appending to yesterday's name and today's does not exist yet -- so the
    #      instrument read nothing and printed pgSamples=0 window=1.0h verdict=OK.
    #      Measured 2026-11-01 01:00 local: roosync-20261101.log absent,
    #      roosync-20261031.log 4.28 MB and still growing, already carrying
    #      [2026-11-01 ...] events;
    #  (b) the stamp inside the FILENAME is UTC-dated (logger builds it from
    #      toISOString) while $DayStamp is local, so a UTC+ seat early in its local
    #      day has a "yesterday"-stamped name on the file that is actually current.
    # This UTC-vs-local split is deliberate -- it is WHY the caller trims with
    # -Since instead of trusting the filename. Do not "simplify" it away (po-2024
    # review r1, nit 4).
    $stamps = @($DayStamp)
    $newest = Get-ChildItem -LiteralPath $LogDir -Filter 'roosync-*.log' -ErrorAction SilentlyContinue |
        Sort-Object -Property LastWriteTime -Descending |
        Select-Object -First 1
    if ($newest) {
        $m = [regex]::Match($newest.Name, '^roosync-(\d{8})')
        if ($m.Success -and ($stamps -notcontains $m.Groups[1].Value)) { $stamps += $m.Groups[1].Value }
    }

    # Size rotation (logger.ts rotateLog, maxFileSize 10 MB): a busy day does NOT fit
    # in one file. The canonical keeps its name and frozen tail; rotation continues
    # in roosync-<stamp>-2.log, -3.log, ... (44 chunks measured on po-2024, 31/10).
    # Reading only the newest chunk silently undercounts (measured through this
    # seam: 1 of 3 post-midnight events -- po-2024 review r1, trou A); -Since trims
    # whatever extra we read, so reading every chunk is safe. The chunk regex also
    # refuses non-day names (roosync-migration.log) and non-numeric suffixes
    # (roosync-20261031-migration.log), which a bare newest-file fallback would take.
    $allLogs = @(Get-ChildItem -LiteralPath $LogDir -Filter 'roosync-*.log' -ErrorAction SilentlyContinue)
    $resolved = @()
    foreach ($s in $stamps) {
        $chunkRe = ('^roosync-{0}(\.log|-\d+\.log)$' -f [regex]::Escape($s))
        foreach ($f in ($allLogs | Where-Object { $_.Name -match $chunkRe })) {
            # Deduplicate by RESOLVED path, not raw string: entries must never repeat
            # a file (each event would count twice), and a seam -LogDir with a
            # trailing separator or different case makes Join-Path and FullName
            # disagree (po-2024 review r1, nit 1).
            $rp = [System.IO.Path]::GetFullPath($f.FullName)
            if ($resolved -notcontains $rp) { $resolved += $rp }
        }
    }
    return $resolved
}

function Resolve-RsmLogPlan {
    <#
        Decides WHICH files to read and WHERE to trim, as one pure decision. This lives
        in a function rather than inline in main for one reason: a mutant that drops the
        trim (keeping the boundary fallback but counting 24 h of the previous day in a
        one-hour rate) is otherwise unreachable by a test, since Pester dot-sources the
        script and never runs its main block.

        $Midnight must arrive as a UTC instant (log headers are UTC, see
        Get-RsmLogMetrics): the main block converts its local midnight before calling.
        Passing a bare local DateTime re-introduces the fields-vs-instants comparison
        the r1 review caught -- on a UTC+ seat, everything between local midnight and
        UTC midnight is then thrown out of the count each night.
    #>
    param(
        [string[]]$LogPath,
        [string]$DayStamp,
        [datetime]$Midnight,
        [string]$LogDir
    )

    if ($LogPath -and $LogPath.Count -gt 0 -and $LogPath[0]) {
        # An explicit -LogPath is a deliberate read (post-mortem on an old log): no
        # time filter, exactly the pre-#4289 semantics.
        return [pscustomobject]@{ Files = @($LogPath); Since = [datetime]::MinValue }
    }

    $files = if ($LogDir) {
        @(Get-DefaultRsmLogPaths -DayStamp $DayStamp -LogDir $LogDir)
    } else {
        @(Get-DefaultRsmLogPaths -DayStamp $DayStamp)
    }
    return [pscustomobject]@{ Files = $files; Since = $Midnight }
}

# --- main -------------------------------------------------------------------

# Dot-sourced by the Pester test: expose the functions, run nothing.
if ($MyInvocation.InvocationName -ne '.') {
    try {
        $now = Get-Date
        $midnight = $now.Date
        $hoursObserved = ($now - $midnight).TotalHours
        if ($hoursObserved -lt 1) { $hoursObserved = 1 }

        # One decision point: which files, and where to trim. See Resolve-RsmLogPlan.
        # Midnight converts to UTC HERE: header stamps are UTC, so the trim compares
        # instants. $HoursObserved stays a duration (now - local midnight), which is
        # timezone-independent and matches the wall clock the operator lives in.
        $plan = Resolve-RsmLogPlan -LogPath $LogPath -DayStamp $DayStamp -Midnight ($midnight.ToUniversalTime())

        # #5141: the memory streak is measured BEFORE the report (the report writes
        # the count into the reason and the line). One run of this script = one probe.
        $hostMetrics = Get-RsmHostMetrics
        $maxPrivMB = 0
        if (@($hostMetrics).Count -gt 0) {
            $maxMeasured = ($hostMetrics | Measure-Object -Property PrivateMB -Maximum).Maximum
            if ($null -ne $maxMeasured) { $maxPrivMB = [double]$maxMeasured }
        }
        if ([string]::IsNullOrEmpty($MemoryStreakFile)) {
            $MemoryStreakFile = Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) 'outputs\rsm-health\memory-streak.json'
        }
        $memoryStreak = Update-MemoryStreak -Path $MemoryStreakFile -Over ($maxPrivMB -gt $MaxPrivateMBThreshold) `
            -MaxMB $maxPrivMB -ThresholdMB $MaxPrivateMBThreshold

        $report = Get-RsmHealthReport `
            -Hosts $hostMetrics `
            -LogMetrics (Get-RsmLogMetrics -Files $plan.Files -Since $plan.Since) `
            -RamMetrics (Get-RamMetrics) `
            -HoursObserved $hoursObserved `
            -MaxPrivateMBThreshold $MaxPrivateMBThreshold `
            -MaxMemoryStreak $memoryStreak `
            -CloudOnlyPerHourThreshold $CloudOnlyPerHourThreshold `
            -ConnTimeoutPerHourThreshold $ConnTimeoutPerHourThreshold `
            -FreeRamWarnPercent $FreeRamWarnPercent `
            -FreeRamWarnFloorMB $FreeRamWarnFloorMB `
            -BuildFreshness (Get-RsmBuildFreshness -ServerPath $RsmServerPath -RepoRoot (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) -StaleHours $BuildStaleHours)

        if ($Json) {
            $report | ConvertTo-Json -Depth 4
        } else {
            $line = Format-RsmHealthLine -Report $report
            # The line goes to STDOUT whatever the verdict (#4388 review r2, CRITICAL 1).
            # A WARN written with Write-Warning lands on the warning stream with a
            # localized host prefix ("AVERTISSEMENT : ") and wraps, so the pre-flight's
            # anchored '^\[RSM-HEALTH\]' capture never matches it and posts a false
            # "instrument error" instead of the measurements -- the one case this grain
            # exists for. The exit status carries the verdict; the line carries the data.
            Write-Output $line
        }

        if ($report.Verdict -eq 'WARN') { exit 2 }
        exit 0
    } catch {
        $detail = if ($_.Exception) { $_.Exception.Message } else { $_.ToString() }
        Write-Error ('[RSM-HEALTH] instrument error: {0}' -f $detail)
        exit 1
    }
}
