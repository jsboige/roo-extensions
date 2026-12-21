<#
.SYNOPSIS
    Guards the deny-sans-repli probe wired into the executor pre-flight (#4340).

.DESCRIPTION
    Text-guards on scripts/claude/executor-preflight.ps1: the probe must be
    invoked with the workspace path, a finding (probe exit 2) must emit a
    WARN naming the blocked capability and the no-workaround rule, and the
    block must never change the pre-flight's own exit (WARN-never-block,
    same posture as #3169 — provisioning is a per-workspace user decision,
    #4340 point 4). Also guards the last mile: both executor entry points
    (skill + command) must instruct the cycle to relay the WARN, and the
    probe script itself must keep exit code 2 as the finding contract the
    pre-flight branches on. #5365: once the probe reports a user decision
    recorded for the seat ([DECIDED]), the same WARN must stop asking for a
    registry entry -- an answered question is never re-asked.
#>

Describe 'Executor pre-flight deny-fallback probe (#4340)' {
    BeforeAll {
        $preflightPath = Join-Path $PSScriptRoot '..\..\..\scripts\claude\executor-preflight.ps1'
        $preflight = Get-Content $preflightPath -Raw
        $probePath = Join-Path $PSScriptRoot '..\..\..\scripts\diagnostic\check-deny-fallback.py'
        $skillPath = Join-Path $PSScriptRoot '..\..\..\.claude\skills\executor\SKILL.md'
        $commandPath = Join-Path $PSScriptRoot '..\..\..\.claude\commands\executor.md'
        $skill = Get-Content $skillPath -Raw
        $command = Get-Content $commandPath -Raw

        $errors = $null
        [System.Management.Automation.Language.Parser]::ParseFile($preflightPath, [ref]$null, [ref]$errors)
    }

    It 'parses executor-preflight.ps1 under PowerShell' {
        $errors.Count | Should -Be 0
    }

    It 'invokes the probe with the workspace flag' {
        $preflight | Should -Match ([regex]::Escape('scripts/diagnostic/check-deny-fallback.py'))
        $preflight | Should -Match ([regex]::Escape('--workspace'))
        $preflight | Should -Match ([regex]::Escape('"$RepoRoot"'))
    }

    It 'branches on the probe finding contract (exit 2) and instrument error separately' {
        $preflight | Should -Match '\$probeExit -eq 2'
        $preflight | Should -Match '\$probeExit -ne 0'
        $preflight | Should -Match '\[executor-preflight\]\[DENY-FALLBACK\]'
    }

    It 'warns without blocking — the cycle keeps exit 0' {
        $denyBlock = [regex]::Match($preflight, '(?s)\$denyProbe = .*?exit 0')
        $denyBlock.Success | Should -BeTrue
        $denyBlock.Value | Should -Match 'Write-Warning'
        $denyBlock.Value | Should -Not -Match 'exit [1-9]'
    }

    It 'names the no-workaround rule and the per-workscope arbitration in the finding WARN' {
        # The founding incident (po-2027) was a lane normalizing a forbidden
        # fallback (JSON bytesplice of .ipynb) for weeks. The WARN text must
        # carry the interdiction, not just the observation.
        $preflight | Should -Match 'never work around'
        $preflight | Should -Match ([regex]::Escape('per-workspace'))
    }

    It 'keeps the probe finding contract: selftest exit codes documented and FINDINGS = 2' {
        $probe = Get-Content $probePath -Raw
        $probe | Should -Match 'EXIT_FINDINGS = 2'
        $probe | Should -Match ([regex]::Escape('Exit codes: 0 = rien a signaler, 2 = >=1 finding, 1 = erreur'))
    }

    It 'routes the DENY-FALLBACK warning to a dashboard relay in both executor entry points' {
        # Last mile, same as #3169: the WARN becomes a visible fleet signal
        # only once the executor skill/command instruct the cycle to relay it
        # to the workspace dashboard — local pre-flight output dies with the log.
        $skill | Should -Match '\[DENY-FALLBACK\]'
        $command | Should -Match '\[DENY-FALLBACK\]'
        $skill | Should -Match 'tag `WARN`'
        $command | Should -Match '\[WARN\]'
    }

    It 'stops asking for a registry entry once a user decision is recorded for the seat (#5365)' {
        # The probe closes its report with [DECIDED] when every finding carries
        # a user decision recorded in deny-fallback-decisions.json. The
        # capability stays blocked and the WARN stays in the pre-flight output;
        # only the ask goes.
        # Boolean on purpose: a failed -Match prints the whole pre-flight source.
        [regex]::IsMatch($preflight, '\^\\\[DECIDED\\\]') | Should -BeTrue 'the pre-flight must detect the probe''s [DECIDED] line'
        $denyWarns = @([regex]::Matches($preflight, '(?m)^\s*Write-Warning \("\[executor-preflight\]\[DENY-FALLBACK\][^\r\n]*') |
            ForEach-Object { $_.Value })
        $decided = @($denyWarns | Where-Object { $_ -match 'user decision is already recorded' })
        $asking = @($denyWarns | Where-Object { $_ -match 'Relay \[WARN\]\+\[ASK\]' })
        $decided.Count | Should -Be 1
        $asking.Count | Should -Be 1
        $decided[0] | Should -Match 'do NOT open a registry \[ASK\]'
        $decided[0] | Should -Not -Match '\[WARN\]\+\[ASK\]'
        foreach ($warn in @($decided) + @($asking)) {
            $warn | Should -Match 'never work around'
            $warn | Should -Match ([regex]::Escape('per-workspace'))
        }
    }

    It 'both executor entry points carry the recorded-decision exception (#5365)' {
        # Last mile, same as the relay above: without the exception the skill
        # and the command keep instructing the cycle to open a registry [ASK]
        # that the WARN no longer asks for. Read as UTF-8 on purpose: both
        # files are BOM-less and Windows PowerShell 5.1 would read them as ANSI.
        $e = [string][char]0x00E9; $egrave = [string][char]0x00E8
        $clause = 'sauf d' + $e + 'cision user consign' + $e + 'e pour ce si' + $egrave + 'ge \(#5365'
        $noAsk = 'sans `\[ASK\]` ni entr' + $e + 'e registre'
        $skillUtf8 = [System.IO.File]::ReadAllText($skillPath, [System.Text.Encoding]::UTF8)
        $commandUtf8 = [System.IO.File]::ReadAllText($commandPath, [System.Text.Encoding]::UTF8)
        [regex]::IsMatch($skillUtf8, $clause) | Should -BeTrue 'the executor skill must carry the recorded-decision exception'
        [regex]::IsMatch($commandUtf8, $clause) | Should -BeTrue 'the executor command must carry the recorded-decision exception'
        [regex]::IsMatch($skillUtf8, $noAsk) | Should -BeTrue 'the executor skill must say: no [ASK], no registry entry'
        [regex]::IsMatch($commandUtf8, $noAsk) | Should -BeTrue 'the executor command must say: no [ASK], no registry entry'
    }

    It 'names the shipped decisions file; the selftest pins that a decided finding still exits 2 (#5365)' {
        # A recorded decision changes the ACTION line only. The exit-2 contract
        # under a decision is exercised by the probe selftest (scenario H), run
        # by scripts/testing/python/test_check_deny_fallback.py.
        $probe = Get-Content $probePath -Raw
        $probe.Contains('deny-fallback-decisions.json') | Should -BeTrue 'the probe must read the shipped decisions file'
    }
}
