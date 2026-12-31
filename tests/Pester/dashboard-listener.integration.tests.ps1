<#
.SYNOPSIS
    Integration tests for dashboard-listener.ps1 end-to-end flow (#2048 Subtask D).

.DESCRIPTION
    Tests the full pipeline: dashboard file change → tag detection → workspace path
    resolution → spawn invocation with correct WorkingDirectory.

    Uses a mock spawn-claude.ps1 that captures its arguments to a capture file,
    then verifies the correct path was passed at each resolution level.

    Run: Invoke-Pester tests/Pester/dashboard-listener.integration.tests.ps1 -Output Detailed
#>

BeforeAll {
    $testRoot = Join-Path $env:TEMP "dashboard-listener-tests-$(Get-Random)"
    New-Item -ItemType Directory -Path $testRoot -Force | Out-Null

    # Directories
    $sharedPath = Join-Path $testRoot ".shared-state"
    $dashboardsDir = Join-Path $sharedPath "dashboards"
    $lockDir = Join-Path $testRoot "locks"
    $wsDir = Join-Path $testRoot "workspaces"
    New-Item -ItemType Directory -Path $dashboardsDir -Force | Out-Null
    New-Item -ItemType Directory -Path $lockDir -Force | Out-Null
    New-Item -ItemType Directory -Path $wsDir -Force | Out-Null

    # These fixtures live in files, not in the live PostgreSQL journal. A failing
    # node stub makes the listener use its documented file fallback, even when
    # the RSM submodule and its live database are available on the test host.
    $originalPath = $env:PATH
    $nodeStubDir = Join-Path $testRoot 'node-stub'
    New-Item -ItemType Directory -Path $nodeStubDir -Force | Out-Null
    [System.IO.File]::WriteAllText((Join-Path $nodeStubDir 'node.cmd'), "@exit /b 1`r`n", [System.Text.UTF8Encoding]::new($false))
    $env:PATH = "$nodeStubDir;$originalPath"
    $selectedNode = Get-Command node -ErrorAction SilentlyContinue
    if ($null -eq $selectedNode -or $selectedNode.Source -ne (Join-Path $nodeStubDir 'node.cmd')) {
        $env:PATH = $originalPath
        throw 'Node stub was not selected'
    }

    # Create real workspace directories for path resolution
    $testWorkspaceDir = Join-Path $wsDir "test-ws"
    New-Item -ItemType Directory -Path $testWorkspaceDir -Force | Out-Null
    $repoRootSim = Join-Path $wsDir "roo-extensions"
    New-Item -ItemType Directory -Path $repoRootSim -Force | Out-Null

    # Capture file for mock spawn arguments
    $captureFile = Join-Path $testRoot "spawn-capture.txt"

    # Mock spawn script — writes all arguments to a capture file
    $mockSpawn = Join-Path $testRoot "spawn-claude.ps1"
    $mockSpawnContent = @'
param(
    [string]$Workspace,
    [string]$Since,
    [string]$McpConfig,
    [string]$WorkspacePath
)
$captureFile = $env:MOCK_SPAWN_CAPTURE
"$Workspace|$Since|$WorkspacePath" | Set-Content -Path $captureFile -Encoding UTF8
exit 0
'@
    [System.IO.File]::WriteAllText($mockSpawn, $mockSpawnContent, [System.Text.UTF8Encoding]::new($false))

    # Script under test
    $listenerScript = Join-Path $PSScriptRoot "..\..\scripts\dashboard-scheduler\dashboard-listener.ps1"
    $listenerScript = (Resolve-Path $listenerScript -ErrorAction SilentlyContinue).Path
    if (-not $listenerScript) {
        $listenerScript = Join-Path $PSScriptRoot "..\..\..\scripts\dashboard-scheduler\dashboard-listener.ps1"
        $listenerScript = (Resolve-Path $listenerScript).Path
    }

    # #5907: the listener takes a single-instance kernel mutex named
    # "RooSync-DashboardListener<suffix>". The suite ran without a suffix, so a
    # LIVE listener on the seat made every child exit 75 ("Another
    # dashboard-listener instance is already active") and all nine tests failed
    # on po-2028 while reading nothing of the code under test. The listener
    # exposes -InstanceSuffix precisely for this isolation (#3277 fix 1); the
    # suite now uses a per-run suffix, so the tests exercise the listener
    # whether or not the seat runs a production listener.
    # #5907: Pester 6 gives the file-level BeforeAll its own script scope, so a
    # "$script:" prefixed variable set here is NOT the one the Its read. These
    # stay unqualified, like $testRoot / $mockSpawn above.
    $instanceSuffix = "-it-" + ([guid]::NewGuid().ToString('N').Substring(0, 8))

    # The listener child runs under the SAME engine as the test: the fleet runs
    # the listener with powershell.exe 5.1, so the 5.1 pass must exercise 5.1.
    $engineExe = if ($PSVersionTable.PSEdition -eq 'Core') {
        Join-Path $PSHOME 'pwsh.exe'
    } else {
        Join-Path $PSHOME 'powershell.exe'
    }
    $engineArgs = @('-NoProfile')
    if ($PSVersionTable.PSEdition -ne 'Core') {
        $engineArgs += @('-ExecutionPolicy', 'Bypass')
    }

    # Helper: every test starts with no trace of the previous one (#5907).
    # The listener stores the timestamp of the last message it read, to the second,
    # and skips anything that is not newer. All the tests share one lock directory
    # and most share one workspace name: when two of them ran within one second, the
    # message of the second test was already acknowledged and was never read.
    function Reset-ListenerState {
        Get-ChildItem -Path $lockDir -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -like 'watcher-*.lastack' -or $_.Name -like 'listener-*.lastrun' } |
            Remove-Item -Force
    }

    # Helper: create a dashboard file with an actionable message
    function New-TestDashboard {
        param([string]$Workspace, [string]$Tag = "WAKE-CLAUDE", [string]$Timestamp)
        if (-not $Timestamp) {
            $Timestamp = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
        }
        $content = @"
# Dashboard workspace-$Workspace

## Status
OK

## Intercom (1 messages)

### [$Timestamp] myia-ai-01|roo-extensions

## [$Tag] Test message for $Workspace
Please act on this.
"@
        $file = Join-Path $dashboardsDir "workspace-$Workspace.md"
        [System.IO.File]::WriteAllText($file, $content, [System.Text.UTF8Encoding]::new($false))
        return $file
    }

    # Helper: run listener in -Once -DryRun mode and capture output
    function Invoke-ListenerOnce {
        param(
            [string]$WorkspaceList,
            [string]$PathsFile = "",
            [string]$EnvPaths = "",
            [string]$McpConfigPath = "",
            [switch]$RealSpawn
        )
        if (Test-Path $captureFile) { Remove-Item $captureFile -Force -ErrorAction SilentlyContinue }

        $env:MOCK_SPAWN_CAPTURE = $captureFile
        $env:DASHBOARD_WATCHER_WORKSPACE_PATHS = $envPaths
        $env:ROOSYNC_SHARED_PATH = $sharedPath

        $args = @(
            "-Workspaces", $WorkspaceList,
            "-SharedPath", $sharedPath,
            "-LockDir", $lockDir,
            "-SpawnScript", $mockSpawn,
            "-WorkspacePathsFile", $PathsFile,
            "-InstanceSuffix", $instanceSuffix,
            "-DebounceSeconds", "0",
            "-CooldownMinutes", "0",
            "-Once"
        )
        if (-not $RealSpawn) {
            $args += "-DryRun"
        }
        if (-not [string]::IsNullOrEmpty($McpConfigPath)) {
            $args += @("-McpConfig", $McpConfigPath)
        }

        $output = & $engineExe @engineArgs -File $listenerScript @args 2>&1
        $outputText = $output -join "`n"

        $captured = $null
        if (Test-Path $captureFile) {
            $captured = Get-Content $captureFile -Raw -ErrorAction SilentlyContinue
        }

        # Clean env
        $env:DASHBOARD_WATCHER_WORKSPACE_PATHS = $null

        return @{ Output = $outputText; Captured = $captured }
    }
}

AfterAll {
    $env:PATH = $originalPath
    if (Test-Path $testRoot) {
        Remove-Item $testRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}

# ============================================================
# Test Suite: End-to-end integration (Subtask D)
# ============================================================

Describe "Dashboard Listener - Integration: workspace path resolution" {
    BeforeEach { Reset-ListenerState }

    Context "Level 1: WorkspacePathsFile override" {
        It "Uses file map path when workspace-paths.json has an entry" {
            $ws = "test-ws"
            $pathsFile = Join-Path $testRoot "workspace-paths.json"
            $pathsJson = @{ $ws = $testWorkspaceDir } | ConvertTo-Json
            [System.IO.File]::WriteAllText($pathsFile, $pathsJson, [System.Text.UTF8Encoding]::new($false))

            New-TestDashboard -Workspace $ws

            $result = Invoke-ListenerOnce -WorkspaceList $ws -PathsFile $pathsFile

            $result.Output | Should -Match "resolved to.*$([regex]::Escape($testWorkspaceDir))"
        }
    }

    Context "Level 2: Environment variable map" {
        It "Uses env var path when DASHBOARD_WATCHER_WORKSPACE_PATHS is set" {
            $ws = "test-ws"
            # No paths file (or empty)
            $pathsFile = Join-Path $testRoot "workspace-paths-empty.json"
            [System.IO.File]::WriteAllText($pathsFile, "{}", [System.Text.UTF8Encoding]::new($false))

            $envJson = @{ $ws = $testWorkspaceDir } | ConvertTo-Json -Compress

            New-TestDashboard -Workspace $ws

            $result = Invoke-ListenerOnce -WorkspaceList $ws -PathsFile $pathsFile -EnvPaths $envJson

            $result.Output | Should -Match "resolved to.*$([regex]::Escape($testWorkspaceDir))"
        }
    }

    Context "Level 3: Self-match (workspace name == repo leaf)" {
        It "Resolves to RepoRoot when workspace name matches repo directory leaf" {
            # The listener derives its $RepoRoot from ITS OWN script path, so the
            # leaf depends on the checkout: a clone is "roo-extensions", a
            # worktree is "wt-<name>". The test follows the script instead of
            # assuming a directory name (#5907: it failed in every worktree).
            $listenerRepoRoot = Split-Path (Split-Path (Split-Path $listenerScript -Parent) -Parent) -Parent
            $ws = Split-Path $listenerRepoRoot -Leaf
            $pathsFile = Join-Path $testRoot "workspace-paths-empty.json"
            [System.IO.File]::WriteAllText($pathsFile, "{}", [System.Text.UTF8Encoding]::new($false))

            New-TestDashboard -Workspace $ws

            $result = Invoke-ListenerOnce -WorkspaceList $ws -PathsFile $pathsFile

            # Must match the actual repo leaf name in the resolved path, not just "resolved to"
            $result.Output | Should -Match "resolved to.*$([regex]::Escape($ws))"
        }
    }

    Context "Level 4: ~/.claude.json projects map — REFUSED (#3641 §2, fail-closed)" {
        It "Refuses a claude.json projects match (interactive tree) and skips the spawn" {
            $ws = "test-ws-claude"
            $wsDir = Join-Path $wsDir $ws
            New-Item -ItemType Directory -Path $wsDir -Force | Out-Null

            # No paths file override
            $pathsFile = Join-Path $testRoot "workspace-paths-empty.json"
            [System.IO.File]::WriteAllText($pathsFile, "{}", [System.Text.UTF8Encoding]::new($false))

            # Create a fake .claude.json with a projects section mapping our workspace
            $claudeJson = Join-Path $testRoot "fake-claude.json"
            $claudeContent = @{
                projects = @{
                    $wsDir = @{ allowedTools = @() }
                }
            } | ConvertTo-Json -Depth 3
            [System.IO.File]::WriteAllText($claudeJson, $claudeContent, [System.Text.UTF8Encoding]::new($false))

            New-TestDashboard -Workspace $ws

            $result = Invoke-ListenerOnce -WorkspaceList $ws -PathsFile $pathsFile -McpConfigPath $claudeJson

            # Fail-closed: refuse to resolve from the interactive-session registry
            $result.Output | Should -Match "Refusing implicit resolution|fail-closed|No path resolved|No on-disk workspace path resolved"
            $result.Output | Should -Not -Match "resolved to.*$([regex]::Escape($wsDir))"
        }

        It "Still reports no path when claude.json projects entry points to non-existent path" {
            $ws = "test-ws-ghost"
            $pathsFile = Join-Path $testRoot "workspace-paths-empty.json"
            [System.IO.File]::WriteAllText($pathsFile, "{}", [System.Text.UTF8Encoding]::new($false))

            $ghostPath = Join-Path $testRoot "path-that-does-not-exist"
            $claudeJson = Join-Path $testRoot "fake-claude-ghost.json"
            $claudeContent = @{
                projects = @{
                    $ghostPath = @{ allowedTools = @() }
                }
            } | ConvertTo-Json -Depth 3
            [System.IO.File]::WriteAllText($claudeJson, $claudeContent, [System.Text.UTF8Encoding]::new($false))

            New-TestDashboard -Workspace $ws

            $result = Invoke-ListenerOnce -WorkspaceList $ws -PathsFile $pathsFile -McpConfigPath $claudeJson

            # Fail-closed refusal fires on the basename match regardless of on-disk existence
            $result.Output | Should -Match "Refusing implicit resolution|non-existent path|No path resolved|No on-disk workspace path resolved"
        }
    }

    Context "Level 5: Auto-detect fallback" {
        It "Reports no path resolved when workspace has no mapping and directory does not exist" {
            $ws = "nonexistent-ws-$(Get-Random)"
            $pathsFile = Join-Path $testRoot "workspace-paths-empty.json"
            [System.IO.File]::WriteAllText($pathsFile, "{}", [System.Text.UTF8Encoding]::new($false))

            New-TestDashboard -Workspace $ws

            $result = Invoke-ListenerOnce -WorkspaceList $ws -PathsFile $pathsFile

            $result.Output | Should -Match "No path resolved|No on-disk workspace path resolved"
        }
    }

    Context "Spawn invocation with correct WorkspacePath" {
        It "Passes resolved path to spawn script (real spawn, not dry run)" {
            $ws = "test-ws"
            $pathsFile = Join-Path $testRoot "workspace-paths-spawn.json"
            $pathsJson = @{ $ws = $testWorkspaceDir } | ConvertTo-Json
            [System.IO.File]::WriteAllText($pathsFile, $pathsJson, [System.Text.UTF8Encoding]::new($false))

            New-TestDashboard -Workspace $ws

            $result = Invoke-ListenerOnce -WorkspaceList $ws -PathsFile $pathsFile -RealSpawn

            $result.Captured | Should -Not -BeNullOrEmpty
            $parts = $result.Captured.Trim() -split '\|'
            $parts[0] | Should -Be $ws
            $parts[2] | Should -Be $testWorkspaceDir
        }

        It "Does not spawn when path resolution fails" {
            $ws = "unresolvable-ws-$(Get-Random)"
            $pathsFile = Join-Path $testRoot "workspace-paths-nomatch.json"
            [System.IO.File]::WriteAllText($pathsFile, "{}", [System.Text.UTF8Encoding]::new($false))

            New-TestDashboard -Workspace $ws

            $result = Invoke-ListenerOnce -WorkspaceList $ws -PathsFile $pathsFile -RealSpawn

            $result.Captured | Should -BeNullOrEmpty
        }
    }
}

Describe "Dashboard Listener - Integration: tag detection" {
    BeforeEach { Reset-ListenerState }

    It "Triggers on [WAKE-CLAUDE] tag" {
        $ws = "test-ws"
        $pathsFile = Join-Path $testRoot "workspace-paths-tag1.json"
        $pathsJson = @{ $ws = $testWorkspaceDir } | ConvertTo-Json
        [System.IO.File]::WriteAllText($pathsFile, $pathsJson, [System.Text.UTF8Encoding]::new($false))

        New-TestDashboard -Workspace $ws -Tag "WAKE-CLAUDE"

        $result = Invoke-ListenerOnce -WorkspaceList $ws -PathsFile $pathsFile

        $result.Output | Should -Match "actionable|Found.*actionable"
    }

    It "Does not trigger on non-actionable tag" {
        $ws = "test-ws"
        $pathsFile = Join-Path $testRoot "workspace-paths-tag2.json"
        $pathsJson = @{ $ws = $testWorkspaceDir } | ConvertTo-Json
        [System.IO.File]::WriteAllText($pathsFile, $pathsJson, [System.Text.UTF8Encoding]::new($false))

        New-TestDashboard -Workspace $ws -Tag "INFO"

        $result = Invoke-ListenerOnce -WorkspaceList $ws -PathsFile $pathsFile

        $result.Output | Should -Not -Match "Found \d+ actionable"
    }

    It "Does not trigger on actionable tag inside code block" {
        $ws = "test-ws"
        $pathsFile = Join-Path $testRoot "workspace-paths-tag3.json"
        $pathsJson = @{ $ws = $testWorkspaceDir } | ConvertTo-Json
        [System.IO.File]::WriteAllText($pathsFile, $pathsJson, [System.Text.UTF8Encoding]::new($false))

        $ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
        $content = @"
# Dashboard workspace-$ws

## Status
OK

## Intercom (1 messages)

### [$ts] myia-ai-01|roo-extensions

Some text before code block.

``````
## [WAKE-CLAUDE] This should be ignored
``````

More text after.
"@
        $file = Join-Path $dashboardsDir "workspace-$ws.md"
        [System.IO.File]::WriteAllText($file, $content, [System.Text.UTF8Encoding]::new($false))

        $result = Invoke-ListenerOnce -WorkspaceList $ws -PathsFile $pathsFile

        $result.Output | Should -Not -Match "Found \d+ actionable"
    }
}

Describe "Dashboard Listener - Integration: cooldown" {
    BeforeEach { Reset-ListenerState }

    It "Skips spawn when cooldown is active" {
        $ws = "test-ws"
        $pathsFile = Join-Path $testRoot "workspace-paths-cd.json"
        $pathsJson = @{ $ws = $testWorkspaceDir } | ConvertTo-Json
        [System.IO.File]::WriteAllText($pathsFile, $pathsJson, [System.Text.UTF8Encoding]::new($false))

        # Set a recent last-run marker
        $lastrunFile = Join-Path $lockDir "listener-$ws.lastrun"
        $recentTs = (Get-Date).ToUniversalTime().AddMinutes(-1).ToString("o")
        [System.IO.File]::WriteAllText($lastrunFile, $recentTs, [System.Text.UTF8Encoding]::new($false))

        New-TestDashboard -Workspace $ws

        # CooldownMinutes=5, last spawn was 1 minute ago → should be blocked
        $env:ROOSYNC_SHARED_PATH = $sharedPath
        $env:MOCK_SPAWN_CAPTURE = $captureFile

        $args = @(
            "-Workspaces", $ws,
            "-SharedPath", $sharedPath,
            "-LockDir", $lockDir,
            "-SpawnScript", $mockSpawn,
            "-WorkspacePathsFile", $pathsFile,
            "-InstanceSuffix", $instanceSuffix,
            "-DebounceSeconds", "0",
            "-CooldownMinutes", "5",
            "-Once",
            "-DryRun"
        )
        $output = & $engineExe @engineArgs -File $listenerScript @args 2>&1
        $outputText = $output -join "`n"

        $outputText | Should -Match "Cooldown active"

        Remove-Item $lastrunFile -Force -ErrorAction SilentlyContinue
    }
}
