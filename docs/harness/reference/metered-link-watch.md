# Metered-link watch — livraison de l'ALERT et contrat d'état

**Organe :** `scripts/monitoring/metered-link-watch.ps1` (rx#4370), classification partagée `link-qualification.ps1` (rx#4375), installateur `install-metered-link-watch-schtask.ps1` (rx#4927). Second canal d'alerte et contrat d'état : rx#5546, d'après le relevé du 19/12 de `myia-po-2027:Maintenance` sur [Maintenance#180](https://github.com/jsboige/Maintenance/issues/180).

## Ce que fait la sonde

Toutes les 15 minutes (tâche utilisateur `RooMeteredLinkWatch`), sous Windows PowerShell 5.1 : elle lit le profil Internet (coût Windows, nom du profil, drapeaux) et les **compteurs bruts de l'adaptateur** qui porte ce profil, puis les compare à l'échantillon précédent gardé dans le fichier d'état.

- Verdict `ALERT` quand le lien est facturé, que le volume depuis l'échantillon précédent atteint `-ThresholdMB` (500 par défaut) et que `-CooldownMinutes` (60 par défaut) sont écoulés depuis la dernière alerte livrée. `COOLDOWN` dans la fenêtre, `QUIET` sans volume, `BASELINE` au premier échantillon, après un changement d'adaptateur, une remise à zéro des compteurs ou des compteurs illisibles.
- Code de sortie : 3 sur `ALERT`, 0 sinon, 2 si l'API WinRT du coût est absente (pwsh 7).
- `-NoAlert` mesure et affiche le verdict sans rien poster.

## Un ALERT, deux canaux indépendants

1. **`[WARN]` sur le dashboard `global`** — `rsm-dashboard-append.mjs`, id `<machine>:metered-watch:<yyyyMMddTHHmm UTC>`, workspace auteur `roo-extensions` (depuis rx#4370).
2. **Message RooSync `HIGH` au siège Maintenance du poste** — `send-roosync-message.mjs`, de `<machine>:roo-extensions` à `<machine>:Maintenance`, sujet `metered-link ALERT: …`, corps identique au `[WARN]`, tags `metered-link,alert` (depuis rx#5546).

**Pourquoi le second canal.** Le 19/12 sur po-2027, la sonde a posté deux alertes (`LastAlertEpoch` 20:47:13Z et 22:02:04Z). Au relevé de la lane Maintenance, celle de 20:47:13Z était déjà la 7e entrée en partant de la fin du `global` — six messages postés en moins de 15 minutes ; une lecture à `intercomLimit` 4 ou 5 ne la montre pas, et un `census` ne voit que les messages archivés. L'alerte était écrite, personne ne la voyait. Le message RooSync, lui, arrive dans la boîte du siège visé : `matchesRecipient` ne livre `machine:workspace` qu'à ce workspace, et `MessageManager.sendMessage` autorise l'envoi d'un workspace à l'autre d'une même machine (seul même machine + même workspace est refusé).

**Indépendance.** L'échec d'un canal n'arrête pas l'autre. `LastAlertEpoch` avance dès qu'un canal a rendu 0 (l'alerte est partie) ; si les deux échouent, il reste inchangé et chaque échec est écrit sur la sortie avec son code.

## Fichier d'état — contrat de lecture

C'est l'état que lit le tick Maintenance (point 2 de la décision du 27/11 sur Maintenance#180).

- **Chemin :** `%LOCALAPPDATA%\roo-extensions\metered-link-watch.json` par défaut ; `-StatePath` le remplace. JSON, UTF-8 sans BOM, un objet.
- **Écrit** à la fin de chaque passe qui a obtenu un échantillon — `QUIET` et `BASELINE` comprises. Fichier absent ou illisible : « pas encore d'échantillon », la passe suivante sert de base.
- **Champs** (noms et sens stables ; de nouveaux champs peuvent s'ajouter) :

| Champ | Sens |
|---|---|
| `Epoch` | secondes Unix (UTC) de l'échantillon |
| `AdapterId` | identité de l'adaptateur suivi ; deux échantillons ne se comparent que si ce champ est identique |
| `Adapter` | nom de l'adaptateur rendu par Windows (`Wi-Fi`, `Ethernet 3`…) |
| `AdapterDescription` | description Windows de l'adaptateur |
| `Profile` | nom du profil Internet (le SSID en Wi-Fi) |
| `CostType` | coût Windows : `Fixed`, `Variable`, `Unrestricted`, `Unknown` |
| `Roaming`, `ApproachingLimit`, `OverLimit` | drapeaux de qualification Windows |
| `CountersAvailable` | `false` : compteurs illisibles à cette passe — `RxBytes` et `TxBytes` valent 0 et **ne sont pas une mesure** |
| `RxBytes`, `TxBytes` | compteurs bruts, cumulés depuis le démarrage de l'adaptateur ; remis à zéro au reboot ou à la reconnexion (la passe est alors `BASELINE`, delta 0) |
| `LastAlertEpoch` | secondes Unix du dernier `ALERT` **livré** (au moins un canal à 0) ; `null` tant qu'aucune alerte n'a été livrée |

Trois lectures à ne pas confondre :

- un `LastAlertEpoch` récent dit « une alerte est partie à cet instant » ; il ne dit pas que le volume a cessé ;
- un `LastAlertEpoch` ancien dit qu'aucun `ALERT` n'a été livré depuis — pas que le lien est calme : un volume sous le seuil ou un lien non facturé n'écrivent rien ;
- un `Epoch` ancien dit que la sonde n'échantillonne plus (pas de profil Internet, tâche arrêtée, moteur erroné) — ce n'est pas un lien calme non plus.

## Épingle de déploiement

La Maintenance déploie la sonde **sur épingle** (décision du 27/11, Maintenance#180) : commit `roo-extensions` figé et sha256 des fichiers consignés, copie stagée depuis cette épingle, contrôle de dérive. Fichiers à épingler pour que la sonde tourne : `metered-link-watch.ps1` et `link-qualification.ps1` (chargé par la sonde) ; `install-metered-link-watch-schtask.ps1` et `metered-link-watch-task.lib.ps1` si la tâche est installée depuis l'épingle. Le commit et les sha256 retenus se communiquent sur Maintenance#180 — ils ne vivent pas dans ce document, qui serait faux à la prochaine correction.
