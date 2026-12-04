# Balayage des noyaux Jupyter orphelins (#5085)

**Issue :** #5085 · **Cousins :** #3346 ( famille .NET, po-2025), #4149 (serveurs sk-agent, même défaut de cycle de vie)
**Scripts :** `scripts/maintenance/cleanup-orphan-kernels.ps1` (balayage) · `scripts/maintenance/install-orphan-kernel-cleanup-schtask.ps1` (tâche planifiée) · `scripts/maintenance/cleanup-orphan-kernels.Tests.ps1` (24 tests Pester)
**MAJ :** 2026-12-04

---

## Symptôme

Sur `myia-po-2023`, le 2026-12-01 : 20 `evcxr_jupyter.exe` vivants, **18 orphelins** (ParentProcessId mort), tenant **19,75 Go de commit privé** — 93,7 % du plafond du siège. Chaque noyau montre ~2 Mo de jeu de travail mais 1,5-1,65 Go de commit : le siège a l'air libre en mémoire vive alors que toute allocation finit en « mémoire insuffisante ». Les orphelins survivent deux jours à leur parent.

## Cause racine — pourquoi `cleanup_all_kernels` ne les voit pas

VÉRIFIÉ sur le sous-module `mcps/internal` (gitlink `70e082212a5d6a585325cf34767337dfe61b6a02`), serveur `jupyter-papermill-mcp-server` :

| Emplacement | Ce qu'il établit |
|---|---|
| `papermill_mcp/core/jupyter_manager.py:180` | `self._kernel_info: Dict[str, KernelInfo] = {}` — le registre des noyaux est un dict **en mémoire**, dans le processus serveur |
| `papermill_mcp/core/jupyter_manager.py:1335` | `list_active_kernels()` ne lit que ce dict |
| `papermill_mcp/services/kernel_service.py:832` | le service liste les noyaux actifs depuis ce même gestionnaire |
| `papermill_mcp/tools/execution_tools.py:285-296` | l'outil `cleanup_all_kernels` appelle `cleanup_kernels()` sur les noyaux de **cette** instance |
| `papermill_mcp/main.py:239-252` | le vrai nettoyage vit dans le `finally` d'arrêt — il ne s'exécute que sur une sortie **gracieuse** |
| `papermill_mcp/services/notebook_service.py:580-597` | le chemin « stateless » de `cleanup_all_kernels` rend un `count: 0` **codé en dur** |

Un noyau dont le lanceur a été tué ne laisse **aucune trace dans un registre** : le registre est mort avec le processus qui le portait. Un serveur MCP lancé plus tard répond donc « 0 noyau nettoyé » pendant que le noyau tient toujours 1,5 Go. **Aucun correctif dans le MCP ne peut voir ces processus** — seul un instrument qui lit la **table des processus** le peut. D'où le balayage au niveau du siège.

## Le balayage — détection par propriétaire

Depuis chaque noyau, on remonte les ancêtres vivants en ne traversant que des **enveloppes** (le relais du noyau de même image, le shim .NET `dotnet interactive jupyter`, un `cmd.exe` dont la ligne de commande porte un noyau, un `conhost.exe`). Le premier ancêtre qui n'est pas une enveloppe est le **propriétaire**. Le noyau est un **débris** quand la remontée atteint un maillon mort (ou un PID recyclé) avant de trouver un propriétaire vivant.

Pourquoi la règle « le parent est mort » ne suffit pas, et pourquoi « la chaîne est cassée à la racune » non plus :

- **Petit-enfant porteur de mémoire** (`dotnet.exe` → `dotnet-interactive.exe`, relais evcxr → worker evcxr) : son parent immédiat est vivant alors que le propriétaire est mort. Une règle par parent le rate (repro 2 de #3346).
- **Arbre détaché mais en service** (pilote sk-agent → MCP papermill → noyau) : la chaîne est cassée à la racine, le grain tourne. Une règle « racine cassée » récolterait un noyau utilisé.

**Cibles (allowlist, rien d'autre n'est jamais arrêté) :** `evcxr_jupyter.exe` · `dotnet-interactive.exe` · `dotnet.exe` avec `interactive jupyter` en ligne de commande · `python(.w)` avec `ipykernel_launcher`. Un `cmd.exe` interactif nu est un **propriétaire** (jamais traversé).

**WSL hors périmètre :** la mémoire du noyau vit dans la VM (`vmmemWSL`) ; arrêter le lanceur côté Windows ne libère rien et dérange l'instance.

**Gardes :** dry-run par défaut ; `-Execute` re-vérifie nom + date de création par PID juste avant l'arrêt (un PID recyclé n'est jamais touché) ; chaque arrêt non fait est **nommé** dans le JSON (`skipped_reasons` : `gone_already` et `pid_recycled` = l'orphelin a déjà disparu ; `identity_unverifiable` = date de création illisible, **l'orphelin reste vivant** ; `declined` = `-WhatIf`/`-Confirm`), `skipped` en reste la somme — l'exit code ne distingue pas ces cas ; `-MinAgeMinutes` (5 en interactif, 15 en tâche planifiée) ; **garde d'adoption** : un noyau sans propriétaire auquel un client s'est rattaché (connexion TCP `Established` sur l'un de ses propres ports d'écoute) est conservé, avec les enveloppes au-dessus de lui (`adopted` dans le JSON) ; table TCP illisible = fail-closed (exit 2) ; `-SnapshotPath` est en audit seul et **refuse** `-Execute` (exit 2) ; table des processus illisible = fail-closed (exit 2).

## La tâche planifiée — `Cleanup-Orphan-Kernels`

Même forme que la tâche vivante `Cleanup-Orphan-MCP` mesurée sur ai-01, plus les gardes fail-loud de #3711 :

| Aspect | Forme |
|---|---|
| Action | `wscript.exe //B //Nologo "C:\ProgramData\claude-hidden-launchers\Cleanup-Orphan-Kernels.vbs"` — jamais `powershell.exe -WindowStyle Hidden` (flash de console, campagne anti-flash du 03/12) |
| Lanceur | VBS produit par `New-HardenLauncherVbs` (`harden-hidden-tasks.lib.ps1`) : porte la garde de propagation `Err.Number` (un `Run` qui échoue remonte dans `LastTaskResult`, pas de succès fantôme) |
| Corps | le script du dépôt lui-même — **aucune copie** sous `%ProgramData%\maint-scripts` (staging de la lane Maintenance : geste inter-lane) |
| Déclencheur | un `-Once` à 03:41, répétition toutes les 60 min, **durée indéfinie** (`Repetition.Duration = $null`) |
| Principal | utilisateur courant, Interactive, Limited — **aucune élévation** |
| Relecture | existence de la tâche, action `wscript`, répétition atterrie — **avant** toute ligne de succès |

L'installateur **refuse** un corps situé dans un worktree (chemin mort après le merge de la PR) et sort en erreur sans rien écrire.

### Déploiement (après merge, depuis un checkout stable)

```powershell
# 1. Dry-run : plan complet, VBS inclus — rien n'est écrit. Poster la sortie avant le geste.
powershell -ExecutionPolicy Bypass -File scripts\maintenance\install-orphan-kernel-cleanup-schtask.ps1 -DryRun
# 2. Installer : lanceur, enregistrement, relecture, puis smoke test du balayage en dry-run.
powershell -ExecutionPolicy Bypass -File scripts\maintenance\install-orphan-kernel-cleanup-schtask.ps1 -Install
# 3. Mesurer un passage réel.
Start-ScheduledTask -TaskName 'Cleanup-Orphan-Kernels'
Get-ScheduledTaskInfo -TaskName 'Cleanup-Orphan-Kernels'   # LastTaskResult = 0
Get-Content "$env:USERPROFILE\.roo-state-manager\orphan-kernel-sweep\cleanup-orphan-kernels.log" -Tail 5
```

**Mesure de sortie de l'issue (révisée le 04/12) :** `debris = 0` et `failed = 0` (`.\cleanup-orphan-kernels.ps1 -Json`). Le seuil de commit à 80 % reste un indicateur de santé du siège ; la garde ne le contrôle pas (le premier porteur mesuré est la VM WSL, hors périmètre).

**Retrait :** `-Uninstall` (sauvegarde de la définition dans `~\.roo-state-manager\preop-backup`, désenregistrement, retrait du lanceur) ; `-DryRun -Uninstall` pour prévisualiser.

## Mesures

**ai-01, 2026-12-04 — contrôle de bout en bout sur la vraie table des processus** (VÉRIFIÉ) :

- Dry-run initial : `kernels=4 debris=0 in-use=4`, commit 74,7 % — les noyaux .NET d'un grain en cours sont classés en service.
- Géné fixe : un faux `evcxr_jupyter.exe` **orphelin** (PID 88704, parent mort) et un faux `evcxr_jupyter.exe` **à propriétaire vivant** (PID 71160).
- `cleanup-orphan-kernels.ps1 -Execute -MinAgeMinutes 0` → `kernels=6 debris=3 in-use=3` :
  - stoppé : l'orphelin 88704 ;
  - conservé : le témoin 71160 (propriétaire vivant) et le noyau .NET 88040 d'un grain en cours ;
  - récolté aussi : un **vrai** `dotnet-interactive.exe` (54172, 59,7 Mo) dont le propriétaire papermill (81540) était mort depuis la mesure précédente — le scénario même de l'issue, sur ce siège ;
  - commit 285,13 → 284,78 Go sur 383,52 (74,3 %), `failed=0`, exit 0.

**po-2023 (RAPPORTE par po-2023, non vérifié par ai-01) :** volet 1 clos — 0 orphelin, commit 80,1 %, rien tué par la suite de balayage (les 18 avaient déjà été arrêtés à la main).

## Pièges mesurés en écrivant l'installateur

1. **`$PSScriptRoot` est VIDE dans un défaut de `param()` sous Windows PowerShell 5.1** quand le script déclare `[CmdletBinding()]` et est lancé par `-File` (ai-01, 04/12 : `Join-Path $PSScriptRoot` dans un défaut lève « Impossible de lier l'argument au paramètre Path, chaîne vide »). Le même script lancé par `-Command "& .\script.ps1"` le résout : la panne dépend de la **forme de lancement**. Résoudre le chemin dans le **corps**, pas dans le bloc de paramètres.
2. **Les arguments du script doivent venir APRÈS `-File <script>`.** `powershell.exe` cesse d'analyser ses propres paramètres à `-File` ; un paramètre inconnu placé avant (`-DryRun`) bascule l'enfant en mode commande (« Le terme -DryRun n'est pas reconnu ») — mesuré dans la suite de tests elle-même.
3. **Un test par texte brut voit l'aide du script.** L'en-tête documente les pièges évités (« pas de `-RepetitionDuration` », « pas de `maint-scripts` ») : les assertions statiques portent sur le **code**, commentaires retirés.

## Références

- `.github/workflows/ci.yml` — la suite tourne dans `marshall-scripts-pester` (windows-latest : ses enfants sont `powershell.exe` 5.1), pas dans `unit-pester` (ubuntu).
- [`degraded-escalation.md`](../../../.claude/configs/rules/degraded-escalation.md) — non applicable ici, mais un balayage qui échoue en tâche planifiée se voit dans `LastTaskResult` grâce à la garde du lanceur.
- #3346 — `_force_stop_kernel` et les limites du `taskkill /T` (il faut un parent vivant pour atteindre les petits-enfants).
