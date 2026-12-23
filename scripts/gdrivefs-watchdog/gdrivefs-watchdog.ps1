<#
.SYNOPSIS
    Watchdog for GoogleDriveFS.exe (silent-exit #2875 + hung-process #2933 + cooldown C2).

.DESCRIPTION
    GoogleDriveFS.exe dies silently with NO auto-restart: the HKCU Run entry
    fires only at interactive logon, not after a crash. When it dies, the host
    loses 2-way comm with the RooSync fleet (dashboard reads/writes hit local
    disk only, MCP roosync_dashboard returns "success" while nothing syncs),
    and the fleet reports the host "dead/non-responsive" for hours/days.

    This watchdog polls every ~15 min via scheduled task:
      C0 (silent-exit) : is GoogleDriveFS.exe running? If not → relaunch.
      C1 (hung-process): if it IS running, can the configured DriveFS mount serve
                          a bounded metadata request AND a bounded content
                          enumeration? Timeout/error → relaunch. Enabled by
                          default; succeeds even when DriveFS is idle. The stat
                          stage alone misses the content-hang class (stat OK,
                          every read wedged — incident 2026-09-05), hence the
                          second stage.
      C2 (cooldown)    : after N consecutive relaunch failures, suppress further
                          attempts for a cooldown window and emit an Error-level
                          alert. Re-arms on next successful detection.

    #3678 survivor channel: the C2 escalation alert ALSO goes out as a GitHub
    issue via the gh API (independent of the dead G: mount — it survives the
    outage it reports), with a bounded re-alert cadence while the outage
    persists. A companion 1-min fast-poll task is armed for a short window
    after escalation to shorten the fleet's blind time.

    Designed to run as a short-lived scheduled task every ~15 min.

    Limitation: if the account token was dropped (not just the process), a clean
    relaunch may require a one-time interactive re-auth (WebView2 prompt). The
    watchdog restores the process; the common case (process dead, token still
    cached) restores comm. Persistent auth loss still needs the user.

.PARAMETER Mode
    'poll' (default): run one shot and exit (relaunches if dead/hung).
    'dry-run': probe only, never relaunch, never touch state file.

.PARAMETER LogDir
    Directory for logs and state file. Default: <repo-root>\outputs\gdrivefs-watchdog

.PARAMETER LogRetentionDays
    Log files older than this are pruned each run. Default: 14.

.PARAMETER MountPath
    C1 — DriveFS mount to probe. Default: G:\.

.PARAMETER MountProbeTimeoutSeconds
    C1 — Maximum seconds allowed per mount probe stage (stat, then enumeration).
    Default: 5. 0 disables C1 for recovery or hosts without a mounted drive.

.PARAMETER MaxConsecutiveFailures
    C2 — After this many consecutive relaunch failures without recovery, enter
    cooldown. Default: 3.

.PARAMETER CooldownHours
    C2 — Hours to suppress further relaunch attempts after the failure threshold.
    Default: 24.

.PARAMETER StartupGraceSeconds
    Guard (#3466) — never kill an instance younger than this. Derived from the
    observed GoogleDriveFS mount init time (~11-20 min on ai-01, 2026-09-05).
    An instance still inside this window when the C1 probe fails is a relaunch
    mid-init, not a genuine hang; the watchdog leaves it alone and defers its
    verdict. The post-relaunch verification window is this factor, not a fixed
    90s constant. Default: 1200 (20 min).

.PARAMETER AlertGitHubRepo
    #3678 survivor channel — GitHub repo ('owner/name') where escalation alerts
    are posted as issues labeled 'gdrivefs-watchdog-alert'. The channel is
    deliberately independent of GDrive (gh talks to api.github.com directly),
    so it survives the very outage it reports. Empty string disables remote
    alerting (local sinks remain). Default: 'jsboige/roo-extensions'.

.PARAMETER AlertMinIntervalHours
    #3678 — minimum hours between two GitHub alert issues from this host
    (anti-spam ceiling: ~4 issues / 24 h under a continuous outage). Default: 6.

.PARAMETER CooldownSkipAlertThreshold
    #3678 — number of consecutive cooldown-skips before the survivor channel
    re-alerts (the escalation alert already fired once when cooldown engaged;
    skips signal the outage PERSISTS). Default: 2.

.PARAMETER FastPollWindowMinutes
    #3678 — minutes of 1-min fast polling after a C2 escalation (companion
    task GDriveFS-Watchdog-FastPoll, armed/disarmed dynamically). Default: 10.

.PARAMETER FastPollTaskName
    #3678 — name of the companion fast-poll scheduled task (must match the
    installer's registration). Default: 'GDriveFS-Watchdog-FastPoll'.

.PARAMETER FastPoll
    #3678 — switch appended by the companion fast-poll task invocation. Marks
    this run as eligible for the early-exit guard when the fast-poll window has
    expired (disarms the companion task, exits before any probe).

.PARAMETER ConfirmKillProbeSeconds
    #4508 — seconds allowed to the SECOND, longer mount probe that must confirm
    a C1 failure before a LIVE instance is killed. A single 5 s stat timeout
    under the nightly maintenance load means busy, not wedged (03/11: the kill
    turned a slow minute into a 20-minute outage). A confirm probe that
    recovers logs 'busy-recovered' and kills nothing. Default 30.
    KILL-SWITCH: 0 restores the pre-#4508 single-probe kill.

.PARAMETER SkipWriteVerify
    #4508 — KILL-SWITCH restoring the pre-#4508 event semantics: 'repaired'
    (event 1000) is emitted the moment Start-Process returns, without the deep
    sentinel write. Default OFF: repaired requires a verified write (event 1000),
    and the intermediate states carry distinct events (1001 relaunch-issued,
    1002 write-pending).

.PARAMETER WriteProbeDir
    #4508 — deep folder on the mount where the sentinel write/read/delete runs.
    Default: <ROOSYNC_SHARED_PATH>\gdrivefs-watchdog (fleet canonical env),
    falling back to <MountPath>\gdrivefs-watchdog-writeprobe.

.PARAMETER LogonGraceSeconds
    #4843 — a Drive absent in the first minutes after an interactive logon is
    Drive's HKCU Run auto-start still pending, not an outage (elevated relaunch
    measured 50 s after boot on ai-01, 20/11). C0 (process absent) is not judged
    — no relaunch — until the session is older than this window. The exit code
    also stays 0 inside the window. Default 600.
    KILL-SWITCH: 0 judges C0 from the first poll after logon.

.EXAMPLE
    .\gdrivefs-watchdog.ps1
    .\gdrivefs-watchdog.ps1 -Mode dry-run
    .\gdrivefs-watchdog.ps1 -LogDir D:\tmp\gdrivefs-watchdog
#>

param(
    [ValidateSet('poll','dry-run')]
    [string]$Mode = 'poll',
    [string]$LogDir,
    [int]$LogRetentionDays = 14,
    [string]$MountPath = 'G:\',
    [ValidateRange(0, 60)]
    [int]$MountProbeTimeoutSeconds = 5,
    [int]$MaxConsecutiveFailures = 3,
    [int]$CooldownHours = 24,
    [ValidateRange(0, 86400)]
    [int]$StartupGraceSeconds = 1200,
    # #4843 (ai-01, 20/11): no C0 relaunch while the interactive session
    # itself is younger than this window (Drive auto-start pending).
    [ValidateRange(0, 86400)]
    [int]$LogonGraceSeconds = 600,
    [string]$AlertGitHubRepo = 'jsboige/roo-extensions',
    [ValidateRange(0, 168)]
    [int]$AlertMinIntervalHours = 6,
    [ValidateRange(1, 50)]
    [int]$CooldownSkipAlertThreshold = 2,
    [ValidateRange(1, 120)]
    [int]$FastPollWindowMinutes = 10,
    [string]$FastPollTaskName = 'GDriveFS-Watchdog-FastPoll',
    [switch]$FastPoll,
    [ValidateRange(0, 300)]
    [int]$ConfirmKillProbeSeconds = 30,
    [switch]$SkipWriteVerify,
    [string]$WriteProbeDir = '',
    # #4508 follow-up (ai-01, 03/11): bound the deep-write probe and let a
    # persistent write-pending reach the survivor channel.
    [ValidateRange(0, 300)]
    [int]$WriteProbeTimeoutSeconds = 45,
    [ValidateRange(0, 50)]
    [int]$WritePendingEscalationPolls = 3
)

$ErrorActionPreference = 'Continue'
$script:repairs = @()
$script:alerts  = @()
# #4508 states: relaunch-issued (process restart requested, write verdict
# pending) and write-pending (mount serves stat/enum but refused the deep
# sentinel write) are distinct from repaired -- see the summary section.
$script:relaunchIssued = $false
$script:writePending   = $null

# ---------- paths ----------
$scriptDir = Split-Path $MyInvocation.MyCommand.Path -Parent
# Repo root = two levels above scripts/gdrivefs-watchdog/.
$repoRoot  = Split-Path (Split-Path $scriptDir -Parent) -Parent
if (-not $LogDir) { $LogDir = Join-Path $repoRoot 'outputs\gdrivefs-watchdog' }

# ---------- #4508 lib: kill confirmation + write-verified repair ----------
. (Join-Path $scriptDir 'gdrivefs-watchdog.lib.ps1')

if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}
$logFile  = Join-Path $LogDir ("watchdog-{0}.log" -f (Get-Date -Format 'yyyyMMdd'))
$stateFile = Join-Path $LogDir 'watchdog-state.json'

# ---------- own CPU priority (#5634) ----------
# Task Scheduler starts a task at priority 7 unless told otherwise: this process
# and its probe jobs then run BelowNormal. Measured on ai-01 (23/12, CPU at
# 100 %): an EMPTY job takes 3.3 to 14.2 s to start BelowNormal, 0.6 to 1.2 s
# Normal. The 5 s probe was timing its own wait for a CPU, and a Drive that was
# serving reads was killed. Raised here, not only in the installer: it needs no
# elevation, so every seat gets it at its next pull.
try {
    $self = [System.Diagnostics.Process]::GetCurrentProcess()
    if ("$($self.PriorityClass)" -in @('BelowNormal', 'Idle')) { $self.PriorityClass = 'Normal' }
} catch { }

# ---------- logging ----------
function Write-Log {
    param([string]$Level, [string]$Message)
    $ts = Get-Date -Format 'yyyy-MM-ddTHH:mm:sszzz'
    $line = "{0} [{1,-5}] {2}" -f $ts, $Level, $Message
    Add-Content -Path $logFile -Value $line -Encoding utf8
    Write-Host $line
}

# ---------- single-instance gate (#4843 criterion 3) ----------
# PT5M (ExecutionTimeLimit) kills wscript but leaves its pwsh child alive:
# IgnoreNew stops protecting and three watchdogs polled in the same second
# (ai-01, 20/11 07:24-12:15Z). The first thing a second LIVE instance does is
# log one line and leave. The named mutex dies with its last handle, so a
# scheduler-killed holder never leaves a ghost lock.
$script:watchdogMutex = New-WatchdogInstanceMutex -MutexName 'Global\gdrivefs-watchdog'
if (-not $script:watchdogMutex.Acquired) {
    Write-Log 'INFO' "Another watchdog instance holds the mutex ($($script:watchdogMutex.Note)) — exiting without probing."
    exit 0
}

# ---------- MountPath sanitation (argv corruption guard, #3979) ----------
# A task action value ending in a backslash (`-MountPath "G:\"`) has its closing
# quote escaped under the Windows argv convention, so the REST of the command
# line merges into the value. Live on po-2026 (17/09 -> 01/10/2026, #3979) the
# body received 'G:" -MountProbeTimeoutSeconds 5': the C1 probe failed on every
# poll and the watchdog killed a HEALTHY GDriveFS every ~30 min for 14 days,
# then alerted "outage persists" off a cooldown-skip loop. The installer has
# doubled the trailing backslash since #3690; this guard keeps the body safe
# from task actions rewritten outside the installer (migration repoints,
# manual `schtasks /change`) by recovering the prefix before the embedded quote.
if ($MountPath.Contains('"')) {
    $rawMountArg = $MountPath
    $MountPath = ($MountPath -split '"', 2)[0]
    if ([string]::IsNullOrWhiteSpace($MountPath)) { $MountPath = 'G:\' }
    elseif ($MountPath -match '^[A-Za-z]:$') { $MountPath += '\' }
    Write-Log 'WARN' "MountPath argv-corrupted (embedded quote) — sanitized '$rawMountArg' -> '$MountPath'. The task action should double its trailing backslash (installer >= #3690 does)."
}

# ---------- write-probe folder (#4508) ----------
# Deep BY CONSTRUCTION: the sentinel must exercise the write path that stays
# refused 15-20 min after a relaunch while the mount root already serves
# stat/enum (measured 03/11: C1 green at 03:18:28, deep write refused at
# 03:23:05). The RooSync shared-state tree is several levels below the mount
# root -- exactly that depth. ROOSYNC_SHARED_PATH is the fleet canonical env
# (RSM config + scripts/common); without it, a probe dir directly under the
# mount is the fallback (shallow, but still a real write).
# BOTH joins must stay LEXICAL: this section is dot-sourced by
# test-gdrivefs-watchdog.ps1 with drive-letter fixtures, and Join-Path
# validates the drive on pwsh/Linux ("Cannot find drive 'G'") -- on PS 5.1
# it throws DriveNotFoundException on a missing drive (measured ai-01 03/11:
# Join-Path 'Q:\Mon Drive\x' 'y') -- and the CI scheduling-harness job runs
# on ubuntu.
if (-not $WriteProbeDir) {
    if ($env:ROOSYNC_SHARED_PATH) {
        $WriteProbeDir = "$($env:ROOSYNC_SHARED_PATH -replace '[\\/]+$', '')\gdrivefs-watchdog"
    } else {
        $WriteProbeDir = "$($MountPath -replace '[\\/]+$', '')\gdrivefs-watchdog-writeprobe"
    }
}

# ---------- event log ----------
function Write-WatchdogEvent {
    param([int]$EventId, [string]$EntryType, [string]$Message)
    # #4508 follow-up item 4 (ai-01, 03/11): dry-run is a REHEARSAL -- a real
    # event 1000 was measured in the Application log at 13:07:04 during a
    # dry-run pass. No event of any id leaves a dry-run.
    if ($Mode -eq 'dry-run') { return }
    try {
        $src = 'GDriveFS-Watchdog'
        if (-not [System.Diagnostics.EventLog]::SourceExists($src)) {
            New-EventLog -LogName Application -Source $src -ErrorAction SilentlyContinue
        }
        Write-EventLog -LogName Application -Source $src -EventId $EventId -EntryType $EntryType -Message $Message -ErrorAction SilentlyContinue
    } catch {}
}

# ---------- GitHub alert — survivor channel (#3678) ----------
# The watchdog's other sinks (log file, Event Log) are LOCAL: during a GDrive
# outage the fleet's coordination channels (dashboard, RooSync inbox) run
# through the dead G: mount, so nobody off-host can see them. This channel is
# deliberately independent of GDrive — gh talks to api.github.com directly, so
# it survives the very outage it reports. It is a persistence/observability
# channel (the human still has to look at GitHub), not a push notification.
# Failure here must NEVER break the watchdog's local duties: every failure
# mode returns Sent=$false + SkipReason and the caller logs at WARN at most.
# Requires the label 'gdrivefs-watchdog-alert' to exist on the target repo.
$script:GhExe = 'gh'   # injectable so tests can point at a mock

function Send-GitHubAlert {
    param(
        [string]$Reason,
        [string]$Detail,
        [string]$Repo,
        [int]$MinIntervalHours,
        $LastAlertAt,
        [datetime]$Now
    )
    if ([string]::IsNullOrWhiteSpace($Repo)) {
        return @{ Sent = $false; SkipReason = 'repo-not-configured'; NewLastAlertAt = $null; IssueUrl = '' }
    }
    if ($LastAlertAt) {
        try {
            $lastAt = if ($LastAlertAt -is [datetime]) { $LastAlertAt } else { [datetime]::Parse([string]$LastAlertAt) }
            if (($Now - $lastAt).TotalHours -lt $MinIntervalHours) {
                return @{ Sent = $false; SkipReason = "alert-cooldown (<${MinIntervalHours}h since last)"; NewLastAlertAt = $null; IssueUrl = '' }
            }
        } catch {
            # unparsable last-alert timestamp — treat as never alerted
        }
    }
    if (-not (Get-Command $script:GhExe -ErrorAction SilentlyContinue)) {
        return @{ Sent = $false; SkipReason = 'gh-not-found'; NewLastAlertAt = $null; IssueUrl = '' }
    }
    $title = "[WATCHDOG] GDriveFS outage on $env:COMPUTERNAME - $Reason"
    $bodyLines = @(
        "GDriveFS watchdog alert (survivor channel, #3678).",
        "",
        "- **Host:** $env:COMPUTERNAME ($env:USERNAME)",
        "- **Time:** $($Now.ToString('o'))",
        "- **Reason:** $Reason",
        "- **Detail:** $Detail",
        "",
        "This issue was posted via the GitHub API, not GDrive: the coordination",
        "channels that depend on the G: mount are presumed dead (that is what",
        "this alert reports). Local sinks (watchdog log + Event Log 2000/2001)",
        "carry the same event on the host.",
        "",
        "- [ ] Outage investigated / GDriveFS restored",
        "- [ ] Fleet comm verified (dashboard read/write from another machine)",
        "",
        "Auto-generated by gdrivefs-watchdog.ps1 - closing is fine once handled."
    )
    $bodyFile = Join-Path ([System.IO.Path]::GetTempPath()) ("gdrivefs-alert-{0}.md" -f [guid]::NewGuid())
    $sent = $false
    $skip = ''
    $issueUrl = ''
    $newLast = $null
    try {
        [System.IO.File]::WriteAllText($bodyFile, ($bodyLines -join "`r`n"), [System.Text.UTF8Encoding]::new($false))
        $issueUrl = (& $script:GhExe issue create --repo $Repo --title $title --body-file $bodyFile --label 'gdrivefs-watchdog-alert') -join ' '
        if ($LASTEXITCODE -eq 0 -and $issueUrl) {
            $sent = $true
            $newLast = $Now.ToString('o')
        } else {
            $skip = "gh-exit-$LASTEXITCODE"
        }
    } catch {
        $skip = "gh-threw: $($_.Exception.Message)"
    } finally {
        Remove-Item -LiteralPath $bodyFile -Force -ErrorAction SilentlyContinue
    }
    return @{ Sent = $sent; SkipReason = $skip; NewLastAlertAt = $newLast; IssueUrl = $issueUrl }
}

# ---------- state file (C2) ----------
function Read-WatchdogState {
    if (-not (Test-Path $stateFile)) {
        return @{
            consecutive_relaunch_failures = 0
            last_relaunch_attempt         = $null
            last_alert_at                 = $null
            cooldown_until                = $null
            last_github_alert_at          = $null
            consecutive_cooldown_skips    = 0
            consecutive_write_pending     = 0
            fast_poll_until               = $null
            write_verified_at             = $null
        }
    }
    try {
        $raw = Get-Content -Path $stateFile -Raw -ErrorAction Stop
        $obj = $raw | ConvertFrom-Json -ErrorAction Stop
        return @{
            consecutive_relaunch_failures = [int]$obj.consecutive_relaunch_failures
            last_relaunch_attempt         = $obj.last_relaunch_attempt
            last_alert_at                 = $obj.last_alert_at
            cooldown_until                = $obj.cooldown_until
            last_github_alert_at          = $obj.last_github_alert_at
            consecutive_cooldown_skips    = [int]$obj.consecutive_cooldown_skips
            consecutive_write_pending     = [int]$obj.consecutive_write_pending
            fast_poll_until               = $obj.fast_poll_until
            write_verified_at             = $obj.write_verified_at
        }
    } catch {
        Write-Log 'WARN' "Could not parse state file ($stateFile) — starting fresh. ($($_.Exception.Message))"
        return @{
            consecutive_relaunch_failures = 0
            last_relaunch_attempt         = $null
            last_alert_at                 = $null
            cooldown_until                = $null
            last_github_alert_at          = $null
            consecutive_cooldown_skips    = 0
            consecutive_write_pending     = 0
            fast_poll_until               = $null
            write_verified_at             = $null
        }
    }
}

function Save-WatchdogState {
    param($State)
    if ($Mode -eq 'dry-run') { return }   # dry-run never mutates state
    try {
        $json = $State | ConvertTo-Json -Depth 4 -ErrorAction Stop
        [System.IO.File]::WriteAllText($stateFile, $json, [System.Text.UTF8Encoding]::new($false))
    } catch {
        Write-Log 'WARN' "Could not write state file ($stateFile): $($_.Exception.Message)"
    }
}

# ---------- locate the GDriveFS binary ----------
# The versioned dir (e.g. 128.0.0.0, 127.0.1.0) changes on every Drive update, so
# we never hardcode it. Prefer the HKCU Run entry (canonical launch command),
# then fall back to the highest versioned dir under Program Files.
function Resolve-GDriveFSPath {
    # 1. HKCU Run entry (authoritative — matches how Windows normally starts it).
    try {
        $runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
        $entry = (Get-ItemProperty -Path $runKey -Name 'GoogleDriveFS' -ErrorAction SilentlyContinue).GoogleDriveFS
        if ($entry) {
            # Entry is like:  "C:\...\128.0.0.0\GoogleDriveFS.exe" --startup_mode
            if ($entry -match '"([^"]+GoogleDriveFS\.exe)"') { return $matches[1] }
            if ($entry -match '^([^\s]+GoogleDriveFS\.exe)')  { return $matches[1] }
        }
    } catch {}

    # 2. Glob versioned dirs, pick the highest (sortable as version).
    $base = "$env:ProgramFiles\Google\Drive File Stream"
    if (Test-Path $base) {
        $candidates = Get-ChildItem -Path $base -Directory -ErrorAction SilentlyContinue |
            Where-Object { Test-Path (Join-Path $_.FullName 'GoogleDriveFS.exe') }
        if ($candidates) {
            $latest = $candidates | Sort-Object -Property Name -Descending | Select-Object -First 1
            return (Join-Path $latest.FullName 'GoogleDriveFS.exe')
        }
    }
    return $null
}

# ---------- liveness ----------
function Test-GDriveFSAlive {
    # Healthy Drive File Stream runs >=1 GoogleDriveFS.exe process.
    $procs = Get-Process -Name 'GoogleDriveFS' -ErrorAction SilentlyContinue
    if ($procs -and @($procs).Count -ge 1) {
        return @{ Alive = $true; Pids = (@($procs).Id -join ',') }
    }
    return @{ Alive = $false; Pids = '' }
}

# ---------- C1: positive mount liveness probe ----------
# Probe a positive signal from DriveFS against the configured mount, in two
# bounded stages. Unlike CPU sampling, both succeed when DriveFS is idle and
# fail when core_controller stops serving filesystem I/O.
function Invoke-BoundedMountProbe {
    # Run one probe scriptblock (receives the path as its only argument) in a
    # background job bounded by a timeout, so a wedged kernel I/O path can never
    # hang the watchdog itself. Returns TimedOut/Succeeded/Result/Detail.
    param([scriptblock]$Probe, [string]$Path, [int]$TimeoutSeconds)

    $job = $null
    try {
        $job = Start-Job -ScriptBlock $Probe -ArgumentList $Path

        if (-not (Wait-Job -Job $job -Timeout $TimeoutSeconds)) {
            return @{ TimedOut = $true; Succeeded = $false; Result = $null; Detail = '' }
        }

        $probeError = @()
        $result = Receive-Job -Job $job -ErrorAction SilentlyContinue -ErrorVariable probeError
        if ($job.State -eq 'Completed' -and $probeError.Count -eq 0) {
            return @{ TimedOut = $false; Succeeded = $true; Result = $result; Detail = '' }
        }

        $detail = if ($job.ChildJobs[0].JobStateInfo.Reason) {
            $job.ChildJobs[0].JobStateInfo.Reason.Message
        } elseif ($probeError.Count -gt 0) {
            $probeError[0].Exception.Message
        } else {
            "job-state-$($job.State)"
        }
        return @{ TimedOut = $false; Succeeded = $false; Result = $null; Detail = $detail }
    } catch {
        return @{ TimedOut = $false; Succeeded = $false; Result = $null; Detail = $_.Exception.Message }
    } finally {
        if ($job) {
            Stop-Job -Job $job -ErrorAction SilentlyContinue
            Remove-Job -Job $job -Force -ErrorAction SilentlyContinue
        }
    }
}

function Test-GDriveFSMountLive {
    param([string]$Path, [int]$TimeoutSeconds)

    if ($TimeoutSeconds -le 0) {
        return @{ Live = $true; Reason = 'c1-disabled' }
    }

    # Stage 1 — stat (metadata). Fast first-line probe; semantics unchanged.
    $stat = Invoke-BoundedMountProbe -Path $Path -TimeoutSeconds $TimeoutSeconds -Probe {
        param($ProbePath)
        $item = Get-Item -LiteralPath $ProbePath -Force -ErrorAction Stop
        [pscustomobject]@{
            FullName    = $item.FullName
            PSIsContainer = $item.PSIsContainer
        }
    }
    if ($stat.TimedOut) {
        return @{ Live = $false; Reason = "mount-probe-timeout-${TimeoutSeconds}s" }
    }
    if (-not $stat.Succeeded) {
        return @{ Live = $false; Reason = "mount-probe-error: $($stat.Detail)" }
    }
    if (-not ($stat.Result -and $stat.Result.PSIsContainer)) {
        return @{ Live = $false; Reason = 'mount-probe-error: not-a-container' }
    }

    # Stage 2 — bounded content enumeration. Incident 2026-09-05 (po-2024 c.361):
    # a wedged DriveFS served stat normally while EVERY content read hung — the
    # watchdog logged "healthy" through a full outage. Enumerating one entry
    # exercises the content path; completing with zero entries still counts as
    # success (the call completed, the mount is simply empty).
    $enum = Invoke-BoundedMountProbe -Path $Path -TimeoutSeconds $TimeoutSeconds -Probe {
        param($ProbePath)
        $null = Get-ChildItem -LiteralPath $ProbePath -Force -ErrorAction Stop |
            Select-Object -First 1
        'enum-ok'
    }
    if ($enum.TimedOut) {
        return @{ Live = $false; Reason = "mount-enum-timeout-${TimeoutSeconds}s" }
    }
    if (-not $enum.Succeeded) {
        return @{ Live = $false; Reason = "mount-enum-error: $($enum.Detail)" }
    }
    return @{ Live = $true; Reason = 'mount-stat+enum-ok' }
}

# ---------- C2: cooldown gate ----------
function Test-CooldownActive {
    param($State)
    if (-not $State.cooldown_until) { return $false }
    $until = $State.cooldown_until
    if ($until -is [string]) {
        try { $until = [datetime]::Parse($until) } catch { return $false }
    }
    if ($until -is [datetime]) {
        return ($until -gt (Get-Date))
    }
    return $false
}

# ---------- fast-poll window (#3678) ----------
# After a C2 escalation the regular 15-min cadence leaves the fleet blind for
# up to 15 more minutes. The installer registers a companion task
# ($FastPollTaskName) repeating every 1 min but starting DISABLED; this body
# arms it at escalation (fast_poll_until = now + FastPollWindowMinutes) and
# disarms it at window expiry or recovery. The -FastPoll switch marks an
# invocation from that task: outside the window it disarms the companion task
# and exits BEFORE any probe, so even a failed disarm costs only one cheap
# invocation per minute instead of a full poll — nominal cost stays zero.
function Test-FastPollWindowActive {
    param($FastPollUntil, [datetime]$Now)
    if (-not $FastPollUntil) { return $false }
    try {
        $until = if ($FastPollUntil -is [datetime]) { $FastPollUntil } else { [datetime]::Parse([string]$FastPollUntil) }
        return ($until -gt $Now)
    } catch {
        return $false
    }
}

function Set-WatchdogFastPollTask {
    param([bool]$Enabled, [string]$TaskName)
    $verb = if ($Enabled) { 'enable' } else { 'disable' }
    try {
        if ($Enabled) {
            Enable-ScheduledTask -TaskName $TaskName -ErrorAction Stop | Out-Null
        } else {
            Disable-ScheduledTask -TaskName $TaskName -ErrorAction Stop | Out-Null
        }
        return $true
    } catch {
        Write-Log 'WARN' "Could not $verb fast-poll task '$TaskName': $($_.Exception.Message)"
        return $false
    }
}

# ---------- startup grace (A0.1/A0.2, #3466) ----------
# GoogleDriveFS mount init takes ~11-20 min on slow hosts (measured ai-01
# 2026-09-05, #3466). A watchdog that kills an instance younger than the
# observed init time dark-drops a relaunch that was still completing, and its
# next tick kills the instance the previous tick launched. Anchor the grace on
# (a) the process StartTime (host-native / manually-started instances) and (b)
# the last_relaunch_attempt field we already persist but never read (instances
# the watchdog itself launched). This is the reader the #3466 issue calls for.
function Test-IsInStartupGrace {
    param(
        [datetime]$Now,
        [object[]]$Processes,
        [object]$LastRelaunchAttempt,
        [int]$GraceSeconds
    )
    if ($GraceSeconds -le 0) { return $false }

    # (a) instance age — youngest process StartTime. A young process that fails
    #     the C1 mount probe is a relaunch mid-init, not a genuine hang.
    if ($Processes -and @($Processes).Count -gt 0) {
        $youngestStart = ($Processes | Measure-Object -Property StartTime -Maximum).Maximum
        if ($youngestStart -and (($Now - $youngestStart).TotalSeconds -lt $GraceSeconds)) {
            return $true
        }
    }

    # (b) watchdog's own relaunch timestamp (persisted, never read until now).
    if ($LastRelaunchAttempt) {
        try {
            $lastAt = if ($LastRelaunchAttempt -is [datetime]) {
                $LastRelaunchAttempt
            } else {
                [datetime]::Parse([string]$LastRelaunchAttempt)
            }
            if (($Now - $lastAt).TotalSeconds -lt $GraceSeconds) {
                return $true
            }
        } catch {}
    }
    return $false
}

# ---------- relaunch ----------
function Invoke-RelaunchGDriveFS {
    param([string]$BinaryPath)
    # #4843 criterion 1: resolve HOW we may launch BEFORE anything else. The
    # ai-01 task runs RunLevel HighestAvailable — a bare Start-Process hands
    # GoogleDriveFS.exe the ELEVATED token (WebView2 UI death loop, taskkill
    # denied from standard lanes, measured 20/11). An elevated caller
    # delegates to the user's non-elevated shell instead.
    $callerElevated = Test-CallerElevation
    $launch = Resolve-DriveLaunchMethod -CallerElevated $callerElevated -BinaryPath $BinaryPath
    Write-Log 'INFO' "Relaunch path: $($launch.Method) (callerElevated=$callerElevated)"
    if ($Mode -eq 'dry-run') {
        Write-Log 'INFO' "DRY-RUN: would launch '$BinaryPath' via $($launch.Method) -> $($launch.FilePath)"
        return
    }
    # DriveFS is single-instance: Start-Process while a wedged instance is still alive
    # is a no-op (observed 2026-08-06 on ai-01: relaunch "issued", same PIDs survived,
    # mount stayed dead). Kill any existing instance first — no-op in the C0
    # (process-absent) case, required in the C1 (hung) case.
    $existing = Get-Process -Name 'GoogleDriveFS' -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Log 'WARN' "GoogleDriveFS.exe alive but unhealthy — killing wedged instance (pids=$($existing.Id -join ',')) before relaunch"
        try {
            $existing | Stop-Process -Force -ErrorAction Stop
        } catch {
            # #4843 criterion 2: a kill that reports failure may have left the
            # instance alive — the survivor check below decides. Never a
            # "continue anyway" verdict here.
            Write-Log 'WARN' "Stop-Process reported: $($_.Exception.Message)"
        }
        Start-Sleep -Seconds 3
        # #4843 criterion 2: never relaunch while an instance survives. DriveFS
        # is mono-instance: relaunching beside a survivor (Stop-Process failed,
        # wedged instance) just parks a healthy binary next to a dead one
        # (measured ai-01 20/11) — alert and abort, the next poll re-judges.
        $survivors = @(Get-Process -Name 'GoogleDriveFS' -ErrorAction SilentlyContinue)
        if (-not (Test-NoSurvivingInstance -SurvivingProcesses $survivors)) {
            $pids = (@($survivors) | ForEach-Object { $_.Id }) -join ','
            Write-Log 'ERROR' "relaunch-aborted-survivor-alive: GoogleDriveFS still running after kill (pids=$pids) — NOT relaunching (single-instance binary)"
            $script:alerts += "relaunch-aborted-survivor-alive (pids=$pids)"
            return
        }
    }
    Write-Log 'WARN' "Relaunching GoogleDriveFS.exe via $($launch.Method) (--startup_mode)"
    try {
        Start-Process -FilePath $launch.FilePath -ArgumentList $launch.ArgumentList -ErrorAction Stop
        # #4508: Start-Process returning proves NOTHING about the disk. The
        # 03/11 log shows 'repaired' at 03:04:38 while the very next line said
        # the G: drive did not exist yet. Default: relaunch-issued only; the
        # repaired verdict arrives with the write probe (this run if the mount
        # is already live, otherwise the first healthy poll after). The
        # -SkipWriteVerify kill-switch restores the pre-#4508 semantics.
        $script:relaunchIssued = $true
        if ($SkipWriteVerify) {
            $script:repairs += 'gdrivefs-relaunch'
        }
        # Mount init takes far longer than a bounded probe on slow hosts (measured
        # ~11-20 min on ai-01, 2026-09-05, #3466). We do NOT wait for it here: the
        # caller defers the verdict to the startup-grace window (StartupGraceSeconds),
        # so a relaunch still in init is never declared failed or re-killed by the
        # next poll. A bounded probe runs immediately for fast-success feedback.
        Write-Log 'INFO' "Start-Process issued via $($launch.Method) — verdict deferred to startup grace window ($StartupGraceSeconds s) pending core_controller init"
        $script:probeAfterLaunch = Test-GDriveFSMountLive -Path $MountPath -TimeoutSeconds $MountProbeTimeoutSeconds
    } catch {
        Write-Log 'ERROR' "Start-Process failed: $($_.Exception.Message)"
        $script:alerts += "relaunch-failed: $($_.Exception.Message)"
    }
}

# ---------- main ----------
Write-Log 'INFO' "GDriveFS watchdog start (mode=$Mode, host=$env:COMPUTERNAME, user=$env:USERNAME, mount=$MountPath, mountProbeTimeoutSec=$MountProbeTimeoutSeconds)"

# Load state (C2)
$state = Read-WatchdogState
if ($Mode -ne 'dry-run') {
    Write-Log 'INFO' "C2 state: consecutive_failures=$($state.consecutive_relaunch_failures), cooldown_until=$($state.cooldown_until)"
}

# #3678 — fast-poll early-exit guard. This invocation comes from the companion
# 1-min task: if the fast window has expired, disarm that task (best effort)
# and exit before any probe. The regular 15-min task keeps full coverage, so
# exiting here is never a coverage gap — it is the cost bound that keeps a
# failed disarm at "one cheap invocation per minute" instead of a full poll.
if ($FastPoll) {
    if (-not (Test-FastPollWindowActive -FastPollUntil $state.fast_poll_until -Now (Get-Date))) {
        Write-Log 'INFO' "Fast-poll invocation outside window (fast_poll_until=$($state.fast_poll_until)) — disarming '$FastPollTaskName' and exiting early."
        if ($Mode -ne 'dry-run') {
            $null = Set-WatchdogFastPollTask -Enabled $false -TaskName $FastPollTaskName
        }
        exit 0
    }
    Write-Log 'INFO' "Fast-poll invocation inside window (until $($state.fast_poll_until)) — running full poll."
}

$binary = Resolve-GDriveFSPath
if (-not $binary -or -not (Test-Path $binary)) {
    Write-Log 'ERROR' "GDriveFS binary not found (HKCU Run + Program Files glob both empty). Cannot relaunch."
    $script:alerts += 'binary-not-found'
} else {
    $needsRelaunch = $false
    $reason        = ''

    # C0: process existence check (existing behavior)
    $live = Test-GDriveFSAlive
    if (-not $live.Alive) {
        # #4843 criterion 4: a Drive absent in the first minutes after an
        # interactive logon is Drive's HKCU Run auto-start still pending, not
        # an outage — the elevated relaunch measured 50 s after boot (ai-01,
        # 20/11) is exactly this defect. Judge C0 only past the logon grace.
        $logonTime    = Get-InteractiveLogonTime
        $inLogonGrace = Test-IsInLogonGrace -Now (Get-Date) -LogonTime $logonTime -GraceSeconds $LogonGraceSeconds
        if ($inLogonGrace) {
            $reason = 'process-absent-in-logon-grace'
            Write-Log 'INFO' "GoogleDriveFS.exe not running BUT session younger than ${LogonGraceSeconds}s — Drive auto-start likely pending, no relaunch"
        } else {
            $needsRelaunch = $true
            $reason        = 'process-absent'
            Write-Log 'FAIL' "GoogleDriveFS.exe NOT running — triggering relaunch"
        }
    } else {
        Write-Log 'OK' "GoogleDriveFS.exe alive (pids=$($live.Pids)) — checking health (C1)"

        # C1: positive mount liveness probe (only if process is alive)
        $mountProbe = Test-GDriveFSMountLive -Path $MountPath -TimeoutSeconds $MountProbeTimeoutSeconds
        if (-not $mountProbe.Live) {
            # #4508: a LIVE instance is never killed on a single failed probe.
            # Under the nightly maintenance load (Defender, Chkdsk
            # ProactiveScan, StorageSense, NGEN — 02:55-02:58 on 03/11) a 5 s
            # stat timeout means BUSY, not wedged: the kill that followed at
            # 03:04:33 turned a slow minute into a 20-minute outage. A second,
            # LONGER probe in the same poll must confirm before any kill
            # decision; a probe that recovers is logged and left alone.
            # ConfirmKillProbeSeconds 0 = kill-switch restoring the pre-#4508
            # single-probe kill (the lib short-circuits before the probe).
            $confirm = Confirm-C1Failure -InitialReason $mountProbe.Reason -ConfirmSeconds $ConfirmKillProbeSeconds -RunProbe {
                param($Seconds)
                Test-GDriveFSMountLive -Path $MountPath -TimeoutSeconds $Seconds
            } -RunWitness {
                param($Seconds)
                Test-GDriveFSMountLive -Path "$env:SystemDrive\" -TimeoutSeconds $Seconds
            }
            if ($confirm.Reason -like 'host-starved*') {
                Write-Log 'WARN' "C1 timed out twice on '$MountPath', and the same probe timed out on the local system drive too ($($confirm.Reason)) — the host is starved, this says nothing about the mount. No kill, no relaunch."
            } elseif (-not $confirm.Confirmed) {
                Write-Log 'OK' "C1 failed once ($($mountProbe.Reason)) but the confirm probe recovered ($($confirm.Reason)) — mount busy, not wedged. No kill, no relaunch."
            } else {
                $needsRelaunch = $true
                $reason        = "hung-confirmed: $($confirm.Reason)"
                Write-Log 'FAIL' "GoogleDriveFS.exe alive but mount '$MountPath' unresponsive, CONFIRMED by a second probe ($($confirm.Reason)) — triggering relaunch"
            }
        } else {
            Write-Log 'OK' "GoogleDriveFS.exe healthy (C1 verdict: $($mountProbe.Reason), mount=$MountPath)"
        }
    }

    if ($needsRelaunch) {
        # C2: cooldown gate — if we're in cooldown, log + alert, skip relaunch
        if (Test-CooldownActive -State $state) {
            $msg = "Cooldown active until $($state.cooldown_until) — SKIPPING relaunch (reason=$reason). Manual intervention or next AtLogOn trigger required."
            Write-Log 'WARN' $msg
            $script:alerts += "cooldown-skip: $reason"
            # #3678: repeated cooldown-skips mean the outage persists and every
            # GDrive-based coordination channel is still dead — re-alert the
            # survivor channel (internal dedupe caps it at ~4 issues / 24 h).
            if ($Mode -ne 'dry-run') {
                $state.consecutive_cooldown_skips = [int]$state.consecutive_cooldown_skips + 1
                if ([int]$state.consecutive_cooldown_skips -ge $CooldownSkipAlertThreshold) {
                    $gh = Send-GitHubAlert -Reason 'cooldown-skip (outage persists)' -Detail "consecutive_skips=$($state.consecutive_cooldown_skips); last_reason=$reason; cooldown_until=$($state.cooldown_until)" -Repo $AlertGitHubRepo -MinIntervalHours $AlertMinIntervalHours -LastAlertAt $state.last_github_alert_at -Now (Get-Date)
                    if ($gh.Sent) {
                        Write-Log 'ALERT' "Survivor-channel alert sent ($($gh.IssueUrl))"
                        $state.last_github_alert_at = $gh.NewLastAlertAt
                    } elseif ($gh.SkipReason -notlike 'alert-cooldown*') {
                        Write-Log 'WARN' "Survivor-channel alert NOT sent: $($gh.SkipReason)"
                    }
                }
                Save-WatchdogState -State $state
            }
        } else {
            # A0.1 (#3466): never kill an instance younger than the observed init
            # time. A C1-hung instance still inside its startup-grace window is a
            # relaunch mid-init (core_controller), not a genuine hang — leave it
            # alone. (C0, process absent, has nothing to protect, so grace skips.)
            $existingProcs = if ($live.Alive) { Get-Process -Name 'GoogleDriveFS' -ErrorAction SilentlyContinue } else { $null }
            $inGrace = $false
            if ($live.Alive) {
                $inGrace = Test-IsInStartupGrace -Now (Get-Date) -Processes $existingProcs -LastRelaunchAttempt $state.last_relaunch_attempt -GraceSeconds $StartupGraceSeconds
            }

            if ($inGrace) {
                Write-Log 'INFO' "Suppressing relaunch — GDriveFS instance younger than startup grace (${StartupGraceSeconds}s), likely still initializing (reason=$reason). No kill, no failed-cycle count."
            } else {
                # A0.2 (#3466): a relaunch cycle is judged by the measured grace
                # window, never a 90s constant. If the prior relaunch's grace already
                # elapsed and the instance is still missing/hung, THIS cycle failed —
                # count it (C2). Otherwise the verdict is deferred below.
                # #4508 sibling (ai-01): the verdict reads the state date through
                # Test-RelaunchCycleFailed (lib) -- the old inline parse had no
                # -is [datetime] guard and its culture round-trip could throw
                # under pwsh 7 on a non-en-US seat, silently freezing the
                # failure counter (fail-open: no cooldown, no fast-poll).
                $cycleFailed = Test-RelaunchCycleFailed -LastRelaunchAttempt $state.last_relaunch_attempt -Now ([DateTimeOffset]::UtcNow) -GraceSeconds $StartupGraceSeconds
                if ($Mode -ne 'dry-run' -and $cycleFailed) {
                    $state.consecutive_relaunch_failures = $state.consecutive_relaunch_failures + 1
                    if ($state.consecutive_relaunch_failures -ge $MaxConsecutiveFailures) {
                        $state.cooldown_until = (Get-Date).AddHours($CooldownHours).ToString('o')
                        $state.last_alert_at   = (Get-Date).ToString('o')
                        $state.consecutive_cooldown_skips = 0
                        # #3678: open the fast-poll window — the state records the
                        # deadline even if arming the companion task fails, and the
                        # early-exit guard closes the task when the window expires.
                        $state.fast_poll_until = (Get-Date).AddMinutes($FastPollWindowMinutes).ToString('o')
                        Save-WatchdogState -State $state
                        $escMsg = "GDriveFS watchdog ESCALATION: $($state.consecutive_relaunch_failures) consecutive relaunch failures. Cooldown engaged until $((Get-Date).AddHours($CooldownHours)). Manual intervention required."
                        Write-Log 'ERROR' $escMsg
                        $script:alerts += "escalation: cooldown-until $($state.cooldown_until)"
                        # #3678: survivor-channel alert — goes out via GitHub API,
                        # deliberately NOT via the GDrive-based coordination
                        # channels that this outage just killed.
                        #
                        # #5191, ordering of the three sinks below. Measured on
                        # po-2026 (07/12): Write-EventLog blocked 10 min 47 s between
                        # the file-log line and event 2001, while the alert call
                        # itself followed the event by 5.5 s — the local sink was
                        # gating the survivor channel.
                        #   What is guaranteed: the fast-poll arming (schtasks, no
                        #   network) and the survivor alert both precede event 2001,
                        #   so a slow event log cannot delay either.
                        #   What is NOT guaranteed: Send-GitHubAlert shells out to
                        #   `gh issue create` synchronously (l.334, no timeout), so a
                        #   hung gh still delays event 2001 without bound. That is the
                        #   acceptable residual: the local record is late, while the
                        #   channel that survives the outage and the arming that
                        #   shortens recovery are already out.
                        # Send-GitHubAlert never throws (it returns SkipReason), so
                        # these lines run on every path — the reorder suppresses
                        # nothing.
                        if (-not (Set-WatchdogFastPollTask -Enabled $true -TaskName $FastPollTaskName)) {
                            Write-Log 'WARN' "Fast-poll window recorded in state (until $($state.fast_poll_until)) but companion task '$FastPollTaskName' not armed — regular cadence only."
                        }
                        $gh = Send-GitHubAlert -Reason 'cooldown-escalation' -Detail "consecutive_failures=$($state.consecutive_relaunch_failures); cooldown_until=$($state.cooldown_until); fast_poll_until=$($state.fast_poll_until)" -Repo $AlertGitHubRepo -MinIntervalHours $AlertMinIntervalHours -LastAlertAt $state.last_github_alert_at -Now (Get-Date)
                        if ($gh.Sent) {
                            Write-Log 'ALERT' "Survivor-channel alert sent ($($gh.IssueUrl))"
                            $state.last_github_alert_at = $gh.NewLastAlertAt
                            Save-WatchdogState -State $state
                        } elseif ($gh.SkipReason -notlike 'alert-cooldown*') {
                            Write-Log 'WARN' "Survivor-channel alert NOT sent: $($gh.SkipReason)"
                        }
                        Write-WatchdogEvent -EventId 2001 -EntryType Error -Message $escMsg
                    } else {
                        Save-WatchdogState -State $state
                    }
                }

                $state.last_relaunch_attempt = (Get-Date).ToString('o')
                # #4508: a new relaunch invalidates any prior write verdict --
                # the first healthy poll after it must re-run the sentinel.
                # The write-pending counter also restarts from this relaunch.
                $state.write_verified_at     = $null
                $state.consecutive_write_pending = 0
                if ($Mode -ne 'dry-run') { Save-WatchdogState -State $state }

                Invoke-RelaunchGDriveFS -BinaryPath $binary

                # Immediate process + liveness check (bounded). If not yet healthy,
                # defer the verdict to the grace window — the mount may still be in init.
                $after = Test-GDriveFSAlive
                $afterProbe = if ($after.Alive) {
                    Test-GDriveFSMountLive -Path $MountPath -TimeoutSeconds $MountProbeTimeoutSeconds
                } else {
                    @{ Live = $false; Reason = 'process-absent-after-relaunch' }
                }
                if ($after.Alive -and $afterProbe.Live) {
                    Write-Log 'OK' "GoogleDriveFS.exe recovered after relaunch (pids=$($after.Pids), C1=$($afterProbe.Reason))"
                    # #4508: process back + C1 live is NOT "disk usable" — the
                    # 03/11 relaunch had stat+enum green at 03:18:28 while deep
                    # writes stayed refused until at least 03:23:05. The
                    # repaired verdict requires the sentinel write; otherwise
                    # this poll carries write-pending and the next healthy poll
                    # re-verifies (see the healthy branch).
                    if (-not $SkipWriteVerify) {
                        $wp = Invoke-MountWriteProbe -FolderPath $WriteProbeDir -TimeoutSeconds $WriteProbeTimeoutSeconds
                        $verdict = Get-RepairEventVerdict -ProcessAlive $after.Alive -C1Live $afterProbe.Live -WriteResult $wp
                        if ($verdict -eq 'repaired') {
                            Write-Log 'OK' "Deep write verified (sentinel under $WriteProbeDir) — repaired is earned."
                            $script:repairs += 'gdrivefs-relaunch (write-verified)'
                            if ($Mode -ne 'dry-run') {
                                $state.write_verified_at = (Get-Date).ToString('o')
                                $state.consecutive_write_pending = 0
                                Save-WatchdogState -State $state
                            }
                        } else {
                            Write-Log 'WARN' "Mount serves stat/enum but the deep write was refused ($($wp.Detail)) — repaired withheld: write-pending."
                            $script:writePending = $wp.Detail
                            # #4508 follow-up item 3: write-pending re-emitted
                            # every poll with no counter and no surviving
                            # channel is a silent loop -- after N consecutive
                            # refused polls the "disk unusable" verdict must
                            # REACH the channel. The GitHub alert survives the
                            # dead G: mount (#3678) and shares its cooldown.
                            # The C2 success-reset right below persists this.
                            if ($Mode -ne 'dry-run') {
                                $state.consecutive_write_pending = [int]$state.consecutive_write_pending + 1
                                if (Test-WritePendingEscalation -Consecutive $state.consecutive_write_pending -Threshold $WritePendingEscalationPolls) {
                                    $ghWp = Send-GitHubAlert -Reason 'write-pending-escalation' -Detail "consecutive_write_pending=$($state.consecutive_write_pending); last_detail=$($wp.Detail); write_probe_dir=$WriteProbeDir" -Repo $AlertGitHubRepo -MinIntervalHours $AlertMinIntervalHours -LastAlertAt $state.last_github_alert_at -Now (Get-Date)
                                    if ($ghWp.Sent) {
                                        Write-Log 'ALERT' "write-pending escalation sent ($($ghWp.IssueUrl))"
                                        $state.last_github_alert_at = $ghWp.NewLastAlertAt
                                    } elseif ($ghWp.SkipReason -notlike 'alert-cooldown*') {
                                        Write-Log 'WARN' "write-pending escalation NOT sent: $($ghWp.SkipReason)"
                                    }
                                }
                            }
                        }
                    }
                    # C2: success → reset failure counter
                    if ($Mode -ne 'dry-run') {
                        $state.consecutive_relaunch_failures = 0
                        $state.cooldown_until                = $null
                        $state.consecutive_cooldown_skips    = 0
                        if ($state.fast_poll_until) {
                            $state.fast_poll_until = $null
                            $null = Set-WatchdogFastPollTask -Enabled $false -TaskName $FastPollTaskName
                            Write-Log 'INFO' "Recovered — fast-poll window closed ('$FastPollTaskName' disarmed)."
                        }
                        Save-WatchdogState -State $state
                    }
                } else {
                    # A0.2 (#3466): deferred verdict — a relaunch inside the grace
                    # window is not a failure yet. The next poll that sees it still
                    # hung AFTER grace elapses counts the cycle as failed (above).
                    Write-Log 'INFO' "Relaunch issued but instance not yet healthy (processAlive=$($after.Alive), C1=$($afterProbe.Reason)). Deferring verdict until startup grace (${StartupGraceSeconds}s) elapses — possible core_controller init."
                }
            }
        }
    } else {
        # #4508: a healthy poll with an UNVERIFIED write verdict from a prior
        # relaunch re-runs the sentinel. This is the path that closes the
        # 15-20 min post-relaunch window on the real fleet: the relaunch run
        # emitted write-pending, and the first poll where the deep write
        # succeeds finally emits repaired. write_verified_at >=
        # last_relaunch_attempt marks the verdict as already earned (old state
        # files lack the field: $null = never verified = verify now). The
        # comparison itself lives in Test-WriteVerdictCurrent (lib): the
        # state file's dates are auto-parsed and offset-stripped under pwsh 7
        # (the host install-gdrivefs-watchdog-schtask.ps1 resolves), so the
        # verdict must compare UTC instants, not wall clocks.
        if (-not $SkipWriteVerify -and $state.last_relaunch_attempt) {
            $writeVerified = Test-WriteVerdictCurrent -WriteVerifiedAt $state.write_verified_at -LastRelaunchAttempt $state.last_relaunch_attempt
            if (-not $writeVerified) {
                $wp = Invoke-MountWriteProbe -FolderPath $WriteProbeDir -TimeoutSeconds $WriteProbeTimeoutSeconds
                $verdict = Get-RepairEventVerdict -ProcessAlive $true -C1Live $true -WriteResult $wp
                if ($verdict -eq 'repaired') {
                    Write-Log 'OK' "Deep write verified on follow-up poll (sentinel under $WriteProbeDir) — repaired is earned."
                    $script:repairs += 'gdrivefs-relaunch (write-verified)'
                    if ($Mode -ne 'dry-run') {
                        $state.write_verified_at = (Get-Date).ToString('o')
                        $state.consecutive_write_pending = 0
                        Save-WatchdogState -State $state
                    }
                } else {
                    Write-Log 'WARN' "Relaunch outstanding: mount healthy but the deep write is still refused ($($wp.Detail)) — write-pending."
                    $script:writePending = $wp.Detail
                    # #4508 follow-up item 3: same escalation as the
                    # post-relaunch branch -- and here nothing else would save
                    # the state (the C2 reset below fires only when the OTHER
                    # counters are set), so the save is EXPLICIT.
                    if ($Mode -ne 'dry-run') {
                        $state.consecutive_write_pending = [int]$state.consecutive_write_pending + 1
                        if (Test-WritePendingEscalation -Consecutive $state.consecutive_write_pending -Threshold $WritePendingEscalationPolls) {
                            $ghWp = Send-GitHubAlert -Reason 'write-pending-escalation' -Detail "consecutive_write_pending=$($state.consecutive_write_pending); last_detail=$($wp.Detail); write_probe_dir=$WriteProbeDir" -Repo $AlertGitHubRepo -MinIntervalHours $AlertMinIntervalHours -LastAlertAt $state.last_github_alert_at -Now (Get-Date)
                            if ($ghWp.Sent) {
                                Write-Log 'ALERT' "write-pending escalation sent ($($ghWp.IssueUrl))"
                                $state.last_github_alert_at = $ghWp.NewLastAlertAt
                            } elseif ($ghWp.SkipReason -notlike 'alert-cooldown*') {
                                Write-Log 'WARN' "write-pending escalation NOT sent: $($ghWp.SkipReason)"
                            }
                        }
                        Save-WatchdogState -State $state
                    }
                }
            }
        }
        # C2: alive + healthy → reset failure counter (catch-up recovery).
        # Also fires when only #3678 fields are set (skips pending / fast-poll
        # window still open), so a hand-repaired host closes its own window.
        if ($Mode -ne 'dry-run' -and ($state.consecutive_relaunch_failures -gt 0 -or [int]$state.consecutive_cooldown_skips -gt 0 -or $state.fast_poll_until)) {
            Write-Log 'INFO' "C2 reset: GDriveFS healthy → clearing consecutive_relaunch_failures=$($state.consecutive_relaunch_failures), consecutive_cooldown_skips=$($state.consecutive_cooldown_skips)"
            $state.consecutive_relaunch_failures = 0
            $state.cooldown_until                = $null
            $state.consecutive_cooldown_skips    = 0
            if ($state.fast_poll_until) {
                $state.fast_poll_until = $null
                $null = Set-WatchdogFastPollTask -Enabled $false -TaskName $FastPollTaskName
                Write-Log 'INFO' "Recovered — fast-poll window closed ('$FastPollTaskName' disarmed)."
            }
            Save-WatchdogState -State $state
        }
    }
}

# ---------- summary + event log ----------
# #4508: three DISTINCT states, three distinct events, so a consumer can tell
# "process back" from "disk usable" from "process back, disk NOT usable":
#   1001 relaunch-issued  — Start-Process returned; write verdict pending
#   1002 write-pending    — mount serves stat/enum but refused the deep write
#   1000 repaired         — deep sentinel write verified (or -SkipWriteVerify)
if ($script:relaunchIssued) {
    $msg = "GDriveFS watchdog: relaunch-issued — process restart requested, write verdict pending (write probe dir: $WriteProbeDir)"
    Write-Log 'INFO' $msg
    Write-WatchdogEvent -EventId 1001 -EntryType Information -Message $msg
}
if ($script:writePending) {
    $msg = "GDriveFS watchdog: write-pending — mount serves stat/enum but a deep write was refused ($($script:writePending))"
    Write-Log 'WARN' $msg
    Write-WatchdogEvent -EventId 1002 -EntryType Warning -Message $msg
}
if ($script:repairs.Count -gt 0) {
    $summary = "GDriveFS watchdog repaired: $($script:repairs -join ', ')"
    Write-Log 'INFO' $summary
    Write-WatchdogEvent -EventId 1000 -EntryType Information -Message $summary
}

if ($script:alerts.Count -gt 0) {
    $alertMsg = "GDriveFS watchdog ALERT: $($script:alerts -join '; ')"
    Write-Log 'ALERT' $alertMsg
    Write-WatchdogEvent -EventId 2000 -EntryType Error -Message $alertMsg
}

# ---------- log rotation ----------
try {
    Get-ChildItem -Path $LogDir -Filter 'watchdog-*.log' -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$LogRetentionDays) } |
        Remove-Item -Force -ErrorAction SilentlyContinue
} catch {}

# Exit code: 0 if GDriveFS is alive and its mount responds at end (or dry-run, or
# still inside its startup-grace window — an in-init instance is not a failure),
# 1 otherwise.
$final = Test-GDriveFSAlive
$finalProbe = if ($final.Alive) {
    Test-GDriveFSMountLive -Path $MountPath -TimeoutSeconds $MountProbeTimeoutSeconds
} else {
    @{ Live = $false }
}
$finalGrace = $false
if ($final.Alive) {
    $finalProcs = Get-Process -Name 'GoogleDriveFS' -ErrorAction SilentlyContinue
    $finalGrace = Test-IsInStartupGrace -Now (Get-Date) -Processes $finalProcs -LastRelaunchAttempt $state.last_relaunch_attempt -GraceSeconds $StartupGraceSeconds
}
# #4843 criterion 4: same judgement at exit time — a session younger than the
# logon grace with Drive auto-start pending is not a failure exit.
$finalLogonGrace = Test-IsInLogonGrace -Now (Get-Date) -LogonTime (Get-InteractiveLogonTime) -GraceSeconds $LogonGraceSeconds
if ($Mode -eq 'dry-run' -or ($final.Alive -and $finalProbe.Live) -or $finalGrace -or $finalLogonGrace) { exit 0 } else { exit 1 }
