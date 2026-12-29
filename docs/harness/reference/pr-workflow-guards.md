# Garde-fous du workflow PR — détail et incidents fondateurs

**Déporté de** `.claude/rules/pr-mandatory.md` v3.5.1 (lignes 27-35, 58-74, 76-87, 105-127)
le 2026-09-13.
**Issues :** #2123 (worktrees imbriqués) · #1799 (pointer-bump prématuré) · #1666 Phase A2
(detached HEAD) · #2368 (économie d'identité, `--body-file`) · #5942 (retrait du worktree nu)

La règle auto-chargée garde les impératifs. Ce document porte les incidents, les workflows pas à
pas et les anti-patterns mesurés — on le lit quand on prépare le geste, pas à chaque conversation.

---

## Worktrees imbriqués dans un submodule (#2123, incident 2026-05-22)

Un worktree doit toujours vivre dans le repo git **qui le gère**.

| Chemin | Verdict |
|---|---|
| `.claude/worktrees/wt-foo` dans le repo parent | **OK** — worktree du repo parent |
| `../roo-extensions-wt/wt-foo` (hors du repo), via `create-worktree.ps1` | **OK** |
| `mcps/internal/.claude/worktrees/wt-foo` | **INTERDIT** — worktree du submodule imbriqué dans le working tree du parent → **136k fichiers fuient comme untracked** |

**Garde :** avant `git worktree add`, vérifier `git rev-parse --show-toplevel`. Si ce toplevel est
dans un sous-répertoire d'un repo parent (ex. `mcps/internal`), le worktree sera imbriqué →
utiliser un chemin **en dehors** du working tree, ou travailler directement dans le submodule sans
worktree.

## Le retrait du worktree n'est jamais nu (#5942, 3e occurrence jonction 2026-12-29)

`git worktree remove` **suit** une jonction et supprime l'arbre de sa **cible**. Le lien de
workspace `node_modules/<paquet>` → `<dossier du paquet>` pointe **hors de `node_modules/`** : le
29/12, sur po-2024, il a emporté 154 fichiers suivis du serveur RSM du clone principal, son `.env`
et `build/` (après le 05/10 sur po-203 et le 29/11 sur po-2023).

L'étape 6 du workflow **prescrivait** ce retrait nu — une règle auto-chargée qui enseignait le
geste qui détruit, en contradiction avec `worktree-lifecycle.md` qui l'interdisait. Elle renvoie
désormais à cette règle, qui nomme le geste : délier **tous** les reparse points
(`Remove-ReparsePointsUnder`, `scripts/common/path-guards.ps1`), refuser si un lien survit, puis
retirer. Un filtre sur les cibles sous `node_modules/` ne couvre pas le lien de workspace ; les
scripts F1/F2/F3 et le lanceur worker appliquent tous la garde.

## Pointer-bump prématuré (#1799, post cycle 22ter cascade CI)

**Risque :** créer un pointer-bump parent avant que la PR submod source soit mergée → SHA
orpheline, `check-submodule-pointer` en échec systématique.

**Workflow correct :**

1. Le worker crée la PR submod (ex. `mcps/internal` PR #234).
2. Attendre le merge : `gh pr view 234 --json state` = `MERGED`.
3. Récupérer la SHA mergée : `git -C mcps/internal rev-parse origin/main`.
4. **Alors seulement** créer le bump parent vers cette SHA.

**Anti-pattern observé (cycle 22ter) :** PRs #1788, #1793, #1795, #1796 toutes en échec CI, leurs
pointeurs visant des SHAs non mergées. Résolu par re-création post-merge.

**Variante interactive (incident `67514ec1`, 2026-05-11) :** un agent résout un conflit submod en
checkant out une SHA locale jamais poussée → pointeur orphelin sur `main`, `fetch` cassé
flotte-wide. Les sessions interactives ne passent pas par `worker.ps1` (qui a son
`Reset-PhantomSubmodulePointers`) : c'est le trou que couvre
[`.claude/rules/submod-pointer-safety.md`](../../../.claude/rules/submod-pointer-safety.md).

**Alternative coordinateur :** bundle pointer-bump (pattern #1764, #1801) — une PR parent groupant
plusieurs merges submod = moins de PRs, moins de races.

## Detached HEAD (#1666 Phase A2)

Un commit sur detached HEAD est **orphelin** — perdu au cleanup du worktree.

1. Avant commit : `git symbolic-ref -q HEAD` — si échec, **ne pas committer**.
2. Si detached : `git checkout -b worker/recovery-YYYYMMDD-HHmmss`, puis committer.
3. Après commit : vérifier que `git symbolic-ref -q HEAD` passe.

**Automatique :** `start-claude-worker.ps1` implémente ce garde (ligne 1903) ; en cas de recovery,
le nom de branche est rapporté dans le `[RESULT]`.

**Claude Code :** vérifier `git branch --show-current` avant chaque commit dans un worktree. Vide
ou `(HEAD detached` → créer une branche de recovery d'abord.

## `--body-file` : pourquoi `--body` inline est piégé (#2368)

Dans `--body "..."` à guillemets doubles, les backticks markdown sont de la **substitution de
commande** pour bash : chaque span `` `code` `` du corps s'exécute avant que `gh` ne voie la chaîne.

Un span qui échoue (glob sans correspondance, commande inexistante) laisse le post **partir quand
même** — stderr affiche l'erreur, **l'exit code reste 0** — avec un corps écorché. Le retry
« propre » crée alors un **doublon**.

**Incident fondateur :** review `CHANGES_REQUESTED` au body tronqué, PR #2864.

**Mesure du 13/11/2026 :** la PR #4703, ouverte par le pont Copilot avec un corps passé en ligne
(RAPPORTÉ par le coordinateur), a perdu deux fois le nom de variable `$copilotWt` (corps d'origine
relu dans l'historique d'édition : `` ` = $null` ``) ; le même corps a gardé `$TargetRepoSlug`, et
la cause exacte n'est pas établie.

Règles qui en découlent (dans la règle auto-chargée) : toujours `--body-file` ; `gh issue close`
n'expose pas `--comment-file`, donc commenter d'abord puis fermer ; un stderr montrant une erreur
shell impose de **vérifier via l'API avant de retenter**.

## Économie d'identité review (#2368, promotion T5→T3)

L'`APPROVE` sous `jsboige` (compte partagé) **se dépense** : un 2ᵉ approval ne déplace rien, et la
même identité OWNER sert aussi à merger — chaque usage est un conflit `gh` potentiel de plus
(#3032, voir [`gh-identity-concurrency.md`](gh-identity-concurrency.md)).

Avant de poster un APPROVE : lire `gh pr view N --json reviews`. Si un reviewer qualifiant a déjà
approuvé **sur la tête courante**, faire sa passe indépendante en **COMMENT**. Réserver l'APPROVE
aux deux cas où il déplace quelque chose : (1) ma review est la première qualifiante, (2) la branch
protection exige une seconde review.

**La forme épinglée par processus** (#5533) tient la garde d'identité — assertée par `GET /user`,
refus sinon, avant d'agir — sans réécrire le compte actif du siège, donc sans conflit `gh` entre
lanes : `bash scripts/github/gh-as.sh <compte> <gh args…>` (`scripts/github/gh-as.ps1 -Account
<compte> …` sous PowerShell). Les bascules restantes se comptent avec
`scripts/diagnostic/count-gh-auth-switches.py`. Les passages archivés plus bas gardent la forme
qu'ils avaient lors de leur retrait — [`gh-identity-concurrency.md`](gh-identity-concurrency.md).

---

**Règle canonique :** [`.claude/rules/pr-mandatory.md`](../../../.claude/rules/pr-mandatory.md)
**Voir aussi :** [`pr-trivial-merge-policy.md`](pr-trivial-merge-policy.md) ·
[`gh-identity-concurrency.md`](gh-identity-concurrency.md) ·
[`submod-pointer-safety-procedure.md`](submod-pointer-safety-procedure.md)

---

> Passages retirés de `.claude/rules/pr-mandatory.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

`gh` n'a aucun modèle de concurrence : l'identité vit dans un `hosts.yml` machine-global que
d'autres processus réécrivent — un `gh auth status` de début de session ne dit rien de la commande
suivante. **La garde d'identité va dans la MÊME commande que l'action**
(`gh auth switch --user X && [ "$(gh api user --jq .login)" = "X" ] && <action>`). Jamais deux
actions publiques avec `gh auth switch` en parallèle (lectures parallèles OK).
**Détail et pistes écartées :** [`gh-identity-concurrency.md`](../../docs/harness/reference/gh-identity-concurrency.md)
**Incidents fondateurs :** [`pr-workflow-guards.md`](../../docs/harness/reference/pr-workflow-guards.md)
---
**Trivial auto-merge policy (#1582) :** [`docs/harness/reference/pr-trivial-merge-policy.md`](../../docs/harness/reference/pr-trivial-merge-policy.md)

---

> Passages retirés de `.claude/rules/pr-mandatory.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

1. **Anti-double-claim** : vérifier PR concurrente dans les **DEUX dépôts** (une PR submod vit
   dans `jsboige/jsboige-mcp-servers`, #3407), frontière de mot sur le numéro — commande canonique
   dans [`agent-claim-discipline.md`](agent-claim-discipline.md) § Pre-Claim.
2. **Créer worktree :** `git worktree add .claude/worktrees/wt-{desc} -b wt/{desc}` — jamais
   imbriqué dans un submodule (#2123 : vérifier `git rev-parse --show-toplevel` avant).
## Workflow PR — Roo
- **-complex** : push + PR depuis le worktree · **-simple** : committer sur branche, Claude Worker
  crée la PR · **Orchestrateurs** : NE PAS toucher au code.
**Un pointer-bump parent ne doit être créé QU'APRÈS merge de la PR submod source** — avant, la SHA
est orpheline et `check-submodule-pointer` échoue systématiquement. Séquence complète et incidents :
[`pr-workflow-guards.md`](../../docs/harness/reference/pr-workflow-guards.md). Garde interactive
`cat-file -e` : [`submod-pointer-safety.md`](submod-pointer-safety.md).
détaché est orphelin, perdu au cleanup du worktree.
`gh` n'a aucun modèle de concurrence : l'identité vit dans un `hosts.yml` machine-global que d'autres processus réécrivent. **La garde d'identité va dans la MÊME commande que l'action** (`gh auth switch --user X && [ "$(gh api user --jq .login)" = "X" ] && <action>`). Jamais deux actions publiques avec `gh auth switch` en parallèle (lectures parallèles OK).
première review qualifiante ou à une 2e review exigée.
Dans `--body "..."`, les backticks markdown sont de la substitution de commande bash : corps
écorché, **exit code 0**, retry « propre » = **doublon**. Toujours `--body-file` (`gh pr
review/comment`, `gh issue create|comment`) ; `gh issue close` n'expose pas `--comment-file` →
commenter **puis** fermer. Stderr d'erreur shell → vérifier via l'API avant de retenter.
MEMORY.md (`~/.claude/projects/…`), dashboards (GDrive), fichiers gitignored — non versionnés.
**Mais** `.claude/rules/` et `.roo/rules/` sont versionnés et sous branch protection → **PR
obligatoire** (#3140) : un OWNER qui passe en direct exerce un privilège d'identité, pas une
propriété du chemin.
**Trivial auto-merge policy (#1582) :** [pr-trivial-merge-policy.md](../../docs/harness/reference/pr-trivial-merge-policy.md)

---

> Passages retirés de `.claude/rules/pr-mandatory.md` le 2026-12-01 (rx#5039, passe 3), conservés ici verbatim : récits, mesures et explications. La règle en vigueur est le fichier de règle.

Avant un APPROVE sous `jsboige` : lire `gh pr view N --json reviews` — si un reviewer qualifiant a
**déjà APPROVÉ sur la tête courante**, faire sa passe en **COMMENT** ; réserver l'APPROVE à la

Dans `--body "..."`, les backticks markdown sont de la substitution de commande bash : corps écorché, **exit code 0**, retry « propre » = **doublon**. Toujours `--body-file` ; `gh issue close` n'expose pas `--comment-file` → commenter **puis** fermer.

## Pas de PR necessaire pour

MEMORY.md (`~/.claude/projects/…`), dashboards (GDrive), fichiers gitignored. **Mais** `.claude/rules/` et `.roo/rules/` sont versionnés et sous branch protection → **PR obligatoire** (#3140).

