# Submodule pointer safety — procédure et incident fondateur

**Déporté de** `.claude/rules/submod-pointer-safety.md` (v1.0.0) le 2026-08-05.
**Issue :** #2089 follow-up — incident 2026-05-11, commit `67514ec1`

La règle auto-chargée garde l'invariant (`cat-file -e` après fetch, sinon STOP). Ce qui suit est la
procédure, l'incident et les cas limites : on le lit quand on touche effectivement un pointeur.

---

## Incident fondateur (2026-05-11)

Commit `67514ec1 fix(mcp): resolve submodule conflict and update win-cli deployment` — push direct sur
`main`, token `jsboige` — a posé le pointeur `mcps/internal` vers la SHA
`0464277894e953025e622807cbc872a537fad16d`, qui n'était sur **aucune** branche remote du submodule.

Conséquence : `git pull` cassé **sur toute la flotte** —
`fatal: remote error: upload-pack: not our ref 0464...` — et CI `check-submodule-pointer` en échec.

L'agent voulait traiter #1967 (win-cli deployment), qui concerne `mcps/external/win-cli/server`, mais a
touché `mcps/internal` par confusion — probablement après un `git submodule update --init --recursive`
qui avait checkout un état stale.

## Pourquoi les garde-fous existants n'ont pas suffi

| Garde-fou | Couvre | Ne couvre pas |
|---|---|---|
| `Reset-PhantomSubmodulePointers` (`start-claude-worker.ps1`, guard #1156 v2, L1846-1909) | worker schedulé | sessions interactives |
| CI `check-submodule-pointer` | les PRs | les push direct sur `main` (token OWNER) |
| `.claude/rules/pr-mandatory.md` | la doctrine | un agent OWNER qui la contourne |

Le trou était donc exactement : **session Claude Code interactive ne passant pas par worker.ps1**.
D'où la règle.

## Procédure — avant tout commit avec pointeur submod modifié

```bash
# 0. Identifier les submodules modifiés ET asserter que l'instrument vise le BON dépôt
#    (incident 2026-09-05, retarget #3454) : dans un worktree neuf, un submodule non peuplé
#    est un répertoire VIDE et `git -C <submod> ...` répond au nom du dépôt PARENT — tous
#    les gardes suivants vérifieraient une propriété réelle du MAUVAIS dépôt (mesuré :
#    3 gardes verts sur le squash d'une PR du parent). Le garde teste le MÉCANISME
#    (`git -C` a remonté au parent), pas un nom d'upstream : il vaut pour les trois
#    submodules sans adaptation — un grep d'URL n'aurait couvert que mcps/internal et
#    crié « MAUVAIS DEPOT » à tort sur roo-code et win-cli/server.
for SUBMOD in $(git status --porcelain | grep -oE '(mcps/[A-Za-z0-9_/.-]+|roo-code)' | sort -u); do
  [ "$(git -C "$SUBMOD" rev-parse --show-toplevel)" != "$(git rev-parse --show-toplevel)" ] \
    || { echo "$SUBMOD : git -C a remonté au PARENT (submodule non peuplé) — STOP"; exit 1; }
done

# 1. Récupérer le HEAD local du submod concerné (exemple : mcps/internal)
SUBMOD_HEAD=$(git -C mcps/internal rev-parse HEAD)

# 2. Fetch upstream
git -C mcps/internal fetch upstream main 2>&1 || git -C mcps/internal fetch origin main

# 3. Vérifier que la SHA est atteignable
git -C mcps/internal merge-base --is-ancestor $SUBMOD_HEAD origin/main \
  && echo "OK reachable" || echo "ORPHAN — STOP"

# 4. Si ORPHAN :
#    - commit local non poussé  -> pousser le submod d'abord (PR + merge)
#    - sinon                    -> git -C mcps/internal reset --hard origin/main
```

## Anti-patterns

- `git submodule update --init --recursive` puis `git add mcps/...` puis `git commit` → checkout
  arbitraire = pointeur arbitraire.
- « Résoudre un conflit submod » sans vérifier la cible : `git checkout HEAD -- mcps/...` ou
  `git checkout --theirs mcps/...` peuvent pointer vers une SHA orpheline.
- Push direct sur `main` avec pointeur changé sans avoir d'abord ouvert **et mergé** la PR submod.

## Pattern correct (PR submod puis parent)

1. Travailler dans le submod : commit + push sur une branche du submod.
2. `gh pr create --repo jsboige/jsboige-mcp-servers ...`
3. Attendre le merge → récupérer la SHA de squash : `gh pr view N --json mergeCommit`.
4. **Après** merge submod seulement, créer le pointer-bump parent vers cette SHA.
5. PR parent → merge.
6. **Après** merge du bump parent, chaque siège lance
   `powershell -ExecutionPolicy Bypass -File scripts/claude/executor-preflight.ps1` — le pré-vol
   tire lui-même `main` (`git pull`), inutile de le faire avant. Son étape
   `ensure-build-fresh` republie le build du RSM quand le vintage servi ne correspond plus au code
   checké ; si le pré-vol rend un exit 10, suivre son message. **Une fusion submod n'est pas un
   déploiement** : le 30/11, ms#2027 (#4872) a été fusionnée à 12:09Z alors qu'ai-01 servait
   encore le build de la veille. Le coordinateur fait donc le bump juste après chaque fusion submod
   qui change le comportement, et non en fin de lot. L'alerte « build servi ≠ gitlink de `main` »
   est suivie par #2766, point 7.

Voir aussi la section « Anti pointer-bump prématuré » de `.claude/rules/pr-mandatory.md`.

## Branches worker — garde de push (#4098, incident po-2026 03/10)

L'incident fondateur (2026-05-11) était un push **direct sur main**. Le 03/10 (po-2026), la même
casse est venue d'une branche **worker** du parent poussée avec un gitlink `mcps/internal` jamais
poussé sur le submodule : `git fetch` cassé flotte-wide (`upload-pack: not our ref` ×4), alors
que main restait propre — les gardes merge/bump (CI `check-submodule-pointer`, postcondition de
fin de cycle) ne voient que main, pas les branches intermédiaires.

Le garde outillé vérifie, avant `git push origin <branche>` du parent, chaque gitlink **modifié
depuis `origin/main`** (le delta seul — un gitlink inchangé depuis la base est déjà atteignable
par construction) :

```bash
python scripts/git/check_gitlinks_pushed.py <branche>     # ou HEAD
python scripts/git/check_gitlinks_pushed.py --json ...    # sortie machine
```

| Exit | Verdict | Geste |
|---|---|---|
| `0` | OK | pousser le parent |
| `1` | ORPHAN — SHA absente des branches remote du submodule | pousser le submodule d'abord (branche + PR), re-vérifier, puis parent |
| `2` | instrument (fetch impossible, dépôt submodule introuvable, ref inconnue, ou lancé depuis un dépôt qui ne déclare aucun `.gitmodules` — un cwd dans le submodule) | réparer l'instrument, jamais bypasser ; une ref seulement remote s'écrit `origin/<ref>` |

Le dépôt du submodule est résolu via `--git-common-dir` du parent (`<common>/modules/<path>`),
jamais `git -C <path>` — un submodule non peuplé dans un worktree fait remonter `git -C` au
parent (garde 0 ci-dessus) ; le garde est donc exécutable depuis un worktree neuf. `--no-fetch`
vérifie sur les refs locales (offline). Vérifié 20/10 sur les trois verdicts : delta nul (OK),
gitlink atteignable (`c487b7cd` → porteurs listés), SHA locale jamais poussée (ORPHAN + levier).

## Cas légitimes de modification d'un pointeur

- Bundle pointer-bump après merge de plusieurs PRs submod (pattern cycle 31 W7).
- Re-bump après un squash-merge qui a changé la SHA cible.
- Recovery après corruption : repointer vers une SHA canonique connue atteignable.

Dans **tous** ces cas, la vérification `cat-file -e` après fetch reste obligatoire.

## Corroboration croisée du défaut `git -C` (2026-09-05)

Deux machines, deux objets, **un seul mécanisme** :

| Siège | Objet | Symptôme |
|---|---|---|
| ai-01 (retarget #3454) | gitlink `mcps/internal` | trois gardes vertes sur `b141dc32`, le squash d'une PR **du parent**, écrit dans le gitlink du submodule |
| po-2024 (c.364) | husks `wt-worker-po-2024-*` | « dir vide → `status`/`wc` issus du parent » |

**`git -C` sur un répertoire non-peuplé répond au nom du parent.** C'est la *lecture* qui est
empoisonnée : à l'écriture, la mauvaise valeur est déjà en main et les gardes la valident. D'où le
placement du garde de mécanisme **avant** toute lecture, et non en contrôle final.

## Préfixe vs chaîne exacte — incident 2026-08-07 (PR #3056)

`git update-index --cacheinfo` exige un SHA **complet à 40 caractères** et **ne valide rien**. Les
gardes `cat-file -e` / `merge-base --is-ancestor` acceptent en revanche une **abréviation**, que git
résout correctement. Les deux propriétés se combinent en un piège :

- écrit dans le gitlink : `45388458d0e05e02…`
- attendu : `45388458191dec35…`
- vérifié « avec succès » : `45388458` — les 8 premiers caractères, communs aux deux

Résultat : CI rouge sur `upload-pack: not our ref`, avec toutes les gardes au vert.

La relecture `git ls-files -s` existe précisément pour rattraper ce que `--cacheinfo` ne valide
pas — **comparée sur le préfixe, elle ne rattrape rien.** Ne jamais recopier ni reconstituer une
SHA à la main : la lire en entier dans une variable, comparer la valeur **écrite** à la valeur
**voulue** sur les 40 caractères.

**Bloc complet (déporté de la règle v2.2.0, #2368) :**

```bash
SHA=$(git -C <submod> rev-parse origin/main)          # 40 car., jamais une abréviation
[ ${#SHA} -eq 40 ] || { echo "pas un SHA complet — STOP"; exit 1; }
git -C <submod> cat-file -e "$SHA^{commit}" || exit 1
git -C <submod> merge-base --is-ancestor "$SHA" origin/main || exit 1
git update-index --cacheinfo 160000,$SHA,mcps/internal
[ "$(git ls-files -s mcps/internal | awk '{print $2}')" = "$SHA" ] || { echo "DIVERGENCE — STOP"; exit 1; }
```

## Rattrapage de second ordre — lire ce que la SHA porte (#3454)

En toutes circonstances, vérifier le **sujet du commit** que la SHA désigne, pas seulement qu'elle
existe :

```bash
git -C <submod> log -1 --format=%s "$SHA"
```

Un titre de PR de roo-extensions là où on attend un commit `jsboige-mcp-servers` signe le mauvais
dépôt, même quand chaque garde isolée est verte. **C'est ce contrôle qui a rattrapé l'incident du
2026-09-05 (retarget #3454) — aucune des trois gardes formelles ne l'a fait** (cf. § Corroboration
croisée : trois contrôles qui partagent le même instrument n'en font qu'un).

## Post-mortem — pointeur orphelin détecté sur `main`

1. **NE PAS force-push** sur `main` (interdit, et risque de perte de travail utilisateur).
2. Créer une PR de fix qui repointe vers la SHA canonique (lineage `main` upstream).
3. Documenter l'incident dans MEMORY.md : les SHAs et le commit fautif.
4. Proposer un fix structurel sur le dashboard pour approbation utilisateur.

---

> Passages retirés de `.claude/rules/submod-pointer-safety.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

les sessions interactives OWNER — c'est le trou que cette règle ferme.
Un gitlink orphelin sur une branche **worker** (jamais mergée sur main) casse tout autant
`git fetch` flotte-wide que sur main — mesuré po-2026 03/10 (`upload-pack: not our ref` ×4).
**Avant `git push origin <branche>` du parent** : chaque gitlink modifié depuis `origin/main`
doit être atteignable depuis une branche remote du submodule. Organe :
Le delta seul est vérifié (gitlink inchangé depuis la base = déjà atteignable) ; le dépôt
submodule est résolu via `--git-common-dir`, jamais `git -C <path>` (garde 0). Rémediation
identique : pousser le submodule d'abord (branche + PR), le parent ensuite.
**Rattrapage de second ordre :** lire **ce que la SHA porte** (`git -C <submod> log -1
--format=%s "$SHA"`) — un titre de PR du parent là où on attend un commit submod signe le mauvais
dépôt, même toutes gardes vertes. C'est ce contrôle qui a rattrapé #3454, aucune des trois gardes.
`git update-index --cacheinfo` ne valide rien et exige 40 caractères ; les autres gardes acceptent
une abréviation — on peut « vérifier » `45388458` pendant que le gitlink stocke une autre SHA aux
8 premiers caractères près. **Ne jamais recopier ni reconstituer une SHA** : la lire en entier
dans une variable, comparer la valeur **écrite** à la valeur **voulue** sur les 40 caractères.
**Bloc bash complet :** [`submod-pointer-safety-procedure.md`](../../docs/harness/reference/submod-pointer-safety-procedure.md)
---

---

> Passages retirés de `.claude/rules/submod-pointer-safety.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

Le delta seul est vérifié ; le dépôt submodule est résolu via `--git-common-dir`, jamais `git -C <path>`. Rémédiation identique : pousser le submodule d'abord (branche + PR), le parent ensuite.
Un submodule non peuplé (worktree neuf) est un répertoire **vide** : `git -C <submod> …` remonte
alors au dépôt **parent** et répond en son nom — les autres gardes vérifient une propriété réelle
du **mauvais** dépôt. Le garde teste le **mécanisme**, avant toute lecture :
`git update-index --cacheinfo` ne valide rien et exige 40 caractères ; les autres gardes acceptent une abréviation. **Ne jamais recopier ni reconstituer une SHA** : la lire en entier dans une variable, comparer la valeur **écrite** à la valeur **voulue** sur les 40 caractères.
**Procédure complète (blocs bash, boucle multi-submodules), incident fondateur, cas légitimes,
post-mortem :** [`docs/harness/reference/submod-pointer-safety-procedure.md`](../../docs/harness/reference/submod-pointer-safety-procedure.md)

---

> Passages retirés de `.claude/rules/submod-pointer-safety.md` le 2026-12-01 (rx#5039, passe 3), conservés ici verbatim : récits, mesures et explications. La règle en vigueur est le fichier de règle.

Un gitlink orphelin sur une branche **worker** (jamais mergée sur main) casse tout autant `git fetch` flotte-wide que sur main. **Avant `git push origin <branche>` du parent** : chaque gitlink modifié depuis `origin/main` doit être atteignable depuis une branche remote du submodule. Organe :

Un submodule non peuplé (worktree neuf) est un répertoire **vide** : `git -C <submod> …` remonte alors au dépôt **parent** et répond en son nom. Le garde teste le **mécanisme**, avant toute lecture :

Rattrapage de second ordre (#3454) : lire **ce que la SHA porte** (`git -C <submod> log -1 --format=%s "$SHA"`) — un titre de PR du parent là où on attend un commit submod signe le mauvais dépôt, même toutes gardes vertes.

---

> Passages retirés de `.claude/rules/submod-pointer-safety.md` le 2026-12-13 (#5039, passe 3), conservés ici verbatim : commandes (déjà présentes dans ce document, aux sections « Garde 0 » et « push du parent »). La règle en vigueur est le fichier de règle.

```bash
python scripts/git/check_gitlinks_pushed.py <branche>   # exit 1 = ORPHAN, STOP
```

```bash
[ "$(git -C <submod> rev-parse --show-toplevel)" != "$(git rev-parse --show-toplevel)" ] \
  || { echo "git -C a remonté au PARENT (submodule non peuplé) — STOP"; exit 1; }
```

