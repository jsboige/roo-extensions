# Wake-Claude — Listener, durabilité et observabilité

**Déporté de** `.claude/rules/wake-claude-routing.md` (v1.1.0) le 2026-08-05.
**Issues :** #2431 (durabilité + observabilité) · #2186 (routing vérifié-correct) · #2928 (détection fleet) · #2561 (choix du modèle) · #3641/#3668 (résolution de workspace en échec fermé) · #3761 (escalade des skips définitifs) · #3686/#3687 (zombie watchdog) · #3904 (réponse aux alertes STALE)

La règle auto-chargée garde le **contrat de routing** et les interdits. Tout ce qui suit est de la
procédure et du contexte : on le lit quand on répare un listener, pas à chaque conversation.

---

## Architecture (chaîne de spawn)

```
Tâche planifiée  Claude-DashboardListener  (utilisateur, RunLevel Highest, Interactive)
   -> dashboard-listener-wrapper.ps1   (boucle while($true) : relance le listener s'il sort)
      -> dashboard-listener.ps1        (FileSystemWatcher + poll 20s + spawn claude -p)
```

Installation : `scripts/dashboard-scheduler/install-dashboard-listener-schtask.ps1` (élévation requise).

**Principal = utilisateur** (PAS SYSTEM) : le listener spawn un `claude -p` en contexte utilisateur,
comme la tâche `Claude-Worker`.

### Fin de worker et réactivité du détecteur (#2245)

Le listener lance le script de spawn dans un job PowerShell d'arrière-plan et vide sa sortie à
chaque tour de boucle. Le plafond global reste **un seul worker**, pas un par workspace : la
concurrence de modèles ne change pas. Poll (20 s), debounce (10 s), routage et cadence des
heartbeats sont inchangés.

Les messages non acquittés du dashboard restent la file durable. La table `pending` en mémoire ne
fait que regrouper les notifications par workspace ; la fin d'un worker programme une relecture,
même sans nouveau message. Le cooldown retarde l'admission sans jeter cette relecture.

Lancer un job n'est pas le terminer. Seul un job `Completed` qui porte le code de sortie du spawn
libère le créneau : exit 0 acquitte la tête de file ; skip, échec et timeout la laissent non
acquittée. Un job en échec, sans marqueur de sortie ou dont l'arrêt de l'arbre n'est pas confirmé
(code 125) **garde l'exclusion**, journalise une erreur et tente une alerte sur le dashboard machine.
À l'arrêt (`-Once`, sortie de boucle), le listener attend le worker en cours, sauf si sa fin est
inconnue : il sort alors sans acquitter.

**Non validé** : l'arrêt forcé et le redémarrage alors qu'un processus enfant natif survit. Le
verrou de spawn est fondé sur l'âge, ce n'est pas une preuve de vie de l'enfant.

Tests : `tests/Pester/dashboard-listener.Async.Tests.ps1` (fonctions de production extraites par
AST, faux worker bloqué, aucun LLM).

## Cycle au démarrage (#4343)

Une lane en session interactive porte sa cadence dans un cron de session, qui disparaît au
redémarrage de la machine. Le listener, lui, repart au boot : il peut lancer les cycles des lanes
en attendant qu'une session interactive revienne. Code : `scripts/dashboard-scheduler/boot-cycle.ps1`.

**Activation** : copier `scripts/dashboard-scheduler/boot-cycle.example.json` vers
`.claude/local/boot-cycle.json` (hors dépôt). Fichier absent, illisible, `enabled: false` ou sans
lane complète = **rien**. `-BootCycleConfig` désigne un autre fichier. Commencer avec
`dryRun: true`.

**Prérequis** : chaque lane a un chemin dans `.claude/local/workspace-paths.json`, comme pour un wake
(arbre dédié au listener ; l'arbre interactif est refusé, voir la section suivante). Sans chemin, la
lane est écartée jusqu'au boot suivant et le journal le dit.

| Champ | Défaut | Sens |
|---|---|---|
| `graceMinutes` | 30 | délai après le boot avant le premier cycle |
| `maxHours` | 24 | au-delà, plus aucun lancement |
| `dryRun` | false | journalise ce qui serait lancé, ne lance ni ne poste rien |
| `lanes[].workspace`, `lanes[].prompt` | requis | workspace de la lane et consigne du cycle |
| `lanes[].cadenceHours` | 5 | intervalle entre deux débuts de cycle |
| `lanes[].timeoutMinutes` | 45 | durée maximale d'un cycle |
| `lanes[].model` | vide | `-Model` passé au spawn |

**Un seul cycle à la fois par siège** : le créneau est celui du worker de wake ci-dessus. Un
`[WAKE-CLAUDE]` en cours repousse le cycle, et inversement.

**La lane cède** (plus aucun lancement jusqu'au boot suivant) dès qu'un de ces signaux est vu :

- un tour interactif pris **depuis le boot** dans ce workspace (transcription
  `~/.claude/projects/*/*.jsonl`, ligne `user`/`assistant` dont l'`entrypoint` n'est pas `sdk-*`) —
  une fenêtre restaurée qui n'écrit que des métadonnées ne compte pas ; une transcription dont le
  `cwd` n'apparaît pas dans les 40 premières lignes est signalée une fois au journal et ignorée ;
- un message du dashboard de cette lane, posté depuis le boot, avec `[REPRISE]` en tête de ligne.

Chaque minute, le listener vérifie aussi la lane d'un cycle déjà lancé. Si elle reprend, il la
marque comme ayant cédé et demande l'arrêt de ce seul cycle ; le worker vérifie son signal d'arrêt
toutes les deux secondes. Si l'arrêt n'est pas confirmé, le listener conserve l'exclusion et le
worker marque son verrou `UNCONFIRMED`, qui n'expire pas automatiquement. Si l'écriture du marqueur
échoue, le journal le signale mais le verrou ordinaire peut expirer : l'exclusion après redémarrage
n'est alors pas garantie. Un descendant détaché ne conservant pas les flux peut aussi échapper à la
vérification ; avant toute relance, vérifier les processus concernés.

**Fichier d'arrêt** : `<LockDir>/boot-cycle.stop` (défaut : `.claude/locks/`). Tant qu'il existe,
rien n'est lancé ; le worker détecte l'arrêt au prochain contrôle (toutes les 2 s) et tente de terminer l'arbre de processus. Une fin non confirmée conserve l'exclusion (exit 125).

**Pas de cron** : le cycle est lancé avec `--disallowedTools CronCreate,CronDelete,ScheduleWakeup`.

**Traces** : chaque lancement au journal du listener (`[boot-cycle]`), un seul `[INFO]` par boot sur
le dashboard machine, état dans `<LockDir>/boot-cycle-state.json` (remis à zéro à chaque boot).

**Limites** : l'heure de boot est `LastBootUpTime`, qu'un arrêt avec démarrage rapide ne remet pas à
zéro ; le listener utilise `pwsh` s'il est disponible et sinon Windows PowerShell 5.1 ; la tâche élevée ne charge ce code qu'à son prochain démarrage.

**Mesure** : la première ligne `Cycle 1 started at boot+<N>min` de chaque lane dans le journal donne
le délai entre le boot et son premier cycle.

Tests : `tests/Pester/dashboard-listener.BootCycle.Tests.ps1`.

## Résolution du workspace cible — échec fermé (#3641)

Le wake nomme un **workspace** ; le listener doit le traduire en **chemin disque** pour poser le
`WorkingDirectory` du `claude -p`. `Resolve-WorkspacePath`
([dashboard-listener.ps1:263](../../../scripts/dashboard-scheduler/dashboard-listener.ps1#L263))
essaie six niveaux, dans cet ordre :

| # | Niveau | Comportement |
|---|---|---|
| 1 | Entrée de `.claude/local/workspace-paths.json` (gitignored, par machine) — **désignation explicite** | chemin retenu s'il existe ([L265](../../../scripts/dashboard-scheduler/dashboard-listener.ps1#L265)) |
| 2 | `DASHBOARD_WATCHER_WORKSPACE_PATHS` (map JSON) — désignation explicite | idem ([L275](../../../scripts/dashboard-scheduler/dashboard-listener.ps1#L275)) |
| 3 | Self-match : nom du workspace == feuille de `$RepoRoot` (insensible à la casse) | `$RepoRoot` ([L285](../../../scripts/dashboard-scheduler/dashboard-listener.ps1#L285)) |
| 4 | Registre `projects` de `~/.claude.json` | **REFUSÉ** : WARN, résolution `$null` ([L292](../../../scripts/dashboard-scheduler/dashboard-listener.ps1#L292) ; WARN [L306](../../../scripts/dashboard-scheduler/dashboard-listener.ps1#L306)) |
| 5 | Auto-détection par balayage de racines | **DÉSACTIVÉE** : WARN, `$null` ([L311](../../../scripts/dashboard-scheduler/dashboard-listener.ps1#L311)) |
| 6 | Aucune correspondance | `$null` ([L319](../../../scripts/dashboard-scheduler/dashboard-listener.ps1#L319)) |

Les niveaux 4 et 5 sont des **devinettes** : le registre `projects` est par construction la liste
des arbres où des sessions interactives ont vécu, et le balayage de racines peut tomber sur l'arbre
d'une session vivante — un spawn `--dangerously-skip-permissions` y déplacerait HEAD, l'index et la
pile de stash sous les pieds de la session (incident fondateur #3641, déduit sur ai-01 où un wake
CoursIA résolvait sur `d:/CoursIA`). Depuis #3668, un workspace sans désignation explicite et sans
self-match résout donc à `$null` — `main` n'a **aucun interrupteur de repli**.

**Règle d'emploi : pour chaque workspace non-self devant recevoir des wakes, désigner un arbre
DÉDIÉ au listener** (jamais l'arbre d'une session interactive), via le niveau 1 ou le niveau 2 :

```json
{ "CoursIA": "D:/dev/CoursIA-listener" }
```

**Ce que voit l'exploitant** (remèdes #3761) :

- **Au démarrage** : un workspace irrésolvable produit `WARN "[ws] No path resolved at startup —
  spawns will be skipped until an entry is added to $WorkspacePathsFile."`
  ([L1275](../../../scripts/dashboard-scheduler/dashboard-listener.ps1#L1275)).
- **À chaque réveil non délivrable** : skip **définitif** — une escalade `WARN` **une seule fois**
  par (machine, workspace, message de réveil) sur le dashboard **machine**, avec l'id du message
  consommé ([L1077-1111](../../../scripts/dashboard-scheduler/dashboard-listener.ps1#L1077)), puis
  `lastAck` avancé à ce message : la boucle chaude de re-détection meurt, et le réveil n'est pas
  perdu — il est escaladé avec son id
  ([L1116-1117](../../../scripts/dashboard-scheduler/dashboard-listener.ps1#L1116)). La clé de
  dédup vit à côté du `.lastack`, purgée à 7 jours
  ([L380-385](../../../scripts/dashboard-scheduler/dashboard-listener.ps1#L380)).
- **L'expéditeur est prévenu** (#5713) : sous la même clé de dédup, un `[WARN][LISTENER]` part aussi
  sur le dashboard **workspace de l'expéditeur**, ou global si ce workspace est absent, avec son heure et son auteur. Best-effort,
  par le CLI seul (pas de repli fichier sur un tableau partagé) : son échec ne change ni
  l'escalade machine ni l'avance de `lastAck`.
- Un échec **transitoire** (chemin résolu, spawn échoué) garde le comportement inverse — pas
  d'escalade, `lastAck` **non** avancé
  ([L1243](../../../scripts/dashboard-scheduler/dashboard-listener.ps1#L1243)).

## Fonctions de routing (référence)

Détection : `Test-ActionableContent` ([dashboard-listener.ps1:352](../../../scripts/dashboard-scheduler/dashboard-listener.ps1#L352)).
Routing : `Get-WakeTargetMachine` (L383), `Get-WakeTargetWorkspace` (L393), `Get-WakeBotTarget` (L402).
Garde-fous : cooldown `Test-CooldownOk` (L444), sanity issues fermées `Test-ReferencedClosedIssues` (L414).

Les regexes `Get-WakeTarget*` arrêtent la capture workspace au premier espace → un suffixe ` model=X`
ne corrompt jamais le routing.

**Toute modification de ces fonctions est hors-scope** : la cause des réveils manuels n'a jamais été
le routing.

## Choix du modèle de la session réveillée (#2561, mandat user 2026-06-11)

**Défaut = capable** : `spawn-claude.ps1` défaute à `sonnet` (Claude Sonnet sur machines Anthropic,
**GLM sur machines routées z.ai** via l'alias du routeur). Le haiku-défaut #2172 était trop faible
pour les interventions infra (rebind cert, restart container).

- **Override par-machine** : `$env:WAKE_DEFAULT_MODEL` (ex. un id GLM z.ai épinglé) — utile si
  l'alias `sonnet` ne mappe pas proprement côté z.ai.
- **Override par-WAKE** : suffixe `model=X` sur la ligne WAKE → `Get-WakeModelHint` (scope = ligne
  d'instruction WAKE uniquement) passe `-Model X` à spawn-claude. L'appelant downshift à
  `model=haiku` quand la tâche est triviale.
- **Précédence** : `model=X` (per-WAKE) > `$env:WAKE_DEFAULT_MODEL` (machine) > `sonnet`.

## Durabilité (fix #2431)

La cause des ~2 mois de réveils manuels était **mécanique**, pas du routing :

1. **Kill 72h sans ré-arme.** La tâche était enregistrée sans `-ExecutionTimeLimit` → défaut Windows
   `PT72H` → le wrapper long-running était force-terminé (`SCHED_S_TASK_TERMINATED` / `0x41306`) au
   bout de 72h, et le **seul** trigger `-AtLogOn` ne relançait rien jusqu'au prochain logon interactif.
2. **Heartbeat menteur.** Le heartbeat était écrit par le wrapper au start/exit du listener, **hors**
   de la boucle infinie du listener → il devenait stale en ~1 min même listener vivant.

**Design retenu** (mime l'idiome `install-watchdog-schtask.ps1`, PAS de tâche watchdog séparée) :

- Triggers : `-AtLogOn` + `-AtStartup` (délai 1 min) + répétition `-Once` toutes les **15 min**.
- `-ExecutionTimeLimit ([TimeSpan]::Zero)` → plus de kill 72h.
- `-MultipleInstances IgnoreNew` → la répétition 15 min est un no-op si un wrapper tourne déjà ;
  elle ne relance donc qu'un wrapper **mort** (self-healing par construction, ≤15 min en session ouverte).
- Compromis assumé : un reboot sans logon attend le logon (ces machines restent loguées ;
  `-AtLogOn`/`-AtStartup` couvrent re-logon/boot).

## Liveness (observabilité #2431)

Le listener écrit son heartbeat **dans sa boucle**, sur une cadence **découplée du poll 20s** :
défaut **5 min** (`DASHBOARD_HEARTBEAT_INTERVAL_SECONDS`). Un listener n'est PAS un service temps-réel —
la coordination flotte tourne sur des crons 2h+, donc un ping minute-par-minute ne sert qu'à saturer GDrive.

- **Local** : `<RepoRoot>/.claude/locks/dashboard-listener.heartbeat`
- **Partagé (GDrive)** : `<ROOSYNC_SHARED_PATH>/listener-heartbeats/<machine>.heartbeat`
  (`ROOSYNC_SHARED_PATH` se termine déjà par `.shared-state`)

Écriture best-effort/try-catch : une indisponibilité GDrive ne casse jamais la boucle.

**Côté coordinateur (ai-01)** : lire `<ROOSYNC_SHARED_PATH>/listener-heartbeats/*.heartbeat` et flagger
celui dont le mtime > **~2h** comme listener mort — 2h = la durée de la plupart des crons flotte. Un
listener vraiment vivant pingue toutes les 5 min, donc 2h de silence = mort certaine, jamais un faux
positif ; un seuil plus serré n'a aucun sens quand la coordination elle-même tourne sur des crons 2h+.
Seuil porté par `-StaleSeconds` (défaut 7200) de `diagnose-wake-listener.ps1`.

Diagnostic local non-élevé dispatchable : `scripts/dashboard-scheduler/diagnose-wake-listener.ps1`
(State/LastTaskResult + fraîcheur heartbeat + dernière ligne de log → append dashboard workspace).

## Ré-installation élevée = `[INTERACTIVE-ONLY]`

Ré-enregistrer la tâche (`Register-ScheduledTask -RunLevel Highest`) **exige l'élévation** : ni un
worker cron non-élevé, ni un `[WAKE-CLAUDE]` (chicken-and-egg : on ne peut pas WAKE pour réparer le
WAKE) ne peuvent le faire. À exécuter par l'utilisateur, ou par le Claude interactif (VS Code) de
chaque machine :

```powershell
pwsh -ExecutionPolicy Bypass -File scripts\dashboard-scheduler\install-dashboard-listener-schtask.ps1
```

Vérifier ensuite : `(Get-ScheduledTask Claude-DashboardListener).Triggers` (AtLogOn + AtStartup +
répétition), `.Settings.ExecutionTimeLimit = PT0S`, `.Settings.MultipleInstances = IgnoreNew`.

## Détection fleet proactive (#2928)

Sans surveiller les heartbeats eux-mêmes, un listener mort passe inaperçu 8h+ (au lieu de 2h max).
`check-all-listeners.ps1` lit tous les `*.heartbeat` partagées et poste `[FLEET-ALERT] [WARN]` dès
qu'une machine dépasse 2h. Conçu pour cron 2h, mais **il n'était enregistré sur AUCUNE machine**
(incident #2928 : ai-01 dead 8h, remarqué seulement par patrouilles manuelles po-2026/po-2024).
La **lecture multi-miroirs** et le **code de sortie** de ce check sont décrits plus bas
(« Miroirs de l'état partagé et code de sortie (#4503) ») — c'est la lecture qui décide du verdict.

Installer (identique sur chaque machine — n'importe laquelle peut détecter n'importe quel autre
listener mort via les heartbeats partagées GDrive) :

```powershell
pwsh -ExecutionPolicy Bypass -File scripts\dashboard-scheduler\install-check-all-listeners-schtask.ps1 -DryRun   # preview
pwsh -ExecutionPolicy Bypass -File scripts\dashboard-scheduler\install-check-all-listeners-schtask.ps1           # register (elevated)
```

Options de rollout (lane coordinator/user) : (1) ai-01 seul auto-monitore tout le fleet,
(2) chaque machine installe → détection distribuée redondante, (3) garder ad-hoc. L'installeur ne
décide pas — il supporte les trois selon qui l'installe.

### Miroirs de l'état partagé et code de sortie (#4503)

L'état partagé vit sur un dossier `Synchronisation` que DriveFS **duplique** : la copie d'origine et
les copies suffixées (`Synchronisation (1)`, `Synchronisation (2)`…) coexistent, et chaque siège
écrit dans le miroir que **sa** configuration désigne. Un check qui n'en lit qu'un juge la flotte
sur une fraction de l'état : depuis une copie périmée il rend « 4 of 6 machines STALE/DEAD » pour
des sièges qui publient dans l'autre miroir, et le verdict **contredit** celui d'un autre siège
deux minutes plus tard (symptôme mesuré le 01-02/11 : 6 alertes identiques en 48 h).

Le checker lit donc **toutes** les racines candidates (`<drive>/Mon Drive/Synchronisation*/RooSync/
.shared-state`) et retient, pour chaque siège, la **preuve la plus fraîche** — le timestamp ISO
embarqué dans le contenu du fichier (le `mtime` n'est qu'un repli : sa propagation DriveFS peut
être périmée dans la vue du lecteur). Chaque verdict **nomme le miroir qui l'a produit** (colonne
`Source`), ce qui permet à un lecteur de départager deux verdicts contradictoires. Diagnostic
ponctuel d'un miroir précis : `-FleetSharedRoots "<racine1>;<racine2>"` ou la variable
d'environnement `FLEET_SHARED_ROOTS` (remplace la découverte, ne s'y ajoute pas).

Le roster des sièges vient de `.claude/configs/fleet-manifest.json` (9 sièges), plus d'une liste en
dur. Un siège silencieux depuis plus de 7 jours est marqué `RETIRED` : il ne déclenche pas d'alerte
(siège sorti du périmètre, pas un listener mort — l'alerte permanente serait le bruit que #4503
combat) mais reste visible dans la sortie.

Codes de sortie :

| Code | Signification |
|---|---|
| `0` | flotte saine, et au moins un siège vérifié |
| `1` | au moins un listener **confirmé mort** (> 2 h sans publication) |
| `2` | la passe n'a **rien vérifié** (aucun heartbeat lisible dans aucun miroir) |

`RC=2` rend visible le « vert qui ne vérifie rien » pour tout planificateur. Il n'exige **aucun**
changement consommateur : `report-failed-scheduled-tasks.ps1` traite déjà `RC=2` comme un échec réel
(liste bénigne : `0`, `267009`, `267011`, `2147946720`), et son harnais verrouille cette
absence d'exclusion.

## Réponse à une alerte STALE — probe local avant tout geste (#3904)

Une alerte STALE porte sur le **heartbeat partagé**, pas sur le process : le listener peut être
vivant localement pendant que sa copie GDrive est en retard. Les deux lectures ont été mesurées le
même jour (27/09, #3904) :

| Machine | Verdict local | Verdict réel |
|---|---|---|
| ai-01 | heartbeat local frais, log continu, 0 erreur le 27/09 | **Fausse alerte** — divergence DriveFS côté partagé ; le listener n'est jamais mort |
| po-2023 | arrêt abrupt du log (BSOD `0x116` VIDEO_TDR), relance schtask au reboot | **Vraie alerte** — le process était mort |

**Ordre non négociable :**

1. Sur la machine visée, `diagnose-wake-listener.ps1` (non élevé, dispatchable) — il tranche entre
   vivant et mort local en une minute.
2. Vivant local → **ne PAS relancer** : c'est le partagé qui ment. Relancer un listener sain casse
   un listener sain.
3. Mort local → geste du zombie watchdog (`Stop-ScheduledTask` + `Start-ScheduledTask`, non élevé) ;
   réinstallation élevée seulement si la tâche elle-même est cassée.

Variante montage : DriveFS déconnecté (jeton révoqué, web2 29/09 — #3151) → plus de `G:` du tout :
ni lecture ni publication de heartbeat possibles, le fix est la reconnexion du lecteur, jamais le
listener.

Deux pièges de lecture : `LastTaskResult=0x800710E0` (« operator refused ») est le refus **normal**
d'un re-trigger quand une instance vit déjà (`MultipleInstances=IgnoreNew`) — pas une panne ; et le
log listener stampe l'heure **locale avec un suffixe Z** (#3686) — jamais comparable aux timestamps
UTC.

## Watchdog zombie (#3687)

La détection fleet **alerte** mais n'agit pas. Or la classe de défaillance observée sur po-2026 le
15-16/09 (#3686) rend l'auto-guérison structurellement impossible : la chaîne wrapper/listener meurt
silencieusement, Task Scheduler garde `State=Running` **sans process vivant**, et
`MultipleInstances=IgnoreNew` refuse chaque re-trigger 15-min (`LastTaskResult=0x800710E0`
« operator refused »). Heartbeat gelé 36h, réparation seulement par intervention locale ~26h après
la mort — pendant que la machine restait ONLINE et les crons vivants.

`listener-zombie-watchdog.ps1` (cron 15 min via `Claude-ListenerZombieWatchdog`, par machine) ferme
la classe avec le geste exact appliqué à la main le 16/09 06:22Z : `Stop-ScheduledTask` (purge
zombie) + `Start-ScheduledTask`, non-élevé.

**Détection = ET logique des trois signaux, jamais un seul :**

1. tâche existe ET `State=Running` ;
2. **aucun process wrapper vivant** — détecté par le **mutex kernel** `Global\RooSync-DashboardListener-Wrapper`
   (probe `WaitOne(0)`) : un process vivant tient le mutex, le kernel le libère à sa mort. Le
   balayage par ligne de commande est imprécis (CommandLine null sous Task Scheduler — mesuré po-2026
   16/09 : le wrapper lancé par schtask n'expose PAS sa ligne de commande, seul le mutex prouve la vie) ;
3. heartbeat **stale > 900 s** — mtime du fichier uniquement (local d'abord, partagé GDrive en
   fallback). JAMAIS les lignes de log : elles stampent l'heure **locale avec un suffixe Z** (piège
   documenté #3686).

Conservateur par construction : un process vivant OU un heartbeat frais → verdict HEALTHY, aucune
action. Tâche absente (NOT_INSTALLED) ou stopped → pas la classe zombie, pas d'action. Cold-boot :
`LastRunTime` < 300 s → verdict STARTING, aucune action (fenêtre de grâce anti-course — la tâche
listener vient d'être lancée par son trigger AtLogOn/AtStartup et n'a pas encore pris son mutex).

**Forensique avant restart** (demande 2 de #3686) : `LastTaskResult` + tail 30 lignes du log
listener capturés dans `outputs/scheduling/logs/zombie-watchdog-forensics-<ts>Z.txt` avant tout
Stop/Start.

```powershell
pwsh -ExecutionPolicy Bypass -File scripts\dashboard-scheduler\install-listener-zombie-watchdog-schtask.ps1 -DryRun   # preview
pwsh -ExecutionPolicy Bypass -File scripts\dashboard-scheduler\install-listener-zombie-watchdog-schtask.ps1           # register (elevated)
```

Le mutex du wrapper existe depuis #3277 (garde single-instance) — le watchdog le réutilise comme
signal de vie kernel-side, sans modification du listener. À installer sur chaque machine déployée
en pwsh-direct (#3656) ; la registration est élevée `[INTERACTIVE-ONLY]`, le remediation runtime
ne l'est pas.

---

**Référence technique :** `dashboard-listener.ps1`, `dashboard-listener-wrapper.ps1`,
`install-dashboard-listener-schtask.ps1`, `diagnose-wake-listener.ps1`, `check-all-listeners.ps1`,
`install-check-all-listeners-schtask.ps1`, `listener-zombie-watchdog.ps1`,
`install-listener-zombie-watchdog-schtask.ps1` (tous dans `scripts/dashboard-scheduler/`).

---

> Passages retirés de `.claude/rules/wake-claude-routing.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

---
**Architecture, durabilité #2431, liveness, installation élevée, détection fleet #2928 :**
[`docs/harness/reference/wake-claude-listener.md`](../../docs/harness/reference/wake-claude-listener.md)

---

> Passages retirés de `.claude/rules/wake-claude-routing.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

  l'utilisateur, ou le Claude interactif de la machine concernée.
- **Un listener vivant pingue son heartbeat toutes les 5 min.** Seuil de mort côté coordinateur =
  **2 h** de silence. Ne pas resserrer : la coordination flotte tourne sur des crons 2 h+, un seuil
  plus court ne produirait que du bruit.

---

> Passages retirés de `.claude/rules/wake-claude-routing.md` le 2026-12-01 (rx#5039, passe 3), conservés ici verbatim : récits, mesures et explications. La règle en vigueur est le fichier de règle.

Une machine réveille l'agent Claude d'une autre en postant un tag sur le dashboard `workspace`
partagé (GDrive). Chaque machine fait tourner un **listener** qui spawn `claude -p` quand un tag la cible.

**Toute modification des fonctions de routing est hors-scope.** La cause des réveils manqués n'a
jamais été le routing — elle était mécanique (tâche tuée à 72 h, heartbeat menteur), corrigée par #2431.

