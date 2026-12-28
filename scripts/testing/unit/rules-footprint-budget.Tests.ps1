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
#   2026-12-09, #5039 passe 2 : plafonds ABAISSÉS 19962 -> 17700 (global) et 16745 -> 11670
#     (6 règles). Deuxième passe de la même campagne : récits, attributions et justifications
#     déportés dans docs/harness/global-rules-detail.md (section « éléments retirés ») ;
#     formulations épinglées par user-arbitration-registry.Tests.ps1 et
#     harness-amplification-control.Tests.ps1 intactes. Le plancher s'est mesuré en trois
#     têtes : 13229 / 11097 o (neuf clauses impératives manquaient — revue myia-web2) ;
#     14244 / 14378 o (clauses restaurées) ; 17632 / 11594 o après la revue du porteur de
#     #5039 (rx#5248) — impératifs et définitions restaurés, orthographe accentuée de main
#     rétablie. Règle de la passe : on retire le récit, les attributions et les justifications,
#     jamais un impératif. Le plafond suit la mesure (précédent #4821 : contenu mandaté par le
#     contrat CI et la revue, pas du gras incidentel).
#   2026-12-09, #5039 couche dépôt passe 2 : plafond des règles ABAISSÉ 39581 -> 36550
#     octets normalisés. Première tête de la passe (35500) RETIRÉE : la revue indépendante de
#     myia-web2 (rx#5249) et le job build-and-test ont montré 11 littéraux perdus dans
#     `skepticism-protocol.md`, épinglés par `skepticism-protocol.test.ts` du sous-module
#     (titres sans accents, `**Version:**`/`**MAJ:**`), et trois faits mineurs retirés sans
#     équivalent. Deuxième tête (35650) : littéraux et renvois restaurés, 35571 o. Troisième
#     tête, après la revue du porteur de #5039 (myia-ai-01) : `no-deletion-without-proof.md`
#     remis à l'identique de main (ligne rouge du protocole de fusion — son amincissement
#     exige un arbitrage user), gardes de fusion et de sécurité restaurées dans six règles
#     (« (ni dans PROTEGES) » dans la checklist de revue, `--body-file` pour toute commande
#     `gh`, source du SHA256 `gitleaks_<v>_checksums.txt`, « une valeur choisie se respecte
#     dans les deux sens », « lire le sujet » de la SHA, etc.). Mesure : règles 35718 car /
#     36480 o, CLAUDE.md 5037 car, couche dépôt 40755 car — au-dessus de la cible de 40000,
#     accepté : on mesure le plancher, on ne force pas le chiffre (précédent #4821 : contenu
#     mandaté par le contrat CI et la revue, pas du gras incidentel).
#   2026-12-13, #5039 couche dépôt passe 3 : plafond des règles ABAISSÉ 36550 -> 35800
#     octets normalisés. `agent-claim-discipline.md` (commandes pre-claim, listes Pre-Delivery
#     et discipline de rapport déportées verbatim dans sa doc détaillée) et
#     `submod-pointer-safety.md` (blocs de commandes déjà présents dans sa procédure) :
#     impératifs et formulations épinglées (« ADR 017 », « La lecture au depart n'est pas une
#     lecture a la livraison ») intacts ; `no-deletion-without-proof.md` NON touché (ligne
#     rouge du protocole de fusion). Mesure : règles 34950 car / 35713 o, CLAUDE.md 5037 car,
#     couche dépôt 39987 car (cible 40000 tenue).
#   2026-12-22, #5628 : plafond du LISTING skills/agents POSÉ à 8100 octets normalisés (46
#     descriptions des six arbres agents/skills/commands, projet et sources déployées).
#     Autre surface payée, même discipline : le listing est ré-attaché à la première requête
#     après chaque coupe. Premier amincissement des descriptions, 10256 -> 8047. Garde
#     jointe : aucune description coupée par un commentaire YAML (` #` dans un scalaire
#     non quoté) — trois l'étaient, le chargeur n'envoie au modèle que ce qui précède le `#`.
#   2026-12-28, #5039 doublons du registre : plafond des 6 règles globales ABAISSÉ
#     11670 -> 11463 octets normalisés. `harnais-tightening.md` §1 et `stagnation-relance.md`
#     règles 3 et 6 répètent la règle du registre que `user-global-claude.md` § « User
#     Arbitration » porte (sortie du registre, format en cinq champs, entrée en forme fermée) :
#     les trois passages deviennent des renvois à cette section, aucune prescription retirée
#     (l'interdiction de contourner les outils deny et « jamais dans le corps d'une issue »
#     restent, portées nulle part ailleurs). Mesure : 11563 -> 11463 o (126 o retirés par les
#     trois substitutions, 26 o ajoutés par les deux en-têtes de version) ;
#     `user-arbitration-registry.Tests.ps1` épinglé « entrée `ASK-USER` de la lane sur le
#     `global` », intact.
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

    It "user-global-claude.md <= 17700 octets normalises #5039 passe 2 (abaisse de 19962)" {
        $bytes = Get-NormalizedByteCount -Path (Join-Path $projectRoot ".claude/configs/user-global-claude.md")
        $bytes | Should -BeLessOrEqual 17700
    }

    It "configs/rules 6 regles globales <= 11463 octets normalises #5039 doublons du registre, abaisse de 11670" {
        # Les règles globales deployees dans ~/.claude/rules/ se chargent dans TOUS les
        # workspaces du siege : meme surface payee que le harnais global, meme garde.
        $rulesDir = Join-Path $projectRoot ".claude/configs/rules"
        $rules = Get-ChildItem -Path $rulesDir -Filter *.md -File
        $rules.Count | Should -Be 6
        $total = ($rules | ForEach-Object { Get-NormalizedByteCount -Path $_.FullName } | Measure-Object -Sum).Sum
        $total | Should -BeLessOrEqual 11463
    }

    It "rules dir <= 35800 octets normalises #5039 couche depot passe 3, abaisse de 36550" {
        $rulesDir = Join-Path $projectRoot ".claude/rules"
        $rules = Get-ChildItem -Path $rulesDir -Filter *.md -File
        $total = ($rules | ForEach-Object { Get-NormalizedByteCount -Path $_.FullName } | Measure-Object -Sum).Sum
        $total | Should -BeLessOrEqual 35800
    }

    It "rules dir compte 20 fichiers (chaque fichier auto-charge paie son contexte ; volet 2 : 22 -> 20)" {
        $rulesDir = Join-Path $projectRoot ".claude/rules"
        (Get-ChildItem -Path $rulesDir -Filter *.md -File).Count | Should -Be 20
    }
}

Describe "Listing footprint budget (#5628)" {

    # Le listing des skills et agents est ré-attaché à la première requête après chaque
    # coupe : chaque description d'entrée est payée là, par chaque lane. Sont comptées les
    # valeurs `description:` des six arbres qui portent une entrée du listing (agents,
    # skills et commands du projet, et leurs sources déployées). Une entrée sans front
    # matter (libellé tiré du titre) n'est pas comptée.
    # Seconde garde : une description coupée par un commentaire YAML (` #` dans un
    # scalaire non quoté). Le 22/12, `github-tracker`, `issue-triager` et le skill
    # `github-status` s'arrêtaient à « Project » dans le listing, sans que le front matter
    # soit invalide.

    BeforeAll {
        $script:listingTrees = @(
            '.claude/agents', '.claude/configs/agents',
            '.claude/skills', '.claude/configs/skills',
            '.claude/commands', '.claude/configs/commands'
        )

        function Get-ListingDescriptions {
            # Texts : hashtable <chemin relatif> -> <contenu du fichier>.
            # Rend Total (octets UTF-8 LF-normalisés des valeurs `description:`), Count
            # (valeurs lues) et Cut (fichiers dont la description est coupée par un commentaire).
            param([System.Collections.IDictionary]$Texts)
            $total = 0
            $count = 0
            $cut = @()
            foreach ($rel in $Texts.Keys) {
                $text = ([string]$Texts[$rel]).TrimStart([char]0xFEFF).Replace("`r`n", "`n")
                $m = [regex]::Match($text, '(?s)\A---\n(.*?)\n---(?:\n|\z)')
                if (-not $m.Success) { continue }
                $lines = $m.Groups[1].Value.Split("`n")
                for ($i = 0; $i -lt $lines.Length; $i++) {
                    if ($lines[$i] -notmatch '^description:') { continue }
                    $count++
                    $value = $lines[$i].Substring('description:'.Length)
                    $chunk = $value
                    # un scalaire replié porte sa valeur sur les lignes indentées suivantes
                    while ($i + 1 -lt $lines.Length -and $lines[$i + 1] -match '^\s') {
                        $i++
                        $chunk += "`n" + $lines[$i]
                    }
                    $total += [System.Text.Encoding]::UTF8.GetByteCount($chunk)
                    # quoté ou en bloc : le `#` y est littéral, il n'y a pas de coupe.
                    # Un scalaire non quoté peut porter la coupe sur une ligne de suite.
                    if ($value -notmatch '^\s*["''>|]' -and $chunk -match '\s#') { $cut += [string]$rel }
                }
            }
            [pscustomobject]@{ Total = $total; Count = $count; Cut = $cut }
        }

        function Read-ListingTexts {
            $texts = @{}
            foreach ($tree in $script:listingTrees) {
                $dir = Join-Path $projectRoot $tree
                if (-not (Test-Path -Path $dir)) { continue }
                foreach ($file in Get-ChildItem -Path $dir -Filter *.md -File -Recurse) {
                    $rel = $file.FullName.Substring($projectRoot.Length + 1).Replace('\', '/')
                    $texts[$rel] = [System.IO.File]::ReadAllText($file.FullName)
                }
            }
            $texts
        }

        $listingScan = Get-ListingDescriptions -Texts (Read-ListingTexts)
    }

    # Pester traite un nom de test contenant `<` puis `>` comme un gabarit de données :
    # ne pas y mêler `<=` et `->`.
    It "le balayage n'est pas muet : il lit les 47 descriptions du listing du depot" {
        $listingScan.Count | Should -Be 47
    }

    It "listing skills/agents <= 8100 octets normalises #5628 (plafond pose, abaisse de 10256)" {
        $listingScan.Total | Should -BeLessOrEqual 8100
    }

    It "aucune description n'est coupee par un commentaire YAML — 3 l'etaient le 22/12 (github-tracker, issue-triager, github-status)" {
        $listingScan.Cut | Should -HaveCount 0
    }

    It "MUTANT — un scalaire non quote coupe par un commentaire est signale, sur sa premiere ligne ou une ligne de suite ; une valeur quotee ou un bloc ne l'est pas" {
        $texts = @{
            'a/plain.md'      = "---`ndescription: Suivi du Project #67, statut des taches.`nname: a`n---`ncorps"
            'b/quoted.md'     = "---`ndescription: ""Suivi du Project #67, statut.""`n---`ncorps"
            'c/folded.md'     = "---`ndescription: >`n  Project #67, statut`n---`ncorps"
            'd/multiline.md'  = "---`ndescription: statut du Project`n  numero 67 # suite perdue`nname: d`n---`ncorps"
        }
        $scan = Get-ListingDescriptions -Texts $texts
        (($scan.Cut | Sort-Object) -join ',') | Should -Be 'a/plain.md,d/multiline.md'
        $scan.Count | Should -Be 4
    }

    It "MUTANT — un fichier sans front matter, un BOM ou un checkout CRLF ne rendent pas le balayage muet" {
        $lf = "---`ndescription: texte`n---`ncorps"
        $crlf = "---`r`ndescription: texte`r`n---`r`ncorps"
        $texts = @{
            'a/none.md'   = "# Titre`ndescription: pas un front matter"
            'b/bom.md'    = ([string][char]0xFEFF) + $lf
            'c/crlf.md'   = $crlf
            'd/folded.md' = "---`ndescription: >`n  ligne un`n  ligne deux`nname: d`n---`n"
        }
        $scan = Get-ListingDescriptions -Texts $texts
        # a/none.md n'a pas de front matter : il n'est pas compté, les trois autres le sont
        $scan.Count | Should -Be 3
        # 6 + 6 + 26 octets : les lignes de suite du scalaire replié sont comptées
        $scan.Total | Should -Be 38
        $scan.Cut | Should -HaveCount 0
    }
}
