# Budget d'octets du harnais auto-chargé — campagne d'amincissement #2368
#
# Invariant testé : la surface payée à CHAQUE conversation (les règles auto-chargées
# `.claude/rules/*.md` + la source du harnais global `.claude/configs/user-global-claude.md`)
# tient sous un plafond d'octets. Chaque lot de #2368 ABAISSE ces plafonds dans la même
# PR que son amincissement ; les relever exige une justification explicite — un plafond
# qui monte signifie que le harnais a grossi, ce que la campagne cherche précisément
# à empêcher (décision ai-01 04/11 12:50Z, porteur po-2025, vérificateur po-2028).
#
# Les octets sont comptés en LF-normalisé (CRLF -> LF) : le test est agnostique au
# line-ending du checkout (autocrlf local vs checkout LF en CI) et ne mesure que le
# contenu. Le snapshot humain vit dans docs/harness/reference/rules-footprint.md
# (régénéré par scripts/audit-rules-footprint.ps1, octets bruts).
#
# Releves de plafonds (normalises) :
#   2026-11-04, lot 1 (#2368) : global 27174 -> 25915 ; regles 22 fichiers / 61879 (intactes)
#   2026-11-04, lot 1 update-branch : plafond global releve 25915 -> 26117. Justification :
#     base fusionnee, pas base de coupe — #4543 a ajoute ~202 o de pointeurs Q20 dans le meme
#     fichier APRES la coupe (verifie par po-2028, c.6633632807). La coupe elle-meme reste
#     27174 -> 25915 ; relever le plafond ici evite que le test rougisse sur le commit de merge.
#   2026-11-04, lot 2 (#2368) : agent-claim-discipline 6860 -> 6305 (deduplication — identite/depot
#     deja relocalises verbatim en claudish#445, la rule ne garde que les lignes dures ; nouveau
#     deport du recit #4221 dans la doc detaillee) ; regles 61879 -> 61324, 22 fichiers.
#   2026-11-09, volet 2 (#2368, PR #4619) : les deux sommaires projet de `harnais-tightening` et
#     `degraded-escalation` sont SUPPRIMES (double chargement : le canon `.claude/configs/rules/`
#     est deploye dans `~/.claude/rules/` et se chargeait EN PLUS de la copie projet). Plafonds
#     ABAISSES d'autant : regles 61324 -> 57734, 22 -> 20 fichiers ; global 26117 -> 26103 (le lien
#     vers le canon raccourcit, `rules/harnais-tightening.md` resout aussi dans la copie deployee).
#   2026-11-17, #4821 : plafond global releve 26103 -> 26554. Justification (precedent update-branch
#     04/11) : contenu MANDATE par directive user 17/11, pas du gras incidentel — les 3 clauses de
#     consolidation des questions (items 7-9 § User Arbitration), compressee de 848 -> 453 o a la
#     livraison (citation de la directive deportee dans l'issue #4821, rationale des clauses retire).
#     La coupe de #2368 n'est pas remise en cause : le fichier sous ce commit reste plus petit que
#     sous le lot 1 (27174).
#   2026-11-30, #5039 : plafond global ABAISSE 26554 -> 19962 (récits, mesures datées et
#     provenances déportés vers docs/harness/global-rules-detail.md ; règles dures intactes ;
#     relecture coordinateur : section Windows/PowerShell et puce de ré-armement du cron rétablies).
#     Nouvelle garde : les 5 règles de .claude/configs/rules/ (deployees dans ~/.claude/rules/)
#     <= 15180 octets normalises (19786 -> 15180).
#   2026-12-01, Q-37 a (rx#5056) : garde des regles globales relevee 5 -> 6 fichiers,
#     15180 -> 16745. Justification (precedent #4821) : contenu MANDATE par decision user du
#     30/11 21:34Z (« Q37 a) modifier la regle »), pas du gras incidentel — always-sonnet-subagent.md
#     n'existait que sur le siege po-2025, hors depot ; importe au canon puis resserre a la
#     livraison (2049 -> 1565 o : exception a trois conditions intacte, recit compresse).
#     Les 5 regles existantes ne bougent pas (15180).
#
#   2026-12-01, #5039 couche dépôt : plafond des règles ABAISSÉ 57734 -> 40431
#     octets normalisés ; gardes critiques maintenues dans les règles auto-chargées.
#   2026-12-01, #5039 couche dépôt, merge de base : plafond des règles 40431 -> 40448.
#     Justification (précédent update-branch 04/11) : base fusionnée, pas base de coupe —
#     rx#5031 a ajouté la ligne « How to apply » de plans-progress-usage (+17 o) après la coupe.
#   2026-12-03, #5039 couche dépôt, second passage : plafond des règles ABAISSÉ 40448 -> 39707
#     octets normalisés (agent-claim-discipline 3962 -> 3500 c, intercom-protocol 2790 -> 2237 c :
#     récits, mesures datées, justifications et entêtes de version déportés verbatim en
#     `docs/harness/reference/*-detailed.md`). Aucune règle dure retirée ; 20 fichiers inchangés.
#   2026-12-06, #1835 gating d'issue : plafond des règles ABAISSÉ 39707 -> 39581 octets
#     normalisés (issue-creation.md 935 -> 809 : la section « Rappel de gating » est RETIRÉE —
#     décision user du 06/12, « ouvrir une issue ne devrait pas alourdir le pool chargé des
#     questions users » ; le rattachement au Project #67 est inchangé). 20 fichiers inchangés.
#   2026-12-09, #5039 passe 2 : plafonds ABAISSÉS 19962 -> 14450 (global) et 16745 -> 11500
#     (6 règles). Deuxième passe de la même campagne : sections réduites à leur règle impérative,
#     récits et rationales déportés dans docs/harness/global-rules-detail.md (section « éléments
#     retirés »), formulations épinglées par user-arbitration-registry.Tests.ps1 intactes.
#     La première tête de la passe mesurait 13229 / 11097 o ; la revue indépendante de myia-web2
#     (rx#5248) et le job unit-pester ont montré que neuf clauses impératives avaient quitté le
#     porteur, dont les deux épinglées par harness-amplification-control.Tests.ps1 (pas de
#     polling ; session_id + parent/sous-agent). Clauses restaurées dans le même commit : porteur
#     14244 car / 14378 o, règles 11096 car / 11427 o, couche 25340 car / 25805 o. La cible de
#     24 000 caractères de #5039 n'est donc PAS tenue (25 340) : elle n'était atteignable qu'en
#     supprimant ces clauses. Le plafond suit la mesure — contenu mandaté par le contrat CI et la
#     revue, pas du gras incidentel (précédent #4821).
#
# Syntaxe Pester v5 — exécuté en CI par le job `unit-pester` (#3216) via
# scripts/testing/run-pester-tests.ps1. Fonctionne sur pwsh Windows ET Linux.
#
# Usage:
#   pwsh -NoProfile -Command "Invoke-Pester -Path ./scripts/testing/unit/rules-footprint-budget.Tests.ps1 -Output Detailed"

BeforeAll {
    $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path

    function Get-NormalizedByteCount {
        param([string]$Path)
        $raw = [System.IO.File]::ReadAllBytes($Path)
        $text = [System.Text.Encoding]::UTF8.GetString($raw)
        # Retire un éventuel BOM (sinon il compterait 3 octets selon le checkout)
        $text = $text.TrimStart([char]0xFEFF)
        # Normalise CRLF -> LF : le plafond mesure le contenu, pas la configuration git
        $text = $text.Replace("`r`n", "`n")
        return [System.Text.Encoding]::UTF8.GetByteCount($text)
    }
}

Describe "Rules footprint budget (#2368)" {

    It "user-global-claude.md <= 14450 octets normalises #5039 passe 2 (abaisse de 19962)" {
        $bytes = Get-NormalizedByteCount -Path (Join-Path $projectRoot ".claude/configs/user-global-claude.md")
        $bytes | Should -BeLessOrEqual 14450
    }

    It "configs/rules 6 regles globales <= 11500 octets normalises #5039 passe 2, abaisse de 16745" {
        # Les règles globales deployees dans ~/.claude/rules/ se chargent dans TOUS les
        # workspaces du siege : meme surface payee que le harnais global, meme garde.
        $rulesDir = Join-Path $projectRoot ".claude/configs/rules"
        $rules = Get-ChildItem -Path $rulesDir -Filter *.md -File
        $rules.Count | Should -Be 6
        $total = ($rules | ForEach-Object { Get-NormalizedByteCount -Path $_.FullName } | Measure-Object -Sum).Sum
        $total | Should -BeLessOrEqual 11500
    }

    It "rules dir <= 39581 octets normalises (#5039 couche dépôt ; #1835 gating retiré)" {
        $rulesDir = Join-Path $projectRoot ".claude/rules"
        $rules = Get-ChildItem -Path $rulesDir -Filter *.md -File
        $total = ($rules | ForEach-Object { Get-NormalizedByteCount -Path $_.FullName } | Measure-Object -Sum).Sum
        $total | Should -BeLessOrEqual 39581
    }

    It "rules dir compte 20 fichiers (chaque fichier auto-charge paie son contexte ; volet 2 : 22 -> 20)" {
        $rulesDir = Join-Path $projectRoot ".claude/rules"
        (Get-ChildItem -Path $rulesDir -Filter *.md -File).Count | Should -Be 20
    }
}
