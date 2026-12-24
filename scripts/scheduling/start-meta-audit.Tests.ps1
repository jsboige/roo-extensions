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
# CLAUDE_META_AUDIT_LOG_DIR are redirected to the case directory and ROOSYNC_SHARED_PATH is
# cleared, so the run touches no real session data, no shared store, no network, no schtask.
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
        # -OverrideBin replaces the pinned fake claude (a non-launchable or failing seam);
        # -SharedPath points ROOSYNC_SHARED_PATH at a case-local outbox (report witness).
        param([Parameter(Mandatory)]$Bench, [Parameter(Mandatory)][string]$Mode, [string]$OverrideBin, [string]$SharedPath)
        $Saved = @{}
        foreach ($Name in @('USERPROFILE', 'APPDATA', 'CLAUDE_META_AUDIT_CLAUDE_BIN', 'CLAUDE_META_AUDIT_LOG_DIR', 'ROOSYNC_SHARED_PATH')) {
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
        $r.Log | Should -Match '1 appel\(s\) mcp__roo-state-manager__\*'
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

    It 'le rapport RooSync sortant porte le verdict: non confirme -> priorite HIGH + ligne Verdict' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'outbox-unconfirmed'
        $Shared = Join-Path $Bench.CaseDir 'shared'
        New-Item -ItemType Directory -Path (Join-Path $Shared 'messages\outbox') -Force | Out-Null
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'dashboard-read-only' -SharedPath $Shared
        $r.ExitCode | Should -Be 3
        $ReportFile = Get-ChildItem -LiteralPath (Join-Path $Shared 'messages\outbox') -Filter 'msg-*-meta-audit.json' | Select-Object -First 1
        $ReportFile | Should -Not -BeNullOrEmpty
        $Report = Get-Content -LiteralPath $ReportFile.FullName -Raw | ConvertFrom-Json
        $Report.priority | Should -Be 'HIGH'
        $r.Log | Should -Match 'Envoi rapport RooSync'
        $r.Log | Should -Match 'Rapport RooSync envoye: .*priorite HIGH'
        $r.Log | Should -Not -Match 'RAPPORT-ROOSYNC-NON-ENVOYE'
        $Report.body | Should -Match '\*\*Verdict:\*\* REPORT-UNCONFIRMED - === META-AUDIT REPORT-UNCONFIRMED === \(exit code enfant: 0\)'
    }

    It 'le rapport RooSync sortant porte le verdict: SUCCESS -> priorite LOW (inchangee)' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'outbox-success'
        $Shared = Join-Path $Bench.CaseDir 'shared'
        New-Item -ItemType Directory -Path (Join-Path $Shared 'messages\outbox') -Force | Out-Null
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'append-ok' -SharedPath $Shared
        $r.ExitCode | Should -Be 0
        $ReportFile = Get-ChildItem -LiteralPath (Join-Path $Shared 'messages\outbox') -Filter 'msg-*-meta-audit.json' | Select-Object -First 1
        $ReportFile | Should -Not -BeNullOrEmpty
        $Report = Get-Content -LiteralPath $ReportFile.FullName -Raw | ConvertFrom-Json
        $Report.priority | Should -Be 'LOW'
        $r.Log | Should -Match 'Rapport RooSync envoye: .*priorite LOW'
        $r.Log | Should -Not -Match 'RAPPORT-ROOSYNC-NON-ENVOYE'
        $Report.body | Should -Match '\*\*Verdict:\*\* SUCCESS - === META-AUDIT SUCCESS ==='
    }

    # #5734 : un saut du rapport RooSync dit ce que le verdict a etabli, rien de plus — la ligne
    # ne nomme un canal que si le verdict le confirme, et passe en ERROR sinon.
    It 'outbox absente (#5734), append dashboard confirme : WARN + canal effectif + marqueur, sans annonce Envoi, exit 0 inchange, aucun fichier ecrit' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'outbox-absent'
        $Shared = Join-Path $Bench.CaseDir 'shared'
        New-Item -ItemType Directory -Path $Shared -Force | Out-Null
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'append-ok' -SharedPath $Shared
        $r.ExitCode | Should -Be 0
        $r.Log | Should -Not -Match 'Envoi rapport RooSync'
        $r.Log | Should -Match '\[WARN\] Rapport RooSync NON envoye: outbox introuvable \('
        $r.Log | Should -Match 'canal effectif: post dashboard workspace \(append confirme\)'
        $r.Log | Should -Not -Match 'Rapport RooSync envoye:'
        $r.Log | Should -Match 'Verdict: SUCCESS .*\(exit code enfant: 0\) \[RAPPORT-ROOSYNC-NON-ENVOYE\]'
        $r.Log | Should -Match '=== META-AUDIT SUCCESS ==='
        @(Get-ChildItem -LiteralPath $Shared -Recurse -Filter 'msg-*-meta-audit.json').Count | Should -Be 0
    }

    It 'outbox absente (#5734), SUCCESS par [FALLBACK] : WARN + canal de repli machine-local, exit 0 inchange' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'outbox-absent-fallback'
        $Shared = Join-Path $Bench.CaseDir 'shared'
        New-Item -ItemType Directory -Path $Shared -Force | Out-Null
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'fresh-fallback' -SharedPath $Shared
        $r.ExitCode | Should -Be 0
        $r.Log | Should -Match '\[WARN\] Rapport RooSync NON envoye: outbox introuvable \(.*canal de repli: fichier machine-local META-INTERCOM'
        $r.Log | Should -Not -Match 'canal effectif'
        $r.Log | Should -Match 'Verdict: SUCCESS .*\[FALLBACK\] frais de ce run .*\(exit code enfant: 0\) \[RAPPORT-ROOSYNC-NON-ENVOYE\]'
    }

    It 'outbox absente (#5734), REPORT-UNCONFIRMED : ERROR "aucun canal confirme", pas de canal effectif annonce, exit 3 inchange' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'outbox-absent-unconfirmed'
        $Shared = Join-Path $Bench.CaseDir 'shared'
        New-Item -ItemType Directory -Path $Shared -Force | Out-Null
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'rsm-call-only' -SharedPath $Shared
        $r.ExitCode | Should -Be 3
        $r.Log | Should -Match '\[ERROR\] Rapport RooSync NON envoye: outbox introuvable \(.*aucun canal confirme \(verdict REPORT-UNCONFIRMED\)'
        $r.Log | Should -Not -Match 'canal effectif'
        $r.Log | Should -Not -Match '\[WARN\] Rapport RooSync NON envoye'
        $r.Log | Should -Match 'Verdict: REPORT-UNCONFIRMED .*\(exit code enfant: 0\) \[RAPPORT-ROOSYNC-NON-ENVOYE\]'
        $r.Log | Should -Match '=== META-AUDIT REPORT-UNCONFIRMED ==='
    }

    It 'outbox absente (#5734), CHILD-FAILED : ERROR "aucun canal confirme", exit 1 inchange' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'outbox-absent-child-failed'
        $Shared = Join-Path $Bench.CaseDir 'shared'
        New-Item -ItemType Directory -Path $Shared -Force | Out-Null
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'child-exit5-append' -SharedPath $Shared
        $r.ExitCode | Should -Be 1
        $r.Log | Should -Match '\[ERROR\] Rapport RooSync NON envoye: .*aucun canal confirme \(verdict CHILD-FAILED\)'
        $r.Log | Should -Not -Match 'canal effectif'
        $r.Log | Should -Match 'Verdict: CHILD-FAILED .*\(exit code enfant: 5\) \[RAPPORT-ROOSYNC-NON-ENVOYE\]'
    }

    It 'racine partagee absente (#5734) : le motif nomme la racine, pas l outbox' {
        $Bench = New-MetaAuditBench -TestDrivePath $script:BenchBase -Case 'shared-root-absent'
        $Shared = Join-Path $Bench.CaseDir 'shared-never-created'
        $r = Invoke-MetaAuditBench -Bench $Bench -Mode 'append-ok' -SharedPath $Shared
        $r.ExitCode | Should -Be 0
        $r.Log | Should -Match '\[WARN\] Rapport RooSync NON envoye: racine partagee absente \('
        $r.Log | Should -Not -Match 'outbox introuvable'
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
