# Règles GitHub CLI - Claude Code

## Migration MCP github-projects → gh CLI

**IMPORTANT : Le MCP github-projects a été remplacé par le CLI `gh` natif.**

### Pourquoi ?

- Le MCP github-projects est déprécié (retiré depuis #368)
- Le CLI `gh` est plus léger, standard et maintenu
- Couverture équivalente : 12/15 fonctionnalités (80%)

### Prérequis : Scope `project`

**Le CLI `gh` doit avoir le scope `project` pour accéder aux GitHub Projects :**

```bash
# Vérifier les scopes actuels
gh auth status

# Ajouter le scope project si manquant
gh auth refresh --hostname github.com -s project
```

Sans ce scope, toutes les requêtes GraphQL sur `projectV2` échoueront avec une erreur 403.

### Prérequis : Scope `workflow`

**Le scope `workflow` est requis pour créer de nouvelles branches sur un dépôt contenant des workflows GitHub Actions** (ex: `jsboige/CoursIA` — ~110 workflows). Un token OAuth sans ce scope peut **mettre à jour** des branches existantes mais toute **création de ref** est refusée :

- `git push` (nouvelle branche) → « workflow scope may be required »
- REST `POST /git/refs` → 404
- GraphQL `createRef` → FORBIDDEN

```bash
# Vérifier les scopes actuels
gh auth status

# Ajouter le scope workflow si manquant
gh auth refresh --hostname github.com -s workflow
```

La commande ouvre un flux navigateur interactif : **à exécuter à l'onboarding de chaque machine** (action opérateur, pas scriptable). Référence : #3289 (po-2027 onboardée sans le scope — création de branches CoursIA bloquée, workaround coûteux via credentials d'une autre machine).

### Commandes gh CLI

```bash
# Issues
gh issue list --repo jsboige/roo-extensions --state open
gh issue view 123 --repo jsboige/roo-extensions
gh issue create --title "Titre" --body "Description"
gh issue close 123

# Projects (GraphQL) - ATTENTION au type union pour les champs
gh api graphql -f query='{ user(login: "jsboige") { projectV2(number: 67) { title items(first: 100) { totalCount } } } }'

# Pull Requests
gh pr list --repo jsboige/roo-extensions
gh pr view 123
gh pr create --title "Titre" --body "Description"
```

### GraphQL : Type Union pour les Champs (IMPORTANT)

Depuis une mise à jour de l'API GitHub, `ProjectV2ItemFieldSingleSelectValue.field` est un **type union**. Il faut utiliser un fragment inline :

```graphql
# CORRECT (avec fragment inline)
fieldValues(first: 10) {
  nodes {
    ... on ProjectV2ItemFieldSingleSelectValue {
      name
      field { ... on ProjectV2SingleSelectField { name } }
    }
  }
}

# INCORRECT (erreur "Selections can't be made directly on unions")
fieldValues(first: 10) {
  nodes {
    ... on ProjectV2ItemFieldSingleSelectValue {
      name
      field { name }  # CASSE - field est un union type
    }
  }
}
```

### IDs des Projects GitHub

| Projet | Numéro | ID Complet | Statut |
|--------|--------|------------|--------|
| RooSync Multi-Agent Tasks | #67 | `PVT_kwHOADA1Xc4BLw3w` | **ACTIF** |
| RooSync Multi-Agent Coordination | #70 | `PVT_kwHOADA1Xc4BL7qS` | **SUPPRIMÉ** |

**Seul le Project #67 existe.** Le Project #70 a été supprimé. Ne pas y faire référence.

### Field IDs (Project #67)

| Field | ID | Options |
|-------|----|---------|
| Status | `PVTSSF_lAHOADA1Xc4BLw3wzg7PYHY` | Todo=`f75ad846`, In Progress=`47fc9ee4`, Done=`98236657` |
| Machine | `PVTSSF_lAHOADA1Xc4BLw3wzg9nHu8` | ai01=`ae516a70`, po2023=`2b4454e0`, po2024=`91dd0acf`, po2025=`4f388455`, po2026=`bc8df25a`, web1=`e3cd0cd0`, All=`175c5fe1`, Any=`4c242ac6` |
| Agent | `PVTSSF_lAHOADA1Xc4BLw3wzg9icmA` | Roo=`102d5164`, Claude=`cf1eae0a`, Both=`33d72521` |
| Model | `PVTSSF_lAHOADA1Xc4BLw3wzg-jMsU` | haiku=`2574677f`, sonnet=`e4cc2b49`, opus=`9404892d` |
| Execution | `PVTSSF_lAHOADA1Xc4BLw3wzg-jMss` | interactive=`7655267d`, scheduled=`27c8f64e`, both=`98b54b15` |
| Deadline | `PVTF_lAHOADA1Xc4BLw3wzg-jMsw` | (Date type — use `date` value instead of `singleSelectOptionId`) |

### Pagination (>100 items)

L'API GitHub limite à 100 items par requête. Pour les projets avec plus de 100 items :

```graphql
# Première page
items(first: 100) { nodes { ... } pageInfo { hasNextPage endCursor } }
# Pages suivantes
items(first: 100, after: "CURSOR") { ... }
```

### ⚠️ RÈGLE : Pas de fichiers temporaires pour les requêtes GraphQL (Fix #706)

**Toujours utiliser les requêtes inline :**

```bash
# CORRECT
gh api graphql -f query='{ user(login: "jsboige") { projectV2(number: 67) { title } } }'

# INTERDIT - pollue le statut git
echo '...' > query.graphql && gh api graphql -f query=$(cat query.graphql)
```

### À NE PAS utiliser

Le MCP github-projects-mcp est déprécié. Utiliser exclusivement `gh` CLI.

## Quota GraphQL — discipline REST et lecture des en-têtes (#4150)

**Mesure po-2028 du 08/11 (issue #4150)** : le plafond atteint en flotte est la limite **primaire** 5 000 pts/h du compte partagé (user id 3159389) — pas une limite secondaire. L'état du plafond est **fragmenté en cellules de limiteur à fenêtres indépendantes** : deux sondes consécutives à la même seconde ont rendu deux états cohérents alternés (`4061/939/reset 00:54:45Z` puis `3962/1038/reset 00:37:04Z`, ancres ~17,7 min d'écart). Conséquence mesurée : `gh api rate_limit` et le nœud `rateLimit` d'une réponse rendent l'état d'**UNE** cellule (plus son cache ≤60 s) — ils ne peuvent **pas** prédire le verdict de la requête suivante. C'est ce qui résout les paradoxes « 4418/5000 affiché pendant l'échec » (ai-01, 08/11) et « remaining=4919 pendant que `{viewer{login}}` échoue » (po-2026, 09/10).

### RÈGLE 1 — REST d'abord pour les lectures en masse

`gh api repos/{owner}/{repo}/issues|pulls|comments` (REST) coûte **0 pt GraphQL** — le bucket `core` est indépendant et intact pendant les vagues. Chaque commande `gh` de haut niveau (`gh issue list`, `gh pr list|view --json`, `gh pr checks`) est convertie en **GraphQL** (~1-3 pts par requête) : à réserver aux usages ponctuels, jamais aux collectes répétées ni aux observateurs de fond. L'épuisement flotte vient du **volume** (mesuré 09/10 : ~4 500 pts en ~60 s, 7 machines tirant leurs collectes dans le même créneau), pas du coût unitaire.

```bash
# Lectures en masse : REST (0 pt GraphQL)
gh api "repos/jsboige/roo-extensions/issues?state=open&per_page=100" --jq 'length'
# Équivalent à ÉVITER en rafale (GraphQL, ~1-3 pts/requête)
gh issue list --state open --limit 100 --json number
```

### RÈGLE 2 — En cas d'échec, capturer les en-têtes du 403 AVANT de conclure

La seule mesure qui tranche est celle de la **réponse faillie elle-même** : relancer la commande réelle avec `--include` et lire `X-RateLimit-Remaining/Used/Reset` (plus `Retry-After` éventuel). Un snapshot séparé (`rate_limit`) montre une autre cellule — « reste des points affichés » n'est **pas** une preuve de santé.

- **Limite primaire** : wording « API rate limit already exceeded for user ID … », **aucun** `Retry-After`, en-têtes `X-RateLimit-*` autoritaires.
- **Limite secondaire** : wording « You have exceeded a secondary rate limit », `Retry-After` présent — respecter sa valeur.

#### Lire un message de quota — table de décision (#5337)

Le message brut nomme rarement le bucket ; le texte exact suffit pourtant à trancher (sans réseau) :

| Message | Bucket / type | Reset | Décision |
|---|---|---|---|
| `GraphQL: API rate limit already exceeded for user ID …` | **primaire**, bucket **GraphQL** (`gh issue list`, `gh pr list\|view --json`, `gh pr checks`) | aucun `Retry-After` ; `X-RateLimit-Reset` sur la réponse faillie (`--include`) | basculer les lectures en REST (`scripts/common/gh-issues.ps1`, `gh-pull-requests.ps1`, 0 pt GraphQL) ; re-sonder la commande réelle (RÈGLE 3) |
| `You have exceeded a secondary rate limit` | **secondaire** | `Retry-After` présent | respecter `Retry-After` |
| `API rate limit exceeded for …` (sans préfixe `GraphQL:`) | **primaire**, bucket **REST `core`** | `X-RateLimit-Reset` sur la réponse faillie | basculer les lectures en GraphQL (`gh issue list`, `gh pr list\|view --json` — usages ponctuels, RÈGLE 1 : autre bucket, autre plafond) ou attendre le reset ; re-sonder la commande réelle (RÈGLE 3) |

Un `gh api rate_limit` appelé dans la minute suivante rend une **autre cellule** (RÈGLE 2) : un
`remaining` élevé ne contredit pas l'échec et ne dit pas quand retenter.

### RÈGLE 3 — La guérison se constate par sonde, jamais par horloge

Le reset affiché est celui d'UNE cellule : le reset de l'autre peut être ~18 min plus loin. « Attendre le reset affiché » ne suffit pas — re-sonder la commande réelle (avec `--include`) jusqu'à ce qu'elle passe.

Coûts unitaires mesurés (appariement par même cellule) : sonde minimale `{rateLimit{remaining resetAt}}` = 1 pt ; `gh issue list --limit 100 --json` = 1 requête GraphQL ~1-3 pts ; `gh api` REST = 0 pt.

### RÈGLE 4 — un seau de quota par siège (décision user du 01/12/2026, #4150)

Le quota est **par compte, pas par jeton** : un jeton supplémentaire du même compte partage son seau. Le correctif retenu par le user (option b) — un compte GitHub par machine — a été complété le 22/12/2026 par la décision coordinateur (`#4150`, `7933396152`) : les Apps GitHub par lane `coursia-lane-<seat>` sont déjà installées sur les deux dépôts, et chaque siège exécuteur sort sous **son App** (`gh_seat_config.py run -- gh …`) pour lectures, commentaires, PR et pushes, avec le quota de l'installation (pas le seau du compte partagé). **C'est l'identité de livraison** (#5496, décision user du 23/12/2026) : les comptes GitHub de siège qui répondent 404 restent en l'état pour l'instant, sans ticket au support, et les lanes publient par leur App. `myia-ai-01` garde ses deux comptes, `jsboige` et `myia-ai-01`. Un jeton d'installation ne peut ni appeler `GET /user` ni lire le Project #67 : garder le compte courant pour ces deux usages. Recette (clé, commande, limites) : [`gh-seat-app-recipe.md`](gh-seat-app-recipe.md). L'état est **mesuré** par un organe : `python scripts/diagnostic/check-gh-seat-identity.py --fleet` (compte du siège, droits d'écriture sur les deux dépôts, installation de l'App du siège local, identité active du siège local ; 13 appels REST, 0 point GraphQL). Description et limites : [`scripts/diagnostic/README.md`](../../../scripts/diagnostic/README.md) § « Identité GitHub par siège ».

Le cache local des listes (option c) n'a **pas** été retenu : il réduit l'appel, pas le nombre de sièges sous le même compte.

Historique de la mesure : épuisements du 14/11, 19/11 et 26/11 sur le compte partagé ; bascule d'ai-01 sur son propre compte le 27/11 ; le seau REST `core` a lui aussi été vidé (19/11, 03/12) — changer de seau ne l'agrandit pas. Voir #4150 et le registre `RX181`.

## Labels GitHub Disponibles

**IMPORTANT :** Toujours vérifier qu'un label existe avant de l'utiliser. Les labels incorrects (`maintenance`, `scheduler`, `memory`) ne doivent PAS être utilisés.

### Labels Standard GitHub

| Label | Description | Couleur |
|-------|-------------|---------|
| `bug` | Something isn't working | #d73a4a |
| `documentation` | Improvements or additions to documentation | #0075ca |
| `duplicate` | This issue or pull request already exists | #cfd3d7 |
| `enhancement` | New feature or request | #a2eeef |
| `good first issue` | Good for newcomers | #7057ff |
| `help wanted` | Extra attention is needed | #008672 |
| `invalid` | This doesn't seem right | #e4e669 |
| `question` | Further information is requested | #d876e3 |
| `wontfix` | This will not be worked on | #ffffff |

### Labels Projet Roo (Custom)

| Label | Description | Couleur |
|-------|-------------|---------|
| `claude-only` | Tasks reserved for Claude Code agents (opus/sonnet) - NOT for Roo schedulers | #0366d6 |
| `critical` | Issues critiques bloquantes | #d73a4a |
| `friction` | Problème ou friction découverte | #d93f0b |
| `harness-change` | Modifies agent infrastructure (rules, workflows, modes) | #d93f0b |
| `harness-inconsistency` | Incohérence entre les harnais Roo et Claude | #fbca04 |
| `investigation` | Investigation and audit tasks | #0e8a16 |
| `needs-approval` | Requires user approval before execution | #fbca04 |
| `needs-deployment-checklist` | Requires deployment checklist validation before closing | #FBCA04 |
| `quality` | Code quality and reliability | #5319e7 |
| `regression` | Regression bugs | #d93f0b |
| `roo-schedulable` | Issue with Execution-Ready spec that Roo scheduler can pick up autonomously | #0E8A16 |
| `test` | Test coverage (alias de testing) | #0E8A16 |
| `testing` | Test coverage and infrastructure | #1d76db |

**⚠️ LABELS INEXISTANTS (NE JAMAIS UTILISER) :**
- `maintenance` → N'existe pas (utiliser `documentation` ou `quality`)
- `scheduler` → N'existe pas (utiliser `roo-schedulable` ou `harness-change`)
- `memory` → N'existe pas (utiliser `documentation` ou `harness-change`)

**Vérifier les labels disponibles :** `gh label list --repo jsboige/roo-extensions`

### ⚠️ Quota GraphQL : ne pas croire le REST `GET /rate_limit`

Le REST `GET /rate_limit` rend **un bucket frais pour l'ensemble des ressources** — `graphql` ET
`core` annoncent `5000/0` en toutes circonstances, y compris quand la session vient d'enchaîner
des appels dessus (le champ `reset` y est roulant, `now + 3600`, pas la fenêtre ancrée qui sert
les requêtes). Conséquence : `gh pr view`, `gh issue view` et les `search` (chemins GraphQL)
échouent d'un bloc sur « API rate limit already exceeded » **pendant que le REST annonce 5000/5000**.

- Ne jamais conclure « quota plein / réessayer » sur un échec GraphQL sans vérifier **le compte
  réellement utilisé** (l'erreur ne nomme que l'id numérique).
- Contournements : routes REST (`gh api repos/O/R/issues/N`, `.../pulls/N`) et `GH_TOKEN` explicite.
- Le repli REST **n'a pas d'indicateur de charge** : `/rate_limit` ne le mesure pas non plus
  (cf. §3 du commentaire ai-01 sur #3623). Le doser à l'aveugle, ou compter côté client.

Détail, mesures firsthand et mécanisme : [`github-rate-limit-instrument.md`](github-rate-limit-instrument.md) (#3623).

## Référence

- Issue #368 : Migration gh CLI
- Issue #706 : Fix fichiers temporaires workspace (2026-03-14)
- Issue #830 : Documentation labels GitHub (2026-03-24)
- Issue #3623 : Instrument de mesure trompeur `GET /rate_limit` vs quota GraphQL (2026-09-13)
- Documentation : https://cli.github.com/manual/
