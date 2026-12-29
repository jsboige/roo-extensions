# Harnais — règles du 15/09 (settings.json serré)

**Version :** 1.7.0 (#5920 : `--workspace` attend un chemin, pas un nom) · **Issue :** #3657 · Drapeaux, mesures et incidents : `docs/harness/global-rules-detail.md` § « Harnais serré ».

## 1. Zéro question bloquante — registre persistant

Toute question **non bloquante** n'arrête jamais l'exécution : elle va au registre (entrée `ASK-USER` de la lane sur le `global`) ; cycle de vie et format : global § « User Arbitration ». **Ne pas contourner** les outils deny (`AskUserQuestion`, plan-mode) : une décision qui exige l'user va au registre, une décision tranchable se tranche et se consigne.

## 2. Notebooks — `jupyter-papermill` MCP maison uniquement

`NotebookEdit` est deny. Toute édition de notebook passe par **`jupyter-papermill`** (tool search différé, activé via `~/.claude.json`). **Pas de fallback** (ni `NotebookEdit`, ni édition manuelle du JSON — outputs base64, cell IDs, kernelspecs, piégeux). MCP non activable : question au registre, pas d'édition.

**Le provisioning se vérifie, il ne se présume pas (#4340)** : au démarrage d'une session d'un siège où `NotebookEdit` est deny -> `python <roo-extensions>/scripts/diagnostic/check-deny-fallback.py --workspace <chemin du dossier du workspace>`, sonde **handshake** (jamais les drapeaux). Un nom de workspace rend `[UNMEASURED]` (le chemin est résolu depuis le répertoire courant) : la sonde refuse l'argument et nomme l'attendu (#5920). Échec = capacité notebook **BLOQUÉE** (jamais de workaround) + entrée registre ; décision par workspace. Câblage et procédure : [`deny-fallback-probe.md`](../../../docs/harness/reference/deny-fallback-probe.md).

## 3. Harnais maigre

Les drapeaux (`ENABLE_TOOL_SEARCH`, `disableBundledSkills`, `disableClaudeAiConnectors`, `disableRemoteControl`) réduisent le contexte payé par requête ; **à mesurer par lane**, pas de chiffre canon flotte.
