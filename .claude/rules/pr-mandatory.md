# PR Obligatoire — Zero Push Direct sur Main

**Version:** 3.6.0 (slim 2 — narratives déportées vers les docs de référence, #2368)
**MAJ:** 2026-09-25

---

## Regle Absolue

**AUCUN push direct sur `main`.** Tout changement passe par worktree → PR → review → merge.

## Workflow PR — Claude Code

1. **Anti-double-claim** : vérifier PR concurrente dans les **DEUX dépôts**, frontière de mot sur le numéro — [`agent-claim-discipline.md`](agent-claim-discipline.md) § Pre-Claim.
2. **Créer worktree :** `git worktree add .claude/worktrees/wt-{desc} -b wt/{desc}` — jamais imbriqué dans un submodule (#2123).
3. **Travailler :** commits atomiques, tests passent
4. **Créer PR :** `gh pr create`
5. **Review → Merge (squash)**
6. **Cleanup :** `git worktree remove` + `git branch -D`

## Repertoires PROTEGES

Liste unique : [`no-deletion-without-proof.md`](no-deletion-without-proof.md) § Repertoires PROTEGES (#2884).

## Review Checklist

Anti-double-claim OK · pas de suppression sans preuve (ni dans PROTEGES) · tests préservés, pas de
stubs · pas de console.log · build + tests passent · submod pointer reachable depuis origin/main.

## Anti Pointer-Bump Premature (#1799)

**Un pointer-bump parent ne doit être créé QU'APRÈS merge de la PR submod source.** Séquence et incidents : [`pr-workflow-guards.md`](../../docs/harness/reference/pr-workflow-guards.md). Garde interactive `cat-file -e` : [`submod-pointer-safety.md`](submod-pointer-safety.md).

## Detached HEAD Guard (#1666 Phase A2)

**Vérifier `git branch --show-current` avant chaque commit dans un worktree** ; si vide, créer
`git checkout -b worker/recovery-YYYYMMDD-HHmmss` **avant** de committer — un commit sur HEAD

## Identite `gh` (#3032)

**La garde d'identité va dans la MÊME commande que l'action** (`gh auth switch --user X && [ "$(gh api user --jq .login)" = "X" ] && <action>`). Jamais deux actions publiques avec `gh auth switch` en parallèle (lectures parallèles OK).

## Economie d'identite review (#2368)

## Bodies gh : `--body-file`, jamais `--body` inline (#2368)

Dans `--body "..."`, les backticks markdown sont de la substitution de commande bash : corps écorché, **exit code 0**, retry « propre » = **doublon**. Toujours `--body-file` ; `gh issue close` n'expose pas `--comment-file` → commenter **puis** fermer.
**Trivial auto-merge policy (#1582) :** [pr-trivial-merge-policy.md](../../docs/harness/reference/pr-trivial-merge-policy.md) · workflow Roo : [pr-workflow-guards.md](../../docs/harness/reference/pr-workflow-guards.md)
