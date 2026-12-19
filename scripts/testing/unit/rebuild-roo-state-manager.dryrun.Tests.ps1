<#
.SYNOPSIS
    #5452 regression coverage for scripts/mcp/rebuild-roo-state-manager.ps1
    -DryRun: the switch covers the whole pipeline, and step 4 passes it as a switch.

.DESCRIPTION
    Constat ai-01 16/12 01:26Z (#5452). `rebuild-roo-state-manager.ps1 -DryRun`
    rebuilt and published for real, and broke the alwaysAllow sync:
      1. $DryRun was read at step 4 only, so steps 1 to 3 ran: build-out/ was
         removed (Remove-Item -Recurse -Force), npm install + npm run build ran,
         and publish-build.mjs published a vintage and switched build-current -
         which live MCP wrappers hot-swap to (#3713).
      2. Step 4 built an ARRAY splat: `$syncArgs = @(); $syncArgs += "-DryRun"`.
         An array splat passes "-DryRun" as a POSITIONAL string, so it landed in
         -ReferenceFile (first positional parameter of Sync-AlwaysAllow.ps1):
         "Reference file not found: -DryRun", exit 1.

    Contract asserted here (#5452):
      D1  -DryRun leaves the witness build-out/ in place (directory and files);
      D2  -DryRun never calls npm;
      D3  -DryRun hands DryRun to Sync-AlwaysAllow as a SWITCH, not as the
          reference file: ReferenceFile is not bound;
      D4  -DryRun announces steps 1 to 3: path to remove, npm commands, the
          vintage that would be published and the current build-current marker;
      D4b the marker read is announced and the marker left in place;
      D4c an EMPTY marker is announced as <empty>, never as "unreadable"
          (Get-Content -Raw answers $null for an empty file);
      D5  -DryRun exits 0 with its own banner, never "Rebuild complete";
      D6  -DryRun -SkipAlwaysAllow never invokes the sync;
      D7  control without -DryRun: the pre-op guard is asked for its backup,
          the witness is really replaced, npm is called (install, then run
          build), the sync is invoked without DryRun;
      D8  a sync that refuses (exit 2) still fails the script (#3639 kept);
      D9  a sync that returns without `exit` is a success in a dry-run (no
          native command ran before it, so $LASTEXITCODE is null, not non-zero);
      D10 -DryRun never invokes the pre-op guard: its backup belongs to the
          removal, which a dry-run announces only.

    Contract asserted here (#5453):
      D11 a real build echoes the [publish-build] lift/keep/pruned lines, keeps
          the rest of the build output out of the console, and writes the whole
          output to a log under TEMP, UTF-8 without BOM, whose path it prints;
      D12 a failed build exits 1 with the tail of its output, and step 4 never
          runs;
      D13 with TEMP unset the log is skipped, non-fatally: the rebuild still
          completes (exit 0) - a log that cannot be written never fails it.

    Method: a BENCH tree in $TestDrive - scripts/mcp/rebuild-roo-state-manager.ps1
    copied verbatim, a recording scripts/mcp/deploy-preop-guard.ps1 stub carrying
    the REAL Invoke-DeployPreOpGuard signature (the real guard writes its
    snapshots under the user profile: never a target here),
    mcps/internal/servers/roo-state-manager/build-out/ witness,
    a recording roo-config/scripts/Sync-AlwaysAllow.ps1 stub carrying the REAL
    signature, and a bin/npm.cmd stub prepended to the child's PATH. The script
    is launched as a `powershell.exe 5.1` child (the host the fleet runs it
    under: #Requires -Version 5.1), stdout/stderr redirected, stdin from an
    empty file. The real clone is NEVER the target: with the #5452 bug, -DryRun
    rebuilt and republished the seat's own vintage.

    Windows only: the child is powershell.exe. The unit-pester job (ubuntu)
    skips the behavioural Describe; the windows-latest marshall-scripts-pester
    job is where it runs. The static Describe runs on both hosts.
#>

$script:IsWindowsHost = ($env:OS -eq 'Windows_NT')

Describe 'Rebuild dry-run, static contract (#5452)' {
    BeforeAll {
        $root = Join-Path $PSScriptRoot '..\..\..'
        $script:rebuildRaw = Get-Content -LiteralPath (Join-Path $root 'scripts\mcp\rebuild-roo-state-manager.ps1') -Raw
        $script:syncRaw = Get-Content -LiteralPath (Join-Path $root 'roo-config\scripts\Sync-AlwaysAllow.ps1') -Raw
    }

    It 'step 4 splats a HASHTABLE, never an array of strings' {
        $script:rebuildRaw | Should -Match '\$syncArgs\s*=\s*@\{\}'
        $script:rebuildRaw | Should -Match '\$syncArgs\.DryRun\s*=\s*\$true'
        $script:rebuildRaw | Should -Not -Match '\$syncArgs\s*=\s*@\(\)'
        $script:rebuildRaw | Should -Not -Match '\$syncArgs\s*\+='
    }

    # The pin is deliberate, ORDER included. The parameter block is a contract
    # with two readers: the hashtable splat (DryRun must stay a switch named
    # DryRun) and the bench stub below, which carries a copy of the block.
    # ReferenceFile first positional is the hazard the array splat fell into.
    # A change to the block turns this red on purpose: re-sync the stub with it,
    # then update the pin.
    It 'the Sync-AlwaysAllow contract the hashtable splat relies on: ReferenceFile first positional, DryRun a switch' {
        $script:syncRaw | Should -Match '(?s)param\(\s*\[string\]\$ReferenceFile\s*=\s*""\s*,\s*\[switch\]\$DryRun'
    }

    It 'the DryRun parameter help describes the real behaviour, not the old "passed to Sync-AlwaysAllow" claim' {
        $start = $script:rebuildRaw.IndexOf('.PARAMETER DryRun')
        $end = $script:rebuildRaw.IndexOf('.EXAMPLE', $start)
        $start | Should -BeGreaterOrEqual 0
        $end | Should -BeGreaterThan $start
        $help = $script:rebuildRaw.Substring($start, $end - $start)
        $help | Should -Match 'Steps 1 to 3'
        $help | Should -Match 'npm'
        $help | Should -Match 'Sync-AlwaysAllow\.ps1 -DryRun'
        $help | Should -Not -Match 'Show what would be done without making changes \(passed to Sync-AlwaysAllow\)'
    }
}

Describe 'Rebuild dry-run on a bench (#5452)' -Skip:(-not $script:IsWindowsHost) {
    BeforeAll {
        $script:RepoRoot = (Resolve-Path "$PSScriptRoot\..\..\..").Path
        $script:RebuildPath = Join-Path $script:RepoRoot 'scripts\mcp\rebuild-roo-state-manager.ps1'
        $script:HostExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        @($script:RebuildPath, $script:HostExe) | ForEach-Object { $_ | Should -Exist }

        $script:WitnessContent = 'witness-' + [guid]::NewGuid().ToString('N')

        # npm.cmd stub: logs every call; on `run build` emits the index.js a build
        # would leave behind, with content DIFFERENT from the witness. Paths are
        # inline: a %VAR% set inside the same parenthesised block is expanded when
        # cmd parses the block, before the `set` runs (measured 16/12: %OUT% came
        # out empty and nothing was created).
        $script:NpmStub = @'
@echo off
setlocal
set "LOG=%~dp0..\npm.log"
echo %*>>"%LOG%"
if "%~1"=="run" if "%~2"=="build" if exist "%~dp0..\npm.fail" (
  echo bench build failure line
  exit /b 1
)
if "%~1"=="run" if "%~2"=="build" (
  echo tsc noise line from the bench stub
  echo [publish-build] published build-bench0000
  echo [publish-build] lift build-aaaa0000/.ref-1 pid recycled on the bench
  echo [publish-build] keep build-bbbb0000 live wrapper ref
  echo [publish-build] pruned build-cccc0000
  if not exist "%~dp0..\mcps\internal\servers\roo-state-manager\build-out" mkdir "%~dp0..\mcps\internal\servers\roo-state-manager\build-out"
  > "%~dp0..\mcps\internal\servers\roo-state-manager\build-out\index.js" echo // built by the bench stub npm
)
exit /b 0
'@

        # Sync stub: the REAL parameter block of roo-config/scripts/Sync-AlwaysAllow.ps1
        # (a positional string ReferenceFile first, DryRun a switch), recording how
        # the caller bound it. Writes nothing else.
        $script:SyncStub = @'
param(
    [string]$ReferenceFile = "",
    [switch]$DryRun,
    [switch]$Force,
    [switch]$Backup = $true
)
$bench = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$record = [ordered]@{
    ReferenceFile      = $ReferenceFile
    ReferenceFileBound = $PSBoundParameters.ContainsKey('ReferenceFile')
    DryRun             = [bool]$DryRun
    ForceBound         = $PSBoundParameters.ContainsKey('Force')
    Bound              = @($PSBoundParameters.Keys | Sort-Object)
}
[System.IO.File]::WriteAllText((Join-Path $bench 'sync.json'), ($record | ConvertTo-Json -Compress), (New-Object System.Text.UTF8Encoding($false)))
$exitFile = Join-Path $bench 'sync.exit'
if (Test-Path -LiteralPath $exitFile) { exit ([int](Get-Content -LiteralPath $exitFile -Raw).Trim()) }
Write-Host "bench sync stub: DryRun=$([bool]$DryRun) ReferenceFile='$ReferenceFile'"
'@

        # Guard stub: the REAL parameter block of Invoke-DeployPreOpGuard in
        # scripts/mcp/deploy-preop-guard.ps1, answering with the same Action
        # per Mode, and recording each call. Writes nothing but its log.
        $script:GuardStub = @'
function Invoke-DeployPreOpGuard {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory=$true)][string]$Operation,
        [Parameter(Mandatory=$true)][string]$LiteralPath,
        [ValidateSet('Block','Backup','Warn')][string]$Mode = 'Block',
        [string]$RepoRoot
    )
    $bench = if ($RepoRoot) { $RepoRoot } else { Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
    $line = 'Mode={0} Path={1} Operation={2}' -f $Mode, $LiteralPath, $Operation
    [System.IO.File]::AppendAllText((Join-Path $bench 'guard.log'), $line + "`r`n", (New-Object System.Text.UTF8Encoding($false)))
    $action = switch ($Mode) { 'Block' { 'Blocked' } 'Backup' { 'BackedUp' } 'Warn' { 'Warned' } }
    [pscustomobject]@{ Action = $action; Reason = 'bench-stub'; BackupDir = ''; Copied = 0 }
}
'@

        function New-Bench {
            param([Parameter(Mandatory)][string]$Root)
            $bench = Join-Path $Root 'bench'
            $mcpDir = Join-Path $bench 'mcps\internal\servers\roo-state-manager'
            $buildOut = Join-Path $mcpDir 'build-out'
            foreach ($d in @((Join-Path $bench 'scripts\mcp'), (Join-Path $bench 'roo-config\scripts'), (Join-Path $bench 'bin'), $buildOut)) {
                $null = New-Item -ItemType Directory -Force -Path $d
            }
            Copy-Item -LiteralPath $script:RebuildPath -Destination (Join-Path $bench 'scripts\mcp\rebuild-roo-state-manager.ps1')
            $utf8 = New-Object System.Text.UTF8Encoding($false)
            # Witness: the tree a dry-run must leave untouched. witness.txt is never
            # recreated by the npm stub, so its survival IS the directory's.
            [System.IO.File]::WriteAllText((Join-Path $buildOut 'witness.txt'), $script:WitnessContent, $utf8)
            [System.IO.File]::WriteAllText((Join-Path $buildOut 'index.js'), $script:WitnessContent, $utf8)
            $npmCrlf = ($script:NpmStub -replace "`r?`n", "`r`n").TrimEnd() + "`r`n"
            [System.IO.File]::WriteAllText((Join-Path $bench 'bin\npm.cmd'), $npmCrlf, $utf8)
            $syncCrlf = ($script:SyncStub -replace "`r?`n", "`r`n").TrimEnd() + "`r`n"
            [System.IO.File]::WriteAllText((Join-Path $bench 'roo-config\scripts\Sync-AlwaysAllow.ps1'), $syncCrlf, $utf8)
            # The guard sits where the real one does: next to the script, so the
            # script does NOT print "pre-op guard desactive" on the bench.
            $guardCrlf = ($script:GuardStub -replace "`r?`n", "`r`n").TrimEnd() + "`r`n"
            [System.IO.File]::WriteAllText((Join-Path $bench 'scripts\mcp\deploy-preop-guard.ps1'), $guardCrlf, $utf8)
            return $bench
        }

        function Invoke-Rebuild {
            param(
                [Parameter(Mandatory)][string]$Bench,
                [string[]]$Switches = @(),
                [int]$TimeoutMs = 120000,
                # D13: launch the child with TEMP unset (the log path cannot be built).
                [switch]$NoTemp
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
            # The build log (#5453) lands under TEMP: keep it inside the bench.
            $benchTemp = Join-Path $Bench 'tmp'
            $null = New-Item -ItemType Directory -Force -Path $benchTemp
            $savedTemp = $env:TEMP
            if ($NoTemp) { Remove-Item -LiteralPath Env:TEMP -ErrorAction SilentlyContinue } else { $env:TEMP = $benchTemp }
            try {
                $proc = Start-Process -FilePath $script:HostExe -WindowStyle Hidden -PassThru -WorkingDirectory $Bench `
                    -ArgumentList $argList `
                    -RedirectStandardInput $inFile -RedirectStandardOutput $outFile -RedirectStandardError $errFile
                # Handle read right after Start-Process: under a Windows PowerShell 5.1
                # Pester host, ExitCode comes out EMPTY after WaitForExit once the three
                # streams are redirected (measured in pr-review-and-merge.dryrun.Tests.ps1).
                $null = $proc.Handle
                if (-not $proc.WaitForExit($TimeoutMs)) {
                    try { $proc.Kill() } catch { }
                    throw "rebuild script hung for $TimeoutMs ms (switches: $($Switches -join ' '))"
                }
            } finally {
                $env:PATH = $savedPath
                $env:TEMP = $savedTemp
            }

            $mcpDir = Join-Path $Bench 'mcps\internal\servers\roo-state-manager'
            $indexJsPath = Join-Path $mcpDir 'build-out\index.js'
            $syncRecord = $null
            $syncJson = Join-Path $Bench 'sync.json'
            if (Test-Path -LiteralPath $syncJson) {
                $syncRecord = Get-Content -LiteralPath $syncJson -Raw -Encoding UTF8 | ConvertFrom-Json
            }
            [pscustomobject]@{
                ExitCode   = $proc.ExitCode
                Output     = ((Get-Content -LiteralPath $outFile -Raw -ErrorAction SilentlyContinue) + "`n" + (Get-Content -LiteralPath $errFile -Raw -ErrorAction SilentlyContinue))
                NpmCalls   = @(Get-Content -LiteralPath (Join-Path $Bench 'npm.log') -ErrorAction SilentlyContinue | Where-Object { $_ })
                GuardCalls = @(Get-Content -LiteralPath (Join-Path $Bench 'guard.log') -ErrorAction SilentlyContinue | Where-Object { $_ })
                Sync       = $syncRecord
                WitnessTxt = (Test-Path -LiteralPath (Join-Path $mcpDir 'build-out\witness.txt'))
                IndexJs    = if (Test-Path -LiteralPath $indexJsPath) { Get-Content -LiteralPath $indexJsPath -Raw } else { $null }
                BuildOut   = (Join-Path $mcpDir 'build-out')
                BuildLogs  = @(Get-ChildItem -LiteralPath $benchTemp -Filter 'rebuild-roo-state-manager-build-*.log' -ErrorAction SilentlyContinue)
            }
        }
    }

    It 'D1 -DryRun leaves the witness build-out in place (directory survives, files untouched)' {
        $bench = New-Bench -Root (Join-Path $TestDrive 'd1')
        $r = Invoke-Rebuild -Bench $bench -Switches @('-DryRun')

        $r.ExitCode | Should -Be 0
        $r.WitnessTxt | Should -BeTrue
        $r.IndexJs | Should -Be $script:WitnessContent
    }

    It 'D2 -DryRun never calls npm' {
        $bench = New-Bench -Root (Join-Path $TestDrive 'd2')
        $r = Invoke-Rebuild -Bench $bench -Switches @('-DryRun')

        $r.ExitCode | Should -Be 0
        @($r.NpmCalls).Count | Should -Be 0
    }

    It 'D3 -DryRun hands DryRun to Sync-AlwaysAllow as a switch, not as ReferenceFile' {
        $bench = New-Bench -Root (Join-Path $TestDrive 'd3')
        $r = Invoke-Rebuild -Bench $bench -Switches @('-DryRun')

        $r.ExitCode | Should -Be 0
        $r.Sync | Should -Not -BeNullOrEmpty
        $r.Sync.DryRun | Should -BeTrue
        $r.Sync.ReferenceFile | Should -Be ''
        $r.Sync.ReferenceFileBound | Should -BeFalse
        @($r.Sync.Bound).Count | Should -Be 1
        @($r.Sync.Bound)[0] | Should -Be 'DryRun'
        $r.Output | Should -Not -Match 'Reference file'
    }

    It 'D4 -DryRun announces steps 1 to 3: path to remove, npm commands, vintage that would be published' {
        $bench = New-Bench -Root (Join-Path $TestDrive 'd4')
        $r = Invoke-Rebuild -Bench $bench -Switches @('-DryRun')

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match 'DRY-RUN'
        $r.Output | Should -Match ('\[dry-run\] Would remove: ' + [regex]::Escape($r.BuildOut))
        $r.Output | Should -Match '\[dry-run\] Would run: npm install'
        $r.Output | Should -Match '\[dry-run\] Would run: npm run build'
        $r.Output | Should -Match '\[dry-run\] Would publish a new vintage build-<sha16>'
        $r.Output | Should -Match 'build-current'
        $r.Output | Should -Match 'no build-current marker here'
    }

    It 'D4b -DryRun reads the current build-current marker, announces it, and leaves it in place' {
        $bench = New-Bench -Root (Join-Path $TestDrive 'd4b')
        $marker = Join-Path $bench 'mcps\internal\servers\roo-state-manager\build-current'
        [System.IO.File]::WriteAllText($marker, "build-0123456789abcdef`n", (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-Rebuild -Bench $bench -Switches @('-DryRun')

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match 'build-current points to: build-0123456789abcdef'
        (Get-Content -LiteralPath $marker -Raw).Trim() | Should -Be 'build-0123456789abcdef'
    }

    It 'D4c -DryRun announces an EMPTY build-current marker as empty, never as unreadable' {
        $bench = New-Bench -Root (Join-Path $TestDrive 'd4c')
        $marker = Join-Path $bench 'mcps\internal\servers\roo-state-manager\build-current'
        [System.IO.File]::WriteAllText($marker, '', (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-Rebuild -Bench $bench -Switches @('-DryRun')

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match 'build-current points to: <empty> \(left as is\)'
        $r.Output | Should -Not -Match 'unreadable'
        (Get-Item -LiteralPath $marker).Length | Should -Be 0
    }

    It 'D5 -DryRun exits 0 with its own banner, never "Rebuild complete"' {
        $bench = New-Bench -Root (Join-Path $TestDrive 'd5')
        $r = Invoke-Rebuild -Bench $bench -Switches @('-DryRun')

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match '=== Dry-run complete: nothing removed, nothing rebuilt, nothing published ==='
        $r.Output | Should -Not -Match '=== Rebuild complete ==='
        $r.Output | Should -Not -Match 'ERROR'
    }

    It 'D6 -DryRun -SkipAlwaysAllow never invokes the sync and removes nothing' {
        $bench = New-Bench -Root (Join-Path $TestDrive 'd6')
        $r = Invoke-Rebuild -Bench $bench -Switches @('-DryRun', '-SkipAlwaysAllow')

        $r.ExitCode | Should -Be 0
        $r.Sync | Should -BeNullOrEmpty
        $r.WitnessTxt | Should -BeTrue
        @($r.NpmCalls).Count | Should -Be 0
    }

    It 'D7 control: without -DryRun the pipeline really runs (guard backup asked, witness replaced, npm called, sync invoked without DryRun)' {
        $bench = New-Bench -Root (Join-Path $TestDrive 'd7')
        $r = Invoke-Rebuild -Bench $bench

        $r.ExitCode | Should -Be 0
        # step 1 asked the pre-op guard for a backup BEFORE the removal - the path
        # the fleet runs (the stub sits where the real guard does)
        @($r.GuardCalls).Count | Should -Be 1
        $r.GuardCalls[0] | Should -Be ('Mode=Backup Path=' + $r.BuildOut + ' Operation=Remove-Item build (rebuild)')
        $r.Output | Should -Match '\[guard\] Action=BackedUp '
        # step 1 really removed the tree: the witness file is gone from the rebuilt dir
        $r.WitnessTxt | Should -BeFalse
        $r.IndexJs | Should -Match 'built by the bench stub npm'
        # step 2/3 really called npm, in order
        @($r.NpmCalls).Count | Should -Be 2
        $r.NpmCalls[0] | Should -Be 'install'
        $r.NpmCalls[1] | Should -Be 'run build'
        # step 4 ran the sync with no DryRun switch bound
        $r.Sync | Should -Not -BeNullOrEmpty
        $r.Sync.DryRun | Should -BeFalse
        $r.Sync.ReferenceFileBound | Should -BeFalse
        @($r.Sync.Bound).Count | Should -Be 0
        $r.Output | Should -Match '=== Rebuild complete ==='
        $r.Output | Should -Not -Match 'ERROR'
    }

    It 'D8 a sync refusal (exit 2) still fails the script: exit 2, no complete banner (#3639)' {
        $bench = New-Bench -Root (Join-Path $TestDrive 'd8')
        [System.IO.File]::WriteAllText((Join-Path $bench 'sync.exit'), '2', (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-Rebuild -Bench $bench -Switches @('-DryRun')

        $r.ExitCode | Should -Be 2
        $r.Output | Should -Match 'ERROR: alwaysAllow sync failed \(exit 2\)'
        $r.Output | Should -Not -Match '=== (Rebuild|Dry-run) complete'
    }

    It 'D9 a sync that returns without exit is a success in a dry-run (no native command set LASTEXITCODE)' {
        $bench = New-Bench -Root (Join-Path $TestDrive 'd9')
        $r = Invoke-Rebuild -Bench $bench -Switches @('-DryRun')

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Not -Match 'alwaysAllow sync failed'
        $r.Output | Should -Match 'alwaysAllow sync complete'
        $r.Output | Should -Match '=== Dry-run complete'
    }

    It 'D10 -DryRun never invokes the pre-op guard: its backup belongs to the removal, which is announced only' {
        $bench = New-Bench -Root (Join-Path $TestDrive 'd10')
        $r = Invoke-Rebuild -Bench $bench -Switches @('-DryRun')

        $r.ExitCode | Should -Be 0
        @($r.GuardCalls).Count | Should -Be 0
        $r.Output | Should -Not -Match '\[guard\]'
        $r.Output | Should -Match '\[dry-run\] Would remove: .* \(pre-op guard backup first\)'
        $r.Output | Should -Not -Match 'pre-op guard desactive'
        $r.WitnessTxt | Should -BeTrue
    }

    It 'D11 a real build echoes the [publish-build] lift/keep/pruned lines and keeps the full output in a log (#5453)' {
        $bench = New-Bench -Root (Join-Path $TestDrive 'd11')
        $r = Invoke-Rebuild -Bench $bench

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match '\[publish-build\] lift build-aaaa0000/\.ref-1 pid recycled on the bench'
        $r.Output | Should -Match '\[publish-build\] keep build-bbbb0000 live wrapper ref'
        $r.Output | Should -Match '\[publish-build\] pruned build-cccc0000'
        # only the [publish-build] lines reach the console, not the rest of the build
        $r.Output | Should -Not -Match 'tsc noise line from the bench stub'
        # the whole output is kept, and the log path is printed
        @($r.BuildLogs).Count | Should -Be 1
        $r.Output | Should -Match ([regex]::Escape('build log: ' + $r.BuildLogs[0].FullName))
        $log = Get-Content -LiteralPath $r.BuildLogs[0].FullName -Raw -Encoding UTF8
        $log | Should -Match 'tsc noise line from the bench stub'
        $log | Should -Match '\[publish-build\] pruned build-cccc0000'
        # UTF-8 without BOM: Get-Content -Encoding UTF8 tolerates a BOM, so read the bytes
        $head = [System.IO.File]::ReadAllBytes($r.BuildLogs[0].FullName) | Select-Object -First 3
        ($head -join ',') | Should -Not -Be '239,187,191'
    }

    It 'D12 a failed build exits 1 with the tail of its output, and step 4 never runs (#5453)' {
        $bench = New-Bench -Root (Join-Path $TestDrive 'd12')
        [System.IO.File]::WriteAllText((Join-Path $bench 'npm.fail'), '1', (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-Rebuild -Bench $bench

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'ERROR: npm run build failed \(exit 1\)'
        $r.Output | Should -Match 'bench build failure line'
        $r.Output | Should -Not -Match '=== Rebuild complete ==='
        $r.Sync | Should -BeNullOrEmpty
        @($r.BuildLogs).Count | Should -Be 1
    }

    It 'D13 with TEMP unset the build log is skipped and the rebuild still completes (#5453)' {
        $bench = New-Bench -Root (Join-Path $TestDrive 'd13')
        $r = Invoke-Rebuild -Bench $bench -NoTemp

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match 'build log not written \(non-fatal\)'
        $r.Output | Should -Match '\[publish-build\] lift build-aaaa0000/\.ref-1 pid recycled on the bench'
        $r.Output | Should -Match '=== Rebuild complete ==='
        @($r.BuildLogs).Count | Should -Be 0
    }
}
