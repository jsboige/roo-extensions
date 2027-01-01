# Session-ends — recensement des fins de session (#5336, organe 1)

**Instrument :** `scripts/diagnostic/session-ends.py` · **Tests :** `scripts/testing/python/test_session_ends.py` (44 tests, fixtures synthétiques)
**MAJ :** 2026-12-20 · **Section README :** `scripts/diagnostic/README.md` § `session-ends.py`

## Pourquoi

L'issue #5336 demande un recensement des fins de session, par lane et par siège : première et
dernière inscription, taille, cause **quand elle est mesurée**. Cas fondateur (myia-po-2024:claudish,
11/12) : un `handover-*.md` écrit à 05:10Z, puis 79 enregistrements d'assistant et 84 appels
d'outils de travail, dernier arrêt sur `tool_use`, reboot 54 s plus tard — une session **coupée par
redémarrage** qu'aucune lecture naïve (« un marqueur a été vu ») n'aurait correctement classée.
Exigence ai-01 du 19/12 : une session dont le dernier enregistrement tombe dans le cas « sommet
jumeau » (#5266) sort **INDÉTERMINÉE**, comptée à part, jamais « coupée ».

## Les cinq causes (l'ordre d'évaluation fait foi)

| Cause | Règle | Raisons |
|---|---|---|
| `ouverte` | le registre vivant (`~/.claude/sessions/*.json`, même sonde de vie que `session-view.py` #4694) dit que le processus vit | — |
| `indeterminee/sommet-jumeau` | sommet stocké **jumeau** : ≥2 lignes du transcript partagent l'identité exacte (rôle, horodatage, contenu détecteur) au `last_msg_ts` du store | comptée à part, jamais « coupée » |
| `indeterminee/transcript-illisible` | aucun enregistrement horodaté, ou OSError à la lecture | |
| `indeterminee/fenetre-de-lecture-insuffisante` | aucun marqueur dans la fenêtre lue et fichier > `--max-bytes` | |
| `fermeture-propre` | marqueur de clôture **et** aucune invite après **et** aucun outil de travail après **et** dernier enregistrement d'assistant après le marqueur `end_turn` | marqueurs : append dashboard tag `DONE` (ou contenu `[DONE]`), append `[HANDOVER]`, écriture `memory/handover-<lane>.md` |
| `indeterminee/fin-figee-store` | fin figée dans le store, sommet jumeau **non écarté** (hors budget, introuvable, ou sans transcript local) | sauf si le transcript prouve à lui seul une fermeture propre |
| `redemarrage` | pas de fermeture propre et un boot Windows ≤ `--boot-window-seconds` (défaut 300) après le dernier enregistrement (event log System 6005, via `wevtutil`) | le gap s'imprime |
| `inconnue` | le reste | `sans-marqueur`, `invite-apres-marqueur`, `travail-apres-marqueur`, `arret-sans-end_turn` |

Un historique de boots **absent ou vide** est un état inconnu, jamais « aucun boot » : la cause
`redemarrage` n'est alors pas évaluée (`boot_verdict: historique-absent`, angle mort imprimé).

## Calibration (myia-po-2024, 2026-12-20, 616 transcripts)

- **Règle v1 falsifiée** (« marqueur + aucune invite après ») : 15 sessions à gap de boot ≤ 300 s
  mal classées (13 arrêtées sur `tool_use`) et 140 sessions qui continuaient à travailler après le
  marqueur — dont le cas fondateur.
- **Règle finale** : 90 fermetures propres ; 82 ont leur dernier enregistrement ≤ 300 s après le
  marqueur ; les 2 outliers mesurés (un `pr-link` isolé 80 min après une passation propre, une
  session réveillée par un message non-invite) **ne** rentrent **pas** dans la règle : aucune grâce
  de delta.
- **Fenêtre boot 300 s** : vallée mesurée — 28 sessions coupées rebootées 31–137 s après leur
  dernier enregistrement, gap suivant 419 s.
- Boots : 26 événements 6005 sur le siège (2026-10-23 → 2026-12-18), lus vivants par `wevtutil`
  ou depuis un fichier (`--boots-file`, une estampille ISO-8601 UTC par ligne).

## Sommet jumeau (#5266)

Le script d'écriture du store ancre un lot sur une identité de ligne exacte (rôle, horodatage,
contenu du détecteur — répliqué par `extract_content`, troncature 400 caractères comme
`claude-storage-detector.ts`). Deux lignes identiques au sommet → l'ancre est ambiguë, l'append
est suspendu : la fin stockée de la session **gèle**. L'organe relit le sommet depuis le JSON de
`scripts/pg/probe-frozen-session-ends.mjs` (`--store-frozen`, clé `frozen_all_1h`) :

- **mesuré** : les horodatages ne sont pas monotones dans les fichiers (sauts arrière 500–3 170 s
  mesurés) — une recherche binaire est impossible ; le scan part de la fin par morceaux de
  `--twin-chunk-bytes` (16 MiB) borné à `--twin-scan-max-bytes` (64 MiB). Les 4 sommets jumeaux du
  siège sont à 18–54 MiB de la fin : la fenêtre par défaut les atteint, une fenêtre de fin seule
  (16 MiB) en rattraperait **0** ;
- 57 fins figées locales évaluées : **jumelles 4**, non jumelles 28, introuvables 0, **hors
  budget 25** (distances 66–507 MiB, retards 10–40 j) ;
- **choix conservateur** : un sommet hors budget n'écarte pas le jumeau, donc pas de verdict
  `redemarrage` — la session sort `indeterminee/fin-figee-store` (3 sessions que le transcript
  seul aurait dites `redemarrage`, 13 `inconnue`), sauf si le transcript prouve à lui seul une
  fermeture propre. Le budget est un paramètre, pas une limite du mécanisme ;
- les fins figées **sans transcript local** (147 autres sièges + 9 locales disparues) sont listées
  `indeterminee/fin-figee-store`, sommet non vérifié là.

## Store plus court que la transcription (#5616) — `--transcripts`

La signature « fin figée » ne voit pas tout : une session peut avoir sa fin à jour et des `seq`
contigus tout en ayant perdu des blocs **au milieu** — le store porte moins de rangées que la
transcription. `--transcripts` ajoute à la sonde le compte de ces sessions, pour que l'écart soit
visible sans enquête :

```powershell
node scripts/pg/probe-frozen-session-ends.mjs --transcripts --json out.json
node scripts/pg/probe-frozen-session-ends.mjs --transcripts --task <task_id>   # une seule session
```

- **Ce qui est comparé** : pour chaque transcription Claude locale, le nombre de rangées stockées
  (`COUNT(*)` de `messages` pour la tâche) contre les rangées que la transcription rend par la
  paire du heal — `ClaudeStorageDetector.streamSessionChunks` + `mapConversationSliceToRows` du
  build RSM **servi** (même convention d'identifiant que `heal-frozen-claude-sessions.mjs`). Pas
  d'équivalent SQL exact : `conversations.msg_count` est `GREATEST(skeleton.metadata.messageCount,
  max(seq) + 1)` depuis rx#6061 (avant, le seul compte du squelette — 2 338 contre 32 705 rangées,
  mesuré 22/12 ; le stock est relevé par `heal-frozen-claude-sessions.mjs --apply`, qui liste les
  en-têtes sous-annoncés) ; un `max(seq) + 1` tient pour un compte tant que les `seq` sont contigus,
  `COUNT(*)` reste la mesure.
- **Siège local seulement** : les transcriptions vivent sur le siège. Un `--machine` d'un autre
  siège ou un `--harness` autre que `claude` → « non mesurées » avec la raison
  (`transcripts.measured = false` dans le JSON). La comparaison ne change jamais le code de sortie
  de la sonde : elle est un ajout, pas un second verdict.
- **Classes** : `equal` ; `empty` (0 = 0) ; `longer` (store plus long que la transcription :
  transcription caviardée, pas un manque) ; `shorter`, scindé par la date d'écriture de la
  transcription : `shorter_in_flight` (mtime < `--transcript-active-minutes`, défaut 15 — le
  dual-write est asynchrone, la queue peut encore arriver) et `shorter_stable` (le manque réel,
  avec `missing_rows_stable`). `unreadable` = flux incomplet, `stat` ou lecture en échec.
- **Coût et cache** : la première passe lit toutes les transcriptions du siège (mesuré 22/12 sur
  myia-po-2027 : 313 fichiers, 13,8 Go, ≈ 5 min). Les comptes sont mis en cache par
  état exact du fichier (taille + mtimeMs) dans `~/.roo-state-manager/probe-transcript-rows-cache.json`
  (identifiant, taille, mtime, rangées — jamais de contenu), écrit atomiquement ;
  `--no-transcript-cache` n'écrit ni ne lit rien, `--transcript-cache FILE` change le chemin. Un
  second passage ne relit que les transcriptions modifiées.

## Ce que l'organe ne fait jamais

- Ne **jamais** imprimer de contenu de message, d'entrée/sortie d'outil, de chemin complet ou de
  `firstUserMessage` — ids, horodatages, noms de workspace (basename), types structurels
  seulement. `--json -` exclut même la table.
- Les transcripts de sub-agents (`<project>/<uuid>/subagents/*.jsonl`) ne sont pas des sessions :
  exclus, et l'angle mort le dit.
- Ne lit aucun JSONL de session **dans ce contexte** : les comptages se font dans le script
  (lancer avec `python -I`), les tests ne voient que des fixtures synthétiques.
- Un registre de sessions lisible mais dont le pid vit dans un autre processus (pid réutilisé)
  n'est pas `ouverte` (même règle que `session-view.py`).

## Usage

```powershell
# défauts : transcripts locaux + registre vivant + event log System 6005
python -I scripts/diagnostic/session-ends.py

# fins figées du store (sonde #5266) + sessions des autres sièges + rapport JSON
python -I scripts/diagnostic/session-ends.py --store-frozen frozen.json --store-list list.json --json report.json

# historique de boots depuis un fichier (sonde reproductible, sans wevtutil)
python -I scripts/diagnostic/session-ends.py --boots-file boots.txt
```

| Option | Défaut | Rôle |
|---|---|---|
| `--boot-window-seconds` | 300 | gap max dernier enregistrement → boot pour un `redemarrage` |
| `--window-start-bytes` / `--max-bytes` | 256 KiB / 16 MiB | fenêtre de queue lue (croît ×4 jusqu'au marqueur ou au plafond) |
| `--twin-scan-max-bytes` / `--twin-chunk-bytes` | 64 MiB / 16 MiB | borne du scan arrière du sommet stocké |
| `--since-hours` | — | ne garde que les sessions actives dans les H dernières heures |
| `--top` | 25 | lignes de détail de la table (0 = tout) |

Sortie : `--json PATH|-` (rapport complet : comptages par cause et par raison, lanes,
angles morts, sessions) + table texte. Exit `0` mesuré · `2` rien mesuré (répertoire projets
illisible, `--store-frozen`/`--store-list`/`--boots-file` illisible ou malformé).

## Ce qui reste aux organes suivants (pause claudish#1668)

Le recensement ne **juge** pas : les organes 2+ (détecteurs d'obligations non tenues à une fin de
session, câblage `/reprise` = organe 5) s'appuient sur cette table de causes. Le classement
« relecture des obligations » n'est pas dans ce fichier.
