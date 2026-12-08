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

    # --- NanoClaw review of rx#5221, 08/12 (P2): a false red on a healthy ACTIVE task -------

    It "keeps a /-separated root whole when a ONE-LETTER directory sits inside it" {
        # `/x/` counted as a root start EVERYWHERE and the last one won:
        # `D:/home/u/.shared-state` fell back on `/u/.shared-state`, read as foreign to the
        # seat's root. A POSIX form is an ABSOLUTE root, not an internal fragment.
        $roots = @(Get-SharedStateRootLiteral -Text '-ArchiveTo "D:/home/u/.shared-state"')
        $roots.Count | Should -Be 1
        $roots[0] | Should -Be 'D:/home/u/.shared-state'
    }

    It "same with a one-letter component further down the path" {
        $roots = @(Get-SharedStateRootLiteral -Text '-ArchiveTo D:/a/b/.shared-state')
        $roots.Count | Should -Be 1
        $roots[0] | Should -Be 'D:/a/b/.shared-state'
    }

    It "same when the one-letter directory follows the drive letter at once" {
        # Passed BEFORE the fix as well: `/x/` STARTS inside the previous match `G:/`,
        # which the scan skips. Pinned, so that a rewrite of the start search cannot turn
        # it red -- measured in the red run of 08/12.
        $roots = @(Get-SharedStateRootLiteral -Text '-ArchiveTo "G:/x/.shared-state"')
        $roots.Count | Should -Be 1
        $roots[0] | Should -Be 'G:/x/.shared-state'
    }

    It "does not misread a one-letter directory of the EXECUTABLE as the root" {
        $line = 'rc = sh.Run("""C:/x/pwsh.exe"" -NoProfile -File D:\maint\rotate.ps1 -ArchiveTo D:/home/u/.shared-state", 0, True)'
        $roots = @(Get-SharedStateRootLiteral -Text $line)
        $roots.Count | Should -Be 1
        $roots[0] | Should -Be 'D:/home/u/.shared-state'
    }

    It "a POSIX-form root is whole too, and a later /x/ is not its start" {
        $roots = @(Get-SharedStateRootLiteral -Text '-ArchiveTo "/d/home/u/.shared-state"')
        $roots.Count | Should -Be 1
        $roots[0] | Should -Be '/d/home/u/.shared-state'
    }

    It "a POSIX-form root still counts when a file target sits left of it, unquoted" {
        # The POSIX form is a departure where a token STARTS (head of the capture, or after
        # a blank) -- nowhere else.
        $roots = @(Get-SharedStateRootLiteral -Text '-File D:\maint\x.ps1 -ArchiveTo /d/home/u/.shared-state')
        $roots.Count | Should -Be 1
        $roots[0] | Should -Be '/d/home/u/.shared-state'
    }

    It "a POSIX-form root with a blank inside is not taken for an option token" {
        # The option-token guard (see the NON-ABSOLUTE case below) needs a blank BEFORE
        # the token: `/d/My Drive/...` STARTS the literal, it is not an option.
        $roots = @(Get-SharedStateRootLiteral -Text '-ArchiveTo "/d/My Drive/.shared-state"')
        $roots.Count | Should -Be 1
        $roots[0] | Should -Be '/d/My Drive/.shared-state'
    }

    It "a SIBLING tree (.shared-state-old, .shared-state.bak) is a root of its own, under its FULL name" {
        # No boundary after the marker: the capture stopped at `.shared-state`, and a
        # brother of the store was read AS the store -- see the drift block for the silent
        # direction. Absorbed, it is a root in its own right, with the name one recognizes.
        $roots = @(Get-SharedStateRootLiteral -Text '-ArchiveTo "G:\Store\.shared-state-old"')
        $roots.Count | Should -Be 1
        $roots[0] | Should -Be 'G:/Store/.shared-state-old'
        $roots = @(Get-SharedStateRootLiteral -Text '-ArchiveTo "G:\Store\.shared-state.bak"')
        $roots.Count | Should -Be 1
        $roots[0] | Should -Be 'G:/Store/.shared-state.bak'
    }

    It "a marker at the very end of the text is still a root" {
        $roots = @(Get-SharedStateRootLiteral -Text '-ArchiveTo G:\Store\.shared-state')
        $roots.Count | Should -Be 1
        $roots[0] | Should -Be 'G:/Store/.shared-state'
    }

    It "a marker closed by a statement separator, a comma or a paren is still a root" {
        # `;`, `,` and `)` end a command-line token too: they are not part of a suffix, and
        # what they close is neither a sibling nor prose.
        $roots = @(Get-SharedStateRootLiteral -Text '-Command "Copy-Item x G:\store\.shared-state; (Get-Item G:\store\.shared-state).FullName"')
        $roots.Count | Should -Be 1
        $roots[0] | Should -Be 'G:/store/.shared-state'
    }

    It "a directory whose name STARTS with the marker is read under its full name, never truncated" {
        # Same missing boundary, other side: the capture stopped at `.shared-state-tools`
        # and printed the TOOL's directory as `D:/maint/.shared-state`. Still reported -- a
        # `.shared-state*` path that is not the seat's root is never blessed in silence --
        # but under the name the operator can recognize. The real root is read after it.
        $roots = @(Get-SharedStateRootLiteral -Text '-File D:\maint\.shared-state-tools\rotate.ps1 -ArchiveTo "G:\now\.shared-state"')
        $roots.Count | Should -Be 2
        $roots[0] | Should -Be 'D:/maint/.shared-state-tools'
        $roots[1] | Should -Be 'G:/now/.shared-state'
    }

    It "an apostrophe INSIDE a path does not hide the root (web1 review, 08/12)" {
        # The quote that closes the capture is the DELIMITING one; one between two path
        # characters belongs to the path. Excluded, it left this launcher without any root
        # read -- hence healthy.
        $roots = @(Get-SharedStateRootLiteral -Text '-ArchiveTo "D:\John''s\.shared-state\x"')
        $roots.Count | Should -Be 1
        $roots[0] | Should -Be "D:/John's/.shared-state"
    }

    It "a single-quoted absolute root is still a ROOT, not an unresolved mention" {
        # Guard: the delimiting apostrophes keep closing the capture, so the root is read
        # from its own departure and compared.
        $text = '-File D:\maint\x.ps1 -ArchiveTo ''G:\now\.shared-state'''
        $roots = @(Get-SharedStateRootLiteral -Text $text)
        $roots.Count | Should -Be 1
        $roots[0] | Should -Be 'G:/now/.shared-state'
        @(Get-SharedStateUnresolvedMention -Text $text).Count | Should -Be 0
    }

    It "a store written in NON-ABSOLUTE form after a left path is not a root" {
        # No departure of its own, so the capture ran from the tool's path. An option token
        # between the departure and the marker tells the two apart: this is a mention the
        # audit cannot compare (Get-SharedStateUnresolvedMention), not a root.
        @(Get-SharedStateRootLiteral -Text '-File D:\maint\x.ps1 -ArchiveTo %ProgramData%\.shared-state\archive').Count | Should -Be 0
    }
}

Describe "Get-SharedStateUnresolvedMention (#5215)" {
    # NanoClaw review 08/12 (P3): the denominator did not tell "nothing to report" from
    # "not read by the pattern". A store written in NON-ABSOLUTE form cannot be compared
    # to the seat's root -- it is published as such, it is not skipped.
    It "an ABSOLUTE literal is resolved: nothing unresolved" {
        @(Get-SharedStateUnresolvedMention -Text $script:vbsLine).Count | Should -Be 0
    }

    It "an environment-variable form is a mention the root pattern cannot resolve" {
        $u = @(Get-SharedStateUnresolvedMention -Text '-ArchiveTo "%ProgramData%\.shared-state\archive"')
        $u.Count | Should -Be 1
        $u[0] | Should -Be '%ProgramData%/.shared-state'
    }

    It "a PowerShell variable form is one too" {
        $u = @(Get-SharedStateUnresolvedMention -Text 'rc = sh.Run("""C:\pwsh.exe"" -File D:\x.ps1 -ArchiveTo ""$store\.shared-state\x""", 0, True)')
        $u.Count | Should -Be 1
        $u[0] | Should -Be '$store/.shared-state'
    }

    It "a relative form WITH A DIRECTORY is one" {
        $u = @(Get-SharedStateUnresolvedMention -Text '-SharedStatePath "..\store\.shared-state"')
        $u.Count | Should -Be 1
        $u[0] | Should -Be '../store/.shared-state'
    }

    It "the unquoted form, right after a left path: one mention, and no root" {
        $text = '-File D:\maint\x.ps1 -ArchiveTo %ProgramData%\.shared-state\archive'
        $u = @(Get-SharedStateUnresolvedMention -Text $text)
        $u.Count | Should -Be 1
        $u[0] | Should -Be '%ProgramData%/.shared-state'
        @(Get-SharedStateRootLiteral -Text $text).Count | Should -Be 0
    }

    It "a sibling (.shared-state-old) is an absolute root: resolved, so not a mention" {
        @(Get-SharedStateUnresolvedMention -Text '-ArchiveTo "G:\Store\.shared-state-old"').Count | Should -Be 0
    }

    It "the suffix is carried by the mention too (a sibling under a variable form)" {
        $u = @(Get-SharedStateUnresolvedMention -Text '-ArchiveTo "%ProgramData%\.shared-state-old\x"')
        $u.Count | Should -Be 1
        $u[0] | Should -Be '%ProgramData%/.shared-state-old'
    }

    It "what is written UNDER a resolved root is not a second mention" {
        $u = @(Get-SharedStateUnresolvedMention -Text '-ArchiveTo G:\now\.shared-state\archive\.shared-state\x')
        $u.Count | Should -Be 0
    }

    It "the BARE marker (.shared-state alone) is not read: indistinguishable from prose" {
        # Said in the report line, never counted: a comment's prose must not turn a
        # healthy launcher red.
        @(Get-SharedStateUnresolvedMention -Text '-SharedStatePath ".shared-state"').Count | Should -Be 0
        @(Get-SharedStateUnresolvedMention -Text 'the .shared-state folder of the store').Count | Should -Be 0
    }

    It "the drift verdict carries the unresolved mentions, compared or not" {
        $d = Get-SharedStateRootDrift -Text '-A G:\now\.shared-state -B %ProgramData%\.shared-state' -CurrentRoot 'G:\now\.shared-state'
        $d.Checked | Should -BeTrue
        $d.Roots.Count | Should -Be 1
        $d.Foreign.Count | Should -Be 0
        $d.Unresolved.Count | Should -Be 1
        $d.Unresolved[0] | Should -Be '%ProgramData%/.shared-state'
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

    It "a sibling whose name EXTENDS the seat's root is a drift, never a healthy launcher" {
        # The SILENT direction (web1 review 08/12): with the seat on `...\.shared-state`, the
        # truncated `...\.shared-state` read as equal -- a task writing into the old tree
        # was declared healthy, exit 0, nothing printed.
        $d = Get-SharedStateRootDrift -Text '-ArchiveTo "G:\Store\.shared-state-old\archive"' -CurrentRoot 'G:\Store\.shared-state'
        $d.Checked | Should -BeTrue
        $d.Foreign.Count | Should -Be 1
        $d.Foreign[0] | Should -Be 'G:/Store/.shared-state-old'
    }

    It "a seat root that is itself a variant is compared as written (no false red)" {
        # Mirror of the previous one: the seat moved to `...-v2`, the launcher too.
        $d = Get-SharedStateRootDrift -Text '-ArchiveTo "G:\Store\.shared-state-v2"' -CurrentRoot 'G:\Store\.shared-state-v2'
        $d.Checked | Should -BeTrue
        $d.Foreign.Count | Should -Be 0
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

Describe "Get-MaskedRootLabel (#5215)" {
    # web1 review 08/12: a green audit copied to a dashboard carried the tree identifier.
    It "prints the leaf and an 8-hex fingerprint, never the tree identifier" {
        $label = Get-MaskedRootLabel -Path 'G:\.shortcut-targets-by-id\FAKEid0123456789FAKEid0123456789\.shared-state\'
        $label | Should -Match '^\.shared-state \[empreinte [0-9a-f]{8}\]$'
        $label | Should -Not -Match 'shortcut|FAKE'
    }

    It "the same root spelled another way keeps the same label" {
        (Get-MaskedRootLabel -Path 'G:\Store\.shared-state') | Should -Be (Get-MaskedRootLabel -Path 'g:/store/.SHARED-STATE/')
    }

    It "two different roots get two different labels" {
        (Get-MaskedRootLabel -Path 'G:\a\.shared-state') | Should -Not -Be (Get-MaskedRootLabel -Path 'G:\b\.shared-state')
    }

    It "an unknown root says so" {
        Get-MaskedRootLabel -Path '' | Should -Be '(racine du siege inconnue)'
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

    It "an UNVERIFIED comparison reaches the exit code: 2, distinct from a finding's 1" {
        # NanoClaw review 08/12 (P3): red on screen but 0 for an automatic caller (cron,
        # CI). 1 stays reserved for a finding on an ACTIVE task, and wins when both apply.
        ([regex]::Matches($script:mainText, [regex]::Escape('if ($staleActive.Count -gt 0) { exit 1 }'))).Count | Should -Be 1
        ([regex]::Matches($script:mainText, [regex]::Escape('if ($failed -or $staleActive.Count -gt 0) { exit 1 }'))).Count | Should -Be 1
        ([regex]::Matches($script:mainText, [regex]::Escape('if ($rootCheckUnverified) { exit 2 }'))).Count | Should -Be 2
    }

    It "every NON-ABSOLUTE store mention marks the comparison unverified and reaches the report" {
        $script:mainText | Should -Match 'Unresolved\.Count -gt 0'
        $script:mainText | Should -Match '-Unresolved \$unresolvedStoreMentions'
    }

    It "the zero-literal line says what the pattern does NOT read" {
        $script:mainText | Should -Match 'LITTERAL ABSOLU'
    }

    It "the healthy comparison line prints the seat's root MASKED (leaf + fingerprint)" {
        # The findings keep the exact path: that is the one to re-point.
        $script:mainText | Should -Match 'comparee\(s\) a \{1\}\." -f \$RootsAudited, \(Get-MaskedRootLabel -Path \$CurrentRoot\)'
    }
}
