# Organe de caviardage des traces locales — `redact-local-traces.py` (#5156, #5917)

**Script :** [`scripts/security/redact-local-traces.py`](../../../scripts/security/redact-local-traces.py)
**Tests :** [`scripts/testing/python/test_redact_local_traces.py`](../../../scripts/testing/python/test_redact_local_traces.py) — 61 cas (59 exécutés, 2 ignorés selon la plateforme), stdlib `unittest`, exécutés en CI (job `scheduling-harness`, étape « Run python unit tests »)
**Origine :** issues #5156 puis #5361 ; décision user du 06/12/2026 (arbitrage en bloc, décision transversale n° 1) : pas de rotation sans fuite avérée sur une surface publique ; le ménage des traces locales se fait par **caviardage** — remplacer la valeur par un masque, ni supprimer ni chiffrer. Extension #5917 (29/12/2026) : même organe, trois capacités — essai à blanc sur copie, sauvegarde vérifiée, formes échappées d'un JSON.

---

## Ce que ça fait

Il prend des fichiers ou des dossiers, remplace chaque occurrence d'une valeur secrète par un masque fixe `[REDACTED:<nom>]`, et ne fait rien d'autre.

| Mode | Ce qui se passe |
| --- | --- |
| défaut (dry-run) | nombre d'occurrences par fichier et par nom, empreinte de chaque fichier. **Aucune écriture** — sha256, taille et date de modification restent identiques (seule la date d'accès bouge, par la lecture). |
| `--rehearse DIR` | **essai à blanc** : chaque fichier à caviarder est copié dans `DIR`, le masque est appliqué **sur la copie**, la copie est relue ; la cible n'est jamais écrite (sha256, taille et mtime identiques). Un fichier dont la copie ne se relit pas à zéro occurrence est refusé. |
| `-Apply` | écriture sur place **atomique** (fichier temporaire dans le même dossier + `os.replace`), manifeste JSON, puis **relecture** de chaque fichier réécrit pour vérifier qu'aucune occurrence ne reste. |
| `-Apply --backup-dir DIR` | comme `-Apply`, plus une **sauvegarde vérifiée** (sha256) de chaque fichier à caviarder dans `DIR`, écrite **avant la première écriture**. Si une relecture laisse une occurrence, le fichier est **rétabli** depuis la sauvegarde (statut `rolled-back`, exit 3) : un geste à moitié fait ne reste pas en place quand on sait le défaire. |

Il ne supprime rien et ne chiffre rien — **aucun enregistrement, message ni fichier n'est retiré** : une ligne de transcript retirée brise la chaîne de la conversation (purge de transcripts = autre décision). Un passage ne retire pas pour autant la valeur d'une copie qu'il n'a pas vue : le manifeste dit ce qui a été traité et ce qui a été refusé.

Les deux dossiers latéraux (`--rehearse`, `--backup-dir`) doivent être **vides ou absents**, **hors des cibles** et **hors de tout dossier de travail git** : ils portent des copies, donc des valeurs ; un `git add -A` y embarquerait les valeurs. Un dossier latéral plein est refusé (un passage, un dossier).

## Usage

```bash
# 1. voir, sans rien toucher
python scripts/security/redact-local-traces.py --secrets-file D:/dev/claudish/.env <cible>...

# 2. appliquer, avec un manifeste
python scripts/security/redact-local-traces.py --secrets-file D:/dev/claudish/.env <cible>... -Apply --manifest manifest.json

# ne retenir que des noms donnés (un nom absent : exit 1)
python scripts/security/redact-local-traces.py --secrets-file keys.env --names API_KEY_A,TOKEN_B <cible>... -Apply

# valeurs portées par l'environnement du processus : le NOM seul est tapé
python scripts/security/redact-local-traces.py --from-env NOM_DE_LA_VARIABLE <cible>... -Apply

# 3. essai à blanc : le masque est appliqué sur des COPIES, les cibles restent intactes
python scripts/security/redact-local-traces.py --secrets-file keys.env <cible>... --rehearse D:/tmp/repetition

# 4. appliquer avec sauvegarde vérifiée : tout est sauvegardé et vérifié AVANT
#    la première écriture ; une relecture qui laisse une occurrence rétablit le fichier
python scripts/security/redact-local-traces.py --secrets-file keys.env <cible>... -Apply --backup-dir D:/tmp/sauvegarde
```

Un dossier cible est parcouru en récursif. Sans `--manifest`, le manifeste d'un `-Apply` s'écrit dans le dossier courant (`redact-manifest-<UTC>.json`) ; en `--rehearse` il s'écrit sous `redact-rehearsal-<UTC>.json` ; en dry-run aucun ne s'écrit sauf `--manifest` explicite.

`--rehearse` et `-Apply` s'excluent (exit 1) ; `--backup-dir` n'est lu qu'avec `-Apply` (exit 1).

## D'où viennent les valeurs

La valeur n'est **jamais** sur la ligne de commande, ni dans la sortie, ni dans le manifeste. Deux sources, cumulables :

- `--secrets-file FILE` (répétable) : un fichier `NOM=VALEUR` (`.env` ; `export ` et guillemets appariés acceptés ; BOM UTF-8 ou UTF-16 toléré). Sans `--names`, seules les entrées dont le nom évoque un secret (`KEY`, `TOKEN`, `SECRET`, `PASS`, `PWD`, `CRED`, `AUTH`, `BEARER`, `COOKIE`, `SIGNING`, `PRIVATE`, `CERT`) ou qui portent un nom standard connu (`UNIFIED_STORE_PG_URL`, `NOTIFICATION_WEBHOOK_URL`) sont retenues : un `PORT=3000` sinon caviarderait le corpus. Chaque entrée écartée est annoncée par son nom ; une ligne illisible est comptée, jamais affichée.
- `--from-env N1,N2` : variables d'environnement du processus.

Règles appliquées aux valeurs retenues :

- valeur vide ou de moins de 8 caractères : écartée (note) si elle vient du filtre par défaut, **erreur** (exit 1) si l'opérateur l'a nommée ;
- une même valeur sous deux noms : un seul masque ;
- une valeur **non citée** qui porte `#` (`NOM=abc #def`, `NOM=abc#def`) est ambiguë — les chargeurs divergent sur ce qui est commentaire : elle est masquée sous **chacune** de ses formes (entière, coupée au premier ` #`, coupée au premier `#`), et une note le dit. Citer la valeur (`NOM="abc #def"`) lève l'ambiguïté ; `NOM="abc" # note` garde la seule valeur citée ;
- une **URL** retenue (DSN, URL de webhook) lègue ses parties secrètes : le mot de passe de `schéma://utilisateur:motdepasse@hôte/...` et les paramètres dont le nom évoque un secret (`token`, `password`, `api_key`, …) sont masqués sous `NOM[password]` / `NOM[<paramètre>]`, en forme brute **et** URL-décodée — une trace peut porter le mot de passe seul (#5361). Une dérivée trop courte est une **note**, jamais une erreur de configuration ;
- un même nom sous deux valeurs (ancienne et nouvelle clé) : les deux sont masquées ; plusieurs formes d'un même nom (formes de `#`, formes JSON) **s'additionnent** dans le compte du nom ;
- **formes échappées d'un JSON** (#5917) : un transcript JSONL écrit une valeur qui porte un guillemet, une barre oblique inverse ou un accent sous sa forme échappée (`a\"b`, `\u00e9`) — la valeur nue ne la retrouvait pas et le fichier sortait `[CLEAN]`. Chaque valeur est aussi cherchée sous ses formes `json.dumps(ensure_ascii=False)` et `json.dumps(ensure_ascii=True)` ; le masque ne porte ni guillemet ni barre oblique inverse, le JSON reste valide ;
- valeurs triées de la plus longue à la plus courte : une valeur sous-chaîne d'une autre ne découpe pas le masque de la longue ;
- une valeur qui figure dans un masque (par exemple `REDACTED`) : exit 1 — la remplacer ré-introduirait la valeur.

## Ce qui est refusé

Un refus est compté, motivé et entraîne un code de sortie non nul ; le reste est traité.

| Refus | Pourquoi |
| --- | --- |
| fichier binaire (octet NUL, caractères de contrôle, encodage inconnu ou non réversible) | réécrire à l'aveugle corromprait le fichier |
| fichier suivi par git (dont sous-module) | un fichier versionné se corrige par une PR, pas par réécriture sur une branche partagée |
| intérieur de `.git` | réécrire un dépôt est interdit |
| dépôt nu ou miroir (pas d'arbre de travail : disposition `HEAD` + `objects/` + `refs/`, ou `git rev-parse --git-dir` qui répond là où `--show-toplevel` échoue) | même motif : sa `config` est celle d'un dépôt |
| configuration vivante reconnue : `.env`, `.env.<profil>`, `*.env`, `.claude.json`, `credentials.json`, `.credentials.json`, `.mcp.json`, `mcp_settings.json`, `.netrc`, `kubeconfig`, `secrets.json`, `settings.json`, `.claude/settings.json`, `.claude/settings.local.json`, `.claudish/config.json`, `appsettings*.json`, tout fichier sous `.ssh` et `.docker` — **et la sauvegarde d'une telle source** (`.env.bak-*`, `.env~`, `.claude.json.backup`, `settings.json.bak-*`), qui la restaure et porte les mêmes valeurs (#5361). Un `.json` sous `~/.claude*` n'est plus refusé en bloc : plugins, sessions et états ne sont pas des sources de clés, donc ils sont mesurables et caviardables. | source lue par un service, pas une trace : la caviarder casse le service sans retirer le secret (retirer un secret vivant = rotation, voir la [procédure de retrait](secret-withdrawal-procedure.md)). Une sauvegarde de trousseau est le point de restauration des mêmes valeurs : la caviarder détruit ce point sans retirer le secret. |
| fichier trousseau source | il porte les valeurs à masquer |
| lien symbolique, jonction (dossier ou fichier) | écrire ciblerait la cible ; couvert par un test qui pose une vraie jonction (Windows) et un vrai lien (POSIX) |
| lien physique | l'autre nom garderait la valeur |
| fichier au-delà de la borne (`--max-size-mb`, défaut 64) | garder l'organe en mémoire bornée |
| git indisponible | le suivi versionnel n'étant pas vérifiable, rien n'est jugé non suivi |
| dossier latéral (`--rehearse`, `--backup-dir`) non vide, qui est un fichier, qui chevauche une cible ou qui est dans un dépôt git | il reçoit des copies qui portent les valeurs : une cible qui le contient serait rescannée, un `git add -A` y embarquerait les valeurs. **Rien n'est écrit, exit 1.** |

Encodages lus et réécrits dans leurs propres octets : UTF-8 (avec ou sans BOM), UTF-16 LE et BE avec BOM, cp1252, latin-1. Fins de ligne et BOM sont préservés.

## Le manifeste

Un objet JSON : `tool`, `schema`, `mode`, `generated_at`, `mask_format`, `secret_names`, `secret_count`, `sources`, `targets`, `notes`, `totals`, `exit_code`, `files`. Chaque entrée de `files` porte un statut et un seul :

| Statut | Sens |
| --- | --- |
| `clean` | 0 occurrence, rien écrit |
| `would-redact` | dry-run ou `--rehearse` : occurrences trouvées, rien écrit sur la cible |
| `redacted` | `-Apply` : réécrit, relu, 0 occurrence restante |
| `remaining` | `-Apply` : réécrit, au moins une occurrence restante (exit 3) |
| `rolled-back` | `-Apply --backup-dir` : la relecture a laissé une occurrence → le fichier a été **rétabli** depuis la sauvegarde (`rolled_back`, `restored_ok`, `backup`), exit 3 |
| `refused` | non traité, `reason` |
| `error` | erreur d'E/S, `reason` (exit 2) |

Il se lit seul : `files_scanned` égale la somme des sept compteurs de statut ; pour chaque `redacted`, `sha256_after` est l'empreinte du fichier sur disque et `bytes_after` sa taille ; `occurrences_replaced` est la somme des occurrences des entrées réécrites.

Entrées spécifiques aux deux modes latéraux : `backup` (chemin de la sauvegarde, relatif à `backup_dir`), `rehearsal` (`copy`, `occurrences_after`, `reread_ok`, `copy_sha256_after`, `verified`). En tête de manifeste : `rehearse_dir` (mode `rehearse`) ou `backup_dir` (mode `apply`).

Le manifeste est une seconde voie d'écriture : son chemin est vérifié **avant** le geste. Un `--manifest` qui vise un fichier de clés vivant, le trousseau, un dossier, l'intérieur d'un `.git` ou un dépôt nu arrête l'organe en code 1, rien n'est écrit.

## Ce qui est publié, ce qui ne l'est jamais

- Publié : les **noms** des secrets, les comptes par fichier, les chemins, les empreintes, les motifs de refus.
- Jamais : une valeur. Tout ce que l'organe imprime — stdout, stderr, manifeste, et jusqu'à une trace d'exception — passe par un filet qui remplace une valeur qui s'y trouverait par son masque (un chemin de fichier peut lui-même porter une valeur).
- **Encodage de sortie** : stdout et stderr sont écrits en UTF-8 sur tout siège (octets non représentables remplacés), comme le manifeste ; un lecteur — test, workflow, grep — décode en UTF-8 quel que soit le code page de sa console.
- **Empreinte abrégée** : quand une valeur retenue fait plus du quart d'un fichier, le sha256 complet du fichier vaut presque celui de la valeur — qui l'a lu peut y confirmer un candidat. L'organe ne publie alors que ses 8 premiers hex et positionne `fingerprint_shortened` (sur `sha256_before`). Huit hex suffisent à reconnaître un fichier d'un manifeste à l'autre — même niveau que le `sha8` que la règle d'or de la [procédure de retrait](secret-withdrawal-procedure.md) admet de publier ; ce n'est **pas** une protection contre quelqu'un qui possède déjà le reste du contenu.

## Sorties et codes de sortie

| Code | Sens |
| --- | --- |
| 0 | dry-run, `--rehearse` ou `-Apply` terminé sans refus |
| 1 | configuration : aucune valeur à masquer, trousseau illisible, nom demandé absent, cible inexistante, valeur dans un masque, manifeste mal ciblé, `--rehearse` avec `-Apply`, `--backup-dir` sans `-Apply`, dossier latéral refusé. **Rien n'est écrit.** |
| 2 | erreur d'E/S sur au moins un fichier (les autres sont traités) |
| 3 | `-Apply` : au moins une occurrence reste après réécriture — le geste n'est pas fini (fichiers `remaining` ou `rolled-back`) |
| 4 | instrument : exception inattendue, ou manifeste non écrit — le geste est fait mais sa preuve manque |
| 5 | au moins une cible refusée |

Un code 3 l'emporte sur un 2, qui l'emporte sur un 5. Une modification concurrente détectée avant remplacement entraîne une erreur d'E/S (2) ; une écriture entre ce contrôle et le remplacement reste possible.

## Limites connues (à ne pas découvrir sur un incident)

- **UTF-16 sans BOM** est refusé comme binaire (octets NUL). `Out-File` sous PowerShell 5.1 écrit un BOM ; convertir le fichier d'abord sinon.
- **Les droits d'accès ne sont pas recopiés.** Le fichier réécrit est un fichier neuf : il hérite des droits de son dossier et retrouve son mode, pas ses ACL ni son propriétaire explicites.
- **Un fichier en lecture seule n'est pas réécrit sous Windows** : erreur d'E/S (code 2), fichier intact, rapporté (mesuré le 07/12/2026). Sous POSIX il est réécrit et retrouve son mode.
- **Un transcript de session ouverte peut recevoir la valeur au tour suivant** : la session la porte dans son contexte. Caviarder une fois la session fermée, ou repasser l'organe.
- **Une cible nommée à travers une jonction ancêtre** (`D:\lien\...`) est traitée pour ce qu'elle est : le chemin que l'opérateur a nommé. L'organe refuse un lien donné comme cible et ne descend jamais dans un lien rencontré ; il ne remonte pas les ancêtres.
- `.env.example` et `.env.template` sont refusés comme fichiers de clés vivants (même règle que la garde #5047) ; un gabarit ne porte pas de secret à retirer.
- Le trousseau source, s'il est aussi une cible, est refusé : le caviarder exigerait un second passage avec un autre trousseau.
- La sortie imprime une ligne par fichier : au-delà de quelques centaines, la rediriger.
- **Une valeur sur plusieurs lignes n'est pas lue** (clé PEM citée sur plusieurs lignes) : ses lignes sont comptées « sans NOM=VALEUR lisible » et ignorées, et une trace qui porte cette clé sort **`[CLEAN]`**. Un `[CLEAN]` n'est donc pas une preuve pour une clé multi-ligne : la masquer par `--from-env` ou une autre voie (phase 2).
- **Les formes encodées ne sont pas cherchées**, à deux exceptions près : la forme URL-décodée d'un secret **dérivé** d'une URL est masquée avec lui (#5361), et les **formes échappées d'un JSON** (guillemet, barre oblique inverse, accent) sont masquées avec la valeur (#5917). Une valeur encodée en base64 — ou en URL hors dérivation — dans une trace sort `[CLEAN]` (phase 2).
- **Les formes JSON ne couvrent que les deux écritures de `json.dumps`** (avec ou sans `ensure_ascii`) : une trace qui échappe elle-même en majuscules (`\u00E9`) ou en paire de substituts (un emoji hors BMP) n'est pas vue. Le compte par surface le dira (`[CLEAN]` sur une trace qui en porte).
- **Un dossier latéral est à usage unique** : `--rehearse` et `--backup-dir` refusent un dossier qui n'est pas vide (un passage, un dossier). La sauvegarde **porte les valeurs** : la détruire après vérification.
- **La sauvegarde est faite avant la première écriture, pas fichier par fichier** : une sauvegarde entre deux écritures laisserait les fichiers suivants sans point de restauration.
- **La liste des configurations vivantes couvre les formes nommées ci-dessus**, pas toute configuration vivante possible : un fichier lu par un service sous un autre nom est traité comme une trace.
- **Une valeur citée qui contient ` #`, suivie d'un commentaire, n'est pas lue** : `CLE="<valeur> #<fin>" # note` sort `[CLEAN]` (constat 3 de po-2023, rx#5183) ; sans le commentaire, la valeur est trouvée. Retirer le commentaire de la ligne du trousseau (phase 2).
- **Un dépôt nu est reconnu par sa disposition ou par git** : un dépôt nu qui n'a ni `HEAD`, ni `objects/`, ni `refs/` à sa racine, et que git refuse de lire (propriétaire douteux, `safe.directory`), serait lu « hors dépôt ».
- **En amont des traces**, le hook `user-words-journal.js` reprend les listes de l'organe — parité de `SECRET_LIKE_NAME`, `DEFAULT_SECRET_NAMES`, `URL_SECRET_PARAMS` et `MIN_SECRET_LEN` assertée par sa suite — et masque les formes de secret avant d'écrire le journal des paroles du user et avant de le réinjecter ([#5846](user-words-journal.md#secrets-are-masked-5846)). L'organe reste la voie d'une valeur **connue** : trousseau, `-Apply`.

## Mesure

07/12/2026, depuis `myia-ai-01` : 32 cas (phase 0), **OK sous Windows 11 (Python 3.14.3), 2 ignorés** (liens symboliques et mode POSIX) ; **OK sous WSL Ubuntu (Python 3.12.3), 1 ignoré** (jonction Windows). Entre les deux plateformes, chaque cas a tourné au moins une fois, dont un journal de session JSONL qui reste du JSON valide ligne à ligne. La découverte complète de `scripts/testing/python/`, telle que la CI la lance, passe aussi sous Windows (941 tests).

09/12/2026, phase 1 complétée (dépôt nu, `#` dans une valeur) : **42 réussis, 2 ignorés** sous Windows 11 ; les 5 nouveaux cas échouent sur la tête précédente `83472c1a` (6 échecs, mesuré).

10/12/2026, should-fix web2 (rx#5183) : un `--manifest` visant l'intérieur d'un `.git` ou un dépôt nu écrasait le fichier (exit 0, mesuré) — le chemin du manifeste refuse maintenant comme une cible, code 1 avant le geste. **46 réussis, 2 ignorés** sous Windows 11 ; les 5 nouveaux sous-cas de refus échouent sur la tête `3b5aba8c` (exit 0, geste fait, fichier écrasé).

14/12/2026, volet #5361 (DSN/URL de webhook, prédicat fichier-de-clés resserré) : **52 cas, 50 exécutés, 2 ignorés** sous Windows. Les six cas discriminants (deux attendus inversés, DSN, dérivation `--from-env`, JSON de session, `is_live_key_file`) échouent sur la tête `dc5385b6` — **4 échecs, 2 erreurs** — et passent après la correction seule.

29/12/2026, extension #5917 (formes échappées d'un JSON, essai à blanc sur copie, sauvegarde vérifiée) : **61 cas, 59 exécutés, 2 ignorés** sous Windows 11 (Python 3.14). Les **9 cas nouveaux** échouent sur la tête précédente `b38eccbffa` — 4 échecs de sous-cas, 5 erreurs (ni `--rehearse` ni `--backup-dir` n'existaient) ; l'échec discriminant du cas « formes échappées » est `{'DEMO_KEY_QUOTED': 1} != {'DEMO_KEY_QUOTED': 3}` : l'ancienne tête ne masquait que la valeur nue et laissait les deux formes échappées en clair. Les 12 cas antérieurs qui passent par `assert_coherent` y échouent eux aussi, mais par un **artefact de schéma** (le manifeste de la tête précédente n'a pas la clé `files_rolled_back`) — pas une régression de comportement. Un défaut trouvé par ces cas : le compte par nom **écrasait** la valeur au lieu de l'additionner (formes de `#`, formes JSON) — corrigé.

Trois défauts trouvés avant la livraison #5156, à l'essai ou en relecture : un compte de cibles qui affichait une liste ; un `--manifest` qui pouvait viser un fichier de clés ; une sauvegarde `.env.bak-*` refusée comme fichier vivant — ce dernier point est **inversé par #5361** (une sauvegarde de trousseau est désormais refusée, cf. « Ce qui est refusé »).

## Critère de fermeture de l'issue

Les tests couvrent le premier critère (dry-run sans écriture, `-Apply` à 0 occurrence, manifeste cohérent, aucune valeur dans la sortie ni le manifeste). Le second — **une première lane (po-2028 Q18 ou web2 Q24) l'utilise et poste le manifeste** — reste à faire : l'issue reste ouverte jusqu'alors.

Pour l'extension #5917, l'organe porte l'essai à blanc, la sauvegarde vérifiée et le recomptage ; le **recensement par empreinte et le contrôle** restent portés par rx#5909 (`secret-trace-workflow.py`, lane `myia-ai-01:LivresAgités`), qui délègue le masquage local à cet organe — pas de troisième script. Hors de cette extension, chacun avec sa lane : le masquage du store, de Qdrant (texte + recalcul des vecteurs, après `[REPAIRED]` de `myia-ai-01:qdrant`) et la décision écrite sur les archives.
