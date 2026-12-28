#Requires -Modules Pester
# roo-extensions#5803: spawn-claude.ps1 has to launch claude under Windows PowerShell 5.1
# too (the listener falls back to it on seats without pwsh). The REAL script runs as a child
# process on a throwaway tree, with a stub claude.cmd that records argv and stdin bytes.
# Windows only: the stub is a .cmd and the engine under test is powershell.exe.
# ASCII only on purpose: non-ASCII test data is built from [char] codes.

BeforeDiscovery {
    $script:notWindows = $env:OS -ne 'Windows_NT'
    $script:engines = @('powershell')
    if (Get-Command pwsh -ErrorAction SilentlyContinue) { $script:engines += 'pwsh' }
}

Describe 'spawn-claude.ps1 launches claude' -Skip:$notWindows {
    BeforeAll {
        $script:sources = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent  # <repo>/scripts
        $script:utf8 = New-Object System.Text.UTF8Encoding($false)
        # "reveil e-acute a-grave c-cedilla" with the accents, as a wake message would carry them
        $script:accented = 'r{0}veil {0} {1} {2}' -f [char]0xE9, [char]0xE0, [char]0xE7
        $script:nodeDir = Split-Path (Get-Command node -ErrorAction Stop).Source -Parent

        function New-Bench {
            param([string]$Name, [switch]$NoMcpEnv)

            # The space in the path is the point: it makes the arguments need quoting.
            $root = Join-Path $TestDrive "bench $Name"
            $repo = Join-Path $root 'repo'
            $bin = Join-Path $root 'bin'
            foreach ($d in @("$repo/scripts/dashboard-scheduler", "$repo/scripts/common", "$repo/scripts/mcp",
                    "$repo/mcps/internal/servers/roo-state-manager", $bin, "$root/home", "$root/temp dir", "$root/locks")) {
                New-Item -ItemType Directory -Path $d -Force | Out-Null
            }
            Copy-Item (Join-Path $script:sources 'dashboard-scheduler/spawn-claude.ps1') "$repo/scripts/dashboard-scheduler/"
            Copy-Item (Join-Path $script:sources 'common/path-guards.ps1') "$repo/scripts/common/"
            if (-not $NoMcpEnv) {
                [System.IO.File]::WriteAllText("$repo/mcps/internal/servers/roo-state-manager/.env", "X=1`n", $script:utf8)
            }
            [System.IO.File]::WriteAllText("$bin/claude.cmd", "@node `"%~dp0stub.js`" %*`r`n", $script:utf8)
            [System.IO.File]::WriteAllText("$bin/stub.js", @'
const fs = require('fs');
const chunks = [];
process.stdin.on('data', c => chunks.push(c));
process.stdin.on('end', () => {
  fs.writeFileSync(process.env.STUB_OUT, JSON.stringify({
    argv: process.argv.slice(2),
    stdin: Buffer.concat(chunks).toString('utf8')
  }));
});
'@, $script:utf8)
            [System.IO.File]::WriteAllText("$root/cfg.json", '{"mcpServers":{}}', $script:utf8)
            $payload = @{ timestamp = '2026-01-01T00:00:00Z'; content = $script:accented
                author = @{ machineId = 'm'; workspace = 'w' } } | ConvertTo-Json
            [System.IO.File]::WriteAllText("$root/payload.json", $payload, $script:utf8)
            return $root
        }

        function Invoke-Spawn {
            param([string]$Root, [string]$Engine, [string]$ChildPath)

            $engineExe = (Get-Command $Engine -ErrorAction Stop).Source
            if (-not $ChildPath) { $ChildPath = "$Root/bin;$env:PATH" }
            # A French seat's console code page: the child inherits it, and it is what mangles
            # a prompt written through the stdin StreamWriter.
            $savedInput = [Console]::InputEncoding
            [Console]::InputEncoding = [System.Text.Encoding]::GetEncoding(850)
            $saved = @{}
            $overrides = @{
                USERPROFILE = "$Root/home"; TEMP = "$Root/temp dir"; TMP = "$Root/temp dir"
                PATH = $ChildPath; STUB_OUT = "$Root/stub-out.json"; WAKE_DEFAULT_MODEL = $null
            }
            try {
                foreach ($k in $overrides.Keys) {
                    $saved[$k] = [Environment]::GetEnvironmentVariable($k)
                    [Environment]::SetEnvironmentVariable($k, $overrides[$k])
                }
                $log = & $engineExe -NoProfile -ExecutionPolicy Bypass `
                    -File "$Root/repo/scripts/dashboard-scheduler/spawn-claude.ps1" `
                    -Workspace bench -Model sonnet -TimeoutMinutes 2 -LockDir "$Root/locks" `
                    -McpConfig "$Root/cfg.json" -MessagePayloadFile "$Root/payload.json" 2>&1 | Out-String
                $code = $LASTEXITCODE
            } finally {
                foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k]) }
                [Console]::InputEncoding = $savedInput
            }
            $stub = $null
            if (Test-Path "$Root/stub-out.json") {
                $stub = [System.IO.File]::ReadAllText("$Root/stub-out.json", $script:utf8) | ConvertFrom-Json
            }
            return [pscustomobject]@{ ExitCode = $code; Log = $log; Stub = $stub }
        }
    }

    It 'passes its arguments and its UTF-8 prompt under <_>' -ForEach $engines {
        $root = New-Bench -Name "args-$_"
        $run = Invoke-Spawn -Root $root -Engine $_

        $run.ExitCode | Should -Be 0 -Because $run.Log
        $run.Stub | Should -Not -BeNullOrEmpty -Because $run.Log
        $argv = @($run.Stub.argv)
        $argv[0..3] | Should -Be @('-p', '-', '--dangerously-skip-permissions', '--model')
        $argv[4] | Should -Be 'sonnet'
        # One argument, not split on the space in the temp directory.
        $mcpArg = $argv[[array]::IndexOf($argv, '--mcp-config') + 1]
        $mcpArg | Should -Match 'temp dir[\\/]spawn-claude-mcp-bench-[0-9a-f]+\.json$'
        $run.Stub.stdin | Should -Match ([regex]::Escape($script:accented))
        $run.Stub.stdin.StartsWith('Tu es') | Should -BeTrue -Because 'no byte-order mark before the prompt'
    }

    It 'restores a missing MCP .env on a seat without pwsh' {
        $root = New-Bench -Name 'nopwsh' -NoMcpEnv
        [System.IO.File]::WriteAllText("$root/repo/scripts/mcp/restore-mcp-env.ps1",
            "[System.IO.File]::WriteAllText((Join-Path `$PSScriptRoot 'restored.marker'), 'ok')`nexit 0`n", $script:utf8)
        $bare = @("$root/bin", $script:nodeDir, "$env:SystemRoot\System32",
            "$env:SystemRoot\System32\WindowsPowerShell\v1.0") -join ';'

        $run = Invoke-Spawn -Root $root -Engine 'powershell' -ChildPath $bare

        $run.ExitCode | Should -Be 0 -Because $run.Log
        Test-Path "$root/repo/scripts/mcp/restored.marker" | Should -BeTrue -Because $run.Log
    }
}
