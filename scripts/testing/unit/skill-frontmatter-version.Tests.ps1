# skill-frontmatter-version.Tests.ps1
#
# Guard: a skill's frontmatter `metadata.version` equals the version its
# body declares, and the comparison does not fall silent.
#
# Why: a skill body opens with a `**Version:**` line that carries its
# changelog; the frontmatter repeats the number for tools. Nothing compared
# the two, so a body bump left the frontmatter behind. Measured on main
# 5feb60c (2026-12-06): 3 of 9 skills disagreed -- debrief (2.0.0 / 2.2.0),
# executor (3.10.1 / 3.10.2, since #5137), pr-review (1.1.0 / 1.2.0).
#
# Contract (every .claude/skills/*/SKILL.md):
#   1. The frontmatter declares `version`.
#   2. When the body carries a `**Version:**` line, both versions are equal.
#      A body without that line is not compared (4 of 9 on 2026-12-06).
#   3. At least 5 skills are compared -- today's count of comparable skills,
#      so the margin is zero on purpose: dropping a comparable skill is a
#      deliberate act that must revisit this constant. A body line the
#      scanner cannot read shrinks the comparison silently; the finding
#      names every skill it no longer reads (the four non-comparable ones
#      included, so read the list against the shape of each skill).
#   Mutant controls prove the scanner sees a missing frontmatter, a missing
#   frontmatter version, both sides of a disagreement, and a comparison that
#   fell silent.
#
# Blind spot, on purpose: the number itself is not checked against git
# history or a changelog. Body lines of other shapes (`**Version :**`,
# `Version:` without bold, a leading `v`, an indented line) are not read,
# and the first `**Version:**` after the frontmatter wins even inside a code
# fence (no skill carries one on 2026-12-06). The comparison count is what
# makes a change of shape visible: it drops toward the minimum of 5.
#
# This file is pure ASCII on purpose (Windows PowerShell 5.1 reads a
# BOM-less script as ANSI).
#
# Run:  powershell -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/skill-frontmatter-version.Tests.ps1

Describe 'skill version - frontmatter equals the version the body declares' {

    BeforeAll {
        $script:repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path

        # The scanner works on an in-memory map (relative path -> text) so
        # the mutant controls can feed it fixtures. It reads every skill,
        # compares those with a body Version line, and reports each
        # disagreement with a line on each side.
        function Get-SkillVersionRead {
            param([hashtable]$Texts)

            $drift = @()
            $compared = @()
            foreach ($rel in ($Texts.Keys | Sort-Object)) {
                $text = $Texts[$rel]
                $front = [regex]::Match($text, '\A---[^\r\n]*\r?\n(.*?)\r?\n---[^\r\n]*(\r?\n|\z)', [System.Text.RegularExpressions.RegexOptions]::Singleline)
                if (-not $front.Success) {
                    $drift += "$rel has no frontmatter"
                    continue
                }
                $fm = [regex]::Match($front.Groups[1].Value, '(?m)^[ \t]+version:[ \t]*["'']?([A-Za-z0-9][A-Za-z0-9.\-]*)')
                if (-not $fm.Success) {
                    $drift += "$rel frontmatter declares no version"
                    continue
                }
                $body = $text.Substring($front.Length)
                $bd = [regex]::Match($body, '(?m)^\*\*Version:\*\*[ \t]*([0-9][A-Za-z0-9.\-]*)')
                if (-not $bd.Success) { continue }
                $compared += $rel

                $fmLine = 1 + ([regex]::Matches($text.Substring(0, $front.Groups[1].Index + $fm.Index), "`n")).Count
                $bdLine = 1 + ([regex]::Matches($text.Substring(0, $front.Length + $bd.Index), "`n")).Count
                if ($fm.Groups[1].Value -ne $bd.Groups[1].Value) {
                    $drift += "$rel frontmatter version $($fm.Groups[1].Value) ($rel`:$fmLine) differs from the body version $($bd.Groups[1].Value) ($rel`:$bdLine) - align the frontmatter on the body"
                }
            }
            return @{ Drift = $drift; Compared = $compared; Skills = @($Texts.Keys | Sort-Object) }
        }

        # Point 3: a comparison that reads too few skills is a mute guard.
        # Returns $null when enough skills were compared, else the message.
        function Get-SkillVersionMuteFinding {
            param([hashtable]$Read, [int]$MinCompared)

            if (@($Read.Compared).Count -ge $MinCompared) { return $null }
            $skipped = @($Read.Skills | Where-Object { $Read.Compared -notcontains $_ })
            $list = if ($skipped.Count -gt 0) { $skipped -join ', ' } else { 'none (no skill seen)' }
            return "only $(@($Read.Compared).Count) of $(@($Read.Skills).Count) skills compared (minimum $MinCompared); not compared: $list - a body **Version:** line the scanner cannot read makes this guard mute"
        }

        # Real repo content.
        $script:repoTexts = @{}
        $skillsDir = Join-Path $script:repoRoot '.claude/skills'
        foreach ($file in (Get-ChildItem -LiteralPath $skillsDir -Recurse -File -Filter 'SKILL.md')) {
            $rel = $file.FullName.Substring($script:repoRoot.Length).TrimStart('\', '/').Replace('\', '/')
            $script:repoTexts[$rel] = [System.IO.File]::ReadAllText($file.FullName)
        }

        # Fixture: a healthy two-skill tree the mutants start from. alpha
        # declares its version in both places (frontmatter line 5, body line
        # 10); beta only in the frontmatter.
        $script:healthy = @{
            '.claude/skills/alpha/SKILL.md' = "---`nname: alpha`nmetadata:`n  author: `"team`"`n  version: `"1.2.3`"`n---`n`n# Alpha`n`n**Version:** 1.2.3 (first)`n"
            '.claude/skills/beta/SKILL.md'  = "---`nname: beta`nmetadata:`n  version: '1.0.0'`n---`n`n# Beta`nbody without a version line`n"
        }
    }

    It 'the scan is not mute: it reads every skill of the repo, the executor skill included' {
        $script:repoTexts.Count | Should -BeGreaterThan 5
        $script:repoTexts.ContainsKey('.claude/skills/executor/SKILL.md') | Should -BeTrue
    }

    It 'every skill declares a frontmatter version, and it equals the version its body declares' {
        $drift = (Get-SkillVersionRead -Texts $script:repoTexts).Drift
        # The drift list IS the failure message: each entry names file:line on both sides.
        ($drift -join "`n") | Should -BeNullOrEmpty
    }

    It 'the comparison is not silent: at least 5 skills are compared' {
        # The finding IS the failure message: it names the skills that were not compared.
        $finding = Get-SkillVersionMuteFinding -Read (Get-SkillVersionRead -Texts $script:repoTexts) -MinCompared 5
        $finding | Should -BeNullOrEmpty
    }

    It 'an empty tree is reported as comparing no skill at all' {
        $finding = Get-SkillVersionMuteFinding -Read (Get-SkillVersionRead -Texts @{}) -MinCompared 5
        $finding | Should -Match 'only 0 of 0 skills compared \(minimum 5\); not compared: none \(no skill seen\)'
    }

    It 'a skill that declares its version in the frontmatter only is not compared, and is not counted' {
        $read = Get-SkillVersionRead -Texts $script:healthy
        @($read.Drift).Count | Should -Be 0
        @($read.Compared).Count | Should -Be 1
        $read.Compared[0] | Should -Be '.claude/skills/alpha/SKILL.md'
    }

    It 'line endings do not change the verdict: a CRLF fixture reports the same lines' {
        $crlf = @{}
        foreach ($rel in $script:healthy.Keys) { $crlf[$rel] = $script:healthy[$rel].Replace("`n", "`r`n") }
        @((Get-SkillVersionRead -Texts $crlf).Drift).Count | Should -Be 0

        $crlf['.claude/skills/alpha/SKILL.md'] = $crlf['.claude/skills/alpha/SKILL.md'].Replace('**Version:** 1.2.3', '**Version:** 2.0.0')
        ((Get-SkillVersionRead -Texts $crlf).Drift -join "`n") | Should -Match 'frontmatter version 1\.2\.3 \(.*alpha/SKILL\.md:5\) differs from the body version 2\.0\.0 \(.*alpha/SKILL\.md:10\)'
    }

    It 'MUTANT 1: a skill without frontmatter is reported' {
        $mutant = $script:healthy.Clone()
        $mutant['.claude/skills/alpha/SKILL.md'] = "# Alpha`nno frontmatter here`n"
        $drift = (Get-SkillVersionRead -Texts $mutant).Drift
        @($drift).Count | Should -Be 1
        $drift[0] | Should -Be '.claude/skills/alpha/SKILL.md has no frontmatter'
    }

    It 'MUTANT 2: a frontmatter without a version is reported' {
        $mutant = $script:healthy.Clone()
        $mutant['.claude/skills/alpha/SKILL.md'] = "---`nname: alpha`nmetadata:`n  author: `"team`"`n---`n`n# Alpha`n`n**Version:** 1.2.3 (first)`n"
        $drift = (Get-SkillVersionRead -Texts $mutant).Drift
        @($drift).Count | Should -Be 1
        $drift[0] | Should -Be '.claude/skills/alpha/SKILL.md frontmatter declares no version'
    }

    It 'MUTANT 3: a body bumped without its frontmatter is reported with file and line on both sides (the 2026-12-06 state)' {
        $mutant = $script:healthy.Clone()
        $mutant['.claude/skills/alpha/SKILL.md'] = $mutant['.claude/skills/alpha/SKILL.md'].Replace('**Version:** 1.2.3 (first)', "**Version:** 1.3.0 (bumped)`n**Precedent:** 1.2.3")
        $drift = (Get-SkillVersionRead -Texts $mutant).Drift
        @($drift).Count | Should -Be 1
        $drift[0] | Should -Match 'frontmatter version 1\.2\.3 \(.*alpha/SKILL\.md:5\) differs from the body version 1\.3\.0 \(.*alpha/SKILL\.md:10\)'
    }

    It 'MUTANT 4: a frontmatter ahead of its body is reported too' {
        $mutant = $script:healthy.Clone()
        $mutant['.claude/skills/alpha/SKILL.md'] = $mutant['.claude/skills/alpha/SKILL.md'].Replace('version: "1.2.3"', 'version: "9.9.9"')
        $drift = (Get-SkillVersionRead -Texts $mutant).Drift
        @($drift).Count | Should -Be 1
        $drift[0] | Should -Match 'frontmatter version 9\.9\.9 \(.*alpha/SKILL\.md:5\) differs from the body version 1\.2\.3 \(.*alpha/SKILL\.md:10\)'
    }

    It 'MUTANT 5: a comparison that fell silent is reported with the skills it no longer reads' {
        # The healthy fixture compares 1 of its 2 skills: below the minimum.
        $finding = Get-SkillVersionMuteFinding -Read (Get-SkillVersionRead -Texts $script:healthy) -MinCompared 5
        $finding | Should -Match 'only 1 of 2 skills compared \(minimum 5\); not compared: \.claude/skills/beta/SKILL\.md'

        # The real tree with every body line rewritten in a shape the scanner
        # cannot read: no disagreement is found, and only point 3 sees it.
        $mute = @{}
        foreach ($rel in $script:repoTexts.Keys) { $mute[$rel] = [regex]::Replace($script:repoTexts[$rel], '(?m)^\*\*Version:\*\*', '**Version :**') }
        $read = Get-SkillVersionRead -Texts $mute
        @($read.Drift).Count | Should -Be 0
        $finding = Get-SkillVersionMuteFinding -Read $read -MinCompared 5
        $finding | Should -Match "only 0 of $($script:repoTexts.Count) skills compared"
        $finding | Should -Match 'not compared: .*\.claude/skills/executor/SKILL\.md'
    }
}
