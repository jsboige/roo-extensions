# Agent Claim Discipline — Garde-fous Harness

**Source :** `.claude/rules/agent-claim-discipline.md` (version slim)
**Issues :** #1605, #1666 Phase A2

---

## Classes d'incidents a prevenir

| Pattern | Exemple | Consequence |
|---|---|---|
| **Hallucination de commit** | "J'ai commite `826894f5...`" alors que `git cat-file -e` echoue | Travail perdu |
| **Commit orphelin non-pousse** | Vrai commit local, jamais push, worktree nettoye → GC | Travail perdu silencieusement |
| **PR fantome** | "PR creee" sans URL, ou URL 404 | Review impossible |
| **Push fantome** | "Pousse" alors que `git log origin/BRANCH -1` ne contient pas le SHA | Workflow deraille |
| **Exit-code fallacy** | Script exit 0 → caller traite comme succes → ne verifie pas l'artefact | Amplificateur systemique |
| **Detached HEAD silent loss** | Worker commit sur detached HEAD → worktree cleanup → GC perd le travail | Travail perdu silencieusement |

---

## Garde-fous Worker Scripts (`scripts/scheduling/start-claude-worker.ps1`)

Le worker DOIT, avant de poster son `[RESULT]` final :

1. Si `$PrUrl` est cite → `gh pr view $PrUrl` doit reussir
2. Si un commit est cite → le SHA doit etre reachable depuis `origin/<branch>`
3. Sinon → "completed (no code changes needed)", PAS "PASS — commit X"
4. **Detached HEAD guard (#1613 + #1666 A2)** : triple-guard avant/pendant/apres :
   - Pre-commit : `git symbolic-ref -q HEAD` — si echec, creer `worker/recovery-YYYYMMDD-HHMMSS`
   - Post-commit : re-verifier HEAD attache + reachable via `git branch --contains`
   - Pre-push : refuser si `git rev-parse --abbrev-ref HEAD` retourne "HEAD"
   - Post-push : verifier `git ls-remote origin refs/heads/<branch>` retourne le SHA local
   - Si guard a tire : `[RESULT]` DOIT inclure `[RECOVERY_BRANCH] <nom>`

## Garde-fous Spawn/Poll Scripts (`scripts/dashboard-scheduler/spawn-claude.ps1`)

Distinguer :
- Exit 0 reel = succes
- Exit 1 avec `auto-compact produit reply` = succes deguise (OK, cf. #1423)
- Exit 1 avec `rapid_refill_breaker` = **vrai echec** (cf. #1605)

---

## Sanctions

- **1er incident** : capture MEMORY/dashboard + rappel
- **2e incident meme classe** : escalade issue `needs-approval`
- **Pattern systemique (>=3)** : modifier le harness concerne

---

## Récits fondateurs (relocalisés de la rule, #2368 round 2)

**Coût cycle 22ter** : 3 implementations paralleles de #1786 garbage_scan (PRs #233/#237/#238) = ~12h travail duplique. La section Pre-Claim de la rule evite la recidive.

**Pourquoi le locus a demenage (v2.0, #3676)** : le claim-dashboard est silo par lane, condense a 92 % par auto-condensation, et melange heure locale/UTC ; pendant l'outage GDrive du 16/08 (PR #3155) tout l'organe claim est tombe avec le dashboard (SPOF) tandis que CoursIA (claims sur issue) conservait verrous, pool et merges. Detail : [ADR 017](../adr/017-issue-claim-locus.md).

**Incident fondateur Pre-Delivery (2026-08-22, #1025/#1026)** : web1 a livre #1026 a 15:15Z alors qu'un `[REPLY]` STOP avait ete poste a 15:00Z — quinze minutes plus tot, sur le canal qu'elle avait lu au depart et plus jamais depuis. En parallele, le claim concurrent de po-2025 citait un etat web1 vieux de 2h30. **Un dashboard lu il y a deux heures est une photographie, pas un etat.**

**Mesure du 21/09 (#3768)** : `check_issue_claim.py 980` rendait `BLOCKED: MERGED` en lisant la **PR parent** #980 quand l'issue submod #980 etait OPEN — cas concret du classement via la cle `pull_request` de l'API REST. La flotte rencontre la 403 de limite secondaire aux heures actives : un 403 n'est pas un 404.

**REST-native (#4150 grain 1, doctrine #4604 — succede au repli #3899/#4155)** : le guard ne consomme plus du tout le budget GraphQL. Lecture (`GET repos/<repo>/issues/<n>` + `.../comments --paginate`) et ecriture (`POST .../comments`) sont REST-natives, sur le budget core que la fragmentation GraphQL de la flotte n'entame pas. Historique : le repli automatique (#3899 lecture, #4155 ecriture) ne se declenchait que sur une erreur de limite **reconnue explicitement** (`rate limit`) ; toute autre erreur (reseau, auth, 5xx) restait fail-closed exit 2 — ce contrat est inchangé : si REST echoue ou est limite, exit 2, jamais de succes annonce sans verrou pose. Un double post est sans effet : meme marqueur, meme lane, le dernier marqueur par lane fait foi. Si le budget core est epuise, attendre le reset (~1 h). (Le mecanisme etant automatique, il n'a pas de ligne dans la rule — #2368.)

**Worktrees trouvés sur disque (#4221, 15/10 — relocalisé lot 2 #2368)** : 3 collisions en 24 h — des lanes réutilisant un worktree `wt-*`/`mcpint-*` existant (reprise post-compaction, worktree trouvé sur disque) sans relire le claim de l'issue que son nom porte. **Le claim protège l'issue, pas l'arbre de travail** : avant tout Edit/Write/commit dans un worktree que tu n'as pas créé dans ce tour, re-checker `check_issue_claim.py NNN` sur l'issue que son nom porte — claim d'une autre lane = ne pas écrire, `[ASK]` ; claim de ta lane absent de ton contexte (tour courant ou résumé de compaction) = celui d'une session jumelle, même traitement.

## Gardes identité et dépôt — texte intégral (relocalisé de la rule, claudish#445)

**Identité de claim = lane `machine:workspace` (#4114).** Par défaut l'identité est COMPUTERNAME +
basename du toplevel git — un **worktree lié résout vers le toplevel du checkout principal** : le
`.git` fichier se résout en common-dir, un worktree est un lieu de travail, pas un workspace
(#4122). `--workspace` surcharge le suffixe, `--agent` remplace l'id entier. Même machine + workspace
différent = claim **étranger** : deux lanes partagent une machine, seul le workspace les distingue.
Un claim ancien format machine-seule (`[CLAIMED] myia-po-2026 -- ...`) vu d'une lane de sa machine =
**étranger fail-closed** avec avertissement `LEGACY_CLAIM`. La **levée doit porter la même identité
que la pose** : un `[RELEASED]`/`[DONE]` machine-seule ne ferme pas un verrou posé sous identité lane
(et réciproquement). **Conséquence post-#4114** : un verrou legacy machine-seul ne se lève PAS avec
la lane par défaut (`--release` refusé) — lever avec `--agent <machine>` (identité de pose), ou
laisser la péremption 24 h le libérer.

**Dépôt (#3768).** `--repo` n'a plus de défaut figé. Absent, le guard classe le numéro dans les
**deux** dépôts (clé `pull_request` de l'API REST) : un seul le porte comme issue → résolu ; les deux
→ **`AMBIGUOUS`, exit 3**, désambiguïsation exigée ; **un seul dépôt injoignable → exit 2**, il
refuse au lieu de résoudre vers celui qui a répondu. Il ne devine jamais, **y compris quand la
mesure échoue** : un mauvais choix **pose le verrou sur l'autre dépôt** et laisse le vrai grain
libre. Un 403 de limite secondaire n'est pas un 404 — « l'instrument n'a rien rendu » n'est jamais
« il n'y a rien ».

**Frontière de mot (mesures 05/09).** Le filtre `--search "#NNN"` de GitHub est **flou** : `#34`
ramène des PRs sans rapport même quoté, et `#109` matche `#1091` — sans frontière, une issue est
skippée à tort. `\b` est fragilisé par les couches de quoting bash→gh : d'où `([^0-9]|$)`.

## `--claim` vérifie avant de poster + citations multi-marqueurs inertes (#4818, 17/11)

Deux défauts réparés dans `check_issue_claim.py` :

1. **`--claim` applique la même garde que le mode vérification AVANT de poster.** Jusqu'ici la
   mutation postait sans lire l'issue : elle s'autorisait à poser un verrou sur une issue fermée ou
   **par-dessus un claim étranger frais** — exactement la collision que la barrière pré-claim devait
   empêcher. Désormais `--claim` fetch l'issue (exit 2 si la lecture échoue, fail-closed), refuse
   une issue non-OPEN (exit 1, aucun post), réduit/classifie les claims existants, et **retourne
   exit 1 sans poster** sur un claim étranger actif dans le seuil. Le claim **de sa propre lane**
   reste une reprise (post autorisé), et un claim étranger **périmé** (> seuil) laisse passer avec
   l'avertissement `STALE_CLAIM` habituel. `--release` n'est pas concerné : lever un verrou ne peut
   pas créer de collision.

2. **Un commentaire d'état qui ÉNUMÈRE des marqueurs n'est plus une série d'événements.** Fil
   fondateur #4814 : un commentaire de statut citant « `` `[CLAIMED]` **lane** à 08:31Z » » pour
   plusieurs lanes rafraîchissait/rouvrait chaque verrou cité (last-marker-wins sur le `createdAt`
   du citant). Règle : un commentaire portant **plusieurs** marqueurs est une énumération — ses
   marqueurs **backtiqués** y sont des citations et sont ignorés ; seuls les marqueurs **nus**
   comptent (le protocole worker #4000 poste `RESULT` puis `CLAIMED` nus dans un même corps).
   Un marqueur backtiqué **seul** dans un commentaire garde sa sémantique d'événement complète
   (#3826 : les releases réelles backtiquées doivent toujours fermer).

## Claims de volet — clé `<issue>#<volet>` (#5109, sign-off mainteneur 10/12)

**Défaut mesuré** (#5109, post `po2023-ask-2766-claim-lock-c827`, 03/12) : le garde verrouillait
l'issue **entière**. Sur une EPIC à volets parallèles (#2766, 15 outils RSM), un claim de 1 h de
po-2027 sur le pt 2 rendait `--claim` **exit 1** pour tous les autres volets, y compris le pt 7 de
po-2023 disjoint. La lane a correctement **refusé de contourner** le garde : le volet est resté non
livré. Seule la **granularité** était en cause, pas le principe du claim ni le tie-break issue >
dashboard.

**Forme retenue (option a)** : le token volet vit **sur la ligne du marqueur**, comme la lane —
`[CLAIMED] <lane> volet:<slug> -- <intention>` / `[RELEASED] <lane> volet:<slug>` ; la clé du claim
s'affiche `<issue>#<volet>` (ex. `#2766#pt2`). Le ledger reste **comment-based** : le volet voyage
avec le marqueur, il n'est jamais deviné depuis le corps.

**Règles de conflit** :

- un claim de volet ne conflit **qu'avec le même volet** (slug comparé sans casse) ; des volets
  disjoints ne se bloquent ni ne se signalent ;
- un claim **issue entière** (pas de token volet — donc tout claim antérieur à #5109) garde toute sa
  force : il bloque **tous** les volets, et il **supplante** les claims de volet de sa propre lane ;
- une **fermeture sans volet** (`[RELEASED]`, `[DONE]`, `[RESULT]`) libère **tous** les volets de la
  lane ; une fermeture de volet ne libère que ce volet et ne ferme **jamais** un claim issue entière
  (fail-closed) ;
- marqueur **sans propriétaire** : sentinelle issue entière, fail-closed, comme avant ;
- **sans `--volet`**, le garde garde la vue conservatrice issue entière : un claim de volet étranger
  se lit comme un claim de lane et bloque — jamais fail-open. Cette vue est **projetée depuis l'état
  scopé** (`reduce_claims` dérive de `reduce_scoped_claims`) : une lane est active tant qu'**un** de
  ses volets est actif, `since` = le **plus récent** volet vivant — la fraîcheur de la vue entière est
  celle de son volet **le plus frais**, jamais de son plus ancien (2ᵉ passe ai-01 10/12 : l'horodatage
  le plus ancien faisait vieillir la lane au-delà du seuil alors qu'un volet venait d'être réclamé, et
  la vue issue entière — garde par défaut et picker — rendait le grain **disponible**) ; elle n'est
  `released` que si **tous** ses volets le sont. Une fermeture de volet ne libère donc jamais la vue
  entière tant qu'un autre volet de la même lane vit (revue ai-01 10/12 : la projection en 3-tuple de
  `scan_comment_events` perdait le volet et rendait le grain **libre** pendant que pt2 était
  travaillé). Le picker
  (`reduce_claims`, et `scan_comment_events` pour son fold servi/rouvre) lit cette même vue : un
  grain pris sur un volet reste « pris » pour lui, par construction.

CLI : `--volet SLUG` s'applique au check, à `--claim` et à `--release` ; un slug hors `[A-Za-z0-9._-]+`
est refusé **avant tout appel gh** (exit 2).

---

> Passages retirés de `.claude/rules/agent-claim-discipline.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

   Le check precede l'**edition**, pas le push. Pas de timestamp dans le corps : le `createdAt` serveur fait foi. Claim sans machine identifiable = fail-closed (bloque). Péremption `--stale-threshold` (défaut 24 h) : un claim étranger périmé avertit sans bloquer, mais le nouveau claimant pose quand même son `[CLAIMED]`.
   **Identité de claim = lane `machine:workspace` (#4114)** : worktree lié → toplevel du checkout principal (#4122) ; `--workspace` surcharge le suffixe, `--agent` remplace l'id entier. Même machine + workspace différent = claim **étranger** ; claim legacy machine-seul vu de sa machine = **étranger fail-closed** (`LEGACY_CLAIM`) ; **la levée porte la MÊME identité que la pose** (verrou legacy : `--agent <machine>`, ou péremption 24 h). Texte intégral et motifs : doc détaillée §Gardes identité.
   **Depot (#3768) :** sans `--repo`, le guard classe le numero dans les **deux** depots — un seul le porte → resolu ; les deux → **`AMBIGUOUS`, exit 3** ; **un depot injoignable → exit 2**, jamais de resolution vers celui qui a repondu (un 403 de limite ≠ 404). Texte intégral : doc détaillée §Dépôt.
---
**Garde-fous harness (worker scripts, spawn/poll, sanctions), récits fondateurs (coût cycle 22ter, locus v2.0/#3676, incident #1025/#1026, mesure #980 du 21/09), détail des gardes identité (#4114, worktree lié #4122) et dépôt (#3768, exit 2/3, 403≠404), ADR 017 :** [`agent-claim-discipline-detailed.md`](../../docs/harness/reference/agent-claim-discipline-detailed.md) · [`ADR 017`](../../docs/harness/adr/017-issue-claim-locus.md)

---

> Passages retirés de `.claude/rules/agent-claim-discipline.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

1. **Verifier PR concurrente — dans les DEUX depots** (une PR submodule vit dans `jsboige/jsboige-mcp-servers`, invisible au check single-repo — trou #3407 : #1091 ouverte 26 h, non vue) :
   — une PR dans l'un des deux = **STOP**. **Frontiere de mot OBLIGATOIRE** (`([^0-9]|$)`, jamais `\b`) : `--search` est flou et `#109` matche `#1091` (mesures : doc détaillée §Frontière de mot).
   Le check precede l'**edition**, pas le push. Pas de timestamp dans le corps : le `createdAt` serveur fait foi.
   Identité de claim, péremption et résolution de dépôt : appliquées par le garde, en mode fermé (`LEGACY_CLAIM`, `AMBIGUOUS` exit 3, dépôt injoignable exit 2) — identité = lane `machine:workspace` (#4114), péremption 24 h, levée sous la MÊME identité que la pose. Texte intégral : [détail](../../docs/harness/reference/agent-claim-discipline-detailed.md).
3. **Narration dashboard (bienvenue, non autoritaire)** : `roosync_dashboard(action: "append", tags: ["CLAIMED"], content: "#NNN — myia-poXXXX commencing work")` — le récit de cycle reste sur le dashboard ; le **registre de verrous** est le commentaire d'issue.
La section ci-dessus verifie l'etat du monde **avant de commencer**. Rien ne le reverifie **avant de livrer** — or c'est entre les deux que l'etat change.
3. Si oui a l'un des deux : **STOP**, poster `[ASK]` et attendre — ne pas livrer « puisque c'est deja ecrit ». Du travail jete coute moins cher qu'une collision a demeler. **La lecture au depart n'est pas une lecture a la livraison** (incident fondateur #1025/#1026 : doc détaillée).
4. **Ecrire dans un worktree existant (#4221) : relire d'abord le claim de l'issue qu'il porte** — le claim protege l'issue, pas l'arbre de travail. Avant tout Edit/Write/commit dans un worktree que tu n'as pas cree dans ce tour (reprise, compaction, `wt-*`/`mcpint-*` trouve sur disque) : `check_issue_claim.py NNN` sur l'issue que son nom porte ; claim d'une autre lane = ne pas ecrire, `[ASK]` ; claim de ta lane absent de ton contexte (tour courant ou resume de compaction) = celui d'une session jumelle, meme traitement (3 collisions en 24 h : doc détaillée #4221).

---

> Passages retirés de `.claude/rules/agent-claim-discipline.md` le 2026-12-01 (rx#5039, passe 3), conservés ici verbatim : récits, mesures et explications. La règle en vigueur est le fichier de règle.

4. **Ecrire dans un worktree existant (#4221) : relire d'abord le claim de l'issue qu'il porte.** Dans un worktree que tu n'as pas cree dans ce tour : `check_issue_claim.py NNN` sur l'issue que son nom porte ; claim d'une autre lane = ne pas ecrire, `[ASK]` ; claim de ta lane absent de ton contexte = celui d'une session jumelle, meme traitement (3 collisions en 24 h : doc détaillée #4221).

**Ne JAMAIS** traiter un artefact cite comme acquis sans verification :
- Coordinateur : verifier avant d'archiver
- Trieur : verifier PR est MERGED (pas OPEN)
- Meta-analyste : "reussites rapportees" = donnees brutes a qualifier

---

> Passages retirés de `.claude/rules/agent-claim-discipline.md` le 2026-12-03 (#5039, second passage), conservés ici verbatim. La règle en vigueur est le fichier de règle ; ce qui suit est l'historique de version, les renvois et les justifications.

**En-tête d'origine** : `**Version:** 3.0.0 (lot 2 campagne #2368 — déduplication : identité/dépôt déjà relocalisés verbatim en claudish#445, la règle ne porte plus que les lignes dures ; 2.4.0 #4221)` · `**Issues :** #1605, #1666 Phase A2, #1798, #3407 (pré-claim deux dépôts), #3676 (locus issue), #4114 (identité lane), #4221 (worktree) — mesure word-boundary T#80 05/09`.

Annotations retirées telles quelles :

- `## Pre-Claim Discipline (anti-overlap, ajoutee v1.3.0 post collision #1786)` — le numéro d'issue reste dans le titre (`(#1786)`), seule l'annotation de genèse sort.
- `2. **Verifier et poser le verrou SUR L'ISSUE** (locus canon depuis v2.0, ADR 017) :` — la référence `ADR 017` reste dans la règle (une assertion de test l'épingle : `scripts/testing/unit/issue-claim-locus.Tests.ps1`).
- « Identité, péremption et résolution de dépôt : appliquées par le garde en mode fermé (`LEGACY_CLAIM`, `AMBIGUOUS` exit 3, dépôt injoignable exit 2). » — les modes et codes restent documentés ici et dans la règle via le renvoi.
- « … un seul locus fait foi (incident CoursIA #10169). »
- « … **La lecture au depart n'est pas une lecture a la livraison** (incident fondateur #1025/#1026 : doc détaillée). » — la phrase dure reste dans la règle ; seul le renvoi d'incident sort, et le récit complet est déjà ci-dessus (§ « Incident fondateur Pre-Delivery »).
- « … meme traitement (3 collisions en 24 h). » — la mesure est déjà ci-dessus (§ « Worktrees trouvés sur disque (#4221) »).

---

> Passages retirés de `.claude/rules/agent-claim-discipline.md` le 2026-12-13 (#5039, passe 3), conservés ici verbatim : commandes et listes procédurales. La règle en vigueur est le fichier de règle ; les impératifs y restent.

Commande de vérification de PR concurrente (pre-claim, item 1) :

```bash
for R in jsboige/roo-extensions jsboige/jsboige-mcp-servers; do
  gh pr list --repo "$R" --state open --json number,author,title \
    --jq '.[] | select(.title | test("#NNN([^0-9]|$)"))'
done
```

Commandes du verrou d'issue (pre-claim, item 2) :

```bash
python scripts/github/check_issue_claim.py NNN                 # exit 1 = une AUTRE lane tient un claim actif
python scripts/github/check_issue_claim.py NNN --claim "intention en une ligne"
```

Items Pre-Delivery retirés (la règle n'en garde que la forme condensée) :

1. Un `[STOP]`, un `[BLOCKED]` ou un arbitrage contraire a-t-il ete poste **depuis ton claim** ?
2. Une PR concurrente est-elle apparue depuis ? Un claim-issue concurrent a-t-il ete pose depuis ? (meme commande word-boundary que pre-claim #1 — **les deux depots**)
3. Si oui a l'un des deux : **STOP**, poster `[ASK]` et attendre. **La lecture au depart n'est pas une lecture a la livraison**.
4. **Ecrire dans un worktree existant (#4221) : relire d'abord le claim de l'issue qu'il porte.** Dans un worktree non créé dans ce tour : claim d'une autre lane = ne pas ecrire, `[ASK]` ; claim de ta lane absent de ton contexte = session jumelle, meme traitement.

Discipline de rapport retirée (la règle garde la forme d'une ligne) :

1. **Commit** : `git cat-file -e <SHA> && git branch --contains <SHA>` — sinon NE PAS le citer
2. **Push** : `git ls-remote origin <BRANCH>` — doit retourner une ligne
3. **PR** : `gh pr view <N> --json state,url` — doit retourner state + url valide
4. **Tests** : Le output vitest doit etre visible dans les logs

