<#
.SYNOPSIS
    #5257 witnesses for generate-mcp-dashboard.ps1: the MCP report is a LOCAL
    artifact (<repo>/outputs by default) and $env:ROOSYNC_SHARED_PATH is an
    INPUT only (the compared inventories), never a place to write.

.DESCRIPTION
    The MCP report is a DERIVED, local artifact. Its default used to be
    `$env:ROOSYNC_SHARED_PATH/dashboards` -- the last writer of the GDrive
    `dashboards` family outside PG and outside the timestamped export mirror,
    which kept the freeze criterion of #4131 from holding (#5257 constat,
    measure of 09/12 08:27Z on myia-ai-01).

    Default output (temp shared path, no -OutputDir):
      D1  exit 0 (absent inventories are not an error, Bug #368);
      D2  no `dashboards` directory under the shared path;
      D3  the shared path is still EMPTY -- the property is "no writer in that
          family", not "no such file" (review R1 of rx#5284);
      D4  one file was (re)written at <repo>/outputs/mcp-dashboard.md;
      D5  the script's own `Output:` line announces that path and not the
          shared one.
    The shared path is an INPUT, so it is REQUIRED:
      G1  unset, no -OutputDir           -> exit 1 by the dedicated guard (a default
          run never derives a shared path); default report untouched;
      G2  unset, -OutputDir <root>/dashboards whose parent carries an
          `inventories` directory (#413 form) -> derived, exit 0, written there;
      G3  unset, -OutputDir <x>/outputs whose parent carries no inventory
                                          -> exit 1 by the derivation guard,
                                          output dir NOT created.
          Before rx#5284 this case derived a wrong shared path and returned
          an EMPTY report with exit 0 (review R2).

    Every run is a child powershell.exe: the script's main body is straight-line
    code with `exit 1` guards, so it cannot be dot-sourced in-process. Every run
    restores the process environment; side effects are undone in AfterAll (a
    pre-existing report is backed up and restored, hash-checked).

    Windows only: the fleet runs the script under Windows PowerShell 5.1 and the
    suite spawns it through powershell.exe. The unit-pester job (ubuntu) skips
    every It; the windows-latest marshall-scripts-pester job is where the suite
    runs -- same pattern as #4503/#4754.

    Scoping: the runs and the helpers live in BeforeAll (the Pester 5 way). A
    `$script:` prefix set in BeforeAll does NOT reach AfterAll under Pester 6
    (measured 10/12: 8 block failures, "LiteralPath ... valeur nulle"), and a
    function defined at file scope does not reach the blocks either (measured
    the same day: "Join-GeneratorOutput n'est pas reconnu").

    Matching the child's messages: joined and whitespace-normalized, because the
    child wraps an error record at its host width (see Join-GeneratorOutput); and
    the matched spans are ASCII only, because the script carries accents and no
    BOM -- 5.1 decodes it with the machine's ANSI page, so one accented letter
    arrives as 1 character (UTF-8 page, dev seat) or 2 (CP1252, CI runner).

    Harness witness:
      H1  in memory, on every OS: the matcher reads the shapes the windows-latest
          runner produced (G1 and G3 wrapped at 120 columns, accents on 2
          characters). The first CI run of rx#5284 was green on a dev seat and
          red there, on the same messages.
#>

Describe 'generate-mcp-dashboard default output dir (#5257)' {
    BeforeAll {
        # The child renders an error record at ITS host width -- 120 columns
        # when its output is redirected. A long message therefore arrives cut
        # at word boundaries, and WHERE depends on the script path's length
        # (first CI run of rx#5284: green on a dev seat, red on windows-latest
        # on the same messages). The witness matches on this join, never on the
        # raw lines. Outside the Windows guard, so that H1 runs on every OS.
        function Join-GeneratorOutput {
            param([string[]]$Lines)
            ($Lines -join ' ') -replace '\s+', ' '
        }

        if ($env:OS -eq 'Windows_NT') {

            # Runs the generator as a powershell.exe 5.1 child, with
            # $env:ROOSYNC_SHARED_PATH set to -SharedPath or removed
            # (-NoSharedPath). Returns @{ ExitCode; Output }.
            function Invoke-DashboardGenerator {
                param(
                    [Parameter(Mandatory = $true)][string]$ScriptPath,
                    [string[]]$ScriptArgs = @(),
                    [string]$SharedPath,
                    [switch]$NoSharedPath
                )
                # A stderr line of a native child becomes an ErrorRecord through
                # 2>&1; under ErrorActionPreference = Stop (5.1) that throws before
                # $LASTEXITCODE is read. The exit code is the measurement here, so
                # stderr is collected, not thrown.
                $ErrorActionPreference = 'Continue'
                $previous = [Environment]::GetEnvironmentVariable('ROOSYNC_SHARED_PATH', 'Process')
                try {
                    if ($NoSharedPath) {
                        [Environment]::SetEnvironmentVariable('ROOSYNC_SHARED_PATH', $null, 'Process')
                    }
                    else {
                        $env:ROOSYNC_SHARED_PATH = $SharedPath
                    }
                    $lines = @(& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $ScriptPath @ScriptArgs 2>&1 |
                        ForEach-Object { $_.ToString() })
                    $code = $LASTEXITCODE
                }
                finally {
                    [Environment]::SetEnvironmentVariable('ROOSYNC_SHARED_PATH', $previous, 'Process')
                }
                [pscustomobject]@{ ExitCode = $code; Output = $lines }
            }

            function Get-RepoReportTimeUtc {
                param([Parameter(Mandatory = $true)][string]$Path)
                if (Test-Path -LiteralPath $Path -PathType Leaf) {
                    (Get-Item -LiteralPath $Path).LastWriteTimeUtc
                }
                else {
                    [datetime]::MinValue
                }
            }

            $repoRoot = (Resolve-Path -Path (Join-Path $PSScriptRoot '..\..\..')).Path
            $Generator = Join-Path $repoRoot 'scripts\roosync\generate-mcp-dashboard.ps1'
            $RepoOutDir = Join-Path $repoRoot 'outputs'
            $RepoOut = Join-Path $RepoOutDir 'mcp-dashboard.md'
            $RepoOutDirExisted = Test-Path -LiteralPath $RepoOutDir -PathType Container
            $RepoOutExisted = Test-Path -LiteralPath $RepoOut -PathType Leaf
            $RepoOutTimeBefore = Get-RepoReportTimeUtc -Path $RepoOut

            $Temp = Join-Path ([IO.Path]::GetTempPath()) ('g5257-' + [guid]::NewGuid().ToString('N'))
            New-Item -ItemType Directory -Path $Temp -Force | Out-Null

            # A report that predates the suite is never lost: backup first, restored in AfterAll.
            $Backup = $null
            if ($RepoOutExisted) {
                $Backup = Join-Path $Temp 'repo-report.backup'
                Copy-Item -LiteralPath $RepoOut -Destination $Backup
                $BackupHash = (Get-FileHash -LiteralPath $Backup -Algorithm SHA256).Hash
            }

            # D -- default output: the shared path exists and is EMPTY.
            $SharedDefault = Join-Path $Temp 'shared-default'
            New-Item -ItemType Directory -Path $SharedDefault -Force | Out-Null
            $RunDefault = Invoke-DashboardGenerator -ScriptPath $Generator -SharedPath $SharedDefault
            $RepoOutTimeAfterDefault = Get-RepoReportTimeUtc -Path $RepoOut

            # G1 -- shared path unset, no -OutputDir.
            $RunGuard1 = Invoke-DashboardGenerator -ScriptPath $Generator -NoSharedPath
            $RepoOutTimeAfterGuard1 = Get-RepoReportTimeUtc -Path $RepoOut

            # G2 -- shared path unset, -OutputDir <root>/dashboards and <root>/inventories exists (#413 form).
            $root2 = Join-Path $Temp 'g413'
            New-Item -ItemType Directory -Path (Join-Path $root2 'inventories') -Force | Out-Null
            $Out2 = Join-Path $root2 'dashboards'
            $RunGuard2 = Invoke-DashboardGenerator -ScriptPath $Generator -NoSharedPath -ScriptArgs @('-OutputDir', $Out2)

            # G3 -- shared path unset, -OutputDir <x>/outputs whose parent carries no inventory (#5257 default form).
            $Out3 = Join-Path (Join-Path $Temp 'g5257') 'outputs'
            $RunGuard3 = Invoke-DashboardGenerator -ScriptPath $Generator -NoSharedPath -ScriptArgs @('-OutputDir', $Out3)
        }
    }

    AfterAll {
        if ($env:OS -eq 'Windows_NT') {

            if ($Backup) {
                Copy-Item -LiteralPath $Backup -Destination $RepoOut -Force
                $restored = (Get-FileHash -LiteralPath $RepoOut -Algorithm SHA256).Hash
                if ($restored -ne $BackupHash) {
                    throw "The pre-existing report was not restored byte-identical: $RepoOut"
                }
            }
            else {
                # Undo the one write of case D when the report did not exist before the suite.
                Remove-Item -LiteralPath $RepoOut -Force -ErrorAction SilentlyContinue
            }
            if (-not $RepoOutDirExisted -and (Test-Path -LiteralPath $RepoOutDir -PathType Container) -and
                -not (Get-ChildItem -LiteralPath $RepoOutDir -Force)) {
                Remove-Item -LiteralPath $RepoOutDir -ErrorAction SilentlyContinue
            }
            Remove-Item -LiteralPath $Temp -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    # ---- D: default output ----

    It 'D1: succeeds with a shared path that carries no inventory (absent inputs are not an error)' -Skip:($env:OS -ne 'Windows_NT') {
        $RunDefault.ExitCode | Should -Be 0 -Because ("output: " + ($RunDefault.Output -join ' | '))
    }

    It 'D2: creates no dashboards directory under $env:ROOSYNC_SHARED_PATH' -Skip:($env:OS -ne 'Windows_NT') {
        Test-Path -LiteralPath (Join-Path $SharedDefault 'dashboards') | Should -BeFalse
    }

    It 'D3: leaves the shared path empty -- it is an input, never a place to write' -Skip:($env:OS -ne 'Windows_NT') {
        @(Get-ChildItem -LiteralPath $SharedDefault -Recurse -Force).Count | Should -Be 0
    }

    It 'D4: (re)writes outputs/mcp-dashboard.md under the repository root' -Skip:($env:OS -ne 'Windows_NT') {
        Test-Path -LiteralPath $RepoOut -PathType Leaf | Should -BeTrue
        $RepoOutTimeAfterDefault | Should -BeGreaterThan $RepoOutTimeBefore
    }

    It 'D5: announces the repository-local path on its Output: line, and not the shared one' -Skip:($env:OS -ne 'Windows_NT') {
        $announced = $null
        foreach ($line in $RunDefault.Output) {
            $m = [regex]::Match($line, '^Output:\s*(.+)$')
            if ($m.Success) { $announced = $m.Groups[1].Value.Trim(); break }
        }
        $announced | Should -Not -BeNullOrEmpty -Because ("output: " + ($RunDefault.Output -join ' | '))
        $announced | Should -Be $RepoOut
        $announced | Should -Not -Match [regex]::Escape($SharedDefault)
    }

    # ---- G: the shared path is an input, so it is required ----

    It 'G1: shared path unset and no -OutputDir -> exit 1 by the dedicated guard, and the default report is not rewritten' -Skip:($env:OS -ne 'Windows_NT') {
        $RunGuard1.ExitCode | Should -Be 1 -Because ("output: " + ($RunGuard1.Output -join ' | '))
        # The dedicated refusal (it ends straight with "impossible de lire les
        # inventaires"), never the derivation one (which names a missing
        # 'inventories' folder): with the first guard removed this call still
        # exits 1 through the second (mutation M4 of rx#5284), so the messages are
        # what tell the two apart. ASCII spans only, before and after the accent.
        $guard1Output = Join-GeneratorOutput -Lines $RunGuard1.Output
        $guard1Output | Should -Match 'ROOSYNC_SHARED_PATH non configur'
        $guard1Output | Should -Match 'impossible de lire les inventaires'
        $guard1Output | Should -Not -Match 'et aucun dossier'
        $RepoOutTimeAfterGuard1 | Should -Be $RepoOutTimeAfterDefault
    }

    It 'G2: shared path unset, -OutputDir under a parent that carries an inventories directory (the #413 form) -> derived, exit 0, written there' -Skip:($env:OS -ne 'Windows_NT') {
        $RunGuard2.ExitCode | Should -Be 0 -Because ("output: " + ($RunGuard2.Output -join ' | '))
        # "d<accent>riv<accent> de OutputDir": the two accents are each matched as
        # non-blank text, so 1, 2 or 4 characters of decoding all pass.
        $guard2Output = Join-GeneratorOutput -Lines $RunGuard2.Output
        $guard2Output | Should -Match 'ROOSYNC_SHARED_PATH d\S+riv\S+ de OutputDir'
        Test-Path -LiteralPath (Join-Path $Out2 'mcp-dashboard.md') -PathType Leaf | Should -BeTrue
    }

    It 'G3: shared path unset, -OutputDir x/outputs under a parent that carries no inventory (the #5257 default form) -> exit 1 by the derivation guard, nothing created' -Skip:($env:OS -ne 'Windows_NT') {
        $RunGuard3.ExitCode | Should -Be 1 -Because ("output: " + ($RunGuard3.Output -join ' | '))
        # ASCII spans only: before the accent, then after it.
        $guard3Output = Join-GeneratorOutput -Lines $RunGuard3.Output
        $guard3Output | Should -Match 'ROOSYNC_SHARED_PATH non configur'
        $guard3Output | Should -Match "et aucun dossier 'inventories' sous"
        Test-Path -LiteralPath $Out3 | Should -BeFalse
    }

    # ---- H: the matcher itself, on the shapes the CI runner produced ----

    It 'H1: the refusal matcher reads a message wrapped at 120 columns with a 2-character accent (the windows-latest shape)' {
        # One accented e as the CI runner decoded it (CP1252) and as a UTF-8 page does.
        $acute2 = [string][char]0x00C3 + [char]0x00A9
        $acute1 = [string][char]0x00E9
        $prefix = 'D:\a\roo-extensions\roo-extensions\scripts\roosync\generate-mcp-dashboard.ps1 : ROOSYNC_SHARED_PATH non configur'

        # Lines as captured from the child (run log of 10/12 12:03Z).
        $g1Shape = @(
            ($prefix + $acute2 + ' - '),
            'impossible de lire les inventaires',
            '    + CategoryInfo          : NotSpecified: (:) [Write-Error], WriteErrorException'
        )
        $g3Shape = @(
            ($prefix + $acute2 + ' et '),
            "aucun dossier 'inventories' sous ",
            "'C:\Users\runneradmin\AppData\Local\Temp\g5257-208555a5817c407eb2d31abbc0104ac3\g5257' - impossible de lire les ",
            'inventaires'
        )

        # The fixtures really carry the wrap: on the raw lines, a pattern that
        # crosses the break misses both messages (that was the red CI run).
        ($g1Shape -join "`n") | Should -Not -Match 'configur.{1,2} - impossible'
        ($g3Shape -join "`n") | Should -Not -Match 'configur.{1,2} et aucun dossier'

        $g1 = Join-GeneratorOutput -Lines $g1Shape
        $g3 = Join-GeneratorOutput -Lines $g3Shape
        foreach ($text in @($g1, $g3)) {
            $text | Should -Match 'ROOSYNC_SHARED_PATH non configur'
            $text | Should -Match 'impossible de lire les inventaires'
        }
        # The derivation guard's message names the missing folder; the dedicated
        # guard's one does not -- that is what G1 relies on.
        $g3 | Should -Match "et aucun dossier 'inventories' sous"
        $g1 | Should -Not -Match 'et aucun dossier'

        # "d<accent>riv<accent> de OutputDir", with 1 and with 2 characters per accent.
        foreach ($acute in @($acute1, $acute2)) {
            $g2 = Join-GeneratorOutput -Lines @(('ROOSYNC_SHARED_PATH d' + $acute + 'riv' + $acute + ' de'), 'OutputDir: C:\x')
            $g2 | Should -Match 'ROOSYNC_SHARED_PATH d\S+riv\S+ de OutputDir'
        }
    }
}
