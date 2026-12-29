# Recette de l'App GitHub de siège (CoursIA) — `coursia-lane-<seat>`

**Créé le** 2026-12-22 — #4150, décision coordinateur du 22/12 01:43Z (`7933396152`).
**Portée :** comment un siège sort sous l'App GitHub de sa lane (`coursia-lane-po-2024[bot]` sur
`myia-po-2024`), où vit la clé, et ce que le jeton d'installation ne sait pas faire.
**Vérifié par** `myia-po-2024:roo-extensions` : lecture du code CoursIA (`gh_identity.py`,
`gh_seat_config.py`) + sonde `installation/repositories` du 22/12 01:55Z (exit 0, 3 dépôts listés).

---

## Pourquoi

Le quota REST de GitHub est par identité utilisée : le compte partagé `jsboige` sert encore la
plupart des lanes et son seau de 5 000/h s'épuise pour toute la flotte (14/11, 19/11, 26/11). L'App
GitHub d'un siège agit sous sa **propre installation** (`coursia-lane-<seat>[bot]`) : un jeton
d'installation distinct du compte partagé. La recette ci-dessous est celle que `myia-po-2024`
utilise déjà pour commenter, ouvrir des PR et pousser.

## Où vivent la clé et l'identité (côté CoursIA)

- **Dépôt helper :** `<CoursIA>/scripts/ci/gh_identity.py` et `gh_seat_config.py` (dépôt
  `jsboige/CoursIA`, propriété de la lane ai-01:CoursIA — lecture seule depuis les autres lanes).
- **Slug de l'App :** `gh_identity.app_slug()` = `coursia-lane-<nom d'hôte sans le préfixe
  myia->`. Sur `myia-po-2024` : `coursia-lane-po-2024` → bot `coursia-lane-po-2024[bot]`.
- **Clé privée :** `<CoursIA>/.secrets/github-apps/<slug>.pem`, accompagnée de la fiche
  `<slug>.json` qui porte l'identifiant de l'App (`{"id": <app-id>}`). Dossier hors git.
- **Repli :** entrée de coffre partagé `github-app <slug>` via `agent_keyring` (timeout 10 s)
  quand la PEM n'est pas déposée localement.
- **Mint :** `gh_identity.lecture_token(slug=None, repo=...)` appelle
  `scripts/secrets/github_app_token.py --app-id … --key … --repo … --quiet`. Le jeton n'est
  **jamais affiché, jamais écrit sur disque, jamais passé en argv** : il ne vit que dans
  l'environnement du processus enfant.

## Commandes

```bash
# Prouver l'App du siège, lecture seule (étape 1 du mandat ai-01 du 22/12) :
# attendu sur myia-po-2024 : jsboige/CoursIA, jsboige/jsboige-mcp-servers, jsboige/roo-extensions
python <CoursIA>/scripts/ci/gh_seat_config.py run -- \
    gh api installation/repositories --jq '.repositories[].full_name'

# N'importe quel appel gh sous l'App du siège (lectures, commentaires, PR, labels…) :
python <CoursIA>/scripts/ci/gh_seat_config.py run -- gh --repo jsboige/roo-extensions <args…>

# Un push git sous l'App du siège :
python <CoursIA>/scripts/ci/gh_seat_config.py run -- git push <remote> <branche>
```

- `run` copie l'environnement, retire `GITHUB_TOKEN`, forge le jeton de l'App du siège local et
  pose `GH_TOKEN` dans l'enfant seul, puis rend le code de sortie de l'enfant. **Code 2** = REFUS
  du helper : aucun jeton pour l'App du siège (PEM et coffre absents).
- `--as-account <compte>` ouvre un chemin **nommé** vers le jeton d'un compte de la machine
  (trousseau) — jamais pris par défaut.
- Pour les outils qui appellent `gh` eux-mêmes, passer par le même `run` : il échoue (code 2) sans
  jeton, au lieu de laisser `gh` retomber sur le compte ambiant.
  `python <CoursIA>/scripts/ci/gh_seat_config.py run -- python scripts/github/check_issue_claim.py <N>`
  Ne pas poser `GH_TOKEN` à la main avec `… or ""` : un `GH_TOKEN` **vide** vaut « absent » pour
  `gh`, qui repart sous le compte ambiant sans message (mesuré sur ai-01 le 22/12 : `GH_TOKEN="" gh api
  user --jq .login` imprime `jsboige`).
- `gh api` n'accepte pas `--repo` ; les autres commandes `gh` le prennent (toujours l'expliciter).

### Sonde de l'organe `check-gh-seat-identity.py`

Depuis le 22/12 la colonne **APP** ne pose plus `GET /apps/{slug}` (voir Limites) : au siège
**local** elle lance exactement la sonde ci-dessus sous le jeton de l'App du siège
(`gh api installation/repositories?per_page=100 --jq .repositories[].full_name` via le wrapper) et
compte les dépôts exigés présents (`installe:2/2`). Pour les **autres sièges** l'installation n'est
pas lisible — il faudrait le jeton de leur App — : la colonne y rend l'**activité** du robot dans la
fenêtre (`actif:2/2` : les PR qu'il a ouvertes sur les dépôts exigés), `sans-app` quand le siège
n'a pas d'App déclarée (table `SEAT_APP_SLUGS` de l'organe), ou `illisible` quand la liste des PR
n'a pas pu être lue.
Le helper est cherché dans cet ordre : `--seat-config <chemin>`, env `GH_SEAT_CONFIG`, puis le
voisin `<parent du dépôt>/CoursIA/scripts/ci/gh_seat_config.py`. **Depuis un worktree**
(`<dépôt>/.claude/worktrees/<nom>`), ce voisin n'existe pas : la colonne APP rend `non-mesure` et
une note sur stderr le dit ; pour la mesurer, donner `--seat-config` ou `GH_SEAT_CONFIG`. Helper
ou jeton absent → `non-mesure` (un trou, pas un état) ; helper présent mais sonde en échec, ou
sans réponse sous 60 s → `illisible` (le siège n'est alors pas `pret`). `--no-app` saute la sonde
(`ignore`).

### Le verdict suit l'App, pas le compte (29/12/2026)

Décision du 23/12 : **plus aucun compte GitHub n'est créé**. Un siège sans compte n'est donc
plus « geste du user ». L'organe mesure un **canal d'écriture** par dépôt — les droits du
compte, l'activité de son robot (App ou compte) dans la fenêtre (`--activity-days`, 7 j par
défaut), ou l'installation de son App (siège local) — et en tire :

| verdict | sens | l'organe échoue ? |
|---|---|---|
| `pret` | un canal est mesuré sur chaque dépôt | non |
| `geste-user` | le compte **existe** mais n'a pas les droits là où aucun canal ne couvre | **oui** |
| `hors-canal` | pas de compte (plus aucun ne sera créé) et aucune activité : ce siège n'écrit pas là | non |
| `lane` | le siège local écrit sous une autre identité que la sienne | **oui** |
| `illisible` | une colonne n'a pas pu être lue | **oui** |

Sous un jeton d'App, `GET /user` répond 403 (« Resource not accessible by integration ») : l'identité
se **déclare** (`--identity coursia-lane-po-2024[bot]`) au lieu d'être lue.

## Limites connues (mesurées le 22/12/2026)

- **Un jeton d'installation ne peut pas appeler `GET /user`**, ni lire le Project #67
  utilisateur. Garder le compte courant pour ces deux usages (identité GitHub, colonne
  `IDENTITE`, Project #67).
- **Ne pas lancer `gh_seat_config.py setup` dans un workspace roo-extensions** (consigne ai-01 du
  22/12) : sur un siège sans compte public, `setup --apply` fait échouer volontairement `gh` nu
  (code 4). Les organes et le worker planifié appellent `gh` nu ; la bascule attendra qu'ils
  acceptent un jeton de siège.
- **App privée :** `GET /apps/{slug}` répond **404** sous un jeton de compte — même pour une App
  qui agit (mesuré : 404 pour les 9 slugs `coursia-lane-*`, dont `coursia-lane-po-2024`) — et
  `GET /user/installations` exige un jeton d'utilisateur d'App (403 sous un jeton de compte). La
  seule preuve d'installation lisible est `installation/repositories` sous le jeton de l'App,
  donc au siège qui la possède uniquement ; d'où `non-mesure` pour les autres sièges.
- **Pagination :** la sonde de l'organe lit une seule page (`per_page=100`) ; une App installée
  sur plus de 100 dépôts verrait les dépôts au-delà de la page 1 comptés absents.
- **`GH_HOST` n'est pas neutralisé** par le wrapper : s'il est posé dans la session, le jeton
  part vers cet hôte. Le retirer pour un `run` vers github.com.
- **Slug dérivé de l'hôte :** `run` prend le slug de `gh_identity.app_slug()` (nom d'hôte local),
  sans option pour en changer ; un hôte renommé ou hors nomenclature `myia-*` cherche un autre
  slug.
- **Coût :** chaque `run` refait la forge d'un jeton (appels API signés JWT, cf.
  `github_app_token.py` : résolution de l'installation puis création du jeton) ; pour un lot
  d'appels, préférer **un seul** `run -- bash -c '<commande 1>; <commande 2>'` qui enchaîne les
  appels, plutôt qu'un `run` par appel — et non un `GH_TOKEN=…` posé à la main, qui rend à `gh` le
  repli silencieux sur le compte ambiant quand le jeton manque.
- Le helper appartient à CoursIA : une lane qui constate un manque (clé absente, slug faux) le
  signale sur le dashboard ; elle ne modifie pas le dépôt d'autrui.

## Références

- `scripts/diagnostic/README.md` § `check-gh-seat-identity.py` (organe, colonne APP)
- [`github-cli.md`](github-cli.md) § « Quota GraphQL » et [`gh-identity-concurrency.md`](gh-identity-concurrency.md)
  (garde d'identité des lanes roo-extensions, `gh-as`)
- Issue [#4150](https://github.com/jsboige/roo-extensions/issues/4150) — décision du 22/12 01:43Z
