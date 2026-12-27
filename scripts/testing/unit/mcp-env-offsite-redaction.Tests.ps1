<#
.SYNOPSIS
    Guards the SHARED copy of the RSM .env against the seat-only password (#5845).

.DESCRIPTION
    backup-mcp-env.ps1 keeps two local copies (the primary backup and a rotating
    snapshot) and one offsite blob on the RooSync shared Drive:
    <ROOSYNC_SHARED_PATH>/mcp-env/<machineId>.env. The Drive is mounted by every seat, so
    the blob is readable by all of them. Shared keys may travel this way (security.md,
    design #2772); the password inside UNIFIED_STORE_PG_URL may not: it is the seat role
    since #5072 (c). Decision of 26/12 on #5845, narrow on purpose:

      - the shared copy carries that password replaced by a marker that names the owner
        lane, myia-ai-01:postgres; every other byte of the file is unchanged;
      - the two local copies stay byte for byte;
      - the blob is written to a temporary file beside it and then moved over it, so the
        Drive never holds the live value under the blob's name, nor a half-written file.
      - a form of the password the mask does not know keeps the whole copy off the Drive.

    This suite executes the REAL body of backup-mcp-env.ps1 (from its error preference
    down) against a synthetic .env -- the pattern of mcp-env-size-readers (#5254,
    rx#5263) and mcp-env-hidden-snapshots (#5271). Nothing here spawns a process, nothing
    here reads the real .env, the real backup or the real Drive.

    Roots injected, and only these:
      - Resolve-RepoRoot is dropped and $repoRoot is bound to the fixture root;
      - $env:USERPROFILE (the backup directory) -> the fixture home;
      - $env:ROOSYNC_SHARED_PATH and $env:ROOSYNC_MACHINE_ID -> a fixture shared path and
        a fixture machine id.
    Every `exit N` of the body becomes `throw "EXIT:N"`, so the suite reads the verdict.

.NOTES
    Requires Pester 5+. Pure ASCII on purpose (Windows PowerShell 5.1 reads a BOM-less
    script as ANSI).

    Run: powershell -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/mcp-env-offsite-redaction.Tests.ps1
#>

Describe 'RSM .env shared copy masks the seat-only password (#5845)' {

    BeforeAll {
        # Forward slashes on purpose: these paths reach raw .NET APIs, which do not treat
        # "\" as a separator on the ubuntu runner. Windows accepts "/" as well.
        $repoRoot    = Join-Path $PSScriptRoot '../../..'
        $backupPath  = Join-Path $repoRoot 'scripts/mcp/backup-mcp-env.ps1'
        $restorePath = Join-Path $repoRoot 'scripts/mcp/restore-mcp-env.ps1'
        $script:backupText  = [System.IO.File]::ReadAllText($backupPath)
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

        # --- backup-mcp-env.ps1: everything from the error preference down ---
        $start = $script:backupText.IndexOf('$ErrorActionPreference = ''Stop''')
        if ($start -lt 0) { throw "backup-mcp-env.ps1 no longer sets `$ErrorActionPreference = 'Stop'" }
        $body = $script:backupText.Substring($start)

        # The real resolver would run `git -C` against this very checkout and resolve the
        # REAL .env: drop it and bind the root to the fixture instead.
        $resolver = Get-BlockText $body '^function Resolve-RepoRoot \{'
        $body = $body.Replace($resolver, '')
        $body = $body.Replace('$repoRoot   = Resolve-RepoRoot', '$repoRoot = $script:fxRoot')
        if ($body -match 'Resolve-RepoRoot') { throw 'Resolve-RepoRoot still reachable in the extracted body: the test would read the real .env' }

        # The real backup directory holds the live secrets and the real shared path IS the
        # shared Drive: both are bound to the fixture.
        $body = $body.Replace("Join-Path `$env:USERPROFILE '.roo-state-manager'", "Join-Path `$script:fxHome '.roo-state-manager'")
        if ($body -match '\$env:USERPROFILE') { throw 'the backup directory still resolves through the real profile: the test would write the real backup' }
        $body = $body.Replace('$env:ROOSYNC_SHARED_PATH', '$script:fxShared')
        $body = $body.Replace('$env:ROOSYNC_MACHINE_ID', '$script:fxMachineId')
        if ($body -match '\$env:ROOSYNC_') { throw 'a RooSync root still resolves through the process environment: the test could write the real Drive' }

        # `exit N` would end the test run: read the verdict instead.
        $body = [regex]::Replace($body, '(?m)^([ \t]*)exit (\d+)[ \t]*$', '$1throw "EXIT:$2"')
        if ([regex]::IsMatch($body, '(?m)^[ \t]*exit \d+')) { throw 'an `exit N` escaped the shim in the extracted body' }
        $script:backupBody = $body

        # The marker is the decision itself: it names the owner lane.
        $script:marker = 'REDACTED-ASK-myia-ai-01:postgres'

        # Synthetic seat passwords, built at runtime so that no secret-shaped literal sits
        # in this file. The active one holds raw @ characters on purpose.
        $script:seatPass = ('SYNTH', 'SEAT', 'P@SS', 'w1th', 'ch@rs') -join '-'
        $script:oldPass  = ('SYNTH', 'OLD', 'SEAT', 'P@SS') -join '-'

        # The shape measured on the ai-01 seat on 26/12, with synthetic values: UTF-8
        # without BOM, LF endings, one active unquoted line, a non-ASCII comment.
        $script:fixtureEnv = (@(
            '# synthetic fixture -- no real value'
            'ROOSYNC_MACHINE_ID=fixture-seat'
            'ROOSYNC_SHARED_PATH="G:/Mon Drive/Synchronisation/RooSync/.shared-state"'
            "UNIFIED_STORE_PG_URL=postgresql://seat.fixture.roo-extensions:$($script:seatPass)@db.example:5432/store?sslmode=require&app=seat@roo"
            'EMBEDDING_API_KEY='
            'EMBEDDING_MODEL=text-embedding-3-small'
            'QDRANT_URL=http://qdrant:6333'
            "# UNIFIED_STORE_PG_URL=postgresql://seat.fixture.roo-extensions:$($script:oldPass)@old.example:5432/store"
            ('# accentue: ' + [char]0xE9 + [char]0xE8 + [char]0xFC)
            ''
            'OTHER_SETTING=1'
        ) -join "`n") + "`n"

        # A dot-file is hidden by name on Linux; on Windows the attribute has to be set on
        # purpose -- here it is the mechanism under test (a seat whose .env is hidden, #5271).
        function Hide-File([string]$Path) {
            if ([System.Environment]::OSVersion.Platform -eq 'Win32NT') {
                [System.IO.File]::SetAttributes($Path, ([System.IO.File]::GetAttributes($Path) -bor [System.IO.FileAttributes]::Hidden))
            }
        }

        # Fixture: a minimal checkout shape holding the synthetic .env, a home for the two
        # local copies, and a shared path that may already hold a stale blob.
        # $ExistingBlobText untyped on purpose: an unpassed [string] is '' (PS 5.1), which
        # would turn "no stale blob" into an empty one.
        function New-BackupFixture {
            param(
                [string]$Name,
                [object]$EnvText,
                [object]$ExistingBlobText,
                [switch]$HideBlob
            )
            $root = Join-Path $TestDrive $Name
            $dir  = Join-Path $root 'mcps/internal/servers/roo-state-manager'
            New-Item -ItemType Directory -Force -Path $dir | Out-Null
            $envPath = Join-Path $dir '.env'
            [System.IO.File]::WriteAllBytes($envPath, ([System.Text.Encoding]::UTF8.GetBytes([string]$EnvText)))
            $fakeHome = Join-Path $root 'home'
            New-Item -ItemType Directory -Force -Path $fakeHome | Out-Null
            # The script only writes offsite under an EXISTING shared path (a mounted
            # Drive): the fixture's is always there, with or without a stale blob.
            $shared = Join-Path $root 'shared'
            New-Item -ItemType Directory -Force -Path $shared | Out-Null
            $blob   = Join-Path $shared 'mcp-env/fixture-seat.env'
            if ($null -ne $ExistingBlobText) {
                New-Item -ItemType Directory -Force -Path (Split-Path -Parent $blob) | Out-Null
                [System.IO.File]::WriteAllBytes($blob, ([System.Text.Encoding]::UTF8.GetBytes([string]$ExistingBlobText)))
                if ($HideBlob) { Hide-File $blob }
            }
            return [pscustomobject]@{
                Root    = $root
                EnvPath = $envPath
                Home    = $fakeHome
                Shared  = $shared
                Blob    = $blob
                Primary = (Join-Path $fakeHome '.roo-state-manager/.env')
            }
        }

        # The real body, run against the fixture with the injected roots. The body reads
        # $script:fx* and the two parameters from this scope; `&` runs it in a child scope.
        # The shared path EXISTS in every fixture (a mounted Drive) but holds no blob
        # unless the test plants a stale one: the offsite branch is never the SKIP one.
        function Invoke-BackupBody([pscustomobject]$Fixture, [switch]$NoOffsite) {
            $script:fxRoot      = $Fixture.Root
            $script:fxHome      = $Fixture.Home
            $script:fxShared    = $Fixture.Shared
            $script:fxMachineId = 'fixture-seat'
            $script:bodyException = $null
            $KeepSnapshots = 10
            $NoOffsite     = [bool]$NoOffsite
            $ErrorActionPreference = 'Stop'
            try {
                $null = & ([scriptblock]::Create($script:backupBody)) 6>$null
                return 0
            } catch {
                $script:bodyException = $_
                if ($_.Exception.Message -match '^EXIT:(\d+)$') { return [int]$Matches[1] }
                return -1
            }
        }

        # Same encoding on both sides: a byte-level comparison of two files.
        function Get-BytesB64([string]$Path) {
            return [System.Convert]::ToBase64String([System.IO.File]::ReadAllBytes($Path))
        }
    }

    Context 'Behaviour: the shared copy' {

        It 'Replaces the seat password with the owner-lane marker and changes nothing else' {
            $fx = New-BackupFixture -Name 'shared-mask' -EnvText $script:fixtureEnv
            Invoke-BackupBody $fx | Should -Be 0 -Because $script:bodyException
            Test-Path -LiteralPath $fx.Blob | Should -BeTrue

            $blobText = [System.Text.Encoding]::UTF8.GetString([System.IO.File]::ReadAllBytes($fx.Blob))
            $blobText | Should -Match ([regex]::Escape($script:marker))
            $blobText | Should -Not -Match 'SYNTH-'
            # the marker sits where the password was, the user and the host stay
            $blobText | Should -Match ('postgresql://seat\.fixture\.roo-extensions:' + [regex]::Escape($script:marker) + '@db\.example:5432/store\?sslmode=require&app=seat@roo')

            $srcLines  = $script:fixtureEnv -split "`n"
            $blobLines = $blobText -split "`n"
            $blobLines.Count | Should -Be $srcLines.Count
            for ($i = 0; $i -lt $srcLines.Count; $i++) {
                $want = $srcLines[$i].Replace($script:seatPass, $script:marker).Replace($script:oldPass, $script:marker)
                $blobLines[$i] | Should -Be $want -Because "line $i of the shared copy differs from the source beyond the password"
            }
            # byte level: the non-ASCII comment and the LF endings survive untouched
            $expectedBytes = [System.Text.Encoding]::UTF8.GetBytes($script:fixtureEnv.Replace($script:seatPass, $script:marker).Replace($script:oldPass, $script:marker))
            (Get-BytesB64 $fx.Blob) | Should -Be ([System.Convert]::ToBase64String($expectedBytes))
        }

        It 'The two LOCAL copies stay byte for byte' {
            $fx = New-BackupFixture -Name 'local-bytes' -EnvText $script:fixtureEnv
            Invoke-BackupBody $fx | Should -Be 0 -Because $script:bodyException
            $src = Get-BytesB64 $fx.EnvPath
            Test-Path -LiteralPath $fx.Primary | Should -BeTrue
            (Get-BytesB64 $fx.Primary) | Should -Be $src
            $snap = Get-ChildItem -LiteralPath (Split-Path -Parent $fx.Primary) -Filter '.env.bak.*' -File -Force |
                    Sort-Object LastWriteTime -Descending | Select-Object -First 1
            $snap | Should -Not -BeNullOrEmpty
            (Get-BytesB64 $snap.FullName) | Should -Be $src
        }

        It 'Replaces a stale blob that holds the password in clear, and leaves no temporary file (the Drive on 26/12)' {
            $fx = New-BackupFixture -Name 'replace-existing' -EnvText $script:fixtureEnv -ExistingBlobText $script:fixtureEnv
            [System.IO.File]::ReadAllText($fx.Blob) | Should -Match ([regex]::Escape($script:seatPass))
            Invoke-BackupBody $fx | Should -Be 0 -Because $script:bodyException
            $blobText = [System.IO.File]::ReadAllText($fx.Blob)
            $blobText | Should -Match ([regex]::Escape($script:marker))
            $blobText | Should -Not -Match 'SYNTH-'
            $others = @(Get-ChildItem -LiteralPath (Split-Path -Parent $fx.Blob) -File -Force | Where-Object { $_.Name -ne 'fixture-seat.env' })
            $others.Count | Should -Be 0
        }

        It 'Replaces a HIDDEN stale blob too (a seat whose .env is hidden carried the attribute, #5271)' {
            $fx = New-BackupFixture -Name 'replace-hidden' -EnvText $script:fixtureEnv -ExistingBlobText $script:fixtureEnv -HideBlob
            Invoke-BackupBody $fx | Should -Be 0 -Because $script:bodyException
            $blobText = [System.IO.File]::ReadAllText($fx.Blob)
            $blobText | Should -Match ([regex]::Escape($script:marker))
            $blobText | Should -Not -Match 'SYNTH-'
        }

        It 'Masks a quoted value, keeping its quotes' {
            $text = "UNIFIED_STORE_PG_URL=`"postgresql://seat:$($script:seatPass)@db/store`"`nOTHER=1`n"
            $fx   = New-BackupFixture -Name 'quoted' -EnvText $text
            Invoke-BackupBody $fx | Should -Be 0 -Because $script:bodyException
            [System.IO.File]::ReadAllText($fx.Blob) | Should -BeExactly ("UNIFIED_STORE_PG_URL=`"postgresql://seat:$($script:marker)@db/store`"`nOTHER=1`n")
        }

        It 'Shares a .env that carries no seat password byte for byte (control)' {
            $text = "A=1`nUNIFIED_STORE_PG_URL=postgresql://db.example:5432/store`nQDRANT_URL=http://qdrant:6333`n"
            $fx   = New-BackupFixture -Name 'no-password' -EnvText $text
            Invoke-BackupBody $fx | Should -Be 0 -Because $script:bodyException
            (Get-BytesB64 $fx.Blob) | Should -Be (Get-BytesB64 $fx.EnvPath)
        }

        It 'Keeps the shared copy off the Drive when a form of the password is not masked: <Name>' -TestCases @(
            @{ Name = 'raw slash in the password';       Line = 'UNIFIED_STORE_PG_URL=postgresql://seat:SYNTH-SEAT/w1th-slash@db.example:5432/store' }
            @{ Name = 'raw @ then slash';                Line = 'UNIFIED_STORE_PG_URL=postgresql://seat:SYNTH@SEAT/w1th-slash@db.example:5432/store' }
            @{ Name = 'libpq key-value form';            Line = 'UNIFIED_STORE_PG_URL=host=db.example user=seat password=SYNTH-SEAT-libpq' }
            @{ Name = 'password in the URL parameters';  Line = 'UNIFIED_STORE_PG_URL=postgresql://db.example/store?user=seat&password=SYNTH-SEAT-param' }
            @{ Name = 'lower-case key';                  Line = 'unified_store_pg_url=postgresql://seat:SYNTH-SEAT-lower@db.example/store' }
            @{ Name = 'set prefix';                      Line = 'set UNIFIED_STORE_PG_URL=postgresql://seat:SYNTH-SEAT-prefix@db.example/store' }
            @{ Name = 'same password under another key'; Line = "UNIFIED_STORE_PG_URL=postgresql://seat:SYNTH-SEAT-reused-value@db.example/store`nPGPASSWORD=SYNTH-SEAT-reused-value" }
        ) {
            param($Name, $Line)
            $fx = New-BackupFixture -Name ('refused-' + ($Name -replace '[^a-z]', '-')) -EnvText ("A=1`n" + $Line + "`nB=2`n") -ExistingBlobText "OLD=blob`n"
            Invoke-BackupBody $fx | Should -Be 0 -Because $script:bodyException
            [System.IO.File]::ReadAllText($fx.Blob) | Should -BeExactly "OLD=blob`n"
            @(Get-ChildItem -LiteralPath (Split-Path -Parent $fx.Blob) -File -Force).Count | Should -Be 1
            (Get-BytesB64 $fx.Primary) | Should -Be (Get-BytesB64 $fx.EnvPath)
        }

        It '-NoOffsite writes nothing under the shared path (control)' {
            $fx = New-BackupFixture -Name 'no-offsite' -EnvText $script:fixtureEnv
            Invoke-BackupBody $fx -NoOffsite | Should -Be 0 -Because $script:bodyException
            Test-Path -LiteralPath (Join-Path $fx.Shared 'mcp-env') | Should -BeFalse
            Test-Path -LiteralPath $fx.Primary | Should -BeTrue
        }
    }

    Context 'Text contracts: the mechanism is written, not incidental' {

        It 'the live .env is copied byte for byte to the two LOCAL destinations only' {
            $lines = @($script:backupText -split "`r?`n" | Where-Object { $_ -match 'Copy-Item -LiteralPath \$envPath' })
            $lines.Count | Should -Be 2
            $lines[0] | Should -Match '-Destination \$primaryBackup'
            $lines[1] | Should -Match '-Destination \$snapshot'
        }

        It 'the blob is written to a temporary file and moved over it, never copied from the live .env' {
            $offsite = Get-BlockText $script:backupText '^if \(-not \$NoOffsite\) \{$'
            $offsite | Should -Not -Match 'Copy-Item'
            $offsite | Should -Match 'WriteAllText\(\$offsiteTmp, '
            $offsite | Should -Match 'Move-Item -LiteralPath \$offsiteTmp -Destination \$offsiteBlob -Force'
        }

        It 'the marker names the owner lane' {
            $script:backupText | Should -Match ([regex]::Escape($script:marker))
        }

        It 'restore-mcp-env.ps1 says the value is asked from the postgres lane wherever it names the key' {
            $lines = @($script:restoreText -split "`r?`n" | Where-Object { $_ -match 'UNIFIED_STORE_PG_URL' })
            $lines.Count | Should -Be 2
            foreach ($line in $lines) { $line | Should -Match ([regex]::Escape('myia-ai-01:postgres')) }
        }

        It 'both scripts parse under this engine' {
            foreach ($text in @($script:backupText, $script:restoreText)) {
                $tokens = $null; $errors = $null
                [void][System.Management.Automation.Language.Parser]::ParseInput($text, [ref]$tokens, [ref]$errors)
                ($errors | ForEach-Object { $_.Message }) -join ' | ' | Should -BeNullOrEmpty
            }
        }
    }
}
