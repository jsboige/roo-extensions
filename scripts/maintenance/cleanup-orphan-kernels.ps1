<#
.SYNOPSIS
    Reaps Jupyter kernel processes that outlived the process which launched them (#5085).

.DESCRIPTION
    A Jupyter kernel is only reachable through the client that started it (the
    jupyter-papermill MCP server, a Jupyter server, a notebook runner). The MCP
    server keeps its kernels in an IN-PROCESS registry
    (papermill_mcp/core/jupyter_manager.py -> JupyterManager._kernel_info): when
    that process exits without stopping a kernel, the kernel survives with no
    owner left, and `cleanup_all_kernels` in any later server instance reports
    0 -- the registry died with the process that held it.

    WHY cleanup_all_kernels CANNOT SEE THEM (verified on the submodule at
    70e082212a5d6a585325cf34767337dfe61b6a02, jupyter-papermill-mcp-server):
      - papermill_mcp/core/jupyter_manager.py:180  -- the registry is a plain
        in-memory dict of the RUNNING process;
      - papermill_mcp/core/jupyter_manager.py:1335 -- list_active_kernels()
        reads that dict only;
      - papermill_mcp/services/kernel_service.py:832 -- the kernel service
        lists active kernels from that same in-process manager;
      - papermill_mcp/tools/execution_tools.py:285-296 -- the cleanup_all_kernels
        TOOL only calls cleanup_kernels() on the kernels of THIS instance;
      - papermill_mcp/main.py:239-252 -- the real cleanup runs in the shutdown
        `finally`, so it only ever fires on a GRACEFUL exit;
      - papermill_mcp/services/notebook_service.py:580-597 -- the stateless
        path of cleanup_all_kernels returns a HARDCODED count: 0.
    So a kernel whose launcher was killed leaves no trace in any registry: the
    only instrument that can see it is the PROCESS TABLE. That is why the
    durable remedy is a seat-level sweep and not a patch inside the MCP.

    Such kernels are the worst kind of leak: the Rust `evcxr` kernel is trimmed
    to a few MB of working set but keeps 1.5 GB of private COMMIT (po-2023,
    2026-12-01: 18 orphans holding 19.75 GB, 93.7 % of the seat commit limit).
    The seat looks memory-free while every allocation of any size starts failing
    with "not enough memory".

    DETECTION -- owner-based, not parent-based.
    Walking up from a kernel process through live ancestors, the walk only
    crosses WRAPPER processes (the kernel's own relay of the same image, the
    .NET `dotnet interactive jupyter` shim, a cmd.exe that relays a kernel, a
    conhost.exe console host). The first non-wrapper ancestor is the OWNER.
    The kernel is DEBRIS when that walk reaches a dead (or PID-reused) link
    before finding a live owner. A kernel whose owner is alive is never
    touched, whatever its age, count or memory.

    Why the parent-based rule is not enough:
      - a kernelspec whose real kernel is a grandchild (dotnet.exe ->
        dotnet-interactive.exe, evcxr relay -> evcxr worker) leaves the memory
        holder with a LIVE parent while its owner is already gone -- a
        "parent is dead" test misses it (that is the #3346 po-2025 repro 2);
      - a detached but WORKING tree (sk-agent driver -> papermill MCP ->
        kernel) would be wrongly reaped by a "chain is broken at the root" test.
    Both cases are live on ai-01 on 2026-12-04 and both are covered by the
    owner-based rule (measured: the 2 .NET kernels of a running sk-agent grain
    are NOT reported as debris).

    Targets (allowlist only -- nothing else is ever stopped):
      - evcxr_jupyter.exe            (the Rust kernel of #5085)
      - dotnet-interactive.exe       (the .NET kernel, #3346 family)
      - dotnet.exe with "interactive jupyter" in its command line (the .NET shim)
      - python.exe / pythonw.exe with "ipykernel_launcher" (the python kernels)
    WSL kernels are deliberately OUT of scope: their memory lives in the WSL VM
    (vmmemWSL), stopping the Windows-side wsl.exe launcher frees nothing and
    disturbs the whole WSL instance.

    SAFETY
      - DRY RUN by default. -Execute stops the debris, each PID re-verified
        (name + creation time) against a fresh read right before the stop, so a
        PID recycled between the snapshot and the stop is never hit.
      - -SnapshotPath is AUDIT-ONLY and refuses -Execute.
      - A kernel whose owner is alive is never a candidate.
      - ADOPTION GUARD: an owner-dead kernel that a client has re-attached to
        (an ESTABLISHED TCP connection on one of the kernel's own LISTEN
        ports) is kept, together with the wrappers above it. An unreadable
        TCP table is fail-closed (exit 2, nothing is stopped).
      - -MinAgeMinutes keeps a freshly started kernel out of reach.
      - The process table is read once; an unreadable table is fail-closed
        (exit 2, nothing is stopped).

.PARAMETER Execute
    Actually stop the debris. Without it the script only reports.

.PARAMETER MinAgeMinutes
    Minimum age of a debris kernel before it becomes a candidate. Default 5.

.PARAMETER ExtraImageName
    Additional kernel image names to treat as targets (lowercased).

.PARAMETER SnapshotPath
    JSON process table to classify instead of the live one (audit / tests).
    Refuses -Execute.

.PARAMETER LogPath
    Append the report to this file (used by the scheduled task, whose console
    is hidden).

.PARAMETER Json
    Emit one machine-readable JSON object on stdout instead of the text report.

.EXAMPLE
    .\cleanup-orphan-kernels.ps1
    Report only, nothing is stopped.

.EXAMPLE
    .\cleanup-orphan-kernels.ps1 -Execute -MinAgeMinutes 15
    Stop the orphan kernels older than 15 minutes.

.NOTES
    Issue #5085 (volatile 2). Sibling: #4149 (sk-agent servers, same lifecycle
    defect, other family).
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [switch]$Execute,
    [int]$MinAgeMinutes = 5,
    [string[]]$ExtraImageName = @(),
    [string]$SnapshotPath,
    [string]$LogPath,
    [switch]$Json
)

$ErrorActionPreference = 'Stop'

$script:KernelImageNames = @('evcxr_jupyter.exe', 'dotnet-interactive.exe') +
    @($ExtraImageName | ForEach-Object { ([string]$_).ToLowerInvariant() } | Where-Object { $_ })

function Write-Report {
    param([string]$Message)
    if (-not $Json) { Write-Host $Message }
    if ($LogPath) {
        try {
            $dir = Split-Path $LogPath -Parent
            if ($dir -and -not (Test-Path $dir)) {
                New-Item -ItemType Directory -Path $dir -Force | Out-Null
            }
            $line = "[{0:yyyy-MM-dd HH:mm:ss}] {1}" -f (Get-Date), $Message
            [System.IO.File]::AppendAllText(
                $LogPath, $line + [Environment]::NewLine,
                (New-Object System.Text.UTF8Encoding($false)))
        } catch {
            Write-Warning "log write failed: $($_.Exception.Message)"
        }
    }
}

function ConvertTo-KernelDate {
    param($Value)
    if ($null -eq $Value) { return $null }
    if ($Value -is [datetime]) { return $Value }
    try {
        return [datetime]::Parse(
            [string]$Value,
            [Globalization.CultureInfo]::InvariantCulture,
            [Globalization.DateTimeStyles]::RoundtripKind)
    } catch {
        return $null
    }
}

function Read-LiveProcessTable {
    $rows = Get-CimInstance Win32_Process -ErrorAction Stop
    $out = @()
    foreach ($r in $rows) {
        $out += [pscustomobject]@{
            ProcessId      = [int]$r.ProcessId
            ParentProcessId = [int]$r.ParentProcessId
            Name           = ([string]$r.Name).ToLowerInvariant()
            CommandLine    = [string]$r.CommandLine
            Created        = (ConvertTo-KernelDate $r.CreationDate)
            CommitKB       = [int64]$r.PageFileUsage
            WorkingSetBytes = [int64]$r.WorkingSetSize
            ClientConnections = 0
        }
    }
    return $out
}

function Read-SnapshotProcessTable {
    param([string]$Path)
    if (-not (Test-Path $Path)) { throw "snapshot not found: $Path" }
    $raw = Get-Content -Path $Path -Raw -Encoding UTF8
    $items = ConvertFrom-Json $raw
    $out = @()
    foreach ($r in @($items)) {
        $out += [pscustomobject]@{
            ProcessId      = [int]$r.ProcessId
            ParentProcessId = [int]$r.ParentProcessId
            Name           = ([string]$r.Name).ToLowerInvariant()
            CommandLine    = [string]$r.CommandLine
            Created        = (ConvertTo-KernelDate $r.Created)
            CommitKB       = [int64]$r.CommitKB
            WorkingSetBytes = [int64]$r.WorkingSetBytes
            ClientConnections = [int]$r.ClientConnections
        }
    }
    return $out
}

function Read-LiveClientConnections {
    <#
        PID -> number of ESTABLISHED TCP connections that land on one of that
        process's own LISTEN ports, i.e. clients attached to it. A kernel
        serves its clients on its ZMQ ports, so a count above zero means
        somebody is still using the kernel, whoever launched it.
    #>
    $rows = @(Get-NetTCPConnection -ErrorAction Stop)
    $listen = @{}
    foreach ($r in $rows) {
        if ([string]$r.State -eq 'Listen') { $listen[('{0}:{1}' -f $r.OwningProcess, $r.LocalPort)] = $true }
    }
    $counts = @{}
    foreach ($r in $rows) {
        if ([string]$r.State -ne 'Established') { continue }
        if (-not $listen.ContainsKey(('{0}:{1}' -f $r.OwningProcess, $r.LocalPort))) { continue }
        $op = [int]$r.OwningProcess
        if ($counts.ContainsKey($op)) { $counts[$op] += 1 } else { $counts[$op] = 1 }
    }
    return $counts
}

function Test-IsKernelTarget {
    param($Proc)
    $name = $Proc.Name
    if ($script:KernelImageNames -contains $name) { return $true }
    if ($name -eq 'dotnet.exe' -and $Proc.CommandLine -match 'interactive\s+jupyter') { return $true }
    if (($name -eq 'python.exe' -or $name -eq 'pythonw.exe') -and
        $Proc.CommandLine -match 'ipykernel_launcher') { return $true }
    return $false
}

function Test-IsKernelWrapper {
    <#
        A wrapper is a process that only relays the kernel's life: the kernel's
        own relay of the same image, the .NET shim, or a shell intermediate.
        The walk crosses wrappers only; the first non-wrapper ancestor is the
        owner.
    #>
    param($Proc)
    if (Test-IsKernelTarget $Proc) { return $true }
    if ($Proc.Name -eq 'conhost.exe') { return $true }
    if ($Proc.Name -eq 'cmd.exe') {
        # A cmd.exe relays a kernel ONLY when its command line carries one.
        # A plain interactive shell is a real owner: crossing it would make
        # the sweep reap the kernels of a shell the user is still using.
        foreach ($img in $script:KernelImageNames) {
            if ($Proc.CommandLine -like "*$img*") { return $true }
        }
        if ($Proc.CommandLine -match 'ipykernel_launcher') { return $true }
        if ($Proc.CommandLine -match 'interactive\s+jupyter') { return $true }
        return $false
    }
    return $false
}

function Get-KernelOwnerState {
    <#
        Returns the owner state of a kernel:
          owner-alive  -> a live owner was reached, the kernel is IN USE
          owner-dead   -> the walk hit a dead (or PID-reused) link first, the
                          kernel is DEBRIS
        A walk that cannot be resolved (cycle, limit) stays 'owner-alive':
        unexplained is never killed.
    #>
    param($Kernel, $ByPid)
    $cur = $Kernel
    $chain = @()
    for ($i = 0; $i -lt 64; $i++) {
        $ppid = [int]$cur.ParentProcessId
        $chain += $ppid
        if ($ppid -le 4) {
            return [pscustomobject]@{ State = 'owner-alive'; OwnerPid = $ppid; BrokenPid = $null; Chain = $chain }
        }
        $parent = $null
        if ($ByPid.ContainsKey($ppid)) { $parent = $ByPid[$ppid] }
        if ($null -eq $parent) {
            return [pscustomobject]@{ State = 'owner-dead'; OwnerPid = $null; BrokenPid = $ppid; Chain = $chain }
        }
        if ($null -ne $parent.Created -and $null -ne $cur.Created -and $parent.Created -gt $cur.Created) {
            # The parent PID was recycled: the link that owned this kernel is broken.
            return [pscustomobject]@{ State = 'owner-dead'; OwnerPid = $null; BrokenPid = $ppid; Chain = $chain }
        }
        if (-not (Test-IsKernelWrapper $parent)) {
            return [pscustomobject]@{ State = 'owner-alive'; OwnerPid = $ppid; BrokenPid = $null; Chain = $chain }
        }
        $cur = $parent
    }
    return [pscustomobject]@{ State = 'owner-alive'; OwnerPid = $null; BrokenPid = $null; Chain = $chain }
}

function Test-KernelAdopted {
    <#
        An owner-dead kernel is still IN USE when a client is attached to it
        or to a kernel process it relays through (the walk crosses the same
        image relays). Such a kernel is never debris.
    #>
    param($Kernel, $State, $ByPid)
    if ([int]$Kernel.ClientConnections -gt 0) { return $true }
    foreach ($cp in $State.Chain) {
        $k = [int]$cp
        if ($k -eq $State.BrokenPid) { continue }
        if ($ByPid.ContainsKey($k) -and [int]$ByPid[$k].ClientConnections -gt 0) { return $true }
    }
    return $false
}

function Get-CommitCharge {
    try {
        $os = Get-CimInstance Win32_OperatingSystem -ErrorAction Stop
        $limit = [double]$os.TotalVirtualMemorySize
        $free = [double]$os.FreeVirtualMemory
        if ($limit -le 0) { return $null }
        return [pscustomobject]@{
            used_gb = [math]::Round(($limit - $free) / 1MB, 2)
            limit_gb = [math]::Round($limit / 1MB, 2)
            pct = [math]::Round(100.0 * ($limit - $free) / $limit, 1)
        }
    } catch {
        return $null
    }
}

function Format-KernelChain {
    param($Proc, $ByPid, $State)
    $parts = @("$($Proc.Name)($($Proc.ProcessId))")
    foreach ($ppid in $State.Chain) {
        if ($ppid -le 4) { $parts += "ROOT($ppid)"; break }
        if ($ByPid.ContainsKey($ppid)) {
            $p = $ByPid[$ppid]
            $parts += "$($p.Name)($ppid)"
        } else {
            $parts += "DEAD($ppid)"
            break
        }
    }
    return ($parts -join ' <- ')
}

# ---------------------------------------------------------------- run

if ($SnapshotPath -and $Execute) {
    # A refusal, not a crash: Write-Error would terminate the script under
    # $ErrorActionPreference='Stop' with exit 1 and hide the real verdict.
    Write-Warning "-SnapshotPath is audit-only: it refuses -Execute."
    exit 2
}

$table = $null
try {
    if ($SnapshotPath) {
        $table = Read-SnapshotProcessTable -Path $SnapshotPath
    } else {
        $table = Read-LiveProcessTable
    }
} catch {
    Write-Warning "process table unreadable, nothing was stopped: $($_.Exception.Message)"
    exit 2
}

if (-not $SnapshotPath) {
    $conn = $null
    try {
        $conn = Read-LiveClientConnections
    } catch {
        Write-Warning "TCP connection table unreadable, nothing was stopped (adoption cannot be ruled out): $($_.Exception.Message)"
        exit 2
    }
    foreach ($p in $table) {
        if ($conn.ContainsKey($p.ProcessId)) { $p.ClientConnections = $conn[$p.ProcessId] }
    }
}

$byPid = @{}
foreach ($p in $table) { $byPid[$p.ProcessId] = $p }

$now = Get-Date
$targets = @($table | Where-Object { Test-IsKernelTarget $_ })
$debris = @()
$inUse = 0
$young = 0
$unknown = 0
$adopted = 0
# PIDs on the chain of an adopted kernel: the wrappers it relays through are
# kept with it (stopping a .NET shim above an attached kernel is not safe).
$protected = @{}

foreach ($t in $targets) {
    $state = Get-KernelOwnerState -Kernel $t -ByPid $byPid
    $ageMin = $null
    if ($null -ne $t.Created) { $ageMin = ($now - $t.Created).TotalMinutes }
    $ageRounded = $null
    if ($null -ne $ageMin) { $ageRounded = [math]::Round($ageMin, 1) }
    $record = [pscustomobject]@{
        ProcessId = $t.ProcessId
        Name = $t.Name
        ParentProcessId = $t.ParentProcessId
        Created = $t.Created
        CommitMB = [math]::Round($t.CommitKB / 1024.0, 1)
        WorkingSetMB = [math]::Round($t.WorkingSetBytes / 1MB, 1)
        AgeMinutes = $ageRounded
        State = $state.State
        OwnerPid = $state.OwnerPid
        BrokenPid = $state.BrokenPid
        Depth = $state.Chain.Count
        Chain = (Format-KernelChain -Proc $t -ByPid $byPid -State $state)
    }
    if ($state.State -ne 'owner-dead') { $inUse++; continue }
    if (Test-KernelAdopted -Kernel $t -State $state -ByPid $byPid) {
        $adopted++
        foreach ($cp in $state.Chain) { $protected[[int]$cp] = $true }
        continue
    }
    if ($null -eq $ageMin -or $ageMin -lt $MinAgeMinutes) { $young++; continue }
    $debris += $record
}
$shielded = @($debris | Where-Object { $protected.ContainsKey([int]$_.ProcessId) })
if ($shielded.Count -gt 0) {
    $adopted += $shielded.Count
    $debris = @($debris | Where-Object { -not $protected.ContainsKey([int]$_.ProcessId) })
}

$commitBefore = Get-CommitCharge
$killed = 0
$failed = 0
# A skip is either harmless (the orphan is already gone) or a safety refusal
# that LEAVES the orphan alive. One counter would read both as success: the
# reason is carried by name, in the report and in the JSON.
$skipReasons = [ordered]@{ declined = 0; gone_already = 0; pid_recycled = 0; identity_unverifiable = 0 }

Write-Report ("=== Cleanup-Orphan-Kernels [{0}] : kernels={1} debris={2} in-use={3} adopted={6} too-young={4} (owner-based, min age {5} min) ===" -f `
    $(if ($Execute) { 'EXECUTE' } else { 'DRY-RUN' }),
    $targets.Count, $debris.Count, $inUse, $young, $MinAgeMinutes, $adopted)

if ($commitBefore) {
    Write-Report ("commit before: {0} / {1} GB = {2} %" -f $commitBefore.used_gb, $commitBefore.limit_gb, $commitBefore.pct)
}

if ($debris.Count -eq 0) {
    Write-Report "nothing to reap: every kernel still has a live owner."
}

# Deepest first: a wrapper is stopped after the kernel it carries.
$ordered = @($debris | Sort-Object -Property Depth -Descending)
foreach ($d in $ordered) {
    if (-not $Execute) {
        Write-Report ("  [DRY-RUN] would stop PID {0} ({1}, {2} MB commit, age {3} min) :: {4}" -f `
            $d.ProcessId, $d.Name, $d.CommitMB, $d.AgeMinutes, $d.Chain)
        continue
    }
    if (-not $PSCmdlet.ShouldProcess("PID $($d.ProcessId) ($($d.Name))", 'Stop orphaned Jupyter kernel')) {
        $skipReasons['declined'] += 1
        continue
    }
    $fresh = $null
    $freshReadFailed = $false
    try {
        $fresh = Get-CimInstance Win32_Process -Filter "ProcessId = $($d.ProcessId)" -ErrorAction Stop
    } catch {
        $freshReadFailed = $true
    }
    if ($freshReadFailed) {
        # A failed re-read proves nothing about the process: never count it as gone.
        Write-Report ("  skipped (identity unverifiable, re-read failed, orphan may be alive): PID {0} ({1})" -f $d.ProcessId, $d.Name)
        $skipReasons['identity_unverifiable'] += 1
        continue
    }
    if ($null -eq $fresh) {
        Write-Report ("  gone already: PID {0} ({1})" -f $d.ProcessId, $d.Name)
        $skipReasons['gone_already'] += 1
        continue
    }
    $freshCreated = ConvertTo-KernelDate $fresh.CreationDate
    $sameName = ([string]$fresh.Name).ToLowerInvariant() -eq $d.Name
    if ($sameName -and ($null -eq $freshCreated -or $null -eq $d.Created)) {
        # Same image, no creation date to compare: the PID may still be the
        # orphan. The stop is refused, and the orphan is left ALIVE.
        Write-Report ("  skipped (identity unverifiable, orphan may be alive): PID {0} ({1})" -f $d.ProcessId, $d.Name)
        $skipReasons['identity_unverifiable'] += 1
        continue
    }
    if (-not $sameName -or $freshCreated -ne $d.Created) {
        # Another process holds the PID now: the orphan itself is gone.
        Write-Report ("  skipped (PID recycled): {0}" -f $d.ProcessId)
        $skipReasons['pid_recycled'] += 1
        continue
    }
    try {
        Stop-Process -Id $d.ProcessId -Force -ErrorAction Stop
        $killed++
        Write-Report ("  stopped PID {0} ({1}, {2} MB commit) :: {3}" -f $d.ProcessId, $d.Name, $d.CommitMB, $d.Chain)
    } catch {
        $failed++
        Write-Report ("  FAILED PID {0} ({1}): {2}" -f $d.ProcessId, $d.Name, $_.Exception.Message)
    }
}

$skipped = 0
foreach ($n in $skipReasons.Values) { $skipped += $n }

$commitAfter = Get-CommitCharge
if ($commitAfter) {
    Write-Report ("commit after : {0} / {1} GB = {2} %" -f $commitAfter.used_gb, $commitAfter.limit_gb, $commitAfter.pct)
}
Write-Report ("done: debris={0} killed={1} failed={2} skipped={3} (gone={6} recycled={7} unverifiable={8} declined={9}) in-use={4} adopted={10} too-young={5}" -f `
    $debris.Count, $killed, $failed, $skipped, $inUse, $young,
    $skipReasons['gone_already'], $skipReasons['pid_recycled'], $skipReasons['identity_unverifiable'], $skipReasons['declined'],
    $adopted)

if ($Json) {
    $summary = [pscustomobject]@{
        mode = $(if ($Execute) { 'execute' } else { 'dry-run' })
        min_age_minutes = $MinAgeMinutes
        kernel_targets = $targets.Count
        debris = @($debris | ForEach-Object {
            [pscustomobject]@{
                pid = $_.ProcessId; name = $_.Name; parent_pid = $_.ParentProcessId
                commit_mb = $_.CommitMB; working_set_mb = $_.WorkingSetMB
                age_minutes = $_.AgeMinutes; broken_pid = $_.BrokenPid
                owner_pid = $_.OwnerPid; chain = $_.Chain
            }
        })
        in_use = $inUse
        adopted = $adopted
        too_young = $young
        killed = $killed
        failed = $failed
        skipped = $skipped
        skipped_reasons = [pscustomobject]$skipReasons
        commit_before = $commitBefore
        commit_after = $commitAfter
    }
    Write-Output ($summary | ConvertTo-Json -Depth 6 -Compress)
}

if ($failed -gt 0) { exit 1 }
exit 0
