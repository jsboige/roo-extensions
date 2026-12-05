# Archivage des transcripts Claude Code

**Créé :** 2026-08-28 · **Origine :** perte de données mesurée sur myia-ai-01

---

## Le défaut qui a motivé ce dispositif

Claude Code purge lui-même ses transcripts. En l'absence d'une clé `cleanupPeriodDays`
explicite dans `~/.claude/settings.json`, il supprime **tout ce qui dépasse 30 jours**, au
démarrage de chaque session, sans journal ni avertissement.

Mesure ai-01 du 2026-08-28 :

| | |
|---|---|
| `cleanupPeriodDays` | **absent** → défaut 30 j |
| JSONL le plus ancien survivant | **2026-07-29** (soit exactement 30 j) |
| Répertoires de projets vides | **387 sur 484** |
| Récupéré depuis les clichés VSS | 31 fichiers, 13,8 Mo, 26→29 juillet |

Les 31 fichiers récupérés ont été **remis en place** sous `~/.claude/projects` (dates de
modification d'origine rétablies) plutôt qu'archivés à part : ils sont ainsi couverts par
chaque passage suivant, et non par un geste unique que personne ne rejouerait.


**Et l'archivage existant ne couvrait pas ces fichiers.** `task-archive/` sur GDrive contient
**7 648 archives, 100 % `source: roo`, zéro Claude Code** (vérifié trois fois : `préfixe_claude=0`
par machine, `find -iname '*claude*'` = 0, 24 fichiers échantillonnés). L'index Qdrant conserve
des *chunks* interrogeables, pas les originaux.

Autrement dit : on archivait intégralement Roo, pas du tout Claude, et **rien ne l'a jamais
signalé**. C'est le défaut de fond documenté par l'Épic #3293.

## Ce que fait le script

[`scripts/backup/backup-claude-transcripts.ps1`](../../../scripts/backup/backup-claude-transcripts.ps1)

1. **Répare la rétention.** Si `cleanupPeriodDays` est absent ou `< 3650`, il est réécrit à
   `36500` (backup horodaté du fichier avant modification). C'est la garde qui manquait : la
   purge ne peut plus reprendre en silence.
2. **Archive le delta.** Les transcripts nouveaux ou modifiés depuis le dernier passage sont
   compressés dans `transcripts-<machine>-<horodatage>.7z`, vérifiés par `7z t`, puis copiés
   vers `G:\Mon Drive\Backups-Cloud\claude-transcripts\<machine>\` (défaut ; un montage
   anglophone s'appelle `G:\My Drive\…` — passer `-GDriveDir`, sinon `shippedOffsite: false`
   et la purge reste éteinte).
3. **Écrit un manifeste** local et distant : machine, rétention effective, nombre de transcripts
   suivis, date du plus ancien et du plus récent, dernière archive, si l'envoi distant a
   réussi, et l'état de la purge (`purge`).

### Purge gardée — `-PurgeDays` (#5084, décision user du 03/12/2026)

Par défaut (`-PurgeDays 0`), la purge de Claude Code reste **éteinte** (`cleanupPeriodDays`
36500) : c'est le comportement historique. Avec `-PurgeDays N`, elle tourne à N jours, mais
**uniquement derrière une preuve de couverture** :

1. chaque passage commence par la **suspendre** (`cleanupPeriodDays` N → 36500, journal
   `SUSPEND purge for this run`) ;
2. il ne la **réarme** à N qu'en fin de passage, et seulement si tout le delta a été archivé,
   vérifié par `7z t` **et** expédié hors-site (journal `ARM purge`). `state.json` atteste alors
   que la version courante de chaque transcript est dans une archive vérifiée et expédiée. Les
   seuls fichiers non couverts sont ceux modifiés pendant le passage, donc récents, donc hors
   d'atteinte de la purge ;
3. tout échec laisse la purge **éteinte** : 7z en échec (sortie 3), hors-site injoignable
   (sortie 4), passage tué par sa limite de temps, machine éteinte, siège sans `-GDriveDir`.

C'est le défaut de l'été 2026 rendu impossible par construction : la purge tournait pendant
que l'archive était cassée. Seuil retenu à la réouverture : **30 jours**, le défaut de Claude
Code. La purge ne retire que les sessions **inactives** depuis N jours ; une session active de
plusieurs Go reste en place.

La lecture complète d'une session purgée passe par l'archive (§ Restaurer). Le PG du
conversation_browser n'en garde qu'un squelette (mesuré le 03/12 : 0,1 à 3 % des octets).

### Garanties de sûreté du réarmement

- La suspension précède les préconditions et leurs sorties anticipées.
- Toute erreur d’énumération interdit le réarmement et est journalisée.
- La preuve de `state.json` est liée à la destination ; un changement impose de réarchiver le corpus. Conséquence au déploiement : le premier passage après la mise à jour réarchive une fois le corpus entier de chaque siège (aucun `state.json` antérieur ne porte la clé `__offsite`).
- La copie est comparée par SHA-256 et le manifeste distant est écrit avant le réarmement. Le champ `purge` du manifeste est prévisionnel : une interruption ou une erreur d’écriture des réglages peut empêcher l’armement annoncé. Si l’écriture du manifeste distant échoue, le manifeste local est réécrit avec `purge: suspended`, puisque l’armement est alors refusé. Sous `-WhatIf`, aucun manifeste n’est écrit, ni local ni distant ; le journal non plus n’est pas écrit (`Add-Content` respecte `-WhatIf`), la sortie console seule rend compte du passage. Un manifeste non écrit (`-WhatIf`, ou un refus sous `-Confirm`) interdit l’armement : le réglage n’est jamais armé sur un manifeste qui n’est pas celui du passage.

La copie vers le dossier Drive est vérifiée par empreinte ; la synchronisation de ce dossier vers le cloud n'est pas mesurée par ce script.

### Deux invariants

**Append-only.** Le script ne supprime, ne déplace et ne réécrit **jamais** rien sous
`~/.claude/projects`. C'est la différence délibérée avec `compress-captures.ps1` de claudish,
sur lequel il est modelé : les captures du proxy sont jetables une fois compressées, les
transcripts ne le sont pas.

**L'état n'avance qu'une fois le delta EN SÛRETÉ.** `state.json` n'est mis à jour qu'après
vérification `7z t` **et**, lorsqu'un hors-site est configuré, après expédition réussie. Un échec
de compression, de vérification **ou de copie hors-site** laisse l'état inchangé — le prochain
passage ré-archive le même delta et retente.

C'est structurel, pas cosmétique : **rien ne reparcourt les archives locales**, donc `state.json`
*est* le mécanisme de reprise. Avancer l'état après une copie ratée retirerait ces transcripts du
delta au passage suivant, et l'archive locale resterait sur place indéfiniment — le
« will retry next run » du log serait une promesse que rien ne tient (finding @jsboige sur #3299).
Sans `-GDriveDir` il n'y a rien à expédier : l'archive locale vérifiée est tout le travail et
l'état avance, sinon une machine local-only ré-archiverait le même delta à chaque passage.

## Installation (par machine)

Le créneau **04:41** est décalé de celui de claudish (04:17) pour ne pas se disputer la fenêtre
d'upload GDrive, et évite l'heure ronde.

```powershell
$repo    = 'D:\roo-extensions'   # adapter au chemin local du dépôt
$ps      = (Get-Command pwsh.exe -EA SilentlyContinue).Source
if (-not $ps) { $ps = 'powershell.exe' }
$action  = New-ScheduledTaskAction -Execute $ps `
             -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$repo\scripts\backup\backup-claude-transcripts.ps1`""
$trigger = New-ScheduledTaskTrigger -Daily -At ([datetime]'04:41')
$set     = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopOnIdleEnd `
             -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
             -ExecutionTimeLimit (New-TimeSpan -Hours 6) -MultipleInstances IgnoreNew
$princ   = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName 'ClaudeTranscriptArchive' -Action $action `
             -Trigger $trigger -Settings $set -Principal $princ -Force
```

Retrait : `Unregister-ScheduledTask -TaskName 'ClaudeTranscriptArchive' -Confirm:$false`

**Sur une machine où la purge n'a pas encore été corrigée, lancer le script une fois à la main
avant d'attendre le premier créneau** — chaque jour écoulé détruit une journée d'historique
supplémentaire.

### Dimensionner le délai d'exécution — la limite est un plafond de convergence

Mesuré sur myia-po-2028 le 2026-11-30 : **133 transcripts, 21 974 151 853 o décompressés
(20,5 Gio), compressés en 492,6 Mo en 4 h 10 min 26 s** (`-mx=9 -mmt=2`, 2 threads).

| Grandeur | Mesure |
|---|---|
| Débit d'entrée | ≈ 88 Mo/min (22,0 Go / 250 min) |
| Ce que couvre `PT2H` | ≈ 10,5 Go d'entrée |
| Ce que couvre `PT6H` | ≈ 31,6 Go d'entrée |
| Corpus du siège au moment du run | 26 Go suivis, 22 Go archivables |

Une limite de 2 h **ne couvre pas** le corpus d'un siège déjà à 22 Go : le passage est tué avant
la fin. Or `state.json` n'avance qu'après vérification **et** expédition (voir les deux invariants) :
un passage tué laisse l'état intact, et le suivant refait **le même delta**, puis se fait tuer au
même endroit. **Un delta plus gros que ce que la limite permet d'archiver ne converge jamais** — il
n'y a pas d'erreur, seulement un run quotidien qui ne finit pas.

Le débit dépend du CPU et du disque : le re-mesurer avant d'adopter une limite sur une machine plus
lente (durée `START`→`END` dans `archive.log`, taille décompressée par `7z l -slt`). `IgnoreNew`
complète le réglage : un tir planifié qui tombe pendant un passage en cours ne démarre pas une
seconde instance — mesuré le 30/11, le tir de 03:41Z tombait à l'intérieur d'un run manuel et
`archive.log` ne porte qu'un `START`/`END` pour la journée.

## Vérifier la couverture — sans faire confiance au script

C'est le point qui distingue ce dispositif de celui qu'il remplace. La couverture flotte se lit
d'un coup, depuis n'importe quelle machine, dans les manifestes :

```powershell
$root = 'G:\Mon Drive\Backups-Cloud\claude-transcripts'
$sh = New-Object -ComObject WScript.Shell
$dirs = @(Get-ChildItem $root -Directory) + @(Get-ChildItem $root -Filter *.lnk -File | ForEach-Object {
  $t = $sh.CreateShortcut($_.FullName).TargetPath
  if ($t -and (Test-Path $t -PathType Container)) { Get-Item $t } else { [pscustomobject]@{ Name = $_.BaseName; FullName = $null } }
})
$dirs | ForEach-Object {
  $m = if ($_.FullName) { Join-Path $_.FullName 'manifest.json' }
  if ($m -and (Test-Path $m)) { Get-Content $m -Raw | ConvertFrom-Json } else { [pscustomobject]@{ machine = $_.Name; retention = 'AUCUN MANIFESTE' } }
} | Format-Table machine, retention, purge, transcriptsTracked, oldestTranscript, newestTranscript, shippedOffsite
```

**Les raccourcis `.lnk` comptent.** web1 tourne sur un autre compte Google : son dossier est
partagé avec le compte de la flotte, et Google Drive pour ordinateur rend un raccourci Drive sous
forme d'un fichier `myia-web1.lnk`, dont la cible vit sous `G:\.shortcut-targets-by-id\<id>\`.
Un `Get-ChildItem -Directory` seul le saute, et web1 paraît alors **absent** : c'est le signal le
plus grave du tableau ci-dessous, déclenché à tort (mesuré le 25/09 : 4/7 sans les raccourcis,
5/7 avec, web1 à `ok-36500`).

**Quatre signaux qui doivent déclencher une action :**

| Signal | Ce qu'il veut dire |
|---|---|
| `retention` ≠ `ok-36500` (ou `repaired-*`, ou `suspended-<N>` avec `purge = armed-<N>`) | la purge tourne hors garde, ou `settings.json` manque |
| `purge = suspended` répété sur un siège à `-PurgeDays` | la preuve de couverture échoue chaque jour : lire la ligne `purge NOT armed:` du journal |
| `oldestTranscript` qui **avance** d'un passage à l'autre | des transcripts disparaissent malgré tout |
| `shippedOffsite: false` répété | GDrive inaccessible, les archives s'entassent en local |
| Machine **absente** du listing | le job n'y tourne pas — c'est le cas le plus dangereux, car il est silencieux |

Un manifeste absent n'est pas une machine saine : c'est une machine dont on ne sait rien.

Le dernier signal ne peut se lire **que localement** : une machine dont le hors-site est
injoignable n'écrit rien nulle part, et son absence du tableau ressemble trait pour trait à un
job jamais installé. C'est la raison du **code de sortie 4** — l'archive locale est faite et
vérifiée, rien n'est perdu, mais la machine ne remontera dans aucun listing tant que
`-GDriveDir` ne pointe pas vers un chemin réel sur cette machine-là.

| Code | Sens |
|---|---|
| `0` | passage complet |
| `2` | précondition : répertoire `projects` ou `7z.exe` introuvable |
| `3` | compression ou vérification `7z t` échouée — **l'état n'avance pas** |
| `4` | archive locale faite, **hors-site injoignable** — machine absente du listing flotte ; **l'état n'avance pas**, le passage suivant retente |

## Purger une archive partielle — preuve de couverture d'abord

Un passage tué par la limite d'exécution (ou par un arrêt de la machine) laisse une `.7z`
**partielle** dans le répertoire d'archive : le fichier existe, mais `state.json` n'a pas avancé —
son contenu n'est donc dans **aucune** archive vérifiée. La supprimer est légitime ; la supprimer
sans preuve ne l'est pas.

La preuve est un **sur-ensemble nom par nom, taille par taille** : chaque entrée de la partielle
existe dans une archive `verified`, avec une taille égale ou supérieure. `7z l` en liste simple ne
se parse pas de façon fiable — `-split '\s+', 6` rend 5 champs (date, heure, attributs, taille,
chemin). Utiliser `-slt` :

```python
import subprocess
Z = r'D:\Apps\PortableApps\7-ZipPortable\App\7-Zip64\7z.exe'  # chemin réel : ligne START du log

def entries(path):
    out = subprocess.run([Z, 'l', '-slt', path], capture_output=True, text=True).stdout
    found = {}
    for block in out.split('\n\n'):
        if 'Path = ' not in block or 'Attributes = ' not in block:
            continue                      # en-tête, résumé, blocs vides
        name  = block.split('Path = ', 1)[1].split('\n', 1)[0]
        attrs = block.split('Attributes = ', 1)[1].split('\n', 1)[0]
        size  = next((int(l[7:]) for l in block.splitlines()
                      if l.startswith('Size = ') and l[7:].strip().isdigit()), None)
        if size is not None and 'D' not in attrs:
            found[name] = size
    return found

partielle = entries(r'...\transcripts-<machine>-<stamp-du-partiel>.7z')
verifiee  = entries(r'...\transcripts-<machine>-<stamp-verifie>.7z')
print('absente de la vérifiée :', sorted(n for n in partielle if n not in verifiee))
print('plus petite dans la vérifiée :',
      sorted(n for n, s in partielle.items() if n in verifiee and verifiee[n] < s))
```

Les deux listes doivent être **vides**. Une entrée plus petite dans la vérifiée n'est pas un cas
théorique : c'est une session qui a grandi après le passage vérifié, donc des octets que la
partielle seule détient — la partielle n'est alors **pas** jetable. Sinon, dans cet ordre :

1. Noter l'empreinte de la partielle avant de la toucher (`sha256` tronqué, taille, mtime).
2. Supprimer **par nom**, en commande isolée (jamais un motif, jamais `rm -rf`).
3. Mesurer l'absence, recompter les archives restantes.

Comme `state.json` n'a pas avancé, les transcripts de la partielle sont ré-archivés au passage
suivant : rien n'est perdu par la suppression. En revanche, ne jamais purger une archive dont le log
porte `archived … (verified)` **sans** sa ligne `shipped` quand un hors-site est configuré — c'est
le cas de sortie `4`, et cette archive est la seule copie.

## Restaurer

```powershell
& 'C:\Program Files\7-Zip\7z.exe' x 'transcripts-<machine>-<stamp>.7z' -o'<destination>'
```

Les chemins sont relatifs à `~/.claude/projects`, la hiérarchie par projet est préservée. En
cas de restauration multiple, extraire **par ordre chronologique croissant** : une session
active est archivée à chaque passage où elle a grandi, et la version la plus récente doit
gagner.

## Ce que ce dispositif ne couvre pas

- Les tâches **Roo/Zoo** — déjà couvertes par `task-archive/` (`roosync_indexing action:"archive"`).
- L'index sémantique **Qdrant** — sauvegarde distincte, voir [`docs/qdrant/backup-layer-1.md`](../../qdrant/backup-layer-1.md).
- Les captures du proxy **claudish** — `scripts/compress-captures.ps1` dans le dépôt claudish.
- Les fichiers **hors `*.jsonl`** du dossier projects (`tool-results/`, `.md`, `.json` ; mesuré
  sur myia-web2 le 03/12 : 394 fichiers, 18,3 Mio) : l'archive et la preuve de `state.json` ne
  portent que les `*.jsonl`. Que la purge de Claude Code les retire avec la session n'est pas
  établi : avant `-PurgeDays` sur un siège, le vérifier ou accepter cette perte explicitement.

---

**Voir aussi :** Épic **#3293** (amnésie structurelle) · règle
[`no-deletion-without-proof`](../../../.claude/rules/no-deletion-without-proof.md)
