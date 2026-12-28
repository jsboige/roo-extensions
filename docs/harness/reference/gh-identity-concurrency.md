# `gh` et la concurrence multi-processus

**Créé le** 2026-08-05 — clôture de #3032, sur cadrage utilisateur.
**Amendé le** 2026-09-16 — sérialisation des actions publiques au sein d'une session.
**Amendé le** 2026-12-21 — identité épinglée par processus (#5533) : enveloppes `gh-as.sh` / `gh-as.ps1`, organe de mesure `count-gh-auth-switches.py` ; les règles et docs qui citent la bascule gardée documentent la forme épinglée.
**Amendé le** 2026-12-23 — garde des comptes masqués (#5494) : une écriture sous un compte que GitHub rend invisible est refusée (65).

---

## Le fait, tel que l'utilisateur l'a posé

> « Vous êtes + de 5 instances vscode+claude-code qui tournez de front sur cette machine + des
> schedulers windows + plein de container. Il n'y a pas de fantômes mais une activité
> multi-processus à prendre en compte. »

Ce n'est pas un incident. C'est le régime normal d'`myia-ai-01` : plusieurs sessions Claude Code
interactives, le worker planifié, le listener dashboard, les tâches Windows, les conteneurs — tous
susceptibles d'appeler `gh` au même instant.

## Pourquoi ça frotte

`gh` garde l'identité active dans **un seul fichier machine-globale** :
`%APPDATA%\GitHub CLI\hosts.yml`. `gh auth switch` le réécrit. Il n'y a **ni verrou, ni session par
processus, ni variable d'environnement** qui isolerait un appelant d'un autre : `gh` n'a pas de
modèle de concurrence.

Conséquence directe : entre deux commandes `gh` d'une même session, **un autre processus a pu changer
l'identité**. Ce n'est ni un bug de `gh` à signaler, ni une dérive à traquer — c'est une propriété du
système tel qu'il est utilisé ici.

Observé le 2026-08-04 : un worker local a changé l'identité entre deux de mes commandes. La garde
décrite ci-dessous a fait son travail ; rien n'a été mergé sous la mauvaise identité.

## L'adaptation retenue — garde inline + actions publiques séquentielles dans la session

Deux invariants complémentaires tiennent face à ça :

1. **Ne jamais séparer « choisir l'identité » de « agir ».** La vérification d'identité doit être
   dans la même commande shell que l'action.
2. **Une même session ne lance jamais deux actions GitHub publiques en parallèle si elles font
   chacune `gh auth switch`.** Les lectures peuvent rester parallèles ; reviews, commentaires,
   merges, fermetures et créations sont sérialisés par la session qui les orchestre.

```bash
# ✅ un seul bloc public à la fois dans cette session
gh auth switch --user myia-ai-01 \
  && [ "$(gh api user --jq .login)" = "myia-ai-01" ] \
  && gh pr review N --approve --body-file review.md
```

```bash
# ❌ deux commandes : un autre processus peut passer entre les deux
gh auth switch --user myia-ai-01
gh pr merge N --squash          # sous quelle identité, réellement ?
```

Corollaire : `gh auth status` lu au début d'une session ne dit **rien** de l'identité qu'aura la
commande suivante. Une identité n'est vraie qu'au moment où elle est asserted, dans la commande qui
agit.

### Pourquoi deux blocs gardés en parallèle restent dangereux

La garde inline ne constitue pas une transaction sur `hosts.yml`. Deux blocs parallèles d'une même
session peuvent s'entrelacer ainsi : A bascule et vérifie A ; B bascule vers B ; A exécute ensuite
son action sous B. C'est arrivé le 2026-09-16 avec deux commentaires Evidence lancés ensemble : l'un
a été publié sous l'identité humaine `jsboige` malgré son assertion préalable de `myia-ai-01`. Une
clarification publique a immédiatement établi que ce commentaire ne valait ni approbation ni consentement
humain.

Le correctif est local à l'orchestrateur : il groupe toujours les **lectures** indépendantes, mais
émet les **actions publiques** une par une. Ce n'est ni un verrou de la machine ni une tentative de
contrôler les autres sessions ; un autre processus peut toujours basculer l'identité : chaque action
publique porte donc la garde — inline (`gh auth switch --user X && [ … ] && <action>`) ou déléguée à
l'enveloppe `gh-as` ci-dessous, **à préférer** : elle asserte l'identité sous `GH_TOKEN` du seul
processus `gh` qu'elle lance, sans réécrire `hosts.yml` pour les autres lanes. La bascule gardée
reste valable.

## Identité épinglée par processus (#5533) — `gh-as.sh` / `gh-as.ps1`

La garde inline laisse le problème entier : chaque `gh auth switch` réécrit `hosts.yml` pour tous les
processus de la machine, et deux sessions qui basculent se marchent dessus (19/12, ai-01 : dépôts
privés en 404 pendant sept minutes après la bascule d'une session voisine). `gh` (≥ 2.40) sait faire
mieux : `gh auth token --user X` lit le jeton **stocké** du compte sans changer le compte actif, et
`GH_TOKEN` ne s'applique qu'au **processus** qui le porte.

### La forme brute

```bash
token="$(env -u GH_TOKEN -u GITHUB_TOKEN gh auth token --user <compte>)" \
  && [ "$(GH_TOKEN="$token" gh api user --jq .login)" = "<compte>" ] \
  && GH_TOKEN="$token" gh pr review N --approve --body-file review.md
```

Le compte doit être **stocké** sur le siège (`gh auth status` le liste). Jamais de jeton dans un
`echo`, un log ou une ligne de commande ; `bash -x` est à couper — les enveloppes font `set +x`.

### Les enveloppes — `scripts/github/gh-as.sh` et `scripts/github/gh-as.ps1`

```bash
bash scripts/github/gh-as.sh <compte> <gh args...>
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/github/gh-as.ps1 `
    -Account <compte> pr review 5606 --repo jsboige/roo-extensions --approve --body-file "$TEMP/review.md"
```

Contrat, identique aux deux (59 cas Pester, `scripts/testing/unit/gh-as.Tests.ps1`, verts sous
pwsh 7.6.11 / Pester 6.1.0 et sous powershell.exe 5.1 / Pester 6.2.0) :

- le compte doit être un login GitHub plausible (`[A-Za-z0-9][A-Za-z0-9-]*`, suffixe `[bot]` admis) :
  tout autre nom est refusé **64** avant tout appel, et n'atteint jamais un message ;
- la lecture du jeton stocké (`gh auth token --user`) se fait avec `GH_TOKEN` / `GITHUB_TOKEN`
  **retirés** de l'environnement — un `GH_TOKEN` d'appelant ne fausse pas le compte lu ;
- l'identité est **assertée** (`GET /user` sous ce jeton) avant toute action : le jeton doit résoudre
  vers le compte demandé (comparaison insensible à la casse) ;
- la commande tourne avec `GH_TOKEN` dans l'environnement de **ce seul** processus `gh`
  (`GITHUB_TOKEN` retiré) ; le compte actif du siège et l'environnement de l'appelant ne bougent pas
  (restaurés à chaque sortie) ;
- le jeton ne sort jamais : ni stdout, ni stderr, ni journal. stdout = celui de `gh`, et une seule
  ligne de trace sur stderr ;
- refus : `gh auth ...` → **64** avant tout appel, **même précédé d'une option globale** (`--hostname
  x`, `--hostname=x`, `-R x`, `--repo x`, `--` : les options globales sont sautées avant de lire le
  verbe ; l'enveloppe remplace la bascule, elle ne sert jamais de jeton) ; aucun credential stocké →
  **2** ; identité non assertable ou différente → **3** ; usage → **64** ; `gh` absent → **127**.
  Dans tous ces cas rien n'est exécuté. Sinon, code de sortie de `gh`, arguments intacts (espaces
  compris).

**Coût API** : chaque appel ajoute une requête authentifiée `GET /user` (l'assertion d'identité) sur
le quota du compte épinglé — jusqu'à deux requêtes pour une commande qui n'en ferait qu'une ; c'est
aussi le prix de la garde inline. La forme épinglée sert les **actions publiques** (revue, merge,
commentaire, push) ; pour une **boucle de lectures**, elle est superflue : lire le jeton une fois
(`gh auth token --user X`, jamais affiché) ou rester sous le compte actif quand c'est le bon et que
personne ne bascule.

**Limites (mesurées)** : l'assertion d'identité vise `github.com` et `GH_HOST` n'est pas neutralisé
(la commande finale hérite de `GH_HOST`) ; `gh auth token --user` est sensible à la casse — la
graphie exacte du compte stocké est exigée (`ALICE` ne trouve pas `alice`), même si la comparaison
d'identité est, elle, insensible à la casse.

Prérequis : `gh >= 2.40` (multi-comptes, `gh auth token --user`).

### Garde des comptes masqués (#5494)

Un compte de lane peut être **invisible sur GitHub** : `GET /users/<login>` **sans jeton** répond
404 (mesuré le 23/12, `myia-po-2024` → `myia-po-2028`, `myia-web2`) alors que `jsboige`,
`myia-ai-01`, `myia-po-2023`, `MyIA-Web1` répondent 200. Un tel compte **publie sans erreur** —
`gh-as.sh myia-po-2026 …` sort 0 — mais son commentaire, sa revue ou son claim ne sont visibles
**que de lui** : trois récidives sur po-2026 avant cette garde. La garde ne tient **aucune liste**
(de la décision ai-01 du 23/12, commentaire `8003220179`) : elle demande à GitHub, qui sait.

Après l'assertion d'identité, **avant** la commande, **si elle écrit** (`issue|pr` +
`create|comment|close|reopen|edit|review|merge`, ou `api` avec `-X`/`--method` ≠ GET, ou un payload
`-f` / `-F` / `--field` / `--raw-field` / `--input`) :

- une requête **sans jeton** `GET https://api.github.com/users/<compte>` (`curl -q` en premier
  argument : aucun `.curlrc`, donc aucun jeton de configuration ; `[`/`]` percent-encodés) ;
- **404** → refus **65**, rien n'est exécuté ; le message nomme un compte affiché, mesuré à
  l'instant par une seconde requête sur `GH_AS_SHOWN_ACCOUNT` (`jsboige` par défaut). Un login
  `[bot]` n'a **aucun** repli nommé ni seconde requête ;
- **200** → la commande passe, sans avertissement ;
- **toute autre réponse, absence de réseau ou de curl comprises** → la commande passe, avec **une**
  ligne `[gh-as] WARNING` sur stderr. Le garde ne refuse jamais sur un doute : un 403 de quota ne
  bloque pas une lane ;
- `GH_AS_ALLOW_HIDDEN=1` (exactement `1`) force, sans aucune requête ;
- **une lecture n'est jamais refusée ni sondée** : un compte masqué lit encore. Un `-X GET`
  explicite reste une lecture même avec `-f` (`gh api -X GET search/issues -f q=…`) ;
  `gh api graphql -f query=…` est une écriture (POST) ;
- **`--help` / `-h` n'est jamais refusé ni sondé**, sur aucune commande : mesuré sur `gh` 2.90,
  il imprime l'usage local sans requête, même après `-X POST`.

**Formes d'arguments, mesurées contre le vrai `gh` 2.90** (`gh api --verbose`, sans jeton, méthode
lue sur la ligne `> METHOD /path`) — c'est ce qui fait la couverture du détecteur, pas l'intuition :

| Forme | Méthode envoyée par `gh` | La garde |
|---|---|---|
| `-X POST user` / `-XPOST` / `-X=POST` | `POST` | refus |
| `-Xget` / `-X=get` | `GET` | passe |
| `-f body=x` / `-fbody=x` / `-f=body=x` | `POST` | refus |
| `-F body=x` / `-Fbody=x` / `-F=body=x` | `POST` | refus |
| `--raw-field body=x`, `--field body=x`, `--raw-field=body=x`, `--field=body=x` | `POST` | refus |
| `--raw-field GET` | `invalid key: "GET"` (gh refuse avant le réseau) | refus — c'est un **payload**, pas une méthode |
| `--input=f.json` | ouvre le fichier | refus |
| `--inputf.json` | `unknown flag: --inputf.json` (gh refuse) | non sondé : aucune écriture possible |
| `-f` seul | `invalid key: "<mot suivant>"` | refus |

Deux pièges mesurés en corrigeant la revue : un pattern shell `-[fF]?*` exige **trois caractères**
— il couvre `-fbody=x` mais **plus `-f` seul** (d'où les deux branches `-[fF]` et `-[fF]?*`) ; et
la forme longue n'accepte **pas** de valeur attachée sans `=`. `bash >= 4` est requis par les
conversions `${var,,}` / `${var^^}` (macOS livre 3.2).

La garde **guérit seule** : le jour où GitHub affiche à nouveau le compte, la requête répond 200 et
l'écriture passe — rien à retirer.

**Coût** : une requête **non authentifiée** par écriture, et une seconde sur le refus d'un compte
non-bot. Plafond GitHub : **60 requêtes/heure par IP**, partagé entre les sièges du réseau ; au-delà
la réponse 403 produit l'avertissement, pas un blocage. Pas de cache.

**Hors couverture** (non implémenté, la spécification du 23/12 les laissait de côté) : `pr ready`,
`pr lock`, `issue lock/unlock`, `label`, `release`, `gist`, `repo edit`, `workflow run`, `project`.

`scripts/github/check_issue_claim.py --claim` et `--release` appliquent la même garde sur le compte
**actif** de `gh` (`gh api user --jq .login`), **avant** de poster, après le verdict de blocage du
claim : 404 → **65**, rien n'est posté. Compte illisible ou réponse inattendue → avertissement, le
post part. `GH_AS_ALLOW_HIDDEN=1` et `GH_AS_SHOWN_ACCOUNT` ont le même sens. Tests :
`scripts/github/tests/test_check_issue_claim.py` (`TestHiddenAccountGuard`, 14 cas, réponse HTTP
simulée), 12 cas par enveloppe dans la suite Pester.

### Ce que le point « git » a mesuré (2026-12-21, po-2024)

`git` suit le même `GH_TOKEN` (helper `gh auth git-credential`). Mesuré sur po-2024 depuis un
répertoire neutre (le `.git/config` du checkout principal porte un `insteadOf` local qui réécrit
`https://github.com/jsboige/`), matrice à deux identités vivantes : le credential actif `jsboige` et
le jeton d'installation de l'App de la lane (`coursia-lane-po-2024[bot]`).

| Cas | `GH_TOKEN` | Dépôt | `git ls-remote` |
|---|---|---|---|
| A | absent | `jsboige/Maintenance` (privé, hors installation) | **0** (88 têtes) — credential actif |
| B | jeton App | `jsboige/Maintenance` | **128** `remote: Repository not found.` |
| C | jeton App | `jsboige/roo-extensions` (dans l'installation) | **0** (29 têtes) |
| D | jeton `jsboige` | `jsboige/roo-extensions` | 0 |
| E | jeton `jsboigeEpita` (stocké, mort) | idem | **128** `remote: Invalid username or token` |

Le point git **discrimine** : le même dépôt privé répond 0 sous `jsboige` et 128 sous le jeton de
l'App. Aucun secret n'a été lu dans la sortie.

Observation (à ne pas « réparer » à l'aveugle) : le compte `jsboigeEpita` a une entrée keyring
morte (`gh auth status` : « Failed to log in » ; son jeton rend 401 sur `/user`). L'enveloppe le
refuse en 3 (fail-closed) — comportement attendu. Pas de `gh auth logout` : une entrée stockée ne
se supprime pas sans preuve.

### L'organe de mesure — `scripts/diagnostic/count-gh-auth-switches.py`

Compte, dans les transcripts Claude Code (`~/.claude/projects/**/*.jsonl`), les occurrences de
`gh auth <switch|login|logout|token>` et de `gh-as.sh` / `gh-as.ps1` dans les commandes shell
(`Bash`, `PowerShell`) ; il **distingue l'invocation de la mention** (commentaire, heredoc littéral,
chaîne citée, motif de recherche) et classe l'exposition d'une lecture de jeton : `pinned`, `piped`, `argv`, `echo`,
`heredoc`, `bare`. Un *finding* = une invocation `switch`/`login`/`logout`, ou une lecture de jeton
en `echo`/`heredoc`/`bare` — `echo` couvre `| tee fichier` (et `Tee-Object` / `Out-File`), pas
seulement `>` et `echo` ; un pipe vers `/dev/null` ou `$null` reste `piped`. L'organe n'imprime
**jamais** le texte d'une commande ni un nom de compte : horodatage, type, classe d'exposition,
projet, session tronquée, ligne du transcript.

Enveloppes reconnues (une invocation en position de commande après `sudo`, `env`, `nohup`, `time`,
`timeout`, `sh -c`, `pwsh -Command`, `eval`, `ssh hôte …`, `docker exec …`, `cmd /c`, `iex`, `xargs`,
`&`, `!`, un `if`/`then` de tête). Un séparateur **dans une chaîne** ne commence rien (#5837) :
`grep -E "(gh auth switch|gh auth login)"` est une mention ; `$(` et backtick restent actifs dans
`"…"` (`"a $(gh auth token) b"`), et une chaîne-opérande d'enveloppe (`bash -c 'a && gh auth switch'`)
est relue comme une liste de commandes. **Limites** : une indirection par fichier (`bash x.sh` qui contient la
bascule), un one-liner d'interpréteur (`python -c "subprocess.run([...])"`) et une variable qui
porte `gh auth` échappent au classifieur statique ; l'organe ne mesure que `gh auth …` — une
exposition par `echo "$GH_TOKEN"`, `printenv` ou `env` est une autre classe, non comptée. La
fréquence réelle de ces formes est inconnue : l'organe ne mesure pas son propre angle mort.
Un fichier illisible ou une ligne contenant `tool_use` non parsable donne un verdict distinct :
`RESULT: incomplete` (**exit 3**) — le compte est alors une borne inférieure, jamais `clean`.
Sorties : `0` propre, `2` finding(s), `3` incomplet, `1` erreur.

```bash
python scripts/diagnostic/count-gh-auth-switches.py --since-hours 24        # exit 0 propre, 2 finding(s)
python scripts/diagnostic/count-gh-auth-switches.py --since-hours 24 --json # rapport complet
python scripts/diagnostic/count-gh-auth-switches.py --since-hours 0         # tout l'historique
python scripts/diagnostic/count-gh-auth-switches.py --selftest              # classifieur + transcript factice
```

Mesures sur po-2024 (2026-12-21 ; test unitaire : `scripts/testing/python/test_count_gh_auth_switches.py`) :

- **24 h** (depuis 2026-12-20T21:04:31Z) : 1 786 fichiers, 7 096 commandes shell, **0 `gh auth
  switch` invoqué** (0 login, 0 logout ; 20 mentions), 30 lectures de jeton (`pinned` 29, `piped` 1,
  aucune exposition dangereuse), 5 appels `gh-as` — **RESULT: clean** (199 s).
- **7 jours** : 0 invocation de `switch` (1 mention), 43 lectures de jeton (`pinned` 41, `piped` 1,
  `echo` 1), 5 appels `gh-as` ; **1 finding** : lecture de jeton en `echo` par une autre lane
  (`d--dev-coursia`, 2026-12-14T21:52:31Z, session=645ad256, ligne 40517).
- **Tout l'historique** : 1 786 fichiers, 514 285 commandes ; 1 255 invocations de `switch` dans
  1 250 commandes — 83 jours en portent, le dernier le **2026-12-13** (17) ; `d--dev-roo-extensions`
  en concentre 1 246 (3 lectures de jeton, 5 `gh-as`), `d--dev-coursia` 5. Lectures de jeton :
  `pinned` 2 855, `argv` 365, `bare` 63, `piped` 20, `echo` 6, `heredoc` 1 ; 1 325 findings.

Re-mesure **2026-12-22** (même organe, classifieur étendu de cette revue ; fenêtres décalées) :

- **24 h** (depuis 2026-12-21T01:48:10Z, 174 s) : 1 787 fichiers, 6 950 commandes shell, **0 `gh
  auth switch` invoqué** (7 mentions), 31 lectures (`pinned` 29, `piped` 1, `bare` 1), 11 appels
  `gh-as` — **1 finding** : la sonde `gh auth token --user alice` de ma propre session
  (2026-12-21T21:20:56Z, `d--dev-roo-extensions`, session=69a55c10, ligne 4903), lancée sous un
  faux `gh` shim (aucun jeton réel lu) ; classée `bare` à raison — sa sortie n'est pas redirigée ;
- **7 jours** (depuis 2026-12-15T01:54:30Z) : 0 invocation de `switch`, 43 lectures (`pinned` 41,
  `piped` 1, `bare` 1), 11 appels `gh-as` ; **1 finding** = la même sonde `bare` — le finding
  `echo` du 14/12 (`d--dev-coursia`) est sorti de la fenêtre ;
- **Tout l'historique** (133 s) : 1 787 fichiers, 515 705 commandes ; 1 255 invocations de `switch`
  dans 1 250 commandes ; lectures `pinned` 2 855, `argv` 365, `bare` 64, `piped` 20, `echo` 6,
  `heredoc` 1 ; 1 326 findings (+1 : la sonde `bare`). Aucune reclassification `piped` → `echo` en
  historique : le classifieur étendu ne change pas les chiffres du 21/12.

Le `switch` n'est donc plus invoqué sur po-2024 depuis le 13/12. Côté ai-01, le critère « zéro
`gh auth switch` depuis les lanes migrées sur 24 h » (volet 3 de #5533) se relève avec cet organe,
par la méthode de Maintenance.

### État de la migration des règles

Depuis le 2026-12-21 (#5533), chaque règle, commande ou doc qui cite la bascule gardée documente
aussi la forme épinglée comme équivalente :

- `.claude/rules/pr-mandatory.md` (puce « Identité `gh` ») et `.claude/commands/coordinate.md`
  (workflow review/merge) — les deux règles, migrées ensemble ;
- `docs/harness/reference/pr-workflow-guards.md`, `pr-trivial-merge-policy.md`,
  `docs/harness/coordinator-specific/scheduled-coordinator.md`, `docs/harness/HARNESS-OVERVIEW.md`,
  `docs/scheduler/connector-v3-spec.md`.

Ce qui **reste** : la préférence va à la forme épinglée ; les gabarits gardent la bascule gardée pour
exemple — elle reste valable — et les passages archivés mot pour mot de `pr-workflow-guards.md`
gardent le texte de l'époque. Chaque lane passe à `gh-as` quand elle l'applique ; l'organe dit où il
reste des bascules (volet 3 de l'issue).

- mentions descriptives (aucun geste) : `docs/harness/reference/github-rate-limit-instrument.md:130,141`,
  `scripts/scheduling/start-claude-worker.ps1:1111` (« jamais de gh auth switch » — déjà conforme) ;
- hors de ce dépôt : sous-module `mcps/internal` (`nb_coder_driver.py:317`).

`docs/harness/reference/issue-state-block.md:73` utilise déjà la forme brute épinglée. Aucune règle
globale (`~/.claude/CLAUDE.md`, `~/.claude/rules/`, sources `.claude/configs/`) ne cite la bascule
au 2026-12-21 (0 occurrence mesurée ; l'issue #5533 l'y voyait — rien à migrer côté global).

## Ce qu'on ne fait **pas** — et pourquoi

Le cadrage utilisateur est explicite : *« Ne cherche pas à contrôler trop de choses dans ce
capharnaüm nécessaire […] ne prends pas de risques d'étouffement. »* Sont donc écartés :

| Piste écartée | Raison |
|---|---|
| Verrou global sur `hosts.yml` | sérialiserait tous les `gh` de la machine — un worker bloqué gèle le reste |
| Sérialiser les appels `gh` via une file | même effet, plus de pièces mobiles à casser |
| Tuer / suspendre les processus concurrents | l'activité multi-processus est **voulue** ; l'automatisation de kill exige preuve + GO utilisateur |
| Copies par-processus de `hosts.yml` | non supporté par `gh` ; contiendrait des tokens dupliqués sur disque |
| Détecter et alerter à chaque changement d'identité | du bruit permanent sur un comportement normal |

La garde in-command coûte un `&&` et couvre le cas réel. C'est suffisant, et c'est le point d'arrêt.

## Rappels de sécurité qui restent en vigueur

- **Ne jamais afficher le contenu de `hosts.yml`** — il contient des tokens. Utiliser
  `gh auth status`, qui les rédige.
- Ne jamais approuver du travail écrit par un agent sous l'identité personnelle **`jsboige`** :
  choisir une identité bot éligible, et **dire dans le corps de la revue que ce n'est pas un second
  avis**.
- La garde est aussi **relationnelle** : l'identité active ≠ une identité éligible. Vérifier que le
  compte qui approuve n'est pas l'auteur de la PR.

---

**Voir aussi :** `.claude/rules/pr-mandatory.md` (workflow PR), `.claude/rules/security.md` (secrets).
