<#
.SYNOPSIS
    Behavioural test: the orphan-kernel sweep must reap a kernel whose OWNER is
    gone, and must never touch a kernel whose owner is alive (#5085).

.DESCRIPTION
    Two real topologies are covered, both measured on seats on 2026-12-04:

      (a) the incident of #5085 -- an `evcxr_jupyter.exe` relay and its worker
          survive the death of the process that launched them (po-2023,
          2026-12-01: 18 orphans, 19.75 GB of commit, 93.7 % of the limit);
      (b) the .NET family of #3346 -- the memory holder is a GRANDCHILD
          (dotnet.exe -> dotnet-interactive.exe), so its immediate parent is
          alive while its owner is already dead. A "parent is dead" rule misses
          it, which is why the sweep is owner-based.

    And the counter-case, which the sweep must NOT touch: a detached but WORKING
    tree (sk-agent driver -> papermill MCP -> .NET kernel), measured live on
    ai-01 on 2026-12-04. A "the chain is broken at the root" rule would reap a
    kernel that a running grain still uses.

    The second Describe covers the installer that wires the sweep into the seat
    maintenance cycle: the anti-flash launcher (wscript + VBS), the fail-loud
    readback, the indefinite repetition, the dry-run purity and the refusal to
    wire a body that lives in a worktree.

    The suite drives the REAL scripts as child processes, on a synthetic process
    table (audit mode), so the verdict is deterministic on every engine.

    It lives in scripts/maintenance/ (not scripts/testing/unit/) on purpose: the
    unit-pester CI job runs on ubuntu, where powershell.exe 5.1 does not exist;
    this suite needs the 5.1 children of the marshall-scripts-pester job.
#>

Describe 'cleanup-orphan-kernels: owner-based orphan detection (#5085)' {

    BeforeAll {
        $script:scriptPath = Join-Path $PSScriptRoot 'cleanup-orphan-kernels.ps1'
        $script:scriptPath = [System.IO.Path]::GetFullPath($script:scriptPath)
        if (-not (Test-Path $script:scriptPath)) { throw "script under test not found: $script:scriptPath" }

        # Production engine: the scheduled task runs powershell.exe 5.1, so
        # exercise 5.1 whenever the seat has it (CI on ubuntu falls back to the
        # current host). -ExecutionPolicy only exists on Windows.
        $script:engine = (Get-Process -Id $PID).Path
        $script:engineArgs = @('-NoProfile')
        $script:ps51 = $null
        if ($env:OS -eq 'Windows_NT') {
            $script:ps51 = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
            if (Test-Path $script:ps51) { $script:engine = $script:ps51 }
            $script:engineArgs += @('-ExecutionPolicy', 'Bypass')
        }

        $old = '2026-01-01T00:00:00'
        $young = (Get-Date).AddMinutes(-1).ToString('o')
        $recycledParent = '2026-06-01T00:00:00'

        # Synthetic process table. Rows marked OWNER are the papermill MCP
        # server; the kernels hang below it (live) or below nothing (dead).
        $script:table = @(
            # --- live tree: owner alive -> nothing may be reaped
            @{ ProcessId = 10; ParentProcessId = 900; Name = 'python.exe'; CommandLine = 'python -u -m papermill_mcp.main'; Created = $old; CommitKB = 150000; WorkingSetBytes = 40000000 }
            @{ ProcessId = 20; ParentProcessId = 10; Name = 'cmd.exe'; CommandLine = 'cmd /c evcxr_jupyter.exe --control_file x.json'; Created = $old; CommitKB = 2000; WorkingSetBytes = 1000000 }
            @{ ProcessId = 30; ParentProcessId = 20; Name = 'evcxr_jupyter.exe'; CommandLine = 'evcxr_jupyter.exe --control_file x.json'; Created = $old; CommitKB = 2000; WorkingSetBytes = 1000000 }
            @{ ProcessId = 40; ParentProcessId = 30; Name = 'evcxr_jupyter.exe'; CommandLine = 'evcxr_jupyter.exe --control_file x.json'; Created = $old; CommitKB = 1600000; WorkingSetBytes = 2000000 }
            @{ ProcessId = 50; ParentProcessId = 10; Name = 'dotnet.exe'; CommandLine = 'dotnet interactive jupyter --default-kernel csharp x.json'; Created = $old; CommitKB = 16000; WorkingSetBytes = 42000000 }
            @{ ProcessId = 60; ParentProcessId = 50; Name = 'dotnet-interactive.exe'; CommandLine = 'dotnet-interactive.exe jupyter --default-kernel csharp x.json'; Created = $old; CommitKB = 228000; WorkingSetBytes = 203000000 }
            @{ ProcessId = 70; ParentProcessId = 10; Name = 'python.exe'; CommandLine = 'python.exe -m ipykernel_launcher -f x.json'; Created = $old; CommitKB = 120000; WorkingSetBytes = 80000000 }
            # --- dead owner -> debris
            @{ ProcessId = 80; ParentProcessId = 79; Name = 'evcxr_jupyter.exe'; CommandLine = 'evcxr_jupyter.exe --control_file y.json'; Created = $old; CommitKB = 1600000; WorkingSetBytes = 2000000 }
            @{ ProcessId = 90; ParentProcessId = 91; Name = 'evcxr_jupyter.exe'; CommandLine = 'evcxr_jupyter.exe --control_file z.json'; Created = $old; CommitKB = 1600000; WorkingSetBytes = 2000000 }
            @{ ProcessId = 91; ParentProcessId = 92; Name = 'cmd.exe'; CommandLine = 'cmd /c evcxr_jupyter.exe --control_file z.json'; Created = $old; CommitKB = 2000; WorkingSetBytes = 1000000 }
            @{ ProcessId = 100; ParentProcessId = 101; Name = 'dotnet-interactive.exe'; CommandLine = 'dotnet-interactive.exe jupyter --default-kernel csharp z.json'; Created = $old; CommitKB = 228000; WorkingSetBytes = 203000000 }
            @{ ProcessId = 101; ParentProcessId = 102; Name = 'dotnet.exe'; CommandLine = 'dotnet interactive jupyter --default-kernel csharp z.json'; Created = $old; CommitKB = 16000; WorkingSetBytes = 42000000 }
            @{ ProcessId = 110; ParentProcessId = 111; Name = 'python.exe'; CommandLine = 'python.exe -m ipykernel_launcher -f z.json'; Created = $old; CommitKB = 120000; WorkingSetBytes = 80000000 }
            # parent PID recycled: the owner died and its PID was reused
            @{ ProcessId = 120; ParentProcessId = 130; Name = 'evcxr_jupyter.exe'; CommandLine = 'evcxr_jupyter.exe --control_file r.json'; Created = $old; CommitKB = 1600000; WorkingSetBytes = 2000000 }
            @{ ProcessId = 130; ParentProcessId = 900; Name = 'python.exe'; CommandLine = 'python -u -m papermill_mcp.main'; Created = $recycledParent; CommitKB = 150000; WorkingSetBytes = 40000000 }
            # --- too young to touch
            @{ ProcessId = 140; ParentProcessId = 139; Name = 'evcxr_jupyter.exe'; CommandLine = 'evcxr_jupyter.exe --control_file n.json'; Created = $young; CommitKB = 1600000; WorkingSetBytes = 2000000 }
            # --- never targets
            @{ ProcessId = 150; ParentProcessId = 139; Name = 'node.exe'; CommandLine = 'node D:\roo-extensions\mcps\internal\build\index.js'; Created = $old; CommitKB = 1134000; WorkingSetBytes = 628000000 }
            @{ ProcessId = 160; ParentProcessId = 10; Name = 'wsl.exe'; CommandLine = 'wsl.exe -d Ubuntu -- /home/jesse/.lean4-kernel-wrapper.py -f x.json'; Created = $old; CommitKB = 20000; WorkingSetBytes = 5000000 }
            @{ ProcessId = 170; ParentProcessId = 10; Name = 'dotnet.exe'; CommandLine = 'dotnet build Course.csproj'; Created = $old; CommitKB = 90000; WorkingSetBytes = 70000000 }
            @{ ProcessId = 180; ParentProcessId = 179; Name = 'python.exe'; CommandLine = 'python -u -m papermill_mcp.main'; Created = $old; CommitKB = 150000; WorkingSetBytes = 40000000 }
        )

        $script:snapshotPath = Join-Path $TestDrive 'process-table.json'
        $script:table | ConvertTo-Json -Depth 4 | Set-Content -Path $script:snapshotPath -Encoding UTF8

        $script:errPath = Join-Path $TestDrive 'stderr.txt'
        $stdout = & $script:engine @script:engineArgs -File $script:scriptPath `
            -SnapshotPath $script:snapshotPath -Json 2> $script:errPath
        $script:exitCode = $LASTEXITCODE
        $script:raw = ($stdout | Where-Object { $_ -is [string] -and $_.Trim().StartsWith('{') } | Select-Object -Last 1)
        if ($script:raw) { $script:result = $script:raw | ConvertFrom-Json }
    }

    It 'runs the audit mode without error' {
        $script:exitCode | Should -Be 0
        $script:result | Should -Not -BeNullOrEmpty
    }

    It 'counts the kernel targets and nothing else' {
        $script:result.kernel_targets | Should -Be 12
        $script:result.in_use | Should -Be 5
        $script:result.debris.Count | Should -Be 6
        $script:result.too_young | Should -Be 1
    }

    It 'names every skip reason in the JSON, so a safety refusal never reads as success' {
        # A refusal that leaves the orphan alive (identity unverifiable) and a
        # harmless skip (gone already, PID recycled) must stay distinguishable
        # for a reader of the JSON: the reasons are carried by name.
        $names = @($script:result.skipped_reasons.PSObject.Properties.Name | Sort-Object)
        ($names -join ',') | Should -Be 'declined,gone_already,identity_unverifiable,pid_recycled'
        $script:result.skipped | Should -Be 0
        $sum = 0
        foreach ($p in $script:result.skipped_reasons.PSObject.Properties) { $sum += [int]$p.Value }
        $sum | Should -Be $script:result.skipped
    }

    It 'never increments the skip total outside a named reason' {
        $code = (Get-Content -Path $script:scriptPath -Raw) -replace '(?m)^[ \t]*#.*$', ''
        $code | Should -Not -Match '\$skipped\+\+'
    }

    It 'reaps exactly the kernels whose owner is gone' {
        $pids = @($script:result.debris | ForEach-Object { $_.pid } | Sort-Object)
        ($pids -join ',') | Should -Be '80,90,100,101,110,120'
    }

    It 'reaps the .NET grandchild whose own parent is still alive (#3346 family)' {
        # PID 100 (dotnet-interactive) has a LIVE parent (101, the dotnet shim);
        # a parent-based rule would keep it and leave the memory behind.
        $script:result.debris.pid | Should -Contain 100
        $script:result.debris.pid | Should -Contain 101
    }

    It 'keeps every kernel of a working tree whose owner is alive (no false positive)' {
        # The sk-agent -> papermill MCP -> .NET kernel chain measured live on
        # ai-01 on 2026-12-04: the tree is detached at the root but the grain
        # is running. PIDs 30/40/50/60/70 must survive.
        $script:result.debris.pid | Should -Not -Contain 30
        $script:result.debris.pid | Should -Not -Contain 40
        $script:result.debris.pid | Should -Not -Contain 50
        $script:result.debris.pid | Should -Not -Contain 60
        $script:result.debris.pid | Should -Not -Contain 70
    }

    It 'treats a recycled parent PID as a broken link' {
        # PID 130 is alive but was created AFTER the kernel it "owns" (120):
        # the real owner is gone, the PID was reused.
        $script:result.debris.pid | Should -Contain 120
    }

    It 'never touches a kernel younger than the minimum age' {
        $script:result.debris.pid | Should -Not -Contain 140
    }

    It 'never targets a WSL launcher or a non-kernel process' {
        # The WSL kernel memory lives in the WSL VM: stopping the Windows-side
        # launcher frees nothing and disturbs the instance.
        $script:result.debris.pid | Should -Not -Contain 160
        $script:result.debris.pid | Should -Not -Contain 150
        $script:result.debris.pid | Should -Not -Contain 170
        $script:result.debris.pid | Should -Not -Contain 180
    }

    It 'refuses to execute against a snapshot (audit only)' {
        $err = Join-Path $TestDrive 'stderr-exec.txt'
        & $script:engine @script:engineArgs -File $script:scriptPath `
            -SnapshotPath $script:snapshotPath -Execute 2> $err | Out-Null
        $LASTEXITCODE | Should -Be 2
    }

    It 'carries no PowerShell 7 only construct (the scheduled task runs 5.1)' {
        $content = Get-Content -Path $script:scriptPath -Raw
        $content | Should -Not -Match '\?\?'          # null-coalescing (7.0+)
        $content | Should -Not -Match '\?[^?]*:'     # ternary (7.0+)
        $lines = $content -split "`r?`n"
        foreach ($l in $lines) {
            if ($l -match '^\s*\|\s') { throw "leading pipe (rejected by 5.1): $l" }
        }
    }

    It 'is pure ASCII (5.1 decodes a BOM-less file as cp1252)' {
        $bytes = [System.IO.File]::ReadAllBytes($script:scriptPath)
        @($bytes | Where-Object { $_ -gt 127 }).Count | Should -Be 0
    }

    It 'parses under the real Windows PowerShell 5.1 parser when the seat has it' {
        if (-not $script:ps51 -or -not (Test-Path $script:ps51)) {
            Set-ItResult -Skipped -Because 'no powershell.exe on this platform'
        }
        # A child process: the in-process parser would be the host engine (pwsh 7
        # under CI/pester), not the 5.1 grammar the scheduled task runs.
        $code = "`$e = `$null; `$t = `$null; [void][System.Management.Automation.Language.Parser]::ParseFile('$($script:scriptPath)', [ref]`$t, [ref]`$e); if (@(`$e).Count -gt 0) { `$e | ForEach-Object { `$_.Message }; exit 1 }; exit 0"
        $out = & $script:ps51 -NoProfile -ExecutionPolicy Bypass -Command $code 2>&1
        $LASTEXITCODE | Should -Be 0 -Because "5.1 parse errors: $($out -join ' | ')"
    }
}

Describe 'cleanup-orphan-kernels: adoption guard, a client-attached orphan is kept (#5085 R1)' {

    BeforeAll {
        $script:scriptPath = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot 'cleanup-orphan-kernels.ps1'))
        $script:engine = (Get-Process -Id $PID).Path
        $script:engineArgs = @('-NoProfile')
        if ($env:OS -eq 'Windows_NT') {
            $ps51 = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
            if (Test-Path $ps51) { $script:engine = $ps51 }
            $script:engineArgs += @('-ExecutionPolicy', 'Bypass')
        }
        $old = '2026-01-01T00:00:00'

        # Three owner-dead trees: every launcher (199, 229, 249) is gone.
        $table = @(
            # evcxr relay with a client attached on its ZMQ ports, and its worker
            @{ ProcessId = 200; ParentProcessId = 199; Name = 'cmd.exe'; CommandLine = 'cmd /c evcxr_jupyter.exe --control_file a.json'; Created = $old; CommitKB = 2000; WorkingSetBytes = 1000000 }
            @{ ProcessId = 210; ParentProcessId = 200; Name = 'evcxr_jupyter.exe'; CommandLine = 'evcxr_jupyter.exe --control_file a.json'; Created = $old; CommitKB = 2000; WorkingSetBytes = 1000000; ClientConnections = 2 }
            @{ ProcessId = 220; ParentProcessId = 210; Name = 'evcxr_jupyter.exe'; CommandLine = 'evcxr_jupyter.exe --control_file a.json'; Created = $old; CommitKB = 1600000; WorkingSetBytes = 2000000 }
            # .NET shim whose grandchild kernel has a client: the shim is kept too
            @{ ProcessId = 230; ParentProcessId = 229; Name = 'dotnet.exe'; CommandLine = 'dotnet interactive jupyter --default-kernel csharp b.json'; Created = $old; CommitKB = 16000; WorkingSetBytes = 42000000 }
            @{ ProcessId = 240; ParentProcessId = 230; Name = 'dotnet-interactive.exe'; CommandLine = 'dotnet-interactive.exe jupyter --default-kernel csharp b.json'; Created = $old; CommitKB = 228000; WorkingSetBytes = 203000000; ClientConnections = 1 }
            # control: same shape, nobody attached -> debris
            @{ ProcessId = 250; ParentProcessId = 249; Name = 'evcxr_jupyter.exe'; CommandLine = 'evcxr_jupyter.exe --control_file c.json'; Created = $old; CommitKB = 1600000; WorkingSetBytes = 2000000 }
        )
        $snap = Join-Path $TestDrive 'adoption-table.json'
        $table | ConvertTo-Json -Depth 4 | Set-Content -Path $snap -Encoding UTF8
        $stdout = & $script:engine @script:engineArgs -File $script:scriptPath -SnapshotPath $snap -Json 2> (Join-Path $TestDrive 'adoption-err.txt')
        $script:adoptExit = $LASTEXITCODE
        $raw = ($stdout | Where-Object { $_ -is [string] -and $_.Trim().StartsWith('{') } | Select-Object -Last 1)
        $script:adopt = $null
        if ($raw) { $script:adopt = $raw | ConvertFrom-Json }
    }

    It 'runs and reports the adopted kernels' {
        $script:adoptExit | Should -Be 0
        $script:adopt | Should -Not -BeNullOrEmpty
        $script:adopt.kernel_targets | Should -Be 5
        $script:adopt.adopted | Should -Be 4
    }

    It 'reaps only the orphan nobody is attached to' {
        (@($script:adopt.debris | ForEach-Object { $_.pid }) -join ',') | Should -Be '250'
    }

    It 'keeps the worker of an attached relay and the shim above an attached kernel' {
        $pids = @($script:adopt.debris | ForEach-Object { $_.pid })
        $pids | Should -Not -Contain 220
        $pids | Should -Not -Contain 230
    }
}

Describe 'install-orphan-kernel-cleanup-schtask: anti-flash, fail-loud wiring (#5085)' {

    BeforeAll {
        $script:installerPath = Join-Path $PSScriptRoot 'install-orphan-kernel-cleanup-schtask.ps1'
        $script:installerPath = [System.IO.Path]::GetFullPath($script:installerPath)
        if (-not (Test-Path $script:installerPath)) { throw "installer under test not found: $script:installerPath" }

        $script:engine = (Get-Process -Id $PID).Path
        $script:engineArgs = @('-NoProfile')
        $script:ps51 = $null
        if ($env:OS -eq 'Windows_NT') {
            $script:ps51 = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
            if (Test-Path $script:ps51) { $script:engine = $script:ps51 }
            $script:engineArgs += @('-ExecutionPolicy', 'Bypass')
        }

        # A body OUTSIDE any worktree: the installer refuses a worktree body on
        # purpose (its path dies with the PR), so the dry-run tests need a
        # stable copy.
        $script:bodyDir = Join-Path $TestDrive 'body'
        New-Item -ItemType Directory -Path $script:bodyDir -Force | Out-Null
        $script:bodyPath = Join-Path $script:bodyDir 'cleanup-orphan-kernels.ps1'
        Copy-Item -Path (Join-Path $PSScriptRoot 'cleanup-orphan-kernels.ps1') -Destination $script:bodyPath -Force

        $script:launcherDir = Join-Path $TestDrive 'launchers'
        $script:taskName = 'Cleanup-Orphan-Kernels-TEST'

        # The installer documents the pitfalls it avoids ("no -RepetitionDuration",
        # "no maint-scripts"), so a raw-text search would match its own help
        # text. The assertions below look at the CODE only.
        $script:code = (Get-Content -Path $script:installerPath -Raw) `
            -replace '(?s)<#.*?#>', '' `
            -replace '(?m)^[ \t]*#.*$', ''

        function Invoke-Installer {
            param([string[]]$Arguments)
            $all = @('-NoProfile')
            if ($env:OS -eq 'Windows_NT') { $all = @('-NoProfile', '-ExecutionPolicy', 'Bypass') }
            # -File MUST precede the script's own arguments: powershell.exe stops
            # parsing its own parameters at -File, so an unknown parameter placed
            # BEFORE -File (e.g. -DryRun) puts the child in command mode and it
            # answers "Le terme -DryRun n'est pas reconnu" (measured on ai-01,
            # 2026-12-04: the child ran the wrong thing entirely).
            $all += @('-File', $script:installerPath)
            $all += $Arguments
            $out = & $script:engine @all 2>&1 | Out-String
            return [pscustomobject]@{ ExitCode = $LASTEXITCODE; Output = $out }
        }
    }

    It 'registers nothing and writes no launcher in dry-run' {
        $r = Invoke-Installer @(
            '-DryRun', '-TaskName', $script:taskName,
            '-LauncherDir', $script:launcherDir,
            '-ScriptPath', $script:bodyPath
        )
        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match 'DRY-RUN'
        (Test-Path (Join-Path $script:launcherDir "$($script:taskName).vbs")) | Should -BeFalse
        $task = Get-ScheduledTask -TaskName $script:taskName -ErrorAction SilentlyContinue
        $task | Should -BeNullOrEmpty
    }

    It 'routes the action through wscript and never through a hidden console' {
        $r = Invoke-Installer @(
            '-DryRun', '-TaskName', $script:taskName,
            '-LauncherDir', $script:launcherDir,
            '-ScriptPath', $script:bodyPath
        )
        # The launcher generator's own header cites "-WindowStyle Hidden" as the
        # thing it replaces, so the verdict is taken on the COMMAND lines, not
        # on the whole plan.
        $cmdLines = @(($r.Output -split "`r?`n") | Where-Object { $_ -match '^\s*(Commande|Action)\s*:' })
        $cmdLines.Count | Should -Be 2
        ($cmdLines -join "`n") | Should -Match 'wscript\.exe //B //Nologo ".*\.vbs"'
        ($cmdLines -join "`n") | Should -Not -Match 'WindowStyle'
    }

    It 'carries the error-propagation guard in the launcher VBS' {
        $r = Invoke-Installer @(
            '-DryRun', '-TaskName', $script:taskName,
            '-LauncherDir', $script:launcherDir,
            '-ScriptPath', $script:bodyPath
        )
        $r.Output | Should -Match 'On Error Resume Next'
        $r.Output | Should -Match 'WScript\.Quit Err\.Number'
        $r.Output | Should -Match 'WScript\.Quit rc'
    }

    It 'refuses to wire a body that lives in a worktree' {
        $wtDir = Join-Path $TestDrive '.claude\worktrees\wt-test'
        New-Item -ItemType Directory -Path $wtDir -Force | Out-Null
        $wtBody = Join-Path $wtDir 'cleanup-orphan-kernels.ps1'
        Copy-Item -Path $script:bodyPath -Destination $wtBody -Force
        $r = Invoke-Installer @(
            '-DryRun', '-TaskName', $script:taskName,
            '-LauncherDir', $script:launcherDir,
            '-ScriptPath', $wtBody
        )
        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'worktree'
        $task = Get-ScheduledTask -TaskName $script:taskName -ErrorAction SilentlyContinue
        $task | Should -BeNullOrEmpty
    }

    It 'demands exactly one mode' {
        (Invoke-Installer @('-TaskName', $script:taskName)).ExitCode | Should -Be 2
        (Invoke-Installer @('-Install', '-Uninstall', '-TaskName', $script:taskName)).ExitCode | Should -Be 2
    }

    It 'removes nothing in a dry-run uninstall' {
        New-Item -ItemType Directory -Path $script:launcherDir -Force | Out-Null
        $vbs = Join-Path $script:launcherDir "$($script:taskName).vbs"
        Set-Content -Path $vbs -Value "' fake" -Encoding ASCII
        $r = Invoke-Installer @(
            '-DryRun', '-Uninstall', '-TaskName', $script:taskName,
            '-LauncherDir', $script:launcherDir
        )
        $r.ExitCode | Should -Be 0
        (Test-Path $vbs) | Should -BeTrue
    }

    It 'removes the launcher when the task is uninstalled' {
        New-Item -ItemType Directory -Path $script:launcherDir -Force | Out-Null
        $vbs = Join-Path $script:launcherDir "$($script:taskName).vbs"
        Set-Content -Path $vbs -Value "' fake" -Encoding ASCII
        $r = Invoke-Installer @(
            '-Uninstall', '-TaskName', $script:taskName,
            '-LauncherDir', $script:launcherDir
        )
        $r.ExitCode | Should -Be 0
        (Test-Path $vbs) | Should -BeFalse
    }

    It 'declares an indefinite repetition and never a -RepetitionDuration' {
        # -RepetitionDuration leaves a 1-day default under 5.1, which silently
        # stops the hourly repeat after one day (#967). The repetition must be
        # built with an explicit null Duration.
        $astErr = $null
        $astTokens = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseFile(
            $script:installerPath, [ref]$astTokens, [ref]$astErr)
        @($astErr).Count | Should -Be 0
        $cmd = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $true)
        $triggers = @($cmd | Where-Object { $_.GetCommandName() -eq 'New-ScheduledTaskTrigger' })
        $triggers.Count | Should -BeGreaterThan 0
        foreach ($t in $triggers) {
            $params = @($t.CommandElements | Where-Object {
                $_ -is [System.Management.Automation.Language.CommandParameterAst] } |
                ForEach-Object { $_.ParameterName })
            $params | Should -Not -Contain 'RepetitionDuration'
        }
        $content = $script:code
        $content | Should -Not -Match '-RepetitionDuration'
        $content | Should -Match 'Repetition\.Duration\s*=\s*\$null'
    }

    It 'registers with -ErrorAction Stop and reads the task back' {
        $content = $script:code
        $content | Should -Match 'Register-ScheduledTask'
        $content | Should -Match '-ErrorAction\s+Stop'
        # #3711: the readback must exist and must run before any success line.
        $content | Should -Match 'Get-ScheduledTask -TaskName \$TaskName -ErrorAction SilentlyContinue'
        $content | Should -Match 'ABSENTE apres l''enregistrement'
        $content | Should -Match 'n''a PAS atterri'
    }

    It 'never writes into the staging of another lane' {
        # maint-scripts\ is the Maintenance lane's staging: copying the sweep
        # there from this lane is a cross-lane infra gesture the fleet rules
        # refuse. The body stays in the repository.
        $content = $script:code
        $content | Should -Not -Match 'maint-scripts'
    }

    It 'is pure ASCII and parses under the real 5.1 parser' {
        $bytes = [System.IO.File]::ReadAllBytes($script:installerPath)
        @($bytes | Where-Object { $_ -gt 127 }).Count | Should -Be 0
        $bytes[0] | Should -Not -Be 0xEF
        if (-not $script:ps51 -or -not (Test-Path $script:ps51)) {
            Set-ItResult -Skipped -Because 'no powershell.exe on this platform'
        }
        $code = "`$e = `$null; `$t = `$null; [void][System.Management.Automation.Language.Parser]::ParseFile('$($script:installerPath)', [ref]`$t, [ref]`$e); if (@(`$e).Count -gt 0) { `$e | ForEach-Object { `$_.Message }; exit 1 }; exit 0"
        $out = & $script:ps51 -NoProfile -ExecutionPolicy Bypass -Command $code 2>&1
        $LASTEXITCODE | Should -Be 0 -Because "5.1 parse errors: $($out -join ' | ')"
    }

    It 'resolves its own body path even when $PSScriptRoot is empty in a param default' {
        # Under Windows PowerShell 5.1, $PSScriptRoot is EMPTY inside a param()
        # default of a [CmdletBinding()] script launched with -File. The
        # installer therefore resolves the body path in the BODY, and this test
        # pins that the resolution happens after the param block.
        $content = $script:code
        $content | Should -Not -Match "\[string\]\`$ScriptPath\s*=\s*\(Join-Path \`$PSScriptRoot"
        $content | Should -Match "if \(-not \`$ScriptPath\)"
    }
}
