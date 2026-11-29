# Cycle de vie des worktrees — pas d'orphelin

**Version:** 1.3.0 (recette jonction : helper + recomptage sur tout l'arbre, incident po-2023 du 29/11 ; slim — narratif déporté vers `docs/harness/reference/worktree-lifecycle-detailed.md`, claudish#445)
**Origine :** [PROPOSAL] po-2026 (20/08), approuvée par l'utilisateur — ancrages (a) + (b)

---

## Règle

**Un worktree n'est pas un lieu de stockage. La PR l'est.**

À la fin de chaque session, l'agent est responsable de l'état de **ses** worktrees. Trois issues, pas quatre :

1. **Le contenu a de la valeur → le livrer en PR.** Une PR ouverte conserve le travail, le rend visible et reviewable. Un worktree ne fait aucune des trois.
2. **Le contenu est supplanté → suppression propre**, preuves d'abord : `git worktree remove`, puis la branche **séparément**, puis `git worktree prune`. L'état de livraison se lit dans `gh pr view --json state` — **jamais dans l'ascendance** (le squash la réécrit). `state=MERGED` lu → `git branch -D` ; branche jamais poussée et sans valeur → `git branch -d`. **`-d` ne refuse PAS systématiquement après un squash-merge** (son critère : « contenue dans HEAD **ou** dans son upstream de suivi ») — un `-d` qui passe n'est donc pas une preuve de livraison.
3. **Doute réel → arbitrage humain.** Le doute n'est pas une raison de laisser traîner, c'est une raison de demander.

## Le piège qui rend cette règle nécessaire

**Sous squash-merge, aucune propriété du graphe git ne dit « livré »** : `git log main..<branche>` et `git cherry` affichent des commits même quand le travail est mergé — la branche d'origine n'est plus ancêtre de `main`. L'état de PR tranche, pas l'ascendance :

```bash
gh pr view <N> --repo <owner>/<repo> --json state,mergedAt
```

Un agent qui vérifierait l'ascendance conclurait « travail non livré » sur une PR mergée, et garderait indéfiniment des worktrees morts (→ 4 vagues de purge manuelle ; récit : doc détaillé).

## `worktree remove` ne supprime **jamais** la branche

Deux gestes distincts, toujours — sinon une branche locale de plus à chaque cycle (#2638 : 151 `wt/worker-*` accumulées, cleanup user-gated).

Seul le cas **detached HEAD** perd réellement du travail au retrait : vérifier `git branch --show-current` **avant** tout commit dans un worktree ; si le résultat est vide, créer une branche de recovery avant de committer.

## Garde-fous permanents

- **Jamais de `rm -rf` sur un worktree.** Passer par `git worktree remove`.
- **Jonction = frontière : délier AVANT tout remove.** `git worktree remove` **suit les jonctions** (`mklink /J`) et supprime tout ce qui y est atteignable — y compris dans le checkout principal (incident fondateur po-203 c.525 du 05/10, 144 fichiers trackés ; récit : doc détaillé). Recette, **avant tout `worktree remove`/`rm`** :
  1. **délier avec le helper** : `. ./scripts/common/path-guards.ps1`, puis `Remove-ReparsePointsUnder -Path <worktree>` — il parcourt **tout** l'arbre sans descendre dans les reparse points ; `AllUnlinked` à `$false` : ne rien supprimer. À la main, un lien se délie **sans le traverser** : `[IO.Directory]::Delete($j, $false)` (équivalent `rmdir` nu — jamais `Remove-Item -Recurse`, jamais `rm -rf`, jamais `/S`) ;
  2. **recompter sur tout l'arbre** : `Get-ChildItem -LiteralPath <worktree> -Recurse -Force -Attributes ReparsePoint` doit rendre **0**. Un relevé **au premier niveau** (`Get-ChildItem -Force | Where-Object LinkType`) ne mesure pas l'arbre : un worktree de sous-dépôt peut porter sa jonction `node_modules` **sous un membre** (`servers/<membre>/node_modules`), invisible de ce relevé (29/11 : « 0 reparse point » rendu sur un worktree qui en portait une — 720 paquets de premier niveau du checkout principal supprimés) ;
  3. seulement ensuite remove/rm.

  **`error: failed to delete '<worktree>': Invalid argument`** se lit d'abord comme un remove qui a suivi une jonction, pas comme un défaut de chemin long (mesuré le 29/11) : il s'est arrêté à la première entrée qu'il ne pouvait pas supprimer, le worktree est **désenregistré quand même**, et la cible est amputée de tout ce qui précédait cette entrée. Ne pas réessayer — mesurer la cible tout de suite.
- **Sale ≠ orphelin.** `worktree remove` refuse un worktree avec modifications non commitées sans `--force`. Ce refus est une protection : des modifications non commitées peuvent être du travail jamais livré ailleurs. Examiner le contenu (`git status` + `git diff` dans le worktree) **avant** d'utiliser `--force` — pas l'inverse.
- **Jonctions `.mathlib-cache` et projet SEED : intouchables.**
- **Preuves avant suppression de branche** — état de PR lu, ou absence de contenu constatée.
- Un worktree imbriqué dans un submodule est un défaut en soi (#2123) : vérifier `git rev-parse --show-toplevel` avant `git worktree add`.

## Balayage (ancrage b)

Le tick Maintenance signale à l'agent **propriétaire** les worktrees sans session vivante depuis > 24 h. Il **notifie**, il ne supprime pas : le tick voit la saleté, l'agent connaît l'intention. La décision reste chez celui qui a ouvert le worktree.

---

**Narratif déporté (révisions, coût des 4 vagues, mécanique squash-merge détaillée, incident jonction) :** [`docs/harness/reference/worktree-lifecycle-detailed.md`](../../docs/harness/reference/worktree-lifecycle-detailed.md)
