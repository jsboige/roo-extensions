<#
.SYNOPSIS
    Guards the two `.env.bak.*` enumerations against snapshots that are HIDDEN (#5271).

.DESCRIPTION
    backup-mcp-env.ps1 and restore-mcp-env.ps1 both enumerate the snapshot directory with
    `Get-ChildItem -LiteralPath $backupDir -Filter '.env.bak.*' -File`. Copy-Item propagates
    the source's attributes, so on a seat whose live .env is hidden -- the state measured in
    #5254 -- every snapshot these scripts write is hidden too. `Get-ChildItem` without -Force
    does not return a hidden file, so:

      - backup-mcp-env.ps1 saw none of the snapshots it had just written, its rotation purge
        never removed anything, and the directory grew without bound;
      - restore-mcp-env.ps1's "most recent snapshot" fallback found nothing, so the local
        remedy named by the [ENV-MISSING] verdict (#5218) was blind on exactly the seats that
        needed it.

    The fix is one switch per enumeration. This suite executes the REAL text of both blocks,
    extracted from the scripts, against fixtures -- the pattern of the #5254 / rx#5260 suite
    (mcp-env-size-readers.Tests.ps1). Nothing here spawns a process and nothing here reads
    the real backup.

    - the backup block is the purge that follows the snapshot copy ($snaps = ...);
    - the restore block is the "2. Snapshot rotatif le plus recent" fallback;
    - both run with $backupDir bound to a fixture directory.

.NOTES
    Requires Pester 5+. Pure ASCII on purpose (Windows PowerShell 5.1 reads a BOM-less
    script as ANSI).

    Run: powershell -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/mcp-env-hidden-snapshots.Tests.ps1
#>

Describe 'RSM .env snapshots inherited the Hidden attribute (#5271)' {

    BeforeAll {
        # Forward slashes on purpose: these paths reach raw .NET APIs, which do not treat
        # "\" as a separator on the ubuntu runner. Windows accepts "/" as well.
        $repoRoot    = Join-Path $PSScriptRoot '../../..'
        $backupPath  = Join-Path $repoRoot 'scripts/mcp/backup-mcp-env.ps1'
        $restorePath = Join-Path $repoRoot 'scripts/mcp/restore-mcp-env.ps1'
        $script:backupText  = [System.IO.File]::ReadAllText($backupPath)
        $script:restoreText = [System.IO.File]::ReadAllText($restorePath)

        # Same extraction as the #5254 / rx#5260 suite: the block that opens on the
        # first line matching the pattern, to the brace that closes it.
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

        # --- backup-mcp-env.ps1: the rotation purge, verbatim ---
        # The block opens on the $snaps assignment (no brace of its own) and ends with the
        # closing brace of the `if ($snaps.Count -gt ...)` that follows it.
        $backupLines = $script:backupText -split "`r?`n"
        $snapsIdx = -1
        for ($i = 0; $i -lt $backupLines.Count; $i++) { if ($backupLines[$i] -match '^\$snaps = Get-ChildItem') { $snapsIdx = $i; break } }
        if ($snapsIdx -lt 0) { throw 'backup-mcp-env.ps1 no longer assigns $snaps from Get-ChildItem' }
        $purgeIdx = -1
        for ($i = $snapsIdx; $i -lt $backupLines.Count; $i++) { if ($backupLines[$i] -match '^if \(\$snaps\.Count -gt \$KeepSnapshots\) \{') { $purgeIdx = $i; break } }
        if ($purgeIdx -lt 0) { throw 'backup-mcp-env.ps1 no longer purges on $snaps.Count' }
        $tail      = ($backupLines[$purgeIdx..($backupLines.Count - 1)] -join "`n")
        $tailBlock = Get-BlockText $tail '^if \(\$snaps\.Count -gt \$KeepSnapshots\) \{'
        $tailLines = $tailBlock -split "`n"
        $endOffset = $purgeIdx + $tailLines.Count - 1
        $script:backupPurgeBlock = ($backupLines[$snapsIdx..$endOffset] -join "`n")
        if ($script:backupPurgeBlock -match '(?m)^[ \t]*exit \d+') { throw 'an `exit N` sits inside the extracted backup purge block' }

        # --- restore-mcp-env.ps1: the "most recent snapshot" fallback, verbatim ---
        $script:restoreSnapBlock = Get-BlockText $script:restoreText '^\s*if \(Test-Path -LiteralPath \$backupDir\) \{$'
        if ($script:restoreSnapBlock -match '(?m)^[ \t]*exit \d+') { throw 'an `exit N` sits inside the extracted restore snapshot block' }

        # A dot-file is hidden by name on Linux (the ubuntu runner). On Windows the attribute
        # has to be set on purpose -- here it is not cosmetic: it is the defect's mechanism.
        function Hide-File([string]$Path) {
            if ([System.Environment]::OSVersion.Platform -eq 'Win32NT') {
                [System.IO.File]::SetAttributes($Path, ([System.IO.File]::GetAttributes($Path) -bor [System.IO.FileAttributes]::Hidden))
            }
        }

        # Fixture backup directory: $Count snapshots, the oldest $HiddenCount of them hidden,
        # each with an explicit LastWriteTime so the ordering is the fixture's, not the clock's.
        function New-SnapshotFixture {
            param(
                [string]$Name,
                [int]$Count,
                [int]$HiddenCount,
                [switch]$AllHidden
            )
            $dir = Join-Path $TestDrive $Name
            New-Item -ItemType Directory -Force -Path $dir | Out-Null
            $base = [datetime]::new(2026, 12, 1, 0, 0, 0, [System.DateTimeKind]::Utc)
            for ($i = 0; $i -lt $Count; $i++) {
                $stamp = $base.AddMinutes($i).ToString('yyyyMMdd-HHmmss')
                $path  = Join-Path $dir ".env.bak.$stamp"
                [System.IO.File]::WriteAllText($path, "K$i=1`n", (New-Object System.Text.UTF8Encoding($false)))
                [System.IO.File]::SetLastWriteTimeUtc($path, $base.AddMinutes($i))
                if ($AllHidden -or $i -lt $HiddenCount) { Hide-File $path }
            }
            return $dir
        }

        function Get-VisibleSnapshotCount([string]$Dir) {
            return @(Get-ChildItem -LiteralPath $Dir -Filter '.env.bak.*' -File -Force).Count
        }

        # Run the real purge block with the fixture directory and a chosen retention.
        # Dot-sourced on purpose: `& $sb` would run the block in a CHILD scope, where its
        # assignment to $snaps is invisible -- the first draft of this suite lost $source
        # that way and read as a broken fix (#5271 lesson).
        function Invoke-BackupPurge([string]$Dir, [int]$Keep) {
            $backupDir = $Dir
            $KeepSnapshots = $Keep
            . ([scriptblock]::Create($script:backupPurgeBlock))
        }

        # Run the real restore fallback block with the fixture directory; it assigns $source.
        # $ErrorActionPreference stays at the script's own regime: restore-mcp-env.ps1 sets
        # 'Stop' above this block, so a refused call would be terminating rather than printed.
        function Invoke-RestoreFallback([string]$Dir) {
            $backupDir = $Dir
            $source = $null
            $ErrorActionPreference = 'Stop'
            . ([scriptblock]::Create($script:restoreSnapBlock))
            return $source
        }
    }

    Context 'Behaviour: backup-mcp-env.ps1 rotation purge' {

        It 'Purges down to the retention when every snapshot is HIDDEN (the unbounded-growth case)' {
            $dir = New-SnapshotFixture -Name 'purge-all-hidden' -Count 12 -HiddenCount 0 -AllHidden
            Invoke-BackupPurge -Dir $dir -Keep 10
            Get-VisibleSnapshotCount $dir | Should -Be 10
        }

        It 'Purges down to the retention when the newest snapshots are hidden and the oldest visible' {
            $dir = New-SnapshotFixture -Name 'purge-mixed' -Count 12 -HiddenCount 10
            Invoke-BackupPurge -Dir $dir -Keep 10
            Get-VisibleSnapshotCount $dir | Should -Be 10
        }

        It 'Keeps the ten NEWEST (the purge order is LastWriteTime, not name)' {
            $dir = New-SnapshotFixture -Name 'purge-order' -Count 12 -HiddenCount 12
            Invoke-BackupPurge -Dir $dir -Keep 10
            $left = @(Get-ChildItem -LiteralPath $dir -Filter '.env.bak.*' -File -Force | Sort-Object LastWriteTime -Descending)
            $left.Count | Should -Be 10
            $left[0].LastWriteTimeUtc.Minute | Should -Be 11
            $left[-1].LastWriteTimeUtc.Minute | Should -Be 2
        }

        It 'Does nothing when the count is already within the retention (control)' {
            $dir = New-SnapshotFixture -Name 'purge-within' -Count 3 -HiddenCount 3
            Invoke-BackupPurge -Dir $dir -Keep 10
            Get-VisibleSnapshotCount $dir | Should -Be 3
        }
    }

    Context 'Behaviour: restore-mcp-env.ps1 most-recent-snapshot fallback' {

        It 'Finds the newest snapshot when every snapshot is HIDDEN (#5271: the fallback was blind)' {
            $dir = New-SnapshotFixture -Name 'restore-all-hidden' -Count 3 -HiddenCount 0 -AllHidden
            $source = Invoke-RestoreFallback $dir
            $source | Should -Not -BeNullOrEmpty
            [System.IO.Path]::GetFileName($source) | Should -Be '.env.bak.20261201-000200'
        }

        It 'Prefers the newest over an older visible snapshot' {
            $dir = New-SnapshotFixture -Name 'restore-mixed' -Count 3 -HiddenCount 0
            # newest hidden on purpose: a plain enumeration would return the older visible one
            Hide-File (Join-Path $dir '.env.bak.20261201-000200')
            $source = Invoke-RestoreFallback $dir
            [System.IO.Path]::GetFileName($source) | Should -Be '.env.bak.20261201-000200'
        }

        It 'Skips an empty snapshot even when hidden (the length filter still applies)' {
            $dir = New-SnapshotFixture -Name 'restore-empty-newest' -Count 2 -HiddenCount 0 -AllHidden
            $empty = Join-Path $dir '.env.bak.20261201-000100'
            # FileMode.Create refuses an existing HIDDEN file, so the attribute comes off for
            # the write and goes back on after -- the fixture must stay hidden where it counts.
            $attrs = [System.IO.File]::GetAttributes($empty)
            [System.IO.File]::SetAttributes($empty, ($attrs -band (-bnot [System.IO.FileAttributes]::Hidden)))
            [System.IO.File]::WriteAllText($empty, '')
            [System.IO.File]::SetAttributes($empty, $attrs)
            $source = Invoke-RestoreFallback $dir
            [System.IO.Path]::GetFileName($source) | Should -Be '.env.bak.20261201-000000'
        }

        It 'Returns nothing when the directory holds no snapshot (control: the loud failure path)' {
            $dir = New-SnapshotFixture -Name 'restore-none' -Count 0 -HiddenCount 0
            Invoke-RestoreFallback $dir | Should -BeNullOrEmpty
        }
    }

    Context 'Text contracts: the two enumerations carry -Force, and the decision is written' {

        It 'backup-mcp-env.ps1 has exactly one .env.bak enumeration and it carries -Force' {
            # [regex]::Escape: the pattern holds a literal `$backupDir` and `.` characters, and
            # a hand-built double-quoted regex expands the `$` at parse time (#5271 lesson).
            $needle = [regex]::Escape("Get-ChildItem -LiteralPath `$backupDir -Filter '.env.bak.*'")
            $lines = @($script:backupText -split "`r?`n" | Where-Object { $_ -match $needle })
            $lines.Count | Should -Be 1
            $lines[0] | Should -Match '-Force'
        }

        It 'restore-mcp-env.ps1 has exactly one .env.bak enumeration and it carries -Force' {
            $needle = [regex]::Escape("Get-ChildItem -LiteralPath `$backupDir -Filter '.env.bak.*'")
            $lines = @($script:restoreText -split "`r?`n" | Where-Object { $_ -match $needle })
            $lines.Count | Should -Be 1
            $lines[0] | Should -Match '-Force'
        }

        It 'the restored-copy attribute decision is written in the script, not left implicit' {
            # Criterion of #5271: conserve or lift, written down even when the answer is
            # "conserve, out of scope". The marker is the sentence, not a line number.
            $script:restoreText | Should -Match 'Kept on purpose and written down here'
        }

        It 'both scripts still parse under this engine' {
            foreach ($text in @($script:backupText, $script:restoreText)) {
                $tokens = $null; $errors = $null
                [void][System.Management.Automation.Language.Parser]::ParseInput($text, [ref]$tokens, [ref]$errors)
                ($errors | ForEach-Object { $_.Message }) -join ' | ' | Should -BeNullOrEmpty
            }
        }
    }
}
