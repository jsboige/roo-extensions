# SDDD — Protocole Multi-Pass et Filtres (Reference)

**Source :** `.claude/rules/sddd-grounding.md` (version slim)
**Issue :** #1063 — enrichi le 2026-08-05 (déport v5.0.0 de la règle)

---

## conversation_browser — actions

| Action | Usage | Parametres cles |
| ------ | ----- | --------------- |
| **`list`** | **OBLIGATOIRE en premier** — sans IDs, le reste est impossible | `workspace`, `limit`, `contentPattern` |
| `tree` | Arbre des taches | `conversation_id`, `output_format: "ascii-tree"` |
| `view` | Squelette de conversation | `task_id`, `smart_truncation: true` |
| `summarize` | Resume / stats | `summarize_type: "trace"`, `taskId` |

Toujours `smart_truncation: true` au-dela de 10K chars.

## detailLevel (post-fix #881)

| Niveau | Recommandation |
| ------ | -------------- |
| `Summary` | Recommande |
| `Compact` / `NoTools` | Recommande (`NoTools` = alias de `Compact` depuis #881) |
| `Messages` / `UserOnly` | Compact |
| `Full` | **JAMAIS** (explosion de contexte) |

Toujours definir `truncationChars` quand `summarize_type != "trace"`.

## Grep vs codebase_search — complementarite

| Besoin | Outil |
|--------|-------|
| Symbole exact, nom de fonction | `Grep` |
| Fichier par pattern | `Glob` |
| Concept, documentation, contexte | `codebase_search` |
| Historique de conversations | `roosync_search(semantic)` |

`Grep` trouve des chaines exactes mais pas des concepts. `codebase_search` decouvre la documentation
meme sans en connaitre les mots exacts.

## Substituts a la lecture directe des JSONL (#1785)

**Ne JAMAIS lire un fichier JSONL/JSON de session directement** (regle complete :
`.roo/rules/27-no-direct-jsonl-read.md`).

| Besoin | Outil |
| ------ | ----- |
| Voir les sessions | `conversation_browser(action: "list")` |
| Lire une session | `conversation_browser(action: "view", task_id: ..., smart_truncation: true)` |
| Resumer | `conversation_browser(action: "summarize", summarize_type: "trace")` |
| Chercher | `roosync_search(action: "semantic", search_query: ...)` |

## codebase_search — Protocole Multi-Pass

**OBLIGATOIRE :** Toujours passer `workspace` explicitement.

| Pass | But | Methode |
|------|-----|---------|
| 1 | Identifier le module | Requete conceptuelle large (anglais) |
| 2 | Zoom dans le module | `directory_prefix` + vocabulaire du code |
| 3 | Confirmer | Grep exact (noms de fonctions, types) |
| 4 | Variante | Reformuler avec synonymes si Pass 2 insuffisant |

**Conseils :** Vocabulaire du code > langage naturel. 5-10 mots cles, pas des phrases. `directory_prefix` divise l'espace par ~10. Requetes en francais = mauvais resultats.

## roosync_search — Filtres avances (`action: "semantic"`)

| Filtre | Usage |
|--------|-------|
| `has_errors: true` | Messages avec erreurs |
| `tool_name: "write_to_file"` | Historique d'un outil |
| `role: "user"`, `exclude_tool_results: true` | Messages utilisateur purs |
| `source: "roo"` ou `"claude-code"` | Filtrer par agent |
| `workspace` | Match **exact, sensible à la casse et à la forme du chemin** (ai-01, 02/10 : `D:/…` = 0 résultat silencieux, `d:/…` = 15+) : passer la valeur telle que stockée, ou le basename (`roo-extensions`) — un filtre à 0 résultat est un filtre suspect, pas une absence de données (#2368) |
| `model: "opus"`, `start_date`, `end_date` | Par modele et periode |
| `offset: N` | **Pagination des requêtes larges** — sauter les N premiers résultats classés, la page suivante continue le classement (clamp [0, 10000], #936, submod PR #1343). ⚠ Unités asymétriques, vérifiées sur le code #1343 : en **texte**, l'offset compte des TASKS (slice exact après classement) ; en **sémantique**, il compte des CHUNKS Qdrant (`qdrant.search({offset})`) alors que la sortie compte des tasks groupées — un task multi-chunks occupe plusieurs créneaux d'offset, la pagination est approximative : dédupliquer par `task_id` côté appelant. Le classement est celui de l'instant de l'appel (pas d'isolation snapshot entre pages ; le tri texte inclut un `lastActivity` mutable) et un offset au-delà du pool rend une liste vide sans signal de fin — arrêter sur page vide. Écho de la valeur effective : `current_machine.offset` (sémantique), `applied_filters` `offset=N` (texte) |

## Workflow SDDD Complet

```
1. BOOKEND DEBUT : codebase_search (Pass 1 → Pass 2) + roosync_search(semantic)
2. CONVERSATIONNEL : conversation_browser(list) → IDs → view(skeleton)
3. TECHNIQUE : Read/Grep code source (Pass 3)
4. TRAVAIL : Implementer/corriger/documenter
5. BOOKEND FIN : codebase_search → confirmer indexation
```

**Etape 2 :** `list` est OBLIGATOIRE en premier. Sans IDs, `view`/`tree`/`summarize` sont impossibles.

## Wiki Karpathy / SDDD documentaire

Apres chaque tache significative, si le bookend de debut a trouve de la documentation existante :
la **verifier**, la **mettre a jour** si le travail l'a rendue obsolete, et **documenter** les
decisions prises ainsi que les approches testees-et-rejetees.

**Reference complete :** `docs/harness/reference/sddd-conversational-grounding.md`
**Methodologie systeme :** regle `.claude/rules/sddd-grounding.md` + `sddd-conversational-grounding.md` (l'ancien `docs/roosync/PROTOCOLE_SDDD.md` v2.7.0 est archive en `docs/archive/doc-audit-2026-11-09/`)

---

> Passages retirés de `.claude/rules/sddd-grounding.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

- **`detailLevel: "Full"` = JAMAIS** (explosion de contexte). Préférer `Summary`, ou `NoTools`
  pour garder les outils résumés (`NoTools` est l'alias de la stratégie *Compact*, #881).
  `Compact` et `NoToolParams` sont désormais exposés par le schéma (#3196) — un test drift-guard
  maintient l'alignement avec les 8 stratégies de `DetailLevelStrategyFactory`.
  Toujours `smart_truncation: true` au-delà de 10K chars.
- **`codebase_search` : `workspace` toujours explicite**, requêtes **en anglais** (vocabulaire du code).
  L'auto-détection pointe vers le répertoire du serveur MCP, pas vers le tien (casse du filtre `workspace` de `roosync_search` : voir `docs/harness/reference/sddd-grounding-detailed.md`, #2368).
---
**Tables de paramètres (actions, `detailLevel`, filtres `roosync_search`, multi-pass, workflow complet) :**
[`docs/harness/reference/sddd-grounding-detailed.md`](../../docs/harness/reference/sddd-grounding-detailed.md)

---

> Passages retirés de `.claude/rules/sddd-grounding.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

- **Ne pas confondre les deux paramètres de détail** — ce sont deux vocabulaires disjoints :
  `view` prend **`detail_level`** (`skeleton` / `summary` / `full`) ; `summarize` prend
  **`detailLevel`** (`Full` / `Summary` / `NoTools` / `NoResults` / `Messages` / `UserOnly` /
  `Compact` / `NoToolParams` — ces deux derniers exposés depuis #3196).
  Passer `detailLevel` à `view` est désormais rejeté explicitement (#3174) au lieu d'être ignoré.

---

> Passages retirés de `.claude/rules/sddd-grounding.md` le 2026-12-01 (rx#5039, passe 3), conservés ici verbatim : récits, mesures et explications. La règle en vigueur est le fichier de règle.

> Le protocole général (triple grounding, bookend, `workspace` explicite, scepticisme, 4 passes,
> qualificateurs) est dans le `~/.claude/CLAUDE.md` global §SDDD (replié depuis `~/.claude/rules/sddd-protocol.md`,
> #445 17/10/2026 ; détail : `docs/harness/global-rules-detail.md` §SDDD). Ce fichier ne porte que ce qui
> est **propre à ce dépôt**.

## Les trois sources, avec les outils d'ici

1. **Sémantique** — `codebase_search` + `roosync_search(action: "semantic")`
2. **Conversationnel** — `conversation_browser`
3. **Technique** — `Read` / `Grep` / `Glob` / `git` (**le code est la vérité**)

Ne jamais conclure sur une seule source.

`Grep` trouve des chaînes exactes ; `codebase_search` trouve des **concepts** et de la documentation
dont on ignore les mots. Les deux, pas l'un ou l'autre.

