<#
.SYNOPSIS
    #5350: Windows Update restarts are measured, and the hardening script stops claiming protection.

.DESCRIPTION
    Two targets, neither of which may be run for real here:
      - Get-WindowsUpdateRestarts, extracted from Get-MachineInventory.ps1 (dot-sourcing the
        collector would RUN the collection), with Get-WinEvent mocked;
      - disable-windows-update-autoreboot.ps1, with every registry cmdlet mocked. Its dry run
        needs no elevation; its write path only runs on an elevated host (the CI runner).
    Windows only (System event log, registry provider dynamic parameters).

.NOTES
    Runs in the windows-latest job `marshall-scripts-pester`. Requires Pester 5+.
#>

Describe 'Get-WindowsUpdateRestarts (#5350)' -Skip:($env:OS -ne 'Windows_NT') {

    BeforeAll {
        $target = Join-Path $PSScriptRoot '../../inventory/Get-MachineInventory.ps1'
        $source = Get-Content -Raw -Encoding UTF8 $target
        if (-not ($source -match '(?s)(function Get-WindowsUpdateRestarts \{.*?\r?\n\})')) {
            throw "Get-WindowsUpdateRestarts introuvable dans $target (#5350)."
        }
        Invoke-Expression $Matches[1]

        function ConvertTo-Utc([string]$Text) {
            [datetime]::Parse($Text, $null, [System.Globalization.DateTimeStyles]::RoundtripKind)
        }
        function New-ShutdownEvent([string]$Utc, [string]$ProcessPath, [string]$ReasonCode) {
            [pscustomobject]@{
                TimeCreated = ConvertTo-Utc $Utc
                Properties  = @(
                    [pscustomobject]@{ Value = "$ProcessPath (SEAT)" }
                    [pscustomobject]@{ Value = 'SEAT' }
                    [pscustomobject]@{ Value = 'reason text' }
                    [pscustomobject]@{ Value = $ReasonCode }
                )
            }
        }
    }

    BeforeEach {
        # The "oldest record of the log" query is separate from the 1074 query.
        Mock Get-WinEvent { [pscustomobject]@{ TimeCreated = ConvertTo-Utc '2026-07-11T08:10:46Z' } } -ParameterFilter { $Oldest }
    }

    It 'keeps the restarts started by Windows Update and drops the ones a person started' {
        Mock Get-WinEvent {
            New-ShutdownEvent '2026-12-14T02:14:32Z' 'C:\Windows\uus\AMD64\MoUsoCoreWorker.exe' '0x80020010'
            New-ShutdownEvent '2026-12-12T02:04:26Z' 'C:\Windows\servicing\TrustedInstaller.exe' '0x80020003'
            New-ShutdownEvent '2026-12-11T08:00:00Z' 'C:\Windows\SystemApps\StartMenuExperienceHost.exe' '0x0'
            New-ShutdownEvent '2026-12-09T01:18:17Z' 'C:\Windows\system32\wininit.exe' '0x800000ff'
        } -ParameterFilter { -not $Oldest }
        $r = Get-WindowsUpdateRestarts -Days 30
        $r.readable | Should -BeTrue
        $r.windowDays | Should -Be 30
        @($r.events).Count | Should -Be 2
        $r.events[0].process | Should -Be 'MoUsoCoreWorker.exe'
        $r.events[0].timeUtc | Should -Be '2026-12-14T02:14:32Z'
        $r.events[0].reasonCode | Should -Be '0x80020010'
        $r.events[1].process | Should -Be 'TrustedInstaller.exe'
        # No account name in the published block.
        @($r.events[0].Keys | Sort-Object) | Should -Be @('process', 'reasonCode', 'timeUtc')
    }

    It 'counts an event that names the process without a path, and no look-alike name' {
        Mock Get-WinEvent {
            New-ShutdownEvent '2026-12-14T02:14:32Z' 'TrustedInstaller.exe' '0x80020003'
            New-ShutdownEvent '2026-12-13T02:14:32Z' 'NotTrustedInstaller.exe' '0x0'
            New-ShutdownEvent '2026-12-12T02:14:32Z' 'C:\Tools\MyMoUsoCoreWorker.exe' '0x0'
        } -ParameterFilter { -not $Oldest }
        $r = Get-WindowsUpdateRestarts
        @($r.events).Count | Should -Be 1
        $r.events[0].process | Should -Be 'TrustedInstaller.exe'
    }

    It 'reports an empty, readable result when the log holds no matching event' {
        Mock Get-WinEvent {
            Write-Error -Message 'No events were found' -ErrorId 'NoMatchingEventsFound' -ErrorAction Stop
        } -ParameterFilter { -not $Oldest }
        $r = Get-WindowsUpdateRestarts
        $r.readable | Should -BeTrue
        @($r.events).Count | Should -Be 0
    }

    It 'reports an unreadable log as unreadable, never as zero restarts' {
        Mock Get-WinEvent { throw 'access denied' } -ParameterFilter { -not $Oldest }
        $r = Get-WindowsUpdateRestarts
        $r.readable | Should -BeFalse
        $r.error | Should -Match 'access denied'
    }

    It 'says how far back the log goes, so a short log is not read as a clean window' {
        Mock Get-WinEvent { } -ParameterFilter { -not $Oldest }
        $r = Get-WindowsUpdateRestarts
        $r.logStartsUtc | Should -Be '2026-07-11T08:10:46Z'
    }
}

Describe 'disable-windows-update-autoreboot (#5350)' -Skip:($env:OS -ne 'Windows_NT') {

    BeforeAll {
        $script:Script = Join-Path $PSScriptRoot '../../infra/disable-windows-update-autoreboot.ps1'
    }

    BeforeEach {
        Mock Test-Path { $true } -ParameterFilter { "$Path" -like 'HKLM:*' }
        Mock Get-ItemProperty { [pscustomobject]@{} } -ParameterFilter { "$Path" -like 'HKLM:*' }
        Mock New-Item { }
        Mock Set-ItemProperty { }
        Mock Get-WinEvent { }
        Mock schtasks { }
    }

    It 'a dry run lists the values, among them active hours 06:00 to midnight, and writes nothing' {
        $out = (& $script:Script -WhatIf *>&1 | Out-String -Width 500)
        $out | Should -Match '\[DRY-RUN\] ActiveHoursStart = 6\b'
        $out | Should -Match '\[DRY-RUN\] ActiveHoursEnd = 0\b'
        $out | Should -Not -Match '\[OK\]'
        Should -Invoke Set-ItemProperty -Times 0
        Should -Invoke New-Item -Times 0
    }

    It 'names the window in which Windows may still restart and claims no protection' {
        $out = (& $script:Script -WhatIf *>&1 | Out-String -Width 500)
        $out | Should -Match 'may still restart .* between 00:00 and 06:00'
        $out | Should -Not -Match 'protected against'
    }

    # Elevated host only (the CI runner): the script refuses to write otherwise. Registry
    # cmdlets stay mocked, so nothing is written there either.
    It 'writes active hours 06:00 to midnight' -Skip:(-not ($env:OS -eq 'Windows_NT' -and ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator))) {
        $null = & $script:Script *>&1
        Should -Invoke Set-ItemProperty -Times 1 -Exactly -ParameterFilter { $Name -eq 'ActiveHoursStart' -and $Value -eq 6 }
        Should -Invoke Set-ItemProperty -Times 1 -Exactly -ParameterFilter { $Name -eq 'ActiveHoursEnd' -and $Value -eq 0 }
    }
}
