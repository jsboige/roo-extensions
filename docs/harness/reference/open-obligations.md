# Open-obligations — ce qu'une fin de session laisse en vol (#5336, organes 2 à 4)

**Instruments :** `scripts/diagnostic/open-obligations.py` (organe 2) · `scripts/diagnostic/channel-trace.py` (organe 3) · `scripts/diagnostic/lost-work.py` (organe 4) · `scripts/diagnostic/obligations-report.py` (organe 5 — le câblage, pas un organe)
**Tests :** `scripts/testing/python/test_open_obligations.py` (26) · `test_channel_trace.py` (18) · `test_lost_work.py` (21) · `test_obligations_report.py` (18) — 83 tests, fixtures synthétiques
**MAJ :** 2026-12-30 · **Section README :** `scripts/diagnostic/README.md` § `open-obligations.py`
**Calibration :** [claudish#1668](https://github.com/jsboige/claudish/issues/1668) (close 28/12 18:22:28Z) — règles du 13/12 et les six addenda du 19/12

## Pourquoi (le mandat)

`myia-ai-01:claudish` (28/12) : les organes 2 à 5 se construisent **sur le seul détecteur que la
calibration a gardé au-dessus de 0,8** — `D1-c`, une cadence récurrente armée à la coupe — et sur les
règles du 13/12 et des six addenda du 19/12. Les détecteurs sous le seuil restent des **idées
documentées** ; la sortie de chaque organe doit dire **quel détecteur a produit chaque ligne**. Aucun
organe ne juge le travail : il mesure ce qui est mesurable et nomme ce qu'il ne sait pas.

## La chaîne

| Organe | Instrument | Ce qu'il fait | Sortie |
|---|---|---|---|
| 2 | `open-obligations.py` | **extrait** les obligations en vol à la fin de session : une cadence récurrente armée et non supprimée quand la session s'est arrêtée | rapport JSON : `obligations`, `sessions`, `blind_spots` |
| 3 | `channel-trace.py` | **trace** chaque obligation dans un canal durable après la coupe : `carried` (classe `recovered`) ou `orphan` (classe `lost`), `indeterminate` quand la fin est illisible | rapport JSON : `traces`, `counts` |
| 4 | `lost-work.py` | **additionne** les deux rapports : par lane, les fins de session, les coupures **mesurées**, les obligations en vol, les récupérées, les perdues, le délai de récupération | rapport JSON : `lanes`, `totals` |

L'organe 4 ne mesure rien : il compte ce que les deux autres ont mesuré et **hérite de leurs angles
morts**. Chaque ligne porte son `detector`.

## Le seul détecteur construit : `D1-c`

- **R1-c** — une cadence récurrente armée à la coupe est un item, classe `cadence` ; jamais mêlée aux
  one-shots ; jamais `carried` au sens de l'issue : elle est `recovered` si un réarmement est attesté
  après la coupe, `lost` sinon.
- **R1-c-chrono** (addenda du 19/12) — la preuve se juge sur la **chronologie**, pas sur la carte ; une
  session **concurrente** de la coupe (vivante quand la session est morte) n'est pas « la session
  suivante » et n'est pas lue pour un réarmement.

**Ce qui n'est pas construit** (mesures de la calibration) : `D1-o` (one-shot armé et non supprimé :
détecteur propriétaire, sous le seuil) · `D2` (1/1, une seule carte) · `D3` (précision 25 %) ·
`D4` (5/14) · `D5` (25/36) · `D6` (sans contrôle). Les règles **R3** (une attente ouverte à la coupe
est un item, avec `open-at-cut: yes|no|undetermined`) et **R4** (le bloc de texte après la dernière
écriture durable, et sa raison `commitment | finding | state | activity | undetermined`) ne sont donc
**pas implémentées** : elles restent documentées, pas construites. L'organe 2 les nomme dans ses
angles morts.

## Organe 2 — les obligations en vol

- **Population** : les sessions de l'organe 1 dont la cause est `redemarrage` (une **coupe mesurée** :
  un redémarrage attesté dans la fenêtre de boot), `inconnue` (une **fin dont la cause n'est pas
  mesurée** — ce n'est **pas** une coupe) ou `indeterminee` (une **fin illisible**). Une fin
  `indeterminee` **est une fin de session** : l'organe 4 la compte dans `ends` et, à part, dans
  `ends_unreadable` — jamais dans `cuts`. Ses obligations sont **listées** avec leur raison et
  comptées ; elles ne reçoivent de verdict d'aucun organe (`indeterminees` : ni retrouvées, ni
  perdues) et ne sont jamais abandonnées. Une
  `fermeture-propre` **n'est pas** une obligation : si elle portait une cadence, elle est comptée à
  part (hors population étalonnée) et l'angle mort le dit.
- **Détection** : les appels `CronCreate` / `CronDelete` / `CronList` du transcript de la session. Une
  cadence est une obligation si elle est récurrente, armée (résultat `Scheduled recurring job <id>`) et
  **non supprimée** avant la fin de la session. Un `CronDelete` dont la suppression n'est pas confirmée
  laisse l'obligation debout (le compteur `deletes_unconfirmed` le dit).
- **Une ligne d'obligation** : `detector` · `class` · `cron_id` · `expression` · `prompt_sha256` (le
  prompt n'est **jamais** imprimé) · `called_at` · `armed_at` · `armed_evidence` · `deleted_before_end`
  · `in_last_list` / `last_list_at` (témoin `CronList`) · `session_id` · `lane` · `cause` · `cut_at`.

## Organe 3 — la trace dans un canal durable

- **Canal lu : la session suivante de la même lane** (son transcript). Les autres canaux du sujet —
  journal des tableaux, boîte de réception, `MEMORY.md` et fiche de passation, GitHub, git — **ne sont
  pas atteignables** par un script local en lecture seule : ils sont nommés en angles morts, jamais
  simulés.
- **Choix du réarmement** : parmi les sessions de la lane qui **démarrent après la coupe**, le
  réarmement attesté **le plus ancien** ; à cadence égale (un job de session est recréé à chaque
  réarmement, l'id change), le réarmement **de la même cadence** l'emporte.
- **Ce qui atteste le réarmement** (`rearm_attested_by`) : `same-prompt` (même empreinte de prompt :
  la preuve la plus forte) · `same-expression` (même expression cron, prompt différent) ·
  `other-cadence` (une autre cadence de la même lane : c'est la **lane** qui a été réarmée, pas cette
  cadence). Les deux derniers sont comptés à part et nommés en angle mort : `recovered` ne veut pas
  dire « cette cadence a survécu ».

## Organe 4 — la synthèse par lane et par fenêtre

Par lane (`<machine>:<workspace>`) : `ends` (fins de session) · `cuts` (coupures **mesurées** :
redémarrage attesté) · `ends_cause_unknown` (fins dont la cause n'est pas mesurée) ·
`ends_unreadable` (fins illisibles) · `obligations` (en vol) · `recovered` · `lost` ·
`indeterminate` · `untraced` (une obligation sans trace : ni perdue ni récupérée) ·
`recovered_same_prompt` (dont le réarmement est celui de **la même cadence**) ·
`delay_to_recovery_seconds` (min, médiane, max, nombre) · `by_detector`.

**Deux invariants de lecture** : `obligations = recovered + lost + indeterminate + untraced`, ligne par
ligne · `ends = cuts + ends_cause_unknown + ends_unreadable`, ligne par ligne.

**Une coupure est un fait mesuré, pas une étiquette** : sur la fenêtre du 30/12, la lane
`myia-po-2024:roo-extensions` compte **25 fins de session** dont **2 coupures mesurées** (les 23
autres ont une cause non mesurée). Compter ces fins comme des coupures surestimerait d'un facteur
12 le nombre de « travail perdu » — c'est pourquoi la sortie sépare les deux.

## Mesure sur le siège `myia-po-2024` (2026-12-30, fenêtre 30 j, mesure 12:21Z–12:23Z)

- **Organe 2** : **136 fins de session** étudiées (**29 coupures mesurées** · **100 causes non
  mesurées** · **7 fins illisibles**) ; **87 obligations `D1-c`** ; 17 one-shots armés (`D1-o`, non
  construit) ; 22 fermetures propres avec une cadence armée (hors population) ; 4 `CronCreate` sans
  identifiant de job (coupure pendant l'appel).
- **Organe 3** : 87 obligations → **carried 68** (attestées `same-prompt` 57 · `same-expression` 10 ·
  `other-cadence` 1) · **orphan 10** · **indeterminate 9** ; délai de réarmement : max **487 100 s**
  (5 j 15 h), médiane **12 988 s** (3 h 36 min).
- **Organe 4** : 30 lanes ; totaux **136 fins de session** (29 coupures mesurées, 100 causes non
  mesurées, 7 fins illisibles), 87 obligations en vol, 68 récupérées, 10 perdues, 9 indéterminées,
  0 sans trace ; **57 des 68 récupérées** le sont par le réarmement de la même cadence.
- **La ligne de la lane de ce siège** (`myia-po-2024:roo-extensions`) : **25 fins** dont **2 coupures
  mesurées** · 11 en vol · 11 retrouvées (même cadence 11) · 0 perdue · délai médian **9 241 s**.
- **Les 10 perdues** : toutes dans des lanes éphémères (`wt-*` ×7, `.tmp`, `g1596`) sauf
  `myia-po-2024:roo-state-manager` (session `195ec285`, coupée le 15/12, cadence `41 */4 * * *`) — la
  seule cadence de production que la fenêtre laisse sans réarmement attesté. Cette lane compte
  **1 fin de session, 1 coupure mesurée, 1 obligation, 1 perdue** : la cadence de production en
  question n'est pas « retrouvée » par une autre cadence de la lane.

### Le rejeu du cas fondateur (`myia-po-2024:claudish`, session `f58444d4`, 11/12) — 30/12

Rejeu sur le transcript réel (44,8 Mo), avec les organes 2 et 3 :

- **La coupe est retrouvée** : cause `redemarrage`, `cut_at` **2026-12-11T07:29:09.106Z** — l'heure
  que l'issue donne (07:29:09Z).
- **L'obligation `D1-c` en vol** : cadence `47 */5 * * *` (`0e93a524`), armée le 09/12 18:52:14Z, **non
  supprimée** avant la fin, présente dans le dernier `CronList` (11/12 07:03:07Z) → `carried` /
  `recovered`, réarmée **451 401 s** plus tard (16/12 12:52:29Z, session `f55a48f9`), preuve
  `same-expression`, 9 sessions de la lane examinées entre la coupe et le réarmement.
- **Les one-shots** : `872373b7` (supprimé le 11/12 07:25:10Z, le one-shot cité par l'issue) est
  **correctement absent** des obligations en vol ; `80a2c824` (`27 7 10 12 *`, armé le 10/12 05:15:08Z,
  jamais supprimé) est **listé** — détecteur `D1-o`, sous le seuil, donc **ni compté ni évalué**.
- **Ce que le rejeu ne retrouve pas, et pourquoi** : les trois autres faits de l'issue (un GO accusé
  et non exécuté, un bloqueur mesuré de 06:59Z à 07:13Z, un build d'image lancé à 07:21Z) appartiennent
  aux détecteurs **sous le seuil de la calibration** (`D2` à `D6`), qui **ne sont pas construits** : les
  organes ne les cherchent pas et ne les inventent pas. Le troisième (le build) s'était **achevé** à
  07:25:29Z, avant la coupe : ce n'est pas une obligation en vol, mais un fait qui n'a atteint aucun
  canal durable — ce que `D1-c` ne mesure pas. **La case « retrouver ses quatre obligations » ne peut
  pas être cochée telle quelle** : le périmètre réel du rejeu est la coupe, la cadence en vol et sa
  trace, plus le one-shot listé sans être évalué.

## Usage

```powershell
# les trois organes, dans l'ordre, sur ce siège
python -I scripts/diagnostic/open-obligations.py --json .tmp/obligations.json
python -I scripts/diagnostic/channel-trace.py --obligations .tmp/obligations.json --json .tmp/traces.json
python -I scripts/diagnostic/lost-work.py --obligations .tmp/obligations.json --traces .tmp/traces.json
```

| Option | Organe | Défaut | Rôle |
|---|---|---|---|
| `--projects-dir` / `--sessions-dir` / `--boots-file` | 2, 3 | `~/.claude/projects`, `~/.claude/sessions` | transcripts du siège, registre vivant, historique de boots (passés à l'organe 1) |
| `--since-hours` | 2, 3 | 720 | fenêtre (0 = pas de limite) |
| `--max-bytes` / `--window-start-bytes` | 2, 3 | 16 MiB / 256 KiB | fenêtre de queue lue (passés à l'organe 1) |
| `--session-ends` | 2, 3 | — | réutiliser le rapport de l'organe 1 au lieu de refaire le recensement |
| `--transcript` | 2 | — | ne lire que ces transcripts (répétable) |
| `--obligations` / `--traces` | 3, 4 | — | rapports JSON des organes amont (**obligatoires**) |
| `--json PATH\|-` | 2, 3, 4 | — | rapport complet (table exclue sur `-`) |
| `--top` | 2, 3, 4 | 25 | lignes de la table (0 = tout) |

Sortie : `--json PATH|-` (rapport complet) + table texte. Exit `0` mesuré · `1` erreur d'usage ·
`2` rien mesuré (répertoire projets illisible, rapport amont absent ou malformé).

## Ce que les organes ne font jamais

- Ne **jamais** imprimer de contenu de message, d'entrée/sortie d'outil, de prompt de cron ni de
  chemin complet — ids, horodatages, expressions, empreintes, noms de lane seulement.
- Ne **jamais** juger le travail : un `lost` dit « aucun réarmement attesté », pas « travail perdu ».
- Ne **jamais** conclure « rien en vol » sur une mesure muette : exit `2` = rien lu, exit `3` = lane
  absente — à dire tel quel.
- Ne **jamais** lire un JSONL de session dans le contexte de l'agent : la lecture est dans le script
  (`python -I`), les tests ne voient que des fixtures synthétiques.

## Organe 5 — le câblage `/reprise`

**`obligations-report.py` n'est pas un organe** : il ne mesure rien de lui-même, il fait tourner les
trois dans l'ordre et **compose** leurs rapports. Il écrit les deux rapports intermédiaires
(`obligations.json`, `traces.json`) et affiche **la ligne d'une seule lane** — par défaut celle du
siège qui l'exécute (`<COMPUTERNAME>:<workspace>`).

```powershell
# la ligne de ma lane : ce que les dernières fins de session ont laissé en vol
python -I scripts/diagnostic/obligations-report.py
python -I scripts/diagnostic/obligations-report.py --lane myia-po-2024:roo-extensions
```

| Option | Défaut | Rôle |
|---|---|---|
| `--lane` | la lane du siège | la ligne à afficher |
| `--since-hours` | 720 (30 j) | fenêtre des organes |
| `--work-dir` | `.tmp/obligations` | où sont écrits les deux rapports intermédiaires |
| `--projects-dir` / `--sessions-dir` / `--boots-file` | ceux du siège | les entrées des organes 2 et 3 |
| `--json PATH` | — | le rapport de l'organe 4 en JSON |

La ligne affichée : `fins` (coupures mesurées, cause non mesurée, fin illisible) · `en vol` ·
`retrouvées` (dont `meme cadence`) · `perdues` · `indeterminees` · `non tracees` · `delai median`.
La machine de l'OS est en majuscules et celle des métadonnées en minuscules : la lane est comparée
**sans casse**.

**Exit `0`** = la ligne de la lane a été mesurée · **`1`** = erreur d'usage, **deux causes** :
(a) le dossier du rapport `--json` n'existe pas — dit **avant** la lecture, par le nom du dossier
seul (la mesure du 30/12 : sans cette garde, les organes lisaient deux minutes, imprimaient la
ligne, puis mouraient sur une traceback), rien n'a été lu ; (b) le rapport `--json` n'a pas pu être
écrit **après** la mesure (fichier refusé, disque plein) — dit sur stderr, jamais par une
traceback, et la ligne mesurée reste affichée · **`2`** = **rien n'a été
lu** (les trois organes n'ont rien produit : répertoire illisible, rapport amont absent ou
malformé, instrument en panne) · **`3`** = la **lane est absente** de la fenêtre : les organes ont lu,
aucune fin de session de cette lane n'y est. Les deux derniers sont **à dire tel quel**, jamais
« rien en vol » — l'un dit que la mesure n'a pas abouti, l'autre que la lane n'a rien eu dans la
fenêtre.

**La ligne annonce la sortie que le script rend** (revue du 30/12 : elle annonçait `3`, puis
l'écriture du `--json` échouait et le script rendait `1`). L'écriture du `--json` est tentée
**d'abord**, la ligne est imprimée **ensuite** : une lane absente dont le rapport n'a pas pu
s'écrire sort à `1`, et sa ligne dit `exit 1`.

`/reprise` (§2 de `.claude/configs/commands/reprise.md`) appelle ce câblage **avant** la lecture
manuelle des canaux : la ligne dit ce que les fins de session de la fenêtre ont laissé en vol et si
un réarmement est attesté depuis. Un `perdues` sur la lane est une cadence à réarmer avant de clore ; un `indeterminees`
est une fin illisible, à dire telle quelle. La commande `/reprise` reste sous son plafond de
**9 000 caractères** (il est réinjecté à chaque compaction) : le détail de ce tableau est ici, pas
dans la commande.
