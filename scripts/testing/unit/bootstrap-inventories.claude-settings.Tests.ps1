# jsboige/claudish#1136: the daily inventory task also publishes the seat's masked
# claude-settings snapshot, and its exit code tells when one of the two is not up to date.
# The real script runs in a child process, in a fixture repository whose two RSM CLIs are
# replaced by stand-ins that log their arguments: no store, no Drive, no real settings.

BeforeDiscovery { $nodeAtDiscovery = [bool](Get-Command node -ErrorAction SilentlyContinue) }

Describe 'Bootstrap-AllInventories: claude-settings snapshot' -Skip:(-not $nodeAtDiscovery) {
    BeforeAll {
        $script:source = (Resolve-Path "$PSScriptRoot/../../inventory/Bootstrap-AllInventories.ps1").Path
        $script:shell = (Get-Process -Id $PID).Path
        $script:utf8 = [System.Text.UTF8Encoding]::new($false)
        $script:savedEnv = @{ COMPUTERNAME = $env:COMPUTERNAME; TEMP = $env:TEMP }

        function Write-Fixture([string]$Path, [string]$Text) {
            $dir = Split-Path $Path -Parent
            if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
            [System.IO.File]::WriteAllText($Path, $Text, $script:utf8)
        }

        function Invoke-Bootstrap([string[]]$More = @()) {
            $out = & $script:shell -NoProfile -ExecutionPolicy Bypass -File "$script:root/scripts/inventory/Bootstrap-AllInventories.ps1" -SharedStatePath "$script:root/shared" -MaxAge 12 @More
            $code = $LASTEXITCODE
            $calls = @()
            if (Test-Path "$script:root/calls.txt") { $calls = @(Get-Content "$script:root/calls.txt") }
            [pscustomobject]@{ Code = $code; Out = ($out -join "`n"); Calls = $calls }
        }
    }

    BeforeEach {
        $script:root = Join-Path ([string](Get-PSDrive TestDrive).Root) ([guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path "$script:root/scripts/inventory", "$script:root/tmp" -Force | Out-Null
        Copy-Item $script:source "$script:root/scripts/inventory/Bootstrap-AllInventories.ps1"
        $env:COMPUTERNAME = 'MYIA-FIXTURE'
        $env:TEMP = "$script:root/tmp"
        $env:FX_CALLS = "$script:root/calls.txt"
        $env:FX_INVENTORY_EXIT = '0'
        $env:FX_SETTINGS_EXIT = '0'

        $inventory = '{"machineId":"myia-fixture","timestamp":"t","inventory":{"a":1},"paths":{"b":1}}'
        Write-Fixture "$script:root/shared/inventories/myia-fixture.json" $inventory
        Write-Fixture "$script:root/scripts/inventory/Get-MachineInventory.ps1" @"
param([string]`$MachineId, [string]`$OutputPath)
New-Item -ItemType Directory -Path (Split-Path `$OutputPath -Parent) -Force | Out-Null
[System.IO.File]::WriteAllText(`$OutputPath, '$inventory')
"@
        $script:cli = "$script:root/mcps/internal/servers/roo-state-manager/scripts"
        $stand = "import fs from 'node:fs'; fs.appendFileSync(process.env.FX_CALLS, 'NAME ' + process.argv.slice(2).join(' ') + '\n');"
        Write-Fixture "$script:cli/rsm-inventory-save.mjs" ($stand.Replace('NAME', 'inventory') + ' process.exit(Number(process.env.FX_INVENTORY_EXIT));')
        Write-Fixture "$script:cli/rsm-claude-settings-publish.mjs" ($stand.Replace('NAME', 'settings') + @"
 console.log('a line of the service log');
const code = Number(process.env.FX_SETTINGS_EXIT);
if (code) console.error('ERROR: published, but the reader still finds nothing'); else console.log('{"ok":true,"published":true}');
process.exit(code);
"@)
    }

    AfterEach {
        $env:COMPUTERNAME = $script:savedEnv.COMPUTERNAME
        $env:TEMP = $script:savedEnv.TEMP
        Remove-Item Env:FX_CALLS, Env:FX_INVENTORY_EXIT, Env:FX_SETTINGS_EXIT -ErrorAction SilentlyContinue
    }

    It 'publishes the settings even when the inventory is fresh, with the same age limit' {
        $r = Invoke-Bootstrap
        $r.Code | Should -Be 0
        $r.Calls | Should -Be @('settings --max-age-hours 12')
        $r.Out | Should -Match '"published":true'
        $r.Out | Should -Not -Match 'service log'
    }

    It 'is red when the settings are not published, and says why' {
        $env:FX_SETTINGS_EXIT = '1'
        $r = Invoke-Bootstrap
        $r.Code | Should -Be 1
        $r.Out | Should -Match 'the reader still finds nothing'
    }

    It 'is red, without a crash, when the submodule does not have the CLI yet' {
        Remove-Item "$script:cli/rsm-claude-settings-publish.mjs"
        $r = Invoke-Bootstrap
        $r.Code | Should -Be 1
        $r.Out | Should -Match 'rsm-claude-settings-publish.mjs'
    }

    It 'still publishes the settings when the inventory fails, and stays red' {
        $env:FX_INVENTORY_EXIT = '1'
        $r = Invoke-Bootstrap @('-Force')
        $r.Code | Should -Be 1
        $r.Calls.Count | Should -Be 2
        $r.Calls[1] | Should -Be 'settings --max-age-hours 12 --force'
    }

    It 'is green when both are published' {
        (Invoke-Bootstrap @('-Force')).Code | Should -Be 0
    }
}
