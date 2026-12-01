# Cycle de vie des worktrees — pas d'orphelin

**Version:** 1.3.0 (recette jonction ; incident po-2023 29/11 — narratif déporté, lien en pied de fichier)
**Origine :** [PROPOSAL] po-2026 (20/08), approuvée par l'utilisateur — ancrages (a) + (b)

---

## Règle

**Un worktree n'est pas un lieu de stockage. La PR l'est.**

À la fin de chaque session, l'agent est responsable de l'état de **ses** worktrees. Trois issues, pas quatre :

1. **Le contenu a de la valeur → le livrer en PR.**
2. **Le contenu est supplanté → suppression propre**, preuves d'abord : `git worktree remove`, puis la branche **séparément**, puis `git worktree prune`. L'état de livraison se lit dans `gh pr view --json state` — **jamais dans l'ascendance** (le squash la réécrit). `state=MERGED` lu → `git branch -D` ; branche jamais poussée et sans valeur → `git branch -d`. **`-d` ne refuse PAS systématiquement après un squash-merge** — un `-d` qui passe n'est donc pas une preuve de livraison.
3. **Doute réel → arbitrage humain.**

## `worktree remove` ne supprime **jamais** la branche

Seul le cas **detached HEAD** perd réellement du travail au retrait : vérifier `git branch --show-current` **avant** tout commit dans un worktree ; si le résultat est vide, créer une branche de recovery avant de committer.

## Garde-fous permanents

- **Jamais de `rm -rf` sur un worktree.** Passer par `git worktree remove`.
- **Jonction = frontière : délier avant tout remove**, puis vérifier récursivement l'absence de points de réanalyse ; procédure détaillée ci-dessous.
- **Sale ≠ orphelin** : examiner `git status` et `git diff` avant tout retrait forcé ; préserver les modifications non livrées.

- **Jonctions `.mathlib-cache` et projet SEED : intouchables.**
- **Preuves avant suppression de branche** — état de PR lu, ou absence de contenu constatée.
- Un worktree imbriqué dans un submodule est un défaut en soi (#2123) : vérifier `git rev-parse --show-toplevel` avant `git worktree add`.

## Balayage (ancrage b)

Pourquoi l'ascendance ne dit rien (squash-merge), coût des purges, incidents : [worktree-lifecycle-detailed.md](../../docs/harness/reference/worktree-lifecycle-detailed.md)
