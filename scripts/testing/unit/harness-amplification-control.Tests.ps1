<#
.SYNOPSIS
    Guards the turn-local routing and observation contract introduced by #3647.
#>

Describe 'Harness amplification control contract' {
    BeforeAll {
        $repoRoot = (Resolve-Path "$PSScriptRoot\..\..\..").Path
        # #5627 : `.claude/commands/executor.md` was a second copy of the
        # executor contract. It is a pointer to the skill since then, so the
        # skill is the carrier and the command is checked as a pointer.
        $carrierPaths = @(
            '.claude/commands/coordinate.md',
            '.claude/skills/executor/SKILL.md',
            '.claude/configs/user-global-claude.md'
        )
        $carriers = @{}
        foreach ($relativePath in $carrierPaths) {
            $carriers[$relativePath] = Get-Content (Join-Path $repoRoot $relativePath) -Raw
        }
        $command = Get-Content (Join-Path $repoRoot '.claude/commands/executor.md') -Raw
        $script:ci = Get-Content (Join-Path $repoRoot '.github/workflows/ci.yml') -Raw

        function Get-AmplificationContractViolations {
            param([Parameter(Mandatory = $true)][string]$Text)

            $violations = @()
            if ($Text -match '(?i)2\s*-\s*3\s+t[aâ]ches\s+substantielles.*session\s+minimum') {
                $violations += 'numeric task quota'
            }
            if ($Text -notmatch '(?i)always-pick-next') { $violations += 'always-pick-next' }
            if ($Text -notmatch 'WAIT_FOR' -or $Text -notmatch 'RESUME_WHEN') { $violations += 'named resume condition' }
            if ($Text -notmatch '(?i)un seul observateur') { $violations += 'single observer' }
            if ($Text -notmatch '(?i)(pas de polling|aucun polling|ne (jamais poller|pas ajouter de polling))') { $violations += 'no concurrent polling' }
            if ($Text -notmatch '(?i)(cancelled|annulation)' -or
                $Text -notmatch '(?i)timeout' -or
                $Text -notmatch '(?i)terminaison inattendue') {
                $violations += 'terminal outcomes'
            }
            if ($Text -notmatch 'session_id') { $violations += 'session attribution' }
            if ($Text -notmatch '(?i)(parent_session_id|parent/sous-agent)') { $violations += 'parent/subagent attribution' }
            if ($Text -notmatch '3-5 lignes par defaut') { $violations += 'bounded communication' }
            # Two per-cycle floors were removed on 2026-10-30 after reappearing
            # between the 07/10 inventory and now: nothing guarded their absence.
            if ($Text -match '(?i)[≥>]=?\s*1\s*artefacts?\s*(/|par)\s*cycle') { $violations += 'per-cycle artefact quota' }
            if ($Text -match '(?i)apr[eè]s\s+chaque\s+action\s+majeure') { $violations += 'per-action reporting quota' }
            # #3647 follow-up (30/10): the security reads are enumerated ONCE, in
            # the shared detail doc. A carrier that re-lists them keeps a second
            # copy — two copies drift, and the stale one is the one read.
            # Patterns are ASCII-safe (no accented literal): a mojibake pattern
            # under PS 5.1 would die silently.
            $readMarkers = @(
                '(?i)surface compl\S*te (?:de la )?PR',
                '(?i)fraicheur avant livraison',
                "(?i)assertion d.identit\S* dans la commande qui agit",
                '(?i)v\S*rification post.action',
                '(?i)relecture diff\S*e (?:d.une|de) fermeture'
            )
            $readCopies = 0
            foreach ($marker in $readMarkers) {
                if ($Text -match $marker) { $readCopies += 1 }
            }
            if ($readCopies -ge 2) { $violations += 'security reads duplicated in a carrier' }
            return $violations
        }

        # The turn-exit clause belongs to the COORDINATOR ONLY: a worker with
        # available capacity must move to another suffering issue, so requiring
        # it in every carrier would be wrong. It is therefore a separate check
        # on the coordinator command, not an addition to the shared contract.
        function Get-CoordinatorTurnExitViolations {
            param([Parameter(Mandatory = $true)][string]$Text)

            $violations = @()
            if ($Text -notmatch '(?i)sortie de tour') { $violations += 'coordinator turn exit' }
            if ($Text -notmatch '(?i)prochain cron est la frontiere de fraicheur') {
                $violations += 'freshness boundary'
            }
            if ($Text -notmatch '(?i)always-pick-next.{0,12}reste obligatoire') {
                $violations += 'no blanket stop'
            }
            if ($Text -notmatch '(?i)evenement de reprise') { $violations += 'event-gated revisit' }
            return $violations
        }
    }

    It 'enforces the complete contract in every active carrier' {
        foreach ($relativePath in $carrierPaths) {
            $violations = @(Get-AmplificationContractViolations -Text $carriers[$relativePath])
            $violations | Should -BeNullOrEmpty -Because "$relativePath is loaded independently"
        }
    }

    It 'makes every guarded carrier retrigger unit-pester on main pushes' {
        # #5664: on.push carries no paths filter, so every push on main runs the
        # whole CI and each guarded carrier retriggers unit-pester by construction.
        $ci | Should -Not -Match '(?m)^[ \t]+paths:'
        $ci | Should -Match '(?m)^  push:\r?\n    branches: \[main\]\r?\n'
    }

    It 'rejects a reintroduced numeric production quota' {
        # #5627 : the mutant is built on the skill, the carrier of the
        # executor contract since the command became a pointer.
        $mutant = $carriers['.claude/skills/executor/SKILL.md'] + "`nObjectif : 2-3 taches substantielles par session minimum.`n"
        @(Get-AmplificationContractViolations -Text $mutant) | Should -Contain 'numeric task quota'
    }

    It 'rejects a reintroduced per-cycle artefact quota' {
        $mutant = $carriers['.claude/skills/executor/SKILL.md'] + "`n- Anti-spam : $([char]0x2265)1 artefact/cycle sinon [INFO].`n"
        @(Get-AmplificationContractViolations -Text $mutant) | Should -Contain 'per-cycle artefact quota'
    }

    It 'rejects a reintroduced per-action reporting quota' {
        $mutant = $carriers['.claude/skills/executor/SKILL.md'] + "`nRapporter la progression apr$([char]0x00E8)s chaque action majeure.`n"
        @(Get-AmplificationContractViolations -Text $mutant) | Should -Contain 'per-action reporting quota'
    }

    It 'keeps the security reads enumerated once, in the shared detail doc' {
        # AC3 of #3647: the enumeration used to live only in the coordinator file,
        # so a worker applying the ledger could not find its own boundary.
        $detail = Get-Content (Join-Path $repoRoot 'docs/harness/global-rules-detail.md') -Raw
        foreach ($needle in @(
            'Lectures de s\S*curit\S* \(jamais retir\S*es\)',
            'surface compl\S*te de la PR',
            'assertion d.identit\S* dans la commande qui agit',
            'relecture diff\S*e d.une fermeture'
        )) {
            $detail | Should -Match $needle
        }
        foreach ($worker in @(
            '.claude/skills/executor/SKILL.md',
            '.claude/commands/coordinate.md'
        )) {
            $carriers[$worker] | Should -Match 'global-rules-detail\.md' -Because "$worker must point at the single enumeration"
        }
        # #5627 : the command is a pointer, not a carrier ; it must hand over to
        # the carrier that points at the single enumeration.
        $command | Should -Match 'skills[\\/]executor[\\/]SKILL\.md' -Because 'the command must hand over to the carrier of the enumeration'
    }

    It 'rejects a carrier that re-lists the security reads instead of pointing at them' {
        # The coordinator file kept its own copy of the enumeration (found
        # 30/10, after the enumeration had been centralised for the workers).
        # Two copies drift — the stale one is the one that gets read.
        $mutant = $carriers['.claude/skills/executor/SKILL.md'] + "`n- supprimer une lecture de securite : surface complete de PR avant review/merge, fraicheur avant`n  livraison, assertion d'identite dans la commande qui agit, verification post-action, relecture`n  differee de fermeture.`n"
        @(Get-AmplificationContractViolations -Text $mutant) | Should -Contain 'security reads duplicated in a carrier'
    }

    It 'rejects concurrent polling in place of the single observer' {
        $source = $carriers['.claude/skills/executor/SKILL.md']
        $mutant = $source.Replace('un seul observateur', 'plusieurs observateurs')
        $mutant | Should -Not -Be $source
        @(Get-AmplificationContractViolations -Text $mutant) | Should -Contain 'single observer'
    }

    It 'rejects machine-only attribution' {
        $source = $carriers['.claude/configs/user-global-claude.md']
        $mutant = $source.Replace('session_id', 'machine_id')
        $mutant | Should -Not -Be $source
        @(Get-AmplificationContractViolations -Text $mutant) | Should -Contain 'session attribution'
    }

    It 'bounds the coordinator turn exit and keeps the no-blanket-stop guard' {
        $violations = @(Get-CoordinatorTurnExitViolations -Text $carriers['.claude/commands/coordinate.md'])
        $violations | Should -BeNullOrEmpty -Because 'the coordinator must be able to stop once its lanes are provisioned and only marginal work remains'
    }

    It 'rejects a coordinator stop rule that becomes a blanket permission to finish' {
        # The user steering of 14/09 forbids exactly this mutation: deleting
        # always-pick-next and calling the result "the coordinator may stop".
        $source = $carriers['.claude/commands/coordinate.md']
        $mutant = $source -replace '(?i)`?always-pick-next`?.{0,12}reste obligatoire', 'le coordinateur peut terminer'
        $mutant | Should -Not -Be $source
        @(Get-CoordinatorTurnExitViolations -Text $mutant) | Should -Contain 'no blanket stop'
    }
}
