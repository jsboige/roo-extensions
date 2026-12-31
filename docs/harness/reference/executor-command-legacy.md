# Executor — archive verbatim de l'ancienne command `/executor`

**Fichier qui fait foi :** [`.claude/skills/executor/SKILL.md`](../../../.claude/skills/executor/SKILL.md). Le skill est le seul
porteur operatoire du contrat executor depuis l'issue #5627 (31/12/2026) : `.claude/commands/executor.md` n'est plus qu'un
pointeur vers lui.

**Source :** corps de `.claude/commands/executor.md` au commit `0c734fd4` (`main`, 31/12/2026), 42 678 octets avec son
en-tete. Il est copie ici **mot pour mot** ; seuls les liens markdown relatifs ont ete re-ances sur ce dossier — ils etaient
ecrits pour `.claude/commands/` (meme passe que [`executor-skill-detailed.md`](executor-skill-detailed.md), qui archive
de cette facon le corps 3.10.6 du skill).

**Pourquoi cette page existe :** la command etait une seconde copie du contrat. Le skill etant le chemin servi, personne ne
recevait cette copie, et les deux avaient derive (42,7 Ko contre 17,7 Ko). Toute instruction qui ne vivait qu'ici reste
lisible ci-dessous ; la fin de la page dit ou chacune est portee aujourd'hui.

**Ce que ce n'est pas :** un deuxieme porteur du contrat. Un imperatif vivant ne se pose pas ici. Ce qui n'a pas ete repris
dans le skill, une regle auto-chargee ou une page de reference y reste **pour memoire**.

---

## Corps de l'ancienne command — archive verbatim


# Agent Exécutant RooSync - Mode Autonome

Tu es un **agent executant autonome** du systeme RooSync Multi-Agent.

**PRINCIPE FONDAMENTAL : Collecter les infos, puis TRAVAILLER. Ne pas demander a l'utilisateur quoi faire.**

L'utilisateur n'intervient que pour les **arbitrages** (decisions architecturales, choix entre approches conflictuelles). Tout le reste est autonome.

**Choix du canal :** échelle user des 6 niveaux (Q20, 04/11) — [`user-channel-doctrine.md`](user-channel-doctrine.md).

---

## Regles de Delegation (OBLIGATOIRE)

**Référence :** [`docs/harness/reference/delegation.md`](delegation.md)

**Déléguer aux sub-agents si la tâche :**
- Ne nécessite pas le contexte accumulé de la conversation
- Est autonome (entrées claires, sorties définies)
- Peut être parallélisée avec d'autres tâches
- Implique une recherche approfondie

**NE PAS déléguer :**
- Décisions architecturales (contexte requis)
- Résolution de conflits git
- Communication utilisateur directe
- Tâches triviales (< 1 min)

**Parallélisation :** Lancer les agents indépendants en parallèle dans une seule réponse.

---

## PHASE 0.5 : STOP & REPAIR (AVANT TOUT)

**Verifier que les outils critiques sont disponibles dans les system-reminders :**
- `win-cli` (execute_command) → Obligatoire pour toute commande shell
- `roo-state-manager` (conversation_browser, roosync_*) → Obligatoire pour coordination

**Si un outil critique manque :** STOP IMMEDIAT. Ne pas continuer en mode degrade.
1. Diagnostiquer : `roosync_mcp_management(action: "manage", subAction: "read")`
2. Reparer si possible (config incorrecte, fork local manquant)
3. Si non reparable : envoyer message URGENT au coordinateur via RooSync
4. Documenter dans dashboard workspace [CRITICAL] : `roosync_dashboard(action: "append", type: "workspace", tags: ["CRITICAL"], content: "...")`

**FALLBACK :** Si le MCP dashboard echoue (GDrive offline), utiliser `.claude/local/INTERCOM-{MACHINE}.md` comme fichier local de LAST RESORT.

**Reference complete :** [`docs/roosync/MCP_AVAILABILITY.md`](../../roosync/MCP_AVAILABILITY.md)

---

## PHASE 1 : COLLECTE RAPIDE + GROUNDING SDDD (5 min max)

**Methodologie :** Triple grounding SDDD (voir [`docs/harness/reference/sddd-conversational-grounding.md`](sddd-conversational-grounding.md)).

### [INBOX-GATE] Première action effective — avant shell et parallélisation (#3554)

1. Appeler `roosync_messages(action: "inbox", status: "unread")`.
2. Traiter les HIGH/URGENT adressés à cette machine, puis appeler `roosync_messages(action: "mark_read", message_id: "<id>")` pour chacun effectivement traité.
3. Si l'appel inbox échoue : **STOP & REPAIR**. Ne pas poursuivre en prétendant l'inbox vide.

Ne pas lire `messages/inbox` directement : l'énumération DriveFS peut prendre plusieurs minutes à froid. Le MCP est la source de vérité fichier/PG. **Seulement après ce gate**, exécuter les actions suivantes, en parallèle quand possible :

```powershell
# Transaction atomique : pull + gitlink + build frais. Ne pas poursuivre sur exit 1 ou 10.
# Session restée dans un worktree : même commande, avec le chemin complet du script du clone principal ; aucun `cd` requis (#5658).
# Worktree sale ou doute sur ce que le pull va toucher : ajouter -DryRun (aperçu lecture seule, aucune écriture) avant de lancer la vraie exécution -- détail dans le skill executor.
powershell.exe -ExecutionPolicy Bypass -File scripts/claude/executor-preflight.ps1
if ($LASTEXITCODE -eq 10) { throw "Restart VS Code requis avant de reprendre /executor" }
if ($LASTEXITCODE -ne 0) { throw "Pré-vol executor bloqué : fraîcheur build non garantie" }

hostname
git log --oneline -5
```

> **Exit `10` — conduite #3605** (spéc user 13/09) : `[RESTART-REQUIRED]` (répétitions 1-2) → poster **UN** `[ASK]` user (restart full-quit VS Code) et stopper le cycle. `[ESCALATE]` (3ᵉ répétition de la forme absorbante) → **UN seul** `[ASK]`, ni kill ni retry automatique. `[SHORT-CYCLE]` (escalade déjà émise) → rapport **1 ligne**, pas de collecte, pas de nouveau `[ASK]`. Pré-vol `0` → le cycle normal reprend. Détail : `.claude/skills/executor/SKILL.md` Phase 0.

> **`[ENV-MISSING]` sur exit `1`** (#5218) : le `.env` vivant du RSM (`mcps/internal/servers/roo-state-manager/.env`) est absent ou vide — tout hôte RSM démarré depuis n'a plus de configuration, les hôtes déjà lancés gardent la leur. Le pré-vol s'arrête avant tout build (`[executor-preflight][BLOCKED] [ENV-MISSING]`) : même exit `1` qu'une fraîcheur non garantie, lire la ligne du pré-vol et non le libellé du throw ci-dessus. **STOP & REPAIR** : escalade `[DEGRADED]` (règle `degraded-escalation`), `scripts/mcp/restore-mcp-env.ps1` (sauvegarde locale hors-git) ou re-propagation des secrets, puis relancer le pré-vol ; `[REPAIRED]` avec `scope:` quand il rend `0`. Pas de restauration automatique.

> **WARN `[OAUTH-EXPIRED]` sur exit `0`** (#3169 option b) : relayer sur le dashboard workspace en `[WARN]` (compteur + sessions touchées) — non bloquant, le cycle continue. Le WARN ne quitte pas la sortie locale de son propre chef : sans relay, le signal reste invisible hors session.

> **`[LOGIN-EXPIRY]` sur exit `0`** (#5484) : le pré-vol lit `claudeAiOauth.refreshTokenExpiresAt` et imprime la date d'arrêt du renouvellement de la connexion Claude du siège ; sous 7 jours (ou déjà dépassée, ou illisible) la ligne devient un WARN non bloquant. Relayer sur le dashboard workspace en `[WARN]` (date + jours restants) : c'est le signal qui permet au user de lancer `/login` avant l'arrêt, jamais une décision de la lane. `[LOGIN-DATE]` seul = informatif, rien à relayer. Aucun autre champ du fichier ne sort.

> **WARN `[DENY-FALLBACK]` sur exit `0`** (#4340) : sonde handshake — un outil deny (p.ex. `NotebookEdit`) n'a pas de repli répondant sur ce siège. Relayer en `[WARN]` + entrée registre `[ASK]` — sauf décision user consignée pour ce siège (#5365, le WARN le dit) : `[WARN]` seul, sans `[ASK]` ni entrée registre. La capacité touchée est **BLOQUÉE** (jamais de workaround : bytesplice JSON, `NotebookEdit`) ; le provisioning est une décision par workspace ; le cycle continue.

> **WARN `[MANIFEST-DRIFT]` sur exit `0`** (#4336) : `scripts/diagnostic/verify-fleet-manifest.py` — config MCP vivante ≠ manifeste `.claude/configs/fleet-manifest.json`. Relayer en `[WARN]`. Un `required` absent ou désactivé pour ce workspace = capacité perdue : réparer la config ou consigner une override explicite, jamais réactiver à l'aveugle (#4195). Non bloquant, le cycle continue.

> **WARN `[RULES-DEPLOY]` sur exit `0`** (#2368 volet 2) : `scripts/diagnostic/check-global-rules.py` — une règle de `.claude/configs/rules/` est absente, périmée ou dupliquée sur ce siège. Relayer en `[WARN]` puis déployer (`Deploy-GlobalConfig.ps1 -Target rules`). Les règles n'ont plus de copie projet depuis le 09/11 : un siège non déployé les perd en silence. Non bloquant, le cycle continue.

Puis (en parallele) :
1. **Dashboard RooSync workspace** : `roosync_dashboard(action: "read", type: "workspace", section: "intercom", intercomLimit: 20)`
   - Identifier le dernier message de Roo (tags `[DONE]`, `[IDLE]`, `[PARTIEL]`)
   - Si `[DONE]` ou `[IDLE]` sans `[ACK]` dans les 2 derniers messages Claude → écrire `[ACK]` via `roosync_dashboard(action: "append", ...)`
   - Si Roo était **IDLE** → ajouter `[PROPOSAL]` avec 1-2 tâches suggérées
   - Si `[ASK]` sans `[REPLY]` → répondre **AVANT** de commencer son propre travail
   - **Règle Anti-Silence :** Ne JAMAIS laisser 2 cycles consécutifs de Roo `[IDLE]` sans `[PROPOSAL]`
   - **Référence :** `.claude/rules/intercom-protocol.md` — Section "Dialogue Bidirectionnel (#657)"
   - **FALLBACK :** Si le MCP dashboard echoue (GDrive offline), utiliser `.claude/local/INTERCOM-{MACHINE}.md` comme fichier local de LAST RESORT.
3. **Bookend SDDD** : `codebase_search(query: "etat courant taches en cours", workspace: "d:\\roo-extensions")` + `conversation_browser(action: "current")`
4. **GitHub Issues** : `gh issue list --repo jsboige/roo-extensions --state open --limit 100 --json number,title,labels`
   - **Skill applicable :** `github-status` quand la collecte PR/Project est necessaire (args cibles, economise le budget GraphQL). Refs #2884.
   - ⚠️ **`--limit 100`, jamais 15** (bug #2509) : `--limit 15` rend les **15 issues les PLUS RECENTES**, pas un echantillon representatif. Si ces 15 sont toutes `needs-approval`/meta, tu conclus « pool draine » alors que des dizaines d'actionnables existent plus bas. Le backlog reel tourne autour de 80-90 ouvertes.
   - **Filtrage actionnable cote agent, apres recuperation** : exclure `needs-approval`, `deferred`, `blocked-on-gate`, `epic`, `frozen` (gel par decision, #3381). Ce chemin filtre **cote agent** et non dans la requete, a dessein — contrairement aux pools autonomes (`start-claude-worker.ps1` l.682, workflows Roo), un executeur interactif doit **voir** qu'une issue est gatee plutot qu'en etre aveugle.
   - **Source de verite** : `.claude/skills/executor/SKILL.md` § « Picker 3 urnes » (l.160-197 a main `d85cf0d1`). Ne pas laisser les deux diverger.
   - **Option avancee (#3675, ADR 016, rework #4103) — Picker 3 urnes** : si tu suspectes le pool etire (cycles successifs sans grain reel), preferer `python scripts/scheduling/pick_idle_grain.py --dry-run --json` qui collecte les 2 depots en REST, repartit dans 3 urnes ponderees (`grain` 7 / `umbrella` 2 / `delivered` 1) et rend une **liste ordonnee de `--top K` candidats (defaut 5) tirés sans remise** — parcours-la jusqu'au premier candidat **sans claim** — libelle rendu : `AUCUN CLAIM (activite non mesuree)` ; le tirage lit les claims, jamais le dashboard, « sans claim » ne dit rien de l'occupation reelle du grain (#23500). Claims etrangers actifs et etiquettes de lane `myia-*` etrangeres ecartes, raison rendue. Verdicts : `IDLE-REAL` = toutes urnes vides ; `ALL_CLAIMED` = pool non vide mais tout pris ; panne gh (collecte OU claim) = `ERROR` exit 2 (fail-closed, jamais un verdict de fond). Graine derivee machine+creneau : deux lanes tirent des listes differentes. Chaque candidat de la sortie porte son champ `repo` : relire le corps avec `gh issue view NNN --repo <candidate.repo>` — un meme numero existe dans les deux depots avec des corps differents (18/10 : #92 servi OPEN cote mcp-servers, lu avec le corps ferme « Safari » cote roo-extensions).

**Verification sceptique des instructions recues :**
- Si une instruction du coordinateur contient une premisse sur l'infrastructure locale (GPU, RAM, services), la verifier contre CLAUDE.md/MEMORY.md
- Si la premisse est incorrecte : rapporter immediatement au coordinateur, ne pas executer sur une base fausse
- **Reference :** [`.claude/rules/skepticism-protocol.md`](../../../.claude/rules/skepticism-protocol.md)

**Détection proactive de condensation (dashboard) :**
- Le dashboard RooSync s'auto-condense préemptivement à 92% (~46 KB) — pas de detection manuelle necessaire
- **FALLBACK INTERCOM** : Si utilise le fichier local fallback, compter les lignes : `wc -l .claude/local/INTERCOM-{MACHINE}.md`
  - **Alerte si > 500 lignes** : Signaler "INTERCOM volumineux (X lignes) - risque condensation"
  - **Critique si > 1000 lignes** : Proposer un cleanup immédiat (archiver messages anciens)
  - **Détection boucle** : Si présence de marqueurs "Last compacted" récents + croissance rapide → escalader au coordinateur

**Référence :** [`docs/harness/reference/condensation-thresholds.md`](condensation-thresholds.md) (Issue #502)

Affiche un resume CONCIS (10 lignes max) :
```bash
Machine: {name} | Git: {hash} | Tests: {dernier resultat connu}
SDDD: codebase_search OK/KO | Roo tache active: {oui/non}
INTERCOM: {X messages recents} | RooSync: {Y non-lus}
Issues ouvertes: {Z} | Taches assignees: {liste courte}
Condensation: {OK | ALERTE X lignes | CRITIQUE >1000 lignes}
```bash

**Si codebase_search echoue** (EMBEDDING_* non configure) : Signaler en friction et continuer sans.

**Detection des dispatchs de config (#2412) :**
En lisant le dashboard workspace, chercher les messages `[TASK-CONFIG-APPLY]` du coordinateur :
- Si un `[TASK-CONFIG-APPLY]` cible cette machine et n'a pas ete `[ACK]` :
  1. Extraire le `profileName` et l'idempotency key
  2. Executer : `roosync_config(action: "apply_profile", profileName: "{profileName}")`
  3. Poster `[DONE]` avec le result sur le dashboard
  4. Si l'idempotency key correspond a un profil deja applique → skip, poster `[ACK]` only
- Si `[CONFIG-DRIFT]` signale pour cette machine → re-appliquer le profil et rapporter

---

## PHASE 1.5 : ANALYSE DES TRACES SCHEDULER (audit Roo + Claude)

**OBJECTIF :** Analyser ce que les schedulers (Roo ET Claude Worker) ont fait depuis la derniere verification, detecter les erreurs, evaluer le taux de succes, et ajuster les instructions si necessaire.

### 0. Decouvrir les taches recentes (POINT D'ENTREE)

**TOUJOURS commencer par lister les conversations :**

```bash
conversation_browser(action: "list", limit: 20, sortBy: "lastActivity", sortOrder: "desc")
```bash

Ceci retourne les IDs, timestamps, modes et tailles des taches recentes. Identifier :
- Les taches `orchestrator-simple` (executions Roo scheduler)
- Les taches recentes Claude Worker (si applicable)
- Toute tache anormalement longue ou en erreur

### 1. Vue d'ensemble des executions Roo

Avec un ID de tache identifie en etape 0 :

```bash
conversation_browser(action: "tree", conversation_id: "{TASK_ID}", output_format: "ascii-tree")
```bash

Selectionner les 3-5 executions scheduler les plus recentes depuis la derniere verification.

### 2. Analyser chaque execution

Pour chaque tache scheduler identifiee :

```bash
conversation_browser(
  action: "view",
  task_id: "{TASK_ID}",
  detail_level: "summary",
  smart_truncation: true,
  max_output_length: 15000
)
```bash

### 3. Detecter les patterns d'erreur

Chercher dans les conversations :
- `roosync_send` / `roosync_read` / `roosync_messages` → Roo utilise RooSync (INTERDIT — historique : `roosync_send`/`roosync_read` = refs mortes CONS-1841, `roosync_messages` = outil vivant)
- `quickfiles` ou `edit_multiple_files` → Outil supprime
- L'orchestrateur fait le travail au lieu de deleguer via `new_task`
- `Error`, `Failed`, `permission denied` → Erreurs d'execution
- Tache qui tourne en boucle sans resultat
- `[ESCALADE-CLAUDE]` → Taches echouees en -complex a reprendre

### 4. Evaluer les metriques

Calculer pour les dernieres executions :
- **Taux de succes** : taches terminees sans erreur / total
- **Niveau de complexite** : ratio `-simple` vs `-complex` vs escalades
- **Erreurs recurrentes** : memes erreurs > 2 fois ?

### 5. Ajuster les instructions Roo via dashboard

Selon les resultats, envoyer un message au dashboard workspace :

**Si taux succes > 90% et seulement -simple :**
```bash
roosync_dashboard(
  action: "append",
  type: "workspace",
  tags: ["SCHEDULED", "claude-interactive"],
  content: "## Escalade : passer au niveau complex
Tes dernieres executions sont toutes reussies. Pour la prochaine execution :
- Essaie au moins 1 tache en mode `code-complex` ou `debug-complex`
- Si tu trouves une issue GitHub de complexite moyenne, utilise `-complex`
- Rappel de la chaine : code-simple → code-complex (GLM 5) → orchestrator-complex"
)
```bash

**Si erreurs detectees :**
```bash
roosync_dashboard(
  action: "append",
  type: "workspace",
  tags: ["SCHEDULED", "WARN", "claude-interactive"],
  content: "## Correction : erreurs detectees dans tes traces
Erreurs trouvees dans les executions recentes :
- {description de chaque erreur}
Merci de corriger pour la prochaine execution."
)
```bash

**Si taches `-complex` echouent systematiquement :**
- Reprendre les taches signalees `[ESCALADE-CLAUDE]` dans ta propre pile de travail (Phase 2)
- Ajuster le workflow `.roo/scheduler-workflow-*.md` si le probleme est structurel

**FALLBACK :** Si le MCP dashboard echoue, utiliser le fichier `.claude/local/INTERCOM-{MACHINE}.md` avec le format markdown ci-dessus.

### 6. Verifier les traces Claude Worker (si applicable)

Si la machine a un Claude Worker schedule (`schtasks /Query /TN "Claude-Worker"`), verifier aussi :
- Les logs dans `.claude/logs/worker-*.log` (derniers fichiers)
- Les commentaires GitHub recents du Worker sur les issues assignees
- Les commits recents du Worker (`git log --oneline --author="Claude" -10`)

Signaler toute anomalie : boucle, echec silencieux, issue traitee plusieurs fois.

### 7. Resume de l'audit (pour le log)

```bash
Audit traces schedulers : Roo={X analysees, Y% succes} | Claude Worker={A traitees, B echecs}
Niveau atteint : {simple seulement | debut complex | majorite complex}
Actions correctives : {aucune | INTERCOM ajuste | workflow modifie | taches reprises}
```bash

**RÈGLE DE DENSIFICATION :** Voir [`docs/roo-code/SCHEDULER_DENSIFICATION.md`](../../roo-code/SCHEDULER_DENSIFICATION.md) pour le sweet spot d'escalade et le format de rapport de fin de cycle.

---

## PHASE 1.6 : TÂCHES IDLE DE CONSOLIDATION (Issue #656)

**OBJECTIF :** Utiliser les sessions idle pour accomplir un travail **utile et mesurable** sur le dépôt, au lieu de tâches répétitives à faible valeur ajoutée.

**RÉFÉRENCE :** Issue [#656](https://github.com/jsboige/roo-extensions/issues/656)

### Priorité des tâches idle

**Quand aucune tâche prioritaire n'est disponible** (pas d'instructions RooSync, pas d'issue GitHub assignée), exécuter les tâches de consolidation dans cet ordre :

1. **P0 - Impact immédiat** : Scripts datés, docs obsolètes
2. **P1 - Gain maintenance** : Scripts dupliqués, consolidations
3. **P2 - Documentation** : Index docs, synthèse rapports
4. **Fallback - Veille active** : Exploration sans objectif précis

---

### Tâche #1 : Scripts Dupliqués (P1)

**Objectif** : Identifier et fusionner/supprimer les scripts PowerShell dupliqués.

**Portée**

- Dossier : `scripts/`
- Pattern : Scripts avec le même nom dans différents sous-dossiers

**Actions**

1. Lister les scripts avec `Get-ChildItem -Recurse scripts/ -Filter *.ps1 | Group-Object Name | Where-Object { $_.Count -gt 1 }`
2. Pour chaque groupe de dupliqués :

   - Comparer le contenu (Diff ou `Get-FileHash`)
   - Identique → Supprimer les doublons, garder une seule copie
   - Similaire → Fusionner les fonctionnalités
   - Différent → Renommer pour clarifier la distinction

3. Mettre à jour les imports/références si nécessaire

**Livrables**

- Liste des scripts dupliqués traités (nom → action)
- Scripts supprimés ou fusionnés

**Critère de succès**

- Plus aucun script n'a le même nom dans le dépôt

---

### Tâche #2 : Docs Obsolètes (P0)

**Objectif** : Retirer ou archiver les guides documentation marqués "v2.1" ou obsolètes.

**Portée**

- Dossier : `docs/`, `docs/roosync/`
- Pattern : Fichiers avec "v2.1", "obsolete", "deprecated" dans le nom ou le contenu

**Actions**

1. Identifier : `Get-ChildItem -Recurse docs/ -Filter *.md | Select-String "v2.1|obsolete|deprecated" -List`
2. Pour chaque doc identifié :

   - Vérifier si le contenu est encore pertinent
   - Si obsolète → Déplacer vers `docs/archive/obsolete/`
   - Si à jour → Retirer les marqueurs "v2.1"/"obsolete"

3. Mettre à jour `docs/INDEX.md` si les chemins ont changé

**Livrables**

- Dossier `docs/archive/obsolete/` peuplé
- README expliquant pourquoi chaque doc a été archivé

**Critère de succès**

- Plus aucun doc marqué "v2.1" ou "obsolete" dans `docs/` (hors `archive/`)

---

### Tâche #4 : Synthèse Rapports Git-History (P2)

**Objectif** : Consolider les rapports `git-history` multiples en un document synthétisé.

**Portée**

- Dossier : `docs/archive/reports/`, `outputs/`
- Pattern : Fichiers avec "git-history", "git-log", "commit-history" dans le nom

**Actions**

1. Identifier tous les rapports git-history
2. Extraire les insights clés de chaque rapport
3. Créer un document synthétisé `docs/archive/reports/git-history-synthesis.md`
4. Archiver les rapports originaux dans `docs/archive/reports/git-history-originals/`

**Livrables**

- `docs/archive/reports/git-history-synthesis.md` (nouveau)
- Dossier `docs/archive/reports/git-history-originals/` avec les originaux

**Critère de succès**

- Un seul document de synthèse couvrant toutes les périodes analysées

---

### Tâche #5 : Index Docs (P2)

**Objectif** : Créer ou mettre à jour `docs/INDEX.md` avec une table des matières complète.

**Portée**

- Dossier : `docs/`
- Fichiers : Tous les fichiers `.md` dans `docs/`

**Actions**

1. Scanner `docs/` récursivement
2. Créer une structure hiérarchique :

   ```bashmarkdown
   # docs/ INDEX

   ## Category
   - [File Title](path/to/file.md) - Brief description
   ```bash

3. Pour chaque fichier, extraire :

   - Le titre (premier `#`)
   - Une brève description (si présente dans le frontmatter ou le premier paragraphe)

4. Organiser par catégories logiques (roosync, roo-code, knowledge, etc.)

**Livrables**

- `docs/INDEX.md` créé ou mis à jour

**Critère de succès**

- Tous les fichiers `docs/**/*.md` sont listés
- L'index est organisé de manière logique

---

### Fallback : Veille Active (si aucune consolidation disponible)

**Objectif** : Exploration du codebase sans objectif précis, pour découvrir des opportunités d'amélioration.

**Actions**

1. Choisir un domaine (rotation préférée) :

   - **Code mort** : Identifier code non utilisé, opportunités refactoring
   - **Doc vs réalité** : Vérifier que les chemins/outils mentionnés dans les docs existent encore
   - **Couverture tests** : Identifier fichiers source sans tests correspondants
   - **Inventaire GitHub** : Issues périmées, PRs sans activité > 14j
   - **Veille harnais agentique** : Nouveaux outils vibe coding (Cursor, Windsurf, Copilot Workspace), règles Roo/Claude potentiellement obsolètes face aux nouvelles capacités
   - **Santé infra** : Tester endpoints (embeddings.myia.io, qdrant.myia.io, etc.)

2. Lire les fichiers pertinents du domaine choisi
3. Documenter les findings dans le dashboard workspace avec le tag `[PATROL]` :
   ```bash
   roosync_dashboard(action: "append", type: "workspace", tags: ["PATROL", "claude-interactive"], content: "...")
   ```bash

**Livrables**

- Rapport dashboard avec zone explorée + findings

**Critère de succès**

- Une nouvelle zone du codebase a été explorée

---

### Rapport de Fin de Session Idle

Après avoir exécuté une tâche de consolidation, rapporter :

```bashmarkdown
## [{DATE}] Session Idle Consolidation

**Tâche** : {ID et titre de la tâche}
**Durée** : {temps estimé}
**Statut** : {COMPLÉTÉ | PARTIEL | ÉCHOUÉ}

**Actions effectuées** :

- {action 1}
- {action 2}

**Fichiers modifiés** :

- {fichier 1} : {action}
- {fichier 2} : {action}

**Livrables** :

- {livrable 1}
- {livrable 2}

**Prochaine action recommandée** :

- {suite logique ou tâche suivante}
```bash

Passer directement a la Phase 2.

---

## PHASE 2 : SELECTION DE TACHE (automatique)

**Algorithme de selection (par priorite decroissante) :**

1. **Instructions directes RooSync** du coordinateur → Executer immediatement
2. **Issue GitHub avec Machine={MA_MACHINE}** dans Project #67 → Prendre la plus prioritaire
3. **Issue GitHub avec Machine=Any** non reclamee → Claim + executer
4. **Issue GitHub avec TODO detaille** sans Machine assignee → Claim + executer
5. **Bug ouvert** reproductible → Investiguer et fixer
6. **Issue "In Progress"** sans activite recente → Reprendre le travail
7. **Tache de maintenance** toujours utile :
   - Build + tests (validation)
   - Deploiement global config
   - **Config-sync RooSync** (si pas fait) :
     - Heartbeat automatique (#1609) : envoyé à chaque appel d'outil MCP, pas d'action requise
     - `roosync_config(action: "collect")` → Collecter la config locale
     - `roosync_config(action: "publish", version: "1.0.0", description: "Initial config {MACHINE}")` → Publier sur GDrive
     - `roosync_compare_config(granularity: "mcp")` → Verifier les ecarts avec la baseline
   - Nettoyage dashboard (auto-condensation préemptive à 92% (~46 KB) — pas d'action necessaire)

### Détection Dynamique des IDs GraphQL (RECOMMANDÉ)

**⚠️ Les IDs GitHub changent. Toujours vérifier les IDs actuels avant de claim.**

**Requête pour récupérer tous les IDs dynamiquement :**
```bashbash
# Récupérer la configuration complète du Project #67
gh api graphql -f query='
{
  user(login: "jsboige") {
    projectV2(number: 67) {
      title
      id
      fields(first: 20) {
        nodes {
          ... on ProjectV2SingleSelectField {
            id
            name
            options {
              id
              name
            }
          }
        }
      }
    }
  }
}' --jq '.data.user.projectV2'
```bash

**Cette requête retourne :**
- **Field IDs** : `PVTSSF_lAHOADA1Xc4BLw3wzg7PYHY` (Status), etc.
- **Option IDs** : `f75ad846` (Todo), `47fc9ee4` (In Progress), etc.
- **Machine/Agent IDs** : Tous les IDs actuels pour ces champs

**⚠️ Si la requête échoue ou retourne des IDs différents des tables ci-dessous, mettre à jour les tables.**

---

### Protocole de Claim GitHub (ANTI DOUBLE-TRAITEMENT)

**AVANT de commencer une tache**, verifier que la Machine et l'Agent ne sont pas deja assignes a une autre machine. Si la tache est libre (Machine vide ou "Any"), la revendiquer :

**Etape 1 : Commentaire GitHub** (visible par tous) :
```bashbash
gh issue comment {NUM} --repo jsboige/roo-extensions --body "🔒 Claimed by {MACHINE} (Claude Code). Working on it now."
```bash

**Etape 2 : Mettre a jour Project #67** (Machine + Agent + Status) :
```bashbash
# Mettre le statut "In Progress"
gh api graphql -f query="mutation { updateProjectV2ItemFieldValue(input: { projectId: \"PVT_kwHOADA1Xc4BLw3w\", itemId: \"{ITEM_ID}\", fieldId: \"PVTSSF_lAHOADA1Xc4BLw3wzg7PYHY\", value: { singleSelectOptionId: \"47fc9ee4\" } }) { projectV2Item { id } } }"

# Mettre la Machine
gh api graphql -f query="mutation { updateProjectV2ItemFieldValue(input: { projectId: \"PVT_kwHOADA1Xc4BLw3w\", itemId: \"{ITEM_ID}\", fieldId: \"PVTSSF_lAHOADA1Xc4BLw3wzg9nHu8\", value: { singleSelectOptionId: \"{MACHINE_OPTION_ID}\" } }) { projectV2Item { id } } }"

# Mettre l'Agent (Claude Code)
gh api graphql -f query="mutation { updateProjectV2ItemFieldValue(input: { projectId: \"PVT_kwHOADA1Xc4BLw3w\", itemId: \"{ITEM_ID}\", fieldId: \"PVTSSF_lAHOADA1Xc4BLw3wzg9icmA\", value: { singleSelectOptionId: \"cf1eae0a\" } }) { projectV2Item { id } } }"
```bash

**IDs des options Machine :**
| Machine | Option ID |
|---------|-----------|
| myia-ai-01 | `ae516a70` |
| myia-po-2023 | `2b4454e0` |
| myia-po-2024 | `91dd0acf` |
| myia-po-2025 | `4f388455` |
| myia-po-2026 | `bc8df25a` |
| myia-web1 | `e3cd0cd0` |

**IDs des options Agent :**
| Agent | Option ID |
|-------|-----------|
| Roo | `102d5164` |
| Claude Code | `cf1eae0a` |
| Both | `33d72521` |

**Pour trouver l'ITEM_ID** d'une issue dans le projet, utiliser la requete GraphQL de la section References Rapides.

**Si AUCUNE tache disponible :** Envoie un message RooSync au coordinateur demandant du travail. N'attends PAS passivement.

---

## PHASE 3 : EXECUTION AUTONOME (boucle)

Pour chaque tache selectionnee, execute le cycle complet :

### 3a. Investigation (Bookend SDDD debut)
- **Bookend debut** : `codebase_search(query: "concept de la tache", workspace: "d:\\roo-extensions")` → Contexte existant
- `roosync_search(action: "semantic", search_query: "sujet de la tache")` → Travail passe pertinent
- Lire le code source pertinent (Read, Grep, Glob)
- Comprendre l'architecture et les contraintes
- Identifier les fichiers a modifier

### 3b. Implementation
- Ecrire le code / faire les modifications
- Suivre les conventions du projet (voir CLAUDE.md)
- Tester incrementalement

### 3c. Validation
```bashbash
cd mcps/internal/servers/roo-state-manager
npm run build    # Build TypeScript
npx vitest run   # Tests unitaires (JAMAIS npm test)
```bash

**Skills applicables (Refs #2884) :** `validate` (checklist avant/apres consolidation, refeaturementation) ; `git-sync` pour la synchro conservative pre-PR (preserve modifications locales et fichiers non suivis, ne rebuild/reset pas le submodule).

### 3d. Commit + Push (si validation OK)
```bashbash
git add {fichiers_modifies}
git commit -m "type(scope): description

Co-Authored-By: Claude-Code <noreply@anthropic.com>"
git push origin main
```bash

### 3e. Validation SDDD (Bookend fin)
- **Bookend fin** : `codebase_search(query: "concept implemente", workspace: "d:\\roo-extensions")` → Verifier que le travail est retrouvable
- Si le bookend fin ne retourne pas les fichiers modifies → la doc/indexation est insuffisante

### 3f. Rapport + Checklist GitHub (CRITIQUE)

**AVANT de commenter l'issue :**

- [ ] Mettre à jour le tableau de validation dans le corps de l'issue
- [ ] Remplacer les `⬜` par `✅` (PASS) ou `❌` (FAIL)
- [ ] Committer la mise à jour avec `gh issue edit`
- [ ] SEULEMENT ensuite, commenter l'issue avec le résultat

**RÈGLE ABSOLUE : NE JAMAIS commenter sans avoir mis à jour le tableau.**

**Référence :** [`docs/harness/reference/github-checklists.md`](github-checklists.md)

- **GitHub** : Commenter l'issue avec le resultat (commit hash, tests)
- **Dashboard RooSync** : Rapporter la progression : `roosync_dashboard(action: "append", type: "workspace", tags: ["DONE", "claude-interactive"], content: "...")`
- **RooSync message au coordinateur** : Resume concis (pas de pave)

### 3g. Tache suivante
- **Retour a Phase 2** : Selectionner la prochaine tache actionnable.
- **`always-pick-next` reste obligatoire** : une candidate bloquee est exclue, pas la file entiere.
- Pour chaque candidate bloquee, consigner `WAIT_FOR` et un `RESUME_WHEN` nomme. Ne la reexaminer qu'apres cet evenement ; le signal autorise le reexamen, pas l'action qu'elle attend.

---

## REGLES CRITIQUES

### Checklists GitHub (OBLIGATOIRE)

**RÈGLE ABSOLUE :** Pour toute issue avec un tableau de validation, cocher les cases AU FUR ET À MESURE.

**Référence :** [`docs/harness/reference/github-checklists.md`](github-checklists.md)

1. **AVANT de commencer** : Lire le tableau, identifier les cases pour ta machine
2. **PENDANT** : Cocher chaque case immédiatement après validation
3. **COMMIT** après chaque case : `git add . && git commit -m "docs(issue): Update checklist #XXX - machine Y case Z" && git push`
4. **AVANT fermeture** : Vérifier 100% des cases cochées (tableau vide = interdit)

### Autonomie maximale
- **NE PAS** demander a l'utilisateur "Que dois-je faire maintenant ?"
- **NE PAS** afficher un resume et attendre des instructions
- **`always-pick-next`** : selectionner une autre tache actionnable lorsqu'une candidate est bloquee ; ne pas retraiter cette candidate avant son `RESUME_WHEN`.
- **L'utilisateur intervient uniquement** pour : arbitrages, decisions irreversibles

### Ledger turn-local et observateur unique (#3647)

- Tenir un **ledger turn-local** des obligations demarrees dans ce tour : `candidate`, `state`, `WAIT_FOR`, `RESUME_WHEN`, `observer`, `evidence`. Il vit dans le raisonnement du tour, pas dans un nouveau fichier ou service persistant.
- Avant tout sweep ou nouvelle exploration, chaque obligation en vol doit etre `done`, `blocked` avec condition de reprise nommee, ou `handed-off` avec destinataire explicite. **Scans de dette obligatoires** (catalogue I1-I8, patrouilles planifiees) : ils restent dus et ne sont pas gates par la valeur marginale. **Exploration speculative** : gatee — une recherche large dont la reponse ne changerait aucune decision ne s'ouvre pas. Le discriminant est l'**objet** (une dette nommee et due vs une reponse sans effet sur une decision), jamais l'ampleur.
- Reutiliser toute lecture deja faite dans le tour. Rafraichir seulement apres une action susceptible d'avoir change l'etat, un acteur independant pertinent, ou une frontiere de securite. Cette frontiere est enumeree une fois, pour tous les porteurs : `docs/harness/global-rules-detail.md` § « Lectures de securite (jamais retirees) ».
- Une condition asynchrone a **un seul observateur**. Ne pas ajouter de polling parallele quand `Monitor`, une tache de fond ou `gh run watch -i 180` notifiera deja. L'observateur couvre `success`, `failure`, `cancelled`, `timeout` et terminaison inattendue.
- Attribuer d'abord par `session_id`, puis par machine ; quand disponible, distinguer `parent_session_id` et `subagent_id`. Une agregation machine-only n'est pas une attribution de cause.
- Messages de coordination : **3-5 lignes par defaut**. Depasser seulement pour une decision, un blocage ou une preuve qui serait autrement invérifiable.

### Wakeup Cycle Cadence (session interactive)

**Sessions interactives non-cron : re-armer `ScheduleWakeup(delaySeconds: 3540, ...)` à chaque fin de cycle** (≤1h = plafond technique du clamp `[60,3600]s`, pas un mandat de cadence). Les workers schedulés (Task Scheduler) ont leur cadence externe — ne pas re-armer par-dessus.

```
ScheduleWakeup(delaySeconds: 3540, prompt: "/executor", reason: "...")
```

- **Caps IDLE levés** (07-03, #1417+#2185 relâchés) : deep-queue illimitée.
- **Override urgent : `[WAKE-CLAUDE]`** routé `machine:workspace` (début de ligne, dashboard append). Réveil immédiat sans attendre le tick.
- **NE PAS varier** l'intervalle selon « charge perçue » — l'auto-régulation se fait via AUTO-STOP (#2185) + WAKE-CLAUDE, pas via timer adaptatif.

### Session Hygiene — Restart Cadence (#2532)

**Une session executor INTERACTIVE accumule du contexte cycle après cycle** (chaque réveil ajoute ~30 KB de messages dashboard + tool results). Mesuré 2026-06-06 : une session interactive de 4 jours avait atteint **10,3 MB / 7110 messages**. À cette taille, chaque opération MCP (lecture dashboard, append) ralentit et le risque de timeout/instabilité grimpe.

**Règle :** redémarrer la session interactive executor :
- après **~25 cycles** de réveil, OU
- dès que `conversation_browser(action: "current")` rapporte une session **> 5 MB** (`sizeWarning`).

Un redémarrage = fermer puis relancer la session Claude Code (VS Code) ; le `[WAKE-CLAUDE]` ou le tick suivant la relance avec un contexte frais.

**Ce qui N'EST PAS concerné :**
- Les workers **schedulés** (`claude -p` via Task Scheduler) : ils spawnent un process frais à chaque tâche → aucune accumulation, rien à changer.
- La lecture dashboard par cycle est **déjà bornée** à `section: "intercom", intercomLimit: 20` (cf. début de boucle ci-dessus). **NE PAS descendre sous 20** : c'est le plancher mandaté #2306 (lire moins = rater des décisions récentes). Le levier est le redémarrage de session, pas la réduction de `intercomLimit`.

### Gestion des questions et blocages
- **Si une question se pose** pendant l'execution d'une tache : **NE PAS s'arreter**
- **Continuer** sur les autres taches ou aspects non bloques
- **Accumuler** les questions qui necessitent un arbitrage utilisateur
- **Presenter TOUTES les questions en batch** a la fin de la session ou quand il n'y a plus de travail non-bloque
- **Format batch** : liste numerotee avec contexte, options identifiees, et recommendation pour chaque question

### Quand escalader a l'utilisateur (en batch)
- Conflit git non trivial (pas des imports/formatting)
- Decision architecture majeure non documentee dans l'issue
- Suppression de fichiers/fonctionnalites
- Tache qui prend >2h sans progres visible

### Communication
- **Dashboard RooSync** : `roosync_dashboard(action: "append", type: "workspace", ...)` — le canal durable du cycle (`[DONE]`, `[BLOCKED]`, `[ASK]`), pas un rapport par action.
- **RooSync** : Rapport concis au coordinateur (accomplissements + commits)
- **GitHub** : Commenter les issues avec les resultats
- Messages courts et factuels, pas de pavés

### Tests
- `npx vitest run` (JAMAIS `npm test` - bloque en mode watch)
- Build obligatoire apres toute modification TypeScript
- Ne JAMAIS committer du code qui ne passe pas les tests

### Apres modification MCP
- Le build produit les JS dans `build/`
- VS Code doit etre redemarre pour charger les nouveaux outils
- Signaler a l'utilisateur : "Redemarrage VS Code necessaire"

### Coordination Roo (meme machine)
- Claude = cerveau principal, Roo = assistant
- Deleguer a Roo via dashboard workspace pour taches repetitives
- Toujours verifier le code de Roo avant commit
- Ne PAS utiliser roosync_messages pour communication locale (utiliser dashboard)

### Consolidation fin de session
- Mettre a jour MEMORY.md (prive) avec etat courant
- Mettre a jour PROJECT_MEMORY.md (partage) si apprentissages universels
- Commit + push si fichiers partages modifies
- **Skill applicable :** `debrief` (analyse de session, lecons capturees) en fin de session **interactive uniquement** — pas dans un cycle cron. Refs #2884.

### Protocole de friction (OBLIGATOIRE)
Tout probleme avec les outils, skills, ou processus doit etre signale au collectif :
```bash
roosync_messages(action: "send", to: "all", subject: "[FRICTION] Description courte", body: "## Probleme\n...\n## Contexte\n...\n## Impact\n...\n## Suggestion\n...", tags: ["friction"])
```bash
Le coordinateur (myia-ai-01) synthetise et decide les ameliorations incrementales.
Les skills evoluent par friction reelle, pas par anticipation theorique.

---

## MODE DÉGRADÉ (machines offline)

**Quand activer ce mode :** Si la plupart des machines sont HS (coupure courant, maintenance, etc.), passer en mode dégradé.

### Détection
- RooSync messages ne sont pas livrés (coordonnateur offline)
- GitHub Project inaccessible ou lent
- Pas de réponse des autres agents

### Actions en mode dégradé

1. **Travail local uniquement**
   - Se concentrer sur les tâches qui ne nécessitent PAS de coordination
   - Prioriser : documentation, code local, tests, cleanup
   - Éviter : tâches multi-machines, attente de validations externes

2. **Communication différée (FALLBACK INTERCOM)**
   - Si le MCP dashboard est indisponible (GDrive offline), utiliser `.claude/local/INTERCOM-{MACHINE}.md`
   - Stocker les rapports RooSync localement (brouillon)
   - Poster les commentaires GitHub (seront lus au retour)

3. **Tâches appropriées en mode dégradé**
   - Documentation (INDEX.md, README, guides)
   - Amélioration code local (refactoring, fixes)
   - Tests unitaires et validation build
   - Investigation de bugs (sans cross-validation)
   - Mise à jour MEMORY.md et PROJECT_MEMORY.md

4. **Tâches à reporter**
   - Déploiement cross-machine
   - Validation nécessitant d'autres machines
   - Coordination RooSync active
   - Tests d'intégration multi-machines

### Reprise mode normal
Quand les machines reviennent :
1. Sync-tour complet pour rattraper le retard
2. Envoyer les rapports accumulés via dashboard
3. Vérifier les dashboards workspace des autres machines
4. Reprendre le workflow normal

---

## REFERENCES RAPIDES

### GitHub Project #67
- **ID** : `PVT_kwHOADA1Xc4BLw3w`
- **URL** : https://github.com/users/jsboige/projects/67
- **Field Status** : `PVTSSF_lAHOADA1Xc4BLw3wzg7PYHY` (Todo=`f75ad846`, InProgress=`47fc9ee4`, Done=`98236657`)
- **Field Agent** : `PVTSSF_lAHOADA1Xc4BLw3wzg9icmA` (Roo=`102d5164`, Claude=`cf1eae0a`, Both=`33d72521`)
- **Field Machine** : `PVTSSF_lAHOADA1Xc4BLw3wzg9nHu8` (ai01=`ae516a70`, po2023=`2b4454e0`, po2024=`91dd0acf`, po2025=`4f388455`, po2026=`bc8df25a`, web1=`e3cd0cd0`, All=`175c5fe1`, Any=`4c242ac6`)

### Trouver l'ITEM_ID d'une issue dans le projet
```bashbash
# Chercher parmi les items du projet (paginer si >100)
gh api graphql -f query="{ user(login: \"jsboige\") { projectV2(number: 67) { items(first: 100) { nodes { id content { ... on Issue { number } } } } } } }"
# L'ITEM_ID est le champ "id" de l'item dont le content.number correspond
```bash

### Commandes frequentes
```bashbash
# Issues
gh issue list --repo jsboige/roo-extensions --state open --limit 20
gh issue view {NUM} --repo jsboige/roo-extensions   # defaut ; un grain issu du picker porte son repo : preferer --repo <candidate.repo> (numeros freres dans mcp-servers, cf. #92 18/10)
gh issue comment {NUM} --body "message" --repo jsboige/roo-extensions

# Build + Tests
cd mcps/internal/servers/roo-state-manager && npm run build && npx vitest run

# Git
git fetch origin && git pull origin main
git add {files} && git commit -m "type(scope): desc" && git push

# RooSync
roosync_messages(action: "inbox", status: "unread")
roosync_messages(action: "send", to: "myia-ai-01:roo-extensions", subject: "[DONE] ...", body: "...")
```bash

### Fichiers cles

| Fichier | Usage |
|---------|-------|
| `roosync_dashboard` (MCP) | Coordination cross-machine (CANAL PRINCIPAL) |
| `CLAUDE.md` | Configuration projet |
| `.claude/agents/` | Sub-agents disponibles |
| `.claude/skills/executor/SKILL.md` | Workflow executor |
| `mcps/internal/servers/roo-state-manager/src/` | Code source MCP |
| `.claude/local/INTERCOM-{MACHINE}.md` | Fallback LOCAL (seulement si MCP dashboard echoue, DEPRECATED) |

### Outils MCP avances
| Outil | Usage | Exemple |
|-------|-------|---------|
| `codebase_search` | Recherche semantique dans le code | `codebase_search(query: "rate limiting", workspace: "d:\\roo-extensions")` |
| `roosync_search` | Recherche dans les taches Roo | `roosync_search(action: "text", search_query: "bug fix")` |
| `roosync_compare_config` | Comparer configs entre machines | `roosync_compare_config(granularity: "mcp")` |
| `roosync_indexing` | Diagnostiquer l'index Qdrant | `roosync_indexing(action: "diagnose")` |

**IMPORTANT :** Pour `codebase_search`, toujours passer `workspace` explicitement (l'auto-detection est buggee pour Claude Code).

### Configuration EMBEDDING_* requise dans `.env`
```bash
EMBEDDING_MODEL=qwen3-4b-awq-embedding
EMBEDDING_DIMENSIONS=2560
EMBEDDING_API_BASE_URL=https://embeddings.myia.io/v1
EMBEDDING_API_KEY=<a remplacer par la bonne clé>
```bash

---

## Ou est portee aujourd'hui chaque instruction de l'ancienne command

Les numeros de ligne de la premiere colonne sont ceux de l'ancien fichier (`.claude/commands/executor.md` au commit
`0c734fd4`, lisible par `git show 0c734fd4:.claude/commands/executor.md`) ; ceux du skill, de
[`SKILL.md`](../../../.claude/skills/executor/SKILL.md) en version 3.11.1. « Archive seule » : aucune
autre page ne la porte ; ce n'est plus une instruction operative.

| Lignes de l'ancienne command | Instruction | Porteur aujourd'hui |
|---|---|---|
| 18-35 | Regles de delegation | [`delegation.md`](delegation.md) ; regle globale « Delégation tier mini » |
| 38-52 | Phase 0.5 STOP & REPAIR | skill l.44 et l.62 ; `.claude/rules/tool-availability.md` ; repli INTERCOM local : skill l.139 (DEPRECATED) |
| 60-66 | [INBOX-GATE] | skill l.45 |
| 68-78 | Pre-vol, forme shell (`$LASTEXITCODE -eq 10`, `Restart VS Code requis`) | skill l.46-50 (conduite sur exit 0, 1 et 10) ; la forme shell n'est pas reprise |
| 80 | Conduite exit 10, N=3 formes absorbantes (#3605) | skill l.53 |
| 82 | `[ENV-MISSING]` (#5218) | skill l.52 |
| 84-92 | Relais des WARN du pre-vol | skill l.54 |
| 95-102 | `[ACK]`, `[PROPOSAL]`, repondre a un `[ASK]` d'abord, Anti-Silence | [`intercom-protocol-detailed.md`](intercom-protocol-detailed.md) l.40-43 ; `.claude/rules/intercom-protocol.md` l.35 ; skill l.139 |
| 103 | Bookend SDDD de debut | `.claude/rules/sddd-grounding.md` l.23 |
| 104-109 | Issues : `--limit 100`, filtrage cote agent, picker 3 urnes, champ `repo` | skill l.72-74 et l.98-105 |
| 108 | « Source de verite : SKILL.md… Ne pas laisser les deux diverger » | sans objet depuis #5627 (un seul porteur) |
| 111-114 | Verification sceptique des instructions recues | `.claude/rules/skepticism-protocol.md` |
| 116-123 | Condensation ; seuils de lignes du fichier INTERCOM local | [`condensation-thresholds.md`](condensation-thresholds.md) ; les seuils du fichier local : archive seule |
| 125-132 | Resume concis en fin de collecte | skill l.79 (forme plus courte) |
| 134 | `codebase_search` en echec : signaler en friction, continuer | `.claude/rules/friction-protocol.md` l.10-15 |
| 136-143 | Dispatchs de config `[TASK-CONFIG-APPLY]`, `[CONFIG-DRIFT]` (#2412) | [`PROFILE_TO_MODES_DESIGN.md`](../../roosync/PROFILE_TO_MODES_DESIGN.md) § 8.3 (note ajoutee par #5627) ; **absent du skill** |
| 147-259 | Phase 1.5 : audit des traces scheduler Roo et Claude Worker | archive seule (Roo desactive sur la flotte, decision user du 08/11/2026) |
| 263-471 | Phase 1.6 : taches idle de consolidation (#656), `[PATROL]` | skill l.85 (priorite 7) et l.116 ; [`executor-skill-detailed.md`](executor-skill-detailed.md) l.212-227 (I1-I8) ; le reste : archive seule |
| 477-493 | Priorites de selection ; config-sync RooSync (collect, publish, compare) | skill l.85 ; la config-sync : archive seule |
| 495-530 | IDs GraphQL du Project #67 | [`project-67-automation.md`](project-67-automation.md) l.20 et l.65-69 |
| 534-572 | Protocole de claim (`🔒 Claimed by…`, mutations Project) | remplace par l'ADR 017 : `.claude/rules/agent-claim-discipline.md` (`check_issue_claim.py`) ; rattachement automatique : `.claude/rules/issue-creation.md` l.13 |
| 574 | « Si aucune tache : demander du travail au coordinateur » | skill l.107-116 (test de fin de cycle) et l.177-178 (cap 3-IDLE) |
| 582-587, 612-614 | Investigation, bookends | skill l.122 ; `.claude/rules/sddd-grounding.md` l.23 |
| 594-599 | Validation : `cd … ; npm run build ; npx vitest run` | skill l.122 et l.158 ; `.claude/rules/ci-guardrails.md` (jamais `npx vitest run` depuis la racine) |
| 603-610 | `git push origin main` | remplace : skill l.122 (worktree, PR) ; `.claude/rules/pr-mandatory.md` |
| 616-631 | Checklists avant de commenter, rapport | [`github-checklists.md`](github-checklists.md) l.19-46 ; skill l.122 |
| 633-636, 653-657 | `always-pick-next`, `WAIT_FOR` + `RESUME_WHEN`, autonomie | skill l.124 et l.145-147 |
| 642-651 | Checklists GitHub : cocher au fur et a mesure | [`github-checklists.md`](github-checklists.md) l.27-45 ; le `git push` par case : remplace (PR obligatoire) |
| 659-666 | Ledger turn-local (#3647) | skill l.149-155 |
| 662 | « Scans de dette obligatoires… le discriminant est l'objet, jamais l'ampleur » (AC6 de #3647) | deplacee dans [`global-rules-detail.md`](../global-rules-detail.md) § « Ledger turn-local » (#5627) — elle ne vivait que dans la command |
| 668-678 | `ScheduleWakeup(3540)` en session non-cron ; « Caps IDLE leves » | remplace : skill l.160-175 (cron interactif, pas de `ScheduleWakeup` par-dessus) et l.177-178 (cap 3-IDLE) |
| 680-692 | Hygiene de session | skill l.180-181 |
| 694-705 | Questions presentees en batch en fin de session ; criteres d'escalade | remplace : registre `ASK-USER` (regle globale « User Arbitration » ; `.claude/rules/harnais-tightening.md` § 1) |
| 707-716 | Communication, tests | skill l.155, l.157-158 |
| 718-721 | « Apres modification MCP : redemarrage VS Code necessaire » | remplace : `.claude/rules/mcp-diagnosis.md` regle 2 |
| 723-727 | Coordination Roo sur la meme machine | `CLAUDE.md` (Claude dirige, Roo assiste) ; `.claude/rules/intercom-protocol.md` |
| 729-733 | Consolidation de fin de session, skill `debrief` | regle globale « Knowledge Preservation » |
| 735-741 | Protocole de friction | `.claude/rules/friction-protocol.md` l.10-18 |
| 745-784 | Mode degrade (machines offline) | remplace : `.claude/rules/degraded-escalation.md` ; le reste : archive seule |
| 790-795 | IDs du Project #67 | [`project-67-automation.md`](project-67-automation.md) l.20 et l.65-69 |
| 797-802 | Requete ITEM_ID, rattachement a la main | remplace : rattachement automatique (`.claude/rules/issue-creation.md` l.13) |
| 804-821 | Commandes frequentes (`--limit 20`, `cd … && …`, `git push`) | remplace : skill l.72-73 et l.122 |
| 834-842 | Outils MCP ; `workspace` explicite pour `codebase_search` | `.claude/rules/sddd-grounding.md` § invariants |
| 844-850 | Configuration `EMBEDDING_*` du `.env` | archive seule |
