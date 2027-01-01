#!/usr/bin/env python3
"""Verifie, pour un siege, que chaque MCP repute fonctionnel est REELLEMENT la.

Motif (mandat user 2026-11-03) : « pas facile a voir de l'interieur quand ils ne
sont pas demarres ». Un serveur MCP peut etre declare et mourir au spawn sans
qu'aucune surface de configuration ne le dise : `.mcp.json`, `~/.claude.json`
`mcpServers` et `projects[<ws>].mcpServers` decrivent tous une INTENTION, jamais
un processus. Seul un handshake stdio reel prouve la presence.

Trois surfaces de declaration, resolues dans l'ordre canonique (meme ordre que
`check-deny-fallback.py`, pour que deux organes ne divergent pas) :

  1. `<workspace>/.mcp.json`                       (projet, versionne)
  2. `~/.claude.json projects[<ws>].mcpServers`    (projet, local)
  3. `~/.claude.json mcpServers`                   (global, toutes sessions)

Le seul emplacement qui DESACTIVE reellement un serveur sur un siege Claude Code
est `projects[<ws>].disabledMcpServers` ; un `"disabled": true` dans une entree
`.mcp.json` est **inerte** (mesure #4340).

Verdicts par serveur :

  LIVE               handshake `initialize` -> `tools/list` reussi, N outils
  DEAD               declare et actif, mais le handshake echoue (cause nommee)
  DISABLED           present dans `disabledMcpServers` de TOUTES les ecritures du
                     chemin du siege trouvees dans `~/.claude.json`
  AMBIGUOUS-DISABLE  desactive sous certaines ecritures du chemin seulement :
                     Claude Code ne lit qu'une cle, la sonde ne sait pas laquelle
                     (#4963) -- jamais rendu comme `DISABLED`
  DENIED             coupe sur INTENTION par la cle `deniedMcpServers` d'un
                     fichier settings (#6089) : le fichier qui le dit est
                     nomme. Ce n'est PAS une absence mesuree -- le serveur ne
                     demarre pas, il a ete coupe. Aucun handshake n'est tente
                     (le lancer serait exactement ce que la coupe evite)
  UNKNOWN            `--no-handshake` : declaration lue, presence non mesuree

La cle `deniedMcpServers` est lue par le lecteur partage
`denied_mcp_servers.py` (meme module pour les trois organes) : les trois
fichiers settings que le client lit pour ce siege. Une entree de forme
`serverCommand` / `serverUrl` ne nomme pas un serveur : elle est RAPPORTEE
comme non lue, jamais ignoreee en silence.

Sortie (revue ai-01 04/11 — l'automate qui lit `$?` ne lit pas le docstring) :

  0  mesure reelle, aucune absence MESUREE (LIVE/DISABLED/AMBIGUOUS-DISABLE/DENIED)
  2  au moins un DEAD — une absence MESUREE se signale, meme si une autre
     surface a echoue a se lire
  1  erreur d'instrument : au moins une surface n'a pas pu etre lue. JAMAIS 0
     dans ce cas — un tally partiel n'est pas un siege sain (un
     `~/.claude.json` corrompu porte `disabledMcpServers` ET la majorite des
     declarations)
  3  rien n'a ete mesure (`--no-handshake`) : declaration lue, presence non
     sondee — sain mais chemin non exerce (forme maison de
     `mcp-chain-slowcall-probe`). AUSSI `--server <nom>` ne nommant aucun
     serveur declare : un nom introuvable n'est pas un siege sain, c'est une
     mesure qui n'a pas eu lieu (review ai-01 04/11).

Precedence : erreur de lecture (1) et absence MESUREE (2) > nom non trouve
(3) > sain (0). Une erreur de lecture n'est jamais un 0 ; et quand un `DEAD`
est mesure, il sort 2 meme si une autre surface etait illisible -- l'automate
doit voir l'absence avant la cecite de l'instrument.
`STALE-DISABLE` et `AMBIGUOUS-DISABLE` sortent 0 (aucune absence MESUREE) mais
restent affiches : le premier comme « a purger », le second avec les ecritures du
chemin qui divergent -- c'est une lecture non tranchable, pas un serveur mort.
Un nom a la fois introuvable et divergent reste `STALE-DISABLE` : a purger, ET
avec les ecritures du chemin qui divergent nommees dans son detail.

Ce que cet organe ne peut pas faire : mesurer un siege distant. Depuis un siege,
on ne prouve la presence que LOCALEMENT ; pour les autres postes, la seule
lecture disponible est declarative (RooSync `compare_config --granularity mcp`,
`audit-stale-mcp-disables.py`). Ce plafond se dit, il ne se maquille pas.

Plafond de resolution (review po-2024) : un DEAD dit « ce `command` n'a pas
demarre avec le PATH de CETTE sonde », pas « ce serveur est casse ». Une entree
en chemin relatif au workspace, ou resolue par un PATH de shell interactif,
peut sortir DEAD alors qu'elle fonctionne dans l'hote MCP. Lire un DEAD comme
une panne de mauvaise foi serait une faute de lecture, pas une mesure.
"""

import argparse
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load_handshake():
    """Reutilise le handshake de check-deny-fallback.py (pas de second organe)."""
    path = HERE / "check-deny-fallback.py"
    spec = importlib.util.spec_from_file_location("deny_fallback", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.handshake


def _load_denied_reader():
    """Le lecteur partage de `deniedMcpServers` (#6089)."""
    path = HERE / "denied_mcp_servers.py"
    spec = importlib.util.spec_from_file_location("denied_mcp_servers", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def user_home():
    """Le repertoire personnel du siege (injection possible pour les tests)."""
    return Path.home()


def load_json_or_none(path, errors):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return None
    except Exception as exc:  # noqa: BLE001 - un fichier illisible se signale
        errors.append(f"{path}: {exc}")
        return None


def user_config_path():
    return Path(os.path.expanduser("~")) / ".claude.json"


def project_entries(user_config, workspace):
    """Toutes les entrees `projects[<ws>]` dont la cle designe `workspace`.

    Les cles de `~/.claude.json` sont des chaines litterales ; sous Windows le
    chemin d'un meme siege s'ecrit `d:/dev/CoursIA` ou `D:/dev/CoursIA` selon
    l'appelant. Une correspondance exacte rate alors `disabledMcpServers` et
    rend un serveur desactive comme s'il etait actif (faux positif mesure le
    2026-11-03 : `sk-agent` declare DISABLED sous `d:/...`, sonde sous `D:/...`).

    Claude Code, lui, ne lit qu'UNE cle -- celle qu'il a ecrite depuis le cwd de
    la session -- et ce cwd echappe a la sonde (mesures 27/11 : cles en `d:/...`
    sur deux sieges ; `Path.resolve()` en `D:\\...`, mesure po-2024). Deux
    ecritures du meme chemin peuvent donc cohabiter et diverger ; retenir la
    premiere rencontree revient a tirer au sort laquelle fait foi (#4963 : un
    serveur rendu DISABLED par une entree que la session ne lit pas). On rend
    donc toutes les correspondances, et le verdict traduit leur accord ou leur
    divergence.
    """
    projects = (user_config or {}).get("projects") or {}
    wanted = os.path.normcase(os.path.normpath(str(workspace)))
    return [
        {"key": str(key), "entry": value if isinstance(value, dict) else {}}
        for key, value in projects.items()
        if os.path.normcase(os.path.normpath(str(key))) == wanted
    ]


def disables_by_server(entries):
    """`{serveur: (cles qui le desactivent, cles qui ne le desactivent pas)}`."""
    result = {}
    for item in entries:
        for name in item["entry"].get("disabledMcpServers") or []:
            if isinstance(name, str):
                disabling = result.setdefault(name, ([], []))[0]
                if item["key"] not in disabling:
                    disabling.append(item["key"])
    for disabling, silent in result.values():
        silent.extend(item["key"] for item in entries if item["key"] not in disabling)
    return result


def _shown(keys):
    """Les cles telles qu'ecrites, le repertoire personnel abrege en `~`."""
    home = os.path.expanduser("~")
    shown = []
    for key in keys:
        under_home = (os.path.normcase(key).startswith(os.path.normcase(home))
                      and key[len(home):len(home) + 1] in (os.sep, "/"))
        shown.append("~" + key[len(home):] if under_home else key)
    return ", ".join(shown)


def normalize_entry(entry, workspace):
    """Rend l'entree lancable telle que Claude Code la lancerait.

    Deux ecarts mesures le 2026-11-03, tous deux imputables a la SONDE et non au
    siege -- ils fabriquaient 3 faux `DEAD` sur 4 :
      - `cwd` absent : un chemin relatif d'argument (`python scripts/x/server.py`)
        se resout contre le repertoire courant de la sonde, pas contre le
        workspace. Claude Code lance depuis le workspace.
      - `npx`/`uvx` sans extension : sous Windows ce sont des `.cmd`, que
        `subprocess` sans shell ne resout pas (WinError 2).
    """
    fixed = dict(entry)
    if not isinstance(fixed.get("cwd"), str):
        fixed["cwd"] = str(workspace)
    command = fixed.get("command")
    if isinstance(command, str) and command:
        resolved = shutil.which(command)
        if resolved is None:
            for suffix in (".cmd", ".exe", ".bat"):
                resolved = shutil.which(command + suffix)
                if resolved:
                    break
        if resolved:
            fixed["command"] = resolved
    return fixed


def collect(workspace, user_config, errors, denied_state=None):
    """Retourne {server: {"entry", "sources", "disabled"}} pour le siege."""
    servers = {}

    def add(name, entry, source):
        if not isinstance(entry, dict):
            return
        slot = servers.setdefault(name, {"entry": None, "sources": [], "disabled": False})
        slot["sources"].append(source)
        slot["entry"] = entry  # ordre canonique : le dernier ecrit gagne

    global_servers = (user_config or {}).get("mcpServers") or {}
    for name, entry in global_servers.items():
        add(name, entry, "~/.claude.json mcpServers")

    project = project_entries(user_config, workspace)
    for item in project:
        for name, entry in (item["entry"].get("mcpServers") or {}).items():
            add(name, entry, f"~/.claude.json projects[{item['key']}].mcpServers")

    ws_mcp = load_json_or_none(Path(workspace) / ".mcp.json", errors)
    if isinstance(ws_mcp, dict):
        for name, entry in (ws_mcp.get("mcpServers") or {}).items():
            add(name, entry, ".mcp.json")

    listed = disables_by_server(project)
    for name, (disabling, silent) in listed.items():
        slot = servers.setdefault(name, {"entry": None, "sources": [], "disabled": False})
        slot["disabled"] = True
        slot["disable_keys"], slot["silent_keys"] = disabling, silent

    # `deniedMcpServers` : la coupe sur INTENTION (#6089). Elle prime sur tout
    # le reste : un serveur coupe ne doit pas etre mesure (le lancer serait
    # exactement ce que la coupe evite) ni lu comme casse.
    denied = (denied_state or {}).get("denied") or {}
    for name, files in denied.items():
        slot = servers.setdefault(name, {"entry": None, "sources": [], "disabled": False})
        slot["denied"] = True
        slot["denied_by"] = list(files)

    return servers, list(listed)


def probe(servers, timeout, do_handshake, workspace):
    handshake = _load_handshake() if do_handshake else None
    records = []
    for name in sorted(servers):
        slot = servers[name]
        entry = slot["entry"]
        record = {
            "server": name,
            "declared": entry is not None,
            "sources": slot["sources"],
            "disabled": slot["disabled"],
        }
        if slot.get("denied"):
            # Coupe sur intention : le fichier qui le dit est nomme. Aucun
            # handshake n'est tente -- lancer le serveur serait exactement ce
            # que la coupe evite (~1 Go de processus MCP par session ouverte,
            # mesure myia-po-2025).
            record["verdict"] = "DENIED"
            record["denied"] = True
            record["denied_by"] = slot["denied_by"]
            record["detail"] = ("coupe sur intention (deniedMcpServers) : "
                                + ", ".join(slot["denied_by"]))
            if slot["disabled"]:
                record["detail"] += (f" ; aussi absent de projects[].disabledMcpServers"
                                     f" ({_shown(slot['disable_keys'])})")
        elif slot["disabled"] and entry is None:
            record["verdict"] = "STALE-DISABLE"
            record["detail"] = "desactive mais declare nulle part (configuration perimee)"
            if slot["silent_keys"]:
                # Introuvable ET divergent (revue ai-01 27/11) : le verdict reste
                # « a purger » -- purger une entree perimee et trancher une
                # divergence ne sont pas le meme geste. Mais la sonde SAIT que
                # les ecritures du chemin divergent : le dire au lieu de garder
                # l'information pour un message plus pauvre.
                record["detail"] += (f" ; desactive sous {_shown(slot['disable_keys'])}, "
                                     f"pas sous {_shown(slot['silent_keys'])}")
        elif slot["disabled"] and slot["silent_keys"]:
            record["verdict"] = "AMBIGUOUS-DISABLE"
            record["detail"] = (f"desactive sous {_shown(slot['disable_keys'])}, "
                                f"pas sous {_shown(slot['silent_keys'])}")
        elif slot["disabled"]:
            record["verdict"] = "DISABLED"
            record["detail"] = "projects[].disabledMcpServers"
        elif not do_handshake:
            record["verdict"] = "UNKNOWN"
            record["detail"] = "declaration lue, presence non mesuree (--no-handshake)"
        else:
            ok, detail = handshake(normalize_entry(entry, workspace), timeout)
            record["verdict"] = "LIVE" if ok else "DEAD"
            record["detail"] = detail
        records.append(record)
    return records


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Presence reelle des MCP sur un siege (handshake stdio)."
    )
    parser.add_argument("--workspace", default=os.getcwd())
    parser.add_argument("--timeout", type=float, default=60.0,
                        help="budget par serveur (defaut 60 s : un `uvx` froid installe "
                             "son venv avant de repondre, mesure 2026-11-03)")
    parser.add_argument("--no-handshake", action="store_true",
                        help="lecture declarative seule (aucun spawn)")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--server", action="append", default=None,
                        help="restreint la sonde a ce serveur (repetable)")
    args = parser.parse_args(argv)

    workspace = str(Path(args.workspace).resolve())
    errors = []
    user_config = load_json_or_none(user_config_path(), errors)

    # `deniedMcpServers` (#6089) : la coupe sur intention, lue dans les trois
    # fichiers settings que le client lit pour ce siege.
    denied_reader = _load_denied_reader()
    denied_state = denied_reader.read_denied_servers(workspace, home=user_home())
    errors.extend(denied_state["errors"])

    servers, disabled = collect(workspace, user_config, errors, denied_state)
    requested = set(args.server) if args.server else set()
    unmatched = sorted(requested - set(servers))
    if requested:
        servers = {k: v for k, v in servers.items() if k in requested}

    records = probe(servers, args.timeout, not args.no_handshake, workspace)

    stale = [r["server"] for r in records if r["verdict"] == "STALE-DISABLE"]
    dead = [r["server"] for r in records if r["verdict"] == "DEAD"]
    live = [r["server"] for r in records if r["verdict"] == "LIVE"]
    off = [r["server"] for r in records if r["verdict"] == "DISABLED"]
    ambiguous = [r["server"] for r in records if r["verdict"] == "AMBIGUOUS-DISABLE"]
    denied = [r["server"] for r in records if r["verdict"] == "DENIED"]
    denied_unreadable = denied_state.get("unreadable") or []

    if args.json:
        report = {
            "workspace": workspace,
            "handshake": not args.no_handshake,
            "records": records,
            "live": live, "dead": dead, "disabled": off, "stale_disables": stale,
            "ambiguous_disables": ambiguous,
            "disabled_declared": disabled,
            "requested_unmatched": unmatched,
            "errors": errors,
        }
        # Les deux cles n'apparaissent que lorsqu'elles portent quelque chose :
        # la sortie d'aujourd'hui reste la meme octet pour octet quand la cle
        # `deniedMcpServers` est absente du siege.
        if denied:
            report["denied"] = denied
        if denied_unreadable:
            report["denied_unreadable"] = denied_unreadable
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"SIEGE {workspace}")
        print(f"sonde : {'handshake stdio' if not args.no_handshake else 'declarative'}"
              f"  timeout={args.timeout:g}s")
        print("")
        width = max([len(r["server"]) for r in records] + [6])
        verdict_width = max([len(r["verdict"]) for r in records] + [12])
        for r in records:
            print(f"  {r['verdict']:<{verdict_width}} {r['server']:<{width}}  {r['detail']}")
            if r["sources"]:
                print(f"  {'':<{verdict_width}} {'':<{width}}  declare: {', '.join(r['sources'])}")
        print("")
        print(f"LIVE={len(live)} DEAD={len(dead)} DISABLED={len(off)}"
              f" AMBIGUOUS-DISABLE={len(ambiguous)} STALE-DISABLE={len(stale)}")
        if denied:
            print(f"coupes sur intention (deniedMcpServers) : {', '.join(denied)}")
        for item in denied_unreadable:
            print(f"  - deniedMcpServers : {item['source']} : entree de forme "
                  f"'{item['form']}' non lue")
        if stale:
            print(f"desactivations perimees (a purger) : {', '.join(stale)}")
        if unmatched:
            # Review ai-01 04/11 (SHOULD) : `--server` mal orthographie rendait
            # LIVE=0 DEAD=0 en exit 0 -- un nom introuvable est indistinguable
            # d'un siege sans serveur, et l'automate lisait « tout va bien ».
            # La distinction utile pour l'operateur : jamais declare, ou declare
            # mais desactive -- deux situations, deux gestes.
            print(f"servers demandes introuvables : {', '.join(unmatched)}")
            for name in unmatched:
                print(f"  - {name} : declare nulle part")
        if errors:
            print(f"erreurs de lecture : {len(errors)}")
            for err in errors:
                print(f"  - {err}")

    # Precedence du contrat (revue ai-01 04/11) : une erreur de lecture n'est
    # JAMAIS un 0, et un DEAD mesure prime sur elle -- l'automate doit voir
    # l'absence meme quand une autre surface etait illisible.
    if errors:
        return 2 if dead else 1
    if args.no_handshake:
        return 3
    if dead:
        return 2  # une absence MESUREE prime sur un nom non trouve
    if unmatched:
        return 3  # rien de demande n'a ete mesure : ce n'est pas un « tout va bien »
    return 0


if __name__ == "__main__":
    # #5993: a cp1252 console/pipe cannot encode non-ASCII in ensure_ascii=False
    # JSON (e.g. U+21D2); force UTF-8 here, at CLI entry only, so importing
    # this module leaves the caller's streams untouched.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
