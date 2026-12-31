#!/usr/bin/env python3
"""
check-node-tree-integrity.py — nommer l'ECART d'un arbre npm (vitest / @vitest/runner / lockfile).

Ce que la sonde mesure : ce que l'arbre INSTALLE a sur le disque, ce que son LOCKFILE en dit, ce
que le `package.json` DECLARE. Elle ne dit rien du LANCEMENT de vitest — voir
« Ce que cette sonde ne mesure pas » plus bas.

Ce que cet instrument verifie, par arbre npm du depot (lecture seule, aucun appel npm) :

  1. l'arbre INSTALLE est-il reproductible depuis son LOCKFILE ? (`node_modules/vitest` vs
     l'entree `node_modules/vitest` du lockfile qui governe l'arbre)
  2. la version INSTALLEE satisfait-elle la plage DECLAREE du `package.json` ?
     (`4.1.4` installe sous une plage `^3.2.4` = arbre non reproductible). Les plages caret
     suivent la SEMANTIQUE npm : `^0.2.3` = `>=0.2.3 <0.3.0` (borne haute sur la mineure),
     `^0.0.3` = `>=0.0.3 <0.0.4` (borne haute sur le patch).
  3. la PAIRE est-elle coherente ? `vitest` et `@vitest/runner` sortent en version lockstep
     (3.2.4 / 3.2.4, 3.2.7 / 3.2.7) ; un runner resolu dans une autre version que le vitest
     installe est un ECART de l'arbre (les deux copies ne sont alors pas interchangeables).

CE QUE CETTE SONDE NE MESURE PAS — LE LANCEMENT.

« Vitest failed to find the runner » (incident po-2023, 24 -> 28/11 ; reproduit sur po-204 le
29/11) n'est PAS un ecart d'installation : l'arbre sur lequel l'incident a ete observe rend `OK`
a cette sonde (vitest 3.2.4 / runner 3.2.4 / verrouille 3.2.4). La cause mesuree par la lane
po-2023 (28/11) est un melange de CASSE de la lettre du lecteur entre `process.cwd()` (le siege
ouvre le workspace en `d:`) et le chemin du lanceur (la `D:`) : Node charge alors le meme
fichier deux fois, sous deux URL differentes, et le `beforeAll` du fichier de setup vient de
l'instance qui n'a jamais recu le runner.

Cote appelant, depuis le dossier du paquet :
  - VERT  : `npm --prefix <paquet> run test:run` ; lanceur et `--root` en chemins RELATIFS au
            dossier courant ; `npx vitest run` lance depuis le dossier du paquet.
  - ROUGE : `node D:/.../vitest.mjs run --root D:/...` depuis un dossier courant en `d:`
            (et l'inverse).
Un dossier courant disparu n'est pas observable a posteriori : la parade est cote appelant.

PERIMETRE : la racine du depot et les arbres sous `mcps/internal` (le serveur RSM, qui est la
racine npm workspaces `packages/*` + `servers/roo-state-manager`). Les autres arbres
(`mcps/external/*`, `mcps/forked/*`, `zoo-code`, `roo-code`) sont des DEPOTS ETRANGERS : leurs
versions sont les leurs, et les comparer au lockfile de roo-extensions n'aurait aucun sens.

Un arbre sans `node_modules` n'est PAS un finding : le garde racine (`vitest.config.ts`, #3009)
attend explicitement l'absence de `node_modules` a la racine.

Sorties par arbre :
    OK                     paires coherentes, arbre reproductible depuis son lockfile
    DRIFT                  installe != verrouille (l'arbre n'est pas reproductible)
    UNSATISFIED            installe hors de la plage declaree dans package.json
    PAIR-MISMATCH          vitest installe != @vitest/runner resolu (paire non interchangeable)
    NO-INSTALL             vitest declare mais absent de node_modules (aucun verdict possible)
    OUT-OF-SCOPE           l'arbre ne declare pas vitest
    UNREADABLE             un fichier requis (lockfile, package.json) est illisible : aucun verdict

Usage:
    python check-node-tree-integrity.py                 # le checkout courant
    python check-node-tree-integrity.py --repo <chemin>  # autre checkout
    python check-node-tree-integrity.py --json           # machine-readable
    python check-node-tree-integrity.py --selftest       # fixture synthetique

Exit codes: 0 = rien a signaler, 1 = >=1 finding, 2 = instrument incapable de mesurer
            (racine introuvable, aucun arbre, ou >=1 fichier requis illisible — son chemin est
            nomme et le verdict « reproductible » n'est jamais imprime).

Remede : reinstaller l'arbre depuis son lockfile (`npm ci` dans CE repertoire) — pour un arbre
que vitest utilise reellement. L'arbre RACINE du depot n'est pas de ce cas : la regle #3009
interdit d'y faire tourner vitest (aucun script du depot ne l'invoque a la racine ; `test:mcp`
descend dans le paquet serveur). Pour lui, le finding est INFORMATIF : l'arbre sur disque n'est
pas celui que le lockfile decrit ; c'est au proprietaire du depot de decider s'il faut le
reinstaller ou mettre le lockfile a jour. L'instrument ne lance jamais npm : un diagnostic qui
reecrit l'arbre qu'il diagnostique n'est plus un diagnostic.
"""

import argparse
import io
import json
import os
import re
import sys

# Arbres couverts par l'instrument : la racine, et le serveur RSM (racine npm workspaces).
SCOPE_DIRS = ("mcps", "internal")  # relatif : mcps/internal
SKIP_DIRS = {
    ".git", ".tmp", ".claude", "node_modules", "out", "dist", "build",
    "coverage", ".next", ".cache", "__pycache__",
}


class Unreadable(Exception):
    """Fichier requis illisible ou inexploitable : l'instrument ne peut pas mesurer."""

    def __init__(self, path, reason):
        Exception.__init__(self, "%s : %s" % (path, reason))
        self.path = path
        self.reason = reason


def read_json(path):
    """Charge un objet JSON ; tout fichier non interpretable leve Unreadable avec son chemin.

    « Illisible » couvre les formes mesurees le 29/11 sur la tete 3baeee0d : ouverture refusee,
    JSON invalide, et JSON valide qui n'est pas un objet (un tableau levait AttributeError sur
    `.get`, rendu en traceback + exit 1 — donc lu comme un finding).
    """
    try:
        with io.open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except (IOError, OSError, ValueError) as exc:
        raise Unreadable(path, "illisible (%s)" % exc)
    if not isinstance(data, dict):
        raise Unreadable(path, "n'est pas un objet JSON (%s)" % type(data).__name__)
    return data


def read_version(path):
    """Version d'un package.json ; None quand le fichier n'existe pas (chemin None)."""
    if path is None:
        return None
    version = read_json(path).get("version")
    if not isinstance(version, str):
        raise Unreadable(path, "aucune version exploitable (%s)" % type(version).__name__)
    return version


def find_up(start, rel):
    """Premier `rel` trouve en remontant depuis `start` (comme la resolution Node)."""
    cur = os.path.abspath(start)
    while True:
        cand = os.path.join(cur, rel)
        if os.path.isfile(cand):
            return cand
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def parse_range(spec):
    """Plage simple -> (bas, haut_inclusif) ; None si la plage n'est pas triviale (on ne juge pas).

    Le caret suit la SEMANTIQUE npm, qui n'est pas « majeure + 1 » :
      ^1.2.3  ->  >=1.2.3 <2.0.0
      ^0.2.3  ->  >=0.2.3 <0.3.0   (majeure 0 : la borne haute est sur la MINEURE)
      ^0.0.3  ->  >=0.0.3 <0.0.4   (majeure ET mineure 0 : la borne haute est sur le PATCH)
    Une borne haute « majeure + 1 » sur une majeure 0 accepterait toute la serie 0.x.
    """
    if not isinstance(spec, str):
        return None
    spec = spec.strip()
    m = re.match(r"^\^(\d+)\.(\d+)\.(\d+)$", spec)
    if m:
        major, minor, patch = (int(x) for x in m.groups())
        if major == 0:
            high = (0, 0, patch + 1) if minor == 0 else (0, minor + 1, 0)
        else:
            high = (major + 1, 0, 0)
        return (major, minor, patch), high, False
    m = re.match(r"^~(\d+)\.(\d+)\.(\d+)$", spec)
    if m:
        major, minor, patch = (int(x) for x in m.groups())
        return (major, minor, patch), (major, minor + 1, 0), False
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)$", spec)
    if m:
        t = tuple(int(x) for x in m.groups())
        return t, t, True
    return None


def vtuple(v):
    if not v:
        return None
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)", v.strip())
    return tuple(int(x) for x in m.groups()) if m else None


def satisfies(version, spec):
    """None = plage non triviale (pas de verdict) ; True/False sinon."""
    rng = parse_range(spec)
    v = vtuple(version)
    if rng is None or v is None:
        return None
    low, high, inclusive = rng
    return low <= v <= high if inclusive else low <= v < high


def in_scope(tree, root):
    """Vrai pour la racine et les arbres sous mcps/internal ; les autres sont des depots etrangers."""
    rel = os.path.relpath(tree, root).replace("\\", "/")
    if rel == ".":
        return True
    return rel.startswith("mcps/internal")


def discover_trees(root):
    """Repertoires portant un package.json, dans le perimetre (racine + mcps/internal)."""
    trees = []
    candidates = [root]
    internal = os.path.join(root, "mcps", "internal")
    if os.path.isdir(internal):
        for dirpath, dirnames, filenames in os.walk(internal):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            if "package.json" in filenames:
                candidates.append(dirpath)
    for tree in candidates:
        if os.path.isfile(os.path.join(tree, "package.json")):
            trees.append(tree)
    return sorted(set(trees))


def governing_lockfile(tree):
    """Lockfile qui governe l'arbre : le sien, ou celui de la racine workspaces qui l'englobe.

    Un lockfile d'un depot ETRANGER (monte par l'arbre sans lien de workspaces) n'est jamais
    retenu : comparer l'arbre a un lockfile qui ne le governe pas produirait un faux verdict.
    """
    cur = os.path.abspath(tree)
    while True:
        lock = os.path.join(cur, "package-lock.json")
        if os.path.isfile(lock):
            if os.path.abspath(cur) == os.path.abspath(tree):
                return lock, "propre"
            pkg_path = os.path.join(cur, "package.json")
            if os.path.isfile(pkg_path):
                # Un package.json de racine workspaces illisible leve Unreadable avec son chemin :
                # sans lui, impossible de dire si le lockfile gouverne l'arbre (mesure F, 29/11).
                pkg = read_json(pkg_path)
                if pkg.get("workspaces"):
                    return lock, "racine workspaces"
                return None, "lockfile etranger ecarte"
        parent = os.path.dirname(cur)
        if parent == cur:
            return None, "absent"
        cur = parent


def locked_version(tree, pkg):
    """Version verrouillee de `pkg`, ou None quand aucun lockfile ne governe l'arbre."""
    lock, origin = governing_lockfile(tree)
    if not lock:
        return None, None, origin
    data = read_json(lock)  # illisible -> Unreadable(lock) : chemin nomme (mesure A, 29/11)
    packages = data.get("packages") or {}
    if not isinstance(packages, dict):
        raise Unreadable(lock, "champ packages inexploitable (%s)" % type(packages).__name__)
    entry = packages.get("node_modules/%s" % pkg)
    if isinstance(entry, dict):
        return entry.get("version"), lock, origin
    return None, lock, origin


def check_tree(tree):
    """Verdict d'un arbre npm. Toujours renvoie un etat ; un fichier illisible est UNREADABLE."""
    try:
        return _check_tree(tree)
    except Unreadable as exc:
        return {"tree": tree, "state": "UNREADABLE", "detail": "fichier illisible : %s" % exc,
                "path": exc.path, "finding": False}


def _check_tree(tree):
    pkg_path = os.path.join(tree, "package.json")
    pkg = read_json(pkg_path)  # illisible -> Unreadable, plus jamais OUT-OF-SCOPE (mesure B, 29/11)

    deps = {}
    for key in ("dependencies", "devDependencies", "optionalDependencies"):
        block = pkg.get(key) or {}
        if not isinstance(block, dict):
            raise Unreadable(pkg_path, "champ %s inexploitable (%s)" % (key, type(block).__name__))
        deps.update(block)
    spec = deps.get("vitest")
    if not spec:
        return {"tree": tree, "state": "OUT-OF-SCOPE", "detail": "vitest non declare -> arbre hors sujet", "finding": False}

    vitest_path = find_up(tree, os.path.join("node_modules", "vitest", "package.json"))
    installed = read_version(vitest_path) if vitest_path else None
    if installed is None:
        return {"tree": tree, "state": "NO-INSTALL",
                "detail": "vitest declare (%s) mais absent de node_modules" % spec, "finding": False}

    runner_path = find_up(tree, os.path.join("node_modules", "@vitest", "runner", "package.json"))
    runner = read_version(runner_path) if runner_path else None

    locked, lock_path, lock_origin = locked_version(tree, "vitest")

    detail = []
    state = "OK"
    finding = False

    if runner and runner != installed:
        state = "PAIR-MISMATCH"
        finding = True
        detail.append("vitest installe %s mais @vitest/runner resolu %s (paire non interchangeable)"
                      % (installed, runner))
    if locked and locked != installed:
        if state == "OK":
            state = "DRIFT"
        finding = True
        detail.append("installe %s != verrouille %s (arbre non reproductible)" % (installed, locked))
    ok = satisfies(installed, spec)
    if ok is False:
        if state == "OK":
            state = "UNSATISFIED"
        finding = True
        detail.append("installe %s hors de la plage declaree %s" % (installed, spec))
    if not detail:
        detail.append("vitest %s / runner %s / verrouille %s" % (installed, runner or "n/a", locked or "n/a"))

    return {
        "tree": tree,
        "state": state,
        "detail": " ; ".join(detail),
        "installed": installed,
        "runner": runner,
        "locked": locked,
        "declared": spec,
        "lockfile": lock_path,
        "lockfile_origin": lock_origin,
        "finding": finding,
    }


def render(results, root):
    lines = ["%-46s %-14s %s" % ("ARBRE", "ETAT", "DETAIL")]
    for r in results:
        tree = os.path.relpath(r["tree"], root)
        lines.append("%-46s %-14s %s" % (tree, r["state"], r["detail"]))
    return "\n".join(lines)


def selftest():
    """Fixture synthetique : les etats attendus doivent etre detectes."""
    import shutil
    import tempfile
    tmp = tempfile.mkdtemp(prefix="nti-selftest-")
    failures = []

    def make_tree(name, installed, runner, locked, declared, workspaces=False):
        t = os.path.join(tmp, name)
        os.makedirs(t)
        manifest = {"name": name, "devDependencies": {"vitest": declared}}
        if workspaces:
            manifest["workspaces"] = ["packages/*"]
        with io.open(os.path.join(t, "package.json"), "w", encoding="utf-8") as fh:
            json.dump(manifest, fh)
        if installed:
            d = os.path.join(t, "node_modules", "vitest")
            os.makedirs(d)
            with io.open(os.path.join(d, "package.json"), "w", encoding="utf-8") as fh:
                json.dump({"name": "vitest", "version": installed}, fh)
        if runner:
            d = os.path.join(t, "node_modules", "@vitest", "runner")
            os.makedirs(d)
            with io.open(os.path.join(d, "package.json"), "w", encoding="utf-8") as fh:
                json.dump({"name": "@vitest/runner", "version": runner}, fh)
        if locked:
            with io.open(os.path.join(t, "package-lock.json"), "w", encoding="utf-8") as fh:
                json.dump({"name": name, "lockfileVersion": 3,
                           "packages": {"": {"name": name},
                                        "node_modules/vitest": {"version": locked}}},
                          fh)
        return t

    # exact-pin exact : la plage exacte est INCLUSIVE (3.2.4 sous "3.2.4" est conforme)
    exact_tree = make_tree("exact-tree", "3.2.4", "3.2.4", "3.2.4", "3.2.4")
    ok_tree = make_tree("ok-tree", "3.2.4", "3.2.4", "3.2.4", "^3.2.4")
    drift_tree = make_tree("drift-tree", "4.1.4", "4.1.4", "3.2.7", "^3.2.4")
    pair_tree = make_tree("pair-tree", "3.2.7", "3.2.4", "3.2.7", "3.2.7")
    empty_tree = make_tree("empty-tree", None, None, "3.2.4", "^3.2.4")
    scopeless_tree = make_tree("scopeless-tree", "1.0.0", "1.0.0", None, "1.0.0")
    # caret sur une MAJEURE 0 : npm borne la plage sur la mineure (^0.2.3 -> <0.3.0), pas sur
    # la majeure. Un 0.9.0 sous « ^0.2.3 » est donc HORS plage (#5748).
    caret0_ok_tree = make_tree("caret0-ok-tree", "0.2.9", "0.2.9", "0.2.9", "^0.2.3")
    caret0_bad_tree = make_tree("caret0-bad-tree", "0.9.0", "0.9.0", "0.9.0", "^0.2.3")
    # ^0.0.x : npm borne sur le PATCH (^0.0.3 -> <0.0.4).
    caret00_bad_tree = make_tree("caret00-bad-tree", "0.0.4", "0.0.4", "0.0.4", "^0.0.3")
    # lockfile etranger : un enfant sans lockfile propre ne DOIT pas heriter celui d'un parent
    # sans lien de workspaces.
    foreign_tree = make_tree("foreign-tree", "3.2.4", "3.2.4", "9.9.9", "3.2.4")
    # fichiers requis illisibles : UNREADABLE avec le chemin nomme, jamais un nominal (mesure
    # 29/11 : un lockfile invalide rendait « OK / verrouille n/a », exit 0).
    bad_lock_tree = make_tree("bad-lock-tree", "3.2.4", "3.2.4", None, "^3.2.4")
    with io.open(os.path.join(bad_lock_tree, "package-lock.json"), "w", encoding="utf-8") as fh:
        fh.write("{ this is not json")
    bad_pkg_tree = make_tree("bad-pkg-tree", None, None, None, "^3.2.4")
    with io.open(os.path.join(bad_pkg_tree, "package.json"), "w", encoding="utf-8") as fh:
        fh.write("{ nope")

    cases = [
        (exact_tree, "OK"),
        (ok_tree, "OK"),
        (drift_tree, "DRIFT"),
        (pair_tree, "PAIR-MISMATCH"),
        (empty_tree, "NO-INSTALL"),
        (scopeless_tree, "OK"),
        (caret0_ok_tree, "OK"),
        (caret0_bad_tree, "UNSATISFIED"),
        (caret00_bad_tree, "UNSATISFIED"),
    ]
    for tree, expected in cases:
        got = check_tree(tree)
        if got["state"] != expected:
            failures.append("%s : attendu %s, obtenu %s (%s)"
                            % (os.path.basename(tree), expected, got["state"], got["detail"]))

    # caret sur majeure 0 : la borne haute suit npm, pas « majeure + 1 » (#5748).
    caret_cases = [
        ("0.2.3", "^0.2.3", True),
        ("0.2.9", "^0.2.3", True),
        ("0.3.0", "^0.2.3", False),
        ("0.9.0", "^0.2.3", False),
        ("1.0.0", "^0.2.3", False),
        ("0.0.3", "^0.0.3", True),
        ("0.0.4", "^0.0.3", False),
        ("3.2.9", "^3.2.4", True),
        ("4.0.0", "^3.2.4", False),
    ]
    for version, spec, expected in caret_cases:
        got = satisfies(version, spec)
        if got is not expected:
            failures.append("satisfies(%r, %r) = %r, attendu %r"
                            % (version, spec, got, expected))

    for bad in (bad_lock_tree, bad_pkg_tree):
        got = check_tree(bad)
        if got["state"] != "UNREADABLE":
            failures.append("%s : attendu UNREADABLE, obtenu %s (%s)"
                            % (os.path.basename(bad), got["state"], got["detail"]))
        elif bad not in got["detail"]:
            failures.append("%s : chemin du fichier illisible non nomme (%s)"
                            % (os.path.basename(bad), got["detail"]))

    # arbre enfant d'un parent SANS workspaces : le lockfile du parent ne le governe pas
    child = os.path.join(foreign_tree, "child")
    os.makedirs(child)
    with io.open(os.path.join(child, "package.json"), "w", encoding="utf-8") as fh:
        json.dump({"name": "child", "devDependencies": {"vitest": "3.2.4"}}, fh)
    got = check_tree(child)
    if got["locked"] is not None:
        failures.append("child : lockfile etranger herite (%s) au lieu d'etre ecarte" % got["locked"])

    shutil.rmtree(tmp, ignore_errors=True)
    if failures:
        for f in failures:
            print("ECHEC selftest : %s" % f)
        return 1
    print("[SELFTEST] PASS — OK (exact + caret + caret sur majeure 0) / DRIFT / PAIR-MISMATCH / "
          "NO-INSTALL / UNREADABLE detectes ; lockfile etranger ecarte")
    return 0


def remedy_for(tree, root):
    """Remede d'un finding. `npm ci` dans l'arbre — sauf l'arbre RACINE : aucun script du depot
    n'y fait tourner vitest (regle #3009), le finding y est informatif et la decision
    (reinstaller l'arbre, ou mettre le lockfile a jour) appartient au proprietaire du depot."""
    if os.path.normcase(os.path.abspath(tree)) == os.path.normcase(os.path.abspath(root)):
        return ("arbre RACINE — informatif (regle #3009 : vitest n'y tourne pas) ; reinstaller "
                "l'arbre ou mettre le lockfile a jour est une decision du proprietaire du depot")
    return "reinstaller l'arbre depuis son lockfile (npm ci dans ce repertoire)"


def main():
    ap = argparse.ArgumentParser(
        description="Verifie l'integrite des arbres npm (vitest / @vitest/runner / lockfile).")
    ap.add_argument("--repo", default=None, help="racine du checkout (defaut : la racine du script)")
    ap.add_argument("--json", action="store_true", help="sortie machine-readable")
    ap.add_argument("--selftest", action="store_true", help="fixture synthetique")
    args = ap.parse_args()

    if args.selftest:
        return selftest()

    root = os.path.abspath(args.repo or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    if not os.path.isdir(root):
        print("ERREUR : racine introuvable : %s" % root)
        return 2

    trees = [t for t in discover_trees(root) if in_scope(t, root)]
    if not trees:
        print("ERREUR : aucun arbre npm dans le perimetre sous %s" % root)
        return 2

    results = [check_tree(t) for t in trees]
    findings = [r for r in results if r["finding"]]
    unreadable = [r for r in results if r["state"] == "UNREADABLE"]

    if args.json:
        print(json.dumps({
            "root": root,
            "trees": results,
            "findings": len(findings),
            "unreadable": len(unreadable),
            "states": sorted({r["state"] for r in findings}),
        }, indent=2, ensure_ascii=False))
    else:
        print(render(results, root))
        print("")
        if findings:
            print("%d finding(s)." % len(findings))
            for r in findings:
                print("  %s : %s" % (os.path.relpath(r["tree"], root), r["detail"]))
                print("      remede : %s" % remedy_for(r["tree"], root))
        if unreadable:
            # Le verdict « reproductible depuis leur lockfile » ne se prononce pas sur une mesure
            # incomplete : c'etait le faux nominal de la revue ai-01 (29/11).
            print("%d fichier(s) illisible(s) — mesure INCOMPLETE, exit 2 :" % len(unreadable))
            for r in unreadable:
                print("  %s : %s" % (os.path.relpath(r["tree"], root), r["detail"]))
        elif not findings:
            print("Aucun finding : les arbres vitest du perimetre sont reproductibles depuis leur lockfile.")

    if unreadable:
        return 2
    return 1 if findings else 0


if __name__ == "__main__":
    # #5993: a cp1252 console/pipe cannot encode non-ASCII in ensure_ascii=False
    # JSON (e.g. U+21D2); force UTF-8 here, at CLI entry only, so importing
    # this module leaves the caller's streams untouched.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
