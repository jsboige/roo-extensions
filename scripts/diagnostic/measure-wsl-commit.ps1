# measure-wsl-commit.ps1 - read-only snapshot of what the WSL 2 VM costs the
# host in commit charge (#5222)
#
# One JSON document pairing the Windows side (vmmemWSL private bytes, seat
# commit, hypervisor GPA pages) with the guest side (/proc/meminfo, vm.*
# sysctls, and per-PID-namespace sums of private writable mappings). /proc is
# filtered by PID namespace, so every RUNNING distro is probed and none is
# ever started.
#
# Read-only: reads CIM classes, the process list, .wslconfig and /proc. The
# only write is -OutputFile. Locale-proof by construction (#2992): CIM property
# names only, never Get-Counter. PS 5.1 compatible (no ?? / ternary).
#
# wsl.exe transport: the guest script travels base64-encoded on the command
# line (no stdin: under .NET Framework, Process.StandardInput writes the
# console input encoding's preamble into the pipe first). wsl.exe takes the
# -d value literally, quotes included, so a distro name is never quoted, and a
# name containing whitespace cannot travel at all: it is listed, not probed,
# and reported in Errors (#5223 review, measured on WSL 3.0.5.0).
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File scripts\diagnostic\measure-wsl-commit.ps1 `
#       -OutputFile C:\temp\wsl-commit.json
#
# Exit code is 0 whenever the instrument ran; the findings are in the document
# (Derived.ExitCriterion*).

[CmdletBinding()]
param(
    [string]$OutputFile = '',
    [int]$Top = 10,
    [switch]$NoGuest,
    [switch]$Json
)

$ErrorActionPreference = 'Stop'

function ConvertFrom-WslSize {
    param([string]$Text)
    if ($Text -match '^(\d+(?:\.\d+)?)\s*([KMGT]?B?)$') {
        $n = [double]$Matches[1]
        $u = $Matches[2].ToUpper()
        $mult = 1GB
        if ($u -eq 'MB' -or $u -eq 'M') { $mult = 1MB }
        elseif ($u -eq 'TB' -or $u -eq 'T') { $mult = 1TB }
        elseif ($u -eq 'KB' -or $u -eq 'K') { $mult = 1KB }
        return [long]($n * $mult)
    }
    return $null
}

function ConvertFrom-WslConfig {
    param([string[]]$Lines)

    $r = [ordered]@{
        MemoryBytes              = $null
        SwapBytes                = $null
        VmIdleTimeoutMs          = $null
        AutoMemoryReclaim        = $null
        AutoMemoryReclaimSection = $null
    }
    $section = ''
    foreach ($line in @($Lines)) {
        $t = "$line".Trim()
        if ($t -eq '' -or $t.StartsWith('#')) { continue }
        if ($t -match '^\[(.+)\]$') { $section = $Matches[1].Trim().ToLower(); continue }
        if ($t -notmatch '^([^=]+?)\s*=\s*(.*)$') { continue }
        $key = $Matches[1].Trim().ToLower()
        $val = $Matches[2].Trim()
        switch ($key) {
            'memory'           { $r.MemoryBytes = ConvertFrom-WslSize $val }
            'swap'             { $r.SwapBytes = ConvertFrom-WslSize $val }
            'vmidletimeout'    { $r.VmIdleTimeoutMs = $val }
            'automemoryreclaim' { $r.AutoMemoryReclaim = $val; $r.AutoMemoryReclaimSection = $section }
        }
    }
    return $r
}

function ConvertTo-NumberOrNull {
    param([string]$Text)
    $n = 0.0
    if ([double]::TryParse("$Text", [System.Globalization.NumberStyles]::Float,
            [System.Globalization.CultureInfo]::InvariantCulture, [ref]$n)) { return $n }
    return $null
}

function ConvertFrom-GuestProbeOutput {
    # Input: the probe's line protocol (first char = record kind):
    #   R <kernel release>            U <uptime seconds>
    #   N <distro>                    I <meminfo key> <kB>       K <sysctl name> <value>
    #   S <pid> <VmData> <VmRSS> <RssAnon> <VmSwap> <VmSize> <threads> <name>   (kB)
    #   M <pid> <private writable VMA kB> <shared writable VMA kB> <anonymous private writable VMA kB>
    #   H <dmesg line> (hv_balloon history)
    param([string]$Text)

    $r = [ordered]@{ Distro = $null; Kernel = $null; UptimeSec = $null; MemInfoKB = [ordered]@{};
                     Sysctl = [ordered]@{}; Processes = @(); BalloonLog = @() }
    $procs = [ordered]@{}
    foreach ($line in ("$Text" -split "`n")) {
        $t = $line.Trim("`r", ' ', "`t")
        if ($t.Length -lt 2 -or $t[1] -ne ' ') { continue }
        $kind = [string]$t[0]
        $rest = $t.Substring(2).Trim()
        switch ($kind) {
            'R' { $r.Kernel = $rest }
            'N' { $r.Distro = $rest }
            'U' { $r.UptimeSec = ConvertTo-NumberOrNull $rest }
            'H' { if ($rest -ne '') { $r.BalloonLog += $rest } }
            'I' { $p = $rest.Split(' '); if ($p.Count -ge 2) { $r.MemInfoKB[$p[0]] = ConvertTo-NumberOrNull $p[1] } }
            'K' { $p = $rest.Split(' ', 2); $r.Sysctl[$p[0]] = $(if ($p.Count -gt 1) { $p[1] } else { '' }) }
            'S' {
                $p = $rest.Split(' ', 8)
                if ($p.Count -lt 7) { break }
                $pid_ = $p[0]
                $procs[$pid_] = [pscustomobject][ordered]@{
                    Pid = $pid_
                    Name = $(if ($p.Count -ge 8) { $p[7] } else { '?' })
                    VmDataKB = ConvertTo-NumberOrNull $p[1]
                    VmRSSKB = ConvertTo-NumberOrNull $p[2]
                    RssAnonKB = ConvertTo-NumberOrNull $p[3]
                    VmSwapKB = ConvertTo-NumberOrNull $p[4]
                    VmSizeKB = ConvertTo-NumberOrNull $p[5]
                    Threads = ConvertTo-NumberOrNull $p[6]
                    PrivateWritableKB = 0.0
                    SharedWritableKB = 0.0
                    AnonPrivateWritableKB = 0.0
                }
            }
            'M' {
                $p = $rest.Split(' ')
                if ($p.Count -lt 3) { break }
                if (-not $procs.Contains($p[0])) {
                    $procs[$p[0]] = [pscustomobject][ordered]@{
                        Pid = $p[0]; Name = '?'; VmDataKB = 0.0; VmRSSKB = 0.0; RssAnonKB = 0.0
                        VmSwapKB = 0.0; VmSizeKB = 0.0; Threads = 0.0; PrivateWritableKB = 0.0; SharedWritableKB = 0.0
                        AnonPrivateWritableKB = 0.0
                    }
                }
                $procs[$p[0]].PrivateWritableKB = ConvertTo-NumberOrNull $p[1]
                $procs[$p[0]].SharedWritableKB = ConvertTo-NumberOrNull $p[2]
                if ($p.Count -ge 4) { $procs[$p[0]].AnonPrivateWritableKB = ConvertTo-NumberOrNull $p[3] }
            }
        }
    }
    $r.Processes = @($procs.Values)
    return $r
}

function Get-NamespaceSummary {
    param([string]$Distro, [object[]]$Processes, [int]$Top = 10)

    $list = @($Processes)
    $s = [ordered]@{ Distro = $Distro; ProcessCount = $list.Count; SumVmSizeKB = 0.0; SumVmDataKB = 0.0; SumVmRSSKB = 0.0;
                     SumRssAnonKB = 0.0; SumVmSwapKB = 0.0; SumPrivateWritableKB = 0.0; SumSharedWritableKB = 0.0
                     SumAnonPrivateWritableKB = 0.0; Top = @() }
    foreach ($p in $list) {
        $s.SumVmSizeKB          += [double]$p.VmSizeKB
        $s.SumVmDataKB          += [double]$p.VmDataKB
        $s.SumVmRSSKB           += [double]$p.VmRSSKB
        $s.SumRssAnonKB         += [double]$p.RssAnonKB
        $s.SumVmSwapKB          += [double]$p.VmSwapKB
        $s.SumPrivateWritableKB += [double]$p.PrivateWritableKB
        $s.SumSharedWritableKB  += [double]$p.SharedWritableKB
        $s.SumAnonPrivateWritableKB += [double]$p.AnonPrivateWritableKB
    }
    $s.Top = @($list | Sort-Object -Property AnonPrivateWritableKB -Descending | Select-Object -First $Top)
    return $s
}

function Get-WslCommitDerived {
    # Exit criteria of #5222: vmmem commit <= CommitOverMemoryMax x memory=,
    # and seat commit < SeatCommitMaxPct %.
    param(
        $VmmemPrivateBytes, $VmmemWorkingSetBytes, $MemoryBytes, $GpaBytes, $MemInfoKB,
        $SeatCommittedBytes, $SeatCommitLimitBytes, $AnonPrivateWritableBytes,
        [double]$CommitOverMemoryMax = 1.5, [double]$SeatCommitMaxPct = 80
    )

    $d = [ordered]@{
        GuestMemTotalBytes        = $null
        GuestCommittedAsBytes     = $null
        GuestSwapUsedBytes        = $null
        GuestShmemBytes           = $null
        GuestAnonPrivateWritableBytes = $null
        CommitOverMemoryRatio     = $null
        CommitOverCommittedRatio  = $null
        CommitMinusCommittedBytes = $null
        CommittedMinusAnonPrivateBytes = $null
        CommitMinusGpaBytes       = $null
        CommitMinusWorkingSetBytes = $null
        SeatCommitPct             = $null
        VmmemShareOfSeatCommitPct = $null
        ExitCriterionCommitMet    = $null
        ExitCriterionSeatMet      = $null
    }
    $d.GuestMemTotalBytes = Get-MemInfoBytes $MemInfoKB 'MemTotal'
    $d.GuestCommittedAsBytes = Get-MemInfoBytes $MemInfoKB 'Committed_AS'
    $d.GuestShmemBytes = Get-MemInfoBytes $MemInfoKB 'Shmem'
    $d.GuestAnonPrivateWritableBytes = $AnonPrivateWritableBytes
    $swapTotal = Get-MemInfoBytes $MemInfoKB 'SwapTotal'
    $swapFree = Get-MemInfoBytes $MemInfoKB 'SwapFree'
    if ($null -ne $swapTotal -and $null -ne $swapFree) { $d.GuestSwapUsedBytes = $swapTotal - $swapFree }
    if ($null -ne $d.GuestCommittedAsBytes -and $null -ne $AnonPrivateWritableBytes) {
        $d.CommittedMinusAnonPrivateBytes = [long]($d.GuestCommittedAsBytes - [double]$AnonPrivateWritableBytes)
    }
    if ($null -ne $VmmemPrivateBytes) {
        $c = [double]$VmmemPrivateBytes
        if ($MemoryBytes) {
            $d.CommitOverMemoryRatio = [math]::Round($c / [double]$MemoryBytes, 3)
            $d.ExitCriterionCommitMet = ($c -le $CommitOverMemoryMax * [double]$MemoryBytes)
        }
        if ($null -ne $d.GuestCommittedAsBytes -and $d.GuestCommittedAsBytes -gt 0) {
            $d.CommitOverCommittedRatio = [math]::Round($c / $d.GuestCommittedAsBytes, 3)
            $d.CommitMinusCommittedBytes = [long]($c - $d.GuestCommittedAsBytes)
        }
        if ($GpaBytes) { $d.CommitMinusGpaBytes = [long]($c - [double]$GpaBytes) }
        if ($null -ne $VmmemWorkingSetBytes) { $d.CommitMinusWorkingSetBytes = [long]($c - [double]$VmmemWorkingSetBytes) }
    }
    if ($SeatCommitLimitBytes) {
        $d.SeatCommitPct = [math]::Round(100.0 * [double]$SeatCommittedBytes / [double]$SeatCommitLimitBytes, 2)
        $d.ExitCriterionSeatMet = ($d.SeatCommitPct -lt $SeatCommitMaxPct)
        if ($null -ne $VmmemPrivateBytes -and $SeatCommittedBytes) {
            $d.VmmemShareOfSeatCommitPct = [math]::Round(100.0 * [double]$VmmemPrivateBytes / [double]$SeatCommittedBytes, 2)
        }
    }
    return $d
}

function Get-GuestProbeScript {
    # POSIX sh + awk only (busybox awk on docker-desktop, gawk on Ubuntu).
    # Reads /proc and nothing else. awk only ever reads the stream the shell
    # pipes into it: a /proc/<pid> entry that vanishes mid-scan (runner churn)
    # must cost one PID, not abort the run.
    return @'
echo "R $(uname -r)"
echo "N ${WSL_DISTRO_NAME:-}"
echo "U $(cut -d' ' -f1 /proc/uptime)"
awk '/^(MemTotal|MemFree|MemAvailable|Buffers|Cached|SwapCached|SwapTotal|SwapFree|Shmem|AnonPages|Mapped|Slab|KernelStack|PageTables|CommitLimit|Committed_AS):/ { sub(/:$/, "", $1); printf "I %s %.0f\n", $1, $2 }' /proc/meminfo
for k in overcommit_memory overcommit_ratio swappiness; do echo "K vm.$k $(cat /proc/sys/vm/$k 2>/dev/null)"; done
for d in /proc/[0-9]*; do echo "P ${d#/proc/}"; cat "$d/status" "$d/maps" 2>/dev/null; done | awk '
function flush() {
  if (pid != "" && seen) printf "S %s %.0f %.0f %.0f %.0f %.0f %.0f %s\n", pid, d, r, a, s, z, t, nm
  if (pid != "" && (pw[pid] > 0 || (pid in sw))) printf "M %s %.0f %.0f %.0f\n", pid, pw[pid], ((pid in sw) ? sw[pid] : 0), ((pid in apw) ? apw[pid] : 0)
  delete pw[pid]; delete sw[pid]; delete apw[pid]
}
function hexdec(h,  i, v, c) { v = 0; for (i = 1; i <= length(h); i++) { c = index("0123456789abcdef", substr(h, i, 1)) - 1; v = v * 16 + c } return v }
/^P [0-9]+$/ { flush(); pid = substr($0, 3); d = 0; r = 0; a = 0; s = 0; z = 0; t = 0; nm = "?"; seen = 0; next }
/^Name:/ { nm = $0; sub(/^Name:[ \t]+/, "", nm); next }
/^VmData:/ { d = $2; next } /^VmRSS:/ { r = $2; next } /^RssAnon:/ { a = $2; next }
/^VmSwap:/ { s = $2; next } /^VmSize:/ { z = $2; seen = 1; next } /^Threads:/ { t = $2; next }
NF >= 4 && $2 ~ /^[r-][w-][x-][ps]$/ {
  split($1, b, "-"); sz = (hexdec(b[2]) - hexdec(b[1])) / 1024
  if (substr($2, 2, 1) == "w") {
    if (substr($2, 4, 1) == "p") { pw[pid] += sz; if (NF < 6 || $6 ~ /^\[/) apw[pid] += sz } else sw[pid] += sz
  }
  next }
END { flush() }'
dmesg 2>/dev/null | grep -iE 'balloon|hot.?add|hot.?remov' | tail -n 20 | sed 's/^/H /'
'@
}

function Get-WslProbeArguments {
    # The script is decoded and run by the guest's sh; LF only, since a CRLF
    # shell script is a syntax error. base64 needs coreutils or busybox.
    param([string]$Distro, [string]$Script)

    $b64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($Script.Replace("`r`n", "`n")))
    if ($Distro -match '\s') { return $null }
    return '-d ' + $Distro + ' -u root -e sh -c "echo ' + $b64 + ' | base64 -d | sh"'
}

function ConvertFrom-WslBytes {
    # wsl.exe prints its own messages UTF-16LE, the guest prints UTF-8. Decided
    # on the raw bytes: once read as UTF-8, an accented message has already
    # lost its accents.
    param([byte[]]$Bytes)

    if ($null -eq $Bytes -or $Bytes.Length -eq 0) { return '' }
    $n = [Math]::Min($Bytes.Length, 64) -band -2
    $oddNul = 0
    for ($i = 1; $i -lt $n; $i += 2) { if ($Bytes[$i] -eq 0) { $oddNul++ } }
    if ($oddNul * 2 -ge $n) {
        return (New-Object System.Text.UnicodeEncoding($false, $false, $false)).GetString($Bytes)
    }
    return (New-Object System.Text.UTF8Encoding($false)).GetString($Bytes)
}

function Invoke-WslNative {
    # Runs wsl.exe without feeding it stdin. On timeout it reports and returns;
    # nothing here may kill a process, the client ends on its own.
    param([string]$Arguments, [int]$TimeoutSec = 120)

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = 'wsl.exe'
    $psi.Arguments = $Arguments
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.RedirectStandardInput = $true
    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi
    [void]$proc.Start()
    $outMs = New-Object System.IO.MemoryStream
    $errMs = New-Object System.IO.MemoryStream
    $outTask = $proc.StandardOutput.BaseStream.CopyToAsync($outMs)
    $errTask = $proc.StandardError.BaseStream.CopyToAsync($errMs)
    if (-not $proc.WaitForExit($TimeoutSec * 1000)) {
        return [pscustomobject]@{ TimedOut = $true; ExitCode = $null; StdOut = ''; StdErr = '' }
    }
    [void]$outTask.Wait($TimeoutSec * 1000)
    [void]$errTask.Wait($TimeoutSec * 1000)
    $out = ConvertFrom-WslBytes $outMs.ToArray()
    $err = ConvertFrom-WslBytes $errMs.ToArray()
    $code = $proc.ExitCode
    $proc.Dispose()
    return [pscustomobject]@{ TimedOut = $false; ExitCode = $code; StdOut = $out; StdErr = $err }
}

function ConvertFrom-WslListVerbose {
    param([string]$Text)
    $distros = @()
    foreach ($line in ("$Text" -split "`n")) {
        # (.+?) and not (\S+): a distro name may carry a space ("Ubuntu 22.04"),
        # and Get-WslProbeArguments already quotes it (#5223 review).
        if ($line -match '^\s*\*?\s*(.+?)\s+(Running|Stopped|Installing)\s+(\d)\s*$') {
            $distros += [pscustomobject][ordered]@{ Name = $Matches[1]; State = $Matches[2]; Version = [int]$Matches[3] }
        }
    }
    return $distros
}

function Select-WslVmmem {
    # The WSL VM is the vmmemWSL process. A host that also runs a Hyper-V VM or
    # Windows Sandbox carries other vmmem* entries (vmmem, vmmemWSB): pair the
    # derived fields only with an unambiguous entry, and say why otherwise
    # (#5223 review).
    param($Vmmem)
    $all = @($Vmmem | Where-Object { $null -ne $_ })
    $wsl = @($all | Where-Object { $_.Name -eq 'vmmemWSL' })
    if ($wsl.Count -eq 1) { return [pscustomobject]@{ Selected = $wsl[0]; Error = $null } }
    if ($wsl.Count -eq 0 -and $all.Count -eq 1) { return [pscustomobject]@{ Selected = $all[0]; Error = $null } }
    if ($all.Count -eq 0) { return [pscustomobject]@{ Selected = $null; Error = $null } }
    $names = ($all | ForEach-Object { "$($_.Name)#$($_.Id)" }) -join ', '
    return [pscustomobject]@{
        Selected = $null
        Error = "vmmem: $($all.Count) candidates, $($wsl.Count) named vmmemWSL ($names): derived vmmem fields left null"
    }
}

function Get-MemInfoBytes {
    param($MemInfoKB, [string]$Key)
    if ($null -eq $MemInfoKB -or -not $MemInfoKB.Contains($Key) -or $null -eq $MemInfoKB[$Key]) { return $null }
    return [double]$MemInfoKB[$Key] * 1KB
}

function Format-Num {
    # Invariant culture: "1,375" reads as one thousand in English.
    param($Value, [string]$Pattern = '0.###')
    if ($null -eq $Value) { return 'n/a' }
    return ([double]$Value).ToString($Pattern, [System.Globalization.CultureInfo]::InvariantCulture)
}

function Format-GiB {
    param($Bytes)
    if ($null -eq $Bytes) { return 'n/a' }
    return (Format-Num ([double]$Bytes / 1GB) '0.00') + ' GiB'
}

function Get-HostSnapshot {
    $h = [ordered]@{
        ComputerName = $env:COMPUTERNAME
        TotalVisibleMemoryBytes = $null; FreePhysicalMemoryBytes = $null
        CommittedBytes = $null; CommitLimitBytes = $null; FreeVirtualMemoryBytes = $null
        PoolPagedBytes = $null; PoolNonpagedBytes = $null
        PagefileAllocatedBytes = $null; PagefileCurrentUsageBytes = $null
        SumProcessPrivateBytes = $null
        Vmmem = @(); HypervisorPartitions = @(); Errors = @()
    }
    try {
        $mem = Get-CimInstance -ClassName Win32_PerfFormattedData_PerfOS_Memory
        $os = Get-CimInstance -ClassName Win32_OperatingSystem
        $pagefiles = @(Get-CimInstance -ClassName Win32_PageFileUsage)
        $h.TotalVisibleMemoryBytes = [long]$os.TotalVisibleMemorySize * 1KB
        $h.FreePhysicalMemoryBytes = [long]$os.FreePhysicalMemory * 1KB
        $h.CommittedBytes = [long]$mem.CommittedBytes
        $h.CommitLimitBytes = [long]$mem.CommitLimit
        $h.FreeVirtualMemoryBytes = [long]$os.FreeVirtualMemory * 1KB
        $h.PoolPagedBytes = [long]$mem.PoolPagedBytes
        $h.PoolNonpagedBytes = [long]$mem.PoolNonpagedBytes
        $h.PagefileAllocatedBytes = [long](($pagefiles | Measure-Object -Property AllocatedBaseSize -Sum).Sum * 1MB)
        $h.PagefileCurrentUsageBytes = [long](($pagefiles | Measure-Object -Property CurrentUsage -Sum).Sum * 1MB)
        $elapsedById = @{}
        try {
            foreach ($q in @(Get-CimInstance -ClassName Win32_PerfFormattedData_PerfProc_Process -ErrorAction Stop)) {
                $elapsedById[[int]$q.IDProcess] = [long]$q.ElapsedTime
            }
        } catch { $h.Errors += "process elapsed time: $($_.Exception.Message)" }
        $sum = [long]0
        foreach ($p in (Get-Process)) {
            $sum += [long]$p.PrivateMemorySize64
            if ($p.ProcessName -match '^vmmem') {
                $elapsed = $null
                if ($elapsedById.ContainsKey([int]$p.Id)) { $elapsed = $elapsedById[[int]$p.Id] }
                $h.Vmmem += [pscustomobject][ordered]@{
                    Name = $p.ProcessName; Id = $p.Id
                    PrivateBytes = [long]$p.PrivateMemorySize64
                    WorkingSetBytes = [long]$p.WorkingSet64
                    PeakWorkingSetBytes = [long]$p.PeakWorkingSet64
                    VirtualBytes = [long]$p.VirtualMemorySize64
                    ElapsedSec = $elapsed
                }
            }
        }
        $h.SumProcessPrivateBytes = $sum
    } catch { $h.Errors += "host counters: $($_.Exception.Message)" }
    try {
        $parts = @(Get-CimInstance -ClassName Win32_PerfFormattedData_HvStats_HyperVHypervisorPartition -ErrorAction Stop |
            Where-Object { $_.Name -ne '_Total' })
        foreach ($q in $parts) {
            $h.HypervisorPartitions += [pscustomobject][ordered]@{
                Name = $q.Name
                GpaBytes = ([long]$q.Value4KGPApages * 4KB) + ([long]$q.Value2MGPApages * 2MB) + ([long]$q.Value1GGPApages * 1GB)
                DepositedBytes = [long]$q.DepositedPages * 4KB
            }
        }
    } catch { $h.Errors += "hypervisor partition counters: $($_.Exception.Message)" }
    return $h
}

# Dot-source hook: WSL_COMMIT_LIB_ONLY=1 defines the functions without running
# a snapshot, so the tests can pin the parsers and the derived verdicts.
if ($env:WSL_COMMIT_LIB_ONLY -eq '1') { return }

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$doc = [ordered]@{
    Machine = $env:COMPUTERNAME
    GeneratedUtc = [DateTimeOffset]::UtcNow.ToString('o')
    Wsl = [ordered]@{ State = 'unknown'; Version = $null; Config = $null; ConfigPath = $null; Distros = @() }
    Host = $null
    Guest = $null
    Namespaces = @()
    Derived = $null
    Errors = @()
}

$doc.Host = Get-HostSnapshot

$wslExe = Get-Command -Name wsl.exe -ErrorAction SilentlyContinue
if (-not $wslExe) {
    $doc.Wsl.State = 'absent'
} else {
    $doc.Wsl.State = 'present'
    $configPath = Join-Path $env:USERPROFILE '.wslconfig'
    if (Test-Path -LiteralPath $configPath) {
        $doc.Wsl.ConfigPath = $configPath
        $doc.Wsl.Config = ConvertFrom-WslConfig @(Get-Content -LiteralPath $configPath)
    }
    $ver = Invoke-WslNative '--version'
    if ($ver.TimedOut) { $doc.Errors += 'wsl --version: timeout' }
    else { $doc.Wsl.Version = ("$($ver.StdOut)$($ver.StdErr)").Trim() }
    $lst = Invoke-WslNative '-l -v'
    if ($lst.TimedOut) { $doc.Errors += 'wsl -l -v: timeout' }
    else {
        $listText = "$($lst.StdOut)$($lst.StdErr)"
        $doc.Wsl.Distros = ConvertFrom-WslListVerbose $listText
        if (@($doc.Wsl.Distros).Count -eq 0) { $doc.Errors += "wsl -l -v: no distro parsed ($($listText.Trim() -replace '\s+', ' '))" }
    }

    if (-not $NoGuest) {
        $running = @($doc.Wsl.Distros | Where-Object { $_.State -eq 'Running' })
        if ($running.Count -eq 0) { $doc.Wsl.State = 'no-running-distro' }
        $probe = Get-GuestProbeScript
        foreach ($d in $running) {
            $probeArgs = Get-WslProbeArguments -Distro $d.Name -Script $probe
            if ($null -eq $probeArgs) { $doc.Errors += "guest probe $($d.Name): name contains whitespace, wsl.exe takes -d literally: not probed"; continue }
            $res = Invoke-WslNative ($probeArgs)
            if ($res.TimedOut) { $doc.Errors += "guest probe $($d.Name): timeout"; continue }
            $detail = ("$($res.StdErr) $($res.StdOut)".Trim() -replace '\s+', ' ')
            if ($detail.Length -gt 300) { $detail = $detail.Substring(0, 300) }
            if ($res.ExitCode -ne 0) { $doc.Errors += "guest probe $($d.Name): exit $($res.ExitCode) $detail" }
            $g = ConvertFrom-GuestProbeOutput $res.StdOut
            if ($g.MemInfoKB.Count -eq 0) {
                if ($res.ExitCode -eq 0) { $doc.Errors += "guest probe $($d.Name): no meminfo $detail" }
                continue
            }
            if ($null -eq $doc.Guest) { $doc.Guest = $g }
            $ns = Get-NamespaceSummary -Distro $d.Name -Processes $g.Processes -Top $Top
            # VmData is the kernel's count of every readable+writable VMA: the
            # maps-derived sum cannot legitimately exceed it.
            if ($ns.SumVmDataKB -gt 0 -and $ns.SumPrivateWritableKB -gt $ns.SumVmDataKB * 1.05) {
                $doc.Errors += "namespace $($d.Name): private writable VMA sum exceeds VmData ($([long]($ns.SumPrivateWritableKB / 1KB)) vs $([long]($ns.SumVmDataKB / 1KB)) MiB): maps read inconsistent"
            }
            $doc.Namespaces += $ns
        }
    }
}

$anonPrivate = $null
if (@($doc.Namespaces).Count -gt 0) {
    $anonPrivate = [long]0
    foreach ($n in $doc.Namespaces) { $anonPrivate += [long]($n.SumAnonPrivateWritableKB * 1KB) }
}

$vm0 = $null
$gpa = $null
if ($doc.Host) {
    $pick = Select-WslVmmem $doc.Host.Vmmem
    $vm0 = $pick.Selected
    if ($pick.Error) { $doc.Errors += $pick.Error }
    $nPart = @($doc.Host.HypervisorPartitions).Count
    if ($nPart -eq 1) { $gpa = @($doc.Host.HypervisorPartitions)[0].GpaBytes }
    elseif ($nPart -gt 1) { $doc.Errors += "hypervisor partitions: $nPart found: GPA pages not paired, CommitMinusGpaBytes left null" }
}
$memInfo = $null
if ($doc.Guest) { $memInfo = $doc.Guest.MemInfoKB }
$doc.Derived = Get-WslCommitDerived -VmmemPrivateBytes $(if ($vm0) { $vm0.PrivateBytes } else { $null }) `
    -VmmemWorkingSetBytes $(if ($vm0) { $vm0.WorkingSetBytes } else { $null }) `
    -MemoryBytes $(if ($doc.Wsl.Config) { $doc.Wsl.Config.MemoryBytes } else { $null }) `
    -GpaBytes $gpa -MemInfoKB $memInfo `
    -SeatCommittedBytes $(if ($doc.Host) { $doc.Host.CommittedBytes } else { $null }) `
    -SeatCommitLimitBytes $(if ($doc.Host) { $doc.Host.CommitLimitBytes } else { $null }) `
    -AnonPrivateWritableBytes $anonPrivate

$jsonText = ConvertTo-Json -InputObject $doc -Depth 8
if ($OutputFile -ne '') {
    [System.IO.File]::WriteAllText($OutputFile, $jsonText, $utf8NoBom)
}
if ($Json) {
    Write-Output $jsonText
    return
}

$dv = $doc.Derived
$cfg = $doc.Wsl.Config
Write-Host "[measure-wsl-commit] $($doc.Machine) $($doc.GeneratedUtc)"
Write-Host ("  WSL: {0}; distros: {1}" -f $doc.Wsl.State, (($doc.Wsl.Distros | ForEach-Object { "$($_.Name)=$($_.State)" }) -join ', '))
if ($cfg) {
    $reclaim = 'n/a'
    if ($cfg.AutoMemoryReclaim) { $reclaim = "$($cfg.AutoMemoryReclaim) [$($cfg.AutoMemoryReclaimSection)]" }
    Write-Host ("  .wslconfig: memory={0} swap={1} autoMemoryReclaim={2} vmIdleTimeout={3}" -f (Format-GiB $cfg.MemoryBytes), (Format-GiB $cfg.SwapBytes), $reclaim, $cfg.VmIdleTimeoutMs)
}
if ($doc.Host) {
    Write-Host ("  seat commit: {0} / {1} ({2} %)" -f (Format-GiB $doc.Host.CommittedBytes), (Format-GiB $doc.Host.CommitLimitBytes), (Format-Num $dv.SeatCommitPct '0.00'))
    Write-Host ("  host RAM: {0} total, {1} free; pagefile {2} allocated, {3} used" -f (Format-GiB $doc.Host.TotalVisibleMemoryBytes), (Format-GiB $doc.Host.FreePhysicalMemoryBytes), (Format-GiB $doc.Host.PagefileAllocatedBytes), (Format-GiB $doc.Host.PagefileCurrentUsageBytes))
    foreach ($p in @($doc.Host.Vmmem)) {
        $up = 'n/a'
        if ($null -ne $p.ElapsedSec) { $up = (Format-Num ([double]$p.ElapsedSec / 3600) '0.0') + ' h' }
        Write-Host ("  {0} pid {1}: commit {2}, working set {3}, peak WS {4}, up {5}" -f $p.Name, $p.Id, (Format-GiB $p.PrivateBytes), (Format-GiB $p.WorkingSetBytes), (Format-GiB $p.PeakWorkingSetBytes), $up)
    }
    foreach ($q in @($doc.Host.HypervisorPartitions)) {
        Write-Host ("  hypervisor GPA pages ({0}): {1}" -f $q.Name, (Format-GiB $q.GpaBytes))
    }
}
Write-Host ("  derived: commit / memory= = {0}; commit - GPA = {1}; commit - working set = {2}; vmmem share of seat commit = {3} %" -f (Format-Num $dv.CommitOverMemoryRatio '0.000'), (Format-GiB $dv.CommitMinusGpaBytes), (Format-GiB $dv.CommitMinusWorkingSetBytes), (Format-Num $dv.VmmemShareOfSeatCommitPct '0.00'))
if ($doc.Guest) {
    $g = $doc.Guest
    $upH = 'n/a'
    if ($null -ne $g.UptimeSec) { $upH = (Format-Num ([double]$g.UptimeSec / 3600) '0.0') + ' h' }
    Write-Host ("  guest [{0}] kernel {1}, up {2}, overcommit_memory={3}" -f $g.Distro, $g.Kernel, $upH, $g.Sysctl['vm.overcommit_memory'])
    Write-Host ("  guest mem: MemTotal {0}, MemAvailable {1}, Committed_AS {2}, swap used {3}" -f (Format-GiB $dv.GuestMemTotalBytes), (Format-GiB (Get-MemInfoBytes $g.MemInfoKB 'MemAvailable')), (Format-GiB $dv.GuestCommittedAsBytes), (Format-GiB $dv.GuestSwapUsedBytes))
    Write-Host ("  commit / Committed_AS = {0}; commit - Committed_AS = {1}" -f (Format-Num $dv.CommitOverCommittedRatio '0.000'), (Format-GiB $dv.CommitMinusCommittedBytes))
    Write-Host ("  Committed_AS - anon private writable VMAs (all namespaces) = {0}; guest Shmem {1}" -f (Format-GiB $dv.CommittedMinusAnonPrivateBytes), (Format-GiB $dv.GuestShmemBytes))
}
foreach ($n in $doc.Namespaces) {
    Write-Host ("  namespace [{0}]: {1} procs, VmData {2}, private-writable {3} (anon {4}), shared-writable {5}, RssAnon {6}, VmSwap {7}" -f $n.Distro, $n.ProcessCount, (Format-GiB ($n.SumVmDataKB * 1KB)), (Format-GiB ($n.SumPrivateWritableKB * 1KB)), (Format-GiB ($n.SumAnonPrivateWritableKB * 1KB)), (Format-GiB ($n.SumSharedWritableKB * 1KB)), (Format-GiB ($n.SumRssAnonKB * 1KB)), (Format-GiB ($n.SumVmSwapKB * 1KB)))
    foreach ($t in @($n.Top | Select-Object -First 5)) {
        Write-Host ("      pid {0,-8} {1,-20} anon private-writable {2}, VmData {3}, RssAnon {4}" -f $t.Pid, $t.Name, (Format-GiB ($t.AnonPrivateWritableKB * 1KB)), (Format-GiB ($t.VmDataKB * 1KB)), (Format-GiB ($t.RssAnonKB * 1KB)))
    }
}
foreach ($e in @($doc.Errors) + @($(if ($doc.Host) { $doc.Host.Errors } else { @() }))) { Write-Host "  ! $e" -ForegroundColor Yellow }
Write-Host ("  exit criterion #5222: commit <= 1.5 x memory= : {0}; seat commit < 80 % : {1}" -f $(if ($null -eq $dv.ExitCriterionCommitMet) { 'n/a' } elseif ($dv.ExitCriterionCommitMet) { 'MET' } else { 'NOT MET' }), $(if ($null -eq $dv.ExitCriterionSeatMet) { 'n/a' } elseif ($dv.ExitCriterionSeatMet) { 'MET' } else { 'NOT MET' }))
if ($OutputFile -ne '') { Write-Host "[measure-wsl-commit] JSON -> $OutputFile" }
