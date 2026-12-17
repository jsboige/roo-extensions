#Requires -Version 7.0
<#
.SYNOPSIS
    #5456: the legacy build/index.js fallback of rebuild-roo-state-manager.ps1
    must work under Windows PowerShell 5.1.

.DESCRIPTION
    scripts/mcp/rebuild-roo-state-manager.ps1 declares `#Requires -Version 5.1`
    and the fleet runs it through Windows PowerShell 5.1. Step 3 falls back to
    the legacy frozen path `build\index.js` when `build-out\index.js` is absent
    (pre-#3713 checkout). On 5.1 the old one-line call
    `Join-Path $mcpDir "build" "index.js"` threw
    "A positional parameter cannot be found that accepts argument 'index.js'".

    Static contract: the script passes no third positional argument to Join-Path
    and nests the legacy fallback as two calls.

    Behavioural bench (Windows only, child powershell.exe 5.1): a bench whose
    npm stub emits ONLY the legacy build/index.js; the run must exit 0 and
    announce `Build OK - ...\build\index.js`. The bench lives under $TestDrive;
    nothing under the real clone is touched and the pre-op guard is never
    invoked (there is no build-out to remove).

    The unit-pester job (ubuntu) runs the static Describe only; the
    windows-latest marshall-scripts-pester job is where the bench runs.
#>

$script:IsWindowsHost = ($env:OS -eq 'Windows_NT')

Describe 'Rebuild legacy build/ fallback, static contract (#5456)' {
    BeforeAll {
        $root = Join-Path $PSScriptRoot '..\..\..'
        $script:rebuildRaw = Get-Content -LiteralPath (Join-Path $root 'scripts\mcp\rebuild-roo-state-manager.ps1') -Raw

        # AST count (review of rx#5459, P3): a Join-Path command with 4+ elements carries a
        # third positional argument whatever the quoting; PowerShell 5.1 binds two only.
        function Get-JoinPathThreeArg([string]$Text) {
            $tokens = $null
            $parseErrors = $null
            $ast = [System.Management.Automation.Language.Parser]::ParseInput($Text, [ref]$tokens, [ref]$parseErrors)
            @($ast.FindAll({
                param($node)
                $node -is [System.Management.Automation.Language.CommandAst] -and
                    $node.GetCommandName() -ieq 'Join-Path' -and
                    $node.CommandElements.Count -ge 4
            }, $true) | ForEach-Object { "line $($_.Extent.StartLineNumber): $($_.Extent.Text)" })
        }
    }

    It 'passes no third positional argument to Join-Path (PowerShell 5.1 binds two only)' {
        Get-JoinPathThreeArg $script:rebuildRaw | Should -BeNullOrEmpty
    }

    It 'the third-argument guard reads the AST: single-quoted and variable forms are caught too (review of rx#5459, P3)' {
        $sample = @(
            "Join-Path `$d 'build' 'index.js'",
            'Join-Path $d $a $b',
            'Join-Path (Join-Path $d ''build'') ''index.js'''
        ) -join "`n"

        $found = @(Get-JoinPathThreeArg $sample)

        $found.Count | Should -Be 2
        $found[0] | Should -Match "'build' 'index\.js'"
        $found[1] | Should -Match '\$a \$b'
    }

    It 'the legacy fallback nests two Join-Path calls on build and index.js' {
        $script:rebuildRaw | Should -Match 'Join-Path\s+\(Join-Path\s+\$mcpDir\s+"build"\)\s+"index\.js"'
    }
}

Describe 'Rebuild legacy build/ fallback on a bench (#5456)' -Skip:(-not $script:IsWindowsHost) {
    BeforeAll {
        $script:RepoRoot = (Resolve-Path "$PSScriptRoot\..\..\..").Path
        $script:RebuildPath = Join-Path $script:RepoRoot 'scripts\mcp\rebuild-roo-state-manager.ps1'
        $script:HostExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        @($script:RebuildPath, $script:HostExe) | ForEach-Object { $_ | Should -Exist }

        # npm.cmd stub: logs every call; on `run build` emits the LEGACY
        # build/index.js only, so build-out/ never appears and step 3 must take
        # the fallback under test. Paths inline (a %VAR% set in the same
        # parenthesised block is expanded before `set` runs).
        $script:NpmStub = @'
@echo off
setlocal
set "LOG=%~dp0..\npm.log"
echo %*>>"%LOG%"
if "%~1"=="run" if "%~2"=="build" (
  if not exist "%~dp0..\mcps\internal\servers\roo-state-manager\build" mkdir "%~dp0..\mcps\internal\servers\roo-state-manager\build"
  > "%~dp0..\mcps\internal\servers\roo-state-manager\build\index.js" echo // legacy build by the bench stub npm
)
exit /b 0
'@

        function New-Bench {
            param([Parameter(Mandatory)][string]$Root)
            $bench = Join-Path $Root 'bench'
            $mcpDir = Join-Path $bench 'mcps\internal\servers\roo-state-manager'
            foreach ($d in @((Join-Path $bench 'scripts\mcp'), (Join-Path $bench 'bin'), $mcpDir)) {
                $null = New-Item -ItemType Directory -Force -Path $d
            }
            Copy-Item -LiteralPath $script:RebuildPath -Destination (Join-Path $bench 'scripts\mcp\rebuild-roo-state-manager.ps1')
            $utf8 = New-Object System.Text.UTF8Encoding($false)
            $npmCrlf = ($script:NpmStub -replace "`r?`n", "`r`n").TrimEnd() + "`r`n"
            [System.IO.File]::WriteAllText((Join-Path $bench 'bin\npm.cmd'), $npmCrlf, $utf8)
            return $bench
        }

        function Invoke-Rebuild {
            param(
                [Parameter(Mandatory)][string]$Bench,
                [string[]]$Switches = @('-SkipAlwaysAllow'),
                [int]$TimeoutMs = 120000
            )
            $tag = [guid]::NewGuid().ToString('N')
            $inFile = Join-Path $TestDrive "stdin-$tag.txt"
            $outFile = Join-Path $TestDrive "out-$tag.txt"
            $errFile = Join-Path $TestDrive "err-$tag.txt"
            [System.IO.File]::WriteAllText($inFile, '', (New-Object System.Text.UTF8Encoding($false)))

            $scriptInBench = Join-Path $Bench 'scripts\mcp\rebuild-roo-state-manager.ps1'
            $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $scriptInBench + '"')) + $Switches

            # The fake npm must win over the real one for `cmd /c "npm ..."`.
            $savedPath = $env:PATH
            $env:PATH = (Join-Path $Bench 'bin') + [System.IO.Path]::PathSeparator + $savedPath
            try {
                $proc = Start-Process -FilePath $script:HostExe -WindowStyle Hidden -PassThru -WorkingDirectory $Bench `
                    -ArgumentList $argList `
                    -RedirectStandardInput $inFile -RedirectStandardOutput $outFile -RedirectStandardError $errFile
                # Handle read right after Start-Process: under a Windows PowerShell 5.1
                # Pester host, ExitCode comes out EMPTY after WaitForExit once the three
                # streams are redirected.
                $null = $proc.Handle
                if (-not $proc.WaitForExit($TimeoutMs)) {
                    try { $proc.Kill() } catch { }
                    throw "rebuild script hung for $TimeoutMs ms (switches: $($Switches -join ' '))"
                }
            } finally {
                $env:PATH = $savedPath
            }

            $mcpDir = Join-Path $Bench 'mcps\internal\servers\roo-state-manager'
            $legacyIndex = Join-Path $mcpDir 'build\index.js'
            [pscustomobject]@{
                ExitCode          = $proc.ExitCode
                Output            = ((Get-Content -LiteralPath $outFile -Raw -ErrorAction SilentlyContinue) + "`n" + (Get-Content -LiteralPath $errFile -Raw -ErrorAction SilentlyContinue))
                NpmCalls          = @(Get-Content -LiteralPath (Join-Path $Bench 'npm.log') -ErrorAction SilentlyContinue | Where-Object { $_ })
                LegacyIndexExist  = (Test-Path -LiteralPath $legacyIndex)
                LegacyIndexText   = if (Test-Path -LiteralPath $legacyIndex) { Get-Content -LiteralPath $legacyIndex -Raw } else { $null }
                BuildOutExists    = (Test-Path -LiteralPath (Join-Path $mcpDir 'build-out'))
            }
        }
    }

    It 'L1 the legacy fallback runs under 5.1: exit 0 and Build OK on build\index.js' {
        $bench = New-Bench -Root (Join-Path $TestDrive 'l1')
        $r = Invoke-Rebuild -Bench $bench

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match 'Build OK - .*\\build\\index\.js \(\d+ bytes\)'
        $r.Output | Should -Not -Match 'positional parameter cannot be found'
        $r.Output | Should -Not -Match 'ERROR: no index\.js found'
    }

    It 'L2 the bench really took the fallback: legacy file present, no build-out, npm called twice' {
        $bench = New-Bench -Root (Join-Path $TestDrive 'l2')
        $r = Invoke-Rebuild -Bench $bench

        $r.ExitCode | Should -Be 0
        $r.LegacyIndexExist | Should -BeTrue
        $r.LegacyIndexText | Should -Match 'legacy build by the bench stub npm'
        $r.BuildOutExists | Should -BeFalse
        @($r.NpmCalls).Count | Should -Be 2
    }
}
