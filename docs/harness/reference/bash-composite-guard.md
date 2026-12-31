# Hook `guard-bash-composite` — refuse les Bash composées `cd`+`rm` (#4243) et `rm <chemin>` en position de commande (#6033), avertit de l'organe redirigé dans `tail`/`head`

**Script :** [`scripts/hooks/guard-bash-composite.js`](../../../scripts/hooks/guard-bash-composite.js)
**Tests :** [`scripts/hooks/tests/guard-bash-composite.test.js`](../../../scripts/hooks/tests/guard-bash-composite.test.js) (146 assertions, exécutées en CI — job static)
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
d'un here-document (`<<EOF`, `<<-EOF`, délimiteur quoté ou nu), un commentaire, `git rm` et `git -C x rm`,
un `rm` sans chemin (`find … | xargs rm -f`), un `rm` argument d'une commande sous enveloppe
(`sudo echo rm -f x`), une commande simple (`rm -f x` seule).

**Refusées désormais, assumé** — trois formes que la suite assertait comme passantes avant #6033 :
`rm -f out.js; git status --short` et `cd . && rm -f out.js` (les deux nommées par la décision), et
`ls ../cd-folder && rm -f x` (le `cd` n'y est qu'un segment de chemin ; le `rm` est en position de commande).

**Le volet 1 reste lu sur le texte brut.** La cause de l'attente silencieuse n'est pas isolée (#4243) :
dès que la commande fait un `cd`, un `rm` entre guillemets ou dans un here-document est refusé aussi.
C'est le seul cas où « un texte entre guillemets passe » ne tient pas.

**Limites assumées** (mesurées : sonde à 163 formes, ancienne et nouvelle garde lancées sur chacune) :
un `rm` lancé par un fichier de script (`bash run.sh`), `find … -exec rm {} +`, un `rm` derrière `ssh`,
`docker exec c rm` sans `bash -c`, `npm exec -- rm`, un `rm` dans une branche de `case`, le reste d'une
étape après un guillemet non fermé, `cmd & rm x` (un `&` seul n'est pas un séparateur composé), une
commande derrière une variable (`${RM} -f x`, `eval "$CMD"`, `eval "$(…)"`), une enveloppe hors de la
table (`strace rm`),
`/usr/bin/time -f %e rm` (le mot-clé `time` lu par son chemin n'est pas reconnu), `exec -a nom rm`
(l'argument de l'option n'est pas lu), une option longue à argument
séparé (`sudo --user bob rm` ; la forme `--user=bob`, elle, est lue), un amalgame d'options courtes
(`sudo -nu bob rm`), une substitution dans le corps d'un here-document à délimiteur nu (le corps passe,
par la décision). La décision lit `rm <path>` : un `rm` sans chemin passe.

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
