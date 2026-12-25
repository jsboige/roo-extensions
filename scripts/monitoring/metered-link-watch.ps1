<#
.SYNOPSIS
    Alert the fleet when a machine pulls heavy traffic over a metered (billed) link.

.DESCRIPTION
    Bandwidth leak of 2026-10-26: about 20 GB went over a billed phone hotspot in
    two hours and no agent noticed. Windows data usage (SRUM) cannot be the
    instrument: traffic NATed into WSL never reaches its per-app counters
    (measured on ai-01 since boot: 887 GB received by the adapter and absent
    from SRUM, equal within 0.2 % to what the host forwarded to the WSL VM).

    This watch reads the RAW byte counters of the adapter that carries the
    internet profile, so VM, container and CI-runner traffic all count. Each
    run compares them with the previous sample kept in -StatePath. When the
    link is metered and the volume since the previous sample reaches
    -ThresholdMB, it posts a [WARN] on the GLOBAL dashboard through
    rsm-dashboard-append.mjs (deterministic, no LLM spawned), at most once per
    -CooldownMinutes.

    The ALERT also names the SOURCE of that volume, read at alert time over the
    same window (rx#5766): Windows counts a profile's usage in total
    (GetNetworkUsageAsync) and per application (GetAttributedNetworkUsageAsync),
    and traffic NATed into a VM is in the total and in no application. When at
    least half of what Windows counted belongs to no application and a VM host
    process runs (-VmProcessPattern), the VM is named; when applications account
    for the window, the largest one is; when neither, nothing is named for the
    volume. When Windows counted less than half of the adapter volume, or its
    usage API did not answer, the alert says the source could not be attributed
    this run instead of guessing.

    Run it every 15 minutes from a user scheduled task, under Windows
    PowerShell 5.1. The WinRT connection-cost API does not exist in pwsh 7:
    there the probe throws and the run exits 2, BEFORE any classification --
    there is no degraded fallback to -MeteredProfiles.

    An ALERT travels over two independent channels. Channel 1 is the [WARN]
    append on the global dashboard. Channel 2 is a HIGH RooSync message to the
    seat's Maintenance lane (<machine>:Maintenance, from
    <machine>:roo-extensions) through send-roosync-message.mjs. The second
    channel exists because a global [WARN] can be buried within minutes: on
    2026-12-19 the 20:47:13Z alert was already the 7th entry from the end of
    the global dashboard -- six messages had been posted in under 15 minutes
    (Maintenance#180). A failure of one channel does not stop the other, and
    LastAlertEpoch advances when at least one of them exited 0.

.PARAMETER ThresholdMB
    Volume (Rx + Tx) since the previous sample that triggers the alert.

.PARAMETER MeteredProfiles
    Profile names (Wi-Fi SSID) treated as billed even when Windows reports the
    link as unrestricted. Default: $env:ROO_METERED_PROFILES (';'-separated).

.PARAMETER TetherAdapterPattern
    Regex on the adapter description. A matching adapter is a phone shared
    over USB, billed whatever Windows reports: the 2026-10-26 leak ran over
    "SAMSUNG Mobile USB Remote NDIS Network Device", a plain Ethernet link to
    Windows, with no Wi-Fi profile to list.

.PARAMETER VmProcessPattern
    Regex on process names. A running match is a VM host process, through
    which traffic NATed into a VM leaves the host: vmmem, vmmemWSL, wsl-pro.
    The ALERT names it as the source when Windows attributed little of the
    window to any application.

.PARAMETER NoAlert
    Measure and print the verdict, never post.

.NOTES
    Exit codes: 0 quiet or baseline, 3 alert, 2 WinRT unavailable (wrong engine).
    Install (user task, no elevation), from the checkout that holds this script:
      powershell -ExecutionPolicy Bypass -File scripts\monitoring\install-metered-link-watch-schtask.ps1
    Re-running it repairs the task in place and leaves its action alone. Do NOT
    install with a bare `schtasks /create`: Task Scheduler's defaults (no start
    on battery, stop on switch to battery, no catch-up of a missed run) make
    this watch blind away from mains power (measured 2026-11-25 on po-2027).

    State file -- the read contract of Maintenance's tick (Maintenance#180):
      path    %LOCALAPPDATA%\roo-extensions\metered-link-watch.json by default;
              -StatePath overrides it. JSON, UTF-8 without BOM, one object.
              Written at the end of every run that got a sample, QUIET and
              BASELINE included. A missing or unparsable file means "no sample
              yet".
      fields  Epoch               Unix seconds (UTC) of the sample
              AdapterId           identity of the followed adapter; two samples
                                  are compared only when AdapterId is the same
              Adapter             adapter name as Windows reports it ('Wi-Fi', ...)
              AdapterDescription  Windows adapter description
              Profile             internet profile name (the Wi-Fi SSID)
              CostType            Windows cost: Fixed | Variable | Unrestricted | Unknown
              Roaming, ApproachingLimit, OverLimit   Windows qualification flags
              CountersAvailable   $false = adapter counters unreadable this run;
                                  RxBytes/TxBytes are 0 and are NOT a measurement
              RxBytes, TxBytes    raw adapter counters (cumulative since the
                                  adapter started; they restart at zero on a
                                  reboot or a reconnect, which re-baselines the
                                  watch and makes that one run BASELINE, delta 0)
              LastAlertEpoch      Unix seconds of the last ALERT whose delivery
                                  succeeded (at least one channel exited 0);
                                  null or 0 when no alert was ever delivered
      Fields are additive: new ones may appear; the names and meanings above
      are stable for readers. See docs/harness/reference/metered-link-watch.md.
#>
param(
    [int]$ThresholdMB = 500,
    [int]$CooldownMinutes = 60,
    [string[]]$MeteredProfiles = @(),
    [string]$TetherAdapterPattern = '',
    [string]$VmProcessPattern = '',
    [string]$StatePath = '',
    [switch]$NoAlert
)

# The classification itself lives in link-qualification.ps1, shared with
# test-link-billed.ps1: one implementation, so the watch and the CI gate can
# never disagree about what "billed" means. This wrapper keeps the watch's own
# parameter shape (its tests call it that way).
$script:LinkHelperPath = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) 'link-qualification.ps1'
if (-not (Test-Path -LiteralPath $script:LinkHelperPath)) {
    throw "link-qualification.ps1 not found next to this script ($script:LinkHelperPath)"
}
. $script:LinkHelperPath
if (-not $TetherAdapterPattern) { $TetherAdapterPattern = $script:DefaultTetherAdapterPattern }
# The environment list is parsed by the shared helper, not here: a name typed
# with a space around it must still match the profile Windows reports.
if (-not $PSBoundParameters.ContainsKey('MeteredProfiles')) { $MeteredProfiles = Get-MeteredProfiles }

# Processes through which traffic NATed into a VM leaves the host. vmmemWSL is
# the WSL 2 VM on ai-01 (measured 25/12); po-2027 reports its VM as wsl-pro
# (Maintenance#696).
$script:DefaultVmProcessPattern = '^(vmmem.*|wsl-pro)$'
# The VM is named as the source from this share of what Windows counted in the
# window. Measured on po-2027 on 25/12: 98 % belongs to no application during a
# Lean build in WSL (Maintenance#696), under 1 % during the Drive (#695) and
# Ollama bursts, so half separates the two shapes.
$script:MeteredVmShareThreshold = 0.5
# Windows must have counted this share of the adapter volume for its account to
# be read as covering the window. Below it the usage API is blind or late on
# the profile (ai-01: 0 counted on a Hyper-V vEthernet carrying gigabytes).
$script:MeteredUsageCoverageThreshold = 0.5
if (-not $VmProcessPattern) { $VmProcessPattern = $script:DefaultVmProcessPattern }

function Test-MeteredLink {
    param([string]$CostType, [bool]$Roaming, [bool]$ApproachingLimit, [bool]$OverLimit,
          [string]$ProfileName, [string[]]$MeteredProfiles = @(),
          [string]$AdapterDescription = '', [string]$TetherAdapterPattern = $script:DefaultTetherAdapterPattern)
    $link = [pscustomobject]@{
        CostType = $CostType; Roaming = $Roaming; ApproachingDataLimit = $ApproachingLimit
        OverDataLimit = $OverLimit; ProfileName = $ProfileName; AdapterDescription = $AdapterDescription
    }
    return Test-LinkBilled -Link $link -MeteredProfiles $MeteredProfiles -TetherAdapterPattern $TetherAdapterPattern
}

# Counters restart at zero after a reboot or a reconnect, and a new adapter
# has its own: in both cases the delta is meaningless, so the sample becomes
# the new baseline instead of producing a negative or foreign volume.
function Get-LinkDelta {
    param($Previous, $Current)
    if (-not $Previous -or $Previous.AdapterId -ne $Current.AdapterId) {
        return [pscustomobject]@{ Status = 'BASELINE'; Bytes = 0; Minutes = 0 }
    }
    # A sample whose counters could not be read is not a measurement. Comparing
    # it with a real one would either invent a negative volume or, the other way
    # round, turn the next good sample into a huge false delta.
    $currentHasCounters = $true
    if ($null -ne $Current.PSObject.Properties['CountersAvailable']) {
        $currentHasCounters = [bool]$Current.CountersAvailable
    }
    $previousHasCounters = $true
    if ($null -ne $Previous.PSObject.Properties['CountersAvailable']) {
        $previousHasCounters = [bool]$Previous.CountersAvailable
    }
    if (-not $currentHasCounters -or -not $previousHasCounters) {
        return [pscustomobject]@{ Status = 'BASELINE'; Bytes = 0; Minutes = 0 }
    }
    $rx = [int64]$Current.RxBytes - [int64]$Previous.RxBytes
    $tx = [int64]$Current.TxBytes - [int64]$Previous.TxBytes
    if ($rx -lt 0 -or $tx -lt 0) {
        return [pscustomobject]@{ Status = 'BASELINE'; Bytes = 0; Minutes = 0 }
    }
    $minutes = ([int64]$Current.Epoch - [int64]$Previous.Epoch) / 60
    return [pscustomobject]@{ Status = 'DELTA'; Bytes = $rx + $tx; Minutes = [math]::Round($minutes, 1) }
}

function Get-WatchVerdict {
    param([bool]$Metered, $Delta, [int64]$ThresholdBytes, $LastAlertEpoch, [int64]$NowEpoch, [int]$CooldownMinutes)
    if (-not $Metered -or $Delta.Status -ne 'DELTA' -or $Delta.Bytes -lt $ThresholdBytes) { return 'QUIET' }
    if ($LastAlertEpoch -and ($NowEpoch - [int64]$LastAlertEpoch) -lt $CooldownMinutes * 60) { return 'COOLDOWN' }
    return 'ALERT'
}

function ConvertTo-MbText {
    # The unit of the alert: 1MB here is the same 1048576 bytes as in its volume.
    param([int64]$Bytes)
    return "$([int64][math]::Round($Bytes / 1MB)) MB"
}

function Get-ExceptionMessage {
    # A failed WinRT operation surfaces as an AggregateException whose message
    # says nothing; the reason is one level down.
    param($ErrorRecord)
    $exception = $ErrorRecord.Exception
    while ($exception.InnerException) { $exception = $exception.InnerException }
    return $exception.Message
}

function Get-AttributionLabel {
    <#
    .SYNOPSIS
        The name of an application in a Windows usage row.
    .DESCRIPTION
        Windows names a packaged application (AttributionName). A Win32 program
        has no name, only the path of its executable (AttributionId), and a
        system service an id such as System\SMB. The leaf of that path without
        its .exe gives the names the seats' measurements already use: node, gh,
        code, googledrivefs.
    #>
    param($Row)
    if ($Row.AttributionName) { return "$($Row.AttributionName)" }
    $leaf = ("$($Row.AttributionId)" -split '\\')[-1]
    return ($leaf -replace '\.exe$', '')
}

function Group-UsageByApplication {
    <#
    .SYNOPSIS
        Merges Windows usage rows into one total per application, largest first.
    #>
    param([object[]]$Rows = @())
    $apps = foreach ($group in ($Rows | Where-Object { $_ } | Group-Object { Get-AttributionLabel $_ })) {
        [pscustomobject]@{
            Name  = $group.Name
            Bytes = [int64](($group.Group | ForEach-Object { [int64]$_.BytesReceived + [int64]$_.BytesSent } | Measure-Object -Sum).Sum)
        }
    }
    $sorted = @($apps | Sort-Object Bytes -Descending)
    [pscustomobject]@{
        Apps            = $sorted
        AttributedBytes = [int64](($sorted | ForEach-Object { $_.Bytes } | Measure-Object -Sum).Sum)
        TopApp          = if ($sorted.Count -gt 0) { $sorted[0] } else { $null }
    }
}

function Get-UsageAttribution {
    <#
    .SYNOPSIS
        What Windows counted on the internet profile over a window: in total, and per application.
    .DESCRIPTION
        Two SRUM-backed WinRT calls on the internet profile, Windows PowerShell
        5.1 only (the type accelerator does not exist in pwsh 7):
        GetNetworkUsageAsync for the profile total, GetAttributedNetworkUsageAsync
        per application. Granularity is Total: one row for the window whatever
        its length (measured equal to the per-minute and per-hour sums on ai-01
        over 3, 12 and 62 minutes, 25/12).

        Traffic NATed into a VM is in the total and in no application: the
        difference is what Get-WatchTrafficSource reads. A profile Windows
        records no usage for answers zero, not an error, so the caller compares
        the total with the adapter volume before trusting either number.

        ProfileBytes is $null when the total call did not answer; Apps is $null
        when the per-application call did not answer, and the difference cannot
        be computed. Error says which call failed. This function never throws:
        an alert must not be lost because its source could not be read.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][int64]$StartEpoch,
        [Parameter(Mandatory = $true)][int64]$EndEpoch
    )
    $result = [pscustomobject]@{
        ProfileName = ''; WindowSeconds = [int64]$EndEpoch - $StartEpoch
        ProfileBytes = $null; Apps = $null; AttributedBytes = 0; TopApp = $null; Error = ''
    }
    try {
        $null = [Windows.Networking.Connectivity.NetworkInformation, Windows.Networking.Connectivity, ContentType = WindowsRuntime]
        Add-Type -AssemblyName System.Runtime.WindowsRuntime
        $profile = [Windows.Networking.Connectivity.NetworkInformation]::GetInternetConnectionProfile()
        $states = New-Object Windows.Networking.Connectivity.NetworkUsageStates
        $states.Roaming = [Windows.Networking.Connectivity.TriStates]::DoNotCare
        $states.Shared = [Windows.Networking.Connectivity.TriStates]::DoNotCare
    } catch {
        $result.Error = "Windows usage API unavailable: $(Get-ExceptionMessage $_)"
        return $result
    }
    if (-not $profile) { $result.Error = 'no internet profile'; return $result }
    $result.ProfileName = "$($profile.ProfileName)"
    $start = [DateTimeOffset]::FromUnixTimeSeconds($StartEpoch)
    $end = [DateTimeOffset]::FromUnixTimeSeconds($EndEpoch)
    $asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    } | Select-Object -First 1
    try {
        $operation = $profile.GetNetworkUsageAsync($start, $end, [Windows.Networking.Connectivity.DataUsageGranularity]::Total, $states)
        $task = $asTask.MakeGenericMethod([System.Collections.Generic.IReadOnlyList[Windows.Networking.Connectivity.NetworkUsage]]).Invoke($null, @($operation))
        $null = $task.Wait(10000)
        if (-not $task.IsCompleted) { throw 'Windows usage API did not answer within 10 s' }
        $result.ProfileBytes = [int64](($task.Result | ForEach-Object { [int64]$_.BytesReceived + [int64]$_.BytesSent } | Measure-Object -Sum).Sum)
    } catch {
        $result.Error = "profile total: $(Get-ExceptionMessage $_)"
    }
    try {
        $operation = $profile.GetAttributedNetworkUsageAsync($start, $end, $states)
        $task = $asTask.MakeGenericMethod([System.Collections.Generic.IReadOnlyList[Windows.Networking.Connectivity.AttributedNetworkUsage]]).Invoke($null, @($operation))
        $null = $task.Wait(10000)
        if (-not $task.IsCompleted) { throw 'Windows usage API did not answer within 10 s' }
        $grouped = Group-UsageByApplication -Rows @($task.Result)
        $result.Apps = $grouped.Apps
        $result.AttributedBytes = $grouped.AttributedBytes
        $result.TopApp = $grouped.TopApp
    } catch {
        $result.Error = ("$($result.Error) per application: $(Get-ExceptionMessage $_)").Trim()
    }
    return $result
}

function Get-VmHostProcess {
    <#
    .SYNOPSIS
        The running VM host processes, through which traffic NATed into a VM leaves the host.
    #>
    param([string]$Pattern = $script:DefaultVmProcessPattern)
    if (-not $Pattern) { return @() }
    return @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Name -match $Pattern } |
        Sort-Object Name, Id | Select-Object Name, Id)
}

function Get-WatchTrafficSource {
    <#
    .SYNOPSIS
        Names the source of an ALERT volume from what Windows counted in the same window.
    .DESCRIPTION
        AdapterBytes is the raw adapter delta the alert carries; Usage is what
        Get-UsageAttribution read over the same window; VmProcesses what
        Get-VmHostProcess found running. The verdict, in order:
          VM            at least -VmShareThreshold of what Windows counted
                        belongs to no application, and a VM host process runs;
          UNATTRIBUTED  the same share belongs to no application and no VM host
                        process runs: nothing is named for it;
          APP           otherwise the largest Windows application is named;
          UNMEASURED    Windows counted less than -CoverageThreshold of the
                        adapter volume, or its usage API did not answer.
        This bounds a VM's share, it does not measure it: anything Windows
        counts and attributes to no application (a service, a VM the pattern
        does not know) is in the difference.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][int64]$AdapterBytes,
        $Usage,
        [object[]]$VmProcesses = @(),
        [double]$VmShareThreshold = $script:MeteredVmShareThreshold,
        [double]$CoverageThreshold = $script:MeteredUsageCoverageThreshold
    )
    $vmText = (@($VmProcesses | Where-Object { $_ } | ForEach-Object { "$($_.Name) pid $($_.Id)" }) -join ', ')
    $vmClause = if ($vmText) { "VM host process running: $vmText" } else { 'no VM host process running' }
    $measured = ($Usage -and $null -ne $Usage.PSObject.Properties['ProfileBytes'] -and $null -ne $Usage.ProfileBytes -and
        $null -ne $Usage.PSObject.Properties['Apps'] -and $null -ne $Usage.Apps)
    if (-not $measured -or $AdapterBytes -le 0) {
        $why = if ($Usage -and $Usage.PSObject.Properties['Error'] -and $Usage.Error) { " ($($Usage.Error))" } else { '' }
        return [pscustomobject]@{ Kind = 'UNMEASURED'; Text = "not attributable this run -- Windows gave no account of the window$why; $vmClause" }
    }
    if ($Usage.ProfileBytes -lt $CoverageThreshold * $AdapterBytes) {
        $text = "not attributable this run -- Windows counted only $(ConvertTo-MbText $Usage.ProfileBytes) of the $(ConvertTo-MbText $AdapterBytes) " +
            "measured on the adapter in this window; $vmClause"
        return [pscustomobject]@{ Kind = 'UNMEASURED'; Text = $text }
    }
    $gap = [math]::Max([int64]0, [int64]($Usage.ProfileBytes - $Usage.AttributedBytes))
    $share = if ($Usage.ProfileBytes -gt 0) { [int][math]::Round(100 * $gap / $Usage.ProfileBytes) } else { 0 }
    $topText = if ($Usage.TopApp) { "$($Usage.TopApp.Name) $(ConvertTo-MbText $Usage.TopApp.Bytes)" } else { 'none' }
    $totalText = ConvertTo-MbText $Usage.ProfileBytes
    # Most of the window belongs to no application: a running VM host process
    # explains it, nothing else is named for it.
    if ($Usage.ProfileBytes -gt 0 -and $gap -ge $VmShareThreshold * $Usage.ProfileBytes) {
        if (-not $vmText) {
            $text = "$(ConvertTo-MbText $gap) of the $totalText Windows counted in this window belongs to no Windows application and no VM host process " +
                "is running; top Windows application: $topText"
            return [pscustomobject]@{ Kind = 'UNATTRIBUTED'; Text = $text }
        }
        $text = "VM ($vmText) -- $(ConvertTo-MbText $gap) of the $totalText Windows counted in this window belongs to no Windows application " +
            "($share %); top Windows application: $topText"
        return [pscustomobject]@{ Kind = 'VM'; Text = $text }
    }
    if ($Usage.TopApp) {
        $text = "Windows application $($Usage.TopApp.Name) -- $(ConvertTo-MbText $Usage.TopApp.Bytes) of the $totalText Windows counted in this window; " +
            "$(ConvertTo-MbText $gap) belongs to no application ($share %)"
        return [pscustomobject]@{ Kind = 'APP'; Text = $text }
    }
    return [pscustomobject]@{ Kind = 'UNATTRIBUTED'; Text = "$(ConvertTo-MbText $gap) of the $totalText Windows counted in this window belongs to no Windows application; $vmClause" }
}

function New-WatchAlert {
    <#
    .SYNOPSIS
        Both deliveries of one ALERT: the dashboard [WARN] and the RooSync DM.
    .DESCRIPTION
        One measurement, two channels (Maintenance#180, 19/12): the [WARN]
        append on the global dashboard, and a HIGH RooSync message to the seat's
        Maintenance lane so the alert cannot be buried under other global
        traffic. Both carry the same wording, the measured source included
        (rx#5766): the volume alone never said whether a VM or a Windows
        application pulled it.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$Machine,
        [Parameter(Mandatory = $true)][int]$Mb,
        [Parameter(Mandatory = $true)][double]$Minutes,
        [Parameter(Mandatory = $true)][string]$Profile,
        [Parameter(Mandatory = $true)][string]$Adapter,
        [Parameter(Mandatory = $true)][string]$CostType,
        [Parameter(Mandatory = $true)]$Source
    )
    $content = "[WARN] Metered link: $Machine pulled $Mb MB in $Minutes min over '$Profile' " +
        "(adapter $Adapter, Windows cost $CostType). Source: $($Source.Text). Pause CI runners, indexing and syncs while on this link."
    [pscustomobject]@{
        Content         = $content
        RooSyncFrom     = "$($Machine):roo-extensions"
        RooSyncTo       = "$($Machine):Maintenance"
        RooSyncSubject  = "metered-link ALERT: $Machine pulled $Mb MB in $Minutes min over '$Profile'"
        RooSyncBody     = $content
        RooSyncPriority = 'HIGH'
        RooSyncTags     = @('metered-link', 'alert')
    }
}

function Send-WatchAlert {
    <#
    .SYNOPSIS
        Delivers one ALERT over both channels; says whether at least one accepted it.
    .DESCRIPTION
        Channel 1 posts the [WARN] on the global dashboard (rsm-dashboard-append.mjs);
        channel 2 sends the HIGH RooSync message to the seat's Maintenance lane
        (send-roosync-message.mjs). The two channels are independent: a failure
        of one does not stop the other. Delivered is $true as soon as one channel
        exited 0 -- the caller advances LastAlertEpoch on it and only on it.

        -Invoke is the seam the Pester suite stubs: it receives the script path
        and its arguments and returns the exit code. The default runs node and
        sends what node printed to the host, so the caller reads one int back.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)] $Alert,
        [Parameter(Mandatory = $true)][string]$Machine,
        [Parameter(Mandatory = $true)][string]$MessageId,
        [Parameter(Mandatory = $true)][string]$DashboardScript,
        [Parameter(Mandatory = $true)][string]$RooSyncScript,
        [scriptblock]$Invoke = {
            param([string]$Script, [string[]]$Arguments)
            & node $Script @Arguments | ForEach-Object { Write-Host $_ }
            return $LASTEXITCODE
        }
    )
    $dashboardArgs = @('--machine', $Machine, '--dashboard', 'global', '--message-id', $MessageId,
        '--author-workspace', 'roo-extensions', '--content', $Alert.Content)
    $rooSyncArgs = @('--from', $Alert.RooSyncFrom, '--to', $Alert.RooSyncTo, '--subject', $Alert.RooSyncSubject,
        '--body', $Alert.RooSyncBody, '--priority', $Alert.RooSyncPriority, '--tags', ($Alert.RooSyncTags -join ','))

    $dashboardExit = -1
    $dashboardError = ''
    try {
        $dashboardExit = [int](& $Invoke $DashboardScript $dashboardArgs)
    } catch {
        $dashboardError = $_.Exception.Message
    }
    $rooSyncExit = -1
    $rooSyncError = ''
    try {
        $rooSyncExit = [int](& $Invoke $RooSyncScript $rooSyncArgs)
    } catch {
        $rooSyncError = $_.Exception.Message
    }

    [pscustomobject]@{
        DashboardExit  = $dashboardExit
        RooSyncExit    = $rooSyncExit
        Delivered      = ($dashboardExit -eq 0 -or $rooSyncExit -eq 0)
        DashboardError = $dashboardError
        RooSyncError   = $rooSyncError
    }
}

function Get-InternetLinkSample {
    # The profile read is shared with test-link-billed.ps1 (link-qualification.ps1),
    # so the watch and the CI gate qualify a link the same way.
    $link = Get-LinkProfileInfo
    if (-not $link) { return $null }
    # An adapter that cannot be resolved leaves the counters unreadable, but the
    # cost type, the profile name and the flags still qualify the link: losing
    # the whole sample would hide a metered link behind a lookup hiccup.
    $stats = $null
    if ($link.AdapterName) {
        try { $stats = Get-NetAdapterStatistics -Name $link.AdapterName -ErrorAction Stop } catch { $stats = $null }
    }
    return [pscustomobject]@{
        Epoch = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds(); AdapterId = $link.AdapterId
        Adapter = $link.AdapterName
        AdapterDescription = $link.AdapterDescription; Profile = $link.ProfileName; CostType = $link.CostType
        Roaming = $link.Roaming
        ApproachingLimit = $link.ApproachingDataLimit; OverLimit = $link.OverDataLimit
        CountersAvailable = [bool]$stats
        RxBytes = if ($stats) { [int64]$stats.ReceivedBytes } else { 0 }
        TxBytes = if ($stats) { [int64]$stats.SentBytes } else { 0 }
    }
}

if ($MyInvocation.InvocationName -eq '.') { return }
if (-not $StatePath) { $StatePath = Join-Path $env:LOCALAPPDATA 'roo-extensions\metered-link-watch.json' }

try { $sample = Get-InternetLinkSample } catch { Write-Output "[metered-link-watch] $($_.Exception.Message)"; exit 2 }
if (-not $sample) { Write-Output '[metered-link-watch] no internet profile -- nothing to measure'; exit 0 }

$state = $null
if (Test-Path $StatePath) { try { $state = Get-Content $StatePath -Raw | ConvertFrom-Json } catch { } }
$metered = Test-MeteredLink -CostType $sample.CostType -Roaming $sample.Roaming -ApproachingLimit $sample.ApproachingLimit `
    -OverLimit $sample.OverLimit -ProfileName $sample.Profile -MeteredProfiles $MeteredProfiles `
    -AdapterDescription $sample.AdapterDescription -TetherAdapterPattern $TetherAdapterPattern
$delta = Get-LinkDelta -Previous $state -Current $sample
$lastAlert = if ($state) { $state.LastAlertEpoch } else { $null }
$verdict = Get-WatchVerdict -Metered $metered -Delta $delta -ThresholdBytes ([int64]$ThresholdMB * 1MB) `
    -LastAlertEpoch $lastAlert -NowEpoch $sample.Epoch -CooldownMinutes $CooldownMinutes

$mb = [math]::Round($delta.Bytes / 1MB)
Write-Output ("[metered-link-watch] {0} profile='{1}' adapter='{2}' cost={3} metered={4} delta={5} MB in {6} min" -f `
    $verdict, $sample.Profile, $sample.Adapter, $sample.CostType, $metered, $mb, $delta.Minutes)
if ($sample.CountersAvailable -eq $false) {
    # The link is still qualified (cost, profile, adapter), but the volume could
    # not be measured. Say so: a watch that cannot count must not look like a
    # watch that counted nothing.
    Write-Output "[metered-link-watch] WARNING adapter counters unreadable for '$($sample.Adapter)' -- volume not measured this run"
}

if ($verdict -eq 'ALERT') {
    # The source is read over the alert's own window (ALERT implies a previous
    # sample). A probe that fails must not cost the alert: the wording then
    # says the source was not attributable this run.
    $usage = $null
    try { $usage = Get-UsageAttribution -StartEpoch ([int64]$state.Epoch) -EndEpoch $sample.Epoch } catch { $usage = [pscustomobject]@{ Error = (Get-ExceptionMessage $_) } }
    $vmProcesses = @()
    try { $vmProcesses = @(Get-VmHostProcess -Pattern $VmProcessPattern) } catch { $vmProcesses = @() }
    $source = Get-WatchTrafficSource -AdapterBytes $delta.Bytes -Usage $usage -VmProcesses $vmProcesses
    Write-Output "[metered-link-watch] source ($($source.Kind)): $($source.Text)"
}

if ($verdict -eq 'ALERT' -and -not $NoAlert) {
    $machine = if ($env:ROOSYNC_MACHINE_ID) { $env:ROOSYNC_MACHINE_ID.ToLowerInvariant() } else { $env:COMPUTERNAME.ToLowerInvariant() }
    $alert = New-WatchAlert -Machine $machine -Mb $mb -Minutes $delta.Minutes -Profile $sample.Profile `
        -Adapter $sample.Adapter -CostType $sample.CostType -Source $source
    $rsmRoot = if ($env:RSM_SERVER_ROOT) { $env:RSM_SERVER_ROOT } else { Join-Path $PSScriptRoot '..\..\mcps\internal\servers\roo-state-manager' }
    $msgId = "$($machine):metered-watch:" + [DateTime]::UtcNow.ToString('yyyyMMddTHHmm')
    $delivery = Send-WatchAlert -Alert $alert -Machine $machine -MessageId $msgId `
        -DashboardScript ([System.IO.Path]::GetFullPath((Join-Path $rsmRoot 'scripts\rsm-dashboard-append.mjs'))) `
        -RooSyncScript ([System.IO.Path]::GetFullPath((Join-Path $rsmRoot 'scripts\send-roosync-message.mjs')))
    if ($delivery.DashboardExit -ne 0) {
        $why = if ($delivery.DashboardError) { " -- $($delivery.DashboardError)" } else { '' }
        Write-Output "[metered-link-watch] dashboard post failed (exit $($delivery.DashboardExit))$why"
    }
    if ($delivery.RooSyncExit -ne 0) {
        $why = if ($delivery.RooSyncError) { " -- $($delivery.RooSyncError)" } else { '' }
        Write-Output "[metered-link-watch] RooSync notification failed (exit $($delivery.RooSyncExit))$why"
    }
    if ($delivery.Delivered) { $lastAlert = $sample.Epoch }
}

$sample | Add-Member -NotePropertyName LastAlertEpoch -NotePropertyValue $lastAlert -Force
$dir = Split-Path $StatePath -Parent
if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
[System.IO.File]::WriteAllText($StatePath, ($sample | ConvertTo-Json), (New-Object System.Text.UTF8Encoding($false)))
if ($verdict -eq 'ALERT') { exit 3 }
exit 0
