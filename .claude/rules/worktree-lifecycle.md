# Cycle de vie des worktrees — pas d'orphelin

**Version :** 1.5.0 (3e occurrence de l'incident jonction, po-2024 29/12 : la règle nommait `git worktree remove`, qui est la commande qui SUIT les jonctions) · **Origine :** [PROPOSAL] po-2026 (20/08), approuvée par l'utilisateur
**Détail (jonctions, incidents, coût des purges) :** [worktree-lifecycle-detailed.md](../../docs/harness/reference/worktree-lifecycle-detailed.md)

---

## Règle

**Un worktree n'est pas un lieu de stockage. La PR l'est.** À la fin de chaque session, l'agent
répond de l'état de **ses** worktrees. Trois issues, pas quatre :

1. **Le contenu a de la valeur → PR.**
2. **Supplanté → suppression propre**, preuves d'abord : `git worktree remove`, puis la branche
   **séparément**, puis `git worktree prune`. L'état de livraison se lit dans `gh pr view --json state`
   — **jamais dans l'ascendance** (le squash la réécrit). `state=MERGED` → `git branch -D` ; branche
   jamais poussée et sans valeur → `git branch -d`. Un `-d` qui passe après squash n'est **pas** une
   preuve de livraison.
3. **Doute réel → arbitrage humain.**

## Garde-fous permanents

- `worktree remove` ne supprime **jamais** la branche. Seul **detached HEAD** perd du travail au
  retrait : `git branch --show-current` **avant** tout commit ; vide → branche de recovery d'abord.
- **Jamais de `rm -rf` sur un worktree, et jamais de `git worktree remove` NU** : délier d'abord
  **TOUS** les points de jonction sous la cible avec le helper `Remove-ReparsePointsUnder`
  (`scripts/common/path-guards.ps1`) — il retire le lien sans suivre sa cible. Si un point survit,
  on ne supprime **rien**. Les scripts de cleanup le font déjà (`scripts/claude/worktree-cleanup.ps1`,
  `scripts/maintenance/cleanup-orphan-worktrees.ps1`) ; `scripts/worktrees/cleanup-worktree.ps1`
  (F2, workflow PR) le fait désormais aussi.
  `git worktree remove` **suit** une jonction et supprime l'arbre **cible** — mesuré 10/10 sur
  PS 5.1.26100 : préfixe alphabétique supprimé, arrêt à la première entrée insupprimable, exit
  `Invalid argument`, worktree déenregistré quand même. **3e occurrence le 29/12 (po-2024)** :
  154 fichiers suivis du RSM du clone principal, `.env`, `build/`, 398 paquets d'un arbre de
  dépendances vidés (05/10 : 144 fichiers ; ai-01 29/09 : 147 fichiers).
- **Jonction = frontière** : délier **TOUS** les points de jonction, pas seulement ceux dont la
  cible est sous `node_modules/`. Le lien de workspace `node_modules/<paquet>` → `<dossier du
  paquet>` pointe **hors** de `node_modules/` : c'est celui-là qui a emporté l'arbre cible le
  29/12. Un déliement au filtre trop étroit est la **cause** de l'incident, pas sa parade.
  Jonctions `.mathlib-cache` et projet SEED : **intouchables**.
- **Sale ≠ orphelin** : `git status` et `git diff` avant tout retrait forcé ; préserver le non-livré.
- **Preuves avant suppression de branche** — état de PR lu, ou absence de contenu constatée.
- Worktree imbriqué dans un submodule = défaut (#2123) : `git rev-parse --show-toplevel` avant
  `git worktree add`.
