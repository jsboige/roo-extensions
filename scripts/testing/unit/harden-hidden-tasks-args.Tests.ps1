# Pester 5 tests for the ARGUMENT-path audit of harden-hidden-tasks (constat #5215).
#
# Measured defect (web1, c.902, #4596): three hardened tasks carried an obsolete RooSync
# store root as an ARGUMENT (`-ArchiveTo ...`). The launcher audit searched targets by
# FILE EXTENSION (.ps1, .exe...); a directory has none, so the argument was never read --
# and because the old Drive tree was still mounted, the stale root also passed any
# existence check. The task looked healthy while writing where the fleet had moved away.
#
# These tests are pure: the functions live in harden-hidden-tasks.lib.ps1 and take the
# text and the current root as parameters. No scheduled task is read or registered, no
# filesystem is touched -- the suite runs on the CI ubuntu runner (unit-pester job) as
# well as on a Windows seat.
BeforeAll {
    $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
    . (Join-Path $projectRoot "scripts/scheduling/harden-hidden-tasks.lib.ps1")
    $script:mainPath = Join-Path $projectRoot "scripts/scheduling/harden-hidden-tasks.ps1"
    $script:mainText = Get-Content $script:mainPath -Raw
    # The exact shape a hardened launcher freezes: executable quoted through doubled
    # VBScript quotes, options, then a STORE ROOT passed as a directory argument.
    $script:vbsLine = 'rc = sh.Run("""C:\Program Files\PowerShell\7\pwsh.exe"" -NoProfile -File D:\maint\rotate-scheduling-logs.ps1 -ArchiveTo G:\My Drive\.shared-state\archive", 0, True)'
}

Describe "Get-SharedStateRootLiteral (#5215)" {
    It "extracts the store root of a DIRECTORY argument from a real launcher line" {
        # The file target (D:\...\rotate-scheduling-logs.ps1) sits LEFT of the root: the
        # literal must start at the last path root of the capture, not at the first.
        $roots = @(Get-SharedStateRootLiteral -Text $script:vbsLine)
        $roots.Count | Should -Be 1
        $roots[0] | Should -Be 'G:/My Drive/.shared-state'
    }

    It "stops at the marker: what is written UNDER the root is not part of it" {
        $roots = @(Get-SharedStateRootLiteral -Text '-ArchiveTo G:\store\.shared-state\archive\2026\12')
        $roots.Count | Should -Be 1
        $roots[0] | Should -Be 'G:/store/.shared-state'
    }

    It "unifies separators and trims a trailing one" {
        $roots = @(Get-SharedStateRootLiteral -Text '-SharedStatePath "G:/store/.shared-state/"')
        $roots[0] | Should -Be 'G:/store/.shared-state'
    }

    It "keeps the marker's own case (comparison is case-insensitive, not rewriting)" {
        $roots = @(Get-SharedStateRootLiteral -Text 'C:\.SHARED-STATE\x')
        $roots[0] | Should -Be 'C:/.SHARED-STATE'
    }

    It "returns every distinct root, deduplicated (two spellings of the same root count once)" {
        $roots = @(Get-SharedStateRootLiteral -Text '-A C:\one\.shared-state -B D:\two\.shared-state -C c:/one/.shared-state')
        $roots.Count | Should -Be 2
        $roots[0] | Should -Be 'C:/one/.shared-state'
        $roots[1] | Should -Be 'D:/two/.shared-state'
    }

    It "accepts a UNC root" {
        $roots = @(Get-SharedStateRootLiteral -Text '-ArchiveTo \\server\share\.shared-state\archive')
        $roots[0] | Should -Be '//server/share/.shared-state'
    }

    It "refuses a RELATIVE .shared-state (it would match a comment's prose)" {
        $relative = @(Get-SharedStateRootLiteral -Text 'the .shared-state folder of the store')
        $relative.Count | Should -Be 0
    }

    It "returns nothing for a line with no store path" {
        @(Get-SharedStateRootLiteral -Text '-NoProfile -File D:\maint\x.ps1').Count | Should -Be 0
    }

    It "returns nothing for empty or whitespace input" {
        @(Get-SharedStateRootLiteral -Text '').Count | Should -Be 0
        @(Get-SharedStateRootLiteral -Text '   ').Count | Should -Be 0
    }
}

Describe "Get-SharedStateRootDrift (#5215)" {
    It "a root equal to the current one (separators and case ignored) is not a drift" {
        $d = Get-SharedStateRootDrift -Text $script:vbsLine -CurrentRoot 'g:/my drive/.SHARED-STATE'
        $d.Checked | Should -BeTrue
        $d.Foreign.Count | Should -Be 0
    }

    It "a trailing separator on the current root does not create a false drift" {
        $d = Get-SharedStateRootDrift -Text $script:vbsLine -CurrentRoot 'G:\My Drive\.shared-state\'
        $d.Checked | Should -BeTrue
        $d.Foreign.Count | Should -Be 0
    }

    It "a DIFFERENT root is reported, whether or not it still exists on disk" {
        $d = Get-SharedStateRootDrift -Text $script:vbsLine -CurrentRoot 'G:\My Drive\.shared-state-v2'
        $d.Checked | Should -BeTrue
        $d.Foreign.Count | Should -Be 1
        $d.Foreign[0] | Should -Be 'G:/My Drive/.shared-state'
    }

    It "with the current root AND an obsolete one, only the obsolete one is foreign" {
        $line = '-A G:\now\.shared-state\archive -B G:\old\.shared-state\archive'
        $d = Get-SharedStateRootDrift -Text $line -CurrentRoot 'G:\now\.shared-state'
        $d.Foreign.Count | Should -Be 1
        $d.Foreign[0] | Should -Be 'G:/old/.shared-state'
    }

    It "an UNKNOWN current root marks the check unchecked and invents no finding" {
        # 'Not checked' must never read as 'compliant': Roots still lists what was read so
        # the caller can publish the denominator, but Foreign stays empty by construction.
        $d = Get-SharedStateRootDrift -Text $script:vbsLine -CurrentRoot ''
        $d.Checked | Should -BeFalse
        $d.Roots.Count | Should -Be 1
        $d.Foreign.Count | Should -Be 0
    }

    It "a whitespace current root is unknown too" {
        (Get-SharedStateRootDrift -Text $script:vbsLine -CurrentRoot '   ').Checked | Should -BeFalse
    }
}

Describe "harden-hidden-tasks.ps1 wiring (#5215)" {
    It "compares launcher roots against the seat's ROOSYNC_SHARED_PATH" {
        $script:mainText | Should -Match 'ROOSYNC_SHARED_PATH'
        $script:mainText | Should -Match 'Get-SharedStateRootDrift -Text \$vbsText -CurrentRoot \$currentSharedRoot'
    }

    It "tags every audit finding with a Kind, so the exit rule can tell them apart" {
        $script:mainText | Should -Match "Kind = 'root-drift'"
        ([regex]::Matches($script:mainText, "Kind = 'stale-target'")).Count | Should -Be 4
    }

    It "publishes an explicit UNVERIFIED line instead of a silent green" {
        $script:mainText | Should -Match 'NON VERIFIES'
    }
}
