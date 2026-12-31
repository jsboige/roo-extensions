<#
.SYNOPSIS
    Guards the -DryRun preview of scripts/claude/executor-preflight.ps1.

    Friction po-2023 (dashboard 18/12 10:11Z): the UAC & dry-run rule asks for a
    dry run before acting on a dirty worktree, and the pre-flight had none -- a
    clone with untracked files in mcps/internal could neither preview what the
    pull / submodule update would touch nor proceed. -DryRun previews the envelope
    and writes nothing.

    Review po-2023 (18/12 14:54Z): the target of the submodule update is the
    gitlink the REMOTE main declares (the pull moves HEAD there), not the one HEAD
    declares while the parent is behind; untracked files that the target tree also
    holds make git refuse the checkout; and a failed read of the remote is not a
    clean preview. The preview reads the remote tip, names the post-pull gitlink,
    checks collisions against the target tree and exits 1 on anything it cannot
    settle.

    Review NanoClaw (18/12 17:46Z): a failed git read came back as an empty list and
    read as "nothing to report" (corrupt index -> status 128 -> exit 0); ignored files
    at a path of the target tree were declared collision-free while the checkout
    replaces them silently; and a commit held by a local branch was refused as "no
    remote branch contains them". Every verdict read is now gated (Read-DryGit),
    ignored entries are classified like the untracked ones, and the holders come from
    for-each-ref --contains.

    Where it runs in CI: the preview reads the branch and every git line through
    cmd.exe (#3731), which unit-pester's ubuntu runner does not have. That runner
    plays the static contract and skips the behavioural block; the
    marshall-scripts-pester job (windows-latest) carries this suite, and its step
    is where the block runs (#4503/#4754 pattern).
#>

Describe 'Executor pre-flight dry run (-DryRun)' {
    BeforeAll {
        $preflightPath = Join-Path $PSScriptRoot '..\..\..\scripts\claude\executor-preflight.ps1'
        $skillPath = Join-Path $PSScriptRoot '..\..\..\.claude\skills\executor\SKILL.md'
        $commandPath = Join-Path $PSScriptRoot '..\..\..\.claude\commands\executor.md'
        $preflight = Get-Content $preflightPath -Raw
        $skill = Get-Content $skillPath -Raw
        $command = Get-Content $commandPath -Raw
        $psExe = (Get-Process -Id $PID).Path

        $errors = $null
        [System.Management.Automation.Language.Parser]::ParseFile($preflightPath, [ref]$null, [ref]$errors)
        $script:parseErrors = @($errors).Count

        function Invoke-DryRun {
            param([string]$Repo)
            $out = @(& $psExe -NoProfile -ExecutionPolicy Bypass -File $preflightPath -RepoRoot $Repo -DryRun 2>&1 | ForEach-Object { "$_" })
            $script:dryCode = $LASTEXITCODE
            return ($out -join "`n")
        }

        # origin.git <- A (the clone under preview) ; B clones origin.git and advances it
        # AFTER A pushed, so A is behind on purpose.
        #   -WithSubmodule      : mcps/internal is a populated submodule at the base commit
        #   -AdvanceSubmodule   : the upstream commit also moves the gitlink to a submodule
        #                         commit that adds left-behind.tmp and sub/s.txt and
        #                         rewrites s.txt
        #   -FetchUpstream      : A ran `git fetch origin` (remote tip known locally)
        #   -FetchSubmodule     : A's submodule ran `git fetch origin` (target commit known)
        #   -LocalCommit        : A's main holds one commit origin lacks (diverged: the
        #                         real pull would merge, not fast-forward)
        function New-DryRunRepo {
            param([string]$Root, [switch]$WithSubmodule, [switch]$AdvanceSubmodule, [switch]$FetchUpstream, [switch]$FetchSubmodule, [switch]$LocalCommit)
            # Every fixture call goes through here. A call's output never reaches the output
            # stream of New-DryRunRepo, which returns the path of A and nothing else
            # (`git submodule update --init` prints to stdout), and a failed call fails the
            # test instead of leaving a wrong repository behind.
            function Invoke-FixtureGit {
                & git @args *> $null
                if ($LASTEXITCODE -ne 0) { throw "fixture git $($args -join ' ') failed (exit $LASTEXITCODE)" }
            }
            $bare = Join-Path $Root 'origin.git'
            $a = Join-Path $Root 'A'
            $b = Join-Path $Root 'B'
            Invoke-FixtureGit init -q --bare --initial-branch=main $bare
            Invoke-FixtureGit init -q --initial-branch=main $a
            Invoke-FixtureGit -C $a config user.email 't@t'
            Invoke-FixtureGit -C $a config user.name 't'
            Set-Content -Path (Join-Path $a 'f.txt') -Value 'base'
            Invoke-FixtureGit -C $a add f.txt
            Invoke-FixtureGit -C $a commit -qm base
            Invoke-FixtureGit -C $a remote add origin $bare
            $subBare = Join-Path $Root 'sub.git'
            $subSrc = Join-Path $Root 'subsrc'
            if ($WithSubmodule) {
                Invoke-FixtureGit init -q --bare --initial-branch=main $subBare
                Invoke-FixtureGit init -q --initial-branch=main $subSrc
                Invoke-FixtureGit -C $subSrc config user.email 't@t'
                Invoke-FixtureGit -C $subSrc config user.name 't'
                Set-Content -Path (Join-Path $subSrc 's.txt') -Value 'sub base'
                Invoke-FixtureGit -C $subSrc add s.txt
                Invoke-FixtureGit -C $subSrc commit -qm 'sub base'
                Invoke-FixtureGit -C $subSrc remote add origin $subBare
                Invoke-FixtureGit -C $subSrc push -q -u origin main
                Invoke-FixtureGit -c protocol.file.allow=always -C $a submodule add $subBare 'mcps/internal'
                Invoke-FixtureGit -C $a commit -qm 'add submodule'
            }
            Invoke-FixtureGit -C $a push -q -u origin main

            Invoke-FixtureGit clone -q $bare $b
            Invoke-FixtureGit -C $b config user.email 't@t'
            Invoke-FixtureGit -C $b config user.name 't'
            if ($AdvanceSubmodule) {
                Set-Content -Path (Join-Path $subSrc 's.txt') -Value 'sub v2'
                Set-Content -Path (Join-Path $subSrc 'left-behind.tmp') -Value 'upstream file'
                New-Item -ItemType Directory -Path (Join-Path $subSrc 'sub') -Force | Out-Null
                Set-Content -Path (Join-Path $subSrc 'sub/s.txt') -Value 'in a directory'
                Invoke-FixtureGit -C $subSrc add s.txt left-behind.tmp sub/s.txt
                Invoke-FixtureGit -C $subSrc commit -qm 'sub v2'
                Invoke-FixtureGit -C $subSrc push -q origin main
                $subB = Join-Path $b 'mcps/internal'
                Invoke-FixtureGit -c protocol.file.allow=always -C $b submodule update --init mcps/internal
                $newSub = (& git -C $subSrc rev-parse HEAD).Trim()
                Invoke-FixtureGit -C $subB fetch -q origin
                Invoke-FixtureGit -C $subB checkout -q $newSub
                Invoke-FixtureGit -C $b add mcps/internal
                Invoke-FixtureGit -C $b commit -qm 'bump submodule'
            }
            Set-Content -Path (Join-Path $b 'upstream.txt') -Value 'upstream'
            Invoke-FixtureGit -C $b add upstream.txt
            Invoke-FixtureGit -C $b commit -qm upstream
            Invoke-FixtureGit -C $b push -q origin main

            # dirty worktree: one tracked edit, one untracked file.
            Set-Content -Path (Join-Path $a 'f.txt') -Value 'local edit'
            Set-Content -Path (Join-Path $a 'untracked.txt') -Value 'keep me'
            if ($LocalCommit) {
                Set-Content -Path (Join-Path $a 'local.txt') -Value 'local only'
                Invoke-FixtureGit -C $a add local.txt
                Invoke-FixtureGit -C $a commit -qm 'local only'
            }
            # No submodule recursion, as in the real pre-flight (fetch --recurse-submodules=no):
            # the default on-demand recursion would also fetch the submodule's new commit.
            if ($FetchUpstream) { Invoke-FixtureGit -c fetch.recurseSubmodules=no -C $a fetch -q origin }
            if ($FetchSubmodule) { Invoke-FixtureGit -C (Join-Path $a 'mcps/internal') fetch -q origin }
            return $a
        }
    }

    Context 'static contract' {
        It 'parses executor-preflight.ps1 under PowerShell' {
            $script:parseErrors | Should -Be 0
        }

        It 'reads the default root from its own folder, not from the current directory (#5658)' {
            $preflight | Should -Match 'git -C \$PSScriptRoot rev-parse --show-toplevel'
            $preflight | Should -Not -Match '& git rev-parse --show-toplevel'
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
            # A git CALL, not a git word: comment prose ("gitlink the submodule update
            # targets") and a message string are not calls. Covers `git -C <path> <verb>`,
            # the cmd /c "git -C ""$RepoRoot"" <verb>" form and a bare `git <verb>`.
            $code = (($block.Value -split '\r?\n') | Where-Object { $_ -notmatch '^\s*#' }) -join "`n"
            $code | Should -Not -Match '(?<![A-Za-z])git(\.exe)?[""]*\s+(-C\s+""?[\$\w\.\-\/:]+""?\s+)?(pull|checkout|reset|stash|merge|rebase|submodule\s+update)\b'
            # #3731 class: no PS-level git call in the preview. Under Windows PowerShell 5.1
            # `2>$null` makes a stderr line terminating, and the behaviour tests run on the
            # host that runs them: on PowerShell 7 that regression is invisible. Every read
            # goes through Invoke-DryGit or the cmd.exe layer, and the helper never
            # receives a verb that writes.
            $code | Should -Not -Match '&\s*git\b'
            $code | Should -Not -Match '2>\$null'
            $code | Should -Not -Match '(Invoke|Read)-DryGit\b[^\r\n|]*\b(pull|checkout|reset|stash|merge|rebase|submodule\s+update)\b'
            $block.Value | Should -Match 'exit 0'
        }

        It 'keeps an aborted preview away from the blockage state file' {
            # The outer catch is the last one of the script.
            $catch = $preflight.Substring($preflight.LastIndexOf('} catch {'))
            $guard = [regex]::Match($catch, '(?s)if \(\$DryRun\) \{(.*?)\}\s*(?=\S)')
            $guard.Success | Should -BeTrue
            $guard.Groups[1].Value | Should -Match 'preview aborted \(exit 1\)'
            $guard.Groups[1].Value | Should -Match 'exit 1\s*$'
            $guard.Groups[1].Value | Should -Not -Match 'BlockageState'
            $catch.IndexOf('if ($DryRun) {') | Should -BeLessThan $catch.IndexOf('Clear-BlockageState')
        }

        It 'targets the gitlink the remote tip declares, read without fetching' {
            $block = [regex]::Match($preflight, '(?s)if \(\$DryRun\) \{.*?exit 0')
            $block.Value | Should -Match 'ls-remote --exit-code origin refs/heads/main'
            $block.Value | Should -Match 'ls-tree \$dryTarget mcps/internal'
            $block.Value | Should -Match 'ls-files --others --exclude-standard'
        }

        It 'gates every dry-run read on its exit code and keeps raw Invoke-DryGit for the two probes only' {
            $block = [regex]::Match($preflight, '(?s)if \(\$DryRun\) \{.*?exit 0')
            $code = (($block.Value -split '\r?\n') | Where-Object { $_ -notmatch '^\s*#' }) -join "`n"
            # A failed read comes back as an empty list (stderr is dropped at cmd.exe) and
            # would read as "nothing to report" -- review NanoClaw, corrupt index.
            $rawCalls = @(($code -split '\r?\n') | Where-Object { $_ -match '\bInvoke-DryGit\s+\$' })
            $rawCalls.Count | Should -Be 2
            foreach ($c in $rawCalls) { $c | Should -Match 'cat-file -e' }
            $gate = [regex]::Match($preflight, '(?s)function Read-DryGit \{.*?\r?\n\}')
            $gate.Success | Should -BeTrue
            $gate.Value | Should -Match 'Invoke-DryGit \$GitDir \$CommandLine'
            $gate.Value | Should -Match '\$script:DryGitExit -ne 0'
            $gate.Value | Should -Match 'exit 1'
            $block.Value | Should -Match 'Read-DryGit \$RepoRoot[^\r\n]*status --porcelain'
            $block.Value | Should -Match 'Read-DryGit \$drySubPath[^\r\n]*ls-files --others --exclude-standard'
            $block.Value | Should -Match 'Read-DryGit \$drySubPath[^\r\n]*diff --name-only \$drySubHead \$dryGitlink'
            $block.Value | Should -Match 'Read-DryGit \$drySubPath[^\r\n]*diff-index --name-only HEAD'
        }

        It 'classifies ignored files like untracked ones and reads every ref that may hold the submodule commits' {
            $block = [regex]::Match($preflight, '(?s)if \(\$DryRun\) \{.*?exit 0')
            $block.Value | Should -Match 'ls-files --others -i --exclude-standard --directory'
            $block.Value | Should -Match 'Get-DryCollision -Path \$name -TargetFiles \$dryTargetFiles -TargetDirs \$dryTargetDirs -Kind \$kind -Directory:\$isDir'
            $block.Value | Should -Match "'ignored directory' \} else \{ 'ignored file' \}"
            $block.Value | Should -Match 'for-each-ref --contains \$drySubHead'
            $block.Value | Should -Not -Match 'branch -r --contains'
            $block.Value | Should -Not -Match 'no remote branch contains'
            # A collapsed ignored directory that hit nothing is expanded when the
            # target tree has a directory there, and its files are classified one by
            # one (review myia-ai-01, 18/12 20:52Z).
            $block.Value | Should -Match '\$isDir -and \$dryTargetDirs\.Contains\(\$name\)'
            $block.Value | Should -Match 'ls-files --others -i --exclude-standard -- ""\$dir/"""'
            $block.Value | Should -Match 'Get-DryCollision -Path \$p -TargetFiles \$dryTargetFiles -TargetDirs \$dryTargetDirs -Kind ''ignored file'''
        }

        It 'reads no status with an optional lock and no worktree diff that writes the index, and documents -DryRun in the executor skill and command' {
            # Measured 18/12 (git 2.55.0.windows.5, PowerShell 7 and 5.1, throwaway
            # repository): `status --porcelain` rewrites .git/index when a tracked
            # file was touched without a change; `--no-optional-locks status` does not.
            # `diff --name-only HEAD` rewrites it too (even under --no-optional-locks);
            # `diff-index --name-only HEAD` does not -- same names on 9 of 10 states,
            # a staged rename lists both names (a superset).
            $block = [regex]::Match($preflight, '(?s)if \(\$DryRun\) \{.*?exit 0')
            $statusReads = @(($block.Value -split '\r?\n') | Where-Object { $_ -match 'Read-DryGit \$\w+[^\r\n|]*status --porcelain' -and $_ -notmatch '^\s*#' })
            $statusReads.Count | Should -Be 2
            foreach ($c in $statusReads) { $c | Should -Match "'--no-optional-locks status --porcelain'" }
            $block.Value | Should -Not -Match "Read-DryGit \`$\w+ 'status --porcelain'"
            $block.Value | Should -Match "Read-DryGit \`$drySubPath '-c core\.quotepath=false diff-index --name-only HEAD'"
            $block.Value | Should -Not -Match "Read-DryGit \`$\w+ '-c core\.quotepath=false diff --name-only HEAD'"
            $skill | Should -Match '-DryRun'
            # #5627 : the command is a pointer to the skill that carries it.
            $command | Should -Match 'skills[\\/]executor[\\/]SKILL\.md'
        }
    }

    # Windows only: the pre-flight reads the branch and every git line through cmd.exe
    # (#3731), which unit-pester's ubuntu runner does not have -- the first CI run of
    # rx#5504 went red there with 11 failures, every preview aborted. That runner plays
    # the static contract above and skips this block; the windows-latest step of
    # marshall-scripts-pester (ci.yml) is where it runs. The condition reads the
    # environment inline: a variable assigned in BeforeAll is not seen where Pester
    # evaluates -Skip (measured: the block was then skipped on Windows as well).
    Context 'behaviour on a throwaway repository' -Skip:($env:OS -ne 'Windows_NT') {
        BeforeEach {
            $script:root = Join-Path ([System.IO.Path]::GetTempPath()) ("preflight-dryrun-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
            New-Item -ItemType Directory -Path $script:root -Force | Out-Null
        }
        AfterEach {
            if (Test-Path $script:root) { Remove-Item -Recurse -Force $script:root -ErrorAction SilentlyContinue }
        }

        It 'previews the pull against remote main, lists the dirty entries and writes nothing (parent only)' {
            $a = New-DryRunRepo -Root $script:root -FetchUpstream
            $headBefore = (& git -C $a rev-parse HEAD).Trim()
            $originBefore = (& git -C $a rev-parse origin/main).Trim()
            $remote = (& git -C $a ls-remote origin refs/heads/main) -split '\s+'

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 0 -Because $text
            $text | Should -Match '\[executor-preflight\]\[DRY-RUN\] Preview only'
            $text | Should -Match 'parent: 1 tracked change\(s\), 1 untracked entry\(ies\)'
            $text | Should -Match 'parent-entry: .*untracked\.txt'
            $text | Should -Match ("remote main is " + $remote[0])
            $text | Should -Match 'the pull would bring 1 commit\(s\) to HEAD and leave 0 local-only'
            $text | Should -Match 'not a populated submodule and remote main declares no gitlink'
            $text | Should -Match 'preview complete; no write performed'

            # Nothing moved: same HEAD, same origin/main, same dirty tree, no stash.
            (& git -C $a rev-parse HEAD).Trim() | Should -BeExactly $headBefore
            (& git -C $a rev-parse origin/main).Trim() | Should -BeExactly $originBefore
            (Get-Content -Path (Join-Path $a 'f.txt') -Raw).Trim() | Should -BeExactly 'local edit'
            (Get-Content -Path (Join-Path $a 'untracked.txt') -Raw).Trim() | Should -BeExactly 'keep me'
            @(& git -C $a stash list).Count | Should -Be 0
        }

        It 'stops with an unknown post-pull target when the parent is behind and nothing was fetched (exit 1)' {
            $a = New-DryRunRepo -Root $script:root
            $headBefore = (& git -C $a rev-parse HEAD).Trim()
            $originBefore = (& git -C $a rev-parse origin/main).Trim()

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 1 -Because $text
            $text | Should -Match 'is not in the local repository'
            $text | Should -Match 'git fetch origin'
            $text | Should -Match 'post-pull target UNKNOWN'
            $text | Should -Not -Match 'preview complete'
            (& git -C $a rev-parse HEAD).Trim() | Should -BeExactly $headBefore
            (& git -C $a rev-parse origin/main).Trim() | Should -BeExactly $originBefore
        }

        It 'stops when remote main cannot be read (exit 1)' {
            $a = New-DryRunRepo -Root $script:root -FetchUpstream
            & git -C $a remote set-url origin (Join-Path $script:root 'missing.git')

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 1 -Because $text
            $text | Should -Match 'remote main unreadable \(git ls-remote exit \d+\)'
            $text | Should -Match 'pull outcome UNKNOWN'
        }

        It 'reports the submodule state and its untracked entries without touching it' {
            $a = New-DryRunRepo -Root $script:root -WithSubmodule -FetchUpstream
            $sub = Join-Path $a 'mcps/internal'
            $subHeadBefore = (& git -C $sub rev-parse HEAD).Trim()
            Set-Content -Path (Join-Path $sub 'left-behind.tmp') -Value 'local work'

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 0 -Because $text
            $text | Should -Match 'mcps/internal HEAD [0-9a-f]{40} already matches the gitlink remote main declares'
            $text | Should -Match 'mcps/internal worktree: 0 tracked change\(s\), 1 untracked entry\(ies\)'
            $text | Should -Match 'submodule-entry: \?\? left-behind\.tmp'
            $text | Should -Match 'no untracked file, no ignored file and no local tracked change collides with the tree of'
            $text | Should -Match 'preview complete; no write performed'

            (& git -C $sub rev-parse HEAD).Trim() | Should -BeExactly $subHeadBefore
            Test-Path (Join-Path $sub 'left-behind.tmp') | Should -BeTrue
        }

        It 'names the post-pull gitlink and stops on an untracked file the checkout would refuse (exit 1)' {
            $a = New-DryRunRepo -Root $script:root -WithSubmodule -AdvanceSubmodule -FetchUpstream -FetchSubmodule
            $sub = Join-Path $a 'mcps/internal'
            $subHeadBefore = (& git -C $sub rev-parse HEAD).Trim()
            $headGitlink = ((& git -C $a ls-tree HEAD mcps/internal) -split '\s+')[2]
            $remoteGitlink = ((& git -C $a ls-tree origin/main mcps/internal) -split '\s+')[2]
            Set-Content -Path (Join-Path $sub 'left-behind.tmp') -Value 'my own file'

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 1 -Because $text
            $text | Should -Match ("parent HEAD declares {0}, remote main declares {1} -- the update would check out {1}\." -f $headGitlink, $remoteGitlink)
            $text | Should -Match ("mcps/internal HEAD {0} differs from that gitlink: the update would check out {1}\." -f $subHeadBefore, $remoteGitlink)
            $text | Should -Match '1 path\(s\) the checkout of [0-9a-f]{40} would refuse'
            $text | Should -Match 'collision: left-behind\.tmp \(untracked file; a file of the target tree has this path\)'
            $text | Should -Match 'the real run would stop on the submodule update'
            $text | Should -Not -Match 'preview complete'

            (& git -C $sub rev-parse HEAD).Trim() | Should -BeExactly $subHeadBefore
            (Get-Content -Path (Join-Path $sub 'left-behind.tmp') -Raw).Trim() | Should -BeExactly 'my own file'
        }

        It 'previews clean when the untracked file has no counterpart in the target tree (exit 0)' {
            $a = New-DryRunRepo -Root $script:root -WithSubmodule -AdvanceSubmodule -FetchUpstream -FetchSubmodule
            Set-Content -Path (Join-Path $a 'mcps/internal/mine.tmp') -Value 'mine'

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 0 -Because $text
            $text | Should -Match 'differs from that gitlink: the update would check out'
            $text | Should -Match 'no untracked file, no ignored file and no local tracked change collides with the tree of'
        }

        It 'names a local tracked change on a path the checkout rewrites (exit 1)' {
            $a = New-DryRunRepo -Root $script:root -WithSubmodule -AdvanceSubmodule -FetchUpstream -FetchSubmodule
            $sub = Join-Path $a 'mcps/internal'
            Set-Content -Path (Join-Path $sub 's.txt') -Value 'local edit'

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 1 -Because $text
            $text | Should -Match 'collision: s\.txt \(local tracked change; the checkout rewrites this path\)'
            (Get-Content -Path (Join-Path $sub 's.txt') -Raw).Trim() | Should -BeExactly 'local edit'
        }

        It 'collision check is unknown when the target submodule commit is not local (exit 1)' {
            $a = New-DryRunRepo -Root $script:root -WithSubmodule -AdvanceSubmodule -FetchUpstream

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 1 -Because $text
            $text | Should -Match 'is not in the local submodule repository'
            $text | Should -Match 'git -C mcps/internal fetch origin'
            $text | Should -Match 'collision check UNKNOWN'
        }

        It 'a submodule HEAD holding commits no ref contains stops the preview (exit 1)' {
            $a = New-DryRunRepo -Root $script:root -WithSubmodule -FetchUpstream
            $sub = Join-Path $a 'mcps/internal'
            & git -C $sub config user.email 't@t'
            & git -C $sub config user.name 't'
            # submodule add leaves the submodule on its local main branch: detach first, so
            # the new commit is held by no ref at all (a local branch would hold it).
            & git -C $sub checkout -q --detach 2>$null
            Set-Content -Path (Join-Path $sub 's2.txt') -Value 'ahead'
            & git -C $sub add s2.txt
            & git -C $sub commit -qm 'ahead of gitlink' 2>$null
            $subHead = (& git -C $sub rev-parse HEAD).Trim()

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 1 -Because $text
            $text | Should -Match ("mcps/internal HEAD {0} differs from that gitlink: the update would check out" -f $subHead)
            $text | Should -Match 'holds 1 commit\(s\) not in the target tree and no ref \(branch, tag or remote\) contains them'
            (& git -C $sub rev-parse HEAD).Trim() | Should -BeExactly $subHead
        }

        It 'a submodule HEAD whose extra commits a remote branch contains previews clean (exit 0)' {
            $a = New-DryRunRepo -Root $script:root -WithSubmodule -FetchUpstream
            $sub = Join-Path $a 'mcps/internal'
            & git -C $sub config user.email 't@t'
            & git -C $sub config user.name 't'
            & git -C $sub checkout -q --detach 2>$null
            Set-Content -Path (Join-Path $sub 's2.txt') -Value 'ahead'
            & git -C $sub add s2.txt
            & git -C $sub commit -qm 'ahead of gitlink' 2>$null
            & git -C $sub push -q origin HEAD:refs/heads/wt/ahead 2>$null

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 0 -Because $text
            $text | Should -Match 'holds 1 commit\(s\) not in the target tree; a ref contains them \(refs/remotes/origin/wt/ahead\)'
            $text | Should -Match 'preview complete; no write performed'
        }

        It 'a submodule HEAD whose extra commits a local branch holds previews clean (exit 0)' {
            $a = New-DryRunRepo -Root $script:root -WithSubmodule -FetchUpstream
            $sub = Join-Path $a 'mcps/internal'
            & git -C $sub config user.email 't@t'
            & git -C $sub config user.name 't'
            & git -C $sub checkout -q --detach 2>$null
            Set-Content -Path (Join-Path $sub 's2.txt') -Value 'ahead'
            & git -C $sub add s2.txt
            & git -C $sub commit -qm 'ahead of gitlink' 2>$null
            $subHead = (& git -C $sub rev-parse HEAD).Trim()
            & git -C $sub branch keep $subHead 2>$null

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 0 -Because $text
            $text | Should -Match 'holds 1 commit\(s\) not in the target tree; a ref contains them \(refs/heads/keep\)'
            $text | Should -Match 'preview complete; no write performed'
        }

        It 'a submodule HEAD whose extra commits only a tag holds previews clean (exit 0)' {
            $a = New-DryRunRepo -Root $script:root -WithSubmodule -FetchUpstream
            $sub = Join-Path $a 'mcps/internal'
            & git -C $sub config user.email 't@t'
            & git -C $sub config user.name 't'
            & git -C $sub checkout -q --detach 2>$null
            Set-Content -Path (Join-Path $sub 's2.txt') -Value 'ahead'
            & git -C $sub add s2.txt
            & git -C $sub commit -qm 'ahead of gitlink' 2>$null
            $subHead = (& git -C $sub rev-parse HEAD).Trim()
            & git -C $sub tag keep-tag $subHead 2>$null

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 0 -Because $text
            $text | Should -Match 'holds 1 commit\(s\) not in the target tree; a ref contains them \(refs/tags/keep-tag\)'
            $text | Should -Match 'preview complete; no write performed'
        }

        It 'stops with an unknown state when a parent read fails (corrupt index, exit 1)' {
            $a = New-DryRunRepo -Root $script:root -FetchUpstream
            $headBefore = (& git -C $a rev-parse HEAD).Trim()
            [System.IO.File]::WriteAllText((Join-Path $a '.git/index'), 'garbage-not-an-index')

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 1 -Because $text
            $text | Should -Match 'git -C .* status --porcelain failed with exit 128: what it reads is UNKNOWN, not empty'
            $text | Should -Match 'Preview incomplete, exit 1'
            $text | Should -Not -Match 'parent: \d+ tracked change'
            $text | Should -Not -Match 'preview complete'
            (& git -C $a rev-parse HEAD).Trim() | Should -BeExactly $headBefore
        }

        It 'stops with an unknown state when the submodule index is corrupt (parent status fails, exit 1)' {
            # Measured: the parent status reads each submodule's state, so a corrupt
            # submodule index makes the PARENT `status --porcelain` exit 128
            # ("'git status --porcelain=2' failed in submodule mcps/internal"). The first
            # gated read is the parent's: the preview stops there and says so.
            $a = New-DryRunRepo -Root $script:root -WithSubmodule -FetchUpstream
            $sub = Join-Path $a 'mcps/internal'
            $gitDir = (& git -C $sub rev-parse --absolute-git-dir).Trim()
            [System.IO.File]::WriteAllText((Join-Path $gitDir 'index'), 'garbage-not-an-index')

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 1 -Because $text
            $text | Should -Match 'status --porcelain failed with exit 128: what it reads is UNKNOWN, not empty'
            $text | Should -Match 'Preview incomplete, exit 1'
            $text | Should -Not -Match 'parent: \d+ tracked change'
            $text | Should -Not -Match 'mcps/internal worktree:'
            $text | Should -Not -Match 'preview complete'
        }

        It 'stops on an ignored file the checkout would overwrite silently (exit 1)' {
            $a = New-DryRunRepo -Root $script:root -WithSubmodule -AdvanceSubmodule -FetchUpstream -FetchSubmodule
            $sub = Join-Path $a 'mcps/internal'
            $gitDir = (& git -C $sub rev-parse --absolute-git-dir).Trim()
            Add-Content -Path (Join-Path $gitDir 'info/exclude') -Value 'left-behind.tmp'
            Set-Content -Path (Join-Path $sub 'left-behind.tmp') -Value 'my ignored file'

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 1 -Because $text
            $text | Should -Match 'mcps/internal worktree: 0 tracked change\(s\), 0 untracked entry\(ies\)'
            $text | Should -Match '1 ignored path\(s\) the checkout of [0-9a-f]{40} would overwrite or delete without stopping'
            $text | Should -Match 'overwrite: left-behind\.tmp \(ignored file; a file of the target tree has this path\)'
            $text | Should -Match 'the real run would not stop on them'
            $text | Should -Not -Match 'preview complete'
            (Get-Content -Path (Join-Path $sub 'left-behind.tmp') -Raw).Trim() | Should -BeExactly 'my ignored file'

            # The premise, measured on the runner and not assumed: git does not stop for the
            # ignored file, it replaces it.
            $target = ((& git -C $a ls-tree origin/main mcps/internal) -split '\s+')[2]
            & git -C $sub checkout -q $target 2>$null
            $LASTEXITCODE | Should -Be 0
            (Get-Content -Path (Join-Path $sub 'left-behind.tmp') -Raw).Trim() | Should -BeExactly 'upstream file'
        }

        It 'previews clean when an ignored directory sits where the target tree has a directory (exit 0)' {
            $a = New-DryRunRepo -Root $script:root -WithSubmodule -AdvanceSubmodule -FetchUpstream -FetchSubmodule
            $sub = Join-Path $a 'mcps/internal'
            $gitDir = (& git -C $sub rev-parse --absolute-git-dir).Trim()
            Add-Content -Path (Join-Path $gitDir 'info/exclude') -Value 'sub/'
            New-Item -ItemType Directory -Path (Join-Path $sub 'sub') -Force | Out-Null
            Set-Content -Path (Join-Path $sub 'sub/own.log') -Value 'ignored content'

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 0 -Because $text
            $text | Should -Not -Match 'ignored path'
            $text | Should -Match 'no untracked file, no ignored file and no local tracked change collides with the tree of'
            $text | Should -Match 'preview complete; no write performed'
            (Get-Content -Path (Join-Path $sub 'sub/own.log') -Raw).Trim() | Should -BeExactly 'ignored content'
        }

        It 'stops on an ignored directory sitting where the target tree has a file (exit 1)' {
            $a = New-DryRunRepo -Root $script:root -WithSubmodule -AdvanceSubmodule -FetchUpstream -FetchSubmodule
            $sub = Join-Path $a 'mcps/internal'
            $gitDir = (& git -C $sub rev-parse --absolute-git-dir).Trim()
            Add-Content -Path (Join-Path $gitDir 'info/exclude') -Value 'left-behind.tmp/'
            New-Item -ItemType Directory -Path (Join-Path $sub 'left-behind.tmp') -Force | Out-Null
            Set-Content -Path (Join-Path $sub 'left-behind.tmp/inner.txt') -Value 'ignored content'

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 1 -Because $text
            $text | Should -Match '1 ignored path\(s\) the checkout of'
            $text | Should -Match 'overwrite: left-behind\.tmp \(ignored directory; a file of the target tree has this path\)'
            $text | Should -Not -Match 'overwrite: left-behind\.tmp/inner'
            Test-Path (Join-Path $sub 'left-behind.tmp/inner.txt') | Should -BeTrue
        }

        It 'stops on an ignored file under a collapsed ignored directory that the target tree also holds as a directory (exit 1)' {
            # Review myia-ai-01 (18/12 20:52Z), point of po-2023 (20:11Z): once the
            # whole directory is ignored, --directory lists `sub/` alone; a target
            # directory at the same path is no collision for the directory, and
            # nothing had looked inside -- the preview said clean (exit 0) while the
            # checkout replaces the ignored `sub/s.txt`.
            $a = New-DryRunRepo -Root $script:root -WithSubmodule -AdvanceSubmodule -FetchUpstream -FetchSubmodule
            $sub = Join-Path $a 'mcps/internal'
            $gitDir = (& git -C $sub rev-parse --absolute-git-dir).Trim()
            Add-Content -Path (Join-Path $gitDir 'info/exclude') -Value 'sub/'
            New-Item -ItemType Directory -Path (Join-Path $sub 'sub') -Force | Out-Null
            Set-Content -Path (Join-Path $sub 'sub/s.txt') -Value 'my ignored file'
            Set-Content -Path (Join-Path $sub 'sub/own.log') -Value 'ignored content'
            # The premise, read on the runner: the directory is collapsed to one line.
            @(& git -C $sub ls-files --others -i --exclude-standard --directory).Count | Should -Be 1

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 1 -Because $text
            $text | Should -Match '1 ignored path\(s\) the checkout of [0-9a-f]{40} would overwrite or delete without stopping'
            $text | Should -Match 'overwrite: sub/s\.txt \(ignored file; a file of the target tree has this path\)'
            $text | Should -Not -Match 'overwrite: sub/own\.log'
            $text | Should -Not -Match 'overwrite: sub \('
            $text | Should -Not -Match 'preview complete'
            (Get-Content -Path (Join-Path $sub 'sub/s.txt') -Raw).Trim() | Should -BeExactly 'my ignored file'

            # The premise, measured on the runner: git does not stop, it replaces the
            # nested file and leaves its ignored neighbour alone.
            $target = ((& git -C $a ls-tree origin/main mcps/internal) -split '\s+')[2]
            & git -C $sub checkout -q $target 2>$null
            $LASTEXITCODE | Should -Be 0
            (Get-Content -Path (Join-Path $sub 'sub/s.txt') -Raw).Trim() | Should -BeExactly 'in a directory'
            (Get-Content -Path (Join-Path $sub 'sub/own.log') -Raw).Trim() | Should -BeExactly 'ignored content'
        }

        It 'leaves both indexes byte-identical when their stat data is stale' {
            # Review myia-ai-01 (18/12 20:52Z): a plain `status --porcelain` refreshes
            # the index and writes it back. A tracked file touched without a change
            # makes the stale data; the preview must still write nothing.
            $a = New-DryRunRepo -Root $script:root -WithSubmodule -FetchUpstream
            $sub = Join-Path $a 'mcps/internal'
            $subGitDir = (& git -C $sub rev-parse --absolute-git-dir).Trim()
            (Get-Item (Join-Path $a '.gitmodules')).LastWriteTime = (Get-Date).AddSeconds(5)
            (Get-Item (Join-Path $sub 's.txt')).LastWriteTime = (Get-Date).AddSeconds(5)
            $parentIndexBefore = (Get-FileHash -Path (Join-Path $a '.git/index') -Algorithm SHA256).Hash
            $subIndexBefore = (Get-FileHash -Path (Join-Path $subGitDir 'index') -Algorithm SHA256).Hash

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 0 -Because $text
            $text | Should -Match 'mcps/internal worktree: 0 tracked change\(s\), 0 untracked entry\(ies\)'
            (Get-FileHash -Path (Join-Path $a '.git/index') -Algorithm SHA256).Hash | Should -BeExactly $parentIndexBefore
            (Get-FileHash -Path (Join-Path $subGitDir 'index') -Algorithm SHA256).Hash | Should -BeExactly $subIndexBefore

            # The premise, measured on the runner: the plain form does rewrite the
            # submodule index on the same stale data.
            (Get-Item (Join-Path $sub 's.txt')).LastWriteTime = (Get-Date).AddSeconds(10)
            & cmd /c "git -C ""$sub"" status --porcelain 2>nul" | Out-Null
            (Get-FileHash -Path (Join-Path $subGitDir 'index') -Algorithm SHA256).Hash | Should -Not -BeExactly $subIndexBefore
        }

        It 'says the real pull would merge when main holds local-only commits (exit 0)' {
            # Review myia-ai-01 (18/12 20:52Z): with local-only commits the preview
            # exits 0 while the real `pull --no-rebase` merges into main. Said in the
            # output; the exit code stays.
            $a = New-DryRunRepo -Root $script:root -FetchUpstream -LocalCommit
            $headBefore = (& git -C $a rev-parse HEAD).Trim()

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 0 -Because $text
            $text | Should -Match 'the pull would bring 1 commit\(s\) to HEAD and leave 1 local-only'
            $text | Should -Match 'main holds 1 commit\(s\) that origin lacks and lacks 1: the real run \(pull --no-rebase --autostash\) would MERGE them into main'
            $text | Should -Match 'preview complete; no write performed'
            (& git -C $a rev-parse HEAD).Trim() | Should -BeExactly $headBefore
            @(& git -C $a rev-list --count origin/main..HEAD).Count | Should -Be 1
        }

        It 'keeps the main-branch precondition (exit 1 off main)' {
            $a = New-DryRunRepo -Root $script:root
            & git -C $a checkout -q -b feature 2>$null

            $text = Invoke-DryRun -Repo $a

            $script:dryCode | Should -Be 1 -Because $text
            # Windows PowerShell wraps error text at the console width, inside the phrase when the path is long (#5622).
            ($text -replace '\s+', ' ') | Should -Match 'must run from main'
        }
    }

    # #5658: myia-po-2025 lost two cycles on 22-23/12. Its session directory had stayed in a
    # worktree of mcps/internal, and the default root was read from the current directory:
    # every run was refused, and nothing in the cycle could change the directory.
    # The fixture clone is on a branch that is not main, so the script stops at its branch
    # check, before the disk check and the network. The message names the branch it read,
    # hence the repository it chose.
    Context 'finds its own clone from any directory (#5658)' -Skip:($env:OS -ne 'Windows_NT') {
        BeforeAll {
            $scripts = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
            $clone = Join-Path $TestDrive 'clone'
            $other = Join-Path $TestDrive 'other'
            foreach ($repo in @(@($clone, 'the-clone'), @($other, 'the-directory'))) {
                & git init -q $repo[0] *> $null
                & git -C $repo[0] checkout -q -b $repo[1] *> $null
                & git -C $repo[0] -c user.name=t -c user.email=t@t commit -q --allow-empty -m x *> $null
                if ($LASTEXITCODE -ne 0) { throw "fixture commit failed in $($repo[0]) (exit $LASTEXITCODE)" }
            }
            New-Item -ItemType Directory -Force "$clone/scripts/claude", "$clone/scripts/common" | Out-Null
            Copy-Item "$scripts/claude/executor-preflight.ps1" "$clone/scripts/claude/"
            Copy-Item "$scripts/common/executor-blockage-state.ps1", "$scripts/common/jsonl-tail-scan.ps1", "$scripts/common/claude-login-expiry.ps1" "$clone/scripts/common/"

            function Invoke-From {
                param([string]$Directory, [string[]]$Extra = @())
                Push-Location $Directory
                try {
                    $out = @(& $psExe -NoProfile -ExecutionPolicy Bypass -File "$clone/scripts/claude/executor-preflight.ps1" -DryRun @Extra 2>&1 | ForEach-Object { "$_" })
                    $script:dryCode = $LASTEXITCODE
                } finally { Pop-Location }
                # Both engines wrap an error at the console width; 7.x adds colours and a margin bar
                return (($out -join ' ') -replace '\x1b\[[\d;]*m', '' -replace '[\s|]+', ' ')
            }
        }

        It 'reads its own clone when the current directory is another repository' {
            $text = Invoke-From $other
            $script:dryCode | Should -Be 1
            $text | Should -Match "not 'the-clone'"
            $text | Should -Not -Match "'the-directory'"
        }

        It 'reads its own clone when the current directory is no repository at all' {
            $plain = Join-Path $TestDrive 'plain'
            New-Item -ItemType Directory -Force $plain | Out-Null
            Invoke-From $plain | Should -Match "not 'the-clone'"
        }

        It 'still obeys an explicit -RepoRoot' {
            Invoke-From $clone @('-RepoRoot', $other) | Should -Match "not 'the-directory'"
        }

        It 'names the way out when -RepoRoot is detached, as a submodule is' {
            & git -C $other checkout -q --detach *> $null
            try {
                $text = Invoke-From $clone @('-RepoRoot', $other)
            } finally { & git -C $other checkout -q 'the-directory' *> $null }
            $text | Should -Match 'full path, without -RepoRoot'
        }
    }
}
