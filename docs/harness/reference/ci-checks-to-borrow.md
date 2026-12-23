# Sept verts qui ne prouvaient rien — contrôles de CI à emprunter

Cette fiche s'adresse aux agents d'un **autre dépôt** de la flotte. Elle décrit sept cas où une CI, un
script ou un lanceur affichait un succès alors que rien n'avait été vérifié. Chaque cas a été mesuré dans
roo-extensions ou dans son sous-module en décembre 2026, et porte un contrôle à lancer chez vous.

**Comment s'en servir.** Lancer d'abord les sept contrôles « À lancer chez vous », en lecture seule. Ne
reprendre une règle que si le contrôle trouve quelque chose, et l'adapter à vos outils. Lire « Ne
s'applique pas » avant d'ajouter un garde : un garde posé sans le défaut en face est du bruit.

**Vocabulaire.** `rx#` désigne une issue ou une PR de `jsboige/roo-extensions`, `ms#` de
`jsboige/jsboige-mcp-servers`. Un *témoin négatif* est un défaut introduit exprès pour vérifier que le
garde devient rouge ; il est retiré ensuite.

| # | Le vert | Ce qu'il cachait |
|---|---|---|
| 1 | La suite passe | des tests sautés sur ce système et lancés sur aucun autre |
| 2 | Tous les tests listés passent | des fichiers de test absents de la liste |
| 3 | Le script de validation dit PASS | un arbre rouge, mal lu dans le texte de la sortie |
| 4 | Le lanceur écrit SUCCESS | un processus enfant mort, ou un rapport jamais publié |
| 5 | La PR est `clean` | aucun contrôle n'a tourné |
| 6 | L'essai à blanc n'a rien signalé | il avait fait le travail pour de bon |
| 7 | Deux PR sont vertes | leur réunion est rouge |

## 1. Un test sauté partout compte comme un vert

- **Symptôme.** Une suite réservée à Windows est découverte par un job Ubuntu, qui la saute. Le job
  affiche « Failed: 0 ».
- **Preuve.** rx#5464 : 22 tests d'une suite ne tournaient dans aucun job (corrigé par rx#5474). Le même
  recoupement fait sur toute la CI le 23/12 en a trouvé 30 de plus : 211 tests sautés sous Ubuntu, dont
  184 repris par un autre job (rx#5661). Essayé ensuite chez claudish, le même contrôle y a trouvé deux
  groupes de tests réservés à Windows qu'aucun job ne lance (claudish#1918).
- **Règle testable.** Tout test sauté dans un job est exécuté dans un autre, ou déclaré avec sa raison.
- **À lancer chez vous.** Lister les totaux sautés, puis chercher où ces tests tournent :

  ```bash
  gh run view <run> -R <owner>/<repo> --log | sed 's/\x1b\[[0-9;]*m//g' \
    | grep -aE 'Skipped: [1-9]|Tests +.*[0-9] skipped|passed, [0-9]+ skipped'
  ```
- **Ne s'applique pas** à un test qui exige une ressource absente de toute CI (carte graphique, service
  privé) : le déclarer, avec sa raison, et dire où il est lancé à la main.

## 2. Une liste de tests tenue à la main oublie des fichiers

- **Symptôme.** Le workflow nomme les fichiers de test un par un. Un fichier ajouté sans toucher la liste
  n'est jamais lancé, et deux PR qui l'allongent entrent en conflit.
- **Preuve.** rx#5648 : 145 fichiers listés, 153 sur le disque. Quatre des huit absents étaient de vrais
  tests unitaires (41 tests), verts mais jamais lancés (corrigé par ms#2354).
- **Règle testable.** L'outil de test découvre les fichiers ; on ne nomme que les **exclusions**, une
  raison par ligne. Un garde refuse le retour d'une liste.
- **À lancer chez vous** (exemple pour pytest) :

  ```bash
  comm -13 <(grep -ohE 'test_[a-z0-9_]+\.py' .github/workflows/*.yml | sort -u) \
           <(git ls-files | grep -oE 'test_[a-z0-9_]+\.py$' | sort -u)
  ```
  Si le workflow ne nomme aucun fichier, la commande rend tous les tests : ce n'est pas un défaut.
- **Ne s'applique pas** si la liste sert à répartir les tests entre plusieurs jobs. Il faut alors
  vérifier que la réunion des listes couvre le disque.

## 3. Un verdict lu dans du texte se trompe de ligne

- **Symptôme.** Un script de validation cherche « passed » ou « failed » dans la sortie d'un outil. La
  sortie est colorée, ou une autre ligne contient le même mot.
- **Preuve.** rx#5103 : le garde obligatoire avant un push rendait « Safe to push » sur un arbre rouge. Le
  motif manquait la ligne de résumé, colorée, et retenait la ligne de durée (corrigé par rx#5379).
- **Règle testable.** Le code de sortie décide d'abord. S'il faut lire le texte : retirer les codes de
  couleur, ancrer le motif en début de ligne, et traiter « aucune ligne trouvée » comme un échec. Le test
  donne au script une **vraie sortie rouge**, enregistrée telle quelle.
- **À lancer chez vous.** Casser un test exprès, puis lancer votre script de validation. Il doit échouer.
- **Ne s'applique pas** si le script rend directement le code de sortie de l'outil, sans tube entre les
  deux : `outil | tail` rend le code de `tail`.

## 4. Un lanceur annonce le succès de son enfant sans le lire

- **Symptôme.** Une tâche planifiée finit par `SUCCESS` et code 0, quel que soit le sort du processus
  qu'elle a lancé.
- **Preuve.** rx#5492 : la fin normale du lanceur ne lisait pas le code de l'enfant. Une coupure réseau a
  été annoncée comme un audit réussi, sans aucun rapport publié (corrigé par rx#5499).
- **Règle testable.** Le succès exige deux preuves : le code de l'enfant vaut 0, **et** l'objet attendu
  existe (rapport relu, fichier écrit). Un appel d'outil prouve une tentative, pas une livraison.
- **À lancer chez vous.** Remplacer l'enfant par un programme qui sort avec le code 5. Le lanceur doit
  sortir avec un code non nul. Sous PowerShell 5.1, après `Start-Process -PassThru`, lire `.Handle` tout
  de suite : sinon `ExitCode` peut rester vide.
- **Ne s'applique pas** à un lanceur qui rend la main volontairement avant la fin : il annonce alors
  « lancé », jamais « réussi ».

## 5. « Aucun contrôle requis » se lit comme « vérifié »

- **Symptôme.** Une PR dont la base n'est pas `main` n'a aucun contrôle, et GitHub l'affiche `clean`.
- **Preuve.** rx#5579 : quatre contrôles, dont la recherche de secrets, filtraient sur la base `main`. Une
  PR empilée sur une autre n'en a déclenché aucun (corrigé par rx#5582). Le correctif a révélé un second
  défaut : deux contrôles lisaient aussi les commits de la PR parente (rx#5587, corrigé par rx#5596).
- **Règle testable.** Avant une fusion, chaque contrôle attendu est **présent** et réussi. Un contrôle
  absent bloque comme un contrôle rouge.
- **À lancer chez vous.** Une PR qui a bien moins de contrôles que les autres PR **de même base** est
  suspecte. Le nombre attendu dépend de la base : chez claudish, 14 vers `main` et 20 vers une branche de
  version. Une base qui n'a qu'une PR, le cas d'une PR empilée, se compare à `main` :

  ```bash
  gh pr list -R <owner>/<repo> --state open --limit 100 --json number,baseRefName,statusCheckRollup \
    --jq '.[]|"\(.statusCheckRollup|length) #\(.number) base=\(.baseRefName)"' | sort -n
  ```
- **Ne s'applique pas** aux contrôles qu'un filtre de chemins écarte à dessein. Les nommer dans la règle
  de fusion.

## 6. Un essai à blanc qui écrit

- **Symptôme.** Un script accepte `-DryRun`, mais ne lit l'option qu'à une étape sur quatre.
- **Preuve.** rx#5452 : l'essai à blanc a supprimé le dossier de build, lancé `npm`, puis publié une
  nouvelle version que les serveurs du poste ont chargée (corrigé par rx#5455).
- **Règle testable.** Le test lance le **vrai** script, dans un dossier jetable qui contient un fichier
  témoin, avec de faux outils en tête du `PATH` qui notent chaque appel. Après l'essai : témoin intact,
  zéro appel noté.
- **À lancer chez vous.** Dans un clone jetable, comparer `git status --porcelain --ignored` avant et
  après l'essai à blanc. Cette commande ne voit pas les écritures hors du dépôt.
- **Ne s'applique pas** aux lectures réseau nécessaires à l'aperçu, si l'aide du script les annonce.

## 7. Deux PR vertes, une réunion rouge

- **Symptôme.** Des PR approuvées attendent leur tour. Chacune est verte sur une base ancienne. `main`
  devient rouge après la deuxième fusion, sans conflit.
- **Preuve.** rx#5610 et rx#5613 ajoutaient chacune environ 250 octets à des fichiers qui partagent un
  budget de 35 800 : vertes seules, 36 045 ensemble. Vu avant la fusion, réduit dans rx#5613.
- **Règle testable.** Quand plusieurs PR attendent, faire tourner la CI sur leur réunion **avant** la
  première fusion.
- **À lancer chez vous.** Dans une copie de travail jetable : partir de `origin/main`, fusionner les PR
  dans l'ordre prévu, pousser une branche `ci/union-<date>`, ouvrir une PR **brouillon** intitulée « ne
  pas fusionner », lire la CI, puis fermer la PR et supprimer la branche. Un rouge qui existe déjà sur
  `main` seul n'accuse aucune PR.
- **Ne s'applique pas** si le dépôt a une file de fusion GitHub (*merge queue*) : elle fait ce travail.

## Après l'essai

Le propriétaire de la fiche est `myia-ai-01:roo-extensions`, dans le cadre de l'Epic rx#5480. Un retour
utile tient en trois lignes sur l'Epic : quels contrôles ont été lancés, ce qu'ils ont trouvé, quelle
règle ne convient pas à votre dépôt et pourquoi. Une leçon de votre dépôt peut s'ajouter ici, au même
format, avec sa preuve.

**Détail et autres leçons :** [un test vert qui n'exerce rien](field-lessons-review-tests.md) ·
[GitHub, gh et la CI](field-lessons-github-ci.md) ·
[mesurer et prouver](field-lessons-measurement.md).
