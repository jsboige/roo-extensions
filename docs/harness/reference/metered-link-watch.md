# Metered-link watch — livraison de l'ALERT et contrat d'état

**Organe :** `scripts/monitoring/metered-link-watch.ps1` (rx#4370), classification partagée `link-qualification.ps1` (rx#4375), installateur `install-metered-link-watch-schtask.ps1` (rx#4927). Second canal d'alerte et contrat d'état : rx#5546, d'après le relevé du 19/12 de `myia-po-2027:Maintenance` sur [Maintenance#180](https://github.com/jsboige/Maintenance/issues/180). Source nommée dans l'alerte : rx#5766 ([roo-extensions#5766](https://github.com/jsboige/roo-extensions/issues/5766), d'après [Maintenance#695](https://github.com/jsboige/Maintenance/issues/695) et [#696](https://github.com/jsboige/Maintenance/issues/696)).

## Ce que fait la sonde

Toutes les 15 minutes (tâche utilisateur `RooMeteredLinkWatch`), sous Windows PowerShell 5.1 : elle lit le profil Internet (coût Windows, nom du profil, drapeaux) et les **compteurs bruts de l'adaptateur** qui porte ce profil, puis les compare à l'échantillon précédent gardé dans le fichier d'état.

- Verdict `ALERT` quand le lien est facturé, que le volume depuis l'échantillon précédent atteint `-ThresholdMB` (500 par défaut) et que `-CooldownMinutes` (60 par défaut) sont écoulés depuis la dernière alerte livrée. `COOLDOWN` dans la fenêtre, `QUIET` sans volume, `BASELINE` au premier échantillon, après un changement d'adaptateur, une remise à zéro des compteurs ou des compteurs illisibles.
- Code de sortie : 3 sur `ALERT`, 0 sinon, 2 si l'API WinRT du coût est absente (pwsh 7).
- Sur `ALERT`, elle lit la **source du volume** sur la même fenêtre et la nomme dans l'alerte (cf. [La source nommée dans l'ALERT](#la-source-nommée-dans-lalert-rx5766)).
- `-NoAlert` mesure et affiche le verdict sans rien poster.

## Un ALERT, deux canaux indépendants

1. **`[WARN]` sur le dashboard `global`** — `rsm-dashboard-append.mjs`, id `<machine>:metered-watch:<yyyyMMddTHHmm UTC>`, workspace auteur `roo-extensions` (depuis rx#4370).
2. **Message RooSync `HIGH` au siège Maintenance du poste** — `send-roosync-message.mjs`, de `<machine>:roo-extensions` à `<machine>:Maintenance`, sujet `metered-link ALERT: …`, corps identique au `[WARN]`, tags `metered-link,alert` (depuis rx#5546).

**Pourquoi le second canal.** Le 19/12 sur po-2027, la sonde a posté deux alertes (`LastAlertEpoch` 20:47:13Z et 22:02:04Z). Au relevé de la lane Maintenance, celle de 20:47:13Z était déjà la 7e entrée en partant de la fin du `global` — six messages postés en moins de 15 minutes ; une lecture à `intercomLimit` 4 ou 5 ne la montre pas, et un `census` ne voit que les messages archivés. L'alerte était écrite, personne ne la voyait. Le message RooSync, lui, arrive dans la boîte du siège visé : `matchesRecipient` ne livre `machine:workspace` qu'à ce workspace, et `MessageManager.sendMessage` autorise l'envoi d'un workspace à l'autre d'une même machine (seul même machine + même workspace est refusé).

**Indépendance.** L'échec d'un canal n'arrête pas l'autre. `LastAlertEpoch` avance dès qu'un canal a rendu 0 (l'alerte est partie) ; si les deux échouent, il reste inchangé et chaque échec est écrit sur la sortie avec son code.

## La source nommée dans l'ALERT (rx#5766)

**Pourquoi.** Sur `myia-po-2027`, trois rafales en 24 h sur le même lien facturé (miroir Drive 2 975,5 Mio, mise à jour Ollama 2 011,7 Mio, build Lean dans la VM WSL 1 682,8 Mio) ont produit la même phrase « Raw adapter counters: WSL, Docker and CI-runner traffic included ». Elle était vraie et inerte : le lecteur ne pouvait pas dire si le volume venait d'une application Windows ou d'une VM. L'alerte nomme désormais une **source mesurée au moment de l'alerte**, sur la fenêtre de l'alerte elle-même (échantillon précédent → échantillon courant).

**Instrument.** Trois lectures, sous Windows PowerShell 5.1, sur le profil Internet (10 à 500 ms mesurés sur ai-01 le 25/12) :

- `GetNetworkUsageAsync(start, end, Total, …)` : le **total du profil** sur la fenêtre. Granularité `Total`, une ligne quelle que soit la longueur de la fenêtre (égale aux sommes par minute et par heure, mesuré sur ai-01 sur 3, 12 et 62 minutes). **C'est lui qui voit la VM** : le trafic NATé dans une VM est dans le total.
- `GetAttributedNetworkUsageAsync(start, end, …)` : l'**attribution par application**. **Elle ne voit pas la VM** : 28,5 Mio attribués contre 1 734 Mio comptés sur la fenêtre du build Lean (Maintenance#696). Un programme Win32 n'a pas de nom, seulement le chemin de son exécutable (`AttributionId`) ; l'alerte en garde le nom de fichier sans `.exe` (`googledrivefs`, `node`, `gh`, `code`) ; une application empaquetée garde son nom Windows, un service système le dernier segment de son identifiant (`System\SMB` → `SMB`). Deux lignes du même programme (deux versions) sont fusionnées.
- Les **processus hôtes de VM** en cours (`Get-Process`, motif `-VmProcessPattern`, défaut `^(vmmem.*|wsl-pro)$`) : `vmmemWSL` sur ai-01, `vmmem` / `wsl-pro` d'après Maintenance#696.

**Règle de décision** (`Get-WatchTrafficSource`, dans l'ordre). L'écart est le total du profil moins la somme attribuée aux applications.

| Verdict | Condition | Source écrite dans l'alerte |
|---|---|---|
| `VM` | écart ≥ 50 % du total du profil **et** un processus hôte de VM tourne | `VM (vmmemWSL pid 2172) -- 1706 MB of the 1734 MB Windows counted in this window belongs to no Windows application (98 %); top Windows application: node 10 MB` |
| `UNATTRIBUTED` | écart ≥ 50 %, aucun processus hôte de VM | `1706 MB of the 1734 MB Windows counted in this window belongs to no Windows application and no VM host process is running; top Windows application: node 10 MB` |
| `APP` | écart < 50 % : la plus grande application est nommée | `Windows application googledrivefs -- 2978 MB of the 2980 MB Windows counted in this window; 2 MB belongs to no application (0 %)` |
| `UNMEASURED` | Windows a compté moins de 50 % du volume de l'adaptateur, ou son API d'usage n'a pas répondu | `not attributable this run -- Windows counted only 0 MB of the 1780 MB measured on the adapter in this window; VM host process running: vmmemWSL pid 2172` |

Le seuil de 50 % sépare les deux formes mesurées sur po-2027 : 98 % pendant le build Lean, sous 1 % pendant les rafales Drive et Ollama. Les deux seuils sont des constantes du script (`$script:MeteredVmShareThreshold`, `$script:MeteredUsageCoverageThreshold`) ; seul le motif de processus VM est un paramètre de la ligne de commande.

**Alerte complète** — les deux canaux portent le même texte, le sujet RooSync est inchangé :

```
[WARN] Metered link: myia-po-2027 pulled 1780 MB in 15 min over 'Jesse hotspot' (adapter Wi-Fi, Windows cost Fixed). Source: VM (vmmemWSL pid 2172) -- 1706 MB of the 1734 MB Windows counted in this window belongs to no Windows application (98 %); top Windows application: node 10 MB. Pause CI runners, indexing and syncs while on this link.
```

**Limites d'attribution** — à lire avant de conclure depuis une alerte :

- **L'écart borne la part VM, il ne la mesure pas.** Tout ce que Windows compte sans l'attribuer à une application est dans l'écart : le trafic NATé dans une VM, mais aussi des services système, ou une VM dont le processus hôte ne correspond pas au motif. Réciproquement, le trafic de Docker Desktop **est** attribué (`com.docker.backend` est un processus hôte) : une rafale Docker se lit `APP`, pas `VM`.
- **L'alerte ne dit pas ce qui, dans la VM, a tiré** (`lake`, `elan`, `git`…) : la lane Maintenance l'établit par les horodatages de fichiers et le journal systemd (méthode de Maintenance#696).
- **Un siège dont le profil Internet est un vSwitch Hyper-V** (ai-01 : `vEthernet (MyIA-AI-Gigabit )`) n'a pas d'usage enregistré par Windows sur ce profil : les deux appels rendent 0 alors que l'adaptateur porte des gigaoctets, et les données vivent sur le profil de la carte physique (`Ethernet 2`). L'alerte y dit `UNMEASURED` (mesuré le 25/12 : 0 comptés sur 1 780 MB). Aucun repli vers un autre profil n'est fait : il nommerait un profil sur une conjecture.
- **Les nombres sont une lecture à l'instant de l'alerte.** SRUM continue d'alimenter des seaux récents pendant la lecture (complément de mesure du 25/12 sur Maintenance#696) : un `UNMEASURED` « counted only X of Y » peut être une lecture trop tôt ; relire avant de conclure. La granularité par minute n'est plus disponible au-delà d'environ 1 h 30 avant la lecture (même source) ; l'alerte n'utilise que `Total`.
- **Une sonde en échec ne coûte jamais l'alerte.** Chaque appel est borné à 10 secondes, une exception est capturée et se lit `UNMEASURED` avec sa raison ; les deux canaux partent dans tous les cas.

Le fichier d'état ne change pas (le contrat de lecture du tick Maintenance est inchangé), pas plus que la classification du lien, le `COOLDOWN` et les deux canaux de livraison.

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
