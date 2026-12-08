<#
.SYNOPSIS
    Behavioural test: -Mode Stdio honours -MinAgeHours, and the installer drives the consolidated script.

.DESCRIPTION
    `-Mode Stdio -Execute -MinAgeHours 18` — the exact command line the installer writes — silently
    killed processes older than 12 h: `Invoke-StdioMode` computed its cutoff from `-OlderThanHours`
    and never read `-MinAgeHours`. A threshold that does not act is worse than a missing one: the
    operator asks for 18 h and gets 12 (#5153).

    The witness is behavioural. In Stdio mode the threshold line is printed BEFORE the WMI query,
    so it is visible on any seat, whatever it hosts, and the run stays read-only (no -Execute).
    Red on the pre-#5153 script (which printed `OlderThan: 12 h` whatever -MinAgeHours said).

    The second half pins the installer: it must target `scripts/mcp/cleanup-mcp-zombies.ps1`
    (the archived `cleanup-mcp-stdio-zombies.ps1` no longer exists, so the old default stopped on
    `Script not found`) and must pass `-Mode Stdio`. Those are read from the file, so the test runs
    everywhere; the `-WhatIf` execution is Windows-only (scheduled-task cmdlets) and is skipped
    elsewhere. The wrapper test runs everywhere too; only its exit-code check is Windows-only,
    because the consolidated script needs WMI.

    Env overrides (mutation checks): CMZ_SCRIPT_PATH, CMZ_INSTALLER_PATH, CMZ_PS_EXE.

.NOTES
    Issue #5153. Requires Pester 5+.
#>

BeforeDiscovery {
    # -Skip: is evaluated at discovery time, so the flag must be decided here (#pester gotcha).
    $script:onWindows = ($PSVersionTable.PSVersion.Major -lt 6) -or $IsWindows
}

Describe 'cleanup-mcp-zombies: -Mode Stdio honours -MinAgeHours (#5153)' {

    BeforeAll {
        $script:scriptPath = if ($env:CMZ_SCRIPT_PATH) {
            $env:CMZ_SCRIPT_PATH
        } else {
            Join-Path $PSScriptRoot '..\..\..\scripts\mcp\cleanup-mcp-zombies.ps1'
        }
        $script:installerPath = if ($env:CMZ_INSTALLER_PATH) {
            $env:CMZ_INSTALLER_PATH
        } else {
            Join-Path $PSScriptRoot '..\..\..\scripts\maintenance\install-mcp-zombie-cleanup-schtask.ps1'
        }
        # The backwards-compatibility entry point: tasks installed before #5153 point at it.
        $script:wrapperPath = Join-Path $PSScriptRoot '..\..\..\scripts\maintenance\cleanup-mcp-stdio-zombies.ps1'

        $script:PsExe = if (-not [string]::IsNullOrEmpty($env:CMZ_PS_EXE)) {
            $env:CMZ_PS_EXE
        } elseif (Get-Command powershell.exe -ErrorAction SilentlyContinue) {
            'powershell.exe'
        } else {
            'pwsh'
        }
        $script:PsBase = @('-NoProfile')
        if ([System.IO.Path]::GetFileNameWithoutExtension($script:PsExe) -eq 'powershell') {
            $script:PsBase += @('-ExecutionPolicy', 'Bypass')
        }

        # Runs the script in a child process (its `exit` must not end the Pester run) and
        # returns output + exit code. Read-only: no -Execute is ever passed.
        $script:InvokeScript = {
            param([string]$Exe, [string[]]$Base, [string]$Path, [string[]]$ScriptArgs)
            $out = & $Exe @Base -File $Path @ScriptArgs 2>&1
            [pscustomobject]@{ Output = ($out | Out-String); ExitCode = $LASTEXITCODE }
        }

        $script:stdio18 = & $script:InvokeScript -Exe $script:PsExe -Base $script:PsBase -Path $script:scriptPath -ScriptArgs @('-Mode', 'Stdio', '-MinAgeHours', '18')
        $script:stdioDefault = & $script:InvokeScript -Exe $script:PsExe -Base $script:PsBase -Path $script:scriptPath -ScriptArgs @('-Mode', 'Stdio')
        $script:stdioConflict = & $script:InvokeScript -Exe $script:PsExe -Base $script:PsBase -Path $script:scriptPath -ScriptArgs @('-Mode', 'Stdio', '-OlderThanHours', '5')

        $script:installerContent = Get-Content $script:installerPath -Raw
    }

    It 'Regression: -Mode Stdio -MinAgeHours 18 announces an 18 h threshold' {
        $script:stdio18.Output | Should -Match 'MinAge:\s+18\s*h' -Because 'the requested threshold must be the one applied; before #5153 the script announced 12 h whatever -MinAgeHours said'
    }

    It 'Regression: the pre-#5153 announcement (a 12 h cutoff under -MinAgeHours 18) is gone' {
        $script:stdio18.Output | Should -Not -Match '(OlderThan|MinAge):\s+12\s*h' -Because 'a 12 h cutoff under -MinAgeHours 18 is the defect reported in #5153'
    }

    It 'Default Stdio threshold is unchanged at 12 h' {
        $script:stdioDefault.Output | Should -Match 'MinAge:\s+12\s*h'
    }

    It 'A threshold that does not act in the chosen mode is refused loudly, not accepted' {
        $script:stdioConflict.ExitCode | Should -Be 2 -Because '-OlderThanHours acts only in Cluster mode; accepting it under -Mode Stdio is how the two thresholds diverged'
        $script:stdioConflict.Output | Should -Match '\[REFUSE\].*-OlderThanHours'
    }

    It 'The installer targets the consolidated script, not the archived one' {
        # The default path, not the maybe-overridden one: CMZ_SCRIPT_PATH exists to mutation-test
        # the cleanup script and must not decide what the installer ships with.
        $defaultScript = Join-Path $PSScriptRoot '..\..\..\scripts\mcp\cleanup-mcp-zombies.ps1'
        [System.IO.Path]::GetFileName($defaultScript) | Should -Be 'cleanup-mcp-zombies.ps1'
        Test-Path $defaultScript | Should -BeTrue -Because 'the default -ScriptPath must resolve to an existing script'
        $script:installerContent | Should -Match "'\.\.\\mcp\\cleanup-mcp-zombies\.ps1'" -Because 'the default -ScriptPath must resolve to scripts/mcp/cleanup-mcp-zombies.ps1 (#3323 consolidation)'
        $script:installerContent | Should -Not -Match "PSScriptRoot\s+'cleanup-mcp-stdio-zombies\.ps1'" -Because 'that script was archived in #3323; the old default stopped the installer on Script not found'
    }

    It 'The installer drives -Mode Stdio' {
        $script:installerContent | Should -Match '-Mode Stdio -Execute -MinAgeHours' -Because 'the consolidated script needs an explicit mode; without it the Stdio cleanup task would run a Cluster pass'
    }

    It 'The installer tells the operator to dry-run first' {
        $script:installerContent | Should -Match 'SupportsShouldProcess' -Because 'UAC & dry-run discipline: the -WhatIf envelope is part of the gesture'
        $script:installerContent | Should -Match '\.SYNOPSIS|\.EXAMPLE' # doc block present
        $script:installerContent | Should -Match 'WhatIf'
    }

    It 'The backwards-compatibility wrapper forwards -MinAgeHours by name' {
        # Pre-#5153 the wrapper splatted an array, so `-Mode` bound to -OlderThanHours and the
        # call died before reaching the script. Legacy scheduled tasks still use this path.
        $wrapper = & $script:InvokeScript -Exe $script:PsExe -Base $script:PsBase -Path $script:wrapperPath -ScriptArgs @('-MinAgeHours', '18')
        $wrapper.Output | Should -Match '\[Mode: Stdio\]' -Because 'the wrapper must reach the consolidated script'
        $wrapper.Output | Should -Match 'MinAge:\s+18\s*h' -Because '-MinAgeHours must arrive by name: bound positionally, -Mode landed in -OlderThanHours and the call died'
        $wrapper.Output | Should -Not -Match 'Impossible de convertir|Cannot convert'
        # Past the banner the exit code is the consolidated script's, not the wrapper's. That
        # script needs WMI: on a Windows seat a read-only Stdio run ends in exit 0. Elsewhere
        # `Get-CimInstance` does not exist (measured 08/12, pwsh 7.7.0 / Ubuntu 26.04: the
        # HEAD wrapper prints the banner and exits 1), so the exit code is read only where the
        # script can complete — the output above is read everywhere, CI's Linux runner included.
        if ($script:onWindows) {
            $wrapper.ExitCode | Should -Be 0 -Because 'a legacy task calling the wrapper must reach the consolidated script'
        }
    }

    It 'The installer dry-run touches nothing and reports the Stdio invocation' -Skip:(-not $script:onWindows) {
        $out = & $script:PsExe @($script:PsBase) -File $script:installerPath -WhatIf 2>&1
        $text = ($out | Out-String)
        $LASTEXITCODE | Should -Be 0
        $text | Should -Match 'DRY RUN \(-WhatIf\)\s*:\s*nothing registered'
        $text | Should -Match '-Mode Stdio -Execute -MinAgeHours 18'
    }
}
