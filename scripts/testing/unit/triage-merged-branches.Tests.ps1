# triage-merged-branches.Tests.ps1 - Pester 5: what the local triage may delete, and what it must keep (#5400).
#
# The script used to delete, with `git branch -D` and no copy, any local branch whose NAME was the
# head of a merged PR. A branch that had moved since the merge went with its undelivered commits
# (5 name matches out of 274 on four real clones, 31/12). These tests pin the proof on the COMMIT,
# the verified bundle that must exist before any -D, and the default branch read from the clone.
#
# Every case runs the real script in a CHILD process, on a throwaway repository, with a `gh` stub
# placed first on PATH: no network, no real branch.
#
# Run: powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/triage-merged-branches.Tests.ps1

BeforeAll {
    $script:RepoRoot = (git -C "$PSScriptRoot/../../.." rev-parse --show-toplevel).Trim()
    $script:Script = Join-Path $script:RepoRoot 'scripts/git/triage-merged-branches.ps1'
    $script:HostIsWindows = ($PSVersionTable.PSEdition -eq 'Desktop') -or ($PSVersionTable.Platform -eq 'Win32NT')
    $script:PsExe = (Get-Process -Id $PID).Path
    $script:Root = Join-Path ([System.IO.Path]::GetTempPath()) ('triage-local-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
    New-Item -ItemType Directory -Path $script:Root -Force | Out-Null
    $script:Accent = 'b/caf' + [char]0x00E9

    function Invoke-TestGit {
        # In its own scope: git writes notices on stderr, which 5.1 would turn into errors.
        param([string]$Dir, [string[]]$GitArgs)
        $ErrorActionPreference = 'Continue'
        $out = & git -C $Dir -c user.name=t -c user.email=t@example.invalid -c commit.gpgsign=false -c core.autocrlf=false @GitArgs 2>$null
        return "$out".Trim()
    }

    function Add-TestCommit {
        param([string]$Dir, [string]$File)
        [System.IO.File]::WriteAllText((Join-Path $Dir $File), "$File`n")
        Invoke-TestGit $Dir @('add', $File) | Out-Null
        Invoke-TestGit $Dir @('commit', '-q', '-m', $File) | Out-Null
        return Invoke-TestGit $Dir @('rev-parse', 'HEAD')
    }

    # One repository per test: the default branch is `master`, on purpose.
    function New-Fixture {
        $dir = Join-Path $script:Root ([guid]::NewGuid().ToString('N').Substring(0, 8))
        $origin = Join-Path $dir 'origin.git'; $clone = Join-Path $dir 'clone'; $bundles = Join-Path $dir 'bundles'
        New-Item -ItemType Directory -Path $origin, $clone, $bundles -Force | Out-Null
        Invoke-TestGit $origin @('init', '-q', '--bare') | Out-Null
        Invoke-TestGit $origin @('symbolic-ref', 'HEAD', 'refs/heads/master') | Out-Null
        Invoke-TestGit $clone @('init', '-q') | Out-Null
        Invoke-TestGit $clone @('symbolic-ref', 'HEAD', 'refs/heads/master') | Out-Null
        Invoke-TestGit $clone @('remote', 'add', 'origin', $origin) | Out-Null
        $first = Add-TestCommit $clone 'one.txt'
        $base = Add-TestCommit $clone 'two.txt'
        Invoke-TestGit $clone @('push', '-q', '-u', 'origin', 'master') | Out-Null
        Invoke-TestGit $clone @('remote', 'set-head', 'origin', 'master') | Out-Null

        $tips = @{}
        Invoke-TestGit $clone @('branch', 'a/in-default', $first) | Out-Null
        foreach ($name in 'b/same', 'b/behind', 'b/moved', 'b/headless', 'b/unknown', 'b/held', $script:Accent) {
            Invoke-TestGit $clone @('checkout', '-q', '-b', $name, $base) | Out-Null
            $tips[$name] = Add-TestCommit $clone (($name -replace '[^a-z]', '_') + '.txt')
        }
        # behind: the PR received one more commit than the local branch.
        Invoke-TestGit $clone @('checkout', '-q', '-b', 'tmp', 'b/behind') | Out-Null
        $behindHead = Add-TestCommit $clone 'behind-2.txt'
        # moved: the local branch received one more commit than the PR.
        $movedHead = $tips['b/moved']
        Invoke-TestGit $clone @('checkout', '-q', 'b/moved') | Out-Null
        $tips['b/moved'] = Add-TestCommit $clone 'moved-2.txt'
        Invoke-TestGit $clone @('checkout', '-q', 'master') | Out-Null
        Invoke-TestGit $clone @('update-ref', 'refs/keep/behind', $behindHead) | Out-Null
        Invoke-TestGit $clone @('branch', '-D', 'tmp') | Out-Null
        # A tag with the name of a branch: `refname:short` would print heads/b/same.
        Invoke-TestGit $clone @('tag', 'b/same', $first) | Out-Null
        Invoke-TestGit $clone @('worktree', 'add', '-q', (Join-Path $dir 'held'), 'b/held') | Out-Null

        $prs = @(
            @{ number = 1; ref = 'b/same'; sha = $tips['b/same'] }
            @{ number = 2; ref = 'b/behind'; sha = $behindHead }
            @{ number = 3; ref = 'b/moved'; sha = $movedHead }
            @{ number = 4; ref = 'b/headless'; sha = ('0123456789' * 4) }
            @{ number = 5; ref = 'b/held'; sha = $tips['b/held'] }
            @{ number = 6; ref = 'b/caf\u00e9'; sha = $tips[$script:Accent] }
        )
        $lines = $prs | ForEach-Object { '{"number":' + $_.number + ',"state":"closed","merged_at":"2026-12-01T10:00:00Z","head_ref":"' + $_.ref + '","head_sha":"' + $_.sha + '"}' }
        $shim = Join-Path $dir 'shim'
        New-Item -ItemType Directory -Path $shim -Force | Out-Null
        [System.IO.File]::WriteAllText((Join-Path $shim 'out.json'), (($lines -join "`n") + "`n"), [System.Text.Encoding]::ASCII)
        if ($script:HostIsWindows) {
            $body = "if (Test-Path (Join-Path `$PSScriptRoot 'fail.flag')) { exit 1 }`r`nGet-Content -LiteralPath (Join-Path `$PSScriptRoot 'out.json')`r`nexit 0`r`n"
            [System.IO.File]::WriteAllText((Join-Path $shim 'gh.ps1'), $body)
        } else {
            [System.IO.File]::WriteAllText((Join-Path $shim 'gh'), "#!/bin/sh`nd=`$(dirname `"`$0`")`n[ -f `"`$d/fail.flag`" ] && exit 1`ncat `"`$d/out.json`"`n")
            & chmod +x (Join-Path $shim 'gh')
        }
        return [pscustomobject]@{ Dir = $dir; Origin = $origin; Clone = $clone; Bundles = $bundles; Shim = $shim; Tips = $tips }
    }

    function Invoke-Triage {
        param($Fixture, [string[]]$Extra = @(), [string]$Suffix = '')
        $ErrorActionPreference = 'Continue'
        $path = $env:PATH
        try {
            $env:PATH = $Fixture.Shim + [System.IO.Path]::PathSeparator + $path
            $out = & $script:PsExe -NoProfile -ExecutionPolicy Bypass -File $script:Script -RepoPath "$($Fixture.Clone)$Suffix" -GhRepo o/r @Extra 2>&1
            $code = $LASTEXITCODE
        } finally { $env:PATH = $path }
        return [pscustomobject]@{ Code = $code; Text = (@($out | ForEach-Object { "$_" }) -join "`n") }
    }

    function Test-Branch {
        param($Fixture, [string]$Name)
        [bool](Invoke-TestGit $Fixture.Clone @('rev-parse', '--verify', '--quiet', "refs/heads/$Name"))
    }

    $script:Everything = @('a/in-default', 'b/same', 'b/behind', 'b/moved', 'b/headless', 'b/unknown', 'b/held', $script:Accent)
}

AfterAll {
    if ($script:Root -and (Test-Path -LiteralPath $script:Root)) { Remove-Item -LiteralPath $script:Root -Recurse -Force -ErrorAction SilentlyContinue }
}

Describe 'triage-merged-branches: classification (read only)' {
    BeforeAll { $script:F = New-Fixture; $script:R = Invoke-Triage $script:F }

    It 'reads the default branch from the clone, here master' {
        $script:R.Code | Should -Be 0
        $script:R.Text | Should -Match "default='master'"
        $script:R.Text | Should -Match 'merged-ancestor \(safe delete\)\s+: 1\b'
    }
    It 'proves a branch by its commit: same tip, or behind the head of the PR' {
        $script:R.Text | Should -Match 'squash-merged \(PR-proven\)\s+: 3\b'
        $script:R.Text | Should -Match 'b/same  \(PR #1\)'
        $script:R.Text | Should -Match 'b/behind  \(PR #2\)'
    }
    It 'names as moved a branch whose tip is not in the PR, or whose PR head is not here' {
        $script:R.Text | Should -Match 'moved since the merge \(leave\)\s+: 2\b'
        $script:R.Text | Should -Match 'b/moved  \(PR #3, tip '
        $script:R.Text | Should -Match 'b/headless  \(PR #4, tip '
    }
    It 'names the branch held by a worktree and leaves it out of every other class' {
        $script:R.Text | Should -Match 'in a worktree \(skip\)\s+: 1\b'
        $script:R.Text | Should -Not -Match 'b/held  \(PR'
    }
    It 'deletes nothing' {
        foreach ($name in $script:Everything) { Test-Branch $script:F $name | Should -BeTrue -Because $name }
    }
}

Describe 'triage-merged-branches: deletion' {
    It '-Execute alone removes only what the default branch holds' {
        $f = New-Fixture
        (Invoke-Triage $f @('-Execute')).Code | Should -Be 0
        Test-Branch $f 'a/in-default' | Should -BeFalse
        foreach ($name in ($script:Everything | Where-Object { $_ -ne 'a/in-default' })) { Test-Branch $f $name | Should -BeTrue -Because $name }
    }
    It 'refuses -IncludeSquashMerged without a bundle directory, before any deletion' {
        $f = New-Fixture
        $r = Invoke-Triage $f @('-Execute', '-IncludeSquashMerged')
        $r.Code | Should -Be 1
        $r.Text | Should -Match 'needs -BundleDir'
        foreach ($name in $script:Everything) { Test-Branch $f $name | Should -BeTrue -Because $name }
    }
    It 'removes the proven branches once bundled, keeps moved, unknown and held ones' {
        $f = New-Fixture
        # With the trailing separator that tab completion leaves.
        $r = Invoke-Triage $f @('-Execute', '-IncludeSquashMerged', '-BundleDir', $f.Bundles) -Suffix ([System.IO.Path]::DirectorySeparatorChar)
        $r.Code | Should -Be 0 -Because $r.Text
        foreach ($name in 'a/in-default', 'b/same', 'b/behind', $script:Accent) { Test-Branch $f $name | Should -BeFalse -Because $name }
        foreach ($name in 'b/moved', 'b/headless', 'b/unknown', 'b/held') { Test-Branch $f $name | Should -BeTrue -Because $name }

        # The copy is worth something only if it restores, in another clone, from the bundle alone.
        $bundle = @(Get-ChildItem -LiteralPath $f.Bundles -Filter '*.bundle')
        $bundle.Count | Should -Be 1
        $fresh = Join-Path $f.Dir 'fresh'
        Invoke-TestGit $f.Dir @('clone', '-q', $f.Origin, $fresh) | Out-Null
        foreach ($name in 'b/same', 'b/behind', $script:Accent) {
            Invoke-TestGit $fresh @('fetch', '-q', $bundle[0].FullName, "refs/heads/${name}:refs/heads/$name") | Out-Null
            Invoke-TestGit $fresh @('rev-parse', "refs/heads/$name") | Should -Be $f.Tips[$name]
        }
        $manifest = [System.IO.File]::ReadAllText(($bundle[0].FullName -replace '\.bundle$', '.tsv'))
        $manifest | Should -Match ([regex]::Escape("b/same`t$($f.Tips['b/same'])`tpr#1"))
        $manifest | Should -Match 'a/in-default\t[0-9a-f]{40}\tin origin/master'
    }
    It 'deletes nothing at all when the bundle cannot be written' {
        $f = New-Fixture
        # The commit stays readable, its tree is gone: the classes are right, the copy is impossible.
        $tree = Invoke-TestGit $f.Clone @('rev-parse', "$($f.Tips['b/same'])^{tree}")
        Remove-Item -LiteralPath (Join-Path $f.Clone (".git/objects/{0}/{1}" -f $tree.Substring(0, 2), $tree.Substring(2))) -Force
        $r = Invoke-Triage $f @('-Execute', '-IncludeSquashMerged', '-BundleDir', $f.Bundles)
        $r.Code | Should -Be 1
        $r.Text | Should -Match 'Nothing was deleted'
        foreach ($name in $script:Everything) { Test-Branch $f $name | Should -BeTrue -Because $name }
    }
    It 'says so, with exit 2, when the list of merged PRs cannot be read' {
        $f = New-Fixture
        New-Item -ItemType File -Path (Join-Path $f.Shim 'fail.flag') | Out-Null
        $r = Invoke-Triage $f
        $r.Code | Should -Be 2
        $r.Text | Should -Match 'squash-merged \(PR-proven\)\s+: 0\b'
    }
}
