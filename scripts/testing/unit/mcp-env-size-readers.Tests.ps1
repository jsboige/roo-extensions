<#
.SYNOPSIS
    Guards the three size readers of the live RSM config file against a HIDDEN file (#5254,
    rx#5263).

.DESCRIPTION
    spawn-claude.ps1 (presence test and its "present (N bytes)" log line), restore-mcp-env.ps1
    (no-op predicate and primary-backup predicate) and backup-mcp-env.ps1 (the "source is
    empty" guard before the copy) measure the size of
    mcps/internal/servers/roo-state-manager/.env -- they never read it, it holds secrets.

    `Get-Item -LiteralPath` WITHOUT -Force refuses a hidden file ("Could not find item")
    while Test-Path still sees it. Hidden means the attribute on Windows and the dot in the
    name on Linux -- so on the ubuntu CI runner the live .env is hidden by construction
    (run 48235666068: four #5250 tests fell with exactly that exception).

    Measured defect (po-2027, 09/12): with $ErrorActionPreference = 'Stop', spawn-claude.ps1
    threw into its catch on every spawn of a seat whose .env is hidden -- so the #2772
    auto-restore was never tried, not even for a hidden file that is genuinely empty -- and
    restore-mcp-env.ps1 died at its line 50 before any write, for a hidden file empty or not:
    the remedy named by the [ENV-MISSING] verdict (#5218) could not run.

    This file executes the REAL text of both guards, extracted from the scripts, against
    fixtures (the pattern of the #4918 / #5218 suites). Nothing here spawns a process, and
    nothing here touches the real .env.

    Two roots are injected, and only these:
      - Resolve-RepoRoot is dropped from the extracted body and $repoRoot is bound to the
        fixture root;
      - the backup directory's $env:USERPROFILE is replaced by a fixture home -- the real
        backup holds the live secrets and must never be copied.
    Every `exit N` of the extracted body becomes `throw "EXIT:N"`, so the suite reads the
    verdict the script would have exited with instead of exiting the test run.

.NOTES
    Requires Pester 5+. Pure ASCII on purpose (Windows PowerShell 5.1 reads a BOM-less
    script as ANSI).

    Run: powershell -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/mcp-env-size-readers.Tests.ps1
#>

Describe 'RSM .env size readers and a hidden config file (#5254, rx#5263)' {

    BeforeAll {
        # Forward slashes on purpose: these paths reach raw .NET APIs, which do not treat
        # "\" as a separator on the ubuntu runner. Windows accepts "/" as well.
        $repoRoot    = Join-Path $PSScriptRoot '../../..'
        $spawnPath   = Join-Path $repoRoot 'scripts/dashboard-scheduler/spawn-claude.ps1'
        $restorePath = Join-Path $repoRoot 'scripts/mcp/restore-mcp-env.ps1'
        $backupPath  = Join-Path $repoRoot 'scripts/mcp/backup-mcp-env.ps1'
        $script:spawnText   = [System.IO.File]::ReadAllText($spawnPath)
        $script:restoreText = [System.IO.File]::ReadAllText($restorePath)

        # Same extraction as the #4918 / #5218 suites: the block that opens on the first
        # line matching the pattern, to the brace that closes it.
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

        # --- spawn-claude.ps1: the presence test, verbatim ---
        $script:spawnBlock = Get-BlockText $script:spawnText '^\s*if \(Test-Path -LiteralPath \$mcpEnvPath\) \{$'

        # --- restore-mcp-env.ps1: everything from the error preference down ---
        # The error preference is part of the body on purpose: it is what turned the refused
        # Get-Item into a terminating error, and the fixture must reproduce that regime.
        $start = $script:restoreText.IndexOf('$ErrorActionPreference = ''Stop''')
        if ($start -lt 0) { throw "restore-mcp-env.ps1 no longer sets `$ErrorActionPreference = 'Stop'" }
        $body = $script:restoreText.Substring($start)

        # The real resolver would run `git -C` against this very checkout and resolve the REAL
        # .env: drop it and bind the root to the fixture instead.
        $resolver = Get-BlockText $body '^function Resolve-RepoRoot \{'
        $body = $body.Replace($resolver, '')
        $body = $body.Replace('$repoRoot   = Resolve-RepoRoot', '$repoRoot = $script:fxRoot')
        if ($body -match 'Resolve-RepoRoot') { throw 'Resolve-RepoRoot still reachable in the extracted body: the test would read the real .env' }

        # The real backup directory holds the live secrets: point it at the fixture home.
        $body = $body.Replace("Join-Path `$env:USERPROFILE '.roo-state-manager'", "Join-Path `$script:fxHome '.roo-state-manager'")
        if ($body -match '\$env:USERPROFILE') { throw 'the backup directory still resolves through the real profile: the test would read the real backup' }

        # `exit N` would end the test run: read the verdict instead.
        $body = [regex]::Replace($body, '(?m)^([ \t]*)exit (\d+)[ \t]*$', '$1throw "EXIT:$2"')
        if ([regex]::IsMatch($body, '(?m)^[ \t]*exit \d+')) { throw 'an `exit N` escaped the shim in the extracted body' }
        $script:restoreBody = $body

        # --- backup-mcp-env.ps1: the "source is empty" guard, verbatim (rx#5263) ---
        # Same root cause, third script -- different failure shape: the script sets
        # $ErrorActionPreference = 'Stop' before this guard, so a refused Get-Item is a
        # terminating error the guard never catches: the script died AT the size read,
        # before any branch and before any copy (not a wrong "source is empty" verdict).
        $script:backupText  = [System.IO.File]::ReadAllText($backupPath)
        $script:backupBlock = Get-BlockText $script:backupText '^\s*if \(\(Get-Item -LiteralPath \$envPath(?: -Force)?\)\.Length -eq 0\) \{$'
        $script:backupBlock = [regex]::Replace($script:backupBlock, '(?m)^([ \t]*)exit (\d+)[ \t]*$', '$1throw "EXIT:$2"')
        if ([regex]::IsMatch($script:backupBlock, '(?m)^[ \t]*exit \d+')) { throw 'an `exit N` escaped the shim in the backup guard' }

        # A dot-file is hidden by name on Linux (the ubuntu runner measured Get-Item refusing
        # it). On Windows the attribute has to be set on purpose.
        function Hide-File([string]$Path) {
            if ([System.Environment]::OSVersion.Platform -eq 'Win32NT') {
                [System.IO.File]::SetAttributes($Path, ([System.IO.File]::GetAttributes($Path) -bor [System.IO.FileAttributes]::Hidden))
            }
        }

        # Fixture: a minimal checkout shape (the directory the readers look at) and a minimal
        # home (the backup directory restore-mcp-env.ps1 falls back to).
        # $Content / $BackupContent are untyped on purpose: an unpassed [string] is '' (PS 5.1),
        # which would turn a "no file" fixture into an empty file.
        function New-EnvFixture {
            param(
                [string]$Name,
                [object]$Content,
                [object]$BackupContent,
                [switch]$HideTarget,
                [switch]$HideBackup
            )
            $root = Join-Path $TestDrive $Name
            $dir  = Join-Path $root 'mcps/internal/servers/roo-state-manager'
            New-Item -ItemType Directory -Force -Path $dir | Out-Null
            $envPath = Join-Path $dir '.env'
            if ($null -ne $Content) {
                [System.IO.File]::WriteAllText($envPath, $Content, (New-Object System.Text.UTF8Encoding($false)))
            }
            $fakeHome   = Join-Path $root 'home'
            $backupDir  = Join-Path $fakeHome '.roo-state-manager'
            New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
            $backupPath = Join-Path $backupDir '.env'
            if ($null -ne $BackupContent) {
                [System.IO.File]::WriteAllText($backupPath, $BackupContent, (New-Object System.Text.UTF8Encoding($false)))
                if ($HideBackup) { Hide-File $backupPath }
            }
            if ($HideTarget) { Hide-File $envPath }
            return [pscustomobject]@{ Root = $root; EnvPath = $envPath; Home = $fakeHome; BackupPath = $backupPath }
        }

        # The real presence test, run in this scope so its assignment to $mcpEnvPresent lands.
        # spawn-claude.ps1 sets $ErrorActionPreference = 'Stop' near its top: the guard runs in
        # that regime, where a refused Get-Item is terminating rather than a printed error.
        function Get-Presence([pscustomobject]$Fixture) {
            $mcpEnvPath = $Fixture.EnvPath
            $mcpEnvPresent = $false
            $ErrorActionPreference = 'Stop'
            . ([scriptblock]::Create($script:spawnBlock))
            return $mcpEnvPresent
        }

        # The real restore body, run against the fixture with the two injected roots.
        function Invoke-RestoreBody([pscustomobject]$Fixture) {
            $script:fxRoot = $Fixture.Root
            $script:fxHome = $Fixture.Home
            try {
                $null = & ([scriptblock]::Create($script:restoreBody)) 6>$null
                return 0
            } catch {
                if ($_.Exception.Message -match '^EXIT:(\d+)$') { return [int]$Matches[1] }
                return -1
            }
        }

        # The real "source is empty" guard of backup-mcp-env.ps1, run at the script's own
        # error regime (Stop: backup-mcp-env.ps1 sets $ErrorActionPreference = 'Stop' above
        # this guard, so a refused Get-Item is a terminating error, not a printed one -- the
        # pre-fix failure was the script dying at the read, never reaching a branch. If the
        # script ever drops its Stop, this harness must follow it).
        function Invoke-BackupEmptyGuard([string]$Path) {
            $envPath = $Path
            $ErrorActionPreference = 'Stop'
            try {
                $null = & ([scriptblock]::Create($script:backupBlock)) 6>$null
                return 0
            } catch {
                if ($_.Exception.Message -match '^EXIT:(\d+)$') { return [int]$Matches[1] }
                return -1
            }
        }
    }

    Context 'Behaviour: spawn-claude.ps1 presence test' {

        It 'A non-empty file is present (control: a healthy seat is not sent to the restore)' {
            Get-Presence (New-EnvFixture -Name 'spawn-present' -Content "A=1`n") | Should -BeTrue
        }

        It 'An empty file is not present (the restore is attempted)' {
            Get-Presence (New-EnvFixture -Name 'spawn-empty' -Content '') | Should -BeFalse
        }

        It 'A HIDDEN non-empty file is present (#5254: it used to throw into the catch)' {
            $fx = New-EnvFixture -Name 'spawn-hidden-present' -Content "A=1`n"
            Hide-File $fx.EnvPath
            Get-Presence $fx | Should -BeTrue
        }

        It 'A HIDDEN empty file is not present, and measuring it does not throw' {
            $fx = New-EnvFixture -Name 'spawn-hidden-empty' -Content ''
            Hide-File $fx.EnvPath
            Get-Presence $fx | Should -BeFalse
        }
    }

    Context 'Behaviour: restore-mcp-env.ps1 no-op and restore' {

        It 'A hidden non-empty .env is a no-op, exit 0, file untouched (the 09/12 symptom)' {
            $fx = New-EnvFixture -Name 'restore-hidden-noop' -Content 'A=1' -BackupContent 'B=2'
            Hide-File $fx.EnvPath
            Invoke-RestoreBody $fx | Should -Be 0
            [System.IO.File]::ReadAllText($fx.EnvPath) | Should -Be 'A=1'
        }

        It 'A hidden EMPTY .env is restored from the local backup, exit 0' {
            $fx = New-EnvFixture -Name 'restore-hidden-empty' -Content '' -BackupContent 'B=2'
            Hide-File $fx.EnvPath
            Invoke-RestoreBody $fx | Should -Be 0
            [System.IO.File]::ReadAllText($fx.EnvPath) | Should -Be 'B=2'
        }

        It 'A HIDDEN primary backup is still read and copied' {
            $fx = New-EnvFixture -Name 'restore-hidden-backup' -Content '' -BackupContent 'B=3' -HideBackup
            Hide-File $fx.EnvPath
            Invoke-RestoreBody $fx | Should -Be 0
            [System.IO.File]::ReadAllText($fx.EnvPath) | Should -Be 'B=3'
        }

        It 'No local backup at all still fails loudly (exit 1), the #2772 disaster path' {
            $fx = New-EnvFixture -Name 'restore-no-backup' -Content ''
            Hide-File $fx.EnvPath
            Invoke-RestoreBody $fx | Should -Be 1
        }
    }

    Context 'Behaviour: backup-mcp-env.ps1 empty-source guard' {

        It 'A HIDDEN non-empty .env is NOT read as empty (#5263: the backup used to abort)' {
            $fx = New-EnvFixture -Name 'backup-hidden-present' -Content "A=1`n"
            Hide-File $fx.EnvPath
            Invoke-BackupEmptyGuard $fx.EnvPath | Should -Be 0
        }

        It 'A visible non-empty .env passes the guard (control)' {
            $fx = New-EnvFixture -Name 'backup-visible-present' -Content "A=1`n"
            Invoke-BackupEmptyGuard $fx.EnvPath | Should -Be 0
        }

        It 'A genuinely empty .env still aborts with exit 2 (the guard is not disarmed)' {
            $fx = New-EnvFixture -Name 'backup-empty' -Content ''
            Invoke-BackupEmptyGuard $fx.EnvPath | Should -Be 2
        }

        It 'A HIDDEN empty .env still aborts with exit 2' {
            $fx = New-EnvFixture -Name 'backup-hidden-empty' -Content ''
            Hide-File $fx.EnvPath
            Invoke-BackupEmptyGuard $fx.EnvPath | Should -Be 2
        }
    }

    Context 'Text contracts: every size read of the live .env carries -Force' {

        It 'spawn-claude.ps1 has exactly two, both with -Force' {
            $lines = @($script:spawnText -split "`r?`n" | Where-Object { $_ -match 'Get-Item -LiteralPath \$mcpEnvPath' })
            $lines.Count | Should -Be 2
            foreach ($line in $lines) { $line | Should -Match 'Get-Item -LiteralPath \$mcpEnvPath -Force' }
        }

        It 'restore-mcp-env.ps1 reads the live file and the primary backup, both with -Force' {
            $lines = @($script:restoreText -split "`r?`n" | Where-Object { $_ -match 'Get-Item -LiteralPath \$(envPath|primaryBackup)' })
            $lines.Count | Should -Be 2
            foreach ($line in $lines) { $line | Should -Match 'Get-Item -LiteralPath \$\w+ -Force' }
        }

        It 'backup-mcp-env.ps1 reads the live .env once, with -Force (rx#5263)' {
            $lines = @($script:backupText -split "`r?`n" | Where-Object { $_ -match 'Get-Item -LiteralPath \$envPath' })
            $lines.Count | Should -Be 1
            $lines[0] | Should -Match 'Get-Item -LiteralPath \$envPath -Force'
        }

        It 'all three scripts parse under this engine' {
            foreach ($text in @($script:spawnText, $script:restoreText, $script:backupText)) {
                $tokens = $null; $errors = $null
                [void][System.Management.Automation.Language.Parser]::ParseInput($text, [ref]$tokens, [ref]$errors)
                ($errors | ForEach-Object { $_.Message }) -join ' | ' | Should -BeNullOrEmpty
            }
        }

        It 'spawn-claude.ps1 runs that guard under $ErrorActionPreference = Stop' {
            # That is what turned the refused Get-Item into a terminating error on every spawn.
            $prefIdx = $script:spawnText.IndexOf('$ErrorActionPreference = "Stop"')
            $guardIdx = $script:spawnText.IndexOf('if (Test-Path -LiteralPath $mcpEnvPath) {')
            $prefIdx | Should -BeGreaterThan 0
            $guardIdx | Should -BeGreaterThan $prefIdx
        }
    }
}
