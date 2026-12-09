<#
.SYNOPSIS
    Guards the two .env size readers against a HIDDEN file (roo-extensions #5254).

.DESCRIPTION
    Get-Item -LiteralPath refuses a hidden file ("Could not find item") while Test-Path
    still sees it. Measured under 5.1.26100 and 7.7.0 on Windows with the Hidden attribute
    set on purpose, and on the ubuntu runner where a dot-file is hidden by its name
    (four #5250 tests fell there with exactly that exception).

    Two production readers stat that file without -Force:
      - scripts/dashboard-scheduler/spawn-claude.ps1: the pre-flight guard (#2772 layer 1a)
        fell into its catch and logged "guard threw" on every spawn; the auto-restore was
        never attempted, even for a truly empty hidden file.
      - scripts/mcp/restore-mcp-env.ps1: the no-op predicate and the backup predicate threw
        before any write, so the remedy named by the [ENV-MISSING] verdict died on the very
        file it had to repair.

    This file runs the REAL predicate lines, extracted from both scripts, against fixtures:
    a hidden file must be measured like any other. A hidden file that is empty is empty;
    a hidden file that is non-empty is present.

.NOTES
    Requires Pester 5+. Pure ASCII on purpose (Windows PowerShell 5.1 reads a BOM-less
    script as ANSI).

    Run: powershell -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/env-size-readers-force.Tests.ps1
#>

Describe 'The .env size readers see a hidden file (#5254)' {

    BeforeAll {
        # Forward slashes on purpose: these paths reach raw .NET APIs, which do not treat
        # "\" as a separator on the ubuntu runner. Windows accepts "/" as well.
        $repoRoot = Join-Path $PSScriptRoot '../../..'
        $spawnPath   = Join-Path $repoRoot 'scripts/dashboard-scheduler/spawn-claude.ps1'
        $restorePath = Join-Path $repoRoot 'scripts/mcp/restore-mcp-env.ps1'
        $script:spawnText   = [System.IO.File]::ReadAllText($spawnPath)
        $script:restoreText = [System.IO.File]::ReadAllText($restorePath)

        function Get-SingleLine([string]$Text, [string]$Pattern) {
            $lines = @($Text -split "`r?`n" | Where-Object { $_ -match $Pattern })
            if ($lines.Count -ne 1) { throw "expected exactly one line matching '$Pattern', found $($lines.Count)" }
            return $lines[0].Trim()
        }

        # The real lines, as production runs them.
        $script:spawnLenLine      = Get-SingleLine $script:spawnText   '^\s*\$mcpEnvLen = \(Get-Item -LiteralPath \$mcpEnvPath'
        $script:spawnLogLine      = Get-SingleLine $script:spawnText   '^\s*Write-Log "INFO" "MCP \.env present at \$mcpEnvPath'
        $script:restoreNoopLine   = Get-SingleLine $script:restoreText '^\s*if \(\(Test-Path -LiteralPath \$envPath\)'
        $script:restoreBackupLine = Get-SingleLine $script:restoreText '^\s*if \(\(Test-Path -LiteralPath \$primaryBackup\)'

        # The condition inside the real "if (...) {", evaluated on its own.
        function Get-IfCondition([string]$Line) {
            $m = [regex]::Match($Line, '^if \((.*)\) \{$')
            if (-not $m.Success) { throw "not a single-line if-condition: $Line" }
            return $m.Groups[1].Value
        }
        $script:restoreNoopCond   = Get-IfCondition $script:restoreNoopLine
        $script:restoreBackupCond = Get-IfCondition $script:restoreBackupLine

        # $Content is untyped on purpose: an unpassed [string] is '' (PS 5.1), which would
        # turn the "no file" fixture into an empty file.
        function New-EnvFixture {
            param([string]$Name, [object]$Content)
            $root = Join-Path $TestDrive $Name
            New-Item -ItemType Directory -Force -Path $root | Out-Null
            $path = Join-Path $root '.env'
            if ($null -ne $Content) {
                [System.IO.File]::WriteAllText($path, $Content, (New-Object System.Text.UTF8Encoding($false)))
            }
            return [pscustomobject]@{ Root = $root; Path = $path }
        }

        # A dot-file is hidden by name on Linux. On Windows the attribute has to be set.
        function Hide-EnvFile([string]$Path) {
            if ([System.Environment]::OSVersion.Platform -eq 'Win32NT') {
                [System.IO.File]::SetAttributes($Path, ([System.IO.File]::GetAttributes($Path) -bor [System.IO.FileAttributes]::Hidden))
            }
        }

        # The real spawn measurement, dot-sourced so the assignment lands in this scope.
        function Measure-Spawn([string]$Path) {
            $mcpEnvPath = $Path
            $mcpEnvPresent = $false
            $mcpEnvLen = $null
            if (Test-Path -LiteralPath $mcpEnvPath) {
                . ([scriptblock]::Create($script:spawnLenLine))
                if ($mcpEnvLen -gt 0) { $mcpEnvPresent = $true }
            }
            return [pscustomobject]@{ Present = $mcpEnvPresent; Length = $mcpEnvLen }
        }

        function Test-RestoreNoOp([string]$Path, [switch]$Force) {
            $envPath = $Path
            return [bool](& ([scriptblock]::Create($script:restoreNoopCond)))
        }

        function Test-RestoreBackup([string]$Path) {
            $primaryBackup = $Path
            return [bool](& ([scriptblock]::Create($script:restoreBackupCond)))
        }
    }

    Context 'Behaviour: the real spawn measurement line is executed' {

        It 'An absent file is not present' {
            $m = Measure-Spawn (New-EnvFixture -Name 'spawn-absent').Path
            $m.Present | Should -BeFalse
            $m.Length | Should -BeNullOrEmpty
        }

        It 'An empty file is not present, and measures 0 bytes' {
            $m = Measure-Spawn (New-EnvFixture -Name 'spawn-empty' -Content '').Path
            $m.Present | Should -BeFalse
            $m.Length | Should -Be 0
        }

        It 'A non-empty file is present (control)' {
            $m = Measure-Spawn (New-EnvFixture -Name 'spawn-present' -Content "A=1`n").Path
            $m.Present | Should -BeTrue
            $m.Length | Should -BeGreaterThan 0
        }

        It 'A HIDDEN non-empty file is present, with its real size (the regression)' {
            $fx = New-EnvFixture -Name 'spawn-hidden-present' -Content "A=1`n"
            Hide-EnvFile $fx.Path
            $m = Measure-Spawn $fx.Path
            $m.Present | Should -BeTrue
            $m.Length | Should -Be 4
        }

        It 'A HIDDEN empty file is empty, not "guard threw" (the regression)' {
            $fx = New-EnvFixture -Name 'spawn-hidden-empty' -Content ''
            Hide-EnvFile $fx.Path
            $m = Measure-Spawn $fx.Path
            $m.Present | Should -BeFalse
            $m.Length | Should -Be 0
        }
    }

    Context 'Behaviour: the real restore predicates are executed' {

        It 'No-op on a hidden non-empty file without -Force' {
            $fx = New-EnvFixture -Name 'noop-hidden-present' -Content "A=1`n"
            Hide-EnvFile $fx.Path
            Test-RestoreNoOp $fx.Path | Should -BeTrue
        }

        It 'No no-op on a hidden EMPTY file: the restore is attempted' {
            $fx = New-EnvFixture -Name 'noop-hidden-empty' -Content ''
            Hide-EnvFile $fx.Path
            Test-RestoreNoOp $fx.Path | Should -BeFalse
        }

        It 'No no-op when -Force is passed, whatever the size' {
            $fx = New-EnvFixture -Name 'noop-force' -Content "A=1`n"
            Test-RestoreNoOp $fx.Path -Force | Should -BeFalse
        }

        It 'A hidden non-empty backup is a usable source' {
            $fx = New-EnvFixture -Name 'backup-hidden-present' -Content "A=1`n"
            Hide-EnvFile $fx.Path
            Test-RestoreBackup $fx.Path | Should -BeTrue
        }

        It 'A hidden empty backup is not a usable source' {
            $fx = New-EnvFixture -Name 'backup-hidden-empty' -Content ''
            Hide-EnvFile $fx.Path
            Test-RestoreBackup $fx.Path | Should -BeFalse
        }

        It 'An absent backup is not a usable source' {
            Test-RestoreBackup ((New-EnvFixture -Name 'backup-absent').Path) | Should -BeFalse
        }
    }

    Context 'Text contracts on both scripts' {

        It 'Every stat of these paths carries -Force' {
            $statLines = @(
                ($script:spawnText   -split "`r?`n" | Where-Object { $_ -match 'Get-Item' -and $_ -match '\$mcpEnvPath' })
                ($script:restoreText -split "`r?`n" | Where-Object { $_ -match 'Get-Item' -and $_ -match '\$(envPath|primaryBackup)' })
            )
            # 1 in the spawn (the measured length), 2 in the restore (no-op and backup).
            $statLines.Count | Should -Be 3
            foreach ($line in $statLines) {
                $line | Should -Match '-Force'
            }
        }

        It 'The spawn logs the size it measured, without a second stat' {
            $script:spawnLogLine | Should -Match '\$\(\$mcpEnvLen\) bytes'
            $script:spawnLogLine | Should -Not -Match 'Get-Item'
            $script:spawnLogLine | Should -Match 'present at \$mcpEnvPath'
        }

        It 'Measures the size, never reads the content: the file holds secrets' {
            foreach ($line in @($script:spawnLenLine, $script:spawnLogLine, $script:restoreNoopLine, $script:restoreBackupLine)) {
                $line | Should -Not -Match 'Get-Content|ReadAllText|ReadAllLines|StreamReader'
            }
        }

        It 'Both scripts still parse under this engine, with no PS7-only syntax' {
            foreach ($text in @($script:spawnText, $script:restoreText)) {
                $tokens = $null; $errors = $null
                [void][System.Management.Automation.Language.Parser]::ParseInput($text, [ref]$tokens, [ref]$errors)
                ($errors | ForEach-Object { $_.Message }) -join ' | ' | Should -BeNullOrEmpty
                @($tokens | Where-Object { $_.Kind -in @('QuestionQuestion', 'QuestionColon') }).Count | Should -Be 0
            }
        }

        It 'restore-mcp-env.ps1 stays pure ASCII: it has no BOM, so PS 5.1 would read non-ASCII as ANSI' {
            $bytes = [System.IO.File]::ReadAllBytes($restorePath)
            @($bytes | Where-Object { $_ -gt 0x7F }).Count | Should -Be 0
        }
    }
}
