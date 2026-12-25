# Pester 5 tests for check-disk-free.ps1 (#3900).
#
# The TARGET always runs as a child `powershell.exe` (5.1) process -- the engine
# the fleet invokes this script with. The test HOST is pwsh 7 (Pester 5 is not
# shipped with Windows PowerShell 5.1).
#
# No drive state is mocked: thresholds are forced to impossible values (101/102)
# so the real machine drives exercise both branches deterministically -- the
# positive-control pattern (a guard must be PROVEN to fire, never assumed).
#
# Run:  pwsh -File scripts/testing/run-pester-tests.ps1 -Path scripts/infra/check-disk-free.Tests.ps1

BeforeAll {
    $target = Join-Path $PSScriptRoot 'check-disk-free.ps1'

    function Invoke-Target {
        param([string[]]$TargetArgs)
        $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $target @TargetArgs 2>&1 | Out-String
        return [pscustomobject]@{ Output = $out; Exit = $LASTEXITCODE }
    }
}

Describe 'check-disk-free.ps1 (#3900)' {
    It 'nominal run (thresholds 0) exits 0 with at least one [OK] drive line' {
        $r = Invoke-Target @('-WarnPercent', '0', '-BlockPercent', '0')
        $r.Exit | Should -Be 0
        $r.Output | Should -Match '\[OK\] [A-Z]: '
    }

    It 'forced WARN threshold (101%) exits 2 with a [WARN] line and deletes nothing' {
        $r = Invoke-Target @('-WarnPercent', '101', '-BlockPercent', '0')
        $r.Exit | Should -Be 2
        $r.Output | Should -Match '\[WARN\] [A-Z]: '
        $r.Output | Should -Match '\[check-disk-free\] WARN'
    }

    It 'forced BLOCK threshold (101%) exits 3 with a [BLOCK] line (block wins over warn)' {
        $r = Invoke-Target @('-WarnPercent', '101', '-BlockPercent', '101')
        $r.Exit | Should -Be 3
        $r.Output | Should -Match '\[BLOCK\] [A-Z]: '
        $r.Output | Should -Match '\[check-disk-free\] BLOCK'
    }

    It 'unreadable drive letter exits 1 with a warning (never silent)' {
        $r = Invoke-Target @('-Drive', 'X:')
        $r.Exit | Should -Be 1
        $r.Output | Should -Match 'unreadable or zero-sized'
    }

    It 'default drive list excludes G: (DriveFS reports Drive quota, #3893)' {
        $r = Invoke-Target @('-WarnPercent', '0', '-BlockPercent', '0')
        $r.Output | Should -Not -Match '(?m)^\[(OK|WARN|BLOCK)\] G:'
    }

    It '-Drive C: measures exactly C: and nothing else' {
        $r = Invoke-Target @('-Drive', 'C:', '-WarnPercent', '0', '-BlockPercent', '0')
        $r.Exit | Should -BeIn (0, 2, 3)
        (@([regex]::Matches($r.Output, '(?m)^\[(OK|WARN|BLOCK)\] [A-Z]:')) | Measure-Object).Count | Should -Be 1
        $r.Output | Should -Match '(?m)^\[(OK|WARN|BLOCK)\] C:'
    }

    It 'accepts one comma-separated -Drive string (arrays cannot cross -File)' {
        $r = Invoke-Target @('-Drive', 'C:,D:', '-WarnPercent', '0', '-BlockPercent', '0')
        $r.Exit | Should -BeIn (0, 2, 3)
        $letters = @([regex]::Matches($r.Output, '(?m)^\[(OK|WARN|BLOCK)\] ([A-Z]):') | ForEach-Object { $_.Groups[2].Value })
        $letters | Should -Be @('C', 'D')
    }

    It 'decides on the RAW free percent, never the rounded display (boundary)' {
        # #3900 review nit: calibrate a threshold strictly between round(raw,1)
        # and raw on a live drive -- under a rounded comparison the verdict flips.
        $disk = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='C:'"
        $raw = ([double]$disk.FreeSpace / [double]$disk.Size) * 100
        $rounded = [math]::Round($raw, 1)
        if ($raw -eq $rounded) { Set-ItResult -Skipped -Because 'live C: sits exactly on a tenth of a percent'; return }
        $t = $rounded + ($raw - $rounded) / 2
        $r = Invoke-Target @('-Drive', 'C:', '-WarnPercent', '0', '-BlockPercent', "$t")
        # Exclude the race where free space crossed the threshold mid-run.
        $disk2 = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='C:'"
        $raw2 = ([double]$disk2.FreeSpace / [double]$disk2.Size) * 100
        if (($raw -lt $t) -ne ($raw2 -lt $t)) { Set-ItResult -Skipped -Because 'free space moved across the threshold during the run'; return }
        if ($raw -gt $t) {
            $r.Exit | Should -Be 0    # raw above: OK, though rounded < t would BLOCK
            $r.Output | Should -Match '(?m)^\[OK\] C:'
        } else {
            $r.Exit | Should -Be 3    # raw below: BLOCK, though rounded >= t would pass
            $r.Output | Should -Match '(?m)^\[BLOCK\] C:'
        }
    }
}

# #5566: an alias created by `subst` shows up in Win32_LogicalDisk as a fixed
# drive carrying the figures of the volume it points to. Measured, it counts
# that volume twice.
Describe 'check-disk-free.ps1 - subst aliases (#5566)' {

    BeforeAll {
        # One real alias, on a letter no drive and no alias uses, pointing at a
        # directory of a fixed volume. It lives in the logon session only and is
        # removed in AfterAll.
        $script:AliasLetter = $null
        $script:AliasSkip = 'no free drive letter for the alias'
        $script:AliasDir = $null
        $script:TargetLetter = $null

        $taken = @(Get-CimInstance Win32_LogicalDisk | ForEach-Object { $_.DeviceID })
        $taken += @(Get-PSDrive -PSProvider FileSystem | ForEach-Object { "$($_.Name):" })
        $taken += @(& subst.exe 2>$null | ForEach-Object { if ("$_" -match '^\s*([A-Za-z]):\\:') { $Matches[1].ToUpper() + ':' } })
        $free = @('W:', 'Y:', 'Z:') | Where-Object { $taken -notcontains $_ } | Select-Object -First 1
        if (-not $free) { return }

        # The aliased volume: a fixed drive that is neither C: nor G:.
        $hostDisk = Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3 AND DeviceID LIKE '%:'" |
            Where-Object { $_.DeviceID -ne 'C:' -and $_.DeviceID -ne 'G:' } | Select-Object -First 1
        if (-not $hostDisk) { $script:AliasSkip = 'no fixed volume to alias besides C: and G:'; return }
        $script:TargetLetter = $hostDisk.DeviceID

        # A rooted path: "D:subst-alias-x" (no backslash) is drive-relative and
        # the alias then points at whatever that drive holds as current folder.
        $script:AliasDir = Join-Path ($hostDisk.DeviceID + '\') ('subst-alias-' + [guid]::NewGuid().ToString('N'))
        try { New-Item -ItemType Directory -Path $script:AliasDir -ErrorAction Stop | Out-Null }
        catch { $script:AliasSkip = "cannot create the alias target: $($_.Exception.Message)"; return }

        $created = (& subst.exe $free $script:AliasDir 2>&1 | Out-String)
        if ($LASTEXITCODE -ne 0) {
            $script:AliasSkip = "subst refused the alias: $($created.Trim())"
            return
        }

        # The alias must be visible as a fixed disk; otherwise this seat cannot
        # reproduce the double count and the test says so instead of passing.
        $seen = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$free'"
        if (-not $seen -or $seen.DriveType -ne 3) {
            & subst.exe $free /D | Out-Null
            $script:AliasSkip = 'the alias is not enumerated as a fixed disk on this seat'
            return
        }
        $script:AliasLetter = $free
    }

    AfterAll {
        if ($script:AliasLetter) { & subst.exe "$($script:AliasLetter)" /D | Out-Null }
        if ($script:AliasDir -and (Test-Path -LiteralPath $script:AliasDir)) {
            Remove-Item -LiteralPath $script:AliasDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    # A letter given as an alias is dropped even when it is the one drive asked
    # for: the exclusion holds on both paths, not only on the default list.
    It 'a letter given as a subst alias is neither measured nor counted (explicit list)' {
        $r = Invoke-Target @('-Drive', 'L:', '-SubstAlias', 'L:', '-WarnPercent', '0', '-BlockPercent', '0')
        $r.Output | Should -Not -Match '(?m)^\[(OK|WARN|BLOCK)\] L:'
        $r.Output | Should -Match '\[check-disk-free\] alias subst ignored \(same figures as its target\): L:'
        $r.Output | Should -Not -Match '(?m)^\[(OK|WARN|BLOCK)\] [A-Z]:'
        $r.Exit | Should -Be 1   # nothing left to measure: never silent
        $r.Output | Should -Match 'No fixed drive found to measure'
    }

    It 'a real alias letter is dropped from the default list, its volume measured once' {
        $alias = $script:AliasLetter
        if (-not $alias) { Set-ItResult -Skipped -Because $script:AliasSkip; return }

        # Positive control, in the test host: the alias IS enumerated as a fixed
        # drive, with the figures of its target. Without the fix it is measured.
        # (Not $target: Invoke-Target reads that name for the script path.)
        $listed = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$alias'"
        $listed | Should -Not -BeNullOrEmpty
        $targetDisk = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$($script:TargetLetter)'"
        [double]$listed.Size | Should -Be ([double]$targetDisk.Size)

        # Every alias letter of the seat is excluded, not only the one created
        # here: the count is compared with the fixed drives minus those.
        $aliasLetters = @(& subst.exe 2>$null | ForEach-Object { if ("$_" -match '^\s*([A-Za-z]):\\:') { $Matches[1].ToUpper() + ':' } })
        $fixed = @(Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3 AND DeviceID LIKE '%:'")
        $expected = @($fixed | Where-Object { $_.DeviceID -ne 'G:' -and $aliasLetters -notcontains $_.DeviceID }).Count

        $r = Invoke-Target @('-WarnPercent', '0', '-BlockPercent', '0')
        $r.Output | Should -Not -Match ("(?m)^\[(OK|WARN|BLOCK)\] {0}" -f [regex]::Escape($alias))
        $r.Output | Should -Match ("\[check-disk-free\] alias subst ignored \(same figures as its target\): {0} => " -f [regex]::Escape($alias))
        $measured = @([regex]::Matches($r.Output, '(?m)^\[(OK|WARN|BLOCK)\] ([A-Z]):'))
        $measured.Count | Should -Be $expected
        $r.Exit | Should -BeIn (0, 2, 3)
    }
}
