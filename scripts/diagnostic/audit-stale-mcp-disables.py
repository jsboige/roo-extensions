#!/usr/bin/env python3
"""
audit-stale-mcp-disables.py — Audit READ-ONLY des désactivations MCP fantômes de
~/.claude.json (volet 3, #4195).

L'emplacement 3 de l'état MCP (`projects[<workspace>].disabledMcpServers`, cf.
docs/harness/reference/tool-availability-detailed.md § #3137/#4195) est indexé par le
chemin ABSOLU du workspace : un déménagement (C:\\dev -> D:\\Dev) rend la désactivation
fantôme et réactive silencieusement le MCP (incident po-2024 09/10 : fenêtre OAuth
google-workspace ouverte sans demande, consigne user « svp ne faites pas ça. Demandez
moi avant »).

Ce scanner signale, sans jamais rien écrire :
    STALE-GHOST  — clé projects[chemin] dont le chemin n'existe PLUS et qui porte des
                   disabledMcpServers : le résidu invisible de l'intérieur d'une session
                   (la désactivation ne protège plus rien, le MCP est réactivé).
    ACTIVE       — clé de chemin EXISTANT portant des disabledMcpServers (état légitime,
                   informatif — contrôle gratuit d'ouverture de session, volet 1).
    CASE-MISMATCH— une liste de désactivation existe sous UNE casse de la lettre de
                   lecteur et pas sous l'autre (#5445) : la liste est lue par la
                   SPELLING EXACTE du chemin, et un tir planifié voit
                   `C:\\dev\\roo-extensions` là où la session interactive voit
                   `c:/dev/roo-extensions` — la liste ne protège donc pas le tir.

Usage:
    python audit-stale-mcp-disables.py                     # audite ~/.claude.json
    python audit-stale-mcp-disables.py --config <fichier> # autre config
    python audit-stale-mcp-disables.py --json             # sortie machine-readable
    python audit-stale-mcp-disables.py --selftest         # fixture synthétique

Exit codes: 0 = rien, 2 = >=1 STALE-GHOST, 3 = >=1 CASE-MISMATCH (et aucun
STALE-GHOST), 1 = erreur.
"""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

EXIT_CLEAN = 0
EXIT_ERROR = 1
EXIT_FINDINGS = 2
EXIT_CASE_MISMATCH = 3

def drive_case_twin(key: str) -> str | None:
    """La meme chemin avec la casse de la lettre de lecteur inversee, ou None.

    Les chemins Windows sont insensibles a la casse, mais la liste de
    desactivation MCP est lue par l'ORTHOGRAPHE EXACTE de la cle projet :
    `Start-Process` remet la lettre de lecteur en majuscule par lui-meme, donc
    un tir planifie voit `C:\\dev\\roo-extensions` la ou la session interactive
    voit `c:/dev/roo-extensions` (#5445). On ne retourne que l'inversion de la
    LETTRE DE LECTEUR : le reste du chemin (separateurs compris) doit rester
    identique, c'est lui qui distingue les deux entrees de la config.
    """
    if len(key) < 2 or key[1] != ":" or not key[0].isalpha():
        return None
    return key[0].swapcase() + key[1:]


def audit(config_path: str) -> dict:
    """Return {'stale': [...], 'active': [...], 'case_mismatch': [...], 'projects_count': int}. Read-only."""
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"config not found: {config_path}")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    projects = data.get("projects") or {}
    stale, active = [], []
    lists_by_key = {}
    for key, entry in projects.items():
        if not isinstance(entry, dict):
            continue
        disabled = entry.get("disabledMcpServers") or []
        disabled = [d for d in disabled if isinstance(d, str) and d]
        if not disabled:
            continue
        lists_by_key[key] = sorted(disabled)
        record = {"key": key, "disabledMcpServers": sorted(disabled)}
        # Windows: isdir est insensible a la casse et accepte / comme \\.
        if os.path.isdir(key):
            active.append(record)
        else:
            stale.append(record)
    # CASE-MISMATCH (#5445) : une liste existe sous une casse de la lettre de
    # lecteur, l'autre casse ne porte pas de liste -> le tir planifie, qui voit
    # l'autre orthographe, n'est pas protege. Le controle porte sur TOUTE cle
    # portant une liste (chemin vivant ou fantome) : seule la presence de la
    # liste sous l'autre orthographe decide.
    case_mismatch = []
    for key, disabled in lists_by_key.items():
        twin = drive_case_twin(key)
        if twin is None:
            continue
        if not lists_by_key.get(twin):
            case_mismatch.append({
                "key": key,
                "twin": twin,
                "disabledMcpServers": disabled,
            })
    return {
        "stale": stale,
        "active": active,
        "case_mismatch": case_mismatch,
        "projects_count": len(projects),
    }


def selftest() -> int:
    """Synthetic fixtures: one stale-ghost key, one active key, one empty key,
    then the drive-letter casing of #5445 in both directions."""
    tmp = Path(tempfile.mkdtemp(prefix="audit-stale-mcp-selftest-"))
    live_dir = tmp / "live-ws"
    live_dir.mkdir()
    ghost = str(tmp / "moved-away" / "ws")  # jamais cree
    config = tmp / "claude.json"
    config.write_text(
        json.dumps(
            {
                "projects": {
                    ghost: {"disabledMcpServers": ["google-workspace", "sk-agent"]},
                    str(live_dir): {"disabledMcpServers": ["jupyter-papermill"]},
                    str(tmp / "empty-ws"): {"disabledMcpServers": []},
                    str(tmp / "no-field"): {"something": "else"},
                }
            }
        ),
        encoding="utf-8",
    )
    result = audit(str(config))
    assert len(result["stale"]) == 1, f"expected 1 stale, got {result['stale']}"
    assert result["stale"][0]["disabledMcpServers"] == ["google-workspace", "sk-agent"]
    assert len(result["active"]) == 1, f"expected 1 active, got {result['active']}"
    assert result["active"][0]["disabledMcpServers"] == ["jupyter-papermill"]
    assert result["projects_count"] == 4

    # ── #5445 : la casse de la lettre de lecteur, dans les DEUX sens ──────────
    # Chemins a lettre de lecteur fixes : le verdict ne depend ni de la
    # plateforme ni du repertoire temporaire (sur Windows le temp a une lettre
    # de lecteur, sur ubuntu non — les fixtures ci-dessus n'en dependent pas).
    lower, upper = "c:/dev/ws-case", "C:/dev/ws-case"

    casing = tmp / "casing.json"
    casing.write_text(json.dumps({"projects": {
        lower: {"disabledMcpServers": ["playwright", "searxng", "sk-agent"]}}}), encoding="utf-8")
    r = audit(str(casing))
    assert [m["key"] for m in r["case_mismatch"]] == [lower], f"lower only: {r['case_mismatch']}"
    assert r["case_mismatch"][0]["twin"] == upper, r["case_mismatch"]

    casing.write_text(json.dumps({"projects": {
        upper: {"disabledMcpServers": ["playwright"]}}}), encoding="utf-8")
    r = audit(str(casing))
    assert [m["key"] for m in r["case_mismatch"]] == [upper], f"upper only: {r['case_mismatch']}"
    assert r["case_mismatch"][0]["twin"] == lower, r["case_mismatch"]

    # La jumelle existe mais porte une liste vide : toujours un decalage.
    casing.write_text(json.dumps({"projects": {
        lower: {"disabledMcpServers": ["playwright"]},
        upper: {"disabledMcpServers": []}}}), encoding="utf-8")
    assert len(audit(str(casing))["case_mismatch"]) == 1, "empty twin must still warn"

    # La liste sous les DEUX casses : rien a signaler.
    casing.write_text(json.dumps({"projects": {
        lower: {"disabledMcpServers": ["playwright", "sk-agent"]},
        upper: {"disabledMcpServers": ["playwright", "sk-agent"]}}}), encoding="utf-8")
    assert audit(str(casing))["case_mismatch"] == [], "both casings must be clean"

    # Sans lettre de lecteur (linux, chemin relatif) : pas de jumelle, pas d'avis.
    casing.write_text(json.dumps({"projects": {
        str(live_dir): {"disabledMcpServers": ["sk-agent"]}}}), encoding="utf-8")
    r = audit(str(casing))
    drive = os.path.splitdrive(str(live_dir))[0]
    if not drive:
        assert r["case_mismatch"] == [], "no drive letter, no twin"

    # Cleanup: fichiers nommes uniquement, jamais de rmtree sauvage.
    # (empty-ws et no-field n'existaient que comme cles JSON, jamais sur disque)
    config.unlink()
    casing.unlink()
    live_dir.rmdir()
    try:
        tmp.rmdir()
    except OSError:
        pass
    print("[SELFTEST] PASS (1 stale-ghost, 1 active, empty/no-field ignored, "
          "drive-letter casing both ways)")
    return EXIT_CLEAN


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit read-only des desactivations MCP fantomes (#4195)")
    parser.add_argument("--config", default=os.path.expanduser("~/.claude.json"), help="chemin de la config a auditer (defaut ~/.claude.json)")
    parser.add_argument("--json", action="store_true", help="sortie machine-readable")
    parser.add_argument("--selftest", action="store_true", help="validation sur fixture synthetique")
    args = parser.parse_args()

    if args.selftest:
        return selftest()

    try:
        result = audit(args.config)
    except Exception as exc:  # noqa: BLE001 - instrument fail-closed
        print(f"[ERROR] {exc}")
        return EXIT_ERROR

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"config: {args.config} ({result['projects_count']} cles projects)")
        if not result["stale"] and not result["active"] and not result["case_mismatch"]:
            print("[OK] aucune desactivation par chemin (map vide ou sans disabledMcpServers)")
        for rec in result["stale"]:
            names = ", ".join(rec["disabledMcpServers"])
            print(f"[STALE-GHOST] chemin inexistant: {rec['key']}  desactivations orphelines: {names}")
        for rec in result["active"]:
            names = ", ".join(rec["disabledMcpServers"])
            print(f"[ACTIVE] chemin existant: {rec['key']}  desactivations: {names}")
        for rec in result["case_mismatch"]:
            names = ", ".join(rec["disabledMcpServers"])
            print(f"[CASE-MISMATCH] liste sous {rec['key']} mais pas sous {rec['twin']} "
                  f"(#5445, casse de la lettre de lecteur)  desactivations: {names}")

    if result["stale"]:
        print(f"[FINDINGS] {len(result['stale'])} cle(s) chemin-perimee(s) portent des disabledMcpServers")
        return EXIT_FINDINGS
    if result["case_mismatch"]:
        print(f"[FINDINGS] {len(result['case_mismatch'])} liste(s) de desactivation sous une seule "
              f"casse de la lettre de lecteur (#5445)")
        return EXIT_CASE_MISMATCH
    print("[CLEAN] 0 residu chemin-perime, 0 decalage de casse")
    return EXIT_CLEAN


if __name__ == "__main__":
    # #5993: a cp1252 console/pipe cannot encode non-ASCII in ensure_ascii=False
    # JSON (e.g. U+21D2); force UTF-8 here, at CLI entry only, so importing
    # this module leaves the caller's streams untouched.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
