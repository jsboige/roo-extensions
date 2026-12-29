# Cycle de vie des worktrees — pas d'orphelin

**Version :** 1.5.0 (#5942) · **Origine :** [PROPOSAL] po-2026 (20/08)
**Détail :** [worktree-lifecycle-detailed.md](../../docs/harness/reference/worktree-lifecycle-detailed.md)

## Règle

**Un worktree n'est pas un lieu de stockage. La PR l'est.** À la fin de chaque session, l'agent
répond de l'état de **ses** worktrees. Trois issues, pas quatre :

1. **Le contenu a de la valeur → PR.**
2. **Supplanté → suppression propre**, preuves d'abord : `git worktree remove`, puis la branche
   **séparément**, puis `git worktree prune`. L'état de livraison se lit dans `gh pr view --json state`
   — **jamais dans l'ascendance** (squash). `state=MERGED` → `git branch -D` ; branche jamais poussée
   et sans valeur → `git branch -d`. Un `-d` qui passe après squash n'est **pas** une preuve de livraison.
3. **Doute réel → arbitrage humain.**

## Garde-fous permanents

- `worktree remove` ne supprime **jamais** la branche. Seul **detached HEAD** perd du travail au
  retrait : `git branch --show-current` **avant** tout commit ; vide → branche de recovery d'abord.
- **Jamais de `rm -rf` sur un worktree** ; passer par `git worktree remove`.
- **Jonction = frontière** : jamais de `git worktree remove` nu — il **suit** une jonction et supprime
  l'arbre **cible**. Délier **tout** d'abord (`Remove-ReparsePointsUnder`, `path-guards.ps1`), puis
  vérifier qu'aucun ne survit. Jonctions `.mathlib-cache` et projet SEED : **intouchables**.
- **Sale ≠ orphelin** : `git status` et `git diff` avant tout retrait forcé ; préserver le non-livré.
- **Preuves avant suppression de branche** — état de PR lu, ou absence de contenu constatée.
- Worktree imbriqué dans un submodule (#2123) : `git rev-parse --show-toplevel` avant
  `git worktree add`.
