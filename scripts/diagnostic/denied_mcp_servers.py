#!/usr/bin/env python3
"""
denied_mcp_servers.py — lecteur partage de la cle `deniedMcpServers` (#6089).

Un serveur MCP coupe sur INTENTION ne doit pas se lire comme un serveur
casse : ni par `check-mcp-seats.py` (qui le mesurerait DEAD faute de le
trouver coupe), ni par `check-deny-fallback.py` (qui dirait le repli muet
alors qu'il ne demarre jamais), ni par `verify-fleet-manifest.py` (qui verrait
un serveur requis sans rien voir de sa coupe).

La cle elle-meme est une cle de SETTINGS, pas de `~/.claude.json` : c'est le
seul emplacement ou une lane peut dire « ce serveur-la, sur ce workspace-la,
je le coupe » sans toucher a la config machine. Les trois scopes que Claude
Code lit (mesure client 2.1.358, jsboige/claudish#2174, une cle a la fois) :

  1. `<workspace>/.claude/settings.local.json`   (scope local du projet)
  2. `<workspace>/.claude/settings.json`          (scope projet)
  3. `~/.claude/settings.json`                   (scope user)

La valeur est une LISTE d'entrees ; chaque entree porte EXACTEMENT un de
`serverName`, `serverCommand`, `serverUrl` (schema client, mesure sur le
binaire : « Entry must have exactly one of "serverName", "serverCommand", or
"serverUrl" »). Seul `serverName` nomme un serveur : c'est la seule forme que
ce lecteur sait rendre. Les deux autres formes sont RAPPORTEES comme non lues
— jamais ignorees en silence (une coupe qu'on ne sait pas nommer est une
coupe qu'on ne peut pas dire « coupe sur intention »).

Plafond declare (le lecteur ne pretend pas plus) :
  - les fichiers settings sont lus DANS LE WORKSPACE DONNE ; Claude Code
    remonte aussi vers les repertoires parents, ce lecteur non (il dit ce qu'il
    lit, et il nomme les trois fichiers qu'il lit) ;
  - `~/.claude/settings.local.json` n'est PAS un scope de Claude Code (le
    scope local est celui du projet) : il n'est pas lu ;
  - une entree de forme `serverCommand` / `serverUrl` designe un serveur par
    sa COMMANDE ou son URL : ce lecteur ne sait pas la resoudre en nom. Elle
    est rapportee, pas traduite.

Usage :
    python scripts/diagnostic/denied_mcp_servers.py --selftest
    python scripts/diagnostic/denied_mcp_servers.py --workspace <chemin>
"""

import argparse
import json
import os
import sys
from pathlib import Path

KEY = "deniedMcpServers"

# Formes d'entree que le client accepte (schema mesure). Une entree qui ne
# porte AUCUNE de ces formes est « non lue » elle aussi : on ne devine pas.
ENTRY_FORMS = ("serverName", "serverCommand", "serverUrl")


def settings_paths(workspace, home=None):
    """Les trois fichiers settings qui portent la cle, dans l'ordre de lecture.

    L'ordre est celui du client (local, projet, user) : il sert de tie-break
    quand deux scopes nomment le meme serveur — les deux disent la meme chose
    ici, mais la liste des sources garde l'ordre de lecture.
    """
    home = Path(home) if home is not None else Path.home()
    ws = Path(workspace)
    return [
        ws / ".claude" / "settings.local.json",
        ws / ".claude" / "settings.json",
        home / ".claude" / "settings.json",
    ]


def classify_entry(entry):
    """(nom | None, forme | None) pour une entree de `deniedMcpServers`.

    nom non None -> l'entree nomme un serveur, elle est lue.
    forme non None -> l'entree est lue mais pas traduisible en nom de
    serveur ; la forme est nommee pour que le lecteur puisse la rapporter.
    """
    if not isinstance(entry, dict):
        return None, "unknown"
    name = entry.get("serverName")
    if isinstance(name, str) and name.strip():
        return name, None
    for form in ENTRY_FORMS[1:]:
        if entry.get(form) is not None:
            return None, form
    return None, "unknown"


def read_denied_servers(workspace, home=None, paths=None):
    """Etat des serveurs coupes sur intention.

    Retourne :
      "denied"      {nom_serveur: [chemin_du_fichier, ...]} — lus, nommes
      "unreadable"  [{"source": chemin, "form": forme}] — entrees lues mais
                     non traduisibles en nom (serverCommand / serverUrl /
                     forme inconnue) ; jamais ignorees en silence
      "errors"      ["chemin: raison"] — fichiers porteurs de la cle illisibles
                     (absents : rien, ce n'est pas une erreur)

    Une entree qui porte `serverName` ET une autre forme est un cas que le
    client refuse (exactement une forme par entree) : la forme principale
    l'emporte, la cle est donc lue.
    """
    sources = list(paths) if paths is not None else settings_paths(workspace, home)
    denied, unreadable, errors = {}, [], []
    for path in sources:
        source = Path(path)
        if not source.is_file():
            continue
        try:
            with open(source, "r", encoding="utf-8-sig") as handle:
                data = json.load(handle)
        except (OSError, ValueError) as exc:
            errors.append(f"{source}: {exc}")
            continue
        if not isinstance(data, dict):
            errors.append(f"{source}: racine JSON non objet")
            continue
        raw = data.get(KEY)
        if raw is None:
            continue
        if not isinstance(raw, list):
            unreadable.append({"source": str(source), "form": "container"})
            continue
        for entry in raw:
            name, form = classify_entry(entry)
            if name is not None:
                files = denied.setdefault(name, [])
                if str(source) not in files:
                    files.append(str(source))
            else:
                unreadable.append({"source": str(source), "form": form})
    return {"denied": denied, "unreadable": unreadable, "errors": errors}


def format_unreadable(unreadable):
    """Une ligne par entree non lue : la source et la forme, rien de plus."""
    lines = []
    for item in unreadable:
        lines.append(f"{item['source']} : entree de forme '{item['form']}' non lue")
    return lines


# --- Selftest : fixtures synthetiques, aucun reseau, aucun spawn -----------


def selftest():
    import tempfile

    failures = []
    tmp = Path(tempfile.mkdtemp(prefix="denied-mcp-servers-selftest-"))
    home = tmp / "home"
    ws = tmp / "ws"
    (home / ".claude").mkdir(parents=True)
    (ws / ".claude").mkdir(parents=True)

    def write(path, payload):
        path.write_text(json.dumps(payload), encoding="utf-8")

    # 1. la cle absente partout -> rien de coupe, rien de signale
    state = read_denied_servers(str(ws), home=home)
    if state != {"denied": {}, "unreadable": [], "errors": []}:
        failures.append(f"cle absente: {state}")

    # 2. une entree serverName dans le scope local du projet -> lue, nommee
    write(ws / ".claude" / "settings.local.json",
          {KEY: [{"serverName": "papermill"}]})
    state = read_denied_servers(str(ws), home=home)
    if list(state["denied"]) != ["papermill"]:
        failures.append(f"serverName non lu: {state}")
    if state["denied"].get("papermill") != [str(ws / ".claude" / "settings.local.json")]:
        failures.append(f"source non nommee: {state}")
    if state["unreadable"] or state["errors"]:
        failures.append(f"bruit inattendu: {state}")

    # 3. le scope user compte aussi
    write(home / ".claude" / "settings.json", {KEY: [{"serverName": "papermill"}]})
    state = read_denied_servers(str(ws), home=home)
    if len(state["denied"]["papermill"]) != 2:
        failures.append(f"les deux sources ne sont pas nommees: {state}")

    # 4. une entree de forme serverCommand / serverUrl -> RAPPORTEE, jamais ignoree
    write(home / ".claude" / "settings.json",
          {KEY: [{"serverCommand": ["node", "srv.js"]}, {"serverUrl": "https://x/mcp"}]})
    state = read_denied_servers(str(ws), home=home)
    forms = sorted(item["form"] for item in state["unreadable"])
    if forms != ["serverCommand", "serverUrl"]:
        failures.append(f"formes non lues non rapportees: {state}")
    if any("serverName" in item for item in state["unreadable"]):
        failures.append(f"forme inattendue: {state}")

    # 5. une entree d'une forme inconnue -> rapportee aussi
    write(home / ".claude" / "settings.json", {KEY: [{"n_importe_quoi": 1}]})
    state = read_denied_servers(str(ws), home=home)
    if [item["form"] for item in state["unreadable"]] != ["unknown"]:
        failures.append(f"forme inconnue non rapportee: {state}")

    # 6. un conteneur non-liste -> rapporte, jamais ignore en silence
    write(home / ".claude" / "settings.json", {KEY: {"papermill": {}}})
    state = read_denied_servers(str(ws), home=home)
    if [item["form"] for item in state["unreadable"]] != ["container"]:
        failures.append(f"conteneur non-liste non rapporte: {state}")

    # 7. un fichier illisible -> erreur nommee (absent n'est pas une erreur)
    broken = home / ".claude" / "broken.json"
    broken.write_text("{ not json", encoding="utf-8")
    state = read_denied_servers(str(ws), home=home, paths=[broken])
    if len(state["errors"]) != 1 or "broken.json" not in state["errors"][0]:
        failures.append(f"fichier illisible non signale: {state}")

    # 8. le nettoyage : fichiers nommes, pas de rmtree sauvage
    for path in (ws / ".claude" / "settings.local.json",
                 home / ".claude" / "settings.json", broken):
        path.unlink(missing_ok=True)
    (ws / ".claude").rmdir()
    (home / ".claude").rmdir()
    ws.rmdir()
    home.rmdir()
    tmp.rmdir()

    if failures:
        print("[SELFTEST] FAIL")
        for failure in failures:
            print(f"  {failure}")
        return 1
    print("[SELFTEST] PASS (8 scenarios: cle absente, serverName lu, sources "
          "nommees, formes serverCommand/serverUrl rapportees, forme inconnue, "
          "conteneur non-liste, fichier illisible)")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--workspace", default=os.getcwd())
    parser.add_argument("--home", default=None,
                        help="repertoire personnel de reference (defaut : le HOME du siege)")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()

    if args.selftest:
        return selftest()

    state = read_denied_servers(args.workspace, home=args.home)
    print(json.dumps(state, ensure_ascii=False, indent=2))
    return 1 if state["errors"] else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
