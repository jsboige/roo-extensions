# Workflow de retrait d'un secret des traces

**Version :** 1.0.0
**Origine :** 28/12/2026 — lane `myia-ai-01:LivresAgités` ; le jeton MCP actif est
apparu en clair dans la sortie d'une commande de session (listage des routes REST
`/mcp`). Organe : `scripts/security/secret-trace-workflow.py`.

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
| 1. Inventaire | compte les occurrences **par empreinte** sur les surfaces qu'il peut atteindre : traces locales (transcriptions, journaux), miroir partagé des dashboards, archives de transcriptions, index sémantique, messages | la lane |
| 2. Plan | nomme, pour chaque surface, le geste qui convient et son propriétaire | l'ayant-cause |
| 3. Caviardage | **délègue** l'écriture locale à `redact-local-traces.py` (écriture atomique, manifeste, refus des fichiers suivis et des sources de clés vivantes). Aucune réécriture ici | la lane, avec `--apply` |
| 4. Vérification | recompte après geste ; doit tomber à zéro | la lane |
| 5. Rapport | ce qui a été trouvé, fait, et ce qui reste | la lane |

**L'organe ne réécrit pas de trace lui-même** : la caviardage des traces locales est
l'affaire de `redact-local-traces.py`, qui sait refuser ce qui doit l'être. Dupliquer
ce code serait une divergence de plus.

## 3. Contrat

- **La valeur n'est jamais affichée** et **jamais sur une ligne de commande** : elle est
  identifiée par son empreinte (`sha256` ou `md5`, préfixe accepté), et le caviardage la
  reçoit par l'environnement du processus (`--from-env`), le nom seul passant à la ligne
  de commande ;
- **relevé par défaut** : sans `--apply`, rien n'est écrit (code `3`) ;
- **écriture seulement sur les surfaces que la machine possède** ; une surface étrangère
  est signalée, jamais modifiée ;
- **aucune suppression** : le caviardage masque, il ne trie pas (décision user du
  06/12, cf. `redact-local-traces.md`) ;
- le compte d'occurrences est **fusionné** : deux formes de candidat peuvent matcher la
  même valeur au même endroit (un jeton hexadécimal est aussi un mot alphanumérique) ;
  sans fusion, une occurrence est comptée deux ou trois fois.

### Codes de sortie

| Code | Sens |
|---|---|
| `0` | aucune occurrence trouvée |
| `1` | usage : argument manquant ou illisible |
| `3` | occurrences trouvées, rien n'a été écrit (relevé) |
| `4` | occurrences dans une surface qu'on ne possède pas : décision du propriétaire requise |
| `5` | écriture faite, vérification en échec : la sauvegarde du caviardage doit être restituée |
| `6` | occurrences caviardées et vérifiées sur les traces locales |

## 4. Usage

```powershell
# relevé seul, par empreinte (aucune écriture)
python scripts/security/secret-trace-workflow.py --sha256-prefix 2bcd357f

# relevé avec la valeur (jamais en ligne de commande)
python scripts/security/secret-trace-workflow.py --secret-file C:/.../secret.txt

# caviardage des traces locales + vérification
python scripts/security/secret-trace-workflow.py --secret-file C:/.../secret.txt --apply
```

Surfaces sélectionnables : `--surface traces|mirror|archives|index|dm`.

## 5. Ce que l'organe ne mesure pas, et pourquoi

| Surface | Pourquoi | Geste |
|---|---|---|
| Store PostgreSQL, index Qdrant | un script local n'atteint pas ces surfaces ; ils passent par les outils MCP | `roosync_indexing` (purge ciblée) puis vérification par `roosync_search` (procédure §3.4) |
| Archives 7z (hors site) | une archive d'un siège pèse des dizaines de Gio décompressés | réécriture ou retrait de l'archive fautive (procédure §3.3) — décision du propriétaire du stockage |
| Messages RooSync | store GDrive + PG, miroir d'écriture | `roosync_messages(action:"amend")` si le destinataire n'a pas lu, sinon édition manuelle (procédure §6.2) |

Un secret **nu** (64 hex sans nom de variable) n'est pas masqué à l'indexation : la purge
explicite est requise. C'est le trou de couverture que la procédure de retrait documente
depuis le 11/09.

## 6. Rotation

L'organe ne décide pas. Une trace nettoyée ne remplace pas une rotation : si la valeur a
transité vers un provider externe ou vers un index avant les gardes, la considérer
exposée — décision rotation-vs-risque-accepté à l'ayant-cause et au mainteneur
(procédure §3.5).

---

**Voir aussi :** [`secret-withdrawal-procedure.md`](secret-withdrawal-procedure.md) ·
[`redact-local-traces.md`](redact-local-traces.md) ·
[`claude-transcript-archiving.md`](claude-transcript-archiving.md) ·
[`credential-read-guard.md`](credential-read-guard.md)
