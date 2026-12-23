# Budget d'octets du corps des skills invoques — corps attaches apres compaction (#5627)
#
# Invariant teste : le corps d'un skill invoque est re-attache apres compaction, plafonne
# par le harnais a 20 000 caracteres (mesure #5627 / #5520 fixed-mass : 20 369 o attaches
# pour le skill executor ; au-dela le harnais coupe et l'agent ne voit qu'une partie du
# corps). Chaque lot de #5627 ABAISSE ce plafond dans la meme PR que son amincissement ;
# le relever exige une justification explicite (precedent #5039,
# rules-footprint-budget.Tests.ps1).
#
# Les octets sont comptes en LF-normalise (CRLF -> LF) : le test est agnostique au
# line-ending du checkout et ne mesure que le contenu.
#
# Releves de plafonds (normalises) :
#   2026-12-22, #5627 premiere part : executor/SKILL.md 37733 -> 16847 octets
#     (recits, mesures datees, historiques et rationaux deportes verbatim dans
#     docs/harness/reference/executor-skill-detailed.md ; imperatifs et formulations
#     epinglees par harness-amplification-control.Tests.ps1, executor-preflight-env-guard.Tests.ps1,
#     lane-antitarissement.Tests.ps1 et coordinator-cadence-single-source.Tests.ps1 intacts).
#     Plafond fixe a 16900.
#   2026-12-23, #5627 revue rx#5652 (ai-01, CHANGES_REQUESTED) : 16900 -> 17700 — quatre
#     imperatifs retablis dans le corps (formulations longues epinglees par
#     executor-preflight-escalation.Tests.ps1 et executor-preflight-deny-fallback.Tests.ps1 :
#     « N=3 formes absorbantes (#3605) », « sauf décision user consignée pour ce siège (#5365 »,
#     « sans `[ASK]` ni entrée registre »), + detail « occupe » du picker et « avec destinataire »
#     du ledger, + « patrouille d'issues stagnantes INTERDITE sans arbitrage utilisateur » ;
#     puis la phrase demandee par ai-01 sous rx#5652 (issue #5658 / PR #5660) : le pre-vol se
#     lance depuis tout repertoire par le chemin complet du script dans le clone principal.
#     Mesure : executor/SKILL.md 17617 octets normalises. Le plafond est releve avec sa raison
#     plutot que de couper un autre imperatif (consigne de la revue).
#
# Syntaxe Pester v5 — execute en CI par le job `unit-pester` via
# scripts/testing/run-pester-tests.ps1. Fonctionne sur pwsh Windows ET Linux.
#
# Usage:
#   pwsh -NoProfile -Command "Invoke-Pester -Path ./scripts/testing/unit/skill-body-budget.Tests.ps1 -Output Detailed"

BeforeAll {
    $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path

    function Get-NormalizedByteCount {
        param([string]$Path)
        $raw = [System.IO.File]::ReadAllBytes($Path)
        $text = [System.Text.Encoding]::UTF8.GetString($raw)
        # Retire un eventuel BOM (sinon il compterait 3 octets selon le checkout)
        $text = $text.TrimStart([char]0xFEFF)
        # Normalise CRLF -> LF : le plafond mesure le contenu, pas la configuration git
        $text = $text.Replace("`r`n", "`n")
        return [System.Text.Encoding]::UTF8.GetByteCount($text)
    }
}

Describe "Skill body budget (#5627)" {

    It "executor SKILL.md <= 17700 octets normalises (#5627, abaisse de 37733)" {
        $bytes = Get-NormalizedByteCount -Path (Join-Path $projectRoot ".claude/skills/executor/SKILL.md")
        $bytes | Should -BeLessOrEqual 17700
    }

    It "executor SKILL.md tient sous le plafond d'attachement de 20000 caracteres du harnais (#5627)" {
        # Au-dela, le harnais tronque le corps re-attache apres compaction : la fin du skill
        # (ledger, cadence, postcondition) disparait de la lecture de l'agent.
        $path = Join-Path $projectRoot ".claude/skills/executor/SKILL.md"
        $text = [System.Text.Encoding]::UTF8.GetString([System.IO.File]::ReadAllBytes($path)).TrimStart([char]0xFEFF)
        $text = $text.Replace("`r`n", "`n")
        $text.Length | Should -BeLessOrEqual 20000
    }

    It "le skill aminci pointe vers la doc detaillee, et elle existe (#5627)" {
        $skill = [System.Text.Encoding]::UTF8.GetString([System.IO.File]::ReadAllBytes((Join-Path $projectRoot ".claude/skills/executor/SKILL.md")))
        $skill | Should -Match 'executor-skill-detailed\.md'
        (Test-Path -LiteralPath (Join-Path $projectRoot "docs/harness/reference/executor-skill-detailed.md")) | Should -BeTrue
    }
}
