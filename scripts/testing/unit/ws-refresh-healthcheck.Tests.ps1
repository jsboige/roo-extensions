# Contract for the independent ws-refresh layer (#5524).
BeforeAll {
    $source = Get-Content (Join-Path $PSScriptRoot '../../mcp-watchdog/mcp-chain-healthcheck.ps1') -Raw
    $fn = [regex]::Match($source, '(?ms)^function Test-WsRefresh \{.*?^\}').Value
    . ([scriptblock]::Create($fn))
    $script:RsmServerDir = Join-Path $TestDrive 'server'
    $dir = Join-Path $script:RsmServerDir 'scripts'
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    $script:probe = Join-Path $dir 'probe-ws-refresh.mjs'
}

Describe 'ws-refresh healthcheck layer' {
    It 'maps a current probe to OK' {
        Set-Content $script:probe "console.log('ws-refresh current'); process.exitCode = 0;"
        $r = Test-WsRefresh
        $r.Ok | Should -BeTrue
        $r.Detail | Should -Be 'ws-refresh current'
    }
    It 'maps disabled to N/A' {
        Set-Content $script:probe "console.log('ws-refresh disabled'); process.exitCode = 0;"
        (Test-WsRefresh).NA | Should -BeTrue
    }
    It 'keeps the reason of a failing probe' {
        Set-Content $script:probe "console.log('ws-refresh no-lease'); process.exitCode = 2;"
        $r = Test-WsRefresh
        $r.Ok | Should -BeFalse
        $r.Detail | Should -Be 'ws-refresh no-lease'
    }
    It 'does not turn an undetermined probe green' {
        Set-Content $script:probe "console.log('ws-refresh incomplete-config'); process.exitCode = 3;"
        $r = Test-WsRefresh
        $r.Undetermined | Should -BeTrue
        $r.Detail | Should -Be 'ws-refresh incomplete-config'
    }
    It 'does not read a mute probe as healthy, even at exit 0' {
        Set-Content $script:probe "process.exitCode = 0;"
        $r = Test-WsRefresh
        $r.Ok | Should -BeNullOrEmpty
        $r.Undetermined | Should -BeTrue
        $r.Detail | Should -Match 'exit 0'
    }
    It 'does not turn an unexpected exit green' {
        Set-Content $script:probe "console.log('unexpected'); process.exitCode = 9;"
        (Test-WsRefresh).Undetermined | Should -BeTrue
    }
    It 'propagates undetermined into the tick and exit' {
        $source | Should -Match "Status = 'UNDETERMINED'"
        $source | Should -Match '\$status -eq ''NA'' -or \$status -eq ''UNDETERMINED'''
        $source | Should -Match 'mesure indeterminee'
    }
}
