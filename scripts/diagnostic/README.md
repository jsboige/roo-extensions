# Scripts de Diagnostic

Ce dossier contient des outils pour effectuer des diagnostics techniques sur l'environnement et la configuration de l'application Roo.

## Contexte de la Refactorisation

Auparavant, ce dossier contenait un mélange de scripts de diagnostic technique et de validation fonctionnelle. Pour clarifier les responsabilités, les scripts ont été réorganisés :

-   Les outils de **diagnostic technique** (vérification de l'environnement, des chemins, des dépendances, etc.) ont été consolidés dans `run-diagnostic.ps1`.
-   Les scripts de **validation métier** (ex: "est-ce que la configuration des Modes est logique ?", "est-ce que le déploiement a réussi fonctionnellement ?") ont été déplacés dans le nouveau répertoire `../validation`.

## Script Principal

### `run-diagnostic.ps1`

C'est le point d'entrée unique pour le diagnostic technique. Il exécute une série de vérifications pour s'assurer que l'environnement est sain et que les configurations sont structurellement correctes.

#### Fonctionnalités

*   **Vérifications Multiples :** Exécute une suite de tests, incluant la vérification des chemins d'accès, la validité de l'encodage des fichiers de configuration, et la structure des fichiers JSON.
*   **Rapports Clairs :** Génère un rapport indiquant les succès et les échecs, aidant l'utilisateur à identifier rapidement les problèmes.
*   **Extensibilité :** Conçu pour pouvoir ajouter facilement de nouvelles routines de diagnostic.

#### Utilisation

Pour lancer une analyse complète de l'environnement :

```powershell
.\run-diagnostic.ps1
```

Pour cibler le diagnostic sur un aspect spécifique (si le script le supporte via des paramètres) :
```powershell
.\run-diagnostic.ps1 -Check "Encoding"
```

## Scanners de sessions Claude Code

### `session-view.py`

Lit le registre des sessions vivantes (`~/.claude/sessions/*.json` — un fichier par pid Claude Code, champs `pid`, `procStart`, `cwd`, `status`…) et classe chaque session : `actif` / `repos-recent` / `repos-ancien` / `mort`. Un pid réutilisé par un autre processus (`procStart` différent) est classé mort. `--write` écrase atomiquement un fichier d'état par machine sous `$ROOSYNC_SHARED_PATH/session-view/<machine>.json` (pas d'append dashboard — #3833 veut un canal silencieux). La machine est le **siège local** (`COMPUTERNAME` en minuscules, comme `config-view.py`) et non le `pidDomain` d'un record : un registre lu ici est local par construction, et un ancien nom d'hôte (siège renommé) ouvrait un fichier fantôme à chaque tir (#4777). Chaque tir retire aussi les `.session-view-*.tmp` de plus d'une heure, dans le répertoire cible uniquement. Étape 1 de #3833, livré par #4694.

```powershell
# Lecture seule : une ligne par session (machine, workspace, statut, âge)
python scripts/diagnostic/session-view.py --dry-run

# Écriture du fichier d'état partagé (idempotent, écrase à chaque passage)
python scripts/diagnostic/session-view.py --write
```

### `session-view-fleet.py`

Vue agrégée de fraîcheur sur les fichiers d'état publiés par `session-view.py` (étape 3 de #3833) : une seule table, une ligne par machine du manifeste de flotte, états `frais` / `en-retard` / `absent` / `illisible` au seuil de 15 min (3 ticks de publication manqués). Une valeur de compteur non numérique (ex. `"n/a"`) rend **seule sa machine** `illisible` — le message d'erreur vit dans la sortie `--json`, le reste de la table s'imprime toujours. Exit fail-closed : `0` tout frais · `1` au moins une machine en retard/absente/illisible · `2` l'instrument ne peut pas mesurer (pas de chemin partagé, roster inutilisable).

```powershell
# Table : une ligne par machine attendue du manifeste
python scripts/diagnostic/session-view-fleet.py

# Sortie machine-readable (contient aussi les erreurs par machine)
python scripts/diagnostic/session-view-fleet.py --json
```

### `session-ends.py`

Organe 1 de #5336 : recensement des fins de session, par lane et par siège, sur les transcripts locaux (`~/.claude/projects/*/*.jsonl` — les fichiers de sub-agents ne sont pas des sessions). Pour chaque session : première et dernière inscription, taille, et **cause** quand elle est mesurée — `ouverte` (registre vivant de `session-view.py`), `fermeture-propre` (marqueur de clôture dans la fenêtre lue + aucune invite après + aucun outil de travail après + dernier arrêt `end_turn`), `redemarrage` (boot Windows — event log System 6005 — dans la fenêtre `--boot-window-seconds` après le dernier enregistrement), `indeterminee` (**jamais « coupée »**, comptée à part avec sa raison : `sommet-jumeau` #5266, `fin-figee-store`, `transcript-illisible`, `fenetre-de-lecture-insuffisante`, `siege-sans-transcript`) et `inconnue` (avec la raison du test de clôture échoué). Le sommet jumeau s'évalue depuis le JSON de `scripts/pg/probe-frozen-session-ends.mjs` (`--store-frozen`) : deux lignes d'identité exacte au sommet stocké → `indeterminee/sommet-jumeau` ; `--store-list` (JSON de `conversation_browser list`) liste les sessions des autres sièges. Jamais de contenu de message imprimé — ids, horodatages, noms de workspace, types structurels seulement. Exit `0` mesuré · `2` rien mesuré.

```powershell
# défauts : transcripts locaux + registre vivant + event log System 6005
python scripts/diagnostic/session-ends.py

# + fins figées du store (sonde #5266) + sessions des autres sièges
python scripts/diagnostic/session-ends.py --store-frozen frozen.json --store-list list.json --json report.json
```

Détail, calibration et angles morts : [session-ends.md](../../docs/harness/reference/session-ends.md) (#5336).

### `open-obligations.py`

Organe 2 de #5336 : ce qu'une **fin de session** laisse en vol. Sur les transcripts du siège, il extrait les **cadences récurrentes armées et non supprimées** au moment où la session s'est arrêtée — une ligne par obligation, avec son **détecteur** (`D1-c`, le seul que la calibration a gardé au-dessus de 0,8), l'id du job, l'expression, l'empreinte du prompt (le prompt n'est jamais imprimé), l'instant d'armement, le témoin `CronList`, la cause de la fin et l'instant de la fin. La population : les fins `redemarrage` — une **coupe mesurée**, un redémarrage suit la fin — et les fins `inconnue` — fin sans cause mesurée, **pas** une coupe ; les fins `indeterminee` (fin **illisible**) sont **comptées comme fins de session** — à part, dans `ends_unreadable`, jamais comme coupure — et leurs obligations sont **listées** avec leur raison, comptées et jamais abandonnées ; une `fermeture-propre` n'est pas une obligation (comptée à part, hors population étalonnée). Un `CronDelete` non confirmé laisse l'obligation debout. Les one-shots, le detector `D1-o` et les règles R3/R4 sont **des idées documentées, pas construites** — l'organe le dit dans ses angles morts. Jamais de contenu de message, de prompt ni de chemin complet. Exit `0` mesuré · `2` rien mesuré.

```powershell
# les obligations en vol du siège, rapport JSON + table
python scripts/diagnostic/open-obligations.py --json .tmp/obligations.json

# fenêtre de 7 jours, et ne lire que deux transcripts
python scripts/diagnostic/open-obligations.py --since-hours 168 --transcript a.jsonl --transcript b.jsonl
```

### `channel-trace.py`

Organe 3 de #5336 : la **trace** de chaque obligation de l'organe 2 dans un canal durable après la coupe. Un seul canal est lisible par un script local en lecture seule — la **session suivante de la même lane** (règle R1-c-chrono : une session concurrente de la coupe n'est pas « la suivante ») — et le journal des tableaux, la boîte de réception, `MEMORY.md`, GitHub et git sont nommés en angles morts, jamais simulés. Verdict : `carried` (classe de calibration `recovered` — un réarmement est attesté après la coupe) ou `orphan` (classe `lost`), `indeterminate` quand la fin est illisible. La preuve dit **ce qui** atteste le réarmement : `same-prompt` (la même cadence), `same-expression` (même expression, prompt différent) ou `other-cadence` (une autre cadence de la même lane : c'est la lane qui a été réarmée, pas cette cadence) — les deux derniers sont comptés à part. Le délai de réarmement va de la coupe au réarmement.

```powershell
# la trace, rapport JSON + table
python scripts/diagnostic/channel-trace.py --obligations .tmp/obligations.json --json .tmp/traces.json
```

### `lost-work.py`

Organe 4 de #5336 : la **synthèse** que `/reprise` consomme. Vue sur les deux rapports amont — il ne mesure rien de lui-même et hérite de leurs angles morts. Par lane : `ends` (les fins de session) · `cuts` (les **coupures mesurées** : un redémarrage suit la fin) · `ends_cause_unknown` (fin sans cause mesurée) · `ends_unreadable` (fin illisible) · `obligations` (en vol) · `recovered` · `lost` · `indeterminate` · `untraced` (une obligation sans trace : ni perdue ni récupérée) · `recovered_same_prompt` (dont le réarmement est celui de la **même cadence**) · le délai de récupération (min, médiane, max) · `by_detector`. Invariant : `obligations = recovered + lost + indeterminate + untraced`, ligne par ligne, et `ends = cuts + ends_cause_unknown + ends_unreadable`. Une fin de session sans suite n'est **pas** toujours une coupure : seul un redémarrage mesuré en est une. Exit `0` mesuré · `2` rapport amont absent ou malformé.

```powershell
# la synthèse par lane, rapport JSON + table
python scripts/diagnostic/lost-work.py --obligations .tmp/obligations.json --traces .tmp/traces.json
```

Détail, calibration et angles morts des trois organes : [open-obligations.md](../../docs/harness/reference/open-obligations.md) (#5336).

### `obligations-report.py`

Organe 5 de #5336 — **le câblage, pas un organe** : il ne mesure rien de lui-même, il fait tourner `open-obligations.py`, `channel-trace.py` et `lost-work.py` dans l'ordre, écrit les deux rapports intermédiaires et affiche **la ligne d'une seule lane** (par défaut celle du siège : `<COMPUTERNAME>:<workspace>`, comparée sans casse). C'est ce que `/reprise` appelle avant de lire les canaux à la main. Un `perdues` sur la ligne = une cadence armée dans une session terminée que rien n'a réarmée depuis : à réarmer avant de clore. La ligne nomme les **fins de session** et les **coupures mesurées** à part : une fin dont la cause n'est pas mesurée n'est pas une coupure. Exit `0` ligne mesurée · `1` erreur d'usage, **deux causes** : le dossier du `--json` n'existe pas (dit **avant** la lecture) ou le rapport `--json` n'a pas pu être écrit **après** la mesure (dit sur stderr, jamais par une traceback ; la ligne reste affichée et annonce alors la sortie `1`) · `2` **rien n'a été lu** (un instrument a échoué : à dire tel quel, jamais « rien en vol ») · `3` **lane absente** (les organes ont lu, cette lane n'a aucune fin de session dans la fenêtre : le nom de lane est à vérifier). Les deux échecs sont distincts depuis la revue du 30/12 : `2` ne dit plus « lane absente ». La ligne annonce **la sortie que le script rend** : elle est imprimée après la tentative d'écriture du `--json`.

```powershell
# la ligne de ma lane : ce que les fins de session ont laissé en vol
python -I scripts/diagnostic/obligations-report.py
```

Détail, calibration et angles morts : [open-obligations.md](../../docs/harness/reference/open-obligations.md) (#5336).

### `config-view.py`

Étape 4 de #3833 (cases 17-19 de #603) : producteur par siège d'un snapshot **masqué** de la config du siège — `~/.claude.json` (noms des `mcpServers` user-scope uniquement) + `~/.claude/settings.json` (clés env **whitelistées**, permissions, clés d'identité, drapeaux). **La whitelist EST le masque** : aucune valeur hors liste n'est copiée, et un pattern secret-deny (`KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|HEADER|AUTH`) court **après** la whitelist — un élargissement futur de la liste ne peut pas fuiter `ANTHROPIC_CUSTOM_HEADERS` ou `*_API_KEY` (tests : secrets plantés là où une erreur de liste les copierait). `--write` écrase atomiquement `<shared>/config-view/<machine>.json` (machine = `COMPUTERNAME` en minuscules — l'installeur vérifie ce nom contre le manifeste de flotte avant tout enregistrement : un hostname hors manifeste ne serait jamais lu par le lecteur fleet). Canal silencieux : aucun append dashboard.

Depuis #6033 (schema `1.1.0`) le snapshot publie aussi la section **`hooks`** : les hooks câblés du siège, en `(event, matcher, scripts)` — le matcher `*`, `""` et absent sont normalisés en un seul mot, un matcher hors de l'alphabet d'un motif d'outils (un chemin, une phrase) devient le placeholder `<other>`, une clé d'événement qui n'est pas un identifiant est écartée, un objet seul (aux deux niveaux) vaut une entrée comme chez le déployeur (`@(...)`), la note `__hooks_semantics__` du template n'est pas une liste de hooks et est ignorée, et **seuls les noms de fichiers** des scripts partent, **en minuscules** (le déployeur replie la casse) — jamais la commande, jamais un chemin local. Un nom publié est un nom de fichier simple (`[\w.-]+`) : un jeton qui finit comme un script mais porte autre chose (`--cle=VALEUR.js`, `--reporter=x.js,`) est un **argument avec sa valeur** — il est écarté, valeur comprise (revue de #6038). Un hook dont la commande ne nomme aucun script (prompt, appel http) est publié avec une liste de scripts vide — l'absence est le signal. La clé **manque** quand `settings.json` n'a pas pu être lu : hooks non mesurés, jamais « aucun hook câblé ».

```powershell
# Lecture seule (dry-run par défaut) : rend le snapshot en JSON sans écrire
python scripts/diagnostic/config-view.py

# Publication (tâche horaire : scripts/scheduling/install-config-view-publisher-schtask.ps1)
python scripts/diagnostic/config-view.py --write
```

### `config-view-fleet.py`

Vue agrégée de **dérive de consensus** sur les snapshots publiés par `config-view.py` (case 18) : une ligne par machine du manifeste, états `frais` / `en-retard` / `absent` / `illisible` au seuil de 120 min (2 ticks horaires manqués). Parmi les machines fraîches seulement, chaque clé jugée (env whitelistée hors observe-only, `permissions.mode`, `outputStyle`/`effortLevel`, drapeaux) prend pour valeur flotte celle d'une **majorité stricte** (≥2 porteurs) — sauf `permissions.deny`, jugé par **inclusion** du canon `ENSURE-list` (`permissions.deny` de `.claude/configs/settings.template.json`, `--template`) : une entrée canon **manquante** est une dérive, une entrée locale **ajoutée** (ex. `ScheduleWakeup`) n'en est pas une (#5162) ; template illisible → repli sur l'égalité de consensus, dit dans `summary.denyJudgedBy`. `summary.denyMissingCanon` nomme **l'entrée canon manquante et les sièges qui la manquent** (`{entrée: [sièges]}`, `null` quand la règle n'était pas l'inclusion — rien n'a alors été mesuré) : le consommateur sépare « le canon a avancé devant la flotte » (la même entrée manque partout) de « ces sièges sont périmés » (entrées différentes par siège) ; la table nomme l'entrée manquante de la même façon. Une clé **sans majorité** (2 sièges en désaccord, 2-2, flotte partagée) est rendue `SANS MAJORITE` avec ses comptes de valeurs — jamais certifiée saine (review B1 PR #4764). `ANTHROPIC_BASE_URL` est observe-only : rapportée par machine, jamais jugée (#4347). `model` l'est aussi (#5510, décision ai-01 23/12) : publié par siège (`machines[].config.model`), jamais une dérive ni un split — le modèle d'un siège appartient au mainteneur (demande ou `/model`), jamais écrit par une lane ; les identifiants `env:ANTHROPIC_DEFAULT_*_MODEL` restent jugés. Une valeur **déclarée** comme choix de siège (`machines.<machine>.choices` du manifeste, clés nommées comme le juge le lecteur — `env:KEY`, `outputStyle`, `effortLevel`, `permissions:mode`, `flag:name` ; un `model` déclaré est sans effet, #5510 — #5277) et **portée** par le siège est rendue `choisi` dans la colonne DERIVE (`machines[].chosenKeys` en JSON) et n'est jamais une dérive ; elle vote toujours dans le consensus (valeur légitime de flotte). Une déclaration que le siège ne tient plus (valeur réelle différente) reste une dérive, une clé absente reste une dérive, et un choix ne lève jamais la règle ENSURE-list de `permissions.deny`. Exit fail-closed : `0` tout frais sans dérive ni split · `1` machine en retard/absente/illisible, OU dérive, OU clé sans majorité · `2` instrument. Le consommateur case 19 distingue les trois causes d'exit 1 via `--json` : `summary.driftingMachines` (dérive), `summary.splitKeys` (désaccord flotte sans coupable), champs de fraîcheur (sièges non publiants).

Depuis #6033 les **hooks câblés** sont jugés comme `permissions.deny`, par **inclusion** du canon du template (le bloc `hooks` de `.claude/configs/settings.template.json`, lu par le **même** lecteur que le producteur — une seule définition de ce qu'est un hook) : un hook canon **manquant** sur un siège est une dérive sous la clé `hooks`, un hook local **ajouté** n'en est pas une (le déploiement ajoute, il ne retire jamais) ; les hooks ne sont **jamais** jugés par consensus — deux sièges peuvent légitimement porter des ensembles de hooks différents. L'identité jugée est la paire `(événement, nom de fichier du script)` en minuscules, le matcher n'est jamais jugé (le déployeur juge par événement et l'ignore) ; `Ensure-FleetHooks` compare lui la **signature complète** de la commande : les deux coïncident sur toute commande que le déploiement écrit, et diffèrent sur un hook câblé à la main qui lance un script homonyme depuis un autre chemin, un autre interpréteur ou avec des arguments — limite délibérée (seuls les noms quittent un siège, condition 6 de #6033). `summary.hooksJudgedBy` dit la règle (`canon-inclusion` ; `template-unreadable` : template illisible → les hooks ne sont pas jugés du tout, `summary.hooksMissingCanon` vaut alors `null` ; `no-quorum` : moins de 2 sièges frais → rien n'est jugé non plus, même `null`), `summary.hooksMissingCanon` nomme le hook canon manquant et les sièges qui le manquent, et `summary.hooksNotMeasured` nomme les sièges dont le snapshot **ne porte pas** de section hooks (un producteur antérieur à #6033, ou un siège dont `settings.json` n'a pas pu être lu) : leurs hooks n'ont pas été lus, rien n'est affirmé manquant, et le siège n'a pas de passe-droit — il dérive, sous **sa propre clé** `hooks-non-mesure` (jamais `hooks` : un hook manquant et un hook non lu ne se confondent pas), nommé `NON MESURE` dans la table. Le canon du template se lit avec `utf-8-sig` (BOM PowerShell 5.1), comme le manifeste.

```powershell
# Table : une ligne par machine attendue du manifeste
python scripts/diagnostic/config-view-fleet.py

# Sortie machine-readable (summary + splits + machines[].driftKeys)
python scripts/diagnostic/config-view-fleet.py --json
```

### `run-fleet-view-check.py`

Consommateur planifié de case 19 (#3833 / #603) : lance **les deux** lecteurs agrégés en processus (`session-view-fleet.py` + `config-view-fleet.py`), capture leur `--json`, et écrase **un seul** fichier de verdict (défaut `~\.roo-state-manager\fleet-view\last-check.json`, écriture atomique). Par lecteur, le verdict ne garde que ce qu'une alerte doit nommer : les sièges non frais (`machine`, `state`, `ageSeconds`), les machines qui dérivent (`driftKeys`) et les clés sans majorité stricte (`splitKeys`) — les trois causes d'exit 1, gardées distinctes. Verdict du fichier : `green` (les deux lecteurs exit 0) · `attention` (au moins un exit 1 — le run a réussi) · `instrument` (exit 2 ou JSON illisible — rien n'a été mesuré, fail-closed). Code de sortie : `0` quand un verdict est enregistré, `2` sur échec d'instrument — un run « attention » reste vert côté tâche planifiée. Canal silencieux (#3833) : le consommateur ne poste jamais sur un dashboard, une lane lit le fichier.

```powershell
# Un passage : deux lecteurs, un fichier de verdict
python scripts/diagnostic/run-fleet-view-check.py

# Tâche horaire (60 min, sans elevation) : scripts/scheduling/install-fleet-view-check-schtask.ps1
python scripts/diagnostic/run-fleet-view-check.py --out .tmp/last-check.json
```

### `scan-duplicate-tool-use.py`

Détecte la signature du bug harness #3276 (même `tool_use` émis puis exécuté deux fois — fork en deux nœuds transcript distincts) qui produit des effets de bord dupliqués (ex. 2 issues GitHub créées pour 1 seule intendue : CoursIA #13089/#13090, récidive #13108/#13109).

*   **EMIT_FORK :** le même id de bloc `tool_use` émis sur ≥ 2 nœuds à uuids DISTINCTS (le fork transcript ; lien parent-enfant rapporté quand présent).
*   **EXEC_DOUBLE :** ≥ 2 `tool_result` à uuids distincts pour un même id `tool_use`, avec contenu DIFFÉRENT — vraie double exécution.
*   **EXEC_COPY** (`--strict` uniquement) : ≥ 2 `tool_result` à uuids distincts au contenu identique — artefact de copie probable.

Ground truth structurel (vérifié sur transcripts réels, 2026-08-26 — ne pas régresser vers ces faux positifs) :

*   *Un nœud par content block* : une réponse assistant API est décomposée en un nœud par bloc (thinking → text → tool_use…), tous partageant le même `message.id`. « Deux nœuds même `message.id` » est la **norme**, pas la signature du bug.
*   *Ré-écriture au resume/fork* : reprendre une session ré-appende verbatim des plages antérieures — mêmes nœuds, **mêmes uuids**. Le scanner déduplique par uuid (comptés dans `rewritten nodes`) : ces copies ne sont PAS des ré-exécutions.

Le correctif racine est côté runtime Claude Code — ce scanner est l'instrumentation de détection, pas le fix. Tant que #3276 est ouverte, toute lane publiant des issues depuis un harnais Claude Code doit post-verify chaque `gh issue create` (re-lister le titre ~15 s après, supprimer la copie byte-identique vierge).

```powershell
# Scan complet des sessions locales (~/.claude/projects)
python scripts/diagnostic/scan-duplicate-tool-use.py

# Une session précise (ex. vérifier un transcript suspect)
python scripts/diagnostic/scan-duplicate-tool-use.py --file "<chemin>/session.jsonl"

# Sortie machine-readable (CI, scheduler) — exit 0 propre / 2 findings
python scripts/diagnostic/scan-duplicate-tool-use.py --json

# Validation autonome (fixture synthétique signature #3276)
python scripts/diagnostic/scan-duplicate-tool-use.py --selftest
```

### `census-semantic-search-calls.py`

Recensement **lecture seule** des appels réels de recherche sémantique d'un siège (#5564 — bilan rétrospectif demandé par le user le 20/12). Pour chaque appel à `codebase_search` et à `roosync_search` (mode `semantic`) dans `~/.claude/projects/**/*.jsonl` — journaux de sous-agents compris — relève l'appel (date, siège, session, origine du tour, paramètres, profil de la requête), le rendu (erreur, mode rendu, nombre de résultats, collection, variante servie, écrivain, repli, budget de rappel, chemins retournés, statut `codebase_search`) et la suite du tour (outils suivants du tour — le **tour entier** par défaut, `--window N` borne à N appels —, résultats touchés ensuite).

- **Étendue** : #5564 porte le mode sémantique — tout `codebase_search`, et les `roosync_search` dont l'action est `semantic`. Les autres modes de `roosync_search` sont comptés, pas jugés (hors du rang des appels du périmètre dans le tour).
- **Un tour commence à une invite** : enregistrement « user » qui n'est ni résultat d'outil ni avis machine (méta, notification de tâche, message d'une session paire, écho de shell). Le champ `turnOrigin` du harnais nomme l'origine du prompt (`human`, `scheduled`, `task_notification`, `peer`) ; sans lui (journaux anciens), la première balise du texte décide, et le résumé dit combien d'invites ont été décidées ainsi. Les appels vus avant la première invite de la fenêtre restent dans le tour 0 (origine inconnue) et sont exclus du compte des tours à plusieurs recherches.
- **Nœuds réécrits** : même uuid = même enregistrement ré-appendé (artifact de reprise, voir `scan-duplicate-tool-use.py`), réduit à sa première occurrence, fichiers confondus ; un même uuid au contenu différent est compté (`uuid collisions`). Un `tool_use` et son `tool_result` s'apparient d'un fichier à l'autre ; un appel dont le tour s'est clos avant son résultat est relu à l'arrivée du résultat.
- **Proposition, pas verdict** : `ERREUR` | `ILLISIBLE` | `SANS-RESULTAT` | `INDECIS` | `ZERO-RESULTAT` | `RESULTAT-UTILISE` | `AUTRE-CHEMIN` | `SANS-SUITE` — les étiquettes HIT / MISS de #5564 se décident en revue, puis se contrôlent contre le journal. `ERREUR` couvre un appel marqué en erreur **et** un `codebase_search` auquel l'outil a répondu sans recherche servie (statut autre que `success` : collection absente, backend injoignable) — même rendu avec `isError: false` (`collection_not_found`). `INDECIS` est la proposition d'un `codebase_search` au statut absent ou non-texte : elle suit `served()` — ce statut n'est compté ni comme servi ni comme zéro (revue ai-01 de rx#5578, P2). `zero_result` et `zero_with_directory_prefix` ne comptent que les recherches **servies** (hors erreur, statut `success` pour `codebase_search` ; un statut absent ou non-texte est indécis et n'est compté ni comme servi ni comme zéro ; un `roosync_search` servi par son repli texte — `fallback_used: true` — compte comme servi, le résumé le dit dans `by_returned_mode` et `fallback_true`, et chaque enregistrement porte `returned_mode`) et le résumé compte à part les `codebase_search` non servis (`codebase_search not served`). Les statuts connus sont ceux du classifieur d'erreurs de l'outil (`search-error-classifier.ts`), plus `error`. **Fenêtre de suite** : `--window N` borne les appels lus après chaque recherche à N ; sans lui, tout le tour jusqu'à l'invite suivante — une fenêtre fixe tronquait la suite des longs tours (`MISS-NON-TROUVÉ` surreprésenté, revue ai-01 de rx#5569). Coût du tour entier : O(recherches × appels du tour) entrées de suite dans `calls.jsonl` (mesuré siège po-2026 : 1 901 entrées pour 54 appels du périmètre, max 157 par appel, fichier 221 Ko → 402 Ko) ; `--window N` borne un tour très long.
- **#1785, comptes seuls** : le défaut n'imprime que des compteurs ; toute catégorie issue des données (origine du tour, mode rendu, étiquette de pertinence, index, statut, hôte) est ramenée à une valeur connue ou agrégée en `other` — une chaîne brute n'est jamais une clé. `--table` ajoute une ligne par appel du périmètre (requête coupée à `--query-chars`). `--out` écrit les enregistrements complets (requêtes, paramètres coupés, chemins et titres de tâche retournés, cibles des appels suivants, siège) dans `calls.jsonl` et `summary.json`, **écrasés** dans le répertoire donné ; `summary.json` porte `window` = `"whole-turn"` ou la borne de `--window`, et chaque enregistrement + `summary.seat` portent le **siège** (`--seat`, défaut `COMPUTERNAME` en minuscules, sinon le nom d'hôte) — volet « par siège » du livrable 2. Rien d'autre d'un transcript n'est imprimé.
- **Sélection** : `--project` retient les répertoires dont le nom contient la chaîne (répétable ; défaut : tous les projets) ; ne sont lus que les journaux modifiés depuis `--since` (défaut : il y a 30 jours, UTC) et horodatés jusqu'à `--until` (défaut : aujourd'hui). La date de modification est une heuristique : un journal restauré avec une ancienne date est manqué.
- **Robustesse** : un fichier illisible en entier est compté (`unreadable`), jamais lu comme vide ; un enregistrement dont l'horodatage est absent ou illisible est sauté et compté (`unreadable timestamps`), jamais daté au hasard ; un pied d'outil mal formé n'est pas une lecture.
- **Exit codes** : `0` mesuré (racine lisible, avec ou sans appels) / `2` rien mesuré (répertoire des projets illisible, aucun journal sélectionné, ou `--since` postérieur à `--until`).

```powershell
# Comptes des 30 derniers jours, journaux du projet roo-extensions
python scripts/diagnostic/census-semantic-search-calls.py --project d--Dev-roo-extensions

# Une ligne par appel du périmètre sémantique (requête coupée à 90 caractères)
python scripts/diagnostic/census-semantic-search-calls.py --project d--Dev-roo-extensions --table

# Enregistrements complets hors dépôt (calls.jsonl + summary.json)
python scripts/diagnostic/census-semantic-search-calls.py --project d--Dev-roo-extensions --out D:/Evidence/search-census

# Suite du tour bornée à 12 appels (défaut : le tour entier) et siège explicite
python scripts/diagnostic/census-semantic-search-calls.py --project d--Dev-roo-extensions --window 12 --seat myia-po-2026
```

### `audit-stale-mcp-disables.py`

Audit **lecture seule** des désactivations MCP fantômes de `~/.claude.json` (#4195, volet 3). L'emplacement `projects[<workspace>].disabledMcpServers` est indexé par le chemin absolu du workspace : après un déménagement (`C:\dev`→`D:\Dev`), la désactivation ne s'applique plus et le MCP est **réactivé silencieusement** (incident po-2024 09/10 : fenêtre OAuth ouverte sans demande, consigne user « svp ne faites pas ça »). Le résidu est invisible de l'intérieur d'une session.

- **STALE-GHOST** — clé `projects[chemin]` dont le chemin n'existe plus ET qui porte des `disabledMcpServers` (exit 2).
- **ACTIVE** — clé de chemin existant portant des désactivations (état légitime, informatif — c'est le contrôle gratuit d'ouverture de session, volet 1 de #4195).
- **CASE-MISMATCH** (#5445) — une liste de désactivation existe sous **une** casse de la lettre de lecteur et pas sous l'autre (`c:/dev/roo-extensions` sans `C:/dev/roo-extensions`) : la liste est lue par l'orthographe exacte de la clé, et un tir planifié voit la majuscule — il n'est pas protégé (exit 3 ; un STALE-GHOST reste prioritaire à 2). Remède : poser la même liste sous les deux casses.

```powershell
# Audit de ~/.claude.json
python scripts/diagnostic/audit-stale-mcp-disables.py

# Sortie machine-readable / fixture synthétique — exit 0 propre / 2 stale-ghost / 3 case-mismatch / 1 erreur
python scripts/diagnostic/audit-stale-mcp-disables.py --json
python scripts/diagnostic/audit-stale-mcp-disables.py --selftest
```

### `verify-fleet-manifest.py` (#2416 — prototype « fleet extension manifest »)

Vérification **lecture seule** du siège Claude Code de la machine contre le manifeste déclaratif `.claude/configs/fleet-manifest.json` (pattern source : devstack `pi-packages.json`). Le manifeste déclare l'état attendu (`required` / `allowed` / `retired`) ; le vérificateur lit les **trois emplacements** d'état MCP de `~/.claude.json` (#3137) — dont l'emplacement 3 `projects[<path>].disabledMcpServers`, qui **prime** sur l'activation. Complément de `audit-stale-mcp-disables.py` (qui audite les chemins fantômes en détail) : ici on compare à l'état attendu flotte, là-bas on détecte les résidus de déménagement.

- **MANIFEST_UNKNOWN / MISSING_REQUIRED / REQUIRED_DISABLED / REQUIRED_DENIED / RETIRED_PRESENT** (exit 2) — la machine ou sa config vivante dévie du manifeste. `required` est vérifié sur la **seule location 1** (user-scope, le contrat de `semantics.required`) — une install workspace-scope sous un autre projet ne le satisfait pas (#4336, réserve (A) de #4338) ; `retired` et les résidus restent mesurés sur l'union des locations 1+2+4 de **tous** les projets connus de `~/.claude.json` (#4904). `REQUIRED_DENIED` = un serveur requis **coupé sur intention** par la clé `deniedMcpServers` d'un fichier settings (#6089, voir `denied_mcp_servers.py` ci-dessous).
- **UNEXPECTED_SERVER** (warn ; exit 2 avec `--strict`) — serveur hors inventaire, jugé sur la location 1 et sur les locations 2 et 4 du **seul workspace vérifié** (`--workspace`). Un serveur déclaré par le `.mcp.json` d'un projet **voisin** n'est pas un finding de ce workspace : le conseil « add to allowed, or remove » ne doit pas prescrire un geste sur l'état d'une autre lane (#4917).
- **GHOST_DISABLE_PATH / DISABLE_OF_UNINSTALLED** (warns ; exit 2 avec `--strict`) — désactivations sous chemin disparu (#4195), désactivation résiduelle d'un serveur non installé.
- **DENIED_ENTRY_UNREADABLE** (warn) / **DENIED_STATE_UNREADABLE** (erreur) — une entrée de `deniedMcpServers` d'une forme que le lecteur ne traduit pas en nom de serveur (`serverCommand`, `serverUrl`), ou un fichier settings illisible : l'état des coupes est rapporté, jamais supposé (#6089).

```powershell
# Vérifier la machine courante (machine = COMPUTERNAME, workspace = cwd)
python scripts/diagnostic/verify-fleet-manifest.py

# Machine / workspace / config explicites, sortie JSON, warns bloquants, fixture synthétique
python scripts/diagnostic/verify-fleet-manifest.py --machine myia-po-2024 --json
python scripts/diagnostic/verify-fleet-manifest.py --strict
python scripts/diagnostic/verify-fleet-manifest.py --selftest
```

**Exclusion `claude.ai`** (mesurée au rollout #4336, ai-01 26/10) — un **connecteur** claude.ai désactivé pour un workspace apparaît dans `disabledMcpServers` mais **jamais** dans `mcpServers` (son registre est `claudeAiMcpEverConnected`) : sans exclusion, `DISABLE_OF_UNINSTALLED` se déclenche sur tout siège ayant éteint un connecteur, et `--strict` en fait une erreur. Le même nom reste signalé tant qu'**aucune** entrée de registre ne le porte (résidu réel) — la paire est testée des deux côtés.

**Décision de câblage (#4336)** — contrôle **au pré-vol de session**, pas en CI : `executor-preflight.ps1` lance le vérificateur en lecture seule (**0,117 s médiane sur 5 runs ai-01**, même posture WARN-never-block que `[OAUTH-EXPIRED]`/`[DENY-FALLBACK]`). La CI ne peut pas le faire : la dérive porte sur le `~/.claude.json` **d'un siège**, qu'un runner GitHub n'a pas — un job CI n'exécuterait que `--selftest`, déjà couvert par `executor-preflight-manifest.Tests.ps1` (9 tests, dont 4 qui **exécutent** le vérificateur).

### `../transcript/Find-DuplicateToolUse.ps1` (PR #3498)

Variante PowerShell du même détecteur, ajoutée post-#3278. Mêmes signatures (`EMIT_FORK` / `EXEC_DOUBLE` / `EXEC_COPY`) sur un transcript unique, avec sortie `Object` / `Json` / `Summary` — utile quand le harnais cible est Windows natif (`powershell`) et que le Python n'est pas disponible. Tests Pester dans `scripts/testing/unit/Find-DuplicateToolUse.Tests.ps1` (12/12 verts).

```powershell
# Walk tous les transcripts sous ~/.claude/projects
Get-ChildItem ~/.claude/projects/*/*.jsonl | ForEach-Object {
    powershell -ExecutionPolicy Bypass -File scripts/transcript/Find-DuplicateToolUse.ps1 `
        -Path $_.FullName -OutputFormat Summary
}
```

Les deux outils sont **complémentaires**, pas redondants : le scanner Python fait le balayage de masse (exit codes CI-friendly), le script PowerShell est l'analyseur forensic d'un transcript précis (sortie structurée pour triage).

### `scan-approval-waits.py`

Instrument **côté transcript** des attentes d'approbation malgré bypass (#4214, mandat user 15/10). Apparie chaque `tool_use` Bash/PowerShell avec son `tool_result` dans `~/.claude/projects/**/*.jsonl` : entre les deux il n'y a **aucune génération modèle** (l'appel API suivant n'a lieu qu'après retour du résultat), donc l'écart = attente d'approbation + exécution + overhead client. Complément de `tool-gap.py` côté hub (claudish#474) : le hub voit l'écart mais pas la ligne de prompt ; le transcript porte la commande et sa forme.

- **Formes classifiées :** `composed-cd` (composé commençant par `cd` — forme dominante flotte, médiane 121 s des deux côtés), `composed`, `rm-rf`, `wsl`, `elevated`, `multiline`, `plain`.
- **Réduction de secrets (volet 1b + follow-up c.27) :** tout extrait de commande passe un réducteur avant sortie — `sk-`, `ghp_`/`gho_`/`ghu_`/`ghs_`, `Bearer`, `x-proxy-key`/`x-api-key`, familles d'assignation `*api_key*`/`*token*`/`*secret*`/`*password*` **insensibles à la casse** y compris formes drapeau (`--token=`), et **crédentials d'URL** (`scheme://user:pass@host` → `scheme://[REDACTED]@host`) : le **nom** reste, la **valeur** devient `[REDACTED]`, valeur quotée masquée entière (`"k1 k2"`) — la réduction précède la troncature pour qu'un extrait coupé ne fuie jamais une valeur partielle. Sortie collable sur dashboard/issue/PR par construction. Faux positifs possibles (ex. `--max-tokens=4096` masqué) : coût d'affichage seulement, assumé.
- **Déduplication resume :** mêmes uuids re-appendés = copies, sautées (comptées `rewritten nodes`) — même ground truth que scan-duplicate-tool-use.py.
- **Adjudication `--hook-log` (volet 3b) :** joint chaque finding au journal du hook `log-tool-start.js` (clé `(session_id, tool, commande brute)` + fenêtre) → `pre_exec_s` (approbation + overhead) / `exec_s` (exécution), étiquette `approval|exec`. Contrôle positif requis avant toute conclusion (dispatch c.28 : une commande délibérément soumise à approbation doit montrer `pre_exec_s` > 0).
- **Limite explicite :** l'écart ne départage PAS approbation vs exécution sans `--hook-log` (un `npx vitest run` de 320 s est une exécution) — le corpus headless (volet 2 de #4214) borne le plateau, la jointure tranche.

```powershell
# Fenêtre 24 h, seuil 120 s, top 30 par écart décroissant
python scripts/diagnostic/scan-approval-waits.py --min-wait 120 --since-hours 24 --top 30

# Sortie machine-readable — exit 0 propre / 2 findings
python scripts/diagnostic/scan-approval-waits.py --json

# Validation autonome (fixtures synthétiques)
python scripts/diagnostic/scan-approval-waits.py --selftest
```

### `detect-approval-stalls.py`

Détecteur **live** des sessions gelées en attente d'approbation (#4243, volet 3 — priorité user 18/10 : 2-3 agents gelés/jour, dont ~16 h sur ai-01:CoursIA). Tandis que `scan-approval-waits.py` mesure **a posteriori** les écarts refermés, celui-ci répond à la question opérationnelle : **qu'est-ce qui est bloqué MAINTENANT ?** Signature : dernier `tool_use` shell du transcript **jamais refermé** par un `tool_result` en fin de fichier — pendant l'attente silencieuse, plus rien n'est écrit dans le JSONL, donc le mtime du fichier date le début du gel. L'agent ne sait pas qu'il attend ; le cron suivant ne le débloque pas ; ce détecteur rend le gel visible depuis n'importe quel siège (ou sur transcripts copiés d'un incident).

- **Fenêtre active** (`--active-hours`, défaut 168) : seuls les fichiers modifiés dans la fenêtre sont lus — une session gelée n'écrit rien, son mtime EST le début de l'attente. Un gel de 16 h ou 3 j reste dans la fenêtre par défaut.
- **Seuil** (`--min-minutes`, défaut 10) : sous le seuil, une queue fraîche (tour en cours) n'est pas signalée ; un timeout d'exécution flotte est ≤ 600 s, donc 10 min ne confond pas une exécution longue avec une attente.
- **Adjudication `--hook-log`** (jointure #4214, optionnelle) : un marqueur d'exécution `log-tool-start.js` à/après le `tool_use` → `executing` (lag de transcript) ; pas de marqueur → `waiting-suspected`. Sans `--hook-log`, toute queue pendante = `waiting-suspected`.
- **Sidechains orphelines → `abandoned`** (nit review #4245, cas réel `2d17885a`) : un `tool_use` sidechain qui pend alors que la session **parente** a écrit après lui = sous-agent orphelin — personne ne répondra jamais, mais la queue lisait « live » jusqu'à la sortie de la fenêtre 168 h (des jours). Jointure même-fichier (les sidechains vivent dans le JSONL parent, flag `isSidechain` par enregistrement) : activité parent après le `tool_use` → `abandoned`. Signalé pour visibilité, compteur séparé, **ne déclenche pas l'exit 2** (comme `executing`).
- **Processus mort → `abandoned-process`** (facette détecteur #4243, demande ai-01 27/10) : la queue pendante d'une session dont le **processus n'existe plus** est textuellement identique à celle d'une session gelée — c'est justement la définition d'un gel, rien n'est écrit. L'ancienne version ré-annonçait donc la même session morte à chaque tick, aussi longtemps que le fichier restait dans la fenêtre mtime (cas rapporté : une session du 24/10 encore annoncée le 27/10). La vivacité se lit dans la **table des processus**, pas dans le transcript : *une attente créée à T ne peut être répondue que par un processus qui existait à T et tourne encore*. Aucun processus Claude vivant né à/avant T → l'attente est **morte** : classée `abandoned-process`, **enregistrée une seule fois** dans `~/.roo-state-manager/detect-approval-stalls/classified.json` (écriture atomique, rétention 30 j, clé = hôte + session + horodatage + outil — une nouvelle attente de la même session reste donc signalable), puis **plus jamais re-signalée** (compteur `already_classified`, et le tick suivant ne l'imprime plus). Au moins un processus né à/avant T → l'attente est **peut-être vivante** et continue de signaler : la jointure est **par hôte, pas par session**, donc la règle **prouve la mort** et ne peut que manquer de prouver la vie. Cette asymétrie est délibérée — une alerte en trop coûte une ligne, un gel manqué coûte une lane. **Limites avouées** : un transcript copié scanné sur un autre siège donne `unknown` (jamais `dead`) — appliqué par la règle *un `--root` autre que `~/.claude/projects` local force `unknown` quand la table des processus est celle de l'hôte* (review #4397 pt 2) ; une table illisible (énumération en échec) donne `unknown` = comportement d'avant, conservateur. **Une ligne de table indatable ne compte pas comme « aucun processus vivant »** (review #4397 pt 1) : la fraction 7 chiffres du format PowerShell `o` est tronquée à 6 (lisible sur tout Python, `fromisoformat` ≤ 3.10 n'acceptant que 3 ou 6), et une ligne qui reste illisible dégrade **toute la table** en `unknown` — jamais `[]`. Les deux sont le **défaut**, sans flag. **Une énumération qui imprime sans imprimer une seule ligne `pid|début` ne vaut pas mieux** (suite W1 de la review #4397) : rc=0 avec une sortie inexploitable rendait `[]`, donc « aucun processus vivant », donc tout `dead` — elle rend désormais `unknown` ; une sortie **vide** reste une table vide légitime (tick planifié sur un siège sans session vivante). Seams de test, non exposés en CLI : `STALL_DETECTOR_LIVE_PROCESSES` (`none` ou `pid@epoch,...`) et `STALL_DETECTOR_STATE_DIR` — une valeur mal formée du premier dégrade en `unknown` au lieu de crasher le tick.
- **Vivacité par session → `abandoned-process` (#6097)** : la règle par hôte ci-dessus ne prouve que la **mort** — « aucun processus Claude vivant né à/avant T » ne dit rien de **laquelle** des sessions est gelée. Sur un siège où plusieurs sessions restent ouvertes, il y en a toujours une : une session **arrêtée volontairement** (cas rapporté 01/01 sur `myia-po-2025` : une lane a arrêté sa session au milieu d'un `sleep 40`) continuait donc d'être annoncée comme gelée. Le client garde **un fichier par processus** — `~/.claude/sessions/<pid>.json` — nommant la session qu'il porte (`sessionId`) et le début de son processus (`procStart`) : l'appariement se **lit**, il ne se devine plus. *Une attente dont la session n'a plus de processus vivant est `abandoned-process`, quoi que fassent les autres sessions du hôte.* Mesuré sur `myia-web2` (02/01) : les entrées des processus **morts restent** dans le dossier (3 entrées périmées) — c'est ce qui fait de « le processus de cette session n'existe plus » une **preuve** et non une supposition ; `procStart` est une **chaîne décimale** d'unités de 100 ns depuis 1601 (un nombre JSON perdrait la précision au-delà de 2^53) ; le fichier `.key` voisin n'est **jamais** ouvert ; et `status` (`busy` / `idle` / absent) ne nomme **aucune** attente d'approbation — aucune valeur de ce type n'a été observée — donc il ne participe **pas** au verdict. Une session **absente** du registre n'est une preuve de mort que si le registre couvre **tous** les processus clients vivants du hôte : un client plus ancien n'écrit aucun fichier et s'y cacherait — la règle par hôte reste alors en vigueur. Un pid **réutilisé** n'est pas une preuve de vie, et un processus né **après** l'attente ne peut pas l'avoir créée. Seam : `--sessions-dir` ou `STALL_DETECTOR_SESSIONS_DIR` (défaut `~/.claude/sessions` ; la valeur `off` désactive la lecture).
- **Seuls les clients comptent dans la table** (revue de #6110, ai-01 02/01) : une seule règle pour les deux plateformes — le binaire `claude`, ou un interprète qui lance le script du client (`claude-code/cli.js`, ou son lien `claude`). Les serveurs MCP du siège (`node.exe` sous `~/.claude/mcp-runtimes/`) étaient comptés comme clients vivants — **26 des 43** sur ai-01 — parce que leur chemin contient `.claude` : ils ne peuvent répondre à aucune attente, et comptés ils empêchaient le registre de jamais couvrir l'hôte. Est écarté de même le helper de recherche de l'IDE : sur un poste VS Code, l'IDE lance le binaire `claude.exe` avec `rg --ant-search-server` (mesuré `myia-web2` 02/01 : deux lignes, parent = pid client) ; compté, il maintenait « peut-être vivante » toute attente créée après son lancement. Une table laissée vide par ces retraits est une vraie réponse (aucun client vivant), pas une énumération en échec.
- **La ligne de commande se lit entière, guillemets compris** (revue de #6110, ai-01 02/01) : la règle coupait la ligne sur les espaces, alors qu'une vraie ligne Windows **porte ses guillemets** (`"node" "C:\…\claude-code\cli.js"`, `"C:\Program Files\nodejs\node.exe" "…\cli.js"`) et qu'un chemin **contenant une espace** se trouvait coupé en deux. Le client était alors lu « pas un client », il **sortait de la table**, et son attente était retirée comme `abandoned-process` pendant que la session vivait (siège à l'ancienne installation npm). Le script est donc cherché dans la **ligne entière** (`claude-code/cli.js`), et chaque jeton est comparé **sans ses guillemets** ; les serveurs MCP et le helper de l'IDE répondent toujours `False` (mesuré : `myia-web2` 02/01 — 14 lignes énumérées, 2 clients, **delta de classement nul** ; les formes guillemétées sont couvertes par le cas m) de l'autotest).
- **L'attente d'un sous-agent appartient à la session propriétaire** (revue de #6110) : un sous-agent écrit son transcript sous `<session>/subagents/agent-<id>.jsonl` ; le nom du fichier n'est aucune session que le registre connaisse. Appariée au nom du fichier, l'attente d'un sous-agent gelé dans une session **vivante** était retirée comme morte, et n'était plus jamais signalée (mesuré ai-01 : 84 des 120 transcripts du siège sont des sous-agents). L'appariement se fait avec le dossier au-dessus de `subagents`, et la ligne nomme cette session (`<projet>/<session>/agent-<id>`) ; le nom du fichier reste la clé.
- **Signal dashboard `--dashboard`** (#4243 attendu 3) : quand des stalls **en attente** sont trouvés, `--dashboard` poste une note WARN sur le dashboard de la lane (`workspace` par défaut) via le chemin JSON-RPC canonique des bots (`initialize` → `initialized` → `tools/call roosync_dashboard append`, pattern `Publish-FleetNote` du mcp-chain-watchdog). `messageId` idempotent (hôte + empreinte des stalls + bucket 15 min — un scheduler qui tique dans un incident converge vers UNE note par bucket) ; best-effort — un échec de signal n'altère **jamais** l'exit code ; `executing`/`abandoned`/`abandoned-process` ne signalent pas. **Le corps de la réponse `tools/call` est lu** : un `result.isError` derrière un HTTP 200 échoue la note (framing SSE toléré ; un corps non-JSON-RPC ne l'échoue pas — seule une erreur explicite compte). Bearer : `--dashboard-bearer` ou env `MCP_PROXY_BEARER` ; URL : `--dashboard-url` ou env `MCP_PROXY_BASE_URL` (défaut `https://mcp-tools.myia.io`). **L'activation planifiée (cron, câblage bearer) reste au coordinateur.** Délai par requête : `--dashboard-timeout` (défaut 10 s).
- **Activation planifiée : `run-approval-stall-detector.ps1`.** Le lanceur lit `MCP_PROXY_BEARER` et `MCP_PROXY_BASE_URL` dans le `.env` du bot au moment de l'exécution (même source et même parseur que `mcp-chain-watchdog.ps1`). Il les place dans l'environnement de son seul processus : le jeton n'apparaît ni dans la définition de la tâche, ni dans le journal. Défauts calés pour un tick toutes les 2 h :
  - `-ActiveHours 6` : une queue gelée sort de la fenêtre après environ trois ticks. Une fenêtre fermée ou une session morte n'est donc pas ré-annoncée pendant une semaine, ce que ferait le défaut de 168 h, une note par tick.
  - `-MinMinutes 15`.
  - `-DashboardTimeout 60` : sur le chemin proxifié, les appels dashboard de plus de 5 s avaient une médiane de 23 s le 19/10, et une note de test à 10 s a été perdue.

  Journal : `outputs/stall-detector/stall-detector.log`. Chaque tick y écrit une ligne d'en-tête (horodatage, code retour, état du signal), suivie de la sortie du détecteur. Code retour : celui du détecteur. `-DryRun` lance la détection sans signal et dit si le jeton a été trouvé.
- **Réduction de secrets** : extraits de commande passés par le même réducteur que `scan-approval-waits.py` (source unique, chargée par chemin) — collable sur dashboard par construction.
- **Exit codes** : 0 propre / 1 erreur / 2 stalls **en attente** (avec `--hook-log`, une queue adjudiquée `executing` ne déclenche pas l'exit 2 — lag de transcript ≠ gel ; idem `abandoned` et `abandoned-process`) — un scheduler peut se contenter du code retour. Le JSON expose les compteurs `waiting`/`executing`/`abandoned`/`abandoned_process`/`already_classified`.

```powershell
# Balayage du siège (défauts : ~/.claude/projects, seuil 10 min, fenêtre 7 j)
python scripts/diagnostic/detect-approval-stalls.py

# Transcripts d'incident copiés localement (ex. session 2d17885a d'un autre siège)
python scripts/diagnostic/detect-approval-stalls.py --root <dossier> --min-minutes 5

# Registre de sessions du client (défaut : ~/.claude/sessions) -- appariement par session (#6097)
python scripts/diagnostic/detect-approval-stalls.py --sessions-dir <dossier>

# Avec signal dashboard (stalls en attente -> note WARN sur le dashboard de la lane)
python scripts/diagnostic/detect-approval-stalls.py --dashboard --dashboard-bearer <tok>

# Tick planifie (jeton lu dans le .env du bot) ; -DryRun = detection sans signal
powershell -ExecutionPolicy Bypass -File scripts\diagnostic\run-approval-stall-detector.ps1 -DryRun

# Sortie machine-readable / validation autonome
python scripts/diagnostic/detect-approval-stalls.py --json
python scripts/diagnostic/detect-approval-stalls.py --selftest
```

### `classify-machine-usability.ps1` (#4327)

Classifieur **par machine** lancé depuis ai-01, en **lecture seule sur les cibles** : `healthy` / `unreachable` / `reachable-but-unusable`. Le troisième verdict est le sujet : une machine peut répondre sur le réseau et être morte pour le travail — po-2028 s'est bloquée deux fois le 23/10, logon mort 3,5 à 4,5 min après un boot propre, WinRM répondant (~10 s), six demandes d'arrêt acceptées par `wininit` et jamais exécutées. Aucun organe existant ne le dit : `check-all-listeners.ps1` annonce « listener STALE » après 2 h (même ligne sur une machine saine au listener mort), `detect-approval-stalls.py` ne voit que les sessions vivantes et gelées.

- **Entrée décisive : le journal Système de la cible**, pas la latence WinRM. Au moins 5 événements `7031`/`7034` pour des instances de service suffixées `_<5 hex>` (LUID de session) dans la même seconde, dans la fenêtre `[boot+2 min, boot+20 min]` : mesuré 3/3 sur les blocages (T+3 min 28 s, 4 min 31 s, 3 min 38 s, ×6) et 0 sur les trois contrôles négatifs.
- **Latence** : aller-retour `Invoke-Command { 1 }` **authentifié**, anormal au-delà de 3 s sur 2 de 3 sondes (sain mesuré 249-445 ms ; bloqué ~10 s). WS-Identify (non authentifié) est une **reachabilité seule** — un 401 est une réponse, jamais un silence — et ne nourrit aucun verdict de blocage.
- **Barre de liveness à deux moitiés** (spec `ai-01:Maintenance`, 24/10 §2) : heartbeat du listener **plus vieux que 30 min** **ET** aucun append dashboard d'aucune lane de la machine. Une seule moitié fraîche suffit à écarter la corroboration ; une moitié **non mesurée** ne corrobore pas et est nommée (`dashboard-append-unknown`). Auteurs synthétiques exclus de la lecture des dashboards (`system` = condenseur, `listener`, `classifier` — sinon une alerte se corroborerait elle-même au tour suivant).
- **Verdict** : `unreachable` = 5985 **et** 3389 fermés (22 pour les sièges Linux) ; `reachable-but-unusable` = joignable **et** (burst, suffisant seul, **ou** latence anormale **et** les deux moitiés silencieuses) ; sinon `healthy` avec les findings (`listener-stale`, `heartbeat-unknown`, `dashboard-append-unknown`, `driving-channel-slow`, `system-log-unavailable`, `external-4624-logons`…). `heartbeat-unknown` (fichier absent) reste `healthy` + exit 0 **délibérément** : l'absence du fichier est une mesure de l'entrée, et po-2028 vit et publie sans ce fichier (mesuré 25/10) — la replier dans l'exit 3 signalerait une machine qui travaille.
- **Alerte** : un seul `[FLEET-ALERT]` sur le dashboard de la machine **affectée** (cross-post `workspace:Maintenance`), première ligne nommant la machine, corps nommant chaque entrée et son seuil. **Le levier dur n'est pas tiré ici** — il reste à la lane Maintenance (`fleet_remote_reboot.ps1 -Hard`), qui répond sur le même fil.
- **Rejeu** : `-ReplayFile` rejoue un relevé enregistré (même détecteur que le chemin live) et **mesure** le délai de détection depuis la mort de logon enregistrée — rejeu du 23/10 sur la fixture issue du CSV Maintenance : `reachable-but-unusable`, détecté **1,3 min** après le burst, cible 10 min.
- **Exit codes** : 0 tout va bien / 1 une machine injoignable / 2 au moins une `reachable-but-unusable` / 3 mesure incomplète (instrument absent, journal Système illisible sur un siège Windows, **fichier de credential absent/invalide** — il échoue loud avant toute sonde, jamais de repli silencieux sans credential) — jamais « tout va bien » sur une mesure manquante.
- **Tir planifié (RX122)** : `scripts/scheduling/install-usability-classifier-task.ps1` (à exécuter une fois par l'utilisateur, sans élévation) enregistre `Claude-UsabilityClassifier` — 5 min, utilisateur courant, fenêtre cachée (VBS `wscript` de la convention `harden-hidden-tasks`) — avec un fichier de credential DPAPI (`~\.roo-state-manager\winrm-classifier.cred.xml`, `Import-Clixml` via `-CredentialFile`) ; le lanceur `start-usability-classifier.ps1` journalise dans `outputs/scheduling/logs/usability-classifier.log`. L'installation refuse d'enregistrer si `system-log-unavailable` persiste sur **tous** les sièges Windows joignables (le credential ne marche pas). **Une alerte par incident** : l'id `classifier-4327-<machine>-unusable-<boot yyyyMMddTHHmm>` (+ la minute du burst mesuré quand il existe — un second blocage sur le même boot est un incident nouveau) est stable tant que l'incident ne change pas ; la déduplication du post machine est un **état local** sur le siège détecteur (`outputs/diagnostic/state/classifier-incidents.json`, gitignored, écrit seulement après le post accepté, absent/corrompu → on poste, jamais silencieux) et non le fichier du dashboard (qui se condense et ferait défiler l'id hors du fichier vivant) ; le cross-post `workspace:Maintenance` tourne à chaque tir, idempotent par `--message-id <id>-maint`, et une entrée d'état est retirée quand la machine redevient `healthy`. **La tâche ne tire que pendant qu'une session utilisateur est ouverte** (logon Interactive, sans mot de passe stocké) : machine verrouillée/déconnectée = pas de tir.

```powershell
# Balayage live de la flotte (aucune alerte, JSON)
powershell -ExecutionPolicy Bypass -File scripts\diagnostic\classify-machine-usability.ps1 -NoAlert -Json

# Rejeu du 23/10 (fixture générée depuis le CSV de la spec Maintenance)
powershell -ExecutionPolicy Bypass -File scripts\diagnostic\classify-machine-usability.ps1 -ReplayFile scripts\diagnostic\fixtures\po2028-20261023.json -NoAlert

# Tir planifié : preview de l'installation (rien n'est écrit)
powershell -ExecutionPolicy Bypass -File scripts\scheduling\install-usability-classifier-task.ps1 -DryRun
```

### `denied_mcp_servers.py` (#6089 — la coupe sur intention)

Lecteur **partagé** de la clé `deniedMcpServers` : un serveur MCP coupé **sur intention** par une lane (pour libérer de la mémoire — ≈ 1 Go de processus MCP par session ouverte, mesuré po-2025). La clé est une clé de **settings**, lue par le client dans les trois scopes : `<ws>/.claude/settings.local.json`, `<ws>/.claude/settings.json`, `~/.claude/settings.json`. Une entrée `{"serverName": "…"}` nomme le serveur ; une entrée `{"serverCommand": …}` / `{"serverUrl": …}` ne le nomme pas.

- **Un serveur coupé n'est pas un serveur cassé.** Trois organes le disent désormais, chacun avec le fichier qui le dit : `check-mcp-seats.py` (verdict `DENIED`, **aucun handshake tenté** — lancer le serveur serait exactement ce que la coupe évite ; exit 0, ce n'est pas une absence mesurée) · `check-deny-fallback.py` (`FALLBACK-DISABLED-SEAT`, exit 2) · `verify-fleet-manifest.py` (`REQUIRED_DENIED` si le serveur est requis, exit 2).
- **Jamais en silence** : une entrée d'une forme non traduisible est **rapportée** (`DENIED_ENTRY_UNREADABLE`) ; un fichier settings illisible est une **erreur d'instrument** (`DENIED_STATE_UNREADABLE`).
- L'**écriture** de la clé n'est pas câblée : « quel serveur une lane coupe » est son propre choix.

```powershell
# L'état des coupes d'un siège (lecture seule)
python scripts/diagnostic/denied_mcp_servers.py --workspace <chemin>

# Fixtures synthétiques (8 scénarios)
python scripts/diagnostic/denied_mcp_servers.py --selftest
```

### `check-deny-fallback.py`

Sonde **deny-sans-repli** au démarrage (#4340, mandat user 24/10 — incident po-2027 : le repli `jupyter-papermill` désigné par la règle n'a jamais été provisionné, indétecté des semaines, fallback interdit normalisé à la place). Pour chaque outil deny dont une règle désigne un repli canonique unique (`DENY_FALLBACK_MAP`, démarre à `NotebookEdit` → `jupyter-papermill`) : le serveur repli est-il configuré et **répond-il** ? La vérification est un **handshake stdio réel** (`initialize` → `tools/list`) — jamais les drapeaux : `disabled: true` dans une entrée `.mcp.json` est inert sur un siège Claude Code (mesuré po-2025 24/10), seul `projects[<ws>].disabledMcpServers` désactive effectivement.

- **Statuts** : `INERT` (outil non deny — le workspace décide) / `OK` / `DENY-WITHOUT-FALLBACK` (l'incident po-2027) / `FALLBACK-DISABLED-SEAT` (le siège coupe le serveur : `disabledMcpServers` **ou** `deniedMcpServers`, #6089 — le fichier qui le dit est nommé) / `FALLBACK-DEAF` (handshake muet ou 0 outil).
- **Exit codes** : 0 rien à signaler / 1 erreur d'instrument / 2 ≥1 finding — c'est le contrat sur lequel branche le pré-vol executor (`scripts/claude/executor-preflight.ps1`, WARN-never-block posture #3169 : la **capacité** est bloquée, jamais de workaround ; le cycle continue).
- **Timeout défaut 30 s**, délibéré sur le `CONNECT_TIMEOUT` de l'hôte : un serveur plus lent que le cutoff de l'hôte est un repli effectivement absent, pas lent.
- Le provisioning reste une **décision par workspace** (arbitrage user 24/10) — pas de déploiement flotte aveugle.
- **Décision user consignée (#5365)** : `deny-fallback-decisions.json` (à côté du script) porte les arbitrages déjà rendus par siège (machine + workspace + outil, `answer` = `no`). Un finding qui en porte un se rapporte `[DECIDED]` au lieu de `[ACTION] … ouvrir une entree registre` — statut et exit inchangés ; fichier illisible = aucune décision appliquée + `[WARN]`.
- **`--workspace` attend un chemin (#5920)** : un nom de workspace est refusé avant toute mesure (exit 1, « attendu : un chemin ») ; un besoin non mesuré (`[UNMEASURED]`) se résume par `[INCOMPLETE]`, jamais par `[CLEAN]`.

```powershell
# Sonder un siege (le deny actif EST le signal d'opt-in de la verification)
python scripts/diagnostic/check-deny-fallback.py --workspace <chemin>

# Fixtures synthetiques + handshake reel contre un fake serveur MCP (30 scenarios)
python scripts/diagnostic/check-deny-fallback.py --selftest
```

Détail complet (câblage canonique `jupyter-papermill`, intégration pré-vol, conduite sur finding) : [`docs/harness/reference/deny-fallback-probe.md`](../../docs/harness/reference/deny-fallback-probe.md).

### `check-degraded-escalations.py`

Sonnerie de l'escalade **environnement dégradé** (#4517, mandat user 03/11 — incident po-2025/CoursIA : un MCP cru mort contourné deux jours durant, alors qu'il répondait en 1,18 s). La règle « réparer, jamais contourner » existait, mais rien ne bornait le temps qu'une lane peut passer en panne **en silence**.

Les dashboards sont lus (`## Intercom`), les escalades `[DEGRADED]` repérées, et pour chacune l'échéance est **dérivée du post** (`posté + 2 cycles`, défaut 2 × 12 h = la cadence des exécuteurs, deux passes par jour, décision #5444) :

- **Déclaration ≠ mention** (review #4519) : une escalade est déclarée par la ligne `[tags: … DEGRADED …]` ou le token en premier token du corps — jamais par une citation en pleine prose (review, `[DONE]` explicatif) : les posts réels du 03/11 qui citaient le tag produisaient des escalades fantômes.
- **Fermeture** : seule une **déclaration** `[REPAIRED]` de la **même lane**, postérieure, ferme l'escalade. Un `[DONE]` ne ferme rien — c'est la « sortie dégradée consacrée » que le mandat interdit.
- **Sources** (review #4519) : `--dashboard-file` = rejeu forensic → sinon **store PG** (même transport que la sonnerie, 200 dernières entrées par dashboard, lu en `format: json` — le markdown dérivé ne porte pas les tags, review ai-01 04/11) **plus les archives de condensation de la fenêtre `--archive-window-hours`** (défaut 48 h, `0` désactive — #4643 : un `[REPAIRED]` ou une escalade consommés par une condensation restent visibles ; listing d'archives illisible = erreur d'instrument « fenêtre AVEUGLE ») → sinon repli **miroir G:**, qui **dégrade** la mesure (sortie `1` si PG était configuré) — et, depuis #4650, **dégrade aussi la lecture par défaut sans bearer** (ni `--dashboard-dir` ni `--dashboard-file` : le miroir implicite n'est plus écrit depuis #4131, donc l'organe dit qu'il ne sait pas au lieu de rendre un verdict sur une source morte) ; plafond de fraîcheur : plus récente entrée < 1 cycle, sinon `1` sans sonnerie.
- **Exit codes** : `0` aucune escalade / `3` ouverte(s) dans les délais (le chemin est exercé, rien à sonner) / `2` échéance dépassée → **sonner le user** / `1` erreur d'instrument (dashboard illisible, miroir gelé, mesure dégradée — dont lecture par défaut sans bearer, #4650 —, ou `--ring` demandé et non parti) / `4` une autre passe du **même siège** tient le verrou mono-observateur (#5019) → **rien n'a été mesuré** ce cycle. Le verrou est un fichier par siège sous `~/.roo-state-manager/locks/` (`$ORGAN_LOCK_DIR`), bail par défaut 2 h (sous un cycle de 12 h) ; la passe écartée imprime la trace du porteur (pid, siège, âge, `--ring`, interpréteur), sans argv donc sans bearer. `--lock-wait` / `--no-lock` / `ORGAN_LOCK=0` ; le rejeu `--dashboard-file` et `-h/--help` ne verrouillent pas (#5258 : une aide ne mesure rien — `--help` rend `0` même sous verrou tenu).
- **Bearer** (#4672) : `--ring-bearer` > env `MCP_PROXY_BEARER` > fichier `--env-file` (défaut `~/.roo-state-manager/stall-detector.env`, lu ligne à ligne, jamais sourcé ; valeur vide = aucun fichier). Ce fichier se résout par `--env-file` > variable de processus `ORGAN_ENV_FILE` > **repli lecture seule du même nom dans `HKCU\Environment`** (#4901, Windows — une session ouverte avant le `setx` n'a pas la variable dans son processus) > défaut ; `--env-file ""` coupe aussi le pointeur. Un `--ring-bearer ""` **explicite** veut dire « aucun bearer » et masque les deux étages suivants — c'est ce qui rend la suite de tests étanche dans un shell qui exporte un vrai bearer.
- **`--ring`** poste `[ASK-USER][DEGRADED-ESCALATION]` sur le dashboard **global** ; clé d'idempotence **quotidienne et sans l'hôte** (même lot = une sonnerie par jour, quel que soit le nombre de sièges qui sonnent — le serveur ignore un identifiant déjà présent et l'organe l'annonce ; re-sonne chaque jour tant que rien n'est réparé). Le texte ne porte **aucun token de déclaration** et l'entrée porte le tag `DEGRADED-ESCALATION` : la sonnerie ne ferme pas sa propre alarme. Sous le seuil de découpage du dashboard (#5041) : une ligne par **lane réparable**, le rangé à part en compte par classe dans l'en-tête, la liste complète sur la sortie de l'organe, et la sonnerie signée de la lane qui sonne. **Annulée sur mesure partielle** (dashboard illisible ⇒ pas de sonnerie, W3 review #4655). Transport **importé** de `detect-approval-stalls.py` (`call_dashboard_tool`, importlib) — le même pour lire le store et poster ; une lecture muette dit sa **phase** MCP (`muted_by_phase` : initialize/initialized/tools-call/lecture — récidive #4729 du 18/11, type d'exception et chiffres seulement).
- **Plafond dit** : l'organe ne voit que les escalades **postées** ; une lane qui n'escalade pas reste invisible — d'où la sonde de siège `check-mcp-seats.py` (#4518) qui mesure la présence réelle des MCP.
- **`--lane machine:workspace`** (#5232) : la sortie et le code de sortie ne dérivent que de cette lane — une lane propre rend `0` pendant que la flotte rend `2`. La ligne `flotte — …` (texte) et la clé `lanes` (JSON) gardent les échéances des **autres** lanes lues. Un nom que rien de lu ne porte rend `1` (`lane inconnue` sur stderr), jamais un `0` : un `0` sur une lane jamais lue serait un faux « lane propre ». Avec `--ring`, un passage **filtré** ne poste jamais le résumé « rangé à part » (il ne nomme aucune lane et son empreinte est une constante par tranche — il éteindrait le résumé de la flotte) : ce résumé appartient à la passe de flotte, sans `--lane`.
- **Durée de la passe (mesuré 03/12, siège po-2025, store PG réel)** : la lecture du store enchaîne une requête par dashboard **et par archive de condensation** de la fenêtre 48 h — **870 appels en 900 s** (1 `list`, 98 `read`, 771 `read_archive`), 0,6 à 1,2 s l'unité, **maximum 5,5 s, aucun appel au-delà de la borne de 10 s**. Sur cette passe, aucun appel n'a dépassé la borne ; une seconde mesure sur le même siège (`po-2025:claudish`, 03/12, 28 min 30 s) concorde : **1 612 appels, 1 612 ok**, 9 lents (≥ 5 s), **max 7,9 s**, exit 2. La passe dure donc **des dizaines de minutes** sans qu'aucun appel ne déborde : une **borne externe sous le `--archive-hard-ceiling` (3 600 s) tue une passe saine** — et, l'organe étant muet avant son verdict, ce processus tué paraissait un « blocage sur un appel sans borne ». **Réserve (rapporté par `po-2024`, c.500, non reproduit ici)** : un appel sur 112 a gelé dans `ssl.do_handshake` plus de 60 s malgré la borne de 10 s — la borne ne garantit donc pas, à elle seule, la durée d'un appel. Depuis la PR d'observabilité, la passe **journalise sur stderr** : bandeau d'ouverture (échelle, fenêtre, budget, plafond), une ligne par dashboard, résumé de fin ; `--no-progress` rend le journal muet. Le verdict et le code de sortie sont inchangés.
- **Écriture et lecture n'ont pas la même borne** : la sonnerie est le **seul** appel de la passe qui **écrit** dans le store ; les lectures sont bornées par `--ring-timeout` (10 s). Mesures 03/12 : lecture po-2025 — 870 appels, max 5,5 s, **zéro** au-delà de 10 s ; sur un store sain, un append de dashboard — **2,4 s** (PG 838 ms) et **3,4 s** (écriture 2,8 s, PG 1,07 s), deux mesures uniques ; po-2027 — 14 timeouts sur sa passe `--ring` ; po-2025 19:40Z — 2 timeouts `tools-call` à 10 010 ms et 10 128 ms, puis **aucun code rendu** : l'organe ne sort qu'en 0/1/2/3/4, et le `-1` observé sur cette passe ne peut venir que d'un **arrêt externe** (mesuré sur ce siège : un python arrêté par `Stop-Process` porte le code Windows `0xFFFFFFFF`, lu `-1` par PowerShell — le rendu dépend du lecteur). **Un `exit 255` (ou `-1`) n'est donc jamais un verdict de l'organe** : c'est une passe tuée, dont le journal ne dit pas si la sonnerie est partie. **La durée d'une écriture lente est mesurée une fois** (rapporté par `maintenance-46`, première main sur ce siège, 30/10, PG de la flotte mort ; non retrouvée dans les journaux locaux) : un append a duré **670 832 ms** (11 min 13 s) **et a rendu** (`writeMs` 102 810, `pgPrimaryWriteMs` 46 529, `storeVerifyMs` 30 274 — champs de `WriteStageTimings`) ; une borne à 90 s l'aurait coupée. `--ring-write-timeout` (défaut **900 s**) borne l'écriture seule, lectures inchangées : 900 s est un **choix placé au-dessus** de cette seule mesure, pas une mesure — une écriture plus lente reste coupée, et le bail du verrou de siège (7 200 s) reste supérieur au plafond mural d'une passe (3 600 s) plus cette borne. Un échec de sonnerie **ne fait pas disparaître la dette** : le rapport et le JSON sortent **avant** la tentative (le JSON garde `exit: 2` et `totals.overdue` même quand le processus sort `1`), et l'erreur porte le compte des échéances dues.
- **Lecture muette** : premier essai → une relance à timeout étendu (`STORE_READ_RETRY_TIMEOUT_S`, 45 s) → si la relance reste muette, une **seconde relance espacée** (pause `STORE_SECOND_RETRY_PAUSE_S`, 30 s ; essai 10 s), bornée par un budget **global au tir** (`STORE_SECOND_RETRY_BUDGET_S`, 150 s ; `0` = désactivée). Compteurs `second_retried` / `second_recovered` / `second_skipped` / `second_spent_s` dans `read_telemetry` — un refus de budget est compté, jamais muet. Détail et mesures : [degraded-escalation.md](../../docs/harness/reference/degraded-escalation.md) point 5 de « #4729 ».

```bash
python scripts/diagnostic/check-degraded-escalations.py            # 0/3/2/1/4
python scripts/diagnostic/check-degraded-escalations.py --json
python scripts/diagnostic/check-degraded-escalations.py --ring     # si le verdict est 2 : sonne le user (une entrée par lot et par jour)
python scripts/diagnostic/check-degraded-escalations.py --lane machine:workspace   # la sortie et le code de sortie ne dérivent que de cette lane
python scripts/diagnostic/check-degraded-escalations.py --selftest
python scripts/diagnostic/check-degraded-escalations.py --no-progress   # journal de progression muet
python scripts/diagnostic/check-degraded-escalations.py --ring-write-timeout 900   # borne de l'ECRITURE de la sonnerie (les lectures gardent --ring-timeout)
```

Règle normative : [`.claude/configs/rules/degraded-escalation.md`](../../.claude/configs/rules/degraded-escalation.md) (seule copie, déployée dans `~/.claude/rules/`) · Détail et mesures : [`docs/harness/reference/degraded-escalation.md`](../../docs/harness/reference/degraded-escalation.md).

### `collect_open_user_questions.py`

Organe **lecture seule** « questions ouvertes flotte » (#4821, directive owner 17/11 : « il faudrait que tout le monde puisse me présenter les questions de tout le monde »). Depuis le mandat user du 05/12, l'entrée `ASK-USER` de chaque lane sur le global **est** son registre (plus de registre local) ; l'organe reconstruit la vue transverse depuis les dashboards et **ne mute rien** :

- **Vue global** : dernière entrée `ASK-USER` par lane (une entrée plus ancienne de la même lane est remplacée — l'entrée est repostée sur changement seulement, #5051), questions parsées avec leur âge tel que la lane le porte (`Qxx (N j, …)`), compteur d'entrées remplacées.
- **Gestes de siège (#5412, option (a) — décision ai-01 du 23/12)** : bloc `## Gestes de siège` en tête de rendu, avant la vue consolidée ; une ligne par couple (siège, famille de geste) **demandé par au moins deux lanes d'un même siège** (liste des lanes en attente avec leurs Qids + le geste qui peut suffire pour toutes, à confirmer dans chaque entrée : reconnecter GitHub, consentement Google/OAuth, clic UAC, créneau de redémarrage, secret à poser). Le siège = la machine avant `|` ou `:`, casse et `~` ignorés (`~myia-po-2028:CoursIA-2`, `MYIA-PO-2028` retombent sur `myia-po-2028`). Famille **devinée par mots-clés** sur le texte de la question (motifs étroits : un simple « GitHub » ou « jetons » de contexte ne comptent pas ; un mot-clé nié sur-le-champ — « sans élévation », « pas d'UAC » — non plus) et marquée comme telle (`family_source: "keywords-heuristic"`) ; une question rejoint au plus une famille, les plus spécifiques d'abord (GitHub avant « jeton »). **Lecture seule** : aucun format d'entrée nouveau (le champ `geste:` de l'option (b) n'est pas pris) ; une demande isolée (une seule lane) reste dans la section de sa lane et ne sort pas dans le bloc ; pas de bloc si aucun couple n'est partagé. JSON : `seat_gestures` (vide en l'absence de geste partagé). Mesure du 23/12 21:24Z (50 lanes, 73 questions ouvertes, store PG) : 2 lignes — `myia-po-2026` UAC/clic (Maintenance Q-G, claudish Q-po2026-9), `myia-po-2028` UAC/clic (CoursIA-3 Q-24700, Maintenance Q82/Q84/Q90).
- **Blocs épinglés du `global` (#5148)** : le `global` porte en plus une vue **épinglée** (`read section:"pinned"`, servie depuis rx#5173 sur le mécanisme ms#2097) — un bloc par lane, écrit par son propriétaire (`update section:"pinned"`, create-or-replace), que la condensation ne réécrit ni n'archive. L'organe la lit **sur le store seul** (un bloc vit dans le journal PostgreSQL : ni le miroir ni `--dashboard-file` ne le portent) et la fait entrer dans la **même** liste que l'intercom — par lane, la déclaration la plus récente des trois lectures l'emporte (`source` : `pinned`). Seuls les blocs du `global` entrent dans la vue (l'extension aux tableaux machine/workspace n'est pas établie). Un bloc ne porte aucun tag : sa déclaration se lit au même jeton `[ASK-USER]` qu'une entrée d'intercom ; un bloc sans ce jeton (handover, lane arrêtée, ou `## ASK-USER — …` écrit sans crochets) n'est pas un registre — il est compté (`count`) mais pas lu comme tel (`declarations`), et **sa lane est nommée** : `pinned.without_token` en JSON, sur la ligne de synthèse du markdown (#5863 — un compte seul ne disait pas à une lane qu'elle était du lot ; le jeton se lit en tête de la première ligne, crochets compris). Aucun format de bloc n'est imposé. Une vue épinglée **non servie** (PG muet, hôte sans la section) étiquette la vue « blocs épinglés non lus » (`[BLOCS ÉPINGLÉS NON LUS : …]`) et garde l'exit code — jamais « aucun bloc » ; un bloc illisible est compté dans `unread` + un warning, jamais sauté en silence — et son motif figure sur la ligne de synthèse `_Blocs épinglés du global : …_` du markdown (qui ne rend pas `warnings`). Chaque écriture d'un bloc laisse dans le journal une rangée **trace** (née archivée, tag `PINNED`, id `…:pinned-…`, même horodatage que le bloc — ms#2097) que le census sert comme une entrée : l'organe l'écarte du journal, c'est l'écho du bloc, pas une déclaration — sans cela le bloc perdait contre sa propre trace au tri et se lisait « journal », et un bloc retiré par son propriétaire restait listé l'horizon du journal (revue ai-01 de rx#5353, trois cas mesurés) ; le compte des traces écartées est rendu en JSON (`journal.pinned_traces_dropped`, clé absente à zéro). Une flotte sans bloc rend le **même** markdown qu'avant (mesuré : diff 0 ligne sur 329).
- **Hors global** : les entrées qui posent une question au user sur un dashboard machine/workspace **sans** entrée `ASK-USER` global au moins aussi récente de la même lane — le trou exact de la directive (cas fondateur Q-P2023-9, invisible tant qu'aucun relais manuel).
- **Déclaration ≠ mention** (contrat partagé #4517) : tag `ask-user` ou token `[ASK-USER]`/`[ASK USER]` en premier token du corps utile — jamais une citation en prose. Un `[ASK]` inter-agents n'est pas une question au user.
- **Pas de fabrication** : une entrée dont le texte ne suit aucun format parsable est rendue « format non parsé — voir l'entrée », sans inventer de question — hors les formes lues par les volets 3 à 5, ci-dessous — (mesuré au premier run vivant : 3 lanes sur 5 publient en prose libre).
- **Lecture partielle signalée (#5104, volet 3)** : « format non parsé » ne se lève que si **aucune** question n'est reconnue. Pour qu'une entrée lue à moitié ne se taise pas, l'organe confronte le compte lu au compte que la lane annonce elle-même (« 2 questions ouvertes », « 3 décisions ouvertes », « les 30 autres ouvertes », « ne reposte pas les 22 autres ») et rend l'écart, daté, en tête de bloc (`entrées dont la lecture diffère de ce que la lane annonce`) et sous la lane ; JSON : `announced_open`, `declaration_notes`, `declaration_note_lanes`. Il ne statue pas — l'entrée de la lane reste l'état. Sont lues depuis ce volet : la numérotation de liste devant les formes connues (`### 1. Q-…`, `1. **QID (âge)** — …`, `1) nom — … (2 j)`), la question portée par la ligne de déclaration (un Qid unique hors gras, les champs du mandat sur la ligne ou en dessous quand rien n'est listé), un titre sans identifiant suivi d'un âge déclaré, et la clôture écrite en prose (« plus aucune question ouverte » — sur la déclaration, ou dans le corps quand la déclaration porte un libellé `**CLOSE : …**` — refusée si une question listée **ou portée par la déclaration**, un compte de questions ouvertes annoncé, un champ de demande (en tête de ligne, en ligne sur la déclaration, ou — quand la clôture vient du corps — n'importe où dans le corps sous sa forme à deux points), un point d'interrogation — sur la ligne de déclaration quand la clôture y est écrite, ou sur une ligne du corps quand elle vient du corps (une question posée en prose contredit une clôture dite pour un tiers) ou une question déclarée ouverte la contredit).
- **Formes écrites réelles, volet 4 (#5104)** : le **tableau** — l'identifiant en première cellule (`| Q19 | … |`, `| **Q4** (49 j) | … |`, l'âge lu dans la parenthèse ou la cellule d'âge pur, la **parenthèse attachée au Qid** transmise comme sur la forme à puce — `| **Q63** (close) | … |`, `| **Q64** (close le 10/12) | … |` — et la clôture au bord de la parenthèse d'âge) et le **groupe** en première cellule (une lettre seule, les issues en deuxième, l'âge en cellule pure — une question **par issue** ; ai-01:CoursIA-2 07/12, en deux PART : 22 issues en 7 groupes A→G + 7 lignes Q-0xx = les **29 « autres ouvertes »** du tableau, + la question neuve lue sur son titre de section = **30 lues** ; l'annonce de la lane vaut 31 au total — « 1 question neuve … les 30 autres » — et `announced_open()` en retient le MAX (30) : l'écart lu/annoncé est nul **par construction**, pas par égalité arithmétique) ; le **titre numéroté de section** (`### 1. … (2 j)` sans identifiant, `### 2. … (Q31, GO du 06/12)` avec, `< 1 j` lu 0 et `~n j` lu au plancher) — jamais une rubrique de service (sans Qid ni âge, l'heure d'un run n'est pas un âge) ; le **libellé de champ numéroté** est refusé, numéro dans le gras (`**1. Ce qui se passe.**`, ai-01 08/12 : 5 champs lus comme 5 questions pour 1 annoncée) ou devant (`1. **Ce qui est passé** — …`), verbe sujet inversé compris (« Ce que recommande cette lane ») — la ligne de déclaration porte alors la question (1 lue pour 1 annoncée). Tableaux de suivi d'issues et âges de worktree : jamais des questions (l'âge pur est ce qui dit l'attente user, pas les issues ni un chemin) — 427 lignes mesurées à zéro. Une question citée en prose **et** listée en tableau dans la même entrée compte **une** fois (la rangée porte l'âge et le champ demandé) ; la déduplication joue **au Qid**, pas à la paire : si **deux lignes de prose ouvertes** portent le Qid d'une rangée, **les deux** mentions s'effacent devant elle (une seule ligne qui cite le même Qid deux fois ne produit qu'une mention ; l'écart reste signalé par la note d'écart). **Une clôture fait exception et l'emporte sur la rangée** (revue po-2028 de rx#5279, 10/12) : une ligne qui ferme la question — en prose (`**Q9 CLOSE le 10/12**`), sur la ligne de déclaration (`**Q9 CLOSE …**`, `[ASK-USER][CLOS] Q9 — …`) ou une autre rangée close du même Qid — l'emporte sur la rangée ouverte ; sans cela `| Q9 | … | 3 j |` + `**Q9 CLOSE le 10/12**` rouvrait une question close, **régression** par rapport à `main`, qui lit la ligne de clôture seule. Limite mesurée (0 occurrence sur le corpus gelé du 10/12, non lue) : une marque de clôture dans une **autre cellule** de la rangée (`| Q9 | … | CLOSE le 10/12 |`, colonne Statut) ; hors tableau, la déclaration reste une annonce (volet 3 inchangé).
- **Texte de question (#5295)** : `--json` rend, pour chaque question d'une lane du global, `question_text` — son texte brut **tel que ce parseur la délimite** : la ligne qui la pose, puis toutes celles qui la suivent jusqu'à la ligne de la question suivante, au premier titre rencontré (bullet « Une sonde n'appartient qu'à sa question », #5509) ou à la fin de l'entrée pour la dernière (une rangée de tableau seule, partagée par les questions d'un groupe — sauf la dernière rangée, qui prend aussi les lignes qui suivent le tableau). L'organe **ne lit aucune sonde** : le champ existe pour que l'action `user_questions` du RSM (`jsboige/jsboige-mcp-servers`) y applique la seule grammaire des sondes — un parseur par grammaire (décision `myia-ai-01` du 12/12). Le texte est celui que le parseur a lu : lignes réduites, sans les lignes de métadonnées ni l'intérieur d'un clauseau de code. Limites assumées : une question de tableau ne porte que sa rangée, sauf les questions de la dernière rangée du tableau, qui prennent aussi les lignes qui suivent le tableau jusqu'à la question suivante ou la fin de l'entrée (une sonde posée sous un tableau se lit donc sous sa dernière rangée). Champ additif : un lecteur ancien l'ignore, le bloc markdown ne l'imprime pas.
- **Une sonde n'appartient qu'à sa question (#5509, volet 1 — point 4 de ms#2170, décision `myia-ai-01` du 18/12)** : le texte d'une question s'arrête aussi au premier **titre** rencontré — un titre ATX (`### Répondues`) ou une ligne tenue tout entière dans un seul gras, au plus suivie d'une parenthèse et d'une ponctuation finale (`**Pour info**`, `**Répondues** (relevé c0357) :`). Une rubrique étrangère **en forme de titre** n'est le texte d'aucune question : une sonde écrite dessous ne se lit plus comme celle de la question qui précède (un lecteur branché sur l'état d'avant pouvait rendre `CADUQUE` sur la sonde d'une autre question). Ne sont pas des titres : une ligne numérotée ou en puce, un gras suivi de son texte, une ligne finissant par deux points — les champs du mandat restent dans le texte de leur question ; un libellé de champ écrit **comme un titre** (`**Ce qui est demandé**`) coupe aussi — le sens sûr : une question ne peut que perdre une sonde (`INDÉTERMINÉE`, comptée), jamais prendre celle d'une autre. **Sondes rattachées à aucune question lue** : l'organe ne lit toujours pas la sonde ; il reconnaît la **ligne** (mêmes préfixes et marques de tête que la grammaire du RSM, sans en juger) et compte, par entrée ouverte, celles qui ne se rattachent à aucune question lue — `orphan` (aucune question avant elle : entre la déclaration et la première question — cas (iii) ; ou un titre la sépare de la question qui la précède — cas (i)) et `lost` (écrite sous une question lue puis absorbée par la déduplication — la puce reprise en rangée de tableau, cas (ii)) ; les cas (ii) et (iii) ne se perdent plus en silence. JSON : clé `unattached_probes` sur la lane (`{"lost": n, "orphan": m}`, absente sans écart) et une ligne de `warnings`, que l'action `user_questions` du RSM relaie telle quelle ; une entrée close ne compte rien. Mesure du 18/12 (vue vivante + journal 7 j + blocs épinglés, 774 déclarations, 2 241 questions) : 30 questions raccourcies, 163 lignes — les 30 lignes de coupure lues une à une : rubriques de service, titres en gras de questions non lues ou de bilans, deux libellés de champ écrits en titre ; 0 sonde détachée, les 2 lignes de sonde du registre restent dans le texte de leur question ; sur la vue finale (59 lanes, 147 questions) les comptes, les notes et `off_global` sont inchangés d'avant le volet. **Bornes mesurées (18/12, cas synthétiques)** : un texte étranger **sans forme de titre** ne coupe pas — une sonde écrite dessous reste dans le texte de la question qui précède, rattachée donc non comptée ; une sonde écrite **sous un tableau** ou dans une cellule n'est ni lue ni comptée — elle entre dans le texte de la dernière rangée, et l'action `user_questions` ne donne à la grammaire que la rangée. D'où la règle d'écriture de la page d'usage du RSM : une sonde s'écrit directement sous sa question, rien entre les deux, jamais sous un tableau.
- **Question en paragraphe (#5104, volet 5)** : la question tient en **un paragraphe sous la déclaration** — sujet en tête, champs du mandat **en ligne**, sans identifiant ni ligne listée (`Un commit local est prêt… Demande : … Sans réponse : … Recommandation : …`, po-2025:CoursIA 12/12 ; `Z23 — … Choix : (a)… (b)… Recommandation : … Sans réponse : … Âge : 0 j.`, ai-01:CoursIA 12/12). Mesure du 13/12 : ces deux entrées annonçaient « 1 question ouverte » et étaient lues 0, rendues « non parsées » ; lues depuis 1 pour 1 (vue du global : 60 lanes, 170 → 172 questions ouvertes, 0 perte). Le paragraphe n'est lu que pour **combler l'écart que la lane annonce elle-même** : un compte annoncé, pas encore atteint par les questions listées **ouvertes** (une listée close n'en consomme pas) et diminué des questions que l'entrée dit **ne pas reposter** (« les 22 autres »). Ne sont pas des paragraphes : une ligne de déclaration, de tableau, de question listée ou un libellé de champ ; une ligne de **service** — en-tête de tableau (la rangée de valeurs, elle, reste lisible), phrase qui décrit le format du registre, titre tout en gras, ligne qui finit par deux points, en-tête intercom (`[DONE] …`) ; et la déclaration qui dit elle-même la clôture en prose (« plus aucune question ouverte ici ; les 30 autres ouvertes sont dans l'entrée précédente »). Il faut le mandat en ligne — **deux familles distinctes, ou une famille et une demande en forme fermée** (`oui/non`, `choix (a)`) —, la règle de la déclaration qui porte la question. Rendu sans colonne d'identifiant (`~` + la tête du paragraphe) ; âge lu par `age_in` (`sans réponse depuis 4 j`), sinon à l'étiquette `Âge : N j`, sinon « âge non porté » ; une clôture au bord de la parenthèse d'âge se lit close (#5214). Mesure du 13/12 sur le corpus d'archives (1 052 instantanés, 2 968 entrées « question » au classement) : 51 entrées (61 occurrences) lues autrement que `main`, 137 lignes par ce chemin ; passe anti-perte sur le corpus (1 053 instantanés, 2 976 entrées) : **0 question perdue, 157 ajoutées** — le chemin est purement additif. Sans les gardes de service (patch en mémoire) : 131 entrées, 253 lignes — les gardes ne retirent que des en-têtes et des lignes de format. **Borne connue** : au-delà du compte annoncé, un paragraphe n'est ni lu ni signalé — mesuré le 13/12 : ai-01:LivresAgités annonce 4, en liste 4 et porte deux « gestes » en paragraphe ; l'entrée est saine et le reste (la lire sous « lecture diffère » serait un mot plus fort que la mesure). Résidu mesuré du corpus : une puce qui pointe vers le registre local de la lane se lit comme une question (po-2024:CoursIA-3 12/12 — la note d'écart reste), et une ligne qui groupe plusieurs questions compte pour une. Deux formes de fixtures de revue restent lues, sans occurrence mesurée sur le corpus (2 968 entrées ici, 2 949 chez le vérificateur) : une clôture narrative qui annonce un compte, et la continuation non libellée d'une question listée. Une clôture en prose annonce 0 : jamais rouverte par un paragraphe.
- **Deux lectures fausses de la vue (#5104, volet 6)** : (1) une question que l'entrée **dit close** était rendue **ouverte** quand un mot de champ vivait dans la parenthèse d'âge attachée au Qid — `[ASK-USER] myia-po-2028:vllm — … **0 question ouverte, 1 close.** Entrée retirée : Q-gh-jeton (ouverte le 12/12, sans réponse depuis 3 j) est close` (14/12 23:49Z) : `FIELD_TAIL_RE` coupait le sujet au premier champ, DANS la parenthèse, avant la marque `est close` ; le Qid et sa parenthèse attachée se sautent désormais avant la coupe (`QID_PAREN_LEAD_RE`). La forme à puce retire déjà la tête (`QID_HEAD_RE`) et ne change pas ; les gardes #5214/#5228/#5247 restent (`n'est pas close`, `reste ouverte`, `semble close`, réponse partielle → ouverte). (2) le compte « N question(s) nouvelle(s) / neuve(s) » n'était pas lu : à défaut de compte « ouvert », `announced_open()` rendait `None`, la lecture des paragraphes (volet 5) s'arrêtait et la question restait **hors de la vue** (`**1 question nouvelle (Z30)** — …`, ai-01:CoursIA, 15/12 01:02Z, lue 0 → 1). Le compte des nouvelles tient lieu de compte ouvert **seulement** si l'entrée n'écrit aucun compte ouvert et qu'aucun total explicite ne l'encadre (« **3 questions + 2 gestes.** … deux questions nouvelles », ai-01:LivresAgités 09/12 ; « 2 questions nouvelles, 1 toujours ouverte », po-2025:claudish 11/12) ; les mots zéro et le chiffre `0` restent hors du compte (`aucune question nouvelle`, `0 question nouvelle` n'annoncent pas zéro ouverte : pas de note « déclare 0 question ouverte » fausse). Une mention **conditionnelle** n'annonce rien (`On ne repostera que si une question neuve apparaît.`, myia-web1 09/12 : lue comme un compte, elle ouvrait une place et faisait remonter la ligne de suivi comme demande, l'entrée « parsée » au lieu de « non parsée » ; la condition se lit dans la phrase du compte, avant lui — `si`, `au cas où`, `cas échéant`, `à moins que`, `pourvu que`, `à condition que`, `en cas de`, `hypothèse`, conjonctif temporel, ou **radical** de verbe au conditionnel collé au numéral —, jamais dans une phrase antérieure ni après le compte ; revue ai-01 du 18/12, rx#5429). Le conditionnel se reconnaît au **radical**, non au suffixe `rait` (revue indépendante du 18/12, rx#5429, P3-2) : un nom en `-trait` (« Suite au retrait d'une question nouvelle », « L'extrait… », « le portrait… ») était lu comme un conditionnel et effaçait l'annonce. Deux finales de radical ne se rencontrent pas dans un nom — voyelle + r (1er groupe, `aurait`, `serait`, `suffirait`…) et voyelle + une lettre facultative + dr (famille en -dre : `prendrait`, `faudrait`, `vaudrait`, `viendrait`…) — ; les radicaux hors de ces finales (`pourrait`, `devrait`, `mettrait`, `verrait`, `recevrait`…) sont listés ; un verbe hors liste est compté comme une annonce — la question reste visible (choix assumé). Le compte « toujours / reste … ouverte » ne se lit que dans la **phrase** du compte de nouvelles et n'éteint le compte que comme **renvoi sans sujet** (P3-3) : un mot de deux lettres ou plus qui n'est ni article, ni pronom, ni adverbe de liaison (« , le ticket est », « , Q2 reste ») lui donne son propre sujet et le compte de nouvelles reste l'annonce ; « 1 toujours ouverte (Terra) » éteint, inchangé. Le total nu « N questions + … » ne se lit que sur la **ligne de déclaration** (première ligne d'en-tête `[ASK-USER]`, sinon première ligne) avant le compte de nouvelles, et nulle part dans le corps (P3-1 : une citation « La note du 09/12 disait 3 questions + 2 gestes. » dans le corps n'éteint plus l'annonce ; mesure du 18/12 sur les corpus des 15/12 et 18/12, 1 650 déclarations : 82 totaux nus, tous sur la ligne de déclaration — 80 en première ligne, 2 sous un filet `-----` —, un seul suivi d'un compte de nouvelles ; résidu : un total nu écrit sur la ligne de déclaration elle-même avant un compte de nouvelles y est encore lu comme le total du jour). **Oracle du 15/12 07:13Z** (journal 7 j + vue vive + épinglés, 856 déclarations, `main` → volet 6) : 5 déclarations changent, **1 seule bascule d'état** (l'open→closed de po-2028:vllm), **0 close→open**, 1 paragraphe ajouté (Z30), 1 question d'en-tête fausse retirée (ai-01:CoursIA 11/12 : « deux questions nouvelles » annonce désormais 2, la déclaration ne se lit plus elle-même comme une question et la note « annonce 2 question(s) ouverte(s), 0 lue(s) » s'affiche), 2 entrées ne changent que leur compte annoncé (ai-01:vllm 14/12, po-2026:CoursIA-2 14/12) ; questions 2 465 → 2 465, ouvertes 2 398 → 2 397, `unparsed` 19 → 19. **Oracle du 18/12 00:34Z** (journal 7 j + vue vive + épinglés, 794 déclarations, `main` → volet 6 + revue) : 5 déclarations changent, les mêmes qu'au 15/12 ; questions 2 302 → 2 302, ouvertes 2 179 → 2 178, `unparsed` 15 → 15. Tête de la PR avant revue → corrigée : 0 déclaration changée sur les 794 du 18/12 ; 1 sur les 856 du 15/12 (po-2027:CoursIA 08/12, compte annoncé `None` → 1, questions et notes inchangées — l'ancien « reste ouverte » d'une phrase ultérieure ne l'efface plus). **Oracle du 18/12 après revue indépendante** (`14d0b637` → tête corrigée, mêmes corpus) : 0 déclaration changée sur les 794 du 18/12 et sur les 856 du 15/12 (questions, états, `unparsed` inchangés) ; `main` → tête corrigée sur les 794 : 5 déclarations changent, questions 2 302 → 2 302, ouvertes 2 179 → 2 178, `unparsed` 15 → 15 — mêmes chiffres qu'avant la revue. Sonde de 43 cas (`14d0b637` vs corrigée) : 13 changent : citation dans le corps `None` → 1 (P3-1), six noms en `-trait` `None` → 1 (P3-2), renvoi qualifié par son sujet 1 ou 2, relatif `qui reste ouverte` et pronom `elles restent ouvertes (Q1, Q2)` (P3-3), plus le hors-liste `battrait` `None` → 1 (choix assumé) ; les 12 formes conditionnelles restent à `None`, les imparfaits (`restait`, `comptait`) et les renvois sans sujet restent inchangés. Hors périmètre, rapportées à l'issue : champs numérotés `**(1) Ce qui se passe.**` (po-2023:CoursIA-2) et bilan sans identifiant (po-2024:CoursIA-2).
- **Déclaration titrée, rubrique « Répondues », réponse datée (#5104, volet 7)** : quatre formes que l'organe ne lisait pas, et dont l'écart (« N lues pour M annoncées », ou « non parsé ») venait de lui, pas de la lane. (1) **Le jeton sous un titre ATX** : `## [ASK-USER] <lane> — <sujet>, <date>, ouverte depuis 0 j. : …` (po-2028:CoursIA-2 16/12) — mesuré le 20/12 sur le `global` 30 j (3 448 déclarations) : 106 portent le jeton sous `#`…`######` ; sans le préfixe de titre la ligne n'était jamais la déclaration, et la question portée par le titre (volet 3), la clôture en prose, le `[CLOS]` et le compte des nouvelles (volet 6) ne s'y lisaient pas — l'entrée restait « non parsée ». (2) **Le numéro de champ entre parenthèses** : `**(1) Ce qui se passe.**` (po-2023:CoursIA-2 14/12), forme signalée hors périmètre à la clôture du volet 6 — 28 lignes en 5 entrées, aucune lue comme champ ; la question que le titre porte est lue (1 pour 1). (3) **La rubrique « Répondues »** : `**Répondues :**`, `**Répondues le 19/12**`, `**Répondues** (relevé c0357…) :`, `### Répondue`, `**Repondues, et ce qu'il en est fait :**` — les items de liste et les rangées de tableau posés dessous sont lus **closes** (mesuré : 17 rubriques, 15 questions basculent ; les 17 autres items portaient déjà leur marque de clôture en tête). La section s'arrête au premier titre venu (`**Ouvertes** :` rouvre la liste des ouvertes) **et** à la première ligne qui n'est pas un item de liste : la question répondue dont il **reste un geste** pour le user reste parmi les ouvertes (`**Geste attendu de toi (Q-P2026-2) :** …`, po-2026:Embeddings 06/12). « Répondue partiellement », « en partie » n'ouvrent pas la section. **Pas de garde de queue (#5228) sur l'item de rubrique** : sur les 15 items, trois portent une marque de la garde et les trois seraient rouverts à tort (« chantier ouvert ; inventaire en cours », « 143 restent refusés », « réponds "Q8 b" » — ce dernier écrit par la lane qui annonce elle-même la question répondue). (4) **La réponse datée en tête d'un Qid** : `**Q-… — répondue le 15/12**, …` (po-2023:roo-extensions 15/12) — la date est exigée, comme pour `close le 15/12` ; en milieu de sujet la marque ne ferme rien (mesuré : une question bascule, les trois autres lignes qui portent la forme restent ouvertes). **Deux gardes sur la question portée par le titre**, que le titre ATX rendait nécessaires : un titre qui s'ouvre sur une marque de clôture parle d'une AUTRE question (`Q17-A close … — reste Q17-B : …`, po-2023:vllm 06/12) ; plusieurs blocs de champs décrivent plusieurs questions, le titre est l'en-tête d'une vue consolidée (po-2027:roo-extensions 29/11, quatre puis trois blocs en deux PART). Dans les deux cas l'entrée reste « non parsée », donc visible. **Oracle du 20/12** (`global` 30 j, 3 448 déclarations, `main` → volet 7) : 29 déclarations changent, **0 ne change de classement** (aucune entrée ne quitte la vue) ; `unparsed` 633 → 618, notes 468 → 451, ouvertes 8 687 → 8 687, closes 259 → 275. Deux entrées du journal passent d'une question de titre à « non parsé » (po-2024:CoursIA-3 23/11, ai-01:CoursIA 15/12) : le chemin hérité du volet 3 lisait l'en-tête d'une vue à deux questions comme une question unique. **Vue vivante du 20/12** (journal 7 j + intercom + épinglés, 55 lanes ; `main` à 06:30Z → volet 7 à 06:24Z, comparaison lane par lane) : 4 lanes changent, et seulement elles — ai-01:Argumentum (Q1 close sous la rubrique : 0 annoncée pour 1 lue → 2 lues, closes), po-2023:roo-extensions (Q-…-34 close : 2 lues pour 1 annoncée → 1 pour 1), po-2025:CoursIA (Q-Vibe et Q47 closes : 6 pour 4 → 4 pour 4), po-2023:CoursIA-2 (non parsée → 1 lue) ; `unparsed` 1 → 0, notes 4 → 1, ouvertes 144 → 141, closes 14 → 18. La note qui reste est celle d'un bloc épinglé où la lane groupe deux questions en une seule puce (po-2024:CoursIA-3 19/12 : 2 annoncées, 1 lue) : l'organe lit une ligne pour une question (limite connue, voir volet 5) et la note d'écart reste pour le dire.
- **Miroir du repli (#5252)** : la **même** résolution que l'organe des escalades — `--dashboards-dir` > `$ROOSYNC_SHARED_PATH/dashboards` (le miroir du siège — variable **définie et non vide** ; définie mais vide = non définie) > la disposition d'ai-01 (`G:/Mon Drive/Synchronisation/RooSync/.shared-state/dashboards`). Sans cela, sur un siège dont le miroir vit ailleurs que sur `G:` et dont le store ne répond pas, le repli tombait sur un répertoire inexistant : `exit 2` **sans vue**, là où la vue dégradée était attendue.
- **Alias de lanes renommées (#5836, décision ai-01 du 26/12, option (b))** : un workspace renommé laissait sa dernière entrée sous l'ancienne clé vivante dans la vue — `myia-po-2026|Embeddings` (journal du 22/12, 5 questions ouvertes) à côté de `myia-po-2026|vllm` (live du 26/12, close). La table versionnée `scripts/diagnostic/lane-aliases.json` porte `machine`, `from`, `to`, `since` (première entrée postée sous le nouveau nom, UTC) : les entrées de l'ancienne clé sont **repliées sous le nouveau nom** (`<machine>|<to>`, la plus récente des deux gagne, comme pour une même lane), la sortie le nomme (`renommée depuis Embeddings` dans l'en-tête de la lane, une ligne `_Alias de lanes (#5836) : … → …_`, JSON `lane_aliases.applied`), et une entrée postée sous l'ancienne clé **après `since`** est signalée (`⚠ … une session tourne encore sous l'ancien nom`, `lane_aliases.late_entries`, une ligne de `warnings`) sans être écartée. Hors table (ou autre siège) : la clé reste telle quelle. `--aliases-file FILE` (défaut : `lane-aliases.json` à côté de l'organe, absent = pas de table ; rien = aucune table) ; une ligne ou un fichier illisible est rapporté (stderr + `warnings`) sans arrêter la vue — toutes les entrées restent lues, l'alias ne fait que replier une clé. Première ligne : `myia-po-2026`, `Embeddings` → `vllm`, `since 2026-12-22T19:45:21Z` (bornes mesurées le 27/12 sur le journal du global : dernière entrée `Embeddings` 18:01:45.973Z, première `vllm` 19:45:21.904Z).
- **Exit codes** : `0` vue rendue **depuis le store PG** (ou une fixture `--dashboard-file`) / `1` lecture incomplète — exception d'import ou de transport (aucune vue), **ou vue dégradée lue sur le miroir** (`--mirror`, ou repli automatique quand le store PG est injoignable et le miroir lisible) : la vue est servie sur stdout avec le label `[SOURCE DÉGRADÉE : …]` en tête du bloc (règle 4 degraded-escalation : une sortie dégradée ne se rapporte jamais comme un résultat normal), mais lire le miroir n'est pas une mesure et l'exit code dit qu'on ne conclut pas (même convention que l'organe des escalades ; #5384, ai-01 23/12) — jusqu'à cette seconde PR le repli rendait `0` / `2` dashboard illisible ou source absente — un fichier muet n'est jamais un « zéro question » (fail-closed). Côté RSM, `roosync_dashboard action:"user_questions"` traite tout exit ≠ 0 comme un état dégradé qui nomme la cause, sans vue (garantie 1 de l'action) : sur repli miroir, l'outil ne sert plus la vue miroir étiquetée.
- **Bearer du store (#4907)** : la **même** résolution que `check-degraded-escalations.py` (`resolve_env_file`, #4901) : `--env-file` > pointeur de siège `ORGAN_ENV_FILE` (portée User, le **chemin** du fichier `CLE=valeur` du siège — aucun secret copié ni imprimé) > `~/.roo-state-manager/stall-detector.env`. `--env-file ""` = aucun fichier, **le pointeur compris** ; pointeur pendouillant = warning qui nomme la variable et le chemin seul. Sans cela, sur un siège dont le bearer ne vit que dans le fichier pointé, l'organe des escalades lisait le store tandis que le collecteur tombait sur un défaut absent.

```bash
python scripts/diagnostic/collect_open_user_questions.py            # bloc markdown
python scripts/diagnostic/collect_open_user_questions.py --json
python scripts/diagnostic/collect_open_user_questions.py --dashboard-file f.md   # fixture/test
```

Tests : `scripts/testing/python/test_collect_open_user_questions.py` (découverts par `unittest discover` en CI). Règle associée (3 clauses de consolidation) : `~/.claude/CLAUDE.md` § User Arbitration, items 7-9.

### `probe-hermes-liveness.py`

Sonde **lecture seule** du « statut de liveness menteur » des crons Hermes (#4247, action #3 — « re-mesurer la proportion de faux `ok` »). Le champ `last_status` de `~/.hermes/cron/jobs.json` est un champ **dernier-écrivain, sans lien avec le fire courant** ; le ledger `executions.db` porte, lui, l'état **par fire** (`claimed`/`running`/`completed`/`failed`/`unknown`, ce dernier écrit par le reaper). Une sonde qui ne lit que `last_status` peut donc voir `ok` — l'estampille d'un run antérieur — pendant qu'un fire est bloqué, sans aucune contradiction visible dans ce champ.

Croise les deux instruments par `job_id` et ventile les faux `ok` par famille :

- **`wedged`** — dernier fire encore `claimed`/`running` au-delà de `--wedged-minutes` (défaut 30) ;
- **`reaped`** — dernier fire `unknown` (le reaper a repris la main) ;
- **`failed`** — dernier fire `failed` alors que le job dit `ok` ;
- **`errored`** — dernier fire porteur d'une erreur alors que le job dit `ok` ;
- **`ok-last-error`** — le job dit `ok` mais `last_error` est renseigné.

Un statut de ledger **hors vocabulaire connu** (`claimed`/`running`/`completed`/`failed`/`unknown`) n'est ni un finding ni un silence : il est surfacé dans `latest_unrecognized_status` — l'instrument ne suppose pas un état qu'il ne sait pas lire.

**`false_ok_pct` est une métrique de croisement ledger** : son numérateur ne compte que des jobs que le ledger a réellement vérifiés. Un signal `ok-last-error` sur un job **sans** ledger reste un finding (contradiction interne à `jobs.json`), compté à part dans `ok_last_error_without_ledger`, mais n'entre jamais dans le pourcentage — qui ne peut pas dépasser 100.

Les familles (a) `no_agent` sans preuve et (b) agent muet de l'issue **ne sont pas mesurables par le ledger** : elles sont silencieuses-**par conception**, et le rappel anti-pendule du diagnostic du 20/10 tient — le correctif est de rendre le silence **distinguable** d'un run qui a rapporté, jamais de transformer le silence en erreur. La sonde ne les invente pas : elle mesure la moitié que le ledger prouve et dit quelle part de la population reste inexpliquée.

- **Schéma tolérant** : la table et les colonnes sont découvertes (`job_id`/`jobid`/`job`, `status`/`state`, `error`/`err`, `finished_at`/`updated_at`/`started_at`…), et `jobs.json` est accepté en liste, `{"jobs": [...]}` ou `{"jobs": {id: {...}}}` — l'instrument ne suppose pas une forme qu'il n'a pas vérifiée.
- **Fail-closed** : entrée absente ou illisible = exit 1, jamais « aucune contradiction » (exit 0) ; pas de table exploitable = erreur, pas un résultat vide. **Gardié par le selftest au niveau CLI** (deux appels subprocess assert exit 1) — un mutant qui remapperait le chemin d'erreur sur exit 0 rend le selftest rouge.
- **Lecture seule** : `executions.db` est ouvert en mode SQLite `mode=ro` + `PRAGMA query_only` (le runtime appartient au siège qui héberge Hermes) ; le selftest vérifie qu'une écriture **échoue**.
- **Aucun secret en sortie** : les payloads des jobs (prompts) et le **texte** des erreurs ne sont jamais imprimés — seulement ids, noms, statuts et la **longueur** de l'erreur.

```powershell
# Sur le siege qui heberge Hermes (defauts ~/.hermes/cron/)
python scripts/diagnostic/probe-hermes-liveness.py

# Cibles explicites + seuil de blocage + sortie machine
python scripts/diagnostic/probe-hermes-liveness.py --jobs <jobs.json> --executions-db <executions.db> --wedged-minutes 60 --json

# Fixture synthetique : une famille par cas + controles negatifs (fire anterieur, fire
# en vol, job sans ledger, statut hors vocabulaire, fail-closed au niveau CLI)
python scripts/diagnostic/probe-hermes-liveness.py --selftest
```

Exit codes : 0 aucune contradiction / 2 findings / 1 erreur d'instrument.

## Identité GitHub par siège (#4150)

### `check-gh-seat-identity.py`

État mesuré de l'option (b) de [#4150](https://github.com/jsboige/roo-extensions/issues/4150) — « un compte GitHub par machine » (décision user du 01/12/2026). Le quota GitHub est **par compte, pas par jeton** : les sièges qui signent encore sous le compte partagé `jsboige` partagent le même seau de 5 000/h et l'épuisent pour toute la flotte (14/11, 19/11, 26/11). L'organe remplace la boucle d'API refaite à la main (03/12 par po-2028, 04/12 par ai-01) et rend le critère de fermeture de l'issue **mesurable** :

- **COMPTE** — le compte du siège existe-t-il ? (`GET /users/{login}`) ; 404 = « pas utilisable comme identité », pas « jamais créé » (un compte suspendu répond 404 aussi).
- **DROITS** — le compte a-t-il `push`/`admin` sur les deux dépôts ? Lu **une fois par dépôt** depuis les drapeaux `permissions` explicites de chaque collaborateur — pas une requête par siège, et pas de dépendance à la sémantique « au moins » du filtre `permission=`.
- **APP** — l'App GitHub du siège (`coursia-lane-<machine>`) est-elle installée sur les dépôts exigés ? Une colonne, pas un verdict. **Au siège local seulement** : sonde `gh api installation/repositories?per_page=100 --jq .repositories[].full_name` sous le jeton de l'App du siège, via le helper CoursIA `gh_seat_config.py run` (chemin `--seat-config`, env `GH_SEAT_CONFIG`, sinon le voisin `../CoursIA/scripts/ci/gh_seat_config.py`) → `installe:2/2` (dépôts exigés présents). Pour les **autres sièges** l'installation ne se lit pas : la colonne y rend l'**activité** du robot dans la fenêtre (`actif:2/2` — les PR qu'il a ouvertes sur les dépôts exigés), `sans-app` quand le siège n'a pas d'App déclarée (table `SEAT_APP_SLUGS` de l'organe), ou `illisible` quand la liste des PR n'a pas pu être lue. `non-mesure` couvre le helper ou le jeton absent (un trou, pas un état) ; `illisible` = sonde lancée et en échec ou sans réponse sous 60 s (le siège n'est alors pas `pret`). Plus de `GET /apps/{slug}` : il répond 404 pour une App **privée** (mesuré le 22/12 : 404 pour les 9 slugs `coursia-lane-*`, dont `coursia-lane-po-2024` qui agit sur le dépôt) et ne prouvait donc aucune absence. Recette (clé, commandes, limites) : [`docs/harness/reference/gh-seat-app-recipe.md`](../../docs/harness/reference/gh-seat-app-recipe.md).
- **IDENTITE** — le siège local est-il connecté sous sa propre identité (`GET /user`, ou `--identity` quand le jeton d'App ne peut pas appeler `/user` — 403 « Resource not accessible by integration ») ? Identité **ambiante** du harnais qui lance l'organe : sur un siège qui pose plusieurs identités elle dépend de la session, et elle n'est mesurable que sur le siège local (les autres portent `n/a`). Elle est comparée au compte du siège **et** à son App (`<slug>[bot]`) : une lane sous la sienne est `propre`.

Le quota est lu dans les **en-têtes des réponses qui ont servi les appels** (`X-RateLimit-*`), jamais dans `gh api rate_limit` : l'endpoint REST rend une seule cellule, parfois différente de celle qui sert la requête suivante (mesuré le 08/11 : deux cellules à fenêtres indépendantes, ancres ~17,7 min d'écart). `--probe` ajoute la cellule GraphQL (1 point, sonde minimale).

Verdicts par siège (29/12/2026 — la décision du 23/12, plus aucun compte créé, change le fond) : `pret` (un **canal d'écriture** mesuré sur chaque dépôt : droits du compte, activité du robot — App ou compte — dans la fenêtre de 7 j, ou installation de l'App au siège local ; et identité propre pour le siège local) · `geste-user` (le compte **existe** mais n'a pas les droits là où aucun canal ne couvre : les droits doivent être donnés) · `hors-canal` (pas de compte — plus aucun ne sera créé — et **aucun canal mesuré dans la fenêtre** ; **n'échoue pas** l'organe, il est nommé dans le résumé) · `lane` (canal partout, mais identité active différente : à la lane de se connecter) · `illisible` (une colonne n'a pas pu être lue — pas de réponse, ou 403/429/5xx : échec de mesure, pas un état).

Exit fail-closed : `0` tous les sièges prêts ou `hors-canal` · `1` au moins un siège non prêt (geste user ou lane) ou une colonne illisible · `2` l'instrument ne peut pas mesurer (`gh` absent ou non authentifié, manifeste illisible, roster vide, siège local sans nom : ni `COMPUTERNAME` ni nom d'hôte). Le siège local est nommé par `COMPUTERNAME`, sinon par le premier label du nom d'hôte ; s'il n'est pas parmi les sièges mesurés (nom d'hôte hors roster), aucune identité n'est comparée et l'organe le dit (stderr, `localSeatMeasured: false` dans le JSON). Coût : **~20 appels REST** en mode flotte (9 sièges : 2 listes de collaborateurs, 1 à 2 pages de PR par dépôt, 9 `GET /users`, 1 identité, 1 sonde d'installation), 8 sur un siège seul — **0 point GraphQL** sauf `--probe`. À réserver au coordinateur, pas à chaque lane à chaque cycle.

```bash
# Le siege local
python scripts/diagnostic/check-gh-seat-identity.py

# La flotte (manifeste de flotte), avec la cellule GraphQL et un journal JSONL
python scripts/diagnostic/check-gh-seat-identity.py --fleet --probe --log .tmp/gh-seat-identity.jsonl

# Un roster explicite, sans la sonde d'App, sortie machine-readable
python scripts/diagnostic/check-gh-seat-identity.py --machines myia-po-2024,myia-po-2025 --no-app --json
```

Tests : `scripts/testing/python/test_check_gh_seat_identity.py` (63 tests, `gh` et le wrapper de siège simulés sur les deux rampes — aucun réseau, aucun jeton). Doctrine et mesures d'origine : [`docs/harness/reference/github-cli.md`](../../docs/harness/reference/github-cli.md) § « Quota GraphQL » ; recette de l'App de siège : [`docs/harness/reference/gh-seat-app-recipe.md`](../../docs/harness/reference/gh-seat-app-recipe.md).

## Sondes d'indexation sémantique

### `probe-semantic-known-answer.py` (#4352, critère 4)

Sonde à réponse connue pour la recherche sémantique : **indexe une session connue, puis vérifie qu'une requête `roosync_search(semantic)` sur une phrase de cette session la classe dans le top 5**. Deux phases, deux sièges — la phase INDEX vit sur le siège qui possède la session, la phase VERIFY peut tourner sur n'importe quel siège (contrôle cross-siege du trou de partition flotte #4352).

- **Succès d'indexation sous ses DEUX formes, et `0` n'est pas un échec** (crit. 4, mesure ai-01 28/10) : le chemin en ligne (`queued:false`) répond en **Markdown** — `# Indexation sémantique terminée` + `**Chunks indexés:** N` (`index-task.tool.ts:108`) — et, depuis ms#1560, y ajoute un **bloc JSON embarqué** (`{success, chunksExtracted, subChunksBuilt, dedupSkipped, chunksIndexed, missingVectors, reason}`). Exiger `success:true` dans un JSON faisait donc lire **tout succès inline comme une panne** : premier `--index` live sur ai-01 → exit 2 `INSTRUMENT_ERROR` alors que l'indexation avait abouti (verdict faux, mesure saine — 3e variante de la classe « verdict masqué »). La sonde normalise les deux formes (`form: "json"|"markdown"`, clé `chunks_indexed` unifiée) et **poursuit vers VERIFY sur 0 chunk** : 0 veut le plus souvent dire « déjà indexée pour cette tâche » (dédup ms#1557), et c'est la recherche qui tranche — jamais un compteur. Le succès Markdown seul reste couvert (serveurs antérieurs à ms#1560) ; une réponse `# Erreur d'indexation`, un `success:false` ou un texte vide restent des échecs. **Précédence** : quand un bloc JSON **portant une clef `success`** accompagne l'en-tête Markdown, c'est lui qui fait foi — un `success:false` derrière « terminée » est un échec, pas un succès (cas aujourd'hui injoignable côté serveur, rendu impossible ici, file `20261028i` suivi 1) ; un JSON **sans clef `success`** est du contenu cité (aperçu de résultat d'outil) et ne prime pas sur l'en-tête.
- **Résolution de session** via `conversation_browser(list)` — fenêtre 24 h et 10 Ko-2 Mo (au-delà, l'indexation synchrone risque le timeout outil 300 s, trou g3) ; **jamais de lecture directe du JSONL** (#1785).
- **`source: "claude-code"` obligatoire à l'indexation** : le défaut du service est `roo`, qui résout `<location>/tasks/<id>` — un **répertoire** de tâche. Une session Claude Code est un `.jsonl` plat, résolu par l'autre branche : sans ce champ l'indexation échoue à coup sûr (« Task directory for '…' not found in any storage location », mesuré 28/10 sur 3 candidats). La sonde le déduit de `source` au listing.
- **Borne dure 300 s nommée, pas subie** : au-delà de la taille, `roosync_indexing` rend `-32603 « timed out after 300s »` — le transport MCP coupe **avant** toute réponse d'indexation. La sonde étiquette l'essai `[g3: indexation SYNCHRONE bornée à 300 s]` et propose `--task-id` sur une session plus petite, au lieu de rendre « instrument en panne ».
- **`queued:false` explicite** (#4352 g3) : depuis ms#1543 l'indexation **met en file par défaut** et rend aussitôt — « en file » n'est pas « indexé », or la sonde a besoin d'un index **terminé** avant d'extraire sa phrase. Dans un enfant spawné le défaut échoue même franchement (`isError:true`, « queued (défaut) exige le state du processus hôte »). La sonde demande donc explicitement le chemin en ligne ; son timeout reste alors borné par la limite 300 s du transport (défaut g3, nommé dans le label d'échec).
- **Extraction de phrase** distinctive par balayage inversé (contenu tardif = plus spécifique) sur l'**arbre texte multi-lignes** du `view` (`detail_level: "summary"` — le vocabulaire de `view` est `skeleton|summary|full` SEULEMENT, garde #3187 ; « Compact » appartient à `summarize`). Le **préfixe de rendu `| `** est retiré avant tout filtre : le renderer préfixe chaque ligne de message `<indent>    | <ligne>` (`view-conversation-tree.ts:1245`), et le filtre markdown `|` (juste par ailleurs) rejetterait **toute la prose réelle**. Les **lignes du renderer** sont exclues (`[🛠️ …] → success (hh:mm:ss)`, `[⚙️ …]`, `[NOTIF]`, `[⏱`, `[... N message(s) omise(s) ...]`, `• ` diagnostics de troncature, `▶️ Task:`, `====`) : elles ne sont pas indexées telles quelles (un tool est stocké sous `Tool call: <name> with args …`, `ChunkExtractor.ts:1031`) — en retenir une donne un FAIL garanti ou un PASS accidentel (review #4398 r3 : mesuré 3 candidats sur 3 chez ai-01). S'y ajoutent les filtres anti-secrets (`API_KEY`, `sk-`, `ghp_`, `BEGIN … PRIVATE`…), anti-bruit non sémantique (lignes d'outil, markdown lourd) et **préfixes d'erreur serveur** `Erreur:`/`Error:` — un message d'erreur fait 60-240 caractères et passe toutes les autres bornes, il ne doit jamais devenir la phrase de sonde (review #4398).
- **Sorties d'outil génériques refusées + rareté mesurée** (file 20261028i, mesure ai-01 28/10) : le verify live a FAIL sur « Message ajouté au dashboard 'workspace-roo-extensions' » — la ligne de succès standard de **chaque** append, présente dans des centaines de sessions : ce FAIL ne mesurait rien. Désormais (1) `pick_phrase` refuse statiquement les sorties d'outil génériques (`Message ajouté au dashboard`, `Message envoyé`, en-têtes de boîte) et les en-têtes gras (`**Tâche:**`, `**Status**`…), **sur la ligne nue** — les décorations `✅`/`[OK]`/`Succès :` sont retirées avant le test (review #4412 : `✅ Message ajouté…` passait le `startswith` brut), et une ligne de tableau markdown dont le premier `|` a été consommé par le préfixe de rendu est refusée par sa signature ` | ` ×2 ; (2) la phrase retenue doit être **rare** : un **scan verbatim local** (`--corpus-dir`, défaut `~/.claude/projects`) la retrouve dans **exactement 1 session** (la cible), sinon la candidate suivante est essayée (≤ 5 essais, puis échec bruyant qui nomme chaque candidate et son compteur, en séparant « trop banale » de « absente du corpus local ») ; un texte où TOUTE ligne est refusée statiquement échoue avec un message distinct (« filtrage statique », 0 mesure consommée) — pas comme un échec de rareté. **Pourquoi pas la recherche texte** (review ai-01 sur `81fd1c93`) : `roosync_search(action:"text")` découpe la requête en jetons et matche sur **n'importe lequel** (`search-fallback.tool.ts:76-79`, « match ANY token ») en rendant `totalFound = cleanResults.length` (`:247`) — un compte **plafonné** de tâches qui partagent au moins un mot commun ; une phrase présente dans sa seule session y « apparaissait » dans toutes celles contenant « session » ou « dashboard », les 5 candidates s'épuisaient et le verify ne tournait jamais. Le scan lit les transcripts `.jsonl` eux-mêmes, en forme brute **et** échappée JSON (un guillemet y est `\"` : sous-compter serait le sens dangereux, celui qui fait passer une phrase banale pour rare). **Fail-closed** : corpus absent ou vide, session illisible, candidate sans mesure → erreur, jamais un compte nul implicite. **Un spread de 0 est refusé** : la phrase vient de la cible, donc le scan doit la retrouver au moins chez elle ; 0 = corpus incomplet ou phrase mangée par le rendu. La mesure est rapportée dans `rarity` (champs `corpus_sessions` et `spread`) — un verdict live dit alors sur quel corpus et avec quel spread la phrase a été retenue. **Une entrée = une session** : les transcripts de sous-agents (`<session>/subagents/*.jsonl`) sont **écartés, pas lus** — une session est représentée par son transcript de tête seul, le contenu des sous-agents n'est ni balayé ni fusionné (seul leur nombre est rapporté dans l'erreur de corpus vide) ; comptés comme des sessions, ils feraient 2 pour une phrase présente chez la seule cible et l'arme « spread ≤ 1 » refuserait la bonne phrase. **Le compte est par session, PAS par ligne** (review ai-01 r4, 29/10) : une phrase qui réapparaît sur plusieurs lignes du même transcript (une session qui cite sa propre réponse ou un écho d'outil) y compte **une seule fois** — l'ancien incrément par ligne saturait le spread à 2 et refusait une phrase qui n'existait que chez elle. **Éligibilité du corpus** (observation de la même review) : un `.jsonl` n'est une session que s'il est posé dans le layout réel d'une session indexable (`<projets>/<hash>/<uuid>.jsonl`, ou directement dans le répertoire projet) ; `memory/…` et les sous-dossiers plus profonds sont **écartés** et comptés dans le message d'erreur — aucun fichier n'est supprimé. **Lecture linéaire et bornée** (review ai-01 #4412) : le transcript est parcouru **par `readline(plafond + 1)`**, jamais en un bloc — un `for line in fh` aurait encore alloué la ligne entière avant qu'on puisse la mesurer, donc un unique enregistrement géant aurait coûté sa taille. Plafond de ligne 32 Mo ; plafond de fichier **4 Go, garde anti-dérive seulement**. **Mesure web1 29/10** (transcript synthétique de 315 Mo) : pic tracemalloc **0,04 Mo** en lecture linéaire contre **945 Mo** pour l'ancien `read_text` — ~3× la taille du fichier, ratio **21 000** ; 315 Mo balayés en 12,6 s, tracemalloc actif. **Contrôle du cas pathologique** : une **unique** ligne de 100 Mo picote à 67 Mo (bornée par le plafond de ligne) et lève `InstrumentLimit` — elle n'est jamais chargée entière. C'est pourquoi le plafond de fichier n'est **pas** ramené à 100-256 Mo : la mémoire ne dépend plus de lui, et un plafond bas rendrait la sonde inutilisable sur le siège qui a motivé la review (ai-01 porte un transcript de **737 Mo** — à 256 Mo, chaque run y sortirait en exit 2 sans rien mesurer). Un fichier ou une ligne au-delà **ne fait pas sauter le fichier puis PASS** : la mesure lève `InstrumentLimit` et le processus sort en **exit 2 (INSTRUMENT)** en nommant le compte et le volume des exclusions ; `MemoryError` est également mappé en exit 2 (il sortait en exit 1 = FAIL alors que la mesure n'avait pas eu lieu). Depuis le mandat ai-01 du 29/10, `InstrumentLimit` est en outre un **abort global en phase d'index** : elle se propage **immédiatement** hors de la boucle par candidat (elle hérite de `RuntimeError`, le gestionnaire par essai l'avalait — le candidat suivant re-balayait le corpus et re-payait un appel d'index pour le même verdict), un **seul scan** et **aucun appel d'index suivant** ; un wrapper CI (`scripts/testing/python/test_probe_semantic_known_answer.py`) exécute le selftest hors ligne **plus un témoin négatif** — une copie de la sonde privée de la clause d'abort doit faire échouer le selftest, sinon le job CI devient rouge. **Coût** : **une passe par ensemble de ≤ 5 phrases de chaque essai** (un essai = un candidat tenté, ≤ 3 par run — la boucle d'index appelle le scan une fois par candidat), et non une passe par phrase. Repères : web1 315 Mo → 12,6 s (25 Mo/s, tracemalloc actif, donc plancher) ; **ai-01, mesure de la review** : 73-83 s par passe complète sur 7 486 fichiers / 16,1 Go, là où l'ancien chemin en faisait jusqu'à trois (~8 min). Le balayage va au bout du corpus — une phrase rare ne sature jamais — et reste sous le timeout de la phase.
- **Repli textuel refusé** : si le backend d'embeddings tombe, `roosync_search` bascule en recherche **textuelle** et le signale (`semantic_degraded`, `fallback_used`, `actual_search_mode: "text"` — `roosync-search.tool.ts:289-316`). Ces lignes portent aussi un `taskId`, donc une phrase verbatim peut ranker en top 5 : un PASS textuel certifierait le critère 4 avec le **mauvais backend**. La sonde lève un verdict **DEGRADED** (exit 2, mode dans le label), jamais un PASS (review #4398 r2).
- **Erreurs serveur rendues en contenu** (`isError: true`) : `call_tool` lève — sans cette garde le texte d'erreur deviendrait une donnée de sonde (mesuré par Hermes, review #4398 : la sonde continuait vers VERIFY avec le message d'erreur comme requête sémantique). Le drapeau est lu **au niveau du résultat** (`{content: […], isError: true}` — `conversation-browser.ts:351/373/473`, `index.ts:755`), pas par bloc de contenu : la forme testée par le selftest est celle que le serveur émet réellement (review #4398 r2).
- **Transport autonome** : spawn d'un enfant RSM en stdio (JSON-RPC), entrée résolue via `build-current` — aucun état de session hôte n'est supposé, la sonde marche depuis un checkout quelconque avec `--rsm-dir`.
- **Résultats d'outil parsés depuis le JSON pretty-printé embarqué** dans `content[0].text` (première `{` à dernière `}`), avec trailers `[NOTIF]`/timing tolérés — le piège qui a fait échouer la sonde §1.4 de #4131 deux fois avant correction.
- **Fail-closed** : réponse non parsable, indexation en échec, recherche non sémantique ou enfant muet = exit 2 (erreur d'instrument / DEGRADED), jamais un FAIL silencieux ; le selftest hors ligne couvre phrase (fixture `view` en **forme de renderer réelle**, avec assertions anti-renderer), rejet erreur-comme-phrase, refus des sorties d'outil génériques + rareté **verbatim** mesurée (spread e2e sans aucun `roosync_search` : la ligne à 3 sessions écartée, la prose cible retenue à 1 ; une phrase dont seuls les **jetons** sont partagés reste à 1 et non 4 ; guillemet échappé reconnu ; corpus absent ou vide refusé ; **répétition d'une même phrase sur plusieurs lignes d'une session comptée UNE fois** (le compte est par session) ; la même phrase dans deux sessions distinctes sature toujours ; des **candidates répétées** ne changent pas la mesure et l'arrêt précoce après saturation reste atteint ; un `.jsonl` hors layout de session est écarté du corpus), vocabulaire + arguments du `view` et `source:"all"` du `list`, `createdAt` non-texte écarté, parsing, rang top-5, refus du repli textuel (drapeau **et** mode seul), timeout d'enfant muet et `isError` au niveau résultat.

```bash
# Auto-contrôle local (index + verify sur le même siège)
python scripts/diagnostic/probe-semantic-known-answer.py

# Contrôle cross-siège : phase A sur le siège propriétaire…
python scripts/diagnostic/probe-semantic-known-answer.py --index
# …copier task_id + phrase, puis sur un AUTRE siège :
python scripts/diagnostic/probe-semantic-known-answer.py --verify \
    --task-id claude-c--dev-roo-extensions--<uuid> --phrase "..."

python scripts/diagnostic/probe-semantic-known-answer.py --selftest   # fixtures hors ligne
```

Exit codes : 0 PASS (top 5 atteint) **ou INDEXED** (phase `--index` seule réussie — un wrapper qui enchaine A puis B ne doit pas s'arrêter après A, review #4398) / 1 FAIL (sonde saine, critère non tenu — phase verify) / 2 erreur d'instrument **ou recherche servie par un mode non sémantique (verdict `DEGRADED`)**.

### `probe-codebase-search.py` (#4879)

Sonde rejouable de `codebase_search` **par l'interface MCP** : un enfant RSM neuf en stdio (client `McpChild` de la sonde ci-dessus), `initialize`, puis un `tools/call` par cas, l'un après l'autre — jamais un test de charge. Chaque cas est noté sur trois axes séparés : **transport** (réponse JSON-RPC avant 90 s), **pertinence** (chemin attendu dans le top 5, cas à réponse connue seulement) et **latence** (budget du cas). Une réponse de dépassement classée (`qdrant_backend_slow` + phase) = transport OK, latence en échec, aucun verdict de pertinence. Chaque ligne porte aussi la résolution de collection (écrivain, liveness, build servi) ; les extraits ne sont jamais imprimés. Cas : `codebase-search-probe-cases.json` ; seuils motivés, inventaire des tests et angles morts : [`codebase-search-probe.md`](../../docs/harness/reference/codebase-search-probe.md) ; notation testée hors ligne en CI (`scripts/testing/python/test_probe_codebase_search.py`).

```bash
python scripts/diagnostic/probe-codebase-search.py
python scripts/diagnostic/probe-codebase-search.py --only known-answer-roo-extensions
```

Exit codes : 0 tous les cas exécutés passent / 1 un cas échoue / 2 erreur d'instrument (enfant muet, fichier de cas invalide). Un cas dont le workspace est absent du siège sort `skipped`.

### `g6-pass-bound.py` (#4352, critère g6)

Juge une **passe d'indexation** contre le **paceur**, pas contre une horloge plate. Le critère « 10 min, 5/5 » condamnait un worker sain : la passe de 655 s mesurée sur po-2028 (28/10) vaut `109 requêtes × 6 s` à `EMBEDDING_OPS_PER_MINUTE=10`, soit exactement ce que le paceur autorise.

- **Borne dérivée sur les REQUÊTES** : `Δrequests × (60 000 / EMBEDDING_OPS_PER_MINUTE) × marge (1,5)` — `Δrequests` lu sur une fenêtre qui **contient** la passe (dernière `[EMB-METRICS]` avant le début, première après la fin). **Pas `called`** : `called` compte des **sub-chunks** (`+= batch.length`, `VectorIndexer.ts:1067`) quand le paceur compte des **requêtes** (`acquireEmbeddingSlot:216`) — au batch de 16 par défaut la borne sur `called` était 16× trop généreuse, donc aveugle (revue ai-01, 29/10 ; défaut mesuré, pas théorique).
- **Vivacité jugée séparément** : `[EMB-METRICS]` est émis à chaque intervalle même quand rien ne passe ; une passe de N intervalles doit montrer ~N de ces lignes. Plus de `--max-missing` (défaut 2) intervalles muets = violation, la borne seule ne suffit pas.
- **Recouvrement assumé, pas masqué** : la fenêtre du paceur est **par process**, donc les requêtes d'un callback concurrent sortent du même plafond. `Δrequests` est le plafond du temps mural — la question posée est « retenu seulement par son propre débit ? », jamais « cette tâche était-elle lente ».
- **Fail-closed** : fenêtre non fermée, reset de compteur (redémarrage), ligne sans horodatage nécessaire à la fermeture, **ou métriques sans `requests=` (build antérieur au compteur)** → verdict `INSTRUMENT` (exit 2), jamais `PASS` par silence. Un log sans `pass done`, une entrée malformée (`ValueError`), **une source de taux non numérique, un `--env-file` illisible, un `--env-file` sans la clé faute d'env opérateur, et un paceur désactivé (taux 0 → borne vacante)** sont aussi des exit 2. Nuance sur le dernier point : le refus « sans la clé » ne vaut que **tant que le rang 2 (env opérateur) ne la porte pas** — quand il la porte, c'est lui qui s'applique et l'absence dans le fichier est sans effet (l'outil ne devine pas, il applique le rang supérieur). Un `pass done` **sans horodatage** rend tout le run `INSTRUMENT` (follow-up 1, 31/10) — une passe violante enregistrée sans son horloge ne doit pas disparaître du verdict.
- **`VIOLATION` prime sur `INSTRUMENT`** dans le verdict global (follow-up 2, 31/10) : un log portant les deux sort **1**, pas 2 — masquer une violation mesurée derrière un trou d'instrument est la panne la plus grave. Les lignes sont jugées par **ordre d'horodatage**, pas par ordre du fichier (follow-up 5).
- **Le taux vient du RSM mesuré, avec provenance** (CHANGES ai-01 29/10) : précédence `--ops-per-minute` > **env opérateur (portée hôte)** > `--env-file <rsm>/.env` > défaut 10/min — miroir de la résolution du RSM lui-même (host > `.env`, #2719 ; follow-up 3, 31/10 — la première version avait les rangs 2-3 inversés). Quand l'env et l'env-file portent la clé, la valeur env-file est rendue **`SHADOWED`**, jamais utilisée. `export KEY=VALUE` est accepté dans l'env-file (follow-up 4). La source est toujours rendue (`rate: N/min (source: …)`, champ `rate_provenance` en JSON). La conversion env se faisait à la construction du parser et s'échappait en traceback (**exit 1 lu comme VIOLATION**) — résolue paresseusement, surchargeable par CLI.
- **`rate_limited=` est un témoin, pas une clé** : un delta positif dans une fenêtre jugée dit que le paceur a attendu ; il n'identifie jamais le plafond configuré.
- **La borne n'établit pas la cause exclusive** : les consommateurs non pacés (search/query) partagent l'embedder et leur latence peut gonfler le temps mural sans apparaître dans `Δrequests`.
- **`pass done` est la ligne qui rend la borne calculable** (ms#1572) : sans elle, la durée de passe ne se déduisait qu'après coup des deltas de `called=`.
- **Selftest branché en CI** : `scripts/testing/python/test_g6_pass_bound.py` (job statique, `unittest discover`). La fixture qui reproduit le défaut du 29/10 — 655 s, 400 sub-chunks, 5 requêtes → `VIOLATION` là où la borne sur `called` disait `PASS` — et celle du paceur désactivé (taux 0 → `INSTRUMENT`, jamais `PASS` à allocation infinie) ne peuvent plus pourrir en silence. Les cinq follow-ups de la revue (31/10) ont chacun leur fixture et leur test wrapper : untimed `pass done`, violation non masquée, précédence host > env-file + `SHADOWED`, syntaxe `export`, log hors ordre.

```bash
python scripts/diagnostic/g6-pass-bound.py --log <log RSM>
python scripts/diagnostic/g6-pass-bound.py --log <f> --json
python scripts/diagnostic/g6-pass-bound.py --log <f> --env-file <rsm>/.env
python scripts/diagnostic/g6-pass-bound.py --selftest    # 11 fixtures hors ligne
```

Exit codes : 0 toutes les passes dans la borne et cadence préservée / 1 au moins une violation (dépassement **ou** tick affamé — prime sur `INSTRUMENT`) / 2 erreur d'instrument.

## Store partagé RooSync (GDrive)

### `measure-gdrive-write-freeze.ps1` (#4131, Phase D)

Instrument **lecture seule** du critère de bascule PG : les familles `inventories*`, `messages*` et `.machine-registry*` du shared state G: sont-elles **gelées (aucune écriture) depuis 24 h** ? Tant qu'un siège écrit, GDrive reste dans le chemin critique et la rétrogradation en export n'est pas acquise. Le script ne décide de rien d'autre : il mesure des mtimes et rend un verdict, sans interprétation.

- **Les jumeaux comptent comme des instances à part entière** (`inventories (2)`, `messages (2)`, `.machine-registry (1).json`). Un siège lié à un jumeau écrit exactement pareil : un instrument qui ne regarderait que le nom canonique annoncerait `FROZEN` pendant qu'un jumeau est chaud. **Le suffixe est l'ordre de matérialisation LOCAL de DriveFS** — le même dossier s'appelle `(2)` sur un siège et `(1)` sur un autre (mesuré 30/10) : la mesure s'agrège **par siège, puis se somme**, jamais par un nom supposé flotte.
- **La décision lit l'âge BRUT**, l'arrondi n'est que l'affichage : 23 h 58 s'affiche `24,0` et reste ACTIVE sous un seuil de 24 h.
- **Exit codes** : 0 `FROZEN` (critère atteint) / 1 `ACTIVE` (critère non atteint, chaque instance chaude est nommée avec son âge) / 2 **erreur d'instrument** — chemin partagé illisible, famille sans aucune instance (sinon un nom disparu passerait pour un gel), **ou une énumération en échec**.
- **Fail-closed sur l'énumération** : une entrée de famille lisible au niveau parent mais illisible dedans (jonction cassée, répertoire inaccessible) rend `[INSTRUMENT] enumeration inside <chemin> errored: …` + exit 2. Sans cette garde, la récursion rend 0 fichier et le mtime de l'entrée — sa date de création, donc « maintenant » — fabrique un `ACTIVE` sur une écriture qui n'a jamais eu lieu (mutation vérifiée : suite (e) rouge sur le script privé de la garde).
- **Suite Pester** : `scripts/diagnostic/measure-gdrive-write-freeze.Tests.ps1` (5 cas, exécutés par `marshall-scripts-pester` sur `windows-latest` — l'enfant est `powershell.exe` 5.1, absent des runners ubuntu) : (a) gel → `MET` en listant les familles vues, (b) jumeau chaud → `NOT-MET` en le nommant, (c) famille absente → exit 2 en la nommant, (d) âge brut vs arrondi, (e) énumération en échec → exit 2.

```powershell
# Verdict Phase D sur le shared state par défaut (G:\Mon Drive\...\RooSync\.shared-state)
powershell -ExecutionPolicy Bypass -File scripts\diagnostic\measure-gdrive-write-freeze.ps1

# Store et seuil explicites (l'instrument est aussi pilotable en fixture)
powershell -ExecutionPolicy Bypass -File scripts\diagnostic\measure-gdrive-write-freeze.ps1 -SharedPath <chemin> -FreezeHours 24
```

Lecture seule de bout en bout : aucun fichier écrit, aucune purge, aucun resync forcé — le calendrier de bascule appartient à #4131, pas à l'instrument. Verdicts datés publiés sur #4131 (30/10 19:52Z et 31/10 07:53Z sur le siège po-2025 : `NOT-MET 6/6`).

## Compteurs mémoire

### `log-commit-charge.ps1` (#2992)

Logger read-only du commit charge Windows (`CommittedBytes` / `CommitLimit`), écrit pour mesurer le **pic de commit pendant le chargement d'un modèle vLLM** — jamais mesuré car rien sur l'hôte ne logge ces compteurs en continu. Une ligne JSON par échantillon (`samples.jsonl`) + un `_summary.json` écrit en sortie **y compris sur Ctrl+C** (bloc `finally`), avec pour chaque échantillon : commit, limite, `FreeVirtualMemory` (KB), pagefile alloué, pools, somme du commit privé des processus, et le solde **non attribué** (commit − processus − pools — page tables, sections, driver-locked).

- **Locale-proof par construction :** lit uniquement des classes CIM aux noms de propriétés anglais sur toute locale (`Win32_PerfFormattedData_PerfOS_Memory`, `Win32_OperatingSystem`, `Win32_PageFileUsage`). L'original archivé (`_archive/cleanup-3323-2026-08-31/`) lisait les compteurs perf par nom anglais via `Get-Counter` → silencieusement vide sur locale FR (défaut connu #2992). `Get-Counter` est ici interdit par les tests.
- **Auto-validation :** chaque échantillon porte les deux sources de l'identité `FreeVirtualMemory ≈ CommitLimit − CommittedBytes` (vérifiée sur machine FR : écart ~0,14 % de la limite) — un échantillon incohérent se voit sans instrument externe.

```powershell
# Runbook #2992 (avant le prochain restart vLLM sur ai-01) :
powershell -ExecutionPolicy Bypass -File scripts\diagnostic\log-commit-charge.ps1 `
    -OutputDir C:\temp\memdiag\peak -IntervalSec 10
# puis, dans un autre terminal : docker start myia_vllm-...
# stop par Ctrl+C une fois le modèle chargé ; poster samples.jsonl sur #2992.
```

Tests Pester : `scripts/testing/unit/log-commit-charge.Tests.ps1` (13 tests — contrat statique toutes plateformes + micro-run live Windows avec l'identité sémantique à 2 % de tolérance).

### `measure-wsl-commit.ps1` (#5222)

Photographie **read-only** de ce que la VM WSL 2 coûte au siège en commit charge, en un seul document JSON qui apparie les deux côtés du mur :

- **côté Windows :** `vmmemWSL` (commit privé, working set, pic), commit du siège (`CommittedBytes` / `CommitLimit`), RAM, pagefile, pages GPA de la partition d'hyperviseur (`Win32_PerfFormattedData_HvStats_HyperVHypervisorPartition`) ;
- **côté invité :** `/proc/meminfo` (`Committed_AS`, `CommitLimit`, `Shmem`, swap), `vm.overcommit_memory` et consorts, et **un bilan par espace de noms PID**. `/proc` est filtré par espace de noms : une distribution sœur cache les processus d'une autre, donc chaque distribution **Running** est sondée et aucune n'est démarrée (mesuré sur ai-01 le 08/12 : environ 17 Gio de VMAs privées inscriptibles visibles depuis `Ubuntu`, environ 200 depuis `docker-desktop`) ;
- **dérivés :** `commit / memory=`, `commit − pages GPA`, `commit − Committed_AS`, `Committed_AS − VMAs anonymes privées`, et les deux critères de sortie de #5222 (`commit ≤ 1,5 × memory=`, `commit du siège < 80 %`).

Locale-proof comme #2992 (classes CIM, jamais `Get-Counter`). La seule écriture est `-OutputFile`. PS 5.1 compatible, ASCII pur.

Trois transports que le fichier et ses tests épinglent, chacun ayant produit une réponse fausse en silence pendant l'écriture :

- `wsl.exe` prend la valeur de `-d` au littéral, guillemets compris : `-d "Ubuntu"` répond `WSL_E_DISTRO_NOT_FOUND` ; un nom n'est donc jamais quoté, et un nom contenant une espace ne peut pas voyager du tout : il est listé, non sondé, et signalé dans `Errors` ;
- sous .NET Framework, `Process.StandardInput` écrit dans le tube, avant tout, le préambule de l'encodage d'entrée console (`sh: 1: <U+FEFF>echo: not found`) ; le script invité voyage donc en base64 sur la ligne de commande, jamais sur stdin ;
- un `/proc/<pid>` disparu entre listage et ouverture est fatal pour gawk en opérande fichier (les lanceurs CI font naître et mourir des processus en continu) ; le shell pipe un flux `P <pid>` + `status` + `maps`, et l'awk ne lit que son entrée standard.

Auto-validation : la somme des VMAs privées inscriptibles lue dans `maps` ne peut pas dépasser `VmData` (compteur noyau de toute VMA lisible et inscriptible) ; un écart entre dans `Errors`.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\diagnostic\measure-wsl-commit.ps1 `
    -OutputFile C:\temp\wsl-commit.json
# -NoGuest : côté Windows seul ; -Top 20 : classement ; -Json : document sur stdout
```

Code de sortie 0 dès que l'instrument a tourné ; les constats sont dans le document (`Derived.ExitCriterion*`). La mesure de référence de #5222 se prend **deux fois à 24 h d'intervalle** sur le siège concerné.

Tests Pester : `scripts/testing/unit/measure-wsl-commit.Tests.ps1` (48 tests : 11 de contrat statique + 32 de fonctions pures sur les chiffres mesurés des deux sièges, toutes plateformes, + 5 en exécution réelle Windows — la couche live tourne dans la suite Windows de la CI).

## Scan des dashboards par noms connus (#4434)

### `scan-dashboards-known-names.ps1`

Inventorie les fichiers dashboard du store partagé **par noms connus, jamais par
énumération** — pour les sièges où DriveFS gèle l'énumération (>25 min mesuré)
alors qu'un `Get-Item` sur un nom connu rend en <1 s (mesure #4488, 02/11).

La liste des noms légaux vient du **miroir PG** (`roosync_dashboard
action:"list"` → `.dashboards[].key` + `.lastModified`), pas du répertoire :
sauvegarder la sortie dans `keys.json` (`[{"key":"workspace-X","lm":"…Z"}]`).

*   **Bornes :** aucun `Get-ChildItem` ; budget total (`-BudgetSec`, défaut
    240 s) qui rend le résultat partiel ; comptage des sondes lentes (>3 s).
*   **Fourches DriveFS :** sonde ` (N).md` (N ≤ `-ForkDepth`, défaut 5) pour
    les clés écrites dans les `-HotDays` derniers jours uniquement — les
    collisions same-second laissent des fourches `(N)` (mémoire flotte).
*   **Sortie :** une ligne par clé (taille, mtime UTC, latence sonde) + un
    résumé JSON (probes/found/missing/forks/slow/elapsed).

```powershell
powershell -ExecutionPolicy Bypass -File scan-dashboards-known-names.ps1 -KeysFile keys.json
```

## Pester inline : variables `$p` / `$d` écrasées

### `check-pester-inline-scope.ps1`

Un `Invoke-Pester` appelé dans le script lui-même (Pester ≤ 6.2.0) remplace `$p` et `$d` de l'appelant ;
un `Out-File -FilePath $p` écrit alors dans le module Pester installé (#5723). L'organe lit l'arbre
syntaxique des `.ps1` et `.psm1` et nomme les lectures de `$p` / `$d` qui suivent un tel appel.
Lecture seule. Exit `0` rien, `1` au moins un constat, `2` rien n'a été analysé (chemin introuvable ou sans script).

```powershell
powershell -ExecutionPolicy Bypass -File scripts/diagnostic/check-pester-inline-scope.ps1
powershell -ExecutionPolicy Bypass -File scripts/diagnostic/check-pester-inline-scope.ps1 -Path <fichier ou dossier>
```

## Intégrité des arbres npm (vitest ↔ runner ↔ lockfile)

### `check-node-tree-integrity.py`

Mesure l'**écart d'un arbre npm** — pas la cause d'un échec de lancement. Le
« Vitest failed to find the runner » qui a coûté un cycle à la lane po-2023 (28/11)
n'est **pas** un écart d'installation : l'arbre où il a été observé rend `OK` ici.
Sa cause mesurée est la **casse de la lettre du lecteur** au lancement
(`process.cwd()` en `d:`, lanceur en `D:`), documentée dans `scripts/README.md` et
dans le README racine. Ce que la sonde mesure : `vitest` et `@vitest/runner`
sortent en version **lockstep** (3.2.4/3.2.4, 3.2.7/3.2.7) ; un runner résolu dans
une autre version que le `vitest` installé est un **écart de l'arbre** — il ne
nomme pas ce message.

*   **Lecture seule, aucun appel npm** : compare, par arbre, la version
    **installée** de `vitest`, la version **résolue** de `@vitest/runner`, la
    version **verrouillée** (lockfile) et la **plage déclarée**
    (`package.json`).
*   **Périmètre** : la racine du dépôt et les arbres sous `mcps/internal` (le
    serveur RSM est la racine npm workspaces `packages/*` +
    `servers/roo-state-manager`). Les autres arbres (`mcps/external/*`,
    `mcps/forked/*`, `zoo-code`, `roo-code`) sont des **dépôts étrangers** : leurs
    versions sont les leurs, les comparer au lockfile de roo-extensions n'aurait
    aucun sens.
*   **Lockfile governing** : celui de l'arbre, ou celui de la racine workspaces
    qui l'englobe. Un lockfile hérité d'un parent **sans** lien de workspaces est
    **écarté** (jamais de faux verdict).
*   **États** : `OK` · `DRIFT` (installé ≠ verrouillé) · `UNSATISFIED` (installé
    hors plage déclarée) · `PAIR-MISMATCH` (vitest installé ≠ `@vitest/runner`
    résolu) · `NO-INSTALL` (vitest déclaré mais absent — le garde racine
    `vitest.config.ts` #3009 attend explicitement l'absence de `node_modules` à la
    racine) · `OUT-OF-SCOPE` (l'arbre ne déclare pas vitest) · `UNREADABLE` (un
    fichier requis — lockfile, `package.json` — est illisible ou inexploitable :
    aucun verdict).
*   **Plages déclarées** : les plages **caret** suivent la **sémantique npm**, pas
    « majeure + 1 » — `^1.2.3` = `>=1.2.3 <2.0.0`, mais `^0.2.3` =
    `>=0.2.3 <0.3.0` (borne haute sur la **mineure**) et `^0.0.3` =
    `>=0.0.3 <0.0.4` (borne haute sur le **patch**). Un `vitest` 0.9.0 sous une
    plage `^0.2.3` déclarée est donc **hors plage** (`UNSATISFIED`), pas
    conforme (#5748).
*   **Remède** : reinstaller l'arbre depuis son lockfile (`npm ci` dans ce
    répertoire). L'instrument ne lance jamais npm — un diagnostic qui réécrit
    l'arbre qu'il diagnostique n'est plus un diagnostic.

```powershell
# Diagnostic de siege
python scripts/diagnostic/check-node-tree-integrity.py
# Autre checkout / sortie machine-readable
python scripts/diagnostic/check-node-tree-integrity.py --repo D:\Dev\roo-extensions --json
# Fixture synthetique (etats OK / DRIFT / PAIR-MISMATCH / NO-INSTALL / UNREADABLE)
python scripts/diagnostic/check-node-tree-integrity.py --selftest
```

Exit codes : `0` = rien à signaler · `1` = ≥1 finding · `2` = instrument
incapable de mesurer — racine introuvable, aucun arbre, ou ≥1 fichier requis
illisible (son chemin est nommé dans la ligne `UNREADABLE`, et le verdict
« reproductible depuis leur lockfile » n'est pas imprimé).

