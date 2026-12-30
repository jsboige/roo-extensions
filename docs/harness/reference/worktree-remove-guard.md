# Hook `guard-worktree-remove` — refuse le `git worktree remove` sous lequel vit un lien (#5964)

**Script :** [`scripts/hooks/guard-worktree-remove.js`](../../../scripts/hooks/guard-worktree-remove.js)
**Tests :** [`scripts/hooks/tests/guard-worktree-remove.test.js`](../../../scripts/hooks/tests/guard-worktree-remove.test.js)
(134 assertions sur un dépôt jetable — git et npm réels —, exécutées en CI, job static)
**Règle appliquée :** [`.claude/rules/worktree-lifecycle.md`](../../../.claude/rules/worktree-lifecycle.md)
v1.5.0, « Jonction = frontière ». **La garde n'ajoute aucune règle** : trois fois écrite, trois fois
lue, trois fois enfreinte — la prose seule a échoué, comme pour `cd`+`rm` (#4243).
**Récit et mesures des incidents :** [`worktree-lifecycle-detailed.md`](worktree-lifecycle-detailed.md).

---

## Ce que ça protège

`git worktree remove` **suit une jonction** et supprime l'arbre **cible**. Trois incidents, même
vecteur, sur des worktrees peuplés par des liens pour économiser le disque :

| Date (UTC) | Siège | Lien suivi | Pertes |
| --- | --- | --- | --- |
| 05/10 | po-203 | `node_modules\roo-state-manager` | 144 fichiers suivis du serveur RSM du checkout principal |
| 29/11 | po-2023 | jonction **imbriquée** (`servers/<membre>/node_modules`) | 720 paquets de premier niveau |
| 29/12 07:12 | po-2024 | lien de **workspace** npm `node_modules/roo-state-manager` → `servers/roo-state-manager` | 154 fichiers suivis, `.env`, `build-current`, 398 paquets vidés |

Les scripts de cleanup délient déjà par le helper avant de retirer. Le trou est le geste **à la
main**, dans la commande que l'agent tape.

## Les quatre cas (critères d'acceptation de #5964)

| Situation | Verdict | Sortie |
| --- | --- | --- |
| Un lien (jonction ou lien symbolique) existe sous la cible | **REFUS** | exit 2, les 5 premiers liens nommés, le reste compté, la réécriture |
| Aucun lien | **PASS** | exit 0, rien — avec `--force` ou sans |
| La recherche n'aboutit pas dans le budget | **REFUS par prudence** | exit 2 : l'absence de lien n'est pas prouvée ; le message porte la commande qui compte à la main |
| La cible n'est pas lisible depuis la commande (variable, substitution, jokers) | **PASS + avertissement** | exit 0 ; jamais un refus |

**Un cinquième cas, hors tableau** : la **commande elle-même** construite par une substitution
(`$(…)` ou des accents graves) n'est **pas lue** — la garde ne voit même pas le `git` : ni refus, ni
avertissement, exit 0 silencieux. C'est autre chose que le quatrième cas : là, c'est la *cible* qui
n'est pas littérale (variable, substitution **dans** la cible), et la garde avertit. Mesuré le
30/12 sur ce siège :

| Commande | Verdict mesuré |
| --- | --- |
| `git worktree remove $(cat /tmp/t.txt)` | exit 0 **avec avertissement** (cible non littérale) |
| `git worktree remove "$HOME/wt"` | exit 0 **avec avertissement** (cible non littérale) |
| `` `git worktree remove <cible littérale>` `` | exit 0 **silencieux** (commande construite) |
| `$(git worktree remove <cible littérale>)` | exit 0 **silencieux** (commande construite) |
| `git worktree remove <cible littérale>` | exit 2, refus (contrôle) |

C'est acceptable — la garde vise le geste distrait, tapé en toutes lettres — mais cela se dit :
une commande bâtie par une substitution échappe à la garde.

**`--force` ne change rien** : il ne protège pas la cible liée.

**La réécriture**, dans l'ordre de la règle : délier d'abord (`Remove-ReparsePointsUnder`, dans
`scripts/common/path-guards.ps1`), recompter — `Get-ChildItem -LiteralPath <cible> -Recurse -Force
-Attributes ReparsePoint` doit rendre 0 — puis `git worktree remove`.

**La cible elle-même est un lien** : refus aussi, le lien nommé est la cible.

## Comment la garde lit la commande

- **Outils** : `Bash` et `PowerShell`, sur `tool_input.command`. Tout autre outil : rien.
- **Détection** : un segment de commande dont le verbe est `git`, puis `worktree remove`, puis la
  cible — premier mot qui n'est ni une option (`-f`, `--force`, `--`) ni une redirection
  (`2>&1`, `> log`). Les options globales de `git` sont lues jusqu'à `worktree` ; `git -C <rep>`
  fixe le répertoire de référence d'une cible relative. Une cible relative se résout par le `cwd` du
  payload. Sous Windows, la forme git-bash `/d/…` est lue comme `D:/…`.
- **Commande dans une chaîne inline** (`bash -c "…"`, `bash -lc "…"`, `powershell -Command "…"`,
  `pwsh -CommandWithArgs "…"`, `cmd /c "…"`) : la garde lit la chaîne. Préfixes `VAR=valeur`, `env`,
  `sudo`, `time` : traversés.
- **Limite connue** : un retrait lancé depuis un **fichier** de script (`powershell -File x.ps1`)
  est invisible depuis la commande — la garde ne dit alors rien. Les scripts de cleanup du dépôt
  délient par le helper avant de retirer ; c'est le geste à la main que la garde couvre.
- **Limite connue, mesurée le 30/12** : une **commande construite** par une substitution (`$(…)` ou
  des accents graves) n'est pas lue : la garde ne voit pas le `git`, elle ne refuse ni n'avertit.
  La garde ne couvre que le geste tapé en toutes lettres ; une commande bâtie reste hors de sa
  portée (tableau de mesures ci-dessus).

## La recherche des liens

- **Ne suit jamais un lien** : trouvé, il est signalé et non traversé. Une jonction qui pointe vers
  un ancêtre nomme un seul lien, en moins d'une seconde — la suivre ferait boucler la recherche.
- **Borne** : 10 s par défaut (`WORKTREE_REMOVE_GUARD_BUDGET_MS`). Le parcours est en largeur : les
  liens les plus proches de la racine sont nommés les premiers. Si des liens sont déjà trouvés quand
  le budget expire, le refus les nomme — il est plus précis que le refus par prudence.
- **Mesure** : `lstat` rapporte une jonction et un lien symbolique comme lien, sous Windows (mesuré
  le 29/12, Node v24.6.0). Un lien symbolique de **fichier** compte aussi — comme dans le recomptage.
- **Aucun effet** : la garde lit. Elle ne délie rien et ne retire rien.

## Avertissement sans blocage

Sur un exit 0, stderr est **invisible au modèle**. L'avertissement passe par stdout en JSON :

```json
{"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "..."}}
```

Il vaut pour deux cas, tous deux « je n'ai pas mesuré » : la cible n'est pas lisible, ou une erreur
interne a interrompu l'évaluation d'une cible **identifiée** — un passage muet ferait d'un bug de la
garde une autorisation silencieuse. Un retrait **mesurable** dans la même commande prime : refus.

**Rollback** : `WORKTREE_REMOVE_GUARD=0` dans l'env désactive la garde (défaut : active), y compris
l'avertissement. **Fail-open** : payload illisible, outil hors périmètre → exit 0 sans rien dire.

## Câblage

```text
.claude/configs/settings.template.json
  hooks.PreToolUse :
    matcher : "Bash|PowerShell"
    command : node <<repo>>/scripts/hooks/guard-worktree-remove.js
```

Déployé par `Deploy-GlobalConfig.ps1 -Target settings` (ENSURE-add, #4258 : l'entrée manquante est
ajoutée, un hook local n'est jamais retiré). Le harnais lit ses hooks au démarrage : la garde agit
dès la **session suivante**. La couverture se relit à distance par le champ `hookCoverage` du
snapshot de sièges (événement, matcher, basename du script).

## Tests

`node scripts/hooks/tests/guard-worktree-remove.test.js` — exit 0 = tout vert.

Dépôt jetable sous `os.tmpdir()` : worktrees **réels** (`git worktree add`), une jonction dans
`node_modules` dont la cible est **hors** de tout worktree, le lien de workspace que `npm install`
fabrique (aucun réseau). Chaque cas lance le VRAI hook par un payload PreToolUse. Contre-épreuves
structurantes : sur le worktree propre, le **vrai** `git worktree remove` réussit — la garde n'a rien
retenu ; la cible hors worktree survit à toute la suite ; un compte non nul peut venir d'un fichier
(remarque de revue #5008) — le cas lien symbolique de fichier est compté `SKIP`, jamais muet, là où
l'OS refuse d'en créer un (Windows sans élévation) ; il est couvert par les jonctions, que `lstat`
rapporte de la même façon.

## Ce que la garde ne fait pas

Elle ne remplace ni le helper, ni le recomptage, ni la décision. Un refus n'est pas une preuve que
le worktree est retirable après déliement : l'état de livraison se lit dans `gh pr view --json state`
([`worktree-lifecycle.md`](../../../.claude/rules/worktree-lifecycle.md)).

**Limite (supposé, non mesuré)** : un répertoire que la garde ne peut pas lire est passé sans être
parcouru — elle ne le signale pas. `git worktree remove` lancé du même compte ne le lirait pas
davantage ; un lien situé sous un répertoire illisible n'est donc pas nommé. Le recomptage à la main
(`Get-ChildItem -Recurse -Attributes ReparsePoint`) reste le contrôle sur ce cas.
