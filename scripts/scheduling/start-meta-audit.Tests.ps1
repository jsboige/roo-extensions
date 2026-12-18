# Pester bench for start-meta-audit.ps1 — #5492 (verdict du lanceur : plus de faux SUCCESS).
#
# The defect this pins (issue #5492): the launcher logged `$ClaudeProcess.ExitCode` then ended
# with an unconditional `=== META-AUDIT SUCCESS ===; exit 0`. A child that died on a non-zero
# code (quota, crash, claude_code_version_too_old) was reported as a successful audit, and so
# was a child that exited 0 without posting anything: the #3142 presence check only wrote a
# log line. The verdict now has three outcomes (Get-MetaAuditVerdict):
#   CHILD-FAILED        child exit code != 0                      -> exit 1 (child code kept in the log)
#   REPORT-UNCONFIRMED  child exit 0, no report proof of THIS run -> exit 3
#   SUCCESS             child exit 0 + a roosync_dashboard append tool_use in THIS session's
#                       JSONL, or a fresh [FALLBACK] file written by this run -> exit 0
#   (TIMEOUT stays exit 2; it is decided before the verdict and not exercised here.)
# Measured while building the bench: under PowerShell 5.1 (this bench runs the launcher under
# that engine) $ClaudeProcess.ExitCode read $null once the child had exited — Start-Process
# -PassThru without the handle cached loses it — so the exit code was never observed at all.
# The launcher caches $ClaudeProcess.Handle right after the spawn, and an unreadable code is
# forced to -1 (a failure), never 0. The first case below is what caught it.
#
# The bench is ISOLATED: it runs the REAL production script as a powershell.exe 5.1 child (the
# engine the scheduled Claude-MetaAudit vbs launcher invokes: `powershell.exe -File
# start-meta-audit.ps1`), on a throw-away repo layout under $TestDrive, with a fake `claude`
# .cmd pinned through the #5492 CLAUDE_META_AUDIT_CLAUDE_BIN seam. $env:USERPROFILE, APPDATA,
# CLAUDE_META_AUDIT_LOG_DIR are redirected to the case directory and ROOSYNC_SHARED_PATH is
# cleared, so the run touches no real session data, no shared store, no network, no schtask.
# The fake child writes the session JSONL at the same UUID path the production script expects
# ($env:USERPROFILE\.claude\projects\<encoded cwd>\<session-id>.jsonl).
#
# Run:  pwsh -File scripts/testing/run-pester-tests.ps1 -Path scripts/scheduling/start-meta-audit.Tests.ps1 -CI

# Evaluated at DISCOVERY time: Describe -Skip is decided before any BeforeAll runs.
$script:BenchOnWindows = ($env:OS -eq 'Windows_NT')

BeforeAll {
    $script:ProdScript = Join-Path $PSScriptRoot 'start-meta-audit.ps1'
    $script:CommonDir  = Join-Path $PSScriptRoot '..\common'

    # Fake claude child. It is a .cmd shim (the same shape as npm's claude.cmd) forwarding to
    # this PowerShell 5.1 script. The scenario is carried by the -Model value the launcher
    # interpolates into $ClaudeArgs (`-p --model $Model --dangerously-skip-permissions
    # --session-id $SessionId`), so no extra argument or env var has to be threaded through.
    $script:FakeChildPs1 = @'
$ErrorActionPreference = 'Stop'
$Argv = @($args)
$Mode = 'nothing'
$SessionId = $null
for ($i = 0; $i -lt $Argv.Count; $i++) {
    if ($Argv[$i] -eq '--version') { Write-Output 'fake-claude 0.0.0 (bench #5492)'; exit 0 }
    if ($Argv[$i] -eq '--model' -and ($i + 1) -lt $Argv.Count) { $Mode = $Argv[$i + 1] }
    if ($Argv[$i] -eq '--session-id' -and ($i + 1) -lt $Argv.Count) { $SessionId = $Argv[$i + 1] }
}
if (-not $SessionId) { Write-Output 'fake-claude: missing --session-id'; exit 90 }
$Cwd = (Get-Location).Path
$Encoded = $Cwd.ToLowerInvariant() -replace '\\', '-' -replace ':', '-'
$ProjectsDir = Join-Path (Join-Path $env:USERPROFILE '.claude\projects') $Encoded
$JsonlPath = Join-Path $ProjectsDir "$SessionId.jsonl"

function Write-SessionJsonl([string]$ToolName, $InputObject) {
    New-Item -ItemType Directory -Path $ProjectsDir -Force | Out-Null
    $Entry = @{
        type = 'assistant'
        message = @{
            role = 'assistant'
            content = @(
                @{ type = 'text'; text = 'bench fake child message' },
                @{ type = 'tool_use'; id = 'toolu_bench'; name = $ToolName; input = $InputObject }
            )
        }
    }
    $Line = $Entry | ConvertTo-Json -Depth 8 -Compress
    [System.IO.File]::WriteAllText($JsonlPath, $Line + "`n", [System.Text.UTF8Encoding]::new($false))
}

switch ($Mode) {
    'child-exit5-append' {
        Write-SessionJsonl 'mcp__roo-state-manager__roosync_dashboard' @{ action = 'append'; type = 'workspace'; content = 'rapport quand meme' }
        Write-Output 'fake-claude: failed after posting'
        exit 5
    }
    'append-ok' {
        Write-SessionJsonl 'mcp__roo-state-manager__roosync_dashboard' @{ action = 'append'; type = 'workspace'; tags = @('META', 'claude-interactive'); content = 'rapport de ce tir' }
        Write-Output 'fake-claude: report posted'
        exit 0
    }
    'rsm-call-only' {
        Write-SessionJsonl 'mcp__roo-state-manager__roosync_search' @{ action = 'semantic'; query = 'bench' }
        Write-Output 'fake-claude: searched, no report'
        exit 0
    }
    'dashboard-read-only' {
        Write-SessionJsonl 'mcp__roo-state-manager__roosync_dashboard' @{ action = 'read'; type = 'workspace'; section = 'intercom' }
        Write-Output 'fake-claude: dashboard read only'
        exit 0
    }
    'fresh-fallback' {
        $LocalDir = Join-Path $Cwd '.claude\local'
        New-Item -ItemType Directory -Path $LocalDir -Force | Out-Null
        [System.IO.File]::WriteAllText((Join-Path $LocalDir 'META-INTERCOM-bench-metaaudit.md'), "[FALLBACK] rapport bench de ce tir`n", [System.Text.UTF8Encoding]::new($false))
        Write-Output 'fake-claude: fallback written'
        exit 0
    }
    'nothing' {
        Write-Output 'fake-claude: exit 0 without any report'
        exit 0
    }
    default { Write-Output "fake-claude: unknown mode $Mode"; exit 91 }
}
'@

    function script:New-MetaAuditBench {
        param([Parameter(Mandatory)][string]$TestDrivePath, [Parameter(Mandatory)][string]$Case)
        $CaseDir = Join-Path $TestDrivePath "case-$Case"
        $SchedDir = Join-Path $CaseDir 'scripts\scheduling'
        $CommonDir = Join-Path $CaseDir 'scripts\common'
        $FakeDir = Join-Path $CaseDir 'fake'
        $LogDir = Join-Path $CaseDir 'logs'
        $HomeDir = Join-Path $CaseDir 'home'
        $AppData = Join-Path $CaseDir 'appdata'
        foreach ($d in @($SchedDir, $CommonDir, $FakeDir, $LogDir, $HomeDir, $AppData)) {
            New-Item -ItemType Directory -Path $d -Force | Out-Null
        }
        Copy-Item -LiteralPath $script:ProdScript -Destination (Join-Path $SchedDir 'start-meta-audit.ps1')
        Copy-Item -LiteralPath (Join-Path $script:CommonDir 'path-guards.ps1') -Destination $CommonDir
        Copy-Item -LiteralPath (Join-Path $script:CommonDir 'extension-paths.ps1') -Destination $CommonDir
        $RsmDir = Join-Path $CaseDir 'mcps\internal\servers\roo-state-manager'
        New-Item -ItemType Directory -Path $RsmDir -Force | Out-Null
        [System.IO.File]::WriteAllText((Join-Path $RsmDir '.env'), "ROOSYNC_MACHINE_ID=bench-metaaudit`n", [System.Text.UTF8Encoding]::new($false))
        $FakeCmdPath = Join-Path $FakeDir 'fake-claude.cmd'
        $FakePs1Path = Join-Path $FakeDir 'fake-claude.ps1'
        [System.IO.File]::WriteAllText($FakeCmdPath, "@echo off`r`npowershell.exe -NoProfile -ExecutionPolicy Bypass -File `"%~dp0fake-claude.ps1`" %*`r`n", [System.Text.UTF8Encoding]::new($false))
        [System.IO.File]::WriteAllText($FakePs1Path, $script:FakeChildPs1, [System.Text.UTF8Encoding]::new($false))
        return [pscustomobject]@{
            CaseDir      = $CaseDir
            Script       = Join-Path $SchedDir 'start-meta-audit.ps1'
            LogDir       = $LogDir
            Home         = $HomeDir
            AppData      = $AppData
            FakeCmd      = $FakeCmdPath
            FallbackFile = Join-Path $CaseDir '.claude\local\META-INTERCOM-bench-metaaudit.md'
        }
    }

    function script:Invoke-MetaAuditBench {
        param([Parameter(Mandatory)]$Bench, [Parameter(Mandatory)][string]$Mode)
        $Saved = @{}
        foreach ($Name in @('USERPROFILE', 'APPDATA', 'CLAUDE_META_AUDIT_CLAUDE_BIN', 'CLAUDE_META_AUDIT_LOG_DIR', 'ROOSYNC_SHARED_PATH')) {
            $Saved[$Name] = [Environment]::GetEnvironmentVariable($Name, 'Process')
        }
        $OutFile = Join-Path $Bench.CaseDir "launcher-stdout-$Mode.txt"
        $ErrFile = Join-Path $Bench.CaseDir "launcher-stderr-$Mode.txt"
        try {
            [Environment]::SetEnvironmentVariable('USERPROFILE', $Bench.Home, 'Process')
            [Environment]::SetEnvironmentVariable('APPDATA', $Bench.AppData, 'Process')
            [Environment]::SetEnvironmentVariable('CLAUDE_META_AUDIT_CLAUDE_BIN', $Bench.FakeCmd, 'Process')
            [Environment]::SetEnvironmentVariable('CLAUDE_META_AUDIT_LOG_DIR', $Bench.LogDir, 'Process')
            [Environment]::SetEnvironmentVariable('ROOSYNC_SHARED_PATH', $null, 'Process')
            $ArgLine = "-NoProfile -ExecutionPolicy Bypass -File `"$($Bench.Script)`" -Model $Mode"
            $Launcher = Start-Process -FilePath 'powershell.exe' -ArgumentList $ArgLine -WorkingDirectory $Bench.CaseDir -NoNewWindow -PassThru -Wait -RedirectStandardOutput $OutFile -RedirectStandardError $ErrFile
            $Rc = $Launcher.ExitCode
        } finally {
            foreach ($Name in $Saved.Keys) {
                [Environment]::SetEnvironmentVariable($Name, $Saved[$Name], 'Process')
            }
        }
        $LogFile = Get-ChildItem -LiteralPath $Bench.LogDir -Filter 'meta-audit-*.log' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
        $LogText = if ($LogFile) { Get-Content -LiteralPath $LogFile.FullName -Raw } else { '' }
        $ErrText = if (Test-Path -LiteralPath $ErrFile) { Get-Content -LiteralPath $ErrFile -Raw } else { '' }
        return [pscustomobject]@{
            ExitCode = $Rc
            Log      = $LogText
            LogPath  = if ($LogFile) { $LogFile.FullName } else { '' }
            StdErr   = $ErrText
        }
    }
}

Describe 'start-meta-audit.ps1 — #5492 verdict (banc isole)' -Skip:(-not $script:BenchOnWindows) {
    BeforeAll {
        $script:BenchBase = [string]$TestDrive
    }

    It 'witness rouge: enfant non nul (meme apres un append) -> FAILED (child exit N), exit 1, jamais SUCCESS' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'child-exit5'
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'child-exit5-append'
        $r.ExitCode | Should -Be 1
        $r.Log | Should -Match 'exit code: 5'
        $r.Log | Should -Match 'Verdict: CHILD-FAILED'
        $r.Log | Should -Match '=== META-AUDIT FAILED \(child exit 5\) ==='
        $r.Log | Should -Not -Match '=== META-AUDIT SUCCESS ==='
        $r.Log | Should -Not -Match 'REPORT-UNCONFIRMED'
    }

    It 'temoin positif: enfant 0 avec un append roosync_dashboard dans le JSONL de CETTE session -> SUCCESS, exit 0' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'append-ok'
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'append-ok'
        $r.ExitCode | Should -Be 0
        $r.Log | Should -Match 'Verdict: SUCCESS'
        $r.Log | Should -Match '1 append\(s\) roosync_dashboard'
        $r.Log | Should -Match '=== META-AUDIT SUCCESS ==='
    }

    It 'enfant 0 avec un appel MCP qui n est pas un append (roosync_search) -> REPORT-UNCONFIRMED, exit 3' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'rsm-call-only'
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'rsm-call-only'
        $r.ExitCode | Should -Be 3
        $r.Log | Should -Match '1 appel\(s\) mcp__roo-state-manager__\*'
        $r.Log | Should -Match '0 append\(s\) roosync_dashboard'
        $r.Log | Should -Match 'Verdict: REPORT-UNCONFIRMED'
        $r.Log | Should -Match '=== META-AUDIT REPORT-UNCONFIRMED ==='
        $r.Log | Should -Not -Match '=== META-AUDIT SUCCESS ==='
    }

    It 'enfant 0 avec roosync_dashboard action=read (pas append) -> REPORT-UNCONFIRMED, exit 3' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'dashboard-read-only'
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'dashboard-read-only'
        $r.ExitCode | Should -Be 3
        $r.Log | Should -Match '0 append\(s\) roosync_dashboard'
        $r.Log | Should -Match 'Verdict: REPORT-UNCONFIRMED'
        $r.Log | Should -Not -Match '=== META-AUDIT SUCCESS ==='
    }

    It 'enfant 0 sans JSONL de session (canal inobservable) -> REPORT-UNCONFIRMED, exit 3, pas de perte declaree' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'nothing'
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'nothing'
        $r.ExitCode | Should -Be 3
        $r.Log | Should -Match 'session JSONL non identifiee'
        $r.Log | Should -Match 'Verdict: REPORT-UNCONFIRMED'
        $r.Log | Should -Match 'inobservable'
        $r.Log | Should -Match 'perte non declaree'
        $r.Log | Should -Not -Match 'RAPPORT DE CYCLE PERDU'
        $r.Log | Should -Not -Match '=== META-AUDIT SUCCESS ==='
    }

    It '[FALLBACK] frais ecrit par CE run -> SUCCESS, exit 0' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'fresh-fallback'
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'fresh-fallback'
        $r.ExitCode | Should -Be 0
        $r.Log | Should -Match 'Verdict: SUCCESS'
        $r.Log | Should -Match '\[FALLBACK\] frais de ce run'
        $r.Log | Should -Match '=== META-AUDIT SUCCESS ==='
    }

    It 'un [FALLBACK] perime (cycle anterieur) ne confirme pas -> REPORT-UNCONFIRMED, exit 3' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'stale-fallback'
        New-Item -ItemType Directory -Path (Split-Path $Bench.FallbackFile -Parent) -Force | Out-Null
        [System.IO.File]::WriteAllText($Bench.FallbackFile, "[FALLBACK] rapport du cycle precedent`n", [System.Text.UTF8Encoding]::new($false))
        (Get-Item -LiteralPath $Bench.FallbackFile).LastWriteTime = (Get-Date).AddHours(-2)
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'dashboard-read-only'
        $r.ExitCode | Should -Be 3
        $r.Log | Should -Match '0 append\(s\) roosync_dashboard'
        $r.Log | Should -Match 'Verdict: REPORT-UNCONFIRMED'
        $r.Log | Should -Not -Match '=== META-AUDIT SUCCESS ==='
    }
}
