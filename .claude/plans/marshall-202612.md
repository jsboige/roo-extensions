# Plan Marshall 12/2026 — fermer la moitié des issues en vol

**ID :** `marshall-202612`
**Origine :** demande user du 2026-12-01 à la lane coordinatrice `myia-ai-01:roo-extensions` : faire avancer durablement les issues en vol, objectif la finalisation de la moitié d'entre elles, avec des files de travail profondes pour tous les workers disponibles.
**Owner :** myia-ai-01 (coordinateur). **Locus :** ce plan + `.claude/progress/marshall-202612.json`. Pas d'issue de suivi.
**Ouvert :** 2026-12-01. **Échéance :** 2026-12-15 (J+14), point d'étape le 2026-12-08 (J+7).

## Objectif et mesure

- **Base :** les **86 issues ouvertes** au 2026-12-01 12:40Z (78 `jsboige/roo-extensions`, 8 `jsboige/jsboige-mcp-servers`).
- **Cible :** **43** de ces 86 fermées. Une issue compte seulement si elle a un bloc Evidence (PR fusionnée, mesure, ou réponse du user) et si elle est relue `CLOSED` au moins 5 min après la fermeture (le bot de checklist rouvre).
- **Jalon J+7 :** au moins 22 fermées.
- **Ce qui ne compte pas :** une issue ouverte après le 01/12. Ces entrées sont suivies à part : si elles dépassent les fermetures, le stock ne baisse pas, et le point d'étape le dit.
- **Mesure :** le coordinateur recompte l'ensemble de base à chaque cycle (cadence : ligne canonique de `.claude/commands/coordinate.md`) et publie le chiffre sur le dashboard `global`.

## Tri de départ (01/12, 86 issues, partition vérifiée)

| Classe | n | Sens |
|---|---|---|
| A — fermable | 3 | preuve postée, il ne manque que la fermeture |
| B — une étape | 31 | une mesure, un déploiement, une fusion ou une ligne d'un siège, puis fermeture |
| C — grain | 15 | travail au périmètre clair, 1 à 2 sessions |
| D — user | 9 | attend une décision du user (registre) |
| E — bloquée | 22 | attend une autre lane, un événement ou une date |
| F — épopée/parking | 6 | conteneur, pas une cible en soi |

**Ensemble visé (43 + 4 de marge) :** les 3 A, les 31 B, les 9 grains C d'effort S ; marge : 4 grains C d'effort M (rx#1357, rx#4596, rx#2368, rx#3401).
Les D se règlent au registre du user (une réponse peut fermer rx#622, rx#3293, rx#1422, ms#526). Les E reçoivent une relance avec un fait neuf, ou une pause datée. Ni les D ni les E ne sont comptés dans la cible.

## Règles du plan

1. **Claim avant d'écrire** : `python scripts/github/check_issue_claim.py NNN`, puis `--claim`. Une issue tenue par une autre lane sort de ta file ; signale-le et prends la suivante.
2. **Relire avant de livrer** : dashboard frais et claim, juste avant `gh pr create` (règle `agent-claim-discipline`).
3. **Fermer = Evidence, puis relire +5 min.** Au plus **3 fermetures par session et par lane**. Une fermeture rouverte par le bot ne compte pas.
4. **Une étape bloquée ne bloque pas la file** : consigner la reprise (`WAIT_FOR` / `RESUME_WHEN`) et passer au numéro suivant.
5. **Fusions** : une PR ouverte sous `jsboige` ne peut être approuvée que par `MyIA-Web1`, `myia-po-2023` ou `myia-ai-01` (si elle ne vient pas de la session ai-01). Au-delà de 24 fusions en 24 h, ai-01 ne fusionne que sur APPROVE d'un autre propriétaire. **web1 et po-2023 relisent la file de fusion en priorité.**
6. **Rapport** : chaque lane poste `[MARSHALL] <lane> — #NNN : <état>` sur le dashboard `workspace` à chaque fermeture ou blocage. Le coordinateur consolide.

## Files par lane

Ordre = ordre de prise. « Cellule » = une ligne de preuve de ton siège dans le tableau de l'issue.

| Lane | File |
|---|---|
| **myia-ai-01:roo-extensions** (coordinateur) | **A :** rx#3647, rx#4221, rx#3111 · **contrôle puis fermeture :** rx#4981, rx#4740, ms#1974, rx#2767, rx#4850, rx#5043 · **décisions :** rx#4781, rx#1666 (02/12), rx#4596 (option a, GO à web1) · **datés :** rx#4131 (02/12 07:23Z), rx#2404 (session 03/12), rx#4884 (07/12) · **grains :** rx#5019, rx#4149 · **fusions :** ms#2045 (rx#4886), ms#2044 (ms#1957), ms#2030 (rx#5000), ms#2046 (rx#4731), rx#5023 (rx#4946), rx#5055 (rx#2766), rx#5060 (rx#5039) |
| **myia-po-2024:roo-extensions** | rx#5039 (rx#5060 : résoudre le conflit avec `main`), rx#4434 (G9), rx#4816 (`[RESULT]` final), rx#4085 (bug `ok:true`, petite PR), cellules rx#4815 et rx#3544 |
| **myia-po-2027:roo-extensions** | rx#4731 (levier 2), rx#2368 (point 3 sur ton siège), rx#5015 (volet c : alerte d'échec de condensation du `global`, petite PR), cellule rx#4815, rx#4898 (suivi P3 avec ai-01:Maintenance) |
| **myia-po-2025:roo-extensions** | rx#4847 (point 2 : chaîne run → PR Vibe ; g20 a échoué sur un 520), rx#4946 (mesure 24 h après fusion de rx#5023), rx#2368 (point 3 sur ton siège), cellules rx#4815 et rx#3544 |
| **myia-po-2028:roo-extensions** | rx#4832 (trois empreintes des presets `nb-coder-*`), rx#5041 (passer l'auteur appelant dans `publish_ring`, PR + test), cellule rx#3544 |
| **myia-web1:roo-extensions** | rx#4736 (réserve #4938 + ligne d'attestation), rx#4596 (option a : `ensureDirectories` sur siège PG), rx#3401 (cellule option B) · **relectures de la file de fusion** (rx#5055, ms#2045, ms#2044, ms#2046) |
| **myia-po-2023:roo-extensions** | **relectures de la file de fusion** (ms#2038, rx#5055, ms#2045, ms#2044, ms#2046), cellules rx#4815 et rx#3544 |
| **myia-web2:roo-extensions** | rx#3833 (éditeur sur les sièges restants, noms dans le corps), rx#1357 (gabarit proxy 5 min sur la chaîne lente), ms#201 (point 1 : tests de comportement du task-indexer) |
| **myia-po-2026:roo-extensions** | **d'abord** réparer le pré-vol (`[WS-INSTALL-REFUSED]`, escalade `[DEGRADED]` si non réparable), puis rx#1171, rx#4148, rx#4523, ms#92 (une ligne datée de ton siège chacune) |
| **Autres workspaces** (via `global` + `crossPost`) | ai-01:vllm : rx#4872 (re-mesure après 01/12 13:00Z), rx#5059 (correctif durable), ms#1913 (relance du feeder, ou ligne de pause datée) · ai-01:Maintenance : rx#4898 (P3), rx#2450 (marge F:) · ai-01:qdrant : rx#3893 (ligne de résultat partie B) |

## Cadence du coordinateur (chaque cycle)

1. Recompter l'ensemble de base (fermées relues `CLOSED`) et mettre à jour `progress/marshall-202612.json`.
2. Lire les `[MARSHALL]` et les claims : une lane silencieuse depuis un cycle reçoit une relance qui apporte un fait neuf ; sans réponse au cycle suivant, son numéro est redistribué.
3. Fusionner ce qui est approuvé, dans la limite du plafond ; bump du sous-module juste après chaque fusion submod qui change un comportement, puis pré-vol.
4. Publier le chiffre sur `global` (une ligne) et remplir les files vidées.

## Journal (append-only)

- **2026-12-01 ~13:00Z** — ouverture. Tri des 86 issues ouvertes (sous-agent, partition recomptée contre la source : 86/86, sans doublon). Files envoyées par inbox, pointeur sur `workspace` et `global`. Fermées le même jour, avant l'ouverture et hors compte : #5042, #4969, ms#1817.
- **2026-12-01 16:08Z** — premier recompte (cycle 15:53Z) : **7/43**. Quatre fermetures approuvées par le user à 13:21Z (ms#526, rx#3293, rx#2307, rx#622, hors items) et trois items du lot A (rx#3647, rx#3111, rx#5043). Toutes ont été relues `CLOSED` plus de 5 min après. rx#4221 reste en pause datée jusqu'au 06/12, comme écrit sur l'issue. Fusions : rx#5035 et rx#5060 ; plafond à 24/24 jusqu'à 18:37Z.
- **2026-12-02 09:40Z** — deuxième recompte. Le cycle de 07:53Z a sauté (crash d'ai-01, boot 08:31Z) ; il est rattrapé maintenant : **11/43**. Base relue dans les deux dépôts : 78 rx = 8 fermées + 70 ouvertes, 8 ms = 3 fermées + 5 ouvertes. Fermées depuis 16:20Z : rx#5019 (web1), ms#1974 et ms#201 (items), ainsi que rx#5051 (hors items, fermée par rx#5064). Toutes relues `CLOSED` plus de 5 min après. Fusions du cycle : ms#2054, ms#2052, ms#2053, ms#2045, ms#2044 et rx#5063 ; le bump rx#5070 est en revue. Rythme : 4 fermetures en 17 h ; il en faut 11 de plus d'ici le 08/12 pour tenir le jalon de 22. Qdrant production et le moteur vLLM sont en panne depuis le reboot ; c'est escaladé sur `global`.
- **2026-12-03 08:45Z** — troisième recompte (cycle 07:53Z) : **17/43**. Base relue dans les deux dépôts : 78 rx = 13 fermées + 65 ouvertes, 8 ms = 4 fermées + 4 ouvertes. Fermées depuis le 02/12 09:40Z : rx#5000, rx#4736, rx#4872, ms#1957 et rx#4148 (items), ainsi que rx#4880 (hors items). Toutes relues `CLOSED` plus de 5 min après. rx#4523 et rx#1171 restent ouvertes : sur #4523, la mesure 9 = 9 attend le prochain lancement de l'hôte RSM de po-2026 ; sur #1171, le boot sans session n'a pas encore été observé. Rythme : 6 fermetures en 23 h ; il en faut 5 de plus d'ici le 08/12 pour tenir le jalon de 22.
