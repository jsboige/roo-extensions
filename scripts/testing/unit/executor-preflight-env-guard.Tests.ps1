<#
.SYNOPSIS
    Guards the live RSM config check wired into the executor pre-flight (roo-extensions #5218).

.DESCRIPTION
    On ai-01 (08/12) the live RSM config file -- mcps/internal/servers/roo-state-manager/.env,
    the only file the wrapper and the server read -- vanished on 08/12. Every host started
    afterwards came up with no configuration at all; the hosts already running kept theirs, so
    the session looked alive, and the loss stayed silent for 2h45 while the scheduled hosts
    kept starting without keys. The executor pre-flight of that morning verified the build and
    said READY.

    This file guards the guard in CODE:

    - BEHAVIOUR: the REAL state function and the REAL exit block are extracted from
      executor-preflight.ps1 and run here against fixtures (the extraction of the #4918
      suite, workspace-refusal). No file, an empty file and a non-empty file are three
      different outcomes, and a hidden file counts like any other: without -Force,
      Get-Item refuses a hidden file while Test-Path still sees it (measured on the
      ubuntu runner, where a dot-file is hidden by name; on Windows, attribute set).
    - TEXT contracts: the check sits after the submodule is materialized and before anything
      builds; it is unconditional (not a "skip when the script is absent" probe); the three
      readers of that path agree on it; and both executor entry points name the verdict and
      its remedy.

.NOTES
    Requires Pester 5+. Pure ASCII on purpose (Windows PowerShell 5.1 reads a BOM-less
    script as ANSI).

    Run: powershell -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/executor-preflight-env-guard.Tests.ps1
#>

Describe 'Executor pre-flight live RSM config check (#5218)' {

    BeforeAll {
        # Forward slashes on purpose: these paths reach raw .NET APIs, which do not treat
        # "\" as a separator on the ubuntu runner. Windows accepts "/" as well.
        $repoRoot = Join-Path $PSScriptRoot '../../..'
        $preflightPath = Join-Path $repoRoot 'scripts/claude/executor-preflight.ps1'
        $preflight = [System.IO.File]::ReadAllText($preflightPath)

        # Same extraction as the #4918 suite: the block that opens on the first line matching
        # the pattern, to the brace that closes it.
        function Get-BlockText([string]$Text, [string]$FirstLinePattern) {
            $lines  = $Text -split "`r?`n"
            $start  = -1
            for ($i = 0; $i -lt $lines.Count; $i++) { if ($lines[$i] -match $FirstLinePattern) { $start = $i; break } }
            if ($start -lt 0) { throw "no line matches '$FirstLinePattern'" }
            $depth = 0
            for ($i = $start; $i -lt $lines.Count; $i++) {
                $depth += ([regex]::Matches($lines[$i], '\{')).Count
                $depth -= ([regex]::Matches($lines[$i], '\}')).Count
                if ($i -gt $start -and $depth -le 0) { return ($lines[$start..$i] -join "`n") }
            }
            throw "closing brace not found after '$FirstLinePattern'"
        }
        $script:stateFnText = Get-BlockText $preflight '^function Get-LiveMcpEnvState \{'
        $script:exitText    = Get-BlockText $preflight '^\s*if \(\$liveMcpEnvState -ne ''present''\) \{'

        # The line that measures the state. It sits just above the verdict block and carries the
        # path; the block alone only reads the variable.
        $script:measureLines = @($preflight -split "`r?`n" | Where-Object { $_ -match '^\s*\$liveMcpEnvState = Get-LiveMcpEnvState -Path ' })
        if ($script:measureLines.Count -ne 1) { throw "expected exactly one state line in the pre-flight, found $($script:measureLines.Count)" }
        $script:measureText = $script:measureLines[0].Trim()

        # A minimal checkout shape: only the directory the check reads. Forward slashes on
        # purpose: the ubuntu runner does not treat "\" as a separator.
        # $Content is untyped on purpose: an unpassed [string] is '' (PS 5.1), which would turn
        # the "no file" fixture into an empty file.
        function New-ConfigFixture {
            param([string]$Name, [object]$Content, [switch]$Directory)
            $root = Join-Path $TestDrive $Name
            $dir = Join-Path $root 'mcps/internal/servers/roo-state-manager'
            New-Item -ItemType Directory -Force -Path $dir | Out-Null
            $path = Join-Path $dir '.env'
            if ($Directory) {
                New-Item -ItemType Directory -Force -Path $path | Out-Null
            } elseif ($null -ne $Content) {
                [System.IO.File]::WriteAllText($path, $Content, (New-Object System.Text.UTF8Encoding($false)))
            }
            return [pscustomobject]@{ Repo = $root; Path = $path }
        }

        # A dot-file is hidden by name on Linux (the ubuntu CI runner measured Get-Item
        # refusing it). On Windows the attribute has to be set on purpose.
        function Hide-ConfigFile([string]$Path) {
            if ([System.Environment]::OSVersion.Platform -eq 'Win32NT') {
                [System.IO.File]::SetAttributes($Path, ([System.IO.File]::GetAttributes($Path) -bor [System.IO.FileAttributes]::Hidden))
            }
        }

        # The real state function, as the pre-flight calls it.
        function Get-State([pscustomobject]$Fixture) {
            . ([scriptblock]::Create($script:stateFnText))
            return Get-LiveMcpEnvState -Path $Fixture.Path
        }

        # The real state line and the real exit block, the fixture standing in for the checkout.
        # The block either throws its verdict or falls through: only the file decides which.
        function Invoke-EnvGuard([pscustomobject]$Fixture) {
            . ([scriptblock]::Create($script:stateFnText))
            $RepoRoot = $Fixture.Repo
            . ([scriptblock]::Create($script:measureText))
            try {
                & ([scriptblock]::Create($script:exitText))
                return 'NO THROW'
            } catch {
                return $_.Exception.Message
            }
        }
    }

    Context 'Behaviour: the real state function is executed' {

        It 'No file at all is absent (the ai-01 state on 08/12)' {
            $fx = New-ConfigFixture -Name 'state-absent'
            Get-State $fx | Should -Be 'absent'
        }

        It 'An empty file is empty, which is not present' {
            $fx = New-ConfigFixture -Name 'state-empty' -Content ''
            Get-State $fx | Should -Be 'empty'
        }

        It 'A non-empty file is present (the control: a healthy seat is not blocked)' {
            $fx = New-ConfigFixture -Name 'state-present' -Content "A=1`n"
            Get-State $fx | Should -Be 'present'
        }

        It 'A directory named .env is not a config file' {
            $fx = New-ConfigFixture -Name 'state-directory' -Directory
            Get-State $fx | Should -Be 'absent'
        }

        It 'A hidden empty file is empty, not present (Get-Item refuses a hidden file without -Force)' {
            $fx = New-ConfigFixture -Name 'state-hidden-empty' -Content ''
            Hide-ConfigFile $fx.Path
            Get-State $fx | Should -Be 'empty'
        }

        It 'A hidden non-empty file is present (the control: a healthy seat is not blocked)' {
            $fx = New-ConfigFixture -Name 'state-hidden-present' -Content "A=1`n"
            Hide-ConfigFile $fx.Path
            Get-State $fx | Should -Be 'present'
        }
    }

    Context 'Behaviour: the real exit block is executed' {

        It 'Blocks with a named verdict when the file is absent, and names the path it measured' {
            $message = Invoke-EnvGuard (New-ConfigFixture -Name 'exit-absent')
            $message | Should -Match '^\[ENV-MISSING\] The live RSM config file is absent: mcps/internal/servers/roo-state-manager/\.env\. '
        }

        It 'Blocks with the same verdict when the file is empty' {
            $message = Invoke-EnvGuard (New-ConfigFixture -Name 'exit-empty' -Content '')
            $message | Should -Match '^\[ENV-MISSING\] The live RSM config file is empty: mcps/internal/servers/roo-state-manager/\.env\. '
        }

        It 'Does not block a seat whose file is present (control)' {
            $message = Invoke-EnvGuard (New-ConfigFixture -Name 'exit-present' -Content "A=1`n")
            $message | Should -Be 'NO THROW'
        }

        It 'Blocks with the same verdict when a hidden file is empty' {
            $fx = New-ConfigFixture -Name 'exit-hidden-empty' -Content ''
            Hide-ConfigFile $fx.Path
            $message = Invoke-EnvGuard $fx
            $message | Should -Match '^\[ENV-MISSING\] The live RSM config file is empty: mcps/internal/servers/roo-state-manager/\.env\. '
        }

        It 'Does not block a seat whose hidden file is present' {
            $fx = New-ConfigFixture -Name 'exit-hidden-present' -Content "A=1`n"
            Hide-ConfigFile $fx.Path
            $message = Invoke-EnvGuard $fx
            $message | Should -Be 'NO THROW'
        }

        It 'The verdict says that no build was attempted, and carries the remedy' {
            $message = Invoke-EnvGuard (New-ConfigFixture -Name 'exit-remedy')
            $message | Should -Match 'No build was attempted\. '
            $message | Should -Match 'Remedy: run scripts/mcp/restore-mcp-env\.ps1'
            $message | Should -Match 'then run scripts/claude/executor-preflight\.ps1 again\.$'
        }

        It 'The verdict says why the session looks alive: the hosts already running keep their config' {
            $message = Invoke-EnvGuard (New-ConfigFixture -Name 'exit-alive')
            $message | Should -Match 'Every RSM host started from now on has no configuration at all'
            $message | Should -Match 'hosts already running keep theirs in memory'
        }
    }

    Context 'Text contracts on the pre-flight' {

        It 'parses executor-preflight.ps1 under this engine, and carries no PS7-only syntax' {
            $tokens = $null; $errors = $null
            [void][System.Management.Automation.Language.Parser]::ParseInput($preflight, [ref]$tokens, [ref]$errors)
            ($errors | ForEach-Object { $_.Message }) -join ' | ' | Should -BeNullOrEmpty
            @($tokens | Where-Object { $_.Kind -in @('QuestionQuestion', 'QuestionColon') }).Count | Should -Be 0
        }

        It 'checks after the submodule is materialized, and before anything builds' {
            $materializeIdx = $preflight.IndexOf("Invoke-GitChecked @('submodule', 'update', '--init', 'mcps/internal')")
            $gitlinkIdx     = $preflight.IndexOf('does not match parent gitlink')
            $envIdx         = $preflight.IndexOf("if (`$liveMcpEnvState -ne 'present') {")
            $helperIdx      = $preflight.IndexOf("`$helper = Join-Path `$RepoRoot 'scripts/claude/ensure-build-fresh.ps1'")
            $readyIdx       = $preflight.IndexOf('[executor-preflight][READY]')
            $materializeIdx | Should -BeGreaterThan 0
            $gitlinkIdx     | Should -BeGreaterThan $materializeIdx
            $envIdx         | Should -BeGreaterThan $gitlinkIdx
            $helperIdx      | Should -BeGreaterThan $envIdx
            $readyIdx       | Should -BeGreaterThan $helperIdx
        }

        It 'is unconditional: the state is measured, then the verdict follows on the next line' {
            # Not one of the "absent script = older checkout: skip silently" probes below it:
            # a seat that loses the file must not be able to skip the only check that sees it.
            # Single-quoted on purpose: in a pattern a bare "$" is an anchor.
            $measureLine = '$liveMcpEnvState = Get-LiveMcpEnvState -Path '
            $verdictLine = "if (`$liveMcpEnvState -ne 'present') {"
            $adjacent    = '(?m)^[ \t]*' + [regex]::Escape($measureLine) + '[^\r\n]*\r?\n[ \t]*' + [regex]::Escape($verdictLine)
            [regex]::IsMatch($preflight, $adjacent) | Should -BeTrue
            ([regex]::Matches($preflight, [regex]::Escape("if (`$liveMcpEnvState -ne 'present') {"))) | Should -HaveCount 1
            ([regex]::Matches($preflight, [regex]::Escape('function Get-LiveMcpEnvState {'))) | Should -HaveCount 1
        }

        It 'measures the file, never reads it: the file holds secrets' {
            $script:stateFnText | Should -Match 'Test-Path -LiteralPath \$Path -PathType Leaf'
            $script:stateFnText | Should -Match '\.Length -eq 0'
            foreach ($text in @($script:stateFnText, $script:exitText)) {
                $text | Should -Not -Match 'Get-Content|ReadAllText|ReadAllLines|StreamReader'
            }
        }

        It 'restores nothing by itself: the verdict names the helper, the pre-flight does not call it' {
            $preflight | Should -Match 'Remedy: run scripts/mcp/restore-mcp-env\.ps1'
            ([regex]::Matches($preflight, 'restore-mcp-env')) | Should -HaveCount 1
        }

        It 'reads the path the wrapper is served from: the spawn guard and the restore helper name the same one' {
            $relativePath = 'mcps/internal/servers/roo-state-manager/.env'
            $spawn  = [System.IO.File]::ReadAllText((Join-Path $repoRoot 'scripts/dashboard-scheduler/spawn-claude.ps1'))
            $restore = [System.IO.File]::ReadAllText((Join-Path $repoRoot 'scripts/mcp/restore-mcp-env.ps1'))
            $preflight.Contains("Join-Path `$RepoRoot '$relativePath')") | Should -BeTrue
            $spawn.Contains("'$relativePath'") | Should -BeTrue
            $restore.Contains("'$relativePath'") | Should -BeTrue
        }
    }

    Context 'Last mile: the executor entry point names the verdict and its remedy, and the command hands over to it' {

        BeforeAll {
            $skillPath   = Join-Path $repoRoot '.claude/skills/executor/SKILL.md'
            $commandPath = Join-Path $repoRoot '.claude/commands/executor.md'
            $script:skill   = [System.IO.File]::ReadAllText($skillPath)
            $script:command = [System.IO.File]::ReadAllText($commandPath)
        }

        It 'the skill names [ENV-MISSING] and restore-mcp-env.ps1' {
            $script:skill | Should -Match '\[ENV-MISSING\]'
            $script:skill | Should -Match 'restore-mcp-env\.ps1'
        }

        It 'the command hands over to the skill, and keeps no second copy of the verdict' {
            # #5627 : the command was required to name the verdict and the
            # remedy too. It is a pointer now : it must point at the skill that
            # names them, and it must not carry a copy of them anymore.
            $script:command | Should -Match 'skills[\\/]executor[\\/]SKILL\.md'
            $script:command | Should -Not -Match '\[ENV-MISSING\]'
        }
    }
}
