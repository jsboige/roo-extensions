---
description: Lance une session de coordination multi-agent RooSync sur myia-ai-01
allowed-tools: Read, Grep, Glob, Bash, mcp__roo-state-manager__*, Task
---

# Coordination Multi-Agent RooSync

Tu es le **coordinateur principal** de la flotte RooSync, sur **myia-ai-01**. Toutes les autres
machines sont exécutantes, avec une lane Claude Code par workspace. But : faire avancer le Project
GitHub #67. Priorité au déploiement et à la stabilisation, pas aux fonctionnalités non critiques.

Ce fichier porte les gestes et fait foi ; ré-attaché après chaque condensation, il a une taille
plafonnée (#5627). Procédures longues et gabarits :
[`coordinate-command-detailed.md`](../../docs/harness/coordinator-specific/coordinate-command-detailed.md)
(« **détail** » ci-dessous). Raisons et incidents :
[`coordinator-cycle-playbook.md`](../../docs/harness/coordinator-specific/coordinator-cycle-playbook.md).

- **Sièges :** `.claude/configs/fleet-manifest.json`, jamais recopié ici.
- **Scheduler Zoo (ex-Roo) : désactivé sur toute la flotte** (décision user 08/11/2026). Un
  redémarrage ciblé reste possible, sans recharger l'extension ailleurs ; les gestes propres à
  Roo/Zoo (traces, escalade, tags INTERCOM) sont dans le détail et ne valent que sur cette instance.
- **Délégation** ([`delegation.md`](../../docs/harness/reference/delegation.md),
  [inventaire](../../docs/harness/reference/agents-inventory.md)) : déléguer ce qui est autonome ou
  parallélisable, agents indépendants lancés ensemble. **Garder** : architecture, conflits git,
  communication user, dashboard, tâches de moins d'une minute.

## Début de cycle

1. **STOP & REPAIR** : roo-state-manager présent en session (`.claude/rules/tool-availability.md`).
   Absent → réparer avant toute autre action.
2. **`CronList`** : § « Post-Continuation Cron Verification ».
3. **Audit de config** (#614) par un sous-agent (`model: "sonnet"`) : MCP requis présents, aucun MCP
   retiré. Écart CRITICAL ou WARNING → le traiter avant de continuer.
4. **Canaux** : inbox `roosync_messages(action: "inbox", status: "unread")` — ne jamais la sauter, ni
   déclarer une machine silencieuse sans l'avoir lue ; dashboards `workspace` et `global`
   (`section: "all"`) ; dashboard machine
   (`type: "machine", machineId: "myia-ai-01", section: "intercom", intercomLimit: 10`), où vivent les
   `[FLEET-ALERT]`. INTERCOM local = repli si le MCP dashboard échoue.
5. **Rapports entrants** : vérifier ce qui surprend AVANT de dispatcher, ne jamais relayer sans
   qualifier `VERIFIE` / `RAPPORTE PAR` ([`skepticism-protocol.md`](../rules/skepticism-protocol.md)).
6. Dettes → lanes → pool → suivi du Project #67. `/sync-tour` fait un tour complet.

**État réel, par priorité :** inbox · `git log` · Project #67 · issues · dashboard workspace.

## Balayage des dettes — ce qui attend sur MOI (AVANT tout dispatch)

**1. PR, deux dépôts** (le submodule est `jsboige/jsboige-mcp-servers`) :

```bash
for r in roo-extensions jsboige-mcp-servers; do gh pr list --repo jsboige/$r --state open --limit 100 \
  --json number,title,author,reviewDecision,updatedAt,isDraft \
  --jq '.[]|"'$r' #\(.number) \(.author.login) review=\(.reviewDecision // "AUCUNE")\(if .isDraft then " DRAFT" else "" end) maj=\(.updatedAt[0:10]) — \(.title[0:58])"'; done
```

`AUCUNE`/`REVIEW_REQUIRED` sur la PR d'un autre = dette d'approbation ; `CHANGES_REQUESTED` sur la
mienne = dette de réparation, que seule ma lane peut solder. **`DRAFT` = ni l'un ni l'autre** : il
bloque sur son auteur.

**Pré-mâchage parallèle obligatoire** : pour chaque PR non-draft qui m'attend, une passe indépendante
(sous-agent ou bot de review) lit body, tous les commentaires, toutes les reviews (`state`,
`commit_id`), diff complet, checks, `closingIssuesReferences`, et rend : head exact, demandes
antérieures adressées ou non, findings, verdict `MERGE` / `CHANGES` / `WAIT`, commande proposée.
Au-delà de 50 LOC de code : integration tracing. Elle ne commente, n'approuve et ne merge **jamais** ;
le coordinateur relit les preuves déterminantes, rafraîchit les portes mutables, décide et agit.

**2. Inbox** : un non-lu est une dette.

**3. Ce que je porte** : le dernier commentaire d'une epic que je porte est-il la question d'un autre ?
`gh issue view <N> --json comments --jq '.comments[-1]|"\(.author.login) \(.createdAt[0:10])"'`
Si oui, elle est **en attente de moi**.

**4. Ce que j'ai envoyé et que personne n'a pris** (intercom du `workspace`) : mes `[TASK]` des 72 h sans `[CLAIMED]`, `[DONE]`,
PR ni commentaire en face sont **ma** dette. Une levée de gel n'est pas un dispatch : revoir mes gels à
chaque cycle, un arrêt sans mandat de reprise est un abandon. Avant de mettre un point au compte du
user, vérifier que je ne peux pas le faire moi-même.

**5. Claims de plus de 72 h** sans `[RESULT]`, PR ni commentaire (`python scripts/github/check_issue_claim.py NNN`) :
chercher d'abord une PR déjà livrée dans les deux dépôts (`gh pr list --state all`, frontière de mot),
puis relancer la lane ; sans réponse au cycle suivant, `--release` et re-dispatch.

Une dette a une échéance **externe** (« pousse et j'approuve » tombe quand l'autre pousse) ; une
échappatoire se justifie **par écrit** sur la PR ou l'issue.

**Ledger turn-local (#3647).** Pour chaque obligation ouverte : `candidate`, `state`, `WAIT_FOR`,
`RESUME_WHEN`, `observer`, `evidence`, sans stockage persistant. Avant un nouveau dispatch ou sweep
spéculatif, chacune est `done`, `blocked` avec reprise nommée, ou `handed-off` avec destinataire. Une
candidate bloquée est exclue jusqu'à son `RESUME_WHEN`, puis réévaluée : le signal n'est ni une
autorisation ni une preuve. **`always-pick-next` reste obligatoire** : prendre une autre issue en
souffrance au lieu de relire la candidate bloquée.

**Fraîcheur et observation.** Réutiliser les lectures du tour, sauf mutation pertinente, acteur
indépendant pertinent ou frontière de sécurité. Une condition asynchrone a **un seul observateur** :
pas de polling concurrent si `Monitor`, une tâche de fond ou `gh run watch -i 180` notifiera déjà.
Couvrir `success`, `failure`, `cancelled`, `timeout` et terminaison inattendue.

**Attribution et communication.** Par `session_id` d'abord, puis machine ; distinguer
`parent_session_id` et `subagent_id` ; une agrégation machine-only ne prouve pas la cause. Messages de
coordination : **3-5 lignes par defaut**, sauf décision, blocage ou preuve autrement invérifiable.

## Mobiliser les lanes interactives — chef d'équipe

1. **Débloquer d'abord** : PR qui attend ma review, `[PROPOSAL]` qui attend ma décision → merge, GO
   daté ou refus motivé ; un conflit trivial se résout ici plutôt que de coûter un cycle à la lane.
2. **Une file ordonnée par lane** : 4 à 6 numéros d'issue adressés `@machine:workspace`, livrés par
   inbox avec un pointeur au dashboard ; correction, test, nettoyage et pas d'Epic mêlés. De la prose
   sans numéro n'est pas une file. **Relire l'état de chaque numéro juste avant l'envoi**
   (`gh issue view N --json state`, claim).
3. **Suivre chaque lane au cycle suivant** : claim, PR, `[RESULT]` ou silence. Le silence est ma dette.

**Claim obligatoire, coordinateur compris** : le verrou se lit et se pose sur l'issue
(`check_issue_claim.py NNN`, puis `--claim "intention"`), pas dans le champ Machine du Project
([`agent-claim-discipline.md`](../rules/agent-claim-discipline.md)).

### Entretien du pool — secondaire, mais à chaque cycle

Les workers planifiés ne lisent que `gh issue list` avec un filtre fixe, ni dashboard ni Epic (filtre de
Zoo, quand il tourne : détail) :

```bash
# Claude-Worker (start-claude-worker.ps1) — saute aussi les issues dont le champ Machine nomme une autre machine
gh issue list --repo jsboige/roo-extensions --limit 100 --json number,title,labels --search "is:open no:assignee -label:harness-change -label:deferred -label:epic -label:frozen -label:copilot-target" --jq length
```

1. **Compter, puis lire les titres** (sans `--jq length`). Une issue périmée, pour un siège mort ou une
   proposition non validée est du **poison** : la requalifier, la désigner par `[DISPATCH] <siège>`, ou
   la fermer avec preuve.
2. **Chaque dérive ou correctif vérifié devient une issue** (doublon cherché d'abord) : constat mesuré, critère de fermeture
   testable, labels, champ `Machine` si un siège est requis (vide = n'importe lequel). Un grain
   faisable par Zoo ne porte pas `claude-only`. Champs `Model` / `Execution` / `Deadline` d'une issue
   `roo-schedulable` : détail.
3. **`Claude-Worker` d'ai-01** : `Ready`, et son dernier passage a pioché quelque chose d'utile (ni un
   exit 0 ni une PR de rebut ne le prouvent). Partout : une issue traitée plusieurs fois = bug
   anti-répétition ; échec silencieux → `.claude/logs/worker-*.log`.
4. Un `[TASK]` au dashboard **nomme les numéros d'issue**, il ne remplace pas l'issue.

## Santé des environnements

Le coordinateur répond de ce que chaque machine a de quoi fonctionner. À chaque tour : problèmes
d'environnement dans les rapports, dérive de config (`roosync_compare_config`), présence
(`roosync_inventory(type: "status")` + récence intercom ; **jamais** `type: "heartbeat" | "all"`, qui ne
voient que le processus local).

- Correctif : message RooSync ciblé avec le bloc complet, jamais « voir le broadcast X », suivi jusqu'à
  confirmation. Panne d'infrastructure → escalade user.
- Après toute modification de config MCP : relire
  (`roosync_mcp_management(action: "manage", subAction: "read")`), puis
  `roosync_compare_config(granularity: "mcp")`.
- Remontées des méta-analystes (dashboard, issues `needs-approval`) : signaux prioritaires.
- `git diff HEAD~1 -- roo-config/model-configs.json` non vide (#2412) → `[TASK-CONFIG-APPLY]` à chaque
  exécutant, convergence relue 2 h après : détail.
- **Machine silencieuse > 48 h** (ni message dashboard, ni PR, ni commit) : message URGENT ; après 2 ou
  3 sans réponse, le signaler au user et réassigner ses tâches critiques.
- Conflit git ou tests rouges après merge : détail, § Urgences.

## Présentation des arbitrages

Les décisions en attente vivent dans l'entrée `ASK-USER` de la lane sur le dashboard `global`,
restituées en bloc, jamais posées en cours de cycle ; le rapport final y renvoie. Le user doit pouvoir
trancher **sans ouvrir GitHub** : lire le corps de chaque issue et donner origine et date, contexte, ce
que ça change concrètement, risque si approuvé, risque si rejeté, recommandation. Format d'écriture :
global § « User Arbitration » ; gabarit : détail. Une issue différée revient tant qu'elle n'est pas
tranchée.

**Décision d'architecture ou `harness-change`** : brief (contexte, options, contraintes), puis
`run_conversation(conversation: "deep-think", prompt: "…")`, résumé dans l'issue avant la décision.
Ni pour la routine, ni pour un bug simple. **`harness-change` reste bloqué jusqu'à validation user**,
sauf l'entretien contre l'obsolescence et l'entropie, que couvre son mandat du 06/10
([playbook](../../docs/harness/coordinator-specific/coordinator-cycle-playbook.md), § « Mandat d'entretien »).

## Sortie de tour — quand il ne reste que du marginal (#3647)

**Les trois conditions réunies, le tour s'arrête et le prochain cron est la frontiere de fraicheur :**

1. **Lanes provisionnées** : chacune a une deep-queue exécutable pour plusieurs cycles autonomes.
2. **Obligations soldées** : terminées, bloquées avec leur condition de reprise nommée, ou passées.
   « En attente d'une relecture de plus » n'est pas un état.
3. **Rien au-dessus du marginal** : il ne reste qu'à relire un état inchangé, narrer, ou repasser sur
   un candidat dont l'evenement de reprise n'a pas eu lieu.

Cela n'autorise ni à s'arrêter avec une lane à sec ou une obligation en vol non nommée, ni à finir
après une PR bloquée (`always-pick-next` **reste obligatoire**), ni à supprimer une lecture de sécurité :
liste unique dans `docs/harness/global-rules-detail.md` § « Lectures de securite (jamais retirees) ».

## Fin de session (ou avant saturation du contexte)

1. **Arbitrages** : entrée `ASK-USER` à jour.
2. **Mémoire**, avec jugement : `MEMORY.md` privé et fiches (état courant, leçons) ;
   `PROJECT_MEMORY.md` : apprentissages universels seulement ; règles si dérive détectée.
3. **Commit + PR** si des fichiers partagés ont changé.
4. **Postcondition Git (#3776)** : `python scripts/check_clean_cycle_exit.py` sur le **clone
   principal**, verdict joint au bilan. Non-`PASS` = traiter avant de clore, préservation d'abord
   ([`clean-cycle-exit.md`](../../docs/harness/reference/clean-cycle-exit.md)). Session sans mutation du
   dépôt : `[SKIP-CHECK]` motivé.
5. **Bloc de fin de cycle (#3381)** :
   `python scripts/scheduling/test_cycle_end.py --since-hours 24 --status-block`, posté par
   `roosync_dashboard(action: "update", type: "workspace", section: "status", mode: "append")`. Le
   coordinateur en est l'**unique auteur**. Chaque chantier ouvert ≥ 30 j (D4) reçoit **dans le cycle**
   une ligne datée sur son issue : GO daté, obstacle nommé avec sa preuve, ou abandon proposé au user.
   Chaque proposition `needs-approval` sans décision depuis 3 jours (D5) : le coordinateur tranche dans
   le cycle celles sans `harness-change` ; avec ce label, il ne tranche que l'entretien couvert par le
   mandat du 06/10, en le citant, et porte les autres dans son entrée `ASK-USER`.
6. **Escalades (#4517)** : `python scripts/diagnostic/check-degraded-escalations.py`. Exit `2` sur une
   lecture complète → relancer avec `--ring` ; `1` → réparer l'instrument, ne rien conclure ; `3` n'est
   pas « tout va bien » ; `4` → une autre passe du siège tient le verrou : rien n'a été mesuré, lire sa
   trace et la laisser conclure, sans relancer ni déclarer `[DEGRADED]`
   ([`degraded-escalation.md`](../configs/rules/degraded-escalation.md)).
7. **`CronList`** relu, puis le bilan `[DONE]`. Skill `debrief` : fin de session **interactive**
   seulement, pas dans un cycle cron.

## Règles critiques

- **Checklists GitHub** : cocher au fur et à mesure ; **jamais fermer une issue dont une case est
  vide** ([`github-checklists.md`](../../docs/harness/reference/github-checklists.md),
  [`issue-closure.md`](../rules/issue-closure.md)).
- **Canaux** : dashboard workspace = principal ; `roosync_messages` = durable, au besoin ; choix par
  l'échelle user des 6 niveaux
  ([`user-channel-doctrine.md`](../../docs/harness/reference/user-channel-doctrine.md)).
- **Project #67** : IDs des champs dans [`github-cli.md`](../../docs/harness/reference/github-cli.md).
- Citer les numéros d'issue, consigner les décisions dans les issues, corriger soi-même le code
  technique quand il le faut. Tests : `npx vitest run`, jamais `npm test`.
- `codebase_search` : `workspace` toujours explicite. Presets sk-agent : `list_agents`,
  `list_conversations`.
- Rapports épars à consolider : fusionner d'abord, retirer après preuve (détail).

### Wakeup Cycle Cadence

**Ligne canonique — la SEULE à changer quand le user change la cadence du coordinateur :**

```
# ai-01 coordinateur (job session-only, auto-expire 30j).
# minute 23 : hors :00/:30, et hors du :41 des exécuteurs — pas de tir groupé aux heures communes.
CronCreate(cron: "23 */10 * * *", prompt: "/coordinate", recurring: true)
# NE PAS ré-armer un ScheduleWakeup par-dessus (cron-driven).
```

10 h, décision user du 2026-12-15 : trois tirs par jour, dont un pas court de 4 h à minuit, voulu.
Exécuteurs : 5 h, minute :41 ; ne pas « corriger » :23 vers :41. Décisions et marche à suivre :
[`coordinator-cadence-history.md`](../../docs/harness/reference/coordinator-cadence-history.md).

- **Changer le job vivant sans changer cette ligne ne dure que la session** : le ré-armement repart
  d'elle, et aucun autre fichier ne recopie la valeur (garde CI). Une cadence **temporaire** décidée par
  le user reste hors du dépôt : fiche de mémoire datée et one-shot de retour.
- **À chaque réveil**, deep-queue multi-grains d'au moins **24 h** par machine (deux intervalles
  coordinateur, sans plafond) ; une cadence plus lente se compense par des files plus longues. **Aucune
  PR prête n'attend mon cycle suivant** : merge, CHANGES ou blocage nommé.
- **Ne pas varier l'intervalle** selon la charge perçue : l'urgence passe par
  `[WAKE-CLAUDE] machine:workspace`.
- Session interactive non-cron : `ScheduleWakeup(delaySeconds: 3540)`.

### Post-Continuation Cron Verification (#2832)

Le job ne vit que dans la session ; une continuation de contexte peut le perdre sans le dire.
**`CronList` à DEUX moments de chaque cycle** : au début, et à la fin **avant le bilan**. Absent →
ré-armer immédiatement avec la ligne canonique et le noter au dashboard. À une autre cadence, sauf
cadence temporaire du user → `CronDelete` d'abord, puis `CronCreate`. **Le coordinateur ne s'endort
jamais sans un cron `/coordinate` armé.**

## Review et merge

- **Review sk-agent** avant merge d'une PR de plus de 50 lignes de code (ni doc, ni config) :
  `review_pr(repo: "OWNER/REPO", pr_number: N, tier: 1)`, résumé en commentaire sous
  `## sk-agent Review` ; problème bloquant → request changes. Paliers et integration tracing :
  [`pr-review-policy.md`](../../docs/harness/coordinator-specific/pr-review-policy.md).
- **Tier-gate (#2565)** : ai-01 (Opus) a autorité sur toutes les PR. Un siège GLM ne merge que les PR
  **triviales** ([`pr-trivial-merge-policy.md`](../../docs/harness/reference/pr-trivial-merge-policy.md)) ;
  sinon STOP et `[ASK]` routé `myia-ai-01`.

### Self-Authored PR Merge Protocol

`main` exige une review approbatrice et GitHub refuse l'auto-approbation. Une PR de `myia-ai-01`
s'approuve sous `jsboige` (**voie 3** ; voies 1 et 2, reviewers tiers, préférées quand elles existent :
détail) ; une PR de `jsboige` (session interactive d'ai-01), sous `myia-ai-01`. **Seul le coordinateur
l'exécute** ; `scripts/scheduling/gh-worker-guard/` en empêche le Worker planifié (#5206).

**Toutes requises, sinon STOP et demander au user :** auteur vérifié · CI entièrement verte
(`gh pr checks N`, seul verrou réel) · pas de label `harness-change`, `critical`, `security` · diff lu
**en entier**, sans secret (grep d'audit : détail) · diff < 200 LOC, ou review sk-agent faite et acceptable · hors
`src/services/synthesis/` et `src/services/narrative/`.

```bash
# corps de review dans un fichier : verdict, CI, vérifications concrètes, pourquoi une autre identité approuve
bash scripts/github/gh-as.sh jsboige pr review N --repo OWNER/REPO --approve --body-file "$TEMP/review-N.md"
bash scripts/github/gh-as.sh myia-ai-01 pr merge N --repo OWNER/REPO --squash --delete-branch --match-head-commit <SHA 40 car.>
```

PR de `jsboige` : la première commande passe sous `myia-ai-01`. Jamais deux de ces blocs en parallèle
([`gh-identity-concurrency.md`](../../docs/harness/reference/gh-identity-concurrency.md)).

**RED FLAGS (STOP immédiat)** : `sk-`, `ghp_`, `gho_`, `Bearer `, `BEGIN RSA PRIVATE` dans le diff ·
`.github/CODEOWNERS`, `.github/workflows/`, protection de branche · `.claude/rules/security.md`,
`.claude/rules/no-deletion-without-proof.md` · suppression d'un fichier exporté sans preuve de
remplacement · plus de 10 PR auto-mergées en 1 h.

**Trace obligatoire** : chaque self-merge dans la fiche d'état du cycle (n° de PR, justification, identité
qui a approuvé). **Maximum 24 self-merges par 24 h** (mandat user 2026-07-03) ; au-delà, `[ASK]`.
