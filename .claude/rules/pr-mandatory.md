# PR Obligatoire — Zero Push Direct sur Main

**Version :** 3.9.0 (`gh-as` #5533, cleanup #5942) · **Guards (pointer-bump, Roo, trivial auto-merge) :** [pr-workflow-guards.md](../../docs/harness/reference/pr-workflow-guards.md) · [pr-trivial-merge-policy.md](../../docs/harness/reference/pr-trivial-merge-policy.md)

---

## Règle absolue

**AUCUN push direct sur `main`.** Tout changement passe par worktree → PR → review → merge.

## Workflow PR

1. **Anti-double-claim** : PR concurrente vérifiée dans les **DEUX dépôts**, frontière de mot sur le
   numéro — [`agent-claim-discipline.md`](agent-claim-discipline.md) § Pre-Claim.
2. **Worktree :** `git worktree add .claude/worktrees/wt-{desc} -b wt/{desc}` — jamais imbriqué dans un
   submodule (#2123).
3. **Travailler** : commits atomiques, tests passent.
4. **PR** : `gh pr create`. **Toujours `--body-file`** pour toute commande `gh` qui porte un corps
   (`pr create`, `issue create|comment`) — dans `--body "..."` les backticks sont une substitution
   bash : corps écorché, exit 0, retry « propre » = **doublon**.
5. **Review → merge (squash)**.
6. **Cleanup** : [worktree-lifecycle](worktree-lifecycle.md) + `git branch -D`.

## Garde-fous

- **Dépôts protégés** : liste unique dans [`no-deletion-without-proof.md`](no-deletion-without-proof.md)
  § Repertoires PROTEGES.
- **Review** : anti-double-claim OK · pas de suppression sans preuve (ni dans PROTEGES) · tests préservés, pas de stubs ·
  pas de `console.log` · build + tests passent · gitlink atteignable depuis `origin/main`.
- **Pointer-bump parent** seulement **APRÈS** merge de la PR submod source.
- **Detached HEAD** : `git branch --show-current` avant chaque commit de worktree ; vide → créer
  `worker/recovery-YYYYMMDD-HHmmss` avant de committer.
- **Identité `gh`** : la garde va dans la MÊME commande que l'action
  (`gh auth switch --user X && [ "$(gh api user --jq .login)" = "X" ] && <action>`) ; jamais deux
  actions publiques en parallèle (lectures parallèles OK). **Préférer** la forme épinglée :
  `bash scripts/github/gh-as.sh X <gh args…>`, sans toucher le compte actif ; la bascule gardée
  reste valable — [`gh-identity-concurrency.md`](../../docs/harness/reference/gh-identity-concurrency.md).
- **`gh issue close`** n'expose pas `--comment-file` : commenter **puis** fermer.
