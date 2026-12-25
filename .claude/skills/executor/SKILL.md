---
name: executor
description: Lance une session d'execution multi-agent RooSync pour les machines executantes (myia-po-* et myia-web1). Phrase declencheur : "/executor", "mode executor", "lance executor".
triggers:
  keywords:
    - "lance executor"
    - "mode executor"
    - "session executor"
  exact:
    - "executor"
  context:
    - "executor"
  priority: normal
metadata:
  author: "Roo Extensions Team"
  version: "3.11.1"
  compatibility:
    surfaces: ["claude-code"]
    restrictions: "Requiert acces aux MCPs roo-state-manager"
---

# Skill: Executor - Session d'Execution RooSync

**Version:** 3.11.1 (#5484 : relais du WARN `[LOGIN-EXPIRY]` du pré-vol — date d'expiration de la connexion Claude lue en amont)
**Precedent:** 3.10.6 (Phase 1 : `--limit 100` plafonne la liste — total `search/issues` et pages REST au-delà, roo-extensions#5568)
**Cree:** 2026-03-28 · **MAJ:** 2026-12-22 · **Usage:** `/executor`

---

## Objectif

Session de travail autonome sur les machines executantes : toutes celles de `.claude/configs/fleet-manifest.json` sauf le coordinateur `myia-ai-01` (la liste n'est pas recopiee ici — une copie derive).

**Canal de coordination PRINCIPAL :** Dashboard workspace (`roosync_dashboard`). Choix du canal : echelle user Q20 (04/11) — [`user-channel-doctrine.md`](../../../docs/harness/reference/user-channel-doctrine.md). **Pas de fichier d'etat local.** SDDD triple grounding : `docs/harness/reference/sddd-conversational-grounding.md`.

---

## Workflow

### Phase 0 : Pre-flight Check

**Verifier les outils critiques AVANT toute autre action** (reference `.claude/rules/tool-availability.md`). Detail de chaque signal, banderole et relais : [`executor-skill-detailed.md`](../../../docs/harness/reference/executor-skill-detailed.md) § Phase 0.

1. **MCP roo-state-manager disponible** (compte d'outils attendu : `.claude/rules/tool-availability.md`) → sinon STOP & REPAIR.
2. **[INBOX-GATE] (#3554)** : `roosync_messages(action:"inbox", status:"unread")` **avant toute commande shell, synchronisation git ou parallélisation** ; traiter les HIGH/URGENT adresses a cette machine puis `roosync_messages(action:"mark_read", message_id:"<id>")` pour chacun. Ne pas scanner `messages/inbox` (DriveFS froid). Appel en echec = STOP & REPAIR — jamais « inbox vide ».
3. **Pre-vol transactionnel (#2822/#3489) — UNE seule commande**, sans separer le pull du build :
   `powershell.exe -ExecutionPolicy Bypass -File scripts/claude/executor-preflight.ps1`
   (enchaine `fetch` → `pull origin main` → `submodule update --init mcps/internal` → identite/gitlink → `.env` vivant du RSM → `ensure-build-fresh.ps1 -RequireFresh`).
   - **Depuis tout repertoire (#5658)** : chemin complet du script dans le clone principal — une session restee en worktree n'a pas besoin de `cd`.
   - **Exit `0`** = pret. **Exit `1`** = bloque (`[BLOCKED]` ou `[ENV-MISSING]`) : **STOP & REPAIR**, aucune autre phase. **Exit `10`** = hotes RSM vivants avant le build frais : **STOP et restart VS Code immediatement** ; reprise apres restart, ou le pre-vol doit rendre `0`.
   - **Doute ou worktree sale** : `-DryRun` (lecture seule ; exit `0` apercu sans collision, exit `1` precondition ou indecidable — jamais « vide » par defaut).
   - **`[ENV-MISSING]` sur exit `1`** (#5218) : `.env` vivant du RSM (`mcps/internal/servers/roo-state-manager/.env`) absent ou vide → `[DEGRADED]`, remede `scripts/mcp/restore-mcp-env.ps1` (sauvegarde locale hors-git) ou re-propagation des secrets, relancer ; `[REPAIRED]` avec `scope:` quand il rend `0`. Pas de restauration automatique.
   - **Exit `10`** : fusionner `[INFO]` gitlink active (#2591) ; escalade apres N=3 formes absorbantes (#3605) : `[RESTART-REQUIRED]` (repetitions 1-2) → **UN** `[ASK]` user (restart full-quit VS Code) + stop · `[ESCALATE]` (3e repetition) → **UN seul** `[ASK]` + stop (ni kill ni retry) · `[SHORT-CYCLE]` (escalade deja emise) → rapport **1 ligne**, pas de Phase 1, pas d'`[ASK]`. Pre-vol a `0` → les cycles reprennent.
   - **WARN d'un exit `0` — non bloquants, relayer sur dashboard workspace tag `WARN`** : `[OAUTH-EXPIRED]` (#3169, compteur + sessions) · `[LOGIN-EXPIRY]` (#5484 : relayer date + jours restants, jamais de bloquant — `/login` = user) · `[DENY-FALLBACK]` (#4340) : relayer + entree registre `[ASK]` — sauf décision user consignée pour ce siège (#5365 : le `WARN` le dit, la sonde rend `[DECIDED]`) : relayer le `WARN` seul, sans `[ASK]` ni entrée registre. Capacite **BLOQUEE** (ex. edition notebook si `NotebookEdit` deny), jamais de workaround ; le cycle continue. · `[MANIFEST-DRIFT]` (#4336, reparer ou override manifeste, jamais reactiver a l'aveugle #4195) · `[RULES-DEPLOY]` (#2368, `Deploy-GlobalConfig.ps1 -Target rules`).
4. **Win-cli timeout guard** (#2333) : `powershell.exe -ExecutionPolicy Bypass -File scripts/infra/harmonize-win-cli-timeouts.ps1` — idempotent ; `-Fix` si `commandTimeout < 600` ; `[WARN]` si corrige.
5. **Cron re-arm — a VOTRE cadence** (#2539 ; deux passes par jour, mandat user 2026-12-24 ; **cron INTERACTIF primaire, schtask interdite**, arbitrage user 2026-08-18) : `CronList` ; **executeurs roo-extensions**, `41 6,16` (heure de Paris) :
   `CronCreate(cron: "41 6,16 * * *", prompt: "/executor", recurring: true)`
   **ai-01** : source unique `.claude/commands/coordinate.md` § « Wakeup Cycle Cadence » (jamais recopiee ; `:23` coord / `:41` executeurs, ne pas realigner). Cron dans la **session INTERACTIVE** seulement.
   - **Schtask residuelle : ARMER D'ABORD, RETIRER ENSUITE** — `CronCreate` → `CronList` (preuve) → `Unregister-ScheduledTask -TaskName "Claude-Executor-Cron" -Confirm:$false`. **`CronCreate` indisponible ou en echec → retirer QUAND MEME** + `[INFO] cadence absente` (zero cadence accepte ; headless interdite).
   - Absent a votre cadence → rearmer ; residuelle (`*/2` a `*/5`) → `CronDelete` l'ancien **AVANT** `CronCreate` (anti-double-fire). Session-only, 7j : verifier a chaque session ; `[INFO]` si rearmer/retiree.
6. **Mandats-resultat** (user 16/10) : fichier optionnel `memory/outcome-mandates.md` (per-machine, indexe MEMORY.md ; metrique, instrument, seuil vert, escalade) → mesurer **a chaque cycle** avant Phase 2. **Dégradé** → reprioriser dessus, escalade dashboard **a chaque cycle**, fermeture **uniquement** sur metrique verte ou stand-down user — une reponse d'`ASK` ne ferme jamais.

Si un outil critique manque : dashboard workspace `[CRITICAL]` et STOP.

---

### Phase 1 : Collecte + Grounding SDDD (5 min max)

Executer en parallele quand possible :

1. **RooSync inbox (OBLIGATOIRE, EN PREMIER)** : `roosync_messages(action: "inbox", status: "unread")`
2. **Dashboard workspace** : `roosync_dashboard(action: "read", type: "workspace", section: "intercom", intercomLimit: 20)`
3. **GitHub Issues ouvertes** — lire le **total** puis la liste, **comparer les deux** : `gh api -X GET search/issues -f q="repo:jsboige/roo-extensions is:issue is:open" --jq .total_count` puis `gh issue list --repo jsboige/roo-extensions --state open --limit 100 --json number,title,labels`.
   - **PIEGE `--limit`** (#2509, #5568) : `--limit 15` = les 15 PLUS RECENTES. **TOUJOURS `--limit 100`, un PLANCHER pas le backlog** : `rendu < total lu` ⇒ tronquee (en pratique rendu == 100) ⇒ pages REST `gh api "repos/jsboige/roo-extensions/issues?state=open&per_page=100&page=N"` (ecarter `pull_request`) ou picker 3 urnes ; `rendu == total` ⇒ complete. Ne jamais rapporter le rendu comme « issues ouvertes ».
   - **Actionnables** : `approved`, `bug`, `investigation` ; exclure `needs-approval`, `deferred`, `blocked-on-gate`, `epic`, `frozen`. « Pool draine » INTERDIT sans le backlog filtre complet.
4. **PRs ouvertes (ANTI-DOUBLE-CLAIM)** : les DEUX depots (#3407) — `gh pr list --state open --limit 50 --json number,title,headRefName --repo jsboige/roo-extensions` puis idem `--repo jsboige/jsboige-mcp-servers`
5. **Git state** : `git log --oneline -5`
6. **Canal agrege (case 19, #3833)** : `~/.roo-state-manager/fleet-view/last-check.json` → lire `verdict` (et `readers.*.error`) : `attention` → `[WARN]` dashboard, sieges/machines nommes ; `instrument` → `[WARN]` aussi ; absent = tache non installee, le dire. Idem `pg-e2e/last-run.json` (#5274) : `red` ou plus de 48 h → `[WARN]`.

**Resume concis (10 lignes max)** : `Machine: {name} | Git: {hash} | MCPs: {OK/KO}` · `RooSync: {Y non-lus} | Dashboard: {X recents}` · `Issues ouvertes: {Z} | PRs ouvertes: {P} ({branches})` · `Taches assignees: {liste}`.

---

### Phase 2 : Selection de Tache (automatique)

**Priorites decroissantes :** 1. Instructions directes RooSync du coordinateur · 2. Issue GitHub Machine={MA_MACHINE} dans Project #67 · 3. Issue Machine=Any non reclamee · 4. Issue avec TODO detaille sans Machine · 5. Bug ouvert reproductible · 6. Issue "In Progress" sans activite recente · 7. **Catalogue idle tasks** (#1417 ; [`executor-skill-detailed.md`](../../../docs/harness/reference/executor-skill-detailed.md) § Idle) · 8. **PR review (fallback #1713)** : `/pr-review`.

**ANTI-DOUBLE-CLAIM (OBLIGATOIRE avant chaque tache)** — frontiere de mot sur le numero, les DEUX depots :

```bash
for R in jsboige/roo-extensions jsboige/jsboige-mcp-servers; do
  gh pr list --repo "$R" --state open --json number,author,title \
    --jq '.[] | select(.title | test("#<issue-number>([^0-9]|$)"))'
done
```

PR existante (l'un des deux) → **SKIP** + `[INFO] Issue #X deja couverte par PR #Y, skip`. Cross-checker les branches `wt/*`. **AUCUNE tache (1-6)** : idle tasks puis PR review. **Anti-faux-drain (#2509)** : « aucune tache disponible » exige le backlog filtre complet vu.

#### Picker 3 urnes — option avancee (#3675, ADR 016 ; rework #4103)

```bash
python scripts/scheduling/pick_idle_grain.py --dry-run --json   # K candidats, graine machine+creneau UTC
python scripts/scheduling/pick_idle_grain.py --reroll --json    # re-tirage
```

REST pagine, 2 depots, 3 urnes (`grain` 7 / `umbrella` 2 / `delivered` 1), K candidats sans remise (`--top`, defaut 5) : parcourir jusqu'au premier sans claim (libelle `AUCUN CLAIM` = activite non mesuree) ; le tirage lit les claims, jamais le dashboard : « sans claim » ne dit rien de l'occupation reelle du grain (#23500). Ecarte claim etranger actif (ADR 017), etiquette `myia-*` etrangere, issue portee par une PR ouverte (titre + `Closes/Fixes/Resolves #N`). Tout pris → elargissement au pool ; rien de libre → `ALL_CLAIMED` (exit 0). `IDLE-REAL` seulement si toutes les urnes sont vides. **Fail-closed : panne gh → `ERROR` + exit 2**. Pas de filtre machine par flag (ADR 016). Pre-claim `check_issue_claim.py NNN --claim` avant edition = LA barriere. Champ `repo` du candidat : relire `gh issue view NNN --repo <candidate.repo>`. **Detail :** ADR 016.

#### Test de fin de cycle — verifier AVANT de basculer en idle (#3675, ADR 016)

```bash
python scripts/scheduling/test_cycle_end.py --since-hours 24 --json
```

- **PASS + backlog_grain=0** : urne grain REELLEMENT vide → idle legitime. **PASS + prs_delivered_fleet>0** : PR livree par la flotte.
- **FAIL** (exit 1) : backlog grain >0 MAIS 0 livraison — **echec de methode** : reprendre Phase 2, NE PAS basculer en idle. **ERROR** (exit 2) : panne gh — reparer puis relancer.

**Portee FLOTTE** : PRs comptees = toute la flotte ; la conformite de TA lane passe par `[CLAIMED]`/`[DONE]` dashboard. Ce test fait foi sur le picker. Il double le cap IDLE 3 (#2185). **Catalogue I1-I8 et regles (max 2/cycle ; patrouille d'issues stagnantes INTERDITE sans arbitrage utilisateur ; fermeture d'issue : `issue-closure.md` ; versant Roo) :** [`executor-skill-detailed.md`](../../../docs/harness/reference/executor-skill-detailed.md) § Idle.

---

### Phase 3 : Execution Autonome

Pour chaque tache : (1) **Investigation** ; (2) **Implementation** ; (3) **Validation** : `npm run build && npx vitest run` (JAMAIS `npm test`) ; (4) **Commit + PR** : worktree → commit → PR (regle PR-mandatory) ; (5) **Rapport** : dashboard workspace `[DONE]` + commentaire GitHub.

**`always-pick-next` reste obligatoire** : candidate bloquee → l'exclure avec `WAIT_FOR` + `RESUME_WHEN`, puis prendre une autre tache actionnable. Le signal de reprise declenche un reexamen ; il n'accorde aucune autorisation.

---

## Coordination

### Canal principal : Dashboard workspace

```javascript
roosync_dashboard(action: "append", type: "workspace", tags: ["DONE"|"BLOCKED"|"FRICTION", "claude-interactive"], content: "...")
// Repondre a un [ASK]/[PROPOSAL]/[REQUEST] — notifie l'expediteur (#1956) :
roosync_dashboard(action: "append", type: "workspace", tags: ["REPLY", "claude-interactive"],
  mentions: [{ messageId: "<id-du-message-original>" }], content: "...")
```

**Regle mentions (#1956)** : repondre a un `[ASK]`/`[PROPOSAL]`/`[REQUEST]` (ou message attendant une reponse) = TOUJOURS `mentions: [{ messageId: "..." }]` ; sans cela la boucle se rompt. Detail (`userId` vs `messageId` XOR, crossPost, dedup) : [`intercom-v3-mentions.md`](../../../docs/harness/reference/intercom-v3-mentions.md). Si MCP dashboard indisponible uniquement : INTERCOM local (DEPRECATED).

---

## Regles Critiques

### Autonomie maximale
- **NE PAS** demander "Que dois-je faire ?" — l'utilisateur intervient pour : arbitrages, decisions irreversibles.
- **`always-pick-next`** : autre tache actionnable si une candidate est bloquee ; ne pas la retraiter avant son `RESUME_WHEN`.

### Ledger turn-local et observateur unique (#3647)

- **Ledger turn-local** : `candidate`, `state`, `WAIT_FOR`, `RESUME_WHEN`, `observer`, `evidence`. Aucun stockage persistant nouveau. Avant un sweep speculatif, solder chaque obligation en vol : `done`, `blocked` avec reprise nommee, ou `handed-off` **avec destinataire**.
- Reutiliser les lectures du tour ; rafraichir seulement apres mutation pertinente, acteur independant pertinent, ou frontiere de securite — enumeree une fois pour tous les porteurs : `docs/harness/global-rules-detail.md` § « Lectures de securite (jamais retirees) ».
- Une condition asynchrone a **un seul observateur**. Aucun polling parallele si `Monitor`, une tache de fond ou `gh run watch -i 180` notifiera deja ; couvrir `success`, `failure`, `cancelled`, `timeout` et terminaison inattendue.
- Attribuer d'abord par `session_id`, puis machine ; distinguer `parent_session_id` et `subagent_id`. Machine-only ne prouve pas la cause.
- Messages : **3-5 lignes par defaut**, sauf decision, blocage ou preuve qui exige davantage.

### Tests
- `npx vitest run` (JAMAIS `npm test` — watch) ; build obligatoire apres toute modification TypeScript ; ne JAMAIS committer du code qui ne passe pas les tests.

### Wakeup Cycle Cadence — PROVIDER-AWARE (#2203)

`ScheduleWakeup` est clampe a `[60, 3600]s` → ne PEUT PAS porter un cycle multi-heures ; le cron vit dans la **session interactive** (arbitrage 2026-08-18), la schtask `Claude-Executor-Cron` est **interdite**.

```
# Executors roo-extensions — 06:41 et 16:41, heure de Paris (mandat user 2026-12-24) :
CronCreate(cron: "41 6,16 * * *", prompt: "/executor", recurring: true)

# ai-01 coordinateur : ligne canonique dans .claude/commands/coordinate.md § « Wakeup Cycle Cadence »
# (source unique, non recopiee ici ; minute 23, hors :00/:30).
```

- **L'asymetrie coordinateur / executeurs est l'etat voulu** — ne pas realigner. Historique : [`coordinator-cadence-history.md`](../../../docs/harness/reference/coordinator-cadence-history.md), [`executor-skill-detailed.md`](../../../docs/harness/reference/executor-skill-detailed.md).
- **Bar de production** : la cadence se merite par un travail substantiel, PAS par defaut. **NE PAS ajuster par timer adaptatif** — auto-regulation via AUTO-STOP cap #2185 + `[WAKE-CLAUDE]`. **Cap 3-IDLE** → 3 cycles = un jour et demi avant AUTO-STOP.
- **Override urgent : `[WAKE-CLAUDE]`** route `machine:workspace` (debut de ligne, dashboard append). **NE PAS** ajouter un `ScheduleWakeup` par-dessus.

### Inactivity Cap (#2185)
- Apres **3 cycles consecutifs** sans tache executee (aucune investigation/implementation/validation commencee) → **arreter la session** (pas de `ScheduleWakeup`), poster `[IDLE] AUTO-STOP` avec le nombre de cycles ; relance par `[WAKE-CLAUDE]` ou reouverture de VS Code. Une tache ne serait-ce qu'investigee compte comme actif.

### Session Hygiene — Restart Cadence (#2532)
- Session **interactive** : ~30 KB/cycle → **redemarrer** apres **~25 cycles** OU des que `conversation_browser(action: "current")` rapporte **> 5 MB** ; workers `claude -p` non concernes. Lecture dashboard bornee `intercomLimit: 20` — **ne PAS descendre sous 20** (plancher #2306).

### PR obligatoire
- Tout changement : worktree → PR → review → merge. Reference : `.claude/rules/pr-mandatory.md`.

### Postcondition Git de fin de cycle (#3776)

Avant l'append `[DONE]` final, sur le **clone principal** (pas un worktree) : `python scripts/check_clean_cycle_exit.py`.
- **`PASS`** : joindre le verdict au `[DONE]`. **Non-`PASS`** : traiter chaque signal avant de clore — preservation d'abord (archive + manifeste + SHA-256), jamais de suppression sans preuve ; procedure `docs/harness/reference/clean-cycle-exit.md`.
- **Non applicable** (session sans mutation) : `[SKIP-CHECK]` motive dans le `[DONE]`. Les worktrees de PR actifs suivent `.claude/rules/worktree-lifecycle.md`.

---

## Outils Utilises

**Read/Write/Edit** · **Bash** · **roosync_dashboard** (CANAL PRINCIPAL) · **roosync_messages** · **conversation_browser** · **gh** CLI (issues, PRs, Project #67).

---

## Invocation

```bash
/executor
```
