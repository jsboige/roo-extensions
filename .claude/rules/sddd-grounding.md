# SDDD — Grounding conversationnel

**Version:** 5.1.0 (slim — tables déportées 2026-08-05)
**Issues :** #2218 (bookend généralisé) · #636 (filtres) · #881 (detailLevel) · #1785 (JSONL) · #2368

> Le protocole général (triple grounding, scepticisme, 4 passes, qualificateurs) est dans le `~/.claude/CLAUDE.md` global §SDDD. Ce fichier ne porte que ce qui est **propre à ce dépôt**.

---

## Les quatre invariants

- **`conversation_browser` : `list` d'abord.** Sans IDs, `view` / `tree` / `summarize` sont impossibles.
- **Ne pas confondre les deux paramètres de détail** : `view` prend **`detail_level`** (`skeleton` / `summary` / `full`) ; `summarize` prend **`detailLevel`** (`Full` / `Summary` / `NoTools` / `NoResults` / `Messages` / `UserOnly` / `Compact` / `NoToolParams`).
- **`detailLevel: "Full"` = JAMAIS** (explosion de contexte). Préférer `Summary`, ou `NoTools` pour garder les outils résumés (`NoTools` est l'alias de la stratégie *Compact*, #881). Toujours `smart_truncation: true` au-delà de 10K chars.
- **`codebase_search` : `workspace` toujours explicite**, requêtes **en anglais** (vocabulaire du code). L'auto-détection pointe vers le répertoire du serveur MCP, pas vers le tien.
- **Ne JAMAIS lire un JSONL de session directement** (#1785) — passer par `conversation_browser`.

## Bookend (tâche > 50 LOC ou > 3 fichiers)

`codebase_search` en **DÉBUT** (la tâche a-t-elle déjà été faite ? quelle doc existe ?) et en **FIN**
(le travail est-il indexé ? la doc trouvée au début est-elle devenue obsolète ?).

Tables de paramètres, filtres `roosync_search`, multi-pass, workflow complet : [sddd-grounding-detailed.md](../../docs/harness/reference/sddd-grounding-detailed.md)
