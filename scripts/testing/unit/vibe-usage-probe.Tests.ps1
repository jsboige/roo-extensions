# vibe-usage-probe.ps1 (#5541): the plan read out of the tick's way.
# The tick asks the client for its plan when the last reading has aged out; under load the
# client takes minutes to answer and a tick that waits delays every launch. This helper asks
# the same question in the background and writes plan.json for the NEXT tick. It decides
# nothing: the tick reads the file and applies the gate.

BeforeAll {
    $script:probe = (Resolve-Path "$PSScriptRoot/../../scheduling/vibe-usage-probe.ps1").Path
    $script:shell = (Get-Process -Id $PID).Path
    $script:python = (Get-Command python -ErrorAction SilentlyContinue).Source

    function New-State([string]$Answer) {
        $root = Join-Path ([System.IO.Path]::GetTempPath()) ("nbcoder-probe-" + [guid]::NewGuid().ToString('N'))
        $null = New-Item -ItemType Directory -Force $root
        Set-Content "$root/driver.py" ("import sys`nprint('$Answer')`n")
        return $root
    }

    function Invoke-Probe([string]$Root, [string[]]$More = @()) {
        $out = & $script:shell -NoProfile -ExecutionPolicy Bypass -File $script:probe `
            -Python $script:python -AcpDriver "$Root/driver.py" -CoursIA $Root -StateDir $Root @More 2>&1 | Out-String
        return @{ rc = $LASTEXITCODE; out = $out }
    }
}

Describe 'vibe-usage-probe' {
    AfterEach { if ($script:root) { Remove-Item -Recurse -Force $script:root } }

    It 'writes the plan it reads' {
        $script:root = New-State 'answer: Vibe plan: 54% used, resets on 1 Jan 2027.'
        $r = Invoke-Probe $script:root
        $r.rc | Should -Be 0
        $plan = Get-Content "$($script:root)/plan.json" -Raw | ConvertFrom-Json
        $plan.pct | Should -Be 54
        $plan.epoch | Should -BeGreaterThan 0
    }

    It 'writes nothing, and says so, when the client stays silent' {
        $script:root = New-State 'INITIALIZE_FAILED: null'
        $r = Invoke-Probe $script:root -More @('-Attempts', '1')
        $r.rc | Should -Be 1
        Test-Path "$($script:root)/plan.json" | Should -BeFalse
        (Get-Content "$($script:root)/usage-probe.log" -Raw) | Should -Match 'attempt 1/1 unreadable: INITIALIZE_FAILED: null'
    }
}
