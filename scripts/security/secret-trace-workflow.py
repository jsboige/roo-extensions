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

1. **inventaire** des copies du secret, par empreinte, sur les surfaces qu'il peut
   atteindre : transcriptions et journaux locaux (outils maitres), miroir partage des
   dashboards RooSync, archives de transcriptions, captures du proxy ;
2. **plan** : pour chaque surface, le geste qui convient, celui qui la decohere et
   qui la decide - les surfaces que la machine ne possede pas ne sont signalees que ;
3. **caviardage delegue** : sur les traces locales, l'ecriture est confiee a
   `scripts/security/redact-local-traces.py` (deja eprouve : ecriture atomique,
   manifeste, refus des fichiers suivis et des sources de cles vivantes). Aucune
   reimplementation du caviardage ici ;
4. **verification** : apres geste, on recompte ; le compte doit tomber a zero ;
5. **rapport** : ce qui a ete trouve, ce qui a ete fait, ce qui reste a la main du
   proprietaire, avec le geste exact a executer.

Regles que l'organe s'impose :

* la valeur du secret **n'est jamais affichee** et **n'est jamais mise sur une ligne de
  commande** : elle est identifiee par son empreinte (sha256 ou md5), et le caviardage
  recoit la valeur par l'environnement du processus (le nom seul passe) ;
* aucune ecriture hors `--apply` ; le caviardage local est delegue a l'organe qui
  sait refuser ce qui doit l'etre (fichier suivi par git, source de cles vivante,
  lien, fichier trop gros) ;
* une surface qu'on ne possede pas est signalee, jamais modifiee : la decision
  rotation-vs-risque-appuye appartient a l'ayant-cause et au mainteneur.

Codes de sortie :

| Code | Sens |
|---|---|
| `0` | aucune occurrence trouvee |
| `1` | usage : argument manquant ou illisible, surface inconnue |
| `3` | occurrences trouvees, rien n'a ete ecrit (releve par defaut) |
| `4` | occurrences dans une surface qu'on ne possede pas : decision du proprietaire requise |
| `5` | ecriture faite mais verification en echec : la sauvegarde du caviardage doit etre restituee |
| `6` | occurrences caviardees et verifiees sur les traces locales |

Usage :

    # releve (aucune ecriture)
    python scripts/security/secret-trace-workflow.py --sha256-prefix 2bcd357f

    # releve avec la valeur, pour le caviardage
    python scripts/security/secret-trace-workflow.py --secret-file C:/.../secret.txt

    # caviardage des traces locales + verification
    python scripts/security/secret-trace-workflow.py --secret-file C:/.../secret.txt --apply

Detail : docs/harness/reference/secret-trace-workflow.md
Retrait d'un secret publie sur un dashboard : docs/harness/reference/secret-withdrawal-procedure.md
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

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
DELEGATE = HERE / "redact-local-traces.py"
DEFAULT_SHARED = Path(r"G:\Mon Drive\MyIA\Shared")
ENV_NAME = "SCRUB_WORKFLOW_SECRET"

# Formes de candidats : un jeton hexadecimal, une cle alphanumerique, un JWT,
# une valeur qui suit un nom de variable ou un en-tete.
SHAPES = {
    "hex": r"(?<![0-9a-fA-F])[0-9a-f]{32,128}(?![0-9a-fA-F])",
    "alnum": r"(?<![A-Za-z0-9_\-])[A-Za-z0-9_\-]{40,120}(?![A-Za-z0-9_\-])",
    "jwt": r"(?<![A-Za-z0-9_\-])eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_\-])",
    "kv": r"(?i)(?:bearer|token|api[_-]?key|apikey|secret)[\s:=]+([A-Za-z0-9_\-\.]{20,120})",
}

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
def digests(value):
    raw = value.encode("utf-8")
    return {"sha256": hashlib.sha256(raw).hexdigest(), "md5": hashlib.md5(raw).hexdigest()}


def target_label(target):
    return "%s:%s" % (target["algo"], target["digest"][:12])


def matches(candidate, target):
    d = digests(candidate)
    if target["algo"] == "sha256":
        return d["sha256"].startswith(target["prefix"])
    return d["md5"].startswith(target["prefix"])


def candidates(text, shapes):
    for shape in shapes:
        rx = re.compile(SHAPES[shape])
        for m in rx.finditer(text):
            if rx.groups:
                value = m.group(1)
                if not value:
                    continue
                yield m.start(1), value
            else:
                yield m.start(0), m.group(0)


def scan_text(text, target, shapes):
    """Positions candidates qui correspondent. Deux formes peuvent matcher la meme
    valeur au meme endroit (un jeton hexadecimal est aussi un mot alphanumerique, et
    il peut suivre « Bearer ») : les intervalles qui se chevauchent sont fusionnes,
    le plus long gagne — sinon une occurrence est comptee deux ou trois fois."""
    found = []
    for start, value in candidates(text, shapes):
        if matches(value, target):
            found.append((start, start + len(value), value))
    found.sort(key=lambda item: (item[0], -item[1]))
    merged = []
    for start, end, value in found:
        if merged and start < merged[-1][1]:
            continue
        merged.append((start, end, value))
    return [(start, value) for start, end, value in merged]


def iter_files(root, suffixes):
    root = Path(root)
    if not root.exists():
        return
    for path in sorted(root.rglob("*")):
        if path.is_file() and (not suffixes or path.suffix.lower() in suffixes):
            yield path


# --------------------------------------------------------------------------- surfaces
def surface_traces(args, target):
    root = Path(args.claude_root).expanduser()
    result = {"surface": "traces", "owned": True, "root": str(root), "hits": [], "scanned": 0}
    suffixes = {".jsonl", ".md", ".json", ".txt", ".log"}
    for path in iter_files(root, suffixes):
        if args.max_size_mb and path.stat().st_size > args.max_size_mb * 1024 * 1024:
            continue
        try:
            text = path.read_bytes().decode("utf-8", "replace")
        except OSError:
            continue
        result["scanned"] += 1
        hits = scan_text(text, target, args.shapes)
        if hits:
            result["hits"].append({"path": str(path), "count": len(hits)})
    return result


def surface_mirror(args, target):
    shared = Path(args.shared_path).expanduser() if args.shared_path else Path(
        os.environ.get("ROOSYNC_SHARED_PATH") or DEFAULT_SHARED)
    root = shared / "dashboards"
    result = {"surface": "mirror", "owned": False, "root": str(root), "hits": [], "scanned": 0}
    for path in iter_files(root, {".md", ".json", ".jsonl", ".txt"}):
        try:
            text = path.read_bytes().decode("utf-8", "replace")
        except OSError:
            continue
        result["scanned"] += 1
        hits = scan_text(text, target, args.shapes)
        if hits:
            result["hits"].append({"path": str(path), "count": len(hits)})
    return result


def surface_archives(args, target):
    """Couverture seulement : le contenu d'une archive 7z n'est pas scanne ici (des
    dizaines de Gio decompresses sur un siege). La couverture est signalee ; le
    contenu se scanne a la demande, membre par membre."""
    root = Path(args.archives_dir).expanduser() if args.archives_dir else None
    result = {"surface": "archives", "owned": False, "root": str(root) if root else "(non configure)",
              "hits": [], "scanned": 0, "archives": [], "unmeasured": True}
    if root and root.exists():
        for path in sorted(root.rglob("*.7z")):
            result["archives"].append({"path": str(path), "size": path.stat().st_size})
        result["scanned"] = len(result["archives"])
    return result


def surface_index(args, target):
    """L'index semantique et le store ne sont pas lisibles depuis un script local :
    ils passent par les outils MCP. L'organe le dit plutot que de le deviner."""
    result = {"surface": "index", "owned": False, "root": "(store PG + Qdrant — via outils MCP)",
              "hits": [], "scanned": 0, "unmeasured": True}
    return result


def surface_dm(args, target):
    root = Path(args.dm_dir).expanduser() if args.dm_dir else None
    result = {"surface": "dm", "owned": False, "root": str(root) if root else "(store RooSync — via outils MCP)",
              "hits": [], "scanned": 0, "unmeasured": True}
    if root and root.exists():
        for path in iter_files(root, {".json"}):
            try:
                text = path.read_bytes().decode("utf-8", "replace")
            except OSError:
                continue
            result["scanned"] += 1
            hits = scan_text(text, target, args.shapes)
            if hits:
                result["hits"].append({"path": str(path), "count": len(hits)})
    return result


BUILDERS = {
    "traces": surface_traces,
    "mirror": surface_mirror,
    "archives": surface_archives,
    "index": surface_index,
    "dm": surface_dm,
}


# --------------------------------------------------------------------------- delegation
def delegate_redaction(paths, value, manifest_path):
    """Le caviardage des traces locales est fait par redact-local-traces.py : cet
    organe n'ecrit pas de trace. La valeur passe par l'environnement du processus
    (le nom seul sur la ligne de commande)."""
    if not DELEGATE.exists():
        raise SystemExit("organe de caviardage absent : %s" % DELEGATE)
    env = dict(os.environ)
    env[ENV_NAME] = value
    cmd = [sys.executable, str(DELEGATE), "--from-env", ENV_NAME]
    cmd.extend(paths)
    cmd.extend(["-Apply", "--manifest", str(manifest_path)])
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True)
    return proc.returncode, proc.stdout, proc.stderr


# --------------------------------------------------------------------------- rapport
def print_inventory(results, target):
    print("=== traces : %s ===" % target_label(target))
    for res in results:
        spec = SURFACES[res["surface"]]
        flag = "possession" if res["owned"] else "SIGNALE"
        print("-- %-9s [%s] %s" % (res["surface"], flag, res["root"]))
        if res.get("unmeasured"):
            print("   non mesure ici (%d element(s) vu(s)) - %s" % (res["scanned"], spec["desc"]))
        for hit in res["hits"]:
            print("   %-4d occurrence(s)  %s" % (hit["count"], hit["path"]))
    print("geste par surface :")
    for name, spec in SURFACES.items():
        print("   %-9s : %s" % (name, spec["gesture"]))


def print_plan(results):
    print("=== plan ===")
    for res in results:
        if not res["hits"] and not res.get("unmeasured"):
            continue
        spec = SURFACES[res["surface"]]
        print("-- %s : %s" % (res["surface"], spec["gesture"]))


# --------------------------------------------------------------------------- CLI
def main(argv=None):
    parser = argparse.ArgumentParser(description="inventaire et retrait d'un secret des traces")
    parser.add_argument("--secret-file", help="fichier contenant le secret (jamais en ligne de commande)")
    parser.add_argument("--sha256", help="sha256 complet du secret")
    parser.add_argument("--md5", help="md5 complet du secret")
    parser.add_argument("--sha256-prefix", help="prefixe du sha256 (8 caracteres minimum)")
    parser.add_argument("--md5-prefix", help="prefixe du md5 (8 caracteres minimum)")
    parser.add_argument("--shape", action="append", choices=sorted(SHAPES))
    parser.add_argument("--surface", action="append", choices=sorted(BUILDERS))
    parser.add_argument("--claude-root", default=str(Path.home() / ".claude" / "projects"))
    parser.add_argument("--shared-path")
    parser.add_argument("--archives-dir")
    parser.add_argument("--dm-dir")
    parser.add_argument("--max-size-mb", type=float, default=64.0)
    parser.add_argument("--apply", action="store_true", help="caviarder les traces locales")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    # --- cible
    value = None
    if args.secret_file:
        value = Path(args.secret_file).read_text(encoding="utf-8").strip()
        if not value:
            print("fichier de secret vide")
            return 1
        d = digests(value)
        target = {"algo": "sha256", "digest": d["sha256"], "prefix": d["sha256"][:8]}
    else:
        if args.sha256_prefix or args.md5_prefix:
            algo = "sha256" if args.sha256_prefix else "md5"
            prefix = (args.sha256_prefix or args.md5_prefix).lower()
            if len(prefix) < 8:
                print("prefixe trop court (8 caracteres minimum)")
                return 1
            target = {"algo": algo, "digest": prefix, "prefix": prefix}
        elif args.sha256 or args.md5:
            algo = "sha256" if args.sha256 else "md5"
            digest = (args.sha256 or args.md5).lower()
            target = {"algo": algo, "digest": digest, "prefix": digest[:8]}
        else:
            print("il faut --secret-file, ou --sha256/--md5 (ou leur prefixe)")
            return 1

    args.shapes = args.shape or ["hex", "alnum", "jwt", "kv"]
    surfaces = args.surface or list(BUILDERS)

    results = []
    for name in surfaces:
        results.append(BUILDERS[name](args, target))

    if args.json:
        print(json.dumps({"target": target_label(target),
                          "surfaces": [{"surface": r["surface"], "owned": r["owned"],
                                        "hits": r["hits"], "unmeasured": r.get("unmeasured", False)}
                                       for r in results]}, indent=2, ensure_ascii=False))
    else:
        print_inventory(results, target)
        print_plan(results)

    # --- gesture local
    written = False
    if args.apply:
        traces = next((r for r in results if r["surface"] == "traces"), None)
        if traces and traces["hits"] and value:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            manifest = Path(os.environ.get("TEMP", ".")) / ("secret-trace-workflow-%s.json" % stamp)
            code, out, err = delegate_redaction([h["path"] for h in traces["hits"]], value, manifest)
            print("-- caviardage delegue : code %d" % code)
            for line in (out or "").splitlines()[-4:]:
                print("   %s" % line)
            if err and code != 0:
                for line in err.splitlines()[-4:]:
                    print("   %s" % line)
            if code == 0:
                written = True
                after = surface_traces(args, target)
                if after["hits"]:
                    print("-- VERIFICATION : %d fichier(s) portent encore le secret" % len(after["hits"]))
                    return 5
                print("-- verification : plus aucune occurrence dans les traces locales")
        elif value is None:
            print("-- caviardage impossible : la valeur n'est pas connue (empreinte seule)")

    # --- code de sortie
    foreign = [r for r in results if not r["owned"] and r["hits"]]
    if foreign:
        return 4
    found = any(r["hits"] for r in results)
    if found and not written:
        return 3
    if written:
        return 6
    return 0


if __name__ == "__main__":
    sys.exit(main())
