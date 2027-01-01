# Boucle de rafraîchissement de l'index `ws-*` (#4736 P4)

**Version :** 2.3.0 · **Issues :** #4736 (P3 writer, P4 loop, P5 code) · #4819 (population code) · #5885 (GC des fichiers orphelins) · #6082 (découpage du code) · #6085 (notebooks) · #6086 (hôte refusé) · **MAJ :** 2027-01-01
**Source :** `ms#1782` (merge `6c43013d`), `ms#1800` (merge `06b0fbdf`, population code), `ms#2528` (merge `d6dae27de`, GC des orphelins), `src/services/code-index/ws-refresh-loop.ts`, `src/services/code-index/orphan-gc.ts`, `src/index.ts` (`initializeWsRefreshLoop`).

---

## Ce que la boucle fait

Le lecteur `codebase_search` sert une collection Qdrant `ws-<16 hex>` (nomimée `ws-` + `sha256(fsPath)[0:16]`, chemin VS Code brut). Le seul écrivain historique était l'extension Zoo/Roo, arrêtée sur la flotte depuis le 08/11 (#4737). Cette boucle prend la relève côté **roo-state-manager** : un daemon par siège écrivain qui **poll `git rev-parse HEAD`** et déclenche **une passe du writer P3** (`runWsIndexWriter`, `dryRun:false`) à chaque changement de HEAD.

- **Déclencheur = commit uniquement.** Un arbre sale n'est pas un déclencheur (critère de l'issue : « après un commit ») ; les modifications non commitées passent à la prochaine passe.
- **Périmètre = markdown + code** (chemins Zoo-éligibles, ≤ 1 Mo/fichier). Markdown : parité ids/découpage prouvée en P2, corpus en octets bruts. Code (depuis `ms#1800`, #4819) : voir § « Population code ».
- **Jamais de création de collection, jamais de reconfiguration** : la passe refuse si la collection manque ou si le modèle d'embedding a changé (garde P3).

## Armement (siège écrivain UNIQUEMENT)

```dotenv
WS_INDEX_REFRESH_ENABLED=true
WS_INDEX_REFRESH_WORKSPACE=C:\dev\roo-extensions          # racine à énumérer sur CE siège
WS_INDEX_REFRESH_HASH_PREFIX=d:\dev\roo-extensions       # préfixe historique hashé par Zoo
WS_INDEX_REFRESH_POLL_SECONDS=120
```

- Les valeurs vivent dans le `.env` du serveur (`mcps/internal/servers/roo-state-manager/.env`, chargé par le wrapper) — **une modification exige le restart de l'arbre wrapper**, pas seulement du processus serveur.
- `WS_INDEX_REFRESH_HASH_PREFIX` **doit** reproduire le nom de la collection servie : vérifier par calcul, `sha256('d:\dev\roo-extensions')[:16] = d2ffdbaa832aed16` → collection `ws-d2ffdbaa832aed16`. Le corpus a été écrit sous ce chemin (pas sous le `C:\dev\...` d'un autre siège).
- **Un seul siège écrivain.** La sentinelle mono-écrivain (P3) refuse une 2ᵉ lane ; le bail hôte (B2, ms#1782) borne une boucle **par machine**. N'armer qu'un siège.

## Population code (#4819, découpage #6082)

- **Population = celle du scanner Zoo** : 34 extensions à grammaire tree-sitter (wasm chargés à la demande depuis `tree-sitter-wasms`) + `.vb`, `.scala`, `.swift` sans grammaire ; **plus `.ipynb` et `.lean`** (#6085), que Zoo n'a jamais lus. `elm`/`htm` exclus. Le markdown garde le découpage de Zoo, en octets bruts.
- **Découpage = `cover-chunker.ts`** : **chaque ligne non vide d'un fichier est dans un bloc et un seul**, 1150 caractères au plus ; l'arbre de syntaxe dit seulement où couper, un commentaire ou un décorateur reste avec ce qu'il précède, les petits voisins sont réunis. Une ligne seule plus longue que le plafond est coupée en segments.
- **Le découpage de Zoo est abandonné** (#6082) : il remplaçait un nœud trop long par ses enfants et jetait les enfants de moins de 50 caractères. Mesuré le 01/01/2027 sur roo-extensions : la signature de 53 % des déclarations TypeScript n'était dans aucun bloc. Les formules de `segmentHash` sont gardées, parce que la garde du préfixe les recalcule.
- **CRLF** : `\r\n` → `\n` avant le découpage et l'empreinte ; un siège `autocrlf` et un siège LF donnent les mêmes blocs.
- **Un fichier que la grammaire ne charge pas est sauté**, jamais vidé : ses points survivent. Un arbre de syntaxe est libéré après chaque fichier (`tree.delete()`), sinon le tas wasm se remplit et toutes les lectures suivantes du processus échouent.
- **Interrupteur** : `WS_WRITER_CODE_INDEXING=0` dans le `.env` du serveur → markdown seul. Défaut **ON** ; exige le restart de l'arbre wrapper.

### Notebooks (#6085)

- **Les sources des cellules, jamais les sorties** : `notebook-cells.ts` les met bout à bout et les coupe comme un fichier de code ; un titre reste avec la cellule qu'il introduit, une longue cellule de code est coupée à sa syntaxe (Python, C#, Rust, JavaScript, TypeScript).
- **Un résultat rend `cells`** (`12` ou `12-14`, à partir de 0, comme `read_cells`), pas des lignes. Dans la collection, `startLine` vaut `cellule × 100 000 + ligne`.
- **Plafond 64 Mo** au lieu de 1 Mo : le poids d'un notebook est dans ses sorties. Un notebook dont la taille et la date n'ont pas bougé n'est pas relu.
- Un notebook sous un dossier caché n'est nulle part ; un fichier illisible (conflit git, JSON cassé) est sauté et garde ses points.
- Ordre de grandeur sur CoursIA : 3 333 notebooks, 190 285 blocs ; 1 058 fichiers `.lean`, 16 305 blocs.

### Changer le découpage : la reprise est automatique et lente

Le point de cache de chaque fichier de code ou notebook porte le nom du découpage (`CODE_CHUNKER`, `NOTEBOOK_CHUNKER`). Quand ce nom change, les fichiers inchangés sont redécoupés d'eux-mêmes, **après** les fichiers modifiés ; un notebook jamais indexé prend la même file lente :

- au plus **2 000 blocs par passe** (environ cinq minutes), pour qu'un commit n'attende pas derrière la reprise ;
- des lots de **8 blocs** et, après chacun, une pause **égale à sa durée** : toutes les recherches de la flotte utilisent ce service d'embedding, et une recherche attend le lot qui la précède. Un bloc coûte environ 50 ms, quelle que soit la taille du lot : 32 blocs font attendre 1,6 à 2 s, 8 blocs 0,4 s (mesuré le 01/01/2027). Une recherche abandonne après 6 s ; trois écrivains en parallèle la font échouer ;
- le commit est annoncé servi tout de suite ; l'état garde `chunker: null` et le journal écrit « N left to cut again » tant qu'il reste des fichiers. Les passes continuent sans nouveau commit, puis `chunker` prend le nom du découpage.

Ordre de grandeur au plafond de 1150 caractères : 11 899 blocs pour roo-extensions, 136 657 pour CoursIA, sans les notebooks ; à l'écriture s'ajoutent le coût fixe de chaque passe (48 s sur CoursIA) et l'attente entre deux tours (120 s). Pour les cinq collections d'ai-01, notebooks compris, compter deux à trois jours ; le débit mesuré est dans #6082. **Prévenir `myia-ai-01:qdrant` avant** : chaque fichier redécoupé supprime ses anciens points.

### Hôte refusé par l'écrivain (#6086)

La boucle tourne avec l'environnement de la session qui tient le bail. Une session dont l'adresse d'embedding n'est pas celle de la collection est refusée à chaque passe ; depuis `ms#2597` elle **rend le bail** et ne le reprend pas avant 30 min, pour qu'une autre session du poste prenne la boucle. Signe dans l'état : `last_error` sur l'espace d'embedding. Remède : une seule déclaration MCP par poste (niveau utilisateur), pas de déclaration de projet avec une autre adresse.

## GC des fichiers orphelins (`ms#2528` / #5885)

Depuis `ms#2528` (merge `d6dae27de`), le writer planifie aussi la **purge des points de contenu des fichiers que personne n'indexe plus** — le corpus hérité de Zoo : points de contenu sans point de cache (1 052 fichiers morts sur CoursIA, 288 sur Epita, relève ai-01 du 27/12).

- **Preuve d'absence = deux absences** : absent du disque ET de la branche par défaut du dépôt (`listDefaultBranchPaths` : la réf épinglée par `origin/HEAD` d'abord, sinon `origin/main`, `origin/master`, `origin/develop`, lue par `ls-tree -r -z` — noms accentués bruts, sans guillemets). Un fichier absent seulement de la branche extraite (bascule, worktree, sparse checkout) n'est **pas** orphelin. Comparaison insensible à la casse sur Windows/macOS. **Aucune adoption** : un orphelin n'entre jamais dans la collection servie.
- **Interrupteur `WS_WRITER_ORPHAN_GC=1`, OFF par défaut.** Interrupteur éteint : une passe réelle ne lit rien et ne supprime rien ; seul le **dry run** calcule et rapporte le plan (une prévision est le but du dry run) — `orphan_gc_disabled` : n fichier(s) seraient purgés. La première passe réelle attend le `[REPAIRED]` de `myia-ai-01:qdrant` (dégradation du 27/12) — une écriture en masse sur une collection servie ne se décide pas seul. **Tant que l'interrupteur est allumé, chaque passe relit toute la collection (~440 pages de scroll sur CoursIA) : passe ponctuelle, l'éteindre après.**
- **Plafonds** : `WS_WRITER_ORPHAN_GC_MAX` (défaut 2 000 fichiers/passe, le reste attend la passe suivante) ; `WS_WRITER_ORPHAN_GC_SHARE` (défaut 0,2 : au-delà d'un cinquième des fichiers de contenu, le plan rend `refused` — signature d'une racine illisible, pas de quelques fichiers supprimés) ; le scan des fichiers de contenu est plafonné à 500 pages de 1 000 points (500 000 points) — au-delà, `orphan_gc_scan_truncated` dit ce qui n'a pas été vu.
- **Rapport** : `orphan_files_detected`, `orphan_files_purged` (0 en dry run), `orphan_purge_sample` (10 chemins), `orphan_gc_status` (`planned` / `refused` / `unavailable`).
- **Ordre** : la purge est l'**étape 12**, APRÈS le flush du cache — une lecture qui échoue est un avertissement (`orphan_gc_purge_failed`), pas un échec de passe ; `orphan_files_purged` ne compte que les fichiers qui avaient des points stockés (`orphan_gc_no_points` sinon) ; `points_deleted` couvre la passe entière.
- **Reste connu de #5885** : un fichier absent du disque mais **sous un gitlink** (`mcps/internal`, mode `160000`) est **conservé** (`orphan_gc_gitlink_kept`) — son absence ne répond que du dépôt du sous-module.

## Observabilité — `roosync_indexing(action:"ws_refresh_status")`

Lecture seule, servie par l'hôte **écrivain**. Rend : `loop_running`, la config résolue, `indexed_head`, `last_run` (statut, fichiers, points, `elapsed_ms`), `consecutive_failures`, `last_error`, `last_refresh_ms` et `announced_delay_s`.

| Assertion | Sens |
|---|---|
| `indexed_head` | commit actuellement servi ; avance **uniquement sur `success`** |
| `partial` / `failed` | n'avancent PAS `indexed_head` ; retry avec backoff exponentiel (plafond 1 h). Le « rejeu à coût réduit » n'est effectif qu'**après merge de `ms#1789`** — avant, le cache de hash ne pouvait pas répondre (voir § Résultat mesuré) |
| `announced_delay_s` | SLO **dérivé**, jamais déclaré : `poll_seconds + ceil(passe réussie en s)` |
| `last_refresh_ms` | détection→servi mesuré ; c'est lui qu'on compare au SLO |

## Mesure de référence (16/11/2026, siège web1)

- Armement annoncé sur #4736 avant toute écriture (comment `6911176475`), collection servie `ws-d2ffdbaa832aed16`.
- Passe 1 = catch-up (3 154 fichiers `.md`/`.markdown`, ~30 Mo, `indexed_head=null` → baseline).
- Passe 2 = incrémentale canari (commit markdown via PR) : contrôle SLO `last_refresh_ms` vs `announced_delay_s`, symbole nouveau servi, chunk périmé disparu.
- Le jeton de canari de cette mesure est `WSIDX-P4-CANARY-20261116` (cette phrase n'existe nulle part ailleurs dans le dépôt).

### Résultat mesuré — 3 passes (16/11/2026)

| Passe | HEAD | Statut | Fichiers | Écrits / supprimés | Durée |
|---|---|---|---|---|---|
| 1 (catch-up) | `efc64c2c` | success | 662 | 16 364 / 0 | 19 min 02 s |
| 2 (canari #4782) | `608ba87c` | **partial** | 604 | 14 930 / 16 364 | 20 min 56 s |
| 3 (retry auto) | `608ba87c` | **success** | 663 | 16 370 / 14 930 | 22 min 53 s |

- `indexed_head` = `608ba87c…` ; `last_refresh_ms` = 1 372 804 ms ≤ `announced_delay_s` = 1 493 s.
- **La passe 2 `partial` venait d'une coupure d'embedding externe** (502 `embeddings.myia.io`, incident ai-01 10:32–11:02Z), pas de la boucle. Le contrat a tenu : `partial` ⇒ `indexed_head` figé ⇒ retry armé (`fails=1`, backoff 240 s).
- **Contenu vérifié au payload**, pas au score : le fichier de ce runbook porte 6 points dont 1 avec le jeton, `INDEX.md` 30 points dont 1 avec la nouvelle ligne, `README.md` 12 points (restauré — il était dans le lot échoué).
- **Défaut trouvé en mesurant (`ms#1789`)** : `retrieve` de `@qdrant/js-client-rest` rend `{ result: PointArray }` alors que `scroll` rend `{ result: { points } }`. Le writer ne lisait que `result.points` ⇒ **le cache de hash n'a jamais rien sauté** (3 passes, `files_skipped_unchanged = 0`, prouvé par le `points_deleted` d'une passe égal au `points_written` de la précédente) et **la sentinelle mono-écrivain lisait toujours « absent »** (`previous_writer` toujours `null`). Tant que `ms#1789` n'est pas mergée, **chaque changement de HEAD coûte un ré-embedding complet du corpus**.
- **Écart non expliqué à re-mesurer** : la passe 2 a planifié 604 fichiers là où les passes 1 et 3 en ont traité 662/663 sur le même arbre. Sans cache effectif, les trois passes devraient être équivalentes. À re-mesurer après `ms#1789`, quand `files_skipped_unchanged` devient un discriminant.

## Pièges connus

- Le nom de collection dépend du **chemin VS Code brut** (casse et séparateurs natifs) : deux sièges avec des chemins différents produisent des hashs différents — mais la résolution lecteur par **content-match** peut servir une collection écrite ailleurs. C'est le préfixe de l'écrivain qui fixe la collection cible, pas le chemin local.
- Le bail hôte est **renouvelé pendant une passe** (`ms#1785`, merge `7f9c3920`) toutes les `staleMs/3` : une passe longue ne se fait plus voler son bail. La fenêtre d'origine ne subsiste que si le renouvellement lui-même cesse (processus figé).
- Une passe `partial` est normale en cas de coupure d'embedding. **L'écriture précède la purge** : les anciens points d'un fichier ne partent qu'une fois les nouveaux écrits, et un lot échoué garde les siens jusqu'au retry. (Avant ms#1942 la purge venait d'abord : trois fichiers sont restés vides de 11:10:50Z à 11:37:39Z le 16/11/2026.)
