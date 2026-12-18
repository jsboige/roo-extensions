<#
.SYNOPSIS
    Guards the -DryRun preview of scripts/claude/executor-preflight.ps1.

    Friction po-2023 (dashboard 18/12 10:11Z): the UAC & dry-run rule asks for a
    dry run before acting on a dirty worktree, and the pre-flight had none -- a
    clone with untracked files in mcps/internal could neither preview what the
    pull / submodule update would touch nor proceed. -DryRun previews the envelope
    (both worktree states, fetch/pull preview, submodule HEAD versus gitlink,
    helper presence) and writes nothing.
#>

Describe 'Executor pre-flight dry run (-DryRun)' {
    BeforeAll {
        $preflightPath = Join-Path $PSScriptRoot '..\..\..\scripts\claude\executor-preflight.ps1'
        $skillPath = Join-Path $PSScriptRoot '..\..\..\.claude\skills\executor\SKILL.md'
        $preflight = Get-Content $preflightPath -Raw
        $skill = Get-Content $skillPath -Raw
        $psExe = (Get-Process -Id $PID).Path

        $errors = $null
        [System.Management.Automation.Language.Parser]::ParseFile($preflightPath, [ref]$null, [ref]$errors)
        $script:parseErrors = @($errors).Count

        function New-DryRunRepo {
            param([string]$Root, [switch]$WithSubmodule)
            $bare = Join-Path $Root 'origin.git'
            $a = Join-Path $Root 'A'
            $b = Join-Path $Root 'B'
            & git init -q --bare --initial-branch=main $bare 2>$null
            & git init -q --initial-branch=main $a 2>$null
            & git -C $a config user.email 't@t'
            & git -C $a config user.name 't'
            Set-Content -Path (Join-Path $a 'f.txt') -Value 'base'
            & git -C $a add f.txt
            & git -C $a commit -qm base
            & git -C $a remote add origin $bare
            & git -C $a push -q -u origin main 2>$null
            if ($WithSubmodule) {
                $subBare = Join-Path $Root 'sub.git'
                $subSrc = Join-Path $Root 'subsrc'
                & git init -q --bare --initial-branch=main $subBare 2>$null
                & git init -q --initial-branch=main $subSrc 2>$null
                & git -C $subSrc config user.email 't@t'
                & git -C $subSrc config user.name 't'
                Set-Content -Path (Join-Path $subSrc 's.txt') -Value 'sub base'
                & git -C $subSrc add s.txt
                & git -C $subSrc commit -qm 'sub base'
                & git -C $subSrc remote add origin $subBare
                & git -C $subSrc push -q -u origin main 2>$null
                & git -c protocol.file.allow=always -C $a submodule add $subBare 'mcps/internal' 2>$null
                & git -C $a commit -qm 'add submodule' 2>$null
            }
            # upstream advances AFTER $a pushed: $a's origin/main ref is stale on purpose.
            & git clone -q $bare $b 2>$null
            & git -C $b config user.email 't@t'
            & git -C $b config user.name 't'
            Set-Content -Path (Join-Path $b 'upstream.txt') -Value 'upstream'
            & git -C $b add upstream.txt
            & git -C $b commit -qm upstream
            & git -C $b push -q origin main 2>$null
            # dirty worktree: one tracked edit, one untracked file.
            Set-Content -Path (Join-Path $a 'f.txt') -Value 'local edit'
            Set-Content -Path (Join-Path $a 'untracked.txt') -Value 'keep me'
            return $a
        }
    }

    Context 'static contract' {
        It 'parses executor-preflight.ps1 under PowerShell' {
            $script:parseErrors | Should -Be 0
        }

        It 'exposes a -DryRun switch' {
            $preflight | Should -Match '\[switch\]\$DryRun'
        }

        It 'previews before the first mutating git call (fetch, pull)' {
            $dry = $preflight.IndexOf('if ($DryRun) {')
            $fetch = $preflight.IndexOf("Invoke-GitChecked @('fetch'")
            $pull = $preflight.IndexOf("Invoke-GitChecked @('pull'")
            $dry | Should -BeGreaterThan -1
            $dry | Should -BeLessThan $fetch
            $dry | Should -BeLessThan $pull
        }

        It 'keeps the dry-run block free of mutating calls and of blockage state' {
            $block = [regex]::Match($preflight, '(?s)if \(\$DryRun\) \{.*?exit 0')
            $block.Success | Should -BeTrue
            $block.Value | Should -Not -Match 'Invoke-GitChecked'
            $block.Value | Should -Not -Match 'Clear-BlockageState|Update-BlockageState'
            $block.Value | Should -Not -Match 'ensure-build-fresh\.ps1"" -RepoRoot'
            $block.Value | Should -Match 'exit 0'
        }

        It 'documents -DryRun in the executor skill' {
            $skill | Should -Match '-DryRun'
        }
    }

    Context 'behaviour on a throwaway repository' {
        BeforeEach {
            $script:root = Join-Path ([System.IO.Path]::GetTempPath()) ("preflight-dryrun-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
            New-Item -ItemType Directory -Path $script:root -Force | Out-Null
        }
        AfterEach {
            if (Test-Path $script:root) { Remove-Item -Recurse -Force $script:root -ErrorAction SilentlyContinue }
        }

        It 'previews pull, lists the dirty entries and writes nothing (parent only)' {
            $a = New-DryRunRepo -Root $script:root
            $headBefore = (& git -C $a rev-parse HEAD).Trim()
            $originBefore = (& git -C $a rev-parse origin/main).Trim()

            $out = @(& $psExe -NoProfile -ExecutionPolicy Bypass -File $preflightPath -RepoRoot $a -DryRun 2>&1 | ForEach-Object { "$_" })
            $code = $LASTEXITCODE
            $text = $out -join "`n"

            $code | Should -Be 0
            $text | Should -Match '\[executor-preflight\]\[DRY-RUN\] Preview only'
            $text | Should -Match 'parent: 1 tracked change\(s\), 1 untracked entry\(ies\)'
            $text | Should -Match 'parent-entry: .*untracked\.txt'
            $text | Should -Match 'fetch preview'
            $text | Should -Match 'main\s+-> origin/main'
            # The --dry-run moves no ref: the distance is against the LAST-FETCHED origin/main.
            $text | Should -Match 'against the LAST-FETCHED origin/main .*local-only commits 0, commits it holds ahead of HEAD 0'
            $text | Should -Match 'mcps/internal is not a populated submodule'

            # Nothing moved: same HEAD, same (stale) origin/main ref, same dirty tree, no stash.
            (& git -C $a rev-parse HEAD).Trim() | Should -BeExactly $headBefore
            (& git -C $a rev-parse origin/main).Trim() | Should -BeExactly $originBefore
            (Get-Content -Path (Join-Path $a 'f.txt') -Raw).Trim() | Should -BeExactly 'local edit'
            (Get-Content -Path (Join-Path $a 'untracked.txt') -Raw).Trim() | Should -BeExactly 'keep me'
            @(& git -C $a stash list).Count | Should -Be 0
        }

        It 'reports the submodule state and its untracked entries without touching it' {
            $a = New-DryRunRepo -Root $script:root -WithSubmodule
            $sub = Join-Path $a 'mcps/internal'
            $subHeadBefore = (& git -C $sub rev-parse HEAD).Trim()
            Set-Content -Path (Join-Path $sub 'left-behind.tmp') -Value 'local work'

            $out = @(& $psExe -NoProfile -ExecutionPolicy Bypass -File $preflightPath -RepoRoot $a -DryRun 2>&1 | ForEach-Object { "$_" })
            $code = $LASTEXITCODE
            $text = $out -join "`n"

            $code | Should -Be 0
            $text | Should -Match 'mcps/internal HEAD [0-9a-f]{40} already matches the parent gitlink'
            $text | Should -Match 'mcps/internal worktree: 0 tracked change\(s\), 1 untracked entry\(ies\)'
            $text | Should -Match 'submodule-entry: \?\? left-behind\.tmp'

            (& git -C $sub rev-parse HEAD).Trim() | Should -BeExactly $subHeadBefore
            Test-Path (Join-Path $sub 'left-behind.tmp') | Should -BeTrue
        }

        It 'names a submodule HEAD that differs from the parent gitlink' {
            $a = New-DryRunRepo -Root $script:root -WithSubmodule
            $sub = Join-Path $a 'mcps/internal'
            & git -C $sub config user.email 't@t'
            & git -C $sub config user.name 't'
            Set-Content -Path (Join-Path $sub 's2.txt') -Value 'ahead'
            & git -C $sub add s2.txt
            & git -C $sub commit -qm 'ahead of gitlink' 2>$null
            & git -C $sub rev-parse HEAD | Out-Null
            $subHead = (& git -C $sub rev-parse HEAD).Trim()

            $out = @(& $psExe -NoProfile -ExecutionPolicy Bypass -File $preflightPath -RepoRoot $a -DryRun 2>&1 | ForEach-Object { "$_" })
            $LASTEXITCODE | Should -Be 0
            $text = $out -join "`n"
            $text | Should -Match "differs from the parent gitlink [0-9a-f]{40}: the update would check out"
            $text | Should -Match ("mcps/internal HEAD " + [regex]::Escape($subHead))
            # Nothing moved.
            (& git -C $sub rev-parse HEAD).Trim() | Should -BeExactly $subHead
        }

        It 'keeps the main-branch precondition (exit 1 off main)' {
            $a = New-DryRunRepo -Root $script:root
            & git -C $a checkout -q -b feature 2>$null

            $out = @(& $psExe -NoProfile -ExecutionPolicy Bypass -File $preflightPath -RepoRoot $a -DryRun 2>&1 | ForEach-Object { "$_" })
            $code = $LASTEXITCODE
            $code | Should -Be 1
            ($out -join "`n") | Should -Match 'must run from main'
        }
    }
}
