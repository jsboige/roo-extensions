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
#                       JSONL CONFIRMED by its own tool_result (not is_error), or a fresh
#                       [FALLBACK] file written by this run -> exit 0
#   (TIMEOUT stays exit 2; it is decided before the verdict and not exercised here.)
# A tool_use is an attempt: an append whose tool_result says is_error (write refused by the
# server) or that has no tool_result does not confirm the report -> REPORT-UNCONFIRMED.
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
# CLAUDE_META_AUDIT_LOG_DIR are redirected to the case directory, so the run touches no real
# session data, no shared store, no network, no schtask.
#
# #5734 (decision ai-01 2026-12-25): the `messages\outbox` report step is gone (no seat has
# that folder and nothing reads it). A verdict that is not SUCCESS now makes the LAUNCHER post
# ONE [WARN] on the workspace dashboard through rsm-dashboard-append.mjs. The launcher resolves
# that CLI under the case's own repo root, which holds none unless a case installs the FAKE
# `rsm-dashboard-append.mjs` (-FakeCli): it records its argv and the content file under
# CLAUDE_META_AUDIT_LOG_DIR and exits CLAUDE_META_AUDIT_BENCH_CLI_EXIT. The real CLI, the shared
# store and a real dashboard are never reached.
# The fake child writes the session JSONL at the same UUID path the production script expects
# ($env:USERPROFILE\.claude\projects\<encoded cwd>\<session-id>.jsonl), or — when the case
# says so — under another name, so that only the marker heuristic can find the session.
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

# -JsonlName: where the fake child writes its session. Anything but "<SessionId>.jsonl"
# simulates a child that did NOT honour --session-id (the launcher then falls back to the
# marker heuristic). -Marker puts the textual marker the heuristic looks for in the session.
function Write-SessionJsonl([string]$ToolName, $InputObject, [string]$ResultKind = 'none', [string]$JsonlName = "$SessionId.jsonl", [switch]$Marker) {
    New-Item -ItemType Directory -Path $ProjectsDir -Force | Out-Null
    $ToolUseId = 'toolu_bench'
    $Entry = @{
        type = 'assistant'
        message = @{
            role = 'assistant'
            content = @(
                @{ type = 'text'; text = if ($Marker) { 'META-ANALYSTE Claude Code (bench)' } else { 'bench fake child message' } },
                @{ type = 'tool_use'; id = $ToolUseId; name = $ToolName; input = $InputObject }
            )
        }
    }
    $Lines = @(($Entry | ConvertTo-Json -Depth 8 -Compress))
    # ResultKind: 'none' = the tool_use has no tool_result at all (attempt without a
    # receipt), 'ok' = a user entry carries the tool_result and it is not is_error, 'error' =
    # the tool_result says is_error (the server refused the write). The receipt line carries
    # NO tool name, only the tool_use_id — the realistic shape the launcher has to pair.
    if ($ResultKind -ne 'none') {
        $Receipt = @{
            type = 'user'
            message = @{
                role = 'user'
                content = @(
                    @{
                        type = 'tool_result'
                        tool_use_id = $ToolUseId
                        content = if ($ResultKind -eq 'error') { 'Dashboard write refused (bench)' } else { 'Message ajoute au dashboard (bench)' }
                        is_error = ($ResultKind -eq 'error')
                    }
                )
            }
        }
        $Lines += ($Receipt | ConvertTo-Json -Depth 8 -Compress)
    }
    $SessionFile = Join-Path $ProjectsDir $JsonlName
    [System.IO.File]::WriteAllText($SessionFile, ($Lines -join "`n") + "`n", [System.Text.UTF8Encoding]::new($false))
}

switch ($Mode) {
    'child-exit5-append' {
        Write-SessionJsonl 'mcp__roo-state-manager__roosync_dashboard' @{ action = 'append'; type = 'workspace'; content = 'rapport quand meme' } 'ok'
        Write-Output 'fake-claude: failed after posting'
        exit 5
    }
    'append-ok' {
        Write-SessionJsonl 'mcp__roo-state-manager__roosync_dashboard' @{ action = 'append'; type = 'workspace'; tags = @('META', 'claude-interactive'); content = 'rapport de ce tir' } 'ok'
        Write-Output 'fake-claude: report posted'
        exit 0
    }
    'append-ok-rogue-session' {
        # The child ignored --session-id: its session lives under another name, only the
        # marker heuristic can find it. The report is confirmed there, and the verdict must
        # SAY that the session was picked by the heuristic (collision risk), not by UUID.
        Write-SessionJsonl 'mcp__roo-state-manager__roosync_dashboard' @{ action = 'append'; type = 'workspace'; content = 'rapport de ce tir' } 'ok' -JsonlName "$SessionId-rogue.jsonl" -Marker
        Write-Output 'fake-claude: report posted in a session that ignored --session-id'
        exit 0
    }
    'append-refused' {
        Write-SessionJsonl 'mcp__roo-state-manager__roosync_dashboard' @{ action = 'append'; type = 'workspace'; content = 'rapport refuse par le serveur' } 'error'
        Write-Output 'fake-claude: append refused by the server, still exit 0'
        exit 0
    }
    'append-no-result' {
        Write-SessionJsonl 'mcp__roo-state-manager__roosync_dashboard' @{ action = 'append'; type = 'workspace'; content = 'rapport tente sans recu' }
        Write-Output 'fake-claude: append attempted, no receipt, exit 0'
        exit 0
    }
    'append-ok-split' {
        # #5914: the child posts through the name of the split server (mcp__vibesync__).
        Write-SessionJsonl 'mcp__vibesync__roosync_dashboard' @{ action = 'append'; type = 'workspace'; tags = @('META', 'claude-interactive'); content = 'rapport de ce tir' } 'ok'
        Write-Output 'fake-claude: report posted under the split name'
        exit 0
    }
    'append-refused-split' {
        Write-SessionJsonl 'mcp__vibesync__roosync_dashboard' @{ action = 'append'; type = 'workspace'; content = 'rapport refuse par le serveur' } 'error'
        Write-Output 'fake-claude: split-name append refused by the server, still exit 0'
        exit 0
    }
    'rsm-call-only-split' {
        Write-SessionJsonl 'mcp__vibe-conversations__roosync_search' @{ action = 'semantic'; query = 'bench' }
        Write-Output 'fake-claude: searched under the split name, no report'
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

    # Fake rsm-dashboard-append.mjs (#5734): records the call, never touches a dashboard.
    $script:FakeCliMjs = @'
import { appendFileSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
const argv = process.argv.slice(2);
const at = argv.indexOf('--content-file');
const content = at >= 0 ? readFileSync(argv[at + 1], 'utf8') : null;
const logDir = process.env.CLAUDE_META_AUDIT_LOG_DIR;
appendFileSync(join(logDir, 'fake-cli-call.jsonl'), JSON.stringify({ argv, content }) + '\n');
const code = Number(process.env.CLAUDE_META_AUDIT_BENCH_CLI_EXIT || 0);
if (code !== 0) console.error(`ERREUR: fake CLI forced exit ${code}`);
process.exit(code);
'@

    function script:New-MetaAuditBench {
        param([Parameter(Mandatory)][string]$TestDrivePath, [Parameter(Mandatory)][string]$Case, [switch]$FakeCli)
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
        if ($FakeCli) {
            # #5734: installed exactly where the launcher resolves rsm-dashboard-append.mjs
            # (<case repo root>\mcps\internal\servers\roo-state-manager\scripts).
            $RsmScriptsDir = Join-Path $RsmDir 'scripts'
            New-Item -ItemType Directory -Path $RsmScriptsDir -Force | Out-Null
            [System.IO.File]::WriteAllText((Join-Path $RsmScriptsDir 'rsm-dashboard-append.mjs'), $script:FakeCliMjs, [System.Text.UTF8Encoding]::new($false))
        }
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
            CliCalls     = Join-Path $LogDir 'fake-cli-call.jsonl'
        }
    }

    function script:Get-FakeCliCalls {
        # One recorded call of the fake dashboard CLI per line of the JSON-lines file.
        param([Parameter(Mandatory)][string]$Path)
        if (-not (Test-Path -LiteralPath $Path)) { return @() }
        $Lines = @(Get-Content -LiteralPath $Path | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
        return @($Lines | ForEach-Object { $_ | ConvertFrom-Json })
    }

    function script:Invoke-MetaAuditBench {
        # -OverrideBin replaces the pinned fake claude (a non-launchable or failing seam);
        # -SharedPath points ROOSYNC_SHARED_PATH at a case-local folder (the #5734 witness that
        # no report is written there any more); -CliExit is the exit code of the fake dashboard CLI.
        param([Parameter(Mandatory)]$Bench, [Parameter(Mandatory)][string]$Mode, [string]$OverrideBin, [string]$SharedPath, [int]$CliExit = 0)
        $Saved = @{}
        foreach ($Name in @('USERPROFILE', 'APPDATA', 'CLAUDE_META_AUDIT_CLAUDE_BIN', 'CLAUDE_META_AUDIT_LOG_DIR', 'ROOSYNC_SHARED_PATH', 'CLAUDE_META_AUDIT_BENCH_CLI_EXIT')) {
            $Saved[$Name] = [Environment]::GetEnvironmentVariable($Name, 'Process')
        }
        $OutFile = Join-Path $Bench.CaseDir "launcher-stdout-$Mode.txt"
        $ErrFile = Join-Path $Bench.CaseDir "launcher-stderr-$Mode.txt"
        $PinnedBin = if ($OverrideBin) { $OverrideBin } else { $Bench.FakeCmd }
        try {
            [Environment]::SetEnvironmentVariable('USERPROFILE', $Bench.Home, 'Process')
            [Environment]::SetEnvironmentVariable('APPDATA', $Bench.AppData, 'Process')
            [Environment]::SetEnvironmentVariable('CLAUDE_META_AUDIT_CLAUDE_BIN', $PinnedBin, 'Process')
            [Environment]::SetEnvironmentVariable('CLAUDE_META_AUDIT_LOG_DIR', $Bench.LogDir, 'Process')
            [Environment]::SetEnvironmentVariable('ROOSYNC_SHARED_PATH', $SharedPath, 'Process')
            [Environment]::SetEnvironmentVariable('CLAUDE_META_AUDIT_BENCH_CLI_EXIT', "$CliExit", 'Process')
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

    It 'temoin positif: enfant 0 avec un append roosync_dashboard CONFIRME par son tool_result dans le JSONL de CETTE session -> SUCCESS, exit 0' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'append-ok'
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'append-ok'
        $r.ExitCode | Should -Be 0
        $r.Log | Should -Match 'Verdict: SUCCESS'
        $r.Log | Should -Match '1 append\(s\) roosync_dashboard confirme\(s\) par leur tool_result'
        $r.Log | Should -Match '\(selection UUID\)'
        $r.Log | Should -Match '=== META-AUDIT SUCCESS ==='
    }

    It 'enfant 0, session trouvee par l heuristique (marqueur) et rapport confirme -> SUCCESS, exit 0, et le verdict NOMME la selection heuristique' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'append-ok-rogue-session'
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'append-ok-rogue-session'
        $r.ExitCode | Should -Be 0
        $r.Log | Should -Match 'fallback heuristique \(marqueur\)'
        $r.Log | Should -Match '1 append\(s\) roosync_dashboard confirme\(s\) par leur tool_result, 0 refuse\(s\)'
        $r.Log | Should -Match 'Verdict: SUCCESS - .*\(selection heuristique \(marqueur\)\)'
        $r.Log | Should -Not -Match 'selection UUID\)'
        $r.Log | Should -Match '=== META-AUDIT SUCCESS ==='
    }

    It 'append TENTE puis REFUSE (tool_result is_error), enfant 0 -> REPORT-UNCONFIRMED, exit 3, jamais SUCCESS' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'append-refused'
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'append-refused'
        $r.ExitCode | Should -Be 3
        $r.Log | Should -Match 'exit code: 0'
        $r.Log | Should -Match '0 append\(s\) roosync_dashboard confirme\(s\)'
        $r.Log | Should -Match '1 refuse\(s\)'
        $r.Log | Should -Match 'Verdict: REPORT-UNCONFIRMED'
        $r.Log | Should -Match '1 append\(s\) roosync_dashboard refuse\(s\) par leur tool_result'
        $r.Log | Should -Match 'tentative sans publication ; 0 confirme\(s\).*\(selection UUID\)'
        $r.Log | Should -Match '=== META-AUDIT REPORT-UNCONFIRMED ==='
        $r.Log | Should -Not -Match '=== META-AUDIT SUCCESS ==='
    }

    It 'append tente SANS tool_result (tentative coupee), enfant 0 -> REPORT-UNCONFIRMED, exit 3' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'append-no-result'
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'append-no-result'
        $r.ExitCode | Should -Be 3
        $r.Log | Should -Match '1 appel\(s\) mcp__roo-state-manager__\* / mcp__vibesync__\* / mcp__vibe-conversations__\*'
        $r.Log | Should -Match '0 append\(s\) roosync_dashboard confirme\(s\)'
        $r.Log | Should -Match 'Verdict: REPORT-UNCONFIRMED'
        $r.Log | Should -Not -Match '=== META-AUDIT SUCCESS ==='
    }

    It 'jointure CLAUDE_META_AUDIT_CLAUDE_BIN non lancable (.ps1) -> ABORT exit 1, jamais de repli sur le claude de l hote' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'override-not-launchable'
        $NotLaunchable = Join-Path (Split-Path $Bench.FakeCmd -Parent) 'fake-claude-override.ps1'
        [System.IO.File]::WriteAllText($NotLaunchable, "Write-Output 'fake-claude 0.0.0 (bench #5492 override)'`nexit 0`n", [System.Text.UTF8Encoding]::new($false))
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'append-ok' -OverrideBin $NotLaunchable
        $r.ExitCode | Should -Be 1
        $r.Log | Should -Match 'Claude CLI: fake-claude 0.0.0'
        $r.Log | Should -Match 'is set but is not a launchable image'
        $r.Log | Should -Not -Match 'Claude process started'
    }

    It 'jointure dont --version sort non nul -> pre-flight refuse (ABORT Claude CLI introuvable), exit 1' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'override-bad-version'
        $BadVersion = Join-Path (Split-Path $Bench.FakeCmd -Parent) 'fake-claude-badver.cmd'
        [System.IO.File]::WriteAllText($BadVersion, "@echo off`r`necho fake-claude: broken install`r`nexit /b 1`r`n", [System.Text.UTF8Encoding]::new($false))
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'append-ok' -OverrideBin $BadVersion
        $r.ExitCode | Should -Be 1
        $r.Log | Should -Match '--version exit 1'
        $r.Log | Should -Match 'ABORT: Claude CLI introuvable'
        $r.Log | Should -Not -Match 'Claude process started'
    }

    # ---- #5734 (decision ai-01 2026-12-25) : un verdict non SUCCESS poste UN [WARN] ----
    It '#5734 CHILD-FAILED : le lanceur poste UN [WARN] (machine, dashboard workspace, id stable, verdict, code enfant, chemin du log), exit 1 inchange' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'warn-child-failed' -FakeCli
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'child-exit5-append'
        $r.ExitCode | Should -Be 1
        $r.LogPath | Should -Not -BeNullOrEmpty
        $Calls = @(Get-FakeCliCalls -Path $Bench.CliCalls)
        $Calls.Count | Should -Be 1
        # argv as the CLI parses it: flag, value, flag, value... (the script path comes first).
        $Opt = @{}
        $Argv = @($Calls[0].argv)
        for ($i = 0; $i -lt $Argv.Count; $i++) {
            if ($Argv[$i].StartsWith('--') -and ($i + 1) -lt $Argv.Count) { $Opt[$Argv[$i]] = $Argv[$i + 1]; $i++ }
        }
        $Opt['--machine'] | Should -Be 'bench-metaaudit'
        $Opt['--dashboard'] | Should -Be 'workspace:case-warn-child-failed'
        $Opt['--author-workspace'] | Should -Be 'case-warn-child-failed'
        $Opt['--message-id'] | Should -Match '^metaaudit-bench-metaaudit-\d{8}-\d{6}$'
        $Calls[0].content | Should -Match '^\[WARN\] bench-metaaudit:case-warn-child-failed -- meta-audit: verdict CHILD-FAILED -- child exit code: 5 -- log: '
        $Calls[0].content | Should -BeLike "*$($r.LogPath)*"
        $Calls[0].content | Should -Match '\(#5734\)'
        $r.Log | Should -Match 'Post #5734: \[WARN\] poste sur le dashboard workspace:case-warn-child-failed \(messageId metaaudit-bench-metaaudit-\d{8}-\d{6}\)'
        $r.Log | Should -Not -Match 'NON envoye'
        $r.Log | Should -Match 'Verdict: CHILD-FAILED .*\(exit code enfant: 5\)'
        $r.Log | Should -Match '=== META-AUDIT FAILED \(child exit 5\) ==='
    }

    It '#5734 REPORT-UNCONFIRMED : meme [WARN] poste par le lanceur (enfant 0 sans rapport), exit 3 inchange' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'warn-unconfirmed' -FakeCli
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'dashboard-read-only'
        $r.ExitCode | Should -Be 3
        $Calls = @(Get-FakeCliCalls -Path $Bench.CliCalls)
        $Calls.Count | Should -Be 1
        (@($Calls[0].argv) -join ' ') | Should -Match '--machine bench-metaaudit --dashboard workspace:case-warn-unconfirmed --message-id metaaudit-bench-metaaudit-\d{8}-\d{6} --author-workspace case-warn-unconfirmed --content-file'
        $Calls[0].content | Should -Match '^\[WARN\] bench-metaaudit:case-warn-unconfirmed -- meta-audit: verdict REPORT-UNCONFIRMED -- child exit code: 0 -- log: '
        $r.Log | Should -Match '\[INFO\] Post #5734: \[WARN\] poste sur le dashboard workspace:case-warn-unconfirmed'
        $r.Log | Should -Match 'Verdict: REPORT-UNCONFIRMED'
        $r.Log | Should -Match '=== META-AUDIT REPORT-UNCONFIRMED ==='
    }

    It '#5734 SUCCESS : rien n est poste, le rapport du tir est deja au dashboard (CLI present, jamais appele)' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'warn-success-silent' -FakeCli
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'append-ok'
        $r.ExitCode | Should -Be 0
        Test-Path -LiteralPath $Bench.CliCalls | Should -Be $false
        $r.Log | Should -Not -Match 'Post #5734'
        $r.Log | Should -Match 'Verdict: SUCCESS'
        $r.Log | Should -Match '=== META-AUDIT SUCCESS ==='
    }

    It '#5734 post refuse par le CLI (exit 1) : ligne ERROR avec le code et la cause, verdict et code de sortie inchanges' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'warn-post-failed' -FakeCli
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'child-exit5-append' -CliExit 1
        $r.ExitCode | Should -Be 1
        @(Get-FakeCliCalls -Path $Bench.CliCalls).Count | Should -Be 1
        $r.Log | Should -Match '\[ERROR\] Post #5734 NON envoye: CLI exit 1 - ERREUR: fake CLI forced exit 1'
        $r.Log | Should -Not -Match 'Post #5734: \[WARN\] poste'
        $r.Log | Should -Match 'Verdict: CHILD-FAILED .*\(exit code enfant: 5\)'
        $r.Log | Should -Match '=== META-AUDIT FAILED \(child exit 5\) ==='
    }

    It '#5734 CLI introuvable : ligne ERROR qui nomme le chemin, verdict et code de sortie inchanges' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'warn-cli-absent'
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'dashboard-read-only'
        $r.ExitCode | Should -Be 3
        $r.Log | Should -Match '\[ERROR\] Post #5734 NON envoye: CLI introuvable \('
        $r.Log | Should -Match 'rsm-dashboard-append\.mjs'
        $r.Log | Should -Not -Match 'Post #5734: \[WARN\] poste'
        $r.Log | Should -Match 'Verdict: REPORT-UNCONFIRMED .*\(exit code enfant: 0\)'
        $r.Log | Should -Match '=== META-AUDIT REPORT-UNCONFIRMED ==='
    }

    It '#5734 temoin : une outbox existante sous ROOSYNC_SHARED_PATH ne recoit plus aucun rapport ; ni log RooSync, ni marqueur de #5739' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'outbox-gone' -FakeCli
        $Shared = Join-Path $Bench.CaseDir 'shared'
        New-Item -ItemType Directory -Path (Join-Path $Shared 'messages\outbox') -Force | Out-Null
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'append-ok' -SharedPath $Shared
        $r.ExitCode | Should -Be 0
        @(Get-ChildItem -LiteralPath $Shared -Recurse -File).Count | Should -Be 0
        $r.Log | Should -Not -Match 'Rapport RooSync'
        $r.Log | Should -Not -Match 'RAPPORT-ROOSYNC-NON-ENVOYE'
        $r.Log | Should -Not -Match 'Post #5734'
        Test-Path -LiteralPath $Bench.CliCalls | Should -Be $false
    }

    It 'enfant 0 avec un appel MCP qui n est pas un append (roosync_search) -> REPORT-UNCONFIRMED, exit 3' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'rsm-call-only'
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'rsm-call-only'
        $r.ExitCode | Should -Be 3
        $r.Log | Should -Match '1 appel\(s\) mcp__roo-state-manager__\* / mcp__vibesync__\* / mcp__vibe-conversations__\*'
        $r.Log | Should -Match '0 append\(s\) roosync_dashboard'
        $r.Log | Should -Match 'Verdict: REPORT-UNCONFIRMED'
        $r.Log | Should -Match '=== META-AUDIT REPORT-UNCONFIRMED ==='
        $r.Log | Should -Not -Match '=== META-AUDIT SUCCESS ==='
    }

    It '#5914 append roosync_dashboard CONFIRME sous le nom du serveur decoupe (mcp__vibesync__) -> SUCCESS, exit 0' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'append-ok-split'
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'append-ok-split'
        $r.ExitCode | Should -Be 0
        $r.Log | Should -Match '1 appel\(s\) mcp__roo-state-manager__\* / mcp__vibesync__\* / mcp__vibe-conversations__\*'
        $r.Log | Should -Match '1 append\(s\) roosync_dashboard confirme\(s\) par leur tool_result'
        $r.Log | Should -Match 'Verdict: SUCCESS'
        $r.Log | Should -Match '=== META-AUDIT SUCCESS ==='
    }

    It '#5914 append sous mcp__vibesync__ REFUSE par le serveur (tool_result is_error) -> REPORT-UNCONFIRMED, exit 3, jamais SUCCESS' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'append-refused-split'
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'append-refused-split'
        $r.ExitCode | Should -Be 3
        $r.Log | Should -Match '0 append\(s\) roosync_dashboard confirme\(s\)'
        $r.Log | Should -Match '1 refuse\(s\)'
        $r.Log | Should -Match 'Verdict: REPORT-UNCONFIRMED'
        $r.Log | Should -Not -Match '=== META-AUDIT SUCCESS ==='
    }

    It '#5914 un appel roosync_search sous mcp__vibe-conversations__ compte comme appel RSM, sans rapport -> REPORT-UNCONFIRMED, exit 3' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'rsm-call-only-split'
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'rsm-call-only-split'
        $r.ExitCode | Should -Be 3
        $r.Log | Should -Match '1 appel\(s\) mcp__roo-state-manager__\* / mcp__vibesync__\* / mcp__vibe-conversations__\*'
        $r.Log | Should -Match '0 append\(s\) roosync_dashboard'
        $r.Log | Should -Match 'Verdict: REPORT-UNCONFIRMED'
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
