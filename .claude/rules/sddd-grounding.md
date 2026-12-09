# SDDD — Grounding conversationnel

**Version :** 5.2.0 (amincissement #5039 ; bookend généralisé #2218) · **Détail (tables de paramètres, filtres, multi-pass) :** [sddd-grounding-detailed.md](../../docs/harness/reference/sddd-grounding-detailed.md)

> Le protocole général (triple grounding, scepticisme, 4 passes, qualificateurs) est dans le
> `~/.claude/CLAUDE.md` global §SDDD. Ce fichier ne porte que ce qui est **propre au dépôt**.

---

## Les cinq invariants

- **`conversation_browser` : `list` d'abord** — sans IDs, `view` / `tree` / `summarize` sont impossibles.
- **Deux paramètres de détail distincts** : `view` prend **`detail_level`** (`skeleton` / `summary` /
  `full`) ; `summarize` prend **`detailLevel`** (`Full` / `Summary` / `NoTools` / `NoResults` /
  `Messages` / `UserOnly` / `Compact` / `NoToolParams`).
- **`detailLevel: "Full"` = JAMAIS** (explosion de contexte) : préférer `Summary`, ou `NoTools` (garde
  les outils résumés ; alias de la stratégie *Compact*, #881). Toujours `smart_truncation: true` au-delà
  de 10K chars.
- **`codebase_search` : `workspace` toujours explicite**, requêtes **en anglais** (vocabulaire du
  code) — l'auto-détection pointe vers le répertoire du serveur MCP, pas vers le tien.
- **Ne JAMAIS lire un JSONL de session directement** (#1785) — passer par `conversation_browser`.

## Bookend (tâche > 50 LOC ou > 3 fichiers)

`codebase_search` en **DÉBUT** (la tâche a-t-elle déjà été faite ? quelle doc existe ?) et en **FIN**
(le travail est-il indexé ? la doc trouvée est-elle devenue obsolète ?).
