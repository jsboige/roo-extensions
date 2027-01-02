# Cycle de vie des worktrees — narratif déporté

**Déporté de** `.claude/rules/worktree-lifecycle.md` v1.1.0 (claudish#445, 2026-10-12) ; suit la règle
jusqu'à la **v1.5.0** (29/12).
**Issues :** #2638 (branches accumulées) · #2123 (worktrees imbriqués) · incident jonction po-203 c.525 ·
incident jonction imbriquée po-2023 (29/11) · 3e incident jonction po-2024 (29/12).

La règle auto-chargée garde les impératifs (les 3 issues, la recette jonction, les garde-fous). Ce
document porte le **pourquoi** : coût mesuré, mécanique git, incidents fondateurs. On le lit quand
on se demande pourquoi la règle est écrite ainsi — pas à chaque conversation.

---

## Révisions de la règle

- **1.0.0** (20/08) — [PROPOSAL] po-2026, approuvée par l'utilisateur — ancrages (a) + (b).
- **1.0.1** — points Hermes/jsboige confirmés par web1 sur #3197 : `-d` → `-D` après lecture d'état
  (un `-d` qui passe n'est pas une preuve), worktree sale ≠ orphelin.
- **1.1.0** — garde jonction : délier les reparse points **avant** tout `worktree remove` (incident
  po-203 c.525 du 05/10 : remove à travers une jonction `node_modules` → contenu du checkout
  principal supprimé, récupéré ; constat jumeau po-2027 `mcps-2639-*` dirs vides le même jour).
- **1.2.0** (12/10) — forme *slim* : le narratif de la règle descend dans ce document, la règle garde
  les impératifs (#4193, claudish#445).
- **1.3.0** (29/11) — recette jonction : le helper `Remove-ReparsePointsUnder` remplace le relevé à
  la main, et le recomptage couvre **tout** l'arbre. Le relevé « par niveau » de la v1.1.0, pris au
  premier niveau, a rendu 0 sur un worktree de sous-dépôt qui portait encore sa jonction **imbriquée**
  (incident po-2023 du 29/11 : 720 paquets de premier niveau du checkout principal supprimés).
- **1.5.0** (29/12) — la règle **nomme** le script à garde et **interdit** le `git worktree remove`
  nu : c'est la commande qui suit les jonctions, et la règle le recommandait jusqu'ici
  (3e incident, po-2024 : 154 fichiers suivis du RSM du clone principal, `.env`, `build/`, 398
  paquets d'un arbre de dépendances vidés). Le geste à la main reste possible, mais il doit
  délier **TOUS** les points de jonction — le lien de workspace `node_modules/<paquet>` →
  `<dossier du paquet>` pointe hors de `node_modules/` et échappait au filtre employé.

## Le coût qui motive la règle

~300 worktrees orphelins purgés à la main en **4 vagues** sur la flotte (14→20/08), dont certains
portaient du travail **jamais livré** — un notebook complet, un fix tsync absent de `main`. C'est
ce qui a fait passer le worktree du statut « lieu de travail » à celui de **dette** : un worktree
n'est pas un lieu de stockage, la PR l'est.

## La mécanique squash-merge, en détail

**Sous squash-merge, aucune propriété du graphe git ne dit « livré ».**

- `git log main..<branche>` affiche des commits **même quand le travail est mergé** : le squash a
  réécrit l'historique, la branche d'origine n'est plus ancêtre de `main`.
- `git cherry` ment pour la même raison.

Un agent qui vérifierait l'ascendance conclurait « travail non livré » sur une PR mergée — et
garderait indéfiniment des worktrees morts. C'est exactement ce qui a produit les 4 vagues de purge
manuelle.

**L'état de PR tranche, pas l'ascendance :**

```bash
gh pr view <N> --repo <owner>/<repo> --json state,mergedAt
```

### `-d` ne refuse PAS systématiquement après un squash-merge

Le critère de `git branch -d` est « contenue dans HEAD **ou** dans son upstream de suivi ». Une
branche poussée sur `origin` avant le squash y est contenue **par construction**, donc `-d` la
supprime. Il ne refuse que la branche qui n'est **ni** dans HEAD **ni** poussée.

**Corollaire : l'échec de `-d` n'est pas un filet de sécurité, et sa réussite n'est pas une preuve
de livraison.** La preuve reste `gh pr view --json state`.

## `worktree remove` ne supprime jamais la branche (#2638)

Deux gestes distincts, toujours. Retirer le worktree en croyant avoir supprimé la branche laisse une
branche locale de plus à chaque cycle — c'est l'origine des **151 `wt/worker-*` accumulées**
(#2638, cleanup user-gated).

## Incident fondateur : la jonction (po-203, c.525, 05/10/2026)

`git worktree remove` **suit les jonctions** (`mklink /J`) et supprime tout ce qui y est
atteignable — y compris dans le checkout principal.

Le remove d'un worktree submod a suivi `node_modules\roo-state-manager` → **serveur RSM du checkout
principal** : 144 fichiers trackés partis. Récupérés (index intact, `.env` depuis GDrive, rebuild),
mais le vecteur est le **pattern standard des worktrees submod** : jonction `node_modules` depuis le
checkout principal pour économiser le disque.

Le même jour, po-2027 constatait la même famille sur `mcps-2639-*` (dirs vidées).

**Recette (dans la règle auto-chargée, v1.3.0) :** délier avec le helper
`Remove-ReparsePointsUnder` (`scripts/common/path-guards.ps1`), recompter les reparse points sur
**tout** l'arbre, et seulement ensuite remove/rm. À la main, un lien se délie **sans le traverser** :
`[IO.Directory]::Delete($j, $false)` (équivalent `rmdir` nu — la primitive qu'utilise le helper ;
jamais `rm -rf`, jamais `/S`).

**Le dot-source est relatif.** `. ./scripts/common/path-guards.ps1` ne se résout que depuis la
**racine du dépôt**. Depuis un autre répertoire, il échoue et le helper n'est pas chargé : préfixer
par le chemin du checkout (`. <checkout>/scripts/common/path-guards.ps1`), ou délier à la main avec
la primitive ci-dessus. La règle auto-chargée garde la forme courte : son budget d'octets ne paie pas
le rappel (voir *Forme de la règle*).

**Forme de la règle.** La règle auto-chargée tient dans un budget d'octets
(`scripts/testing/unit/rules-footprint-budget.Tests.ps1`, plafond du dossier `.claude/rules/`) : elle
porte les impératifs, ce document porte le récit. La v1.3.0 ne grandit pas la règle.

## Second incident : la jonction **imbriquée** (po-2023, c.810, 29/11/2026)

La recette de la v1.1.0 disait « énumérer les reparse points par niveau » avec
`Get-ChildItem -Force | Where-Object LinkType`. Prise au premier niveau d'un worktree de sous-dépôt,
elle rend **0** alors que le worktree porte encore une jonction : celle-ci est **sous un membre**
(`servers/<membre>/node_modules`), pas à la racine. Seule la jonction racine avait été déliée. Le
« 0 reparse point restant » de la preuve de préservation était une mesure de premier niveau,
présentée comme une mesure de l'arbre.

**Ce que fait alors `git worktree remove --force`** (mesuré le 29/11, git 2.48.1.windows.1, reproduit
dans un dossier jetable) : il **suit** la jonction, supprime les entrées de la cible dans l'ordre du
répertoire, et **s'arrête à la première entrée qu'il ne peut pas supprimer** (un dossier tenant un
fichier ouvert sans partage). Les entrées d'avant sont supprimées ; celle-ci et toutes les suivantes
restent intactes. Il imprime `error: failed to delete '<worktree>': Invalid argument` et
**désenregistre le worktree quand même**.

**Coût mesuré.** 720 des 823 paquets de premier niveau du `node_modules` du serveur RSM, dans le
checkout principal (881 des 1017 entrées du lockfile, toutes profondeurs). 719 forment un préfixe
alphabétique exact, sans trou ; le paquet bloquant et les 102 suivants sont intacts. Un paquet
manquant au-delà du préfixe (`tslib`) n'est pas expliqué par la reproduction, et le titulaire du
verrou à cet instant n'est pas mesuré. L'arbre racine du workspace est intact. npm n'a rien réifié
(cachet caché et lockfile inchangés). **Le pré-vol n'a rien vu** : son contrôle de fraîcheur compare
le cachet de npm au lockfile, deux fichiers intacts, et rend `READY` sur l'arbre amputé. Remède :
`npm ci` dans `mcps/internal`, VS Code complètement fermé.

**Deux instruments à ne pas confondre.** `Remove-Item -Recurse -Force` (PS 7.6.10, mesuré) **ne suit
pas** une jonction : il retire le lien et laisse la cible intacte. `git worktree remove` la suit.
Une attribution d'acteur se publie **après reproduction** : ici, la première hypothèse (un
`Remove-Item -Recurse`) a été infirmée par le laboratoire avant toute publication.

**Complément du 08/12** (arbre jetable, même protocole, **deux sièges** : 2.49.0.windows.1 sur
Windows Server 2019 et 2.56.1.windows.1 sur Windows 11 26300 ; constat `#5218`, revue sur `#5237`).
Quatre précisions que la mesure du 29/11 ne portait pas :

- **`--force` n'est pas la condition du danger.** Une jonction **ignorée** (`nm/` dans le
  `.gitignore` — le cas exact d'un `node_modules`) ne rend pas le worktree « sale » :
  `git worktree remove` **sans `--force`** passe en silence (exit `0`) et déenregistre le worktree.
  Une jonction **non ignorée** est, elle, refusée sans `--force` (exit `128`, `contains modified
  or untracked files, use --force to delete it`) et le `--force` la traverse.
- **Ce que devient la cible dépend de la version de git.** Même protocole, deux mesures : sous
  2.49.0.windows.1 la cible est **vidée** ; sous 2.56.1.windows.1 elle reste **intacte**, avec ou
  sans `--force`. Un git récent ne « règle » donc rien : dans les deux cas le worktree disparaît de
  `git worktree list` alors qu'un répertoire résiduel garde sur disque une **jonction vivante**.
  « Worktree propre, sans `--force` » ne dit rien de ce qui arrive à la cible, et l'état réel du
  disque ne se lit pas dans `git worktree list` : le comptage des points d'analyse **avant** le
  retrait reste le seul contrôle.
- **Aucun second essai.** Après l'échec du 29/11 (`Invalid argument`, exit `255`) le worktree est
  déenregistré : un second `git worktree remove` rend `fatal: '<chemin>' is not a working tree`
  (exit `128`). La jonction restante se délie à la main — `cmd /c rmdir <jonction>`, qui ne la suit
  pas.
- **Les autres outils ne suivent pas davantage** (mêmes dossiers témoins, cible intacte après
  coup, mesuré sous 2.49.0) : `Remove-Item -Recurse -Force` sous PS 7.6.10 **et** PS 5.1, `cmd /c
  rmdir /s /q`, `node fs.rmSync(…, {recursive:true})` v24.1.0 ; `.NET Directory.Delete(<dossier>,
  $true)` s'arrête sur la jonction (`Paramètre incorrect : 'nm'`) et laisse le dossier en place.
  `git clean -fdx` retire le lien seul (`Removing nm/`), cible intacte. Le vecteur est bien le
  retrait de **worktree**, pas la suppression de fichiers.

**Ce qui était déjà sûr.** Les scripts de cleanup (`scripts/claude/worktree-cleanup.ps1` et,
dans `scripts/maintenance/`, `cleanup-orphan-worktrees.ps1`, `cleanup-agent-orphan-worktrees.ps1`,
`audit-worktrees-fleet.ps1`, `audit-parasite.ps1` — ce dernier depuis #5945) délient par
`Remove-ReparsePointsUnder` avant toute suppression, comme avant `git worktree remove`. Le trou
était dans le geste **à la main**, que la règle documentait avec un relevé de premier niveau.

**Mesures du recomptage** (29/11, arbre jetable, PS 7.6.10 et PS 5.1.26100, même rendu) :
`Get-ChildItem -LiteralPath <worktree> -Recurse -Force -Attributes ReparsePoint` rend la jonction
imbriquée et seulement elle — jamais celle que contient sa propre cible.

**Un compte non nul peut venir d'un fichier** (remarque de revue #5008, mesuré le 29/11 sous
PS 7.6.10). Le filtre `-Attributes ReparsePoint` vaut aussi pour un point d'analyse de niveau
**fichier** : un lien symbolique de fichier y est rendu (`PSIsContainer = False`). Et le helper ne
parcourt que les répertoires (`GetDirectories()`) : il rend `AllUnlinked = True` sans l'avoir touché,
alors que le recomptage vaut encore 1. Sur un compte non nul **après** le helper, regarder l'entrée :
un répertoire est une jonction que le helper n'a pas pu délier (`Failed` la nomme), un fichier est un
lien à délier à la main par `[IO.File]::Delete($chemin)` — le lien seul, la cible intacte (mesuré).
Dans les deux cas on ne supprime pas avant d'avoir compris. Sous PS 5.1.26100 la mesure n'est pas
concluante : créer un lien symbolique de fichier y exige l'élévation.

## Troisième incident : la jonction de **workspace**, cible hors `node_modules/` (po-2024, 29/12/2026)

Le 29/12 à **07:12:38Z**, sur le siège po-2024, le retrait du worktree de sous-dépôt
`wt-ms-5896-reader-ts` a **supprimé l'arbre du serveur RSM du clone principal**. Même vecteur que
le 29/11, avec un lien que le geste à la main ne couvrait pas.

**Le lien oublié.** Le worktree portait, sous `node_modules/`, le lien de workspace que npm crée
pour un paquet du workspace : `node_modules/roo-state-manager` → `<clone principal>/mcps/internal/
servers/roo-state-manager`. Sa cible est **hors de `node_modules/`**. Le déliement manuel du 29/12
ne retenait que les liens dont la cible est sous `mcps/internal/node_modules/*` — le lien de
workspace n'y entrait pas, et `git worktree remove` l'a suivi. Le helper `Remove-ReparsePointsUnder`
(`scripts/common/path-guards.ps1`) l'aurait délié : il délie **tout** reparse point trouvé sous la
cible, sans distinction de cible et sans jamais descendre dedans.

**Signature mesurée, identique au 29/11.** Le parcours suit l'**ordre du répertoire** de la cible et
s'arrête à la première entrée qu'il ne peut pas supprimer : sur le clone principal, le préfixe
alphabétique `.babelrc` → `migrations/014_roosync_dashboard_census_indexes.sql` a été supprimé,
`node_modules` et ce qui suit (`outputs/`, `package.json`, `src/`, `tests/`, `scripts/`) a survécu.
Le retrait a rendu `error: failed to delete '<worktree>': Invalid argument` et a **déenregistré**
le worktree quand même — le worktree est donc « propre » pour `git worktree list` alors que la
cible est amputée.

**Dégâts mesurés sur le clone principal.** 154 fichiers suivis du serveur RSM (`docs/`,
`migrations/`, `examples/`, `config/`, `bin/rsm.mjs`, `mcp-wrapper.cjs`, `jest.config.js`, les
fichiers en `.`, …), plus le `.env` du serveur, `build-current` et le vintage
`build-593b62e4fdccac37/` ; et 398 paquets de l'arbre racine `mcps/internal/node_modules` vidés
(dossiers présents, contenus vides) — le même parcours, suivi dans l'autre jonction.

**Horloge.** Le dossier `.roo-state-manager/` du serveur RSM porte une heure de naissance de
**07:12:38Z** : il a été recréé par le parcours. La preuve de suppression du worktree a été écrite
six secondes plus tard (07:12:44Z).

**Réparation (tout vérifié).** `git restore --worktree` sur l'index (index = HEAD, `diff --cached`
vide) ; `.env` restauré **octet pour octet** depuis le backup local hors-git
(`scripts/mcp/restore-mcp-env.ps1 -VerifyVars`, 4 474 o, variables dures présentes) ; vintage
republié — **empreinte de contenu identique** (`build-593b62e4fdccac37`), donc les hôtes RSM
vivants servent les mêmes octets et leur chemin redevient valide ; arbre de dépendances réconcilié
par `npm install` (arbre racine seul) ; `git status` propre dans le sous-module **et** dans le
parent ; MCP relu fonctionnel après reconstruction. Le pré-vol avait rendu `[ENV-MISSING]` : le
`.env` avait disparu avec le reste.

**Ce que la règle ne disait pas.** Jusqu'à la v1.5.0, la règle auto-chargée recommandait
`git worktree remove` et demandait de « délier avant tout remove » **sans nommer la garde ni le
script**. L'agent qui lit la règle — et non le narratif — avait donc exactement le geste qui
détruit. La v1.5.0 nomme la garde — `Remove-ReparsePointsUnder`, dans
`scripts/common/path-guards.ps1` — et interdit le remove nu ; c'est
`scripts/worktrees/cleanup-worktree.ps1` (F2, le workflow PR) qui la reçoit.

**La garde qui l'applique (#5964, 29/12).** La règle v1.5.0 est écrite ; le geste, non. Depuis, un
hook PreToolUse (`guard-worktree-remove`) refuse le `git worktree remove` sous lequel vit un lien —
jonction ou lien symbolique, dans `node_modules` ou ailleurs —, nomme les premiers et donne la
réécriture (délier, recompter, retirer). Le cas où la cible n'est pas lisible depuis la commande
passe avec un avertissement, jamais avec un refus : [`worktree-remove-guard.md`](worktree-remove-guard.md).

## L'outil `EnterWorktree` enferme toute la session (po-2028, 30/12/2026 → 02/01/2027)

`EnterWorktree` est un outil du harnais Claude Code, différent de `git worktree add` : il déplace **la
session entière** dans le worktree, et elle y reste jusqu'à `ExitWorktree`, d'un cycle de cron au
suivant. Tant qu'elle y est, toute commande git qui vise le clone principal ou un autre worktree est
refusée :

> This session is isolated in the worktree `<chemin>`, but this command runs git outside it, in the
> shared checkout or another worktree (`<dépôt>`). Refusing to run it […]

Effet mesuré : la session de `myia-po-2028:roo-extensions` y est entrée le 30/12 à 12:55Z pour un seul
grain. Au cycle du 02/01 elle s'est déclarée `[BLOCKED]` : son pré-vol (pull et sous-module du clone
principal) ne pouvait plus tourner. Ce refus n'est ni une panne ni une permission à demander au user.

- **Pour un grain : `git worktree add`, puis `git -C <worktree> …`.** La session reste au clone
  principal et le cycle suivant démarre normalement.
- **Session déjà enfermée** : `ToolSearch("select:ExitWorktree")`, puis `ExitWorktree(action: "keep")`.
  Elle revient au répertoire d'origine et rien n'est supprimé. Jamais `"remove"` : le retrait passe par
  la procédure de la règle, jonctions déliées d'abord.
- **L'outil répond qu'aucune session de worktree n'est active** : il ne connaît que les entrées faites
  dans la session en cours. Rapporter sa réponse telle quelle ; ne pas contourner le refus.

## Balayage (ancrage b)

Le tick Maintenance signale à l'agent **propriétaire** les worktrees sans session vivante depuis
> 24 h. Il **notifie**, il ne supprime pas : le tick voit la saleté, l'agent connaît l'intention.
La décision reste chez celui qui a ouvert le worktree.

---

**Règle canonique :** [`.claude/rules/worktree-lifecycle.md`](../../../.claude/rules/worktree-lifecycle.md)
**Voir aussi :** [`worktree-cleanup.md`](worktree-cleanup.md) (scripts de cleanup) ·
[`worktree-remove-guard.md`](worktree-remove-guard.md) (la garde PreToolUse, #5964) ·
[`pr-workflow-guards.md`](pr-workflow-guards.md) (#2123 worktrees imbriqués, detached HEAD).

---

> Passages retirés de `.claude/rules/worktree-lifecycle.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

2. **Le contenu est supplanté → suppression propre**, preuves d'abord : `git worktree remove`, puis la branche **séparément**, puis `git worktree prune`. L'état de livraison se lit dans `gh pr view --json state` — **jamais dans l'ascendance** (le squash la réécrit). `state=MERGED` lu → `git branch -D` ; branche jamais poussée et sans valeur → `git branch -d`. **`-d` ne refuse PAS systématiquement après un squash-merge** (son critère : « contenue dans HEAD **ou** dans son upstream de suivi ») — un `-d` qui passe n'est donc pas une preuve de livraison.
**Sous squash-merge, aucune propriété du graphe git ne dit « livré »** : `git log main..<branche>` et `git cherry` affichent des commits même quand le travail est mergé — la branche d'origine n'est plus ancêtre de `main`. L'état de PR tranche, pas l'ascendance :
- **Jonction = frontière : délier AVANT tout remove.** `git worktree remove` **suit les jonctions** (`mklink /J`) et supprime tout ce qui y est atteignable — y compris dans le checkout principal (incident po-203 c.525 du 05/10, 144 fichiers trackés). Avant tout remove : `. ./scripts/common/path-guards.ps1` + `Remove-ReparsePointsUnder -Path <worktree>` (exiger `AllUnlinked`), **recompter sur tout l'arbre** (`Get-ChildItem -LiteralPath <worktree> -Recurse -Force -Attributes ReparsePoint` = **0** ; une jonction peut être **sous un membre**, invisible au 1er niveau), puis remove/rm. `Invalid argument` = jonction suivie, cible amputée : mesurer la cible.
- **Sale ≠ orphelin.** `worktree remove` refuse un worktree avec modifications non commitées sans `--force`. Ce refus est une protection : des modifications non commitées peuvent être du travail jamais livré ailleurs. Examiner le contenu (`git status` + `git diff` dans le worktree) **avant** d'utiliser `--force` — pas l'inverse.
---
**Narratif déporté (révisions, coût des 4 vagues, mécanique squash-merge détaillée, incident jonction) :** [`docs/harness/reference/worktree-lifecycle-detailed.md`](../../docs/harness/reference/worktree-lifecycle-detailed.md)

---

> Passages retirés de `.claude/rules/worktree-lifecycle.md` le 2026-12-01 (rx#5039), conservés ici verbatim et dans l'ordre du fichier d'origine. La règle en vigueur est le fichier de règle ; ce qui suit est le récit, les mesures et les incidents.

1. **Le contenu a de la valeur → le livrer en PR.** Une PR ouverte conserve le travail, le rend visible et reviewable. Un worktree ne fait aucune des trois.
3. **Doute réel → arbitrage humain.** Le doute n'est pas une raison de laisser traîner, c'est une raison de demander.
## Le piège qui rend cette règle nécessaire
**Sous squash-merge, aucune propriété du graphe git ne dit « livré »** : `git log main..<branche>` et `git cherry` affichent des commits même quand le travail est mergé. L'état de PR tranche, pas l'ascendance :
```bash
gh pr view <N> --repo <owner>/<repo> --json state,mergedAt
```
Un agent qui vérifierait l'ascendance conclurait « travail non livré » sur une PR mergée, et garderait indéfiniment des worktrees morts (→ 4 vagues de purge manuelle ; récit : doc détaillé).
Deux gestes distincts, toujours — sinon une branche locale de plus à chaque cycle (#2638 : 151 `wt/worker-*` accumulées, cleanup user-gated).
- **Jonction = frontière : délier AVANT tout remove.** `git worktree remove` **suit les jonctions** (`mklink /J`) et supprime tout ce qui y est atteignable, y compris dans le checkout principal (incident po-203 du 05/10, 144 fichiers trackés). Avant tout remove : `. ./scripts/common/path-guards.ps1` + `Remove-ReparsePointsUnder -Path <worktree>` (exiger `AllUnlinked`), puis recompter sur tout l'arbre (`Get-ChildItem -LiteralPath <worktree> -Recurse -Force -Attributes ReparsePoint` = **0** ; une jonction peut être **sous un membre**, invisible au 1er niveau). `Invalid argument` = jonction suivie, cible amputée : mesurer la cible.
Le tick Maintenance signale à l'agent **propriétaire** les worktrees sans session vivante depuis > 24 h. Il **notifie**, il ne supprime pas : le tick voit la saleté, l'agent connaît l'intention. La décision reste chez celui qui a ouvert le worktree.
Narratif détaillé (révisions, coût des 4 vagues, mécanique squash-merge) : [worktree-lifecycle-detailed.md](../../docs/harness/reference/worktree-lifecycle-detailed.md)

---

> Passages retirés de `.claude/rules/worktree-lifecycle.md` le 2026-12-01 (rx#5039, passe 3), conservés ici verbatim : récits, mesures et explications. La règle en vigueur est le fichier de règle.

- **Jonction = frontière : délier AVANT tout remove.** `git worktree remove` **suit les jonctions** (`mklink /J`) et supprime tout ce qui y est atteignable, y compris dans le checkout principal. Avant tout remove : `. ./scripts/common/path-guards.ps1` + `Remove-ReparsePointsUnder -Path <worktree>` (exiger `AllUnlinked`), puis recompter sur tout l'arbre (`Get-ChildItem -LiteralPath <worktree> -Recurse -Force -Attributes ReparsePoint` = **0** ; une jonction peut être **sous un membre**, invisible au 1er niveau). `Invalid argument` = jonction suivie, cible amputée : mesurer la cible.
Le tick Maintenance **notifie** l'agent propriétaire des worktrees sans session vivante depuis > 24 h ; il ne supprime pas. La décision reste chez celui qui a ouvert le worktree.

