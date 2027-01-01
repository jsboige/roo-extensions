# Hook `guard-bash-composite` — refuse les Bash composées `cd`+`rm` (#4243) et `rm <chemin>` en position de commande (#6033), avertit de l'organe redirigé dans `tail`/`head`

**Script :** [`scripts/hooks/guard-bash-composite.js`](../../../scripts/hooks/guard-bash-composite.js)
**Tests :** [`scripts/hooks/tests/guard-bash-composite.test.js`](../../../scripts/hooks/tests/guard-bash-composite.test.js) (221 assertions, exécutées en CI — job static)
**Origine :** issue #4243, priorité user du 18/10 — 2-3 agents gelés/jour par une attente d'approbation silencieuse.

---

## Ce que ça protège

En mode bypass / auto-approve, certaines commandes `Bash` **composées** déclenchent une attente
d'approbation **silencieuse** : l'agent ne sait pas qu'il attend, le cron suivant ne débloque pas,
le user ne le voit qu'en regardant la fenêtre. Incidents mesurés sur ai-01:CoursIA :

| Date (UTC) | Durée | Forme | Effet |
| --- | --- | --- | --- |
| 15/10 07:37→08:40 | ~1 h | `rm -rf <abs> 2>/dev/null; git worktree add … && cd <autre dossier> && …` | cycle coordinateur gelé |
| 17/10 ~14:40 → 18/10 ~06:40 | **~16 h** | `cd <autre worktree> && rm -f ../<fichier>; git status …` | PR réparant `main` rouge non mergée toute la nuit |

**Facteur commun (supposé, non isolé — repro contrôlé en cours)** : un `cd` hors du répertoire de
travail **et** un `rm` sur un chemin dans la **même** commande composée. Les `rm` seuls, `cd` seuls
et chemins absolus seuls n'ont pas bloqué ailleurs dans les mêmes sessions.

## Ce que fait la garde

Le hook **convertit l'attente silencieuse en refus immédiat et actionnable** : exit 2 + message
donnant la réécriture (`git -C <chemin>`, suppression en commande isolée ; pour un worktree, délier
d'abord ses jonctions, vérifier qu'il n'en reste aucune, puis `git worktree remove`, #5964).
L'agent voit le refus dans le tour et corrige ; la lane ne gèle plus.

**Détection (volontairement conservative — deny-wide)** : commande avec séparateur composite
(`&&`, `||`, `;`, `|`, newline) contenant **à la fois** un `cd <cible>` (cible ≠ `.`) et un `rm`
avec un argument non-option. La conjunction seule suffit, sans résolution de cwd : les faux
positifs (`cd sous-dossier && rm x`) coûtent une réécriture ; les faux négatifs d'une détection
plus fine coûtent des lanes gelées. Depuis #6033, le `rm` se lit étape par étape, et le `rm` nu
d'une étape `git` n'est pas `rm` : `cd x && git rm --cached y` passe.

**Fail-open** : payload illisible, outil non-Bash, commande simple → exit 0. Un hook cassé ne coupe
jamais l'outil.

**Rollback** : `BASH_COMPOSITE_GUARD=0` dans l'env désactive la garde (défaut : active).

## Volet 2 — avertissement sans blocage : organe redirigé dans `tail`/`head`

**Accord coordinateur 02/12 (web1, `Refs #4243`) : avertissement seulement, jamais un refus.**

`<organe> | tail -N` rend le code de sortie de `tail`, pas celui de l'organe, et coupe la tête de sa
sortie. Mesuré sur myia-web1 : 4 récidives, dont les 3ᵉ (c.867) et 4ᵉ (c.868), alors que la leçon
était déjà écrite deux fois (dont c.835) — la prose seule a échoué, comme pour `cd`+`rm`.

**Détection (étroite — un avertissement bruyant est un avertissement ignoré)** : un pipeline dont une
étape lance un organe (`python`, `py`, `powershell`, `pwsh`, `node`, `npx`, `npm`, `bash`, `sh`) et
dont une étape **suivante** est `tail` ou `head`. Les séparateurs entre guillemets ne comptent pas.
`git log --oneline | head -5`, `cat f | tail -20` et `head -100 f | python x.py` ne déclenchent rien.

**Mécanisme** : exit 0 inchangé — la commande s'exécute — et le message passe par **stdout en JSON** :

```json
{"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "..."}}
```

Sur un exit 0, stderr est **invisible au modèle** : un hook qui « avertit » sur stderr sans bloquer
reste muet. Quand le refus `cd`+`rm` s'applique, il est rendu seul et prime sur l'avertissement.

**Mesuré sur le harnais 2.1.283 (sonde jetable, 02/12)** : la commande s'exécute (résultat non en
erreur) et le modèle reçoit le texte de l'avertissement, préfixé « PreToolUse:Bash hook additional
context: ».

**Réécriture donnée mot pour mot** : sortie de l'organe dans un fichier, puis lecture du code de
sortie — `<organe> > fichier 2>&1; echo "exit=$?" >> fichier`, puis lire le fichier.

**Déploiement** : aucun changement de settings — même script, même câblage ; un siège reçoit
l'avertissement à son prochain `git pull`. Désactivation : même interrupteur (`BASH_COMPOSITE_GUARD=0`).

## Volet 3 — refus : `rm <chemin>` en position de commande (#6033)

**Décision ai-01 du 31/12 : (a), refuser.** La règle 2 de `shell-composite-discipline.md` dit déjà
« Jamais `rm` dans une commande composée » : la garde l'applique, elle n'ajoute aucune règle. Sans elle,
la règle restait de la prose — la commande rapportée dans #6033 (`rm <worktree>/node_modules && … ;
git worktree remove …`) est passée sans un mot de la garde.

**Détection** : une commande composée dont une étape lance `rm` **sur un chemin**, **en position de
commande** — avec ou sans `cd`. Une étape se lit en trois états : le mot de commande n'est pas encore
atteint ; une enveloppe vient d'être lue ; le mot de commande est atteint (tout ce qui suit est
argument). Le mot de commande se lit après les préfixes `VAR=valeur`, les mots-clés (`if`, `elif`,
`while`, `until`, `coproc`, `then`, `do`, `else`, `time`, `exec`, `!`), une parenthèse ou une accolade
ouvrante, et — derrière une enveloppe de la table (`sudo`, `doas`, `command`, `builtin`, `nohup`,
`env`, `nice`, `xargs`, `timeout`, `watch`, `stdbuf`, `setsid`) — après ses options et leurs
arguments séparés (`sudo -u bob rm`, `nice -n 10 rm`, `xargs -n 1 rm`, `timeout 10 rm`). **Le premier
mot qui n'est ni `rm` ni une enveloppe est la commande : un `rm` qui suit est un argument**
(`sudo echo rm -f x`, `xargs echo rm -f x` passent). Chaque corps de substitution de commande (`$(…)`,
accents graves, `<(…)`, `>(…)`) est lu comme une étape à part entière, où qu'il se trouve
(`echo $(rm -f x)`), et **le texte donné à `eval` est du shell, relu comme tel** : `eval "rm -f x"` est
refusé, `eval "echo rm"` passe. Un chemin est un argument qui n'est ni une option ni la cible d'une redirection ;
après `--`, tout est chemin. Le refus est un exit 2 qui donne la réécriture : la suppression seule, en
commande isolée, sur des fichiers nommés ; pour un worktree, délier d'abord les jonctions.

**Passe** (exit 0) : un texte entre guillemets (`bash -c "rm …"`, `docker exec … bash -c "rm …"` — sauf celui
que `eval` relit), le corps
d'un here-document (`<<EOF`, `<<-EOF`, délimiteur quoté ou nu — sauf ses substitutions quand le
délimiteur est nu), un commentaire, `git rm` et `git -C x rm`,
un `rm` sans chemin (`find … | xargs rm -f` — sauf sous `xargs`, où les opérandes viennent de l'entrée
standard), un `rm` argument d'une commande sous enveloppe
(`sudo echo rm -f x`), une commande simple (`rm -f x` seule).

**Refusées désormais, assumé** — trois formes que la suite assertait comme passantes avant #6033 :
`rm -f out.js; git status --short` et `cd . && rm -f out.js` (les deux nommées par la décision), et
`ls ../cd-folder && rm -f x` (le `cd` n'y est qu'un segment de chemin ; le `rm` est en position de commande).

**Le volet 1 reste lu sur le texte brut.** La cause de l'attente silencieuse n'est pas isolée (#4243) :
dès que la commande fait un `cd`, un `rm` entre guillemets ou dans un here-document est refusé aussi.
C'est le seul cas où « un texte entre guillemets passe » ne tient pas. Trois mots ne sont pas un `rm`
lancé : `git rm`, le motif d'une recherche — `cd x && grep -nE 'rm -rf|trap' fichier` passe
(revue de #6037, section ci-dessous) — et la valeur d'une option de recherche (`grep -f rm f` : `rm`
y est le fichier des motifs ; `git log --grep 'rm -rf y'` : `rm` y est le motif cherché), revue du
01/01 (section ci-dessous).

**Limites assumées** (mesurées : sonde à 163 formes, ancienne et nouvelle garde lancées sur chacune) :
un `rm` lancé par un fichier de script (`bash run.sh`), `find … -exec rm {} +`, un `rm` derrière `ssh`,
`docker exec c rm` sans `bash -c`, `npm exec -- rm`, un `rm` dans une branche de `case`, le reste d'une
étape après un guillemet non fermé, `cmd & rm x` (un `&` seul n'est pas un séparateur composé), une
commande derrière une variable (`${RM} -f x`, `eval "$CMD"`, `eval "$(…)"`), une enveloppe hors de la
table (`strace rm`),
`/usr/bin/time -f %e rm` (le mot-clé `time` lu par son chemin n'est pas reconnu), `exec -a nom rm`
(l'argument de l'option n'est pas lu), une option longue à argument
séparé (`sudo --user bob rm` ; la forme `--user=bob`, elle, est lue), un amalgame d'options courtes
(`sudo -nu bob rm`). La décision lit `rm <path>` : un `rm` sans chemin passe — sauf sous `xargs`, où
les opérandes viennent de l'entrée standard (revue du 01/01). Depuis la revue du 01/01 02:03Z : une
substitution écrite sur plusieurs lignes dans le corps d'un here-document à délimiteur nu n'est pas
vue ; `ls | xargs sudo rm` passe ; un `rm` sous `xargs` hors commande composée n'est pas refusé.

**Revue indépendante du 31/12** (sous-agent Haiku ; 58 formes à lui, rejouées par ma lane sur les deux
versions ; verdict « FIX FIRST ») : la première
version du volet 3 refusait à tort `sudo echo rm -f x` et `xargs echo rm -f x` — sous une enveloppe,
tout mot autre que `rm` y laissait l'état « enveloppe » — et laissait passer `timeout 10 rm`, `eval rm`,
`setsid`, `stdbuf`, `watch`, `coproc`, `time -p rm`, `r\m`, `echo $(rm -f x)`, les accents graves et
`<(rm -f x)`. Les deux défauts avaient la même racine, corrigée dans le lecteur ; chacune de ces formes
est une assertion de la suite. Une de ses conclusions n'est pas reprise : `RM -f x` n'est pas un faux
positif — sous Git Bash, `type RM` rend `/usr/bin/RM` (mesuré sur le siège po-2024).

**Deuxième passe du même relecteur** (179 formes à lui au total, verdict « FIX FIRST » sur un seul
point) : `eval "rm -f x"; git status` passait — le texte entre guillemets était lu comme un seul mot,
alors qu'`eval` le relance comme du shell. Corrigé dans le lecteur (cf. « Détection »), 14 assertions de
plus. Deux de ses remarques ne sont pas reprises, mesuré : `r\m` est bien une assertion de la suite
(« rm ecrit r\m »), et `xargs -d '\n' rm -f` passe parce que ce `rm` n'a pas de chemin — le relecteur a
révisé cette attente lui-même. Ses 67 formes bénignes passent toutes.

**Rejeu de #6033** (`rm <worktree>/node_modules && … ; git worktree remove …`), les deux gardes lancées
sur le même payload : ancienne exit 0, nouvelle exit 2.

**Coût** (mesure d'ai-01 sur les transcripts de son siège, décision #6033 — rapportée, non remesurée
ici) : 16 à 40 réécritures par jour pour l'ensemble des lanes d'un siège, environ 0,2 % des commandes Bash.

**Déploiement** : aucun changement de settings — même script, même câblage ; un siège reçoit le refus à
son prochain `git pull`. Rollback inchangé : `BASH_COMPOSITE_GUARD=0`.

## Revue de #6037 — deux faux refus corrigés (#6033)

**Origine** : la revue d'ai-01 sur #6037 (APPROVED, 31/12 20:03Z) a rejoué les deux versions de la garde
sur toutes les commandes Bash de son siège — 12 962 conversations, 1 315 386 commandes distinctes
(*mesure d'ai-01, rapportée, non remesurée ici*) : 65 commandes passent au refus par le volet `cd` + `rm`,
dont la plupart cherchent le texte `rm` au lieu de le lancer. Deux lectures ont été corrigées dans le
lecteur ; chacune ne couvre que son cas.

**1. Le motif d'une recherche n'est pas une commande** (volet 1). `grep`, `egrep`, `fgrep`, `rg` et
`git grep` ne lancent pas leur premier opérande : elles le cherchent. `cd x && grep -nE 'rm -rf|trap' fichier`
était refusée — l'ancien découpage s'arrêtait au `|` du motif, le nouveau lit l'étape entière et y voyait
un `rm`. **Seul le motif est couvert** : le premier opérande (hors options et redirections), ou l'argument de
`-e` (`grep -e 'rm -rf' fichier`) ; lu aussi derrière une enveloppe de la table (`sudo grep -n 'rm -rf' fichier`).
Un opérande **suivant** nommé `rm` reste lu comme avant : `cd x && grep -n motif rm fichier` est refusé.

Les options de `git` à valeur séparée (`-C <chemin>`, `-c <name>=<valeur>`, `--namespace <nom>`…) ne sont
pas une sous-commande : `cd x && git -C repo grep -n 'rm -rf' -- path` passe, comme sa forme
`--git-dir=<chemin>` et sa forme sous enveloppe (`sudo git -C repo grep …`). Ces quatre formes étaient
refusées par la garde de #6037.

Dans une étape `git`, le mot `rm` reste couvert par la règle « `git rm` n'est pas `rm` » : un opérande de
recherche nommé `rm` y passe (`cd x && git -C repo grep -n motif rm fichier`) — aucun `rm` n'y est exécuté.
Le même opérande après un `grep` nu reste refusé : le volet 1 est deny-wide.

**2. Un here-document ouvert dans `"$( … "` est un here-document** (volet 3). Dans
`git commit -m "$(cat <<'EOF' … EOF)"`, un guillemet du message (`The log said "done; rm -f y"`) fermait
celui de `-m` ; le corps n'était plus reconnu comme un here-document et `; rm -f y` était lu comme une
commande. Le corps est le message, pas une commande. Un `rm` **après** le commit reste refusé :
`git commit -m "$(cat <<'EOF' … EOF)" && rm -f out.js`.

**Limites de cette correction** : elle lève le **volet 3** seulement. Avec un `cd` dans la même commande,
le volet 1 lit encore le texte brut et refuse (`cd x && git commit -m "$(cat <<'EOF' … EOF)"` reste
refusé) ; un here-document ouvert entre accents graves passait déjà.

**Assertions** : 160 (146 + 14 — 10 formes passantes, 2 refusées, 2 refus du volet 1). Mesuré sur
po-2024, la garde de #6037 et la garde modifiée lancées sur les mêmes commandes : les 146 assertions
d'avant restent vertes ; 9 des 10 formes passantes étaient refusées (exit 2) et passent (exit 0) ; la
dixième — l'opérande `rm` d'une recherche `git` — passait déjà.

## Revue du 31/12 sur #6047 — cinq trous, neuf défauts cachés (#6033)

**Origine** : la revue d'ai-01 sur #6047 (APPROVED, 31/12) a rejoué la garde sur ses 1 315 386
commandes distinctes et a trouvé cinq formes qui **passe** alors qu'elles ne doivent pas, puis a
injecté quinze défauts dans le code de #6047 : cinq vus, **neuf passés inaperçus** (« une ligne de
test par défaut suffirait »). Les cinq trous et les neuf défauts sont repris ici ; chaque défaut a
désormais sa contre-épreuve.

### Les cinq trous

| # | Forme | Ce qui se passait | Correction |
| --- | --- | --- | --- |
| 1 | `cat <<<EOF` puis `rm -rf y` | le here-string (`<<<mot`) lu comme `<<` ouvrait un here-document : la suite était du corps | le here-string est une **chaîne** : le mot qui suit `<<<` n'est pas un corps |
| 1b | `echo "$(cat <<<EOF` … `)"; rm -rf y` | idem, dans une substitution | idem |
| 2 | `git commit -m "$(cat <<'EOF' … EOF` puis `rm -rf y` | le **marqueur de fin** d'un here-document avalait la commande qui le suit | le marqueur de fin reste dans le texte relu : le here-document se ferme où il doit se fermer |
| 3 | `grep $'a\'' f && rm -rf y` | la chaîne ANSI-C (`$'…'`) n'était pas connue : le guillemet échappé ne la ferme pas, le `rm` passait | `$'…'` est une donnée, connue partout où une chaîne est lue |
| 4 | `grep -A 3 'rm -rf'`, `rg -g '*.sh' 'rm -rf'`, `git grep -A 3 'rm -rf'` | la **valeur d'une option** était prise pour le motif | tables d'options par outil (GNU grep 3.0, ripgrep 14, git 2.51 — vérifiées sur les binaires du siège) ; seules les options à argument **obligatoire** y sont |
| 5 | `config-view.py --cle=dossier/VALEUR.js` | le token était coupé au `/` **avant** le contrôle du nom : `valeur.js` était publié | chaque **segment** du chemin doit être un nom plat ; le mot qui suit une option longue en est l'argument (`--cle VALEUR.js`) |

Le trou 5 porte aussi sur le docstring du module : `[\w.-]+` y était écrit dans une chaîne **non
brute** — `SyntaxWarning` sur Python 3.12 et suivants. La suite le vérifie (compilation sous
`warnings.simplefilter("always")`).

### Les neuf défauts et leur contre-épreuve

Chaque défaut est réinjecté dans une **copie** de la garde ; la suite est relancée sur cette copie et
doit rougir sur la ligne qui le contre-épreuve (preuve reproductible : `scripts/hooks/tests/` + le
tableau de mutation joint à la PR).

| Défaut injecté | Ligne qui rougit |
| --- | --- |
| `fgrep` retiré de la table des recherches | *motif de fgrep* |
| option `git -c` retirée des options à valeur | *motif de git -c grep* |
| option `git --git-dir` retirée | *motif de git --git-dir grep* |
| motif coupé à un mot | *motif de grep sur plusieurs mots* |
| option `-e` illisible | *motif de grep -e sur plusieurs mots* |
| toute sous-commande `git` prise pour une recherche | *une sous-commande git n'est pas une recherche (opérande nu)* |
| un `$(` échappé compté comme ouvert | *un `$(` échappé n'ouvre pas de substitution* |
| un `$(` **fermé** compté comme ouvert | *un `$(` fermé n'ouvre pas de substitution (guillemet ouvert)* |
| échappements ignorés dans `quotedEnd` | *motif de grep avec un échappement* |

Huit défauts sur neuf ne rougissent qu'une ligne ; le quatrième (motif coupé à un mot) en rougit
deux — les deux cas reposent sur la même lecture (le motif occupe plusieurs mots).

**Assertions** : 191 (160 + 31 — 12 formes refusées, 19 formes passantes : les contre-épreuves
de la revue du 31/12). Mesuré sur po-2024 : la suite d'avant reste verte, les 31 formes nouvelles
ont le verdict attendu. La revue du 01/01 porte la suite à 210 (les 19 formes nouvelles : cinq
faux refus, trois détections ratées, et leurs contre-épreuves).

### Une limite assumée

Le cas « un `$(` fermé compté comme ouvert » est contre-épréuvé par une forme où le `rm` est, dans
le shell réel, du **corps** de here-document : la garde refuse large (le `rm` est un mot du texte
brut), le mutant passe. C'est le sens voulu : la garde refuse, elle ne devine pas le shell.

## Revue du 01/01 sur rx#6055 — cinq faux refus, trois détections ratées (#6033)

**Origine** : la revue d'ai-01 sur rx#6055 (APPROUVÉE, 01/01) a rejoué la garde sur les six points
que son correctif laissait en l'état. Aucun ne bloque ; trois comptent le plus : la condition
inversée de `quotedEnd()`, le guillemet fermant relu comme ouvrant dans `closingParen()`, et
`grep -f rm f` refusé à tort. Le verdict porte aussi sur la mesure de la flotte (1 318 591 commandes
réelles : 0 refusée→acceptée, 5 acceptée→refusée, toutes de vrais `rm -f`).

**Cinq faux refus corrigés** — des formes où aucun `rm` n'est lancé et que la garde refusait :

| # | Forme | Ce qui se passait | Correction |
| --- | --- | --- | --- |
| 1 | `true; x=$$'a\'; rm -rf y` | `$$'` était lu comme une chaîne ANSI-C : `$$` est le PID, le guillemet qui suit est ordinaire | parité des `$` : une chaîne ANSI-C commence quand le nombre de `$` qui **précèdent** le guillemet est **pair** (`$'a'`, `$$$'a'`) |
| 2 | `grep $'a\' rm -rf y' f` | la condition ANSI-C de `quotedEnd()` était **inversée** : sa branche ne s'exécutait jamais, la chaîne ANSI-C était relue comme une chaîne ordinaire | condition remise dans le bon sens |
| 3 | `$(cat "f") rm -rf y` | `closingParen()` relisait le guillemet **fermant** comme un guillemet ouvrant : la substitution avala la suite du texte, et le `rm` qui suivait passait | le guillemet fermant est consommé |
| 4 | `grep -f rm f`, `rg -g rm f` | la **valeur d'une option** n'était pas une donnée : `rm` y est un nom de fichier, pas une commande | la valeur d'une option à argument séparé est une donnée ; les options courtes collées sont lues comme bash les lit (`-nA` = `-n -A` ; `-A3` = valeur attachée) |
| 5 | `git log --grep 'rm -rf y'` | le motif de `git log` n'était pas couvert : il est **cherché** dans les messages, pas lancé | `git log --grep <motif>` est un motif |

**Trois détections ratées corrigées** — des suppressions **réelles** que la garde laissait passer :

| # | Forme | Ce qui passait | Correction |
| --- | --- | --- | --- |
| 6a | `cat liste \| xargs rm` | les opérandes du `rm` viennent de l'**entrée standard** : la liste est supprimée, sans qu'aucun chemin soit écrit | sous `xargs`, un `rm` est toujours un `rm` qui supprime |
| 6b | `x="$(rm -rf y)"` | le corps d'une substitution est un shell : le `rm` part de la substitution, même sans séparateur | le `rm` **dans** le corps d'une substitution est refusé, même sans séparateur (voir la revue du 01/01 02:03Z, plus bas : hors substitution, une substitution ne fait plus une commande « composée ») |
| 6c | `cat <<EOF` + `$(rm -rf y)` | le corps d'un here-document à délimiteur **nu** est développé par bash : la substitution qu'il porte est lancée | le corps à délimiteur nu est relu (ses substitutions) ; à délimiteur quoté, il reste littéral |

**Limite qui reste** (assumée, pas un oubli) : un `rm` dans un **texte** passé à un shell
(`bash -c "rm -f x"`, `docker exec c bash -c "rm …"`) ou lancé par un **fichier de script**
(`bash run.sh`) n'est pas vu. C'est le contrat « un texte entre guillemets n'est pas une commande » ;
le retour de `bash -c "$(cat <<'EOF' … EOF)"` relève de cette limite, pas d'un trou.

**Contre-épreuve** : chaque correction est **reinjectée** comme un défaut dans une copie du hook, et
la ligne de test qui la couvre doit rougir — 9/9 défauts vus (les cinq faux refus, les trois
détections, et la lecture clusterisée des options). La suite passe de 191 à 210 assertions.

## Revue du 01/01 02:03Z sur rx#6059 — où est le `rm`, et `<<\EOF` (#6033)

**Origine** : la revue d'ai-01 sur rx#6059 (CHANGES_REQUESTED, 01/01 02:03Z) rejoue la garde sur
**1 319 540 commandes réelles** de son siège : 0 refus perdu, **6 refus nouveaux** — 3 justes
(`… | xargs rm`) et 3 à tort. Les deux changements de comportement de la passe précédente
(`xargs`, here-document à délimiteur nu) sont **acceptés** ; deux points sont demandés.

**Point I — où est le `rm` ?** Une substitution ne fait plus une commande « composée » : un `rm`
**isolé** dont le chemin porte une substitution n'est plus refusé.

| Forme | Avant | Après |
| --- | --- | --- |
| `rm -f "$(pwd)/a.txt"` | refusée à tort | **passe** — `rm` isolé, chemin nommé : c'est la forme que la règle demande |
| `rm -r "$(cygpath -u "$TEMP")/dossier"` | refusée à tort | **passe** — idem |
| `rm -f `pwd`/a.txt` | refusée à tort | **passe** — idem (accents graves) |
| `rm -f "$(rm y)"` | — | **refusée** — le `rm` est *dans* la substitution : c'est elle qui le lance |
| `$(cat "f") rm -rf y && git status` | refusée | **refusée** — le `rm` est hors substitution, dans une commande composée |
| `$(cat "f") rm -rf y` (sans séparateur) | refusée | **passe** — arbitrage d'ai-01 : « les deux verdicts me vont ; l'important est qu'il reste refusé avec `&& git status` » |

La règle qui décide : le `rm` **dans** le corps d'une substitution → refus, même sans séparateur ;
le `rm` **hors** substitution → refus seulement si la commande est composée.

**Point J — `<<\EOF` est un délimiteur quoté.** L'antislash protège le délimiteur comme `<<'EOF'` :
le corps du here-document est **littéral**. Correction : le corps n'est pas relu.

**Limites qui restent** (assumées, sans correctif demandé par la revue) : une substitution écrite sur
plusieurs lignes dans le corps d'un here-document à délimiteur nu (`$(` puis `rm -rf y` puis `)`) n'est
pas vue ; `ls | xargs sudo rm` passe (`sudo` n'est pas dans la table des enveloppes de `xargs`) ; un
`rm` sous `xargs` **hors** commande composée n'est pas refusé (comme sur `main` : le volet 3 ne vise
que les commandes composées).

**Contre-épreuve** : les deux corrections sont **reinjectées** comme des défauts dans une copie du
hook, et les lignes de test qui les couvrent doivent rougir — **3/3** mutations vues. La suite passe
de 210 à **221 assertions** (les 12 formes nouvelles : 5 refusées, 7 passantes).

## Câblage

```text
settings harness (~/.claude/settings.json — JAMAIS dans le repo)
  hooks.PreToolUse :
    matcher : "Bash"
    command : node <repo>/scripts/hooks/guard-bash-composite.js
```

Déploiement par siège : le hook vit dans le repo ; l'entrée `hooks` du settings machine se pose à
la main (ou par le script de déploiement du siège) au même titre que `guard-pdf-read` / `log-tool-start`.

## Ligne CLAUDE.md associée (parade immédiate)

La prose réduit la fréquence mais a déjà échoué seule (règle en mémoire locale enfreinte le 17/10
en pleine passe) — elle est déployée **en plus** du hook, pas à sa place : section « Tool Discipline »
du global (`.claude/configs/user-global-claude.md`), ligne « Bash sans attente d'approbation ».

## Reste ouvert sur #4243

- **Repro contrôlée** (point 1 de l'issue) : session jetable en bypass, formes candidates isolées
  une à une — en cours, résultats à verser sur l'issue.
- **Détecteur web1** (volet transcripts, point 3) : session en attente > N minutes — porté par web1.
- Déploiement flotte de la parade : claudish (harmonisation `settings.json`).
