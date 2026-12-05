# Wake-Claude — Listener, durabilité et observabilité

**Déporté de** `.claude/rules/wake-claude-routing.md` (v1.1.0) le 2026-08-05.
**Issues :** #2431 (durabilité + observabilité) · #2186 (routing vérifié-correct) · #2928 (détection fleet) · #2561 (choix du modèle) · #3686/#3687 (zombie watchdog) · #3904 (réponse aux alertes STALE)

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

### Worker completion and detector responsiveness (#2245)

The listener runs the spawn script in a background PowerShell job and drains its
output on each loop tick. The global ceiling remains **one worker**, not one per
workspace: this change does not increase model concurrency. Polling (20 seconds),
debounce (10 seconds), routing and heartbeat cadence are unchanged.

The dashboard's unacknowledged messages remain the durable queue. The in-memory
`pending` map only coalesces workspace notifications; completion schedules a fresh
read, including when no new dashboard message arrived. Cooldown delays admission
without discarding that pending read.

A job launch is not completion. Only a completed job carrying the spawn script's
exit code can release the in-memory slot; exit 0 acknowledges the FIFO head,
whereas skip, failure and timeout leave it unacknowledged. A failed/stopped job or
missing exit marker retains exclusion and logs an unknown-completion error.
Graceful shutdown waits before releasing the listener mutex. Forced termination
and restart while a native child survives are **not validated by this patch**;
the existing spawn lock is age-based, not a proof of child liveness. Deployment
must not be described as proving restart-safe exclusion without that separate test.

Tests: `tests/Pester/dashboard-listener.Async.Tests.ps1` extracts the production
functions and uses a fake blocked worker, without starting an LLM. This change
still launches a new `claude -p`; delivery into an existing session and adaptive
round admission are separate work.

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

