<#
.SYNOPSIS
    #4343 option (b): after a restart, the lanes start again on their own.

.DESCRIPTION
    Functions only, dot-sourced by dashboard-listener.ps1. After a boot the listener waits
    graceMinutes (30). For each configured lane with no live session it runs one cycle by the
    same path as a [WAKE-CLAUDE] (spawn-claude.ps1), then again at the lane cadence, until a
    live session appears, maxHours (24) at most. One cycle at a time: the single
    $script:ActiveWake slot is shared with the wake dispatch.

    A lane yields for the rest of the boot as soon as one of these is seen:
      - an interactive transcript of its workspace has a user or assistant turn since boot;
      - its workspace dashboard carries a [REPRISE] header posted by this machine since boot.

    Off unless the config file exists. A stop file ends it at once, running cycle included.

    Config (default <repo>/.claude/local/boot-cycle.json, see boot-cycle.example.json).
    Host functions used: Write-Log, Read-DashboardMessages, Resolve-WorkspacePath,
    Test-CooldownOk, Set-LastSpawn, Start-WakeWorker, Write-MachineDashboardMessage.
#>

$script:BootCycle = $null
$script:NoCwdWarned = @{}

function Get-BootTimeUtc {
    (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime()
}

function ConvertTo-UnixSeconds([datetime]$Utc) {
    [long]([DateTimeOffset]::new([DateTime]::SpecifyKind($Utc, 'Utc'))).ToUnixTimeSeconds()
}

function ConvertFrom-UnixSeconds([long]$Seconds) {
    [DateTimeOffset]::FromUnixTimeSeconds($Seconds).UtcDateTime
}

function Read-BootCycleConfig([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    try {
        $raw = [System.IO.File]::ReadAllText($Path) | ConvertFrom-Json
    } catch {
        Write-Log "WARN" "[boot-cycle] Config unreadable ($Path), feature off: $_"
        return $null
    }
    if ($null -ne $raw.enabled -and -not [bool]$raw.enabled) { return $null }
    $lanes = @(foreach ($lane in @($raw.lanes)) {
        if ([string]::IsNullOrWhiteSpace($lane.workspace) -or [string]::IsNullOrWhiteSpace($lane.prompt)) { continue }
        @{
            Workspace      = [string]$lane.workspace
            Prompt         = [string]$lane.prompt
            CadenceHours   = if ($lane.cadenceHours -gt 0) { [double]$lane.cadenceHours } else { 5.0 }
            Model          = [string]$lane.model
            TimeoutMinutes = if ($lane.timeoutMinutes -gt 0) { [int]$lane.timeoutMinutes } else { 45 }
        }
    })
    if ($lanes.Count -eq 0) {
        Write-Log "WARN" "[boot-cycle] No lane with both 'workspace' and 'prompt' in $Path, feature off."
        return $null
    }
    @{
        DryRun       = [bool]$raw.dryRun
        GraceMinutes = if ($null -ne $raw.graceMinutes) { [double]$raw.graceMinutes } else { 30.0 }
        MaxHours     = if ($raw.maxHours -gt 0) { [double]$raw.maxHours } else { 24.0 }
        Lanes        = $lanes
    }
}

# State survives listener restarts and is discarded at the next boot. Times are unix
# seconds: pwsh 7 turns ISO strings into [DateTime] on read, with a culture-bound compare.
function Read-BootCycleState([string]$Path, [datetime]$BootUtc) {
    $boot = ConvertTo-UnixSeconds $BootUtc
    $state = @{ boot = $boot; infoPosted = $false; lanes = @{} }
    if (-not (Test-Path -LiteralPath $Path)) { return $state }
    try {
        $saved = [System.IO.File]::ReadAllText($Path) | ConvertFrom-Json
        if ([Math]::Abs([long]$saved.boot - $boot) -gt 60) { return $state }
        $state.infoPosted = [bool]$saved.infoPosted
        foreach ($p in $saved.lanes.PSObject.Properties) {
            $state.lanes[$p.Name] = @{
                lastStart = [long]$p.Value.lastStart
                runs      = [int]$p.Value.runs
                yielded   = [string]$p.Value.yielded
            }
        }
    } catch {
        Write-Log "WARN" "[boot-cycle] State unreadable ($Path), starting fresh: $_"
    }
    return $state
}

function Save-BootCycleState {
    $bc = $script:BootCycle
    if ($bc.Config.DryRun) { return }
    try {
        $tmp = "$($bc.StatePath).tmp"
        [System.IO.File]::WriteAllText($tmp, ($bc.State | ConvertTo-Json -Depth 4), [System.Text.UTF8Encoding]::new($false))
        Move-Item -LiteralPath $tmp -Destination $bc.StatePath -Force
    } catch {
        Write-Log "WARN" "[boot-cycle] Could not save state: $_"
    }
}

# A turn, not a file mtime: restoring a window may touch a transcript without anyone there.
function Get-LaneTranscriptSignal([string]$Workspace, [datetime]$BootUtc, [string]$ProjectsRoot) {
    if (-not (Test-Path -LiteralPath $ProjectsRoot)) { return $null }
    $files = foreach ($dir in Get-ChildItem -LiteralPath $ProjectsRoot -Directory -ErrorAction SilentlyContinue) {
        Get-ChildItem -LiteralPath $dir.FullName -Filter '*.jsonl' -File -ErrorAction SilentlyContinue |
            Where-Object { $_.LastWriteTimeUtc -gt $BootUtc }
    }
    foreach ($file in $files) {
        $launchCwd = $null
        foreach ($line in Get-Content -LiteralPath $file.FullName -TotalCount 40 -Encoding UTF8 -ErrorAction SilentlyContinue) {
            if ($line -match '"cwd":"((?:[^"\\]|\\.)*)"') { $launchCwd = $Matches[1] -replace '\\\\', '\'; break }
        }
        if (-not $launchCwd) {
            if (-not $script:NoCwdWarned.ContainsKey($file.FullName)) {
                $script:NoCwdWarned[$file.FullName] = $true
                Write-Log "WARN" "[boot-cycle] Transcript $($file.Name) has no cwd in its first 40 lines; skipped."
            }
            continue
        }
        if ((($launchCwd.TrimEnd('\', '/') -split '[\\/]')[-1]) -ne $Workspace) { continue }
        foreach ($line in Get-Content -LiteralPath $file.FullName -Tail 60 -Encoding UTF8 -ErrorAction SilentlyContinue) {
            if ($line -notmatch '"type":"(user|assistant)"') { continue }
            $entry = if ($line -match '"entrypoint":"([^"]+)"') { $Matches[1] } else { 'unknown' }
            if ($entry -like 'sdk-*') { continue }
            if ($line -notmatch '"timestamp":"([^"]+)"') { continue }
            $at = [DateTimeOffset]::MinValue
            if (-not [DateTimeOffset]::TryParse($Matches[1], [cultureinfo]::InvariantCulture, [System.Globalization.DateTimeStyles]::AssumeUniversal, [ref]$at)) { continue }
            if ($at.UtcDateTime -gt $BootUtc) {
                return "session $($file.BaseName.Split('-')[0]) ($entry)"
            }
        }
    }
    return $null
}

function Get-LaneRepriseSignal([string]$Workspace, [datetime]$BootUtc, $Messages, [string]$Machine) {
    foreach ($msg in @($Messages)) {
        if ($msg.author.machineId -ne $Machine -or $msg.author.workspace -ne $Workspace) { continue }
        # Header position only: a message that merely quotes the tag does not yield the lane.
        if ($msg.content -notmatch '(?m)^\s*(?:#{1,3}\s+)?(?:\*\*)?\[REPRISE\]') { continue }
        $at = [DateTimeOffset]::MinValue
        if (-not [DateTimeOffset]::TryParse([string]$msg.timestamp, [cultureinfo]::InvariantCulture, [System.Globalization.DateTimeStyles]::AssumeUniversal, [ref]$at)) { continue }
        if ($at.UtcDateTime -gt $BootUtc) { return "[REPRISE] at $($at.UtcDateTime.ToString('HH:mm'))Z" }
    }
    return $null
}

function Get-LaneLiveSignal([string]$Workspace) {
    $bc = $script:BootCycle
    $signal = Get-LaneTranscriptSignal $Workspace $bc.BootUtc $bc.ProjectsRoot
    if ($signal) { return $signal }
    try {
        return Get-LaneRepriseSignal $Workspace $bc.BootUtc (Read-DashboardMessages $Workspace) $bc.Machine
    } catch {
        Write-Log "WARN" "[boot-cycle] [$Workspace] Dashboard unreadable, [REPRISE] not checked: $_"
        return $null
    }
}

function Get-BootCycleLaneState([string]$Workspace) {
    $lanes = $script:BootCycle.State.lanes
    if (-not $lanes.ContainsKey($Workspace)) { $lanes[$Workspace] = @{ lastStart = 0; runs = 0; yielded = '' } }
    return $lanes[$Workspace]
}

# The due lane with the oldest due time that nobody holds; lanes found held yield on the way.
function Get-BootCycleNextLane([datetime]$NowUtc) {
    $bc = $script:BootCycle
    $first = $bc.BootUtc.AddMinutes($bc.Config.GraceMinutes)
    if ($NowUtc -lt $first -or $NowUtc -ge $bc.BootUtc.AddHours($bc.Config.MaxHours)) { return $null }
    $due = foreach ($lane in $bc.Config.Lanes) {
        $st = Get-BootCycleLaneState $lane.Workspace
        if ($st.yielded) { continue }
        $at = if ($st.lastStart -eq 0) { $first } else { (ConvertFrom-UnixSeconds $st.lastStart).AddHours($lane.CadenceHours) }
        if ($at -le $NowUtc) { [pscustomobject]@{ Lane = $lane; DueAt = $at; Order = [array]::IndexOf($bc.Config.Lanes, $lane) } }
    }
    foreach ($candidate in @($due | Sort-Object DueAt, Order)) {
        $ws = $candidate.Lane.Workspace
        $signal = Get-LaneLiveSignal $ws
        if (-not $signal) { return $candidate.Lane }
        (Get-BootCycleLaneState $ws).yielded = $signal
        Write-Log "INFO" "[boot-cycle] [$ws] Lane yielded until the next boot: $signal."
        Save-BootCycleState
    }
    return $null
}

function Initialize-BootCycle {
    param(
        [string]$ConfigPath, [string]$LockDir, [string]$SpawnScript, [string]$McpConfig,
        [string]$Machine, [switch]$DryRun,
        [string]$ProjectsRoot = (Join-Path $env:USERPROFILE '.claude/projects')
    )
    $script:BootCycle = $null
    $config = Read-BootCycleConfig $ConfigPath
    if ($null -eq $config) { return }
    if ($DryRun) { $config.DryRun = $true }
    try {
        $bootUtc = Get-BootTimeUtc
    } catch {
        Write-Log "WARN" "[boot-cycle] Boot time unreadable, feature off: $_"
        return
    }
    $statePath = Join-Path $LockDir 'boot-cycle-state.json'
    $script:BootCycle = @{
        Config = $config; BootUtc = $bootUtc; Machine = $Machine
        State = Read-BootCycleState $statePath $bootUtc
        StatePath = $statePath
        StopFile = Join-Path $LockDir 'boot-cycle.stop'
        ProjectsRoot = $ProjectsRoot
        SpawnScript = $SpawnScript; McpConfig = $McpConfig
        StopLogged = $false
    }
    Write-Log "INFO" ("[boot-cycle] On: boot {0:yyyy-MM-ddTHH:mm}Z, lanes {1}, grace {2}min, max {3}h, dryRun={4}, stop file {5}" -f `
        $bootUtc, (($config.Lanes | ForEach-Object { $_.Workspace }) -join ', '), $config.GraceMinutes, $config.MaxHours, $config.DryRun, $script:BootCycle.StopFile)
}

function Send-BootCycleNotice([string]$StartedWorkspace, [int]$MinutesAfterBoot) {
    $bc = $script:BootCycle
    if ($bc.State.infoPosted) { return }
    $status = foreach ($lane in $bc.Config.Lanes) {
        $ws = $lane.Workspace
        $yielded = (Get-BootCycleLaneState $ws).yielded
        if ($ws -eq $StartedWorkspace) { "- $ws : premier cycle lancé à boot+$MinutesAfterBoot min" }
        elseif ($yielded) { "- $ws : rien à faire ($yielded)" }
        else { "- $ws : en attente de son tour" }
    }
    $content = @(
        "[INFO][BOOT-CYCLE][#4343] Redémarrage du $($bc.BootUtc.ToString('yyyy-MM-dd HH:mm'))Z : aucune session, l'écouteur relance les cycles."
        $status
        "Arrêt immédiat : créer le fichier ``$($bc.StopFile)``."
    ) -join "`r`n"
    try {
        Write-MachineDashboardMessage $MachineDashboardFile $bc.Machine $content | Out-Null
        $bc.State.infoPosted = $true
    } catch {
        Write-Log "WARN" "[boot-cycle] Machine dashboard notice failed (will retry at the next start): $_"
    }
}

# Called from the main loop. Starts at most one cycle, only when the worker slot is free.
function Invoke-BootCycleTick([datetime]$NowUtc) {
    $bc = $script:BootCycle
    if ($null -eq $bc) { return }
    if ($null -ne $script:ActiveWake) {
        $active = $script:ActiveWake
        if ($active.Kind -eq 'boot' -and -not $active.YieldRequested) {
            $signal = Get-LaneLiveSignal $active.Workspace
            if ($signal) {
                # This signal is unique to this worker; do not stop any other lane.
                [System.IO.File]::WriteAllText($active.LaneStopFile, 'yield')
                $active.YieldRequested = $true
                (Get-BootCycleLaneState $active.Workspace).yielded = $signal
                Write-Log "INFO" "[boot-cycle] [$($active.Workspace)] Lane yielded; stopping active cycle: $signal."
                Save-BootCycleState
            }
        }
        return
    }
    if (Test-Path -LiteralPath $bc.StopFile) {
        if (-not $bc.StopLogged) {
            $bc.StopLogged = $true
            Write-Log "INFO" "[boot-cycle] Stop file present, no cycle is started."
        }
        return
    }
    $bc.StopLogged = $false

    $lane = Get-BootCycleNextLane $NowUtc
    if ($null -eq $lane) { return }
    $ws = $lane.Workspace
    $st = Get-BootCycleLaneState $ws
    $wsPath = Resolve-WorkspacePath $ws
    if ([string]::IsNullOrEmpty($wsPath)) {
        $st.yielded = 'no workspace path'
        Write-Log "WARN" "[boot-cycle] [$ws] No workspace path: map it in workspace-paths.json. Lane skipped until the next boot."
        Save-BootCycleState
        return
    }
    if (-not (Test-CooldownOk $ws)) { return }

    $minutes = [int]($NowUtc - $bc.BootUtc).TotalMinutes
    $st.lastStart = ConvertTo-UnixSeconds $NowUtc
    $st.runs++
    if ($bc.Config.DryRun) {
        Write-Log "DRYRUN" "[boot-cycle] [$ws] Would start cycle $($st.runs) at boot+${minutes}min (cwd=$wsPath)."
        return
    }

    $payloadFile = Join-Path ([System.IO.Path]::GetTempPath()) "boot-cycle-payload-$ws-$([guid]::NewGuid().ToString('N').Substring(0,8)).json"
    $payload = @{
        timestamp = $NowUtc.ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'")
        author    = @{ machineId = $bc.Machine; workspace = 'listener' }
        content   = $lane.Prompt
    } | ConvertTo-Json -Depth 4
    [System.IO.File]::WriteAllText($payloadFile, $payload, [System.Text.UTF8Encoding]::new($false))

    $laneStopFile = "$payloadFile.stop"
    $spawnArgs = @(
        "-Workspace", $ws, "-McpConfig", $bc.McpConfig, "-WorkspacePath", $wsPath,
        "-MessagePayloadFile", $payloadFile, "-TimeoutMinutes", [string]$lane.TimeoutMinutes,
        "-BootCycle", "-StopFile", $bc.StopFile, "-LaneStopFile", $laneStopFile
    )
    if ($lane.Model) { $spawnArgs += @("-Model", $lane.Model) }

    Set-LastSpawn $ws
    $psHost = if (Get-Command pwsh -ErrorAction SilentlyContinue) { 'pwsh' } else { 'powershell' }
    $job = Start-WakeWorker $psHost $bc.SpawnScript $spawnArgs
    $script:ActiveWake = @{
        Kind = 'boot'; Job = $job; Workspace = $ws; Timestamp = $null
        LaneStopFile = $laneStopFile; YieldRequested = $false
        IsVibe = $false; Remaining = 0; ExitCode = $null
    }
    Write-Log "INFO" "[boot-cycle] [$ws] Cycle $($st.runs) started at boot+${minutes}min."
    Send-BootCycleNotice $ws $minutes
    Save-BootCycleState
}
