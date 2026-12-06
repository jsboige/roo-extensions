# Copilot CLI — le tir borné (recette mesurée)

**Version :** 1.1.0 · **MAJ :** 2026-12-06 · **Portée :** mesuré sur le siège `myia-po-2025` (CLI 1.0.117) ; recette applicable à tout siège.

Sources : CLI 1.0.117 (mesuré le 04/12/2026, siège po-2025), notes de la lane
`myia-po-2025:roo-extensions` (03/12), dispatcher `start-copilot-dispatcher.ps1`.

## Pourquoi borner

- Le plan lit environ 1 000 crédits par mois (déduction du 28/11 : « You have exceeded your
  monthly quota » à 13:17Z, après environ 984 + 27 + 26 crédits consommés), soit environ
  33 crédits par jour en régime mensuel progressif.
- Principe : un grain documentaire borné (40 crédits au plus) correspond au tir d'une journée,
  pas à celui d'un cycle de 4 h. Ne pas relancer un grain à chaque cycle.
- Un seul tir à la fois, lancé à la main.

## Ce que le CLI ne lit pas

- Aucune commande `usage`. `/usage` est refusé en mode `-p` (« I can't run slash commands in
  non-interactive mode ») et l'essai coûte des crédits : mesure du 02/12, 14 crédits, 6 s,
  55,2 k tokens d'entrée. Le plan (used/limit/reset) se lit donc en interactif.
- Le dispatcher `scripts/scheduling/start-copilot-dispatcher.ps1` ne lit pas le plan non plus :
  `Get-PremiumUsagePercent` renvoie `-1` sans fichier de politique ni variable
  `COPILOT_PREMIUM_USAGE_PERCENT`, et le journal écrit
  `PremiumUsagePercent=unknown (no telemetry configured)`. Aucune garde de quota native.
- Planification locale au 03/12 : les tâches `Copilot-Dispatcher` et `Copilot-Saturation` sont
  `Disabled`.

## Ce qui coûte

La facturation est par appel modèle : tokens d'entrée, de cache et de sortie, au prix du modèle.

| Date | Contexte | Coût mesuré |
|------|----------|-------------|
| 02/12 | appel minimal (essai de `/usage` en `-p`) | 14 crédits, 6 s, 55,2 k tokens d'entrée |
| 28/11 | grain documentaire | 26-36 crédits pour environ 30 s |
| août | run doc de +7 lignes (c.112) | 18 crédits, 33 s |

Les invites de permission consomment des crédits sans produire : refuser en amont.

## Syntaxe des permissions

Forme générale : `--allow-tool='kind(argument)'` et `--deny-tool='kind(argument)'`, l'argument
étant optionnel. Les règles durent le temps du run. Les `deny` gagnent sur tout autre règle,
y compris `--allow-all-tools`, `--allow-all` et `--yolo`.

| Drapeau ou règle | Effet |
|------------------|-------|
| `--allow-tool` | outil autorisé sans invite, par exemple `shell(npm:*)` ou `write` |
| `--deny-tool` | outil refusé sans invite, par exemple `shell(git push)` ou `write(.env)` |
| `shell` (sans argument) | toute commande shell |
| `shell(git push)` | une commande précise ; seule la première sous-commande compte dans le nom |
| `url` (sans argument) | tout accès URL ; `url(domaine-ou-url)` pour le restreindre |
| `write(<chemin absolu>)` | borne l'écriture à un seul fichier |
| `read(chemin)` | requêtes de lecture des outils intégrés ; sans chemin, toutes |
| `--available-tools` | seuls ces outils sont visibles du modèle |
| `--excluded-tools` | ces outils ne sont pas visibles du modèle |
| `--disable-builtin-mcps` | coupe `github-mcp-server` et `githubiq` |
| `--no-custom-instructions` | ignore AGENTS.md et fichiers apparentés |
| `--no-ask-user` | retire le formulaire de question (`ask_user`) |
| `--max-ai-credits <credits>` | plafond de crédits IA pour la session |
| `--usage-output-file <file>` | JSON final d'usage, aussi en `-p` et `--silent` |
| `--log-dir <directory>` | répertoire des journaux (défaut : `~/.copilot/logs/`) |

Points à ne pas manquer :

- En `-p`, une demande qui exigerait une invite est refusée. Il faut donc tout prévoir par des
  règles explicites.
- Un `write` à chemin relatif matche par fin de chemin : `write(.env)` matche un fichier
  `.env` dans n'importe quel répertoire. Toujours donner un chemin absolu.
- `--available-tools` et `--excluded-tools` décident ce que le modèle voit, pas les règles de
  permission.
- `--deny-tool=shell --deny-tool=url` rend un grain de rédaction incapable de lancer `gh`,
  `git`, `python` ou le réseau, même par un détournement en `shell(copilot:*)`.
- `--usage-output-file` : `totalNanoAiu` / 10^9 donne les crédits ; aussi
  `totalPremiumRequestCost`, `modelMetrics`, `agentMetrics`.
- Ne pas lire `~/.copilot/config.json` (clés de fournisseurs possibles). `--allow-all-urls`,
  `--yolo` et `--allow-all` ne sont jamais nécessaires pour un grain documentaire.

## Espace de travail

- L'accès aux fichiers est limité au répertoire de travail et au temp système.
- `-C <directory>` change le répertoire de travail ; `--add-dir <directory>` ajoute un dossier ;
  `--disallow-temp-dir` retire le temp système.
- Piège mesuré sur ce siège : un workdir imbriqué dans un dépôt git (par exemple
  `D:/dev/roo-extensions/.tmp/<grain>`) laisse Copilot remonter à la racine du dépôt et
  charger ses instructions.
- Le workdir d'un grain autonome va donc hors de tout dépôt git : scratchpad de session
  (`%TEMP%\claude\<…>\<session>\scratchpad\<grain>`, `git rev-parse` répond fatal), avec
  `-C <workdir>`. Originaux et journaux restent dans `.tmp/copilot-<N>-ctl/`.

## Séquence de livraison

Séquence mesurée sur le grain docs CoursIA #28542 (03/12) :

1. Claim organe.
2. Préparer dans le workdir les sources (corps et fil de l'issue, en LF) et un prompt de faits
   vérifiables.
3. Tir borné.
4. `git diff --no-index` contre la copie d'origine.
5. Relire chaque chiffre contre les sources.
6. Contrôler avec `git hash-object` : l'éditeur du CLI peut réécrire le fichier entier (CRLF,
   espaces).
7. Créer un worktree partiel du magasin Vibe : `git worktree add --no-checkout`, puis
   `git sparse-checkout set scripts docs tests` dans le worktree (environ 102 Mo contre
   1,60 Gio ; le magasin ne reçoit aucune option sparse).
8. Commit, puis rebase sur `origin/main`.
9. Rejouer les gardes (voir « Gardes »).
10. Push, puis `gh pr create --body-file`.

Copilot ne commite jamais. L'API Git Data (sans checkout) n'a pas été utilisée.

## Gardes

Pièges mesurés sur le dépôt CoursIA.

- **Rejoueur `fast_lane.py`.** Il compare `origin/main...HEAD` : un changement non commité est
  invisible aux gardes à filtre de chemins. Commiter avant de rejouer.
- **`check-links`** (`scripts/check_docs_links.py`). Non rejouable dans un checkout partiel :
  `check_link()` tranche sur `resolved.exists()` (le disque), alors que la base est évaluée
  par un oracle d'arbre git (`_git_tree_files`). Toute cible non extraite devient
  « nouvellement cassée ».
  - Contre-essai qui tranche : détacher sur le commit de base, même arbre sparse, relancer
    `--check --base <base>`. Si le jeu de liens cassés est identique (aux numéros de ligne
    près), c'est un artefact et non une régression. Mesuré : 1113 liens identiques sur la
    base elle-même, sur deux bases successives.
  - Le verdict réel vient de la CI, qui a un checkout complet.
- **`prose-counts`** (#9377). Bloquant réel sur la prose : les compteurs de cellules
  (« 9/9 », « 11/11 », « 7 cellules de code ») sont refusés. Remède documenté : « supprimer
  la mesure, garder le prédicat », soit « exécution complète, toutes cellules exécutées,
  0 erreur ». Les durées (85,7 s) et les erreurs (0) ne sont pas dans la classe `artifact`
  flaguée.
- **`perimeter-review-guard`.** Rend `exit 2` en local, car il exige un `{pr_number}` réel.
  Garde « ombre », non bloquante.
- **`PR gate`.** Il porte aussi DWELL, un plancher de 120 min depuis la tête. Ne jamais
  re-pousser pour cela.

## Le résumé de Copilot n'est pas une preuve

Cas mesuré sur le tir du 03/12 : Copilot a déclaré ne pas avoir relu `sources/` et s'être
appuyé sur le seul `PROMPT.md`. Le journal des événements le confirme : 3 lectures,
6 éditions, 1 grep, 1 PowerShell refusé par la garde. Conséquence : la relecture assertion
par assertion par la lane est obligatoire, pas une formalité.

## Sélection du grain : un mauvais choix coûte sans produire

Un grain ne produit une PR que si **deux** conditions tiennent ensemble : une sortie n'est pas
lue, **et** une lecture y est légitime. Le sélecteur ne mesurait que la première. Mesure du
05/12, deux grains pris à la queue de la file Vibe pour #13410 :

| Grain | Ce que le sélecteur avait flaggé | Ce que Copilot a rendu | Coût |
|-------|----------------------------------|------------------------|------|
| `g41-symbolicai-15` | 5 cellules de code à sortie non lue | 0 modification, relais `NOTHING_TO_RELAY` | 34,49 crédits |
| `g48-symbolicai-5-2` | 6 cellules de code à sortie non lue | 0 modification, aucune PR | 27,21 crédits |

Le refus est justifié dans les deux cas, et c'est la mesure qui le dit :

- **Sonde d'environnement.** Le premier grain était sélectionné sur des cellules qui impriment
  une version, un chemin ou une capacité (`shutil.which`, `platform`, `sys.version`,
  `HAS_* = ...`, `getcwd()`). Leur sortie committée n'est pas une démonstration à lire ; écrire
  une lecture dessus serait du remplissage, que #17040 refuse.
- **Lecture voisine.** Le second avait ses sorties lues par les cellules markdown 15, 25 et 30,
  pour des cellules de code 13, 22 et 28. Une lecture peut suivre une ou deux cellules de code :
  le test « markdown juste après » la manquait. Copilot l'a dit explicitement — « ajouter une
  lecture après ces cellules empilerait deux lectures sur une même sortie, ce que #17040
  interdit » — et a rendu un arbre propre.

Règle corrigée, appliquée au sélecteur du **driver Copilot local** : exclure les sondes
d'environnement, et chercher une cellule markdown dans les **trois** cellules qui suivent, pas
seulement la première.

Deux précisions de portée, pour qu'un lecteur ne prenne pas cette phrase pour un état du code
versionné :

- Le driver qui porte ce sélecteur **n'est pas versionné** : il vit dans le scratch de la lane
  (`.tmp/copilot_grain.py`). Le lieu durable de la règle est le payload que reçoit le worker
  Vibe, `scripts/scheduling/refresh-vibe-queue.py` (`PAYLOAD_DENSITY`, l.269-295 sur `5feb60c7`) —
  qui porte encore la formule antérieure (« la lecture est placee IMMEDIATEMENT apres la cellule
  de code qu'elle explique »), sans l'exclusion des sondes ni la fenêtre de trois cellules. Y
  faire atterrir la règle relève d'une PR de code distincte, hors de cette page.
- Le décompte « 0 grain éligible sur 31 » porte sur la file de travail
  `outputs/vibe/feeder-queue.json` dans son état du 05/12 (31 grains), file reconstruite par
  `scripts/scheduling/refresh-vibe-queue.py` — dont l'en-tête `_comment` (l.1655-1662 sur
  `5feb60c7`) rend les « unités libres mesurees ». La part éligible se remesure en rejouant le
  sélecteur du driver sur une file fraîche.

Conséquence mesurée : **aucun** des 31 grains de la file n'était éligible. La file n'est pas
vide ; c'est le corpus #13410 atteignable qui n'offre plus de grain où la lecture manque *et*
soit légitime. Un grain de ce type coûte 27 à 36 crédits et ne rend rien — l'asymétrie face au
grain juste (24,05 crédits, PR #30009 mergée) est le vrai argument pour resserrer la sélection
avant de tirer.

## Exemple mesuré

Grain docs CoursIA #28542, tiré le 03/12.

| Élément | Valeur |
|---------|--------|
| Cible | issue CoursIA #28542 (grain documentaire) |
| Coût | 24,05 crédits IA |
| PR produite | CoursIA #30009 (MERGED le 03/12 04:30Z) |
| Fichiers | 1 fichier, +61/−1 |
| Tête de branche | `39eab81f` |

## Non couvert

- Lire used/limit/reset du plan en non-interactif : `/usage` est refusé en `-p`, aucune
  commande `usage`.
- Une garde de quota pour le dispatcher (`Get-PremiumUsagePercent` renvoie `-1`).
- Le comportement à l'atteinte du plafond de `--max-ai-credits` : non mesuré.
- La livraison par l'API Git Data (sans checkout) : non utilisée.
- Le verdict des gardes en CI : seul le rejeu local est mesuré.
