#!/usr/bin/env python3
"""secret-trace-workflow.py - workflow complet de retrait d'un secret des traces.

Origine : 28/12/2026, lane LivresAgites - le jeton MCP actif est apparu en clair dans la
sortie d'une commande de session (listage des routes REST `/mcp`). Une mesure faite a
la main a d'abord conclu « une transcription, deux occurrences » ; l'inventaire complet
a montre **deux transcriptions, quatorze occurrences** - et les transcriptions sont
archivees hors site par `scripts/backup/backup-claude-transcripts.ps1`. Une trace n'est
donc pas un lieu : c'est un ensemble de copies, dont la plupart ne s'ecrivent pas de la
meme facon.

Ce que fait cet organe - il ne fait PAS ce que fait `redact-local-traces.py` :

1. **inventaire** des copies du secret, sur les surfaces qu'il peut atteindre :
   transcriptions et journaux locaux (outils maitres), miroir partage des dashboards
   RooSync, archives de transcriptions, captures du proxy ;
2. **plan** : pour chaque surface, le geste qui convient, celui qui la decohere et
   qui la decide - les surfaces que la machine ne possede pas ne sont signalees que ;
3. **caviardage delegue** : sur les traces locales, l'ecriture est confiee a
   `scripts/security/redact-local-traces.py` (deja eprouve : ecriture atomique,
   manifeste, refus des fichiers suivis et des sources de cles vivantes). Aucune
   reimplementation du caviardage ici. Ce qui a ete ecrit se lit dans le
   manifeste du delegue, jamais dans son seul code de sortie : un delegue sorti en
   erreur a pu ecrire avant d'echouer, et un fichier dont le manifeste n'etablit
   rien est mesure par cet organe (#6011) ;
4. **verification** : apres geste, on recompte avec la MEME recherche ; le compte doit
   tomber a zero. Mesurer, c'est lire : un fichier delegue que cette passe n'a pas
   lu (disparu, illisible) n'est pas verifie — code 5, il est nomme (`not_reread`) ;
5. **rapport** : ce qui a ete trouve, ce qui a ete fait, ce qui n'a pas ete mesure,
   ce qui reste a la main du proprietaire, avec le geste exact a executer.

Comment une occurrence est reconnue (depuis la revue du 28/12, PR #5909) :

* **valeur connue** (`--secret-file`) : la valeur elle-meme est cherchee - ses octets
  litteraux, plus sa forme echappee JSON - par recherche directe, et **sans les formes
  generiques** : un candidat de forme ne compte que si son empreinte est celle de la
  valeur, c'est donc la valeur elle-meme, deja trouvee. Une valeur dont la forme
  n'est pas dans la liste des motifs est donc trouvee, et la verification apres
  `--apply` utilise cette meme recherche ;
* **empreinte seule** (`--sha256`, `--md5`, ou leur prefixe) : les candidats sont les
  formes generiques (hex de 32 caracteres sans distinction de casse, alnum de 32, JWT,
  `clé = valeur`), retenus si leur empreinte correspond (#6083 : une valeur que ces
  formes ne lisent pas n'est pas vue). Une empreinte complete est comparee **en
  entier** ; 8 hex = un prefixe, et il faut le dire (`--sha256-prefix`). Avec
  `--apply`, la valeur est reprise du fichier lu (le candidat dont l'empreinte
  correspond) et part au delegue par l'environnement ; deux candidats distincts de
  meme empreinte = refus, raison affichee. Des qu'un candidat repond, releve compris,
  c'est la valeur elle-meme qui est cherchee ensuite. Un recompte a 0 rend le code `2`, jamais
  `0` : les formes generiques sont tout ce qui a ete lu, et la limite va aussi au
  code de sortie et au JSON (`zero_is_proof`), pas seulement au rapport - un script
  ne lit pas ce 0 comme une preuve (#6083) ;
* **gros fichiers** : lus par blocs avec chevauchement (aucune taille n'est sautee) ;
  le delegue a sa propre borne (64 Mo) - `--max-size-mb` lui en transmet une autre ;
  au-dela de son seuil de flux (64 Mo) il lit, ecrit et relit un fichier par blocs,
  sans en tenir le contenu en memoire (#6011) ;
* **fichier a octet NUL** : compte et marque, exclu de la delegation (le delegue le
  refuserait) - « compte, non reecrit », et la verification le voit encore ;
* **UTF-16 avec BOM** : les octets bas sont balayes, les octets hauts verifies nuls ;
* **instantanes de `file-history`** (`<empreinte>@vN`, sans extension) : la copie qu'un
  outil maitre garde d'un fichier avant de le reecrire. Lus quel que soit leur suffixe ;
  sans `--claude-root`, le dossier entier est lu avec les transcriptions - il est hors
  de `~/.claude/projects`, et six copies d'un fichier d'environnement y ont ete sautees
  en silence (#5917) ;
* **tout ce qui n'a pas ete mesure est nomme** (fichier illisible, racine absente,
  store non lu, contenu d'archive) et la sortie n'est jamais 0 dans ce cas : « aucune
  occurrence » n'est dit que de ce qui a ete lu.

Regles que l'organe s'impose :

* la valeur du secret **n'est jamais affichee** et **n'est jamais mise sur une ligne de
  commande** : elle est identifiee par son empreinte (sha256 ou md5), et le caviardage
  recoit la valeur par l'environnement du processus (le nom seul passe) ; la sortie du
  delegue est masquee avant d'etre citee ;
* aucune ecriture hors `--apply` ; le caviardage local est delegue a l'organe qui
  sait refuser ce qui doit l'etre (fichier suivi par git, source de cles vivante,
  lien, fichier trop gros) ;
* une surface qu'on ne possede pas est signalee, jamais modifiee : la decision
  rotation-vs-risque-appuye appartient a l'ayant-cause et au mainteneur ;
* racine du miroir : `--shared-path`, sinon `ROOSYNC_SHARED_PATH` (absent, ou racine
  absente = non mesure, nomme) - jamais de chemin par defaut devine.

Codes de sortie :

| Code | Sens |
|---|---|
| `0` | aucune occurrence, et tout ce qui a ete demande a ete lu : la valeur elle-meme a ete cherchee (`--secret-file`) |
| `1` | usage : argument manquant ou illisible |
| `2` | rien trouve dans ce qui a ete lu, mais au moins un element n'a pas ete mesure (nomme) - par empreinte seule, TOUJOURS : une valeur de forme inconnue n'est pas vue |
| `3` | occurrences trouvees sur une surface possedee, rien n'a ete ecrit |
| `4` | occurrences dans une surface qu'on ne possede pas : decision du proprietaire requise |
| `5` | `--apply` demande, geste delegue en echec ou verification en echec : la sauvegarde du caviardage doit etre restituee |
| `6` | occurrences caviardees et verifiees sur les traces locales (relues par le delegue, ou par cet organe quand le delegue n'a pas pu) |

Precedence quand plusieurs s'appliquent : `5` > `4` > `3` > `6` > `2` > `0`.

Usage :

    # releve (aucune ecriture)
    python scripts/security/secret-trace-workflow.py --sha256 <empreinte complete>

    # releve avec la valeur (cherchee elle-meme), pour le caviardage
    python scripts/security/secret-trace-workflow.py --secret-file C:/.../secret.txt

    # caviardage des traces locales + verification
    python scripts/security/secret-trace-workflow.py --secret-file C:/.../secret.txt --apply

Detail : docs/harness/reference/secret-trace-workflow.md
Retrait d'un secret publie sur un dashboard : docs/harness/reference/secret-withdrawal-procedure.md
Tests : scripts/testing/python/test_secret_trace_workflow*.py (joues en CI)
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

VERSION = "1.7.0"

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
DELEGATE = HERE / "redact-local-traces.py"
ENV_NAME = "SCRUB_WORKFLOW_SECRET"
SHARED_ENV = "ROOSYNC_SHARED_PATH"
BLOCK_BYTES_DEFAULT = 8 * 1024 * 1024
MIN_BLOCK_BYTES = 1024
# Un candidat (forme + prefixe « cle = ») tient dans quelques centaines d'octets ; le
# chevauchement est large pour qu'aucun ne soit coupe par une frontiere de bloc.
OVERLAP_BYTES = 65536
MASK = "[REDACTED]"
NUL_CHUNK_BYTES = 1024 * 1024
TRACE_SUFFIXES = {".jsonl", ".md", ".json", ".txt", ".log"}
# Instantane `file-history` (`<empreinte>@vN`) : la copie qu'un outil maitre garde d'un
# fichier avant de le reecrire. Sans extension, il passait le filtre par suffixe (#5917).
SNAPSHOT_NAME_RX = re.compile(r"@v\d+$")

# Formes de candidats : un jeton hexadecimal, une cle alphanumerique, un JWT,
# une valeur qui suit un nom de variable ou un en-tete.
#
# Par empreinte seule, ces formes sont les seuls candidats : ce qu'elles ne lisent
# pas n'est pas vu, et le recompte rend 0. « hex » ne lisait que les minuscules et
# « alnum » demandait 40 caracteres (#6083) : une valeur de 32 hex en majuscules
# n'etait vue que par « cle = valeur », donc pas derriere un nom qui continue apres
# `API_KEY` - comptee 1 sur 2 sur un vrai siege, et `--apply` rendait « masque et
# verifie » avec la valeur encore la. Le plancher est 32 pour les deux, et « hex »
# se lit sans distinction de casse.
SHAPES = {
    "hex": r"(?<![0-9a-fA-F])[0-9a-fA-F]{32,128}(?![0-9a-fA-F])",
    "alnum": r"(?<![A-Za-z0-9_\-])[A-Za-z0-9_\-]{32,120}(?![A-Za-z0-9_\-])",
    "jwt": r"(?<![A-Za-z0-9_\-])eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_\-])",
    "kv": r"(?i)(?:bearer|token|api[_-]?key|apikey|secret)[\s:=]+([A-Za-z0-9_\-\.]{20,120})",
}
SHAPE_RX = {name: re.compile(pattern.encode("ascii")) for name, pattern in SHAPES.items()}

# Surfaces : `owned` = la machine peut reecrire ; sinon on signale et on nomme le geste.
SURFACES = {
    "traces": {
        "owned": True,
        "desc": "traces locales des outils maitres (transcriptions Claude Code, journaux)",
        "gesture": "caviardage delegue a redact-local-traces.py",
    },
    "mirror": {
        "owned": False,
        "desc": "miroir partage des dashboards RooSync (et son miroir PostgreSQL)",
        "gesture": "roosync_dashboard(action:\"scrub\", type:<global|machine|workspace>) — "
                   "puis relecture ; le store suit par dual-write",
    },
    "archives": {
        "owned": False,
        "desc": "archives de transcriptions (7z local et hors site)",
        "gesture": "reecriture ou retrait des archives fautives (procedure §3.3) — "
                   "decision du proprietaire du stockage",
    },
    "index": {
        "owned": False,
        "desc": "index semantique Qdrant et tachees synthetiques de condensation",
        "gesture": "roosync_indexing (garbage_scan / cleanup cible) puis verification par "
                   "roosync_search (procedure §3.4) — une valeur nue n'est pas masquee "
                   "a l'indexation",
    },
    "dm": {
        "owned": False,
        "desc": "messages RooSync (emis, recus, pieces jointes)",
        "gesture": "roosync_messages(action:\"amend\") si le destinataire n'a pas lu, "
                   "sinon edition manuelle du fichier du store (procedure §6.2)",
    },
}


# --------------------------------------------------------------------------- cible
def literal_needles(value):
    """Formes sous lesquelles la valeur connue peut se trouver dans un fichier :
    les octets litteraux, et la forme echappee d'un document JSON."""
    out = []
    for text in (value,
                 json.dumps(value, ensure_ascii=False)[1:-1],
                 json.dumps(value, ensure_ascii=True)[1:-1]):
        raw = text.encode("utf-8")
        if raw and raw not in out:
            out.append(raw)
    return out


def digests(raw):
    return {"sha256": hashlib.sha256(raw).hexdigest(), "md5": hashlib.md5(raw).hexdigest()}


def target_label(target):
    return target.get("label") or ("%s:%s" % (target["algo"], target["match"][:12]))


def matches(candidate, target):
    """Une forme generique ne compte que si son empreinte correspond. `match` porte
    l'empreinte COMPLETE quand elle a ete donnee, le prefixe seulement en mode
    `--sha256-prefix` / `--md5-prefix`."""
    return digests(candidate)[target["algo"]].startswith(target["match"])


def scan_bytes(data, target, shapes):
    """Occurrences dans un tampon d'octets, intervalles fusionnes.

    - valeur connue : la valeur elle-meme est cherchee (octets litteraux et forme
      echappee JSON) ; les formes generiques ne sont pas lancees - un candidat de
      forme ne compte que si son empreinte est celle de la valeur, c'est donc la
      valeur elle-meme, deja trouvee (mesure : formes ~9 Mo/s, recherche litterale
      plusieurs centaines de Mo/s) ;
    - empreinte seule : les formes generiques sont les seuls candidats, retenus si
      leur empreinte correspond ;
    - deux formes peuvent matcher le meme endroit (un jeton hexadecimal est aussi un
      mot alphanumerique, et il peut suivre « Bearer ») : les intervalles qui se
      chevauchent sont fusionnes, le plus long gagne - sinon une occurrence est
      comptee deux ou trois fois."""
    found = []
    for needle in target.get("needles", ()):
        start = data.find(needle)
        while start != -1:
            found.append((start, start + len(needle), needle))
            start = data.find(needle, start + 1)
    for shape in (shapes if not target.get("needles") else ()):
        rx = SHAPE_RX[shape]
        for m in rx.finditer(data):
            if rx.groups:
                value = m.group(1)
                if not value:
                    continue
                start, end = m.start(1), m.end(1)
            else:
                value = m.group(0)
                start, end = m.start(0), m.end(0)
            if matches(value, target):
                found.append((start, end, value))
    found.sort(key=lambda item: (item[0], -item[1]))
    merged = []
    for start, end, value in found:
        if merged and start < merged[-1][1]:
            continue
        merged.append((start, end, value))
    return merged


def scan_file(path, target, shapes, block_bytes, values=None):
    """Compte les occurrences d'un fichier. Lu par blocs avec chevauchement : aucune
    taille n'est sautee. Un candidat qui tombe sur une frontiere de bloc est vu dans
    le bloc suivant (le chevauchement le contient) ; un candidat deja compte - entier
    avant la frontiere - n'est pas recompte.

    UTF-16 avec BOM : les octets bas sont balayes comme un flux de texte, et les
    octets hauts de chaque candidat doivent etre nuls (texte ASCII en UTF-16).

    `values` (ensemble) recoit les octets de chaque candidat compte : de quoi reprendre
    une valeur connue par son empreinte seule (recover_value)."""
    block = max(MIN_BLOCK_BYTES, int(block_bytes))
    block -= block % 2
    with open(path, "rb") as fh:
        head = fh.read(4)
        fh.seek(0)
        encoding = None
        if head[:4] != b"\xff\xfe\x00\x00":          # UTF-32 LE : laisse brut
            if head[:2] == b"\xff\xfe":
                encoding = "le"
            elif head[:2] == b"\xfe\xff":
                encoding = "be"
        if encoding:
            fh.read(2)                               # le BOM
        total = 0
        boundary = 0                                 # octets de vue deja parcourus
        carry_low = b""
        carry_high = b""
        while True:
            chunk = fh.read(block)
            if not chunk:
                break
            if encoding:
                chunk = chunk[:len(chunk) - (len(chunk) % 2)]
                if not chunk:
                    break
                if encoding == "le":
                    low, high = chunk[0::2], chunk[1::2]
                else:
                    low, high = chunk[1::2], chunk[0::2]
            else:
                low, high = chunk, None
            data = carry_low + low
            high_data = (carry_high + high) if encoding else None
            base = boundary - len(carry_low)
            for start, end, value in scan_bytes(data, target, shapes):
                if base + end <= boundary:
                    continue                         # deja vu dans le bloc precedent
                if high_data is not None and any(high_data[start:end]):
                    continue                         # octet haut non nul : pas du texte UTF-16
                total += 1
                if values is not None:
                    values.add(value)
            boundary += len(low)
            carry_low = data[-OVERLAP_BYTES:]
            if encoding:
                carry_high = high_data[-OVERLAP_BYTES:]
        return total


def iter_files(root, suffixes):
    """Les fichiers a lire sous une racine. Une racine qui EST un fichier est ce
    fichier-la : `rglob` ne rend rien sur un fichier, et la passe repondait « aucune
    occurrence » sans avoir rien lu (30/12/2026). Un instantane `file-history` est lu
    quel que soit `suffixes` : il n'a pas d'extension (#5917)."""
    root = Path(root)
    if not root.exists():
        return
    if root.is_file():
        yield root
        return
    for path in sorted(root.rglob("*")):
        if path.is_file() and (not suffixes or path.suffix.lower() in suffixes
                               or SNAPSHOT_NAME_RX.search(path.name)):
            yield path


# --------------------------------------------------------------------------- surfaces
def _new_result(name, owned, root):
    # `read` : les fichiers LUS — de quoi dire, apres un geste, lequel ne l'a pas ete.
    return {"surface": name, "owned": owned, "root": str(root),
            "hits": [], "scanned": 0, "unmeasured": [], "read": []}


def _unmeasured(result, item, reason):
    result["unmeasured"].append({"item": str(item), "reason": reason})


def _scan_tree(result, root, suffixes, target, shapes, block_bytes):
    root = Path(root)
    if not root.exists():
        _unmeasured(result, root, "racine absente : rien n'a ete lu ici")
        return
    for path in iter_files(root, suffixes):
        try:
            count = scan_file(path, target, shapes, block_bytes)
        except OSError as exc:
            _unmeasured(result, path, "illisible : %s" % (exc.strerror or exc.__class__.__name__))
            continue
        result["scanned"] += 1
        result["read"].append(str(path))
        if count:
            result["hits"].append({"path": str(path), "count": count})


def holds_nul(path):
    """Un octet NUL quelque part : le delegue refuse de reecrire ce fichier (binaire,
    UTF-16 sans BOM). Lu par blocs - un NUL tient sur un octet, aucune frontiere a
    chevaucher."""
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(NUL_CHUNK_BYTES)
            if not chunk:
                return False
            if b"\x00" in chunk:
                return True


def surface_traces(args, target):
    root = Path(args.claude_root).expanduser()
    result = _new_result("traces", True, root)
    _scan_tree(result, root, TRACE_SUFFIXES, target, args.shapes, args.block_bytes)
    # Racine des transcriptions prise par defaut : les instantanes de file-history, son
    # voisin, sont lus avec elle. Racine donnee (`--claude-root`) : elle seule.
    snapshots = getattr(args, "file_history_root", None)
    if snapshots and Path(snapshots).is_dir():
        result["snapshots_root"] = str(snapshots)
        _scan_tree(result, snapshots, TRACE_SUFFIXES, target, args.shapes, args.block_bytes)
    # Seule la surface traces est reecrite par le delegue : un fichier porteur a octet
    # NUL y est compte (il l'a deja ete) et marque - il ne sera pas reecrit. Un hit
    # sans la cle est sain ; `None` = verifie impossible, nomme dans unmeasured.
    for hit in result["hits"]:
        try:
            if holds_nul(hit["path"]):
                hit["nul_byte"] = True
        except OSError as exc:
            hit["nul_byte"] = None
            _unmeasured(result, hit["path"], "octet NUL non verifie : %s"
                        % (exc.strerror or exc.__class__.__name__))
    return result


def shared_root(args):
    """Racine partagee : `--shared-path`, sinon `ROOSYNC_SHARED_PATH`. Aucun chemin
    par defaut devine. Rend (chemin, None) ou (None, raison non mesuree)."""
    if args.shared_path:
        return Path(args.shared_path).expanduser(), None
    env = os.environ.get(SHARED_ENV)
    if not env:
        return None, "%s absent et --shared-path non fourni : racine du miroir inconnue" % SHARED_ENV
    return Path(env).expanduser(), None


def surface_mirror(args, target):
    shared, reason = shared_root(args)
    result = _new_result("mirror", False, shared or "(non configure)")
    if shared is None:
        _unmeasured(result, SHARED_ENV, reason)
        return result
    root = shared / "dashboards"
    result["root"] = str(root)
    _scan_tree(result, root, {".md", ".json", ".jsonl", ".txt"},
               target, args.shapes, args.block_bytes)
    return result


def surface_archives(args, target):
    """Couverture seulement : le contenu d'une archive 7z n'est pas scanne ici (des
    dizaines de Gio decompresses sur un siege). Chaque archive vue est nommee comme
    non mesuree ; le contenu se scanne a la demande, membre par membre."""
    root = Path(args.archives_dir).expanduser() if args.archives_dir else None
    result = _new_result("archives", False, root or "(non configure)")
    result["archives"] = []
    if root is None:
        _unmeasured(result, "--archives-dir", "non fourni : contenu des archives non mesure")
        return result
    if not root.exists():
        _unmeasured(result, root, "dossier absent")
        return result
    for path in sorted(root.rglob("*.7z")):
        result["archives"].append({"path": str(path), "size": path.stat().st_size})
        _unmeasured(result, path, "contenu de l'archive non lu (couverture seule)")
    result["scanned"] = len(result["archives"])
    return result


def surface_index(args, target):
    """L'index semantique et le store ne sont pas lisibles depuis un script local :
    ils passent par les outils MCP. L'organe le dit plutot que de le deviner."""
    result = _new_result("index", False, "(store PG + Qdrant — via outils MCP)")
    _unmeasured(result, "store PostgreSQL + index Qdrant",
                "pas atteignable depuis un script local : roosync_indexing puis roosync_search")
    return result


def surface_dm(args, target):
    root = Path(args.dm_dir).expanduser() if args.dm_dir else None
    result = _new_result("dm", False, root or "(store RooSync — via outils MCP)")
    if root is None:
        _unmeasured(result, "messages RooSync",
                    "pas atteignable depuis un script local (--dm-dir non fourni) : "
                    "roosync_messages(action:\"amend\")")
        return result
    _scan_tree(result, root, {".json"}, target, args.shapes, args.block_bytes)
    return result


BUILDERS = {
    "traces": surface_traces,
    "mirror": surface_mirror,
    "archives": surface_archives,
    "index": surface_index,
    "dm": surface_dm,
}


# --------------------------------------------------------------------------- delegation
def recover_value(hits, target, shapes, block_bytes):
    """Empreinte seule : la valeur est reprise du fichier deja lu. Chaque candidat
    d'une forme dont l'empreinte correspond est rendu par scan_bytes (les formes ne
    produisent que de l'ASCII, 20 caracteres ou plus) ; il faut qu'un SEUL candidat
    distinct reponde - deux candidats de meme empreinte, c'est une empreinte ambigue
    (un prefixe de 8 hex peut tomber juste par hasard), on refuse.
    Rend (valeur, None) ou (None, raison) ; la valeur ne s'ecrit nulle part."""
    values = set()
    for hit in hits:
        scan_file(hit["path"], target, shapes, block_bytes, values=values)
    if not values:
        return None, "aucun candidat retrouve dans les fichiers lus"
    if len(values) > 1:
        return None, ("%d candidats distincts repondent a cette empreinte : empreinte ambigue, "
                      "donner un prefixe plus long ou --secret-file" % len(values))
    return values.pop().decode("utf-8"), None


def delegate_redaction(paths, value, manifest_path, max_size_mb=None, backup_dir=None):
    """Le caviardage des traces locales est fait par redact-local-traces.py : cet
    organe n'ecrit pas de trace. La valeur passe par l'environnement du processus
    (le nom seul sur la ligne de commande). `max_size_mb` : borne de taille transmise
    au delegue ; sans elle, il garde la sienne (64 Mo par defaut). `backup_dir` : le
    delegue y copie et relit chaque fichier avant la premiere ecriture, et le retablit
    si une occurrence reste."""
    if not Path(DELEGATE).exists():
        raise SystemExit("organe de caviardage absent : %s" % DELEGATE)
    env = dict(os.environ)
    env[ENV_NAME] = value
    cmd = [sys.executable, str(DELEGATE), "--from-env", ENV_NAME]
    if max_size_mb:
        cmd.extend(["--max-size-mb", str(max_size_mb)])
    if backup_dir:
        cmd.extend(["--backup-dir", str(backup_dir)])
    cmd.extend(paths)
    cmd.extend(["-Apply", "--manifest", str(manifest_path)])
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    return proc.returncode, proc.stdout, proc.stderr


def manifest_facts(manifest_path, expected=()):
    """Ce que le manifeste etablit du geste, fichier par fichier, pour les chemins
    delegues (`expected`).

    Le code de sortie du delegue ne dit pas tout : un delegue qui a ecrit puis
    n'a pas pu se relire sort en erreur, et dire « rien ecrit » serait faux
    (#6011). C'est le manifeste qui fait foi — lui seul sait ce qui a ete
    reecrit. Rien n'est etabli pour un fichier dont le manifeste ne porte pas la
    reponse (`undetermined`) : manifeste absent, geste interrompu, ou d'une
    autre version. Un tel fichier n'est JAMAIS lu « rien ecrit » — il est a
    mesurer par celui qui appelle."""
    try:
        data = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        files = [f for f in data.get("files") or [] if isinstance(f, dict)]
    except (OSError, ValueError, AttributeError):
        files = []
    entries = {str(f.get("path")): f for f in files}
    facts = {"written": False, "written_unverified": [], "undetermined": []}
    for path in expected:
        entry = entries.get(str(path))
        if entry is None or entry.get("written") is None:
            facts["undetermined"].append(str(path))
        elif entry["written"]:
            facts["written"] = True
            if not entry.get("verified"):
                facts["written_unverified"].append(str(path))
    return facts


# --------------------------------------------------------------------------- rapport
def scrub_text(text, target, shapes):
    """Masque la valeur connue (et ses formes echappees) et toute forme dont l'empreinte
    correspond, avant de citer la sortie d'un outil delegue."""
    raw = text.encode("utf-8")
    for needle in target.get("needles", ()):
        raw = raw.replace(needle, MASK.encode("ascii"))
    for start, end, _value in reversed(scan_bytes(raw, target, shapes)):
        raw = raw[:start] + MASK.encode("ascii") + raw[end:]
    return raw.decode("utf-8", "replace")


def total_hits(results):
    return sum(hit["count"] for res in results for hit in res["hits"])


def unmeasured_items(results):
    return [{"surface": res["surface"], "item": item["item"], "reason": item["reason"]}
            for res in results for item in res["unmeasured"]]


def print_inventory(results, target):
    print("=== traces : %s ===" % target_label(target))
    for res in results:
        spec = SURFACES[res["surface"]]
        flag = "possession" if res["owned"] else "SIGNALE"
        print("-- %-9s [%s] %s (lus : %d fichier(s))" % (res["surface"], flag, res["root"],
                                                         res["scanned"]))
        if res.get("snapshots_root"):
            print("   dont les instantanes de file-history : %s" % res["snapshots_root"])
        for hit in res["hits"]:
            note = "  [octet NUL : le delegue ne reecrira pas]" if hit.get("nul_byte") else ""
            print("   %-4d occurrence(s)  %s%s" % (hit["count"], hit["path"], note))
        for item in res["unmeasured"]:
            print("   NON MESURE  %s - %s" % (item["item"], item["reason"]))
    print("geste par surface :")
    for name, spec in SURFACES.items():
        print("   %-9s : %s" % (name, spec["gesture"]))


def print_plan(results):
    print("=== plan ===")
    for res in results:
        if not res["hits"] and not res["unmeasured"]:
            continue
        spec = SURFACES[res["surface"]]
        print("-- %s : %s" % (res["surface"], spec["gesture"]))


def print_summary(results, code, digest_only):
    files = sum(res["scanned"] for res in results)
    unmeasured = unmeasured_items(results)
    print("=== bilan ===")
    print("lu : %d fichier(s) ; occurrences : %d ; elements non mesures : %d ; code de sortie : %d"
          % (files, total_hits(results), len(unmeasured), code))
    if code == 0:
        print("aucune occurrence : tout ce qui a ete demande a ete lu")
    elif code == 2:
        if unmeasured:
            print("aucune occurrence dans ce qui a ete lu ; %d element(s) non mesure(s) - "
                  "voir NON MESURE ci-dessus" % len(unmeasured))
        if digest_only:
            print("0 par empreinte seule n'est pas une preuve : une valeur de forme inconnue n'est "
                  "pas vue - voir LIMITE ; pour chercher la valeur elle-meme : --secret-file")


def exit_code(results, written, apply_failed, digest_only=False):
    if apply_failed:
        return 5
    if any(not res["owned"] and res["hits"] for res in results):
        return 4
    if any(res["hits"] for res in results) and not written:
        return 3
    if written:
        return 6
    if unmeasured_items(results):
        return 2
    # Par empreinte seule, « 0 » n'est dit que des formes generiques. Cette limite
    # etait ecrite dans le rapport et le code restait 0 : sur un vrai siege, neuf
    # fichiers porteurs ont repondu « 0 occurrence, code 0 » (#6083). Elle va aussi
    # au code de sortie - un script ne lit pas ce 0 comme une preuve.
    return 2 if digest_only else 0


# --------------------------------------------------------------------------- CLI
class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        sys.stderr.write("%s: erreur: %s\n" % (self.prog, message))
        raise SystemExit(1)


def build_target(args):
    """Cible de recherche, ou (None, message d'usage)."""
    if args.secret_file:
        try:
            value = Path(args.secret_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            return None, "fichier de secret illisible : %s" % exc
        if not value:
            return None, "fichier de secret vide"
        digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
        return {"algo": "sha256", "match": digest, "label": "sha256:" + digest[:12],
                "needles": literal_needles(value), "value": value}, None
    if args.sha256 or args.md5:
        algo, raw = ("sha256", args.sha256) if args.sha256 else ("md5", args.md5)
        digest = raw.strip().lower()
        want = 64 if algo == "sha256" else 32
        if len(digest) != want or any(c not in "0123456789abcdef" for c in digest):
            return None, "%s complet attendu : %d caracteres hexadecimaux (recu %d)" % (
                algo, want, len(digest))
        return {"algo": algo, "match": digest, "label": "%s:%s" % (algo, digest[:12]),
                "needles": []}, None
    if args.sha256_prefix or args.md5_prefix:
        algo = "sha256" if args.sha256_prefix else "md5"
        prefix = (args.sha256_prefix or args.md5_prefix).strip().lower()
        want = 64 if algo == "sha256" else 32
        if len(prefix) < 8 or len(prefix) > want or any(
                c not in "0123456789abcdef" for c in prefix):
            return None, "prefixe %s : 8 a %d caracteres hexadecimaux" % (algo, want)
        return {"algo": algo, "match": prefix, "label": "%s:%s (prefixe)" % (algo, prefix[:12]),
                "needles": []}, None
    return None, "il faut --secret-file, ou --sha256/--md5 (complet) ou leur prefixe"


def main(argv=None):
    parser = _Parser(description="inventaire et retrait d'un secret des traces")
    parser.add_argument("--secret-file", help="fichier contenant le secret (jamais en ligne de commande)")
    parser.add_argument("--sha256", help="sha256 complet du secret (64 hex)")
    parser.add_argument("--md5", help="md5 complet du secret (32 hex)")
    parser.add_argument("--sha256-prefix", help="prefixe du sha256 (8 caracteres minimum)")
    parser.add_argument("--md5-prefix", help="prefixe du md5 (8 caracteres minimum)")
    parser.add_argument("--shape", action="append", choices=sorted(SHAPES))
    parser.add_argument("--surface", action="append", choices=sorted(BUILDERS))
    parser.add_argument("--claude-root", default=None,
                        help="dossier des transcriptions, ou UNE transcription (defaut : "
                             "~/.claude/projects, plus les instantanes de file-history, son "
                             "voisin ; racine donnee : elle seule)")
    parser.add_argument("--shared-path", help="racine partagee RooSync (defaut : ROOSYNC_SHARED_PATH)")
    parser.add_argument("--archives-dir")
    parser.add_argument("--dm-dir")
    parser.add_argument("--block-size-mb", type=float, default=BLOCK_BYTES_DEFAULT / (1024 * 1024),
                        help="taille de lecture par blocs (les gros fichiers sont lus par blocs, "
                             "jamais sautes)")
    parser.add_argument("--manifest", help="manifeste du caviardage delegue (defaut : dossier temporaire)")
    parser.add_argument("--max-size-mb",
                        help="taille maximale (Mo) des fichiers que le delegue reecrit, transmise "
                             "telle quelle ; sans lui, le delegue garde la sienne (64 Mo)")
    parser.add_argument("--backup-dir",
                        help="avec --apply : dossier vide ou absent, hors de tout depot, ou le "
                             "delegue sauvegarde et relit chaque fichier avant d'ecrire. Il PORTE "
                             "la valeur : le detruire apres verification")
    parser.add_argument("--apply", action="store_true", help="caviarder les traces locales")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.claude_root is None:
        root = Path.home() / ".claude" / "projects"
        args.claude_root = str(root)
        args.file_history_root = str(root.parent / "file-history")
    else:
        args.file_history_root = None

    if args.block_size_mb <= 0:
        sys.stderr.write("--block-size-mb doit etre positif\n")
        return 1
    if args.max_size_mb is not None:
        try:
            if float(args.max_size_mb) <= 0:
                raise ValueError
        except ValueError:
            sys.stderr.write("--max-size-mb doit etre un nombre positif\n")
            return 1
    if args.backup_dir and not args.apply:
        sys.stderr.write("--backup-dir ne vaut qu'avec --apply\n")
        return 1
    args.block_bytes = max(MIN_BLOCK_BYTES, int(args.block_size_mb * 1024 * 1024))

    target, usage = build_target(args)
    if target is None:
        sys.stderr.write(usage + "\n")
        return 1

    args.shapes = args.shape or ["hex", "alnum", "jwt", "kv"]
    surfaces = args.surface or list(BUILDERS)

    results = [BUILDERS[name](args, target) for name in surfaces]

    # Empreinte seule : des qu'un candidat repond, la valeur est connue, et c'est elle
    # qui est cherchee. Les formes n'en voyaient qu'une partie (pas de valeur collee a
    # un `_`, ni de valeur courte sans mot-cle devant) : le compte etait partiel, et
    # `--apply` disait « plus aucune occurrence » de ce que les formes ne lisent pas.
    recovered, why = None, None
    if not target["needles"]:
        seen = [hit for res in results for hit in res["hits"]]
        if seen:
            try:
                recovered, why = recover_value(seen, target, args.shapes, args.block_bytes)
            except OSError as exc:
                why = "fichier illisible : %s" % (exc.strerror or exc.__class__.__name__)
        if recovered is not None:
            target = dict(target, value=recovered, needles=literal_needles(recovered))
            results = [BUILDERS[name](args, target) for name in surfaces]

    # --- gesture local
    written = False
    apply_failed = False
    apply_info = None
    apply_lines = []
    if args.apply:
        traces = next((res for res in results if res["surface"] == "traces"), None)
        value = target.get("value")
        value_source = "recovered-from-traces" if recovered is not None else (
            "given" if value is not None else None)
        if traces is None:
            apply_lines.append("-- caviardage non tente : surface traces non demandee")
        elif not traces["hits"]:
            apply_lines.append("-- caviardage : rien a caviarder dans les traces lues")
        else:
            held = [hit for hit in traces["hits"] if hit.get("nul_byte")]
            todo = [hit for hit in traces["hits"] if not hit.get("nul_byte")]
            not_rewritten = [{"path": hit["path"], "count": hit["count"], "reason": "octet NUL"}
                             for hit in held]
            for hit in held:
                apply_lines.append("-- compte, non reecrit (octet NUL : le delegue refuse) : %s - "
                                   "%d occurrence(s)" % (hit["path"], hit["count"]))
            if not todo:
                apply_lines.append("-- caviardage non tente : tout fichier porteur a un octet NUL")
                apply_failed = True
                apply_info = {"requested": True, "delegated_exit": None, "manifest": None,
                              "written": False, "verified": False, "remaining": traces["hits"],
                              "output": [], "value_source": value_source, "not_rewritten": not_rewritten,
                              "written_unverified": [], "undetermined": [], "not_reread": []}
            else:
                if value is None:
                    apply_lines.append("-- caviardage impossible : la valeur n'est pas connue "
                                       "(empreinte seule) - %s" % why)
                else:
                    if recovered is not None:
                        apply_lines.append("-- empreinte seule : valeur reprise des traces lues "
                                           "(jamais ecrite), passee au delegue par l'environnement")
                    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                    manifest = Path(args.manifest) if args.manifest else (
                        Path(os.environ.get("TEMP", ".")) / ("secret-trace-workflow-%s.json" % stamp))
                    delegated = [hit["path"] for hit in todo]
                    code, out, err = delegate_redaction(delegated, value, manifest,
                                                        args.max_size_mb, args.backup_dir)
                    apply_lines.append("-- caviardage delegue : code %d (manifeste : %s)" % (code, manifest))
                    apply_lines.append("-- sauvegarde : %s" % (
                        "%s - elle porte la valeur, a detruire apres verification" % args.backup_dir
                        if args.backup_dir else "aucune (--backup-dir non donne)"))
                    quoted = []
                    for line in ((out or "") + (err or "")).splitlines()[-8:]:
                        masked = scrub_text(line, target, args.shapes)
                        quoted.append(masked)
                        apply_lines.append("   " + masked)
                    # Ce que le geste a reellement fait : le manifeste d'abord — lui
                    # seul sait ce qui a ete reecrit — le code de sortie ensuite. Un
                    # delegue sorti en erreur peut avoir ecrit avant d'echouer ;
                    # dire « rien ecrit » serait faux (#6011). Un fichier dont le
                    # manifeste n'etablit rien ne se lit pas « rien ecrit » non
                    # plus : il est mesure ci-dessous par la recherche de cet organe.
                    facts = manifest_facts(manifest, delegated)
                    wrote = bool(code == 0 or facts["written"])
                    apply_info = {"requested": True, "delegated_exit": code, "manifest": str(manifest),
                                  "written": wrote, "verified": False, "remaining": [], "output": quoted,
                                  "value_source": value_source, "not_rewritten": not_rewritten,
                                  "written_unverified": facts["written_unverified"],
                                  "undetermined": facts["undetermined"], "not_reread": []}
                    if facts["written_unverified"]:
                        apply_lines.append(scrub_text(
                            "-- ECRIT NON VERIFIE PAR LE DELEGUE : %s — le(s) fichier(s) portent "
                            "le masque, la relecture du delegue a echoue (code %d)" %
                            (", ".join(facts["written_unverified"]), code),
                            target, args.shapes))
                    if facts["undetermined"]:
                        apply_lines.append(scrub_text(
                            "-- ETAT NON ETABLI PAR LE DELEGUE : %s — ecrits ou non, son manifeste "
                            "ne le dit pas (code %d) ; mesure par cet organe ci-dessous" %
                            (", ".join(facts["undetermined"]), code),
                            target, args.shapes))
                    if wrote or facts["undetermined"]:
                        after = surface_traces(args, target)
                        # Mesurer, c'est lire : un fichier delegue que cette passe n'a
                        # pas lu (disparu, illisible) n'est pas verifie. « Aucune
                        # occurrence » ne se dit que de ce qui a ete lu.
                        read = set(after["read"])
                        blind = [path for path in delegated if path not in read]
                        if blind:
                            apply_info["not_reread"] = blind
                            apply_lines.append(scrub_text(
                                "-- VERIFICATION INCOMPLETE : %d fichier(s) delegue(s) n'ont pas pu "
                                "etre relus par cet organe apres le geste (disparus ou illisibles) : %s"
                                % (len(blind), ", ".join(blind)), target, args.shapes))
                        if after["hits"]:
                            apply_failed = True
                            apply_info["remaining"] = after["hits"]
                            still_nul = sum(1 for hit in after["hits"] if hit.get("nul_byte"))
                            suffix = (" (%d a octet NUL, non reecrivables par le delegue)" % still_nul
                                      if still_nul else "")
                            apply_lines.append("-- VERIFICATION : %d fichier(s) portent encore le "
                                               "secret%s" % (len(after["hits"]), suffix))
                        elif blind:
                            apply_failed = True
                        else:
                            # etabli par la mesure : la valeur etait la avant le geste,
                            # elle n'y est plus apres — les fichiers ont ete reecrits.
                            written = True
                            apply_info["written"] = True
                            apply_info["verified"] = True
                            apply_lines.append("-- verification : plus aucune occurrence dans les traces "
                                               "locales (valeur et formes, meme recherche)")
                    else:
                        apply_failed = True

    digest_only = not target["needles"]
    code = exit_code(results, written, apply_failed, digest_only)
    unmeasured = unmeasured_items(results)

    # Empreinte seule : seules les formes generiques sont reconnues. Une valeur dont
    # la forme n'est pas dans la liste n'est pas vue - c'est ecrit, jamais passe sous
    # silence ; la valeur elle-meme ne se cherche qu'avec --secret-file.
    if recovered is not None:
        method = "digest-then-value"
        limits = ["valeur reprise des traces par son empreinte, puis cherchee elle-meme : un prefixe "
                  "de 8 hex peut tomber sur un autre candidat de meme forme - preferer 16 hex ou "
                  "plus, ou --secret-file"]
    elif target["needles"]:
        method, limits = "literal-value", []
    else:
        method = "digest-only"
        limits = ["empreinte seule : seules les formes generiques sont reconnues - hexadecimal "
                  "de 32 caracteres ou plus sans distinction de casse, alphanumerique de 32 ou "
                  "plus, JWT, « cle = valeur » ; une valeur plus courte ou d'une autre forme "
                  "n'est pas vue, et 0 occurrence n'est pas une preuve (code de sortie 2, "
                  "`zero_is_proof` faux) - passer --secret-file pour chercher la valeur elle-meme"]
        if why:
            limits.append("compte par les formes seules, donc partiel : %s" % why)

    if args.json:
        report = {
            "tool": "secret-trace-workflow",
            "version": VERSION,
            "target": target_label(target),
            "surfaces": [dict({"surface": res["surface"], "owned": res["owned"],
                               "root": res["root"], "scanned": res["scanned"],
                               "occurrences": sum(hit["count"] for hit in res["hits"]),
                               "hits": res["hits"], "unmeasured": res["unmeasured"]},
                              **({"snapshots_root": res["snapshots_root"]}
                                 if res.get("snapshots_root") else {}))
                         for res in results],
            "summary": {"files_read": sum(res["scanned"] for res in results),
                        "occurrences": total_hits(results),
                        "unmeasured": unmeasured},
            "exit_code": code,
            "method": method,
            # Un 0 compte comme une preuve quand la valeur elle-meme a ete cherchee
            # et que tout a ete lu (code 0) ; par empreinte seule, jamais.
            "zero_is_proof": code == 0,
        }
        if limits:
            report["limits"] = limits
        if apply_info is not None:
            report["apply"] = apply_info
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print_inventory(results, target)
        for limit in limits:
            print("-- LIMITE  %s" % limit)
        print_plan(results)
        for line in apply_lines:
            print(line)
        print_summary(results, code, digest_only)
    return code


if __name__ == "__main__":
    sys.exit(main())
