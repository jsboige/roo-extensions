# Le pipeline du feeder Vibe

**Version :** 1.0.0 · **MAJ :** 2026-12-06 · **Portée :** scripts de planification de la chaîne feeder Vibe

> Provenance : page produite par un tir Copilot borné (43,08 crédits, 06/12), vérifiée affirmation par affirmation contre les scripts de `scripts/scheduling/` avant livraison.

## Vue d'ensemble

La chaîne compte cinq étapes.

1. **Planificateur.** Une tâche planifiée lance un VBS caché (`Vibe-Feeder.vbs`, appel `sh.Run(..., 0, True)`).
2. **Feeder.** `vibe-feeder.ps1` lit la file, prépare un worktree et lance un worker détaché (`Start-Process`, fonction principale du script).
3. **File de travail.** Le feeder lit `feeder-queue.json` (paramètre `QueuePath`) et en retire le grain posté (`vibe-feeder.ps1`, `Write-Queue`).
4. **Worker.** `start-vibe-worker.ps1` prend un lock, puis exécute `HarnessCommand` via `pwsh -NoProfile -Command`.
5. **Pilote.** `vibe-acp-driver.py` pilote `vibe-acp.exe` : `initialize`, `session/new`, `session/prompt`, rapport (docstring du module).

## Le planificateur

- Le lanceur `Vibe-Feeder.vbs` appelle `powershell.exe -ExecutionPolicy Bypass -File` sur `vibe-feeder.ps1` avec `-PostVisibility -MaxParallel 1`.
- Il crée l'objet `WScript.Shell` et appelle `Run(cmd, 0, True)` : le `0` est `SW_HIDE`, la fenêtre est cachée (`Vibe-Feeder.vbs`, commentaire « Principe »).
- Le VBS attend la fin de la commande (`True`) et renvoie son code par `WScript.Quit rc`.
- Le feeder reçoit donc `-PostVisibility` (commutateur) et `-MaxParallel 1`.
- Le fichier se déclare généré : « NE PAS EDITER A LA MAIN » (`Vibe-Feeder.vbs`).
- `setup-vibe-scheduler.ps1` installe la tâche du worker, pas celle du feeder. Son `-TaskName` par défaut est `Vibe-Worker`.
- Il génère aussi un VBS caché, lancé par `wscript.exe //B //Nologo` (fonction `Install-Task`).
- Actions : `install`, `remove`, `list`, `test` (paramètre `Action`, défaut `list`).

| Paramètre (`setup-vibe-scheduler.ps1`) | Défaut | Effet |
|---|---|---|
| `IntervalHours` | `1` | Intervalle de répétition en heures. |
| `IntervalMinutes` | `0` | Prime sur `IntervalHours` quand `> 0`. |
| `StaggerMinutes` | `0` | Décale le premier tir. |
| `TimeoutMinutes` | `120` | Limite d'exécution de la tâche (`-ExecutionTimeLimit`). |
| `LauncherDir` | `C:\ProgramData\claude-hidden-launchers` | Dossier des VBS générés. |
| `Force` | absent | Autorise le remplacement d'une tâche étrangère. |

- La tâche est enregistrée avec `-MultipleInstances IgnoreNew` (`Install-Task`).

## Le feeder

- Paramètres de `vibe-feeder.ps1` :

| Paramètre | Défaut | Effet |
|---|---|---|
| `MaxParallel` | `1` | Nombre de workers vivants admis. |
| `QueuePath` | `''` | Vide : `outputs\vibe\feeder-queue.json` sous la racine du dépôt. |
| `TimeoutSec` | `150` | Délai du post stdio. |
| `RuntimeDir` | `D:\dev\CoursIA-vibe-runtime` | Clone de runtime dont partent les worktrees. |
| `CooldownAfterN` | `2` | Relances sans progrès avant la sortie de rotation. |
| `CooldownHours` | `24` | Durée de la sortie de rotation. |
| `MinFreeGiB` | `400` | Libre minimal avant toute création d'arbre. |
| `MaxGrainTrees` | `40` | Plafond d'arbres de grain présents, PR non fusionnée, créés depuis `MaxGrainTreesFrom`. Sous `1` : plafond éteint. |
| `MaxGrainTreesFrom` | `'2026-12-29'` | Date de référence du plafond, écrite en dur (`yyyy-MM-dd`). |
| `DryRun` | absent | Prépare le grain et affiche le payload sans poster. |

- **Lecture de la file.** `Read-Queue` lit `QueuePath`. Absente : log `queue absente` (niveau `WARN`). Illisible : log `queue illisible` (niveau `ERROR`).
- **Publication.** `Write-Queue` écrit un fichier temporaire `.queue-*.tmp` puis appelle `[IO.File]::Replace`.
- **Refus de publier.** Si la file a changé depuis la lecture, il lève `QUEUE_CHANGED` au lieu d'écraser l'autre écrivain (`Write-Queue`). Le refus rétrécit la course sans la fermer : la fenêtre entre la comparaison et le `Replace` reste ouverte, « closing it needs a lock, not taken here » (`Write-Queue`).
- **Cooldown.** L'état est `outputs\vibe\feeder-cooldown.json` (`Read-CooldownState`, `Write-CooldownState`).
- **Cooldown défaillant.** Un état absent ou cassé ne bloque pas le dispatch : « Fail-open » (`Read-CooldownState`).
- **Cooldown armé.** Quand `dispatches` atteint `CooldownAfterN`, `cooldownUntil` vaut maintenant plus `CooldownHours`.
- **Worktree.** `Prepare-Worktree` exécute `git -C $runtimeDir worktree add` avec `-b $branch $base`, ou rattache une branche existante.
- **Gardes de refus du worktree :**
  - champ `worktree` vide : refus avant tout git ;
  - `RuntimeDir` absent : log `runtime absent` ;
  - `Test-DiskRoom` rend `low` si le libre est inférieur à `MinFreeGiB`, `blind` s'il est illisible ;
  - `Resolve-GrainBranch` peut refuser une branche survivante ;
  - `git worktree add` en échec : log `worktree add echoue`.
- **Arbre clairsemé.** `Set-GrainSparse` restreint le cône ; un repli sur l'arbre complet repasse par la garde d'espace (`Confirm-GrainTargets`).
- **Jetons de log émis :**
  - `NOOP:` (workers vivants, run en vol, garde d'espace, aucun grain passable, plafond de stock atteint) ;
  - `plafond de stock — N/40 arbre(s) de grain …` (census de chaque tick), `plafond de stock : N arbre(s) de grain compte(s) par etat — …` et `plafond de stock : N grain(s) fusionne(s) encore present(s) …` (au plafond, une fois par tick) ;
  - `SKIP <id>:` (cooldown actif, `baseSha` périmé, worktree non préparable) ;
  - `EVICT <id>:` et `COOLDOWN <id>:` ;
  - `worktree cree:`, `worktree deja present:`, `worktree rattache (branche existante):` ;
  - `worker local DETACHE lance sur grain` ;
  - `file mise a jour:` et `QUEUE_CHANGED:` ;
  - `[VIBE-DISPATCH] poste:` quand `-PostVisibility` est présent.
- **Codes de sortie.** `exit 0` pour les NOOP et après le budget de dispatch atteint. `exit 1` si la garde d'espace est aveugle, si le spawn échoue, ou si la file relue est illisible.

### Plafond des arbres de grain (#5541)

- **Ce qui compte.** Le helper `vibe-grain-ceiling.ps1` (dot-sourcé par le feeder) lit le registre des grains, `outputs\vibe\landing-ledger.json`, tenu par `vibe_landing.py`. Un grain compte si son worktree existe sur le disque, si son état n'est pas `MERGED`, et si sa date de création effective — la plus récente de la création du répertoire et de `dispatched` — est postérieure ou égale à `MaxGrainTreesFrom` (`Get-GrainTreeCensus`). Les arbres plus anciens que cette date relèvent de #5400, pas de ce plafond. Un arbre **présent mais sans date lisible** compte quand même : le perdre de vue serait pire que le compter.
- **Au plafond.** `Test-GrainTreeCeiling` passe avant tout `git worktree add`, juste après `Test-DiskRoom` : **aucun arbre n'est créé**. Le tick ne s'arrête pas pour autant : un grain dont l'arbre **existe déjà** n'a rien à créer et continue (c'est ainsi que le stock baisse quand sa PR part) ; un grain **sans** arbre est ajourné *avant* sa garde d'atterrissage, il reste en file. Le census est refait à chaque appel : un arbre créé plus tôt dans le même tick compte. Un grain déjà lancé va à son terme. Le feeder ne retire jamais rien ; la garde d'espace (`MinFreeGiB`) est inchangée.
- **Ce qui remplit le plafond.** Au plafond, le journal donne le compte **par état** (`CHECKPOINT=14, HELD=11, NOOP=4`) : la liste des fusionnés ne compte pas au plafond, les retirer ne fait pas baisser le nombre. C'est cette ligne qui dit à l'opérateur où agir.
- **Liste des fusionnés.** Un grain `MERGED` dont l'arbre existe ne compte pas ; au plafond, le journal le nomme, recyclable avec preuve, le plus ancien d'abord.
- **Registre.** Absent : aucun grain enregistré, compte nul. Présent mais illisible : plafond « aveugle », `exit 1`, aucune création tant qu'il ne se relit pas. Helper introuvable : `exit 1` avant tout dispatch.
- **Preuves.** `scripts/testing/unit/vibe-feeder-grain-ceiling.Tests.ps1` (census, plafond atteint / un sous le plafond, registre aveugle, compte par état, date illisible, câblage) et `scripts/testing/harness/test-vibe-feeder-grain-ceiling.ps1` (feeder réel en étage : au plafond rien n'est créé, un sous le plafond l'arbre part, plafond atteint en cours de tick, et au plafond un grain dont l'arbre existe part tandis qu'un grain sans arbre reste en file).

## Le worker

- Le lock est `vibe-worker.lock`, dans le dossier de logs. Avec un payload portant `worktree:`, il devient `vibe-worker-<leaf>.lock` (`start-vibe-worker.ps1`, `$LockName`).
- `Open-WorkerLock` ouvre avec `FileMode CreateNew` et `FileShare None`. Le corps du lock est du JSON `pid`, `startedAt`, `machine`.
- Si la lecture du lock réussit, il est périmé : suppression et un seul nouvel essai. Si elle échoue, un worker vivant le détient.
- **`exit 75`** : un autre worker tient le lock, le worker sort sans consommer le dispatch. Le message est `[SKIP] Another vibe worker holds the lock` ; le listener n'avance pas `lastAck` sur 75.
- Le lock est relâché et supprimé dans le `finally` de l'exécution.
- **Profil manquant.** Si `ConfigPath` est fourni mais introuvable : `ConfigPath not found`, niveau `ERROR`, `exit 1`.
- **Commande absente.** Sans `HarnessCommand` ni profil qui la porte : `HarnessCommand is required`, `exit 1`.
- Le heartbeat est écrit sur ces sorties (`Write-WorkerHeartbeat -LogPrefix 'Heartbeat'`).
- **Fichier de payload illisible.** `-MessagePayloadFile` passé mais illisible : repli sur le verrou global, `WARN` (`payload WAKE illisible`).
- **Fichier de queue.** Le worker n'a pas de fichier de queue de type `feeder-queue.json`. Son picker n'agit que si le profil définit `queue` avec `repo` et `label`. Sinon `Invoke-IdleQueuePick` rend `$false` et le tick reste un no-op : `[SKIP] no WAKE payload pending - scheduled tick is a no-op (exit 0)`.
- **Picker.** Plafond par défaut `$maxPerDay = 4` (`maxIdleRunsPerDay`) ; état dans `vibe-queue-<workspace>.json`.
- **Exécution.** Chaque itération lance `pwsh -NoProfile -Command $HarnessCommand`. Un code non nul donne `HarnessCommand exited with code` et `exit 1`. `MaxIterations` vaut `1` par défaut.
- Le payload `-MessagePayloadFile` est injecté dans `VIBE_WAKE_PAYLOAD`.

## Le pilote

- `vibe-acp-driver.py` lance `vibe-acp.exe` (`subprocess.Popen([exe], ...)`) avec `cwd=session_cwd`.
- Arguments : `--exe`, `--cwd` (requis), `--prompt`, `--prompt-file`, `--wake`, `--timeout`, `--dry-run`.
- Le prompt vient de `--prompt`, `--prompt-file`, ou de `VIBE_WAKE_PAYLOAD` avec `--wake` (clés JSON `content` ou `prompt`).
- Budget du prompt : `--timeout`, défaut `DEFAULT_TIMEOUT = 300`.
- Délai de `initialize` : `recv_response(1, 120)`. Délai de `session/new` : `recv_response(2, 90)`.
- Il renvoie les codes suivants :
  - `0` `PROMPT_OK` ;
  - `2` `INITIALIZE_FAILED` ;
  - `3` `SESSION_NEW_FAILED` ;
  - `4` `PROMPT_ERROR` ;
  - `5` `PROMPT_TIMEOUT` ;
  - `6` arguments invalides ou exécutable introuvable ;
  - `7` `AGENT_EXITED` (présent dans `main`, absent de la liste de la docstring).
- Sur succès il imprime `PROMPT_OK elapsed=... stop=... tokens_in=... tokens_out=... cost=...`, puis `answer:`.

## La file de travail

- C'est un objet JSON avec `_comment` et `grains`, pas un tableau (`vibe-feeder.ps1`, `Write-Queue`, `$outObj`).
- Emplacement par défaut : `outputs\vibe\feeder-queue.json` (`vibe-feeder.ps1`, `QueuePath` ; `refresh-vibe-queue.py`, `DEFAULT_QUEUE`).
- Le feeder lit pour chaque grain : `id`, `worktree`, `branch`, `baseSha`, `payload`, et `wtHead` s'il existe.
- Le bloc `targetPath` du `payload` fournit les cibles (`Get-GrainTargetPaths`, `Get-GrainFingerprint`).
- Constantes de l'organe (`refresh-vibe-queue.py`) :
  - `FLOOR = 10` : « confirmed findings per grain » ;
  - `MAX_FILES = 15` : « files per PR », plafond anti-composite.
- Quand la file est vide ou intégralement SKIP, le feeder appelle l'organe `refresh-vibe-queue.py --queue` (`Invoke-QueueRefresh`), un appel au plus par tick.

## Pièges que le code documente lui-même

- Descendre `IntervalMinutes` sous le budget du driver n'augmente pas les runs : « les tirs excedentaires sont absorbes en silence » (`setup-vibe-scheduler.ps1`, `.PARAMETER IntervalMinutes`).
- Un `-TaskName` étranger est refusé : « existe deja et n'a pas ete posee par ce script », sauf `-Force` (`setup-vibe-scheduler.ps1`, `$VibeTaskMarker`).
- Un `worktree` vide laisserait git dériver le chemin : « refus avant tout git » (`vibe-feeder.ps1`, `Prepare-Worktree`).
- Libre illisible : « garde aveugle = tick arrete » (`vibe-feeder.ps1`, `MinFreeGiB`, `Test-DiskRoom`, `exit 1`).
- Un état de queue illisible du worker est refusé : « tirage REFUSE (fail-closed) » (`start-vibe-worker.ps1`, `Get-QueueState`).
- Une file réécrite par un autre écrivain avant la comparaison est refusée (`QUEUE_CHANGED`) ; entre la comparaison et le `Replace`, rien ne l'empêche : « closing it needs a lock, not taken here » (`vibe-feeder.ps1`, `Write-Queue`).
