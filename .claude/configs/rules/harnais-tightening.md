# Harnais — règles du 15/09 (settings.json serré)

**Version :** 1.6.0 (#5039 passe 2) · **Issue :** #3657 · Drapeaux, mesures et incidents : `docs/harness/global-rules-detail.md` § « Harnais serré ».

## 1. Zéro question bloquante — registre persistant

Toute question **non bloquante** n'arrête jamais l'exécution : elle va au registre (entrée `ASK-USER` de la lane sur le `global`) et n'en sort **que sur réponse user**. Format : section « User Arbitration » du global. **Première ligne du bloc épinglé = le jeton** `[ASK-USER] <machine>:<workspace> — <date> — N question(s) ouverte(s)`, crochets compris : sans lui le bloc n'est pas lu comme un registre, l'organe en nomme la lane (`pinned.without_token`). **Ne pas contourner** les outils deny (`AskUserQuestion`, plan-mode) : une décision qui exige l'user va au registre, une décision tranchable se tranche et se consigne.

## 2. Notebooks — `jupyter-papermill` MCP maison uniquement

`NotebookEdit` est deny. Toute édition de notebook passe par **`jupyter-papermill`** (tool search différé, activé via `~/.claude.json`). **Pas de fallback** (ni `NotebookEdit`, ni édition manuelle du JSON — outputs base64, cell IDs, kernelspecs, piégeux). MCP non activable : question au registre, pas d'édition.

**Le provisioning se vérifie, il ne se présume pas (#4340)** : au démarrage d'une session d'un siège où `NotebookEdit` est deny -> `python <roo-extensions>/scripts/diagnostic/check-deny-fallback.py --workspace <ws>`, sonde **handshake** (jamais les drapeaux). Échec = capacité notebook **BLOQUÉE** (jamais de workaround) + entrée registre ; décision par workspace. Câblage et procédure : [`deny-fallback-probe.md`](../../../docs/harness/reference/deny-fallback-probe.md).

## 3. Harnais maigre

Les drapeaux (`ENABLE_TOOL_SEARCH`, `disableBundledSkills`, `disableClaudeAiConnectors`, `disableRemoteControl`) réduisent le contexte payé par requête ; **à mesurer par lane**, pas de chiffre canon flotte.
