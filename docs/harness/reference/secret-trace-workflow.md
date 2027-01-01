# Workflow de retrait d'un secret des traces

**Version :** 1.7.0
**Origine :** 28/12/2026 — lane `myia-ai-01:LivresAgités` ; le jeton MCP actif est
apparu en clair dans la sortie d'une commande de session (listage des routes REST
`/mcp`). Organe : `scripts/security/secret-trace-workflow.py`.
**1.7.0 :** 01/01/2027 — #6083, revue de la 1.6.0 : par empreinte seule, la valeur reprise
d'un fichier n'était cherchée que dans les fichiers **déjà vus par les formes**, et la
vérification relisait par les formes. Une valeur collée à un `_`, ou courte sans mot-clé
devant, restait sur le disque et le verdict était « vérifié », code `6` (mesuré sur
valeurs synthétiques : 2 et 3 occurrences laissées sur 4). Dès qu'un candidat répond, la
valeur est maintenant **cherchée elle-même** sur toutes les surfaces demandées : le
relevé compte juste, `--apply` retire tout, et la vérification lit la valeur.
**1.6.0 :** 01/01/2027 — #6083, suite (demande de `myia-ai-01`, 01/01 13:24Z) : par
empreinte seule, la limite était écrite dans le rapport et dans le JSON, mais le **code
de sortie** restait `0` — un script lisait « 0 occurrence, 0 non mesuré » comme une
preuve. Mesuré sur ce siège : neuf fichiers porteurs, code `0`, occurrences `0`, alors
que la valeur y était **26 fois**. La limite va maintenant au code de sortie : tout
recompte à 0 par empreinte seule rend **`2`**, et le JSON dit `zero_is_proof: false`.
Deux sens de test en plus : une empreinte SHA-256 ou un SHA de commit **en
majuscules** ne sont pas des faux positifs (un candidat ne compte que si son empreinte
correspond) et un champ `*_SHA256_8` n'est ni compté ni masqué.
**1.5.0 :** 01/01/2027 — #6083 : par empreinte seule, la forme « hex » ne lisait que les
minuscules et « alnum » demandait 40 caractères ; une valeur de 32 hex en majuscules
n'était vue que par `clé = valeur` — comptée 1 sur 2 sur un vrai siège, et `--apply`
rendait « masqué et vérifié » avec la valeur encore là. Hex se lit sans distinction de
casse, `alnum` descend à 32. Mesure (po-2027, lecture seule) : un transcript de 296 Mo,
+3,5 % sur les meilleurs tours, bruit du même ordre ; sur un dossier réel de traces
(1,37 Gio), les candidats « alnum » passent de 838 895 à 2 700 390 (× 3,2), « hex » de
286 606 à 287 016, les deux autres formes inchangées, et la **durée ne bouge pas** :
médiane 320,9 s avant contre 320,1 s après (−0,3 %), alors que l'amplitude entre deux
tours d'un même organe va de 7 % à 28 %.
**1.4.0 :** 31/12/2026 — #6011 : le geste délégué peut avoir **écrit sans avoir pu relire**
(le délégué répond `6`, `written-unverified`) ; l'organe lit alors le **manifeste
d'abord** et ne dit « vérifié » que de ce qu'il a lui-même relu — un fichier délégué
disparu ou illisible sort `not_reread`, et le code de sortie est `5`, pas `6`.
**1.3.0 :** 30/12/2026 — #5917, objection de `myia-po-2023` : `--apply` ne transmettait
aucune sauvegarde, alors que le délégué sait la faire et que l'issue l'exige ; d'où `--backup-dir`.
**1.2.0 :** 30/12/2026 — #5917, les trois trous mesurés sur la flotte : `--apply` par
empreinte seule (un siège qui ne détient pas la valeur comptait sans pouvoir caviarder),
`--max-size-mb` transmis au délégué (un transcript de 168 Mo était refusé), fichier à
octet NUL compté et nommé « non réécrit » (NanoClaw, 3 fichiers).
**1.1.0 :** 29/12/2026 — revue de la lane `myia-ai-01:roo-extensions` sur la PR #5909 :
l'organe pouvait répondre « aucune occurrence » alors que la valeur était là.

Complète — ne remplace pas — [`secret-withdrawal-procedure.md`](secret-withdrawal-procedure.md)
(retrait d'un secret **publié sur un dashboard** ou dans un DM) et
[`redact-local-traces.md`](redact-local-traces.md) (caviardage en place des traces locales).

---

## 1. Ce que l'incident a montré

Une mesure faite à la main a conclu : « une transcription, deux occurrences ». L'inventaire
complet, lui, a trouvé **deux transcriptions, quatorze occurrences** :

| Surface | Occurrences | Nature |
|---|---|---|
| `~/.claude/projects/d--livresagites/0a5b605d-….jsonl` (session de la veille) | 12 | 2 sorties d'outil |
| `~/.claude/projects/d--livresagites/68011c58-….jsonl` (session du jour) | 2 | 1 sortie d'outil |

Deux enseignements :

1. **le comptage manuel est un échantillon, pas un inventaire** — la première mesure ne
   portait que sur la transcription de la session courante ;
2. **une trace n'est pas un lieu** — les transcriptions sont archivées hors site par
   [`backup-claude-transcripts.ps1`](claude-transcript-archiving.md) (7z +
   `G:\Mon Drive\Backups-Cloud\claude-transcripts\<machine>\`), donc chaque occurrence
   existe aussi dans une archive, sur un stockage partagé.

D'où l'organe : un secret ne se « nettoie » pas sur un point, il se **inventorie** sur
un ensemble de surfaces, dont chacune a son geste et son propriétaire.

## 2. Ce que fait l'organe

`scripts/security/secret-trace-workflow.py` :

| Etape | Ce qu'il fait | Qui decide |
|---|---|---|
| 1. Inventaire | compte les occurrences sur les surfaces qu'il peut atteindre : traces locales (transcriptions, journaux), miroir partagé des dashboards, archives de transcriptions, index sémantique, messages — **et nomme tout ce qu'il n'a pas lu** | la lane |
| 2. Plan | nomme, pour chaque surface, le geste qui convient et son propriétaire | l'ayant-cause |
| 3. Caviardage | **délègue** l'écriture locale à `redact-local-traces.py` (écriture atomique, manifeste, refus des fichiers suivis et des sources de clés vivantes). Aucune réécriture ici | la lane, avec `--apply` |
| 4. Vérification | recompte après geste avec la **même recherche** ; doit tomber à zéro | la lane |
| 5. Rapport | ce qui a été trouvé, fait, non mesuré, et ce qui reste | la lane |

**L'organe ne réécrit pas de trace lui-même** : le caviardage des traces locales est
l'affaire de `redact-local-traces.py`, qui sait refuser ce qui doit l'être. Dupliquer
ce code serait une divergence de plus.

### Comment une occurrence est reconnue

| Mode | Recherche | Mesure (ai-01, 29/12/2026, 69 transcriptions, 73 Mo) |
|---|---|---|
| **valeur connue** (`--secret-file`) | la valeur elle-même : ses octets littéraux, plus sa forme échappée JSON (une transcription JSON la conserve ainsi). Recherche directe ; les formes génériques ne sont pas lancées — un candidat de forme ne compte que si son empreinte est celle de la valeur, c'est donc la valeur elle-même, déjà trouvée | 0,4 s |
| **empreinte seule** (`--sha256`, `--md5`, ou un préfixe) | les formes génériques : hexadécimal 32–128 sans distinction de casse, alphanumérique 32–120, JWT, `clé = valeur` ; un candidat est retenu si son empreinte correspond | 8,3 s (≈ 9 Mo/s) ; en 1.6.0, po-2027, dossier réel de 1,37 Gio : 320,1 s (≈ 4,3 Mo/s), médiane de 3 tours, écart −0,3 % |

- **Empreinte seule, valeur retrouvée** : dès qu'un candidat répond, la valeur est
  reprise du fichier (jamais écrite) et cherchée elle-même partout ; le JSON dit
  `method: "digest-then-value"`. Deux candidats différents pour une même empreinte :
  aucun n'est choisi, le compte reste celui des formes et le relevé dit « partiel ».
- **Limite déclarée** : par empreinte seule, une valeur dont la forme n'est pas dans la
  liste n'est **pas vue** — ni plus courte que 32 caractères. La sortie le dit (`LIMITE` en texte, `limits` en JSON) ; pour
  chercher la valeur elle-même, passer `--secret-file`. **La limite va aussi au code de
  sortie** : un recompte à 0 par empreinte seule rend `2`, jamais `0` (`zero_is_proof:
  false` en JSON) — un script ne lit pas ce 0 comme une preuve (#6083).
- **Empreinte complète** : `--sha256` et `--md5` sont comparés en entier ; 8 hexadécimaux
  sont un préfixe, et il faut le dire (`--sha256-prefix`, `--md5-prefix`).
- **Gros fichiers** : lus par blocs de 8 Mio, avec un chevauchement de 64 Kio — aucune
  taille n'est sautée (un fichier de 66 Mo est lu, l'occurrence à sa fin est trouvée).
  Un candidat qui tombe sur une frontière de bloc est vu une fois.
- **UTF-16 avec BOM** : les octets bas sont balayés, les octets hauts vérifiés nuls.
- **Instantanés de `file-history`** (`~/.claude/file-history/<session>/<empreinte>@vN`, sans
  extension) : la copie qu'un outil maître garde d'un fichier avant de le réécrire. Lus quel
  que soit leur suffixe ; sans `--claude-root`, le dossier entier est lu avec les
  transcriptions, alors qu'il est hors de `~/.claude/projects` — six copies d'un fichier
  d'environnement y étaient sautées en silence (#5917). Tout autre fichier sans suffixe de
  la liste reste non lu, et n'est pas nommé : limite connue.

## 3. Contrat

- **La valeur n'est jamais affichée** et **jamais sur une ligne de commande** : elle est
  identifiée par son empreinte (`sha256` ou `md5`, préfixe accepté), et le caviardage la
  reçoit par l'environnement du processus (`--from-env`), le nom seul passant à la ligne
  de commande ; **la sortie de l'outil délégué est masquée avant d'être citée** ;
- **`--apply` par empreinte seule** : un siège qui ne détient pas la valeur peut caviarder
  ses propres traces. La valeur est reprise du fichier déjà lu — le candidat de forme dont
  l'empreinte correspond — et part au délégué par l'environnement ; jamais écrite. Un seul
  candidat distinct doit répondre : deux candidats de même empreinte (un préfixe de 8 hex
  peut tomber juste par hasard) = empreinte ambiguë, geste refusé, raison affichée ;
  préférer 16 hex ou plus (`value_source: recovered-from-traces` en JSON) ;
- **fichier à octet NUL** : compté et marqué (`nul_byte` en JSON, `[octet NUL …]` en
  texte) sur la surface `traces` ; il est **exclu** de la délégation — le délégué le
  refuserait — et nommé « compté, non réécrit » (`not_rewritten` en JSON) ; la
  vérification le voit encore, le code est `5` ;
- **relevé par défaut** : sans `--apply`, rien n'est écrit (code `3`) ;
- **écriture seulement sur les surfaces que la machine possède** ; une surface étrangère
  est signalée, jamais modifiée ;
- **aucune suppression** : le caviardage masque, il ne trie pas (décision user du
  06/12, cf. `redact-local-traces.md`) ;
- **« aucune occurrence » n'est dit que de ce qui a été lu** : tout ce qui n'a pas été
  mesuré — fichier illisible, racine absente, store non lu, contenu d'archive — est
  nommé (`NON MESURE` en texte, `unmeasured` en JSON) et le code de sortie n'est jamais
  `0` ;
- **racine du miroir** : `--shared-path`, sinon `ROOSYNC_SHARED_PATH` ; aucun chemin par
  défaut deviné, et une racine absente est non mesurée ;
- **le manifeste d'abord** : après un geste délégué, l'organe lit le **manifeste** du
  délégué avant de conclure. `written` dit ce que le délégué a écrit, `verified` dit ce
  qu'il a pu relire ; un fichier écrit et non relu sort `written-unverified` (le
  delegate a écrit `6`), un fichier dont l'état n'est pas établi sort `undetermined`.
  **« aucune occurrence » n'est dit que de ce que l'organe a lui-même relu** : un
  fichier délégué que sa passe de vérification n'a pas pu relire (disparu, illisible)
  sort `not_reread`, et le code de sortie est `5` — pas `6`. En JSON, sous `apply` :
  `written`, `verified`, `written_unverified`, `undetermined`, `not_reread`,
  `remaining`, `not_rewritten` ;
- **`--json`** : un seul document sur la sortie standard, y compris avec `--apply` ;
- le compte d'occurrences par formes est **fusionné** : deux formes peuvent matcher la
  même valeur au même endroit (un jeton hexadécimal est aussi un mot alphanumérique) ;
  sans fusion, une occurrence est comptée deux ou trois fois.

### Codes de sortie

| Code | Sens |
|---|---|
| `0` | aucune occurrence, et tout ce qui a été demandé a été lu : **la valeur elle-même a été cherchée** (`--secret-file`) |
| `1` | usage : argument manquant ou illisible |
| `2` | rien trouvé dans ce qui a été lu, mais au moins un élément n'a pas été mesuré (nommé) — **par empreinte seule, toujours** : une valeur de forme inconnue n'est pas vue, et 0 n'est pas une preuve |
| `3` | occurrences trouvées sur une surface possédée, rien n'a été écrit (relevé) |
| `4` | occurrences dans une surface qu'on ne possède pas : décision du propriétaire requise |
| `5` | `--apply` demandé : geste délégué en échec, ou vérification incomplète — un fichier délégué n'a pas pu être relu (`not_reread`), ou une occurrence reste. La sauvegarde du caviardage doit être restituée |
| `6` | occurrences caviardées et vérifiées sur les traces locales (le délégué a pu écrire sans relire : `written_unverified` nomme alors les fichiers concernés) |

Quand plusieurs s'appliquent : `5` > `4` > `3` > `6` > `2` > `0`.

**Un relevé par défaut (les cinq surfaces) ne rend donc jamais `0`** : `archives` et
`index` ne sont pas mesurables depuis un script local. `0` exige des surfaces toutes
mesurées — `--surface traces`, plus `--surface mirror` quand `ROOSYNC_SHARED_PATH` est
posée. **Et par empreinte seule, jamais non plus** : `0` suppose la valeur elle-même
cherchée.

## 4. Usage

```powershell
# relevé seul, par empreinte complète (aucune écriture)
python scripts/security/secret-trace-workflow.py --sha256 <empreinte>

# relevé avec la valeur (jamais en ligne de commande) : la valeur elle-même est cherchée
python scripts/security/secret-trace-workflow.py --secret-file C:/.../secret.txt

# sortie JSON, un seul document ; surfaces mesurées seulement
python scripts/security/secret-trace-workflow.py --secret-file C:/.../secret.txt --surface traces --surface mirror --json

# caviardage des traces locales + vérification par la même recherche
python scripts/security/secret-trace-workflow.py --secret-file C:/.../secret.txt --surface traces --apply --manifest <chemin>

# caviardage par empreinte seule (un siège qui ne détient pas la valeur) ; préfixe de 16 hex ou plus
python scripts/security/secret-trace-workflow.py --sha256-prefix <16 hex> --surface traces --apply --manifest <chemin>

# une seule transcription : les autres du dossier (sessions ouvertes comprises) ne sont ni lues ni touchées
python scripts/security/secret-trace-workflow.py --sha256-prefix <16 hex> --surface traces --claude-root <fichier.jsonl> --apply --manifest <chemin>

# les seuls instantanés de file-history (racine donnée : rien d'autre n'est lu)
python scripts/security/secret-trace-workflow.py --sha256-prefix <16 hex> --surface traces --claude-root ~/.claude/file-history --json

# un transcript au-delà des 64 Mo du délégué : la borne lui est transmise telle quelle
python scripts/security/secret-trace-workflow.py --secret-file C:/.../secret.txt --surface traces --apply --max-size-mb 200 --manifest <chemin>

# même geste, avec sauvegarde relue avant la première écriture (dossier vide, hors de tout dépôt)
python scripts/security/secret-trace-workflow.py --sha256-prefix <16 hex> --surface traces --claude-root <transcript> --apply --max-size-mb 700 --backup-dir D:/masquage-<date> --manifest <chemin>
```

**La sauvegarde porte la valeur** : la détruire dès que le recomptage lit 0. Un fichier de
N Mo est lu par blocs (8 Mio pour l'inventaire, 1 Mio pour le chemin en flux du délégué) :
la mémoire tient à un bloc, pas à N. Sur le disque, compter N Mo pour la sauvegarde et
N Mo pour le temporaire de réécriture, dans le dossier du fichier. Ne jamais lancer le
geste sur la transcription d'une session ouverte.

Surfaces sélectionnables : `--surface traces|mirror|archives|index|dm`. Autres options :
`--shape`, `--claude-root`, `--shared-path`, `--archives-dir`, `--dm-dir`,
`--block-size-mb`, `--max-size-mb`, `--backup-dir`, `--manifest`.

`--apply` passe au délégué la liste des fichiers porteurs, sauf ceux à octet NUL. Le
délégué garde ses propres refus (fichier suivi par git, source de clés vivante, lien,
trop gros pour lui — d'où `--max-size-mb`) : un fichier refusé reste porteur, la
vérification le voit et le code est `5`. Au-delà de 64 Mo, le délégué prend son **chemin
en flux** : le fichier n'est jamais tenu en mémoire, et le geste est atomique (fichier
temporaire à côté, puis remplacement).

## 5. Ce qui n'est pas mesuré, et le geste

Ces surfaces sont nommées `NON MESURE` à chaque relevé qui les demande.

| Surface | Pourquoi | Geste |
|---|---|---|
| Store PostgreSQL, index Qdrant | un script local n'atteint pas ces surfaces ; ils passent par les outils MCP | `roosync_indexing` (purge ciblée) puis vérification par `roosync_search` (procédure §3.4) |
| Archives 7z (locales et hors site) | une archive d'un siège pèse des dizaines de Gio décompressés | réécriture ou retrait de l'archive fautive (procédure §3.3) — décision du propriétaire du stockage |
| Messages RooSync | store GDrive + PG, miroir d'écriture | `roosync_messages(action:"amend")` si le destinataire n'a pas lu, sinon édition manuelle (procédure §6.2) |

Un secret **nu** (64 hex sans nom de variable) n'est pas masqué à l'indexation : la purge
explicite est requise. C'est le trou de couverture que la procédure de retrait documente
depuis le 11/09.

## 6. Rotation

L'organe ne décide pas. Une trace nettoyée ne remplace pas une rotation : si la valeur a
transité vers un provider externe ou vers un index avant les gardes, la considérer
exposé — décision rotation-vs-risque-accepté à l'ayant-cause et au mainteneur
(procédure §3.5).

## 7. Tests

`scripts/testing/python/test_secret_trace_workflow.py` et
`…_snapshots.py` — **43 cas**, stdlib `unittest`,
corps jetables, valeurs synthétiques ; le vrai script est lancé en sous-processus. Joué
en CI par `python3 -m unittest discover -s scripts/testing/python` (job
`scheduling-harness`). Chaque cas de la revue du 28/12 y est rejoué : valeur hors des
formes plantée trois fois, gros fichier lu par blocs, racine du miroir absente,
surfaces non mesurées. Les cas de #6011 (31/12/2026) rejouent le **vrai** délégué :
un délégué qui a écrit sans pouvoir relire (`6`), un délégué interrompu, un fichier
délégué que l'organe ne peut pas relire (`not_reread`, code `5`). Les cas de #6083
(01/01/2027) rejouent les deux sens : la valeur de 32 hex **en majuscules** est vue
par empreinte seule là où elle ne l'était pas, et une empreinte SHA-256 ou un SHA de
commit en majuscules **ne** sont **pas** des faux positifs ; un champ `*_SHA256_8`
n'est ni compté ni masqué ; et tout recompte à 0 par empreinte seule rend `2`, avec
`zero_is_proof` faux — les 6 cas nouveaux échouent sur la version 1.4.0 (mesuré).

---

**Voir aussi :** [`secret-withdrawal-procedure.md`](secret-withdrawal-procedure.md) ·
[`redact-local-traces.md`](redact-local-traces.md) ·
[`claude-transcript-archiving.md`](claude-transcript-archiving.md) ·
[`credential-read-guard.md`](credential-read-guard.md)
