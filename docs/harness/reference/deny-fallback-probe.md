# Détection deny-sans-repli — sonde handshake au démarrage

**Version :** 1.2.0 · **Issue :** #4340 (STOP&REPAIR, mandat user 2026-10-24) · #5365 (décision user consignée) · #6089 (`deniedMcpServers`, la coupe sur intention) · **MAJ :** 2027-01-01

---

## Incident fondateur (po-2027/CoursIA, 24/10)

User verbatim : « La complaisance vis à vis d'un environnement défectueux est mortelle et a déjà détruit de nombreux notebooks [...] Pas d'excuse, pas de workaround, et escalade globale d'un incident gravissime. Il faudra encore renforcer le harnais en ce sens. »

Le MCP `jupyter-papermill` n'a jamais été provisionné sur po-2027 (`~/.claude.json` sans entrée, `.mcp.json` local absent) alors que `NotebookEdit` est deny : **le repli canonique désigné par la règle n'existait pas, et rien ne l'a détecté pendant des semaines**. La lane a normalisé un fallback interdit (bytesplice JSON du `.ipynb` par script) au lieu d'escalader. Mesures et réparation : dashboard global 2026-10-24 13:11Z + REPLY 16:00Z (repair vérifié en session, 23 outils).

La règle (`.claude/configs/rules/harnais-tightening.md` §2, déployée dans `~/.claude/rules/`) était saine — son **prérequis de provisioning n'était pas vérifié**. Ce document outille cette vérification.

## Les quatre leçons câblées dans le harnais

1. **Détection deny-sans-repli au démarrage.** Outil deny + règle désignant un repli canonique unique → le démarrage vérifie par **handshake** que le repli répond. Échec = signal visible permanent, pas une découverte par incident des semaines plus tard.
2. **La sonde ne lit pas les drapeaux — seul le handshake décide.** Mesuré po-2025 (13:47Z) : `disabled: true` dans une entrée `.mcp.json` est **inert sur un siège Claude Code** (drapeau VS Code/Roo) — le serveur charge quand même. Seul l'emplacement 3 (`projects[<ws>].disabledMcpServers` de `~/.claude.json`) désactive effectivement un serveur sur le siège. Une sonde qui se fie au drapeau conclut l'inverse de la réalité.
3. **Câblage normalisé vers UNE forme** (voir recette ci-dessous) — cinq variantes recensées sur la flotte : pip-editable + module / module avec `disabled:true` / inline `-c` / conda-global / module-nu-inerte.
4. **Périmètre : chaque workspace décide** (arbitrage user 24/10) — CoursIA est centré Jupyter, pas de déploiement aveugle flotte-wide. Le deny actif sur le siège EST le signal d'opt-in de la vérification.

## La sonde : `scripts/diagnostic/check-deny-fallback.py`

```bash
python scripts/diagnostic/check-deny-fallback.py --workspace <chemin>   # sonde un siège
python scripts/diagnostic/check-deny-fallback.py --json                 # machine-readable
python scripts/diagnostic/check-deny-fallback.py --selftest             # fixtures + handshake réel
```

La carte des replis (`DENY_FALLBACK_MAP` dans le script) démarre à une entrée : `NotebookEdit` → `jupyter-papermill`. Une future règle désignant un autre repli canonique unique s'y ajoute par édition.

| Statut | Signification | Exit |
|---|---|---|
| `INERT` | outil non deny sur ce siège — le workspace décide | 0 |
| `OK` | deny + repli configuré + handshake (initialize → tools/list) + ≥1 outil | 0 |
| `DENY-WITHOUT-FALLBACK` | deny + aucune config du serveur (l'incident po-2027) | 2 |
| `FALLBACK-DISABLED-SEAT` | deny + config mais le siège **coupe** le serveur : `disabledMcpServers` (emplacement 3) **ou** `deniedMcpServers` d'un fichier settings (#6089) — ne se chargera pas en session ; le fichier qui le dit est nommé | 2 |
| `FALLBACK-DEAF` | deny + config mais handshake muet/erreur/0 outil | 2 |
| `UNMEASURED` | parcours du workspace en échec (chemin absent, accès refusé) — le besoin reste inconnu, jamais lu comme zéro notebook | 1 |
| `UNRESOLVED` | settings illisible (instrument) | 1 |

**`--workspace` attend un chemin** (#5920). Un nom de workspace y est résolu depuis le répertoire courant : le dossier désigné n'existe pas, la sonde rendait `UNMEASURED` (exit 1) **et sa synthèse affichait `[CLEAN]`** — un lecteur prenant la ligne de synthèse croyait le siège propre (mesuré par `myia-web1:roo-extensions`, 29/12/2026 00:10Z, depuis `C:\dev\roo-extensions` : `--workspace roo-extensions` → `FileNotFoundError` sur `C:\dev\roo-extensions\roo-extensions`). La sonde refuse désormais un nom sans séparateur, avant toute mesure, avec l'attendu nommé (« attendu : un chemin ») ; et la synthèse n'affiche plus `[CLEAN]` quand un besoin n'est pas mesuré : elle affiche `[INCOMPLETE]`, ni `[CLEAN]` ni `[FINDINGS]`.

**Résolution du serveur** (ordre canonique) : `.mcp.json` du workspace → `projects[<ws>].mcpServers` (local) → `mcpServers` top-level (user) de `~/.claude.json`.

**Quelle entrée `projects[<ws>]` compte (#4481, 05/11).** La clé se retrouve **normalisée** (séparateurs, casse, slash final) : Claude Code écrit `d:/roo-extensions` là où `os.getcwd()` rend `D:\roo-extensions`. Une recherche exacte ratait son entrée réelle, si bien qu'une vraie désactivation passait inaperçue. Une entrée ne compte que si **Claude Code l'a écrite**, c'est-à-dire si elle porte au moins un de ses champs (`allowedTools`, `hasTrustDialogAccepted`, `enabledMcpjsonServers`, `disabledMcpjsonServers` : 7 clés sur 7 sur ai-01). po-2028 portait une entrée réduite à `disabledMcpServers`, posée par un script de lane le 22/10. Le serveur se chargeait pourtant (trois mesures), et la sonde annonçait `FALLBACK-DISABLED-SEAT` à tort. Une telle entrée est désormais **signalée et ignorée**, et c'est le handshake qui décide. Pour que la config dise vrai, il faut la retirer côté siège.

**Deny lu** comme union des scopes settings (user `~/.claude/settings.json`, projet `.claude/settings.json`, `.claude/settings.local.json`) — deny dans n'importe quel scope = deny.

### La coupe sur intention : `deniedMcpServers` (#6089)

Un serveur MCP peut être coupé **sur intention** par une lane — pour libérer de la mémoire (≈ 1 Go de processus MCP par session ouverte, mesuré sur po-2025). La clé est une clé de **settings**, lue par le client dans les trois scopes ci-dessus ; l'entrée porte `serverName` (les formes `serverCommand` / `serverUrl` désignent un serveur par sa commande ou son URL : le lecteur ne sait pas les traduire en nom).

**Un serveur coupé n'est pas un serveur cassé.** La lecture est faite par un module partagé, [`scripts/diagnostic/denied_mcp_servers.py`](../../../scripts/diagnostic/denied_mcp_servers.py) — un seul lecteur pour les trois organes qui lisent l'état MCP :

| Organe | Ce qu'il dit d'un serveur coupé | Exit |
|---|---|---|
| `check-mcp-seats.py` | verdict `DENIED` (« coupe sur intention »), le fichier qui le dit est nommé ; **aucun handshake n'est tenté** — lancer le serveur serait exactement ce que la coupe évite | 0 (ce n'est pas une absence mesurée) |
| `check-deny-fallback.py` | `FALLBACK-DISABLED-SEAT`, le fichier nommé (le repli est coupé, pas muet) | 2 (la capacité reste bloquée) |
| `verify-fleet-manifest.py` | `REQUIRED_DENIED` — un serveur **requis** coupé est une erreur | 2 |

Une entrée d'une forme que le lecteur ne sait pas nommer (`serverCommand`, `serverUrl`) est **rapportée comme non lue**, jamais ignorée en silence ; un fichier settings illisible est une erreur d'instrument (l'état des coupes est inconnu).

**Qui écrit la clé :** la lane qui décide (`out of scope` de #6089 — l'écriture n'est pas câblée, seulement la lecture).

**Timeout par défaut 30 s, délibéré** sur le `CONNECT_TIMEOUT` de l'hôte Claude Code : un serveur plus lent que le cutoff de l'hôte est un repli **effectivement absent**, pas un repli lent (`--timeout` pour sonder plus long).

**Le handshake est réel** : spawn du process configuré, `initialize` → `notifications/initialized` → `tools/list`, stdin maintenu ouvert (un EOF déclenche le watchdog stdin de certains serveurs), stderr drainé vers fichier. Validé 24/10 contre le vrai serveur papermill du CoursIA po-2024 : 25 outils, exit 0 — et contre le siège roo-extensions po-204 (deny actif, MCP absent) : `DENY-WITHOUT-FALLBACK`, exit 2.

### Conduite sur finding

- La capacité touchée (édition notebook) est **BLOQUÉE** — jamais de workaround : pas de bytesplice JSON du `.ipynb`, pas de `NotebookEdit`, quelle que soit la pression. Vrai dans les deux cas ci-dessous.
- **Sans décision consignée pour le siège** : ouvrir/entretenir une **entrée registre** + relayer `[WARN]`/`[ASK]` sur le dashboard workspace (la sonde rend `[ACTION] … ouvrir une entree registre`).
- **Avec décision consignée** (section suivante) : relayer `[WARN]` seul — la question est répondue, une entrée `[ASK]` neuve contournerait la règle du registre (« reposée seulement sur changement »).
- Le provisioning du repli est une **décision par workspace** (point 4) — pas un geste flotte-wide automatique.

### Décision user consignée (#5365)

Une question répondue ne se repose pas. Quand le user a déjà tranché le provisioning pour un siège, la sonde **ne réclame plus d'entrée registre** : son rapport se termine par `[DECIDED] … aucune question ouverte, pas d'entree registre a ouvrir (#5365)` au lieu de `[ACTION] … ouvrir une entree registre`, et le WARN du pré-vol ne demande que le relais `[WARN]`.

| Ce qui change | Ce qui ne change pas |
|---|---|
| La dernière ligne du rapport (`[DECIDED]` au lieu de `[ACTION]`) et le texte du WARN du pré-vol | Le statut (`DENY-WITHOUT-FALLBACK` ou autre), l'exit **2**, la ligne `[FINDINGS]`, la capacité **BLOQUÉE** — la sonde ne passe jamais verte par cette voie |

Les décisions vivent dans un petit fichier versionné à côté de la sonde, [`scripts/diagnostic/deny-fallback-decisions.json`](../../../scripts/diagnostic/deny-fallback-decisions.json), lu à chaque pré-vol. Une entrée :

```json
{ "machine": "<siege>", "workspace": "<nom-du-dossier>", "tool": "NotebookEdit",
  "answer": "no", "decided_on": "<AAAA-MM-JJ>", "question": "<identifiant>",
  "source": "<d'ou vient la decision>", "scope": "<ce qu'elle couvre>" }
```

- **Clé** : `machine` (nom de l'hôte, casse indifférente) + `workspace` (nom du dossier) + `tool` (un outil de `DENY_FALLBACK_MAP`). Une décision ne vaut que pour ce triplet : elle couvre **tout finding de cet outil** sur ce siège (sans config, désactivé, muet), jamais un autre siège ni un autre workspace du même siège.
- **Contrat** : six champs obligatoires (`machine`, `workspace`, `tool`, `answer`, `decided_on`, `question`) ; `answer` vaut `no` uniquement — la seule réponse qui ferme la demande (« le repli n'est pas à provisionner ici »). `source` et `scope` disent d'où vient la décision et ce qu'elle couvre ; une décision rapportée par une tierce lane s'y qualifie comme telle.
- **Fermeture par défaut** : fichier absent = conduite d'origine (demande d'arbitrage), sans avertissement ; fichier illisible = **aucune** décision appliquée + `[WARN]` dans le rapport ; entrée de forme inattendue = entrée ignorée + `[WARN]`. L'exit ne bouge jamais — un avertissement ne remplace pas un finding.
- **Retirer ou retourner une décision** = éditer le fichier par PR ; à la fusion, le siège concerné redemande l'arbitrage au pré-vol suivant.
- **Résidu connu** : la règle globale `harnais-tightening.md` §2 (déployée dans `~/.claude/rules/`) dit encore « + entrée registre » sans exception. Couche globale, déploiement flotte : signalée au coordinateur, hors du périmètre de #5365.

## Intégration au démarrage

| Siège | Mécanisme | Posture |
|---|---|---|
| Lane executor (`/executor`) | `scripts/claude/executor-preflight.ps1` invoque la sonde chaque pré-vol | `[DENY-FALLBACK]` **WARN non bloquant** (posture #3169) : le cycle continue, le signal reste visible à chaque pré-vol ; relay dashboard + registre instruit par le skill/command executor ; **sans `[ASK]` ni entrée registre quand la sonde rend `[DECIDED]`** (décision consignée, #5365) |
| Session interactive | règle `harnais-tightening.md` §2 (déployée globale) : lancer la sonde en début de session sur siège deny | finding = capacité bloquée + registre |

Le WARN-never-block du pré-vol est un choix : la posture bloquante s'applique à la **capacité** (édition notebook), pas au cycle — un lane non-Jupyter (roo-extensions) ne doit pas mourir à chaque pré-vol pour un repli qu'elle n'utilise pas ; le standing WARN rend l'écart impossible à rater sans tuer la cadence.

## Câblage canonique `jupyter-papermill` (UNE forme)

`.mcp.json` **local au workspace** (gitignoré — racine `.gitignore` ligne `.mcp.json`) + install editable du serveur dans le venv du workspace + entrée stdio **sans drapeau** :

```json
{
  "mcpServers": {
    "jupyter-papermill": {
      "type": "stdio",
      "command": "<venv-du-workspace>\\Scripts\\python.exe",
      "args": ["-m", "papermill_mcp.main"]
    }
  }
}
```

Install editable : `python -m pip install -e <roo-extensions>/mcps/internal/servers/jupyter-papermill-mcp-server`.

Vérification (la seule qui compte) :

```bash
python <roo-extensions>/scripts/diagnostic/check-deny-fallback.py --workspace <chemin du dossier du workspace>
# attendu : [OK] NotebookEdit deny -> jupyter-papermill: handshake OK — N outil(s)
```

## Tests

| Suite | Ce qu'elle garde | Job CI |
|---|---|---|
| `--selftest` (dans le script) | 30 scénarios avec handshake réel contre un fake serveur MCP : ok / drapeau-ignoré / sans-config / deny-forme-spec / disabled-seat / disabled-seat-autre-graphie / entrée-étrangère-ignorée / scope-local-autre-graphie / **coupe sur intention (`deniedMcpServers`) / entrée de coupe non lue rapportée / fichier de coupes illisible** / inert / serveur-mort / autre-deny ; #5365 : sans-décision (conduite d'origine) / décision consignée / décision + finding muet / décision d'un autre siège ou workspace / fichier de décisions illisible / entrée invalide / fichier absent ; #5920 : un nom de workspace sans séparateur est refusé / un besoin non mesuré ne se résume jamais par `[CLEAN]` | via wrapper |
| `scripts/diagnostic/denied_mcp_servers.py --selftest` | le lecteur partagé : clé absente / `serverName` lu et sa source nommée / les deux scopes cumulent leurs sources / formes `serverCommand` et `serverUrl` rapportées / forme inconnue / conteneur non-liste / fichier illisible | statique (`unittest discover`) |
| `scripts/testing/python/test_denied_mcp_servers.py` | le test d'entrée de #6089 : sur home et projet temporaires, la clé **absente** donne la réponse d'aujourd'hui **octet pour octet** (golden) ; la clé présente donne `DENIED` / `FALLBACK-DISABLED-SEAT` / `REQUIRED_DENIED`, chacun avec le fichier nommé ; une entrée d'une autre forme est rapportée par les trois organes | statique (`unittest discover`) |
| `scripts/testing/python/test_check_deny_fallback.py` | selftest passe + surface CLI + le fichier de décisions livré se charge et ne ferme que des outils de la carte ; #5920 : le CLI refuse un nom de workspace (exit 1, « attendu : un chemin », ni `[CLEAN]` ni `[UNMEASURED]`) / un chemin est accepté / un besoin non mesuré affiche `[INCOMPLETE]` | statique (`unittest discover`) |
| `scripts/testing/unit/executor-preflight-deny-fallback.Tests.ps1` | câblage pré-vol : invocation `--workspace`, contrat exit 2, WARN jamais bloquant, relay skill+command ; #5365 : WARN sans `[ASK]` sur `[DECIDED]`, exception portée par le skill et la commande, fichier de décisions nommé par la sonde | unit-pester |

---

**Principe condensé** : *« Le repli désigné par une règle se vérifie par handshake au démarrage — un drapeau ne prouve rien, une réponse initialize oui. Deny sans repli = capacité bloquée, jamais de workaround. Une décision consignée retire la demande, jamais le finding. »*
