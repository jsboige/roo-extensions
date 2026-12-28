#Requires -Modules @{ ModuleName='Pester'; ModuleVersion='5.0.0' }
# #4343 option (b): lanes restarted after a reboot (scripts/dashboard-scheduler/boot-cycle.ps1).

BeforeAll {
    $script:RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
    $script:Scripts = Join-Path $script:RepoRoot 'scripts/dashboard-scheduler'
    . (Join-Path $script:Scripts 'boot-cycle.ps1')

    # Host functions the library expects from the listener.
    function Write-Log { param($Level, $Message) $script:Log += "[$Level] $Message" }
    function Read-DashboardMessages { param($ws) @() }
    function Resolve-WorkspacePath { param($ws) "C:\trees\$ws" }
    function Test-CooldownOk { param($ws) $true }
    function Set-LastSpawn { param($ws) }
    function Start-WakeWorker { param($HostExecutable, $ScriptPath, $ScriptArguments) }
    function Write-MachineDashboardMessage { param($File, $Machine, $Content) }

    function New-Turn {
        param($Root, $Cwd, [datetime]$At, [string]$Entrypoint = 'claude-vscode', [string]$Type = 'user')
        $dir = Join-Path $Root ([guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        $line = @{ type = $Type; cwd = $Cwd; entrypoint = $Entrypoint; timestamp = $At.ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'") } |
            ConvertTo-Json -Compress
        [System.IO.File]::WriteAllText((Join-Path $dir 'abcdef12-0000.jsonl'), $line + "`n")
    }

    function New-Config {
        param($Path, [hashtable]$Extra = @{}, $Lanes = @(@{ workspace = 'alpha'; prompt = 'go' }, @{ workspace = 'beta'; prompt = 'go' }))
        $cfg = @{ lanes = $Lanes } + $Extra
        [System.IO.File]::WriteAllText($Path, ($cfg | ConvertTo-Json -Depth 4))
    }
}

Describe 'Boot cycle configuration and state' {
    BeforeEach { $script:Log = @(); $cfgPath = Join-Path $TestDrive "$([guid]::NewGuid()).json" }

    It 'is off without a config file or when disabled' {
        Read-BootCycleConfig $cfgPath | Should -BeNullOrEmpty
        New-Config $cfgPath @{ enabled = $false }
        Read-BootCycleConfig $cfgPath | Should -BeNullOrEmpty
    }

    It 'applies defaults and drops a lane without a prompt' {
        New-Config $cfgPath -Lanes @(@{ workspace = 'alpha'; prompt = 'go' }, @{ workspace = 'beta' })
        $cfg = Read-BootCycleConfig $cfgPath
        $cfg.Lanes.Count | Should -Be 1
        $cfg.GraceMinutes | Should -Be 30
        $cfg.MaxHours | Should -Be 24
        $cfg.Lanes[0].CadenceHours | Should -Be 5
        $cfg.Lanes[0].TimeoutMinutes | Should -Be 45
        $cfg.DryRun | Should -BeFalse
    }

    It 'keeps the state of this boot and discards the state of another one' {
        $boot = [DateTime]::UtcNow.AddHours(-2)
        $path = Join-Path $TestDrive 'state.json'
        $saved = @{ boot = (ConvertTo-UnixSeconds $boot); infoPosted = $true; lanes = @{ alpha = @{ lastStart = 5; runs = 1; yielded = 'x' } } }
        [System.IO.File]::WriteAllText($path, ($saved | ConvertTo-Json -Depth 4))
        (Read-BootCycleState $path $boot).lanes['alpha'].yielded | Should -Be 'x'
        $next = Read-BootCycleState $path $boot.AddHours(1)
        $next.lanes.Count | Should -Be 0
        $next.infoPosted | Should -BeFalse
    }
}

Describe 'Live session signals' {
    BeforeEach {
        $script:Log = @()
        $boot = [DateTime]::UtcNow.AddHours(-1)
        $root = Join-Path $TestDrive ([guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $root | Out-Null
    }

    It 'sees an interactive turn taken since boot' {
        New-Turn $root 'D:\Dev\alpha' ([DateTime]::UtcNow.AddMinutes(-5))
        Get-LaneTranscriptSignal 'alpha' $boot $root | Should -BeLike 'session abcdef12 (claude-vscode)'
    }

    It 'ignores <Case>' -ForEach @(
        @{ Case = 'a headless session'; Cwd = 'D:\Dev\alpha'; Entry = 'sdk-cli'; Type = 'user'; Minutes = -5 }
        @{ Case = 'a turn taken before boot'; Cwd = 'D:\Dev\alpha'; Entry = 'claude-vscode'; Type = 'user'; Minutes = -90 }
        @{ Case = 'another workspace'; Cwd = 'D:\Dev\alpha-2'; Entry = 'claude-vscode'; Type = 'user'; Minutes = -5 }
        @{ Case = 'a metadata line written on window restore'; Cwd = 'D:\Dev\alpha'; Entry = 'claude-vscode'; Type = 'system'; Minutes = -5 }
    ) {
        New-Turn $root $Cwd ([DateTime]::UtcNow.AddMinutes($Minutes)) $Entry $Type
        Get-LaneTranscriptSignal 'alpha' $boot $root | Should -BeNullOrEmpty
    }

    It 'warns once about a transcript without cwd in its first 40 lines' {
        $dir = Join-Path $root ([guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $dir | Out-Null
        $at = [DateTime]::UtcNow.AddMinutes(-5).ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'")
        [System.IO.File]::WriteAllText((Join-Path $dir 'abcdef12-0000.jsonl'), '{"type":"user","entrypoint":"claude-vscode","timestamp":"' + $at + '"}' + "`n")
        Get-LaneTranscriptSignal 'alpha' $boot $root | Should -BeNullOrEmpty
        Get-LaneTranscriptSignal 'alpha' $boot $root | Should -BeNullOrEmpty
        @($script:Log | Where-Object { $_ -match 'no cwd' }).Count | Should -Be 1
    }

    It 'sees a [REPRISE] header posted by this lane since boot, and only that' {
        $mk = { param($Content, $Machine = 'me', $Minutes = -5)
            [pscustomobject]@{ content = $Content; timestamp = [DateTime]::UtcNow.AddMinutes($Minutes).ToString('o')
                author = [pscustomobject]@{ machineId = $Machine; workspace = 'alpha' } } }
        Get-LaneRepriseSignal 'alpha' $boot @(& $mk "## [REPRISE] session=1234") 'me' | Should -BeLike '`[REPRISE`] at *'
        Get-LaneRepriseSignal 'alpha' $boot @(& $mk "**[REPRISE]** session=1234") 'me' | Should -Not -BeNullOrEmpty
        Get-LaneRepriseSignal 'alpha' $boot @(& $mk 'the listener yields when a session posts [REPRISE]') 'me' | Should -BeNullOrEmpty
        Get-LaneRepriseSignal 'alpha' $boot @(& $mk '[REPRISE]' 'other') 'me' | Should -BeNullOrEmpty
        Get-LaneRepriseSignal 'alpha' $boot @(& $mk '[REPRISE]' 'me' -90) 'me' | Should -BeNullOrEmpty
    }
}

Describe 'Boot cycle tick' {
    BeforeEach {
        $script:Log = @()
        $script:Started = @()
        $script:Notices = @()
        $script:ActiveWake = $null
        $script:Boot = [DateTime]::UtcNow.AddHours(-1)
        $lockDir = Join-Path $TestDrive ([guid]::NewGuid().ToString('N'))
        $projects = Join-Path $lockDir 'projects'
        New-Item -ItemType Directory -Path $projects -Force | Out-Null
        $cfgPath = Join-Path $lockDir 'boot-cycle.json'
        New-Config $cfgPath
        Mock Get-BootTimeUtc { $script:Boot }
        Mock Start-WakeWorker { param($HostExecutable, $ScriptPath, $ScriptArguments) $script:Started += , $ScriptArguments; @{ fake = $true } }
        Mock Write-MachineDashboardMessage { param($File, $Machine, $Content) $script:Notices += $Content }
        $init = @{ ConfigPath = $cfgPath; LockDir = $lockDir; SpawnScript = 'spawn.ps1'; McpConfig = 'mcp.json'; Machine = 'me'; ProjectsRoot = $projects }
        Initialize-BootCycle @init
    }

    It 'waits for the grace delay' {
        Invoke-BootCycleTick $script:Boot.AddMinutes(29)
        $script:Started.Count | Should -Be 0
    }

    It 'runs one cycle at a time, then again at the lane cadence' {
        Invoke-BootCycleTick $script:Boot.AddMinutes(31)
        $script:Started.Count | Should -Be 1
        $script:Started[0] | Should -Contain 'alpha'
        $script:Started[0] | Should -Contain '-BootCycle'
        $script:Started[0] | Should -Contain (Join-Path $lockDir 'boot-cycle.stop')
        $script:ActiveWake.Kind | Should -Be 'boot'

        Invoke-BootCycleTick $script:Boot.AddMinutes(32)
        $script:Started.Count | Should -Be 1

        $script:ActiveWake = $null
        Invoke-BootCycleTick $script:Boot.AddMinutes(33)
        $script:Started[1] | Should -Contain 'beta'

        $script:ActiveWake = $null
        Invoke-BootCycleTick $script:Boot.AddHours(2)
        $script:Started.Count | Should -Be 2
        Invoke-BootCycleTick $script:Boot.AddMinutes(31 + 300)
        $script:Started[2] | Should -Contain 'alpha'
        $script:Notices.Count | Should -Be 1
        $script:Notices[0] | Should -Match 'alpha : premier cycle'
    }

    It 'signals only the active boot worker and yields its lane when a session returns' {
        Invoke-BootCycleTick $script:Boot.AddMinutes(31)
        $stop = $script:ActiveWake.LaneStopFile
        $script:Started[0] | Should -Contain $stop
        New-Turn $projects 'D:\Dev\alpha' ([DateTime]::UtcNow.AddMinutes(-5))
        Invoke-BootCycleTick $script:Boot.AddMinutes(32)
        $stop | Should -Exist
        (Join-Path $lockDir 'boot-cycle.stop') | Should -Not -Exist
        $script:ActiveWake.YieldRequested | Should -BeTrue
        (Get-BootCycleLaneState 'alpha').yielded | Should -Match 'session abcdef12'
        $script:ActiveWake = $null
        Invoke-BootCycleTick $script:Boot.AddMinutes(33)
        $script:Started[1] | Should -Contain 'beta'
    }

    It 'leaves a lane held by a live session, also after a listener restart' {
        New-Turn $projects 'D:\Dev\alpha' ([DateTime]::UtcNow.AddMinutes(-5))
        Invoke-BootCycleTick $script:Boot.AddMinutes(31)
        $script:Started[0] | Should -Contain 'beta'
        $script:Notices[0] | Should -Match 'alpha : rien à faire \(session abcdef12'

        Get-ChildItem $projects -Recurse -File | Remove-Item
        $script:ActiveWake = $null
        Initialize-BootCycle @init
        Invoke-BootCycleTick $script:Boot.AddHours(6)
        $script:Started[1] | Should -Contain 'beta'
    }

    It 'starts nothing while the stop file exists' {
        New-Item -ItemType File -Path (Join-Path $lockDir 'boot-cycle.stop') | Out-Null
        Invoke-BootCycleTick $script:Boot.AddMinutes(31)
        $script:Started.Count | Should -Be 0
    }

    It 'starts nothing after the maximum duration' {
        Invoke-BootCycleTick $script:Boot.AddHours(24)
        $script:Started.Count | Should -Be 0
    }

    It 'only logs in dry run: no worker, no notice, no state file' {
        Initialize-BootCycle @init -DryRun
        Invoke-BootCycleTick $script:Boot.AddMinutes(31)
        $script:Started.Count | Should -Be 0
        $script:Notices.Count | Should -Be 0
        Join-Path $lockDir 'boot-cycle-state.json' | Should -Not -Exist
        ($script:Log -join "`n") | Should -Match 'DRYRUN.*Would start cycle 1'
    }
}

Describe 'Listener completion of a boot cycle' {
    BeforeAll {
        $tokens = $null; $errors = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $script:Scripts 'dashboard-listener.ps1'), [ref]$tokens, [ref]$errors)
        $node = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Receive-WakeCompletion' }, $true)
        Invoke-Expression $node.Extent.Text
        function Set-LastAck { param($Workspace, $Timestamp) $script:Ack = $Timestamp }
    }

    It 'frees the slot without acknowledging or re-reading anything' {
        $script:Log = @(); $script:Ack = 'untouched'; $pending = @{}; $Once = $false; $DebounceSeconds = 10
        $job = Start-Job { [pscustomobject]@{ WakeWorkerExitCode = 0 } }
        $job | Wait-Job -Timeout 20 | Out-Null
        $script:ActiveWake = @{ Kind = 'boot'; Job = $job; Workspace = 'alpha'; Timestamp = $null; IsVibe = $false; Remaining = 0; ExitCode = $null }
        Receive-WakeCompletion
        $script:ActiveWake | Should -BeNullOrEmpty
        $script:Ack | Should -Be 'untouched'
        $pending.Count | Should -Be 0
    }
}

Describe 'spawn-claude.ps1 against a fake claude' -Skip:($env:OS -ne 'Windows_NT') {
    BeforeAll {
        # Isolated copy: the script derives its repo root (locks, .env pre-flight) from its own path.
        $script:Tree = Join-Path $TestDrive 'tree'
        foreach ($d in 'scripts/dashboard-scheduler', 'scripts/common', 'mcps/internal/servers/roo-state-manager', 'bin', 'home') {
            New-Item -ItemType Directory -Path (Join-Path $script:Tree $d) -Force | Out-Null
        }
        Copy-Item (Join-Path $script:Scripts 'spawn-claude.ps1') (Join-Path $script:Tree 'scripts/dashboard-scheduler')
        Copy-Item (Join-Path $script:RepoRoot 'scripts/common/path-guards.ps1') (Join-Path $script:Tree 'scripts/common')
        'X=1' | Set-Content (Join-Path $script:Tree 'mcps/internal/servers/roo-state-manager/.env')
        '{"mcpServers":{}}' | Set-Content (Join-Path $script:Tree 'mcp.json')

        function Invoke-Spawn {
            param([string]$FakeBody, [string[]]$Extra = @())
            $bin = Join-Path $script:Tree 'bin'
            Set-Content (Join-Path $bin 'claude.cmd') -Value "@echo off`r`necho %* > `"%~dp0args.txt`"`r`n$FakeBody"
            $payload = Join-Path $script:Tree 'payload.json'
            '{"timestamp":"2026-01-01T00:00:00Z","author":{"machineId":"me","workspace":"listener"},"content":"LANE-PROMPT"}' | Set-Content $payload
            $saved = $env:PATH, $env:USERPROFILE
            try {
                $env:PATH = "$bin;$env:PATH"; $env:USERPROFILE = Join-Path $script:Tree 'home'
                $out = & (Get-Process -Id $PID).Path -NoProfile -File (Join-Path $script:Tree 'scripts/dashboard-scheduler/spawn-claude.ps1') `
                    -Workspace alpha -WorkspacePath $script:Tree -McpConfig (Join-Path $script:Tree 'mcp.json') -MessagePayloadFile $payload @Extra 2>&1
                $code = $LASTEXITCODE
            } finally { $env:PATH, $env:USERPROFILE = $saved }
            [pscustomobject]@{ Code = $code; Out = ($out -join "`n"); Args = Get-Content (Join-Path $bin 'args.txt') -Raw }
        }
        $script:ReadStdin = "findstr /R `"^`" > `"%~dp0stdin.txt`""
    }

    It 'sends the lane prompt with the cron tools disallowed for a boot cycle' {
        $r = Invoke-Spawn $script:ReadStdin @('-BootCycle')
        $r.Code | Should -Be 0 -Because $r.Out
        $r.Args | Should -Match '--disallowedTools\s+"?CronCreate,CronDelete,ScheduleWakeup'
        $prompt = Get-Content (Join-Path $script:Tree 'bin/stdin.txt') -Raw
        $prompt | Should -Match 'LANE-PROMPT'
        $prompt | Should -Match 'UN cycle'
        $prompt | Should -Not -Match 'WAKE-CLAUDE'
    }

    It 'leaves the wake path unchanged' {
        $r = Invoke-Spawn $script:ReadStdin
        $r.Code | Should -Be 0 -Because $r.Out
        $r.Args | Should -Not -Match 'disallowedTools'
        (Get-Content (Join-Path $script:Tree 'bin/stdin.txt') -Raw) | Should -Match 'WAKE-CLAUDE'
    }

    It 'kills the session when its lane stop file appears' {
        $stop = Join-Path $script:Tree 'lane.stop'
        New-Item -ItemType File -Path $stop -Force | Out-Null
        $clock = [System.Diagnostics.Stopwatch]::StartNew()
        $r = Invoke-Spawn 'ping -n 60 127.0.0.1 > nul' @('-BootCycle', '-LaneStopFile', $stop)
        $r.Code | Should -Be 130 -Because $r.Out
        $clock.Elapsed.TotalSeconds | Should -BeLessThan 40
    }

    It 'kills the session when the stop file appears' {
        $stop = Join-Path $script:Tree 'boot-cycle.stop'
        New-Item -ItemType File -Path $stop -Force | Out-Null
        $clock = [System.Diagnostics.Stopwatch]::StartNew()
        $r = Invoke-Spawn 'ping -n 60 127.0.0.1 > nul' @('-BootCycle', '-StopFile', $stop)
        $r.Code | Should -Be 130 -Because $r.Out
        $clock.Elapsed.TotalSeconds | Should -BeLessThan 40
    }

    It 'stops a running worker when the lane stop file appears' {
        $ready = Join-Path $script:Tree 'bin/dynamic-ready'
        $stop = Join-Path $script:Tree 'dynamic.stop'
        $childScript = Join-Path $script:Tree 'bin/dynamic-child.ps1'
        [System.IO.File]::WriteAllText($childScript, '[System.IO.File]::WriteAllText((Join-Path $PSScriptRoot "dynamic-ready"), "$PID"); Start-Sleep -Seconds 60')
        $signal = Start-Job -ArgumentList $ready, $stop -ScriptBlock {
            param($Ready, $Stop)
            $clock = [Diagnostics.Stopwatch]::StartNew()
            while (-not (Test-Path -LiteralPath $Ready)) {
                if ($clock.Elapsed.TotalSeconds -gt 20) { throw 'Worker did not start' }
                Start-Sleep -Milliseconds 100
            }
            [System.IO.File]::WriteAllText($Stop, 'yield')
        }
        try {
            $r = Invoke-Spawn 'powershell.exe -NoProfile -File "%~dp0dynamic-child.ps1"' @('-BootCycle', '-LaneStopFile', $stop, '-TimeoutMinutes', '1')
            $signal | Wait-Job -Timeout 25 | Out-Null
            $signal.State | Should -Be 'Completed'
            $r.Code | Should -Be 130 -Because $r.Out
            $childId = [int](Get-Content -LiteralPath $ready -Raw)
            Get-Process -Id $childId -ErrorAction SilentlyContinue | Should -BeNullOrEmpty
        } finally {
            Remove-Job $signal -Force -ErrorAction SilentlyContinue
        }
    }

    It 'retains a non-expiring lock when tree termination cannot be confirmed' {
        # Inject failure only in the isolated script copy; never replace the system taskkill.
        $spawn = Join-Path $script:Tree 'scripts/dashboard-scheduler/spawn-claude.ps1'
        $original = [System.IO.File]::ReadAllText($spawn)
        $injected = $original.Replace('$proc.Kill($true)', "throw 'injected kill failure'").Replace(
            '& taskkill.exe /PID $proc.Id /T /F 2>&1 | Out-Null', '$global:LASTEXITCODE = 1')
        $injected | Should -Not -Be $original
        $stop = Join-Path $script:Tree 'failure.stop'
        $locks = Join-Path $script:Tree 'failure-locks'
        New-Item -ItemType File -Path $stop -Force | Out-Null
        try {
            [System.IO.File]::WriteAllText($spawn, $injected, [System.Text.UTF8Encoding]::new($true))
            $r = Invoke-Spawn 'ping -n 5 127.0.0.1 > nul' @('-BootCycle', '-LaneStopFile', $stop, '-LockDir', $locks)
            $r.Code | Should -Be 125 -Because $r.Out
            $lock = Join-Path $locks 'spawn-alpha.lock'
            Get-Content $lock -Raw | Should -Match '^UNCONFIRMED\|'
            (Get-Item $lock).LastWriteTime = (Get-Date).AddDays(-1)
            $again = Invoke-Spawn 'exit /b 0' @('-LockDir', $locks, '-TimeoutMinutes', '1')
            $again.Code | Should -Be 10 -Because $again.Out
            Get-Content $lock -Raw | Should -Match '^UNCONFIRMED\|'
        } finally {
            [System.IO.File]::WriteAllText($spawn, $original)
        }
    }

    It 'retains the lock if checking the output streams throws' {
        $spawn = Join-Path $script:Tree 'scripts/dashboard-scheduler/spawn-claude.ps1'
        $original = [System.IO.File]::ReadAllText($spawn)
        $needle = '[System.Threading.Tasks.Task]::WaitAll([System.Threading.Tasks.Task[]]@($stdoutTask, $stderrTask), 10000)'
        $injected = $original.Replace($needle, '$(throw "injected stream failure")')
        $injected | Should -Not -Be $original
        $stop = Join-Path $script:Tree 'stream-failure.stop'
        $locks = Join-Path $script:Tree 'stream-failure-locks'
        New-Item -ItemType File -Path $stop -Force | Out-Null
        try {
            [System.IO.File]::WriteAllText($spawn, $injected, [System.Text.UTF8Encoding]::new($true))
            $r = Invoke-Spawn 'ping -n 5 127.0.0.1 > nul' @('-BootCycle', '-LaneStopFile', $stop, '-LockDir', $locks)
            $r.Code | Should -Be 125 -Because $r.Out
            Get-Content (Join-Path $locks 'spawn-alpha.lock') -Raw | Should -Match '^UNCONFIRMED\|'
        } finally {
            [System.IO.File]::WriteAllText($spawn, $original)
        }
    }

    It 'releases the lock when the worker already exited and its streams are closed' {
        $spawn = Join-Path $script:Tree 'scripts/dashboard-scheduler/spawn-claude.ps1'
        $original = [System.IO.File]::ReadAllText($spawn)
        # Force the stop/exit race in the isolated copy: the worker exits during this wait.
        $injected = $original.Replace('if ($proc.HasExited) {', 'if ($true) {')
        $injected | Should -Not -Be $original
        $stop = Join-Path $script:Tree 'natural-exit.stop'
        $locks = Join-Path $script:Tree 'natural-exit-locks'
        New-Item -ItemType File -Path $stop -Force | Out-Null
        try {
            [System.IO.File]::WriteAllText($spawn, $injected, [System.Text.UTF8Encoding]::new($true))
            $r = Invoke-Spawn 'ping -n 5 127.0.0.1 > nul' @('-BootCycle', '-LaneStopFile', $stop, '-LockDir', $locks)
            $r.Code | Should -Be 130 -Because $r.Out
            Join-Path $locks 'spawn-alpha.lock' | Should -Not -Exist
        } finally {
            [System.IO.File]::WriteAllText($spawn, $original)
        }
    }
}

Describe 'Listener wiring (real script, dry run)' -Skip:($env:OS -ne 'Windows_NT') {
    It 'evaluates the boot cycle on a -Once -DryRun pass' {
        $tree = Join-Path $TestDrive 'live'
        foreach ($d in 'shared/dashboards', 'locks', 'home', 'lane') { New-Item -ItemType Directory -Path (Join-Path $tree $d) -Force | Out-Null }
        New-Config (Join-Path $tree 'boot.json') @{ graceMinutes = 0; maxHours = 1000000 } -Lanes @(@{ workspace = 'boot-probe'; prompt = 'go' })
        @{ 'boot-probe' = (Join-Path $tree 'lane') } | ConvertTo-Json | Set-Content (Join-Path $tree 'paths.json')
        $saved = $env:USERPROFILE
        try {
            $env:USERPROFILE = Join-Path $tree 'home'
            $out = & (Get-Process -Id $PID).Path -NoProfile -File (Join-Path $script:Scripts 'dashboard-listener.ps1') `
                -DryRun -Once -Workspaces 'boot-probe' -SharedPath (Join-Path $tree 'shared') -LockDir (Join-Path $tree 'locks') `
                -WorkspacePathsFile (Join-Path $tree 'paths.json') -BootCycleConfig (Join-Path $tree 'boot.json') `
                -InstanceSuffix "-test$PID" 2>&1
            $code = $LASTEXITCODE
        } finally { $env:USERPROFILE = $saved }
        $text = $out -join "`n"
        $code | Should -Be 0 -Because $text
        $text | Should -Match '\[boot-cycle\] \[boot-probe\] Would start cycle 1'
        Join-Path $tree 'locks/boot-cycle-state.json' | Should -Not -Exist
    }
}
