# monitoring-locale-counters.Tests.ps1 — guards the locale-proof counter migration (#5340)
#
# scripts/monitoring/*.ps1 used to read Windows performance counters through
# Get-Counter with English counter names. Counter names are localized: on a
# fr-FR seat every one of those 47 calls failed ("L'objet spécifié n'a pas été
# trouvé sur l'ordinateur"), so under Stop the script died at the first read and
# under Continue the value was $null — alert-system's memory usage then computed
# 100 - $null/n = 100 permanently. The scripts now take the same measurements
# from CIM classes, whose property names are English on every locale.
#
# Layers:
#   - static (every platform, runs in unit-pester on ubuntu): every script
#     parses, no script calls Get-Counter, each script keeps the CIM classes
#     matching the counters it used, the memory-usage derivation is guarded
#     against a null AvailableMBytes, and the troubleshooting guide example no
#     longer uses the cmdlet.
#   - live (Windows only): the real Get-SystemAlerts function, extracted from
#     alert-system.ps1 by AST so the script's entry point never runs, is invoked
#     with a stub threshold evaluator — CPU and memory values must be non-null
#     and inside 0..100. A direct CIM sanity check pins the raw reads too.
#
# Scope note: -TestCases data is evaluated at discovery, while file-level
# variables are not visible inside BeforeAll at run time (Pester 6). The data
# below is therefore literal, and each test reads its file from $PSScriptRoot.

BeforeAll {
    $monitoringDir = Join-Path $PSScriptRoot '..\..\monitoring'
    $guidePath = Join-Path $PSScriptRoot '..\..\..\docs\guides\TROUBLESHOOTING-GUIDE.md'
    $guideText = Get-Content -Raw -Path $guidePath
    $onWindows = ($env:OS -eq 'Windows_NT')
}

Describe 'scripts/monitoring — locale-proof perf counters (#5340)' {
    It '<Name> parses, never calls Get-Counter, and reads each CIM property from its own class instance' -TestCases @(
        @{ Name = 'advanced-monitoring.ps1'
           Pairs = @(
               @{ Class = 'PerfOS_Memory'; Prop = 'AvailableMBytes' },
               @{ Class = 'PerfOS_Memory'; Prop = 'PagesPersec' },
               @{ Class = 'PerfOS_Memory'; Prop = 'CacheFaultsPersec' },
               @{ Class = 'PerfOS_Memory'; Prop = 'CommittedBytes' },
               @{ Class = 'PerfOS_Processor'; Prop = 'PercentProcessorTime' },
               @{ Class = 'PerfOS_System'; Prop = 'ContextSwitchesPersec' },
               @{ Class = 'PerfOS_System'; Prop = 'ProcessorQueueLength' },
               @{ Class = 'PerfDisk_PhysicalDisk'; Prop = 'AvgDiskQueueLength' },
               @{ Class = 'PerfDisk_PhysicalDisk'; Prop = 'DiskReadBytesPersec' },
               @{ Class = 'PerfDisk_PhysicalDisk'; Prop = 'DiskWriteBytesPersec' },
               @{ Class = 'PerfDisk_PhysicalDisk'; Prop = 'PercentDiskTime' },
               @{ Class = 'Tcpip_NetworkInterface'; Prop = 'BytesReceivedPersec' },
               @{ Class = 'Tcpip_NetworkInterface'; Prop = 'BytesSentPersec' },
               @{ Class = 'Tcpip_NetworkInterface'; Prop = 'OutputQueueLength' }
           ) },
        @{ Name = 'performance-optimizer.ps1'
           Pairs = @(
               @{ Class = 'PerfOS_Processor'; Prop = 'PercentProcessorTime' },
               @{ Class = 'PerfOS_System'; Prop = 'ProcessorQueueLength' },
               @{ Class = 'PerfOS_Memory'; Prop = 'AvailableMBytes' },
               @{ Class = 'PerfOS_Memory'; Prop = 'PagesPersec' },
               @{ Class = 'PerfDisk_PhysicalDisk'; Prop = 'AvgDiskQueueLength' },
               @{ Class = 'PerfDisk_PhysicalDisk'; Prop = 'PercentDiskTime' }
           ) },
        @{ Name = 'robustness-tests.ps1'
           Pairs = @(
               @{ Class = 'PerfOS_Processor'; Prop = 'PercentProcessorTime' },
               @{ Class = 'PerfOS_Memory'; Prop = 'AvailableMBytes' },
               @{ Class = 'PerfDisk_PhysicalDisk'; Prop = 'DiskWriteBytesPersec' },
               @{ Class = 'Tcpip_NetworkInterface'; Prop = 'BytesTotalPersec' }
           ) },
        @{ Name = 'error-handler.ps1'
           Pairs = @(
               @{ Class = 'PerfOS_Processor'; Prop = 'PercentProcessorTime' },
               @{ Class = 'PerfOS_Memory'; Prop = 'AvailableMBytes' }
           ) },
        @{ Name = 'phase3d-finalization.ps1'
           Pairs = @(
               @{ Class = 'PerfOS_Memory'; Prop = 'AvailableMBytes' },
               @{ Class = 'PerfOS_Processor'; Prop = 'PercentProcessorTime' }
           ) },
        @{ Name = 'alert-system.ps1'
           Pairs = @(
               @{ Class = 'PerfOS_Processor'; Prop = 'PercentProcessorTime' },
               @{ Class = 'PerfOS_Memory'; Prop = 'AvailableMBytes' }
           ) },
        @{ Name = 'dashboard-generator.ps1'
           Pairs = @(
               @{ Class = 'PerfOS_Processor'; Prop = 'PercentProcessorTime' },
               @{ Class = 'PerfOS_Memory'; Prop = 'AvailableMBytes' }
           ) },
        @{ Name = 'phase3d-integration-tests.ps1'
           Pairs = @(
               @{ Class = 'PerfOS_Processor'; Prop = 'PercentProcessorTime' },
               @{ Class = 'PerfOS_Memory'; Prop = 'AvailableMBytes' }
           ) }
    ) {
        param($Name, $Pairs)
        # PS 5.1 Join-Path takes two positional arguments only.
        $path = Join-Path (Join-Path $PSScriptRoot '..\..\monitoring') $Name
        $tokens = $null
        $errors = $null
        [System.Management.Automation.Language.Parser]::ParseFile(
            (Resolve-Path $path).Path, [ref]$tokens, [ref]$errors) | Out-Null
        $errors | Should -BeNullOrEmpty -Because "$Name must parse under this engine"
        $text = Get-Content -Raw -Path $path
        # Counter NAMES are localized: the cmdlet cannot be made locale-proof
        # and is forbidden here, as it already is for scripts/diagnostic.
        $text | Should -Not -Match 'Get-Counter' -Because "$Name must not read localized counter names"
        $lines = $text -split "`r?`n"
        foreach ($pair in $Pairs) {
            # Pin the ASSOCIATION, not the independent presence of two strings:
            # find the variable assigned from the class, then require that same
            # variable to be the one the property is read from.
            $classPattern = '^\s*\$(\w+)\s*=\s*(@\()?\s*Get-CimInstance\s+-ClassName\s+' +
                [regex]::Escape("Win32_PerfFormattedData_$($pair.Class)") + '\b'
            $vars = @()
            foreach ($line in $lines) {
                $m = [regex]::Match($line, $classPattern)
                if ($m.Success) { $vars += $m.Groups[1].Value }
            }
            $vars = @($vars | Select-Object -Unique)
            $vars | Should -Not -BeNullOrEmpty -Because "$Name must keep a $($pair.Class) read"
            $prop = [regex]::Escape($pair.Prop)
            $found = $false
            foreach ($v in $vars) {
                $var = [regex]::Escape('$' + $v)
                # Direct member access ($var.Prop), or the aggregate form
                # ($var | Measure-Object -Property Prop).
                if ($text -match ($var + '[ \t]*\.[ \t]*' + $prop + '\b')) { $found = $true; break }
                if ($text -match ($var + '\b[^\r\n]*-Property\s+' + $prop + '\b')) { $found = $true; break }
            }
            $found | Should -BeTrue -Because "$Name must read $($pair.Prop) from a $($pair.Class) instance"
        }
    }

    It '<Name> declares counter absence instead of fabricating a value' -TestCases @(
        @{ Name = 'advanced-monitoring.ps1'; Guard = 'if ($null -ne $availableMBytes)' },
        @{ Name = 'performance-optimizer.ps1'; Guard = 'if ($null -ne $availableMBytes)'; Derives = $true },
        @{ Name = 'robustness-tests.ps1'; Guard = 'if ($null -ne $availableMBytes)'; Derives = $true
           Extra = @('if ($null -ne $diskIO)', 'if ($null -ne $networkIO.Sum)') },
        @{ Name = 'error-handler.ps1'; Guard = 'if ($null -ne $availableMBytes)'; Derives = $true },
        @{ Name = 'phase3d-finalization.ps1'; Guard = 'if ($null -ne $availableMemory)' },
        @{ Name = 'alert-system.ps1'; Guard = 'if ($null -ne $availableMBytes)'; Derives = $true },
        @{ Name = 'dashboard-generator.ps1'; Guard = 'if ($null -ne $availableMBytes)'; Derives = $true },
        @{ Name = 'phase3d-integration-tests.ps1'; Guard = 'if ($null -ne $availableMemoryMB)' }
    ) {
        param($Name, $Guard, $Derives, $Extra)
        $path = Join-Path (Join-Path $PSScriptRoot '..\..\monitoring') $Name
        $text = Get-Content -Raw -Path $path
        # 100 - $null/n is 100: an absent class must not read as a full memory.
        $text | Should -Match ([regex]::Escape($Guard)) -Because "$Name must declare counter absence"
        if ($Derives) {
            $text | Should -Match '100 - \(\$availableMBytes' -Because "$Name must derive memory usage from AvailableMBytes"
        }
        if ($Extra) {
            # $null / 1MB is 0: disk and network rates must stay $null when the
            # class or the instance set is absent.
            foreach ($e in $Extra) {
                $text | Should -Match ([regex]::Escape($e)) -Because "$Name must keep the guard '$e'"
            }
        }
    }

    It 'the troubleshooting guide example uses CIM instead of Get-Counter' {
        $guideText | Should -Not -Match 'Get-Counter'
        $guideText | Should -Match 'Win32_PerfFormattedData_PerfOS_Memory'
        $guideText | Should -Match 'Win32_PerfFormattedData_PerfOS_Processor'
    }
}

Describe 'alert-system Get-SystemAlerts — live counter reads (Windows only)' {
    BeforeAll {
        if ($onWindows) {
            $alertPath = Join-Path $monitoringDir 'alert-system.ps1'
            $tokens = $null
            $errors = $null
            $ast = [System.Management.Automation.Language.Parser]::ParseFile(
                (Resolve-Path $alertPath).Path, [ref]$tokens, [ref]$errors)
            $fnAst = $ast.FindAll({
                param($n)
                $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Get-SystemAlerts'
            }, $true) | Select-Object -First 1
            $fnText = $fnAst.Extent.Text
            # The entry point at the bottom of alert-system.ps1 starts the whole
            # alert loop: never dot-source the file. Only the function body runs.
            $harness = [scriptblock]::Create(@"
$fnText
function Get-ThresholdAlert {
    param(`$Metric, `$Value, `$Thresholds)
    `$global:g5340Capture[`$Metric] = `$Value
    return `$null
}
# The function's own catch block calls Write-Log: stub it so an unrelated throw
# (e.g. a zero-size drive in the disk block) cannot mask the CPU/memory reads
# captured above it.
function Write-Log {
    param(`$Message, `$Level = 'INFO')
}
`$global:g5340Capture = @{}
`$AlertConfig = @{ Thresholds = @{ CPU = @{}; Memory = @{}; Disk = @{} } }
`$null = Get-SystemAlerts
"@)
            & $harness
        }
    }

    AfterAll {
        if ($onWindows) { Remove-Variable -Name g5340Capture -Scope Global -ErrorAction SilentlyContinue }
    }

    It 'captures a non-null, plausible CPU percentage' -Skip:($env:OS -ne 'Windows_NT') {
        $global:g5340Capture | Should -Not -BeNullOrEmpty
        $global:g5340Capture.CPU | Should -Not -BeNullOrEmpty
        $global:g5340Capture.CPU | Should -BeGreaterOrEqual 0
        $global:g5340Capture.CPU | Should -BeLessOrEqual 100
    }

    It 'captures a non-null, plausible memory usage percentage (not the old fabricated 100)' -Skip:($env:OS -ne 'Windows_NT') {
        $global:g5340Capture.Memory | Should -Not -BeNullOrEmpty
        $global:g5340Capture.Memory | Should -BeGreaterThan 0
        $global:g5340Capture.Memory | Should -BeLessOrEqual 100
    }

    It 'the raw CIM reads behind the migration return values on this seat' -Skip:($env:OS -ne 'Windows_NT') {
        $mem = Get-CimInstance -ClassName Win32_PerfFormattedData_PerfOS_Memory
        $cpu = Get-CimInstance -ClassName Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'"
        $mem.AvailableMBytes | Should -Not -BeNullOrEmpty
        $mem.AvailableMBytes | Should -BeGreaterThan 0
        $cpu.PercentProcessorTime | Should -Not -BeNullOrEmpty
    }
}